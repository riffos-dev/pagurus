# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""MQTT-Anbindung (Gen2-Format) und Geraetezustand."""
import hashlib
import itertools
import json
import os
import threading
import time
from collections import OrderedDict

import paho.mqtt.client as mqtt

import addon_tuya
import blu
import cameras
import denon
import elevate
import heizbad
import fritz
import history
import matter
import nuki
import nukihub
import presence
import roomctl
import engine
import shade
import shellyws
import smoke
import core
import victron
import wiz
import rtl433
import zigbee
from core import NUKI_OFFLINE_ALERT_AFTER, OFFLINE_ALERT_AFTER, alert, dev_name, now_local, q, today

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER", "")
MQTT_PASS = os.environ.get("MQTT_PASS", "")
SRC = "pagurus-cloud"
OLD_SRC = "hermit-cloud"                 # bis Cloud 1.37 – Antworten/Matter-Bridge mit altem Namen weiter annehmen
MAIN_COMPS = ("switch:", "cct:", "rgbw:", "light:", "cover:", "climate:", "pm1:", "fan:")   # fan: Deckenventilator (Pagurus IR)
METER_COMPS = ("pm1:",)                   # reine Messgeraete (Plus PM Mini, Mini PM G3): kein Schalten


# Geraete mit mehreren Schaltkanaelen (Shelly 2.5): Kanal 2 wird als eigene Zeile "<id>~1" gefuehrt –
# mit eigener Leistung, Energie, Raum, Regeln. Das Geraet selbst (MQTT-Topic) bleibt <id>.
def row_id(dev, comp):
    kind, _, cid = comp.partition(":")
    return f"{dev}~{cid}" if comp.startswith(MAIN_COMPS) and cid.isdigit() and int(cid) > 0 else dev


SENSOR_COMPS = ("temperature:", "humidity:", "illuminance:")
# Energiezaehler (Shelly Pro 3EM, Pagurus OS auf Shelly 3EM): em:0 (Phasen, Leistung) und emdata:0 (Zaehlerstaende)
# landen in der Hauptzeile des Geraets – beim 3EM zusammen mit dem Schuetz-Ausgang switch:0.
EM_COMPS = ("em:", "emdata:")
EM_KEYS = ("em", "em_raw", "emdata_raw", "phases", "apower", "current", "voltage", "freq", "aenergy", "ret_aenergy",
           "em_errors")
POLL_S = 30

# Gen1-Batteriefuehler mit Original-Firmware (Shelly Door/Window 1/2, H&T): melden per MQTT im Gen1-Format
# unter shellies/<id>/sensor/<wert>. Uebernommen werden nur Temperatur, Feuchte und Helligkeit (plus Batterie).
# Die Geraete schlafen zwischen den Meldungen – kein RPC, keine Offline-Meldung, Zeile mit comp "sensor:0".
GEN1_SENSOR = "sensor:0"
GEN1_MODELS = {"shellydw2": "SHDW-2", "shellydw": "SHDW-1", "shellyht": "SHHT-1"}


def _num(payload):
    try:
        return float(payload.decode().strip())
    except Exception:
        return None


def gen1_message(topic, payload, retained=False):
    """shellies/<id>/sensor/<name> und shellies/announce."""
    parts = topic.split("/")
    if parts[1:2] == ["announce"]:
        try:
            d = json.loads(payload)
        except Exception:
            return
        dev = d.get("id") or ""
        if dev.split("-")[0] not in GEN1_MODELS:
            return
        set_info(dev, {"model": d.get("model") or GEN1_MODELS[dev.split("-")[0]], "mac": d.get("mac"),
                       "ip": d.get("ip"), "ver": d.get("fw_ver"), "gen": 1}, live=False)
        _gen1_row(dev)
        return
    if len(parts) != 4 or parts[2] != "sensor" or not payload:
        return
    dev, name = parts[1], parts[3]
    if dev.split("-")[0] not in GEN1_MODELS:
        return
    v = _num(payload)
    if v is None:
        return
    st = {}
    if name == "temperature":
        st = {"temperature": {"tC": v}}
        if not retained:
            shade.sensor(dev, "temperature:0", {"tC": v})
    elif name == "lux":
        st = {"lux": v}
        if not retained:
            shade.sensor(dev, "illuminance:0", {"lux": v})
    elif name == "humidity":
        st = {"humidity": {"rh": v}}
        if not retained:
            shade.sensor(dev, "humidity:0", {"rh": v})
    elif name == "battery":
        st = {"battery": v}
    else:
        return                                   # Kontakt, Neigung, Vibration usw. werden nicht genutzt
    _gen1_row(dev)
    st["sleeping"] = True
    set_status(dev, GEN1_SENSOR, st, merge=True, live=not retained)


def _gen1_row(dev):
    ensure(dev)
    q("UPDATE devices SET gen=1, comp=?, model=COALESCE(model, ?) WHERE id=?",
      (GEN1_SENSOR, GEN1_MODELS.get(dev.split("-")[0]), dev))


def is_gen1_sensor(dev):
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    return bool(r and r["comp"] == GEN1_SENSOR)


# Pagurus OS auf dem Shelly H&T Gen1 (pagurus-ht-<mac>): meldet wie ein Shelly Plus H&T (temperature:0, humidity:0,
# devicepower:0, dazu ht mit Weckabstand) und schlaeft dazwischen. Die Zeile sieht aus wie ein Gen1-Batteriefuehler
# (comp sensor:0: Temperatur, Feuchte, Batterie, „schlaeft“) – nur Befehle gehen, solange er nach Tastendruck wach ist.
def is_ht(dev):
    return str(dev).startswith(("pagurus-ht-", "hermit-ht-"))


def ht_status(dev, comp, d, live=True):
    st = {}
    if comp.startswith("temperature:") and d.get("tC") is not None:
        st["temperature"] = {"tC": d["tC"]}
    elif comp.startswith("humidity:") and d.get("rh") is not None:
        st["humidity"] = {"rh": d["rh"]}
    elif comp.startswith("devicepower:"):
        b = d.get("battery") or {}
        if b.get("percent") is not None:
            st["battery"] = b["percent"]
        if b.get("V") is not None:
            st["battery_V"] = b["V"]
    elif comp == "ht":
        for k in ("period", "wake", "session"):
            if k in d:
                st["ht_" + k] = d[k]
    if not st:
        if live:
            seen(dev)
        return
    if comp == "ht" and "session" in d:
        st["sleeping"] = not d["session"]
    set_status(dev, GEN1_SENSOR, st, merge=True, live=live)


