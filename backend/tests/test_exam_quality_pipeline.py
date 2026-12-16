"""Real-model papers must pass whole-paper review before any question is saved."""

from copy import deepcopy
import json

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import ChunkKP, Exam, KnowledgePoint, Material, MaterialChunk, Question, Subject
from app.schemas import ExamCreate
from app.services import exam_gen
from app.services.llm import LLMError


SOURCE = (
    "队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头。"
    "线性表的顺序存储使用一块连续内存，随机访问的时间复杂度是 O(1)，插入和删除需要移动元素。"
    "线性表的链式存储通过指针连接节点。"
)
QUOTE = "入队发生在队尾，出队发生在队头"
QUESTIONS = {
    "single": {"type": "single", "stem": "队列的入队和出队分别发生在哪里？",
               "options": [{"key": key, "text": text} for key, text in zip("ABCD", ["队尾、队头", "队头、队尾", "均在队尾", "均在队头"])],
               "answer": {"value": "A"}},
    "fill": {"type": "fill", "stem": "队列遵循＿＿＿＿原则，入队发生在队尾，出队发生在队头。",
             "answer": {"blanks": [["先进先出"]]}},
    "short": {"type": "short", "stem": "简述线性表的顺序存储与链式存储的实现方式。",
              "answer": {"model_answer": "连续内存与指针连接。", "key_points": ["连续内存", "指针连接"]},
              "rubric": [{"point": "连续内存、O(1)访问、插删移动元素与指针连接", "weight": 1}]},
}
ISSUES = [
    {"question_index": 1, "kind": "answer_leakage", "reason": "第2题题干直接给出了第1题所问的入队和出队位置。"},
    {"question_index": 2, "kind": "rubric_scope", "reason": "第3题只问实现方式，评分点额外要求访问复杂度与插删特点。"},
]


@pytest.fixture
def paper_source(client):
    with db_session() as session:
        subject = Subject(name="整卷质量复核回归")
        session.add(subject)
        session.flush()
        kp = KnowledgePoint(subject_id=subject.id, name="线性表")
        material = Material(subject_id=subject.id, title="线性表讲义", status="ready")
        session.add_all([kp, material])
        session.flush()
        chunk = MaterialChunk(material_id=material.id, ordinal=0, text=SOURCE)
        session.add(chunk)
        session.flush()
        session.add(ChunkKP(chunk_id=chunk.id, kp_id=kp.id))
        identifiers = subject.id, material.id, kp.id
    yield identifiers
    assert client.delete(f"/api/subjects/{identifiers[0]}").status_code == 204


class PlannedService:
    offline = False

    def __init__(self, reviews, scope_reviews=None):
        self.reviews = list(reviews)
        self.scope_reviews = list(scope_reviews or [])
        self.calls = []
        self.generation_calls = 0

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["purpose"] == "review_exam":
            response = self.reviews.pop(0)
            if isinstance(response, Exception):
                raise response
            return kwargs["schema"].model_validate({"checked_question_indices": [0, 1, 2], "issues": response})
        if kwargs["purpose"] == "review_rubric_scope":
            response = self.scope_reviews.pop(0) if self.scope_reviews else False
            if isinstance(response, Exception):
                raise response
            criteria = json.loads(kwargs["criteria"])
            stems = {item["question_index"]: item["stem"] for item in json.loads(kwargs["questions"])}
            return kwargs["schema"].model_validate({"decisions": [
                {"criterion_id": item["criterion_id"],
                 "scope": "extra" if response and index == 0 else "required",
                 "stem_quote": "" if response and index == 0 else stems[item["question_index"]],
                 "extra_quotes": [("O(1)" if "O(1)" in item["text"] else item["text"])] if response and index == 0 else [],
                 "reason": "题干只问实现方式，未问访问复杂度" if response else "评分要求对应题干"}
                for index, item in enumerate(criteria)
            ]})
        self.generation_calls += 1
        kind = kwargs["mock_context"]["specs"][0]["type"]
        question = deepcopy(QUESTIONS[kind])
        if self.generation_calls > 3:
            if kind == "fill":
                question["stem"] = "队列遵循＿＿＿＿原则。"
            if kind == "short":
                question["rubric"] = [{"point": "顺序存储使用连续内存，链式存储通过指针连接节点", "weight": 1}]
        question.update(kp_names=["线性表"], source_indices=[0], source_quote=QUOTE)
        return kwargs["schema"].model_validate({"questions": [question]})


