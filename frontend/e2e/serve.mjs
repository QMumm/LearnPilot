// Starts isolated API/Vite processes in Playwright's setup process. No shell or reload workers.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, openSync, closeSync } from "node:fs";
import { createServer } from "node:net";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export async function startServers() {
  const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  const logs = join(root, "logs");
  mkdirSync(logs, { recursive: true });
  const apiPort = Number(process.env.E2E_BACKEND_PORT ?? 8137);
  const frontendPort = Number(process.env.E2E_FRONTEND_PORT ?? 5187);
  for (const port of [apiPort, frontendPort]) {
    await new Promise((done, reject) => {
      const probe = createServer();
      probe.once("error", reject);
      probe.listen(port, "127.0.0.1", () => probe.close(done));
    });
  }
  const data = mkdtempSync(join(logs, "e2e-data-"));
  const children = [];
  const streams = [];
  const localPython = join(root, "backend", ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  const python = process.env.E2E_PYTHON || (existsSync(localPython) ? localPython : "python");
  let stopped = false;
  async function stop() {
    if (stopped) return;
    stopped = true;
    await Promise.all(children.map(async (child) => {
      if (child.exitCode !== null || !child.pid) return;
      const exited = new Promise((done) => child.once("exit", done));
      child.kill();
      await Promise.race([exited, new Promise((done) => setTimeout(() => { child.kill("SIGKILL"); done(); }, 3000))]);
    }));
    for (const fd of streams) closeSync(fd);
    // Only remove the exact directory created directly inside this checkout's logs.
    rmSync(data, { recursive: true, force: true, maxRetries: 3 });
  }
  function start(command, args, cwd, env, label) {
    const fd = openSync(join(logs, `e2e-${label}.log`), "w");
    streams.push(fd);
    const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, windowsHide: true, stdio: ["ignore", fd, fd] });
    children.push(child);
    return child;
  }
  async function waitFor(url, child) {
    let processError;
    child.once("error", (error) => { processError = error; });
    for (let attempt = 0; attempt < 300; attempt += 1) {
      if (processError) throw processError;
      if (child.exitCode !== null) throw new Error(`E2E server exited (${child.exitCode}); see logs/e2e-*.log`);
      try { if ((await fetch(url)).ok) return; } catch { /* Starting. */ }
      await new Promise((done) => setTimeout(done, 100));
    }
    throw new Error(`E2E server not ready: ${url}; see logs/e2e-*.log`);
  }
  try {
    const backend = start(python, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(apiPort)], join(root, "backend"), {
      LEARNPILOT_DATA_DIR: data,
      DATABASE_URL: `sqlite:///${join(data, "test.db").replaceAll("\\", "/")}`,
      LLM_PROVIDER: "mock", WORKER_THREADS: "0", PYTHONUTF8: "1",
      OCR_ENABLED: process.env.TEST_TESSERACT === "1" ? "true" : "false", OCR_ACCOUNTS: "local",
    }, "backend");
    await waitFor(`http://127.0.0.1:${apiPort}/api/health`, backend);
    if (process.env.E2E_HTTP_SMOKE === "1") {
      const smoke = start(python, [join(root, "scripts/smoke_client.py"), `http://127.0.0.1:${apiPort}`], root, { PYTHONUTF8: "1" }, "http-smoke");
      const result = await new Promise((done, reject) => { smoke.once("exit", done); smoke.once("error", reject); });
      if (result !== 0) throw new Error("HTTP smoke failed; see logs/e2e-http-smoke.log");
    }
    const viteArgs = ["node_modules/vite/bin/vite.js", "--host", "127.0.0.1", "--port", String(frontendPort), "--strictPort"];
    // Explicit opt-in permits this isolated test server alongside a developer's Vite.
    if (process.env.E2E_VITE_BYPASS_LOCK === "1") viteArgs.push("--bypass-lock");
    const frontend = start(process.execPath, viteArgs, join(root, "frontend"), {
      VITE_API_TARGET: `http://127.0.0.1:${apiPort}`,
    }, "frontend");
    await waitFor(`http://127.0.0.1:${frontendPort}/api/health`, frontend);
    return stop;
  } catch (error) {
    await stop();
    throw error;
  }
}
