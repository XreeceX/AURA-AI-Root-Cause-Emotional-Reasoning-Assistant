"""Phone alerts and approvals over Telegram (optional, inert without a token).

Telegram's servers see these messages, and the Bot API is not end-to-end encrypted, so this
channel is deliberately thin:
  * AURA obeys ONE chat (TELEGRAM_CHAT_ID). Everyone else is ignored, except that /start from an
    unknown chat is answered with that chat's own id so you can pair (it reveals nothing else).
  * Messages carry no private detail: approvals say "Approval #4: forget" plus buttons, never the
    memory text; reminders include their text only if it passes the privacy screen; the brief is
    announced, not sent.
  * Only tools in PHONE_APPROVE_TOOLS can be approved from the phone. Outward-facing actions such
    as sending a draft must be approved in the dashboard.
  * Free text is NOT sent to the assistant: your conversations never pass through Telegram.
  * The kill switch can be turned ON from the phone (/pause); resuming needs the dashboard.
  * The bot token is part of the request URL, so errors here never include URLs.
"""
import json
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from ..core import audit, gate, killswitch, privacy
from ..core.profile import load_profile, private_topics
from ..settings import settings

API = "https://api.telegram.org"
POLL_SECONDS = 25


class PhoneError(RuntimeError):
    pass


def polling_enabled() -> bool:
    return bool(settings.telegram_bot_token.strip())


def enabled() -> bool:
    """Pushes are sent only when both the token and your chat id are set."""
    return polling_enabled() and bool(settings.telegram_chat_id.strip())


def approvable_tools() -> set:
    return {t.strip() for t in settings.phone_approve_tools.split(",") if t.strip()}


