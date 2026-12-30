# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Plugin Omada: TP-Link-Omada-Controller anzeigen (Access Points, Switches, Router, Clients)
und steuern (omada_set.py).

Der Controller bleibt ein eigenes Geraet, das WLAN haengt nicht an der Cloud. Gelesen wird ueber die offizielle
Open API (Client-Modus: Client-ID + Secret, im Controller unter Globale Ansicht → Einstellungen → Plattform-Integration
→ Open API). Diese Datei liest nur (Client-Liste ab Controller 6 ist ein POST, aendert aber nichts), geschaltet wird
in omada_set.py und nur auf Klick, Regel oder Zeitplan.

- Mehrere Controller (Setting omada.controllers), je Controller alle Standorte, die der Zugang sehen darf.
- Je Abfrage: Geraete, verbundene Clients, WAN-Zustand der Router. Funkkanaele der APs alle 5 min.
- Meldungen (Art „omada“): Access Point/Switch/Router getrennt, Internet weg, Controller nicht erreichbar – jeweils
  erst nach „delay“ Minuten, und nur fuer das, was schon einmal in Ordnung war. Nach einer gemeldeten Stoerung kommt
  auch „wieder da“. Zustand in omada_state, damit ein Neustart der Cloud nichts doppelt meldet.
- WLAN je Cloud-Geraet (wifi_of): Zuordnung ueber die MAC.
- Anwesenheit: Die Clients des Heim-Standorts gehen an anwesenheit.omada_feed. Andere Standorte zaehlen nie – sonst
  waere jemand „zuhause“, dessen Handy in der Ferienwohnung im WLAN haengt.
