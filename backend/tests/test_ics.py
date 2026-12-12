from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

from app.models import Event
from app.services import ics
from app.services.calendar import LocalCalendar

NOW = datetime(2026, 12, 14, 8, 0)


def cal(*events):
    body = "".join(events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}END:VCALENDAR\r\n"


def vevent(*props):
    return "BEGIN:VEVENT\r\n" + "".join(p + "\r\n" for p in props) + "END:VEVENT\r\n"


def titles(db):
    return sorted((e.title, e.start) for e in db.exec(select(Event)).all())


def test_basic_event_with_escapes_and_folding(db):
    raw = cal(vevent("DTSTART:20261215T150000", "DTEND:20261215T160000",
                     "SUMMARY:Dentist\\, Dr Patel", "DESCRIPTION:Bring forms\\nand ID that has a long line that is folded",
                     " across two lines"))
    r = ics.import_text(db, raw, NOW)
    assert r["added"] == 1
    e = db.exec(select(Event)).one()
    assert e.title == "Dentist, Dr Patel" and e.start == datetime(2026, 12, 15, 15) and "Bring forms\nand ID" in e.notes
    assert "across two lines" in e.notes


def test_utc_converted_to_local():
    raw = cal(vevent("DTSTART:20261215T150000Z", "DTEND:20261215T160000Z", "SUMMARY:UTC meeting"))
    events, bad = ics.parse(raw)
    expected = datetime(2026, 12, 15, 15, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    assert events[0].start == expected and bad == 0


def test_tzid_all_day_duration_and_defaults():
    raw = cal(
        vevent("DTSTART;TZID=Europe/London:20261215T090000", "DTEND;TZID=Europe/London:20261215T100000", "SUMMARY:Tz"),
        vevent("DTSTART;VALUE=DATE:20261216", "DTEND;VALUE=DATE:20261217", "SUMMARY:Holiday"),
        vevent("DTSTART:20261217T100000", "DURATION:PT90M", "SUMMARY:Dur"),
        vevent("DTSTART:20261218T100000", "SUMMARY:NoEnd"),
        vevent("DTSTART;VALUE=DATE:20261219", "SUMMARY:AllDayNoEnd"),
    )
    ev, bad = ics.parse(raw)
    by = {e.title: e for e in ev}
    assert by["Tz"].start == datetime(2026, 12, 15, 9)
    assert by["Holiday"].start == datetime(2026, 12, 16) and by["Holiday"].end == datetime(2026, 12, 17)
    assert by["Dur"].end - by["Dur"].start == timedelta(minutes=90)
    assert by["NoEnd"].end - by["NoEnd"].start == timedelta(hours=1)
    assert by["AllDayNoEnd"].end - by["AllDayNoEnd"].start == timedelta(days=1)


def test_garbage_events_are_counted_not_fatal(db):
    raw = cal(vevent("SUMMARY:No start"), vevent("DTSTART:not-a-date", "SUMMARY:Bad"),
              vevent("DTSTART:20261215T090000", "SUMMARY:Good"))
    r = ics.import_text(db, raw, NOW)
    assert r["added"] == 1 and r["unreadable"] == 2


def test_import_twice_is_idempotent(db):
    raw = cal(vevent("DTSTART:20261215T090000", "DTEND:20261215T100000", "SUMMARY:Once"))
    assert ics.import_text(db, raw, NOW)["added"] == 1
    again = ics.import_text(db, raw, NOW)
    assert again["added"] == 0 and again["duplicates"] == 1


def test_weekly_recurrence_with_byday_and_count(db):
    raw = cal(vevent("DTSTART:20261214T180000", "DTEND:20261214T190000", "SUMMARY:Gym", "RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=5"))
    ics.import_text(db, raw, NOW)
    starts = [s for _, s in titles(db)]
    assert starts == [datetime(2026, 12, 14, 18), datetime(2026, 12, 16, 18), datetime(2026, 12, 21, 18),
                      datetime(2026, 12, 23, 18), datetime(2026, 12, 28, 18)]


def test_daily_until_and_interval():
    ev, _ = ics.parse(cal(vevent("DTSTART:20261214T090000", "DTEND:20261214T093000", "SUMMARY:Standup",
                                  "RRULE:FREQ=DAILY;INTERVAL=2;UNTIL=20261220T000000Z")))
    out, unsup = ics.expand(ev[0], NOW)
    assert [o.start.day for o in out] == [14, 16, 18, 20][:len(out)] and not unsup
    assert all(o.end - o.start == timedelta(minutes=30) for o in out)


def test_monthly_skips_missing_days_and_respects_horizon():
    ev, _ = ics.parse(cal(vevent("DTSTART:20261031T100000", "DTEND:20261031T110000", "SUMMARY:Month end", "RRULE:FREQ=MONTHLY")))
    out, _ = ics.expand(ev[0], datetime(2026, 11, 1))
    # Oct 31 is inside the one-day look-back; Nov has no 31st; Dec 31 and Jan 31 count; Feb has none;
    # Mar 31 is past the 120-day horizon.
    assert [o.start.month for o in out] == [10, 12, 1]


def test_past_occurrences_are_not_imported(db):
    raw = cal(vevent("DTSTART:20260105T090000", "DTEND:20260105T100000", "SUMMARY:Weekly", "RRULE:FREQ=WEEKLY"))
    ics.import_text(db, raw, NOW)
    assert min(s for _, s in titles(db)) >= NOW - timedelta(days=1)
    assert len(titles(db)) <= ics.MAX_OCCURRENCES


def test_unsupported_rule_keeps_first_occurrence(db):
    raw = cal(vevent("DTSTART:20261215T090000", "DTEND:20261215T100000", "SUMMARY:Odd", "RRULE:FREQ=MONTHLY;BYSETPOS=-1;BYDAY=FR"))
    r = ics.import_text(db, raw, NOW)
    assert r["added"] == 1 and r["unsupported"] == 1


def test_size_limit(db):
    with pytest.raises(ValueError):
        ics.import_text(db, "x" * (ics.MAX_BYTES + 1))


def test_export_roundtrip(db):
    c = LocalCalendar(db)
    c.create_event("Lunch, with; Sam", datetime(2026, 12, 15, 12), datetime(2026, 12, 15, 13), notes="line1\nline2")
    text = ics.export_text(db)
    assert text.startswith("BEGIN:VCALENDAR") and "\r\n" in text
    assert all(len(l.encode()) <= 75 for l in text.split("\r\n"))
    db.delete(db.exec(select(Event)).one())
    db.commit()
    r = ics.import_text(db, text, NOW)
    e = db.exec(select(Event)).one()
    assert r["added"] == 1 and e.title == "Lunch, with; Sam" and e.notes == "line1\nline2"


def test_long_title_is_folded_and_restored(db):
    LocalCalendar(db).create_event("T" * 200, datetime(2026, 12, 15, 12), datetime(2026, 12, 15, 13))
    text = ics.export_text(db)
    assert all(len(l.encode()) <= 75 for l in text.split("\r\n"))
    assert ics.parse(text)[0][0].title == "T" * 200


def test_api_import_export(client):
    raw = cal(vevent("DTSTART:20261215T090000", "DTEND:20261215T100000", "SUMMARY:Via API"))
    r = client.post("/api/calendar/import", json={"ics": raw})
    assert r.status_code == 200 and r.json()["added"] == 1
    out = client.get("/api/calendar/export")
    assert out.headers["content-type"].startswith("text/calendar") and "Via API" in out.text
    assert client.post("/api/calendar/import", json={"ics": ""}).status_code == 422
