import { test, expect } from "@playwright/test";

const admin = { id: "fixture-admin", username: "admin", is_admin: true, is_active: true };
const password = "synthetic-password-only";

async function authFixture(page, { authenticated = false, session = { current: authenticated ? admin : null } } = {}) {
  const users = [admin];
  const created = [];
  const protectedCalls = [];
  const changedPasswords = [];
  const identityHeaders = [];
  let meRequests = 0;
  let statusError = false;
  let expires = false;
  let disableError = false;
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const method = route.request().method();
    if (!path.startsWith("/api/")) return route.fallback();
    const expectedIdentity = route.request().headers()["x-learnpilot-user"];
    identityHeaders.push({ path, id: expectedIdentity });
    if (path !== "/api/auth/status" && path !== "/api/auth/login" && expectedIdentity && session.current && expectedIdentity !== session.current.id) {
      return route.fulfill({ status: 401, json: { detail: "登录账号已变化，请重新加载" } });
    }
    if (path === "/api/auth/status") return route.fulfill(statusError
      ? { status: 503, json: { detail: "测试登录服务不可用" } }
      : { json: { enabled: true } });
    if (path === "/api/auth/me") {
      meRequests += 1;
      return route.fulfill(session.current
        ? { json: session.current } : { status: 401, json: { detail: "请先登录" } });
    }
    if (path === "/api/auth/login") {
      const body = route.request().postDataJSON();
      if (body.username !== admin.username || body.password !== password) return route.fulfill({ status: 401, json: { detail: "用户名或密码错误" } });
      session.current = admin;
      return route.fulfill({ json: session.current });
    }
    if (path === "/api/auth/logout") { session.current = null; return route.fulfill({ status: 204 }); }
    if (path === "/api/auth/password") {
      changedPasswords.push(route.request().postDataJSON());
      session.current = null;
      return route.fulfill({ status: 204 });
    }
    if (path === "/api/auth/users" && method === "GET") return route.fulfill({ json: users });
    if (path === "/api/auth/users" && method === "POST") {
      const body = route.request().postDataJSON();
      created.push(body);
      const user = { id: `fixture-${users.length}`, username: body.username, is_admin: false, is_active: true };
      users.push(user);
      return route.fulfill({ json: user });
    }
    if (/^\/api\/auth\/users\/[^/]+\/disable$/.test(path)) {
      if (disableError) return route.fulfill({ status: 503, json: { detail: "账号服务暂时不可用，请重试" } });
      const user = users.find((item) => path.includes(`/${item.id}/`));
      user.is_active = false;
      return route.fulfill({ json: user });
    }
    protectedCalls.push(path);
    if (expires) { session.current = null; return route.fulfill({ status: 401, json: { detail: "登录已过期" } }); }
    return route.fallback();
  });
  return {
    created, protectedCalls, changedPasswords, session, identityHeaders,
    meRequests: () => meRequests,
    setUnavailable: (value) => { statusError = value; },
    expire: () => { expires = true; },
    failDisable: (value) => { disableError = value; },
  };
}

