import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { api, ApiError } from "./client";
import { createOnce } from "../lib/generation-request";
import type { AttemptReport, ExamCreatePayload, QuestionIssue, ReviewAnswerResult, ReviewFilters, TrainingSession } from "./types";

export const qk = {
  subjects: ["subjects"] as const,
  overview: ["overview"] as const,
  overviewScoped: (subjectId?: string) => ["overview", subjectId ?? "all"] as const,
  settings: ["settings"] as const,
  materialsRoot: ["materials"] as const,
  materials: (subjectId?: string) => ["materials", subjectId ?? "all"] as const,
  material: (id: string) => ["material", id] as const,
  examsRoot: ["exams"] as const,
  exams: (subjectId?: string) => ["exams", subjectId ?? "all"] as const,
  exam: (id: string) => ["exam", id] as const,
  attempt: (id: string) => ["attempt", id] as const,
  report: (id: string) => ["report", id] as const,
  diagnostics: (subjectId: string) => ["diagnostics", subjectId] as const,
  trainingsRoot: ["trainings"] as const,
  trainings: (subjectId?: string) => ["trainings", subjectId ?? "all"] as const,
  training: (id: string) => ["training", id] as const,
  reviews: (subjectId?: string, filters: ReviewFilters = {}) =>
    ["reviews", subjectId ?? "all", filters.status ?? "due", filters.query ?? "", filters.page ?? 1, filters.page_size ?? 20] as const,
  review: (id: string) => ["review", id] as const,
};

function invalidate(qc: QueryClient, keys: ReadonlyArray<readonly unknown[]>) {
  for (const key of keys) void qc.invalidateQueries({ queryKey: key });
}

export function invalidateRetryQueries(qc: QueryClient, kind: string, refId?: string) {
  if (refId && kind === "grade_attempt") {
    invalidate(qc, [
      qk.attempt(refId),
      qk.report(refId),
      qk.overview,
      ["reviews"],
      ["review"],
      ["diagnostics"],
    ]);
    return;
  }

  if (refId && kind === "training_plan") {
    invalidate(qc, [qk.training(refId), qk.trainingsRoot, qk.overview]);
    return;
  }

  // Unknown job kinds may affect data outside the mappings above.
  void qc.invalidateQueries();
}

export function useRetryTask(kind: string, refId?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      if (!refId) throw new Error("学习记录不存在");
      const job = await api.latestJob(kind, refId);
      if (!job) throw new Error("未找到任务记录，请刷新页面后重试");
      return api.retryJob(job.id);
    },
    onSuccess: () => invalidateRetryQueries(qc, kind, refId),
  });
}

// ── subjects ────────────────────────────────────────────────
export function useSubjects() {
  return useQuery({ queryKey: qk.subjects, queryFn: api.subjects });
}

export function useCreateSubject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.createSubject,
    onSuccess: () => invalidate(qc, [qk.subjects, qk.overview]),
  });
}

export function useUpdateSubject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string; name?: string; description?: string; color?: string }) =>
      api.updateSubject(id, payload),
    onSuccess: () => invalidate(qc, [qk.subjects, qk.overview, ["diagnostics"]]),
  });
}

export function useDeleteSubject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteSubject,
    onSuccess: () =>
      invalidate(qc, [
        qk.subjects,
        qk.overview,
        qk.materialsRoot,
        ["material"],
        qk.examsRoot,
        ["exam"],
        ["attempt"],
        ["report"],
        qk.trainingsRoot,
        ["training"],
        ["reviews"],
        ["review"],
        ["diagnostics"],
        ["knowledge-points"],
      ]),
  });
}

export function useSubjectKnowledgePoints(subjectId?: string) {
  return useQuery({
    queryKey: ["knowledge-points", subjectId ?? ""] as const,
    queryFn: () => api.subjectKnowledgePoints(subjectId!),
    enabled: Boolean(subjectId),
  });
}

// ── overview & settings ─────────────────────────────────────
export function useOverview(subjectId?: string, enabled = true, watchProgress = false) {
  return useQuery({
    queryKey: subjectId ? qk.overviewScoped(subjectId) : qk.overview,
    queryFn: () => api.overview(subjectId),
    enabled,
    refetchOnWindowFocus: (query) => {
      const plan = query.state.data?.study_plan;
      return plan && !plan.paused && Date.parse(plan.refresh_at) <= Date.now() ? "always" : false;
    },
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!watchProgress || query.state.error) return false;
      if (data?.processing_material_count || data?.recent_exams?.some((exam) => exam.status === "generating")) return 5000;
      const plan = data?.study_plan;
      if (!plan || plan.paused || plan.days_left < 0) return false;
      const remaining = Date.parse(plan.refresh_at) - Date.now();
      return remaining > 0 ? remaining + 500 : 60_000;
    },
  });
}

