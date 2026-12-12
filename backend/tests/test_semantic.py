import math

import pytest
from sqlmodel import select

from app.models import MemoryEmbedding
from app.services import embeddings, memory as mem, scheduler

# A tiny fake "meaning space": each concept is one axis, synonyms share an axis.
CONCEPTS = {
    "dog": 0, "puppy": 0, "canine": 0,
    "jazz": 1, "music": 1, "saxophone": 1,
    "flight": 2, "plane": 2, "airline": 2, "seat": 2,
    "pizza": 3, "food": 3, "dinner": 3,
}
DIM = 5


def fake_post(inputs):
    out = []
    for text in inputs:
        v = [0.0] * DIM
        for w in text.lower().replace("search_query:", "").replace("search_document:", "").split():
            axis = CONCEPTS.get(w.strip(".,!?"))
            if axis is not None:  # filler words carry no meaning in this toy space
                v[axis] += 1.0
        if not any(v):
            v[4] = 1.0
        out.append(v)
    return out


@pytest.fixture
def semantic(monkeypatch):
    monkeypatch.setattr(embeddings, "_post", fake_post)
    embeddings.reset_cooldown()


def test_finds_by_meaning_without_shared_words(db, semantic):
    pup = mem.remember(db, "Adopted a puppy named Biscuit")
    mem.remember(db, "Flight to Leeds is on Friday")
    hits = mem.search(db, "dog", include_private=False)
    assert [m.id for m in hits][:1] == [pup.id]  # keyword search alone would find nothing


def test_unrelated_query_returns_nothing_semantic(db, semantic):
    mem.remember(db, "Adopted a puppy named Biscuit")
    assert mem.search(db, "pizza", include_private=False) == []


def test_hybrid_ranks_both_signals_and_dedupes(db, semantic):
    both = mem.remember(db, "My dog loves the park")  # keyword AND semantic match for "dog"
    sem_only = mem.remember(db, "The puppy is asleep")
    hits = [m.id for m in mem.search(db, "dog", include_private=True)]
    assert hits[0] == both.id and sem_only.id in hits and len(hits) == len(set(hits))


def test_private_memories_stay_hidden_from_cloud_semantically(db, semantic):
    mem.remember(db, "Doctor said my puppy dog health check is fine")  # private (health topic)
    assert mem.search(db, "canine", include_private=False) == []
    assert len(mem.search(db, "canine", include_private=True)) == 1


def test_falls_back_to_keywords_when_model_missing(db):  # no `semantic` fixture: embeddings are down
    m = mem.remember(db, "Adopted a puppy named Biscuit")
    assert db.exec(select(MemoryEmbedding)).all() == []
    assert [x.id for x in mem.search(db, "puppy", include_private=False)] == [m.id]
    assert mem.search(db, "dog", include_private=False) == []  # no meaning search, no error


def test_cooldown_stops_repeated_attempts(monkeypatch):
    calls = []

    def failing(_inputs):
        calls.append(1)
        raise OSError("down")

    monkeypatch.setattr(embeddings, "_post", failing)
    embeddings.reset_cooldown()
    for _ in range(5):
        with pytest.raises(embeddings.EmbedUnavailable):
            embeddings.embed(["x"])
    assert len(calls) == 1


def test_backfill_embeds_memories_saved_while_down(db, monkeypatch):
    a = mem.remember(db, "A puppy joined us")
    assert db.exec(select(MemoryEmbedding)).all() == []
    monkeypatch.setattr(embeddings, "_post", fake_post)
    embeddings.reset_cooldown()
    assert embeddings.backfill(db) == 1 and embeddings.backfill(db) == 0
    assert db.get(MemoryEmbedding, a.id).dim == DIM


def test_scheduler_tick_backfills(db, monkeypatch):
    mem.remember(db, "A canine friend")
    monkeypatch.setattr(embeddings, "_post", fake_post)
    embeddings.reset_cooldown()
    scheduler.tick(db)
    assert len(db.exec(select(MemoryEmbedding)).all()) == 1


