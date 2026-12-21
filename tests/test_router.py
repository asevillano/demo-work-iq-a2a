import json
from types import SimpleNamespace

import httpx

from orquestador.router import Conversation, Orchestrator
from workiq.a2a import WorkIQA2AClient
from workiq.config import Target

TARGETS = {
    "workiq": Target("workiq", "Work IQ", None, "M365"),
    "operativa": Target("operativa", "Horizonte Operativa", "T_op", "procedimientos"),
    "soporte": Target("soporte", "Horizonte Soporte", "T_sop", "incidencias"),
}
REPLIES = {"workiq": "Correo de Aadi: tres oficinas bloqueadas, sin alternativa.",
           "operativa": "Tramo B: Gestor Demo y Responsable de Oficina Demo.",
           "soporte": "P1. Borrador no registrado."}


def fake_gateway(log: list):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("agent-card.json"):
            agent = "operativa" if "T_op" in path else "soporte"
            return httpx.Response(200, json={"name": agent, "url": f"https://gw.test/{agent}"})
        key = "workiq" if request.url.host == "workiq.svc.cloud.microsoft" else path.strip("/")
        body = json.loads(request.content)
        log.append((key, body["params"]["message"]["parts"][0]["text"],
                    body["params"]["message"].get("contextId")))
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"task": {
            "id": "t", "contextId": f"ctx-{key}", "status": {"state": "TASK_STATE_COMPLETED"},
            "artifacts": [{"parts": [{"text": REPLIES[key]}]}]}}})
    return WorkIQA2AClient(http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_route_by_rules():
    route = Orchestrator.route_by_rules
    assert route("¿Qué reuniones tengo hoy?") == ["workiq"]
    assert route("¿Quién autoriza 12.500 EUR?") == ["operativa"]
    assert route("Analiza el riesgo de renovación de Contoso") == ["renovaciones"]
    assert route("Tres oficinas bloqueadas, prepara la incidencia") == ["soporte"]
    assert route("hola") == ["workiq"]
    assert set(route("Revisa mis correos y prepara la incidencia")) == {"workiq", "soporte"}


async def test_direct_target_keeps_context_per_agent():
    calls = []
    orch = Orchestrator(fake_gateway(calls), TARGETS, mode="rules")
    conv = Conversation()
    await orch.run("tok", conv, "uno", target="soporte")
    answer, trace, mode = await orch.run("tok", conv, "dos", target="soporte")
    assert mode == "direct" and answer == REPLIES["soporte"]
    assert calls[0][2] is None and calls[1][2] == "ctx-soporte"
    assert conv.contexts == {"soporte": "ctx-soporte"}
    assert trace[0].label == "Horizonte Soporte" and trace[0].exchange is None


async def test_rules_mode_chains_workiq_context():
    calls = []
    orch = Orchestrator(fake_gateway(calls), TARGETS, mode="rules", show_wire=True)
    answer, trace, mode = await orch.run("tok", Conversation(), "Revisa mis correos y prepara la incidencia")
    assert mode == "rules"
    assert [c[0] for c in calls] == ["workiq", "soporte"]
    assert REPLIES["workiq"] in calls[1][1]  # Soporte recibe lo que encontró Work IQ
    assert "Horizonte Soporte" in answer and trace[1].exchange["request"]["method"] == "SendMessage"


class FakeLLM:
    """Simula el tool calling: primero Work IQ, luego Soporte + Operativa en paralelo, luego respuesta."""

    def __init__(self):
        self.calls = []
        steps = [
            [("c1", "consultar_workiq", {"pregunta": "Correos sobre el simulador"})],
            [("c2", "consultar_soporte", {"pregunta": "3 oficinas bloqueadas sin alternativa"}),
             ("c3", "consultar_operativa", {"pregunta": "¿Quién autoriza 12.500 EUR?"})],
            None,
        ]
        self.steps = iter(steps)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        step = next(self.steps)
        if step is None:
            message = SimpleNamespace(content="Resumen final", tool_calls=None)
        else:
            message = SimpleNamespace(content=None, tool_calls=[
                SimpleNamespace(id=i, function=SimpleNamespace(name=n, arguments=json.dumps(a)))
                for i, n, a in step])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


async def test_llm_mode_tool_loop():
    calls = []
    llm = FakeLLM()
    orch = Orchestrator(fake_gateway(calls), TARGETS, mode="llm", llm=llm, deployment="gpt-5-mini")
    conv = Conversation()
    answer, trace, mode = await orch.run("tok", conv, "Revisa mis correos y prepara la incidencia")

    assert (answer, mode) == ("Resumen final", "llm")
    assert [e.target for e in trace] == ["workiq", "soporte", "operativa"]
    assert set(conv.contexts) == {"workiq", "soporte", "operativa"}
    last_messages = llm.calls[-1]["messages"]
    tool_results = [json.loads(m["content"]) for m in last_messages if m["role"] == "tool"]
    assert tool_results == [{"agente": TARGETS[k].label, "respuesta": REPLIES[k]} for k in ("workiq", "soporte", "operativa")]
    assert llm.calls[0]["tools"][0]["function"]["name"] == "consultar_workiq"
    assert conv.history[-1] == {"role": "assistant", "content": "Resumen final"}


async def test_llm_mode_falls_back_to_rules_without_client():
    orch = Orchestrator(fake_gateway([]), TARGETS, mode="llm", llm=None)
    assert orch.mode == "rules"


async def test_missing_agent_id_is_reported_in_trace():
    targets = dict(TARGETS, soporte=Target("soporte", "Horizonte Soporte", None, "x"))
    orch = Orchestrator(fake_gateway([]), targets, mode="rules")
    answer, trace, _ = await orch.run("tok", Conversation(), "x", target="soporte")
    assert "AGENT_SOPORTE_ID" in trace[0].error and answer.startswith("ERROR")


def test_strip_trailing_offer():
    from orquestador.router import strip_trailing_offer
    body = "Horizonte Soporte\n- Prioridad: P1"
    assert strip_trailing_offer(body + "\n\n¿Deseas que solicite al soporte algún dato adicional?") == body
    assert strip_trailing_offer(body + "\n¿Quieres que te prepare una checklist?\n") == body
    assert strip_trailing_offer(body + "\nSi necesitas más información, indícamelo.") == body
    assert strip_trailing_offer(body + "\n\n(fin)") == body
    assert strip_trailing_offer(body + "\nFin.") == body
    assert strip_trailing_offer(body + "\nFinanciación pendiente") == body + "\nFinanciación pendiente"
    # Peticiones de datos que hace un agente: se conservan.
    keep = body + "\nIndícame cuántas oficinas están afectadas y si hay alternativa."
    assert strip_trailing_offer(keep) == keep
    keep2 = body + "\n¿Cuántas oficinas están afectadas?"
    assert strip_trailing_offer(keep2) == keep2
    assert strip_trailing_offer("¿Quieres que lo haga?") == "¿Quieres que lo haga?"  # nunca deja vacío


async def test_llm_retries_once_on_credential_error():
    class CredentialUnavailableError(Exception):
        pass

    llm = FakeLLM()
    real_create = llm.create
    state = {"failed": False}

    async def flaky(**kwargs):
        if not state["failed"]:
            state["failed"] = True
            raise CredentialUnavailableError("Failed to invoke the Azure CLI")
        return await real_create(**kwargs)

    llm.chat.completions.create = flaky
    orch = Orchestrator(fake_gateway([]), TARGETS, mode="llm", llm=llm, deployment="gpt-5-mini")
    answer, _, _ = await orch.run("tok", Conversation(), "Revisa mis correos y prepara la incidencia")
    assert answer == "Resumen final" and state["failed"]


async def test_llm_mode_emits_live_events():
    events = []

    async def sink(event):
        events.append(event)

    orch = Orchestrator(fake_gateway([]), TARGETS, mode="llm", llm=FakeLLM(), deployment="gpt-5-mini")
    answer, trace, _ = await orch.run("tok", Conversation(), "Revisa mis correos y prepara la incidencia", sink=sink)

    kinds = [e["type"] for e in events]
    assert kinds[0] == "status" and "decidiendo" in events[0]["text"]
    starts = [e for e in events if e["type"] == "call_start"]
    ends = {e["id"]: e for e in events if e["type"] == "call_end"}
    assert [s["target"] for s in starts] == ["workiq", "soporte", "operativa"]
    assert set(ends) == {s["id"] for s in starts} == {0, 1, 2}
    # Cada call_start llega antes que su call_end, y el call_end trae la respuesta y el tiempo.
    for s in starts:
        assert events.index(s) < events.index(ends[s["id"]])
        assert ends[s["id"]]["answer"] == REPLIES[s["target"]] and "elapsed_ms" in ends[s["id"]]
    assert any(e["type"] == "status" and "Horizonte Soporte y Horizonte Operativa" in e.get("text", "") for e in events)
    assert answer == "Resumen final" and len(trace) == 3


async def test_direct_and_error_calls_emit_call_end():
    events = []

    async def sink(event):
        events.append(event)

    targets = dict(TARGETS, soporte=Target("soporte", "Horizonte Soporte", None, "x"))
    orch = Orchestrator(fake_gateway([]), targets, mode="rules")
    await orch.run("tok", Conversation(), "hola", target="soporte", sink=sink)
    assert [e["type"] for e in events] == ["status", "call_start", "call_end"]
    assert "AGENT_SOPORTE_ID" in events[-1]["error"]


def test_strip_trailing_offer_is_logged(caplog):
    import logging

    from orquestador.router import strip_trailing_offer
    with caplog.at_level(logging.INFO, logger="orquestador"):
        strip_trailing_offer("Microsoft Copilot\n- Dato\n¿Quieres que te prepare un resumen?")
    assert "Quitado el párrafo final" in caplog.text and "resumen" in caplog.text


# ── Streaming hacia los agentes ───────────────────────────────────────────

def streaming_gateway(log: list, fail_stream: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("agent-card.json"):
            return httpx.Response(200, json={"name": "soporte", "url": "https://gw.test/soporte"})
        body = json.loads(request.content)
        log.append(body["method"])
        if body["method"] == "SendMessage":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"task": {
                "id": "t", "contextId": "ctx-sync", "status": {"state": "TASK_STATE_COMPLETED"},
                "artifacts": [{"parts": [{"text": "P1 (sin streaming)."}]}]}}})
        if fail_stream:
            return httpx.Response(400, json={"error": "streaming no admitido"})
        events = [
            {"task": {"id": "t", "contextId": "ctx-st", "status": {"state": "TASK_STATE_SUBMITTED"}}},
            {"statusUpdate": {"taskId": "t", "status": {"state": "TASK_STATE_WORKING", "message": {
                "parts": [{"text": "Just a sec…"}]}}}},
            {"artifactUpdate": {"artifact": {"artifactId": "a", "parts": [{"text": "P1. "}]}, "append": True}},
            {"artifactUpdate": {"artifact": {"artifactId": "a", "parts": [{"text": "Borrador."}]}, "append": True}},
            {"statusUpdate": {"taskId": "t", "status": {"state": "TASK_STATE_COMPLETED"}}},
        ]
        content = "".join(f"data: {json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': e})}\n\n"
                          for e in events)
        return httpx.Response(200, content=content.encode(), headers={"content-type": "text/event-stream"})
    return WorkIQA2AClient(http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_streaming_emits_status_and_partial_text():
    calls, events = [], []

    async def sink(ev):
        events.append(ev)

    orch = Orchestrator(streaming_gateway(calls), TARGETS, mode="rules", streaming=True)
    conv = Conversation()
    answer, trace, _ = await orch.run("tok", conv, "hola", target="soporte", sink=sink)
    assert calls == ["SendStreamingMessage"]
    assert answer == "P1. Borrador." and conv.contexts == {"soporte": "ctx-st"}
    assert {"type": "call_status", "id": 0, "text": "Just a sec…"} in events
    texts = [e["text"] for e in events if e["type"] == "call_text"]
    assert texts and texts[0] == "P1. "
    assert [e["type"] for e in events][-1] == "call_end"


async def test_streaming_falls_back_to_send_message_without_events():
    calls, events = [], []

    async def sink(ev):
        events.append(ev)

    orch = Orchestrator(streaming_gateway(calls, fail_stream=True), TARGETS, mode="rules", streaming=True)
    answer, trace, _ = await orch.run("tok", Conversation(), "hola", target="soporte", sink=sink)
    assert calls == ["SendStreamingMessage", "SendMessage"]
    assert answer == "P1 (sin streaming)." and trace[0].error is None


async def test_streaming_disabled_uses_send_message():
    calls = []
    orch = Orchestrator(streaming_gateway(calls), TARGETS, mode="rules", streaming=False)
    answer, _, _ = await orch.run("tok", Conversation(), "hola", target="soporte")
    assert calls == ["SendMessage"] and answer == "P1 (sin streaming)."


# ── Streaming de la respuesta final (modo Auto) ──────────────────────────

class StreamingLLM:
    """Como FakeLLM, pero con stream=True devuelve trozos como la API de OpenAI."""

    FINAL = ["Agente Soporte: P1.\n", "Agente Operativa: ", "tramo B.\n", "¿Quieres que prepare un resumen?"]

    def __init__(self, stream_fails=False):
        self.calls = []
        self.stream_fails = stream_fails
        self.step = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("stream") and self.stream_fails:
            raise RuntimeError("stream no admitido")
        first = self.step == 0
        if kwargs.get("stream"):
            self.step += 1
            return self._chunks(first)
        self.step += 1
        if first:
            tc = SimpleNamespace(id="c1", function=SimpleNamespace(
                name="consultar_soporte", arguments=json.dumps({"pregunta": "3 oficinas"})))
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tc]))])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="".join(self.FINAL), tool_calls=None))])

    async def _chunks(self, first):
        def chunk(content=None, tool_calls=None):
            return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content,
                                                                                  tool_calls=tool_calls))])
        if first:
            args = json.dumps({"pregunta": "3 oficinas"})
            yield chunk(tool_calls=[SimpleNamespace(index=0, id="c1", function=SimpleNamespace(
                name="consultar_soporte", arguments=args[:5]))])
            yield chunk(tool_calls=[SimpleNamespace(index=0, id=None, function=SimpleNamespace(
                name=None, arguments=args[5:]))])
            return
        yield SimpleNamespace(choices=[])  # Azure envía primero un trozo sin choices (filtros de contenido)
        for part in self.FINAL:
            yield chunk(content=part)


