#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Pagurus Cloud Updater: wartet auf data/update.request (von der Cloud-App angelegt),
# holt den neuen Stand von GitHub und baut die Container neu.
CLOUD="${PAGURUS_CLOUD_DIR:-$HERMIT_CLOUD_DIR}"             # HERMIT_CLOUD_DIR: Updater-Container von vor 1.38
[ -n "$CLOUD" ] || { echo "PAGURUS_CLOUD_DIR fehlt"; sleep 3600; exit 1; }
# Uhrzeiten im Protokoll in deutscher Zeit. POSIX-Regel statt Europe/Berlin: funktioniert auch ohne tzdata
# im Updater-Image (busybox date). NUR fuer date setzen – nicht exportieren: docker compose wuerde TZ sonst an die
# Cloud weitergeben (TZ: ${TZ:-Europe/Berlin}), und die erwartet einen Zonennamen.
LOCAL_TZ="CET-1CEST,M3.5.0,M10.5.0/3"
case "$TZ" in CET-1CEST*) unset TZ ;; esac          # falls von einer aelteren Fassung noch gesetzt
now() { TZ="$LOCAL_TZ" date "$@"; }
REPO="$(dirname "$CLOUD")"
DATA="$CLOUD/data"
ENVF="$CLOUD/.env"
SRC_TGZ="https://codeload.github.com/riffos-dev/pagurus/tar.gz/refs/heads/main"
mkdir -p "$DATA"
[ -f "$CLOUD/docker-compose.yml" ] || { echo "Falscher Pfad $CLOUD – docker compose im Ordner cloud/ starten"; sleep 3600; exit 1; }

# cloud.tar.gz vom Update-Server (UPDATE_BASE wie in app/updsrc.py), mit SHA-256 geprueft
own_archive() {
  B="$(env_get UPDATE_BASE)"; [ -n "$B" ] || B="https://pagurus.dakonet.de/riffos/"
  [ "$B" = github ] && return 1
  for b in $(echo "$B" | tr ',' ' '); do
    b="${b%/}"
    wget -q -T 20 -O /tmp/hos/a.sha256 "$b/cloud.tar.gz.sha256" && wget -q -T 60 -O /tmp/hos/a.tgz "$b/cloud.tar.gz" || continue
    [ "$(cut -d' ' -f1 /tmp/hos/a.sha256)" = "$(sha256sum /tmp/hos/a.tgz | cut -d' ' -f1)" ] || continue
    tar xzf /tmp/hos/a.tgz -C /tmp/hos && { echo "-- Archiv von $b"; return 0; }
  done
  return 1
}

