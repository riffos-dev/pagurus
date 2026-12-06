#!/bin/bash
# Baut alle Varianten in der esp-matter-Umgebung (Docker: espressif/esp-matter:release-v1.6_idf_v5.5.5)
#   docker run --rm -v "$PWD":/p -w /p/fritz-matter espressif/esp-matter:release-v1.6_idf_v5.5.5 ./build.sh [variante …]
set -e
cd "$(dirname "$0")"
VER=$(head -1 version.txt)
VARIANTS=${*:-"s3-octal s3-quad esp32"}
mkdir -p dist
for v in $VARIANTS; do
  case $v in s3-*) T=esp32s3 ;; esp32) T=esp32 ;; *) echo "unbekannte Variante $v"; exit 1 ;; esac
  B=build-$v
  idf.py -B $B -D IDF_TARGET=$T -D SDKCONFIG=$B/sdkconfig -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.$v" build
  N=pagurus-fritz-matter-$v-$VER
  cp $B/pagurus-fritz-matter.bin dist/$N-ota.bin
  ( cd $B && python -m esptool --chip $T merge-bin -o ../dist/$N-factory.bin @flash_args ) 2>/dev/null || \
  ( cd $B && python -m esptool --chip $T merge_bin -o ../dist/$N-factory.bin @flash_args )
  ls -l dist/$N-*
  python - "$B" "$v" <<'PY'
import json,sys,os
b,v=sys.argv[1],sys.argv[2]
d=json.load(open(os.path.join(b,'project_description.json')))
sz=os.path.getsize(os.path.join(b,'pagurus-fritz-matter.bin'))
print(f"{v}: App {sz/1024:.0f} KB")
PY
done
