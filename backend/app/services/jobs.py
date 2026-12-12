"""Job tracker with a simple, explainable fit score against your profile.

Score (0-100): 60 for a role-title match with `work.target_roles`, 25 for a
location match with `work.target_locations` (or "remote"), 15 if a minimum
salary is set and the notes mention a figure at or above it. It is a rough
sort order, not a verdict.
"""
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlmodel import Session, select

from ..core.profile import load_profile, looks_private
from ..models import Job

STATUSES = ("saved", "applied", "interview", "offer", "rejected", "withdrawn")


def _words(s: str) -> set:
    return set(re.findall(r"[a-z0-9+#]+", s.lower()))


def fit_score(role: str, location: str, notes: str, profile: Dict[str, Any]) -> int:
    work = (profile or {}).get("work") or {}
    score = 0
    role_words = _words(role)
    for target in work.get("target_roles") or []:
        tw = _words(str(target))
        if tw and tw <= role_words:
            score += 60
            break
        if tw and len(tw & role_words) >= max(1, len(tw) // 2 + len(tw) % 2):
            score = max(score, 35)
    loc = location.lower()
    if "remote" in loc or any(str(t).lower() in loc for t in work.get("target_locations") or [] if str(t).strip()):
        score += 25
    floor = work.get("min_salary")
    if floor:
        figures = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]{3,}", notes)]
        if figures and max(figures) >= int(floor):
            score += 15
    return min(100, score)


def add(db: Session, company: str, role: str, location: str = "", url: str = "", notes: str = "") -> Job:
    if not company.strip() or not role.strip():
        raise ValueError("company and role are required")
    j = Job(company=company.strip(), role=role.strip(), location=location, url=url, notes=notes,
            fit_score=fit_score(role, location, notes, load_profile()), private=looks_private(company, role, notes))
    db.add(j)
    db.commit()
    db.refresh(j)
    return j


def list_jobs(db: Session, status: Optional[str] = None) -> List[Job]:
    stmt = select(Job).order_by(Job.fit_score.desc(), Job.id.desc())
    if status:
        stmt = stmt.where(Job.status == status)
    return list(db.exec(stmt).all())


def update(db: Session, job_id: int, status: Optional[str] = None, notes: Optional[str] = None) -> Optional[Job]:
    j = db.get(Job, job_id)
    if not j:
        return None
    if status is not None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        j.status = status
    if notes is not None:
        j.notes = notes
        j.fit_score = fit_score(j.role, j.location, notes, load_profile())
    j.updated_at = datetime.now()
    db.add(j)
    db.commit()
    db.refresh(j)
    return j
