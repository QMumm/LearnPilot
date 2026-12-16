import {
  ArrowLeft,
  Award,
  BookOpen,
  Check,
  CircleAlert,
  Dumbbell,
  Pencil,
  RefreshCw,
  Sparkles,
  Target,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import { useCreateTraining, useManualGrade, useReport, useRetryTask } from "../api/queries";
import type { AttemptReport } from "../api/types";
import { BarList, MasteryBar, ScoreRing } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import { ReportReview } from "../components/report-review";
import {
  AnswerFeedback,
  DifficultyDots,
  FillInputs,
  OptionList,
  QuestionStem,
  TrueFalseList,
} from "../components/question";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Input,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import { correctKeys } from "../lib/answers";
import {
  ERROR_TAG_ORDER,
  QUESTION_TYPE_LABELS,
  TAG_TONES,
  cn,
  formatDuration,
  formatNumber,
  formatPercent,
  masteryTone,
} from "../lib/utils";

type ResultFilter = "all" | "wrong" | "review" | "flagged";

export function ExamResultPage() {
  const { attemptId } = useParams<{ attemptId: string }>();
  return <ExamResult key={attemptId ?? "missing"} attemptId={attemptId} />;
}

function ExamResult({ attemptId }: { attemptId?: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const report = useReport(attemptId);
  const manualGrade = useManualGrade();
  const createTraining = useCreateTraining();
  const retryTask = useRetryTask("grade_attempt", attemptId);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState<ResultFilter>("all");

  const data = report.data;
  const marked = useRef(false);
  useEffect(() => {
    if (!attemptId || marked.current || !data?.questions.length || report.isError || filter !== "all"
        || ["submitted", "grading"].includes(data.attempt.status)) return;
    marked.current = true;
    void api.solutionsShown(attemptId).catch(() => { marked.current = false; });
  }, [attemptId, data, report.isError, filter]);

  const wrongCount = useMemo(
    () => (data?.questions ?? []).filter((item) => item.answer.is_correct === false && !item.answer.needs_review).length,
    [data?.questions],
  );
  const reviewCount = useMemo(
    () => (data?.questions ?? []).filter((item) => item.answer.needs_review).length,
    [data?.questions],
  );
  const issueCount = data?.questions.filter((item) => item.issue).length ?? 0;
  const activeFilter: ResultFilter = (filter === "review" && !reviewCount) || (filter === "flagged" && !issueCount) ? "all" : filter;
  const visibleQuestions = useMemo(() => {
    const items = data?.questions ?? [];
    if (activeFilter === "wrong") return items.filter((item) => item.answer.is_correct === false && !item.answer.needs_review);
    if (activeFilter === "review") return items.filter((item) => item.answer.needs_review);
    if (activeFilter === "flagged") return items.filter((item) => item.issue);
    return items;
  }, [data?.questions, activeFilter]);

  if (report.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-1/3" />
        <Skeleton className="h-56" />
        <Skeleton className="h-72" />
      </div>
    );
  }

  if (report.isError || !data) {
    return (
      <Card className="p-8">
        <EmptyState
          title="报告暂不可用"
          description="作答记录可能不存在，或判分尚未开始。"
          action={<Button onClick={() => navigate("/exams")}>返回试卷列表</Button>}
        />
      </Card>
    );
  }

  const { attempt, exam } = data;
  const grading = attempt.status === "submitted" || attempt.status === "grading";
  const failed = attempt.status === "grading_failed" || attempt.grading_status === "failed";

  const startTraining = async () => {
    try {
      const session = await createTraining.mutateAsync({
        subject_id: exam.subject_id,
        source_attempt_id: attempt.id,
        kp_ids: [],
        mode: "balanced",
        item_count: 3,
      });
      navigate(`/training/${session.id}`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const tags = ERROR_TAG_ORDER.map((tag) => ({
    label: tag,
    value: data.tag_distribution[tag] ?? 0,
  })).filter((item) => item.value > 0);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-[12px] text-muted">
        <Link to={`/exams/${exam.id}`} className="inline-flex items-center gap-1 hover:text-ink">
          <ArrowLeft size={13} /> 试卷
        </Link>
        <span>/</span>
        <span className="truncate text-ink-soft">{exam.title}</span>
      </div>

      <PageHeader
        eyebrow="成绩报告"
        icon={<Award size={12} />}
        title={exam.title}
        description={`交卷于 ${attempt.submitted_at ? new Date(attempt.submitted_at).toLocaleString("zh-CN") : "—"} · 用时 ${formatDuration(attempt.duration_sec)} · ${data.questions.length} 题`}
        actions={
          <>
            <Button icon={<BookOpen size={14} />} onClick={() => navigate("/reviews")}>
              前往错题本
            </Button>
            <Button variant="secondary" icon={<RefreshCw size={14} />} onClick={() => void report.refetch()}>
              刷新
            </Button>
            <Button
              variant="primary"
              icon={<Dumbbell size={14} />}
              loading={createTraining.isPending}
              disabled={grading || failed}
              onClick={() => void startTraining()}
            >
              针对薄弱点训练
            </Button>
          </>
        }
      />

      {grading ? (
        <Card className="p-6">
          <div className="flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-gold/25 bg-gold-soft/70 text-gold">
              <Sparkles size={16} className="animate-pulse" />
            </span>
            <div className="flex-1">
              <p className="text-[13.5px] font-medium text-ink">试卷已提交，正在判分并分析错因</p>
              <p className="text-[12px] text-muted">页面会自动刷新，判分完成后再查看最终成绩。</p>
            </div>
          </div>
          <ProgressBar value={0} indeterminate tone="gold" className="mt-4" label="正在判分" />
        </Card>
      ) : null}

      {failed ? (
        <Card className="border-danger/30 bg-danger-soft/45 p-4">
          <p className="flex items-center gap-2 text-[13px] text-danger">
            <CircleAlert size={15} /> 判分未完全成功：{attempt.grading_error || "部分主观题需要手动评分"}
          </p>
          <Button className="mt-3" loading={retryTask.isPending} onClick={() => {
            void retryTask.mutateAsync().catch((error: Error) => toast.push(error.message, "error"));
          }}>重试判分</Button>
        </Card>
      ) : null}

      {!grading && <>
      <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
        <Card className="p-5">
          <div className="flex flex-col items-center">
            <ScoreRing score={attempt.score} max={attempt.max_score} size={158} label="分" />
            <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
              <Badge tone={masteryTone(attempt.accuracy * 100)}>
                正确率 {formatPercent(attempt.accuracy)}
              </Badge>
              <Badge tone="neutral">用时 {formatDuration(attempt.duration_sec)}</Badge>
            </div>
            <p className="mt-4 text-center text-[12.5px] leading-relaxed text-ink-soft">
              {data.headline || "已生成逐题解析与知识点归因。"}
            </p>
          </div>

          <div className="mt-5 space-y-2 border-t border-line pt-4">
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-muted">改进建议</p>
            {data.advice.length === 0 ? (
              <p className="text-[12.5px] text-muted">暂无。</p>
            ) : (
              <ol className="space-y-2">
                {data.advice.map((item, index) => (
                  <li key={index} className="flex gap-2 text-[12.5px] leading-relaxed text-ink-soft">
                    <span className="num mt-0.5 text-[11px] font-medium text-accent">{index + 1}</span>
                    {item}
                  </li>
                ))}
              </ol>
            )}
          </div>

          {tags.length > 0 ? (
            <div className="mt-5 border-t border-line pt-4">
              <p className="mb-2 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">错误类型</p>
              <div className="flex flex-wrap gap-1.5">
                {tags.map((tag) => (
                  <Badge key={tag.label} tone={TAG_TONES[tag.label] ?? "neutral"}>
                    {tag.label} {tag.value}
                  </Badge>
                ))}
              </div>
            </div>
          ) : null}
        </Card>

        <div className="space-y-5">
          <Card className="p-5">
            <SectionTitle
              title="知识点得分"
              description="按本卷题目涉及的知识点聚合，括号内为累计掌握度。"
            />
            {data.kp_breakdown.length === 0 ? (
              <p className="py-6 text-center text-[12.5px] text-muted">本卷没有可归因的知识点。</p>
            ) : (
              <ul className="space-y-3">
                {data.kp_breakdown.map((item) => (
                  <li key={item.kp_id}>
                    <div className="mb-1 flex items-baseline justify-between gap-3">
                      <span className="truncate text-[13px] font-medium text-ink">{item.kp_name}</span>
                      <span className="num shrink-0 text-[11.5px] text-muted">
                        {item.correct}/{item.total} 题 · {formatPercent(item.score_rate)}
                        {item.mastery_score !== null ? ` · 掌握度 ${Math.round(item.mastery_score)}` : ""}
                      </span>
                    </div>
                    <MasteryBar score={item.score_rate * 100} measured={item.total > 0} showValue={false} height={6} />
                  </li>
                ))}
              </ul>
            )}
          </Card>

          {tags.length > 0 ? (
            <Card className="p-5">
              <SectionTitle title="错误类型分布" description="用于判断下一步该补概念、补方法还是补计算。" />
              <BarList items={tags} tone="danger" />
            </Card>
          ) : null}
        </div>
      </div>

      <div className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="font-serif-cn text-[16.5px] text-ink">逐题解析</h2>
            <p className="mt-0.5 text-[12.5px] text-muted">
              对照原文核实答案，标记存疑题目。主观题可以人工更正得分。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {data.weakest_kp_ids.length > 0 ? (
              <span className="mr-1 flex items-center gap-1 text-[11.5px] text-muted">
                <Target size={12} /> 薄弱知识点 {data.weakest_kp_ids.length} 个
              </span>
            ) : null}
            {data.questions.length > 1 ? (
              <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="筛选解析题目">
                {[
                  { key: "all" as const, label: `全部 (${data.questions.length})` },
                  { key: "wrong" as const, label: `只看错题 (${wrongCount})` },
                  ...(reviewCount > 0 ? [{ key: "review" as const, label: `待评分 (${reviewCount})` }] : []),
                  ...(issueCount > 0 ? [{ key: "flagged" as const, label: `已标记 (${issueCount})` }] : []),
                ].map((tab) => (
                  <button
                    key={tab.key}
                    type="button"
                    onClick={() => setFilter(tab.key)}
                    aria-pressed={activeFilter === tab.key}
                    className={cn(
                      "rounded-pill border px-3 py-1 text-[12px] font-medium transition-colors",
                      activeFilter === tab.key
                        ? "border-ink bg-ink text-paper-soft"
                        : "border-line bg-paper-soft text-ink-soft hover:border-line-strong hover:text-ink",
                    )}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        </div>

        {visibleQuestions.length === 0 ? (
          <Card className="p-8 text-center text-[13px] text-muted">
            当前筛选下没有题目，切换为「全部」可查看完整解析。
          </Card>
        ) : (
          visibleQuestions.map((item) => {
            const draftKey = `${item.question.id}:${item.revision ?? 0}`;
            return (
              <QuestionResultCard
                key={item.question.id}
                item={item}
                attemptId={attempt.id}
                grading={grading}
                onManualGrade={manualGrade.mutateAsync}
                drafting={drafts[draftKey] ?? ""}
                note={notes[draftKey] ?? ""}
                onDraft={(value) => setDrafts((current) => ({ ...current, [draftKey]: value }))}
                onNote={(value) => setNotes((current) => ({ ...current, [draftKey]: value }))}
              />
            );
          })
        )}
      </div>

      <Card className="flex flex-wrap items-center justify-between gap-4 bg-paper-deep/45 p-5">
        <div>
          <p className="font-serif-cn text-[15.5px] text-ink">下一步：把失分点练成得分点</p>
          <p className="mt-1 text-[12.5px] text-muted">
            系统会针对本次最薄弱的知识点生成一轮「讲解 + 变式题」专项训练。
          </p>
        </div>
        <Button
          variant="primary"
          icon={<Dumbbell size={15} />}
          loading={createTraining.isPending}
          disabled={failed}
          onClick={() => void startTraining()}
        >
          开始专项训练
        </Button>
      </Card>
      </>}
    </div>
  );
}

function QuestionResultCard({
  item,
  attemptId,
  grading,
  onManualGrade,
  drafting,
  note,
  onDraft,
  onNote,
}: {
  item: AttemptReport["questions"][number];
  attemptId: string;
  grading: boolean;
  onManualGrade: (vars: {
    attemptId: string;
    questionId: string;
    score: number;
    feedback: string;
    expectedRevision: number;
  }) => Promise<unknown>;
  drafting: string;
  note: string;
  onDraft: (value: string) => void;
  onNote: (value: string) => void;
}) {
  const { question, answer } = item;
  const [pending, setPending] = useState(false);
  const [editingScore, setEditingScore] = useState(false);
  const toast = useToast();
  const correct = correctKeys(question);
  const response = answer.response ?? {};
  const isSubjective = question.type === "short" || question.type === "calc";
  const showManualForm = !grading && (answer.needs_review || editingScore);

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="num font-serif-cn text-[16.5px] font-semibold text-ink">
          {String(question.ordinal).padStart(2, "0")}
        </span>
        <Badge tone="neutral">{QUESTION_TYPE_LABELS[question.type]}</Badge>
        <DifficultyDots value={question.difficulty} />
        <span className="num text-[12px] text-muted">{formatNumber(question.points)} 分</span>
        <div className="ml-auto flex items-center gap-2">
          {!grading && isSubjective && !answer.needs_review ? (
            <button
              type="button"
              onClick={() => {
                if (!editingScore && drafting === "" && answer.score !== null) {
                  onDraft(String(answer.score));
                }
                setEditingScore((value) => !value);
              }}
              className="inline-flex min-h-11 items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11.5px] text-ink-soft transition-colors hover:border-line-strong hover:text-ink"
              disabled={pending}
            >
              <Pencil size={11} />
              {editingScore ? "取消更正" : "人工更正"}
            </button>
          ) : null}
          {grading && answer.score === null ? (
            <Badge tone="gold">判分中</Badge>
          ) : answer.needs_review ? (
            <Badge tone="gold">待评分</Badge>
          ) : answer.score === null || answer.is_correct === null ? (
            <Badge tone="gold">待评分</Badge>
          ) : answer.is_correct ? (
            <Badge tone="jade">
              <Check size={11} /> 正确
            </Badge>
          ) : (
            <Badge tone="danger">{answer.score && answer.score > 0 ? "部分得分" : "错误"}</Badge>
          )}
        </div>
      </div>

      <QuestionStem text={question.stem} className="mt-3 text-[15.5px]" />

      {question.type === "single" || question.type === "multiple" ? (
        <OptionList
          question={question}
          value={response}
          disabled
          showCorrectness
          correct={correct}
        />
      ) : null}

      {question.type === "truefalse" ? (
        <TrueFalseList value={response} disabled showCorrectness correct={correct} />
      ) : null}

      {question.type === "fill" ? (
        <FillInputs question={question} value={response} disabled showCorrectness answer={question.answer} />
      ) : null}

      <AnswerFeedback question={question} answer={answer} />
      <ReportReview attemptId={attemptId} item={item} />

      {showManualForm ? (
        <div className="mt-4 flex flex-wrap items-center gap-2 rounded-lg border border-gold/30 bg-gold-soft/45 p-3">
          <span className="text-[12.5px] font-medium text-ink">
            {answer.needs_review ? "AI 未能判分，请手动给分：" : "人工更正本题得分："}
          </span>
          <Input
            type="number"
            disabled={pending}
            min={0}
            max={question.points}
            step="any"
            aria-label={`第 ${question.ordinal} 题手动得分`}
            value={drafting}
            onChange={(event) => onDraft(event.target.value)}
            className="h-8 w-24 text-[13px]"
            placeholder="0"
          />
          <span className="num text-[12px] text-muted">/ {formatNumber(question.points)} 分</span>
          <Button
            size="sm"
            variant="ghost"
            disabled={pending}
            onClick={() => onDraft(String(question.points))}
            className="h-8 px-2 text-[11.5px]"
          >
            满分
          </Button>
          <Input
            value={note}
            disabled={pending}
            required
            maxLength={500}
            aria-label={`第 ${question.ordinal} 题评分说明`}
            onChange={(event) => onNote(event.target.value)}
            className="h-8 min-w-[10rem] flex-1 text-[12.5px]"
            placeholder="更正原因（必填）"
          />
          <Button
            size="sm"
            variant="secondary"
            loading={pending}
            onClick={async () => {
              if (!drafting.trim()) {
                toast.push("请输入有效分数", "error");
                return;
              }
              const score = Number(drafting);
              if (!note.trim()) {
                toast.push("请填写更正原因，方便日后复核", "error");
                return;
              }
              if (!Number.isFinite(score) || score < 0 || score > question.points) {
                toast.push(`分数须在 0 到 ${formatNumber(question.points)} 之间`, "error");
                return;
              }
              setPending(true);
              try {
                await onManualGrade({
                  attemptId,
                  questionId: question.id,
                  score,
                  feedback: note.trim(),
                  expectedRevision: item.revision ?? 0,
                });
                toast.push("已记录评分", "success");
                onDraft("");
                onNote("");
                setEditingScore(false);
              } catch (error) {
                toast.push((error as Error).message, "error");
              } finally {
                setPending(false);
              }
            }}
          >
            提交
          </Button>
        </div>
      ) : null}
    </Card>
  );
}
