#!/usr/bin/env bash
# =============================================================================
#  📡 DomainRadar – One-Click-Installer (Proxmox VE)
#  https://github.com/HatchetMan111/DomainRadar
#
#  Baut einen lokalen Radar für neu beobachtete .de-Domains: liest
#  Certificate-Transparency-Logs (RFC 6962) direkt aus – ohne crt.sh, ohne
#  API-Key – ruft die neuen Webseiten auf und ordnet ein, was sie anbieten.
#  Vollständig lokal: eine SQLite-Datei, keine Cloud, keine Weitergabe.
#
#  Architektur im Container: natives Python 3 (FastAPI + uvicorn) + SQLite +
#  React/Vite-Frontend (Build einmalig beim Install, danach statisch) +
#  systemd-Services für API und vier Timer für die Pipeline. Kein Docker nötig.
#
#  Installation (auf dem Proxmox-Host als root):
#    bash -c "$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/main/install/domainradar.sh)"
#
#  Mit Optionen (direkt hinter dem schließenden Anführungszeichen):
#    ... " --id 250 --memory 8192 --cores 4 --ollama --api-token <token>
#  Reproduzierbar (empfohlen): eine Version/ einen Commit pinnen:
#    ... " --ref v0.2.0
#
#  Lokales LLM (Ollama, CPU-Inferenz) gleich mitinstallieren:
#    ... " --ollama
#
#  Update / Status / Deinstall / Debug:
#    ... " --update | --status | --uninstall | --debug
#
#  Hinweis: Die Web-UI bindet an 0.0.0.0. Ohne DOMAINRADAR_API_TOKEN ist sie
#  ohne Authentifizierung erreichbar – inklusive der Einstellungsseite, auf der
#  API-Keys hinterlegt werden. Im LAN hinter einer Firewall betreiben oder per
#  --api-token <token> absichern (Bearer-Token fuer alle /api/*-Requests).
# =============================================================================

set -Eeuo pipefail

# ── Defaults ────────────────────────────────────────────────────────────────
APP_NAME="domainradar"
CT_HOSTNAME="domainradar"
REPO_URL="https://github.com/HatchetMan111/DomainRadar.git"
# Referenz (Branch/Tag/Commit-SHA), aus der Inner-Script + Source EINMAL
# als Tarball geholt werden. Fuer reproduzierbare Installs einen Tag/SHA
# pinnen, z. B. --ref v0.2.0 oder DOMAINRADAR_REF=<sha>. Der Einzeiler
# selbst laeuft von "main" (Bootstrap) -- Inner-Code und Source stammen
# aber garantiert aus demselben Snapshot (s. do_install).
SOURCE_REF="${DOMAINRADAR_REF:-main}"
EXPECTED_INNER_VERSION="5"
ONE_LINER="bash -c \"\$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/${SOURCE_REF}/install/domainradar.sh)\""
APP_PORT="8477"
DEFAULT_CORES=2
DEFAULT_RAM=2048
DEFAULT_SWAP=512
DEFAULT_DISK=8
HEAVY_CORES=4
HEAVY_RAM=8192
HEAVY_DISK=24

CT_ID=""
CT_STORAGE=""
CT_BRIDGE="vmbr0"
CT_IP=""
CT_TEMPLATE=""
WEB_PORT="$APP_PORT"
MODE="install"
USE_CRON=0
INSTALL_OLLAMA=0
DEBUG=0
ASSUME_YES=0
NON_INTERACTIVE=0

API_TOKEN="${DOMAINRADAR_API_TOKEN:-}"
CT_ID_SET=0; CORES_SET=0; MEMORY_SET=0; ROOTFS_SET=0
TMPL_STORAGE=""
CT_CORES="${CT_CORES:-$DEFAULT_CORES}"
CT_MEMORY="${CT_MEMORY:-$DEFAULT_RAM}"
CT_SWAP="${CT_SWAP:-$DEFAULT_SWAP}"
CT_ROOTFS="${CT_ROOTFS:-$DEFAULT_DISK}"
UNPRIVILEGED="${UNPRIVILEGED:-1}"
TZ_NAME="${TZ:-Europe/Berlin}"
LOG_FILE="/tmp/${APP_NAME}-install.log"
STAGE_DIR=""
ACTIVE_API_TOKEN=""

if [ -t 1 ]; then
  C_RESET=$'\033[0m'; C_INFO=$'\033[34m'; C_OK=$'\033[32m'
  C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_BOLD=$'\033[1m'
else
  C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_ERR=""; C_BOLD=""
fi

msg_info() { echo "${C_INFO}ℹ${C_RESET} $*"; }
msg_ok()   { echo "${C_OK}✓${C_RESET} $*"; }
msg_warn() { echo "${C_WARN}!${C_RESET} $*"; }
msg_error(){ echo "${C_ERR}✗${C_RESET} $*" >&2; }
die()      { msg_error "$*"; exit 1; }
cleanup_stage() { [ -n "${STAGE_DIR:-}" ] && rm -rf -- "$STAGE_DIR"; }

header() {
  echo "${C_BOLD}${APP_NAME} – Proxmox-VE-Installer${C_RESET}"
  echo
}

