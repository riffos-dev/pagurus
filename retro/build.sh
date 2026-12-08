#!/usr/bin/env bash
# RiffOS Retro – Retrokonsole fuer das Sunton ESP32-8048S070 (Test).
# Holt Retro-Go (GPLv2, ducalex/retro-go) auf festem Stand, spielt unseren Patch ein (Ziel esp32-8048s070:
# RGB-Panel, Touch-Gamepad, SD, I2S) und baut alle Apps mit ESP-IDF 5.3.2 im Docker-Container.
# Atari 2600 (App stella-go): Kern aus Stella 3.9.3 (GPLv2+), Quelle aus dem Debian-Snapshot-Archiv,
# angepasst per stella-3.9.3-esp32.patch.
# Ergebnis: retro/out/riffos-retro-8048s070-<ver>-factory.bin (ab 0x0 flashen).
#   ./build.sh [Version]        z. B. ./build.sh test1
set -euo pipefail
cd "$(dirname "$0")"
VER="${1:-test}"
RETRO_GO_COMMIT=4ced120669750ca7228fd0414211430c1d923166   # retro-go master, 19.01.2026
IDF_IMAGE=espressif/idf:v5.3.2
APPS="launcher retro-core prboom-go gwenesis fmsx stella-go"
STELLA_URL=https://snapshot.debian.org/file/a5f56449d488579e05f80f7afd4d7126aa0f3d5d   # stella_3.9.3.orig.tar.gz
STELLA_SHA256=8b343084c7aadb41e5aeada996c1c979c6e42d99aa10131e7870308e509362eb

mkdir -p work out
if [ ! -d work/retro-go ]; then
  git clone https://github.com/ducalex/retro-go.git work/retro-go
fi
cd work/retro-go
git fetch -q origin || true
git checkout -q -f "$RETRO_GO_COMMIT"
git clean -qfdx -e '*/build/' || true
git -c user.name=build -c user.email=build@localhost am -q ../../retro-go-8048s070.patch
cd ../..

