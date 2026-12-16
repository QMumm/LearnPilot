import { test, expect } from "@playwright/test";

const syntheticKey = "sk-e2e-placeholder-only";
const initialSettings = {
  provider: "auto", provider_label: "测试模型", model: "deepseek-chat",
  base_url: "https://settings-fixture.invalid", api_key_set: true,
  api_key_masked: "sk-e2...only", temperature: 0.3, offline: false, notice: "",
  options: {
    providers: [{ value: "auto", label: "自动" }, { value: "deepseek", label: "DeepSeek" }, { value: "mock", label: "离线模拟" }],
    models: ["deepseek-chat", "deepseek-reasoner"],
  },
};

async function settingsFixture(page, { onRead, onSave, onTest } = {}) {
  let current = structuredClone(initialSettings);
  const saves = [];
  const tests = [];
  await page.route("**/api/subjects", (route) => route.fulfill({ json: [{
    id: "settings-space", name: "设置回归", color: "#3A6B5C",
    material_count: 0, kp_count: 0, exam_count: 0,
  }] }));
  await page.route("**/api/settings/review", (route) => route.fulfill({ json: {
    intervals_days: [1, 3, 7], failure_days: 1,
  } }));
  await page.route("**/api/settings", async (route) => {
    if (route.request().method() === "GET") {
      if (await onRead?.({ route })) return;
      return route.fulfill({ json: current });
    }
    const payload = route.request().postDataJSON();
    saves.push(payload);
    if (await onSave?.({ route, payload, count: saves.length })) return;
    const { api_key, ...publicFields } = payload;
    current = { ...current, ...publicFields };
    if (api_key !== undefined) {
      current.api_key_set = api_key !== "";
      current.api_key_masked = api_key ? "sk-e2...only" : "";
    }
    if (current.model === "") current.model = "discovered-e2e-model";
    return route.fulfill({ json: current });
  });
  await page.route("**/api/settings/test", async (route) => {
    const payload = route.request().postData() ? route.request().postDataJSON() : null;
    tests.push(payload);
    if (await onTest?.({ route, payload, count: tests.length })) return;
    return route.fulfill({ json: {
      ok: true, provider: "mock", model: payload?.model || "discovered-e2e-model", message: "草稿连接验证成功",
    } });
  });
  return { saves, tests, current: () => current };
}

test("测试连接发送当前表单且不保存，编辑参数后旧测试结果作废", async ({ page }) => {
  const fixture = await settingsFixture(page);
  await page.goto("/settings");
  await page.getByLabel(/^API Key/).fill(syntheticKey);
  await page.getByRole("textbox", { name: "Base URL", exact: true }).fill("https://draft-model.invalid/v1");
  await page.getByText("高级设置", { exact: true }).click();
  await page.getByLabel(/^模型/).fill("e2e-draft-model");
  await page.getByRole("slider").press("Home");
  await page.getByRole("button", { name: "测试连接", exact: true }).click();
  await expect(page.getByText("草稿连接验证成功", { exact: false })).toBeVisible();
  expect.soft(fixture.tests).toEqual([{
    provider: "auto", api_key: syntheticKey, model: "e2e-draft-model",
    base_url: "https://draft-model.invalid/v1", temperature: 0,
  }]);
  expect(fixture.saves).toEqual([]);
  expect(fixture.current().model).toBe("deepseek-chat");

  await page.getByLabel(/^模型/).fill("e2e-another-model");
  await expect(page.getByText("草稿连接验证成功", { exact: true })).toHaveCount(0, { timeout: 3000 });
});

test("只填接口地址和API Key即可自动识别模型并保存", async ({ page }) => {
  const fixture = await settingsFixture(page);
  await page.goto("/settings");
  await page.getByRole("textbox", { name: "Base URL", exact: true }).fill("https://channel-fixture.invalid/v1");
  await page.getByLabel(/^API Key/).fill(syntheticKey);
  await page.getByRole("button", { name: "测试连接", exact: true }).click();
  await expect(page.getByText("草稿连接验证成功", { exact: false })).toBeVisible();
  expect(fixture.tests[0]).toMatchObject({
    provider: "auto", api_key: syntheticKey, model: "", base_url: "https://channel-fixture.invalid/v1",
  });
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect.poll(() => fixture.saves.length).toBe(1);
  expect(fixture.current().model).toBe("discovered-e2e-model");
  await expect(page.getByLabel(/^API Key/)).toHaveValue("");
});

test("留空密钥保持原值，清除密钥需保存生效，零温度刷新后保留", async ({ page }) => {
  const fixture = await settingsFixture(page);
  await page.goto("/settings");
  await page.getByText("高级设置", { exact: true }).click();
  await page.getByRole("slider").press("Home");
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect.poll(() => fixture.saves.length).toBe(1);
  expect(fixture.saves[0]).not.toHaveProperty("api_key");
  expect(fixture.saves[0].temperature).toBe(0);
  expect(fixture.current().api_key_set).toBe(true);
  await expect(page.getByRole("button", { name: "清除密钥", exact: true })).toBeVisible({ timeout: 3000 });
  await page.getByRole("button", { name: "清除密钥", exact: true }).click();
  expect(fixture.saves).toHaveLength(1);
  expect(fixture.current().api_key_set).toBe(true);
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect.poll(() => fixture.saves.length).toBe(2);
  expect(fixture.saves[1]).toMatchObject({ api_key: "", temperature: 0 });
  expect(fixture.current().api_key_set).toBe(false);
  await page.reload();
  await page.getByText("高级设置", { exact: true }).click();
  await expect(page.getByRole("slider")).toHaveValue("0");
  await expect(page.getByLabel(/^API Key/)).toHaveValue("");
  await expect(page.getByRole("button", { name: "清除密钥", exact: true })).toHaveCount(0);
});

