# Creates the scheduled task that runs run_daily.ps1 every 6 hours, or updates it.

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument (
    "-NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File `"$PSScriptRoot\run_daily.ps1`""
)
$triggers = "00:00", "06:00", "12:00", "18:00" | ForEach-Object {
    New-ScheduledTaskTrigger -Daily -At $_
}

$settings = @{
    StartWhenAvailable         = $true         # after a missed time, run as soon as possible
    AllowStartIfOnBatteries    = $true
    DontStopIfGoingOnBatteries = $true
    RunOnlyIfNetworkAvailable  = $true
    MultipleInstances          = "IgnoreNew"   # never run two at once
    ExecutionTimeLimit         = New-TimeSpan -Hours 1
}

# With no user or password given, it runs as you, and only while you are logged in.
Register-ScheduledTask -TaskName "CoW settlement checker" -Action $action -Trigger $triggers `
    -Settings (New-ScheduledTaskSettingsSet @settings) -Force
