# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Heizung: Warmwasser (Oelkessel mit Shelly-Logik-Script), Zirkulationspumpe und Raumheizer
(Heizluefter/Badheizer mit Script v11, Konvektor mit Logik v1.6) an einer Stelle bedienen.

Die Regelung bleibt komplett auf den Shellys. Die Cloud liest nur und schreibt Einstellungen bzw. Befehle
dorthin, wo die Scripts sie ohnehin erwarten:
- Warmwasser: Script-Endpunkte status, cfg (lesen, cfg?schluessel=wert aendern), boost_trigger (ab Logik V13.1)
- Zirkulation: Switch.GetStatus / Switch.Set, Temperatur vom Add-on
- Raumheizer: KVS hl_state, hl_cfg, hl_stats lesen, hl_cfg und hl_cmd schreiben (das Script uebernimmt in 5 s)
Bei Stoerungen gibt es eine Meldung (Art "heating").
Brennerstoerung: das Relais gibt den Brenner frei, die Leistung bleibt aber unter der Flammen-Schwelle minW der Logik
(normal: ca. 3 min Oelvorwaermung mit 20-30 W, dann rund 170 W; verriegelt: 0 W) - siehe burner_step.
Das Warmwasser wird jede Minute aufgezeichnet (Speicher, Kessel, Ruecklauf, Soll, Brenner, Pumpe, Oelzaehler):
Verlauf 24 h / 7 Tage und Tageswerte (Brennerstarts, Laufzeiten, Oel, Speicher min/max).
Zapfungen (Duschen, Baden) werden am schnellen Abfall der Speichertemperatur erkannt und gesammelt
(Tabelle hw_draw, 1 Jahr). Daraus entsteht ein Wochenprofil (Mo-Fr / Sa-So in 30-min-Fenstern).
Noch nur Anzeige - die Heizzeiten werden nicht verstellt.