def test_forget_removes_the_vector(db, semantic):
    m = mem.remember(db, "puppy")
    assert db.get(MemoryEmbedding, m.id)
    mem.forget(db, m.id)
    assert db.get(MemoryEmbedding, m.id) is None


def test_cutoff_is_floor_plus_gap_from_the_best_match(db, monkeypatch):
    def vec_for_cosine(c):  # unit vector with cosine c against the query axis [1, 0]
        return [c, math.sqrt(1 - c * c)]

    scores = {"best": 0.80, "close": 0.75, "far": 0.60, "noise": 0.40}

    def post(inputs):
        return [[1.0, 0.0] if t.startswith("search_query") else vec_for_cosine(scores[t.split(": ", 1)[1]]) for t in inputs]

    monkeypatch.setattr(embeddings, "_post", post)
    embeddings.reset_cooldown()
    for name in scores:
        mem.remember(db, name)
    hits = [m.text for m, _ in embeddings.semantic_search(db, "q", include_private=True)]
    assert hits == ["best", "close"]  # far is >0.08 below best; noise is under the floor


def test_nothing_returned_when_even_the_best_is_under_the_floor(db, monkeypatch):
    scores = {"best": 0.45, "close": 0.44}

    def post(inputs):
        return [[1.0, 0.0] if t.startswith("search_query") else [scores[t.split(": ", 1)[1]], math.sqrt(1 - scores[t.split(": ", 1)[1]] ** 2)]
                for t in inputs]

    monkeypatch.setattr(embeddings, "_post", post)
    embeddings.reset_cooldown()
    for name in scores:
        mem.remember(db, name)
    assert embeddings.semantic_search(db, "q", include_private=True) == []


def test_numpy_and_pure_python_rankings_agree(db, semantic, monkeypatch):
    for text in ["puppy dog", "jazz music", "flight plane", "pizza dinner", "dog dog puppy", "plane seat flight airline"]:
        mem.remember(db, text)
    q = embeddings.embed(["dog"], kind="query")[0]
    fast = embeddings._rank(db, q, 10)
    monkeypatch.setattr(embeddings, "np", None)
    slow = embeddings._rank(db, q, 10)

    def by_score(ranking):  # exact ties (identical vectors) may come out in either order, so compare per score
        groups = {}
        for i, s in ranking:
            groups.setdefault(round(s, 4), set()).add(i)
        return groups

    assert by_score(fast) == by_score(slow) and len(fast) == len(slow)
    assert [round(s, 4) for _, s in fast] == [round(s, 4) for _, s in slow]


def test_matrix_cache_follows_new_and_forgotten_memories(db, semantic):
    a = mem.remember(db, "puppy")
    assert [m.id for m in mem.search(db, "dog", include_private=False)] == [a.id]
    b = mem.remember(db, "canine dog")  # added after the matrix was built
    assert {m.id for m in mem.search(db, "dog", include_private=False)} == {a.id, b.id}
    mem.forget(db, a.id)
    assert [m.id for m in mem.search(db, "dog", include_private=False)] == [b.id]


def test_private_candidates_do_not_crowd_out_visible_results(db, semantic):
    for i in range(60):
        mem.remember(db, f"health doctor puppy dog {i}")  # private, and a perfect match for "dog"
    visible = mem.remember(db, "canine")
    hits = mem.search(db, "dog", include_private=False)
    assert [m.id for m in hits] == [visible.id]


def test_vectors_are_unit_length_and_roundtrip(db, semantic):
    m = mem.remember(db, "puppy puppy dog")
    v = embeddings.unpack(db.get(MemoryEmbedding, m.id).vector)
    assert math.isclose(sum(x * x for x in v), 1.0, rel_tol=1e-5)


def test_wrong_vector_count_is_unavailable(monkeypatch):
    monkeypatch.setattr(embeddings, "_post", lambda inputs: [])
    embeddings.reset_cooldown()
    with pytest.raises(embeddings.EmbedUnavailable):
        embeddings.embed(["x"])
