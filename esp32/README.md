# Pagurus OS für ESP32 – Klimaanlagen, Heizungsanzeige, IR-Sender, Gästeanzeige

Ersetzt das WLAN-Modul bzw. ESPHome auf einem ESP32 am UART der Klimaanlage. Spricht dieselbe
Schnittstelle wie Pagurus OS auf den Shellys (JSON-RPC über HTTP und MQTT im Gen2-Format) und
erscheint dadurch in Pagurus Cloud, Portal und App.

| Variante | Anlage | Chip | UART | Belegung |
| :------- | :----- | :--- | :--- | :------- |
| `pagurus-tclac-esp32` | TCL / Kesser (statt Tuya-Modul) | ESP32 | 9600 8E1 | TX GPIO16, RX GPIO17, DHT22 GPIO18 |
| `pagurus-midea-esp32c3` | Midea-Protokoll: Midea, Dimstal, Comfee, Qlima, Electrolux, Artel, Inventor, Carrier … | ESP32-C3 | 9600 8N1 | TX GPIO21, RX GPIO20 |
| `pagurus-midea-esp32s3` | wie oben (Midea-Protokoll) | ESP32-S3 Mini (4 MB) | 9600 8N1 | TX GPIO43, RX GPIO44 (Pins „TX“/„RX“) |

TCL und Midea-C3 entsprechen den bisherigen ESPHome-Konfigurationen.

## `climate:0`

| Feld | TCL | Midea |
| :--- | :-- | :---- |
| `output` (an/aus), `mode`, `target_C`, `current_C`, `fan`, `swing_v`, `link` | ✓ | ✓ |
| `mode` | cool, heat, dry, fan, auto | was die Anlage meldet (Liste in `modes`) |
| `target_C` | 16–31 °C, ganze Grad | 16–30 °C in 0,5er-Schritten (`min_C`, `max_C`, `step_C`) |
| `fan` | auto, low, low_mid, mid, mid_high, high | auto, low, mid, high (Liste in `fans`) |
| `swing_h` | ✓ | wenn die Anlage es meldet |
| `eco`, `turbo`, `mute` (Leise) | ✓ | ✓ (`extras` listet, was angeboten wird) |
| `sleep` (Nachtmodus) | – | ✓ |
| `outlet_C`, `compressor` | ✓ | – |
| `outdoor_C` (Außengerät) | – | ✓, wenn ein plausibler Wert kommt |
| DHT22: `ext_temperature_C`, `ext_humidity`, `temperature:0`, `humidity:0` | ✓ | – |

RPC: `Climate.Set` (beliebige Felder oben, `on` für an/aus), `Climate.Toggle`, `Climate.GetStatus`,
`Climate.SetConfig` (`beep`, `swap_pins`), Midea zusätzlich `Climate.DisplayToggle` bzw. `Climate.Set` mit
`display_toggle: true` (Anzeige am Innengerät),
TCL zusätzlich `Temperature.SetConfig` (`offset_C`); dazu `Shelly.GetDeviceInfo/GetStatus/GetConfig`,
`Sys.SetConfig`, `WiFi.SetConfig/Scan`, `MQTT.SetConfig`, `Shelly.CheckForUpdate/Update/Reboot`.

Cloud und Portal zeigen auf der Klima-Karte nur die Modi und Lüfterstufen, die das Gerät in `modes`/`fans`
meldet (ohne Angabe die TCL-Werte).

## Protokolle

- **TCL:** eigene Umsetzung nach der Beschreibung in [adaasch/AC-hack](https://github.com/adaasch/AC-hack)
  (Rahmenaufbau, Befehle 0x03/0x04/0x06).
- **Midea:** Bibliothek [dudanov/MideaUART](https://github.com/dudanov/MideaUART) 1.1.9 (MIT-Lizenz laut
  `library.json`), dieselbe, die ESPHome für `climate: platform: midea` verwendet. Nach dem Start fragt die
  Firmware die Fähigkeiten der Anlage ab (Autoconf, Befehl 0xB5) und bietet nur an, was sie meldet. Antwortet
  die Anlage darauf nicht, wird alles angeboten (Diagnosezeile: „Fähigkeiten: keine Antwort“).

## Von ESPHome umsteigen (ohne Kabel)

1. In der ESPHome-YAML den Upload im Browser freischalten und einmal aus ESPHome flashen:
   ```yaml
   web_server:
     port: 80
   ota:
     - platform: esphome
     - platform: web_server
   ```
   (bei `web_server:` eine Zeile `ota: false` entfernen)
2. `http://<IP>` → „OTA Update“ → die passende Datei hochladen:
   **`bin/pagurus-tclac-esp32.bin`** (TCL) bzw. **`bin/pagurus-midea-esp32c3.bin`** (Midea)
3. Das WLAN aus ESPHome wird nicht übernommen: nach dem Neustart mit **`pagurus-tclac-xxxxxx`** bzw.
   **`pagurus-midea-xxxxxx`** verbinden → `http://192.168.33.1` → Reiter *WLAN* → Netz wählen, Passwort, speichern
4. Unter der neuen IP Reiter *MQTT*: Server der Pagurus Cloud (`192.168.4.102:1883`), Benutzer/Passwort aus
   der `.env` der Cloud

Die Partitionstabelle von ESPHome bleibt dabei bestehen; beide Programme passen hinein.

## Per Kabel

```
esptool.py --chip esp32   --port COM5 write_flash 0x0 pagurus-tclac-esp32-factory.bin
esptool.py --chip esp32c3 --port COM5 write_flash 0x0 pagurus-midea-esp32c3-factory.bin
esptool.py --chip esp32s3 --port COM5 write_flash 0x0 pagurus-midea-esp32s3-factory.bin
```

Beim ESP32-C3 liegt die Klimaanlage auf den UART0-Pins (GPIO20/21); Pagurus OS benutzt dafür UART1, `Serial`
ist der USB-Anschluss. Nach dem Einschalten schreibt der Bootloader des C3 ein paar Zeilen auf GPIO21 –
das war mit ESPHome genauso und stört die Anlage nicht.

ESP32-S3 Mini: Anlage an die Pins **TX (GPIO43)** und **RX (GPIO44)**, `Serial` ist USB. Versorgung 5 V vom
Klima-Stecker an den **5V**-Pin, GND an GND. Die Anlage arbeitet meist mit 5-V-Pegel: vor RX des ESP einen
Pegelwandler oder Spannungsteiler (z. B. 1 kΩ in Reihe, 2 kΩ nach GND); TX des ESP (3,3 V) reicht der Anlage
in der Regel direkt. Vertauschte Leitungen lassen sich per Einstellung `swap_pins` korrigieren.
Flashen: BOOT halten, USB einstecken, dann `esptool.py --chip esp32s3 … write_flash 0x0 …-factory.bin`.

## Updates

Wie bei den Shellys über `update.json` (Reiter *System*: prüfen, installieren oder automatisch).
Jede Datei wird vor dem Umschalten per SHA-256 geprüft.

## Hinweise

- Im Lüftermodus ignoriert die Anlage die Solltemperatur.
- Midea: Im Automatikmodus und mit Eco/Turbo/Nacht regelt die Anlage den Lüfter selbst (Lüfter-Befehle
  werden dann übergangen). Eco nur beim Kühlen, Turbo beim Kühlen oder Heizen, Nacht nicht beim Entfeuchten
  oder Lüften. Turbo nutzt das Turbo-Preset, wenn die Anlage es meldet, sonst die Turbo-Lüfterstufe.
- Midea: Einen Modus bei ausgeschalteter Anlage wählen merkt ihn nur vor; er gilt beim Einschalten.
- Kommt keine Antwort von der Anlage, zeigt die Oberfläche „Keine Antwort“ – dann TX/RX prüfen
  (`Climate.SetConfig` mit `{"swap_pins": true}` tauscht sie ohne Umlöten).

## Heizungsanzeige AZ-Touch (`pagurus-aztouch-esp32`)

Die Anzeige der Arduino-Sketche *AZ_Touch_Heizung* (v12.1) auf Pagurus OS: AZ-Touch MOD 2,4" (ESP32,
ILI9341, XPT2046). Gleiche Bedienung in neuer, dunkler Oberfläche – Speicher (mit Soll) und Kessel (mit Rücklauf),
Pumpe, Brenner, Öl heute, Leitungstemperatur der Zirkulation, unten links **BOOST**, unten rechts **ZIRKULATION** mit Temperatur. Optional eine zweite
Seite **BAD** für einen Heizlüfter (Script ab v11) wie in v13.0: Raum, Soll, Status, Lüfter (L), Heizung (H), Leistung,
Verbrauch heute; Tasten **SOLL −**, **BETRIEB** ein/aus, **BOOST** (bei Störung **QUITTIEREN**), **SOLL +**. Wechsel durch
Tipp auf die Kopfzeile, nach 2 Minuten zurück zu HEIZUNG; abgefragt wird nur die sichtbare Seite. Soll und Betrieb
schreibt das Display in `hl_cfg` (die übrigen Einstellungen bleiben), Boost und Quittieren in `hl_cmd`. Anders als im Sketch:

