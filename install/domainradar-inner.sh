#!/usr/bin/env bash
# DomainRadar – inneres Installationsskript, läuft im LXC.
# Versions-Marker: DOMAINRADAR-INNER-VERSION 5
set -Eeuo pipefail

# pct exec liefert je nach PVE-Version einen reduzierten PATH – /usr/local/bin
# fehlt dort häufig (npm/node/CLI-Wrapper landen dort).
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

APP_DIR="${APP_DIR:-/opt/domainradar}"
APP_USER="${APP_USER:-domainradar}"
APP_PORT="${APP_PORT:-8477}"
TZ_NAME="${TZ:-Europe/Berlin}"

msg_info() { echo -e " \033[34mℹ\033[0m $*"; }
msg_ok()   { echo -e " \033[32m✓\033[0m $*"; }
msg_error(){ echo -e " \033[31m✗\033[0m $*" >&2; }

[ "$EUID" -eq 0 ] || { msg_error "Inner-Skript muss als root laufen (Aufruf via pct exec)"; exit 1; }

on_error() {
  local rc=$1 line=$2
  msg_error "Fehler im Inner-Skript (Exit $rc, Zeile $line): $BASH_COMMAND"
  exit "$rc"
}
trap 'on_error $? $LINENO' ERR

msg_info "Stelle sicher, dass DNS funktioniert"
dns_ok=0
for _ in 1 2 3 4 5; do
  if getent hosts deb.debian.org >/dev/null 2>&1; then dns_ok=1; break; fi
  sleep 2
done
[ "$dns_ok" -eq 1 ] || { msg_error "Keine DNS-Auflösung für deb.debian.org nach 10s – apt wird scheitern (Netz/DHCP prüfen)"; exit 1; }

# apt-Lock durch apt-daily o. ä.: bis zu 5 Versuche im 10-s-Abstand.
apt_retry() {
  local attempt
  for attempt in 1 2 3 4 5; do
    if "$@"; then return 0; fi
    msg_info "apt belegt/fehlgeschlagen – neuer Versuch in 10 s ($attempt/5)"
    sleep 10
  done
  return 1
}

msg_info "Installiere Pakete"
export DEBIAN_FRONTEND=noninteractive
apt_retry apt-get update -qq
apt_retry apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip sqlite3 curl ca-certificates \
  nodejs npm
apt-get check >/dev/null 2>&1 || { msg_error "apt-get check meldet defekte Abhängigkeiten"; exit 1; }
for pkg in python3 python3-venv python3-pip sqlite3 curl ca-certificates nodejs npm; do
  dpkg -s "$pkg" >/dev/null 2>&1 || { msg_error "Paket '$pkg' fehlt nach apt install – Installation unbrauchbar"; exit 1; }
done
if [ "${INSTALL_OLLAMA:-0}" = "1" ]; then
  msg_info "Installiere Ollama (CPU-Inferenz)"
  curl -fsSL https://ollama.com/install.sh | sh || \
    msg_error "Ollama-Installation fehlgeschlagen (s. o.) – Stufe 1 der Kaskade bleibt aus"
fi

msg_info "Lege Nutzer $APP_USER an"
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
fi

msg_info "App-Dateien nach $APP_DIR"
mkdir -p "$APP_DIR"

# Bestehende Secrets erhalten: ein Update darf einen in der .env hinterlegten
# OPENROUTER_API_KEY / DOMAINRADAR_API_TOKEN nicht stillschweigend löschen.
# MUSS vor dem Bereinigen gelesen werden (.env wird unten entfernt und neu
# geschrieben) – die frühere Reihenfolge (erst löschen, dann lesen) hat die
# Erhaltung wirkungslos gemacht.
EXISTING_OPENROUTER_KEY=""
EXISTING_API_TOKEN=""
if [ -f "$APP_DIR/.env" ]; then
  EXISTING_OPENROUTER_KEY="$(grep -E '^OPENROUTER_API_KEY=' "$APP_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)"
  EXISTING_API_TOKEN="$(grep -E '^DOMAINRADAR_API_TOKEN=' "$APP_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)"
fi

# Nur installerverwaltete Pfade ersetzen (nicht: alles außer data/venv).
# Ältere Installationen können an Stellen, an denen das Repo heute
# Verzeichnisse hat, noch Einzeldateien liegen haben (z. B. 'systemd' als
# Datei durch frühere pct-push-Installationen); rm -rf auf den verwalteten
# Pfaden behebt das, ohne nutzereigene Dateien in $APP_DIR anzufassen.
# Laufzeitdaten (SQLite-DB in data/, venv) bleiben ohnehin unangetastet.
for entry in src web systemd requirements.txt .env; do
  rm -rf -- "${APP_DIR:?}/$entry"
done
mkdir -p "$APP_DIR"/{src,web,data}
[ -d /root/domainradar-src ] || { msg_error "/root/domainradar-src fehlt – Payload nicht übertragen?"; exit 1; }
cp -R /root/domainradar-src/. "$APP_DIR"/

