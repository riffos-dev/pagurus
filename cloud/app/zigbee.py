# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Add-on Zigbee: Zigbee-Geraete ueber Zigbee2MQTT – lokal, ohne Hersteller-Hub und ohne Cloud.

Zigbee2MQTT (Container pagurus-zigbee, docker-compose.zigbee.yml) haengt am Broker der Cloud und spricht mit dem
Funk-Koordinator (USB-Stick oder Netz-Koordinator wie SLZB-06). Die Cloud liest dessen MQTT-Schnittstelle
(Grundthema ZIGBEE_TOPIC, Standard zigbee2mqtt):
  bridge/state      online/offline (retained)
  bridge/info       Version, Koordinator, Kanal, Anlernen an/aus (retained)
  bridge/devices    alle Geraete mit Faehigkeiten ("exposes", retained)
  bridge/event      device_joined / device_interview / device_leave
  bridge/request/…  Anlernen (permit_join), Entfernen, Neustart – Antwort unter bridge/response/… (transaction)
  <name>            Zustand eines Geraets (JSON), <name>/availability online/offline, Befehle an <name>/set
Jedes Zigbee-Geraet wird eine Cloud-Zeile zb-<IEEE ohne 0x>, die Art ergibt sich aus den exposes:
  Rollo (cover)        cover:0      auf/zu/stopp/Position – Rubrik Rollos, Beschattung, Matter
  Licht (light)        light:0 / cct:0 / rgbw:0 – an/aus, Helligkeit, Weisston, Farbe, sanftes Dimmen, Matter
  Thermostat (climate) thermostat:0 – Soll/Ist, an/aus (system_mode)
  Schalter (switch)    switch:0 (+ weitere Kanaele als <id>~1 …) – mit Leistung/Energie, wenn das Geraet misst
  sonst                sensor:0     Temperatur, Feuchte, Helligkeit, Kontakt, Bewegung, Wasser, Rauch, Batterie …
