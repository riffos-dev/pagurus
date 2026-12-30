#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
#
# Pagurus Cloud – Installation für Debian, Ubuntu, Linux Mint, Raspberry Pi OS (und Verwandte)
#
#   curl -fsSL https://raw.githubusercontent.com/riffos-dev/pagurus/main/cloud/install.sh | sudo bash
#
# oder aus einem Klon:  sudo ./cloud/install.sh [Befehl] [Optionen]
#
# Befehle:   install (Standard) | update | uninstall | status | logs | plugins
# Optionen:  --docker        mit Docker (Standard): Broker, Cloud, Matter-Bridge, Updater als Container
#            --native        ohne Docker: Python-venv + systemd, Mosquitto aus dem System
#            --plugins LISTE Plugins der Neuinstallation, z. B. matter,history,vision (alle | keine);
#                            ohne Angabe wird gefragt (mit --yes: matter,history). Später: Einstellungen → Plugins
#            --demo          Demo-Geräte einschalten (DEMO=1)
#            --no-matter     ohne Matter-Bridge (wie --plugins ohne matter), dann wird kein Node.js gebraucht
#            --dir PFAD      Installationsordner (Standard /opt/pagurus)
#            --yes           keine Rückfragen, Standardwerte bzw. Umgebungsvariablen nehmen
#            --purge         (uninstall) auch Daten und Einstellungen löschen
# Vorgaben per Umgebung (sonst wird gefragt):
#   CLOUD_PASSWORD, MQTT_USER, MQTT_PASS, PUBLIC_BROKER, WEB_PORT, TZ, DEMO=0/1
#
# Danach gibt es den Befehl  pagurus-cloud  (update, status, logs, uninstall).

set -euo pipefail
trap 'echo "FEHLER: Abbruch in Zeile $LINENO (Befehl: $BASH_COMMAND)" >&2' ERR

REPO_URL="https://github.com/riffos-dev/pagurus.git"
TGZ_URL="https://codeload.github.com/riffos-dev/pagurus/tar.gz/refs/heads/main"
DIR="/opt/pagurus"
MODE=""
CMD="install"
YES=0
PURGE=0
WANT_DEMO=""
MATTER=1
NO_MATTER=0
WANT_PLUGINS=""
SVC_USER="pagurus"
NODE_MAJOR=22

c_ok=$'\e[32m'; c_warn=$'\e[33m'; c_err=$'\e[31m'; c_b=$'\e[1m'; c_0=$'\e[0m'
[ -t 1 ] || { c_ok=""; c_warn=""; c_err=""; c_b=""; c_0=""; }
say()  { echo "${c_b}==>${c_0} $*"; }
ok()   { echo "${c_ok} ✓${c_0} $*"; }
warn() { echo "${c_warn} !${c_0} $*" >&2; }
die()  { echo "${c_err}FEHLER:${c_0} $*" >&2; exit 1; }

TTY=""
if [ -r /dev/tty ] && { : < /dev/tty; } 2>/dev/null; then TTY=/dev/tty; fi

ask() {   # ask VAR "Frage" "Vorgabe"
  local __v="$1" q="$2" d="${3:-}" a=""
  if [ "$YES" = 1 ] || [ -z "$TTY" ]; then printf -v "$__v" '%s' "$d"; return; fi
  read -r -p "$q [${d}]: " a < "$TTY" || true
  printf -v "$__v" '%s' "${a:-$d}"
}
ask_yn() {  # ask_yn "Frage" j|n  -> Rückgabe 0 = ja
  local a d="$2"
  if [ "$YES" = 1 ] || [ -z "$TTY" ]; then a="$d"; else read -r -p "$1 (j/n) [$d]: " a < "$TTY" || true; a="${a:-$d}"; fi
  case "$a" in j*|J*|y*|Y*|1) return 0 ;; *) return 1 ;; esac
}
randpw() { head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "${1:-16}"; }

# ---------------------------------------------------------------- System
check_os() {
  [ "$(id -u)" = 0 ] || die "Bitte mit sudo bzw. als root starten."
  [ -r /etc/os-release ] || die "/etc/os-release fehlt – unbekanntes System."
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_ID="${ID:-}"; OS_LIKE="${ID_LIKE:-}"; OS_NAME="${PRETTY_NAME:-$OS_ID}"
  case " $OS_ID $OS_LIKE " in
    *" debian "*|*" ubuntu "*) ;;
    *) die "Nur für Debian/Ubuntu/Mint und Verwandte (gefunden: $OS_NAME)." ;;
  esac
  command -v apt-get >/dev/null || die "apt-get fehlt."
  command -v systemctl >/dev/null && [ -d /run/systemd/system ] || die "systemd läuft nicht (Container ohne systemd?)."
  say "System: $OS_NAME ($(uname -m))"
}

