export type QuestionType = "single" | "multiple" | "truefalse" | "fill" | "short" | "calc";

export interface AuthUser {
  id: string;
  username: string;
  is_admin: boolean;
  is_active: boolean;
}

export interface AccountActivity {
  account: string; purpose: string; model: string | null;
  samples: number; failed: number; wait_p95_ms: number | null; run_p95_ms: number;
  reported_tokens: number | null; unknown_usage: number | null;
}

export interface CapacitySnapshot {
  resources?: {
    cpu_percent: number | null; sample_seconds: number | null; rss_bytes: number | null;
    group_bytes: number | null; group_limit_bytes: number | null;
    temp_free_bytes?: number | null; age_seconds?: number;
    window?: {
      seconds: number; samples: number; cpu_peak_percent: number | null; rss_peak_bytes: number | null;
      group_peak_bytes: number | null; temp_min_free_bytes: number | null; sustained_memory_high: boolean;
    };
  };
  history_cache?: {
    entries: number; bytes: number; limit_mb: number; hits: number; misses: number; evictions: number; oversized: number;
  };
  ocr?: { enabled: boolean; alive: boolean; outstanding: number; limit: number; pages: number; failed: number; rejected: number };
  submission?: {
    samples: number;
    total_p95_ms: number | null;
    p95_ms: Record<"admission" | "auth" | "routing" | "freeze" | "stage" | "commit" | "response", number | null>;
  };
  account_jobs?: AccountActivity[];
  account_requests?: AccountActivity[];
  health?: {
    warnings: ("workers_unavailable" | "queue_delayed" | "disk_unknown" | "disk_low" | "history_timeout" | "history_delayed" | "memory_high" | "memory_sustained" | "metrics_stale")[];
    disk_free_mb: number | null; disk_warn_free_mb: number; queue_warn_seconds: number;
  };
  model: {
    active: number; limit: number; busy: number; attempts: number; unknown_usage: number;
    reported_tokens: number | null; daily_calls: number; daily_output_tokens: number; retry_budget_sec: number;
  };
  uptime_seconds: number;
  exam_write_backlog: number;
  exam_write_wait_ms: number;
  creation_yield_ms?: number;
  history_yield_ms?: number;
  history_reads?: {
    active: number; limit: number; peak: number; waiting: number; delayed: number;
    completed: number; timed_out: number; wait_ms: number;
    oldest_wait_ms?: number; recent_timeout?: boolean;
  };
  workers: {
    configured: number; alive: number; pending_notifications: number; pending_grades: number; stopping: boolean;
    oldest_notification_sec: number;
    jobs: Record<"grade_attempt" | "create_exam" | "ingest" | "training_plan", {
      completed: number; failed: number; samples: number; wait_p95_ms: number | null; run_p95_ms: number | null;
    }>;
  };
  lanes: Record<"general" | "exam_write" | "upload" | "expensive" | "stream" | "login", {
    active: number; limit: number; peak: number; waiting: number; delayed: number;
    yielded?: number;
    completed: number; rejected: number; errors_5xx: number; slow: number;
  }>;
}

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

export interface ExtractionReport {
  status: "complete" | "partial" | "fallback";
  total_chunks: number;
  total_batches: number;
  successful_batches: number;
  failed_batches: number[];
  ai_processed_chunks: number;
  fallback_processed_chunks: number;
  linked_chunks: number;
  knowledge_point_count: number;
  omitted_knowledge_point_count: number;
}

export interface OcrReview {
  status: "available" | "queued" | "running" | "failed" | "draft" | "confirmed";
  revision: number;
  page_limit: number;
  error: string;
  pages: { text: string; confidence: number | null; low_confidence: boolean; check_symbols: boolean; elapsed_ms: number }[];
}

