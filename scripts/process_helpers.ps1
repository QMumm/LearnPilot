# Shared Windows PowerShell 5.1-compatible helpers for local development scripts.

function Get-LearnPilotPythonInfo {
    param([string]$Executable, [string[]]$LauncherArguments = @())
    try {
        # Isolated mode ignores PYTHONPATH and user site customizations. With
        # py.exe, -3.12 must precede Python's own arguments.
        $output = @(& $Executable @LauncherArguments '-I' '-c' 'import json, sys; print(json.dumps({''version'': list(sys.version_info[:3]), ''executable'': sys.executable}))' 2>$null)
        if ($LASTEXITCODE -ne 0) { return $null }
        $info = ($output -join "`n") | ConvertFrom-Json
        if (@($info.version).Count -ne 3 -or -not $info.executable) { return $null }
        [pscustomobject]@{ Executable = [string]$info.executable; Version = [version]($info.version -join '.') }
    } catch { return $null }
}

function Resolve-LearnPilotPython {
    param([string]$PythonExecutable)
    $candidates = @()
    if ($PythonExecutable) {
        # An explicit choice must not silently fall back to another interpreter.
        $candidates += @{ Executable = $PythonExecutable; Arguments = @() }
    } else {
        $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($launcher) { $candidates += @{ Executable = $launcher.Source; Arguments = @('-3.12') } }
        $command = Get-Command python -ErrorAction SilentlyContinue
        if ($command) { $candidates += @{ Executable = $command.Source; Arguments = @() } }
        if ($env:USERPROFILE) {
            $bundled = Join-Path $env:USERPROFILE '.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
            if (Test-Path -LiteralPath $bundled -PathType Leaf) {
                $candidates += @{ Executable = $bundled; Arguments = @() }
            }
        }
    }
    $observed = @()
    foreach ($candidate in $candidates) {
        $info = Get-LearnPilotPythonInfo -Executable $candidate.Executable -LauncherArguments $candidate.Arguments
        if ($info -and $info.Version.Major -eq 3 -and $info.Version.Minor -eq 12) { return $info.Executable }
        $version = if ($info) { $info.Version.ToString() } else { 'not runnable' }
        $observed += "$($candidate.Executable) ($version)"
    }
    $detail = if ($observed.Count) { $observed -join '; ' } else { 'no interpreter found' }
    throw "Python 3.12 is required by the locked dependencies. Checked: $detail. Install Python 3.12 or run scripts/dev.ps1 -PythonExecutable 'C:\Path\Python312\python.exe'. An incompatible existing backend/.venv must first be moved aside; it is never recreated automatically."
}

function Test-LearnPilotVenvCreationRequired {
    param([string]$VenvPath, [switch]$SkipInstall)
    try {
        # Get-Item also sees an existing path entry that cannot be used as a
        # Windows venv. Only a genuinely absent path is safe to create.
        $existing = Get-Item -LiteralPath $VenvPath -Force -ErrorAction Stop
    } catch [System.Management.Automation.ItemNotFoundException] {
        if ($SkipInstall) { throw "Missing virtual environment: $VenvPath. Run without -SkipInstall to create it." }
        return $true
    }
    $python = Join-Path $VenvPath 'Scripts\python.exe'
    if (-not $existing.PSIsContainer -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw "Existing virtual environment at '$VenvPath' is incomplete or not a Windows environment: Scripts/python.exe is not a normal file. Move it aside manually before creating another environment; existing files are preserved."
    }
    return $false
}

function Invoke-LearnPilotNative {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed (exit $LASTEXITCODE): $Executable $($Arguments -join ' ')"
    }
}

