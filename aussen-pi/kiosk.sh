#!/bin/sh
# Wird von cage gestartet (siehe ~/.bash_profile): Bildschirm drehen, Mauszeiger weg, Chromium im Kiosk.
CONF=/etc/pagurus-aussen.json
ROT=$(python3 -c "import json;print(json.load(open('$CONF')).get('rotate',90))" 2>/dev/null || echo 90)
OUT=$(wlr-randr 2>/dev/null | awk '/^[A-Za-z]/{print $1; exit}')
[ -n "$OUT" ] && [ "$ROT" != "0" ] && wlr-randr --output "$OUT" --transform "$ROT"
# Chromium wieder starten, falls er abstuerzt; Startseite wartet auf die Cloud
while true; do
  chromium-browser --kiosk --noerrdialogs --disable-infobars --incognito --no-first-run \
    --disable-translate --disable-features=Translate,TouchpadOverscrollHistoryNavigation \
    --autoplay-policy=no-user-gesture-required --check-for-update-interval=31536000 \
    --password-store=basic --ozone-platform=wayland \
    --renderer-process-limit=1 --disable-extensions --disable-sync --disable-background-networking \
    --disk-cache-size=1 --js-flags=--max-old-space-size=128 \
    file:///opt/pagurus-aussen/start.html 2>/dev/null || chromium --kiosk --incognito --ozone-platform=wayland \
    file:///opt/pagurus-aussen/start.html
  sleep 3
done
