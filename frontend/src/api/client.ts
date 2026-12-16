import type {
  Answer,
  AppSettings,
  AuthUser,
  CapacitySnapshot,
  ChapterOption,
  Attempt,
  AttemptDetail,
  AttemptReport,
  Diagnostics,
  Exam,
  ExamCreatePayload,
  ExamDetail,
  GradeRevision,
  Job,
  KnowledgePoint,
  Material,
  MaterialDetail,
  OcrReview,
  QuestionDetail,
  QuestionIssue,
  QuestionSources,
  ReviewAnswerResult,
  ReviewCardDetail,
  ReviewFilters,
  ReviewList,
  ReviewSchedule,
  SettingsInput,
  StatsOverview,
  WeeklyReport,
  StudyCalendar,
  StudyChange,
  Subject,
  TrainingSession,
  RetestTopic,
} from "./types";

const BASE = "/api";
export const AUTH_EXPIRED_EVENT = "learnpilot:auth-expired";
let confirmedIdentity: string | null = null;

// Keep this per document: shared storage may already belong to a newer login in
// another tab while this page still contains the previous account's forms.
export function setConfirmedIdentity(id: string | null) {
  confirmedIdentity = id;
}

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

async function requestResponse(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: {
        ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(init?.headers ?? {}),
        ...(confirmedIdentity && !["/auth/status", "/auth/login"].includes(path)
          ? { "X-LearnPilot-User": confirmedIdentity } : {}),
      },
    });
  } catch (error) {
    throw new ApiError(0, `无法连接后端服务：${(error as Error).message}`);
  }
  if (!response.ok) {
    if (response.status === 401 && !["/auth/status", "/auth/me", "/auth/login"].includes(path) && typeof window !== "undefined") {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    }
    throw new ApiError(response.status, await parseError(response));
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await requestResponse(path, init);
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
  authStatus: () => request<{ enabled: boolean }>("/auth/status"),
  me: () => request<AuthUser>("/auth/me"),
  login: (payload: { username: string; password: string }) =>
    request<AuthUser>("/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  users: () => request<AuthUser[]>("/auth/users"),
  capacity: () => request<CapacitySnapshot>("/auth/capacity"),
  createUser: (payload: { username: string; password: string }) =>
    request<AuthUser>("/auth/users", { method: "POST", body: JSON.stringify(payload) }),
  disableUser: (id: string) => request<AuthUser>(`/auth/users/${id}/disable`, { method: "POST" }),
  changePassword: (payload: { current_password: string; new_password: string }) =>
    request<void>("/auth/password", { method: "PUT", body: JSON.stringify(payload) }),
  reviewSchedule: () => request<ReviewSchedule>("/settings/review"),
  updateReviewSchedule: (payload: ReviewSchedule) =>
    request<ReviewSchedule>("/settings/review", { method: "PUT", body: JSON.stringify(payload) }),
  retryJob: (id: string) => request<Job>(`/jobs/${id}/retry`, { method: "POST" }),
  // ── meta ───────────────────────────────────────────────
  health: () => request<{ status: string }>("/health"),
  overview: (subjectId?: string) =>
    request<StatsOverview>(`/stats/overview${query({ subject_id: subjectId })}`),
  weekly: (subjectId: string, weeksAgo: number, zone: string, pairPage = 1) =>
    request<WeeklyReport>("/stats/weekly" + query({
      subject_id: subjectId, weeks_ago: String(weeksAgo), time_zone: zone, pair_page: String(pairPage),
    })),
  settings: () => request<AppSettings>("/settings"),
  updateSettings: (payload: SettingsInput) =>
    request<AppSettings>("/settings", { method: "PUT", body: JSON.stringify(payload) }),
  testSettings: (payload?: SettingsInput) =>
    request<{ ok: boolean; message: string; model?: string; latency_ms?: number }>("/settings/test", {
      method: "POST",
      body: payload === undefined ? undefined : JSON.stringify(payload),
    }),

  // ── subjects ───────────────────────────────────────────
  subjects: () => request<Subject[]>("/subjects"),
  studyChapters: (id: string, q: string, offset: number) =>
    request<ChapterOption[]>("/subjects/" + id + "/study-plan/chapters" + query({ q, offset: String(offset) })),
  changeStudyPlan: (id: string, change: StudyChange) => {
    const path = "/subjects/" + id + "/study-plan";
    if ("chunk_id" in change) {
      const { chunk_id, ...data } = change;
      return request<StudyCalendar>(path + "/chapters/" + chunk_id, { method: "PATCH", body: JSON.stringify(data) });
    }
    return request<StudyCalendar>(path, { method: "PUT", body: JSON.stringify(change) });
  },
  createSubject: (payload: { name: string; description?: string; color?: string }) =>
    request<Subject>("/subjects", { method: "POST", body: JSON.stringify(payload) }),
  updateSubject: (id: string, payload: { name?: string; description?: string; color?: string }) =>
    request<Subject>(`/subjects/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteSubject: (id: string) => request<void>(`/subjects/${id}`, { method: "DELETE" }),
  subjectKnowledgePoints: (id: string) =>
    request<KnowledgePoint[]>(`/subjects/${id}/knowledge-points`),

  // ── materials ──────────────────────────────────────────
  materials: (subjectId?: string) => request<Material[]>(`/materials${query({ subject_id: subjectId })}`),
  material: (id: string) => request<MaterialDetail>(`/materials/${id}`),
  ocr: (id: string) => request<OcrReview>("/materials/" + id + "/ocr"),
  startOcr: (id: string) => request<OcrReview>("/materials/" + id + "/ocr", { method: "POST" }),
  ocrPage: async (id: string, page: number) => {
    const response = await requestResponse("/materials/" + id + "/ocr/pages/" + page);
    if (response.headers.get("Content-Type") !== "image/jpeg") throw new Error("无法读取原页预览");
    return response.blob();
  },
  editOcr: (id: string, revision: number, pages: string[], confirm: boolean) =>
    request<OcrReview>("/materials/" + id + "/ocr" + (confirm ? "/confirm" : ""), {
      method: confirm ? "POST" : "PUT",
      body: JSON.stringify({ revision, pages, ...(confirm ? { confirmed: true } : {}) }),
    }),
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
  updateMaterial: (id: string, payload: { title: string }) =>
    request<Material>(`/materials/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteMaterial: (id: string) => request<void>(`/materials/${id}`, { method: "DELETE" }),

  // ── exams ──────────────────────────────────────────────
  exams: (subjectId?: string) => request<Exam[]>(`/exams${query({ subject_id: subjectId })}`),
  exam: (id: string) => request<ExamDetail>(`/exams/${id}`),
  examPdf: async (id: string): Promise<{ blob: Blob; filename: string }> => {
    const response = await requestResponse(`/exams/${id}/pdf`);
    if (!response.headers.get("Content-Type")?.toLowerCase().startsWith("application/pdf")) {
      throw new ApiError(response.status, "服务器未返回 PDF 文件，请稍后重试");
    }
    const encoded = response.headers.get("Content-Disposition")?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
    let filename = "试卷.pdf";
    if (encoded) {
      try { filename = decodeURIComponent(encoded); } catch { /* Keep a usable name if a proxy damages the header. */ }
    }
    return { blob: await response.blob(), filename };
  },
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
  solutionsShown: (attemptId: string, questionId?: string) =>
    request<void>(`/attempts/${attemptId}/solutions-shown${query({ question_id: questionId })}`, { method: "POST" }),
  questionSources: (attemptId: string, questionId: string) =>
    request<QuestionSources>(`/attempts/${attemptId}/questions/${questionId}/sources`),
  gradeHistory: (attemptId: string, questionId: string, before?: number) =>
    request<GradeRevision[]>(`/attempts/${attemptId}/questions/${questionId}/revisions${query({ before: before?.toString() })}`),
  updateIssue: (attemptId: string, questionId: string, issue: Omit<QuestionIssue, "updated_at"> | null) =>
    request<QuestionIssue | undefined>(`/attempts/${attemptId}/questions/${questionId}/issue`,
      issue ? { method: "PUT", body: JSON.stringify(issue) } : { method: "DELETE" }),
  manualGrade: (attemptId: string, questionId: string, score: number, feedback: string, expectedRevision: number) =>
    request<Attempt>(`/attempts/${attemptId}/answers/${questionId}/grade`, {
      method: "POST",
      body: JSON.stringify({ score, feedback, expected_revision: expectedRevision }),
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
  retests: (subjectId: string) => request<RetestTopic[]>(`/training/retests${query({ subject_id: subjectId })}`),
  trainingSession: (id: string) => request<TrainingSession>(`/training/sessions/${id}`),
  createTraining: (payload: {
    subject_id: string;
    source_attempt_id?: string | null;
    kp_ids: string[];
    mode: "explain_heavy" | "balanced" | "drill_heavy";
    item_count?: number;
    difficulty?: number;
    adaptive?: boolean;
    retest_answer_id?: string;
  }) =>
    request<TrainingSession>("/training/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteTraining: (id: string) =>
    request<void>(`/training/sessions/${id}`, { method: "DELETE" }),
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
