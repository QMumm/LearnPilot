import {
  ArrowLeft,
  ArrowRight,
  Check,
  CircleAlert,
  Dumbbell,
  Sparkles,
  Target,
} from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { useAnswerTrainingItem, useRetryTask, useTrainingSession } from "../api/queries";
import type { Question, TrainingItem } from "../api/types";
import { ScoreRing } from "../components/charts";
import { SectionTitle } from "../components/layout";
import { MathText } from "../components/math-text";
import { AnswerEditor, DifficultyDots, QuestionStem } from "../components/question";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import { feedbackText } from "../lib/answers";
import { QUESTION_TYPE_LABELS, TAG_TONES, answerIsEmpty, cn, formatNumber, formatPercent } from "../lib/utils";

function asQuestion(item: TrainingItem): Question {
  return {
    id: item.id,
    exam_id: "",
    ordinal: item.ordinal,
    type: item.type,
    stem: item.payload.stem ?? "",
    options: item.payload.options ?? [],
    difficulty: item.payload.difficulty ?? 2,
    points: item.payload.points ?? 5,
    kp_ids: item.kp_id ? [item.kp_id] : [],
  };
}

export function TrainingSessionPage() {
  const { id } = useParams<{ id: string }>();
  return <TrainingSession key={id ?? "missing"} id={id} />;
}