export function useSettings() {
  return useQuery({ queryKey: qk.settings, queryFn: api.settings });
}

export function useUpdateSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.updateSettings,
    onSuccess: async (data) => {
      await qc.cancelQueries({ queryKey: qk.settings, exact: true });
      qc.setQueryData(qk.settings, data);
      void qc.invalidateQueries({ queryKey: qk.overview });
    },
  });
}

export function useTestSettings() {
  return useMutation({ mutationFn: api.testSettings });
}

// ── materials ───────────────────────────────────────────────
export function useMaterials(subjectId?: string, enabled = true) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: qk.materials(subjectId),
    queryFn: () => api.materials(subjectId),
    enabled,
    refetchInterval: (q) => {
      const rows = q.state.data;
      if (!rows) return false;
      const busy = rows.some((row) => (row.status !== "ready" && row.status !== "failed") ||
        row.ocr_status === "queued" || row.ocr_status === "running");
      return busy ? 1500 : false;
    },
  });
  const busy = Boolean(query.data?.some((row) => row.status !== "ready" && row.status !== "failed"));
  const wasBusy = useRef(false);
  useEffect(() => {
    if (busy) {
      wasBusy.current = true;
    } else if (wasBusy.current && query.data) {
      wasBusy.current = false;
      invalidate(qc, [qk.overview, qk.subjects, ["knowledge-points"], ["diagnostics"]]);
    }
  }, [qc, busy, query.data]);
  return query;
}

export function useMaterial(id?: string) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: qk.material(id ?? ""),
    queryFn: () => api.material(id!),
    enabled: Boolean(id),
    refetchInterval: (q) => {
      const status = q.state.data?.status;
      if (!status) return false;
      return status === "ready" || status === "failed" ? false : 1200;
    },
  });
  const status = query.data?.status;
  const wasBusy = useRef<string | null>(null);
  useEffect(() => {
    if (!id || !status) return;
    if (status !== "ready" && status !== "failed") {
      wasBusy.current = id;
    } else if (wasBusy.current === id) {
      wasBusy.current = null;
      void qc.invalidateQueries({ queryKey: qk.materialsRoot, refetchType: "all" });
      invalidate(qc, [qk.overview, qk.subjects, ["knowledge-points"], ["diagnostics"]]);
    }
  }, [qc, id, status]);
  return query;
}

export function useUploadMaterials() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ subjectId, files }: { subjectId: string; files: File[] }) =>
      api.uploadMaterials(subjectId, files),
    onSuccess: () => invalidate(qc, [qk.materialsRoot, qk.overview, qk.subjects]),
  });
}

export function usePasteMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.pasteMaterial,
    onSuccess: () => invalidate(qc, [qk.materialsRoot, qk.overview, qk.subjects]),
  });
}

export function useReparseMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.reparseMaterial,
    onSuccess: (data) =>
      invalidate(qc, [qk.material(data.id), qk.materialsRoot, qk.overview]),
  });
}

export function useUpdateMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) => api.updateMaterial(id, { title }),
    onSuccess: (data) =>
      invalidate(qc, [qk.material(data.id), qk.materialsRoot, qk.overview]),
  });
}

export function useDeleteMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteMaterial,
    onSuccess: (_data, id) =>
      invalidate(qc, [qk.material(id), qk.materialsRoot, qk.overview, qk.subjects, ["knowledge-points"], ["diagnostics"]]),
  });
}

// ── exams & attempts ────────────────────────────────────────
export function useExams(subjectId?: string, enabled = true) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: qk.exams(subjectId),
    queryFn: () => api.exams(subjectId),
    enabled,
    refetchInterval: (q) => {
      const rows = q.state.data;
      if (!rows) return false;
      return rows.some((row) => row.status === "generating") ? 1500 : false;
    },
  });
  const busy = Boolean(query.data?.some((row) => row.status === "generating"));
  const wasBusy = useRef(false);
  useEffect(() => {
    if (busy) {
      wasBusy.current = true;
    } else if (wasBusy.current && query.data) {
      wasBusy.current = false;
      invalidate(qc, [qk.overview, qk.subjects]);
    }
  }, [qc, busy, query.data]);
  return query;
}

export function useExam(id?: string) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: qk.exam(id ?? ""),
    queryFn: () => api.exam(id!),
    enabled: Boolean(id),
    refetchInterval: (q) => {
      const status = q.state.data?.status;
      return status === "generating" ? 1500 : false;
    },
  });
  const status = query.data?.status;
  const wasBusy = useRef<string | null>(null);
  useEffect(() => {
    if (!id || !status) return;
    if (status === "generating") {
      wasBusy.current = id;
    } else if (wasBusy.current === id) {
      wasBusy.current = null;
      invalidate(qc, [qk.examsRoot, qk.overview, qk.subjects]);
    }
  }, [qc, id, status]);
  return query;
}

