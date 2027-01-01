#!/usr/bin/env bash
# =============================================================================
#  Mock-Test für den DomainRadar-Installer (ohne Proxmox-Host).
#
#  Ersetzt pct/pveam/pvesm/pvesh durch Attrappen und führt den Installer
#  darüber aus. Damit ist prüfbar, dass:
#    - die Argumente ankommen (--id, --memory, --port, --ollama, --update …)
#    - pct create mit den richtigen Parametern aufgerufen wird
#    - --rootfs ein echtes "<storage>:<gb>" ist (Regression: ":8" →
#      "unable to parse volume ID ':8'" auf echtem pct)
#    - --update/--status den Container am Hostnamen finden (pct list: Name
#      steht im letzten Feld)
#    - die Verifikation läuft und bei Erfolg grün meldet
#    - Fehler die vollständige Kette ausgeben (on_error)
#
#  Das ist kein Ersatz für den echten Lauf, aber es fängt genau die Fehler,
#  die sonst erst auf dem Host auftauchen.
#
#  Umgebungsvariable MOCK_HAVE_CT=1 simuliert einen vorhandenen Container
#  (pct list meldet dann VMID 250 mit Hostname domainradar).
# =============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.."
INSTALLER_SRC="${INSTALLER_SRC:-$ROOT/install/domainradar.sh}"

PASS=0
FAIL=0
ok()  { echo "  ✓ $*"; PASS=$((PASS+1)); }
bad() { echo "  ✗ $*"; FAIL=$((FAIL+1)); }

echo "DomainRadar Installer-Mock"
echo " Installer: $INSTALLER_SRC"
echo

# ── Attrappen-Verzeichnis ───────────────────────────────────────────────────
MOCK="$(mktemp -d)"
trap 'rm -rf "$MOCK"' EXIT
mkdir -p "$MOCK/bin"

# Kopie des Installers mit ausgebautem Root-Check. Das Original bleibt
# unangetastet – der Mock darf den Installer nicht verändern.
INSTALLER="$MOCK/domainradar.sh"
sed 's|\[ "\$EUID" -eq 0 \]|true|' "$INSTALLER_SRC" > "$INSTALLER"
chmod +x "$INSTALLER"

# Zustand, den die Attrappen untereinander teilen
export MOCK_STATE="$MOCK/state"
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"

# Storage-Config wie auf einem echten PVE-Host: nur local-lvm darf rootdir
export PVE_STORAGE_CFG="$MOCK/storage.cfg"
cat > "$PVE_STORAGE_CFG" <<'CFG'
dir: local
	path /var/lib/vz
	content iso,vztmpl,backup

lvmthin: local-lvm
	thinpool pve/data
	vgname pve
	content rootdir,images
CFG

# Variante für den Fallback-Test: local darf ebenfalls rootdir
cat > "$MOCK/storage-both.cfg" <<'CFG'
dir: local
	path /var/lib/vz
	content rootdir,iso,vztmpl,backup

lvmthin: local-lvm
	thinpool pve/data
	vgname pve
	content rootdir,images
CFG

