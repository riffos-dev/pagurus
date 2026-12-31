# Geräte

## Übersicht

| | Shelly 1 | Shelly 1PM | Plug S | Plug (16 A) | Duo (E27/GU10) | Dimmer 2 |
|---|---|---|---|---|---|---|
| Firmware | `pagurus-1` | `pagurus-1pm` | `pagurus-plugs` | `pagurus-plug` | `pagurus-duo` | `pagurus-dimmer2` |
| Add-on-Variante | `pagurus-1-addon` | `pagurus-1pm-addon` | – | – | – | – |
| Messfirmware | – | `pagurus-1pm-meter` | `pagurus-plugs-meter` | `pagurus-plug-meter` | – | – |
| Gen1-Typ | `SHSW-1` | `SHSW-PM` | `SHPLG-S` | `SHPLG-1` / `SHPLG2-1` | `SHBDUO-1` | `SHDM-2` |
| Pagurus-Modell | `PAGURUS-1` | `PAGURUS-1PM` | `PAGURUS-PLUGS` | `PAGURUS-PLUG` | `PAGURUS-DUO` | `PAGURUS-DIMMER2` |
| Gen2-Komponente | `switch:0`, `input:0` | `switch:0`, `input:0` | `switch:0`, `input:0` | `switch:0`, `input:0` | `cct:0` | `light:0`, `input:0`, `input:1` |
| Relais | GPIO4 | GPIO15 | GPIO15 | GPIO4 | – | – (STM32, Reset GPIO5, BOOT0 GPIO4) |
| Eingang | SW, GPIO5 | SW, GPIO4 | Taster, GPIO13 (Pull-up) | Taster, GPIO12 (gedrückt = HIGH) | – | SW1 GPIO14, SW2 GPIO12 |
| LED | – | GPIO0 (invertiert) | GPIO0 Relais, GPIO2 WLAN | GPIO14 rot Relais, GPIO16 blau WLAN, GPIO13 grün aus | – | GPIO16 (invertiert) |
| Messchip | – | BL0937 (CF GPIO5) | BL0937 (CF GPIO5, CF1 GPIO14, SEL GPIO12) | HLW8012 (nur CF GPIO5) | – | im STM32 (UART GPIO1/3) |
| Temperatur | – | NTC am ADC | NTC am ADC | – | – | NTC am ADC |
| Licht | – | – | – | – | PWM kalt GPIO5, warm GPIO4 | Phasenabschnitt/-anschnitt über STM32 |
| Abschaltleistung ab Werk | – | 3500 W | 2500 W | 3500 W | – | 250 W |
| Nach Stromausfall ab Werk | aus | aus | aus | aus | **an** | letzter Zustand |

Alle Shellys: ESP8266, 2 MB Flash. Die Sonoff RF Bridge und die Gosund SP112/SP1 haben 1 MB (siehe unten). Die Oberfläche zeigt unter
Status → Flash die echte Chipgröße.

---

## WLAN mit mehreren Access Points

Bei mehreren APs mit gleichem Namen (Mesh, Omada, UniFi …) verbindet sich der ESP8266 von sich aus mit dem
ersten gefundenen und bleibt dort, auch wenn ein näherer AP da ist. Pagurus OS wählt deshalb vor dem Verbinden
den stärksten AP. Fällt der Empfang unter −70 dBm, sucht es alle 5 Minuten nach einem mindestens 8 dB
besseren AP und wechselt (kurze Unterbrechung von 1–3 s). Einstellbar unter **WLAN**; dort steht auch, mit
welchem AP (BSSID) und Kanal das Gerät verbunden ist.

## Eingang (Shelly 1 / 1PM / Plug S / Plug)

**Eingangsmodus** (Reiter Schalter):

| Modus | Wirkung aufs Relais |
|---|---|
| Folgen | Schalter an = Relais an (Standard bei 1/1PM) |
| Umschalten bei jeder Flanke | jede Änderung schaltet um |
| Taster | jeder Druck schaltet um (Standard bei Plug S) |
| Getrennt | Relais bleibt unberührt, nur Ereignisse |

- **Typ** Schalter oder Taster bestimmt die Ereignisse (`toggle_on/off` bzw. `button_push/doublepush/longpush/down/up`).
- **Eingangsfilter:** *Wechselspannung* überbrückt 50-Hz-Halbwellen, *Nur Pegel* liest den reinen Pegel.
  Beim Shelly 1 liefert der SW-Eingang schon intern einen geglätteten Pegel – dort reicht „Nur Pegel“.
