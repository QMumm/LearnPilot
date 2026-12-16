"""Saved model temperature reaches each real learning workflow request."""

from uuid import uuid4

import pytest

from app.services import settings_service
from app.services.llm.contracts import KPExtraction
from app.services.llm.mock import MockProvider
from app.services.llm.service import llm_service


MATERIAL = """第一章 线性表
线性表是由相同类型元素构成的有限序列，元素之间是一对一的线性关系。
线性表的顺序存储使用一块连续内存，随机访问的时间复杂度是 O(1)，插入和删除需要移动元素。
线性表的链式存储通过指针连接节点，插入和删除只需要修改指针。
第二章 栈与队列
栈是一种后进先出的线性表，只允许在栈顶进行插入和删除操作，典型应用是函数调用栈。
队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头，典型应用是任务调度。
循环队列可以复用数组空间，避免假溢出问题，需要区分队空与队满的判定条件。
第三章 二叉树
二叉树每个节点最多有两个子节点，分为左子树和右子树。
二叉搜索树要求左子树所有节点小于根节点，右子树所有节点大于根节点。
"""


@pytest.mark.parametrize("temperature", [0.0, 0.8], ids=["zero", "nonzero"])
def test_saved_temperature_applies_to_the_full_learning_loop(client, monkeypatch, temperature):
    # Do not modify persisted settings shared by the other tests or rely on an API key.
    monkeypatch.setattr(
        settings_service, "_read_overrides",
        lambda: {"provider": "mock", "temperature": temperature},
    )
    requests = []
    complete = MockProvider.complete

    def capture(self, request):
        requests.append((request.purpose.split(":", 1)[0], request.temperature))
        return complete(self, request)

    monkeypatch.setattr(MockProvider, "complete", capture)
    created = client.post("/api/subjects", json={"name": f"温度回归-{uuid4().hex}"})
    assert created.status_code == 201, created.text
    subject_id = created.json()["id"]
    try:
        imported = client.post("/api/materials/paste", json={
            "subject_id": subject_id, "title": "模型温度测试资料", "text": MATERIAL,
        })
        assert imported.status_code == 201, imported.text
        material = client.get(f"/api/materials/{imported.json()['id']}").json()
        assert material["status"] == "ready", material
        assert material["knowledge_points"]

        generated = client.post("/api/exams", json={
            "subject_id": subject_id, "material_ids": [material["id"]],
            "specs": [{"type": "short", "count": 1, "points": 5}],
        })
        assert generated.status_code == 201, generated.text
        exam_id = generated.json()["id"]
        exam = client.get(f"/api/exams/{exam_id}").json()
        assert exam["status"] == "ready", exam
        attempt = client.post(f"/api/exams/{exam_id}/attempts")
        assert attempt.status_code == 200, attempt.text
        attempt_id = attempt.json()["attempt"]["id"]
        for question in exam["questions"]:
            saved = client.patch(f"/api/attempts/{attempt_id}/answers/{question['id']}", json={
                "response": {"text": "暂时无法回答"},
            })
            assert saved.status_code == 200, saved.text
        submitted = client.post(f"/api/attempts/{attempt_id}/submit")
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "graded", submitted.json()

        trained = client.post("/api/training/sessions", json={
            "subject_id": subject_id, "source_attempt_id": attempt_id,
            "kp_ids": [material["knowledge_points"][0]["id"]],
            "mode": "balanced", "item_count": 3,
        })
        assert trained.status_code == 201, trained.text
        session = trained.json()
        assert session["status"] == "active", session
        for item in session["items"]:
            response = {"read": True} if item["stage"] == "explain" else {"text": "暂时无法回答"}
            answered = client.post(
                f"/api/training/sessions/{session['id']}/items/{item['id']}/answer",
                json={"response": response},
            )
            assert answered.status_code == 200, answered.text
        final = client.get(f"/api/training/sessions/{session['id']}").json()
        assert final["status"] == "completed", final
        assert final["summary"]["verdict"]

        assert {purpose for purpose, _ in requests} == {
            "extract_kps", "generate_exam", "grade_subjective", "diagnose",
            "training_plan", "training_summary",
        }, requests
        assert all(value == temperature for _, value in requests), requests
    finally:
        assert client.delete(f"/api/subjects/{subject_id}").status_code == 204


def test_explicit_service_temperature_override_remains_supported(monkeypatch):
    monkeypatch.setattr(
        settings_service, "_read_overrides",
        lambda: {"provider": "mock", "temperature": 0.8},
    )
    temperatures = []
    complete = MockProvider.complete

    def capture(self, request):
        temperatures.append(request.temperature)
        return complete(self, request)

    monkeypatch.setattr(MockProvider, "complete", capture)
    # This test exercises only request construction; avoid touching database telemetry.
    service = llm_service()
    monkeypatch.setattr(service, "_log", lambda *args: None)
    service.generate(
        prompt_key="extract_kps", schema=KPExtraction, chunks="无知识点的测试内容",
        mock_context={"chunks": []}, temperature=0.0,
    )
    assert temperatures == [0.0]
