<#
.SYNOPSIS
    Remote PC Manager - Windows uninstaller.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\installer\windows\uninstall.ps1
#>

[CmdletBinding()]
param(
    [switch]$RemoveConfig,
    [switch]$RemoveLogs,
    [switch]$RemoveVenv
)

$ErrorActionPreference = 'Continue'
Set-StrictMode -Version Latest

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ConfigDir = Join-Path $env:APPDATA 'RemotePCManager'
$LogDir = Join-Path $env:LOCALAPPDATA 'RemotePCManager'
$TaskName = 'RemotePCManagerAgent'
$StartupScript = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\RemotePCManagerAgent.cmd'

function Write-Title([string]$Text) {
    Write-Host ''
    Write-Host $Text -ForegroundColor Cyan
}

function Write-Info([string]$Text) {
    Write-Host "  $Text"
}

Write-Host ''
Write-Host 'Remote PC Manager - uninstaller' -ForegroundColor Cyan
Write-Host ('=' * 60)

# -- Stop the agent -------------------------------------------------------

Write-Title 'Stopping the agent'
Get-CimInstance Win32_Process -Filter "Name like '%python%'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like '*client.main*' } |
    ForEach-Object {
        Write-Info "Stopping process $($_.ProcessId)"
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
Write-Info 'Agent stopped'

# -- Remove autostart -----------------------------------------------------

Write-Title 'Removing autostart'
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Info "Removed scheduled task $TaskName"
} else {
    Write-Info 'No scheduled task was registered'
}

if (Test-Path $StartupScript) {
    Remove-Item $StartupScript -Force
    Write-Info 'Removed the Startup folder script'
}

# -- Optional cleanup -----------------------------------------------------

Write-Host ''
if (-not $RemoveConfig) {
    $answer = Read-Host 'Delete the configuration, including the bot token and shared secret? [y/N]'
    $RemoveConfig = $answer -match '^[Yy]'
}
if ($RemoveConfig -and (Test-Path $ConfigDir)) {
    Remove-Item $ConfigDir -Recurse -Force
    Write-Info "Removed $ConfigDir"
} else {
    Write-Info "Kept $ConfigDir"
}

if (-not $RemoveLogs) {
    $answer = Read-Host 'Delete the logs and the audit trail? [y/N]'
    $RemoveLogs = $answer -match '^[Yy]'
}
if ($RemoveLogs -and (Test-Path $LogDir)) {
    Remove-Item $LogDir -Recurse -Force
    Write-Info "Removed $LogDir"
} else {
    Write-Info "Kept $LogDir"
}

if (-not $RemoveVenv) {
    $answer = Read-Host 'Delete the virtual environment? [y/N]'
    $RemoveVenv = $answer -match '^[Yy]'
}
$VenvDir = Join-Path $ProjectRoot '.venv'
if ($RemoveVenv -and (Test-Path $VenvDir)) {
    Remove-Item $VenvDir -Recurse -Force
    Write-Info "Removed $VenvDir"
} else {
    Write-Info "Kept $VenvDir"
}

Write-Title 'Uninstalled'
Write-Host @'

  The project files themselves were left alone; delete the folder if you
  no longer want them.

  If you are decommissioning this machine, also remove it from the bot:
      /device_remove device:<name> confirm:True

'@