async def test_llm_streaming_sends_answer_text_and_drops_offer():
    calls, events = [], []

    async def sink(ev):
        events.append(ev)

    llm = StreamingLLM()
    orch = Orchestrator(fake_gateway(calls), TARGETS, mode="llm", llm=llm, deployment="m", llm_streaming=True)
    answer, trace, _ = await orch.run("tok", Conversation(), "prepara la incidencia", sink=sink)
    assert [c.get("stream") for c in llm.calls] == [None, True]  # el primer paso, el que reparte, sin streaming
    assert [e.target for e in trace] == ["soporte"]
    assert calls[0][1] == "3 oficinas"  # argumentos reconstruidos a partir de dos trozos
    shown = [e["text"] for e in events if e["type"] == "answer_text"]
    assert shown and all("¿Quieres" not in t for t in shown)  # la última línea no se muestra hasta el final
    assert answer == "Agente Soporte: P1.\nAgente Operativa: tramo B."


async def test_llm_streaming_falls_back_when_stream_unavailable():
    calls = []
    llm = StreamingLLM(stream_fails=True)
    orch = Orchestrator(fake_gateway(calls), TARGETS, mode="llm", llm=llm, deployment="m", llm_streaming=True)
    answer, trace, _ = await orch.run("tok", Conversation(), "prepara la incidencia")
    assert [c.get("stream") for c in llm.calls] == [None, True, None]
    assert answer == "Agente Soporte: P1.\nAgente Operativa: tramo B."


def test_answer_style_changes_format_rules():
    apartados = Orchestrator(None, TARGETS, mode="rules")._system_prompt()
    integrada = Orchestrator(None, TARGETS, mode="rules", answer_style="integrada")._system_prompt()
    agentes = Orchestrator(None, TARGETS, mode="rules", answer_style="agentes")._system_prompt()
    assert "APARTADO NUMERADO POR CADA PARTE" in apartados and "NO menciones a los agentes" in apartados
    assert "ORDEN EN QUE EL USUARIO HIZO SUS PETICIONES" in integrada and "APARTADO NUMERADO" not in integrada
    assert "una sección\n   por agente" in agentes and "ORDEN EN QUE" not in agentes
    for prompt in (apartados, integrada, agentes):
        assert "{" not in prompt.split("Reglas:")[1]
    assert Orchestrator(None, TARGETS, mode="rules", answer_style="otro").answer_style == "apartados"