- **Kein WLAN und keine Adressen im Programm.** WLAN über den Zugangspunkt `pagurus-aztouch-xxxxxx`
  (192.168.33.1), die Adressen im Reiter *Anzeige* der Weboberfläche: Shelly mit der Warmwasser-Logik und
  Nummer des Logik-Scripts (liest `/script/<Nr>/api_data`, Boost über `boost_trigger`), Shelly der
  Zirkulation und Nummer des Temperaturfühlers (`Switch.GetStatus`/`Switch.Set` für `switch:0`,
  `Temperature.GetStatus`). Bis das eingerichtet ist, zeigt das Display, was zu tun ist.
- **Pagurus Cloud:** MQTT wie bei den anderen Geräten, Firmware-Updates über `update.json`.
- **Weboberfläche:** Reiter *Heizung* mit den Werten, Boost und Zirkulation; dazu WLAN, MQTT, System.
- Kopfzeile **orange**, wenn von der Warmwasser-Logik seit 30 s keine Daten kamen. Antwortet eine Quelle
  nicht, wird sie nur noch alle 15 s gefragt, damit die Bedienung flott bleibt.
- Watchdog (30 s), Neustart bei weniger als 20 KB freiem Speicher – wie v12.1. Ohne WLAN startet nach
  1 Minute der Zugangspunkt, das Display versucht es parallel weiter.

| `display:0` | |
| :--- | :--- |
| Status | `page`, `bad` (`ok`, `temp`, `soll`, `status`, `on`, `boost`, `pwr`), `ww` (`ok`, `age_s`, `temp_s`, `temp_k`, `burn`, `pump`, `boost`, `cons_today`, `error`), `zirk` (`ok`, `output`, `tC`, `error`) |
| Config | `ww_ip`, `ww_sid`, `zirk_ip`, `zirk_tid` (-1 = kein Fühler), `hl_ip`, `hl_name` (Seite BAD, leer = keine), `rotation` (3 normal, 1 auf dem Kopf) |
| RPC | `Display.GetStatus`, `Display.GetConfig`, `Display.SetConfig`, `Display.Boost`, `Display.Zirk` (`on` true/false, ohne = umschalten), `Display.Page` (`page` heizung/bad) |

Erstes Aufspielen per USB (der alte Sketch hat kein OTA):

```
esptool.py --chip esp32 --port COM5 write_flash 0x0 pagurus-aztouch-esp32-factory.bin
```

Das Komplettabbild überschreibt auch die gespeicherten Einstellungen (WLAN, Adressen, MQTT). Spätere Versionen
deshalb über die Weboberfläche einspielen (*System* → *Firmware-Datei hochladen*, `pagurus-aztouch-esp32.bin`)
oder per Update – dann bleibt alles erhalten.

Danach mit `pagurus-aztouch-xxxxxx` verbinden → `http://192.168.33.1` → *WLAN* → Netz und Passwort →
nach dem Neustart unter der neuen IP Reiter *Anzeige* (Adressen) und *MQTT* (Cloud).

## IR-Sender (`pagurus-ir-esp32`)