on_error() {
  local ec=$1 line=$2 cmd=$3 f=1
  msg_error "Installationsfehler – Exit-Code ${ec} in Zeile ${line}"
  msg_error "Fehlgeschlagener Befehl: ${cmd}"
  # Funktionskette von der Fehlerstelle nach außen
  while (( f < ${#FUNCNAME[@]} )); do
    msg_error "  ↳ ${FUNCNAME[$f]}() @ ${BASH_SOURCE[$((f-1))]:-?}:${BASH_LINENO[$((f-1))]:-?}"
    f=$((f+1))
  done
  if [ -f "$LOG_FILE" ]; then
    msg_info "Letzte Logzeilen (${LOG_FILE}):"
    tail -n 15 "$LOG_FILE" | sed 's/^/    /' >&2 || true
  fi
  # Container-Logs sind die eigentliche Spur, wenn der Aufbau schiefging
  if [ -n "${CT_ID:-}" ] && pct status "$CT_ID" &>/dev/null; then
    msg_info "Container-Logs (Setup + Service):"
    pct exec "$CT_ID" -- sh -c '
        tail -n 40 /var/log/domainradar-setup.log 2>/dev/null
        echo "--- systemctl status domainradar-api ---"
        systemctl status domainradar-api --no-pager 2>/dev/null | head -n 12
        echo "--- journalctl -u domainradar-api ---"
        journalctl -u domainradar-api --no-pager 2>/dev/null | tail -n 20
    ' 2>/dev/null | sed 's/^/    /' >&2 || true
    msg_info "Container ${CT_ID} wurde NICHT gelöscht – Inspektion: pct enter ${CT_ID}"
    msg_info "Aufräumen: pct stop ${CT_ID} && pct destroy ${CT_ID} --purge"
  fi
  msg_info "Vollständiges Log: ${LOG_FILE}"
  msg_info "Neu ausführen mit vollem bash -x-Trace:  ${ONE_LINER} --debug"
  exit "$ec"
}

usage() {
  cat <<EOF
DomainRadar-Installer (Proxmox VE)

Aufruf (Einzeiler, gepinnt empfohlen):
  bash -c "\$(wget --no-cache --no-cookies -qLO - https://raw.githubusercontent.com/HatchetMan111/DomainRadar/${SOURCE_REF}/install/domainradar.sh)" -- [OPTIONEN]

Optionen:
  --id <100-999999999>    Container-ID (Default: naechste freie; Alias: --ctid)
  --hostname <name>       Container-Hostname (Default: domainradar)
  --storage <name>        Storage (Default: erstes mit content=rootdir)
  --cores <n>             vCPUs (1-64, Default: 2; --ollama: 4)
  --memory <MB>           RAM (128-1048576, Default: 2048; --ollama: 8192)
  --swap <MB>             Swap (0-16384, Default: 512)
  --rootfs <GB>           Disk (1-1024, Default: 8; --ollama: 24)
  --bridge <name>         Bridge (Default: vmbr0)
  --ip <cidr|dhcp>        Statische IP
  --port <1-65535>        Web-Port (Default: 8477)
  --api-token <token>     Bearer-Token fuer die API (sonst offen im LAN!)
  --ref <ref>             Branch/Tag/SHA fuer Quellcode (Default: main; Pinning empfohlen)
  --ollama                Lokales LLM mitinstallieren (fueher: --no-ollama)
  --cron                  Zeitplaene per cron statt systemd-Timern
  --update|--status|--uninstall   Betriebsmodi
  --yes|-y                Rueckfragen (Uninstall) ueberspringen
  --non-interactive       Keine Rueckfragen/Abfragen (Defaults + Flags; fuer Skripte)
  --debug                 bash -x
  --help|-h               Diese Hilfe
EOF
  exit 0
}

parse_args() {
  # $0-Fallback: `bash -c "$(wget ...)" --id 250` belegt $0 mit dem ersten
  # Flag statt $1 – deshalb $0 wieder in die Argumentliste einsortieren.
  local -a args=("$@")
  if [[ "${0:0:1}" == "-" ]]; then
    args=("$0" "$@")
  fi
  # Trennzeichen "bash -c ... -- --update" abwerfen: $0 ist dann "--"
  if [[ "${args[0]:-}" == "--" ]]; then
    args=("${args[@]:1}")
  fi

  need_val() {
    [ "${#args[@]}" -ge 2 ] || die "$1 braucht einen Wert (z. B. $1 ...)"
    [[ "${args[1]}" != --* ]] || die "$1 braucht einen Wert, kein Flag (bekommen: ${args[1]})"
  }
  while [[ ${#args[@]} -gt 0 ]]; do
    case "${args[0]}" in
      --id|--ctid|-ctid) need_val --id;       CT_ID="${args[1]}"; CT_ID_SET=1; args=("${args[@]:2}") ;;
      --hostname)       need_val --hostname; CT_HOSTNAME="${args[1]}"; args=("${args[@]:2}") ;;
      --storage)        need_val --storage;  CT_STORAGE="${args[1]}"; args=("${args[@]:2}") ;;
      --cores)          need_val --cores;    CT_CORES="${args[1]}"; CORES_SET=1; args=("${args[@]:2}") ;;
      --memory)         need_val --memory;   CT_MEMORY="${args[1]}"; MEMORY_SET=1; args=("${args[@]:2}") ;;
      --swap)           need_val --swap;     CT_SWAP="${args[1]}"; args=("${args[@]:2}") ;;
      --rootfs)         need_val --rootfs;   CT_ROOTFS="${args[1]}"; ROOTFS_SET=1; args=("${args[@]:2}") ;;
      --bridge)         need_val --bridge;   CT_BRIDGE="${args[1]}"; args=("${args[@]:2}") ;;
      --ip)             need_val --ip;       CT_IP="${args[1]}"; args=("${args[@]:2}") ;;
      --port)           need_val --port;     WEB_PORT="${args[1]}"; args=("${args[@]:2}") ;;
      --api-token)      need_val --api-token; API_TOKEN="${args[1]}"; args=("${args[@]:2}") ;;
      --ref)            need_val --ref;      SOURCE_REF="${args[1]}"; args=("${args[@]:2}") ;;
      --update)         MODE="update"; args=("${args[@]:1}") ;;
      --uninstall)      MODE="uninstall"; args=("${args[@]:1}") ;;
      --status)         MODE="status"; args=("${args[@]:1}") ;;
      --cron)           USE_CRON=1; args=("${args[@]:1}") ;;
      --ollama)         INSTALL_OLLAMA=1; args=("${args[@]:1}") ;;
      --no-ollama)      INSTALL_OLLAMA=0; args=("${args[@]:1}") ;;
      --yes|-y)         ASSUME_YES=1; args=("${args[@]:1}") ;;
      --non-interactive) NON_INTERACTIVE=1; ASSUME_YES=1; args=("${args[@]:1}") ;;
      --debug)          DEBUG=1; args=("${args[@]:1}") ;;
      --help|-h)        usage ;;
      *)                die "Unbekannte Option: ${args[0]} (--help für Hilfe)" ;;
    esac
  done

  if [ "$DEBUG" -eq 1 ]; then
    set -x
  fi
}

trap 'on_error $? $LINENO "$BASH_COMMAND"' ERR

