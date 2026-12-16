"""Deleting a study space removes independent learning rows and live tasks."""

from uuid import uuid4
from types import SimpleNamespace
import threading

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import db_session
from app.models import Exam, ExamAttempt, Job, KnowledgePoint, Mastery, Material, Subject, TrainingItem, TrainingSession
from app.schemas import TrainingCreate
from app.services import training
from app.services.jobs import JobRunner
from app.services.llm.contracts import TrainingPlan
from app.services.retrieval import RetrievedChunk


def test_deleting_subject_removes_training_mastery_and_queued_plan(client):
    with db_session() as session:
        subject = Subject(name=f"删除学习记录-{uuid4().hex}")
        session.add(subject)
        session.flush()
        kp = KnowledgePoint(subject_id=subject.id, name="待删除的知识点")
        train = TrainingSession(subject_id=subject.id, status="active")
        session.add_all([kp, train])
        session.flush()
        mastery = Mastery(subject_id=subject.id, kp_id=kp.id, attempts=1, correct=1, score=100)
        item = TrainingItem(session_id=train.id, ordinal=1, kp_id=kp.id)
        job = Job(kind="training_plan", ref_id=train.id, status="queued")
        session.add_all([mastery, item, job])
        session.flush()
        subject_id, train_id, item_id, job_id = subject.id, train.id, item.id, job.id

    try:
        deleted = client.delete(f"/api/subjects/{subject_id}")
        assert deleted.status_code == 204, deleted.text
        assert client.get(f"/api/training/sessions/{train_id}").status_code == 404
        assert client.get("/api/training/sessions", params={"subject_id": subject_id}).json() == []
        with db_session() as session:
            assert session.get(TrainingItem, item_id) is None
            assert session.scalar(select(Mastery.id).where(Mastery.subject_id == subject_id)) is None
            job = session.get(Job, job_id)
            assert job is None or job.status not in {"queued", "running"}
    finally:
        # Also clean up the orphaned rows while this regression is still red.
        with db_session() as session:
            for model, key in ((Job, job_id), (TrainingSession, train_id), (Subject, subject_id)):
                row = session.get(model, key)
                if row is not None:
                    session.delete(row)
            for row in session.scalars(select(Mastery).where(Mastery.subject_id == subject_id)):
                session.delete(row)


def test_deleting_subject_while_model_is_planning_cannot_restore_training(client, monkeypatch):
    with db_session() as session:
        subject = Subject(name=f"生成中删除空间-{uuid4().hex}")
        session.add(subject)
        session.flush()
        kp = KnowledgePoint(subject_id=subject.id, name="栈的访问顺序")
        session.add(kp)
        session.flush()
        train = TrainingSession(subject_id=subject.id, target_kp_ids_json=[kp.id], status="generating")
        session.add(train)
        session.flush()
        job = Job(kind="training_plan", ref_id=train.id, status="queued")
        session.add(job)
        session.flush()
        subject_id, train_id, job_id = subject.id, train.id, job.id

    def generate_after_delete(**_):
        deleted = client.delete(f"/api/subjects/{subject_id}")
        assert deleted.status_code == 204, deleted.text
        return TrainingPlan.model_validate({"items": [{
            "stage": "variant", "type": "judge", "stem": "栈遵循后进先出原则。",
            "kp_name": "栈的访问顺序", "answer": {"value": True},
        }]})

    monkeypatch.setattr(training, "search_chunks", lambda *_, **__: [
        RetrievedChunk("source", "material", "讲义", 0, "栈", "栈遵循后进先出原则。"),
    ])
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=generate_after_delete))
    try:
        JobRunner(workers=0)._execute(job_id)
        assert client.get(f"/api/training/sessions/{train_id}").status_code == 404
        with db_session() as session:
            assert session.scalar(select(TrainingItem.id).where(TrainingItem.session_id == train_id)) is None
            assert session.scalar(select(Mastery.id).where(Mastery.subject_id == subject_id)) is None
            job = session.get(Job, job_id)
            assert job is None or job.status not in {"queued", "running"}
    finally:
        with db_session() as session:
            for model, key in ((Job, job_id), (TrainingSession, train_id), (Subject, subject_id)):
                row = session.get(model, key)
                if row is not None:
                    session.delete(row)


