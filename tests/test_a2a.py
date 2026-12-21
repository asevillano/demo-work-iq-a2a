import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from workiq.a2a import (GATEWAY_URL, A2AError, WorkIQA2AClient, build_send_message, extract_text,
                        resolve_interface)

AGENT = "T_abc.def"
AGENT_URL = "https://workiq.svc.cloud.microsoft/a2a/agents/abc"


def task_result(text, context_id="ctx-1", state="TASK_STATE_COMPLETED"):
    return {
        "jsonrpc": "2.0",
        "id": "1",
        "result": {
            "task": {
                "id": "task-1",
                "contextId": context_id,
                "status": {"state": state},
                "artifacts": [{"artifactId": "a1", "name": "Answer", "parts": [{"text": text}]}],
            }
        },
    }


class Gateway:
    """Gateway falso que registra cada petición."""

    def __init__(self, responder=None):
        self.requests: list[httpx.Request] = []
        self.responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.responder:
            return self.responder(request)
        if request.method == "GET" and request.url.path.endswith("agent-card.json"):
            return httpx.Response(200, json={"name": "Horizonte Soporte", "url": AGENT_URL,
                                             "capabilities": {"streaming": False}})
        return httpx.Response(200, json=task_result("hola"))

    def client(self):
        return WorkIQA2AClient(http=httpx.AsyncClient(transport=httpx.MockTransport(self)))


def test_build_send_message_v1_shape():
    body = build_send_message("¿Qué reuniones tengo hoy?", None, "Europe/Madrid")
    assert body["jsonrpc"] == "2.0" and body["method"] == "SendMessage"
    msg = body["params"]["message"]
    assert msg["role"] == "ROLE_USER"
    assert msg["parts"] == [{"text": "¿Qué reuniones tengo hoy?"}]
    assert "contextId" not in msg
    expected = int(datetime.now(ZoneInfo("Europe/Madrid")).utcoffset().total_seconds() // 60)
    assert msg["metadata"]["Location"] == {"timeZoneOffset": expected, "timeZone": "Europe/Madrid"}


async def test_default_agent_posts_to_gateway_with_v1_header():
    gw = Gateway()
    client = gw.client()
    reply = await client.send_message("tok", "hola")
    req = gw.requests[0]
    assert req.method == "POST" and str(req.url) == GATEWAY_URL
    assert req.headers["A2A-Version"] == "1.0"
    assert req.headers["Authorization"] == "Bearer tok"
    assert (reply.text, reply.context_id, reply.state) == ("hola", "ctx-1", "TASK_STATE_COMPLETED")
    await client.aclose()


async def test_agent_card_resolved_once_and_context_reused():
    gw = Gateway()
    client = gw.client()
    first = await client.send_message("tok", "uno", agent_id=AGENT)
    await client.send_message("tok", "dos", agent_id=AGENT, context_id=first.context_id)

    methods = [(r.method, str(r.url)) for r in gw.requests]
    assert methods == [
        ("GET", f"{GATEWAY_URL}{AGENT}/.well-known/agent-card.json"),
        ("POST", AGENT_URL),
        ("POST", AGENT_URL),
    ]
    second_body = json.loads(gw.requests[2].content)
    assert second_body["params"]["message"]["contextId"] == "ctx-1"
    await client.aclose()


async def test_403_raises_with_hint():
    gw = Gateway(lambda r: httpx.Response(403, text="Forbidden"))
    client = gw.client()
    with pytest.raises(A2AError) as info:
        await client.send_message("tok", "hola")
    assert "facturación" in str(info.value)
    assert info.value.exchange.status_code == 403
    await client.aclose()


async def test_jsonrpc_error_raises():
    gw = Gateway(lambda r: httpx.Response(200, json={"jsonrpc": "2.0", "id": "1",
                                                     "error": {"code": -32601, "message": "Method not found"}}))
    client = gw.client()
    with pytest.raises(A2AError, match="-32601"):
        await client.send_message("tok", "hola")
    await client.aclose()


def test_extract_text_falls_back_to_status_message():
    result = {"task": {"status": {"state": "TASK_STATE_INPUT_REQUIRED",
                                  "message": {"role": "ROLE_AGENT", "parts": [{"text": "¿Cuántas oficinas?"}]}}}}
    assert extract_text(result) == "¿Cuántas oficinas?"
    assert extract_text({"message": {"parts": [{"text": "a"}, {"text": "b"}]}}) == "ab"


V1_CARD = {
    "name": "Horizonte Soporte",
    "description": "Agente de Copilot Studio",
    "version": "1.0.0",
    "capabilities": {"streaming": True},
    "supportedInterfaces": [
        {"url": "https://example.test/rest", "protocolBinding": "HTTP+JSON", "protocolVersion": "1.0"},
        {"url": "https://example.test/v03", "protocolBinding": "JSONRPC", "protocolVersion": "0.3"},
        {"url": "https://example.test/v1", "protocolBinding": "JSONRPC", "protocolVersion": "1.0",
         "tenant": "tenant-abc"},
    ],
}


def test_resolve_interface_v1_prefers_jsonrpc_1x():
    assert resolve_interface(V1_CARD) == ("https://example.test/v1", "JSONRPC", "1.0", "tenant-abc")
    assert resolve_interface({"url": "https://old.test", "name": "x"})[0] == "https://old.test"
    snake = {"supported_interfaces": [{"url": "https://s.test", "protocol_binding": "jsonrpc", "protocol_version": "1.0"}]}
    assert resolve_interface(snake) == ("https://s.test", "JSONRPC", "1.0", None)
    assert resolve_interface({"name": "sin interfaces"}) is None


async def test_v1_card_routes_to_interface_and_forwards_tenant():
    def responder(request):
        if request.method == "GET":
            return httpx.Response(200, json=V1_CARD)
        return httpx.Response(200, json=task_result("P1"))

    gw = Gateway(responder)
    client = gw.client()
    reply = await client.send_message("tok", "Tres oficinas bloqueadas", agent_id=AGENT)
    post = gw.requests[1]
    assert str(post.url) == "https://example.test/v1"
    assert json.loads(post.content)["params"]["tenant"] == "tenant-abc"
    assert reply.text == "P1"
    card = await client.get_agent_card("tok", AGENT)
    assert (card.binding, card.protocol_version, card.streaming) == ("JSONRPC", "1.0", True)
    await client.aclose()


async def test_card_without_interfaces_reports_fields():
    gw = Gateway(lambda r: httpx.Response(200, json={"name": "x", "skills": []}))
    client = gw.client()
    with pytest.raises(A2AError, match="Campos recibidos") as info:
        await client.get_agent_card("tok", AGENT)
    assert info.value.exchange.response == {"name": "x", "skills": []}
    await client.aclose()


async def test_gateway_default_agent_card():
    gw = Gateway(lambda r: httpx.Response(200, json={
        "name": "Work IQ", "description": "Agente por defecto",
        "supportedInterfaces": [{"url": GATEWAY_URL, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}]}))
    client = gw.client()
    card = await client.get_agent_card("tok", None)
    assert str(gw.requests[0].url) == f"{GATEWAY_URL}.well-known/agent-card.json"
    assert (card.name, card.url, card.agent_id) == ("Work IQ", GATEWAY_URL, "")
    # El envío al agente por defecto no usa la tarjeta: sigue yendo al gateway.
    gw.responder = lambda r: httpx.Response(200, json=task_result("hola"))
    await client.send_message("tok", "hola")
    assert str(gw.requests[-1].url) == GATEWAY_URL
    await client.aclose()


# ── SendStreamingMessage ──────────────────────────────────────────────────

def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps({'jsonrpc': '2.0', 'id': '1', 'result': e})}\n\n" for e in events).encode()


