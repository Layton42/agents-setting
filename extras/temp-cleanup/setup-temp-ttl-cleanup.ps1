<#
.SYNOPSIS
    Idempotently registers the Windows Task Scheduler job for 7-day temp TTL cleanup.
#>
param(
    [string]$TaskName = "OrcaTempTTLCleanup",
    [int]$MaxAgeDays = 7,
    [string]$DailyTime = "04:00",
    [switch]$DryRun,
    [switch]$Unregister
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$purgeScript = "D:\Orca\orca-tools\purge-expired-temp.ps1"
if (-not (Test-Path -LiteralPath $purgeScript)) {
    throw "Required purge script not found: $purgeScript"
}

if ($Unregister) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        if ($DryRun) {
            Write-Output "[DRY-RUN] Would unregister scheduled task: $TaskName"
        } else {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Write-Output "[OK] Unregistered scheduled task: $TaskName"
        }
    } else {
        Write-Output "[OK] Scheduled task not present: $TaskName"
    }
    exit 0
}

$argLine = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$purgeScript`" -MaxAgeDays $MaxAgeDays"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argLine
$triggers = @(
    (New-ScheduledTaskTrigger -Daily -At $DailyTime),
    (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME)
)
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

if ($DryRun) {
    Write-Output "[DRY-RUN] Would register/update scheduled task '$TaskName' -> powershell.exe $argLine (Daily $DailyTime + AtLogOn)"
    exit 0
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $triggers `
    -Settings $settings `
    -Principal $principal `
    -Description "Purges >${MaxAgeDays}-day expired items under D:\Orca\orca-tools\_trash and %USERPROFILE%\AppData\Local\Temp\agent-tmp" `
    -Force | Out-Null

$reg = Get-ScheduledTask -TaskName $TaskName
Write-Output ("[OK] Registered scheduled task '{0}' (State={1}, Daily={2} + AtLogOn)" -f $reg.TaskName, $reg.State, $DailyTime)