Raumheizer Typ "sp" (Steckdose + Fuehler): ein beliebiges schaltbares Geraet (Shelly Plug, Pagurus-Steckdose,
FRITZ!DECT, Zigbee, WiZ ...) und ein oder mehrere Temperaturfuehler (Mittelwert). Hier regelt die Cloud selbst
(Zweipunktregler mit Hysterese, siehe sp_step) - mit denselben Einstellungen wie die Script-Heizer
(Halten, Zeitfenster, Boost, Ein/Aus) plus Frostschutz, Hysterese und optionalen Fensterkontakten.
"""
import asyncio
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait

from fastapi import APIRouter, HTTPException, Request

import gen2
from datetime import datetime, timedelta

from core import ALERT_NAMES, KEEP_POWER_DAYS, TZ, alert, dev_name, now_local, q, set_setting, setting

router = APIRouter()
POOL = ThreadPoolExecutor(max_workers=8)
TYPES = {"hl": "Heizlüfter (Script v11)", "kv": "Konvektor (Logik v1.6)",
         "sp": "Steckdose + Temperaturfühler (Cloud regelt)"}
DEFAULT = {
    "ww": {"name": "Warmwasser", "dev": "", "ip": "", "sid": 1, "on": True, "bf": 5},
    "zirk": {"name": "Zirkulation", "dev": "", "ip": "", "tid": 101, "on": True},
    "rooms": [],
}
# Einstellungen des Warmwasser-Scripts, die die Oberflaeche aendern darf (Bereiche wie im Script, Zeiten HH:MM)
WW_KEYS = {"aS": "t", "aE": "t", "mE": "t", "tS": (40, 70), "tM": (35, 65), "tL": (55, 75), "fr": (3, 20),
           "panH": (1, 10), "ein": (1, 10), "aus": (0, 8), "bMax": (600, 14400), "drop": (0.05, 2),
           "ovMax": (0, 15), "cl": (0, 1), "kOff": (5, 40), "kOH": (1, 10), "kHy": (2, 15), "kMax": (70, 95),
           "kPan": (50, 85), "rest": (40, 70), "pan": (30, 50), "pEin": (3, 25), "pAus": (1, 20), "rAus": (0, 15),
           "pMin": (0, 900), "sMax": (50, 80), "sperr": (0, 3600), "minW": (0, 500), "lph": (0.5, 5)}
ROOM_KEYS = {"t": (5, 28), "bt": (5, 30), "boost": (5, 240), "von": "t", "bis": "t", "max": (1, 3), "on": "b",
             "frost": (3, 15), "hys": (0.1, 2), "maxon": (0, 720), "age": (10, 720)}
SP_ONLY = ("frost", "hys", "maxon", "age")
SP_DEFAULT = {"t": 21.0, "bt": 24.0, "boost": 60, "von": "06:00", "bis": "22:00", "on": True, "frost": 7.0,
              "hys": 0.3, "maxon": 0, "age": 60}
CMDS = ("on", "off", "boost_on", "boost_off", "boost_toggle", "ack")


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


# ======================= Konfiguration =======================
def cfg():
    c = setting("heizung")
    if not isinstance(c, dict):
        c = json.loads(json.dumps(DEFAULT))
    for k in ("ww", "zirk"):
        c[k] = {**DEFAULT[k], **(c.get(k) or {})}
    c["rooms"] = [r for r in (c.get("rooms") or []) if isinstance(r, dict)]
    return c


def _ip_ok(s):
    p = s.split(".")
    return len(p) == 4 and all(x.isdigit() and 0 <= int(x) <= 255 for x in p)


def cfg_save(d):
    c = cfg()
    for k in ("ww", "zirk"):
        src = d.get(k) or {}
        n = dict(c[k])
        n["name"] = str(src.get("name") or n["name"]).strip()[:40]
        n["dev"] = str(src.get("dev") or "").strip()
        n["ip"] = str(src.get("ip") or "").strip()
        n["on"] = bool(src.get("on", True))
        if k == "ww":
            n["sid"] = max(1, min(10, int(src.get("sid") or 1)))
            bf = src.get("bf", n["bf"])         # Brennerstoerung melden nach min (0 = aus)
            n["bf"] = max(0, min(60, int(bf if bf not in (None, "") else 5)))
        else:
            n["tid"] = max(0, min(199, int(src.get("tid") or 101)))
        if n["ip"] and not _ip_ok(n["ip"]):
            raise ValueError(f"{n['name']}: IP-Adresse ungültig")
        c[k] = n
    rooms = []
    old = {r.get("id"): r for r in c["rooms"]}
    for i, r in enumerate(d.get("rooms") or []):
        ip = str(r.get("ip") or "").strip()
        if ip and not _ip_ok(ip):
            raise ValueError(f"Heizer {i + 1}: IP-Adresse ungültig")
        n = {"id": str(r.get("id") or f"r{int(time.time() * 1000) % 10 ** 9}{i}")[:20],
             "name": str(r.get("name") or "Heizer").strip()[:40], "dev": str(r.get("dev") or "").strip(),
             "ip": ip, "typ": r.get("typ") if r.get("typ") in TYPES else "hl", "on": bool(r.get("on", True))}
        if r.get("tab") is not None:             # auf den Tablets zeigen (fehlt = Vorgabe nach Typ, siehe tab_on)
            n["tab"] = bool(r["tab"])
        if n["typ"] == "sp":
            n["ip"] = ""
            n["srcs"] = [str(x) for x in (r.get("srcs") or []) if str(x).startswith("dev:")][:6]
            n["win"] = [str(x) for x in (r.get("win") or []) if str(x) and str(x) != n["dev"]][:10]
            n["rc"] = {**SP_DEFAULT, **((old.get(n["id"]) or {}).get("rc") or {})}
            if n["on"] and not n["dev"]:
                raise ValueError(f"{n['name']}: Steckdose (Gerät) wählen")
            if n["on"] and not n["srcs"]:
                raise ValueError(f"{n['name']}: mindestens einen Temperaturfühler wählen")
        rooms.append(n)
    if len({r["id"] for r in rooms}) != len(rooms):
        raise ValueError("Doppelte Heizer-ID")
    _sp_released(c["rooms"], rooms)
    c["rooms"] = rooms
    set_setting("heizung", c)
    _sp_wake.set()
    return c


def ip_of(x):
    """IP aus dem Cloud-Geraet (folgt IP-Wechseln), sonst die eingetragene."""
    if x.get("dev"):
        r = q("SELECT ip FROM devices WHERE id=?", (x["dev"].split("~")[0],), one=True)
        if r and r["ip"]:
            return r["ip"]
    return x.get("ip") or ""


def room(rid):
    for r in cfg()["rooms"]:
        if r["id"] == rid:
            if r["typ"] == "sp":
                return r
            if not ip_of(r):
                raise HTTPException(400, "Für diesen Heizer ist keine IP eingetragen")
            return r
    raise HTTPException(404, "Heizer nicht gefunden")


# ======================= Zugriff auf die Geraete =======================
def http_json(url, timeout=5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            t = r.read().decode()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}")
    except Exception as e:
        raise RuntimeError("nicht erreichbar" if "timed out" not in str(e) else "keine Antwort")
    return json.loads(t) if t.strip() else {}


def kvs_get(ip, key):
    try:
        r = gen2.rpc(ip, "KVS.Get", {"key": key}, timeout=4)
    except RuntimeError as e:
        if "not found" in str(e).lower() or "-105" in str(e):
            return None
        raise
    v = (r or {}).get("value")
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return v
    return v


def kvs_set(ip, key, value):
    gen2.rpc(ip, "KVS.Set", {"key": key, "value": value}, timeout=4)


def ww_url(path):
    w = cfg()["ww"]
    return f"http://{ip_of(w)}/script/{w['sid']}/{path}"


def _ww():
    w = cfg()["ww"]
    if not w["on"] or not ip_of(w):
        return None
    out = {"name": w["name"], "ip": ip_of(w)}
    try:
        out["st"] = http_json(ww_url("status"))
        out["ok"] = True
    except Exception as e:
        out.update(ok=False, err=str(e))
        return out
    out["burner_fault"] = burner_fault()
    try:
        j = http_json(ww_url("cfg"))
        out["cfg"], out["ov"] = j.get("cfg"), j.get("ov")
    except Exception:
        out["cfg_err"] = "Das Logik-Script antwortet nicht auf „cfg“ – Heizung Logik V13.1 einspielen."
    return out


def _zirk():
    z = cfg()["zirk"]
    ip = ip_of(z)
    if not z["on"] or not ip:
        return None
    out = {"name": z["name"], "ip": ip}
    try:
        s = gen2.rpc(ip, "Switch.GetStatus", {"id": 0}, timeout=4) or {}
        out.update(ok=True, on=bool(s.get("output")), w=s.get("apower"))
    except Exception as e:
        out.update(ok=False, err=str(e))
        return out
    try:
        t = gen2.rpc(ip, "Temperature.GetStatus", {"id": z["tid"]}, timeout=4) or {}
        out["t"] = t.get("tC")
    except Exception:
        pass
    return out


def _room(r):
    if r["typ"] == "sp":
        return sp_view(r)
    ip = ip_of(r)
    out = {"id": r["id"], "name": r["name"], "typ": r["typ"], "ip": ip}
    if not ip:
        out.update(ok=False, err="keine IP eingetragen")
        return out
    try:
        st = kvs_get(ip, "hl_state")
        out["state"] = st if isinstance(st, dict) else None
        c = kvs_get(ip, "hl_cfg")
        out["cfg"] = c if isinstance(c, dict) else None
        s = kvs_get(ip, "hl_stats")
        out["stats"] = s if isinstance(s, dict) else None
        if r["typ"] == "kv":
            p = 0
            for i in (0, 1):
                p += (gen2.rpc(ip, "Switch.GetStatus", {"id": i}, timeout=4) or {}).get("apower") or 0
            out["pwr"] = p
        out["ok"] = out["state"] is not None
        if not out["ok"]:
            out["err"] = "kein Status – läuft das Heizer-Script?"
    except Exception as e:
        out.update(ok=False, err=str(e))
    return out


_cache = {"t": 0, "v": None}
_clock = threading.Lock()


def view(max_age=2.0):
    """Alles parallel abfragen (kurz zwischengespeichert, damit mehrere Browser die Geraete nicht vervielfachen)."""
    with _clock:
        if _cache["v"] and time.time() - _cache["t"] < max_age:
            return _cache["v"]
    c = cfg()
    fw, fz = POOL.submit(_ww), POOL.submit(_zirk)
    fr = [POOL.submit(_room, r) for r in c["rooms"] if r["on"]]
    v = {"ww": fw.result(), "zirk": fz.result(), "rooms": [f.result() for f in fr], "ts": time.time()}
    with _clock:
        _cache.update(t=time.time(), v=v)
    return v


def _drop_cache():
    with _clock:
        _cache["t"] = 0
        _tab["t"] = 0


# ---------------- Heizer auf den Tablets (Haussteuerung, Seite Heizung) ----------------
_tab = {"t": 0, "v": []}
_tab_lock = threading.Lock()


def tab_on(r):
    """Heizer auf den Tablets zeigen? Vorgabe: ja, ausser Heizluefter mit Script (Bad, eigene Seite Heizung & Bad)."""
    return bool(r.get("on")) and bool(r.get("tab", r.get("typ") != "hl"))


def _tab_room(r):
    v = _room(r)
    nm = r["name"]
    if nm in ("", "Heizer", "Neuer Heizer") and r.get("dev"):      # nie benannt: Name des Geraets
        nm = dev_name(r["dev"])
    out = {"id": "heater:" + r["id"], "name": nm, "typ": r["typ"], "online": bool(v.get("ok"))}
    s, c = v.get("state") or {}, v.get("cfg") or {}
    if not v.get("ok"):
        return {**out, "txt": "nicht erreichbar"}
    on = s["on"] if isinstance(s.get("on"), bool) else bool(c.get("on"))
    heat = (s.get("stufe") or 0) > 0 if r["typ"] == "kv" else bool(s.get("isH"))
    boost, von, bis = bool(s.get("isB")), c.get("von"), c.get("bis")
    pause = bool(von and bis and not _in_window(von, bis, now_local().strftime("%H:%M")))
    if s.get("err"):
        txt = str(s["err"])
    elif s.get("winOpen") is True:
        txt = "Fenster offen"
    elif boost:
        txt = f"Boost {c.get('bt', 0):g} °C" + (f", noch {s['rest']} min" if s.get("rest") else "")
    elif not on:
        txt = "aus"
    elif pause:
        txt = f"Pause bis {von}"
    else:
        txt = "heizt" if heat else "hält"
    return {**out, "on": on, "heat": heat, "boost": boost, "err": bool(s.get("err")), "txt": txt,
            "room_C": s.get("temp"), "target": c.get("t"), "bt": c.get("bt"), "von": von, "bis": bis,
            "min": ROOM_KEYS["t"][0], "max": ROOM_KEYS["t"][1], "step": 0.5}


def tab_view(max_age=3.0):
    """Heizer fuer die Tablets. Nur eine Abfrage gleichzeitig, egal wie viele Tablets die Seite zeigen."""
    with _tab_lock:
        if time.time() - _tab["t"] >= max_age:
            t0 = time.time()
            v = list(POOL.map(_tab_room, [r for r in cfg()["rooms"] if tab_on(r)]))
            _tab.update(t=t0, v=v)
        return _tab["v"]


_app = {}                                        # Heizer-ID -> {"t": Zeit, "v": Anzeige, "f": laufende Abfrage}
_app_lock = threading.Lock()


def _app_fetch(r):
    t0 = time.time()
    v = _tab_room(r)
    with _app_lock:
        e = _app.setdefault(r["id"], {"t": 0, "v": None, "f": None})
        if t0 >= e.get("min", 0):                # vor einer Bedienung gestartete Abfragen nicht mehr uebernehmen
            e["v"] = v
            e["t"] = time.time()


def app_view(rooms, max_age=3.0, wait=1.5):
    """Heizer fuer die App RiffCloud. Wartet hoechstens `wait` s; ein langsames oder stromloses Geraet haelt die
    uebrigen nicht auf, sein letzter Stand kommt mit und wird im Hintergrund nachgezogen."""
    fs = []
    for r in rooms:
        with _app_lock:
            e = _app.setdefault(r["id"], {"t": 0, "v": None, "f": None})
            old = 20 if e["v"] and not e["v"]["online"] else max_age
            if (e["f"] is None or e["f"].done()) and time.time() - e["t"] >= old:
                e["f"] = POOL.submit(_app_fetch, r)
            if e["f"]:
                fs.append(e["f"])
    futures_wait(fs, timeout=wait)
    return [(_app.get(r["id"]) or {}).get("v") or
            {"id": "heater:" + r["id"], "name": r["name"], "typ": r["typ"], "online": False, "wait": True,
             "txt": "wird abgefragt"} for r in rooms]


def app_act(rid, a, v):
    try:
        room_act(room(rid), a, v)
    finally:
        with _app_lock:
            e = _app.get(rid)
            if e:
                e.update(t=0, min=time.time(), f=None)


def tab_act(rid, a, v):
    """Bedienung vom Tablet: target = Solltemperatur, set = Ein/Aus, boost = an/aus."""
    r = room(rid)
    if not tab_on(r):
        raise HTTPException(403, "Nicht erlaubt")
    room_act(r, a, v)


def room_act(r, a, v):
    if a == "target":
        room_patch(r, {"t": v})
    elif a in ("set", "boost") and isinstance(v, bool):
        room_cmd(r, ("on" if v else "off") if a == "set" else ("boost_on" if v else "boost_off"))
    else:
        raise HTTPException(400, "Unbekannte Aktion")


# ======================= Aufzeichnung Warmwasser =======================
def init_db():
    q("""CREATE TABLE IF NOT EXISTS heat_log(ts INTEGER PRIMARY KEY, s REAL, k REAL, r REAL, soll REAL,
         burn INTEGER, pump INTEGER, mode TEXT, cons REAL, boost INTEGER, sperr INTEGER, w REAL)""")


# ======================= Zapfungen erkennen =======================
# Schwellen (K bzw. min); nach den ersten echten Duschen pruefen und ggf. anpassen
DRAW = {"rate": 0.3,      # schnell fallend: mindestens so viel K in 3 min (Ruhe-/Zirkulationsverlust ~0,05 K)
        "trig": 0.8,      # so viel muss eine Zapfung insgesamt fallen, sonst ist es keine
        "gap": 2,         # kurze Pausen im Abfall (min), die noch zur selben Zapfung gehoeren
        "small": 1.5,     # darunter: nur kleine Zapfung (Haende, Kueche) - wird erfasst, zaehlt nicht im Profil
        "bath": 5.0,      # ab diesem Gesamtabfall: Baden
        "bath_min": 20,   # oder ab dieser Dauer (min): Baden
        "quiet": 4}       # Zapfung ist vorbei, wenn der Speicher so lange nicht weiter faellt (min)
KINDS = {"small": "kleine Zapfung", "shower": "Duschen", "bath": "Baden"}


def init_draw_db():
    q("""CREATE TABLE IF NOT EXISTS hw_draw(ts INTEGER PRIMARY KEY, te INTEGER, s0 REAL, s1 REAL, dk REAL,
         dur INTEGER, burn INTEGER, kind TEXT)""")


def _kind(drop, dur):
    if drop >= DRAW["bath"] or dur >= DRAW["bath_min"]:
        return "bath"
    return "shower" if drop >= DRAW["small"] else "small"


def detect_draws(rows, final_ts):
    """rows: [(ts, s, burn)] je Minute, aufsteigend. -> Liste abgeschlossener Zapfungen (dict).
    'Schnell fallend' heisst: in den letzten 3 min mindestens rate K gefallen (Ruheverlust ~0,05 K / 3 min).
    Eine Zapfung ist eine Folge schnell fallender Minuten (Luecken bis gap min erlaubt), insgesamt mindestens
    trig K. Abgeschlossen ist sie, wenn quiet min lang nichts mehr schnell faellt (bezogen auf final_ts)."""
    n = len(rows)

    def back(i, sec):                   # Index des Werts vor ca. sec Sekunden (oder None)
        k = i
        while k > 0 and rows[k - 1][0] >= rows[i][0] - sec - 30:
            k -= 1
        return k if k < i and rows[i][0] - rows[k][0] >= sec - 30 else None

    fast = []
    for i in range(n):
        k = back(i, 180)
        fast.append(k is not None and rows[k][1] - rows[i][1] >= DRAW["rate"])
    out, i = [], 0
    while i < n:
        if not fast[i]:
            i += 1
            continue
        k0 = back(i, 180)
        e, x = i, i + 1
        while x < n and rows[x][0] - rows[e][0] <= DRAW["gap"] * 60:
            if fast[x]:
                e = x
            x += 1
        if final_ts - rows[e][0] < DRAW["quiet"] * 60:
            break                       # laeuft noch
        a = k0
        z = min(range(a, min(n, e + 3)), key=lambda y: rows[y][1])
        drop = rows[a][1] - rows[z][1]
        if a == 0 and rows[0][0] > rows[i][0] - 240:
            i = e + 1                   # Beginn liegt vor dem Ausschnitt
            continue
        if drop >= DRAW["trig"]:
            dur = max(1, round((rows[e][0] - rows[a][0]) / 60))
            out.append({"ts": rows[a][0], "te": rows[e][0], "s0": rows[a][1], "s1": rows[z][1],
                        "drop": round(drop, 1), "dur": dur,
                        "burn": sum(1 for y in range(a, e + 1) if rows[y][2]), "kind": _kind(drop, dur)})
        i = e + 1
    return out


def scan_draws(t0, t1=None):
    t1 = t1 or int(time.time())
    rows = [(r["ts"], r["s"], r["burn"]) for r in
            q("SELECT ts, s, burn FROM heat_log WHERE ts>=? AND ts<=? AND s IS NOT NULL ORDER BY ts", (t0, t1))]
    last = q("SELECT MAX(te) AS te FROM hw_draw", one=True)
    last_te = (last and last["te"]) or 0
    for d in detect_draws(rows, t1):
        if d["ts"] <= last_te:
            continue                    # schon erfasst (oder ueberlappt eine erfasste)
        q("""INSERT OR IGNORE INTO hw_draw(ts, te, s0, s1, dk, dur, burn, kind) VALUES(?,?,?,?,?,?,?,?)""",
          (d["ts"], d["te"], d["s0"], d["s1"], d["drop"], d["dur"], d["burn"], d["kind"]))
        last_te = d["te"]


def draws(days=28):
    t0 = int(time.time()) - int(days) * 86400
    ev = [dict(r) for r in q("SELECT ts, te, s0, s1, dk AS \"drop\", dur, burn, kind FROM hw_draw WHERE ts>=? ORDER BY ts DESC", (t0,))]
    # Wochenprofil: Anzahl Duschen/Baden je 30-min-Fenster, getrennt nach Mo-Fr und Sa-So
    prof = {"wd": [0] * 48, "we": [0] * 48}
    days_seen = {"wd": set(), "we": set()}
    first = q("SELECT MIN(ts) AS t FROM heat_log WHERE ts>=?", (t0,), one=True)
    t = (first and first["t"]) or int(time.time())
    while t < time.time():              # Tage mit Aufzeichnung zaehlen (fuer "an x von y Tagen")
        lt = time.localtime(t)
        days_seen["we" if lt.tm_wday >= 5 else "wd"].add(time.strftime("%Y-%m-%d", lt))
        t += 3600
    for d in ev:
        if d["kind"] == "small":
            continue
        lt = time.localtime(d["ts"])
        prof["we" if lt.tm_wday >= 5 else "wd"][lt.tm_hour * 2 + lt.tm_min // 30] += 1
    return {"events": ev, "profile": prof, "days": {k: len(v) for k, v in days_seen.items()},
            "kinds": KINDS, "cfg": DRAW}


def _f(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def record(w):
    """Eine Zeile je Minute aus dem status-Endpunkt der Logik."""
    if not w or not w.get("ok"):
        return
    st = w.get("st") or {}
    q("""INSERT OR REPLACE INTO heat_log(ts, s, k, r, soll, burn, pump, mode, cons, boost, sperr, w)
         VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
      (int(time.time()) // 60 * 60, _f(st.get("temp_s")), _f(st.get("temp_k")), _f(st.get("temp_r")),
       _f(st.get("soll")), 1 if st.get("burn") else 0, 1 if st.get("pump") else 0, str(st.get("mode") or ""),
       _f(st.get("cons_total")), 1 if st.get("boost_manual") else 0, 1 if st.get("kessel_sperre") else 0,
       _f(st.get("power"))))