require_host_prereqs() {
  local missing=()
  for tool in pct pveam pvesm pvesh wget tar awk grep sed sha256sum; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  (( ${#missing[@]} == 0 )) || die "Fehlende Werkzeuge auf dem Proxmox-Host: ${missing[*]}"
  [ "$EUID" -eq 0 ] || die "Bitte als root ausführen."
}

find_ct_by_hostname() {
  # pct list: "VMID Status Lock Name" – der Hostname steht im LETZTEN Feld.
  # Hostnamen sind in PVE nicht eindeutig: bei >1 Treffer abbrechen statt
  # still den ersten (falschen) Container zu treffen.
  local ids
  ids="$(pct list 2>/dev/null | awk -v h="$CT_HOSTNAME" 'NR>1 && $NF==h {print $1}')"
  if [ "$(printf '%s\n' "$ids" | grep -c .)" -gt 1 ]; then
    die "Mehrere Container mit Hostname '$CT_HOSTNAME': $(printf '%s ' $ids)-- bitte per --hostname eindeutig machen oder direkt per --id arbeiten"
  fi
  printf '%s\n' "$ids" | head -1
}

next_free_ctid() {
  if [ -n "$CT_ID" ]; then echo "$CT_ID"; return; fi
  pvesh get /cluster/nextid 2>/dev/null || {
    local max
    max=$(pct list 2>/dev/null | awk 'NR>1 {print $1}' | sort -n | tail -1)
    echo $(( ${max:-100} + 1 ))
  }
}

storage_status_json() {
  # Freiraum über die PVE-API (JSON, Feld "avail"/"total" in Bytes) statt
  # Tabellen-Spaltenindex: ob pvesm-status-Datenzeilen (KiB) tragen, ist
  # versionsabhängig. Ausgabe: "<avail_bytes> <total_bytes>" oder Exit 1.
  local storage=$1 node json avail total
  node="$(hostname 2>/dev/null || echo pve)"
  json="$(pvesh get "/nodes/${node}/storage/${storage}/status" --output-format json 2>/dev/null \
    | tr -d '[:space:]' || true)"
  avail="$(printf '%s' "$json" | grep -oE '"avail"[^0-9]*[0-9]+' | grep -oE '[0-9]+$' | head -n 1 || true)"
  total="$(printf '%s' "$json" | grep -oE '"total"[^0-9]*[0-9]+' | grep -oE '[0-9]+$' | head -n 1 || true)"
  [[ "$avail" =~ ^[0-9]+$ ]] || return 1
  echo "${avail} ${total:-0}"
}

storage_has_rootdir() {
  # Prüft in /etc/pve/storage.cfg, ob ein Storage content=rootdir anbietet.
  # Exit 0 = ja, 1 = nein (cfg lesbar), 2 = cfg nicht lesbar/unbekannt.
  local storage=$1 cfg="${PVE_STORAGE_CFG:-/etc/pve/storage.cfg}"
  [ -r "$cfg" ] || return 2
  awk -v want="$storage" '
    /^[^[:space:]#]/ { found = ($2 == want) }
    found && /^[[:space:]]*content/ {
      n = split($2, a, ",")
      for (i = 1; i <= n; i++) if (a[i] == "rootdir") ok = 1
    }
    END { exit(ok ? 0 : 1) }
  ' "$cfg"
}

pick_storage() {
  # 1) explizit per --storage vorgegeben → Existenz gegen pvesm prüfen
  if [ -n "$CT_STORAGE" ]; then
    pvesm_names="$(pvesm status 2>/dev/null | awk '{print $1}')"
    if grep -qx -- "$CT_STORAGE" <<< "$pvesm_names"; then
      echo "$CT_STORAGE"
      return
    fi
    die "Storage '$CT_STORAGE' existiert nicht auf diesem Host – bitte --storage korrigieren (pvesm status)"
  fi

  local need=$(( CT_ROOTFS * 1073741824 ))
  local thin="" dir="" name type info avail total reserve quarter
  local -a thin_candidates=() other_candidates=()
  local listing cand

  # 2) Kandidaten mit content=rootdir über pvesm status (aktive, container-
  #    taugliche Typen). pvesm status hat keine Content-Spalte, --content
  #    rootdir filtert serverseitig. Ältere PVE-Versionen kennen den Filter
  #    nicht zuverlässig → Fallback auf die ungefilterte Liste; zusätzlich
  #    wird gegen storage.cfg geprüft, dass rootdir wirklich enthalten ist.
  listing="$(pvesm status --content rootdir 2>/dev/null || true)"
  if [ "$(printf '%s\n' "$listing" | grep -c . || true)" -le 1 ]; then
    listing="$(pvesm status 2>/dev/null || true)"
  fi
  while IFS='|' read -r name type; do
    [ -n "$name" ] || continue
    if [ -r "${PVE_STORAGE_CFG:-/etc/pve/storage.cfg}" ] && ! storage_has_rootdir "$name"; then
      continue
    fi
    case "$type" in
      lvmthin|zfspool|zfs|btrfs) thin_candidates+=("$name|$type") ;;
      dir|lvm|rbd|cephfs|nfs|cifs) other_candidates+=("$name|$type") ;;
    esac
  done < <(printf '%s\n' "$listing" | awk 'NR>1 && $3=="active" && ($2 ~ /^(lvmthin|zfspool|zfs|btrfs|dir|lvm|rbd|cephfs|nfs|cifs)$/) {print $1"|"$2}')

  # 3) Thin-Pools zuerst, aber nur mit Reserve (mind. 25 % bzw. 5 GB müssen
  #    frei bleiben), danach dir/lvm mit genügend Platz. Reicht nirgends
  #    genug, wird vor pct create abgebrochen.
  for cand in ${thin_candidates[@]+"${thin_candidates[@]}"} ${other_candidates[@]+"${other_candidates[@]}"}; do
    name="${cand%%|*}"; type="${cand##*|}"
    info="$(storage_status_json "$name" || true)"
    avail="${info%% *}"; total="${info##* }"
    if [[ ! "$avail" =~ ^[0-9]+$ ]]; then
      # Keine API-Auskunft (pvesh-Fehler): als Notnagel merken; die
      # Freiraum-Prüfung warnt dann statt abzubrechen.
      [ -z "$dir" ] && dir="$name"
      continue
    fi
    case "$type" in
      lvmthin|zfspool|zfs|btrfs)
        reserve=$(( 5 * 1073741824 ))
        if [[ "$total" =~ ^[0-9]+$ ]] && [ "$total" -gt 0 ]; then
          quarter=$(( total / 4 ))
          [ "$quarter" -gt "$reserve" ] && reserve=$quarter
        fi
        if [ "$avail" -ge $(( need + reserve )) ]; then thin="$name"; break; fi
        ;;
      *)
        if [ "$avail" -ge "$need" ]; then dir="$name"; break; fi
        ;;
    esac
  done
  name="${thin:-$dir}"
  [ -n "$name" ] || die "Kein Storage mit genügend freiem Platz für ${CT_ROOTFS} GB gefunden (Thin-Pools brauchen 25 %/5 GB Reserve; pvesm status prüfen oder --storage <name>)"
  echo "$name"
}

