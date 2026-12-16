from __future__ import annotations

import threading
from datetime import timedelta

from sqlalchemy import delete, select

from app.constants import (
    JOB_QUEUED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
)
from app.db import db_session
from app.models import Exam, ExamAttempt, Job, Material, TrainingSession, utcnow
from app.services import jobs as job_service
from app.services.jobs import LEASE_EXPIRED_ERROR, JobRunner


def test_recovery_marks_interrupted_resources_failed(client, subject_id) -> None:
    with db_session() as session:
        material = Material(subject_id=subject_id, title="资料", status="parsing")
        exam = Exam(subject_id=subject_id, title="试卷", status="generating")
        training = TrainingSession(subject_id=subject_id, status="generating")
        session.add_all([material, exam, training])
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="grading", grading_status="grading")
        session.add(attempt)
        session.flush()
        rows = [
            Job(kind="ingest", ref_id=material.id, status=JOB_RUNNING, lease_until=utcnow() - timedelta(seconds=1)),
            Job(kind="create_exam", ref_id=exam.id, status=JOB_RUNNING, lease_until=utcnow() - timedelta(seconds=1)),
            Job(kind="grade_attempt", ref_id=attempt.id, status=JOB_RUNNING, lease_until=utcnow() - timedelta(seconds=1)),
            Job(kind="training_plan", ref_id=training.id, status=JOB_RUNNING, lease_until=utcnow() - timedelta(seconds=1)),
        ]
        session.add_all(rows)
        session.flush()
        job_ids = [row.id for row in rows]
        resource_ids = (material.id, exam.id, attempt.id, training.id)

    JobRunner(workers=2)._recover()

    with db_session() as session:
        recovered = [session.get(Job, job_id) for job_id in job_ids]
        assert all(row is not None and row.status == JOB_QUEUED for row in recovered)
        assert all(row is not None and row.error == LEASE_EXPIRED_ERROR for row in recovered)

        material = session.get(Material, resource_ids[0])
        exam = session.get(Exam, resource_ids[1])
        attempt = session.get(ExamAttempt, resource_ids[2])
        training = session.get(TrainingSession, resource_ids[3])
        assert material is not None and material.status == "parsing"
        assert exam is not None and exam.status == "generating"
        assert attempt is not None and attempt.status == "grading"
        assert training is not None and training.status == "generating"
        session.execute(delete(Job).where(Job.id.in_(job_ids)))
        session.delete(attempt)
        session.flush()
        session.delete(material)
        session.delete(exam)
        session.delete(training)


def test_zero_worker_recovery_executes_queued_jobs(client, monkeypatch) -> None:
    with db_session() as session:
        job = Job(kind="test", ref_id="queued", status=JOB_QUEUED)
        session.add(job)
        session.flush()
        job_id = job.id

    called: list[str] = []
    monkeypatch.setattr(
        job_service,
        "_handler_for",
        lambda _kind: lambda ref_id, _payload, _progress: called.append(ref_id),
    )
    JobRunner(workers=0)._recover()

    with db_session() as session:
        recovered = session.get(Job, job_id)
        assert recovered is not None and recovered.status == JOB_SUCCEEDED
        session.delete(recovered)
    # Other test-created durable jobs may also be waiting in this session DB.
    assert called.count("queued") == 1


def test_duplicate_job_claim_runs_handler_only_once(client, monkeypatch) -> None:
    with db_session() as session:
        job = Job(kind="test", ref_id="claim", status=JOB_QUEUED)
        session.add(job)
        session.flush()
        job_id = job.id

    entered = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def handler(ref_id, _payload, _progress) -> None:  # noqa: ANN001
        calls.append(ref_id)
        entered.set()
        assert release.wait(timeout=5)

    monkeypatch.setattr(job_service, "_handler_for", lambda _kind: handler)
    runner = JobRunner(workers=1)
    worker = threading.Thread(target=runner._execute, args=(job_id,))
    worker.start()
    assert entered.wait(timeout=5)

    # Simulate a duplicated queue entry while the first worker owns the job.
    runner._execute(job_id)
    release.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert calls == ["claim"]
    with db_session() as session:
        completed = session.scalar(select(Job).where(Job.id == job_id))
        assert completed is not None and completed.status == JOB_SUCCEEDED
        session.delete(completed)
