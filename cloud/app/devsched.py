# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Zeitplaene und Uhr auf den Geraeten.

Zeitplaene, die direkt auf einem Shelly Gen2+ liegen (Shelly-App, Weboberflaeche des Geraets), brauchen die Uhrzeit
des Geraets. Die holt es per SNTP aus dem Internet – nach einem Stromausfall ohne Internet hat es keine Uhrzeit, und
die Plaene fallen aus. Die Cloud rechnet ihre Zeitplaene (auch Sonnenauf-/untergang) selbst und braucht kein Internet.

Uebernehmen: Schedule.List je Geraet lesen, in Cloud-Zeitplaene umsetzen, alles sichern (Datei in
data/zeitplaene-geraete/ und Konfig-Sicherung) und die uebernommenen Plaene auf dem Geraet loeschen. Was sich nicht
umsetzen laesst (Script, HTTP-Aufruf, Tag im Monat …), bleibt auf dem Geraet, ausser es wird ausdruecklich mit
geloescht.

Uhr: Sys.GetConfig/Sys.SetConfig sntp.server – Shelly Gen2+ und Pagurus OS auf einen Zeitserver im LAN stellen
(Add-on DHCP/DNS bringt einen mit, siehe cloud/dhcp).
"""
import concurrent.futures as cf
import json
import re
import time
from datetime import datetime

from core import DATA, dev_name, q, qid, set_setting, setting

BUS = None
SKIP = ("fritz-", "wiz-", "denon-", "victron-", "elevate-", "tuya", "nuki", "blu-", "shellyblu", "demo-", "zb-", "rtl-")
BACKUP_DIR = DATA / "zeitplaene-geraete"
DOW = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}
WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def start(bus):
    global BUS
    BUS = bus


def _devices():
    """Erreichbare Geraete mit RPC (Shelly Gen2+, Pagurus OS) – je Geraet eine Zeile (ohne Kanaele ~n)."""
    out = []
    for r in q("SELECT id, comp, gen, info, model FROM devices WHERE online=1 AND id NOT LIKE '%~%' ORDER BY name, id"):
        if r["id"].startswith(SKIP) or (r["gen"] or 2) < 2:
            continue
        if (r["comp"] or "").split(":")[0] in ("sensor", "fsensor", "lock", "camera", "temperature", "humidity",
                                               "illuminance", "pm1", "smoke"):
            continue
        if not r["comp"] and not _is_pagurus(r):          # Batteriefuehler (H&T Gen3 …) schlafen – kein RPC
            continue
        try:
            import smoke
            if smoke.is_smoke(r["id"]):                    # Rauchmelder schlafen
                continue
        except Exception:
            pass
        out.append(r)
    return out


def _is_pagurus(r):
    info = json.loads(r["info"] or "{}")
    return str(info.get("fw_id", "")).startswith(("hermit", "pagurus")) or \
        str(r["model"] or "").upper().startswith(("HERMIT", "PAGURUS"))


def _par(fn, rows, workers=8):
    with cf.ThreadPoolExecutor(workers) as ex:
        return list(ex.map(fn, rows))


# ======================= Zeitangabe (cron / @sunrise) =======================
def _dur_min(s):
    """'+1h30m' / '-15m' / '+90' (s) -> Minuten (gerundet)."""
    s = (s or "").strip()
    if not s:
        return 0
    sign = -1 if s[0] == "-" else 1
    s = s.lstrip("+-")
    tot, n = 0.0, ""
    for ch in s:
        if ch.isdigit() or ch == ".":
            n += ch
        elif ch in "hms" and n:
            tot += float(n) * {"h": 3600, "m": 60, "s": 1}[ch]
            n = ""
        else:
            raise ValueError(f"Versatz {s}")
    if n:
        tot += float(n)                       # ohne Einheit: Sekunden
    return sign * int(round(tot / 60))


def _dow_mask(f):
    """cron-Wochentag ('*', 'MON-FRI', '1,3,5', 'SUN') -> Bitmaske der Cloud (Bit 0 = Montag … Bit 6 = Sonntag)."""
    if f in ("*", "?"):
        return 127
    m = 0
    for tok in f.upper().split(","):
        a, _, b = tok.partition("-")

        def val(x):
            x = x.strip()
            if x in DOW:
                return DOW[x]
            if x.isdigit() and 0 <= int(x) <= 7:
                return int(x) % 7
            raise ValueError(f"Wochentag {x}")
        lo = val(a)
        hi = val(b) if b else lo
        d = lo
        for _ in range(8):
            m |= 1 << ((d + 6) % 7)             # cron 0 = Sonntag -> Bit 6, 1 = Montag -> Bit 0
            if d == hi:
                break
            d = (d + 1) % 7
    return m


def _nums(f, lo, hi):
    vals = []
    for x in f.split(","):
        if not x.isdigit() or not lo <= int(x) <= hi:
            raise ValueError(f"„{f}“")
        vals.append(int(x))
    return vals


def parse_timespec(ts):
    """Shelly-timespec -> [(Zeit der Cloud, Tage-Bitmaske)]. Zeit: 'HH:MM' oder 'sunrise±Min' / 'sunset±Min'.
    ValueError mit Grund, wenn nicht umsetzbar."""
    ts = (ts or "").strip()
    if ts.startswith("@"):
        parts = ts.split()
        m = re.match(r"^@(sunrise|sunset)([+-][0-9.hms]+)?$", parts[0])
        if not m:
            raise ValueError(f"Zeitangabe {parts[0]}")
        rest = parts[1:] + ["*"] * (3 - len(parts[1:]))
        if rest[0] != "*" or rest[1] != "*":
            raise ValueError("nur bestimmte Tage im Monat/Monate")
        off = _dur_min(m.group(2))
        return [(m.group(1) + (f"{off:+d}" if off else ""), _dow_mask(rest[2]))]
    f = ts.split()
    if len(f) == 5:
        f = ["0"] + f
    if len(f) == 7:
        if f[6] not in ("*", "?"):
            raise ValueError("nur bestimmte Jahre")
        f = f[:6]
    if len(f) != 6:
        raise ValueError(f"Zeitangabe „{ts}“")
    _, mi, hh, dom, mon, dow = f
    if dom not in ("*", "?") or mon not in ("*", "?"):
        raise ValueError("nur bestimmte Tage im Monat/Monate")
    try:
        mins, hours = _nums(mi, 0, 59), _nums(hh, 0, 23)
    except ValueError:
        raise ValueError(f"Wiederholung („{hh}:{mi}“)")
    if len(mins) * len(hours) > 12:
        raise ValueError("zu viele Zeiten")
    mask = _dow_mask(dow)
    return [(f"{h:02d}:{m:02d}", mask) for h in hours for m in mins]


def days_txt(mask):
    if mask == 127:
        return "täglich"
    if mask == 31:
        return "Mo–Fr"
    if mask == 96:
        return "Sa+So"
    return ", ".join(WD[i] for i in range(7) if mask >> i & 1)


def time_txt(t):
    m = re.match(r"^(sunrise|sunset)([+-]\d+)?$", t)
    if not m:
        return t
    base = "Sonnenaufgang" if m.group(1) == "sunrise" else "Sonnenuntergang"
    return base + (f" {int(m.group(2)):+d} min" if m.group(2) else "")


# ======================= Aufrufe -> Ziel + Aktion =======================
ACT_TXT = {"on": "ein", "off": "aus", "toggle": "umschalten"}
COVER_TXT = {"on": "öffnen", "off": "schließen"}


def _row(dev, kind, cid):
    from bus import row_id
    rid = row_id(dev, f"{kind}:{cid}")
    r = q("SELECT id, comp FROM devices WHERE id=?", (rid,), one=True)
    return r


def parse_call(dev, call):
    """Shelly-Aufruf -> (Ziel 'dev:<zeile>', Aktion, Text). ValueError mit Grund."""
    meth = str(call.get("method") or "")
    p = call.get("params") or {}
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            p = {}
    kind, _, fn = meth.lower().partition(".")
    cid = int(p.get("id") or 0)
    if kind == "cover":
        mode = {"open": "on", "close": "off"}.get(fn)
        if fn == "gotoposition" and p.get("pos") is not None:
            mode = f"pos:{max(0, min(100, int(p['pos'])))}"
        if not mode:
            raise ValueError(f"{meth} wird nicht übernommen")
    elif kind in ("switch", "light", "cct", "rgbw", "rgb"):
        if fn == "toggle":
            mode = "toggle"
        elif fn == "set":
            on = p.get("on")
            b = p.get("brightness")
            if on is False:
                mode = "off"
            elif b is not None and kind != "switch":
                mode = f"dim:{max(1, min(100, int(b)))}"
            elif on is True:
                mode = "on"
            else:
                raise ValueError(f"{meth} ohne an/aus")
        else:
            raise ValueError(f"{meth} wird nicht übernommen")
        if kind == "rgb":
            kind = "rgbw"
    else:
        raise ValueError(f"{meth or 'Aufruf'} wird nicht übernommen")
    r = _row(dev, kind, cid)
    if not r:
        raise ValueError(f"{kind}:{cid} ist in der Cloud nicht bekannt")
    lab = (f"auf {mode[4:]} %" if mode.startswith("pos:") else f"auf {mode[4:]} %" if mode.startswith("dim:") else
           COVER_TXT.get(mode, ACT_TXT.get(mode, mode)) if (r["comp"] or "").startswith("cover:") else
           ACT_TXT.get(mode, mode))
    return f"dev:{r['id']}", mode, lab


def convert(dev, job):
    """Shelly-Job -> {"items": [Cloud-Zeitplaene], "err": Grund oder ""}."""
    try:
        times = parse_timespec(job.get("timespec"))
        calls = job.get("calls") or []
        if not calls:
            raise ValueError("ohne Aktion")
        acts = [parse_call(dev, c) for c in calls]
    except (ValueError, TypeError) as e:
        return {"items": [], "err": str(e)}
    items = []
    for t, mask in times:
        for target, mode, lab in acts:
            items.append({"name": f"{dev_name(target[4:])} {lab}", "time": t, "days": mask, "target": target,
                          "action": mode, "enabled": bool(job.get("enable", True)),
                          "txt": f"{days_txt(mask)} {time_txt(t)}: {dev_name(target[4:])} {lab}"})
    return {"items": items, "err": ""}


# ======================= Lesen / Uebernehmen =======================
def _list(dev):
    res = BUS.rpc(dev, "Schedule.List", timeout=6) or {}
    return res.get("jobs") or []


def scan():
    """Alle erreichbaren Geraete: Zeitplaene auf dem Geraet und wie die Cloud sie uebernimmt."""
    def one(r):
        d = {"dev": r["id"], "name": dev_name(r["id"]), "jobs": [], "err": ""}
        if _is_pagurus(r):
            d["pagurus"] = True                   # Pagurus OS hat keine eigenen Zeitplaene
            return d
        try:
            jobs = _list(r["id"])
        except Exception as e:
            d["err"] = str(e)
            return d
        for j in jobs:
            c = convert(r["id"], j)
            d["jobs"].append({"id": j.get("id"), "enable": bool(j.get("enable", True)), "timespec": j.get("timespec"),
                              "calls": j.get("calls") or [], "items": [{k: v for k, v in i.items()} for i in c["items"]],
                              "err": c["err"]})
        return d
    devs = _par(one, _devices())
    loc = setting("location", {}) or {}
    return {"devices": [d for d in devs if d["jobs"] or d["err"]],
            "checked": len(devs), "pagurus": sum(1 for d in devs if d.get("pagurus")),
            "location": loc.get("lat") not in (None, "") and loc.get("lon") not in (None, "")}


def _exists(it):
    return q("SELECT id FROM schedules WHERE time=? AND days=? AND target=? AND action=?",
             (it["time"], it["days"], it["target"], it["action"]), one=True)


def _location_from(dev):
    """Cloud ohne Standort: vom Geraet uebernehmen (fuer Sonnenauf-/untergang)."""
    loc = setting("location", {}) or {}
    if loc.get("lat") not in (None, "") and loc.get("lon") not in (None, ""):
        return False
    try:
        c = (BUS.rpc(dev, "Sys.GetConfig", timeout=6) or {}).get("location") or {}
    except Exception:
        return False
    if c.get("lat") is None or c.get("lon") is None:
        return False
    set_setting("location", {"lat": float(c["lat"]), "lon": float(c["lon"])})
    return True


def import_devices(devs, delete_rest=False):
    """Zeitplaene der Geraete in die Cloud uebernehmen und dort loeschen. Liefert Bericht je Geraet."""
    import engine
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out = []
    for dev in dict.fromkeys(str(x) for x in devs or []):
        rep = {"dev": dev, "name": dev_name(dev), "created": [], "same": [], "kept": [], "dropped": [], "deleted": [],
               "err": ""}
        out.append(rep)
        try:
            jobs = _list(dev)
        except Exception as e:
            rep["err"] = f"Zeitpläne lesen: {e}"
            continue
        if not jobs:
            continue
        try:                                                  # Sicherung zuerst – ohne Sicherung nichts loeschen
            cfg = {}
            try:
                cfg = BUS.rpc(dev, "Sys.GetConfig", timeout=6) or {}
            except Exception:
                pass
            f = BACKUP_DIR / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', dev)}_{stamp}.json"
            f.write_text(json.dumps({"dev": dev, "name": dev_name(dev), "ts": time.time(), "jobs": jobs,
                                     "sys": {k: cfg.get(k) for k in ("location", "sntp", "device")}},
                                    ensure_ascii=False, indent=1))
            rep["backup"] = f.name
            try:
                engine.backup_device(dev)
            except Exception:
                pass
        except OSError as e:
            rep["err"] = f"Sicherung: {e}"
            continue
        if any(str(j.get("timespec", "")).startswith("@") for j in jobs) and _location_from(dev):
            rep["location"] = True
        for j in jobs:
            c = convert(dev, j)
            if c["err"]:
                (rep["dropped"] if delete_rest else rep["kept"]).append(
                    {"id": j.get("id"), "timespec": j.get("timespec"), "err": c["err"]})
                if not delete_rest:
                    continue
            for it in c["items"]:
                if _exists(it):
                    rep["same"].append(it["txt"])
                    continue
                qid("INSERT INTO schedules(name, enabled, days, time, target, action) VALUES(?,?,?,?,?,?)",
                    (it["name"], 1 if it["enabled"] else 0, it["days"], it["time"], it["target"], it["action"]))
                rep["created"].append(it["txt"])
            try:
                BUS.rpc(dev, "Schedule.Delete", {"id": j["id"]}, timeout=6)
                rep["deleted"].append(j.get("id"))
            except Exception as e:
                rep["err"] = (rep["err"] + "; " if rep["err"] else "") + f"Zeitplan {j.get('id')} löschen: {e}"
    return out


# ======================= Uhr der Geraete =======================
def clocks():
    """sntp.server und Uhrzeit je Geraet."""
    def one(r):
        d = {"dev": r["id"], "name": dev_name(r["id"]), "pagurus": _is_pagurus(r)}
        try:
            c = BUS.rpc(r["id"], "Sys.GetConfig", timeout=6) or {}
            d["server"] = (c.get("sntp") or {}).get("server")
        except Exception as e:
            d["err"] = str(e)
            return d
        try:
            s = BUS.rpc(r["id"], "Sys.GetStatus", timeout=6) or {}
            d["unixtime"] = s.get("unixtime")
            d["time"] = s.get("time")
        except Exception:
            pass
        return d
    return _par(one, _devices())


def set_clocks(server, devs=None):
    server = (server or "").strip()
    if not re.match(r"^[A-Za-z0-9.-]{1,80}$", server):
        raise ValueError("Zeitserver: IP-Adresse oder Name")
    rows = [r for r in _devices() if devs is None or r["id"] in set(devs)]

    def one(r):
        try:
            BUS.rpc(r["id"], "Sys.SetConfig", {"config": {"sntp": {"server": server}}}, timeout=6)
            return {"dev": r["id"], "name": dev_name(r["id"]), "ok": True}
        except Exception as e:
            return {"dev": r["id"], "name": dev_name(r["id"]), "ok": False, "err": str(e)}
    return _par(one, rows)