# Stella-Kern (nur die benoetigten Dateien) holen und anpassen
STELLA_FILES="\
  emucore/Booster.cxx emucore/Booster.hxx \
  emucore/Cart.cxx emucore/Cart.hxx \
  emucore/Cart0840.cxx emucore/Cart0840.hxx \
  emucore/Cart2K.cxx emucore/Cart2K.hxx \
  emucore/Cart3E.cxx emucore/Cart3E.hxx \
  emucore/Cart3F.cxx emucore/Cart3F.hxx \
  emucore/Cart4A50.cxx emucore/Cart4A50.hxx \
  emucore/Cart4K.cxx emucore/Cart4K.hxx \
  emucore/Cart4KSC.cxx emucore/Cart4KSC.hxx \
  emucore/CartAR.cxx emucore/CartAR.hxx \
  emucore/CartBF.cxx emucore/CartBF.hxx \
  emucore/CartBFSC.cxx emucore/CartBFSC.hxx \
  emucore/CartCM.cxx emucore/CartCM.hxx \
  emucore/CartCTY.cxx emucore/CartCTY.hxx \
  emucore/CartCV.cxx emucore/CartCV.hxx \
  emucore/CartDF.cxx emucore/CartDF.hxx \
  emucore/CartDFSC.cxx emucore/CartDFSC.hxx \
  emucore/CartDPC.cxx emucore/CartDPC.hxx \
  emucore/CartDPCPlus.cxx emucore/CartDPCPlus.hxx \
  emucore/CartE0.cxx emucore/CartE0.hxx \
  emucore/CartE7.cxx emucore/CartE7.hxx \
  emucore/CartEF.cxx emucore/CartEF.hxx \
  emucore/CartEFSC.cxx emucore/CartEFSC.hxx \
  emucore/CartF0.cxx emucore/CartF0.hxx \
  emucore/CartF4.cxx emucore/CartF4.hxx \
  emucore/CartF4SC.cxx emucore/CartF4SC.hxx \
  emucore/CartF6.cxx emucore/CartF6.hxx \
  emucore/CartF6SC.cxx emucore/CartF6SC.hxx \
  emucore/CartF8.cxx emucore/CartF8.hxx \
  emucore/CartF8SC.cxx emucore/CartF8SC.hxx \
  emucore/CartFA.cxx emucore/CartFA.hxx \
  emucore/CartFA2.cxx emucore/CartFA2.hxx \
  emucore/CartFE.cxx emucore/CartFE.hxx \
  emucore/CartMC.cxx emucore/CartMC.hxx \
  emucore/CartSB.cxx emucore/CartSB.hxx \
  emucore/CartUA.cxx emucore/CartUA.hxx \
  emucore/CartX07.cxx emucore/CartX07.hxx \
  emucore/CompuMate.cxx emucore/CompuMate.hxx \
  emucore/Control.cxx emucore/Control.hxx \
  emucore/Driving.cxx emucore/Driving.hxx \
  emucore/Genesis.cxx emucore/Genesis.hxx \
  emucore/Joystick.cxx emucore/Joystick.hxx \
  emucore/Keyboard.cxx emucore/Keyboard.hxx \
  emucore/KidVid.cxx emucore/KidVid.hxx \
  emucore/M6502.cxx emucore/M6502.hxx \
  emucore/M6532.cxx emucore/M6532.hxx \
  emucore/MD5.cxx emucore/MD5.hxx \
  emucore/MindLink.cxx emucore/MindLink.hxx \
  emucore/NullDev.cxx emucore/NullDev.hxx \
  emucore/Paddles.cxx emucore/Paddles.hxx \
  emucore/Props.cxx emucore/Props.hxx \
  emucore/Random.cxx emucore/Random.hxx \
  emucore/Switches.cxx emucore/Switches.hxx \
  emucore/System.cxx emucore/System.hxx \
  emucore/TIA.cxx emucore/TIA.hxx \
  emucore/TIASnd.cxx emucore/TIASnd.hxx \
  emucore/TIATables.cxx emucore/TIATables.hxx \
  emucore/Thumbulator.cxx emucore/Thumbulator.hxx \
  emucore/TrackBall.cxx emucore/TrackBall.hxx \
  emucore/M6502.ins emucore/DefProps.hxx \
  emucore/Device.hxx emucore/Event.hxx \
  emucore/Serializable.hxx emucore/CartCTYTunes.hxx \
  common/bspf.hxx common/Array.hxx common/Base.hxx \
  common/Base.cxx common/StellaKeys.hxx \
  common/StringList.hxx \
"
if [ ! -f work/stella_3.9.3.orig.tar.gz ]; then
  curl -fsSL -o work/stella_3.9.3.orig.tar.gz "$STELLA_URL"
fi
echo "$STELLA_SHA256  work/stella_3.9.3.orig.tar.gz" | sha256sum -c -
STELLA_DIR=work/retro-go/stella-go/components/stella/stella
rm -rf "$STELLA_DIR" && mkdir -p "$STELLA_DIR"
tar -xzf work/stella_3.9.3.orig.tar.gz -C "$STELLA_DIR" --strip-components=2 \
  $(for f in $STELLA_FILES; do echo "stella-3.9.3/src/$f"; done)
patch -s -p1 -d "$STELLA_DIR" < stella-3.9.3-esp32.patch

docker run --rm -v "$PWD/work/retro-go:/project" -w /project -e PROJECT_VER="riffos-$VER" "$IDF_IMAGE" bash -c \
  "git config --global --add safe.directory '*'; python rg_tool.py --target=esp32-8048s070 release $APPS"

cp "work/retro-go/retro-go_riffos-${VER}_esp32-8048s070.img" "out/riffos-retro-8048s070-${VER}-factory.bin"
sha256sum "out/riffos-retro-8048s070-${VER}-factory.bin"
