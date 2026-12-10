# Shelly H&T (Gen1) mit Pagurus OS

Batterie-Fühler für Temperatur und Feuchte (`SHHT-1`). Firmware **`pagurus-ht`** (ab Pagurus OS 1.35.0).
Das Gerät meldet sich wie ein **Shelly Plus H&T**: `temperature:0`, `humidity:0`, `devicepower:0`, dazu die
Komponente `ht` (Weckgrund, Wachphase, STM-Verbindung).

> **Stand:** Die Firmware ist gebaut, aber noch auf keinem H&T gelaufen. Das STM32-Protokoll stammt aus
> [oxynatOr/esphome-shelly_ht_gen1](https://github.com/oxynatOr/esphome-shelly_ht_gen1) (MIT, dort an einem Gerät
> eine Woche im Batteriebetrieb getestet). **Vor dem Flashen den ganzen Flash sichern** (Schritt 3), dann gibt es
> jederzeit den Weg zurück.

## Aufbau

| | |
|---|---|
| WLAN-Chip | ESP8266EX, 2 MB Flash |
| Koprozessor | STM32L031: liest den Fühler (SHT30-Typ), misst die Batterie, hat die Taste, den Weck-Timer und **schaltet den Strom des ESP** |
| ESP ↔ STM | Bit-Bang-SPI Mode 3, CS je Byte: MISO GPIO12, MOSI GPIO13, SCLK GPIO14, CS GPIO15 |
| Nicht anfassen | **GPIO4 = BOOT0, GPIO5 = NRST des STM32.** Pagurus schaltet diese Pins nie, `Pagurus.Gpio` sperrt sie |
| Batterie | CR123A (3 V). Prozent wie die Original-Firmware: 2,65 V = 0 %, 2,95 V = 100 % |

Der ESP sieht den Fühler nicht selbst. Er fragt beim Start den STM32 (Version, Parameter, Status) und sagt ihm
zum Schluss, wann er wieder wecken soll. Danach schaltet der STM32 den ESP ab.

## Ablauf

**Meldung** (Weck-Timer oder Schwelle überschritten): Werte vom STM32 lesen, WLAN verbinden (letzter Access Point
und Kanal sind gemerkt, kein Suchlauf), MQTT verbinden, `status/…` (retained) senden, abschalten. Ohne Erfolg schaltet
er nach `max_run` Sekunden (Standard 25 s) trotzdem ab, damit die Batterie nicht leerläuft.

**Wachphase** – nach Tastendruck, Batterie einlegen, erstem Start, ohne eingerichtetes WLAN und nach Neustart:
Der ESP bittet den STM32, ihn `awake` Sekunden (Standard 600) wach zu halten; der STM32 hält davon etwa 88 %,
Pagurus beendet die Phase selbst bei 80 % (also gut 8 Minuten). In der Zeit gehen Weboberfläche, RPC, MQTT-Befehle
und Firmware-Updates. Jede Bedienung verlängert die Phase (höchstens 30 Minuten am Stück); ein laufendes Update wird
abgewartet. Vorzeitig schlafen: Knopf **Jetzt schlafen** bzw. `HT.Sleep`.

**Taste:** kurz drücken = Wachphase. Meldet der STM32 nach langem Drücken „WLAN zurücksetzen“, öffnet Pagurus den
Zugangspunkt; meldet er „Werksreset“, werden die Einstellungen gelöscht. Die Haltezeiten bestimmt der STM32
(Original: etwa 10 s für Werksreset) – noch nicht am Gerät ausprobiert.

## Einstellungen

Weboberfläche, Reiter **Fühler** (nur in der Wachphase erreichbar), oder per RPC:

| Feld (`HT.SetConfig`) | Standard | Bereich | Bedeutung |
|---|---|---|---|
| `period` | 3600 | 0 oder 300 … 86400 s | Weckabstand: spätestens so oft melden. 0 = nur bei Schwelle oder Taste |
| `temp_thr` | 1,0 | 0 … 20 °C | sofort melden, wenn sich die Temperatur so weit ändert (0 = aus) |
| `hum_thr` | 5 | 0 … 50 % | ebenso für die Feuchte |
| `awake` | 600 | 60 … 1800 s | Länge der Wachphase (der STM hält ~88 %, Pagurus endet bei 80 %) |
| `max_run` | 25 | 10 … 60 s | längste Zeit für eine Meldung |
| `stm_unit` | 52,5 | 20 … 120 s | Länge einer Timer-Einheit des STM32 (siehe unten) |

Namen und Korrekturwerte wie beim Plus H&T: `Temperature.SetConfig` (`name`, `report_thr_C`, `offset_C`) und
`Humidity.SetConfig` (`name`, `report_thr`, `offset`). Der Korrekturwert gilt nur für die Anzeige; die Schwellen
vergleicht der STM32 mit den Rohwerten.

**Weckabstand stimmt nicht?** Der STM32 zählt in eigenen Einheiten von etwa 52,5 s (gemessen an einem Gerät). Kommt
die Meldung bei `period` 3600 z. B. alle 62 statt 60 Minuten, `stm_unit` auf 52,5 × 60 / 62 ≈ 50,8 stellen. Den
Rohwert zeigt `HT.GetStatus` als `wake_value`.

**Batterie:** Die Original-Firmware schläft 12 h und meldet bei 1 °C / 1 % Änderung. Pagurus meldet standardmäßig
stündlich, weil die Beschattung Fühlerwerte nur bis 6 h Alter nimmt. Jede Meldung kostet einige Sekunden WLAN;
wer Batterie sparen will, stellt `period` höher.

## Flashen per USB-Seriell

