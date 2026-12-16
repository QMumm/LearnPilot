"""Generation must honour the chosen sources, quota and answer contracts."""

from types import SimpleNamespace

import pytest

from app.schemas import ExamCreate, QuestionSpec
from app.services import exam_gen, retrieval
from app.services.llm.base import LLMError
from app.services.llm.contracts import GeneratedExam, GeneratedQuestion


def _single(**overrides):
    question = {
        "type": "single", "stem": "请选择符合资料的正确概念。",
        "options": [{"key": key, "text": text} for key, text in zip("ABCD", ["栈", "队列", "树", "图"])],
        "answer": {"value": "A"}, "explanation": "栈遵循后进先出。", "kp_names": ["栈"],
    }
    question.update(overrides)
    return GeneratedQuestion.model_validate(question)


def _normalise(question):
    return exam_gen._normalise_question(
        question, points=5, difficulty=3, kp_lookup={"栈": "kp"},
        fallback_kp_ids=["kp"], expected_type="single", chunk_ids=["source"],
    )


def _batch(service, count=2, **overrides):
    return exam_gen._generate_batch(
        service=service, spec=QuestionSpec(type="single", count=count), kp_names=["栈"],
        kp_by_name={"栈": SimpleNamespace(id="kp")}, fallback_kp_ids=["kp"],
        context="[0] 栈遵循后进先出。", mock_chunks=[{"index": 0, "text": "栈遵循后进先出。"}],
        difficulty="balanced", instructions="", seed=1, source_chunk_ids=["source"],
        **overrides,
    )


def test_selected_material_limits_ranking_and_neighbour_expansion(monkeypatch):
    docs = []
    for material in ("selected", "unselected"):
        for ordinal in (0, 1):
            docs.append({"chunk_id": f"{material}-{ordinal}", "material_id": material,
                         "material_title": material, "ordinal": ordinal, "heading": "栈",
                         "text": "栈遵循后进先出。", "tokens": ["栈"], "kp_ids": ["kp"], "kp_names": ["栈"]})
    monkeypatch.setattr(retrieval, "_load_docs", lambda _subject: docs)
    chunks = retrieval.search_chunks("subject", "栈", material_ids=["selected"], top_k=1)
    assert {chunk.material_id for chunk in chunks} == {"selected"}
    assert retrieval.search_chunks("subject", "栈", material_ids=["missing"]) == []


def test_generation_rejects_partial_quota():
    service = SimpleNamespace(offline=True, generate=lambda **kwargs: GeneratedExam(questions=[_single()]))
    with pytest.raises(LLMError, match="配额|不足"):
        _batch(service)


@pytest.mark.parametrize("field", ["stem", "answer"])
def test_batch_context_budget_rejects_complete_prior_paper_before_call(field):
    previous = {"type": "short", "stem": "说明此概念的含义。", "options": [],
                "answer": {"key_points": ["概念"]}, "rubric": []}
    previous[field] = "\\" * 32_000 if field == "stem" else {"model_answer": "\\" * 32_000}
    calls = []
    service = SimpleNamespace(offline=False, generate=lambda **kwargs: calls.append(kwargs))
    with pytest.raises(LLMError, match="输入过长"):
        _batch(service, previous_questions=[previous])
    assert calls == []


def test_provider_failure_is_not_silently_accepted():
    def fail(**kwargs):
        raise LLMError("quota exceeded")

    with pytest.raises(LLMError, match="quota exceeded"):
        _batch(SimpleNamespace(offline=False, generate=fail))


def test_duplicate_questions_cannot_fill_the_quota():
    service = SimpleNamespace(offline=True, generate=lambda **kwargs: GeneratedExam(questions=[_single(), _single()]))
    with pytest.raises(LLMError, match="配额|不足"):
        _batch(service)


@pytest.mark.parametrize("question", [
    _single(type="multiple", answer={"values": ["A", "B"]}),
    _single(options=[{"key": key, "text": text} for key, text in zip("ABCD", ["栈", "栈", "树", "图"])]),
    _single(options=[{"key": key, "text": key} for key in "ABC"]),
    _single(options=[{"key": key, "text": text} for key, text in zip("AABC", ["栈", "队列", "树", "图"])]),
])
def test_normalisation_rejects_type_or_option_conflicts(question):
    assert _normalise(question) is None