# --- pct ---------------------------------------------------------------------
cat > "$MOCK/bin/pct" <<'MOCK'
#!/usr/bin/env bash
echo "pct $*" >> "$MOCK_STATE"
cmd="${1:-}"
case "$cmd" in
  list)
    # Format wie echtes pct list: VMID Status Lock Name
    echo "VMID Status         Lock         Name"
    if [ "${MOCK_HAVE_CT:-0}" = "1" ]; then
      echo " 250  running       -            domainradar"
    fi
    ;;
  status)
    # Realistisches Verhalten: Config fehlt -> Fehlermeldung auf stderr, exit 2.
    # Existiert nur, wenn per pct create angelegt (created-State) oder simuliert vorhanden.
    exists=0
    grep -qx "${2:-}" "${MOCK_STATE}.created" 2>/dev/null && exists=1
    if [ "${2:-}" = "250" ] && [ "${MOCK_HAVE_CT:-0}" = "1" ]; then exists=1; fi
    if [ "$exists" -eq 0 ] || [ -f "${MOCK_STATE}.missing" ]; then
      echo "Configuration file 'nodes/mock/lxc/${2:-250}.conf' does not exist" >&2
      exit 2
    fi
    # exit 2, sobald der Container gestoppt ist
    if [ -f "${MOCK_STATE}.stopped" ]; then
      echo "status: stopped"
      exit 2
    fi
    echo "status: running"
    ;;
  config)
    echo "hostname: domainradar"
    echo "description: domainradar - Radar fuer neue .de-Domains"
    # PVE 9: --onboot 1 bei pct create wird ignoriert; erst pct set wirkt.
    if [ -f "${MOCK_STATE}.onboot" ]; then
      echo "onboot: 1"
    else
      echo "onboot: 0"
    fi
    ;;
  exec)
    shift
    # pct exec <id> -- <cmd...> | pct exec <id> -- env ... bash
    shift   # VMID verwerfen (fehlte frueher: sub war die VMID, kein Case matchte)
    [ "${1:-}" = "--" ] && shift
    case "${1:-}" in
      hostname) echo "192.168.178.250" ;;
      getent) exit 0 ;;
      id) echo "0" ;;
      systemctl)
        # is-active / is-enabled / enable --now → Erfolg
        exit 0
        ;;
      curl)
        # HTTP-Check: 200 zurückgeben
        echo "200"
        exit 0
        ;;
      env)
        # env VAR=wert VAR2=wert2 bash -c "…" → Variablen schlucken,
        # dann das eigentliche Kommando ausführen
        shift
        while [[ "${1:-}" == *=* ]]; do shift; done
        case "${1:-}" in
          bash|sh)
            shift
            [ "${1:-}" = "-c" ] && shift
            # Inner-Skript-Datei existiert im Mock nicht – Erfolg simulieren
            case "${1:-}" in
              *domainradar-inner.sh*) exit 0 ;;
              *) eval "${1:-true}" ;;
            esac
            ;;
          *) : ;;
        esac
        exit 0
        ;;
      bash|sh)
        exit 0
        ;;
      *)
        exit 0
        ;;
    esac
    ;;
  start)
    rm -f "${MOCK_STATE}.stopped"
    exit 0
    ;;
  push)
    exit 0
    ;;
  create)
    # Wie echtes pct create: --rootfs muss "<storage>:<gb>" sein,
    # sonst "unable to parse volume ID ':8'"
    rootfs=""
    prev=""
    for a in "$@"; do
      [ "$prev" = "--rootfs" ] && rootfs="$a"
      prev="$a"
    done
    if [[ ! "$rootfs" =~ ^[^:]+:[0-9]+$ ]]; then
      echo "unable to parse volume ID '${rootfs}'" >&2
      exit 1
    fi
    echo "${2:-}" >> "${MOCK_STATE}.created"
    # PVE-9-Verhalten nachbilden: pct create setzt onboot NICHT selbst.
    rm -f "${MOCK_STATE}.onboot"
    exit 0
    ;;
  set)
    # pct set <id> --onboot 1 → onboot-Zustand für pct config merken
    case " $* " in
      *" --onboot 1 "*) touch "${MOCK_STATE}.onboot" ;;
    esac
    exit 0
    ;;
  *)
    exit 0
    ;;
esac
MOCK

# --- pvesm -------------------------------------------------------------------
cat > "$MOCK/bin/pvesm" <<'MOCK'
#!/usr/bin/env bash
echo "pvesm $*" >> "$MOCK_STATE"
if [ "${1:-}" = "status" ]; then
  # Realistisches Format: Name Type Status Total Used Available %
  # (pvesm status hat KEINE Content-Spalte – "rootdir" kommt hier nicht vor)
  echo "Name         Type     Status           Total (KiB)      Used (KiB)  Available (KiB)        %"
  echo "local        dir      active            102400000        20480000         81920000  20.00%"
  echo "local-lvm    lvmthin  active            204800000        10240000        194560000   5.00%"
