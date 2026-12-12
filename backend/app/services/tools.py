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

from ..core import audit, killswitch, privacy
from ..core.profile import load_profile, looks_private, private_topics
from ..models import Approval, Draft
from . import memory as memory_svc
from . import jobs as jobs_svc
from . import lookups, phone
from . import style as style_svc
from . import tasks as tasks_svc
from .calendar import get_calendar
from .mail import get_mail

READ, REVERSIBLE, CONFIRM = 0, 1, 2


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _fmt(e) -> Dict[str, Any]:
    return {"id": e.id, "title": e.title, "start": e.start.isoformat(), "end": e.end.isoformat(), "notes": e.notes,
            "private": e.private}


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


def t_get_style_examples(db, a, cloud):
    samples = style_svc.similar(db, a.get("topic", ""), a.get("audience"), limit=5, include_private=not cloud)
    guide = style_svc.guide_text()
    if cloud:
        examples = style_svc.cloud_examples(samples)
        guide = guide[:3000]
    else:
        examples = [{"audience": s.audience, "text": s.text[:style_svc.MAX_EXAMPLE_CHARS]} for s in samples]
    return {"style_guide": guide or "(no style guide yet)", "examples": examples}


def t_draft_message(db, a, cloud):
    body = a["body"].strip()
    if not body:
        raise ValueError("empty body")
    d = Draft(kind=a.get("kind", "email"), recipient=a.get("recipient", ""), subject=a.get("subject", ""),
              body=body, original_body=body, private=looks_private(body, a.get("subject", "")))
    db.add(d)
    db.commit()
    db.refresh(d)
    return {"draft_id": d.id, "note": "Saved as a draft. It has NOT been sent. The user can edit it in the dashboard."}


def t_send_draft(db, a, cloud):
    d = db.get(Draft, int(a["draft_id"]))
    if not d or d.status != "draft":
        raise ValueError("draft not found or already handled")
    result = get_mail(db).send(d)  # raises NotConfigured until an account is connected
    d.status = "sent"
    db.add(d)
    db.commit()
    return {"sent": True, **result}


def _task(t) -> Dict[str, Any]:
    return {"id": t.id, "title": t.title, "due": t.due.isoformat() if t.due else None, "done": t.done, "private": t.private}


def _job(j) -> Dict[str, Any]:
    return {"id": j.id, "company": j.company, "role": j.role, "location": j.location, "status": j.status,
            "fit_score": j.fit_score, "url": j.url, "notes": j.notes, "private": j.private}


def t_add_task(db, a, cloud):
    due = _dt(a["due"]) if a.get("due") else None
    return {"created": _task(tasks_svc.add(db, a["title"], due))}


def t_list_tasks(db, a, cloud):
    return {"tasks": [_task(t) for t in tasks_svc.list_open(db)]}


def t_complete_task(db, a, cloud):
    t = tasks_svc.complete(db, int(a["task_id"]))
    return {"completed": _task(t)} if t else {"error": "task not found"}


def t_add_job(db, a, cloud):
    return {"saved": _job(jobs_svc.add(db, a["company"], a["role"], a.get("location", ""), a.get("url", ""), a.get("notes", "")))}


def t_list_jobs(db, a, cloud):
    return {"jobs": [_job(j) for j in jobs_svc.list_jobs(db, a.get("status"))]}


def t_update_job(db, a, cloud):
    j = jobs_svc.update(db, int(a["job_id"]), a.get("status"), a.get("notes"))
    return {"updated": _job(j)} if j else {"error": "job not found"}


# Fields that hold free text written by you or imported from outside. Only these are
# screened (dates, ids and numbers are left alone: the phone-number pattern would mangle ISO dates).
TEXT_KEYS = {"title", "text", "notes", "company", "role", "location", "body", "subject", "recipient", "summary", "url"}
WITHHELD = "[withheld: private]"


