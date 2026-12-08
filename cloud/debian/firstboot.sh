#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
#
# Pagurus Cloud – Installation beim ersten Start nach der automatischen Debian-Installation (preseed.cfg).
#
#   pagurus-firstboot --enable   Dienst anlegen und einschalten (macht preseed.cfg im Installer)
#   pagurus-firstboot            Cloud installieren (macht der Dienst beim Hochfahren)
#
# Einstellungen in /etc/default/pagurus-firstboot (optional):
#   INSTALL_ARGS="--native"          Optionen für cloud/install.sh (--docker, --demo, --no-matter …)
#   export CLOUD_PASSWORD=…          Passwort der Weboberfläche (sonst zufällig, steht dann in der .env)
# Schlägt die Installation fehl, wird sie beim nächsten Neustart wiederholt.
# Verlauf: journalctl -u pagurus-firstboot

set -u

SELF=/usr/local/sbin/pagurus-firstboot
CONF=/etc/default/pagurus-firstboot
UNIT=/etc/systemd/system/pagurus-firstboot.service
DONE=/var/lib/pagurus-firstboot.done
ISSUE=/etc/issue.d/pagurus-cloud.issue
INSTALL_URL=https://raw.githubusercontent.com/riffos-dev/pagurus/main/cloud/install.sh

if [ "${1:-}" = "--enable" ]; then
  cat > "$UNIT" <<EOF
[Unit]
Description=Pagurus Cloud – Installation beim ersten Start
Wants=network-online.target
After=network-online.target
ConditionPathExists=!$DONE

[Service]
Type=oneshot
ExecStart=$SELF
TimeoutStartSec=0
StandardOutput=journal+console
StandardError=journal+console

[Install]
WantedBy=multi-user.target
EOF
  if [ ! -f "$CONF" ]; then
    printf '%s\n' '# Optionen für cloud/install.sh (--native, --docker, --demo, --no-matter)' 'INSTALL_ARGS="--native"' > "$CONF"
    chmod 600 "$CONF"
  fi
  mkdir -p "$(dirname "$ISSUE")"
  printf '%s\n\n' 'Pagurus Cloud wird beim ersten Start installiert (Verlauf: journalctl -u pagurus-firstboot).' > "$ISSUE"
  systemctl enable pagurus-firstboot.service
  exit 0
fi

[ -f "$DONE" ] && exit 0

INSTALL_ARGS="--native"
# shellcheck disable=SC1090
[ -f "$CONF" ] && . "$CONF"

fail() {
  echo "Pagurus Cloud: FEHLER – $*" >&2
  printf '%s\n%s\n\n' "Pagurus Cloud: Installation fehlgeschlagen ($*)." \
    'Verlauf: journalctl -u pagurus-firstboot – neuer Versuch beim nächsten Neustart.' > "$ISSUE"
  exit 1
}

echo "Pagurus Cloud: warte auf Internet …"
i=0
until curl -fsS -m 15 -o /dev/null "$INSTALL_URL"; do
  i=$((i + 1))
  [ "$i" -ge 30 ] && fail "kein Internet"
  sleep 10
done

TMP="$(mktemp)"
curl -fsSL "$INSTALL_URL" -o "$TMP" || fail "Download von install.sh"
echo "Pagurus Cloud: starte install.sh install $INSTALL_ARGS --yes"
# shellcheck disable=SC2086
bash "$TMP" install $INSTALL_ARGS --yes || { rm -f "$TMP"; fail "install.sh"; }
rm -f "$TMP"

mkdir -p "$(dirname "$DONE")"
touch "$DONE"
rm -f "$CONF"                       # kann ein Passwort enthalten; steht jetzt in /opt/pagurus/cloud/.env
systemctl disable pagurus-firstboot.service >/dev/null 2>&1 || true
PORT="$(sed -n 's/^WEB_PORT=//p' /opt/pagurus/cloud/.env 2>/dev/null | tail -1)"
printf '%s\n%s\n\n' "Pagurus Cloud: http://\\4:${PORT:-8080}" \
  'Zugangsdaten: sudo cat /opt/pagurus/cloud/.env   Status: sudo pagurus-cloud status' > "$ISSUE"
echo "Pagurus Cloud: fertig."