- **Hinweis Shelly 1:** Der SW-Eingang schaltet bei **L und bei N** – das liegt an der nicht getrennten
  Stromversorgung im Gerät und ist bei der Original-Firmware genauso. Für einen potenzialfreien Eingang die
  Add-on-Variante nutzen.
- **Eingang messen (roh):** zeigt HIGH-Anteil und Flanken in 200 ms – hilfreich bei unklarem Verhalten.

## WLAN zurücksetzen

| Gerät | Vorgehen |
|---|---|
| Shelly 1 / 1PM / 2.5 / Plug S / Dimmer 2 / i3 | innerhalb der ersten 60 s nach dem Einschalten den Eingang bzw. Taster (beim Dimmer und i3 SW1) 5× ein und aus (10 Flanken) |
| Duo | Lampe 5× kurz hintereinander aus- und einschalten, jeweils unter 6 s an. Es zählen nur echte Stromunterbrechungen, keine Neustarts nach Updates |
| Shelly 2.5 | zusätzlich: Taster auf der Platine 10 s gedrückt halten |
| alle | Weboberfläche → System → Werkseinstellungen |

Danach öffnet das Gerät den Zugangspunkt `pagurus-<modell>-<mac>` auf 192.168.33.1. Nach einem Reset
werden die alten WLAN-Daten aus Original-Firmware oder Tasmota **nicht** erneut übernommen.

---

## Messung und Kalibrierung

### Shelly 1PM

Der 1PM misst mit einem **BL0937** nur die Wirkleistung (CF). Standardfaktor wie bei Tasmota:
**1,7066 W/Hz** (1362 × 12530 / 10 / Pulsdauer in µs). Die Werkskalibrierung der Original-Firmware geht
beim Flashen verloren – deshalb jedes Gerät einmal kalibrieren.

### Shelly Plug S

BL0937 mit Leistung (CF) und – abwechselnd alle 2 s – **Spannung und Strom** (CF1, umgeschaltet über SEL).
Bei der Plug S misst der Chip bei **SEL HIGH die Spannung**. Daraus ergeben sich `voltage`, `current` und `pf`.
Standardfaktoren: 0,16029 V/Hz und 0,01155 A/Hz (wie Tasmota). Strom wird nur angezeigt, solange Leistung fließt.

### Shelly Plug (16 A)

HLW8012, nur Wirkleistung (CF) – keine Spannung, kein Strom, keine Temperatur. Standardfaktor wie Tasmota
für HLW8012: **12,53 W/Hz** (10000 × 12530 / 10 / Pulsdauer in µs). Der Wert ist nicht am Gerät
nachgemessen – einmal mit Referenzlast kalibrieren. Ein `PowerCal` aus Tasmota wird mit der
HLW8012-Konstante umgerechnet. Die LED-Belegung (rot/blau/grün) stammt aus Tasmota/ESPHome; falls die
Farben vertauscht sind, mit `Pagurus.Gpio` prüfen.

### Kalibrieren

Weboberfläche → System → Leistung kalibrieren, am besten mit einer **ohmschen Last** (Heizlüfter, Wasserkocher)
und einem Messgerät. Je größer die Last, desto genauer.

| Weg | RPC |
|---|---|
| Referenzleistung | `/rpc/Switch.Calibrate?id=0&apower=1985.4` |
| Spannung / Strom (Plug S) | `/rpc/Switch.Calibrate?id=0&voltage=231.5&current=8.62` |
| Wert aus Tasmota (`PowerCal`, vor dem Flashen auslesen) | `/rpc/Switch.Calibrate?id=0&tasmota_powercal=12530` |
| Faktor direkt | `/rpc/Switch.Calibrate?id=0&factor=1.7066` |
| Zurück auf Standard | `/rpc/Switch.Calibrate?id=0&reset=true` |

Die Faktoren liegen in einer eigenen Datei und bleiben bei Updates **und** Werkseinstellungen erhalten.
`Switch.GetConfig` zeigt sie unter `pm_calibration`.

### Schutzfunktionen

- **Überlast:** über der Abschaltleistung schaltet das Relais ab (`errors: ["overpower"]`, Ereignis
  `switch.overpower`). Erneutes Einschalten setzt den Fehler zurück.