def sanitize_for_cloud(obj: Any, topics) -> Any:
    """Apply the privacy router to everything a tool returns before Claude sees it.

    Calendar events, tasks, jobs and drafts have no private flag of their own, so
    free text that mentions a never-send topic (or a secret value) is withheld, and
    emails / phone numbers / ids in it are masked.
    """
    if isinstance(obj, dict):
        # Privacy is per item: if the title says "health check", its notes are private too,
        # even when the notes alone would not trip the router.
        texts = [v for k, v in obj.items() if k in TEXT_KEYS and isinstance(v, str)]
        item_is_private = obj.get("private") is True or any(privacy.decide(t, topics).route == "local" for t in texts)
        return {k: (_screen(v, topics, item_is_private) if k in TEXT_KEYS and isinstance(v, str) else sanitize_for_cloud(v, topics))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_for_cloud(v, topics) for v in obj]
    return obj


def _screen(value: str, topics, item_is_private: bool) -> str:
    return WITHHELD if item_is_private else privacy.decide(value, topics).text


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
        "description": "Permanently delete one memory by id. Find the id yourself first with search_memory; never ask the user for it. Once you have the id, call this tool immediately: the system itself asks for the user's approval.",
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
        "description": "Delete a calendar event by id. Find the id yourself first with list_events over a wide date range (e.g. the next 60 days); never ask the user for it. Once you have the id, call this tool immediately: do NOT ask the user to confirm in your reply, because the system itself asks for their approval.",
        "schema": _obj({"event_id": _I}, ["event_id"]),
    },
}


def t_search_places(db, a, cloud):
    return {"places": lookups.search_places(a["query"], a.get("near", ""), int(a.get("limit", 5)))}


def t_search_jobs(db, a, cloud):
    return {"jobs": lookups.search_jobs(a["query"], a.get("location", ""), int(a.get("limit", 5)))}


# Tools that contact an outside website. Hidden from the model unless web lookups are enabled.
WEB_TOOLS = {"search_places", "search_jobs"}

REGISTRY.update({
    "search_places": {
        "tier": READ, "fn": t_search_places,
        "description": "Search OpenStreetMap for places such as restaurants, cafes or venues near a named area. "
                       "Returns names, addresses and map links only (no ratings or opening hours). Sends only the search words to openstreetmap.org.",
        "schema": _obj({"query": _S, "near": _S, "limit": _I}, ["query"]),
    },
    "search_jobs": {
        "tier": READ, "fn": t_search_jobs,
        "description": "Search public job boards (remotive.com, arbeitnow.com) for openings. Returns title, company, location, salary and link. "
                       "Sends only the search words. Use add_job to save any the user likes.",
        "schema": _obj({"query": _S, "location": _S, "limit": _I}, ["query"]),
    },
    "get_style_examples": {
        "tier": READ, "fn": t_get_style_examples,
        "description": "Get the user's writing style guide and similar past messages they wrote. Call this BEFORE drafting any email or message so it sounds like them.",
        "schema": _obj({"topic": _S, "audience": _S}, ["topic"]),
    },
    "draft_message": {
        "tier": REVERSIBLE, "fn": t_draft_message,
        "description": "Save an email or message as a draft for the user to review. Does not send anything.",
        "schema": _obj({"kind": {"type": "string", "enum": ["email", "message"]}, "recipient": _S, "subject": _S, "body": _S}, ["recipient", "body"]),
    },
    "send_draft": {
        "tier": CONFIRM, "fn": t_send_draft,
        "description": "Send a saved draft. Requires the user's approval.",
        "schema": _obj({"draft_id": _I}, ["draft_id"]),
    },
})


