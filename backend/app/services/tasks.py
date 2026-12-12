"""Tasks and reminders."""
from datetime import datetime, timedelta
from typing import List, Optional

from sqlmodel import Session, select

from ..core.profile import looks_private
from ..models import Task


def add(db: Session, title: str, due: Optional[datetime] = None) -> Task:
    title = title.strip()
    if not title:
        raise ValueError("task needs a title")
    t = Task(title=title, due=due, private=looks_private(title))
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


def list_open(db: Session) -> List[Task]:
    """Open tasks, soonest due first; tasks without a due date last."""
    rows = list(db.exec(select(Task).where(Task.done == False)).all())  # noqa: E712
    return sorted(rows, key=lambda t: (t.due is None, t.due or datetime.max, t.id))


def complete(db: Session, task_id: int) -> Optional[Task]:
    t = db.get(Task, task_id)
    if not t:
        return None
    t.done, t.completed_at = True, datetime.now()
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


def due_within(db: Session, hours: int = 24, now: Optional[datetime] = None) -> List[Task]:
    limit = (now or datetime.now()) + timedelta(hours=hours)
    return [t for t in list_open(db) if t.due and t.due <= limit]


def overdue(db: Session, now: Optional[datetime] = None) -> List[Task]:
    now = now or datetime.now()
    return [t for t in list_open(db) if t.due and t.due < now]
