from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import Exam, ExamAttempt, Job, Material, TrainingItem, TrainingSession
from app.services import grading, ingest, training
from app.services.jobs import JobRunner


def test_latest_job_route_is_not_shadowed(client):
    response = client.get('/api/jobs/latest', params={'kind': 'missing', 'ref_id': 'missing'})
    assert response.status_code == 200
    assert response.json() is None


@pytest.mark.parametrize('kind', ['material', 'training', 'grading'])
def test_completed_resource_is_not_replayed(client, subject_id, monkeypatch, kind):
    def unexpected(*args, **kwargs):
        pytest.fail('A completed resource must not be generated or graded again')

    with db_session() as session:
        if kind == 'material':
            resource = Material(subject_id=subject_id, title='ready', status='ready')
        elif kind == 'training':
            resource = TrainingSession(subject_id=subject_id, status='completed')
        else:
            exam = Exam(subject_id=subject_id, title='graded')
            session.add(exam)
            session.flush()
            resource = ExamAttempt(exam_id=exam.id, status='graded', grading_status='done')
        session.add(resource)
        session.flush()
        resource_id = resource.id
        if kind == 'training':
            session.add(TrainingItem(session_id=resource_id, ordinal=1, answered=True))

    try:
        if kind == 'material':
            monkeypatch.setattr(ingest, 'parse_document', unexpected)
            ingest.run_ingest(resource_id)
        elif kind == 'training':
            monkeypatch.setattr(training, 'llm_service', unexpected)
            training.run_plan(resource_id)
        else:
            monkeypatch.setattr(grading, 'llm_service', unexpected)
            grading.run_grade_attempt(resource_id)
        with db_session() as session:
            assert session.get(type(resource), resource_id).status == resource.status
    finally:
        with db_session() as session:
            session.delete(session.get(type(resource), resource_id))
            if kind == 'grading':
                session.flush()
                session.delete(session.get(Exam, exam.id))


@pytest.mark.parametrize('bulk', [False, True])
def test_lost_claim_cannot_write_business_data(client, subject_id, bulk):
    from datetime import timedelta
    from sqlalchemy import update
    from app.job_context import JobLeaseLost, job_execution
    from app.models import utcnow

    with db_session() as session:
        material = Material(subject_id=subject_id, title='successor', status='ready')
        job = Job(kind='ingest', status='running', worker_id='new-token',
                  lease_until=utcnow() + timedelta(seconds=90))
        session.add_all([material, job])
        session.flush()
        material_id, job_id = material.id, job.id
    try:
        with pytest.raises(JobLeaseLost), job_execution(job_id, 'old-token'):
            with db_session() as session:
                if bulk:
                    session.execute(update(Material).where(Material.id == material_id).values(title='stale'))
                else:
                    session.get(Material, material_id).title = 'stale'
        with db_session() as session:
            assert session.get(Material, material_id).title == 'successor'
    finally:
        with db_session() as session:
            session.delete(session.get(Material, material_id))
            session.delete(session.get(Job, job_id))


def test_job_is_rolled_back_with_resource(client, subject_id):
    from app.job_context import stage_job
    with pytest.raises(RuntimeError):
        with db_session() as session:
            material = Material(subject_id=subject_id, title='rollback')
            session.add(material)
            session.flush()
            resource_id = material.id
            stage_job(session, 'ingest', resource_id)
            raise RuntimeError('simulate interruption')
    with db_session() as session:
        assert session.get(Material, resource_id) is None
        assert session.scalar(select(Job).where(Job.ref_id == resource_id)) is None


def test_staging_does_not_erase_pending_resource_transition(client, subject_id):
    from app.job_context import stage_job
    with db_session() as session:
        material = Material(subject_id=subject_id, title='new-round', status='ready')
        session.add(material)
        session.flush()
        resource_id = material.id
    try:
        with db_session() as session:
            material = session.get(Material, resource_id)
            material.status = 'pending'
            stage_job(session, 'ingest', resource_id)
            assert material.status == 'pending'
        with db_session() as session:
            assert session.get(Material, resource_id).status == 'pending'
    finally:
        with db_session() as session:
            for row in session.scalars(select(Job).where(Job.ref_id == resource_id)):
                session.delete(row)
            session.delete(session.get(Material, resource_id))


