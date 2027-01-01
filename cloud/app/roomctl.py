# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Raumregelung fuer Klimaanlagen mit externem Fuehler.

Die Innengeraete messen unter der Decke bzw. im Luftstrom und regeln deshalb am Raum vorbei (Heizen: Raum zu warm).
Mit Raumregelung gilt die eingestellte Temperatur als Wunsch fuer den Raum. Die Cloud misst den Raum mit einem
oder mehreren Fuehlern (Mittelwert) und verstellt jede Minute die Solltemperatur am Geraet:

    Geraet = Wunsch + kp * (Wunsch - Raum) + Ausgleich

Der Ausgleich waechst langsam, solange der Raum unter dem Wunsch liegt, und sinkt, solange er darueber liegt (I-Anteil).
So lernt die Regelung die Abweichung des Geraetefuehlers selbst. Liegt der Raum beim Heizen um "cut" ueber dem Wunsch,
geht das Geraet auf seine kleinste Solltemperatur (Kompressor aus), beim Kuehlen entsprechend auf die groesste.

Mehrere Anlagen auf einer Ebene: gleiche Fuehler waehlen. Dann heizt die Anlage mit dem hoechsten Wunsch,
die anderen nehmen sich zurueck.

Wird am Geraet (Fernbedienung) eine andere Temperatur eingestellt, gilt sie als neuer Wunsch.

Ebene (Zone): Anlagen mit gleichem Ebenen-Namen teilen sich einen Wunsch. Jede Aenderung an einer Anlage (Karte,
Zeitplan, Fernbedienung) gilt fuer alle. Ein virtueller Zahlenregler auf einem Shelly Wall Display (number:200) wird in
beide Richtungen abgeglichen.

