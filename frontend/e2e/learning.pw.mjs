import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { test as base, expect } from "@playwright/test";

const material = `第一章 数据结构与线性表
线性表是由相同类型元素构成的有限序列，元素之间是一对一的线性关系。
线性表的顺序存储使用一块连续内存，随机访问的时间复杂度是 O(1)，插入和删除需要移动元素。
线性表的链式存储通过指针连接节点，插入和删除只需要修改指针。
第二章 栈与队列
栈是一种后进先出的线性表，只允许在栈顶进行插入和删除操作，典型应用是函数调用栈。
队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头，典型应用是任务调度。
循环队列可以复用数组空间，避免假溢出问题，需要区分队空与队满的判定条件。
第三章 树与二叉树
二叉树每个节点最多有两个子节点，分为左子树和右子树。
二叉搜索树要求左子树所有节点小于根节点，右子树所有节点大于根节点。
二叉搜索树的查找、插入、删除的平均时间复杂度是 O(log n)，最坏情况退化为 O(n)。
第四章 排序与查找
冒泡排序反复比较相邻元素并交换逆序对，时间复杂度为 O(n²)。
归并排序把数组分成两半分别排序后合并，时间复杂度为 O(n log n)。
哈希表通过哈希函数定位存储位置，冲突可通过链地址法处理。
二分查找要求数据有序，每次将搜索范围缩小一半，时间复杂度为 O(log n)。`;

const test = base.extend({
  subject: async ({ request, context }, use) => {
    const response = await request.post("/api/subjects", { data: { name: `浏览器回归-${randomUUID()}` } });
    expect(response.status()).toBe(201);
    const subject = await response.json();
    await context.addInitScript((id) => localStorage.setItem("learnpilot.activeSubject", id), subject.id);
    await use(subject);
    expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
  },
});

async function assertNoOverflow(page) {
  const overflow = await page.evaluate(() => ({
    width: innerWidth,
    scroll: document.documentElement.scrollWidth,
    elements: [...document.querySelectorAll("main *")].filter((element) => element.getBoundingClientRect().right > innerWidth + 1).slice(0, 6).map((element) => `${element.tagName}.${element.className}: ${element.getBoundingClientRect().right}`),
  }));
  expect(overflow.scroll, `${page.url()} ${JSON.stringify(overflow)}`).toBeLessThanOrEqual(overflow.width + 1);
}

