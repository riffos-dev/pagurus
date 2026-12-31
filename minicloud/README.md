# RiffOS Minicloud

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.

**Teil von RiffOS.** Kleine eigenständige Zentrale auf einem ESP32, ohne Server und ohne Internet: findet RiffOS-Geräte
im WLAN, schaltet sie über eine Webseite und stellt sie per Matter für Alexa, Google Home und Apple Home bereit.
Gedacht für Ferienwohnungen und kleine Haushalte, vor allem für Stecker mit 1 MB (Gosund SP1, SP112), in die Matter und
Alexa selbst nicht hineinpassen. Technischer Name: `pagurus-minicloud`.

## Was geht

| Gerät | Webseite | Matter |
|---|---|---|
| Steckdosen und Relais (`switch`), auch mehrere Kanäle | an/aus, Leistung, Energie | Steckdose |
| Dimmer und Lampen (`light`, `cct`, `rgbw`) | an/aus, Helligkeit, Leistung | dimmbare Lampe |

Original-Shellys ab Gen2 sprechen dieselbe Schnittstelle und lassen sich ebenfalls aufnehmen.

**Noch nicht dabei:** Zeitpläne und Regeln, Rollos, Fühler, Farbe und Farbtemperatur, Leistungswerte in Matter.
Kameras, Verlauf, Benutzer und Plugins bleiben der Pagurus Cloud vorbehalten.

## Boards

| Variante | Board | Plätze in Matter |
|---|---|---|
| `s3-octal` | ESP32-S3 N16R8 / N8R8 (DevKitC-1 u. a.), empfohlen | 62 |
| `s3-quad` | ESP32-S3 N8R2, N8, N16 ohne PSRAM | 62 (ohne PSRAM weniger) |
| `esp32` | klassischer ESP32 mit 4 MB (ESP32-PICO-D4, WROOM-32) | 18 |

Jeder Schaltkanal belegt einen Platz. Über die Webseite lassen sich auch Geräte schalten, die nicht in Matter sind.

## Flashen und einrichten

```
esptool --port COMx -b 921600 write-flash --erase-all 0x0 pagurus-minicloud-<variante>-<version>-factory.bin
```

1. Das offene WLAN **RiffOS-Mini-XXXX** erscheint. Verbinden, die Seite öffnet sich von selbst (sonst http://192.168.4.1),
   WLAN eintragen, speichern.
2. Im Heimnetz http://riffos-mini.local öffnen, oder die IP-Adresse aus der Geräteliste des Routers.
3. Unter „Gefunden“ Geräte aufnehmen. Fehlt eins: „Netz durchsuchen“ oder die IP-Adresse eintragen. Haben die Geräte ein
   Kennwort, muss es vorher unter „Geräte-Zugang“ stehen (ein Kennwort für alle).
4. QR-Code in der Alexa-, Google-Home- oder Apple-Home-App scannen. Die App meldet ein nicht zertifiziertes Gerät, das
   bestätigen. Für ein zweites System „Für weiteres System öffnen“ und dort den Code eingeben.

Minicloud, Geräte und Echos/Hubs müssen im selben Netz sein (mDNS).

**BOOT-Taste (GPIO0):** 3–9 s halten = WLAN vergessen, ab 10 s = alles zurücksetzen.
**Updates:** Webseite → System → `…-ota.bin` der gleichen Variante.

## Technik

ESP-IDF 5.5 + esp-matter 1.6, Grundgerüst aus [fritz-matter](../fritz-matter/). Suche per mDNS (`_shelly._tcp`) alle zehn
Minuten, auf Knopfdruck zusätzlich Port 80 im eigenen /24-Netz. Abfrage per `Shelly.GetStatus` (Standard alle 5 s), Schalten
per `Switch.Set`, `Light.Set`, `CCT.Set`, `RGBW.Set`. Bekommt ein Gerät eine neue Adresse, erkennt die Minicloud das an der MAC
und sucht es neu; ein fremdes Gerät unter der alten Adresse wird nicht geschaltet. Abfrage und Schalten laufen getrennt, ein
ausgefallenes Gerät bremst die anderen nicht.

Matter-Kennung: Test-VID 0xFFF1 / PID 0x8000, Kopplungscode 20202021 / Diskriminator 3840 (Standard-Testdaten, bei allen
Geräten gleich). Solange noch nichts gekoppelt ist, kann jeder in Funkreichweite koppeln, also gleich nach dem Aufstellen
einbinden. Ein eigener Code je Gerät ist geplant.

Bauen:

```
docker run --rm -v "$PWD":/p espressif/esp-matter:release-v1.6_idf_v5.5.5 bash -c "cd /p/minicloud && ./build.sh"
```

Neue Version: `version.txt` erhöhen, GitHub Actions baut alle Varianten und legt das Release `minicloud-<Version>` an.