test("服务器负载只在管理员展开时加载，刷新失败可恢复", async ({ page }) => {
  await authFixture(page, { authenticated: true });
  let calls = 0;
  await page.route("**/api/auth/capacity", (route) => {
    calls += 1;
    if (calls === 1) return route.fulfill({ status: 503, json: { detail: "繁忙" } });
    const row = { active: 1, limit: 12, peak: 6, waiting: 2, delayed: 7, rejected: 0, errors_5xx: 1 };
    return route.fulfill({ json: { workers: { alive: 2, configured: 2, pending_notifications: 4 },
      submission: { samples: 20, total_p95_ms: 846, p95_ms: { admission: 403, auth: 92, routing: 72,
        freeze: 105, stage: 165, commit: 25, response: 45 } },
      exam_write_backlog: 24, exam_write_wait_ms: 2000,
      lanes: { exam_write: row, general: row, upload: row, expensive: row, stream: row } } });
  });
  await page.goto("/settings");
  const panel = page.getByText("服务器负载", { exact: true });
  await expect(panel).toBeVisible();
  expect(calls).toBe(0);
  await panel.click();
  await expect(page.getByRole("alert")).toContainText("暂时无法读取服务器负载");
  await page.getByRole("button", { name: "刷新负载" }).click();
  await expect(page.getByRole("table", { name: "各类请求负载" })).toContainText("保存与交卷");
  await expect(page.getByText(/考试写入排队 2.24/)).toBeVisible();
  await expect(page.getByRole("heading", { name: /交卷确认 P95 · 846 ms/ })).toBeVisible();
  await expect(page.getByText("403 ms")).toBeVisible();
  await panel.click();
  await expect(page.getByRole("table", { name: "各类请求负载" })).toHaveCount(0);
});

test("登录前不读取学习数据，失败保留错误，管理员创建停用账号并安全退出", async ({ page }) => {
  const fixture = await authFixture(page);
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  expect(fixture.protectedCalls).toEqual([]);
  await page.getByLabel("用户名", { exact: true }).fill("admin");
  await page.getByLabel("密码", { exact: true }).fill("wrong");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("用户名或密码错误");
  expect(fixture.protectedCalls).toEqual([]);
  await page.evaluate(() => {
    localStorage.setItem("learnpilot.answerDrafts.private", JSON.stringify({ question: { text: "other account's answer" } }));
    localStorage.setItem("learnpilot.flagged.private", "{}");
    localStorage.setItem("learnpilot.activeSubject", "private-space");
  });
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("heading", { name: "账号与安全" })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("learnpilot.answerDrafts.private"))).toBeNull();
  expect(await page.evaluate(() => localStorage.getItem("learnpilot.flagged.private"))).toBeNull();
  await page.getByText("管理账号", { exact: true }).click();
  await expect.poll(() => fixture.identityHeaders.find((item) => item.path === "/api/auth/users")?.id).toBe(admin.id);
  await page.getByLabel("新账号用户名").fill("student");
  await page.getByLabel(/^初始密码/).fill(password);
  await page.getByRole("button", { name: "创建账号", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "已创建账号 student" })).toBeVisible();
  expect(fixture.created).toEqual([{ username: "student", password }]);
  await expect(page.getByLabel(/^初始密码/)).toHaveValue("");
  await page.getByRole("button", { name: "停用 student", exact: true }).click();
  await page.getByRole("button", { name: "确认停用", exact: true }).click();
  await expect(page.getByText("已停用", { exact: true })).toBeVisible();
  await page.evaluate(() => localStorage.setItem("learnpilot.answerDrafts.admin", "{}"));
  await page.getByRole("button", { name: "退出登录", exact: true }).click();
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("learnpilot.answerDrafts.admin"))).toBeNull();
  await expect(page.getByRole("heading", { name: "账号与安全" })).toHaveCount(0);
});

test("登录服务不可用时禁止匿名进入，提供重试", async ({ page }) => {
  const fixture = await authFixture(page);
  fixture.setUnavailable(true);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "无法连接登录服务" })).toBeVisible();
  expect(fixture.protectedCalls).toEqual([]);
  fixture.setUnavailable(false);
  await page.getByRole("button", { name: "重试", exact: true }).click();
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  expect(fixture.protectedCalls).toEqual([]);
});

test("业务请求401立即退出内容并删除当前浏览器草稿", async ({ page }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "账号与安全" })).toBeVisible();
  await page.evaluate(() => localStorage.setItem("learnpilot.answerDrafts.expired", "{}"));
  fixture.expire();
  await page.getByRole("link", { name: "资料库", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("learnpilot.answerDrafts.expired"))).toBeNull();
  await expect(page.getByRole("navigation", { name: "主导航" })).toHaveCount(0);
});

