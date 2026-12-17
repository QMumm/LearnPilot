import { randomUUID } from "node:crypto";
import { test, expect } from "@playwright/test";

async function answerFixture(page, onSave, { onRead, timeLimitSec = 0 } = {}) {
  const suffix = randomUUID();
  const now = new Date().toISOString();
  const attempt = {
    id: `save-attempt-${suffix}`, exam_id: `save-exam-${suffix}`, status: "in_progress",
    grading_status: "pending", score: 0, max_score: 5, accuracy: 0, duration_sec: 0,
    started_at: now, submitted_at: null,
  };
  const question = {
    id: `save-question-${suffix}`, exam_id: attempt.exam_id, ordinal: 1, type: "short",
    stem: "说明函数单调性的判断方法。", options: [], difficulty: 2, points: 5, kp_ids: [],
  };
  const exam = {
    id: attempt.exam_id, subject_id: `save-space-${suffix}`, title: "答案保存回归",
    status: "ready", question_count: 1, total_points: 5, time_limit_sec: timeLimitSec,
    created_at: now, updated_at: now, kp_names: [], latest_attempt: attempt,
    questions: [question],
  };
  let saved = {};
  let saves = 0;
  let submissions = 0;
  let reads = 0;
  const snapshot = () => ({
    attempt, exam, questions: [question],
    answers: Object.keys(saved).length ? [{ id: `answer-${suffix}`, question_id: question.id, response: saved }] : [],
  });

  await page.route("**/api/subjects", (route) => route.fulfill({ json: [{ id: exam.subject_id, name: "保存回归" }] }));
  await page.route("**/api/settings", (route) => route.fulfill({ json: { offline: true, provider_label: "离线模拟" } }));
  await page.route(`**/api/exams/${exam.id}`, (route) => route.fulfill({ json: exam }));
  await page.route(`**/api/attempts/${attempt.id}`, async (route) => {
    // A slow GET keeps the server snapshot from when the request began.
    const body = structuredClone(snapshot());
    reads += 1;
    await onRead?.({ route, count: reads, snapshot: body });
    await route.fulfill({ json: body });
  });
  await page.route(`**/api/attempts/${attempt.id}/submit`, (route) => {
    submissions += 1;
    attempt.status = "graded";
    attempt.submitted_at = new Date().toISOString();
    return route.fulfill({ json: attempt });
  });
  await page.route(`**/api/attempts/${attempt.id}/report`, (route) => route.fulfill({ json: {
    attempt, exam, questions: [], answers: [], advice: [], headline: "保存回归报告",
    tag_distribution: {}, kp_breakdown: [], weakest_kp_ids: [],
  } }));
  await page.route(`**/api/attempts/${attempt.id}/answers/${question.id}`, async (route) => {
    const response = route.request().postDataJSON().response;
    saves += 1;
    const failure = await onSave?.({ route, response, count: saves });
    if (failure) return;
    saved = response;
    await route.fulfill({ json: attempt });
  });

  return {
    attempt, exam, question,
    play: `/attempts/${attempt.id}/play`,
    saved: () => saved,
    saveCount: () => saves,
    submitCount: () => submissions,
    readCount: () => reads,
  };
}

