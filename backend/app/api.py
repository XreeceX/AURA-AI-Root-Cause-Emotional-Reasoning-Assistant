"""HTTP layer: thin. Validates input, calls services, shapes output."""
import json
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from .core import audit, killswitch
from .db import get_db, get_session
from .models import ChatMessage, Draft, Event, Job, Notification, Task
from .services import ics as ics_svc
from .services import voice as voice_svc
from .services import scheduler
from .services import agent, calendar as calendar_svc, jobs as jobs_svc, memory as memory_svc, style as style_svc, tasks as tasks_svc, tools
from .services import usage as usage_svc
from .settings import settings

router = APIRouter(prefix="/api")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    session_id: Optional[str] = None
    local_only: bool = False


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: str = "fact"


@router.post("/chat")
def chat(body: ChatIn, db: Session = Depends(get_db)):
    try:
        out = agent.chat(db, body.message, body.session_id or uuid.uuid4().hex, force_local=body.local_only)
    except killswitch.Paused as e:
        raise HTTPException(423, str(e)) from None
    except usage_svc.BudgetExceeded as e:
        raise HTTPException(429, str(e)) from None
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    return out


@router.get("/chat/history")
def chat_history(session_id: str, limit: int = 40, db: Session = Depends(get_db)):
    """Recent messages of one conversation, oldest first, so the dashboard can restore it after a reload.
    Local-only: private messages are shown to you here exactly as you wrote them."""
    rows = db.exec(select(ChatMessage).where(ChatMessage.session_id == session_id)
                   .order_by(ChatMessage.id.desc()).limit(max(1, min(limit, 200)))).all()
    return [{"role": r.role, "text": r.text, "route": r.route, "at": r.created_at.isoformat()} for r in reversed(rows)]


@router.post("/voice/transcribe")
async def voice_transcribe(request: Request):
    """Raw audio in (any browser recording format), text out. Runs entirely on this machine."""
    import asyncio

    try:
        killswitch.ensure_running()
    except killswitch.Paused as e:
        raise HTTPException(423, str(e)) from None
    length = int(request.headers.get("content-length") or 0)
    if length > voice_svc.MAX_AUDIO_BYTES:
        raise HTTPException(413, "audio is too long (limit 10 MB)")
    audio = await request.body()
    try:
        return await asyncio.to_thread(voice_svc.transcribe, audio)
    except ValueError as e:
        raise HTTPException(413 if "too long" in str(e) else 422, str(e)) from None
    except voice_svc.VoiceUnavailable as e:
        raise HTTPException(503, str(e)) from None


@router.post("/chat/stream")
def chat_stream(body: ChatIn):
    """Same as /chat, but sends live progress as server-sent events:
    route, step, tool ... then one `done` event with the full result (or `error`)."""
    import queue
    import threading

    events: "queue.Queue" = queue.Queue()
    finished = object()
    session_id = body.session_id or uuid.uuid4().hex

    def work():
        with get_session() as db:
            try:
                out = agent.chat(db, body.message, session_id, force_local=body.local_only,
                                 on_event=lambda kind, **data: events.put({"type": kind, **data}))
                events.put({"type": "done", **out})
            except killswitch.Paused as e:
                events.put({"type": "error", "status": 423, "detail": str(e)})
            except usage_svc.BudgetExceeded as e:
                events.put({"type": "error", "status": 429, "detail": str(e)})
            except RuntimeError as e:
                events.put({"type": "error", "status": 502, "detail": str(e)})
            except Exception as e:  # never leave the browser hanging on an unexpected failure
                audit.log("chat_error", error=repr(e))
                events.put({"type": "error", "status": 500, "detail": "Something went wrong. Details are in the audit log."})
            finally:
                events.put(finished)

    threading.Thread(target=work, name="aura-chat", daemon=True).start()

    def stream():
        while True:
            item = events.get()
            if item is finished:
                return
            yield f"data: {json.dumps(item, default=str)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---- spend and kill switch ----

