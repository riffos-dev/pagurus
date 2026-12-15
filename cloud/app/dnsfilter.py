# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Werbefilter (DNS) wie AdGuard/Pi-hole – Teil des Add-ons DHCP + DNS (DHCP=1; DNSFILTER=0 blendet ihn aus).

Der DNS-Dienst pagurus-dhcp (ab 1.3.0) sperrt Domains aus Filterlisten fuer alle Geraete, die ihn als DNS nutzen.
Diese Seite haelt die Einstellungen (Setting dnsfilter), laedt die Listen (eigener Prozess dnsfilter_build.py, damit
der Speicher danach wieder frei ist) und schreibt fuer den Dienst:
  data/net/filter.json        Einstellungen, eigene Ausnahmen/Sperren, Geraete-/Netzregeln
  data/net/filter/block.bin   alle gesperrten Domains als sortierte 64-Bit-Hashes (8 Byte je Eintrag)
Der Dienst schreibt data/net/filter_state.json (Statistik, Protokoll der Anfragen).
"""
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

import dhcp
from core import DATA, alert, dev_name, set_setting, setting

ENABLED = dhcp.ENABLED and os.environ.get("DNSFILTER", "1").strip().lower() not in ("0", "false", "no", "off", "aus",
                                                                                     "nein")
NET_DIR = DATA / "net"
FILTER_F = NET_DIR / "filter.json"
FDIR = NET_DIR / "filter"
FSTATE_F = NET_DIR / "filter_state.json"
BUILDER = Path(__file__).with_name("dnsfilter_build.py")
SERVICE_MIN = (1, 3, 0)
router = APIRouter()
_job_lock = threading.Lock()
_write_lock = threading.RLock()
JOB = {"running": False, "started": 0, "why": "", "force": False}
_wake = threading.Event()
HG = "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/adblock/"
PRESETS = [
    {"id": "adguard", "name": "AdGuard DNS-Filter", "on": True,
     "url": "https://adguardteam.github.io/AdGuardSDNSFilter/Filters/filter.txt",
     "desc": "Werbung und Tracking, Standard von AdGuard Home – wenig Fehlalarme"},
    {"id": "hagezi-tif-mini", "name": "HaGeZi Bedrohungen (mini)", "on": True, "url": HG + "tif.mini.txt",
     "desc": "Schadsoftware, Phishing, Betrugsseiten"},
    {"id": "hagezi-light", "name": "HaGeZi Light", "on": False, "url": HG + "light.txt",
     "desc": "Werbung, Tracking, Schadseiten – sehr zurückhaltend"},
    {"id": "hagezi-multi", "name": "HaGeZi Multi Normal", "on": False, "url": HG + "multi.txt",
     "desc": "Werbung, Tracking, Telemetrie, Schadseiten – ausgewogen"},
    {"id": "hagezi-pro", "name": "HaGeZi Multi Pro", "on": False, "url": HG + "pro.txt",
     "desc": "strenger, ab und zu ist eine Ausnahme nötig"},
    {"id": "oisd-small", "name": "OISD small", "on": False, "url": "https://small.oisd.nl/",
     "desc": "Werbung und Tracking, kaum Fehlalarme"},
    {"id": "oisd-big", "name": "OISD big", "on": False, "url": "https://big.oisd.nl/",
     "desc": "Werbung, Tracking, Schadseiten – umfangreich"},
    {"id": "stevenblack", "name": "StevenBlack Unified (Hosts)", "on": False,
     "url": "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts",
     "desc": "klassische Hosts-Liste: Werbung und Schadseiten"},
    {"id": "hagezi-nsfw", "name": "HaGeZi Erwachseneninhalte", "on": False, "url": HG + "nsfw.txt",
     "desc": "Pornografie und Ähnliches"},
    {"id": "hagezi-gambling", "name": "HaGeZi Glücksspiel (mini)", "on": False, "url": HG + "gambling.mini.txt",
     "desc": "Wett- und Casino-Seiten"},
]
DEFAULTS = {"on": False, "default": True, "resp": "null", "cname": True, "bypass": True, "log": True, "update_h": 24,
            "pause_until": 0, "allow": [], "block": [], "clients": [], "lists": None, "reset": 0}
DOM_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9-]{2,63}$")


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Werbefilter ist abgeschaltet (DHCP=1 und DNSFILTER nicht 0 in der .env)")


def cfg():
    c = dict(DEFAULTS)
    c.update(setting("dnsfilter") or {})
    if not isinstance(c.get("lists"), list):
        c["lists"] = [{"id": p["id"], "on": p["on"]} for p in PRESETS]
    have = {x.get("id") for x in c["lists"]}
    for p in PRESETS:                                       # neue Vorschlaege aus einer neueren Version: aus
        if p["id"] not in have:
            c["lists"].append({"id": p["id"], "on": False})
    return c


def lists(c=None):
    """Alle Listen mit Name/URL (Vorschlaege aus PRESETS, eigene mit custom=True)."""
    c = c or cfg()
    pre = {p["id"]: p for p in PRESETS}
    out = []
    for x in c["lists"]:
        p = pre.get(x.get("id"))
        if p:
            out.append({**p, "on": bool(x.get("on")), "custom": False})
        elif x.get("url"):
            out.append({"id": x["id"], "name": x.get("name") or x["url"], "url": x["url"], "on": bool(x.get("on")),
                        "desc": "", "custom": True})
    return out


def lstate():
    return setting("dnsfilter_state") or {}


def svc_state():
    try:
        return json.loads(FSTATE_F.read_text())
    except (OSError, ValueError):
        return {}


def _ver(v):
    try:
        return tuple(int(x) for x in str(v or "0").split(".")[:3])
    except ValueError:
        return (0,)


def dom(d):
    """Eingabe → Domain: „||ads.x.de^“, „*.x.de“, „https://x.de/pfad“ → x.de; sonst ''."""
    d = str(d or "").strip().lower()
    d = re.sub(r"^[a-z]+://", "", d).split("/", 1)[0].split(":", 1)[0]
    for p in ("@@", "||", "*.", "."):
        if d.startswith(p):
            d = d[len(p):]
    d = d.rstrip("^|").rstrip(".").strip()
    try:
        d = d.encode("idna").decode("ascii") if d and not d.isascii() else d
    except UnicodeError:
        return ""
    return d if DOM_RE.match(d) else ""