def test_training_create_returns_missing_when_its_subject_is_deleted_during_dispatch(client, monkeypatch):
    with db_session() as session:
        subject = Subject(name=f"训练请求中删除-{uuid4().hex}")
        session.add(subject)
        session.flush()
        kp = KnowledgePoint(subject_id=subject.id, name="栈的访问顺序")
        session.add(kp)
        session.flush()
        subject_id, kp_id = subject.id, kp.id

    def generate_after_delete(**_):
        assert client.delete(f"/api/subjects/{subject_id}").status_code == 204
        return TrainingPlan.model_validate({"items": [{
            "stage": "variant", "type": "judge", "stem": "栈遵循后进先出原则。",
            "kp_name": "栈的访问顺序", "answer": {"value": True},
        }]})

    monkeypatch.setattr(training, "search_chunks", lambda *_, **__: [
        RetrievedChunk("source", "material", "讲义", 0, "栈", "栈遵循后进先出原则。"),
    ])
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=generate_after_delete))
    response = client.post("/api/training/sessions", json={"subject_id": subject_id, "kp_ids": [kp_id]})
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "训练会话不存在"
    assert client.get("/api/training/sessions", params={"subject_id": subject_id}).json() == []


@pytest.mark.parametrize("kind", ["ingest", "create_exam", "grade_attempt", "training_plan"])
def test_deleting_subject_removes_only_its_related_jobs(client, kind):
    with db_session() as session:
        subject = Subject(name=f"删除任务-{uuid4().hex}")
        session.add(subject)
        session.flush()
        if kind == "ingest":
            resource = Material(subject_id=subject.id, title="资料")
        elif kind == "training_plan":
            resource = TrainingSession(subject_id=subject.id)
        else:
            exam = Exam(subject_id=subject.id, title="试卷")
            session.add(exam)
            session.flush()
            resource = exam if kind == "create_exam" else ExamAttempt(exam_id=exam.id)
        session.add(resource)
        session.flush()
        target = Job(kind=kind, ref_id=resource.id, status="queued")
        unrelated = Job(kind=kind, ref_id=f"unrelated-{uuid4().hex}", status="succeeded")
        session.add_all([target, unrelated])
        session.flush()
        subject_id, target_id, unrelated_id = subject.id, target.id, unrelated.id
    try:
        response = client.delete(f"/api/subjects/{subject_id}")
        assert response.status_code == 204, response.text
        with db_session() as session:
            assert session.get(Job, target_id) is None
            assert session.get(Job, unrelated_id) is not None
    finally:
        with db_session() as session:
            for key in (target_id, unrelated_id):
                row = session.get(Job, key)
                if row is not None:
                    session.delete(row)


def test_training_creation_racing_with_subject_delete_leaves_no_orphan(client, monkeypatch):
    with db_session() as session:
        subject = Subject(name=f"并发创建删除-{uuid4().hex}")
        session.add(subject)
        session.flush()
        session.add(KnowledgePoint(subject_id=subject.id, name="创建训练的知识点"))
        subject_id = subject.id

    read_targets = threading.Event()
    delete_finished = threading.Event()
    original_scalars = Session.scalars
    errors, created, deleted = [], [], []

    def delayed_targets(session, statement, *args, **kwargs):
        result = original_scalars(session, statement, *args, **kwargs)
        if threading.current_thread() is creator and any(
            column.get("entity") is KnowledgePoint for column in getattr(statement, "column_descriptions", [])
        ):
            rows = list(result)
            read_targets.set()
            # With the subject lock, deletion waits until creation commits.
            # Without it, deletion finishes here and creation leaves an orphan.
            delete_finished.wait(timeout=1)
            return rows
        return result

    def create():
        try:
            created.append(training.create_training(TrainingCreate(subject_id=subject_id)))
        except BaseException as exc:
            errors.append(exc)

    def remove():
        try:
            deleted.append(client.delete(f"/api/subjects/{subject_id}"))
        except BaseException as exc:
            errors.append(exc)
        finally:
            delete_finished.set()

    monkeypatch.setattr(Session, "scalars", delayed_targets)
    creator = threading.Thread(target=create)
    deleter = threading.Thread(target=remove)
    try:
        creator.start()
        assert read_targets.wait(timeout=5)
        deleter.start()
        creator.join(timeout=6)
        deleter.join(timeout=6)
        assert not creator.is_alive() and not deleter.is_alive()
        assert not errors, errors
        assert len(created) == 1
        assert deleted[0].status_code == 204, deleted[0].text
        assert client.get(f"/api/training/sessions/{created[0]}").status_code == 404
        with db_session() as session:
            assert session.scalar(select(Job.id).where(Job.ref_id == created[0])) is None
    finally:
        delete_finished.set()
        creator.join(timeout=6)
        if deleter.ident is not None:
            deleter.join(timeout=6)
        with db_session() as session:
            for row in session.scalars(select(TrainingSession).where(TrainingSession.subject_id == subject_id)):
                for job in session.scalars(select(Job).where(Job.ref_id == row.id)):
                    session.delete(job)
                session.delete(row)
            subject = session.get(Subject, subject_id)
            if subject is not None:
                session.delete(subject)
