# Remote PC Manager

Vzdálená správa **vlastních** počítačů přes Discord. Jeden bot, libovolný
počet strojů, jeden Discord server.

Podporuje Windows 10/11, macOS na Intelu i Apple Silicon. Bez port
forwardingu, bez veřejné IP, bez VPS.

```
/devices

  [ONLINE]  Main-PC    Windows 11 (build 22631)   v1.0.0
  [ONLINE]  Second-PC  Windows 10 (build 19045)   v1.0.0
  [OFFLINE] MacBook    macOS 15.2                 v1.0.0
```

---

## Obsah

- [Co to umí](#co-to-umí)
- [Jak to funguje](#jak-to-funguje)
- [Instalace krok za krokem](#instalace-krok-za-krokem)
  - [1. Vytvoření Discord bota](#1-vytvoření-discord-bota)
  - [2. Instalace na první počítač](#2-instalace-na-první-počítač)
  - [3. Nastavení Discord serveru](#3-nastavení-discord-serveru)
  - [4. Instalace na druhý počítač](#4-instalace-na-druhý-počítač)
- [Přehled příkazů](#přehled-příkazů)
- [Vzdálený terminál](#vzdálený-terminál)
- [Automatické aktualizace](#automatické-aktualizace)
- [Bezpečnost](#bezpečnost)
- [Oprávnění operačního systému](#oprávnění-operačního-systému)
- [Řešení problémů](#řešení-problémů)
- [Vývoj a testy](#vývoj-a-testy)

---

## Co to umí

**Správa zařízení** — seznam počítačů, stav online/offline, přejmenování,
restart agenta, odebrání, individuální vypnutí.

**Obrazovka** — snímky obrazovky, výběr monitoru u více monitorů.

**Systém** — CPU, RAM, disky, uptime, běžící procesy.

**Terminál** — jednorázové příkazy v PowerShellu nebo zsh s návratem stdout,
stderr, exit kódu a doby běhu. Plus izolované interaktivní relace.

**Soubory** — výpis, čtení, vytváření složek, mazání, přesun, kopírování,
velikost, otevírání aplikací, ukončování aplikací.

**Kamera a mikrofon** — jen s lokálním potvrzením na cílovém počítači
a s viditelnou indikací. Žádné skryté nahrávání.

**Aktualizace** — z GitHub Releases, s ověřením SHA-256, zálohou
a automatickým rollbackem.

---

## Jak to funguje

Bot i agenti se připojují k Discordu a mluví spolu přes jeden **skrytý
textový kanál**. V něm nikdy není čitelný text — jen zašifrované bloky.

```
ty ──/terminal──► Discord ──zašifrovaně──► agent na cílovém PC
                                              │
ty ◄──embed──── Discord ◄──zašifrovaně───────┘
```

Proto nepotřebuješ veřejnou IP ani otevřené porty. Funguje to i za NAT,
na mobilním hotspotu nebo v cizí síti.

**Důležitý důsledek:** token bota musí být na každém spravovaném počítači.
Kdo se dostane k jednomu počítači, dostane se i k tokenu, a tím ke všem
ostatním. Proto tohle používej **jen na vlastní stroje**.

Podrobnosti: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Instalace krok za krokem

### Co budeš potřebovat

- Python 3.12 nebo novější na každém počítači
- Vlastní Discord server, kde jsi správce
- 15 minut

---

### 1. Vytvoření Discord bota

Tohle uděláš **jednou**, výsledek použiješ na všech počítačích.

**1.1** Otevři https://discord.com/developers/applications a klikni
**New Application**. Pojmenuj ji třeba `Remote PC Manager`.

**1.2** V levém menu zvol **Bot**.

**1.3** Klikni **Reset Token** a token si zkopíruj.

> **Token je heslo k tvým počítačům.** Nikam ho neposílej, nedávej do
> chatu, needituj do repozitáře. Vkládat ho budeš jen do průvodce
> instalací, který ho uloží mimo repozitář. Když ti unikne, okamžitě ho
> resetuj na stejném místě.

**1.4** Na téže stránce najdi **Privileged Gateway Intents** a zapni:

```
[x] MESSAGE CONTENT INTENT
```

**Bez tohoto nic nebude fungovat.** Agenti bez něj neuvidí příkazy
v control kanálu. Nezapomeň dole uložit (**Save Changes**).

**1.5** Zkopíruj **Application ID** ze stránky **General Information**.

**1.6** Pozvi bota na server. Do adresy dosaď svoje Application ID:

```
https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&permissions=125968&scope=bot+applications.commands
```

`permissions=125968` znamená: View Channels, Send Messages, Embed Links,
Attach Files, Read Message History, Manage Messages, Manage Channels — tedy
přesně to, co bot potřebuje, a nic navíc.

Chceš-li botovi dát úplně všechna práva, použij `permissions=8`
(Administrator). Nedoporučuju to: bot by pak směl mazat kanály a banovat
lidi na celém serveru, což k ničemu nepotřebuje.

**1.7** Zjisti své Discord User ID:

1. Discord → Nastavení → Pokročilé → zapni **Vývojářský režim**
2. Klikni pravým na své jméno → **Kopírovat ID uživatele**

Je to číslo o zhruba 18 číslicích. Bez něj tě bot nepustí k ničemu.

---

### 2. Instalace na první počítač

Tenhle počítač poběží **bota i agenta**. Může to být tvoje hlavní PC.

#### Stažení

```bash
git clone https://github.com/CusAhoj/mc-manager-server.git
cd mc-manager-server
```

Nebo stáhni archiv z **Releases** a rozbal ho.

#### Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\windows\install.ps1
```

#### macOS

```bash
chmod +x installer/macos/install.sh
./installer/macos/install.sh
```

#### Co se tě průvodce zeptá

| Otázka | Co odpovědět na prvním počítači |
|---|---|
| Co tu poběží? | **3** (bot i agent) |
| Discord bot token | Vlož token z kroku 1.3 |
| Discord user ID | Vlož své ID z kroku 1.7, pak Enter |
| Sdílené tajemství | Nech vygenerovat — **zkopíruj si ho**, budeš ho potřebovat na druhém PC |
| Název počítače | Např. `Main-PC` |
| GitHub repozitář | `CusAhoj/mc-manager-server` |
| Control channel ID | **Přeskoč** — na tomhle stroji se vytvoří automaticky |
| Spouštět při přihlášení? | **ano** |

> Sdílené tajemství je druhý klíč, kterým se šifruje provoz. **Musí být
> identické na všech strojích.** Ulož si ho do správce hesel.

#### Spuštění (bot i agent zároveň)

Na počítači, který hostuje bota i agenta, spusť **jeden** příkaz:

```bash
# macOS / Linux
.venv/bin/python -m run_service

# Windows
.venv\Scripts\python.exe -m run_service
```

`run_service` spustí bota i agenta a oba drží naživu (když některý spadne,
restartuje ho). Totéž spouští i autostart při přihlášení. Mělo by se objevit:

```
2026-12-30 21:04:11 | INFO | bot | Connected as Remote PC Manager#1234
2026-12-30 21:04:11 | INFO | bot | Synced 41 slash commands
2026-12-30 21:04:12 | INFO | bot | Automatic setup complete in server 'Můj server'
```

Nech to běžet.

---

### 3. Nastavení Discord serveru (proběhne samo)

Jakmile bota poprvé spustíš a je pozvaný **v jednom** serveru s právem
Manage Channels, vytvoří si kategorii **Remote PC Manager** a tři kanály
**sám** — nemusíš dělat nic. Jen když je bot ve více serverech, napiš v tom
správném ručně:

```
/setup_server
```

Tak či tak vzniknou tři kanály:

| Kanál | K čemu |
|---|---|
| `#rpc-commands` | tady zadáváš příkazy |
| `#rpc-status` | živý embed se stavem bota a všech počítačů |
| `#rpc-control` | šifrovaný provoz, skrytý všem kromě bota |

Ve výstupu dostaneš **Control channel id** — dlouhé číslo. Zkopíruj si ho,
budeš ho potřebovat na každém agentovi.

V `#rpc-status` se objeví embed, který se sám obnovuje každou minutu:

```
Remote PC Manager
Bot status: Online

Bot version  Devices online  Started
v1.0.0       1/1             před 2 minutami

Devices
[ONLINE]  Main-PC - Windows 11 (build 22631) - v1.0.0
```

#### První spuštění agenta: vynucení oprávnění

Při úplně prvním spuštění agenta se sám spustí průvodce oprávněními. Ten:

1. vyvolá skutečné systémové dialogy (macOS Nahrávání obrazovky, kamera,
   mikrofon),
2. u všeho, co chybí, **otevře přesnou stránku nastavení**,
3. počká, až to povolíš, a hned to znovu ověří,
4. na konci vypíše, co je povolené a co ne.

Můžeš ho spustit i kdykoli ručně:

```bash
.venv/bin/python -m client.firstrun           # celý průvodce
.venv/bin/python -m client.firstrun --check   # jen výpis stavu
.venv/bin/python -m client.firstrun --reset   # spustit znovu při startu
```

> **Co průvodce udělat nemůže:** povolit oprávnění za tebe. macOS TCC
> i Windows privacy settings existují právě proto, aby to žádný program
> nedokázal, a tenhle projekt to obcházet nebude. Průvodce tě ale dovede
> na správné místo na dvě kliknutí a ověří výsledek.

Když agent běží na pozadí jako LaunchAgent (bez terminálu), průvodce
neblokuje start — jen zapíše do logu, co chybí.

#### Hotovo — agent už běží

Protože tenhle počítač spouští bota i agenta přes `run_service`, control
channel se vytvořil sám a agent se k němu připojil. Nic nedoplňuješ.

Ověř v Discordu:

```
/devices
```

Měl bys vidět `Main-PC` jako online. (Control channel id ručně doplňuješ
jen na počítači, kde běží **jen agent** a bot je jinde — viz krok 4.)

---

### 4. Instalace na druhý počítač

Na druhém PC poběží **jen agent**. Bot už běží na prvním.

Postup je stejný jako v kroku 2, ale v průvodci odpovíš jinak:

| Otázka | Co odpovědět na druhém počítači |
|---|---|
| Co tu poběží? | **2** (jen agent) |
| Discord bot token | **Stejný token** jako na prvním PC |
| Sdílené tajemství | Zvol „ne" u generování a **vlož tajemství z prvního PC** |
| Název počítače | Jiný název, např. `Second-PC` |
| Control channel ID | **Vlož ID z kroku 3** |
| Spouštět při přihlášení? | **ano** |

Spusť agenta:

```bash
# Windows
.venv\Scripts\python.exe -m client.main

# macOS
.venv/bin/python -m client.main
```

V Discordu:

```
/devices

  [ONLINE] Main-PC    Windows 11   v1.0.0
  [ONLINE] Second-PC  Windows 10   v1.0.0
```

Hotovo. Třetí, čtvrtý a další počítač přidáš úplně stejně.

#### Kontrolní seznam, když něco nehraje

Na všech počítačích musí sedět:

- [ ] stejný `discord.bot_token`
- [ ] stejný `security.shared_secret`
- [ ] stejný `discord.control_channel_id`
- [ ] **jiný** `device.device_name`
- [ ] **jiný** `device.device_id` (generuje se sám, needituj ho)
- [ ] zapnutý **Message Content Intent** v Developer Portálu

---

## Přehled příkazů

U většiny příkazů je `device:` volitelné — když je online jen jeden
počítač, vybere se sám. Jména zařízení se napovídají.

### Zařízení

| Příkaz | Popis |
|---|---|
| `/devices` | Seznam všech počítačů |
| `/status [device]` | Detailní stav jednoho počítače |
| `/rename device new_name` | Přejmenování |
| `/restart [device]` | Restart agenta |
| `/version [device]` | Verze bota a agentů |
| `/device_enable device enabled` | Zapnutí nebo vypnutí jednoho počítače |
| `/device_remove device confirm` | Odebrání z registru |
| `/killswitch enable` | Okamžité vypnutí veškerého ovládání |
| `/audit [count]` | Posledních N záznamů z audit logu |
| `/help [section]` | Nápověda |

### Obrazovka

| Příkaz | Popis |
|---|---|
| `/screen [device] [monitor] [quality]` | Snímek obrazovky |
| `/screens [device]` | Seznam monitorů |
| `/screen_monitor monitor [device]` | Výchozí monitor pro dané zařízení |

### Systém

| Příkaz | Popis |
|---|---|
| `/system [device]` | Základní informace |
| `/uptime [device]` | Doba běhu systému a agenta |
| `/cpu [device]` | Vytížení procesoru včetně jader |
| `/ram [device]` | Paměť a největší konzumenti |
| `/disk [device]` | Všechny oddíly |
| `/processes [device] [sort_by] [limit] [filter]` | Běžící procesy |

### Soubory a aplikace

| Příkaz | Popis |
|---|---|
| `/list_files [path] [device] [show_hidden]` | Výpis adresáře |
| `/read_file path [device] [max_lines]` | Čtení textového souboru |
| `/create_folder path [device] [parents]` | Vytvoření složky |
| `/delete_file path confirm [device] [recursive]` | Smazání |
| `/move_file source destination [device] [overwrite]` | Přesun |
| `/copy_file source destination [device] [overwrite]` | Kopie |
| `/file_size path [device]` | Velikost souboru nebo složky |
| `/disk_usage [path] [device]` | Využití disku |
| `/open path_or_app [device]` | Otevření aplikace, souboru nebo URL |
| `/close_app name [device] [force]` | Ukončení aplikace |

### Kamera a mikrofon

| Příkaz | Popis |
|---|---|
| `/camera reason [device] [camera_index]` | Snímek — **vyžaduje souhlas na cílovém PC** |
| `/audio reason [device] [duration]` | Nahrávka — **vyžaduje souhlas na cílovém PC** |

### Aktualizace a server

| Příkaz | Popis |
|---|---|
| `/update [device] [install]` | Kontrola a instalace aktualizace |
| `/update_all` | Kontrola všech online počítačů |
| `/setup_server [recreate]` | Vytvoření kanálů |
| `/status_panel` | Obnovení živého panelu |

---

## Vzdálený terminál

### Jednorázový příkaz

```
/terminal device:Main-PC command:"Get-Process | Sort-Object CPU -Descending | Select-Object -First 5"
```

Na Windows se spouští **PowerShell**, na macOS **zsh**. Vrátí se:

- stdout
- stderr
- exit code
- doba provádění
- název zařízení, kde to běželo

Krátký výstup je v embedu, delší než ~1400 znaků přijde jako příloha
`stdout.txt`.

Volitelně `timeout:` (1–300 s, výchozí 60) a `working_dir:`.

### Interaktivní relace

```
/terminal_start device:Main-PC
/terminal_send input:"cd C:\Projects"
/terminal_send input:"git status"
/terminal_stop
```

Relace si drží stav — pracovní adresář i proměnné prostředí přetrvávají
mezi příkazy.

**Relace se nikdy nepletou.** Klíč relace je odvozen z dvojice
uživatel + zařízení, takže dva počítače nikdy nesdílejí jeden shell. Máš-li
otevřeno víc relací, `/terminal_send` si vyžádá `device:`. Přehled dá
`/terminal_sessions`.

Relace se automaticky zavře po 300 s nečinnosti (lze změnit přes
`idle_timeout:`), při pádu shellu nebo když zařízení přejde do offline.

Plná nápověda: `/terminal_help`.

### Blokované příkazy

Agent odmítne hrstku příkazů, které by nenávratně zničily stroj —
rekurzivní mazání kořene disku, formátování, `mkfs`, přepsání blokového
zařízení přes `dd`, fork bomby. Běžné `rm -rf ./build` nebo `rm -rf ~/tmp`
projdou normálně.

Je to **pojistka proti překlepu, ne bezpečnostní hranice** — kdo má sdílené
tajemství, má stejně plnou kontrolu. Vlastní vzory přidáš do
`security.blocked_commands` v konfiguraci.

Stejně tak jsou chráněné cesty před smazáním: kořen disku, domovský adresář,
`/System`, `/usr`, `/etc`, `C:\Windows`, `C:\Users` a další, včetně jejich
variant přes symlinky.

---

## Automatické aktualizace

### Vydání nové verze

```bash
git tag v1.1.0
git push origin v1.1.0
```

GitHub Actions pak samy:

1. spustí testy na Ubuntu, Windows i macOS,
2. sestaví archivy pro `windows-x64`, `macos-x64` a `macos-arm64`,
3. spočítají SHA-256 a vytvoří `manifest.json`,
4. ověří, že se každý archiv rozbalí a zkompiluje,
5. publikují release.

### Aktualizace počítače

```
/update device:Main-PC                 # jen zjistí, co je k dispozici
/update device:Main-PC install:True    # stáhne, ověří a nainstaluje
/update_all                            # zkontroluje všechny online
```

Průběh instalace:

```
stáhni asset → stáhni manifest.json → ověř SHA-256
             → rozbal (ochrana proti zip-slip)
             → ověř obsah payloadu
             → záloha současné verze
             → instalace
             → při jakékoli chybě rollback ze zálohy
             → restart agenta
```

**Bez `manifest.json` se nic nenainstaluje.** Když hash nesedí, archiv se
zahodí. Nic staženého se nikdy nespouští přímo. Drží se poslední 3 zálohy.

---

## Bezpečnost

### Co projekt dělá

- **Allowlist Discord user ID** — bez svého ID neprojdeš. Prázdný allowlist
  znamená, že se bot odmítne spustit.
- **Šifrování** — Fernet (AES-128-CBC + HMAC-SHA256), klíč odvozený
  PBKDF2-HMAC-SHA256 se 480 000 iteracemi.
- **Autentizace zařízení** — HMAC token odvozený z device ID.
- **Ochrana proti přehrání** — zprávy starší 120 s se zahodí.
- **Rate limiting** — výchozí 30 příkazů za minutu na uživatele.
- **Audit log** — každý příkaz se zapíše do `audit.jsonl`: kdo, co, kam,
  kdy, s jakým výsledkem. Nikdy se neukládá obsah výstupu.
- **Redakce logů** — tokeny, hesla a šifrované bloky se v logu nahradí
  zástupným textem.
- **Killswitch** — `/killswitch enable:False` okamžitě odmítne všechno.
- **Tajemství mimo repozitář** — konfigurace je v uživatelském adresáři
  a `config.yaml` je v `.gitignore`.
- **Prostředí bez tajemství** — spouštěné příkazy nedostanou
  `DISCORD_BOT_TOKEN` ani `RPCM_SHARED_SECRET`.

### Co projekt záměrně nedělá

- Žádné snímání kláves.
- Žádný sběr hesel.
- Žádné skryté nahrávání kamery nebo mikrofonu.
- Žádné obcházení oprávnění operačního systému.
- Žádné skrývání procesu agenta.

Kamera i mikrofon jdou vždy přes `request_consent()` — nativní dialog na
cílovém počítači. Bez kliknutí na **Allow** se hardware vůbec nenačte, což
ověřuje test, který po odmítnutí hlídá, že se knihovna kamery ani
nenaimportovala.

### Co si uvědom

**Token bota je na každém počítači.** Kompromitace jednoho stroje znamená
kompromitaci všech. Tohle je nástroj pro **vlastní** počítače.

**Agent může spustit libovolný příkaz** pod účtem, který ho vlastní. Kdo
projde allowlistem, má plnou kontrolu nad daným strojem.

**Nepoužívej to na cizích počítačích.** Sledování lidí bez jejich vědomí je
ve většině zemí trestné.

### Když ti unikne token

1. V Developer Portálu klikni **Reset Token**.
2. Na každém počítači aktualizuj `discord.bot_token`.
3. Restartuj bota i všechny agenty.

Při úniku sdíleného tajemství vygeneruj nové a rozešli ho na všechny stroje
zároveň — stará a nová hodnota spolu nekomunikují.

---

## Oprávnění operačního systému

Některé funkce nelze zapnout z kódu — musíš je povolit ručně.

**macOS:**

| Funkce | Kde povolit |
|---|---|
| `/screen` | Nastavení → Soukromí a zabezpečení → **Nahrávání obrazovky** |
| `/camera` | Nastavení → Soukromí a zabezpečení → **Kamera** |
| `/audio` | Nastavení → Soukromí a zabezpečení → **Mikrofon** |
| Chráněné složky | Nastavení → Soukromí a zabezpečení → **Plný přístup k disku** |

Povol položku pro program, který agenta spouští: `Terminal` při ručním
spuštění, `Python` při běhu jako LaunchAgent. **Po změně restartuj agenta.**

Bez Nahrávání obrazovky macOS nevrátí chybu, ale snímek jen s tapetou. Agent
to pozná a nahlásí srozumitelnou chybu místo zbytečného obrázku.

**Windows:**

Snímky obrazovky nepotřebují zvláštní oprávnění, ale agent musí běžet
v **interaktivní relaci**. Windows služba běží v session 0 a plochu nevidí —
proto instalátor používá Plánovač úloh se spuštěním při přihlášení.

Pro kameru a mikrofon povol v Nastavení → Soukromí a zabezpečení přístup
desktopovým aplikacím.

Vše podrobně: [docs/PERMISSIONS.md](docs/PERMISSIONS.md).

---

## Řešení problémů

### Bot nenaběhne

```
PrivilegedIntentsRequired
```
Zapni **Message Content Intent** v Developer Portálu a ulož.

```
Discord rejected the bot token
```
Token je špatně nebo byl resetován. Projdi znovu krok 1.3.

```
No authorized Discord user IDs configured
```
Prázdný allowlist. Bot se schválně odmítne spustit. Doplň
`discord.authorized_users`.

### Zařízení se neobjeví v `/devices`

1. Běží agent? Zkontroluj log.
2. Má agent správné `control_channel_id`?
3. Má **stejný** token a **stejné** sdílené tajemství jako bot?
4. Vidí bot kanál `#rpc-control`?

```bash
# macOS
tail -f ~/Library/Logs/RemotePCManager/agent.log
```

```powershell
# Windows
Get-Content "$env:LOCALAPPDATA\RemotePCManager\logs\agent.log" -Wait -Tail 50
```

### Zařízení je offline, i když agent běží

Agent posílá heartbeat každých 30 s, offline je po 90 s. Zkontroluj
internet a to, že se agent nezacyklil na chybě v logu.

### `/screen` vrací jen tapetu (macOS)

Chybí Nahrávání obrazovky. Povol a **restartuj agenta**.

### `/screen` je černý (Windows)

Agent běží jako služba v session 0. Použij Plánovač úloh:

```powershell
.venv\Scripts\python.exe -m installer.install_agent install
```

### `/camera` nebo `/audio` hlásí chybějící podporu

```bash
pip install -r requirements-media.txt
```

### Příkaz vyprší

Výchozí timeout je 60 s. Zvyš ho:

```
/terminal device:Main-PC command:"..." timeout:300
```

### Agent se nespouští po restartu

```bash
.venv/bin/python -m installer.install_agent status
.venv/bin/python -m installer.install_agent install
```

Na macOS musí být uživatel přihlášen — LaunchAgent (na rozdíl od
LaunchDaemon) běží v uživatelské relaci. To je záměr: bez ní by agent
neviděl obrazovku.

---

## Vývoj a testy

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt

.venv/bin/python -m pytest -q                      # vše
.venv/bin/python -m pytest tests/test_integration.py -v
.venv/bin/python -m pytest --cov=shared --cov=client --cov=bot --cov=updater

.venv/bin/ruff check .
.venv/bin/ruff format .
```

Testy nikdy nesáhnou na kameru ani mikrofon — `conftest.py` obsahuje
autouse fixture, která souhlas vždy odmítne.

### Sestavení release lokálně

```bash
python build/make_release.py --version 1.0.0 --platform macos-arm64
python build/verify_release.py dist
```

### Struktura

```
bot/        Discord bot: cogs, registry, dispatcher, oprávnění
client/     agent: gateway, handlery, moduly schopností
shared/     protokol, transport, krypto, konfigurace, audit
updater/    GitHub Releases, ověření, záloha, rollback
installer/  průvodce, autostart, instalátory pro Windows a macOS
build/      sestavení a ověření release archivů
tests/      testy jednotek, integrace a bezpečnosti
docs/       architektura a oprávnění
```

---

## Licence

MIT — viz [LICENSE](LICENSE).

Používej na **vlastních** počítačích. Vzdálený přístup k cizímu počítači bez
souhlasu jeho majitele je ve většině zemí trestný čin.