Handwert: Wird der Wunsch einer Ebene von Hand gestellt (Cloud, Tablet, App, Sprache, Fernbedienung), gilt er mindestens
hold_h Stunden (je Ebene einstellbar, Vorgabe 4; Verlaengern per Timer). Zeitplaene der Klimageraete verstellen die
Temperatur so lange nicht. Faellige Zeitpunkte werden gemerkt (pend) und nach Ablauf nachgeholt (climate.hold_step).
"""
import json
import threading
import time

from core import alert, dev_name, q

BUS = None
DEFAULT = {"on": False, "srcs": [], "kp": 1.0, "ki": 2.0, "cut": 0.5, "up": 5.0, "down": 8.0, "zone": ""}
WD_COMP = "number:200"
WISH_MIN, WISH_MAX = 16.0, 26.0   # Bereich des Ebenen-Wunschs an Karte und Tablets
HOLD_H, HOLD_MAX_H = 4.0, 24     # Handwert einer Ebene gilt mindestens so lange (Stunden)
MAX_AGE = 1800              # Fuehlerwert gilt 30 min
MIN_GAP = 240               # Geraet hoechstens alle 4 min verstellen (ausser bei grossem Sprung)
RESEND = 1800               # denselben Wert erst nach 30 min erneut senden
_lock = threading.RLock()
_seen = {}                  # dev -> (zuletzt gesehene Solltemperatur am Geraet, Zeitpunkt)
_pending = {}               # dev -> von der Fernbedienung? beim naechsten Durchlauf bestaetigen
_force = set()              # nach neuem Wunsch: MIN_GAP/RESEND einmal uebergehen
_wake = threading.Event()


def init_db():
    q("""CREATE TABLE IF NOT EXISTS climate_rc(dev TEXT PRIMARY KEY, cfg TEXT, wish REAL, off REAL DEFAULT 0,
         mode TEXT, last_set REAL, last_tgt REAL, room REAL, info TEXT)""")
    q("CREATE TABLE IF NOT EXISTS climate_zone(name TEXT PRIMARY KEY, wish REAL, wd TEXT, wd_comp TEXT)")
    cols = [r["name"] for r in q("PRAGMA table_info(climate_zone)")]
    for c, t in (("hold_until", "REAL"), ("hold_h", "REAL"), ("pend", "TEXT")):
        if c not in cols:
            q(f"ALTER TABLE climate_zone ADD COLUMN {c} {t}")


# ======================= Ebenen =======================
def zone_of(cfg):
    z = (cfg.get("zone") or "").strip()
    return z or None


def zone_get(name):
    try:
        return q("SELECT * FROM climate_zone WHERE name=?", (name,), one=True)
    except Exception:
        return None


def hold_hours(z):
    return HOLD_H if z["hold_h"] is None else z["hold_h"]


def zone_hold(name):
    """Bis wann gilt der Handwert der Ebene? None = kein Handwert, der Zeitplan darf stellen."""
    z = zone_get(name) if name else None
    return z["hold_until"] if z and z["hold_until"] and z["hold_until"] > time.time() else None


def hold_set(name, add_h):
    """Timer am Handwert: Stunden dazu, 0 = Handwert beenden (zurueck zum Zeitplan)."""
    add_h = float(add_h)
    if not 0 <= add_h <= HOLD_MAX_H:
        raise ValueError(f"Timer: 0 bis {HOLD_MAX_H} Stunden")
    with _lock:
        z = zone_get(name)
        if not z or not zone_members(name):
            raise ValueError("Ebene nicht gefunden")
        now = time.time()
        if add_h:
            t = min(now + HOLD_MAX_H * 3600, max(now, z["hold_until"] or 0) + add_h * 3600)
        elif z["hold_until"]:
            t = now
        else:
            return
        q("UPDATE climate_zone SET hold_until=? WHERE name=?", (t, name))
    if not add_h:
        import climate
        climate.hold_step()


def hold_defer(name, sid):
    """Faelliger Zeitpunkt waehrend des Handwerts: merken, der juengste zuletzt."""
    with _lock:
        z = zone_get(name)
        p = [x for x in json.loads(z["pend"] or "[]") if x != sid] + [sid]
        q("UPDATE climate_zone SET pend=? WHERE name=?", (json.dumps(p[-20:]), name))


def hold_expired():
    """Abgelaufene Handwerte aufraeumen -> gemerkte Zeitpunkte (IDs) in der Reihenfolge ihrer Faelligkeit."""
    out = []
    with _lock:
        for z in q("SELECT * FROM climate_zone WHERE hold_until IS NOT NULL AND hold_until<=?", (time.time(),)):
            out += json.loads(z["pend"] or "[]")
            q("UPDATE climate_zone SET hold_until=NULL, pend=NULL WHERE name=?", (z["name"],))
    return out


def zone_members(name):
    out = []
    for r in q("SELECT dev, cfg FROM climate_rc"):
        c = json.loads(r["cfg"] or "{}")
        if c.get("on") and zone_of(c) == name:
            out.append(r["dev"])
    return out


def zones():
    out = []
    for z in q("SELECT * FROM climate_zone ORDER BY name"):
        mem = zone_members(z["name"])
        if not mem:
            continue
        rooms = [x["room"] for x in (q("SELECT room FROM climate_rc WHERE dev=?", (d,), one=True) for d in mem)
                 if x and x["room"] is not None]
        out.append({"name": z["name"], "wish": z["wish"], "wd": z["wd"], "members": mem,
                    "hold_until": zone_hold(z["name"]), "hold_h": hold_hours(z),
                    "room": round(sum(rooms) / len(rooms), 1) if rooms else None, **zone_sensors(mem)})
    return out


def zone_sensors(mem):
    """Ausgewaehlte Raumfuehler aller Anlagen der Ebene (jeder nur einmal) + Mittelwert."""
    import shade
    srcs = []
    for d in mem:
        r = q("SELECT cfg FROM climate_rc WHERE dev=?", (d,), one=True)
        for s in (json.loads(r["cfg"] or "{}").get("srcs") or []) if r else []:
            if s not in srcs:
                srcs.append(s)
    sens, vals = [], []
    for s in srcs:
        v, why = shade.source_value(s, MAX_AGE)
        ok = isinstance(v, (int, float))
        if ok:
            vals.append(float(v))
        sens.append({"src": s, "label": shade.source_label(s), "value": float(v) if ok else None, "bad": None if ok else (why or "?")})
    return {"sensors": sens, "avg": round(sum(vals) / len(vals), 2) if vals else None}


def _wd_push(z, w):
    if not (z and z["wd"] and BUS):
        return
    def run():
        try:
            BUS.rpc(z["wd"], "Number.Set", {"id": int(z["wd_comp"].split(":")[1]), "value": w})
        except Exception as e:
            print("Raumregelung Wall Display:", e, flush=True)
    threading.Thread(target=run, daemon=True).start()


def set_wish(dev, w, src="cloud", sent=False):
    """Wunsch setzen – bei einer Ebene fuer alle Anlagen der Ebene. src: cloud | remote | wd = von Hand (startet die Haltezeit),
    sched = Zeitplan, init = erster Wert vom Geraet."""
    r = get(dev)
    z = zone_of(r["cfg"]) if r else None
    devs = zone_members(z) if z else [dev]
    if dev not in devs:
        devs.append(dev)
    with _lock:
        if z:
            zr = zone_get(z)
            if zr is None:
                q("INSERT INTO climate_zone(name, wish) VALUES(?,?)", (z, w))
            else:
                q("UPDATE climate_zone SET wish=? WHERE name=?", (w, z))
            if src in ("cloud", "remote", "wd"):
                h = hold_hours(zone_get(z))
                if h > 0:                                # ein laenger gestellter Timer bleibt
                    q("UPDATE climate_zone SET hold_until=MAX(COALESCE(hold_until, 0), ?) WHERE name=?",
                      (time.time() + h * 3600, z))
        for d in devs:
            _pending.pop(d, None)                        # der neue Wunsch geht vor
            q("UPDATE climate_rc SET wish=? WHERE dev=?", (w, d))
            if not (sent and d == dev):                  # Anlagen gleich nachziehen. last_set bleibt stehen: sonst haelt
                _force.add(d)                            # step() die Antwort auf den letzten Befehl fuer die Fernbedienung
    if z and src != "wd":
        _wd_push(zone_get(z), w)
    _wake.set()


def zone_wish(name, w):
    """Wunsch einer Ebene vom Tablet."""
    mem = zone_members(name)
    if not mem:
        raise ValueError("Ebene nicht gefunden")
    w = float(w)
    if not WISH_MIN <= w <= WISH_MAX:
        raise ValueError(f"Erlaubt sind {WISH_MIN:g} bis {WISH_MAX:g} °C")
    set_wish(mem[0], round(w * 2) / 2)


def zone_save(name, d):
    zr = zone_get(name)
    if zr is None:
        q("INSERT INTO climate_zone(name, wish) VALUES(?, NULL)", (name,))
    if "wd" in d:
        wd = (d.get("wd") or "").strip() or None
        q("UPDATE climate_zone SET wd=?, wd_comp=? WHERE name=?", (wd, WD_COMP if wd else None, name))
        if wd:
            _wd_create(wd)
            z = zone_get(name)
            if z["wish"] is not None:
                _wd_push(z, z["wish"])
    if d.get("hold_h") not in (None, ""):
        h = float(d["hold_h"])
        if not 0 <= h <= HOLD_MAX_H:
            raise ValueError(f"Handwert halten: 0 bis {HOLD_MAX_H} Stunden")
        q("UPDATE climate_zone SET hold_h=? WHERE name=?", (h, name))
    if d.get("hold") is not None:
        hold_set(name, d["hold"])
    if d.get("wish") is not None:
        mem = zone_members(name)
        if not mem:
            raise ValueError("Keine Anlage in dieser Ebene")
        set_wish(mem[0], float(d["wish"]))
    return zone_get(name)


def _wd_create(wd):
    """Virtuellen Regler auf dem Wall Display anlegen, falls er fehlt."""
    cid = int(WD_COMP.split(":")[1])
    try:
        BUS.rpc(wd, "Number.GetConfig", {"id": cid})
        return
    except Exception:
        pass
    BUS.rpc(wd, "Virtual.Add", {"type": "number", "id": cid, "config": {
        "name": "Heizen Ebene", "min": 16, "max": 26, "step": 0.5, "persisted": True, "default_value": 20,
        "meta": {"ui": {"view": "slider", "unit": "°C", "step": 0.5}}}})


def on_number(dev, comp, st):
    """Status eines Zahlenreglers (Wall Display) – vom Bus."""
    v = st.get("value") if isinstance(st, dict) else None
    if not isinstance(v, (int, float)):
        return
    try:
        zs = q("SELECT * FROM climate_zone WHERE wd=? AND wd_comp=?", (dev, comp))
    except Exception:
        return
    for z in zs:
        if z["wish"] is not None and abs(float(v) - z["wish"]) < 0.01:
            continue
        mem = zone_members(z["name"])
        if mem:
            set_wish(mem[0], float(v), src="wd")


def _row(dev):
    try:
        return q("SELECT * FROM climate_rc WHERE dev=?", (dev,), one=True)
    except Exception:                                   # Tabelle noch nicht angelegt (Start)
        return None


def get(dev):
    r = _row(dev)
    if not r:
        return None
    cfg = {**DEFAULT, **json.loads(r["cfg"] or "{}")}
    wish = r["wish"]
    z = zone_of(cfg) if cfg["on"] else None
    if z:
        zr = zone_get(z)
        if zr and zr["wish"] is not None:
            wish = zr["wish"]
    return {"cfg": cfg, "wish": wish, "off": r["off"] or 0.0, "zone": z,
            "last_tgt": r["last_tgt"], "room": r["room"], "info": r["info"] or ""}


def active(dev):
    r = get(dev)
    return r if r and r["cfg"]["on"] and r["cfg"]["srcs"] else None


def _status(dev):
    r = q("SELECT status, online FROM devices WHERE id=?", (dev,), one=True)
    return (json.loads(r["status"] or "{}"), bool(r["online"])) if r else ({}, False)


def _limits(st):
    return float(st.get("min_C") or 16), float(st.get("max_C") or 30), float(st.get("step_C") or 1)


def save(dev, c):
    cfg = dict(DEFAULT)
    cfg["on"] = bool(c.get("on"))
    cfg["srcs"] = [str(s) for s in (c.get("srcs") or []) if str(s).startswith("dev:")][:6]
    cfg["kp"] = max(0.0, min(3.0, float(c.get("kp", DEFAULT["kp"]))))
    cfg["ki"] = max(0.0, min(10.0, float(c.get("ki", DEFAULT["ki"]))))
    cfg["cut"] = max(0.2, min(3.0, float(c.get("cut", DEFAULT["cut"]))))
    cfg["up"] = max(0.0, min(10.0, float(c.get("up", DEFAULT["up"]))))
    cfg["down"] = max(0.0, min(15.0, float(c.get("down", DEFAULT["down"]))))
    cfg["zone"] = str(c.get("zone") or "").strip()[:30]
    if cfg["on"] and not cfg["srcs"]:
        raise ValueError("Mindestens einen Raumfühler wählen")
    with _lock:
        r = _row(dev)
        st, _ = _status(dev)
        if not r:
            q("INSERT INTO climate_rc(dev, cfg, wish, off, mode) VALUES(?,?,?,0,?)",
              (dev, json.dumps(cfg), st.get("target_C"), st.get("mode")))
        else:
            was = json.loads(r["cfg"] or "{}").get("on")
            q("UPDATE climate_rc SET cfg=? WHERE dev=?", (json.dumps(cfg), dev))
            if cfg["on"] and not was:                      # neu eingeschaltet: Wunsch = jetzige Einstellung
                q("UPDATE climate_rc SET wish=?, off=0, last_tgt=NULL, mode=? WHERE dev=?",
                  (st.get("target_C"), st.get("mode"), dev))
            if not cfg["on"] and was and r["wish"] is not None:   # aus: Wunsch wieder direkt ans Geraet
                try:
                    BUS.rpc(dev, "Climate.Set", {"id": 0, "target_C": r["wish"]})
                except Exception:
                    pass
    z = zone_of(cfg) if cfg["on"] else None
    if z:                                                  # Ebene: gemeinsamer Wunsch, beim ersten Mal von hier
        zr = zone_get(z)
        if zr is None or zr["wish"] is None:
            w = (_row(dev) or {})["wish"] if _row(dev) else st.get("target_C")
            if zr is None:
                q("INSERT INTO climate_zone(name, wish) VALUES(?,?)", (z, w))
            else:
                q("UPDATE climate_zone SET wish=? WHERE name=?", (w, z))
    _wake.set()
    return cfg


def room_temp(cfg):
    import shade
    vals, bad = [], []
    for s in cfg["srcs"]:
        v, why = shade.source_value(s, MAX_AGE)
        if isinstance(v, (int, float)):
            vals.append(float(v))
        else:
            bad.append(why or "?")
    return (round(sum(vals) / len(vals), 2) if vals else None), bad


def _target(r, st, room):
    """Solltemperatur fuers Geraet aus Wunsch, Raum und Ausgleich (ohne den Ausgleich zu veraendern)."""
    cfg, wish, off = r["cfg"], r["wish"], r["off"]
    mn, mx, stp = _limits(st)
    if wish is None:
        return None
    if room is None:
        return wish
    e = wish - room
    mode = st.get("mode")
    if mode == "heat" and e <= -cfg["cut"]:
        return mn
    if mode == "cool" and e >= cfg["cut"]:
        return mx
    t = wish + cfg["kp"] * e + off
    t = max(mn, min(mx, t))
    return round(t / stp) * stp


def filter_set(dev, p, src="cloud"):
    """Vor jedem Climate.Set: target_C ist bei aktiver Raumregelung der Wunsch fuer den Raum."""
    if "target_C" not in p and "mode" not in p:
        return p
    r = active(dev)
    if not r:
        return p
    with _lock:
        st, _ = _status(dev)
        if "mode" in p and p["mode"] != st.get("mode"):
            q("UPDATE climate_rc SET off=0, mode=? WHERE dev=?", (p["mode"], dev))
            r["off"] = 0.0
        if "target_C" in p:
            try:
                w = float(p["target_C"])
            except (TypeError, ValueError):
                return p
            set_wish(dev, w, src=src, sent=True)
            r["wish"] = w
            if "mode" in p:
                st = {**st, "mode": p["mode"]}
            t = _target(r, st, room_temp(r["cfg"])[0])
            p = {**p, "target_C": t}
            q("UPDATE climate_rc SET last_tgt=?, last_set=? WHERE dev=?", (t, time.time(), dev))
    return p


def step():
    now = time.time()
    for row in q("SELECT dev FROM climate_rc"):
        dev = row["dev"]
        with _lock:
            r = active(dev)
            if not r:
                continue
            cfg = r["cfg"]
            st, online = _status(dev)
            if not online or st.get("link") is False or "target_C" not in st:
                continue
            raw = _row(dev)
            cur = st.get("target_C")
            # Am Geraet (Fernbedienung) verstellt -> neuer Wunsch. Nur wenn sich der Geraetewert von selbst
            # geaendert hat (nicht, wenn die Anlage einen gesendeten Wert begrenzt oder einen Befehl verpasst hat)
            # und der neue Wert beim naechsten Durchlauf noch steht.
            prev, prev_ts = _seen.get(dev, (None, 0))
            _seen[dev] = (cur, now)
            remote = False
            if cur is not None and raw["last_tgt"] is not None and abs(cur - raw["last_tgt"]) > 0.01:
                if _pending.get(dev) is not None and abs(_pending[dev] - cur) < 0.01:
                    remote = True
                elif prev is not None and abs(cur - prev) > 0.01 and (raw["last_set"] or 0) < prev_ts - 5:
                    _pending[dev] = cur                    # nicht die Antwort auf unseren letzten Befehl
            if remote or (_pending.get(dev) is not None and abs(_pending[dev] - (cur or 0)) > 0.01):
                _pending.pop(dev, None)
            if remote:
                q("UPDATE climate_rc SET last_tgt=? WHERE dev=?", (cur, dev))   # Ausgleich bleibt
                set_wish(dev, cur, src="remote")
                r["wish"] = cur
                alert(dev, "rule", f"{dev_name(dev)}: Raumregelung übernimmt {cur:g} °C von der Fernbedienung",
                      push=False)
            if r["wish"] is None:
                set_wish(dev, cur, src="init")
                r["wish"] = cur
            room, bad = room_temp(cfg)
            info = "" if room is not None else "Raumfühler: " + ", ".join(sorted(set(bad)))
            mode = st.get("mode")
            if mode != raw["mode"]:
                q("UPDATE climate_rc SET off=0, mode=? WHERE dev=?", (mode, dev))
                r["off"] = 0.0
            mn, mx, stp = _limits(st)
            if st.get("output") and mode in ("heat", "cool") and room is not None:
                e = r["wish"] - room
                t_raw = r["wish"] + cfg["kp"] * e + r["off"]
                # I-Anteil (K pro K Abweichung und Stunde), Anti-Windup an den Geraetegrenzen
                d = cfg["ki"] * e / 60.0
                if (t_raw >= mx and d > 0) or (t_raw <= mn and d < 0):
                    d = 0.0
                if (mode == "heat" and e <= -cfg["cut"]) or (mode == "cool" and e >= cfg["cut"]):
                    d = 0.0                                   # Geraet ist ohnehin abgeregelt
                elif (mode == "heat" and e < 0 and r["off"] <= 0) or (mode == "cool" and e > 0 and r["off"] >= 0):
                    d *= 0.3                                  # unter 0 nur langsam absenken (kein Unterschwingen)
                off = max(-cfg["down"], min(cfg["up"], r["off"] + d))
                q("UPDATE climate_rc SET off=? WHERE dev=?", (off, dev))
                r["off"] = off
            q("UPDATE climate_rc SET room=?, info=? WHERE dev=?", (room, info, dev))
            if not st.get("output") or dev in _pending:      # aus, oder Fernbedienung gerade verstellt: abwarten
                continue
            if mode not in ("heat", "cool"):
                tgt = r["wish"]
            else:
                tgt = _target(r, st, room)
            force = dev in _force
            _force.discard(dev)
            if tgt is None or cur is None or abs(tgt - cur) < 0.01:
                if raw["last_tgt"] is None and cur is not None:
                    q("UPDATE climate_rc SET last_tgt=? WHERE dev=?", (cur, dev))
                continue
            same = raw["last_tgt"] is not None and abs(tgt - raw["last_tgt"]) < 0.01
            if same and not force and now - (raw["last_set"] or 0) < RESEND:
                continue                                   # schon gesendet; Anlage begrenzt (Midea heizt ab 17 °C)
            if not same and not force and now - (raw["last_set"] or 0) < MIN_GAP and abs(tgt - cur) < 2:
                continue
            try:
                BUS.rpc(dev, "Climate.Set", {"id": 0, "target_C": tgt}, timeout=15)
                q("UPDATE climate_rc SET last_tgt=?, last_set=? WHERE dev=?", (tgt, now, dev))
            except TimeoutError:                           # Befehl ist meist angekommen, nur die Antwort fehlt
                q("UPDATE climate_rc SET last_tgt=?, last_set=?, info=? WHERE dev=?",
                  (tgt, now, "Gerät bestätigt Befehle nicht (MQTT-Antwort fehlt)", dev))
            except Exception as ex:
                q("UPDATE climate_rc SET info=? WHERE dev=?", (f"Gerät: {ex}", dev))


def view(dev):
    r = get(dev)
    if not r or not r["cfg"]["on"]:
        return None
    return {"on": True, "wish": r["wish"], "zone": r["zone"], "room": r["room"], "off": round(r["off"], 1),
            "dev_tgt": r["last_tgt"],
            "srcs": len(r["cfg"]["srcs"]), "info": r["info"]}


def wish(dev):
    r = active(dev)
    return r["wish"] if r else None


def loop():
    while True:
        try:
            step()
        except Exception as e:
            print("Raumregelung:", e, flush=True)
        _wake.wait(60 - time.time() % 60 + 20)
        if _wake.is_set():
            _wake.clear()
            time.sleep(2)


def start(bus):
    global BUS
    BUS = bus
    init_db()
    threading.Thread(target=loop, daemon=True).start()
