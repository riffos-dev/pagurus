# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""WiZ-Lampen und -Steckdosen lokal per WLAN (UDP-Port 38899, JSON), ohne WiZ-Cloud.

Voraussetzung in der WiZ-App: Einstellungen → Sicherheit → „Lokal zulassen“ (aeltere App: „Lokale Kommunikation
zulassen“) und „Alle Steuerungen zulassen“.

Suche: getSystemConfig an jede Adresse der eingestellten Netze (Unicast – geht ueber VLAN-Grenzen und aus dem
Docker-Netz heraus) und zusaetzlich als Broadcast (hilft nur, wenn die Cloud im selben Netz laeuft). Gefundene Geraete
heissen wiz-<MAC>:
- RGB-Lampen (Modul …RGB…): rgbw:0 – an/aus, Helligkeit, Farbe, Weisston, Szenen
- Weisston-Lampen (…TW…): cct:0 – an/aus, Helligkeit, Weisston, Szenen
- dimmbare Lampen (…DW… und alles andere): light:0 – an/aus, Helligkeit, Szenen
- Steckdosen (…SOCKET…): switch:0, mit Leistung, wenn der Stecker misst (getPower bzw. pc im Pilot)
Zustand: getPilot alle `poll` Sekunden an alle bekannten Geraete (ein UDP-Paket je Geraet). Wer 3 Runden nicht
antwortet (z. B. Lampe am Wandschalter aus), ist offline; eine neue IP (DHCP) findet die naechste Suche ueber die MAC.
Schalten ueber Bus.switch wie bei Shellys – damit gehen Oberflaeche, Zeitplaene, Regeln, Szenen, Wandtafel und die
Matter-Bridge (Alexa/Google/Apple) ohne Sonderweg. Farbe/Weisston/Szene: /api/wiz/<dev>/set.
Neuere WiZ-Firmware antwortet signiert ("hmac") und nimmt Befehle nur signiert an: HMAC-SHA256 ueber das kompakte
JSON der params inkl. sigTs, Schluessel = udp_signing_key (32 Hex-Zeichen, einer je WiZ-Zuhause) aus dem Export fuer
lokale Integration der WiZ-App. Lesen geht auch ohne Schluessel.
Abschaltbar wie ein Add-on: WIZ=0 in der .env (Standard an, braucht keine zusaetzlichen Pakete).
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import alert, dev_name, q, set_setting, setting

ENABLED = os.environ.get("WIZ", "1").strip().lower() not in ("0", "false", "no", "off", "aus")
PORT = int(os.environ.get("WIZ_PORT", "38899"))
router = APIRouter()
BUS = None
STATE = {"last": 0, "scan": None, "scanning": False, "rescan": False, "err": ""}
_miss = {}                  # dev -> Runden ohne Antwort
_pending = {}               # dev -> (params, Zeit): gerade gesetzt, naechste Abfrage liefert evtl. noch den alten Stand
_seen = {}                  # dev -> letzte Lebenszeichen-Meldung an den Bus (ohne Aenderung nur jede Minute)
_cfg_lock = threading.RLock()
_scan_lock = threading.Lock()
_wake = threading.Event()
HOLD_S = 4
MISS_OFFLINE = 3
AUTO_SCAN_S = 600

# Klasse -> (Komponente, Bezeichnung)
CLASSES = {"RGB": ("rgbw:0", "RGB-Lampe"), "TW": ("cct:0", "Weißton-Lampe"), "DW": ("light:0", "Dimmbare Lampe"),
           "SOCKET": ("switch:0", "Steckdose"), "FANDIM": ("light:0", "Ventilator-Licht"),
           "FANTW": ("cct:0", "Ventilator-Licht")}
