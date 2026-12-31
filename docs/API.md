# API

Pagurus OS spricht die **RPC-API von Shelly Gen2/Gen3** über HTTP. Alle Methoden sind unabhängig von
Groß-/Kleinschreibung. `/rpc/Shelly.ListMethods` liefert die Liste des jeweiligen Geräts.

## Aufruf

```
GET  http://<ip>/rpc/Switch.Set?id=0&on=true&toggle_after=60
POST http://<ip>/rpc/Switch.Set              Body: {"id":0,"on":true}
POST http://<ip>/rpc                         Body: {"id":1,"src":"script","method":"Switch.Set","params":{"id":0,"on":true}}
```

- GET-Parameter werden umgewandelt: `true`/`false`/`null`, Zahlen, JSON (`{…}`, `[…]`, `"…"`), sonst Text.
- `GET`/`POST /rpc/<Methode>` liefert das Ergebnis direkt bzw. `{"code":…, "message":…}` mit HTTP 400/404/500.
- `POST /rpc` antwortet im Gen2-Rahmen `{"id":…, "src":"<geräte-id>", "dst":…, "result":…}` bzw. `"error"`.
- Mit Passwort: Benutzer `admin`, Digest oder Basic (`http://admin:<pass>@<ip>/rpc/…`).
- CORS ist offen (`Access-Control-Allow-Origin: *`).

---

## Shelly

| Methode | Parameter | Ergebnis |
|---|---|---|
| `Shelly.GetDeviceInfo` | – | `name, id, mac, model, gen:2, fw_id, ver, app, auth_en, type` |
| `Shelly.GetStatus` | – | `sys`, `wifi`, `switch:0` bzw. `cct:0`, `input:0`, Add-on: `input:100` bzw. `temperature:100…102`, `humidity:100` |
| `Shelly.GetConfig` | – | wie oben, Add-on-Variante zusätzlich `sensoraddon{mode, active}` |
| `Shelly.ListMethods` | – | `methods[]` |
| `Shelly.Reboot` | `delay_ms` | – |
| `Shelly.FactoryReset` | – | löscht Einstellungen, Aktionen, Energie; Kalibrierung bleibt |
| `Shelly.SetAuth` | `pass` (Text oder `null`) | Passwort setzen/entfernen *(Gen2: `ha1`)* |
| `Shelly.CheckForUpdate` | – | `{"stable":{"version":"x.y.z"}}` oder `{}` |
| `Shelly.Update` | `stage:"stable"` oder `url` | installiert im Hintergrund, Relais bleibt im Zustand |

## Switch (Shelly 1 / 1PM / Plug S / Plug)

| Methode | Parameter |
|---|---|
| `Switch.Set` | `id:0`, `on`, `toggle_after` (s) → `{was_on}` |
| `Switch.Toggle` | `id:0` → `{was_on}` |
| `Switch.GetStatus` | `id:0` |
| `Switch.GetConfig` / `Switch.SetConfig` | `id:0`, `config{…}` |
| `Switch.ResetCounters` | `id:0` (Energie nullen) |
| `Switch.Calibrate` | `apower` / `voltage` / `current` / `tasmota_powercal` / `factor` / `reset` |

**Status `switch:0`**

```json
{"id":0, "source":"http", "output":true, "timer_started_at":1795220000, "timer_duration":60,
 "apower":998.3, "voltage":229.8, "current":4.351, "pf":1.0,
 "aenergy":{"total":1234.567, "by_minute":[16.6,16.6,16.5], "minute_ts":1795221960},
 "temperature":{"tC":41.2, "tF":106.2}, "errors":["overpower"]}
```

`apower`/`aenergy` beim 1PM, Plug S und Plug, `voltage`/`current`/`pf` nur bei der Plug S, `temperature` beim 1PM
und Plug S. `aenergy.total` in Wh, `by_minute` in mWh der letzten drei vollen Minuten.

**Konfiguration `switch:0`**

| Feld | Werte |
|---|---|
| `name` | Text |
| `in_mode` | `follow`, `flip`, `momentary`, `detached` |
| `initial_state` | `off`, `on`, `restore_last`, `match_input` |
| `auto_on`, `auto_on_delay`, `auto_off`, `auto_off_delay` | bool, Sekunden |
| `power_limit` | W, 0 = aus (1PM, Plug S, Plug) |
| `temp_limit` | °C (1PM, Plug S) |
| `pm_calibration` | nur lesen: `factor`, `source`, `default`, bei Plug S `voltage_factor`, `current_factor` |