class PauseIn(BaseModel):
    paused: bool


@router.get("/usage")
def usage(db: Session = Depends(get_db)):
    return {**usage_svc.summary(db), "paused": killswitch.is_paused()}


@router.post("/pause")
def pause(body: PauseIn):
    killswitch.set_paused(body.paused)
    audit.log("kill_switch", paused=body.paused)
    return {"paused": killswitch.is_paused()}


# ---- drafts ----

class DraftEdit(BaseModel):
    body: str = Field(min_length=1, max_length=20000)
    subject: Optional[str] = None


@router.get("/drafts")
def drafts(db: Session = Depends(get_db)):
    return list(db.exec(select(Draft).where(Draft.status == "draft").order_by(Draft.id.desc())).all())


def _draft(db: Session, draft_id: int) -> Draft:
    d = db.get(Draft, draft_id)
    if not d or d.status != "draft":
        raise HTTPException(404, "draft not found")
    return d


@router.put("/drafts/{draft_id}")
def draft_edit(draft_id: int, body: DraftEdit, db: Session = Depends(get_db)):
    d = _draft(db, draft_id)
    d.body = body.body
    if body.subject is not None:
        d.subject = body.subject
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


@router.post("/drafts/{draft_id}/discard")
def draft_discard(draft_id: int, db: Session = Depends(get_db)):
    d = _draft(db, draft_id)
    d.status = "discarded"
    db.add(d)
    db.commit()
    return {"discarded": True}


@router.post("/drafts/{draft_id}/send")
def draft_send(draft_id: int, db: Session = Depends(get_db)):
    """Queues the send for your approval; nothing is sent from this call."""
    _draft(db, draft_id)
    out = tools.execute(db, "send_draft", {"draft_id": draft_id}, cloud=False)
    if "error" in out:
        raise HTTPException(423, out["error"])
    return out


# ---- private flag ----

class PrivateIn(BaseModel):
    private: bool


PRIVATE_KINDS = {"event": Event, "task": Task, "job": Job, "draft": Draft}


@router.post("/private/{kind}/{item_id}")
def set_private(kind: str, item_id: int, body: PrivateIn, db: Session = Depends(get_db)):
    """Mark an item private (its text is then never shown to Claude) or clear the mark."""
    model = PRIVATE_KINDS.get(kind)
    if not model:
        raise HTTPException(404, "unknown kind")
    item = db.get(model, item_id)
    if not item:
        raise HTTPException(404, "not found")
    item.private = body.private
    db.add(item)
    db.commit()
    audit.log("private_flag", kind=kind, item_id=item_id, private=body.private)
    return {"kind": kind, "id": item_id, "private": item.private}


# ---- calendar import / export (.ics) ----

class IcsIn(BaseModel):
    ics: str = Field(min_length=1, max_length=2_500_000)


@router.post("/calendar/import")
def calendar_import(body: IcsIn, db: Session = Depends(get_db)):
    try:
        result = ics_svc.import_text(db, body.ics)
    except ValueError as e:
        raise HTTPException(413, str(e)) from None
    audit.log("calendar_import", **result)
    return result