def ht_overdue():
    """Vom Watchdog: H&T, der sich laenger als dreimal seinen Weckabstand (mind. 3 h) nicht gemeldet hat, gilt als offline
    (Batterie leer, WLAN weg). Meldet er sich wieder, ist er sofort wieder online."""
    now = time.time()
    for r in q("SELECT id, status, last_seen FROM devices WHERE online=1 AND comp=? AND (id LIKE 'pagurus-ht-%' "
               "OR id LIKE 'hermit-ht-%')", (GEN1_SENSOR,)):
        per = json.loads(r["status"] or "{}").get("ht_period")
        per = 3600 if per is None else per or 86400   # 0 = nur Taste/Schwellen: erst nach 3 Tagen Stille offline
        if r["last_seen"] and now - r["last_seen"] > max(3 * per, 3 * 3600) + 600:
            seen(r["id"], online=False)


def real_id(row):
    return row.split("~", 1)[0]


def channel_rows(dev):
    return [r["id"] for r in q("SELECT id FROM devices WHERE id LIKE ?", (dev + "~%",))]


class Bus:
    def __init__(self):
        # MQTT 5: Befehle koennen eine Ablaufzeit bekommen (Nuki: ein Oeffnen per Gesicht darf nicht Minuten
        # spaeter nachgeliefert werden, wenn das Schloss aufwacht). Mosquitto 2 verwirft abgelaufene Nachrichten
        # auch fuer Geraete, die selbst mit MQTT 3.1.1 verbunden sind. Alter Broker ohne MQTT 5: MQTT_V5=0.
        self.v5 = os.environ.get("MQTT_V5", "1") != "0"
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{SRC}-{os.getpid()}",
                             protocol=mqtt.MQTTv5 if self.v5 else mqtt.MQTTv311)
        if MQTT_USER:
            self.c.username_pw_set(MQTT_USER, MQTT_PASS)
        self.c.on_connect = self.on_connect
        self.c.on_message = self.on_message
        self.connected = False
        self.ids = itertools.count(1)
        self.wait = {}
        self.topics = {}                          # Geraet -> gesehene Topics (zum Loeschen gespeicherter Nachrichten)
        self.poll = set()                         # Geraete ohne eigene Statusmeldungen: Cloud fragt ab
        self.ntf_checked = set()

    def start(self):
        self.c.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
        self.c.loop_start()
        threading.Thread(target=self.poll_loop, daemon=True).start()

    def on_connect(self, c, userdata, flags, rc, props=None):
        self.connected = not rc.is_failure
        if self.connected:
            c.subscribe([("+/online", 0), ("+/info", 0), ("+/status/+", 0), ("+/events/rpc", 0),
                         (f"{SRC}/rpc", 0), ("shellies/+/sensor/+", 0), ("shellies/announce", 0),
                         ("nuki/+/+", 0), ("shellyelevatev2/#", 0), (f"{SRC}/matter/bridge", 0), (f"{SRC}/matter/cmd", 0),
                         (f"{OLD_SRC}/rpc", 0), (f"{OLD_SRC}/matter/bridge", 0), (f"{OLD_SRC}/matter/cmd", 0)]
                        + nukihub.subscriptions()             # ESP32 mit Nuki Hub (Schlossbefehle per Bluetooth)
                        + zigbee.subscriptions()              # Add-on Zigbee (Zigbee2MQTT), nur mit ZIGBEE=1
                        + rtl433.subscriptions())             # Funkfuehler: RF Bridge (Direktempfang), rtl_433, OMG

    def on_message(self, c, userdata, msg):
        try:
            self.handle(msg.topic, msg.payload, msg.retain)
        except Exception as e:
            print("Fehler bei", msg.topic, e, flush=True)

    def handle(self, topic, payload, retained=False):
        # Gespeicherte (retained) Nachrichten liefert der Broker beim Verbinden der Cloud erneut aus –
        # sie aktualisieren die Daten, zaehlen aber nicht als Lebenszeichen. Massgeblich ist dann /online.
        if topic in (f"{SRC}/rpc", f"{OLD_SRC}/rpc"):
            d = json.loads(payload)
            w = self.wait.get(d.get("id"))
            if w:
                w[1].append(d)
                w[0].set()
            return
        if zigbee.ENABLED and topic.startswith(zigbee.TOPIC + "/"):
            zigbee.on_msg(topic, payload, retained)   # Zigbee2MQTT: eigene Themen, keine Shelly-Geraete
            return
        if rtl433.matches(topic):
            rtl433.on_msg(topic, payload, retained)   # Funkfuehler (Wetterstationen 433/868 MHz)
            return
        if topic.startswith((f"{SRC}/matter/", f"{OLD_SRC}/matter/")):
            matter.on_msg(topic, payload)
            return
        if nukihub.matches(topic):
            nukihub.on_msg(topic, payload, retained)
            return
        if topic.startswith("nuki/"):
            nuki.on_msg(topic, payload, retained)
            return
        if topic.startswith("shellyelevatev2/"):
            elevate.on_msg(topic, payload, retained)
            return
        if topic.startswith("shellies/"):
            parts = topic.split("/")
            if len(parts) > 2:
                self.topics.setdefault(parts[1], set()).add(topic)
                if retained and not known(parts[1]):
                    return
            gen1_message(topic, payload, retained)
            return
        dev, _, rest = topic.partition("/")
        if not dev or dev in (SRC, OLD_SRC):
            return
        if not payload:
            return                                # leere Nachricht = geloeschte gespeicherte Nachricht (auch unser Echo)
        self.topics.setdefault(dev, set()).add(topic)
        # Gespeicherte Nachricht eines unbekannten (z. B. geloeschten) Geraets legt es nicht neu an –
        # nur ein Geraet, das wirklich sendet.
        if retained and not known(dev):
            return
        if rest == "online":
            on = payload.decode().strip() == "true"
            shellyws.mqtt_state(dev, on)          # fuer die Wahl des Wegs (WebSocket > MQTT > HTTP)
            if not on and not known(dev):
                return                            # Offline-Meldung (Last Will) eines unbekannten Geraets
            if smoke.is_smoke(dev):               # Rauchmelder: offline = schlaeft (Batterie), kein Ausfall
                smoke.online(dev, on, retained)
                return
            if not on and (is_ht(dev) or is_gen1_sensor(dev)):
                return                            # Batteriefuehler: Strom weg = schlaeft (Ausfall erkennt ht_overdue)
            if not on and shellyws.ws_live(dev):
                return                            # nur MQTT weg – das Geraet meldet weiter per WebSocket
            if on and not retained:
                shellyws.kick(dev)                # nach Neustart: WebSocket gleich wieder aufbauen
            seen(dev, online=on)
            for v in channel_rows(dev):
                seen(v, online=on)
            if on and not q("SELECT info FROM devices WHERE id=? AND info!='{}'", (dev,), one=True):
                threading.Thread(target=self.fetch_info, args=(dev,), daemon=True).start()
            if on:
                threading.Thread(target=self.after_online, args=(dev,), daemon=True).start()
            return
        if not payload:
            return
        d = json.loads(payload)
        live = not retained
        if live:
            shellyws.MQTT_ON[dev] = True          # sendet gerade per MQTT
        if rest == "info":
            set_info(dev, d, live=live)
            for v in channel_rows(dev):
                set_info(v, {k: d.get(k) for k in ("model", "app", "ver", "mac", "gen", "ip")}, live=live)
        elif rest.startswith("status/"):
            comp = rest[7:]
            if comp == "wifi" and isinstance(d, dict) and d.get("sta_ip"):
                set_ip(dev, d["sta_ip"])
            if comp.startswith(EM_COMPS) and isinstance(d, dict):
                em_status(dev, comp, d, live=live)
            elif comp.startswith("smoke:") or (comp.startswith("devicepower:") or comp == "sys") and smoke.is_smoke(dev):
                smoke.status(dev, comp, d, live=live)
                if live:
                    seen(dev)
            elif comp.startswith(MAIN_COMPS):
                set_status(self.chan_row(dev, comp), comp, d, live=live)
            elif comp.startswith(SENSOR_COMPS):
                shade.sensor(dev, comp, d, live=live)
                if comp.startswith("illuminance:"):
                    presence.illuminance(dev, d)
                if is_ht(dev):
                    ht_status(dev, comp, d, live=live)
                elif live:
                    seen(dev)
            elif is_ht(dev) and (comp.startswith("devicepower:") or comp == "ht"):
                ht_status(dev, comp, d, live=live)
            elif comp.startswith("presencezone:"):
                presence.zone(dev, comp, d, live=live)
                if live:
                    seen(dev)
            elif comp.startswith("bthome"):
                blu.status(dev, comp, d, live=live)
                if live:
                    seen(dev)
            elif comp.startswith("tuyable:"):
                if addon_tuya.AVAILABLE:                 # Add-on Tuya
                    addon_tuya.status(dev, comp, d, live=live)
                    if live:
                        seen(dev)
            elif comp.startswith("number:"):
                if live:
                    roomctl.on_number(dev, comp, d)
                    seen(dev)
            elif comp.startswith("input:"):
                if live:
                    history.on_input(dev, comp, d)       # Eingang im Schaltermodus (Kontakt) fuer den Verlauf
                    heizbad.on_input(dev, comp, d)       # Bewegungsmelder o. Ae.: Tablets aufwecken
                    seen(dev)
            elif live:
                seen(dev)
        elif rest == "events/rpc" and live:
            on_frame(dev, d.get("method"), d.get("params") or {}, "mqtt")

    def forget(self, dev):
        """Gespeicherte (retained) Nachrichten eines geloeschten Geraets beim Broker entfernen."""
        if dev.startswith("nuki-"):
            return nuki.forget(dev)
        if fritz.is_fritz(dev):
            return fritz.forget(dev)
        if elevate.is_elevate(dev):
            return elevate.forget(dev)
        if victron.is_victron(dev):
            return victron.forget(dev)
        if wiz.is_wiz(dev):
            return wiz.forget(dev)
        if denon.is_denon(dev):
            return denon.forget(dev)
        if zigbee.is_zb(dev):
            return zigbee.forget(dev)
        if rtl433.is_rtl(dev):
            return rtl433.forget(dev)
        topics = set(self.topics.pop(dev, set()))
        topics |= {f"{dev}/online", f"{dev}/info", f"{dev}/status/sys", f"{dev}/status/wifi",
                   f"{dev}/status/mqtt", f"{dev}/status/switch:0", f"{dev}/status/switch:1",
                   f"{dev}/status/input:0", f"{dev}/status/input:1", f"{dev}/status/input:2", f"{dev}/status/cover:0", f"{dev}/status/light:0", f"{dev}/status/cct:0", f"{dev}/status/rgbw:0",
                   f"{dev}/status/fan:0", f"{dev}/status/ir:0", f"{dev}/status/em:0", f"{dev}/status/emdata:0",
                   f"{dev}/status/smoke:0", f"{dev}/status/devicepower:0"}
        if self.connected:
            for t in topics:
                self.c.publish(t, b"", retain=True)
        return len(topics)

    def chan_row(self, dev, comp):
        rid = row_id(dev, comp)
        if rid != dev and not q("SELECT 1 FROM devices WHERE id=?", (rid,), one=True):
            ensure(rid)                          # neuer Kanal: Grunddaten vom Geraet uebernehmen
            base = q("SELECT model, app, ver, mac, gen, ip, room FROM devices WHERE id=?", (dev,), one=True)
            if base:
                q("UPDATE devices SET model=?, app=?, ver=?, mac=?, gen=?, ip=?, room=? WHERE id=?",
                  (base["model"], base["app"], base["ver"], base["mac"], base["gen"], base["ip"], base["room"], rid))
        return rid

    def fetch_status(self, dev):
        """Vollstaendigen Status per RPC holen – fuer Geraete, die keinen Status per MQTT senden."""
        st = self.rpc(dev, "Shelly.GetStatus")
        smk = any(k.startswith("smoke:") for k in (st or {}))
        for k, v in (st or {}).items():
            if isinstance(v, dict) and smk and (k.startswith(("smoke:", "devicepower:")) or k == "sys"):
                smoke.status(dev, k, v)
            elif isinstance(v, dict) and k.startswith(EM_COMPS):
                em_status(dev, k, v)
            elif isinstance(v, dict) and k.startswith(MAIN_COMPS):
                set_status(self.chan_row(dev, k), k, v, merge=True)
            elif isinstance(v, dict) and k.startswith(SENSOR_COMPS):
                shade.sensor(dev, k, v)

    def after_online(self, dev):
        """Nach dem Verbinden: fehlenden Status holen und pruefen, ob das Geraet Aenderungen selbst meldet.
        Meldet es nichts (Statusmeldungen und RPC-Benachrichtigungen aus), fragt die Cloud regelmaessig ab."""
        time.sleep(1)
        try:
            r = q("SELECT comp, status, gen FROM devices WHERE id=?", (dev,), one=True)
            if not r or (r["gen"] or 2) < 2 or smoke.is_smoke(dev, r["comp"]) or r["comp"] == GEN1_SENSOR or is_ht(dev):
                return
            try:                                   # IP fuer Anzeige und Wandtafel-Bindung (GetDeviceInfo hat keine)
                w = self.rpc(dev, "WiFi.GetStatus")
                if w.get("sta_ip"):
                    set_ip(dev, w["sta_ip"])
            except Exception:
                pass
            st = json.loads(r["status"] or "{}")
            if not (r["comp"] or "").startswith(MAIN_COMPS + ("em:",)) or not any(k in st for k in ("output", "state", "mode", "apower")):
                self.fetch_status(dev)
            if dev in self.ntf_checked:
                return
            c = self.rpc(dev, "MQTT.GetConfig")
            self.ntf_checked.add(dev)
            if c.get("status_ntf") is False and c.get("rpc_ntf") is False:
                if dev not in self.poll:
                    alert(dev, "info", f"{dev_name(dev)} meldet Änderungen nicht von selbst – die Cloud fragt alle "
                          f"{POLL_S} s ab. Besser am Gerät unter MQTT „RPC status notifications“ einschalten.", push=False)
                self.poll.add(dev)
            else:
                self.poll.discard(dev)
        except Exception:
            pass

    def poll_loop(self):
        while True:
            time.sleep(POLL_S)
            for dev in list(self.poll):
                try:
                    if shellyws.ws_live(dev):
                        continue                  # meldet per WebSocket selbst
                    if q("SELECT 1 FROM devices WHERE id=? AND online=1", (dev,), one=True):
                        self.fetch_status(dev)
                except Exception:
                    pass

    def fetch_info(self, dev):
        try:
            set_info(dev, self.rpc(dev, "Shelly.GetDeviceInfo"))
        except Exception:
            pass

    def rpc(self, dev, method, params=None, timeout=6):
        if fritz.is_fritz(dev):
            raise RuntimeError(f"{dev_name(dev)}: FRITZ!DECT-Gerät – wird über die FRITZ!Box gesteuert")
        if elevate.is_elevate(dev):
            raise RuntimeError(f"{dev_name(dev)}: Wall Display mit ShellyElevate – nur Schalten und Bildschirm")
        if victron.is_victron(dev):
            raise RuntimeError(f"{dev_name(dev)}: Victron per Bluetooth – nur Messwerte")
        if wiz.is_wiz(dev):
            raise RuntimeError(f"{dev_name(dev)}: WiZ-Gerät – wird lokal per WLAN (UDP) gesteuert")
        if denon.is_denon(dev):
            raise RuntimeError(f"{dev_name(dev)}: AV-Receiver – wird lokal über seine Netzwerk-Schnittstelle gesteuert")
        if zigbee.is_zb(dev):
            raise RuntimeError(f"{dev_name(dev)}: Zigbee-Gerät – wird über Zigbee2MQTT gesteuert")
        if rtl433.is_rtl(dev):
            raise RuntimeError(f"{dev_name(dev)}: Funkfühler – nur Messwerte")
        if is_gen1_sensor(real_id(dev)) and not is_ht(real_id(dev)):
            raise RuntimeError(f"{dev_name(dev)}: Batteriefühler – nur Messwerte, keine Befehle")
        if method.startswith("Climate."):          # Klima-ESP wartet auf die Anlage (UART), Midea bis ~4 s
            timeout = max(timeout, 15)
        # Schnellster Weg, der gerade steht: WebSocket > MQTT > HTTP (shellyws.routes). Der naechste Weg kommt nur
        # dran, wenn der Befehl sicher nicht angekommen ist (NotSent) – nie nach einer Zeitueberschreitung.
        rd = real_id(dev)
        ways = shellyws.routes(rd, self.connected)
        if not ways:
            raise RuntimeError("Keine Verbindung zum MQTT-Broker")
        err = None
        for way in ways:
            try:
                if way == "ws":
                    return shellyws.ws_call(rd, method, params, timeout)
                if way == "http":
                    return shellyws.http_call(rd, method, params, timeout)
                return self.rpc_mqtt(dev, method, params, timeout)
            except shellyws.NotSent as e:
                err = e
        if len(ways) == 1 and ways[0] == "mqtt":
            raise RuntimeError(str(err))
        raise RuntimeError(f"{dev_name(dev)} nicht erreichbar ({err})")

    def rpc_mqtt(self, dev, method, params=None, timeout=6):
        if not self.connected:
            raise shellyws.NotSent("Keine Verbindung zum MQTT-Broker")
        shellyws.STATS["mqtt_calls"] += 1
        rid = next(self.ids)
        ev, box = threading.Event(), []
        self.wait[rid] = (ev, box)
        try:
            req = {"id": rid, "src": SRC, "method": method}
            if params is not None:
                req["params"] = params
            info = self.c.publish(f"{real_id(dev)}/rpc", json.dumps(req, ensure_ascii=False).encode())  # Shelly-JSON versteht nur \u00XX-Escapes
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                raise shellyws.NotSent(f"MQTT: {mqtt.error_string(info.rc)}")
            if not ev.wait(timeout):
                if is_ht(real_id(dev)):
                    raise TimeoutError(f"{dev_name(dev)} schläft – Taste am Gerät kurz drücken, dann ist er einige Minuten erreichbar")
                raise TimeoutError(f"{dev_name(dev)} antwortet nicht")
            r = box[0]
            if "error" in r:
                raise RuntimeError(r["error"].get("message") or str(r["error"]))
            return r.get("result")
        finally:
            self.wait.pop(rid, None)

    # ---- Deckenventilator (Pagurus OS IR-Sender, fan:<n>) ----
    def fan(self, dev, action, speed=None):
        """action: toggle | on | off | up | down | speed | light | light_on | light_off | reverse"""
        r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
        if not r or not (r["comp"] or "").startswith("fan:"):
            raise RuntimeError(f"{dev_name(dev)} ist kein Ventilator")
        comp = r["comp"]
        p = {"id": int(comp.split(":")[1])}
        if action == "toggle":
            res = self.rpc(dev, "Fan.Toggle", p)
        elif action in ("on", "off"):
            res = self.rpc(dev, "Fan.Set", {**p, "on": action == "on"}, timeout=10)
        elif action == "speed":
            res = self.rpc(dev, "Fan.Set", {**p, "speed": int(speed)}, timeout=10)   # Plus/Minus: mehrere Tastendruecke
        elif action in ("up", "down"):
            res = self.rpc(dev, "Fan.Up" if action == "up" else "Fan.Down", p)
        elif action == "light":
            res = self.rpc(dev, "Fan.LightToggle", p)
        elif action in ("light_on", "light_off"):
            res = self.rpc(dev, "Fan.Set", {**p, "light": action == "light_on"})
        elif action == "reverse":
            res = self.rpc(dev, "Fan.Reverse", p)
        else:
            raise RuntimeError(f"Unbekannte Aktion {action}")
        try:
            set_status(dev, comp, self.rpc(dev, "Fan.GetStatus", p), merge=True)
        except Exception:
            pass
        return res

    # ---- Schalten (fuer Oberflaeche, Zeitplaene, Regeln) ----
    def switch(self, dev, on=None, brightness=None, cover=None, pos=None, transition=None, fade=None):
        """transition: Ueberblendzeit in s (Lampen). fade: nur vom sanften Dimmen (engine._fade) – jedes andere
        Schalten beendet ein laufendes Dimmen des Geraets."""
        try:
            import anwesenheit
            anwesenheit.mark_cmd(dev)             # Haus-Abwesenheit: das ist keine Betaetigung von Hand
        except Exception:
            pass
        if fade is None:
            engine.stop_fade(dev)
        elif engine.FADES.get(dev) is not fade:
            return None                           # Dimmen wurde inzwischen abgebrochen
        if fritz.is_fritz(dev):                   # FRITZ!DECT ueber die FRITZ!Box (AHA-HTTP)
            return fritz.switch(dev, on, brightness)
        if elevate.is_elevate(dev):               # Wall Display mit ShellyElevate (eigene MQTT-Topics)
            return elevate.switch(dev, on, brightness)
        if victron.is_victron(dev):
            raise RuntimeError(f"{dev_name(dev)}: Victron per Bluetooth – nur Messwerte")
        if wiz.is_wiz(dev):                       # WiZ lokal per UDP 38899
            return wiz.switch(dev, on, brightness)
        if denon.is_denon(dev):                   # Denon/Marantz-Receiver lokal per HTTP
            return denon.switch(dev, on, brightness)
        if zigbee.is_zb(dev):                     # Zigbee ueber Zigbee2MQTT
            return zigbee.switch(dev, on, brightness, cover, pos, transition)
        if rtl433.is_rtl(dev):
            raise RuntimeError(f"{dev_name(dev)}: Funkfühler – nur Messwerte")
        r = q("SELECT comp, status FROM devices WHERE id=?", (dev,), one=True)
        if not r:
            raise RuntimeError(f"Unbekanntes Gerät {dev}")
        if json.loads(r["status"] or "{}").get("meter_only"):
            raise RuntimeError(f"{dev_name(dev)}: Messfirmware – nicht schaltbar")
        comp = r["comp"] or "switch:0"
        if comp.startswith("smoke:"):
            raise RuntimeError(f"{dev_name(dev)}: Rauchmelder – nicht schaltbar")
        if comp.startswith(METER_COMPS):
            raise RuntimeError(f"{dev_name(dev)}: Messgerät – nicht schaltbar")
        kind, cid = comp.split(":")
        if kind == "cover":                       # Rollladen: an = oeffnen, aus = schliessen
            import coverq
            if not coverq.in_worker():
                coverq.cancel(dev)                # von Hand/direkt: wartende versetzte Fahrt verwerfen
            st = json.loads(r["status"] or "{}")
            if pos is not None:
                res = self.rpc(dev, "Cover.GoToPosition", {"id": int(cid), "pos": max(0, min(100, int(round(float(pos)))))})
            else:
                act = cover or ("open" if on is True else "close" if on is False else
                                "stop" if st.get("state") in ("opening", "closing", "calibrating") else
                                "close" if st.get("last_direction") == "open" else "open")
                res = self.rpc(dev, {"open": "Cover.Open", "close": "Cover.Close", "stop": "Cover.Stop"}[act], {"id": int(cid)})
            try:
                set_status(dev, comp, self.rpc(dev, "Cover.GetStatus", {"id": int(cid)}), merge=True)
            except Exception:
                pass
            return res
        m = {"switch": "Switch", "cct": "CCT", "rgbw": "RGBW", "light": "Light", "climate": "Climate", "fan": "Fan"}.get(kind, "Switch")
        if brightness is not None and kind in ("light", "cct", "rgbw"):
            b = max(0, min(100, int(round(float(brightness)))))
            p = {"id": int(cid), "brightness": b} if b > 0 else {"id": int(cid), "on": False}
            if b > 0:
                p["on"] = True
            if transition and dev not in NO_TRANSITION:
                try:
                    res = self.rpc(dev, f"{m}.Set", {**p, "transition_duration": round(float(transition), 1)})
                except Exception:
                    res = self.rpc(dev, f"{m}.Set", p)      # Geraet kennt transition_duration nicht
                    NO_TRANSITION.add(dev)
            else:
                res = self.rpc(dev, f"{m}.Set", p)
        elif on is None:
            res = self.rpc(dev, f"{m}.Toggle", {"id": int(cid)})
        else:
            res = self.rpc(dev, f"{m}.Set", {"id": int(cid), "on": bool(on)})
        try:
            st = self.rpc(dev, f"{m}.GetStatus", {"id": int(cid)})
            set_status(dev, comp, st, merge=True)
        except Exception:
            pass
        return res


