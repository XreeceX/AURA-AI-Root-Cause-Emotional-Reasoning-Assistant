import mailbox
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from sqlmodel import select

from app.core import killswitch, llm
from app.models import Draft, StyleSample
from app.services import agent, memory as mem, style, tools, usage
from app.settings import settings

from conftest import ScriptedClaude, text_resp, tool_resp


def with_usage(resp, inp=1000, out=500, model="claude-opus-5-5"):
    resp.usage = SimpleNamespace(input_tokens=inp, output_tokens=out, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    resp.model = model
    return resp


# ---------- spend ----------

def test_cost_math_and_unknown_model_is_priced_conservatively():
    assert usage.cost_usd("claude-opus-5-5", 1_000_000, 0) == 4.0
    assert usage.cost_usd("claude-opus-5-5", 0, 1_000_000) == 20.0
    assert usage.cost_usd("claude-future-9", 1_000_000, 0) == 4.0


def test_record_and_summary(db):
    usage.record(db, with_usage(text_resp("x"), inp=1_000_000, out=0), "claude-opus-5-5")
    s = usage.summary(db)
    assert s["today"] == 4.0 and s["month"] == 4.0


def test_record_ignores_response_without_usage(db):
    usage.record(db, text_resp("x"), "claude-opus-5-5")
    assert usage.summary(db)["today"] == 0


def test_budget_blocks_claude_but_not_local(db, monkeypatch):
    monkeypatch.setattr(settings, "daily_budget_usd", 1.0)
    usage.record(db, with_usage(text_resp("x"), inp=1_000_000, out=0), "claude-opus-5-5")  # $4 > $1
    claude = ScriptedClaude(text_resp("never"))
    with pytest.raises(usage.BudgetExceeded):
        agent.chat(db, "Plan my Saturday", "b1", claude_create=claude)
    assert claude.requests == []
    monkeypatch.setattr(llm, "chat_local", lambda r: {"content": "local ok"})
    assert agent.chat(db, "Plan my Saturday", "b1", claude_create=claude, force_local=True)["reply"] == "local ok"


def test_agent_records_usage_per_call(db):
    claude = ScriptedClaude(with_usage(tool_resp("search_memory", {"query": "x"}), inp=100, out=50), with_usage(text_resp("done"), inp=200, out=60))
    agent.chat(db, "look something up", "b2", claude_create=claude)
    assert usage.summary(db)["today"] > 0


def test_monthly_cap(db, monkeypatch):
    monkeypatch.setattr(settings, "monthly_budget_usd", 1.0)
    usage.record(db, with_usage(text_resp("x"), inp=1_000_000, out=0), "claude-opus-5-5")
    with pytest.raises(usage.BudgetExceeded):
        usage.check_budget(db)


# ---------- kill switch ----------

def test_kill_switch_blocks_everything_but_reads(db, monkeypatch):
    killswitch.set_paused(True)
    try:
        with pytest.raises(killswitch.Paused):
            agent.chat(db, "hello", "k1", claude_create=ScriptedClaude(text_resp("no")))
        assert "error" in tools.execute(db, "remember", {"text": "x"})
        assert "results" in tools.execute(db, "search_memory", {"query": "x"})
        m = mem.remember(db, "keep")
        ap = None
        killswitch.set_paused(False)
        ap = tools.execute(db, "forget", {"memory_id": m.id})["approval_id"]
        killswitch.set_paused(True)
        with pytest.raises(killswitch.Paused):
            tools.decide(db, ap, True)
        tools.decide(db, ap, False)  # rejecting is always allowed
    finally:
        killswitch.set_paused(False)


def test_pause_flag_file(db):
    killswitch.set_paused(True)
    assert settings.paused_path.exists()
    killswitch.set_paused(False)
    assert not killswitch.is_paused()


# ---------- style ----------

def test_private_samples_flagged_and_hidden_from_cloud(db):
    ok = style.add_sample(db, "Hey! Thanks so much for sending that over, really appreciate it.", "casual")
    bad = style.add_sample(db, "Please send my bank statement to the accountant tomorrow morning.", "work")
    assert ok.sensitivity == "normal" and bad.sensitivity == "private"
    cloud = style.similar(db, "bank statement thanks", include_private=False)
    assert all(s.sensitivity == "normal" for s in cloud)
    assert bad.id in [s.id for s in style.similar(db, "bank statement", include_private=True)]


def test_short_and_duplicate_samples_skipped(db):
    assert style.add_sample(db, "ok") is None
    text = "Thanks again for the lovely dinner last night, we had a great time."
    assert style.add_sample(db, text)
    assert style.add_sample(db, text) is None


def test_cloud_examples_are_redacted_and_truncated(db):
    s = style.add_sample(db, "Hi Sam, email me at sam.private@example.com or call +44 7700 900123. " + "x" * 2000)
    out = style.cloud_examples([s])
    assert "sam.private@example.com" not in out[0]["text"] and "[EMAIL]" in out[0]["text"]
    assert len(out[0]["text"]) <= style.MAX_EXAMPLE_CHARS


def test_import_txt_eml_mbox(db, tmp_path):
    (tmp_path / "notes.txt").write_text("Cheers mate, see you Friday at the usual place!\n---\nHello team, please find the report attached for review.", encoding="utf-8")
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "me@example.com", "you@example.com", "Hi"
    m.set_content("Morning! Quick question about Thursday's plan, are we still on?\n\nOn Mon, 1 Jan 2026, Bob wrote:\n> old quoted text that must be dropped")
    (tmp_path / "one.eml").write_bytes(bytes(m))
    box = mailbox.mbox(str(tmp_path / "sent.mbox"))
    box.add(m)
    box.flush()
    r = style.import_path(db, tmp_path, audience="general")
    assert r["added"] >= 3
    texts = [s.text for s in db.exec(select(StyleSample)).all()]
    assert any("Cheers mate" in t for t in texts)
    assert all("old quoted text" not in t and "wrote:" not in t for t in texts)


def test_generate_guide_uses_local_model_and_saves(db):
    style.add_sample(db, "Hey, hope your week is going well! Just checking in about Friday.", "casual")
    seen = {}

    def fake_local(req):
        seen["req"] = req
        return "- Warm, casual tone\n- Ends with exclamation marks"

    guide = style.generate_guide(db, call_local=fake_local)
    assert "casual" in guide and style.guide_text().startswith("- Warm")
    assert seen["req"]["model"] == settings.local_model  # never a cloud model


def test_generate_guide_needs_samples(db):
    with pytest.raises(ValueError):
        style.generate_guide(db, call_local=lambda r: "x")


# ---------- drafts and sending ----------

def test_style_tool_cloud_vs_local(db):
    style.add_sample(db, "Cheers for that, speak soon. Call me on +44 7700 900123 anytime.", "casual")
    style.add_sample(db, "About my medical results, please confirm the appointment time soon.", "work")
    cloud = tools.execute(db, "get_style_examples", {"topic": "soon"}, cloud=True)
    assert len(cloud["examples"]) == 1 and "7700" not in cloud["examples"][0]["text"]
    local = tools.execute(db, "get_style_examples", {"topic": "medical"}, cloud=False)
    assert any("medical" in e["text"] for e in local["examples"])


def test_draft_tool_saves_unsent_draft(db):
    out = tools.execute(db, "draft_message", {"recipient": "Sam", "subject": "Friday", "body": "Hi Sam, are we still on for Friday?"})
    d = db.get(Draft, out["draft_id"])
    assert d.status == "draft" and d.original_body == d.body


def test_send_draft_waits_then_fails_cleanly_without_mail_account(db):
    d = db.get(Draft, tools.execute(db, "draft_message", {"recipient": "Sam", "body": "Hello there Sam"})["draft_id"])
    out = tools.execute(db, "send_draft", {"draft_id": d.id})
    assert out["status"] == "pending_approval"
    ap = tools.decide(db, out["approval_id"], True)
    assert ap.status == "failed" and "No mail account" in ap.result["error"]
    db.refresh(d)
    assert d.status == "draft"  # still there, nothing lost


def test_agent_drafts_in_style_flow(db):
    claude = ScriptedClaude(
        tool_resp("get_style_examples", {"topic": "dinner invite"}, tid="a"),
        tool_resp("draft_message", {"recipient": "Sam", "subject": "Dinner", "body": "Hey Sam! Dinner Friday?"}, tid="b"),
        text_resp("Draft saved for your review."),
    )
    out = agent.chat(db, "Write Sam a dinner invite", "d1", claude_create=claude)
    assert [c["tool"] for c in out["tool_calls"]] == ["get_style_examples", "draft_message"]
    drafts = db.exec(select(Draft)).all()
    assert len(drafts) == 1 and drafts[0].recipient == "Sam" and drafts[0].status == "draft"


# ---------- HTTP ----------

def test_usage_and_pause_endpoints(client):
    assert client.get("/api/usage").json()["paused"] is False
    assert client.post("/api/pause", json={"paused": True}).json()["paused"] is True
    r = client.post("/api/chat", json={"message": "hi"})
    assert r.status_code == 423
    client.post("/api/pause", json={"paused": False})
    assert client.get("/api/usage").json()["paused"] is False


def test_chat_budget_returns_429(client, db, monkeypatch):
    monkeypatch.setattr(settings, "daily_budget_usd", 0.0)
    r = client.post("/api/chat", json={"message": "Plan my Saturday"})
    assert r.status_code == 429 and "budget" in r.json()["detail"].lower()


def test_draft_api_edit_discard_send(client, db):
    did = tools.execute(db, "draft_message", {"recipient": "Sam", "subject": "S", "body": "original text here"})["draft_id"]
    assert len(client.get("/api/drafts").json()) == 1
    r = client.put(f"/api/drafts/{did}", json={"body": "my edited text"}).json()
    assert r["body"] == "my edited text" and r["original_body"] == "original text here"
    sent = client.post(f"/api/drafts/{did}/send")
    assert sent.status_code == 200 and sent.json()["status"] == "pending_approval"
    assert client.post(f"/api/drafts/{did}/discard").json() == {"discarded": True}
    assert client.get("/api/drafts").json() == []
    assert client.put(f"/api/drafts/{did}", json={"body": "x"}).status_code == 404