## CCT (Duo)

Wie die Shelly Duo Bulb Gen3.

| Methode | Parameter |
|---|---|
| `CCT.Set` | `id:0`, `on`, `brightness` (1–100), `ct` (2700–6500), `transition_duration` (s), `toggle_after` (s) |
| `CCT.Toggle` | `id:0` |
| `CCT.GetStatus` | `id:0` → `{id, source, output, brightness, ct, timer_*}` |
| `CCT.GetConfig` / `CCT.SetConfig` | `name`, `initial_state` (`off`/`on`/`restore_last`), `auto_on(_delay)`, `auto_off(_delay)`, `transition_duration`, `ct_invert`, `night_mode` ({`enable`, `brightness`, `active_between`}) |

Ohne `on` ändert `CCT.Set` nur Helligkeit/Farbtemperatur – eine ausgeschaltete Lampe bleibt aus.
`Switch.*` gibt es bei der Duo nicht.

## RGBW (Shelly RGBW2, Farbmodus)

Wie die Shelly Plus RGBW PM im RGBW-Modus.

| Methode | Parameter |
|---|---|
| `RGBW.Set` | `id:0`, `on`, `brightness` (1–100), `rgb` ([r, g, b], je 0–255), `white` (0–255), `transition_duration` (s), `toggle_after` (s) |
| `RGBW.Toggle` | `id:0` |
| `RGBW.GetStatus` | `id:0` → `{id, source, output, brightness, rgb, white, timer_*}` |
| `RGBW.GetConfig` / `RGBW.SetConfig` | `name`, `in_mode` (`follow`/`flip`/`momentary`/`detached`), `initial_state`, `auto_on(_delay)`, `auto_off(_delay)`, `transition_duration`, `night_mode` |

`brightness` regelt alle vier Kanäle gemeinsam; `rgb` und `white` sind die Anteile. Gen1-kompatibel:
`/color/0?turn=on&red=255&green=0&blue=0&white=0&gain=50`.

## Mehrere Kanäle (Shelly 2.5)

Alle `Switch.*`-Methoden nehmen `id:0` (Kanal 1) oder `id:1` (Kanal 2). `Shelly.GetStatus` liefert `switch:0` und
`switch:1` mit `apower`, `voltage`, `current`, `pf`, `freq`, `aenergy`. Ereignisse (`switch.on` …) und Aktionen
haben den Kanal als `cid`. `Switch.Calibrate` mit `id` kalibriert den jeweiligen Kanal (`apower`, `voltage`,
`current`, `factor`).

## Cover (Shelly 2.5 Rollladen)

| Methode | Parameter |
|---|---|
| `Cover.Open` / `Cover.Close` | `id:0`, `duration` (s, optional) |
| `Cover.Stop` | `id:0` |
| `Cover.GoToPosition` | `id:0`, `pos` (0–100, 0 = zu) oder `rel` (±) – nur nach Kalibrierung |
| `Cover.Calibrate` | `id:0` – Kalibrierfahrt zu/auf/zu |
| `Cover.GetStatus` | `{id, source, state, apower, voltage, current, pf, freq, aenergy, temperature, pos_control, current_pos, target_pos, move_timeout, move_started_at, last_direction, errors}`; `state`: `open`, `closed`, `opening`, `closing`, `stopped`, `calibrating` |
| `Cover.GetConfig` / `Cover.SetConfig` | `name`, `in_mode` (`dual`/`single`/`detached`), `initial_state` (`stopped`/`open`/`closed`), `power_limit`, `maxtime_open`, `maxtime_close`, `swap_inputs`, `invert_directions`, `motor{idle_power_thr, idle_confirm_period}`, `obstruction_detection{enable, action, power_thr, holdoff}`, `pos_calibration{open_time, close_time}`, `temp_limit` |
| `Cover.ResetCounters` | `id:0` |

