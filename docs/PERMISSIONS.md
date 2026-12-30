# Oprávnění operačního systému

Některé funkce nelze zapnout z kódu. Operační systém je musíš povolit ručně.
Tento dokument říká přesně co, kde a proč.

---

## macOS

macOS chrání obrazovku, kameru, mikrofon i některé složky systémem TCC
(Transparency, Consent and Control). **Žádný instalátor tato oprávnění
neudělí za tebe** — musíš je odklikat v Nastavení systému.

### Důležité: kterou aplikaci povolit

macOS přiřazuje oprávnění tomu programu, který agenta **spustil**, ne skriptu
samotnému:

| Jak agenta spouštíš | Co se objeví v seznamu oprávnění |
|---|---|
| Ručně z Terminálu | `Terminal` |
| Ručně z iTerm2 | `iTerm` |
| Automaticky přes LaunchAgent | `Python` nebo `python3.12` |
| Z VS Code | `Code` |

Pokud agenta spouštíš ručně i automaticky, povol **obě** položky.

### Nahrávání obrazovky — pro `/screen`

```
Nastavení systému → Soukromí a zabezpečení → Nahrávání obrazovky
```

Bez tohoto oprávnění macOS **nevrátí chybu**. Místo toho vrátí snímek, na
kterém je jen tapeta plochy bez oken. Agent tenhle stav detekuje přes
`CGPreflightScreenCaptureAccess` a místo zbytečného obrázku nahlásí
srozumitelnou chybu.

Po zapnutí přepínače **restartuj agenta**. macOS novou TCC hodnotu načítá až
při startu procesu.

### Kamera — pro `/camera`

```
Nastavení systému → Soukromí a zabezpečení → Kamera
```

Při prvním pokusu o přístup macOS obvykle zobrazí vlastní systémový dialog.
To je dialog **navíc** k lokálnímu potvrzení, které si vyžádá sám agent.

### Mikrofon — pro `/audio`

```
Nastavení systému → Soukromí a zabezpečení → Mikrofon
```

### Plný přístup k disku — volitelné

```
Nastavení systému → Soukromí a zabezpečení → Plný přístup k disku
```

Potřebuješ jen tehdy, pokud chceš přes `/list_files` nebo `/read_file` sahat do
chráněných složek:

- `~/Desktop`, `~/Documents`, `~/Downloads`
- `~/Library/Mail`, `~/Library/Messages`
- iCloud Drive, externí a síťové disky

Bez něj tyhle cesty vrátí `Permission denied`. Pro běžnou práci mimo tyto
složky ho nepotřebuješ a nedoporučuju ho zapínat zbytečně.

### Ověření, že oprávnění platí

```bash
cd ~/Desktop/Remote\ Pc
.venv/bin/python -c "
from client.modules.screen import capture, permission_hint
try:
    data, meta = capture(0, quality=50)
    print(f'OK: {len(data)} bajtů, {meta[\"width\"]}x{meta[\"height\"]}')
except Exception as e:
    print('CHYBA:', e)
    print(permission_hint())
"
```

### Apple Silicon versus Intel

Kód je pro obě architektury stejný. Rozdíl je jen v tom, kterou release
příponu stáhne updater (`macos-arm64` nebo `macos-x64`).

Pokud na Apple Silicon běží Python pod Rosettou 2, agent to pozná a uvede to
ve výstupu `/system`. Funkčně to nevadí, ale nativní `arm64` Python je
rychlejší.

```bash
python3 -c "import platform; print(platform.machine())"
# arm64  = nativní Apple Silicon
# x86_64 = Intel, nebo Rosetta 2 na Apple Silicon
```

---

## Windows 10 a 11

### Snímání obrazovky — pro `/screen`

Windows pro snímání plochy **nevyžaduje žádné zvláštní oprávnění**. Je tu ale
jiné omezení, které je potřeba znát:

> Agent musí běžet v **interaktivní relaci přihlášeného uživatele**.

Windows služba běží v *session 0*, která je od plochy izolovaná a žádná okna
nevidí. Proto instalátor **záměrně nepoužívá Windows Service** pro běžný
provoz, ale úlohu v Plánovači úloh spouštěnou při přihlášení (`ONLOGON`).

Windows Service má smysl jen pro neinteraktivní správní funkce (systémové
informace, procesy, souborové operace) — tam, kde není potřeba vidět plochu.

### Kamera — pro `/camera`

```
Nastavení → Soukromí a zabezpečení → Kamera
→ "Povolit desktopovým aplikacím přístup ke kameře" = Zapnuto
```

### Mikrofon — pro `/audio`

```
Nastavení → Soukromí a zabezpečení → Mikrofon
→ "Povolit desktopovým aplikacím přístup k mikrofonu" = Zapnuto
```

### Windows Defender a SmartScreen

Při prvním spuštění může Defender zobrazit upozornění. Agent je obyčejný
Python skript, ne podepsaný binární soubor, takže SmartScreen nemá čemu
důvěřovat. Pokud používáš agresivní antivirus, přidej výjimku pro složku
projektu.

### UAC a oprávnění

Agent běží s právy přihlášeného uživatele a **nikdy se sám nepovyšuje**.
Příkazy, které potřebují administrátora, selžou s `Access denied` — to je
záměr. Pokud takový příkaz opravdu potřebuješ, spusť celého agenta jako
administrátor, s vědomím, že tím zvyšuješ dopad případného zneužití.

---

## Co tenhle projekt záměrně nedělá

Následující věci v projektu **nejsou** a nebudou:

- Žádné snímání kláves (keylogging).
- Žádný sběr hesel ani čtení správců hesel.
- Žádné skryté nahrávání kamery ani mikrofonu — každý přístup vyžaduje
  lokální potvrzení na cílovém počítači a zobrazí viditelnou indikaci.
- Žádné obcházení TCC, UAC ani jiných bezpečnostních mechanismů.
- Žádné skrývání procesu agenta před uživatelem.

Kamera a mikrofon jsou za `request_consent()` v
[`client/modules/consent.py`](../client/modules/consent.py). Žádná cesta v kódu
k hardwaru nevede bez něj — a je to pokryto testy v
[`tests/test_client/test_consent.py`](../tests/test_client/test_consent.py),
včetně testu, který ověřuje, že se po odmítnutí knihovna kamery vůbec
nenačte.

---

## Řešení problémů

| Problém | Příčina | Řešení |
|---|---|---|
| `/screen` vrátí jen tapetu | Chybí Nahrávání obrazovky | Povol a restartuj agenta |
| `/screen` hlásí chybu oprávnění | Totéž, agent to detekoval | Povol a restartuj agenta |
| `/screen` na Windows je černý | Agent běží jako služba | Použij Plánovač úloh |
| `/camera` hlásí „Could not open camera" | Kameru drží jiná aplikace | Zavři Zoom, Teams, FaceTime |
| `/camera` nebo `/audio` hlásí chybějící podporu | Nejsou doinstalované knihovny | `pip install -r requirements-media.txt` |
| `/list_files` hlásí Permission denied | Chráněná složka na macOS | Povol Plný přístup k disku |
| Dialog souhlasu se neobjeví | Agent běží bez přístupu k ploše | Spusť ho v uživatelské relaci |

Logy najdeš tady:

- macOS: `~/Library/Logs/RemotePCManager/`
- Windows: `%LOCALAPPDATA%\RemotePCManager\logs\`
