import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToReadableStream, renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import { api, ApiError } from "../api/client";
import { qk } from "../api/queries";
import type { ReviewAnswerResult, ReviewCardDetail, Subject } from "../api/types";
import { AnswerFeedback } from "../components/question";
import { ToastProvider } from "../components/ui";
import { SubjectProvider } from "../lib/subject";
import { reviewIsDue, reviewResultExpired } from "../pages/Reviews";

const subject: Subject = {
  id: "space-1", name: "数据结构", description: "", color: "#2F6C5B", created_at: "2026-01-01T00:00:00Z",
  material_count: 1, kp_count: 1, exam_count: 1,
};

const card: ReviewCardDetail = {
  id: "review-1", subject_id: subject.id, source_attempt_id: "attempt-1", exam_title: "链表测验",
  question: {
    id: "question-1", exam_id: "exam-1", ordinal: 1, type: "short", stem: "请解释链表的插入过程",
    options: [], points: 5, difficulty: 2, kp_ids: ["kp-1"],
    answer: { model_answer: "参考答案唯一标记" }, explanation: "解析唯一标记", rubric: [], source_chunk_ids: [],
  },
  previous_response: { text: "原作答唯一标记" }, previous_feedback: { comment: "原反馈唯一标记" },
  wrong_count: 1, review_count: 0, streak: 0, interval_days: 0, status: "active",
  due_at: "2026-01-01T00:00:00Z", last_reviewed_at: null, kp_names: ["链表"],
  history: [{ id: "history-1", response: { text: "历史作答唯一标记" }, score: 0, is_correct: false, feedback: {}, created_at: "2026-01-01T00:00:00Z" }],
};

