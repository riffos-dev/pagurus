# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Automatik: Fertig-Erkennung (Waesche & Co.), Zeitplaene, Regeln, Konfig-Sicherung, Firmware."""
import json
import math
import secrets
import threading
import time

import fridge
import notify
import updsrc
from datetime import datetime, timedelta

from core import (TZ, alert, dev_name, fmt_dur, fmt_eur, fmt_kwh, now_local, price_eur_kwh, q,
                  qid, setting)

BUS = None            # wird von der App gesetzt (bus.BUS)
_lock = threading.RLock()

# ======================= Fertig-Erkennung =======================
TYPES = {
    "washer":     {"label": "Waschmaschine", "start_w": 15, "start_s": 120, "end_w": 5, "end_s": 360, "remind_min": 30},
    "dryer":      {"label": "Trockner", "start_w": 50, "start_s": 60, "end_w": 10, "end_s": 300, "remind_min": 20},
    "dishwasher": {"label": "Spülmaschine", "start_w": 15, "start_s": 120, "end_w": 5, "end_s": 900, "remind_min": 0},
    "other":      {"label": "Gerät", "start_w": 10, "start_s": 60, "end_w": 3, "end_s": 300, "remind_min": 0},
}
LAUNDRY = ("washer", "dryer")
START_GAP_LAUNDRY = 90    # s unter der Startschwelle, die den Start noch nicht abbrechen (Waesche)
START_GAP = 30            # dto. andere Geraete
_ap_mem = {}          # dev -> {"cand_total":…, "low_total":…, "last_ts":…, "acc_wh":…}


def appliance(dev):
    return q("SELECT * FROM appliances WHERE dev=?", (dev,), one=True)


def set_appliance(dev, cfg):
    t = cfg.get("type") or "other"
    if t not in TYPES:
        raise ValueError("Unbekannter Typ")
    d = {**TYPES[t], **{k: v for k, v in cfg.items() if v not in (None, "")}}
    old = appliance(dev)
    if old:
        q("""UPDATE appliances SET type=?, label=?, start_w=?, start_s=?, end_w=?, end_s=?, remind_min=? WHERE dev=?""",
          (t, d.get("label") or TYPES[t]["label"], float(d["start_w"]), int(d["start_s"]), float(d["end_w"]),
           int(d["end_s"]), int(d["remind_min"]), dev))
    else:
        q("""INSERT INTO appliances(dev, type, label, start_w, start_s, end_w, end_s, remind_min, state)
             VALUES(?,?,?,?,?,?,?,?, 'idle')""",
          (dev, t, d.get("label") or TYPES[t]["label"], float(d["start_w"]), int(d["start_s"]), float(d["end_w"]),
           int(d["end_s"]), int(d["remind_min"])))


def _total(st, dev, now, p):
    """Zaehlerstand in Wh; ohne aenergy wird die Leistung aufintegriert."""
    tot = (st.get("aenergy") or {}).get("total")
    m = _ap_mem.setdefault(dev, {"acc_wh": 0.0, "last_ts": now})
    m["acc_wh"] += p * max(0.0, now - (m.get("last_ts") or now)) / 3600.0
    m["last_ts"] = now
    return float(tot) if tot is not None else m["acc_wh"]


def _appliance_step(dev, st):
    a = appliance(dev)
    if not a or "apower" not in st:
        return
    now = time.time()
    p = float(st.get("apower") or 0)
    tot = _total(st, dev, now, p)
    mem = _ap_mem[dev]
    state, cand, low = a["state"], a["cand"], a["low"]
    # Shellys melden bei Aenderung: die Zeit seit der letzten Meldung gehoert zum vorherigen Wert
    dt = min(120.0, max(0.0, now - mem.get("step_ts", now)))
    was_on = mem.get("was_on", False)
    mem["step_ts"] = now
    mem["was_on"] = p >= a["start_w"]
    if state in ("idle", "finished"):
        if cand and "act" not in mem:                  # nach Neustart der Cloud: Start neu beginnen
            q("UPDATE appliances SET cand=NULL WHERE dev=?", (dev,))
            cand = None
        if p >= a["start_w"]:
            mem.pop("cand_dip", None)
            if not cand:
                q("UPDATE appliances SET cand=? WHERE dev=?", (now, dev))
                mem["cand_total"] = tot
                mem["act"] = 0.0
                cand = now
            elif was_on:
                mem["act"] += dt
            # Start: mindestens start_s vergangen und davon mind. die Haelfte ueber der Schwelle.
            # So zaehlt eine Waschmaschine mit Pausen (Wasserzulauf, Trommel steht), Knitterschutz
            # eines fertigen Trockners (kurze Drehungen alle paar Minuten) aber nicht.
            if now - cand >= a["start_s"] and mem["act"] >= 0.5 * (now - cand):
                rid = qid("INSERT INTO runs(dev, type, start, start_total, peak_w) VALUES(?,?,?,?,?)",
                          (dev, a["type"], cand, mem.get("cand_total", tot), p))
                if state == "finished":                # neuer Lauf quittiert den alten ("fertig" weg)
                    q("UPDATE runs SET ack=1 WHERE dev=? AND id<?", (dev, rid))
                mem.pop("act", None); mem.pop("cand_dip", None)
                q("UPDATE appliances SET state='running', since=?, run_id=?, cand=NULL, low=NULL WHERE dev=?",
                  (cand, rid, dev))
                on_appliance(dev, "started", a["label"])
        elif cand:
            # kurze Pausen unterbrechen den Start nicht
            if was_on:
                mem["act"] += dt
            dip = mem.setdefault("cand_dip", now)
            if now - dip > (START_GAP_LAUNDRY if a["type"] in LAUNDRY else START_GAP):
                q("UPDATE appliances SET cand=NULL WHERE dev=?", (dev,))
                mem.pop("cand_dip", None); mem.pop("act", None)
    elif state == "running":
        q("UPDATE runs SET peak_w=MAX(COALESCE(peak_w,0), ?) WHERE id=?", (p, a["run_id"]))
        if p < a["end_w"]:
            if not low:
                q("UPDATE appliances SET low=? WHERE dev=?", (now, dev))
                mem["low_total"] = tot
            elif now - low >= a["end_s"]:
                r = q("SELECT * FROM runs WHERE id=?", (a["run_id"],), one=True)
                end_total = mem.get("low_total", tot)
                wh = max(0.0, end_total - (r["start_total"] or end_total)) if r else 0.0
                cost = wh / 1000.0 * price_eur_kwh()
                q("UPDATE runs SET end=?, wh=?, cost=? WHERE id=?", (low, wh, cost, a["run_id"]))
                q("UPDATE appliances SET state='finished', since=?, low=NULL WHERE dev=?", (low, dev))
                dur = low - (r["start"] if r else low)
                alert(dev, "finished", f"{a['label']} ({dev_name(dev)}) fertig – {fmt_dur(dur)}, "
                      f"{fmt_kwh(wh)}, {fmt_eur(cost)}", title=f"{a['label']} fertig")
                on_appliance(dev, "finished", a["label"])
        elif low:
            q("UPDATE appliances SET low=NULL WHERE dev=?", (dev,))


