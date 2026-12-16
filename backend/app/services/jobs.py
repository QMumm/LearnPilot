"""Background job runner: a DB-backed queue served by worker threads."""

from __future__ import annotations

import logging
import os
import queue
import socket
import threading
import time
import traceback
from contextvars import copy_context
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import case, or_, select, update

from ..capacity import JobTimings
from ..constants import (
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
)
from ..db import db_session
from ..job_context import JobLeaseLost, job_execution, stage_job
from ..models import Job, utcnow
from ..public_errors import public_error_message
from ..tenancy import current_namespace, tenant_scope
from .job_queue import FairJobQueue

Progress = Callable[[int, str, str], None]
logger = logging.getLogger("learnpilot.jobs")
INTERRUPTED_ERROR = "服务重启导致任务中断，请重新发起"
LEASE_EXPIRED_ERROR = "任务租约已过期，已重新排队"


def _handler_for(kind: str) -> Callable[[str, dict, Progress], None]:
    from . import exam_gen, grading, ingest, training

    if kind == "ingest":

        def _ingest(ref_id: str, _payload: dict, progress: Progress) -> None:
            try:
                ingest.run_ingest(ref_id, progress)
            except Exception as exc:
                ingest.mark_failed(ref_id, str(exc))
                raise

        return _ingest

    if kind == "create_exam":
        return lambda ref_id, _payload, progress: exam_gen.run_generation(ref_id, progress)
    if kind == "grade_attempt":
        return lambda ref_id, _payload, progress: grading.run_grade_attempt(ref_id, progress)
    if kind == "training_plan":
        return lambda ref_id, _payload, progress: training.run_plan(ref_id, progress)
    raise ValueError(f"未知任务类型：{kind}")


