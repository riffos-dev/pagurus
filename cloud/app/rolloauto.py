# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Automatik je Rollo: jedes Rollo bekommt seine eigene, einstellbare Steuerung (Rubrik Rollos → „Automatik“).

Bausteine, jeder einzeln an/aus:
- Oeffnen / Schliessen: Uhrzeit, Sonnenauf-/-untergang mit Versatz oder Helligkeit (Daemmerung), frueheste und
  spaeteste Zeit, eigene Zeiten am Wochenende, Zufallsversatz, Tage, Zielposition.
- Beschattung: Sonnenstand (Fassade, Hoehe), Temperatur aussen/innen, Hoechstwert heute, Helligkeit, Einstrahlung,
  Bewoelkung, Zeitfenster, Tage, Zielposition, Verzoegerung, danach oeffnen / vorige Position / stehen lassen.
  Geprueft wird wie bei den Beschattungsregeln (shade.evaluate).
- Wind/Sturm: Fuehler (Wind/Boeen, z. B. Funk-Wetterstation) oder Wetter, ab km/h auf die Schutzposition,
  Freigabe erst, wenn der Wert N min unter (Schwelle − Abstand) bleibt.
- Frostschutz: wie unter Beschattung → Einstellungen, eigene Schwelle (auch mit Fuehler) oder aus.
- Aussperrschutz: Tuer-/Fensterkontakte. Offen: kein Fahren unter X % – auch nicht durch Zeitplaene, Regeln, Szenen,
  Beschattungsregeln (guard) und auf Wunsch „Alle zu“; beim Oeffnen hochfahren; nach dem Schliessen nachholen.
- Handbedienung: Automatik ruht bis zum naechsten Oeffnen/Schliessen, bis zum naechsten Schaltpunkt oder N min.