REGISTRY.update({
    "add_task": {
        "tier": REVERSIBLE, "fn": t_add_task,
        "description": "Add a task or reminder for the user. `due` is optional ISO 8601 local time.",
        "schema": _obj({"title": _S, "due": _S}, ["title"]),
    },
    "list_tasks": {
        "tier": READ, "fn": t_list_tasks,
        "description": "List the user's open tasks and reminders, soonest due first.",
        "schema": _obj({}, []),
    },
    "complete_task": {
        "tier": REVERSIBLE, "fn": t_complete_task,
        "description": "Mark a task as done. Find its id yourself first with list_tasks; never ask the user for it.",
        "schema": _obj({"task_id": _I}, ["task_id"]),
    },
    "add_job": {
        "tier": REVERSIBLE, "fn": t_add_job,
        "description": "Save a job opportunity to the user's job tracker. A fit score against their profile is computed.",
        "schema": _obj({"company": _S, "role": _S, "location": _S, "url": _S, "notes": _S}, ["company", "role"]),
    },
    "list_jobs": {
        "tier": READ, "fn": t_list_jobs,
        "description": "List tracked jobs, best fit first. Optional status filter: saved, applied, interview, offer, rejected, withdrawn.",
        "schema": _obj({"status": _S}, []),
    },
    "update_job": {
        "tier": REVERSIBLE, "fn": t_update_job,
        "description": "Update a tracked job's status and/or notes.",
        "schema": _obj({"job_id": _I, "status": _S, "notes": _S}, ["job_id"]),
    },
})


def claude_tool_defs():
    return [{"name": n, "description": t["description"], "input_schema": t["schema"]} for n, t in REGISTRY.items()
            if lookups.enabled() or n not in WEB_TOOLS]


def _summarize(db: Session, name: str, args: Dict[str, Any]) -> str:
    if name == "forget":
        m = memory_svc.get(db, int(args.get("memory_id", 0)))
        return f'Forget memory #{args.get("memory_id")}: "{m.text if m else "(not found)"}"'
    if name == "delete_event":
        e = get_calendar(db).get_event(int(args.get("event_id", 0)))
        return f'Delete event #{args.get("event_id")}: "{e.title if e else "(not found)"}"' + (f" at {e.start:%a %d %b %H:%M}" if e else "")
    if name == "send_draft":
        d = db.get(Draft, int(args.get("draft_id", 0)))
        if d:
            return f'Send {d.kind} to {d.recipient or "(no recipient)"}: "{d.subject or d.body[:60]}"'
    return f"{name} {args}"


def _run(db: Session, name: str, args: Dict[str, Any], cloud: bool) -> Dict[str, Any]:
    try:
        return REGISTRY[name]["fn"](db, args, cloud)
    except (KeyError, ValueError, TypeError) as e:
        return {"error": f"invalid arguments: {e}"}
    except RuntimeError as e:  # e.g. no mail account connected, web lookups off
        return {"error": str(e)}


def execute(db: Session, name: str, args: Dict[str, Any], cloud: bool = True) -> Dict[str, Any]:
    """Run a tool call from the agent, applying the permission tier."""
    if name not in REGISTRY:
        return {"error": f"unknown tool {name}"}
    tier = REGISTRY[name]["tier"]
    if tier > READ and killswitch.is_paused():
        return {"error": "AURA is paused (kill switch). No actions are allowed until it is resumed."}
    if tier == CONFIRM:
        ap = Approval(tool=name, args=args, summary=_summarize(db, name, args))
        db.add(ap)
        db.commit()
        db.refresh(ap)
        audit.log("approval_requested", approval_id=ap.id, tool=name, summary=ap.summary)
        phone.push_approval(ap)
        return {"status": "pending_approval", "approval_id": ap.id,
                "message": "Queued for the user's approval. Do not retry; tell the user it is waiting."}
    result = _run(db, name, args, cloud)
    audit.log("tool", tool=name, tier=tier, ok="error" not in result, args=args)
    # What goes back to Claude is screened; local callers see everything. Public web results are not
    # the user's data, and screening them would hide e.g. a job ad that mentions "visa sponsorship".
    if cloud and name not in WEB_TOOLS:
        result = sanitize_for_cloud(result, private_topics(load_profile()))
    return result


def list_approvals(db: Session, status: str = "pending"):
    return list(db.exec(select(Approval).where(Approval.status == status).order_by(Approval.id)).all())


def decide(db: Session, approval_id: int, approve: bool) -> Approval:
    ap = db.get(Approval, approval_id)
    if not ap:
        raise LookupError("approval not found")
    if ap.status != "pending":
        raise ValueError(f"already {ap.status}")
    if approve:
        killswitch.ensure_running()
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
