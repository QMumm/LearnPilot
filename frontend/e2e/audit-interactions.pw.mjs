import { randomUUID } from "node:crypto";
import { test, expect } from "@playwright/test";

test("管理员展开负载后显示后台耗时、失败数和空样本", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 820 });
  const admin = { id: "test-admin", username: "testadmin", is_active: true, is_admin: true };
  await page.route("**/api/auth/status", (route) => route.fulfill({ json: { enabled: true } }));
  await page.route("**/api/auth/me", (route) => route.fulfill({ json: admin }));
  await page.route("**/api/auth/users", (route) => route.fulfill({ json: [admin] }));
  let reads = 0;
  const empty = { completed: 0, failed: 0, samples: 0, wait_p95_ms: null, run_p95_ms: null };
  const usage = { active: 0, limit: 4, peak: 1, rejected: 0, errors_5xx: 0, waiting: 0, delayed: 0 };
  await page.route("**/api/auth/capacity", (route) => {
    reads++;
    return route.fulfill({ json: {
      exam_write_backlog: 12, exam_write_wait_ms: 2000, history_yield_ms: 500,
      history_reads: { active: 1, limit: 1, peak: 1, waiting: 2, delayed: 7, timed_out: 1, wait_ms: 5000, oldest_wait_ms: 3200, completed: 9 },
      resources: { cpu_percent: 121.5, sample_seconds: 2, rss_bytes: 128 * 1048576, group_bytes: 900 * 1048576, group_limit_bytes: 1024 * 1048576,
        age_seconds: 1.5, temp_free_bytes: 256 * 1048576, window: { seconds: 300, samples: 87, cpu_peak_percent: 151.5,
          rss_peak_bytes: 189 * 1048576, group_peak_bytes: 980 * 1048576, temp_min_free_bytes: 82 * 1048576, sustained_memory_high: true } },
      history_cache: { entries: 2, bytes: 4096, limit_mb: 8, hits: 12, misses: 2, evictions: 0, oversized: 0 },
      lanes: { general: usage, exam_write: usage, expensive: { ...usage, yielded: 4 }, login: usage, upload: usage, stream: usage },
      model: { active: 2, limit: 4, busy: 1, attempts: 5, unknown_usage: 5, reported_tokens: null,
        daily_calls: 300, daily_output_tokens: 0, retry_budget_sec: 180 },
      health: { warnings: ["queue_delayed", "disk_low", "history_timeout", "history_delayed", "memory_sustained"], disk_free_mb: 79, disk_warn_free_mb: 2048, queue_warn_seconds: 60 },
      account_jobs: [{ account: "aa0011223344", purpose: "ingest", samples: 2, failed: 0, wait_p95_ms: 200, run_p95_ms: 150 }],
      account_requests: [{ account: "bb0011223344", purpose: "generate_exam", model: "deadbeef1245", samples: 3, failed: 0, run_p95_ms: 90, reported_tokens: 230, unknown_usage: 1 }],
      workers: { alive: 2, configured: 2, pending_notifications: 3, pending_grades: 1, oldest_notification_sec: 76, stopping: false, jobs: {
        grade_attempt: { completed: 11, failed: 1, samples: 11, wait_p95_ms: 31100, run_p95_ms: 47 },
        create_exam: empty, ingest: empty, training_plan: empty,
      } },
    } });
  });
  await page.goto("/settings");
  const toggle = page.getByText("服务器负载", { exact: true });
  await expect(toggle).toBeVisible();
  expect(reads).toBe(0);
  await toggle.click();
  const table = page.getByRole("table", { name: "后台任务耗时" });
  const grading = table.getByRole("row", { name: /判分/ });
  await expect(grading).toContainText("11 / 1");
  await expect(grading).toContainText("31.1 s");
  await expect(grading).toContainText("47 ms");
  await expect(page.getByText(/含判卷 1 条/)).toBeVisible();
  await expect(page.getByText(/周报与复测查询 1[/]1.*排队 2 个.*等待超时 1 次/)).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("任务通知积压");
  await expect(page.getByRole("alert")).toContainText("数据盘可用空间偏低");
  await expect(page.getByRole("alert")).toContainText("近 5 分钟");
  await expect(page.getByRole("alert")).toContainText("等待上限的一半");
  await expect(page.getByRole("alert")).toContainText("连续至少 30 秒达到上限的 85%");
  const peaks = page.locator("section").filter({ has: page.getByRole("heading", { name: "近 5 分钟资源峰值" }) }).last();
  await expect(peaks).toContainText("共 87 次采样");
  await expect(peaks).toContainText("189.0 MiB");
  await expect(peaks).toContainText("151.5%");
  await expect(peaks).toContainText("980.0 MiB");
  await expect(peaks).toContainText("82.0 MiB");
  await expect(page.getByText(/常驻内存 128.0 MiB.*CPU 121.5%/)).toBeVisible();
  await expect(page.getByText(/队首已等待 3.2 s/)).toBeVisible();
  await expect(page.getByText(/学习记录缓存 4 KiB.*命中 12 次/)).toBeVisible();
  await expect(page.getByText(/周报与复测为考试写入让行 4 次/)).toBeVisible();
  await expect(page.getByRole("row", { name: /账号登录/ })).toBeVisible();
  await expect(page.getByText(/最早通知已等待 76 秒/)).toBeVisible();
  await page.getByText("分账号任务与模型用量", { exact: true }).click();
  await page.getByLabel("按账号代号筛选").selectOption("bb0011223344");
  const usageTable = page.getByRole("table", { name: "账号与模型统计" });
  await expect(usageTable).toContainText("deadbeef1245");
  await expect(usageTable).not.toContainText("aa0011223344");
  await expect(page.getByText(/在线模型并发 2\/4/)).toBeVisible();
  await expect(page.getByText(/已知用量 未知/)).toBeVisible();
  await expect(table.getByRole("row", { name: /资料解析/ })).toContainText("—");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});

