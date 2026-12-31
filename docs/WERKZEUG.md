# Pagurus Werkzeug – USB-Flasher und Netzwerk-Updater

Ein Programm für alles: neue Geräte per USB flashen, alle Pagurus-Geräte im Netz finden und aktualisieren,
und für den Umstieg per WLAN den bekannten Pagurus Flasher starten.

## Start

- **Doppelklick auf `Pagurus-Werkzeug.pyw`** (Python 3 für Windows).
- **Als EXE**: einmal `tools\build_werkzeug.bat` doppelklicken → `Pagurus-Werkzeug.exe` im Hauptordner. Eine Datei,
  ohne Konsolenfenster, enthält auch den WLAN-Flasher und lädt die Firmware selbst – sie läuft auch allein,
  z. B. kopiert auf den Desktop.
- Das Werkzeug startet einen kleinen Webserver auf dem PC (Port **8270**) und öffnet `http://localhost:8270/`.
  Für USB **Chrome oder Edge** nehmen (Web Serial). „Beenden“ oben rechts stoppt das Werkzeug.
- Konsole: `python tools/pagurus_werkzeug.py [--port 8270] [--no-browser]`

Die Firmware kommt immer frisch aus `riffos-dev/pagurus` (main, `update.json` + `bin/`), wird gegen die
SHA-256 aus `update.json` geprüft und in `tools/.cache/fw/<Version>/` abgelegt. Ohne Internet nimmt das Werkzeug
`update.json` und `bin/` neben sich.

## USB flashen

1. USB-Seriell-Adapter anschließen (3,3 V!). Shelly/ESP8266: GPIO0 beim Einschalten auf GND.
   ESP32-Boards: BOOT halten, kurz RESET (viele Boards mit USB machen das selbst).
2. **Verbinden & Chip erkennen** – zeigt Chip (ESP8266/ESP8285, ESP32, ESP32-C3, ESP32-S3), Flashgröße und MAC.
3. Das Werkzeug bietet nur die Varianten an, die zum Chip und zur Flashgröße passen
   (1 MB → RF Bridge, 1-MB-Steckdose, SP112, SP1; 2 MB → Shelly Gen1; 4 MB → D1 mini). Andere stehen unter
   „Andere Varianten“.
4. **Flashen**. „Flash vorher komplett löschen“ ist für Neuinstallationen gedacht; für ein reines Neuschreiben
   ohne Verlust der Einstellungen abschalten.

ESP8266 bekommt die normale `.bin` ab 0x0, ESP32/C3/S3 das `-factory.bin` (Bootloader + Partitionen + Programm)
ab 0x0. Geschrieben wird mit esptool-js 0.6.1 (Espressif, Apache-2.0, liegt in `tools/web/`).

## Netzwerk-Update

1. Netz eintragen (vorbelegt: eigenes /24 und 192.168.3.0/24), ggf. Gerätepasswort, **Suchen**.
2. Die Tabelle zeigt alle Geräte; Pagurus-Geräte mit Variante, Version und neuester Version. Geräte mit Update
   sind vorausgewählt. Original-Shellys und Tasmota stehen grau mit „Umstieg per WLAN möglich“.
3. **Aktualisieren**. Wege:
   - **Automatisch** (Standard): das Gerät lädt selbst von GitHub (`Shelly.Update`). Klappt das nicht
     (HTTPS-Fehler, Abbruch bei schwachem WLAN, Zeit abgelaufen), geht es automatisch **über den PC** weiter.
   - **Nur über PC**: die Update-Adresse des Geräts wird kurz auf `http://<PC>:8270/fw/update.json` gestellt,
     das Gerät holt Firmware (und bei 1-MB-Geräten den Loader) per HTTP aus dem LAN, prüft wie immer die
     SHA-256 und startet neu. Danach stellt das Werkzeug die alte Update-Adresse wieder ein.
   - **Nur GitHub**.
   „Gleichzeitig“ legt fest, wie viele Geräte parallel laufen (1–4).
4. Status je Gerät: alt → neu und der Weg (GitHub / PC), oder der Fehlertext.

Für „über PC“ muss die Windows-Firewall eingehende Verbindungen auf TCP 8270 erlauben (Windows fragt beim
ersten Start; „Private Netzwerke“ zulassen).

Ohne Oberfläche: `python tools/pagurus_werkzeug.py --cli-update 192.168.3.0/24 [--local] [--parallel 2] [--password …]`

## Umstieg per WLAN

Startet den Pagurus Flasher (`tools/pagurus_flash_gui.py` bzw. `Pagurus-Flasher.exe`) für Original-Shelly-
Firmware, Tasmota oder ESPHome → Pagurus OS ohne Kabel, siehe [FLASHEN.md](FLASHEN.md).
