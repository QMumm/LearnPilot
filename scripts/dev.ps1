# LearnPilot AI - local development launcher (Windows PowerShell 5.1 / PowerShell 7).
# powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
param(
    [ValidateRange(1, 65535)][int]$BackendPort = 8000,
    [ValidateRange(1, 65535)][int]$FrontendPort = 5173,
    # Used to create a missing venv; an existing project venv is always checked first.
    [string]$PythonExecutable,
    [switch]$SkipInstall
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'process_helpers.ps1')
$root = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $root 'backend'
$frontendDir = Join-Path $root 'frontend'
$venvPath = Join-Path $backendDir '.venv'
$python = Join-Path $venvPath 'Scripts\python.exe'

function Write-Step($message) { Write-Host "[LearnPilot] $message" -ForegroundColor Cyan }
function Test-PortFree([int]$port) {
    Test-LearnPilotPortFree $port
}
function Find-FreePort([int]$port) {
    while ($port -le 65535 -and -not (Test-PortFree $port)) { $port++ }
    if ($port -gt 65535) { throw '没有可用端口。' }
    return $port
}

if (Test-LearnPilotVenvCreationRequired -VenvPath $venvPath -SkipInstall:$SkipInstall) {
    Write-Step '创建后端虚拟环境…'
    $bootstrapPath = Resolve-LearnPilotPython -PythonExecutable $PythonExecutable
    Invoke-LearnPilotNative $bootstrapPath @('-m', 'venv', $venvPath)
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw '缺少 backend\.venv，请先创建后端虚拟环境。' }
# Existing environments are preferred and checked before package installation;
# never delete/recreate a user's environment to fix an interpreter mismatch.
Resolve-LearnPilotPython -PythonExecutable $python | Out-Null

if (-not $SkipInstall) {
    $runtimeFiles = @('requirements.in', 'requirements.lock', 'requirements.txt') |
        ForEach-Object { Join-Path $backendDir $_ }
    Update-LearnPilotDependencies -Files $runtimeFiles -Marker (Join-Path $backendDir '.venv\.deps-installed') -Install {
        Write-Step '安装后端锁定依赖…'
        Invoke-LearnPilotNative $python @('-m', 'pip', 'install', '-r', (Join-Path $backendDir 'requirements.txt'), '--disable-pip-version-check')
        Invoke-LearnPilotNative $python @('-m', 'pip', 'check')
    }
    $frontendFiles = @('package.json', 'package-lock.json') | ForEach-Object { Join-Path $frontendDir $_ }
    Update-LearnPilotDependencies -Files $frontendFiles -Marker (Join-Path $frontendDir 'node_modules\.deps-installed') -Install {
        Write-Step '安装前端锁定依赖…'
        Push-Location $frontendDir
        try { Invoke-LearnPilotNative 'npm.cmd' @('ci', '--no-fund', '--no-audit') }
        finally { Pop-Location }
    }
}
if (-not (Test-Path -LiteralPath (Join-Path $frontendDir 'node_modules'))) { throw '缺少 frontend\node_modules，请先 npm ci。' }

$BackendPort = Find-FreePort $BackendPort
$FrontendPort = Find-FreePort $FrontendPort
if ($FrontendPort -eq $BackendPort) { $FrontendPort = Find-FreePort ($FrontendPort + 1) }
$backendUrl = "http://127.0.0.1:$BackendPort"
$frontendUrl = "http://127.0.0.1:$FrontendPort"
# Separate logs let multiple checkouts/runs coexist without truncating files.
$logDir = Join-Path (Join-Path $root 'logs') ('dev-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6))
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$backendOut = Join-Path $logDir 'backend.out.log'
$backendErr = Join-Path $logDir 'backend.err.log'
$frontendOut = Join-Path $logDir 'frontend.out.log'
$frontendErr = Join-Path $logDir 'frontend.err.log'
$savedEnv = Save-LearnPilotEnvironment @('VITE_API_TARGET', 'VITE_PORT')
$backend = $null
$frontend = $null
try {
    $env:VITE_API_TARGET = $backendUrl
    $env:VITE_PORT = "$FrontendPort"
    Write-Step "启动后端 $backendUrl"
    $backend = Start-Process -FilePath $python -WindowStyle Hidden `
        -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$BackendPort", '--reload') `
        -WorkingDirectory $backendDir -PassThru `
        -RedirectStandardOutput $backendOut -RedirectStandardError $backendErr
    $backendStarted = $backend.StartTime
    Write-Step "启动前端 $frontendUrl"
    $frontend = Start-Process -FilePath 'node' -WindowStyle Hidden `
        -ArgumentList @('node_modules/vite/bin/vite.js', '--port', "$FrontendPort", '--host', '127.0.0.1', '--strictPort') `
        -WorkingDirectory $frontendDir -PassThru `
        -RedirectStandardOutput $frontendOut -RedirectStandardError $frontendErr
    $frontendStarted = $frontend.StartTime
    $ready = $false
    for ($index = 0; $index -lt 60; $index++) {
        Start-Sleep -Milliseconds 700
        if ($backend.HasExited -or $frontend.HasExited) { break }
        try {
            $health = Invoke-RestMethod -Uri "$backendUrl/api/health" -TimeoutSec 3
            $page = Invoke-WebRequest -Uri $frontendUrl -UseBasicParsing -TimeoutSec 3
            if ($health.status -eq 'ok' -and $page.StatusCode -eq 200) { $ready = $true; break }
        } catch { }
    }
    if (-not $ready) {
        foreach ($file in @($backendErr, $frontendErr)) {
            if (Test-Path -LiteralPath $file) { Get-Content -LiteralPath $file -Tail 30 }
        }
        throw "服务未能启动，日志：$logDir"
    }
    $mode = if ($health.offline) { '离线模拟' } else { "DeepSeek（$($health.model)）" }
    Write-Host "`n  LearnPilot AI 已启动`n  前端  $frontendUrl`n  后端  $backendUrl`n  文档  $backendUrl/docs`n  模型  $mode`n  日志  $logDir`n"
    Write-Host '  按 Ctrl+C 停止本次启动的前后端进程。' -ForegroundColor DarkGray
    while (-not $backend.HasExited -and -not $frontend.HasExited) { Start-Sleep -Milliseconds 800 }
    throw "服务已退出，日志：$logDir"
} finally {
    Write-Step '正在停止服务…'
    if ($frontend) { Stop-LearnPilotProcessTree $frontend $frontendStarted }
    if ($backend) { Stop-LearnPilotProcessTree $backend $backendStarted }
    Restore-LearnPilotEnvironment $savedEnv
}