Taster (action) und Fuehler-Wechsel loesen Regel-Ereignisse aus (Ausloeser „Ereignis“): die Aktion wie in
Zigbee2MQTT (single, double, hold, on, off, brightness_move_up …), open/closed, motion/no_motion, leak/dry,
smoke/smoke_off. Schalten laeuft ueber Bus.switch wie bei Shellys – Oberflaeche, Zeitplaene, Regeln, Szenen,
Wandtafel und Matter-Bridge brauchen keinen Sonderweg.
Abschaltbar wie ein Add-on: ZIGBEE=1 in der .env schaltet es ein (Standard aus).
"""
import colorsys
import json
import os
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import OFFLINE_ALERT_AFTER, alert, dev_name, q, set_setting, setting

ENABLED = os.environ.get("ZIGBEE", "0").strip().lower() in ("1", "true", "yes", "on", "an")
TOPIC = (os.environ.get("ZIGBEE_TOPIC") or "zigbee2mqtt").strip().strip("/") or "zigbee2mqtt"
WEB_PORT = (os.environ.get("ZIGBEE_WEB_PORT") or "8091").strip()
router = APIRouter()
BUS = None

BRIDGE = {"state": None, "since": 0, "alerted": False, "info": {}, "seen": False}
DEVS = {}                   # ieee -> {"name", "def", "spec", "type", "power", "supported", "interview", "disabled"}
NAMES = {}                  # friendly_name -> ieee
AVAIL = {}                  # ieee -> True/False (availability von Zigbee2MQTT)
LAST = {}                   # ieee -> letzter Zustand (Zigbee2MQTT-Felder, zusammengefuehrt)
_echo = {}                  # ieee -> Event: Zustand nach einem Befehl angekommen
_ROWS = {}                  # ieee -> (Geraetedaten, dev): Zeile schon angelegt/aktuell
_wait = {}                  # transaction -> (Event, [Antwort])
_lock = threading.RLock()

MAIN_TYPES = ("cover", "light", "climate", "switch")
# Zigbee2MQTT-Feld -> (Feld in der Cloud-Zeile, Art)
SENSORS = {
    "temperature": ("temperature", "temp"), "humidity": ("humidity", "hum"),
    "illuminance": ("lux", "lux"), "illuminance_lux": ("lux", "lux"),
    "pressure": ("pressure", "num"), "co2": ("co2", "num"), "voc": ("voc", "num"), "pm25": ("pm25", "num"),
    "battery": ("battery", "num"), "linkquality": ("lqi", "num"),
    "battery_low": ("battery_low", "bin"), "contact": ("contact", "bin"), "occupancy": ("motion", "bin"),
    "presence": ("motion", "bin"), "water_leak": ("moisture", "bin"), "smoke": ("smoke", "bin"),
    "gas": ("gas", "bin"), "carbon_monoxide": ("co_alarm", "bin"), "tamper": ("tamper", "bin"),
    "vibration": ("vibration", "bin"), "window_open": ("window_open", "bin"),
}
# Ereignisse fuer Regeln beim Wechsel (aktiv, inaktiv); None = kein Ereignis
BIN_EVENTS = {"contact": ("open", "closed"), "motion": ("motion", "no_motion"), "moisture": ("leak", "dry"),
              "smoke": ("smoke", "smoke_off"), "gas": ("gas", "gas_clear"), "co_alarm": ("co", "co_clear"),
              "vibration": ("vibration", None), "tamper": ("tamper", None)}
ALARMS = {"moisture": "Wasser erkannt", "smoke": "Rauch erkannt", "gas": "Gas erkannt", "co_alarm": "Kohlenmonoxid erkannt"}
EVENT_HELP = ["open", "closed", "motion", "no_motion", "leak", "dry", "smoke", "smoke_off"]
BAT_LOW, BAT_OK = 10, 25


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def cfg():
    c = setting("zigbee") or {}
    c.setdefault("ignore", [])                 # IEEE geloeschter Geraete: nicht wieder anlegen
    return c


def dev_id(ieee):
    return "zb-" + str(ieee).lower().replace("0x", "", 1)


def ieee_of(dev):
    return "0x" + str(dev).split("~")[0][len("zb-"):]


def is_zb(dev):
    return str(dev or "").split("~")[0].startswith("zb-")


def bridge_online():
    return BRIDGE["state"] == "online"


# ======================= Faehigkeiten (exposes) =======================
def _feat(e):
    return {f.get("name"): f for f in e.get("features") or []}


def _settable(f):
    return bool(f) and int(f.get("access") or 0) & 2


def parse(definition):
    """exposes einer Zigbee2MQTT-Definition -> was die Cloud damit macht (Art, Eigenschaften, Wertebereiche)."""
    spec = {"comp": "sensor:0", "switches": [], "light": None, "cover": None, "climate": None, "actions": [],
            "bins": {}, "fields": [], "power": {}, "extra": {}}
    for e in (definition or {}).get("exposes") or []:
        t = e.get("type")
        ep = e.get("endpoint")
        if t in MAIN_TYPES:
            fs = _feat(e)
            st = fs.get("state")
            if t == "switch":
                # nur echte Schaltausgaenge (state / state_<endpoint>), keine Einstellungs-Schalter wie window_detection
                if st and _settable(st) and st.get("property") in ("state", f"state_{ep}"):
                    spec["switches"].append({"ep": ep, "prop": st["property"], "on": st.get("value_on", "ON"),
                                             "off": st.get("value_off", "OFF")})
            elif t == "light" and not spec["light"] and st:
                bri, ct = fs.get("brightness"), fs.get("color_temp")
                spec["light"] = {
                    "ep": ep, "prop": st["property"], "on": st.get("value_on", "ON"), "off": st.get("value_off", "OFF"),
                    "bri": bri.get("property") if bri else None, "bmax": float((bri or {}).get("value_max") or 254),
                    "ct": ct.get("property") if ct else None,
                    "mmin": int((ct or {}).get("value_min") or 153), "mmax": int((ct or {}).get("value_max") or 500),
                    "color": "color_xy" in fs or "color_hs" in fs}
            elif t == "cover" and not spec["cover"]:
                pos, tilt = fs.get("position"), fs.get("tilt")
                spec["cover"] = {"ep": ep, "state": (st or {}).get("property") or "state",
                                 "pos": pos.get("property") if pos and _settable(pos) else None,
                                 "posread": (pos or {}).get("property"),
                                 "tilt": tilt.get("property") if tilt else None}
            elif t == "climate" and not spec["climate"]:
                sp = fs.get("occupied_heating_setpoint") or fs.get("current_heating_setpoint")
                mode, pre = fs.get("system_mode"), fs.get("preset")
                spec["climate"] = {
                    "sp": sp.get("property") if sp else None, "min": (sp or {}).get("value_min", 5),
                    "max": (sp or {}).get("value_max", 30), "step": (sp or {}).get("value_step", 0.5),
                    "temp": (fs.get("local_temperature") or {}).get("property"),
                    "mode": mode.get("property") if mode and _settable(mode) else None,
                    "modes": list((mode or {}).get("values") or []),
                    "run": (fs.get("running_state") or {}).get("property"),
                    "preset": pre.get("property") if pre and _settable(pre) else None,
                    "presets": list((pre or {}).get("values") or [])}
            continue
        prop = e.get("property") or e.get("name")
        if not prop:
            continue
        if prop == "action" and t == "enum":
            spec["actions"] = [str(v) for v in e.get("values") or []]
        elif prop in SENSORS:
            if prop == "temperature" and e.get("unit") not in (None, "°C"):
                continue
            spec["fields"].append(prop)
            if t == "binary":
                spec["bins"][prop] = e.get("value_on", True)
        elif prop in ("power", "energy", "voltage", "current"):
            unit = e.get("unit")
            if (prop, unit) in (("power", "W"), ("energy", "kWh"), ("voltage", "V"), ("current", "A")):
                spec["power"][prop] = unit
        elif prop in ("comfort_temperature", "eco_temperature", "motor_state", "moving"):
            spec["extra"][prop] = True
    if spec["cover"]:
        spec["comp"] = "cover:0"
    elif spec["light"]:
        lt = spec["light"]
        spec["comp"] = "rgbw:0" if lt["color"] else "cct:0" if lt["ct"] else "light:0" if lt["bri"] else "switch:0"
    elif spec["climate"]:
        spec["comp"] = "thermostat:0"
    elif spec["switches"]:
        spec["comp"] = "switch:0"
    return spec


def kind_label(spec):
    c = spec["comp"]
    if c == "cover:0":
        return "Rollo"
    if c in ("rgbw:0", "cct:0", "light:0") or spec["light"]:
        return {"rgbw:0": "Farblampe", "cct:0": "Weißton-Lampe"}.get(c, "Lampe")
    if c == "thermostat:0":
        return "Heizkörperthermostat"
    if c == "switch:0":
        n = len(spec["switches"])
        return ("Steckdose/Schalter" + (" mit Messung" if spec["power"].get("power") else "")) if n <= 1 else f"Schalter ({n} Kanäle)"
    if spec["actions"]:
        return "Taster/Fernbedienung"
    f = set(spec["fields"])
    for k, v in (("smoke", "Rauchmelder"), ("water_leak", "Wassermelder"), ("contact", "Tür-/Fensterkontakt"),
                 ("occupancy", "Bewegungsmelder"), ("presence", "Präsenzmelder"), ("temperature", "Fühler")):
        if k in f:
            return v
    return "Zigbee-Gerät"


# ======================= Farbe =======================
def _xy_rgb(x, y):
    try:
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        return None
    if y <= 0:
        return None
    X, Y, Z = x / y, 1.0, (1.0 - x - y) / y
    r = X * 1.656492 - Y * 0.354851 - Z * 0.255038
    g = -X * 0.707196 + Y * 1.655397 + Z * 0.036152
    b = X * 0.051713 - Y * 0.121364 + Z * 1.011530

    def gc(v):
        v = max(0.0, v)
        return 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
    r, g, b = gc(r), gc(g), gc(b)
    m = max(r, g, b, 1e-6)
    return [int(round(min(1.0, v / m) * 255)) for v in (r, g, b)]


def _hs_rgb(h, s):
    try:
        r, g, b = colorsys.hsv_to_rgb(float(h) % 360 / 360.0, max(0.0, min(100.0, float(s))) / 100.0, 1.0)
    except (TypeError, ValueError):
        return None
    return [int(round(v * 255)) for v in (r, g, b)]


# ======================= Zustand =======================
def _onval(sw, v):
    return v == sw["on"] or (isinstance(v, str) and isinstance(sw["on"], str) and v.upper() == sw["on"].upper())


def build(spec, s, ieee=None):
    """Zustand von Zigbee2MQTT (zusammengefuehrt) -> (Status der Hauptzeile, {Kanal: Status})."""
    st, chans = {}, {}
    zb = {"ieee": ieee, "events": list(dict.fromkeys(spec["actions"]))}
    lt, cv, cl = spec["light"], spec["cover"], spec["climate"]
    if cv and any(k in s for k in (cv.get("posread"), cv["state"], "motor_state", "moving") if k):
        pos = s.get(cv["posread"]) if cv.get("posread") else None
        mv = str(s.get("motor_state") or s.get("moving") or "").lower()
        if mv in ("opening", "up"):
            state = "opening"
        elif mv in ("closing", "down"):
            state = "closing"
        elif isinstance(pos, (int, float)):
            state = "open" if pos >= 100 else "closed" if pos <= 0 else "stopped"
        else:
            state = {"OPEN": "open", "CLOSE": "closed", "CLOSED": "closed", "STOP": "stopped"}.get(
                str(s.get(cv["state"]) or "").upper(), "stopped")
        st.update(state=state, pos_control=bool(cv["pos"]))
        if isinstance(pos, (int, float)):
            st["current_pos"] = int(round(pos))
        if state in ("opening", "closing"):
            st["last_direction"] = "open" if state == "opening" else "close"
        if cv.get("tilt") and s.get(cv["tilt"]) is not None:
            st["tilt"] = s.get(cv["tilt"])
    elif cv:
        pass
    elif lt:
        if lt["prop"] in s:
            st["output"] = _onval(lt, s.get(lt["prop"]))
        if lt["bri"] and isinstance(s.get(lt["bri"]), (int, float)):
            st["brightness"] = max(1, min(100, int(round(float(s[lt["bri"]]) * 100 / (lt["bmax"] or 254)))))
        mode = s.get("color_mode")
        if lt["ct"]:
            m = s.get(lt["ct"])
            st["ct"] = int(round(1e6 / m)) if isinstance(m, (int, float)) and m > 0 and mode in (None, "color_temp") else None
            zb["ct"] = [int(round(1e6 / lt["mmax"])), int(round(1e6 / lt["mmin"]))]
        if lt["color"]:
            c = s.get("color") or {}
            rgb = None
            if mode in ("xy", None) and "x" in c:
                rgb = _xy_rgb(c.get("x"), c.get("y"))
            elif mode == "hs" and "hue" in c:
                rgb = _hs_rgb(c.get("hue"), c.get("saturation", 100))
            st["rgb"] = rgb if mode != "color_temp" else None
            zb["color"] = True
    elif cl:
        mode = s.get(cl["mode"]) if cl["mode"] else None
        if mode is not None:
            st["output"] = str(mode).lower() != "off"
        elif not cl["mode"]:
            st["output"] = True                  # Thermostat ohne Betriebsart: immer an
        if cl["sp"] and s.get(cl["sp"]) is not None:
            st["target_C"] = s.get(cl["sp"])
        if cl["temp"] and s.get(cl["temp"]) is not None:
            st["current_C"] = s.get(cl["temp"])
        if cl["run"]:
            st["heating"] = str(s.get(cl["run"]) or "").lower() == "heat"
        for k, f in (("comfort_temperature", "comfort_C"), ("eco_temperature", "eco_C")):
            if s.get(k) is not None:
                st[f] = s[k]
        if cl["preset"]:
            st["preset"] = s.get(cl["preset"])
            st["boost"] = str(s.get(cl["preset"]) or "") == "boost"
        zb.update(sp=[cl["min"], cl["max"]], boost="boost" in cl["presets"], mode=bool(cl["mode"]))
    elif spec["switches"]:
        for i, sw in enumerate(spec["switches"]):
            if sw["prop"] in s:
                (st if i == 0 else chans.setdefault(i, {}))["output"] = _onval(sw, s.get(sw["prop"]))
    for prop in spec["fields"]:
        if prop not in s or s[prop] is None:
            continue
        field, kind = SENSORS[prop]
        v = s[prop]
        if kind == "temp":
            st[field] = {"tC": v}
        elif kind == "hum":
            st[field] = {"rh": v}
        elif kind == "bin":
            st[field] = v == spec["bins"].get(prop, True)
        else:
            st[field] = v
    pw = spec["power"]
    if "power" in pw and isinstance(s.get("power"), (int, float)):
        st["apower"] = round(float(s["power"]), 1)
    if "energy" in pw and isinstance(s.get("energy"), (int, float)):
        st["aenergy"] = {"total": round(float(s["energy"]) * 1000, 1)}
    if "voltage" in pw and isinstance(s.get("voltage"), (int, float)):
        st["voltage"] = s["voltage"]
    if "current" in pw and isinstance(s.get("current"), (int, float)):
        st["current"] = s["current"]
    if isinstance(s.get("linkquality"), (int, float)):     # Empfang (LQI 0–255), legt Zigbee2MQTT selbst dazu
        st["lqi"] = s["linkquality"]
    upd = s.get("update")
    if isinstance(upd, dict):
        st["zb_update"] = upd.get("state") == "available"
    st["zb"] = zb
    return st, chans


def _name_for(d):
    df = d.get("def") or {}
    fn = d.get("name") or ""
    if fn and not fn.lower().startswith("0x"):
        return fn
    model = " ".join(x for x in (df.get("vendor"), df.get("model")) if x)
    return f"{model or 'Zigbee'} {str(d.get('ieee', ''))[-4:].upper()}".strip()


def _row(ieee, d):
    """Geraetezeile anlegen bzw. Grunddaten nachziehen. Liefert dev oder None (geloescht/ignoriert/kein Geraet)."""
    import bus
    if ieee in cfg()["ignore"] or d.get("type") == "Coordinator" or d.get("disabled"):
        return None
    if not d.get("def") or d.get("interview") not in (None, "SUCCESSFUL"):
        return None
    hit = _ROWS.get(ieee)
    if hit and hit[0] is d:
        return hit[1]                               # schon angelegt (Zustandsmeldungen kommen oft)
    dev = dev_id(ieee)
    spec = d["spec"]
    df = d["def"]
    if not bus.known(dev):
        bus.ensure(dev)
        q("UPDATE devices SET comp=?, app='Zigbee', gen=0, name=COALESCE(NULLIF(name,''), ?) WHERE id=?",
          (spec["comp"], _name_for({**d, "ieee": ieee}), dev))
    info = {"zigbee": {"vendor": df.get("vendor"), "model": df.get("model"), "description": df.get("description"),
                       "type": d.get("type"), "power_source": d.get("power"), "ieee": ieee}}
    q("UPDATE devices SET model=?, ver=?, mac=?, info=?, comp=CASE WHEN comp IS NULL OR comp='' THEN ? ELSE comp END "
      "WHERE id=?", (" ".join(x for x in (df.get("vendor"), df.get("model")) if x) or "Zigbee",
                     d.get("build") or None, ieee, json.dumps(info), spec["comp"], dev))
    for i in range(1, len(spec["switches"])):
        row = bus.BUS.chan_row(dev, f"switch:{i}")
        q("UPDATE devices SET comp=? WHERE id=? AND COALESCE(comp,'')=''", (f"switch:{i}", row))
    _ROWS[ieee] = (d, dev)
    return dev


def _rows(dev):
    import bus
    return [dev] + bus.channel_rows(dev)


def _apply_online(ieee):
    """online = Zigbee2MQTT laeuft und meldet das Geraet nicht als offline."""
    import bus
    dev = dev_id(ieee)
    if not bus.known(dev):
        return
    on = bridge_online() and AVAIL.get(ieee, True)
    for r in _rows(dev):
        bus.seen(r, online=True if on else False)


def _state(ieee, payload, live=True):
    import bus
    import engine
    import shade
    d = DEVS.get(ieee)
    if not d or not isinstance(payload, dict):
        return
    dev = _row(ieee, d)
    if not dev:
        return
    prev = LAST.get(ieee) or {}
    cur = {**prev, **{k: v for k, v in payload.items() if k != "action"}}
    LAST[ieee] = cur
    spec = d["spec"]
    st, chans = build(spec, {**cur, **({"action": payload["action"]} if "action" in payload else {})}, ieee)
    old_r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    old = json.loads(old_r["status"] or "{}") if old_r else {}
    act = payload.get("action")
    if live and act not in (None, ""):
        st.update(button=str(act), button_ts=time.time())
    if live:
        b = st.get("battery")
        low = st.get("battery_low") is True or (isinstance(b, (int, float)) and b <= BAT_LOW)
        if low and not old.get("bat_alerted"):
            alert(dev, "battery", f"{dev_name(dev)}: Batterie fast leer" + (f" ({b:.0f} %)" if isinstance(b, (int, float)) else ""))
            st["bat_alerted"] = True
        elif old.get("bat_alerted") and not low and (b >= BAT_OK if isinstance(b, (int, float))
                                                     else st.get("battery_low") is False):
            st["bat_alerted"] = False
    bus.set_status(dev, spec["comp"], st, merge=True, live=live)
    for i, cst in chans.items():
        bus.set_status(f"{dev}~{i}", f"switch:{i}", cst, merge=True, live=live)
    if not live:
        return
    for field, kind in (("temperature", "temperature:0"), ("humidity", "humidity:0"), ("lux", "illuminance:0")):
        v = st.get(field)
        if v is not None:
            shade.sensor(dev, kind, v if isinstance(v, dict) else {"lux": v})
    for field, (ev_on, ev_off) in BIN_EVENTS.items():
        if field not in st or old.get(field) == st[field]:
            continue
        # Erster Wert nach dem Start ist kein Wechsel – ausser ein Alarm steht an (Rauch/Wasser/Gas/CO).
        if old.get(field) is None and not (st[field] and field in ALARMS):
            continue
        ev = ev_on if st[field] else ev_off
        if ev:
            engine.on_event(dev, f"{field}:0", ev)
        name = dev_name(dev)
        if field == "smoke":                    # wie Shelly-Rauchmelder: Push „Rauchalarm“ + Regel-Ausloeser
            alert(dev, "smoke", f"🔥 Rauchalarm: {name}{_where(dev)}" if st[field]
                  else f"Rauchalarm vorbei: {name}{_where(dev)}", prio=5 if st[field] else 4)
            engine.on_smoke(dev, "alarm" if st[field] else "clear",
                            f"Rauch: {name}" if st[field] else f"Rauchalarm vorbei: {name}")
        elif field in ("gas", "co_alarm") and st[field]:
            # Gas/CO laufen unter der Push-Art Rauchalarm (gleiche Empfaenger, auch in der Ruhezeit).
            # Wasser (moisture) meldet notify.on_status selbst als „Wasseralarm“.
            alert(dev, "smoke", f"🚨 {ALARMS[field]}: {name}{_where(dev)}", prio=5,
                  title="Gasalarm" if field == "gas" else "CO-Alarm")
    if act not in (None, ""):
        engine.on_event(dev, "button:0", str(act))
    e = _echo.get(ieee)
    if e:
        e.set()


def _where(dev):
    r = q("SELECT room FROM devices WHERE id=?", (dev,), one=True)
    return f" ({r['room']})" if r and r["room"] else ""

# ======================= MQTT =======================
def subscriptions():
    return [(f"{TOPIC}/#", 0)] if ENABLED else []


def _bridge_state(state, live):
    was = BRIDGE["state"]
    BRIDGE["state"] = state
    BRIDGE["seen"] = True
    if state != was:
        BRIDGE["since"] = time.time()
        if state == "online":
            if BRIDGE["alerted"]:
                alert("zigbee", "online", "Zigbee2MQTT ist wieder online")
            BRIDGE["alerted"] = False
        for ieee in list(DEVS):
            _apply_online(ieee)


def _devices(lst):
    seen = set()
    for x in lst if isinstance(lst, list) else []:
        ieee = str(x.get("ieee_address") or "").lower()
        if not ieee:
            continue
        seen.add(ieee)
        df = x.get("definition")
        d = {"ieee": ieee, "name": x.get("friendly_name") or ieee, "def": df, "spec": parse(df),
             "type": x.get("type"), "power": x.get("power_source"), "supported": bool(x.get("supported")),
             "interview": x.get("interview_state") or ("SUCCESSFUL" if x.get("interview_completed") else None),
             "disabled": bool(x.get("disabled")), "build": x.get("software_build_id"), "model_id": x.get("model_id"),
             "manufacturer": x.get("manufacturer")}
        with _lock:
            old = DEVS.get(ieee)
            if old and old["name"] != d["name"]:
                NAMES.pop(old["name"], None)
            DEVS[ieee] = d
            NAMES[d["name"]] = ieee
        if _row(ieee, d):
            _state(ieee, {}, live=False)            # Faehigkeiten (Farbe, Weisston, Tasten) gleich in die Zeile
            _apply_online(ieee)
    with _lock:
        for ieee in [i for i in DEVS if i not in seen]:      # aus dem Zigbee-Netz entfernt
            NAMES.pop(DEVS[ieee]["name"], None)
            DEVS.pop(ieee, None)
            AVAIL[ieee] = False
            _apply_online(ieee)


def _event(d):
    t, data = d.get("type"), d.get("data") or {}
    ieee = str(data.get("ieee_address") or "").lower()
    if t == "device_interview" and data.get("status") == "successful" and ieee:
        df = data.get("definition") or {}
        c = cfg()
        if ieee in c["ignore"]:                     # neu angelernt: wieder aufnehmen
            c["ignore"] = [i for i in c["ignore"] if i != ieee]
            set_setting("zigbee", c)
        what = " ".join(x for x in (df.get("vendor"), df.get("model")) if x) or "unbekanntes Gerät"
        alert(dev_id(ieee), "adopt", f"Zigbee-Gerät angelernt: {what}" +
              (f" – {df['description']}" if df.get("description") else "") +
              ("" if data.get("supported", True) else " (von Zigbee2MQTT nicht unterstützt)"))
    elif t == "device_interview" and data.get("status") == "failed" and ieee:
        alert(dev_id(ieee), "info", f"Zigbee-Gerät {data.get('friendly_name') or ieee}: Anlernen fehlgeschlagen – "
              "Gerät nah an den Koordinator bringen und erneut anlernen", push=False)
    elif t == "device_leave" and ieee:
        AVAIL[ieee] = False
        _apply_online(ieee)


def on_msg(topic, payload, retained=False):
    rest = topic[len(TOPIC) + 1:]
    if rest.startswith("bridge/"):
        sub = rest[7:]
        if sub in ("logging", "definitions", "extensions", "converters", "groups", "health") or not payload:
            return
        try:
            d = json.loads(payload)
        except ValueError:
            d = payload.decode(errors="replace").strip()
        if sub == "state":
            _bridge_state(d.get("state") if isinstance(d, dict) else str(d), not retained)
        elif sub == "info" and isinstance(d, dict):
            BRIDGE["info"] = d
        elif sub == "devices":
            _devices(d)
        elif sub == "event" and isinstance(d, dict) and not retained:
            _event(d)
        elif sub.startswith("response/") and isinstance(d, dict):
            w = _wait.get(str(d.get("transaction")))
            if w:
                w[1].append(d)
                w[0].set()
        return
    if not payload:
        return
    if rest.endswith("/availability"):
        ieee = NAMES.get(rest[:-len("/availability")])
        if not ieee:
            return
        try:
            d = json.loads(payload)
            on = (d.get("state") if isinstance(d, dict) else str(d)) == "online"
        except ValueError:
            on = payload.decode(errors="replace").strip() == "online"
        AVAIL[ieee] = on
        _apply_online(ieee)
        return
    ieee = NAMES.get(rest)
    if not ieee:
        return                                      # /set, /get, Gruppen, unbekannte Namen
    try:
        d = json.loads(payload)
    except ValueError:
        return
    _state(ieee, d, live=not retained)


# ======================= Befehle =======================
def bridge_request(path, payload=None, timeout=10):
    """bridge/request/<path> mit transaction senden und auf bridge/response/<path> warten."""
    if not ENABLED:
        raise RuntimeError("Zigbee ist abgeschaltet (ZIGBEE=0 in der .env)")
    if not BUS or not BUS.connected:
        raise RuntimeError("Keine Verbindung zum MQTT-Broker")
    if not bridge_online():
        raise RuntimeError("Zigbee2MQTT ist nicht verbunden")
    tid = secrets.token_hex(6)
    ev, box = threading.Event(), []
    _wait[tid] = (ev, box)
    try:
        BUS.c.publish(f"{TOPIC}/bridge/request/{path}", json.dumps({**(payload or {}), "transaction": tid}).encode())
        if not ev.wait(timeout):
            raise TimeoutError("Zigbee2MQTT antwortet nicht")
        r = box[0]
        if r.get("status") != "ok":
            raise RuntimeError(r.get("error") or "Fehler")
        return r.get("data")
    finally:
        _wait.pop(tid, None)


def _dev(dev):
    ieee = ieee_of(dev)
    d = DEVS.get(ieee)
    if not ENABLED:
        raise RuntimeError("Zigbee ist abgeschaltet (ZIGBEE=0 in der .env)")
    if not d:
        raise RuntimeError(f"{dev_name(dev)}: nicht (mehr) im Zigbee-Netz" if bridge_online() else
                           "Zigbee2MQTT ist nicht verbunden")
    ch = int(dev.split("~")[1]) if "~" in dev else 0
    return ieee, d, ch


def send(dev, payload, wait=3.0):
    """Befehl an <name>/set; kurz auf den neuen Zustand warten (Zigbee2MQTT meldet ihn nach dem Befehl)."""
    ieee, d, _ = _dev(dev)
    if not bridge_online():
        raise RuntimeError("Zigbee2MQTT ist nicht verbunden")
    if AVAIL.get(ieee) is False:
        raise RuntimeError(f"{dev_name(dev)} ist offline (Zigbee)")
    if not BUS or not BUS.connected:
        raise RuntimeError("Keine Verbindung zum MQTT-Broker")
    ev = _echo[ieee] = threading.Event()
    BUS.c.publish(f"{TOPIC}/{d['name']}/set", json.dumps(payload).encode())
    ok = ev.wait(wait) if wait else False
    if _echo.get(ieee) is ev:
        _echo.pop(ieee, None)
    return {"ok": True, "confirmed": ok}


def switch(dev, on=None, brightness=None, cover=None, pos=None, transition=None):
    """Fuer Bus.switch: an/aus/umschalten, Helligkeit (0 = aus), Rollo auf/zu/stopp/Position, Thermostat an/aus."""
    ieee, d, ch = _dev(dev)
    spec = d["spec"]
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    st = json.loads(r["status"] or "{}") if r else {}
    cv, lt, cl = spec["cover"], spec["light"], spec["climate"]
    if cv:
        if pos is not None:
            if not cv["pos"]:
                raise RuntimeError(f"{dev_name(dev)}: Rollo ohne Positionsangabe")
            return send(dev, {cv["pos"]: max(0, min(100, int(round(float(pos)))))})
        act = cover or ("open" if on is True else "close" if on is False else
                        "stop" if st.get("state") in ("opening", "closing") else
                        "close" if st.get("last_direction") == "open" or st.get("state") == "open" else "open")
        res = send(dev, {cv["state"]: {"open": "OPEN", "close": "CLOSE", "stop": "STOP"}[act]})
        if act != "stop":
            import bus
            bus.set_status(dev, spec["comp"], {"last_direction": act}, merge=True)
        return res
    if cover is not None:
        raise RuntimeError(f"{dev_name(dev)} ist kein Rollo")
    if lt:
        p = {}
        if brightness is not None and lt["bri"]:
            b = int(round(float(brightness)))
            if b <= 0:
                p[lt["prop"]] = lt["off"]
            else:
                p[lt["prop"]] = lt["on"]
                p[lt["bri"]] = max(1, min(int(lt["bmax"]), int(round(min(100, b) * lt["bmax"] / 100))))
        else:
            want = (not st.get("output")) if on is None else bool(on)
            p[lt["prop"]] = lt["on"] if want else lt["off"]
        if transition:
            p["transition"] = round(float(transition), 1)
        return send(dev, p)
    if cl:
        want = (not st.get("output")) if on is None else bool(on)
        if not cl["mode"]:
            raise RuntimeError(f"{dev_name(dev)}: Thermostat ohne An/Aus – Solltemperatur einstellen")
        modes = cl["modes"] or ["heat", "off"]
        if want:
            m = next((x for x in ("heat", "auto", "on") if x in modes), modes[0])
        else:
            if "off" not in modes:
                raise RuntimeError(f"{dev_name(dev)}: Thermostat kennt kein Aus")
            m = "off"
        return send(dev, {cl["mode"]: m})
    if spec["switches"]:
        if ch >= len(spec["switches"]):
            raise RuntimeError(f"{dev_name(dev)}: Kanal {ch + 1} gibt es nicht")
        sw = spec["switches"][ch]
        want = (not st.get("output")) if on is None else bool(on)
        return send(dev, {sw["prop"]: sw["on"] if want else sw["off"]})
    raise RuntimeError(f"{dev_name(dev)}: Zigbee-Fühler/Taster – nur Messwerte und Ereignisse")


def set_light(dev, b):
    """Farbe {"rgb": [r,g,b]}, Weisston {"ct": K}, optional "brightness" (%)."""
    ieee, d, _ = _dev(dev)
    lt = d["spec"]["light"]
    if not lt:
        raise RuntimeError(f"{dev_name(dev)} ist keine Lampe")
    p = {lt["prop"]: lt["on"]}
    if b.get("brightness") is not None and lt["bri"]:
        p[lt["bri"]] = max(1, min(int(lt["bmax"]), int(round(float(b["brightness"]) * lt["bmax"] / 100))))
    if b.get("rgb") is not None:
        if not lt["color"]:
            raise RuntimeError(f"{dev_name(dev)}: keine Farblampe")
        rgb = [max(0, min(255, int(x))) for x in list(b["rgb"])[:3]]
        if len(rgb) != 3:
            raise RuntimeError("rgb: drei Werte 0–255")
        p["color"] = {"hex": "#%02x%02x%02x" % tuple(rgb)}
    elif b.get("ct") is not None:
        if not lt["ct"]:
            raise RuntimeError(f"{dev_name(dev)}: kein Weißton einstellbar")
        m = int(round(1e6 / max(1000.0, float(b["ct"]))))
        p[lt["ct"]] = max(lt["mmin"], min(lt["mmax"], m))
    elif len(p) == 1 and "brightness" not in b:
        raise RuntimeError("Nichts zu setzen (rgb, ct oder brightness)")
    return send(dev, p)


def set_climate(dev, b):
    """Thermostat: {"target_C": 21.5} | {"boost": Minuten oder 0} | {"mode": "heat"}."""
    ieee, d, _ = _dev(dev)
    cl = d["spec"]["climate"]
    if not cl:
        raise RuntimeError(f"{dev_name(dev)} ist kein Thermostat")
    p = {}
    if b.get("target_C") is not None:
        if not cl["sp"]:
            raise RuntimeError(f"{dev_name(dev)}: Solltemperatur nicht einstellbar")
        step = float(cl.get("step") or 0.5)
        v = round(float(b["target_C"]) / step) * step
        v = max(float(cl["min"]), min(float(cl["max"]), round(v, 2)))
        p[cl["sp"]] = v
    if b.get("boost") is not None:
        if not cl["preset"] or "boost" not in cl["presets"]:
            raise RuntimeError(f"{dev_name(dev)}: kein Boost")
        if float(b["boost"] or 0) > 0:
            p[cl["preset"]] = "boost"
        else:
            p[cl["preset"]] = next((x for x in ("manual", "comfort", "schedule") if x in cl["presets"]), cl["presets"][0])
    if b.get("mode") is not None:
        if not cl["mode"] or b["mode"] not in cl["modes"]:
            raise RuntimeError(f"{dev_name(dev)}: Betriebsart {b['mode']} gibt es nicht")
        p[cl["mode"]] = b["mode"]
    if not p:
        raise RuntimeError("Nichts zu setzen (target_C, boost oder mode)")
    return send(dev, p, wait=5.0)


def forget(dev):
    """Geraet in der Cloud geloescht: ist es noch im Zigbee-Netz, merken, damit es nicht wieder angelegt wird."""
    ieee = ieee_of(dev)
    c = cfg()
    if ieee in DEVS and ieee not in c["ignore"]:
        c["ignore"].append(ieee)
        set_setting("zigbee", c)
    _ROWS.pop(ieee, None)                         # letzten Zustand behalten: „wieder einbinden“ zeigt ihn gleich
    return 0


def _drop_rows(dev):
    """Cloud-Zeilen eines aus dem Zigbee-Netz entfernten Geraets loeschen (wie Geraet entfernen)."""
    _ROWS.pop(ieee_of(dev), None)
    rows = _rows(dev)
    for d in rows:
        for t in ("power", "energy", "energy_h", "appliances", "runs", "backups", "fridges", "fridge_cycles",
                  "winopen", "climate_log", "climate_sched", "sensors"):
            try:
                q(f"DELETE FROM {t} WHERE dev=?", (d,))
            except Exception:
                pass
        q("DELETE FROM devices WHERE id=?", (d,))
        q("UPDATE devices SET meter=NULL WHERE meter=?", (d,))


def _loop():
    while True:
        time.sleep(15)
        try:
            if BRIDGE["seen"] and not bridge_online() and not BRIDGE["alerted"] and \
                    time.time() - BRIDGE["since"] > OFFLINE_ALERT_AFTER:
                BRIDGE["alerted"] = True
                alert("zigbee", "offline", "Zigbee2MQTT ist offline – Zigbee-Geräte nicht erreichbar")
        except Exception as e:
            print("Zigbee:", e, flush=True)


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= API =======================
def _view():
    info = BRIDGE["info"] or {}
    net = info.get("network") or {}
    coord = info.get("coordinator") or {}
    ser = ((info.get("config") or {}).get("serial") or {})
    end = info.get("permit_join_end")
    c = cfg()
    rows = {r["id"]: r for r in q("SELECT id, name, online, status, last_seen FROM devices WHERE id LIKE 'zb-%' "
                                  "AND id NOT LIKE '%~%'")}
    devs = []
    for ieee, d in sorted(DEVS.items(), key=lambda x: (x[1].get("type") != "Coordinator", x[1]["name"].lower())):
        if d.get("type") == "Coordinator":
            continue
        dev = dev_id(ieee)
        r = rows.pop(dev, None)
        st = json.loads(r["status"] or "{}") if r else {}
        df = d.get("def") or {}
        devs.append({"ieee": ieee, "dev": dev, "zname": d["name"], "name": (r["name"] if r else None) or "",
                     "vendor": df.get("vendor"), "model": df.get("model"), "description": df.get("description"),
                     "kind": kind_label(d["spec"]) if df else "nicht unterstützt", "type": d.get("type"),
                     "power": d.get("power"), "supported": d.get("supported"), "interview": d.get("interview"),
                     "disabled": d.get("disabled"), "online": bool(r and r["online"]), "known": bool(r),
                     "ignored": ieee in c["ignore"], "lqi": (LAST.get(ieee) or {}).get("linkquality", st.get("lqi")),
                     "battery": st.get("battery"), "last_seen": r["last_seen"] if r else None,
                     "update": bool(st.get("zb_update")), "router": d.get("type") == "Router"})
    for dev, r in rows.items():                       # Cloud-Zeile ohne Geraet im Zigbee-Netz
        devs.append({"ieee": ieee_of(dev), "dev": dev, "zname": "", "name": r["name"] or "", "kind": "",
                     "gone": True, "known": True, "online": False, "last_seen": r["last_seen"]})
    return {"enabled": ENABLED, "topic": TOPIC, "web_port": WEB_PORT,
            "bridge": {"seen": BRIDGE["seen"], "online": bridge_online(), "since": BRIDGE["since"],
                       "version": info.get("version"), "coordinator": coord.get("type"),
                       "coordinator_rev": (coord.get("meta") or {}).get("revision"), "channel": net.get("channel"),
                       "pan_id": net.get("pan_id"), "port": ser.get("port"), "adapter": ser.get("adapter"),
                       "permit_join": bool(info.get("permit_join")),
                       "permit_end": (end / 1000.0) if isinstance(end, (int, float)) and end > 1e11 else end,
                       "restart_required": bool(info.get("restart_required"))},
            "devices": sorted(devs, key=lambda x: (bool(x.get("gone")), (x["name"] or x["zname"]).lower()))}


def _on():
    if not ENABLED:
        raise HTTPException(404, "Zigbee ist abgeschaltet (ZIGBEE=0 in der .env)")


async def _call(fn, *a):
    import asyncio
    try:
        return await asyncio.to_thread(fn, *a)
    except (RuntimeError, ValueError, TypeError, TimeoutError) as e:
        raise HTTPException(502, str(e))


@router.get("/api/zigbee")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False, "devices": []}
    return _view()


@router.post("/api/zigbee/join")
async def api_join(request: Request):
    """Anlernen erlauben: {"time": 0–254 s, "via": IEEE eines Routers (optional)}."""
    need(request, "admin")
    _on()
    d = await request.json() if (await request.body()) else {}
    try:
        t = max(0, min(254, int(d.get("time", 254))))
    except (TypeError, ValueError):
        raise HTTPException(400, "Zeit ungültig")
    p = {"time": t}
    via = str(d.get("via") or "").lower()
    if via and t:
        if via not in DEVS:
            raise HTTPException(404, "Gerät unbekannt")
        p["device"] = DEVS[via]["name"]
    await _call(bridge_request, "permit_join", p)
    BRIDGE["info"] = {**(BRIDGE["info"] or {}), "permit_join": bool(t),
                      "permit_join_end": (time.time() + t) * 1000 if t else None}
    return _view()


@router.post("/api/zigbee/remove")
async def api_remove(request: Request):
    """Geraet aus dem Zigbee-Netz entfernen (und aus der Cloud): {"ieee": "0x…", "force": false}."""
    need(request, "admin")
    _on()
    d = await request.json()
    ieee = str(d.get("ieee") or "").lower()
    dev = dev_id(ieee)
    if ieee in DEVS:
        await _call(lambda: bridge_request("device/remove", {"id": ieee, "force": bool(d.get("force"))}, timeout=20))
        with _lock:                               # bridge/devices kann schon vor der Antwort gekommen sein
            d0 = DEVS.pop(ieee, None)
            if d0:
                NAMES.pop(d0["name"], None)
    c = cfg()
    c["ignore"] = [i for i in c["ignore"] if i != ieee]
    set_setting("zigbee", c)
    LAST.pop(ieee, None)
    AVAIL.pop(ieee, None)
    _drop_rows(dev)
    return _view()


@router.post("/api/zigbee/restore")
async def api_restore(request: Request):
    """Geloeschtes Geraet wieder in die Cloud aufnehmen."""
    need(request, "admin")
    _on()
    ieee = str((await request.json()).get("ieee") or "").lower()
    c = cfg()
    c["ignore"] = [i for i in c["ignore"] if i != ieee]
    set_setting("zigbee", c)
    _ROWS.pop(ieee, None)
    d = DEVS.get(ieee)
    if d and _row(ieee, d):
        if LAST.get(ieee):
            _state(ieee, {}, live=False)
        _apply_online(ieee)
    return _view()


@router.post("/api/zigbee/restart")
async def api_restart(request: Request):
    need(request, "admin")
    _on()
    await _call(lambda: bridge_request("restart", {}, timeout=10))
    return {"ok": True}


@router.post("/api/zigbee/{dev}/set")
async def api_set(dev: str, request: Request):
    """{"rgb": [r,g,b]} | {"ct": 2700} | {"brightness": 50} | {"target_C": 21} | {"boost": 30} | {"mode": "heat"}"""
    need(request, "user")
    _on()
    r = q("SELECT locked FROM devices WHERE id=?", (dev,), one=True)
    if not r or not is_zb(dev):
        raise HTTPException(404, "Unbekanntes Gerät")
    if r["locked"]:
        raise HTTPException(423, "Gesperrt – Schalten von Hand ist für dieses Gerät abgeschaltet")
    b = await request.json()
    if set(b) & {"target_C", "boost", "mode"}:
        return await _call(set_climate, dev, b)
    return await _call(set_light, dev, b)