Ein Umstieg per WLAN (mg2tasmota wie beim Shelly 1) geht beim H&T nicht: der STM32 schaltet den ESP nach wenigen
Sekunden ab, und Tasmota kennt den STM32 nicht. Der Flasher lehnt `SHHT-1` deshalb mit einem Hinweis ab.

1. **Öffnen, Batterie raus.** Batterie und Adapter nie gleichzeitig anschließen (Rückspeisung in die Lithiumzelle).
2. **Adapter anschließen:** USB-Seriell-Adapter auf **3,3 V** (nicht 5 V), mindestens 250 mA.
   3V3 → 3V3, GND → GND, TX → RX, RX → TX, GPIO0 → GND **beim Einschalten**. Die Lötpunkte sind auf der Platine
   beschriftet; die Lage ist hier nicht geprüft – vor dem Anlöten durchmessen.
3. **Ganzen Flash sichern** (2 MB, enthält Original-Firmware, Dateisystem und WLAN-Passwort – nicht weitergeben):
   ```bash
   esptool --port COM5 --baud 460800 read-flash 0x0 0x200000 shellyht-74E36E_dump.bin
   ```
   (esptool 4.x schreibt `read_flash`.) Ablage z. B. `F:\claude\shelly-backups\192.168.3.109_ht_2026-12-10\`.
4. **Pagurus schreiben** – Pagurus Werkzeug, Reiter **USB flashen** → *Verbinden & Chip erkennen* → **Shelly H&T Gen1
   (Batterie)** → *Flashen*. Der Haken **„Flash vorher komplett löschen“ bleibt aus** (das Werkzeug nimmt ihn bei
   dieser Variante selbst heraus): So bleibt das Dateisystem der Original-Firmware stehen, und Pagurus übernimmt
   beim ersten Start das WLAN daraus. Von Hand:
   ```bash
   esptool --port COM5 --baud 460800 write-flash 0x0 pagurus-ht.bin
   ```
   Nichts ab `0x1FB000` beschreiben (Funk-Kalibrierung und SDK-Daten).
5. **Erster Start am Adapter:** GPIO0 lösen, Adapter kurz trennen und wieder anstecken. Das Log (115200 Baud) zeigt
   `H&T: STM ok (0x3A) …` mit Temperatur und Batterie oder `STM32 antwortet nicht` – das ist am Adapter möglich, wenn
   der STM32 so keinen Strom bekommt; der ESP bleibt dann einfach wach. Das WLAN wird übernommen, das Gerät bekommt
   per DHCP normalerweise die alte IP (gleiche MAC).
6. **Batterie einlegen** (Adapter ab): Der STM32 startet den ESP („Batterie eingelegt“) → gut 8 Minuten wach.
   In der Zeit in der **Pagurus Cloud**: *Einstellungen → Geräte → Suchen* → `pagurus-ht-8caab574e36e` →
   **Einbinden** (MQTT mit dem Zugang der Cloud). Alternativ in der Weboberfläche des Geräts, Reiter **System** → **Cloud / MQTT**:
   Server `192.168.4.102:1883`, Benutzer `hermit`, Passwort, Präfix = Geräte-ID.
7. Fertig. Läuft die Wachphase ab, schläft der H&T und meldet sich ab dann stündlich und bei Änderungen.

**Zurück zur Original-Firmware:** den Dump komplett zurückschreiben: `esptool … write-flash 0x0 shellyht-74E36E_dump.bin`.

## Pagurus Cloud (ab 1.67.0)

- Der H&T erscheint als **Batteriefühler** (Temperatur, Feuchte, Batterie % und Volt, „zuletzt vor …“,
  „meldet spätestens alle 60 min“, in der Wachphase „wach (Taste gedrückt)“).
- War das Gerät vorher mit Original-Firmware per MQTT eingebunden (`shellyht-74E36E`), übernimmt die Cloud beim ersten
  Melden von `pagurus-ht-8caab574e36e` **Name, Raum, Verlauf und Regeln**.
- Schlafen ist kein Ausfall. **Offline** wird der H&T erst, wenn er dreimal seinen Weckabstand (mindestens 3 h,
  bei `period` 0 drei Tage) plus 10 Minuten nichts gemeldet hat – Batterie leer oder WLAN weg.
- Befehle (Einstellungen ändern, Update) gehen nur in der Wachphase; sonst meldet die Cloud
  „schläft – Taste am Gerät kurz drücken …“.

## Diagnose

| Methode | Zweck |
|---|---|
| `HT.GetStatus` | `link`, `stm_ver`, `wake` (`button`, `sensor`, `periodic`, `powerup`), `flags`, `session`, `awake_left`, `period`, `wake_value`, `errors`, `last_error`, `reason` |
| `HT.GetConfig` / `HT.SetConfig` | siehe Einstellungen |
| `HT.Stay` | Wachphase verlängern, `{"s":600}` (30 … 1800 s) |
| `HT.Sleep` | sofort schlafen (nach der Antwort) |
| `HT.Stm` | Rohbefehl an den STM32, nur Lesen/Parameter: `{"cmd":5}` Version, `{"cmd":1}` Status (übernimmt die Werte) |
| `DevicePower.GetStatus` | `battery.V`, `battery.percent`, `external.present` = false |

Gen1-`/status` liefert zusätzlich `tmp`, `hum`, `bat` und `act_reasons` wie die Original-Firmware.

- **„STM32 antwortet nicht“ mit Batterie:** Lötstellen/Adapter entfernen (TX/RX des Adapters können den ESP stören),
  Batterie neu einlegen. `HT.GetStatus.errors` zählt gescheiterte SPI-Rahmen.
- **„STM hat nicht abgeschaltet – bleibe wach“:** Der ESP hängt am Adapter statt am STM32-Schalter; er bleibt 2 min
  wach und versucht es dann erneut.
