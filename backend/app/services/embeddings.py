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
    rows = db.exec(select(MemoryEmbedding, Memory).join(Memory, Memory.id == MemoryEmbedding.memory_id)
                   .where(MemoryEmbedding.model == settings.embed_model)).all()
    scored: List[Tuple[Memory, float]] = []
    for emb, mem in rows:
        if not include_private and mem.sensitivity != "normal":
            continue
        vec = unpack(emb.vector)
        if len(vec) != len(q):
            continue
        scored.append((mem, sum(a * b for a, b in zip(q, vec, strict=True))))  # lengths checked just above
    scored.sort(key=lambda p: p[1], reverse=True)
    if not scored:
        return []
    cutoff = max(min_score, scored[0][1] - RELATIVE_GAP)
    return [p for p in scored if p[1] >= cutoff][:limit]


def available() -> bool:
    try:
        embed(["ping"])
        return True
    except EmbedUnavailable:
        return False