test("学习空间重命名支持连续键入并保持输入焦点", async ({ page, request }) => {
  const created = await request.post("/api/subjects", { data: { name: `重命名回归-${randomUUID()}` } });
  expect(created.status()).toBe(201);
  const subject = await created.json();
  try {
    await page.goto("/settings");
    const edit = page.getByRole("button", { name: `编辑 ${subject.name}`, exact: true });
    await edit.click();
    const dialog = page.getByRole("dialog", { name: "编辑学习空间", exact: true });
    const name = dialog.getByRole("textbox");
    await name.fill("");
    await name.pressSequentially("Renamed subject", { delay: 30 });
    await expect(name).toHaveValue("Renamed subject");
    await expect(name).toBeFocused();
    await dialog.getByRole("button", { name: "保存修改", exact: true }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("button", { name: "编辑 Renamed subject", exact: true })).toBeVisible();
  } finally {
    expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
  }
});

test("报告判分完成后刷新侧栏到期错题数", async ({ page, request, context }) => {
  const created = await request.post("/api/subjects", { data: { name: `判分缓存回归-${randomUUID()}` } });
  expect(created.status()).toBe(201);
  const subject = await created.json();
  await context.addInitScript((id) => localStorage.setItem("learnpilot.activeSubject", id), subject.id);
  let graded = false;
  const now = new Date().toISOString();
  await page.route("**/api/stats/overview*", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ json: { ...await response.json(), due_review_count: graded ? 1 : 0 } });
  });
  await page.route("**/api/attempts/cache-audit/report", (route) => route.fulfill({ json: {
    attempt: { id: "cache-audit", exam_id: "audit-exam", status: graded ? "graded" : "grading", grading_status: graded ? "done" : "grading", score: 0, max_score: 5, accuracy: 0, duration_sec: 3, started_at: now, submitted_at: now, graded_at: graded ? now : null },
    exam: { id: "audit-exam", subject_id: subject.id, title: "判分刷新回归", status: "ready", question_count: 1, total_points: 5, time_limit_sec: 0, created_at: now, updated_at: now },
    questions: [{
      question: { id: "audit-question", exam_id: "audit-exam", ordinal: 1, type: "short", stem: "解释线性表", options: [], difficulty: 2, points: 5, kp_ids: [], answer: { model_answer: "线性结构" }, rubric: [], explanation: "", source_chunk_ids: [] },
      answer: { question_id: "audit-question", response: { text: "实际作答" }, score: graded ? 0 : null, is_correct: graded ? false : null, grading_source: graded ? "ai" : "pending", needs_review: false, feedback: {} },
    }],
    kp_breakdown: [], tag_distribution: {}, weakest_kp_ids: [], headline: "", advice: [],
  } }));
  try {
    await page.goto("/attempts/cache-audit/report");
    await expect(page.getByText("试卷已提交，正在判分并分析错因", { exact: true })).toBeVisible();
    await expect(page.getByText(/正确率 0%/)).toHaveCount(0);
    const reviews = page.getByRole("navigation", { name: "主导航", exact: true }).getByRole("link", { name: "错题本", exact: true });
    await expect(reviews).toHaveText("错题本");
    graded = true;
    await expect(page.getByText("试卷已提交，正在判分并分析错因", { exact: true })).toBeHidden();
    await expect(reviews).toHaveText("错题本1");
  } finally {
    expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
  }
});

