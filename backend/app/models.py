"""Persistence models (SQLModel). No business logic here."""
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import Column
from sqlalchemy.types import JSON, LargeBinary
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


class MemoryEmbedding(SQLModel, table=True):
    """Unit-length float32 vector for one memory, from the local embedding model."""
    memory_id: int = Field(primary_key=True, foreign_key="memory.id")
    model: str
    dim: int
    vector: bytes = Field(sa_column=Column(LargeBinary))


class Event(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    start: datetime
    end: datetime
    notes: str = ""
    private: bool = False  # private items never go to a cloud model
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


class Task(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    due: Optional[datetime] = None
    done: bool = False
    private: bool = False
    created_at: datetime = Field(default_factory=_now)
    completed_at: Optional[datetime] = None


class Job(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company: str
    role: str
    location: str = ""
    url: str = ""
    status: str = "saved"  # saved | applied | interview | offer | rejected | withdrawn
    notes: str = ""
    fit_score: int = 0  # 0-100, how well it matches your profile
    private: bool = False
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Notification(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str  # brief | reminder | alert
    title: str
    body: str = ""
    dedupe_key: str = Field(default="", index=True)  # stops the scheduler creating the same one twice
    read: bool = False
    created_at: datetime = Field(default_factory=_now)


class UsageRecord(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=_now, index=True)
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0


class StyleSample(SQLModel, table=True):
    """A message you wrote. Used to learn and imitate your writing style."""
    id: Optional[int] = Field(default=None, primary_key=True)
    text: str
    audience: str = "general"  # general | formal | casual | work | family ...
    sensitivity: str = "normal"  # private samples never go to a cloud model
    source: str = "import"
    created_at: datetime = Field(default_factory=_now)


class Draft(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = "email"  # email | message
    recipient: str = ""
    subject: str = ""
    body: str
    original_body: str = ""  # what AURA wrote; kept so your edits can teach it your style
    status: str = "draft"  # draft | sent | discarded
    private: bool = False
    created_at: datetime = Field(default_factory=_now)


class ChatMessage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(index=True)
    role: str  # user | assistant
    text: str  # what you actually wrote / what AURA said (local only)
    cloud_text: Optional[str] = None  # redacted version that may be sent to Claude
    route: str = "claude"  # claude | local
    created_at: datetime = Field(default_factory=_now)
