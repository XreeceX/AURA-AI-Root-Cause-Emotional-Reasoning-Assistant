"""Semantic memory: local embeddings via Ollama, stored in SQLite, searched by cosine.

Everything here is optional. If the embedding model is not installed or Ollama
is down, `embed` raises EmbedUnavailable, callers fall back to keyword search,
and further attempts pause for a few minutes so a missing model costs nothing.

Vectors are stored unit-length as float32 bytes, so cosine similarity is a dot
product. Brute force is fine at personal scale (thousands of memories).
"""
import array
import json
import math
import time
import urllib.error
import urllib.request
from typing import List, Tuple

from sqlalchemy import func
from sqlmodel import Session, select

from ..models import Memory, MemoryEmbedding
from ..settings import settings

COOLDOWN_SECONDS = 300
# Calibrated on real nomic-embed-text scores (2026-12): relevant matches scored 0.48-0.71,
# unrelated text 0.43-0.50, so no absolute cutoff separates them cleanly. A floor plus
# "within RELATIVE_GAP of the best match" drops clear noise (e.g. "quantum physics") at a
# small cost in recall; the keyword path and the agent rephrasing cover the rest.
MIN_SCORE = 0.50
RELATIVE_GAP = 0.08
_down_until = 0.0


class EmbedUnavailable(RuntimeError):
    pass


def reset_cooldown() -> None:
    global _down_until
    _down_until = 0.0


