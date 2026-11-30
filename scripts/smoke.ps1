# LearnPilot AI — 端到端冒烟测试
#
#   pwsh -File scripts\smoke.ps1
#
# 在临时数据目录上以「离线模拟」模式启动后端，跑完
# 导入 → 出卷 → 作答 → 判分 → 诊断 → 专项训练 全流程，然后关闭服务。

param(
    [int]$Port = 8123
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$client = Join-Path $PSScriptRoot "smoke_client.py"

if (-not (Test-Path $python)) {
    throw "缺少 backend\.venv，请先运行 scripts\dev.ps1 完成初始化"
}

$temp = Join-Path ([System.IO.Path]::GetTempPath()) ("learnpilot-smoke-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Force -Path $temp | Out-Null
$logOut = Join-Path $temp "backend.out.log"
$logErr = Join-Path $temp "backend.err.log"

$env:LEARNPILOT_DATA_DIR = $temp
$env:LLM_PROVIDER = "mock"
$env:WORKER_THREADS = "0"
$env:DATABASE_URL = "sqlite:///" + (($temp -replace '\\', '/') + "/smoke.db")

Write-Host "[smoke] 临时数据目录 $temp" -ForegroundColor DarkGray
Write-Host "[smoke] 启动后端 :$Port" -ForegroundColor Cyan

$proc = Start-Process -FilePath $python `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$Port") `
    -WorkingDirectory (Join-Path $root "backend") -PassThru -NoNewWindow `
    -RedirectStandardOutput $logOut -RedirectStandardError $logErr

$exit = 1
try {
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 400
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 2
            if ($health.status -eq "ok") { $ready = $true; break }
        } catch { }
        if ($proc.HasExited) { break }
    }

    if (-not $ready) {
        Write-Host "[smoke] 后端未能启动" -ForegroundColor Red
        if (Test-Path $logErr) { Get-Content $logErr -Tail 40 }
        $exit = 1
    } else {
        & $python $client "http://127.0.0.1:$Port"
        $exit = $LASTEXITCODE
    }
} finally {
    Stop-Process -Id $proc.Id -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*uvicorn*app.main:app*--port $Port*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 400
    Remove-Item -Recurse -Force $temp -ErrorAction SilentlyContinue
}

if ($exit -eq 0) {
    Write-Host "[smoke] PASS" -ForegroundColor Green
} else {
    Write-Host "[smoke] FAIL (exit $exit)" -ForegroundColor Red
}
exit $exit
