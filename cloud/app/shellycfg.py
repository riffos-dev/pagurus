# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Shelly-Konfigurator: Einstellungen von Shelly-Geraeten an einer Stelle lesen und setzen.

Geraete der Cloud (Shelly Gen2/3/4 und RiffOS/Pagurus OS) gehen ueber den schnellsten Weg der Cloud (BUS.rpc:
WebSocket > MQTT > HTTP) – also auch Geraete, die nur per ausgehendem WebSocket kommen (z. B. hinter dem
Range-Extender eines anderen Shelly). Dazu jede Adresse von Hand („IP“ oder „IP:Port“, etwa die Portweiterleitung
eines Range-Extenders 192.168.3.81:10708) – Gen2+ per /rpc, Gen1 mit Original-Firmware per /settings.

Bereiche: Name, WLAN 1/2 (DHCP/statisch), Access Point + Range-Extender (mit Liste der verbundenen Geraete und ihrer
Weiterleitung), MQTT, Shelly Cloud, ausgehender WebSocket (an diese Cloud), Zeit (SNTP, Zeitzone), Geraetepasswort,
Firmware (pruefen, stabil/beta aufspielen), Neustart, WLAN-Suche am Geraet. Mehrere Geraete auf einmal: dieselben
Aenderungen nacheinander je Geraet, Ergebnis je Schritt.