APT_UPDATED=0
apt_install() {
  local need=() p
  for p in "$@"; do dpkg -s "$p" >/dev/null 2>&1 || need+=("$p"); done
  [ ${#need[@]} -eq 0 ] && return 0
  if [ "$APT_UPDATED" = 0 ]; then apt-get update -qq; APT_UPDATED=1; fi
  say "Installiere: ${need[*]}"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${need[@]}" >/dev/null
}

local_ip() {
  local ip=""
  ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')" || true
  [ -n "$ip" ] || ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  echo "${ip:-127.0.0.1}"
}

# ---------------------------------------------------------------- Quellcode
SELF_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SELF_DIR="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"      # auch über den Link /usr/local/bin/pagurus-cloud
fi

get_source() {
  if [ -f "$DIR/cloud/docker-compose.yml" ]; then
    ok "Quellcode vorhanden: $DIR"
    return
  fi
  # Aufruf aus einem Klon heraus (./cloud/install.sh) und kein anderer Ordner gewünscht: diesen Klon nehmen
  if [ -z "${DIR_SET:-}" ] && [ -n "$SELF_DIR" ] && [ -f "$SELF_DIR/docker-compose.yml" ] && [ -d "$SELF_DIR/app" ]; then
    DIR="$(dirname "$SELF_DIR")"
    ok "Nehme vorhandenen Klon: $DIR"
    return
  fi
  apt_install git ca-certificates curl
  say "Lade Pagurus Cloud nach $DIR"
  mkdir -p "$(dirname "$DIR")"
  if git clone -q --depth 1 --filter=blob:none --sparse "$REPO_URL" "$DIR" 2>/dev/null; then
    git -C "$DIR" sparse-checkout set cloud
  else
    warn "git clone fehlgeschlagen – lade Archiv"
    rm -rf "$DIR"; mkdir -p "$DIR"
    curl -fsSL "$TGZ_URL" | tar xz -C "$DIR" --strip-components=1 --wildcards '*/cloud' '*/LICENSE'
  fi
  [ -f "$DIR/cloud/docker-compose.yml" ] || die "Download unvollständig ($DIR/cloud)."
  ok "Quellcode: $DIR"
}

pull_source() {
  if [ -d "$DIR/.git" ]; then
    git config --global --add safe.directory "$DIR" 2>/dev/null || true
    git -C "$DIR" pull -q --ff-only origin main || die "git pull fehlgeschlagen (lokale Änderungen in $DIR?)"
  else
    local t; t="$(mktemp -d)"
    curl -fsSL "$TGZ_URL" | tar xz -C "$t" --strip-components=1 --wildcards '*/cloud' || die "Download fehlgeschlagen"
    cp -a "$t/cloud/." "$DIR/cloud/"     # .env und data/ liegen nicht im Archiv und bleiben
    rm -rf "$t"
  fi
  ok "Quellcode aktuell ($(cloud_version))"
}

cloud_version() { sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$DIR/cloud/app/version.json" 2>/dev/null; }

# ---------------------------------------------------------------- Einstellungen (.env)
env_get() { [ -f "$ENVF" ] && sed -n "s/^$1=//p" "$ENVF" | tail -1 || true; }
env_set() {
  local k="$1" v="$2"
  touch "$ENVF"
  if grep -q "^$k=" "$ENVF"; then
    local tmp; tmp="$(mktemp)"; awk -v k="$k" -v v="$v" 'BEGIN{FS=OFS="="} $1==k{print k"="v; next} {print}' "$ENVF" > "$tmp"
    cat "$tmp" > "$ENVF"; rm -f "$tmp"
  else
    echo "$k=$v" >> "$ENVF"
  fi
}

configure() {
  ENVF="$DIR/cloud/.env"
  local new=0
  [ -f "$ENVF" ] || new=1
  if [ "$new" = 1 ]; then
    say "Einstellungen"
    local pw mu mp ip port tz demo_d="n"
    [ "${DEMO:-}" = 1 ] || [ "$WANT_DEMO" = 1 ] && demo_d="j"
    ask pw   "Passwort für die Weboberfläche (Benutzer admin, leer = ohne Anmeldung)" "${CLOUD_PASSWORD-$(randpw 12)}"
    ask mu   "MQTT-Benutzer für die Geräte" "${MQTT_USER:-hermit}"
    ask mp   "MQTT-Passwort für die Geräte" "${MQTT_PASS:-$(randpw 16)}"
    ask ip   "IP dieses Rechners (wird den Geräten als Broker genannt)" "${PUBLIC_BROKER:-$(local_ip)}"
    ask port "Port der Weboberfläche" "${WEB_PORT:-8080}"
    ask tz   "Zeitzone" "${TZ:-Europe/Berlin}"
    cat > "$ENVF" <<EOF
# Pagurus Cloud – Einstellungen (angelegt von install.sh am $(date '+%d.%m.%Y'))
# Nach Änderungen:  sudo pagurus-cloud restart
# Zugang der Geräte zum MQTT-Broker (am Gerät unter System -> Cloud / MQTT eintragen)
MQTT_USER=$mu
MQTT_PASS=$mp
# Optional: eigener Broker-Zugang für Nuki-Schlösser (je max. 32 Zeichen)
NUKI_MQTT_USER=
NUKI_MQTT_PASS=
# Passwort für die Weboberfläche (Benutzer admin; leer = ohne Anmeldung, nur im eigenen Netz sinnvoll)
CLOUD_PASSWORD=$pw
# IP dieses Rechners – wird in der Oberfläche als Broker-Adresse angezeigt
PUBLIC_BROKER=$ip
WEB_PORT=$port
TZ=$tz
# Demo-Geräte (1 = an)
DEMO=0
# Matter-Bridge: Netzwerkkarte im Netz der Echos/Nest/HomePods (leer = alle)
MATTER_INTERFACE=
EOF
    if ask_yn "Demo-Geräte anzeigen (zum Ausprobieren ohne echte Geräte)?" "$demo_d"; then env_set DEMO 1; fi
    choose_plugins
  else
    ok "Einstellungen vorhanden: $ENVF (Plugins bleiben wie sie sind – ändern unter Einstellungen → Plugins)"
  fi
  [ "$WANT_DEMO" = 1 ] && env_set DEMO 1
  grep -q '^WEB_PORT=' "$ENVF" || env_set WEB_PORT 8080
  grep -q '^DEMO=' "$ENVF" || env_set DEMO 0
  chmod 600 "$ENVF"
  matter_from_env
}

# ---------------------------------------------------------------- Plugins
# Grundversion = alles ohne Plugin-Schalter. Neuinstallationen schreiben jeden Schalter ausdrücklich in die .env;
# fehlt ein Schalter (ältere Installationen), gilt der bisherige Standard aus docker-compose.yml – nichts geht verloren.
# id|Schalter|Vorauswahl|Plattformen|Name|Platz   (gleiche Liste wie app/plugins.py)
PLUGINS_TAB="matter|MATTER|1|docker,native|Matter-Bridge (Alexa, Google Home, Apple Home)|≈ 540 MB
voice|VOICE|0|docker,native|Sprachsteuerung (Whisper + Piper, lokal)|1–2 GB
vision|VISION|0|docker,native|Erkennung in Kamerabildern (Gesichter, QR, Kennzeichen)|≈ 470 MB
zigbee|ZIGBEE|0|docker|Zigbee (Zigbee2MQTT, Koordinator im Netz oder USB-Stick)|≈ 200 MB
tuya|TUYA|0|docker,native|Tuya-BLE-Gateway|≈ 40 MB
rtl433|RTL433|0|docker,native|Funkfühler 433/868 MHz (rtl_433)|≈ 5 MB
wiz|WIZ|0|docker,native|WiZ-Lampen und -Steckdosen|klein
denon|DENON|0|docker,native|Denon-/Marantz-Receiver|klein
musik|MUSIK|0|docker,native|Musik-Fernbedienung (Navidrome, Radio, HEOS auf Receiver und Tablets)|klein
meshcore|MESHCORE|0|docker,native|MeshCore-Proxy (Zustände und Befehle übers Funknetz)|klein
tvgruss|TVGRUSS|0|docker,native|TV-Begrüßung (Begrüßungsbild für Fernseher, Wetter, Termine)|klein
riffsdr|RIFFSDR|0|docker,native|RiffSDR (Kurzwelle am Fernseher über öffentliche Empfänger)|≈ 5 MB
riffstream|RIFFSTREAM|0|docker,native|RiffTV (Videos aus einem Ordner als Fernsehprogramm)|≈ 400 MB
riffcloud|RIFFCLOUD|0|docker,native|RiffCloud (Haupt-App für Handy und TV, Zugang mit PIN)|klein
omada|OMADA|0|docker,native|Omada (Access Points, WLAN schalten, Ausfall-Meldung)|klein
fritz|FRITZ|0|docker,native|FRITZ!DECT über die FRITZ!Box|klein
victron|VICTRON|0|docker,native|Victron per Bluetooth|klein
dhcp|DHCP|0|docker,native|DHCP + DNS für die Geräte (braucht Netzwerkkarte im Gerätenetz)|≈ 60 MB
dnsfilter|DNSFILTER|0|docker,native|Werbefilter im DNS wie AdGuard (braucht DHCP + DNS)|≈ 10 MB
drucker|DRUCKER|0|docker|Drucker-Warteschlange (CUPS, AirPrint, Zustand und Störungen)|≈ 330 MB
telefon|TELEFON|0|docker|Telefon: Anrufbeantworter mit Asterisk und eigenem SIP-Konto|≈ 90 MB
wg|WG|0|docker|VPN WireGuard (BETA): Zugang von unterwegs, Clients per QR-Code|≈ 25 MB
upnp|UPNP|0|docker|UPnP-Portfreigaben (BETA) für ein eigenes LAN/VLAN der Cloud|≈ 15 MB
anwesenheit|ANWESENHEIT|0|docker,native|Anwesenheit (wer ist zuhause)|klein
history|HISTORY|1|docker,native|Verlauf (Messwerte langfristig, Diagramme)|≈ 35 MB/Jahr
ntfy|NTFY|0|docker|Eigener Push-Server (ntfy)|≈ 40 MB"

plugins_here() { local m="${MODE:-docker}"; echo "$PLUGINS_TAB" | awk -F'|' -v m="$m" 'index(","$4",", ","m",")'; }

choose_plugins() {
  local ids=() names=() sizes=() sel=() i a n line id
  while IFS='|' read -r id _ def _ name size; do
    [ -n "$id" ] || continue
    ids+=("$id"); names+=("$name"); sizes+=("$size"); sel+=("$def")
  done < <(plugins_here)
  [ "$NO_MATTER" = 1 ] && for i in "${!ids[@]}"; do [ "${ids[$i]}" = matter ] && sel[$i]=0; done
  if [ -n "$WANT_PLUGINS" ]; then
    for i in "${!ids[@]}"; do
      case ",$WANT_PLUGINS," in *,alle,*|*,all,*) sel[$i]=1 ;; *",${ids[$i]},"*) sel[$i]=1 ;; *) sel[$i]=0 ;; esac
    done
  elif [ "$YES" != 1 ] && [ -n "$TTY" ]; then
    while true; do
      echo; say "Plugins (Grundversion = Geräte, Räume, Automatik, Energie, Firmware, Sicherungen)"
      for i in "${!ids[@]}"; do
        printf '   %2d) [%s] %s  (%s)\n' "$((i + 1))" "$( [ "${sel[$i]}" = 1 ] && echo x || echo ' ')" "${names[$i]}" "${sizes[$i]}"
      done
      a=""; read -r -p "Nummern zum An-/Abwählen (z. B. 3 5), Enter = so übernehmen: " a < "$TTY" || true
      [ -n "$a" ] || break
      for n in ${a//,/ }; do
        [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1 ] && [ "$n" -le "${#ids[@]}" ] || continue
        i=$((n - 1)); sel[$i]=$(( 1 - ${sel[$i]} ))
      done
    done
  fi
  local di="" wi=""                     # Werbefilter braucht DHCP + DNS
  for i in "${!ids[@]}"; do case "${ids[$i]}" in dhcp) di=$i ;; dnsfilter) wi=$i ;; esac; done
  if [ -n "$wi" ] && [ -n "$di" ] && [ "${sel[$wi]}" = 1 ] && [ "${sel[$di]}" != 1 ]; then
    sel[$di]=1; warn "Werbefilter braucht DHCP + DNS – mit ausgewählt"
  fi
  # alle Schalter ausdrücklich setzen (auch die Plugins dieser Plattform, die es nicht gibt: aus)
  while IFS='|' read -r id flag _; do [ -n "$id" ] && env_set "$flag" 0; done <<< "$PLUGINS_TAB"
  line=""
  for i in "${!ids[@]}"; do
    [ "${sel[$i]}" = 1 ] || continue
    id="${ids[$i]}"; line="$line ${id}"
    env_set "$(echo "$PLUGINS_TAB" | awk -F'|' -v k="$id" '$1==k{print $2}')" 1
    plugin_extra "$id"
  done
  ok "Plugins:${line:- keine (Grundversion)}"
}