do_update() {
  echo "== $(now '+%d.%m.%Y %H:%M:%S') Update startet"
  if [ -d "$REPO/.git" ]; then
    cd "$REPO" || return 1
    git config --global --add safe.directory "$REPO"
    # UPDATE_GIT (.env): eigener Spiegel des Repos, z. B. git://192.168.0.36/pagurus.git; Reserve ist immer origin (GitHub)
    UGIT="$(env_get UPDATE_GIT)"
    if [ -n "$UGIT" ]; then
      echo "-- git pull vom eigenen Update-Server ($UGIT)"
      timeout 600 git pull --ff-only "$UGIT" main && UGIT=ok || echo "-- eigener Update-Server geht nicht, nehme origin"
    fi
    [ "$UGIT" = ok ] || echo "-- git pull"
    [ "$UGIT" = ok ] || git pull --ff-only origin main || { echo "git pull fehlgeschlagen (lokale Änderungen im Repo?)"; return 1; }
  else
    echo "-- kein git-Klon, lade Archiv"
    rm -rf /tmp/hos && mkdir -p /tmp/hos
    own_archive || { rm -rf /tmp/hos && mkdir -p /tmp/hos
      wget -qO- "$SRC_TGZ" | tar xz -C /tmp/hos || { echo "Download fehlgeschlagen"; return 1; }; }
    # .env und data/ liegen nicht im Archiv und bleiben erhalten
    cp -a /tmp/hos/*-main/cloud/. "$CLOUD"/ || return 1
  fi
  cd "$CLOUD" || return 1
  echo "-- docker compose build"
  # Add-ons: DHCP/DNS nur, wenn docker-compose.dhcp.yml eingebunden ist (COMPOSE_FILE in der .env),
  # Sprachsteuerung nur mit COMPOSE_PROFILES=voice in der .env, Matter nur ohne MATTER=0 (Plugins),
  # Drucker, Telefon, VPN (wg), UPnP nur mit ihrer Compose-Datei in COMPOSE_FILE
  SVCS="$(docker compose config --services 2>/dev/null)"
  EXTRA=""
  [ "$(env_get MATTER)" = 0 ] || EXTRA="matter"
  echo "$SVCS" | grep -qx dhcp && EXTRA="$EXTRA dhcp"
  echo "$SVCS" | grep -qx voice && EXTRA="$EXTRA voice"
  echo "$SVCS" | grep -qx drucker && EXTRA="$EXTRA drucker"
  echo "$SVCS" | grep -qx telefon && EXTRA="$EXTRA telefon"
  echo "$SVCS" | grep -qx wg && EXTRA="$EXTRA wg"
  echo "$SVCS" | grep -qx upnp && EXTRA="$EXTRA upnp"
  docker compose build cloud $EXTRA || return 1
  # Add-on Zigbee (docker-compose.zigbee.yml): fertiges Image, Version steht in der Compose-Datei
  if echo "$SVCS" | grep -qx zigbee; then
    echo "-- docker compose pull zigbee"
    docker compose pull zigbee || echo "Zigbee2MQTT-Image nicht geladen – bisheriges bleibt"
    EXTRA="$EXTRA zigbee"
  fi
  echo "-- Container neu starten"
  docker compose up -d mosquitto cloud $EXTRA || return 1
  docker image prune -f >/dev/null 2>&1
  echo "== FERTIG $(now '+%d.%m.%Y %H:%M:%S')"
}

# ======================= Plugins (Einstellungen → Plugins) =======================
# Die Cloud legt data/plugins.request an (eine Zeile je Schritt, Werte von der Cloud geprueft), siehe app/plugins.py.
# Ablauf: Dienste stoppen → .env aendern → Cloud-Image bauen → Dienste starten → Cloud neu starten → Images/Daten weg.
# Geht etwas schief, kommt die alte .env zurueck und die Cloud laeuft wie vorher weiter.
env_get() { [ -f "$ENVF" ] && sed -n "s/^$1=//p" "$ENVF" | tail -n1 | sed 's/^"\(.*\)"$/\1/'; }
env_set() {
  touch "$ENVF"
  if grep -q "^$1=" "$ENVF"; then
    awk -v k="$1" -v v="$2" 'BEGIN{FS=OFS="="} $1==k{print k"="v; next} {print}' "$ENVF" > "$ENVF.tmp" \
      && cat "$ENVF.tmp" > "$ENVF"; rm -f "$ENVF.tmp"           # cat statt mv: gleiche Datei (Rechte, Bind-Mount)
  else
    [ -s "$ENVF" ] && [ -n "$(tail -c1 "$ENVF")" ] && echo >> "$ENVF"
    printf '%s=%s\n' "$1" "$2" >> "$ENVF"
  fi
}
list_mod() {   # list_mod SCHLUESSEL TRENNER add|del EINTRAG  – COMPOSE_FILE (:) und COMPOSE_PROFILES (,)
  cur="$(env_get "$1")"
  if [ -z "$cur" ]; then
    [ "$3" = del ] && return 0
    [ "$1" = COMPOSE_FILE ] && { cur="docker-compose.yml"; [ -f "$CLOUD/docker-compose.override.yml" ] && cur="$cur:docker-compose.override.yml"; }
  fi
  new="$(printf '%s\n' "$cur" | tr "$2" '\n' | grep -vx "$4" | grep -v '^$')"
  [ "$3" = add ] && new="$(printf '%s\n%s\n' "$new" "$4")"
  env_set "$1" "$(printf '%s\n' "$new" | awk -v s="$2" 'NF && !seen[$0]++ {printf "%s%s", (n++ ? s : ""), $0}')"
}
HOST_KEYS="VISION TUYA RTL433 MATTER VOICE ZIGBEE DHCP DNSFILTER DRUCKER TELEFON WIZ DENON MUSIK MESHCORE TVGRUSS RIFFSDR RIFFSTREAM RIFFSTREAM_DIR RIFFCLOUD OMADA FRITZ VICTRON HISTORY ANWESENHEIT NTFY
 COMPOSE_FILE COMPOSE_PROFILES WHISPER_MODEL ZIGBEE_PORT ZIGBEE_ADAPTER ZIGBEE_USB ZIGBEE_CHANNEL ZIGBEE_IMAGE
 DHCP_PARENT DHCP_IP DHCP_SUBNET DHCP_GATEWAY DRUCKER_HOSTNAME"
host_report() {   # data/plugins.host: was laeuft wirklich (fuer die Plugin-Liste der Cloud)
  P="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$(svc cloud)" 2>/dev/null)"
  {
    printf '{"v":1,"mode":"docker","ts":%s,"services":{' "$(date +%s)"
    [ -n "$P" ] && docker ps -a --filter "label=com.docker.compose.project=$P" \
      --format '{{.Label "com.docker.compose.service"}} {{.State}}' | awk 'NF==2{printf "%s\"%s\":\"%s\"", (n++?",":""), $1, $2}'
    printf '},"env":{'
    n=0
    for k in $HOST_KEYS; do
      v="$(env_get "$k" | sed 's/\\/\\\\/g; s/"/\\"/g')"; [ -n "$v" ] || continue
      [ $n -gt 0 ] && printf ','; printf '"%s":"%s"' "$k" "$v"; n=$((n + 1))
    done
    printf '}}\n'
  } > "$DATA/plugins.host.tmp" 2>/dev/null && mv "$DATA/plugins.host.tmp" "$DATA/plugins.host"
}
pl_state() { printf 'id=%s\naction=%s\nstate=%s\nts=%s\n' "$PL_ID" "$PL_ACT" "$1" "$(date +%s)" > "$DATA/plugins.state"; }
pl_undo() {
  echo "-- FEHLER – alte .env zurück, Cloud läuft wie vorher"
  cat "$CLOUD/.env.vor-plugin" > "$ENVF"
  for s in $(sed -n 's/^up //p' "$1"); do docker compose rm -sf "$s" >/dev/null 2>&1; done
  for i in $(sed -n 's/^undo_image //p' "$1"); do docker image rm "$i" >/dev/null 2>&1; done
  docker compose up -d --no-deps cloud 2>&1 | tail -n 3
  return 1
}
pl_steps() {
  R="$1"
  cd "$CLOUD" || return 1
  cp -p "$ENVF" "$CLOUD/.env.vor-plugin" 2>/dev/null || touch "$CLOUD/.env.vor-plugin"
  for s in $(sed -n 's/^down //p' "$R"); do              # solange Compose-Datei/Profil noch eingebunden sind
    echo "-- Dienst $s stoppen und entfernen"
    docker compose rm -sf "$s" 2>&1 | tail -n 2
    c="$(svc "$s")"; [ -n "$c" ] && docker rm -f "$c" >/dev/null 2>&1
  done
  sed -n 's/^env //p' "$R" | while IFS= read -r kv; do echo "-- .env: $kv"; env_set "${kv%%=*}" "${kv#*=}"; done
  for f in $(sed -n 's/^file_add //p' "$R"); do list_mod COMPOSE_FILE : add "$f"; done
  for f in $(sed -n 's/^file_del //p' "$R"); do list_mod COMPOSE_FILE : del "$f"; done
  for p in $(sed -n 's/^profile_add //p' "$R"); do list_mod COMPOSE_PROFILES , add "$p"; done
  for p in $(sed -n 's/^profile_del //p' "$R"); do list_mod COMPOSE_PROFILES , del "$p"; done
  echo "-- COMPOSE_FILE=$(env_get COMPOSE_FILE)  COMPOSE_PROFILES=$(env_get COMPOSE_PROFILES)"
  docker compose config -q || { echo "Compose-Konfiguration ungültig"; pl_undo "$R"; return 1; }
  if grep -qx "build 1" "$R"; then
    echo "-- Cloud-Image bauen (dauert je nach Plugin einige Minuten)"
    docker compose build cloud || { pl_undo "$R"; return 1; }
  fi
  for s in $(sed -n 's/^up //p' "$R"); do
    echo "-- Dienst $s bauen und starten"
    docker compose up -d --build --no-deps "$s" || { pl_undo "$R"; return 1; }
  done
  echo "-- Cloud mit neuen Plugins starten"
  docker compose up -d --no-deps cloud || { pl_undo "$R"; return 1; }
  for i in $(sed -n 's/^rmimage //p' "$R"); do
    docker image rm "$i" >/dev/null 2>&1 && echo "-- Image $i gelöscht"
  done
  for d in $(sed -n 's/^purge //p' "$R"); do
    case "$d" in ""|*..*|/*|*//*|*/) echo "-- überspringe $d" ;;
      *) [ -e "$DATA/$d" ] && rm -rf "${DATA:?}/$d" && echo "-- Daten gelöscht: data/$d" ;; esac
  done
  docker image prune -f >/dev/null 2>&1
  return 0
}
do_plugin() {
  RUN="$DATA/plugins.running"
  mv "$DATA/plugins.request" "$RUN" 2>/dev/null || return 0
  PL_ID="$(sed -n 's/^id //p' "$RUN" | head -n1)"; PL_ACT="$(sed -n 's/^action //p' "$RUN" | head -n1)"
  pl_state running
  { echo "== $(now '+%d.%m.%Y %H:%M:%S') Plugin $PL_ID: $( [ "$PL_ACT" = remove ] && echo Löschen || echo Installation)"
    if pl_steps "$RUN"; then echo "== FERTIG $(now '+%d.%m.%Y %H:%M:%S')"; pl_state ok
    else echo "== FEHLER $(now '+%d.%m.%Y %H:%M:%S')"; pl_state error; fi
  } >> "$DATA/plugins.log" 2>&1
  tail -n 400 "$DATA/plugins.log" > "$DATA/plugins.log.tmp" 2>/dev/null && mv "$DATA/plugins.log.tmp" "$DATA/plugins.log"
  rm -f "$RUN"
  cd "$CLOUD" && host_report
}
if [ -f "$DATA/plugins.running" ]; then           # Updater wurde mitten in einem Auftrag beendet
  PL_ID="$(sed -n 's/^id //p' "$DATA/plugins.running" | head -n1)"; PL_ACT="$(sed -n 's/^action //p' "$DATA/plugins.running" | head -n1)"
  echo "== $(now '+%d.%m.%Y %H:%M:%S') Plugin $PL_ID: abgebrochen (Updater neu gestartet)" >> "$DATA/plugins.log"
  pl_state error; rm -f "$DATA/plugins.running"