def test_create_exam_rejects_over_limit_instead_of_silent_truncation(subject_id):
    with pytest.raises(ValueError, match="最多|上限"):
        exam_gen.create_exam(ExamCreate(subject_id=subject_id, specs=[QuestionSpec(type="single", count=31)]))


def test_selected_material_must_belong_to_the_subject(subject_id):
    with pytest.raises(ValueError, match="资料"):
        exam_gen.create_exam(ExamCreate(subject_id=subject_id, material_ids=["missing"],
                                       specs=[QuestionSpec(type="single", count=1)]))


@pytest.mark.parametrize("source_indices,source_quote", [([], "栈遵循后进先出的规则。"), ([1], "栈遵循后进先出的规则。"),
                                                        ([0], "资料里并没有这句话。"), ([0], "栈")])
def test_remote_question_requires_a_real_quote_from_a_visible_chunk(source_indices, source_quote):
    question = _single(source_indices=source_indices, source_quote=source_quote)
    assert exam_gen._normalise_question(
        question, points=5, difficulty=3, kp_lookup={"栈": "kp"}, fallback_kp_ids=["kp"],
        expected_type="single", chunk_ids=["source"], source_chunks=[{"text": "栈遵循后进先出的规则。"}],
        require_evidence=True,
    ) is None


def test_remote_question_keeps_only_its_cited_source():
    question = _single(source_indices=[1], source_quote="栈遵循后进先出的规则。")
    item = exam_gen._normalise_question(
        question, points=5, difficulty=3, kp_lookup={"栈": "kp"}, fallback_kp_ids=["kp"],
        expected_type="single", chunk_ids=["irrelevant", "source"],
        source_chunks=[{"text": "其他资料。"}, {"text": "栈遵循后进先出的规则。"}], require_evidence=True,
    )
    assert item is not None and item["source_chunk_ids"] == ["source"]


def test_context_budget_also_limits_mock_visible_sources():
    chunks = [retrieval.RetrievedChunk(str(i), "material", "title", i, "", "栈" * 2000) for i in range(10)]
    visible = retrieval.context_chunks(chunks, budget=2500)
    assert len(visible) == 2
    assert all(len(chunk.text) <= 1200 for chunk in visible)
    assert len(retrieval.build_context(visible, budget=2500)) <= 2500


def test_generation_uses_only_selected_material_and_preserves_ready_questions(subject_id, monkeypatch):
    from sqlalchemy import select
    from app.db import db_session
    from app.models import ChunkKP, Exam, KnowledgePoint, Material, MaterialChunk, Question

    with db_session() as session:
        kp = KnowledgePoint(subject_id=subject_id, name="质量范围用栈", summary="栈遵循后进先出的规则。")
        session.add(kp)
        session.flush()
        material_ids = []
        selected_chunk_id = ""
        for label in ("SELECTED_SOURCE", "UNSELECTED_SOURCE"):
            material = Material(subject_id=subject_id, title=label, status="ready")
            session.add(material)
            session.flush()
            chunk = MaterialChunk(material_id=material.id, ordinal=0, text=f"{label}：栈遵循后进先出的规则。")
            session.add(chunk)
            session.flush()
            session.add(ChunkKP(chunk_id=chunk.id, kp_id=kp.id))
            material_ids.append(material.id)
            if label == "SELECTED_SOURCE":
                selected_chunk_id = chunk.id

    seen_context = []

    def generate(**kwargs):
        seen_context.append(kwargs["context"])
        return GeneratedExam(questions=[_single(source_indices=[0])])

    monkeypatch.setattr(exam_gen, "llm_service", lambda: SimpleNamespace(offline=True, generate=generate))
    exam_id = exam_gen.create_exam(ExamCreate(subject_id=subject_id, material_ids=material_ids[:1],
                                            specs=[QuestionSpec(type="single", count=1)]))
    try:
        exam_gen.run_generation(exam_id)
        with db_session() as session:
            question = session.scalar(select(Question).where(Question.exam_id == exam_id))
            first_question_id = question.id
            assert question.source_chunk_ids_json == [selected_chunk_id]
        exam_gen.run_generation(exam_id)
        with db_session() as session:
            assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) == first_question_id
        assert len(seen_context) == 1
        assert "SELECTED_SOURCE" in seen_context[0] and "UNSELECTED_SOURCE" not in seen_context[0]
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
            for material_id in material_ids:
                session.delete(session.get(Material, material_id))