def _domlist(v):
    items = v if isinstance(v, list) else re.split(r"[\s,;]+", str(v or ""))
    out, bad = [], []
    for x in items:
        x = str(x).strip()
        if not x or x.startswith("#") or x.startswith("!"):
            continue
        d = dom(x)
        (out if d else bad).append(d or x)
    if bad:
        raise ValueError("Keine Domain: " + ", ".join(bad[:5]))
    return sorted(set(out))


# ======================= Dateien fuer den Dienst =======================
def write_filter():
    """data/net/filter.json schreiben (nur bei Aenderung, Zaehler rev)."""
    c = cfg()
    cl = []
    for r in c.get("clients") or []:
        x = {"on": bool(r.get("on"))}
        for k in ("mac", "ip", "net"):
            if r.get(k):
                x[k] = r[k]
        cl.append(x)
    out = {"on": bool(c["on"]), "default": bool(c["default"]), "resp": c["resp"], "cname": bool(c["cname"]),
           "bypass": bool(c["bypass"]), "log": bool(c["log"]), "pause_until": float(c.get("pause_until") or 0),
           "allow": c.get("allow") or [], "block": c.get("block") or [], "clients": cl, "reset": c.get("reset", 0),
           "lists": [x["id"] for x in lists(c) if x["on"]]}
    with _write_lock:
        try:
            old = json.loads(FILTER_F.read_text())
        except (OSError, ValueError):
            old = {}
        rev = old.pop("rev", 0)
        if old == out:
            return False
        out["rev"] = rev + 1
        NET_DIR.mkdir(parents=True, exist_ok=True)
        tmp = FILTER_F.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=1))
        os.replace(tmp, FILTER_F)
    return True


def _due(c, ls, now):
    """Listen, die geladen werden muessen: an und (noch nie / aelter als update_h / Datei fehlt).
    Nach einem Fehler fruehestens nach einer Stunde wieder."""
    out = []
    for L in lists(c):
        if not L["on"]:
            continue
        s = ls.get(L["id"]) or {}
        have = (FDIR / "lists" / f"{L['id']}.txt").exists() and s.get("url") == L["url"]
        if s.get("err") and s.get("err_url") == L["url"] and now - (s.get("tried") or 0) < 3600:
            continue                                        # nach einem Fehler eine Stunde warten
        if not have or now - (s.get("fetched") or 0) > float(c.get("update_h") or 24) * 3600:
            out.append(L["id"])
    return out


