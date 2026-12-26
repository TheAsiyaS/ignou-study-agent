# Runs the daily check at 8 AM. If the laptop was off, Windows runs it when the laptop is on again.
# Use: powershell -ExecutionPolicy Bypass -File scripts\schedule_windows.ps1
# Remove: Unregister-ScheduledTask -TaskName "IGNOU agent"
param([string]$At = "8:00AM")
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Create the .venv first. See docs\SETUP.md." }
$action = New-ScheduledTaskAction -Execute $python -Argument "-m ignou_agent daily" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "IGNOU agent" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Done. The agent will check IGNOU every day at $At."