def _day_start(back=0):
    d = now_local().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=back)
    return int(d.timestamp())


def log_series(hours=24):
    """Verlauf: [ts, speicher, kessel, ruecklauf, soll, brenner-Anteil, pumpen-Anteil] je 5 min (24 h) bzw. 30 min."""
    hours = max(1, min(24 * 30, int(hours)))
    step = 300 if hours <= 48 else 1800
    t0 = int(time.time()) - hours * 3600
    rnd = lambda v: None if v is None else round(v, 1)
    return {"step": step, "t0": t0, "rows": [
        [r["b"], rnd(r["s"]), rnd(r["k"]), rnd(r["r"]), rnd(r["soll"]), round(r["burn"] or 0, 2), round(r["pump"] or 0, 2)]
        for r in q(f"""SELECT ts/{step}*{step} AS b, AVG(s) AS s, AVG(k) AS k, AVG(r) AS r, AVG(soll) AS soll,
                          AVG(burn) AS burn, AVG(pump) AS pump FROM heat_log WHERE ts>=? GROUP BY b ORDER BY b""", (t0,))]}


def log_days(n=14):
    """Je Tag: Brennerstarts, Brenner-/Pumpenlaufzeit (min), Oel (L, aus dem Zaehler der Logik), Speicher min/max."""
    out = []
    for i in range(n - 1, -1, -1):
        t0 = _day_start(i)
        t1 = t0 + 86400
        r = q("""SELECT COUNT(*) AS n, SUM(burn) AS bm, SUM(pump) AS pm, MIN(s) AS smin, MAX(s) AS smax,
                        0 AS c0 FROM heat_log WHERE ts>=? AND ts<?""", (t0, t1), one=True)
        st = q("""SELECT COUNT(*) AS n FROM (SELECT burn, LAG(burn) OVER (ORDER BY ts) AS pb FROM heat_log
                  WHERE ts>=? AND ts<?) WHERE burn=1 AND COALESCE(pb,0)=0""", (t0 - 60, t1), one=True)
        # nur Zuwaechse von Minute zu Minute zaehlen (ein zurueckgesetzter Zaehler verfaelscht den Tag nicht)
        o = q("""SELECT SUM(CASE WHEN d>0 AND d<1 THEN d ELSE 0 END) AS l, COUNT(d) AS n FROM
                 (SELECT cons - LAG(cons) OVER (ORDER BY ts) AS d FROM heat_log WHERE ts>=? AND ts<?)""",
              (t0 - 60, t1), one=True)
        oil = o["l"] if o["n"] else None
        out.append({"day": time.strftime("%Y-%m-%d", time.localtime(t0)), "min": r["n"] or 0,
                    "starts": st["n"] or 0, "burn_m": r["bm"] or 0, "pump_m": r["pm"] or 0,
                    "oil": None if oil is None else round(oil or 0, 2),
                    "smin": None if r["smin"] is None else round(r["smin"], 1),
                    "smax": None if r["smax"] is None else round(r["smax"], 1)})
    return out