def run_job(force=False, why=""):
    """Listen laden (faellige oder alle eingeschalteten bei force) und block.bin bauen. Blockiert bis fertig."""
    if not _job_lock.acquire(blocking=False):
        return False
    try:
        JOB.update(running=True, started=time.time(), why=why, force=force)
        c, ls, now = cfg(), lstate(), time.time()
        due = set(x["id"] for x in lists(c) if x["on"]) if force else set(_due(c, ls, now))
        job = {"timeout": 60, "lists": []}
        for L in lists(c):
            s = ls.get(L["id"]) or {}
            same = s.get("url") == L["url"]
            job["lists"].append({"id": L["id"], "url": L["url"], "on": L["on"], "fetch": L["id"] in due,
                                 "etag": s.get("etag", "") if same else "",
                                 "modified": s.get("modified", "") if same else ""})
        FDIR.mkdir(parents=True, exist_ok=True)
        (FDIR / "job.json").write_text(json.dumps(job))
        try:
            p = subprocess.run([sys.executable, "-I", str(BUILDER), str(FDIR)], capture_output=True, text=True,
                               timeout=900)
            if p.returncode:
                raise RuntimeError((p.stderr or p.stdout or "Fehler").strip().splitlines()[-1][:300])
            res = json.loads((FDIR / "result.json").read_text())
        except Exception as e:
            ls["_build"] = {"err": str(e)[:300], "ts": round(now)}
            set_setting("dnsfilter_state", ls)
            print("Werbefilter:", e, flush=True)
            return False
        ls = lstate()
        for L in job["lists"]:
            r = res["lists"].get(L["id"]) or {}
            s = ls.get(L["id"]) or {}
            if L["fetch"]:
                s["tried"] = round(now)
                s["err"] = r.get("err", "")
                s["err_url"] = L["url"] if s["err"] else ""
                if not s["err"]:
                    s["url"] = L["url"]
                    for k in ("fetched", "etag", "modified", "count", "allow", "skipped", "changed", "sec"):
                        if k in r:
                            s[k] = r[k]
            if "loaded" in r:
                s["loaded"] = r["loaded"]
            ls[L["id"]] = s
        for k in [k for k in ls if not k.startswith("_") and k not in {x["id"] for x in job["lists"]}]:
            ls.pop(k, None)
        ls["_build"] = {k: res.get(k) for k in ("total", "allow", "used", "bytes", "built")}
        ls["_build"]["err"] = ""
        set_setting("dnsfilter_state", ls)
        bad = [L["id"] for L in job["lists"] if L["fetch"] and (ls.get(L["id"]) or {}).get("err")]
        if bad and len(bad) == len([x for x in job["lists"] if x["fetch"]]) and not res.get("total"):
            alert("cloud", "net", "Werbefilter: keine Filterliste geladen (" +
                  "; ".join(f"{b}: {(ls.get(b) or {}).get('err')}" for b in bad[:3]) + ")")
        return True
    finally:
        JOB.update(running=False)
        _job_lock.release()


def _need_build(c, ls):
    on = sorted(x["id"] for x in lists(c) if x["on"])
    b = ls.get("_build") or {}
    return c["on"] and (not (FDIR / "block.bin").exists() or sorted(b.get("used") or []) != sorted(
        i for i in on if (FDIR / "lists" / f"{i}.txt").exists()))


def _loop():
    time.sleep(8)
    while True:
        try:
            c = cfg()
            if c.get("pause_until") and float(c["pause_until"]) < time.time() - 5:
                c["pause_until"] = 0
                set_setting("dnsfilter", c)
            write_filter()
            if c["on"] and (_due(c, lstate(), time.time()) or _need_build(c, lstate())):
                run_job(why="Zeitplan")
        except Exception as e:
            print("Werbefilter:", e, flush=True)
        _wake.wait(60)
        _wake.clear()


def kick(force=False, why=""):
    """Job im Hintergrund starten (z. B. nach dem Einschalten einer Liste)."""
    threading.Thread(target=run_job, kwargs={"force": force, "why": why}, daemon=True).start()


