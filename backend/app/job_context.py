"""Durable job staging and transaction fencing for background handlers."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy import select, update


class JobLeaseLost(RuntimeError):
    """The current execution may no longer change business data."""


@dataclass(frozen=True)
class JobExecution:
    job_id: str
    token: str


_execution: ContextVar[JobExecution | None] = ContextVar('job_execution', default=None)


@contextmanager
def job_execution(job_id: str, token: str):
    marker = _execution.set(JobExecution(job_id, token))
    try:
        yield
    finally:
        _execution.reset(marker)


def fence_write(session) -> None:
    """Lock the live claim before business writes in the same transaction.

    The lock is held through commit, so takeover cannot race with a handler's
    side effects. Read-only sessions remain unlocked, including reads made
    while waiting for an LLM. Each execution has a fresh token, even on the
    same worker. A stale handler cannot mark a successor's resource failed.
    """
    execution = _execution.get()
    if execution is None:
        return
    transaction = session.get_transaction()
    if session.info.get('job_fenced_transaction') is transaction and transaction is not None:
        return
    from .models import Job, utcnow

    now = utcnow()
    result = session.connection().execute(
        update(Job).where(
            Job.id == execution.job_id,
            Job.status == 'running',
            Job.worker_id == execution.token,
            Job.lease_until > now,
        ).values(heartbeat_at=now)
    )
    if result.rowcount != 1:
        raise JobLeaseLost('任务执行权已移交，当前执行已停止写入')
    session.info['job_fenced_transaction'] = session.get_transaction()


def stage_job(session, kind: str, ref_id: str, payload: dict | None = None, *, enforce_limits: bool = True,
              resource_locked: bool = False):
    """Persist the task in its resource transaction; dispatch happens later."""
    from .models import Exam, ExamAttempt, Job, Material, TrainingSession

    model = {"ingest": Material, "create_exam": Exam,
             "grade_attempt": ExamAttempt, "training_plan": TrainingSession}.get(kind)
    if model is not None and not resource_locked:
        # The resource row is the stable mutex shared by every producer.
        session.execute(update(model).where(model.id == ref_id).values(status=model.status)
                        .execution_options(synchronize_session=False))

    from .config import get_settings
    from fastapi import HTTPException

    settings = get_settings()
    if settings.auth_enabled and enforce_limits and _execution.get() is None:
        # Preserve room to finish an exam even while an upload batch is queued.
        limit = settings.max_active_jobs_per_account
        if kind == "grade_attempt":
            limit += settings.grading_reserve_per_account
        # One bounded result for both quota and deduplication. A matching
        # active task remains reusable even if all slots have since filled.
        from sqlalchemy import text

        count, existing_id = session.execute(text("""
            SELECT COUNT(*), (SELECT id FROM jobs WHERE kind = :kind AND ref_id = :ref
                AND status IN ('queued', 'running') ORDER BY created_at DESC LIMIT 1)
            FROM jobs WHERE status IN ('queued', 'running')
        """), {"kind": kind, "ref": ref_id}).one()
        if existing_id is not None:
            return session.get(Job, existing_id)
        if count >= limit:
            raise HTTPException(429, "后台任务过多，请等待已有任务完成后重试", headers={"Retry-After": "30"})
    else:
        with session.no_autoflush:
            existing = session.scalar(select(Job).where(
                Job.kind == kind, Job.ref_id == ref_id,
                Job.status.in_(('queued', 'running')),
            ).order_by(Job.created_at.desc()).limit(1))
        if existing is not None:
            return existing
    job = Job(kind=kind, ref_id=ref_id, status='queued', payload_json=payload or {})
    session.add(job)
    return job