# ======================= Brennerstoerung (Leistung) =======================
MINW = 120                  # Flamme brennt ab (W), falls die Logik keinen Wert (minW) liefert
_burner = {"low": None, "fault": None, "ok": 0, "ts": 0}


def burner_step(b, ts, burn, w, minw, mins):
    """Ein Messwert je Minute. burn = Relais an, w = Leistung des Brenners.
    b["fault"] = seit wann gestoert (Beginn der Phase ohne Flamme) oder None. Eine Stoerung bleibt stehen, wenn das
    Relais abschaltet (der Brenner ist weiter verriegelt), und endet erst nach zwei Messungen mit Flamme."""
    if not mins:
        b.update(low=None, fault=None, ok=0, ts=ts)
        return
    if w is None:
        return
    if ts - b["ts"] > 300:
        b.update(low=None, ok=0)            # Luecke in der Aufzeichnung: neu zaehlen
    b["ts"] = ts
    if not burn:
        b.update(low=None, ok=0)
    elif w >= minw:
        b["low"] = None
        b["ok"] += 1
        if b["ok"] >= 2:
            b["fault"] = None
    else:
        b["ok"] = 0
        if b["low"] is None:
            b["low"] = ts
        if b["fault"] is None and ts - b["low"] >= mins * 60:
            b["fault"] = b["low"]


