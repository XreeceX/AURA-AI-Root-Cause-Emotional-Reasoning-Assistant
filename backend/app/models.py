"""Persistence models (SQLModel). No business logic here."""
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import Column
from sqlalchemy.types import JSON
from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now()


class Memory(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    text: str
    kind: str = "fact"  # fact | preference | person | note
    sensitivity: str = "normal"  # normal | private (private never goes to a cloud model)
    source: str = "chat"
    created_at: datetime = Field(default_factory=_now)


class Event(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    start: datetime
    end: datetime
    notes: str = ""
    created_at: datetime = Field(default_factory=_now)


class Approval(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    tool: str
    args: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    summary: str
    status: str = "pending"  # pending | approved | rejected | failed
    result: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_now)
    decided_at: Optional[datetime] = None


class ChatMessage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(index=True)
    role: str  # user | assistant
    text: str  # what you actually wrote / what AURA said (local only)
    cloud_text: Optional[str] = None  # redacted version that may be sent to Claude
    route: str = "claude"  # claude | local
    created_at: datetime = Field(default_factory=_now)