SCENES = {1: "Ozean", 2: "Romantik", 3: "Sonnenuntergang", 4: "Party", 5: "Kaminfeuer", 6: "Gemütlich", 7: "Wald",
          8: "Pastellfarben", 9: "Aufwachen", 10: "Schlafenszeit", 11: "Warmweiß", 12: "Tageslicht", 13: "Kaltweiß",
          14: "Nachtlicht", 15: "Konzentration", 16: "Entspannung", 17: "Echte Farben", 18: "Fernsehzeit",
          19: "Pflanzenwachstum", 20: "Frühling", 21: "Sommer", 22: "Herbst", 23: "Tiefsee", 24: "Dschungel",
          25: "Mojito", 26: "Club", 27: "Weihnachten", 28: "Halloween", 29: "Kerzenlicht", 30: "Goldweiß", 31: "Puls",
          32: "Steampunk", 33: "Diwali", 34: "Weiß", 35: "Alarm", 36: "Verschneiter Himmel", 40: "Warm dimmen"}
TW_SCENES = [6, 9, 10, 11, 12, 13, 14, 15, 16, 18, 29, 30, 31, 32, 33, 35, 40]
DW_SCENES = [9, 10, 14, 29, 31, 32, 34, 35]
RGB_SCENES = sorted(SCENES)
KEY_RE = re.compile(r'"?udp_signing_key"?\s*[:=]\s*"?([0-9a-fA-F]{32})')
E_PARAMS, E_SECURITY, E_NOMETHOD = -32602, -32605, -32601


class WizError(RuntimeError):
    def __init__(self, err):
        self.code = (err or {}).get("code")
        super().__init__(f"{(err or {}).get('message') or 'Fehler'} ({self.code})")


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def cfg():
    c = setting("wiz") or {}
    c.setdefault("nets", "")                    # leer = Netze der Suche „Neue Pagurus-Geraete“
    c.setdefault("poll", 5)
    c.setdefault("auto", True)                  # alle 10 min suchen, neue Geraete gleich einbinden
    c.setdefault("setup", False)                # erst nach der ersten Suche automatisch suchen
    c.setdefault("keys", [])                    # udp_signing_key (Hex), fuer Firmware mit Signatur
    c.setdefault("devices", {})                 # mac -> {ip, module, cls, fw, kmin, kmax, mindim, pro, key, power}
    c.setdefault("ignore", [])                  # MACs geloeschter Geraete: nicht wieder anlegen
    return c


def _save(c):
    set_setting("wiz", c)


def dev_id(mac):
    return "wiz-" + mac.lower()


def is_wiz(dev):
    return str(dev or "").split("~")[0].startswith("wiz-")


def nets(c=None):
    import adopt
    c = c or cfg()
    return (c["nets"] or "").strip() or adopt.cfg()["nets"]


def parse_keys(text):
    """Schluessel aus der Eingabe: 32 Hex-Zeichen oder der ganze Export (JSON) mit udp_signing_key."""
    t = str(text or "").strip()
    keys = [k.lower() for k in KEY_RE.findall(t)]
    if not keys and re.fullmatch(r"[0-9a-fA-F]{32}", t):
        keys = [t.lower()]
    if not keys:
        raise ValueError("Kein Schlüssel gefunden – 32 Hex-Zeichen (udp_signing_key) oder den Export der WiZ-App einfügen")
    return list(dict.fromkeys(keys))


# ======================= UDP =======================
def _sock():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if hasattr(socket, "SIO_UDP_CONNRESET"):    # Windows: ICMP „Port unerreichbar“ bricht sonst recvfrom ab
        try:
            s.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (OSError, ValueError):
            pass
    s.bind(("", 0))
    return s


