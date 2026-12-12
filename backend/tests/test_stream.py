import json

from app.core import killswitch, llm
from app.services import agent
from app.settings import settings

from conftest import ScriptedClaude, text_resp, tool_resp


def sse(resp):
    assert resp.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[6:]) for line in resp.text.split("\n\n") if line.startswith("data: ")]


def test_agent_emits_progress_events(db):
    seen = []
    claude = ScriptedClaude(tool_resp("search_memory", {"query": "x"}), text_resp("done"))
    out = agent.chat(db, "look it up", "e1", claude_create=claude, on_event=lambda kind, **d: seen.append((kind, d)))
    kinds = [k for k, _ in seen]
    assert kinds[0] == "route" and seen[0][1]["route"] == "claude"
    assert ("tool", {"name": "search_memory"}) in seen
    assert kinds.count("step") == 2  # two calls to Claude
    assert out["reply"] == "done"


def test_stream_endpoint_sends_progress_then_done(client, monkeypatch):
    monkeypatch.setattr(llm, "create_claude_message", ScriptedClaude(tool_resp("list_tasks", {}), text_resp("Nothing open.")))
    events = sse(client.post("/api/chat/stream", json={"message": "what tasks do I have?"}))
    kinds = [e["type"] for e in events]
    assert kinds[0] == "route" and "tool" in kinds and kinds[-1] == "done"
    assert events[-1]["reply"] == "Nothing open." and events[-1]["tool_calls"][0]["tool"] == "list_tasks"


def test_stream_reports_errors_as_events(client, monkeypatch):
    def boom(_r):
        raise RuntimeError("Claude sign-in missing or invalid")

    monkeypatch.setattr(llm, "create_claude_message", boom)
    events = sse(client.post("/api/chat/stream", json={"message": "hello"}))
    assert events[-1]["type"] == "error" and events[-1]["status"] == 502 and "sign-in" in events[-1]["detail"]


def test_stream_respects_kill_switch_and_budget(client, monkeypatch):
    killswitch.set_paused(True)
    try:
        assert sse(client.post("/api/chat/stream", json={"message": "hi"}))[-1]["status"] == 423
    finally:
        killswitch.set_paused(False)
    monkeypatch.setattr(settings, "daily_budget_usd", 0.0)
    assert sse(client.post("/api/chat/stream", json={"message": "Plan my Saturday"}))[-1]["status"] == 429


def test_stream_unexpected_failure_is_generic_and_logged(client, monkeypatch):
    def explode(*a, **k):
        raise ValueError("secret internals")

    monkeypatch.setattr(agent, "chat", explode)
    last = sse(client.post("/api/chat/stream", json={"message": "hi"}))[-1]
    assert last["status"] == 500 and "secret internals" not in last["detail"]
    assert "secret internals" in settings.audit_path.read_text(encoding="utf-8")


def test_stream_rejects_cross_site_posts(client):
    r = client.post("/api/chat/stream", json={"message": "hi"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_stream_local_route(client, monkeypatch):
    monkeypatch.setattr(llm, "chat_local", lambda req: {"content": "local reply"})
    events = sse(client.post("/api/chat/stream", json={"message": "about my bank", "local_only": False}))
    assert events[0] == {"type": "route", "route": "local"} and events[-1]["reply"] == "local reply"