Passwoerter (WLAN, MQTT, Geraet) werden nur durchgereicht, nie gespeichert. Leeres Passwortfeld = unveraendert.
"""
import concurrent.futures as cf
import hashlib
import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, HTTPException, Request

import gen2
import omada
import shellyws
from core import q, set_setting, setting

router = APIRouter()
BUS = None
ADDR_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z0-9][A-Za-z0-9.\-]{0,252})(?::(\d{1,5}))?$")
TZ_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.\-\[\]:]{1,260}$")
MAX_BULK = 64


def start(bus):
    global BUS
    BUS = bus


def need(request, role):
    u = request.state.user
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(u["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _hex(mac):
    return re.sub(r"[^0-9a-f]", "", str(mac or "").lower())


def _addr(a):
    a = str(a or "").strip()
    for p in ("http://", "https://"):
        if a.lower().startswith(p):
            a = a[len(p):]
    a = a.rstrip("/")
    m = ADDR_RE.match(a)
    if not m or (m.group(2) and not 0 < int(m.group(2)) < 65536):
        raise ValueError("Adresse ungültig – z. B. 192.168.3.81 oder 192.168.3.81:10708")
    return a


# ======================= Ziel: Geraet der Cloud oder Adresse =======================
class Target:
    """dev = Geraet aus der Cloud (BUS.rpc, schnellster Weg) oder addr = 'ip[:port]' direkt (HTTP)."""

    def __init__(self, dev=None, addr=None, pw=""):
        self.dev, self.addr, self.pw = dev, addr, pw or ""
        self.gen, self.ident = 2, {}
        if dev:
            r = q("SELECT id, ip, gen FROM devices WHERE id=?", (dev,), one=True)
            if not r:
                raise ValueError("Unbekanntes Gerät")
            self.ip = r["ip"] or ""
            self.gen = int(r["gen"] or 2)
        else:
            self.addr = _addr(addr)
            self.ip = self.addr
            self.ident = ident(self.addr) or {}
            if not self.ident:
                raise RuntimeError(f"{self.addr}: kein Shelly erreichbar (http://{self.addr}/shelly)")
            self.gen = self.ident.get("gen") or 1

    @property
    def label(self):
        return self.dev or self.addr

    def host(self):
        """IP ohne Port – Basis fuer die Weiterleitungen eines Range-Extenders."""
        return str(self.ip or "").rsplit(":", 1)[0] if str(self.ip).count(":") == 1 else str(self.ip or "")

    def rpc(self, method, params=None, timeout=8):
        if self.dev:
            if BUS is None:
                raise RuntimeError("Cloud startet noch")
            return BUS.rpc(self.dev, method, params, timeout=timeout)
        try:
            return gen2.rpc(self.addr, method, params, password=self.pw, timeout=timeout)
        except urllib.error.URLError as e:
            raise RuntimeError(f"{self.addr} nicht erreichbar ({getattr(e, 'reason', e)})")
        except (TimeoutError, OSError) as e:
            raise RuntimeError(f"{self.addr} antwortet nicht ({e})")

    def g1(self, path, params=None, timeout=8):
        ip = self.addr or self.ip
        if params:
            path += ("&" if "?" in path else "?") + urllib.parse.urlencode(params)
        try:
            return gen2.gen1_get(ip, path, password=self.pw or (shellyws.password(self.dev) if self.dev else ""),
                                 timeout=timeout)
        except urllib.error.URLError as e:
            raise RuntimeError(f"{ip} nicht erreichbar ({getattr(e, 'reason', e)})")
        except (TimeoutError, OSError) as e:
            raise RuntimeError(f"{ip} antwortet nicht ({e})")


def ident(addr, timeout=2.5):
    """GET /shelly: Gen1 (type, mac, auth, fw) oder Gen2+ (gen, id, model, app, auth_en, fw_id)."""
    try:
        with urllib.request.urlopen(f"http://{addr}/shelly", timeout=timeout) as r:
            d = json.loads(r.read() or b"{}")
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    if d.get("gen"):
        fw = str(d.get("fw_id", ""))
        return {"addr": addr, "gen": int(d["gen"]), "id": d.get("id"), "model": d.get("model"), "app": d.get("app"),
                "name": d.get("name"), "mac": d.get("mac"), "ver": d.get("ver"), "auth": bool(d.get("auth_en")),
                "pagurus": fw.startswith(("hermit", "pagurus"))}
    if d.get("type"):
        mac = _hex(d.get("mac"))
        return {"addr": addr, "gen": 1, "id": None, "model": d.get("type"), "app": d.get("type"), "name": None,
                "mac": d.get("mac"), "ver": d.get("fw"), "auth": bool(d.get("auth")), "pagurus": False,
                "mac_hex": mac}
    return None


def _known(mac):
    """Geraet der Cloud zu einer MAC (Spalte mac oder Endung der Shelly-ID)."""
    h = _hex(mac)
    if len(h) != 12:
        return None
    for r in q("SELECT id, name, mac FROM devices WHERE id NOT LIKE '%~%'"):
        if _hex(r["mac"]) == h or r["id"].lower().endswith("-" + h):
            return {"id": r["id"], "name": r["name"] or r["id"]}
    return None


# ======================= Lesen =======================
def _safe(fn, *a, **k):
    try:
        return fn(*a, **k), None
    except Exception as e:
        return None, str(e)


def _sta(s):
    s = s or {}
    return {"enable": bool(s.get("enable")), "ssid": s.get("ssid") or "", "is_open": bool(s.get("is_open")),
            "ipv4mode": s.get("ipv4mode") or "dhcp", "ip": s.get("ip") or "", "netmask": s.get("netmask") or "",
            "gw": s.get("gw") or "", "nameserver": s.get("nameserver") or ""}


def _roam(r):
    """Shelly: roam {rssi_thr, interval} (interval 0 = aus), RiffOS: {enable, rssi_thr}."""
    if not isinstance(r, dict):
        return None
    en = r.get("enable") if "enable" in r else (r.get("interval") or 0) > 0
    return {"enable": bool(en), "rssi_thr": r.get("rssi_thr"), "interval": r.get("interval")}


def read_gen2(t):
    info, err = _safe(t.rpc, "Shelly.GetDeviceInfo")
    if info is None:
        raise RuntimeError(err)
    cfg = _safe(t.rpc, "Shelly.GetConfig")[0] or {}
    for comp, m in (("sys", "Sys"), ("wifi", "WiFi"), ("mqtt", "MQTT"), ("cloud", "Cloud"), ("ws", "Ws")):
        if comp not in cfg:
            v = _safe(t.rpc, f"{m}.GetConfig", None, 5)[0]
            if v is not None:
                cfg[comp] = v
    st = _safe(t.rpc, "Shelly.GetStatus")[0] or {}
    if "wifi" not in st:
        st["wifi"] = _safe(t.rpc, "WiFi.GetStatus", None, 5)[0] or {}
    if "sys" not in st:
        st["sys"] = _safe(t.rpc, "Sys.GetStatus", None, 5)[0] or {}
    fw = str(info.get("fw_id", ""))
    pag = fw.startswith(("hermit", "pagurus"))
    sysc = cfg.get("sys") or {}
    w = cfg.get("wifi") or {}
    ws_ = st.get("wifi") or {}
    ap = w.get("ap")
    out = {
        "gen": int(info.get("gen") or 2), "pagurus": pag, "id": info.get("id"), "model": info.get("model"),
        "app": info.get("app"), "ver": info.get("ver"), "fw_id": fw, "mac": info.get("mac"),
        "auth_en": bool(info.get("auth_en")), "name": (sysc.get("device") or {}).get("name") or info.get("name") or "",
        "eco_mode": (sysc.get("device") or {}).get("eco_mode"),
        "tz": (sysc.get("location") or {}).get("tz") or "", "sntp": (sysc.get("sntp") or {}).get("server") or "",
        "wifi": {"sta": _sta(w.get("sta")), "sta1": _sta(w.get("sta1")) if "sta1" in w else None,
                 "ap": None if ap is None else {
                     "enable": bool(ap.get("enable", True)), "ssid": ap.get("ssid") or "", "is_open": bool(ap.get("is_open")),
                     "range_extender": (ap.get("range_extender") or {}).get("enable") if "range_extender" in ap else None},
                 "roam": _roam(w.get("roam")),
                 "status": {"ssid": ws_.get("ssid"), "rssi": ws_.get("rssi"), "ip": ws_.get("sta_ip"),
                            "status": ws_.get("status"), "ap_clients": ws_.get("ap_client_count"),
                            "bssid": ws_.get("bssid"), "channel": ws_.get("channel")}},
        "mqtt": None, "cloud": None, "ws": None, "updates": {}, "ap_clients": [], "restart_required":
            bool((st.get("sys") or {}).get("restart_required")),
    }
    if out["wifi"]["ap"] is not None and pag:
        out["wifi"]["ap"]["enable"] = None              # RiffOS: AP nur als Einrichtungsnetz, kein Schalter
    m = cfg.get("mqtt")
    if m is not None:
        out["mqtt"] = {"enable": bool(m.get("enable")), "server": m.get("server") or "", "user": m.get("user") or "",
                       "client_id": m.get("client_id") or "", "topic_prefix": m.get("topic_prefix") or "",
                       "rpc_ntf": m.get("rpc_ntf"), "status_ntf": m.get("status_ntf"),
                       "connected": (st.get("mqtt") or {}).get("connected")}
    c = cfg.get("cloud")
    if c is not None:
        out["cloud"] = {"enable": bool(c.get("enable")), "server": c.get("server") or "",
                        "connected": (st.get("cloud") or {}).get("connected")}
    s = cfg.get("ws")
    if s is not None:
        out["ws"] = {"enable": bool(s.get("enable")), "server": s.get("server") or "",
                     "connected": (st.get("ws") or {}).get("connected"),
                     "this_cloud": "/shelly/ws/" in str(s.get("server") or "")}
    au = (st.get("sys") or {}).get("available_updates") or {}
    out["updates"] = {k: (v or {}).get("version") for k, v in au.items() if isinstance(v, dict)}
    if ap and ap.get("enable", True) and (ws_.get("ap_client_count") or (ap.get("range_extender") or {}).get("enable")):
        lc = _safe(t.rpc, "WiFi.ListAPClients", None, 5)[0] or {}
        host = t.host()
        for cl in lc.get("ap_clients") or []:
            k = _known(cl.get("mac"))
            port = cl.get("mport")
            out["ap_clients"].append({"mac": cl.get("mac"), "ip": cl.get("ip"), "mport": port, "since": cl.get("since"),
                                      "addr": f"{host}:{port}" if port and host else "", "dev": k})
    return out


def read_gen1(t):
    s = t.g1("/settings")
    st = _safe(t.g1, "/status")[0] or {}
    dv = s.get("device") or {}

    def sta(x):
        x = x or {}
        return {"enable": bool(x.get("enabled")), "ssid": x.get("ssid") or "", "is_open": False,
                "ipv4mode": "static" if x.get("ipv4_method") == "static" else "dhcp", "ip": x.get("ip") or "",
                "netmask": x.get("mask") or "", "gw": x.get("gw") or "", "nameserver": x.get("dns") or ""}
    m = s.get("mqtt") or {}
    ws_ = st.get("wifi_sta") or {}
    up = st.get("update") or {}
    ap = s.get("ap_roaming")
    return {
        "gen": 1, "pagurus": False, "id": dv.get("hostname"), "model": dv.get("type"), "app": dv.get("type"),
        "ver": s.get("fw"), "fw_id": s.get("fw"), "mac": dv.get("mac"), "auth_en": bool((s.get("login") or {}).get("enabled")),
        "name": s.get("name") or "", "tz": s.get("timezone") or "", "sntp": (s.get("sntp") or {}).get("server") or "",
        "eco_mode": s.get("eco_mode_enabled"),
        "wifi": {"sta": sta(s.get("wifi_sta")), "sta1": sta(s.get("wifi_sta1")) if "wifi_sta1" in s else None,
                 "ap": {"enable": bool((s.get("wifi_ap") or {}).get("enabled")), "ssid": (s.get("wifi_ap") or {}).get("ssid") or "",
                        "is_open": False, "range_extender": None},
                 "roam": ({"enable": ap.get("enabled"), "rssi_thr": ap.get("threshold")} if isinstance(ap, dict) else None),
                 "status": {"ssid": ws_.get("ssid"), "rssi": ws_.get("rssi"), "ip": ws_.get("ip"),
                            "status": "got ip" if ws_.get("connected") else "connecting"}},
        "mqtt": {"enable": bool(m.get("enable")), "server": m.get("server") or "", "user": m.get("user") or "",
                 "client_id": m.get("id") or "", "topic_prefix": m.get("id") or "", "rpc_ntf": None, "status_ntf": None,
                 "connected": (st.get("mqtt") or {}).get("connected")},
        "cloud": {"enable": bool((s.get("cloud") or {}).get("enabled")), "server": "",
                  "connected": (s.get("cloud") or {}).get("connected")},
        "ws": None, "updates": {"stable": up.get("new_version")} if up.get("has_update") else {},
        "ap_clients": [], "restart_required": False,
    }


def read(t):
    d = read_gen2(t) if t.gen >= 2 else read_gen1(t)
    d["target"] = {"dev": t.dev, "addr": t.addr}
    d["known"] = None
    if t.addr:
        r = q("SELECT id, name FROM devices WHERE id=?", (d.get("id") or "",), one=True)
        d["known"] = {"id": r["id"], "name": r["name"] or r["id"]} if r else _known(d.get("mac"))
    if t.dev:
        d["via"] = shellyws.via(t.dev)
    return d


# ======================= Setzen =======================
def _txt(v, n=128):
    v = "" if v is None else str(v)
    if len(v) > n or any(ord(c) < 32 for c in v):
        raise ValueError("Text zu lang oder ungültige Zeichen")
    return v


def _ip(v, name):
    v = _txt(v, 45).strip()
    if v:
        try:
            ipaddress.ip_address(v)
        except ValueError:
            raise ValueError(f"{name}: keine gültige IP")
    return v


def _sta_params(x, gen):
    """x: {enable, ssid, pass, is_open, ipv4mode, ip, netmask, gw, nameserver} – nur gesetzte Schluessel."""
    o = {}
    if "enable" in x:
        o["enable"] = bool(x["enable"])
    if x.get("ssid") is not None:
        o["ssid"] = _txt(x["ssid"], 32)
    if x.get("pass"):
        o["pass"] = _txt(x["pass"], 64)
    if x.get("is_open"):
        o["is_open"] = True
        o["pass"] = ""
    if "ssid" in o and o["ssid"] and "pass" not in o:
        raise ValueError("Neues WLAN: Passwort angeben (oder „offenes Netz“)")
    if x.get("ipv4mode") in ("dhcp", "static"):
        o["ipv4mode"] = x["ipv4mode"]
        if x["ipv4mode"] == "static":
            o["ip"] = _ip(x.get("ip"), "IP")
            o["netmask"] = _ip(x.get("netmask"), "Netzmaske")
            o["gw"] = _ip(x.get("gw"), "Gateway")
            o["nameserver"] = _ip(x.get("nameserver"), "DNS")
            if not (o["ip"] and o["netmask"] and o["gw"]):
                raise ValueError("Statische IP: IP, Netzmaske und Gateway nötig")
    return o


def plan_gen2(ch, info):
    """Aenderungen -> Liste (Bereich, Methode, Parameter). WLAN zuletzt (Verbindung kann abreissen)."""
    steps = []
    sysc = {}
    if ch.get("name") is not None:
        sysc.setdefault("device", {})["name"] = _txt(ch["name"], 64)
    if ch.get("eco_mode") is not None and not info.get("pagurus"):
        sysc.setdefault("device", {})["eco_mode"] = bool(ch["eco_mode"])
    if ch.get("tz"):
        if not TZ_RE.match(ch["tz"]):
            raise ValueError("Zeitzone ungültig (z. B. Europe/Berlin)")
        sysc["location"] = {"tz": ch["tz"]}
    if ch.get("sntp"):
        if not HOST_RE.match(ch["sntp"]):
            raise ValueError("SNTP-Server ungültig")
        sysc["sntp"] = {"server": ch["sntp"]}
    if sysc:
        steps.append(("Name/Zeit", "Sys.SetConfig", {"config": sysc}))
    m = ch.get("mqtt")
    if isinstance(m, dict):
        mc = {}
        if "enable" in m:
            mc["enable"] = bool(m["enable"])
        for k in ("server", "user", "client_id", "topic_prefix"):
            if m.get(k) is not None:
                mc[k] = _txt(m[k], 200).strip() or None
        if m.get("prefix_id") and info.get("id"):
            mc["topic_prefix"] = info["id"]
            mc["client_id"] = info["id"]
        if m.get("pass"):
            mc["pass"] = _txt(m["pass"], 128)
        for k in ("rpc_ntf", "status_ntf"):
            if m.get(k) is not None:
                mc[k] = bool(m[k])
        if mc.get("server") and not HOST_RE.match(mc["server"]):
            raise ValueError("MQTT-Server ungültig (Adresse:Port)")
        if mc:
            steps.append(("MQTT", "MQTT.SetConfig", {"config": mc}))
    c = ch.get("cloud")
    if isinstance(c, dict) and "enable" in c:
        steps.append(("Shelly Cloud", "Cloud.SetConfig", {"config": {"enable": bool(c["enable"])}}))
    s = ch.get("ws")
    if isinstance(s, dict) and "enable" in s:
        wc = {"enable": bool(s["enable"])}
        if s["enable"]:
            url = s.get("server") or shellyws.out_url()
            if not url or not re.match(r"^wss?://\S{3,250}$", url):
                raise ValueError("Adresse für den ausgehenden WebSocket fehlt (Einstellungen → Shelly → Verbindungswege)")
            wc["server"] = url
            wc["ssl_ca"] = "*"
        steps.append(("WebSocket", "Ws.SetConfig", {"config": wc}))
    a = ch.get("auth")
    if isinstance(a, dict) and "enable" in a:
        if a["enable"]:
            pw = _txt(a.get("pass"), 64)
            if len(pw) < 4:
                raise ValueError("Gerätepasswort: mindestens 4 Zeichen")
            if not info.get("id"):
                raise ValueError("Geräte-ID unbekannt")
            ha1 = hashlib.sha256(f"admin:{info['id']}:{pw}".encode()).hexdigest()
            steps.append(("Gerätepasswort", "Shelly.SetAuth", {"pass": pw} if info.get("pagurus") else
                          {"user": "admin", "realm": info["id"], "ha1": ha1}))
        elif info.get("pagurus"):
            steps.append(("Gerätepasswort", "Shelly.SetAuth", {"pass": None}))
        else:
            steps.append(("Gerätepasswort", "Shelly.SetAuth", {"user": "admin", "realm": info.get("id") or "", "ha1": None}))
    w = ch.get("wifi")
    if isinstance(w, dict):
        wc = {}
        for k in ("sta", "sta1"):
            if isinstance(w.get(k), dict):
                p = _sta_params(w[k], 2)
                if p:
                    wc[k] = p
        if isinstance(w.get("ap"), dict):
            x, p = w["ap"], {}
            if "enable" in x:
                p["enable"] = bool(x["enable"])
            if x.get("pass"):
                p["pass"] = _txt(x["pass"], 64)
                if len(p["pass"]) < 8:
                    raise ValueError("AP-Passwort: mindestens 8 Zeichen")
                p["is_open"] = False
            elif x.get("is_open"):
                p["is_open"] = True
            if x.get("range_extender") is not None:
                p["range_extender"] = {"enable": bool(x["range_extender"])}
            if p:
                wc["ap"] = p
        if isinstance(w.get("roam"), dict):
            r = {}
            if "enable" in w["roam"]:
                if info.get("pagurus"):
                    r["enable"] = bool(w["roam"]["enable"])
                else:
                    r["interval"] = 60 if w["roam"]["enable"] else 0
            if w["roam"].get("rssi_thr") is not None:
                r["rssi_thr"] = max(-90, min(-50, int(w["roam"]["rssi_thr"])))
            if r:
                wc["roam"] = r
        if wc:
            steps.append(("WLAN", "WiFi.SetConfig", {"config": wc}))
    return steps


def plan_gen1(ch, info):
    steps, base = [], {}
    if ch.get("name") is not None:
        base["name"] = _txt(ch["name"], 64)
    if ch.get("sntp"):
        base["sntp_server"] = _txt(ch["sntp"], 100)
    if ch.get("tz"):
        base["timezone"] = _txt(ch["tz"], 64)
        base["tzautodetect"] = "false"
    m = ch.get("mqtt")
    if isinstance(m, dict):
        if "enable" in m:
            base["mqtt_enable"] = "true" if m["enable"] else "false"
        if m.get("server") is not None:
            base["mqtt_server"] = _txt(m["server"], 200)
        if m.get("user") is not None:
            base["mqtt_user"] = _txt(m["user"], 64)
        if m.get("pass"):
            base["mqtt_pass"] = _txt(m["pass"], 128)
        cid = info.get("id") if m.get("prefix_id") else m.get("client_id") or m.get("topic_prefix")
        if cid:
            base["mqtt_id"] = _txt(cid, 64)
    if base:
        steps.append(("Einstellungen", "/settings", base))
    c = ch.get("cloud")
    if isinstance(c, dict) and "enable" in c:
        steps.append(("Shelly Cloud", "/settings/cloud", {"enabled": "1" if c["enable"] else "0"}))
    a = ch.get("auth")
    if isinstance(a, dict) and "enable" in a:
        if a["enable"]:
            pw = _txt(a.get("pass"), 64)
            if len(pw) < 4:
                raise ValueError("Gerätepasswort: mindestens 4 Zeichen")
            steps.append(("Gerätepasswort", "/settings/login", {"enabled": "1", "username": "admin", "password": pw}))
        else:
            steps.append(("Gerätepasswort", "/settings/login", {"enabled": "0"}))
    w = ch.get("wifi")
    if isinstance(w, dict):
        if isinstance(w.get("ap"), dict) and ("enable" in w["ap"] or w["ap"].get("pass")):
            p = {"enabled": "1" if w["ap"].get("enable", True) else "0"}
            if w["ap"].get("pass"):
                p["key"] = _txt(w["ap"]["pass"], 64)
            steps.append(("Access Point", "/settings/ap", p))
        for k, path in (("sta1", "/settings/sta1"), ("sta", "/settings/sta")):
            x = w.get(k)
            if not isinstance(x, dict):
                continue
            o = _sta_params(x, 1)
            if not o:
                continue
            p = {}
            if "enable" in o:
                p["enabled"] = "1" if o["enable"] else "0"
            if "ssid" in o:
                p["ssid"] = o["ssid"]
            if "pass" in o:
                p["key"] = o["pass"]
            if "ipv4mode" in o:
                p["ipv4_method"] = o["ipv4mode"]
                if o["ipv4mode"] == "static":
                    p.update({"ip": o["ip"], "netmask": o["netmask"], "gateway": o["gw"], "dns": o.get("nameserver", "")})
            steps.append(("WLAN 2" if k == "sta1" else "WLAN", path, p))
    return steps


ACTIONS = {"reboot", "check", "update_stable", "update_beta"}


def apply(t, ch, action=None):
    """Aenderungen am Ziel ausfuehren. Ergebnis: Schritte (Bereich, ok, Meldung), Neustart noetig?"""
    info = {"id": t.ident.get("id") if t.addr else (t.dev or "").split("~")[0], "pagurus": False}
    if t.addr and t.gen < 2:
        info["id"] = None
    res = {"target": t.label, "steps": [], "restart_required": False, "ok": True}
    try:
        if t.gen >= 2:
            if t.dev:
                r = q("SELECT info FROM devices WHERE id=?", (t.dev,), one=True)
                try:
                    fw = str(json.loads((r and r["info"]) or "{}").get("fw_id", ""))
                except Exception:
                    fw = ""
                info["pagurus"] = fw.startswith(("hermit", "pagurus")) or bool(shellyws.PAGURUS_ID.match(t.dev))
            else:
                info["pagurus"] = bool(t.ident.get("pagurus"))
            steps = plan_gen2(ch, info)
        else:
            if not info["id"]:
                info["id"] = (_safe(t.g1, "/settings")[0] or {}).get("device", {}).get("hostname")
            steps = plan_gen1(ch, info)
    except ValueError as e:
        res["steps"].append({"what": "Prüfung", "ok": False, "msg": str(e)})
        res["ok"] = False
        return res
    for what, method, params in steps:
        if info.get("pagurus") and method in ("Cloud.SetConfig", "Ws.SetConfig"):
            res["steps"].append({"what": what, "ok": True, "skip": True, "msg": "übersprungen (RiffOS hat das nicht)"})
            continue
        try:
            if t.gen >= 2:
                r = t.rpc(method, params, timeout=10) or {}
                if isinstance(r, dict) and r.get("restart_required"):
                    res["restart_required"] = True
                res["steps"].append({"what": what, "ok": True, "msg": "Neustart nötig" if isinstance(r, dict) and r.get("restart_required") else "gesetzt"})
            else:
                t.g1(method, params, timeout=10)
                res["steps"].append({"what": what, "ok": True, "msg": "gesetzt"})
            if method in ("Shelly.SetAuth", "/settings/login"):
                npw = (ch.get("auth") or {}).get("pass") or "" if (ch.get("auth") or {}).get("enable") else ""
                if t.addr:
                    t.pw = npw
                else:                              # Cloud merkt sich das Passwort fuer HTTP/WebSocket
                    shellyws.set_dev(t.dev, pw=npw)
        except Exception as e:
            msg = str(e)
            if "404" in msg or "not found" in msg.lower() or "Unbekannte Methode" in msg or "-114" in msg:
                msg = "vom Gerät nicht unterstützt"
            if msg == "vom Gerät nicht unterstützt":
                res["steps"].append({"what": what, "ok": True, "skip": True, "msg": "übersprungen (vom Gerät nicht unterstützt)"})
                continue
            res["steps"].append({"what": what, "ok": False, "msg": msg})
            res["ok"] = False
    if action in ACTIONS:
        try:
            if t.gen >= 2:
                if action == "reboot":
                    t.rpc("Shelly.Reboot", {"delay_ms": 1000}, timeout=5)
                    msg = "startet neu"
                elif action == "check":
                    r = t.rpc("Shelly.CheckForUpdate", None, timeout=15) or {}
                    msg = ", ".join(f"{k} {v.get('version')}" for k, v in r.items() if isinstance(v, dict)) or "aktuell"
                else:
                    t.rpc("Shelly.Update", {"stage": "beta" if action == "update_beta" else "stable"}, timeout=10)
                    msg = "Update läuft"
            else:
                if action == "reboot":
                    t.g1("/reboot")
                    msg = "startet neu"
                elif action == "check":
                    t.g1("/ota/check")
                    up = (_safe(t.g1, "/status")[0] or {}).get("update") or {}
                    msg = f"neu: {up.get('new_version')}" if up.get("has_update") else "aktuell"
                else:
                    t.g1("/ota", {"update": "true"})
                    msg = "Update läuft"
            res["steps"].append({"what": {"reboot": "Neustart", "check": "Firmware prüfen"}.get(action, "Firmware"),
                                 "ok": True, "msg": msg})
            if action == "reboot":
                res["restart_required"] = False
        except Exception as e:
            res["steps"].append({"what": "Aktion", "ok": False, "msg": str(e)})
            res["ok"] = False
    return res


# ======================= Liste, Suche =======================
def devices():
    rows = q("SELECT id, name, ip, gen, comp, info, hidden, model, online, ver, room, mac FROM devices "
             "WHERE id NOT LIKE '%~%' AND hidden=0 ORDER BY COALESCE(NULLIF(name,''), id)")
    out = []
    for r in rows:
        pag = shellyws.is_pagurus_row(r)
        if not (shellyws.SHELLY_ID.match(r["id"]) or pag):
            continue
        if (r["gen"] or 0) < 2 and not pag:
            continue                               # Gen1-Batteriefuehler: nur ueber Adresse, solange wach
        out.append({"id": r["id"], "name": r["name"] or r["id"], "ip": r["ip"] or "", "model": r["model"] or "",
                    "ver": r["ver"] or "", "online": bool(r["online"]), "room": r["room"] or "", "gen": r["gen"] or 2,
                    "pagurus": pag, "via": shellyws.via(r["id"]), "mac": r["mac"] or "",
                    "sleepy": shellyws.sleepy(r["id"], r["comp"])})
    return out


def scan(net):
    """Netz nach Shellys durchsuchen (Gen1 Original + Gen2+), auch solche, die nicht in der Cloud sind."""
    net = (net or "").strip()
    if "/" in net:
        n = ipaddress.ip_network(net, strict=False)
        if n.num_addresses > 1024:
            raise ValueError("Höchstens /22 (1024 Adressen)")
        ips = [str(i) for i in n.hosts()]
    elif "-" in net:
        a, b = net.split("-", 1)
        base = ipaddress.ip_address(a.strip())
        end = ipaddress.ip_address(b.strip()) if "." in b else ipaddress.ip_address(a.rsplit(".", 1)[0] + "." + b.strip())
        if end < base or int(end) - int(base) > 1024:
            raise ValueError("Bereich ungültig")
        ips = [str(ipaddress.ip_address(i)) for i in range(int(base), int(end) + 1)]
    else:
        ips = [_addr(net)]
    found = []
    with cf.ThreadPoolExecutor(64) as ex:
        for r in ex.map(lambda a: ident(a, 1.5), ips):
            if r:
                found.append(r)
    known = {r["id"]: r["name"] for r in q("SELECT id, name FROM devices")}
    for f in found:
        k = None
        if f.get("id") and f["id"] in known:
            k = {"id": f["id"], "name": known[f["id"]] or f["id"]}
        f["known"] = k or _known(f.get("mac"))
    return found


def signal():
    """Empfang aller erreichbaren Geraete (WiFi.GetStatus parallel): dBm, SSID, AP (BSSID), Einstufung."""
    names = (setting("shellycfg") or {}).get("aps") or {}
    devs = [d for d in devices() if d["online"] and not d["sleepy"]]

    def one(d):
        o = {"id": d["id"], "name": d["name"], "ip": d["ip"], "room": d["room"], "via": d["via"]}
        try:
            w = BUS.rpc(d["id"], "WiFi.GetStatus", None, timeout=6) or {}
        except Exception as e:
            o["err"] = str(e)[:160]
            return o
        o.update({"rssi": w.get("rssi"), "ssid": w.get("ssid"), "bssid": str(w.get("bssid") or "").upper(),
                  "channel": w.get("channel"), "ap_clients": w.get("ap_client_count")})
        o["ap"] = names.get(o["bssid"]) or (omada.wifi_of(d["mac"]) or {}).get("ap") or ""   # eigener Name, sonst Omada
        o["level"] = grade(o["rssi"])
        return o
    if BUS is None:
        raise RuntimeError("Cloud startet noch")
    with cf.ThreadPoolExecutor(16) as ex:
        res = list(ex.map(one, devs))
    aps = {}
    for r in res:
        if r.get("bssid"):
            a = aps.setdefault(r["bssid"], {"bssid": r["bssid"], "name": r.get("ap") or "", "ssid": r.get("ssid"),
                                            "count": 0, "weak": 0, "sum": 0})
            a["count"] += 1
            a["sum"] += r["rssi"] or 0
            a["weak"] += 1 if r["level"] in ("schwach", "kritisch") else 0
    for a in aps.values():
        a["avg"] = round(a.pop("sum") / a["count"]) if a["count"] else None
    res.sort(key=lambda x: (x.get("rssi") is None, x.get("rssi") if x.get("rssi") is not None else 0))
    return {"devices": res, "aps": sorted(aps.values(), key=lambda a: -a["weak"])}


def grade(rssi):
    if not isinstance(rssi, (int, float)):
        return ""
    return "gut" if rssi > -65 else "mittel" if rssi > -70 else "schwach" if rssi > -78 else "kritisch"


def default_net():
    """Netz, in dem die meisten Geraete stehen (/24), sonst das der Cloud."""
    import adopt
    cnt = {}
    for r in q("SELECT ip FROM devices WHERE ip LIKE '%.%.%.%' AND id NOT LIKE '%~%'"):
        try:
            n = str(ipaddress.ip_network(f"{r['ip'].split(':')[0]}/24", strict=False))
        except ValueError:
            continue
        cnt[n] = cnt.get(n, 0) + 1
    if cnt:
        return max(cnt, key=cnt.get)
    try:
        n = adopt.own_net()
        return n if isinstance(n, str) else ", ".join(n or [])
    except Exception:
        return ""


# ======================= API =======================
def _target(d):
    if d.get("dev"):
        return Target(dev=str(d["dev"]))
    if d.get("addr"):
        return Target(addr=str(d["addr"]), pw=str(d.get("pw") or ""))
    raise ValueError("Gerät oder Adresse fehlt")


def _run(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.get("/api/shellycfg")
def api_list(request: Request):
    need(request, "admin")
    import os
    broker = os.environ.get("PUBLIC_BROKER", "") or str((setting("adopt") or {}).get("broker") or "")
    if broker and ":" not in broker:
        broker += ":1883"
    return {"devices": devices(), "ws_url": shellyws.out_url(request), "broker": broker,
            "mqtt_user": os.environ.get("MQTT_DEVICE_USER", "hermit"), "net": default_net()}


@router.get("/api/shellycfg/signal")
async def api_signal(request: Request):
    need(request, "admin")
    import asyncio
    return await asyncio.to_thread(lambda: _run(signal))


@router.post("/api/shellycfg/apname")
async def api_apname(request: Request):
    """Namen fuer Access Points (BSSID -> z. B. „EAP Flur OG“), nur Anzeige."""
    need(request, "admin")
    d = await request.json()
    b = str(d.get("bssid") or "").upper()
    if not re.match(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$", b):
        raise HTTPException(400, "BSSID ungültig")
    c = dict(setting("shellycfg") or {})
    aps = dict(c.get("aps") or {})
    n = _txt(d.get("name"), 40).strip() if d.get("name") else ""
    if n:
        aps[b] = n
    else:
        aps.pop(b, None)
    c["aps"] = aps
    set_setting("shellycfg", c)
    return {"ok": True}


@router.post("/api/shellycfg/read")
async def api_read(request: Request):
    need(request, "admin")
    import asyncio
    d = await request.json()
    return await asyncio.to_thread(lambda: _run(lambda: read(_target(d))))


@router.post("/api/shellycfg/scanwifi")
async def api_scanwifi(request: Request):
    """WLAN-Suche am Geraet: welche Netze es an seinem Platz wie stark sieht."""
    need(request, "admin")
    import asyncio
    d = await request.json()

    def go():
        t = _target(d)
        if t.gen >= 2:
            r = t.rpc("WiFi.Scan", None, timeout=20) or {}
            res = r.get("results") or []
        else:
            r = t.g1("/wifiscan", timeout=20) or {}
            res = r.get("wifiscan") or r.get("results") or []
        nets = [{"ssid": x.get("ssid") or "(versteckt)", "rssi": x.get("rssi"), "channel": x.get("channel"),
                 "bssid": x.get("bssid") or "", "open": x.get("auth") in (0, "OPEN", "open")} for x in res]
        nets.sort(key=lambda x: -(x["rssi"] if isinstance(x["rssi"], (int, float)) else -999))
        return {"results": nets}
    return await asyncio.to_thread(lambda: _run(go))


@router.post("/api/shellycfg/scan")
async def api_scan(request: Request):
    need(request, "admin")
    import asyncio
    d = await request.json()
    return {"found": await asyncio.to_thread(lambda: _run(scan, d.get("net") or ""))}


@router.post("/api/shellycfg/apply")
async def api_apply(request: Request):
    """{targets: [{dev}|{addr, pw}], changes: {...}, action: reboot|check|update_stable|update_beta}"""
    need(request, "admin")
    import asyncio
    d = await request.json()
    tg = d.get("targets") or []
    if not isinstance(tg, list) or not tg:
        raise HTTPException(400, "Keine Geräte gewählt")
    if len(tg) > MAX_BULK:
        raise HTTPException(400, f"Höchstens {MAX_BULK} Geräte auf einmal")
    ch = d.get("changes") or {}
    if not isinstance(ch, dict):
        raise HTTPException(400, "Änderungen ungültig")
    action = d.get("action") or None
    if action and action not in ACTIONS:
        raise HTTPException(400, "Aktion ungültig")

    def one(x):
        try:
            return apply(_target(x), ch, action)
        except Exception as e:
            return {"target": x.get("dev") or x.get("addr") or "?", "ok": False, "restart_required": False,
                    "steps": [{"what": "Verbindung", "ok": False, "msg": str(e)}]}

    def go():
        with cf.ThreadPoolExecutor(min(8, len(tg))) as ex:
            return list(ex.map(one, tg))
    return {"results": await asyncio.to_thread(go)}
