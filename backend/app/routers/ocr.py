"""Scan recognition, review and explicit promotion to the normal ingestion queue."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import delete, select, update

from ..config import get_settings
from ..constants import JOB_KIND_INGEST, MATERIAL_PENDING
from ..db import db_session
from ..job_context import stage_job
from ..models import Job, Material, OcrReview, OcrPreview
from ..services import jobs, ocr, ocr_engine
from ..services.retrieval import invalidate_cache


def _check_pilot(request: Request):
    if not ocr.allowed(getattr(request.state, "user", None)):
        raise HTTPException(403, "当前账号未开通扫描件识别")


router = APIRouter(prefix="/materials/{material_id}/ocr", dependencies=[Depends(_check_pilot)])


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1, strict=True)
    pages: list[Annotated[str, Field(max_length=ocr_engine.MAX_PAGE_CHARS)]] = Field(min_length=1, max_length=20)


class ConfirmIn(DraftIn):
    confirmed: StrictBool


def _material(session, material_id: str, *, lock: bool = False) -> Material:
    if lock:
        session.execute(update(Material).where(Material.id == material_id).values(updated_at=Material.updated_at))
    material = session.get(Material, material_id)
    if not material or material.source_type != "pdf":
        raise HTTPException(404, "PDF 资料不存在")
    if lock and (not ocr.eligible(material) or session.scalar(select(Job.id).where(
        Job.kind == JOB_KIND_INGEST, Job.ref_id == material_id, Job.status.in_(("queued", "running"))
    ).limit(1))):
        raise HTTPException(409, "仅支持解析结束且没有可用文字的 PDF，请刷新资料状态。")
    return material


def _payload(review: OcrReview | None) -> dict:
    return {"status": review.status if review else "available", "page_limit": ocr_engine.page_limit(),
            "revision": review.revision if review else 0, "error": review.error if review else "",
            "pages": review.pages_json if review and review.status == "draft" else []}


@router.get("")
def get_review(material_id: str):
    with db_session() as session:
        material = _material(session, material_id)
        row = session.get(OcrReview, material_id)
        if not row and not ocr.eligible(material):
            raise HTTPException(409, "当前资料无需识别")
        return _payload(row)


@router.post("", status_code=202)
def start_recognition(material_id: str):
    with ocr.ocr_queue.reserve(material_id), db_session() as session:
        _material(session, material_id, lock=True)
        row = session.get(OcrReview, material_id)
        if row and row.status != "failed":
            raise HTTPException(409, "已有识别任务或校对稿，请刷新后查看。")
        if not row:
            row = OcrReview(material_id=material_id)
            session.add(row)
        else:
            row.revision += 1
        row.status, row.error = "queued", ""
        session.flush()
        return _payload(row)


@router.get("/pages/{page}")
def get_preview(material_id: str, page: Annotated[int, Path(ge=1, le=20)]):
    with db_session() as session:
        image = session.get(OcrPreview, (material_id, page))
        if not image:
            raise HTTPException(404, "原页预览不存在或已完成校对")
        return Response(content=image.jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _edit(session, material_id: str, data: DraftIn, *, confirm: bool = False) -> OcrReview:
    row = session.get(OcrReview, material_id)
    if not row or row.status != "draft" or row.revision != data.revision:
        raise HTTPException(409, "校对稿已更新，请先复制本地修改，再刷新查看最新版本。")
    if len(row.pages_json) != len(data.pages) or any("\x00" in p for p in data.pages):
        raise HTTPException(422, "请按原页顺序提交全部页面，移除无效字符。")
    total = sum(len(text) for text in data.pages)
    if total > get_settings().document_max_chars:
        raise HTTPException(413, "校对稿超过文档文字上限")
    if confirm and sum(len(text.strip()) for text in data.pages) < 20:
        raise HTTPException(422, "校对稿至少需要 20 个字符，请补充正文后确认。")
    pages = [{**old, "text": text} for old, text in zip(row.pages_json, data.pages)]
    previews = 0 if confirm else row.size_bytes - ocr.text_bytes(row.pages_json)
    size = previews + ocr.text_bytes(pages)
    if size > row.size_bytes:
        try:
            ocr.check_storage(session, material_id, size)
        except ocr.OcrError as exc:
            raise HTTPException(413, str(exc)) from exc
    row.pages_json, row.size_bytes = pages, size
    row.revision += 1
    return row


@router.put("")
def save_review(material_id: str, data: DraftIn):
    with db_session() as session:
        _material(session, material_id, lock=True)
        return _payload(_edit(session, material_id, data))


@router.post("/confirm")
def confirm_review(material_id: str, data: ConfirmIn):
    if not data.confirmed:
        raise HTTPException(422, "请明确确认已核对识别稿")
    with db_session() as session:
        material = _material(session, material_id, lock=True)
        row = _edit(session, material_id, data, confirm=True)
        row.status = "confirmed"
        session.execute(delete(OcrPreview).where(OcrPreview.material_id == material_id))
        material.status, material.error = MATERIAL_PENDING, ""
        subject_id = material.subject_id
        stage_job(session, JOB_KIND_INGEST, material_id, resource_locked=True)
    invalidate_cache(subject_id)
    jobs.runner.dispatch_staged(JOB_KIND_INGEST, material_id)
    return _payload(row)
