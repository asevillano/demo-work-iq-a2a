from fastapi.testclient import TestClient

from orquestador.main import app


def test_unconfigured_server(monkeypatch):
    for name in ("ORCH_APP_ID", "ORCH_CLIENT_SECRET", "AZURE_OPENAI_ENDPOINT"):
        monkeypatch.setenv(name, "")
    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["configured"] is False and cfg["routerMode"] == "rules" and cfg["routerModel"] == ""
        assert {t["key"] for t in cfg["targets"]} == {"workiq", "operativa", "soporte", "renovaciones"}
        assert all(t["description"] for t in cfg["targets"])
        r = client.post("/api/chat", json={"message": "hola", "conversation_id": "c1"})
        assert r.status_code == 503
        assert client.get("/").status_code == 200


def test_configured_server_requires_bearer(monkeypatch):
    monkeypatch.setenv("TENANT_ID", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    monkeypatch.setenv("ORCH_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.setenv("ORCH_CLIENT_SECRET", "x")
    monkeypatch.setenv("ROUTER_MODE", "rules")
    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["configured"] is True
        assert cfg["scope"] == "api://11111111-2222-3333-4444-555555555555/access_as_user"
        assert "ORCH_CLIENT_SECRET" not in str(cfg) and "x" not in cfg.values()
        r = client.post("/api/chat", json={"message": "hola", "conversation_id": "c1"})
        assert r.status_code == 401
        r = client.post("/api/chat", json={"message": "hola", "conversation_id": "c1", "target": "otro"})
        assert r.status_code == 422


def test_chat_stream_emits_live_trace(monkeypatch):
    import json as _json

    from orquestador.auth import User
    from orquestador.router import Orchestrator
    from workiq.a2a import A2AReply, Exchange
    from workiq.config import Target

    monkeypatch.setenv("TENANT_ID", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    monkeypatch.setenv("ORCH_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.setenv("ORCH_CLIENT_SECRET", "x")
    monkeypatch.setenv("ROUTER_MODE", "rules")

    class FakeAuth:
        async def authenticate(self, authorization):
            return User("oid-1", "Admin", "admin@contoso", "assertion")

        async def workiq_token(self, user):
            return "workiq-token"

    class FakeA2A:
        async def send_message(self, token, text, agent_id=None, context_id=None):
            assert token == "workiq-token"
            return A2AReply(f"respuesta de {agent_id or 'copilot'}", "ctx", "t", "TASK_STATE_COMPLETED", [],
                            Exchange("POST", "https://x", {}, 200, {}, 120))

    targets = {"workiq": Target("workiq", "Microsoft Copilot", None, "M365"),
               "soporte": Target("soporte", "Horizonte Soporte", "T_sop", "incidencias")}

    with TestClient(app) as client:
        app.state.auth = FakeAuth()
        app.state.orchestrator = Orchestrator(FakeA2A(), targets, mode="rules")
        body = {"message": "Revisa mis correos y prepara la incidencia", "conversation_id": "c1"}
        with client.stream("POST", "/api/chat/stream", json=body, headers={"Authorization": "Bearer t"}) as r:
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
            events = [_json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]

    kinds = [e["type"] for e in events]
    assert kinds == ["status", "call_start", "call_end", "status", "call_start", "call_end", "final"]
    assert events[1]["label"] == "Microsoft Copilot" and events[4]["label"] == "Horizonte Soporte"
    assert "respuesta de copilot" in events[4]["question"]  # Soporte recibe lo que encontró Copilot
    assert events[-1]["answer"].count("**") >= 4 and len(events[-1]["trace"]) == 2


def test_chat_stream_requires_bearer(monkeypatch):
    monkeypatch.setenv("TENANT_ID", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    monkeypatch.setenv("ORCH_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.setenv("ORCH_CLIENT_SECRET", "x")
    monkeypatch.setenv("ROUTER_MODE", "rules")
    with TestClient(app) as client:
        r = client.post("/api/chat/stream", json={"message": "hola", "conversation_id": "c1"})
        assert r.status_code == 401
