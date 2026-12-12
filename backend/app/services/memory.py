"""Long-term memory: remember, search (SQLite full-text), forget.

Anything that trips the privacy router is stored as ``private`` and is never
returned to a cloud model.
"""
import re
from typing import List, Optional

from sqlalchemy import text
from sqlmodel import Session, select

from ..core import privacy
from ..core.profile import load_profile, private_topics
from ..models import Memory


def remember(db: Session, content: str, kind: str = "fact", source: str = "chat") -> Memory:
    content = content.strip()
    if not content:
        raise ValueError("nothing to remember")
    sensitive = privacy.decide(content, private_topics(load_profile())).route == "local"
    m = Memory(text=content, kind=kind, source=source, sensitivity="private" if sensitive else "normal")
    db.add(m)
    db.commit()
    db.refresh(m)
    return m


def search(db: Session, query: str, include_private: bool, limit: int = 8) -> List[Memory]:
    tokens = re.findall(r"\w+", query.lower())
    if not tokens:
        return recent(db, include_private, limit)
    match = " OR ".join(f'"{t}"' for t in tokens)
    sql = (
        "SELECT m.id FROM memory_fts f JOIN memory m ON m.id = f.rowid "
        "WHERE memory_fts MATCH :q " + ("" if include_private else "AND m.sensitivity = 'normal' ")
        + "ORDER BY rank LIMIT :n"
    )
    ids = [r[0] for r in db.execute(text(sql), {"q": match, "n": limit}).all()]
    by_id = {m.id: m for m in db.exec(select(Memory).where(Memory.id.in_(ids))).all()} if ids else {}
    return [by_id[i] for i in ids if i in by_id]


def recent(db: Session, include_private: bool, limit: int = 20) -> List[Memory]:
    stmt = select(Memory).order_by(Memory.id.desc()).limit(limit)
    if not include_private:
        stmt = stmt.where(Memory.sensitivity == "normal")
    return list(db.exec(stmt).all())


def get(db: Session, memory_id: int) -> Optional[Memory]:
    return db.get(Memory, memory_id)


def forget(db: Session, memory_id: int) -> bool:
    m = db.get(Memory, memory_id)
    if not m:
        return False
    db.delete(m)
    db.commit()
    return True
