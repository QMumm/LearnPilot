import { test, expect } from "@playwright/test";

test("复习计划保存期间的新编辑不会被旧保存响应覆盖", async ({ page }) => {
  let releaseSave;
  const gate = new Promise((resolve) => { releaseSave = resolve; });
  let writes = 0;
  let current = { intervals_days: [1, 3, 7], failure_days: 1 };
  await page.route("**/api/settings/review", async (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: current });
    const submitted = route.request().postDataJSON();
    writes += 1;
    if (writes === 1) await gate;
    current = submitted;
    return route.fulfill({ json: current });
  });
  try {
    await page.goto("/settings");
    const first = page.getByRole("spinbutton", { name: "第 1 次满分后间隔（天）", exact: true });
    const failure = page.getByRole("spinbutton", { name: "失分后再练间隔（天）", exact: true });
    await expect(first).toHaveValue("1");
    await first.fill("2");
    const save = page.getByRole("button", { name: "保存复习计划", exact: true });
    await save.click();
    await expect.poll(() => writes).toBe(1);
    await failure.fill("2");
    releaseSave();
    await expect(save).toBeEnabled();
    await expect(failure).toHaveValue("2", { timeout: 3000 });
    await save.click();
    await expect.poll(() => current.failure_days).toBe(2);
    expect(current.intervals_days).toEqual([2, 3, 7]);
  } finally {
    releaseSave();
  }
});

test("保存复习计划后，延迟返回的旧配置不会覆盖新间隔", async ({ page }) => {
  await page.clock.install();
  let releaseRead;
  let notifyRead;
  const staleRead = new Promise((resolve) => { notifyRead = resolve; });
  const release = new Promise((resolve) => { releaseRead = resolve; });
  let reads = 0;
  let current = { intervals_days: [1, 3, 7], failure_days: 1 };
  await page.route("**/api/settings/review", async (route) => {
    if (route.request().method() === "GET") {
      const snapshot = structuredClone(current);
      reads += 1;
      if (reads === 2) {
        notifyRead();
        await release;
      }
      return route.fulfill({ json: snapshot });
    }
    current = route.request().postDataJSON();
    return route.fulfill({ json: current });
  });
  try {
    await page.goto("/settings");
    const first = page.getByRole("spinbutton", { name: "第 1 次满分后间隔（天）", exact: true });
    await expect(first).toHaveValue("1");
    await page.clock.fastForward(9000);
    await page.getByRole("navigation", { name: "主导航", exact: true }).getByRole("link", { name: "专项训练", exact: true }).click();
    await page.getByRole("navigation", { name: "主导航", exact: true }).getByRole("link", { name: "设置", exact: true }).click();
    await staleRead;
    await first.fill("2");
    await page.getByRole("button", { name: "保存复习计划", exact: true }).click();
    await expect(page.getByRole("status")).toContainText("复习计划已保存");
    expect(current.intervals_days).toEqual([2, 3, 7]);
    const oldResponse = page.waitForResponse((response) => response.request().method() === "GET"
      && new URL(response.url()).pathname === "/api/settings/review");
    releaseRead();
    await oldResponse;
    await expect(first).toHaveValue("2", { timeout: 3000 });
  } finally {
    releaseRead();
  }
});
