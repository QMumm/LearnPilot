"""Material import, listing and reparsing."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from sqlalchemy import select

from ..config import UPLOAD_DIR, get_settings
from ..constants import JOB_KIND_INGEST, MATERIAL_PENDING
from ..db import db_session
from ..models import Material, Subject, utcnow
from ..parsers import UnsupportedDocument, detect_source_type
from ..schemas import MaterialDetail, MaterialOut, PasteMaterialIn
from ..serializers import material_detail, material_out
from ..services import jobs
from ..services.retrieval import invalidate_cache

router = APIRouter()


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
        "error": job.error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


@router.get("/materials", response_model=list[MaterialOut])
def list_materials(subject_id: str | None = None) -> list[dict]:
    with db_session() as session:
        query = select(Material).order_by(Material.created_at.desc())
        if subject_id:
            query = query.where(Material.subject_id == subject_id)
        return [material_out(material) for material in session.scalars(query)]


@router.post("/materials", response_model=list[MaterialOut], status_code=201)
def upload_materials(
    files: list[UploadFile] = File(...),
    subject_id: str = Form(...),
) -> list[dict]:
    settings = get_settings()
    created: list[dict] = []
    with db_session() as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="学习空间不存在")

    for upload in files:
        filename = upload.filename or "未命名文件"
        try:
            source_type = detect_source_type(filename)
        except UnsupportedDocument as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with db_session() as session:
            material = Material(
                subject_id=subject_id,
                title=Path(filename).stem[:200] or "未命名资料",
                source_type=source_type,
                filename=filename[:200],
                mime=upload.content_type or "",
                status=MATERIAL_PENDING,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            session.add(material)
            session.flush()
            material_id = material.id

        suffix = Path(filename).suffix.lower() or ".bin"
        target = UPLOAD_DIR / f"{material_id}{suffix}"
        size = 0
        try:
            with target.open("wb") as handle:
                while True:
                    block = upload.file.read(1024 * 1024)
                    if not block:
                        break
                    size += len(block)
                    if size > settings.upload_max_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"文件超过 {settings.upload_max_mb}MB 上限：{filename}",
                        )
                    handle.write(block)
        except HTTPException:
            target.unlink(missing_ok=True)
            with db_session() as session:
                row = session.get(Material, material_id)
                if row is not None:
                    session.delete(row)
            raise
        finally:
            upload.file.close()

        if size == 0:
            target.unlink(missing_ok=True)
            with db_session() as session:
                row = session.get(Material, material_id)
                if row is not None:
                    session.delete(row)
            raise HTTPException(status_code=400, detail=f"文件为空：{filename}")

        with db_session() as session:
            row = session.get(Material, material_id)
            assert row is not None
            row.stored_path = str(target)
            row.size_bytes = size
            session.add(row)

        jobs.runner.enqueue(JOB_KIND_INGEST, material_id)
        invalidate_cache(subject_id)
        with db_session() as session:
            row = session.get(Material, material_id)
            assert row is not None
            created.append(material_out(row))

    return created


@router.post("/materials/paste", response_model=MaterialOut, status_code=201)
def create_paste_material(payload: PasteMaterialIn) -> dict:
    text = payload.text.strip()
    if len(text) < 20:
        raise HTTPException(status_code=400, detail="文本太短，至少需要 20 个字符")
    with db_session() as session:
        subject = session.get(Subject, payload.subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="学习空间不存在")
        material = Material(
            subject_id=payload.subject_id,
            title=payload.title.strip()[:200],
            source_type="paste",
            filename="粘贴文本.txt",
            mime="text/plain",
            status=MATERIAL_PENDING,
            size_bytes=len(text.encode("utf-8")),
        )
        session.add(material)
        session.flush()
        material_id = material.id
        target = UPLOAD_DIR / f"{material_id}.txt"
        target.write_text(text, encoding="utf-8")
        material.stored_path = str(target)
        session.add(material)
        material_id = material.id

    jobs.runner.enqueue(JOB_KIND_INGEST, material_id)
    invalidate_cache(payload.subject_id)
    with db_session() as session:
        row = session.get(Material, material_id)
        assert row is not None
        return material_out(row)


@router.get("/materials/{material_id}", response_model=MaterialDetail)
def get_material(material_id: str) -> dict:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        return material_detail(session, material, _job_payload(material_id))


@router.delete("/materials/{material_id}", status_code=204)
def delete_material(material_id: str) -> None:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        subject_id = material.subject_id
        stored = material.stored_path
        session.delete(material)
    if stored:
        Path(stored).unlink(missing_ok=True)
    invalidate_cache(subject_id)


@router.post("/materials/{material_id}/reparse", response_model=MaterialOut)
def reparse_material(material_id: str) -> dict:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        material.status = MATERIAL_PENDING
        material.error = ""
        session.add(material)
        subject_id = material.subject_id
    jobs.runner.enqueue(JOB_KIND_INGEST, material_id)
    invalidate_cache(subject_id)
    with db_session() as session:
        row = session.get(Material, material_id)
        assert row is not None
        return material_out(row)
