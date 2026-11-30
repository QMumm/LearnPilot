import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import { api } from "./client";
import type { ExamCreatePayload, ReviewFilters } from "./types";

export const qk = {
  subjects: ["subjects"] as const,
  overview: ["overview"] as const,
  settings: ["settings"] as const,
  materials: (subjectId?: string) => ["materials", subjectId ?? "all"] as const,
  material: (id: string) => ["material", id] as const,
  exams: (subjectId?: string) => ["exams", subjectId ?? "all"] as const,
  exam: (id: string) => ["exam", id] as const,
  attempt: (id: string) => ["attempt", id] as const,
  report: (id: string) => ["report", id] as const,
  diagnostics: (subjectId: string) => ["diagnostics", subjectId] as const,
  trainings: (subjectId?: string) => ["trainings", subjectId ?? "all"] as const,
  training: (id: string) => ["training", id] as const,
  reviews: (subjectId?: string, filters: ReviewFilters = {}) =>
    ["reviews", subjectId ?? "all", filters.status ?? "due", filters.query ?? "", filters.page ?? 1, filters.page_size ?? 20] as const,
  review: (id: string) => ["review", id] as const,
};

function invalidate(qc: QueryClient, keys: ReadonlyArray<readonly unknown[]>) {
  for (const key of keys) void qc.invalidateQueries({ queryKey: key });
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

export function useDeleteSubject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteSubject,
    onSuccess: () => invalidate(qc, [qk.subjects, qk.overview, qk.materials(), qk.exams(), ["reviews"], ["review"]]),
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
export function useOverview() {
  return useQuery({ queryKey: qk.overview, queryFn: api.overview });
}

export function useSettings() {
  return useQuery({ queryKey: qk.settings, queryFn: api.settings });
}

export function useUpdateSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.updateSettings,
    onSuccess: (data) => {
      qc.setQueryData(qk.settings, data);
      void qc.invalidateQueries({ queryKey: qk.overview });
    },
  });
}

export function useTestSettings() {
  return useMutation({ mutationFn: api.testSettings });
}

// ── materials ───────────────────────────────────────────────
export function useMaterials(subjectId?: string) {
  return useQuery({
    queryKey: qk.materials(subjectId),
    queryFn: () => api.materials(subjectId),
    refetchInterval: (query) => {
      const rows = query.state.data;
      if (!rows) return false;
      const busy = rows.some((row) => row.status !== "ready" && row.status !== "failed");
      return busy ? 1500 : false;
    },
  });
}

export function useMaterial(id?: string) {
  return useQuery({
    queryKey: qk.material(id ?? ""),
    queryFn: () => api.material(id!),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (!status) return false;
      return status === "ready" || status === "failed" ? false : 1200;
    },
  });
}

export function useUploadMaterials() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ subjectId, files }: { subjectId: string; files: File[] }) =>
      api.uploadMaterials(subjectId, files),
    onSuccess: () => invalidate(qc, [qk.materials(), qk.overview, qk.subjects]),
  });
}

export function usePasteMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.pasteMaterial,
    onSuccess: () => invalidate(qc, [qk.materials(), qk.overview, qk.subjects]),
  });
}

export function useReparseMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.reparseMaterial,
    onSuccess: (data) =>
      invalidate(qc, [qk.material(data.id), qk.materials(), qk.overview]),
  });
}

export function useDeleteMaterial() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteMaterial,
    onSuccess: () => invalidate(qc, [qk.materials(), qk.overview, qk.subjects]),
  });
}

// ── exams & attempts ────────────────────────────────────────
export function useExams(subjectId?: string) {
  return useQuery({
    queryKey: qk.exams(subjectId),
    queryFn: () => api.exams(subjectId),
    refetchInterval: (query) => {
      const rows = query.state.data;
      if (!rows) return false;
      return rows.some((row) => row.status === "generating") ? 1500 : false;
    },
  });
}

export function useExam(id?: string) {
  return useQuery({
    queryKey: qk.exam(id ?? ""),
    queryFn: () => api.exam(id!),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "generating" ? 1500 : false;
    },
  });
}

export function useCreateExam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: ExamCreatePayload) => api.createExam(payload),
    onSuccess: () => invalidate(qc, [qk.exams(), qk.overview]),
  });
}

export function useDeleteExam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.deleteExam,
    onSuccess: () => invalidate(qc, [qk.exams(), qk.overview, ["reviews"], ["review"]]),
  });
}

export function useRegenerateExam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.regenerateExam,
    onSuccess: (data) => invalidate(qc, [qk.exam(data.id), qk.exams(), ["reviews"], ["review"]]),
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
    onSuccess: (_data, examId) => invalidate(qc, [qk.exam(examId), qk.exams()]),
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
    onSuccess: (_data, attemptId) => invalidate(qc, [qk.attempt(attemptId), qk.overview, ["reviews"], ["diagnostics"]]),
  });
}

export function useReport(attemptId?: string, enabled = true) {
  return useQuery({
    queryKey: qk.report(attemptId ?? ""),
    queryFn: () => api.report(attemptId!),
    enabled: Boolean(attemptId) && enabled,
    refetchInterval: (query) => {
      const status = query.state.data?.attempt.status;
      if (!status) return false;
      return status === "submitted" || status === "grading" ? 1500 : false;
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
    }: {
      attemptId: string;
      questionId: string;
      score: number;
      feedback: string;
    }) => api.manualGrade(attemptId, questionId, score, feedback),
    onSuccess: (_data, vars) => {
      void qc.invalidateQueries({ queryKey: qk.report(vars.attemptId) });
      void qc.invalidateQueries({ queryKey: qk.attempt(vars.attemptId) });
      invalidate(qc, [["reviews"], ["review"], ["diagnostics"], qk.overview]);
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
    onSuccess: (data) => {
      qc.setQueryData(qk.review(data.card.id), data.card);
      invalidate(qc, [["reviews"], qk.diagnostics(data.card.subject_id), qk.overview]);
    },
    onError: (_error, variables) => {
      invalidate(qc, [qk.review(variables.id), ["reviews"]]);
    },
  });
}

// ── diagnostics & training ──────────────────────────────────
export function useDiagnostics(subjectId?: string) {
  return useQuery({
    queryKey: qk.diagnostics(subjectId ?? ""),
    queryFn: () => api.diagnostics(subjectId!),
    enabled: Boolean(subjectId),
  });
}

export function useTrainingSessions(subjectId?: string) {
  return useQuery({
    queryKey: qk.trainings(subjectId),
    queryFn: () => api.trainingSessions(subjectId),
    refetchInterval: (query) => {
      const rows = query.state.data;
      if (!rows) return false;
      return rows.some((row) => row.status === "generating") ? 1500 : false;
    },
  });
}

export function useTrainingSession(id?: string) {
  return useQuery({
    queryKey: qk.training(id ?? ""),
    queryFn: () => api.trainingSession(id!),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "generating" ? 1500 : false;
    },
  });
}

export function useCreateTraining() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.createTraining,
    onSuccess: () => invalidate(qc, [qk.trainings(), qk.overview]),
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
    onSuccess: (data) => {
      qc.setQueryData(qk.training(data.id), data);
      void qc.invalidateQueries({ queryKey: qk.diagnostics(data.subject_id) });
      if (data.status === "completed") {
        void qc.invalidateQueries({ queryKey: qk.overview });
      }
    },
  });
}
