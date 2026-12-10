# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus Cloud
"""Gestaffelte Firmware-Updates fuer Pagurus OS mit Rueckweg (ab Cloud 1.67.0).

Ringe je Geraet: 1 = Testgeraete, 2 = Normal (Standard), 3 = Zuletzt (wichtige Geraete), 0 = nie automatisch.
Ablauf: Steht in update.json eine neue Version, bekommt Ring 1 sie (im Zeitfenster, hoechstens N Geraete zugleich).
Ab Pagurus OS 1.35.0 laeuft jede neue Firmware auf Probe und geht selbst zurueck, wenn sie nicht gesund wird
(Absturz, kein WLAN/MQTT). Hier wird beobachtet: kommt das Geraet mit der neuen Version wieder und bestaetigt sie,
und hat es dieselben Komponenten und Messwerte wie vorher (Shelly.GetStatus, einmal nachgeprueft), ist es gut.
Geht es zurueck, kommt es nicht wieder oder startet es danach mehrmals neu, haelt der Rollout an
(Meldung „Updates“) – auf Wunsch rollt die Cloud das Geraet dann selbst zurueck (Pagurus.Rollback). Nach der
Wartezeit ohne Probleme ist der naechste Ring dran.

Solange die Staffelung an ist, installieren die Geraete nicht mehr selbst (updates.mode bzw. update.mode = check).
"""
import json
import threading
import time

import engine
import fwmirror
from core import alert, dev_name, now_local, q, set_setting, setting

DEFAULTS = {"enabled": False, "soak_h": [24, 24], "window": [2, 5], "parallel": 3, "auto_rb": True}
RINGS = {1: "Testgeräte", 2: "Normal", 3: "Zuletzt", 0: "Nie automatisch"}
WHY = {"crash": "Absturz in der Probezeit", "timeout": "nicht gesund geworden (WLAN/MQTT)", "boot": "Neustart in der Probezeit",
       "manual": "von Hand", "cloud": "von der Cloud (mehrere Neustarts)",
       "check": "von der Cloud (Prüfung nach dem Update)"}
# Vergleich vorher/nachher: diese Komponenten/Felder zaehlen nicht (Verbindungen, Zeitstempel, Zaehler)
SKIP_COMPS = ("sys", "wifi", "mqtt", "cloud", "ws", "ble", "eth", "ui", "matter", "alexa", "knx", "modbus", "bthome",
              "plugs_ui", "ht_ui", "fallback")
SKIP_KEYS = {"id", "source", "timer_started_at", "timer_duration", "minute_ts", "by_minute", "uptime", "unixtime",
             "last_seen", "ts", "restart_required"}
RECHECK_S = 180

BUS = None
SYS = {}                      # dev -> {"rollback": {...}, "uptime": s, "ts": Empfang, "boots": [Zeitpunkte]}
_lock = threading.RLock()
_tick_lock = threading.RLock()  # Ablauf und Bedienung nicht gleichzeitig (sonst doppelte Updates/verlorene Aenderungen)
_mode_done = {}               # dev -> Zeitpunkt, an dem updates.mode geprueft wurde


# ======================= Einstellungen / Zustand =======================
def cfg():
    c = dict(DEFAULTS)
    c.update(setting("rollout") or {})
    return c


def save_cfg(d):
    c = cfg()
    if "enabled" in d:
        c["enabled"] = bool(d["enabled"])
    if "soak_h" in d:
        c["soak_h"] = [max(0, min(24 * 14, int(x))) for x in (list(d["soak_h"]) + list(c["soak_h"]))[:2]]
    if "window" in d:
        w = [int(x) % 24 for x in list(d["window"])[:2]]
        if len(w) == 2:
            c["window"] = w
    if "parallel" in d:
        c["parallel"] = max(1, min(20, int(d["parallel"])))
    if "auto_rb" in d:
        c["auto_rb"] = bool(d["auto_rb"])
    set_setting("rollout", c)
    if c["enabled"]:
        _mode_done.clear()        # alle Geraete auf "nur pruefen" stellen
    return c


def state():
    return setting("rollout_state") or {}


def save_state(st):
    set_setting("rollout_state", st)


def rings():
    return {k: int(v) for k, v in (setting("fw_rings") or {}).items()}


def ring_of(dev, rs=None):
    return (rs if rs is not None else rings()).get(dev, 2)


