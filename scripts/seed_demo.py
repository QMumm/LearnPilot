"""Populate a running LearnPilot backend with a realistic demo study space.

What it creates:
  1. one material (传输层讲义) parsed into chunks + knowledge points;
  2. a calibration exam whose answers are read from the review endpoint, then
     deleted again — only used to learn the answer key of the generated paper;
  3. a graded exam attempt with a believable mix of right and wrong answers
     (so the report, weakness map and mastery data look like a real learner);
  4. one ready-to-take exam and one completed targeted-training session.

Mastery rows written by the calibration attempt are cleared first, so the demo
profile reflects the real attempt only.

Usage:  python scripts/seed_demo.py [http://127.0.0.1:8000] [db-path]
Reset:  stop the server and delete backend/data.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DEFAULT_DB = Path(__file__).resolve().parents[1] / "backend" / "data" / "learnpilot.db"
DB_PATH = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_DB

MATERIAL = """第一章 传输层概述
传输层为两台主机的应用进程提供端到端的逻辑通信，它不关心下层网络的具体路径。
传输层复用与分用：发送方把多个应用进程的数据交给同一个传输层实体发送，接收方根据端口号把数据分用给不同进程。
端口号长度为 16 位，取值范围 0 到 65535，其中 0 到 1023 是熟知端口，1024 到 49151 是登记端口。
第二章 UDP 协议
UDP 是无连接的传输协议，提供尽最大努力交付，不保证顺序、不保证不丢失。
UDP 首部只有 8 个字节，由源端口、目的端口、长度和检验和四个字段组成。
UDP 适合实时音视频、DNS 查询这类对时延敏感但可以容忍少量丢包的应用。
第三章 TCP 协议
TCP 是面向连接的传输协议，提供可靠交付、流量控制、拥塞控制和全双工通信。
TCP 连接的建立使用三次握手：客户端发送 SYN，服务器回复 SYN+ACK，客户端再发送 ACK。
TCP 连接的释放使用四次挥手，因为 TCP 连接是全双工的，两个方向需要分别关闭。
TCP 的拥塞控制包括慢开始、拥塞避免、快重传和快恢复四个算法。
慢开始阶段拥塞窗口按指数规律增长，达到慢开始门限后进入拥塞避免，改为线性增长。
第四章 可靠传输机制
TCP 使用累积确认，接收方只确认按序到达的最后一个字节，失序的报文段会被缓存而不立即确认。
超时重传时间 RTO 需要根据往返时延 RTT 的自适应算法动态调整，过大导致效率低，过小导致误重传。
快速重传通过三个重复确认触发，不必等待超时计时器到期，从而加快恢复速度。
第五章 应用层协议
HTTP 是基于 TCP 的请求响应协议，HTTP/1.1 默认使用持久连接，HTTP/2 支持多路复用。
DNS 通常使用 UDP 53 端口查询，当响应超过 512 字节时改用 TCP 传输。
HTTPS 在 HTTP 与 TCP 之间加入 TLS 层，提供加密、身份认证和完整性校验。
"""

SPECS = [
    {"type": "single", "count": 4, "points": 5},
    {"type": "multiple", "count": 2, "points": 6},
    {"type": "truefalse", "count": 2, "points": 3},
    {"type": "fill", "count": 2, "points": 4},
    {"type": "short", "count": 1, "points": 8},
]

# questions at these indexes are answered deliberately wrong in the demo attempt
WEAK_INDEXES = {2, 8}


def call(method: str, path: str, payload: dict | None = None) -> dict | list:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        f"{BASE}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            body = response.read().decode()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        raise SystemExit(f"FAIL {method} {path} → {error.code}: {error.read().decode()[:400]}")


def wait(getter, done: set[str], attempts: int = 80) -> dict:
    for _ in range(attempts):
        value = getter()
        if value.get("status") in done:
            return value
        if value.get("status") in {"failed", "grading_failed"}:
            raise SystemExit(f"FAIL status={value.get('status')} error={value.get('error')}")
        time.sleep(0.4)
    raise SystemExit("FAIL timeout")


def correct_response(qtype: str, answer: dict) -> dict:
    if qtype == "single":
        return {"value": answer.get("value")}
    if qtype == "multiple":
        return {"values": answer.get("values") or []}
    if qtype == "truefalse":
        return {"value": bool(answer.get("value"))}
    if qtype == "fill":
        blanks = answer.get("blanks") or []
        return {"blanks": [group[0] if group else "" for group in blanks]}
    return {"text": answer.get("model_answer") or "；".join(answer.get("key_points") or [])}


def wrong_response(qtype: str, question: dict, answer: dict) -> dict:
    if qtype == "single":
        keys = [option["key"] for option in question.get("options", [])]
        right = answer.get("value")
        others = [key for key in keys if key != right]
        return {"value": others[0] if others else right}
    if qtype == "multiple":
        return {"values": ["A"]}
    if qtype == "truefalse":
        return {"value": not bool(answer.get("value"))}
    if qtype == "fill":
        return {"blanks": ["记不清了" for _ in (answer.get("blanks") or [])]}
    return {"text": "只记得大概，说不清具体机制。"}


def clear_learning_state(subject_id: str) -> bool:
    if not DB_PATH.exists():
        print(f"  （跳过掌握度清理：找不到 {DB_PATH}）")
        return False
    try:
        with sqlite3.connect(DB_PATH) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("DELETE FROM mastery WHERE subject_id = ?", (subject_id,))
            connection.execute(
                "DELETE FROM error_tags WHERE answer_id IN ("
                "SELECT a.id FROM answers a "
                "JOIN exam_attempts ea ON ea.id = a.attempt_id "
                "JOIN exams e ON e.id = ea.exam_id "
                "WHERE e.subject_id = ?)",
                (subject_id,),
            )
            connection.execute("DELETE FROM review_cards WHERE subject_id = ?", (subject_id,))
            connection.commit()
        return True
    except sqlite3.Error as error:
        print(f"  （跳过掌握度清理：{error}）")
        return False


def drop_attempt(attempt_id: str) -> bool:
    """Remove the calibration attempt so the demo shows a single real attempt."""
    if not DB_PATH.exists():
        return False
    try:
        with sqlite3.connect(DB_PATH) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                "DELETE FROM review_cards WHERE source_attempt_id = ?",
                (attempt_id,),
            )
            connection.execute(
                "DELETE FROM error_tags WHERE answer_id IN "
                "(SELECT id FROM answers WHERE attempt_id = ?)",
                (attempt_id,),
            )
            connection.execute("DELETE FROM answers WHERE attempt_id = ?", (attempt_id,))
            connection.execute("DELETE FROM exam_attempts WHERE id = ?", (attempt_id,))
            connection.execute(
                "DELETE FROM jobs WHERE kind = 'grade_attempt' AND ref_id = ?",
                (attempt_id,),
            )
            connection.commit()
        return True
    except sqlite3.Error as error:
        print(f"  （跳过作答记录清理：{error}）")
        return False


def main() -> int:
    print(f"→ 目标后端 {BASE}")
    health = call("GET", "/api/health")
    print(f"  模型模式：{health.get('provider')}")

    subjects = call("GET", "/api/subjects")
    subject = subjects[0] if subjects else call("POST", "/api/subjects", {"name": "计算机网络"})
    subject_id = subject["id"]
    print(f"  学习空间：{subject['name']}")

    print("→ 导入示例资料（传输层）")
    material = call(
        "POST",
        "/api/materials/paste",
        {"subject_id": subject_id, "title": "计算机网络 · 传输层讲义", "text": MATERIAL},
    )
    detail = wait(lambda: call("GET", f"/api/materials/{material['id']}"), {"ready"})
    print(f"  {detail['chunk_count']} 段文本，{detail['kp_count']} 个知识点")

    def make_exam(title: str) -> dict:
        exam = call(
            "POST",
            "/api/exams",
            {
                "subject_id": subject_id,
                "title": title,
                "material_ids": [material["id"]],
                "specs": SPECS,
                "difficulty": "balanced",
                "time_limit_min": 25,
            },
        )
        return wait(lambda: call("GET", f"/api/exams/{exam['id']}"), {"ready"})

    print("→ 生成自测卷并用一次校准作答取得答案")
    exam = make_exam("传输层 · 第一次自测")
    calibration = call("POST", f"/api/exams/{exam['id']}/attempts")["attempt"]
    call("POST", f"/api/attempts/{calibration['id']}/submit")
    wait(lambda: call("GET", f"/api/attempts/{calibration['id']}/report")["attempt"], {"graded"})
    review = call("GET", f"/api/exams/{exam['id']}/review")
    answer_key = {question["id"]: question for question in review["questions"]}

    print("→ 清除校准留下的痕迹，按真实水平重新作答")
    cleared = clear_learning_state(subject_id)
    dropped = drop_attempt(calibration["id"])
    print(f"  掌握度{'已重置' if cleared else '未重置'}；校准作答{'已删除' if dropped else '保留'}")

    attempt = call("POST", f"/api/exams/{exam['id']}/attempts")["attempt"]
    for index, question in enumerate(exam["questions"]):
        answer = answer_key.get(question["id"], {}).get("answer", {})
        response = (
            wrong_response(question["type"], question, answer)
            if index in WEAK_INDEXES
            else correct_response(question["type"], answer)
        )
        call(
            "PATCH",
            f"/api/attempts/{attempt['id']}/answers/{question['id']}",
            {"response": response},
        )
    call("POST", f"/api/attempts/{attempt['id']}/submit")
    report = wait(
        lambda: call("GET", f"/api/attempts/{attempt['id']}/report")["attempt"], {"graded"}
    )
    print(f"  得分 {report['score']}/{report['max_score']}，正确率 {round(report['accuracy'] * 100)}%")

    print("→ 生成一份待作答试卷")
    ready = make_exam("传输层 · 第二次自测")
    print(f"  {ready['question_count']} 题待作答")

    print("→ 生成一轮已完成专项训练")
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
    session = wait(lambda: call("GET", f"/api/training/sessions/{session['id']}"), {"active"})
    for item in session["items"]:
        if item["stage"] == "explain":
            response = {"read": True}
        elif item["type"] in {"single", "multiple"}:
            options = [option["key"] for option in item["payload"].get("options", [])]
            response = {"value": options[0]} if item["type"] == "single" else {"values": options[:2]}
            if item["type"] == "multiple" and len(options) >= 2 and item["feedback"]:
                response = {"values": [options[1], options[2] if len(options) > 2 else options[0]]}
        elif item["type"] == "truefalse":
            response = {"value": True}
        elif item["type"] == "fill":
            response = {"blanks": ["三次握手"]}
        else:
            response = {"text": "三次握手用于建立连接并确认双方收发能力，四次挥手用于分别关闭两个方向。"}
        call(
            "POST",
            f"/api/training/sessions/{session['id']}/items/{item['id']}/answer",
            {"response": response},
        )
    final = call("GET", f"/api/training/sessions/{session['id']}")
    print(f"  训练结论：{final['summary'].get('verdict') or '已完成'}")

    overview = call("GET", "/api/stats/overview")
    diagnostics = call("GET", f"/api/diagnostics?subject_id={subject_id}")
    print(
        "\n完成："
        f"{overview['material_count']} 份资料 / {overview['kp_count']} 个知识点 / "
        f"{overview['exam_count']} 份试卷 / {overview['attempt_count']} 次作答"
        f" / 整体掌握度 {diagnostics['overall_mastery']}"
    )
    print("打开前端即可看到完整的学习闭环数据。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
