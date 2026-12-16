"""Study spaces (subjects)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from ..db import db_session
from ..mastery_safety import lock_learning_subject
from ..models import (
    ChunkKP, Exam, ExamAttempt, Job, KnowledgePoint, Mastery, Material, MaterialChunk,
    Subject, TrainingSession,
)
from ..schemas import (
    ChapterOption, KnowledgePointOut, StudyAction, StudyGoalIn, StudyPlanOut,
    SubjectCreate, SubjectOut, SubjectUpdate,
)
from ..serializers import subject_out, subjects_out
from ..services import study_plan
from ..services.retrieval import invalidate_cache
from ..services.upload_cleanup import process_pending_upload_cleanup, stage_upload_cleanup

router = APIRouter()


@router.get("/subjects", response_model=list[SubjectOut])
def list_subjects() -> list[dict]:
    with db_session() as session:
        subjects = list(session.scalars(select(Subject).order_by(Subject.created_at)))
        return subjects_out(session, subjects)


@router.post("/subjects", response_model=SubjectOut, status_code=201)
def create_subject(payload: SubjectCreate) -> dict:
    name = payload.name.strip()
    try:
        with db_session() as session:
            exists = session.scalar(select(Subject).where(Subject.name == name))
            if exists is not None:
                raise HTTPException(status_code=409, detail="已存在同名的学习空间")
            subject = Subject(
                name=name,
                description=payload.description.strip(),
                color=payload.color or "#2F6C5B",
            )
            session.add(subject)
            session.flush()
            return subject_out(session, subject)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="已存在同名的学习空间") from exc


@router.patch("/subjects/{subject_id}", response_model=SubjectOut)
def update_subject(subject_id: str, payload: SubjectUpdate) -> dict:
    try:
        with db_session() as session:
            subject = session.get(Subject, subject_id)
            if subject is None:
                raise HTTPException(status_code=404, detail="学习空间不存在")
            if payload.name is not None:
                name = payload.name.strip()
                duplicate = session.scalar(
                    select(Subject).where(Subject.name == name, Subject.id != subject_id)
                )
                if duplicate is not None:
                    raise HTTPException(status_code=409, detail="已存在同名的学习空间")
                subject.name = name
            if payload.description is not None:
                subject.description = payload.description.strip()
            if payload.color is not None:
                subject.color = payload.color
            session.add(subject)
            session.flush()
            return subject_out(session, subject)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="已存在同名的学习空间") from exc


@router.delete("/subjects/{subject_id}", status_code=204)
def delete_subject(subject_id: str) -> None:
    job_ids: list[str] = []
    with db_session() as session:
        try:
            lock_learning_subject(session, subject_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="学习空间不存在") from exc
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="学习空间不存在")
        remaining = session.scalar(select(func.count(Subject.id)))
        if (remaining or 0) <= 1:
            raise HTTPException(status_code=409, detail="至少需要保留一个学习空间")
        for material in session.scalars(select(Material).where(Material.subject_id == subject_id)):
            stage_upload_cleanup(session, material)
        exam_ids = select(Exam.id).where(Exam.subject_id == subject_id)
        job_ids = list(session.scalars(select(Job.id).where(or_(
            (Job.kind == "ingest") & Job.ref_id.in_(
                select(Material.id).where(Material.subject_id == subject_id)),
            (Job.kind == "create_exam") & Job.ref_id.in_(exam_ids),
            (Job.kind == "grade_attempt") & Job.ref_id.in_(
                select(ExamAttempt.id).where(ExamAttempt.exam_id.in_(exam_ids))),
            (Job.kind == "training_plan") & Job.ref_id.in_(
                select(TrainingSession.id).where(TrainingSession.subject_id == subject_id)),
        ))))
        # These legacy learning tables have no subject foreign key. Their
        # children are still removed by TrainingSession's database cascade.
        session.execute(delete(TrainingSession).where(TrainingSession.subject_id == subject_id))
        session.execute(delete(Mastery).where(Mastery.subject_id == subject_id))
        session.delete(subject)
    # Handlers acquire their job claim before their subject lock. Release the
    # subject transaction before removing claims so a live handler cannot
    # deadlock deletion while waiting for that same subject. Missing claims
    # fence off a delayed model response before it can write business data.
    with db_session() as session:
        for start in range(0, len(job_ids), 500):
            session.execute(delete(Job).where(Job.id.in_(job_ids[start:start + 500])))
    invalidate_cache(subject_id)
    process_pending_upload_cleanup()


@router.get("/subjects/{subject_id}/study-plan/chapters", response_model=list[ChapterOption])
def study_chapters(subject_id: str, q: str = Query("", max_length=120), offset: int = Query(0, ge=0, le=10_000_000)):
    with db_session() as session:
        return study_plan.chapter_options(session, subject_id, q, offset)


@router.put("/subjects/{subject_id}/study-plan", response_model=StudyPlanOut)
def save_study_goal(subject_id: str, payload: StudyGoalIn):
    with db_session() as session:
        return study_plan.save_goal(session, subject_id, payload)


@router.patch("/subjects/{subject_id}/study-plan/chapters/{chunk_id}", response_model=StudyPlanOut)
def change_study_chapter(subject_id: str, chunk_id: str, payload: StudyAction):
    with db_session() as session:
        return study_plan.update_chapter(session, subject_id, chunk_id, payload)


@router.get("/subjects/{subject_id}/knowledge-points", response_model=list[KnowledgePointOut])
def list_subject_knowledge_points(subject_id: str) -> list[dict]:
    with db_session() as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="学习空间不存在")
        mastery = {
            row.kp_id: float(row.score)
            for row in session.scalars(select(Mastery).where(Mastery.subject_id == subject_id))
        }
        counts = (
            select(
                ChunkKP.kp_id.label("kp_id"),
                func.count(func.distinct(MaterialChunk.id)).label("chunk_count"),
                func.count(func.distinct(Material.id)).label("material_count"),
            )
            .select_from(ChunkKP)
            .join(MaterialChunk, MaterialChunk.id == ChunkKP.chunk_id)
            .join(Material, Material.id == MaterialChunk.material_id)
            .where(Material.subject_id == subject_id)
            .group_by(ChunkKP.kp_id)
            .subquery()
        )
        rows = session.execute(
            select(
                KnowledgePoint,
                func.coalesce(counts.c.chunk_count, 0),
                func.coalesce(counts.c.material_count, 0),
            )
            .outerjoin(counts, counts.c.kp_id == KnowledgePoint.id)
            .where(KnowledgePoint.subject_id == subject_id)
            .order_by(KnowledgePoint.importance.desc())
        ).all()
        kp_list = []
        for kp, chunk_count, material_count in rows:
            kp_list.append(
                {
                    "id": kp.id,
                    "subject_id": kp.subject_id,
                    "name": kp.name,
                    "summary": kp.summary or "",
                    "importance": float(kp.importance or 0.5),
                    "mastery_score": mastery.get(kp.id),
                    "chunk_count": int(chunk_count),
                    "material_count": int(material_count),
                }
            )
        return kp_list


_ = Exam
