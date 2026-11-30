import { ArrowLeft, ArrowRight, Check, Clock, Send, Timer } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import { useAttempt, useSubmitAttempt } from "../api/queries";
import type { Question } from "../api/types";
import { AnswerEditor, DifficultyDots, QuestionStem } from "../components/question";
import { Badge, Button, Card, Modal, Skeleton, useToast } from "../components/ui";
import {
  QUESTION_TYPE_LABELS,
  answerIsEmpty,
  cn,
  difficultyDots,
  formatClock,
  formatDate,
  formatNumber,
} from "../lib/utils";

export function ExamPlayerPage() {
  const { attemptId } = useParams<{ attemptId: string }>();
  const navigate = useNavigate();
  const toast = useToast();
  const attempt = useAttempt(attemptId);
  const submit = useSubmitAttempt();

  const [responses, setResponses] = useState<Record<string, Record<string, unknown>>>({});
  const [index, setIndex] = useState(0);
  const [savingIds, setSavingIds] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [remaining, setRemaining] = useState<number | null>(null);
  const initialized = useRef(false);
  const timers = useRef<Record<string, number>>({});
  const pending = useRef<Record<string, Record<string, unknown>>>({});

  const data = attempt.data;
  const questions = useMemo(() => data?.questions ?? [], [data?.questions]);

  // initialise responses once
  useEffect(() => {
    if (!data || initialized.current) return;
    initialized.current = true;
    const initial: Record<string, Record<string, unknown>> = {};
    for (const question of data.questions) {
      const answer = data.answers.find((item) => item.question_id === question.id);
      initial[question.id] = answer?.response ?? {};
    }
    setResponses(initial);
  }, [data]);

  // already graded → jump to the report
  useEffect(() => {
    if (data?.attempt.status === "graded") {
      navigate(`/attempts/${data.attempt.id}/report`, { replace: true });
    }
  }, [data?.attempt.status, data?.attempt.id, navigate]);

  // countdown
  useEffect(() => {
    if (!data) return;
    const limit = data.exam.time_limit_sec;
    if (!limit) {
      setRemaining(null);
      return;
    }
    const deadline = new Date(data.attempt.started_at).getTime() + limit * 1000;
    const tick = () => setRemaining(Math.max(0, Math.round((deadline - Date.now()) / 1000)));
    tick();
    const handle = window.setInterval(tick, 1000);
    return () => window.clearInterval(handle);
  }, [data]);

  const persist = useCallback(
    (questionId: string, next: Record<string, unknown>) => {
      if (!attemptId) return;
      pending.current[questionId] = next;
      window.clearTimeout(timers.current[questionId]);
      setSavingIds((current) => (current.includes(questionId) ? current : [...current, questionId]));
      timers.current[questionId] = window.setTimeout(async () => {
        const payload = pending.current[questionId];
        if (!payload) return;
        try {
          await api.saveAnswer(attemptId, questionId, payload);
          delete pending.current[questionId];
        } catch (error) {
          toast.push(`保存失败：${(error as Error).message}`, "error");
        } finally {
          setSavingIds((current) => current.filter((id) => id !== questionId));
        }
      }, 450);
    },
    [attemptId, toast],
  );

  const updateResponse = (question: Question, next: Record<string, unknown>) => {
    setResponses((current) => ({ ...current, [question.id]: next }));
    persist(question.id, next);
  };

  const answeredCount = questions.filter((question) =>
    !answerIsEmpty(responses[question.id]),
  ).length;

  const doSubmit = async () => {
    if (!attemptId) return;
    setConfirming(false);
    try {
      // flush pending saves first so nothing is lost
      const entries = Object.entries(pending.current);
      if (entries.length > 0) {
        await Promise.all(
          entries.map(([questionId, payload]) => api.saveAnswer(attemptId, questionId, payload)),
        );
        pending.current = {};
      }
      await submit.mutateAsync(attemptId);
      navigate(`/attempts/${attemptId}/report`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  // keyboard navigation
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (event.key === "ArrowLeft") setIndex((value) => Math.max(0, value - 1));
      if (event.key === "ArrowRight") setIndex((value) => Math.min(questions.length - 1, value + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [questions.length]);

  // auto submit when time is up
  useEffect(() => {
    if (remaining === 0 && !submit.isPending && data?.attempt.status === "in_progress") {
      void doSubmit();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [remaining]);

  if (attempt.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10" />
        <Skeleton className="h-[420px]" />
      </div>
    );
  }

  if (attempt.isError || !data || questions.length === 0) {
    return (
      <Card className="p-8 text-center">
        <p className="font-serif-cn text-[18px] text-ink">无法加载这份作答</p>
        <p className="mt-1.5 text-[13px] text-muted">作答记录可能已失效。</p>
        <Button className="mt-4" onClick={() => navigate("/exams")}>
          返回试卷列表
        </Button>
      </Card>
    );
  }

  const question = questions[Math.min(index, questions.length - 1)];
  const value = responses[question.id] ?? {};
  const answering = savingIds.includes(question.id);

  return (
    <div className="space-y-5">
      <Card className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={() => navigate(`/exams/${data.exam.id}`)}
            className="inline-flex items-center gap-1 text-[12px] text-muted hover:text-ink"
          >
            <ArrowLeft size={13} /> 退出
          </button>
          <div className="h-4 w-px bg-line" />
          <p className="truncate font-serif-cn text-[14.5px] text-ink">{data.exam.title}</p>
        </div>

        <div className="flex items-center gap-3">
          {remaining !== null ? (
            <span
              className={cn(
                "num inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[12.5px]",
                remaining < 120
                  ? "border-danger/30 bg-danger-soft text-danger"
                  : "border-line bg-paper-soft text-ink-soft",
              )}
            >
              <Timer size={13} /> {formatClock(remaining)}
            </span>
          ) : null}
          <span className="hidden items-center gap-1 text-[12px] text-muted sm:flex">
            <Clock size={12} /> 开始于 {formatDate(data.attempt.started_at)}
          </span>
          <span className="text-[12px] text-muted">
            <span className="num text-ink">{answeredCount}</span>/{questions.length} 已答
          </span>
          <Button variant="primary" size="sm" icon={<Send size={13} />} onClick={() => setConfirming(true)}>
            交卷
          </Button>
        </div>
      </Card>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_260px]">
        <Card className="p-6 md:p-7">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="num font-serif-cn text-[18px] text-ink">
              {String(question.ordinal).padStart(2, "0")}
            </span>
            <Badge tone="neutral">{QUESTION_TYPE_LABELS[question.type]}</Badge>
            <span className="num text-[12px] text-muted">{formatNumber(question.points)} 分</span>
            <DifficultyDots value={question.difficulty} />
            <span className="text-[11.5px] text-muted">
              {difficultyDots(question.difficulty)} 级难度
            </span>
            <span className="ml-auto text-[11.5px] text-muted">
              {answering ? "保存中…" : answerIsEmpty(value) ? "未作答" : "已保存"}
            </span>
          </div>

          <QuestionStem text={question.stem} className="mt-4" />

          <AnswerEditor
            question={question}
            value={value}
            onChange={(next) => updateResponse(question, next)}
          />

          <div className="mt-7 flex items-center justify-between border-t border-line pt-4">
            <Button
              variant="ghost"
              icon={<ArrowLeft size={14} />}
              disabled={index === 0}
              onClick={() => setIndex((current) => Math.max(0, current - 1))}
            >
              上一题
            </Button>
            <div className="flex items-center gap-1.5">
              {questions.map((item, itemIndex) => (
                <button
                  key={item.id}
                  type="button"
                  aria-label={`第 ${itemIndex + 1} 题`}
                  onClick={() => setIndex(itemIndex)}
                  className={cn(
                    "h-1.5 w-4 rounded-pill transition-colors",
                    itemIndex === index
                      ? "bg-ink"
                      : answerIsEmpty(responses[item.id])
                        ? "bg-line"
                        : "bg-jade/60",
                  )}
                />
              ))}
            </div>
            {index < questions.length - 1 ? (
              <Button
                variant="secondary"
                icon={<ArrowRight size={14} />}
                onClick={() => setIndex((current) => Math.min(questions.length - 1, current + 1))}
              >
                下一题
              </Button>
            ) : (
              <Button variant="primary" icon={<Send size={14} />} onClick={() => setConfirming(true)}>
                完成并交卷
              </Button>
            )}
          </div>
        </Card>

        <Card className="h-fit p-4 lg:sticky lg:top-[84px]">
          <div className="flex items-center justify-between">
            <p className="font-serif-cn text-[14px] text-ink">答题卡</p>
            <span className="num text-[11.5px] text-muted">
              {answeredCount}/{questions.length}
            </span>
          </div>
          <div className="mt-3 grid grid-cols-4 gap-2">
            {questions.map((item, itemIndex) => {
              const answered = !answerIsEmpty(responses[item.id]);
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setIndex(itemIndex)}
                  aria-current={itemIndex === index}
                  className={cn(
                    "num relative flex h-9 items-center justify-center rounded-md border text-[12.5px] transition-colors",
                    itemIndex === index
                      ? "border-ink bg-ink text-paper-soft"
                      : answered
                        ? "border-jade/40 bg-jade-soft text-jade"
                        : "border-line bg-paper-soft text-muted hover:border-line-strong",
                  )}
                >
                  {itemIndex + 1}
                  {answered && itemIndex !== index ? (
                    <Check size={9} className="absolute right-1 top-1" />
                  ) : null}
                </button>
              );
            })}
          </div>
          <div className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px] text-muted">
            <p className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px] border border-jade/40 bg-jade-soft" /> 已作答
            </p>
            <p className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px] border border-line bg-paper-soft" /> 未作答
            </p>
            <p className="pt-1">快捷键：← → 切换题目</p>
          </div>
        </Card>
      </div>

      <Modal
        open={confirming}
        onClose={() => setConfirming(false)}
        title="确认交卷？"
        width="sm"
        description={
          answeredCount < questions.length
            ? `还有 ${questions.length - answeredCount} 道题未作答，交卷后无法修改。`
            : "所有题目均已作答，交卷后将立即判分。"
        }
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              继续作答
            </Button>
            <Button variant="primary" loading={submit.isPending} onClick={() => void doSubmit()}>
              确认交卷
            </Button>
          </>
        }
      >
        <div className="flex items-center justify-between rounded-md border border-line bg-paper-deep/40 px-3.5 py-3 text-[13px]">
          <span className="text-muted">已作答</span>
          <span className="num text-ink">
            {answeredCount} / {questions.length}
          </span>
        </div>
      </Modal>
    </div>
  );
}
