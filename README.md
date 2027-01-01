# DomainRadar – Proxmox-VE-Installer

Lokaler Radar für neu beobachtete `.de`-Domains. Liest Certificate-Transparency-Logs
aus, ruft die neuen Webseiten ab und ordnet ein, was sie anbieten und wer sie betreibt.
**Vollständig lokal** – keine Cloud, keine Weitergabe, eine SQLite-Datei.

![Vorschaubild der Web-UI von DomainRadar](docs/preview.png)

<details>
<summary>Mobile Ansicht (390 × 844)</summary>

![Mobile Ansicht der Web-UI von DomainRadar](docs/preview-mobile.png)

</details>

> **Was das ist:** eine Beobachtungsdatenbank, kein WHOIS-Ersatz.
> **Was das nicht ist:** ein Verzeichnis aller neuen `.de`-Domains. CT-Logs zeigen
> nur Domains, für die ein TLS-Zertifikat ausgestellt wurde. Geparkte Domains ohne
> HTTPS fehlen. Das Feld heißt deshalb „Zuerst gesehen“, nicht „Registriert“.

---

## Installation (Einzeiler, auf dem Proxmox-Host als root)

```bash
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)"
```

Das Script legt einen unprivilegierten Debian-13-LXC an (Standard: 2 vCPU, 2 GB RAM,
512 MB Swap, 8 GB Disk, DHCP, `onboot: 1`), installiert Python/FastAPI + SQLite +
die gebaute React-Oberfläche, richtet `domainradar-api` und vier systemd-Timer ein,
prüft Service und HTTP und zeigt am Ende URL und Container-ID an.

### Was passiert

| Schritt | Detail |
|---|---|
| CT-ID | automatisch die nächste freie (`pvesh get /cluster/nextid`, überschreibbar via `--id`/`--ctid`) |
| Hostname | `domainradar` |
| Template | Debian 13 (Fallback 12), Architektur-gefiltert, bei Bedarf `pveam download` |
| Ressourcen | 2 vCPU · 2048 MB RAM · 512 MB Swap · 8 GB Disk |
| Features | `unprivileged=1`, `nesting=1,keyctl=1`, `onboot=1` (explizit per `pct set` gesetzt und geprüft), DHCP |
| Storage | automatisch: Thin-Pools (`lvmthin`/`zfs`/`btrfs`) nur mit Reserve (25 % bzw. 5 GB bleiben frei), sonst `dir`/`lvm`; reicht nirgends genug Platz, bricht der Installer vor `pct create` ab |
| Dienste | `domainradar-api` (systemd, `Restart=always`) + 4 Timer (`collect`, `enrich`, `classify`, `changes`) |
| Web-UI | `http://<CT-IP>:8477` |
| Update | `--update` erkennt den Container am Hostnamen und erhält Datenbank, `.env` und API-Token |

Mit **Ollama** (lokales LLM für die Klassifikation) direkt mitinstallieren:

```bash
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" --ollama
```

Das dimensioniert den Container auf 4 vCPU / 8 GB / 24 GB hoch und lädt
`llama3.2:3b` herunter. Ohne `--ollama` läuft die Klassifikation regelbasiert
und über OpenRouter (falls ein Key hinterlegt ist); die Oberfläche bleibt voll nutzbar.

Optionen direkt hinter dem schließenden Anführungszeichen:

```bash
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" -- --id 250 --memory 8192 --cores 4 --ollama --port 8477
```

| Option | Bedeutung |
|---|---|
| `--id <id>` | Container-ID fest vorgeben (Alias: `--ctid`) |
| `--hostname <name>` | Hostname im Container (Default: `domainradar`) |
| `--cores <n>` | vCPU-Kerne (Default: 2) |
| `--memory <mb>` | RAM in MB (Default: 2048) |
| `--swap <mb>` | Swap in MB (Default: 512) |
| `--rootfs <gb>` | Disk in GB (Default: 8) |
| `--storage <name>` | Storage-Pool fest vorgeben (Default: automatische Auswahl mit Reserveprüfung) |
| `--bridge <name>` | Bridge (Default: `vmbr0`) |
| `--ip <cidr\|dhcp>` | Statische IP statt DHCP |
| `--port <n>` | Web-Port (Default: 8477) |
| `--api-token <token>` | Bearer-Token für alle `/api/*`-Requests in die `.env` schreiben (Update-sicher) |
| `--ref <ref>` | Branch/Tag/SHA für Quellcode + Inner-Script (Default `main`; Pinning empfohlen) |
| `--ollama` / `--no-ollama` | Ollama mitinstallieren und hochdimensionieren (Default: nein) |
| `--cron` | Zeitpläne per cron statt systemd-Timern |
| `--update` | vorhandenen Container aktualisieren |
| `--status` | Status, IP und URL anzeigen |
| `--uninstall [--yes]` | Container löschen (Rückfrage, mit `--yes` ohne) |
| `--non-interactive` | keine Abfragen (Defaults + Flags; für Skripte, setzt `--yes` mit) |
| `--debug` | `bash -x`, vollständige Fehlkette inklusive Container-Logs |
| `--help` | Hilfe |