export function useCreateExam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: ExamCreatePayload) => createOnce("exam", payload, api.createExam),
    onSuccess: () => invalidate(qc, [qk.examsRoot, qk.overview, qk.subjects]),
  });
}

export function useDeleteExam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteExam,
    onSuccess: (_data, id) =>
      invalidate(qc, [
        qk.exam(id),
        qk.examsRoot,
        qk.overview,
        qk.subjects,
        ["diagnostics"],
        ["attempt"],
        ["report"],
        ["reviews"],
        ["review"],
      ]),
  });
}

export function useRegenerateExam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.regenerateExam,
    onSuccess: (data) => invalidate(qc, [qk.exam(data.id), qk.examsRoot, qk.overview, ["reviews"], ["review"]]),
  });
}

export function useReviewExam(id?: string, enabled = true) {
  return useQuery({
    queryKey: [...qk.exam(id ?? ""), "review"],
    queryFn: () => api.reviewExam(id!),
    enabled: Boolean(id) && enabled,
    retry: false,
  });
}

export function useStartAttempt() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.startAttempt,
    onSuccess: (_data, examId) => invalidate(qc, [qk.exam(examId), qk.examsRoot, qk.overview]),
  });
}

export function useAttempt(id?: string) {
  return useQuery({
    queryKey: qk.attempt(id ?? ""),
    queryFn: () => api.attempt(id!),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.attempt.status;
      if (!status) return false;
      return status === "submitted" || status === "grading" ? 1200 : false;
    },
  });
}

export function useSaveAnswer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      attemptId,
      questionId,
      response,
    }: {
      attemptId: string;
      questionId: string;
      response: Record<string, unknown>;
    }) => api.saveAnswer(attemptId, questionId, response),
    onSuccess: (_data, vars) => {
      void qc.invalidateQueries({ queryKey: qk.attempt(vars.attemptId) });
    },
  });
}

export function useSubmitAttempt() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.submitAttempt,
    onSuccess: (data, attemptId) =>
      invalidate(qc, [
        qk.attempt(attemptId),
        qk.report(attemptId),
        qk.exam(data.exam_id),
        qk.examsRoot,
        qk.overview,
        ["reviews"],
        ["review"],
        ["diagnostics"],
      ]),
  });
}

export function useReport(attemptId?: string, enabled = true) {
  const qc = useQueryClient();
  const report = useQuery({
    queryKey: qk.report(attemptId ?? ""),
    queryFn: () => api.report(attemptId!),
    enabled: Boolean(attemptId) && enabled,
    refetchInterval: (query) => {
      const status = query.state.data?.attempt.status;
      if (!status) return false;
      return status === "submitted" || status === "grading" ? 1500 : false;
    },
  });
  const status = report.data?.attempt.status;
  const gradedAt = report.data?.attempt.graded_at;
  const examId = report.data?.exam.id;
  const wasBusy = useRef<string | null>(null);
  const lastGradedAt = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (!enabled || !attemptId || !status) return;
    if (status === "submitted" || status === "grading") {
      wasBusy.current = attemptId;
      return;
    }
    if (!examId || (status !== "graded" && status !== "grading_failed")) return;
    const transitioned = wasBusy.current === attemptId;
    const updated = lastGradedAt.current !== undefined && lastGradedAt.current !== gradedAt;
    lastGradedAt.current = gradedAt;
    if (!transitioned && !updated) return;
    wasBusy.current = null;
    // Submission invalidates caches before background grading finishes. Refresh
    // the final totals, history and review badge when the report observes it.
    invalidate(qc, [
      qk.attempt(attemptId), qk.exam(examId), qk.examsRoot, qk.overview,
      ["reviews"], ["review"], ["diagnostics"],
    ]);
  }, [qc, enabled, attemptId, examId, status, gradedAt]);
  return report;
}

export function useQuestionIssue(attemptId: string, questionId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (issue: Omit<QuestionIssue, "updated_at"> | null) => api.updateIssue(attemptId, questionId, issue),
    onSuccess: async (issue) => {
      const queryKey = qk.report(attemptId);
      const refreshing = qc.isFetching({ queryKey }) > 0;
      await qc.cancelQueries({ queryKey });
      qc.setQueryData<AttemptReport>(queryKey, (report) => report && ({
        ...report,
        questions: report.questions.map((row) => row.question.id === questionId ? { ...row, issue: issue ?? null } : row),
      }));
      if (refreshing) await qc.invalidateQueries({ queryKey });
    },
  });
}