test("扫描 PDF 校对稿可跨页保存，手机上确认后才可出题", async ({ page, request, subject }) => {
  test.skip(process.env.TEST_TESSERACT !== "1", "需安装 Tesseract 及中英文语言包");
  const local = process.platform === "win32" ? "../backend/.venv/Scripts/python.exe" : "../backend/.venv/bin/python";
  const pdf = execFileSync(process.env.E2E_PYTHON || (existsSync(local) ? local : "python"), ["-c", `
import sys
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
first = Image.new('RGB', (1400, 400), 'white')
blank = first.copy()
ImageDraw.Draw(first).text((60, 100), 'Review study plan 2026', fill='black', font=ImageFont.load_default(size=72))
pdf = BytesIO()
first.save(pdf, 'PDF', save_all=True, append_images=[blank], resolution=180)
sys.stdout.buffer.write(pdf.getvalue())
`]);
  const upload = await request.post("/api/materials", { multipart: {
    subject_id: subject.id, files: { name: "scans.pdf", mimeType: "application/pdf", buffer: pdf },
  } });
  expect(upload.status()).toBe(201);
  const [material] = await upload.json();
  await page.goto("/materials");
  await page.getByRole("link", { name: "查看扫描件与校对稿" }).click();
  await page.getByRole("button", { name: "识别扫描件" }).click();
  const editor = page.getByRole("textbox", { name: "第 1 页识别稿" });
  await expect(editor).toHaveValue(/2026/);
  await expect(page.getByText("请逐项核对数字和运算符")).toBeVisible();
  await expect(page.getByRole("button", { name: "用它出卷" })).toBeDisabled();
  await expect(page.getByRole("img", { name: /扫描件原页/ })).toBeVisible();
  const text = "复习计划练习题讲义。第一章讨论数据结构中的线性表与链表。";
  await editor.fill(text);
  await page.setViewportSize({ width: 360, height: 800 });
  await page.getByRole("button", { name: "放大原页" }).click();
  await assertNoOverflow(page);
  await page.getByRole("button", { name: "下一页", exact: true }).click();
  await expect(page.getByText("未识别到文字，请手动补录")).toBeVisible();
  await page.getByRole("textbox", { name: "第 2 页识别稿" }).fill("第二章补充了栈与队列的主要区别。");
  await page.getByRole("button", { name: "保存草稿" }).click();
  await expect(page.getByText("已保存全部页面")).toBeVisible();
  expect((await (await request.get("/api/materials/" + material.id)).json()).chunks).toEqual([]);
  await page.reload();
  await expect(editor).toHaveValue(text);
  const confirm = page.getByRole("button", { name: "确认并解析" });
  await expect(confirm).toBeDisabled();
  await page.getByRole("checkbox", { name: /我已核对/ }).check();
  await editor.fill(text + "已复核。");
  await expect(confirm).toBeDisabled();
  await page.getByRole("checkbox", { name: /我已核对/ }).check();
  await confirm.click();
  await expect(page.getByRole("button", { name: "用它出卷" })).toBeEnabled();
  await expect(page.getByText("第 2 页 · 已校对", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(text + "已复核。", { exact: true }).first()).toBeVisible();
  await assertNoOverflow(page);
});

async function chooseAnyAnswer(page) {
  const radios = page.getByRole("radio");
  if (await radios.count()) return radios.first().click();
  const checkboxes = page.getByRole("checkbox");
  if (await checkboxes.count()) return checkboxes.first().click();
  const editors = page.locator("main textarea, main input:not([type=hidden])");
  for (const editor of await editors.all()) {
    if (await editor.isVisible() && await editor.isEditable()) await editor.fill("线性表");
  }
}

test("学习周报从首页按需加载，空空间可跨周和返回", async ({ page, subject }) => {
  const calls = [];
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.pathname === "/api/stats/weekly") calls.push([url.searchParams.get("subject_id"), url.searchParams.get("weeks_ago")]);
  });
  await page.goto("/");
  const link = page.getByRole("link", { name: "学习周报" });
  await expect(link).toBeVisible();
  expect(calls).toEqual([]);
  await link.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveTitle(/学习周报/);
  await expect(page.getByText("暂无知识点", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "先从导入资料开始" })).toHaveAttribute("href", "/materials");
  await expect(page.getByRole("button", { name: "下一周" })).toBeDisabled();
  await page.getByRole("button", { name: "上一周" }).click();
  await expect(page.getByText(/这一周没有有效配对/)).toBeVisible();
  await expect(page).toHaveURL(/weekly[?]weeks_ago=1/);
  await page.getByRole("button", { name: "本周", exact: true }).click();
  await expect(page.getByText(/截至目前/)).toBeVisible();
  expect(calls).toEqual([[subject.id, "0"], [subject.id, "1"], [subject.id, "0"]]);
  await page.getByRole("link", { name: "返回总览" }).click();
  await expect(link).toBeVisible();
});

test("窄屏学习周报可重试并区分已配对成绩与当前建议", async ({ page, subject }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  let calls = 0;
  const name = "栈" + "X".repeat(90);
  await page.route(url => url.pathname === "/api/stats/weekly", route => {
    if (++calls === 1) return route.fulfill({ status: 503, json: { detail: "周报读取繁忙" } });
    return route.fulfill({ json: {
      subject_id: subject.id, time_zone: "Asia/Shanghai", week_start: "2026-12-07", week_end: "2026-12-13",
      refresh_at: new Date(Date.now() + 86400000).toISOString(), total_kp: 20, covered_kp: 2,
      covered_names: [name, "队列"],
      independent: { total: 7, full_marks: 3 }, repeated: 1, manual: 2, incomplete_exams: 1,
      drills: 5, reviews: 3, chapters: 4, due_reviews: 2, due_retests: 1,
      pair_total: 2, pair_improved: 1, pair_lost: 1, pair_page: 1, pair_page_size: 20,
      pairs: [{ kp_name: name, difficulty: 3, initial_full: false, retest_full: true },
              { kp_name: "队列", difficulty: 2, initial_full: true, retest_full: false }],
      weakest: [{ kp_name: name, kp_id: "stack", score: 36 }],
    } });
  });
  await page.goto("/weekly?weeks_ago=1");
  await expect(page.getByRole("alert")).toContainText("周报读取繁忙");
  await page.getByRole("button", { name: "重试" }).click();
  await expect(page.getByText(/共 2 组 · 1 组从失分到满分 · 1 组从满分到失分/)).toBeVisible();
  await expect(page.getByRole("link", { name: /尚未完整评分/ })).toHaveAttribute("href", "/exams");
  await expect(page.getByRole("link", { name: /到期复测/ })).toHaveAttribute("href", "/training");
  await expect(page.getByRole("link", { name: /到期错题/ })).toHaveAttribute("href", "/reviews");
  await expect(page.getByRole("link", { name: /36[.]0 分.*训练/ })).toHaveAttribute("href", "/weakness?focus=stack");
  await page.getByText("查看已覆盖的知识点").click();
  await expect(page.getByText("队列", { exact: true })).toBeVisible();
  await assertNoOverflow(page);
});

