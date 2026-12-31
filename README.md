# Pagurus OS 🐚

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.
> Vor Updates eine Sicherung machen; Fehler bitte als Issue melden.

**Teil von RiffOS** – der Dachmarke für Pagurus OS (Firmware), Pagurus Cloud, RiffOS Flasher und Pagurus Werkzeug.

*Wie ein Einsiedlerkrebs, der in ein altes Schneckenhaus zieht: neues Leben für alte Shelly-Gehäuse.*

Pagurus OS ist eine freie Firmware für **Shelly-Geräte der ersten Generation** (ESP8266, 2 MB Flash). Sie gibt
den alten Geräten die **RPC-API von Shelly Gen2/Gen3**: Scripte auf Plus-, Pro- und Gen3-Geräten sprechen ein
altes Shelly 1 genauso an wie ein neues – und die alten Geräte melden Ereignisse per Webhook zurück.
Alles läuft lokal; wer eine Übersicht will, nimmt die optionale **[Pagurus Cloud](cloud/)** für zu Hause.

| Gerät | Firmware | Verhält sich wie | Besonderheiten |
|---|---|---|---|
| **Shelly 1** | `pagurus-1` | Shelly Plus 1 (`switch:0`) | SW-Eingang für AC/DC, optional Add-on-Taster |
| **Shelly 1PM** | `pagurus-1pm` | Shelly Plus 1PM | Wirkleistung, Energie, Temperatur, Schutzabschaltung, optional Add-on-Taster oder **Messfirmware** |
| **Shelly Plug S** | `pagurus-plugs` | Shelly Plus Plug S | Leistung, **Spannung, Strom, cos φ**, Gerätetaster, zwei LEDs, optional **Messfirmware** |
| **Shelly Plug** (16 A, `SHPLG-1`/`SHPLG2-1`) | `pagurus-plug` | Shelly Plus Plug S | Wirkleistung, Energie, Gerätetaster, LEDs, optional **Messfirmware** |
| **Shelly Duo** (E27/GU10, weiß) | `pagurus-duo` | Shelly Duo Bulb Gen3 (`cct:0`) | Helligkeit, Farbtemperatur 2700–6500 K, Überblenden |
| **Shelly 2.5** (`SHSW-25`) | `pagurus-25` | Shelly Plus 2PM (`switch:0`, `switch:1`) | zwei Kanäle mit Leistung, Spannung, Strom, cos φ, Energie (ADE7953), Temperatur |
| **Shelly 2.5 Rollladen** | `pagurus-25-cover` | Shelly Plus 2PM im Rollladenbetrieb (`cover:0`) | Auf/Ab/Stopp, Position nach Kalibrierfahrt, Endlagen am Motorstrom, Hinderniserkennung |
| **Shelly 3EM** (`SHEM-3`) | `pagurus-3em` | Shelly Pro 3EM (`em:0`, `emdata:0`) plus `switch:0` | drei Phasen: Leistung, Spannung, Strom, cos φ, Frequenz, Bezug/Einspeisung (ADE7880); Original-Kalibrierung und Zählerstände werden übernommen |
| **Shelly i3** (`SHIX3-1`) | `pagurus-i3` | Shelly Plus i4 (`input:0…2`, kein Relais) | drei Eingänge als Taster oder Schalter, Aktionen, MQTT, Taster in der Cloud |
| **Shelly H&T** (`SHHT-1`, Batterie) | `pagurus-ht` | Shelly Plus H&T (`temperature:0`, `humidity:0`, `devicepower:0`) | Temperatur, Feuchte, Batterie über den STM32-Koprozessor; meldet stündlich und bei Änderung, schläft dazwischen; Wachphase per Taste; nur per USB flashbar – [docs/SHELLY-HT.md](docs/SHELLY-HT.md) |
| **Shelly Dimmer 2** (`SHDM-2`) | `pagurus-dimmer2` | Shelly Dimmer Gen3 (`light:0`) | Dimmen per Taster (1 oder 2), Leistung, Energie, Temperatur, Licht bleibt beim Update an |
| **Sonoff RF Bridge 433** (R2 mit EFM8, 1 MB) | `pagurus-rfbridge` | eigene Komponente `rf`, Funksteckdosen als `switch:<n>` | Codes empfangen, speichern (Taste, Kontakt, Schalter), senden; Aktionen je Code; Standard- und Portisch-Firmware |
| **1-MB-Steckdose mit ESP8285** (Touch-Taste, ohne Messung) | `pagurus-plug1m` | `switch:0` wie Plus Plug S ohne Messung | Relais, Touch-Taste, LED je Relais/WLAN; Wechsel von ESPHome/Tasmota über eigenen 1-MB-Loader |
| **Gosund SP1** v2.3/2.4 (ESP8285, 1 MB, 16 A) | `pagurus-sp1` | `switch:0` mit Messung | Relais, Taste, LEDs, Leistung/Energie; Wechsel von Tasmota über eigenen 1-MB-Loader |
| **TCL-/Kesser-Klimaanlage** mit ESP32 am UART (statt Tuya-Modul/ESPHome) | `pagurus-tclac-esp32` | `climate:0`, DHT22 als `temperature:0`/`humidity:0` | Modus, Soll-/Raumtemperatur, Lüfter, Swing, Eco/Turbo/Leise; Anleitung in [esp32/README.md](esp32/README.md) |
| **Midea-Klimaanlage** (auch Dimstal, Comfee, Qlima, Electrolux, Artel …) mit ESP32-C3 am UART (statt WLAN-Stick/ESPHome) | `pagurus-midea-esp32c3` | `climate:0` | Modus, Soll (0,5 °C)/Raum-/Außentemperatur, Lüfter, Swing, Eco/Turbo/Leise/Nacht, Anzeige; Fähigkeiten fragt die Firmware bei der Anlage ab; Anleitung in [esp32/README.md](esp32/README.md) |
| **AZ-Touch MOD 2,4"** (ESP32, ILI9341 + Touch) als **Heizungsanzeige** | `pagurus-aztouch-esp32` | `display:0` | Speicher, Kessel, Brenner, Pumpe, Öl heute, Boost und Zirkulation per Touch – liest die Shelly-Heizungslogik; Anleitung in [esp32/README.md](esp32/README.md) |
| **ESP32-8048S070** (ESP32-S3, 7" 800×480 + Touch) als **Gästeanzeige** für die Ferienwohnung | `pagurus-gast-8048s070` | `gast:0`, Hintergrundlicht als `light:0`, Ereignis `motion:0` | Gäste-WLAN mit QR, Wetter, Ebbe/Flut, Hausinfos aus der Gästemappe; Bewegungsmelder optional; Anleitung in [esp32/README.md](esp32/README.md) |
| **ESP32-8048S070** (ESP32-S3, 7" 800×480 + Touch) als **Türspion** | `pagurus-tuer-8048s070` | `tuer:0`, Hintergrundlicht als `light:0`, Ereignis `motion:0` | Klingelbild mit erkanntem Gesicht, Nuki-Haustür öffnen per Touch mit PIN; Daten aus einer Wandtafel der Pagurus Cloud; Anleitung in [esp32/README.md](esp32/README.md) |
| **ESP32 Audio Kit** (ESP32-A1S, ES8388) als **Sprechstelle Haustür** | `pagurus-sprech-a1s` | `intercom:0`, Klingeltaster `input:0` … `input:3` | Mikrofon/Lautsprecher draußen, Gegensprechen mit der Türspion-App (Tablet), bis zu 4 Klingeltaster; Anleitung in [esp32/README.md](esp32/README.md) |
| **ESP32** (DevKit, PICO-D4-Stick, WROOM-32 – nur USB-Strom) als **Bluetooth-Brücke** | `pagurus-ble-esp32` | wie ein Shelly-BLU-Gateway: `bthomedevice:<n>`, `bthomesensor:<n>`, Victron-Ereignis | Shelly BLU/BTHome (Taster, H&T, Tür/Fenster, Bewegung …) und Victron Instant Readout an die Pagurus Cloud, ohne Shelly in Reichweite; Anleitung in [esp32/README.md](esp32/README.md) |
| **IR-Sender** (ESP32, IR-Diode an GPIO4/D4, optional IR-Empfänger) | `pagurus-ir-esp32` | `ir:0`, Schalter als `switch:<n>`, Deckenventilatoren als `fan:<n>` | Ventilator: Aus, Stufen, Licht, Richtung; NEC, Samsung, Sony, RC5/RC6, LG, Panasonic, Klima-Protokolle, RAW, Pronto senden; Tasten speichern; mit Empfänger anlernen; Anleitung in [esp32/README.md](esp32/README.md) |
| **IR-Sender** auf **Wemos D1 mini** (ESP8266, IR-Diode an GPIO14/D5) | `pagurus-ir-d1mini` | wie `pagurus-ir-esp32` | gleiche Funktionen und Weboberfläche; Anleitung in [esp32/README.md](esp32/README.md) |

> Shelly ist eine Marke der Shelly Group. Pagurus OS ist ein unabhängiges Projekt ohne Verbindung zum
> Hersteller. Benutzung auf eigene Gefahr – die Geräte arbeiten mit Netzspannung.

Varianten: `-addon` (Shelly-Temperatur-Add-on als externer Taster) und `-meter` (**Messfirmware**: nur
Energiemessung, Relais bleibt an, Reset nach Überlast nur am Gerät).

---

## Funktionen

- **Gen2-RPC über HTTP:** `GET /rpc/Switch.Set?id=0&on=true` und `POST /rpc` (JSON-RPC mit `id`, `src`, `dst`)
- **Statusfelder wie Gen2:** `output`, `source`, `timer_*`, `apower`, `voltage`, `current`, `pf`,
  `aenergy.total/by_minute`, `temperature.tC`, `errors`
- **Aktionen (Webhooks)** bei Schalten, Tastendruck, Leistungsschwellen, Überlast, Übertemperatur und Start –
  mit Platzhaltern wie `${apower}` in der URL
- **Weboberfläche auf Deutsch:** Status, Schalter/Licht, Aktionen, WLAN, System, RPC-Konsole
- **MQTT im Gen2-Format** (optional) – für die **[Pagurus Cloud](cloud/)**, Home Assistant oder Node-RED
- **Auto-Update** aus diesem Repo (`update.json`), SHA-256-geprüft, Relais bleibt beim Neustart im Zustand
- **WLAN und feste IP werden übernommen** – aus der Original-Firmware, aus Tasmota oder vom Pagurus Loader
- **Gen1-kompatibel:** `/relay/0`, `/light/0`, `/status`, `/meter/0`, `/shelly`
- **Zugangspunkt** `pagurus-…` auf **192.168.33.1** mit Captive-Portal, falls kein WLAN erreichbar ist
- **mDNS** `pagurus-<modell>-<mac>.local`, Dienst `_shelly._tcp`
  (Geräte, die schon vor 1.22 liefen, behalten ihre Kennung `hermit-<modell>-<mac>` – siehe [Umbenennung](docs/UMBENENNUNG.md))
- **Passwortschutz** optional (Benutzer `admin`, Digest oder Basic)
- **Kalibrierung pro Gerät**, bleibt auch bei Werkseinstellungen erhalten
- **MQTT im Gen2-Format** (optional) – für die Pagurus Cloud, Home Assistant oder Node-RED

## Download

- **Fertige Pakete** je Modell (Firmware, Flasher, Anleitung): **[Releases](https://github.com/oeltensack/pagurus-os/releases)**
- **Einzelne Firmware-Dateien:** Ordner **[bin/](bin/)** – immer die aktuelle Version
- **Pagurus Cloud:** Ordner **[cloud/](cloud/)**

## Schnellstart

1. Paket für dein Modell nehmen: `Pagurus-OS-<version>-Shelly-<Modell>.zip`
2. Entpacken, Doppelklick auf **`Pagurus-Flasher.pyw`** (Python 3 für Windows nötig – oder einmal
   `tools\build_exe.bat` ausführen und danach `Pagurus-Flasher.exe` nutzen)
3. **Netz durchsuchen** → Gerät wählen → **Pagurus OS installieren**

Der Flasher erkennt selbst, ob auf dem Gerät die Original-Firmware, Tasmota, der Pagurus Loader oder schon
Pagurus OS läuft, und wählt den passenden Weg. Alles Weitere: **[docs/FLASHEN.md](docs/FLASHEN.md)**

Danach ist das Gerät unter `http://<ip>/` erreichbar (deutsche Oberfläche) und aktualisiert sich auf Wunsch
selbst aus diesem Repo.

## Zusammenspiel mit Gen2/Gen3

```js
// altes Shelly 1 schalten
Shelly.call("HTTP.GET", { url: "http://192.168.0.50/rpc/Switch.Set?id=0&on=true" });

// Leistung eines alten 1PM lesen
Shelly.call("HTTP.GET", { url: "http://192.168.0.51/rpc/Switch.GetStatus?id=0" }, function (r) {
  let st = JSON.parse(r.body);          // st.output, st.apower, st.aenergy.total, st.temperature.tC
});

// Duo dimmen und warmweiß stellen
Shelly.call("HTTP.GET", { url: "http://192.168.0.70/rpc/CCT.Set?id=0&on=true&brightness=40&ct=2700" });
```

**Rückweg:** Im alten Gerät eine *Aktion* anlegen – z. B. Ereignis `input.toggle_on` →
`http://<gen2-ip>/rpc/Switch.Set?id=0&on=true`, oder an einen Script-Endpunkt
`http://<gen2-ip>/script/1/alt?ev=${event}&p=${apower}`. Fertige Scripte: **[examples/](examples/)**

## Pagurus Cloud (optional)

Eine kleine Heim-Cloud als Docker-Paket (Mosquitto + Weboberfläche), z. B. auf Proxmox, einem Raspberry Pi
oder NAS: Geräte nach Räumen, **Wäsche** (Waschmaschine/Trockner mit Fertig-Meldung und Restzeit), **Kühlgeräte**
(Kompressor-Überwachung mit Warnung bei offener Tür oder Ausfall), Energie mit
**Kosten**, Grundlast und CSV-Export, **Zeitpläne und Regeln**, Meldungen mit **Push** (ntfy/Telegram),
Firmware-Updates für alle Geräte, Sicherung der Geräte-Einstellungen, Benutzer mit Rollen – auch als App
auf dem Handy. Die Geräte verbinden sich per **MQTT im
Gen2-Format** – damit klappen auch Home Assistant und Node-RED. Shelly Plus/Pro werden ebenfalls angezeigt.

![Pagurus Cloud](docs/img/cloud.png)

Einrichtung: **[cloud/README.md](cloud/README.md)**

## Dokumentation

| Dokument | Inhalt |
|---|---|
| **[docs/FLASHEN.md](docs/FLASHEN.md)** | Flasher (grafisch, Konsole, EXE), Wege von Original-Firmware und Tasmota, Pagurus Loader, serielles Flashen, Updates, Fehlersuche |
| **[docs/GERAETE.md](docs/GERAETE.md)** | Pinbelegung, Eingänge, Messung und Kalibrierung, LEDs, WLAN-Reset, Add-on, Plug S, Duo, Dimmer 2, Shelly 2.5, i3, 3EM, RF Bridge |
| **[docs/SHELLY-HT.md](docs/SHELLY-HT.md)** | Shelly H&T Gen1: STM32-Koprozessor, Schlaf/Wachphase, Einstellungen, Flashen per USB-Seriell, Cloud |
| **[docs/API.md](docs/API.md)** | Alle RPC-Methoden, Statusfelder, Aktionen und Platzhalter, Gen1-Endpunkte, Diagnose, Unterschiede zu Gen2 |
| **[docs/WERKZEUG.md](docs/WERKZEUG.md)** | Pagurus Werkzeug: USB-Flasher (Chip-Erkennung, alle Varianten ESP8266/ESP32/C3/S3) und Netzwerk-Updater für alle Geräte, mit Update über den PC als Rückfallweg |
| **[docs/SCANNER.md](docs/SCANNER.md)** | Pagurus Scanner: findet Shelly Gen1/Gen2+, Tasmota und Pagurus OS im Netz (Windows) |
| **[cloud/](cloud/README.md)** | Pagurus Cloud: Heim-Cloud mit Übersicht, Schalten, Energieverlauf und Meldungen (Docker) |
| **[CHANGELOG.md](CHANGELOG.md)** | Versionsverlauf |
| **[examples/](examples/)** | Gen2-Scripte, u. a. Heizlüfter-Stufe 2 am 1PM mit Watchdog |

## Projektaufbau

```
src/                 Firmware: main.cpp, webui.h, device.h, tasmota_import.h, mgos_import.h, loader.cpp
bin/                 fertige Firmware (.bin, .bin.gz) und Pagurus Loader
tools/               pagurus_flash.py (Konsole), pagurus_flash_gui.py (Oberfläche), build_exe.bat, make_release.py
examples/            Gen2/Gen3-Scripte
cloud/               Pagurus Cloud (Docker: Mosquitto + Weboberfläche)
docs/                Dokumentation
update.json          Versionsliste für das Auto-Update
Pagurus-Flasher.pyw   Startdatei für den grafischen Flasher
Pagurus-Scanner.pyw   Startdatei für den Netz-Scanner
Pagurus-Werkzeug.pyw  Startdatei für USB-Flasher + Netzwerk-Updater (Browser)
```

## Selbst bauen

```bash
pip install platformio
pio run                          # alle Varianten und den Loader bauen
python3 tools/make_release.py    # bauen, bin/ füllen, update.json schreiben, dist/*.zip packen
```

PlatformIO-Umgebungen: `shelly1`, `shelly1pm`, `shelly1_addon`, `shelly1pm_addon`, `plugs`, `plug`, `duo`, `shelly1pm_meter`, `plugs_meter`, `plug_meter`, `loader`.
Flash-Layout 2 MB (`eagle.flash.2m256`): ca. 1,7 MB für Firmware und OTA, 236 KB LittleFS.

**Neue Version veröffentlichen:** Version in `platformio.ini` erhöhen → `python3 tools/make_release.py` →
committen und pushen. Die Geräte finden die neue Version über `update.json`.

## Grenzen

- Kein WebSocket-RPC, keine Shelly-Cloud, keine Shelly-App. Die Shelly-Integration von Home Assistant
  erwartet bei Gen2 einen WebSocket und funktioniert deshalb nicht – dort MQTT oder REST nutzen.
- MQTT ohne TLS (zu wenig RAM) – im eigenen Netz oder über VPN betreiben.
- Keine Scripte auf dem Gerät selbst (der ESP8266 hat dafür zu wenig RAM). Die Logik liegt auf dem Gen2/Gen3.
- Shelly Duo RGBW, Dimmer 1 und andere Gen1-Modelle werden noch nicht unterstützt.

## Lizenz

Copyright (C) 2026 D.Koch

Pagurus OS ist freie Software: Du kannst es unter den Bedingungen der **GNU General Public License**, wie von
der Free Software Foundation veröffentlicht, weitergeben und/oder verändern – entweder gemäß **Version 3**
der Lizenz oder (nach deiner Wahl) jeder späteren Version (`GPL-3.0-or-later`).

Pagurus OS wird in der Hoffnung verbreitet, dass es nützlich ist, aber **ohne jede Gewährleistung** – sogar
ohne die implizite Gewährleistung der Marktfähigkeit oder der Eignung für einen bestimmten Zweck.
Den vollständigen Lizenztext enthält [LICENSE](LICENSE).

Verwendete Bibliotheken: ESP8266-Arduino-Core (LGPL-2.1), ArduinoJson (MIT), PubSubClient (MIT).
Pagurus Cloud: FastAPI (MIT), Uvicorn (BSD), paho-mqtt (EPL-2.0/EDL-1.0), Eclipse Mosquitto (EPL-2.0/EDL-1.0).

## Mitmachen

Fehler, Wünsche und Erfahrungen mit weiteren Gen1-Modellen gern als
**[Issue](https://github.com/oeltensack/pagurus-os/issues)**. Hilfreich ist dabei die Ausgabe von
`http://<ip>/rpc/Shelly.GetDeviceInfo` und `http://<ip>/rpc/Shelly.GetStatus`.
Pull Requests sind willkommen – bitte mit `pio run` bauen und am Gerät testen.

## English summary

Pagurus OS is a free replacement firmware for first-generation **Shelly devices** (Shelly 1, 1PM, Plug,
Plug S, Duo – ESP8266, 2 MB). It exposes the **Shelly Gen2/Gen3 RPC API** (`/rpc/Switch.Set`, `Switch.GetStatus`,
webhooks, Gen2-style MQTT), so Gen2/Gen3 scripts can control old devices like new ones. It can be flashed
over the air from the stock firmware or Tasmota with the included flasher, updates itself from this
repository, and comes with an optional self-hosted **Pagurus Cloud** (Docker). UI and docs are in German.

## Danke

- **Tasmota** – Pinbelegungen, BL0937-Formeln und das Einstellungsformat, auf dem der WLAN-Import beruht
- **mgos-to-tasmota** (Mark Dornbach, GPL-3.0) – der Flasher lädt es und ändert nur die Download-Adresse
  („mg2pagurus“), um von der Original-Firmware direkt zu Pagurus OS zu wechseln
- **ESPHome**-Gerätedatenbank – Pinbelegung der Duo
