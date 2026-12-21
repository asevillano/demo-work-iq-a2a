"""Servidor A2A (protocolo 0.3, JSON-RPC) para el agente ADK Renewal Risk Analyst en Cloud Run.

El agente (renewal_risk_agent/agent.py) es el mismo código que corre en Vertex AI Agent Engine;
aquí solo se envuelve con to_a2a() de ADK y se protege con una clave en la cabecera X-API-Key.
La tarjeta del agente (/.well-known/agent-card.json) es pública para que Copilot Studio la lea.

Variables: A2A_API_KEY (obligatoria), PUBLIC_URL (URL pública del servicio), más las del agente
(GOOGLE_CLOUD_PROJECT, GCP_PROJECT_NUMBER, GCP_DOCS_BUCKET, SALESFORCE_MCP_URL, SERVICENOW_MCP_URL).
"""

import hmac
import json
import logging
import os

from a2a.server.tasks import InMemoryTaskStore
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentSkill,
    APIKeySecurityScheme,
    In,
    SecurityScheme,
    TaskState,
)
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

from renewal_risk_agent.agent import root_agent

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("renewal_a2a")

API_KEY_HEADER = "X-API-Key"
API_KEY = os.environ.get("A2A_API_KEY", "").strip()
if len(API_KEY) < 32:
    raise RuntimeError("A2A_API_KEY must be set (32+ characters)")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080").rstrip("/") + "/"
# Copilot Studio lee la tarjeta desde el navegador (autorrelleno) y prueba varias grafías.
CARD_PATHS = {f"/.well-known/{name}" for name in (
    "agent-card.json", "agent.json", "agentcard.json", "agentCard.json", "agent_card.json")}
CORS_HEADERS = [(b"access-control-allow-origin", b"*"),
                (b"access-control-allow-methods", b"GET, OPTIONS"),
                (b"access-control-allow-headers", b"*")]

card = AgentCard(
    name="Renewal Risk Analyst (GCP)",
    description=(
        "Analiza el riesgo de renovación de un cliente B2B (CRM de Salesforce, incidencias de "
        "ServiceNow, uso del producto y contratos), recomienda acciones y redacta un correo de "
        "customer success que nunca envía sin aprobación explícita. Agente ADK con Gemini en "
        "Google Cloud."
    ),
    url=PUBLIC_URL,
    version="1.0.0",
    capabilities=AgentCapabilities(streaming=True),
    default_input_modes=["text/plain"],
    default_output_modes=["text/plain"],
    skills=[
        AgentSkill(
            id="renewal_risk_assessment",
            name="Análisis de riesgo de renovación",
            description=(
                "Puntúa el riesgo (bajo/medio/alto) según la política de renovaciones, lista las "
                "señales, propone acciones y redacta el correo para aprobación."
            ),
            tags=["renewal", "churn", "customer-success", "salesforce", "servicenow"],
            examples=[
                "Analiza el riesgo de renovación de Contoso",
                "Assess renewal risk for Fabrikam and draft a customer-success email",
            ],
        )
    ],
    security_schemes={
        "apiKey": SecurityScheme(root=APIKeySecurityScheme(in_=In.header, name=API_KEY_HEADER))
    },
    security=[{"apiKey": []}],
)


