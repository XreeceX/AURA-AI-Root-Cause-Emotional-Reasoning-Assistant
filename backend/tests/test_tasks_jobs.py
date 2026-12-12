from datetime import datetime, timedelta

import pytest

from app.services import jobs, tasks, tools

PROFILE = {"work": {"target_roles": ["python developer"], "target_locations": ["Leeds"], "min_salary": 50000}}


def test_tasks_ordering_and_complete(db):
    tasks.add(db, "later", datetime.now() + timedelta(days=2))
    soon = tasks.add(db, "soon", datetime.now() + timedelta(hours=1))
    tasks.add(db, "no due date")
    assert [t.title for t in tasks.list_open(db)] == ["soon", "later", "no due date"]
    tasks.complete(db, soon.id)
    assert soon.id not in [t.id for t in tasks.list_open(db)]
    assert tasks.complete(db, 9999) is None


def test_overdue_and_due_within(db):
    tasks.add(db, "late", datetime.now() - timedelta(hours=2))
    tasks.add(db, "today", datetime.now() + timedelta(hours=3))
    tasks.add(db, "far", datetime.now() + timedelta(days=5))
    assert [t.title for t in tasks.overdue(db)] == ["late"]
    assert {t.title for t in tasks.due_within(db, 24)} == {"late", "today"}


def test_empty_task_rejected(db):
    with pytest.raises(ValueError):
        tasks.add(db, "   ")


def test_fit_score_explained():
    assert jobs.fit_score("Senior Python Developer", "Leeds, UK", "salary 60,000", PROFILE) == 100
    assert jobs.fit_score("Python Developer", "Remote", "", PROFILE) == 85
    assert jobs.fit_score("Barista", "Paris", "", PROFILE) == 0
    partial = jobs.fit_score("Developer", "London", "", PROFILE)
    assert 0 < partial < 60  # partial title match only


def test_job_lifecycle(db):
    j = jobs.add(db, "Acme", "Python Developer", "Remote")
    assert j.status == "saved"
    assert jobs.update(db, j.id, status="applied").status == "applied"
    with pytest.raises(ValueError):
        jobs.update(db, j.id, status="ghosted")
    assert jobs.update(db, 999) is None
    assert [x.id for x in jobs.list_jobs(db, "applied")] == [j.id]


def test_tools_for_tasks_and_jobs(db):
    out = tools.execute(db, "add_task", {"title": "Call the plumber", "due": "2026-12-20T09:00:00"})
    assert out["created"]["title"] == "Call the plumber"
    assert tools.execute(db, "list_tasks", {})["tasks"][0]["due"].startswith("2026-12-20")
    assert tools.execute(db, "complete_task", {"task_id": out["created"]["id"]})["completed"]["done"] is True
    assert "error" in tools.execute(db, "complete_task", {"task_id": 999})
    saved = tools.execute(db, "add_job", {"company": "Acme", "role": "Engineer"})["saved"]
    assert tools.execute(db, "update_job", {"job_id": saved["id"], "status": "interview"})["updated"]["status"] == "interview"
    assert "error" in tools.execute(db, "update_job", {"job_id": saved["id"], "status": "bogus"})
    assert tools.execute(db, "list_jobs", {"status": "interview"})["jobs"]


def test_bad_due_date_is_an_error_not_a_crash(db):
    assert "error" in tools.execute(db, "add_task", {"title": "x", "due": "next tuesday-ish"})


def test_api_tasks_and_jobs(client):
    t = client.post("/api/tasks", json={"title": "Buy milk", "due": "2026-12-14T10:00:00"}).json()
    assert client.get("/api/tasks").json()[0]["id"] == t["id"]
    assert client.post(f"/api/tasks/{t['id']}/complete").json()["done"] is True
    assert client.post("/api/tasks/999/complete").status_code == 404
    j = client.post("/api/jobs", json={"company": "Acme", "role": "Dev"}).json()
    assert client.put(f"/api/jobs/{j['id']}", json={"status": "applied"}).json()["status"] == "applied"
    assert client.put(f"/api/jobs/{j['id']}", json={"status": "nope"}).status_code == 422
    assert client.put("/api/jobs/999", json={"status": "applied"}).status_code == 404
