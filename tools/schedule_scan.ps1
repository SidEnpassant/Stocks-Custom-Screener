<#
    Registers the evening scan as a Windows scheduled task (spec 13, phase 6).

    Run it from anywhere:  & .\tools\schedule_scan.ps1
    Undo it:               & .\tools\schedule_scan.ps1 -Remove

    Needs no administrator rights: the task runs as you, at your normal privilege.

    Why daily rather than Mon-Fri: NSE holds occasional Saturday sessions (Muhurat
    trading, and the live-system drills). On a day with no session run_scan.bat exits 2
    and changes nothing, so running every day is both simpler and more correct than
    guessing which days trade.

    Why it repeats: NSE publishes the bhavcopy some time after the close, and not at a
    fixed minute. The task tries again every 30 minutes for 3 hours. A run that finds
    no new file downloads nothing and scans nothing, so the retries are nearly free.
#>

[CmdletBinding()]
param(
    [switch] $Remove,
    [string] $At = "19:00",
    [string] $TaskName = "NSE scanner evening scan"
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$batch = Join-Path $root "run_scan.bat"

if ($Remove) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($null -eq $existing) {
        Write-Host "No task named '$TaskName' is registered. Nothing to remove."
        return
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed '$TaskName'. The scanner will no longer run on its own."
    return
}

if (-not (Test-Path $batch)) {
    throw "Cannot find $batch - run this script from inside the project."
}

$action = New-ScheduledTaskAction -Execute $batch -WorkingDirectory $root

# a daily trigger cannot be given a repetition directly on Windows PowerShell 5.1,
# so borrow one from a throwaway single-run trigger
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At $At `
    -RepetitionInterval (New-TimeSpan -Minutes 30) `
    -RepetitionDuration (New-TimeSpan -Hours 3)).Repetition

# the defaults would skip the run on battery and drop a run missed while the laptop
# was off -- both silent, and either one puts a hole in the forward test
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)

$description = "Downloads the day's NSE bhavcopy, stores it, classifies every stock " +
    "and appends the day's high-conviction picks to the forward test. " +
    "Exits 2 when NSE has not published yet, and the task retries."

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Description $description -Force | Out-Null

$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host ""
Write-Host "Registered '$TaskName'"
Write-Host "  runs      $batch"
Write-Host "  every day at $At, retrying every 30 min for 3 hours"
Write-Host "  next run  $($info.NextRunTime)"
Write-Host ""
Write-Host "Test it now:   Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Check on it:   Get-ScheduledTaskInfo -TaskName '$TaskName'"
Write-Host "Remove it:     & .\tools\schedule_scan.ps1 -Remove"