Ereignisse: `cover.open`, `cover.closed`, `cover.opening`, `cover.closing`, `cover.stopped`, `cover.calibrating`,
`cover.calibration_failed`, `cover.obstruction`, `cover.overpower`, `cover.overtemperature`.
Leistung kalibrieren: `Switch.Calibrate` mit `id:0`/`1` (Relais auf/zu).

## Light (Dimmer 2)

| Methode | Parameter |
|---|---|
| `Light.Set` | `id:0`, `on`, `brightness` (1–100, 0 = aus), `transition_duration` (s), `toggle_after` (s) |
| `Light.Toggle` | `id:0` |
| `Light.DimUp` / `Light.DimDown` | `id:0`, `fade_rate` (1–5) – dimmt, bis `Light.DimStop` kommt oder 1 % bzw. 100 % erreicht sind |
| `Light.DimStop` | `id:0` |
| `Light.GetStatus` | `{id, source, output, brightness, apower, aenergy, temperature, errors, timer_*}`; `voltage`/`current` nur mit quelloffener STM32-Firmware |
| `Light.GetConfig` / `Light.SetConfig` | `name`, `in_mode` (`dim`, `dual_dim`, `follow`, `flip`, `detached`), `initial_state`, `auto_on(_delay)`, `auto_off(_delay)`, `transition_duration`, `range_map` ([min, max] in %), `leading_edge`, `fade_rate`, `button_fade_rate`, `night_mode` ({`enable`, `brightness`, `active_between`: ["22:00","06:00"]}), `power_limit`, `temp_limit` |
| `Light.CalibrateDimming` | `{}` Einmessen starten, `{stop:true}` abbrechen, `{reset:true}` Einmessung löschen; Stand in `Light.GetStatus`: `calibrated`, `calibration` ({`running`, `progress`, `error`}) |
| `Light.ResetCounters` / `Light.Calibrate` | wie bei `Switch` (`apower` als Referenz oder `factor`) |

Ohne `on` ändert `Light.Set` nur die Helligkeit – ausgeschaltet bleibt aus. Ereignisse: `light.on`, `light.off`,
`light.overpower`, `light.overtemperature`, `light.power_above`/`_below`; Eingänge `input:0` (SW1) und `input:1` (SW2).
Fehler `stm_no_response`: Der STM32 antwortet nicht.

## EM / EMData (Shelly 3EM, ab 1.34.0)

Wie Shelly Pro 3EM. `EM.GetStatus` (`id:0`): `a_current`, `a_voltage`, `a_act_power`, `a_aprt_power`, `a_pf`, `a_freq`
(ebenso `b_…`, `c_…`), `n_current` (null), `total_current`, `total_act_power`, `total_aprt_power`,
`user_calibrated_phase`, bei Chipfehler `errors: ["power_meter_failure"]`. `EM.GetConfig`/`EM.SetConfig` (`name`).
`EMData.GetStatus`: `a_total_act_energy`, `a_total_act_ret_energy` … `total_act`, `total_act_ret` (Wh).
`EMData.ResetCounters` setzt alle Zähler auf 0.

| Methode | Zweck |
|---|---|
| `Pagurus.EmCalib` | ohne Parameter lesen; `{"calib":{…Inhalt von calib.dat…}}` setzen (`source` `import`/`manual`, `partial:true` für einzelne Werte); `{"reset":true}` Startwerte |
| `Pagurus.EmTotals` | Zählerstände setzen (Wh): `a_total_act_energy`, `a_total_act_ret_energy` … `c_…`; fehlende Felder bleiben |
| `Pagurus.Ade` | ADE7880-Diagnose (Register, Zyklen, letzter Fehler), `{"reinit":true}` neu starten |

## Temperatur, Feuchte, Batterie (Shelly H&T, ab 1.35.0)

