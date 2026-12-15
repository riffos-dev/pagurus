#!/bin/sh
# Start des Druckdienstes: CUPS-Daten in /data (Warteschlangen, Treiber, wartende Auftraege bleiben bei Updates),
# mDNS fuer AirPrint (DRUCKER_MDNS=0 schaltet ab), dann das Steuerprogramm (startet und ueberwacht cupsd).
set -u
mkdir -p /data/cups /data/spool /data/cmd /data/inbox
# Einstellungen von CUPS (printers.conf, ppd/) dauerhaft unter /data/cups
if [ ! -f /data/cups/.pagurus ]; then cp -an /etc/cups.dist/. /data/cups/ && touch /data/cups/.pagurus; fi
rm -rf /etc/cups /var/spool/cups
ln -s /data/cups /etc/cups
ln -s /data/spool /var/spool/cups
mkdir -p /var/spool/cups/tmp /run/cups /run/dbus
chown -R root:lp /data/spool 2>/dev/null; chmod 0710 /data/spool; chmod 1770 /data/spool/tmp 2>/dev/null
if [ "${DRUCKER_MDNS:-1}" != 0 ]; then
  rm -f /run/dbus/pid /run/avahi-daemon/pid
  dbus-daemon --system --fork 2>&1 | tail -n 2
  # Name im Netz (mDNS/AirPrint): <Drucker> @ <DRUCKER_HOSTNAME>, Adresse <DRUCKER_HOSTNAME>.local – nicht der Rechnername
  HN="$(printf '%s' "${DRUCKER_HOSTNAME:-RiffOS}" | tr -c 'A-Za-z0-9-' '-' | sed 's/^-*//; s/-*$//' | cut -c1-63)"
  [ -n "$HN" ] && sed -i "s/^#\?host-name=.*/host-name=$HN/" /etc/avahi/avahi-daemon.conf
  [ -n "${DRUCKER_IFACES:-}" ] && sed -i "s/^#\?allow-interfaces=.*/allow-interfaces=${DRUCKER_IFACES}/" /etc/avahi/avahi-daemon.conf
  avahi-daemon -D --no-chroot --no-drop-root 2>&1 | tail -n 2 || echo "Avahi startet nicht – AirPrint-Ankündigung aus, Drucken per Adresse geht trotzdem"
fi
exec python3 -I /app/pagurus_drucker.py
