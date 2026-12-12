from sqlalchemy import inspect, text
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


SCHEMA_VERSION = 2  # bump when a data migration is added to MIGRATIONS below


class SchemaTooNew(RuntimeError):
    pass


def _literal(value) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _add_missing_columns(conn) -> list:
    """Forward-only, additive migration: `create_all` makes new tables but never touches existing ones,
    so any column added to a model since the database was created is added here."""
    insp = inspect(conn)
    added = []
    for table in SQLModel.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
            if not col.nullable and default is None:
                raise RuntimeError(f"cannot add NOT NULL column {table.name}.{col.name} without a default")
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(conn.dialect)}'
            if default is not None:
                ddl += f" DEFAULT {_literal(default)}"
            conn.execute(text(ddl))
            added.append(f"{table.name}.{col.name}")
    return added


# (version, function(conn)) for changes that need more than adding a column. None yet.
MIGRATIONS: list = []


def init_db():
    SQLModel.metadata.create_all(engine())
    with engine().begin() as conn:
        version = conn.execute(text("PRAGMA user_version")).scalar() or 0
        if version > SCHEMA_VERSION:
            raise SchemaTooNew(f"This database is from a newer AURA (schema {version}, this build knows {SCHEMA_VERSION}). "
                               "Refusing to open it so nothing is damaged. Update AURA instead.")
        added = _add_missing_columns(conn)
        for target, fn in MIGRATIONS:
            if version < target:
                fn(conn)
        for ddl in _FTS_DDL:
            conn.execute(text(ddl))
        if version < SCHEMA_VERSION:
            conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
    if added:
        from .core import audit
        audit.log("schema_migrated", added=added)


def get_session() -> Session:
    return Session(engine())


def get_db():
    """FastAPI dependency."""
    db = get_session()
    try:
        yield db
    finally:
        db.close()