BUS = Bus()
smoke.BUS = BUS
NO_TRANSITION = set()     # Geraete, die Light.Set mit transition_duration abgelehnt haben


# ======================= Geraetezustand =======================
def known(dev):
    return bool(q("SELECT 1 FROM devices WHERE id=?", (dev,), one=True))


def ensure(dev):
    if dev.startswith("pagurus-"):
        rename_legacy(dev)
    q("INSERT OR IGNORE INTO devices(id, first_seen) VALUES(?,?)", (dev, time.time()))


_RENAMED = set()


def rename_legacy(dev):
    """Geraet meldet sich als pagurus-…, ist aber noch als hermit-… bekannt (neu geflasht nach der Umbenennung):
    vorhandenen Eintrag samt Kanaelen, Verlauf, Regeln usw. auf die neue ID umschreiben statt neu anzulegen."""
    base = dev.split("~")[0]
    if base in _RENAMED:
        return
    _RENAMED.add(base)
    if q("SELECT 1 FROM devices WHERE id=?", (base,), one=True):
        return
    olds = ["hermit-" + base[len("pagurus-"):]]
    if base.startswith("pagurus-ht-") and len(base) == len("pagurus-ht-") + 12:
        # Shelly H&T Gen1, vorher mit Original-Firmware per MQTT eingebunden (shellyht-<letzte 6 der MAC>):
        # Name, Raum, Verlauf, Regeln uebernehmen
        olds.append("shellyht-" + base[-6:].upper())
    for old in olds:
        if not q("SELECT 1 FROM devices WHERE id=?", (old,), one=True):
            continue
        n = core.rename_everywhere(old, base)
        history.rename(old, base)
        print(f"Geraet {old} heisst jetzt {base} – {n} Eintraege uebernommen", flush=True)
        return