def _multi(ips, msg, timeout=1.5, tries=2, bcast=()):
    """msg an alle ips (und Broadcast-Adressen) schicken, fehlende Antworten nachfragen.
    Liefert {ip: Antwort} – die erste Antwort mit passender Methode je Absender."""
    ips = list(dict.fromkeys(ips))
    out = {}
    data = json.dumps(msg, separators=(",", ":")).encode()
    s = _sock()
    try:
        for t in range(max(1, tries)):
            todo = [ip for ip in ips if ip not in out] + (list(bcast) if t == 0 else [])
            if not todo:
                break
            for ip in todo:
                try:
                    s.sendto(data, (ip, PORT))
                except OSError:
                    pass                        # Netz nicht erreichbar o. Ae.
            end = time.time() + timeout / max(1, tries)
            while time.time() < end:
                s.settimeout(max(0.01, end - time.time()))
                try:
                    raw, (ip, _) = s.recvfrom(8192)
                except socket.timeout:
                    break
                except ConnectionResetError:
                    continue
                except OSError:
                    break
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("method") == msg["method"] and ip not in out:
                    out[ip] = d
            if not bcast and all(ip in out for ip in ips):
                break
    finally:
        s.close()
    return out


def _sign(msg, key):
    params = dict(msg.get("params") or {})
    params["sigTs"] = int(time.time())
    dig = hmac.new(bytes.fromhex(key), json.dumps(params, separators=(",", ":")).encode(), hashlib.sha256).digest()
    return {"method": msg["method"], "env": "pro", "params": params, "hmac": base64.b64encode(dig).decode()}


def _req(ip, method, params=None, key=None, timeout=2.0):
    msg = {"method": method, "params": params or {}}
    if key:
        msg = _sign(msg, key)
    r = _multi([ip], msg, timeout=timeout, tries=4).get(ip)
    if r is None:
        raise TimeoutError(f"WiZ {ip} antwortet nicht")
    if "error" in r:
        raise WizError(r["error"])
    return r


def _result(r):
    res = dict(r.get("result") or {})
    res.pop("sigTs", None)
    return res


# ======================= Geraete =======================
def _classify(module, type_id=None):
    try:
        ident = module.split("_")[1].upper()
    except (AttributeError, IndexError):
        return "DW"
    if "RGB" in ident:
        return "RGB"
    if "DDTW" in ident:
        return "FANTW"
    if "TW" in ident:
        return "TW"
    if "SOCKET" in ident:
        return "SOCKET"
    if "FANDIM" in ident:
        return "FANDIM"
    return "DW"


def _scenes(cls):
    return {"RGB": RGB_SCENES, "TW": TW_SCENES, "FANTW": TW_SCENES, "DW": DW_SCENES}.get(cls, [])


def _probe(ip, sysconf):
    """Neues/umgezogenes Geraet: Typ, Weissbereich, kleinste Helligkeit, Leistungsmessung."""
    sc = _result(sysconf)
    mac = str(sc.get("mac") or "").lower()
    module = sc.get("moduleName") or ""
    d = {"ip": ip, "module": module, "fw": sc.get("fwVersion") or "", "cls": _classify(module, sc.get("typeId")),
         "pro": "hmac" in sysconf, "kmin": None, "kmax": None, "mindim": 10, "power": False}
    rng = None
    try:
        mc = _result(_req(ip, "getModelConfig", timeout=1.5))
        rng = mc.get("cctRange") or mc.get("extRange")
        d["mindim"] = int(mc.get("minDimLevel") or 10)
    except Exception:
        try:
            uc = _result(_req(ip, "getUserConfig", timeout=1.5))
            rng = uc.get("extRange") or uc.get("whiteRange")
        except Exception:
            pass
    if rng:
        d["kmin"], d["kmax"] = int(min(rng)), int(max(rng))
    elif d["cls"] in ("RGB", "TW", "FANTW"):
        d["kmin"], d["kmax"] = (2200, 6500) if d["cls"] == "RGB" else (2700, 6500)
    if d["cls"] == "SOCKET":
        try:
            d["power"] = "power" in _result(_req(ip, "getPower", timeout=1.5))
        except Exception:
            d["power"] = False
    return mac, d


