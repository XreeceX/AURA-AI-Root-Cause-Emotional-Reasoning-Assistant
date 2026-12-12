from sqlmodel import Session, SQLModel, create_engine

from .settings import settings

_engine = None


def engine():
    global _engine
    if _engine is None:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(settings.db_url, connect_args={"check_same_thread": False})
    return _engine


def init_db():
    SQLModel.metadata.create_all(engine())


def get_session() -> Session:
    return Session(engine())
