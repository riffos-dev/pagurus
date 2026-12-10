# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Verlauf: Messwerte und Zustaende langfristig speichern, als Kurven zeigen, als CSV ausgeben.

Eigene Datenbank data/history.db (SQLite, WAL) mit eigener Sperre – lange Abfragen (ein Jahr) halten den Rest der
Cloud nicht auf, und die Datei laesst sich einzeln sichern oder loeschen.

Messwerte (Leistung, 3EM-Phasen, Temperatur, Feuchte, Helligkeit, Klima, Rollo-Position, Batterie, Victron …):
Jede Minute wird der aktuelle Wert jeder Reihe abgetastet – der zuletzt gemeldete Wert gilt, bis ein neuer kommt,
solange das Geraet erreichbar ist (Batteriefuehler: hoechstens 6 h). Das ergibt ein zeitgewichtetes Mittel; bei
Leistung ist Summe/60 die Energie in Wh. Min/Max kommen zusaetzlich aus allen Meldungen dazwischen.
- h5:  5-Minuten-Werte (n, Summe, Min, Max), werden nach keep_5m Tagen geloescht (verdichtet)
- h60: Stundenwerte, bleiben (oder keep_1h Tage); Jahresansicht fasst sie zu Tagen zusammen
Zustaende (an/aus, Kontakt, Bewegung, Wasser, Rauch, Schloss, Tuer, Eingaenge, online): nur Wechsel mit Zeitstempel (st).
Beim ersten Start wird der vorhandene Leistungsverlauf (power, 31 Tage) und das Klima-Protokoll uebernommen.