def _row(mac, d, c):
    """Geraetezeile anlegen bzw. IP/Firmware nachziehen. Liefert dev oder None (geloescht/ignoriert)."""
    import bus
    if mac in c["ignore"]:
        return None
    dev = dev_id(mac)
    comp, kind = CLASSES.get(d["cls"], CLASSES["DW"])
    if not bus.known(dev):
        bus.ensure(dev)
        q("UPDATE devices SET comp=?, app='WiZ', gen=0, name=COALESCE(NULLIF(name,''), ?) WHERE id=?",
          (comp, f"WiZ {kind} {mac[-4:].upper()}", dev))
        alert(dev, "info", f"WiZ {kind} ({d['module'] or '?'}) unter {d['ip']} eingebunden", push=False)
    q("UPDATE devices SET model=?, ver=?, mac=?, ip=?, info=? WHERE id=?",
      (f"WiZ {kind}", d.get("fw") or None, mac, d["ip"],
       json.dumps({"wiz_module": d["module"], "wiz_class": d["cls"], "mac": mac}), dev))
    return dev


def _status(res, d, old):
    cls = d["cls"]
    st = {"output": bool(res.get("state"))}
    if res.get("rssi") is not None:
        st["rssi"] = res["rssi"]
    if cls != "SOCKET":
        if res.get("dimming") is not None:
            st["brightness"] = max(1, min(100, int(res["dimming"])))
        sid = int(res.get("sceneId") or 0)
        st["scene"] = sid
        st["scene_name"] = SCENES.get(sid, f"Szene {sid}") if sid else None
        if cls in ("RGB", "TW", "FANTW"):
            temp = int(res.get("temp") or 0)
            st["ct"] = temp if temp and not sid else None
        if cls == "RGB":
            rgb = [res.get(k) for k in ("r", "g", "b")]
            st["rgb"] = [int(v) for v in rgb] if all(v is not None for v in rgb) and not st.get("ct") and not sid else None
            st["cw"], st["ww"] = res.get("c"), res.get("w")
        if res.get("speed") is not None:
            st["speed"] = res["speed"]
    st["wiz"] = {"cls": cls, "kmin": d.get("kmin"), "kmax": d.get("kmax"), "mindim": d.get("mindim", 10),
                 "scenes": [[i, SCENES[i]] for i in _scenes(cls)], "pro": bool(d.get("pro"))}
    return st


def _power(st, old, w):
    """Leistung (W) und daraus hochgezaehlte Energie (Wh, wie Shelly aenergy.total) eintragen."""
    st["apower"] = round(w, 1)
    tot = float((old.get("aenergy") or {}).get("total") or 0.0)
    t0 = old.get("_pts")
    now = time.time()
    if t0 and 0 < now - t0 < 600:
        tot += (float(old.get("apower") or 0) + w) / 2 * (now - t0) / 3600
    st["aenergy"] = {"total": round(tot, 3)}
    st["_pts"] = now