plugin_extra() {   # Zusatzangaben und Compose-Teile der Plugins mit eigenem Dienst (nur bei Neuinstallation)
  local v f
  case "$1:${MODE:-docker}" in
    voice:docker) list_add COMPOSE_PROFILES , voice ;;
    ntfy:docker) list_add COMPOSE_PROFILES , ntfy ;;
    drucker:docker) list_add COMPOSE_FILE : docker-compose.drucker.yml ;;
    telefon:docker) list_add COMPOSE_FILE : docker-compose.telefon.yml ;;
    wg:docker) list_add COMPOSE_FILE : docker-compose.wg.yml ;;
    riffstream:docker)
      ask v "RiffTV: Ordner mit den Videos (leer = cloud/data/riffstream/videos)" "${RIFFSTREAM_DIR:-}"; env_set RIFFSTREAM_DIR "$v"
      list_add COMPOSE_FILE : docker-compose.riffstream.yml ;;
    upnp:docker) list_add COMPOSE_FILE : docker-compose.upnp.yml ;;
    zigbee:docker)
      ask v "Zigbee: Koordinator im Netz (tcp://IP:6638, leer = USB-Stick)" "${ZIGBEE_PORT:-}"; env_set ZIGBEE_PORT "$v"
      if [ -z "$v" ]; then
        ask f "Zigbee: USB-Stick (/dev/serial/by-id/…)" "${ZIGBEE_USB:-$(ls /dev/serial/by-id/* 2>/dev/null | head -n1)}"
        env_set ZIGBEE_USB "$f"; list_add COMPOSE_FILE : docker-compose.zigbee-usb.yml
      fi
      ask v "Zigbee: Chip (ember = Silabs, zstack = TI, deconz)" "${ZIGBEE_ADAPTER:-ember}"; env_set ZIGBEE_ADAPTER "$v"
      list_add COMPOSE_FILE : docker-compose.zigbee.yml ;;
    dhcp:docker)
      local ip net gw; ip="$(local_ip)"
      ask v "DHCP: Netzwerkkarte im Gerätenetz" "${DHCP_PARENT:-eth1}"; env_set DHCP_PARENT "$v"
      ask net "DHCP: Gerätenetz" "${DHCP_SUBNET:-${ip%.*}.0/24}"; env_set DHCP_SUBNET "$net"
      ask gw "DHCP: Router im Gerätenetz" "${DHCP_GATEWAY:-${net%.*}.1}"; env_set DHCP_GATEWAY "$gw"
      ask v "DHCP: freie feste Adresse für den Dienst" "${DHCP_IP:-${net%.*}.3}"; env_set DHCP_IP "$v"
      list_add COMPOSE_FILE : docker-compose.dhcp.yml ;;
  esac
}