fi

# Waechter: laeuft die Cloud nicht (beendet) oder antwortet sie 4 min lang nicht, wird sie wieder gestartet.
# Protokoll in data/watchdog.log (die letzten 200 Zeilen).
WD_N=0; WD_FAIL=0
# Container eines Dienstes ueber das Compose-Label – unabhaengig vom Namen (bis 1.37 hermit-…, jetzt pagurus-…)
svc() { docker ps -aq --filter "label=com.docker.compose.service=$1" | head -n1; }
watchdog() {
  WD_N=$((WD_N + 1)); [ $((WD_N % 4)) -eq 0 ] || return 0      # etwa jede Minute
  CID="$(svc cloud)"
  st="$([ -n "$CID" ] && docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{.State.FinishedAt}}' "$CID" 2>/dev/null)"
  case "$st" in
    running*)
      if wget -q -T 10 -O /dev/null "http://cloud:8080/api/info/public" 2>/dev/null; then WD_FAIL=0; return 0; fi
      WD_FAIL=$((WD_FAIL + 1))
      [ "$WD_FAIL" -ge 4 ] || return 0
      wd_log "Cloud antwortet seit 4 min nicht – Neustart"
      docker logs --tail 40 "$CID" >> "$DATA/watchdog.log" 2>&1
      docker restart "$CID" >/dev/null 2>&1; WD_FAIL=0 ;;
    "")
      wd_log "Cloud-Container fehlt – starte"; (cd "$CLOUD" && docker compose up -d mosquitto cloud) >> "$DATA/watchdog.log" 2>&1 ;;
    *)
      wd_log "Cloud-Container nicht aktiv ($st) – starte"
      docker logs --tail 40 "$CID" >> "$DATA/watchdog.log" 2>&1
      (cd "$CLOUD" && docker compose up -d mosquitto cloud) >> "$DATA/watchdog.log" 2>&1 ;;
  esac
}
wd_log() {
  echo "== $(now '+%d.%m.%Y %H:%M:%S') $*" >> "$DATA/watchdog.log"
  tail -n 200 "$DATA/watchdog.log" > "$DATA/watchdog.tmp" 2>/dev/null && mv "$DATA/watchdog.tmp" "$DATA/watchdog.log"
}

echo "Pagurus Cloud Updater läuft ($CLOUD)"
HR_N=0
while true; do
  watchdog
  date +%s > "$DATA/updater.alive"
  [ $((HR_N % 20)) -eq 0 ] && (cd "$CLOUD" && host_report)       # etwa alle 5 Minuten
  HR_N=$((HR_N + 1))
  [ -f "$DATA/plugins.request" ] && [ ! -f "$DATA/update.request" ] && do_plugin
  if [ -f "$DATA/update.request" ]; then
    { do_update || echo "== FEHLER beim Update"; } > "$DATA/update.log" 2>&1
    rm -f "$DATA/update.request"
    cat "$DATA/update.log"
    # Der Container des Updaters bleibt bestehen. Sein Skript liegt im Repo-Ordner und ist durch den
    # git pull bereits neu – einfach neu einlesen.
    exec sh "$CLOUD/updater/update.sh"
  fi
  sleep 15
done