def poll_once():
    import bus
    c = cfg()
    devs = {mac: d for mac, d in c["devices"].items() if mac not in c["ignore"] and d.get("ip")}
    if not devs:
        STATE["last"] = time.time()
        return
    by_ip = {d["ip"]: mac for mac, d in devs.items()}
    res = _multi(list(by_ip), {"method": "getPilot", "params": {}}, timeout=1.5, tries=3)
    pw_ips = [d["ip"] for d in devs.values() if d.get("power") and d["ip"] in res]
    pw = _multi(pw_ips, {"method": "getPower", "params": {}}, timeout=1.0, tries=2) if pw_ips else {}
    for ip, mac in by_ip.items():
        dev, d = dev_id(mac), devs[mac]
        r = res.get(ip)
        pilot = _result(r) if r and "result" in r else None
        if pilot is None or (pilot.get("mac") and str(pilot["mac"]).lower() != mac):
            n = _miss[dev] = _miss.get(dev, 0) + 1
            if n == MISS_OFFLINE:
                if bus.known(dev):
                    bus.seen(dev, online=False)
                STATE["rescan"] = True          # evtl. neue IP (DHCP) – bei der naechsten Gelegenheit suchen
            continue
        _miss.pop(dev, None)
        if not bus.known(dev):
            if _row(mac, d, c) is None:
                continue
        if "hmac" in r and not d.get("pro"):
            with _cfg_lock:
                c2 = cfg()
                if mac in c2["devices"]:
                    c2["devices"][mac]["pro"] = True
                    _save(c2)
            d["pro"] = True
        row = q("SELECT status, comp, online FROM devices WHERE id=?", (dev,), one=True)
        old = json.loads(row["status"] or "{}")
        comp = CLASSES.get(d["cls"], CLASSES["DW"])[0]
        st = _status(pilot, d, old)
        p = _pending.get(dev)
        if p:                                   # gerade geschaltet: alten Stand nicht zurueckschreiben
            if time.time() - p[1] > HOLD_S or all(st.get(k) == v for k, v in p[0].items()):
                _pending.pop(dev, None)
            else:
                st.update(p[0])
        w = None
        if pilot.get("pc") is not None:
            w = float(pilot["pc"]) / 1000
        elif ip in pw and "result" in pw[ip] and _result(pw[ip]).get("power") is not None:
            w = float(_result(pw[ip])["power"]) / 1000
        if w is not None:
            _power(st, old, w)
        changed = row["comp"] != comp or not row["online"] or w is not None or \
            any(old.get(k) != v for k, v in st.items() if k != "_pts")
        if changed:
            bus.set_status(dev, comp, st, merge=True)
            _seen[dev] = time.time()
        elif time.time() - _seen.get(dev, 0) > 60:
            bus.seen(dev)
            _seen[dev] = time.time()
    STATE["last"] = time.time()


def scan(net_text=None, ips=None):
    """WiZ-Geraete suchen (Unicast an alle Adressen + Broadcast), neue einbinden, IP-Wechsel nachziehen."""
    import adopt
    if not _scan_lock.acquire(blocking=False):
        raise RuntimeError("Suche läuft bereits")
    try:
        STATE["scanning"] = True
        c = cfg()
        bc = []
        if ips:
            targets = list(ips)
        else:
            text = net_text if net_text is not None and str(net_text).strip() else nets(c)
            targets = adopt.ips_from(text)
            bc = ["255.255.255.255"]
            for part in re.split(r"[,\s;]+", text.strip()):
                if "/" in part:
                    try:
                        bc.append(str(ipaddress.ip_network(part, strict=False).broadcast_address))
                    except ValueError:
                        pass
        res = _multi(targets, {"method": "getSystemConfig", "params": {}}, timeout=3.0, tries=2, bcast=bc)
        found, new = [], 0
        for ip, r in res.items():
            if "result" not in r:
                continue
            try:
                mac, d = _probe(ip, r)
            except Exception as e:
                print("WiZ", ip, e, flush=True)
                continue
            if not mac:
                continue
            with _cfg_lock:
                c = cfg()
                prev = c["devices"].get(mac) or {}
                if prev.get("key") is not None:
                    d["key"] = prev["key"]
                d["pro"] = d["pro"] or bool(prev.get("pro"))
                c["devices"][mac] = d
                c["setup"] = True
                _save(c)
            if not prev:
                new += 1
            _row(mac, d, c)
            _miss.pop(dev_id(mac), None)
            found.append(mac)
        with _cfg_lock:
            c = cfg()
            c["setup"] = True
            _save(c)
        STATE["scan"] = {"ts": time.time(), "found": len(found), "new": new, "targets": len(targets)}
        STATE["rescan"] = False
        STATE["err"] = ""
        _wake.set()
        return STATE["scan"]
    finally:
        STATE["scanning"] = False
        _scan_lock.release()