test("周报复测翻页保留全周统计，改分后可返回首页，换周从第一页开始", async ({ page, subject }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  const calls = [];
  let total = 21;
  await page.route(url => url.pathname === "/api/stats/weekly", route => {
    const params = new URL(route.request().url()).searchParams;
    const current = Number(params.get("pair_page"));
    calls.push([params.get("weeks_ago"), current]);
    const pairs = Array.from({ length: total }, (_, i) => ({
      kp_name: "主题" + (i + 1), difficulty: 3, initial_full: i < 20, retest_full: i >= 20,
    }));
    return route.fulfill({ json: {
      subject_id: subject.id, time_zone: "UTC", week_start: "2026-12-07", week_end: "2026-12-13",
      refresh_at: new Date(Date.now() + 86400000).toISOString(), total_kp: 21, covered_kp: total,
      covered_names: [], independent: { total: 0, full_marks: 0 }, repeated: 0, manual: 0, incomplete_exams: 0,
      drills: 0, reviews: 0, chapters: 0, due_reviews: 0, due_retests: 0, weakest: [],
      pair_total: total, pair_improved: total - 20, pair_lost: 20, pair_page: current, pair_page_size: 20,
      pairs: pairs.slice((current - 1) * 20, current * 20),
    } });
  });
  await page.goto("/weekly");
  const list = page.getByRole("list", { name: "复测明细" });
  const next = page.getByRole("button", { name: "下一页" });
  await expect(list.getByRole("listitem")).toHaveCount(20);
  await expect(page.getByRole("button", { name: "上一页" })).toBeDisabled();
  await next.focus();
  await page.keyboard.press("Enter");
  await expect(list.getByRole("listitem")).toHaveCount(1);
  await expect(list).toContainText("主题21");
  await expect(next).toBeDisabled();
  await expect(page.getByText(/共 21 组 · 1 组从失分到满分 · 20 组从满分到失分/)).toBeVisible();
  await assertNoOverflow(page);
  total = 20;
  await page.getByRole("button", { name: "刷新周报" }).click();
  await page.getByRole("button", { name: "返回复测首页" }).click();
  await expect(list.getByRole("listitem")).toHaveCount(20);
  total = 21;
  await page.getByRole("button", { name: "刷新周报" }).click();
  await next.click();
  await expect(list).toContainText("主题21");
  await page.getByRole("button", { name: "上一周" }).click();
  await expect(list.getByRole("listitem")).toHaveCount(20);
  expect(calls).toEqual([["0", 1], ["0", 2], ["0", 2], ["0", 1], ["0", 1], ["0", 2], ["1", 1]]);
});

test("窄屏七天复测分别展示首答、同题和新题，按原始作答发起一次", async ({ page, subject }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  const row = { kp_id: "stack", kp_name: "栈的操作", independent: { total: 3, full_marks: 2 },
    repeated: { total: 2, full_marks: 2 }, after_solution: 1, manual: 1,
    paired_initial: { total: 1, full_marks: 0 }, retested: { total: 1, full_marks: 1 },
    baseline_id: "initial", due_at: "2026-01-01T00:00:00Z", due: true, difficulty: 3,
    session_id: null, session_status: null };
  await page.route((url) => url.pathname === "/api/training/retests", (route) => route.fulfill({ json: [row] }));
  const created = [];
  const train = { id: "test-retest", status: "active", subject_id: subject.id, target_kp_ids: ["stack"],
    target_kp_names: [row.kp_name], reason: { retest: true }, items: [
      { id: "item", ordinal: 1, stage: "variant", type: "truefalse", payload: { stem: "栈遵循后进先出。", difficulty: 3 }, answered: false },
    ] };
  await page.route((url) => url.pathname === "/api/training/sessions", (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: [] });
    created.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: train });
  });
  await page.route("**/api/training/sessions/test-retest", (route) => route.fulfill({ json: train }));
  await page.goto("/training");
  await expect(page.getByText(/首答 2\/3 · 同题重做 2\/2/)).toBeVisible();
  await expect(page.getByText(/同难度配对 · 首答 0\/1 → 新题复测 1\/1/)).toBeVisible();
  await assertNoOverflow(page);
  await page.getByRole("button", { name: "开始复测" }).click();
  await expect(page.getByText(/请独立作答/)).toBeVisible();
  await expect(page.getByText("参考答案")).toHaveCount(0);
  expect(created).toHaveLength(1);
  expect(created[0]).toMatchObject({ subject_id: subject.id, kp_ids: ["stack"], retest_answer_id: "initial" });
  expect(created[0].request_id).toMatch(/^[0-9a-f]{32}$/);
  await assertNoOverflow(page);
});