def seen(dev, online=None):
    """Lebenszeichen bzw. Online-Meldung. Offline wird sofort angezeigt, aber erst nach
    OFFLINE_ALERT_AFTER gemeldet (siehe check_offline) – kurze WLAN-Aussetzer erzeugen keine Meldung."""
    ensure(dev)
    r = q("SELECT online, off_alerted FROM devices WHERE id=?", (dev,), one=True)
    if online is False:
        if r["online"]:
            q("UPDATE devices SET online=0, off_since=?, off_alerted=0 WHERE id=?", (time.time(), dev))
            engine.went_offline(dev)               # Regel-Zeiten, Fertig-Erkennung, Kuehlgeraet: nicht weiterrechnen
            history.on_online(dev, False)
        return
    if not r["online"]:
        q("UPDATE devices SET online=1, last_seen=?, off_since=NULL, off_alerted=0 WHERE id=?", (time.time(), dev))
        history.on_online(dev, True)
        if r["off_alerted"]:                       # nur wenn vorher wirklich „offline“ gemeldet wurde
            alert(dev, "online", f"{dev_name(dev)} ist wieder online")
            engine.on_online(dev, True)
        return
    q("UPDATE devices SET last_seen=? WHERE id=?", (time.time(), dev))


def check_offline():
    """Vom Watchdog aufgerufen: Geraete, die laenger als OFFLINE_ALERT_AFTER weg sind, melden."""
    lim = time.time() - OFFLINE_ALERT_AFTER
    for r in q("SELECT id, hidden, comp, off_since FROM devices WHERE online=0 AND off_alerted=0 "
               "AND off_since IS NOT NULL AND off_since<? AND COALESCE(comp,'') NOT LIKE 'smoke:%'", (lim,)):
        if r["comp"] == "lock:0" and r["off_since"] > time.time() - NUKI_OFFLINE_ALERT_AFTER:
            continue                               # Nuki schlaeft zwischendurch (WLAN-Energiesparen)
        q("UPDATE devices SET off_alerted=1 WHERE id=?", (r["id"],))
        if not r["hidden"]:
            alert(r["id"], "offline", f"{dev_name(r['id'])} ist offline")
        engine.on_online(r["id"], False)