def _loop():
    last_scan = time.time() - AUTO_SCAN_S + 60      # erste automatische Suche eine Minute nach dem Start
    last_rescan = 0
    while True:
        try:
            poll_once()
        except Exception as e:
            STATE["err"] = str(e)
            print("WiZ:", e, flush=True)
        c = cfg()
        now = time.time()
        try:
            if c["setup"] and ((c["auto"] and now - last_scan > AUTO_SCAN_S) or
                               (STATE["rescan"] and now - last_rescan > 120)):
                last_scan = last_rescan = now
                scan()
        except Exception as e:
            STATE["err"] = f"Suche: {e}"
            print("WiZ-Suche:", e, flush=True)
        if _wake.wait(max(2, int(c.get("poll") or 5))):
            _wake.clear()
            time.sleep(0.3)


# ======================= Schalten =======================
def _dev(dev):
    mac = dev.split("~")[0][len("wiz-"):]
    d = cfg()["devices"].get(mac)
    if not d or not d.get("ip"):
        raise RuntimeError(f"{dev_name(dev)}: WiZ-Gerät unbekannt – bitte unter Einstellungen → Andere Marken → WiZ suchen")
    return mac, d


def _set(dev, params):
    """setPilot senden – unsigniert oder, wenn die Firmware es verlangt, signiert (alle hinterlegten Schluessel)."""
    if not ENABLED:
        raise RuntimeError("WiZ ist abgeschaltet (WIZ=0 in der .env)")
    mac, d = _dev(dev)
    c = cfg()
    keys = list(c["keys"])
    if d.get("key") in keys:                    # zuletzt passender Schluessel zuerst
        keys.remove(d["key"])
        keys.insert(0, d["key"])
    order = ([None] if not d.get("pro") else []) + keys
    if not order:
        raise RuntimeError(f"{dev_name(dev)}: Firmware verlangt signierte Befehle – Schlüssel (udp_signing_key) "
                           "aus der WiZ-App unter Einstellungen → Andere Marken → WiZ eintragen")
    last = None
    for key in order:
        try:
            r = _req(d["ip"], "setPilot", params, key=key)
        except WizError as e:
            last = e
            if e.code in (E_PARAMS, E_SECURITY) and (key is None and keys or key is not None):
                continue                        # unsigniert abgelehnt bzw. falscher Schluessel: naechsten probieren
            break
        except TimeoutError:
            raise RuntimeError(f"{dev_name(dev)} antwortet nicht (WiZ {d['ip']})")
        if key is not None or "hmac" in r:
            with _cfg_lock:
                c2 = cfg()
                if mac in c2["devices"]:
                    c2["devices"][mac].update(pro=key is not None or c2["devices"][mac].get("pro", False), key=key)
                    _save(c2)
        _wake.set()
        return {"ok": True}
    if last is not None and last.code == E_SECURITY:
        raise RuntimeError(f"{dev_name(dev)}: Schlüssel passt nicht (Security error) – udp_signing_key prüfen")
    if last is not None and last.code == E_PARAMS and not keys:
        raise RuntimeError(f"{dev_name(dev)}: Befehl abgelehnt (Invalid params) – neuere Firmware verlangt den "
                           "Schlüssel aus der WiZ-App (Einstellungen → Andere Marken → WiZ)")
    raise RuntimeError(f"{dev_name(dev)}: {last}")


def _apply(dev, params, shown):
    import bus
    _set(dev, params)
    _pending[dev] = (shown, time.time())
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    if r:
        bus.set_status(dev, r["comp"] or "light:0", shown, merge=True)
    return {"ok": True}


