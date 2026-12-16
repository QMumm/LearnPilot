import { test, expect } from "@playwright/test";

// These tests intercept Vite's route module, not API data, to exercise Suspense and chunk failures.
test("页面按需加载，下载期间保留导航与可见状态", async ({ page }) => {
  const requests = [];
  page.on("request", (request) => requests.push(request.url()));
  let resume;
  const paused = new Promise((resolve) => { resume = resolve; });
  await page.route("**/src/pages/Materials.tsx*", async (route) => {
    await paused;
    await route.continue();
  });
  try {
    await page.goto("/");
    await expect(page.getByRole("navigation", { name: "主导航", exact: true })).toBeVisible();
    expect(requests.some((url) => url.includes("/src/pages/Materials.tsx"))).toBe(false);
    expect(requests.some((url) => /katex/i.test(url))).toBe(false);

    await page.getByRole("link", { name: "资料库", exact: true }).click();
    await expect(page.getByRole("status")).toHaveText("正在加载页面…");
    await expect(page.getByRole("navigation", { name: "主导航", exact: true })).toBeVisible();
    resume();
    await expect(page.getByRole("heading", { name: "学习资料", level: 1, exact: true })).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "正在加载页面" })).toHaveCount(0);
  } finally {
    resume();
  }
});

test("页面资源失败可返回总览，也可刷新后恢复原地址", async ({ page }) => {
  let fail = true;
  await page.route("**/src/pages/Materials.tsx*", async (route) => {
    if (fail) return route.abort("failed");
    await route.continue();
  });
  await page.goto("/materials");
  await expect(page.getByRole("alert")).toContainText("页面加载失败");
  await expect(page.getByRole("navigation", { name: "主导航", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "返回总览", exact: true }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("link", { name: "资料库", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("页面加载失败");
  fail = false;
  await page.getByRole("button", { name: "刷新页面", exact: true }).click();
  await expect(page).toHaveURL(/\/materials$/);
  await expect(page.getByRole("heading", { name: "学习资料", level: 1, exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("button", { name: "导入资料", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "导入学习资料", exact: true })).toBeVisible();
});