Wie Shelly Plus H&T: `Temperature.GetStatus` (`tC`, `tF`), `Humidity.GetStatus` (`rh`), `DevicePower.GetStatus`
(`battery.V`, `battery.percent`, `external.present`), `Temperature.SetConfig`/`Humidity.SetConfig` (`name`,
`report_thr_C`/`report_thr`, `offset_C`/`offset`). Dazu `HT.GetStatus`, `HT.GetConfig`, `HT.SetConfig` (`period`,
`temp_thr`, `hum_thr`, `awake`, `max_run`, `stm_unit`), `HT.Stay` (`s`), `HT.Sleep`, `HT.Stm` (Diagnose).
Erreichbar nur in der Wachphase – Einzelheiten in [SHELLY-HT.md](SHELLY-HT.md#diagnose).

## RF (Sonoff RF Bridge)

| Methode | Parameter |
|---|---|
| `RF.GetStatus` | `{mode, frames, acks, errors, last_rx_ago, recent:[{code, short, ago, count, id?}], entries:[{id, name, type, state, last_ago}]}` |
| `RF.GetConfig` | `{mode, repeats, entries:[{id, name, type, code1, code2}]}` |
| `RF.SetConfig` | `config: {mode: "standard"|"protocols"|"raw", repeats: 1–40, direct: {enable, pin: 4|5, min_us: 50–2000, min_pulses: 16–600, gap_us: 3000–30000}}` |
| `RF.Add` | `name`, `type` (`button`, `contact`, `switch`), `code1`, `code2` → `{id}` |
| `RF.Update` | `id` + Felder wie bei `RF.Add` |
| `RF.Delete` | `id` |
| `RF.Send` | `code` (z. B. `S:24E001F40384A1B2C3`, `repeats` optional) oder `id` (+ `on` bei Kontakt/Schalter) |
| `RF.Beep` | `ms` (10–2000) – Summer der Bridge |
| `RF.Capture` | `s` (1–60) – Mitschnitt: so lange alle Pulse des Direktempfangs ungefiltert an `<prefix>/rf/raw` (nur mit Direktempfang) |
| `Switch.Set` / `Switch.Toggle` / `Switch.GetStatus` | `id` = Nummer eines gespeicherten **Schalters** (Funksteckdose) |

Codes: `S:` + 9 Byte (Sync, Low, High je 2 Byte in µs, 3 Byte Daten), `P:` + Protokoll-Index + Daten (Portisch),
`R:` + Rohdaten wie vom EFM8 empfangen (Portisch). Ereignisse mit der Nummer des Eintrags als `cid`:
`rf.button`, `rf.open`, `rf.closed`, `switch.on`, `switch.off`; `rf.unknown` (cid 0) für nicht gespeicherte Codes.
Über MQTT kommen sie als `NotifyEvent` mit `component: "rf:3", event: "button"`.

**Direktempfang** (ab 1.37.0, Umbau nötig: Ausgang des Empfängers über ~330 Ω an GPIO4): Pagurus OS misst die Pulse
selbst (Interrupt, µs), filtert Störungen und schickt jedes erkannte Telegramm an `<prefix>/rf/pulses` (nicht
gespeichert): Base64 aus 16-Bit-Wörtern (little endian), Bit 0–14 = Dauer in µs, Bit 15 = Pegel high. Die Cloud
dekodiert sie mit rtl_433 (Wetterstationen, Funkthermometer). `RF.GetStatus` meldet dazu
`direct: {enable, edges_s, frames, noise, dropped, overflow, capture, last_frame_ago}`. Der EFM8 empfängt weiter wie
bisher (Codes, Tasten, Kontakte).

## Input

| Methode | Parameter |
|---|---|
| `Input.GetStatus` | `id:0` bzw. `id:100` (Add-on) → `{id, state}` |
| `Input.GetConfig` / `Input.SetConfig` | `id:0`: `name`, `type` (`switch`/`button`), `invert`, `filter` (`ac`/`dc`) |
| | `id:100`: zusätzlich `relay_action` (`none`/`momentary`/`flip`/`follow`), `addon_out_invert` |
| `Input.Diag` | `id:0` – roher Pin 200 ms: `high_pct`, `edges`, `approx_hz` |
| `SensorAddon.GetPeripherals` | nur Add-on-Variante: `{"digital_in":{"input:100":{}}}` bzw. `{"ds18b20":{"temperature:100":{"addr":"40:255:…"}}}` bzw. `{"dht22":{"temperature:100":{},"humidity:100":{}}}` |

## Add-on-Fühler (ab 1.32.0, Varianten `pagurus-1-addon`, `pagurus-1pm-addon`)

Das Shelly-Temperatur-Add-on (Gen1) kann entweder einen Taster (`input:100`) oder Fühler bedienen: bis zu 3 × DS18B20
(1-Wire) oder 1 × DHT22/AM2302. Gemessen wird alle 5 s.

| Methode | Parameter / Ergebnis |
|---|---|
| `SensorAddon.GetConfig` | `{mode, active, detected?, addon_out_invert, reads, errors}` |
| `SensorAddon.SetConfig` | `config.mode`: `auto` (beim Start erkennen: 1-Wire-Fühler, sonst DHT22, sonst Taster; das Ergebnis wird gespeichert), `input`, `ds18b20`, `dht22`; `config.addon_out_invert` |
| `SensorAddon.OneWireScan` | → `devices[{type, addr, component}]`; im DS18B20-Betrieb werden neue Fühler auf freie Plätze gelegt |
| `SensorAddon.AddPeripheral` | `{type:"ds18b20", attrs:{addr, cid?}}` bzw. `{type:"dht22"}` / `{type:"digital_in"}` (schaltet die Betriebsart) |
| `SensorAddon.RemovePeripheral` | `{component:"temperature:101"}` – Platz freigeben (DS18B20) |
| `Temperature.GetStatus` | `id:100…102` → `{id, tC, tF}`, nach 3 Fehlmessungen `tC:null, errors:["read"]` |
| `Temperature.GetConfig` / `SetConfig` | `name`, `report_thr_C` (Meldeschwelle, Standard 0,5), `offset_C`, `addr` (nur lesen); Temperatur-Automatik wie Gen1: `over_thr_C`/`over_act`, `under_thr_C`/`under_act` (`none`/`on`/`off`, Schwelle `null` = aus) – schaltet das Relais einmal beim Über- bzw. Unterschreiten, 0,3 K Hysterese |
| `Humidity.GetStatus` | `id:100` → `{id, rh}` |
| `Humidity.GetConfig` / `SetConfig` | `name`, `report_thr` (Standard 2 %), `offset` |

Ereignisse für Aktionen (mit `threshold`): `temperature.above`, `temperature.below` (`cid` 100–102),
`humidity.above`, `humidity.below` (`cid` 100). Platzhalter `${tC}` (Wert des Fühlers) und `${rh}`.
MQTT: `status/temperature:100` usw. (retained) und `NotifyStatus`, sobald sich der Wert um die Meldeschwelle ändert.
Gen1-Kompat-API `/status`: `ext_temperature{"0":{hwID, tC, tF}}`, `ext_humidity`.

## Sys

| Methode | Parameter / Ergebnis |
|---|---|
| `Sys.GetStatus` | `mac, time, unixtime, uptime, reset_reason, ram_free, fs_size, fs_free, flash_size, flash_real, flash_id, ota_free, cfg_rev, webhook_rev, available_updates` |
| `Sys.GetConfig` | `device.name`, `location.tz`, `sntp.server`, `ui.led`, `updates{url, mode, hour, token_set, variant, state, last_error, last_check, available}` |
| `Sys.SetConfig` | `config.device.name`, `config.location.tz` (POSIX), `config.sntp.server`, `config.ui.led`, `config.updates{url, mode (off/check/install), hour, token}` |

## WiFi

| Methode | Parameter |
|---|---|
| `WiFi.GetStatus` | → `sta_ip, status, ssid, rssi, bssid, channel, ap_active, roams` |
| `WiFi.GetConfig` | → `sta{ssid, ipv4mode, ip, netmask, gw, nameserver, fallback{mode, ip, netmask, gw, nameserver, last{…}}}`, `ap{ssid, is_open}` |
| `WiFi.SetConfig` | `config.sta{ssid, pass, enable, ipv4mode (dhcp/static), ip, netmask, gw, nameserver}`, `config.ap{pass}`, `config.roam{enable, rssi_thr}` (stärksten AP wählen, unter `rssi_thr` alle 5 min nach besserem suchen); `config.sta.fallback{mode (last/static/off), ip, netmask, gw, nameserver}`: Ersatz-IP, wenn DHCP 20 s nicht antwortet (`last` = zuletzt per DHCP bezogene Adresse). `WiFi.GetStatus` meldet `fallback` (aktiv), `fallback_s`, `fallback_uses`, `ap_switches` (ab 1.30.0: AP ohne Adresse bzw. mit Ersatz-IP 15 min ohne MQTT-Server wird 15 min gemieden und ein anderer AP gleichen Namens genommen), `garp` (ab 1.31.1, ESP8266: gesendete Gratuitous ARP, jede Minute und bei MQTT-Fehlversuch), `fallback_retries` (ab 1.32.0: mit Ersatz-IP spätestens nach 30 min ein echter DHCP-Versuch, damit die Adresse nicht lange mit einer neu vergebenen kollidiert) |
| `WiFi.Scan` | → `results[{ssid, rssi, channel, auth}]` |

## Webhook (Aktionen)

Nicht auf Gosund SP112 und SP1 (abgespeckt, Abläufe kommen aus der Cloud).

| Methode | Parameter |
|---|---|
| `Webhook.ListSupported` | → `types{…}` des Geräts |
| `Webhook.List` | → `hooks[{id, cid, enable, event, name, urls, threshold}]`, `rev` |
| `Webhook.Create` | `event`, `cid` (0 oder 100), `name`, `enable`, `urls[]` (max. 5), `threshold` (W) |
| `Webhook.Update` | `id` + Felder wie bei Create |
| `Webhook.Delete` / `Webhook.DeleteAll` | `id` |

Höchstens 20 Aktionen. Ausgeführt wird per HTTP(S)-GET, nacheinander, Zeitlimit 3 s.

**Ereignisse**

| Ereignis | Geräte | Hinweis |
|---|---|---|
| `switch.on`, `switch.off` | 1, 1PM, Plug S, Plug | |
| `cct.on`, `cct.off` | Duo | |
| `switch.overpower` | 1PM, Plug S, Plug | |
| `switch.overtemperature` | 1PM, Plug S | |
| `switch.reset` | Messfirmware 1PM / Plug S / Plug | Schutzabschaltung am Gerät zurückgesetzt |
| `switch.power_above`, `switch.power_below` | 1PM, Plug S, Plug | `threshold` in W, Hysterese 5 % |
| `input.toggle_on`, `input.toggle_off` | Geräte mit Eingang | Typ Schalter |
| `input.button_down`, `input.button_up`, `input.button_push`, `input.button_doublepush`, `input.button_longpush` | Geräte mit Eingang | Typ Taster; lang = ab 1 s. Shelly i3: `cid` 0–2 (SW1–SW3) |
| `sys.boot` | alle | nach dem ersten WLAN-Verbindungsaufbau |

**Platzhalter in URLs:** `${event}` `${cid}` `${output}` `${input}` `${apower}` `${aenergy}` (Wh) `${tC}`
`${id}` `${name}` `${ip}`

```
/rpc/Webhook.Create?event="input.button_push"&cid=100&urls=["http://192.168.0.60/rpc/Switch.Toggle?id=0"]
/rpc/Webhook.Create?event="switch.power_above"&threshold=1000&urls=["http://192.168.0.60/script/1/alt?p=${apower}"]
```

---

## MQTT (optional)

Format wie Shelly Gen2/Gen3. Eingeschaltet über die Oberfläche (*System → Cloud / MQTT*) oder `MQTT.SetConfig`.

| Methode | Parameter | |
|---|---|---|
| `MQTT.GetConfig` | – | `enable`, `server`, `client_id`, `user`, `pass_set`, `topic_prefix`, `rpc_ntf`, `status_ntf` |
| `MQTT.SetConfig` | `config:{enable, server:"host:port", user, pass, client_id, topic_prefix, rpc_ntf, status_ntf}` | sofort wirksam |
| `MQTT.GetStatus` | – | `connected`; ab 1.31.1 `fails` (Fehlversuche seit letzter Verbindung), `err` (PubSubClient-Status beim letzten Fehler: -4 Zeitüberschreitung, -3 Verbindung verloren, -2 TCP-Aufbau gescheitert, 1–5 Broker lehnt ab); ESP32/D1 mini zusätzlich `down_s`, `drops`, `rejoins` |

| Topic | Richtung | Inhalt |
|---|---|---|
| `<präfix>/online` | Gerät → | `true` / `false` (retained, Last Will) |
| `<präfix>/rpc` | → Gerät | JSON-RPC `{"id":1,"src":"client","method":"Switch.Set","params":{"id":0,"on":true}}` |
| `<src>/rpc` | Gerät → | Antwort mit `id`, `src`, `dst`, `result` / `error` |
| `<präfix>/events/rpc` | Gerät → | `NotifyEvent` (jedes Ereignis aus der Webhook-Liste) und `NotifyStatus`. Tasterereignisse ab 1.33.0 mit den Gen2-Namen wie beim Plus i4: `single_push`, `double_push`, `long_push`, `btn_down`, `btn_up` (Schalter weiter `toggle_on`/`toggle_off`) |
| `<präfix>/status/<komponente>` | Gerät → | Status je Komponente (retained): `switch:0`/`cct:0`, `input:0` (Shelly i3: `input:0…2`), `input:100` bzw. `temperature:100…102`/`humidity:100`, `sys`, `wifi` |
| `<präfix>/info` | Gerät → | `Shelly.GetDeviceInfo` + `ip` (retained, Pagurus-Erweiterung) |

Präfix und Client-ID sind standardmäßig die Geräte-ID (`pagurus-1pm-a1b2c3`). Status wird bei jeder Änderung
und sonst alle 15 s (Geräte mit Messung) bzw. 60 s gesendet. Ohne TLS – für das eigene Netz oder über WireGuard.

## Alexa (lokal, optional)

Zwischenlösung bis zur eigenen Sprachsteuerung – wie Tasmota *Emulation*. Kein Skill, keine Cloud: das Echo findet
das Gerät per SSDP (UDP 1900) im eigenen Netz. Einschalten über *System → Alexa (lokal)* oder `Alexa.SetConfig`,
danach „Alexa, suche Geräte“. Nicht in der Rollladen- und der Messfirmware und nicht auf der RF Bridge.

| Modus | Geräte in Alexa | |
|---|---|---|
| `off` | – | Standard, UDP 1900 bleibt zu |
| `wemo` | je Kanal eine Belkin-WeMo-Steckdose (An/Aus) | Kanal 1 auf Port 80, weitere auf 49153, 49154 … (max. 8) |
| `hue` | Hue Bridge (API v1) auf Port 80, je Kanal eine Lampe | Dimmer 2: Helligkeit, Duo: Helligkeit + Farbtemperatur |

Auf der 1-MB-Steckdose gibt es nur `hue` (Flash), auf SP112, SP1 und RF Bridge kein Alexa. Name in Alexa = Kanalname, sonst Gerätename (Shelly 2.5: „Name 1“/„Name 2“). Nach einer Namensänderung erneut suchen lassen.
Geschaltet wird mit Quelle `alexa` (Webhooks, MQTT und Cloud sehen das wie jede andere Schaltung).

| Methode | Parameter | |
|---|---|---|
| `Alexa.GetConfig` | – | `mode` |
| `Alexa.SetConfig` | `config:{mode:"off"\|"wemo"\|"hue"}` | sofort wirksam |
| `Alexa.GetStatus` | – | `mode`, `active`, `devices:[{name, port \| light, output}]` |

Die Endpunkte `/setup.xml`, `/upnp/control/basicevent1`, `/description.xml` und `/api/…` sind ohne Passwort
erreichbar (Alexa kann sich nicht anmelden) – nur bei eingeschalteter Emulation.

## Gen1-Endpunkte

| Endpunkt | Wirkung |
|---|---|
| `/shelly` | Geräteinfo (ohne Passwort), Gen2-Format plus `type` |
| `/status` | Gen1-Status mit `relays`, `meters`, `inputs`, `wifi_sta`, `temperature` |
| `/relay/0?turn=on|off|toggle&timer=10` | schalten (Shelly 1/1PM/Plug S/Plug; bei der Duo Licht an/aus); Shelly 2.5 auch `/relay/1` |
| `/roller/0?go=open|close|stop|to_pos&roller_pos=50` | Shelly 2.5 Rollladen |
| `/status` (RF Bridge) | `relays` = gespeicherte Funksteckdosen, `rfcode` = zuletzt empfangener Code |
| `/meter/0` | `power`, `total` (Watt-Minuten wie Gen1) |
| `/emeter/0…2` | Shelly 3EM: `power`, `pf`, `current`, `voltage`, `is_valid`, `total`, `total_returned` (Wh wie Gen1 3EM) |
| `/light/0?turn=on&brightness=50&temp=3000&transition=500` | Duo und Dimmer 2 (`transition` in ms, `temp` nur Duo) |
| `/update` | Firmware hochladen (Formularfeld beliebig) |

## Diagnose

| Methode | Zweck |
|---|---|
| `Pagurus.TestImport` | Führt die WLAN-Übernahme erneut aus, ohne etwas zu ändern: `mgos` (Original-Firmware), `tasmota`, `sdk` (Loader) mit SSID, Passwortlänge und fester IP; `raw_ssid_hits` zeigt Fundstellen bis zum Ende des SSID-Werts. Passwörter werden nie ausgegeben. |
| `Pagurus.Gpio` | `{"pin":5,"value":512}` PWM 0–1023 ausgeben, `{"pin":5}` Pegel lesen, `{"scan":true}` alle freien Pins lesen. Nur zur Analyse unbekannter Hardware – ändert Pins bis zum nächsten Schaltvorgang bzw. Neustart. |
| `Input.Diag` | Rohsignal des Eingangs (`id:1` = SW2 beim Dimmer) |
| `Pagurus.Stm` | Dimmer 2: Protokoll (`stock`/`open`), STM32-Version, Rohwerte des letzten Zustands, Rahmenzähler |
| `Sys.GetStatus` → `reset_reason` | Grund des letzten Neustarts |

---

## Unterschiede zu Gen2

- Kein WebSocket-RPC und keine Shelly-Cloud; MQTT ohne TLS, eigene Cloud: [Pagurus Cloud](../cloud/)
- `Shelly.SetAuth` mit `pass` statt `ha1`
- Webhook-Bedingung als Zahl (`threshold`) statt JS-Ausdruck; ein numerisches `condition` wird ebenfalls angenommen
- Eigene Methoden: `Switch.Calibrate`, `Input.Diag`, `Pagurus.TestImport`, `Pagurus.Gpio`
- Keine Scripte, Zeitpläne (Schedules) oder KVS auf dem Gerät – das übernimmt ein Gen2/Gen3-Gerät

## Pagurus Cloud: VPN (WireGuard) und UPnP (Add-ons, BETA)

Nur für Benutzer mit Rolle *admin*, nur wenn das Add-on installiert ist (`WG=1` bzw. `UPNP=1`, sonst 404).
Ausführlich: [cloud/README.md](../cloud/README.md#vpn--wireguard-add-on-beta-standard-aus).

| Methode | Pfad | |
|---|---|---|
| GET | `/api/wg` | Einstellungen, Server-Schlüssel (öffentlich), Zustand des Dienstes, Clients (`online` = Handshake < 3 min) |
| POST | `/api/wg/settings` | `enabled`, `port`, `net`, `endpoint`, `dns`, `nets` (Liste), `all`, `keepalive`, `mtu`, `notify` |
| POST | `/api/wg/peers` | `{"name":"Handy","psk":true}` → `{"conf":"[Interface]…","qr":"<svg…>","file":"Handy.conf","peer":{…}}` |
| POST | `/api/wg/peers/{id}` | `name`, `note`, `enabled` |
| POST | `/api/wg/peers/{id}/rekey` | neue Schlüssel, Antwort wie beim Anlegen |
| DELETE | `/api/wg/peers/{id}` | löschen |
| POST | `/api/wg/relay` | Relay-Server: `enabled`, `host`, `public_port`, `port`, `ext_if`, `new_keys` → Einrichtungsskript in `relay.script` |
| POST | `/api/wg/ddns` | DynDNS (Cloudflare): `enabled`, `name`, `token` |
| GET | `/api/upnp` | Einstellungen, Zustand (`status` läuft/wartet/aus/Fehler, `reason`), `ifaces`, `maps` |
| POST | `/api/upnp/settings` | `enabled`, `lan_if`, `ext_if`, `subnet`, `ports`, `max_hours`, `natpmp`, `nat`, `ext_ip`, `stun`, `notify` |
| POST | `/api/upnp/delete` | `{"proto":"UDP","ext":20005}` oder `{"all":true}` |

Der private Schlüssel eines Clients steht nur in der Antwort auf Anlegen/`rekey`; die Cloud speichert ihn nicht.
Meldungsarten: `vpn` (Client verbunden/getrennt), `upnp` (neue Freigabe).