export interface Material {
  ocr_status?: OcrReview["status"] | null;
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
  extraction_report?: ExtractionReport | null;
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
  attempts?: Attempt[];
  job?: Job | null;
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

export type IssueCategory = "unsupported" | "ambiguous" | "answer" | "grading";

export interface QuestionIssue {
  category: IssueCategory;
  note: string;
  updated_at: string;
}

export interface QuestionSources {
  chunks: (Pick<Chunk, "id" | "ordinal" | "heading" | "text"> & {
    material_id: string;
    material_title: string;
    quote: string | null;
  })[];
  missing: number;
}

export interface GradeRevision {
  revision: number;
  previous_score: number | null;
  previous_source: string;
  previous_pending: boolean;
  score: number;
  reason: string;
  created_at: string;
}

export interface AttemptReport {
  attempt: Attempt;
  exam: Exam;
  questions: { question: QuestionDetail; answer: Answer; issue: QuestionIssue | null; revision: number }[];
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

export interface PracticeCounts { full_marks: number; total: number }

export interface WeeklyReport {
  subject_id: string;
  week_start: string;
  week_end: string;
  time_zone: string;
  refresh_at: string;
  total_kp: number;
  covered_kp: number;
  covered_names: string[];
  independent: PracticeCounts;
  repeated: number;
  manual: number;
  incomplete_exams: number;
  drills: number;
  reviews: number;
  chapters: number;
  pair_page: number;
  pair_page_size: number;
  pair_total: number;
  pair_improved: number;
  pair_lost: number;
  pairs: { kp_name: string; difficulty: number; initial_full: boolean; retest_full: boolean }[];
  due_retests: number;
  due_reviews: number;
  weakest: { kp_id: string; kp_name: string; score: number }[];
}

export interface RetestTopic {
  kp_id: string;
  kp_name: string;
  independent: PracticeCounts;
  repeated: PracticeCounts;
  after_solution: number;
  manual: number;
  paired_initial: PracticeCounts;
  retested: PracticeCounts;
  baseline_id: string | null;
  due_at: string | null;
  due: boolean;
  difficulty: number | null;
  session_id: string | null;
  session_status: TrainingSession["status"] | null;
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
  reason: {
    items?: { kp_id: string; reason: string; tag: string }[]; kp_names?: string[];
    retest?: boolean;
    difficulty?: { kp_id: string; level: number; reason: string }[];
  };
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
  job?: Job | null;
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

export interface SettingsInput {
  provider?: AppSettings["provider"];
  model?: string;
  base_url?: string;
  api_key?: string;
  temperature?: number;
}

export interface ChapterOption {
  material_id: string;
  material_title: string;
  chunk_id: string;
  heading: string;
}

export interface ChapterSlot extends ChapterOption {
  status: "done" | "skipped" | "scheduled" | "overflow" | "paused";
  day: string | null;
  minutes: number;
  deferred_until: string | null;
}

export interface StudyGoal {
  exam_date: string;
  daily_minutes: number;
  time_zone: string;
  paused: boolean;
}

export interface StudyCalendar extends StudyGoal {
  revision: number;
  today: string;
  refresh_at: string;
  days_left: number;
  spent_today: number;
  chapters: ChapterSlot[];
}

export type StudyChange = { expected_revision: number } & (
  | (StudyGoal & { chapter_ids: string[] })
  | { today: string; chunk_id: string; action: "complete" | "skip" | "defer" | "restore" }
);

export interface StatsOverview {
  study_plan?: StudyCalendar | null;
  subject_count: number;
  material_count: number;
  ready_material_count: number;
  processing_material_count: number;
  kp_count: number;
  measured_kp_count: number;
  weak_kp_count: number;
  overall_mastery: number;
  resume_attempt_id: string | null;
  resume_training_id: string | null;
  unstarted_exam_id: string | null;
  exam_count: number;
  attempt_count: number;
  average_accuracy: number;
  due_review_count?: number;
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
  exam_preset?: "custom" | "gaokao_math_new";
  difficulty: "easy" | "balanced" | "hard";
  time_limit_min: number;
  instructions: string;
}

export interface ReviewSchedule {
  intervals_days: number[];
  failure_days: number;
}