list_add() {   # list_add SCHLUESSEL TRENNER EINTRAG  (COMPOSE_FILE mit :, COMPOSE_PROFILES mit ,)
  local cur; cur="$(env_get "$1")"
  [ -z "$cur" ] && [ "$1" = COMPOSE_FILE ] && cur="docker-compose.yml"
  case "$2$cur$2" in *"$2$3$2"*) return 0 ;; esac
  env_set "$1" "${cur:+$cur$2}$3"
}

matter_from_env() {   # Matter-Bridge folgt dem Plugin-Schalter in der .env (ältere .env ohne Schalter: wie bisher)
  case "$(env_get MATTER)" in 0) MATTER=0 ;; 1) MATTER=1 ;; esac
  [ "$NO_MATTER" = 1 ] && { MATTER=0; env_set MATTER 0; }
  return 0
}

plugins_status() {
  local id flag def pf name size v
  echo "Plugins ($MODE) – ändern in der Weboberfläche unter Einstellungen → Plugins"
  while IFS='|' read -r id flag def pf name size; do
    [ -n "$id" ] || continue
    v="$(env_get "$flag")"
    if [ -z "$v" ]; then
      case "$flag" in VISION|RTL433|MATTER|WIZ|DENON|MUSIK|MESHCORE|FRITZ|VICTRON|ANWESENHEIT|HISTORY|DNSFILTER) v=1 ;; *) v=0 ;; esac
    fi
    [ "$id" = dnsfilter ] && case "$(env_get DHCP)" in ""|0) v=0 ;; esac
    printf '  %-3s %-13s %s\n' "$( [ "$v" = 0 ] && echo ' - ' || echo ' ✓ ')" "$id" "$name"
  done <<< "$(plugins_here)"
}

# ---------------------------------------------------------------- Docker
docker_repo_install() {
  apt_install ca-certificates curl gnupg
  . /etc/os-release
  local distro codename
  case " ${ID} ${ID_LIKE:-} " in
    *" ubuntu "*) distro=ubuntu; codename="${UBUNTU_CODENAME:-$VERSION_CODENAME}" ;;
    *)            distro=debian; codename="${DEBIAN_CODENAME:-$VERSION_CODENAME}" ;;
  esac
  [ "${ID}" = raspbian ] && distro=raspbian
  say "Richte Docker-Paketquelle ein ($distro $codename)"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$distro/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$distro $codename stable" \
    > /etc/apt/sources.list.d/docker.list
  APT_UPDATED=0
  apt_install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
}

ensure_docker() {
  if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
    ok "Docker vorhanden ($(docker --version | cut -d, -f1))"
  else
    docker_repo_install || {
      warn "Docker-Paketquelle ging nicht – nehme Pakete der Distribution"
      apt_install docker.io && { apt_install docker-compose-v2 2>/dev/null || apt_install docker-compose-plugin 2>/dev/null || apt_install docker-compose; }
    }
    docker compose version >/dev/null 2>&1 || die "docker compose fehlt nach der Installation."
  fi
  systemctl enable --now docker >/dev/null 2>&1 || true
}

dc() { (cd "$DIR/cloud" && PWD="$DIR/cloud" docker compose "$@"); }

docker_up() {
  say "Baue und starte Container (dauert beim ersten Mal einige Minuten)"
  dc up -d --build
  docker image prune -f >/dev/null 2>&1 || true
}

# ---------------------------------------------------------------- ohne Docker (systemd)
node_ok() {
  command -v node >/dev/null || return 1
  local v; v="$(node -v | tr -d v)"
  local ma="${v%%.*}" mi; mi="$(echo "$v" | cut -d. -f2)"
  [ "$ma" -gt 20 ] || { [ "$ma" -eq 20 ] && [ "$mi" -ge 19 ]; }
}

ensure_node() {
  node_ok && { ok "Node.js $(node -v)"; return; }
  say "Matter-Bridge braucht Node.js ≥ 20.19 – installiere Node.js $NODE_MAJOR (NodeSource)"
  apt_install ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg
  echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_$NODE_MAJOR.x nodistro main" \
    > /etc/apt/sources.list.d/nodesource.list
  APT_UPDATED=0
  apt_install nodejs
  node_ok || die "Node.js zu alt ($(node -v 2>/dev/null))."
}

native_deps() {
  apt_install python3 python3-venv python3-pip mosquitto mosquitto-clients curl ca-certificates
  if [ "$(env_get RTL433)" != 0 ]; then         # Funkfuehler (Wetterstationen 433 MHz): Dekoder rtl_433
    apt_install rtl-433 || warn "rtl-433 nicht installierbar – Funkfühler bleiben aus"
  fi
  if [ "$(env_get RIFFSTREAM)" = 1 ]; then      # RiffTV: Laufzeiten lesen, Ton/Bild umwandeln
    apt_install ffmpeg || warn "ffmpeg nicht installierbar – RiffTV bleibt ohne Programm"
  fi
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
    || die "Python $(python3 -V | cut -d' ' -f2) ist zu alt (mindestens 3.10, z. B. Debian 12 / Ubuntu 22.04 / Mint 21)."
  [ "$MATTER" = 1 ] && ensure_node
  id "$SVC_USER" >/dev/null 2>&1 || useradd --system --home-dir "$DIR/cloud/data" --no-create-home \
    --shell /usr/sbin/nologin "$SVC_USER"
  mkdir -p "$DIR/cloud/data/matter"
  chown -R "$SVC_USER:$SVC_USER" "$DIR/cloud/data"
  chmod 750 "$DIR/cloud/data"
}

