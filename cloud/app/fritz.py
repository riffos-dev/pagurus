# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""FRITZ!DECT ueber die FRITZ!Box (AVM AHA-HTTP-Schnittstelle, /webservices/homeautoswitch.lua).

Anmeldung per Session-ID (login_sid.lua?version=2, PBKDF2 oder MD5). Der FRITZ!Box-Benutzer braucht das Recht
„Smart Home“. Die Cloud fragt alle `poll` Sekunden getdevicelistinfos ab und fuehrt die Geraete als fritz-<AIN>:
- Steckdosen (FRITZ!DECT 200/210, FRITZ!Smart Energy 200/250 …): switch:0 mit Leistung, Energie, Spannung
- Heizkoerperregler (FRITZ!DECT 301/302, Comet DECT, Smart Thermo …): thermostat:0 – an/aus und Solltemperatur
- Lampen (FRITZ!DECT 500 u. a. HAN-FUN): light:0, an/aus und Helligkeit
- Fuehler (FRITZ!DECT 440, Repeater, Tuer-/Fensterkontakte): fsensor:0 – Temperatur, Feuchte, Kontakt
Schalten laeuft ueber Bus.switch wie bei Shellys – damit gehen Oberflaeche, Zeitplaene, Regeln, Szenen,
Wandtafel und Matter (Alexa/Google/Apple) ohne Sonderweg. Temperatur/Feuchte landen in der Fuehlertabelle.
Rolllaeden (Bit 18) und Gruppen werden nicht uebernommen.
"""
import hashlib
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from fastapi import APIRouter, HTTPException, Request

from core import alert, dev_name, q, set_setting, setting

router = APIRouter()
ENABLED = os.environ.get("FRITZ", "1").strip().lower() not in ("0", "false", "no", "nein", "off", "aus")   # Plugin FRITZ!DECT
BUS = None
STATE = {"ok": None, "err": "", "last": 0, "devices": []}
NOSID = "0" * 16
_sid = {"sid": None}
_lock = threading.Lock()
_wake = threading.Event()
_pending = {}               # dev -> (Feld, Wert, Zeit): gerade geschaltet, Box meldet noch den alten Stand
HOLD_S = 20
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}),          # Box im LAN, nie ueber Proxy
                                      urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))

B_LIGHT, B_ALERT, B_HKR, B_TEMP, B_SWITCH, B_REPEATER, B_ONOFF, B_LEVEL, B_BLIND = 2, 4, 6, 8, 9, 10, 15, 16, 18
COMPS = {"thermostat:0": "Heizkörperregler", "switch:0": "Steckdose", "light:0": "Lampe", "fsensor:0": "Fühler"}


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def cfg():
    c = setting("fritz") or {}
    c.setdefault("host", "")
    c.setdefault("user", "")
    c.setdefault("password", "")
    c.setdefault("poll", 15)
    c.setdefault("ignore", [])                  # AINs geloeschter Geraete: nicht wieder anlegen
    return c


def dev_id(ain):
    return "fritz-" + "".join(ain.split()).lower()


def is_fritz(dev):
    return str(dev or "").split("~")[0].startswith("fritz-")


# ======================= HTTP / Anmeldung =======================
def _base(c):
    h = c["host"].strip().rstrip("/")
    return h if h.startswith(("http://", "https://")) else "http://" + h


def _get(url, data=None, timeout=10):
    with _OPENER.open(url, data=data, timeout=timeout) as r:
        return r.read()


def _response(ch, pw):
    if ch.startswith("2$"):                     # PBKDF2 (FRITZ!OS ab 7.24)
        _, i1, s1, i2, s2 = ch.split("$")
        h1 = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(s1), int(i1))
        h2 = hashlib.pbkdf2_hmac("sha256", h1, bytes.fromhex(s2), int(i2))
        return f"{s2}${h2.hex()}"
    pw = "".join(x if ord(x) < 256 else "." for x in pw)
    return ch + "-" + hashlib.md5(f"{ch}-{pw}".encode("utf-16le")).hexdigest()


def _login(c):
    url = _base(c) + "/login_sid.lua?version=2"
    x = ET.fromstring(_get(url))
    block = int(x.findtext("BlockTime") or 0)
    if block > 0:
        raise RuntimeError(f"FRITZ!Box sperrt die Anmeldung noch {block} s (zu viele Fehlversuche)")
    data = urllib.parse.urlencode({"username": c["user"], "response": _response(x.findtext("Challenge") or "",
                                                                               c["password"])}).encode()
    x = ET.fromstring(_get(url, data))
    sid = x.findtext("SID") or NOSID
    if sid == NOSID:
        raise RuntimeError("Anmeldung abgelehnt – Benutzer/Kennwort prüfen")
    rights = {n.text: a.text for n, a in zip(x.iter("Name"), x.iter("Access"))}
    if rights and "HomeAuto" not in rights:
        raise RuntimeError(f"Benutzer „{c['user']}“ hat kein Recht „Smart Home“ in der FRITZ!Box")
    return sid


def cmd(switchcmd, ain=None, **params):
    """Befehl an homeautoswitch.lua; meldet sich bei Bedarf (neu) an. Liefert den Antworttext."""
    c = cfg()
    if not c["host"]:
        raise RuntimeError("FRITZ!Box nicht eingerichtet")
    with _lock:
        for attempt in (0, 1):
            if not _sid["sid"]:
                _sid["sid"] = _login(c)
            p = {"sid": _sid["sid"], "switchcmd": switchcmd}
            if ain:
                p["ain"] = ain
            p.update({k: str(v) for k, v in params.items()})
            try:
                return _get(_base(c) + "/webservices/homeautoswitch.lua?" + urllib.parse.urlencode(p)) \
                    .decode("utf-8", "replace").strip()
            except urllib.error.HTTPError as e:
                if e.code in (403, 401) and attempt == 0:      # Sitzung abgelaufen
                    _sid["sid"] = None
                    continue
                if e.code == 400:
                    raise RuntimeError("FRITZ!Box: Befehl abgelehnt (Gerät nicht erreichbar?)")
                raise


# ======================= Geraeteliste =======================
def _int(el, path, default=None):
    t = el.findtext(path) if el is not None else None
    try:
        return int(t)
    except (TypeError, ValueError):
        return default


def _hkr_temp(v):
    """tist/tsoll in 0,5-°C-Schritten; 253 = aus, 254 = an (ohne Wert)."""
    if v is None or v in (253, 254) or not 16 <= v <= 56:
        return None
    return v / 2


def _kind(el, fb):
    if fb & (1 << B_HKR) and el.find("hkr") is not None:
        return "thermostat:0"
    if fb & (1 << B_SWITCH) and el.find("switch") is not None:
        return "switch:0"
    if fb & (1 << B_BLIND):
        return None
    if (fb & (1 << B_LIGHT) or fb & (1 << B_ONOFF)) and el.find("simpleonoff") is not None:
        return "light:0"
    if fb & (1 << B_ALERT) or el.find("temperature") is not None or el.find("humidity") is not None:
        return "fsensor:0"
    return None


def _status(el, comp):
    st = {}
    t = _int(el, "temperature/celsius")
    if t is not None:
        st["temperature"] = {"tC": t / 10}
    h = _int(el, "humidity/rel_humidity")
    if h is not None and 0 <= h <= 100:
        st["humidity"] = {"rh": h}
    b = _int(el, "battery")
    if b is not None:
        st["battery"] = b
    if comp == "switch:0":
        s = _int(el, "switch/state")
        if s is not None:
            st["output"] = s == 1
        st["fritz_lock"] = _int(el, "switch/lock") == 1 or _int(el, "switch/devicelock") == 1
        pm = el.find("powermeter")
        if pm is not None:
            p, e, v = _int(pm, "power"), _int(pm, "energy"), _int(pm, "voltage")
            if p is not None:
                st["apower"] = round(p / 1000, 2)
            if e is not None:
                st["aenergy"] = {"total": float(e)}       # Wh, wie Shelly
            if v is not None:
                st["voltage"] = round(v / 1000, 1)
    elif comp == "light:0":
        s = _int(el, "simpleonoff/state")
        if s is not None:
            st["output"] = s == 1
        lv = _int(el, "levelcontrol/levelpercentage")
        if lv is not None:
            st["brightness"] = max(1, lv)
    elif comp == "thermostat:0":
        hk = el.find("hkr")
        soll, tist = _int(hk, "tsoll"), _int(hk, "tist")
        st.pop("temperature", None)
        st.update(current_C=_hkr_temp(tist), target_C=_hkr_temp(soll), output=soll != 253,
                  comfort_C=_hkr_temp(_int(hk, "komfort")), eco_C=_hkr_temp(_int(hk, "absenk")),
                  window_open=_int(hk, "windowopenactiv") == 1, boost=_int(hk, "boostactive") == 1,
                  battery_low=_int(hk, "batterylow") == 1, hkr_error=_int(hk, "errorcode", 0),
                  summer=_int(hk, "summeractive") == 1, holiday=_int(hk, "holidayactive") == 1)
        if b is None and _int(hk, "battery") is not None:
            st["battery"] = _int(hk, "battery")
        if st["current_C"] is not None:
            st["temperature"] = {"tC": st["current_C"]}
    elif comp == "fsensor:0":
        a = _int(el, "alert/state")
        if a is not None and a != 255:
            st["contact"] = a == 1
    return st


def _device(el, c):
    import bus
    import engine
    import shade
    ain = (el.get("identifier") or "").strip()
    if not ain:
        return None
    fb = int(el.get("functionbitmask") or 0)
    comp = _kind(el, fb)
    dev = dev_id(ain)
    present = el.findtext("present") == "1"
    info = {"ain": ain, "name": el.findtext("name") or ain, "model": el.get("productname") or "FRITZ!DECT",
            "kind": COMPS.get(comp, "nicht unterstützt"), "present": present, "dev": dev,
            "ignored": ain in c["ignore"], "known": False}
    if not comp or ain in c["ignore"]:
        return info
    if not bus.known(dev):
        bus.ensure(dev)
        q("UPDATE devices SET comp=?, model=?, app='FRITZ!DECT', gen=0, name=COALESCE(NULLIF(name,''), ?) WHERE id=?",
          (comp, info["model"], info["name"], dev))
        alert(dev, "info", f"FRITZ!DECT {info['model']} „{info['name']}“ eingebunden", push=False)
    info["known"] = True
    q("UPDATE devices SET info=?, ver=?, model=? WHERE id=?",
      (json.dumps({"ain": ain, "fb": fb, "fritz_name": info["name"]}), el.get("fwversion"), info["model"], dev))
    if not present:
        bus.seen(dev, online=False)
        return info
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    old = json.loads(r["status"] or "{}")
    st = _status(el, comp)
    p = _pending.get(dev)
    if p:                                       # DECT braucht ein paar Sekunden (txbusy): alten Stand nicht zurueckschreiben
        k, v, ts = p
        if st.get(k) == v or time.time() - ts > HOLD_S:
            _pending.pop(dev, None)
        elif k in st:
            st[k] = v
    bus.set_status(dev, comp, st, merge=True)
    if comp in ("thermostat:0", "fsensor:0"):
        if "temperature" in st:
            shade.sensor(dev, "temperature:0", st["temperature"])
        if "humidity" in st:
            shade.sensor(dev, "humidity:0", st["humidity"])
    name = dev_name(dev)
    if comp == "fsensor:0" and "contact" in st and old.get("contact") is not None and old["contact"] != st["contact"]:
        engine.on_event(dev, comp, "open" if st["contact"] else "close")
    if comp == "thermostat:0":
        if st.get("window_open") and not old.get("window_open"):
            engine.on_event(dev, comp, "window_open")
        if st.get("battery_low") and not old.get("battery_low"):
            alert(dev, "battery", f"{name}: Batterie fast leer")
        if st.get("hkr_error") and st["hkr_error"] != old.get("hkr_error"):
            alert(dev, "heating", f"{name}: Fehler {st['hkr_error']} (Ventil/Montage prüfen)")
    elif st.get("battery") is not None and st["battery"] <= 10 and (old.get("battery") or 100) > 10:
        alert(dev, "battery", f"{name}: Batterie fast leer")
    return info


def poll_once():
    c = cfg()
    if not c["host"]:
        STATE.update(ok=None, err="", devices=[])
        return
    STATE["host"] = c["host"]
    try:
        root = ET.fromstring(cmd("getdevicelistinfos"))
        out = []
        for el in root.findall("device"):
            try:
                i = _device(el, c)
                if i:
                    out.append(i)
            except Exception as e:
                print("FRITZ!DECT", el.get("identifier"), e, flush=True)
        if STATE["ok"] is False and STATE.get("alerted"):
            alert("fritzbox", "online", "FRITZ!Box wieder erreichbar", push=False)
        STATE.update(ok=True, err="", last=time.time(), devices=out, fails=0, alerted=False)
    except Exception as e:
        STATE.update(ok=False, err=str(e), fails=STATE.get("fails", 0) + 1)
        if STATE["fails"] == 20 and not STATE.get("alerted"):      # ca. 5 min bei 15 s
            STATE["alerted"] = True
            alert("fritzbox", "offline", f"FRITZ!Box nicht erreichbar: {e}")


def _loop():
    while True:
        try:
            poll_once()
        except Exception as e:
            print("FRITZ!DECT:", e, flush=True)
        wait = max(5, int(cfg().get("poll") or 15))
        if _wake.wait(wait):
            _wake.clear()
            time.sleep(1.5)                         # Box braucht nach einem Befehl einen Moment


# ======================= Schalten =======================
def _row(dev):
    r = q("SELECT comp, status, info FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        raise RuntimeError(f"Unbekanntes Gerät {dev}")
    ain = json.loads(r["info"] or "{}").get("ain")
    if not ain:
        raise RuntimeError(f"{dev_name(dev)}: AIN unbekannt – FRITZ!Box noch nicht abgefragt")
    return r["comp"] or "", json.loads(r["status"] or "{}"), ain


def switch(dev, on=None, brightness=None):
    """Fuer Bus.switch: an/aus/umschalten, bei Lampen Helligkeit, bei Heizkoerperreglern an (Komfort) / aus."""
    import bus
    comp, st, ain = _row(dev)
    if comp == "switch:0":
        if st.get("fritz_lock"):
            raise RuntimeError(f"{dev_name(dev)}: in der FRITZ!Box gegen Schalten gesperrt")
        if on is None:
            on = not st.get("output")
        cmd("setswitchon" if on else "setswitchoff", ain)
        _hold(dev, "output", on)
        bus.set_status(dev, comp, {"output": on}, merge=True)
    elif comp == "light:0":
        if brightness is not None:
            b = max(0, min(100, int(round(float(brightness)))))
            if b == 0:
                cmd("setsimpleonoff", ain, onoff=0)
                _hold(dev, "output", False)
                bus.set_status(dev, comp, {"output": False}, merge=True)
            else:
                cmd("setlevelpercentage", ain, level=b)
                cmd("setsimpleonoff", ain, onoff=1)
                _hold(dev, "output", True)
                bus.set_status(dev, comp, {"output": True, "brightness": b}, merge=True)
        else:
            on = (not st.get("output")) if on is None else bool(on)
            cmd("setsimpleonoff", ain, onoff=1 if on else 0)
            _hold(dev, "output", on)
            bus.set_status(dev, comp, {"output": on}, merge=True)
    elif comp == "thermostat:0":
        on = (not st.get("output")) if on is None else bool(on)
        if on:
            k = st.get("comfort_C")
            set_target(dev, k if k else None)
        else:
            cmd("sethkrtsoll", ain, param=253)
            _hold(dev, "output", False)
            bus.set_status(dev, comp, {"output": False, "target_C": None}, merge=True)
    else:
        raise RuntimeError(f"{dev_name(dev)}: Fühler – nicht schaltbar")
    _wake.set()
    return {"ok": True}


def _hold(dev, key, val):
    _pending[dev] = (key, val, time.time())


def set_target(dev, target_C=None):
    """Solltemperatur 8–28 °C in 0,5-°C-Schritten; None = an (254, Ventil offen)."""
    import bus
    comp, st, ain = _row(dev)
    if comp != "thermostat:0":
        raise RuntimeError(f"{dev_name(dev)} ist kein Heizkörperregler")
    if target_C is None:
        cmd("sethkrtsoll", ain, param=254)
        _hold(dev, "output", True)
        bus.set_status(dev, comp, {"output": True, "target_C": None}, merge=True)
    else:
        v = max(16, min(56, int(round(float(target_C) * 2))))
        cmd("sethkrtsoll", ain, param=v)
        _hold(dev, "target_C", v / 2)
        bus.set_status(dev, comp, {"output": True, "target_C": v / 2}, merge=True)
    _wake.set()
    return {"ok": True}


def boost(dev, minutes):
    comp, st, ain = _row(dev)
    if comp != "thermostat:0":
        raise RuntimeError(f"{dev_name(dev)} ist kein Heizkörperregler")
    m = max(0, min(1440, int(minutes)))
    cmd("sethkrboost", ain, endtimestamp=int(time.time()) + m * 60 if m else 0)
    _wake.set()
    return {"ok": True}


def forget(dev):
    """Geraet in der Cloud geloescht: AIN merken, damit die naechste Abfrage es nicht wieder anlegt."""
    r = q("SELECT info FROM devices WHERE id=?", (dev,), one=True)
    ain = json.loads(r["info"] or "{}").get("ain") if r else None
    if not ain:
        ain = next((d["ain"] for d in STATE["devices"] if d["dev"] == dev), None)
    if ain:
        c = cfg()
        if ain not in c["ignore"]:
            c["ignore"].append(ain)
            set_setting("fritz", c)
    return 0


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if not ENABLED:
        return
    threading.Thread(target=_loop, daemon=True).start()


# ======================= API =======================
def _view():
    c = cfg()
    return {"host": c["host"], "user": c["user"], "password_set": bool(c["password"]), "poll": c["poll"],
            "ok": STATE["ok"], "err": STATE["err"], "last": STATE["last"], "devices": STATE["devices"]}


@router.get("/api/fritz")
def api_view(request: Request):
    need(request, "admin")
    return _view()


@router.post("/api/fritz/config")
async def api_cfg(request: Request):
    import asyncio
    need(request, "admin")
    d = await request.json()
    c = cfg()
    c["host"] = str(d.get("host", c["host"]) or "").strip()
    c["user"] = str(d.get("user", c["user"]) or "").strip()
    if d.get("password"):
        c["password"] = str(d["password"])
    try:
        c["poll"] = max(5, min(300, int(d.get("poll") or c["poll"])))
    except (TypeError, ValueError):
        raise HTTPException(400, "Abfrage-Intervall ungültig")
    set_setting("fritz", c)
    _sid["sid"] = None
    await asyncio.to_thread(poll_once)
    return _view()


@router.post("/api/fritz/logout")
def api_logout(request: Request):
    """Abmelden: Adresse, Benutzer und Kennwort loeschen, Abfrage stoppen. Die Geraete bleiben (offline) stehen."""
    import bus
    need(request, "admin")
    c = cfg()
    c.update(host="", user="", password="")
    set_setting("fritz", c)
    with _lock:
        if _sid["sid"]:
            try:                                    # Sitzung an der Box beenden
                _get(_base({"host": STATE.get("host") or ""}) + f"/login_sid.lua?version=2&logout=1&sid={_sid['sid']}")
            except Exception:
                pass
        _sid["sid"] = None
    STATE.update(ok=None, err="", last=0, devices=[], fails=0, alerted=False)
    for r in q("SELECT id FROM devices WHERE id LIKE 'fritz-%'"):
        bus.seen(r["id"], online=False)
    _pending.clear()
    return _view()


@router.post("/api/fritz/restore")
async def api_restore(request: Request):
    import asyncio
    need(request, "admin")
    ain = str((await request.json()).get("ain") or "")
    c = cfg()
    c["ignore"] = [a for a in c["ignore"] if a != ain]
    set_setting("fritz", c)
    await asyncio.to_thread(poll_once)
    return _view()


@router.post("/api/fritz/{dev}/hkr")
async def api_hkr(dev: str, request: Request):
    """{"target_C": 21.5} | {"on": true/false} | {"boost": Minuten}"""
    import asyncio
    need(request, "user")
    r = q("SELECT locked FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        raise HTTPException(404, "Unbekanntes Gerät")
    if r["locked"]:
        raise HTTPException(423, "Gesperrt – Schalten von Hand ist für dieses Gerät abgeschaltet")
    d = await request.json()
    try:
        if "target_C" in d:
            return await asyncio.to_thread(set_target, dev, d["target_C"])
        if "boost" in d:
            return await asyncio.to_thread(boost, dev, d["boost"])
        return await asyncio.to_thread(switch, dev, d.get("on"))
    except Exception as e:
        raise HTTPException(502, str(e))