test("输入后立即退出，重新进入仍保留最后一次作答", async ({ page }) => {
  const fixture = await answerFixture(page);
  await page.goto(fixture.play);
  await expect(page.getByRole("textbox")).toBeVisible();
  // Freeze the debounce timer so exiting definitely occurs before its 450 ms delay.
  await page.clock.install({ time: new Date("2026-12-03T03:00:00Z") });
  await page.clock.pauseAt(new Date("2026-12-03T03:00:01Z"));
  await page.getByRole("textbox").fill("在定义域内比较函数值，或分析导数符号。");
  await page.getByRole("button", { name: "退出", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/exams/${fixture.exam.id}$`));
  await page.clock.resume();
  await page.getByRole("button", { name: "继续作答", exact: true }).last().click();
  await expect(page.getByRole("textbox")).toHaveValue("在定义域内比较函数值，或分析导数符号。");
  expect(fixture.saved()).toEqual({ text: "在定义域内比较函数值，或分析导数符号。" });
});

test("自动保存失败明确显示未保存，可重试并恢复成功", async ({ page }) => {
  const fixture = await answerFixture(page, async ({ route, count }) => {
    if (count !== 1) return false;
    await route.fulfill({ status: 503, json: { detail: "测试保存服务暂时不可用" } });
    return true;
  });
  await page.goto(fixture.play);
  await page.getByRole("textbox").fill("通过导数的正负判断增减区间。");
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();
  await expect(page.getByText("已保存", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("textbox")).toHaveValue("通过导数的正负判断增减区间。");
  await page.getByRole("button", { name: "重试保存", exact: true }).click();
  await expect(page.getByText("已保存", { exact: true })).toBeVisible();
  await expect(page.getByText("保存失败", { exact: true })).toHaveCount(0);
  expect(fixture.saved()).toEqual({ text: "通过导数的正负判断增减区间。" });
  expect(fixture.saveCount()).toBe(2);
});

test("慢请求期间修改同题按顺序保存，交卷等待最新答案落库", async ({ page }) => {
  let releaseFirst;
  let releaseLatest;
  let firstReleased = false;
  let overlapped = false;
  const first = new Promise((resolve) => { releaseFirst = resolve; });
  const latest = new Promise((resolve) => { releaseLatest = resolve; });
  const payloads = [];
  const fixture = await answerFixture(page, async ({ response, count }) => {
    payloads.push(response);
    if (count === 1) await first;
    else {
      if (!firstReleased) overlapped = true;
      await latest;
    }
    return false;
  });
  try {
    await page.goto(fixture.play);
    await page.getByRole("textbox").fill("第一版：比较函数值。");
    await expect.poll(fixture.saveCount).toBe(1);
    await page.clock.install();
    await page.getByRole("textbox").fill("最终版：先确定定义域，再根据导数符号判断。");
    await page.clock.runFor(500);
    expect(fixture.saveCount()).toBe(1);
    await page.clock.resume();
    await page.getByRole("button", { name: "交卷", exact: true }).click();
    await page.getByRole("button", { name: "确认交卷", exact: true }).click();
    expect(fixture.submitCount()).toBe(0);
    firstReleased = true;
    releaseFirst();
    await expect.poll(fixture.saveCount).toBe(2);
    expect(fixture.submitCount()).toBe(0);
    await expect(page).toHaveURL(new RegExp(`${fixture.play}$`));
    await expect(page.getByRole("textbox")).toBeDisabled();
    releaseLatest();
    await expect(page).toHaveURL(new RegExp(`/attempts/${fixture.attempt.id}/report$`));
    expect(fixture.submitCount()).toBe(1);
    expect(overlapped).toBe(false);
    expect(payloads).toEqual([
      { text: "第一版：比较函数值。" },
      { text: "最终版：先确定定义域，再根据导数符号判断。" },
    ]);
    expect(fixture.saved()).toEqual({ text: "最终版：先确定定义域，再根据导数符号判断。" });
  } finally {
    firstReleased = true;
    releaseFirst();
    releaseLatest();
  }
});

test("失败草稿离开与刷新后可恢复，其他作答不混入草稿，恢复服务后可重试", async ({ page }) => {
  let failing = true;
  const fixture = await answerFixture(page, async ({ route }) => {
    if (!failing) return false;
    await route.fulfill({ status: 503, json: { detail: "测试保存服务暂时不可用" } });
    return true;
  });
  const other = await answerFixture(page);
  const draft = "尚未上传的草稿：确定定义域，再通过导数分析单调性。";
  // Explicitly allow the navigation warning while exercising full page reloads.
  page.on("dialog", (dialog) => dialog.accept());
  await page.route(/\/api\/exams(?:\?.*)?$/, (route) => route.fulfill({ json: [] }));

  await page.goto(fixture.play);
  await page.getByRole("textbox").fill(draft);
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();
  expect(fixture.saved()).toEqual({});

  await page.getByRole("navigation", { name: "主导航", exact: true })
    .getByRole("link", { name: "试卷", exact: true }).click();
  await expect(page).toHaveURL(/\/exams$/);
  await page.goBack();
  await expect(page.getByRole("textbox")).toHaveValue(draft);
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("textbox")).toHaveValue(draft);
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();
  expect(fixture.saved()).toEqual({});

  await page.goto(other.play);
  await expect(page.getByRole("textbox")).toHaveValue("");
  expect(other.saved()).toEqual({});
  await page.goto(fixture.play);
  await expect(page.getByRole("textbox")).toHaveValue(draft);
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();

  failing = false;
  await page.getByRole("button", { name: "重试保存", exact: true }).click();
  await expect(page.getByText("已保存", { exact: true })).toBeVisible();
  await expect(page.getByText("保存失败", { exact: true })).toHaveCount(0);
  expect(fixture.saved()).toEqual({ text: draft });
});

test("延迟的旧作答读取不会覆盖已保存的新答案缓存", async ({ page }) => {
  let releaseOldRead;
  const oldRead = new Promise((resolve) => { releaseOldRead = resolve; });
  const fixture = await answerFixture(page, undefined, {
    onRead: async ({ count }) => {
      if (count === 2) await oldRead;
    },
  });
  await page.route(/\/api\/exams(?:\?.*)?$/, (route) => route.fulfill({ json: [] }));
  const sidebarExams = () => page.getByRole("navigation", { name: "主导航", exact: true })
    .getByRole("link", { name: "试卷", exact: true });
  try {
    // Install before navigation so React Query's initial timestamps use the controlled clock.
    await page.clock.install();
    await page.goto(fixture.play);
    await expect(page.getByRole("textbox")).toBeVisible();
    await sidebarExams().click();
    await expect(page).toHaveURL(/\/exams$/);
    // Make the cached attempt stale, then hold its background refetch at the old value.
    await page.clock.runFor(9000);
    await page.clock.resume();
    await page.goBack();
    await expect.poll(fixture.readCount).toBe(2);
    await page.getByRole("textbox").fill("新答案：从导数符号确定单调区间。");
    await expect(page.getByText("已保存", { exact: true })).toBeVisible();
    expect(fixture.saved()).toEqual({ text: "新答案：从导数符号确定单调区间。" });

    const staleResponse = page.waitForResponse((response) =>
      new URL(response.url()).pathname === `/api/attempts/${fixture.attempt.id}`
      && response.request().method() === "GET");
    releaseOldRead();
    await (await staleResponse).finished();
    await page.clock.runFor(100);
    await page.clock.resume();
    await sidebarExams().click();
    await expect(page).toHaveURL(/\/exams$/);
    await page.goBack();
    await expect(page.getByRole("textbox")).toHaveValue("新答案：从导数符号确定单调区间。", { timeout: 3000 });
    expect(fixture.readCount()).toBe(2);
  } finally {
    releaseOldRead();
  }
});

test("限时到零保存失败仍锁定答案，重试成功后自动交卷一次", async ({ page }) => {
  let failing = true;
  const fixture = await answerFixture(page, async ({ route }) => {
    if (!failing) return false;
    await route.fulfill({ status: 503, json: { detail: "测试保存服务暂时不可用" } });
    return true;
  }, { timeLimitSec: 60 });
  await page.goto(fixture.play);
  await expect(page.getByRole("textbox")).toBeVisible();
  await page.clock.install({ time: new Date(fixture.attempt.started_at) });
  await page.getByRole("textbox").fill("截止前作答：比较自变量与函数值变化。");
  await page.clock.runFor(1000);
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();
  await page.clock.runFor(60_000);
  await page.clock.resume();
  await expect.poll(fixture.saveCount).toBeGreaterThanOrEqual(2);
  await expect(page.getByText("保存失败", { exact: true })).toBeVisible();
  await expect.soft(page.getByRole("textbox")).toBeDisabled({ timeout: 3000 });
  expect(fixture.submitCount()).toBe(0);

  failing = false;
  await page.getByRole("button", { name: "重试保存", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/attempts/${fixture.attempt.id}/report$`), { timeout: 5000 });
  expect(fixture.submitCount()).toBe(1);
  expect(fixture.saved()).toEqual({ text: "截止前作答：比较自变量与函数值变化。" });
});
