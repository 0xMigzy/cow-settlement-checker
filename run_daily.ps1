# Starts Ubuntu, saves new trades and checks them. Task Scheduler runs this file.
# Everything goes to daily.log, which opens in Notepad if something needs attention.

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$log = "daily.log"
$problem = $false

function Write-Log($text) {
    Add-Content $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $text"
}

function Test-Postgres {
    # Asks Postgres once if it is ready. Ubuntu can freeze and never answer, so give up
    # after 20 seconds.
    $check = Start-Process wsl -ArgumentList "-d Ubuntu -- pg_isready -q" -WindowStyle Hidden -PassThru
    $null = $check.Handle  # without this, PowerShell 5.1 doesn't keep the exit code
    if ($check.WaitForExit(20000)) { return $check.ExitCode -eq 0 }
    Stop-Process -Id $check.Id -ErrorAction SilentlyContinue
    return $false
}

function Wait-Postgres {
    # Returns $true as soon as Postgres answers, or $false after about 2 minutes.
    $deadline = (Get-Date).AddMinutes(2)
    while ((Get-Date) -lt $deadline) {
        if (Test-Postgres) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Invoke-Python($file) {
    # Tries 3 times, because the network is often not ready just after the PC wakes up.
    # Running these scripts again is safe: they continue where they stopped.
    for ($try = 1; $try -le 3; $try++) {
        Write-Log "Running $file (try $try of 3)"
        cmd /c ".venv\Scripts\python $file >> $log 2>&1"
        if ($LASTEXITCODE -eq 0) { return }
        if ($LASTEXITCODE -eq 2) { break }  # a trade is failed or unreadable: look at the log
        if ($try -lt 3) { Start-Sleep -Seconds 60 }
    }
    Write-Log "PROBLEM: $file ended with code $LASTEXITCODE"
    $script:problem = $true
}

Write-Log "==== Started"
$ubuntu = $null
try {
    # Ubuntu stops when nothing is using it, so keep a session open until we finish.
    $ubuntu = Start-Process wsl -ArgumentList "-d Ubuntu -- sleep infinity" -WindowStyle Hidden -PassThru
    if (Wait-Postgres) {
        Invoke-Python "save_trades.py"
        Invoke-Python "check_trades.py"
    } else {
        Write-Log "PROBLEM: Postgres did not answer. Ubuntu may be frozen: try restarting the PC"
        $problem = $true
    }
} catch {
    Write-Log "PROBLEM: $_"
    $problem = $true
} finally {
    if ($ubuntu -and -not $ubuntu.HasExited) { Stop-Process -Id $ubuntu.Id }
}

if ($problem) {
    Write-Log "==== Finished with problems"
    Start-Process notepad $log
    exit 1
}
Write-Log "==== Finished"
