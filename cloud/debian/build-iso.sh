#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
#
# Baut aus dem offiziellen Debian-netinst-ISO ein Installations-ISO, das Debian und danach die
# Pagurus Cloud ohne Rückfragen installiert (preseed.cfg + firstboot.sh im zusätzlichen initrd).
# Das Original-ISO bleibt unverändert, BIOS- und UEFI-Start funktionieren weiter.
#
#   ./build-iso.sh [Optionen]
#
# Optionen:
#   --iso DATEI            vorhandenes Debian-netinst-ISO (amd64) nehmen, sonst wird das aktuelle geladen
#   --out DATEI            Ziel (Standard: pagurus-cloud-debian.iso)
#   --password PW          Passwort für den Benutzer "cloud" (sonst wird gefragt; leer = der Installer fragt)
#   --hostname NAME        Rechnername (Standard: pagurus-cloud)
#   --cloud-password PW    Passwort der Weboberfläche (sonst zufällig, steht danach in der .env)
#   --docker | --native    Art der Cloud-Installation (Standard: --native)
#   --demo                 Demo-Geräte einschalten
#   --no-matter            ohne Matter-Bridge
#   --timeout SEK          Wartezeit im Bootmenü bis zum automatischen Start (Standard 10, 0 = warten)
#
# Braucht: xorriso, cpio, gzip, curl, openssl (Debian/Ubuntu: apt install xorriso cpio curl openssl)
# ACHTUNG: Ein Stick mit diesem ISO löscht nach Ablauf der Wartezeit die erste eingebaute Festplatte!

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ISO=""
OUT="pagurus-cloud-debian.iso"
PASSWORD=""
PASSWORD_SET=0
HOSTNAME_NEW="pagurus-cloud"
CLOUD_PW=""
MODE="--native"
EXTRA=""
TIMEOUT=10
MIRROR="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd"

die() { echo "FEHLER: $*" >&2; exit 1; }
usage() { sed -n '4,24p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --iso) ISO="${2:?}"; shift ;;
    --out) OUT="${2:?}"; shift ;;
    --password) PASSWORD="${2-}"; PASSWORD_SET=1; shift ;;
    --hostname) HOSTNAME_NEW="${2:?}"; shift ;;
    --cloud-password) CLOUD_PW="${2-}"; shift ;;
    --docker) MODE="--docker" ;;
    --native) MODE="--native" ;;
    --demo) EXTRA="$EXTRA --demo" ;;
    --no-matter) EXTRA="$EXTRA --no-matter" ;;
    --timeout) TIMEOUT="${2:?}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unbekannt: $1 (Hilfe: --help)" ;;
  esac
  shift
done

for t in xorriso cpio gzip curl openssl; do command -v "$t" >/dev/null || die "$t fehlt (apt install xorriso cpio curl openssl)"; done
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] || die "--timeout braucht Sekunden"
[[ "$HOSTNAME_NEW" =~ ^[a-zA-Z0-9-]{1,63}$ ]] || die "ungültiger Rechnername"
[ "$MODE" = "--docker" ] && [[ "$EXTRA" == *--no-matter* ]] && die "--no-matter gibt es nur mit --native"

if [ "$PASSWORD_SET" = 0 ] && [ -t 0 ]; then
  read -r -s -p "Passwort für den Benutzer cloud (leer = der Installer fragt): " PASSWORD; echo
  if [ -n "$PASSWORD" ]; then
    read -r -s -p "Wiederholen: " p2; echo
    [ "$PASSWORD" = "$p2" ] || die "Passwörter verschieden"
  fi
fi

# ------------------------------------------------------------ Debian-ISO
if [ -z "$ISO" ]; then
  echo "==> Suche aktuelles Debian-netinst-ISO"
  SUMS="$(curl -fsSL "$MIRROR/SHA512SUMS")" || die "SHA512SUMS nicht ladbar"
  NAME="$(awk '$2 ~ /^debian-[0-9.]+-amd64-netinst\.iso$/ {print $2; exit}' <<<"$SUMS")"
  [ -n "$NAME" ] || die "netinst-ISO nicht in SHA512SUMS gefunden"
  SUM="$(awk -v n="$NAME" '$2==n {print $1}' <<<"$SUMS")"
  ISO="$NAME"
  if [ -f "$ISO" ] && [ "$(sha512sum "$ISO" | cut -d' ' -f1)" = "$SUM" ]; then
    echo " ✓ $ISO schon vorhanden"
  else
    echo "==> Lade $NAME"
    curl -fL --progress-bar -o "$ISO.part" "$MIRROR/$NAME"
    [ "$(sha512sum "$ISO.part" | cut -d' ' -f1)" = "$SUM" ] || { rm -f "$ISO.part"; die "Prüfsumme falsch"; }
    mv "$ISO.part" "$ISO"
    echo " ✓ Prüfsumme stimmt"
  fi
fi
[ -f "$ISO" ] || die "$ISO nicht gefunden"
xorriso -indev "$ISO" -find /install.amd/initrd.gz 2>/dev/null | grep -q initrd.gz || die "$ISO ist kein Debian-amd64-Installer"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/initrd" "$WORK/cd"