test("设置加载失败展示重试，禁止保存未读取的默认表单", async ({ page }) => {
  let failing = true;
  await settingsFixture(page, { onRead: async ({ route }) => {
    if (!failing) return false;
    await route.fulfill({ status: 503, json: { detail: "测试模型设置暂时无法读取" } });
    return true;
  } });
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "模型与学习空间", exact: true })
    .or(page.getByText("测试模型设置暂时无法读取", { exact: false })).first()).toBeVisible();
  await expect.soft(page.getByRole("button", { name: "保存设置", exact: true })).toHaveCount(0, { timeout: 3000 });
  await expect(page.getByText("测试模型设置暂时无法读取", { exact: false })).toBeVisible({ timeout: 3000 });
  failing = false;
  await page.getByRole("button", { name: "重试", exact: true }).click();
  await page.getByText("高级设置", { exact: true }).click();
  await expect(page.getByLabel(/^模型/)).toHaveValue("deepseek-chat");
  await expect(page.getByRole("button", { name: "保存设置", exact: true })).toBeEnabled();
});

test("设置保存失败保留编辑内容，重试保存提交相同草稿", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const fixture = await settingsFixture(page, { onSave: async ({ route, count }) => {
    if (count !== 1) return false;
    await route.fulfill({ status: 503, json: { detail: "测试设置保存暂不可用" } });
    return true;
  } });
  await page.goto("/settings");
  await page.getByLabel(/^API Key/).fill(syntheticKey);
  await page.getByRole("textbox", { name: "Base URL", exact: true }).fill("https://preserved-model.invalid/v1");
  await page.getByText("高级设置", { exact: true }).click();
  await page.getByLabel(/^模型/).fill("e2e-preserved-model");
  await page.getByRole("slider").press("Home");
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("测试设置保存暂不可用");
  const toast = page.getByRole("status").filter({ hasText: "测试设置保存暂不可用" });
  const toastBounds = await toast.boundingBox();
  expect(toastBounds).not.toBeNull();
  expect(toastBounds.x).toBeGreaterThanOrEqual(0);
  expect(toastBounds.x + toastBounds.width).toBeLessThanOrEqual(390);
  await expect(page.getByLabel(/^API Key/)).toHaveValue(syntheticKey);
  await expect(page.getByLabel(/^模型/)).toHaveValue("e2e-preserved-model");
  await expect(page.getByRole("textbox", { name: "Base URL", exact: true })).toHaveValue("https://preserved-model.invalid/v1");
  await expect(page.getByRole("slider")).toHaveValue("0");
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect.poll(() => fixture.saves.length).toBe(2);
  expect(fixture.saves[1]).toEqual(fixture.saves[0]);
  expect(fixture.current().model).toBe("e2e-preserved-model");
  await expect(page.getByLabel(/^API Key/)).toHaveValue("");
  const viewport = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
  expect(viewport.scroll).toBeLessThanOrEqual(viewport.width + 1);
});

test("连接测试等待期间编辑模型，旧成功响应返回后不显示过期结果", async ({ page }) => {
  let release;
  const waiting = new Promise((resolve) => { release = resolve; });
  const fixture = await settingsFixture(page, { onTest: async () => { await waiting; } });
  try {
    await page.goto("/settings");
    await page.getByText("高级设置", { exact: true }).click();
    await page.getByLabel(/^模型/).fill("e2e-test-before-edit");
    await page.getByRole("button", { name: "测试连接", exact: true }).click();
    await expect.poll(() => fixture.tests.length).toBe(1);
    await expect(page.getByRole("button", { name: "测试连接", exact: true })).toBeDisabled();
    await page.getByLabel(/^模型/).fill("e2e-test-after-edit");
    expect(fixture.tests[0].model).toBe("e2e-test-before-edit");
    release();
    await expect(page.getByRole("button", { name: "测试连接", exact: true })).toBeEnabled();
    await expect(page.getByText("草稿连接验证成功", { exact: true })).toHaveCount(0);
    await expect(page.getByLabel(/^模型/)).toHaveValue("e2e-test-after-edit");
    expect(fixture.saves).toEqual([]);
  } finally {
    release();
  }
});

test("无效Base URL在本地阻止保存与连接测试请求", async ({ page }) => {
  const fixture = await settingsFixture(page);
  await page.goto("/settings");
  for (const endpoint of ["ftp://settings-fixture.invalid", "https://bad endpoint.invalid", "not-a-url"]) {
    await page.getByRole("textbox", { name: "Base URL", exact: true }).fill(endpoint);
    for (const action of ["保存设置", "测试连接"]) {
      await page.getByRole("button", { name: action, exact: true }).click();
      await expect(page.getByRole("alert")).toContainText("Base URL");
      expect(fixture.saves).toEqual([]);
      expect(fixture.tests).toEqual([]);
    }
  }
});
