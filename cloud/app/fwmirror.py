# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Firmware-Spiegel: Pagurus-Geraete laden Updates per HTTP von der Cloud statt per HTTPS von GitHub.

Warum: HTTPS braucht auf dem ESP8266 rund 27 KB freien Speicher (16-KB-Empfangspuffer fuer TLS, Kontext, Stack).
Geraete mit wenig freiem RAM (Dimmer 2, RF Bridge, D1 mini, Shelly 1 mit vielen Aktionen …) lesen die update.json
dann nur halb („update.json ungültig (IncompleteInput …)“), installieren mit veralteter Pruefsumme oder starten beim
Laden per Watchdog neu. Ueber HTTP im eigenen Netz faellt das weg.

Ablauf je Geraet (wie der lokale Spiegel im Pagurus Werkzeug):
  Update-Adresse kurz auf http://<cloud>/fw/update.json stellen → Shelly.CheckForUpdate → Shelly.Update →
  warten, bis das Geraet mit der neuen Version zurueck ist → urspruengliche Adresse wieder eintragen.
Die Cloud laedt update.json und die Dateien von GitHub, prueft jede Datei gegen ihre SHA-256 aus update.json und
liefert nur gepruefte Dateien aus (Zwischenspeicher data/fw/). Das Geraet prueft die SHA-256 selbst noch einmal.

Adresse der Cloud fuer die Geraete: Einstellung fw_mirror (z. B. http://192.168.4.102:8080, "off" = aus),
sonst Umgebung FW_MIRROR_URL, sonst http://<PUBLIC_BROKER-Adresse>:<WEB_PORT>, sonst die Adresse, unter der die
Oberflaeche gerade (aus dem Heimnetz) aufgerufen wurde. Ohne Adresse: wie bisher direkt von GitHub.
"""
import hashlib
import ipaddress
import json
import os
import re
import threading
import time
import urllib.request

from core import DATA, alert, dev_name, set_setting, setting

BUS = None                                   # bus.BUS, setzt pagurus_cloud beim Start
RAW = "https://raw.githubusercontent.com/riffos-dev/pagurus/main/"
CACHE = DATA / "fw"
SHA_KEYS = (("url", "sha256"), ("loader", "loader_sha256"), ("gz", "gz_sha256"))
_man = {"t": 0.0, "data": None}
_lock = threading.Lock()
_dl_lock = threading.Lock()
_sem = threading.Semaphore(3)                # hoechstens 3 Geraete gleichzeitig
JOBS = {}                                    # dev -> {"running", "msg", "ts", "target"}


# ======================= Spiegel (Dateien) =======================
def manifest(max_age=60):
    """update.json von GitHub (hoechstens max_age Sekunden alt)."""
    with _lock:
        if _man["data"] is None or time.time() - _man["t"] > max_age:
            with urllib.request.urlopen(RAW + f"update.json?t={int(time.time())}", timeout=20) as r:
                _man["data"] = json.loads(r.read())
            _man["t"] = time.time()
        return _man["data"]


def _expected_sha(rel, m):
    for f in (m.get("files") or {}).values():
        for k, sk in SHA_KEYS:
            if f.get(k) == rel and f.get(sk):
                return f[sk].lower()
    return None


def file_path(name):
    """bin/<name> aus dem Zwischenspeicher, vorher bei Bedarf von GitHub laden und gegen update.json pruefen."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name or ""):
        raise FileNotFoundError(name)
    rel = "bin/" + name
    sha = _expected_sha(rel, manifest())
    if not sha:                                  # neues Release? update.json frisch holen
        sha = _expected_sha(rel, manifest(0))
    if not sha:
        raise FileNotFoundError(name)
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f"{sha[:16]}-{name}"
    if p.exists():
        return p
    with _dl_lock:
        if p.exists():
            return p
        with urllib.request.urlopen(RAW + rel + f"?t={int(time.time())}", timeout=60) as r:
            data = r.read()
        got = hashlib.sha256(data).hexdigest()
        if got != sha:                           # GitHub-Cache liefert kurz nach einem Release evtl. noch die alte Datei
            raise RuntimeError(f"{name}: SHA-256 passt (noch) nicht zur update.json")
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        for old in CACHE.glob(f"*-{name}"):      # aeltere Staende derselben Datei aufraeumen
            if old != p:
                old.unlink(missing_ok=True)
    return p


# ======================= Adresse der Cloud =======================
def _private_host(h):
    try:
        return ipaddress.ip_address(h).is_private
    except ValueError:
        return bool(h) and "." not in h and h != "localhost"       # Rechnername im Heimnetz


def base_url(request=None):
    s = str(setting("fw_mirror", "") or os.environ.get("FW_MIRROR_URL", "")).strip()
    if s.lower() in ("off", "aus", "0", "nein"):
        return ""
    if s:
        return s.rstrip("/")
    host = os.environ.get("PUBLIC_BROKER", "").split(":")[0].strip() or \
        str((setting("adopt") or {}).get("broker") or "").split(":")[0].strip()
    if host:
        port = (os.environ.get("WEB_PORT") or os.environ.get("PORT") or "8080").strip()     # PORT: Windows-Paket
        return f"http://{host}:{port}"
    if request is not None and request.url.scheme == "http" and _private_host(request.url.hostname or ""):
        b = f"http://{request.url.netloc}"
        set_setting("fw_mirror_seen", b)         # merken fuer Updates ohne Aufruf aus der Oberflaeche
        return b
    return str(setting("fw_mirror_seen", "") or "")


# ======================= Update ueber den Spiegel =======================
def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v).split("-")[0])[:3])


