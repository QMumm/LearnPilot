import { test, expect } from "@playwright/test";

function trainingSession(id, { explained = true } = {}) {
  const now = "2026-12-03T00:00:00Z";
  const quiz = (ordinal) => ({
    id: `${id}-quiz-${ordinal}`, ordinal, stage: "variant", type: "single", kp_id: "resume-kp",
    payload: {
      stem: `${id} 恢复练习 ${ordinal}`,
      options: [{ key: "A", text: "第一选项" }, { key: "B", text: "第二选项" }],
      answer: { value: "A" }, points: 5, difficulty: 2,
    },
    answered: false, correct: null, score: null, response: {}, feedback: {},
  });
  const items = explained ? [{
    id: `${id}-explain`, ordinal: 1, stage: "explain", type: "short", kp_id: "resume-kp",
    payload: { content: { kp_name: "恢复训练", concept: "已经阅读过的讲解。", pitfalls: [] } },
    answered: true, correct: null, score: null, response: { read: true }, feedback: {},
  }, quiz(2), quiz(3)] : [quiz(1), quiz(2), quiz(3)];
  return {
    id, subject_id: "resume-space", source_attempt_id: "", mode: "balanced", status: "active", error: "",
    target_kp_ids: ["resume-kp"], target_kp_names: ["恢复训练"], reason: {}, summary: {},
    progress: { total: items.length, answered: explained ? 1 : 0, quiz_total: explained ? 2 : 3, correct: 0 },
    created_at: now, updated_at: now, items,
  };
}

async function mockTraining(page, sessions, beforeAnswer = async () => {}) {
  await page.route("**/api/subjects", (route) => route.fulfill({ json: [{ id: "resume-space", name: "训练恢复回归" }] }));
  await page.route("**/api/settings", (route) => route.fulfill({ json: { offline: true, provider_label: "离线模拟" } }));
  await page.route("**/api/training/sessions/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const [, id, itemId] = path.match(/^\/api\/training\/sessions\/([^/]+)(?:\/items\/([^/]+)\/answer)?$/) ?? [];
    const session = sessions[id];
    if (!session) return route.fulfill({ status: 404, json: { detail: "训练不存在" } });
    if (itemId) {
      await beforeAnswer();
      const item = session.items.find((entry) => entry.id === itemId);
      item.response = route.request().postDataJSON().response;
      item.answered = true;
      item.correct = item.response.value === "A";
      item.score = item.correct ? 5 : 0;
      item.feedback = { comment: `第 ${item.ordinal} 题的独立反馈` };
      session.progress.answered = session.items.filter((entry) => entry.answered).length;
      session.progress.correct = session.items.filter((entry) => entry.correct).length;
      if (session.items.every((entry) => entry.answered)) session.status = "completed";
    }
    return route.fulfill({ json: session });
  });
}

test("恢复训练提交后保留当前题反馈，下一题无旧答案，最后一题反馈后才进入小结", async ({ page }) => {
  await mockTraining(page, { resumed: trainingSession("resumed") });
  await page.goto("/training/resumed");
  await expect(page.getByText("resumed 恢复练习 2", { exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole("radio").first().click();
  await page.getByRole("button", { name: "提交答案", exact: true }).click();
  await expect(page.getByText("第 2 题的独立反馈", { exact: true })).toBeVisible({ timeout: 3000 });
  await expect(page.getByText("resumed 恢复练习 2", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "下一项", exact: true }).click();
  await expect(page.getByText("resumed 恢复练习 3", { exact: true })).toBeVisible();
  await expect(page.getByRole("radio").first()).not.toBeChecked();
  await expect(page.getByRole("radio").last()).not.toBeChecked();
  await page.getByRole("radio").last().click();
  await page.getByRole("button", { name: "提交答案", exact: true }).click();
  await expect(page.getByText("第 3 题的独立反馈", { exact: true })).toBeVisible();
  await expect(page.getByText("训练小结", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "下一项", exact: true }).click();
  await expect(page.getByText("训练小结", { exact: true })).toBeVisible();
});

test("训练提交期间固定作答与路径，切换会话后不沿用游标或答案", async ({ page }) => {
  let release;
  const waiting = new Promise((resolve) => { release = resolve; });
  await mockTraining(page, {
    "resume-first": trainingSession("resume-first"),
    "resume-second": trainingSession("resume-second", { explained: false }),
  }, () => waiting);
  try {
    await page.goto("/training/resume-first");
    await page.getByRole("radio").first().click();
    await page.getByRole("button", { name: "提交答案", exact: true }).click();
    await expect(page.getByRole("radio").first()).toBeDisabled({ timeout: 3000 });
    const pathButtons = page.locator("ol button");
    for (const button of await pathButtons.all()) await expect(button).toBeDisabled();
    release();
    await expect(page.getByText("第 2 题的独立反馈", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "下一项", exact: true }).click();
    await page.getByRole("radio").last().click();
    // A browser history navigation changes only the route parameter, retaining the route element.
    await page.evaluate(() => {
      history.pushState({}, "", "/training/resume-second");
      dispatchEvent(new PopStateEvent("popstate"));
    });
    await expect(page.getByText("resume-second 恢复练习 1", { exact: true })).toBeVisible();
    await expect(page.getByRole("radio").first()).not.toBeChecked();
    await expect(page.getByRole("radio").last()).not.toBeChecked();
  } finally {
    release();
  }
});