def ack_appliance(dev):
    q("UPDATE runs SET ack=1 WHERE dev=? AND end IS NOT NULL", (dev,))
    q("UPDATE appliances SET state='idle' WHERE dev=? AND state='finished'", (dev,))


def appliance_view(a):
    """Zustand fuer die Oberflaeche inkl. Restzeit-Schaetzung aus den letzten Laeufen."""
    dev = a["dev"]
    d = q("SELECT name, online, status FROM devices WHERE id=?", (dev,), one=True)
    st = json.loads(d["status"] or "{}") if d else {}
    live = bool(d and d["online"])
    hist = q("""SELECT end-start AS dur, wh FROM runs WHERE dev=? AND end IS NOT NULL AND end-start>300
                ORDER BY id DESC LIMIT 10""", (dev,))
    avg_dur = sum(h["dur"] for h in hist) / len(hist) if hist else None
    avg_wh = sum(h["wh"] or 0 for h in hist) / len(hist) if hist else None
    out = {"dev": dev, "name": (d["name"] if d and d["name"] else dev), "online": bool(d and d["online"]),
           "type": a["type"], "label": a["label"], "state": a["state"], "since": a["since"],
           "apower": st.get("apower") if live else None, "avg_dur": avg_dur, "avg_wh": avg_wh,
           "cfg": {k: a[k] for k in ("start_w", "start_s", "end_w", "end_s", "remind_min")}}
    if a["state"] == "running" and a["run_id"]:
        r = q("SELECT * FROM runs WHERE id=?", (a["run_id"],), one=True)
        tot = (st.get("aenergy") or {}).get("total")
        wh = max(0.0, float(tot) - r["start_total"]) if (tot is not None and r["start_total"] is not None) else None
        el = time.time() - r["start"]
        out.update({"elapsed": el, "wh": wh, "cost": (wh or 0) / 1000 * price_eur_kwh(), "peak_w": r["peak_w"],
                    "remaining": max(0, avg_dur - el) if avg_dur else None,
                    "progress": min(0.99, el / avg_dur) if avg_dur else None})
    if a["state"] == "finished":
        r = q("SELECT * FROM runs WHERE dev=? AND end IS NOT NULL ORDER BY id DESC LIMIT 1", (dev,), one=True)
        if r:
            out.update({"last": dict(r), "waiting": time.time() - r["end"]})
    m0 = now_local().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    s = q("SELECT COUNT(*) AS n, SUM(wh) AS wh, SUM(cost) AS cost FROM runs WHERE dev=? AND end IS NOT NULL AND start>=?",
          (dev, m0), one=True)
    out["month"] = {"n": s["n"], "wh": s["wh"] or 0, "cost": s["cost"] or 0}
    return out


def _reminders():
    for a in q("SELECT * FROM appliances WHERE state='finished' AND remind_min>0"):
        r = q("SELECT * FROM runs WHERE dev=? AND end IS NOT NULL ORDER BY id DESC LIMIT 1", (a["dev"],), one=True)
        if r and not r["ack"] and not r["reminded"] and time.time() - r["end"] >= a["remind_min"] * 60:
            q("UPDATE runs SET reminded=1 WHERE id=?", (r["id"],))
            alert(a["dev"], "reminder", f"{a['label']} ({dev_name(a['dev'])}) ist seit "
                  f"{fmt_dur(time.time() - r['end'])} fertig und wartet", title=f"{a['label']} wartet")


# ======================= Ziele (Geraet / Raum) =======================
def resolve(target):
    if not target:
        return []
    kind, _, val = target.partition(":")
    if kind == "dev":
        return [val]
    if kind == "room":
        return [r["id"] for r in q("SELECT id, status FROM devices WHERE room=? AND hidden=0 "
                                   "AND COALESCE(comp,'')!='sensor:0' AND COALESCE(comp,'')!='fsensor:0' AND COALESCE(comp,'') NOT LIKE 'pm1:%'", (val,))
                if not json.loads(r["status"] or "{}").get("meter_only")]
    return []


def target_label(target):
    kind, _, val = (target or "").partition(":")
    if kind == "scene":
        r = q("SELECT name FROM scenes WHERE id=?", (int(val or 0),), one=True)
        return f"Szene {r['name'] if r else val}"
    if kind == "omada":
        import omada_set
        return omada_set.label(target)
    return f"Raum {val}" if kind == "room" else dev_name(val)