native_python() {
  say "Python-Umgebung ($DIR/venv)"
  [ -x "$DIR/venv/bin/python" ] || python3 -m venv "$DIR/venv"
  "$DIR/venv/bin/pip" install -q --disable-pip-version-check --upgrade pip >/dev/null
  "$DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$DIR/cloud/app/requirements.txt"
  ok "Python-Pakete installiert"
  # Erkennung (Gesichter/QR/Kennzeichen) – optional, Abschalten mit VISION=0 in der .env
  if [ "$(env_get VISION)" != 0 ] && [ -f "$DIR/cloud/app/requirements-vision.txt" ]; then
    if "$DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$DIR/cloud/app/requirements-vision.txt"; then
      ok "Erkennung (OpenCV, ONNX) installiert"
    else
      warn "Erkennung nicht installiert (keine passenden Pakete für dieses System) – Cloud läuft ohne"
    fi
  fi
  # Add-on Tuya (Tuya-BLE-Gateway) – nur mit TUYA=1 in der .env
  if [ "$(env_get TUYA)" = 1 ] && [ -f "$DIR/cloud/app/requirements-tuya.txt" ]; then
    "$DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$DIR/cloud/app/requirements-tuya.txt" && ok "Add-on Tuya installiert"
  fi
  # Plugin RiffSDR (Kurzwelle für die TV-App) – nur mit RIFFSDR=1 in der .env
  if [ "$(env_get RIFFSDR)" = 1 ] && [ -f "$DIR/cloud/app/requirements-riffsdr.txt" ]; then
    if "$DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$DIR/cloud/app/requirements-riffsdr.txt"; then
      ok "RiffSDR installiert"
    else
      warn "RiffSDR nicht installiert (kein passendes Paket für dieses System) – Cloud läuft ohne"
    fi
  fi
  # Add-on Sprachsteuerung (Whisper + Piper) – nur mit VOICE=1 in der .env, eigene Umgebung venv-voice
  if [ "$(env_get VOICE)" = 1 ] && [ -f "$DIR/cloud/voice/requirements.txt" ]; then
    [ -x "$DIR/venv-voice/bin/python" ] || python3 -m venv "$DIR/venv-voice"
    "$DIR/venv-voice/bin/pip" install -q --disable-pip-version-check --upgrade pip >/dev/null
    if "$DIR/venv-voice/bin/pip" install -q --disable-pip-version-check -r "$DIR/cloud/voice/requirements.txt"; then
      ok "Add-on Sprachsteuerung installiert"
    else
      warn "Sprachsteuerung nicht installiert (keine passenden Pakete für dieses System)"
    fi
  fi
}

native_matter() {
  [ "$MATTER" = 1 ] || return 0
  say "Matter-Bridge (npm)"
  (cd "$DIR/cloud/matter" && npm ci --omit=dev --no-audit --no-fund --loglevel=error >/dev/null 2>&1) \
    || (cd "$DIR/cloud/matter" && npm ci --omit=dev --no-audit --no-fund --loglevel=error)
  ok "Matter-Bridge installiert"
}

native_mosquitto() {
  local mu mp nu np conf=/etc/mosquitto/conf.d/pagurus.conf pw=/etc/mosquitto/pagurus.passwd sum tmp
  mu="$(env_get MQTT_USER)"; mp="$(env_get MQTT_PASS)"; nu="$(env_get NUKI_MQTT_USER)"; np="$(env_get NUKI_MQTT_PASS)"
  mkdir -p /etc/mosquitto/conf.d
  tmp="$(mktemp)"
  {
    echo "# Pagurus Cloud (install.sh) – wird bei Installation/Update neu geschrieben"
    if grep -rqsE '^\s*listener\s+1883(\s|$)' /etc/mosquitto --exclude=pagurus.conf; then
      echo "# listener 1883 ist schon anderswo eingetragen"
    else
      echo "listener 1883"
    fi
    if [ -n "$mu" ]; then
      echo "allow_anonymous false"
      echo "password_file $pw"
    else
      echo "allow_anonymous true"
    fi
  } > "$tmp"
  sum="$(printf '%s\n' "$(cat "$tmp")" "$mu" "$mp" "$nu" "$np" | sha256sum | cut -d' ' -f1)"
  if [ -f "$conf" ] && [ "$(cat /etc/mosquitto/.pagurus.sum 2>/dev/null)" = "$sum" ] && systemctl is-active -q mosquitto; then
    rm -f "$tmp"; ok "Mosquitto unverändert"; return
  fi
  mv "$tmp" "$conf"; chmod 644 "$conf"
  if [ -n "$mu" ]; then
    rm -f "$pw"; touch "$pw"; chmod 600 "$pw"
    mosquitto_passwd -b "$pw" "$mu" "$mp" 2>/dev/null
    [ -n "$nu" ] && mosquitto_passwd -b "$pw" "$nu" "$np" 2>/dev/null
    chown mosquitto:mosquitto "$pw" 2>/dev/null || true
    chmod 600 "$pw"
  fi
  echo "$sum" > /etc/mosquitto/.pagurus.sum; chmod 600 /etc/mosquitto/.pagurus.sum
  systemctl enable mosquitto >/dev/null 2>&1 || true
  systemctl restart mosquitto
  ok "Mosquitto läuft (Port 1883)"
}