def _api(method: str, payload: Optional[Dict[str, Any]] = None, timeout: int = POLL_SECONDS + 10) -> Any:
    url = f"{API}/bot{settings.telegram_bot_token.strip()}/{method}"
    req = urllib.request.Request(url, data=json.dumps(payload or {}).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        raise PhoneError(f"telegram {method}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise PhoneError(f"telegram {method}: network error") from None
    if not body.get("ok"):
        raise PhoneError(f"telegram {method}: {body.get('description', 'error')}")
    return body.get("result")


def _run_async(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, name="aura-phone-push", daemon=True).start()


def _send(chat_id: Any, text: str, buttons: Optional[List[Dict[str, str]]] = None) -> None:
    payload: Dict[str, Any] = {"chat_id": chat_id, "text": text}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": b["text"], "callback_data": b["data"]} for b in buttons]]}
    _api("sendMessage", payload, timeout=15)


def _safely(fn: Callable[[], None]) -> None:
    try:
        fn()
    except Exception as e:  # a phone problem must never break the action that triggered it
        audit.log("phone_error", error=str(e)[:200])


# ---------- outgoing ----------

def _approval_buttons(approval_id: int) -> List[Dict[str, str]]:
    return [{"text": "Approve", "data": f"a:{approval_id}"}, {"text": "Reject", "data": f"r:{approval_id}"}]


def push_approval(approval) -> None:
    if not enabled():
        return
    if approval.tool in approvable_tools():
        text, buttons = f"Approval #{approval.id}: {approval.tool}. Details are in the dashboard.", _approval_buttons(approval.id)
    else:
        text, buttons = f"Approval #{approval.id} ({approval.tool}) is waiting. Open the dashboard to review it.", None
    _run_async(lambda: _safely(lambda: _send(settings.telegram_chat_id, text, buttons)))


def push_notification(n) -> None:
    if not enabled():
        return
    if n.kind == "brief":
        text = "Your morning brief is ready in the dashboard."
    else:
        body = n.body or ""
        private = gate.classify(body, private_topics(load_profile())).route == "local" if body else False
        text = f"{n.title}" + (f": {privacy.redact(body)[0]}" if body and not private else "")
    _run_async(lambda: _safely(lambda: _send(settings.telegram_chat_id, text)))


# ---------- incoming ----------

def _help() -> str:
    return ("AURA phone commands:\n/status  what is pending\n/approvals  list approvals that can be decided here\n"
            "/pause  turn the kill switch ON (resume from the dashboard)\n"
            "Chat and details stay in the dashboard.")


def handle_update(db, update: Dict[str, Any], send: Callable = None, answer: Callable = None) -> None:
    """Process one Telegram update. `send`/`answer` are injectable for tests."""
    from . import tools  # local import: tools imports this module

    send = send or _send
    answer = answer or (lambda cb_id, text: _api("answerCallbackQuery", {"callback_query_id": cb_id, "text": text}, timeout=15))
    allowed = settings.telegram_chat_id.strip()

    msg = update.get("message")
    if msg:
        chat_id, text = str((msg.get("chat") or {}).get("id", "")), (msg.get("text") or "").strip()
        if not allowed or chat_id != allowed:
            if text.startswith("/start"):
                send(chat_id, f"This bot is private. Your chat id is {chat_id}. To pair it, put TELEGRAM_CHAT_ID={chat_id} in AURA's .env and restart.")
            return  # everyone else is ignored
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        if cmd == "/status":
            pending = tools.list_approvals(db)
            send(chat_id, f"AURA is {'PAUSED' if killswitch.is_paused() else 'running'}. {len(pending)} approval(s) pending.")
        elif cmd == "/approvals":
            pending = tools.list_approvals(db)
            if not pending:
                send(chat_id, "Nothing is waiting.")
            for ap in pending[:10]:
                ok = ap.tool in approvable_tools()
                send(chat_id, f"Approval #{ap.id}: {ap.tool}." + ("" if ok else " Dashboard only."), _approval_buttons(ap.id) if ok else None)
        elif cmd == "/pause":
            killswitch.set_paused(True)
            audit.log("kill_switch", paused=True, via="phone")
            send(chat_id, "Paused. Resume from the dashboard.")
        else:
            send(chat_id, _help())
        return

    cb = update.get("callback_query")
    if cb:
        chat_id = str(((cb.get("message") or {}).get("chat") or {}).get("id", ""))
        if not allowed or chat_id != allowed:
            return
        kind, _, raw_id = (cb.get("data") or "").partition(":")
        if kind not in ("a", "r") or not raw_id.isdigit():
            return
        approval_id = int(raw_id)
        from ..models import Approval

        ap = db.get(Approval, approval_id)
        if not ap:
            return answer(cb["id"], "That approval no longer exists.")
        if kind == "a" and ap.tool not in approvable_tools():
            return answer(cb["id"], "Open the dashboard to approve this one.")
        try:
            done = tools.decide(db, approval_id, kind == "a")
        except killswitch.Paused:
            return answer(cb["id"], "AURA is paused.")
        except ValueError as e:
            return answer(cb["id"], str(e).capitalize() + ".")
        audit.log("phone_decision", approval_id=approval_id, status=done.status)
        answer(cb["id"], f"{done.status.capitalize()}.")


def poll_once(db, offset: int) -> int:
    updates = _api("getUpdates", {"offset": offset, "timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]})
    for u in updates:
        offset = max(offset, u["update_id"] + 1)
        try:
            handle_update(db, u)
        except Exception as e:
            audit.log("phone_error", error=str(e)[:200])
    return offset


# ---------- background thread ----------

_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def _loop() -> None:
    from ..db import get_session

    offset, failures = 0, 0
    while not _stop.is_set():
        try:
            with get_session() as db:
                offset = poll_once(db, offset)
            failures = 0
        except Exception as e:
            failures += 1
            audit.log("phone_error", error=str(e)[:200])
            _stop.wait(min(60, 2 ** failures))


def start() -> None:
    global _thread
    if not polling_enabled() or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="aura-phone", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
