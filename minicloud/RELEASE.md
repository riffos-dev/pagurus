Kleine Zentrale auf einem ESP32: findet RiffOS-Geräte im WLAN, schaltet sie über eine Webseite und stellt sie per Matter für Alexa, Google Home und Apple Home bereit, ohne Server.

| Datei | Board |
|---|---|
| `…-s3-octal-…` | ESP32-S3 mit Octal-PSRAM (N16R8, N8R8), empfohlen |
| `…-s3-quad-…` | ESP32-S3 mit Quad-PSRAM oder ohne (N8R2, N8, N16) |
| `…-esp32-…` | klassischer ESP32 mit 4 MB (ESP32-PICO-D4, WROOM-32), bis 18 Plätze in Matter |

`factory.bin` per USB an Adresse 0x0 (`esptool write-flash --erase-all 0x0 …`), `ota.bin` für das Update über die Webseite. Einrichtung: WLAN „RiffOS-Mini-XXXX“, dann http://192.168.4.1. Anleitung: [minicloud/README.md](https://github.com/riffos-dev/pagurus/blob/main/minicloud/README.md)