Abschaltbar: OMADA=0 (Standard aus, Einstellungen → Plugins).
"""
import asyncio
import http.client
import json
import os
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, HTTPException, Request

import core
import omada_set
from core import alert, q, set_setting, setting

ENABLED = os.environ.get("OMADA", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
router = APIRouter()
_lock = threading.RLock()
_wake = threading.Event()
ST = {}                     # Controller-ID -> Laufzeitstand (siehe _new_st)
_POE = {}                   # Ziel -> seit wann der PoE-Port auf das Wiedereinschalten wartet
_API = {}                   # Controller-ID -> (Zugangsdaten, Api)
WIFI = {}                   # MAC (12 hex) -> {ap, rssi, ssid, band, channel, ts}
WIFI_S = 180                # s: so lange gilt ein Empfangswert
RADIO_S = 300
TIMEOUT = 10
DEF = {"controllers": [], "alerts": {"dev": True, "wan": True, "ctrl": True, "delay": 5}}
CDEF = {"id": "", "name": "", "url": "", "cid": "", "client_id": "", "secret": "", "verify": False, "poll": 30,
        "home": "", "presence": True}
TOKEN_ERR = (-44106, -44111, -44112, -44113, -44116)
TYPE = {"ap": "Access Point", "switch": "Switch", "gateway": "Router", "olt": "OLT"}
DETAIL = {0: "getrennt", 1: "getrennt", 10: "wird eingerichtet", 11: "wird konfiguriert", 12: "Update läuft",
          13: "startet neu", 14: "verbunden", 15: "verbunden (Mesh)", 16: "verbunden", 17: "verbunden (Mesh)",
          20: "wartet auf Übernahme", 21: "wartet auf Übernahme", 22: "wird übernommen", 23: "wird übernommen",
          24: "Übernahme fehlgeschlagen", 25: "Übernahme fehlgeschlagen", 26: "fremd verwaltet",
          27: "fremd verwaltet", 30: "meldet sich nicht", 31: "meldet sich nicht", 32: "meldet sich nicht",
          33: "meldet sich nicht", 40: "isoliert", 41: "isoliert", 102: "Firmware nicht unterstützt"}
CATEGORY = {0: "getrennt", 1: "verbunden", 2: "wartet", 3: "meldet sich nicht", 4: "isoliert"}
SPEED = {1: "10 Mbit/s", 2: "100 Mbit/s", 3: "1 Gbit/s", 4: "2,5 Gbit/s", 5: "10 Gbit/s", 6: "5 Gbit/s",
         7: "25 Gbit/s", 8: "100 Gbit/s"}
BAND = {0: "2,4 GHz", 1: "5 GHz", 2: "5 GHz", 3: "6 GHz"}


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def norm_mac(m):
    m = re.sub(r"[^0-9a-f]", "", str(m or "").lower())
    return m if len(m) == 12 else ""


# ======================= Open API =======================
class Api:
    """Zugang zu einem Controller. c: {url, cid, client_id, secret, verify}. Nutzt auch anwesenheit.py."""

    def __init__(self, c):
        self.c = c
        self.tok, self.exp, self.cid = "", 0, c.get("cid") or ""
        self.ver = ""
        self.clients_v = None                    # "v1" (Controller 5) oder "v2" (ab 6), wird ausprobiert
        self.ctx = ssl.create_default_context()
        if not c.get("verify"):
            self.ctx.check_hostname = False
            self.ctx.verify_mode = ssl.CERT_NONE   # Controller im Heimnetz hat meist ein eigenes Zertifikat

    def _req(self, method, path, body=None, tok=None, headers=None):
        h = {"Content-Type": "application/json", "Accept": "application/json", **(headers or {})}
        if tok:
            h["Authorization"] = "AccessToken=" + tok
        req = urllib.request.Request(self.c["url"].rstrip("/") + path, method=method, headers=h,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=self.ctx) as r:
                raw = r.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise ConnectionError(f"nicht erreichbar ({getattr(e, 'reason', None) or e})")
        try:
            j = json.loads(raw or b"{}")
        except ValueError:
            j = None
        if not isinstance(j, dict):
            raise RuntimeError("Antwort ist nicht vom Omada-Controller – Adresse und Port prüfen")
        return j

    def info(self):
        """/api/info braucht keine Anmeldung: Omada-ID und Version."""
        r = self._req("GET", "/api/info").get("result") or {}
        self.ver = str(r.get("controllerVer") or "")
        return r

    def omada_id(self):
        if not self.cid:
            self.cid = str(self.info().get("omadacId") or "")
            if not self.cid:
                raise RuntimeError("Omada-ID nicht gefunden – im Controller unter Open API → Anzeigen ablesen")
        return self.cid

    def token(self, force=False):
        cid = self.omada_id()
        if force or not self.tok or time.time() >= self.exp:
            j = self._req("POST", "/openapi/authorize/token?grant_type=client_credentials",
                          {"omadacId": cid, "client_id": self.c["client_id"], "client_secret": self.c["secret"]})
            r = j.get("result") or {}
            if j.get("errorCode") != 0 or not r.get("accessToken"):
                raise RuntimeError(f"Anmeldung am Controller abgelehnt: {j.get('msg') or j.get('errorCode')}")
            self.tok, self.exp = r["accessToken"], time.time() + int(r.get("expiresIn") or 7200) - 120
        return self.tok

    def call(self, method, path, body=None, headers=None):
        """Abfrage unter /openapi/<v>/<omada-id>…; path mit {cid}. Liefert result, Fehler als RuntimeError."""
        for attempt in (0, 1):
            tok = self.token(force=bool(attempt))
            try:
                j = self._req(method, path.replace("{cid}", self.cid), body, tok, headers)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not attempt:
                    continue
                raise RuntimeError(f"HTTP {e.code}")
            if j.get("errorCode") in TOKEN_ERR and not attempt:
                continue
            if j.get("errorCode") != 0:
                raise RuntimeError(str(j.get("msg") or f"Fehler {j.get('errorCode')}"))
            return j.get("result")

    def pages(self, method, path, size=1000, extra=None, headers=None):
        out = []
        for page in range(1, 11):
            if method == "GET":
                r = self.call("GET", f"{path}?page={page}&pageSize={size}", headers=headers)
            else:
                r = self.call(method, path, {"page": page, "pageSize": size, **(extra or {})}, headers)
            if isinstance(r, list):              # manche Listen kommen ohne Seiten
                return out + r
            data = (r or {}).get("data") or []
            out += data
            if len(data) < size:
                break
        return out

    def sites(self):
        return [{"id": s.get("siteId") or s.get("id"), "name": s.get("name") or "Standort", "primary": bool(s.get("primary"))}
                for s in self.pages("GET", "/openapi/v1/{cid}/sites", 100) if s.get("siteId") or s.get("id")]

    def devices(self, site):
        return self.pages("GET", f"/openapi/v1/{{cid}}/sites/{site}/devices")

    def clients(self, site):
        """Verbundene Clients. Controller 5: GET v1, ab 6: POST v2 (scope 1 = online ist dort Standard)."""
        err = None
        for v in [self.clients_v] if self.clients_v else ["v2", "v1"]:
            try:
                out = self.pages("POST" if v == "v2" else "GET", f"/openapi/{v}/{{cid}}/sites/{site}/clients")
                self.clients_v = v
                return [e for e in out if e.get("active") is not False]
            except RuntimeError as e:
                err = err or e
        self.clients_v = None                    # naechstes Mal wieder beide probieren (Controller-Update)
        raise err

    def wan(self, site, mac):
        r = self.call("GET", f"/openapi/v1/{{cid}}/sites/{site}/gateways/{mac}/wan-status")
        return r if isinstance(r, list) else (r or {}).get("data") or []

    def radios(self, site, mac):
        return self.call("GET", f"/openapi/v1/{{cid}}/sites/{site}/aps/{mac}/radios") or {}


# ======================= Einstellungen =======================
def cfg():
    c = setting("omada") or {}
    return {"controllers": [{**CDEF, **x} for x in c.get("controllers") or [] if isinstance(x, dict) and x.get("id")],
            "alerts": {**DEF["alerts"], **(c.get("alerts") or {})}}


def ready(c):
    return bool(c.get("url") and c.get("client_id") and c.get("secret"))


def clean_url(u):
    """Aus der Adresszeile kopiert: nur Protokoll, Rechner und Port behalten."""
    u = str(u or "").strip()
    if u and not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    try:
        port = p.port
    except ValueError:
        port = -1
    if not p.hostname or port == -1 or not re.fullmatch(r"[A-Za-z0-9.\-:]+", p.hostname):
        raise HTTPException(400, "Adresse des Controllers, z. B. https://192.168.0.30")
    host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
    return f"{p.scheme.lower()}://{host}" + (f":{port}" if port else "")


def takes_presence():
    """Liefert das Plugin die Handys fuer die Anwesenheit? Dann fragt anwesenheit.py nicht selbst."""
    return ENABLED and any(c["presence"] and ready(c) for c in cfg()["controllers"])


def _import():
    """Zugang uebernehmen, der bisher unter Anwesenheit eingetragen war (bleibt dort fuer den Fall ohne Plugin)."""
    if setting("omada") is not None:
        return
    o = (setting("anwesenheit") or {}).get("omada") or {}
    if ready(o):
        set_setting("omada", {"controllers": [{**CDEF, **{k: o[k] for k in CDEF if k in o}, "id": secrets.token_hex(4),
                                               "name": "Omada", "home": o.get("site") or ""}],
                              "alerts": dict(DEF["alerts"])})


# ======================= Abfrage =======================
def _new_st():
    return {"ok": None, "err": "", "ts": 0, "try": 0, "ver": "", "sites": [], "radios": {}, "radio_ts": {}, "ctl": {}}


def api_of(c):
    key = tuple(c.get(k) for k in ("url", "cid", "client_id", "secret", "verify"))
    with _lock:
        a = _API.get(c["id"])
        if not a or a[0] != key:
            a = _API[c["id"]] = (key, Api(c))
        return a[1]


def _int(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _dev(d):
    cat, det = _int(d.get("status")), _int(d.get("detailStatus"))
    if cat is None and det is not None:
        cat = 0 if det < 10 else 1 if det < 20 else 2 if det < 30 else 3 if det < 40 else 4
    seen = _int(d.get("lastSeen"))
    return {"mac": norm_mac(d.get("mac")), "raw_mac": str(d.get("mac") or ""), "name": d.get("name") or d.get("mac") or "?",
            "type": str(d.get("type") or "").lower(), "model": d.get("model") or d.get("modelName") or "",
            "ip": d.get("ip") or "", "fw": d.get("version") or d.get("firmwareVersion") or "",
            "cat": cat, "status": DETAIL.get(det) or CATEGORY.get(cat) or "unbekannt",
            "cpu": _int(d.get("cpuUtil")), "mem": _int(d.get("memUtil")), "uptime": d.get("uptime") or "",
            "seen": seen / 1000 if seen else None, "uplink": d.get("uplinkDeviceName") or "",
            "uplink_port": d.get("uplinkDevicePort") or "", "link": SPEED.get(_int(d.get("linkSpeed")) or 0, ""),
            "mesh": det in (15, 17)}


def _client(e):
    wl = e.get("wireless")
    if wl is None:
        wl = e.get("connectDevType") == "ap" or bool(e.get("ssid"))
    o = {"mac": norm_mac(e.get("mac")), "name": e.get("name") or e.get("hostName") or "", "ip": e.get("ip") or "",
         "wireless": bool(wl), "uptime": _int(e.get("uptime")), "vendor": e.get("vendor") or "",
         "guest": bool(e.get("guest"))}
    if wl:
        rssi = _int(e.get("rssi"))
        o.update(ap=e.get("apName") or "", ap_mac=norm_mac(e.get("apMac")), ssid=e.get("ssid") or "",
                 rssi=rssi if rssi is not None and rssi < 0 else None, signal=_int(e.get("signalLevel")),
                 band=BAND.get(_int(e.get("radioId")), ""), channel=_int(e.get("channel")))
    else:
        o.update(ap="", ap_mac="", ssid="", net=e.get("networkName") or "",
                 at=e.get("switchName") or e.get("gatewayName") or "",
                 port=e.get("portName") or e.get("standardPort") or (str(e["port"]) if e.get("port") else ""))
    return o


def _wan(p):
    """Ein WAN-Anschluss; None = LAN-Port. up: Internet da? (None = Router sagt nichts dazu)"""
    if p.get("mode") not in (0, None) or (p.get("mode") is None and p.get("type") == 2):
        return None
    st, net, det = (_int(p.get(k)) for k in ("status", "internetState", "onlineDetection"))
    vals = [v for v in (st, net, det) if v is not None]
    return {"port": str(p.get("port") if p.get("port") is not None else p.get("name") or "?"),
            "name": p.get("portDesc") or p.get("name") or f"WAN {p.get('port')}",
            "up": all(v == 1 for v in vals) if vals else None, "link": st == 1, "ip": p.get("ip") or "",
            "latency": _int(p.get("latency")), "loss": p.get("loss"), "proto": p.get("proto") or "",
            "rx": _int(p.get("rxRate")), "tx": _int(p.get("txRate"))}


def _radios(r):
    """Kanal und Auslastung je Band; Felder, die der Controller nicht liefert, fehlen einfach."""
    out = []
    for k, band in (("wp2g", "2,4 GHz"), ("wp5g", "5 GHz"), ("wp5g2", "5 GHz-2"), ("wp6g", "6 GHz")):
        w = r.get(k)
        if not isinstance(w, dict) or not w:
            continue
        ch = re.match(r"\d+", str(w.get("actualChannel") or ""))
        ut = [_int(w.get(x)) for x in ("txUtil", "rxUtil", "interUtil")]
        out.append({"band": band, "channel": int(ch.group()) if ch else None,
                    "util": min(100, sum(x for x in ut if x is not None)) if any(x is not None for x in ut) else None})
    return out


def poll(c):
    """Einen Controller abfragen. Fehler einzelner Teile stehen am Standort (warn), der Rest bleibt nutzbar."""
    st = ST.setdefault(c["id"], _new_st())
    st["try"] = now = time.time()
    api = api_of(c)
    try:
        if not st["ver"]:
            try:
                st["ver"] = api.info() and api.ver
            except (RuntimeError, urllib.error.HTTPError):
                pass                             # Controller in der TP-Link-Cloud kennt /api/info nicht
        sites = []
        for s in api.sites():
            x = {**s, "warn": [], "devices": None, "clients": None, "wan": {}}
            try:
                x["devices"] = [d for d in map(_dev, api.devices(s["id"])) if d["mac"]]
            except RuntimeError as e:
                x["warn"].append(f"Geräte: {e}")
            try:
                x["clients"] = [k for k in map(_client, api.clients(s["id"])) if k["mac"]]
            except RuntimeError as e:
                x["warn"].append(f"Clients: {e}")
            for d in x["devices"] or []:
                if d["cat"] != 1:
                    continue
                try:
                    if d["type"] == "gateway":
                        x["wan"][d["mac"]] = [w for w in map(_wan, api.wan(s["id"], d["raw_mac"])) if w]
                    elif d["type"] == "ap" and now - st["radio_ts"].get(d["mac"], 0) >= RADIO_S:
                        st["radio_ts"][d["mac"]] = now
                        st["radios"][d["mac"]] = _radios(api.radios(s["id"], d["raw_mac"]))
                except RuntimeError as e:
                    if d["type"] == "gateway":
                        x["warn"].append(f"Internet-Zustand {d['name']}: {e}")
            sites.append(x)
        if not sites:
            raise RuntimeError("Der Zugang sieht keinen Standort – im Controller beim Open-API-Zugang Standorte freigeben")
        st.update(ok=True, err="", ts=time.time(), sites=sites)
        try:
            for s in sites:
                omada_set.refresh(c, st, api, s["id"])
            omada_set.poe_resume(c, api, _POE)
        except OSError:
            raise
        except Exception as e:                   # Schaltbares ist Beiwerk: Anwesenheit und Meldungen laufen weiter
            print(f"Omada steuern: {type(e).__name__}: {e}", flush=True)
    except (RuntimeError, OSError, ValueError, urllib.error.HTTPError) as e:
        st.update(ok=False, err=str(e)[:240])
        raise RuntimeError(st["err"])
    _wifi_update(st)
    _presence(c, st)
    return st


def _wifi_update(st):
    now = time.time()
    with _lock:
        for s in st["sites"]:
            for k in s["clients"] or []:
                if k["wireless"]:
                    WIFI[k["mac"]] = {"ap": k["ap"], "rssi": k["rssi"], "ssid": k["ssid"], "band": k["band"],
                                      "channel": k["channel"], "ts": now}
                else:
                    WIFI.pop(k["mac"], None)
        for m in [m for m, w in WIFI.items() if now - w["ts"] > WIFI_S]:
            WIFI.pop(m, None)


def wifi_of(mac):
    """WLAN-Anbindung eines Geraets laut Controller oder None."""
    if not ENABLED:
        return None
    w = WIFI.get(norm_mac(mac))
    return {k: v for k, v in w.items() if k != "ts"} if w and time.time() - w["ts"] <= WIFI_S else None


def home_site(c, sites):
    """Standort, dessen WLAN als „zuhause“ zaehlt: gewaehlter, sonst der einzige. None = erst auswaehlen."""
    if c.get("home"):
        return next((s for s in sites if s["id"] == c["home"]), None)
    return sites[0] if len(sites) == 1 else None


def _presence(c, st):
    if not c["presence"]:
        return
    s = home_site(c, st["sites"])
    if s and s["clients"] is not None:
        try:
            import anwesenheit
            anwesenheit.omada_feed(s["clients"])
        except Exception as e:
            print("Omada/Anwesenheit:", e, flush=True)


# ======================= Meldungen =======================
def _dur(s):
    m = max(1, round(s / 60))
    return f"{m} min" if m < 120 else f"{m // 60} h {m % 60} min"


def _items(c, st):
    """Ueberwachte Dinge eines Controllers: (Schluessel, Art, Name, in Ordnung?)."""
    many = len(st["sites"]) > 1
    out = []
    for s in st["sites"]:
        where = f" ({s['name']})" if many else ""
        for d in s["devices"] or []:
            if d["cat"] in (0, 1, 3, 4):         # 2 = wartet auf Uebernahme: noch keins von unseren
                out.append((f"{c['id']}/{d['mac']}", "dev", f"{TYPE.get(d['type'], 'Gerät')} {d['name']}{where}", d["cat"] == 1))
            for w in s["wan"].get(d["mac"]) or []:
                if w["up"] is not None:
                    out.append((f"{c['id']}/{d['mac']}/wan{w['port']}", "wan", f"{w['name']} an {d['name']}{where}", w["up"]))
    return out


def check(c, al, now=None):
    """Nach jeder Abfrage: Stoerungen melden, die laenger als „delay“ Minuten dauern, und ihr Ende."""
    now = now or time.time()
    delay = max(0, float(al["delay"])) * 60
    st = ST[c["id"]]
    with _lock:
        mem = dict(setting("omada_state") or {})
        before = json.dumps(mem, sort_keys=True)
        items = [(f"{c['id']}/ctrl", "ctrl", f"Omada-Controller {c['name']}", bool(st["ok"]))]
        if st["ok"]:                             # sonst ist nur der Controller weg, ueber den Rest weiss niemand etwas
            items += _items(c, st)
        down, back = {}, {}
        for key, kind, name, up in items:
            m = dict(mem.get(key) or {})
            if up:
                if m.get("told"):
                    back.setdefault(kind, []).append(f"{name} (war {_dur(now - m['since'])} weg)")
                mem[key] = {"up": True}
            elif m:                              # noch nie in Ordnung gesehen (z. B. unbenutzter WAN-Port): still
                if m.get("up"):
                    m = {"up": False, "since": now}
                if not m.get("told") and now - m["since"] >= delay:
                    if al[kind]:
                        m["told"] = True
                        down.setdefault(kind, []).append(name)
                mem[key] = m
        if st["ok"] and all(s["devices"] is not None and not s["warn"] for s in st["sites"]):
            keep = {i[0] for i in items}         # im Controller geloeschte Geraete vergessen
            macs = {k.split("/")[1] for k in keep}
            for k in [k for k in mem if k.startswith(c["id"] + "/") and k not in keep]:
                if k.count("/") == 1 or k.split("/")[1] not in macs:
                    mem.pop(k)
        if json.dumps(mem, sort_keys=True) != before:
            set_setting("omada_state", mem)
    txt = {"dev": "ausgefallen", "wan": "Internet weg", "ctrl": "nicht erreichbar"}
    for kind, names in down.items():
        t = f"Internet weg: {', '.join(names)}" if kind == "wan" else f"{', '.join(names)} {txt[kind]}"
        if kind == "ctrl" and st["err"]:
            t += " " + st["err"][17:] if st["err"].startswith("nicht erreichbar ") else f" – {st['err']}"
        alert("omada", "omada", t, title="Netzwerk", prio=4)
    for kind, names in back.items():
        alert("omada", "omada", ("Internet wieder da: " if kind == "wan" else "Wieder da: ") + ", ".join(names), title="Netzwerk")


# ======================= Dienst =======================
def _round(c, al):
    try:
        poll(c)
    except RuntimeError:
        pass                                     # steht in st["err"], Meldung macht check()
    if any(x["id"] == c["id"] for x in cfg()["controllers"]):   # waehrend der Abfrage geloescht?
        check(c, al)


def _loop():
    time.sleep(8)
    running = {}                                 # je Controller ein Thread: ein haengender haelt die anderen nicht auf
    while True:
        try:
            conf, now = cfg(), time.time()
            for c in conf["controllers"]:
                t = running.get(c["id"])
                if not ready(c) or (t and t.is_alive()) or now - (ST.get(c["id"]) or {}).get("try", 0) < c["poll"]:
                    continue
                t = running[c["id"]] = threading.Thread(target=_round, args=(c, conf["alerts"]), daemon=True)
                t.start()
        except Exception as e:
            print("Omada:", e, flush=True)
        _wake.wait(5)
        _wake.clear()


def start(bus_obj=None):
    if ENABLED:
        core.ALERT_NAMES["omada"] = lambda dev: "Netzwerk"
        _import()
        threading.Thread(target=_loop, daemon=True).start()


# ======================= Ansicht =======================
def _cloud_devs():
    out = {}
    for r in q("SELECT id, name, mac, room FROM devices WHERE hidden=0 AND mac IS NOT NULL AND id NOT LIKE '%~%'"):
        m = norm_mac(r["mac"])
        if m:
            out[m] = {"id": r["id"], "name": r["name"] or r["id"], "room": r["room"] or ""}
    return out


def view():
    c = cfg()
    devs = _cloud_devs()
    out = []
    for x in c["controllers"]:
        st = ST.get(x["id"]) or _new_st()
        home = home_site(x, st["sites"])
        sites = []
        for s in st["sites"]:
            per = {}
            for k in s["clients"] or []:
                if k["wireless"]:
                    per[k["ap_mac"]] = per.get(k["ap_mac"], 0) + 1
            ctl = st["ctl"].get(s["id"]) or {}
            sites.append({"id": s["id"], "name": s["name"], "warn": s["warn"],
                          "ctl": {k: ctl.get(k) for k in ("ssids", "poe", "blocked", "led", "err")},
                          "devices": [{**{k: v for k, v in d.items() if k != "raw_mac"}, "clients": per.get(d["mac"], 0),
                                       "radios": st["radios"].get(d["mac"]) or [], "wan": s["wan"].get(d["mac"]) or []}
                                      for d in s["devices"] or []],
                          "clients": [{**k, "dev": devs.get(k["mac"])} for k in s["clients"] or []]})
        out.append({**{k: x[k] for k in ("id", "name", "url", "cid", "client_id", "verify", "poll", "home", "presence")},
                    "secret_set": bool(x["secret"]), "ok": st["ok"], "err": st["err"], "ts": st["ts"], "ver": st["ver"],
                    "home_missing": bool(x["presence"] and st["ok"] and not home), "sites": sites})
    return {"enabled": ENABLED, "controllers": out, "alerts": c["alerts"], "favs": omada_set.favs()}


# ======================= API =======================
def _on(request):
    need(request, "admin")
    if not ENABLED:
        raise HTTPException(404, "Plugin Omada ist nicht installiert (Einstellungen → Plugins)")


def _num(v, lo, hi, what):
    try:
        return max(lo, min(hi, int(float(str(v).replace(",", ".")))))
    except (ValueError, OverflowError):
        raise HTTPException(400, f"{what}: Zahl erwartet")


@router.get("/api/omada")
def api_view(request: Request):
    need(request, "admin")
    return view() if ENABLED else {"enabled": False}


@router.post("/api/omada/controller")
async def api_save(request: Request):
    """{id?, name, url, client_id, secret?, cid, verify, poll, home, presence} speichern und gleich abfragen."""
    _on(request)
    d = await request.json()
    with _lock:
        c = cfg()
        old = next((x for x in c["controllers"] if x["id"] == d.get("id")), None)
        if d.get("id") and not old:
            raise HTTPException(404, "Controller gibt es nicht mehr")
        x = dict(old or {**CDEF, "id": secrets.token_hex(4)})
        x.update(url=clean_url(d.get("url")), name=str(d.get("name") or "").strip()[:40] or "Omada",
                 client_id=str(d.get("client_id") or "").strip()[:200], cid=str(d.get("cid") or "").strip()[:100],
                 verify=bool(d.get("verify")), poll=_num(d.get("poll") or 30, 15, 600, "Abfrage"),
                 home=str(d.get("home") or "").strip()[:100], presence=bool(d.get("presence", True)))
        if d.get("secret"):
            x["secret"] = str(d["secret"]).strip()[:200]
        elif old and old["url"] != x["url"]:
            raise HTTPException(400, "Neue Adresse: bitte das Client-Secret noch einmal eintragen")
        if not ready(x):
            raise HTTPException(400, "Adresse, Client-ID und Client-Secret angeben")
        c["controllers"] = [x if y["id"] == x["id"] else y for y in c["controllers"]] + ([] if old else [x])
        set_setting("omada", c)
        if old and old["url"] != x["url"]:
            ST.pop(x["id"], None)
    test = ""
    try:
        await asyncio.to_thread(poll, x)
    except RuntimeError as e:
        test = str(e)
    _wake.set()
    return {**view(), "test_err": test, "saved": x["id"]}


@router.delete("/api/omada/controller/{cid}")
def api_del(cid: str, request: Request):
    _on(request)
    with _lock:
        c = cfg()
        c["controllers"] = [x for x in c["controllers"] if x["id"] != cid]
        set_setting("omada", c)
        set_setting("omada_state", {k: v for k, v in (setting("omada_state") or {}).items() if not k.startswith(cid + "/")})
        for k in ("omada_favs", "omada_poe"):
            set_setting(k, [f for f in setting(k) or [] if not (f["t"] if k == "omada_favs" else f).startswith(f"omada:{cid}/")])
        ST.pop(cid, None)
        _API.pop(cid, None)
    return view()


@router.post("/api/omada/alerts")
async def api_alerts(request: Request):
    """{dev, wan, ctrl: bool, delay: Minuten}"""
    _on(request)
    d = await request.json()
    with _lock:
        c = cfg()
        for k in ("dev", "wan", "ctrl"):
            if k in d:
                c["alerts"][k] = bool(d[k])
        if d.get("delay") is not None:
            c["alerts"]["delay"] = _num(d["delay"], 0, 240, "Meldung nach")
        set_setting("omada", c)
    return view()


# ----------------------- Steuern (omada_set.py) -----------------------
async def _do(fn, *a):
    try:
        return await asyncio.to_thread(fn, *a)
    except RuntimeError as e:
        raise HTTPException(502, str(e))


def _ref(*ids):
    if not all(re.fullmatch(r"[A-Za-z0-9_\-]+", x) for x in ids):
        raise HTTPException(400, "Ungültige Kennung")


@router.get("/api/omada/targets")
def api_targets():
    """Schaltbares fuer Regeln, Zeitplaene, Szenen: [{t, k, n}]"""
    return omada_set.targets()


@router.post("/api/omada/act")
async def api_act(request: Request):
    """{target, mode} von Hand schalten"""
    _on(request)
    d = await request.json()
    if not omada_set.mode_ok(d.get("target"), d.get("mode")):
        raise HTTPException(400, "Aktion passt nicht zum Ziel")
    print(f"Omada: {request.state.user.get('name', '?')}: {omada_set.label(d['target'])} -> {d['mode']}", flush=True)
    await _do(omada_set.act, d["target"], d["mode"])
    return view()


@router.post("/api/omada/fav")
async def api_fav(request: Request):
    """{target (client), name, on}: Client in Regeln und Zeitplaenen anbieten"""
    _on(request)
    d = await request.json()
    t = omada_set.parse(d.get("target"))
    if not t or t[1] != "client":
        raise HTTPException(400, "Ziel fehlt")
    with _lock:
        f = [x for x in omada_set.favs() if x["t"] != d["target"]]
        if d.get("on"):
            f.append({"t": d["target"], "name": str(d.get("name") or "").strip()[:60] or t[3]})
        set_setting("omada_favs", f)
    return view()


@router.get("/api/omada/ssid/{cid}/{site}/{sid}")
async def api_ssid(cid: str, site: str, sid: str, request: Request):
    _on(request)
    _ref(cid, site, sid)
    return await _do(omada_set.ssid_get, cid, site, sid)


@router.post("/api/omada/ssid/{cid}/{site}/{sid}")
async def api_ssid_save(cid: str, site: str, sid: str, request: Request):
    """{name, key (leer = unveraendert), hidden}"""
    _on(request)
    _ref(cid, site, sid)
    d = await request.json()
    name, key = str(d.get("name") or "").strip(), str(d.get("key") or "")
    if not 1 <= len(name.encode()) <= 32:
        raise HTTPException(400, "Name: 1 bis 32 Zeichen")
    if key and not (8 <= len(key) <= 63 and all(32 <= ord(ch) < 127 for ch in key)):
        raise HTTPException(400, "Kennwort: 8 bis 63 Zeichen, ohne Umlaute")
    diff = await _do(omada_set.ssid_save, cid, site, sid, {"name": name, "key": key, "hidden": bool(d.get("hidden"))})
    return {**view(), "diff": diff}


@router.get("/api/omada/radio/{cid}/{site}/{mac}")
async def api_radio(cid: str, site: str, mac: str, request: Request):
    _on(request)
    _ref(cid, site, mac)
    return await _do(omada_set.radio_get, cid, site, norm_mac(mac))


@router.post("/api/omada/radio/{cid}/{site}/{mac}")
async def api_radio_save(cid: str, site: str, mac: str, request: Request):
    """{key, on, ch, width, power} fuer ein Band"""
    _on(request)
    _ref(cid, site, mac)
    d = await request.json()
    new = {"key": d.get("key"), "on": bool(d.get("on", True))}
    for k in ("ch", "width", "power"):
        if d.get(k) is not None:
            new[k] = _num(d[k], 0, 1000, k)
    return await _do(omada_set.radio_save, cid, site, norm_mac(mac), new)