def _target(variant, m):
    f = (m.get("files") or {}).get(variant) or {}
    return f.get("version") or m.get("version") or ""


def _set(dev, msg, running=True, **kw):
    JOBS.setdefault(dev, {}).update(msg=msg, running=running, ts=time.time(), **kw)
    print(f"Firmware {dev}: {msg}", flush=True)


def _rpc(dev, method, params=None, timeout=10, tries=2):
    err = None
    for i in range(tries):
        try:
            return BUS.rpc(dev, method, params, timeout)
        except Exception as e:
            err = e
            time.sleep(3)
    raise err


def _upd_cfg(dev):
    """(esp32-Stil?, Variante, Update-Adresse). ESP32-Firmware (auch D1 mini) meldet die Variante in GetDeviceInfo."""
    info = _rpc(dev, "Shelly.GetDeviceInfo") or {}
    if info.get("variant"):
        c = _rpc(dev, "Shelly.GetConfig") or {}
        return True, info["variant"], ((c.get("update") or {}).get("url") or ""), info.get("ver", "")
    c = _rpc(dev, "Sys.GetConfig") or {}
    u = c.get("updates") or {}
    return False, u.get("variant", ""), u.get("url", ""), info.get("ver", "")


def _set_url(dev, esp32, url):
    _rpc(dev, "Sys.SetConfig", {"config": {"update" if esp32 else "updates": {"url": url}}})


def _job(dev, base):
    with _sem:
        orig, esp32, moved = "", False, False
        try:
            _set(dev, "liest Gerät …")
            esp32, variant, orig, ver = _upd_cfg(dev)
            if not variant:
                raise RuntimeError("Variante unbekannt")
            m = manifest(0)
            target = _target(variant, m)
            if not target:
                raise RuntimeError(f"keine Firmware für {variant}")
            if _vt(ver) >= _vt(target):
                _set(dev, f"aktuell ({ver})", running=False, ok=True)
                return
            # Datei(en) vorab laden und pruefen – sonst wartet das Geraet auf den ersten Download
            f = m["files"][variant]
            for k in ("url", "loader", "gz"):          # gz: RiffOS 1.35+ laedt gepackt (Rueckweg-Kopie)
                if f.get(k):
                    file_path(f[k].split("/", 1)[1])
            mirror = base + "/fw/update.json"
            _set(dev, f"{ver} → {target} über die Cloud …", target=target)
            if orig != mirror:
                _set_url(dev, esp32, mirror)
                moved = True
            r = _rpc(dev, "Shelly.CheckForUpdate", None, 30, tries=1) or {}
            if not ((r.get("stable") or {}).get("version")):
                raise RuntimeError("Gerät findet im Spiegel kein Update (" + json.dumps(r, ensure_ascii=False)[:120] + ")")
            _rpc(dev, "Shelly.Update", {"stage": "stable"}, 15, tries=1)     # nicht doppelt anstossen
            slow = variant.split("-", 1)[-1] in ("rfbridge", "plug1m", "sp112")    # 1 MB: Umweg ueber den Loader
            t_end = time.time() + (480 if slow else 300)
            seen_off, now_ver = False, ver
            while time.time() < t_end:
                time.sleep(10)
                try:
                    now_ver = (BUS.rpc(dev, "Shelly.GetDeviceInfo", None, 5) or {}).get("ver", now_ver)
                except Exception:
                    seen_off = True
                    _set(dev, f"{ver} → {target}: Neustart …")
                    continue
                if _vt(now_ver) >= _vt(target):
                    break
                if not seen_off:
                    e = _last_error(dev, esp32)
                    if e and e not in ("Keine neuere Version",):
                        raise RuntimeError(e)
            if _vt(now_ver) < _vt(target):
                raise RuntimeError("Zeit abgelaufen" + (", Gerät war weg, Version unverändert" if seen_off else ""))
            _set(dev, f"{ver} → {now_ver} über die Cloud", running=False, ok=True)
        except Exception as e:
            _set(dev, f"Fehler: {e}", running=False, ok=False)
            alert(dev, "update", f"{dev_name(dev)}: Firmware-Update fehlgeschlagen – {e}", push=False)
        finally:
            if moved and orig:
                for _ in range(30):                  # nach dem Neustart urspruengliche Adresse zuruecksetzen
                    try:
                        _set_url(dev, esp32, orig)
                        break
                    except Exception:
                        time.sleep(5)
                else:
                    alert(dev, "update", f"{dev_name(dev)}: Update-Adresse steht noch auf dem Cloud-Spiegel", push=False)


def _last_error(dev, esp32):
    try:
        if esp32:
            return ""                                # ESP32-Firmware meldet den Fehler nicht in der Konfiguration
        return ((BUS.rpc(dev, "Sys.GetConfig", None, 5) or {}).get("updates") or {}).get("last_error", "")
    except Exception:
        return ""


def start(dev, base):
    j = JOBS.get(dev)
    if j and j.get("running") and time.time() - j.get("ts", 0) < 900:
        return "läuft bereits"
    _set(dev, "wartet …")
    threading.Thread(target=_job, args=(dev, base), daemon=True, name=f"fw-{dev}").start()
    return "gestartet"


def job(dev):
    j = JOBS.get(dev)
    if not j or time.time() - j.get("ts", 0) > 6 * 3600:
        return None
    return {"running": bool(j.get("running")), "msg": j.get("msg", ""), "ok": j.get("ok")}