export function useManualGrade() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      attemptId,
      questionId,
      score,
      feedback,
      expectedRevision,
    }: {
      attemptId: string;
      questionId: string;
      score: number;
      feedback: string;
      expectedRevision: number;
    }) => api.manualGrade(attemptId, questionId, score, feedback, expectedRevision),
    onError: (error, vars) => {
      if (error instanceof ApiError && error.status === 409) {
        return qc.invalidateQueries({ queryKey: qk.report(vars.attemptId) });
      }
    },
    onSuccess: (data, vars) => {
      void qc.invalidateQueries({ queryKey: qk.attempt(vars.attemptId) });
      invalidate(qc, [qk.exam(data.exam_id), qk.examsRoot, ["reviews"], ["review"], ["diagnostics"], qk.overview]);
      return qc.invalidateQueries({ queryKey: qk.report(vars.attemptId) });
    },
  });
}

// ── mistake notebook & spaced review ──────────────────────
export function useReviews(subjectId?: string, filters: ReviewFilters = {}) {
  return useQuery({
    queryKey: qk.reviews(subjectId, filters),
    queryFn: () => api.reviews(subjectId!, filters),
    enabled: Boolean(subjectId),
    refetchInterval: 30000,
  });
}

export function useReviewCard(id?: string) {
  return useQuery({
    queryKey: qk.review(id ?? ""),
    queryFn: () => api.reviewCard(id!),
    enabled: Boolean(id),
    retry: false,
    refetchInterval: 30000,
  });
}

export function useAnswerReview() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, response, expectedReviewCount }: {
      id: string;
      response: Record<string, unknown>;
      expectedReviewCount: number;
    }) => api.answerReview(id, response, expectedReviewCount),
    onSuccess: (data) => updateReviewAnswerCache(qc, data),
    onError: (_error, variables) => {
      invalidate(qc, [qk.review(variables.id), ["reviews"]]);
    },
  });
}

export async function updateReviewAnswerCache(qc: QueryClient, data: ReviewAnswerResult) {
  const key = qk.review(data.card.id);
  // A poll may still carry the card from before this answer was recorded.
  await qc.cancelQueries({ queryKey: key, exact: true });
  qc.setQueryData(key, data.card);
  invalidate(qc, [["reviews"], qk.diagnostics(data.card.subject_id), qk.overview]);
}

// ── diagnostics & training ──────────────────────────────────
export function useDiagnostics(subjectId?: string) {
  return useQuery({
    queryKey: qk.diagnostics(subjectId ?? ""),
    queryFn: () => api.diagnostics(subjectId!),
    enabled: Boolean(subjectId),
  });
}

export function useTrainingSessions(subjectId?: string, enabled = true) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: qk.trainings(subjectId),
    queryFn: () => api.trainingSessions(subjectId),
    enabled,
    refetchInterval: (q) => {
      const rows = q.state.data;
      if (!rows) return false;
      return rows.some((row) => row.status === "generating") ? 1500 : false;
    },
  });
  const busy = Boolean(query.data?.some((row) => row.status === "generating"));
  const wasBusy = useRef(false);
  useEffect(() => {
    if (busy) {
      wasBusy.current = true;
    } else if (wasBusy.current && query.data) {
      wasBusy.current = false;
      invalidate(qc, [qk.overview]);
    }
  }, [qc, busy, query.data]);
  return query;
}

export function useTrainingSession(id?: string) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: qk.training(id ?? ""),
    queryFn: () => api.trainingSession(id!),
    enabled: Boolean(id),
    refetchInterval: (q) => {
      const status = q.state.data?.status;
      return status === "generating" ? 1500 : false;
    },
  });
  const status = query.data?.status;
  const wasBusy = useRef<string | null>(null);
  useEffect(() => {
    if (!id || !status) return;
    if (status === "generating") {
      wasBusy.current = id;
    } else if (wasBusy.current === id) {
      wasBusy.current = null;
      invalidate(qc, [qk.trainingsRoot, qk.overview]);
    }
  }, [qc, id, status]);
  return query;
}

export function useCreateTraining() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: Parameters<typeof api.createTraining>[0]) => createOnce("training", payload, api.createTraining),
    onSuccess: () => invalidate(qc, [qk.trainingsRoot, qk.overview]),
  });
}

export function useDeleteTraining() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteTraining,
    onSuccess: (_data, id) => invalidate(qc, [qk.training(id), qk.trainingsRoot, qk.overview]),
  });
}

export function useAnswerTrainingItem() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      sessionId,
      itemId,
      response,
    }: {
      sessionId: string;
      itemId: string;
      response: Record<string, unknown>;
    }) => api.answerTrainingItem(sessionId, itemId, response),
    onSuccess: (data) => updateTrainingAnswerCache(qc, data),
  });
}

export async function updateTrainingAnswerCache(qc: QueryClient, data: TrainingSession) {
  const key = qk.training(data.id);
  await qc.cancelQueries({ queryKey: key, exact: true });
  qc.setQueryData(key, data);
  invalidate(qc, [qk.trainingsRoot, qk.diagnostics(data.subject_id), qk.overview]);
}
