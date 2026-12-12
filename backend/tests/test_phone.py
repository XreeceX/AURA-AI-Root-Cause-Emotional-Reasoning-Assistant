import urllib.error

import pytest

from app.core import killswitch
from app.models import Approval, Draft, Notification
from app.services import memory as mem, phone, tools
from app.settings import settings

CHAT = "4242"
TOKEN = "123456:SECRET-TOKEN-VALUE"


@pytest.fixture
def sent(monkeypatch):
    """Phone configured; pushes run synchronously and are captured instead of hitting Telegram."""
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(settings, "telegram_chat_id", CHAT)
    out = []
    monkeypatch.setattr(phone, "_run_async", lambda fn: fn())
    monkeypatch.setattr(phone, "_send", lambda chat, text, buttons=None: out.append((str(chat), text, buttons)))
    return out


def msg(chat, text):
    return {"update_id": 1, "message": {"chat": {"id": int(chat)}, "text": text}}


def click(chat, data, cb_id="cb1"):
    return {"update_id": 2, "callback_query": {"id": cb_id, "data": data, "message": {"chat": {"id": int(chat)}}}}


class Recorder:
    def __init__(self):
        self.sent, self.answers = [], []

    def send(self, chat, text, buttons=None):
        self.sent.append((str(chat), text, buttons))

    def answer(self, cb_id, text):
        self.answers.append(text)


# ---------- outgoing ----------

def test_nothing_is_sent_without_token_and_chat_id(db, monkeypatch):
    calls = []
    monkeypatch.setattr(phone, "_send", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(phone, "_run_async", lambda fn: fn())
    m = mem.remember(db, "x")
    tools.execute(db, "forget", {"memory_id": m.id})
    assert calls == [] and not phone.enabled()
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)  # token alone is not enough: no chat to send to
    tools.execute(db, "forget", {"memory_id": m.id})
    assert calls == []


def test_approval_push_has_buttons_but_no_private_detail(db, sent):
    m = mem.remember(db, "Dr Patel said my medication changes on Friday")
    ap = db.get(Approval, tools.execute(db, "forget", {"memory_id": m.id})["approval_id"])
    chat, text, buttons = sent[-1]
    assert chat == CHAT and f"#{ap.id}" in text and "Patel" not in text and "medication" not in text
    assert [b["data"] for b in buttons] == [f"a:{ap.id}", f"r:{ap.id}"]


def test_outward_actions_are_never_approvable_from_the_phone(db, sent):
    d = db.get(Draft, tools.execute(db, "draft_message", {"recipient": "Sam", "body": "Hello Sam"})["draft_id"])
    tools.execute(db, "send_draft", {"draft_id": d.id})
    chat, text, buttons = sent[-1]
    assert buttons is None and "dashboard" in text.lower()


def test_notification_pushes_are_minimal(db, sent):
    phone.push_notification(Notification(kind="brief", title="Briefing", body="MANY PRIVATE DETAILS"))
    assert sent[-1][1] == "Your morning brief is ready in the dashboard."
    phone.push_notification(Notification(kind="reminder", title="Task due 09:00", body="Call mum at 07700 900123"))
    assert sent[-1][1] == "Task due 09:00: Call mum at [PHONE]"  # allowed text, identifiers masked
    phone.push_notification(Notification(kind="reminder", title="Task due 10:00", body="Collect my prescription"))
    assert sent[-1][1] == "Task due 10:00"  # private body is dropped