def generate_paper(paper_source, monkeypatch, service):
    subject_id, material_id, kp_id = paper_source
    monkeypatch.setattr(exam_gen, "llm_service", lambda: service)
    exam_id = exam_gen.create_exam(ExamCreate(
        subject_id=subject_id, material_ids=[material_id], kp_ids=[kp_id],
        specs=[{"type": kind, "count": 1, "points": 5} for kind in QUESTIONS],
    ))
    return exam_id


def test_reported_leakage_and_rubric_scope_are_repaired_then_reviewed(paper_source, monkeypatch):
    service = PlannedService([ISSUES, []])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    progress = []
    exam_gen.run_generation(exam_id, lambda percent, stage, message: progress.append((percent, stage)))
    assert [percent for percent, stage in progress] == sorted(percent for percent, stage in progress)
    assert {"整卷复核", "修订后复核"} <= {stage for percent, stage in progress}
    assert len([call for call in service.calls if call["purpose"] == "review_exam"]) == 2
    assert service.generation_calls == 6
    repair_calls = [call for call in service.calls if call["purpose"].startswith("generate_exam")][3:]
    assert all("第2题题干" in call["instructions"] and "第3题只问实现方式" in call["instructions"] for call in repair_calls)
    assert all("队列的入队和出队分别发生在哪里" in call["instructions"] for call in repair_calls)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        questions = list(session.scalars(select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)))
        assert exam.status == "ready"
        assert len(questions) == 3 and exam.total_points == 15
        assert questions[1].stem == "队列遵循＿＿＿＿原则。"
        assert "O(1)" not in questions[2].rubric_json[0]["point"]


@pytest.mark.parametrize("last_review", [ISSUES, LLMError("复核服务暂不可用")])
def test_failed_final_review_keeps_paper_failed_without_partial_questions(paper_source, monkeypatch, last_review):
    service = PlannedService([ISSUES, last_review])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError):
        exam_gen.run_generation(exam_id)
    with db_session() as session:
        assert session.get(Exam, exam_id).status == "failed"
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None
    assert service.generation_calls == 6


def test_clean_review_persists_once_and_ready_replay_does_not_call_model(paper_source, monkeypatch):
    service = PlannedService([[]])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    exam_gen.run_generation(exam_id)
    calls = len(service.calls)
    exam_gen.run_generation(exam_id)
    assert calls == 5
    assert len(service.calls) == calls


def test_review_outage_rejects_unchecked_paper_without_repair(paper_source, monkeypatch):
    service = PlannedService([LLMError("复核服务暂不可用")])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError, match="复核服务"):
        exam_gen.run_generation(exam_id)
    assert service.generation_calls == 3
    with db_session() as session:
        assert session.get(Exam, exam_id).status == "failed"
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None


