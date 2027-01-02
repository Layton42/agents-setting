<#
.SYNOPSIS
    OS-level TTL auto-purge for managed temp quarantine and agent-tmp folders.
.DESCRIPTION
    Permanently deletes items older than -MaxAgeDays (default 7) ONLY inside:
      1) D:\Orca\orca-tools\_trash
      2) %USERPROFILE%\AppData\Local\Temp\agent-tmp
    Never deletes root directories themselves and skips all symlinks / NTFS junctions / reparse points.
#>
param(
    [int]$MaxAgeDays = 7,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($MaxAgeDays -lt 1) {
    throw "MaxAgeDays must be >= 1 (got $MaxAgeDays)."
}

$homeDir = [Environment]::GetFolderPath("UserProfile")
if (-not $homeDir) { $homeDir = $env:USERPROFILE }

$roots = @(
    "D:\Orca\orca-tools\_trash",
    (Join-Path $homeDir "AppData\Local\Temp\agent-tmp")
)
$cutoff = (Get-Date).AddDays(-$MaxAgeDays)
$logPath = "D:\Orca\orca-tools\logs\temp-ttl-purge.jsonl"

function Test-IsReparsePoint {
    param([System.IO.FileSystemInfo]$Item)
    return (($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
}

function Test-ContainsReparseDescendant {
    param([string]$DirPath)
    $queue = [System.Collections.Generic.Queue[string]]::new()
    $queue.Enqueue($DirPath)
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue()
        try {
            $di = [System.IO.DirectoryInfo]::new($cur)
            if (Test-IsReparsePoint $di) { return $true }
            foreach ($entry in $di.EnumerateFileSystemInfos()) {
                if (Test-IsReparsePoint $entry) { return $true }
                if ($entry -is [System.IO.DirectoryInfo]) {
                    $queue.Enqueue($entry.FullName)
                }
            }
        } catch {
            return $true
        }
    }
    return $false
}

function Test-IsTreeExpired {
    param(
        [string]$DirPath,
        [datetime]$Cutoff
    )
    $queue = [System.Collections.Generic.Queue[string]]::new()
    $queue.Enqueue($DirPath)
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue()
        try {
            $di = [System.IO.DirectoryInfo]::new($cur)
            if (Test-IsReparsePoint $di) { return $false }
            if ($di.LastWriteTime -ge $Cutoff) { return $false }
            foreach ($entry in $di.EnumerateFileSystemInfos()) {
                if (Test-IsReparsePoint $entry) { return $false }
                if ($entry.LastWriteTime -ge $Cutoff) { return $false }
                if ($entry -is [System.IO.DirectoryInfo]) {
                    $queue.Enqueue($entry.FullName)
                }
            }
        } catch {
            return $false
        }
    }
    return $true
}

$removed = 0
$skippedReparse = 0
$errors = 0
$details = @()

foreach ($rootPath in $roots) {
    if (-not (Test-Path -LiteralPath $rootPath)) { continue }
    $rootInfo = Get-Item -LiteralPath $rootPath -Force
    if (Test-IsReparsePoint $rootInfo) {
        $skippedReparse++
        continue
    }

    $children = @(Get-ChildItem -LiteralPath $rootPath -Force -ErrorAction SilentlyContinue)
    foreach ($child in $children) {
        if (Test-IsReparsePoint $child) {
            $skippedReparse++
            continue
        }
        if ($child.PSIsContainer) {
            if (Test-ContainsReparseDescendant -DirPath $child.FullName) {
                $skippedReparse++
                continue
            }
            if (-not (Test-IsTreeExpired -DirPath $child.FullName -Cutoff $cutoff)) {
                continue
            }
        } elseif ($child.LastWriteTime -ge $cutoff) {
            continue
        }

        if ($DryRun) {
            $removed++
            $details += $child.FullName
            continue
        }

        try {
            if ($child.PSIsContainer) {
                Remove-Item -LiteralPath $child.FullName -Recurse -Force -ErrorAction Stop
            } else {
                Remove-Item -LiteralPath $child.FullName -Force -ErrorAction Stop
            }
            $removed++
            $details += $child.FullName
        } catch {
            $errors++
        }
    }
}

$summary = [ordered]@{
    ts_iso          = (Get-Date).ToUniversalTime().ToString("o")
    dry_run         = [bool]$DryRun
    max_age_days    = $MaxAgeDays
    removed         = $removed
    skipped_reparse = $skippedReparse
    errors          = $errors
}

if (-not $DryRun) {
    $logDir = Split-Path -Parent $logPath
    if (-not (Test-Path -LiteralPath $logDir)) {
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    }
    ($summary | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding UTF8
}

Write-Output ($summary | ConvertTo-Json -Compress)
