"""HTTP layer: thin. Validates input, calls services, shapes output."""
import json
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session

from .db import get_db
from .services import agent, calendar as calendar_svc, memory as memory_svc, tools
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
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return out


@router.get("/approvals")
def approvals(db: Session = Depends(get_db)):
    return tools.list_approvals(db)


def _decide(db: Session, approval_id: int, approve: bool):
    try:
        return tools.decide(db, approval_id, approve)
    except LookupError:
        raise HTTPException(404, "approval not found")
    except ValueError as e:
        raise HTTPException(409, str(e))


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
        raise HTTPException(422, "start/end must be ISO 8601")


@router.get("/audit")
def audit_tail(limit: int = 50):
    path = settings.audit_path
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-min(limit, 500):]
    return [json.loads(l) for l in lines]