def burner_fault():
    """Seit wann der Brenner gestoert ist (Zeitstempel) oder None."""
    return _burner["fault"] if cfg()["ww"]["bf"] else None


def burner_ip():
    w = cfg()["ww"]
    return ip_of(w) if w["on"] else ""


def burner_replay():
    """Nach einem Neustart den Zustand aus der Aufzeichnung herstellen (ohne neue Meldung)."""
    mins = cfg()["ww"]["bf"]
    for r in q("SELECT ts, burn, w FROM heat_log WHERE ts>=? ORDER BY ts", (int(time.time()) - 7 * 86400,)):
        burner_step(_burner, r["ts"], r["burn"], r["w"], MINW, mins)


def _burner_check(w):
    if not w or not w.get("ok"):
        return
    st, c = w.get("st") or {}, w.get("cfg") or {}
    was = _burner["fault"]
    burner_step(_burner, int(time.time()), st.get("burn"), _f(st.get("power")), _f(c.get("minW")) or MINW,
                cfg()["ww"]["bf"])
    now = _burner["fault"]
    title = f"Heizung: {w['name']}"
    if now and not was:
        p = _f(st.get("power")) or 0
        alert("ww", "heating", f"{w['name']}: Brennerstörung – Brenner ist eingeschaltet, läuft aber seit "
              f"{datetime.fromtimestamp(now, TZ):%H:%M} Uhr nicht ({p:.0f} W). Entstörknopf und Öl prüfen.",
              title=title)
    elif was and not now and cfg()["ww"]["bf"]:
        alert("ww", "heating", f"{w['name']}: Brenner läuft wieder", title=title, prio=3)