class JobRunner:
    def __init__(self, workers: int = 2) -> None:
        self._queue = FairJobQueue()
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._workers = workers
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._timings = JobTimings()
        self._worker_id = (
            f"{socket.gethostname()[:32]}:{os.getpid()}:{uuid4().hex[:12]}"
        )
        self._last_reap = 0.0

    # ── lifecycle ──────────────────────────────────────────
    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    @property
    def healthy(self) -> bool:
        return (not self._stop.is_set() and self._workers > 0
                and sum(thread.is_alive() for thread in self._threads) == self._workers)

    def snapshot(self) -> dict:
        # Wake-ups may be stale or not yet discovered. Never scan every tenant
        # database on an operator's request to count durable jobs.
        return {"configured": self._workers, "alive": sum(t.is_alive() for t in self._threads),
                **self._queue.snapshot(), "stopping": self._stop.is_set(),
                "jobs": self._timings.snapshot()}

    def account_timings(self) -> list[dict]:
        return self._timings.activity.snapshot()

    def start(self) -> None:
        # Serialize whole lifecycle operations, without holding the sweep lock
        # that workers themselves need while they start or finish a job.
        with self._lifecycle_lock:
            if self.running:
                return
            from ..config import get_settings

            self._threads.clear()
            self._workers = max(0, int(get_settings().worker_threads))
            self._stop.clear()
            if self._workers == 0:
                self._recover()
                return
            for index in range(self._workers):
                thread = threading.Thread(
                    target=self._loop, name=f"learnpilot-worker-{index}", daemon=True
                )
                thread.start()
                self._threads.append(thread)
            self._recover()

    def stop(self) -> None:
        with self._lifecycle_lock:
            self._stop.set()
            for thread in self._threads:
                thread.join(timeout=1.0)
            # Slow model requests cannot be forcibly stopped. Keep their handles
            # so start() cannot clear the stop signal and double the worker pool.
            self._threads = [thread for thread in self._threads if thread.is_alive()]
            from ..auth import account_namespaces

            try:
                namespaces = account_namespaces()
            except Exception:
                # Claims remain durable and expire naturally after a registry
                # outage; this best-effort optimization must not abort shutdown.
                logger.exception("Could not discover accounts while releasing worker leases")
                return
            for namespace in namespaces:
                with tenant_scope(namespace):
                    self._release_leases()

    def _release_leases(self) -> None:
        try:
            with db_session() as session:
                session.execute(
                    update(Job)
                    .where(
                        Job.status == JOB_RUNNING,
                        Job.worker_id.like(f"{self._worker_id}:%"),
                    )
                    .values(
                        status=JOB_QUEUED,
                        worker_id="",
                        heartbeat_at=None,
                        lease_until=None,
                        finished_at=None,
                    )
                )
        except Exception:  # pragma: no cover - best-effort shutdown release
            logger.exception("Could not release worker leases during shutdown")

    def _recover(self) -> None:
        # Reconcile legacy resources whose process died between saving their
        # state and enqueueing. New requests stage the job atomically.
        from ..auth import account_namespaces

        for namespace in account_namespaces():
            with tenant_scope(namespace):
                self._reconcile_resources()
                self._reap_expired()
        if self._workers == 0:
            while not self._queue.empty():
                self._execute(self._queue.get_nowait())
                self._queue.task_done()

    def _reconcile_resources(self) -> None:
        from ..models import Exam, ExamAttempt, Material, TrainingSession

        specs = (
            (Material, "ingest", ("pending", "parsing", "extracting")),
            (Exam, "create_exam", ("generating",)),
            (ExamAttempt, "grade_attempt", ("submitted", "grading")),
            (TrainingSession, "training_plan", ("generating",)),
        )
        with db_session() as session:
            for model, kind, states in specs:
                for resource in session.scalars(select(model).where(model.status.in_(states))):
                    latest = session.scalar(select(Job).where(
                        Job.kind == kind, Job.ref_id == resource.id,
                    ).order_by(
                        Job.created_at.desc(),
                        case((Job.status == JOB_RUNNING, 0), (Job.status == JOB_QUEUED, 1), else_=2),
                        Job.id.desc(),
                    ).limit(1))
                    if latest is None:
                        stage_job(session, kind, resource.id, enforce_limits=False)
                    elif latest.status == JOB_SUCCEEDED:
                        stage_job(session, kind, resource.id, enforce_limits=False)
                    elif latest.status == JOB_FAILED:
                        if kind == "grade_attempt":
                            resource.status = "grading_failed"
                            resource.grading_status = "failed"
                            resource.grading_error = latest.error or INTERRUPTED_ERROR
                        else:
                            resource.status = "failed"
                            resource.error = latest.error or INTERRUPTED_ERROR
                        session.add(resource)

    def _reap_expired(self) -> None:
        """Requeue expired claims atomically and discover durable queued work."""
        from .upload_cleanup import process_pending_upload_cleanup

        process_pending_upload_cleanup()
        now = utcnow()
        try:
            expired = (Job.status == JOB_RUNNING) & or_(Job.lease_until.is_(None), Job.lease_until <= now)
            queued = Job.status == JOB_QUEUED
            # Most sweeps see no expired leases. Discover queued work without
            # acquiring SQLite's writer lock on every account every five seconds.
            with db_session() as session:
                candidates = session.execute(select(Job.id, Job.kind, Job.status).where(queued | expired)
                                             .order_by(Job.created_at, Job.id)).all()
            if any(row.status == JOB_RUNNING for row in candidates):
                # Recheck the predicate in a fresh transaction. A heartbeat
                # may have renewed a lease since the read above.
                with db_session() as session:
                    session.execute(update(Job).where(expired).values(
                        status=JOB_QUEUED, worker_id="", heartbeat_at=None,
                        lease_until=None, error=LEASE_EXPIRED_ERROR, finished_at=None,
                    ))
                    pending = session.execute(select(Job.id, Job.kind).where(queued)
                                              .order_by(Job.created_at, Job.id)).all()
            else:
                pending = [(row.id, row.kind) for row in candidates]
            for job_id, kind in pending:
                self._notify(job_id, kind)
        except Exception:  # pragma: no cover - recovery is retried by the loop
            logger.exception("Could not discover persisted background jobs")

    def _loop(self) -> None:
        while not self._stop.is_set():
            should_reap = False
            with self._lock:
                now_mono = time.monotonic()
                if now_mono - self._last_reap >= 5.0:
                    self._last_reap = now_mono
                    should_reap = True
            if should_reap:
                from ..auth import account_namespaces

                try:
                    for namespace in account_namespaces():
                        with tenant_scope(namespace):
                            self._reap_expired()
                except Exception:
                    # Discovery is retried on the next sweep. A transient
                    # registry lock must not terminate the shared worker pool
                    # or prevent already accepted local work from progressing.
                    logger.exception("Could not discover account background queues")
            try:
                job_id = self._queue.get(timeout=0.4)
            except queue.Empty:
                continue
            try:
                if self._stop.is_set():
                    continue  # The database retains this unclaimed task.
                self._execute(job_id)
            except Exception:  # pragma: no cover - never kill the worker
                traceback.print_exc()
            finally:
                self._queue.task_done()

    # ── public API ─────────────────────────────────────────
    def enqueue(self, kind: str, ref_id: str, payload: dict | None = None) -> Job:
        with db_session() as session:
            job = stage_job(session, kind, ref_id, payload)
            session.flush()
            job_id = job.id
        self.dispatch(job_id, kind=kind)
        return self.get(job_id)  # type: ignore[return-value]

    def dispatch(self, job_id: str, *, kind: str = "") -> None:
        if self._stop.is_set():
            return  # Accepted work is durable and will be rediscovered on start.
        if self._workers == 0:
            self._execute(job_id)
        else:
            # A broken/unstarted pool must not turn a slow model operation into
            # synchronous request work. Readiness exposes unavailable workers.
            self._notify(job_id, kind)

    def _notify(self, job_id: str, kind: str) -> None:
        self._queue.put(self._queue_key(job_id), kind=kind)

    def dispatch_staged(self, kind: str, ref_id: str, job_id: str | None = None) -> None:
        """Wake a transactionally staged task without accidentally creating one.

        A worker may already have consumed it between request commit and here.
        Prefer any currently queued job so same-tick timestamps cannot shadow a
        newly staged job with an older terminal job.
        """
        if job_id is not None:
            # The submitter already has the exact ID from its committed transaction.
            self.dispatch(job_id, kind=kind)
            return
        with db_session() as session:
            queued_id = session.scalar(
                select(Job.id)
                .where(Job.kind == kind, Job.ref_id == ref_id, Job.status == JOB_QUEUED)
                .order_by(Job.created_at.desc(), Job.id.desc())
                .limit(1)
            )
        if queued_id is not None:
            self.dispatch(queued_id, kind=kind)
            return
        # A running or terminal job requires no wake-up, including an HTTP replay.

    def retry(self, job_id: str) -> Job:
        from ..models import Exam, ExamAttempt, Material, TrainingSession

        models = {"ingest": Material, "create_exam": Exam,
                  "grade_attempt": ExamAttempt, "training_plan": TrainingSession}
        with db_session() as session:
            job = session.get(Job, job_id)
            if job is None:
                raise LookupError("任务不存在")
            model = models.get(job.kind)
            if model is None or job.status != JOB_FAILED:
                raise ValueError("只有失败的学习任务可以重试")
            # Serialize retries of the same resource before checking active work.
            locked = session.execute(update(model).where(model.id == job.ref_id)
                                     .values(status=model.status))
            if locked.rowcount != 1:
                raise LookupError("任务对应的学习记录已删除")
            resource = session.get(model, job.ref_id)
            active = session.scalar(select(Job).where(
                Job.kind == job.kind, Job.ref_id == job.ref_id,
                Job.status.in_((JOB_QUEUED, JOB_RUNNING)),
            ).limit(1))
            if active is not None:
                retry_id = active.id
            else:
                expected = "grading_failed" if job.kind == "grade_attempt" else "failed"
                if resource.status != expected:
                    raise ValueError("学习记录状态已变化，请刷新后重试")
                resource.status = {"ingest": "pending", "create_exam": "generating",
                                   "grade_attempt": "grading", "training_plan": "generating"}[job.kind]
                if job.kind == "grade_attempt":
                    resource.grading_error = ""
                    resource.grading_status = "grading"
                else:
                    resource.error = ""
                    if job.kind == "ingest":
                        resource.extraction_report_json = None
                staged = stage_job(session, job.kind, job.ref_id, job.payload_json)
                session.flush()
                retry_id = staged.id
            kind = job.kind
        self.dispatch(retry_id, kind=kind)
        return self.get(retry_id)  # type: ignore[return-value]

    def get(self, job_id: str) -> Job | None:
        with db_session() as session:
            return session.get(Job, job_id)

    def latest_for(self, kind: str, ref_id: str) -> Job | None:
        with db_session() as session:
            return session.scalar(
                select(Job)
                .where(Job.kind == kind, Job.ref_id == ref_id)
                .order_by(
                    Job.created_at.desc(),
                    case((Job.status == JOB_RUNNING, 0), (Job.status == JOB_QUEUED, 1), else_=2),
                    Job.id.desc(),
                )
                .limit(1)
            )

    # ── execution ──────────────────────────────────────────
    def _queue_key(self, job_id: str):
        namespace = current_namespace()
        return job_id if namespace == "local" else (namespace, job_id)

    def _execute(self, entry: str | tuple[str, str]) -> None:
        namespace, job_id = entry if isinstance(entry, tuple) else (current_namespace(), entry)
        with tenant_scope(namespace):
            self._execute_current(job_id)

    def _execute_current(self, job_id: str) -> None:
        from ..config import get_settings

        if self._stop.is_set():
            return
        lease_seconds = max(15, int(get_settings().job_lease_seconds))
        now = utcnow()
        claim_token = f"{self._worker_id}:{uuid4().hex[:16]}"
        with db_session() as session:
            # Claim in one conditional write so duplicated queue entries (or
            # competing workers) cannot run the same job twice.
            claimed = session.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == JOB_QUEUED)
                .values(
                    status=JOB_RUNNING,
                    worker_id=claim_token,
                    heartbeat_at=now,
                    lease_until=now + timedelta(seconds=lease_seconds),
                    started_at=now,
                    progress=1,
                    stage="准备",
                    message="任务已开始",
                    error="",
                )
            )
            if claimed.rowcount != 1:
                return
            if self._stop.is_set():
                session.rollback()
                return
            job = session.get(Job, job_id)
            if job is None:
                return
            kind, ref_id = job.kind, job.ref_id
            payload = dict(job.payload_json or {})
            created_at = job.created_at

        def return_stopped_claim() -> bool:
            if not self._stop.is_set():
                return False
            try:
                with db_session() as session:
                    session.execute(update(Job).where(
                        Job.id == job_id, Job.status == JOB_RUNNING, Job.worker_id == claim_token,
                    ).values(status=JOB_QUEUED, worker_id="", heartbeat_at=None,
                             lease_until=None, finished_at=None))
            except Exception:
                logger.exception("Could not return a stopped job claim; it will expire")
            return True

        # Acquiring/committing the DB claim can outlive shutdown's lease sweep.
        # Undo only our own claim before admitting a new expensive model call.
        if return_stopped_claim():
            return

        wait = (utcnow() - created_at).total_seconds()
        started = time.monotonic()
        state = {"percent": 1, "stage": "准备", "at": time.monotonic()}
        heartbeat_stop = threading.Event()

        def heartbeat() -> None:
            interval = max(2.0, min(15.0, lease_seconds / 3))
            while not heartbeat_stop.wait(interval):
                pulse = utcnow()
                try:
                    with db_session() as session:
                        result = session.execute(
                            update(Job)
                            .where(
                                Job.id == job_id,
                                Job.status == JOB_RUNNING,
                                Job.worker_id == claim_token,
                            )
                            .values(
                                heartbeat_at=pulse,
                                lease_until=pulse + timedelta(seconds=lease_seconds),
                            )
                        )
                        if result.rowcount != 1:
                            logger.warning("Lost lease for background job %s", job_id)
                            return
                except Exception:  # pragma: no cover - heartbeat is best effort
                    logger.exception("Could not heartbeat background job %s", job_id)

        heartbeat_thread = threading.Thread(
            target=copy_context().run, args=(heartbeat,), name=f"learnpilot-heartbeat-{job_id[:8]}", daemon=True
        )
        heartbeat_thread.start()

        def progress(percent: int, stage: str, message: str) -> None:
            percent = max(0, min(100, int(percent)))
            stage = stage or state["stage"]
            changed = percent >= state["percent"] + 3 or stage != state["stage"]
            if not changed and time.monotonic() - state["at"] < 1.5:
                return
            state.update(percent=percent, stage=stage, at=time.monotonic())
            try:
                with db_session() as session:
                    session.execute(
                        update(Job)
                        .where(
                            Job.id == job_id,
                            Job.status == JOB_RUNNING,
                            Job.worker_id == claim_token,
                        )
                        .values(
                            progress=percent,
                            stage=stage,
                            message=message[:500],
                            heartbeat_at=utcnow(),
                            lease_until=utcnow() + timedelta(seconds=lease_seconds),
                        )
                    )
            except Exception:  # pragma: no cover - progress is best effort
                return

        try:
            try:
                handler = _handler_for(kind)
                if return_stopped_claim():
                    return
                with job_execution(job_id, claim_token):
                    handler(ref_id, payload, progress)
            except JobLeaseLost:
                logger.info("Discarded stale execution of job %s", job_id)
                return
            except Exception as exc:
                with db_session() as session:
                    finalized = session.execute(
                        update(Job)
                        .where(
                            Job.id == job_id,
                            Job.status == JOB_RUNNING,
                            Job.worker_id == claim_token,
                        )
                        .values(
                            status=JOB_FAILED,
                            error=(str(exc) or exc.__class__.__name__)[:1500],
                            finished_at=utcnow(),
                            lease_until=None,
                            heartbeat_at=None,
                            worker_id="",
                        )
                    )
                if finalized.rowcount == 1:
                    self._timings.record(kind, wait, time.monotonic() - started, failed=True)
                return

            with db_session() as session:
                finalized = session.execute(
                    update(Job)
                    .where(
                        Job.id == job_id,
                        Job.status == JOB_RUNNING,
                        Job.worker_id == claim_token,
                    )
                    .values(
                        status=JOB_SUCCEEDED,
                        progress=100,
                        error="",
                        finished_at=utcnow(),
                        lease_until=None,
                        heartbeat_at=None,
                        worker_id="",
                    )
                )
            if finalized.rowcount == 1:
                self._timings.record(kind, wait, time.monotonic() - started, failed=False)
        finally:
            # Covers failures in handler lookup, business execution, error
            # recording and final commit. Never renew an abandoned job forever.
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1.0)


runner = JobRunner()


def job_snapshot(job_id: str) -> dict[str, Any] | None:
    job = runner.get(job_id)
    if job is None:
        return None
    return {
        "id": job.id,
        "kind": job.kind,
        "ref_id": job.ref_id,
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "message": job.message,
        "error": public_error_message(job.error),
        "created_at": job.created_at.isoformat() + "Z" if job.created_at else None,
        "started_at": job.started_at.isoformat() + "Z" if job.started_at else None,
        "finished_at": job.finished_at.isoformat() + "Z" if job.finished_at else None,
    }
