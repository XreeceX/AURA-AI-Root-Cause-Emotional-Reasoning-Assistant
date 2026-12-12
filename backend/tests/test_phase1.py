import json
from datetime import datetime

from app.core import llm
from app.models import Event, Memory
from app.services import agent, memory as mem, tools
from app.services.calendar import LocalCalendar

from conftest import ScriptedClaude, text_resp, tool_resp


# ---------- memory ----------

def test_memory_search_and_private_tagging(db):
    a = mem.remember(db, "My sister Priya likes jazz")
    b = mem.remember(db, "Doctor said my health check is on Friday")
    assert a.sensitivity == "normal" and b.sensitivity == "private"
    assert [m.id for m in mem.search(db, "jazz", include_private=False)] == [a.id]
    assert mem.search(db, "doctor health", include_private=False) == []  # private hidden from cloud
    assert [m.id for m in mem.search(db, "doctor", include_private=True)] == [b.id]


def test_memory_forget_removes_from_search(db):
    m = mem.remember(db, "Favourite colour is green")
    assert mem.forget(db, m.id)
    assert mem.search(db, "green", include_private=True) == []


def test_search_survives_odd_input(db):
    mem.remember(db, "pizza night")
    assert mem.search(db, 'pizza" OR *', include_private=True)  # no FTS syntax error


# ---------- calendar ----------

def test_calendar_conflicts(db):
    cal = LocalCalendar(db)
    cal.create_event("Gym", datetime(2026, 12, 14, 18), datetime(2026, 12, 14, 19))
    assert len(cal.find_conflicts(datetime(2026, 12, 14, 18, 30), datetime(2026, 12, 14, 19, 30))) == 1
    assert cal.find_conflicts(datetime(2026, 12, 14, 19), datetime(2026, 12, 14, 20)) == []


def test_event_end_before_start_is_rejected(db):
    out = tools.execute(db, "create_event", {"title": "x", "start": "2026-12-14T10:00:00", "end": "2026-12-14T09:00:00"})
    assert "error" in out


# ---------- permission tiers ----------

def test_tier2_waits_for_approval_then_runs(db):
    m = mem.remember(db, "temporary note")
    out = tools.execute(db, "forget", {"memory_id": m.id})
    assert out["status"] == "pending_approval"
    assert db.get(Memory, m.id) is not None  # nothing happened yet
    tools.decide(db, out["approval_id"], approve=True)
    assert db.get(Memory, m.id) is None


def test_rejected_approval_does_nothing(db):
    m = mem.remember(db, "keep me")
    ap_id = tools.execute(db, "forget", {"memory_id": m.id})["approval_id"]
    tools.decide(db, ap_id, approve=False)
    assert db.get(Memory, m.id) is not None


def test_approval_cannot_be_decided_twice(db):
    m = mem.remember(db, "once")
    ap_id = tools.execute(db, "forget", {"memory_id": m.id})["approval_id"]
    tools.decide(db, ap_id, True)
    try:
        tools.decide(db, ap_id, True)
        assert False, "should raise"
    except ValueError:
        pass


def test_unknown_tool_and_bad_args(db):
    assert "error" in tools.execute(db, "format_disk", {})
    assert "error" in tools.execute(db, "create_event", {"title": "x"})  # missing start/end


def test_cloud_tool_never_returns_private_memory(db):
    mem.remember(db, "my bank pin hint is cat")
    assert tools.execute(db, "search_memory", {"query": "bank pin"}, cloud=True)["results"] == []


# ---------- agent loop ----------

def test_agent_uses_tools_and_replies(db):
    claude = ScriptedClaude(
        tool_resp("remember", {"text": "User prefers window seats", "kind": "preference"}),
        text_resp("Noted: window seats."),
    )
    out = agent.chat(db, "I always prefer window seats", "s1", claude_create=claude)
    assert out["route"] == "claude" and out["reply"] == "Noted: window seats."
    assert [c["tool"] for c in out["tool_calls"]] == ["remember"]
    assert mem.search(db, "window", include_private=False)
    # the second request carried the tool result back
    assert claude.requests[1]["messages"][-1]["content"][0]["type"] == "tool_result"


def test_agent_surfaces_pending_approval(db):
    m = mem.remember(db, "old")
    claude = ScriptedClaude(tool_resp("forget", {"memory_id": m.id}), text_resp("Waiting for your approval."))
    out = agent.chat(db, "forget the old note", "s2", claude_create=claude)
    assert len(out["pending_approvals"]) == 1
    assert db.get(Memory, m.id) is not None


def test_private_message_never_reaches_claude(db, monkeypatch):
    claude = ScriptedClaude()
    monkeypatch.setattr(llm, "chat_local", lambda req: {"content": "local answer"})
    out = agent.chat(db, "Help me with my bank statement", "s3", claude_create=claude)
    assert out["route"] == "local" and out["reply"] == "local answer"
    assert claude.requests == []


def test_private_turns_are_not_replayed_to_claude(db, monkeypatch):
    monkeypatch.setattr(llm, "chat_local", lambda req: {"content": "secret local answer"})
    agent.chat(db, "Question about my bank balance", "s4", claude_create=ScriptedClaude())
    claude = ScriptedClaude(text_resp("ok"))
    agent.chat(db, "Plan my Saturday", "s4", claude_create=claude)
    sent = json.dumps(claude.requests[0]["messages"])
    assert "bank" not in sent and "secret local answer" not in sent


def test_cloud_payload_has_redacted_text_and_no_private_profile(db):
    claude = ScriptedClaude(text_resp("ok"))
    agent.chat(db, "Email bob@example.com about lunch", "s5", claude_create=claude)
    sent = json.dumps(claude.requests[0])
    assert "bob@example.com" not in sent and "[EMAIL]" in sent
    assert "never_send_topics" not in sent


def test_agent_step_limit(db):
    claude = ScriptedClaude(*[tool_resp("search_memory", {"query": "x"}, tid=f"t{i}") for i in range(agent.MAX_STEPS + 2)])
    out = agent.chat(db, "loop forever", "s6", claude_create=claude)
    assert "too many steps" in out["reply"]


# ---------- HTTP layer & security ----------

def test_bad_host_rejected(client):
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 403


def test_cross_site_post_blocked(client):
    r = client.post("/api/memory", json={"text": "x"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_same_origin_post_allowed(client):
    r = client.post("/api/memory", json={"text": "remember this"}, headers={"origin": "http://127.0.0.1:8000"})
    assert r.status_code == 200 and r.json()["text"] == "remember this"


def test_chat_endpoint_and_approval_flow(client, db, monkeypatch):
    m = mem.remember(db, "to delete")
    claude = ScriptedClaude(tool_resp("forget", {"memory_id": m.id}), text_resp("queued"))
    monkeypatch.setattr(llm, "create_claude_message", claude)
    r = client.post("/api/chat", json={"message": "forget the note", "session_id": "web1"})
    assert r.status_code == 200 and r.json()["pending_approvals"]
    pending = client.get("/api/approvals").json()
    assert len(pending) == 1
    assert client.post(f"/api/approvals/{pending[0]['id']}/approve").status_code == 200
    assert client.post(f"/api/approvals/{pending[0]['id']}/approve").status_code == 409
    assert client.get("/api/memory").json() == []


def test_chat_reports_missing_credentials_cleanly(client, monkeypatch):
    def boom(_req):
        raise RuntimeError("Claude sign-in missing or invalid")

    monkeypatch.setattr(llm, "create_claude_message", boom)
    r = client.post("/api/chat", json={"message": "hello"})
    assert r.status_code == 502 and "sign-in" in r.json()["detail"]