Im Terminal (TTY) fragt der Installer ohne `--non-interactive` der Reihe nach
Container-ID, vCPU-Kerne, RAM, Disk, unprivileged und die optionale statische IP
ab; Enter übernimmt den Wert in Klammern. In Skripten, Pipes oder mit
`--non-interactive` entfallen die Fragen, es gelten Flags und Defaults.

### Umgebungsvariablen

| Variable | Default | Bedeutung |
|---|---|---|
| `CT_CORES` / `CT_MEMORY` / `CT_SWAP` / `CT_ROOTFS` | 2 / 2048 / 512 / 8 | Ressourcen (CLI-Flags haben Vorrang) |
| `UNPRIVILEGED` | `1` | `0` nur, wenn ein Setup zwingend privilegiert braucht |
| `TZ` | `Europe/Berlin` | Zeitzone im Container (wirkt vor Aktivierung der Timer) |
| `DOMAINRADAR_REF` | `main` | Quell-Ref (Branch/Tag/SHA) für Inner-Script + Code |
| `DOMAINRADAR_SHA256` | *(leer)* | erwartete SHA256 des Quell-Tarballs; wenn gesetzt, wird sie geprüft |
| `DOMAINRADAR_API_TOKEN` | *(leer)* | Bearer-Token für die API (wie `--api-token`) |

---

## Produktiv nutzen – Schritt für Schritt

1. **Vorbereiten und sichern.** Auf dem Proxmox-Host `pvesm status` prüfen (genug
   freier Platz inklusive Reserve) und vor Änderungen ein Backup/Snapshot der
   bestehenden Container und der PVE-Konfiguration anlegen. SSH-Zugang als `root`
   muss funktionieren; der Installer nutzt `pct`, `pveam`, `pvesm`, `pvesh`, `wget`,
   `tar` und `sha256sum` vom Host.
2. **Installieren.** Den Einzeiler oben auf dem Host ausführen. Ohne Optionen wird
   die nächste freie CT-ID verwendet. Für reproduzierbare Läufe `--ref v0.2.0`
   (oder einen Commit-SHA) anhängen; für unbeaufsichtigte Läufe `--non-interactive`
   mit expliziten Werten (`--id`, `--storage`, `--rootfs`).
3. **Erreichbarkeit und Zugang.** Am Ende zeigt der Installer `Web-UI:
   http://<CT-IP>:8477`. Standardmäßig ist die API im LAN **ohne Anmeldung**
   erreichbar. Sobald weitere Personen Zugriff haben sollen, mit `--api-token
   <token>` installieren (oder ein Token auf der Einstellungsseite setzen): Dann
   verlangt jeder `/api/*`-Request `Authorization: Bearer <token>`, und die
   Oberfläche sendet den Token aus dem Browser-Tab (`sessionStorage`) mit. Der
   Token steht nur in `/opt/domainradar/.env` (Modus 600).
4. **Netzwerk, Firewall und HTTPS.** Port 8477 nur im LAN erreichbar lassen und
   nicht pauschal ins Internet öffnen. Für HTTPS einen Reverse-Proxy im LAN
   davorsetzen (Caddy/nginx mit interner CA oder Tailscale); das ist zugleich die
   Voraussetzung für Service Worker, Offline-Shell und den vollständigen
   PWA-Install-Prompt (siehe Abschnitt *Offline-Verhalten*).
