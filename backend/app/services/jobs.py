"""Background job runner: a DB-backed queue served by worker threads."""

from __future__ import annotations

import queue
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from ..constants import JOB_FAILED, JOB_QUEUED, JOB_RUNNING, JOB_SUCCEEDED
from ..db import db_session
from ..models import Job, utcnow

Progress = Callable[[int, str, str], None]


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
        self._queue: queue.Queue[str] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._workers = workers
        self._lock = threading.Lock()

    # ── lifecycle ──────────────────────────────────────────
    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            from ..config import get_settings

            self._workers = max(0, int(get_settings().worker_threads))
            if self._workers == 0:
                self._recover()
                return
            self._stop.clear()
            for index in range(self._workers):
                thread = threading.Thread(
                    target=self._loop, name=f"learnpilot-worker-{index}", daemon=True
                )
                thread.start()
                self._threads.append(thread)
        self._recover()

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=1.0)
        self._threads.clear()

    def _recover(self) -> None:
        try:
            with db_session() as session:
                stale = list(
                    session.scalars(
                        select(Job).where(Job.status.in_((JOB_QUEUED, JOB_RUNNING)))
                    )
                )
                for job in stale:
                    if job.status == JOB_RUNNING:
                        job.status = JOB_FAILED
                        job.error = "服务重启导致任务中断，请重新发起"
                        job.finished_at = utcnow()
                        session.add(job)
                    else:
                        self._queue.put(job.id)
        except Exception:  # pragma: no cover - recovery is best effort
            return

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=0.4)
            except queue.Empty:
                continue
            try:
                self._execute(job_id)
            except Exception:  # pragma: no cover - never kill the worker
                traceback.print_exc()
            finally:
                self._queue.task_done()

    # ── public API ─────────────────────────────────────────
    def enqueue(self, kind: str, ref_id: str, payload: dict | None = None) -> Job:
        with db_session() as session:
            job = Job(kind=kind, ref_id=ref_id, status=JOB_QUEUED, payload_json=payload or {})
            session.add(job)
            session.flush()
            job_id = job.id
        if self.running:
            self._queue.put(job_id)
        else:
            self._execute(job_id)
        return self.get(job_id)  # type: ignore[return-value]

    def get(self, job_id: str) -> Job | None:
        with db_session() as session:
            return session.get(Job, job_id)

    def latest_for(self, kind: str, ref_id: str) -> Job | None:
        with db_session() as session:
            return session.scalar(
                select(Job)
                .where(Job.kind == kind, Job.ref_id == ref_id)
                .order_by(Job.created_at.desc())
                .limit(1)
            )

    # ── execution ──────────────────────────────────────────
    def _execute(self, job_id: str) -> None:
        with db_session() as session:
            job = session.get(Job, job_id)
            if job is None or job.status != JOB_QUEUED:
                return
            job.status = JOB_RUNNING
            job.started_at = utcnow()
            job.progress = 1
            job.stage = "准备"
            job.message = "任务已开始"
            kind, ref_id = job.kind, job.ref_id
            payload = dict(job.payload_json or {})
            session.add(job)

        state = {"percent": 1, "stage": "准备", "at": time.monotonic()}

        def progress(percent: int, stage: str, message: str) -> None:
            percent = max(0, min(100, int(percent)))
            stage = stage or state["stage"]
            changed = percent >= state["percent"] + 3 or stage != state["stage"]
            if not changed and time.monotonic() - state["at"] < 1.5:
                return
            state.update(percent=percent, stage=stage, at=time.monotonic())
            try:
                with db_session() as session:
                    row = session.get(Job, job_id)
                    if row is None:
                        return
                    row.progress = percent
                    row.stage = stage
                    row.message = message[:500]
                    session.add(row)
            except Exception:  # pragma: no cover - progress is best effort
                return

        try:
            handler = _handler_for(kind)
            handler(ref_id, payload, progress)
        except Exception as exc:
            with db_session() as session:
                row = session.get(Job, job_id)
                if row is not None:
                    row.status = JOB_FAILED
                    row.error = (str(exc) or exc.__class__.__name__)[:1500]
                    row.finished_at = utcnow()
                    session.add(row)
            return

        with db_session() as session:
            row = session.get(Job, job_id)
            if row is not None:
                row.status = JOB_SUCCEEDED
                row.progress = 100
                row.error = ""
                row.finished_at = utcnow()
                session.add(row)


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
        "error": job.error,
        "created_at": job.created_at.isoformat() + "Z" if job.created_at else None,
        "started_at": job.started_at.isoformat() + "Z" if job.started_at else None,
        "finished_at": job.finished_at.isoformat() + "Z" if job.finished_at else None,
    }
