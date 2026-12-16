# LearnPilot AI - isolated real-HTTP smoke test (Windows PowerShell 5.1 / 7).
param([ValidateRange(1, 65535)][int]$Port = 8123)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'process_helpers.ps1')
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root 'backend\.venv\Scripts\python.exe'
$client = Join-Path $PSScriptRoot 'smoke_client.py'
if (-not (Test-Path -LiteralPath $python)) { throw '缺少 backend\.venv，请先初始化开发环境。' }
if (-not (Test-LearnPilotPortFree $Port)) {
    throw "冒烟端口 $Port 已被占用；请使用 -Port 指定空闲端口。"
}
$tempParent = [IO.Path]::GetTempPath()
$temp = Join-Path $tempParent ('learnpilot-smoke-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temp | Out-Null
$logOut = Join-Path $temp 'backend.out.log'
$logErr = Join-Path $temp 'backend.err.log'
$savedEnv = Save-LearnPilotEnvironment @('LEARNPILOT_DATA_DIR', 'LLM_PROVIDER', 'WORKER_THREADS', 'DATABASE_URL', 'PYTHONUTF8')
$proc = $null
$result = 1
try {
    $env:LEARNPILOT_DATA_DIR = $temp
    $env:LLM_PROVIDER = 'mock'
    $env:WORKER_THREADS = '0'
    $env:DATABASE_URL = 'sqlite:///' + (($temp -replace '\\', '/') + '/smoke.db')
    $env:PYTHONUTF8 = '1'
    Write-Host "[smoke] 临时数据目录 $temp" -ForegroundColor DarkGray
    Write-Host "[smoke] 启动后端 :$Port" -ForegroundColor Cyan
    $proc = Start-Process -FilePath $python -WindowStyle Hidden `
        -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$Port") `
        -WorkingDirectory (Join-Path $root 'backend') -PassThru `
        -RedirectStandardOutput $logOut -RedirectStandardError $logErr
    $started = $proc.StartTime
    $ready = $false
    for ($index = 0; $index -lt 60; $index++) {
        Start-Sleep -Milliseconds 400
        if ($proc.HasExited) { break }
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 2
            if ($health.status -eq 'ok') { $ready = $true; break }
        } catch { }
    }
    if (-not $ready) { throw '冒烟后端未能启动。' }
    & $python $client "http://127.0.0.1:$Port"
    $result = $LASTEXITCODE
} catch {
    Write-Host "[smoke] $($_.Exception.Message)" -ForegroundColor Red
    if (Test-Path -LiteralPath $logErr) { Get-Content -LiteralPath $logErr -Tail 40 }
} finally {
    if ($proc) { Stop-LearnPilotProcessTree $proc $started }
    Restore-LearnPilotEnvironment $savedEnv
    if ($result -eq 0) {
        $cleanupPath = Assert-LearnPilotTemporaryPath $temp $tempParent 'learnpilot-smoke-'
        Remove-Item -LiteralPath $cleanupPath -Recurse -Force -ErrorAction SilentlyContinue
    } else { Write-Host "[smoke] 失败日志保留在 $temp" -ForegroundColor DarkGray }
}
if ($result -eq 0) { Write-Host '[smoke] PASS' -ForegroundColor Green }
else { Write-Host "[smoke] FAIL (exit $result)" -ForegroundColor Red }
exit $result
