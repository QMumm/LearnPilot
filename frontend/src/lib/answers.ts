import type { Question, QuestionDetail } from "../api/types";
import { QUESTION_TYPE_LABELS, formatNumber } from "./utils";

export function blankCount(question: Question): number {
  const stem = question.stem ?? "";
  const groups = stem.match(/[＿_]{2,}/g);
  if (groups && groups.length > 0) return groups.length;
  const hint = stem.match(/（\s*(\d+)\s*空\s*）/);
  if (hint) return Math.max(1, Number(hint[1]));
  return 1;
}

export function optionText(question: Question, key: string): string {
  const option = (question.options ?? []).find((item) => item.key === key);
  return option ? option.text : key;
}

export function correctKeys(question: QuestionDetail): string[] {
  const answer = question.answer ?? {};
  if (question.type === "single") {
    const value = answer.value;
    return typeof value === "string" ? [value] : [];
  }
  if (question.type === "multiple") {
    const values = answer.values;
    return Array.isArray(values) ? values.map(String) : [];
  }
  if (question.type === "truefalse") {
    return [answer.value ? "T" : "F"];
  }
  return [];
}

// Keep saved responses consistent with the server's accepted judgment values.
export function trueFalseKey(value: unknown): "T" | "F" | undefined {
  if (value === true || value === 1) return "T";
  if (value === false || value === 0) return "F";
  if (typeof value !== "string") return undefined;
  const normalized = value.trim().toLowerCase();
  if (["true", "t", "1", "正确", "对", "是"].includes(normalized)) return "T";
  if (["false", "f", "0", "错误", "错", "否"].includes(normalized)) return "F";
  return undefined;
}

export function selectedKeys(question: Question, response: Record<string, unknown> | undefined): string[] {
  if (!response) return [];
  if (question.type === "truefalse") {
    const key = trueFalseKey(response.value);
    return key ? [key] : [];
  }
  if (question.type === "single") {
    const value = response.value;
    if (typeof value === "string") return [value];
    if (typeof value === "boolean") return [value ? "T" : "F"];
    return [];
  }
  if (question.type === "multiple") {
    const values = response.values;
    return Array.isArray(values) ? values.map(String) : [];
  }
  return [];
}

export function correctAnswerText(question: QuestionDetail): string {
  const answer = question.answer ?? {};
  switch (question.type) {
    case "single": {
      const key = String(answer.value ?? "");
      return `${key}. ${optionText(question, key)}`;
    }
    case "multiple": {
      const keys = Array.isArray(answer.values) ? answer.values.map(String) : [];
      return keys.map((key) => `${key}. ${optionText(question, key)}`).join("\n");
    }
    case "truefalse":
      return answer.value ? "正确" : "错误";
    case "fill": {
      const blanks = answer.blanks;
      if (!Array.isArray(blanks)) return "";
      return blanks
        .map((candidates, index) => `第 ${index + 1} 空：${(candidates as string[]).join(" / ")}`)
        .join("\n");
    }
    default: {
      const model = answer.model_answer;
      const points = answer.key_points;
      const lines: string[] = [];
      if (typeof model === "string" && model.trim()) lines.push(model.trim());
      if (Array.isArray(points) && points.length > 0) {
        lines.push(`要点：${points.map(String).join("；")}`);
      }
      return lines.join("\n");
    }
  }
}

export function studentAnswerText(
  question: Question,
  response: Record<string, unknown> | undefined,
): string {
  if (!response) return "（未作答）";
  switch (question.type) {
    case "single": {
      const key = String(response.value ?? "");
      return key ? `${key}. ${optionText(question, key)}` : "（未作答）";
    }
    case "multiple": {
      const values = Array.isArray(response.values) ? response.values.map(String) : [];
      return values.length ? values.map((key) => `${key}. ${optionText(question, key)}`).join("\n") : "（未作答）";
    }
    case "truefalse": {
      const value = response.value;
      if (value === undefined || value === null || (typeof value === "string" && !value.trim())) return "（未作答）";
      const key = trueFalseKey(value);
      return key === "T" ? "正确" : key === "F" ? "错误" : "（无效作答）";
    }
    case "fill": {
      const blanks = Array.isArray(response.blanks) ? response.blanks : [];
      if (blanks.length === 0) return "（未作答）";
      return blanks.map((blank, index) => `第 ${index + 1} 空：${String(blank ?? "").trim() || "（空）"}`).join("\n");
    }
    default: {
      const text = typeof response.text === "string" ? response.text.trim() : "";
      return text || "（未作答）";
    }
  }
}

export function typeLabel(question: Question): string {
  return QUESTION_TYPE_LABELS[question.type] ?? question.type;
}

export function scoreText(score: number | null | undefined, points: number): string {
  if (score === null || score === undefined) return `— / ${formatNumber(points)}`;
  return `${formatNumber(score)} / ${formatNumber(points)}`;
}

export function rubricHits(feedback: Record<string, unknown> | undefined) {
  const hits = feedback?.rubric_hits;
  if (!Array.isArray(hits)) return [];
  return hits as { point: string; hit: boolean; comment?: string }[];
}

export function feedbackText(feedback: Record<string, unknown> | undefined): string {
  if (!feedback) return "";
  for (const key of ["comment", "detail", "gaps", "strengths"]) {
    const value = feedback[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}
