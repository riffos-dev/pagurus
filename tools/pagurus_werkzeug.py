#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""
Pagurus Werkzeug – ein Werkzeug für alles: per USB flashen, alle Geräte im Netz finden und aktualisieren.

Startet einen kleinen Webserver auf dem PC und öffnet die Oberfläche im Browser (Chrome oder Edge,
wegen Web Serial). Bereiche:
  * USB       – Chip erkennen (ESP8266/ESP8285, ESP32, ESP32-C3, ESP32-S3), passende Pagurus-Variante
                anbieten und per USB-Seriell-Adapter schreiben (esptool-js, liegt in tools/web/).
  * Netzwerk  – Pagurus-Geräte suchen, Version und Variante anzeigen, ausgewählte oder alle aktualisieren.
                Weg 1: das Gerät lädt selbst von GitHub. Klappt das nicht (HTTPS, schwaches WLAN), stellt der
                PC die Firmware über HTTP im LAN bereit (lokaler Spiegel) und das Gerät holt sie dort.
  * Umstieg   – Original-Shelly-Firmware/Tasmota per WLAN auf Pagurus: startet den bekannten RiffOS Flasher.

Die Firmware kommt immer frisch aus riffos-dev/pagurus (main) und wird in tools/.cache/fw/ zwischengespeichert;
ohne Internet nimmt das Werkzeug update.json und bin/ neben sich.

Aufruf:   python tools/pagurus_werkzeug.py [--port 8270] [--no-browser]
          python tools/pagurus_werkzeug.py --cli-update 192.168.3.0/24 [--local] [--password …]
