"""Exercise the independent worker, private draft boundary and real PDF renderer."""

from io import BytesIO
import os
import subprocess
import threading
import time

from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFont
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import db_session
from app.models import Job, OcrPreview, OcrReview
from app.services import ocr, ocr_engine
from app.tenancy import tenant_scope


def _scan(pages=1):
    pdf = BytesIO()
    images = []
    for page in range(pages):
        image = Image.new("RGB", (1400, 360), "white")
        draw = ImageDraw.Draw(image)
        draw.text((55, 80), f"Review study plan 2026 page {page + 1}", font=ImageFont.load_default(size=68), fill="black")
        images.append(image)
    images[0].save(pdf, "PDF", save_all=True, append_images=images[1:], resolution=180)
    return pdf.getvalue()


def _upload(client, subject_id, pages=1):
    result = client.post("/api/materials", files={"files": ("scan.pdf", _scan(pages), "application/pdf")},
                         data={"subject_id": subject_id})
    assert result.status_code == 201, result.text
    material = result.json()[0]
    assert material["status"] == "failed" and material["error"] == ocr.NO_TEXT
    return "/api/materials/" + material["id"]


@pytest.fixture
def pilot(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ocr_enabled", True)
    monkeypatch.setattr(settings, "ocr_accounts", "local")
    worker = ocr.OcrQueue()
    monkeypatch.setattr(ocr, "ocr_queue", worker)
    worker.start()
    yield worker
    worker.stop()


def _wait(client, url, status="draft"):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        row = client.get(url).json()
        if row["status"] not in {"queued", "running"}:
            assert row["status"] == status, row
            return row
        time.sleep(0.05)
    pytest.fail("OCR job did not finish")


def _draft(page=1):
    return {"text": f"草稿机密词 {page}", "confidence": 48, "low_confidence": True, "elapsed_ms": 42}


def test_real_renderer_draft_is_not_used_until_confirmed(client, subject_id, pilot, monkeypatch):
    monkeypatch.setattr(ocr_engine, "recognize", lambda image, timeout: _draft())
    base = _upload(client, subject_id, 2)
    url = base + "/ocr"
    assert client.get(base).json()["ocr_status"] == "available"
    assert client.post(url).status_code == 202
    draft = _wait(client, url)
    assert len(draft["pages"]) == 2 and draft["pages"][0]["low_confidence"]
    assert pilot.snapshot()["pages"] == 2
    preview = client.get(url + "/pages/2")
    assert preview.headers["cache-control"] == "no-store"
    assert preview.headers["content-type"] == "image/jpeg"
    assert max(Image.open(BytesIO(preview.content)).size) <= 2400
    assert client.get(url + "/pages/3").status_code == 404
    assert client.post(url).status_code == 409
    assert "草稿机密词" not in client.get(base).text
    assert client.get(base).json()["chunks"] == []
    assert client.post(base + "/reparse").json()["status"] == "failed"
    job = client.get(base).json()["job"]
    assert client.post(f"/api/jobs/{job['id']}/retry").json()["status"] == "failed"
    assert client.get(base).json()["chunks"] == []
    data = {"revision": draft["revision"], "pages": ["第一部分讲述信道复用与分组交换的基本原理和应用。", "第二部分是数字信号的编码方式。"]}
    assert client.put(url, json={**data, "pages": ["漏页"]}).status_code == 422
    assert client.put(url, json={**data, "pages": ["过" * 12001, ""]}).status_code == 422
    assert client.put(url, json=data).json()["revision"] == 2
    assert client.put(url, json=data).status_code == 409
    confirm = url + "/confirm"
    assert client.post(confirm, json={**data, "confirmed": True}).status_code == 409
    data["revision"] = 2
    for missing in ({}, {"confirmed": False}, {"confirmed": "true"}, {"confirmed": True, "pages": ["", " "]}):
        assert client.post(confirm, json={**data, **missing}).status_code == 422
    assert client.get(url).json()["pages"][0]["text"] == data["pages"][0]
    assert client.get(base).json()["status"] == "failed"
    data["confirmed"] = True
    assert client.post(confirm, json=data).json()["status"] == "confirmed"
    assert client.post(confirm, json=data).status_code == 409
    assert client.get(url + "/pages/1").status_code == 404
    assert client.get(url).json()["pages"] == []
    for _ in range(2):
        result = client.get(base).json()
        assert result["status"] == "ready", result
        assert [c["text"] for c in result["chunks"]] == data["pages"]
        assert result["chunks"][1]["heading"] == "第 2 页 · 已校对"
        assert client.post(base + "/reparse").status_code == 200
    assert client.delete(base).status_code == 204
    assert client.get(url).status_code == 404


def test_allowlist_and_disabled_feature(client, subject_id, monkeypatch):
    base = _upload(client, subject_id)
    settings = get_settings()
    for enabled, names in ((False, "local"), (True, ""), (True, "someone, local2")):
        monkeypatch.setattr(settings, "ocr_enabled", enabled)
        monkeypatch.setattr(settings, "ocr_accounts", names)
        assert client.get(base).json()["ocr_status"] is None
        assert client.get(base + "/ocr").status_code == 403
        assert client.get(base + "/ocr/pages/1").status_code == 403
        assert client.post(base + "/ocr").status_code == 403
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert not ocr.allowed(None) and not ocr.allowed({"username": "some"})
    assert ocr.allowed({"username": "someone"})


def test_ocr_capacity_does_not_consume_learning_jobs(client, subject_id, pilot, monkeypatch):
    base = _upload(client, subject_id)
    other = _upload(client, subject_id)
    entered, release = threading.Event(), threading.Event()

    def blocked(*args):
        entered.set()
        assert release.wait(10)
        return 1, b"test", _draft()

    monkeypatch.setattr(ocr_engine, "read_page", blocked)
    try:
        assert client.post(base + "/ocr").status_code == 202
        assert entered.wait(3)
        assert client.post(other + "/ocr").status_code == 429
        monkeypatch.setattr(get_settings(), "ocr_queue_limit", 1)
        with tenant_scope("a" * 32), pytest.raises(HTTPException) as exc:
            with pilot.reserve("different"):
                pytest.fail("queue exceeded global limit")
        assert exc.value.status_code == 429
        assert pilot.snapshot()["rejected"] == 2
        with db_session() as session:
            assert not session.scalar(select(Job.id).where(Job.ref_id == base.split("/")[-1], Job.status.in_(("queued", "running"))))
        paste = client.post("/api/materials/paste", json={"subject_id": subject_id, "title": "并行导入", "text": "并行处理数据通信的内容。" * 5})
        assert paste.json()["status"] == "ready"
        assert client.delete(base).status_code == 204
    finally:
        release.set()
    pilot._items.join()
    with db_session() as session:
        assert not session.get(OcrReview, base.split("/")[-1])
        assert not session.get(OcrPreview, (base.split("/")[-1], 1))


def test_budget_and_failure_recovery(client, subject_id, pilot, monkeypatch):
    base = _upload(client, subject_id, 2)
    url = base + "/ocr"
    monkeypatch.setattr(get_settings(), "ocr_max_pages", 1)
    assert client.post(url).status_code == 202
    assert "最多支持 1 页" in _wait(client, url, "failed")["error"]
    monkeypatch.setattr(get_settings(), "ocr_storage_mb", 1)
    monkeypatch.setattr(ocr_engine, "read_page", lambda *a: (1, b"x" * 1048576, _draft()))
    assert client.post(url).status_code == 202
    assert "空间" in _wait(client, url, "failed")["error"]
    assert client.get(url + "/pages/1").status_code == 404
    monkeypatch.setattr(ocr_engine, "read_page", lambda *a: (1, b"jpeg", _draft()))
    assert client.post(url).status_code == 202
    assert _wait(client, url)["revision"] == 3
    interrupted = _upload(client, subject_id).split("/")[-1]
    with db_session() as session:
        session.add(OcrReview(material_id=interrupted, status="running"))
    ocr.recover_interrupted()
    assert client.get(f"/api/materials/{interrupted}/ocr").json()["error"] == ocr.INTERRUPTED
    assert client.get(url).json()["status"] == "draft"
    assert client.delete(base).status_code == 204
    assert client.get(url + "/pages/1").status_code == 404


def test_parse_tsv_flags_unreliable_and_blank_pages():
    header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    line = "5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t"
    assert ocr_engine.parse_tsv(header.encode())["confidence"] is None
    assert ocr_engine.parse_tsv((header + line + "98\t中文\n" + line + "64\t复习").encode()) == {
        "low_confidence": True, "text": "中文复习", "confidence": 81, "check_symbols": False}
    assert ocr_engine.parse_tsv((header + line + "98\t2+3").encode())["check_symbols"]
    assert not ocr_engine.parse_tsv((header + line + "78\tgood").encode())["low_confidence"]
    with pytest.raises(ocr.OcrError):
        ocr_engine.parse_tsv(b"unavailable")


def test_timeout_message_contains_no_source(monkeypatch, tmp_path):
    def timeout(*args):
        raise subprocess.TimeoutExpired("sensitive path", 1)
    monkeypatch.setattr(ocr_engine, "render_page", timeout)
    with pytest.raises(ocr.OcrError, match="第 2 页") as exc:
        ocr_engine.read_page(tmp_path / "private.pdf", 2)
    assert "sensitive" not in str(exc.value)


@pytest.mark.skipif(os.getenv("TEST_TESSERACT") != "1", reason="requires local chi_sim and eng language packs")
def test_tesseract_real_scan(client, subject_id, pilot):
    url = _upload(client, subject_id) + "/ocr"
    assert client.post(url).status_code == 202
    page = _wait(client, url)["pages"][0]
    assert "2026" in page["text"] and page["elapsed_ms"] > 0
