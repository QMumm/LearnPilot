import { ArrowLeft, ArrowRight, Bookmark, Check, Clock, Send, Timer } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import { qk, useAttempt, useSubmitAttempt } from "../api/queries";
import type { AttemptDetail, Question } from "../api/types";
import { AnswerEditor, DifficultyDots, QuestionStem } from "../components/question";
import { Badge, Button, Card, Modal, Skeleton, useToast } from "../components/ui";
import { answerSaveQueue } from "../lib/answer-autosave";
import {
  QUESTION_TYPE_LABELS,
  answerIsEmpty,
  cn,
  difficultyDots,
  formatClock,
  formatDate,
  formatNumber,
} from "../lib/utils";

export function shouldOpenAttemptReport(status: string): boolean {
  return status !== "in_progress";
}

export function ExamPlayerPage() {
  const { attemptId } = useParams<{ attemptId: string }>();
  // React Router can reuse the route element when only the parameter changes.
  // Remount the stateful player so answers, debounce queues and timers never
  // leak from one attempt into another.
  return <ExamPlayer key={attemptId ?? "missing"} attemptId={attemptId} />;
}

function ExamPlayer({ attemptId }: { attemptId?: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const attempt = useAttempt(attemptId);
  const submit = useSubmitAttempt();
  const queryClient = useQueryClient();
  const [queue] = useState(() => answerSaveQueue(attemptId ?? "missing", async (questionId, response) => {
    const saved = await api.saveAnswer(attemptId!, questionId, response);
    // A background read may have captured the answer before this PATCH.
    // Cancel it before publishing the newer value so it cannot restore old data.
    await queryClient.cancelQueries({ queryKey: qk.attempt(attemptId!), exact: true });
    // Keep a quick return to this route consistent with the completed save.
    queryClient.setQueryData<AttemptDetail>(qk.attempt(attemptId!), (current) => {
      if (!current) return current;
      const previous = current.answers.find((answer) => answer.question_id === questionId);
      const answer = previous ? { ...previous, response } : {
        question_id: questionId, response, is_correct: null, score: null,
        grading_source: "pending", needs_review: false, feedback: {},
      };
      return { ...current, attempt: saved, answers: [...current.answers.filter((entry) => entry.question_id !== questionId), answer] };
    });
  }));
  const saveState = useSyncExternalStore(queue.subscribe, queue.getSnapshot, queue.getSnapshot);

  const flagStorageKey = attemptId ? `learnpilot.flagged.${attemptId}` : null;
  const [responses, setResponses] = useState<Record<string, Record<string, unknown>>>({});
  const [flagged, setFlagged] = useState<Record<string, boolean>>(() => {
    if (!attemptId) return {};
    try {
      const raw = window.localStorage.getItem(`learnpilot.flagged.${attemptId}`);
      const parsed = raw ? (JSON.parse(raw) as unknown) : null;
      return parsed && typeof parsed === "object" ? (parsed as Record<string, boolean>) : {};
    } catch {
      return {};
    }
  });
  const [index, setIndex] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const [remaining, setRemaining] = useState<number | null>(null);
  const [transition, setTransition] = useState<"exit" | "submit" | null>(null);
  const transitionRef = useRef(false);
  const deadlineSubmissionStarted = useRef(false);
  const initialized = useRef(false);

  useEffect(() => {
    if (!flagStorageKey) return;
    try {
      const activeIds = Object.keys(flagged).filter((key) => flagged[key]);
      if (activeIds.length === 0) window.localStorage.removeItem(flagStorageKey);
      else window.localStorage.setItem(flagStorageKey, JSON.stringify(flagged));
    } catch {
      /* storage unavailable */
    }
  }, [flagStorageKey, flagged]);

  useEffect(() => {
    const flush = () => { if (initialized.current) void queue.flush().catch(() => {}); };
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!queue.getSnapshot().pendingIds.length) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", beforeUnload);
    window.addEventListener("pagehide", flush);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      window.removeEventListener("pagehide", flush);
      // Side navigation saves in the background; failed edits remain in storage.
      flush();
    };
  }, [queue]);

  const data = attempt.data;
  const questions = useMemo(() => data?.questions ?? [], [data?.questions]);

  // initialise responses once
  useEffect(() => {
    if (!data || initialized.current || data.attempt.status !== "in_progress") return;
    initialized.current = true;
    queue.retain(data.questions.map((question) => question.id));
    const initial: Record<string, Record<string, unknown>> = {};
    for (const question of data.questions) {
      const answer = data.answers.find((item) => item.question_id === question.id);
      initial[question.id] = answer?.response ?? {};
    }
    setResponses({ ...initial, ...queue.drafts() });
    void queue.flush().catch(() => {});
  }, [data, queue]);

  // Submitted attempts cannot be edited; continue from their report instead.
  useEffect(() => {
    if (data && shouldOpenAttemptReport(data.attempt.status)) {
      queue.discard();
      if (flagStorageKey) {
        try { window.localStorage.removeItem(flagStorageKey); } catch { /* ignore */ }
      }
      navigate(`/attempts/${data.attempt.id}/report`, { replace: true });
    }
  }, [data?.attempt.status, data?.attempt.id, flagStorageKey, navigate, queue]);

  // countdown
  const timeLimitSec = data?.exam.time_limit_sec ?? 0;
  const startedAt = data?.attempt.started_at;
  useEffect(() => {
    if (!startedAt || !timeLimitSec) {
      setRemaining(null);
      return;
    }
    const startedMs = new Date(startedAt).getTime();
    if (!Number.isFinite(startedMs)) {
      setRemaining(null);
      return;
    }
    const deadline = startedMs + timeLimitSec * 1000;
    const tick = () => setRemaining(Math.max(0, Math.round((deadline - Date.now()) / 1000)));
    tick();
    const handle = window.setInterval(tick, 1000);
    return () => window.clearInterval(handle);
  }, [timeLimitSec, startedAt]);

  const updateResponse = (question: Question, next: Record<string, unknown>) => {
    if (transitionRef.current || !initialized.current) return;
    setResponses((current) => ({ ...current, [question.id]: next }));
    queue.change(question.id, next);
  };

  const answeredCount = questions.filter((question) =>
    !answerIsEmpty(responses[question.id]),
  ).length;
  const flaggedCount = questions.filter((question) => Boolean(flagged[question.id])).length;

  const doSubmit = async () => {
    if (!attemptId || transitionRef.current) return;
    transitionRef.current = true;
    setTransition("submit");
    setConfirming(false);
    try {
      await queue.flush();
      await submit.mutateAsync(attemptId);
      if (flagStorageKey) {
        try { window.localStorage.removeItem(flagStorageKey); } catch { /* ignore */ }
      }
      navigate(`/attempts/${attemptId}/report`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    } finally {
      transitionRef.current = false;
      setTransition(null);
    }
  };

  const exit = async () => {
    if (!data || transitionRef.current) return;
    transitionRef.current = true;
    setTransition("exit");
    try {
      await queue.flush();
      navigate(`/exams/${data.exam.id}`);
    } catch (error) {
      toast.push(`保存失败，请重试后退出：${(error as Error).message}`, "error");
    } finally {
      transitionRef.current = false;
      setTransition(null);
    }
  };

  // keyboard navigation
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        questions.length === 0 ||
        confirming ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey
      ) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) ||
          target.isContentEditable ||
          target.closest('[role="radiogroup"], [role="dialog"]'))
      ) {
        return;
      }
      if (event.key === "ArrowLeft") setIndex((value) => Math.max(0, value - 1));
      if (event.key === "ArrowRight") setIndex((value) => Math.min(questions.length - 1, value + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [questions.length, confirming]);

  // Try once at the deadline, then resume automatically when failed saves recover.
  // A failed submission itself remains manually retryable without a retry loop.
  useEffect(() => {
    if (remaining !== 0 || data?.attempt.status !== "in_progress") return;
    const firstTry = !deadlineSubmissionStarted.current;
    deadlineSubmissionStarted.current = true;
    if (firstTry || saveState.pendingIds.length === 0) {
      void doSubmit();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [remaining, saveState.pendingIds.length, data?.attempt.status]);

  if (attempt.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-12" />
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

  const safeIndex = Math.max(0, Math.min(index, questions.length - 1));
  const question = questions[safeIndex];
  const value = responses[question.id] ?? {};
  const answering = saveState.pendingIds.includes(question.id);
  const saveErrors = Object.values(saveState.errors);
  const busy = transition !== null;
  const isFlagged = Boolean(flagged[question.id]);
  const progressPct = questions.length > 0 ? Math.round((answeredCount / questions.length) * 100) : 0;

  return (
    <div className="space-y-5">
      <Card className="sticky top-[calc(97px+env(safe-area-inset-top))] z-20 overflow-hidden bg-paper-soft/95 backdrop-blur-md md:top-3">
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => void exit()}
              disabled={busy}
              className="inline-flex shrink-0 items-center gap-1 text-[12px] text-muted hover:text-ink"
            >
              <ArrowLeft size={13} /> 退出
            </button>
            <div className="h-4 w-px shrink-0 bg-line" />
            <p className="truncate font-serif-cn text-[14.5px] text-ink">{data.exam.title}</p>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 sm:gap-3">
            {remaining !== null ? (
              <span
                className={cn(
                  "num inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[12.5px] font-medium",
                  remaining < 120
                    ? "border-danger/35 bg-danger-soft text-danger"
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
              <span className="num font-medium text-ink">{answeredCount}</span>/{questions.length} 已答
            </span>
            <Button variant="primary" size="sm" icon={<Send size={13} />} loading={transition === "submit"} disabled={busy} onClick={() => setConfirming(true)}>
              {transition === "submit" ? "正在保存并交卷…" : "交卷"}
            </Button>
          </div>
        </div>
        <div className="h-[3px] w-full bg-paper-deep" aria-hidden="true">
          <div
            className="h-full bg-jade transition-[width] duration-300 ease-out"
            style={{ width: `${progressPct}%` }}
          />
        </div>
      </Card>

      {remaining === 0 ? (
        <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-danger/25 bg-danger-soft/60 px-3.5 py-2.5 text-[12.5px] text-danger">
          <span>
            {saveState.pendingIds.length > 0
              ? "考试时间已到，答案已锁定；保存恢复后会继续交卷。"
              : "考试时间已到，答案已锁定；如自动交卷未完成，可手动重试。"}
          </span>
          {saveState.pendingIds.length === 0 ? (
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void doSubmit()}>
              重试交卷
            </Button>
          ) : null}
        </div>
      ) : null}

      {saveErrors.length > 0 ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-[12.5px] text-danger">
          <div className="min-w-0 flex-1">
            <p className="font-medium">保存失败</p>
            <p className="mt-1 break-words">{saveErrors[0]}。还有 {saveState.pendingIds.length} 道题未保存，请重试后再交卷。</p>
          </div>
          <Button size="sm" disabled={busy} onClick={() => {
            void queue.flush().catch((error: Error) => toast.push(`保存失败：${error.message}`, "error"));
          }}>重试保存</Button>
        </div>
      ) : null}
      {saveState.localBackupFailed ? (
        <p role="alert" className="text-[12.5px] text-danger">浏览器无法保留草稿，请保持页面打开直到答案保存完成。</p>
      ) : null}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_268px]">
        <Card className="p-5 sm:p-6 md:p-7">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="num font-serif-cn text-[19px] font-semibold text-ink">
              {String(question.ordinal).padStart(2, "0")}
            </span>
            <Badge tone="neutral">{QUESTION_TYPE_LABELS[question.type]}</Badge>
            <span className="num text-[12px] text-muted">{formatNumber(question.points)} 分</span>
            <DifficultyDots value={question.difficulty} />
            <span className="hidden text-[11.5px] text-muted sm:inline">
              {difficultyDots(question.difficulty)} 级难度
            </span>
            <div className="ml-auto flex items-center gap-2.5">
              <button
                type="button"
                aria-pressed={isFlagged}
                onClick={() => setFlagged((current) => ({ ...current, [question.id]: !isFlagged }))}
                className={cn(
                  "inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11.5px] font-medium transition-colors",
                  isFlagged
                    ? "border-gold/40 bg-gold-soft/75 text-gold"
                    : "border-line bg-paper-soft text-muted hover:border-line-strong hover:text-ink",
                )}
              >
                <Bookmark size={12} className={isFlagged ? "fill-current" : undefined} />
                {isFlagged ? "已标记" : "标记"}
              </button>
              <span
                className={cn(
                  "text-[11.5px] font-medium",
                  saveState.errors[question.id]
                    ? "text-danger"
                    : answering
                      ? "text-gold"
                      : answerIsEmpty(value)
                        ? "text-muted"
                        : "text-jade",
                )}
              >
                {saveState.errors[question.id] ? "未保存" : answering ? "保存中…" : answerIsEmpty(value) ? "未作答" : "已保存"}
              </span>
            </div>
          </div>

          <QuestionStem text={question.stem} className="mt-4" />

          <AnswerEditor
            question={question}
            value={value}
            onChange={(next) => updateResponse(question, next)}
            disabled={busy || remaining === 0}
          />

          <div className="mt-7 flex items-center justify-between gap-2 border-t border-line pt-4">
            <Button
              variant="ghost"
              icon={<ArrowLeft size={14} />}
              disabled={index === 0}
              onClick={() => setIndex((current) => Math.max(0, current - 1))}
            >
              上一题
            </Button>
            <div className="flex min-w-0 items-center justify-center gap-2">
              <span className="num text-[12px] text-muted sm:hidden">
                {index + 1} / {questions.length}
              </span>
              <div className="question-dot-rail hidden max-w-[300px] items-center gap-1 overflow-x-auto px-1 py-1 sm:flex">
                {questions.map((item, itemIndex) => (
                  <button
                    key={item.id}
                    type="button"
                    aria-label={`第 ${itemIndex + 1} 题`}
                    aria-current={itemIndex === index ? "step" : undefined}
                    onClick={() => setIndex(itemIndex)}
                    className="flex h-6 w-5 shrink-0 items-center justify-center rounded transition-colors hover:bg-paper-deep/60"
                  >
                    <span
                      className={cn(
                        "h-1.5 w-3.5 rounded-pill transition-colors",
                        itemIndex === index
                          ? "bg-ink"
                          : flagged[item.id]
                            ? "bg-gold"
                            : answerIsEmpty(responses[item.id])
                              ? "bg-line"
                              : "bg-jade/70",
                      )}
                    />
                  </button>
                ))}
              </div>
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
              <Button variant="primary" icon={<Send size={14} />} disabled={busy} onClick={() => setConfirming(true)}>
                完成并交卷
              </Button>
            )}
          </div>
        </Card>

        <Card className="h-fit p-4 lg:sticky lg:top-[84px]">
          <div className="flex items-center justify-between">
            <p className="font-serif-cn text-[14.5px] text-ink">答题卡</p>
            <span className="num text-[11.5px] text-muted">
              {answeredCount}/{questions.length}
            </span>
          </div>
          <div className="mt-3 grid grid-cols-5 gap-1.5 lg:grid-cols-4">
            {questions.map((item, itemIndex) => {
              const answered = !answerIsEmpty(responses[item.id]);
              const itemFlagged = Boolean(flagged[item.id]);
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setIndex(itemIndex)}
                  aria-current={itemIndex === safeIndex ? "step" : undefined}
                  aria-label={`第 ${itemIndex + 1} 题，${answered ? "已作答" : "未作答"}${itemFlagged ? "，已标记待复查" : ""}`}
                  className={cn(
                    "num relative flex h-9 items-center justify-center rounded-lg border text-[12.5px] font-medium transition-colors",
                    itemIndex === safeIndex
                      ? "border-ink bg-ink text-paper-soft shadow-[0_3px_10px_-6px_rgba(25,40,62,0.75)]"
                      : answered
                        ? "border-jade/40 bg-jade-soft text-jade"
                        : "border-line bg-paper-soft text-muted hover:border-line-strong hover:text-ink",
                    itemFlagged && itemIndex !== safeIndex && "ring-1 ring-gold",
                  )}
                >
                  {itemIndex + 1}
                  {itemFlagged ? (
                    <span
                      aria-hidden="true"
                      className="absolute left-1 top-1 h-1.5 w-1.5 rounded-full bg-gold"
                    />
                  ) : null}
                  {answered && itemIndex !== safeIndex ? (
                    <Check size={9} className="absolute right-1 top-1" />
                  ) : null}
                </button>
              );
            })}
          </div>
          <div className="mt-3.5 space-y-1.5 border-t border-line pt-3 text-[11.5px] text-muted">
            <p className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px] border border-jade/40 bg-jade-soft" /> 已作答
            </p>
            <p className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px] border border-line bg-paper-soft" /> 未作答
            </p>
            <p className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-gold" /> 待复查（{flaggedCount}）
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
            : flaggedCount > 0
              ? `所有题目均已作答，但有 ${flaggedCount} 道题标记了待复查。`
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
        <div className="space-y-2">
          <div className="flex items-center justify-between rounded-lg border border-line bg-paper-deep/40 px-3.5 py-3 text-[13px]">
            <span className="text-muted">已作答</span>
            <span className="num font-medium text-ink">
              {answeredCount} / {questions.length}
            </span>
          </div>
          {flaggedCount > 0 ? (
            <div className="flex items-center justify-between rounded-lg border border-gold/30 bg-gold-soft/45 px-3.5 py-2.5 text-[12.5px]">
              <span className="text-gold">标记待复查</span>
              <span className="num font-medium text-gold">{flaggedCount} 题</span>
            </div>
          ) : null}
        </div>
      </Modal>
    </div>
  );
}
