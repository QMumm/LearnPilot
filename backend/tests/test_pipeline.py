"""End-to-end API flow with the offline provider: import → exam → grade → train."""

from __future__ import annotations

import pytest

MATERIAL = """第一章 数据结构与线性表
线性表是由相同类型元素构成的有限序列，元素之间是一对一的线性关系。
线性表的顺序存储使用一块连续内存，随机访问的时间复杂度是 O(1)，但插入和删除需要移动元素。
线性表的链式存储通过指针连接节点，插入和删除只需要修改指针，时间复杂度是 O(1)。
线性表有两种常见实现，选择哪一种取决于访问模式与更新频率。
第二章 栈与队列
栈是一种后进先出的线性表，只允许在栈顶进行插入和删除操作，典型应用是函数调用栈。
队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头，典型应用是任务调度。
循环队列可以复用数组空间，避免假溢出问题，需要区分队空与队满的判定条件。
第三章 树与二叉树
二叉树每个节点最多有两个子节点，分为左子树和右子树。
二叉搜索树要求左子树所有节点小于根节点，右子树所有节点大于根节点。
二叉搜索树的查找、插入、删除的平均时间复杂度是 O(log n)，最坏情况退化为 O(n)。
"""

SPECS = [
    {"type": "single", "count": 2, "points": 5},
    {"type": "multiple", "count": 1, "points": 6},
    {"type": "truefalse", "count": 1, "points": 3},
    {"type": "fill", "count": 1, "points": 4},
    {"type": "short", "count": 1, "points": 8},
]

RESPONSE_BY_TYPE = {
    "single": {"value": "A"},
    "multiple": {"values": ["A", "B"]},
    "truefalse": {"value": True},
    "fill": {"blanks": ["线性表"]},
    "short": {"text": "线性表是一种一对一的线性结构，顺序存储支持随机访问，链式存储便于插入删除。"},
    "calc": {"text": "先确定数据规模，再比较 O(n) 与 O(log n) 的差别。"},
}