def test_retry_failure_reuses_active_task_and_rejects_finished_resource(client, subject_id, monkeypatch):
    from app.services import jobs
    with db_session() as session:
        material = Material(subject_id=subject_id, title='retry', status='failed')
        session.add(material)
        session.flush()
        job = Job(kind='ingest', ref_id=material.id, status='failed', error='interrupted')
        session.add(job)
        session.flush()
        resource_id, failed_id = material.id, job.id
    monkeypatch.setattr(jobs.runner, 'dispatch', lambda _job_id, *, kind: None)
    try:
        first = client.post(f'/api/jobs/{failed_id}/retry')
        second = client.post(f'/api/jobs/{failed_id}/retry')
        assert first.status_code == second.status_code == 200
        assert first.json()['id'] == second.json()['id']
        with db_session() as session:
            task = session.get(Job, first.json()['id'])
            task.status = 'succeeded'
            session.get(Material, resource_id).status = 'ready'
        assert client.post(f'/api/jobs/{failed_id}/retry').status_code == 409
    finally:
        with db_session() as session:
            for row in session.scalars(select(Job).where(Job.ref_id == resource_id)):
                session.delete(row)
            session.delete(session.get(Material, resource_id))


def test_durable_queued_job_is_discovered_after_startup(client):
    with db_session() as session:
        job = Job(kind='test', ref_id='later', status='queued')
        session.add(job)
        session.flush()
        job_id = job.id
    try:
        runner = JobRunner(workers=1)
        runner._reap_expired()
        assert job_id in list(runner._queue.queue)
    finally:
        with db_session() as session:
            session.delete(session.get(Job, job_id))


@pytest.mark.parametrize('kind', ['ingest', 'create_exam'])
def test_new_generation_rejects_an_execution_still_finalizing(client, subject_id, kind):
    from datetime import timedelta
    from app.models import utcnow
    model = Material if kind == 'ingest' else Exam
    with db_session() as session:
        resource = model(subject_id=subject_id, title='finished-business', status='ready')
        session.add(resource)
        session.flush()
        resource_id = resource.id
        job = Job(kind=kind, ref_id=resource_id, status='running', worker_id='live',
                  lease_until=utcnow() + timedelta(seconds=90))
        session.add(job)
        session.flush()
        job_id = job.id
    try:
        url = f'/api/materials/{resource_id}/reparse' if kind == 'ingest' else f'/api/exams/{resource_id}/regenerate'
        assert client.post(url).status_code == 409
        with db_session() as session:
            assert session.get(model, resource_id).status == 'ready'
    finally:
        with db_session() as session:
            session.delete(session.get(Job, job_id))
            session.delete(session.get(model, resource_id))


def test_dispatch_after_fast_failure_does_not_create_an_unrequested_retry(client, subject_id, monkeypatch):
    with db_session() as session:
        material = Material(subject_id=subject_id, title='already failed', status='failed')
        session.add(material)
        session.flush()
        ref_id = material.id
        job = Job(kind='ingest', ref_id=ref_id, status='failed')
        session.add(job)
        session.flush()
        job_id = job.id
    runner = JobRunner(workers=0)
    monkeypatch.setattr(runner, 'dispatch', lambda _job_id, *, kind: None)
    try:
        runner.dispatch_staged('ingest', ref_id)
        with db_session() as session:
            jobs = list(session.scalars(select(Job).where(Job.ref_id == ref_id)))
            assert [(row.id, row.status) for row in jobs] == [(job_id, 'failed')]
    finally:
        with db_session() as session:
            session.delete(session.get(Job, job_id))
            session.delete(session.get(Material, ref_id))


def test_training_creation_persists_job_atomically(client, subject_id):
    from app.models import KnowledgePoint
    from app.schemas import TrainingCreate

    with db_session() as session:
        kp = KnowledgePoint(subject_id=subject_id, name='原子训练任务')
        session.add(kp)
        session.flush()
        kp_id = kp.id
    training_id = training.create_training(TrainingCreate(subject_id=subject_id, kp_ids=[kp_id]))
    try:
        with db_session() as session:
            job = session.scalar(select(Job).where(Job.kind == 'training_plan', Job.ref_id == training_id))
            assert job is not None and job.status == 'queued'
    finally:
        with db_session() as session:
            for row in session.scalars(select(Job).where(Job.ref_id == training_id)):
                session.delete(row)
            session.delete(session.get(TrainingSession, training_id))
            session.delete(session.get(KnowledgePoint, kp_id))