# ======================= Meldungen bei Stoerung =======================
_last = {}


def _check():
    try:
        v = view(max_age=10)
    except Exception:
        return
    try:
        record(v.get("ww"))
    except Exception as e:
        print("Heizung-Aufzeichnung:", e, flush=True)
    try:
        _burner_check(v.get("ww"))
    except Exception as e:
        print("Brennerstörung:", e, flush=True)
    found = {}
    w = v.get("ww")
    if w and w.get("ok") and (w.get("st") or {}).get("fault"):
        f = w["st"]["fault"].replace("speicher", "Speicherfühler").replace("kessel", "Kesselfühler").replace(",", " und ")
        found["ww"] = (w["name"], f"Störung {f} – Brenner gesperrt")
    for r in v.get("rooms") or []:
        e = (r.get("state") or {}).get("err") if r.get("ok") else ""
        if e:
            found["r:" + r["id"]] = (r["name"], f"Störung: {e}")
    for k, (name, text) in found.items():
        if _last.get(k) != text:
            alert(k, "heating", f"{name}: {text}", title=f"Heizung: {name}")
    _last.clear()
    _last.update({k: t for k, (_, t) in found.items()})


def _alert_name(dev):
    """Name fuer Meldungen mit dev „ww“ bzw. „r:<Heizer-ID>“ (statt der rohen ID in Liste und App)."""
    c = cfg()
    if dev == "ww":
        return c["ww"].get("name") or "Warmwasser"
    rid = dev[2:]
    for r in c["rooms"]:
        if r.get("id") == rid:
            return r.get("name") or "Heizer"
    return "Heizer (entfernt)"


ALERT_NAMES["ww"] = _alert_name
ALERT_NAMES["r:"] = _alert_name


def _loop():
    time.sleep(15)
    try:
        scan_draws(int(time.time()) - 35 * 86400)        # vorhandene Aufzeichnung einmal durchsehen
    except Exception as e:
        print("Zapfungen:", e, flush=True)
    n = 0
    while True:
        _check()
        try:
            scan_draws(int(time.time()) - 7200)
        except Exception as e:
            print("Zapfungen:", e, flush=True)
        n += 1
        if n % 360 == 0:
            q("DELETE FROM heat_log WHERE ts<?", (int(time.time()) - max(KEEP_POWER_DAYS, 30) * 86400,))
            q("DELETE FROM hw_draw WHERE ts<?", (int(time.time()) - 366 * 86400,))
        time.sleep(60 - time.time() % 60 + 2)


def start(bus=None):
    global BUS
    BUS = bus
    init_db()
    init_draw_db()
    try:
        burner_replay()
    except Exception as e:
        print("Brennerstörung:", e, flush=True)
    threading.Thread(target=_loop, daemon=True).start()
    threading.Thread(target=_sp_loop, daemon=True).start()

# ======================= Steckdose + Fuehler (Cloud regelt) =======================
BUS = None
SP_GAP = 60                 # fruehestens 1 min nach dem letzten Schalten wieder einschalten (Relais schonen)
_sp = {}                    # rid -> {"sw": letzter Schaltbefehl, "since": an seit, "seen": Geraet zuletzt an/aus}
_sp_lock = threading.RLock()
_sp_wake = threading.Event()


def _rt():
    v = setting("heizung_sp")
    return v if isinstance(v, dict) else {}


def _rt_set(rid, **kw):
    with _sp_lock:
        v = _rt()
        v[rid] = {**(v.get(rid) or {}), **kw}
        set_setting("heizung_sp", v)


def _in_window(von, bis, hm):
    if not von or not bis or von == bis:
        return True
    return von <= hm < bis if von < bis else (hm >= von or hm < bis)


def _dev_row(dev):
    r = q("SELECT status, online FROM devices WHERE id=?", (dev,), one=True) if dev else None
    return (json.loads(r["status"] or "{}"), bool(r["online"])) if r else (None, False)


def sp_temp(srcs, age=60):
    """Mittelwert der Fuehler; ein Wert gilt 'age' Minuten (danach zaehlt der Fuehler nicht mehr)."""
    import shade
    vals, bad, lst = [], [], []
    for s in srcs or []:
        v, why = shade.source_value(s, age * 60)
        ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        if ok:
            vals.append(float(v))
        else:
            bad.append(why or "?")
        lst.append({"src": s, "label": shade.source_label(s), "value": float(v) if ok else None,
                    "bad": None if ok else (why or "?")})
    return (round(sum(vals) / len(vals), 2) if vals else None), bad, lst


def _kwh(dev, back):
    d = (now_local() - timedelta(days=back)).strftime("%Y-%m-%d")
    r = q("SELECT wh FROM energy WHERE dev=? AND day=?", (dev, d), one=True)
    return round((r["wh"] or 0) / 1000.0, 3) if r else None


