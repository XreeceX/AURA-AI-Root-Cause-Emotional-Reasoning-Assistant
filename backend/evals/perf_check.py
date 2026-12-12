"""How fast is AURA with years of data?  Run:  python evals/perf_check.py [memories]

Builds a throwaway database (never touches your real data), then times the operations the
dashboard and the agent use. No model or network needed: embeddings are random unit vectors of
the real size (768), which costs the same to search as real ones.
"""
import os
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="aura-perf-")
os.environ["AURA_DATA_DIR"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.profile import ensure_profile  # noqa: E402
from app.db import get_session, init_db  # noqa: E402
from app.models import ChatMessage, Event, Job, Memory, MemoryEmbedding, Task  # noqa: E402
from app.services import backup, embeddings, memory as mem  # noqa: E402
from app.settings import settings  # noqa: E402

settings.scheduler_enabled = False
N_MEM = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
DIM = 768
WORDS = "dinner flight dentist birthday project invoice garden jazz holiday meeting budget gym train recipe museum".split()
random.seed(1)


def vec():
    v = [random.gauss(0, 1) for _ in range(DIM)]
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


def timed(label, fn, repeat=3):
    best = 1e9
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        best = min(best, time.perf_counter() - t)
    print(f"{label:46} {best*1000:8.1f} ms")
    return out, best


def main():
    ensure_profile()
    t = time.time()
    init_db()
    now = datetime.now()
    with get_session() as db:
        for i in range(N_MEM):
            m = Memory(text=f"{random.choice(WORDS)} {random.choice(WORDS)} note number {i} about {random.choice(WORDS)}")
            db.add(m)
        db.commit()
        from sqlmodel import select
        for m in db.exec(select(Memory)).all():
            db.add(MemoryEmbedding(memory_id=m.id, model=settings.embed_model, dim=DIM, vector=embeddings.pack(vec())))
        for i in range(3000):
            s = now + timedelta(hours=random.randint(-9000, 9000))
            db.add(Event(title=f"{random.choice(WORDS)} {i}", start=s, end=s + timedelta(hours=1)))
        for i in range(2000):
            db.add(Task(title=f"task {i}", due=now + timedelta(hours=random.randint(-500, 500)) if i % 2 else None, done=i % 3 == 0))
        for i in range(300):
            db.add(Job(company=f"Co{i}", role="Python Developer", fit_score=random.randint(0, 100)))
        for i in range(10000):
            db.add(ChatMessage(session_id=f"s{i % 50}", role="user" if i % 2 else "assistant", text=f"message {i}", route="claude"))
        db.commit()
    print(f"seeded {N_MEM} memories (+vectors), 3000 events, 2000 tasks, 300 jobs, 10000 chat messages in {time.time()-t:.1f}s")
    print(f"database size: {(Path(TMP)/'aura.db').stat().st_size/1e6:.1f} MB\n")

    with get_session() as db:
        # the query vector only needs to exist: patch the model call
        q = vec()
        embeddings._post = lambda inputs: [q for _ in inputs]
        embeddings.reset_cooldown()
        timed("memory keyword search", lambda: mem._keyword_search(db, "jazz dinner", True, 8))
        timed("memory semantic search (brute force)", lambda: embeddings.semantic_search(db, "anything", True, 8, min_score=-1))
        timed("memory hybrid search", lambda: mem.search(db, "jazz dinner", True, 8))
    with TestClient(__import__("app.main", fromlist=["app"]).app, base_url="http://127.0.0.1:8000") as c:
        week = (now.isoformat(timespec="seconds"), (now + timedelta(days=7)).isoformat(timespec="seconds"))
        timed("GET /api/events (7 days)", lambda: c.get("/api/events", params={"start": week[0], "end": week[1]}).json())
        timed("GET /api/tasks", lambda: c.get("/api/tasks").json())
        timed("GET /api/jobs", lambda: c.get("/api/jobs").json())
        timed("GET /api/memory (latest 50)", lambda: c.get("/api/memory").json())
        timed("GET /api/chat/history (40)", lambda: c.get("/api/chat/history", params={"session_id": "s1"}).json())
        timed("GET /api/audit", lambda: c.get("/api/audit").json())
    t = time.perf_counter()
    out = backup.create("benchmark-passphrase", Path(TMP) / "bk")
    print(f"{'encrypted backup':46} {(time.perf_counter()-t)*1000:8.1f} ms  ({out.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
