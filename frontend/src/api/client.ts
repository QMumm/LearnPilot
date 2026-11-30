import type {
  Answer,
  AppSettings,
  Attempt,
  AttemptDetail,
  AttemptReport,
  Diagnostics,
  Exam,
  ExamCreatePayload,
  ExamDetail,
  Job,
  KnowledgePoint,
  Material,
  MaterialDetail,
  QuestionDetail,
  ReviewAnswerResult,
  ReviewCardDetail,
  ReviewFilters,
  ReviewList,
  StatsOverview,
  Subject,
  TrainingSession,
} from "./types";

const BASE = "/api";

export class ApiError extends Error {
  status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseError(response: Response): Promise<string> {
  try {
    const body = await response.json();
    const detail = body?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item: { loc?: unknown[]; msg?: string }) =>
          `${(item.loc ?? []).slice(1).join(".") || "参数"}：${item.msg ?? "无效"}`,
        )
        .join("；");
    }
    return JSON.stringify(body);
  } catch {
    return response.statusText || `请求失败（${response.status}）`;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: {
        ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(init?.headers ?? {}),
      },
    });
  } catch (error) {
    throw new ApiError(0, `无法连接后端服务：${(error as Error).message}`);
  }
  if (!response.ok) {
    throw new ApiError(response.status, await parseError(response));
  }
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

function query(params: Record<string, string | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, value);
  }
  const out = search.toString();
  return out ? `?${out}` : "";
}

export const api = {
  // ── meta ───────────────────────────────────────────────
  health: () => request<{ status: string }>("/health"),
  overview: () => request<StatsOverview>("/stats/overview"),
  settings: () => request<AppSettings>("/settings"),
  updateSettings: (payload: Record<string, unknown>) =>
    request<AppSettings>("/settings", { method: "PUT", body: JSON.stringify(payload) }),
  testSettings: () =>
    request<{ ok: boolean; message: string; latency_ms?: number }>("/settings/test", {
      method: "POST",
    }),

  // ── subjects ───────────────────────────────────────────
  subjects: () => request<Subject[]>("/subjects"),
  createSubject: (payload: { name: string; description?: string; color?: string }) =>
    request<Subject>("/subjects", { method: "POST", body: JSON.stringify(payload) }),
  deleteSubject: (id: string) => request<void>(`/subjects/${id}`, { method: "DELETE" }),
  subjectKnowledgePoints: (id: string) =>
    request<KnowledgePoint[]>(`/subjects/${id}/knowledge-points`),

  // ── materials ──────────────────────────────────────────
  materials: (subjectId?: string) => request<Material[]>(`/materials${query({ subject_id: subjectId })}`),
  material: (id: string) => request<MaterialDetail>(`/materials/${id}`),
  uploadMaterials: (subjectId: string, files: File[]) => {
    const form = new FormData();
    form.set("subject_id", subjectId);
    for (const file of files) form.append("files", file);
    return request<Material[]>("/materials", { method: "POST", body: form });
  },
  pasteMaterial: (payload: { subject_id: string; title: string; text: string }) =>
    request<Material>("/materials/paste", { method: "POST", body: JSON.stringify(payload) }),
  reparseMaterial: (id: string) =>
    request<Material>(`/materials/${id}/reparse`, { method: "POST" }),
  deleteMaterial: (id: string) => request<void>(`/materials/${id}`, { method: "DELETE" }),

  // ── exams ──────────────────────────────────────────────
  exams: (subjectId?: string) => request<Exam[]>(`/exams${query({ subject_id: subjectId })}`),
  exam: (id: string) => request<ExamDetail>(`/exams/${id}`),
  createExam: (payload: ExamCreatePayload) =>
    request<Exam>("/exams", { method: "POST", body: JSON.stringify(payload) }),
  deleteExam: (id: string) => request<void>(`/exams/${id}`, { method: "DELETE" }),
  regenerateExam: (id: string) => request<Exam>(`/exams/${id}/regenerate`, { method: "POST" }),
  reviewExam: (id: string) =>
    request<Exam & { questions: QuestionDetail[] }>(`/exams/${id}/review`),
  startAttempt: (examId: string) =>
    request<AttemptDetail>(`/exams/${examId}/attempts`, { method: "POST" }),

  // ── attempts ───────────────────────────────────────────
  attempt: (id: string) => request<AttemptDetail>(`/attempts/${id}`),
  saveAnswer: (attemptId: string, questionId: string, response: Record<string, unknown>) =>
    request<Attempt>(`/attempts/${attemptId}/answers/${questionId}`, {
      method: "PATCH",
      body: JSON.stringify({ response }),
    }),
  submitAttempt: (attemptId: string) =>
    request<Attempt>(`/attempts/${attemptId}/submit`, { method: "POST" }),
  report: (attemptId: string) => request<AttemptReport>(`/attempts/${attemptId}/report`),
  manualGrade: (attemptId: string, questionId: string, score: number, feedback: string) =>
    request<Attempt>(`/attempts/${attemptId}/answers/${questionId}/grade`, {
      method: "POST",
      body: JSON.stringify({ score, feedback }),
    }),

  // ── mistake notebook & spaced review ───────────────────
  reviews: (subjectId: string, filters: ReviewFilters = {}) =>
    request<ReviewList>(`/reviews${query({
      subject_id: subjectId,
      status: filters.status ?? "due",
      query: filters.query,
      page: String(filters.page ?? 1),
      page_size: String(filters.page_size ?? 20),
    })}`),
  reviewCard: (id: string) => request<ReviewCardDetail>(`/reviews/${id}`),
  answerReview: (id: string, response: Record<string, unknown>, expectedReviewCount: number) =>
    request<ReviewAnswerResult>(`/reviews/${id}/answer`, {
      method: "POST",
      body: JSON.stringify({ response, expected_review_count: expectedReviewCount }),
    }),

  // ── diagnostics & training ─────────────────────────────
  diagnostics: (subjectId: string) =>
    request<Diagnostics>(`/diagnostics${query({ subject_id: subjectId })}`),
  trainingSessions: (subjectId?: string) =>
    request<TrainingSession[]>(`/training/sessions${query({ subject_id: subjectId })}`),
  trainingSession: (id: string) => request<TrainingSession>(`/training/sessions/${id}`),
  createTraining: (payload: {
    subject_id: string;
    source_attempt_id?: string | null;
    kp_ids: string[];
    mode: "explain_heavy" | "balanced" | "drill_heavy";
    item_count: number;
  }) =>
    request<TrainingSession>("/training/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  answerTrainingItem: (sessionId: string, itemId: string, response: Record<string, unknown>) =>
    request<TrainingSession>(`/training/sessions/${sessionId}/items/${itemId}/answer`, {
      method: "POST",
      body: JSON.stringify({ response }),
    }),

  // ── jobs ───────────────────────────────────────────────
  job: (id: string) => request<Job>(`/jobs/${id}`),
  latestJob: (kind: string, refId: string) =>
    request<Job | null>(`/jobs/latest${query({ kind, ref_id: refId })}`),
};

export type { Answer };