Abschalten: HISTORY=0 in der .env (Modul aus) oder Einstellungen → Verlauf (Aufzeichnung aus, Ansicht bleibt).
"""
import csv
import io
import math
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response

import core
from core import DATA, TZ, now_local, setting, set_setting

ENABLED = os.environ.get("HISTORY", "1").strip().lower() not in ("0", "false", "no", "nein", "off", "aus")
DB_FILE = DATA / "history.db"
STEP = 300                      # 5-Minuten-Werte
HOLD_SLEEPY = 6 * 3600          # Batteriefuehler/Schloss: Wert so lange halten
SLEEPY_COMPS = ("sensor:0", "lock:0", "camera:0", "smoke:0")
MAIN_COMPS = ("switch:", "cct:", "rgbw:", "light:", "cover:", "climate:", "pm1:", "fan:")
MAX_SERIES = 12                 # je Abfrage

router = APIRouter()

# ---- Kategorien (abschaltbar) ----
CATS = {
    "power": ("Leistung", True),
    "phases": ("Energiezähler: Phasen L1–L3 (Leistung, Spannung, Strom)", True),
    "electric": ("Spannung, Strom, Frequenz der Steckdosen/Schalter", False),
    "env": ("Temperatur, Feuchte, Helligkeit, Wetter (Fühler, Funkfühler)", True),
    "climate": ("Klimageräte und Thermostate (Raum-, Soll-, Ausblastemperatur)", True),
    "position": ("Rollo-Position", True),
    "battery": ("Batterie", True),
    "victron": ("Victron (Ladung, Spannung, PV …)", True),
    "devtemp": ("Temperatur der Elektronik im Gerät", False),
    "states": ("Zustände: an/aus, Kontakte, Bewegung, Wasser, Schloss, Eingänge", True),
    "online": ("Erreichbarkeit (online/offline)", True),
}
DEFAULT = {"on": True, "keep_5m": 30, "keep_1h": 0, "keep_state": 0}

# key -> (Beschriftung, Einheit, Kategorie)
MET = {
    "power": ("Leistung", "W", "power"),
    "voltage": ("Spannung", "V", "electric"), "current": ("Strom", "A", "electric"),
    "freq": ("Frequenz", "Hz", "electric"),
    "devtemp": ("Temperatur Elektronik", "°C", "devtemp"),
    "position": ("Position", "%", "position"),
    "battery": ("Batterie", "%", "battery"),
    "soil": ("Bodenfeuchte", "%", "env"),
    "cl_room": ("Raumtemperatur (Gerät)", "°C", "climate"),
    "cl_target": ("Solltemperatur", "°C", "climate"),
    "cl_outlet": ("Ausblastemperatur", "°C", "climate"),
    "cl_outdoor": ("Außentemperatur (Gerät)", "°C", "climate"),
}
for _i in (1, 2, 3):
    MET[f"power_l{_i}"] = (f"Leistung L{_i}", "W", "phases")
    MET[f"voltage_l{_i}"] = (f"Spannung L{_i}", "V", "phases")
    MET[f"current_l{_i}"] = (f"Strom L{_i}", "A", "phases")
ENV = {"temperature": ("Temperatur", "°C"), "humidity": ("Feuchte", "%"), "illuminance": ("Helligkeit", "lx"),
       "wind": ("Wind", "km/h"), "gust": ("Böen", "km/h"), "rain": ("Regen heute", "mm"),
       "pressure": ("Luftdruck", "hPa"), "uv": ("UV-Index", "")}
CLIMATE_F = (("current_C", "cl_room"), ("target_C", "cl_target"), ("outlet_C", "cl_outlet"),
             ("outdoor_C", "cl_outdoor"))
ONOFF = {0: "aus", 1: "an"}
STATES = {  # key -> (Beschriftung, Werte, Kategorie)
    "on": ("Ein/Aus", ONOFF, "states"),
    "open": ("Kontakt", {0: "zu", 1: "offen"}, "states"),
    "motion": ("Bewegung", {0: "ruhig", 1: "Bewegung"}, "states"),
    "moisture": ("Wasser", {0: "trocken", 1: "Wasser"}, "states"),
    "compressor": ("Kompressor", {0: "aus", 1: "läuft"}, "states"),
    "smoke": ("Rauch", {0: "kein Rauch", 1: "Rauch"}, "states"),
    "lock": ("Schloss", {}, "states"),
    "door": ("Tür", {}, "states"),
    "online": ("Erreichbar", {0: "offline", 1: "online"}, "online"),
}

_db = None
_dl = threading.RLock()          # Sperre fuer history.db
_ml = threading.Lock()           # Sperre fuer die Puffer im Speicher
_sids = {}                       # (dev, key) -> Reihen-ID
_meta = {}                       # Reihen-ID -> (dev, key, kind)
_cur = {}                        # Reihen-ID -> [Wert, Zeit, Geraet (ohne Kanal), Haltezeit bei offline]
_acc = {}                        # (Reihen-ID, 5-Min-Beginn) -> [n, Summe, Min, Max]
_last_state = {}                 # Reihen-ID -> letzter gespeicherter Zustand
_cfg = None
_started = False


# ======================= Datenbank =======================
def _q(sql, args=(), one=False):
    with _dl:
        cur = _db.execute(sql, args)
        rows = cur.fetchall()
        _db.commit()
    return (rows[0] if rows else None) if one else rows


def init_db():
    global _db
    if not ENABLED or _db is not None:
        return
    DATA.mkdir(parents=True, exist_ok=True)
    new = not DB_FILE.exists()
    _db = sqlite3.connect(DB_FILE, check_same_thread=False, timeout=30)
    _db.row_factory = sqlite3.Row
    if new:
        _db.execute("PRAGMA auto_vacuum=INCREMENTAL")   # nur vor dem ersten Anlegen wirksam
    _db.executescript("""
    PRAGMA journal_mode=WAL;
    PRAGMA synchronous=NORMAL;
    CREATE TABLE IF NOT EXISTS series(id INTEGER PRIMARY KEY, dev TEXT, key TEXT, kind TEXT, first REAL, last REAL,
      UNIQUE(dev, key));
    CREATE TABLE IF NOT EXISTS h5(sid INTEGER, ts INTEGER, n INTEGER, s REAL, mn REAL, mx REAL,
      PRIMARY KEY(sid, ts)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS h60(sid INTEGER, ts INTEGER, n INTEGER, s REAL, mn REAL, mx REAL,
      PRIMARY KEY(sid, ts)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS st(sid INTEGER, ts REAL, v REAL, PRIMARY KEY(sid, ts)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    """)
    _db.commit()
    if not _q("SELECT v FROM meta WHERE k='since'", one=True):
        _q("INSERT INTO meta(k, v) VALUES('since', ?)", (str(int(time.time())),))
    for r in _q("SELECT id, dev, key, kind FROM series"):
        _sids[(r["dev"], r["key"])] = r["id"]
        _meta[r["id"]] = (r["dev"], r["key"], r["kind"])


def _meta_get(k, default=None):
    r = _q("SELECT v FROM meta WHERE k=?", (k,), one=True)
    return r["v"] if r else default


def cfg():
    global _cfg
    if _cfg is None:
        c = {**DEFAULT, **(setting("history", {}) or {})}
        cats = {k: v[1] for k, v in CATS.items()}
        cats.update({k: bool(v) for k, v in (c.get("cats") or {}).items() if k in CATS})
        c["cats"] = cats
        _cfg = c
    return _cfg


def _on(cat):
    c = cfg()
    return _db is not None and c["on"] and c["cats"].get(cat, False)


def _sid(dev, key, kind):
    sid = _sids.get((dev, key))
    if sid is not None:
        return sid
    with _dl:
        _db.execute("INSERT OR IGNORE INTO series(dev, key, kind, first, last) VALUES(?,?,?,?,?)",
                    (dev, key, kind, time.time(), time.time()))
        _db.commit()
        sid = _db.execute("SELECT id FROM series WHERE dev=? AND key=?", (dev, key)).fetchone()[0]
    _sids[(dev, key)] = sid
    _meta[sid] = (dev, key, kind)
    return sid


# ======================= Beschriftung =======================
def key_info(key):
    """(Beschriftung, Einheit, Kategorie, Art) einer Reihe."""
    if key in MET:
        lab, unit, cat = MET[key]
        return lab, unit, cat, "metric"
    if key in STATES:
        lab, _, cat = STATES[key]
        return lab, "", cat, "state"
    kind, _, idx = key.partition(":")
    i = int(idx) if idx.isdigit() else 0
    if kind in ENV:
        lab, unit = ENV[kind]
        if i >= 100:
            lab = f"{lab} Fühler {i - 99}"         # Shelly Add-on: temperature:100 … 104
        elif i:
            lab = f"{lab} {i + 1}"
        return lab, unit, "env", "metric"
    if kind == "input":
        return f"Eingang {i + 1}", "", "states", "state"
    if kind == "vic":
        try:
            import victron
            for f, lab, unit, _ in victron.LABELS:
                if f == idx:
                    return lab + (f" ({unit})" if lab in ("Eingang", "Ausgang") else ""), unit, "victron", "metric"
        except Exception:
            pass
        return idx, "", "victron", "metric"
    return key, "", "states", "metric"


def state_labels(key):
    if key in ("lock", "door"):
        try:
            import nuki
            return dict(nuki.STATE if key == "lock" else nuki.DOOR)
        except Exception:
            return {}
    if key.startswith("input:"):
        return ONOFF
    return STATES.get(key, ("", ONOFF, ""))[1]


# ======================= Aufnahme =======================
def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _feed(dev, key, v, hold=None):
    """Messwert entgegennehmen. hold = so lange gilt der Wert, wenn das Geraet nicht als online gefuehrt wird."""
    lab, unit, cat, _ = key_info(key)
    if not _on(cat):
        return
    sid = _sid(dev, key, "metric")
    now = time.time()
    b = int(now) // STEP * STEP
    with _ml:
        _cur[sid] = [v, now, dev.split("~")[0], hold]
        a = _acc.get((sid, b))
        if a is None:
            _acc[(sid, b)] = [0, 0.0, v, v]
        else:
            a[2] = min(a[2], v)
            a[3] = max(a[3], v)


def _metrics(comp, st):
    out = []
    kind = comp.split(":")[0]
    if kind == "victron":
        try:
            import victron
            for f, _, _, _ in victron.LABELS:
                v = _num(st.get(f))
                if v is not None and f != "temp_C":          # Temperatur kommt als Fuehler (temperature:0)
                    out.append(("vic:" + f, v))
        except Exception:
            pass
        return out
    for k, key in (("apower", "power"), ("voltage", "voltage"), ("current", "current"), ("freq", "freq")):
        v = _num(st.get(k))
        if v is not None:
            out.append((key, v))
    ph = st.get("phases")
    if isinstance(ph, list):
        for i, p in enumerate(ph[:3]):
            if isinstance(p, dict):
                for k, key in (("w", "power_l"), ("v", "voltage_l"), ("a", "current_l")):
                    v = _num(p.get(k))
                    if v is not None:
                        out.append((f"{key}{i + 1}", v))
    t = st.get("temperature")
    if isinstance(t, dict) and comp.startswith(MAIN_COMPS):
        v = _num(t.get("tC"))
        if v is not None:
            out.append(("devtemp", v))
    v = _num(st.get("current_pos"))
    if v is not None:
        out.append(("position", v))
    b = st.get("battery")
    v = _num(b.get("percent") if isinstance(b, dict) else b)
    if v is not None:
        out.append(("battery", v))
    for f, key in CLIMATE_F:
        v = _num(st.get(f))
        if v is not None:
            out.append((key, v))
    return out


def _states(comp, st):
    out = []
    if isinstance(st.get("output"), bool) and not comp.startswith("pm1:"):
        out.append(("on", int(st["output"])))
    for f, key in (("contact", "open"), ("motion", "motion"), ("moisture", "moisture"), ("compressor", "compressor")):
        if isinstance(st.get(f), bool):
            out.append((key, int(st[f])))
    if comp.startswith("lock:"):
        for f, key in (("state", "lock"), ("door", "door")):
            v = _num(st.get(f))
            if v is not None:
                out.append((key, v))
    return out


def on_status(dev, comp, st, new):
    """Aus bus.set_status (nur frische Meldungen): st = Teilmeldung, new = zusammengefuehrter Stand."""
    if _db is None or not cfg()["on"]:
        return
    try:
        hold = _hold(dev) if comp in SLEEPY_COMPS else None
        for key, v in _metrics(comp, st):
            _feed(dev, key, v, hold)
        for key, v in _states(comp, new):
            state(dev, key, v)
    except Exception as e:
        print("Verlauf:", dev, e, flush=True)


def on_sensor(dev, comp, value):
    """Fuehler (temperature:/humidity:/illuminance:, Funkfuehler auch wind:/gust:/rain:/pressure:/uv:) aus
    shade.sensor."""
    if _db is None or value is None:
        return
    v = _num(value)
    if v is not None:
        _feed(dev, comp, v, _hold(dev))


def _hold(dev):
    """Funkfuehler melden alle 30–60 s: Wert nur bis „offline nach“ halten, nicht 6 h."""
    if str(dev).startswith("rtl-"):
        try:
            import rtl433
            return max(2, int(rtl433.cfg()["timeout_min"] or 20)) * 60
        except Exception:
            return 1200
    return HOLD_SLEEPY


def value(dev, key, v, hold=None):
    """Messwert aus Modulen ohne set_status (z. B. Rauchmelder-Batterie, Bodenfeuchte eines Funkfuehlers)."""
    if _db is not None and cfg()["on"]:
        v = _num(v)
        if v is not None:
            _feed(dev, key, v, hold or _hold(dev))


def on_input(dev, comp, d):
    """Eingang im Schaltermodus (state true/false); Taster (state null) werden nicht aufgezeichnet."""
    if _db is not None and isinstance(d, dict) and isinstance(d.get("state"), bool):
        state(dev, comp, int(d["state"]))


def state(dev, key, v, ts=None):
    """Zustandswechsel speichern (nur wenn anders als zuletzt). v=None: unbekannt (Geraet offline)."""
    _, _, cat, _ = key_info(key)
    if not _on(cat):
        return
    sid = _sid(dev, key, "state")
    if sid not in _last_state:
        r = _q("SELECT v FROM st WHERE sid=? ORDER BY ts DESC LIMIT 1", (sid,), one=True)
        _last_state[sid] = r["v"] if r else "-"
    if _last_state[sid] == v:
        return
    _last_state[sid] = v
    t = ts or time.time()
    _q("INSERT OR REPLACE INTO st(sid, ts, v) VALUES(?,?,?)", (sid, round(t, 1), v))


def on_online(dev, online):
    """Aus bus.seen: Erreichbarkeit; beim Wegfallen werden die Zustaende des Geraets „unbekannt“
    (ausser bei Batteriefuehlern und Schloessern, die nur schlafen)."""
    if _db is None or not cfg()["on"]:
        return
    try:
        state(dev, "online", 1 if online else 0)
        if online:
            return
        r = core.q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
        if r and (r["comp"] or "") in SLEEPY_COMPS:
            return
        for (d, key), sid in list(_sids.items()):
            if d != dev or _meta.get(sid, ("", "", ""))[2] != "state" or key == "online":
                continue
            if sid not in _last_state:
                r = _q("SELECT v FROM st WHERE sid=? ORDER BY ts DESC LIMIT 1", (sid,), one=True)
                _last_state[sid] = r["v"] if r else "-"
            if _last_state[sid] not in (None, "-"):
                state(dev, key, None)
    except Exception as e:
        print("Verlauf:", dev, e, flush=True)


# ======================= Abtasten + Schreiben =======================
def _tick(t):
    """Jede volle Minute: aktuellen Wert jeder Reihe in den 5-Minuten-Puffer, abgeschlossene Puffer schreiben."""
    online, sleepy = set(), set()
    for r in core.q("SELECT id, online, comp FROM devices"):
        if r["online"]:
            online.add(r["id"])
        if (r["comp"] or "") in SLEEPY_COMPS:
            sleepy.add(r["id"])
    b = (t - 60) // STEP * STEP                    # die abgelaufene Minute gehoert in diesen Puffer
    with _ml:
        for sid, (v, tr, dev, hold) in list(_cur.items()):
            d = _meta.get(sid, (dev,))[0]
            on = (d in online or dev in online) and d not in sleepy and dev not in sleepy
            if not on and not (hold and t - tr <= hold):
                if t - tr > 86400 * 2:
                    _cur.pop(sid, None)               # lange nichts gehoert: vergessen
                continue
            a = _acc.get((sid, b))
            if a is None:
                _acc[(sid, b)] = [1, v, v, v]
            else:
                a[0] += 1
                a[1] += v
    _write(t, lambda k: k[1] + STEP <= t)


def _write(t, done):
    """Puffer (alle, fuer die done(key) gilt) in h5/h60 schreiben – Upsert, Teilstuecke addieren sich."""
    rows, touched = [], set()
    with _ml:
        for k in [k for k in _acc if done(k)]:
            n, s, mn, mx = _acc.pop(k)
            if n == 0:                                 # nur Meldungen, nie abgetastet (z. B. gleich offline)
                n, s = 1, (mn + mx) / 2
            rows.append((k[0], k[1], n, s, mn, mx))
            touched.add(k[0])
    if not rows:
        return
    up = """ON CONFLICT(sid, ts) DO UPDATE SET n=n+excluded.n, s=s+excluded.s, mn=MIN(mn, excluded.mn),
            mx=MAX(mx, excluded.mx)"""
    with _dl:
        _db.executemany("INSERT INTO h5(sid, ts, n, s, mn, mx) VALUES(?,?,?,?,?,?) " + up, rows)
        _db.executemany("INSERT INTO h60(sid, ts, n, s, mn, mx) VALUES(?,?,?,?,?,?) " + up,
                        [(r[0], r[1] // 3600 * 3600, *r[2:]) for r in rows])
        _db.executemany("UPDATE series SET last=? WHERE id=?", [(t, s) for s in touched])
        _db.commit()


def cleanup(full=False):
    """Alte 5-Minuten-Werte loeschen (Stundenwerte bleiben), optional Stunden/Zustaende; Datei verkleinern."""
    c = cfg()
    now = int(time.time())
    with _dl:
        _db.execute("DELETE FROM h5 WHERE ts<?", (now - max(1, int(c["keep_5m"])) * 86400,))
        if int(c["keep_1h"] or 0) > 0:
            _db.execute("DELETE FROM h60 WHERE ts<?", (now - max(31, int(c["keep_1h"])) * 86400,))
        if int(c["keep_state"] or 0) > 0:
            _db.execute("DELETE FROM st WHERE ts<?", (now - max(7, int(c["keep_state"])) * 86400,))
        _db.commit()
        if full:
            _db.execute("PRAGMA incremental_vacuum")
            _db.execute("PRAGMA optimize")
            _db.commit()


def _loop():
    last_clean = 0
    while True:
        now = time.time()
        nxt = (int(now) // 60 + 1) * 60
        time.sleep(max(0.5, nxt - now + 0.2))
        try:
            _tick(nxt)
        except Exception as e:
            print("Verlauf:", e, flush=True)
        try:
            if time.time() - last_clean > 6 * 3600:
                cleanup(full=now_local().hour < 6 or not last_clean)
                last_clean = time.time()
        except Exception as e:
            print("Verlauf aufräumen:", e, flush=True)


def flush_now():
    """Offene Puffer sofort schreiben (Herunterfahren); nach dem Neustart kommen weitere Werte dazu."""
    if _db is not None:
        _write(int(time.time()), lambda k: True)


# ======================= Vorhandenes uebernehmen =======================
def backfill():
    """Einmalig: Leistungsverlauf (power, Minutenwerte) und Klima-Protokoll aus cloud.db uebernehmen –
    nur Zeiten vor dem Start des Verlaufs, damit nichts doppelt zaehlt."""
    if _meta_get("backfill"):
        return
    since = int(_meta_get("since", str(int(time.time()))))
    end5 = since // STEP * STEP
    end60 = since // 3600 * 3600
    n = 0
    try:
        if _on("power"):
            for d in [r["dev"] for r in core.q("SELECT DISTINCT dev FROM power")]:
                rows = core.q("""SELECT ts/300*300 AS b, COUNT(*) AS n, SUM(w) AS s, MIN(w) AS mn,
                                 MAX(COALESCE(wmax, w)) AS mx FROM power WHERE dev=? AND ts<? GROUP BY b""",
                              (d, end5))
                n += _put(d, "power", rows, end60)
        if _on("climate"):
            for d in [r["dev"] for r in core.q("SELECT DISTINCT dev FROM climate_log")]:
                for col, key in (("unit", "cl_room"), ("target", "cl_target"), ("outlet", "cl_outlet")):
                    rows = core.q(f"""SELECT ts/300*300 AS b, COUNT({col}) AS n, SUM({col}) AS s, MIN({col}) AS mn,
                                      MAX({col}) AS mx FROM climate_log WHERE dev=? AND ts<? AND {col} IS NOT NULL
                                      GROUP BY b""", (d, end5))
                    n += _put(d, key, rows, end60)
    except Exception as e:
        print("Verlauf übernehmen:", e, flush=True)
        return
    _q("INSERT OR REPLACE INTO meta(k, v) VALUES('backfill', ?)", (str(int(time.time())),))
    if n:
        print(f"Verlauf: {n} 5-Minuten-Werte aus dem bisherigen Verlauf übernommen", flush=True)


def _put(dev, key, rows, end60):
    rows = [r for r in rows if r["n"]]
    if not rows:
        return 0
    sid = _sid(dev, key, "metric")
    h = {}
    for r in rows:
        x = h.setdefault(r["b"] // 3600 * 3600, [0, 0.0, r["mn"], r["mx"]])
        x[0] += r["n"]
        x[1] += r["s"]
        x[2] = min(x[2], r["mn"])
        x[3] = max(x[3], r["mx"])
    keep = int(time.time()) - int(cfg()["keep_5m"]) * 86400
    with _dl:
        _db.executemany("INSERT OR IGNORE INTO h5(sid, ts, n, s, mn, mx) VALUES(?,?,?,?,?,?)",
                        [(sid, r["b"], r["n"], r["s"], r["mn"], r["mx"]) for r in rows if r["b"] >= keep])
        # Stunde, in der der Verlauf begann: dort zaehlt der Verlauf selbst schon mit – nur ganze Stunden davor
        _db.executemany("INSERT OR IGNORE INTO h60(sid, ts, n, s, mn, mx) VALUES(?,?,?,?,?,?)",
                        [(sid, k, *v) for k, v in h.items() if k < end60])
        first = min(r["b"] for r in rows)
        _db.execute("UPDATE series SET first=MIN(first, ?) WHERE id=?", (first, sid))
        _db.commit()
    return len(rows)


def seed(dev, key, points):
    """Demo: Messwerte [(ts, Wert)] als Minutenwerte eintragen."""
    if _db is None:
        return
    sid = _sid(dev, key, "metric")
    b5, b60 = {}, {}
    for ts, v in points:
        for tab, step in ((b5, STEP), (b60, 3600)):
            x = tab.setdefault(int(ts) // step * step, [0, 0.0, v, v])
            x[0] += 1
            x[1] += v
            x[2] = min(x[2], v)
            x[3] = max(x[3], v)
    with _dl:
        _db.executemany("INSERT OR IGNORE INTO h5(sid, ts, n, s, mn, mx) VALUES(?,?,?,?,?,?)",
                        [(sid, k, *v) for k, v in b5.items()])
        _db.executemany("INSERT OR IGNORE INTO h60(sid, ts, n, s, mn, mx) VALUES(?,?,?,?,?,?)",
                        [(sid, k, *v) for k, v in b60.items()])
        if points:
            _db.execute("UPDATE series SET first=MIN(first, ?) WHERE id=?", (points[0][0], sid))
        _db.commit()


def seed_states(dev, key, changes):
    """Demo: Zustandswechsel [(ts, Wert)]."""
    if _db is None:
        return
    sid = _sid(dev, key, "state")
    with _dl:
        _db.executemany("INSERT OR IGNORE INTO st(sid, ts, v) VALUES(?,?,?)", [(sid, ts, v) for ts, v in changes])
        if changes:
            _db.execute("UPDATE series SET first=MIN(first, ?) WHERE id=?", (changes[0][0], sid))
        _db.commit()
    _last_state.pop(sid, None)


# ======================= Geraet loeschen / umbenennen =======================
def forget(dev):
    if _db is None:
        return
    sids = [sid for (d, _), sid in _sids.items() if d == dev]
    _delete(sids)


def _delete(sids):
    if not sids:
        return
    with _ml:
        for k in [k for k in _acc if k[0] in sids]:
            _acc.pop(k, None)
        for s in sids:
            _cur.pop(s, None)
    with _dl:
        for s in sids:
            for t in ("h5", "h60", "st"):
                _db.execute(f"DELETE FROM {t} WHERE sid=?", (s,))
            _db.execute("DELETE FROM series WHERE id=?", (s,))
        _db.commit()
    for k in [k for k, v in _sids.items() if v in sids]:
        _sids.pop(k, None)
    for s in sids:
        _meta.pop(s, None)
        _last_state.pop(s, None)


def rename(old, new):
    """Geraete-ID umschreiben (auch Kanaele old~1)."""
    if _db is None:
        return
    with _dl:
        rows = _db.execute("SELECT id, dev FROM series WHERE dev=? OR dev LIKE ?", (old, old + "~%")).fetchall()
        for r in rows:
            nd = new + r["dev"][len(old):]
            if _db.execute("SELECT 1 FROM series WHERE dev=? AND key=(SELECT key FROM series WHERE id=?)",
                           (nd, r["id"])).fetchone():
                continue                                   # gibt es unter der neuen ID schon: alte bleibt stehen
            _db.execute("UPDATE series SET dev=? WHERE id=?", (nd, r["id"]))
        _db.commit()
        _sids.clear()
        _meta.clear()
        for r in _db.execute("SELECT id, dev, key, kind FROM series").fetchall():
            _sids[(r["dev"], r["key"])] = r["id"]
            _meta[r["id"]] = (r["dev"], r["key"], r["kind"])


# ======================= Abfrage =======================
MONTHS_L = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
            "November", "Dezember"]
DAYS_L = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def _midnight(d):
    return datetime(d.year, d.month, d.day, tzinfo=TZ).timestamp()


def period(kind, day):
    """(Beginn, Ende, Titel, voriger Tag, naechster Tag oder None, Aufloesung)."""
    try:
        d = date.fromisoformat(day) if day else now_local().date()
    except ValueError:
        d = now_local().date()
    if kind == "day":
        t0, t1 = d, d + timedelta(days=1)
        title = f"{DAYS_L[d.weekday()]}, {d.strftime('%d.%m.%Y')}"
        prv, nxt, res = d - timedelta(days=1), d + timedelta(days=1), STEP
    elif kind == "week":
        t0 = d - timedelta(days=d.weekday())
        t1 = t0 + timedelta(days=7)
        title = f"KW {t0.isocalendar()[1]} · {t0.strftime('%d.%m.')}–{(t1 - timedelta(days=1)).strftime('%d.%m.%Y')}"
        prv, nxt, res = t0 - timedelta(days=7), t1, 3600
    elif kind == "month":
        t0 = d.replace(day=1)
        t1 = (t0 + timedelta(days=32)).replace(day=1)
        title = f"{MONTHS_L[d.month - 1]} {d.year}"
        prv, nxt, res = (t0 - timedelta(days=1)).replace(day=1), t1, 3600
    else:
        kind = "year"
        t0, t1 = date(d.year, 1, 1), date(d.year + 1, 1, 1)
        title = str(d.year)
        prv, nxt, res = date(d.year - 1, 1, 1), t1, 86400
    today = now_local().date()
    return kind, _midnight(t0), _midnight(t1), title, prv.isoformat(), (nxt.isoformat() if nxt <= today else None), res


def _res_for(start, end):
    span = end - start
    return STEP if span <= 2.5 * 86400 else 3600 if span <= 62 * 86400 else 86400


def _metric_points(sid, start, end, res):
    """[[ts, Mittel, Min, Max, Summe, n], …] – Puffer im Speicher eingerechnet."""
    if res == STEP and start < time.time() - int(cfg()["keep_5m"]) * 86400 + STEP:
        res = 3600                                     # 5-Minuten-Werte schon verdichtet
    tab = "h5" if res == STEP else "h60"
    rows = _q(f"SELECT ts, n, s, mn, mx FROM {tab} WHERE sid=? AND ts>=? AND ts<? ORDER BY ts",
              (sid, int(start), int(end)))
    agg = {}

    def add(ts, n, s, mn, mx):
        if res == 86400:
            ts = int(_midnight(datetime.fromtimestamp(ts, TZ).date()))
        elif res == 3600:
            ts = ts // 3600 * 3600
        x = agg.get(ts)
        if x is None:
            agg[ts] = [n, s, mn, mx]
        else:
            x[0] += n
            x[1] += s
            x[2] = min(x[2], mn)
            x[3] = max(x[3], mx)
    for r in rows:
        add(r["ts"], r["n"], r["s"], r["mn"], r["mx"])
    with _ml:
        pend = [(k[1], *v) for k, v in _acc.items() if k[0] == sid and start <= k[1] < end]
    for ts, n, s, mn, mx in pend:
        if n == 0:
            n, s = 1, (mn + mx) / 2
        add(ts, n, s, mn, mx)
    return [[ts, x[1] / x[0], x[2], x[3], x[1], x[0]] for ts, x in sorted(agg.items())], res


def _r(v):
    if v is None:
        return None
    a = abs(v)
    return round(v, 3 if a < 10 else 2 if a < 100 else 1 if a < 10000 else 0)


def _metric(sid, key, start, end, res):
    pts, res = _metric_points(sid, start, end, res)
    lab, unit, cat, _ = key_info(key)
    stats = {}
    if pts:
        n = sum(p[5] for p in pts)
        lo = min(pts, key=lambda p: p[2])
        hi = max(pts, key=lambda p: p[3])
        stats = {"avg": _r(sum(p[4] for p in pts) / n) if n else None, "min": _r(lo[2]), "min_ts": lo[0],
                 "max": _r(hi[3]), "max_ts": hi[0], "last": _r(pts[-1][1])}
        if unit == "W":
            stats["wh"] = round(sum(p[4] for p in pts) / 60.0, 1)    # Minutenabtastung: Summe/60 = Wh
    return {"kind": "metric", "unit": unit, "res": res,
            "pts": [[p[0], _r(p[1]), _r(p[2]), _r(p[3])] for p in pts], "stats": stats}


def _state(sid, key, start, end):
    r = _q("SELECT v FROM st WHERE sid=? AND ts<? ORDER BY ts DESC LIMIT 1", (sid, start), one=True)
    init = r["v"] if r else None
    chg = [[x["ts"], x["v"]] for x in _q("SELECT ts, v FROM st WHERE sid=? AND ts>=? AND ts<? ORDER BY ts",
                                         (sid, start, end))]
    stop = min(end, time.time())
    dur, cnt, prev, pv = {}, {}, start, init
    for ts, v in chg + [[stop, None]]:
        if pv is not None and ts > prev:
            k = str(int(pv)) if float(pv).is_integer() else str(pv)
            dur[k] = dur.get(k, 0) + (min(ts, stop) - prev)
        if ts < stop and v is not None and v != pv:
            k = str(int(v)) if float(v).is_integer() else str(v)
            cnt[k] = cnt.get(k, 0) + 1
        prev, pv = ts, v
    labels = {str(k): v for k, v in state_labels(key).items()}
    return {"kind": "state", "init": init, "chg": chg, "labels": labels,
            "stats": {"dur": {k: round(v) for k, v in dur.items()}, "count": cnt}}


def _devinfo():
    return {r["id"]: r for r in core.q("SELECT id, name, room, comp, hidden FROM devices")}


def _series_row(r, devs):
    lab, unit, cat, kind = key_info(r["key"])
    d = devs.get(r["dev"])
    return {"id": r["id"], "dev": r["dev"], "name": (d["name"] if d and d["name"] else r["dev"]),
            "room": (d["room"] if d else "") or "", "key": r["key"], "label": lab, "unit": unit, "cat": cat,
            "kind": r["kind"] or kind, "first": r["first"], "last": r["last"], "gone": d is None}


def has_data():
    return _db is not None and bool(_sids)


def series_list():
    if _db is None:
        return []
    devs = _devinfo()
    return [_series_row(r, devs) for r in _q("SELECT * FROM series ORDER BY dev, key")]


def data(ids, kind="day", day="", start=0.0, end=0.0):
    sids = []
    for x in str(ids or "").split(","):
        if x.strip().isdigit() and int(x) not in sids:
            sids.append(int(x))
    sids = sids[:MAX_SERIES]
    if start and end and end > start:
        res = _res_for(start, end)
        title = f"{datetime.fromtimestamp(start, TZ).strftime('%d.%m.%Y %H:%M')} – " \
                f"{datetime.fromtimestamp(end, TZ).strftime('%d.%m.%Y %H:%M')}"
        kind, prv, nxt = "range", None, None
    else:
        kind, start, end, title, prv, nxt, res = period(kind, day)
    devs = _devinfo()
    rows = {r["id"]: r for r in _q(f"SELECT * FROM series WHERE id IN ({','.join('?' * len(sids))})", sids)} \
        if sids else {}
    out = []
    for sid in sids:
        r = rows.get(sid)
        if not r:
            continue
        s = _series_row(r, devs)
        s.update(_state(sid, r["key"], start, end) if s["kind"] == "state" else _metric(sid, r["key"], start, end, res))
        out.append(s)
    return {"kind": kind, "start": start, "end": end, "now": time.time(), "title": title, "prev": prv, "next": nxt,
            "res": res, "series": out}


def export_csv(ids, kind="day", day="", start=0.0, end=0.0):
    d = data(ids, kind, day, start, end)
    buf = io.StringIO()
    buf.write("﻿")                            # BOM: Excel erkennt UTF-8
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Zeit", "Gerät", "Raum", "Messwert", "Einheit", "Mittel", "Minimum", "Maximum", "Zustand"])
    fmt = "%d.%m.%Y" if d["res"] == 86400 else "%d.%m.%Y %H:%M"
    rows = []

    def num(v):
        return "" if v is None else str(v).replace(".", ",")
    for s in d["series"]:
        if s["kind"] == "metric":
            for p in s["pts"]:
                rows.append((p[0], [s["name"], s["room"], s["label"], s["unit"], num(p[1]), num(p[2]), num(p[3]), ""]))
        else:
            for ts, v in ([[d["start"], s["init"]]] if s["init"] is not None else []) + s["chg"]:
                txt = "unbekannt" if v is None else s["labels"].get(str(int(v)) if float(v).is_integer() else str(v),
                                                                     num(v))
                rows.append((ts, [s["name"], s["room"], s["label"], "",
                                  num(int(v)) if v is not None and float(v).is_integer() else num(v), "", "", txt]))
    rows.sort(key=lambda x: x[0])
    for ts, r in rows:
        w.writerow([datetime.fromtimestamp(ts, TZ).strftime(fmt)] + r)
    name = f"verlauf_{datetime.fromtimestamp(d['start'], TZ).strftime('%Y-%m-%d')}_{d['kind']}.csv"
    return buf.getvalue(), name


def stats():
    if _db is None:
        return {}
    size = 0
    for suf in ("", "-wal", "-shm"):
        try:
            size += os.path.getsize(str(DB_FILE) + suf)
        except OSError:
            pass
    c = {t: _q(f"SELECT COUNT(*) AS n FROM {t}", one=True)["n"] for t in ("series", "h5", "h60", "st")}
    since = _q("SELECT MIN(first) AS f FROM series", one=True)["f"]
    return {"size": size, "rows": c, "since": since}


# ======================= API =======================
def _need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    u = getattr(request.state, "user", None) or {}
    if order.get(u.get("role"), -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _off():
    if _db is None:
        raise HTTPException(409, "Verlauf ist abgeschaltet (HISTORY=0 in der .env)")


@router.get("/api/history/series")
def api_series():
    _off()
    return series_list()


@router.get("/api/history/data")
def api_data(ids: str = "", kind: str = "day", date: str = "", start: float = 0, end: float = 0):
    _off()
    return data(ids, kind, date, start, end)


@router.get("/api/history/export.csv")
def api_csv(ids: str = "", kind: str = "day", date: str = "", start: float = 0, end: float = 0):
    _off()
    body, name = export_csv(ids, kind, date, start, end)
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/api/history/config")
def api_config():
    c = cfg() if _db is not None else {**DEFAULT, "cats": {}}
    return {"enabled": _db is not None, **c, "cat_names": {k: v[0] for k, v in CATS.items()}, **stats()}


@router.post("/api/history/config")
async def api_config_set(request: Request):
    global _cfg
    _need(request, "admin")
    _off()
    d = await request.json()
    c = {**cfg()}
    if "on" in d:
        c["on"] = bool(d["on"])
    if "keep_5m" in d:
        c["keep_5m"] = max(1, min(400, int(d["keep_5m"] or 30)))
    for k, lo in (("keep_1h", 31), ("keep_state", 7)):      # 0 = unbegrenzt
        if k in d:
            v = int(d[k] or 0)
            c[k] = 0 if v <= 0 else max(lo, min(36500, v))
    if isinstance(d.get("cats"), dict):
        c["cats"] = {**c["cats"], **{k: bool(v) for k, v in d["cats"].items() if k in CATS}}
    set_setting("history", c)
    _cfg = None
    return api_config()


@router.post("/api/history/delete")
async def api_delete(request: Request):
    """Verlauf einzelner Reihen loeschen (ids) oder alles (all=true)."""
    _need(request, "admin")
    _off()
    d = await request.json()
    if d.get("all"):
        sids = list(_meta)
    else:
        sids = [int(x) for x in d.get("ids") or [] if str(x).isdigit()]
    _delete(sids)
    if d.get("all"):
        with _dl:
            _db.execute("PRAGMA incremental_vacuum")
            _db.commit()
    return {"deleted": len(sids)}


def start():
    global _started
    if _db is None or _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="history").start()

    def later():
        time.sleep(20)                               # Demo legt ihren Verlauf beim Start an
        backfill()
    threading.Thread(target=later, daemon=True).start()
