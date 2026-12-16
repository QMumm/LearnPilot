import { test, expect } from "@playwright/test";

test("专项训练保留全部四项选择，第五项提示上限且不替换已有选择", async ({ page }) => {
  const subject = { id: "selection-space", name: "训练选择回归", description: "", color: "#2F6C5B",
    created_at: "2026-12-07T00:00:00Z", material_count: 1, kp_count: 5, exam_count: 0 };
  const points = Array.from({ length: 5 }, (_, index) => ({
    kp_id: `target-${index}`, kp_name: `训练目标${index + 1}`, importance: 0.5,
    attempts: 1, correct: 0, score: 20, trend: [], last_practiced_at: null, level: "薄弱",
  }));
  await page.route("**/api/subjects", (route) => route.fulfill({ json: [subject] }));
  await page.route("**/api/settings", (route) => route.fulfill({ json: { offline: true, provider_label: "离线模拟" } }));
  await page.route("**/api/diagnostics?*", (route) => route.fulfill({ json: {
    subject_id: subject.id, subject_name: subject.name, overall_mastery: 20,
    measured_kp_count: 5, total_kp_count: 5, mastery: points, weakest: [],
    tag_distribution: {}, recent_attempts: [], headline: "选择需要巩固的知识点。",
  } }));
  await page.route("**/api/training/sessions", (route) => route.fulfill({ json: {
    id: "selection-training", subject_id: subject.id, target_kp_ids: points.slice(0, 4).map((item) => item.kp_id),
  } }));
  await page.route("**/api/training/sessions/selection-training", (route) => route.fulfill({ json: {
    id: "selection-training", subject_id: subject.id, status: "generating", mode: "balanced", error: "",
    source_attempt_id: "", target_kp_ids: [], target_kp_names: [], reason: {},
    progress: { index: 0, total: 0, answered: 0, correct: 0 }, summary: {}, items: [],
    created_at: subject.created_at, updated_at: subject.created_at,
  } }));
  await page.goto("/weakness");
  for (const point of points.slice(0, 4)) {
    await page.getByRole("button", { name: `选择 ${point.kp_name}`, exact: true }).click();
  }
  await expect(page.getByText("已选 4 个知识点。不选则自动取掌握度最低的 3 个。", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: `选择 ${points[4].kp_name}`, exact: true }).click();
  await expect(page.getByRole("status")).toContainText("最多选择 4 个知识点");
  for (const point of points.slice(0, 4)) {
    await expect(page.getByRole("button", { name: `选择 ${point.kp_name}`, exact: true })).toHaveAttribute("aria-pressed", "true");
  }
  await expect(page.getByRole("button", { name: `选择 ${points[4].kp_name}`, exact: true })).toHaveAttribute("aria-pressed", "false");
  await page.setViewportSize({ width: 390, height: 844 });
  // Sidebar padding must disappear immediately when entering the mobile layout.
  expect(await page.locator("main").evaluate((element) => getComputedStyle(element).paddingLeft)).toBe("0px");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  const created = page.waitForResponse((response) => response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/training/sessions");
  await page.getByRole("button", { name: "开始训练", exact: true }).click();
  expect((await created).request().postDataJSON()).toMatchObject({
    subject_id: subject.id, kp_ids: points.slice(0, 4).map((item) => item.kp_id),
  });
});
