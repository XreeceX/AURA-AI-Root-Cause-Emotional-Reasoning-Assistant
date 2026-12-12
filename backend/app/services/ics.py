"""Calendar import/export in the iCalendar (.ics) format.

Google Calendar, Outlook and Apple Calendar all export .ics, so this brings your
existing calendar in (and back out) with no account or key.

Import notes and limits (deliberate, documented):
  * UTC times (trailing Z) are converted to this machine's local time. Times with a
    TZID are treated as local wall-clock time; other time zones are not converted.
  * Simple recurrences (DAILY / WEEKLY with BYDAY / MONTHLY / YEARLY, INTERVAL,
    COUNT, UNTIL) are expanded from yesterday up to HORIZON_DAYS ahead.
    EXDATE and complex rules are ignored; such events are counted in `unsupported`.
  * Duplicates (same title, start and end) are skipped, so importing twice is safe.
  * Event text is untrusted input; it is stored as data like any other note.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterator, List, Optional, Tuple

from sqlmodel import Session, select

from ..core.profile import looks_private
from ..models import Event

HORIZON_DAYS = 120
MAX_OCCURRENCES = 200
MAX_ITERATIONS = 100_000
MAX_BYTES = 2_000_000
DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


@dataclass
class Parsed:
    title: str
    start: datetime
    end: datetime
    notes: str = ""
    rrule: str = ""


# ---------------- parsing ----------------

def _unfold(raw: str) -> List[str]:
    lines: List[str] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    return lines


def _unescape(v: str) -> str:
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _prop(line: str) -> Tuple[str, Dict[str, str], str]:
    head, _, value = line.partition(":")
    name, *params = head.split(";")
    return name.upper(), {k.upper(): v for k, _, v in (p.partition("=") for p in params)}, value


def _dt(value: str, params: Dict[str, str]) -> Tuple[datetime, bool]:
    """Returns (local naive datetime, is_all_day)."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d"), True
    if value.endswith("Z"):
        aware = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return aware.astimezone().replace(tzinfo=None), False
    return datetime.strptime(value[:15], "%Y%m%dT%H%M%S"), False


def _duration(value: str) -> timedelta:
    m = re.fullmatch(r"P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip())
    if not m:
        return timedelta(hours=1)
    w, d, h, mi, s = (int(x or 0) for x in m.groups())
    return timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)


def parse(raw: str) -> Tuple[List[Parsed], int]:
    """Returns (events, count of events that could not be read)."""
    events: List[Parsed] = []
    bad = 0
    cur: Optional[Dict] = None
    for line in _unfold(raw):
        if line.upper() == "BEGIN:VEVENT":
            cur = {}
        elif line.upper() == "END:VEVENT" and cur is not None:
            try:
                start, all_day = _dt(cur["DTSTART"][1], cur["DTSTART"][0])
                if "DTEND" in cur:
                    end, _ = _dt(cur["DTEND"][1], cur["DTEND"][0])
                elif "DURATION" in cur:
                    end = start + _duration(cur["DURATION"][1])
                else:
                    end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
                if end <= start:
                    end = start + timedelta(hours=1)
                events.append(Parsed(_unescape(cur.get("SUMMARY", ("", "(no title)"))[1]).strip() or "(no title)",
                                     start, end, _unescape(cur.get("DESCRIPTION", ("", ""))[1]).strip()[:2000],
                                     cur.get("RRULE", ("", ""))[1]))
            except (KeyError, ValueError):
                bad += 1
            cur = None
        elif cur is not None:
            name, params, value = _prop(line)
            cur.setdefault(name, (params, value))
    return events, bad


# ---------------- recurrence ----------------

def _rule(rrule: str) -> Dict[str, str]:
    return dict(p.split("=", 1) for p in rrule.split(";") if "=" in p)


def _add_months(d: datetime, months: int) -> Optional[datetime]:
    y, m = divmod(d.month - 1 + months, 12)
    try:
        return d.replace(year=d.year + y, month=m + 1)
    except ValueError:  # e.g. the 31st in a 30-day month
        return None