test("作答页加载期间按方向键不会越界崩溃", async ({ page, request, context }) => {
  const created = await request.post("/api/subjects", { data: { name: `方向键回归-${randomUUID()}` } });
  expect(created.status()).toBe(201);
  const subject = await created.json();
  await context.addInitScript((id) => localStorage.setItem("learnpilot.activeSubject", id), subject.id);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  try {
    const mat = await request.post("/api/materials/paste", { data: {
      subject_id: subject.id, title: "键盘回归资料",
      text: "栈是后进先出的线性表，只允许在栈顶插入和删除。队列是先进先出的线性表，入队在队尾，出队在队头。二叉树每个节点最多有两个子节点。",
    } });
    expect(mat.status()).toBe(201);
    const exam = await (await request.post("/api/exams", { data: {
      subject_id: subject.id, material_ids: [(await mat.json()).id],
      specs: [{ type: "single", count: 2, points: 5 }],
    } })).json();
    const attempt = await (await request.post(`/api/exams/${exam.id}/attempts`)).json();

    let markIntercepted;
    const intercepted = new Promise((resolve) => { markIntercepted = resolve; });
    let releaseAttempt;
    const gate = new Promise((resolve) => { releaseAttempt = resolve; });
    await page.route(`**/api/attempts/${attempt.attempt.id}`, async (route) => {
      const response = await route.fetch();
      markIntercepted();
      await gate;
      await route.fulfill({ response });
    });

    const nav = page.goto(`/attempts/${attempt.attempt.id}/play`, { waitUntil: "domcontentloaded" });
    await intercepted;
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowRight");
    releaseAttempt();
    await nav;
    await expect(page.getByText("答题卡", { exact: true })).toBeVisible();
    await expect(page.getByText("01", { exact: true })).toBeVisible();
    expect(errors).toEqual([]);
  } finally {
    expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
  }
});

test("出卷配置点击考试结构说明文字不会误触重置高考模板", async ({ page, request, context }) => {
  const created = await request.post("/api/subjects", { data: { name: `模板标签回归-${randomUUID()}` } });
  expect(created.status()).toBe(201);
  const subject = await created.json();
  await context.addInitScript((id) => localStorage.setItem("learnpilot.activeSubject", id), subject.id);
  try {
    const mat = await request.post("/api/materials/paste", { data: {
      subject_id: subject.id, title: "模板回归资料",
      text: "函数是两个非空集合之间满足唯一对应条件的映射。等差数列相邻两项的差是同一个常数。概率描述随机事件发生可能性大小。",
    } });
    expect(mat.status()).toBe(201);
    await page.goto("/exams/new");
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    const gaokao = page.getByRole("radio", { name: "高考数学（新高考）", exact: true });
    await gaokao.click();
    await expect(gaokao).toBeChecked();
    await page.getByText("按学科与地区调整", { exact: true }).click();
    await expect(gaokao).toBeChecked();
    await page.getByText(/模拟结构共 20 题/).click();
    await expect(gaokao).toBeChecked();
  } finally {
    expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
  }
});

test("资料轮询就绪后立即点击用它出卷可看到已就绪资料", async ({ page, request, context }) => {
  const created = await request.post("/api/subjects", { data: { name: `资料缓存回归-${randomUUID()}` } });
  expect(created.status()).toBe(201);
  const subject = await created.json();
  await context.addInitScript((id) => localStorage.setItem("learnpilot.activeSubject", id), subject.id);
  try {
    const pasted = await request.post("/api/materials/paste", { data: {
      subject_id: subject.id, title: "缓存同步资料",
      text: "归并排序把数组分成两半分别排序后合并，时间复杂度稳定为 O(n log n)。快速排序平均时间复杂度为 O(n log n)。",
    } });
    expect(pasted.status()).toBe(201);
    const mat = await pasted.json();

    let ready = false;
    await page.route(`**/api/materials?subject_id=${subject.id}`, async (route) => {
      const response = await route.fetch();
      const rows = await response.json();
      await route.fulfill({
        json: ready ? rows : rows.map((row) => ({ ...row, status: "parsing" })),
      });
    });
    await page.route(`**/api/materials/${mat.id}`, async (route) => {
      const response = await route.fetch();
      const detail = await response.json();
      await route.fulfill({
        json: ready ? detail : { ...detail, status: "parsing" },
      });
    });

    await page.goto("/materials");
    await page.getByRole("link", { name: "缓存同步资料", exact: true }).click();
    await expect(page.getByRole("button", { name: "用它出卷", exact: true })).toBeDisabled();
    ready = true;
    const createBtn = page.getByRole("button", { name: "用它出卷", exact: true });
    await expect(createBtn).toBeEnabled();
    await createBtn.click();
    await expect(page).toHaveURL(new RegExp(`/exams/new\\?material=${mat.id}`));
    await expect(page.getByRole("button", { name: /缓存同步资料/, pressed: true })).toBeVisible();
  } finally {
    expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
  }
});
