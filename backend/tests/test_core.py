import json

from fastapi.testclient import TestClient

from app.core import audit, llm, privacy
from app.core.profile import cloud_view

PROFILE = {
    "name": "Test User",
    "home_city": "Testville",
    "privacy": {"never_send_topics": ["health", "bank"]},
    "private": {"medication": "secret-med"},
}


def test_private_topic_stays_local():
    d = privacy.decide("Book me a health check next week", PROFILE["privacy"]["never_send_topics"])
    assert d.route == "local"
    assert "topic:health" in d.reasons


def test_secret_values_stay_local():
    assert privacy.decide("my card is 4111 1111 1111 1111", []).route == "local"
    assert privacy.decide("password: hunter2", []).route == "local"


def test_identifiers_are_redacted_for_claude():
    d = privacy.decide("Email jane.doe@example.com or call +44 7700 900123 about dinner", [])
    assert d.route == "claude"
    assert "jane.doe@example.com" not in d.text and "[EMAIL]" in d.text
    assert "7700" not in d.text and "[PHONE]" in d.text


def test_topic_match_is_whole_word():
    # "healthy" is not the topic "health"
    assert privacy.decide("Suggest a healthy lunch spot", ["health"]).route == "claude"


def test_cloud_view_drops_private_section():
    view = cloud_view(PROFILE)
    assert "private" not in view and "privacy" not in view and view["name"] == "Test User"
    assert "private" in PROFILE  # original untouched


def test_dry_run_payload_has_no_private_data(tmp_path, monkeypatch):
    monkeypatch.setattr(llm.settings, "data_dir", tmp_path)
    a = llm.ask("Plan my Saturday, email me at me@example.com", dry_run=True, profile=PROFILE)
    assert a.route == "claude" and a.payload["model"] == "claude-opus-5-5"
    sent = json.dumps(a.payload)
    assert "secret-med" not in sent and "me@example.com" not in sent
    assert a.payload["fallbacks"] == "default"


def test_force_local(tmp_path, monkeypatch):
    monkeypatch.setattr(llm.settings, "data_dir", tmp_path)
    a = llm.ask("Plan my Saturday", dry_run=True, force_local=True, profile=PROFILE)
    assert a.route == "local" and a.payload["model"] == llm.settings.local_model


def test_audit_log_appends(tmp_path):
    path = tmp_path / "audit.jsonl"
    audit.log("a", path=path, x=1)
    audit.log("b", path=path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(l)["event"] for l in lines] == ["a", "b"]


def test_health_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(llm.settings, "data_dir", tmp_path)
    from app.main import app

    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        r = c.get("/health")
        assert r.status_code == 200 and r.json()["ok"] is True
        assert c.get("/").status_code == 200
