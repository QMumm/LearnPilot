#!/usr/bin/env node
// Locate elements that stick out past the viewport (or their own box) on one route.
//
//   node scripts/diagnose_layout.mjs --path /exams/<id> [--width 1440]
//
// Prints the offending elements with their box metrics so the CSS fix is obvious.

import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = new Map();
for (let i = 2; i < process.argv.length; i += 2) {
  args.set(process.argv[i].replace(/^--/, ""), process.argv[i + 1]);
}
const BASE = (args.get("base") ?? "http://127.0.0.1:5173").replace(/\/$/, "");
const PATH = args.get("path") ?? "/";
const WIDTH = Number(args.get("width") ?? 1440);
const HEIGHT = Number(args.get("height") ?? 900);
const CHROME = args.get("chrome") ?? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

class Cdp {
  #socket;
  #id = 0;
  #pending = new Map();

  static async connect(wsUrl) {
    const client = new Cdp();
    client.#socket = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => {
      client.#socket.addEventListener("open", resolve, { once: true });
      client.#socket.addEventListener("error", reject, { once: true });
    });
    client.#socket.addEventListener("message", (event) => {
      const payload = JSON.parse(event.data);
      const slot = payload.id && client.#pending.get(payload.id);
      if (!slot) return;
      client.#pending.delete(payload.id);
      payload.error ? slot.reject(new Error(payload.error.message)) : slot.resolve(payload.result);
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
    const result = await this.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? "evaluate failed");
    return result.result.value;
  }

  close() { this.#socket.close(); }
}

const profile = mkdtempSync(join(tmpdir(), "lp-diag-"));
const port = 9600 + Math.floor(Math.random() * 200);
const chrome = spawn(CHROME, [
  "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  "--no-first-run", "--no-default-browser-check", "--disable-gpu",
], { stdio: "ignore" });

let cdp;
try {
  for (let i = 0; i < 100; i += 1) {
    try { if ((await fetch(`http://127.0.0.1:${port}/json/version`)).ok) break; } catch { /* booting */ }
    await sleep(100);
  }
  const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
  cdp = await Cdp.connect(target.webSocketDebuggerUrl);
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false,
  });
  await cdp.send("Page.navigate", { url: `${BASE}${PATH}` });
  await sleep(3000);

  const output = await cdp.evaluate(`(() => {
    const describe = (el) => {
      const cls = typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\\s+/).join('.') : '';
      return el.tagName.toLowerCase() + cls;
    };
    const nodes = [...document.querySelectorAll('body *')];
    const wide = nodes.filter((el) => el.getBoundingClientRect().right > window.innerWidth + 0.5)
      .slice(0, 12)
      .map((el) => {
        const rect = el.getBoundingClientRect();
        return {
          node: describe(el),
          left: Math.round(rect.left), right: Math.round(rect.right),
          width: Math.round(rect.width), scrollWidth: el.scrollWidth, clientWidth: el.clientWidth,
          text: (el.textContent || '').trim().slice(0, 40),
          display: getComputedStyle(el).display,
          minWidth: getComputedStyle(el).minWidth,
        };
      });
    const self = nodes.filter((el) => el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0)
      .slice(0, 12)
      .map((el) => ({
        node: describe(el), scrollWidth: el.scrollWidth, clientWidth: el.clientWidth,
        text: (el.textContent || '').trim().slice(0, 40),
      }));
    return {
      viewport: window.innerWidth,
      documentScrollWidth: document.documentElement.scrollWidth,
      bodyScrollWidth: document.body.scrollWidth,
      pastViewport: wide,
      selfOverflowing: self,
    };
  })()`);

  console.log(JSON.stringify({ path: PATH, width: WIDTH, ...output }, null, 2));
} finally {
  cdp?.close();
  chrome.kill();
  await sleep(200);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* locked */ }
}