def _post(inputs: List[str]) -> List[List[float]]:
    body = json.dumps({"model": settings.embed_model, "input": inputs}).encode("utf-8")
    req = urllib.request.Request(f"{settings.ollama_url}/api/embed", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["embeddings"]


def _normalize(v: List[float]) -> List[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def embed(texts: List[str], kind: str = "document") -> List[List[float]]:
    """kind is "document" (something to store) or "query" (something to look up); nomic wants the prefix."""
    global _down_until
    if time.time() < _down_until:
        raise EmbedUnavailable("embedding model unavailable (cooling down)")
    prefix = "search_query: " if kind == "query" else "search_document: "
    try:
        vectors = _post([prefix + t for t in texts])
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        _down_until = time.time() + COOLDOWN_SECONDS
        raise EmbedUnavailable(f"embedding model unavailable: {e}") from e
    if len(vectors) != len(texts):
        raise EmbedUnavailable("embedding model returned the wrong number of vectors")
    return [_normalize(v) for v in vectors]


def pack(v: List[float]) -> bytes:
    return array.array("f", v).tobytes()


def unpack(b: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(b)
    return a


def store(db: Session, memory_id: int, vector: List[float]) -> None:
    row = db.get(MemoryEmbedding, memory_id) or MemoryEmbedding(memory_id=memory_id, model="", dim=0, vector=b"")
    row.model, row.dim, row.vector = settings.embed_model, len(vector), pack(vector)
    db.add(row)
    db.commit()
    invalidate()


def index_memory(db: Session, m: Memory) -> bool:
    """Best effort: embed one memory. Never raises."""
    try:
        store(db, m.id, embed([m.text])[0])
        return True
    except EmbedUnavailable:
        return False


def backfill(db: Session, limit: int = 50) -> int:
    """Embed memories that have no vector for the current model. Returns how many were done."""
    have = {e.memory_id for e in db.exec(select(MemoryEmbedding).where(MemoryEmbedding.model == settings.embed_model)).all()}
    todo = [m for m in db.exec(select(Memory).order_by(Memory.id)).all() if m.id not in have][:limit]
    if not todo:
        return 0
    try:
        vectors = embed([m.text for m in todo])
    except EmbedUnavailable:
        return 0
    for m, v in zip(todo, vectors, strict=True):  # embed() already guarantees equal lengths
        store(db, m.id, v)
    return len(todo)


def semantic_search(db: Session, query: str, include_private: bool, limit: int = 8,
                    min_score: float = MIN_SCORE) -> List[Tuple[Memory, float]]:
    """Memories ranked by cosine similarity. Empty list (not an error) if embeddings are unavailable."""
    try:
        q = embed([query], kind="query")[0]
    except EmbedUnavailable:
        return []
    # Rank everything by similarity first (cheap), then load only the top candidates and apply privacy.
    # Candidates beyond `limit` leave room for private ones to be filtered out for the cloud route.
    ranked = _rank(db, q, max(limit * 5, 50), include_private)
    if not ranked:
        return []
    by_id = {m.id: m for m in db.exec(select(Memory).where(Memory.id.in_([i for i, _ in ranked]))).all()}
    scored = [(by_id[i], s) for i, s in ranked if i in by_id and (include_private or by_id[i].sensitivity == "normal")]
    if not scored:
        return []
    cutoff = max(min_score, scored[0][1] - RELATIVE_GAP)
    return [p for p in scored if p[1] >= cutoff][:limit]


# ---------- ranking: a cached matrix with NumPy, pure Python as the fallback ----------

try:
    import numpy as np
except ImportError:  # AURA works without it, just slower on large memories
    np = None

_index: dict = {"sig": None, "ids": [], "matrix": None, "private": None}


def invalidate() -> None:
    _index["sig"] = None


def _signature(db: Session):
    n, top = db.exec(select(func.count(), func.max(MemoryEmbedding.memory_id))
                     .where(MemoryEmbedding.model == settings.embed_model)).one()
    return (settings.embed_model, n, top)


def _matrix(db: Session):
    """All vectors as one float32 matrix, rebuilt only when the stored vectors change."""
    sig = _signature(db)
    if _index["sig"] != sig:
        # A memory's sensitivity is fixed when it is saved, so caching the private mask with the vectors is safe.
        rows = db.exec(select(MemoryEmbedding.memory_id, MemoryEmbedding.vector, Memory.sensitivity)
                       .join(Memory, Memory.id == MemoryEmbedding.memory_id)
                       .where(MemoryEmbedding.model == settings.embed_model).order_by(MemoryEmbedding.memory_id)).all()
        arrays = [(i, np.frombuffer(v, dtype=np.float32), s != "normal") for i, v, s in rows]
        dim = arrays[0][1].shape[0] if arrays else 0
        arrays = [t for t in arrays if t[1].shape[0] == dim]  # ignore vectors from a different-sized model
        _index.update(sig=sig, ids=[t[0] for t in arrays], private=np.array([t[2] for t in arrays], dtype=bool),
                      matrix=np.vstack([t[1] for t in arrays]) if arrays else None)
    return _index["ids"], _index["matrix"], _index["private"]


def _rank(db: Session, q: List[float], k: int, include_private: bool = True) -> List[Tuple[int, float]]:
    """The k most similar memory ids with their cosine scores, best first.

    Private memories are excluded HERE (not after) when include_private is False, so a pile of
    private near-matches can never crowd visible ones out of the candidate list.
    """
    if np is None:
        stmt = (select(MemoryEmbedding.memory_id, MemoryEmbedding.vector).join(Memory, Memory.id == MemoryEmbedding.memory_id)
                .where(MemoryEmbedding.model == settings.embed_model))
        if not include_private:
            stmt = stmt.where(Memory.sensitivity == "normal")
        scored = [(i, sum(a * b for a, b in zip(q, unpack(v), strict=True))) for i, v in db.exec(stmt).all() if len(v) == 4 * len(q)]
        return sorted(scored, key=lambda p: p[1], reverse=True)[:k]
    ids, matrix, private = _matrix(db)
    query = np.asarray(q, dtype=np.float32)
    if matrix is None or matrix.shape[1] != query.shape[0]:
        return []
    scores = matrix @ query
    if not include_private:
        scores = np.where(private, -np.inf, scores)
    k = min(k, len(ids))
    top = np.argpartition(-scores, k - 1)[:k]
    top = top[np.argsort(-scores[top])]
    return [(ids[i], float(scores[i])) for i in top if np.isfinite(scores[i])]


def available() -> bool:
    try:
        embed(["ping"])
        return True
    except EmbedUnavailable:
        return False