def set_info(dev, d, live=True):
    ensure(dev)
    old = q("SELECT info FROM devices WHERE id=?", (dev,), one=True)
    merged = {**json.loads(old["info"] or "{}"), **{k: v for k, v in d.items() if v is not None}}
    q("""UPDATE devices SET info=?, model=COALESCE(?, model), app=COALESCE(?, app), ver=COALESCE(?, ver),
         mac=COALESCE(?, mac), gen=COALESCE(?, gen), ip=COALESCE(?, ip),
         name=COALESCE(NULLIF(name,''), ?, name) WHERE id=?""",
      (json.dumps(merged), d.get("model"), d.get("app"), d.get("ver"), d.get("mac"), d.get("gen"),
       d.get("ip"), d.get("name"), dev))
    if live:
        seen(dev)
        if "rules_rev" in d or "rules" in d:       # RiffOS ab 1.38: Stand der Regeln im Geraet
            import localrules
            localrules.on_info(dev, merged)


def set_ip(dev, ip):
    """IP merken (auch fuer weitere Kanaele desselben Geraets)."""
    q("UPDATE devices SET ip=? WHERE (id=? OR id LIKE ?) AND COALESCE(ip,'')!=?", (ip, dev, dev + "~%", ip))


def em_fields(comp, raw):
    """em:/emdata: (Feldnamen wie Shelly Pro 3EM) in die Felder der Geraetezeile uebersetzen: Leistung, Strom,
    Spannung fuer Karte, Regeln und Leistungsverlauf; Phasen fuer die Anzeige; aenergy.total = Bezug in Wh."""
    out = {}
    if comp.startswith("emdata:"):
        if raw.get("total_act") is not None:
            out["aenergy"] = {"total": float(raw["total_act"])}
        if raw.get("total_act_ret") is not None:
            out["ret_aenergy"] = {"total": float(raw["total_act_ret"])}
        return out
    out["em"] = True
    if raw.get("total_act_power") is not None:
        out["apower"] = raw["total_act_power"]
    if raw.get("total_current") is not None:
        out["current"] = raw["total_current"]
    phases = []
    for p in "abc":
        if f"{p}_act_power" in raw or f"{p}_voltage" in raw:
            phases.append({"w": raw.get(f"{p}_act_power"), "v": raw.get(f"{p}_voltage"), "a": raw.get(f"{p}_current"),
                           "pf": raw.get(f"{p}_pf")})
    if phases:
        out["phases"] = phases
        volts = [x["v"] for x in phases if isinstance(x.get("v"), (int, float)) and x["v"] > 50]
        out["voltage"] = round(sum(volts) / len(volts), 1) if volts else None
    if raw.get("a_freq") is not None:
        out["freq"] = raw["a_freq"]
    out["em_errors"] = raw.get("errors") or []
    return out


