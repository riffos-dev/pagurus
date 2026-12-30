# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Wetterstation: Daten fuer das 7"-Display pagurus-wetter-8048s070 (Wandtafel, /wd/<schluessel>/wetter).

Aussen und innen: Temperatur und Feuchte aus der Fuehlertabelle (shade.sensors), je Tafel waehlbar – Einstellung
wetter {<Tafel-ID>: {"out": <Geraet>, "in": <Geraet>, "name": Beschriftung innen}}. Ohne Auswahl nimmt die Cloud einen
Fuehler mit passendem Namen oder Raum. Meldet der Aussenfuehler nichts, steht dort der Wert des Wetterdienstes ("wx").
Symbol, Hoechst-/Tiefstwert, Regen und Luftdruck-Tendenz: Open-Meteo am Standort der Cloud (wie die Beschattung).
"""
import hashlib
import json
import re
import threading
import time
import urllib.request

import shade
from core import q, set_setting, setting

WX = {"at": 0, "try": 0, "loc": None, "d": None}
SEEN = set()                   # Tafeln, die das Wetter abgefragt haben
_hist = {}                     # (dev, comp) -> [(zeit, wert)] fuer die Tendenz-Pfeile
_lock = threading.Lock()

# WMO-Wettercode -> (Symbol am Display, Text)
CODES = {0: ("klar", "Klar"), 1: ("klar", "Meist klar"), 2: ("heiter", "Leicht bewölkt"), 3: ("wolken", "Bedeckt"),
         45: ("nebel", "Nebel"), 48: ("nebel", "Reifnebel"),
         51: ("regen", "Leichter Niesel"), 53: ("regen", "Nieselregen"), 55: ("regen", "Starker Niesel"),
         56: ("schneeregen", "Gefrierender Niesel"), 57: ("schneeregen", "Gefrierender Niesel"),
         61: ("regen", "Leichter Regen"), 63: ("regen", "Regen"), 65: ("regen", "Starker Regen"),
         66: ("schneeregen", "Eisregen"), 67: ("schneeregen", "Eisregen"),
         71: ("schnee", "Leichter Schnee"), 73: ("schnee", "Schnee"), 75: ("schnee", "Starker Schnee"),
         77: ("schnee", "Schneegriesel"),
         80: ("regen", "Regenschauer"), 81: ("regen", "Regenschauer"), 82: ("regen", "Starke Schauer"),
         85: ("schnee", "Schneeschauer"), 86: ("schnee", "Schneeschauer"),
         95: ("gewitter", "Gewitter"), 96: ("gewitter", "Gewitter, Hagel"), 99: ("gewitter", "Gewitter, Hagel")}


# ======================= Wetterdienst =======================
def _at(lst, i):
    return lst[i] if isinstance(lst, list) and 0 <= i < len(lst) else None


def parse(d):
    """Antwort von Open-Meteo -> Werte fuer die Anzeige."""
    c, dl, h = d.get("current") or {}, d.get("daily") or {}, d.get("hourly") or {}
    code = c.get("weather_code")
    sym, txt = CODES.get(code, ("wolken", ""))
    if not c.get("is_day", 1) and sym in ("klar", "heiter"):
        sym += "_n"
    now_h = str(c.get("time") or "")[:13]
    i = next((k for k, t in enumerate(h.get("time") or []) if str(t)[:13] == now_h), -1)
    p0, p1 = _at(h.get("pressure_msl"), i - 3) if i >= 3 else None, c.get("pressure_msl")
    tend = None if p0 is None or p1 is None else 1 if p1 - p0 >= 1 else -1 if p1 - p0 <= -1 else 0
    return {"sym": sym, "txt": txt, "t": c.get("temperature_2m"), "rh": c.get("relative_humidity_2m"),
            "hpa": None if p1 is None else round(p1), "tend": tend,
            "max": _at(dl.get("temperature_2m_max"), 0), "min": _at(dl.get("temperature_2m_min"), 0),
            "rain": _at(dl.get("precipitation_probability_max"), 0)}


def _fetch(loc):
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f"
           "&current=temperature_2m,relative_humidity_2m,weather_code,is_day,pressure_msl&hourly=pressure_msl&past_hours=6"
           "&forecast_hours=1&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           "&timezone=auto&forecast_days=1" % loc)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "PagurusCloud"}), timeout=15) as r:
            WX.update(d=parse(json.loads(r.read())), at=time.time(), loc=loc)
    except Exception as e:
        print("Wetterstation:", e, flush=True)


def weather():
    """Letzter Stand (hoechstens 3 h alt); holt im Hintergrund alle 10 min neu, solange ein Display fragt."""
    loc = shade.location()
    if not loc or not setting("weather_on", True):
        return None
    with _lock:
        moved = WX["loc"] is not None and WX["loc"] != loc
        if time.time() - WX["try"] > 600 or (moved and time.time() - WX["try"] > 30):
            WX["try"] = time.time()
            threading.Thread(target=_fetch, args=(loc,), daemon=True).start()
    return WX["d"] if WX["loc"] == loc and time.time() - WX["at"] < 3 * 3600 else None


# ======================= Fuehler =======================
def sources():
    """Geraete mit Temperaturfuehler: {dev, comp, name, room, hum}."""
    rows = {r["id"]: r for r in q("SELECT id, name, room FROM devices")}
    ss = shade.sensors()
    hum = {s["dev"] for s in ss if s["comp"] == "humidity:0"}
    out = []
    for s in ss:
        if s["comp"].split(":")[0] != "temperature":
            continue
        r = rows.get(s["dev"])
        main = s["comp"] == "temperature:0"
        out.append({"id": s["dev"] if main else s["dev"] + "|" + s["comp"], "dev": s["dev"], "comp": s["comp"],
                    "name": s["label"].removesuffix(" · Temperatur"), "room": (r and r["room"]) or "",
                    "hum": main and s["dev"] in hum})
    return out


def _guess(src, outside):
    pat = re.compile(r"au(ss|ß)en|garten|balkon|terrasse", re.I)
    c = [s for s in src if s["hum"] and bool(pat.search(s["name"] + " " + s["room"])) == outside]
    if not outside:
        c.sort(key=lambda s: "wohnzimmer" not in (s["name"] + s["room"]).lower())
    return c[0]["id"] if c else ""


def cfg(pid):
    c = (setting("wetter") or {}).get(str(pid)) or {}
    return {"out": c.get("out") or "", "in": c.get("in") or "", "name": c.get("name") or ""}


def is_station(pid):
    return pid in SEEN or str(pid) in (setting("wetter") or {})


def _val(dev, comp):
    r = q("SELECT value, ts FROM sensors WHERE dev=? AND comp=?", (dev, comp), one=True)
    # H&T schlaeft bis zu 12 h und meldet sonst nur Spruenge
    keep = 13 * 3600 if dev.startswith(("shellyht-", "pagurus-ht-")) else 6 * 3600
    return r["value"] if r and r["value"] is not None and time.time() - r["ts"] < keep else None


def _trend(key, v, step):
    """1/0/-1 gegenueber dem Wert vor rund einer Stunde, None solange nichts zum Vergleichen da ist."""
    if v is None:
        return None
    now = time.time()
    with _lock:
        h = _hist.setdefault(key, [])
        if not h or now - h[-1][0] >= 300:
            h.append((now, v))
        while len(h) > 1 and now - h[1][0] >= 3600:
            h.pop(0)
        t0, v0 = h[0]
    if now - t0 < 1800:
        return None
    return 1 if v - v0 >= step else -1 if v - v0 <= -step else 0


def _side(sid, src):
    s = next((x for x in src if x["id"] == sid), None)
    if not s:
        return {"n": "", "t": None, "rh": None, "tt": None, "rt": None}
    t = _val(s["dev"], s["comp"])
    rh = _val(s["dev"], "humidity:0") if s["hum"] else None
    return {"n": s["name"], "t": None if t is None else round(t, 1), "rh": None if rh is None else round(rh),
            "tt": _trend((s["dev"], s["comp"]), t, 0.3), "rt": _trend((s["dev"], "humidity:0"), rh, 2)}


def state(pnl):
    SEEN.add(pnl["id"])
    c, src, wx = cfg(pnl["id"]), sources(), weather()
    room = {s["id"]: s["room"] for s in src}
    o, sid = _side(c["out"] or _guess(src, True), src), c["in"] or _guess(src, False)
    i = _side(sid, src)
    i["n"] = c["name"] or room.get(sid) or i["n"]
    o["wx"] = False
    if o["t"] is None and wx and wx["t"] is not None:
        o = {"n": "Wetterdienst", "t": wx["t"], "rh": wx["rh"], "tt": None, "rt": None, "wx": True}
    return {"name": pnl["name"], "out": o, "in": i,
            "wx": {k: v for k, v in wx.items() if k not in ("t", "rh")} if wx else None}


def state_hash(o):
    return hashlib.md5(json.dumps(o, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


# ======================= Einstellungen =======================
def view():
    src = sources()
    ps = [p for p in q("SELECT id, name FROM panels ORDER BY name") if is_station(p["id"])]
    return {"panels": [{**cfg(p["id"]), "id": p["id"], "name": p["name"], "name_in": cfg(p["id"])["name"]} for p in ps],
            "sources": [{"id": s["id"], "name": s["name"], "room": s["room"], "hum": s["hum"]} for s in src],
            "auto": {"out": _guess(src, True), "in": _guess(src, False)},
            "location": bool(shade.location()), "weather_on": bool(setting("weather_on", True))}


def save(pid, d):
    if not q("SELECT id FROM panels WHERE id=?", (int(pid),), one=True):
        raise ValueError("Unbekannte Wandtafel")
    ids = {s["id"] for s in sources()}
    c = cfg(pid)
    for k in ("out", "in"):
        if k in d:
            v = str(d[k] or "")
            if v and v not in ids:
                raise ValueError("Unbekannter Fühler")
            c[k] = v
    if "name" in d:
        c["name"] = str(d["name"] or "").strip()[:24]
    s = dict(setting("wetter") or {})
    s[str(int(pid))] = c
    set_setting("wetter", s)
    return view()