def set_ring(dev, ring):
    ring = int(ring)
    if ring not in RINGS:
        raise ValueError("Ring 0–3")
    rs = setting("fw_rings") or {}
    if ring == 2:
        rs.pop(dev, None)
    else:
        rs[dev] = ring
    set_setting("fw_rings", rs)


def vt(v):
    return engine.ver_tuple(v)


def is_pagurus(r):
    info = json.loads(r["info"] or "{}")
    return str(info.get("fw_id", "")).startswith(("hermit", "pagurus")) or \
        str(info.get("fw_id", "")).endswith("-pagurus") or str(r["model"] or "").upper().startswith(("HERMIT", "PAGURUS"))


def pagurus_devices():
    return [r for r in q("SELECT * FROM devices WHERE hidden=0 AND id NOT LIKE '%~%'") if is_pagurus(r)]


def is_esp32(r):
    return str(json.loads(r["info"] or "{}").get("fw_id", "")).endswith("-pagurus")


# ======================= Meldungen der Geraete =======================
def on_sys(dev, d, live=True):
    """status/sys eines Geraets: Rueckweg-Stand merken, Neustarts zaehlen (Laufzeit springt zurueck)."""
    if not isinstance(d, dict):
        return
    now = time.time()
    with _lock:
        s = SYS.setdefault(dev, {"boots": []})
        up = d.get("uptime")
        if isinstance(up, (int, float)):
            if live and s.get("uptime") is not None and s.get("ts"):
                expect = s["uptime"] + (now - s["ts"])
                if up + 30 < expect and up < 3600:
                    s["boots"] = (s["boots"] + [now - up])[-10:]
            s["uptime"], s["ts"] = up, now
        if isinstance(d.get("rollback"), dict):
            s["rollback"] = d["rollback"]


def sys_of(dev):
    with _lock:
        return dict(SYS.get(dev) or {})


def uptime_now(dev):
    s = sys_of(dev)
    if s.get("uptime") is None:
        return None
    return s["uptime"] + (time.time() - s["ts"])


# ======================= Pruefung vorher/nachher =======================
def signature(st):
    """Komponenten und ihre Messwerte/Zustaende (Zahl/Ja-Nein) aus Shelly.GetStatus."""
    out, errs = {}, []
    for comp, v in (st or {}).items():
        if not isinstance(v, dict) or comp.split(":")[0] in SKIP_COMPS:
            continue
        keys = []
        for k, x in v.items():
            if k in SKIP_KEYS:
                continue
            if isinstance(x, (bool, int, float)):
                keys.append(k)
            elif isinstance(x, dict):
                keys += [f"{k}.{k2}" for k2, y in x.items() if k2 not in SKIP_KEYS and isinstance(y, (bool, int, float))]
        out[comp] = sorted(keys)
        if v.get("errors"):
            errs.append(comp)
    return {"comps": out, "errs": errs}


def compare(before, st):
    """Abweichungen nach dem Update (leer = alles wie vorher): Komponente fehlt, Messwert fehlt, neue Fehler."""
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


def snapshot(dev):
    try:
        return signature(BUS.rpc(dev, "Shelly.GetStatus", None, 8))
    except Exception as e:
        print("Rollout: Status vor dem Update", dev, e, flush=True)
        return None


def _verify(dev, d, c, rb, target, name, now):
    """Nach bestandener Probezeit: Komponenten/Messwerte wie vorher? Gibt Grund zum Anhalten oder None."""
    if d.get("chk") and now - d["chk"] < RECHECK_S:
        return None
    try:
        probs = compare(d.get("snap"), BUS.rpc(dev, "Shelly.GetStatus", None, 8)) if d.get("snap") else []
    except Exception as e:
        probs = [f"Status nicht lesbar: {e}"]
    if not probs:
        d.update(st="ok", t3=now, msg="")
        return None
    if not d.get("chk"):
        d.update(chk=now, msg="; ".join(probs) + " – wird nachgeprüft")
        return None
    msg = "; ".join(probs)
    if c["auto_rb"] and rb.get("possible"):
        try:
            BUS.rpc(dev, "Pagurus.Rollback", {"reason": "check"}, 10)
            d.update(st="rb", msg=msg)
            return f"Update {target}: {name} – {msg}. Zurück auf {rb.get('prev')}, Rollout angehalten."
        except Exception as e:
            msg += f" (Zurückrollen ging nicht: {e})"
    d.update(st="fail", msg=msg)
    return f"Update {target}: {name} – {msg}. Rollout angehalten."


