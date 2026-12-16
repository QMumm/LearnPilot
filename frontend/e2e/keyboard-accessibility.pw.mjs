import { test, expect } from "@playwright/test";

test.use({ viewport: { width: 375, height: 812 } });

const subject = {
  id: "keyboard-space", name: "键盘回归空间", color: "#2B6A58",
  material_count: 0, kp_count: 0, exam_count: 0,
};

async function mockLearningApi(page, { materials = [], failMaterials = () => false } = {}) {
  const reviewStatuses = [];
  await page.route((requestUrl) => new URL(requestUrl).pathname.startsWith("/api/"), async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/auth/status") return route.fulfill({ json: { enabled: false } });
    if (url.pathname === "/api/subjects") return route.fulfill({ json: [subject] });
    if (url.pathname === "/api/settings") {
      return route.fulfill({ json: { offline: true, provider_label: "离线模拟" } });
    }
    if (url.pathname === "/api/stats/overview") {
      return route.fulfill({ json: { due_review_count: 0 } });
    }
    if (url.pathname === "/api/materials") {
      return failMaterials()
        ? route.fulfill({ status: 503, json: { detail: "资料读取暂不可用，请重试" } })
        : route.fulfill({ json: materials });
    }
    if (url.pathname === "/api/reviews") {
      reviewStatuses.push(url.searchParams.get("status"));
      return route.fulfill({ json: {
        items: [], total: 0, page: 1, page_size: 20,
        stats: { total: 0, due: 0, active: 0, mastered: 0 },
      } });
    }
    return route.fulfill({ status: 404, json: { detail: `未配置的测试接口：${url.pathname}` } });
  });
  return { reviewStatuses };
}

async function openImport(page) {
  await page.goto("/materials");
  await expect(page.getByRole("heading", { name: "学习资料", exact: true })).toBeVisible();
  const trigger = page.getByRole("button", { name: "导入资料", exact: true });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "导入学习资料", exact: true });
  await expect(dialog).toBeVisible();
  return { dialog, trigger };
}

test("导入标签支持方向键循环与 Home/End，切换内容并保持焦点", async ({ page }) => {
  await mockLearningApi(page);
  const { dialog } = await openImport(page);
  const upload = dialog.getByRole("tab", { name: "上传文件", exact: true });
  const paste = dialog.getByRole("tab", { name: "粘贴文本", exact: true });

  await upload.focus();
  await upload.press("ArrowRight");
  await expect(paste).toBeFocused();
  await expect(paste).toHaveAttribute("aria-selected", "true");
  await expect(dialog.getByRole("textbox", { name: /^正文/ })).toBeVisible();
  const panel = dialog.getByRole("tabpanel");
  await expect(panel).toHaveAttribute("id", await paste.getAttribute("aria-controls"));
  await expect(panel).toHaveAttribute("aria-labelledby", await paste.getAttribute("id"));

  await paste.press("ArrowRight");
  await expect(upload).toBeFocused();
  await expect(dialog.getByRole("button", { name: "选择或拖拽学习资料文件", exact: true })).toBeVisible();
  await upload.press("ArrowLeft");
  await expect(paste).toBeFocused();
  await paste.press("Home");
  await expect(upload).toBeFocused();
  await expect(upload).toHaveAttribute("aria-selected", "true");
  await upload.press("End");
  await expect(paste).toBeFocused();
  await expect(paste).toHaveAttribute("aria-selected", "true");

  await expect(upload).toHaveAttribute("tabindex", "-1");
  await expect(paste).toHaveAttribute("tabindex", "0");
  await paste.press("Tab");
  await expect(dialog.getByRole("textbox", { name: /^标题/ })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(paste).toBeFocused();
});

test("中文组合输入的 Escape 不关闭弹窗，普通 Escape 关闭并恢复焦点", async ({ page }) => {
  await mockLearningApi(page);
  const { dialog, trigger } = await openImport(page);
  await dialog.getByRole("tab", { name: "粘贴文本", exact: true }).click();
  const body = dialog.getByRole("textbox", { name: /^正文/ });
  const draft = "尚未提交的中文学习资料，需要保留当前输入内容。";
  await body.fill(draft);
  await body.dispatchEvent("keydown", { key: "Escape", code: "Escape", isComposing: true });
  await expect(dialog).toBeVisible();
  await expect(body).toHaveValue(draft);
  await body.dispatchEvent("keydown", { key: "Escape", code: "Escape", keyCode: 229 });
  await expect(dialog).toBeVisible();
  await expect(body).toHaveValue(draft);

  const submit = dialog.getByRole("button", { name: "生成资料并解析", exact: true });
  await submit.focus();
  for (const composition of [{ isComposing: true }, { keyCode: 229 }]) {
    // At the last focusable control, an ordinary Tab is trapped. During IME
    // composition the key must reach the input method without preventDefault.
    const accepted = await submit.evaluate((element, state) => element.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Tab", code: "Tab", bubbles: true, cancelable: true, ...state }),
    ), composition);
    expect(accepted).toBe(true);
    await expect(submit).toBeFocused();
  }

  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

test("资料读取失败提供错误公告，键盘重试后恢复列表", async ({ page }) => {
  let failing = true;
  const now = "2026-12-11T00:00:00Z";
  await mockLearningApi(page, {
    failMaterials: () => failing,
    materials: [{
      id: "keyboard-material", subject_id: subject.id, title: "键盘回归讲义",
      source_type: "txt", filename: "讲义.txt", mime: "text/plain", size_bytes: 200,
      char_count: 100, chunk_count: 1, kp_count: 1, status: "ready", error: "",
      created_at: now, updated_at: now, extraction_report: null,
    }],
  });
  await page.goto("/materials");
  const announcement = page.getByRole("alert");
  await expect(announcement).toHaveText("资料读取暂不可用，请重试");
  failing = false;
  const retry = page.getByRole("button", { name: "重试", exact: true });
  await retry.focus();
  await retry.press("Enter");
  await expect(page.getByRole("link", { name: "键盘回归讲义", exact: true })).toBeVisible();
  await expect(announcement).toHaveCount(0);
});

test("错题状态单选组支持键盘切换并将 Tab 留给搜索框", async ({ page }) => {
  const fixture = await mockLearningApi(page);
  await page.goto("/reviews");
  const group = page.getByRole("radiogroup", { name: "错题状态", exact: true });
  const due = group.getByRole("radio", { name: "到期复习", exact: true });
  const active = group.getByRole("radio", { name: "复习中", exact: true });
  const all = group.getByRole("radio", { name: "全部错题", exact: true });
  await expect(due).toHaveAttribute("aria-checked", "true");
  await due.focus();
  await due.press("ArrowRight");
  await expect(active).toBeFocused();
  await expect(active).toHaveAttribute("aria-checked", "true");
  await expect.poll(() => fixture.reviewStatuses.includes("active")).toBe(true);
  await active.press("End");
  await expect(all).toBeFocused();
  await expect(all).toHaveAttribute("aria-checked", "true");
  await all.press("ArrowRight");
  await expect(due).toBeFocused();
  await expect(due).toHaveAttribute("aria-checked", "true");
  await expect(active).toHaveAttribute("tabindex", "-1");
  await due.press("Tab");
  await expect(page.getByRole("textbox", { name: "搜索错题", exact: true })).toBeFocused();
});
