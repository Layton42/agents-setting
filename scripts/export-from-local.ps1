<#
.SYNOPSIS
    Exports live local Orca/Antigravity/Claude configs and tools into this repo,
    anonymizes user home paths, and runs a zero-PII & zero-secret audit.
#>
param(
    [string]$ToolsRoot = "D:\Orca\orca-tools",
    [switch]$DryRun,
    [switch]$AuditOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$homeDir = [Environment]::GetFolderPath("UserProfile")
if (-not $homeDir) { $homeDir = $env:USERPROFILE }
$userName = Split-Path -Leaf $homeDir

function ConvertTo-SanitizedText {
    param([string]$Text)
    $out = $Text
    $escBack = [regex]::Escape($homeDir)
    $escFwd = [regex]::Escape(($homeDir -replace '\\', '/'))
    $out = [regex]::Replace($out, $escBack, '%USERPROFILE%', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    $out = [regex]::Replace($out, $escFwd, '%USERPROFILE%', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    $out = [regex]::Replace($out, '(?i)[a-z]:[\\/]+orca[\\/]+projects[\\/]+[a-z0-9._-]+(?=[\\/]+(?:\.venv|cos\.json))', '<COS_MESH_DIR>')
    $out = [regex]::Replace($out, '(?i)[a-z]:[\\/]+obsidian-[a-z0-9._-]+', '<OBSIDIAN_VAULT_DIR>')
    return $out
}

$copyMap = @(
    @{ Src = (Join-Path $homeDir ".gemini\config\AGENTS.md"); Dst = "orca-setup\gemini\config\AGENTS.md" },
    @{ Src = (Join-Path $homeDir ".gemini\config\rules\core-windows.md"); Dst = "orca-setup\gemini\config\rules\core-windows.md" },
    @{ Src = (Join-Path $homeDir ".gemini\config\rules\swarm-routing.md"); Dst = "orca-setup\gemini\config\rules\swarm-routing.md" },
    @{ Src = (Join-Path $homeDir ".gemini\config\rules\visual-verification.md"); Dst = "orca-setup\gemini\config\rules\visual-verification.md" },
    @{ Src = (Join-Path $homeDir ".claude\CLAUDE.md"); Dst = "orca-setup\claude\CLAUDE.md" },
    @{ Src = (Join-Path $homeDir ".agents\skills\skill-catalog\SKILL.md"); Dst = "orca-setup\agents\skills\skill-catalog\SKILL.md" },
    @{ Src = (Join-Path $homeDir ".agents\docs\orchestration-routing.md"); Dst = "extras\routing\orchestration-routing.md" },
    @{ Src = (Join-Path $homeDir ".agents\docs\orchestration-free-workers.md"); Dst = "extras\routing\orchestration-free-workers.md" },
    @{ Src = (Join-Path $homeDir ".agents\docs\orchestration-paid-workers.md"); Dst = "extras\routing\orchestration-paid-workers.md" },
    @{ Src = (Join-Path $homeDir ".gemini\config\rules\free-worker-routing.md"); Dst = "extras\routing\free-worker-routing.md" },
    @{ Src = (Join-Path $homeDir ".gemini\config\rules\cos-guard-verify.md"); Dst = "extras\cos-guard\cos-guard-verify.md" },
    @{ Src = (Join-Path $ToolsRoot "cos-open-worker.ps1"); Dst = "extras\cos-guard\cos-open-worker.ps1" },
    @{ Src = (Join-Path $ToolsRoot "run-opencode-batch.py"); Dst = "extras\free-worker-batch\run-opencode-batch.py" },
    @{ Src = (Join-Path $ToolsRoot "pack-context.py"); Dst = "extras\free-worker-batch\pack-context.py" },
    @{ Src = (Join-Path $ToolsRoot "report-timeouts.py"); Dst = "extras\free-worker-batch\report-timeouts.py" },
    @{ Src = (Join-Path $ToolsRoot "lint-contract.py"); Dst = "extras\free-worker-batch\lint-contract.py" },
    @{ Src = (Join-Path $ToolsRoot "check-openrouter-quota.ps1"); Dst = "extras\free-worker-batch\check-openrouter-quota.ps1" },
    @{ Src = (Join-Path $ToolsRoot "safe-trash-temp.mjs"); Dst = "extras\temp-cleanup\safe-trash-temp.mjs" },
    @{ Src = (Join-Path $ToolsRoot "purge-expired-temp.ps1"); Dst = "extras\temp-cleanup\purge-expired-temp.ps1" },
    @{ Src = (Join-Path $ToolsRoot "setup-temp-ttl-cleanup.ps1"); Dst = "extras\temp-cleanup\setup-temp-ttl-cleanup.ps1" },
    @{ Src = (Join-Path $ToolsRoot "visual_diff.py"); Dst = "extras\visual\visual_diff.py" }
)

$batchPkgDir = Join-Path $ToolsRoot "orca_batch"
if (Test-Path -LiteralPath $batchPkgDir) {
    foreach ($py in @(Get-ChildItem -LiteralPath $batchPkgDir -Filter "*.py" -File | Sort-Object Name)) {
        $copyMap += @{
            Src = $py.FullName
            Dst = (Join-Path "extras\free-worker-batch\orca_batch" $py.Name)
        }
    }
}

$exportedCount = 0
if (-not $AuditOnly) {
    foreach ($entry in $copyMap) {
        if (-not (Test-Path -LiteralPath $entry.Src)) {
            Write-Warning "SKIP (missing source): $($entry.Src)"
            continue
        }
        $dstPath = Join-Path $repoRoot $entry.Dst
        if ($DryRun) {
            Write-Output "[DRY-RUN] $($entry.Src) -> $($entry.Dst)"
            $exportedCount++
            continue
        }
        $dstDir = Split-Path -Parent $dstPath
        if (-not (Test-Path -LiteralPath $dstDir)) {
            New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
        }
        $raw = Get-Content -LiteralPath $entry.Src -Raw -Encoding UTF8
        $sanitized = ConvertTo-SanitizedText -Text $raw
        $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
        [System.IO.File]::WriteAllText($dstPath, $sanitized, $utf8NoBom)
        $exportedCount++
    }
    Write-Output "[EXPORT] Synced $exportedCount files into $repoRoot (DryRun=$([bool]$DryRun))"
}

# Built-in Zero-PII & Zero-Secret Audit
$piiPatterns = @(
    @{ Name = "user_profile_path"; Regex = '(?i)[a-z]:[\\/]+users[\\/]+(?!<user>|%userprofile%|username|yourname|public|default)[a-z0-9._-]+' },
    @{ Name = "current_username"; Regex = ("(?i)(?<![A-Za-z0-9_])" + [regex]::Escape($userName) + "(?![A-Za-z0-9_])") },
    @{ Name = "private_vault_path"; Regex = '(?i)[a-z]:[\\/]+obsidian-[a-z0-9._-]+' },
    @{ Name = "private_project_path"; Regex = '(?i)[a-z]:[\\/]+orca[\\/]+projects[\\/]+[a-z0-9._-]+' }
)
$secretPatterns = @(
    @{ Name = "google_api_key"; Regex = 'AIza[0-9A-Za-z\-_]{35}' },
    @{ Name = "openai_or_openrouter_key"; Regex = '\bsk-(?:proj-|or-v1-|ant-api\d+-)?[A-Za-z0-9\-_]{20,}' },
    @{ Name = "github_token"; Regex = '\bgh[pousr]_[A-Za-z0-9]{30,}' },
    @{ Name = "aws_access_key"; Regex = '\bAKIA[0-9A-Z]{16}\b' },
    @{ Name = "slack_token"; Regex = '\bxox[baprs]-[0-9A-Za-z\-]{10,}' },
    @{ Name = "private_key"; Regex = '-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----' },
    @{ Name = "groq_key"; Regex = '\bgsk_[A-Za-z0-9_-]{20,}\b' },
    @{ Name = "cerebras_key"; Regex = '\bcsk-[A-Za-z0-9_-]{20,}\b' },
    @{ Name = "nvidia_nim_key"; Regex = '\bnvapi-[A-Za-z0-9_-]{20,}\b' }
)

$skipDirs = @(".git", ".audit", "__pycache__", "node_modules")
$skipFiles = @("HANDOFF.md")
$filesScanned = 0
$hits = @()

foreach ($f in @(Get-ChildItem -LiteralPath $repoRoot -Recurse -File)) {
    $rel = $f.FullName.Substring($repoRoot.Length).TrimStart('\', '/')
    $parts = $rel -split '[\\/]'
    if ($skipDirs -contains $parts[0]) { continue }
    if ($skipFiles -contains $rel) { continue }
    $filesScanned++
    $text = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
    if (-not $text) { continue }

    foreach ($p in $piiPatterns) {
        if ([regex]::IsMatch($text, $p.Regex)) {
            $hits += "PII:$($p.Name):$rel"
        }
    }
    foreach ($s in $secretPatterns) {
        if ([regex]::IsMatch($text, $s.Regex)) {
            $hits += "SECRET:$($s.Name):$rel"
        }
    }
}

Write-Output "[AUDIT] files=$filesScanned hits=$($hits.Count)"
if ($hits.Count -gt 0) {
    foreach ($h in $hits) { Write-Error "AUDIT_FAIL: $h" }
    exit 1
}
Write-Output "[OK] Zero PII and zero secret hits."