native_units() {
  local envf="$DIR/cloud/.env" data="$DIR/cloud/data"
  cat > /etc/systemd/system/pagurus-cloud.service <<EOF
[Unit]
Description=Pagurus Cloud
After=network-online.target mosquitto.service
Wants=network-online.target mosquitto.service

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$DIR/cloud/app
Environment=DATA_DIR=$data MQTT_HOST=127.0.0.1 MQTT_PORT=1883 PYTHONUNBUFFERED=1 WEB_PORT=8080
EnvironmentFile=$envf
ExecStart=$DIR/venv/bin/uvicorn pagurus_cloud:app --host 0.0.0.0 --port \${WEB_PORT} --proxy-headers
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  if [ "$MATTER" = 1 ]; then
    cat > /etc/systemd/system/pagurus-matter.service <<EOF
[Unit]
Description=Pagurus Cloud – Matter-Bridge
After=network-online.target mosquitto.service pagurus-cloud.service
Wants=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$DIR/cloud/matter
Environment=DATA_DIR=$data/matter MQTT_HOST=127.0.0.1 MQTT_PORT=1883 NODE_ENV=production MATTER_PORT=5540 "MATTER_NAME=Pagurus Bridge"
EnvironmentFile=$envf
ExecStart=/usr/bin/env node bridge.mjs
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
  fi
  # Add-on DHCP/DNS: läuft nur mit DHCP=1 in der .env, sonst wartet der Dienst (braucht root: Port 67/53)
  mkdir -p "$data/net" && chown "$SVC_USER:$SVC_USER" "$data/net" 2>/dev/null || true
  cat > /etc/systemd/system/pagurus-dhcp.service <<EOF
[Unit]
Description=Pagurus Cloud – DHCP/DNS (Add-on, DHCP=1 in der .env)
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$DIR/cloud/dhcp
Environment=DATA_DIR=$data/net PYTHONUNBUFFERED=1
EnvironmentFile=$envf
ExecStart=/usr/bin/python3 -I pagurus_dhcp.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  # Add-on Sprachsteuerung: nur mit VOICE=1 in der .env (Modelle in data/voice)
  if [ "$(env_get VOICE)" = 1 ] && [ -x "$DIR/venv-voice/bin/uvicorn" ]; then
    mkdir -p "$data/voice" && chown "$SVC_USER:$SVC_USER" "$data/voice" 2>/dev/null || true
    cat > /etc/systemd/system/pagurus-voice.service <<EOF
[Unit]
Description=Pagurus Cloud – Sprachdienst (Add-on, VOICE=1 in der .env)
After=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$DIR/cloud/voice
Environment=VOICE_DATA=$data/voice PYTHONUNBUFFERED=1 HF_HUB_DISABLE_TELEMETRY=1 HOME=$data/voice
EnvironmentFile=$envf
ExecStart=$DIR/venv-voice/bin/uvicorn server:app --host 127.0.0.1 --port 10300
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
  elif [ -f /etc/systemd/system/pagurus-voice.service ]; then
    systemctl disable --now pagurus-voice >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/pagurus-voice.service
  fi
  # Updater: Knopf „Update“ in der Oberfläche legt data/update.request an
  cat > /etc/systemd/system/pagurus-cloud-updater.service <<EOF
[Unit]
Description=Pagurus Cloud – Updater (Update-Knopf in der Oberfläche)
After=network-online.target

[Service]
ExecStart=/bin/bash $DIR/cloud/install.sh updater --dir $DIR
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  local u=(pagurus-cloud pagurus-cloud-updater pagurus-dhcp)
  [ "$MATTER" = 1 ] && u+=(pagurus-matter)
  [ -f /etc/systemd/system/pagurus-voice.service ] && u+=(pagurus-voice)
  systemctl enable "${u[@]}" >/dev/null 2>&1
}

native_restart() {   # Updater nicht: er ruft das Update selbst auf und liest sich danach neu ein
  local u=(pagurus-cloud)
  systemctl is-enabled pagurus-matter >/dev/null 2>&1 && u+=(pagurus-matter)
  systemctl is-enabled pagurus-dhcp >/dev/null 2>&1 && u+=(pagurus-dhcp)
  systemctl is-enabled pagurus-voice >/dev/null 2>&1 && u+=(pagurus-voice)
  systemctl restart "${u[@]}"
}

# Plugins ohne Docker: Auftrag data/plugins.running (von der Cloud, siehe app/plugins.py) anwenden und danach
# alles nach der .env einrichten (wie beim Update). PL_SYNC=1: nur einrichten (nach einem Fehler mit alter .env).
plugins_apply() {
  local data="$DIR/cloud/data" R="$DIR/cloud/data/plugins.running" id="" act="" kv d
  ENVF="$DIR/cloud/.env"
  if [ "${PL_SYNC:-0}" != 1 ] && [ -f "$R" ]; then
    id="$(sed -n 's/^id //p' "$R" | head -n1)"; act="$(sed -n 's/^action //p' "$R" | head -n1)"
    while IFS= read -r kv; do echo "-- .env: $kv"; env_set "${kv%%=*}" "${kv#*=}"; done < <(sed -n 's/^env //p' "$R")
  fi
  matter_from_env
  if [ "$act" = remove ]; then
    case "$id" in
      vision) "$DIR/venv/bin/pip" uninstall -y -q -r "$DIR/cloud/app/requirements-vision.txt" >/dev/null 2>&1 || true ;;
      tuya) "$DIR/venv/bin/pip" uninstall -y -q -r "$DIR/cloud/app/requirements-tuya.txt" >/dev/null 2>&1 || true ;;
      riffsdr) "$DIR/venv/bin/pip" uninstall -y -q lameenc >/dev/null 2>&1 || true ;;
      matter) systemctl disable --now pagurus-matter >/dev/null 2>&1 || true
              rm -f /etc/systemd/system/pagurus-matter.service; rm -rf "$DIR/cloud/matter/node_modules" ;;
      voice) systemctl disable --now pagurus-voice >/dev/null 2>&1 || true; rm -rf "$DIR/venv-voice" ;;
    esac
  fi
  native_deps
  native_python
  native_matter
  native_units
  native_restart
  if [ "$act" = remove ]; then
    for d in $(sed -n 's/^purge //p' "$R"); do
      case "$d" in ""|*..*|/*|*//*|*/) ;; *) [ -e "$data/$d" ] && rm -rf "${data:?}/$d" && echo "-- Daten gelöscht: data/$d" ;; esac
    done
  fi
  native_host_report
}

native_host_report() {   # data/plugins.host: was läuft wirklich (für die Plugin-Liste der Cloud)
  local data="$DIR/cloud/data" s st n=0 k v
  ENVF="$DIR/cloud/.env"
  {
    printf '{"v":1,"mode":"native","ts":%s,"services":{' "$(date +%s)"
    for s in cloud matter voice dhcp; do
      [ -f "/etc/systemd/system/pagurus-$s.service" ] || continue
      st="$(systemctl is-active "pagurus-$s" 2>/dev/null || true)"
      [ $n -gt 0 ] && printf ','; printf '"%s":"%s"' "$s" "${st:-unknown}"; n=$((n + 1))
    done
    printf '},"env":{'
    n=0
    for k in VISION TUYA RTL433 MATTER VOICE DHCP DNSFILTER DRUCKER WIZ DENON MUSIK MESHCORE TVGRUSS RIFFSDR RIFFSTREAM RIFFSTREAM_DIR RIFFCLOUD OMADA FRITZ VICTRON HISTORY ANWESENHEIT WHISPER_MODEL; do
      v="$(env_get "$k" | sed 's/\\/\\\\/g; s/"/\\"/g')"; [ -n "$v" ] || continue
      [ $n -gt 0 ] && printf ','; printf '"%s":"%s"' "$k" "$v"; n=$((n + 1))
    done
    printf '}}\n'
  } > "$data/plugins.host.tmp" && mv "$data/plugins.host.tmp" "$data/plugins.host"
}

