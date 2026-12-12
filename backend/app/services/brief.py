"""Morning brief: gathers your day from local data, renders it as text.

The plain rendering is deterministic and always available. If enabled, the
LOCAL model rewrites it into a short friendly briefing; any failure falls back
to the plain text. Nothing here ever calls Claude.
"""
import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Optional

from sqlmodel import Session, select

from ..core import llm
from ..models import Draft
from ..settings import settings
from . import jobs as jobs_svc
from . import tasks as tasks_svc
from . import tools, usage
from .calendar import get_calendar


def gather(db: Session, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = get_calendar(db).list_events(start, start + timedelta(days=2))
    top_jobs = [j for j in jobs_svc.list_jobs(db, "saved") if j.fit_score >= 30][:3]
    late = tasks_svc.overdue(db, now)
    return {
        "now": now,
        "today": [e for e in events if e.start.date() == now.date()],
        "tomorrow": [e for e in events if e.start.date() == (now + timedelta(days=1)).date()],
        "overdue": late,
        "due_soon": [t for t in tasks_svc.due_within(db, 24, now) if t not in late],
        "open_tasks": len(tasks_svc.list_open(db)),
        "approvals": len(tools.list_approvals(db)),
        "drafts": len(db.exec(select(Draft).where(Draft.status == "draft")).all()),
        "jobs": top_jobs,
        "spend": usage.summary(db),
    }


def render_plain(d: Dict[str, Any]) -> str:
    now: datetime = d["now"]
    greeting = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 18 else "Good evening"
    lines = [f"{greeting}. It is {now:%A %d %B}."]

    def section(title: str, items):
        if items:
            lines.append("")
            lines.append(title)
            lines.extend(f"- {i}" for i in items)

    section("TODAY", [f"{e.start:%H:%M} {e.title}" for e in d["today"]] or ["Nothing scheduled."])
    section("TOMORROW", [f"{e.start:%H:%M} {e.title}" for e in d["tomorrow"]])
    section("TASKS", [f"OVERDUE: {t.title}" for t in d["overdue"]]
            + [f"{t.title} (due {t.due:%a %H:%M})" for t in d["due_soon"]]
            or ([f"{d['open_tasks']} open, none due soon."] if d["open_tasks"] else []))
    waiting = []
    if d["approvals"]:
        waiting.append(f"{d['approvals']} approval(s) waiting for you")
    if d["drafts"]:
        waiting.append(f"{d['drafts']} draft(s) not sent")
    section("WAITING ON YOU", waiting)
    section("JOBS WORTH A LOOK", [f"{j.role} at {j.company} ({j.fit_score}% fit)" for j in d["jobs"]])
    s = d["spend"]
    lines += ["", f"Claude spend today: ${s['today']:.2f} of ${s['daily_cap']:.2f}."]
    return "\n".join(lines)


POLISH_PROMPT = (
    "Rewrite this daily briefing as a short, friendly briefing a personal assistant would speak, "
    "under 130 words. Keep every time, name and number exactly as given. Do not add facts. Plain text, no markdown."
)


_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿️]")


def _clean(text: str) -> str:
    """Small models ignore 'no markdown'. Strip emphasis marks and emoji; keep the words."""
    text = re.sub(r"[*_`#]+", "", text)
    text = _EMOJI.sub("", text)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def render(d: Dict[str, Any], chat_local: Optional[Callable] = None) -> str:
    plain = render_plain(d)
    if not settings.brief_use_model:
        return plain
    chat_local = chat_local or llm.chat_local
    try:
        msg = chat_local({"model": settings.local_model, "stream": False,
                          "messages": [{"role": "system", "content": POLISH_PROMPT}, {"role": "user", "content": plain}]})
        polished = _clean(msg.get("content") or "")
    except RuntimeError:
        return plain
    # A small model can drop or change details. Trust it only if every time and number survived.
    must_keep = set(re.findall(r"\d{1,2}:\d{2}|\d+%|\$\d+\.\d{2}", plain))
    if len(polished) > 40 and all(token in polished for token in must_keep):
        return polished
    return plain
