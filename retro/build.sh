#!/usr/bin/env bash
# RiffOS Retro – Retrokonsole fuer das Sunton ESP32-8048S070 (Test).
# Holt Retro-Go (GPLv2, ducalex/retro-go) auf festem Stand, spielt unseren Patch ein (Ziel esp32-8048s070:
# RGB-Panel, Touch-Gamepad, SD, I2S) und baut alle Apps mit ESP-IDF 5.3.2 im Docker-Container.
# Ergebnis: retro/out/riffos-retro-8048s070-<ver>-factory.bin (ab 0x0 flashen).
#   ./build.sh [Version]        z. B. ./build.sh test1
set -euo pipefail
cd "$(dirname "$0")"
VER="${1:-test}"
RETRO_GO_COMMIT=4ced120669750ca7228fd0414211430c1d923166   # retro-go master, 19.01.2026
IDF_IMAGE=espressif/idf:v5.3.2
APPS="launcher retro-core prboom-go gwenesis fmsx"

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

docker run --rm -v "$PWD/work/retro-go:/project" -w /project -e PROJECT_VER="riffos-$VER" "$IDF_IMAGE" bash -c \
  "git config --global --add safe.directory '*'; python rg_tool.py --target=esp32-8048s070 release $APPS"

cp "work/retro-go/retro-go_riffos-${VER}_esp32-8048s070.img" "out/riffos-retro-8048s070-${VER}-factory.bin"
sha256sum "out/riffos-retro-8048s070-${VER}-factory.bin"