def sp_eval(r, now=None):
    """Zustand eines Steckdosen-Heizers: Ziel, Raum, soll geheizt werden? (ohne zu schalten)."""
    now = now or time.time()
    rc = {**SP_DEFAULT, **(r.get("rc") or {})}
    rt = _rt().get(r["id"]) or {}
    st, online = _dev_row(r.get("dev"))
    temp, bad, sens = sp_temp(r.get("srcs"), int(rc.get("age") or 60))
    opened = [w for w in (r.get("win") or []) if (_dev_row(w)[0] or {}).get("contact") is True]
    bu = float(rt.get("bu") or 0)
    boost = bu > now
    inwin = _in_window(rc["von"], rc["bis"], now_local().strftime("%H:%M"))
    if opened:
        tgt, status = rc["frost"], "FENSTER OFFEN – Frostschutz"
    elif boost:
        tgt, status = rc["bt"], "BOOST"
    elif rc["on"] and inwin:
        tgt, status = rc["t"], "HÄLT"
    else:
        tgt, status = rc["frost"], "FROSTSCHUTZ" + ("" if rc["on"] else " (Betrieb aus)")
    out = (st or {}).get("output")
    err = ""
    if not r.get("dev") or st is None:
        err = "Steckdose (Gerät) fehlt"
    elif not online or st.get("link") is False:
        err = f"{dev_name(r['dev'])} nicht erreichbar"
    elif rt.get("lock"):
        err = rt["lock"]
    elif temp is None:
        err = "Temperaturfühler: " + (", ".join(sorted(set(bad))) or "keiner gewählt")
    if err:
        want = False
    elif temp < tgt - rc["hys"]:
        want = True
    elif temp >= tgt:
        want = False
    else:
        want = bool(out)                                # innerhalb der Hysterese: so lassen
    if not err:
        status = ("HEIZT · " if want else "BEREIT · ") + status
    return {"rc": rc, "temp": temp, "tgt": tgt, "want": want, "out": out, "err": err, "online": online,
            "boost": boost, "rest": max(0, int((bu - now) // 60) + (1 if boost else 0)), "opened": opened,
            "status": status, "pwr": (st or {}).get("apower"), "sensors": sens}


def sp_view(r):
    e = sp_eval(r)
    dev = r.get("dev") or ""
    return {"id": r["id"], "name": r["name"], "typ": "sp", "ip": dev_name(dev) if dev else "", "ok": True,
            "cfg": e["rc"], "sensors": e["sensors"], "dev": dev,
            "state": {"temp": e["temp"], "tgt": e["tgt"], "isH": bool(e["out"]), "on": e["rc"]["on"],
                      "isB": e["boost"], "rest": e["rest"], "status": e["status"], "err": e["err"],
                      "pwr": e["pwr"], "winOpen": bool(e["opened"]), "tsrc": len(r.get("srcs") or []),
                      "lock": bool((_rt().get(r["id"]) or {}).get("lock"))},
            "stats": {"d0": _kwh(dev, 0), "d1": _kwh(dev, 1)} if dev else None}


def _sp_switch(r, on, why=""):
    try:
        BUS.switch(r["dev"], on)
    except Exception as ex:
        print(f"Heizer {r['name']}: schalten fehlgeschlagen ({why}):", ex, flush=True)
        return False
    return True


def sp_step():
    if not BUS:
        return
    now = time.time()
    for r in cfg()["rooms"]:
        if r["typ"] != "sp" or not r["on"] or not r.get("dev"):
            continue
        with _sp_lock:
            e = sp_eval(r, now)
            m = _sp.setdefault(r["id"], {"sw": 0, "since": None})
            out = e["out"]
            if out and m["since"] is None:
                m["since"] = now
            elif not out:
                m["since"] = None
            maxon = int(e["rc"].get("maxon") or 0)
            if out and maxon and m["since"] and now - m["since"] > maxon * 60 and not e["err"]:
                msg = f"Sicherheits-Aus nach {maxon} min Dauerbetrieb – bitte quittieren"
                _rt_set(r["id"], lock=msg)
                e["want"], e["err"] = False, msg
            if not e["online"]:
                continue                                 # Geraet fehlt oder ist offline: nichts zu schalten
            if bool(out) == e["want"] and out is not None:
                continue
            if e["want"] and now - m["sw"] < SP_GAP:
                continue                                 # einschalten erst nach der Pause; aus geht immer sofort
            if _sp_switch(r, e["want"], e["status"]):
                m["sw"] = now
                if e["want"]:
                    m["since"] = m["since"] or now
    _drop_cache()


def _sp_loop():
    time.sleep(20)
    while True:
        try:
            sp_step()
        except Exception as ex:
            print("Heizer Steckdose:", ex, flush=True)
        _sp_wake.wait(20)
        _sp_wake.clear()


def sp_cmd(r, cmd):
    rc = {**SP_DEFAULT, **(r.get("rc") or {})}
    if cmd in ("on", "off"):
        sp_cfg(r, {"on": cmd == "on"})
    elif cmd == "ack":
        _rt_set(r["id"], lock="")
        _sp.get(r["id"], {})["since"] = None
    else:
        on = cmd == "boost_on" or (cmd == "boost_toggle" and not float((_rt().get(r["id"]) or {}).get("bu") or 0) > time.time())
        _rt_set(r["id"], bu=time.time() + int(rc["boost"]) * 60 if on else 0)
    _sp_wake.set()


def sp_cfg(r, patch):
    with _sp_lock:
        c = cfg()
        for x in c["rooms"]:
            if x["id"] == r["id"]:
                x["rc"] = {**SP_DEFAULT, **(x.get("rc") or {}), **patch}
                set_setting("heizung", c)
                _sp_wake.set()
                return x["rc"]
    raise HTTPException(404, "Heizer nicht gefunden")


def _sp_released(old, new):
    """Steckdosen, die nicht mehr geregelt werden (entfernt, ausgeblendet, anderes Geraet): einmal ausschalten."""
    keep = {(r["id"], r.get("dev")) for r in new if r["typ"] == "sp" and r["on"]}
    gone = [r for r in old if r.get("typ") == "sp" and r.get("on") and r.get("dev") and (r["id"], r["dev"]) not in keep]
    if gone and BUS:
        def run():
            for r in gone:
                _sp_switch(r, False, "nicht mehr geregelt")
        threading.Thread(target=run, daemon=True).start()


# ======================= API =======================
@router.get("/api/heizung")
def api_view(request: Request):
    return {**view(), "types": TYPES, "can": request.state.user["role"]}


@router.get("/api/heizung/log")
def api_log(request: Request, hours: int = 24):
    return {"series": log_series(hours), "days": log_days(14)}


@router.get("/api/heizung/draws")
def api_draws(request: Request, days: int = 28):
    return draws(max(1, min(366, days)))


@router.get("/api/heizung/config")
def api_cfg(request: Request):
    import shade
    need(request, "admin")
    sens = [x for x in shade.sensors() if x["unit"] == "°C"]
    cont = []
    for d in q("SELECT id, name, status FROM devices WHERE hidden=0"):
        if "contact" in json.loads(d["status"] or "{}"):
            cont.append({"id": d["id"], "name": dev_name(d["id"])})
    return {**cfg(), "sensors": sens, "contacts": cont}


@router.post("/api/heizung/config")
async def api_cfg_save(request: Request):
    need(request, "admin")
    try:
        c = cfg_save(await request.json())
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    _drop_cache()
    return c


@router.post("/api/heizung/ww/boost")
async def api_ww_boost(request: Request):
    need(request, "user")
    d = await request.json()
    try:
        j = http_json(ww_url("boost_trigger?on=" + ("1" if d.get("on") else "0")))
    except Exception as e:
        raise HTTPException(502, str(e))
    _drop_cache()
    return j


@router.post("/api/heizung/ww/cfg")
async def api_ww_cfg(request: Request):
    """Nur geaenderte Schluessel schicken; das Script prueft noch einmal und meldet abgelehnte in 'bad'."""
    need(request, "admin")
    d = await request.json()
    par = {}
    for k, v in (d or {}).items():
        rng = WW_KEYS.get(k)
        if k == "ov":
            par["ov"] = str(float(v))
        elif rng == "t":
            if not (isinstance(v, str) and len(v) == 5 and v[2] == ":"):
                raise HTTPException(400, f"{k}: Zeit als HH:MM")
            par[k] = v
        elif rng:
            x = float(v)
            if not rng[0] <= x <= rng[1]:
                raise HTTPException(400, f"{k}: erlaubt {rng[0]}–{rng[1]}")
            par[k] = str(int(x)) if x == int(x) else str(x)
        else:
            raise HTTPException(400, f"Unbekannte Einstellung {k}")
    if not par:
        raise HTTPException(400, "Nichts zu speichern")
    try:
        j = http_json(ww_url("cfg?" + urllib.parse.urlencode(par)))
    except Exception as e:
        raise HTTPException(502, str(e))
    _drop_cache()
    return j


@router.post("/api/heizung/zirk")
async def api_zirk(request: Request):
    need(request, "user")
    d = await request.json()
    z = cfg()["zirk"]
    try:
        gen2.rpc(ip_of(z), "Switch.Set", {"id": 0, "on": bool(d.get("on"))}, timeout=4)
    except Exception as e:
        raise HTTPException(502, str(e))
    _drop_cache()
    return {"ok": True}


@router.post("/api/heizung/room/{rid}/cmd")
async def api_room_cmd(rid: str, request: Request):
    need(request, "user")
    r = room(rid)
    cmd = (await request.json()).get("cmd")
    if cmd not in CMDS:
        raise HTTPException(400, "Unbekannter Befehl")
    return await asyncio.to_thread(room_cmd, r, cmd)


def room_cmd(r, cmd):
    if r["typ"] == "sp":
        sp_cmd(r, cmd)
        _drop_cache()
        return {"ok": True}
    try:
        kvs_set(ip_of(r), "hl_cmd", cmd)
    except Exception as e:
        raise HTTPException(502, str(e))
    _drop_cache()
    return {"ok": True}


@router.post("/api/heizung/room/{rid}/cfg")
async def api_room_cfg(rid: str, request: Request):
    """Einstellungen eines Heizers aendern: aktuellen hl_cfg lesen, geaenderte Werte einsetzen, zurueckschreiben."""
    need(request, "user")
    return await asyncio.to_thread(room_patch, room(rid), await request.json())


def room_patch(r, d):
    patch = {}
    for k, v in (d or {}).items():
        rng = ROOM_KEYS.get(k)
        if rng == "t":
            if not (isinstance(v, str) and len(v) == 5 and v[2] == ":" and "00:00" <= v <= "23:59"):
                raise HTTPException(400, f"{k}: Zeit als HH:MM")
            patch[k] = v
        elif rng == "b":
            patch[k] = bool(v)
        elif rng:
            x = float(v)
            if not rng[0] <= x <= rng[1]:
                raise HTTPException(400, f"{k}: erlaubt {rng[0]}–{rng[1]}")
            patch[k] = int(round(x)) if k in ("boost", "max", "maxon", "age") else round(x, 1) if k == "hys" else round(x * 2) / 2
        else:
            raise HTTPException(400, f"Unbekannte Einstellung {k}")
    if "max" in patch and r["typ"] != "kv":
        raise HTTPException(400, "Stufe gibt es nur beim Konvektor")
    if r["typ"] == "sp":
        n = sp_cfg(r, patch)
        _drop_cache()
        return {"cfg": n}
    if any(k in patch for k in SP_ONLY):
        raise HTTPException(400, "Frostschutz/Hysterese/Höchstlaufzeit/Fühleralter gibt es nur bei „Steckdose + Fühler“")
    ip = ip_of(r)
    try:
        cur = kvs_get(ip, "hl_cfg")
        n = {**(cur if isinstance(cur, dict) else {}), **patch}
        kvs_set(ip, "hl_cfg", json.dumps(n, separators=(",", ":")))
    except Exception as e:
        raise HTTPException(502, str(e))
    _drop_cache()
    return {"cfg": n}