GATEWAY_STREAM = sse(
    {"task": {"id": "t1", "contextId": "ctx-9", "status": {"state": "TASK_STATE_SUBMITTED"}}},
    {"statusUpdate": {"taskId": "t1", "contextId": "ctx-9", "status": {"state": "TASK_STATE_WORKING"}}},
    {"statusUpdate": {"taskId": "t1", "contextId": "ctx-9", "status": {
        "state": "TASK_STATE_WORKING", "message": {"role": "ROLE_AGENT", "parts": [{"text": "Just a sec…"}]}}}},
    {"artifactUpdate": {"artifact": {"artifactId": "a1", "name": "Answer", "parts": [{"text": "Tramo "}]},
                        "append": True, "lastChunk": False}},
    {"artifactUpdate": {"artifact": {"artifactId": "a1", "name": "Answer", "parts": [{"text": "B"}]},
                        "append": True, "lastChunk": False}},
    # Al final el gateway reenvía el artefacto completo (append=false), con los enlaces.
    {"artifactUpdate": {"artifact": {"artifactId": "a1", "name": "Answer", "parts": [
        {"text": "Tramo B [doc](https://contoso.sharepoint.com/doc.docx)"},
        {"data": {"displayName": "General"}, "mediaType": "application/vnd.ms-workiq.sensitivity-label"}]},
        "append": False, "lastChunk": False}},
    {"statusUpdate": {"taskId": "t1", "contextId": "ctx-9", "status": {"state": "TASK_STATE_COMPLETED"}}},
)


def stream_gateway(content=GATEWAY_STREAM, status=200, ctype="text/event-stream"):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"name": "x", "url": AGENT_URL, "capabilities": {"streaming": True}})
        return httpx.Response(status, content=content, headers={"content-type": ctype})
    return Gateway(respond)