msg_info "Python-Umgebung"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"
# src-Layout ohne Paket-Metadaten (kein pyproject.toml): Paket über .pth-Datei
# im venv sichtbar machen, damit "python -m domainradar.*" aus jedem
# WorkingDirectory funktioniert (systemd-Units, cron, manuelle Läufe).
SITE_PACKAGES="$("$APP_DIR/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
echo "$APP_DIR/src" > "$SITE_PACKAGES/domainradar.pth"

if [ -f "$APP_DIR/web/package.json" ]; then
  msg_info "Baue Web-Oberfläche (React + Vite)"
  cd "$APP_DIR/web"
  if ! npm ci; then
    msg_error "npm ci fehlgeschlagen (s. o.) – versuche npm install"
    npm install
  fi
  npm run build
  cd "$APP_DIR"
  [ -f "$APP_DIR/web/dist/index.html" ] || { msg_error "Web-Build ohne dist/index.html – Installation unbrauchbar"; exit 1; }
else
  msg_error "web/package.json fehlt im Payload – Installation unbrauchbar"
  exit 1
fi

msg_info "Konfiguration (.env)"
# Effektiver API-Token: neuer Wert aus dem Installer-Aufruf, sonst der beim
# Update aus der bestehenden .env erhaltene. Wird auch für den Health-Check
# unten gebraucht (mit Token antwortet /api/health sonst mit 401).
EFFECTIVE_API_TOKEN="${DOMAINRADAR_API_TOKEN:-$EXISTING_API_TOKEN}"
# umask 077: die Datei (Secrets) ist von der ersten Sekunde an 600,
# kein kurzes 644-Fenster zwischen cat und chmod.
( umask 077; cat > "$APP_DIR/.env" <<EOF
DOMAINRADAR_DB=$APP_DIR/data/domainradar.db
DOMAINRADAR_PORT=$APP_PORT
DOMAINRADAR_WEB=$APP_DIR/web/dist
DOMAINRADAR_HOST=${DOMAINRADAR_HOST:-0.0.0.0}
DOMAINRADAR_API_TOKEN=${DOMAINRADAR_API_TOKEN:-$EXISTING_API_TOKEN}
LLM_CHAIN=${LLM_CHAIN:-ollama,openrouter}
OLLAMA_BASE_URL=${OLLAMA_BASE_URL:-http://127.0.0.1:11434/v1}
OLLAMA_MODEL=${OLLAMA_MODEL:-llama3.2:3b}
OPENROUTER_MODEL=${OPENROUTER_MODEL:-deepseek/deepseek-chat}
OPENROUTER_API_KEY=${OPENROUTER_API_KEY:-$EXISTING_OPENROUTER_KEY}
EOF
)
chmod 600 "$APP_DIR/.env"

if [ "${INSTALL_OLLAMA:-0}" = "1" ]; then
  msg_info "Lade Standardmodell (llama3.2:3b)"
  ollama pull "${OLLAMA_MODEL:-llama3.2:3b}" || \
    msg_error "Modell konnte nicht geladen werden (s. o.) – Klassifikation nutzt dann OpenRouter"
fi

msg_info "Berechtigungen"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"

# TZ setzen, BEVOR Timer aktiviert werden, damit OnCalendar-Zeiten stimmen.
# Validierung: kein ".."/absoluter Pfad, Zone muss existieren.
if [ -n "${TZ_NAME:-}" ]; then
  case "$TZ_NAME" in
    *..*|/*) msg_error "Ungültige Zeitzone verworfen: '$TZ_NAME'" ;;
    *)
      if [ -f "/usr/share/zoneinfo/$TZ_NAME" ]; then
        ln -snf "/usr/share/zoneinfo/$TZ_NAME" /etc/localtime
        printf '%s\n' "$TZ_NAME" > /etc/timezone
      else
        msg_error "Zeitzone '$TZ_NAME' nicht gefunden (/usr/share/zoneinfo) – Systemzeit unverändert"
      fi ;;
  esac
fi

msg_info "Systemd-Einheiten"
cp "$APP_DIR/systemd/"*.service "$APP_DIR/systemd/"*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable domainradar-api.service >/dev/null 2>&1
# restart statt enable --now: ein laufender Alt-Prozess würde sonst mit
# altem Code weiterlaufen und das Update wäre faktisch wirkungslos.
systemctl restart domainradar-api.service
for t in collect enrich classify changes; do
  systemctl enable --now "domainradar-$t.timer" >/dev/null 2>&1 || true
done

msg_info "Warte auf API"
api_ok=0
health_curl=(-fs -m 2)
[ -n "$EFFECTIVE_API_TOKEN" ] && health_curl+=(-H "Authorization: Bearer $EFFECTIVE_API_TOKEN")
for _ in $(seq 1 30); do
  if curl "${health_curl[@]}" "http://127.0.0.1:$APP_PORT/api/health" >/dev/null 2>&1; then
    msg_ok "API antwortet auf Port $APP_PORT"
    api_ok=1
    break
  fi
  sleep 1
done
[ "$api_ok" -eq 1 ] || { msg_error "API antwortet nicht auf Port $APP_PORT – Details: journalctl -u domainradar-api"; exit 1; }

# Staging aufräumen (nur nach Erfolg – bei Fehlern bleibt es zur Diagnose liegen)
rm -rf /root/domainradar-src /root/domainradar-inner.sh

msg_ok "Installation abgeschlossen"