def run_scene(sid, ttl=None, stagger=None):
    """Szene ausfuehren: alle Aktionen gleichzeitig (mehrere Rollos versetzt, siehe coverq). Liefert Fehlerliste.
    ttl: Gueltigkeit von Schlossbefehlen (aus Regeln/Zeitplaenen kurz, siehe do_switch)."""
    import coverq
    r = q("SELECT * FROM scenes WHERE id=?", (int(sid),), one=True)
    if not r:
        return [f"Szene {sid} gibt es nicht"]
    q("UPDATE scenes SET last_run=? WHERE id=?", (time.time(), r["id"]))
    acts = [a for a in json.loads(r["actions"] or "[]") if not str(a.get("target", "")).startswith("scene:")]
    if stagger is None:
        stagger = coverq.manual_too() and \
            len({d for a in acts for d in resolve(a.get("target")) if is_cover_dev(d)}) > 1
    why = f"Szene „{r['name']}“"
    errs, lock = [], threading.Lock()

    def one(a):
        e = do_switch(a.get("target"), a.get("mode") or "on", ttl, stagger, why)
        with lock:
            errs.extend(e)
    th = [threading.Thread(target=one, args=(a,), daemon=True) for a in acts]
    for t in th:
        t.start()
    for t in th:
        t.join(30)
    return errs


# ======================= Schalt-Aktionen =======================
FADE_MAX = 6 * 3600       # s, laengstes sanftes Dimmen
FADE_STEP_MIN = 2.0       # s, kuerzester Abstand zwischen zwei Dimmschritten
FADES = {}                # dev -> threading.Event des laufenden Dimmens; anderes Schalten bricht es ab
DIM_KINDS = ("light", "cct", "rgbw")


def split_mode(mode):
    """'dim:70~1800' -> ('dim:70', 1800.0): Aktion und Dauer fuers sanfte Dimmen in s (0 = sofort)."""
    m, _, f = str(mode or "on").partition("~")
    try:
        fs = max(0.0, min(float(FADE_MAX), float(f))) if f else 0.0
    except ValueError:
        fs = 0.0
    return m, fs


# Licht am Deckenventilator (Pagurus-IR-Sender, fan:<n>): Fan.LightToggle bzw. Fan.Set light. Bei anderen Geraeten
# (z. B. Raum als Ziel) wie umschalten/an/aus.
LIGHT_MODES = ("light", "light_on", "light_off")
LIGHT_PLAIN = {"light": "toggle", "light_on": "on", "light_off": "off"}


def mode_ok(mode, extra=()):
    """Gueltige Aktion: on/off/toggle/unlatch/unlock/lock, pos:0-100 (Rollladen), dim:1-100 (Helligkeit),
    bei dim:/off optional ~Sekunden fuer sanftes Dimmen."""
    m, _, f = str(mode or "").partition("~")
    if f and not (f.isdigit() and int(f) <= FADE_MAX and (m == "off" or m.startswith("dim:"))):
        return False
    if m in ("on", "off", "toggle", "unlatch", "unlock", "lock") + LIGHT_MODES + tuple(extra):
        return True
    return any(m.startswith(p) and m[4:].isdigit() and lo <= int(m[4:]) <= 100 for p, lo in (("pos:", 0), ("dim:", 1)))


def act_ok(target, mode, extra=()):
    """Passt die Aktion zum Ziel? Omada-Ziele haben eigene Aktionen (omada_set.MODES)."""
    if str(target or "").startswith("omada:"):
        import omada_set
        return omada_set.mode_ok(target, mode)
    return mode_ok(mode, extra)


def dimmable(comp):
    return (comp or "").split(":")[0] in DIM_KINDS


def stop_fade(dev):
    ev = FADES.pop(dev, None)
    if ev:
        ev.set()


def start_fade(dev, target, secs):
    """Helligkeit von jetzt (aus = 1 %) bis target (0 = aus) ueber secs Sekunden aendern. Schaltet jemand
    anders (Oberflaeche, Matter, Taster am Geraet), endet das Dimmen dort, wo es gerade ist."""
    stop_fade(dev)
    ev = FADES[dev] = threading.Event()
    threading.Thread(target=_fade, args=(dev, int(target), float(secs), ev), daemon=True).start()


