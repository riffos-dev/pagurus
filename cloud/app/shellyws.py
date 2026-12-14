# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Shelly Gen2+ per WebSocket – immer der schnellste Weg zum Geraet, mit Rueckfall auf MQTT und HTTP.

Wege zu einem Shelly Gen2/Gen3/Gen4 (Original-Firmware):
1. **WebSocket zum Geraet** (ws://<ip>/rpc): Die Cloud haelt je Geraet eine Verbindung offen. Das Geraet meldet
   Aenderungen (NotifyStatus) und Ereignisse (NotifyEvent: Tasten, BLU, Scripte) sofort, Befehle gehen direkt –
   ohne Broker, ohne MQTT-Einrichtung, ohne Neustart. Mit Passwort: Digest SHA-256 im Rahmen (wie die Shelly-App).
2. **Ausgehender WebSocket** (Ws.SetConfig): Das Geraet verbindet sich selbst mit der Cloud
   (ws://<cloud>:<port>/shelly/ws/<schluessel>) – geht ueber VLAN-, NAT- und Firewall-Grenzen, weil keine
   eingehende Verbindung zum Geraet noetig ist. Batteriegeraete (Rauchmelder, H&T) melden sich so beim Aufwachen.
3. **MQTT** wie bisher (bus.py) und als letzter Weg **HTTP** (/rpc). Geraete ganz ohne Push fragt die Cloud per
   HTTP regelmaessig ab.

Befehle (bus.Bus.rpc) nehmen den schnellsten Weg, der gerade steht: WebSocket > MQTT > HTTP. Nur wenn ein Befehl
sicher nicht angekommen ist (keine Verbindung, Anmeldung abgelehnt), wird der naechste Weg versucht – nie nach
einer Zeitueberschreitung, sonst schaltete ein „Umschalten“ doppelt. Meldungen kommen auf allen Wegen an; doppelte
(dasselbe Ereignis ueber WebSocket und MQTT) verwirft bus.on_frame.

Einstellungen (Einstellungen → Geraete → Verbindungswege): WebSocket an/aus, ausgehender WebSocket an/aus,
Adresse fuer die Geraete, Passwort, HTTP-Abfrage; je Geraet bevorzugter Weg und Passwort. SHELLY_WS=0 in der .env
schaltet alles ab.
"""
import asyncio
import base64
import concurrent.futures as cf
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import re
import secrets
import threading
import time
import urllib.error

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

import gen2
from core import dev_name, q, set_setting, setting

try:                                          # kommt mit uvicorn[standard] (und im Windows-Paket) mit
    import websockets
    _WS_MAJOR = int(str(getattr(websockets, "__version__", "0")).split(".")[0] or 0)
except Exception:                             # pragma: no cover
    websockets = None
    _WS_MAJOR = 0
# ab websockets 15 nimmt connect() sonst einen Proxy aus der Umgebung – Geraete im Heimnetz immer direkt
_WS_KW = {"proxy": None} if _WS_MAJOR >= 15 else {}

router = APIRouter()
ENABLED = os.environ.get("SHELLY_WS", "1").strip().lower() not in ("0", "false", "nein", "aus", "off")
SRC = "pagurus-cloud"
HANDLER = None            # bus.on_frame(dev, method, params, via) – setzt start()
BUS = None

# Shelly-IDs: shellyplus1pm-a8032ab12345, shelly1minig3-…, shellypro4pm-…; Pagurus: pagurus-<variante>-<mac>
SHELLY_ID = re.compile(r"^shelly[a-z0-9]+-[0-9a-f]{12}$", re.I)
PAGURUS_ID = re.compile(r"^(pagurus|hermit)-[a-z0-9-]+-[0-9a-f]{12}$", re.I)
# Batteriegeraete schlafen: keine Verbindung zu ihnen aufbauen (sie melden sich selbst, per MQTT oder ausgehend)
SLEEPY = ("shellyplusht-", "shellyhtg3-", "shellyhtg4-", "shellyplussmoke-", "shellysmoke", "shellyfloodg4-",
          "shellyplusflood", "pagurus-ht-", "hermit-ht-")
OUT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")
PREFS = ("auto", "mqtt", "http")      # auto = schnellster Weg (WebSocket zuerst), mqtt = ohne WebSocket, http = nur HTTP


class NotSent(Exception):
    """Befehl ist sicher nicht beim Geraet angekommen – der naechste Weg darf es versuchen."""


class AuthError(NotSent):
    pass


class Mismatch(Exception):
    pass


# ======================= Einstellungen =======================
_C = None
_clock = threading.Lock()


def cfg():
    global _C
    if _C is None:
        c = setting("shellyws") or {}
        c = c if isinstance(c, dict) else {}
        try:
            poll = int(c.get("poll", 15))
        except (TypeError, ValueError):
            poll = 15
        _C = {"in": bool(c.get("in", True)), "out": bool(c.get("out", True)), "token": str(c.get("token") or ""),
              "url": str(c.get("url") or ""), "pw": str(c.get("pw") or ""), "poll": max(0, min(600, poll)),
              "devices": c.get("devices") if isinstance(c.get("devices"), dict) else {}}
    return _C


def _save(c):
    global _C
    set_setting("shellyws", c)
    _C = None


def token():
    c = cfg()
    if not c["token"]:
        with _clock:
            c = dict(cfg())
            if not c["token"]:
                c["token"] = secrets.token_urlsafe(12)
                _save(c)
    return cfg()["token"]


def real(dev):
    return str(dev or "").split("~", 1)[0]


def dcfg(dev):
    return cfg()["devices"].get(real(dev)) or {}


def pref(dev):
    p = dcfg(dev).get("pref") or "auto"
    return p if p in PREFS else "auto"


def password(dev):
    return dcfg(dev).get("pw") or cfg()["pw"] or os.environ.get("SHELLY_PASSWORD", "")


def set_dev(dev, **kw):
    """Je Geraet: pref, pw (None = unveraendert, '' = loeschen)."""
    dev = real(dev)
    with _clock:
        c = dict(cfg())
        devs = dict(c["devices"])
        d = dict(devs.get(dev) or {})
        if kw.get("pref") is not None:
            if kw["pref"] not in PREFS:
                raise ValueError("Weg ungültig")
            d["pref"] = kw["pref"]
        if kw.get("pw") is not None:
            if kw["pw"]:
                d["pw"] = kw["pw"]
            else:
                d.pop("pw", None)
        if d.get("pref") == "auto":
            d.pop("pref")
        if d:
            devs[dev] = d
        else:
            devs.pop(dev, None)
        c["devices"] = devs
        _save(c)
    wake()


def out_base(request=None):
    """Adresse der Cloud, wie die Geraete sie erreichen (ohne Pfad)."""
    s = cfg()["url"].strip()
    if s:
        s = s.split("/shelly/ws")[0].rstrip("/")
        if not s.startswith(("ws://", "wss://")):
            s = "ws://" + s.split("://", 1)[-1]
        return s
    host = os.environ.get("PUBLIC_BROKER", "").split(":")[0].strip() or \
        str((setting("adopt") or {}).get("broker") or "").split(":")[0].strip()
    if host:
        port = (os.environ.get("WEB_PORT") or os.environ.get("PORT") or "8080").strip()
        return f"ws://{host}:{port}"
    if request is not None and request.url.hostname:
        return f"ws://{request.url.netloc}"
    return ""


def out_url(request=None):
    b = out_base(request)
    return f"{b}/shelly/ws/{token()}" if b else ""


# ======================= Zustand =======================
_lock = threading.RLock()
CONN_IN = {}          # Geraet -> Conn (Cloud -> ws://<ip>/rpc)
CONN_OUT = {}         # Geraet -> Conn (Geraet -> /shelly/ws/<schluessel>)
ST = {}               # Geraet -> Zustand der eingehenden Verbindung (state, err, since, next, ip, auth)
OUT_ST = {}           # Geraet -> letzter ausgehender Kontakt (ts, ip, err)
MQTT_ON = {}          # Geraet -> True/False laut <id>/online (bus.py), fehlt = unbekannt
HTTP = {}             # Geraet -> HTTP-Abfrage (ok, err, fails, next)
LOOP = None
_wake_ev = None
TASKS = {}            # Geraet -> (Task, ip)
STATS = {"ws_calls": 0, "mqtt_calls": 0, "http_calls": 0, "ws_frames": 0, "dups": 0}


def ws_conn(dev):
    """Verbindung fuer Befehle: eingehende zuerst, sonst ausgehende, wenn sie schon einmal geantwortet hat."""
    dev = real(dev)
    c = CONN_IN.get(dev)
    if c and not c.closed:
        return c
    c = CONN_OUT.get(dev)
    if c and not c.closed and c.rpc_ok:
        return c
    return None


def ws_live(dev):
    dev = real(dev)
    return any(c and not c.closed for c in (CONN_IN.get(dev), CONN_OUT.get(dev)))


def push_live(dev):
    """Meldet das Geraet Aenderungen gerade selbst (WebSocket oder MQTT)?"""
    dev = real(dev)
    return ws_live(dev) or (MQTT_ON.get(dev) is True and bool(BUS and BUS.connected))


def mqtt_state(dev, on):
    MQTT_ON[real(dev)] = bool(on)


def via(dev):
    """Weg, ueber den das Geraet gerade Aenderungen meldet: ws (Cloud verbindet), wso (Geraet verbindet),
    mqtt, http (Abfrage) oder ''."""
    dev = real(dev)
    if dev in CONN_IN and not CONN_IN[dev].closed:
        return "ws"
    if dev in CONN_OUT and not CONN_OUT[dev].closed:
        return "wso"
    if MQTT_ON.get(dev) is True and BUS and BUS.connected:
        return "mqtt"
    h = HTTP.get(dev)
    if h and h.get("ok") and time.time() - h["ok"] < max(60, 3 * (cfg()["poll"] or 15)):
        return "http"
    return ""


def _row(dev):
    return q("SELECT id, ip, gen, comp, info, hidden, model FROM devices WHERE id=?", (real(dev),), one=True)


def _ip_ok(ip):
    try:
        a = ipaddress.ip_address(str(ip or "").strip())
    except ValueError:
        return False
    return not (a.is_loopback or a.is_unspecified or a.is_multicast)


def _demo():
    return os.environ.get("DEMO", "").strip().lower() in ("1", "true", "yes", "ja", "on")


def sleepy(dev, comp=None):
    d = real(dev).lower()
    return d.startswith(SLEEPY) or (comp or "").startswith("smoke:") or comp in ("sensor:0",)


def is_pagurus_row(r):
    try:
        info = json.loads(r["info"] or "{}")
    except Exception:
        info = {}
    return bool(PAGURUS_ID.match(r["id"])) or str(info.get("fw_id", "")).startswith(("hermit", "pagurus"))


def ws_capable(r):
    """Eingehender WebSocket moeglich? Shelly Gen2+ (nicht schlafend). Pagurus OS erst, wenn es /rpc per WebSocket
    anbietet (Feld ws in der Geraeteinfo)."""
    if not r or r["hidden"] or "~" in r["id"] or not _ip_ok(r["ip"]) or (r["gen"] or 0) < 2:
        return False
    if sleepy(r["id"], r["comp"]) or r["comp"] in ("lock:0", "camera:0"):
        return False
    if is_pagurus_row(r):
        try:
            return bool(json.loads(r["info"] or "{}").get("ws"))
        except Exception:
            return False
    return bool(SHELLY_ID.match(r["id"]))


def http_capable(r):
    """Direkt per HTTP /rpc erreichbar (Shelly Gen2+ und Pagurus OS)?"""
    if not r or "~" in r["id"] or not _ip_ok(r["ip"]) or (r["gen"] or 0) < 2:
        return False
    if r["comp"] in ("sensor:0", "lock:0", "camera:0") and not PAGURUS_ID.match(r["id"]):
        return False
    return bool(SHELLY_ID.match(r["id"]) or is_pagurus_row(r))


# ======================= Anmeldung (Digest im WebSocket-Rahmen) =======================
def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


HA2 = _sha("dummy_method:dummy_uri")     # WebSocket/MQTT: feste Methode und URI laut Shelly-Doku


class Auth:
    def __init__(self, pw):
        self.pw = pw
        self.realm = None
        self.nonce = None
        self.nc = 1
        self.ha1 = None

    def challenge(self, ch):
        if (ch.get("algorithm") or "SHA-256") != "SHA-256":
            raise AuthError(f"Anmeldeverfahren {ch.get('algorithm')} nicht unterstützt")
        self.realm = ch.get("realm") or self.realm
        self.nonce = ch.get("nonce")
        try:
            self.nc = int(ch.get("nc", 1) or 1)    # Wall Display schickt nc als Text
        except (TypeError, ValueError):
            self.nc = 1
        self.ha1 = _sha(f"admin:{self.realm}:{self.pw}")

    def frame(self):
        cnonce = base64.b64encode(secrets.token_bytes(16)).decode()
        resp = _sha(f"{self.ha1}:{self.nonce}:{self.nc}:{cnonce}:auth:{HA2}")
        f = {"realm": self.realm, "username": "admin", "nonce": self.nonce, "cnonce": cnonce, "response": resp,
             "algorithm": "SHA-256", "nc": self.nc}
        self.nc += 1                                    # ab Firmware 2.0 muss nc je Anfrage steigen
        return f


# ======================= Verbindung =======================
class Conn:
    """Eine WebSocket-Verbindung zu einem Geraet (kind in = Cloud verbindet, out = Geraet verbindet)."""

    def __init__(self, dev, kind, loop, send, ip=None):
        self.dev = dev
        self.kind = kind
        self.loop = loop
        self._send = send
        self.ip = ip
        self.pending = {}
        self.n = 0
        self.auth = None
        self.lock = asyncio.Lock()
        self.since = time.time()
        self.last_rx = time.time()
        self.frames = 0
        self.rpc_ok = kind == "in"            # ausgehend: erst wenn das Geraet einmal geantwortet hat
        self.closed = False
        self.closer = None                    # Coroutine-Funktion zum Schliessen

    @property
    def via(self):
        return "ws" if self.kind == "in" else "wso"

    def on_text(self, txt):
        try:
            d = json.loads(txt)
        except Exception:
            return
        if isinstance(d, dict):
            self.on_frame(d)

    def on_frame(self, d):
        self.last_rx = time.time()
        self.frames += 1
        STATS["ws_frames"] += 1
        m = d.get("method")
        if m:
            if d.get("id") is None:          # Benachrichtigung (NotifyStatus, NotifyEvent, NotifyFullStatus)
                _dispatch(self.dev, m, d.get("params") or {}, self.via)
            return                           # Anfragen vom Geraet an die Cloud gibt es nicht
        f = self.pending.get(d.get("id"))
        if f is not None and not f.done():
            f.set_result(d)

    def drop(self):
        self.closed = True
        for f in list(self.pending.values()):
            if not f.done():
                f.set_exception(ConnectionError(f"{dev_name(self.dev)}: WebSocket getrennt"))
        self.pending.clear()

    async def _once(self, method, params, timeout, auth):
        self.n += 1
        rid = self.n
        fut = self.loop.create_future()
        self.pending[rid] = fut
        req = {"id": rid, "src": SRC, "method": method}
        if params is not None:
            req["params"] = params
        if self.kind == "out":
            req["dst"] = self.dev
        if auth and self.auth and self.auth.nonce is not None:
            req["auth"] = self.auth.frame()
        try:
            try:
                await self._send(json.dumps(req, ensure_ascii=False))   # Shelly-JSON versteht nur \u00XX-Escapes
            except Exception as e:
                raise NotSent(f"WebSocket: {e}")
            try:
                return await asyncio.wait_for(fut, max(0.5, timeout))
            except asyncio.TimeoutError:
                raise TimeoutError(f"{dev_name(self.dev)} antwortet nicht (WebSocket)")
        finally:
            self.pending.pop(rid, None)

    async def call(self, method, params=None, timeout=6.0):
        if self.closed:
            raise NotSent("WebSocket getrennt")
        if self.auth is not None:            # nc muss je Anfrage steigen: Anfragen nacheinander
            async with self.lock:
                return await self._call(method, params, timeout)
        return await self._call(method, params, timeout)

    async def _call(self, method, params, timeout):
        end = self.loop.time() + timeout
        for attempt in range(3):
            r = await self._once(method, params, end - self.loop.time(), True)
            err = r.get("error")
            if not err:
                return r.get("result")
            code = err.get("code") if isinstance(err, dict) else None
            msg = (err.get("message") if isinstance(err, dict) else None) or str(err)
            if code == 429 and attempt == 0:       # Firmware 2.0: Nonce gewechselt, Anfrage nicht ausgefuehrt
                await asyncio.sleep(0.2)
                continue
            if code != 401:
                raise RuntimeError(msg)
            pw = password(self.dev)
            if not pw:
                raise AuthError("Gerät hat ein Passwort – unter Einstellungen → Verbindungswege eintragen")
            try:
                ch = json.loads(msg)
            except Exception:
                raise AuthError(f"Anmeldung abgelehnt: {msg}")
            if self.auth is not None and self.auth.pw == pw and attempt > 0 and not ch.get("stale"):
                raise AuthError("Passwort falsch")
            if self.auth is None or self.auth.pw != pw:
                self.auth = Auth(pw)
            self.auth.challenge(ch)
        raise AuthError("Anmeldung fehlgeschlagen")

    def call_sync(self, method, params=None, timeout=6.0):
        if self.closed:
            raise NotSent("WebSocket getrennt")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:              # nie die eigene Schleife blockieren
            raise NotSent("WebSocket aus der eigenen Schleife")
        fut = asyncio.run_coroutine_threadsafe(self.call(method, params, timeout), self.loop)
        try:
            return fut.result(timeout + 3)
        except TimeoutError:                  # (cf.TimeoutError ist seit Python 3.11 dasselbe)
            fut.cancel()
            if self.kind == "in":             # haengt die Verbindung? neu aufbauen
                reconnect(self.dev)
            raise TimeoutError(f"{dev_name(self.dev)} antwortet nicht (WebSocket)")


# ======================= Meldungen an bus.py =======================
_q = queue.Queue(maxsize=5000)
_full_warned = [0.0]


def _dispatch(dev, method, params, via_):
    try:
        _q.put_nowait((dev, method, params, via_))
    except queue.Full:
        if time.time() - _full_warned[0] > 60:
            _full_warned[0] = time.time()
            print("WebSocket: Warteschlange voll – Meldungen verworfen", flush=True)


def _worker():
    while True:
        dev, m, p, v = _q.get()
        try:
            if m == "_lost":
                _check_lost(dev)
            elif HANDLER:
                HANDLER(dev, m, p, v)
        except Exception as e:
            print(f"WebSocket {dev} {m}: {e}", flush=True)


def _check_lost(dev):
    """Verbindung weg: Meldet das Geraet noch ueber einen anderen Weg? Sonst kurz per HTTP nachfragen und erst
    dann offline melden. Schlafende Batteriegeraete trennen beim Einschlafen – das ist kein Ausfall."""
    if push_live(dev):
        return
    r = _row(dev)
    if not r or sleepy(dev, r["comp"]):
        return
    if http_capable(r):
        try:
            gen2.rpc(r["ip"], "Sys.GetStatus", password=password(dev), timeout=4)
            return                                # erreichbar: HTTP-Abfrage uebernimmt
        except Exception:
            pass
    if HANDLER:
        HANDLER(dev, "_offline", None, "ws")


# ======================= Befehle: Wege =======================
def routes(dev, broker_ok):
    """Reihenfolge der Wege fuer einen Befehl an dev."""
    dev = real(dev)
    p = pref(dev) if ENABLED else "auto"
    c = ws_conn(dev) if ENABLED else None
    mq = MQTT_ON.get(dev)
    r = _row(dev)
    h = ENABLED and http_capable(r)
    out = []
    if p == "http":
        return (["http"] if h else []) or (["mqtt"] if broker_ok else [])
    if c and p == "auto":
        out.append("ws")
    if broker_ok and mq is True:
        out.append("mqtt")
    if c and p == "mqtt":
        out.append("ws")
    if h:
        out.append("http")
    if broker_ok and (mq is None or (mq is False and not h)):
        out.append("mqtt")                         # unbekannt (oder einziger Weg): versuchen wie bisher
    return out


def ws_call(dev, method, params=None, timeout=6.0):
    c = ws_conn(dev)
    if not c:
        raise NotSent("kein WebSocket")
    STATS["ws_calls"] += 1
    return c.call_sync(method, params, timeout)


def http_call(dev, method, params=None, timeout=6.0):
    r = _row(dev)
    if not http_capable(r):
        raise NotSent("keine IP")
    STATS["http_calls"] += 1
    try:
        return gen2.rpc(r["ip"], method, params, password=password(dev), timeout=timeout)
    except urllib.error.URLError as e:          # Verbindungsaufbau gescheitert: nichts gesendet
        raise NotSent(f"HTTP {r['ip']}: {getattr(e, 'reason', e)}")
    except RuntimeError as e:
        if "Passwort" in str(e) or str(e).startswith("HTTP 40"):
            raise AuthError(f"HTTP: {e}")        # abgewiesen, nicht ausgefuehrt
        raise


# ======================= Eingehend: Cloud verbindet sich mit ws://<ip>/rpc =======================
def _http_status(e):
    for a in ("status_code",):
        if isinstance(getattr(e, a, None), int):
            return getattr(e, a)
    resp = getattr(e, "response", None)
    for a in ("status_code", "status"):
        v = getattr(resp, a, None)
        if isinstance(v, int):
            return v
    m = re.search(r"HTTP (\d{3})", str(e))
    return int(m.group(1)) if m else None


def _short(e):
    s = str(e) or e.__class__.__name__
    return s if len(s) < 160 else s[:157] + "…"


async def _reader(ws, conn):
    try:
        async for msg in ws:
            if isinstance(msg, bytes):
                msg = msg.decode("utf-8", "replace")
            conn.on_text(msg)
    except Exception:
        pass


async def _inbound(dev, ip):
    st = ST.setdefault(dev, {})
    st.update(ip=ip)
    fails = 0
    while True:
        st.update(state="verbinde", next=None)
        delay = None
        conn = None
        t0 = time.time()
        try:
            async with websockets.connect(f"ws://{ip}/rpc", open_timeout=8, ping_interval=25, ping_timeout=15,
                                          close_timeout=2, max_size=1 << 21, **_WS_KW) as ws:
                conn = Conn(dev, "in", asyncio.get_running_loop(), ws.send, ip)
                conn.closer = ws.close
                rd = asyncio.create_task(_reader(ws, conn))
                try:
                    info = await conn.call("Shelly.GetDeviceInfo", None, 8) or {}
                    if info.get("id") and str(info["id"]).lower() != dev.lower():
                        raise Mismatch(info["id"])
                    full = await conn.call("Shelly.GetStatus", None, 10) or {}   # mit src: ab jetzt Benachrichtigungen
                    with _lock:
                        CONN_IN[dev] = conn
                    st.update(state="ok", err="", since=time.time(), auth=bool(info.get("auth_en")),
                              ver=info.get("ver"))
                    _dispatch(dev, "_info", {k: info.get(k) for k in ("model", "app", "ver", "mac", "gen", "name")}, "ws")
                    _dispatch(dev, "NotifyFullStatus", full, "ws")
                    await rd
                finally:
                    rd.cancel()
            if time.time() - t0 < 30:
                fails += 1
            else:
                fails = 0
            st.update(state="getrennt", err="Gerät hat die Verbindung beendet")
            delay = min(300, 2 * 2 ** min(fails, 7)) if fails else 2
        except asyncio.CancelledError:
            raise
        except Mismatch as e:
            st.update(state="fehler", err=f"Unter {ip} antwortet jetzt {e} – IP veraltet")
            delay = 600
        except AuthError as e:
            st.update(state="passwort", err=str(e))
            delay = 900
        except Exception as e:
            code = _http_status(e)
            if code == 401:
                st.update(state="passwort", err=f"Gerät verlangt Anmeldung beim Verbindungsaufbau (HTTP {code})")
                delay = 900
            elif code and code != 101:
                st.update(state="nicht unterstützt", err=f"Kein WebSocket (HTTP {code})")
                delay = 3600
            else:
                fails += 1
                st.update(state="getrennt", err=_short(e))
                delay = min(300, 5 * 2 ** min(fails - 1, 6))
        finally:
            if conn:
                conn.drop()
                with _lock:
                    if CONN_IN.get(dev) is conn:
                        del CONN_IN[dev]
                        _dispatch(dev, "_lost", None, "ws")
        st["next"] = time.time() + delay
        await asyncio.sleep(delay)


def inbound_targets():
    if not ENABLED or websockets is None or not cfg()["in"] or _demo():
        return {}
    out = {}
    for r in q("SELECT id, ip, gen, comp, info, hidden, model FROM devices WHERE COALESCE(ip,'')!='' "
               "AND id NOT LIKE '%~%' AND COALESCE(gen,0)>=2"):
        if ws_capable(r) and pref(r["id"]) == "auto":
            out[r["id"]] = r["ip"].strip()
    return out


def _sync_tasks():
    want = inbound_targets()
    for dev, (t, ip) in list(TASKS.items()):
        if dev not in want or want[dev] != ip or t.done():
            t.cancel()
            TASKS.pop(dev, None)
            if dev not in want:
                ST.pop(dev, None)
    for dev, ip in want.items():
        if dev not in TASKS:
            TASKS[dev] = (LOOP.create_task(_inbound(dev, ip)), ip)


async def _manager():
    global _wake_ev
    _wake_ev = asyncio.Event()
    while True:
        try:
            _sync_tasks()
        except Exception as e:
            print("WebSocket:", e, flush=True)
        try:
            await asyncio.wait_for(_wake_ev.wait(), 30)
        except asyncio.TimeoutError:
            pass
        _wake_ev.clear()


def wake():
    if LOOP is not None and _wake_ev is not None:
        LOOP.call_soon_threadsafe(_wake_ev.set)


def reconnect(dev):
    """Eingehende Verbindung neu aufbauen (Haenger, neues Passwort, Knopf in der Oberflaeche)."""
    dev = real(dev)
    if LOOP is None:
        return

    def go():
        t = TASKS.pop(dev, None)
        if t:
            t[0].cancel()
        if _wake_ev is not None:
            _wake_ev.set()
    LOOP.call_soon_threadsafe(go)


def kick(dev):
    """Geraet ist gerade (wieder) da, z. B. nach Neustart per MQTT gemeldet: Wartezeit abkuerzen."""
    s = ST.get(real(dev))
    if s and s.get("state") not in ("ok", "verbinde") and real(dev) in TASKS:
        reconnect(dev)


def _run_loop():
    asyncio.set_event_loop(LOOP)
    LOOP.create_task(_manager())
    LOOP.run_forever()


# ======================= Ausgehend: Geraet verbindet sich mit der Cloud =======================
@router.websocket("/shelly/ws/{tok}")
async def ws_server(ws: WebSocket, tok: str):
    c = cfg()
    if not ENABLED or not c["out"] or not c["token"] or not hmac.compare_digest(tok, c["token"]):
        await ws.close(code=1008)
        return
    sub = "json-rpc" if "json-rpc" in (ws.scope.get("subprotocols") or []) else None
    await ws.accept(subprotocol=sub)
    peer = ws.client.host if ws.client else None
    conn = None
    try:
        while True:
            txt = await ws.receive_text()
            try:
                d = json.loads(txt)
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            if conn is None:
                src = str(d.get("src") or "")
                if not OUT_ID.match(src):
                    await ws.close(code=1008)
                    return
                conn = Conn(src, "out", asyncio.get_running_loop(), ws.send_text, peer)
                conn.closer = ws.close
                with _lock:
                    old = CONN_OUT.get(src)
                    CONN_OUT[src] = conn
                if old:
                    old.drop()
                OUT_ST[src] = {"ts": time.time(), "ip": peer, "err": ""}
                asyncio.get_running_loop().create_task(_out_hello(conn))
            conn.on_frame(d)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        if conn:
            OUT_ST.setdefault(conn.dev, {})["err"] = _short(e)
    finally:
        if conn:
            conn.drop()
            OUT_ST.setdefault(conn.dev, {})["end"] = time.time()
            with _lock:
                if CONN_OUT.get(conn.dev) is conn:
                    del CONN_OUT[conn.dev]
                    _dispatch(conn.dev, "_lost", None, "wso")


async def _out_hello(conn):
    """Erste Anfrage ueber den ausgehenden WebSocket: Geraeteinfo – zeigt zugleich, ob Befehle zurueck gehen."""
    try:
        info = await conn.call("Shelly.GetDeviceInfo", None, 8) or {}
        conn.rpc_ok = True
        _dispatch(conn.dev, "_info", {k: info.get(k) for k in ("model", "app", "ver", "mac", "gen", "name")}, "wso")
    except Exception as e:
        conn.rpc_ok = False
        OUT_ST.setdefault(conn.dev, {})["err"] = f"Befehle zurück gehen nicht: {_short(e)}"
    if conn.ip and _ip_ok(conn.ip):
        _dispatch(conn.dev, "_wifi", {"ip": conn.ip, "weak": True}, "wso")


# ======================= HTTP-Abfrage fuer Geraete ohne Push =======================
_pool = cf.ThreadPoolExecutor(8, thread_name_prefix="shelly-http")


def poll_targets():
    c = cfg()
    if not ENABLED or not c["poll"] or _demo():
        return []
    out = []
    for r in q("SELECT id, ip, gen, comp, info, hidden, model FROM devices WHERE COALESCE(ip,'')!='' "
               "AND id NOT LIKE '%~%' AND COALESCE(gen,0)>=2 AND hidden=0"):
        if not http_capable(r) or sleepy(r["id"], r["comp"]):
            continue
        p = pref(r["id"])
        if p == "http" or not push_live(r["id"]):
            out.append((r["id"], r["ip"].strip()))
    return out


def _poll_one(dev, ip):
    h = HTTP.setdefault(dev, {"fails": 0})
    try:
        st = gen2.rpc(ip, "Shelly.GetStatus", password=password(dev), timeout=4)
        h.update(ok=time.time(), err="", fails=0)
        _dispatch(dev, "NotifyFullStatus", st or {}, "http")
    except Exception as e:
        h["fails"] = h.get("fails", 0) + 1
        h["err"] = _short(e)
        h["next"] = time.time() + min(300, (cfg()["poll"] or 15) * 2 ** min(h["fails"], 5))


def _poll_loop():
    time.sleep(20)                                # erst MQTT-Stand (online) abwarten
    busy = {}
    while True:
        try:
            now = time.time()
            for dev, ip in poll_targets():
                h = HTTP.setdefault(dev, {"fails": 0})
                if h.get("next", 0) > now or (busy.get(dev) and not busy[dev].done()):
                    continue
                h["next"] = now + (cfg()["poll"] or 15)
                busy[dev] = _pool.submit(_poll_one, dev, ip)
        except Exception as e:
            print("HTTP-Abfrage:", e, flush=True)
        time.sleep(2)


# ======================= Ausgehenden WebSocket am Geraet einrichten =======================
def setup_outbound(dev, enable=True, force=False, request=None):
    """Ws.SetConfig am Geraet: server = Adresse dieser Cloud. Neustart, wenn das Geraet es verlangt."""
    if BUS is None:
        raise RuntimeError("Cloud startet noch")
    dev = real(dev)
    url = out_url(request)
    if enable and not url:
        raise RuntimeError("Adresse der Cloud für die Geräte fehlt (Einstellungen → Verbindungswege)")
    cur = BUS.rpc(dev, "Ws.GetConfig") or {}
    if enable:
        if cur.get("enable") and cur.get("server") == url:
            return {"id": dev, "changed": False, "restarted": False}
        if cur.get("enable") and cur.get("server") and "/shelly/ws/" not in str(cur.get("server")) and not force:
            raise RuntimeError(f"Ausgehender WebSocket ist schon auf {cur.get('server')} eingestellt – mit "
                               "„trotzdem umstellen“ ersetzen.")
        res = BUS.rpc(dev, "Ws.SetConfig", {"config": {"enable": True, "server": url, "ssl_ca": "*"}}) or {}
    else:
        if not cur.get("enable"):
            return {"id": dev, "changed": False, "restarted": False}
        if cur.get("server") and "/shelly/ws/" not in str(cur.get("server")) and not force:
            raise RuntimeError(f"Ausgehender WebSocket zeigt auf {cur.get('server')} (nicht diese Cloud) – nicht geändert.")
        res = BUS.rpc(dev, "Ws.SetConfig", {"config": {"enable": False}}) or {}
    rest = bool(res.get("restart_required"))
    if rest:
        try:
            BUS.rpc(dev, "Shelly.Reboot", {"delay_ms": 1000}, timeout=4)
        except Exception:
            pass
    return {"id": dev, "changed": True, "restarted": rest}


def outbound_candidates():
    return [r["id"] for r in q("SELECT id, ip, gen, comp, info, hidden, model FROM devices WHERE id NOT LIKE '%~%' "
                               "AND COALESCE(gen,0)>=2 AND hidden=0 AND online=1")
            if SHELLY_ID.match(r["id"])]


# ======================= Oberflaeche =======================
def need(request, role):
    u = request.state.user
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(u["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _dev_view(r, now):
    dev = r["id"]
    d = dcfg(dev)
    s = ST.get(dev) or {}
    ci, co = CONN_IN.get(dev), CONN_OUT.get(dev)
    h = HTTP.get(dev) or {}
    o = OUT_ST.get(dev) or {}
    return {
        "id": dev, "name": r["name"] or "", "ip": r["ip"] or "", "model": r["model"] or "", "online": bool(r["online"]),
        "via": via(dev), "pref": d.get("pref") or "auto", "pw_set": bool(d.get("pw")),
        "pagurus": is_pagurus_row(r), "sleepy": sleepy(dev, r["comp"]),
        "ws_capable": ws_capable(r),
        "ws": {"state": "ok" if ci and not ci.closed else s.get("state") or "", "err": s.get("err") or "",
               "since": ci.since if ci else s.get("since"), "next": s.get("next"), "auth": s.get("auth")},
        "out": {"on": bool(co and not co.closed), "since": co.since if co else None, "ip": (co.ip if co else o.get("ip")),
                "rpc": co.rpc_ok if co else None, "last": o.get("ts"), "err": o.get("err") or ""},
        "mqtt": MQTT_ON.get(dev),
        "http": {"ok": h.get("ok"), "err": h.get("err") or "", "polled": dev in dict(_last_poll[0])},
    }


_last_poll = [[]]


def view(request=None):
    c = cfg()
    now = time.time()
    try:
        _last_poll[0] = poll_targets()
    except Exception:
        _last_poll[0] = []
    rows = q("SELECT id, name, ip, gen, comp, info, hidden, model, online FROM devices WHERE id NOT LIKE '%~%' "
             "AND COALESCE(gen,0)>=2 AND hidden=0 ORDER BY COALESCE(NULLIF(name,''), id)")
    devs = [_dev_view(r, now) for r in rows if SHELLY_ID.match(r["id"]) or is_pagurus_row(r) or r["id"] in CONN_OUT]
    return {"enabled": ENABLED, "available": websockets is not None, "in": c["in"], "out": c["out"],
            "url": c["url"], "url_eff": out_url(request), "base_eff": out_base(request), "pw_set": bool(c["pw"]),
            "env_pw": bool(os.environ.get("SHELLY_PASSWORD")), "poll": c["poll"], "demo": _demo(),
            "count": {"ws": sum(1 for x in devs if x["via"] == "ws"), "wso": sum(1 for x in devs if x["via"] == "wso"),
                      "mqtt": sum(1 for x in devs if x["via"] == "mqtt"), "http": sum(1 for x in devs if x["via"] == "http")},
            "stats": STATS, "devices": devs}


@router.get("/api/shellyws")
def api_view(request: Request):
    need(request, "admin")
    return view(request)


@router.post("/api/shellyws/config")
async def api_cfg(request: Request):
    need(request, "admin")
    d = await request.json()
    with _clock:
        c = dict(cfg())
        for k in ("in", "out"):
            if k in d:
                c[k] = bool(d[k])
        if "url" in d:
            u = str(d["url"] or "").strip()
            if u and not re.match(r"^(wss?://)?[A-Za-z0-9.\-\[\]:]+(/.*)?$", u):
                raise HTTPException(400, "Adresse ungültig (z. B. ws://192.168.4.102:8080)")
            c["url"] = u
        if "poll" in d:
            try:
                c["poll"] = max(0, min(600, int(d["poll"])))
            except (TypeError, ValueError):
                raise HTTPException(400, "Abfrage-Intervall ungültig")
        if d.get("pw_clear"):
            c["pw"] = ""
        elif d.get("pw"):
            c["pw"] = str(d["pw"])
        if d.get("new_token"):
            c["token"] = secrets.token_urlsafe(12)
        _save(c)
    token()
    wake()
    if d.get("pw") or d.get("pw_clear"):
        for dev, s in list(ST.items()):
            if s.get("state") == "passwort":
                reconnect(dev)
    return view(request)


@router.post("/api/shellyws/dev/{dev}")
async def api_dev(dev: str, request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        set_dev(dev, pref=d.get("pref"), pw=("" if d.get("pw_clear") else d.get("pw") or None))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if d.get("pw") or d.get("pw_clear"):
        reconnect(dev)
    return view(request)


@router.post("/api/shellyws/dev/{dev}/reconnect")
def api_reconnect(dev: str, request: Request):
    need(request, "admin")
    reconnect(dev)
    HTTP.pop(real(dev), None)
    return {"ok": True}


@router.post("/api/shellyws/dev/{dev}/outbound")
async def api_outbound(dev: str, request: Request):
    need(request, "admin")
    d = await request.json() if (await request.body()) else {}
    try:
        return await asyncio.to_thread(setup_outbound, dev, bool(d.get("enable", True)), bool(d.get("force")), request)
    except Exception as e:
        raise HTTPException(400, f"{dev_name(dev)}: {e}")


@router.post("/api/shellyws/outbound-all")
async def api_outbound_all(request: Request):
    """Bei allen erreichbaren Shelly Gen2+ den ausgehenden WebSocket auf diese Cloud stellen (fremde Ziele bleiben)."""
    need(request, "admin")
    d = await request.json() if (await request.body()) else {}
    enable = bool(d.get("enable", True))

    def one(dev):
        try:
            return {**setup_outbound(dev, enable, False, request), "ok": True}
        except Exception as e:
            return {"id": dev, "ok": False, "err": str(e)}

    def run_all():
        with cf.ThreadPoolExecutor(6) as ex:
            return list(ex.map(one, outbound_candidates()))
    out = await asyncio.to_thread(run_all)
    return {"results": out, "view": view(request)}


# ======================= Start =======================
def start(bus, handler):
    """Aus pagurus_cloud.startup: Schleife fuer eingehende Verbindungen, Meldungs-Arbeiter, HTTP-Abfrage."""
    global BUS, HANDLER, LOOP
    BUS, HANDLER = bus, handler
    threading.Thread(target=_worker, daemon=True, name="shelly-ws-msg").start()
    if not ENABLED:
        print("Shelly-WebSocket: abgeschaltet (SHELLY_WS=0)", flush=True)
        return
    token()
    threading.Thread(target=_poll_loop, daemon=True, name="shelly-http-poll").start()
    if websockets is None:
        print("Shelly-WebSocket: Python-Paket websockets fehlt – nur MQTT/HTTP", flush=True)
        return
    LOOP = asyncio.new_event_loop()
    threading.Thread(target=_run_loop, daemon=True, name="shelly-ws").start()
