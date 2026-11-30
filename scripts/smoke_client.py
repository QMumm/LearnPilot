"""End-to-end smoke client for LearnPilot AI.

Drives the real HTTP API through the full learning loop and prints a report.
Run with the offline provider (LLM_PROVIDER=mock) so it is deterministic and
needs no API key. Exit code 0 means every step passed.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8123"

MATERIAL = """第一章 数据结构与线性表
线性表是由相同类型元素构成的有限序列，元素之间是一对一的线性关系。
线性表的顺序存储使用一块连续内存，随机访问的时间复杂度是 O(1)，插入和删除需要移动元素。
线性表的链式存储通过指针连接节点，插入和删除只需要修改指针，时间复杂度是 O(1)。
第二章 栈与队列
栈是一种后进先出的线性表，只允许在栈顶进行插入和删除操作，典型应用是函数调用栈。
队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头，典型应用是任务调度。
循环队列可以复用数组空间，避免假溢出问题，需要区分队空与队满的判定条件。
第三章 树与二叉树
二叉树每个节点最多有两个子节点，分为左子树和右子树。
二叉搜索树要求左子树所有节点小于根节点，右子树所有节点大于根节点。
二叉搜索树的查找、插入、删除的平均时间复杂度是 O(log n)，最坏情况退化为 O(n)。
"""

RESPONSES = {
    "single": {"value": "A"},
    "multiple": {"values": ["A", "B"]},
    "truefalse": {"value": True},
    "fill": {"blanks": ["线性表"]},
    "short": {"text": "线性表是一对一的线性结构，顺序存储支持随机访问，链式存储便于插入删除。"},
    "calc": {"text": "先确定数据规模，再比较两种实现的时间复杂度。"},
}

step_no = 0


def step(title: str) -> None:
    global step_no
    step_no += 1
    print(f"\n[{step_no}] {title}")


def call(method: str, path: str, payload: dict | None = None, *, expected_status: int | None = None) -> dict | list:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        f"{BASE}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read().decode()
            if expected_status is not None and response.status != expected_status:
                raise SystemExit(f"FAIL {method} {path} → expected {expected_status}, got {response.status}")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        if error.code == expected_status:
            return json.loads(error.read().decode())
        detail = error.read().decode()[:500]
        raise SystemExit(f"FAIL {method} {path} → HTTP {error.code}: {detail}") from error


def wait_ready(getter, label: str, attempts: int = 40) -> dict:
    for _ in range(attempts):
        value = getter()
        status = value.get("status")
        if status in {"ready", "active", "completed", "graded"}:
            return value
        if status in {"failed", "grading_failed"}:
            raise SystemExit(f"FAIL {label} → status={status} error={value.get('error')}")
        time.sleep(0.5)
    raise SystemExit(f"FAIL {label} → timeout waiting for completion")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL {message}")
    print(f"    ok · {message}")


def correct_response(qtype: str, answer: dict) -> dict:
    """Turn the published answer key back into a response payload."""
    if qtype == "single":
        return {"value": answer.get("value")}
    if qtype == "multiple":
        return {"values": answer.get("values") or []}
    if qtype == "truefalse":
        return {"value": bool(answer.get("value"))}
    if qtype == "fill":
        blanks = answer.get("blanks") or []
        return {"blanks": [candidates[0] if candidates else "" for candidates in blanks]}
    return {"text": answer.get("model_answer") or "；".join(answer.get("key_points") or [])}


def main() -> int:
    step("健康检查")
    health = call("GET", "/api/health")
    check(health.get("status") == "ok", f"后端可用（provider={health.get('provider')}）")

    step("学习空间")
    subjects = call("GET", "/api/subjects")
    check(isinstance(subjects, list) and len(subjects) > 0, "默认学习空间已存在")
    subject_id = subjects[0]["id"]

    step("导入资料（粘贴文本）")
    material = call(
        "POST",
        "/api/materials/paste",
        {"subject_id": subject_id, "title": "数据结构讲义", "text": MATERIAL},
    )
    detail = wait_ready(lambda: call("GET", f"/api/materials/{material['id']}"), "资料解析")
    check(detail["kp_count"] >= 1, f"抽取到 {detail['kp_count']} 个知识点")
    check(detail["chunk_count"] >= 1, f"切分为 {detail['chunk_count']} 段文本")

    step("AI 生成试卷")
    exam = call(
        "POST",
        "/api/exams",
        {
            "subject_id": subject_id,
            "title": "冒烟测试卷",
            "material_ids": [material["id"]],
            "specs": [
                {"type": "single", "count": 2, "points": 5},
                {"type": "multiple", "count": 1, "points": 6},
                {"type": "truefalse", "count": 1, "points": 3},
                {"type": "fill", "count": 1, "points": 4},
                {"type": "short", "count": 1, "points": 8},
            ],
            "difficulty": "balanced",
            "time_limit_min": 20,
        },
    )
    exam_detail = wait_ready(lambda: call("GET", f"/api/exams/{exam['id']}"), "试卷生成")
    check(exam_detail["status"] == "ready", f"试卷已生成 {exam_detail['question_count']} 题")
    check(
        all("answer" not in question for question in exam_detail["questions"]),
        "作答前不泄露答案",
    )

    step("作答并交卷")
    attempt = call("POST", f"/api/exams/{exam['id']}/attempts")["attempt"]
    blocked = call("GET", f"/api/attempts/{attempt['id']}/report", expected_status=409)
    check(bool(blocked.get("detail")), "未交卷不能通过报告获取答案")
    for index, question in enumerate(exam_detail["questions"]):
        call(
            "PATCH",
            f"/api/attempts/{attempt['id']}/answers/{question['id']}",
            {"response": {} if index == 0 else RESPONSES[question["type"]]},
        )
    call("POST", f"/api/attempts/{attempt['id']}/submit")
    report = wait_ready(
        lambda: call("GET", f"/api/attempts/{attempt['id']}/report")["attempt"], "判分"
    )
    check(report["status"] == "graded", f"判分完成 {report['score']}/{report['max_score']} 分")

    step("成绩报告")
    full_report = call("GET", f"/api/attempts/{attempt['id']}/report")
    check(len(full_report["questions"]) == exam_detail["question_count"], "逐题报告完整")
    check(len(full_report["kp_breakdown"]) >= 1, "产出知识点维度统计")
    review = call("GET", f"/api/exams/{exam['id']}/review")
    check(all(question.get("answer") for question in review["questions"]), "交卷后可查看答案")
    for question in review["questions"]:
        if question["type"] == "fill":
            blanks = question["answer"]["blanks"]
            check(len(re.findall(r"[＿_]{2,}", question["stem"])) == len(blanks), "填空题可见空白与答案数量一致")
            candidates = iter(blanks)
            restored = re.sub(r"[＿_]{2,}", lambda _match: next(candidates)[0], question["stem"].split("\n", 1)[1])
            check(restored in MATERIAL, "填空答案可还原为资料中的原句")

    step("错题收录与间隔复习")
    notebook = call("GET", f"/api/reviews?subject_id={subject_id}&status=due")
    check(notebook["stats"]["due"] >= 1, "确认失分题自动进入到期复习")
    check(all("answer" not in item["question"] for item in notebook["items"]), "错题列表隐藏参考答案")
    card = next(item for item in notebook["items"] if item["question"]["id"] == exam_detail["questions"][0]["id"])
    card_detail = call("GET", f"/api/reviews/{card['id']}")
    question = card_detail["question"]
    result = call("POST", f"/api/reviews/{card['id']}/answer", {
        "response": correct_response(question["type"], question["answer"]),
        "expected_review_count": card["review_count"],
    })
    check(result["answer"]["is_correct"] and result["card"]["streak"] == 1, "复习正确后安排下一轮")
    check(result["card"]["interval_days"] == 1 and len(result["card"]["history"]) == 1, "复习独立留痕并间隔一天")
    call("POST", f"/api/reviews/{card['id']}/answer", {
        "response": {}, "expected_review_count": card["review_count"],
    }, expected_status=409)
    check(True, "重复复习提交被拒绝")
    original = call("GET", f"/api/attempts/{attempt['id']}/report")
    check(original["attempt"]["score"] == full_report["attempt"]["score"] and
          original["questions"][0]["answer"]["response"] == full_report["questions"][0]["answer"]["response"],
          "复习不改写原始考试答案和成绩")

    step("按参考答案再答一次（验证正向判分）")
    second = call("POST", f"/api/exams/{exam['id']}/attempts")["attempt"]
    for question in review["questions"]:
        call(
            "PATCH",
            f"/api/attempts/{second['id']}/answers/{question['id']}",
            {"response": correct_response(question["type"], question["answer"])},
        )
    call("POST", f"/api/attempts/{second['id']}/submit")
    full = wait_ready(
        lambda: call("GET", f"/api/attempts/{second['id']}/report")["attempt"], "二次判分"
    )
    check(
        full["score"] >= full["max_score"] * 0.8,
        f"按答案作答得分 {full['score']}/{full['max_score']}",
    )

    step("薄弱点诊断")
    diagnostics = call("GET", f"/api/diagnostics?subject_id={subject_id}")
    check(diagnostics["measured_kp_count"] >= 1, "掌握度已建立")
    check(diagnostics["overall_mastery"] >= 0, f"整体掌握度 {diagnostics['overall_mastery']}")

    step("专项训练")
    session = call(
        "POST",
        "/api/training/sessions",
        {
            "subject_id": subject_id,
            "source_attempt_id": attempt["id"],
            "kp_ids": [],
            "mode": "balanced",
            "item_count": 3,
        },
    )
    session = wait_ready(lambda: call("GET", f"/api/training/sessions/{session['id']}"), "训练生成")
    check(session["status"] == "active", f"训练就绪 {len(session['items'])} 个环节")

    for item in session["items"]:
        if item["stage"] == "explain":
            response = {"read": True}
        else:
            response = RESPONSES.get(item["type"], {"text": "线性表与栈的区别在于操作位置"})
        call(
            "POST",
            f"/api/training/sessions/{session['id']}/items/{item['id']}/answer",
            {"response": response},
        )
    final = call("GET", f"/api/training/sessions/{session['id']}")
    check(final["status"] == "completed", "训练流程完成")
    check(bool(final["summary"].get("verdict")), f"训练结论：{final['summary'].get('verdict')}")

    step("总览统计")
    overview = call("GET", "/api/stats/overview")
    check(overview["material_count"] >= 1 and overview["kp_count"] >= 1, "统计数据可用")

    print("\nSMOKE PASS — 全流程（导入 → 出卷 → 判分 → 错题复习 → 诊断 → 训练）通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