def _fade(dev, target, secs, ev):
    def stat():
        r = q("SELECT comp, status FROM devices WHERE id=?", (dev,), one=True)
        return (r["comp"] or "", json.loads(r["status"] or "{}")) if r else ("", {})
    try:
        comp, st = stat()
        if not dimmable(comp):                     # Schalter im Raum: an sofort, aus am Ende
            if target > 0:
                BUS.switch(dev, True, fade=ev)
            elif not ev.wait(secs):
                BUS.switch(dev, False, fade=ev)
            return
        on = bool(st.get("output"))
        if not on and target <= 0:
            return
        start = int(st.get("brightness") or 0) if on else 0
        if not on:                                 # aus: mit kleinster Helligkeit einschalten
            BUS.switch(dev, True, 1, fade=ev)
            start = int(stat()[1].get("brightness") or 1)
        n = min(abs(target - start), int(secs // FADE_STEP_MIN))
        if n < 1:
            if target != start and FADES.get(dev) is ev:
                BUS.switch(dev, target > 0, target, fade=ev)
            return
        dt, last, t0 = secs / n, start, time.monotonic()
        tol = max(5.0, abs(target - start) / n + 3)
        for i in range(1, n + 1):
            if i > 1 and ev.wait(max(0.0, t0 + (i - 1) * dt - time.monotonic())):
                return                             # abgebrochen
            st = stat()[1]
            if not st.get("output") or abs(int(st.get("brightness") or 0) - last) > tol:
                return                             # von Hand geaendert -> so lassen
            v = round(start + (target - start) * i / n)
            BUS.switch(dev, v > 0, v, transition=dt, fade=ev)   # Pagurus/Shelly blendet den Schritt selbst ueber
            last = int(stat()[1].get("brightness") or v)
    except Exception as e:
        alert(dev, "rule", f"{dev_name(dev)}: Dimmen abgebrochen – {e}")
    finally:
        if FADES.get(dev) is ev:
            FADES.pop(dev, None)


def is_cover_dev(dev):
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    return bool(r and (r["comp"] or "").startswith("cover:"))


def _cover_go(dev, mode):
    """Rollo fahren (Automatik): pos:NN, on = auf, off = zu, toggle. Sturm- und Aussperrschutz der Automatik je
    Rollo (rolloauto.guard) koennen die Fahrt verhindern oder die Position begrenzen."""
    import rolloauto
    import shade
    if mode.startswith("pos:"):
        shade.move(dev, max(0, min(100, int(float(mode[4:])))))
        return
    want = None if mode == "toggle" else (100 if mode == "on" else 0)
    pos, why = rolloauto.guard(dev, want)
    if pos is None and why:
        raise RuntimeError(why)
    if want is not None and pos != want:
        shade.move(dev, pos, guard=False)        # begrenzt (Tuer offen): nur bis zur Mindestoeffnung
        return
    shade.AUTO[dev] = time.time()
    BUS.switch(dev, None if mode == "toggle" else mode == "on")


def do_switch(target, mode, ttl=None, stagger=None, why=""):
    """mode: 'on' | 'off' | 'toggle' | 'pos:NN' (Rollladen) | 'dim:NN' (einschalten mit Helligkeit), bei dim/off
    optional '~Sekunden' (sanft dimmen). Ziel scene:ID fuehrt die Szene aus. Liefert Fehlerliste.
    ttl: so lange (s) gilt ein Schlossbefehl (Nuki), danach wird er verworfen statt nachgeholt – None = von Hand.
    stagger: Rollos versetzt fahren (coverq) – True immer (Zeitplan, Regel), None nur bei mehreren Rollos in diesem
    Aufruf und „auch von Hand“ an, False nie. Fehler versetzter Fahrten kommen spaeter als Meldung."""
    import coverq
    import rolloauto
    if (target or "").startswith("scene:"):
        return run_scene(int(target[6:] or 0), ttl, stagger)
    if (target or "").startswith("omada:"):
        import omada_set
        return omada_set.switch(target, mode)
    mode, fade = split_mode(mode)
    errs = []
    devs = resolve(target)
    if stagger is None:
        stagger = coverq.manual_too() and sum(1 for d in devs if is_cover_dev(d)) > 1
    for dev in devs:
        try:
            r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
            if r and (r["comp"] or "").startswith("lock:"):     # Nuki: oeffnen/auf-/abschliessen
                import nuki
                act = {"on": "unlock", "off": "lock"}.get(mode, mode)
                if act == "lock" and ttl:                   # Automatik: nicht bei offener Tuer abschliessen
                    import doorguard
                    doorguard.lock(dev, ttl, why)
                elif act in nuki.CMD:
                    nuki.command(dev, act, ttl)
                continue
            if mode in ("unlatch", "unlock", "lock", "lockngo"):
                if mode == "unlatch":                          # "Öffnen" bei Schalter (Tuerfalle): einschalten
                    BUS.switch(dev, True)
                continue
            if mode in LIGHT_MODES:
                if r and (r["comp"] or "").startswith("fan:"):
                    BUS.fan(dev, mode)                   # Licht am Deckenventilator, nicht der Motor
                    continue
                mode = LIGHT_PLAIN[mode]
            cover = bool(r and (r["comp"] or "").startswith("cover:"))
            if cover and mode.startswith("dim:"):
                continue                                 # Helligkeit nur fuer Lampen/Schalter
            if cover and mode != "toggle" and rolloauto.frost(dev):     # Frostschutz (je Rollo einstellbar)
                errs.append(f"{dev_name(dev)}: Frostschutz – nicht bewegt")
                continue
            if mode.startswith("pos:") and not cover:
                continue                                 # Position nur fuer Rollläden
            if cover:
                if stagger:
                    coverq.submit(dev, lambda d=dev, m=mode: _cover_go(d, m), why)
                else:
                    _cover_go(dev, mode)
                continue
            if mode.startswith("dim:") or (mode == "off" and fade):
                b = 0 if mode == "off" else max(1, min(100, int(mode[4:])))
                if fade:
                    start_fade(dev, b, fade)
                else:
                    BUS.switch(dev, True, b if dimmable(r and r["comp"]) else None)
                continue
            BUS.switch(dev, None if mode == "toggle" else mode == "on")
        except Exception as e:
            errs.append(f"{dev_name(dev)}: {e}")
    return errs


# ======================= Sonnenauf-/untergang =======================
def sun_times(day, lat, lon):
    """Sonnenauf- und -untergang (lokale Zeit) nach NOAA-Naeherung; None bei Polartag/-nacht."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    lr = math.radians(lat)
    c = (math.cos(math.radians(90.833)) / (math.cos(lr) * math.cos(decl)) - math.tan(lr) * math.tan(decl))
    if abs(c) > 1:
        return None, None
    ha = math.degrees(math.acos(c))
    base = datetime(day.year, day.month, day.day, tzinfo=TZ)
    off = base.utcoffset().total_seconds() / 60
    rise = 720 - 4 * (lon + ha) - eqt + off
    sset = 720 - 4 * (lon - ha) - eqt + off
    return base + timedelta(minutes=rise), base + timedelta(minutes=sset)


def sched_time(spec, day):
    """'HH:MM' oder 'sunrise+30' / 'sunset-15' -> datetime an diesem Tag."""
    spec = (spec or "").strip()
    if spec.startswith(("sunrise", "sunset")):
        loc = setting("location", {}) or {}
        if loc.get("lat") in (None, "") or loc.get("lon") in (None, ""):
            return None
        rise, sset = sun_times(day, float(loc["lat"]), float(loc["lon"]))
        base = rise if spec.startswith("sunrise") else sset
        if base is None:
            return None
        rest = spec[7:] if spec.startswith("sunrise") else spec[6:]
        try:
            off = int(rest) if rest else 0
        except ValueError:
            off = 0
        return base + timedelta(minutes=off)
    hh, mm = spec.split(":")
    return datetime(day.year, day.month, day.day, int(hh), int(mm), tzinfo=TZ)


def _schedules():
    now = now_local()
    for s in q("SELECT * FROM schedules WHERE enabled=1 ORDER BY id"):
        if not (s["days"] >> now.weekday()) & 1:
            continue
        try:
            t = sched_time(s["time"], now.date())
        except Exception:
            continue
        key = now.strftime("%Y-%m-%d")
        if t is None or s["last_run"] == key:
            continue
        if t <= now < t + timedelta(minutes=10):
            cond = s["cond"] if "cond" in s.keys() else None
            if cond and not presence_ok(json.loads(cond)):
                continue                                 # Anwesenheit passt (noch) nicht – im Zeitfenster weiter pruefen
            q("UPDATE schedules SET last_run=? WHERE id=?", (key, s["id"]))
            import localrules
            pairs = localrules.cloud_pairs(s["id"], s["target"], s["action"])
            if pairs is None:                            # kein Geraet fuehrt diesen Zeitplan selbst aus
                errs = do_switch(s["target"], s["action"], auto_ttl(), True, f"Zeitplan „{s['name']}“")
            else:                                        # nur die Ziele, die nicht im Geraet laufen
                errs = []
                for d, m in pairs:
                    errs += do_switch(f"dev:{d}", m, auto_ttl(), True, f"Zeitplan „{s['name']}“")
            if errs:
                alert("cloud", "rule", f"Zeitplan „{s['name']}“: " + "; ".join(errs))


# ======================= Regeln =======================
def presence_ok(cond):
    """Bedingung „Nur wenn …“ (Anwesenheit) fuer Regeln und Zeitplaene, siehe anwesenheit.py."""
    try:
        import anwesenheit
        return anwesenheit.cond_ok(cond)
    except Exception as e:
        print("Anwesenheit:", e, flush=True)
        return False


_rule_since = {}       # rule id -> Zeitpunkt, seit dem die Leistungsbedingung erfuellt ist


def _in_window(trig):
    w = trig.get("window") or {}
    now = now_local()
    days = trig.get("days", 127)
    if not (int(days) >> now.weekday()) & 1:
        return False
    f, t = w.get("from"), w.get("to")
    if not f or not t:
        return True
    cur = now.strftime("%H:%M")
    return f <= cur < t if f <= t else (cur >= f or cur < t)


def auto_ttl(trig=None):
    """Gueltigkeit (s) eines Schlossbefehls aus Regel/Zeitplan: Regel-Einstellung „Schlossbefehl gilt“ (lock_ttl),
    sonst nuki.AUTO_TTL."""
    import nuki
    try:
        v = int(float((trig or {}).get("lock_ttl") or 0))
    except (TypeError, ValueError):
        v = 0
    return max(3, min(nuki.PENDING_MAX, v)) if v else nuki.AUTO_TTL


def fire(rule, why=""):
    trig = json.loads(rule["trig"])
    if trig.get("type") != "test":
        import localrules
        if localrules.rule_local(rule["id"]):
            return False                             # laeuft im Geraet (localrules) – Meldung kommt als rules:<id>
    if not rule["enabled"] or not _in_window(trig):
        return False
    if trig.get("presence") and not presence_ok(trig["presence"]):
        print(f"Regel „{rule['name']}“ nicht ausgeführt – Anwesenheit passt nicht", flush=True)
        return False
    q("UPDATE rules SET last_fire=? WHERE id=?", (time.time(), rule["id"]))
    ttl = auto_ttl(trig)
    for step in json.loads(rule["action"] or "[]"):
        delay = float(step.get("delay_s") or 0)
        if delay > 0:
            threading.Timer(delay, _run_step, args=(rule["name"], step, why, ttl)).start()
        else:
            threading.Thread(target=_run_step, args=(rule["name"], step, why, ttl), daemon=True).start()
    return True


def _run_step(name, step, why, ttl=None):
    try:
        if step.get("type") == "switch":
            mode = step.get("mode", "on")
            errs = do_switch(step.get("target"), mode, ttl, True, f"Regel „{name}“")
            if errs:
                alert("cloud", "rule", f"Regel „{name}“: " + "; ".join(errs))
            base = split_mode(mode)[0]
            if (base == "on" or base.startswith("dim:")) and float(step.get("auto_off_s") or 0) > 0 \
                    and not str(step.get("target")).startswith("scene:"):
                threading.Timer(float(step["auto_off_s"]), do_switch, args=(step.get("target"), "off")).start()
        elif step.get("type") == "notify":
            text = (step.get("text") or f"Regel „{name}“ ausgelöst").replace("{why}", why)
            img = None
            if step.get("cam"):                      # Kamerabild anhaengen (Klingel, Einfahrt …)
                try:
                    import cameras
                    img = cameras.snap_cached(step["cam"], 1280, 1.0)
                except Exception as e:
                    print(f"Regel {name}: Kamerabild fehlt: {e}", flush=True)
            alarm = step.get("prio") == "alarm"
            alert("cloud", "rule", text, title=step.get("title") or name, img=img, to=step.get("to") or None,
                  alarm=alarm, prio=5 if alarm else 4 if step.get("prio") == "high" else None)
    except Exception as e:
        print("Regel", name, e, flush=True)


def _rules(dev=None, kind=None):
    rows = q("SELECT * FROM rules WHERE enabled=1")
    out = []
    for r in rows:
        t = json.loads(r["trig"])
        if kind and t.get("type") != kind:
            continue
        if dev and t.get("dev") != dev:
            continue
        out.append((r, t))
    return out


def _power_rules(dev, p):
    now = time.time()
    for r, t in _rules(dev, "power"):
        cond = p > float(t["w"]) if t.get("op", ">") == ">" else p < float(t["w"])
        if cond:
            since = _rule_since.setdefault(r["id"], now)
            if not r["active"] and now - since >= float(t.get("for_s") or 0):
                q("UPDATE rules SET active=1 WHERE id=?", (r["id"],))
                fire(r, f"{dev_name(dev)}: {p:.0f} W")
        else:
            _rule_since.pop(r["id"], None)
            if r["active"]:
                q("UPDATE rules SET active=0 WHERE id=?", (r["id"],))


def on_value(dev, comp, v):
    """Aus shade.sensor: frischer Messwert eines Fuehlers. Regel-Ausloeser type "value":
    {dev, comp (z. B. temperature:0, wind:0), op ">"/"<", v (Schwelle), hyst (Rueckschaltabstand), for_s}.
    Ausgeloest wird beim Ueberschreiten (bzw. Unterschreiten), danach erst wieder, wenn der Wert um hyst auf die
    andere Seite zurueckgegangen ist – ein Wert, der um die Schwelle pendelt, loest nicht dauernd aus."""
    now = time.time()
    for r, t in _rules(dev, "value"):
        if (t.get("comp") or "temperature:0") != comp:
            continue
        try:
            thr, hyst = float(t["v"]), abs(float(t.get("hyst") or 0))
        except (KeyError, TypeError, ValueError):
            continue
        up = t.get("op", ">") != "<"
        cond = v > thr if up else v < thr
        back = (v <= thr - hyst) if up else (v >= thr + hyst)
        if cond:
            since = _rule_since.setdefault(r["id"], now)
            if not r["active"] and now - since >= float(t.get("for_s") or 0):
                q("UPDATE rules SET active=1 WHERE id=?", (r["id"],))
                unit = ""
                try:
                    import shade
                    unit = shade.UNITS.get(comp.split(":")[0], "")
                    lab = shade.comp_label(comp)
                except Exception:
                    lab = comp
                fire(r, f"{dev_name(dev)}: {lab} {v:g} {unit}".replace(".", ",").strip())
        elif back or not r["active"]:
            _rule_since.pop(r["id"], None)
            if r["active"] and back:
                q("UPDATE rules SET active=0 WHERE id=?", (r["id"],))


def new_token():
    return secrets.token_urlsafe(12)


# ======================= Hooks aus bus.py =======================
def on_status(dev, comp, new, old):
    try:
        notify.on_status(dev, comp, new, old)
    except Exception as e:
        print("Benachrichtigung:", e, flush=True)
    try:
        _appliance_step(dev, new)
        fridge.step(dev, new)
        if "apower" in new:
            _power_rules(dev, float(new.get("apower") or 0))
        if "output" in new and old.get("output") is not None and new["output"] != old.get("output"):
            for r, t in _rules(dev, "switch"):
                if t.get("state", "on") == ("on" if new["output"] else "off"):
                    fire(r, f"{dev_name(dev)} {'an' if new['output'] else 'aus'}")
    except Exception as e:
        print("Automatik:", e, flush=True)


# ======================= Bedingungen: Sperre nach Tueroeffnen, Klingel =======================
DOOR_OPEN_EVENTS = ("door_open", "unlocked", "unlatched", "lockngo")
_recent = {}          # (dev, ereignis) -> ts
_wait_ring = {}       # regel-id -> (ts, why)
_spoiled = {}         # regel-id -> ts: Ereignis (z. B. Gesicht) waehrend der Sperre gesehen -> verworfen, bis es neu
                      # gemeldet wird (die Erkennung meldet ein Gesicht erst wieder, wenn es eine Weile weg war)


def door_blocked(t):
    """Sperre: Tuer (Schloss/Kontakt) war in den letzten N Minuten offen oder aufgeschlossen -> Text, sonst ''."""
    b = t.get("block") or {}
    dev = b.get("dev")
    if not dev:
        return ""
    secs = float(b.get("min", 3) or 0) * 60
    now = time.time()
    for ev in DOOR_OPEN_EVENTS:
        ts = _recent.get((dev, ev))
        if ts and now - ts < secs:
            return f"{dev_name(dev)} war vor {int(now - ts)} s {ev}"
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    st = json.loads(r["status"] or "{}") if r else {}
    if st.get("door") == 3 or st.get("contact") is True:
        return f"{dev_name(dev)} ist offen"
    return ""


def _block_end(t):
    """Ende der letzten Sperre (Zeitpunkt), 0 = keine."""
    b = t.get("block") or {}
    if not b.get("dev"):
        return 0
    secs = float(b.get("min", 3) or 0) * 60
    return max([_recent.get((b["dev"], ev), 0) + secs for ev in DOOR_OPEN_EVENTS if _recent.get((b["dev"], ev))] or [0])


def _ring_ok(t, since):
    """Klingel im Zeitfenster – eine Klingel waehrend der Sperre zaehlt nicht (verworfen wie das Gesicht)."""
    n = t.get("need_ring") or {}
    key = ("bell", n.get("bell") or "*")
    ts = _recent.get(key)
    return bool(ts and ts >= max(since, _block_end(t)))


def _try_fire(r, t, why):
    """Ausloeser einer Ereignis-Regel: Sperre pruefen, ggf. auf Klingel warten. Waehrend der Sperre: verwerfen –
    auch eine spaetere Klingel holt das nicht nach (sonst ging die Tuer auf, wenn man laengst drin war)."""
    _spoiled.pop(r["id"], None)                    # neue Meldung = neues Ereignis
    blk = door_blocked(t)
    if blk:
        _spoiled[r["id"]] = time.time()
        _wait_ring.pop(r["id"], None)
        print(f"Regel „{r['name']}“ nicht ausgeführt – Sperre: {blk} (verworfen, wird nicht nachgeholt)", flush=True)
        return False
    n = t.get("need_ring")
    if n:
        win = float(n.get("s") or 30)
        if _ring_ok(t, time.time() - win):
            _wait_ring.pop(r["id"], None)
            if r["last_fire"] and time.time() - float(r["last_fire"]) < win:
                return False                           # schon durch die Klingel ausgefuehrt
            return fire(r, why + " + Klingel")
        _wait_ring[r["id"]] = (time.time(), why)
        print(f"Regel „{r['name']}“ wartet {int(win)} s auf Klingel", flush=True)
        return False
    return fire(r, why)


def seen(dev, ev):
    """Ereignis ist (wieder) sichtbar, ohne Regeln auszuloesen – z. B. ein Gesicht, das noch vor der Tuer steht.
    Die Erkennung meldet ein Gesicht nur einmal je Sperrzeit; fuer „Gesicht + Klingel“ zaehlt aber, ob es beim Klingeln
    gerade zu sehen ist. Ist es waehrend der Tuer-Sperre zu sehen, ist es fuer diese Regel verworfen – eine Klingel
    nach Ablauf der Sperre oeffnet dann nicht mehr (erst eine neue Meldung)."""
    now = time.time()
    _recent[(dev, ev)] = now
    try:
        for r, t in _rules(dev, "event"):
            if t.get("event") != ev or not t.get("block") or r["id"] in _spoiled:
                continue
            blk = door_blocked(t)
            if blk:
                _spoiled[r["id"]] = now
                _wait_ring.pop(r["id"], None)
                print(f"Regel „{r['name']}“: {ev} während der Sperre gesehen ({blk}) – verworfen", flush=True)
    except Exception as e:
        print("Automatik:", e, flush=True)


def _seen_for(t, since):
    ts = _recent.get((t.get("dev"), t.get("event")))
    return bool(ts and ts >= since)


def note_ring(bell_id, name=""):
    """Aus cameras.ring: Klingel gedrueckt -> Regeln mit „Nur wenn geklingelt“, deren Ereignis (z. B. Gesicht)
    im Zeitfenster gesehen wurde, sofort ausfuehren."""
    now = time.time()
    _recent[("bell", bell_id)] = now
    _recent[("bell", "*")] = now
    for r, t in _rules(None, "event"):
        n = t.get("need_ring")
        if not n or (n.get("bell") or "*") not in ("*", bell_id):
            continue
        win = float(n.get("s") or 30)
        if not _seen_for(t, now - win):
            continue
        if r["last_fire"] and now - float(r["last_fire"]) < win:
            continue                                   # in diesem Fenster schon ausgefuehrt
        _wait_ring.pop(r["id"], None)
        if r["id"] in _spoiled:
            print(f"Regel „{r['name']}“ nicht ausgeführt – {t.get('event')} war während der Sperre zu sehen "
                  f"(verworfen)", flush=True)
            continue
        blk = door_blocked(t)
        if blk:
            _spoiled[r["id"]] = now
            print(f"Regel „{r['name']}“ nicht ausgeführt – Sperre: {blk} (verworfen)", flush=True)
            continue
        age = now - _recent[(t.get("dev"), t.get("event"))]
        print(f"Regel „{r['name']}“: Klingel {name or bell_id} + {t.get('event')} (vor {age:.0f} s gesehen) – ausführen",
              flush=True)
        fire(r, f"{dev_name(t.get('dev'))}: {t.get('event')} + Klingel {name}".strip())


def on_event(dev, comp, ev):
    _recent[(dev, ev)] = time.time()
    if comp.startswith("face:") and ev not in ("known", "unknown"):
        try:
            import anwesenheit
            anwesenheit.on_face(ev, dev)                # bekanntes Gesicht: Person kommt nach Hause
        except Exception as e:
            print("Anwesenheit:", e, flush=True)
    try:
        import anwesenheit
        anwesenheit.on_event(dev, comp, ev)             # Tastendruck = Betaetigung von Hand (Haus-Abwesenheit)
    except Exception as e:
        print("Anwesenheit:", e, flush=True)
    try:
        notify.on_event(dev, comp, ev)
    except Exception as e:
        print("Benachrichtigung:", e, flush=True)
    try:
        for r, t in _rules(dev, "event"):
            # "single_push", "input.single_push" oder mit Komponente "rf:3.button" (RF Bridge: Code Nr. 3)
            if t.get("event") in (ev, f"{comp.split(':')[0]}.{ev}", f"{comp}.{ev}") and (not t.get("comp") or t["comp"] == comp):
                _try_fire(r, t, f"{dev_name(dev)}: {ev}")
    except Exception as e:
        print("Automatik:", e, flush=True)


def on_smoke(dev, state, why):
    """Aus smoke.py: Rauchmelder meldet Rauch (state alarm), Ende (clear) oder Probealarm (test).
    Regel-Ausloeser type "smoke": dev leer = jeder Rauchmelder, state wie oben (Standard alarm)."""
    _recent[(dev, "smoke_" + state)] = time.time()
    try:
        for r, t in _rules(None, "smoke"):
            if t.get("dev") and t["dev"] != dev:
                continue
            if (t.get("state") or "alarm") != state:
                continue
            fire(r, why)
    except Exception as e:
        print("Automatik:", e, flush=True)


def went_offline(dev):
    """Aus bus.seen: Geraet ist gerade offline gegangen (Last Will oder Watchdog). Der letzte Stand bleibt in der
    Datenbank, aber nichts soll mit ihm weiterrechnen: Leistungsregeln mit „seit N min ueber/unter X W“ beginnen
    nach dem Wiederkommen neu (die Zeit offline zaehlt nicht mit), die Fertig-Erkennung rechnet die Leistung nicht
    ueber die Luecke hoch, und beim Kuehlgeraet endet der offene Kompressorlauf hier (sonst „Dauerlauf“ bzw.
    „kein Kuehlen“ gleich nach dem Wiederkommen, gerechnet ab der Zeit vor dem Ausfall)."""
    try:
        for r, _t in _rules(dev, "power") + _rules(dev, "value"):
            _rule_since.pop(r["id"], None)
        m = _ap_mem.get(dev)
        if m:
            m["last_ts"] = None
            m["was_on"] = False
            m.pop("step_ts", None)
        fridge.went_offline(dev)
    except Exception as e:
        print("Automatik:", e, flush=True)


def on_online(dev, online):
    try:
        for r, t in _rules(dev, "online" if online else "offline"):
            fire(r, f"{dev_name(dev)} {'online' if online else 'offline'}")
    except Exception as e:
        print("Automatik:", e, flush=True)


_APPL_WHY = {"finished": "fertig", "started": "gestartet"}   # Text für {why} in Nachrichten


def on_appliance(dev, what, label):
    for r, t in _rules(dev, what):
        fire(r, f"{label} {_APPL_WHY.get(what, what)}")


def fire_webhook(token):
    r = q("SELECT * FROM rules WHERE token=?", (token,), one=True)
    if not r or json.loads(r["trig"]).get("type") != "webhook":
        return None
    return fire(r, "URL-Aufruf")


# ======================= Konfig-Sicherung =======================
def backup_device(dev):
    info = q("SELECT model, ver FROM devices WHERE id=?", (dev,), one=True)
    cfg = BUS.rpc(dev, "Shelly.GetConfig", timeout=8)
    try:
        hooks = (BUS.rpc(dev, "Webhook.List", timeout=6) or {}).get("hooks", [])
    except Exception:
        hooks = []
    data = {"config": cfg, "hooks": hooks}
    try:                                           # Zeitplaene auf dem Geraet (Shelly Gen2+; Pagurus OS hat keine)
        data["schedules"] = (BUS.rpc(dev, "Schedule.List", timeout=6) or {}).get("jobs", [])
    except Exception:
        pass
    bid = qid("INSERT INTO backups(dev, ts, model, ver, data) VALUES(?,?,?,?,?)",
              (dev, time.time(), info["model"] if info else None, info["ver"] if info else None,
               json.dumps(data)))
    old = q("SELECT id FROM backups WHERE dev=? ORDER BY ts DESC LIMIT -1 OFFSET 10", (dev,))
    for o in old:
        q("DELETE FROM backups WHERE id=?", (o["id"],))
    return bid


SKIP_KEYS = {"id"}


def _clean(c):
    return {k: v for k, v in (c or {}).items() if k not in SKIP_KEYS}


def restore_backup(bid, dev, with_hooks=True):
    """Spielt Name, Schalter-/Licht-/Eingangs-Einstellungen und Aktionen zurueck (kein WLAN/MQTT)."""
    b = q("SELECT * FROM backups WHERE id=?", (bid,), one=True)
    if not b:
        raise ValueError("Sicherung nicht gefunden")
    data = json.loads(b["data"])
    cfg = data.get("config") or {}
    log = []

    def step(label, method, params):
        try:
            BUS.rpc(dev, method, params, timeout=8)
            log.append({"step": label, "ok": True})
        except Exception as e:
            log.append({"step": label, "ok": False, "error": str(e)})

    sysc = cfg.get("sys") or {}
    sc = {}
    if (sysc.get("device") or {}).get("name"):
        sc["device"] = {"name": sysc["device"]["name"]}
    for k in ("location", "sntp", "ui"):
        if sysc.get(k):
            sc[k] = {kk: vv for kk, vv in sysc[k].items() if kk in ("tz", "server", "led")}
    if sc:
        step("System (Name, Zeit, LED)", "Sys.SetConfig", {"config": sc})
    for key, c in cfg.items():
        kind, _, cid = key.partition(":")
        m = {"switch": "Switch", "cct": "CCT", "rgbw": "RGBW", "light": "Light", "cover": "Cover", "input": "Input"}.get(kind)
        if m and cid.isdigit():
            step(f"{key}", f"{m}.SetConfig", {"id": int(cid), "config": _clean(c)})
    if with_hooks and data.get("hooks") is not None:
        step("Aktionen löschen", "Webhook.DeleteAll", {})
        for h in data["hooks"]:
            step(f"Aktion {h.get('name') or h.get('event')}", "Webhook.Create", _clean(h))
    return log


def _auto_backups():
    for d in q("SELECT id FROM devices WHERE online=1 AND hidden=0 AND id NOT LIKE '%~%' "
               "AND COALESCE(comp,'')!='sensor:0' AND COALESCE(comp,'') NOT LIKE 'smoke:%' AND id NOT LIKE 'fritz-%' AND id NOT LIKE 'elevate-%' AND id NOT LIKE 'victron-%' AND id NOT LIKE 'wiz-%' AND id NOT LIKE 'denon-%' AND id NOT LIKE 'zb-%'"):
        last = q("SELECT MAX(ts) AS t FROM backups WHERE dev=?", (d["id"],), one=True)
        if last and last["t"] and time.time() - last["t"] < 20 * 3600:
            continue
        try:
            backup_device(d["id"])
        except Exception as e:
            print("Sicherung", d["id"], e, flush=True)


# ======================= Firmware =======================
FW = {"pagurus": None, "checked": 0, "gen2": {}}


def fw_check(force=False):
    if force or time.time() - FW["checked"] > 6 * 3600:
        try:
            FW["pagurus"] = json.loads(updsrc.fetch("update.json", 15, json.loads)).get("version")
        except Exception as e:
            print("Firmware-Pruefung:", e, flush=True)
        FW["checked"] = time.time()
    return FW["pagurus"]


def ver_tuple(v):
    try:
        return tuple(int(x) for x in str(v).split("-")[0].split(".") if x.isdigit())
    except Exception:
        return ()


# ======================= Hintergrund =======================
def loop():
    import doorcatch
    import doorguard
    last_backup_day = None
    doorcatch.on_start(BUS)          # verpasste Tuer-Zeitplaene (Update/Neustart) nachholen, vor dem ersten Durchlauf
    while True:
        try:
            prev = doorcatch.alive()
            if time.time() - prev > doorcatch.GAP:      # Automatik stand (Rechner pausiert o. ae.)
                doorcatch.run(prev, "Pause der Cloud")
            _schedules()
            doorguard.tick()                            # Abschliessen, das auf die offene Tuer wartet
            _reminders()
            fridge.checks()
            now = now_local()
            if now.hour == 3 and last_backup_day != now.date():
                last_backup_day = now.date()
                threading.Thread(target=_auto_backups, daemon=True).start()
                threading.Thread(target=fw_check, daemon=True).start()
        except Exception as e:
            print("Automatik:", e, flush=True)
        time.sleep(15)


def start(bus):
    global BUS
    BUS = bus
    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=fw_check, daemon=True).start()