# ======================= Ablauf =======================
def in_window(c, now=None):
    a, b = c["window"]
    h = (now or now_local()).hour
    return a <= h < b if a < b else (h >= a or h < b) if a != b else True


def _halt(st, dev, text):
    st["phase_before"] = st.get("phase") if st.get("phase") != "halted" else st.get("phase_before", "install")
    st["phase"] = "halted"
    st["halt"] = text
    st["halt_ts"] = time.time()
    alert(dev, "rollout", text, prio=4)


def _send_update(dev):
    """Ueber den Firmware-Spiegel der Cloud (HTTP, wenig RAM noetig), sonst direkt von GitHub."""
    base = fwmirror.base_url()
    if base:
        fwmirror.start(dev, base)
    else:
        BUS.rpc(dev, "Shelly.Update", {"stage": "stable"}, 15)


def _mirror_failed(dev, since):
    """Fehlermeldung des Spiegel-Updates (seit since), sonst None."""
    j = fwmirror.JOBS.get(dev) or {}
    if j and not j.get("running") and j.get("ok") is False and j.get("ts", 0) > since:
        return j.get("msg") or "Update fehlgeschlagen"
    return None


def _check(dev, d, row, target, c, st, now):
    """Zustand eines Geraets im Rollout weiterfuehren. Gibt einen Grund zum Anhalten zurueck oder None."""
    s = sys_of(dev)
    rb = s.get("rollback") or {}
    last = rb.get("last") or {}
    ver, online, name = row["ver"], bool(row["online"]), dev_name(dev)
    if d["st"] == "upd":
        if ver == target:
            d.update(st="trial", t2=now)
        elif last.get("from") == target:
            d.update(st="rb", msg=WHY.get(last.get("why"), last.get("why") or ""))
            return f"Update {target}: {name} ist auf {last.get('to') or ver} zurückgegangen ({d['msg']}). Rollout angehalten."
        elif _mirror_failed(dev, d["t"]) and online:
            err = _mirror_failed(dev, d["t"])
            if d.get("tries", 0) < 1:
                try:
                    _send_update(dev)
                    d.update(t=now, tries=1, msg=err + " – neuer Versuch")
                except Exception as e:
                    d.update(st="skip", msg=f"Update nicht gestartet: {e}")
            else:
                d.update(st="skip", msg=err)
        elif vt(ver) < vt(target) and now - d["t"] > 1200 and online:
            if d.get("tries", 0) < 1:
                try:
                    _send_update(dev)
                    d.update(t=now, tries=1)
                except Exception as e:
                    d.update(st="skip", msg=f"Update nicht gestartet: {e}")
            else:
                d.update(st="skip", msg="Update kam nicht an (Download?)")
        elif not online and now - d["t"] > 3600:
            d.update(st="fail", msg="nach dem Update nicht wieder online")
            return f"Update {target}: {name} ist nach dem Update seit 1 h offline. Rollout angehalten."
    elif d["st"] == "trial":
        if ver != target:
            why = last.get("why") if last.get("from") == target else "boot"
            d.update(st="rb", msg=WHY.get(why, why))
            return f"Update {target}: {name} ist auf {ver} zurückgegangen ({d['msg']}). Rollout angehalten."
        up = uptime_now(dev)
        # nur Meldungen nach dem Neustart zaehlen (sonst gilt noch der Stand der alten Firmware)
        fresh = s.get("ts", 0) > d["t"] and up is not None and up <= now - d["t"] + 120
        if not online:
            if now - d["t2"] > 3600:
                d.update(st="fail", msg="nach dem Update nicht wieder online")
                return f"Update {target}: {name} ist nach dem Update seit 1 h offline. Rollout angehalten."
        elif fresh and rb.get("trial") is True:
            if now - d["t2"] > 1800:
                d.update(st="fail", msg="Probezeit endet nicht")
                return f"Update {target}: {name} bestätigt die neue Version nicht. Rollout angehalten."
        elif (fresh and up >= 120) or now - d["t2"] > 1800:
            return _verify(dev, d, c, rb, target, name, now)
    elif d["st"] == "ok":
        if ver != target and vt(ver) < vt(target):
            why = last.get("why") if last.get("from") == target else "boot"
            d.update(st="rb", msg=WHY.get(why, why))
            return f"Update {target}: {name} ist auf {ver} zurückgegangen ({d['msg']}). Rollout angehalten."
        boots = [b for b in s.get("boots", []) if b > d.get("t3", now) - 60 and b > now - 6 * 3600]
        if len(boots) >= 3 and online and not d.get("rb_sent"):
            d["rb_sent"] = True
            if c["auto_rb"] and rb.get("possible"):
                try:
                    BUS.rpc(dev, "Pagurus.Rollback", {"reason": "cloud"}, 10)
                    d.update(st="rb", msg=WHY["cloud"])
                    return f"Update {target}: {name} startete {len(boots)}× neu – zurück auf {rb.get('prev')}. Rollout angehalten."
                except Exception as e:
                    return f"Update {target}: {name} startet ständig neu, Zurückrollen ging nicht ({e}). Rollout angehalten."
            return f"Update {target}: {name} startete nach dem Update {len(boots)}× neu. Rollout angehalten."
        if not online and st.get("phase") == "soak" and row["off_since"] and now - row["off_since"] > 3600 \
                and not d.get("off_warned"):
            d["off_warned"] = True
            return f"Update {target}: {name} ist seit 1 h offline. Rollout angehalten."
    return None


