# Architektura

## Přehled

```
                        ┌──────────────────────────┐
                        │   Discord server (guild) │
                        │                          │
   ty  ── slash ──────► │  #rpc-commands           │
                        │  #rpc-status   (embed)   │
                        │  #rpc-control  (skrytý)  │
                        └────────────┬─────────────┘
                                     │ šifrované zprávy
                 ┌───────────────────┼───────────────────┐
                 │                   │                   │
         ┌───────▼──────┐   ┌────────▼───────┐   ┌───────▼──────┐
         │  Discord bot │   │  Agent Main-PC │   │ Agent MacBook│
         │  (controller)│   │   Windows 11   │   │ macOS arm64  │
         └──────────────┘   └────────────────┘   └──────────────┘
```

## Proč Discord jako přenosová vrstva

Agent i bot se připojují ke gateway Discordu a komunikují přes jeden privátní
textový kanál. Zní to neobvykle, ale pro tenhle případ je to správná volba:

**Co tím získáš**
- Žádné přesměrování portů, žádná veřejná IP, žádný VPS.
- Funguje za NAT, za firewallem, na mobilním hotspotu i v cizí síti.
- Automatické znovupřipojení řeší knihovna discord.py.
- Discord drží TLS, autentizaci i doručování zpráv.

**Co to stojí**
- Token bota musí být na **každém** spravovaném počítači. Kdo získá přístup
  k jednomu počítači, získá token a tím i kontrolu nad ostatními. Proto je
  to vhodné jen pro **vlastní** stroje, ne pro cizí.
- Latence je dána Discordem, typicky 100–400 ms na příkaz.
- Na Discord se spoléháš jako na dostupnost celé služby.

**Alternativa, kterou projekt nepoužívá:** vlastní WebSocket server. Dával by
smysl, kdybys měl VPS s veřejnou adresou. Pro domácí sestavu „hlavní PC +
druhé PC + Mac" by znamenal port forwarding na routeru, což je víc práce
i větší útočná plocha.

## Formát zpráv

V kanálu `#rpc-control` se nikdy neobjeví čitelný text. Každá zpráva má tvar:

```
RPCM1 gAAAAABn4x7...<Fernet ciphertext>
```

Při překročení limitu 2000 znaků Discordu jde payload jako příloha
`payload.rpcm` a tělo zprávy obsahuje jen `RPCM1-FILE`.

Uvnitř je JSON:

```json
{
  "type": "command",
  "device_id": "4f3c...",
  "message_id": "a1b2...",
  "timestamp": 1735574400.0,
  "reply_to": null,
  "payload": {
    "command": "terminal_exec",
    "params": {"command": "Get-Process", "timeout": 60},
    "auth": "9f8e7d..."
  }
}
```

### Vrstvy zabezpečení

| Vrstva | Co dělá |
|---|---|
| Fernet (AES-128-CBC + HMAC-SHA256) | Šifruje a autentizuje obsah |
| PBKDF2-HMAC-SHA256, 480 000 iterací | Odvodí klíč ze sdíleného tajemství |
| TTL 120 sekund | Odmítne přehrání staré zprávy |
| `device_token` = HMAC(secret, device_id) | Ověří, že odpovídá správný stroj |
| Allowlist Discord user ID | Určí, kdo smí vůbec zadávat příkazy |
| Rate limiting | Omezí počet příkazů za minutu |
| Killswitch | Okamžitě vypne veškeré vzdálené ovládání |

Příkaz pro jiný `device_id` agent prostě ignoruje. Odpověď s chybným
`auth` tokenem bot zahodí a požadavek selže.

## Moduly

