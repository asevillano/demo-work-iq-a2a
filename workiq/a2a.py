"""Cliente mínimo de A2A v1.0 (JSON-RPC) para el gateway de Work IQ.

Replica el protocolo del ejemplo oficial dotnet/a2a-raw de microsoft/work-iq-samples:
sin --agent-id se habla con el agente por defecto del gateway (Work IQ); con un id
se descarga antes la agent card y se envía el mensaje a su `url`.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

GATEWAY_URL = "https://workiq.svc.cloud.microsoft/a2a/"
WORKIQ_SCOPE = "api://workiq.svc.cloud.microsoft/.default"

log = logging.getLogger("orquestador")

# Pistas de la tabla de solución de problemas del quickstart.
_HINTS = {
    401: "La audiencia del token no es api://workiq.svc.cloud.microsoft.",
    403: (
        "Si no menciona scopes: el usuario no está en el plan de facturación por uso "
        "(espera 15-30 min tras asignarlo). Si dice 'Required scopes': falta el "
        "consentimiento de administrador de WorkIQAgent.Ask."
    ),
    404: "El identificador de agente no existe o el usuario no tiene acceso a ese agente.",
}


@dataclass
class Exchange:
    """Una petición/respuesta HTTP tal cual viajó, para enseñarla en la demo."""

    method: str
    url: str
    request: dict | None
    status_code: int | None
    response: Any
    elapsed_ms: int


class A2AError(Exception):
    def __init__(self, message: str, exchange: Exchange | None = None, stream_events: int = 0):
        super().__init__(message)
        self.exchange = exchange
        # En streaming: cuántos eventos llegaron antes del fallo (0 = se puede repetir con SendMessage).
        self.stream_events = stream_events


@dataclass
class AgentCard:
    agent_id: str
    name: str
    description: str
    url: str
    streaming: bool
    raw: dict
    binding: str = "JSONRPC"
    protocol_version: str = ""
    tenant: str | None = None  # si la interfaz lo declara, hay que reenviarlo en params.tenant


def _field(obj: dict, camel: str, snake: str) -> Any:
    return obj.get(camel, obj.get(snake))


def resolve_interface(card: dict) -> tuple[str, str, str, str | None] | None:
    """Devuelve (url, binding, versión, tenant) de la interfaz JSON-RPC preferida.

    A2A v1.0 publica supportedInterfaces[] (la primera es la preferida); v0.3 usaba
    `url` en la raíz, que es lo que lee el ejemplo de .NET.
    """
    interfaces = _field(card, "supportedInterfaces", "supported_interfaces") or []
    jsonrpc = [
        i for i in interfaces
        if isinstance(i, dict) and i.get("url")
        and str(_field(i, "protocolBinding", "protocol_binding") or "").upper() in ("JSONRPC", "JSON-RPC")
    ]
    # Este cliente habla el formato v1.0: mejor una interfaz 1.x si la hay.
    jsonrpc.sort(key=lambda i: not str(_field(i, "protocolVersion", "protocol_version") or "").startswith("1"))
    if jsonrpc:
        chosen = jsonrpc[0]
        return (chosen["url"], "JSONRPC",
                str(_field(chosen, "protocolVersion", "protocol_version") or ""),
                chosen.get("tenant") or None)
    if card.get("url"):
        return card["url"], str(card.get("preferredTransport") or "JSONRPC"), str(card.get("protocolVersion") or ""), None
    return None


@dataclass
class A2AReply:
    text: str
    context_id: str | None
    task_id: str | None
    state: str | None
    citations: list[dict]
    exchange: Exchange


@dataclass
class StreamUpdate:
    """Progreso de SendStreamingMessage: estado intermedio, trozo nuevo o texto completo que lo sustituye."""

    kind: str  # "status" | "delta" | "replace"
    text: str


StreamCallback = Callable[[StreamUpdate], Awaitable[None]] | None


async def sse_payloads(lines: AsyncIterator[str]) -> AsyncIterator[dict]:
    """Eventos JSON de un stream SSE (líneas `data:`; una línea en blanco cierra cada evento)."""
    data: list[str] = []
    async for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line.strip() and data:
            yield json.loads("\n".join(data))
            data = []
    if data:
        yield json.loads("\n".join(data))


def location_metadata(time_zone: str) -> dict:
    offset = datetime.now(ZoneInfo(time_zone)).utcoffset()
    minutes = int(offset.total_seconds() // 60) if offset else 0
    return {"timeZoneOffset": minutes, "timeZone": time_zone}


def build_send_message(text: str, context_id: str | None, time_zone: str,
                       tenant: str | None = None) -> dict:
    message: dict[str, Any] = {
        "role": "ROLE_USER",
        "messageId": str(uuid.uuid4()),
        "parts": [{"text": text}],
        # Sin Location, "hoy" o "esta semana" se resuelven en UTC.
        "metadata": {"Location": location_metadata(time_zone)},
    }
    if context_id:
        message["contextId"] = context_id
    params: dict[str, Any] = {"message": message}
    if tenant:
        params["tenant"] = tenant
    return {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "SendMessage",
        "params": params,
    }


def _parts_text(container: Any) -> str:
    if not isinstance(container, dict):
        return ""
    parts = container.get("parts") or []
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict))


def extract_text(result: dict) -> str:
    task = result.get("task")
    if isinstance(task, dict):
        text = "".join(_parts_text(a) for a in task.get("artifacts") or [])
        if text:
            return text
        # INPUT_REQUIRED o FAILED suelen traer la explicación en status.message.
        text = _parts_text((task.get("status") or {}).get("message"))
        if text:
            return text
    return _parts_text(result.get("message"))


def extract_context_id(result: dict) -> str | None:
    for key in ("task", "message", "statusUpdate", "artifactUpdate"):
        inner = result.get(key)
        if isinstance(inner, dict) and inner.get("contextId"):
            return inner["contextId"]
    return result.get("contextId")


def extract_citations(result: dict) -> list[dict]:
    """Best effort: el formato de las citas se está modernizando (ver notas de versión)."""
    found: list[dict] = []
    seen: set[str] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            url = node.get("url") or node.get("webUrl") or node.get("uri")
            if isinstance(url, str) and url.startswith("http") and url not in seen:
                seen.add(url)
                title = node.get("title") or node.get("name") or node.get("displayName") or url
                found.append({"title": str(title), "url": url})
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(result.get("task") or result.get("message") or {})
    return found


def _decode(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text


class WorkIQA2AClient:
    def __init__(
        self,
        gateway_url: str = GATEWAY_URL,
        time_zone: str = "Europe/Madrid",
        http: httpx.AsyncClient | None = None,
        timeout: float = 180.0,
    ):
        self.gateway_url = gateway_url.rstrip("/") + "/"
        self.time_zone = time_zone
        self._http = http or httpx.AsyncClient(timeout=timeout)
        self._cards: dict[str, AgentCard] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _headers(token: str) -> dict:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            # Sin esta cabecera el gateway usa v0.3 y SendMessage devuelve -32601.
            "A2A-Version": "1.0",
        }

    def _fail(self, exchange: Exchange) -> A2AError:
        hint = _HINTS.get(exchange.status_code or 0, "")
        detail = exchange.response if isinstance(exchange.response, str) else str(exchange.response)
        msg = f"HTTP {exchange.status_code} en {exchange.url}: {detail[:500]}"
        return A2AError(f"{msg}\nPista: {hint}" if hint else msg, exchange)

    async def list_agents(self, token: str) -> list[dict]:
        """Agentes del catálogo de Microsoft 365 Copilot del usuario (GET /a2a/.agents).

        Endpoint sin documentar que usa la CLI de Work IQ (WorkIQ.SDK.ListAgentsAsync). Cada elemento trae
        agentId, name, provider, description, iconUrl y version. Microsoft Copilot (el agente por defecto)
        aparece como bizchat-as-gpt-scenario; Researcher y Analyst no aparecen.
        """
        url = f"{self.gateway_url}.agents"
        started = time.perf_counter()
        resp = await self._http.get(url, headers=self._headers(token))
        exchange = Exchange("GET", url, None, resp.status_code, _decode(resp),
                            int((time.perf_counter() - started) * 1000))
        if resp.status_code >= 400:
            raise self._fail(exchange)
        data = exchange.response
        items = data if isinstance(data, list) else (data.get("agents") or data.get("value") or []) \
            if isinstance(data, dict) else []
        return [a for a in items if isinstance(a, dict) and a.get("agentId")]

    async def get_agent_card(self, token: str, agent_id: str | None, refresh: bool = False) -> AgentCard:
        """Agent card de un agente concreto o, con agent_id=None, la del agente por defecto del gateway."""
        cache_key = agent_id or ""
        if not refresh and cache_key in self._cards:
            return self._cards[cache_key]

        url = f"{self.gateway_url}{agent_id + '/' if agent_id else ''}.well-known/agent-card.json"
        started = time.perf_counter()
        resp = await self._http.get(url, headers=self._headers(token))
        exchange = Exchange("GET", url, None, resp.status_code, _decode(resp),
                            int((time.perf_counter() - started) * 1000))
        if resp.status_code >= 400 or not isinstance(exchange.response, dict):
            raise self._fail(exchange)

        raw = exchange.response
        resolved = resolve_interface(raw)
        if not resolved:
            raise A2AError(
                "La agent card no declara ninguna interfaz JSON-RPC (ni supportedInterfaces ni url). "
                f"Campos recibidos: {sorted(raw)}",
                exchange,
            )
        url, binding, version, tenant = resolved
        card = AgentCard(
            agent_id=agent_id or "",
            name=raw.get("name", ""),
            description=raw.get("description", ""),
            url=url,
            streaming=bool((raw.get("capabilities") or {}).get("streaming")),
            raw=raw,
            binding=binding,
            protocol_version=version,
            tenant=tenant,
        )
        self._cards[cache_key] = card
        return card

    async def send_message(
        self,
        token: str,
        text: str,
        agent_id: str | None = None,
        context_id: str | None = None,
    ) -> A2AReply:
        card = await self.get_agent_card(token, agent_id) if agent_id else None
        endpoint = card.url if card else self.gateway_url
        body = build_send_message(text, context_id, self.time_zone, card.tenant if card else None)

        started = time.perf_counter()
        resp = await self._http.post(endpoint, json=body, headers=self._headers(token))
        exchange = Exchange("POST", endpoint, body, resp.status_code, _decode(resp),
                            int((time.perf_counter() - started) * 1000))

        if resp.status_code >= 400:
            raise self._fail(exchange)
        return self._reply(exchange, context_id)

    def _reply(self, exchange: Exchange, context_id: str | None) -> A2AReply:
        payload = exchange.response
        if not isinstance(payload, dict):
            raise A2AError("Respuesta vacía o no JSON. Si la licencia es reciente, el índice "
                           "puede tardar 15-30 min.", exchange)
        if "error" in payload:
            raise A2AError(f"Error JSON-RPC: {payload['error']}", exchange)

        result = payload.get("result") or {}
        task = result.get("task") if isinstance(result.get("task"), dict) else {}
        return A2AReply(
            text=extract_text(result),
            context_id=extract_context_id(result) or context_id,
            task_id=task.get("id"),
            state=(task.get("status") or {}).get("state"),
            citations=extract_citations(result),
            exchange=exchange,
        )

    async def send_streaming_message(
        self,
        token: str,
        text: str,
        agent_id: str | None = None,
        context_id: str | None = None,
        on_update: StreamCallback = None,
    ) -> A2AReply:
        """SendStreamingMessage: avisa de cada estado y trozo de texto y devuelve la respuesta completa.

        El gateway envía la tarea, actualizaciones de estado («Just a sec…»), trozos del artefacto con
        append=true y, al final, el artefacto completo con append=false. El resultado se reconstruye
        como una tarea, así que el texto y las citas se extraen igual que con SendMessage.
        """
        card = await self.get_agent_card(token, agent_id) if agent_id else None
        endpoint = card.url if card else self.gateway_url
        body = build_send_message(text, context_id, self.time_zone, card.tenant if card else None)
        body["method"] = "SendStreamingMessage"
        headers = {**self._headers(token), "Accept": "text/event-stream"}

        task: dict[str, Any] = {}
        artifacts: dict[str, dict] = {}
        snapshots: dict[str, list] = {}  # partes del último artefacto completo (append=false) de cada id
        message: dict | None = None
        counts: dict[str, int] = {}
        started = time.perf_counter()

        def exchange(status: int | None, response: Any) -> Exchange:
            return Exchange("POST", endpoint, body, status, response, int((time.perf_counter() - started) * 1000))

        async def notify(kind: str, value: str) -> None:
            if on_update is not None and value:
                await on_update(StreamUpdate(kind, value))

        status_code: int | None = None
        try:
            async with self._http.stream("POST", endpoint, json=body, headers=headers) as resp:
                status_code = resp.status_code
                if resp.status_code >= 400 or "text/event-stream" not in resp.headers.get("content-type", ""):
                    await resp.aread()
                    ex = exchange(resp.status_code, _decode(resp))
                    if resp.status_code >= 400:
                        raise self._fail(ex)
                    reply = self._reply(ex, context_id)  # el servidor respondió sin streaming
                    await notify("replace", reply.text)
                    return reply

                async for payload in sse_payloads(resp.aiter_lines()):
                    if "error" in payload:
                        raise A2AError(f"Error JSON-RPC: {payload['error']}", exchange(status_code, payload),
                                       sum(counts.values()))
                    for kind, inner in (payload.get("result") or {}).items():
                        if not isinstance(inner, dict):
                            continue
                        counts[kind] = counts.get(kind, 0) + 1
                        if kind == "task":
                            task.update({k: inner[k] for k in ("id", "contextId", "status") if k in inner})
                            for art in inner.get("artifacts") or []:
                                artifacts[art.get("artifactId") or str(len(artifacts))] = art
                        elif kind == "message":
                            message = inner
                            await notify("replace", _parts_text(inner))
                        elif kind == "statusUpdate":
                            status = inner.get("status") or {}
                            task["status"] = status
                            task.setdefault("id", inner.get("taskId"))
                            task.setdefault("contextId", inner.get("contextId"))
                            if status.get("state") == "TASK_STATE_WORKING":
                                await notify("status", _parts_text(status.get("message")))
                        elif kind == "artifactUpdate":
                            art = inner.get("artifact") or {}
                            key = art.get("artifactId") or art.get("name") or "0"
                            parts = art.get("parts") or []
                            if inner.get("append") and key in artifacts:
                                artifacts[key].setdefault("parts", []).extend(parts)
                                await notify("delta", _parts_text(art))
                            elif inner.get("append"):
                                artifacts[key] = {**art, "parts": list(parts)}
                                await notify("delta", _parts_text(art))
                            else:
                                previous = snapshots.get(key)
                                if previous and not _parts_text(art).startswith(_parts_text({"parts": previous})[:200]):
                                    # Copilot puede responder en varios mensajes (por ejemplo, tras usar una
                                    # aptitud a mitad de respuesta) y el gateway reenvía entonces solo el último:
                                    # sustituirlo haría perder los apartados anteriores.
                                    log.warning("Artefacto %s: llega otro completo que no continúa al anterior "
                                                "(%d + %d caracteres); se añade a continuación", key,
                                                len(_parts_text({"parts": previous})), len(_parts_text(art)))
                                    parts = [*previous, {"text": "\n\n"}, *parts]
                                artifacts[key] = {**art, "parts": list(parts)}
                                snapshots[key] = list(parts)
                                await notify("replace", "".join(_parts_text(a) for a in artifacts.values()))
        except httpx.HTTPError as exc:
            raise A2AError(f"Fallo de red en el stream A2A: {type(exc).__name__}: {exc}",
                           exchange(status_code, {"stream": {"events": sum(counts.values())}}),
                           sum(counts.values())) from exc
        except ValueError as exc:  # JSON inválido en un evento
            raise A2AError(f"Evento SSE no válido: {exc}", exchange(status_code, None), sum(counts.values())) from exc

        if not counts:
            raise A2AError("El stream A2A terminó sin eventos.", exchange(status_code, None))
        result: dict[str, Any] = {"task": {**task, "artifacts": list(artifacts.values())}} if task or artifacts \
            else {"message": message or {}}
        if message and not extract_text(result):
            result["message"] = message
        ex = exchange(status_code, {"stream": {"events": sum(counts.values()), "byType": counts}, "result": result})
        return A2AReply(
            text=extract_text(result),
            context_id=extract_context_id(result) or context_id,
            task_id=task.get("id"),
            state=(task.get("status") or {}).get("state"),
            citations=extract_citations(result),
            exchange=ex,
        )