5. **App konfigurieren.** In der Oberfläche auf **Einstellungen** wechseln:
   Provider-Kaskade (Ollama → OpenRouter), Ollama-URL/Modell, OpenRouter-Key,
   Erfassungslimits, robots.txt, Zielkategorien. Mit **Verbindung testen** prüft
   die App den Endpunkt mit einem echten Minimal-Aufruf. Speichern schreibt in die
   Datenbank; Änderungen greifen beim nächsten Lauf der Timer, ohne Neustart.
6. **Backup und Restore testen.** Backup per `vzdump <CT-ID> --mode snapshot` oder
   Datenbank-Kopie (siehe *Backup*). Einmal testen: `pct exec <CT-ID> --
   sqlite3 /opt/domainradar/data/domainradar.db ".backup '/tmp/dr.db'"`,
   `pct pull <CT-ID> /tmp/dr.db ./domainradar-backup.db`, Datei öffnen/prüfen und
   den Restore-Weg (Datei zurückkopieren, `chown domainradar:domainradar`,
   Service neu starten) dokumentieren.
7. **Aktualisieren.** Denselben Einzeiler mit `-- --update` erneut ausführen. Der
   Installer erkennt den Container am Hostnamen, aktualisiert Code/Units und
   startet die API neu; Datenbank und `.env` (inklusive API-Keys und Token)
   bleiben erhalten. Ein gestoppter Container wird vorher gestartet. Vor
   Updates ein Backup anlegen.
8. **Monitoring und Reboot.** `pct config <CT-ID> | grep onboot` muss `onboot: 1`
   zeigen; `pct exec <CT-ID> -- systemctl is-active domainradar-api` und
   `curl http://<CT-IP>:8477/api/health` prüfen. Nach einem Reboot des Hosts oder
   Containers sind Service, Timer und Datenbank wieder da (Reboot-Nachweis siehe
   *Tests*).
9. **Sicherheit.** Keine Standard-Passwörter: Die App hat kein Login, sondern
   optional einen Bearer-Token. API-Keys werden maskiert an die Oberfläche
   ausgeliefert und stehen nur in der lokalen SQLite-Datei bzw. `.env` (600).
   `.env` nicht in Backups teilen, die ins Internet wandern. Logs enthalten keine
   Secrets. Rechte im Container: Dienst läuft als Systemuser `domainradar`.
10. **Deinstallieren.** `-- --uninstall` fragt nach (mit `--yes` ohne) und löscht
    den Container vollständig. Vorher Datenbank sichern; die Daten sind danach weg.
    Anschließend `pvesm status` prüfen.
11. **Rechtliches.** Betrieb, Datenschutz und Lizenz siehe Abschnitt *Rechtliches*.

---

## Bedienung

**Radar** ist die Beobachtungsdatenbank mit zwei Ansichten:

- **Markt** – alle beobachteten Domains, nach Kategorie, Zeitraum (Chips
  24 h / 7 Tage / 30 Tage / alle), Suchbegriff und Sortierung filterbar.
- **Leads** – nur Domains mit erkennbarem Produkt und Betreiber, inklusive
  Firmenname, Rechtsform und einem erklärbaren Score:

```
score = 0,35 · eigenes Produkt
      + 0,25 · Konfidenz
      + 0,20 · Impressum vorhanden
      + 0,10 · Seite in 30 Tagen aktiv
      + 0,10 · Zielkategorie
```

**Adresse direkt prüfen** nimmt jede `.de`-Adresse an, legt sie bei Bedarf in der
Datenbank an und startet Abruf und Einordnung im Hintergrund (`POST /api/check`).
**Jetzt abrufen** startet die komplette Pipeline (`collect → enrich → classify →
changes`) im Hintergrund; der Fortschritt erscheint über `GET /api/runs`.

**Detailansicht** öffnet sich per Klick auf eine Domain oder den Domainnamen:
Titel, Beschreibung, Einordnung, Betreiber, HTTP-Status, Sprache und Änderungen.
Schließen per `Esc`, Klick außerhalb oder X-Button.

Exporte und Feed:

- `GET /export/leads.csv` – Leads als CSV (Semikolon, Formelschutz, mit Score)
- `GET /export/leads.json` – Leads als JSON
- `GET /feed.xml` – RSS-Feed der zuletzt beobachteten Domains mit Titel

