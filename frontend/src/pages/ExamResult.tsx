import {
  ArrowLeft,
  Award,
  BookOpen,
  Check,
  CircleAlert,
  Dumbbell,
  RefreshCw,
  Sparkles,
  Target,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { useCreateTraining, useManualGrade, useReport } from "../api/queries";
import type { AttemptReport } from "../api/types";
import { BarList, MasteryBar, ScoreRing } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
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
  formatDuration,
  formatNumber,
  formatPercent,
  masteryTone,
} from "../lib/utils";

export function ExamResultPage() {
  const { attemptId } = useParams<{ attemptId: string }>();
  const navigate = useNavigate();
  const toast = useToast();
  const report = useReport(attemptId);
  const manualGrade = useManualGrade();
  const createTraining = useCreateTraining();
  const [drafts, setDrafts] = useState<Record<string, string>>({});

  if (report.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-1/3" />
        <Skeleton className="h-56" />
        <Skeleton className="h-72" />
      </div>
    );
  }

  if (report.isError || !report.data) {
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

  const data = report.data;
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
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-gold-soft text-gold">
              <Sparkles size={16} className="animate-pulse" />
            </span>
            <div className="flex-1">
              <p className="text-[13.5px] text-ink">AI 正在判分主观题并分析错因</p>
              <p className="text-[12px] text-muted">客观题已即时判定，页面会自动刷新。</p>
            </div>
          </div>
          <ProgressBar value={72} tone="gold" className="mt-4" />
        </Card>
      ) : null}

      {failed ? (
        <Card className="border-danger/30 bg-danger-soft/40 p-4">
          <p className="flex items-center gap-2 text-[13px] text-danger">
            <CircleAlert size={15} /> 判分未完全成功：{attempt.grading_error || "部分主观题需要手动评分"}
          </p>
        </Card>
      ) : null}

      <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
        <Card className="p-5">
          <div className="flex flex-col items-center">
            <ScoreRing score={attempt.score} max={attempt.max_score} size={158} label="分" />
            <div className="mt-4 flex items-center gap-2">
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
            <p className="text-[11px] uppercase tracking-[0.14em] text-muted">改进建议</p>
            {data.advice.length === 0 ? (
              <p className="text-[12.5px] text-muted">暂无。</p>
            ) : (
              <ol className="space-y-2">
                {data.advice.map((item, index) => (
                  <li key={index} className="flex gap-2 text-[12.5px] leading-relaxed text-ink-soft">
                    <span className="num mt-0.5 text-[11px] text-accent">{index + 1}</span>
                    {item}
                  </li>
                ))}
              </ol>
            )}
          </div>

          {tags.length > 0 ? (
            <div className="mt-5 border-t border-line pt-4">
              <p className="mb-2 text-[11px] uppercase tracking-[0.14em] text-muted">错误类型</p>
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
                      <span className="truncate text-[13px] text-ink">{item.kp_name}</span>
                      <span className="num shrink-0 text-[11.5px] text-muted">
                        {item.correct}/{item.total} 题 · {formatPercent(item.score_rate)}
                        {item.mastery_score !== null ? ` · 掌握度 ${Math.round(item.mastery_score)}` : ""}
                      </span>
                    </div>
                    <MasteryBar score={item.score_rate * 100} showValue={false} height={5} />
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
        <SectionTitle
          title="逐题解析"
          description="对照参考答案与评分要点，找出失分原因。"
          action={
            data.weakest_kp_ids.length > 0 ? (
              <span className="flex items-center gap-1 text-[11.5px] text-muted">
                <Target size={12} /> 薄弱知识点 {data.weakest_kp_ids.length} 个
              </span>
            ) : null
          }
        />
        {data.questions.map((item) => (
          <QuestionResultCard
            key={item.question.id}
            item={item}
            attemptId={attempt.id}
            onManualGrade={manualGrade.mutateAsync}
            drafting={drafts[item.question.id] ?? ""}
            onDraft={(value) => setDrafts((current) => ({ ...current, [item.question.id]: value }))}
          />
        ))}
      </div>

      <Card className="flex flex-wrap items-center justify-between gap-4 bg-paper-deep/40 p-5">
        <div>
          <p className="font-serif-cn text-[15px] text-ink">下一步：把失分点练成得分点</p>
          <p className="mt-1 text-[12.5px] text-muted">
            系统会针对本次最薄弱的知识点生成一轮「讲解 + 变式题」专项训练。
          </p>
        </div>
        <Button
          variant="primary"
          icon={<Dumbbell size={15} />}
          loading={createTraining.isPending}
          onClick={() => void startTraining()}
        >
          开始专项训练
        </Button>
      </Card>
    </div>
  );
}

function QuestionResultCard({
  item,
  attemptId,
  onManualGrade,
  drafting,
  onDraft,
}: {
  item: AttemptReport["questions"][number];
  attemptId: string;
  onManualGrade: (vars: {
    attemptId: string;
    questionId: string;
    score: number;
    feedback: string;
  }) => Promise<unknown>;
  drafting: string;
  onDraft: (value: string) => void;
}) {
  const { question, answer } = item;
  const [pending, setPending] = useState(false);
  const toast = useToast();
  const correct = correctKeys(question);
  const response = answer.response ?? {};

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="num font-serif-cn text-[16px] text-ink">
          {String(question.ordinal).padStart(2, "0")}
        </span>
        <Badge tone="neutral">{QUESTION_TYPE_LABELS[question.type]}</Badge>
        <DifficultyDots value={question.difficulty} />
        <span className="num text-[12px] text-muted">{formatNumber(question.points)} 分</span>
        <span className="ml-auto">
          {answer.is_correct ? (
            <Badge tone="jade">
              <Check size={11} /> 正确
            </Badge>
          ) : answer.needs_review ? (
            <Badge tone="gold">待评分</Badge>
          ) : (
            <Badge tone="danger">{answer.score && answer.score > 0 ? "部分得分" : "错误"}</Badge>
          )}
        </span>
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

      {question.type === "short" || question.type === "calc" ? (
        <div className="mt-3 rounded-md border border-line bg-paper-soft px-3.5 py-3">
          <p className="mb-1 text-[11px] uppercase tracking-[0.14em] text-muted">你的作答</p>
          <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">
            {typeof response.text === "string" && response.text.trim() ? response.text : "（未作答）"}
          </p>
        </div>
      ) : null}

      <AnswerFeedback question={question} answer={answer} />

      {answer.needs_review ? (
        <div className="mt-4 flex flex-wrap items-center gap-2 rounded-md border border-gold/30 bg-gold-soft/40 p-3">
          <span className="text-[12.5px] text-ink-soft">AI 未能判分，请手动给分：</span>
          <Input
            type="number"
            min={0}
            max={question.points}
            value={drafting}
            onChange={(event) => onDraft(event.target.value)}
            className="h-8 w-24 text-[13px]"
            placeholder="0"
          />
          <span className="text-[12px] text-muted">/ {formatNumber(question.points)} 分</span>
          <Button
            size="sm"
            variant="secondary"
            loading={pending}
            onClick={async () => {
              const score = Number(drafting);
              if (!Number.isFinite(score) || score < 0 || score > question.points) {
                toast.push("请输入有效分数", "error");
                return;
              }
              setPending(true);
              try {
                await onManualGrade({ attemptId, questionId: question.id, score, feedback: "手动评分" });
                toast.push("已记录评分", "success");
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
