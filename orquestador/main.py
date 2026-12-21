"""Orquestador A2A: FastAPI + OBO + enrutado hacia Work IQ y los agentes Operativa, Soporte y Renovaciones.

Arranque (desde la raíz del proyecto):
    .venv\\Scripts\\python.exe -m uvicorn orquestador.main:app --port 8000
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from workiq.a2a import A2AError, WorkIQA2AClient
from workiq.config import env, targets

from .auth import AuthError, Authenticator, User
from .router import Conversation, Orchestrator

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s · %(message)s")
for noisy in ("azure", "httpx", "httpx2", "openai"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("orquestador")

STATIC = Path(__file__).parent / "static"
COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


def build_llm():
    endpoint, deployment = env("AZURE_OPENAI_ENDPOINT"), env("AZURE_OPENAI_DEPLOYMENT")
    if env("ROUTER_MODE", "llm") != "llm" or not endpoint or not deployment:
        return None
    from openai import AsyncAzureOpenAI

    api_version = env("AZURE_OPENAI_API_VERSION", "2025-04-01-preview")
    if env("AZURE_OPENAI_API_KEY"):
        return AsyncAzureOpenAI(azure_endpoint=endpoint, api_key=env("AZURE_OPENAI_API_KEY"),
                                api_version=api_version)
    from azure.identity.aio import AzureCliCredential, ManagedIdentityCredential, get_bearer_token_provider

    # Sin claves (rol Cognitive Services OpenAI User en el recurso). En Azure (Container Apps) con la
    # identidad administrada asignada por el usuario; en local, con tu az login.
    # Versión asíncrona: renovar el token lanza az, que en Windows puede tardar más de los 10 s por
    # defecto; con la síncrona eso bloquearía todo el servidor mientras tanto. Usamos AzureCliCredential
    # directamente: la cadena asíncrona de DefaultAzureCredential se detiene antes (pide aiohttp).
    if env("MANAGED_IDENTITY_CLIENT_ID"):
        credential = ManagedIdentityCredential(client_id=env("MANAGED_IDENTITY_CLIENT_ID"))
    else:
        credential = AzureCliCredential(process_timeout=60)
    provider = get_bearer_token_provider(credential, COGNITIVE_SCOPE)
    client = AsyncAzureOpenAI(azure_endpoint=endpoint, azure_ad_token_provider=provider,
                              api_version=api_version, max_retries=3)
    client._workiq_token = (credential, provider)
    return client


async def warm_up_llm_token(llm) -> None:
    """Pide el token de Foundry al arrancar para que la primera pregunta no espere a az."""
    _, provider = getattr(llm, "_workiq_token", (None, None))
    if provider is None:
        return
    try:
        await provider()
        log.info("Token de Foundry precargado")
    except Exception as exc:  # no impide arrancar: el enrutador lo reintentará en la primera pregunta
        hint = "¿tiene la identidad administrada el rol en Foundry?" if env("MANAGED_IDENTITY_CLIENT_ID") \
            else "¿Has hecho az login?"
        log.warning("No se pudo precargar el token de Foundry (%s). %s", exc, hint)


async def close_llm(llm) -> None:
    await llm.close()
    credential, _ = getattr(llm, "_workiq_token", (None, None))
    if credential is not None:
        await credential.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    tenant, app_id, secret = env("TENANT_ID"), env("ORCH_APP_ID"), env("ORCH_CLIENT_SECRET")
    app.state.auth = Authenticator(tenant, app_id, secret) if (tenant and app_id and secret) else None
    app.state.a2a = WorkIQA2AClient(time_zone=env("TIME_ZONE", "Europe/Madrid"))
    llm = build_llm()
    if llm is not None:
        await warm_up_llm_token(llm)
    app.state.orchestrator = Orchestrator(
        app.state.a2a,
        targets(),
        mode=env("ROUTER_MODE", "llm"),
        llm=llm,
        deployment=env("AZURE_OPENAI_DEPLOYMENT"),
        reasoning_effort=env("ROUTER_REASONING_EFFORT", "low"),
        show_wire=env("SHOW_WIRE", "1") == "1",
        streaming=env("A2A_STREAMING", "1") == "1",
        llm_streaming=env("LLM_STREAMING", "1") == "1",
        answer_style=env("ANSWER_STYLE", "apartados"),
    )
    app.state.conversations: dict[str, Conversation] = {}
    if not app.state.auth:
        log.warning("Faltan ORCH_APP_ID / ORCH_CLIENT_SECRET en .env: ejecuta setup\\02-registrar-app-orquestador.ps1")
    log.info("Enrutador: %s · respuesta de Auto: %s · streaming A2A: %s · streaming de la respuesta final: %s",
             app.state.orchestrator.mode, app.state.orchestrator.answer_style,
             "sí" if app.state.orchestrator.streaming else "no (A2A_STREAMING=0)",
             "sí" if app.state.orchestrator.llm_streaming else "no (LLM_STREAMING=0)")
    yield
    await app.state.a2a.aclose()
    if llm is not None:
        await close_llm(llm)


app = FastAPI(title="Orquestador Work IQ A2A", lifespan=lifespan)


@app.middleware("http")
async def _no_stale_ui(request: Request, call_next):
    # Sin Cache-Control, Edge reutiliza app.js antiguo tras un cambio y la UI no refleja el servidor.
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(AuthError)
async def _auth_error(_: Request, exc: AuthError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


@app.exception_handler(A2AError)
async def _a2a_error(_: Request, exc: A2AError):
    return JSONResponse({"detail": str(exc)}, status_code=502)


async def current_user(request: Request, authorization: str | None) -> User:
    auth: Authenticator | None = request.app.state.auth
    if auth is None:
        raise HTTPException(503, "Orquestador sin registrar: ejecuta setup\\02-registrar-app-orquestador.ps1")
    return await auth.authenticate(authorization)


def conversation_for(request: Request, user: User, conversation_id: str) -> Conversation:
    store: dict[str, Conversation] = request.app.state.conversations
    return store.setdefault(f"{user.oid}:{conversation_id}", Conversation())


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(min_length=1, max_length=100)
    target: Literal["auto", "workiq", "operativa", "soporte", "renovaciones"] = "auto"


class ResetRequest(BaseModel):
    conversation_id: str


@app.get("/api/config")
async def config(request: Request):
    app_id = env("ORCH_APP_ID")
    return {
        "configured": request.app.state.auth is not None,
        "tenantId": env("TENANT_ID"),
        "clientId": app_id,
        "scope": f"api://{app_id}/access_as_user" if app_id else "",
        "routerMode": request.app.state.orchestrator.mode,
        "routerModel": request.app.state.orchestrator.deployment if request.app.state.orchestrator.mode == "llm" else "",
        "targets": [
            {"key": t.key, "label": t.label, "description": t.purpose,
             "configured": t.key == "workiq" or bool(t.agent_id)}
            for t in targets().values()
        ],
    }


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request, authorization: str | None = Header(default=None)):
    user = await current_user(request, authorization)
    token = await request.app.state.auth.workiq_token(user)
    conv = conversation_for(request, user, body.conversation_id)
    log.info("%s · [%s] %s", user.username, body.target, body.message[:120])
    try:
        answer, trace, mode = await request.app.state.orchestrator.run(token, conv, body.message, body.target)
    except Exception as exc:  # el modelo o la red: que el presentador vea el motivo en la UI
        log.exception("Fallo en el orquestador")
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc
    return {
        "answer": answer,
        "mode": mode,
        "user": {"name": user.name, "username": user.username},
        "contexts": conv.contexts,
        "trace": [asdict(e) for e in trace],
    }


@app.post("/api/chat/stream")
async def chat_stream(body: ChatRequest, request: Request, authorization: str | None = Header(default=None)):
    """Igual que /api/chat, pero emite el progreso por SSE para que la traza se vea en directo.

    Eventos: status (fase), call_start / call_status / call_text / call_end (cada llamada A2A; call_text lleva
    el texto parcial acumulado si A2A_STREAMING=1), answer_text (respuesta final parcial del modo Auto si
    LLM_STREAMING=1), final (respuesta) y error.
    """
    # Auth y OBO antes de abrir el stream: así 401/403 siguen llegando como HTTP normal.
    user = await current_user(request, authorization)
    token = await request.app.state.auth.workiq_token(user)
    conv = conversation_for(request, user, body.conversation_id)
    log.info("%s · [%s] %s (stream)", user.username, body.target, body.message[:120])
    queue: asyncio.Queue[dict] = asyncio.Queue()

    async def worker() -> None:
        try:
            answer, trace, mode = await request.app.state.orchestrator.run(
                token, conv, body.message, body.target, sink=queue.put)
            await queue.put({
                "type": "final",
                "answer": answer,
                "mode": mode,
                "user": {"name": user.name, "username": user.username},
                "contexts": conv.contexts,
                "trace": [asdict(e) for e in trace],
            })
        except Exception as exc:  # el modelo o la red: que el presentador vea el motivo en la UI
            log.exception("Fallo en el orquestador")
            await queue.put({"type": "error", "detail": f"{type(exc).__name__}: {exc}"})

    task = asyncio.create_task(worker())

    async def events():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    # Latido SSE: la entrada de Azure Container Apps corta a los 240 s sin datos.
                    yield ": keep-alive\n\n"
                    continue
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                if event["type"] in ("final", "error"):
                    break
        finally:
            # Si el navegador se va (pestaña cerrada, F5), no seguimos gastando créditos.
            if not task.done():
                task.cancel()
                log.info("Cliente desconectado: llamadas pendientes canceladas")

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/reset")
async def reset(body: ResetRequest, request: Request, authorization: str | None = Header(default=None)):
    user = await current_user(request, authorization)
    request.app.state.conversations.pop(f"{user.oid}:{body.conversation_id}", None)
    return {"ok": True}


@app.get("/api/agentes")
async def agents(request: Request, authorization: str | None = Header(default=None)):
    user = await current_user(request, authorization)
    token = await request.app.state.auth.workiq_token(user)
    a2a: WorkIQA2AClient = request.app.state.a2a
    cards = []
    for t in targets().values():
        # Work IQ no lleva agent_id: su tarjeta es la del agente por defecto del gateway.
        if t.key != "workiq" and not t.agent_id:
            continue
        try:
            card = await a2a.get_agent_card(token, t.agent_id, refresh=True)
            cards.append({
                "key": t.key, "label": t.label, "card": card.raw,
                "interface": {"url": card.url, "binding": card.binding,
                              "version": card.protocol_version, "tenant": card.tenant},
            })
        except A2AError as exc:
            raw = exc.exchange.response if exc.exchange else None
            cards.append({"key": t.key, "label": t.label, "error": str(exc), "card": raw})
    return {"gateway": a2a.gateway_url, "agents": cards}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
