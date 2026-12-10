# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Rubrik Rollos: alle Rollläden/Rollos an einer Stelle.

Liefert zu jedem Rollo, was die Geraeteliste nicht weiss: welche Beschattungsregel ihn gerade haelt, ob er von Hand
bewegt wurde, was als Naechstes geplant ist (Zeitplaene, auch ueber Raum oder Szene) – und faehrt mehrere Rollos
auf einmal (Raum, alle; versetzt, siehe coverq). Die Geraetedaten selbst (Zustand, Position) kommen wie ueberall aus /api/devices.
"""
import json
import threading
import time
from datetime import timedelta

import coverq
import engine
import rolloauto
import shade
from core import dev_name, now_local, q, setting

BUS = None
ACTIONS = ("open", "close", "stop")
ERR_TXT = {"obstruction": "Hindernis erkannt", "overpower": "Überlast", "overtemp": "Übertemperatur",
           "overvoltage": "Überspannung", "undervoltage": "Unterspannung", "overcurrent": "Überstrom",
           "safety_switch": "Sicherheitsschalter", "cal_abort:power": "Kalibrierung abgebrochen (Leistung)",
           "cal_abort:timeout": "Kalibrierung abgebrochen (Zeit)", "calibration_failed": "Kalibrierung fehlgeschlagen"}


def start(bus):
    global BUS
    BUS = bus


def is_cover(r):
    return bool(r) and (r["comp"] or "").startswith("cover:")


def cover_rows():
    return q("SELECT * FROM devices WHERE comp LIKE 'cover:%' AND hidden=0")


# ======================= Was steht an =======================
def _act_label(mode):
    m, _ = engine.split_mode(mode)
    if m.startswith("pos:"):
        return f"auf {int(m[4:])} %"
    return {"on": "öffnen", "off": "schließen", "toggle": "umschalten"}.get(m, "")


def _targets(target, mode, depth=0):
    """Ziel eines Zeitplans -> [(dev, Aktion)], Szenen aufgeloest (ohne verschachtelte Szenen)."""
    kind, _, val = (target or "").partition(":")
    if kind == "scene" and depth == 0:
        r = q("SELECT actions FROM scenes WHERE id=?", (int(val or 0),), one=True)
        out = []
        for a in json.loads(r["actions"] or "[]") if r else []:
            out += _targets(a.get("target"), a.get("mode") or "on", 1)
        return out
    if kind not in ("dev", "room"):
        return []
    return [(d, mode) for d in engine.resolve(target)]


def next_runs(ids, days=8):
    """Naechster Zeitplan je Rollo: {dev: {"ts", "when", "act", "name"}} (Zeitplaene direkt, ueber Raum oder Szene)."""
    ids = set(ids)
    now = now_local()
    best = {}
    for s in q("SELECT * FROM schedules WHERE enabled=1"):
        hits = [(d, m) for d, m in _targets(s["target"], s["action"]) if d in ids]
        if not hits:
            continue
        for off in range(days):
            day = (now + timedelta(days=off)).date()
            if not (s["days"] >> day.weekday()) & 1:
                continue
            try:
                t = engine.sched_time(s["time"], day)
            except Exception:
                t = None
            if t is None or t <= now or (off == 0 and s["last_run"] == day.strftime("%Y-%m-%d")):
                continue
            for d, m in hits:
                lab = _act_label(m)
                if lab and (d not in best or t.timestamp() < best[d]["ts"]):
                    best[d] = {"ts": t.timestamp(), "act": lab, "name": s["name"] or "",
                               "when": ("heute " if off == 0 else "morgen " if off == 1 else
                                        ["Mo ", "Di ", "Mi ", "Do ", "Fr ", "Sa ", "So "][day.weekday()]) + t.strftime("%H:%M")}
            break
    return best


# ======================= Beschattung je Rollo =======================
def shade_info():
    """{dev: [{"id", "name", "active", "holds", "manual", "paused", "enabled"}]} aus den Beschattungsregeln."""
    out = {}
    today = now_local().strftime("%Y-%m-%d")
    for r in q("SELECT * FROM shades ORDER BY name"):
        c = shade.rule_cfg(r)
        s = json.loads(r["state"] or "{}")
        active = bool(s.get("active"))
        for dev in c["covers"]:
            man = shade.MANUAL.get(dev, 0)
            out.setdefault(dev, []).append({
                "id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]), "active": active,
                "holds": active and dev in (s.get("moved") or {}),
                "manual": bool(active and man and man > float(s.get("since") or 0)),
                "paused": s.get("paused_day") == today, "pos": c["pos"]})
    return out


def view():
    rows = cover_rows()
    ids = [r["id"] for r in rows]
    sh = shade_info()
    nx = next_runs(ids)
    ra = {}
    for r in q("SELECT * FROM rollo_auto"):
        try:
            ra[r["dev"]] = {**rolloauto.view(r["dev"], r), "cfg": rolloauto.get_cfg(r["dev"])}
        except Exception as e:
            ra[r["dev"]] = {"error": str(e)}
    out = {}
    for r in rows:
        st = json.loads(r["status"] or "{}")
        errs = [ERR_TXT.get(e, e) for e in (st.get("errors") or [])]
        a = ra.get(r["id"])
        n = nx.get(r["id"])
        an = (a or {}).get("next")
        if an and (not n or an["ts"] < n["ts"]):          # Automatik je Rollo kommt vor dem naechsten Zeitplan
            n = {"ts": an["ts"], "when": an["when"], "act": an["act"], "name": "Automatik"}
        out[r["id"]] = {"shade": sh.get(r["id"], []), "next": n, "errors": errs,
                        "manual_ts": shade.MANUAL.get(r["id"]), "auto": a}
    f = setting("frost_c", None)
    for dev, ts in coverq.pending().items():
        if dev in out:
            out[dev]["queued"] = ts
    return {"covers": out, "frost": shade.frost_block(), "frost_c": f,
            "temp": shade.WX.get("temp") if shade.WX.get("ok") else None,
            "in_devs": bool(setting("covers_in_devs", True)),
            "stagger_s": coverq.gap(), "stagger_manual": coverq.manual_too()}


# ======================= Mehrere Rollos fahren =======================
def move_many(ids, action, pos=None):
    """Rollos fahren (von Hand: kein Frostschutz). Gesperrte und Offline-Rollos werden uebersprungen. Mehrere Rollos
    fahren versetzt (coverq), wenn „auch von Hand“ an ist – Stopp immer sofort fuer alle.
    Liefert {"moved": [...], "queued": [...], "gap": s, "skipped": [...], "errors": [...]}."""
    if action not in ACTIONS + ("pos",):
        raise ValueError("Aktion: open, close, stop oder pos")
    if action == "pos":
        pos = max(0, min(100, int(round(float(pos)))))
    res = {"moved": [], "queued": [], "gap": 0, "skipped": [], "errors": []}
    lock = threading.Lock()
    todo = []
    for dev in dict.fromkeys(str(x) for x in ids or []):
        r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)
        if not is_cover(r):
            continue
        st = json.loads(r["status"] or "{}")
        why = ("gesperrt" if r["locked"] else "offline" if not r["online"] else
               "ohne Position" if action == "pos" and not st.get("pos_control") else "")
        if not why and action in ("close", "pos"):         # Aussperrschutz je Rollo („auch für Alle zu“)
            p, g = rolloauto.guard(dev, 0 if action == "close" else pos, manual=True)
            if g:
                why = g                                     # Tuer offen: stehen lassen
        if why:
            res["skipped"].append(f"{dev_name(dev)}: {why}")
            continue
        todo.append(dev)

    def go(dev):
        if action == "pos":
            BUS.switch(dev, pos=pos)
        else:
            BUS.switch(dev, cover=action)

    if action != "stop" and len(todo) > 1 and coverq.manual_too() and coverq.gap() > 0:
        for dev in todo:
            coverq.submit(dev, lambda d=dev: go(d), "Rollos von Hand")
        res["queued"], res["gap"] = todo, coverq.gap()
        return res

    def one(dev):
        try:
            go(dev)
            with lock:
                res["moved"].append(dev)
        except Exception as e:
            with lock:
                res["errors"].append(f"{dev_name(dev)}: {e}")
    th = [threading.Thread(target=one, args=(d,), daemon=True) for d in todo]
    for t in th:
        t.start()
    for t in th:
        t.join(20)
    return res


def calibrate(dev):
    r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)
    if not is_cover(r):
        raise ValueError("Kein Rollo")
    if not r["online"]:
        raise RuntimeError("Rollo ist offline")
    cid = int((r["comp"] or "cover:0").split(":")[1] or 0)
    res = BUS.rpc(dev, "Cover.Calibrate", {"id": cid})
    time.sleep(0.5)
    try:
        from bus import set_status
        set_status(dev, r["comp"], BUS.rpc(dev, "Cover.GetStatus", {"id": cid}), merge=True)
    except Exception:
        pass
    return res
