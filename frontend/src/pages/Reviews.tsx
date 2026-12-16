import { ArrowLeft, ArrowRight, BookOpen, CalendarClock, Check, CircleAlert, RefreshCw, Search, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api } from "../api/client";
import { useAnswerReview, useReviewCard, useReviews } from "../api/queries";
import type { ReviewAnswerResult, ReviewCard, ReviewCardDetail, ReviewStatus } from "../api/types";
import { PageHeader } from "../components/layout";
import { MathText } from "../components/math-text";
import { AnswerEditor, AnswerFeedback, DifficultyDots, QuestionStem } from "../components/question";
import { Badge, Button, Card, EmptyState, ErrorNote, Input, Segmented, Skeleton } from "../components/ui";
import { feedbackText, studentAnswerText } from "../lib/answers";
import { useActiveSubject } from "../lib/subject";
import { QUESTION_TYPE_LABELS, answerIsEmpty, cn, formatDate, formatNumber } from "../lib/utils";

export function reviewIsDue(card: Pick<ReviewCard, "status" | "due_at">, now = Date.now()): boolean {
  return card.status === "active" && new Date(card.due_at).getTime() <= now;
}

export function reviewResultExpired(card: ReviewCardDetail, result: ReviewAnswerResult | null, now = Date.now()): boolean {
  if (!result) return false;
  return card.id !== result.card.id || card.source_attempt_id !== result.card.source_attempt_id
    || card.review_count > result.card.review_count
    || (card.review_count === result.card.review_count && reviewIsDue(card, now));
}

function StreakDots({ streak, mastered }: { streak: number; mastered: boolean }) {
  return (
    <span className="inline-flex items-center gap-1" title={`连续满分 ${streak}/3 次`}>
      {[0, 1, 2].map((index) => (
        <span
          key={index}
          className={cn(
            "h-2 w-2 rounded-full transition-colors",
            mastered || index < streak ? "bg-jade" : "bg-line-strong/70",
          )}
        />
      ))}
    </span>
  );
}

function LoadingReviews() {
  return <div className="space-y-4"><Skeleton className="h-10 w-1/3" /><Skeleton className="h-24" /><Skeleton className="h-64" /></div>;
}

export function ReviewsPage() {
  const { subject, isLoading, error, refetch } = useActiveSubject();
  if (isLoading) return <LoadingReviews />;
  if (error) return <ErrorNote message={error.message} onRetry={refetch} />;
  if (!subject) return <EmptyState title="请先创建学习空间" description="在设置中创建学习空间后，即可收集错题。" action={<Link to="/settings">前往设置</Link>} />;
  return <ReviewList key={subject.id} subjectId={subject.id} />;
}

