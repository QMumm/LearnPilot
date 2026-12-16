"""Study-space knowledge point endpoints."""

from __future__ import annotations


def test_knowledge_point_counts_only_linked_chunks_and_materials(client) -> None:
    from app.db import db_session
    from app.models import ChunkKP, KnowledgePoint, Material, MaterialChunk

    subject_response = client.post("/api/subjects", json={"name": "knowledge count test"})
    assert subject_response.status_code == 201, subject_response.text
    subject_id = subject_response.json()["id"]

    with db_session() as session:
        first_material = Material(subject_id=subject_id, title="第一份资料")
        second_material = Material(subject_id=subject_id, title="第二份资料")
        unlinked_material = Material(subject_id=subject_id, title="未关联资料")
        first = KnowledgePoint(subject_id=subject_id, name="知识点甲", importance=0.9)
        second = KnowledgePoint(subject_id=subject_id, name="知识点乙", importance=0.6)
        empty = KnowledgePoint(subject_id=subject_id, name="知识点丙", importance=0.3)
        session.add_all(
            [first_material, second_material, unlinked_material, first, second, empty]
        )
        session.flush()

        first_chunks = [
            MaterialChunk(material_id=first_material.id, ordinal=i, text=f"甲资料段落{i}")
            for i in range(2)
        ]
        shared_chunk = MaterialChunk(
            material_id=second_material.id, ordinal=0, text="甲乙共用段落"
        )
        session.add_all([*first_chunks, shared_chunk])
        session.flush()
        session.add_all(
            [
                ChunkKP(chunk_id=chunk.id, kp_id=first.id)
                for chunk in [*first_chunks, shared_chunk]
            ]
            + [ChunkKP(chunk_id=shared_chunk.id, kp_id=second.id)]
        )

    response = client.get(f"/api/subjects/{subject_id}/knowledge-points")
    assert response.status_code == 200, response.text
    by_name = {item["name"]: item for item in response.json()}

    assert by_name["知识点甲"]["chunk_count"] == 3
    assert by_name["知识点甲"]["material_count"] == 2
    assert by_name["知识点乙"]["chunk_count"] == 1
    assert by_name["知识点乙"]["material_count"] == 1
    assert by_name["知识点丙"]["chunk_count"] == 0
    assert by_name["知识点丙"]["material_count"] == 0


def test_subject_and_paste_title_reject_whitespace_only_values(client, subject_id) -> None:
    subject_response = client.post("/api/subjects", json={"name": "   "})
    assert subject_response.status_code == 422, subject_response.text

    paste_response = client.post(
        "/api/materials/paste",
        json={
            "subject_id": subject_id,
            "title": "   ",
            "text": "这是一段足够长的学习材料，用于验证标题不能为空。",
        },
    )
    assert paste_response.status_code == 422, paste_response.text


def test_subject_list_batches_related_counts(client) -> None:
    from sqlalchemy import event

    from app.db import db_session, get_engine
    from app.models import Exam, KnowledgePoint, Material, Subject

    subject_ids = []
    with db_session() as session:
        for index in range(6):
            subject = Subject(name=f"list count regression {index}")
            session.add(subject)
            session.flush()
            subject_ids.append(subject.id)
            session.add_all(
                [
                    Material(subject_id=subject.id, title=f"资料 {index}"),
                    KnowledgePoint(subject_id=subject.id, name=f"知识点 {index}"),
                    Exam(subject_id=subject.id, title=f"试卷 {index}"),
                ]
            )

    statements = []

    def capture_selects(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", capture_selects)
    try:
        response = client.get("/api/subjects")
    finally:
        event.remove(engine, "before_cursor_execute", capture_selects)

    assert response.status_code == 200, response.text
    listed = {item["id"]: item for item in response.json()}
    assert all(listed[subject_id]["material_count"] == 1 for subject_id in subject_ids)
    assert all(listed[subject_id]["kp_count"] == 1 for subject_id in subject_ids)
    assert all(listed[subject_id]["exam_count"] == 1 for subject_id in subject_ids)
    assert len(statements) <= 4, f"expected one subjects query and three grouped counts, got {len(statements)}"


def test_deleting_subject_removes_associated_material_files(client) -> None:
    from pathlib import Path
    from sqlalchemy import select

    from app.db import db_session
    from app.models import Material, Subject

    subject_response = client.post("/api/subjects", json={"name": "delete files test"})
    assert subject_response.status_code == 201, subject_response.text
    subject_id = subject_response.json()["id"]
    uploaded = client.post("/api/materials", data={"subject_id": subject_id}, files={
        "files": ("uploaded-notes.txt", "学习资料内容：队列遵循先进先出原则，栈遵循后进先出原则。".encode(), "text/plain"),
    })
    assert uploaded.status_code == 201, uploaded.text
    material_id = uploaded.json()[0]["id"]
    with db_session() as session:
        stored_file = Path(session.get(Material, material_id).stored_path)
    assert stored_file.is_file()

    deleted = client.delete(f"/api/subjects/{subject_id}")
    assert deleted.status_code == 204, deleted.text
    assert not stored_file.exists()

    with db_session() as session:
        assert session.get(Subject, subject_id) is None
        assert session.scalar(select(Material.id).where(Material.id == material_id)) is None