# Updater-Schleife (systemd-Dienst pagurus-cloud-updater, nur ohne Docker)
updater_loop() {
  local data="$DIR/cloud/data" hr=0 id act
  ENVF="$DIR/cloud/.env"
  echo "Pagurus Cloud Updater läuft ($DIR)"
  if [ -f "$data/plugins.running" ]; then
    printf 'id=%s\naction=%s\nstate=error\nts=%s\n' "$(sed -n 's/^id //p' "$data/plugins.running" | head -n1)" \
      "$(sed -n 's/^action //p' "$data/plugins.running" | head -n1)" "$(date +%s)" > "$data/plugins.state"
    echo "== $(date '+%d.%m.%Y %H:%M:%S') Plugin: abgebrochen (Updater neu gestartet)" >> "$data/plugins.log"
    rm -f "$data/plugins.running"
  fi
  while true; do
    date +%s > "$data/updater.alive"
    [ $((hr % 20)) -eq 0 ] && { native_host_report 2>/dev/null || true; }
    hr=$((hr + 1))
    if [ -f "$data/plugins.request" ] && [ ! -f "$data/update.request" ]; then
      mv "$data/plugins.request" "$data/plugins.running"
      id="$(sed -n 's/^id //p' "$data/plugins.running" | head -n1)"; act="$(sed -n 's/^action //p' "$data/plugins.running" | head -n1)"
      printf 'id=%s\naction=%s\nstate=running\nts=%s\n' "$id" "$act" "$(date +%s)" > "$data/plugins.state"
      cp -p "$DIR/cloud/.env" "$DIR/cloud/.env.vor-plugin"
      { echo "== $(date '+%d.%m.%Y %H:%M:%S') Plugin $id: $( [ "$act" = remove ] && echo Löschen || echo Installation)"
        if bash "$DIR/cloud/install.sh" plugins-apply --yes --dir "$DIR"; then
          echo "== FERTIG $(date '+%d.%m.%Y %H:%M:%S')"; st=ok
        else
          echo "-- FEHLER – alte .env zurück, Cloud wird wie vorher eingerichtet"
          cat "$DIR/cloud/.env.vor-plugin" > "$DIR/cloud/.env"
          PL_SYNC=1 bash "$DIR/cloud/install.sh" plugins-apply --yes --dir "$DIR" || true
          echo "== FEHLER $(date '+%d.%m.%Y %H:%M:%S')"; st=error
        fi
        printf 'id=%s\naction=%s\nstate=%s\nts=%s\n' "$id" "$act" "$st" "$(date +%s)" > "$data/plugins.state"
      } >> "$data/plugins.log" 2>&1
      tail -n 400 "$data/plugins.log" > "$data/plugins.log.tmp" 2>/dev/null && mv "$data/plugins.log.tmp" "$data/plugins.log"
      rm -f "$data/plugins.running"
    fi
    if [ -f "$data/update.request" ]; then
      { echo "== $(date '+%d.%m.%Y %H:%M:%S') Update startet"
        if bash "$DIR/cloud/install.sh" update --yes --dir "$DIR"; then echo "== FERTIG $(date '+%d.%m.%Y %H:%M:%S')"
        else echo "== FEHLER beim Update"; fi
      } > "$data/update.log" 2>&1
      rm -f "$data/update.request"
      cat "$data/update.log"
      exec bash "$DIR/cloud/install.sh" updater --dir "$DIR"    # neue Fassung des Skripts einlesen
    fi
    sleep 15
  done
}

# ---------------------------------------------------------------- Firewall, Befehl, Abschluss
open_firewall() {
  command -v ufw >/dev/null || return 0
  ufw status 2>/dev/null | grep -q "Status: active" || return 0
  local port; port="$(env_get WEB_PORT)"
  say "ufw aktiv – gebe Ports frei"
  ufw allow "${port:-8080}/tcp" comment "Pagurus Cloud" >/dev/null
  ufw allow 1883/tcp comment "Pagurus MQTT" >/dev/null
  ufw allow 5540/udp comment "Pagurus Matter" >/dev/null
  ufw allow 5353/udp comment "mDNS (Matter)" >/dev/null
  if [ "$(env_get VOICE)" = 1 ]; then
    local sp; sp="$(env_get SAT_PORT)"
    ufw allow "${sp:-10700}/udp" comment "Pagurus Sprach-Satelliten" >/dev/null
  fi
}

install_cmd() {
  ln -sf "$DIR/cloud/install.sh" /usr/local/bin/pagurus-cloud
  chmod +x "$DIR/cloud/install.sh"
  echo "$MODE" > "$DIR/cloud/.install-mode"
}

wait_ready() {
  local port; port="$(env_get WEB_PORT)"; port="${port:-8080}"
  for _ in $(seq 1 90); do
    curl -fs "http://127.0.0.1:$port/api/info/public" >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}

summary() {
  local port ip pw mu mp
  port="$(env_get WEB_PORT)"; ip="$(env_get PUBLIC_BROKER)"; pw="$(env_get CLOUD_PASSWORD)"
  mu="$(env_get MQTT_USER)"; mp="$(env_get MQTT_PASS)"
  echo
  if wait_ready; then ok "Pagurus Cloud $(cloud_version) läuft"; else warn "Cloud antwortet noch nicht – sudo pagurus-cloud logs"; fi
  cat <<EOF

  ${c_b}Weboberfläche:${c_0}  http://${ip:-$(local_ip)}:${port:-8080}
  ${c_b}Anmeldung:${c_0}      $( [ -n "$pw" ] && echo "admin / $pw" || echo "ohne Passwort" )
  ${c_b}MQTT für Geräte:${c_0} ${ip:-$(local_ip)}:1883  Benutzer $mu  Passwort $mp
  ${c_b}Art:${c_0}            $( [ "$MODE" = docker ] && echo "Docker (Container pagurus-*)" || echo "ohne Docker (systemd: pagurus-cloud, mosquitto$( [ "$MATTER" = 1 ] && echo ", pagurus-matter"))" )
  ${c_b}Einstellungen:${c_0}  $DIR/cloud/.env   Daten: $DIR/cloud/data

  sudo pagurus-cloud status | logs | update | restart | uninstall
EOF
}

# ---------------------------------------------------------------- Befehle
detect_mode() {
  if [ -z "$MODE" ] && [ -f "$DIR/cloud/.install-mode" ]; then MODE="$(cat "$DIR/cloud/.install-mode")"; fi
  if [ -z "$MODE" ]; then
    if systemctl list-unit-files pagurus-cloud.service >/dev/null 2>&1 && [ -f /etc/systemd/system/pagurus-cloud.service ]; then MODE=native
    elif command -v docker >/dev/null && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qE '^(pagurus|hermit)-cloud$'; then MODE=docker
    fi
  fi
  if [ "$MODE" = native ] && [ ! -f /etc/systemd/system/pagurus-matter.service ] && [ "$CMD" != install ]; then MATTER=0; fi
}

