# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Shelly Wall Display mit ShellyElevate (github.com/RapierXbox/ShellyElevate) statt der Shelly-Firmware.

Die App verbindet sich selbst mit dem Broker der Cloud (Einstellungen → MQTT: Broker, Port 1883, Benutzer/Passwort
wie in der .env, Home-Assistant-Discovery aus). Topics: shellyelevatev2/<Client-ID>/<topic>.

In der Cloud heisst das Display elevate-<Rest der Client-ID> (shellyelevate-flur → elevate-flur) mit switch:0
(Relais 1); ein zweites Relais (X2/XL) wird wie beim Shelly 2.5 als eigene Zeile <id>~1 gefuehrt.
Temperatur, Feuchte, Helligkeit landen bei den Fuehlern (temperature:0, humidity:0, illuminance:0) und sind damit in
Klima-/Rollladenregeln als Quelle waehlbar.

Ereignisse fuer Regeln (Ausloeser "Ereignis"): Eingang SW input:0 (zweiter: input:1) btn_down/btn_up,
Tasten button:<n> und Ein/Aus-Taste power:0 single_push/double_push/triple_push/long_push, Wischen screen:0 swipe.
"""
import json
import re
import time

from fastapi import APIRouter, HTTPException, Request

from core import dev_name, q

BUS = None
PFX = "shellyelevatev2"
router = APIRouter()

PRESS = {"short": "single_push", "double": "double_push", "triple": "triple_push", "long": "long_push"}
SENS = {"temp": ("temperature:0", "tC"), "hum": ("humidity:0", "rh"), "lux": ("illuminance:0", "lux")}
STATE_KEYS = ("temp", "hum", "lux", "proximity", "bri", "night_mode", "sleeping", "relay_state", "relay_state_1",
              "switch_state", "switch_state_1", "status", "dimmer", "dimmer_bri", "dimmer_power")
DISPLAY_CMD = {"wake": ("wake", "1"), "sleep": ("sleep", "1"), "refresh": ("refresh_webview", "1"),
               "reboot": ("reboot", "1"), "night_on": ("night_mode_set", "ON"), "night_off": ("night_mode_set", "OFF"),
               "update": ("update", "1")}


def is_elevate(dev):
    return str(dev or "").split("~")[0].startswith("elevate-")


def dev_id(cid):
    s = re.sub(r"[^a-z0-9_-]", "-", cid.lower())
    return "elevate-" + (s[len("shellyelevate-"):] if s.startswith("shellyelevate-") and len(s) > 14 else s)


def _cid(dev):
    base = dev.split("~")[0]
    r = q("SELECT info FROM devices WHERE id=?", (base,), one=True)
    cid = json.loads(r["info"] or "{}").get("elevate_id") if r else None
    return cid or "shellyelevate-" + base[len("elevate-"):]


def _num(s):
    try:
        return float(s)
    except ValueError:
        return None


def _base_status(dev, st, live):
    import bus
    bus.set_status(dev, "switch:0", {"elevate": True, **st}, merge=True, live=live)


def on_msg(topic, payload, retained):
    import bus
    import engine
    import shade
    parts = topic.split("/")
    if len(parts) < 3 or parts[0] != PFX or not parts[1]:
        return
    cid, key = parts[1], "/".join(parts[2:])
    dev = dev_id(cid)
    if not payload:
        return
    live = not retained
    s = payload.decode("utf-8", "replace").strip()
    if not bus.known(dev):
        if retained or (key == "status" and s != "online"):
            return                                 # gespeicherte Reste / Last Will eines unbekannten Displays
        bus.ensure(dev)
        q("UPDATE devices SET comp='switch:0', model=COALESCE(model, 'Wall Display (ShellyElevate)'), "
          "app='ShellyElevate', gen=0, info=? WHERE id=?", (json.dumps({"elevate_id": cid}), dev))
        _base_status(dev, {}, live=False)
        if BUS and BUS.connected:
            BUS.c.publish(f"{PFX}/{cid}/update", "1")          # Display soll alle Werte neu senden
    if key == "status":
        on = s == "online"
        bus.seen(dev, online=on)
        for v in bus.channel_rows(dev):
            bus.seen(v, online=on)
        return
    if key == "hello":
        try:
            d = json.loads(s)
        except ValueError:
            return
        q("UPDATE devices SET ver=?, model=? WHERE id=?",
          (str(d.get("version") or ""), f"Wall Display {d.get('modelName') or ''} (ShellyElevate)".replace("  ", " "), dev))
        if live:
            bus.seen(dev)
        return
    if key in SENS:
        comp, f = SENS[key]
        v = _num(s)
        if v is not None:
            shade.sensor(dev, comp, {f: v}, live=live)
            _base_status(dev, {key: v}, live=False)
            if live:
                bus.seen(dev)
        return
    if key in ("relay_state", "relay_state_1"):
        on = s.upper() == "ON"
        comp = "switch:1" if key.endswith("_1") else "switch:0"
        row = bus.BUS.chan_row(dev, comp) if comp != "switch:0" else dev
        bus.set_status(row, comp, {"output": on, "elevate": True}, merge=True, live=live)
        return
    if key in ("switch_state", "switch_state_1"):
        down = s.upper() == "PRESS"
        _base_status(dev, {key: down}, live=False)
        if live:
            bus.seen(dev)
            engine.on_event(dev, "input:0" if key == "switch_state" else "input:1", "btn_down" if down else "btn_up")
        return
    if key.startswith("button/") or key == "power_button":
        if not live:
            return
        try:
            ev = PRESS.get(json.loads(s).get("event_type"), "single_push")
        except (ValueError, AttributeError):
            ev = "single_push"
        if key == "power_button":
            comp, label = "power:0", "Ein/Aus-Taste"
        else:
            n = key.split("/", 1)[1]
            comp, label = (f"button:{n}", f"Taste {int(n) + 1}") if n.isdigit() else ("button:0", "Taste")
        names = {"single_push": "kurz", "double_push": "doppelt", "triple_push": "dreifach", "long_push": "lang"}
        _base_status(dev, {"button": f"{label} {names[ev]}", "button_ts": time.time()}, live=False)
        bus.seen(dev)
        engine.on_event(dev, comp, ev)
        return
    if key == "swipe_event":
        if live:
            bus.seen(dev)
            engine.on_event(dev, "screen:0", "swipe")
        return
    if key in ("bri", "dimmer_bri", "proximity"):
        v = _num(s)
        if v is not None:
            _base_status(dev, {key: v}, live=False)
        return
    if key in ("night_mode", "sleeping", "dimmer"):
        _base_status(dev, {key: s.upper() == "ON"}, live=False)
        if live:
            bus.seen(dev)
        return


def switch(dev, on=None, brightness=None):
    if not BUS or not BUS.connected:
        raise RuntimeError("Keine Verbindung zum MQTT-Broker")
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        raise RuntimeError(f"Unbekanntes Gerät {dev}")
    if on is None:
        on = not json.loads(r["status"] or "{}").get("output")
    t = "relay_command_1" if dev.endswith("~1") else "relay_command"
    BUS.c.publish(f"{PFX}/{_cid(dev)}/{t}", "ON" if on else "OFF", qos=1)
    return {"was_on": not on}


def display(dev, action, value=None):
    if not BUS or not BUS.connected:
        raise RuntimeError("Keine Verbindung zum MQTT-Broker")
    if action == "bri":
        v = max(0, min(255, int(float(value))))
        BUS.c.publish(f"{PFX}/{_cid(dev)}/bri_set", str(v), qos=1)
        return {"bri": v}
    if action not in DISPLAY_CMD:
        raise ValueError("Unbekannte Aktion")
    t, p = DISPLAY_CMD[action]
    BUS.c.publish(f"{PFX}/{_cid(dev)}/{t}", p, qos=1)
    return {"sent": action}


def forget(dev):
    """Retained Nachrichten eines geloeschten Displays beim Broker entfernen."""
    if not BUS or not BUS.connected:
        return 0
    cid = _cid(dev)
    for k in STATE_KEYS:
        BUS.c.publish(f"{PFX}/{cid}/{k}", b"", retain=True)
    return len(STATE_KEYS)


@router.post("/api/elevate/{dev}/display")
async def display_api(dev: str, request: Request):
    """wake | sleep | refresh | reboot | night_on | night_off | update | bri (value 0–255)"""
    if {"viewer": 0, "user": 1, "admin": 2}.get(request.state.user["role"], -1) < 1:
        raise HTTPException(403, "Keine Berechtigung")
    if not is_elevate(dev) or not q("SELECT 1 FROM devices WHERE id=?", (dev.split("~")[0],), one=True):
        raise HTTPException(404, "Kein ShellyElevate-Display")
    d = await request.json()
    try:
        return display(dev.split("~")[0], d.get("action"), d.get("value"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, f"{dev_name(dev)}: {e}")


def start(bus_obj):
    global BUS
    BUS = bus_obj
