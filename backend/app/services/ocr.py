"""Bounded, single-consumer OCR pilot independent of the grading/generation pool."""

from contextlib import contextmanager
import json
import logging
from pathlib import Path
import queue
import threading

from fastapi import HTTPException
from sqlalchemy import func, select, update

from ..config import get_settings, get_upload_dir
from ..db import db_session
from ..models import Material, OcrPreview, OcrReview
from ..tenancy import current_namespace, tenant_scope
from . import ocr_engine
from .ocr_engine import OcrError

logger = logging.getLogger("learnpilot.ocr")
INTERRUPTED = "识别因服务重启中断，请重新识别。"
NO_TEXT = "文档中没有可用的文字内容（可能是扫描件或空文件）"


def allowed(user: dict | None) -> bool:
    settings = get_settings()
    if not settings.ocr_enabled:
        return False
    name = (user or {}).get("username") if settings.auth_enabled else "local"
    return bool(name and name in {s.strip().lower() for s in settings.ocr_accounts.split(",")})


def eligible(material: Material) -> bool:
    return (material.source_type == "pdf" and material.status == "failed"
            and not material.chunk_count and material.error == NO_TEXT)


def recover_interrupted() -> None:
    # Called once per namespace during single-process startup, before accepting traffic.
    with db_session() as session:
        session.execute(update(OcrReview).where(OcrReview.status.in_(("queued", "running")))
                        .values(status="failed", error=INTERRUPTED))


def text_bytes(pages: list) -> int:
    return len(json.dumps(pages).encode("utf-8"))


def check_storage(session, material_id: str, size: int) -> None:
    used = session.scalar(select(func.sum(OcrReview.size_bytes)).where(OcrReview.material_id != material_id)) or 0
    if used + size > get_settings().ocr_storage_mb * 1024 * 1024:
        raise OcrError("识别空间不足，请先确认其他草稿释放预览图，或拆分 PDF。")


def _source(material_id: str) -> Path:
    with db_session() as session:
        result = session.execute(update(OcrReview).where(
            OcrReview.material_id == material_id, OcrReview.status == "queued").values(status="running"))
        material = session.get(Material, material_id)
        if not result.rowcount or material is None or not eligible(material):
            raise OcrError("资料状态已变化，请刷新后重试。")
        root = get_upload_dir().absolute()
        target = root / f"{material.id}.pdf"
        if (Path(material.stored_path).absolute() != target or target.resolve().parent != root
                or target.is_symlink() or not target.is_file() or target.stat().st_size > get_settings().upload_max_bytes):
            raise OcrError("原始 PDF 不可用或超出大小限制，请重新上传。")
        return target


def _process(material_id: str, stop: threading.Event) -> int:
    path = _source(material_id)
    previews, pages = [], []
    total, size, chars = 1, 0, 0
    while len(pages) < total:
        if stop.is_set():
            raise OcrError(INTERRUPTED)
        page = len(pages) + 1
        total, image, draft = ocr_engine.read_page(path, page)
        size += len(image)
        previews.append(OcrPreview(material_id=material_id, page=page, jpeg=image))
        pages.append(draft)
        chars += len(draft["text"])
        if size > get_settings().ocr_storage_mb * 1024 * 1024:
            raise OcrError("原页预览超出识别空间，请拆分 PDF。")
        if chars > get_settings().document_max_chars:
            raise OcrError("识别文字超出文档上限，请拆分 PDF。")
        with db_session() as session:
            if session.scalar(select(OcrReview.status).where(OcrReview.material_id == material_id)) != "running":
                return 0  # Deleted while rendering.
    size += text_bytes(pages)
    with db_session() as session:
        changed = session.execute(update(OcrReview).where(
            OcrReview.material_id == material_id, OcrReview.status == "running"
        ).values(status="draft", pages_json=pages, size_bytes=size))
        if not changed.rowcount:
            return 0
        check_storage(session, material_id, size)
        session.add_all(previews)
    return len(pages)


class OcrQueue:
    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._items = queue.Queue()
        self._accounts = set()
        self._pages = self._failed = self._rejected = 0

    def start(self):
        if not get_settings().ocr_enabled or (self._thread and self._thread.is_alive()):
            return
        # A previous lifespan may have stopped with queued notifications. Startup
        # has already marked those database rows interrupted, so discard the stale keys.
        self._items = queue.Queue()
        self._accounts.clear()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="learnpilot-ocr", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    def snapshot(self) -> dict:
        with self._lock:
            return {"enabled": get_settings().ocr_enabled, "alive": bool(self._thread and self._thread.is_alive()),
                    "outstanding": len(self._accounts), "limit": get_settings().ocr_queue_limit,
                    "pages": self._pages, "failed": self._failed, "rejected": self._rejected}

    @contextmanager
    def reserve(self, material_id: str):
        """Reserve before DB work. Never hold the queue mutex over a database wait."""
        namespace = current_namespace()
        with self._lock:
            if self._stop.is_set() or not self._thread or not self._thread.is_alive():
                raise HTTPException(503, "识别服务暂不可用")
            if namespace in self._accounts or len(self._accounts) >= get_settings().ocr_queue_limit:
                self._rejected += 1
                raise HTTPException(429, "识别队列繁忙，每个账号同时只能处理一份资料。", headers={"Retry-After": "10"})
            self._accounts.add(namespace)
        try:
            yield
        except BaseException:
            with self._lock:
                self._accounts.remove(namespace)
            raise
        self._items.put((namespace, material_id))

    def _run(self):
        while not self._stop.is_set():
            try:
                namespace, material_id = self._items.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                with tenant_scope(namespace):
                    try:
                        pages = _process(material_id, self._stop)
                    except Exception as exc:
                        message = str(exc) if isinstance(exc, OcrError) else "扫描件识别失败，请重试或联系管理员。"
                        if not isinstance(exc, OcrError):
                            logger.warning("OCR failed (%s)", type(exc).__name__)
                        with self._lock:
                            self._failed += 1
                        with db_session() as session:
                            session.execute(update(OcrReview).where(OcrReview.material_id == material_id,
                                OcrReview.status.in_(("queued", "running"))).values(status="failed", error=message))
                    else:
                        with self._lock:
                            self._pages += pages
            except Exception:
                logger.error("Could not record OCR failure")
            finally:
                with self._lock:
                    self._accounts.remove(namespace)
                self._items.task_done()


ocr_queue = OcrQueue()