@router.get("/calendar/export")
def calendar_export(db: Session = Depends(get_db)):
    from fastapi.responses import Response

    return Response(ics_svc.export_text(db), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="aura-calendar.ics"'})


# ---- notifications and briefing ----

@router.get("/notifications")
def notifications(db: Session = Depends(get_db)):
    return list(db.exec(select(Notification).where(Notification.read == False)  # noqa: E712
                        .order_by(Notification.id.desc()).limit(20)).all())


@router.post("/notifications/{notification_id}/read")
def notification_read(notification_id: int, db: Session = Depends(get_db)):
    if not scheduler.mark_read(db, notification_id):
        raise HTTPException(404, "not found")
    return {"read": True}


@router.post("/brief")
def brief_now(db: Session = Depends(get_db)):
    """Generate a briefing right now (local only; never calls Claude)."""
    try:
        killswitch.ensure_running()
    except killswitch.Paused as e:
        raise HTTPException(423, str(e)) from None
    return scheduler.make_brief(db, force=True)


# ---- tasks and jobs ----

class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    due: Optional[str] = None


class JobIn(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    role: str = Field(min_length=1, max_length=200)
    location: str = ""
    url: str = ""
    notes: str = ""


class JobUpdate(BaseModel):
    status: Optional[str] = None
    notes: Optional[str] = None


@router.get("/tasks")
def tasks_list(limit: int = 100, db: Session = Depends(get_db)):
    """Open tasks, soonest due first. Capped (default 100, max 500) so a huge list never floods the dashboard."""
    return tasks_svc.list_open(db)[:max(1, min(limit, 500))]


@router.post("/tasks")
def tasks_add(body: TaskIn, db: Session = Depends(get_db)):
    from datetime import datetime

    try:
        return tasks_svc.add(db, body.title, datetime.fromisoformat(body.due) if body.due else None)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@router.post("/tasks/{task_id}/complete")
def tasks_complete(task_id: int, db: Session = Depends(get_db)):
    t = tasks_svc.complete(db, task_id)
    if not t:
        raise HTTPException(404, "task not found")
    return t


@router.get("/jobs")
def jobs_list(status: Optional[str] = None, db: Session = Depends(get_db)):
    return jobs_svc.list_jobs(db, status)


@router.post("/jobs")
def jobs_add(body: JobIn, db: Session = Depends(get_db)):
    try:
        return jobs_svc.add(db, body.company, body.role, body.location, body.url, body.notes)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@router.put("/jobs/{job_id}")
def jobs_update(job_id: int, body: JobUpdate, db: Session = Depends(get_db)):
    try:
        j = jobs_svc.update(db, job_id, body.status, body.notes)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if not j:
        raise HTTPException(404, "job not found")
    return j


@router.get("/style")
def style_status(db: Session = Depends(get_db)):
    return style_svc.counts(db)


@router.get("/approvals")
def approvals(db: Session = Depends(get_db)):
    return tools.list_approvals(db)


def _decide(db: Session, approval_id: int, approve: bool):
    try:
        return tools.decide(db, approval_id, approve)
    except LookupError:
        raise HTTPException(404, "approval not found") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/approvals/{approval_id}/approve")
def approve(approval_id: int, db: Session = Depends(get_db)):
    return _decide(db, approval_id, True)


@router.post("/approvals/{approval_id}/reject")
def reject(approval_id: int, db: Session = Depends(get_db)):
    return _decide(db, approval_id, False)


@router.get("/memory")
def memory_list(q: str = "", db: Session = Depends(get_db)):
    return memory_svc.search(db, q, include_private=True, limit=50) if q else memory_svc.recent(db, True, 50)


@router.post("/memory")
def memory_add(body: MemoryIn, db: Session = Depends(get_db)):
    return memory_svc.remember(db, body.text, body.kind, source="dashboard")


@router.delete("/memory/{memory_id}")
def memory_delete(memory_id: int, db: Session = Depends(get_db)):
    # This is you, in your own dashboard, deleting your own data: no extra approval.
    if not memory_svc.forget(db, memory_id):
        raise HTTPException(404, "not found")
    return {"deleted": True}


@router.get("/events")
def events(start: str, end: str, db: Session = Depends(get_db)):
    from datetime import datetime

    try:
        return calendar_svc.get_calendar(db).list_events(datetime.fromisoformat(start), datetime.fromisoformat(end))
    except ValueError:
        raise HTTPException(422, "start/end must be ISO 8601") from None


@router.get("/audit")
def audit_tail(limit: int = 50):
    path = settings.audit_path
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-min(limit, 500):]
    return [json.loads(l) for l in lines]