def _occurrences(start: datetime, rule: Dict[str, str]) -> Iterator[datetime]:
    freq = rule.get("FREQ", "")
    interval = max(1, int(rule.get("INTERVAL", "1")))
    if freq == "DAILY":
        k = 0
        while True:
            yield start + timedelta(days=k * interval)
            k += 1
    elif freq == "WEEKLY":
        days = [DAYS.index(d[-2:]) for d in rule.get("BYDAY", "").split(",") if d[-2:] in DAYS] or [start.weekday()]
        monday = (start - timedelta(days=start.weekday()))
        k = 0
        while True:
            for wd in sorted(days):
                occ = monday + timedelta(weeks=k * interval, days=wd)
                if occ >= start:
                    yield occ
            k += 1
    elif freq == "MONTHLY":
        k = 0
        while True:
            occ = _add_months(start, k * interval)
            if occ:
                yield occ
            k += 1
    elif freq == "YEARLY":
        k = 0
        while True:
            try:
                yield start.replace(year=start.year + k * interval)
            except ValueError:
                pass
            k += 1


def expand(ev: Parsed, now: datetime) -> Tuple[List[Parsed], bool]:
    """Occurrences of one event. Returns (events, was_unsupported)."""
    if not ev.rrule:
        return [ev], False
    rule = _rule(ev.rrule)
    if rule.get("FREQ") not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or "BYSETPOS" in rule or "BYMONTHDAY" in rule:
        return [ev], True  # keep the first occurrence only
    try:
        return _expand_rule(ev, rule, now), False
    except (ValueError, OverflowError):  # hostile or nonsensical rule (INTERVAL=1e12, COUNT=abc, year 1 ...)
        return [ev], True


def _expand_rule(ev: Parsed, rule: Dict[str, str], now: datetime) -> List[Parsed]:
    until = None
    if "UNTIL" in rule:
        try:
            until, _ = _dt(rule["UNTIL"], {})
        except ValueError:
            pass
    limit = int(rule["COUNT"]) if "COUNT" in rule else None
    horizon, floor = now + timedelta(days=HORIZON_DAYS), now - timedelta(days=1)
    length = ev.end - ev.start
    out: List[Parsed] = []
    for n, occ in enumerate(_occurrences(ev.start, rule), start=1):
        # MAX_ITERATIONS bounds the work for rules that start centuries ago and never reach "now"
        if (limit and n > limit) or (until and occ > until + timedelta(days=1)) or occ > horizon \
                or len(out) >= MAX_OCCURRENCES or n > MAX_ITERATIONS:
            break
        if occ >= floor:
            out.append(Parsed(ev.title, occ, occ + length, ev.notes))
    return out


# ---------------- import / export ----------------

def import_text(db: Session, raw: str, now: Optional[datetime] = None) -> Dict[str, int]:
    if len(raw.encode("utf-8", "ignore")) > MAX_BYTES:
        raise ValueError("calendar file is too large (limit 2 MB)")
    now = now or datetime.now()
    events, unreadable = parse(raw)
    added = dupes = unsupported = 0
    for ev in events:
        occurrences, unsup = expand(ev, now)
        unsupported += unsup
        for o in occurrences:
            exists = db.exec(select(Event).where(Event.title == o.title, Event.start == o.start, Event.end == o.end)).first()
            if exists:
                dupes += 1
                continue
            db.add(Event(title=o.title, start=o.start, end=o.end, notes=o.notes, private=looks_private(o.title, o.notes)))
            added += 1
    db.commit()
    return {"added": added, "duplicates": dupes, "unsupported": unsupported, "unreadable": unreadable}


def export_text(db: Session) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AURA//Local Calendar//EN", "CALSCALE:GREGORIAN"]
    for e in db.exec(select(Event).order_by(Event.start)).all():
        lines += ["BEGIN:VEVENT", f"UID:aura-{e.id}@local", f"DTSTAMP:{stamp}",
                  f"DTSTART:{e.start:%Y%m%dT%H%M%S}", f"DTEND:{e.end:%Y%m%dT%H%M%S}", f"SUMMARY:{_escape(e.title)}"]
        if e.notes:
            lines.append(f"DESCRIPTION:{_escape(e.notes)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def _fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets are folded."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > 75:
            out.append(cur)
            cur = " " + ch
        else:
            cur += ch
    out.append(cur)
    return "\r\n".join(out)