test("退出登录会同步清除同一浏览器其他标签的学习内容", async ({ page, context }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "账号与安全" })).toBeVisible();
  const other = await context.newPage();
  await authFixture(other, { session: fixture.session });
  await other.goto("/settings");
  await expect(other.getByRole("heading", { name: "账号与安全" })).toBeVisible();
  await other.evaluate(() => localStorage.setItem("learnpilot.answerDrafts.other-tab", "{}"));
  await page.getByRole("button", { name: "退出登录", exact: true }).click();
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  await expect(other.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  expect(await other.evaluate(() => localStorage.getItem("learnpilot.answerDrafts.other-tab"))).toBeNull();
});

test("修改密码校验两次输入且成功后重新登录", async ({ page }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await page.getByText("修改密码", { exact: true }).click();
  await page.getByLabel("当前密码").fill(password);
  await page.getByLabel(/^新密码/).fill("new-password-fixture");
  await page.getByLabel("确认新密码").fill("different-password");
  await page.getByRole("button", { name: "更新密码", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("两次输入的新密码不一致");
  expect(fixture.changedPasswords).toEqual([]);
  await page.getByLabel("确认新密码").fill("new-password-fixture");
  await page.getByRole("button", { name: "更新密码", exact: true }).click();
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  expect(fixture.changedPasswords).toEqual([{ current_password: password, new_password: "new-password-fixture" }]);
});

test("停用账号失败在确认弹窗内显示并允许重试", async ({ page }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await page.getByText("管理账号", { exact: true }).click();
  await page.getByLabel("新账号用户名").fill("student");
  await page.getByLabel(/^初始密码/).fill(password);
  await page.getByRole("button", { name: "创建账号", exact: true }).click();
  await page.getByRole("button", { name: "停用 student", exact: true }).click();
  fixture.failDisable(true);
  const dialog = page.getByRole("dialog", { name: "停用账号？" });
  await dialog.getByRole("button", { name: "确认停用", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("账号服务暂时不可用，请重试");
  fixture.failDisable(false);
  await dialog.getByRole("button", { name: "确认停用", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("已停用", { exact: true })).toBeVisible();
});

test("重新聚焦时会话失效会关闭原学习页面", async ({ page }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "账号与安全" })).toBeVisible();
  fixture.session.current = null;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByRole("heading", { name: "登录学习驾驶舱" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "账号与安全" })).toHaveCount(0);
});

test("同账号重新聚焦复核身份时保留正在填写的表单", async ({ page }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await page.getByText("修改密码", { exact: true }).click();
  await page.getByLabel("当前密码").fill("unfinished-current");
  await page.getByLabel(/^新密码/).fill("unfinished-password");
  const requestsBeforeFocus = fixture.meRequests();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(fixture.meRequests).toBeGreaterThan(requestsBeforeFocus);
  await expect(page.getByLabel("当前密码")).toHaveValue("unfinished-current");
  await expect(page.getByLabel(/^新密码/)).toHaveValue("unfinished-password");
});

test("丢失标签同步事件后旧页面仍按内存身份拒绝写入新账号", async ({ page }) => {
  const fixture = await authFixture(page, { authenticated: true });
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "账号与安全" })).toBeVisible();
  fixture.session.current = { id: "replacement-account", username: "replacement", is_admin: false, is_active: true };
  await page.evaluate(async () => {
    localStorage.setItem("learnpilot.authUser", "replacement-account");
    const { api } = await import("/src/api/client.ts");
    await api.updateSettings({ provider: "mock" }).catch(() => {});
  });
  await expect(page.getByText("当前账号：replacement", { exact: true })).toBeVisible();
  expect(fixture.identityHeaders.find((item) => item.path === "/api/settings" && item.id === admin.id)).toBeTruthy();
  await expect(page.getByText("管理账号", { exact: true })).toHaveCount(0);
});
