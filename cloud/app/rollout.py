# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Gestaffelte Firmware-Updates fuer Pagurus OS mit Gesundheitspruefung und Zurueckrollen (Cloud 1.60.0).

Ring 1: die gewaehlten Testgeraete bekommen eine neue Version zuerst. Erst wenn alle die Pruefung bestehen und die
Wartezeit um ist, folgen die uebrigen Pagurus-Geraete (Ring 2) in kleinen Gruppen. Pruefung je Geraet:
  1. meldet sich innerhalb von UPDATE_S mit der neuen Version zurueck,
  2. bleibt online, die Probezeit der Firmware ist bestanden (Sys.GetStatus probe.state = ok, ab OS 1.35.0),
  3. hat dieselben Komponenten und Messwerte wie vor dem Update (Shelly.GetStatus: Schalter, Eingaenge, Fuehler …).
Faellt ein Geraet durch, rollt die Cloud es zurueck (Pagurus.Rollback) und haelt die Verteilung an. Rollt die
Firmware selbst zurueck (Absturz, kein WLAN/MQTT in der Probezeit), sieht die Cloud die alte Version und haelt an.
"""
import json
import threading
import time

import engine
from core import alert, dev_name, q, set_setting, setting

BUS = None
LOCK = threading.RLock()
TICK_S = 20
UPDATE_S = 15 * 60          # so lange darf Laden + Neustart dauern (1-MB-Geraete: zwei Schritte ueber den Loader)
OFFLINE_S = 5 * 60          # in der Probezeit laenger offline = durchgefallen
ROLLBACK_S = 15 * 60        # so lange auf die alte Version nach dem Zurueckrollen warten
PROBE_EXTRA_S = 15 * 60     # Probezeit der Firmware darf so viel laenger laufen als probe_min
RECHECK_S = 120             # Messwerte fehlen: einmal nachpruefen, bevor es als Fehler gilt
DEFAULTS = {"test": [], "exclude": [], "wait_h": 6, "batch": 5, "probe_min": 15, "auto": False, "auto_rollback": True}
ACTIVE = ("update", "probe", "rollback")
BAD = ("failed", "rolled_back", "offline")
RUNNING = ("ring1", "wait", "ring2")
LABEL = {"wait": "wartet", "update": "wird aktualisiert", "probe": "in Probezeit", "ok": "OK", "error": "Update fehlgeschlagen",
         "failed": "Prüfung nicht bestanden", "rollback": "wird zurückgerollt", "rolled_back": "zurückgerollt",
         "offline": "offline", "skipped": "übersprungen"}
SKIP_COMPS = ("sys", "wifi", "mqtt", "cloud", "ws", "ble", "eth", "ui", "matter", "alexa", "knx", "modbus", "bthome",
              "plugs_ui", "ht_ui", "fallback")
SKIP_KEYS = {"id", "source", "timer_started_at", "timer_duration", "minute_ts", "by_minute", "uptime", "unixtime",
             "last_seen", "ts", "restart_required"}


def start(bus):
    global BUS
    BUS = bus
    threading.Thread(target=_loop, daemon=True).start()


def cfg():
    c = dict(DEFAULTS)
    c.update(setting("rollout_cfg") or {})
    return c


def set_cfg(d):
    c = cfg()
    for k in ("test", "exclude"):
        if k in d:
            c[k] = [str(x) for x in d[k] or [] if x]
    for k, lo, hi in (("wait_h", 0, 24 * 14), ("batch", 1, 50), ("probe_min", 12, 24 * 60)):
        if k in d:
            c[k] = max(lo, min(hi, float(d[k]) if k == "wait_h" else int(d[k])))
    for k in ("auto", "auto_rollback"):
        if k in d:
            c[k] = bool(d[k])
    set_setting("rollout_cfg", c)
    return c


def state():
    return setting("rollout")


def _save(r):
    set_setting("rollout", r)


def _vt(v):
    return engine.ver_tuple(v)


def _row(dev):
    return q("SELECT * FROM devices WHERE id=?", (dev,), one=True)


def is_pagurus(r):
    try:
        info = json.loads(r["info"] or "{}")
    except Exception:
        info = {}
    return str(info.get("fw_id", "")).startswith(("hermit", "pagurus")) or \
        str(info.get("fw_id", "")).endswith("-pagurus") or \
        str(r["model"] or "").upper().startswith(("HERMIT", "PAGURUS"))


def candidates(target):
    """Pagurus-Geraete (ohne Kanaele), die aelter als target sind."""
    out = []
    for r in q("SELECT * FROM devices WHERE hidden=0 AND id NOT LIKE '%~%'"):
        if is_pagurus(r) and r["ver"] and _vt(r["ver"]) < _vt(target):
            out.append(r)
    return out


# ======================= Pruefung =======================
def signature(st):
    """Komponenten und ihre Messwerte/Zustaende (Zahl/Ja-Nein) aus Shelly.GetStatus – Vergleich vorher/nachher."""
    out, errs = {}, []
    for comp, v in (st or {}).items():
        if not isinstance(v, dict) or comp.split(":")[0] in SKIP_COMPS:
            continue
        keys = []
        for k, x in v.items():
            if k in SKIP_KEYS:
                continue
            if isinstance(x, (bool, int, float)) and x is not None:
                keys.append(k)
            elif isinstance(x, dict):
                keys += [f"{k}.{k2}" for k2, y in x.items() if k2 not in SKIP_KEYS and isinstance(y, (bool, int, float))]
        out[comp] = sorted(keys)
        if v.get("errors"):
            errs.append(comp)
    return {"comps": out, "errs": errs}


def compare(before, st):
    """Liste der Abweichungen (leer = gesund)."""
    probs = []
    for comp, keys in (before or {}).get("comps", {}).items():
        v = (st or {}).get(comp)
        if not isinstance(v, dict):
            probs.append(f"{comp} fehlt")
            continue
        miss = []
        for k in keys:
            a, _, b = k.partition(".")
            x = v.get(a)
            if b:
                x = x.get(b) if isinstance(x, dict) else None
            if not isinstance(x, (bool, int, float)):
                miss.append(k)
        if miss:
            probs.append(f"{comp}: {', '.join(miss)} fehlt")
        if v.get("errors") and comp not in (before or {}).get("errs", []):
            probs.append(f"{comp}: {', '.join(map(str, v['errors']))}")
    return probs


def _rpc(dev, method, params=None, timeout=10):
    return BUS.rpc(dev, method, params, timeout)


def _sys(dev):
    try:
        return _rpc(dev, "Sys.GetStatus") or {}
    except Exception:
        return None


# ======================= Ablauf =======================
def _set(d, st, msg=None):
    d["st"] = st
    d["t"] = time.time()
    if msg is not None:
        d["msg"] = msg
    d.pop("retry", None)


def _start_update(dev, d):
    r = _row(dev)
    if not r or not r["online"]:
        _set(d, "skipped", "offline")
        return
    d["from"] = r["ver"]
    try:
        d["snap"] = signature(_rpc(dev, "Shelly.GetStatus"))
    except Exception as e:
        _set(d, "error", f"Status vorher: {e}")
        return
    s = _sys(dev) or {}
    d["up0"] = s.get("uptime")
    try:
        _rpc(dev, "Shelly.Update", {"stage": "stable"})
        _set(d, "update", "")
    except Exception as e:
        _set(d, "error", str(e))


def rollback_device(dev, version=None):
    """Pagurus.Rollback senden. version leer: vorige Version laut Geraet, sonst letzte bekannte (ver_prev)."""
    r = _row(dev)
    if not r:
        raise RuntimeError("Unbekanntes Gerät")
    s = _sys(dev)
    if s is None:
        raise RuntimeError(f"{dev_name(dev)} antwortet nicht")
    p = s.get("probe")
    if not isinstance(p, dict):
        raise RuntimeError(f"{dev_name(dev)}: Firmware kann nicht zurückrollen (ab Pagurus OS 1.35.0)")
    params = {}
    if version:
        if not (p.get("from") == version or (not p.get("from") and p.get("slot_ok") and p.get("state") == "probe")):
            params["version"] = version
    elif p.get("state") == "rolled_back" or not (p.get("from") or p.get("slot_ok")):
        prev = r["ver_prev"] if "ver_prev" in r.keys() else None
        if not prev or prev == r["ver"]:
            raise RuntimeError(f"{dev_name(dev)}: vorige Version unbekannt")
        params["version"] = prev
    _rpc(dev, "Pagurus.Rollback", params)
    return params.get("version") or p.get("from") or "vorige Version"


def _fail(r, dev, d, why, c):
    """Pruefung nicht bestanden: zurueckrollen (falls eingeschaltet) und Verteilung anhalten."""
    name = dev_name(dev)
    if c["auto_rollback"] and d.get("from"):
        try:
            rollback_device(dev, d["from"])
            _set(d, "rollback", why)
            _pause(r, f"{name}: {why} – wird auf {d['from']} zurückgerollt")
            return
        except Exception as e:
            why = f"{why}; Zurückrollen nicht möglich: {e}"
    _set(d, "failed", why)
    _pause(r, f"{name}: {why}")


def _pause(r, msg):
    if r.get("state") in RUNNING:
        r["resume"] = r["state"]
        r["state"] = "paused"
        r["msg"] = msg
        alert("cloud", "rollout", f"Firmware {r['ver']} angehalten – {msg}", title="Firmware-Verteilung angehalten", prio=4)


def _step_dev(r, dev, d, c):
    now = time.time()
    row = _row(dev)
    if not row:
        _set(d, "skipped", "gelöscht")
        return
    target, ver = r["ver"], row["ver"]
    age = now - d.get("t", now)
    if d["st"] == "update":
        if ver and _vt(ver) >= _vt(target):
            _set(d, "probe", "")
            return
        if age < UPDATE_S:
            return
        if not row["online"]:
            _set(d, "offline", "nach dem Update nicht zurückgekommen")
            _pause(r, f"{dev_name(dev)}: nach dem Update nicht zurückgekommen")
            return
        s = _sys(dev) or {}
        up0, up = d.get("up0"), s.get("uptime")
        p = s.get("probe") if isinstance(s.get("probe"), dict) else {}
        if p.get("state") == "rolled_back" and p.get("from") == target or \
                (isinstance(up, (int, float)) and isinstance(up0, (int, float)) and up < age):
            why = p.get("reason") or "neu gestartet, wieder alte Version (Absturz in der Probezeit?)"
            _set(d, "rolled_back", f"Gerät hat selbst zurückgerollt: {why}")
            _pause(r, f"{dev_name(dev)}: {d['msg']}")
        else:
            msg = s.get("upd_error")
            if not msg:
                try:
                    msg = ((_rpc(dev, "Sys.GetConfig") or {}).get("updates") or {}).get("last_error")
                except Exception:
                    pass
            _set(d, "error", msg or "Version unverändert")
            if d.get("ring") == 1:
                _pause(r, f"{dev_name(dev)}: Update fehlgeschlagen ({d['msg']})")
        return
    if d["st"] == "probe":
        if ver and d.get("from") and _vt(ver) <= _vt(d["from"]):
            s = _sys(dev) or {}
            p = s.get("probe") if isinstance(s.get("probe"), dict) else {}
            _set(d, "rolled_back", f"Gerät hat selbst zurückgerollt: {p.get('reason') or 'Probezeit nicht bestanden'}")
            _pause(r, f"{dev_name(dev)}: {d['msg']}")
            return
        if not row["online"]:
            if row["off_since"] and now - row["off_since"] > OFFLINE_S:
                _fail(r, dev, d, "in der Probezeit offline", c)
            return
        if age < c["probe_min"] * 60 or (d.get("retry") and now - d["retry"] < RECHECK_S):
            return
        s = _sys(dev)
        if s is None:
            return
        p = s.get("probe") if isinstance(s.get("probe"), dict) else {}
        ps = p.get("state")
        if ps in ("probe", "rollback") or p.get("rolling_back"):
            if age > c["probe_min"] * 60 + PROBE_EXTRA_S:
                _fail(r, dev, d, "Probezeit der Firmware endet nicht", c)
            return
        if ps in ("rolled_back", "failed"):
            _fail(r, dev, d, f"Firmware meldet {ps}: {p.get('reason') or p.get('error') or ''}".strip(), c)
            return
        try:
            probs = compare(d.get("snap"), _rpc(dev, "Shelly.GetStatus"))
        except Exception as e:
            probs = [f"Status nicht lesbar: {e}"]
        if probs and not d.get("retry"):
            d["retry"] = now
            d["msg"] = "; ".join(probs) + " – wird nachgeprüft"
            return
        if probs:
            _fail(r, dev, d, "; ".join(probs), c)
        else:
            _set(d, "ok", "")
        return
    if d["st"] == "rollback":
        if ver and d.get("from") and _vt(ver) <= _vt(d["from"]):
            _set(d, "rolled_back", d.get("msg", ""))
        elif age > ROLLBACK_S:
            _set(d, "failed", (d.get("msg", "") + "; Zurückrollen nicht bestätigt").strip("; "))


def _watch_ring1(r):
    """Wartezeit: Testgeraete weiter beobachten (zurueckgerollt, lange offline)."""
    for dev, d in r["devs"].items():
        if d.get("ring") != 1 or d["st"] != "ok":
            continue
        row = _row(dev)
        if not row:
            continue
        if row["ver"] and _vt(row["ver"]) < _vt(r["ver"]):
            _set(d, "rolled_back", f"in der Wartezeit wieder {row['ver']}")
            _pause(r, f"{dev_name(dev)}: {d['msg']}")
            return
        if not row["online"] and row["off_since"] and time.time() - row["off_since"] > 30 * 60:
            _set(d, "offline", "in der Wartezeit offline")
            _pause(r, f"{dev_name(dev)}: in der Wartezeit länger als 30 min offline")
            return


def _step(r, c):
    for dev, d in r["devs"].items():
        if d["st"] in ACTIVE:
            try:
                _step_dev(r, dev, d, c)
            except Exception as e:
                print("Verteilung", dev, e, flush=True)
    st = r["state"]
    if st not in RUNNING:
        return
    devs = r["devs"]
    if st == "ring1":
        ring = [d for d in devs.values() if d.get("ring") == 1]
        if any(d["st"] in ACTIVE + ("wait",) for d in ring):
            for dev, d in devs.items():
                if d.get("ring") == 1 and d["st"] == "wait":
                    _start_update(dev, d)
            return
        bad = [d for d in ring if d["st"] in BAD + ("error",) and not d.get("ack")]
        if bad:
            _pause(r, "Testgerät nicht bestanden")
            return
        if not any(d["st"] == "ok" or d.get("ack") for d in ring):
            _pause(r, "Kein Testgerät erreichbar")
            return
        r["state"], r["ring1_done"] = "wait", time.time()
        r["msg"] = ""
        alert("cloud", "rollout", f"Firmware {r['ver']}: Testgeräte bestanden, Rest folgt in {c['wait_h']:g} h",
              title="Firmware-Verteilung", push=False)
        return
    if st == "wait":
        _watch_ring1(r)
        if r["state"] != "wait" or time.time() < r.get("ring1_done", 0) + c["wait_h"] * 3600:
            return
        _begin_ring2(r, c)
        return
    if st == "ring2":
        if any(d["st"] in ACTIVE for d in devs.values()):
            return
        queued = [dev for dev, d in devs.items() if d["st"] == "wait"]
        if not queued:
            ok = sum(1 for d in devs.values() if d["st"] == "ok")
            err = sum(1 for d in devs.values() if d["st"] in BAD + ("error",))
            skip = sum(1 for d in devs.values() if d["st"] == "skipped")
            r["state"], r["done"] = "done", time.time()
            r["msg"] = f"{ok} aktualisiert" + (f", {err} mit Fehler" if err else "") + (f", {skip} übersprungen" if skip else "")
            alert("cloud", "rollout", f"Firmware {r['ver']} verteilt: {r['msg']}", title="Firmware-Verteilung fertig",
                  push=bool(err))
            _archive(r)
            return
        for dev in queued[:max(1, int(c["batch"]))]:
            _start_update(dev, devs[dev])


def _begin_ring2(r, c):
    excl = set(c["exclude"])
    for row in candidates(r["ver"]):
        dev = row["id"]
        if dev in r["devs"] or dev in excl:
            continue
        r["devs"][dev] = {"ring": 2, "st": "wait", "from": row["ver"], "t": time.time(), "msg": ""}
    r["state"], r["msg"] = "ring2", ""


def _archive(r):
    h = setting("rollout_hist") or []
    h.insert(0, {"ver": r["ver"], "state": r["state"], "started": r.get("started"), "done": time.time(),
                 "msg": r.get("msg", ""),
                 "devs": {k: {x: v.get(x) for x in ("ring", "st", "from", "msg")} for k, v in r["devs"].items()}})
    set_setting("rollout_hist", h[:10])


# ======================= Steuerung (API) =======================
def begin(ver=None, skip_test=False):
    """Neue Verteilung starten (Version: neueste laut update.json)."""
    c = cfg()
    with LOCK:
        r = state()
        if r and r.get("state") in RUNNING + ("paused",):
            raise ValueError(f"Verteilung von {r['ver']} läuft noch – erst beenden")
        target = ver or engine.fw_check()
        if not target:
            raise ValueError("Neueste Version unbekannt – erst „Prüfen“")
        excl = set(c["exclude"])
        test = [t for t in c["test"] if t not in excl]
        if not test and not skip_test:
            raise ValueError("Erst Testgeräte wählen")
        r = {"ver": target, "state": "ring1", "started": time.time(), "msg": "", "devs": {}}
        for dev in test:
            row = _row(dev)
            if not row:
                continue
            if row["ver"] and _vt(row["ver"]) >= _vt(target):
                r["devs"][dev] = {"ring": 1, "st": "ok", "from": row["ver"], "t": time.time(), "msg": "schon aktuell"}
            else:
                r["devs"][dev] = {"ring": 1, "st": "wait", "from": row["ver"], "t": time.time(), "msg": ""}
        if skip_test or not r["devs"]:
            _begin_ring2(r, c)
        _save(r)
        _step(r, c)
        _save(r)
        return r


def control(action):
    c = cfg()
    with LOCK:
        r = state()
        if not r:
            raise ValueError("Keine Verteilung")
        if action == "pause" and r["state"] in RUNNING:
            r["resume"], r["state"], r["msg"] = r["state"], "paused", "von Hand angehalten"
        elif action == "resume" and r["state"] == "paused":
            # Weiter trotz Fehler: durchgefallene Geraete bleiben, wie sie sind (kein neuer Versuch)
            r["state"], r["msg"] = r.get("resume") or "ring1", ""
            for d in r["devs"].values():
                if d["st"] in BAD + ("error",):
                    d["ack"] = True
        elif action == "retry" and r["state"] in RUNNING + ("paused",):
            # Fehlgeschlagene Geraete erneut aktualisieren (z. B. nach einer Korrektur)
            n = 0
            for d in r["devs"].values():
                if d["st"] in BAD + ("error", "skipped"):
                    _set(d, "wait", "")
                    d.pop("ack", None)
                    n += 1
            if not n:
                raise ValueError("Nichts zu wiederholen")
            if r["state"] == "paused":
                r["state"] = r.get("resume") or "ring1"
            if r["state"] == "wait" and any(d.get("ring") == 1 and d["st"] == "wait" for d in r["devs"].values()):
                r["state"] = "ring1"
            r["msg"] = ""
        elif action == "next" and r["state"] == "wait":
            _begin_ring2(r, c)
        elif action == "stop" and r["state"] in RUNNING + ("paused",):
            r["state"], r["msg"] = "stopped", "beendet"
            _archive(r)
        else:
            raise ValueError("Nicht möglich")
        _save(r)
        return r


def view():
    """Fuer /api/firmware: Einstellungen, laufende Verteilung (ohne Schnappschuesse), Verlauf."""
    r = state()
    cur = None
    if r:
        cur = {k: v for k, v in r.items() if k != "devs"}
        cur["devs"] = [{"id": k, "name": dev_name(k), "ring": d.get("ring"), "st": d["st"],
                        "label": LABEL.get(d["st"], d["st"]), "from": d.get("from"), "msg": d.get("msg", ""),
                        "t": d.get("t")} for k, d in r["devs"].items()]
        cur["devs"].sort(key=lambda x: (x["ring"] or 9, x["name"].lower()))
        if r["state"] == "wait":
            cur["next_at"] = r.get("ring1_done", 0) + cfg()["wait_h"] * 3600
    hist = [{k: v for k, v in h.items() if k != "devs"} for h in (setting("rollout_hist") or [])]
    return {"cfg": cfg(), "cur": cur, "hist": hist}


def _auto(c):
    """Neue Version erschienen und automatisch verteilen eingeschaltet: Verteilung starten."""
    if not c["auto"] or not c["test"]:
        return
    latest = engine.fw_check()
    if not latest:
        return
    r = state()
    if r and (r.get("state") in RUNNING + ("paused",) or _vt(r.get("ver")) >= _vt(latest)):
        return
    if not candidates(latest):
        return
    try:
        begin(latest)
        alert("cloud", "rollout", f"Firmware {latest}: Verteilung gestartet (erst Testgeräte)", title="Firmware-Verteilung",
              push=False)
    except Exception as e:
        print("Verteilung automatisch:", e, flush=True)


def _loop():
    time.sleep(30)
    while True:
        try:
            c = cfg()
            _auto(c)
            with LOCK:
                r = state()
                if r and (r["state"] in RUNNING or any(d["st"] in ACTIVE for d in r["devs"].values())):
                    _step(r, c)
                    _save(r)
        except Exception as e:
            print("Verteilung:", e, flush=True)
        time.sleep(TICK_S)
