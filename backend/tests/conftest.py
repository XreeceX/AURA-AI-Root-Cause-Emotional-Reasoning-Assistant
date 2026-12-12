import pytest
from fastapi.testclient import TestClient

from app import db as dbmod
from app.core.profile import ensure_profile
from app.settings import settings


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Every test gets its own data folder, database and profile."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "scheduler_enabled", False)  # tests call tick() directly
    # The local-model privacy check is off in tests (no Ollama needed); test_semantic_privacy.py turns it on with a fake.
    monkeypatch.setattr(settings, "privacy_semantic", False)
    monkeypatch.setattr(settings, "brief_use_model", False)  # never hit the real local model
    # Embeddings are off by default in tests (as if the model were not installed);
    # test_semantic.py swaps in a fake embedder.
    from app.services import embeddings

    def _no_embeddings(_inputs):
        raise OSError("embeddings disabled in tests")

    monkeypatch.setattr(embeddings, "_post", _no_embeddings)
    embeddings.reset_cooldown()
    dbmod.reset_engine()
    ensure_profile()
    dbmod.init_db()
    yield
    dbmod.reset_engine()


@pytest.fixture
def db():
    s = dbmod.get_session()
    yield s
    s.close()


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        yield c


# ---- fake Claude responses ----
class Block:
    def __init__(self, type, **kw):
        self.type = type
        self.__dict__.update(kw)


class Resp:
    def __init__(self, stop_reason, content, stop_details=None):
        self.stop_reason, self.content, self.stop_details = stop_reason, content, stop_details


def text_resp(t):
    return Resp("end_turn", [Block("text", text=t)])


def tool_resp(name, args, tid="tu_1"):
    return Resp("tool_use", [Block("tool_use", id=tid, name=name, input=args)])


class ScriptedClaude:
    """Returns queued responses in order and records every request it was sent."""

    def __init__(self, *responses):
        self.queue, self.requests = list(responses), []

    def __call__(self, request):
        import copy
        self.requests.append(copy.deepcopy({k: v for k, v in request.items() if k != "messages"}) | {"messages": list(request["messages"])})
        return self.queue.pop(0)
