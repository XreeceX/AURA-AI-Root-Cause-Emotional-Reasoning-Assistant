"""Tool registry with permission tiers, and the approval queue.

Tiers (see docs/ARCHITECTURE.md):
  0  read-only                       runs automatically
  1  reversible, private to you      runs automatically, logged
  2  outward-facing or hard to undo  goes to the approval queue first

`execute` is the ONLY way the agent changes anything, so every action passes
through one place that applies the tier rules and writes the audit log.
"""
from datetime import datetime
from typing import Any, Callable, Dict

from sqlmodel import Session, select

from ..core import audit
from ..models import Approval
from . import memory as memory_svc
from .calendar import get_calendar

READ, REVERSIBLE, CONFIRM = 0, 1, 2


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _fmt(e) -> Dict[str, Any]:
    return {"id": e.id, "title": e.title, "start": e.start.isoformat(), "end": e.end.isoformat(), "notes": e.notes}


# ---------- tool implementations: (db, args, cloud) -> dict ----------

def t_search_memory(db, a, cloud):
    hits = memory_svc.search(db, a["query"], include_private=not cloud)
    return {"results": [{"id": m.id, "text": m.text, "kind": m.kind} for m in hits]}


def t_remember(db, a, cloud):
    m = memory_svc.remember(db, a["text"], a.get("kind", "fact"))
    return {"saved": True, "id": m.id}


def t_forget(db, a, cloud):
    return {"deleted": memory_svc.forget(db, int(a["memory_id"]))}


def t_list_events(db, a, cloud):
    events = get_calendar(db).list_events(_dt(a["start"]), _dt(a["end"]))
    return {"events": [_fmt(e) for e in events]}


def t_create_event(db, a, cloud):
    cal = get_calendar(db)
    start, end = _dt(a["start"]), _dt(a["end"])
    conflicts = cal.find_conflicts(start, end)
    e = cal.create_event(a["title"], start, end, a.get("notes", ""))
    return {"created": _fmt(e), "conflicts_with": [_fmt(c) for c in conflicts]}


def t_delete_event(db, a, cloud):
    return {"deleted": get_calendar(db).delete_event(int(a["event_id"]))}


def _obj(props: Dict[str, Any], required):
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_S = {"type": "string"}
_I = {"type": "integer"}

REGISTRY: Dict[str, Dict[str, Any]] = {
    "search_memory": {
        "tier": READ, "fn": t_search_memory,
        "description": "Search the user's long-term memory (facts, preferences, people, notes) for a topic.",
        "schema": _obj({"query": _S}, ["query"]),
    },
    "remember": {
        "tier": REVERSIBLE, "fn": t_remember,
        "description": "Save a durable fact, preference or note about the user to long-term memory.",
        "schema": _obj({"text": _S, "kind": {"type": "string", "enum": ["fact", "preference", "person", "note"]}}, ["text"]),
    },
    "forget": {
        "tier": CONFIRM, "fn": t_forget,
        "description": "Permanently delete one memory by id. Requires the user's approval.",
        "schema": _obj({"memory_id": _I}, ["memory_id"]),
    },
    "list_events": {
        "tier": READ, "fn": t_list_events,
        "description": "List calendar events overlapping a time range. Times are ISO 8601 local time, e.g. 2026-12-14T09:00:00.",
        "schema": _obj({"start": _S, "end": _S}, ["start", "end"]),
    },
    "create_event": {
        "tier": REVERSIBLE, "fn": t_create_event,
        "description": "Create an event on the user's own calendar. Check for conflicts first with list_events. Times are ISO 8601 local time.",
        "schema": _obj({"title": _S, "start": _S, "end": _S, "notes": _S}, ["title", "start", "end"]),
    },
    "delete_event": {
        "tier": CONFIRM, "fn": t_delete_event,
        "description": "Delete a calendar event by id. Requires the user's approval.",
        "schema": _obj({"event_id": _I}, ["event_id"]),
    },
}


def claude_tool_defs():
    return [{"name": n, "description": t["description"], "input_schema": t["schema"]} for n, t in REGISTRY.items()]


def _summarize(db: Session, name: str, args: Dict[str, Any]) -> str:
    if name == "forget":
        m = memory_svc.get(db, int(args.get("memory_id", 0)))
        return f'Forget memory #{args.get("memory_id")}: "{m.text if m else "(not found)"}"'
    if name == "delete_event":
        e = get_calendar(db).get_event(int(args.get("event_id", 0)))
        return f'Delete event #{args.get("event_id")}: "{e.title if e else "(not found)"}"' + (f" at {e.start:%a %d %b %H:%M}" if e else "")
    return f"{name} {args}"


def _run(db: Session, name: str, args: Dict[str, Any], cloud: bool) -> Dict[str, Any]:
    try:
        return REGISTRY[name]["fn"](db, args, cloud)
    except (KeyError, ValueError, TypeError) as e:
        return {"error": f"invalid arguments: {e}"}


def execute(db: Session, name: str, args: Dict[str, Any], cloud: bool = True) -> Dict[str, Any]:
    """Run a tool call from the agent, applying the permission tier."""
    if name not in REGISTRY:
        return {"error": f"unknown tool {name}"}
    tier = REGISTRY[name]["tier"]
    if tier == CONFIRM:
        ap = Approval(tool=name, args=args, summary=_summarize(db, name, args))
        db.add(ap)
        db.commit()
        db.refresh(ap)
        audit.log("approval_requested", approval_id=ap.id, tool=name, summary=ap.summary)
        return {"status": "pending_approval", "approval_id": ap.id,
                "message": "Queued for the user's approval. Do not retry; tell the user it is waiting."}
    result = _run(db, name, args, cloud)
    audit.log("tool", tool=name, tier=tier, ok="error" not in result, args=args)
    return result


def list_approvals(db: Session, status: str = "pending"):
    return list(db.exec(select(Approval).where(Approval.status == status).order_by(Approval.id)).all())


def decide(db: Session, approval_id: int, approve: bool) -> Approval:
    ap = db.get(Approval, approval_id)
    if not ap:
        raise LookupError("approval not found")
    if ap.status != "pending":
        raise ValueError(f"already {ap.status}")
    ap.decided_at = datetime.now()
    if not approve:
        ap.status = "rejected"
    else:
        result = _run(db, ap.tool, ap.args, cloud=False)
        ap.result = result
        ap.status = "failed" if "error" in result else "approved"
    db.add(ap)
    db.commit()
    db.refresh(ap)
    audit.log("approval_decided", approval_id=ap.id, tool=ap.tool, status=ap.status)
    return ap
