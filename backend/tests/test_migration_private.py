import json
import sqlite3
from datetime import datetime

import pytest
from sqlmodel import select

from app import db as dbmod
from app.models import Event, Task
from app.services import ics, jobs, tasks, tools
from app.services.calendar import LocalCalendar
from app.settings import settings

OLD_SCHEMA = [
    "CREATE TABLE event (id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, start DATETIME NOT NULL, end DATETIME NOT NULL, "
    "notes VARCHAR NOT NULL, created_at DATETIME NOT NULL)",
    "CREATE TABLE task (id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, due DATETIME, done BOOLEAN NOT NULL, "
    "created_at DATETIME NOT NULL, completed_at DATETIME)",
]


def old_database(folder):
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / "aura.db")
    for ddl in OLD_SCHEMA:
        conn.execute(ddl)
    conn.execute("INSERT INTO event VALUES (1, 'Old dentist', '2026-12-20 09:00:00', '2026-12-20 10:00:00', '', '2026-12-01 00:00:00')")
    conn.execute("INSERT INTO task VALUES (1, 'Old task', NULL, 0, '2026-12-01 00:00:00', NULL)")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()


# ---------- migrations ----------

def test_old_database_gains_new_columns_and_keeps_its_data(tmp_path, monkeypatch):
    folder = tmp_path / "old"
    old_database(folder)
    monkeypatch.setattr(settings, "data_dir", folder)
    dbmod.reset_engine()
    dbmod.init_db()
    with dbmod.get_session() as db:
        ev = db.exec(select(Event)).one()
        assert ev.title == "Old dentist" and ev.private is False  # existing rows get the default
        assert db.exec(select(Task)).one().private is False
    assert "event.private" in settings.audit_path.read_text(encoding="utf-8")
    conn = sqlite3.connect(folder / "aura.db")
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == dbmod.SCHEMA_VERSION
    finally:
        conn.close()


def test_init_db_twice_is_harmless(db):
    dbmod.init_db()
    dbmod.init_db()


def test_database_from_a_newer_aura_is_refused(tmp_path, monkeypatch):
    folder = tmp_path / "future"
    monkeypatch.setattr(settings, "data_dir", folder)
    dbmod.reset_engine()
    dbmod.init_db()
    conn = sqlite3.connect(folder / "aura.db")
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    dbmod.reset_engine()
    with pytest.raises(dbmod.SchemaTooNew, match="newer AURA"):
        dbmod.init_db()


# ---------- private flag ----------

def test_items_are_flagged_private_automatically(db):
    assert LocalCalendar(db).create_event("Health check", datetime(2026, 12, 20, 9), datetime(2026, 12, 20, 10)).private is True
    assert LocalCalendar(db).create_event("Gym", datetime(2026, 12, 21, 9), datetime(2026, 12, 21, 10)).private is False
    assert tasks.add(db, "Renew my passport").private is True
    assert tasks.add(db, "Buy milk").private is False
    assert jobs.add(db, "Acme", "Dev", notes="discuss mortgage-friendly salary").private is True
    out = tools.execute(db, "draft_message", {"recipient": "Sam", "body": "About my medication refill"}, cloud=False)
    assert db.get(__import__("app.models", fromlist=["Draft"]).Draft, out["draft_id"]).private is True


def test_imported_ics_events_are_screened_too(db):
    raw = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20261220T090000\r\nDTEND:20261220T100000\r\nSUMMARY:Therapy session\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    ics.import_text(db, raw, datetime(2026, 12, 14))
    assert db.exec(select(Event)).one().private is True


def test_manual_flag_hides_text_even_when_no_keyword_matches(db):
    ev = LocalCalendar(db).create_event("Lunch with Alex", datetime(2026, 12, 22, 12), datetime(2026, 12, 22, 13), notes="the big news")
    before = tools.execute(db, "list_events", {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"}, cloud=True)["events"][0]
    assert before["title"] == "Lunch with Alex"
    ev.private = True
    db.add(ev)
    db.commit()
    after = tools.execute(db, "list_events", {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"}, cloud=True)["events"][0]
    assert after["title"] == tools.WITHHELD and after["notes"] == tools.WITHHELD
    assert after["start"] == "2026-12-22T12:00:00" and after["id"] == ev.id  # the model can still see that something exists
    local = tools.execute(db, "list_events", {"start": "2026-12-01T00:00:00", "end": "2026-12-31T00:00:00"}, cloud=False)["events"][0]
    assert local["title"] == "Lunch with Alex"


def test_private_flag_api_roundtrip(client, db):
    t = tasks.add(db, "Pay the electricity bill")
    r = client.post(f"/api/private/task/{t.id}", json={"private": True})
    assert r.status_code == 200 and r.json()["private"] is True
    assert client.get("/api/tasks").json()[0]["private"] is True
    db.expire_all()  # this test's session is long-lived; the app opens a fresh one per request
    cloud = tools.execute(db, "list_tasks", {}, cloud=True)["tasks"][0]
    assert cloud["title"] == tools.WITHHELD
    assert client.post(f"/api/private/task/{t.id}", json={"private": False}).json()["private"] is False
    assert client.post("/api/private/nonsense/1", json={"private": True}).status_code == 404
    assert client.post("/api/private/task/999", json={"private": True}).status_code == 404


def test_private_flag_endpoint_blocks_cross_site(client):
    assert client.post("/api/private/task/1", json={"private": False}, headers={"origin": "https://evil.example"}).status_code == 403
