"""Material import, listing and reparsing."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import delete, func, select, update

from ..config import get_upload_dir, get_settings
from ..constants import JOB_KIND_INGEST, MATERIAL_PENDING
from ..db import db_session
from ..job_context import stage_job
from ..mastery_safety import lock_learning_subject
from ..models import Job, Material, OcrReview, Subject, utcnow
from ..public_errors import public_error_message
from ..parsers import UnsupportedDocument, detect_source_type
from ..schemas import MaterialDetail, MaterialOut, MaterialUpdate, PasteMaterialIn
from ..serializers import material_detail, material_out
from ..services import jobs, ocr
from ..services.retrieval import invalidate_cache
from ..services.upload_cleanup import pending_upload_bytes, process_pending_upload_cleanup, stage_upload_cleanup

router = APIRouter()


def _check_storage_quota(session, incoming: int) -> None:
    settings = get_settings()
    if settings.auth_enabled:
        used = (session.scalar(select(func.coalesce(func.sum(Material.size_bytes), 0))) or 0) + pending_upload_bytes(session)
        if used + incoming > settings.upload_total_mb * 1024 * 1024:
            raise HTTPException(413, detail=f"账号资料容量超过 {settings.upload_total_mb}MB 上限")


def _validate_uploads(
    files: list[UploadFile], settings
) -> list[tuple[UploadFile, str, str]]:
    """Validate every file before the endpoint creates any material records."""
    validated: list[tuple[UploadFile, str, str]] = []
    try:
        if settings.auth_enabled and len(files) > settings.max_upload_files:
            raise HTTPException(413, detail=f"每次最多上传 {settings.max_upload_files} 个文件")
        for upload in files:
            filename = upload.filename or "未命名文件"
            try:
                source_type = detect_source_type(filename)
            except UnsupportedDocument as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            # FastAPI's multipart uploads are seekable spooled files. Checking
            # their length here avoids consuming them or loading them into RAM.
            upload.file.seek(0, 2)
            size = upload.file.tell()
            upload.file.seek(0)
            if size > settings.upload_max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"文件超过 {settings.upload_max_mb}MB 上限：{filename}",
                )
            if size == 0:
                raise HTTPException(status_code=400, detail=f"文件为空：{filename}")
            validated.append((upload, filename, source_type))
    except Exception:
        for upload in files:
            upload.file.close()
        raise
    return validated


def _job_payload(material_id: str) -> dict | None:
    job = jobs.runner.latest_for(JOB_KIND_INGEST, material_id)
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
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


@router.get("/materials", response_model=list[MaterialOut])
def list_materials(request: Request, subject_id: str | None = None) -> list[dict]:
    with db_session() as session:
        query = select(Material).order_by(Material.created_at.desc())
        if subject_id:
            query = query.where(Material.subject_id == subject_id)
        if not ocr.allowed(getattr(request.state, "user", None)):
            return [material_out(material) for material in session.scalars(query)]
        query = query.add_columns(OcrReview.status).outerjoin(OcrReview)
        return [dict(material_out(row), ocr_status=status or ("available" if ocr.eligible(row) else None))
                for row, status in session.execute(query)]


@router.post("/materials", response_model=list[MaterialOut], status_code=201)
def upload_materials(
    files: list[UploadFile] = File(...),
    subject_id: str = Form(...),
) -> list[dict]:
    settings = get_settings()
    upload_dir = get_upload_dir()
    created: list[dict] = []
    with db_session() as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            for upload in files:
                upload.file.close()
            raise HTTPException(status_code=404, detail="学习空间不存在")

    validated = _validate_uploads(files, settings)
    targets: list[Path] = []
    material_ids: list[str] = []
    try:
        # Lock once and publish the entire batch in one transaction. A rejected
        # quota must never leave a partly imported batch that users retry twice.
        with db_session() as session:
            try:
                lock_learning_subject(session, subject_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail="学习空间不存在") from exc
            total_size = 0
            for upload, _filename, _source_type in validated:
                upload.file.seek(0, 2)
                total_size += upload.file.tell()
                upload.file.seek(0)
            _check_storage_quota(session, total_size)
            if settings.auth_enabled:
                active = session.scalar(select(func.count(Job.id)).where(Job.status.in_(("queued", "running")))) or 0
                if active + len(validated) > settings.max_active_jobs_per_account:
                    raise HTTPException(429, detail="本批文件超过后台任务可用名额，请减少文件或等待任务完成", headers={"Retry-After": "30"})
            upload_dir.mkdir(parents=True, exist_ok=True)
            for upload, filename, source_type in validated:
                raw_name = Path(filename).name or "未命名文件"
                orig_ext = Path(raw_name).suffix
                if len(raw_name) > 200 and orig_ext and len(orig_ext) <= 16:
                    safe_filename = f"{Path(raw_name).stem[: 200 - len(orig_ext)]}{orig_ext}"
                else:
                    safe_filename = raw_name[:200]
                material_id = uuid4().hex
                target = upload_dir / f"{material_id}.{source_type}"
                targets.append(target)
                material_ids.append(material_id)
                size = 0
                with target.open("wb") as handle:
                    while True:
                        block = upload.file.read(1024 * 1024)
                        if not block:
                            break
                        size += len(block)
                        if size > settings.upload_max_bytes:
                            raise HTTPException(
                                status_code=413,
                                detail=f"文件超过 {settings.upload_max_mb}MB 上限：{safe_filename}",
                            )
                        handle.write(block)
                if size == 0:
                    raise HTTPException(status_code=400, detail=f"文件为空：{safe_filename}")
                material = Material(
                    id=material_id, subject_id=subject_id,
                    title=Path(safe_filename).stem[:200] or "未命名资料",
                    source_type=source_type, filename=safe_filename,
                    mime=upload.content_type or "", status=MATERIAL_PENDING,
                    stored_path=str(target), size_bytes=size,
                    created_at=utcnow(), updated_at=utcnow(),
                )
                session.add(material)
                session.flush()
                stage_job(session, JOB_KIND_INGEST, material_id)
    except BaseException:
        for target in targets:
            target.unlink(missing_ok=True)
        raise
    finally:
        for upload, _filename, _source_type in validated:
            upload.file.close()

    for material_id in material_ids:
        jobs.runner.dispatch_staged(JOB_KIND_INGEST, material_id)
    invalidate_cache(subject_id)
    with db_session() as session:
        for material_id in material_ids:
            row = session.get(Material, material_id)
            if row is None:
                raise HTTPException(status_code=404, detail="资料不存在")
            created.append(material_out(row))

    return created


@router.post("/materials/paste", response_model=MaterialOut, status_code=201)
def create_paste_material(payload: PasteMaterialIn) -> dict:
    settings = get_settings()
    upload_dir = get_upload_dir()
    text = payload.text.strip()
    if len(text) < 20:
        raise HTTPException(status_code=400, detail="文本太短，至少需要 20 个字符")
    encoded = text.encode("utf-8")
    if len(encoded) > settings.upload_max_bytes:
        raise HTTPException(status_code=413, detail=f"粘贴文本超过 {settings.upload_max_mb}MB 上限")
    material_id = uuid4().hex
    target = upload_dir / f"{material_id}.txt"
    try:
        upload_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
        with db_session() as session:
            try:
                lock_learning_subject(session, payload.subject_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail="学习空间不存在") from exc
            _check_storage_quota(session, len(encoded))
            material = Material(
                id=material_id,
                subject_id=payload.subject_id,
                title=payload.title.strip()[:200],
                source_type="paste",
                filename="粘贴文本.txt",
                mime="text/plain",
                status=MATERIAL_PENDING,
                size_bytes=len(encoded),
                stored_path=str(target),
            )
            session.add(material)
            session.flush()
            stage_job(session, JOB_KIND_INGEST, material_id)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    jobs.runner.dispatch_staged(JOB_KIND_INGEST, material_id)
    invalidate_cache(payload.subject_id)
    with db_session() as session:
        row = session.get(Material, material_id)
        if row is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        return material_out(row)


@router.get("/materials/{material_id}", response_model=MaterialDetail)
def get_material(material_id: str, request: Request) -> dict:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        result = material_detail(session, material, _job_payload(material_id))
        if material.source_type == "pdf" and ocr.allowed(getattr(request.state, "user", None)):
            status = session.scalar(select(OcrReview.status).where(OcrReview.material_id == material_id))
            result["ocr_status"] = status or ("available" if ocr.eligible(material) else None)
        return result


@router.patch("/materials/{material_id}", response_model=MaterialOut)
def update_material(material_id: str, payload: MaterialUpdate) -> dict:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        material.title = payload.title.strip()[:200]
        material.updated_at = utcnow()
        session.add(material)
        session.flush()
        subject_id = material.subject_id
        result = material_out(material)
    invalidate_cache(subject_id)
    return result


@router.delete("/materials/{material_id}", status_code=204)
def delete_material(material_id: str) -> None:
    job_ids: list[str] = []
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        subject_id = material.subject_id
        try:
            lock_learning_subject(session, subject_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="资料不存在") from exc
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        stage_upload_cleanup(session, material)
        job_ids = list(
            session.scalars(
                select(Job.id).where(Job.kind == JOB_KIND_INGEST, Job.ref_id == material_id)
            )
        )
        session.delete(material)
    with db_session() as session:
        for start in range(0, len(job_ids), 500):
            session.execute(delete(Job).where(Job.id.in_(job_ids[start : start + 500])))
    invalidate_cache(subject_id)
    process_pending_upload_cleanup()


@router.post("/materials/{material_id}/reparse", response_model=MaterialOut)
def reparse_material(material_id: str) -> dict:
    with db_session() as session:
        session.execute(update(Material).where(Material.id == material_id).values(status=Material.status))
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        active = session.scalar(select(Job.id).where(
            Job.kind == JOB_KIND_INGEST, Job.ref_id == material_id,
            Job.status.in_(("queued", "running")),
        ).limit(1))
        if active is not None:
            raise HTTPException(status_code=409, detail="资料仍在处理中，请等待本次任务结束")
        material.status = MATERIAL_PENDING
        material.error = ""
        material.extraction_report_json = None
        session.add(material)
        subject_id = material.subject_id
        stage_job(session, JOB_KIND_INGEST, material_id)
    jobs.runner.dispatch_staged(JOB_KIND_INGEST, material_id)
    invalidate_cache(subject_id)
    with db_session() as session:
        row = session.get(Material, material_id)
        if row is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        return material_out(row)
