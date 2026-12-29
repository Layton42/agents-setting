param(
    [switch]$DryRun,
    [switch]$NoBackup
)

$ErrorActionPreference = "Stop"
$kitRoot = Split-Path -Parent $PSScriptRoot
$homeDir = $env:USERPROFILE
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"

$mappings = @(
    @{ Src = "gemini\config\AGENTS.md"; Dst = "$homeDir\.gemini\config\AGENTS.md" },
    @{ Src = "gemini\config\rules\core-windows.md"; Dst = "$homeDir\.gemini\config\rules\core-windows.md" },
    @{ Src = "gemini\config\rules\swarm-routing.md"; Dst = "$homeDir\.gemini\config\rules\swarm-routing.md" },
    @{ Src = "gemini\config\rules\visual-verification.md"; Dst = "$homeDir\.gemini\config\rules\visual-verification.md" },
    @{ Src = "claude\CLAUDE.md"; Dst = "$homeDir\.claude\CLAUDE.md" },
    @{ Src = "agents\skills\skill-catalog\SKILL.md"; Dst = "$homeDir\.agents\skills\skill-catalog\SKILL.md" },
    @{ Src = "A2A-COMPACT.md"; Dst = "$homeDir\.agents\docs\A2A-COMPACT.md" }
)

foreach ($m in $mappings) {
    $srcPath = Join-Path $kitRoot $m.Src
    if (-not (Test-Path $srcPath)) {
        Write-Warning "SKIP (missing): $($m.Src)"
        continue
    }
    $dstPath = $m.Dst
    if ($DryRun) {
        Write-Output "[DRY-RUN] $srcPath -> $dstPath"
        continue
    }
    $dstDir = Split-Path -Parent $dstPath
    if (-not (Test-Path $dstDir)) {
        New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
    }
    if ((Test-Path $dstPath) -and (-not $NoBackup)) {
        Copy-Item -Force $dstPath "$dstPath.bak-$stamp"
    }
    Copy-Item -Force $srcPath $dstPath
    Write-Output "[APPLIED] $($m.Src) -> $dstPath"
}
