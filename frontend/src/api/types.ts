export type QuestionType = "single" | "multiple" | "truefalse" | "fill" | "short" | "calc";

export interface Option {
  key: string;
  text: string;
}

export interface Subject {
  id: string;
  name: string;
  description: string;
  color: string;
  created_at: string;
  material_count: number;
  kp_count: number;
  exam_count: number;
}

export interface Job {
  id: string;
  kind: string;
  ref_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: number;
  stage: string;
  message: string;
  error: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Material {
  id: string;
  subject_id: string;
  title: string;
  source_type: string;
  filename: string;
  mime: string;
  size_bytes: number;
  char_count: number;
  chunk_count: number;
  kp_count: number;
  status: "pending" | "parsing" | "extracting" | "ready" | "failed";
  error: string;
  created_at: string;
  updated_at: string;
}

export interface Chunk {
  id: string;
  ordinal: number;
  heading: string;
  text: string;
  char_count: number;
  kp_ids: string[];
}

export interface KnowledgePoint {
  id: string;
  subject_id: string;
  name: string;
  summary: string;
  importance: number;
  mastery_score: number | null;
  chunk_count: number;
  material_count: number;
}

export interface MaterialDetail extends Material {
  chunks: Chunk[];
  knowledge_points: KnowledgePoint[];
  job: Job | null;
}

export interface Question {
  id: string;
  exam_id: string;
  ordinal: number;
  type: QuestionType;
  stem: string;
  options: Option[];
  difficulty: number;
  points: number;
  kp_ids: string[];
}

export interface QuestionDetail extends Question {
  answer: Record<string, unknown>;
  explanation: string;
  rubric: { point: string; weight: number; keywords?: string[] }[];
  source_chunk_ids: string[];
}

export interface Exam {
  id: string;
  subject_id: string;
  title: string;
  status: "generating" | "ready" | "failed";
  error: string;
  question_count: number;
  total_points: number;
  time_limit_sec: number;
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface Attempt {
  id: string;
  exam_id: string;
  status: "in_progress" | "submitted" | "grading" | "graded" | "grading_failed";
  grading_status: string;
  score: number;
  max_score: number;
  accuracy: number;
  duration_sec: number;
  grading_error: string;
  started_at: string;
  submitted_at: string | null;
  graded_at: string | null;
}

export interface Answer {
  question_id: string;
  response: Record<string, unknown>;
  is_correct: boolean | null;
  score: number | null;
  grading_source: string;
  needs_review: boolean;
  feedback: Record<string, unknown>;
}

export type ReviewStatus = "due" | "active" | "mastered" | "all";

export interface ReviewCard {
  id: string;
  subject_id: string;
  source_attempt_id: string;
  exam_title: string;
  question: Question;
  previous_response: Record<string, unknown>;
  wrong_count: number;
  review_count: number;
  streak: number;
  interval_days: number;
  status: "active" | "mastered";
  due_at: string;
  last_reviewed_at: string | null;
  kp_names: string[];
}

export interface ReviewHistoryItem {
  id: string;
  response: Record<string, unknown>;
  score: number;
  is_correct: boolean;
  feedback: Record<string, unknown>;
  created_at: string;
}

export interface ReviewCardDetail extends Omit<ReviewCard, "question"> {
  question: QuestionDetail;
  previous_feedback: Record<string, unknown>;
  history: ReviewHistoryItem[];
}

export interface ReviewList {
  items: ReviewCard[];
  total: number;
  page: number;
  page_size: number;
  stats: { total: number; active: number; due: number; mastered: number };
}

export interface ReviewFilters {
  status?: ReviewStatus;
  query?: string;
  page?: number;
  page_size?: number;
}

export interface ReviewAnswerResult {
  card: ReviewCardDetail;
  answer: Answer;
}

export interface ExamDetail extends Exam {
  questions: Question[];
  kp_names: string[];
  latest_attempt: Attempt | null;
}

export interface AttemptDetail {
  attempt: Attempt;
  exam: Exam;
  questions: Question[];
  answers: Answer[];
}

export interface KpBreakdownItem {
  kp_id: string;
  kp_name: string;
  total: number;
  correct: number;
  score_rate: number;
  mastery_score: number | null;
}

export interface AttemptReport {
  attempt: Attempt;
  exam: Exam;
  questions: { question: QuestionDetail; answer: Answer }[];
  kp_breakdown: KpBreakdownItem[];
  tag_distribution: Record<string, number>;
  weakest_kp_ids: string[];
  headline: string;
  advice: string[];
}

export interface Mastery {
  kp_id: string;
  kp_name: string;
  importance: number;
  attempts: number;
  correct: number;
  score: number;
  trend: { t: string; s: number }[];
  last_practiced_at: string | null;
  level: string;
}

export interface RecentAttempt {
  attempt_id: string;
  exam_id: string;
  exam_title: string;
  score: number;
  max_score: number;
  accuracy: number;
  submitted_at: string | null;
}

export interface Diagnostics {
  subject_id: string;
  subject_name: string;
  overall_mastery: number;
  measured_kp_count: number;
  total_kp_count: number;
  mastery: Mastery[];
  weakest: Mastery[];
  tag_distribution: Record<string, number>;
  recent_attempts: RecentAttempt[];
  headline: string;
}

export interface TrainingItem {
  id: string;
  ordinal: number;
  stage: "explain" | "variant" | "drill" | "summary";
  type: QuestionType;
  kp_id: string;
  payload: {
    stem?: string;
    options?: Option[];
    answer?: Record<string, unknown>;
    explanation?: string;
    rubric?: { point: string; weight: number }[];
    difficulty?: number;
    kp_name?: string;
    points?: number;
    content?: {
      kp_name: string;
      concept: string;
      why_wrong: string;
      pitfalls: string[];
      example: string;
    } | null;
  };
  answered: boolean;
  correct: boolean | null;
  score: number | null;
  response: Record<string, unknown>;
  feedback: Record<string, unknown>;
}

export interface TrainingSession {
  id: string;
  subject_id: string;
  source_attempt_id: string;
  mode: "explain_heavy" | "balanced" | "drill_heavy";
  status: "generating" | "active" | "completed" | "failed";
  error: string;
  target_kp_ids: string[];
  target_kp_names: string[];
  reason: { items?: { kp_id: string; reason: string; tag: string }[]; kp_names?: string[] };
  progress: {
    index?: number;
    total?: number;
    answered?: number;
    correct?: number;
    quiz_total?: number;
    focus?: string;
  };
  summary: {
    verdict?: string;
    mastered?: string[];
    next_steps?: string[];
    encouragement?: string;
    accuracy?: number;
    correct?: number;
    total?: number;
  };
  created_at: string;
  updated_at: string;
  items: TrainingItem[];
}

export interface AppSettings {
  provider: "auto" | "deepseek" | "mock";
  provider_label: string;
  model: string;
  base_url: string;
  api_key_set: boolean;
  api_key_masked: string;
  temperature: number;
  offline: boolean;
  notice: string;
  options: { providers: { value: string; label: string }[]; models: string[] };
}

export interface StatsOverview {
  subject_count: number;
  material_count: number;
  ready_material_count: number;
  kp_count: number;
  exam_count: number;
  attempt_count: number;
  average_accuracy: number;
  weakest: Mastery[];
  recent_exams: Exam[];
  tag_distribution: Record<string, number>;
  provider_label: string;
  offline: boolean;
}

export interface QuestionSpec {
  type: QuestionType;
  count: number;
  points: number;
  difficulty?: number | null;
}

export interface ExamCreatePayload {
  subject_id: string;
  title?: string | null;
  material_ids: string[];
  kp_ids: string[];
  specs: QuestionSpec[];
  difficulty: "easy" | "balanced" | "hard";
  time_limit_min: number;
  instructions: string;
}
