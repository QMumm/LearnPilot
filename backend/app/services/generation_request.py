"""Resolve creation retries inside the existing subject write transaction."""

import hashlib
import json
from typing import Literal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import Exam, GenerationRequest, TrainingSession
from ..schemas import ExamCreate, TrainingCreate


def reserve_generation(session: Session, payload: ExamCreate | TrainingCreate,
                       kind: Literal["create_exam", "training_plan"]) -> tuple[GenerationRequest | None, str | None]:
    """Call under lock_learning_subject. Bind the new reference before the transaction commits."""
    if not payload.request_id:
        return None, None
    data = payload.model_dump(mode="json", exclude={"request_id"})
    # Older clients may still retry a training request issued before 0007.
    if isinstance(payload, TrainingCreate):
        for field in ("difficulty", "adaptive", "retest_answer_id"):
            if not data[field]:
                del data[field]
    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    existing = session.get(GenerationRequest, (payload.subject_id, kind, payload.request_id))
    if existing:
        if existing.fingerprint != fingerprint:
            raise HTTPException(409, "本次生成请求的内容已变化，请核对后重新发起")
        resource = session.get(Exam if kind == "create_exam" else TrainingSession, existing.ref_id)
        if resource is None or resource.subject_id != payload.subject_id:
            raise HTTPException(409, "上次生成的记录已删除，如需重新生成请再次确认")
        return None, existing.ref_id
    # Attach only after the new resource and job have been flushed.
    return GenerationRequest(subject_id=payload.subject_id, kind=kind,
                             request_id=payload.request_id, fingerprint=fingerprint), None
