Eigenständige Matter-Bridge auf einem ESP32: stellt die FRITZ!DECT-Geräte einer FRITZ!Box (Steckdosen, Heizkörperregler, Lampen, Fühler, Kontakte) für Alexa, Google Home und Apple Home bereit – ohne Pagurus Cloud.

| Datei | Board |
|---|---|
| `…-s3-octal-…` | ESP32-S3 mit Octal-PSRAM (N16R8, N8R8) – empfohlen |
| `…-s3-quad-…` | ESP32-S3 mit Quad-PSRAM oder ohne (N8R2, N8, N16) |
| `…-esp32-…` | klassischer ESP32 mit 4 MB (ESP32-PICO-D4, WROOM-32), bis ca. 16 Funktionen |

`factory.bin` per USB an Adresse 0x0 (`esptool write-flash --erase-all 0x0 …`), `ota.bin` für das Update über die Weboberfläche. Einrichtung: WLAN „RiffOS-Matter-XXXX“ → http://192.168.4.1. Anleitung: [fritz-matter/README.md](https://github.com/riffos-dev/pagurus/blob/main/fritz-matter/README.md)
