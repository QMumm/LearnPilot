from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.db import db_session
from app.models import AiCall, Job, Material, MaterialChunk, StudyChapter, StudyPlan
from app.services import analytics, study_plan


@pytest.fixture
def calendar(client, monkeypatch):
    instants = [datetime(2026, 12, 15, 15, 59)]
    for module in (analytics, study_plan):
        monkeypatch.setattr(module, "utcnow", lambda: instants[0])
    sid = client.post("/api/subjects", json={"name": uuid4().hex}).json()["id"]
    with db_session() as session:
        file = Material(subject_id=sid, title="复习笔记", status="ready")
        session.add(file)
        session.flush()
        for i, name in enumerate(["集合", "集合", "代数", "函数", "", "数列"]):
            session.add(MaterialChunk(material_id=file.id, ordinal=i, heading=name, text="私有正文"))
    path = f"/api/subjects/{sid}/study-plan"
    choices = client.get(path + "/chapters")
    assert "私有正文" not in choices.text
    assert [c["heading"] for c in choices.json()] == ["集合", "代数", "函数", "", "数列"]
    ids = [c["chunk_id"] for c in choices.json()]
    goal = dict(expected_revision=0, daily_minutes=25, exam_date="2026-12-17", time_zone="Asia/Shanghai", chapter_ids=ids)
    def view():
        return client.get(f"/api/stats/overview?subject_id={sid}").json()["study_plan"]
    def change(index, action, plan):
        return client.patch(path + "/chapters/" + ids[index], json={
            "expected_revision": plan["revision"], "today": plan["today"], "action": action})
    yield path, goal, view, change, instants
    assert client.delete(f"/api/subjects/{sid}").status_code == 204
    with db_session() as session:
        assert session.get(StudyPlan, sid) is None
        assert session.scalar(select(StudyChapter).where(StudyChapter.subject_id == sid)) is None


def test_daily_budget_rollover_replay_and_exam_deadline(client, calendar):
    path, goal, view, change, clock = calendar
    def counts():
        with db_session() as session:
            return [session.scalar(select(func.count()).select_from(t)) for t in (Job, AiCall)]
    initial = counts()
    assert view() is None
    plan = client.put(path, json=goal).json()
    assert plan == view()
    assert plan["refresh_at"] == "2026-12-15T16:00:00Z"
    assert [c["minutes"] for c in plan["chapters"]] == [20, 5, 20, 5, 0]
    assert plan["chapters"][-1]["status"] == "overflow"
    assert client.put(path, json=goal).status_code == 409
    deferred = change(0, "defer", plan).json()
    assert deferred["chapters"][0]["day"] == "2026-12-16"
    assert deferred["chapters"][1]["day"] == plan["today"]
    assert change(0, "complete", deferred).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: change(1, "complete", deferred).status_code, range(2))) == [200, 409]
    done = view()
    assert done["spent_today"] == 20 and done["chapters"][2]["minutes"] == 5
    skipped = change(2, "skip", done).json()
    assert skipped["chapters"][2]["status"] == "skipped"
    clock[0] = datetime(2026, 12, 15, 16)
    assert change(3, "complete", skipped).status_code == 409
    tomorrow = view()
    assert tomorrow["days_left"] == 1 and tomorrow["spent_today"] == 0
    assert [c["status"] for c in tomorrow["chapters"]] == ["scheduled", "done", "skipped", "scheduled", "overflow"]
    assert change(0, "defer", tomorrow).status_code == 422
    assert change(2, "restore", tomorrow).json()["chapters"][2]["minutes"] == 5
    clock[0] = datetime(2026, 12, 16, 16)
    assert not any(c["status"] == "scheduled" for c in view()["chapters"])
    assert counts() == initial


def test_edit_preserves_completed_work_and_reclaims_invalid_deferral(client, calendar):
    path, goal, view, change, _ = calendar
    plan = client.put(path, json=goal).json()
    done = change(0, "complete", plan).json()
    postponed = change(1, "defer", done).json()
    ids = goal["chapter_ids"]
    edited = {**goal, "expected_revision": postponed["revision"], "exam_date": "2026-12-16", "chapter_ids": ids[1:]}
    short = client.put(path, json=edited).json()
    assert short["chapters"][0]["day"] == short["today"] and short["chapters"][0]["minutes"] == 5
    response = client.put(path, json={**goal, "expected_revision": short["revision"], "paused": True,
                                     "chapter_ids": ids[::-1], "exam_date": "2026-12-25"}).json()
    assert response["chapters"][-1]["status"] == "done"
    assert response["chapters"][0]["status"] == "paused"
    assert change(0, "restore", response).status_code == 409
    assert view() == response


def test_time_zone_changes_and_short_dst_day(client, calendar):
    path, goal, view, change, clock = calendar
    clock[0] = datetime(2026, 3, 8, 5)
    plan = client.put(path, json={**goal, "time_zone": "America/New_York"}).json()
    assert plan["refresh_at"] == "2026-03-09T04:00:00Z"
    done = change(0, "complete", plan).json()
    moved = client.put(path, json={**goal, "time_zone": "America/Los_Angeles", "expected_revision": done["revision"]}).json()
    assert moved["today"] == moved["chapters"][0]["day"] == "2026-03-07"
    assert moved["spent_today"] == 20
    clock[0] = datetime(2026, 3, 8, 8)
    assert view()["spent_today"] == 0 and view()["chapters"][0]["status"] == "done"


@pytest.mark.parametrize("bad", [dict(daily_minutes=4), dict(daily_minutes=True), dict(daily_minutes=481),
                                 dict(time_zone="Fake/City"), dict(exam_date="2026-12-15"),
                                 dict(chapter_ids=["a", "a"]), dict(chapter_ids=["a"] * 41)])
def test_invalid_goal_does_not_create_plan(client, calendar, bad):
    path, goal, view, *_ = calendar
    assert client.put(path, json={**goal, **bad}).status_code == 422
    assert view() is None


def test_chapter_query_and_invalidation(client, calendar):
    path, goal, view, change, _ = calendar
    assert len(client.get(path + "/chapters", params={"q": "代数"}).json()) == 1
    assert not client.get(path + "/chapters", params={"q": "%"}).json()
    assert len(client.get(path + "/chapters?offset=4").json()) == 1
    plan = client.put(path, json=goal).json()
    assert client.delete("/api/materials/" + plan["chapters"][0]["material_id"]).status_code == 204
    assert view()["chapters"] == []
    assert change(0, "complete", plan).status_code == 404
    assert client.put(path, json={**goal, "expected_revision": 1}).status_code == 409
