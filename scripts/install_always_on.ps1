# Keep the PC server running at all times, whoever is logged in (or nobody).
# Registers the "Fantasy Projections Server" task: at boot, as SYSTEM, runs scripts\serve_always.bat.
# Run once from an elevated (Administrator) PowerShell:
#   powershell -ExecutionPolicy Bypass -File scripts\install_always_on.ps1
# Remove with:  powershell -ExecutionPolicy Bypass -File scripts\install_always_on.ps1 -Uninstall
param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'
$name = 'Fantasy Projections Server'
$repo = Split-Path -Parent $PSScriptRoot

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw 'Run this from an Administrator PowerShell.' }

if ($Uninstall) {
    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Remove-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
    Write-Host "Removed '$name'."
    return
}

# The same Python start.bat uses ("py"), by full path: SYSTEM has no py launcher on its PATH.
$python = (& py -c "import sys; print(sys.executable)").Trim()
if (-not (Test-Path $python)) { throw "Could not find Python via 'py' (got '$python')." }

$bat = Join-Path $repo 'scripts\serve_always.bat'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"`"$bat`" `"$python`"`"" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtStartup
$trigger.Delay = 'PT30S'   # let the network come up first
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'fantasy-projections PC server on port 8000 (scripts\serve_always.bat)' -Force | Out-Null

# Let other devices on the home network reach port 8000 (private networks only).
if (-not (Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol TCP -LocalPort 8000 `
        -Action Allow -Profile Private | Out-Null
}

Write-Host "Registered '$name' (Python: $python)."
Write-Host 'Stop any server you started with start.bat, then: Start-ScheduledTask -TaskName ''Fantasy Projections Server'''
