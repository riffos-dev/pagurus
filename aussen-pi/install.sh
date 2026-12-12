#!/bin/bash
# Pagurus Aussenstelle auf dem Raspberry Pi einrichten (Raspberry Pi OS Lite 64 bit, Bookworm oder neuer).
#   curl -fsSL https://raw.githubusercontent.com/riffos-dev/pagurus/main/aussen-pi/install.sh | sudo bash
# oder aus dem ausgepackten Ordner:  sudo ./install.sh [http://CLOUD:8080]
# Danach: /etc/pagurus-aussen.json anpassen (Klingel-Adressen), in der Cloud eine Wandtafel Art „Außenstelle“
# an die IP des Pi binden, neu starten.
set -e
[ "$(id -u)" = 0 ] || { echo "Bitte mit sudo starten"; exit 1; }
CLOUD="${1:-http://192.168.4.102:8080}"
USR="${SUDO_USER:-pi}"; [ "$USR" = root ] && USR=pi
SRC="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
if [ ! -f "$SRC/klingel.py" ]; then                 # per curl gestartet: Dateien von GitHub holen
  SRC=$(mktemp -d)
  for f in klingel.py sprech.py kiosk.sh start.html pagurus-klingel.service pagurus-sprech.service pagurus-aussen.json.beispiel; do
    curl -fsSL "https://raw.githubusercontent.com/riffos-dev/pagurus/main/aussen-pi/$f" -o "$SRC/$f"
  done
fi
echo "== Pakete"
apt-get update
apt-get install -y --no-install-recommends cage wlr-randr alsa-utils python3-gpiozero python3-lgpio fonts-noto-color-emoji \
  || apt-get install -y --no-install-recommends cage wlr-randr alsa-utils python3-gpiozero fonts-noto-color-emoji
apt-get install -y --no-install-recommends chromium-browser 2>/dev/null || apt-get install -y --no-install-recommends chromium
echo "== Dateien"
install -d /opt/pagurus-aussen
install -m 755 "$SRC/klingel.py" "$SRC/sprech.py" "$SRC/kiosk.sh" /opt/pagurus-aussen/
install -m 644 "$SRC/start.html" /opt/pagurus-aussen/
echo "window.ZIEL='${CLOUD%/}/wd/-/tuer';" > /opt/pagurus-aussen/ziel.js
[ -f /etc/pagurus-aussen.json ] || sed "s#http://192.168.4.102:8080#${CLOUD%/}#g" "$SRC/pagurus-aussen.json.beispiel" > /etc/pagurus-aussen.json
install -m 644 "$SRC/pagurus-klingel.service" "$SRC/pagurus-sprech.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable pagurus-klingel.service pagurus-sprech.service
usermod -aG gpio,video,render,input,audio "$USR" 2>/dev/null || true
echo "== Kiosk: Autologin auf tty1, dort startet cage mit Chromium"
raspi-config nonint do_boot_behaviour B2 2>/dev/null || true      # Konsole mit Autologin
H=$(getent passwd "$USR" | cut -d: -f6)
grep -q pagurus-aussen "$H/.bash_profile" 2>/dev/null || cat >> "$H/.bash_profile" <<'P'
# Pagurus Aussenstelle: Kiosk auf dem Bildschirm (nur tty1, nicht bei SSH)
if [ "$(tty)" = /dev/tty1 ]; then exec cage -s -- /opt/pagurus-aussen/kiosk.sh; fi   # pagurus-aussen
P
chown "$USR": "$H/.bash_profile"
# Pi 3B+ (1 GB): etwas mehr Auslagerung gegen Speicherspitzen von Chromium
if [ -f /etc/dphys-swapfile ]; then sed -i 's/^CONF_SWAPSIZE=.*/CONF_SWAPSIZE=512/' /etc/dphys-swapfile; systemctl restart dphys-swapfile 2>/dev/null || true; fi
# Konsole nicht schwarz schalten
grep -q consoleblank=0 /boot/firmware/cmdline.txt 2>/dev/null || sed -i '1 s/$/ consoleblank=0/' /boot/firmware/cmdline.txt 2>/dev/null || true
echo
echo "Fertig. Jetzt:"
echo " 1. /etc/pagurus-aussen.json: je Taster GPIO und Klingel-Adresse (Cloud: Kameras → Klingel → Bearbeiten → URL-Aufruf)"
echo " 2. Cloud: Einstellungen → Wandtafeln → neue Tafel, Art „Außenstelle“, Gerät „feste IP“ = $(hostname -I | awk '{print $1}')"
echo " 3. Ton: USB-Soundkarte einstecken, \"arecord -l\" / \"aplay -l\" zeigen den Namen, unter \"audio\" eintragen; Pegel mit alsamixer"
echo "    Cloud: bei der Außenstelle \"ist auch Türsprechstelle\" anhaken"
echo " 4. sudo reboot"
echo "Test eines Tasters ohne Drücken:  python3 /opt/pagurus-aussen/klingel.py --test 0"