test("窄屏备考计划支持调整顺序、延后、跳过、恢复和跨页面冲突提示", async ({ page, request, subject }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  await request.post("/api/materials/paste", { data: { subject_id: subject.id, title: "备考讲义", text: material } });
  const path = "/api/subjects/" + subject.id + "/study-plan";
  const [first, second] = await (await request.get(path + "/chapters")).json();
  const panel = page.getByRole("region", { name: "备考计划" });
  const dialog = page.getByRole("dialog", { name: "备考安排" });
  const today = panel.getByRole("list", { name: "今日章节" });
  await page.goto("/");
  await panel.getByRole("button", { name: "设置备考计划" }).click();
  await dialog.getByLabel("考试日期").fill("2099-01-01");
  await dialog.getByLabel("每天复习分钟数").fill("15");
  await dialog.getByLabel("备考时区").selectOption("Asia/Shanghai");
  for (const chapter of [first, second]) {
    await dialog.getByRole("checkbox", { name: "备考讲义 · " + chapter.heading }).check();
  }
  await dialog.getByRole("button", { name: "上移第 2 章" }).click();
  await assertNoOverflow(page);
  await dialog.getByRole("button", { name: "保存计划" }).click();
  await expect(today.getByRole("link")).toContainText(second.heading);
  await today.getByText("延至明天").click();
  await expect(today.getByRole("link")).toContainText(first.heading);
  await today.getByText("跳过").click();
  await panel.locator("summary").click();
  await panel.locator("li").filter({ hasText: "已跳过" }).getByText("恢复安排").click();
  await today.getByRole("link").click();
  await expect(page.locator("#chunk-" + first.chunk_id)).toBeFocused();
  await page.goBack();
  await today.getByText("完成", { exact: true }).click();
  await expect(panel.getByText(/已完成 1\/2 章/)).toBeVisible();
  await page.reload();
  await expect(panel.getByText(/已完成 15 分钟/)).toBeVisible();
  await panel.getByText("调整计划").click();
  await dialog.getByLabel("每天复习分钟数").fill("45");
  expect((await request.put(path, { data: { expected_revision: 5, exam_date: "2099-01-01", daily_minutes: 25,
    chapter_ids: [first.chunk_id, second.chunk_id], time_zone: "UTC" } })).ok()).toBeTruthy();
  await dialog.getByRole("button", { name: "保存计划" }).click();
  await expect(dialog.getByRole("alert")).toContainText("已在其他页面更新");
  await expect(dialog.getByRole("button", { name: "保存计划" })).toBeDisabled();
  await dialog.getByText("取消").click();
  await expect(panel.getByText(/每天 25 分钟/)).toBeVisible();
  await assertNoOverflow(page);
});

