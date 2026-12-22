# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Denon-/Marantz-AV-Receiver lokal im Netz, ohne Cloud des Herstellers.

Receiver: HTTP-Schnittstelle der Denon-App auf Port 8080 (aeltere Geraete: 80)
- Zustand: /goform/formMainZone_MainZoneXmlStatusLite.xml (Power, Eingang, Lautstaerke, Stumm)
- Befehle: /goform/formiPhoneAppDirect.xml?<Befehl> (PWON, PWSTANDBY, MV45, MVUP, MUON, SITV, MSMOVIE …)
- Erkennung: /goform/Deviceinfo.xml (Modell, MAC)
- Klangmodus: POST /goform/AppCommand.xml GetSurroundModeStatus (Modelle ab 2016; die vollen MainZoneXml-Seiten
  liefern beim AVR-S750H 403). Der Text braucht Zeilenumbrueche, sonst antwortet der Receiver mit leerem <rx>.
- Bluetooth und USB laufen bei HEOS-Receivern ueber das Netzwerkmodul und werden als NET gemeldet. Hat die Cloud
  BT/USB gewaehlt, zeigt sie das an, bis der Receiver einen anderen Eingang meldet oder HEOS wieder spielt.
HEOS (Netzwerk-Player im Receiver): HEOS CLI, TCP-Port 1255, eine Zeile JSON je Antwort
- was gerade laeuft, Play/Pause/Weiter/Zurueck, HEOS-Favoriten abspielen (browse/play_preset)

