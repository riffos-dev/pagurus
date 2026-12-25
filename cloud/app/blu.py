# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Shelly BLU (Bluetooth, BTHome) ueber Gen2+/Gen3-Shellys als Gateway – lokal, ohne Shelly Cloud.

Die BLU-Geraete sind auf dem Shelly als Komponenten angelegt (bthomedevice:2xx / bthomesensor:2xx).
Der Shelly schickt deren Werte per MQTT (status/bthomesensor:2xx, NotifyStatus, NotifyEvent).
Welche Komponente welcher Wert ist (Adresse, BTHome-Objekt), holt die Cloud einmal per
Shelly.GetComponents vom Gateway. Jedes BLU-Geraet wird eine eigene Zeile "blu-<adresse>" –
hoeren es mehrere Shellys, bleibt es ein Geraet.

Tasten (BLU Button1, RC Button 4, Wall Switch 4): ab Shelly-Firmware 1.6 meldet die bthomedevice-Komponente
selbst das Ereignis (single_push, double_push, triple_push, long_push … mit idx = Taste ab 0). Aeltere
Gateways hatten je Taste eine bthomesensor-Komponente (obj_id 58) – beides wird ausgewertet.

Wann ein BLU-Geraet zuletzt gehoert wurde, steht im Status als last_updated_ts (Uhr des Gateways). Shellys schicken
nach jedem MQTT-Neuverbinden ihre Komponenten erneut – auch BLU-Werte, die Wochen alt sind. Deshalb zaehlt nur ein
frischer Zeitstempel als Lebenszeichen, und „zuletzt“ (last_seen) ist der juengste echte Empfang ueber alle Gateways.
"""
import json
import threading
import time

import shade
from core import q

GEN1_SENSOR = "sensor:0"
_refresh_at = {}                 # Gateway -> Zeit der letzten Abfrage
_last_ev = {}
_lock = threading.Lock()
BUS = None
FRESH_S = 600                    # aelter als 10 min = vom Gateway nur wiederholt, nicht neu empfangen

# BTHome-Objekt-ID -> (Feld, Art)
OBJ = {
    0x01: ("battery", "num"),
    0x02: ("temperature", "temp"), 0x45: ("temperature", "temp"), 0x57: ("temperature", "temp"),
    0x03: ("humidity", "hum"), 0x2E: ("humidity", "hum"),
    0x05: ("lux", "lux"),
    0x0C: ("voltage", "num"),
    0x2D: ("contact", "open"), 0x1A: ("contact", "open"), 0x1D: ("contact", "open"),
    0x21: ("motion", "motion"), 0x23: ("motion", "motion"), 0x22: ("motion", "motion"),
    0x3F: ("rotation", "num"),
    0x20: ("moisture", "bool"), 0x29: ("moisture", "bool"),
    0x2C: ("vibration", "bool"),
}
BUTTON = 0x3A

# Druckarten (Shelly-Ereignis -> Anzeige)
PRESS = {"single_push": "kurz", "double_push": "doppelt", "triple_push": "dreifach", "long_push": "lang",
         "long_double_push": "doppelt, dann lang", "long_triple_push": "dreifach, dann lang",
         "rotate_left": "links gedreht", "rotate_right": "rechts gedreht"}

# Shelly-Modellkennung (attrs.model_idname) -> lesbarer Name
MODELS = {
    "SBHT-003C": "BLU H&T", "SBHT-103C": "BLU H&T Display", "SBHT-203C": "BLU H&T ZB",
    "SBDW-002C": "BLU Door/Window", "SBMO-003Z": "BLU Motion", "SBBT-002C": "BLU Button1",
    "SBBT-004CEU": "BLU RC Button 4", "SBBT-004CUS": "BLU RC Button 4", "SBBT-EU01B": "BLU Wall Switch 4",
    "SBWS-90CM": "BLU Weather Station", "SBDI-003E": "BLU Distance",
}
# Taster: Modell -> Zahl der Tasten (fuer Karte und Taster-Dialog)
BUTTONS = {"BLU Button1": 1, "BLU RC Button 4": 4, "BLU Wall Switch 4": 4}


def buttons(model):
    """Zahl der Tasten eines BLU-Modells (0 = kein Taster)."""
    return BUTTONS.get(model or "", 0)


def init_db():
    q("""CREATE TABLE IF NOT EXISTS blu_map(gw TEXT, key TEXT, addr TEXT, obj INTEGER, idx INTEGER, name TEXT,
         PRIMARY KEY(gw, key))""")


def dev_id(addr):
    return "blu-" + str(addr).replace(":", "").lower()


def _row(addr, name=None, model="BLU"):
    from bus import ensure
    d = dev_id(addr)
    ensure(d)
    q("""UPDATE devices SET comp=?, model=COALESCE(model, ?), mac=COALESCE(mac, ?),
         name=COALESCE(NULLIF(name,''), ?) WHERE id=?""", (GEN1_SENSOR, model, str(addr).upper(), name or None, d))
    return d


def _map(gw, key):
    return q("SELECT * FROM blu_map WHERE gw=? AND key=?", (gw, key), one=True)


def refresh(gw, force=False, wait=300):
    """Komponenten des Gateways einlesen (im Hintergrund, hoechstens alle <wait> s)."""
    now = time.time()
    with _lock:
        if not force and now - _refresh_at.get(gw, 0) < wait:
            return
        _refresh_at[gw] = now
    threading.Thread(target=_refresh, args=(gw,), daemon=True).start()


def _refresh(gw):
    try:
        comps, off = [], 0
        while True:
            try:                                 # ohne include: config, status und attrs (Modell)
                r = BUS.rpc(gw, "Shelly.GetComponents", {"dynamic_only": True, "offset": off})
            except Exception:
                r = BUS.rpc(gw, "Shelly.GetComponents", {"offset": off})
            part = r.get("components") or []
            comps += part
            off += len(part)
            if not part or off >= int(r.get("total") or 0):
                break
        names = {}
        for c in comps:
            key, cfg = c.get("key", ""), c.get("config") or {}
            if key.startswith("bthomedevice:") and cfg.get("addr"):
                idn = (c.get("attrs") or {}).get("model_idname")
                model = MODELS.get(idn, idn)
                # ohne Namen am Gateway: Modell + Ende der Adresse, damit man das Geraet in der Liste erkennt
                names[cfg["addr"].lower()] = cfg.get("name") or (
                    f"{model} {cfg['addr'].replace(':', '')[-4:].upper()}" if model else None)
                if model:
                    d = _row(cfg["addr"], names[cfg["addr"].lower()])
                    q("UPDATE devices SET model=? WHERE id=? AND (model IS NULL OR model='BLU')", (model, d))
                q("INSERT OR REPLACE INTO blu_map(gw, key, addr, obj, idx, name) VALUES(?,?,?,?,?,?)",
                  (gw, key, cfg["addr"].lower(), -1, 0, cfg.get("name")))
        for c in comps:
            key, cfg = c.get("key", ""), c.get("config") or {}
            if key.startswith("bthomesensor:") and cfg.get("addr"):
                q("INSERT OR REPLACE INTO blu_map(gw, key, addr, obj, idx, name) VALUES(?,?,?,?,?,?)",
                  (gw, key, cfg["addr"].lower(), int(cfg.get("obj_id") or 0), int(cfg.get("idx") or 0),
                   cfg.get("name")))
        for c in comps:                          # aktuelle Werte gleich uebernehmen
            if c.get("key", "").startswith("bthome") and c.get("status"):
                status(gw, c["key"], c["status"], live=False, names=names)
    except Exception as e:
        print(f"BLU: Komponenten von {gw} nicht lesbar: {e}", flush=True)


def status(gw, key, st, live=True, names=None):
    """Status einer bthomedevice-/bthomesensor-Komponente vom Gateway."""
    from bus import seen, set_status
    import engine
    if not key.startswith(("bthomedevice:", "bthomesensor:")):
        return                                   # z. B. "bthome" (Gateway-Status ohne Werte)
    m = _map(gw, key)
    if not m:
        refresh(gw, wait=60)                     # frisch gekoppelt: bald nachlesen
        return
    if names is None:
        n = q("SELECT name FROM blu_map WHERE gw=? AND addr=? AND obj=-1", (gw, m["addr"]), one=True)
        dname = n["name"] if n else None
    else:
        dname = names.get(m["addr"])
    dev = _row(m["addr"], dname)
    ts = _ts(st)
    if ts is not None:
        fresh = time.time() - ts < FRESH_S       # sonst alter Wert, den das Gateway nur erneut geschickt hat
    else:                                        # ohne Zeitstempel (alte Firmware): wie bisher
        fresh = live and (m["obj"] != -1 or st.get("rssi") is not None)
    if ts is not None:
        _heard(dev, gw, ts)
    live = live and fresh
    feed = fresh and (live or names is not None)  # frisch vom Gateway gelesen zaehlt fuer die Fuehler
    new = {}
    if fresh or not _via(dev):
        new["via"] = gw
    if m["obj"] == -1:                           # bthomedevice: Batterie, Empfang
        if st.get("battery") is not None and (fresh or ts is None):
            new["battery"] = st["battery"]
        if st.get("rssi") is not None and fresh:
            new["rssi"] = st["rssi"]
        if fresh:
            _alive(dev, ts)
        if not new:
            return
    else:
        v = st.get("value")
        spec = OBJ.get(m["obj"])
        if v is None or not spec or m["obj"] == BUTTON:
            return
        field, kind = spec
        if m["idx"]:
            field = f"{field}_{m['idx'] + 1}"
        if kind == "temp":
            new[field] = {"tC": v}
            if feed and not m["idx"]:
                shade.sensor(dev, "temperature:0", {"tC": v})
        elif kind == "hum":
            new[field] = {"rh": v}
            if feed and not m["idx"]:
                shade.sensor(dev, "humidity:0", {"rh": v})
        elif kind == "lux":
            new[field] = v
            if feed and not m["idx"]:
                shade.sensor(dev, "illuminance:0", {"lux": v})
        elif kind in ("open", "motion", "bool"):
            b = bool(v)
            old = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
            prev = json.loads(old["status"] or "{}").get(field) if old else None
            new[field] = b
            if live and prev is not None and prev != b:
                ev = {"open": ("open", "closed"), "motion": ("motion", "no_motion")}.get(kind, (field + "_on", field + "_off"))
                engine.on_event(dev, f"{field}:0", ev[0] if b else ev[1])
        else:
            new[field] = v
    set_status(dev, GEN1_SENSOR, new, merge=True, live=live)
    if live:
        seen(dev)
    if ts is not None:
        _heard(dev, gw, ts)                      # seen() setzt „jetzt“ – massgeblich ist der Empfang am Gateway


def _ts(st):
    """Zeitpunkt des letzten Empfangs laut Gateway (Unix-Zeit) oder None."""
    v = st.get("last_updated_ts", st.get("last_update_ts"))
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def _alive(dev, ts):
    """Lebenszeichen eines BLU-Geraets: Gateways melden einen Messwert nur, wenn er sich aendert. Steht die Temperatur,
    kaeme also stundenlang nichts und der Wert gaelte als zu alt (Raumregelung ohne Raumwert). Solange das Geraet
    gehoert wird, gilt sein letzter Wert weiter."""
    now = time.time()
    q("UPDATE sensors SET ts=? WHERE dev=? AND ts<?", (min(ts or now, now), dev, min(ts or now, now)))


def _via(dev):
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    return json.loads(r["status"] or "{}").get("via") if r else None


def _heard(dev, gw, ts):
    """Empfang je Gateway merken (status.rx) und last_seen = juengster Empfang – auch nach unten korrigieren,
    falls ein wiederholter alter Wert faelschlich als frisch gezaehlt wurde (bis Cloud 1.80)."""
    r = q("SELECT status, last_seen FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        return
    st = json.loads(r["status"] or "{}")
    rx = st.get("rx") if isinstance(st.get("rx"), dict) else {}
    if rx.get(gw) == ts and r["last_seen"] == max(rx.values()):
        return
    if ts >= (rx.get(gw) or 0):
        rx[gw] = ts
    st["rx"] = rx
    best = max(rx, key=rx.get)
    if rx[best] > time.time() - FRESH_S:
        st["via"] = best                         # wer zuletzt empfangen hat
    q("UPDATE devices SET status=?, last_seen=? WHERE id=?", (json.dumps(st), min(rx[best], time.time()), dev))


def _press(gw, addr, idx, ev, dname=None):
    """Tastendruck: Karte (letzte Taste), Regeln (button:<n>), Benachrichtigungen."""
    from bus import seen, set_status
    import engine
    k = (addr, idx, ev)                          # hoeren mehrere Shellys den Taster: nur einmal ausloesen
    now = time.time()
    if now - _last_ev.get(k, 0) < 2:
        return
    _last_ev[k] = now
    dev = _row(addr, dname)
    seen(dev)
    txt = PRESS.get(ev, ev)
    set_status(dev, GEN1_SENSOR, {"button": f"Taste {idx + 1} {txt}", "button_n": idx + 1, "button_ev": ev,
                                  "button_ts": now, "via": gw}, merge=True)
    _heard(dev, gw, now)
    engine.on_event(dev, f"button:{idx + 1}", ev)


def event(gw, comp, ev):
    """Tastendruck eines BLU-Tasters (NotifyEvent der bthomesensor-Komponente, Firmware vor 1.6). True = erledigt."""
    m = _map(gw, comp)
    if not m:
        refresh(gw, wait=60)
        return True
    n = q("SELECT name FROM blu_map WHERE gw=? AND addr=? AND obj=-1", (gw, m["addr"]), one=True)
    _press(gw, m["addr"], m["idx"], ev, n["name"] if n else None)
    return True


def device_event(gw, e):
    """NotifyEvent einer bthomedevice-Komponente (ab Firmware 1.6): Taste (idx ab 0), Drehen, neue Objekte."""
    comp, ev = e.get("component", ""), e.get("event", "")
    if ev == "new_objects":                      # Gateway hat neue Werte des Geraets entdeckt
        refresh(gw, force=True)
        return True
    m = _map(gw, comp)
    if not m:
        refresh(gw, wait=60)
        return True
    for k, v in (e.get("sensors") or {}).items() if isinstance(e.get("sensors"), dict) else ():
        if isinstance(v, dict) and str(k).startswith("bthomesensor:"):
            status(gw, k, v)                     # Batterie u. a. kommen mit dem Ereignis
    if ev in PRESS:
        idx = e.get("idx")
        idx = int(idx) if isinstance(idx, (int, float)) and 0 <= idx < 16 else 0
        _press(gw, m["addr"], idx, ev, m["name"])
    return True
