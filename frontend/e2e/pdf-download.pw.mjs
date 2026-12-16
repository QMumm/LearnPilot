import { readFile } from "node:fs/promises";
import { test, expect } from "@playwright/test";

test("PDF 导出保留服务端错误与原页面，重试后下载中文命名文件", async ({ page }) => {
  const now = "2026-12-03T00:00:00Z";
  const exam = {
    id: "pdf-fixture", subject_id: "pdf-space", title: "数学试卷", status: "ready", question_count: 1,
    total_points: 10, time_limit_sec: 0, created_at: now, updated_at: now, kp_names: [], latest_attempt: null,
    questions: [{ id: "pdf-question", ordinal: 1, type: "calc", stem: "计算公式并写出过程", points: 10, difficulty: 2 }],
  };
  await page.route("**/api/subjects", (route) => route.fulfill({ json: [{ id: "pdf-space", name: "导出回归" }] }));
  await page.route("**/api/settings", (route) => route.fulfill({ json: { offline: true, provider_label: "离线模拟" } }));
  await page.route("**/api/exams/pdf-fixture", (route) => route.fulfill({ json: exam }));

  const downloads = [];
  page.on("download", (download) => downloads.push(download));
  let release;
  const waiting = new Promise((resolve) => { release = resolve; });
  let requests = 0;
  const pdf = Buffer.from("%PDF-1.7\nknown-download-fixture\n", "utf8");
  await page.route("**/api/exams/pdf-fixture/pdf", async (route) => {
    requests += 1;
    if (requests === 1) {
      await waiting;
      return route.fulfill({ status: 409, json: { detail: "第 2 题的公式无法排版，请检查公式写法" } });
    }
    return route.fulfill({
      body: pdf,
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": "attachment; filename*=UTF-8''%E6%95%B0%E5%AD%A6%E8%AF%95%E5%8D%B7.pdf",
      },
    });
  });

  try {
    await page.goto(`/exams/${exam.id}`);
    await expect(page.getByRole("heading", { name: "数学试卷", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "下载 PDF", exact: true }).click();
    await expect(page.getByRole("button", { name: "正在生成 PDF…", exact: true })).toBeDisabled();
    release();
    await expect(page.getByRole("alert")).toContainText("PDF 导出失败：第 2 题的公式无法排版，请检查公式写法");
    await expect(page).toHaveURL(/\/exams\/pdf-fixture$/);
    expect(downloads).toHaveLength(0);
    await expect(page.getByRole("button", { name: "下载 PDF", exact: true })).toBeEnabled();

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "重试", exact: true }).click(),
    ]);
    expect(download.suggestedFilename()).toBe("数学试卷.pdf");
    expect(await readFile(await download.path())).toEqual(pdf);
    await expect(page.getByRole("alert")).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "数学试卷", exact: true })).toBeVisible();
    expect(requests).toBe(2);
  } finally {
    release();
  }
});