function TrainingSession({ id }: { id?: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const session = useTrainingSession(id);
  const answerItem = useAnswerTrainingItem();
  const retryTask = useRetryTask("training_plan", id);

  const [cursor, setCursor] = useState<number | null>(null);
  const [responses, setResponses] = useState<Record<string, Record<string, unknown>>>({});
  const submitting = useRef(false);

  const data = session.data;
  const items = useMemo(() => data?.items ?? [], [data?.items]);

  if (session.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-9 w-1/3" />
        <Skeleton className="h-[360px]" />
      </div>
    );
  }

  if (session.isError || !data) {
    return (
      <Card className="p-8">
        <EmptyState
          title="训练会话不存在"
          description="它可能已被删除，或在生成过程中失败。"
          action={<Button onClick={() => navigate("/training")}>返回训练列表</Button>}
        />
      </Card>
    );
  }

  const progress = data.progress ?? {};
  const answered = progress.answered ?? items.filter((item) => item.answered).length;
  const total = progress.total ?? items.length;
  const percent = total > 0 ? Math.round((answered / total) * 100) : 0;

  if (data.status === "generating") {
    const job = data.job;
    const hasRealProgress = typeof job?.progress === "number" && job.progress > 0;
    return (
      <div className="space-y-5">
        <Link to="/training" className="inline-flex items-center gap-1 text-[12px] text-muted hover:text-ink">
          <ArrowLeft size={13} /> 专项训练
        </Link>
        <Card className="p-8">
          <div className="mx-auto max-w-md text-center">
            <span className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl border border-gold/25 bg-gold-soft/70 text-gold">
              <Sparkles size={20} className="animate-pulse" />
            </span>
            <h2 className="font-serif-cn text-[20px] text-ink">正在设计专项训练</h2>
            <p className="mt-2 text-[13px] leading-relaxed text-ink-soft">
              {data.reason?.retest ? "正在准备同难度新题并检查重复题干。" : "AI 会先讲解薄弱概念，再给出变式题。"}页面会自动刷新。
            </p>
            <div className="mt-5 text-left">
              <div className="mb-1.5 flex items-center justify-between text-[12px]">
                <span className="font-medium text-ink-soft">{job?.stage || "生成中"}</span>
                {hasRealProgress ? <span className="num text-muted">{job?.progress}%</span> : null}
              </div>
              <ProgressBar
                value={job?.progress ?? 0}
                indeterminate={!hasRealProgress}
                tone="gold"
                label="专项训练生成进度"
              />
            </div>
            {job?.message ? <p className="mt-3 text-[12px] text-muted">{job.message}</p> : null}
          </div>
        </Card>
      </div>
    );
  }

  if (data.status === "failed") {
    return (
      <div className="space-y-5">
        <Link to="/training" className="inline-flex items-center gap-1 text-[12px] text-muted hover:text-ink">
          <ArrowLeft size={13} /> 专项训练
        </Link>
        <Card className="p-8">
          <EmptyState
            icon={<CircleAlert size={20} />}
            title="训练生成失败"
            description={data.error || "训练生成中断，可以重试。"}
            action={<Button loading={retryTask.isPending} onClick={() => {
              void retryTask.mutateAsync().catch((error: Error) => toast.push(error.message, "error"));
            }}>重试生成</Button>}
          />
        </Card>
      </div>
    );
  }

  const firstUnanswered = items.findIndex((item) => !item.answered);
  const fallbackIndex = items.length > 0 ? items.length - 1 : 0;
  const activeIndex = cursor ?? (firstUnanswered === -1 ? fallbackIndex : firstUnanswered);
  const item = items[Math.max(0, Math.min(activeIndex, Math.max(0, items.length - 1)))];
  const completed = data.status === "completed";
  const showSummary = completed && (cursor === null || cursor >= items.length);

  const nextTargetIndex = (fromIndex: number, isNowCompleted: boolean): number => {
    if (isNowCompleted) {
      return fromIndex >= items.length - 1 ? items.length : fromIndex + 1;
    }
    const after = items.findIndex((entry, idx) => idx > fromIndex && !entry.answered);
    if (after !== -1) return after;
    const before = items.findIndex((entry, idx) => idx < fromIndex && !entry.answered);
    if (before !== -1) return before;
    return Math.min(items.length - 1, fromIndex + 1);
  };

  const submitAnswer = async () => {
    if (!id || !item || submitting.current) return;
    if (item.answered) {
      setCursor(nextTargetIndex(activeIndex, completed));
      return;
    }
    // Pin the resumed question before the mutation advances firstUnanswered in the cache.
    // Its feedback, including the last question's feedback, remains visible until Next.
    setCursor(activeIndex);
    submitting.current = true;
    try {
      const updated = await answerItem.mutateAsync({
        sessionId: id,
        itemId: item.id,
        response: item.stage === "explain" ? { read: true } : responses[item.id] ?? {},
      });
      if (item.stage === "explain") {
        setCursor(nextTargetIndex(activeIndex, updated.status === "completed"));
      }
    } catch (error) {
      toast.push((error as Error).message, "error");
    } finally {
      submitting.current = false;
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2 text-[12px] text-muted">
        <Link to="/training" className="inline-flex items-center gap-1 hover:text-ink">
          <ArrowLeft size={13} /> 专项训练
        </Link>
        <span>/</span>
        <span className="truncate text-ink-soft">
          {data.target_kp_names.join(" · ") || "训练会话"}
        </span>
      </div>

      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-line/70 pb-4">
        <div>
          <p className="mb-1 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-[0.18em] text-muted">
            <Dumbbell size={12} /> 专项训练
          </p>
          <h1 className="font-serif-cn text-[24px] leading-tight text-ink">
            {data.target_kp_names.join(" · ") || "针对性训练"}
          </h1>
          <p className="mt-1.5 text-[13px] text-ink-soft">
            {data.reason?.retest ? "七天复测 · 请独立作答，提交后查看解析" : data.mode === "explain_heavy"
              ? "重讲解：先把概念讲透，再少量练习"
              : data.mode === "drill_heavy"
                ? "重刷题：以变式题为主"
                : "讲练结合 · 概念讲解与变式练习"}
          </p>
          {data.reason?.difficulty?.map((entry, index) => (
            <p key={entry.kp_id} className="mt-1 break-words text-[12px] text-muted">
              {data.reason.kp_names?.[index]} · {entry.level} 级 · {entry.reason}
            </p>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <Badge tone={completed ? "jade" : "gold"}>{completed ? "已完成" : "进行中"}</Badge>
          <span className="num text-[12px] text-muted">
            {answered}/{total}
          </span>
        </div>
      </div>

      <Card className="px-4 py-3.5">
        <div className="mb-2 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[11px] text-muted">训练进度</p>
            <p className="mt-0.5 truncate text-[12.5px] font-medium text-ink">
              {showSummary
                ? "本轮训练已完成"
                : `第 ${Math.min(activeIndex + 1, total)} 项 · ${item?.stage === "explain" ? "概念讲解" : item ? QUESTION_TYPE_LABELS[item.type] : "练习"}`}
            </p>
          </div>
          <span className="num shrink-0 text-[12px] text-muted">{answered}/{total}</span>
        </div>
        <ProgressBar
          value={percent}
          tone={completed ? "jade" : "ink"}
          label="本轮训练完成度"
        />
      </Card>

      {showSummary ? (
        <TrainingSummary data={data} onRestart={() => setCursor(0)} />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_248px]">
          <div>
            {!item ? (
              <Card className="p-8">
                <EmptyState title="训练内容为空" description="请重新生成一轮训练。" />
              </Card>
            ) : item.stage === "explain" ? (
              <Card className="p-6">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="accent">概念讲解</Badge>
                  <span className="num text-[11.5px] text-muted">{item.ordinal} / {total}</span>
                  {item.answered ? <Badge tone="jade">已阅读</Badge> : null}
                </div>
                <h2 className="mt-3 font-serif-cn text-[19px] text-ink">
                  {item.payload.content?.kp_name || item.payload.kp_name || "知识点"}
                </h2>
                <div className="mt-3 space-y-4">
                  <div>
                    <p className="mb-1 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">概念重述</p>
                    <p className="whitespace-pre-wrap text-[14px] leading-[1.85] text-ink-soft">
                      <MathText text={item.payload.content?.concept ?? ""} />
                    </p>
                  </div>
                  {item.payload.content?.why_wrong ? (
                    <div className="rounded-lg border-l-2 border-accent/60 bg-accent-soft/45 px-3.5 py-2.5">
                      <p className="mb-1 text-[11px] font-medium uppercase tracking-[0.14em] text-accent">你上次为什么错</p>
                      <p className="text-[13px] leading-relaxed text-ink-soft">
                        <MathText text={item.payload.content.why_wrong} />
                      </p>
                    </div>
                  ) : null}
                  {item.payload.content?.pitfalls && item.payload.content.pitfalls.length > 0 ? (
                    <div>
                      <p className="mb-1.5 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">易错点</p>
                      <ul className="space-y-1.5">
                        {item.payload.content.pitfalls.map((pitfall, index) => (
                          <li key={index} className="flex gap-2 text-[13px] leading-relaxed text-ink-soft">
                            <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-gold" />
                            <span><MathText text={pitfall} /></span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                  {item.payload.content?.example ? (
                    <div>
                      <p className="mb-1.5 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">一个例子</p>
                      <div className="rounded-lg bg-paper-deep/65 px-3.5 py-2.5 text-[13px] leading-relaxed text-ink-soft">
                        <MathText text={item.payload.content.example} />
                      </div>
                    </div>
                  ) : null}
                </div>
                <div className="mt-6 flex justify-end border-t border-line pt-4">
                  <Button
                    variant="primary"
                    icon={<ArrowRight size={14} />}
                    loading={answerItem.isPending}
                    onClick={() => void submitAnswer()}
                  >
                    {item.answered ? "下一项" : "我已理解，开始练习"}
                  </Button>
                </div>
              </Card>
            ) : (
              <QuizCard
                item={item}
                response={responses[item.id] ?? {}}
                onChange={(next) => setResponses((current) => ({ ...current, [item.id]: next }))}
                submitting={answerItem.isPending}
                onSubmit={() => void submitAnswer()}
                onNext={() => setCursor(nextTargetIndex(activeIndex, completed))}
                indexLabel={`${item.ordinal} / ${total}`}
              />
            )}
          </div>

          <Card className="h-fit p-4 lg:sticky lg:top-[84px]">
            <SectionTitle title="训练路径" />
            <ol className="space-y-1.5">
              {items.map((entry, index) => {
                const isActive = index === activeIndex;
                const done = entry.answered;
                return (
                  <li key={entry.id}>
                    <button
                      type="button"
                      disabled={answerItem.isPending}
                      onClick={() => setCursor(index)}
                      className={cn(
                        "flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[12.5px] font-medium transition-colors",
                        isActive ? "bg-ink text-paper-soft" : "text-ink-soft hover:bg-paper-deep",
                      )}
                    >
                      <span
                        className={cn(
                          "flex h-4 w-4 shrink-0 items-center justify-center rounded-full border text-[9px]",
                          done
                            ? "border-jade bg-jade text-white"
                            : isActive
                              ? "border-paper-soft/50 text-paper-soft"
                              : "border-line-strong text-muted",
                        )}
                      >
                        {done ? <Check size={9} strokeWidth={3} /> : index + 1}
                      </span>
                      <span className="truncate">
                        {entry.stage === "explain"
                          ? "概念讲解"
                          : QUESTION_TYPE_LABELS[entry.type] ?? "练习"}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>
            {completed ? (
              <Button
                size="sm"
                variant="secondary"
                className="mt-3 w-full"
                onClick={() => setCursor(items.length)}
              >
                查看总结
              </Button>
            ) : null}
            <div className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px] text-muted">
              <p className="flex items-center gap-1.5">
                <Target size={12} /> 目标：{data.target_kp_names.length} 个知识点
              </p>
              <p>每答一题即时判分并回写掌握度。</p>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}

function QuizCard({
  item,
  response,
  onChange,
  onSubmit,
  onNext,
  submitting,
  indexLabel,
}: {
  item: TrainingItem;
  response: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  onSubmit: () => void;
  onNext: () => void;
  submitting: boolean;
  indexLabel: string;
}) {
  const question = asQuestion(item);
  const feedback = item.feedback ?? {};
  const tag = typeof feedback.error_tag === "string" ? feedback.error_tag : "";
  const hits = Array.isArray(feedback.rubric_hits)
    ? (feedback.rubric_hits as { point: string; hit: boolean; comment?: string }[])
    : [];
  const note = feedbackText(feedback);
  const correct = item.correct === true;

  return (
    <Card className="p-6">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="neutral">{QUESTION_TYPE_LABELS[item.type]}</Badge>
        <span className="num text-[11.5px] text-muted">{indexLabel}</span>
        <DifficultyDots value={question.difficulty} />
        {item.answered ? (
          <Badge tone={correct ? "jade" : "danger"}>{correct ? "回答正确" : "需要再看一遍"}</Badge>
        ) : null}
        {item.answered && item.score !== null ? (
          <span className="num text-[12px] text-muted">
            得分 {formatNumber(item.score)} / {formatNumber(question.points)}
          </span>
        ) : null}
        {tag ? <Badge tone={TAG_TONES[tag] ?? "gold"}>归因：{tag}</Badge> : null}
      </div>

      <QuestionStem text={question.stem} className="mt-3 text-[15.5px]" />

      <AnswerEditor
        question={question}
        value={item.answered ? (item.response as Record<string, unknown>) : response}
        onChange={onChange}
        disabled={item.answered || submitting}
      />

      {item.answered ? (
        <div className="mt-5 space-y-3 rounded-lg border border-line bg-paper-deep/45 p-4">
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <p className="mb-1 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">参考答案</p>
              <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">
                <MathText text={renderAnswer(item)} />
              </p>
            </div>
            <div>
              <p className="mb-1 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">点评</p>
              <p className="text-[13px] leading-relaxed text-ink-soft">
                <MathText
                  text={
                    note ||
                    (correct
                      ? "作答正确，可以进入下一项。"
                      : "对照参考答案再理解一遍，然后继续。")
                  }
                />
              </p>
            </div>
          </div>
          {hits.length > 0 ? (
            <div>
              <p className="mb-1.5 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">评分要点</p>
              <ul className="space-y-1.5">
                {hits.map((hit, index) => (
                  <li key={index} className="flex items-start gap-2 text-[12.5px]">
                    <span
                      className={cn(
                        "mt-1 h-1.5 w-1.5 shrink-0 rounded-full",
                        hit.hit ? "bg-jade" : "bg-danger/70",
                      )}
                    />
                    <span className={hit.hit ? "text-ink-soft" : "text-muted"}>
                      <MathText text={hit.point} />
                      {hit.comment ? (
                        <span className="text-muted">
                          {" · "}
                          <MathText text={hit.comment} />
                        </span>
                      ) : null}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {item.payload.explanation ? (
            <div>
              <p className="mb-1 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">解析</p>
              <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">
                <MathText text={item.payload.explanation} />
              </p>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="mt-6 flex justify-end border-t border-line pt-4">
        {item.answered ? (
          <Button variant="primary" icon={<ArrowRight size={14} />} onClick={onNext}>
            下一项
          </Button>
        ) : (
          <Button variant="primary" loading={submitting} disabled={answerIsEmpty(response)} onClick={onSubmit}>
            提交答案
          </Button>
        )}
      </div>
    </Card>
  );
}

function renderAnswer(item: TrainingItem): string {
  const answer = item.payload.answer ?? {};
  switch (item.type) {
    case "single": {
      const key = String(answer.value ?? "");
      const option = (item.payload.options ?? []).find((entry) => entry.key === key);
      return option ? `${key}. ${option.text}` : key;
    }
    case "multiple": {
      const keys = Array.isArray(answer.values) ? answer.values.map(String) : [];
      return keys
        .map((key) => {
          const option = (item.payload.options ?? []).find((entry) => entry.key === key);
          return option ? `${key}. ${option.text}` : key;
        })
        .join("\n");
    }
    case "truefalse":
      return answer.value ? "正确" : "错误";
    case "fill": {
      const blanks = Array.isArray(answer.blanks) ? (answer.blanks as string[][]) : [];
      return blanks.map((group, index) => `第 ${index + 1} 空：${group.join(" / ")}`).join("\n");
    }
    default: {
      const lines: string[] = [];
      if (typeof answer.model_answer === "string" && answer.model_answer) lines.push(answer.model_answer);
      if (Array.isArray(answer.key_points) && answer.key_points.length > 0) {
        lines.push(`要点：${answer.key_points.map(String).join("；")}`);
      }
      return lines.join("\n") || "—";
    }
  }
}

function TrainingSummary({
  data,
  onRestart,
}: {
  data: NonNullable<ReturnType<typeof useTrainingSession>["data"]>;
  onRestart: () => void;
}) {
  const navigate = useNavigate();
  const summary = data.summary ?? {};
  const accuracy = summary.accuracy ?? (data.progress.quiz_total ? (data.progress.correct ?? 0) / data.progress.quiz_total : 0);
  const quizTotal = data.progress.quiz_total ?? 0;

  return (
    <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
      <Card className="p-5">
        <div className="flex flex-col items-center">
          <ScoreRing
            score={summary.correct ?? data.progress.correct ?? 0}
            max={quizTotal || 1}
            size={148}
            label="题"
            tone={accuracy >= 0.8 ? "jade" : accuracy >= 0.5 ? "gold" : "danger"}
          />
          <p className="mt-4 font-serif-cn text-[18px] text-ink">{summary.verdict ?? "训练完成"}</p>
          <p className="mt-1 text-[12.5px] text-muted">正确率 {formatPercent(accuracy)}</p>
          {summary.encouragement ? (
            <p className="mt-3 text-center text-[12.5px] leading-relaxed text-ink-soft">
              {summary.encouragement}
            </p>
          ) : null}
        </div>
      </Card>

      <Card className="p-5">
        <SectionTitle title="训练小结" description="基于本轮作答数据生成。" />
        {summary.mastered && summary.mastered.length > 0 ? (
          <div className="mb-4">
            <p className="mb-1.5 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">已稳住</p>
            <div className="flex flex-wrap gap-1.5">
              {summary.mastered.map((name) => (
                <Badge key={name} tone="jade">
                  {name}
                </Badge>
              ))}
            </div>
          </div>
        ) : null}

        <p className="mb-1.5 text-[11px] font-medium uppercase tracking-[0.14em] text-muted">下一步</p>
        <ol className="space-y-2">
          {(summary.next_steps ?? ["再完成一轮同类训练以巩固。"]).map((step, index) => (
            <li key={index} className="flex gap-2 text-[13px] leading-relaxed text-ink-soft">
              <span className="num mt-0.5 text-[11px] font-medium text-accent">{index + 1}</span>
              {step}
            </li>
          ))}
        </ol>

        <div className="mt-6 flex flex-wrap gap-2 border-t border-line pt-4">
          <Button variant="primary" onClick={() => navigate(data.reason?.retest ? "/training" : "/weakness")}>
            {data.reason?.retest ? "查看复测对比" : "回到薄弱点"}
          </Button>
          <Button variant="secondary" onClick={onRestart}>
            再看一遍本轮
          </Button>
        </div>
      </Card>
    </div>
  );
}
