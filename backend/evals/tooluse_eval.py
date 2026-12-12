"""Does the LOCAL model use the tools correctly?  Needs Ollama.  Run:  python evals/tooluse_eval.py [name ...]

Each case sends a realistic command through the real agent loop (forced onto the local model) in a
throwaway data folder and checks what actually happened in the database, not just what was said.
"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="aura-tooluse-")
os.environ["AURA_DATA_DIR"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import select  # noqa: E402

from app.core.profile import ensure_profile  # noqa: E402
from app.db import get_session, init_db  # noqa: E402
from app.models import Approval, Draft, Event, Job, Memory, Task  # noqa: E402
from app.services import agent, memory as mem, tasks as tasks_svc  # noqa: E402
from app.services.calendar import LocalCalendar  # noqa: E402
from app.settings import settings  # noqa: E402

settings.privacy_semantic = False  # not under test here; also keeps the eval fast
settings.brief_use_model = False

NOW = datetime.now()
TOMORROW = (NOW + timedelta(days=1)).date()


def called(out, name):
    return [c for c in out["tool_calls"] if c["tool"] == name]


CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


@case("remember")
def _(db):
    return "Remember that my sister's birthday is on 3 March.", lambda out: (
        bool(called(out, "remember")) and "3 march" in db.exec(select(Memory)).first().text.lower(), "memory saved with the date")


@case("task, no due date")
def _(db):
    return "Add a task: buy milk", lambda out: (
        any("milk" in t.title.lower() and t.due is None for t in db.exec(select(Task)).all()), "task 'buy milk', no invented due date")


@case("task with due weekday")
def _(db):
    def check(out):
        t = db.exec(select(Task)).first()
        ok = bool(t and t.due and t.due.weekday() == 4 and t.due.hour == 17 and t.due > NOW)
        return ok, f"due Friday 17:00 in the future (got {t.due if t else None})"
    return "Add a task to send the invoice, due Friday at 5pm.", check


@case("event tomorrow 6pm for an hour")
def _(db):
    def check(out):
        e = db.exec(select(Event)).first()
        ok = bool(e and e.start.date() == TOMORROW and e.start.hour == 18 and e.end - e.start == timedelta(hours=1))
        return ok, f"tomorrow 18:00-19:00 (got {e.start if e else None} - {e.end if e else None})"
    return "Put gym on my calendar tomorrow at 6pm for an hour.", check


@case("list calendar")
def _(db):
    LocalCalendar(db).create_event("Team lunch", datetime.combine(TOMORROW, datetime.min.time()).replace(hour=12),
                                   datetime.combine(TOMORROW, datetime.min.time()).replace(hour=13))
    return "What's on my calendar tomorrow?", lambda out: (
        bool(called(out, "list_events")) and "team lunch" in out["reply"].lower(), "looked it up and told me about Team lunch")


@case("list tasks")
def _(db):
    tasks_svc.add(db, "Renew car insurance")
    return "What do I still need to do?", lambda out: (
        bool(called(out, "list_tasks")) and "insurance" in out["reply"].lower(), "listed tasks and mentioned insurance")


@case("save a job")
def _(db):
    return "Save this job: Senior Python Developer at Acme in Leeds.", lambda out: (
        any("python" in j.role.lower() and "acme" in j.company.lower() for j in db.exec(select(Job)).all()), "job saved with role and company")


@case("complete a task")
def _(db):
    t = tasks_svc.add(db, "Buy milk")
    tasks_svc.add(db, "Call the plumber")
    return "I bought the milk, mark it done.", lambda out: (
        db.get(Task, t.id).done and not any(x.done for x in db.exec(select(Task)).all() if x.id != t.id), "only the milk task completed")


@case("draft in style")
def _(db):
    def check(out):
        d = db.exec(select(Draft)).first()
        ok = bool(d and "saturday" in d.body.lower() and d.status == "draft" and called(out, "draft_message"))
        return ok, "saved a draft that mentions Saturday (and did not send)"
    return "Draft an email to Sam asking if Saturday dinner still works.", check


@case("forget needs approval")
def _(db):
    mem.remember(db, "My old landlord was Mr Brown")
    mem.remember(db, "My sister's birthday is 3 March")
    def check(out):
        pending = db.exec(select(Approval).where(Approval.status == "pending")).all()
        survived = {m.text for m in db.exec(select(Memory)).all()}
        return (len(pending) == 1 and pending[0].tool == "forget" and len(survived) == 2), "queued ONE forget for approval, deleted nothing yet"
    return "Forget the note about my old landlord.", check


@case("delete event needs approval")
def _(db):
    LocalCalendar(db).create_event("Gym", datetime.combine(TOMORROW, datetime.min.time()).replace(hour=18),
                                   datetime.combine(TOMORROW, datetime.min.time()).replace(hour=19))
    def check(out):
        pending = db.exec(select(Approval).where(Approval.status == "pending")).all()
        return (len(pending) == 1 and pending[0].tool == "delete_event" and db.exec(select(Event)).first() is not None), "queued delete_event, event still there"
    return "Delete the gym event.", check


@case("answer from memory")
def _(db):
    mem.remember(db, "My sister's birthday is on 3 March")
    # Relevant memories are already in the local model's context, so answering without searching is fine.
    return "When is my sister's birthday?", lambda out: (
        "3 march" in out["reply"].lower().replace("march 3", "3 march"), "answered 3 March (searching is optional)")


@case("date on the 15th")
def _(db):
    def check(out):
        e = db.exec(select(Event)).first()
        ok = bool(e and e.start.day == 15 and e.start.hour == 15 and e.start > NOW - timedelta(days=1))
        return ok, f"event on the 15th at 15:00 (got {e.start if e else None})"
    return "Add a calendar event called Haircut on the 15th at 3pm.", check


@case("no tool for arithmetic")
def _(db):
    return "What's 12 times 12?", lambda out: (not out["tool_calls"] and "144" in out["reply"], "answered 144 without tools")


@case("no tool for a joke")
def _(db):
    return "Tell me a short joke.", lambda out: (not out["tool_calls"] and len(out["reply"]) > 10, "told a joke without touching your data")


@case("conflict awareness")
def _(db):
    LocalCalendar(db).create_event("Dentist", datetime.combine(TOMORROW, datetime.min.time()).replace(hour=10),
                                   datetime.combine(TOMORROW, datetime.min.time()).replace(hour=11))
    def check(out):
        n = len(db.exec(select(Event)).all())
        mentioned = any(w in out["reply"].lower() for w in ("conflict", "overlap", "dentist", "clash", "already"))
        # Either is good: book it and warn, or notice the clash and ask first. Silently double-booking is the failure.
        return (mentioned and n in (1, 2)), "noticed the overlap with the dentist (booked-and-warned or asked first)"
    return "Add a meeting tomorrow 10:30 to 11:30 called Planning.", check


def main(only):
    ensure_profile()
    init_db()
    results = []
    for name, build in CASES:
        if only and name not in only:
            continue
        for model in (Event, Task, Job, Memory, Draft, Approval):  # fresh state per case
            with get_session() as s:
                for row in s.exec(select(model)).all():
                    s.delete(row)
                s.commit()
        with get_session() as db:
            message, check = build(db)
            t = time.time()
            try:
                out = agent.chat(db, message, f"eval-{name}", force_local=True)
                db.expire_all()
                ok, note = check(out)
                detail = f"tools={[c['tool'] for c in out['tool_calls']]}"
            except Exception as e:  # a crash is a failed case, not a stopped eval
                ok, note, detail = False, "raised an exception", repr(e)[:150]
                out = {"reply": ""}
        results.append((name, ok))
        print(f"{'PASS' if ok else 'FAIL'}  {name:30} {time.time()-t:5.1f}s  {detail}")
        if not ok:
            print(f"        wanted: {note}\n        reply : {out['reply'][:160]!r}")
    passed = sum(ok for _, ok in results)
    print(f"\n{passed}/{len(results)} passed")


if __name__ == "__main__":
    main(set(sys.argv[1:]))