def switch(dev, on=None, brightness=None):
    """Fuer Bus.switch: an/aus/umschalten, bei Lampen Helligkeit (0 = aus)."""
    mac, d = _dev(dev)
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    st = json.loads(r["status"] or "{}") if r else {}
    if brightness is not None and d["cls"] != "SOCKET":
        b = int(round(float(brightness)))
        if b <= 0:
            return _apply(dev, {"state": False}, {"output": False})
        b = max(int(d.get("mindim") or 10), min(100, b))
        return _apply(dev, {"state": True, "dimming": b}, {"output": True, "brightness": b})
    on = (not st.get("output")) if on is None else bool(on)
    return _apply(dev, {"state": on}, {"output": on})


def set_light(dev, b):
    """Farbe {"rgb": [r,g,b]}, Weisston {"ct": K}, Szene {"scene": id, "speed": 10–200}, optional "brightness"."""
    mac, d = _dev(dev)
    cls = d["cls"]
    p, shown = {"state": True}, {"output": True}
    if b.get("brightness") is not None:
        v = max(int(d.get("mindim") or 10), min(100, int(round(float(b["brightness"])))))
        p["dimming"] = shown["brightness"] = v
    if b.get("rgb") is not None:
        if cls != "RGB":
            raise RuntimeError(f"{dev_name(dev)}: keine Farblampe")
        rgb = [max(0, min(255, int(x))) for x in list(b["rgb"])[:3]]
        if len(rgb) != 3:
            raise RuntimeError("rgb: drei Werte 0–255")
        if not any(rgb):
            rgb = [1, 1, 1]
        p.update(r=rgb[0], g=rgb[1], b=rgb[2], c=0, w=0)
        shown.update(rgb=rgb, ct=None, scene=0, scene_name=None)
    elif b.get("ct") is not None:
        if cls not in ("RGB", "TW", "FANTW"):
            raise RuntimeError(f"{dev_name(dev)}: kein Weißton einstellbar")
        k = int(round(float(b["ct"])))
        k = max(int(d.get("kmin") or 2200), min(int(d.get("kmax") or 6500), k))
        p["temp"] = k
        shown.update(ct=k, rgb=None, scene=0, scene_name=None)
    elif b.get("scene") is not None:
        sid = int(b["scene"])
        if sid not in _scenes(cls):
            raise RuntimeError(f"{dev_name(dev)}: Szene {sid} gibt es für diese Lampe nicht")
        p["sceneId"] = sid
        if b.get("speed") is not None:
            p["speed"] = max(10, min(200, int(b["speed"])))
        shown.update(scene=sid, scene_name=SCENES.get(sid), ct=None, rgb=None)
    elif "dimming" not in p:
        raise RuntimeError("Nichts zu setzen (rgb, ct, scene oder brightness)")
    return _apply(dev, p, shown)


def forget(dev):
    """Geraet in der Cloud geloescht: MAC merken, damit die naechste Suche es nicht wieder anlegt."""
    mac = dev.split("~")[0][len("wiz-"):]
    with _cfg_lock:
        c = cfg()
        if mac and mac not in c["ignore"]:
            c["ignore"].append(mac)
            _save(c)
    _miss.pop(dev, None)
    _pending.pop(dev, None)
    return 0


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= API =======================
def _view():
    c = cfg()
    rows = {r["id"]: r for r in q("SELECT id, name, online, status FROM devices WHERE id LIKE 'wiz-%'")}
    devs = []
    for mac, d in sorted(c["devices"].items(), key=lambda x: x[1].get("ip") or ""):
        dev = dev_id(mac)
        r = rows.get(dev)
        devs.append({"mac": mac, "dev": dev, "ip": d.get("ip"), "module": d.get("module"), "fw": d.get("fw"),
                     "cls": d.get("cls"), "kind": CLASSES.get(d.get("cls"), CLASSES["DW"])[1],
                     "pro": bool(d.get("pro")), "power": bool(d.get("power")),
                     "name": (r["name"] if r else None) or "", "online": bool(r and r["online"]),
                     "ignored": mac in c["ignore"], "known": bool(r)})
    return {"enabled": ENABLED, "nets": c["nets"], "nets_eff": nets(c), "poll": c["poll"], "auto": c["auto"],
            "keys": len(c["keys"]), "scan": STATE["scan"], "scanning": STATE["scanning"], "last": STATE["last"],
            "err": STATE["err"], "devices": devs}


