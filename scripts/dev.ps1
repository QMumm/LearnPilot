# LearnPilot AI — 本地开发启动脚本
#
#   pwsh -File scripts\dev.ps1                 # 默认 8000 / 5173
#   pwsh -File scripts\dev.ps1 -BackendPort 8001 -FrontendPort 5174
#
# 首次运行会自动创建后端虚拟环境、安装依赖并安装前端 npm 包。

param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $root "backend"
$frontendDir = Join-Path $root "frontend"
$python = Join-Path $backendDir ".venv\Scripts\python.exe"

function Write-Step($message) {
    Write-Host "[LearnPilot] $message" -ForegroundColor Cyan
}

# ── backend environment ──────────────────────────────────────
if (-not (Test-Path $python) -and -not $SkipInstall) {
    Write-Step "创建后端虚拟环境…"
    $bootstrap = Get-Command python -ErrorAction SilentlyContinue
    if ($bootstrap) {
        & python -m venv (Join-Path $backendDir ".venv")
    } else {
        $bundled = "C:\Users\$env:USERNAME\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
        if (-not (Test-Path $bundled)) {
            throw "找不到 Python，请先安装 Python 3.12 或手动创建 backend\.venv"
        }
        & $bundled -m venv (Join-Path $backendDir ".venv")
    }
}

if (-not (Test-Path $python)) {
    throw "缺少 backend\.venv，请先运行: python -m venv backend\.venv"
}

if (-not $SkipInstall) {
    $marker = Join-Path $backendDir ".venv\.deps-installed"
    if (-not (Test-Path $marker)) {
        Write-Step "安装后端依赖（首次较慢）…"
        & $python -m pip install --upgrade pip --disable-pip-version-check -q
        & $python -m pip install -r (Join-Path $backendDir "requirements.txt") --disable-pip-version-check
        New-Item -ItemType File -Force -Path $marker | Out-Null
    }
}

# ── frontend environment ─────────────────────────────────────
if (-not (Test-Path (Join-Path $frontendDir "node_modules")) -and -not $SkipInstall) {
    Write-Step "安装前端依赖（首次较慢）…"
    Push-Location $frontendDir
    & npm install --no-fund --no-audit
    Pop-Location
}

if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    throw "缺少 frontend\node_modules，请先运行: npm install --prefix frontend"
}

# ── ports ────────────────────────────────────────────────────
function Test-PortFree([int]$port) {
    -not (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

while (-not (Test-PortFree $BackendPort)) { $BackendPort++ }
while (-not (Test-PortFree $FrontendPort)) { $FrontendPort++ }

$backendUrl = "http://127.0.0.1:$BackendPort"
$frontendUrl = "http://127.0.0.1:$FrontendPort"

$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$backendOut = Join-Path $logDir "backend.out.log"
$backendErr = Join-Path $logDir "backend.err.log"
$frontendOut = Join-Path $logDir "frontend.out.log"
$frontendErr = Join-Path $logDir "frontend.err.log"

# remove stale logs so tailing is meaningful
foreach ($file in @($backendOut, $backendErr, $frontendOut, $frontendErr)) {
    if (Test-Path $file) { Remove-Item $file -Force }
}

$env:VITE_API_TARGET = $backendUrl
$env:VITE_PORT = "$FrontendPort"

Write-Step "启动后端 $backendUrl"
$backend = Start-Process -FilePath $python `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort", "--reload") `
    -WorkingDirectory $backendDir -PassThru -NoNewWindow `
    -RedirectStandardOutput $backendOut -RedirectStandardError $backendErr

Write-Step "启动前端 $frontendUrl"
$frontend = Start-Process -FilePath "node" `
    -ArgumentList @("node_modules/vite/bin/vite.js", "--port", "$FrontendPort", "--host", "127.0.0.1") `
    -WorkingDirectory $frontendDir -PassThru -NoNewWindow `
    -RedirectStandardOutput $frontendOut -RedirectStandardError $frontendErr

# ── wait for readiness ───────────────────────────────────────
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 700
    try {
        $health = Invoke-RestMethod -Uri "$backendUrl/api/health" -TimeoutSec 3
        if ($health.status -eq "ok") { $ready = $true; break }
    } catch { }
    if ($backend.HasExited) { break }
}
if (-not $ready) {
    Write-Host "后端启动失败，最后 30 行日志：" -ForegroundColor Red
    if (Test-Path $backendErr) { Get-Content $backendErr -Tail 30 }
    if (Test-Path $backendOut) { Get-Content $backendOut -Tail 30 }
    Stop-Process -Id $backend.Id -ErrorAction SilentlyContinue
    Stop-Process -Id $frontend.Id -ErrorAction SilentlyContinue
    exit 1
}

$mode = if ($health.offline) { "离线模拟" } else { "DeepSeek（$($health.model)）" }
Write-Host ""
Write-Host "  LearnPilot AI 已启动" -ForegroundColor Green
Write-Host "  前端  $frontendUrl"
Write-Host "  后端  $backendUrl"
Write-Host "  文档  $backendUrl/docs"
Write-Host "  模型  $mode"
Write-Host "  日志  $logDir"
Write-Host ""
Write-Host "  按 Ctrl+C 停止（会同时结束前后端进程）" -ForegroundColor DarkGray
Write-Host ""

try {
    while (-not $backend.HasExited -and -not $frontend.HasExited) {
        Start-Sleep -Milliseconds 800
    }
} finally {
    Write-Step "正在停止服务…"
    Stop-Process -Id $frontend.Id -ErrorAction SilentlyContinue
    Stop-Process -Id $backend.Id -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name = 'node.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*node_modules/vite/bin/vite.js*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*uvicorn*app.main:app*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
}