function ReviewList({ subjectId }: { subjectId: string }) {
  const [status, setStatus] = useState<ReviewStatus>("due");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const reviews = useReviews(subjectId, { status, query, page, page_size: 20 });
  const data = reviews.data;
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / 20));

  useEffect(() => {
    if (data && page > pages) setPage(pages);
  }, [data, page, pages]);

  const counts: { key: ReviewStatus; label: string; value?: number; tone: string }[] = [
    { key: "all", label: "收录错题", value: data?.stats.total, tone: "text-ink" },
    { key: "due", label: "到期复习", value: data?.stats.due, tone: "text-accent" },
    { key: "active", label: "复习中", value: data?.stats.active, tone: "text-gold" },
    { key: "mastered", label: "已掌握", value: data?.stats.mastered, tone: "text-jade" },
  ];

  return (
    <div className="space-y-6">
      <PageHeader eyebrow="巩固与复习" icon={<BookOpen size={12} />} title="错题本"
        description="考试中确认失分的题目自动收录。重新作答后安排下次复习，连续答对三次后标记为已掌握。"
        actions={<Button icon={<RefreshCw size={14} />} loading={reviews.isFetching} onClick={() => void reviews.refetch()}>刷新</Button>} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {counts.map((item) => {
          const active = status === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => { setStatus(item.key); setPage(1); }}
              className="text-left"
            >
              <Card
                className={cn(
                  "paper-card-hover px-4 py-3.5",
                  active && "border-ink/60 bg-white ring-1 ring-ink/15",
                )}
              >
                <p className="text-[12px] font-medium text-muted">{item.label}</p>
                <p className={cn("num mt-1.5 font-serif-cn text-[26px] font-semibold leading-none", item.tone)}>
                  {item.value ?? "—"}
                  <span className="ml-1 font-sans-cn text-[12px] font-normal text-muted">题</span>
                </p>
              </Card>
            </button>
          );
        })}
      </div>

      <form
        className="flex flex-wrap items-center gap-2.5"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(search.trim());
          setPage(1);
        }}
      >
        <Segmented
          label="错题状态"
          value={status}
          onChange={(value) => {
            setStatus(value);
            setPage(1);
          }}
          options={[
            { value: "due", label: "到期复习" },
            { value: "active", label: "复习中" },
            { value: "mastered", label: "已掌握" },
            { value: "all", label: "全部错题" },
          ]}
        />
        <div className="relative min-w-44 flex-1">
          <Input
            aria-label="搜索错题"
            placeholder="搜索题目或试卷"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            className="pr-8"
          />
          {search || query ? (
            <button
              type="button"
              aria-label="清空搜索"
              onClick={() => {
                setSearch("");
                setQuery("");
                setPage(1);
              }}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted hover:text-ink"
            >
              <X size={14} />
            </button>
          ) : null}
        </div>
        <Button type="submit" icon={<Search size={14} />}>搜索</Button>
      </form>

      {reviews.isError ? <ErrorNote message={reviews.error.message} onRetry={() => void reviews.refetch()} /> : null}
      {reviews.isLoading ? <LoadingReviews /> : data && data.items.length === 0 ? (
        <EmptyState icon={<BookOpen size={20} />} title={query ? "没有匹配的错题" : status === "due" ? "当前没有到期错题" : "还没有这一类错题"}
          description={query ? "试试其他关键词，或清空搜索。" : status === "due" ? "可以查看复习中的题目与下次复习时间，或完成一份新试卷。" : "完成试卷判分后，确认失分的题目会自动进入错题本；待人工评分的题目暂不收录。"}
          action={
            query ? (
              <Button onClick={() => { setSearch(""); setQuery(""); setPage(1); }}>清空搜索</Button>
            ) : status === "due" ? (
              <Button onClick={() => { setStatus("all"); setPage(1); }}>查看全部错题</Button>
            ) : (
              <Link to="/exams" className="text-[13px] font-medium text-accent hover:underline">前往试卷 →</Link>
            )
          } />
      ) : data ? (
        <div className="space-y-3">
          {data.items.map((card) => (
            <Card key={card.id} as="article" className="paper-card-hover p-4 md:p-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge>{QUESTION_TYPE_LABELS[card.question.type]}</Badge>
                  <Badge tone={card.status === "mastered" ? "jade" : reviewIsDue(card) ? "gold" : "neutral"}>
                    {card.status === "mastered" ? "已掌握" : reviewIsDue(card) ? "已到期" : "等待复习"}
                  </Badge>
                  <StreakDots streak={card.streak} mastered={card.status === "mastered"} />
                  <span className="num text-[12px] text-muted">失分 {card.wrong_count} 次 · 连续答对 {card.streak}/3 次</span>
                </div>
                <span className="text-[12px] text-muted">{card.status === "mastered" ? "最近复习" : "复习时间"} {formatDate(card.status === "mastered" ? card.last_reviewed_at : card.due_at)}</span>
              </div>
              <Link to={`/reviews/${card.id}`} className="block whitespace-pre-wrap font-serif-cn text-[15.5px] leading-relaxed text-ink transition-colors hover:text-accent">
                <MathText text={card.question.stem} />
              </Link>
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-line/70 pt-3">
                <div className="min-w-0 space-y-1">
                  <p className="text-[12px] text-muted">{card.exam_title} · 第 {card.question.ordinal} 题</p>
                  {card.kp_names.length ? (
                    <div className="flex flex-wrap gap-1.5">
                      {card.kp_names.map((name) => (
                        <span key={name} className="rounded bg-paper-deep/80 px-1.5 py-0.5 text-[11px] text-ink-soft">
                          {name}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
                <Link to={`/reviews/${card.id}`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ink transition-colors hover:text-accent">{reviewIsDue(card) ? "重新作答" : "查看复盘"}<ArrowRight size={14} /></Link>
              </div>
            </Card>
          ))}
          <div className="flex items-center justify-between gap-3 pt-2 text-[12px] text-muted">
            <span className="num">共 {data.total} 题 · 第 {page}/{pages} 页</span>
            <div className="flex gap-2">
              <Button size="sm" disabled={page <= 1 || reviews.isFetching} onClick={() => setPage((value) => value - 1)}>上一页</Button>
              <Button size="sm" disabled={page >= pages || reviews.isFetching} onClick={() => setPage((value) => value + 1)}>下一页</Button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function ReviewSessionPage() {
  const { id } = useParams<{ id: string }>();
  const { subject, setSubjectId, isLoading } = useActiveSubject();
  const review = useReviewCard(id);
  if (review.isLoading || isLoading) return <LoadingReviews />;
  if (review.isError && !review.data) return <ErrorNote message={review.error.message} onRetry={() => void review.refetch()} />;
  if (!review.data) return <EmptyState title="错题不存在" action={<Link to="/reviews">返回错题本</Link>} />;
  if (subject?.id !== review.data.subject_id) return <EmptyState title="这道题属于另一个学习空间" description="请切换到题目所属的学习空间后继续。" action={<Button onClick={() => setSubjectId(review.data!.subject_id)}>切换到所属空间</Button>} />;
  return <>
    {review.isError ? <div className="mb-4"><ErrorNote message={review.error.message} onRetry={() => void review.refetch()} /></div> : null}
    <ReviewExercise key={`${subject.id}:${id}:${review.data.source_attempt_id}`} card={review.data} />
  </>;
}

function ReviewExercise({ card }: { card: ReviewCardDetail }) {
  const answerReview = useAnswerReview();
  const [response, setResponse] = useState<Record<string, unknown>>({});
  const [result, setResult] = useState<ReviewAnswerResult | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [hasViewedAnswer, setHasViewedAnswer] = useState(false);
  const [now, setNow] = useState(Date.now);
  const dueReviews = useReviews(card.subject_id, { status: "due", page_size: 2 });

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  const resultExpired = reviewResultExpired(card, result, now);
  const resetMutation = answerReview.reset;
  useEffect(() => {
    if (!resultExpired) return;
    setResult(null);
    setResponse({});
    setRevealed(false);
    setHasViewedAnswer(false);
    resetMutation();
  }, [resultExpired, resetMutation]);

  const current = result?.card ?? card;
  useEffect(() => {
    if (hasViewedAnswer || result) {
      void api.solutionsShown(card.source_attempt_id, card.question.id).catch(() => undefined);
    }
  }, [hasViewedAnswer, result, card.source_attempt_id, card.question.id]);
  const due = reviewIsDue(current, now);
  const next = dueReviews.data?.items.find((item) => item.id !== card.id);
  const submit = async () => {
    try {
      const answered = await answerReview.mutateAsync({ id: card.id, response, expectedReviewCount: card.review_count });
      setResult(answered);
    } catch {
      // The mutation refreshes server state; keep the draft for a recoverable retry.
    }
  };

  return (
    <div className="space-y-5">
      <Link to="/reviews" className="inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink"><ArrowLeft size={14} /> 返回错题本</Link>
      <PageHeader eyebrow="间隔复习" icon={<CalendarClock size={12} />} title={result ? "本次复习已完成" : "把这道题真正学会"}
        description={`${current.exam_title} · 已复习 ${current.review_count} 次 · 连续答对 ${current.streak}/3 次`} />

      {result ? (
        <Card className={cn("p-4", result.answer.is_correct ? "border-jade/30 bg-jade-soft/45" : "border-gold/30 bg-gold-soft/45")} as="section">
          <p className="flex items-center gap-2 text-[14px] font-medium text-ink">{result.answer.is_correct ? <Check size={16} className="text-jade" /> : <CircleAlert size={16} className="text-gold" />}
            {current.status === "mastered"
              ? "连续三次答对，这道题已标记为掌握。"
              : result.answer.is_correct
                ? "本次作答正确，下一轮继续巩固。"
                : current.interval_days === 1
                  ? "已记录本次复习，明天再试一次。"
                  : `已记录本次复习，${current.interval_days} 天后再试一次。`}
          </p>
          {current.status !== "mastered" ? <p className="mt-2 text-[13px] text-ink-soft">下次复习：{formatDate(current.due_at)}。按计划复习有助于巩固记忆。</p> : null}
          <div className="mt-4 flex flex-wrap gap-3">
            {next ? <Link className="inline-flex items-center gap-1 text-[13px] font-medium text-ink hover:text-accent" to={`/reviews/${next.id}`}>下一道到期错题<ArrowRight size={14} /></Link> : null}
            <Link to="/reviews" className="text-[13px] text-ink-soft hover:text-ink">{next ? "返回错题本" : "查看复习计划"}</Link>
          </div>
        </Card>
      ) : !due ? (
        <Card className="p-4"><p className="text-[13px] text-ink-soft">{current.status === "mastered" ? "这道题已掌握，可以展开解析回顾。" : `尚未到复习时间，下次复习：${formatDate(current.due_at)}。可以先展开解析回顾。`}</p></Card>
      ) : null}

      <Card className="p-5 md:p-7" as="section">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Badge>{QUESTION_TYPE_LABELS[current.question.type]}</Badge>
          <DifficultyDots value={current.question.difficulty} />
          <span className="num text-[12px] text-muted">{formatNumber(current.question.points)} 分</span>
          <StreakDots streak={current.streak} mastered={current.status === "mastered"} />
          {current.kp_names.map((name) => <Badge key={name}>{name}</Badge>)}
        </div>
        <QuestionStem text={current.question.stem} />
        <AnswerEditor question={current.question} value={result?.answer.response ?? response} onChange={setResponse} disabled={!due || Boolean(result) || answerReview.isPending} />
        {result ? <AnswerFeedback question={current.question} answer={result.answer} /> : null}

        {!result && due ? (
          <div className="mt-5 space-y-3">
            {hasViewedAnswer ? <p className="text-[12px] text-gold">你已展开参考答案，本次可作为复盘练习；建议下次独立作答。</p> : <p className="text-[12px] text-muted">先独立作答，提交后查看判分、解析与下次复习时间。</p>}
            <Button variant="primary" loading={answerReview.isPending} disabled={answerIsEmpty(response)} onClick={() => void submit()}>提交本次复习</Button>
          </div>
        ) : null}
        {answerReview.isError ? <div className="mt-4"><ErrorNote message={answerReview.error.message} /></div> : null}
      </Card>

      <section className="space-y-3">
        <Button variant="ghost" aria-expanded={revealed} onClick={() => {
          setRevealed((value) => !value);
          setHasViewedAnswer(true);
        }}>{revealed ? "收起原题复盘" : "展开上次作答与参考解析"}</Button>
        {revealed ? (
          <Card className="p-5">
            <h2 className="font-serif-cn text-[17px] text-ink">原考试作答与解析</h2>
            <p className="mt-1 text-[12px] text-muted">复习记录独立保存，不改写原考试答案或成绩。</p>
            <AnswerFeedback question={current.question} answer={{ response: current.previous_response, is_correct: false, score: null, feedback: current.previous_feedback, needs_review: false, grading_source: "" }} />
            <Link className="mt-4 inline-block text-[13px] font-medium text-ink hover:text-accent" to={`/attempts/${current.source_attempt_id}/report`}>查看原成绩报告</Link>
          </Card>
        ) : null}
      </section>

      {current.history.length > 0 && (revealed || result) ? (
        <Card className="p-5" as="section">
          <h2 className="font-serif-cn text-[17px] text-ink">最近复习记录</h2>
          <div className="mt-3 divide-y divide-line">
            {current.history.map((item) => (
              <div key={item.id} className="py-3 text-[13px]">
                <div className="flex flex-wrap items-center gap-2"><Badge tone={item.is_correct ? "jade" : "danger"}>{item.is_correct ? "正确" : "待巩固"}</Badge><span className="num text-muted">{formatDate(item.created_at)} · {formatNumber(item.score)} 分</span></div>
                <p className="mt-2 whitespace-pre-wrap break-words text-ink-soft">
                  <MathText text={studentAnswerText(current.question, item.response)} />
                </p>
                {feedbackText(item.feedback) ? (
                  <p className="mt-1 break-words text-[12px] text-muted">
                    <MathText text={feedbackText(item.feedback)} />
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        </Card>
      ) : null}
    </div>
  );
}