class ApiKeyMiddleware:
    """ASGI puro (no rompe el streaming SSE): todo salvo la tarjeta y /health exige la clave."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path == "/health":
            return await _json(send, 200, {"status": "ok"})
        if path in CARD_PATHS and scope.get("method") != "POST":
            if scope.get("method") == "OPTIONS":
                return await _json(send, 204, None)
            return await _json(send, 200, CARD_JSON)
        supplied = dict(scope.get("headers") or []).get(API_KEY_HEADER.lower().encode(), b"")
        if not hmac.compare_digest(supplied, API_KEY.encode()):
            log.warning("Rechazada %s %s: clave ausente o incorrecta", scope.get("method"), path)
            return await _json(send, 401, {"error": "invalid or missing API key"})
        if path in CARD_PATHS:
            # El campo «URL de la tarjeta» de Copilot Studio se usa también como endpoint JSON-RPC.
            scope = {**scope, "path": "/", "raw_path": b"/"}
        if scope.get("method") == "POST" and scope["path"] == "/":
            scope, receive = await _drop_finished_task_id(scope, receive)
            send = _fail_unfinished_tasks(send)
        return await self.app(scope, receive, send)


def _fix_rpc_result(payload: dict) -> bool:
    """Una tarea que termina en «working» es un error del agente: se marca como «failed».

    Fallo de ADK 2.4: si el agente falla (p. ej. «Tool 'list_accounts' not found»), el evento de error
    se publica con final=true pero el agregador de tareas le cambia el estado a «working». El servidor
    A2A lo da por final y devuelve una tarea sin terminar, y Copilot Studio se queda esperando.
    """
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        return False
    status = result.get("status") or {}
    final = result.get("kind") == "task" or result.get("final") is True
    if final and status.get("state") == "working":
        status["state"] = "failed"
        log.warning("Tarea %s terminada en «working»: se devuelve como «failed» (%s)",
                    result.get("id") or result.get("taskId"),
                    json.dumps(status.get("message") or {}, ensure_ascii=False)[:200])
        return True
    return False


def _fail_unfinished_tasks(send):
    """Envuelve `send` para corregir el estado final tanto en message/send (JSON) como en message/stream (SSE)."""
    state = {"kind": None, "buffer": b"", "chunks": []}

    async def wrapped(message):
        if message["type"] == "http.response.start":
            ctype = dict(message.get("headers") or []).get(b"content-type", b"")
            state["kind"] = "sse" if b"text/event-stream" in ctype else "json" if b"json" in ctype else None
            if state["kind"] == "json":
                state["start"] = message  # se envía al final, con la longitud corregida
                return
            return await send(message)
        if message["type"] != "http.response.body" or state["kind"] is None:
            return await send(message)

        if state["kind"] == "json":
            state["chunks"].append(message.get("body", b""))
            if message.get("more_body"):
                return
            body = b"".join(state["chunks"])
            try:
                payload = json.loads(body)
                if _fix_rpc_result(payload):
                    body = json.dumps(payload, ensure_ascii=False).encode()
            except ValueError:
                pass
            start = state["start"]
            headers = [(k, v) for k, v in start.get("headers") or [] if k != b"content-length"]
            headers.append((b"content-length", str(len(body)).encode()))
            await send({**start, "headers": headers})
            return await send({"type": "http.response.body", "body": body, "more_body": False})

        # SSE: se reescriben los eventos completos («data: …» + línea en blanco); el resto se retiene.
        data = state["buffer"] + message.get("body", b"")
        events = data.replace(b"\r\n", b"\n").split(b"\n\n")
        state["buffer"] = events.pop() if message.get("more_body") else b""
        out = []
        for event in events:
            lines = event.split(b"\n")
            for i, line in enumerate(lines):
                if line.startswith(b"data:"):
                    try:
                        payload = json.loads(line[5:])
                        if _fix_rpc_result(payload):
                            lines[i] = b"data: " + json.dumps(payload, ensure_ascii=False).encode()
                    except ValueError:
                        pass
            out.append(b"\n".join(lines))
        chunk = b"".join(e + b"\n\n" for e in out if e)
        if not message.get("more_body") and state["buffer"]:
            chunk += state["buffer"]
        return await send({**message, "body": chunk})

    return wrapped


async def _drop_finished_task_id(scope, receive):
    """Copilot Studio reenvía el task_id de la tarea anterior, ya completada, en cada turno.

    En A2A una tarea terminada no admite mensajes (-32602), así que se quita el taskId y la
    petición abre una tarea nueva en el mismo contextId (misma sesión ADK).
    """
    body, more = b"", True
    while more:
        chunk = await receive()
        body += chunk.get("body", b"")
        more = chunk.get("more_body", False)
    try:
        rpc = json.loads(body)
        message = rpc["params"]["message"]
        task_id = message.get("taskId")
        if rpc.get("method") in {"message/send", "message/stream"} and task_id:
            task = await TASK_STORE.get(task_id)
            if task is not None and task.status.state in FINISHED:
                log.info("taskId %s ya está en %s: se abre una tarea nueva en el contexto %s",
                         task_id, task.status.state.value, message.get("contextId"))
                del message["taskId"]
                body = json.dumps(rpc).encode()
    except (ValueError, KeyError, TypeError, AttributeError):
        pass  # que el servidor A2A responda con el error JSON-RPC que corresponda

    replayed = False

    async def replay():
        nonlocal replayed
        if replayed:
            return await receive()
        replayed = True
        return {"type": "http.request", "body": body, "more_body": False}

    headers = [(k, v) for k, v in scope.get("headers") or [] if k != b"content-length"]
    headers.append((b"content-length", str(len(body)).encode()))
    return {**scope, "headers": headers}, replay


async def _json(send, status: int, body: dict | None) -> None:
    payload = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8"),
                            (b"content-length", str(len(payload)).encode()), *CORS_HEADERS]})
    await send({"type": "http.response.body", "body": payload})


def _self_healing_mcp(agent) -> None:
    """Si un MCPToolset no puede listar sus herramientas, cierra su sesión y lo reintenta una vez.

    Los simuladores MCP guardan las sesiones en memoria: si su réplica se reinicia, responden 404 a la
    sesión anterior. ADK la sigue considerando viva (solo la descarta si se cierran sus streams), así que
    el agente se quedaba sin esas herramientas («Tool 'list_accounts' not found») hasta reiniciar Cloud Run.
    """
    for toolset in agent.tools:
        if not isinstance(toolset, McpToolset):
            continue
        original = toolset.get_tools
        url = getattr(toolset.connection_params, "url", "?")

        async def get_tools(readonly_context=None, _original=original, _toolset=toolset, _url=url):
            try:
                return await _original(readonly_context)
            except Exception as exc:  # noqa: BLE001
                log.warning("MCP %s no responde con la sesión actual (%s): se abre una nueva", _url,
                            str(exc).splitlines()[0][:200])
                await _toolset.close()
                return await _original(readonly_context)

        toolset.get_tools = get_tools


FINISHED = {TaskState.completed, TaskState.canceled, TaskState.failed, TaskState.rejected}
TASK_STORE = InMemoryTaskStore()
CARD_JSON = card.model_dump(mode="json", by_alias=True, exclude_none=True)
_self_healing_mcp(root_agent)
app = ApiKeyMiddleware(to_a2a(root_agent, agent_card=card, task_store=TASK_STORE))
