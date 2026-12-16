import { test, expect } from "@playwright/test";

const now = "2026-12-07T00:00:00Z";
const partialReport = {
  status: "partial", total_chunks: 20, total_batches: 2, successful_batches: 1, failed_batches: [2],
  ai_processed_chunks: 10, fallback_processed_chunks: 10, linked_chunks: 18,
  knowledge_point_count: 40, omitted_knowledge_point_count: 5,
};

async function showMaterial(page, report, status = "ready") {
  const material = {
    id: "extraction-fixture", subject_id: "extraction-space", title: "知识点抽取回归资料",
    source_type: "txt", filename: "讲义.txt", mime: "text/plain", size_bytes: 2500,
    char_count: 1800, chunk_count: 20, kp_count: 40, status, error: "",
    created_at: now, updated_at: now, extraction_report: report,
  };
  const detail = {
    ...material,
    chunks: [{ id: "source-1", ordinal: 0, heading: "原始讲义", text: "原文内容仍可用于检索与出卷。", char_count: 19, kp_ids: [] }],
    knowledge_points: [], job: null,
  };
  await page.route("**/api/subjects", (route) => route.fulfill({ json: [{ id: "extraction-space", name: "抽取回归空间" }] }));
  await page.route("**/api/settings", (route) => route.fulfill({ json: { offline: true, provider_label: "离线模拟" } }));
  await page.route("**/api/materials?*", (route) => route.fulfill({ json: [material] }));
  await page.route("**/api/materials/extraction-fixture", (route) => route.fulfill({ json: detail }));
  return { material, detail };
}

async function assertNoOverflow(page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("资料部分抽取显示范围与上限，刷新和重试失败均保留提示", async ({ page }) => {
  await showMaterial(page, partialReport);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/materials");
  await expect(page.getByText("知识点待补全", { exact: true })).toBeVisible();
  await expect(page.getByText("已就绪", { exact: true })).toHaveCount(0);
  await page.getByRole("link", { name: "知识点抽取回归资料", exact: true }).click();
  const result = page.getByRole("region", { name: "知识点抽取结果", exact: true });
  await expect(result).toContainText("AI 已处理 10/20 段原文，本地关键词补充已处理 10 段");
  await expect(result).toContainText("关联 18/20 段原文");
  await expect(result).toContainText("另有 5 个知识点因数量上限未保留");
  await expect(page.getByRole("button", { name: "用它出卷", exact: true })).toBeEnabled();
  await assertNoOverflow(page);
  await page.reload();
  await expect(result).toContainText("部分 AI 抽取未完成");

  await page.route("**/api/materials/extraction-fixture/reparse", (route) =>
    route.fulfill({ status: 503, json: { detail: "AI 服务暂不可用，请稍后重试" } }));
  await page.getByRole("button", { name: "重新解析", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("AI 服务暂不可用，请稍后重试");
  await expect(result).toContainText("关联 18/20 段原文");
  await expect(page.getByRole("button", { name: "重新解析", exact: true })).toBeEnabled();
  await assertNoOverflow(page);
});

test("本地关键词结果明确标记 AI 未完成，并展示全部本地处理范围", async ({ page }) => {
  await showMaterial(page, {
    ...partialReport, status: "fallback", successful_batches: 0, failed_batches: [1, 2],
    ai_processed_chunks: 0, fallback_processed_chunks: 20, linked_chunks: 7,
    knowledge_point_count: 8, omitted_knowledge_point_count: 0,
  });
  await page.goto("/materials");
  await expect(page.getByText("本地关键词", { exact: true })).toBeVisible();
  await expect(page.getByText("已就绪", { exact: true })).toHaveCount(0);
  await page.getByRole("link", { name: "知识点抽取回归资料", exact: true }).click();
  const result = page.getByRole("region", { name: "知识点抽取结果", exact: true });
  await expect(result).toContainText("AI 抽取未完成，已尝试本地关键词整理");
  await expect(result).toContainText("AI 已处理 0/20 段原文，本地关键词补充已处理 20 段");
  await expect(result).toContainText("关联 7/20 段原文");
  await expect(result).not.toContainText("因数量上限未保留");
  await expect(result).toContainText("不代表全部知识点均已识别");
});

test("旧资料不推测抽取统计，处理中不展示上一次抽取结果", async ({ page }) => {
  await showMaterial(page, null);
  await page.goto("/materials");
  await expect(page.getByText("已就绪", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "知识点抽取回归资料", exact: true }).click();
  await expect(page.getByRole("heading", { name: "知识点抽取回归资料", exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "知识点抽取结果", exact: true })).toHaveCount(0);

  await showMaterial(page, partialReport, "extracting");
  await page.reload();
  await expect(page.getByText("正在解析文档、切分文本并用 AI 抽取知识点，请稍候…", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "知识点抽取结果", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "用它出卷", exact: true })).toBeDisabled();
});
