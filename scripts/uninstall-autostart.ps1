# Removes the AURA autostart task. Your data is not touched.
Stop-ScheduledTask -TaskName "AURA" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "AURA" -Confirm:$false -ErrorAction SilentlyContinue
Write-Host "AURA autostart removed."