fi
exit 0
MOCK

# --- pveam -------------------------------------------------------------------
cat > "$MOCK/bin/pveam" <<'MOCK'
#!/usr/bin/env bash
echo "pveam $*" >> "$MOCK_STATE"
if [ "${1:-}" = "list" ]; then
  echo "${2:-local}:vztmpl/debian-13-standard_13.0_amd64.tar.zst"
elif [ "${1:-}" = "available" ]; then
  echo "system debian-13-standard_13.0_amd64.tar.zst"
fi
exit 0
MOCK

# --- pvesh -------------------------------------------------------------------
cat > "$MOCK/bin/pvesh" <<'MOCK'
#!/usr/bin/env bash
echo "pvesh $*" >> "$MOCK_STATE"
for a in "$@"; do
  case "$a" in
    /cluster/nextid)
      echo "106"
      exit 0
      ;;
    */storage/*/status)
      # Freiraum je Storage (Bytes), steuerbar per Env für Reserve-/Fallback-Tests
      if [ "${MOCK_PVESH_STATUS_FAIL:-0}" = "1" ]; then exit 1; fi
      st="${a#*/storage/}"; st="${st%/status}"
      case "$st" in
        local-lvm) av="${MOCK_AVAIL_LOCAL_LVM:-204800000000}" ;;
        local)     av="${MOCK_AVAIL_LOCAL:-204800000000}" ;;
        *)         av="${MOCK_AVAIL_OTHER:-204800000000}" ;;
      esac
      printf '{\n  "total" : 214748364800,\n  "avail" : %s,\n  "used" : 10485760000\n}\n' "$av"
      exit 0
      ;;
    */status)
      # Storage-Status-JSON wie die echte API (avail in Bytes, grosszuegig)
      if [ "${MOCK_PVESH_STATUS_FAIL:-0}" = "1" ]; then exit 1; fi
      printf '{\n  "total" : 214748364800,\n  "avail" : 204800000000,\n  "used" : 10485760000\n}\n'
      exit 0
      ;;
    */storage|*/storage/*)
      # Content-Spalten wie auf einem echten Host: nur local-lvm darf rootdir
      cat <<'JSON'
[{"storage":"local","type":"dir","content":"iso,vztmpl,backup","active":1},{"storage":"local-lvm","type":"lvmthin","content":"rootdir,images","active":1}]
JSON
      exit 0
      ;;
  esac
done
exit 0
MOCK

# --- wget (lädt nichts, simuliert nur) ---------------------------------------
cat > "$MOCK/bin/wget" <<'MOCK'
#!/usr/bin/env bash
echo "wget $*" >> "$MOCK_STATE"
args=("$@")
out=""
for ((i=0; i<${#args[@]}; i++)); do
  case "${args[$i]}" in
    -qLO|-O|-qO) out="${args[$((i+1))]:-}" ;;
  esac
done
if [ -n "$out" ]; then
  mkdir -p "$(dirname "$out")" 2>/dev/null
  case "$*" in
    *tar.gz*)
      tmp="$(mktemp -d)"
      mkdir -p "$tmp/DomainRadar-main/src" "$tmp/DomainRadar-main/web" "$tmp/DomainRadar-main/systemd" "$tmp/DomainRadar-main/install"
      echo "x" > "$tmp/DomainRadar-main/requirements.txt"
      printf '#!/usr/bin/env bash\n# DOMAINRADAR-INNER-VERSION 5\nexit 0\n' > "$tmp/DomainRadar-main/install/domainradar-inner.sh"
      tar -czf "$out" -C "$tmp" DomainRadar-main 2>/dev/null
      rm -rf "$tmp"
      ;;
    *)
      # Versions-Marker, damit der Installer seine Prüfung besteht
      echo "#!/usr/bin/env bash" > "$out"
      echo "# DOMAINRADAR-INNER-VERSION mock" >> "$out"
      echo "exit 0" >> "$out"
      ;;
  esac
fi
exit 0
MOCK

cat > "$MOCK/bin/qm" <<'MOCK'
#!/usr/bin/env bash
echo "qm $*" >> "$MOCK_STATE"
exit 1   # soll "VM existiert nicht" bedeuten
MOCK

chmod +x "$MOCK/bin/"*
export PATH="$MOCK/bin:$PATH"

# ── 1. Syntax ────────────────────────────────────────────────────────────────
echo "== Syntax =="
if bash -n "$INSTALLER"; then ok "domainradar.sh Syntax"; else bad "Syntaxfehler"; fi
if bash -n "$ROOT/install/domainradar-inner.sh"; then ok "Inner-Skript Syntax"; else bad "Syntaxfehler"; fi

# ── 2. Hilfe ─────────────────────────────────────────────────────────────────
echo "== Hilfe =="
HELP="$(bash "$INSTALLER" --help 2>&1)"
if grep -q "raw.githubusercontent.com/HatchetMan111/DomainRadar/main" <<< "$HELP"; then
  ok "Einzeiler zeigt auf das richtige Repo"
else
  bad "Einzeiler-URL falsch"
fi
if grep -q "set -Eeuo pipefail" <<< "$HELP"; then
  bad "Hilfe zeigt Code statt Text"
else
  ok "Hilfe endet vor dem Code"
fi

# ── 3. Fehlermeldung ohne Proxmox ────────────────────────────────────────────
echo "== Fehlerpfad =="
OUT="$(PATH=/usr/bin:/bin bash "$INSTALLER" --status 2>&1 || true)"
if grep -q "Fehlende Werkzeuge" <<< "$OUT"; then
  ok "Klare Meldung statt Stacktrace"
else
  bad "Unklare Fehlermeldung: $OUT"
fi

# ── 3b. Beide Aufruf-Formen ─────────────────────────────────────────────────
echo "== Aufruf-Formen =="
OUT2="$(bash -c "bash \"$INSTALLER\" --update" 2>&1 || true)"
if grep -q "Unbekannte Option" <<< "$OUT2"; then
  bad "Form '--update' (als \$0) wird nicht erkannt"
else
  ok "Form '--update' (als \$0) wird erkannt"
fi
OUT3="$(bash -c "bash \"$INSTALLER\" -- --update" 2>&1 || true)"
if grep -q "Unbekannte Option" <<< "$OUT3"; then
  bad "Form '-- --update' wird nicht erkannt"
else
  ok "Form '-- --update' wird erkannt"
fi

# ── 4. Argumente kommen an ───────────────────────────────────────────────────
echo "== Argumente =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" --id 250 --memory 8192 --cores 4 --port 9000 >/dev/null 2>&1 || true
if grep -q "create 250" "$MOCK_STATE"; then
  ok "--id 250 wird verwendet"
else
  bad "--id nicht durchgereicht"
fi
if grep -q -- "--memory 8192" "$MOCK_STATE"; then
  ok "--memory wird gesetzt"
else
  bad "--memory nicht gesetzt"
fi
if grep -q -- "--cores 4" "$MOCK_STATE"; then
  ok "--cores wird gesetzt"
else
  bad "--cores nicht gesetzt"
fi

# ── 4b. rootfs-Storage (Regressionstest für "unable to parse volume ID ':8'") ─
echo "== Storage / rootfs =="
if grep -q -- "--rootfs local-lvm:8" "$MOCK_STATE"; then
  ok "--rootfs ist 'local-lvm:8' (Storage erkannt, nicht ':8')"
else
  bad "--rootfs falsch: $(grep -o -- '--rootfs [^ ]*' "$MOCK_STATE" | head -1)"
fi

: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" --id 251 --storage local --rootfs 20 >/dev/null 2>&1 || true
if grep -q -- "--rootfs local:20" "$MOCK_STATE"; then
  ok "--storage/--rootfs werden durchgereicht"
else
  bad "--storage/--rootfs nicht durchgereicht: $(grep -o -- '--rootfs [^ ]*' "$MOCK_STATE" | head -1)"
fi

: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
OUT_S="$(bash "$INSTALLER" --id 252 --storage gibt-es-nicht 2>&1 || true)"
if grep -q "existiert nicht" <<< "$OUT_S"; then
  ok "Unbekanntes --storage wird sauber abgelehnt"
else
  bad "Unbekanntes --storage nicht erkannt: $OUT_S"
fi

# ── 5. onboot und nextid ─────────────────────────────────────────────────────
echo "== Container-Konfiguration =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" --id 250 >/dev/null 2>&1 || true
if grep -q -- "--onboot 1" "$MOCK_STATE"; then
  ok "onboot=1 gesetzt"
else
  bad "onboot fehlt"
fi
if grep -q "pct set 250 --onboot 1" "$MOCK_STATE"; then
  ok "onboot wird explizit per pct set gesetzt und geprüft (PVE-9-Fix)"
else
  bad "pct set --onboot 1 fehlt (PVE 9 ignoriert --onboot bei pct create)"
fi
CREATE_LINE="$(grep -m1 '^pct create 250' "$MOCK_STATE" || true)"
if [[ "$CREATE_LINE" == *"--features nesting=1,keyctl=1"* ]]; then
  ok "Features nesting=1,keyctl=1 gesetzt"
else
  bad "Features unvollständig: $CREATE_LINE"
fi
if LC_ALL=C grep -q '[^ -~]' <<< "$CREATE_LINE"; then
  bad "pct create enthält Nicht-ASCII-Zeichen (description)"
else
  ok "pct create ist ASCII-only (description)"
fi
if grep -q "pvesh get /cluster/nextid" "$MOCK_STATE"; then
  bad "pvesh wird trotz --id 250 abgewertet"
else
  ok "--id 250 überspringt nextid korrekt"
fi

: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" >/dev/null 2>&1 || true
if grep -q "create 106" "$MOCK_STATE"; then
  ok "ohne --id wird die nächste freie ID (106) verwendet"
else
  bad "nextid wird nicht verwendet"
fi
if grep -q "pvesh get /cluster/nextid" "$MOCK_STATE"; then
  ok "ohne --id wird die nächste freie ID erfragt"
else
  bad "nextid wird nicht abgefragt"
fi

# ── 6. Vorhandener Container: --update/--status finden ihn am Hostnamen ──────
echo "== Update/Status bei vorhandenem Container =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
OUT_U="$(MOCK_HAVE_CT=1 bash "$INSTALLER" --update 2>&1 || true)"
if grep -q "Update-Modus" <<< "$OUT_U"; then
  ok "--update erkennt vorhandenen Container am Hostnamen"
else
  bad "--update erkennt Container nicht: $OUT_U"
fi
if grep -q "pct create" "$MOCK_STATE"; then
  bad "--update darf pct create NICHT aufrufen"
else
  ok "--update ruft pct create nicht auf"
fi
if grep -q "pct push" "$MOCK_STATE"; then
  ok "--update pusht die Dateien"
else
  bad "--update pusht keine Dateien"
fi

OUT_ST="$(MOCK_HAVE_CT=1 bash "$INSTALLER" --status 2>&1 || true)"
if grep -q "Container: 250" <<< "$OUT_ST"; then
  ok "--status meldet Container 250"
else
  bad "--status findet Container nicht: $OUT_ST"
fi

OUT_NO="$(bash "$INSTALLER" --status 2>&1 || true)"
if grep -q "Kein Container" <<< "$OUT_NO"; then
  ok "--status ohne Container meldet sauber"
else
  bad "--status ohne Container: $OUT_NO"
fi

# ── 6b. Gestoppter Container: --update startet ihn (Regression pipefail) ────
echo "== Update bei gestopptem Container =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
: > "$MOCK_STATE.stopped"
OUT_SU="$(MOCK_HAVE_CT=1 bash "$INSTALLER" --update 2>&1 || true)"
if grep -q "starte ihn" <<< "$OUT_SU"; then
  ok "--update startet gestoppten Container automatisch"
else
  bad "--update startet gestoppten Container nicht: $OUT_SU"
fi
if grep -q "pct start 250" "$MOCK_STATE"; then
  ok "pct start 250 wurde aufgerufen"
else
  bad "pct start 250 fehlt im Zustandslog"
fi
if grep -q "Installationsfehler" <<< "$OUT_SU"; then
  bad "--update mit gestopptem CT bricht mit Installationsfehler ab: $OUT_SU"
else
  ok "--update mit gestopptem CT läuft fehlerfrei durch (kein ERR-Trap)"
fi
rm -f "$MOCK_STATE.stopped"

# ── 6c. Container-Konfiguration fehlt: klare Meldung, kein Startversuch ──────
echo "== Update bei fehlender CT-Konfiguration =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
: > "$MOCK_STATE.missing"
OUT_M="$(MOCK_HAVE_CT=1 bash "$INSTALLER" --update 2>&1 || true)"
if grep -q "existiert nicht" <<< "$OUT_M"; then
  ok "--update meldet fehlende Container-Konfiguration klar"
else
  bad "--update erkennt fehlende Config nicht: $OUT_M"
fi
if grep -q "starte ihn" <<< "$OUT_M"; then
  bad "--update versucht bei fehlender Config trotzdem zu starten: $OUT_M"
else
  ok "--update startet bei fehlender Config nicht"
fi
rm -f "$MOCK_STATE.missing"

# ── 6d. Frisch-Install: Payload als Tarball pushen + im Container entpacken ───
echo "== Payload-Transfer per Tarball (Frischinstall) =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" --id 250 >/dev/null 2>&1 || true
if grep -q "mkdir -p /root/domainradar-src" "$MOCK_STATE"; then
  ok "mkdir -p /root/domainradar-src wird im Container ausgeführt"
else
  bad "mkdir -p /root/domainradar-src fehlt im Zustandslog"
fi
LN_MKDIR="$(grep -n 'mkdir -p /root/domainradar-src' "$MOCK_STATE" | head -1 | cut -d: -f1)"
LN_PUSH="$(grep -n 'pct push' "$MOCK_STATE" | head -1 | cut -d: -f1)"
if [ -n "$LN_MKDIR" ] && [ -n "$LN_PUSH" ] && [ "$LN_MKDIR" -lt "$LN_PUSH" ]; then
  ok "mkdir steht vor dem ersten pct push"
else
  bad "mkdir steht nicht vor dem ersten pct push (mkdir=$LN_MKDIR push=$LN_PUSH)"
fi
if grep -q "domainradar-payload.tar.gz" "$MOCK_STATE" && grep -q "tar -xzf /root/domainradar-payload.tar.gz" "$MOCK_STATE"; then
  ok "Payload wird als Tarball gepusht und im Container entpackt (kein Verzeichnis-pct-push)"
else
  bad "Tarball-Payload/-Entpacken fehlt im Zustandslog"
fi
if grep -qE "pct push 250 .* /root/domainradar-src/(src|web|systemd)$" "$MOCK_STATE"; then
  bad "Verzeichnis-Push auf /root/domainradar-src/<dir> ist noch aktiv"
else
  ok "kein pct push von Verzeichnissen mehr"
fi

# ── 7. Eingabevalidierung + belegte ID ───────────────────────────────────────
echo "== Eingabevalidierung =="
OUT_P="$(bash "$INSTALLER" --id 260 --port 99999 2>&1 || true)"
if grep -q "Ungültiger Port" <<< "$OUT_P"; then ok "--port 99999 wird abgelehnt"; else bad "--port 99999 nicht erkannt: $OUT_P"; fi
OUT_I="$(bash "$INSTALLER" --id 50 2>&1 || true)"
if grep -q "100-999999999" <<< "$OUT_I"; then ok "--id 50 (außerhalb 100..999999999) wird abgelehnt"; else bad "--id 50 nicht erkannt: $OUT_I"; fi

: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" --id 250 >/dev/null 2>&1 || true
: > "$MOCK_STATE"
OUT_OCC="$(bash "$INSTALLER" --id 250 2>&1 || true)"
if grep -q "bereits belegt" <<< "$OUT_OCC"; then ok "Belegte --id 250 wird vor pct create abgelehnt"; else bad "Belegte ID nicht erkannt: $OUT_OCC"; fi
if grep -q "pct create" "$MOCK_STATE"; then bad "pct create wurde trotz belegter ID aufgerufen"; else ok "kein pct create bei belegter ID"; fi

# ── 8. Inner-Statik: Secret-Erhalt vor Cleanup + API-Restart ─────────────────
echo "== Inner-Skript (statisch) =="
LN_READ="$(grep -n 'EXISTING_OPENROUTER_KEY="$(grep' "$ROOT/install/domainradar-inner.sh" | head -1 | cut -d: -f1)"
LN_RM="$(grep -n 'for entry in src web systemd' "$ROOT/install/domainradar-inner.sh" | head -1 | cut -d: -f1)"
if [ -n "$LN_READ" ] && [ -n "$LN_RM" ] && [ "$LN_READ" -lt "$LN_RM" ]; then
  ok "Inner liest Secrets VOR dem Cleanup (Update erhält .env-Werte)"
else
  bad "Inner-Secret-Reihenfolge falsch (read=$LN_READ rm=$LN_RM)"
fi
if grep -q "systemctl restart domainradar-api.service" "$ROOT/install/domainradar-inner.sh"; then
  ok "Inner startet die API beim Update neu (restart statt enable --now)"
else
  bad "Inner-API-Neustart fehlt"
fi

# ── 9. Freiraum-Check darf bei pvesh-Fehler NICHT abbrechen (Real-Host-Bug) ───
echo "== Freiraum-Check graceful =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
OUT_SP="$(MOCK_PVESH_STATUS_FAIL=1 bash "$INSTALLER" --id 262 2>&1 || true)"
if grep -q "Freiraum auf 'local-lvm' nicht ermittelbar" <<< "$OUT_SP"; then ok "pvesh-Fehler im Freiraum-Check -> nur Warnung"; else bad "pvesh-Fehler nicht graceful behandelt: $OUT_SP"; fi
if grep -q "create 262" "$MOCK_STATE"; then ok "Installation läuft trotz pvesh-Fehler weiter (pct create erreicht)"; else bad "pct create 262 fehlt nach pvesh-Fehler"; fi

# ── 10. Storage-Auswahl mit Reserve + Fallback ───────────────────────────────
echo "== Storage-Auswahl (Thin-Reserve, Fallback, kein Platz) =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
# Thin-Pool 1 GB frei (Reserve verletzt), dir-Storage 200 GB frei → local
MOCK_AVAIL_LOCAL_LVM=1073741824 PVE_STORAGE_CFG="$MOCK/storage-both.cfg" bash "$INSTALLER" --id 266 >/dev/null 2>&1 || true
if grep -q -- "--rootfs local:8" "$MOCK_STATE"; then
  ok "Voller Thin-Pool -> Fallback auf dir-Storage"
else
  bad "Kein Fallback bei vollem Thin-Pool: $(grep -o -- '--rootfs [^ ]*' "$MOCK_STATE" | head -1)"
fi
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
OUT_NS="$(MOCK_AVAIL_LOCAL_LVM=1073741824 MOCK_AVAIL_LOCAL=1073741824 bash "$INSTALLER" --id 267 2>&1 || true)"
if grep -q "Kein Storage mit genügend freiem Platz" <<< "$OUT_NS"; then
  ok "Nirgends genug Platz -> klarer Abbruch vor pct create"
else
  bad "Kein-Platz-Fall nicht sauber: $OUT_NS"
fi
if grep -q "create 267" "$MOCK_STATE"; then
  bad "pct create wurde trotz fehlendem Platz aufgerufen"
else
  ok "kein pct create bei fehlendem Platz"
fi

# ── 11. --ctid-Alias, Token-Verifikation, --update ohne Container ───────────
echo "== Alias / Token / Update-Fehlerfall =="
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
bash "$INSTALLER" --ctid 264 >/dev/null 2>&1 || true
if grep -q "create 264" "$MOCK_STATE"; then
  ok "--ctid wird als Alias für --id erkannt"
else
  bad "--ctid nicht erkannt"
fi
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
OUT_TK="$(bash "$INSTALLER" --id 265 --api-token geheim123 2>&1 || true)"
if grep -q "Authorization: Bearer geheim123" "$MOCK_STATE"; then
  ok "Health-Check sendet Bearer-Token (Installation mit --api-token klappt)"
else
  bad "Health-Check ohne Bearer-Token trotz --api-token"
fi
if grep -q "API-Schutz aktiv" <<< "$OUT_TK"; then
  ok "Summary meldet aktiven Token-Schutz"
else
  bad "Summary meldet Token-Schutz nicht: $OUT_TK"
fi
OUT_UN="$(bash "$INSTALLER" --update 2>&1 || true)"
if grep -q "Kein Container 'domainradar' gefunden" <<< "$OUT_UN"; then
  ok "--update ohne bestehenden Container meldet klar"
else
  bad "--update ohne Container unklar: $OUT_UN"
fi
: > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
OUT_NI="$(bash "$INSTALLER" --id 268 --non-interactive </dev/null 2>&1 || true)"
if grep -q "create 268" "$MOCK_STATE" && ! grep -q "Unbekannte Option" <<< "$OUT_NI"; then
  ok "--non-interactive wird akzeptiert (ohne TTY ohnehin keine Abfragen)"
else
  bad "--non-interactive fehlgeschlagen: $OUT_NI"
fi
if command -v script >/dev/null 2>&1; then
  : > "$MOCK_STATE"; : > "${MOCK_STATE}.created"
  OUT_PTY="$(printf '\n\n\n\n\n\n' | script -qec "bash '$INSTALLER' --id 269" /dev/null 2>&1 || true)"
  if grep -q "create 269" "$MOCK_STATE" && grep -q "Interaktive Einrichtung" <<< "$OUT_PTY"; then
    ok "TTY: interaktive Abfragen mit Enter=Defaults funktionieren"
  else
    bad "TTY-Prompt-Pfad fehlgeschlagen: $(printf '%s' "$OUT_PTY" | tail -3)"
  fi
else
  echo "  - script nicht verfügbar, TTY-Prompt-Test übersprungen"
fi

# Inner: Health-Check mit Token + apt-Retry + PATH gesetzt
if grep -q "Authorization: Bearer \$EFFECTIVE_API_TOKEN" "$ROOT/install/domainradar-inner.sh"; then
  ok "Inner-Health-Check sendet Bearer-Token"
else
  bad "Inner-Health-Check ohne Bearer-Token"
fi
if grep -q "apt_retry" "$ROOT/install/domainradar-inner.sh"; then
  ok "Inner hat apt-Lock-Retry"
else
  bad "apt-Lock-Retry fehlt im Inner"
fi

echo
echo "-----------------------------------------"
echo " bestanden: $PASS   fehlgeschlagen: $FAIL"
[ "$FAIL" -eq 0 ] && { echo " Alle Mock-Prüfungen grün."; exit 0; } || exit 1