def _on():
    if not ENABLED:
        raise HTTPException(404, "WiZ ist abgeschaltet (WIZ=0 in der .env)")


@router.get("/api/wiz")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False, "devices": []}
    return _view()


@router.post("/api/wiz/config")
async def api_cfg(request: Request):
    import adopt
    need(request, "admin")
    _on()
    d = await request.json()
    with _cfg_lock:
        c = cfg()
        if "nets" in d:
            t = str(d["nets"] or "").strip()
            if t:
                try:
                    adopt.ips_from(t)
                except ValueError as e:
                    raise HTTPException(400, str(e))
            c["nets"] = t
        if "poll" in d:
            try:
                c["poll"] = max(2, min(300, int(d["poll"])))
            except (TypeError, ValueError):
                raise HTTPException(400, "Abfrage-Intervall ungültig")
        if "auto" in d:
            c["auto"] = bool(d["auto"])
        if d.get("key_clear"):                  # Abmelden: Schluessel loeschen
            c["keys"] = []
            for x in c["devices"].values():
                x.pop("key", None)
        elif d.get("key"):
            try:
                new = parse_keys(d["key"])
            except ValueError as e:
                raise HTTPException(400, str(e))
            c["keys"] = list(dict.fromkeys(new + c["keys"]))
        _save(c)
    _wake.set()
    return _view()


@router.post("/api/wiz/scan")
async def api_scan(request: Request):
    import asyncio
    need(request, "admin")
    _on()
    d = await request.json() if (await request.body()) else {}
    ip = str(d.get("ip") or "").strip()
    try:
        if ip:
            try:
                ipaddress.ip_address(ip)
            except ValueError:
                raise HTTPException(400, "IP-Adresse ungültig")
            res = await asyncio.to_thread(scan, None, [ip])
            if not res["found"]:
                raise HTTPException(404, f"Unter {ip} antwortet kein WiZ-Gerät (Port 38899) – in der WiZ-App "
                                         "„Lokal zulassen“ einschalten, Lampe eingeschaltet?")
        else:
            await asyncio.to_thread(scan, d.get("nets"))
    except (RuntimeError, ValueError) as e:
        raise HTTPException(400, str(e))
    return _view()


@router.post("/api/wiz/restore")
async def api_restore(request: Request):
    need(request, "admin")
    _on()
    mac = str((await request.json()).get("mac") or "").lower()
    with _cfg_lock:
        c = cfg()
        c["ignore"] = [m for m in c["ignore"] if m != mac]
        _save(c)
        d = c["devices"].get(mac)
    if d:
        _row(mac, d, cfg())
    _wake.set()
    return _view()


@router.post("/api/wiz/{dev}/set")
async def api_set(dev: str, request: Request):
    """{"rgb": [r,g,b]} | {"ct": 2700} | {"scene": 6, "speed": 100} | {"brightness": 50} | {"on": true}"""
    import asyncio
    need(request, "user")
    _on()
    r = q("SELECT locked FROM devices WHERE id=?", (dev,), one=True)
    if not r or not is_wiz(dev):
        raise HTTPException(404, "Unbekanntes Gerät")
    if r["locked"]:
        raise HTTPException(423, "Gesperrt – Schalten von Hand ist für dieses Gerät abgeschaltet")
    b = await request.json()
    try:
        if set(b) <= {"on"}:
            return await asyncio.to_thread(switch, dev, b.get("on"))
        return await asyncio.to_thread(set_light, dev, b)
    except (RuntimeError, ValueError, TypeError) as e:
        raise HTTPException(502, str(e))