async function renderReview(path: string, detail = card, activeSubject = subject): Promise<string> {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity, gcTime: Infinity } } });
  client.setQueryData(qk.subjects, [activeSubject]);
  client.setQueryData(qk.review(detail.id), detail);
  client.setQueryData(qk.reviews(activeSubject.id), {
    items: [detail], total: 1, page: 1, page_size: 20,
    stats: { total: 1, active: 1, due: 1, mastered: 0 },
  });
  const errors: unknown[] = [];
  const stream = await renderToReadableStream(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <SubjectProvider><ToastProvider><App /></ToastProvider></SubjectProvider>
      </MemoryRouter>
    </QueryClientProvider>,
    { onError: (error) => { errors.push(error); } },
  );
  await stream.allReady;
  if (errors.length) throw errors[0];
  return new Response(stream).text();
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("mistake notebook", () => {
  it("renders collected questions and the review link without previous responses", async () => {
    const html = await renderReview("/reviews");
    expect(html).toContain("请解释链表的插入过程");
    expect(html).toContain('href="/reviews/review-1"');
    expect(html).toContain("链表测验");
    expect(html).toContain('placeholder="搜索题目或试卷"');
    expect(html).not.toContain("原作答唯一标记");
    expect(html).not.toContain("参考答案唯一标记");
  });

  it("starts a due review with an empty response and concealed solution and history", async () => {
    const html = await renderReview("/reviews/review-1");
    expect(html).toContain("请解释链表的插入过程");
    expect(html).toContain("提交本次复习");
    expect(html).toContain("展开上次作答与参考解析");
    for (const hidden of ["原作答唯一标记", "参考答案唯一标记", "解析唯一标记", "历史作答唯一标记"]) {
      expect(html).not.toContain(hidden);
    }
  });

  it("does not offer submission before a review is due", async () => {
    const html = await renderReview("/reviews/review-1", { ...card, due_at: "2099-01-01T00:00:00Z" });
    expect(html).toContain("尚未到复习时间");
    expect(html).not.toContain("提交本次复习");
    expect(html).toContain("disabled");
  });

  it("does not show a question from another selected study space", async () => {
    const html = await renderReview("/reviews/review-1", card, { ...subject, id: "space-2" });
    expect(html).toContain("这道题属于另一个学习空间");
    expect(html).not.toContain("请解释链表的插入过程");
    expect(html).not.toContain("提交本次复习");
  });

  it("formats the saved response in grading feedback", () => {
    const html = renderToString(<AnswerFeedback question={card.question} answer={{
      response: { text: "本次实际作答" }, score: 5,
      is_correct: true, grading_source: "auto", needs_review: false, feedback: {},
    }} />);
    expect(html).toContain("本次实际作答");
    expect(html).toContain("参考答案唯一标记");
    expect(html).not.toContain("（未作答）");
  });

  it("does not mark an ungraded response as incorrect", () => {
    const html = renderToString(<AnswerFeedback question={card.question} answer={{
      response: { text: "等待 AI 判分的作答" }, score: null,
      is_correct: null, grading_source: "pending", needs_review: false, feedback: {},
    }} />);
    expect(html).toContain("待评分");
    expect(html).not.toContain("作答有误");
    expect(html).not.toContain("作答正确");
  });

  it("shows mistake badge and detail fallback for historical wrong answers without score", () => {
    const html = renderToString(<AnswerFeedback question={card.question} answer={{
      response: { text: "旧错误作答" }, score: null,
      is_correct: false, grading_source: "", needs_review: false,
      feedback: { detail: "AI 评分失败：超时，请手动给分。" },
    }} />);
    expect(html).toContain("作答有误");
    expect(html).not.toContain("待评分");
    expect(html).toContain("AI 评分失败：超时，请手动给分。");
  });

  it("treats UTC due times inclusively and excludes mastered or invalid dates", () => {
    const now = Date.parse("2026-11-30T08:00:00Z");
    expect(reviewIsDue({ status: "active", due_at: "2026-11-30T08:00:00Z" }, now)).toBe(true);
    expect(reviewIsDue({ status: "active", due_at: "2026-11-30T08:00:01Z" }, now)).toBe(false);
    expect(reviewIsDue({ status: "mastered", due_at: "2026-01-01T00:00:00Z" }, now)).toBe(false);
    expect(reviewIsDue({ status: "active", due_at: "invalid" }, now)).toBe(false);
  });

  it("clears a completed result for a new mistake or the next due cycle, and preserves a just-submitted result", () => {
    const completedCard: ReviewCardDetail = { ...card, review_count: 1, due_at: "2026-12-01T08:00:00Z" };
    const result: ReviewAnswerResult = { card: completedCard, answer: {
      question_id: card.question.id, response: { text: "刚提交的答案" }, score: 5,
      is_correct: true, grading_source: "ai", needs_review: false, feedback: {},
    } };
    const beforeDue = Date.parse("2026-12-01T07:59:59Z");
    const atDue = Date.parse(completedCard.due_at);
    // A response may arrive before its query cache catches up; keep its feedback visible.
    expect(reviewResultExpired(card, result, beforeDue)).toBe(false);
    expect(reviewResultExpired(completedCard, result, beforeDue)).toBe(false);
    expect(reviewResultExpired(completedCard, result, atDue)).toBe(true);
    expect(reviewResultExpired({ ...completedCard, source_attempt_id: "new-mistake" }, result, beforeDue)).toBe(true);
    expect(reviewResultExpired({ ...completedCard, review_count: 2 }, result, beforeDue)).toBe(true);
  });
});

describe("review HTTP contract", () => {
  it("sends scoped filters, search text, and pagination", async () => {
    const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ items: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetcher);
    await api.reviews("space-1", { status: "all", query: "栈 & 队列", page: 2, page_size: 20 });
    const url = new URL(String(fetcher.mock.calls[0][0]), "http://localhost");
    expect(url.pathname).toBe("/api/reviews");
    expect(Object.fromEntries(url.searchParams)).toEqual({ subject_id: "space-1", status: "all", query: "栈 & 队列", page: "2", page_size: "20" });
  });

  it("sends an expected review count with the answer to prevent duplicate progress", async () => {
    const fetcher = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetcher);
    await api.answerReview("review-1", { value: "B" }, 2);
    expect(fetcher).toHaveBeenCalledWith("/api/reviews/review-1/answer", expect.objectContaining({ method: "POST", body: JSON.stringify({ response: { value: "B" }, expected_review_count: 2 }) }));
  });

  it("exposes stale review conflicts so the UI can refresh and preserve the draft", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "复习进度已更新，请刷新" }), { status: 409 })));
    await expect(api.answerReview("review-1", {}, 0)).rejects.toMatchObject({ status: 409, message: "复习进度已更新，请刷新" } satisfies Partial<ApiError>);
  });
});