async def test_streaming_reports_status_deltas_and_full_reply():
    gw = stream_gateway()
    client = gw.client()
    updates = []

    async def on_update(u):
        updates.append((u.kind, u.text))

    reply = await client.send_streaming_message("tok", "hola", agent_id=AGENT, on_update=on_update)
    body = json.loads(gw.requests[-1].content)
    assert body["method"] == "SendStreamingMessage"
    assert gw.requests[-1].headers["Accept"] == "text/event-stream"
    assert updates == [("status", "Just a sec…"), ("delta", "Tramo "), ("delta", "B"),
                       ("replace", "Tramo B [doc](https://contoso.sharepoint.com/doc.docx)")]
    assert reply.text == "Tramo B [doc](https://contoso.sharepoint.com/doc.docx)"
    assert (reply.context_id, reply.task_id, reply.state) == ("ctx-9", "t1", "TASK_STATE_COMPLETED")
    assert reply.exchange.response["stream"]["events"] == 7
    await client.aclose()


async def test_streaming_without_final_artifact_joins_deltas():
    gw = stream_gateway(sse(
        {"task": {"id": "t1", "contextId": "c", "status": {"state": "TASK_STATE_SUBMITTED"}}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "Ho"}]}, "append": True}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "la"}]}, "append": True}},
        {"statusUpdate": {"taskId": "t1", "status": {"state": "TASK_STATE_COMPLETED"}}},
    ))
    client = gw.client()
    reply = await client.send_streaming_message("tok", "hola")
    assert reply.text == "Hola" and reply.state == "TASK_STATE_COMPLETED"
    await client.aclose()


async def test_streaming_keeps_earlier_message_when_final_artifact_restarts():
    # Copilot responde en dos mensajes (apartados 1-2 y, tras usar una aptitud, el 3); el gateway reenvía cada
    # uno completo con append=false. El segundo no debe borrar el primero.
    gw = stream_gateway(sse(
        {"task": {"id": "t1", "contextId": "c", "status": {"state": "TASK_STATE_SUBMITTED"}}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "## 1. Correos"}]}, "append": True}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "## 1. Correos\n## 2. Incidencia"}]},
                            "append": False}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "## 3. Sales"}]}, "append": True}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [
            {"text": "## 3. Salesforce"}, {"data": {"url": "https://x"}, "mediaType": "application/json"}]},
            "append": False}},
        {"statusUpdate": {"taskId": "t1", "status": {"state": "TASK_STATE_COMPLETED"}}},
    ))
    client = gw.client()
    reply = await client.send_streaming_message("tok", "hola")
    assert reply.text == "## 1. Correos\n## 2. Incidencia\n\n## 3. Salesforce"
    await client.aclose()


async def test_streaming_cumulative_final_artifact_replaces_previous():
    gw = stream_gateway(sse(
        {"task": {"id": "t1", "contextId": "c", "status": {"state": "TASK_STATE_SUBMITTED"}}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "## 1. Correos"}]}, "append": False}},
        {"artifactUpdate": {"artifact": {"artifactId": "a1", "parts": [{"text": "## 1. Correos\n## 2. Incidencia"}]},
                            "append": False}},
        {"statusUpdate": {"taskId": "t1", "status": {"state": "TASK_STATE_COMPLETED"}}},
    ))
    client = gw.client()
    reply = await client.send_streaming_message("tok", "hola")
    assert reply.text == "## 1. Correos\n## 2. Incidencia"
    await client.aclose()


async def test_streaming_server_answering_json_is_accepted():
    gw = stream_gateway(json.dumps(task_result("sin stream")).encode(), ctype="application/json")
    client = gw.client()
    seen = []

    async def on_update(u):
        seen.append(u.kind)

    reply = await client.send_streaming_message("tok", "hola", on_update=on_update)
    assert reply.text == "sin stream" and seen == ["replace"]
    await client.aclose()


async def test_streaming_jsonrpc_error_counts_events():
    gw = stream_gateway(
        sse({"task": {"id": "t1", "contextId": "c", "status": {"state": "TASK_STATE_SUBMITTED"}}})
        + b'data: {"jsonrpc": "2.0", "id": "1", "error": {"code": -32603, "message": "boom"}}\n\n')
    client = gw.client()
    with pytest.raises(A2AError) as info:
        await client.send_streaming_message("tok", "hola")
    assert "boom" in str(info.value) and info.value.stream_events == 1
    await client.aclose()


async def test_streaming_http_error_has_no_events():
    gw = stream_gateway(b"Forbidden", status=403, ctype="text/plain")
    client = gw.client()
    with pytest.raises(A2AError) as info:
        await client.send_streaming_message("tok", "hola")
    assert info.value.stream_events == 0 and info.value.exchange.status_code == 403
    await client.aclose()