choose_mode() {
  [ -n "$MODE" ] && return
  if [ "$YES" = 1 ] || [ -z "$TTY" ]; then MODE=docker; return; fi
  echo
  echo "  Wie soll die Cloud laufen?"
  echo "   1) mit Docker   – wie die Hauptinstallation: Broker, Cloud, Matter-Bridge, Updater als Container"
  echo "   2) ohne Docker  – schlanker: Python + systemd, Mosquitto aus dem System"
  local a; ask a "Auswahl" "1"
  case "$a" in 2*) MODE=native ;; *) MODE=docker ;; esac
}

do_install() {
  check_os
  get_source
  detect_mode
  choose_mode
  say "Installationsart: $MODE"
  configure
  if [ "$MODE" = docker ]; then
    ensure_docker
    docker_up
  else
    native_deps
    native_python
    native_matter
    native_mosquitto
    native_units
    systemctl restart pagurus-cloud-updater
    native_restart
  fi
  install_cmd
  open_firewall
  summary
}

do_update() {
  check_os
  [ -f "$DIR/cloud/docker-compose.yml" ] || die "Keine Installation in $DIR gefunden."
  ENVF="$DIR/cloud/.env"
  detect_mode
  [ -n "$MODE" ] || die "Installationsart unbekannt – install.sh install --docker|--native"
  say "Update ($MODE), bisher $(cloud_version)"
  pull_source
  matter_from_env
  if [ "$MODE" = docker ]; then
    dc build cloud $( [ "$(env_get MATTER)" = 0 ] || echo matter ) $(dc config --services 2>/dev/null | grep -x voice || true)
    dc up -d
    docker image prune -f >/dev/null 2>&1 || true
  else
    native_deps
    native_python
    native_matter
    native_mosquitto
    native_units
    native_restart
  fi
  install_cmd
  wait_ready && ok "Pagurus Cloud $(cloud_version) läuft" || warn "Cloud antwortet noch nicht – pagurus-cloud logs"
}

do_uninstall() {
  check_os
  ENVF="$DIR/cloud/.env"
  detect_mode
  if ! ask_yn "Pagurus Cloud ($MODE) aus $DIR entfernen?$( [ "$PURGE" = 1 ] && echo " MIT allen Daten!")" "$( [ "$YES" = 1 ] && echo j || echo n )"; then
    echo "Abgebrochen."; exit 0
  fi
  if [ "$MODE" = docker ]; then
    command -v docker >/dev/null && dc down --rmi all $( [ "$PURGE" = 1 ] && echo -v ) || true
  else
    systemctl disable --now pagurus-cloud pagurus-matter pagurus-cloud-updater pagurus-dhcp pagurus-voice >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/pagurus-cloud.service /etc/systemd/system/pagurus-matter.service \
          /etc/systemd/system/pagurus-cloud-updater.service /etc/systemd/system/pagurus-dhcp.service \
          /etc/systemd/system/pagurus-voice.service
    systemctl daemon-reload
    rm -f /etc/mosquitto/conf.d/pagurus.conf /etc/mosquitto/pagurus.passwd /etc/mosquitto/.pagurus.sum
    systemctl restart mosquitto >/dev/null 2>&1 || true
    rm -rf "$DIR/venv" "$DIR/venv-voice" "$DIR/cloud/matter/node_modules"
    userdel "$SVC_USER" >/dev/null 2>&1 || true
    ok "Dienste entfernt (Pakete mosquitto/nodejs bleiben installiert)"
  fi
  rm -f /usr/local/bin/pagurus-cloud "$DIR/cloud/.install-mode"
  if [ "$PURGE" = 1 ]; then
    rm -rf "$DIR"
    ok "Alles gelöscht ($DIR)"
  else
    ok "Entfernt. Daten und Einstellungen bleiben in $DIR/cloud/data und $DIR/cloud/.env (ganz weg: --purge)"
  fi
}

do_status() {
  ENVF="$DIR/cloud/.env"
  detect_mode
  echo "Pagurus Cloud $(cloud_version) (RiffOS Beta) in $DIR ($MODE)"
  if [ "$MODE" = docker ]; then dc ps
  else systemctl --no-pager --lines=0 status mosquitto pagurus-cloud pagurus-matter pagurus-cloud-updater pagurus-voice 2>/dev/null | grep -E '●|Active:' || true
  fi
  local port; port="$(env_get WEB_PORT)"
  curl -fs "http://127.0.0.1:${port:-8080}/api/info/public" && echo || warn "Weboberfläche antwortet nicht"
}

do_logs() {
  detect_mode
  if [ "$MODE" = docker ]; then dc logs --tail 100 -f cloud matter
  else journalctl -f -n 100 -u pagurus-cloud -u pagurus-matter -u mosquitto
  fi
}

do_restart() {
  check_os
  ENVF="$DIR/cloud/.env"
  detect_mode
  if [ "$MODE" = docker ]; then dc up -d --force-recreate cloud matter mosquitto
  else native_mosquitto; native_restart
  fi
  wait_ready && ok "läuft" || warn "antwortet noch nicht"
}

usage() { sed -n '4,24p' "${BASH_SOURCE[0]:-$0}" 2>/dev/null | sed 's/^# \{0,1\}//'; }

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      install|update|uninstall|status|logs|restart|updater|plugins|plugins-apply) CMD="$1" ;;
      --plugins) WANT_PLUGINS="${2:?--plugins braucht eine Liste}"; shift ;;
      --plugins=*) WANT_PLUGINS="${1#--plugins=}" ;;
      --docker) MODE=docker ;;
      --native) MODE=native ;;
      --demo) WANT_DEMO=1 ;;
      --no-matter) MATTER=0; NO_MATTER=1 ;;
      --dir) DIR="${2:?--dir braucht einen Pfad}"; DIR_SET=1; shift ;;
      --dir=*) DIR="${1#--dir=}"; DIR_SET=1 ;;
      -y|--yes) YES=1 ;;
      --purge) PURGE=1 ;;
      -h|--help|help) usage; exit 0 ;;
      *) die "Unbekannt: $1 (Hilfe: --help)" ;;
    esac
    shift
  done
  # Aufruf über /usr/local/bin/pagurus-cloud: Installationsordner aus dem Pfad des Skripts
  if [ -z "${DIR_SET:-}" ] && [ "$CMD" != install ] && [ -n "$SELF_DIR" ] && [ -f "$SELF_DIR/docker-compose.yml" ]; then
    DIR="$(dirname "$SELF_DIR")"
  fi
  case "$CMD" in
    install) do_install ;;
    update) do_update ;;
    uninstall) do_uninstall ;;
    status) do_status ;;
    logs) do_logs ;;
    restart) do_restart ;;
    updater) detect_mode; updater_loop ;;
    plugins) ENVF="$DIR/cloud/.env"; detect_mode; plugins_status ;;
    plugins-apply) check_os; detect_mode; plugins_apply ;;
  esac
}

main "$@"