pick_template_storage() {
  # Erstes Storage mit content=vztmpl aus storage.cfg, sonst "local".
  local cfg="${PVE_STORAGE_CFG:-/etc/pve/storage.cfg}" s=""
  if [ -n "${TMPL_STORAGE:-}" ]; then echo "$TMPL_STORAGE"; return; fi
  if [ -r "$cfg" ]; then
    s="$(awk '
      /^[^[:space:]#]/ { name = $2 }
      /^[[:space:]]*content/ && name != "" {
        n = split($2, a, ",")
        for (i = 1; i <= n; i++) if (a[i] == "vztmpl") { print name; found = 1; exit }
      }' "$cfg")"
  fi
  echo "${s:-local}"
}

pick_template() {
  local arch ref tpl storage
  arch="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
  storage="${TMPL_STORAGE:-$(pick_template_storage)}"
  ref="$(pveam list "$storage" 2>/dev/null \
        | grep -oE "vztmpl/debian-1[23]-standard[^ ]*_${arch}\.tar\.zst" \
        | sort -rV | head -1 || true)"
  if [ -z "$ref" ]; then
    msg_info "Kein passendes Debian-Template auf '$storage' – aktualisiere Katalog und lade herunter"
    pveam update || msg_warn "pveam update fehlgeschlagen – versuche Download trotzdem"
    # Exakter Katalogname (versionsbehaftet, z. B. debian-13-standard_13.0_amd64.tar.zst);
    # ein nackter Name ohne Version matcht nicht sicher.
    tpl="$(pveam available --section system 2>/dev/null \
          | grep -oE "debian-1[23]-standard[^ ]*_${arch}\.tar\.zst" \
          | sort -rV | head -1 || true)"
    [ -n "$tpl" ] || die "Kein Debian-Template im pveam-Katalog gefunden (Arch: $arch). 'pveam available' prüfen"
    pveam download "$storage" "$tpl" || die "pveam download $storage $tpl fehlgeschlagen (s. o.)"
    ref="$(pveam list "$storage" 2>/dev/null \
          | grep -oE "vztmpl/debian-1[23]-standard[^ ]*_${arch}\.tar\.zst" \
          | sort -rV | head -1 || true)"
  fi
  [ -n "$ref" ] || die "Kein Debian-Template gefunden; Storage '$storage' auf content=vztmpl prüfen (pveam list $storage)"
  echo "${storage}:$ref"
}

validate_install_inputs() {
  local ok=1
  in_range() { [[ "$2" =~ ^[0-9]+$ ]] && [ "$2" -ge "$3" ] && [ "$2" -le "$4" ]; }
  in_range x "$CT_ID" 100 999999999       || { msg_error "Ungültige Container-ID (100-999999999): '$CT_ID'"; ok=0; }
  in_range x "$CT_CORES" 1 64             || { msg_error "Ungültige Core-Zahl (1-64): '$CT_CORES'"; ok=0; }
  in_range x "$CT_MEMORY" 128 1048576     || { msg_error "Ungültiges RAM-Limit (128-1048576 MB): '$CT_MEMORY'"; ok=0; }
  in_range x "$CT_SWAP" 0 16384           || { msg_error "Ungültiger Swap (0-16384 MB): '$CT_SWAP'"; ok=0; }
  in_range x "$CT_ROOTFS" 1 1024          || { msg_error "Ungültige Diskgröße (1-1024 GB): '$CT_ROOTFS'"; ok=0; }
  in_range x "$WEB_PORT" 1 65535          || { msg_error "Ungültiger Port (1-65535): '$WEB_PORT'"; ok=0; }
  [[ "$CT_HOSTNAME" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] && [ "${#CT_HOSTNAME}" -le 63 ] \
    || { msg_error "Ungültiger Hostname: '$CT_HOSTNAME'"; ok=0; }
  [[ "$CT_BRIDGE" =~ ^[A-Za-z0-9_.-]+$ ]] || { msg_error "Ungültiger Bridge-Name: '$CT_BRIDGE'"; ok=0; }
  { [ -z "$CT_IP" ] || [ "$CT_IP" = "dhcp" ] \
    || [[ "$CT_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/([0-9]|[12][0-9]|3[0-2])$ ]] \
    || [[ "$CT_IP" =~ ^[0-9A-Fa-f:]+/[0-9]{1,3}$ ]]; } \
    || { msg_error "Ungültige IP (CIDR oder dhcp): '$CT_IP'"; ok=0; }
  [[ "$UNPRIVILEGED" == 0 || "$UNPRIVILEGED" == 1 ]] || { msg_error "UNPRIVILEGED muss 0 oder 1 sein: '$UNPRIVILEGED'"; ok=0; }
  [[ "$TZ_NAME" =~ ^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*$ ]] || { msg_error "Ungültige Zeitzone: '$TZ_NAME'"; ok=0; }
  [[ -z "$API_TOKEN" || "$API_TOKEN" =~ ^[^[:space:]]+$ ]] || { msg_error "API-Token darf keine Leerzeichen enthalten"; ok=0; }
  [[ "$SOURCE_REF" =~ ^[A-Za-z0-9._/-]+$ ]] || { msg_error "Ungültige Quell-Referenz: '$SOURCE_REF'"; ok=0; }
  [ "$ok" -eq 1 ] || die "Eingaben ungültig – bitte korrigieren (--help)"
}

prompt_value() {
  # Fragt im Terminal mit Default ab und wiederholt bei ungültigem Muster.
  # Ergebnis steht in PROMPT_RESULT (keine Subshell, damit read am TTY bleibt).
  local label=$1 default=$2 pattern=$3 value
  while :; do
    read -r -p "${label} [${default}]: " value || value=""
    value="${value:-$default}"
    if [[ "$value" =~ $pattern ]]; then PROMPT_RESULT="$value"; return 0; fi
    msg_warn "Ungültige Eingabe '$value' – bitte erneut."
  done
}

prompt_install_settings() {
  # Nur bei TTY und ohne --non-interactive: ID, CPU, RAM, Disk, unprivileged
  # und optionale statische IP abfragen (Enter = Default/Flag-Wert).
  local default_id=$1
  echo "Interaktive Einrichtung – Enter übernimmt den Wert in Klammern."
  if [ "$CT_ID_SET" -eq 0 ]; then
    prompt_value "Container-ID (100-999999999)" "$default_id" '^[0-9]{3,9}$'
    CT_ID="$PROMPT_RESULT"
    CT_ID_SET=1
  fi
  if [ "$CORES_SET" -eq 0 ]; then
    prompt_value "vCPU-Kerne (1-64)" "$CT_CORES" '^[0-9]{1,2}$'
    CT_CORES="$PROMPT_RESULT"
  fi
  if [ "$MEMORY_SET" -eq 0 ]; then
    prompt_value "RAM in MB (128-1048576)" "$CT_MEMORY" '^[0-9]{3,7}$'
    CT_MEMORY="$PROMPT_RESULT"
  fi
  if [ "$ROOTFS_SET" -eq 0 ]; then
    prompt_value "Disk in GB (1-1024)" "$CT_ROOTFS" '^[0-9]{1,4}$'
    CT_ROOTFS="$PROMPT_RESULT"
  fi
  prompt_value "Unprivileged? 1=ja, 0=nein" "$UNPRIVILEGED" '^[01]$'
  UNPRIVILEGED="$PROMPT_RESULT"
  prompt_value "Statische IP (CIDR) oder 'dhcp'" "${CT_IP:-dhcp}" '^(dhcp|([0-9]{1,3}\.){3}[0-9]{1,3}/([0-9]|[12][0-9]|3[0-2])|[0-9A-Fa-f:]+/[0-9]{1,3})$'
  CT_IP="$PROMPT_RESULT"
  [ "$CT_IP" = "dhcp" ] && CT_IP=""
  return 0
}

id_is_free() {
  # pct: ct_status==missing und (falls vorhanden) qm kennt die ID nicht.
  [ "$(ct_status "$1")" = "missing" ] || return 1
  if command -v qm >/dev/null 2>&1; then
    qm status "$1" >/dev/null 2>&1 && return 1
  fi
  return 0
}

check_storage_space() {
  # Nicht ermittelbar -> Warnung, kein Abbruch (pvesh-Fehler auf echten Hosts
  # schon vorgekommen: grep/head unter pipefail brechen sonst die Installation ab).
  local storage=$1 info avail_bytes need_bytes
  info="$(storage_status_json "$storage" || true)"
  avail_bytes="${info%% *}"
  [[ "$avail_bytes" =~ ^[0-9]+$ ]] || { msg_warn "Freiraum auf '$storage' nicht ermittelbar – ohne Prüfung weiter"; return 0; }
  need_bytes=$(( CT_ROOTFS * 1073741824 ))
  [ "$avail_bytes" -ge "$need_bytes" ] || die "Storage '$storage' hat nur $((avail_bytes/1073741824)) GB frei, benötigt werden ${CT_ROOTFS} GB (pvesm status prüfen)"
}

ct_status() {
  # Wertet pct status robust aus: "running", "stopped" oder "missing".
  # Exit-Code 2 (stopped/missing) wird mit || true entschaerft, damit die
  # ERR-Falle (set -o pipefail) nicht vor der Auswertung feuert.
  # 2>&1: manche PVE-Versionen melden den Status/die Fehlermeldung nur auf stderr.
  local id=$1 out
  out="$(pct status "$id" 2>&1 || true)"
  case "$out" in
    *"does not exist"*|*"not exist"*|*"No such"*) echo "missing" ;;
    *) printf '%s\n' "$out" | awk 'NR==1 {print $2}' ;;
  esac
}

verify_ct_started() {
  local id=$1 status
  status="$(ct_status "$id")"
  if [ "$status" = "running" ]; then
    msg_ok "Container $id läuft"
    return 0
  fi
  if [ "$status" = "missing" ]; then
    die "Container $id existiert nicht auf diesem Host (nodes/$(hostname)/lxc/$id.conf fehlt). pct list prüfen – falls der Container gelöscht wurde, frisch installieren (ohne --update)."
  fi
  msg_info "Container $id ist nicht aktiv (Status: ${status:-unbekannt}) – starte ihn"
  pct start "$id" || die "pct start $id ist fehlgeschlagen"
  local _ waited=0
  for _ in $(seq 1 30); do
    status="$(ct_status "$id")"
    [ "$status" = "running" ] && break
    [ "$status" = "missing" ] && die "Container $id ist während des Starts verschwunden (Config fehlt)"
    sleep 2
    waited=$((waited + 2))
  done
  [ "$status" = "running" ] || die "Container $id läuft auch ${waited}s nach pct start nicht (Status: ${status:-unbekannt})"
  msg_ok "Container $id läuft"
}

wait_ct_network() {
  local id=$1
  for _ in $(seq 1 30); do
    if pct exec "$id" -- getent hosts deb.debian.org >/dev/null 2>&1; then
      msg_ok "Netz im Container erreichbar"
      return 0
    fi
    sleep 2
  done
  die "Container $id bekommt keinen Netzwerkzugang (DNS/DHCP prüfen)"
}

do_status() {
  local id
  id="$(find_ct_by_hostname)"
  if [ -z "$id" ]; then msg_warn "Kein Container '$CT_HOSTNAME' vorhanden"; exit 0; fi
  echo "Container: $id"
  pct status "$id" || true
  local ip
  ip="$(pct exec "$id" -- hostname -I 2>/dev/null | awk '{print $1}')"
  echo "IP: ${ip:-unbekannt}"
  local port
  port="$(pct exec "$id" -- sh -c 'sed -n "s/^DOMAINRADAR_PORT=//p" /opt/domainradar/.env 2>/dev/null | head -1' 2>/dev/null || true)"
  echo "Web-UI: http://${ip:-<ip>}:${port:-$WEB_PORT}"
  printf 'domainradar-api: '
  pct exec "$id" -- systemctl is-active domainradar-api 2>/dev/null || echo "inaktiv/nicht erreichbar"
}

do_uninstall() {
  local id
  id="$(find_ct_by_hostname)"
  [ -n "$id" ] || die "Kein Container '$CT_HOSTNAME' vorhanden"
  # Schutz gegen Verwechslung: Description muss DomainRadar ausweisen
  # (pct create setzt sie); fremde Container werden nicht gelöscht.
  if ! grep -qi '^description:.*domainradar' <<< "$(pct config "$id" 2>/dev/null)"; then
    die "Container $id ('$CT_HOSTNAME') sieht nicht nach DomainRadar aus (Description-Marker fehlt) – Abbruch. Manuell prüfen: pct config $id"
  fi
  if [ "$ASSUME_YES" -ne 1 ]; then
    read -r -p "Container $id ($APP_NAME) wirklich löschen? [j/N] " reply
    case "$reply" in j|ja|J|Ja|YES|yes|y) ;; *) echo "Abbruch."; exit 0 ;; esac
  fi
  pct stop "$id" >/dev/null 2>&1 || true
  pct destroy "$id" --purge || die "Container $id konnte nicht gelöscht werden (HA/Backup-Verweise mit --purge entfernt)"
  msg_ok "Container $id gelöscht"
}

do_install() {
  local existing ctid storage template
  existing="$(find_ct_by_hostname)"
  if [ -n "$existing" ]; then
    if [ "$CT_ID_SET" -eq 1 ] && [ "$CT_ID" != "$existing" ]; then
      die "Container '$CT_HOSTNAME' existiert bereits als $existing, aber --id $CT_ID wurde angegeben – bitte Hostname/ID korrigieren (nichts geändert)"
    fi
    msg_info "Container '$CT_HOSTNAME' existiert bereits ($existing) – Update-Modus"
    MODE="update"
    CT_ID="$existing"
  fi
  if [ "$MODE" = "update" ] && [ -z "$existing" ]; then
    die "Kein Container '$CT_HOSTNAME' gefunden – --update braucht eine bestehende Installation (ohne --update neu installieren oder --hostname/--id prüfen)"
  fi

  ctid="${CT_ID:-$(next_free_ctid)}"
  # Nur stdin-TTY prüfen: stdout läuft wegen des Log-Teess (exec > >(tee …))
  # immer über eine Pipe und wäre nie ein TTY.
  if [ "$MODE" = "install" ] && [ "$NON_INTERACTIVE" -ne 1 ] && [ -t 0 ]; then
    prompt_install_settings "$ctid"
    ctid="${CT_ID:-$(next_free_ctid)}"
  fi
  CT_ID="$ctid"  # für on_error sichtbar
  validate_install_inputs

  if [ "$MODE" = "update" ]; then
    msg_info "Aktualisiere Container $ctid"
  else
    id_is_free "$ctid" || die "Container-ID $ctid ist bereits belegt (pct/qm list prüfen oder --id wählen)"
    storage="$(pick_storage)"
    [ -n "$storage" ] || die "Kein geeignetes Storage gefunden – bitte --storage <name> angeben"
    check_storage_space "$storage"
    template="${CT_TEMPLATE:-$(pick_template)}"
    msg_info "Erstelle Container $ctid (Storage: $storage, rootfs ${CT_ROOTFS} GB)"
    pct create "$ctid" "$template" \
      --hostname "$CT_HOSTNAME" \
      --cores "$CT_CORES" \
      --memory "$CT_MEMORY" \
      --swap "$CT_SWAP" \
      --rootfs "${storage}:${CT_ROOTFS}" \
      --net0 "name=eth0,bridge=${CT_BRIDGE},ip=${CT_IP:-dhcp},firewall=0" \
      --features "nesting=1,keyctl=1" \
      --unprivileged "$UNPRIVILEGED" \
      --onboot 1 \
      --start 1 \
      --description "${APP_NAME} - Radar fuer neue .de-Domains (Web-UI auf Port ${WEB_PORT})" \
      --tags "domainradar" || die "pct create fehlgeschlagen"
    # PVE 9 ignoriert --onboot 1 bei pct create in manchen Konstellationen –
    # explizit setzen und die Config prüfen, statt sich auf das Flag zu verlassen.
    pct set "$ctid" --onboot 1 || die "pct set $ctid --onboot 1 fehlgeschlagen"
    if ! pct config "$ctid" 2>/dev/null | grep -qE '^onboot: 1$'; then
      die "onboot=1 ist nach pct set nicht in 'pct config $ctid' sichtbar"
    fi
    msg_ok "Container $ctid erstellt (onboot=1 geprüft)"
  fi

  verify_ct_started "$ctid"
  wait_ct_network "$ctid"

  msg_info "Lade Quellcode (Ref: $SOURCE_REF)"
  # Bewusst global (nicht `local`): die EXIT-Falle läuft erst nach dem Ende
  # dieser Funktion und würde eine lokale Variable nicht mehr sehen.
  STAGE_DIR="$(mktemp -d)"
  stage="$STAGE_DIR"
  trap cleanup_stage EXIT
  trap 'cleanup_stage; exit 130' INT
  trap 'cleanup_stage; exit 143' TERM

  # EIN Tarball fuer Inner-Skript + Source (identischer Snapshot).
  # Optional zusaetzlich absichern: DOMAINRADAR_SHA256=<hex> sha256sum -c.
  local tarball="$stage/src.tar.gz" ok=0 url
  for url in "https://codeload.github.com/HatchetMan111/DomainRadar/tar.gz/${SOURCE_REF}" \
             "https://github.com/HatchetMan111/DomainRadar/archive/${SOURCE_REF}.tar.gz"; do
    msg_info "Lade $url"
    if wget --timeout=30 --tries=2 -O "$tarball" "$url"; then ok=1; break; fi
    msg_warn "Download fehlgeschlagen: $url"
  done
  [ "$ok" -eq 1 ] || die "Konnte Quellcode (Ref '$SOURCE_REF') nicht von GitHub laden"
  if [ -n "${DOMAINRADAR_SHA256:-}" ]; then
    printf '%s  %s\n' "$DOMAINRADAR_SHA256" "$tarball" | sha256sum -c - >/dev/null \
      || die "SHA256-Prüfung des Quell-Tarballs fehlgeschlagen (DOMAINRADAR_SHA256)"
    msg_ok "SHA256 geprüft"
  fi

  msg_info "Übertrage Dateien in Container $ctid"
  local work="$stage/work"
  mkdir -p "$work"
  tar -xzf "$tarball" --no-same-owner --no-same-permissions -C "$work" --strip-components=1 \
    || die "Entpacken des Quell-Tarballs fehlgeschlagen"
  [ -f "$work/install/domainradar-inner.sh" ] || die "Tarball ohne install/domainradar-inner.sh (Ref '$SOURCE_REF'?)"
  cp "$work/install/domainradar-inner.sh" "$stage/inner.sh"
  local marker
  marker="$(grep -oE 'DOMAINRADAR-INNER-VERSION [0-9]+' "$stage/inner.sh" | awk '{print $2}' | tail -1)"
  [ "$marker" = "$EXPECTED_INNER_VERSION" ] \
    || die "Inner-Skript-Version passt nicht: erwartet $EXPECTED_INNER_VERSION, gefunden '${marker:-keine}' (Ref '$SOURCE_REF') – Outer und Inner aus derselben Version installieren"

  # pct push ist bei Verzeichnissen unzuverlaessig (legt das Ziel teils als
  # Datei an, teils bricht es ohne Zielverzeichnis ab). Deshalb deterministisch:
  # ein Tarball pushen und im Container entpacken.
  # Staging-Verzeichnis frisch aufbauen: fruehere (evtl. kaputte) Pushes liegen lassen.
  pct exec "$ctid" -- sh -c 'rm -rf /root/domainradar-src && mkdir -p /root/domainradar-src' || die "Konnte /root/domainradar-src in Container $ctid nicht anlegen"
  tar -czf "$stage/payload.tar.gz" -C "$work" src web systemd requirements.txt || die "Payload-Tarball packen fehlgeschlagen"
  pct push "$ctid" "$stage/payload.tar.gz" /root/domainradar-payload.tar.gz --perms 0644 >/dev/null || die "pct push (payload.tar.gz) nach Container $ctid fehlgeschlagen"
  pct exec "$ctid" -- tar -xzf /root/domainradar-payload.tar.gz -C /root/domainradar-src || die "Entpacken des Payloads in Container $ctid fehlgeschlagen"
  pct exec "$ctid" -- rm -f /root/domainradar-payload.tar.gz || true
  pct push "$ctid" "$stage/inner.sh" /root/domainradar-inner.sh --perms 0700 >/dev/null || die "pct push (inner.sh) nach Container $ctid fehlgeschlagen"

  msg_info "Führe Installation im Container aus"
  LOG_FILE="${LOG_FILE:-/tmp/domainradar-install.log}"
  if ! pct exec "$ctid" -- env \
      APP_PORT="$WEB_PORT" \
      INSTALL_OLLAMA="$INSTALL_OLLAMA" \
      DOMAINRADAR_API_TOKEN="$API_TOKEN" \
      TZ="$TZ_NAME" \
      bash -c "set -o pipefail; bash /root/domainradar-inner.sh 2>&1 | tee /var/log/domainradar-setup.log"
  then
    msg_error "Inneres Skript fehlgeschlagen – Details siehe oben"
    [ "$DEBUG" -eq 1 ] || msg_error "Erneut mit --debug starten für bash -x"
    exit 1
  fi

  if [ "$USE_CRON" -eq 1 ]; then
    msg_info "Richte cron statt systemd-Timern ein"
    pct exec "$ctid" -- bash -c "for t in collect enrich classify changes; do systemctl disable --now domainradar-\$t.timer; done" \
      || die "systemd-Timer konnten nicht deaktiviert werden – Cron-Modus wäre inkonsistent (Doppelstarts)"
    pct exec "$ctid" -- bash -c "cat > /etc/cron.d/domainradar <<'EOF'
*/5 * * * * domainradar /opt/domainradar/venv/bin/python -m domainradar.collector >> /var/log/domainradar.log 2>&1
*/10 * * * * domainradar /opt/domainradar/venv/bin/python -m domainradar.enricher >> /var/log/domainradar.log 2>&1
0 3 * * * domainradar /opt/domainradar/venv/bin/python -m domainradar.classifier >> /var/log/domainradar.log 2>&1
0 5 * * 1 domainradar /opt/domainradar/venv/bin/python -m domainradar.changes >> /var/log/domainradar.log 2>&1
EOF
chmod 644 /etc/cron.d/domainradar" || die "cron-Datei im Container konnte nicht geschrieben werden"
  elif [ "$MODE" = "update" ]; then
    # Frueherer --cron-Lauf darf nicht mit (vom Inner reaktivierten)
    # systemd-Timern doppelt laufen:
    pct exec "$ctid" -- rm -f /etc/cron.d/domainradar || true
  fi

  # Effektiven Token für Verifikation/Summary bestimmen: bei --update ohne
  # --api-token greift der in der .env erhaltene bestehende Token.
  ACTIVE_API_TOKEN="$(pct exec "$ctid" -- sh -c 'sed -n "s/^DOMAINRADAR_API_TOKEN=//p" /opt/domainradar/.env 2>/dev/null | head -1' 2>/dev/null || true)"
  [ -n "$API_TOKEN" ] && ACTIVE_API_TOKEN="$API_TOKEN"

  verify_installation "$ctid"

  local ip
  ip="$(pct exec "$ctid" -- hostname -I 2>/dev/null | awk '{print $1}')"
  echo
  msg_ok "Fertig."
  echo
  echo "  Web-UI:    http://${ip:-<container-ip>}:$WEB_PORT"
  echo "  API:       http://${ip:-<container-ip>}:$WEB_PORT/api/stats"
  echo "  Projekt:   $REPO_URL"
  echo "  Container: $ctid  (Hostname: $CT_HOSTNAME)"
  echo "  Logs:      pct exec $ctid -- journalctl -u domainradar-collect -n 30"
  echo
  if [ -n "$ACTIVE_API_TOKEN" ]; then
    msg_ok "API-Schutz aktiv: Bearer-Token gesetzt (DOMAINRADAR_API_TOKEN)"
    echo "  Token:     in /opt/domainradar/.env (DOMAINRADAR_API_TOKEN) – im Browser auf der Einstellungsseite eintragen"
  else
    msg_warn "Die Web-UI hat KEINE Authentifizierung und bindet an 0.0.0.0."
    msg_warn "Nicht aus dem Internet erreichbar machen – API-Keys stehen in den Einstellungen."
    msg_warn "Absichern: --api-token <token> setzen oder Token auf der Einstellungsseite eintragen."
  fi
  echo
}

verify_installation() {
  local id=$1
  msg_info "Verifiziere Installation"

  if ! pct exec "$id" -- systemctl is-active --quiet domainradar-api; then
    msg_error "Service domainradar-api läuft nicht"
    pct exec "$id" -- journalctl -u domainradar-api -n 30 --no-pager >&2 || true
    die "Verifikation fehlgeschlagen"
  fi
  msg_ok "Service domainradar-api ist aktiv"

  # uvicorn braucht einen Moment – 15 s Geduld statt sofortigem Fehlschlag.
  # Ist ein Bearer-Token gesetzt, braucht auch /api/health den Header.
  local code="" _
  local -a auth_hdr=()
  local tok="${ACTIVE_API_TOKEN:-$API_TOKEN}"
  [ -n "$tok" ] && auth_hdr=(-H "Authorization: Bearer $tok")
  for _ in $(seq 1 15); do
    code="$(pct exec "$id" -- curl -s -o /dev/null -w '%{http_code}' -m 4 "${auth_hdr[@]}" "http://127.0.0.1:$WEB_PORT/api/health" 2>/dev/null || true)"
    [ "$code" = "200" ] && break
    sleep 1
  done

  if [ "$code" = "200" ]; then
    msg_ok "Web-UI antwortet (HTTP 200 auf Port $WEB_PORT)"
    # Auch die Container-IP testen: ein Bind auf 127.0.0.1 ist innen grün,
    # von außen aber nicht erreichbar.
    local lan_ip="" code_lan="" _
    lan_ip="$(pct exec "$id" -- hostname -I 2>/dev/null | awk '{print $1}')"
    if [ -n "$lan_ip" ] && [ "$lan_ip" != "127.0.0.1" ]; then
      for _ in $(seq 1 10); do
        code_lan="$(pct exec "$id" -- curl -s -o /dev/null -w '%{http_code}' -m 4 "${auth_hdr[@]}" "http://$lan_ip:$WEB_PORT/api/health" 2>/dev/null || true)"
        [ "$code_lan" = "200" ] && break
        sleep 1
      done
      if [ "$code_lan" = "200" ]; then
        msg_ok "Web-UI auch über Container-IP erreichbar (http://$lan_ip:$WEB_PORT)"
      else
        msg_error "Web-UI antwortet auf 127.0.0.1, aber nicht auf $lan_ip (HTTP ${code_lan:-keine Antwort}) – API lauscht nur lokal? DOMAINRADAR_HOST prüfen"
        die "Verifikation fehlgeschlagen"
      fi
    fi
  else
    msg_error "Web-UI antwortet nicht (HTTP ${code:-keine Antwort})"
    pct exec "$id" -- journalctl -u domainradar-api -n 30 --no-pager >&2 || true
    die "Verifikation fehlgeschlagen"
  fi

  if [ "$USE_CRON" -eq 1 ]; then
    if pct exec "$id" -- grep -q "domainradar.collector" /etc/cron.d/domainradar 2>/dev/null; then
      msg_ok "Cron-Zeitplan aktiv (/etc/cron.d/domainradar)"
    else
      die "Cron-Modus gewählt, aber /etc/cron.d/domainradar fehlt/unvollständig im Container"
    fi
    return 0
  fi
  # Ohne aktive Timer passiert nach dem ersten Lauf nichts mehr
  local t active=0
  for t in collect enrich classify changes; do
    if pct exec "$id" -- systemctl is-enabled --quiet "domainradar-$t.timer" 2>/dev/null; then
      active=$((active+1))
    else
      msg_warn "Timer domainradar-$t.timer ist nicht aktiviert"
    fi
  done
  if [ "$active" -eq 4 ]; then
    msg_ok "Alle 4 Zeitpläne aktiv (collect, enrich, classify, changes)"
  else
    die "Nur $active/4 systemd-Timer aktiv – Zeitpläne prüfen: pct exec $id -- systemctl list-timers 'domainradar-*'"
  fi
}

main() {
  parse_args "$@"
  # Host-Log wirklich schreiben (on_error liest/tailt es).
  : >>"$LOG_FILE" 2>/dev/null || LOG_FILE="/tmp/${APP_NAME}-install-$(date +%s).log"
  exec > >(tee -a "$LOG_FILE") 2>&1
  header

  # Werkzeuge zuerst prüfen – auch --status und --uninstall brauchen pct.
  # Ohne das würde `pct list | awk` mit 127 abbrechen, bevor die saubere
  # Meldung überhaupt möglich ist.
  require_host_prereqs

  case "$MODE" in
    status)    do_status; exit 0 ;;
    uninstall) do_uninstall; exit 0 ;;
  esac

  # Einzeiler-Instance-Sperre (nextid/pct create sind nicht reservierend)
  if command -v flock >/dev/null 2>&1; then
    # ACHTUNG: kein `exec 9>file 2>/dev/null` – ein Redirect an `exec`
    # gilt permanent, stderr läge danach für immer auf /dev/null.
    local lock_file="/run/lock/domainradar-install.lock"
    [ -w /run/lock ] || lock_file="/tmp/domainradar-install.lock"
    exec 9>"$lock_file"
    flock -n 9 || die "Ein weiterer DomainRadar-Installer läuft bereits (Lock: $lock_file)"
  fi
  if [ "$INSTALL_OLLAMA" -eq 1 ] && [ "$MODE" = "update" ]; then
    msg_warn "--ollama beim Update ändert keine CT-Ressourcen (explizit dimensionieren: --cores/--memory/--rootfs oder pct set)"
  elif [ "$INSTALL_OLLAMA" -eq 1 ]; then
    msg_info "Ollama aktiv – Container wird leistungsfähiger dimensioniert (explizite --cores/--memory/--rootfs bleiben erhalten)"
    [ "$CORES_SET" -eq 1 ] || CT_CORES=$HEAVY_CORES
    [ "$MEMORY_SET" -eq 1 ] || CT_MEMORY=$HEAVY_RAM
    [ "$ROOTFS_SET" -eq 1 ] || CT_ROOTFS=$HEAVY_DISK
  fi

  do_install
}

main "$@"
