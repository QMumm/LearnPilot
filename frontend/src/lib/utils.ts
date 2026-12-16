import type { QuestionType } from "../api/types";

export function cn(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

const DATE_FORMATTER = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatDate(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return DATE_FORMATTER.format(date);
}

export function formatRelative(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso).getTime();
  if (Number.isNaN(date)) return "—";
  const diff = Date.now() - date;
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} 天前`;
  return formatDate(iso);
}

export function formatDuration(seconds: number): string {
  if (!seconds || seconds < 0) return "—";
  const mins = Math.floor(seconds / 60);
  const secs = Math.round(seconds % 60);
  if (mins >= 60) {
    const hours = Math.floor(mins / 60);
    return `${hours} 时 ${mins % 60} 分`;
  }
  return `${mins} 分 ${String(secs).padStart(2, "0")} 秒`;
}

export function formatClock(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatPercent(value: number, digits = 0): string {
  if (!Number.isFinite(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatNumber(value: number, digits = 1): string {
  if (!Number.isFinite(value)) return "—";
  return value.toFixed(digits);
}

export function formatFileSize(bytes: number): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function truncate(text: string, limit: number): string {
  if (!text) return "";
  return text.length <= limit ? text : `${text.slice(0, limit - 1)}…`;
}

export const QUESTION_TYPE_LABELS: Record<QuestionType, string> = {
  single: "单选题",
  multiple: "多选题",
  truefalse: "判断题",
  fill: "填空题",
  short: "简答题",
  calc: "计算分析",
};

export const QUESTION_TYPE_HINTS: Record<QuestionType, string> = {
  single: "四选一，考察概念辨析",
  multiple: "多选且需完全正确",
  truefalse: "判断表述正误",
  fill: "按空补全关键词",
  short: "按评分要点作答",
  calc: "写出推导或计算步骤",
};

export const DIFFICULTY_LABELS: Record<number, string> = {
  1: "入门",
  2: "基础",
  3: "进阶",
  4: "挑战",
  5: "压轴",
};

export const TAG_TONES: Record<string, "danger" | "gold" | "jade" | "neutral" | "accent"> = {
  概念混淆: "danger",
  计算失误: "gold",
  审题偏差: "gold",
  记忆遗忘: "neutral",
  知识缺口: "danger",
  方法不熟: "accent",
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "排队中",
  parsing: "解析中",
  extracting: "抽取知识点",
  ready: "已就绪",
  failed: "失败",
  generating: "生成中",
  active: "进行中",
  completed: "已完成",
  in_progress: "作答中",
  submitted: "已交卷",
  grading: "判分中",
  graded: "已判分",
  grading_failed: "判分异常",
};

export function examStatusLabel(status: string): string {
  if (status === "failed") return "生成失败";
  return STATUS_LABELS[status] ?? status;
}

export function trainingStatusLabel(status: string): string {
  if (status === "failed") return "生成失败";
  return STATUS_LABELS[status] ?? status;
}

export const ERROR_TAG_ORDER = [
  "概念混淆",
  "知识缺口",
  "方法不熟",
  "计算失误",
  "记忆遗忘",
  "审题偏差",
];

export function masteryTone(score: number): "jade" | "gold" | "danger" | "neutral" {
  if (score >= 80) return "jade";
  if (score >= 60) return "gold";
  if (score > 0) return "danger";
  return "neutral";
}

export function difficultyDots(difficulty: number): number {
  return Math.min(5, Math.max(1, Math.round(difficulty || 1)));
}

export function answerIsEmpty(response: Record<string, unknown> | undefined | null): boolean {
  if (!response) return true;
  const value = response.value;
  if (typeof value === "string" && value.trim()) return false;
  if (typeof value === "boolean") return false;
  const values = response.values;
  if (Array.isArray(values) && values.length > 0) return false;
  const blanks = response.blanks;
  if (Array.isArray(blanks) && blanks.some((item) => String(item ?? "").trim())) return false;
  const text = response.text;
  if (typeof text === "string" && text.trim()) return false;
  return true;
}
