# Remote PC Manager - jednopříkazová instalace pro Windows (bot + agent na tomto PC).
#
# Tento skript NEOBSAHUJE žádná tajemství. Konfiguraci (s tokenem a klíčem)
# předává volající přes proměnnou $RPC_CONFIG (base64 souboru config.yaml),
# kterou nastaví vložený jednořádkový příkaz. Skript:
#   1) zajistí Python, 2) stáhne a rozbalí aplikaci, 3) zapíše config,
#   4) vytvoří prostředí a nainstaluje závislosti, 5) zaregistruje autostart,
#   6) spustí bota i agenta.
#
# Nespouštěj napřímo; použij celý příkaz, který ti přišel.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

function Say($m) { Write-Host "`n>>> $m" -ForegroundColor Cyan }

Say 'Remote PC Manager - instalace'

if (-not $RPC_CONFIG) {
    throw 'Chybi konfigurace (RPC_CONFIG). Pouzij cely prikaz, ktery ti prisel, ne jen tento skript.'
}

$RELEASE = 'https://github.com/CusAhoj/mc-manager-server/releases/download/v1.0.0/mc-manager-server-1.0.0-windows-x64.zip'
$PYURL = 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe'

function Find-Python {
    foreach ($name in @('py', 'python')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) {
            try {
                $ok = & $cmd.Source -c 'import sys; print(sys.version_info[:2] >= (3,10))' 2>$null
                if ("$ok".Trim() -eq 'True') { return $cmd.Source }
            } catch {}
        }
    }
    $guess = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if (Test-Path $guess) { return $guess }
    return $null
}

# --- 1. Python ---
$python = Find-Python
if (-not $python) {
    Say 'Instaluji Python 3.12 (uzivatelska instalace, bez admina)...'
    $exe = Join-Path $env:TEMP 'rpc-python-3.12.8.exe'
    Invoke-WebRequest -Uri $PYURL -OutFile $exe
    Start-Process -FilePath $exe -Wait -ArgumentList @(
        '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_pip=1', 'Include_launcher=1'
    )
    Remove-Item $exe -ErrorAction SilentlyContinue
    # Obnov PATH v teto relaci, aby sel Python najit hned.
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
    $python = Find-Python
    if (-not $python) {
        throw 'Python se nainstaloval, ale nenasel jsem ho. Zavri terminal, otevri novy a spust prikaz jeste jednou.'
    }
}
Say "Python: $python"

# --- 2. Stazeni a rozbaleni aplikace ---
$appParent = Join-Path $env:LOCALAPPDATA 'RemotePCManager\app'
New-Item -ItemType Directory -Force -Path $appParent | Out-Null
$zip = Join-Path $env:TEMP 'mc-manager-server.zip'
Say 'Stahuji aplikaci...'
Invoke-WebRequest -Uri $RELEASE -OutFile $zip
Get-ChildItem $appParent -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'mc-manager-server-*' } |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $zip -DestinationPath $appParent -Force
Remove-Item $zip -ErrorAction SilentlyContinue
$appDir = (Get-ChildItem $appParent -Directory |
    Where-Object { $_.Name -like 'mc-manager-server-*' } | Select-Object -First 1).FullName
if (-not $appDir) { throw 'Rozbaleni aplikace selhalo.' }
Say "Aplikace: $appDir"

# --- 3. Konfigurace ---
$cfgDir = Join-Path $env:APPDATA 'RemotePCManager'
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
$cfgPath = Join-Path $cfgDir 'config.yaml'
[IO.File]::WriteAllBytes($cfgPath, [Convert]::FromBase64String($RPC_CONFIG))
Say "Konfigurace zapsana: $cfgPath"

# --- 4. Prostredi a zavislosti ---
Say 'Vytvarim prostredi a instaluji zavislosti (chvili to trva)...'
Push-Location $appDir
try {
    & $python -m venv .venv
    $venvPy = Join-Path $appDir '.venv\Scripts\python.exe'
    if (-not (Test-Path $venvPy)) { throw 'Nepodarilo se vytvorit .venv.' }
    & $venvPy -m pip install --upgrade pip --quiet
    & $venvPy -m pip install -r requirements.txt --quiet
    try {
        & $venvPy -m pip install -r requirements-media.txt --quiet
    } catch {
        Write-Host '  (media balicky preskoceny - /camera a /audio nemusi fungovat)' -ForegroundColor Yellow
    }

    # --- 5. Autostart (spusti run_service pri kazdem prihlaseni) ---
    Say 'Registruji spousteni pri prihlaseni...'
    & $venvPy -m installer.install_agent install

    # --- 6. Spustit hned (viditelne okno kvuli dialogum opravneni) ---
    Say 'Spoustim bota i agenta...'
    Start-Process -FilePath $venvPy -ArgumentList '-m', 'run_service' -WorkingDirectory $appDir
} finally {
    Pop-Location
}

Say 'HOTOVO.'
Write-Host 'Az se objevi systemova okna (obrazovka/kamera/mikrofon), klikni Povolit.' -ForegroundColor Green
Write-Host "Pokud rodic jeste nezapnul 'Message Content Intent' a nepozval bota na server," -ForegroundColor Yellow
Write-Host 'bot se pripoji automaticky, jakmile to udela. V Discordu se objevi Dcera-PC.' -ForegroundColor Yellow