def test_invalid_review_output_does_not_expose_answers_in_public_error(paper_source, monkeypatch):
    # LLMService validation errors can include snippets of malformed output.
    secret_answer = "MODEL_OUTPUT_CONTAINS_REFERENCE_ANSWER"
    service = PlannedService([LLMError(f"模型输出不符合约定格式：{secret_answer}")])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError):
        exam_gen.run_generation(exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam.status == "failed"
        assert "复核" in exam.error
        assert secret_answer not in exam.error


def test_review_checks_final_saved_text_and_numbered_sources_before_any_write(paper_source, monkeypatch):
    class InspectingService(PlannedService):
        def generate(self, **kwargs):
            if kwargs["purpose"] == "review_exam":
                self.reviewed = json.loads(kwargs["questions"])
                assert SOURCE in kwargs["context"]
                for index, question in enumerate(self.reviewed):
                    assert question["question_index"] == index
                    assert question["source_indices"] == [0]
                    assert question["source_quote"] == QUOTE
                    assert question["kp_names"] == ["线性表"]
                with db_session() as session:
                    assert session.scalar(select(Question.id).where(Question.exam_id == self.exam_id)) is None
            response = super().generate(**kwargs)
            if kwargs["purpose"].startswith("generate_exam:"):
                for question in response.questions:
                    question.stem += "长题面" * 500
                    question.explanation = "教学解析" * 300
                    for option in question.options:
                        option.text += "长选项" * 100
                    for point in question.rubric:
                        point.point += "评分点" * 100
            return response

    service = InspectingService([[]])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    service.exam_id = exam_id
    exam_gen.run_generation(exam_id)
    with db_session() as session:
        questions = list(session.scalars(select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)))
        for saved, reviewed in zip(questions, service.reviewed, strict=True):
            assert saved.stem == reviewed["stem"]
            assert saved.options_json == reviewed["options"]
            assert saved.answer_json == reviewed["answer"]
            assert saved.explanation == reviewed["explanation"]
            assert saved.rubric_json == reviewed["rubric"]
            assert saved.source_chunk_ids_json == reviewed["source_chunk_ids"]
            assert saved.source_span_json["start"] == SOURCE.index(QUOTE)
            assert saved.source_span_json["length"] == len(QUOTE)
            assert QUOTE not in str(saved.source_span_json)


def test_repair_budget_rejects_whole_prompt_before_another_generation_call(paper_source, monkeypatch):
    issues = [{**ISSUES[0], "reason": "必须修正的具体原因" * 10_000}]
    service = PlannedService([issues])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError, match="输入过长"):
        exam_gen.run_generation(exam_id)
    assert service.generation_calls == 3
    with db_session() as session:
        assert session.get(Exam, exam_id).status == "failed"
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None


def test_repair_still_requires_exact_quota_and_leaves_no_partial_paper(paper_source, monkeypatch):
    class IncompleteRepair(PlannedService):
        def generate(self, **kwargs):
            response = super().generate(**kwargs)
            if kwargs["purpose"].startswith("generate_exam:") and self.generation_calls > 3:
                response.questions = []
            return response

    service = IncompleteRepair([ISSUES])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError, match="配额"):
        exam_gen.run_generation(exam_id)
    assert service.generation_calls == 4
    with db_session() as session:
        assert session.get(Exam, exam_id).status == "failed"
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None


def test_offline_mode_skips_semantic_review(paper_source, monkeypatch):
    service = PlannedService([])
    service.offline = True
    exam_id = generate_paper(paper_source, monkeypatch, service)
    exam_gen.run_generation(exam_id)
    assert service.generation_calls == 3
    assert all(call["purpose"] != "review_exam" for call in service.calls)


def test_scope_check_repairs_requirements_missed_by_whole_review(paper_source, monkeypatch):
    service = PlannedService([[], []], scope_reviews=[True, False])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    progress = []
    exam_gen.run_generation(exam_id, lambda percent, stage, message: progress.append((percent, stage)))
    scope_calls = [call for call in service.calls if call["purpose"] == "review_rubric_scope"]
    assert len(scope_calls) == 2
    assert service.generation_calls == 6
    assert [percent for percent, stage in progress] == sorted(percent for percent, stage in progress)
    repair_calls = [call for call in service.calls if call["purpose"].startswith("generate_exam:")][3:]
    assert all("O(1)" in call["instructions"] and "rubric_scope" in call["instructions"] for call in repair_calls)
    with db_session() as session:
        assert session.get(Exam, exam_id).status == "ready"
        saved = list(session.scalars(select(Question).where(Question.exam_id == exam_id)))
        assert len(saved) == 3
        assert all("O(1)" not in json.dumps(item.rubric_json) for item in saved)


