"""Long-term memory: remember, search (SQLite full-text), forget.

Anything that trips the privacy router is stored as ``private`` and is never
returned to a cloud model.
"""
import re
from typing import List, Optional

from sqlalchemy import text
from sqlmodel import Session, select

from ..core import gate
from ..core.profile import load_profile, private_topics
from ..models import Memory, MemoryEmbedding
from . import embeddings


def remember(db: Session, content: str, kind: str = "fact", source: str = "chat") -> Memory:
    content = content.strip()
    if not content:
        raise ValueError("nothing to remember")
    sensitive = gate.classify(content, private_topics(load_profile())).route == "local"
    m = Memory(text=content, kind=kind, source=source, sensitivity="private" if sensitive else "normal")
    db.add(m)
    db.commit()
    db.refresh(m)
    embeddings.index_memory(db, m)  # best effort; keyword search works without it
    return m


RRF_K = 60  # reciprocal-rank-fusion constant


def search(db: Session, query: str, include_private: bool, limit: int = 8) -> List[Memory]:
    """Keyword (FTS) and semantic (local embeddings) results, fused by rank.

    Without an embedding model this is exactly the keyword search.
    """
    if not re.findall(r"\w+", query.lower()):
        return recent(db, include_private, limit)
    keyword = _keyword_search(db, query, include_private, limit)
    semantic = [m for m, _ in embeddings.semantic_search(db, query, include_private, limit)]
    if not semantic:
        return keyword
    scores: dict = {}
    by_id = {}
    for ranking in (keyword, semantic):
        for rank, m in enumerate(ranking):
            by_id[m.id] = m
            scores[m.id] = scores.get(m.id, 0.0) + 1.0 / (RRF_K + rank)
    return [by_id[i] for i in sorted(scores, key=scores.get, reverse=True)[:limit]]


def _keyword_search(db: Session, query: str, include_private: bool, limit: int) -> List[Memory]:
    tokens = re.findall(r"\w+", query.lower())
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
    emb = db.get(MemoryEmbedding, memory_id)
    if emb:
        db.delete(emb)
        embeddings.invalidate()
    db.delete(m)
    db.commit()
    return True
