from datetime import datetime, timedelta

from app.core import killswitch
from app.models import Notification
from app.services import brief, jobs, memory as mem, scheduler, tasks, tools
from app.services.calendar import LocalCalendar
from app.settings import settings

from sqlmodel import select

NOW = datetime(2026, 12, 14, 8, 0)  # a Monday, after the 07:30 brief time


def seed(db):
    p = settings.profile_path
    p.write_text(p.read_text(encoding="utf-8").replace("target_roles: []", "target_roles: [python developer]"), encoding="utf-8")
    mem.remember(db, "a note to forget")
    cal = LocalCalendar(db)
    cal.create_event("Gym", datetime(2026, 12, 14, 18), datetime(2026, 12, 14, 19))
    cal.create_event("Dentist", datetime(2026, 12, 15, 15), datetime(2026, 12, 15, 16))
    tasks.add(db, "Send invoice", datetime(2026, 12, 13, 9))  # overdue
    tasks.add(db, "Buy gift", datetime(2026, 12, 14, 20))  # due today
    jobs.add(db, "Acme", "Python Developer", "Remote")
    tools.execute(db, "forget", {"memory_id": 1})  # queues an approval


def test_plain_brief_contains_the_day(db):
    seed(db)
    text = brief.render_plain(brief.gather(db, NOW))
    for needle in ("Monday 14 December", "18:00 Gym", "15:00 Dentist", "OVERDUE: Send invoice", "Buy gift",
                   "1 approval(s)", "Python Developer at Acme", "Claude spend today"):
        assert needle in text, needle


def test_empty_day_still_renders(db):
    text = brief.render_plain(brief.gather(db, NOW))
    assert "Nothing scheduled." in text


def test_polish_used_only_when_details_survive(db):
    seed(db)
    settings.brief_use_model = True
    try:
        plain = brief.render_plain(brief.gather(db, NOW))
        good = plain + "\nHave a great day, I am here if you need me."
        assert brief.render(brief.gather(db, NOW), lambda r: {"content": good}) == good
        dropped = "Morning! You have a busy day ahead with several things, have a lovely one."
        assert brief.render(brief.gather(db, NOW), lambda r: {"content": dropped}) == plain  # times lost -> plain
        def down(_r):
            raise RuntimeError("ollama down")
        assert brief.render(brief.gather(db, NOW), down) == plain
    finally:
        settings.brief_use_model = False


def test_polished_brief_is_stripped_of_markdown_and_emoji(db):
    seed(db)
    settings.brief_use_model = True
    try:
        plain = brief.render_plain(brief.gather(db, NOW))
        messy = "**" + plain.replace("TODAY", "Today") + "** \U0001F60A"
        out = brief.render(brief.gather(db, NOW), lambda r: {"content": messy})
        assert "*" not in out and "\U0001F60A" not in out and "18:00 Gym" in out
    finally:
        settings.brief_use_model = False


def test_tick_makes_one_brief_per_day(db):
    assert len(scheduler.tick(db, NOW)) == 1
    assert scheduler.tick(db, NOW + timedelta(hours=2)) == []  # same day: nothing new
    assert len(scheduler.tick(db, NOW + timedelta(days=1))) == 1  # next day: a new one


def test_no_brief_before_brief_time(db):
    assert scheduler.tick(db, datetime(2026, 12, 14, 6, 0)) == []


def test_task_and_event_reminders_fire_once(db):
    tasks.add(db, "Call mum", datetime(2026, 12, 14, 9, 0))
    LocalCalendar(db).create_event("Standup", datetime(2026, 12, 14, 9, 5), datetime(2026, 12, 14, 9, 30))
    early = datetime(2026, 12, 14, 8, 50)
    made = scheduler.tick(db, early)
    kinds = sorted(n.title for n in made if n.kind == "reminder")
    assert kinds == ["Starting 09:05", "Task due 09:00"]
    assert [n for n in scheduler.tick(db, early + timedelta(minutes=1)) if n.kind == "reminder"] == []


def test_completed_tasks_do_not_remind(db):
    t = tasks.add(db, "Done already", datetime(2026, 12, 14, 9, 0))
    tasks.complete(db, t.id)
    assert [n for n in scheduler.tick(db, datetime(2026, 12, 14, 8, 50)) if n.kind == "reminder"] == []


def test_paused_scheduler_does_nothing(db):
    killswitch.set_paused(True)
    try:
        assert scheduler.tick(db, NOW) == []
    finally:
        killswitch.set_paused(False)


def test_mark_read(db):
    n = scheduler.tick(db, NOW)[0]
    assert scheduler.mark_read(db, n.id) and not scheduler.mark_read(db, 999)
    assert db.get(Notification, n.id).read is True


def test_api_notifications_and_brief_now(client, db):
    r = client.post("/api/brief")
    assert r.status_code == 200 and "Good" in r.json()["body"]
    items = client.get("/api/notifications").json()
    assert len(items) == 1
    assert client.post(f"/api/notifications/{items[0]['id']}/read").json() == {"read": True}
    assert client.get("/api/notifications").json() == []
    killswitch.set_paused(True)
    try:
        assert client.post("/api/brief").status_code == 423
    finally:
        killswitch.set_paused(False)


def test_brief_now_can_be_made_repeatedly(db):
    a = scheduler.make_brief(db, NOW, force=True)
    b = scheduler.make_brief(db, NOW + timedelta(seconds=1), force=True)
    assert a and b and a.id != b.id
