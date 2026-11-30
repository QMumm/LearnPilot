#!/usr/bin/env node
// Headless-Chrome page audit for LearnPilot AI.
//
// Loads every route through the Vite dev server, captures console errors,
// uncaught exceptions, failed requests, horizontal overflow and whether the
// route rendered real content. No screenshots needed, so it works in terminals
// without an image-capable model.
//
//   node scripts/audit_pages.mjs --base http://127.0.0.1:5173 --api http://127.0.0.1:8000
//
// Exits non-zero when any route reports an error or empty content.

import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = new Map();
for (let i = 2; i < process.argv.length; i += 2) {
  const key = process.argv[i].replace(/^--/, "");
  args.set(key, process.argv[i + 1]);
}
const BASE = (args.get("base") ?? "http://127.0.0.1:5173").replace(/\/$/, "");
const API = (args.get("api") ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const CHROME = args.get("chrome") ?? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const ONLY = args.get("only") ?? "";
const WIDTH = Number(args.get("width") ?? 1440);

async function api(path) {
  const response = await fetch(`${API}/api${path}`);
  if (!response.ok) throw new Error(`GET ${path} -> ${response.status}`);
  return response.json();
}

async function collectRoutes() {
  const [subjects, materials, exams, sessions, reviews] = await Promise.all([
    api("/subjects"),
    api("/materials"),
    api("/exams"),
    api("/training/sessions"),
    api("/reviews?status=all&page_size=20"),
  ]);
  const subject = subjects[0];
  const exam = exams[0];
  const detail = exam ? await api(`/exams/${exam.id}`) : null;
  const attempts = detail?.attempts ?? [];
  const finished = attempts.find((item) => item.status === "graded");
  const open = attempts.find((item) => item.status !== "graded");
  const routes = [
    { name: "dashboard", path: "/" },
    { name: "materials", path: "/materials" },
    materials[0] && { name: "material-detail", path: `/materials/${materials[0].id}` },
    { name: "exams", path: "/exams" },
    { name: "exam-new", path: "/exams/new" },
    exam && { name: "exam-overview", path: `/exams/${exam.id}` },
    finished && { name: "attempt-report", path: `/attempts/${finished.id}/report` },
    open && { name: "attempt-play", path: `/attempts/${open.id}/play` },
    { name: "weakness", path: "/weakness" },
    { name: "reviews", path: "/reviews" },
    reviews.items[0] && { name: "review-session", path: `/reviews/${reviews.items[0].id}` },
    { name: "training", path: "/training" },
    sessions[0] && { name: "training-session", path: `/training/${sessions[0].id}` },
    { name: "settings", path: "/settings" },
    // A 404 is intentionally small: it only needs a heading and ways back.
    { name: "not-found", path: "/definitely-missing", minText: 80 },
  ].filter(Boolean);
  return { routes: ONLY ? routes.filter((r) => ONLY.split(",").includes(r.name)) : routes, subject };
}

class Cdp {
  #socket;
  #id = 0;
  #pending = new Map();
  events = [];

  static async connect(wsUrl) {
    const client = new Cdp();
    client.#socket = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => {
      client.#socket.addEventListener("open", resolve, { once: true });
      client.#socket.addEventListener("error", reject, { once: true });
    });
    client.#socket.addEventListener("message", (event) => {
      const payload = JSON.parse(event.data);
      if (payload.id && client.#pending.has(payload.id)) {
        const { resolve, reject } = client.#pending.get(payload.id);
        client.#pending.delete(payload.id);
        payload.error ? reject(new Error(payload.error.message)) : resolve(payload.result);
        return;
      }
      if (payload.method) client.events.push(payload);
    });
    return client;
  }

  send(method, params = {}) {
    const id = ++this.#id;
    return new Promise((resolve, reject) => {
      this.#pending.set(id, { resolve, reject });
      this.#socket.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const result = await this.send("Runtime.evaluate", {
      expression, returnByValue: true, awaitPromise: true,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description ?? "evaluate failed");
    }
    return result.result.value;
  }

  close() {
    this.#socket.close();
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function main() {
  const { routes, subject } = await collectRoutes();
  const profile = mkdtempSync(join(tmpdir(), "lp-audit-"));
  const port = 9400 + Math.floor(Math.random() * 200);
  const chrome = spawn(CHROME, [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-gpu",
    "--hide-scrollbars=false",
  ], { stdio: "ignore" });

  let cdp;
  try {
    for (let i = 0; i < 100; i += 1) {
      try {
        const response = await fetch(`http://127.0.0.1:${port}/json/version`);
        if (response.ok) break;
      } catch { /* not up yet */ }
      await sleep(100);
    }
    const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
    cdp = await Cdp.connect(target.webSocketDebuggerUrl);
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("Network.enable");
    await cdp.send("Log.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: WIDTH, height: 900, deviceScaleFactor: 1, mobile: false,
    });

    const problems = [];
    const report = [];
    for (const route of routes) {
      cdp.events.length = 0;
      await cdp.send("Page.navigate", { url: `${BASE}${route.path}` });
      await sleep(1800);
      // Let data-driven pages settle: wait until the loading shimmer is gone or 6 s pass.
      for (let i = 0; i < 20; i += 1) {
        const busy = await cdp.evaluate(
          "document.querySelectorAll('.skeleton').length > 0 || !!document.querySelector('[aria-busy=\"true\"]')",
        );
        if (!busy) break;
        await sleep(300);
      }
      await sleep(400);

      const metrics = await cdp.evaluate(`(() => {
        const root = document.querySelector('main') ?? document.body;
        const text = (root.innerText || '').trim();
        const overflowing = [...document.querySelectorAll('main *')]
          .filter((el) => el.scrollWidth > el.clientWidth + 2 && getComputedStyle(el).overflowX === 'visible')
          .slice(0, 5)
          .map((el) => el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/).slice(0, 3).join('.') : ''));
        return {
          title: document.title,
          textLength: text.length,
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
          overflowing,
          h1: (document.querySelector('h1')?.innerText || '').trim(),
          headingCount: document.querySelectorAll('h1').length,
          imgWithoutAlt: [...document.querySelectorAll('img')].filter((el) => !el.alt).length,
          buttons: document.querySelectorAll('button').length,
        };
      })()`);

      const errors = [];
      const requests = [];
      for (const event of cdp.events) {
        if (event.method === "Runtime.exceptionThrown") {
          errors.push(event.params.exceptionDetails.exception?.description?.split("\n")[0] ?? "exception");
        } else if (event.method === "Runtime.consoleAPICalled" && event.params.type === "error") {
          errors.push(event.params.args.map((arg) => arg.value ?? arg.description ?? arg.type).join(" ").split("\n")[0]);
        } else if (event.method === "Log.entryAdded" && event.params.entry.level === "error") {
          errors.push(event.params.entry.text.split("\n")[0]);
        } else if (event.method === "Network.responseReceived") {
          const { status, url } = event.params.response;
          if (status >= 400 && url.startsWith(BASE)) requests.push(`${status} ${url.replace(BASE, "")}`);
        }
      }

      const entry = {
        name: route.name,
        path: route.path,
        h1: metrics.h1,
        textLength: metrics.textLength,
        horizontalOverflow: metrics.scrollWidth > metrics.innerWidth + 1,
        overflowingNodes: metrics.overflowing,
        errors: [...new Set(errors)].slice(0, 6),
        httpErrors: [...new Set(requests)].slice(0, 6),
        empty: metrics.textLength < (route.minText ?? 120),
      };
      report.push(entry);
      if (entry.errors.length) problems.push(`${route.name}: console ${entry.errors.join(" | ")}`);
      if (entry.httpErrors.length) problems.push(`${route.name}: http ${entry.httpErrors.join(" | ")}`);
      if (entry.horizontalOverflow) problems.push(`${route.name}: horizontal overflow (${entry.overflowingNodes.join(", ") || "unknown"})`);
      if (entry.empty) problems.push(`${route.name}: rendered almost no text (${entry.textLength} chars)`);
    }

    console.log(JSON.stringify({ subject: subject?.name, width: WIDTH, report, problems }, null, 2));
    if (problems.length) {
      console.error(`\nFAILED: ${problems.length} problem(s)`);
      process.exitCode = 1;
    } else {
      console.log(`\nPASS: ${report.length} routes clean`);
    }
  } finally {
    cdp?.close();
    chrome.kill();
    await sleep(300);
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* windows lock */ }
  }
}

await main();