def start(bus_obj=None):
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= Ansicht =======================
def _client_names():
    """ip -> Name (Geraet der Cloud, feste Adresse, DHCP-Hostname) und eine Auswahl bekannter Geraete."""
    names, known = {}, {}
    try:
        st = dhcp.state()
        now = time.time()
        for k, l in (st.get("leases") or {}).items():
            if l.get("ip") and l.get("host"):
                names.setdefault(l["ip"], l["host"])
            if l.get("ip") and l.get("exp", 0) > now - 86400:
                m = dhcp.rk_split(k)[0]
                known[m] = {"mac": m, "ip": l["ip"], "name": l.get("host") or ""}
        for r in dhcp._res_rows():
            if r.get("name"):
                names[r["ip"]] = r["name"]
            known.setdefault(r["mac"], {"mac": r["mac"], "ip": r["ip"], "name": r.get("name") or ""})
            if r.get("name"):
                known[r["mac"]]["name"] = r["name"]
        for m, d in dhcp._devices().items():
            nm = dev_name(d["id"])
            if d.get("ip"):
                names[d["ip"]] = nm
            known[m] = {"mac": m, "ip": (known.get(m) or {}).get("ip") or d.get("ip") or "", "name": nm}
    except Exception as e:
        print("Werbefilter Namen:", e, flush=True)
    for x in known.values():
        x["mac_f"] = dhcp.mac_fmt(x["mac"])
    return names, sorted(known.values(), key=lambda x: (not x["name"], x["name"].lower(), x["ip"]))


def _warnings():
    """Hinweise, wo der Filter nicht greift (Geraete bekommen einen anderen DNS)."""
    out = []
    try:
        c = dhcp.cfg()
        for sc in dhcp.scopes(c):
            if sc.get("mode") != "on":
                continue
            if sc.get("dns"):
                out.append(f"Netz {sc['name']}: „DNS für Geräte“ ist {sc['dns']} – dort wirkt der Filter nur, "
                           "wenn das die Adresse des Dienstes ist.")
        if c.get("dns2"):
            out.append("„DNS weiter an als zweiten DNS mitgeben“ ist an – Geräte fragen dann teils direkt dort, "
                       "Werbung rutscht durch. Unter Netz ausschalten.")
        if not c.get("dns_on", True):
            out.append("Der DNS-Server des Dienstes ist aus (Einstellungen → Netz → DNS-Server an).")
        if not any(sc.get("mode") == "on" for sc in dhcp.scopes(c)):
            out.append("Pagurus-DHCP vergibt noch keine Adressen – Geräte bekommen den Filter nur, wenn sie "
                       "die Adresse des Dienstes als DNS eingetragen haben.")
    except Exception:
        pass
    return out


def view():
    c, ls, st = cfg(), lstate(), svc_state()
    now = time.time()
    ds = dhcp.state()
    names, known = _client_names()
    alive = bool(st) and now - st.get("ts", 0) < 150
    sver = ds.get("ver") or st.get("ver") or ""
    L = []
    for x in lists(c):
        s = ls.get(x["id"]) or {}
        L.append({**x, "count": s.get("count"), "allow": s.get("allow"), "skipped": s.get("skipped"),
                  "fetched": s.get("fetched"), "changed": s.get("changed"), "err": s.get("err", ""),
                  "tried": s.get("tried")})
    nets = []
    try:
        for sc in dhcp.scopes():
            if sc.get("net"):
                nets.append({"name": sc["name"], "net": str(sc["_n"]) if sc.get("_n") else sc["net"]})
    except Exception:
        pass
    return {"enabled": ENABLED, "cfg": {k: v for k, v in c.items() if k != "lists"}, "lists": L,
            "build": ls.get("_build") or {}, "job": dict(JOB), "svc": st, "alive": alive, "svc_ver": sver,
            "svc_old": bool(sver) and _ver(sver) < SERVICE_MIN, "dhcp_alive": bool(ds) and now - ds.get("ts", 0) < 90,
            "server_ip": ds.get("server_ip") or "", "names": names, "known": known, "nets": nets,
            "warn": _warnings()}


# ======================= API =======================
@router.get("/api/dnsfilter")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False}
    return view()