- **Übertemperatur:** über der Abschalttemperatur (Standard 95 °C) aus und gesperrt, bis das Gerät 10 K
  abgekühlt ist (`overtemp`, `switch.overtemperature`).
- **Energiezähler** werden alle 15 min und vor jedem Neustart gespeichert.

---

## Messfirmware (Shelly 1PM / Plug S / Plug)

`pagurus-1pm-meter`, `pagurus-plugs-meter` und `pagurus-plug-meter` sind reine Messgeräte mit Schutzabschaltung:

- Das Relais ist nach dem Einschalten **an** und lässt sich **nicht fernschalten**:
  `Switch.Set`/`Switch.Toggle` antworten mit Fehler −114, `/relay/0?turn=…` wird ignoriert.
- Messwerte, Energie und Ereignisse gehen wie gewohnt an Gen2+-Geräte (Status, Webhooks,
  `switch.power_above`/`power_below`, `switch.overpower`, `switch.overtemperature`).
- Bei Überschreiten der **Abschaltleistung** bzw. **Abschalttemperatur** fällt das Relais ab.
  Die Abschaltung ist gespeichert und bleibt auch nach einem Stromausfall bestehen.
- **Zurücksetzen nur von Hand:** beim Plug S und Plug mit dem Gerätetaster, beim 1PM über den SW-Eingang
  (Schalter: jede Flanke, Taster: Druck). Bei Übertemperatur erst nach Abkühlen um 10 °C.
  Danach kommt das Ereignis `switch.reset` und `switch.on` mit `source: reset`.
- `Switch.GetStatus` meldet zusätzlich `meter_only: true` und `tripped: true|false`.
- Die Eingangsereignisse (`input.*`) werden weiter gemeldet.
- **Update:** trotz angezogenem Relais; das Relais bleibt beim Neustart angezogen.

Installieren: Flasher → Haken „Messfirmware“ oder Variante wählen, CLI `--meter`. Zurück zur normalen
Firmware jederzeit über System → Firmware-Datei (`pagurus-1pm.bin`, `pagurus-plugs.bin` bzw. `pagurus-plug.bin`).

## Add-on-Variante (Shelly 1 / 1PM)

Mit dem **Shelly-Temperatur-Add-on (Gen1)** als **zusätzlichem, potenzialfreiem Taster**:

- Anschluss: Taster zwischen **DATA** und **GND** des Add-ons
- Erscheint wie beim Plus-Add-on als `input:100` (`Input.GetStatus?id=100`, `SensorAddon.GetPeripherals`)
- Ereignisse mit `cid: 100`; Wirkung aufs Relais wählbar (keine, umschalten bei Druck, bei jeder Flanke, folgen)
- Pins: GPIO0 = Add-on-Ausgang (Leitung freigeben), GPIO3 = Eingang. Beim 1PM entfällt dadurch die LED,
  die serielle Ausgabe läuft nur noch auf TX.
- Zeigt der Eingang dauerhaft „gedrückt“: **Add-on-Ausgang invertieren**. Ist der Zustand vertauscht:
  **Eingang invertieren**.

Sensoren (DS18B20, DHT22) werden nicht unterstützt.

---

## Shelly Duo

Weiße Duo (E27 und GU10, `SHBDUO-1`) mit **zwei Weißkanälen**: Kaltweiß an GPIO5, Warmweiß an GPIO4
(PWM 1 kHz). Pagurus OS verteilt Helligkeit und Farbtemperatur so auf beide Kanäle, dass die Gesamthelligkeit
gleich bleibt – 2700 K nur warm, 6500 K nur kalt, dazwischen gemischt. Gamma 2,2, weiches Überblenden
(Standard 0,5 s).