function Get-LearnPilotDependencyHash {
    param([string[]]$Files)
    $parts = foreach ($file in $Files) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing dependency file: $file" }
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes(($parts -join "`n"))
    $sha = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Update-LearnPilotDependencies {
    param([string[]]$Files, [string]$Marker, [scriptblock]$Install)
    $expected = Get-LearnPilotDependencyHash -Files $Files
    if (Test-Path -LiteralPath $Marker -PathType Leaf) {
        $installed = Get-Content -LiteralPath $Marker -Raw -ErrorAction SilentlyContinue
        if (-not [string]::IsNullOrWhiteSpace($installed) -and $installed.Trim() -eq $expected) { return }
    }
    # An interrupted or failed install must never leave a success marker.
    Remove-Item -LiteralPath $Marker -Force -ErrorAction SilentlyContinue
    & $Install
    if ((Get-LearnPilotDependencyHash -Files $Files) -ne $expected) {
        throw 'Dependency files changed during installation; run the script again.'
    }
    Set-Content -LiteralPath $Marker -Value $expected -Encoding Ascii
}

function Save-LearnPilotEnvironment {
    param([string[]]$Names)
    $saved = @{}
    foreach ($name in $Names) { $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
    return $saved
}

function Restore-LearnPilotEnvironment {
    param([hashtable]$Saved)
    foreach ($name in $Saved.Keys) { [Environment]::SetEnvironmentVariable($name, $Saved[$name], 'Process') }
}

function Test-LearnPilotPortFree {
    param([int]$Port)
    $listener = New-Object Net.Sockets.TcpListener([Net.IPAddress]::Loopback, $Port)
    try {
        $listener.Server.ExclusiveAddressUse = $true
        $listener.Start()
        return $true
    } catch { return $false }
    finally { $listener.Stop() }
}

function Get-LearnPilotProcessSnapshot {
    # Toolhelp works for local process ancestry even when CIM/WMI is disabled.
    if (-not ('LearnPilot.ProcessSnapshot' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
namespace LearnPilot {
    public static class ProcessSnapshot {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]
        private struct Entry {
            public uint Size, Usage, Id;
            public IntPtr DefaultHeap;
            public uint Module, Threads, ParentId;
            public int Priority;
            public uint Flags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string Name;
        }
        [DllImport("kernel32.dll", SetLastError = true)] private static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint id);
        [DllImport("kernel32.dll", CharSet = CharSet.Auto)] private static extern bool Process32First(IntPtr handle, ref Entry entry);
        [DllImport("kernel32.dll", CharSet = CharSet.Auto)] private static extern bool Process32Next(IntPtr handle, ref Entry entry);
        [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);
        public static Dictionary<int, int> Read() {
            IntPtr handle = CreateToolhelp32Snapshot(2, 0);
            if (handle == new IntPtr(-1)) throw new System.ComponentModel.Win32Exception();
            try {
                var result = new Dictionary<int, int>();
                var entry = new Entry(); entry.Size = (uint)Marshal.SizeOf(typeof(Entry));
                if (Process32First(handle, ref entry)) do { result[(int)entry.Id] = (int)entry.ParentId; }
                while (Process32Next(handle, ref entry));
                return result;
            } finally { CloseHandle(handle); }
        }
    }
}
'@
    }
    foreach ($entry in [LearnPilot.ProcessSnapshot]::Read().GetEnumerator()) {
        try {
            $process = Get-Process -Id $entry.Key -ErrorAction Stop
            [pscustomobject]@{ ProcessId = $entry.Key; ParentProcessId = $entry.Value; CreationDate = $process.StartTime }
        } catch { }
    }
}

function Stop-LearnPilotProcessTree {
    param([System.Diagnostics.Process]$Process, [datetime]$StartedAt)
    if ($null -eq $Process) { return }
    # Use ancestry and creation time, never command-line/name matching across
    # the machine. In particular, another checkout's Vite/Uvicorn stays alive.
    $snapshot = @(Get-LearnPilotProcessSnapshot)
    $root = $snapshot | Where-Object { $_.ProcessId -eq $Process.Id } | Select-Object -First 1
    if ($root -and ([datetime]$root.CreationDate -lt $StartedAt.AddSeconds(-1) -or
        [datetime]$root.CreationDate -gt $StartedAt.AddSeconds(1))) { return }
    $owned = @{}
    $owned[[int]$Process.Id] = $StartedAt
    $children = New-Object 'System.Collections.Generic.List[int]'
    do {
        $added = $false
        foreach ($item in $snapshot) {
            $processId = [int]$item.ProcessId
            $parentId = [int]$item.ParentProcessId
            if (-not $owned.ContainsKey($processId) -and $owned.ContainsKey($parentId) -and
                [datetime]$item.CreationDate -ge $owned[$parentId]) {
                $owned[$processId] = [datetime]$item.CreationDate
                $children.Add($processId)
                $added = $true
            }
        }
    } while ($added)
    # Stop the root first to prevent the reload supervisor from respawning.
    foreach ($processId in @([int]$Process.Id) + @($children)) {
        $current = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($current) {
            try {
                if ([Math]::Abs(($current.StartTime - $owned[$processId]).TotalSeconds) -le 1) {
                    Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
                }
            } catch { }
        }
    }
}

function Assert-LearnPilotTemporaryPath {
    param([string]$Path, [string]$Parent, [string]$Prefix)
    $resolved = [IO.Path]::GetFullPath($Path)
    $resolvedParent = [IO.Path]::GetFullPath($Parent).TrimEnd('\', '/')
    if ([IO.Path]::GetDirectoryName($resolved) -ne $resolvedParent -or
        -not [IO.Path]::GetFileName($resolved).StartsWith($Prefix, [StringComparison]::Ordinal)) {
        throw "Refusing cleanup outside the expected temporary directory: $resolved"
    }
    return $resolved
}
