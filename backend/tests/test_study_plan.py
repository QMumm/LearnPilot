from uuid import uuid4

import pytest

from app.db import db_session
from app.models import Exam, ExamAttempt, KnowledgePoint, Mastery, Material, TrainingSession


@pytest.fixture
def spaces(client):
    ids = [client.post("/api/subjects", json={"name": uuid4().hex}).json()["id"] for _ in range(2)]
    try:
        yield ids
    finally:
        for key in ids:
            assert client.delete(f"/api/subjects/{key}").status_code == 204


@pytest.mark.parametrize("scores", [[70, 99], [39, 95], [18, 35, 50, 51, 64, 65, 68, 70, 99]])
def test_dashboard_metrics_exclude_unmeasured_and_match_diagnostics(client, spaces, scores):
    sid, other = spaces
    with db_session() as session:
        for i, score in enumerate([*scores, None]):
            point = KnowledgePoint(subject_id=sid, name=str(i), importance=(i % 5) / 5)
            session.add(point)
            session.flush()
            session.add(Mastery(subject_id=sid, kp_id=point.id, attempts=int(score is not None), score=score or 0))
        session.add(Mastery(subject_id=other, kp_id=point.id, attempts=1, score=9))
    overview = client.get(f"/api/stats/overview?subject_id={sid}").json()
    diagnostics = client.get(f"/api/diagnostics?subject_id={sid}").json()
    assert overview["overall_mastery"] == diagnostics["overall_mastery"]
    assert overview["measured_kp_count"] == diagnostics["measured_kp_count"] == len(scores)
    assert overview["kp_count"] == len(scores) + 1
    assert overview["weak_kp_count"] == sum(score < 70 for score in scores)
    assert len(overview["weakest"]) == min(5, overview["weak_kp_count"])
    assert overview["weakest"] == diagnostics["weakest"]
    assert client.get(f"/api/stats/overview?subject_id={other}").json()["weakest"] == []


def test_resume_ids_are_scoped_and_independent_of_recent_exam_limit(client, spaces):
    sid, other = spaces
    with db_session() as session:
        first = Exam(subject_id=sid, title="已开始", status="ready")
        fresh = Exam(subject_id=sid, title="可自测", status="ready")
        train = TrainingSession(subject_id=sid, status="active")
        session.add_all([first, fresh, train, Material(subject_id=sid, title="解析中", status="parsing")])
        session.flush()
        attempt = ExamAttempt(exam_id=first.id)
        session.add(attempt)
        for i in range(6):
            session.add(Exam(subject_id=sid, title=str(i), status="failed"))
    overview = client.get(f"/api/stats/overview?subject_id={sid}").json()
    assert len(overview["recent_exams"]) == 5
    assert overview["processing_material_count"] == 1
    assert overview["resume_attempt_id"] == attempt.id
    assert overview["resume_training_id"] == train.id
    assert overview["unstarted_exam_id"] == fresh.id
    for query in ("", f"?subject_id={other}"):
        data = client.get("/api/stats/overview" + query).json()
        assert data["resume_training_id"] is data["resume_attempt_id"] is data["unstarted_exam_id"] is None
