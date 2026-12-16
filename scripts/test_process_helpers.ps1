# Offline regression checks for the actual functions used by dev.ps1/smoke.ps1.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'process_helpers.ps1')
$testParent = Join-Path (Split-Path -Parent $PSScriptRoot) 'logs'
$testRoot = Join-Path $testParent ('script-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot -Force | Out-Null
function Assert($condition, $message) { if (-not $condition) { throw $message } }
$tree = $null
$unrelated = $null
$nested = $null
$savedEnv = Save-LearnPilotEnvironment @('LEARNPILOT_SCRIPT_TEST')
try {
    $missingVenv = Join-Path $testRoot 'missing-venv'
    Assert (Test-LearnPilotVenvCreationRequired -VenvPath $missingVenv) 'Only an absent venv path may be created.'
    Assert (-not (Test-Path -LiteralPath $missingVenv)) 'Checking an absent venv must not create it.'
    $skipRejected = $false
    try { Test-LearnPilotVenvCreationRequired -VenvPath $missingVenv -SkipInstall | Out-Null }
    catch { $skipRejected = $_.Exception.Message.Contains('-SkipInstall') }
    Assert $skipRejected 'SkipInstall must reject a missing venv without creating it.'
    Assert (-not (Test-Path -LiteralPath $missingVenv)) 'SkipInstall must leave an absent venv absent.'

    $incompleteVenv = Join-Path $testRoot 'incomplete-venv'
    New-Item -ItemType Directory -Path $incompleteVenv | Out-Null
    $sentinel = Join-Path $incompleteVenv 'sentinel.txt'
    Set-Content -LiteralPath $sentinel -Value 'preserve-this-environment' -Encoding Ascii
    foreach ($skip in @($false, $true)) {
        $incompleteRejected = $false
        try { Test-LearnPilotVenvCreationRequired -VenvPath $incompleteVenv -SkipInstall:$skip | Out-Null }
        catch { $incompleteRejected = $_.Exception.Message.Contains('Move it aside manually') }
        Assert $incompleteRejected 'An incomplete existing venv must fail instead of allowing in-place creation.'
        Assert ((Get-Content -LiteralPath $sentinel -Raw).Trim() -eq 'preserve-this-environment') 'An incomplete venv sentinel must remain unchanged.'
        Assert (@(Get-ChildItem -LiteralPath $incompleteVenv -Force).Count -eq 1) 'An incomplete venv must not gain bootstrap files.'
    }
    $directoryInsteadOfPython = Join-Path $incompleteVenv 'Scripts\python.exe'
    New-Item -ItemType Directory -Path $directoryInsteadOfPython -Force | Out-Null
    $directoryRejected = $false
    try { Test-LearnPilotVenvCreationRequired -VenvPath $incompleteVenv | Out-Null }
    catch { $directoryRejected = $_.Exception.Message.Contains('not a normal file') }
    Assert $directoryRejected 'A directory named python.exe must not be treated as an existing interpreter.'
    $fileInsteadOfVenv = Join-Path $testRoot 'file-venv'
    Set-Content -LiteralPath $fileInsteadOfVenv -Value 'preserve-this-file' -Encoding Ascii
    $fileRejected = $false
    try { Test-LearnPilotVenvCreationRequired -VenvPath $fileInsteadOfVenv | Out-Null }
    catch { $fileRejected = $_.Exception.Message.Contains('not a normal file') }
    Assert $fileRejected 'An existing file at the venv path must never be replaced.'
    Assert ((Get-Content -LiteralPath $fileInsteadOfVenv -Raw).Trim() -eq 'preserve-this-file') 'An existing file at the venv path must remain unchanged.'

    # Real child commands exercise interpreter probing without requiring a
    # particular Python installation or touching the project's actual venv.
    $fake312 = Join-Path $testRoot 'python312.cmd'
    $fake311 = Join-Path $testRoot 'python311.cmd'
    $validInfo = @{ version = @(3, 12, 14); executable = $fake312 } | ConvertTo-Json -Compress
    $oldInfo = @{ version = @(3, 11, 5); executable = $fake311 } | ConvertTo-Json -Compress
    Set-Content -LiteralPath $fake312 -Value ("@echo off`r`necho " + $validInfo) -Encoding Ascii
    Set-Content -LiteralPath $fake311 -Value ("@echo off`r`necho " + $oldInfo) -Encoding Ascii
    Assert ((Resolve-LearnPilotPython -PythonExecutable $fake312) -eq $fake312) 'A runnable Python 3.12 must be accepted.'
    $oldRejected = $false
    try { Resolve-LearnPilotPython -PythonExecutable $fake311 | Out-Null }
    catch { $oldRejected = $_.Exception.Message.Contains('3.11.5') -and $_.Exception.Message.Contains('-PythonExecutable') }
    Assert $oldRejected 'Python 3.11 must fail early with its version and an actionable override.'
    $missingRejected = $false
    try { Resolve-LearnPilotPython -PythonExecutable (Join-Path $testRoot 'missing.exe') | Out-Null }
    catch { $missingRejected = $_.Exception.Message.Contains('not runnable') }
    Assert $missingRejected 'A missing explicit Python must not silently use another interpreter.'
    & {
        # Scoped command discovery simulates a common fresh Windows machine:
        # PATH has Python 3.11 while py -3.12 selects an installed 3.12.
        function Get-Command {
            [CmdletBinding()]
            param([string]$Name)
            if ($Name -eq 'py.exe') { return [pscustomobject]@{ Source = $fake312 } }
            if ($Name -eq 'python') { return [pscustomobject]@{ Source = $fake311 } }
        }
        Assert ((Resolve-LearnPilotPython) -eq $fake312) 'Automatic bootstrap must select Python 3.12 rather than PATH Python 3.11.'
    }
    $actualPython = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend\.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $actualPython) {
        Assert (-not (Test-LearnPilotVenvCreationRequired -VenvPath (Split-Path -Parent (Split-Path -Parent $actualPython)))) 'An intact existing venv must be reused.'
        Assert ((Resolve-LearnPilotPython -PythonExecutable $actualPython) -eq $actualPython) 'The current project Python 3.12 environment must remain usable.'
    }

    $inputFile = Join-Path $testRoot 'requirements.lock'
    $marker = Join-Path $testRoot '.installed'
    Set-Content -LiteralPath $inputFile -Value 'first' -Encoding Ascii
    $script:installs = 0
    $install = { $script:installs++ }
    Update-LearnPilotDependencies @($inputFile) $marker $install
    Update-LearnPilotDependencies @($inputFile) $marker $install
    Assert ($script:installs -eq 1) 'Unchanged locks should skip installation.'
    Set-Content -LiteralPath $marker -Value '' -NoNewline
    Update-LearnPilotDependencies @($inputFile) $marker $install
    Assert ($script:installs -eq 2) 'An empty dependency marker must trigger installation instead of crashing.'
    Set-Content -LiteralPath $inputFile -Value 'second' -Encoding Ascii
    Update-LearnPilotDependencies @($inputFile) $marker $install
    Assert ($script:installs -eq 3) 'A changed lock must trigger installation.'
    Set-Content -LiteralPath $inputFile -Value 'third' -Encoding Ascii
    $failed = $false
    try {
        Update-LearnPilotDependencies @($inputFile) $marker {
            Invoke-LearnPilotNative 'powershell.exe' @('-NoProfile', '-Command', 'exit 7')
        }
    } catch { $failed = $true }
    Assert $failed 'A native installation failure must throw.'
    Assert (-not (Test-Path -LiteralPath $marker)) 'A failed installation must not write the success marker.'

    $env:LEARNPILOT_SCRIPT_TEST = 'before'
    $before = Save-LearnPilotEnvironment @('LEARNPILOT_SCRIPT_TEST', 'LEARNPILOT_SCRIPT_TEST_MISSING')
    $env:LEARNPILOT_SCRIPT_TEST = 'changed'
    $env:LEARNPILOT_SCRIPT_TEST_MISSING = 'new'
    Restore-LearnPilotEnvironment $before
    Assert ($env:LEARNPILOT_SCRIPT_TEST -eq 'before') 'Existing environment values must be restored.'
    Assert ($null -eq [Environment]::GetEnvironmentVariable('LEARNPILOT_SCRIPT_TEST_MISSING', 'Process')) 'Absent environment values must be removed.'

    $rejected = $false
    try { Assert-LearnPilotTemporaryPath $testParent $testParent 'script-test-' | Out-Null }
    catch { $rejected = $true }
    Assert $rejected 'Cleanup must reject the parent directory.'
    Assert ((Assert-LearnPilotTemporaryPath $testRoot $testParent 'script-test-') -eq $testRoot) 'Cleanup must accept its exact temporary child.'

    $listener = New-Object Net.Sockets.TcpListener([Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        $port = $listener.LocalEndpoint.Port
        Assert (-not (Test-LearnPilotPortFree $port)) 'An occupied port must be rejected.'
    } finally { $listener.Stop() }
    Assert (Test-LearnPilotPortFree $port) 'A released port must be available.'

    $nestedIdFile = Join-Path $testRoot 'child.id'
    $parentScript = Join-Path $testRoot 'parent.ps1'
    @'
param([string]$ChildIdFile)
$child = Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @('-NoProfile', '-Command', 'Start-Sleep -Seconds 120') -PassThru
Set-Content -LiteralPath $ChildIdFile -Value $child.Id
Start-Sleep -Seconds 120
'@ | Set-Content -LiteralPath $parentScript -Encoding Ascii
    $unrelated = Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @('-NoProfile', '-Command', 'Start-Sleep -Seconds 120') -PassThru
    $tree = Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @('-NoProfile', '-File', ('"' + $parentScript + '"'), ('"' + $nestedIdFile + '"')) -PassThru
    $treeStarted = $tree.StartTime
    $deadline = (Get-Date).AddSeconds(15)
    while (-not (Test-Path -LiteralPath $nestedIdFile) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 100 }
    Assert (Test-Path -LiteralPath $nestedIdFile) 'The child fixture must start.'
    $nested = Get-Process -Id ([int](Get-Content -LiteralPath $nestedIdFile))
    Stop-LearnPilotProcessTree $tree $treeStarted
    Start-Sleep -Milliseconds 300
    Assert ($tree.HasExited) 'Cleanup must stop the owned root.'
    Assert ($nested.HasExited) 'Cleanup must stop its owned descendant.'
    Assert (-not $unrelated.HasExited) 'Cleanup must preserve unrelated processes.'
    Write-Host 'PASS: preserved existing venvs, Python version checks, lock reuse/change, failed install, environment restore, safe cleanup, occupied port and owned process tree.'
} finally {
    foreach ($process in @($tree, $nested, $unrelated)) {
        if ($process -and -not $process.HasExited) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
    }
    Restore-LearnPilotEnvironment $savedEnv
    $cleanupPath = Assert-LearnPilotTemporaryPath $testRoot $testParent 'script-test-'
    Remove-Item -LiteralPath $cleanupPath -Recurse -Force
}