Geraete heissen denon-<MAC> mit switch:0 (an = Receiver an, aus = Standby). Damit gehen Oberflaeche, Zeitplaene,
Regeln, Szenen, Wandtafel und die Matter-Bridge ohne Sonderweg. Lautstaerke, Eingang, Klangmodus und HEOS ueber
/api/denon/<dev>/set. Lautstaerke wie am Geraet absolut 0–98 (80 = 0 dB), nach oben begrenzt durch max_vol.
Einbinden per IP unter Einstellungen → Geraete → Denon. Abschaltbar wie ein Add-on: DENON=0 in der .env.
"""
import ipaddress
import json
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, HTTPException, Request

from core import alert, dev_name, q, set_setting, setting

ENABLED = os.environ.get("DENON", "1").strip().lower() not in ("0", "false", "no", "off", "aus")
HEOS_PORT = 1255
router = APIRouter()
BUS = None
STATE = {"last": 0, "err": ""}
_miss = {}
_pending = {}                  # dev -> (status, Zeit): gerade gesetzt, Receiver meldet evtl. noch den alten Stand
_seen = {}
_fav = {}                      # mac -> (Zeit, [[nr, name], …])
_no_ac = {}                    # mac -> Zeit: AppCommand (Klangmodus) ging nicht, spaeter neu versuchen
_cfg_lock = threading.RLock()
_heos_lock = threading.Lock()
_wake = threading.Event()
HOLD_S = 4
MISS_OFFLINE = 3
FAV_TTL = 600

# Eingangs-Code (SI…) -> Anzeige. Der Receiver meldet den Code, ggf. umbenannt in der Denon-App – das zeigen wir an.
INPUTS = [("TV", "TV"), ("SAT/CBL", "CBL/SAT"), ("BD", "Blu-ray"), ("DVD", "DVD"), ("GAME", "Spiel"),
          ("MPLAY", "Media Player"), ("AUX1", "AUX"), ("NET", "HEOS Musik"), ("BT", "Bluetooth"),
          ("TUNER", "Radio (UKW)"), ("PHONO", "Phono"), ("USB/IPOD", "USB")]
MODES = [("MOVIE", "Film"), ("MUSIC", "Musik"), ("GAME", "Spiel"), ("DIRECT", "Direct"), ("STEREO", "Stereo"),
         ("AUTO", "Auto"), ("DOLBY DIGITAL", "Dolby"), ("DTS SURROUND", "DTS"), ("MCH STEREO", "Mehrkanal-Stereo"),
         ("VIRTUAL", "Virtual")]
HEOS_ACT = {"play": "play", "pause": "pause", "stop": "stop"}


class DenonError(RuntimeError):
    pass


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def cfg():
    c = setting("denon") or {}
    c.setdefault("poll", 5)
    c.setdefault("max_vol", 70)                 # hoechste Lautstaerke, die die Cloud einstellt (0–98)
    c.setdefault("devices", {})                 # mac -> {ip, port, model, heos_pid}
    c.setdefault("ignore", [])                  # MACs geloeschter Geraete
    return c


def _save(c):
    set_setting("denon", c)


def dev_id(mac):
    return "denon-" + mac.lower()


def is_denon(dev):
    return str(dev or "").split("~")[0].startswith("denon-")


# ======================= Receiver (HTTP) =======================
def _http(ip, port, path, timeout=3.0):
    with urllib.request.urlopen(f"http://{ip}:{port}{path}", timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _xml(text, tag):
    m = re.search(rf"<{tag}>\s*<value>([^<]*)</value>", text) or re.search(rf"<{tag}>([^<]*)</{tag}>", text)
    return m.group(1).strip() if m else None


def probe(ip):
    """Receiver unter ip pruefen. Liefert {mac, model, port} oder wirft DenonError."""
    last = None
    for port in (8080, 80):
        try:
            t = _http(ip, port, "/goform/Deviceinfo.xml")
        except Exception as e:
            last = e
            continue
        mac = (_xml(t, "MacAddress") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{12}", mac):
            continue
        model = (_xml(t, "ModelName") or _xml(t, "ManualModelName") or "").lstrip("*").strip() or "AV-Receiver"
        brand = "Marantz" if _xml(t, "BrandCode") == "1" else "Denon"
        return {"mac": mac, "model": f"{brand} {model}", "port": port}
    raise DenonError(f"Unter {ip} antwortet kein Denon-/Marantz-Receiver (Port 8080/80)" + (f": {last}" if last else ""))


def _read(d):
    t = _http(d["ip"], d.get("port", 8080), "/goform/formMainZone_MainZoneXmlStatusLite.xml")
    power = (_xml(t, "Power") or "").upper()
    if not power:
        raise DenonError("Unerwartete Antwort")
    st = {"output": power == "ON", "input": _xml(t, "InputFuncSelect"), "mute": (_xml(t, "Mute") or "").lower() == "on"}
    try:
        st["db"] = float(_xml(t, "MasterVolume"))
        st["volume"] = max(0, min(98, round(st["db"] + 80)))
    except (TypeError, ValueError):
        pass
    return st


def _cmd(d, cmd):
    _http(d["ip"], d.get("port", 8080), "/goform/formiPhoneAppDirect.xml?" + urllib.parse.quote(cmd, safe="/?"))


def _surround(d):
    """Aktueller Klangmodus als Text, z. B. "Stereo" oder "Dolby Audio - Dolby Surround"."""
    body = b'<?xml version="1.0" encoding="utf-8"?>\n<tx>\n<cmd id="1">GetSurroundModeStatus</cmd>\n</tx>\n'
    req = urllib.request.Request(f"http://{d['ip']}:{d.get('port', 8080)}/goform/AppCommand.xml", data=body)
    with urllib.request.urlopen(req, timeout=3.0) as r:
        t = r.read().decode("utf-8", "replace")
    m = re.search(r"<surround>([^<]*)</surround>", t)
    if not m:
        raise DenonError("Klangmodus nicht lesbar")
    return m.group(1).strip() or None


NET_AS = ("BT", "USB/IPOD")    # laufen ueber das HEOS-Modul, Receiver meldet NET


def _set_net_as(mac, code):
    with _cfg_lock:
        c = cfg()
        d = c["devices"].get(mac)
        if d is None or d.get("net_as") == code:
            return
        if code:
            d["net_as"] = code
        else:
            d.pop("net_as", None)
        _save(c)


# ======================= HEOS (TCP 1255) =======================
def _heos(ip, *cmds, timeout=4.0):
    """HEOS-CLI-Befehle nacheinander auf einer Verbindung. Liefert die Antworten (dict je Befehl)."""
    out = []
    with _heos_lock, socket.create_connection((ip, HEOS_PORT), timeout) as s:
        f = s.makefile("rb")
        for c in cmds:
            s.sendall((c + "\r\n").encode())
            while True:
                line = f.readline()
                if not line:
                    raise DenonError("HEOS: Verbindung beendet")
                line = line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                r = json.loads(line)
                h = r.get("heos") or {}
                if "under process" in str(h.get("message")) or str(h.get("command", "")).startswith("event/"):
                    continue
                out.append(r)
                break
    return out


def _msg(r):
    return dict(urllib.parse.parse_qsl(str((r.get("heos") or {}).get("message") or "")))


def _pid(mac, d):
    if d.get("heos_pid") is not None:
        return d["heos_pid"]
    r = _heos(d["ip"], "heos://player/get_players")[0]
    pl = [p for p in r.get("payload") or [] if p.get("ip") == d["ip"]] or r.get("payload") or []
    if not pl:
        raise DenonError("HEOS: kein Player gefunden")
    pid = pl[0]["pid"]
    with _cfg_lock:
        c = cfg()
        if mac in c["devices"]:
            c["devices"][mac]["heos_pid"] = pid
            _save(c)
    d["heos_pid"] = pid
    return pid


def _heos_status(mac, d):
    pid = _pid(mac, d)
    a, b = _heos(d["ip"], f"heos://player/get_play_state?pid={pid}", f"heos://player/get_now_playing_media?pid={pid}")
    m = b.get("payload") or {}
    title = m.get("song") if m.get("type") != "station" else (m.get("station") or m.get("song"))
    if m.get("type") == "station" and m.get("artist") and m.get("song"):
        title = f"{m['station']} – {m['artist']}: {m['song']}"
    elif m.get("artist") and m.get("song"):
        title = f"{m['artist']} – {m['song']}"
    return {"state": _msg(a).get("state"), "title": title or None, "image": m.get("image_url") or None}


def favorites(mac, d, fresh=False):
    t, lst = _fav.get(mac, (0, []))
    if fresh or time.time() - t > FAV_TTL:
        r = _heos(d["ip"], "heos://browse/browse?sid=1028")[0]
        lst = [[i + 1, urllib.parse.unquote(x.get("name") or f"Favorit {i + 1}")] for i, x in enumerate(r.get("payload") or [])]
        _fav[mac] = (time.time(), lst)
    return lst


# ======================= Abfrage =======================
def _row(mac, d, c):
    import bus
    if mac in c["ignore"]:
        return None
    dev = dev_id(mac)
    if not bus.known(dev):
        bus.ensure(dev)
        q("UPDATE devices SET comp='switch:0', app='Denon', gen=0, name=COALESCE(NULLIF(name,''), ?) WHERE id=?",
          (d.get("model") or "AV-Receiver", dev))
        alert(dev, "info", f"{d.get('model') or 'AV-Receiver'} unter {d['ip']} eingebunden", push=False)
    q("UPDATE devices SET model=?, mac=?, ip=?, info=? WHERE id=?",
      (d.get("model"), mac, d["ip"], json.dumps({"denon": True, "mac": mac}), dev))
    return dev


def _view_st(st, c):
    st["denon"] = {"inputs": [list(x) for x in INPUTS], "modes": [list(x) for x in MODES], "max_vol": c["max_vol"]}
    return st


def poll_once():
    import bus
    c = cfg()
    for mac, d in list(c["devices"].items()):
        if mac in c["ignore"] or not d.get("ip"):
            continue
        dev = dev_id(mac)
        try:
            st = _read(d)
        except Exception:
            n = _miss[dev] = _miss.get(dev, 0) + 1
            if n == MISS_OFFLINE and bus.known(dev):
                bus.seen(dev, online=False)
            continue
        _miss.pop(dev, None)
        if not bus.known(dev) and _row(mac, d, c) is None:
            continue
        if st["output"] and st.get("input") == "NET":
            try:
                st["heos"] = _heos_status(mac, d)
            except Exception as e:
                st["heos"] = {"err": str(e)[:120]}
        else:
            st["heos"] = None
        na = d.get("net_as")
        if na and st.get("input") not in (None, "NET"):
            _set_net_as(mac, None)              # Receiver steht jetzt auf einem anderen Eingang
        elif na and st["output"] and st.get("input") == "NET":
            if (st["heos"] or {}).get("state") == "play":
                _set_net_as(mac, None)          # HEOS spielt wieder (z. B. aus der HEOS-App gestartet)
            else:
                st["input"], st["heos"] = na, None
        if st["output"] and time.time() - _no_ac.get(mac, 0) > 600:
            try:
                st["surround"] = _surround(d)
                _no_ac.pop(mac, None)
            except Exception:
                _no_ac[mac] = time.time()
        p = _pending.get(dev)
        if p:
            if time.time() - p[1] > HOLD_S or all(st.get(k) == v for k, v in p[0].items()):
                _pending.pop(dev, None)
            else:
                st.update(p[0])
        row = q("SELECT status, online FROM devices WHERE id=?", (dev,), one=True)
        old = json.loads(row["status"] or "{}")
        _view_st(st, c)
        if not row["online"] or any(old.get(k) != v for k, v in st.items()):
            bus.set_status(dev, "switch:0", st, merge=True)
            _seen[dev] = time.time()
        elif time.time() - _seen.get(dev, 0) > 60:
            bus.seen(dev)
            _seen[dev] = time.time()
    STATE["last"] = time.time()


def _loop():
    while True:
        try:
            poll_once()
            STATE["err"] = ""
        except Exception as e:
            STATE["err"] = str(e)
            print("Denon:", e, flush=True)
        if _wake.wait(max(2, int(cfg().get("poll") or 5))):
            _wake.clear()
            time.sleep(0.5)


# ======================= Schalten =======================
def _dev(dev):
    mac = dev.split("~")[0][len("denon-"):]
    d = cfg()["devices"].get(mac)
    if not d or not d.get("ip"):
        raise RuntimeError(f"{dev_name(dev)}: Receiver unbekannt – bitte unter Einstellungen → Andere Marken → Denon einbinden")
    return mac, d


def _shown(dev, st):
    import bus
    _pending[dev] = (st, time.time())
    bus.set_status(dev, "switch:0", st, merge=True)
    _wake.set()


def switch(dev, on=None, brightness=None):
    """Fuer Bus.switch: an = Receiver an, aus = Standby, ohne Angabe umschalten. Helligkeit gibt es nicht."""
    if not ENABLED:
        raise RuntimeError("Denon ist abgeschaltet (DENON=0 in der .env)")
    mac, d = _dev(dev)
    if on is None:
        r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
        on = not json.loads((r and r["status"]) or "{}").get("output")
    if brightness is not None and float(brightness) <= 0:
        on = False
    try:
        _cmd(d, "PWON" if on else "PWSTANDBY")
    except Exception as e:
        raise RuntimeError(f"{dev_name(dev)}: {e}")
    _shown(dev, {"output": bool(on)})
    return {"was_on": not on}


def set_av(dev, b):
    """{"volume": 0–98} | {"step": 1/-1} | {"mute": bool} | {"input": "TV"} | {"mode": "MOVIE"} |
    {"heos": "play|pause|stop|next|prev"} | {"preset": n} (HEOS-Favorit, 1 = erster)"""
    if not ENABLED:
        raise RuntimeError("Denon ist abgeschaltet (DENON=0 in der .env)")
    mac, d = _dev(dev)
    c = cfg()
    shown = {}
    if "volume" in b:
        v = max(0, min(int(c["max_vol"]), int(round(float(b["volume"])))))
        _cmd(d, f"MV{v:02d}")
        shown.update(volume=v, db=float(v - 80))
    if "step" in b:
        r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
        cur = json.loads((r and r["status"]) or "{}").get("volume")
        if int(b["step"]) > 0 and cur is not None and cur + 1 > int(c["max_vol"]):
            raise ValueError(f"Höchste Lautstärke {c['max_vol']} erreicht (Einstellung)")
        _cmd(d, "MVUP" if int(b["step"]) > 0 else "MVDOWN")
    if "mute" in b:
        _cmd(d, "MUON" if b["mute"] else "MUOFF")
        shown["mute"] = bool(b["mute"])
    if "input" in b:
        code = str(b["input"]).upper()
        if code not in dict(INPUTS):
            raise ValueError("Unbekannter Eingang")
        _cmd(d, "SI" + code)
        _set_net_as(mac, code if code in NET_AS else None)
        shown["input"] = code
        if code in NET_AS:
            shown["heos"] = None
    if "mode" in b:
        code = str(b["mode"]).upper()
        if code not in dict(MODES):
            raise ValueError("Unbekannter Klangmodus")
        _cmd(d, "MS" + code)
    if "heos" in b or "preset" in b:
        pid = _pid(mac, d)
        if "preset" in b:
            n = int(b["preset"])
            if n < 1:
                raise ValueError("Favorit ungültig")
            r = _heos(d["ip"], f"heos://browse/play_preset?pid={pid}&preset={n}")[0]
            _set_net_as(mac, None)
            shown["input"] = "NET"
        else:
            a = str(b["heos"])
            if a in HEOS_ACT:
                cmd = f"heos://player/set_play_state?pid={pid}&state={HEOS_ACT[a]}"
            elif a in ("next", "prev"):
                cmd = f"heos://player/play_{'next' if a == 'next' else 'previous'}?pid={pid}"
            else:
                raise ValueError("Unbekannte HEOS-Aktion")
            r = _heos(d["ip"], cmd)[0]
            if a == "play":
                _set_net_as(mac, None)
        if (r.get("heos") or {}).get("result") != "success":
            raise RuntimeError(f"HEOS: {_msg(r).get('text') or (r.get('heos') or {}).get('message') or 'Fehler'}")
    if shown:
        _shown(dev, shown)
    else:
        _wake.set()
    return {"ok": True, **shown}


def forget(dev):
    """Geraet in der Cloud geloescht: MAC merken, damit es nicht wieder angelegt wird."""
    mac = dev.split("~")[0][len("denon-"):]
    with _cfg_lock:
        c = cfg()
        if mac and mac not in c["ignore"]:
            c["ignore"].append(mac)
            _save(c)
    _miss.pop(dev, None)
    _pending.pop(dev, None)
    return 0


def add(ip):
    info = probe(ip)
    mac = info.pop("mac")
    with _cfg_lock:
        c = cfg()
        old = c["devices"].get(mac, {})
        c["devices"][mac] = {**old, "ip": ip, **info}
        if old.get("ip") != ip:
            c["devices"][mac].pop("heos_pid", None)
        c["ignore"] = [m for m in c["ignore"] if m != mac]
        _save(c)
        d = c["devices"][mac]
    dev = _row(mac, d, cfg())
    _wake.set()
    return dev


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= API =======================
def _view():
    c = cfg()
    rows = {r["id"]: r for r in q("SELECT id, name, online FROM devices WHERE id LIKE 'denon-%'")}
    devs = []
    for mac, d in sorted(c["devices"].items(), key=lambda x: x[1].get("ip") or ""):
        dev = dev_id(mac)
        r = rows.get(dev)
        devs.append({"mac": mac, "dev": dev, "ip": d.get("ip"), "model": d.get("model"),
                     "name": (r["name"] if r else None) or "", "online": bool(r and r["online"]),
                     "ignored": mac in c["ignore"]})
    return {"enabled": ENABLED, "poll": c["poll"], "max_vol": c["max_vol"], "last": STATE["last"],
            "err": STATE["err"], "devices": devs}


def _on():
    if not ENABLED:
        raise HTTPException(404, "Denon ist abgeschaltet (DENON=0 in der .env)")


@router.get("/api/denon")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False, "devices": []}
    return _view()


@router.post("/api/denon/config")
async def api_cfg(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    with _cfg_lock:
        c = cfg()
        try:
            if "poll" in d:
                c["poll"] = max(2, min(300, int(d["poll"])))
            if "max_vol" in d:
                c["max_vol"] = max(10, min(98, int(d["max_vol"])))
        except (TypeError, ValueError):
            raise HTTPException(400, "Wert ungültig")
        _save(c)
    _wake.set()
    return _view()


@router.post("/api/denon/add")
async def api_add(request: Request):
    import asyncio
    need(request, "admin")
    _on()
    ip = str((await request.json()).get("ip") or "").strip()
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        raise HTTPException(400, "IP-Adresse ungültig")
    try:
        await asyncio.to_thread(add, ip)
    except DenonError as e:
        raise HTTPException(404, str(e))
    return _view()


@router.get("/api/denon/{dev}/favorites")
async def api_fav(dev: str, request: Request):
    import asyncio
    need(request, "user")
    _on()
    if not is_denon(dev):
        raise HTTPException(404, "Unbekanntes Gerät")
    try:
        mac, d = _dev(dev)
        return {"favorites": await asyncio.to_thread(favorites, mac, d, request.query_params.get("fresh") == "1")}
    except Exception as e:
        raise HTTPException(502, f"HEOS: {e}")


@router.post("/api/denon/{dev}/set")
async def api_set(dev: str, request: Request):
    import asyncio
    need(request, "user")
    _on()
    r = q("SELECT locked FROM devices WHERE id=?", (dev,), one=True)
    if not r or not is_denon(dev):
        raise HTTPException(404, "Unbekanntes Gerät")
    if r["locked"]:
        raise HTTPException(423, "Gesperrt – Schalten von Hand ist für dieses Gerät abgeschaltet")
    b = await request.json()
    try:
        if set(b) <= {"on"}:
            return await asyncio.to_thread(switch, dev, b.get("on"))
        return await asyncio.to_thread(set_av, dev, b)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"{dev_name(dev)}: {e}")
