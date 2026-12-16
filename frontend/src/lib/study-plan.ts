import type { StatsOverview } from "../api/types";

export type StudyStep = { title: string; reason: string; action: string; to: string };

// Recommendations are read-only. Starting a new exam or training still requires confirmation.
export function studyPlan(data: StatsOverview): StudyStep[] {
  const steps: StudyStep[] = [];
  if (data.resume_attempt_id) {
    steps.push({ title: "继续上次的考试", reason: "你还有未交卷的试卷，限时考试的计时会继续。",
      action: "继续作答", to: "/attempts/" + data.resume_attempt_id + "/play" });
  }
  if (data.due_review_count) {
    steps.push({ title: "复习 " + data.due_review_count + " 道到期错题", reason: "先独立作答，再核对解析。系统会根据结果安排下次复习。",
      action: "开始复习", to: "/reviews" });
  }
  const focus = data.weakest?.find((item) => item.attempts > 0 && item.score < 70);
  if (data.resume_training_id) {
    steps.push({ title: "完成上次的专项训练", reason: "接着上次的进度练习，每道题都会更新掌握度。",
      action: "继续训练", to: "/training/" + data.resume_training_id });
  } else if (focus && data.ready_material_count) {
    steps.push({ title: "巩固「" + focus.kp_name + "」", reason: "掌握度 " + Number(focus.score.toFixed(1)) + " 分。结合知识点权重和失分情况，建议优先练习。",
      action: "选择训练强度", to: "/weakness?focus=" + encodeURIComponent(focus.kp_id) });
  }
  if (data.unstarted_exam_id) {
    steps.push({ title: "试试还没做过的试卷", reason: "已有试卷可以作答，完成后再看哪些知识点需要巩固。",
      action: "查看试卷", to: "/exams/" + data.unstarted_exam_id });
  } else if (!data.resume_attempt_id) {
    const generating = data.recent_exams?.find((exam) => exam.status === "generating");
    if (generating) {
      steps.push({ title: "试卷正在生成", reason: "可以先查看出卷进度，完成后再开始作答。", action: "查看进度", to: "/exams/" + generating.id });
    } else if (data.ready_material_count) {
      const missing = data.kp_count - data.measured_kp_count;
      steps.push({ title: data.measured_kp_count ? "用新题检验掌握情况" : "做一次自测，找出薄弱点",
        reason: missing > 0 ? "还有 " + missing + " 个知识点未测，出卷时可优先选择这些内容。" : "选择本次的复习范围和题型，再用新题验证学习效果。",
        action: "配置自测卷", to: "/exams/new" });
    } else if (data.material_count) {
      steps.push({ title: data.processing_material_count ? "资料正在解析" : "检查资料解析结果", reason: "资料就绪后就能用它出题。",
        action: "查看资料", to: "/materials" });
    } else {
      steps.push({ title: "从一份课件开始", reason: "导入课程讲义或粘贴笔记，提取知识点后就能设置自测范围。",
        action: "选择资料", to: "/materials?import=1" });
    }
  }
  return steps.slice(0, 3);
}