@router.post("/api/dnsfilter/config")
async def api_cfg(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    c = cfg()
    was_on = c["on"]
    try:
        for k in ("on", "default", "cname", "bypass", "log"):
            if k in d:
                c[k] = bool(d[k])
        if "resp" in d:
            c["resp"] = "nx" if d["resp"] == "nx" else "null"
        if "update_h" in d:
            c["update_h"] = max(1, min(24 * 14, int(float(str(d["update_h"]).replace(",", ".")))))
        for k in ("allow", "block"):
            if k in d:
                c[k] = _domlist(d[k])
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    set_setting("dnsfilter", c)
    write_filter()
    if c["on"] and not was_on:
        kick(why="eingeschaltet")
    return view()


@router.post("/api/dnsfilter/pause")
async def api_pause(request: Request):
    """{min: Minuten} – Filter so lange aus; 0 = weiter."""
    need(request, "admin")
    _on()
    d = await request.json()
    c = cfg()
    m = max(0, min(24 * 60, int(float(d.get("min") or 0))))
    c["pause_until"] = time.time() + m * 60 if m else 0
    set_setting("dnsfilter", c)
    write_filter()
    return view()


def _lid(url):
    return "c" + hashlib.sha1(url.encode()).hexdigest()[:8]


def _url(u):
    u = str(u or "").strip()
    if not re.match(r"^https?://[^\s/]+", u):
        raise ValueError("Adresse muss mit http:// oder https:// beginnen")
    return u[:500]


@router.post("/api/dnsfilter/lists")
async def api_list_add(request: Request):
    """Eigene Liste: {name, url} (Adblock-, Hosts- oder Domain-Format)."""
    need(request, "admin")
    _on()
    d = await request.json()
    c = cfg()
    try:
        url = _url(d.get("url"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if any(x["url"] == url for x in lists(c)):
        raise HTTPException(400, "Diese Liste gibt es schon")
    name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip()[:60] or url.split("//", 1)[1][:60]
    c["lists"].append({"id": _lid(url), "name": name, "url": url, "on": True})
    set_setting("dnsfilter", c)
    write_filter()
    if c["on"]:
        kick(why="Liste hinzugefügt")
    return view()


@router.post("/api/dnsfilter/lists/{lid}")
async def api_list_set(lid: str, request: Request):
    """{on?, name?, url?} – url/name nur bei eigenen Listen."""
    need(request, "admin")
    _on()
    d = await request.json()
    c = cfg()
    x = next((x for x in c["lists"] if x.get("id") == lid), None)
    if not x:
        raise HTTPException(404, "Liste nicht gefunden")
    try:
        if "on" in d:
            x["on"] = bool(d["on"])
        if x.get("url"):
            if "url" in d:
                x["url"] = _url(d["url"])
            if "name" in d:
                x["name"] = re.sub(r"\s+", " ", str(d["name"] or "")).strip()[:60] or x["url"]
    except ValueError as e:
        raise HTTPException(400, str(e))
    set_setting("dnsfilter", c)
    write_filter()
    if c["on"]:
        kick(why="Liste geändert")
    return view()


@router.delete("/api/dnsfilter/lists/{lid}")
def api_list_del(lid: str, request: Request):
    need(request, "admin")
    _on()
    c = cfg()
    x = next((x for x in c["lists"] if x.get("id") == lid), None)
    if not x or not x.get("url"):
        raise HTTPException(400, "Nur eigene Listen lassen sich entfernen (Vorschläge einfach ausschalten)")
    c["lists"] = [y for y in c["lists"] if y.get("id") != lid]
    set_setting("dnsfilter", c)
    try:
        (FDIR / "lists" / f"{lid}.txt").unlink()
    except OSError:
        pass
    write_filter()
    if c["on"]:
        kick(why="Liste entfernt")
    return view()


@router.post("/api/dnsfilter/update")
def api_update(request: Request):
    """Alle eingeschalteten Listen jetzt neu laden."""
    need(request, "admin")
    _on()
    if JOB["running"]:
        raise HTTPException(409, "Die Listen werden gerade geladen")
    kick(force=True, why="von Hand")
    time.sleep(0.3)
    return view()


@router.post("/api/dnsfilter/clients")
async def api_clients(request: Request):
    """{items: [{mac|ip|net, name, on}]} – Geraete/Netze mit eigener Einstellung (ersetzt die Liste)."""
    need(request, "admin")
    _on()
    d = await request.json()
    out, seen = [], set()
    try:
        for r in d.get("items") or []:
            x = {"name": re.sub(r"\s+", " ", str(r.get("name") or "")).strip()[:60], "on": bool(r.get("on"))}
            who = str(r.get("mac") or r.get("ip") or r.get("net") or r.get("who") or "").strip()
            m = dhcp.norm_mac(who) if re.match(r"^[0-9a-fA-F]{2}([:-]?[0-9a-fA-F]{2}){5}$", who) else ""
            if m:
                x["mac"] = m
            elif "/" in who:
                x["net"] = str(ipaddress.ip_network(who, strict=False))
            else:
                x["ip"] = str(ipaddress.IPv4Address(who))
            k = x.get("mac") or x.get("ip") or x.get("net")
            if k in seen:
                continue
            seen.add(k)
            out.append(x)
    except ValueError as e:
        raise HTTPException(400, f"Gerät/Netz: {e}")
    c = cfg()
    c["clients"] = out
    set_setting("dnsfilter", c)
    write_filter()
    return view()


@router.post("/api/dnsfilter/rule")
async def api_rule(request: Request):
    """Schnell aus dem Protokoll: {domain, action: allow|block|unallow|unblock}."""
    need(request, "admin")
    _on()
    d = await request.json()
    dm = dom(d.get("domain"))
    if not dm:
        raise HTTPException(400, "Keine Domain")
    c = cfg()
    a = d.get("action")
    al, bl = set(c.get("allow") or []), set(c.get("block") or [])
    if a == "allow":
        al.add(dm)
        bl.discard(dm)
    elif a == "block":
        bl.add(dm)
        al.discard(dm)
    elif a == "unallow":
        al.discard(dm)
    elif a == "unblock":
        bl.discard(dm)
    else:
        raise HTTPException(400, "action: allow, block, unallow oder unblock")
    c["allow"], c["block"] = sorted(al), sorted(bl)
    set_setting("dnsfilter", c)
    write_filter()
    return view()


def check(name):
    """Warum wird name gesperrt? Sucht in eigenen Regeln und den gespeicherten Listen (auch Unterdomains)."""
    c = cfg()
    parts = name.split(".")
    suf = [".".join(parts[i:]) for i in range(len(parts) - 1)]
    out = {"domain": name, "own_allow": [d for d in suf if d in (c.get("allow") or [])],
           "own_block": [d for d in suf if d in (c.get("block") or [])], "lists": [], "list_allow": []}
    want = set(suf)
    for L in lists(c):
        p = FDIR / "lists" / f"{L['id']}.txt"
        if not p.exists():
            continue
        hit, ex = [], []
        try:
            with open(p, encoding="ascii", errors="ignore") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if line.startswith("@@"):
                        if line[2:] in want:
                            ex.append(line[2:])
                    elif line in want:
                        hit.append(line)
        except OSError:
            continue
        if hit:
            out["lists"].append({"id": L["id"], "name": L["name"], "on": L["on"], "rule": hit})
        if ex:
            out["list_allow"].append({"id": L["id"], "name": L["name"], "on": L["on"], "rule": ex})
    on_lists = [x for x in out["lists"] if x["on"]]
    on_allow = [x for x in out["list_allow"] if x["on"]]
    if out["own_allow"]:
        out["result"] = "erlaubt (eigene Ausnahme)"
    elif out["own_block"]:
        out["result"] = "gesperrt (eigene Sperre)"
    elif on_allow:
        out["result"] = "erlaubt (Ausnahme in " + ", ".join(x["name"] for x in on_allow) + ")"
    elif on_lists:
        out["result"] = "gesperrt (" + ", ".join(x["name"] for x in on_lists) + ")"
    else:
        out["result"] = "nicht gesperrt"
    out["blocked"] = out["result"].startswith("gesperrt")
    return out


@router.get("/api/dnsfilter/check")
async def api_check(request: Request, d: str = ""):
    need(request, "admin")
    _on()
    dm = dom(d)
    if not dm:
        raise HTTPException(400, "Keine Domain")
    import asyncio
    return await asyncio.to_thread(check, dm)


@router.post("/api/dnsfilter/reset")
def api_reset(request: Request):
    """Statistik und Protokoll im Dienst leeren."""
    need(request, "admin")
    _on()
    c = cfg()
    c["reset"] = int(c.get("reset") or 0) + 1
    set_setting("dnsfilter", c)
    write_filter()
    return view()


def status():
    """Kurzstatus fuer andere Teile der Cloud (z. B. Startseite/Sprache): {on, blocked24, q24} oder {}."""
    if not ENABLED:
        return {}
    c, st = cfg(), svc_state()
    return {"on": bool(c["on"]), "paused": float(c.get("pause_until") or 0) > time.time(),
            "q24": st.get("q24", 0), "b24": st.get("b24", 0)}