test("窄屏报告复核可定位原文、标记问题、查看改分历史和拒绝过期改分", async ({ page, request, subject }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  const file = await (await request.post("/api/materials/paste", { data: {
    subject_id: subject.id, title: "报告复核讲义", text: material,
  } })).json();
  const exam = await (await request.post("/api/exams", { data: {
    subject_id: subject.id, material_ids: [file.id], specs: [{ type: "short", count: 1, points: 5 }, { type: "single", count: 1, points: 5 }],
  } })).json();
  const { attempt, questions } = await (await request.post(`/api/exams/${exam.id}/attempts`)).json();
  const path = `/api/attempts/${attempt.id}`;
  const short = questions.find((item) => item.type === "short");
  expect((await request.post(`${path}/submit`)).ok()).toBeTruthy();
  let sourceReads = 0;
  page.on("request", (r) => { if (r.url().endsWith("/sources")) sourceReads += 1; });
  const displayed = page.waitForResponse((r) => r.url().endsWith(path + "/solutions-shown"));
  await page.goto(`/attempts/${attempt.id}/report`);
  expect((await displayed).status()).toBe(204);
  const tools = page.getByRole("group", { name: `第 ${short.ordinal} 题复核` });
  await expect(tools).toBeVisible();
  expect(sourceReads).toBe(0);
  await tools.getByRole("button", { name: "查看原文" }).click();
  await expect(page.locator("blockquote mark").first()).toBeVisible();
  expect(sourceReads).toBe(1);
  await assertNoOverflow(page);
  await page.getByRole("link", { name: /报告复核讲义 · 第/ }).first().click();
  await expect(page.locator('[id^="chunk-"][tabindex="-1"]')).toBeFocused();
  await expect(page.locator('[id^="chunk-"][tabindex="-1"]')).toBeInViewport();
  await page.goBack();
  await tools.getByRole("button", { name: "题目报错" }).click();
  await page.getByLabel("问题类型").selectOption("grading");
  await page.getByLabel("问题说明").fill("检验另一种解法");
  await tools.getByRole("button", { name: "查看原文" }).click();
  await expect(page.locator("blockquote mark").first()).toBeVisible();
  await expect(page.getByLabel("问题说明")).toHaveValue("检验另一种解法");
  await assertNoOverflow(page);
  await page.getByRole("button", { name: "保存标记" }).click();
  await expect(tools.getByText("已标记 · 评分有误")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "已标记 (1)" }).click();
  await expect(page.getByRole("group", { name: /题复核/ })).toHaveCount(1);
  await page.getByRole("button", { name: "人工更正" }).click();
  await page.getByRole("button", { name: "满分", exact: true }).click();
  const submit = page.getByRole("button", { name: "提交", exact: true });
  await submit.click();
  await expect(page.getByText(/请填写更正原因/)).toBeVisible();
  await page.getByLabel(/题评分说明/).fill("另一种解法同样有效");
  await submit.click();
  await tools.getByRole("button", { name: "更正历史 (1)" }).click();
  await expect(page.getByText("自动判分 0.0 分 → 人工评分 5.0 分")).toBeVisible();
  await expect(page.locator("ol").getByText("另一种解法同样有效")).toBeVisible();
  await assertNoOverflow(page);
  await page.getByRole("button", { name: "人工更正" }).click();
  await page.getByLabel(/题评分说明/).fill("过期编辑");
  await page.getByLabel(/题手动得分/).fill("3");
  expect((await request.post(`${path}/answers/${short.id}/grade`, {
    data: { score: 4, feedback: "另一页面复核", expected_revision: 1 },
  })).ok()).toBeTruthy();
  await submit.click();
  await expect(page.getByText(/本题评分已有更新/)).toBeVisible();
  await expect(tools.getByText("更正历史 (2)")).toBeVisible();
  await expect(page.getByText("人工评分 5.0 分 → 人工评分 4.0 分")).toBeVisible();
  await expect(page.getByLabel(/题手动得分/)).toHaveValue("");
  await expect(page.getByLabel(/题评分说明/)).toHaveValue("");
  await tools.getByText("已标记 · 评分有误").click();
  await expect(page.getByLabel("问题说明")).toHaveValue("检验另一种解法");
  await page.getByRole("button", { name: "撤销标记" }).click();
  await expect(page.getByRole("group", { name: /题复核/ })).toHaveCount(2);
  await request.delete(`/api/materials/${file.id}`);
  await tools.getByRole("button", { name: "查看原文" }).click();
  await expect(page.getByText(/段原文已失效/)).toBeVisible();
  await assertNoOverflow(page);
});

test("已受理的出卷请求丢失响应后，刷新并重试仍只生成一份试卷", async ({ page, request, subject }) => {
  await request.post("/api/materials/paste", { data: { subject_id: subject.id, title: "幂等测试", text: material } });
  const received = [];
  await page.route("**/api/exams", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const response = await route.fetch();
    expect(response.status()).toBe(201);
    received.push([route.request().postDataJSON().request_id, (await response.json()).id]);
    if (received.length === 1) return route.abort("failed");
    await route.fulfill({ response });
  });
  await page.goto("/exams/new");
  for (let i = 0; i < 2; i++) {
    if (i) await page.reload();
    const next = page.getByRole("button", { name: "下一步", exact: true });
    await next.click();
    await next.click();
    await page.getByRole("button", { name: "开始生成", exact: true }).click();
    if (!i) await expect(page.getByText(/无法连接后端服务/)).toBeVisible();
  }
  await expect(page.getByRole("button", { name: "开始作答", exact: true })).toBeVisible();
  expect(received[0][0]).toMatch(/^[a-f0-9]{32}$/);
  expect(received[1]).toEqual(received[0]);
  expect(await (await request.get("/api/exams?subject_id=" + subject.id)).json()).toHaveLength(1);
});

