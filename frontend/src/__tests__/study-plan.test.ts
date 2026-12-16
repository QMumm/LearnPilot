import { describe, expect, it } from "vitest";
import type { StatsOverview } from "../api/types";
import { studyPlan } from "../lib/study-plan";

const blank: StatsOverview = {
  subject_count: 1, material_count: 0, ready_material_count: 0, processing_material_count: 0,
  kp_count: 0, measured_kp_count: 0, weak_kp_count: 0, overall_mastery: 0,
  resume_attempt_id: null, resume_training_id: null, unstarted_exam_id: null,
  exam_count: 0, attempt_count: 0, average_accuracy: 0, due_review_count: 0,
  weakest: [], recent_exams: [], tag_distribution: {}, provider_label: "", offline: true,
};
const ready = { ...blank, material_count: 1, ready_material_count: 1, kp_count: 8 };
const point = { kp_id: "k1", kp_name: "极限", score: 60, attempts: 2, importance: 0.7,
  correct: 1, trend: [], last_practiced_at: null, level: "待巩固" };

describe("今日学习建议", () => {
  it("依次给出导入、等待解析、初次自测和未作答试卷入口", () => {
    expect(studyPlan(blank)[0].to).toBe("/materials?import=1");
    expect(studyPlan({ ...blank, material_count: 1, processing_material_count: 1 })[0].title).toContain("正在解析");
    expect(studyPlan({ ...blank, material_count: 1 })[0].title).toContain("检查");
    expect(studyPlan(ready)[0].to).toBe("/exams/new");
    expect(studyPlan({ ...ready, unstarted_exam_id: "e" })[0].to).toBe("/exams/e");
  });
  it("优先继续考试、到期复习和未完成训练，最多三项", () => {
    const steps = studyPlan({ ...ready, resume_attempt_id: "a", due_review_count: 5,
      resume_training_id: "t", weakest: [point], unstarted_exam_id: "e" });
    expect(steps.map((step) => step.to)).toEqual(["/attempts/a/play", "/reviews", "/training/t"]);
  });
  it("排除未测和达标项，链接到实际薄弱知识点", () => {
    const steps = studyPlan({ ...ready, measured_kp_count: 2, weakest: [
      { ...point, kp_id: "untested", attempts: 0 }, { ...point, kp_id: "ok", score: 70 }, point,
    ] });
    expect(steps[0].to).toBe("/weakness?focus=k1");
    expect(steps[1].reason).toContain("6 个知识点未测");
  });
});