Vorrang: Aussperrschutz > Sturm > Frost > Handbedienung > Beschattung > Oeffnen/Schliessen.
Gefahren wird nur bei einem Wechsel – wer das Rollo dazwischen von Hand stellt, behaelt seine Position.
Mehrere Rollos fahren versetzt (coverq), Sturm- und Aussperrschutz sofort.
„Aus“ schaltet alles dieses Rollos ab (auch Sturm/Aussperrschutz), „Heute pausieren“ nur Zeiten und Beschattung.
"""
import copy
import hashlib
import json
import threading
import time
from datetime import datetime, timedelta

import coverq
import shade
from core import TZ, alert, dev_name, now_local, q, setting

BUS = None
_lock = threading.RLock()
_kick = threading.Event()
LOG_MAX = 20

_WE = {"on": False, "kind": "time", "time": "08:30", "offset": 0, "earliest": "", "latest": ""}
DEFAULT = {
    "open": {"on": False, "kind": "sunrise", "time": "07:00", "offset": 0, "earliest": "07:00", "latest": "",
             "lux_src": "", "lux": 3000, "lux_min": 5, "rand": 0, "days": 127, "pos": 100,
             "we": {**_WE, "time": "08:30", "earliest": "08:30"}},
    "close": {"on": False, "kind": "sunset", "time": "21:00", "offset": 15, "earliest": "", "latest": "22:30",
              "lux_src": "", "lux": 30, "lux_min": 5, "rand": 0, "days": 127, "pos": 0,
              "we": {**_WE, "time": "22:30"}},
    "shade": {"on": False, "sun": True, "azimuth": 180, "width": 70, "elev_min": 10, "elev_max": 90,
              "temp_src": "wx:temp", "temp_on": 24, "temp_off": 21, "in_src": "", "in_on": 23, "fc_on": None,
              "lux_src": "", "lux_on": 0, "rad_min": 0, "clouds_max": None, "pos": 30, "delay_on": 5,
              "delay_off": 15, "from": "", "to": "", "days": 127, "end": "open"},
    "wind": {"on": False, "src": "wx:gusts", "kmh": 60, "hyst": 15, "release_min": 15, "for_s": 0, "pos": 0,
             "fallback": True},
    "frost": {"mode": "global", "src": "wx:temp", "c": 0},
    "lock": {"on": False, "sensors": [], "pos": 100, "open_on_open": True, "all": True, "close_delay": 20},
    "manual": {"mode": "base", "min": 120},
}
PARTS = ("open", "close", "shade", "wind", "frost", "lock", "manual")
LUX_WIN = {"open": ("05:00", "10:00"), "close": ("15:00", "23:30")}

# Vorlagen (die alten Shelly-Cloud-Szenen „Heiss“, „Sturm“ und „Hell Westen“ und ein Tag-/Nacht-Grundgeruest)
TEMPLATES = [
    {"id": "tagnacht", "name": "Tag/Nacht", "txt": "Auf bei Sonnenaufgang (frühestens 7:00, Sa/So 8:30), zu 15 min "
     "nach Sonnenuntergang (spätestens 22:30)",
     "cfg": {"open": {"on": True, "kind": "sunrise", "offset": 0, "earliest": "07:00", "latest": "", "pos": 100,
                      "we": {"on": True, "kind": "sunrise", "offset": 0, "earliest": "08:30", "latest": ""}},
             "close": {"on": True, "kind": "sunset", "offset": 15, "earliest": "", "latest": "22:30", "pos": 0,
                       "we": {"on": False}}}},
    {"id": "heiss", "name": "Heiß", "txt": "Wie die alte Shelly-Szene: 6–16 Uhr, über 25 °C außen und klar oder "
     "leicht bewölkt → 30 %",
     "cfg": {"shade": {"on": True, "sun": False, "temp_src": "wx:temp", "temp_on": 25, "temp_off": 23,
                       "in_src": "", "fc_on": None, "lux_src": "", "lux_on": 0, "rad_min": 0, "clouds_max": 25,
                       "pos": 30, "delay_on": 5, "delay_off": 30, "from": "06:00", "to": "16:00", "days": 127,
                       "end": "none"}}},
    {"id": "sturm", "name": "Sturm", "txt": "Wie die alte Shelly-Szene: Sturm (Windstärke 10, ab 89 km/h) → zu, "
     "wieder frei 15 min nach Abflauen unter 75 km/h",
     "cfg": {"wind": {"on": True, "src": "wx:wind", "kmh": 89, "hyst": 14, "release_min": 15, "for_s": 0, "pos": 0,
                      "fallback": True}}},
    {"id": "hell", "name": "Hell", "txt": "Wie die alte Szene „Hell Westen“: 11–22 Uhr, Helligkeit über 8.500 lx → 30 %",
     "cfg": {"shade": {"on": True, "sun": False, "temp_src": "", "in_src": "", "fc_on": None, "lux_on": 8500,
                       "rad_min": 0, "clouds_max": None, "pos": 30, "delay_on": 2, "delay_off": 15,
                       "from": "11:00", "to": "22:00", "days": 127, "end": "none"}}},
]


def init_db():
    q("""CREATE TABLE IF NOT EXISTS rollo_auto(dev TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, cfg TEXT,
         state TEXT DEFAULT '{}')""")


# ======================= Einstellungen =======================
def _merge(base, add):
    out = copy.deepcopy(base)
    for k, v in (add or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _f(v, d, lo=None, hi=None):
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        x = d
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def _hm_ok(s, empty=True):
    s = str(s or "").strip()
    if not s:
        return "" if empty else None
    try:
        h, m = s.split(":")[:2]
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return f"{h:02d}:{m:02d}"
    except (ValueError, TypeError):
        pass
    raise ValueError(f"Uhrzeit „{s}“ ungültig (HH:MM)")


def _norm_slot(s, d):
    s = _merge(d, s)
    out = {"on": bool(s["on"]), "kind": s["kind"] if s["kind"] in ("time", "sunrise", "sunset", "lux") else d["kind"],
           "time": _hm_ok(s["time"], False) or d["time"], "offset": int(_f(s["offset"], 0, -240, 240)),
           "earliest": _hm_ok(s["earliest"]), "latest": _hm_ok(s["latest"]), "lux_src": str(s.get("lux_src") or ""),
           "lux": _f(s["lux"], d["lux"], 0, 200000), "lux_min": int(_f(s["lux_min"], 5, 0, 120)),
           "rand": int(_f(s["rand"], 0, 0, 120)), "days": int(_f(s["days"], 127, 0, 127)),
           "pos": int(round(_f(s["pos"], d["pos"], 0, 100)))}
    w = _merge(d["we"], s.get("we") or {})
    out["we"] = {"on": bool(w["on"]), "kind": w["kind"] if w["kind"] in ("time", "sunrise", "sunset", "lux") else "time",
                 "time": _hm_ok(w["time"], False) or d["we"]["time"], "offset": int(_f(w["offset"], 0, -240, 240)),
                 "earliest": _hm_ok(w["earliest"]), "latest": _hm_ok(w["latest"])}
    if out["on"] and "lux" in (out["kind"], out["we"]["kind"] if out["we"]["on"] else "") and not out["lux_src"]:
        raise ValueError("Helligkeit: Lichtsensor wählen")
    return out


def normalize(c):
    """Eingabe der Oberflaeche pruefen und auf die bekannten Schluessel bringen."""
    c = c or {}
    out = {"open": _norm_slot(c.get("open") or {}, DEFAULT["open"]),
           "close": _norm_slot(c.get("close") or {}, DEFAULT["close"])}
    s = _merge(DEFAULT["shade"], c.get("shade") or {})
    sh = {"on": bool(s["on"]), "sun": bool(s["sun"]), "temp_src": str(s.get("temp_src") or ""),
          "in_src": str(s.get("in_src") or ""), "lux_src": str(s.get("lux_src") or ""),
          "from": _hm_ok(s["from"]), "to": _hm_ok(s["to"]), "end": s["end"] if s["end"] in ("open", "restore", "none") else "open"}
    for k, lo, hi in (("azimuth", 0, 360), ("width", 5, 180), ("elev_min", -5, 90), ("elev_max", 0, 90),
                      ("temp_on", -30, 60), ("temp_off", -30, 60), ("in_on", 0, 45), ("lux_on", 0, 200000),
                      ("rad_min", 0, 1500), ("delay_on", 0, 240), ("delay_off", 0, 240)):
        sh[k] = _f(s[k], DEFAULT["shade"][k], lo, hi)
    sh["pos"] = int(round(_f(s["pos"], 30, 0, 100)))
    sh["days"] = int(_f(s["days"], 127, 0, 127))
    sh["fc_on"] = _f(s["fc_on"], 0, -30, 60) if s.get("fc_on") not in (None, "") else None
    sh["clouds_max"] = _f(s["clouds_max"], 100, 0, 100) if s.get("clouds_max") not in (None, "") else None
    if sh["temp_src"] and sh["temp_off"] > sh["temp_on"]:
        raise ValueError("Beschattung: „aus unter“ muss unter „ab“ liegen")
    if sh["elev_min"] > sh["elev_max"]:
        raise ValueError("Beschattung: Sonnenhöhe von/bis vertauscht")
    if sh["on"] and not (sh["sun"] or sh["temp_src"] or sh["in_src"] or (sh["lux_src"] and sh["lux_on"] > 0)
                         or sh["rad_min"] > 0 or sh["clouds_max"] is not None or sh["fc_on"] is not None):
        raise ValueError("Beschattung: mindestens eine Bedingung wählen (Sonnenstand, Temperatur, Helligkeit …)")
    out["shade"] = sh
    w = _merge(DEFAULT["wind"], c.get("wind") or {})
    out["wind"] = {"on": bool(w["on"]), "src": str(w.get("src") or "wx:gusts"), "kmh": _f(w["kmh"], 60, 5, 250),
                   "hyst": _f(w["hyst"], 15, 0, 100), "release_min": int(_f(w["release_min"], 15, 0, 240)),
                   "for_s": int(_f(w["for_s"], 0, 0, 600)), "pos": int(round(_f(w["pos"], 0, 0, 100))),
                   "fallback": bool(w["fallback"])}
    f = _merge(DEFAULT["frost"], c.get("frost") or {})
    out["frost"] = {"mode": f["mode"] if f["mode"] in ("global", "own", "off") else "global",
                    "src": str(f.get("src") or "wx:temp"), "c": _f(f["c"], 0, -30, 15)}
    lk = _merge(DEFAULT["lock"], c.get("lock") or {})
    out["lock"] = {"on": bool(lk["on"]), "sensors": [str(x) for x in (lk.get("sensors") or []) if str(x)][:10],
                   "pos": int(round(_f(lk["pos"], 100, 0, 100))), "open_on_open": bool(lk["open_on_open"]),
                   "all": bool(lk["all"]), "close_delay": int(_f(lk["close_delay"], 20, 0, 600))}
    if out["lock"]["on"] and not out["lock"]["sensors"]:
        raise ValueError("Aussperrschutz: Tür- oder Fensterkontakt wählen")
    m = _merge(DEFAULT["manual"], c.get("manual") or {})
    out["manual"] = {"mode": m["mode"] if m["mode"] in ("base", "edge", "min") else "base",
                     "min": int(_f(m["min"], 120, 5, 1440))}
    return out


def _row(dev):
    return q("SELECT * FROM rollo_auto WHERE dev=?", (dev,), one=True)


def get_cfg(dev):
    r = _row(dev)
    return normalize(_merge(DEFAULT, json.loads(r["cfg"] or "{}"))) if r else None


def _state(r):
    try:
        return json.loads(r["state"] or "{}")
    except (TypeError, ValueError):
        return {}


def _put_state(dev, st):
    q("UPDATE rollo_auto SET state=? WHERE dev=?", (json.dumps(st), dev))


def _log(st, what):
    lg = st.setdefault("log", [])
    lg.append([round(time.time()), what])
    del lg[:-LOG_MAX]
    st["last"] = {"ts": time.time(), "what": what}


def save(dev, enabled, cfg):
    """Einstellungen speichern. Ohne Fahrt: Der aktuelle Zeitpunkt gilt als erledigt (siehe „Jetzt so fahren“)."""
    c = normalize(cfg)
    with _lock:
        r = _row(dev)
        st = _state(r) if r else {}
        _resync(dev, c, st)
        _log(st, "Einstellungen gespeichert")
        if r:
            q("UPDATE rollo_auto SET enabled=?, cfg=?, state=? WHERE dev=?",
              (1 if enabled else 0, json.dumps(c), json.dumps(st), dev))
        else:
            q("INSERT INTO rollo_auto(dev, enabled, cfg, state) VALUES(?,?,?,?)",
              (dev, 1 if enabled else 0, json.dumps(c), json.dumps(st)))
    _kick.set()
    return c


def set_enabled(dev, on):
    with _lock:
        r = _row(dev)
        if not r:
            raise ValueError("Für dieses Rollo ist noch keine Automatik eingestellt")
        st = _state(r)
        if on and not r["enabled"]:
            _resync(dev, get_cfg(dev), st)
        _log(st, "Automatik an" if on else "Automatik aus")
        q("UPDATE rollo_auto SET enabled=?, state=? WHERE dev=?", (1 if on else 0, json.dumps(st), dev))
    _kick.set()


def pause_today(dev, on=True):
    with _lock:
        r = _row(dev)
        if not r:
            raise ValueError("Für dieses Rollo ist noch keine Automatik eingestellt")
        st = _state(r)
        if on:
            st["paused_day"] = now_local().strftime("%Y-%m-%d")
            _log(st, "Für heute pausiert (Sturm-/Aussperrschutz bleiben an)")
        else:
            st.pop("paused_day", None)
            _resync(dev, get_cfg(dev), st)
            _log(st, "Pause beendet")
        _put_state(dev, st)
    _kick.set()


def delete(dev):
    with _lock:
        q("DELETE FROM rollo_auto WHERE dev=?", (dev,))


def copy_to(src, targets, parts):
    """Einstellungen (Teile) von src auf andere Rollos uebertragen. Aussperrschutz nur auf Wunsch (Kontakte sind
    meist je Fenster verschieden)."""
    c = get_cfg(src)
    if not c:
        raise ValueError("Erst speichern")
    parts = [p for p in (parts or PARTS) if p in PARTS]
    r0 = _row(src)
    done = []
    for dev in dict.fromkeys(str(t) for t in targets or []):
        if dev == src or not _is_cover(dev):
            continue
        old = get_cfg(dev) or normalize({})
        for p in parts:
            old[p] = copy.deepcopy(c[p])
        r = _row(dev)
        save(dev, bool(r["enabled"]) if r else bool(r0["enabled"]), old)
        done.append(dev)
    return done


# ======================= Geraete, Werte =======================
def _is_cover(dev):
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    return bool(r and (r["comp"] or "").startswith("cover:"))


def _cover(dev):
    """-> (status, online, pos 0..100 oder None, pos_control)"""
    r = q("SELECT status, online FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        return {}, False, None, False
    st = json.loads(r["status"] or "{}")
    pc = bool(st.get("pos_control"))
    p = st.get("current_pos") if pc else None
    if p is None or p > 100:
        p = 100 if st.get("state") == "open" else 0 if st.get("state") == "closed" else None
    return st, bool(r["online"]), p, pc


def _contacts_open(sensors):
    out = []
    for s in sensors or []:
        r = q("SELECT status, online FROM devices WHERE id=?", (s,), one=True)
        if r and json.loads(r["status"] or "{}").get("contact") is True:
            out.append(s)
    return out


def _val(src, max_age=1800):
    return shade.source_value(src, max_age=max_age)


def frost_now(dev, c=None):
    """Frostschutz fuer dieses Rollo (Einstellung je Rollo, sonst die allgemeine unter Beschattung)."""
    if c is None:
        r = _row(dev)
        c = get_cfg(dev) if r and r["enabled"] else None
    f = (c or {}).get("frost") or {"mode": "global"}
    if f["mode"] == "off":
        return False
    if f["mode"] == "own":
        v, _ = _val(f["src"], 6 * 3600)
        return v is not None and v < float(f["c"])
    return shade.frost_block()


def frost(dev):
    """Fuer engine.do_switch: Frostschutz dieses Rollos."""
    try:
        return frost_now(dev)
    except Exception:
        return shade.frost_block()


def guard(dev, pos, manual=False):
    """Andere Automatik (Zeitplan, Regel, Szene, Beschattungsregel) – oder von Hand mehrere Rollos – will das Rollo
    auf pos fahren (None = Richtung unbekannt, z. B. umschalten). -> (pos, Grund); pos None = nicht fahren."""
    try:
        r = _row(dev)
        if not r or not r["enabled"]:
            return pos, ""
        c = get_cfg(dev)
        st = _state(r)
    except Exception:
        return pos, ""
    if not manual and c["wind"]["on"] and (st.get("wind") or {}).get("active"):
        return None, "Sturmschutz aktiv"
    lk = c["lock"]
    if lk["on"] and (not manual or lk["all"]):
        op = _contacts_open(lk["sensors"])
        if op:
            why = "Aussperrschutz: " + ", ".join(dev_name(s) for s in op) + " offen"
            if pos is None:
                return None, why
            if pos < lk["pos"]:
                _, _, cur, _ = _cover(dev)
                new = lk["pos"]
                if cur is not None and (abs(cur - new) <= 2 or (new > cur and pos <= cur)):
                    return None, why + " – nicht gefahren"
                return new, why + f" – nur auf {new} %"
    return pos, ""


# ======================= Zeiten =======================
def _at(day, hm):
    h, m = hm.split(":")
    return datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=TZ)


def _variant(sl, day):
    """Werktags-/Wochenend-Einstellung dieses Tages."""
    we = sl.get("we") or {}
    if day.weekday() >= 5 and we.get("on"):
        return {**sl, **{k: we.get(k, sl[k]) for k in ("kind", "time", "offset", "earliest", "latest")}}
    return sl


def _rand(dev, slot, day, n):
    if not n:
        return 0
    h = int(hashlib.md5(f"{dev}|{slot}|{day.isoformat()}".encode()).hexdigest()[:8], 16)
    return h % (2 * n + 1) - n


def _lux_window(v, slot, day):
    e, l = LUX_WIN[slot]
    return _at(day, v["earliest"] or e), _at(day, v["latest"] or l)


def _slot_time(dev, slot, sl, day):
    """Zeitpunkt (Uhrzeit oder Sonne) an diesem Tag, None ohne Standort; Helligkeit siehe _day_events."""
    import engine
    v = _variant(sl, day)
    if v["kind"] == "time":
        t = _at(day, v["time"])
    else:
        t = engine.sched_time(f"{v['kind']}{int(v['offset']):+d}", day)
        if t is None:
            return None
    t = t + timedelta(minutes=_rand(dev, slot, day, sl.get("rand") or 0))
    if v["earliest"] and t < _at(day, v["earliest"]):
        t = _at(day, v["earliest"])
    if v["latest"] and t > _at(day, v["latest"]):
        t = _at(day, v["latest"])
    return t


def _day_events(dev, c, st, day, now):
    """[(Zeitpunkt, slot, pos)] dieses Tages. Helligkeit: ausgeloest (state fired) oder spaetestens am Fensterende."""
    out = []
    for slot in ("open", "close"):
        sl = c[slot]
        if not sl["on"] or not (sl["days"] >> day.weekday()) & 1:
            continue
        v = _variant(sl, day)
        if v["kind"] == "lux":
            fired = (st.get("fired") or {}).get(slot)
            _, lt = _lux_window(v, slot, day)
            if fired and fired[0] == day.isoformat():
                t = datetime.fromtimestamp(fired[1], TZ)
            elif day < now.date() or now >= lt:
                t = lt
            else:
                continue
        else:
            t = _slot_time(dev, slot, sl, day)
        if t is not None:
            out.append((t, slot, sl["pos"]))
    return out


def _base(dev, c, st, now):
    """Letztes Oeffnen/Schliessen bis jetzt -> {key, slot, pos, ts} oder None."""
    for back in range(8):
        day = (now - timedelta(days=back)).date()
        ev = [e for e in _day_events(dev, c, st, day, now) if e[0] <= now]
        if ev:
            t, slot, pos = max(ev, key=lambda e: e[0])
            return {"key": f"{day.isoformat()}:{slot}", "slot": slot, "pos": pos, "ts": t.timestamp(),
                    "today": back == 0}
    return None


def next_event(dev, c, st, now=None):
    """Naechstes Oeffnen/Schliessen: {ts, slot, pos, when, txt}."""
    now = now or now_local()
    best = None
    for fwd in range(8):
        day = (now + timedelta(days=fwd)).date()
        for slot in ("open", "close"):
            sl = c[slot]
            if not sl["on"] or not (sl["days"] >> day.weekday()) & 1:
                continue
            v = _variant(sl, day)
            if v["kind"] == "lux":
                fired = (st.get("fired") or {}).get(slot)
                if fired and fired[0] == day.isoformat():
                    continue
                et, lt = _lux_window(v, slot, day)
                if lt <= now:
                    continue
                t, txt = lt, f"bei {'Helligkeit' if slot == 'open' else 'Dämmerung'}, spätestens {lt.strftime('%H:%M')}"
            else:
                t = _slot_time(dev, slot, sl, day)
                if t is None or t <= now:
                    continue
                txt = ""
            if best is None or t < best[0]:
                best = (t, slot, sl["pos"], txt, fwd)
        if best:
            break
    if not best:
        return None
    t, slot, pos, txt, fwd = best
    when = ("heute " if fwd == 0 else "morgen " if fwd == 1 else ["Mo ", "Di ", "Mi ", "Do ", "Fr ", "Sa ", "So "][t.weekday()])
    return {"ts": t.timestamp(), "slot": slot, "pos": pos, "txt": txt,
            "when": when + (txt if txt else t.strftime("%H:%M")),
            "act": "öffnen" if slot == "open" and pos >= 100 else "schließen" if slot == "close" and pos <= 0 else f"auf {pos} %"}


# ======================= Ablauf je Rollo =======================
def _resync(dev, c, st):
    """Aktuellen Zeitpunkt als erledigt merken (nach Speichern, Einschalten, Pausenende) – keine Fahrt."""
    if not c:
        return
    now = now_local()
    b = _base(dev, c, st, now)
    st["base"] = b["key"] if b else ""
    sh = st.get("shade") or {}
    st["phase"] = "wind" if (st.get("wind") or {}).get("active") else "shade" if sh.get("active") else "base" if b else "none"
    st.pop("pending", None)


def _target(c, st, b):
    """Soll-Position jetzt (ohne Aussperrschutz)."""
    if c["wind"]["on"] and (st.get("wind") or {}).get("active"):
        return c["wind"]["pos"], "Sturmschutz"
    sh = st.get("shade") or {}
    if c["shade"]["on"] and sh.get("active"):
        return c["shade"]["pos"], "Beschattung"
    if b:
        return b["pos"], "geöffnet" if b["slot"] == "open" else "geschlossen"
    return None, ""


def _move(dev, pos, why, immediate=False):
    """Fahrt der Automatik (setzt shade.AUTO, damit sie nicht als Handbedienung zaehlt)."""
    def go(d=dev, p=pos):
        st, online, cur, pc = _cover(d)
        if not online:
            raise RuntimeError("offline")
        shade.AUTO[d] = time.time()
        if pc:
            return BUS.switch(d, pos=p)
        return BUS.switch(d, cover="open" if p >= 100 else "close")
    if immediate or coverq.gap() <= 0:
        threading.Thread(target=lambda: _safe(go, dev, why), daemon=True).start()
    else:
        coverq.submit(dev, go, f"Automatik {dev_name(dev)}: {why}")


def _safe(fn, dev, why):
    try:
        fn()
    except Exception as e:
        alert(dev, "cover", f"Automatik {dev_name(dev)}: {why} – {e}")


def _go(dev, c, st, pos, why, nowts, immediate=False, safety=False, frost_ok=False, lock_ok=False):
    """Fahrt ausfuehren oder (offline, Frost) vormerken. -> Text fuers Protokoll."""
    stt, online, cur, pc = _cover(dev)
    if pos is None:
        return ""
    if not online:
        st["pending"] = {"pos": pos, "why": why, "phase": st.get("phase"), "base": st.get("base"),
                         "immediate": immediate, "safety": safety, "ts": nowts, "reason": "offline"}
        return f"{why}: offline – wird nachgeholt"
    if not frost_ok and frost_now(dev, c) and not (safety and cur is not None and pos < cur):
        st["pending"] = {"pos": pos, "why": why, "phase": st.get("phase"), "base": st.get("base"),
                         "immediate": immediate, "safety": safety, "ts": nowts, "reason": "Frostschutz"}
        return f"{why}: Frostschutz – wartet"
    lk = c["lock"]
    if not lock_ok and lk["on"] and pos < lk["pos"]:
        op = _contacts_open(lk["sensors"])
        if op:
            st.setdefault("lock", {})["held"] = True
            st.pop("pending", None)
            if cur is not None and cur < lk["pos"] - 2 and pos >= cur:
                pass                                         # faehrt hoch – darf
            else:
                return f"{why}: {', '.join(dev_name(s) for s in op)} offen – bleibt oben"
    st.pop("pending", None)
    if cur is not None and abs(cur - pos) <= 2 and pc:
        return f"{why}: steht schon auf {cur} %"
    if not pc and cur is not None and ((pos >= 100 and cur >= 100) or (pos < 100 and cur <= 0)):
        return f"{why}: steht schon {'offen' if cur >= 100 else 'zu'}"
    _move(dev, pos, why, immediate)
    st["applied"] = {"ts": nowts, "pos": pos, "why": why}
    return f"{why} → {pos} %" if pc else f"{why} → {'auf' if pos >= 100 else 'zu'}"


def _manual(c, st, dev, b, nowts):
    """Handbedienung: (ruht jetzt?, bis wann Text)."""
    m = shade.MANUAL.get(dev, 0)
    if m and m > (st.get("manual") or {}).get("ts", 0) and m > (st.get("applied") or {}).get("ts", 0) + 5:
        st["manual"] = {"ts": m, "base": b["key"] if b else "", "resynced": False}
        _log(st, "Von Hand bewegt")
    mm = st.get("manual") or {}
    if not mm.get("ts"):
        return False
    mode = c["manual"]["mode"]
    if mode == "base":
        return mm.get("base") == (b["key"] if b else "")
    if mode == "min":
        return nowts < mm["ts"] + c["manual"]["min"] * 60
    return False


def _wind(c, st, nowts):
    """Sturmschutz-Zustand fortschreiben -> (aktiv, Wert, Text)."""
    w = c["wind"]
    s = st.setdefault("wind", {})
    if not w["on"]:
        s.clear()
        return False, None, ""
    v, err = _val(w["src"], 900)
    src = w["src"]
    if v is None and w["fallback"] and not src.startswith("wx:"):
        v, err2 = _val("wx:gusts")
        src = "wx:gusts"
        err = err if v is None else ""
    s["v"], s["src"] = v, src
    if v is None:
        return bool(s.get("active")), None, f"Wind: {err or 'kein Wert'}"
    thr = float(w["kmh"])
    if not s.get("active"):
        if v >= thr:
            s.setdefault("cand", nowts)
            if nowts - s["cand"] >= w["for_s"]:
                s.update(active=True, since=nowts)
                s.pop("cand", None)
                s.pop("below", None)
        else:
            s.pop("cand", None)
    else:
        if v < thr - float(w["hyst"]):
            s.setdefault("below", nowts)
            if nowts - s["below"] >= w["release_min"] * 60:
                s.update(active=False, ended=nowts)
                s.pop("below", None)
        else:
            s.pop("below", None)
    return bool(s.get("active")), v, ""


def _lux_fire(dev, c, st, now, nowts):
    """Helligkeit/Daemmerung: im Zeitfenster ausloesen, wenn der Wert lux_min Minuten passt."""
    fired = st.setdefault("fired", {})
    cand = st.setdefault("lux_cand", {})
    for slot in ("open", "close"):
        sl = c[slot]
        if not sl["on"] or not (sl["days"] >> now.weekday()) & 1:
            continue
        v = _variant(sl, now.date())
        if v["kind"] != "lux":
            continue
        day = now.date().isoformat()
        if (fired.get(slot) or [""])[0] == day:
            continue
        et, lt = _lux_window(v, slot, now.date())
        if not (et <= now < lt):
            cand.pop(slot, None)
            continue
        x, _ = _val(sl["lux_src"], 1800)
        ok = x is not None and (x >= sl["lux"] if slot == "open" else x <= sl["lux"])
        if ok:
            cand.setdefault(slot, nowts)
            if nowts - cand[slot] >= sl["lux_min"] * 60:
                fired[slot] = [day, nowts]
                cand.pop(slot, None)
        else:
            cand.pop(slot, None)


def _step_one(r, nowts, storm):
    dev = r["dev"]
    c = get_cfg(dev)
    st = _state(r)
    now = now_local()
    if not _is_cover(dev):
        return
    if not r["enabled"]:
        return
    today = now.strftime("%Y-%m-%d")
    paused = st.get("paused_day") == today
    if st.get("paused_day") and not paused:
        st.pop("paused_day", None)
    stt, online, cur, pc = _cover(dev)
    why = []

    # Helligkeit, Basis (Oeffnen/Schliessen)
    _lux_fire(dev, c, st, now, nowts)
    b = _base(dev, c, st, now)
    bkey = b["key"] if b else ""
    if "base" not in st:
        st["base"] = bkey
    base_changed = bkey != st.get("base")
    if base_changed:
        st["base"] = bkey

    # Beschattung (nur „tagsueber“: nach dem Oeffnen oder ohne Zeiten)
    sh = st.setdefault("shade", {})
    day_like = not (b and b["slot"] == "close" and (c["open"]["on"] or b["today"]))
    if c["shade"]["on"] and day_like and not paused:
        want, swhy = shade.evaluate(c["shade"], bool(sh.get("active")))
        sh["why"] = swhy
        if want != bool(sh.get("active")):
            sh.setdefault("cand", nowts)
            delay = float(c["shade"]["delay_on" if want else "delay_off"]) * 60
            if nowts - sh["cand"] >= delay:
                sh.pop("cand", None)
                sh["active"] = want
                sh["since"] = nowts
        else:
            sh.pop("cand", None)
    else:
        if sh.get("active"):
            sh["active"] = False
            sh["since"] = nowts
        sh.pop("cand", None)
        sh["why"] = ([] if not c["shade"]["on"] else ["für heute pausiert"] if paused else ["nachts nicht"])

    # Sturm, Aussperrschutz
    w_active, w_val, w_err = _wind(c, st, nowts)
    if w_err:
        why.append(w_err)
    lk = c["lock"]
    lks = st.setdefault("lock", {})
    op = _contacts_open(lk["sensors"]) if lk["on"] else []

    phase = "wind" if w_active else "shade" if sh.get("active") else "base" if b else "none"
    prev = st.get("phase", phase)
    st["phase"] = phase
    hold = _manual(c, st, dev, b, nowts)
    msgs = []

    # --- Aussperrschutz: Kontakt geht auf / zu ---
    if lk["on"]:
        if op and not lks.get("open"):
            lks.update(open=True, since=nowts, names=[dev_name(s) for s in op])
            lks.pop("closed", None)
            moving_down = stt.get("state") == "closing"
            if lk["open_on_open"] and online and ((cur is not None and cur < lk["pos"] - 2) or moving_down):
                coverq.cancel(dev)
                msgs.append(_go(dev, c, st, lk["pos"], "Aussperrschutz: " + ", ".join(lks["names"]) + " offen",
                                nowts, immediate=True, safety=True, frost_ok=moving_down, lock_ok=True))
                lks["raised"] = True
                alert(dev, "cover", f"{dev_name(dev)}: {', '.join(lks['names'])} offen – Rollo hochgefahren", push=False)
            else:
                _log(st, "Aussperrschutz: " + ", ".join(lks["names"]) + " offen")
        elif not op and lks.get("open"):
            lks.setdefault("closed", nowts)
            if nowts - lks["closed"] >= lk["close_delay"]:
                was = lks.get("held") or lks.get("raised")
                since = lks.get("since") or 0
                lks.clear()
                _log(st, "Aussperrschutz: wieder zu")
                tgt, lab = _target(c, st, b)
                manual_since = (st.get("manual") or {}).get("ts", 0) > since + 5
                if was and tgt is not None and not paused and not manual_since:
                    msgs.append(_go(dev, c, st, tgt, f"Tür/Fenster zu – {lab}", nowts))
        elif op:
            lks.pop("closed", None)
    else:
        lks.clear()

    # --- Wechsel ---
    act = None
    if phase == "wind" and prev != "wind":
        act = (c["wind"]["pos"], f"Sturmschutz ({w_val:.0f} km/h)" if w_val is not None else "Sturmschutz", True, True)
        storm.append((dev, w_val, True))
    elif prev == "wind" and phase != "wind":
        storm.append((dev, w_val, False))
        tgt, lab = _target(c, st, b)
        wsince = (st.get("wind") or {}).get("since") or 0
        if tgt is not None and not paused and (st.get("manual") or {}).get("ts", 0) <= wsince:
            act = (tgt, f"Sturm vorbei – {lab}", False, False)
    elif base_changed and b and not paused:
        if (st.get("manual") or {}).get("ts") and c["manual"]["mode"] == "min" and hold:
            _log(st, ("Öffnen" if b["slot"] == "open" else "Schließen") + " übersprungen – Handbedienung")
        else:
            sh_on = phase == "shade"
            p = c["shade"]["pos"] if sh_on and (cur is None or cur > c["shade"]["pos"]) else b["pos"]
            act = (p, ("Öffnen" if b["slot"] == "open" else "Schließen") + _why_base(c, b), False, False)
    elif phase == "shade" and prev != "shade" and not paused:
        sp = c["shade"]["pos"]
        if hold:
            _log(st, "Beschattung beginnt – ruht (Handbedienung)")
        elif cur is not None and cur <= sp + 2:
            _log(st, f"Beschattung beginnt – steht schon tiefer ({cur} %)")
            sh["moved"] = False
        else:
            sh["prev"] = cur
            sh["moved"] = True
            act = (sp, "Beschattung" + _why_shade(c), False, False)
    elif prev == "shade" and phase != "shade" and not paused:
        sp = c["shade"]["pos"]
        end = c["shade"]["end"]
        at_target = cur is not None and (abs(cur - sp) <= 3 if pc else (cur <= 0 if sp < 100 else cur >= 100))
        if hold:
            _log(st, "Beschattung endet – ruht (Handbedienung)")
        elif not sh.get("moved") or not at_target:
            _log(st, "Beschattung endet – Rollo steht woanders, bleibt")
        elif end == "none":
            _log(st, "Beschattung endet – bleibt stehen")
        else:
            back = sh.get("prev") if end == "restore" and sh.get("prev") is not None else (b["pos"] if b else 100)
            act = (back, "Beschattung vorbei", False, False)
        sh["moved"] = False

    if act:
        pos, txt, immediate, safety = act
        msgs.append(_go(dev, c, st, pos, txt, nowts, immediate=immediate, safety=safety))
    elif st.get("pending"):
        pd = st["pending"]
        if pd.get("phase") == phase and pd.get("base") == st.get("base") and not (paused and not pd.get("safety")):
            res = _go(dev, c, st, pd["pos"], pd["why"], nowts, immediate=pd.get("immediate"), safety=pd.get("safety"))
            if not st.get("pending"):
                msgs.append(res)
        else:
            st.pop("pending", None)

    # Handbedienung „fuer N min“ abgelaufen: zurueck zur Automatik
    mm = st.get("manual") or {}
    if c["manual"]["mode"] == "min" and mm.get("ts") and not mm.get("resynced") and not hold and not paused:
        mm["resynced"] = True
        tgt, lab = _target(c, st, b)
        if tgt is not None and cur is not None and abs(cur - tgt) > 3 and not act:
            msgs.append(_go(dev, c, st, tgt, f"Handbedienung vorbei – {lab}", nowts))

    for m in msgs:
        if m:
            _log(st, m)
    st["why"] = why
    st["hold"] = hold
    st["op"] = [dev_name(s) for s in op]
    _put_state(dev, st)


def _why_base(c, b):
    sl = c[b["slot"]]
    v = _variant(sl, now_local().date())
    if v["kind"] == "time":
        return f" ({v['time']})"
    if v["kind"] == "lux":
        return " (Helligkeit)" if b["slot"] == "open" else " (Dämmerung)"
    o = int(v["offset"])
    return f" ({'Sonnenaufgang' if v['kind'] == 'sunrise' else 'Sonnenuntergang'}{f' {o:+d} min' if o else ''})"


def _why_shade(c):
    s = c["shade"]
    t = []
    if s["temp_src"]:
        v, _ = shade.source_value(s["temp_src"])
        if v is not None:
            t.append(f"{v:.1f} °C".replace(".", ","))
    if s["lux_src"] and s["lux_on"]:
        v, _ = shade.source_value(s["lux_src"], 1800)
        if v is not None:
            t.append(f"{v:.0f} lx")
    return f" ({', '.join(t)})" if t else ""


def step():
    nowts = time.time()
    storm = []
    with _lock:
        for r in q("SELECT * FROM rollo_auto"):
            try:
                _step_one(r, nowts, storm)
            except Exception as e:
                print("Rollo-Automatik", r["dev"], e, flush=True)
    on = [(d, v) for d, v, a in storm if a]
    off = [d for d, v, a in storm if not a]
    if on:
        v = max((x for _, x in on if x is not None), default=None)
        alert("cloud", "cover", f"Sturmschutz{f' ({v:.0f} km/h)' if v is not None else ''}: "
              + ", ".join(dev_name(d) for d, _ in on), title="Sturmschutz")
    if off:
        alert("cloud", "cover", "Sturm vorbei, Automatik wieder normal: " + ", ".join(dev_name(d) for d in off),
              push=False)


def apply_now(dev):
    """„Jetzt so fahren“: auf die Soll-Position der Automatik (Handbedienung zaehlt nicht mehr)."""
    with _lock:
        r = _row(dev)
        if not r:
            raise ValueError("Für dieses Rollo ist noch keine Automatik eingestellt")
        c = get_cfg(dev)
        st = _state(r)
        b = _base(dev, c, st, now_local())
        _resync(dev, c, st)
        st["manual"] = {}
        tgt, lab = _target(c, st, b)
        if tgt is None:
            raise ValueError("Keine Soll-Position – Öffnen/Schließen oder Beschattung einschalten")
        if c["shade"]["on"] and (st.get("shade") or {}).get("active"):
            st["shade"]["moved"] = True
        res = _go(dev, c, st, tgt, f"Von Hand übernommen – {lab}", time.time(), immediate=True)
        _log(st, res)
        _put_state(dev, st)
        return res


# ======================= Anzeige =======================
def view(dev, r=None):
    r = r or _row(dev)
    if not r:
        return None
    c = get_cfg(dev)
    st = _state(r)
    now = now_local()
    b = _base(dev, c, st, now)
    tgt, lab = _target(c, st, b)
    lk = c["lock"]
    op = _contacts_open(lk["sensors"]) if lk["on"] else []
    if op and tgt is not None and tgt < lk["pos"]:
        tgt, lab = lk["pos"], "Aussperrschutz"
    sh = st.get("shade") or {}
    w = st.get("wind") or {}
    mm = st.get("manual") or {}
    nx = next_event(dev, c, st, now) if r["enabled"] else None
    hold_txt = ""
    if r["enabled"] and st.get("hold"):
        if c["manual"]["mode"] == "min":
            hold_txt = "bis " + datetime.fromtimestamp(mm["ts"] + c["manual"]["min"] * 60, TZ).strftime("%H:%M")
        else:
            hold_txt = ("bis " + nx["when"]) if nx else "bis zum nächsten Öffnen/Schließen"
    today = {}
    for slot in ("open", "close"):
        sl = c[slot]
        if not sl["on"] or not (sl["days"] >> now.weekday()) & 1:
            continue
        v = _variant(sl, now.date())
        if v["kind"] == "lux":
            f = (st.get("fired") or {}).get(slot)
            if f and f[0] == now.date().isoformat():
                today[slot] = datetime.fromtimestamp(f[1], TZ).strftime("%H:%M")
            else:
                et, lt = _lux_window(v, slot, now.date())
                today[slot] = f"{et.strftime('%H:%M')}–{lt.strftime('%H:%M')}"
        else:
            t = _slot_time(dev, slot, sl, now.date())
            if t:
                today[slot] = t.strftime("%H:%M")
    loc_missing = shade.location() is None and any(
        c[s]["on"] and "sun" in (c[s]["kind"] + (c[s]["we"]["kind"] if c[s]["we"]["on"] else "")) for s in ("open", "close"))
    return {"enabled": bool(r["enabled"]), "paused": st.get("paused_day") == now.strftime("%Y-%m-%d"),
            "phase": st.get("phase") or "none", "target": tgt, "target_why": lab,
            "base": b["slot"] if b else None, "next": nx, "today": today, "hold": bool(st.get("hold")) and bool(r["enabled"]),
            "hold_txt": hold_txt,
            "shade": {"on": c["shade"]["on"], "active": bool(sh.get("active")), "why": sh.get("why") or [],
                      "pending": sh.get("cand"), "pos": c["shade"]["pos"]},
            "wind": {"on": c["wind"]["on"], "active": bool(w.get("active")), "v": w.get("v"), "src": w.get("src"),
                     "kmh": c["wind"]["kmh"]},
            "lock": {"on": lk["on"], "open": [dev_name(s) for s in op], "pos": lk["pos"]},
            "frost": frost_now(dev, c),
            "pending": (lambda p: f"{p['why']} – wartet ({p.get('reason') or 'offline'})" if p else None)(st.get("pending")),
            "why": st.get("why") or [], "loc_missing": loc_missing,
            "last": st.get("last"), "log": list(reversed(st.get("log") or []))[:LOG_MAX]}


def view_all():
    out = {}
    for r in q("SELECT * FROM rollo_auto"):
        try:
            out[r["dev"]] = {**view(r["dev"], r), "cfg": get_cfg(r["dev"])}
        except Exception as e:
            out[r["dev"]] = {"error": str(e)}
    return out


def sources():
    """Auswahllisten fuer den Dialog: Fuehler (°C, lx, km/h) und Tuer-/Fensterkontakte."""
    sens = shade.sensors()
    contacts = []
    for r in q("SELECT id, name, room, status FROM devices WHERE hidden=0"):
        st = json.loads(r["status"] or "{}")
        if "contact" in st:
            contacts.append({"id": r["id"], "name": r["name"] or r["id"], "room": r["room"] or "",
                             "open": st.get("contact") is True})
    wx = shade.WX
    return {"temp": [x for x in sens if x["unit"] == "°C"], "lux": [x for x in sens if x["unit"] == "lx"],
            "wind": [x for x in sens if x["unit"] == "km/h"], "contacts": contacts,
            "weather": {k: wx.get(k) for k in ("ok", "temp", "tmax", "radiation", "clouds", "gusts", "wind", "err")},
            "frost_c": setting("frost_c", None), "location": shade.location() is not None}


# ======================= Vorhandene Zeitplaene/Regeln uebernehmen =======================
def _covers_of(target, mode):
    """Rollos, die ein Ziel trifft, und ob es NUR Rollos trifft (sonst nicht uebernehmbar)."""
    import engine
    kind, _, val = (target or "").partition(":")
    if kind not in ("dev", "room"):
        return [], False
    devs = engine.resolve(target)
    cv = [d for d in devs if _is_cover(d)]
    only = len(cv) == len(devs) or str(mode or "").startswith("pos:")
    return cv, only


def _sched_slot(action, time_spec):
    import engine
    m, _ = engine.split_mode(action or "")
    if m in ("on",) or m == "pos:100":
        return "open", 100
    if m in ("off",) or m == "pos:0":
        return "close", 0
    if m.startswith("pos:"):
        p = int(float(m[4:]))
        t = time_spec or ""
        morning = t.startswith("sunrise") or (":" in t and int(t.split(":")[0]) < 13)
        return ("open" if morning else "close"), p
    return None, None


def _spec_to_slot(spec):
    spec = (spec or "").strip()
    for k in ("sunrise", "sunset"):
        if spec.startswith(k):
            rest = spec[len(k):]
            try:
                off = int(rest) if rest else 0
            except ValueError:
                off = 0
            return {"kind": k, "offset": off}
    return {"kind": "time", "time": spec}


DAYS_TXT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def _days_txt(m):
    m = int(m)
    return "täglich" if m == 127 else "Mo–Fr" if m == 31 else "Sa, So" if m == 96 else \
        ", ".join(d for i, d in enumerate(DAYS_TXT) if (m >> i) & 1)


def _spec_txt(spec):
    s = _spec_to_slot(spec)
    if s["kind"] == "time":
        return s["time"]
    o = s["offset"]
    return ("Sonnenaufgang" if s["kind"] == "sunrise" else "Sonnenuntergang") + (f" {o:+d} min" if o else "")


def existing(dev):
    """Zeitplaene, Regeln und Beschattungsregeln, die dieses Rollo fahren – mit Angabe, ob sie sich in die
    Automatik je Rollo uebernehmen lassen (dann fuer alle betroffenen Rollos; die Quelle wird ausgeschaltet)."""
    out = []
    for s in q("SELECT * FROM schedules ORDER BY id"):
        tg = s["target"] or ""
        if tg.startswith("scene:"):
            import covers
            hits = [d for d, _ in covers._targets(tg, s["action"])]
            if dev in hits:
                out.append({"kind": "schedule", "id": s["id"], "name": s["name"] or "Zeitplan", "enabled": bool(s["enabled"]),
                            "txt": f"{_days_txt(s['days'])} {_spec_txt(s['time'])} Szene", "ok": False,
                            "why": "läuft über eine Szene – bleibt Zeitplan", "scope": []})
            continue
        cv, only = _covers_of(tg, s["action"])
        if dev not in cv:
            continue
        slot, pos = _sched_slot(s["action"], s["time"])
        cond = s["cond"] if "cond" in s.keys() else None
        ok, why = True, ""
        if not slot:
            ok, why = False, "Aktion umschalten – nicht übernehmbar"
        elif not only:
            ok, why = False, "schaltet im Raum auch andere Geräte"
        elif cond:
            ok, why = False, "hat eine Bedingung (Anwesenheit) – bleibt Zeitplan"
        act = "öffnen" if slot == "open" and pos == 100 else "schließen" if slot == "close" and pos == 0 else f"auf {pos} %"
        out.append({"kind": "schedule", "id": s["id"], "name": s["name"] or "Zeitplan", "enabled": bool(s["enabled"]),
                    "txt": f"{_days_txt(s['days'])} {_spec_txt(s['time'])} {act if slot else s['action']}",
                    "to": ("Öffnen" if slot == "open" else "Schließen") + ("" if pos in (0, 100) else f" auf {pos} %")
                    if slot else "", "ok": ok, "why": why, "pre": ok and bool(s["enabled"]) and pos in (0, 100),
                    "scope": [{"id": d, "name": dev_name(d)} for d in cv]})
    for r in q("SELECT * FROM shades ORDER BY id"):
        c = shade.rule_cfg(r)
        if dev not in c["covers"]:
            continue
        out.append({"kind": "shade", "id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]),
                    "txt": f"Beschattungsregel · {shade.source_label(c.get('temp_src'))} ≥ {c['temp_on']:g} °C → {int(c['pos'])} %",
                    "to": "Beschattung", "ok": True, "why": "", "pre": bool(r["enabled"]),
                    "scope": [{"id": d, "name": dev_name(d)} for d in c["covers"] if _is_cover(d)]})
    for r in q("SELECT * FROM rules ORDER BY id"):
        try:
            t = json.loads(r["trig"] or "{}")
            steps = json.loads(r["action"] or "[]")
        except ValueError:
            continue
        cv, modes = [], set()
        for s in steps:
            if s.get("type") != "switch":
                continue
            c2, _ = _covers_of(s.get("target"), s.get("mode"))
            cv += c2
            modes.add(str(s.get("mode") or "on"))
        if dev not in cv:
            continue
        mp = _rule_map(t, steps)
        out.append({"kind": "rule", "id": r["id"], "name": r["name"] or "Regel", "enabled": bool(r["enabled"]),
                    "txt": _rule_txt(t, modes), "to": mp[0] if mp else "", "ok": bool(mp),
                    "pre": bool(mp) and bool(r["enabled"]),
                    "why": "" if mp else "Auslöser passt nicht zur Rollo-Automatik – bleibt Regel",
                    "scope": [{"id": d, "name": dev_name(d)} for d in dict.fromkeys(cv)]})
    return out


def _rule_txt(t, modes):
    ty = t.get("type")
    def word(x):
        x = x.split("~")[0]
        return {"on": "öffnen", "off": "schließen", "toggle": "umschalten"}.get(x, f"auf {x[4:]} %" if x.startswith("pos:") else x)
    m = ", ".join(sorted(word(x) for x in modes))
    if ty == "value":
        return f"Messwert {dev_name(t.get('dev'))} · {shade.comp_label(t.get('comp') or '')} {t.get('op', '>')} {t.get('v')} → {m}"
    return f"Auslöser {ty or '?'} → {m}"


def _rule_map(t, steps):
    """Regel „Messwert“ -> (Ziel-Baustein, Einstellungen) oder None."""
    if t.get("type") != "value" or t.get("op", ">") != ">":
        return None
    comp = t.get("comp") or ""
    kind = comp.split(":")[0]
    modes = {str(s.get("mode") or "on") for s in steps if s.get("type") == "switch"}
    if len(modes) != 1 or any(s.get("type") not in ("switch", "notify") for s in steps):
        return None
    import engine
    m, _ = engine.split_mode(modes.pop())
    pos = 100 if m == "on" else 0 if m == "off" else int(float(m[4:])) if m.startswith("pos:") else None
    if pos is None:
        return None
    src = f"dev:{t.get('dev')}|{comp}"
    v = float(t.get("v") or 0)
    hy = abs(float(t.get("hyst") or 0))
    w = t.get("window") or {}
    if kind in ("wind", "gust"):
        return "Sturmschutz", {"wind": {"on": True, "src": src, "kmh": v, "hyst": hy or 10, "release_min": 15,
                                        "for_s": int(float(t.get("for_s") or 0)), "pos": pos, "fallback": True}}
    if kind == "temperature":
        return "Beschattung", {"shade": {"on": True, "sun": False, "temp_src": src, "temp_on": v,
                                         "temp_off": v - (hy or 2), "in_src": "", "lux_src": "", "lux_on": 0,
                                         "rad_min": 0, "clouds_max": None, "fc_on": None, "pos": pos,
                                         "from": w.get("from") or "", "to": w.get("to") or "",
                                         "days": int(t.get("days", 127)), "end": "none"}}
    if kind == "illuminance":
        return "Beschattung", {"shade": {"on": True, "sun": False, "temp_src": "", "in_src": "", "lux_src": src,
                                         "lux_on": v, "rad_min": 0, "clouds_max": None, "fc_on": None, "pos": pos,
                                         "from": w.get("from") or "", "to": w.get("to") or "",
                                         "days": int(t.get("days", 127)), "end": "none"}}
    return None


def takeover(items):
    """Ausgewaehlte Zeitplaene/Regeln/Beschattungsregeln in die Automatik aller betroffenen Rollos uebernehmen und
    die Quelle ausschalten (nicht loeschen). -> {"covers": [...], "off": [...], "skipped": [...]}"""
    import covers  # noqa: F401  (Szenen-Aufloesung in existing)
    upd = {}                     # dev -> cfg
    used = {}                    # dev -> {slot: days}
    off, skipped = [], []

    def cfg_of(d):
        if d not in upd:
            upd[d] = get_cfg(d) or normalize({})
        return upd[d]

    for it in items or []:
        kind, iid = it.get("kind"), int(it.get("id") or 0)
        if kind == "schedule":
            s = q("SELECT * FROM schedules WHERE id=?", (iid,), one=True)
            if not s:
                continue
            cv, only = _covers_of(s["target"], s["action"])
            slot, pos = _sched_slot(s["action"], s["time"])
            cond = s["cond"] if "cond" in s.keys() else None
            if not cv or not slot or not only or cond:
                skipped.append(s["name"] or f"Zeitplan {iid}")
                continue
            spec = _spec_to_slot(s["time"])
            for d in cv:
                c = cfg_of(d)
                u = used.setdefault(d, {})
                sl = c[slot]
                days = int(s["days"])
                if slot in u and not (u[slot] & days) and days & 96 and not days & 31:
                    sl["we"] = {"on": True, "kind": spec["kind"], "time": spec.get("time", sl["we"]["time"]),
                                "offset": spec.get("offset", 0), "earliest": "", "latest": ""}
                    sl["days"] = u[slot] | days
                elif slot in u and not (u[slot] & days) and u[slot] & 96 and not u[slot] & 31:
                    sl["we"] = {"on": True, "kind": sl["kind"], "time": sl["time"], "offset": sl["offset"],
                                "earliest": "", "latest": ""}
                    sl.update(kind=spec["kind"], time=spec.get("time", sl["time"]), offset=spec.get("offset", 0),
                              earliest="", latest="", days=u[slot] | days)
                else:
                    sl.update(on=True, kind=spec["kind"], time=spec.get("time", sl["time"]),
                              offset=spec.get("offset", 0), earliest="", latest="", days=days, rand=0,
                              we={**sl["we"], "on": False})
                sl["on"] = True
                sl["pos"] = pos
                u[slot] = u.get(slot, 0) | days
            q("UPDATE schedules SET enabled=0 WHERE id=?", (iid,))
            off.append(s["name"] or f"Zeitplan {iid}")
        elif kind == "shade":
            r = q("SELECT * FROM shades WHERE id=?", (iid,), one=True)
            if not r:
                continue
            c0 = shade.rule_cfg(r)
            for d in c0["covers"]:
                if not _is_cover(d):
                    continue
                c = cfg_of(d)
                c["shade"] = {**c["shade"], **{k: c0[k] for k in DEFAULT["shade"] if k in c0}, "on": True, "sun": True,
                              "clouds_max": None}
            q("UPDATE shades SET enabled=0 WHERE id=?", (iid,))
            off.append(f"Beschattung „{r['name']}“")
        elif kind == "rule":
            r = q("SELECT * FROM rules WHERE id=?", (iid,), one=True)
            if not r:
                continue
            t, steps = json.loads(r["trig"] or "{}"), json.loads(r["action"] or "[]")
            mp = _rule_map(t, steps)
            if not mp:
                skipped.append(r["name"] or f"Regel {iid}")
                continue
            cv = []
            for s in steps:
                if s.get("type") == "switch":
                    cv += _covers_of(s.get("target"), s.get("mode"))[0]
            for d in dict.fromkeys(cv):
                c = cfg_of(d)
                for part, val in mp[1].items():
                    c[part] = {**c[part], **val}
            q("UPDATE rules SET enabled=0 WHERE id=?", (iid,))
            off.append(f"Regel „{r['name']}“")
    for d, c in upd.items():
        save(d, True, c)
    return {"covers": [dev_name(d) for d in upd], "off": off, "skipped": skipped}


# ======================= Hintergrund =======================
def on_status(dev, comp, new, old):
    """Kontakt geht auf/zu: sofort pruefen (Aussperrschutz)."""
    if "contact" in new and new.get("contact") != old.get("contact"):
        _kick.set()


def on_value(dev, comp, v):
    if comp.split(":")[0] in ("wind", "gust"):
        _kick.set()


def loop():
    while True:
        _kick.wait(20)
        _kick.clear()
        try:
            step()
        except Exception as e:
            print("Rollo-Automatik:", e, flush=True)


def start(bus):
    global BUS
    BUS = bus
    init_db()
    threading.Thread(target=loop, daemon=True, name="rolloauto").start()