Die Einstellungsseite erreicht man über den Reiter **Einstellungen**
(`/settings`), die Leads-Ansicht per Deep-Link `/?view=leads`. Beide Zustände
bleiben beim Zurück/Vor-Navigieren erhalten.

---

## Offline-Verhalten

DomainRadar ist eine **Online-only-Anwendung**: Die Daten kommen live aus der
SQLite-Datenbank auf dem Server. Es gibt keine Offline-Datenhaltung und keine
Fake-Daten.

- **Mit Service Worker** (Production-Build, Secure Context: HTTPS oder
  `http://localhost`): App-Shell, Icons und die gehashten Vite-Bundles werden
  vorcacht. Fällt das Netz aus und die Seite wird neu geladen, erscheint die
  Oberfläche mit einem deutlichen Offline-Banner („Keine Verbindung zum Server
  …“) und einer verständlichen Fehlermeldung statt einer weißen Seite. Sobald
  die Verbindung zurück ist, lädt die Oberfläche automatisch nach.
  `/api/*`, `/export/*` und `/feed.xml` werden **nie** gecacht; `sw.js`,
  `manifest.webmanifest` und `index.html` werden mit `Cache-Control: no-cache`
  ausgeliefert.
- **Im LAN-Modus** (`http://<CT-IP>:8477`) ist der Kontext kein Secure Context:
  Chrome/Safari registrieren dort keinen Service Worker. Manifest, Icons,
  Favicon und der iOS-Web-Clip („Zum Home-Bildschirm“) funktionieren trotzdem;
  offline zeigt der Browser dann seine eigene Fehlerseite. Für Offline-Shell und
  den vollständigen Install-Prompt über HTTPS einen Reverse-Proxy mit interner CA
  oder Tailscale davorsetzen und die App darüber aufrufen.
- **Testen**: per SSH-Tunnel `ssh -N -L 8478:<CT-IP>:8477 root@10.120.1.11`, dann
  `http://localhost:8478` öffnen. Im Playwright-Check wird online geladen, auf
  Service-Worker-Bereitschaft gewartet, offline geschaltet, neu geladen (Shell +
  Banner + Fehlermeldung müssen erscheinen) und wieder online geschaltet
  (Daten laden erneut). Cache-Inspektion bestätigt, dass keine API-Antworten im
  Cache liegen.

PWA-Bausteine: Manifest `/manifest.webmanifest` (`display: standalone`,
`theme_color`/`background_color` `#0f1115`), Icons 192/512/maskable 512,
`apple-touch-icon` 180, Favicon SVG + 32 px, Apple-Metas, `viewport-fit=cover`.

---

## Verwaltung

```bash
# Status
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" -- --status

# Aktualisieren
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" -- --update

# Deinstallieren (fragt nach)
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" -- --uninstall

# Deinstallieren ohne Rückfrage
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" -- --uninstall --yes

# Voller Fehlersuche-Modus
bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)" -- --debug
```

Der Installer gibt bei Fehlern die vollständige Fehlerkette aus: Exit-Code,
Zeile, Befehl, Funktionskette, die letzten Logzeilen aus
`/tmp/domainradar-install.log` sowie Container-Logs (Setup-Log,
`systemctl status domainradar-api`, letzte Journal-Zeilen). Mit `--debug`
zusätzlich `bash -x`.

---

## Konfiguration

### Einstellungsseite (empfohlen)

In der Oberfläche oben auf **Einstellungen**. 15 Felder in drei Gruppen:

| Gruppe | Inhalt |
|---|---|
| **LLM** | Provider-Kaskade, Eskalationsschwelle, Ollama-URL + Modell, OpenRouter-URL + Modell + API-Key |
| **Erfassung** | Zertifikate pro Lauf, Backfill-Einträge, Domains pro Durchgang, HTTP-Timeout, robots.txt beachten, Domains pro LLM-Aufruf |
| **Auswertung** | Zielkategorien für Leads, Domains pro Änderungslauf |

Zwei Knöpfe **Verbindung testen** (bei Ollama und OpenRouter) bauen einen echten
Minimal-Aufruf und unterscheiden vier Fälle:

| Antwort | Bedeutung |
|---|---|
| „Verbindung steht – Antwort: OK“ | Endpunkt und Modell passen |
| „HTTP 404 Not Found (Modellname prüfen)“ | Endpunkt richtig, Modell nicht vorhanden |
| „HTTP 401 Unauthorized (API-Key falsch …)“ | Key falsch oder abgelaufen |
| „Nicht erreichbar (URLError …)“ | Endpunkt läuft nicht |