def tick():
    with _tick_lock:
        _tick()


def _tick():
    c = cfg()
    if not c["enabled"] or BUS is None or not BUS.connected:
        return
    latest = engine.fw_check()
    st = state()
    now = time.time()
    if latest and (not st.get("version") or vt(latest) > vt(st["version"])):
        if any(vt(r["ver"]) < vt(latest) for r in pagurus_devices()):
            st = {"version": latest, "started": now, "ring": 1, "phase": "install", "since": now, "devs": {}}
            save_state(st)
    if not st.get("version") or st.get("phase") in ("aborted",):
        return
    target = st["version"]
    rs = rings()
    rows = {r["id"]: r for r in pagurus_devices()}
    devs = st.setdefault("devs", {})
    halt = None
    for dev, d in list(devs.items()):
        r = rows.get(dev)
        if not r:
            continue
        why = _check(dev, d, r, target, c, st, now)
        if why and not halt and st.get("phase") != "halted":
            halt = (dev, why)
    if halt:
        _halt(st, *halt)
    if st.get("phase") == "halted":
        save_state(st)
        return
    ring = st.get("ring", 1)
    # Ziele: Geraete der freigegebenen Ringe mit aelterer Version, die noch nicht dran waren
    todo = [r for r in rows.values() if 1 <= ring_of(r["id"], rs) <= ring and vt(r["ver"]) < vt(target)
            and (r["id"] not in devs or devs[r["id"]]["st"] == "wait")]
    busy = [k for k, d in devs.items() if d["st"] in ("upd", "trial")]
    if todo and (in_window(c) or now < st.get("now_until", 0)):
        for r in [x for x in todo if x["online"]][:max(0, c["parallel"] - len(busy))]:
            snap = snapshot(r["id"])
            try:
                _send_update(r["id"])
                devs[r["id"]] = {"st": "upd", "from": r["ver"], "t": now, "ring": ring_of(r["id"], rs), "snap": snap}
            except Exception as e:
                devs[r["id"]] = {"st": "skip", "from": r["ver"], "t": now, "msg": f"Update nicht gestartet: {e}"}
        busy = [k for k, d in devs.items() if d["st"] in ("upd", "trial")]
    open_ring = [r for r in todo if r["online"] and ring_of(r["id"], rs) == ring]
    if st["phase"] == "install" and not busy and not open_ring:
        if ring >= 3:
            st["phase"] = "done"
            if not st.get("done_alert"):
                st["done_alert"] = True
                n = sum(1 for d in devs.values() if d["st"] == "ok")
                back = sum(1 for d in devs.values() if d["st"] in ("rb", "fail", "skip"))
                alert("cloud", "rollout", f"RiffOS {target}: Rollout fertig ({n} Geräte aktualisiert"
                      + (f", {back} nicht" if back else "") + ").", push=False)
        else:
            st["phase"], st["since"] = "soak", now
    if st["phase"] == "soak":
        hours = (c["soak_h"] + [24, 24])[ring - 1] if ring <= 2 else 0
        if now - st["since"] >= hours * 3600 or st.get("skip_soak"):
            st["ring"], st["phase"], st["since"] = ring + 1, "install", now
            st.pop("skip_soak", None)
    save_state(st)


