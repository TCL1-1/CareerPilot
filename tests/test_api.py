from fastapi.testclient import TestClient

import app.api.main as main
from app.llm import ChatResult
from tests.conftest import FakeLLM, call


def test_chat_streams_sse_events(monkeypatch):
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: base.model_copy(
        update={"database_url": "", "redis_url": "", "siliconflow_api_key": ""}))
    fake = FakeLLM([
        ChatResult(tool_calls=[call("add_application", '{"company": "北辰数据", "position": "后端"}')]),
        ChatResult(content="已添加"),
    ])
    monkeypatch.setattr(main, "LLMGateway", lambda s: fake)
    client = TestClient(main.create_app())

    assert client.get("/api/health").json()["status"] == "ok"
    assert {"id": "r001", "title": "林一舟"} in client.get("/api/resumes").json()

    with client.stream("POST", "/api/chat", json={"message": "加一下北辰数据", "resume_id": "r001"}) as r:
        body = "".join(r.iter_text())
    events = [ln.split(":", 1)[1].strip() for ln in body.splitlines() if ln.startswith("event:")]
    assert events[0] == "session" and events[-1] == "done"
    assert {"tool_call", "tool_result", "token", "final"} <= set(events)

    sid = next(ln for ln in body.splitlines() if ln.startswith("data:") and "session_id" in ln)
    sid = sid.split('"session_id": "')[1].split('"')[0]
    apps = client.get(f"/api/sessions/{sid}/applications").json()
    assert apps[0]["company"] == "北辰数据"
