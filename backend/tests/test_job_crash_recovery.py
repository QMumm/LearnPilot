"""Kill a real worker after durable business writes, then replay its task."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.db import db_session
from app.models import (
    ChunkKP, Exam, ExamAttempt, Job, KnowledgePoint, Mastery, Material, MaterialChunk, Question,
    Subject, TrainingItem, TrainingSession, utcnow,
)
from app.schemas import ExamCreate, TrainingCreate
from app.services import exam_gen, grading, ingest, training
from app.services.jobs import JobRunner


WORKER = r'''
import sys, threading
from pathlib import Path
from app.services import jobs
job_id, signal_path, checkpoint = sys.argv[1:]
original = jobs._handler_for
def handler_for(kind):
    handler = original(kind)
    def run(ref_id, payload, progress):
        def checkpoint_progress(percent, stage, message):
            progress(percent, stage, message)
            if percent >= int(checkpoint):
                Path(signal_path).write_text('checkpoint', encoding='utf-8')
                threading.Event().wait(90)
        handler(ref_id, payload, checkpoint_progress)
    return run
jobs._handler_for = handler_for
jobs.JobRunner(workers=0)._execute(job_id)
'''

TEXT = '''第一章 栈与队列
栈是一种后进先出的线性表，只允许在栈顶插入和删除元素，典型应用是函数调用栈。
队列是一种先进先出的线性表，入队在队尾，出队在队头，典型应用是任务调度。
顺序表使用连续内存，随机访问时间复杂度为 O(1)。链表通过指针连接节点。
'''


@pytest.mark.parametrize('kind,checkpoint', [
    ('ingest', 30), ('ingest', 100), ('create_exam', 100), ('grade_attempt', 84), ('training_plan', 100),
])
def test_killed_worker_converges_without_duplicate_learning(client, tmp_path, kind, checkpoint):
    with db_session() as session:
        subject = Subject(name=f'crash-{kind}')
        session.add(subject)
        session.flush()
        subject_id = subject.id
        path = tmp_path / 'source.txt'
        path.write_text(TEXT, encoding='utf-8')
        material = Material(subject_id=subject_id, title='恢复资料', source_type='paste',
                            stored_path=str(path), status='pending')
        session.add(material)
        session.flush()
        material_id = material.id
    refs = [material_id]
    try:
        if kind == 'ingest':
            ref_id = material_id
            with db_session() as session:
                job = Job(kind=kind, ref_id=ref_id, status='queued')
                session.add(job)
                session.flush()
                job_id = job.id
        else:
            ingest.run_ingest(material_id)
            if kind == 'training_plan':
                ref_id = training.create_training(TrainingCreate(subject_id=subject_id, item_count=3))
            else:
                exam_id = exam_gen.create_exam(ExamCreate(
                    subject_id=subject_id, material_ids=[material_id],
                    specs=[{'type': 'single', 'count': 2, 'points': 5}],
                ))
                refs.append(exam_id)
                if kind == 'create_exam':
                    ref_id = exam_id
                else:
                    exam_gen.run_generation(exam_id)
                    with db_session() as session:
                        attempt = ExamAttempt(exam_id=exam_id, status='in_progress')
                        session.add(attempt)
                        session.flush()
                        ref_id = attempt.id
                    grading.submit_attempt(ref_id, defer_objective=True)
            refs.append(ref_id)
            with db_session() as session:
                job_id = session.scalar(select(Job.id).where(Job.kind == kind, Job.ref_id == ref_id))

        marker = tmp_path / 'worker-checkpoint.txt'
        process = subprocess.Popen(
            [sys.executable, '-c', WORKER, job_id, str(marker), str(checkpoint)],
            cwd=Path(__file__).resolve().parents[1], env=os.environ.copy(),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        try:
            deadline = time.monotonic() + 25
            while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert marker.exists(), (process.poll(), process.stderr.read().decode(errors='replace') if process.poll() is not None else 'checkpoint timed out')
            process.kill()
            process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            process.stderr.close()

        runner = JobRunner(workers=1)
        if kind == 'ingest':
            with db_session() as session:
                before_chunks = {row.id for row in session.scalars(
                    select(MaterialChunk).where(MaterialChunk.material_id == ref_id))}
                before_links = set(session.execute(select(ChunkKP.chunk_id, ChunkKP.kp_id)
                                                  .where(ChunkKP.chunk_id.in_(before_chunks))).all())
                before_report = session.get(Material, ref_id).extraction_report_json
                if checkpoint == 30:
                    assert before_report is None and not before_links
                else:
                    assert before_report is not None and before_links
        # Startup must respect the lease even though the owner has died.
        runner._reap_expired()
        with db_session() as session:
            task = session.get(Job, job_id)
            assert task.status == 'running'
            task.lease_until = utcnow() - timedelta(seconds=1)
            before = list(session.scalars(select(Mastery).where(Mastery.subject_id == subject_id)))
            samples = {row.kp_id: row.attempts for row in before}
        runner._reap_expired()
        runner._execute(job_id)
        runner._execute(job_id)  # A duplicated local queue entry is harmless.
        with db_session() as session:
            assert session.get(Job, job_id).status == 'succeeded'
            if kind == 'ingest':
                material = session.get(Material, ref_id)
                assert material.status == 'ready'
                chunks = list(session.scalars(select(MaterialChunk).where(MaterialChunk.material_id == ref_id)))
                assert len(chunks) == len({row.ordinal for row in chunks}) > 0
                chunk_ids = {row.id for row in chunks}
                links = session.execute(select(ChunkKP.chunk_id, ChunkKP.kp_id)
                                        .where(ChunkKP.chunk_id.in_(chunk_ids))).all()
                assert len(links) == len(set(links)) > 0
                report = material.extraction_report_json
                assert report['status'] == 'complete'
                assert report['total_chunks'] == len(chunks)
                assert report['linked_chunks'] == len({chunk_id for chunk_id, _ in links})
                assert report['knowledge_point_count'] == material.kp_count == len({kp_id for _, kp_id in links})
                kp_rows = list(session.scalars(select(KnowledgePoint).where(KnowledgePoint.subject_id == subject_id)))
                assert len(kp_rows) == len({row.name for row in kp_rows})
                if checkpoint == 100:
                    # A fully committed import must not be generated again after its task crashes.
                    assert chunk_ids == before_chunks
                    assert set(links) == before_links
                    assert report == before_report
                else:
                    assert not chunk_ids.intersection(before_chunks)
                    assert not list(session.scalars(select(ChunkKP).where(ChunkKP.chunk_id.in_(before_chunks))))
            elif kind == 'create_exam':
                assert session.get(Exam, ref_id).status == 'ready'
                assert len(list(session.scalars(select(Question).where(Question.exam_id == ref_id)))) == 2
            elif kind == 'grade_attempt':
                assert session.get(ExamAttempt, ref_id).status == 'graded'
                after = session.scalars(select(Mastery).where(Mastery.subject_id == subject_id))
                assert {row.kp_id: row.attempts for row in after} == samples
            else:
                assert session.get(TrainingSession, ref_id).status == 'active'
                items = list(session.scalars(select(TrainingItem).where(TrainingItem.session_id == ref_id)))
                assert len(items) == len({row.ordinal for row in items}) > 0
    finally:
        with db_session() as session:
            session.execute(delete(Job).where(Job.ref_id.in_(refs)))
            session.execute(delete(TrainingItem).where(TrainingItem.session_id.in_(refs)))
            session.execute(delete(TrainingSession).where(TrainingSession.subject_id == subject_id))
            session.execute(delete(Mastery).where(Mastery.subject_id == subject_id))
            session.delete(session.get(Subject, subject_id))