- **Bedienung** wie die Shelly Duo Bulb Gen3 über `CCT.Set` (siehe [API.md](API.md#cct-duo))
- **Regler und Farbknöpfe** ändern bei ausgeschalteter Lampe nur die gespeicherten Werte
- **Nach Einschalten am Wandschalter:** an (Standard), aus oder letzter Zustand
- Helligkeit und Farbtemperatur werden gespeichert (verzögert, um den Flash zu schonen)
- **Warm-/Kaltkanal tauschen**, falls die Farben vertauscht sind
- **Nachtmodus** wie beim Dimmer 2 (ab 1.25.0)
- Die Duo RGBW (`SHCB-1`) ist eine andere Hardware und wird nicht unterstützt

---

## Shelly RGBW2

LED-Controller `SHRGBW2` (12/24 V) im **Farbmodus**: ein Licht mit RGB + Weiß, Komponente `rgbw:0` wie die
Shelly Plus RGBW PM (siehe [API.md](API.md#rgbw-shelly-rgbw2-farbmodus)). Firmware `pagurus-rgbw2`.

| | |
|---|---|
| PWM (1 kHz, Gamma 2,2) | Rot GPIO12, Grün GPIO15, Blau GPIO14, Weiß GPIO4 |
| Eingang SW | GPIO5 (`input:0`), Modus wie Schalter: folgen, umschalten, Taster, getrennt |
| Taster auf der Platine | GPIO13, 10 s halten = WLAN zurücksetzen |

- Weboberfläche: Helligkeit, Farbwähler, Weiß-Regler, Nachtmodus, Überblendzeit
- Die Strommessung der RGBW2 (Shunt am ADC) ist sehr ungenau und wird nicht ausgewertet
- Der Weißmodus (4 getrennte Kanäle) ist noch nicht umgesetzt
- Umstieg von der Original-Firmware mit dem Flasher (mg2tasmota-Paket `ShellyRGBW2`)

---

## Shelly Dimmer 2

Der Dimmer 2 (`SHDM-2`) hat neben dem ESP8266 einen **STM32**, der den Phasenan- bzw. -abschnitt und die
Leistungsmessung macht. Pagurus OS spricht mit ihm über UART (GPIO1/3, 115200 Baud) und spielt **keine**
STM32-Firmware auf – die Original-STM32-Firmware bleibt, der Weg zurück zur Shelly-Firmware bleibt offen.
War vorher Tasmota oder ESPHome drauf (quelloffene STM32-Firmware v51.x), wird das erkannt und ebenfalls bedient.

- **Bedienung** wie Shelly Dimmer Gen3 über `Light.Set` (siehe [API.md](API.md#light-dimmer-2))
- **Nachtmodus:** im Zeitfenster geht das Licht beim Einschalten mit fester Helligkeit an (`night_mode`, wie Shelly)
- **Einmessen** (ab 1.27.0, nur mit Original-STM32-Firmware): misst die Lampe wie beim Original-Shelly aus, damit
  sich die Helligkeit gleichmäßig verteilt. Weboberfläche → Licht → Einmessen, oder `Light.CalibrateDimming`.
  Dauert 1–2 Minuten, braucht mind. 1 W Last; die Tabelle wird gespeichert und bei jedem Start an den STM32 geschickt
- **Taster** (Standard „Ein Taster“): kurz = an/aus, halten = dimmen, die Richtung wechselt bei jedem Halten;
  aus und gehalten = ab Minimum heller. „Zwei Taster“: SW1 kurz an / halten heller, SW2 kurz aus / halten dunkler.
  Für Schalter: „Licht folgt SW1“ oder „jede Flanke schaltet um“
- **Minimale Helligkeit** gegen Flackern bei LED-Lampen, **maximale Helligkeit** zum Begrenzen
- **Dimmart:** Phasenabschnitt (Standard, für LED und elektronische Trafos), Phasenanschnitt (Halogen, Wickeltrafo)
- **Überblendzeit** (Standard 1 s) und **Dimmgeschwindigkeit** der Taster einstellbar
- **Update und Neustart:** Der STM32 läuft weiter, das Licht bleibt in Helligkeit und Zustand
- **Schutz:** Abschaltung über 250 W bzw. 85 °C (einstellbar)
- **Leistung:** kommt vom STM32. Ab STM32-Firmware 2.63 (auch 3.x) meldet er Watt, ältere Stände eine Periodendauer –
  beides wird ausgewertet. Mit `Light.Calibrate` (Referenzlast) lässt sich der Wert korrigieren.
  Ohne Neutralleiter misst der Dimmer ungenau.
- **Diagnose:** `Pagurus.Stm` zeigt Protokoll, STM32-Version, Rohwerte, Rahmenzähler und die letzten Rahmen (`log`); `Pagurus.StmSend` `{cmd, data:"hex"}` sendet Rohbefehle, `{log_polls:true}` protokolliert auch die Abfragen

---

## Shelly 2.5

| | Schalter (`pagurus-25`) | Rollladen (`pagurus-25-cover`) |
|---|---|---|
| Gen1-Typ / Modell | `SHSW-25` / `PAGURUS-25` | `SHSW-25` / `PAGURUS-25-COVER` |
| Gen2-Komponenten | `switch:0`, `switch:1`, `input:0`, `input:1` | `cover:0`, `input:0`, `input:1` |
| Relais | GPIO4 (Kanal 1), GPIO15 (Kanal 2) | GPIO4 auf, GPIO15 zu (tauschbar) |
| Eingänge | SW1 GPIO13 → Kanal 1, SW2 GPIO5 → Kanal 2 | SW1 auf, SW2 zu |
| Messung | ADE7953 an I2C (SDA GPIO12, SCL GPIO14), je Kanal Leistung, Spannung, Strom, cos φ, Frequenz | Summe beider Kanäle |
| Sonstiges | LED GPIO0 (invertiert), Taster GPIO2, NTC am ADC | wie links |

Die Messwerte rechnet Pagurus OS wie Tasmota um; mit „Leistung kalibrieren“ (je Kanal, Referenzlast,
Spannung oder Strom) lassen sie sich korrigieren. Abschaltung über 2300 W je Kanal bzw. 95 °C.

Die Original-Firmware im Rollladenbetrieb erkennt der Flasher und spielt dann `pagurus-25-cover` auf,
sonst `pagurus-25` (umstellbar mit `--cover` bzw. `--switch` oder in der Auswahl der Oberfläche).

### Rollladen

- **Bedienung** wie Shelly Plus 2PM: `Cover.Open`, `Cover.Close`, `Cover.Stop`, `Cover.GoToPosition`, `Cover.Calibrate`
- **Nie beide Relais zugleich**; beim Richtungswechsel hält der Motor 0,5 s an
- **Endlagen** erkennt Pagurus OS am Abschalten des Motors: Die Leistung fällt unter 5 W (einstellbar) für 0,5 s.
  Ohne messbaren Motorstrom gilt die Höchstfahrzeit (Standard 60 s) als Endlage
- **Kalibrierung:** fährt ganz zu, ganz auf, wieder zu und misst die Fahrzeiten. Danach Positionen 0–100 %
  (0 = zu). Die Fahrzeiten lassen sich auch von Hand eintragen
- **Eingänge:** zwei (SW1 auf, SW2 zu) oder einer (auf → stopp → zu → stopp), jeweils als Schalter
  (an = fahren, aus = stopp) oder Taster (drücken = fahren bzw. stoppen); tauschbar
- **Hinderniserkennung** (aus ab Werk): Leistung über Schwelle nach der Anlaufzeit → anhalten oder kurz zurückfahren
- **Nach Stromausfall:** stehen bleiben (Standard), öffnen oder schließen. Nach einem Neustart des ESP (z. B. Update)
  steht der Motor; die Position bleibt gespeichert
- Gen1: `/roller/0?go=open|close|stop|to_pos&roller_pos=50`

---

## Sonoff RF Bridge 433

| | |
|---|---|
| Firmware / Modell | `pagurus-rfbridge` / `PAGURUS-RFBRIDGE` (Gen1-Typ `RFBRIDGE`) |
| Chip | ESP8285, **1 MB Flash** |
| Funkchip | EFM8BB1 an UART0 (GPIO1/3, 19200 Baud) – Original-Firmware oder [Portisch](https://github.com/Portisch/RF-Bridge-EFM8BB1) |
| LED | GPIO13 (invertiert, blinkt im Zugangspunkt-Modus) |
| Taster | GPIO0 (10 s halten = WLAN zurücksetzen) |
| Gen2-Komponenten | `rf` (Empfang, gespeicherte Codes), `switch:<n>` je gespeicherter Funksteckdose |

Nur die Hardware mit EFM8BB1 (R2 bis v1.0). Die R2 **v2.2** hat keinen EFM8 mehr – dafür ist Pagurus OS nicht gedacht.
Am Funkchip wird nichts geflasht; Pagurus OS spricht beide Firmwares.

**Empfangsmodus** (Reiter „Funk“):

| Modus | Firmware im EFM8 | Erkennt |
|---|---|---|
| Standard | Original und Portisch | 24-Bit-Codes (EV1527, PT2262 …): die meisten Fernbedienungen, Tür-/Fensterkontakte, Bewegungsmelder, Klingeltaster |
| Alle Protokolle | nur Portisch | alle Protokolle der Portisch-Liste, längere Codes |
| Rohdaten | nur Portisch | Zeitstufen + Daten (B1) – für Geräte, die keins der Protokolle sprechen |

**Codes:** Unter Status erscheinen die zuletzt empfangenen Codes (`S:` Standard, `P:` Protokoll, `R:` Rohdaten).
„Übernehmen“ setzt einen Code in das Formular unter „Funk“; gespeichert wird er als

- **Taste** – ein Code; Ereignis `rf.button` (Klingel, Fernbedienungstaste, Bewegungsmelder)
- **Kontakt** – Code „offen“ und optional „geschlossen“; Ereignisse `rf.open` / `rf.closed`, Zustand wird gehalten
- **Schalter** – Code „an“ und „aus“ (Funksteckdose); erscheint als `switch:<n>` wie bei einem Shelly und lässt sich
  per `Switch.Set`, Zeitplan, Regel und Pagurus Cloud schalten. Drückt jemand die Original-Fernbedienung, zieht der
  Zustand mit

Bis zu 40 Einträge, Nummer `id` 0–63. Wiederholungen derselben Taste innerhalb von 0,7 s zählen einmal.
Unbekannte Codes lösen `rf.unknown` aus. Gesendet wird mit 8 Wiederholungen (einstellbar 1–40).

**Direktempfang für Wetterstationen** (ab 1.37.0): Funkthermometer und Wetterstationen senden lange Telegramme
(Manchester, PWM mit 40–200 Bit), die der EFM8 auch mit Portisch nur in Bruchstücken liefert. Mit einem Draht vom
Ausgang des Empfängers (Datenpin, Pin 10 des Empfänger-ICs bzw. der Leitung zum EFM8) über 330 Ω an **GPIO4** misst
Pagurus OS die Pulse selbst und schickt erkannte Telegramme an die Cloud, die sie mit rtl_433 dekodiert
(Cloud → Einstellungen → Funk). Einschalten unter „Funk“ → „Direktempfang an GPIO4“ oder per
`RF.SetConfig {"config":{"direct":{"enable":true}}}`. Auf der R2 v1.0 sind die Beschriftungen IO4 und IO5 vertauscht;
GPIO4/5 liegen außerdem an den USB-Datenleitungen – Bridge dann nur mit reinem Ladekabel bzw. Netzteil versorgen.
Anleitung: „RF Bridge Direktempfang – Umbau.pdf“.

**Flash:** In 1 MB passt Pagurus OS nicht zweimal. Updates laufen deshalb in zwei Schritten über den
**Pagurus Loader 1 MB** (`pagurus-loader-1m.bin.gz`): Pagurus OS installiert den Loader, startet neu, der Loader lädt
die neue Firmware (SHA-256-geprüft) und startet sie. Einstellungen und gespeicherte Codes bleiben erhalten.
Schlägt es fehl, bleibt der Loader mit seiner Seite zum Hochladen (`pagurus-rfbridge.bin.gz`) erreichbar.

---

## Shelly i3

Drei Eingänge für Wandtaster oder -schalter (`SHIX3-1`), **kein Relais**. Pagurus macht daraus ein Gerät wie den
Shelly Plus i4: nur die Komponenten `input:0`, `input:1`, `input:2`, keine `switch`-Komponente. Firmware `pagurus-i3`
(ab 1.33.0).

| | |
|---|---|
| Eingänge | SW1 GPIO14 (`input:0`), SW2 GPIO12 (`input:1`), SW3 GPIO13 (`input:2`), ohne Pull-up, Filter wie Shelly 1 (Wechselspannung) |
| LED | GPIO5 (invertiert), blinkt nur im Access-Point-Modus |
| Ab Werk | alle drei Eingänge Typ **Taster** |

- Jeder Eingang einzeln als **Taster** (`button_push`/`doublepush`/`longpush`/`down`/`up`) oder **Schalter**
  (`toggle_on`/`toggle_off`), mit Name und Invertierung (`Input.SetConfig` mit `id` 0–2). Der Eingangsfilter gilt für alle.
- **Aktionen (Webhooks)** je Eingang (`cid` 0–2), **MQTT** mit `status/input:0…2`. Tasterereignisse gehen als
  `NotifyEvent` mit den Gen2-Namen (`single_push`, `double_push`, `long_push`) raus – die Pagurus Cloud zeigt das Gerät
  deshalb wie einen Plus i4 mit „Taster …“ (drei Tasten).
- Weboberfläche: Reiter **Eingänge** statt Schalter, Status zeigt alle drei Eingänge.
- WLAN zurücksetzen: innerhalb der ersten 60 s nach dem Einschalten SW1 5× drücken bzw. ein- und ausschalten (10 Flanken).
- Kein Alexa (nichts zu schalten), kein Gen1-`/relay`.
- Umstieg von der Original-Firmware mit dem Flasher/Werkzeug (mg2tasmota-Paket `ShellyI3`, Manifest `ix3`).

---

## Shelly 3EM

Drei-Phasen-Energiezähler (`SHEM-3`) mit ADE7880 und einem Schützrelais. Pagurus macht daraus ein Gerät wie den
Shelly Pro 3EM (`em:0`, `emdata:0`) mit zusätzlichem `switch:0` für das Relais. Firmware `pagurus-3em` (ab 1.34.0).

| | |
|---|---|
| Relais | GPIO15 (Schützausgang, nach Stromausfall standardmäßig aus) |
| LED | GPIO2 |
| Taster | GPIO4 (Reset-Taste) |
| ADE7880 | I2C SDA GPIO12, SCL GPIO14 (Adresse 0x38), IRQ0 GPIO13, IRQ1 GPIO5, Reset GPIO16 |

- Messwerte je Phase L1–L3: Wirkleistung, Scheinleistung, Spannung, Strom, cos φ, Frequenz und Summen; Neutralleiterstrom
  wird nicht gemessen (`n_current` = null). Energie aus den Zählerregistern des ADE7880 (Bezug und Einspeisung
  getrennt), gespeichert alle 5 min und beim Update.
- **Kalibrierung:** Die Werte stehen beim Original in `calib.dat`. Beim ersten Start sucht Pagurus die Datei im alten
  Dateisystem und übernimmt sie (`source: stock-fs`); der Flasher spielt sie zusätzlich aus seiner Sicherung ein
  (`source: import`). Ohne beides laufen Startwerte (`default`, in der Weboberfläche rot) – Werte können dann um
  einige Prozent abweichen. Lesen/setzen mit `Pagurus.EmCalib`.
- **Zählerstände** der Original-Firmware übernimmt der Flasher per `Pagurus.EmTotals` (Wh je Phase).
- Weboberfläche: Karte **Energiezähler** mit Tabelle je Phase, Summen und Kalibrierquelle; Feld zum Einfügen von `calib.dat`.
- Gen1: `/status` mit `emeters[]` und `total_power`, `/emeter/0…2`.
- Kein Add-on, kein Alexa-Dimmer; das Relais lässt sich normal schalten (`Switch.Set`, `/relay/0`).

---

## Shelly H&T

Batterie-Fühler (`SHHT-1`) mit STM32-Koprozessor, Firmware `pagurus-ht` (ab 1.35.0): Komponenten wie der Shelly Plus H&T
(`temperature:0`, `humidity:0`, `devicepower:0`) plus `ht`. Meldet stündlich und bei Änderung (1 °C / 5 %), schläft
dazwischen, ist nach Tastendruck gut 8 Minuten erreichbar. GPIO4/GPIO5 (BOOT0/NRST des STM32) sind gesperrt.
Flashen nur per USB-Seriell. Alles Weitere: **[SHELLY-HT.md](SHELLY-HT.md)**.

---

## Weboberfläche

| Reiter | Inhalt |
|---|---|
| Status | Schalten, Messwerte, WLAN, Laufzeit, Flash; bei Duo und Dimmer Helligkeitsregler (Duo auch Farbtemperatur) |
| Schalter / Licht | Name, Eingangsmodus, Verhalten nach Stromausfall, Auto-An/Aus, Abschaltgrenzen, Eingang, Add-on, bei Duo und Dimmer Überblendzeit, beim Dimmer Bereich, Dimmart, SW2, Nachtmodus |
| Aktionen | Webhooks anlegen, aktivieren, löschen |
| WLAN | Netzsuche, DHCP/statisch, Passwort des Zugangspunkts |
| System | Name, Zeitzone, NTP, LED, Passwort, Kalibrierung, Auto-Update, Firmware, Neustart, Werkseinstellungen |
| RPC | Konsole für alle Methoden |

## Gosund SP112 (v3.4, EU)

Steckdose mit Leistungsmessung und zwei USB-Anschlüssen. Neuere SP112 kommen mit einem Tuya-Modul ohne ESP –
nur die Ausführung mit ESP8266/ESP8285 (1 MB) passt.

| | |
|---|---|
| Firmware | `pagurus-sp112` (1 MB, Update über `pagurus-loader-1m-sp112`, siehe RF Bridge) |
| Pagurus-Modell | `PAGURUS-SP112` |
| Gen2-Komponenten | `switch:0` = Steckdose, `switch:1` = USB-Anschlüsse, `input:0` = Taste |
| Relais | Steckdose GPIO14, USB GPIO13 (invertiert) |
| Taste | am ADC (A0) – gedrückt = deutliche Abweichung vom Ruhewert |
| LED | GPIO0 rot = Relais, GPIO2 blau = WLAN (beide invertiert) |
| Messchip | BL0937: CF GPIO5, CF1 GPIO4, SEL GPIO12 (HIGH = Spannung) – Leistung kalibrieren |
| Leistung | ein Messchip für beide Kanäle: nur USB an → `switch:1`, Steckdose an → Summe bei `switch:0` |
| Updates | über den HTTP-Spiegel der Cloud (`http://<cloud>/fw/update.json`), für HTTPS reicht der RAM nicht |
| Abschaltleistung ab Werk | 2500 W (10 A) |

**Aufspielen:** Mit Tasmota: Flasher erkennt das Gerät am Vorlagennamen („Gosund 112v3.4“ / „SP112new“),
sonst `--variant pagurus-sp112`. Mit Tuya-Original-Firmware nur per Kabel (RX/TX/GND/3,3 V, GPIO0 beim Start an GND).

## Gosund SP1 (v2.3/v2.4, EU)

Steckdose 16 A mit Leistungsmessung. Neuere SP1 kommen mit einem Tuya-Modul ohne ESP – nur die Ausführung mit
ESP8285 (1 MB) passt.

| | |
|---|---|
| Firmware | `pagurus-sp1` (1 MB, Update über `pagurus-loader-1m-sp1`, siehe RF Bridge) |
| Pagurus-Modell | `PAGURUS-SP1` |
| Gen2-Komponenten | `switch:0` = Steckdose, `input:0` = Taste |
| Relais | GPIO14 |
| Taste | GPIO3 (gedrückt = LOW) |
| LED | GPIO1 = Relais, GPIO13 = WLAN (beide invertiert) |
| Messchip | BL0937: CF GPIO4, CF1 GPIO5, SEL GPIO12 (HIGH = Spannung) – Leistung kalibrieren |
| Abschaltleistung ab Werk | 3500 W (16 A) |

GPIO1/GPIO3 sind zugleich die serielle Schnittstelle: Die Firmware gibt dort nichts aus, die Taste beim Einschalten nicht drücken.
Abgespeckt wie die SP112 (keine Aktionen im Gerät, kein Alexa).

**Aufspielen:** Mit Tasmota erkennt der Flasher das Gerät am Vorlagennamen („Gosund SP1 v23“), sonst `--variant pagurus-sp1`.

## Gosund SP112, ältere Ausführung (wie BlitzWolf SHP5)

Außen gleich wie die v3.4, innen anders belegt und mit CSE7766 als Messchip. Unterscheiden: Die Tasmota-Vorlage heißt meist
„SHP5“ und hat an GPIO1/GPIO3 „CSE7766 Tx/Rx“. Auf den Namen allein ist kein Verlass: Zeigt Tasmota mit der
Vorlage „SHP5“ bei eingeschalteter Steckdose 0 V, ist es wahrscheinlich eine v3.4 mit falscher Vorlage. Die Firmware der v3.4 (`pagurus-sp112`) passt hier nicht.

| | |
|---|---|
| Firmware | `pagurus-sp112-cse` (1 MB, Update über `pagurus-loader-1m-sp112-cse`) |
| Pagurus-Modell | `PAGURUS-SP112-CSE` |
| Gen2-Komponenten | `switch:0` = Steckdose, `switch:1` = USB-Anschlüsse, `input:0` = Taste |
| Relais | Steckdose GPIO14, USB GPIO5 |
| Taste | GPIO16 (gedrückt = LOW) |
| LED | GPIO0 = Relais, GPIO2 = WLAN (beide invertiert) |
| Messchip | CSE7766 seriell an GPIO3 (4800 Baud, 8E1), Leistung unter 5 W wird als 0 angezeigt |
| Abschaltleistung ab Werk | 2500 W (10 A) |

Meldet der Messchip nichts, steht `pm_no_response` unter `errors`.
