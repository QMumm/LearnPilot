import { expect, test } from "@playwright/test";

test("375px 首页只请求概览并能直接进入指定薄弱项", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const calls = [];
  const point = { kp_id: "k1", kp_name: "连续性" + "X".repeat(90), score: 55, attempts: 2,
    level: "待巩固", importance: 1, correct: 1, trend: [], last_practiced_at: null };
  const subject = { id: "course", name: "高等数学", color: "#2B6A58", material_count: 1, kp_count: 1, exam_count: 1 };
  const overview = { ...subject, weakest: [point], overall_mastery: 55, weak_kp_count: 1,
    measured_kp_count: 1, ready_material_count: 1, recent_exams: [], attempt_count: 1,
    due_review_count: 0, average_accuracy: 0.55, tag_distribution: {}, offline: true };
  await page.route((url) => url.pathname.startsWith("/api/"), (route) => {
    const path = new URL(route.request().url()).pathname;
    calls.push(path);
    const mocks = {
      "/api/auth/status": { enabled: false }, "/api/subjects": [subject],
      "/api/settings": { offline: true, provider_label: "离线模拟" },
      "/api/stats/overview": overview,
      "/api/diagnostics": { ...overview, subject_id: subject.id, subject_name: subject.name,
        total_kp_count: 1, mastery: [point], recent_attempts: [], headline: "优先复习连续性" },
    };
    return route.fulfill({ status: mocks[path] ? 200 : 404, json: mocks[path] ?? {} });
  });
  await page.goto("/");
  const plan = page.getByRole("region", { name: "今日学习建议" });
  await expect(plan.getByRole("heading")).toContainText("连续性");
  expect(calls.filter((path) => ["/api/diagnostics", "/api/reviews", "/api/exams", "/api/stats/overview"].includes(path))).toEqual(["/api/stats/overview"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await plan.getByRole("link", { name: "选择训练强度" }).click();
  await expect(page.getByRole("button", { name: "已选", exact: true })).toHaveAttribute("aria-pressed", "true");
});
