# Registers AURA to start quietly in the background whenever you sign in to Windows.
# Run once, from PowerShell:   .\scripts\install-autostart.ps1
# Undo with:                   .\scripts\uninstall-autostart.ps1
#
# It only starts the local server (http://127.0.0.1:8000/, reachable from this computer only),
# so the morning brief and reminders keep working. Open the dashboard in your browser when you want it.
# Output is written to <data folder>\logs\server.log.

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) {
    throw "Run 'python run.py' once first, so AURA's virtual environment exists."
}

$action   = New-ScheduledTaskAction -Execute $python -Argument "`"$root\run.py`" serve" -WorkingDirectory $root
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName "AURA" -Action $action -Trigger $trigger -Settings $settings `
    -Description "AURA personal assistant (local only)" -Force | Out-Null

Write-Host "Installed. AURA will start in the background the next time you sign in."
Write-Host "Start it now with:  Start-ScheduledTask -TaskName AURA"
Write-Host "Dashboard:          http://127.0.0.1:8000/"