# ------------------------------------------------------------ Zusatz-initrd: preseed + Erststart
echo "==> Erzeuge Zusatz-initrd"
sed "s/pagurus-cloud/$HOSTNAME_NEW/g" "$HERE/preseed.cfg" > "$WORK/initrd/preseed.cfg"
if [ -n "$PASSWORD" ]; then
  HASH="$(openssl passwd -6 -stdin <<<"$PASSWORD")"
  awk -v h="d-i passwd/user-password-crypted password $HASH" '$0=="#PAGURUS_PASSWORD#"{print h; next} {print}' \
    "$WORK/initrd/preseed.cfg" > "$WORK/p" && mv "$WORK/p" "$WORK/initrd/preseed.cfg"
fi
cp "$HERE/firstboot.sh" "$WORK/initrd/pagurus-firstboot.sh"
{
  echo "# Optionen für cloud/install.sh (angelegt von build-iso.sh)"
  echo "INSTALL_ARGS=\"$MODE$EXTRA\""
  if [ -n "$CLOUD_PW" ]; then printf 'export CLOUD_PASSWORD=%q\n' "$CLOUD_PW"; fi
} > "$WORK/initrd/pagurus-firstboot.conf"
(cd "$WORK/initrd" && find . | cpio -o -H newc --quiet | gzip -9) > "$WORK/pagurus.gz"

# ------------------------------------------------------------ Bootmenüs
echo "==> Passe Bootmenüs an"
xorriso -osirrox on -indev "$ISO" \
  -extract /boot/grub/grub.cfg "$WORK/cd/grub.cfg" \
  -extract /isolinux/isolinux.cfg "$WORK/cd/isolinux.cfg" \
  -extract /isolinux/menu.cfg "$WORK/cd/menu.cfg" \
  -extract /isolinux/gtk.cfg "$WORK/cd/gtk.cfg" >/dev/null 2>&1
chmod u+w "$WORK"/cd/*
LABEL="Pagurus Cloud automatisch installieren (loescht die Festplatte!)"
ARGS="priority=critical vga=788 --- quiet"

# UEFI (grub): eigener Eintrag als erster, mit Wartezeit
GRUB_TO="$TIMEOUT"; [ "$TIMEOUT" = 0 ] && GRUB_TO=-1
awk -v to="$GRUB_TO" -v label="$LABEL" -v args="$ARGS" -v q="'" '
  !done && /^menuentry / {
    print "set default=0"; print "set timeout=" to
    print "menuentry " q label q " {"
    print "    set background_color=black"
    print "    linux    /install.amd/vmlinuz " args
    print "    initrd   /install.amd/initrd.gz /install.amd/pagurus.gz"
    print "}"
    done=1
  }
  {print}' "$WORK/cd/grub.cfg" > "$WORK/cd/grub.new"
grep -q "/install.amd/pagurus.gz" "$WORK/cd/grub.new" || die "grub.cfg nicht wie erwartet"

# BIOS (isolinux): eigener Eintrag als Vorgabe, Wartezeit in Zehntelsekunden
cat > "$WORK/cd/pagurus.cfg" <<EOF
label pagurus
	menu label ^$LABEL
	menu default
	kernel /install.amd/vmlinuz
	append initrd=/install.amd/initrd.gz,/install.amd/pagurus.gz $ARGS
EOF
sed -i "s/^timeout .*/timeout $((TIMEOUT * 10))/" "$WORK/cd/isolinux.cfg"
grep -q '^include gtk.cfg' "$WORK/cd/menu.cfg" || die "menu.cfg nicht wie erwartet"
sed -i 's/^include gtk.cfg/include pagurus.cfg\ninclude gtk.cfg/' "$WORK/cd/menu.cfg"
sed -i '/^default installgui/d; /^\s*menu default/d' "$WORK/cd/gtk.cfg"

# ------------------------------------------------------------ ISO schreiben
echo "==> Schreibe $OUT"
rm -f "$OUT"
xorriso -indev "$ISO" -outdev "$OUT" -boot_image any replay \
  -map "$WORK/pagurus.gz" /install.amd/pagurus.gz \
  -map "$WORK/cd/grub.new" /boot/grub/grub.cfg \
  -map "$WORK/cd/isolinux.cfg" /isolinux/isolinux.cfg \
  -map "$WORK/cd/menu.cfg" /isolinux/menu.cfg \
  -map "$WORK/cd/gtk.cfg" /isolinux/gtk.cfg \
  -map "$WORK/cd/pagurus.cfg" /isolinux/pagurus.cfg >/dev/null 2>&1 || die "xorriso fehlgeschlagen"

echo " ✓ Fertig: $OUT ($(du -h "$OUT" | cut -f1))"
echo "   Auf einen USB-Stick schreiben (z. B. Rufus im DD-Modus, balenaEtcher oder dd) und davon starten."
[ -n "$PASSWORD" ] || echo "   Der Installer fragt nur nach dem Passwort für den Benutzer cloud."
echo "   ACHTUNG: Nach ${TIMEOUT}s im Bootmenü wird die erste eingebaute Festplatte gelöscht."
