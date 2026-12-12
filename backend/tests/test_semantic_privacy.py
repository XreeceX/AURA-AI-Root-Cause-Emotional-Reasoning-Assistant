import json
import urllib.error

import pytest

from app.core import gate, llm, semantic_privacy as sp
from app.core.privacy import decide
from app.models import Memory
from app.services import agent, lookups, memory as mem, tasks
from app.settings import settings

from conftest import ScriptedClaude, text_resp

TOPICS = ["health"]


class FakeVerdicts:
    """Stands in for the local model: returns (sensitive, category) from a phrase table."""

    def __init__(self, table=None, unavailable=False):
        self.table, self.unavailable, self.asked = table or {}, unavailable, []

    def __call__(self, text):
        self.asked.append(text)
        if self.unavailable:
            raise OSError("ollama down")
        for needle, verdict in self.table.items():
            if needle in text.lower():
                return verdict
        return (False, "none")


@pytest.fixture
def semantic(monkeypatch):
    monkeypatch.setattr(settings, "privacy_semantic", True)
    monkeypatch.setattr(settings, "privacy_strict", True)
    sp.clear_cache()
    fake = FakeVerdicts({"dizzy": (True, "health"), "barrister": (True, "legal")})
    monkeypatch.setattr(sp, "_ask", fake)
    return fake


def test_semantic_layer_catches_what_keywords_miss(semantic):
    assert decide("I get dizzy whenever I stand up", TOPICS).route == "claude"  # keywords alone miss it
    d = gate.classify("I get dizzy whenever I stand up", TOPICS)
    assert d.route == "local" and d.reasons == ["semantic:health"]


def test_benign_text_still_goes_to_claude_and_is_redacted(semantic):
    d = gate.classify("Email sam@example.com about Friday", TOPICS)
    assert d.route == "claude" and "[EMAIL]" in d.text


def test_keyword_hits_skip_the_model_entirely(semantic):
    assert gate.classify("my health results", TOPICS).route == "local"
    assert semantic.asked == []  # fast path: no model call needed


def test_strict_mode_treats_an_unreachable_checker_as_private(monkeypatch):
    monkeypatch.setattr(settings, "privacy_semantic", True)
    monkeypatch.setattr(settings, "privacy_strict", True)
    sp.clear_cache()
    monkeypatch.setattr(sp, "_ask", FakeVerdicts(unavailable=True))
    d = gate.classify("Plan my Saturday", TOPICS)
    assert d.route == "local" and "strict" in d.reasons[0]


def test_relaxed_mode_falls_back_to_keywords(monkeypatch):
    monkeypatch.setattr(settings, "privacy_semantic", True)
    monkeypatch.setattr(settings, "privacy_strict", False)
    sp.clear_cache()
    monkeypatch.setattr(sp, "_ask", FakeVerdicts(unavailable=True))
    assert gate.classify("Plan my Saturday", TOPICS).route == "claude"


def test_malformed_model_output_counts_as_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "privacy_semantic", True)
    sp.clear_cache()
    monkeypatch.setattr(sp, "_ask", lambda t: (_ for _ in ()).throw(ValueError("not json")))
    assert sp.is_sensitive("anything") is None


def test_verdicts_are_cached(semantic):
    gate.classify("what a lovely day", TOPICS)
    gate.classify("what a lovely day", TOPICS)
    gate.classify("What a  LOVELY day", TOPICS)  # same text modulo case/spacing
    assert len(semantic.asked) == 1


def test_long_messages_are_checked_at_both_ends(semantic):
    gate.classify("start " + "filler " * 600 + " I get dizzy at the end", TOPICS)
    sent = semantic.asked[0]
    assert "start" in sent and "dizzy" in sent and len(sent) < 2100


def test_disabled_layer_does_nothing(monkeypatch):
    monkeypatch.setattr(settings, "privacy_semantic", False)
    called = []
    monkeypatch.setattr(sp, "_ask", lambda t: called.append(t))
    assert gate.classify("I get dizzy whenever I stand up", TOPICS).route == "claude" and called == []


# ---------- wiring: every place that sends text out uses the gate ----------

def test_chat_routes_semantically_private_message_locally(db, semantic, monkeypatch):
    monkeypatch.setattr(llm, "chat_local", lambda req: {"content": "local reply"})
    claude = ScriptedClaude()
    out = agent.chat(db, "I get dizzy whenever I stand up", "sg1", claude_create=claude)
    assert out["route"] == "local" and claude.requests == [] and out["reasons"] == ["semantic:health"]


def test_chat_strict_mode_never_reaches_claude_when_the_checker_is_down(db, monkeypatch):
    monkeypatch.setattr(settings, "privacy_semantic", True)
    monkeypatch.setattr(settings, "privacy_strict", True)
    sp.clear_cache()
    monkeypatch.setattr(sp, "_ask", FakeVerdicts(unavailable=True))
    monkeypatch.setattr(llm, "chat_local", lambda req: (_ for _ in ()).throw(RuntimeError("Local model unavailable")))
    claude = ScriptedClaude(text_resp("must not be used"))
    with pytest.raises(RuntimeError, match="Local model unavailable"):
        agent.chat(db, "Plan my Saturday", "sg2", claude_create=claude)
    assert claude.requests == []  # safe failure: an error, not a leak


def test_stored_items_are_flagged_by_meaning(db, semantic):
    m = mem.remember(db, "I get dizzy when I stand up")
    assert m.sensitivity == "private"
    assert tasks.add(db, "Ask about the barrister's advice").private is True
    assert tasks.add(db, "Buy milk").private is False


def test_web_lookup_queries_get_the_full_check(db, semantic, monkeypatch):
    monkeypatch.setattr(settings, "web_lookups_enabled", True)
    with pytest.raises(lookups.LookupError_, match="private"):
        lookups._ensure("clinic for when I get dizzy")


def test_iban_variants_are_secrets():
    assert decide("my IBAN is DE89370400440532013000", TOPICS).route == "local"
    assert decide("pay GB29 NWBK 6016 1331 9268 19", TOPICS).route == "local"


def test_ollama_request_shape(monkeypatch):
    """The real request asks for structured JSON, no thinking, temperature 0."""
    seen = {}

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"message": {"content": json.dumps({"sensitive": True, "category": "health"})}}).encode()

    def fake_urlopen(req, timeout=0):
        seen["body"] = json.loads(req.data)
        return R()

    sp.clear_cache()
    monkeypatch.undo()  # use the real _ask with a fake network
    monkeypatch.setattr(sp.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sp.json, "load", lambda r: json.loads(r.read()))
    assert sp.is_sensitive("some text") == (True, "health")
    b = seen["body"]
    assert b["think"] is False and b["options"]["temperature"] == 0 and b["format"]["required"] == ["sensitive", "category"]
