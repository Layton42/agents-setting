param(
    [int]$Threshold = 50
)

$apiKey = $env:LITELLM_OPENROUTER_API_KEY
if (-not $apiKey) {
    Write-Output '{"status":"error","message":"LITELLM_OPENROUTER_API_KEY is not set"}'
    exit 1
}

try {
    $res = Invoke-RestMethod -Uri "https://openrouter.ai/api/v1/key" `
        -Headers @{ Authorization = "Bearer $apiKey" } -TimeoutSec 10

    $usage = if ($null -ne $res.data.usage) { [double]$res.data.usage } else { 0.0 }
    $limitRemaining = if ($null -ne $res.data.limit_remaining) { [double]$res.data.limit_remaining } else { $null }

    $d = $res.data.free_model_daily_requests
    if ($null -eq $d) {
        if ($usage -gt 0) {
            [PSCustomObject]@{
                status         = "paid_usage_detected"
                message        = "free_model_daily_requests field missing"
                key_usage_usd  = $usage
                key_limit_left = $limitRemaining
            } | ConvertTo-Json -Compress
            exit 3
        }
        Write-Output '{"status":"error","message":"free_model_daily_requests field missing"}'
        exit 1
    }

    $remaining = [int]$d.remaining

    $status = if ($usage -gt 0) {
        "paid_usage_detected"
    }
    elseif ($remaining -le $Threshold) {
        "fallback_required"
    }
    else {
        "ok"
    }

    [PSCustomObject]@{
        status         = $status
        limit          = [int]$d.limit
        used           = [int]$d.used
        remaining      = $remaining
        threshold      = $Threshold
        key_usage_usd  = $usage
        key_limit_left = $limitRemaining
    } | ConvertTo-Json -Compress

    if ($usage -gt 0) { exit 3 }
    if ($remaining -le $Threshold) { exit 2 }
    exit 0
}
catch {
    [PSCustomObject]@{
        status  = "error"
        message = $_.Exception.Message
    } | ConvertTo-Json -Compress
    exit 1
}