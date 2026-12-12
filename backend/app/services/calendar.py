"""Calendar service behind a provider interface.

The agent only talks to ``CalendarProvider``. Phase 1 ships ``LocalCalendar``
(SQLite on your machine). Google Calendar / Outlook providers plug in later
without touching the agent or the tools.
"""
from datetime import datetime
from typing import List, Optional, Protocol

from sqlmodel import Session, select

from ..core.profile import looks_private
from ..models import Event


class CalendarProvider(Protocol):
    def list_events(self, start: datetime, end: datetime) -> List[Event]: ...
    def create_event(self, title: str, start: datetime, end: datetime, notes: str = "") -> Event: ...
    def get_event(self, event_id: int) -> Optional[Event]: ...
    def delete_event(self, event_id: int) -> bool: ...
    def find_conflicts(self, start: datetime, end: datetime) -> List[Event]: ...


class LocalCalendar:
    def __init__(self, db: Session):
        self.db = db

    def list_events(self, start, end):
        stmt = select(Event).where(Event.start < end, Event.end > start).order_by(Event.start)
        return list(self.db.exec(stmt).all())

    def find_conflicts(self, start, end):
        return self.list_events(start, end)

    def create_event(self, title, start, end, notes=""):
        if end <= start:
            raise ValueError("end must be after start")
        e = Event(title=title.strip(), start=start, end=end, notes=notes, private=looks_private(title, notes))
        self.db.add(e)
        self.db.commit()
        self.db.refresh(e)
        return e

    def get_event(self, event_id):
        return self.db.get(Event, event_id)

    def delete_event(self, event_id):
        e = self.db.get(Event, event_id)
        if not e:
            return False
        self.db.delete(e)
        self.db.commit()
        return True


def get_calendar(db: Session) -> CalendarProvider:
    return LocalCalendar(db)