```
shared/          společné pro bota i agenta
  protocol.py      definice zpráv a příkazů
  transport.py     kódování na drát (inline vs. příloha)
  crypto.py        Fernet, PBKDF2, device tokeny, SHA-256
  config.py        konfigurace mimo repozitář
  rate_limit.py    sliding window a cooldown
  audit.py         append-only JSONL záznam
  logging_setup.py logy s redakcí tajemství
  version.py       porovnávání semver
  platform_utils.py detekce OS, architektury a shellu

bot/             Discord bot
  bot.py           jádro, gateway, status panel
  dispatcher.py    požadavek/odpověď přes kanál
  registry.py      perzistentní seznam zařízení
  sessions.py      mapování uživatel+zařízení → relace
  permissions.py   allowlist, rate limit, killswitch
  formatting.py    embedy a .txt přílohy
  cogs/            jednotlivé skupiny příkazů

client/          agent na spravovaném stroji
  agent.py         gateway, heartbeat, reconnect
  handlers.py      příkaz → modul
  modules/
    sysinfo.py     CPU, RAM, disk, procesy
    screen.py      snímky obrazovky
    terminal.py    spouštění příkazů a relace
    files.py       souborové operace
    consent.py     lokální souhlas a indikace
    media.py       kamera a mikrofon za souhlasem

updater/         aktualizace z GitHub Releases
  github.py        API, stahování, manifest
  installer.py     ověření, záloha, instalace, rollback
```

## Životní cyklus příkazu

```
 1. /terminal device:Main-PC command:"Get-Process"
 2. Bot: allowlist → killswitch → rate limit
 3. Bot zobrazí embed s cílovým zařízením a operací
 4. Bot zašifruje COMMAND a pošle do #rpc-control
 5. Agenti zprávu dešifrují; nesouhlasí-li device_id, ignorují ji
 6. Cílový agent ověří device_token
 7. Agent zkontroluje blocklist destruktivních příkazů
 8. Agent spustí příkaz v PowerShellu nebo zsh s timeoutem
 9. Agent zašifruje COMMAND_RESULT a pošle zpět
10. Bot spáruje odpověď podle reply_to a ověří auth
11. Bot vykreslí výsledek: embed, nebo .txt při delším výstupu
12. Zápis do audit logu
```

## Interaktivní relace

Relace je dlouhoběžící shell proces s bufferovaným výstupem. Klíč relace je
`sha256(user_id:device_id)[:12]`, takže:

- Dva počítače nikdy nesdílejí jeden shell.
- Dva uživatelé mají na stejném počítači oddělené shelly.
- `/terminal_send` bez `device:` funguje jen tehdy, máš-li otevřenou právě
  jednu relaci; jinak si bot vyžádá upřesnění.

Relace se ukončí při nečinnosti (výchozí 300 s), při pádu shellu, při
`/terminal_stop` nebo když zařízení přejde do offline.

## Aktualizace

```
check  →  GitHub API: seznam releases
       →  filtr podle kanálu (stable/beta)
       →  semver porovnání s lokální verzí
       →  výběr assetu podle platform tagu

install→  stáhni asset
       →  stáhni manifest.json
       →  SHA-256 musí sedět, jinak STOP
       →  rozbal (ochrana proti zip-slip a symlink escape)
       →  ověř, že payload obsahuje client/ a shared/
       →  záloha současné verze
       →  nasazení
       →  při chybě rollback ze zálohy
       →  restart agenta
```

Bez `manifest.json` se nic neinstaluje. Nestažený ani neověřený kód se nikdy
nespouští.

## Perzistence

| Co | Kde |
|---|---|
| Konfigurace | `<config dir>/config.yaml` |
| Seznam zařízení (bot) | `<config dir>/devices.json` |
| Zálohy před aktualizací | `<config dir>/backups/` |
| Logy | `<log dir>/agent.log`, `bot.log` |
| Audit | `<log dir>/audit.jsonl` |

`<config dir>`:
- macOS: `~/Library/Application Support/RemotePCManager/`
- Windows: `%APPDATA%\RemotePCManager\`

Nic z toho není v repozitáři a `config.yaml` je v `.gitignore`.