def em_status(dev, comp, d, live=True):
    """Status eines Energiezaehlers (em:0 / emdata:0) – auch Teil-Meldungen (NotifyStatus) werden zusammengefuehrt."""
    ensure(dev)
    r = q("SELECT status, comp FROM devices WHERE id=?", (dev,), one=True)
    old = json.loads(r["status"] or "{}") if r else {}
    key = "emdata_raw" if comp.startswith("emdata:") else "em_raw"
    raw = {**(old.get(key) or {}), **d}
    f = em_fields(comp, raw)
    f[key] = raw
    main = r["comp"] if r and r["comp"] and r["comp"].startswith(MAIN_COMPS) else "em:0"
    set_status(dev, main, f, merge=True, live=live)


def set_status(dev, comp, st, merge=False, live=True):
    ensure(dev)
    r = q("SELECT status, comp, last_total FROM devices WHERE id=?", (dev,), one=True)
    prev = json.loads(r["status"] or "{}")
    old = prev if r["comp"] in (None, comp) else {}
    new = {**old, **st} if merge else st
    if prev.get("em") and not st.get("em"):      # Schuetz (switch:0) und Zaehler (em:0) teilen sich die Zeile
        new = {**{k: prev[k] for k in EM_KEYS if k in prev}, **new}
    q("UPDATE devices SET status=?, comp=? WHERE id=?", (json.dumps(new), comp, dev))
    if not live:
        return                                    # alter Stand vom Broker: nichts verbuchen
    seen(dev)
    now = int(time.time())
    if "apower" in st:
        w = float(st["apower"])
        q("""INSERT INTO power(dev, ts, w, wmax) VALUES(?,?,?,?)
             ON CONFLICT(dev, ts) DO UPDATE SET w=excluded.w, wmax=MAX(COALESCE(wmax, 0), excluded.wmax)""",
          (dev, now // 60 * 60, w, w))
    tot = (st.get("aenergy") or {}).get("total")
    if tot is not None:
        tot = float(tot)
        last = r["last_total"]
        if last is not None and tot > last:
            q("""INSERT INTO energy(dev, day, wh) VALUES(?,?,?)
                 ON CONFLICT(dev, day) DO UPDATE SET wh = wh + excluded.wh""", (dev, today(), tot - last))
            q("""INSERT INTO energy_h(dev, hour, wh) VALUES(?,?,?)
                 ON CONFLICT(dev, hour) DO UPDATE SET wh = wh + excluded.wh""",
              (dev, now_local().strftime("%Y-%m-%d %H"), tot - last))
        q("UPDATE devices SET last_total=? WHERE id=?", (tot, dev))   # kleiner = Zaehler zurueckgesetzt
    history.on_status(dev, comp, st, new)
    try:
        import anwesenheit
        anwesenheit.on_status(dev, comp, new, old)    # Licht/Schalter von Hand = jemand zuhause
    except Exception as e:
        print("Anwesenheit:", e, flush=True)
    engine.on_status(dev, comp, new, old)
    shade.on_status(dev, comp, new, old)
    try:
        import rolloauto
        rolloauto.on_status(dev, comp, new, old)      # Tuer-/Fensterkontakt: Aussperrschutz sofort
    except Exception as e:
        print("Rollo-Automatik:", e, flush=True)
    try:
        import meshcore
        meshcore.on_status(dev, comp, new, old)       # Zustaende ins MeshCore-Funknetz melden (Plugin)
    except Exception as e:
        print("MeshCore:", e, flush=True)


# ======================= Benachrichtigungen (MQTT, WebSocket, HTTP-Abfrage) =======================
# Dasselbe Ereignis kommt bei Geraeten mit WebSocket und MQTT auf beiden Wegen an – das zuerst angekommene zaehlt,
# das zweite wird verworfen (sonst liefe eine Regel auf Tastendruck doppelt).
_dups = OrderedDict()
_evlast = {}
_dlock = threading.Lock()


def _remember(key):
    _dups[key] = time.monotonic()
    while len(_dups) > 3000:
        _dups.popitem(last=False)


def _dup_event(dev, e, via):
    k2 = (dev, e.get("component"), e.get("id"), e.get("event"), e.get("idx"))
    k1 = k2 + (e.get("ts"),)
    now = time.monotonic()
    with _dlock:
        if e.get("ts") is not None and k1 in _dups:
            shellyws.STATS["dups"] += 1
            return True
        last = _evlast.get(k2)
        if last and last[1] != via and now - last[0] < 1.5:
            shellyws.STATS["dups"] += 1           # gleiches Ereignis ueber den anderen Weg (Zeitstempel weicht ab)
            return True
        if e.get("ts") is not None:
            _remember(k1)
        _evlast[k2] = (now, via)
        if len(_evlast) > 3000:
            for k in list(_evlast)[:1000]:
                _evlast.pop(k, None)
    return False


def _dup_status(dev, method, p, via):
    ts = p.get("ts") if isinstance(p, dict) else None
    if ts is None:
        return False
    key = (dev, method, ts, hashlib.md5(json.dumps(p, sort_keys=True, default=str).encode()).hexdigest())
    with _dlock:
        if key in _dups:
            shellyws.STATS["dups"] += 1
            return True
        _remember(key)
    return False


def on_frame(dev, m, p, via="mqtt"):
    """Benachrichtigung eines Gen2-Geraets: per MQTT (<id>/events/rpc), WebSocket (ws, wso) oder HTTP-Abfrage
    (NotifyFullStatus aus Shelly.GetStatus). Dazu interne Meldungen von shellyws (_info, _wifi, _offline)."""
    p = p if isinstance(p, dict) else {}
    if m == "_info":
        d = {k: v for k, v in p.items() if v is not None}
        if d:
            set_info(dev, d)
            for v in channel_rows(dev):
                set_info(v, {k: d.get(k) for k in ("model", "app", "ver", "mac", "gen")})
        return
    if m == "_wifi":
        ip = p.get("ip")
        if ip and (not p.get("weak") or not q("SELECT 1 FROM devices WHERE id=? AND COALESCE(ip,'')!=''", (dev,), one=True)):
            ensure(dev)
            set_ip(dev, ip)
        return
    if m == "_offline":
        if not known(dev) or smoke.is_smoke(dev) or is_ht(dev) or is_gen1_sensor(dev):
            return
        seen(dev, online=False)
        for v in channel_rows(dev):
            seen(v, online=False)
        return
    if m == "NotifyEvent":
        for e in p.get("events", []):
            if isinstance(e, dict) and not _dup_event(dev, e, via):
                on_event(dev, e)
    elif m in ("NotifyStatus", "NotifyFullStatus"):
        if _dup_status(dev, m, p, via):
            return
        smk = any(k.startswith("smoke:") for k in p) or smoke.is_smoke(dev)
        if smk and m == "NotifyFullStatus":
            smoke.full(dev)
        for k, v in p.items():
            if k == "wifi" and isinstance(v, dict) and v.get("sta_ip"):
                set_ip(dev, v["sta_ip"])
            if isinstance(v, dict) and k.startswith(EM_COMPS):
                em_status(dev, k, v)
            elif isinstance(v, dict) and smk and (k.startswith(("smoke:", "devicepower:")) or k == "sys"):
                smoke.status(dev, k, v)
            elif isinstance(v, dict) and k.startswith(MAIN_COMPS):
                set_status(BUS.chan_row(dev, k) if via != "mqtt" else row_id(dev, k), k, v, merge=True)
            elif isinstance(v, dict) and k.startswith(SENSOR_COMPS):
                shade.sensor(dev, k, v)
                if k.startswith("illuminance:"):
                    presence.illuminance(dev, v)
                if is_ht(dev):
                    ht_status(dev, k, v)
            elif isinstance(v, dict) and is_ht(dev) and (k.startswith("devicepower:") or k == "ht"):
                ht_status(dev, k, v)
            elif isinstance(v, dict) and k.startswith("presencezone:"):
                presence.zone(dev, k, v)
            elif isinstance(v, dict) and k.startswith("bthome"):
                blu.status(dev, k, v)
            elif isinstance(v, dict) and k.startswith("tuyable:"):
                if addon_tuya.AVAILABLE:
                    addon_tuya.status(dev, k, v)
            elif isinstance(v, dict) and k.startswith("number:"):
                roomctl.on_number(dev, k, v)
            elif isinstance(v, dict) and k.startswith("input:"):
                history.on_input(dev, k, v)
                heizbad.on_input(dev, k, v)
        seen(dev)


EVENT_TEXT = {
    "overpower": ("overpower", "Überlast – abgeschaltet"),
    "obstruction": ("obstruction", "Rollladen: Hindernis erkannt – angehalten"),
    "calibration_failed": ("calibration", "Rollladen: Kalibrierung fehlgeschlagen (Endlage nicht erkannt)"),
    "overtemperature": ("overtemp", "Übertemperatur – abgeschaltet"),
    "overtemp": ("overtemp", "Übertemperatur – abgeschaltet"),
    "reset": ("reset", "Schutzabschaltung am Gerät zurückgesetzt"),
    "overvoltage": ("overvoltage", "Überspannung"),
}


def on_event(dev, e):
    seen(dev)
    if str(e.get("component", "")).startswith("rules:"):   # Regel im Geraet ausgefuehrt / Aktion fehlgeschlagen
        import localrules
        localrules.on_device_event(dev, e)
        return
    if e.get("event") == "victron" and str(e.get("component", "")).startswith("script:"):
        victron.on_adv(dev, e.get("data") or {})       # Victron-Empfaenger-Script (Bluetooth)
        return
    if e.get("event") == "anwesenheit" and str(e.get("component", "")).startswith("script:"):
        import anwesenheit
        anwesenheit.on_ble(dev, e.get("data") or {})   # Anwesenheit per Bluetooth (Shelly-Script)
        return
    if e.get("component", "").startswith("bthomesensor:"):
        blu.event(dev, e["component"], e.get("event", ""))
        return
    if e.get("component", "").startswith("bthomedevice:"):   # BLU-Taster ab Shelly-Firmware 1.6 (idx = Taste)
        blu.device_event(dev, e)
        return
    comp = e.get("component", "")
    ev = e.get("event", "")
    if comp.startswith("smoke:"):                 # Rauchmelder: Alarm, Ende, Probealarm, stumm
        smoke.event(dev, comp, ev)
        return
    if comp.startswith("input:"):
        cameras.on_input(dev, comp, ev)           # Klingel
    if comp.startswith("input:") and ev in ("single_push", "double_push", "triple_push", "long_push"):
        r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
        if r:                                     # letzte Taste fuer die Karte (Komponente der Zeile bleibt)
            st = json.loads(r["status"] or "{}")
            names = {"single_push": "kurz", "double_push": "doppelt", "triple_push": "dreifach", "long_push": "lang"}
            st.update(button=f"Taste {int(comp.split(':')[1]) + 1} {names[ev]}", button_ts=time.time())
            q("UPDATE devices SET status=? WHERE id=?", (json.dumps(st), dev))
    dev = row_id(dev, comp)
    if ev in EVENT_TEXT:
        kind, text = EVENT_TEXT[ev]
        alert(dev, kind, f"{dev_name(dev)}: {text}")
    engine.on_event(dev, e.get("component", ""), ev)