Speichern schreibt in die Datenbank. Die Zeitpläne sind `oneshot`-Einheiten und
starten für jeden Lauf neu – **Änderungen greifen ohne Neustart** beim nächsten Lauf.
Ein leer gelassenes Secret-Feld lässt den gespeicherten Key unverändert.

### Datei-Konfiguration

Alternativ `/opt/domainradar/.env` (Modus 600). **Achtung Rangfolge:** Werte aus
der Oberfläche überschreiben die Datei. Wer die Datei ändert und trotzdem alte
Werte sieht, hat in der Oberfläche gespeichert.

| Variable | Default | Bedeutung |
|---|---|---|
| `DOMAINRADAR_DB` | `/opt/domainradar/data/domainradar.db` | Datenbank |
| `DOMAINRADAR_PORT` | `8477` | Web-Port |
| `DOMAINRADAR_HOST` | `0.0.0.0` (vom Installer gesetzt; Code-Default `127.0.0.1`) | Bind-Adresse |
| `DOMAINRADAR_API_TOKEN` | *(leer)* | Bearer-Token für alle `/api/*`-Requests; leer = offen im LAN |
| `LLM_CHAIN` | `ollama,openrouter` | Provider-Reihenfolge |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434/v1` | lokales LLM |
| `OLLAMA_MODEL` | `llama3.2:3b` | Modell für Stufe 1 |
| `OPENROUTER_MODEL` | `deepseek/deepseek-chat` | Modell für Stufe 2 |
| `OPENROUTER_API_KEY` | *(leer)* | Key für Stufe 2 |

**LLM-Kaskade:** Erst Ollama (gratis, lokal). Nur wenn die Konfidenz unter
`llm_escalate_below` (Default 0,75) liegt, wird nach OpenRouter eskaliert.
Ohne Key und ohne Ollama läuft eine regelbasierte Klassifikation weiter – die
App bricht nie ab.

### Wo liegt was?

| Pfad (im CT) | Inhalt |
|---|---|
| `/opt/domainradar/` | Anwendungscode, venv, `.env` |
| `/opt/domainradar/data/domainradar.db` | Datenbank (Backup = diese Datei) |
| `/opt/domainradar/web/dist/` | gebaute Oberfläche (React + PWA-Dateien) |
| `/etc/systemd/system/domainradar-*.timer` | Zeitpläne |
| `/var/log/domainradar-setup.log` | Installationslog |

### Zeitpläne

| Timer | Intervall | Zweck |
|---|---|---|
| `domainradar-collect.timer` | alle 5 min | CT-Logs lesen |
| `domainradar-enrich.timer` | alle 10 min | Webseiten abrufen |
| `domainradar-classify.timer` | täglich 03:00 | Einordnen |
| `domainradar-changes.timer` | montags 05:00 | Änderungsreport |

Alle mit `Persistent=true`, verpasste Läufe werden nachgeholt; alle Oneshots mit
`TimeoutStartSec=infinity`.

---

## Update, Backup, Deinstallation

**Update:** `-- --update` (siehe *Verwaltung*). Der Installer erkennt den Container
am Hostnamen, aktualisiert Code und Abhängigkeiten, baut die Oberfläche neu und
lässt Datenbank, `.env`, API-Keys und Token unangetastet.

**Backup:**

```bash
vzdump <CT-ID> --mode snapshot
```

Oder nur die Datenbank:

```bash
pct exec <CT-ID> -- sqlite3 /opt/domainradar/data/domainradar.db ".backup '/tmp/dr.db'"
pct pull <CT-ID> /tmp/dr.db ./domainradar-backup.db
```

**Deinstallation:** `-- --uninstall` (Rückfrage) bzw. `-- --uninstall --yes`.
Löscht den Container vollständig. Die Datenbank liegt danach nicht mehr vor –
vorher sichern, wenn die Beobachtungen gebraucht werden.

---

## Tests & Qualitätssicherung

```bash
PYTHONPATH=src python3 -m pytest test/ -q      # 230 Unit-/API-Tests
bash harness/run.sh                             # 26 Prüfungen: Pipeline, API, Reboot
bash harness/installer-mock.sh                  # 53 Prüfungen: Installer ohne Proxmox
bash -n install/*.sh harness/*.sh && shellcheck -S warning install/*.sh harness/*.sh
```

Auf Arbeitsstationen mit inkompatiblen globalen pytest-Plugins ggf.
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` voranstellen; im CI und im frischen Container
läuft der Befehl ohne.

### Was tatsächlich geprüft wurde (Stand 2027-01-01)

| Prüfung | Ergebnis |
|---|---|
| Unit-/API-Tests | **230 grün** (ctlog, collector, enricher, classifier, config, api, db, domains) |
| `harness/run.sh` | **26/26** – Pipeline gegen echte CT-Logs, Einstellungsseite, Reboot-Nachweis |
| `harness/installer-mock.sh` | **53/53** – `pct`/`pveam`/`pvesm`/`pvesh`/`qm`-Attrappen inkl. `--ctid`, `--non-interactive`, TTY-Prompts mit Enter=Defaults, Token-Verifikation, Storage-Reserve/Fallback, Onboot-Explizitsetzung, Update-Fehlerfall |
| `bash -n` + `shellcheck -S warning` | sauber (Installer, Inner, Harness) |
| Frontend-Build | `npm ci && npm run build` → 170,5 kB JS (55,2 kB gzip), 12,3 kB CSS (3,0 kB gzip) |
| UI-/PWA-/Offline-Check (`harness/ui_check.py`) | **174/174** – 320/360/375/390/414/430 px und 768/1024/1280/1440/1920 px, Manifest, Icons, Service Worker, Offline-Reload, Modal/Escape, Deep-Links, Suche, `:focus-visible` |
| Screenshots | `docs/preview.png` (1440×900) und `docs/preview-mobile.png` (390×844) aus der laufenden Demo-Instanz mit fiktiven Daten |
| CI (`.github/workflows/ci.yml`) | Python-Tests, Shell-Syntax + shellcheck + Installer-Mock, Frontend-Build + Bundle-Größencheck |

Der UI-Check lässt sich lokal reproduzieren:

```bash
PYTHONPATH=src python3 harness/seed_demo.py /tmp/domainradar-demo.db
PYTHONPATH=src DOMAINRADAR_DB=/tmp/domainradar-demo.db DOMAINRADAR_WEB=$PWD/web/dist \
  DOMAINRADAR_HOST=127.0.0.1 DOMAINRADAR_PORT=8478 python3 -m domainradar.api &
python3 harness/ui_check.py --base-url http://localhost:8478 --screenshots
```

**Der Reboot-Nachweis** ist Teil von `harness/run.sh`: API starten, Prozess
beenden, neu starten, danach müssen `/` und `/api/health` wieder 200 liefern und
die Domains noch in der Datenbank stehen.

### Live-Test auf Proxmox-Hardware

**Status 2027-01-01: ausstehend (blockiert).** Der Zielhost ProxSmartHome
(`root@10.120.1.11`, PVE 9.1.1) lehnt Root-SSH derzeit mit
`Permission denied (publickey,password)` ab, weil eine parallele Sitzung
`/root/.ssh/authorized_keys` auf dem Host entfernt hat. In Proxmox ist das nur ein
Symlink auf `/etc/pve/priv/authorized_keys`; die Schlüssel selbst sind noch da.
Auf der Proxmox-Konsole bzw. Web-Shell reparieren:

```bash
ln -sfn /etc/pve/priv/authorized_keys /root/.ssh/authorized_keys
```

Danach den veröffentlichten Einzeiler mit `-- --non-interactive` installieren,
Ergebnis prüfen (`pct config`, `systemctl is-active`, HTTP auf `127.0.0.1` und
`<CT-IP>`), `--status`, `--update` und `pct reboot` testen und dieses README um
Datum, Commit-SHA, CT-ID, Name, IP und Port ergänzen. Bis dahin ist der Installer
nur gegen Attrappen (`installer-mock.sh`), per Syntax-/Shellcheck und lokal gegen
die echten GitHub-URLs geprüft – `pct create`, `pveam`, Container-Netzwerk und
Reboot auf echter Hardware sind **ungetestet**.

---

## Fehlersuche

```bash
# Service-Status
pct exec <CT-ID> -- systemctl status domainradar-api

# Logs der API
pct exec <CT-ID> -- journalctl -u domainradar-api -n 100 --no-pager

# Läufe der Pipeline
pct exec <CT-ID> -- journalctl -u domainradar-collect -n 50 --no-pager

# Manuell eine Stufe starten
pct exec <CT-ID> -- bash -c 'cd /opt/domainradar && set -a && . ./.env && set +a && venv/bin/python -m domainradar.collector -v'
```

Geht auch ohne Konsole: Der Button **Jetzt abrufen** im Radar startet die
Pipeline (collect → enrich → classify → changes) im Hintergrund.
API: `POST /api/run/{collect|enrich|classify|changes|all}`, Status: `GET /api/runs`.

Häufige Stolpersteine:

- **Keine Domains sichtbar:** CT-Logs enthalten nur Domains mit TLS-Zertifikat.
  `.de` liegt bei etwa 1 % der neuen Namen; der erste Sammellauf braucht einige
  Minuten. `collect_backfill_entries` ist standardmäßig 0 (Start am aktuellen
  Log-Stand), damit der erste Lauf nicht Milliarden historischer Einträge liest.
- **„Zuerst gesehen“ ist kein Registrierungsdatum:** Es ist der Zeitpunkt des
  ersten Zertifikats.
- **Keine Klassifikation:** Ohne Ollama und ohne OpenRouter-Key läuft die
  regelbasierte Einordnung; LLM-Felder bleiben leer. Verbindungstest auf der
  Einstellungsseite prüfen.
- **Leere Verbindungstests / 401:** Bei gesetztem API-Token muss der Token im
  Browser auf der Einstellungsseite eingetragen werden; sonst antwortet die API
  mit 401/403.
- **Offline/Home-Bildschirm:** Im LAN über `http://<CT-IP>` gibt es keinen
  Service Worker; dafür HTTPS-Reverse-Proxy nutzen (siehe *Offline-Verhalten*).
- **Update bricht ab:** `--update` braucht einen bestehenden Container mit dem
  Hostnamen `domainradar` (oder `--hostname`/`--id` passend angeben).

---

## Aufbau & Erweiterung

```
src/domainradar/     FastAPI-Backend (collector, ctlog, enricher, classifier,
                     changes, config, db, api, domains, spike)
web/                 React/Vite-Frontend
  src/               App.jsx, Settings.jsx, DomainTable.jsx, DomainDetail.jsx, api.js
  public/            manifest.webmanifest, sw.js, favicon.svg, favicon-32.png, icons/
install/             domainradar.sh (Host-Installer), domainradar-inner.sh (LXC-Teil)
systemd/             domainradar-api.service + 4 Oneshot-Services/Timer
harness/             run.sh, installer-mock.sh, ui_check.py, seed_demo.py, make_icons.py
test/                pytest-Suite (230 Tests)
docs/                preview.png, preview-mobile.png
```

Entwickeln und prüfen:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest
PYTHONPATH=src python3 -m pytest test/ -q
(cd web && npm ci && npm run build)
bash harness/run.sh
bash harness/installer-mock.sh
python3 harness/make_icons.py        # Icons aus dem 1024er-Master neu erzeugen
```

Erweitern:

- **Neues Einstellungsfeld:** in `config.py` zu `DEFAULTS` und `FIELD_META`
  hinzufügen (bei Bedarf `INT_KEYS`/`FLOAT_KEYS`/`BOOL_KEYS`/`ENV_MAP`). Die
  Einstellungsseite rendert die Felder generisch aus `meta`/`groups`.
- **Neue Kategorie:** `classifier.CATEGORIES` und ggf. `KEYWORD_CATEGORY` ergänzen;
  Zielkategorien für Leads stehen in den Einstellungen.
- **Neuer API-Endpunkt:** Route in `api.py` ergänzen und `_check_auth(request)`
  aufrufen; den Aufruf in `web/src/api.js` nachziehen. Neue Eingaben an der
  Grenze validieren und Fehler auf Deutsch mit Handlungshinweis melden.
- **Neue Seite/Ansicht:** Komponente in `web/src/` anlegen, in `App.jsx`
  einhängen und wie `/settings` bzw. `?view=leads` per `history.pushState` +
  `popstate` verlinken.
- **Datenbankänderung:** `SCHEMA_VERSION` in `db.py` erhöhen und eine
  rückwärtskompatible Migration in `_init_schema` ergänzen.
- **PWA-Shell ändern:** `CACHE_VERSION` in `web/public/sw.js` erhöhen; die alten
  Caches werden beim Aktivieren gelöscht. Manifest/SW/Index werden bereits mit
  `no-cache` ausgeliefert.
- **Konventionen:** Oberfläche und Doku auf Deutsch, Kommentare kurz und
  begründend, keine externen CDNs/Fonts/Tracker, Abhängigkeiten exakt gepinnt,
  für jeden Bugfix ein Regressionstest (Backend: `test/`, Installer:
  `harness/installer-mock.sh`).

---

## Rechtliches

### Lizenz

MIT. Siehe [LICENSE](LICENSE). Die Software wird ohne Gewährleistung bereitgestellt.

### Drittkomponenten

Alle Assets werden lokal ausgeliefert; es gibt keine externen CDNs, Fonts oder
Tracker. Verwendete Komponenten (Versionen in `requirements.txt` bzw.
`web/package.json` gepinnt):

| Komponente | Verwendung | Lizenz |
|---|---|---|
| React 18.3.1, React DOM | Frontend | MIT |
| Vite 5.4.21, @vitejs/plugin-react | Frontend-Build | MIT |
| lucide-react 1.98.0 (Lucide-Icons) | UI-Icons | ISC |
| FastAPI 0.115.6, Starlette | API | MIT / BSD-3-Clause |
| uvicorn 0.32.1 | ASGI-Server | BSD-3-Clause |
| cryptography 44.0.0 | Zertifikats-Parsing | Apache-2.0 OR BSD-3-Clause |
| requests 2.32.3 | HTTP-Abrufe | Apache-2.0 |
| httpx 0.28.1 | nur Tests (TestClient) | BSD-3-Clause |
| Pillow | nur Entwicklung (`harness/make_icons.py`) | MIT-CMU (HPND) |

Im LXC werden zusätzlich Debian-Pakete (`python3`, `nodejs`, `npm`, `sqlite3`,
`curl`, `ca-certificates`) aus Debian 13 installiert; sie unterliegen ihren
jeweiligen freien Lizenzen. Die vollständigen Lizenztexte liegen in den
Paketen bzw. `node_modules` bei.

### Datenquellen und Datenschutz-Kurzfassung

- **Öffentliche Quellen:** Certificate-Transparency-Logs (RFC 6962) und
  öffentlich abrufbare Webseiten; `robots.txt` wird respektiert. Es werden keine
  Daten gekauft oder von kommerziellen Anbietern kopiert.
- **Lokal und sparsam:** alle Daten bleiben in `/opt/domainradar/data/domainradar.db`.
  Keine Telemetrie, kein Analytics, keine Cloud. Von Impressumsdaten werden nur
  Firmenname und Rechtsform gespeichert (keine Adresse, Telefon, E-Mail).
- **API-Keys:** liegen lokal in der SQLite-Datei bzw. `.env` (600) und werden
  maskiert an die Oberfläche ausgeliefert (`sk-or-…` → `sk**************t999`).
- **Zugriff:** standardmäßig offen im LAN; mit `--api-token` (Bearer) für alle
  `/api/*`-Requests geschützt. Betreiber sind für Netz-/Zugriffsschutz und
  Backups verantwortlich.
- **Löschung:** einzelne Zeilen per `sqlite3 … "DELETE FROM domains WHERE
  domain='beispiel.de'"`; die Datenbank lässt sich vollständig per `vzdump` oder
  Dateikopie sichern und wiederherstellen.
- **Zweckbindung:** Die Lead-Sicht ist für eigene Marktanalyse gedacht. Für
  Werbekontakt braucht es eine Rechtsgrundlage (z. B. UWG/DSGVO); Impressumsdaten
  sind dafür nicht automatisch eine. Dies ist keine Rechtsberatung.
- **Screenshots/Demo:** `docs/preview*.png` und `harness/seed_demo.py` verwenden
  ausschließlich fiktive Domains und Firmennamen.

Für öffentlichen oder gewerblichen Betrieb können Impressums-, Datenschutz- und
AVV-Pflichten gelten; der Betreiber verantwortet die Einhaltung. Die Anwendung
bildet eine Beobachtungsmethode nach, ohne fremde Daten oder Marken zu nutzen.
