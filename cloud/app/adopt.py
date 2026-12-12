# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Frisch geflashte Pagurus-Geraete finden und mit einem Klick einbinden („Adopt“).

Suche: /shelly auf allen Adressen der eingestellten Netze (Standard: Netz der Cloud als /24), im Hintergrund alle
10 Minuten und auf Knopfdruck. Pagurus erkennt man an der ID pagurus-/hermit-<variante>-<mac> bzw. an fw_id.
Einbinden: MQTT auf den Broker der Cloud (Benutzer/Passwort aus der .env, Prefix = Geraete-ID), Name,
Raum, Alexa (bei Tuer/Schloss aus), optional Taster-Modus, Grundeinstellungen von einer Vorlage
(Zeitzone, Zeitserver, LED, Auto-Update). Danach meldet sich das Geraet von selbst per MQTT.
"""
import concurrent.futures as cf
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, HTTPException, Request

from core import alert, q, set_setting, setting

router = APIRouter()
DOOR_RE = re.compile(r"t(ü|ue)r|schlo(ss|ß)|falle|\btor\b|garage|door|lock|öffner|oeffner", re.I)
STATE = {"ts": 0, "running": False, "found": [], "err": "", "notified": set()}
_lock = threading.Lock()


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


_OWN = {"ts": 0, "net": ""}
_HOME = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def _lan_ip(v):
    """IPv4 aus „1.2.3.4“ oder „1.2.3.4:1883“, nur Heimnetz-Adressen (10.x, 172.16–31.x, 192.168.x)."""
    v = str(v or "").strip()
    if v.count(":") == 1:
        v = v.split(":")[0]
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return None
    return ip if ip.version == 4 and any(ip in n for n in _HOME) else None


def own_net():
    """Netz der Cloud als /24: aus PUBLIC_BROKER bzw. der hier eingetragenen Broker-Adresse, sonst aus der
    eigenen Adresse (Weg ins Internet, nicht im Docker-Container), sonst FRITZ!Box-Standard 192.168.178.0/24."""
    if time.time() - _OWN["ts"] < 600 and _OWN["net"]:
        return _OWN["net"]
    ip = _lan_ip(os.environ.get("PUBLIC_BROKER", "")) or _lan_ip((setting("adopt") or {}).get("broker"))
    if not ip and not os.path.exists("/.dockerenv"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))     # sendet nichts, waehlt nur die ausgehende Adresse
                ip = _lan_ip(s.getsockname()[0])
        except OSError:
            ip = None
    net = str(ipaddress.ip_network(f"{ip}/24", strict=False)) if ip else "192.168.178.0/24"
    _OWN.update(ts=time.time(), net=net)
    return net


def cfg():
    c = setting("adopt") or {}
    return {"nets": (c.get("nets") or "").strip() or own_net(), "template": c.get("template", ""),
            "broker": c.get("broker") or "", "auto": c.get("auto", True)}


def _keep_old_defaults():
    """Bis Cloud 1.71.2 waren 192.168.3.0/24 und Vorlage 192.168.3.240 fest vorgegeben. Eine bestehende Anlage
    mit Geraeten in diesem Netz behaelt beides, soweit nichts Eigenes eingetragen ist; neue Anlagen nehmen
    das eigene Netz. Laeuft einmal."""
    c = setting("adopt") or {}
    if c.get("defaults") == 2:
        return
    ips = {str(r["ip"]).split(":")[0] for r in q("SELECT ip FROM devices WHERE ip IS NOT NULL AND ip != ''")}
    old = ipaddress.ip_network("192.168.3.0/24")
    in_old = any((a := _lan_ip(i)) is not None and a in old for i in ips)
    if not (c.get("nets") or "").strip() and in_old:
        c["nets"] = "192.168.3.0/24"
    if "template" not in c and in_old:
        c["template"] = "192.168.3.240"
    c["defaults"] = 2
    set_setting("adopt", c)


def broker():
    b = os.environ.get("PUBLIC_BROKER", "") or cfg()["broker"]
    if not b:
        raise RuntimeError("Broker-Adresse fehlt (PUBLIC_BROKER in .env oder hier eintragen)")
    return b if ":" in b else b + ":1883"


# ======================= HTTP/RPC zum Geraet =======================
def _digest(header, password, uri, method):
    parts = {}
    for item in re.findall(r'(\w+)=("[^"]*"|[^,]+)', header):
        parts[item[0].lower()] = item[1].strip('"')
    algo = parts.get("algorithm", "MD5").upper()
    h = (lambda s: hashlib.sha256(s.encode()).hexdigest()) if "SHA-256" in algo else \
        (lambda s: hashlib.md5(s.encode()).hexdigest())
    realm, nonce = parts.get("realm", ""), parts.get("nonce", "")
    cnonce, nc = secrets.token_hex(8), "00000001"
    resp = h(f"{h(f'admin:{realm}:{password}')}:{nonce}:{nc}:{cnonce}:auth:{h(f'{method}:{uri}')}")
    s = (f'Digest username="admin", realm="{realm}", nonce="{nonce}", uri="{uri}", '
         f'response="{resp}", qop=auth, nc={nc}, cnonce="{cnonce}"')
    if "algorithm" in parts:
        s += f", algorithm={parts['algorithm']}"
    if "opaque" in parts:
        s += f', opaque="{parts["opaque"]}"'
    return s


def rpc(ip, method, params=None, password="", timeout=6):
    body = json.dumps({"id": 1, "method": method, "params": params or {}}, ensure_ascii=False).encode()

    def send(auth=None):
        req = urllib.request.Request(f"http://{ip}/rpc", data=body, headers={"Content-Type": "application/json"})
        if auth:
            req.add_header("Authorization", auth)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")

    try:
        d = send()
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise RuntimeError(f"HTTP {e.code}")
        if not password:
            raise RuntimeError("Gerät hat ein Passwort – bitte angeben")
        try:
            d = send(_digest(e.headers.get("WWW-Authenticate", ""), password, "/rpc", "POST"))
        except urllib.error.HTTPError as e2:
            raise RuntimeError("Passwort falsch" if e2.code == 401 else f"HTTP {e2.code}")
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"nicht erreichbar ({getattr(e, 'reason', e)})")
    if isinstance(d, dict) and "error" in d:
        raise RuntimeError(d["error"].get("message") or str(d["error"]))
    return d.get("result") if isinstance(d, dict) and "result" in d else d


def is_pagurus(sh):
    did = str(sh.get("id") or "")
    fw = str(sh.get("fw_id") or "")
    return did.startswith(("pagurus-", "hermit-")) or fw.startswith(("hermit-os", "pagurus-os")) or fw.endswith("-pagurus")


def family(sh):
    return "esp32" if str(sh.get("fw_id") or "").endswith("-pagurus") else "esp8266"


# ======================= Suche =======================
def ips_from(nets):
    out = []
    for net in re.split(r"[,\s;]+", (nets or "").strip()):
        if not net:
            continue
        if "/" in net:
            n = ipaddress.ip_network(net, strict=False)
            if n.num_addresses > 1024:
                raise ValueError(f"{net}: höchstens /22 (1024 Adressen)")
            out += [str(i) for i in n.hosts()]
        elif "-" in net:
            a, b = net.split("-", 1)
            base = ipaddress.ip_address(a)
            end = ipaddress.ip_address(b if "." in b else a.rsplit(".", 1)[0] + "." + b)
            if end < base or int(end) - int(base) > 1024:
                raise ValueError(f"{net}: Bereich ungültig")
            out += [str(ipaddress.ip_address(i)) for i in range(int(base), int(end) + 1)]
        else:
            out.append(str(ipaddress.ip_address(net)))
    if len(out) > 4096:
        raise ValueError("Zu viele Adressen (höchstens 4096)")
    return list(dict.fromkeys(out))


def probe(ip, brk):
    try:
        with urllib.request.urlopen(f"http://{ip}/shelly", timeout=1.5) as r:
            sh = json.loads(r.read())
    except Exception:
        return None
    if not isinstance(sh, dict) or not is_pagurus(sh):
        return None
    did = sh.get("id") or ""
    row = q("SELECT name, room, online FROM devices WHERE id=?", (did,), one=True)
    d = {"ip": ip, "id": did, "model": sh.get("model") or "", "app": sh.get("app") or "", "ver": sh.get("ver") or "",
         "name": sh.get("name") or "", "auth": bool(sh.get("auth_en") or sh.get("auth")), "fam": family(sh),
         "known": bool(row), "online": bool(row and row["online"]), "room": row["room"] if row else "",
         "mqtt": None, "alexa": None}
    if row and row["online"]:
        d["state"] = "verbunden"                 # meldet sich schon per MQTT: Geraet nicht weiter belasten
        return d
    if d["auth"]:
        d["state"] = "neu"
        d["note"] = "Passwort gesetzt"
        return d
    try:
        m = rpc(ip, "MQTT.GetConfig", timeout=4) or {}
        d["mqtt"] = {"enable": bool(m.get("enable")), "server": m.get("server") or ""}
    except Exception:
        pass
    try:
        d["alexa"] = (rpc(ip, "Alexa.GetConfig", timeout=3) or {}).get("mode")
    except Exception:
        d["alexa"] = None                        # Messfirmware, Rollladen, RF, ESP32: kein Alexa
    mq = d["mqtt"] or {}
    if mq.get("enable") and mq.get("server") == brk:
        d["state"] = "verbunden" if row else "wartet"   # MQTT steht, Geraet hat sich nur noch nicht gemeldet
    elif mq.get("enable") and mq.get("server"):
        d["state"] = "anderer Broker"
    else:
        d["state"] = "neu"
    return d


def scan(nets=None):
    with _lock:
        if STATE["running"]:
            raise RuntimeError("Suche läuft schon")
        STATE["running"] = True
    try:
        ips = ips_from(nets or cfg()["nets"])
        try:
            brk = broker()
        except RuntimeError:
            brk = ""
        with cf.ThreadPoolExecutor(64) as ex:
            found = [r for r in ex.map(lambda ip: probe(ip, brk), ips) if r]
        found.sort(key=lambda x: int(ipaddress.ip_address(x["ip"])))
        STATE.update(found=found, ts=time.time(), err="")
        for d in found:                          # einmal melden, wenn ein neues Geraet auftaucht
            if d["state"] in ("neu", "anderer Broker") and d["id"] not in STATE["notified"]:
                STATE["notified"].add(d["id"])
                alert(d["id"], "adopt", f"Neues Pagurus-Gerät gefunden: {d['name'] or d['model'] or d['id']} "
                                        f"({d['ip']}) – unter Geräte → „Einbinden“ übernehmen.")
        return found
    except Exception as e:
        STATE["err"] = str(e)
        raise
    finally:
        STATE["running"] = False


def loop():
    time.sleep(60)
    while True:
        try:
            if cfg()["auto"]:
                scan()
        except Exception as e:
            print("Adopt-Suche:", e, flush=True)
        time.sleep(600)


def start():
    try:
        _keep_old_defaults()
    except Exception as e:
        print("Adopt-Vorgaben:", e, flush=True)
    for r in q("SELECT id FROM devices WHERE id LIKE 'hermit-%' OR id LIKE 'pagurus-%'"):
        STATE["notified"].add(r["id"])           # bekannte Geraete nie als neu melden
    threading.Thread(target=loop, daemon=True).start()


# ======================= Einbinden =======================
def _template_sys(tpl_ip, fam, password):
    """Grundeinstellungen der Vorlage (Zeitzone, Zeitserver, LED, Auto-Update) fuer Sys.SetConfig."""
    if not tpl_ip:
        return None
    try:
        c = rpc(tpl_ip, "Sys.GetConfig", password=password, timeout=4) or {}
    except Exception:
        return None
    out = {}
    if fam == "esp8266":
        if (c.get("location") or {}).get("tz"):
            out["location"] = {"tz": c["location"]["tz"]}
        if (c.get("sntp") or {}).get("server"):
            out["sntp"] = {"server": c["sntp"]["server"]}
        if isinstance((c.get("ui") or {}).get("led"), bool):
            out["ui"] = {"led": c["ui"]["led"]}
        u = c.get("updates") or {}
        upd = {k: u[k] for k in ("mode", "hour") if u.get(k) is not None}
        if upd:
            out["updates"] = upd
    else:
        u = c.get("update") or c.get("updates") or {}
        if u.get("mode"):
            out["update"] = {"mode": u["mode"]}
    return out or None


def adopt(ip, name="", room="", alexa="keep", door=False, push=0.0, push_label="", password="", force=False):
    try:
        with urllib.request.urlopen(f"http://{ip}/shelly", timeout=4) as r:
            sh = json.loads(r.read())
    except Exception as e:
        raise RuntimeError(f"{ip} nicht erreichbar ({e})")
    if not is_pagurus(sh):
        raise RuntimeError("Kein Pagurus-Gerät (für Original-Shelly: „Shelly Gen2+ anbinden“)")
    did, fam = sh["id"], family(sh)
    brk = broker()
    steps = []
    cur = rpc(ip, "MQTT.GetConfig", password=password) or {}
    if cur.get("enable") and cur.get("server") and cur.get("server") != brk and not force:
        raise RuntimeError(f"MQTT ist schon auf {cur.get('server')} eingestellt – mit „trotzdem umstellen“ ersetzen.")
    t = cfg()["template"]
    if t and t != ip:
        sysc = _template_sys(t, fam, password)
        if sysc:
            try:
                rpc(ip, "Sys.SetConfig", {"config": sysc}, password=password)
                steps.append("Vorlage")
            except Exception as e:
                steps.append(f"Vorlage fehlgeschlagen ({e})")
    if name:
        rpc(ip, "Sys.SetConfig", {"config": {"device": {"name": name}}}, password=password)
        steps.append("Name")
    if door:
        alexa = "off"
    if alexa in ("off", "hue", "wemo"):
        try:
            rpc(ip, "Alexa.SetConfig", {"config": {"mode": alexa}}, password=password)
            steps.append(f"Alexa {'aus' if alexa == 'off' else alexa}")
        except Exception:
            pass                                 # Firmware ohne Alexa
    mq = {"enable": True, "server": brk, "client_id": did, "topic_prefix": did, "rpc_ntf": True, "status_ntf": True}
    if os.environ.get("MQTT_USER"):
        mq["user"] = os.environ["MQTT_USER"]
        mq["pass"] = os.environ.get("MQTT_PASS", "")
    rpc(ip, "MQTT.SetConfig", {"config": mq}, password=password)
    steps.append("MQTT")
    from bus import ensure                    # legt an – oder uebernimmt den alten Eintrag (hermit-…, shellyht-…)
    ensure(did)
    q("""UPDATE devices SET ip=?, model=COALESCE(model, ?), app=COALESCE(app, ?), gen=2, ver=COALESCE(ver, ?),
         mac=COALESCE(mac, ?), name=COALESCE(NULLIF(?, ''), NULLIF(name, ''), ?) WHERE id=?""",
      (ip, sh.get("model"), sh.get("app"), sh.get("ver"), sh.get("mac"), name, sh.get("name"), did))
    if room:
        q("UPDATE devices SET room=? WHERE id=?", (room, did))
    if push:
        q("UPDATE devices SET push=?, push_label=? WHERE id=?",
          (max(0.1, min(60.0, float(push))), (push_label or "Öffnen")[:20], did))
    STATE["notified"].add(did)
    for d in STATE["found"]:
        if d["id"] == did:
            d.update(state="wartet", known=True, name=name or d["name"], room=room or d.get("room", ""))
    return {"id": did, "steps": steps}


# ======================= API =======================
@router.get("/api/adopt")
def adopt_get(request: Request):
    need(request, "admin")
    c = cfg()
    c["nets_set"] = ((setting("adopt") or {}).get("nets") or "").strip()   # leer = automatisch
    c["nets_auto"] = own_net()
    c["broker_env"] = os.environ.get("PUBLIC_BROKER", "")
    c["mqtt_user"] = os.environ.get("MQTT_USER", "")
    return {"cfg": c, "ts": STATE["ts"], "running": STATE["running"], "err": STATE["err"], "found": STATE["found"]}


@router.get("/api/adopt/count")
def adopt_count():
    return {"new": sum(1 for d in STATE["found"] if d["state"] in ("neu", "anderer Broker"))}


@router.post("/api/adopt/config")
async def adopt_config(request: Request):
    need(request, "admin")
    d = await request.json()
    c = setting("adopt") or {}
    if "nets" in d:
        try:
            ips_from(d["nets"])
        except ValueError as e:
            raise HTTPException(400, str(e))
        c["nets"] = str(d["nets"]).strip()
    for k in ("template", "broker"):
        if k in d:
            c[k] = str(d[k] or "").strip()
    if "auto" in d:
        c["auto"] = bool(d["auto"])
    set_setting("adopt", c)
    _OWN["ts"] = 0
    return adopt_get(request)


@router.post("/api/adopt/scan")
async def adopt_scan(request: Request):
    import asyncio
    need(request, "admin")
    d = await request.json()
    try:
        await asyncio.to_thread(scan, d.get("nets") or None)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    return adopt_get(request)


@router.post("/api/adopt/device")
async def adopt_device(request: Request):
    import asyncio
    need(request, "admin")
    d = await request.json()
    try:
        push = float(d.get("push") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "Taster-Dauer ungültig")
    try:
        return await asyncio.to_thread(
            adopt, str(d.get("ip", "")).strip(), str(d.get("name") or "").strip(), str(d.get("room") or "").strip(),
            str(d.get("alexa") or "keep"), bool(d.get("door")), push, str(d.get("push_label") or ""),
            d.get("password") or "", bool(d.get("force")))
    except Exception as e:
        raise HTTPException(400, str(e))
