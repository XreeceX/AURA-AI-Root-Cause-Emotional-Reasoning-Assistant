from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine

from . import models  # noqa: F401  (registers tables)
from .settings import settings

_engine = None

_FTS_DDL = [
    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(text, content='memory', content_rowid='id')",
    """CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory BEGIN
         INSERT INTO memory_fts(rowid, text) VALUES (new.id, new.text); END""",
    """CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory BEGIN
         INSERT INTO memory_fts(memory_fts, rowid, text) VALUES ('delete', old.id, old.text); END""",
    """CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE ON memory BEGIN
         INSERT INTO memory_fts(memory_fts, rowid, text) VALUES ('delete', old.id, old.text);
         INSERT INTO memory_fts(rowid, text) VALUES (new.id, new.text); END""",
    "CREATE VIRTUAL TABLE IF NOT EXISTS style_fts USING fts5(text, content='stylesample', content_rowid='id')",
    """CREATE TRIGGER IF NOT EXISTS style_ai AFTER INSERT ON stylesample BEGIN
         INSERT INTO style_fts(rowid, text) VALUES (new.id, new.text); END""",
    """CREATE TRIGGER IF NOT EXISTS style_ad AFTER DELETE ON stylesample BEGIN
         INSERT INTO style_fts(style_fts, rowid, text) VALUES ('delete', old.id, old.text); END""",
]


def engine():
    global _engine
    if _engine is None:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(settings.db_url, connect_args={"check_same_thread": False})
    return _engine


def reset_engine():
    """Drop the cached engine (used by tests and when the data folder changes)."""
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def init_db():
    SQLModel.metadata.create_all(engine())
    with engine().begin() as conn:
        for ddl in _FTS_DDL:
            conn.execute(text(ddl))


def get_session() -> Session:
    return Session(engine())


def get_db():
    """FastAPI dependency."""
    db = get_session()
    try:
        yield db
    finally:
        db.close()