ESP32 (DevKit) mit IR-Diode an **GPIO4 (D4)**, optional IR-Empfänger (TSOP/VS1838B, 38 kHz) zum Anlernen.
Pins im Reiter *Anschluss* änderbar (Neustart). Protokolle aus
[crankyoldgit/IRremoteESP8266](https://github.com/crankyoldgit/IRremoteESP8266) 2.8.6 (LGPL-2.1).

| Code-Schreibweise | |
| :--- | :--- |
| `NEC:0x20DF10EF` | Protokoll:Wert (Hex), Bits und Wiederholungen nach Standard des Protokolls |
| `SONY:0xA90:12:2` | Protokoll:Wert:Bits:Wiederholungen |
| `DAIKIN:11DA2700C5…` | Klima-Protokolle: kompletter Zustand als Hex-Bytes |
| `RAW:38:9000,4500,560,…` | Trägerfrequenz in kHz, Puls/Pause in µs |
| `PRONTO:0000 006D 0022 …` | Pronto-Hex |

Protokollnamen wie in IRremoteESP8266 (`NEC`, `SAMSUNG`, `SONY`, `RC5`, `RC6`, `PANASONIC`, `LG`, `JVC`, `SHARP`,
`DENON`, `NIKAI`, …; vollständige Liste über `IR.Protocols`). Empfangene Codes erscheinen in derselben
Schreibweise und können direkt gespeichert werden; unbekannte Signale als `RAW`.

| `ir:0` | |
| :--- | :--- |
| Status | `tx_pin`, `rx_pin`, `sent`, `failed`, `last` (`code`, `ago_s`), `last_error`, `entries`; `IR.GetStatus` zusätzlich `recent` (letzte 10 empfangene Codes) |
| Config | `tx_pin` (Standard 4), `tx_inverted` (Treiber aktiv low), `rx_pin` (-1 = kein Empfänger), `repeats` (0 = Standard), `entries` |
| RPC | `IR.Send` – `{code}`, `{protocol, value, bits?}` oder `{id, on?}`, jeweils optional `repeats`; `IR.Add`/`IR.Update` (`name`, `type` button/switch, `code1`, `code2`), `IR.Delete` (`id`), `IR.Protocols`, `IR.ClearRecent`, `IR.GetConfig`, `IR.SetConfig` |
| Schalter | Einträge vom Typ `switch` erscheinen als `switch:<id>` (`Switch.Set`, `Switch.Toggle`, `Switch.GetStatus`) – Zustand angenommen; ohne `code2` schaltet `code1` in beide Richtungen (TV-Power) |
| Ventilator | Einträge vom Typ `fan` erscheinen als `fan:<id>`: Status `output`, `speed` (0 = aus), `speeds`, `light`, `reverse`, `source`. RPC `Fan.Set` (`id`, `speed` 0–6 und/oder `on`, `light` true/false), `Fan.Toggle`, `Fan.LightToggle`, `Fan.Reverse`, `Fan.GetStatus`. Codes beim Anlegen in `codes`: feste Stufen `off`, `s1`…`s6` **oder** Plus/Minus-Fernbedienung `power` (An/Aus-Umschalter), `up`, `down` mit `steps` (Anzahl Stufen, Standard 3); dazu `light` (Umschalter) oder `light_on`/`light_off`, `rev`. Bei Plus/Minus fährt `Fan.Set speed` die Stufe schrittweise an (`Fan.Up`/`Fan.Down` einzeln). `on: true` schaltet auf die zuletzt benutzte Stufe. Licht mit nur einem Umschalt-Code wird nur gesendet, wenn der angenommene Zustand abweicht |
| Nachführen | mit Empfänger: Drückt jemand die Original-Fernbedienung, übernimmt das Gerät Stufe, Licht bzw. Schalterzustand (`source: remote`) |
| Ereignis | mit Empfänger: `NotifyEvent` `ir_received` mit `code` (und `entry`/`name`, wenn der Code gespeichert ist) |
| Alexa (lokal) | Hue-Bridge-Emulation: IR-Schalter und Ventilatorlicht erscheinen als Lampen (bei nur einer Lampe mit dem Gerätenamen, sonst Eintragsname bzw. „<Name> Licht“). `Alexa.SetConfig` `{"mode":"hue"}`/`"off"` (Standard aus), `Alexa.GetStatus` mit Diagnose. Licht mit nur einem Umschalt-Code: jeder Alexa-Befehl schaltet um. Echo und IR-Sender müssen im selben Subnetz sein |

Beispiele:

```
http://<IP>/rpc/IR.Send?code=NEC:0x20DF10EF
http://<IP>/rpc/IR.Send?protocol=SAMSUNG&value=0xE0E040BF
http://<IP>/rpc/Switch.Set?id=0&on=true
http://<IP>/rpc/Fan.Set?id=1&speed=2
http://<IP>/rpc/Fan.Set?id=1&on=false&light=true
```

Alle RPCs gehen auch per GET – ein Shelly Gen2/Gen3 ruft sie mit einer normalen Aktion „HTTP-Anfrage“ auf,
z. B. `http://<IP>/rpc/Fan.LightToggle?id=0`.

Deckenventilator anlernen: Empfänger anschließen und im Reiter *Anschluss* eintragen, unter *IR* Art
„Deckenventilator“ wählen, an der Original-Fernbedienung eine Taste drücken und beim passenden Feld **↓**
klicken – so für Aus, jede Stufe, Licht und Richtung. Typische Fernbedienungen senden ein eigenes Protokoll;
dann landen die Codes als `RAW` und funktionieren genauso.

Bis zu 40 Einträge (lange RAW-Codes zählen mehr). Eine IR-LED direkt am GPIO reicht nur wenige Meter;
für Raumreichweite über einen Transistor (z. B. BC337/2N2222 + Vorwiderstand an 5 V) treiben – die Logik bleibt
gleich (aktiv high).

Erstes Aufspielen per USB:

```
esptool.py --chip esp32 --port COM5 write_flash 0x0 pagurus-ir-esp32-factory.bin
```

Danach mit `pagurus-ir-xxxxxx` verbinden → `http://192.168.33.1` → *WLAN* → Netz und Passwort →
nach dem Neustart unter der neuen IP Reiter *IR* und *MQTT* (Cloud). Spätere Versionen per Update oder
*System* → *Firmware-Datei hochladen* (`pagurus-ir-esp32.bin`).

### IR-Sender auf dem Wemos D1 mini (`pagurus-ir-d1mini`)

Gleiche Firmware für den ESP8266: IR-Diode an **GPIO14 (D5)**, Empfänger z. B. an GPIO4 (D2) oder GPIO5 (D1).
Einstellungen liegen im LittleFS. Die Datei `pagurus-ir-d1mini.bin` ist schon das komplette Abbild:

- von **ESPHome** (mit `web_server` und `ota: platform: web_server`): `http://<IP>` → *OTA Update* → Datei hochladen
- von **Tasmota**: *Firmware-Upgrade* → *Upgrade by file upload*
- per USB: `esptool.py --chip esp8266 --port COM5 write_flash 0x0 pagurus-ir-d1mini.bin`

Danach mit `pagurus-ir-xxxxxx` verbinden → `http://192.168.33.1` → *WLAN*.

## Bluetooth-Brücke (`pagurus-ble-esp32`)

Hört Bluetooth-Werbung mit und gibt sie an die Pagurus Cloud weiter – genau so, wie es ein Shelly Gen2+/Gen3 als
BLU-Gateway tut. Die Cloud braucht dafür nichts Neues: BLU-Geräte erscheinen wie gewohnt als `blu-<adresse>`
(hören mehrere Gateways dasselbe Gerät, bleibt es ein Gerät), Victron-Geräte als `victron-<adresse>`.

- **BTHome v2:** Shelly BLU Button1, RC Button 4, Wall Switch 4, H&T, H&T Display, Door/Window, Motion,
  Weather Station … sowie Fühler mit BTHome-Firmware (ATC/PVVX). Je Gerät eine Komponente
  `bthomedevice:<200+platz>` (Empfang, Batterie, Paketnummer) und je Messwert `bthomesensor:<id>` mit `addr`,
  `obj_id`, `idx` – abrufbar mit `Shelly.GetComponents` (seitenweise, `offset`), Werte als
  `<prefix>/status/bthomesensor:<id>` mit `last_updated_ts`. Tasten kommen als `NotifyEvent` der
  `bthomedevice`-Komponente (`single_push`, `double_push`, `triple_push`, `long_push` … mit `idx` = Taste ab 0).
  Bis zu 32 Geräte mit je 10 Werten. **Verschlüsselte** Geräte (AES-CCM) mit eingetragenem BTHome-Schlüssel.
- **Victron Instant Readout** (Hersteller 0x02E1): Ereignis `victron` `{addr, rssi, data}` wie das Shelly-Script
  `pagurus-victron`, je Gerät höchstens alle 5 s. Entschlüsselt wird in der Cloud – den Schlüssel dort unter
  *Victron* eintragen (VictronConnect → Gerät → Zahnrad → ⋮ → Produktinfo → Instant Readout).
- **Anwesenheit** (ab 1.40.2): Anhänger mit fester Adresse, iBeacons und Schlüsselfinder (am Namen) als Ereignis
  `anwesenheit` wie das Shelly-Script `pagurus-anwesenheit`. In der Cloud unter *Anwesenheit → Bluetooth-Empfänger* die
  Brücke wählen, sie bekommt die Liste per `BleBridge.SetPresence`. Fehlt ein gesuchter Name länger als 90 s, fragt
  die Brücke jede Minute 4 s aktiv nach.
- **Übernehmen:** Unverschlüsselte BTHome-Geräte mit Empfang ab −85 dBm übernimmt die Brücke selbst (abschaltbar,
  Schwelle einstellbar). Reiter *Gefunden* listet die übrigen mit *Übernehmen* / *Ignorieren*; *Entfernen* an
  einem Gerät setzt es auf die Ignorieren-Liste.
- **Empfang:** passiv (die Brücke sendet nichts, schont die Batterien der Fühler). Weil Name und Modell oft nur in
  der Scan-Antwort stehen, fragt sie 20 s nach dem Start und danach alle 10 min für 8 s aktiv nach, solange ein
  Gerät noch ohne Modell ist (*Namen abfragen* von Hand). Das Modell (z. B. `SBHT-003C`) geht als
  `attrs.model_idname` an die Cloud.
- **Chip:** jeder ESP32 mit Bluetooth (DevKit, WROOM-32, PICO-D4-USB-Stick), keine Anschlüsse – nur USB-Strom,
  in Funkreichweite der Geräte. Programm 1,9 MB (`min_spiffs`).
- **Erstes Aufspielen per Kabel:** `bin/pagurus-ble-esp32-factory.bin` ab 0x0
  (`esptool --chip esp32 write-flash 0x0 pagurus-ble-esp32-factory.bin`), danach Updates über update.json.
- **Einrichten:** WLAN `pagurus-ble-xxxxxx` → 192.168.33.1 → *MQTT* (Server der Pagurus Cloud, Benutzer/Passwort
  aus der `.env`) und *WLAN*. Alternativ per USB (115200 Baud): eine Zeile JSON-RPC wie
  `{"id":1,"method":"MQTT.SetConfig","params":{"config":{"enable":true,"server":"192.168.4.102:1883"}}}`, die
  Antwort kommt als eine Zeile zurück.

RPC: `Shelly.GetComponents`, `BleBridge.GetStatus` (Geräte mit Werten, Gefundene, Victron, Zähler),
`BleBridge.GetConfig`, `BleBridge.SetConfig` (`{"config":{"auto_add","min_rssi","victron"}}`),
`BleBridge.SetDevice` (`{"addr","add":true,"name","key"}`; `"key":""` löscht den Schlüssel;
`"delete":true,"ignore":true` entfernt und ignoriert; `"unignore":true`), `BleBridge.Scan` (`{"duration":8}`),
`BleBridge.SetPresence` (`{"addr":[],"uuid":[],"name":[],"min_ms":10000}`), `BleBridge.PresenceScan` (`{"duration":60}`).

Formate nach [bthome.io](https://bthome.io) und der Shelly-BLE-Dokumentation (Herstellerdaten 0x0BA9,
Modell-IDs); Bluetooth über [h2zero/NimBLE-Arduino](https://github.com/h2zero/NimBLE-Arduino) (Apache-2.0).

## Tuya-BLE-Gateway (`pagurus-tuyable-esp32`)

> **Nicht mehr im Release** (ab Pagurus Cloud 1.44.0 / nächster Firmware): keine fertigen Dateien und keine
> Updates mehr. Quellcode und Env `tuyable` bleiben, selbst bauen mit `pio run -e tuyable`. Die Cloud wertet die
> Fühler nur mit dem Add-on Tuya aus (`TUYA=1` in der `.env`).

Liest Tuya-Bluetooth-Fühler **mit Original-Firmware** aus, z. B. Temperatur-/Feuchtefühler TH05/TH5 aus der
Smart-Life-/Tuya-App. Tuya verschlüsselt die Messwerte; ein Shelly kann sie deshalb nicht mithören. Das Gateway
verbindet sich alle `interval_s` Sekunden (Standard 300) mit dem Fühler, meldet sich mit dem **Local Key** an,
fragt die Datenpunkte ab und trennt wieder. Bis zu 4 Fühler. Der Fühler bleibt in der Tuya-App nutzbar.

- **Chip:** ESP32 (DevKit, WROOM-32). ESP32-S2 hat kein Bluetooth. Keine Anschlüsse nötig – nur USB-Strom,
  in Bluetooth-Reichweite des Fühlers (ca. 5–10 m, Wände dämpfen).
- **Erstes Aufspielen per Kabel:** `bin/pagurus-tuyable-esp32-factory.bin` ab Adresse 0x0
  (`esptool.py --chip esp32 write_flash 0x0 pagurus-tuyable-esp32-factory.bin` oder
  [web.esphome.io](https://web.esphome.io) → *Connect* → *Install*). Danach Updates über update.json.
- **Einrichten:** WLAN `pagurus-tuyable-xxxxxx` → 192.168.33.1 → WLAN; dann Reiter *Fühler*: Device-ID,
  Local Key und (falls bekannt) UUID eintragen. *Suchen* listet Tuya-Bluetooth-Geräte in Reichweite
  (Herstellerkennung 0x07D0) mit Adresse; *Übernehmen* trägt die Adresse ein.
- **Local Key, Device-ID, UUID** kommen aus der Tuya-Cloud, z. B. mit
  [tinytuya](https://github.com/jasonacox/tinytuya): `pip install tinytuya`, `python -m tinytuya wizard`
  (braucht ein kostenloses Projekt auf iot.tuya.com, mit der Smart-Life-App verknüpft). In `devices.json`
  stehen je Gerät `id`, `key` (= Local Key) und `uuid`. Der Local Key ändert sich, wenn der Fühler in der App
  neu hinzugefügt wird.
- **Datenpunkte:** Standard (Tuya-Kategorie `wsdcg`): DP 1 Temperatur ÷ 10, DP 2 Feuchte ÷ 1, DP 4 Batterie %.
  Die empfangenen Rohwerte stehen in der Fühlerkarte (`dps`), andere Fühler lassen sich dort umstellen.

RPC: `TuyaBle.GetStatus` (Fühler, gefundene Geräte, Phase), `TuyaBle.GetConfig`,
`TuyaBle.SetConfig` (`{"id":0,"config":{"name","mac","device_id","local_key","uuid","temp_dp","temp_div",
"hum_dp","hum_div","bat_dp","interval_s"}}`, `"delete":true` leert den Platz), `TuyaBle.Scan`, `TuyaBle.Poll`.

MQTT: `<prefix>/status/tuyable:<n>` mit `addr`, `name`, `temperature.tC`, `humidity.rh`, `battery`, `rssi`,
`age_s` (Alter der Werte), `error`. Pagurus Cloud legt daraus je Fühler ein eigenes Gerät `blu-<adresse>` an
(wie Shelly BLU); Temperatur und Feuchte stehen unter *Beschattung → Fühler*.

Protokoll nach der Beschreibung in [PlusPlus-ua/ha_tuya_ble](https://github.com/PlusPlus-ua/ha_tuya_ble)
(Home-Assistant-Integration, MIT-Lizenz); Bluetooth über
[h2zero/NimBLE-Arduino](https://github.com/h2zero/NimBLE-Arduino) (Apache-2.0).

## Brauchwasser-Wärmepumpe per Modbus (`pagurus-bwwp-esp32s3`, `pagurus-bwwp-esp32`)

Steuert Brauchwasser-Wärmepumpen mit **Vesttherm-Regler** über RS485 (Modbus RTU): Bosch/Buderus **BW270**,
BW400, Weider BWP, Ecodesign u. a. (Registerliste: Bedienungsanleitung, Kapitel 10 *Modbus-Parameter*).
Einzelgerät mit eigener Weboberfläche – keine Cloud nötig, MQTT optional.

- **Hardware:** ESP32-S3 (Super Mini/DevKit) oder ESP32 DevKit + RS485-Wandler (3,3 V, z. B. MAX3485 oder
  Modul mit automatischer Richtungsumschaltung). A/B an die Modbus-Klemmen der Wärmepumpe, GND mitführen.
  | | TX (→ DI) | RX (← RO) | DE/RE |
  |---|---|---|---|
  | ESP32-S3 | GPIO43 | GPIO44 | -1 (automatisch) |
  | ESP32 | GPIO17 | GPIO16 | -1 (automatisch) |
  Pins und DE/RE (MAX485: DE und /RE verbinden, an einen freien GPIO) in der Weboberfläche *Modbus* änderbar.
- **Busparameter:** RTU, 8 Datenbits; Parität keine → 2 Stoppbits (8N2), gerade/ungerade → 1 Stoppbit;
  19200 oder 9600 Baud; Adresse 1–247. Die Werte stehen am Gerät in Holding 114–116. *Suchen* probiert alle
  Kombinationen (Adressen 1–10).
- **Schreiben** nur, wenn am Gerät `ModbusAllowWrite` (Holding 117) = 1 ist.
- **Erstes Aufspielen per Kabel:** `pagurus-bwwp-esp32s3-factory.bin` ab 0x0
  (`esptool.py --chip esp32s3 write_flash 0x0 pagurus-bwwp-esp32s3-factory.bin`), beim ESP32
  `pagurus-bwwp-esp32-factory.bin` (`--chip esp32`). Danach WLAN `pagurus-bwwp-xxxxxx` → 192.168.33.1 → *WLAN*.

Weboberfläche: *Wärmepumpe* (Speicher-/Verdampfertemperatur, Relais, Soll, Betriebsart, PV-Modus, Ferien,
Boost), *Parameter* (alle Holding-Register lesen/schreiben, Input-Register, Roh-Lesen), *Modbus*.

RPC:

| Methode | Parameter |
|---|---|
| `BWWP.GetStatus` | – |
| `BWWP.Set` | `target_C`, `mode` (`off`, `hp`, `el`, `hp_el`, `boiler`, `hp_boiler` oder 0–5), `boost`, `pv_mode` (0–3), `pv_hp_C`, `pv_el_C`, `holiday` (0–5), `holiday_days`, `tmin_C`, `tmax_C`, `legionella` (0–2) |
| `BWWP.GetRegs` | `refresh` – alle Holding-Register mit Bezeichnung, Bereich und Wert, dazu die Input-Register |
| `BWWP.WriteReg` | `reg` oder `key`, `value`, `force` (nötig für Abtauart, Lüftertyp, Modbus-Einstellungen) |
| `BWWP.ReadRaw` | `fc` (3/4), `reg`, `n` – Diagnose |
| `BWWP.GetConfig` / `BWWP.SetConfig` | `addr`, `baud`, `parity`, `tx`, `rx`, `de`, `reg_offset`, `interval_s`, `timeout_ms` |
| `BWWP.Scan` | `max_addr` (Standard 10) |

Beispiel aus einem Shelly-Script (PV-Überschuss): `http://<ip>/rpc/BWWP.Set?boost=true` oder
`http://<ip>/rpc/BWWP.Set?target_C=60`.

Status `bwwp:0` (auch MQTT `<prefix>/status/bwwp:0`): `online`, `tC` (Speicher T2), `evap_C` (Verdampfer T1),
`target_C`, `tmin_C`, `tmax_C`, `mode`, `mode_id`, `boost`, `pv_mode`, `pv_in`, `compressor`, `heater`, `boiler`,
`fan`, `valve`, `condenser`, `pressostat`, `fan_v`, `status`, `alarm` (Bitfelder roh), `rest_days`, `fw`, `clock`,
`write_allowed`, `error`, `age_s`.


## Gästeanzeige 7" (`pagurus-gast-8048s070`)

Gästeanzeige für die Ferienwohnung auf dem Sunton **ESP32-8048S070** (ESP32-S3 N16R8, 7" 800×480 RGB,
kapazitiver Touch GT911, Netzteil über USB-C/P1). Zeigt dasselbe wie die Gäste-App auf dem TV-Stick:

- **Gäste-WLAN** mit Name, Passwort und QR-Code zum Verbinden. Quelle ist das Gäste-WLAN-Programm
  (`http://<LXC>:8080/tv/<tv_token>.json`), ersatzweise fest eingetragene Zugangsdaten. Der letzte Stand bleibt
  im Flash gespeichert und wird auch ohne Netz angezeigt.
- **Wetter** (heute, morgen, Wind in Beaufort) und **Ebbe/Flut** mit Pegel aus `heute.php`; Tipp auf eine der
  Karten öffnet den Verlauf der letzten 48 Stunden.
- **Hausinfos** aus der Gästemappe (`div.card` mit Überschrift `h3`), zwei Karten nebeneinander, blättern per
  Wischen oder automatisch; Tipp öffnet die Karte groß. Ohne Gästemappe Standardkarten (An- & Abreise, Hausregeln, Müll,
  Notfall, Gastgeber).
- Uhr, Datum, Begrüßung, Kopf- und Fußzeile frei einstellbar.
- **Foto-Diashow** von microSD (bis 32 GB, FAT32): JPG-Dateien (800×480, nicht progressiv) im Ordner `bilder`
  laufen nach `show_s` Sekunden ohne Berührung im Vollbild, je `slide_s` Sekunden; Antippen beendet sie.

**Bildschirm:** Modus *immer an* (Tag-/Nachthelligkeit) oder *Bewegung*: bei Bewegung oder Berührung hell, nach
`on_s` gedimmt, nach weiteren `dim_s` aus (`dim_s` 0 = nie aus). Berührung bei dunklem Bildschirm weckt nur auf.
Nachtzeit (`night_from`–`night_to`) begrenzt die Helligkeit.

**Bewegungsmelder:** Stecker **P5** (bzw. P4): IO17 (Standard) oder IO18 als Eingang, 3,3 V, GND. Ausgang des
Melders an IO17. Ein HC-SR501 braucht 5 V Versorgung (P1 oder USB-5 V), sein Ausgang liefert 3,3 V. AM312 läuft
direkt an 3,3 V. Signal *invertiert* für Melder mit Ausgang aktiv-low. Statt Kabel geht auch ein MQTT-Topic
(z. B. ein Shelly-Bewegungsmelder; erkannt werden `true`/`on`/`motion`/`1` oder JSON mit `motion`, `presence`,
`occupancy`, `state` …) oder `Gast.Motion` per RPC.

**Pagurus Cloud:** MQTT wie bei den anderen Geräten. Die Hintergrundbeleuchtung erscheint als `light:0`
(an/aus, Helligkeit), Bewegungen als Ereignis `motion:0` (`motion` / `no_motion`) – damit lassen sich in der
Cloud Regeln bauen (z. B. Flurlicht bei Bewegung).

| `gast:0` | |
| :--- | :--- |
| Status | `screen` (`level`, `target`, `off`, `manual_off`, `mode`, `night`), `motion` (`active`, `pir`, `mqtt`, `pin`, `age_s`), `wlan` (`ok`, `cached`, `aktiv`, `ssid`, `age_s`, `error`), `wetter` (`ok`, `temp`, `icon`), `pegel` (`ok`, `cm`, `steigt`, `hw`, `nw`), `mappe` (`from_net`, `cards`), `sd` (`ok`, `size_mb`, `fotos`), `touch` |
| Config | `title`, `eyebrow`, `footer`, `show_s` (0 = keine Diashow), `slide_s`, `wlan_url`, `ssid`, `pass` (nur schreiben), `heute_url`, `mappe_url`, `page_s`, `mode` (`always`/`motion`), `bright`, `dim`, `night_bright`, `night_from`, `night_to`, `on_s`, `dim_s`, `pir_pin` (-1, 17, 18), `pir_inv`, `motion_topic`, `rot180`, `touch_swap`, `touch_mx`, `touch_my`, `pclk_mhz` (8–20) |
| RPC | `Gast.GetStatus`, `Gast.GetConfig`, `Gast.SetConfig`, `Gast.Refresh` (Daten neu laden), `Gast.Wake`, `Gast.Motion` (`on` true/false), `Light.Set` (`on`, `brightness`), `Light.Toggle`, `Light.GetStatus` |

Erstes Aufspielen per USB (CH340, Taste BOOT nur nötig, wenn esptool nicht verbindet):

```
esptool.py --chip esp32s3 --port COM7 -b 921600 write_flash 0x0 pagurus-gast-8048s070-factory.bin
```

Danach mit `pagurus-gast-xxxxxx` verbinden (das Display zeigt den QR-Code dafür) → `http://192.168.33.1` →
*WLAN* → Netz und Passwort. Nach dem Neustart unter der neuen IP: Reiter *Inhalt* (Adresse der WLAN-Schnittstelle,
Gästemappe, Texte), *Bildschirm* (Modus, Helligkeit, Bewegungsmelder) und *MQTT* (Cloud, Passwort selbst eintragen).
Spätere Versionen per Update oder *System* → *Firmware-Datei hochladen* (`pagurus-gast-8048s070.bin`).

Am Gerät: 5× auf die Uhr tippen → Version, IP, MQTT, Stand der Datenquellen, *Daten neu laden*. `http://<IP>/screen.bmp` liefert ein
Bildschirmfoto. Flackert das Bild, `pclk_mhz` senken (Standard 14).


## Türspion 7" (`pagurus-tuer-8048s070`)

Gleiche Hardware wie die Gästeanzeige (Sunton **ESP32-8048S070**). Zeigt die Haustür aus einer **Wandtafel der
Pagurus Cloud** (ab Cloud 1.48.0):

- Startseite: Zustand des Nuki-Schlosses (abgeschlossen/aufgeschlossen/geöffnet, Tür zu/offen, Akku, „schläft“),
  die letzten Klingel- und Gesichts-Ereignisse, Knöpfe *Kamera*, *Öffnen*, *Aufschließen*, *Abschließen*.
- **Klingeln:** Bildschirm springt an, Kamerabild als laufende Einzelbilder (640×360) mit erkanntem Namen
  (grün), „Unbekannt“ (gelb) oder ohne Gesicht. Bleibt `ring_s` Sekunden offen, *Kamera* von Hand `view_s`.
- **Öffnen/Aufschließen** fragen die Tür-PIN der Tafel ab (Ziffernblock). Ohne PIN nur eine Rückfrage.
  Die Cloud prüft die PIN, sperrt nach 5 Fehlversuchen 5 Minuten und protokolliert jede Öffnung.
  Schläft das Schloss, wird der Befehl beim Aufwachen ausgeführt.

**Cloud einrichten:** *Einstellungen* → *Wandtafeln* → neue Tafel, Kamera(s) und Nuki hinzufügen, *Schalten
erlaubt* an, *Tür-PIN* setzen, unter *Binden an* das Gerät (`PAGURUS-TUER`) wählen. Bei gebundener Tafel braucht das
Gerät keinen Schlüssel (`key` = `-`), sonst den Schlüssel aus dem Tafel-Link eintragen.

| `tuer:0` | |
| :--- | :--- |
| Status | `screen`, `motion`, `cloud` (`ok`, `url`, `error`, `panel`, `control`, `pin`, `cams`), `lock`, `camera` (`fps`, `w`, `h`, `get_ms`, `dec_ms`, `error`), `ring` (`name`, `age_s`), `action` (`state`, `msg`), `touch` |
| Config | `cloud` (Standard `http://192.168.4.102:8080`), `key`, `ring_s`, `view_s`, `frame_ms`, `mode` (`always`/`motion`), `bright`, `dim`, `night_bright`, `night_from`, `night_to`, `on_s`, `dim_s`, `pir_pin`, `pir_inv`, `motion_topic`, `rot180`, `touch_swap`, `touch_mx`, `touch_my`, `pclk_mhz` |
| RPC | `Tuer.GetStatus`, `Tuer.GetConfig`, `Tuer.SetConfig`, `Tuer.Show` (`cam`, `s`), `Tuer.Refresh`, `Tuer.Wake`, `Tuer.Motion`, `Light.Set`, `Light.Toggle`, `Light.GetStatus` |

Erstes Aufspielen per USB (CH340, beim Testgerät nur mit 460800 Baud zuverlässig):

```
esptool.py --chip esp32s3 --port COM5 -b 460800 write_flash 0x0 pagurus-tuer-8048s070-factory.bin
```

Danach WLAN über `pagurus-tuer-xxxxxx` → `http://192.168.33.1` einrichten (QR-Code auf dem Display).
5× auf die Uhr tippen → Geräteinfo (IP, Cloud, Bildzeiten, Speicher). `http://<IP>/screen.bmp` liefert ein Bildschirmfoto.

## Musik-Fernbedienung 7" (`pagurus-musik-8048s070`, BETA)

Gleiche Hardware wie Gästeanzeige und Türspion (Sunton **ESP32-8048S070**). Das Display spielt selbst keinen Ton:
es bedient über eine **Wandtafel der Pagurus Cloud** (ab Cloud 1.110.0, `musik.py`) ein **Ziel** – den
Denon-/Marantz-Receiver (HEOS) oder ein Tablet mit Türspion-App und Radio-Seite (Bluetooth-Lautsprecher).

- **Jetzt:** Cover, Titel, Künstler, Album, Fortschritt, Zurück/Play-Pause/Weiter, Lautstärke (Schieber, −/+),
  am Receiver Ein/Standby, Stumm und Eingang. Oben das Ziel – antippen wechselt es.
- **Favoriten:** HEOS-Favoriten des Receivers. **Radio:** Senderliste der Tafel (wie auf den Tablets).
- **Bibliothek:** Navidrome – Zufallsmix, neue/oft/zuletzt gehörte Alben, Künstler A–Z, Alben A–Z, Suche mit
  Bildschirmtastatur. Album antippen → Titel (einzeln, ab Titel oder gemischt), Künstler → Alben oder alle gemischt.
- **Liste:** Warteschlange, laufender Titel hervorgehoben. Titel aus Navidrome führt die Cloud als Warteschlange
  (endet ein Titel, startet sie den nächsten).
- Cover holt das Display verkleinert von der Cloud und legt sie auf der SD-Karte ab (`/musik/`, abschaltbar).

**Cloud einrichten:** *Einstellungen* → *Geräte* → *Musik-Fernbedienung*: Navidrome-Adresse, Benutzer, Passwort.
*Einstellungen* → *Wandtafeln* → neue Tafel, *Schalten erlaubt* an, unter *Binden an* das Display
(`PAGURUS-MUSIK`) wählen. Tablets werden Ziel, wenn an ihrer Tafel *Radio* an ist; ganze Titel (statt Wiederholen)
ab Türspion-App 1.3.3.

| `musik:0` | |
| :--- | :--- |
| Status | `screen`, `motion`, `cloud` (`ok`, `url`, `error`, `panel`, `control`, `navidrome`, `targets`), `now` (`target`, `target_name`, `state`, `src`, `title`, `artist`, `album`, `volume`, `error`), `cover` (`key`, `count`, `ms`, `sd`, `thumbs`, `error`), `sd` (`ok`, `mb`), `touch` |
| Config | `cloud`, `key`, `sd_cache`, `mode` (`always`/`motion`, Standard `motion`), `bright`, `dim`, `night_bright`, `night_from`, `night_to`, `on_s`, `dim_s`, `pir_pin`, `pir_inv`, `motion_topic`, `rot180`, `touch_swap`, `touch_mx`, `touch_my`, `pclk_mhz` |
| RPC | `Musik.GetStatus`, `Musik.GetConfig`, `Musik.SetConfig`, `Musik.Refresh`, `Musik.Wake`, `Musik.Motion`, `Light.Set`, `Light.Toggle`, `Light.GetStatus` |

Aufspielen wie beim Türspion (`pagurus-musik-8048s070-factory.bin` ab `0x0`, 460800 Baud). WLAN über
`pagurus-musik-xxxxxx` → `http://192.168.33.1`. 5× auf die Uhr tippen → Geräteinfo. `http://<IP>/screen.bmp` =
Bildschirmfoto. Schriften neu erzeugen: `musik_assets/make_fonts.py`.

### Kleines CYD 2,8" (`pagurus-musik-2432s028`, BETA)

Dieselbe Fernbedienung für das Sunton ESP32-2432S028R (ESP32, 4 MB Flash, kein PSRAM, 320×240): gleiche Cloud-Anbindung,
gleiche Einstellungen, eigene Oberfläche (`src/musik/cyd_ui.cpp`, `cyd_hw.cpp`). Unterschiede: Cover 100 px, Listen ohne
Bilder und in Seiten zu 60 Einträgen. Panel (ILI9341/ST7789) und Touch (XPT2046, CST820) werden erkannt.
Stimmen Farben nicht: `Musik.SetConfig` mit `invert` bzw. `rgb`; `panel` 0 = erkennen, 1 = ILI9341, 2 = ST7789; `bl_pin` 0/21/27.
Touch einstellen: 5× auf die Uhr tippen → „Touch“ → zwei Kreuze antippen.
microSD-Karte (FAT32, bis 32 GB; vor dem Einschalten einstecken): Cover und Senderlogos werden darauf gespeichert.

Aufspielen: `pagurus-musik-2432s028-factory.bin` ab `0x0` (Chip `esp32`, bei Bedarf BOOT halten).

## Wetterstation 7" (`pagurus-wetter-8048s070`, BETA)

Dasselbe Board wie Musik-Fernbedienung, Türspion und Gästeanzeige (ESP32-8048S070), als reine Anzeige: Uhr mit Sekunden, Wochentag,
Datum, außen und innen Temperatur und Feuchte mit Tendenz, Wettersymbol, Tageswerte und Luftdruck-Tendenz. Die Werte
kommen von der Pagurus Cloud (ab 1.146.0, `wetter.py`) über eine **Wandtafel**, die an das Gerät gebunden ist; Fühler wählt
man in der Cloud unter Einstellungen → Wandtafeln → Wetterstation. Ohne Cloud läuft die Uhr weiter, die Messwerte werden
nach 15 min zu „--“.

- Env `wetter_8048s070` (Kern `musik_8048s070.h` mit `DEV_WETTER`, Anzeige und Netz in `src/wetter/`), Komponente `wetter:0`,
  RPC `Wetter.GetStatus/GetConfig/SetConfig/Wake/Motion/Refresh`, dazu `Light.*` für die Beleuchtung.
- Wechsel von der Musik-Fernbedienung und zurück per Firmware-Upload in der Weboberfläche, WLAN, MQTT und
  Bildschirm-Einstellungen bleiben, ebenso die Geräte-ID (`pagurus-musik-…`) und damit der Eintrag in der Cloud.
- 5× auf die Uhr tippen → Geräteinfo, `http://<IP>/screen.bmp` = Bildschirmfoto.
- Ziffern (DSEG, SIL OFL 1.1) und Symbole erzeugt `wetter_assets/make_assets.py`.

## Sprechstelle Haustür (`pagurus-sprech-a1s`)

Ai-Thinker **ESP32 Audio Kit** (Modul ESP32-A1S, Codec **ES8388**, zwei Mikrofone, 2 × 3-W-Verstärker NS4150).
Mikrofon und Lautsprecher draußen, Gegensprechen mit der **Türspion-App** auf dem Tablet (ab App 1.1.0, Cloud 1.53.0).

- **Audio:** 16 kHz, 16 Bit mono, 20-ms-Pakete per UDP, Port 7070. Das Tablet meldet sich mit `PGH` (jede Sekunde),
  die Sprechstelle antwortet `PGK`. Audio `PGA` + Folgenummer (u16 LE) + PCM in beide Richtungen.
  Wechselsprechen: Solange vom Tablet Audio kommt (+ `hold_ms`), schickt die Sprechstelle kein Mikrofon.
- **Klingeltaster:** bis zu 4, Standard KEY1, KEY3, KEY4, KEY5 (GPIO 36, 19, 23, 18) – externer Taster parallel
  zur Board-Taste bzw. vom GPIO gegen GND. Jeder Taster schickt per MQTT `NotifyEvent` `input:N` `single_push`
  (Taster 1 = `input:0`) und spielt draußen einen Gong.
- **Lautsprecher** an SPK-L und/oder SPK-R (4–8 Ω), Verstärker-Freigabe GPIO 21. Kopfhörer-Ausgang läuft mit.
- Fest belegt: I2S MCLK 0, BCLK 27, LRCK 25, DOUT 26, DIN 35, I2C SDA 33 / SCL 32.

**Cloud einrichten:** MQTT an (wie bei allen Geräten). Unter *Kameras* → *Klingel* je Taster eine Klingel anlegen,
Gerät = Sprechstelle, Eingang 1–4, Kamera(s) anhaken. Die Sprechstelle auf die Wandtafel des Tablets legen (oder
nicht – ohne Kachel nimmt die Tafel die erste Sprechstelle im Netz). Das Tablet zeigt dann „🔊 Hören“ und
„🎤 Halten zum Sprechen“; beim Klingeln hört es automatisch nach draußen.

| `intercom:0` | |
| :--- | :--- |
| Status | `codec` (`es8388`/`ac101`/`none`), `ok`, `error`, `session`, `peer`, `talk` (`idle`/`listen`/`speak`), `port`, `rx_pkts`, `tx_pkts`, `lost`, `underruns`, `mic_peak`, `spk_peak` (%), `buttons` [4], `last_button`, `last_button_ago_s`, `presses` |
| Config | `pins` [4] (−1 = aus), `inv` (gegen GND), `vol`, `mic_gain` (0–8 × 3 dB), `mic_in` (0 Board-Mikrofone, 1 LIN2/RIN2), `alc`, `ding`, `ding_vol`, `hold_ms` |
| RPC | `Intercom.GetStatus`, `Intercom.GetConfig`, `Intercom.SetConfig`, `Intercom.Ring` (`id` 0–3, Taster nachstellen), `Intercom.Tone` (Gong) |

Erstes Aufspielen per USB (Micro-USB „UART“, CP2102/CH340; vor dem Flashen ggf. BOOT halten und RST drücken):

```
esptool.py --chip esp32 --port COMx -b 460800 write_flash 0x0 pagurus-sprech-a1s-factory.bin
```

Danach WLAN über `pagurus-sprech-xxxxxx` → `http://192.168.33.1` einrichten.

## Sprach-Satellit (`pagurus-sat-s3`)

Mikrofon und Lautsprecher im Raum für das **Add-on Sprache** der Pagurus Cloud (ab Cloud 1.66.0, `VOICE=1`).
Der Satellit schickt sein Mikrofon per UDP an den Sprachdienst, der hört auf das Aktivierungswort (Standard
„Hey Jarvis“), erkennt den Befehl und antwortet als Sprache über den Satelliten. Raum des Satelliten = Raum des
Geräts in der Cloud.

**Teile je Satellit**

| Teil | Hinweis |
| :--- | :--- |
| ESP32-S3 SuperMini (ESP32-S3FH4R2, 4 MB Flash, USB-C) | auch ESP32-S3-DevKitC-1 oder Seeed XIAO ESP32S3 (Pins dann anpassen) |
| INMP441 I2S-Mikrofonmodul | runde Platine, 6 Pins |
| MAX98357A I2S-Verstärker | Adafruit 3006 oder Nachbau, 7 Pins, bis 3,2 W an 4 Ω (5 V) |
| Lautsprecher 4 Ω, 3 W, 40–50 mm | 8 Ω geht auch (leiser, ~1,8 W) |
| Taster 6 × 6 mm oder 12 mm | gegen GND |
| Elko 470 µF / 10 V + 100 nF | an VIN/GND des Verstärkers (laute Stellen ziehen bis 0,7 A) |
| optional WS2812B-Ring (z. B. 12 LEDs) | sonst die RGB-LED des SuperMini (GPIO 48) |
| USB-C-Netzteil 5 V, mind. 1 A | |

**Anschlüsse (Standard, in der Weboberfläche änderbar)**

| Modul | Pin | ESP32-S3 |
| :--- | :--- | :--- |
| INMP441 | VDD / GND | 3V3 / GND |
| | L/R | GND (linker Kanal) |
| | SCK / WS / SD | GPIO 4 / 5 / 6 |
| MAX98357A | VIN / GND | 5V / GND |
| | BCLK / LRC / DIN | GPIO 7 / 8 / 9 |
| | SD | GPIO 10 (Verstärker aus, wenn still – kein Rauschen; offen = immer an) |
| | GAIN | offen = 9 dB (GND 12 dB, VIN 6 dB) |
| | + / − | Lautsprecher (Brückenausgang, keine Seite an GND) |
| Taster | | GPIO 1 ↔ GND (BOOT-Taste GPIO 0 wirkt genauso) |
| LED | DIN | GPIO 48 (RGB-LED auf dem SuperMini) bzw. Ring an beliebigem freien GPIO, 5 V |

Nicht verwenden: GPIO 19/20 (USB), 26–37 (Flash/PSRAM), 45/46 (Strapping). Mikrofon mit etwas Abstand und
Schaumstoff vom Lautsprecher trennen, die Schallöffnung des INMP441 zur Gehäuseöffnung.

**Bedienung:** Taste kurz = zuhören (ohne Aktivierungswort) bzw. Antwort abbrechen, 2 s halten = Mikrofon aus/an.
LED blau = hört zu, blau pulsierend = denkt nach, grün = spricht, rot = Mikrofon aus, rot blinkend = Fehler,
orange blinkend = kein Sprachdienst.

**Protokoll** (UDP, Port 10700, Audio 16 kHz/16 Bit mono, 20-ms-Pakete): `PVH` Hallo (JSON, alle 2 s) → `PVK`,
`PVA` + Folgenummer (u16 LE) + PCM in beide Richtungen, `PVB` Taste, `PVS` Zustand + Ton, `PVE` Ende der Antwort,
`PVC` Einstellungen vom Dienst. Der Sprachdienst ist standardmäßig der Rechner des MQTT-Servers.

| `voice:0` | |
| :--- | :--- |
| Status | `state` (`idle`/`listen`/`think`/`speak`/`error`), `connected`, `server`, `server_ip`, `port`, `mode`, `wake`, `streaming`, `muted`, `vol`, `ok`, `error`, `rx_pkts`, `tx_pkts`, `lost`, `underruns`, `mic_peak`, `spk_peak` (%), `presses` |
| Config | `server` (leer = MQTT-Server), `port`, `mode` (`wake`/`button`), `room`, `vol`, `led`, `mic_gain` (0–42 dB), `mic_ch` (0 links, 1 rechts), `led_n`, `muted`, `pins` {`mic_sck`, `mic_ws`, `mic_sd`, `amp_bclk`, `amp_lrc`, `amp_din`, `amp_sd`, `button`, `button2`, `led`} (−1 = aus) |
| RPC | `Satellite.GetStatus`, `Satellite.GetConfig`, `Satellite.SetConfig` (`restart_required` bei Pins/Kanal/LED-Anzahl), `Satellite.Beep` (`tone`: `test`/`wake`/`ok`/`err`), `Satellite.Listen` (wie Tastendruck) |

Erstes Aufspielen per USB-C (BOOT halten, RST drücken, loslassen):

```
esptool.py --chip esp32s3 --port COMx -b 460800 write_flash 0x0 pagurus-sat-s3-factory.bin
```

Danach WLAN über `pagurus-sat-xxxxxx` → `http://192.168.33.1` einrichten, MQTT eintragen. Der Satellit erscheint
in der Cloud unter *Einstellungen → Sprache → Satelliten*; dort Raum und Lautstärke festlegen.