def _enforce_check_mode():
    """Geraete sollen nicht selbst installieren, solange die Cloud staffelt: je Durchlauf ein Geraet pruefen."""
    if not cfg()["enabled"]:
        return
    now = time.time()
    for r in pagurus_devices():
        if not r["online"] or now - _mode_done.get(r["id"], 0) < 86400:
            continue
        _mode_done[r["id"]] = now
        try:
            conf = BUS.rpc(r["id"], "Sys.GetConfig" if not is_esp32(r) else "Shelly.GetConfig", None, 8) or {}
            if is_esp32(r):
                mode = ((conf.get("sys") or {}).get("update") or conf.get("update") or {}).get("mode")
                if mode == "auto":
                    BUS.rpc(r["id"], "Sys.SetConfig", {"config": {"update": {"mode": "check"}}}, 8)
            else:
                mode = (conf.get("updates") or {}).get("mode")
                if mode == "install":
                    BUS.rpc(r["id"], "Sys.SetConfig", {"config": {"updates": {"mode": "check"}}}, 8)
        except Exception as e:
            print("Rollout: Update-Modus", r["id"], e, flush=True)
        return


def loop():
    while True:
        try:
            tick()
            _enforce_check_mode()
        except Exception as e:
            print("Rollout:", e, flush=True)
        time.sleep(60)


def start(bus):
    global BUS
    BUS = bus
    threading.Thread(target=loop, daemon=True).start()


# ======================= Bedienung =======================
def action(a):
    with _tick_lock:
        out = _action(a)
    threading.Thread(target=tick, daemon=True).start()
    return out


def _action(a):
    st = state()
    now = time.time()
    if a == "resume":
        if st.get("phase") == "halted":
            st["phase"] = st.get("phase_before") or "install"
            st.pop("halt", None)
            for d in st.get("devs", {}).values():
                if d["st"] in ("rb", "fail"):
                    d["ack"] = True
    elif a == "abort":
        if st.get("version"):
            st["phase"] = "aborted"
    elif a == "restart":                  # neu beginnen mit Ring 1 (nach Abbruch oder fuer Nachzuegler)
        latest = engine.FW["pagurus"] or st.get("version")
        st = {"version": latest, "started": now, "ring": 1, "phase": "install", "since": now, "devs": {}}
    elif a == "now":                      # Zeitfenster fuer 6 h ignorieren
        st["now_until"] = now + 6 * 3600
    elif a == "next":                     # Wartezeit ueberspringen
        if st.get("phase") == "soak":
            st["skip_soak"] = True
    else:
        raise ValueError("Unbekannte Aktion")
    save_state(st)
    return view()


def retry(dev):
    with _tick_lock:
        st = state()
        d = (st.get("devs") or {}).get(dev)
        if d:
            d.update(st="wait", msg="")
            save_state(st)
    return view()


def rollback(dev):
    """Von Hand zurueck auf die vorige Version (Pagurus OS 1.35+)."""
    res = BUS.rpc(dev, "Pagurus.Rollback", {"reason": "manual"}, 10) or {}
    with _tick_lock:
        st = state()
        d = (st.get("devs") or {}).get(dev)
        if d:
            d.update(st="rb", msg=WHY["manual"], ack=True)
            save_state(st)
    return res


def dev_info(r):
    s = sys_of(r["id"])
    rb = s.get("rollback") or {}
    out = {"ring": ring_of(r["id"]), "trial": rb.get("trial"), "prev": rb.get("prev") if rb.get("possible") else None,
           "rb_last": rb.get("last"), "safe": "rollback" in s}
    d = (state().get("devs") or {}).get(r["id"])
    if d:
        out["ro"] = {k: d.get(k) for k in ("st", "msg", "from", "t")}
    return out


def view():
    c = cfg()
    st = state()
    st_out = {k: v for k, v in st.items() if k != "devs"}
    devs = st.get("devs") or {}
    st_out["counts"] = {k: sum(1 for d in devs.values() if d["st"] == k) for k in ("upd", "trial", "ok", "rb", "fail", "skip")}
    if st.get("phase") == "soak":
        ring = st.get("ring", 1)
        st_out["soak_until"] = st["since"] + (c["soak_h"] + [24, 24])[ring - 1] * 3600
    st_out["in_window"] = in_window(c)
    return {"cfg": c, "state": st_out, "rings": RINGS, "latest": engine.FW["pagurus"]}
