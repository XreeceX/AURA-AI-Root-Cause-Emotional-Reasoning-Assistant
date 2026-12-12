"""In-process scheduler: no extra service, no new dependency.

`tick` does all the due work and is a plain function (easy to test). A daemon
thread calls it every 30 seconds. Every notification carries a dedupe key, so a
restart or a double tick never creates the same one twice.

Jobs: morning brief (once per day, at brief_time or on the first tick after it),
task reminders, event reminders. Pausing (kill switch) stops all of it.
"""
import threading
from datetime import datetime, timedelta
from typing import Callable, List, Optional

from sqlmodel import Session, select

from ..core import audit, killswitch
from ..db import get_session
from ..models import Event, Notification, Task
from ..settings import settings
from . import brief as brief_svc
from . import embeddings, phone
from . import tasks as tasks_svc


def _exists(db: Session, key: str) -> bool:
    return db.exec(select(Notification).where(Notification.dedupe_key == key)).first() is not None


def notify(db: Session, kind: str, title: str, body: str, key: str) -> Optional[Notification]:
    if key and _exists(db, key):
        return None
    n = Notification(kind=kind, title=title, body=body, dedupe_key=key)
    db.add(n)
    db.commit()
    db.refresh(n)
    phone.push_notification(n)
    return n


def _brief_due(now: datetime) -> bool:
    h, m = (int(x) for x in settings.brief_time.split(":"))
    return now >= now.replace(hour=h, minute=m, second=0, microsecond=0)


def make_brief(db: Session, now: Optional[datetime] = None, chat_local: Optional[Callable] = None, force: bool = False):
    now = now or datetime.now()
    key = f"brief:{now:%Y-%m-%d}" if not force else f"brief:{now:%Y-%m-%d %H:%M:%S.%f}"
    if _exists(db, key):
        return None
    body = brief_svc.render(brief_svc.gather(db, now), chat_local)
    return notify(db, "brief", f"Briefing · {now:%a %d %b}", body, key)


def tick(db: Session, now: Optional[datetime] = None, chat_local: Optional[Callable] = None) -> List[Notification]:
    """Run everything that is due at `now`. Returns the notifications created."""
    if killswitch.is_paused():
        return []
    now = now or datetime.now()
    made: List[Notification] = []

    if _brief_due(now):
        n = make_brief(db, now, chat_local)
        if n:
            made.append(n)

    lead = timedelta(minutes=settings.reminder_lead_minutes)
    for t in db.exec(select(Task).where(Task.done == False, Task.due != None)).all():  # noqa: E711,E712
        if now >= t.due - lead and now <= t.due + timedelta(hours=1):
            n = notify(db, "reminder", f"Task due {t.due:%H:%M}", t.title, f"task:{t.id}:{t.due.isoformat()}")
            if n:
                made.append(n)

    for e in db.exec(select(Event).where(Event.start > now - timedelta(minutes=1), Event.start <= now + lead)).all():
        n = notify(db, "reminder", f"Starting {e.start:%H:%M}", e.title, f"event:{e.id}:{e.start.isoformat()}")
        if n:
            made.append(n)

    embeddings.backfill(db, limit=20)  # catch up on memories saved while the embedding model was unavailable
    return made


def mark_read(db: Session, notification_id: int) -> bool:
    n = db.get(Notification, notification_id)
    if not n:
        return False
    n.read = True
    db.add(n)
    db.commit()
    return True


# ---------- background thread ----------

_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def _loop():
    while not _stop.wait(30):
        try:
            with get_session() as db:
                tick(db)
        except Exception as e:  # never let the scheduler die; leave a trace instead
            audit.log("scheduler_error", error=str(e))


def start() -> None:
    global _thread
    if not settings.scheduler_enabled or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="aura-scheduler", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
