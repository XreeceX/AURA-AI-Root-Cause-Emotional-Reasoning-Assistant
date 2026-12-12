import json
import re
import time
from datetime import datetime
from pathlib import Path

from app.core import llm
from app.models import Event
from app.services import agent, ics, jobs, memory as mem, style, tasks, tools
from app.services.calendar import LocalCalendar
from app.settings import settings

from conftest import ScriptedClaude, text_resp, tool_resp

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CANARY = "XYZZY"


def seed_private(db):
    """One private item of every kind. 'health' is a never-send topic in the example profile."""
    mem.remember(db, f"{CANARY} health note about my medication")
    LocalCalendar(db).create_event(f"{CANARY} health check with Dr Patel", datetime(2026, 12, 20, 9), datetime(2026, 12, 20, 10),
                                   notes=f"{CANARY} bring results, call 07700 900123 or me@example.com")
    tasks.add(db, f"{CANARY} book health screening", datetime(2026, 12, 21, 9))
    jobs.add(db, "Acme", "Python Developer", "Remote", notes=f"{CANARY} my health insurance matters here")
    style.add_sample(db, f"{CANARY} please send the health report to my doctor today", "work")


READ_CALLS = [
    ("search_memory", {"query": "health note medication"}),
    ("list_events", {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"}),
    ("list_tasks", {}),
    ("list_jobs", {}),
    ("get_style_examples", {"topic": "health report doctor"}),
]


def test_no_private_text_reaches_claude_through_any_read_tool(db):
    seed_private(db)
    for name, args in READ_CALLS:
        out = json.dumps(tools.execute(db, name, args, cloud=True))
        assert CANARY not in out, f"{name} leaked private text to the cloud route"


def test_local_route_still_sees_everything(db):
    seed_private(db)
    hits = {name: json.dumps(tools.execute(db, name, args, cloud=False)) for name, args in READ_CALLS}
    for name in ("search_memory", "list_events", "list_tasks", "list_jobs", "get_style_examples"):
        assert CANARY in hits[name], name


def test_pii_in_event_text_is_masked_and_dates_are_not_mangled(db):
    LocalCalendar(db).create_event("Lunch with Sam", datetime(2026, 12, 20, 12), datetime(2026, 12, 20, 13),
                                   notes="Reach Sam on 07700 900123 or sam@example.com")
    ev = tools.execute(db, "list_events", {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"}, cloud=True)["events"][0]
    assert "07700" not in ev["notes"] and "sam@example.com" not in ev["notes"] and "[PHONE]" in ev["notes"] and "[EMAIL]" in ev["notes"]
    assert ev["start"] == "2026-12-20T12:00:00" and ev["title"] == "Lunch with Sam"  # dates and normal text untouched


def test_private_event_reaches_claude_only_as_withheld_in_a_real_agent_run(db):
    seed_private(db)
    claude = ScriptedClaude(tool_resp("list_events", {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"}), text_resp("ok"))
    agent.chat(db, "What is on my calendar in December?", "sec1", claude_create=claude)
    everything_claude_saw = json.dumps(claude.requests, default=str)
    assert CANARY not in everything_claude_saw and "withheld" in everything_claude_saw


def test_api_key_never_appears_in_logs_or_requests(db, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "NOT-A-REAL-KEY-SECRETSECRETSECRET")
    claude = ScriptedClaude(text_resp("hello"))
    agent.chat(db, "Plan my Saturday", "sec2", claude_create=claude)
    assert "SECRETSECRET" not in json.dumps(claude.requests, default=str)
    assert "SECRETSECRET" not in settings.audit_path.read_text(encoding="utf-8")


# ---------- hostile calendar files ----------

def _vcal(*props):
    return "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n" + "".join(p + "\r\n" for p in props) + "END:VEVENT\r\nEND:VCALENDAR\r\n"


def test_hostile_recurrence_rules_cannot_crash_or_hang_the_import(db):
    now = datetime(2026, 12, 14, 8, 0)
    hostile = [
        "RRULE:FREQ=DAILY;INTERVAL=999999999999",
        "RRULE:FREQ=WEEKLY;COUNT=abc",
        "RRULE:FREQ=YEARLY;INTERVAL=99999999",
        "RRULE:FREQ=DAILY;INTERVAL=0",
        "RRULE:FREQ=MONTHLY;INTERVAL=-5",
        "RRULE:FREQ=DAILY;UNTIL=garbage",
    ]
    started = time.time()
    for i, rule in enumerate(hostile):
        r = ics.import_text(db, _vcal(f"DTSTART:20261215T0{i}0000", f"DTEND:20261215T0{i}3000", f"SUMMARY:Evil {i}", rule), now)
        assert r["added"] >= 1  # at least the first occurrence survives
    assert time.time() - started < 5


def test_ancient_start_date_is_bounded(db):
    started = time.time()
    ics.import_text(db, _vcal("DTSTART:00010101T090000", "DTEND:00010101T100000", "SUMMARY:Old", "RRULE:FREQ=DAILY"), datetime(2026, 12, 14))
    assert time.time() - started < 5


def test_html_in_calendar_titles_is_stored_inertly_and_returned_as_json(client, db):
    raw = _vcal("DTSTART:20261215T090000", "DTEND:20261215T100000", "SUMMARY:<img src=x onerror=alert(1)>")
    client.post("/api/calendar/import", json={"ics": raw})
    r = client.get("/api/events", params={"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"})
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()[0]["title"] == "<img src=x onerror=alert(1)>"


# ---------- request guards ----------

def test_host_header_variants(client):
    assert client.get("/health", headers={"host": "localhost:8000"}).status_code == 200
    assert client.get("/health", headers={"host": "127.0.0.1"}).status_code == 200
    assert client.get("/health", headers={"host": "[::1]:8000"}).status_code == 200
    for bad in ("localhost.evil.com", "evil.com:8000", "127.0.0.1.evil.com:8000", "0.0.0.0:8000", ""):
        assert client.get("/health", headers={"host": bad}).status_code == 403, bad


def test_every_state_changing_endpoint_blocks_cross_site_origins(client):
    evil = {"origin": "https://evil.example"}
    for method, path, body in [
        ("post", "/api/chat", {"message": "hi"}), ("post", "/api/chat/stream", {"message": "hi"}),
        ("post", "/api/pause", {"paused": True}), ("post", "/api/approvals/1/approve", None),
        ("post", "/api/memory", {"text": "x"}), ("delete", "/api/memory/1", None),
        ("post", "/api/tasks", {"title": "x"}), ("post", "/api/jobs", {"company": "a", "role": "b"}),
        ("post", "/api/calendar/import", {"ics": "x"}), ("post", "/api/brief", None),
        ("put", "/api/drafts/1", {"body": "x"}), ("post", "/api/drafts/1/send", None),
        ("post", "/api/private/task/1", {"private": False}), ("post", "/api/notifications/1/read", None),
        ("post", "/api/tasks/1/complete", None), ("put", "/api/jobs/1", {"status": "applied"}),
    ]:
        r = getattr(client, method)(path, headers=evil, **({"json": body} if body is not None else {}))
        assert r.status_code == 403, f"{method.upper()} {path} accepted a cross-site request"


def test_frontend_has_no_html_injection_sinks():
    sinks = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|srcdoc")
    for f in FRONTEND.glob("*.js"):
        code = "\n".join(l for l in f.read_text(encoding="utf-8").splitlines() if not l.strip().startswith("//"))
        assert not sinks.search(code), f"{f.name} uses an HTML injection sink"
    page = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert "<script src=\"aura.js\"></script>" in page and not re.search(r"<script(?![^>]*\bsrc=)", page)  # no inline scripts
    assert not re.search(r"https?://", page.replace("http://127.0.0.1", ""))  # nothing loaded from the internet


def test_server_binds_to_loopback_by_default():
    assert settings.host == "127.0.0.1"
    run_py = (Path(__file__).resolve().parents[2] / "run.py").read_text(encoding="utf-8")
    assert 'HOST, PORT = "127.0.0.1"' in run_py