Nur Python-Standardbibliothek. Windows-Firewall: eingehend TCP 8270 erlauben (nur für den lokalen Spiegel).
"""
import argparse, concurrent.futures, hashlib, http.server, ipaddress, json, pathlib, re, socket, socketserver
import subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser

# Windows-Konsole oder umgeleitete Ausgabe mit cp1252: Zeichen wie „→“ dürfen das Programm nicht abbrechen.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

HERE = pathlib.Path(__file__).resolve().parent
if getattr(sys, "frozen", False):                      # PyInstaller: Daten im Entpackordner, bin/ neben der EXE
    ROOT = pathlib.Path(sys.executable).resolve().parent
    WEB = pathlib.Path(getattr(sys, "_MEIPASS", ROOT)) / "web"
    CACHE = ROOT / ".cache" / "fw"
else:
    ROOT = HERE.parent
    WEB = HERE / "web"
    CACHE = HERE / ".cache" / "fw"
sys.path.insert(0, str(HERE))
import pagurus_scanner as ps  # noqa: E402

VERSION = "1.0.12"
RAW = "https://raw.githubusercontent.com/riffos-dev/pagurus/main/"
PORT = 8270
UA = f"PagurusWerkzeug/{VERSION}"

# USB: Variante -> (Chip, Datei in bin/, Beschreibung, Flashgröße in MB oder None)
USB_VARIANTS = [
    ("pagurus-1", "ESP8266", "pagurus-1.bin", "Shelly 1", 2),
    ("pagurus-1-addon", "ESP8266", "pagurus-1-addon.bin", "Shelly 1 mit Add-on (Taster/Fühler)", 2),
    ("pagurus-1pm", "ESP8266", "pagurus-1pm.bin", "Shelly 1PM", 2),
    ("pagurus-1pm-addon", "ESP8266", "pagurus-1pm-addon.bin", "Shelly 1PM mit Add-on (Taster/Fühler)", 2),
    ("pagurus-1pm-meter", "ESP8266", "pagurus-1pm-meter.bin", "Shelly 1PM – Messfirmware", 2),
    ("pagurus-plugs", "ESP8266", "pagurus-plugs.bin", "Shelly Plug S", 2),
    ("pagurus-plugs-meter", "ESP8266", "pagurus-plugs-meter.bin", "Shelly Plug S – Messfirmware", 2),
    ("pagurus-plug", "ESP8266", "pagurus-plug.bin", "Shelly Plug (16 A)", 2),
    ("pagurus-plug-meter", "ESP8266", "pagurus-plug-meter.bin", "Shelly Plug – Messfirmware", 2),
    ("pagurus-duo", "ESP8266", "pagurus-duo.bin", "Shelly Duo", 2),
    ("pagurus-rgbw2", "ESP8266", "pagurus-rgbw2.bin", "Shelly RGBW2 (Farbmodus)", 2),
    ("pagurus-dimmer2", "ESP8266", "pagurus-dimmer2.bin", "Shelly Dimmer 2", 2),
    ("pagurus-25", "ESP8266", "pagurus-25.bin", "Shelly 2.5 – Schalter", 2),
    ("pagurus-25-cover", "ESP8266", "pagurus-25-cover.bin", "Shelly 2.5 – Rollladen", 2),
    ("pagurus-i3", "ESP8266", "pagurus-i3.bin", "Shelly i3 (3 Eingänge)", 2),
    ("pagurus-3em", "ESP8266", "pagurus-3em.bin", "Shelly 3EM (drei Phasen)", 2),
    ("pagurus-ht", "ESP8266", "pagurus-ht.bin", "Shelly H&T Gen1 (Batterie)", 2),
    ("pagurus-rfbridge", "ESP8266", "pagurus-rfbridge.bin", "Sonoff RF Bridge (ESP8285, 1 MB)", 1),
    ("pagurus-plug1m", "ESP8266", "pagurus-plug1m.bin", "1-MB-Steckdose (ESP8285)", 1),
    ("pagurus-sp112", "ESP8266", "pagurus-sp112.bin", "Gosund SP112 (ESP8285, 1 MB)", 1),
    ("pagurus-sp112-cse", "ESP8266", "pagurus-sp112-cse.bin", "Gosund SP112 mit CSE7766 / BlitzWolf SHP5 (ESP8285, 1 MB)", 1),
    ("pagurus-sp1", "ESP8266", "pagurus-sp1.bin", "Gosund SP1 (ESP8285, 1 MB)", 1),
    ("pagurus-ir-d1mini", "ESP8266", "pagurus-ir-d1mini.bin", "IR-Sender D1 mini", 4),
    ("pagurus-tclac-esp32", "ESP32", "pagurus-tclac-esp32-factory.bin", "Klima TCL (ESP32)", None),
    ("pagurus-aztouch-esp32", "ESP32", "pagurus-aztouch-esp32-factory.bin", "AZ-Touch Display (ESP32)", None),
    ("pagurus-ir-esp32", "ESP32", "pagurus-ir-esp32-factory.bin", "IR-Sender (ESP32)", None),
    ("pagurus-ble-esp32", "ESP32", "pagurus-ble-esp32-factory.bin", "Bluetooth-Brücke BLU/BTHome + Victron (ESP32)", None),
    ("pagurus-bwwp-esp32", "ESP32", "pagurus-bwwp-esp32-factory.bin", "Warmwasser-WP Modbus (ESP32)", None),
    ("pagurus-bwwp-esp32s3", "ESP32-S3", "pagurus-bwwp-esp32s3-factory.bin", "Warmwasser-WP Modbus (ESP32-S3)", None),
    ("pagurus-midea-esp32c3", "ESP32-C3", "pagurus-midea-esp32c3-factory.bin", "Klima Midea/Dimstal (ESP32-C3)", None),
    ("pagurus-midea-esp32s3", "ESP32-S3", "pagurus-midea-esp32s3-factory.bin", "Klima Midea/Dimstal (ESP32-S3 Mini)", None),
    ("pagurus-tuer-8048s070", "ESP32-S3", "pagurus-tuer-8048s070-factory.bin", "Türspion 7\" (ESP32-8048S070)", 16),
    ("pagurus-gast-8048s070", "ESP32-S3", "pagurus-gast-8048s070-factory.bin", "Gästeanzeige 7\" (ESP32-8048S070)", 16),
    ("pagurus-sprech-a1s", "ESP32", "pagurus-sprech-a1s-factory.bin", "Sprechstelle Haustür (ESP32 Audio Kit A1S)", None),
    ("pagurus-sat-s3", "ESP32-S3", "pagurus-sat-s3-factory.bin", "Sprach-Satellit (ESP32-S3 + INMP441 + MAX98357A)", None),
]
NAME_OK = re.compile(r"^[A-Za-z0-9._-]+$")


def log(*a):
    if sys.stdout:                        # pythonw: keine Konsole
        print(time.strftime("%H:%M:%S"), *a, flush=True)


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:4]) or (0,)


# ======================= Firmware-Quelle =======================
class Firmware:
    """update.json + Dateien aus GitHub (main), zwischengespeichert. Ohne Internet: update.json/bin neben dem Werkzeug."""

    def __init__(self):
        self.lock = threading.Lock()
        self.manifest, self.source, self.loaded = None, "", 0.0

    def get_manifest(self, fresh=False):
        with self.lock:
            if self.manifest and not fresh and time.time() - self.loaded < 300:
                return self.manifest
            CACHE.mkdir(parents=True, exist_ok=True)
            try:
                data = fetch(RAW + "update.json?t=" + str(int(time.time())), 20)
                m = json.loads(data)
                (CACHE / "update.json").write_bytes(data)
                self.manifest, self.source = m, "github"
            except Exception as e:
                log("update.json von GitHub nicht erreichbar:", e)
                for p, src in ((CACHE / "update.json", "cache"), (ROOT / "update.json", "lokal")):
                    if p.exists():
                        self.manifest, self.source = json.loads(p.read_text("utf-8")), src
                        break
                else:
                    raise RuntimeError("Keine update.json – weder GitHub noch lokal")
            self.loaded = time.time()
            return self.manifest

    def latest(self, variant):
        m = self.get_manifest()
        f = (m.get("files") or {}).get(variant) or {}
        return f.get("version") or m.get("version", "")

    def expected_sha(self, name):
        for f in (self.get_manifest().get("files") or {}).values():
            if f.get("url") == "bin/" + name:
                return f.get("sha256")
            if f.get("loader") == "bin/" + name:
                return f.get("loader_sha256")
        return None

    def file(self, name):
        """Pfad zur Datei bin/<name> passend zur aktuellen update.json (lädt bei Bedarf)."""
        if not NAME_OK.match(name):
            raise ValueError("Dateiname")
        m = self.get_manifest()
        sha = self.expected_sha(name)
        local = ROOT / "bin" / name
        if self.source == "lokal":
            if local.exists():
                return local
            raise FileNotFoundError(name)
        d = CACHE / str(m.get("version", "x"))
        p = d / name
        if p.exists() and (not sha or sha256(p.read_bytes()) == sha):
            return p
        try:
            data = fetch(RAW + "bin/" + name + "?v=" + str(m.get("version", "")), 120)
        except Exception as e:
            if local.exists() and (not sha or sha256(local.read_bytes()) == sha):
                return local
            raise RuntimeError(f"{name} nicht ladbar: {e}")
        if sha and sha256(data) != sha:
            raise RuntimeError(f"{name}: SHA-256 passt nicht zur update.json")
        d.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        return p


def fetch(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def sha256(b):
    return hashlib.sha256(b).hexdigest()


FW = Firmware()


# ======================= Geräte-Zugriff =======================
def rpc(ip, method, params=None, password="", timeout=8):
    url = f"http://{ip}/rpc"
    body = json.dumps({"id": 1, "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": UA,
                                                          "Connection": "close"})
    opener = urllib.request.build_opener()
    if password:
        pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        pm.add_password(None, url, "admin", password)
        opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(pm),
                                             urllib.request.HTTPBasicAuthHandler(pm))
    with opener.open(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8", "replace") or "{}")
    if isinstance(d, dict) and d.get("error"):
        raise RuntimeError(d["error"].get("message") or str(d["error"]))
    return d.get("result") if isinstance(d, dict) and "result" in d else d


def try_rpc(ip, method, params=None, password="", timeout=8, tries=3):
    last = None
    for i in range(tries):
        try:
            return rpc(ip, method, params, password, timeout)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RuntimeError("Passwort nötig/falsch")
            last = e
        except RuntimeError:
            raise
        except Exception as e:
            last = e
        time.sleep(1 + i)
    raise RuntimeError(f"{method}: {last}")


def shelly_info(ip, timeout=5):
    try:
        req = urllib.request.Request(f"http://{ip}/shelly", headers={"User-Agent": UA, "Connection": "close"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def is_pagurus(sh):
    if not isinstance(sh, dict):
        return False
    s = (str(sh.get("fw_id", "")) + " " + str(sh.get("model", ""))).lower()
    return "hermit" in s or "pagurus" in s or "variant" in sh


def device_details(ip, password=""):
    """Version, Variante, Plattform und Update-Adresse eines Pagurus-Geräts."""
    sh = shelly_info(ip)
    if not is_pagurus(sh):
        raise RuntimeError("kein Pagurus-Gerät")
    d = {"ip": ip, "ver": sh.get("ver", ""), "name": sh.get("name") or "", "model": sh.get("model", ""),
         "mac": sh.get("mac", ""), "variant": sh.get("variant", ""), "esp32": "variant" in sh, "upd_url": ""}
    if d["esp32"]:                        # esp32/src (auch D1-mini-IR): Variante in /shelly
        cfg = try_rpc(ip, "Shelly.GetConfig", password=password)
        d["upd_url"] = ((cfg or {}).get("update") or {}).get("url", "")
    else:                                 # ESP8266-Shellys: Variante in Sys.GetConfig
        cfg = try_rpc(ip, "Sys.GetConfig", password=password)
        u = (cfg or {}).get("updates") or {}
        d["variant"], d["upd_url"] = u.get("variant", ""), u.get("url", "")
        d["name"] = d["name"] or ((cfg or {}).get("device") or {}).get("name") or ""
    return d


def update_error(ip, d, password):
    try:
        if d["esp32"]:
            st = rpc(ip, "Sys.GetStatus", password=password, timeout=4)
            return (st or {}).get("upd_error", "")
        u = (rpc(ip, "Sys.GetConfig", password=password, timeout=4) or {}).get("updates") or {}
        return u.get("last_error", "") if u.get("state") in ("idle", "", None) else ""
    except Exception:
        return ""


def set_upd_url(ip, d, url, password):
    cfg = {"update": {"url": url}} if d["esp32"] else {"updates": {"url": url}}
    try_rpc(ip, "Sys.SetConfig", {"config": cfg}, password)


def local_ip_for(ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((ip, 80))
        return s.getsockname()[0]
    finally:
        s.close()


def wait_new_version(ip, d, target, seconds, password, status):
    """Wartet, bis das Gerät mit Zielversion zurück ist. Liefert (ok, Fehlertext)."""
    t0, seen_off, err_seen = time.time(), False, ""
    while time.time() - t0 < seconds:
        time.sleep(3)
        sh = shelly_info(ip, timeout=3)
        if sh is None:
            if not seen_off:
                status("startet neu …")
            seen_off = True
            continue
        if vtuple(sh.get("ver")) >= vtuple(target):
            return True, ""
        if time.time() - t0 > 12:                       # Gerät antwortet, alte Version: Fehler gemeldet?
            e = update_error(ip, d, password)
            if e and e != err_seen:
                err_seen = e
                if e not in ("Keine neuere Version",):
                    return False, e
        el = int(time.time() - t0)
        status(f"lädt … {el} s" if not seen_off else f"wartet auf Neustart … {el} s")
    return False, "Zeit abgelaufen" + (" (Gerät war weg, Version unverändert)" if seen_off else "")


def update_device(ip, mode="auto", password="", port=PORT, status=lambda s: None):
    """Ein Gerät aktualisieren. mode: auto (GitHub, dann lokal) | github | local. Liefert dict mit Ergebnis."""
    status("liest Gerät …")
    d = device_details(ip, password)
    if not d["variant"]:
        raise RuntimeError("Variante unbekannt")
    target = FW.latest(d["variant"])
    if not target:
        raise RuntimeError(f"Keine Firmware für {d['variant']} in update.json")
    res = {"ip": ip, "old": d["ver"], "new": d["ver"], "variant": d["variant"], "way": ""}
    if vtuple(d["ver"]) >= vtuple(target):
        res["way"] = "aktuell"
        return res
    slow = d["variant"].split("-", 1)[-1] in ("rfbridge", "plug1m", "sp112", "sp1", "sp112-cse")      # 1 MB: Umweg über den Loader (hermit-/pagurus-)
    wait = 420 if slow else 240
    err = ""
    if mode in ("auto", "github"):
        status(f"{d['ver']} → {target} von GitHub …")
        try:
            try_rpc(ip, "Shelly.CheckForUpdate", password=password, timeout=25, tries=2)
            try_rpc(ip, "Shelly.Update", {"stage": "stable"}, password, timeout=10, tries=2)
            ok, err = wait_new_version(ip, d, target, wait, password, status)
        except Exception as e:
            ok, err = False, str(e)
        if ok:
            res.update(new=target, way="GitHub")
            return res
        if mode == "github":
            raise RuntimeError(err)
        status(f"GitHub ging nicht ({err}) – lokal …")
        if shelly_info(ip, timeout=4) is None:                       # evtl. noch im Neustart
            time.sleep(15)
        d = device_details(ip, password)
        if vtuple(d["ver"]) >= vtuple(target):
            res.update(new=d["ver"], way="GitHub")
            return res
    # Lokaler Spiegel: Update-Adresse kurz auf den PC umbiegen, danach zurück
    FW.file(FW.get_manifest()["files"][d["variant"]]["url"].split("/", 1)[1])     # vorab laden + prüfen
    lf = FW.get_manifest()["files"][d["variant"]].get("loader")
    if lf:
        FW.file(lf.split("/", 1)[1])
    mirror = f"http://{local_ip_for(ip)}:{port}/fw/update.json"
    orig = d["upd_url"] or ""
    status(f"{d['ver']} → {target} über PC ({mirror.split('/')[2]}) …")
    try:
        set_upd_url(ip, d, mirror, password)
        try_rpc(ip, "Shelly.CheckForUpdate", password=password, timeout=25, tries=2)
        try_rpc(ip, "Shelly.Update", {"stage": "stable"}, password, timeout=10, tries=2)
        ok, err2 = wait_new_version(ip, d, target, wait, password, status)
    finally:
        if orig and orig != mirror:
            for _ in range(20):                                      # nach Neustart Adresse zurücksetzen
                try:
                    set_upd_url(ip, d, orig, password)
                    break
                except Exception:
                    time.sleep(4)
            else:
                log(f"{ip}: Update-Adresse konnte nicht zurückgesetzt werden – steht noch auf {mirror}")
    if not ok:
        raise RuntimeError(f"lokal: {err2}" + (f"; GitHub: {err}" if err else ""))
    res.update(new=target, way="PC (lokal)")
    return res


# ======================= Aufträge (Scan / Updates) =======================
class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.devices = {}          # ip -> Zeile
        self.scan = {"running": False, "done": 0, "total": 0, "msg": ""}
        self.updating = False
        self.stop = threading.Event()

    def put(self, ip, **kw):
        with self.lock:
            self.devices.setdefault(ip, {"ip": ip})
            self.devices[ip].update(kw)

    def snapshot(self):
        with self.lock:
            rows = sorted(self.devices.values(), key=lambda r: tuple(int(p) for p in r["ip"].split(".")))
            return {"devices": [dict(r) for r in rows], "scan": dict(self.scan), "updating": self.updating}


S = State()


def run_scan(ranges, password):
    try:
        _run_scan(ranges, password)
    except Exception as e:
        S.scan.update(msg=f"Fehler: {e}")
    finally:
        S.scan["running"] = False


def _run_scan(ranges, password):
    try:
        ips = ps.parse_ranges(ranges.strip() or ", ".join(default_ranges_text()))
    except Exception as e:
        S.scan.update(running=False, msg=f"Netzbereich: {e}")
        return
    S.stop.clear()
    S.scan.update(running=True, done=0, total=len(ips), msg="sucht …")
    auth = ("admin", password) if password else None
    try:
        FW.get_manifest(fresh=True)
    except Exception as e:
        S.scan["msg"] = str(e)

    def prog(done, total, row):
        S.scan.update(done=done, total=total)

    rows = ps.scan(ips, progress=prog, stop=S.stop, auth=auth)
    S.scan["msg"] = "liest Varianten …"
    with S.lock:
        S.devices = {ip: r for ip, r in S.devices.items() if r.get("job") in ("läuft", "wartet")}

    def detail(r):
        ip = r["ip"]
        row = {"ip": ip, "kind": r.get("kind", ""), "name": r.get("name", ""), "model": r.get("model", ""),
               "ver": r.get("fw", ""), "rssi": r.get("rssi"), "variant": "", "latest": "", "status": "",
               "job": "", "pagurus": False}
        if r.get("kind") == "Pagurus OS" or is_pagurus(shelly_info(ip, 4)):
            row["pagurus"], row["kind"] = True, "Pagurus OS"
            try:
                d = device_details(ip, password)
                row.update(ver=d["ver"], variant=d["variant"], name=d["name"] or row["name"])
                row["latest"] = FW.latest(d["variant"]) if d["variant"] else ""
                row["status"] = "aktuell" if row["latest"] and vtuple(d["ver"]) >= vtuple(row["latest"]) else \
                    ("Update da" if row["latest"] else "Variante unbekannt")
            except Exception as e:
                row["status"] = str(e)
        elif r.get("kind") in ("Shelly Gen1", "Tasmota"):
            row["status"] = "Umstieg per WLAN möglich"
        if S.devices.get(ip, {}).get("job") in ("läuft", "wartet"):
            row.pop("job"), row.pop("status"), row.pop("ver")
        row.pop("ip")
        S.put(ip, **row)

    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        list(ex.map(detail, rows))
    n = sum(1 for r in S.devices.values() if r.get("pagurus"))
    S.scan.update(running=False, msg=f"{len(rows)} Geräte, davon {n} Pagurus · Firmware {FW.get_manifest().get('version')} ({FW.source})")


def run_updates(ips, mode, password, parallel, port):
    S.updating = True
    S.stop.clear()
    for ip in ips:
        S.put(ip, job="wartet", status="wartet …")

    def one(ip):
        if S.stop.is_set():
            S.put(ip, job="", status="abgebrochen")
            return
        S.put(ip, job="läuft")
        try:
            r = update_device(ip, mode, password, port, status=lambda s: S.put(ip, status=s))
            txt = "schon aktuell" if r["way"] == "aktuell" else f"{r['old']} → {r['new']} ✓ ({r['way']})"
            S.put(ip, job="ok", ver=r["new"], status=txt)
            log(ip, txt)
        except Exception as e:
            S.put(ip, job="fehler", status=f"Fehler: {e}")
            log(ip, "Fehler:", e)

    try:
        with concurrent.futures.ThreadPoolExecutor(max(1, min(4, parallel))) as ex:
            list(ex.map(one, ips))
    finally:
        S.updating = False


# ======================= Webserver =======================
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "PagurusWerkzeug/" + VERSION
    protocol_version = "HTTP/1.0"         # Geräte lesen mit HTTP/1.0, kein Chunked

    def log_message(self, fmt, *a):
        if self.path.startswith("/fw/"):
            log(self.client_address[0], self.command, self.path.split("?")[0])

    def local(self):
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, p, ctype="application/octet-stream"):
        data = p.read_bytes()
        self.send(200, data, ctype)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            # --- Spiegel für Geräte im LAN
            if u.path == "/fw/update.json":
                return self.send(200, json.dumps(FW.get_manifest(), separators=(",", ":")))
            if u.path.startswith("/fw/bin/"):
                return self.send_file(FW.file(u.path[8:]))
            # --- Oberfläche nur vom eigenen PC
            if not self.local():
                return self.send(403, "nur lokal", "text/plain")
            if u.path in ("/", "/index.html"):
                return self.send_file(WEB / "werkzeug.html", "text/html; charset=utf-8")
            if u.path == "/favicon.ico":
                return self.send_file(WEB / "pagurus.ico", "image/x-icon")
            if u.path == "/esptool.js":
                return self.send_file(WEB / "esptool-js-0.6.1.js", "text/javascript; charset=utf-8")
            if u.path == "/api/info":
                m = FW.get_manifest(fresh=q.get("fresh") == "1")
                return self.send(200, {"werkzeug": VERSION, "fw": m.get("version"), "source": FW.source,
                                       "ranges": ", ".join(default_ranges_text()),
                                       "usb": [{"variant": v, "chip": c, "file": f, "label": l, "mb": mb,
                                                "version": FW.latest(v)} for v, c, f, l, mb in USB_VARIANTS]})
            if u.path == "/api/state":
                return self.send(200, S.snapshot())
            if u.path.startswith("/api/usbfile/"):
                return self.send_file(FW.file(u.path[13:]))
            return self.send(404, "nicht gefunden", "text/plain")
        except FileNotFoundError as e:
            return self.send(404, f"fehlt: {e}", "text/plain")
        except Exception as e:
            return self.send(500, {"error": str(e)})

    def do_POST(self):
        if not self.local():
            return self.send(403, "nur lokal", "text/plain")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            p = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.send(400, {"error": "JSON"})
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/scan":
            if S.scan["running"]:
                return self.send(409, {"error": "Suche läuft schon"})
            threading.Thread(target=run_scan, args=(p.get("ranges", ""), p.get("password", "")), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/update":
            if S.updating:
                return self.send(409, {"error": "Updates laufen schon"})
            ips = [ip for ip in p.get("ips", []) if valid_ip(ip)]
            if not ips:
                return self.send(400, {"error": "keine Geräte gewählt"})
            threading.Thread(target=run_updates, args=(ips, p.get("mode", "auto"), p.get("password", ""),
                                                       int(p.get("parallel", 1)), self.server.server_address[1]), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/stop":
            S.stop.set()
            return self.send(200, {"ok": True})
        if path == "/api/quit":
            threading.Timer(0.5, self.server.shutdown).start()
            return self.send(200, {"ok": True})
        if path == "/api/gen1":
            try:
                launch_gen1_flasher()
                return self.send(200, {"ok": True})
            except Exception as e:
                return self.send(500, {"error": str(e)})
        return self.send(404, {"error": "?"})


def valid_ip(ip):
    try:
        return ipaddress.ip_address(ip).version == 4
    except ValueError:
        return False


def default_ranges_text():
    nets = list(ps.default_ranges())
    if "192.168.3.0/24" not in nets:
        nets.append("192.168.3.0/24")
    return nets


def launch_gen1_flasher():
    """Startet den WLAN-Flasher in eigenem Prozess (EXE: dieselbe Datei mit --gen1)."""
    if getattr(sys, "frozen", False):
        subprocess.Popen([sys.executable, "--gen1"], cwd=str(ROOT))
        return
    py = pathlib.Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    subprocess.Popen([str(pyw if pyw.exists() else py), str(HERE / "pagurus_werkzeug.py"), "--gen1"], cwd=str(ROOT))


def run_gen1():
    """RiffOS Flasher (WLAN-Umstieg) mit frischer ESP8266-Firmware aus GitHub; ohne Internet bin/ daneben."""
    import pagurus_flash as hf
    import pagurus_flash_gui
    try:
        m = FW.get_manifest(fresh=True)
        names = {"pagurus-loader.bin.gz"}
        for v, f in (m.get("files") or {}).items():
            if v.startswith("pagurus-") and "esp32" not in v:         # hermit-* sind nur Weiterleitungen
                names.add(f["url"].split("/", 1)[1])
                if f.get("loader"):
                    names.add(f["loader"].split("/", 1)[1])
        dirs = set()
        for n in sorted(names):
            try:
                dirs.add(FW.file(n).parent)
            except Exception as e:              # einzelne Datei fehlt: der Flasher lädt sie selbst nach
                log("Firmware nicht geladen:", n, e)
        if len(dirs) == 1:
            hf.BIN_DIR = dirs.pop()
    except Exception as e:
        log("Firmware für den WLAN-Flasher nicht geladen, nehme bin/:", e)
    pagurus_flash_gui.main()


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def cli_update(args):
    ips = ps.parse_ranges(args.cli_update)
    log(f"Suche in {len(ips)} Adressen …")
    rows = [r for r in ps.scan(ips, auth=("admin", args.password) if args.password else None)
            if r.get("kind") == "Pagurus OS" or is_pagurus(shelly_info(r["ip"], 4))]
    log(f"{len(rows)} Pagurus-Geräte, Firmware {FW.get_manifest().get('version')} ({FW.source})")
    srv = Server(("0.0.0.0", args.port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    run_updates([r["ip"] for r in rows], "local" if args.local else "auto", args.password, args.parallel, args.port)
    for r in S.snapshot()["devices"]:
        print(f"{r['ip']:16} {r.get('status', '')}")


def main():
    ap = argparse.ArgumentParser(description="Pagurus Werkzeug – USB-Flasher und Netzwerk-Updater")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--cli-update", metavar="NETZ", help="ohne Oberfläche: alle Pagurus-Geräte in NETZ aktualisieren")
    ap.add_argument("--local", action="store_true", help="mit --cli-update: gleich über den PC (lokaler Spiegel)")
    ap.add_argument("--password", default="")
    ap.add_argument("--parallel", type=int, default=1)
    ap.add_argument("--gen1", action="store_true", help="nur den WLAN-Flasher (Umstieg Gen1) öffnen")
    a = ap.parse_args()
    if a.gen1:
        return run_gen1()
    if a.cli_update:
        return cli_update(a)
    try:
        srv = Server(("0.0.0.0", a.port), Handler)
    except OSError:                                   # läuft schon: nur Browser öffnen
        webbrowser.open(f"http://localhost:{a.port}/")
        return
    url = f"http://localhost:{a.port}/"
    log(f"Pagurus Werkzeug {VERSION} läuft: {url}  (Fenster offen lassen, Strg+C beendet)")
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
