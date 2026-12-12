import pytest

from app.core import audit, privacy
from app.core.profile import private_topics

TOPICS = ["health", "bank", "password", "salary slip"]


@pytest.mark.parametrize("text", [
    "my banking details", "bank's address", "banks are closed", "I was banked yesterday?",
    "ｈｅａｌｔｈ check",            # fullwidth letters
    "he​alth check", "he­alth check",             # zero-width / soft hyphen
    "my passwords", "salary   slip please", "SALARY SLIP", "HEALTH insurance",
    "password is hunter2", "pin: 4921", "the secret is swordfish",
    # Dummy credentials are assembled at runtime so no secret-shaped literal sits in the source
    # (hosting providers' push protection pattern-matches on those).
    "AKIA" + "IOSFODNN7EXAMPLE", "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    "-----BEGIN RSA " + "PRIVATE KEY-----", "card 4111 1111 1111 1111", "xox" + "b-1234567890-abcdefghij",
    "sk-" + "live_abcdefghijklmnopqrstuvwx", "token = abcdef123456",
    "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0a1b2c3d4",       # long opaque string
])
def test_private_content_stays_local(text):
    assert privacy.decide(text, TOPICS).route == "local", text


@pytest.mark.parametrize("text", [
    "Plan my Saturday", "a healthy lunch", "Book a table for two on Friday", "Find me a python developer role in Leeds",
    "river bank walk this weekend?",  # known limit: 'bank' alone is matched, see test below
    "What's the weather like", "Remind me to call mum at 6pm",
])
def test_ordinary_text_goes_to_claude(text):
    d = privacy.decide(text, TOPICS)
    if "river bank" in text:
        assert d.route == "local"  # conservative by design: a false positive is safe, a leak is not
    else:
        assert d.route == "claude", (text, d.reasons)


def test_baseline_topics_apply_without_any_profile_list():
    topics = private_topics({})
    for phrase in ("my medication schedule", "my mortgage statement", "renew my passport", "my divorce lawyer", "bank account number"):
        assert privacy.decide(phrase, topics).route == "local", phrase
    assert privacy.decide("Plan my Saturday", topics).route == "claude"


def test_profile_can_disable_baseline_but_keeps_its_own_list():
    topics = private_topics({"privacy": {"never_send_topics": ["gym"], "disable_baseline": True}})
    assert topics == ["gym"]
    assert privacy.decide("my mortgage", topics).route == "claude"
    assert privacy.decide("my gym plan", topics).route == "local"


def test_your_topics_are_merged_with_the_baseline_without_duplicates():
    topics = private_topics({"privacy": {"never_send_topics": ["gym", "health"]}})
    assert topics.count("health") == 1 and "gym" in topics and "passport" in topics


def test_redaction_still_masks_identifiers_for_claude():
    d = privacy.decide("Email jane@example.com or ring +44 7700 900123", TOPICS)
    assert d.route == "claude" and "[EMAIL]" in d.text and "[PHONE]" in d.text


def test_multiword_topic_is_not_split_across_unrelated_words():
    assert privacy.decide("my salary is fine, send the slip later", TOPICS).route == "claude"


def test_audit_log_rotates_and_keeps_five(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "MAX_BYTES", 200)
    folder = tmp_path / "rotation"
    path = folder / "audit.jsonl"
    for i in range(60):
        audit.log("e", path=path, n=i, pad="x" * 40)
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["audit.1.jsonl", "audit.2.jsonl", "audit.3.jsonl", "audit.4.jsonl", "audit.5.jsonl", "audit.jsonl"]
    assert path.stat().st_size < 400  # the live file stays small