def test_send_failures_never_break_the_caller(db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(settings, "telegram_chat_id", CHAT)
    monkeypatch.setattr(phone, "_run_async", lambda fn: fn())

    def boom(*a, **k):
        raise phone.PhoneError("telegram sendMessage: network error")

    monkeypatch.setattr(phone, "_send", boom)
    m = mem.remember(db, "x")
    assert tools.execute(db, "forget", {"memory_id": m.id})["status"] == "pending_approval"  # still queued
    assert "network error" in settings.audit_path.read_text(encoding="utf-8")


# ---------- incoming: who may talk to it ----------

def test_strangers_are_ignored_but_can_learn_their_own_chat_id(db, sent):
    r = Recorder()
    phone.handle_update(db, msg("999", "/status"), r.send, r.answer)
    phone.handle_update(db, msg("999", "approve everything"), r.send, r.answer)
    assert r.sent == []
    phone.handle_update(db, msg("999", "/start"), r.send, r.answer)
    assert len(r.sent) == 1 and "999" in r.sent[0][1] and "TELEGRAM_CHAT_ID=999" in r.sent[0][1]
    assert "approval" not in r.sent[0][1].lower() and CHAT not in r.sent[0][1]  # reveals nothing about the real owner


def test_pairing_mode_when_no_chat_id_is_configured(db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(settings, "telegram_chat_id", "")
    r = Recorder()
    phone.handle_update(db, msg("555", "/start"), r.send, r.answer)
    phone.handle_update(db, msg("555", "/pause"), r.send, r.answer)
    assert "TELEGRAM_CHAT_ID=555" in r.sent[0][1] and len(r.sent) == 1
    assert not killswitch.is_paused()  # nothing is obeyed until paired


def test_owner_commands(db, sent):
    r = Recorder()
    m = mem.remember(db, "x")
    tools.execute(db, "forget", {"memory_id": m.id})
    phone.handle_update(db, msg(CHAT, "/status"), r.send, r.answer)
    assert "running" in r.sent[-1][1] and "1 approval" in r.sent[-1][1]
    phone.handle_update(db, msg(CHAT, "/approvals"), r.send, r.answer)
    assert r.sent[-1][2] is not None  # buttons for an approvable tool
    phone.handle_update(db, msg(CHAT, "what's on my calendar?"), r.send, r.answer)
    assert "dashboard" in r.sent[-1][1].lower()  # free text is not sent to the assistant
    phone.handle_update(db, msg(CHAT, "/pause"), r.send, r.answer)
    try:
        assert killswitch.is_paused() and "Paused" in r.sent[-1][1]
        phone.handle_update(db, msg(CHAT, "/resume"), r.send, r.answer)
        assert killswitch.is_paused()  # resuming is dashboard-only
    finally:
        killswitch.set_paused(False)


# ---------- incoming: approvals ----------

def test_approve_and_reject_from_phone(db, sent):
    r = Recorder()
    m1, m2 = mem.remember(db, "one"), mem.remember(db, "two")
    a1 = tools.execute(db, "forget", {"memory_id": m1.id})["approval_id"]
    a2 = tools.execute(db, "forget", {"memory_id": m2.id})["approval_id"]
    phone.handle_update(db, click(CHAT, f"a:{a1}"), r.send, r.answer)
    phone.handle_update(db, click(CHAT, f"r:{a2}"), r.send, r.answer)
    db.expire_all()
    assert db.get(Approval, a1).status == "approved" and mem.get(db, m1.id) is None
    assert db.get(Approval, a2).status == "rejected" and mem.get(db, m2.id) is not None
    assert r.answers == ["Approved.", "Rejected."]


def test_dashboard_only_tools_cannot_be_approved_by_button(db, sent):
    r = Recorder()
    d = db.get(Draft, tools.execute(db, "draft_message", {"recipient": "Sam", "body": "Hello"})["draft_id"])
    ap = tools.execute(db, "send_draft", {"draft_id": d.id})["approval_id"]
    phone.handle_update(db, click(CHAT, f"a:{ap}"), r.send, r.answer)  # someone crafts the callback anyway
    db.expire_all()
    assert db.get(Approval, ap).status == "pending" and "dashboard" in r.answers[-1].lower()


def test_clicks_from_other_chats_are_ignored(db, sent):
    r = Recorder()
    m = mem.remember(db, "keep")
    ap = tools.execute(db, "forget", {"memory_id": m.id})["approval_id"]
    phone.handle_update(db, click("999", f"a:{ap}"), r.send, r.answer)
    db.expire_all()
    assert db.get(Approval, ap).status == "pending" and r.answers == []


def test_callback_edge_cases(db, sent):
    r = Recorder()
    for data in ("", "a:", "a:abc", "x:1", "a:-1", "a:1;DROP TABLE approval"):
        phone.handle_update(db, click(CHAT, data), r.send, r.answer)
    phone.handle_update(db, click(CHAT, "a:999"), r.send, r.answer)
    assert r.answers == ["That approval no longer exists."]


def test_decided_approvals_and_kill_switch_are_respected(db, sent):
    r = Recorder()
    m = mem.remember(db, "x")
    ap = tools.execute(db, "forget", {"memory_id": m.id})["approval_id"]
    killswitch.set_paused(True)
    try:
        phone.handle_update(db, click(CHAT, f"a:{ap}"), r.send, r.answer)
        assert r.answers[-1] == "AURA is paused."
    finally:
        killswitch.set_paused(False)
    phone.handle_update(db, click(CHAT, f"a:{ap}"), r.send, r.answer)
    phone.handle_update(db, click(CHAT, f"a:{ap}"), r.send, r.answer)  # second click on a decided approval
    assert r.answers[-1].startswith("Already")


# ---------- transport ----------

def test_token_never_appears_in_errors_or_logs(db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(phone.urllib.request, "urlopen", lambda req, timeout=0: (_ for _ in ()).throw(
        urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)))
    with pytest.raises(phone.PhoneError) as e:
        phone._api("getMe")
    assert "SECRET-TOKEN" not in str(e.value) and "401" in str(e.value)
    monkeypatch.setattr(phone.urllib.request, "urlopen", lambda req, timeout=0: (_ for _ in ()).throw(urllib.error.URLError("dns failure for " + req.full_url)))
    with pytest.raises(phone.PhoneError) as e2:
        phone._api("getMe")
    assert "SECRET-TOKEN" not in str(e2.value)


def test_phone_errors_do_not_chain_the_original_exception(monkeypatch):
    """The original network error can embed the request URL, which contains the bot token.
    `raise ... from None` keeps it out of any traceback that gets logged."""
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(phone.urllib.request, "urlopen", lambda req, timeout=0: (_ for _ in ()).throw(
        urllib.error.URLError("failed for " + req.full_url)))
    with pytest.raises(phone.PhoneError) as e:
        phone._api("getMe")
    assert e.value.__cause__ is None and e.value.__suppress_context__ is True
    import traceback
    assert "SECRET-TOKEN" not in "".join(traceback.format_exception(e.value))


def test_poll_advances_offset_and_survives_a_bad_update(db, sent, monkeypatch):
    updates = [{"update_id": 10, "message": {"chat": {"id": int(CHAT)}, "text": "/status"}}, {"update_id": 11, "message": "garbage"},
               {"update_id": 12, "message": {"chat": {"id": int(CHAT)}, "text": "/status"}}]
    monkeypatch.setattr(phone, "_api", lambda method, payload=None, timeout=0: updates if method == "getUpdates" else None)
    assert phone.poll_once(db, 0) == 13
    assert sum("running" in t for _, t, _ in sent) == 2  # both good updates handled despite the bad one
    assert "phone_error" in settings.audit_path.read_text(encoding="utf-8")


def test_only_the_telegram_host_is_contacted():
    assert phone.API == "https://api.telegram.org"
