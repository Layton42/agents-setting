param(
    [Parameter(Mandatory)][string]$Task,
    [Parameter(Mandatory)][string]$Worktree,
    [Parameter(Mandatory)][string]$Owned,
    [string]$Tier = "opus"
)

$ErrorActionPreference = "Stop"

$cosExe = "<COS_MESH_DIR>\.venv\Scripts\cos.exe"
$cfg    = "D:\Orca\orca-tools\cos-guard\cos.json"

# 흔한 티어 별칭을 cos.json 허용값(free, neon, opus, sonnet)으로 자동 보정
$tierMap = @{
    "opus"   = "opus"
    "high"   = "opus"
    "sonnet" = "sonnet"
    "medium" = "sonnet"
    "neon"   = "neon"
    "free"   = "free"
    "low"    = "free"
}
$resolvedTier = $tierMap[$Tier.ToLowerInvariant()]
if (-not $resolvedTier) {
    throw "지원하지 않는 티어입니다: '$Tier' (허용: free, neon, opus, sonnet)"
}

# 스펙은 자동으로 만들지 않는다. spec.md가 없거나 완료 기준·Verification이 비어 있으면 cos가 이유와 경로를 출력하고 거부한다.
& $cosExe --config $cfg open worker --task $Task --worktree $Worktree --owned $Owned --tier $resolvedTier
exit $LASTEXITCODE
