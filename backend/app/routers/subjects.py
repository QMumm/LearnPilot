"""Study spaces (subjects)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select

from ..db import db_session
from ..models import Exam, KnowledgePoint, Material, Subject
from ..schemas import SubjectCreate, SubjectOut
from ..serializers import subject_out
from ..services.retrieval import invalidate_cache

router = APIRouter()


@router.get("/subjects", response_model=list[SubjectOut])
def list_subjects() -> list[dict]:
    with db_session() as session:
        subjects = list(session.scalars(select(Subject).order_by(Subject.created_at)))
        return [subject_out(session, subject) for subject in subjects]


@router.post("/subjects", response_model=SubjectOut, status_code=201)
def create_subject(payload: SubjectCreate) -> dict:
    name = payload.name.strip()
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


@router.delete("/subjects/{subject_id}", status_code=204)
def delete_subject(subject_id: str) -> None:
    with db_session() as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="学习空间不存在")
        remaining = session.scalar(select(func.count(Subject.id)))
        if (remaining or 0) <= 1:
            raise HTTPException(status_code=409, detail="至少需要保留一个学习空间")
        session.delete(subject)
    invalidate_cache(subject_id)


@router.get("/subjects/{subject_id}/knowledge-points")
def list_subject_knowledge_points(subject_id: str) -> list[dict]:
    from ..models import Mastery

    with db_session() as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="学习空间不存在")
        mastery = {
            row.kp_id: float(row.score)
            for row in session.scalars(select(Mastery).where(Mastery.subject_id == subject_id))
        }
        rows = session.execute(
            select(KnowledgePoint, func.count(Material.id))
            .outerjoin(Material, Material.subject_id == subject_id)
            .where(KnowledgePoint.subject_id == subject_id)
            .group_by(KnowledgePoint.id)
            .order_by(KnowledgePoint.importance.desc())
        ).all()
        kp_list = []
        for kp, _count in rows:
            kp_list.append(
                {
                    "id": kp.id,
                    "subject_id": kp.subject_id,
                    "name": kp.name,
                    "summary": kp.summary or "",
                    "importance": float(kp.importance or 0.5),
                    "mastery_score": mastery.get(kp.id),
                    "chunk_count": 0,
                    "material_count": int(_count or 0),
                }
            )
        return kp_list


_ = Exam