@pytest.mark.parametrize("scope_response", [True, LLMError("PRIVATE_SCOPE_REFERENCE_ANSWER")])
def test_final_scope_failure_never_saves_questions_or_exposes_diagnostics(paper_source, monkeypatch, scope_response):
    service = PlannedService([[], []], scope_reviews=[True, scope_response])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError):
        exam_gen.run_generation(exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam.status == "failed" and "复核" in exam.error
        assert "PRIVATE_SCOPE_REFERENCE_ANSWER" not in exam.error
        assert "O(1)" not in exam.error
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None
    assert service.generation_calls == 6


def test_scope_outage_stops_before_repair_and_preserves_no_questions(paper_source, monkeypatch):
    service = PlannedService([[]], scope_reviews=[LLMError("PRIVATE_SCOPE_REFERENCE_ANSWER")])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError, match="复核"):
        exam_gen.run_generation(exam_id)
    assert service.generation_calls == 3
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam.status == "failed" and "PRIVATE_SCOPE_REFERENCE_ANSWER" not in exam.error
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None


def test_scope_local_limit_preserves_actionable_message_without_partial_save(paper_source, monkeypatch):
    class TooManyCriteria(PlannedService):
        def generate(self, **kwargs):
            result = super().generate(**kwargs)
            if kwargs["purpose"] == "generate_exam:short":
                point_type = type(result.questions[0].rubric[0])
                result.questions[0].rubric = [point_type(point=f"实现要求{index}", weight=1) for index in range(161)]
            return result

    service = TooManyCriteria([[]])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    with pytest.raises(LLMError, match="160"):
        exam_gen.run_generation(exam_id)
    assert not any(call["purpose"] == "review_rubric_scope" for call in service.calls)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam.status == "failed" and "160" in exam.error
        assert session.scalar(select(Question.id).where(Question.exam_id == exam_id)) is None


def test_later_batches_receive_final_prior_questions_and_whole_paper_quota(paper_source, monkeypatch):
    class FinalTextService(PlannedService):
        def generate(self, **kwargs):
            result = super().generate(**kwargs)
            if kwargs["purpose"] == "generate_exam:single":
                result.questions[0].stem += "长题面" * 500
                result.questions[0].answer["value"] = " a "
            return result

    service = FinalTextService([[]])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    exam_gen.run_generation(exam_id)
    batches = [call for call in service.calls if call["purpose"].startswith("generate_exam:")]
    previous = [json.loads(call["previous_questions"]) for call in batches]
    assert [len(paper) for paper in previous] == [0, 1, 2]
    expected_specs = [{"type": kind, "count": 1, "points": 5, "difficulty": None} for kind in QUESTIONS]
    assert all(json.loads(call["paper_specs"]) == expected_specs for call in batches)
    with db_session() as session:
        saved = list(session.scalars(select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)))
        assert previous[1][0] == {
            "question_index": 0, "type": saved[0].type, "stem": saved[0].stem,
            "options": saved[0].options_json, "answer": saved[0].answer_json, "rubric": saved[0].rubric_json,
        }
        assert len(previous[1][0]["stem"]) == 1200
        assert previous[1][0]["answer"] == {"value": "A"}
        assert previous[2][1]["stem"] == saved[1].stem
        assert "previous_questions" not in session.get(Exam, exam_id).config_json


def test_repair_batches_start_fresh_and_see_only_current_round_questions(paper_source, monkeypatch):
    service = PlannedService([ISSUES, []])
    exam_id = generate_paper(paper_source, monkeypatch, service)
    exam_gen.run_generation(exam_id)
    batches = [call for call in service.calls if call["purpose"].startswith("generate_exam:")]
    previous = [json.loads(call["previous_questions"]) for call in batches]
    assert [len(paper) for paper in previous] == [0, 1, 2, 0, 1, 2]
    assert previous[2][1]["stem"] == QUESTIONS["fill"]["stem"]
    assert previous[5][1]["stem"] == "队列遵循＿＿＿＿原则。"
    assert all("上一版完整试卷" in call["instructions"] for call in batches[3:])
