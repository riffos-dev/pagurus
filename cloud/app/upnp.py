# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Add-on UPnP-Portfreigaben (IGD, BETA): Einstellungen → UPnP.

Fuer ein eigenes LAN/VLAN, fuer das die Cloud der Router (mit NAT) ist. Der Dienst pagurus-upnp
(docker-compose.upnp.yml, Host-Netz, miniupnpd) liest data/upnp/config.json, schreibt data/upnp/state.json (laeuft,
Schnittstellen, aktive Freigaben) und nimmt Auftraege ueber data/upnp/cmd/ (Freigabe loeschen).
Ohne LAN-Schnittstelle mit Adresse im erlaubten Subnetz startet miniupnpd nicht – dann nur ein Hinweis.
secure_mode ist immer an: ein Geraet darf nur auf sich selbst weiterleiten. Erlaubt sind nur das gewaehlte Subnetz
und der Portbereich (passend zur Weiterleitung am Internet-Router).
Meldungen (Art „upnp“): neue Freigabe (abschaltbar).
"""
import asyncio
import ipaddress
import json
import os
import re
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import DATA, alert, set_setting, setting

ENABLED = os.environ.get("UPNP", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
DIR = DATA / "upnp"
CFG_F = DIR / "config.json"
STATE_F = DIR / "state.json"
CMD_D = DIR / "cmd"
router = APIRouter()
_lock = threading.RLock()
DEFAULTS = {"enabled": False, "lan_if": "", "ext_if": "", "subnet": "", "ports": "20000-20999", "max_hours": 24,
            "natpmp": False, "nat": True, "notify": True, "ext_ip": "", "stun": "stun.sipgate.net:3478"}
IF_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,15}$")
HOSTPORT_RE = re.compile(r"^[A-Za-z0-9.\-]{1,253}(:\d{1,5})?$")


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Add-on UPnP ist nicht installiert (Einstellungen → Plugins)")


def cfg():
    c = dict(DEFAULTS)
    c.update(setting("upnp") or {})
    return c


def write_config(c=None):
    c = c or cfg()
    out = {"rev": int(time.time() * 1000), **{k: c.get(k) for k in DEFAULTS if k != "notify"}}
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = CFG_F.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=1))
        tmp.replace(CFG_F)
    except OSError as e:
        print("UPnP: config.json:", e, flush=True)


def state():
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def alive(st=None):
    st = st if st is not None else state()
    return bool(st) and time.time() - float(st.get("ts") or 0) < 45


def send(d):
    if not alive():
        raise HTTPException(409, "Der UPnP-Dienst läuft nicht (Container pagurus-upnp). In PuTTY im Ordner cloud: "
                                 "docker compose up -d --build upnp")
    CMD_D.mkdir(parents=True, exist_ok=True)
    cid = f"{int(time.time() * 1000)}{threading.get_ident() % 1000:03d}"
    tmp = CMD_D / f".{cid}.tmp"
    tmp.write_text(json.dumps(d))
    tmp.replace(CMD_D / f"{cid}.json")


# ======================= Meldungen =======================
_known = {"init": False, "keys": set()}


def check(c=None, st=None):
    c, st = c or cfg(), st if st is not None else state()
    if not alive(st):
        return
    maps = st.get("maps") or []
    keys = {f"{m['proto']}:{m['ext']}" for m in maps}
    if _known["init"]:
        for m in maps:
            k = f"{m['proto']}:{m['ext']}"
            if k not in _known["keys"]:
                alert(f"upnp:{k}", "upnp", f"UPnP: neue Freigabe {m['proto']} {m['ext']} → {m['ip']}:{m['port']}"
                      + (f" („{m['desc']}“)" if m.get("desc") else ""), push=bool(c.get("notify", True)),
                      title="UPnP", prio=3)
    _known.update(init=True, keys=keys)


def _loop():
    time.sleep(15)
    write_config()
    while True:
        try:
            check()
        except Exception as e:
            print("UPnP:", e, flush=True)
        time.sleep(10)


def start(bus_obj=None):
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= Ansicht + API =======================
def view():
    c, st = cfg(), state()
    ok = alive(st)
    return {"settings": c, "alive": ok, "beta": True,
            "state": {k: st.get(k) for k in ("status", "running", "reason", "err", "iface_ok", "iptables",
                                               "miniupnpd_iptables", "version", "ts", "public_ip", "public_src",
                                               "public_err")},
            "maps": st.get("maps") or [] if ok else [], "ifaces": st.get("ifaces") or []}


@router.get("/api/upnp")
def api_view(request: Request):
    _on()
    need(request, "admin")
    return view()


def _clean(d, c):
    out = dict(c)
    for k in ("enabled", "natpmp", "nat", "notify"):
        if k in d:
            out[k] = bool(d[k])
    for k in ("lan_if", "ext_if"):
        if k in d:
            v = str(d[k] or "").strip()
            if v and not IF_RE.match(v):
                raise HTTPException(400, f"Schnittstelle „{v}“ ungültig")
            out[k] = v
    if "subnet" in d:
        v = str(d["subnet"] or "").strip()
        if v:
            try:
                n = ipaddress.ip_network(v, strict=False)
            except ValueError:
                raise HTTPException(400, "Subnetz z. B. 192.168.77.0/24")
            if n.version != 4 or n.prefixlen < 16:
                raise HTTPException(400, "Subnetz: IPv4, höchstens /16")
            v = str(n)
        out["subnet"] = v
    if "ports" in d:
        m = re.match(r"^\s*(\d{1,5})\s*(?:[-–]\s*(\d{1,5}))?\s*$", str(d["ports"] or ""))
        a, b = (int(m.group(1)), int(m.group(2) or m.group(1))) if m else (0, 0)
        if not (1024 <= a <= b <= 65535):
            raise HTTPException(400, "Portbereich z. B. 20000-20999 (ab 1024)")
        out["ports"] = f"{a}-{b}"
    if "max_hours" in d:
        out["max_hours"] = max(0, min(24 * 365, int(d["max_hours"] or 0)))
    if "ext_ip" in d:
        v = str(d["ext_ip"] or "").strip()
        if v:
            try:
                if ipaddress.ip_address(v).version != 4:
                    raise ValueError
            except ValueError:
                raise HTTPException(400, "Öffentliche Adresse: IPv4 oder leer (= automatisch per STUN)")
        out["ext_ip"] = v
    if "stun" in d:
        v = str(d["stun"] or "").strip() or DEFAULTS["stun"]
        if not HOSTPORT_RE.match(v):
            raise HTTPException(400, "STUN-Server: Name:Port")
        out["stun"] = v
    if out["enabled"] and not (out["lan_if"] and out["ext_if"] and out["subnet"]):
        raise HTTPException(400, "Zum Einschalten LAN-Schnittstelle, Uplink und Subnetz eintragen")
    return out


@router.post("/api/upnp/settings")
async def api_settings(request: Request):
    _on()
    need(request, "admin")
    d = await request.json()
    with _lock:
        c = _clean(d, cfg())
        set_setting("upnp", c)
        write_config(c)
    return view()


@router.post("/api/upnp/delete")
async def api_delete(request: Request):
    _on()
    need(request, "admin")
    d = await request.json()
    if d.get("all"):
        send({"act": "clear"})
    else:
        proto = str(d.get("proto") or "").upper()
        try:
            ext = int(d.get("ext") or 0)
        except (TypeError, ValueError):
            ext = 0
        if proto not in ("TCP", "UDP") or not 1 <= ext <= 65535:
            raise HTTPException(400, "Freigabe: Protokoll und Port")
        send({"act": "delete", "proto": proto, "ext": ext})
    for _ in range(16):                    # bis der Dienst die Freigabe entfernt und state.json neu geschrieben hat
        await asyncio.sleep(0.5)
        ms = state().get("maps") or []
        if d.get("all") and not ms or not d.get("all") and not any(
                m["proto"] == proto and m["ext"] == ext for m in ms):
            break
    return view()
