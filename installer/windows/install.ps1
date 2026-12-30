<#
.SYNOPSIS
    Remote PC Manager - Windows installer (Windows 10 and 11, x64).

.DESCRIPTION
    Creates a virtual environment, installs dependencies, runs the
    configuration wizard and registers the agent to start at logon.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\installer\windows\install.ps1
#>

[CmdletBinding()]
param(
    [switch]$SkipMedia,
    [switch]$SkipAutostart
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvPath = Join-Path $ProjectRoot '.venv'
$VenvPython = Join-Path $VenvPath 'Scripts\python.exe'
$MinPythonMinor = 12

function Write-Title([string]$Text) {
    Write-Host ''
    Write-Host $Text -ForegroundColor Cyan
}

function Write-Info([string]$Text) {
    Write-Host "  $Text"
}

function Write-Fail([string]$Text) {
    Write-Host ''
    Write-Host "ERROR: $Text" -ForegroundColor Red
    exit 1
}

Write-Host ''
Write-Host 'Remote PC Manager - Windows installer' -ForegroundColor Cyan
Write-Host ('=' * 60)

# -- Environment checks ---------------------------------------------------

$os = Get-CimInstance Win32_OperatingSystem
Write-Info "Operating system: $($os.Caption) (build $($os.BuildNumber))"

$arch = $env:PROCESSOR_ARCHITECTURE
Write-Info "Architecture: $arch"
if ($arch -ne 'AMD64' -and $arch -ne 'ARM64') {
    Write-Fail "Unsupported architecture: $arch. This build needs x64 or ARM64."
}

# -- Locate Python --------------------------------------------------------

Write-Title 'Locating Python'
$pythonExe = $null

foreach ($candidate in @('python', 'python3', 'py')) {
    $command = Get-Command $candidate -ErrorAction SilentlyContinue
    if (-not $command) { continue }

    try {
        if ($candidate -eq 'py') {
            $versionText = & $candidate -3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>$null
        } else {
            $versionText = & $candidate -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>$null
        }
    } catch {
        continue
    }

    if (-not $versionText) { continue }
    $parts = $versionText.Trim().Split('.')
    if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge $MinPythonMinor) {
        $pythonExe = if ($candidate -eq 'py') { 'py -3' } else { $command.Source }
        Write-Info "Found Python $versionText"
        break
    }
}

if (-not $pythonExe) {
    Write-Fail @"
Python 3.$MinPythonMinor or newer was not found.

Install it from https://www.python.org/downloads/windows/
During installation tick 'Add python.exe to PATH', then run this
installer again in a new PowerShell window.
"@
}

# -- Virtual environment --------------------------------------------------

Write-Title 'Creating the virtual environment'
if (Test-Path $VenvPython) {
    Write-Info "Reusing $VenvPath"
} else {
    if ($pythonExe -eq 'py -3') {
        & py -3 -m venv $VenvPath
    } else {
        & $pythonExe -m venv $VenvPath
    }
    if ($LASTEXITCODE -ne 0) { Write-Fail 'Could not create the virtual environment.' }
    Write-Info "Created $VenvPath"
}

if (-not (Test-Path $VenvPython)) {
    Write-Fail "The virtual environment is missing its interpreter at $VenvPython"
}

& $VenvPython -m pip install --quiet --upgrade pip
Write-Info 'pip upgraded'

Write-Title 'Installing dependencies'
& $VenvPython -m pip install --quiet -r (Join-Path $ProjectRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Write-Fail 'Dependency installation failed.' }
Write-Info 'Core dependencies installed'

if (-not $SkipMedia) {
    Write-Host ''
    $answer = Read-Host 'Install optional camera and microphone support? [y/N]'
    if ($answer -match '^[Yy]') {
        & $VenvPython -m pip install --quiet -r (Join-Path $ProjectRoot 'requirements-media.txt')
        Write-Info 'Camera and microphone support installed'
    } else {
        Write-Info 'Skipped; /camera and /audio will report that support is missing'
    }
}

# -- Configuration --------------------------------------------------------

Write-Title 'Configuration'
Push-Location $ProjectRoot
try {
    & $VenvPython -m installer.setup_wizard
    if ($LASTEXITCODE -ne 0) { Write-Fail 'The configuration wizard did not complete.' }
} finally {
    Pop-Location
}

# -- Permissions notice ---------------------------------------------------

Write-Title 'Windows permissions'
Write-Host @'
  Screenshots need no special permission, but the agent must run in your
  interactive session. A Windows service runs in session 0 and cannot see
  your desktop, which is why this installer registers a Task Scheduler
  entry that runs at logon instead.

  For /camera and /audio, allow desktop apps to use the devices:
      Settings -> Privacy & security -> Camera
      Settings -> Privacy & security -> Microphone

  Windows Defender or SmartScreen may prompt the first time the agent runs.
'@

Write-Title 'Installation complete'
Write-Host @"

  Start the agent now:
      cd "$ProjectRoot"
      .venv\Scripts\python.exe -m client.main

  Autostart control:
      .venv\Scripts\python.exe -m installer.install_agent status
      .venv\Scripts\python.exe -m installer.install_agent uninstall

  Logs:
      %LOCALAPPDATA%\RemotePCManager\logs\

"@