def _import_material(client, subject_id: str) -> dict:
    response = client.post(
        "/api/materials/paste",
        json={"subject_id": subject_id, "title": "数据结构讲义", "text": MATERIAL},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_full_learning_loop(client, subject_id) -> None:
    # ── 1. import ─────────────────────────────────────────
    material = _import_material(client, subject_id)
    assert material["status"] in {"ready", "extracting", "parsing"}

    detail = client.get(f"/api/materials/{material['id']}").json()
    assert detail["status"] == "ready", detail
    assert detail["chunk_count"] >= 1
    assert detail["kp_count"] >= 1
    assert detail["knowledge_points"], "应抽取到知识点"
    assert detail["chunks"][0]["text"]

    kp_names = [kp["name"] for kp in detail["knowledge_points"]]
    assert kp_names

    # ── 2. generate exam ──────────────────────────────────
    response = client.post(
        "/api/exams",
        json={
            "subject_id": subject_id,
            "title": "数据结构自测卷",
            "material_ids": [material["id"]],
            "specs": SPECS,
            "difficulty": "balanced",
            "time_limit_min": 30,
        },
    )
    assert response.status_code == 201, response.text
    exam = response.json()
    exam_id = exam["id"]

    exam_detail = client.get(f"/api/exams/{exam_id}").json()
    assert exam_detail["status"] == "ready", exam_detail.get("error")
    assert exam_detail["question_count"] == sum(spec["count"] for spec in SPECS)
    assert len(exam_detail["questions"]) == exam_detail["question_count"]
    types = [question["type"] for question in exam_detail["questions"]]
    assert set(types) <= {"single", "multiple", "truefalse", "fill", "short", "calc"}
    assert exam_detail["total_points"] > 0

    # answers must not leak before submitting
    assert all("answer" not in question for question in exam_detail["questions"])

    # ── 3. take the exam ──────────────────────────────────
    attempt_response = client.post(f"/api/exams/{exam_id}/attempts")
    assert attempt_response.status_code == 200
    attempt_id = attempt_response.json()["attempt"]["id"]

    for question in exam_detail["questions"]:
        payload = RESPONSE_BY_TYPE[question["type"]]
        saved = client.patch(
            f"/api/attempts/{attempt_id}/answers/{question['id']}", json={"response": payload}
        )
        assert saved.status_code == 200, saved.text

    assert client.get(f"/api/exams/{exam_id}/review").status_code == 409

    submitted = client.post(f"/api/attempts/{attempt_id}/submit")
    assert submitted.status_code == 200, submitted.text
    attempt_detail = client.get(f"/api/attempts/{attempt_id}").json()
    assert submitted.json()["status"] == "graded", attempt_detail["attempt"].get("grading_error")

    report = client.get(f"/api/attempts/{attempt_id}/report").json()
    assert report["attempt"]["status"] == "graded"
    assert len(report["questions"]) == exam_detail["question_count"]
    assert report["attempt"]["max_score"] > 0
    assert report["kp_breakdown"], "应产出知识点维度统计"
    assert report["advice"]

    review = client.get(f"/api/exams/{exam_id}/review")
    assert review.status_code == 200
    assert all(question.get("answer") for question in review.json()["questions"])

    # ── 4. diagnostics ────────────────────────────────────
    diagnostics = client.get(f"/api/diagnostics?subject_id={subject_id}")
    assert diagnostics.status_code == 200, diagnostics.text
    diag = diagnostics.json()
    assert diag["total_kp_count"] >= 1
    assert diag["measured_kp_count"] >= 1, diag
    assert diag["mastery"]
    assert diag["headline"]

    # ── 5. targeted training ──────────────────────────────
    training = client.post(
        "/api/training/sessions",
        json={
            "subject_id": subject_id,
            "source_attempt_id": attempt_id,
            "mode": "balanced",
            "item_count": 3,
        },
    )
    assert training.status_code == 201, training.text
    session = training.json()
    assert session["status"] == "active", session
    assert session["items"], "专项训练应包含训练单元"
    assert session["items"][0]["stage"] == "explain"
    session_id = session["id"]

    for item in session["items"]:
        if item["stage"] == "explain":
            response = {"read": True}
        else:
            response = RESPONSE_BY_TYPE.get(item["type"], {"text": "线性表与栈的区别在于操作位置"})
        answered = client.post(
            f"/api/training/sessions/{session_id}/items/{item['id']}/answer",
            json={"response": response},
        )
        assert answered.status_code == 200, answered.text

    final = client.get(f"/api/training/sessions/{session_id}").json()
    assert final["status"] == "completed", final["status"]
    assert final["summary"]["verdict"], final["summary"]
    assert final["progress"]["answered"] >= 1

    # ── 6. dashboard ──────────────────────────────────────
    stats = client.get("/api/stats/overview")
    assert stats.status_code == 200
    overview = stats.json()
    assert overview["material_count"] >= 1
    assert overview["kp_count"] >= 1
    assert overview["exam_count"] >= 1
    assert overview["provider_label"] == "离线模拟"


def test_exam_validation_rejects_empty_specs(client, subject_id) -> None:
    response = client.post(
        "/api/exams",
        json={"subject_id": subject_id, "specs": [{"type": "single", "count": 0}]},
    )
    assert response.status_code == 422


def test_material_upload_rejects_unknown_type(client, subject_id) -> None:
    response = client.post(
        "/api/materials",
        files={"files": ("malware.rar", b"binary", "application/octet-stream")},
        data={"subject_id": subject_id},
    )
    assert response.status_code == 400


@pytest.mark.parametrize(
    ("invalid_file", "status_code"),
    [
        (("unsupported.rar", b"binary", "application/octet-stream"), 400),
        (("empty.txt", b"", "text/plain"), 400),
        (("oversized.txt", b"x" * (10 * 1024 * 1024 + 1), "text/plain"), 413),
    ],
    ids=["unsupported-type", "empty-file", "size-limit"],
)
def test_material_upload_rejects_invalid_batch_without_partial_import(
    client, subject_id, invalid_file, status_code
) -> None:
    before_ids = {
        material["id"]
        for material in client.get(
            "/api/materials", params={"subject_id": subject_id}
        ).json()
    }
    response = client.post(
        "/api/materials",
        files=[
            ("files", ("valid.txt", b"valid sample material", "text/plain")),
            ("files", invalid_file),
        ],
        data={"subject_id": subject_id},
    )
    assert response.status_code == status_code, response.text

    after_ids = {
        material["id"]
        for material in client.get(
            "/api/materials", params={"subject_id": subject_id}
        ).json()
    }
    assert after_ids == before_ids


def test_upload_docx_and_reparse(client, subject_id, tmp_path) -> None:
    from docx import Document

    document = Document()
    document.add_heading("图的基本概念", level=1)
    document.add_paragraph("图由顶点集合和边集合构成，分为有向图和无向图。")
    document.add_paragraph("深度优先遍历使用栈，广度优先遍历使用队列。")
    document.add_paragraph("最小生成树可以用 Kruskal 算法或 Prim 算法求解。")
    path = tmp_path / "图论.docx"
    document.save(str(path))

    with path.open("rb") as handle:
        response = client.post(
            "/api/materials",
            files={
                "files": (
                    "图论.docx",
                    handle.read(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"subject_id": subject_id},
        )
    assert response.status_code == 201, response.text
    material = response.json()[0]
    assert material["source_type"] == "docx"

    detail = client.get(f"/api/materials/{material['id']}").json()
    assert detail["status"] == "ready", detail
    assert "深度优先" in "".join(chunk["text"] for chunk in detail["chunks"])

    reparsed = client.post(f"/api/materials/{material['id']}/reparse")
    assert reparsed.status_code == 200
    detail_again = client.get(f"/api/materials/{material['id']}").json()
    assert detail_again["status"] == "ready"


def test_settings_roundtrip(client) -> None:
    response = client.get("/api/settings")
    assert response.status_code == 200
    payload = response.json()
    assert payload["provider"] in {"auto", "mock"}
    assert payload["offline"] is True

    updated = client.put("/api/settings", json={"temperature": 0.5, "provider": "mock"})
    assert updated.status_code == 200
    assert updated.json()["temperature"] == 0.5
    assert updated.json()["provider"] == "mock"
    assert "离线" in updated.json()["notice"]

    test = client.post("/api/settings/test")
    assert test.status_code == 200
    assert test.json()["ok"] is True