test("学习闭环：UI 导入、出卷、自动保存、报告、专项训练与错题复习", async ({ page, request, subject }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const failedRequests = [];
  page.on("response", (response) => { if (response.url().includes("/api/") && response.status() >= 400) failedRequests.push(`${response.status()} ${response.url()}`); });

  await page.goto("/materials");
  await page.getByRole("button", { name: "导入资料", exact: true }).click();
  await page.getByRole("tab", { name: "粘贴文本", exact: true }).click();
  await page.getByPlaceholder("例如：计算机网络 · 传输层笔记").fill("浏览器学习资料");
  await page.getByPlaceholder("把讲义、笔记或错题解析粘贴到这里，建议 300 字以上以获得更准确的知识点。").fill(material);
  await page.getByRole("button", { name: "生成资料并解析", exact: true }).click();
  await expect(page.getByRole("heading", { name: "浏览器学习资料", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "用它出卷", exact: true })).toBeEnabled();

  await page.goto("/exams/new");
  await page.getByRole("button", { name: "下一步", exact: true }).click();
  for (const label of ["减少单选题", "减少单选题", "减少多选题", "减少判断题", "减少填空题"]) {
    await page.getByRole("button", { name: label, exact: true }).click();
  }
  await page.getByPlaceholder("例如：计算机网络 · 传输层自测").fill("浏览器闭环试卷");
  await page.getByRole("button", { name: "下一步", exact: true }).click();
  await page.getByRole("button", { name: "开始生成", exact: true }).click();
  await expect(page.getByRole("button", { name: "开始作答", exact: true })).toBeVisible();
  const examId = new URL(page.url()).pathname.split("/").pop();
  await page.getByRole("button", { name: "开始作答", exact: true }).click();
  await expect(page.getByRole("radiogroup")).toBeVisible();
  const save = page.waitForResponse((response) => response.request().method() === "PATCH" && response.url().includes("/answers/") && response.ok());
  await page.getByRole("radio").first().click();
  await save;
  await page.reload();
  await expect(page.getByRole("radio").first()).toBeChecked();
  await expect(page.getByText("已保存", { exact: true })).toBeVisible();
  const attemptId = new URL(page.url()).pathname.split("/")[2];
  // Leave the remaining questions blank so the real grading flow must create due cards.
  await page.getByRole("button", { name: "交卷", exact: true }).click();
  await page.getByRole("button", { name: "确认交卷", exact: true }).click();
  await expect(page.getByText("逐题解析", { exact: true })).toBeVisible();
  const original = await (await request.get(`/api/attempts/${attemptId}/report`)).json();
  expect(original.attempt.status).toBe("graded");
  expect(original.questions.length).toBe(6);

  await page.getByRole("button", { name: "针对薄弱点训练", exact: true }).click();
  await expect(page).toHaveURL(/\/training\/[^/]+$/);
  const trainingId = new URL(page.url()).pathname.split("/").pop();
  for (let step = 0; step < 30; step += 1) {
    const session = await (await request.get(`/api/training/sessions/${trainingId}`)).json();
    if (session.status === "completed") break;
    const item = session.items.find((entry) => !entry.answered);
    expect(item).toBeTruthy();
    const answered = page.waitForResponse((response) =>
      response.request().method() === "POST"
      && new URL(response.url()).pathname === `/api/training/sessions/${trainingId}/items/${item.id}/answer`);
    if (item.stage === "explain") {
      await page.getByRole("button", { name: "我已理解，开始练习", exact: true }).click();
      expect((await answered).status()).toBe(200);
    } else {
      await expect(page.getByRole("button", { name: "提交答案", exact: true })).toBeVisible();
      await chooseAnyAnswer(page);
      await page.getByRole("button", { name: "提交答案", exact: true }).click();
      expect((await answered).status()).toBe(200);
      await expect(page.getByRole("button", { name: "下一项", exact: true })).toBeVisible();
      await page.getByRole("button", { name: "下一项", exact: true }).click();
    }
  }
  await expect(page.getByText("训练小结", { exact: true })).toBeVisible();

  const cards = await (await request.get(`/api/reviews?subject_id=${subject.id}&status=due`)).json();
  expect(cards.total).toBeGreaterThan(0);
  await page.goto("/reviews");
  await expect(page.getByRole("link", { name: "重新作答", exact: true }).first()).toBeVisible();
  await page.getByRole("link", { name: "重新作答", exact: true }).first().click();
  const cardId = new URL(page.url()).pathname.split("/").pop();
  await expect(page.getByRole("button", { name: "提交本次复习", exact: true })).toBeVisible();
  await chooseAnyAnswer(page);
  await page.getByRole("button", { name: "提交本次复习", exact: true }).click();
  await expect(page.getByRole("heading", { name: "本次复习已完成", exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText(/尚未到复习时间/)).toBeVisible();
  const reviewed = await (await request.get(`/api/reviews/${cardId}`)).json();
  expect(reviewed.review_count).toBe(1);
  expect(reviewed.history).toHaveLength(1);
  const after = await (await request.get(`/api/attempts/${attemptId}/report`)).json();
  expect(after.attempt.score).toBe(original.attempt.score);
  expect(after.questions.map((entry) => entry.answer.response)).toEqual(original.questions.map((entry) => entry.answer.response));
  expect((await request.get(`/api/exams/${examId}`)).ok()).toBe(true);

  await page.setViewportSize({ width: 390, height: 844 });
  for (const path of ["/materials", `/exams/${examId}`, `/attempts/${attemptId}/report`, `/training/${trainingId}`, "/reviews", `/reviews/${cardId}`]) {
    await page.goto(path);
    await expect(page.locator("main")).not.toBeEmpty();
    await assertNoOverflow(page);
  }
  expect(errors).toEqual([]);
  expect(failedRequests).toEqual([]);
});

test("失败与重试：导入请求失败保留文本，窄屏生成失败及评分失败有明确提示", async ({ page, request, subject }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/materials");
  await page.getByRole("button", { name: "导入资料", exact: true }).click();
  await page.getByRole("tab", { name: "粘贴文本", exact: true }).click();
  const body = page.getByPlaceholder("把讲义、笔记或错题解析粘贴到这里，建议 300 字以上以获得更准确的知识点。");
  await body.fill(material);
  await page.route("**/api/materials/paste", (route) => route.fulfill({ status: 503, json: { detail: "测试网络暂不可用，请重试" } }));
  await page.getByRole("button", { name: "生成资料并解析", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("测试网络暂不可用");
  await expect(body).toHaveValue(material);
  await assertNoOverflow(page);
  await page.unroute("**/api/materials/paste");
  await page.getByRole("button", { name: "生成资料并解析", exact: true }).click();
  await expect(page.getByRole("button", { name: "用它出卷", exact: true })).toBeEnabled();

  // Use real API resources, then inject only the failing server responses.
  const examResponse = await request.post("/api/exams", { data: { subject_id: subject.id, title: "失败状态试卷", specs: [{ type: "short", count: 1, points: 5 }] } });
  expect(examResponse.status()).toBe(201);
  const exam = await examResponse.json();
  const detail = await (await request.get(`/api/exams/${exam.id}`)).json();
  await page.route(`**/api/exams/${exam.id}`, (route) => route.fulfill({ json: { ...detail, status: "failed", error: "模型暂时无法生成，请稍后重试" } }));
  await page.goto(`/exams/${exam.id}`);
  await expect(page.getByText("这份试卷没有生成成功", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "重新生成", exact: true })).toBeVisible();
  await assertNoOverflow(page);
  await page.unroute(`**/api/exams/${exam.id}`);

  const { attempt } = await (await request.post(`/api/exams/${exam.id}/attempts`)).json();
  await request.post(`/api/attempts/${attempt.id}/submit`);
  const report = await (await request.get(`/api/attempts/${attempt.id}/report`)).json();
  await page.route(`**/api/attempts/${attempt.id}/report`, (route) => route.fulfill({ json: { ...report, attempt: { ...report.attempt, status: "grading_failed", grading_status: "failed", grading_error: "测试评分服务不可用" } } }));
  await page.goto(`/attempts/${attempt.id}/report`);
  await expect(page.getByText(/判分未完全成功：测试评分服务不可用/)).toBeVisible();
  await expect(page.getByText("逐题解析", { exact: true })).toBeVisible();
  await assertNoOverflow(page);
});

test("学习空间切换清理出卷与训练范围，复习设置保存后刷新保留", async ({ page, request, subject }) => {
  const otherResponse = await request.post("/api/subjects", { data: { name: `其他空间-${randomUUID()}` } });
  const other = await otherResponse.json();
  try {
    for (const [space, title] of [[subject, "当前空间资料"], [other, "其他空间资料"]]) {
      expect((await request.post("/api/materials/paste", { data: { subject_id: space.id, title, text: material } })).status()).toBe(201);
    }
    await page.goto("/exams/new");
    await expect(page.getByRole("button", { name: /当前空间资料/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /其他空间资料/ })).toHaveCount(0);
    // Explicitly select one knowledge point, then switch spaces in the same mounted wizard.
    const points = await (await request.get(`/api/subjects/${subject.id}/knowledge-points`)).json();
    await page.getByRole("button", { name: points[0].name, exact: true }).click();
    await page.getByRole("combobox", { name: "切换学习空间", exact: true }).selectOption(other.id);
    await expect(page.getByRole("button", { name: /其他空间资料/ })).toBeVisible();
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    const created = page.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname === "/api/exams");
    await page.getByRole("button", { name: "开始生成", exact: true }).click();
    const result = await created;
    expect(result.status()).toBe(201);
    const payload = result.request().postDataJSON();
    expect(payload.subject_id).toBe(other.id);
    expect(payload.kp_ids).toEqual([]);
    const allowed = await (await request.get(`/api/materials?subject_id=${other.id}`)).json();
    expect(payload.material_ids).toEqual(allowed.map((item) => item.id));

    // Keep the same mounted diagnosis route and its focus URL while changing spaces.
    await page.goto(`/weakness?focus=${points[0].id}`);
    await expect(page.getByRole("button", { name: `选择 ${points[0].name}`, exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText("已选 1 个知识点。不选则自动取掌握度最低的 3 个。", { exact: true })).toBeVisible();
    await page.getByRole("combobox", { name: "切换学习空间", exact: true }).selectOption(other.id);
    await expect(page.getByRole("heading", { name: `${other.name} · 掌握度画像`, exact: true })).toBeVisible();
    await expect(page.getByText("已选 0 个知识点。不选则自动取掌握度最低的 3 个。", { exact: true })).toBeVisible();
    const otherPoints = await (await request.get(`/api/subjects/${other.id}/knowledge-points`)).json();
    const target = page.getByRole("button", { name: `选择 ${otherPoints[0].name}`, exact: true });
    await expect(target).toHaveAttribute("aria-pressed", "false");
    await target.click();
    await page.getByRole("checkbox", { name: "自动调整难度" }).uncheck();
    await page.getByRole("combobox", { name: "训练难度" }).selectOption("4");
    const trainingCreated = page.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname === "/api/training/sessions");
    await page.getByRole("button", { name: "开始训练", exact: true }).click();
    const trainingResult = await trainingCreated;
    expect(trainingResult.status()).toBe(201);
    expect(trainingResult.request().postDataJSON()).toMatchObject({ subject_id: other.id, kp_ids: [otherPoints[0].id], difficulty: 4, adaptive: false });
    await expect(page.getByText(/4 级 · 手动指定难度/)).toBeVisible();

    await page.goto("/settings");
    const initial = await (await request.get("/api/settings/review")).json();
    try {
      await expect(page.getByRole("button", { name: "保存复习计划", exact: true })).toBeEnabled();
      await page.getByRole("spinbutton", { name: "第 1 次满分后间隔（天）", exact: true }).fill("2");
      await page.getByRole("spinbutton", { name: "第 2 次满分后间隔（天）", exact: true }).fill("5");
      await page.getByRole("spinbutton", { name: "第 3 次满分后间隔（天）", exact: true }).fill("9");
      await page.getByRole("spinbutton", { name: "失分后再练间隔（天）", exact: true }).fill("2");
      await page.getByRole("button", { name: "保存复习计划", exact: true }).click();
      await expect(page.getByRole("status")).toContainText("复习计划已保存");
      await page.reload();
      await expect(page.getByRole("spinbutton", { name: "第 1 次满分后间隔（天）", exact: true })).toHaveValue("2");
      await expect(page.getByRole("spinbutton", { name: "第 2 次满分后间隔（天）", exact: true })).toHaveValue("5");
      await expect(page.getByRole("spinbutton", { name: "第 3 次满分后间隔（天）", exact: true })).toHaveValue("9");
      await expect(page.getByRole("spinbutton", { name: "失分后再练间隔（天）", exact: true })).toHaveValue("2");
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(page.locator("main")).toHaveCSS("padding-left", "0px");
      await assertNoOverflow(page);
    } finally {
      expect((await request.put("/api/settings/review", { data: initial })).ok()).toBe(true);
    }
  } finally {
    expect((await request.delete(`/api/subjects/${other.id}`)).status()).toBe(204);
  }
});

test("窄屏题干与选项公式使用 KaTeX 和 MathML，错误公式保留原文", async ({ page, subject }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const now = new Date().toISOString();
  await page.route("**/api/attempts/math-preview", (route) => route.fulfill({ json: {
    attempt: { id: "math-preview", exam_id: "math-exam", status: "in_progress", grading_status: "pending", score: 0, max_score: 5, accuracy: 0, duration_sec: 0, started_at: now, submitted_at: null },
    exam: { id: "math-exam", subject_id: subject.id, title: "数学排版预览", status: "ready", question_count: 1, total_points: 5, time_limit_sec: 0, created_at: now, updated_at: now },
    questions: [{ id: "math-question", exam_id: "math-exam", ordinal: 1, type: "single", stem: String.raw`若 $x=\frac{1}{2}$，求 $\sqrt{4}$。长公式：$$\sum_{i=1}^{100} a_i + b_i + c_i + d_i + e_i + f_i = 0$$ 错误公式保留：$\frac{$`, options: [{ key: "A", text: String.raw`$\sqrt{4}$` }, { key: "B", text: "1" }], difficulty: 2, points: 5, kp_ids: [] }],
    answers: [],
  } }));
  await page.goto("/attempts/math-preview/play");
  await expect(page.getByRole("radiogroup")).toBeVisible();
  await expect(page.locator(".katex").first()).toBeVisible();
  expect(await page.locator("math").count()).toBeGreaterThanOrEqual(4);
  await expect(page.locator(".math-error")).toHaveText(String.raw`$\frac{$`);
  await assertNoOverflow(page);
});
