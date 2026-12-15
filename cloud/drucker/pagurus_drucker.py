# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus Druckdienst (Plugin Drucker der Pagurus Cloud): CUPS als Warteschlange vor den Netzwerkdruckern.

Die Geraete drucken an diesen Dienst (IPP/AirPrint, Port 631), er haelt die Auftraege fest, bis der Drucker wach und
erreichbar ist, und schickt sie dann per IPP weiter. Faellt der Drucker aus, wird wiederholt statt abgebrochen.

Abstimmung mit der Cloud nur ueber Dateien in /data (= data/drucker der Cloud):
  config.json   von der Cloud: Drucker (Name, Adresse, Standardwerte), Freigabe
  cmd/*.json    Auftraege der Cloud (abbrechen, neu drucken, Testseite, Datei drucken, Adresse pruefen …)
  inbox/        Dateien, die aus der Cloud gedruckt werden sollen
  state.json    von hier: Warteschlangen, Auftraege, Zustand der Drucker (Toner, Papierstau …), Ergebnisse
Ohne Fremdbibliotheken: IPP spricht dieses Programm selbst, Verwaltung ueber lpadmin/lp/cancel von CUPS.
"""
import http.client
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

VER = "1.0.1"
DATA = Path(os.environ.get("DATA_DIR", "/data"))
CFG_F = DATA / "config.json"
STATE_F = DATA / "state.json"
CMD_D = DATA / "cmd"
INBOX = DATA / "inbox"
APPLIED_F = DATA / "applied.json"
PORT = int(os.environ.get("DRUCKER_PORT", "631") or 631)
MDNS = os.environ.get("DRUCKER_MDNS", "1").strip().lower() not in ("0", "false", "no", "off", "aus", "nein")
CUPS = ("127.0.0.1", PORT)
QRE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
PATHS = ["/ipp/print", "/ipp", "/ipp/printer", "/"]
LOG = []
STATE = {"ver": VER, "started": time.time(), "printers": {}, "jobs": [], "results": {}, "probe": {}, "log": LOG}
_lock = threading.RLock()


def log(msg):
    print(msg, flush=True)
    with _lock:
        LOG.append({"ts": round(time.time()), "msg": msg})
        del LOG[:-120]


# ======================= IPP =======================
OP = {"print-job": 0x0002, "get-job-attributes": 0x0009, "get-jobs": 0x000A, "get-printer-attributes": 0x000B,
      "cups-get-printers": 0x4002}
T_INT, T_BOOL, T_ENUM = 0x21, 0x22, 0x23
T_TEXT, T_NAME, T_KEY, T_URI, T_CHARSET, T_LANG, T_MIME = 0x41, 0x42, 0x44, 0x45, 0x47, 0x48, 0x49


def _attr(tag, name, values):
    if not isinstance(values, (list, tuple)):
        values = [values]
    out = b""
    for i, v in enumerate(values):
        if tag in (T_INT, T_ENUM):
            raw = struct.pack(">i", int(v))
        elif tag == T_BOOL:
            raw = b"\x01" if v else b"\x00"
        else:
            raw = str(v).encode("utf-8")
        n = name.encode() if i == 0 else b""
        out += struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(raw)) + raw
    return out


def ipp_request(op, uri, attrs=(), rid=1):
    b = struct.pack(">BBHI", 1, 1, OP[op], rid) + b"\x01"
    b += _attr(T_CHARSET, "attributes-charset", "utf-8") + _attr(T_LANG, "attributes-natural-language", "de")
    b += _attr(T_URI, "printer-uri", uri)
    for tag, name, val in attrs:
        b += _attr(tag, name, val)
    return b + b"\x03"


def _val(tag, raw):
    if tag in (T_INT, T_ENUM) and len(raw) == 4:
        return struct.unpack(">i", raw)[0]
    if tag == T_BOOL and len(raw) == 1:
        return raw != b"\x00"
    if tag == 0x31 and len(raw) >= 8:                # dateTime -> Text
        y, mo, d, h, mi, s = struct.unpack(">HBBBBB", raw[:7])
        return f"{y:04d}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}:{s:02d}"
    if tag in (0x35, 0x36) and len(raw) >= 4:        # text/nameWithLanguage
        ll = struct.unpack(">H", raw[:2])[0]
        tl = struct.unpack(">H", raw[2 + ll:4 + ll])[0]
        return raw[4 + ll:4 + ll + tl].decode("utf-8", "replace")
    if tag in (0x10, 0x12, 0x13):                    # unsupported/unknown/no-value
        return None
    if tag >= 0x40 or tag == 0x30:
        return raw.decode("utf-8", "replace")
    return raw.hex()


def ipp_parse(data):
    """-> (status, [(gruppe, {name: [werte]})]). Sammlungen (collections) werden uebersprungen."""
    if len(data) < 9:
        raise ValueError("IPP-Antwort zu kurz")
    status = struct.unpack(">H", data[2:4])[0]
    i, groups, cur, name, depth = 8, [], None, None, 0
    n = len(data)
    while i < n:
        tag = data[i]
        i += 1
        if tag == 0x03:
            break
        if tag < 0x10:
            cur = {}
            groups.append((tag, cur))
            continue
        nl = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        nm = data[i:i + nl].decode("utf-8", "replace")
        i += nl
        vl = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        raw = data[i:i + vl]
        i += vl
        if tag == 0x34:                               # begCollection
            if depth == 0 and nm and cur is not None:
                name = nm
                cur.setdefault(name, [])
            depth += 1
            continue
        if tag == 0x37:                               # endCollection
            depth = max(0, depth - 1)
            continue
        if depth:
            continue
        if cur is None:
            continue
        if nm:
            name = nm
            cur.setdefault(name, []).append(_val(tag, raw))
        elif name:
            cur.setdefault(name, []).append(_val(tag, raw))
    return status, groups


def ipp_post(host, port, path, body, timeout=6):
    c = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        c.request("POST", path, body, {"Content-Type": "application/ipp"})
        r = c.getresponse()
        data = r.read()
        if r.status != 200:
            raise OSError(f"HTTP {r.status}")
        return ipp_parse(data)
    finally:
        c.close()


def _one(d, k, default=None):
    v = d.get(k)
    return v[0] if v else default


def _host_port(host):
    """'10.0.0.5', '10.0.0.5:631', 'drucker.pagu', '[fe80::1]:631' -> (host, port)"""
    h = (host or "").strip()
    m = re.match(r"^\[([0-9A-Fa-f:.]+)\](?::(\d+))?$", h)
    if m:
        return m.group(1), int(m.group(2) or 631)
    if h.count(":") == 1:
        a, b = h.split(":")
        return a, int(b or 631)
    return h, 631


# ======================= Drucker direkt abfragen =======================
DEV_ATTRS = ["printer-state", "printer-state-reasons", "printer-state-message", "printer-make-and-model",
             "printer-uuid", "printer-firmware-string-version", "printer-info", "printer-location", "printer-name",
             "marker-names", "marker-levels", "marker-types", "marker-colors", "marker-low-levels",
             "marker-high-levels", "printer-alert-description", "printer-up-time", "printer-more-info",
             "printer-device-id", "media-ready", "sides-supported", "printer-impressions-completed",
             "printer-supply-description", "printer-dns-sd-name", "document-format-supported"]
_paths = {}


def dev_query(host, timeout=5, path=None):
    """Zustand direkt vom Drucker (IPP Get-Printer-Attributes). -> dict mit ok/err. path: fester Pfad (aus uri)"""
    h, p = _host_port(host)
    if not h:
        return {"ok": False, "err": "keine Adresse"}
    try:
        ip = socket.getaddrinfo(h, p, proto=socket.IPPROTO_TCP)[0][4][0]
    except OSError as e:
        return {"ok": False, "err": f"Name {h} nicht auflösbar ({e.strerror or e})"}
    tried, last = [], ""
    order = [path] if path else [_paths[host]] if host in _paths else []
    order += [x for x in PATHS if x not in order and not path]
    for path in order:
        uri = f"ipp://{h}:{p}{path}" if ":" not in h else f"ipp://[{h}]:{p}{path}"
        try:
            st, groups = ipp_post(ip, p, path, ipp_request("get-printer-attributes", uri, [
                (T_KEY, "requested-attributes", DEV_ATTRS)]), timeout)
        except (OSError, ValueError, struct.error) as e:
            last = str(e) or type(e).__name__
            if isinstance(e, (ConnectionRefusedError, socket.timeout, TimeoutError)) or "timed out" in last:
                break                                       # Port zu/keine Antwort: andere Pfade sinnlos
            tried.append(path)
            continue
        if st >= 0x0400:
            last = f"IPP-Status 0x{st:04x}"
            tried.append(path)
            continue
        attrs = {}
        for g, d in groups:
            if g == 0x04:
                attrs.update(d)
        if not attrs:
            last = "keine Druckerdaten"
            continue
        _paths[host] = path
        return _dev_view(attrs, ip, p, path)
    if "refused" in last.lower():
        last = f"Port {p} geschlossen (kein IPP)"
    elif "timed out" in last or "timeout" in last.lower():
        last = "keine Antwort (aus, Tiefschlaf oder nicht erreichbar)"
    elif "No route" in last or "unreachable" in last.lower():
        last = "Netz nicht erreichbar (Route?)"
    return {"ok": False, "err": last or "keine Antwort", "ip": ip}


def _mac_from_uuid(u):
    m = re.search(r"([0-9a-f]{8})-([0-9a-f]{4})-([0-9a-f]{4})-([0-9a-f]{4})-([0-9a-f]{12})", (u or "").lower())
    if not m or not m.group(3).startswith("1"):           # nur zeitbasierte UUID (Version 1) enthaelt die MAC
        return ""
    node = m.group(5)
    if int(node[:2], 16) & 1 or node in ("000000000000", "ffffffffffff"):
        return ""
    return ":".join(node[i:i + 2] for i in range(0, 12, 2))


STATES = {3: "idle", 4: "processing", 5: "stopped"}


def _dev_view(a, ip, port, path):
    names = a.get("marker-names") or []
    levels = a.get("marker-levels") or []
    types = a.get("marker-types") or []
    colors = a.get("marker-colors") or []
    lows = a.get("marker-low-levels") or []
    markers = []
    for i, nm in enumerate(names):
        markers.append({"name": nm, "level": levels[i] if i < len(levels) else None,
                        "type": types[i] if i < len(types) else "", "color": colors[i] if i < len(colors) else "",
                        "low": lows[i] if i < len(lows) else None})
    uuid = _one(a, "printer-uuid", "") or ""
    return {"ok": True, "ts": time.time(), "ip": ip, "port": port, "path": path,
            "state": STATES.get(_one(a, "printer-state"), "unknown"),
            "reasons": [r for r in (a.get("printer-state-reasons") or []) if r and r != "none"],
            "message": _one(a, "printer-state-message", "") or "",
            "model": _one(a, "printer-make-and-model", "") or "", "uuid": uuid, "mac": _mac_from_uuid(uuid),
            "firmware": " ".join(x for x in (a.get("printer-firmware-string-version") or []) if x),
            "info": _one(a, "printer-info", "") or "", "location": _one(a, "printer-location", "") or "",
            "dnssd": _one(a, "printer-dns-sd-name", "") or "", "web": _one(a, "printer-more-info", "") or "",
            "markers": markers, "media_ready": [m for m in (a.get("media-ready") or []) if m],
            "duplex": any(str(s).startswith("two-sided") for s in (a.get("sides-supported") or [])),
            "pages": _one(a, "printer-impressions-completed"), "uptime": _one(a, "printer-up-time"),
            "alerts": [x for x in (a.get("printer-alert-description") or []) if x][:8],
            "formats": [x for x in (a.get("document-format-supported") or []) if x][:20]}


# ======================= CUPS =======================
def run(args, timeout=60):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout + r.stderr).strip()
        return r.returncode == 0, out
    except subprocess.TimeoutExpired:
        return False, f"{args[0]}: Zeitüberschreitung"
    except OSError as e:
        return False, f"{args[0]}: {e}"


JOB_ATTRS = ["job-id", "job-name", "job-originating-user-name", "job-originating-host-name", "job-state",
             "job-state-reasons", "job-state-message", "job-printer-uri", "time-at-creation", "time-at-processing",
             "time-at-completed", "job-k-octets", "job-media-sheets-completed", "job-impressions-completed",
             "job-printer-state-message", "number-of-documents", "job-hold-until"]
JSTATE = {3: "pending", 4: "held", 5: "processing", 6: "stopped", 7: "canceled", 8: "aborted", 9: "completed"}


def cups_printers():
    st, groups = ipp_post(*CUPS, "/", ipp_request("cups-get-printers", f"ipp://localhost:{PORT}/", [
        (T_KEY, "requested-attributes", ["printer-name", "printer-state", "printer-state-reasons",
                                         "printer-state-message", "printer-is-accepting-jobs", "device-uri",
                                         "printer-make-and-model", "queued-job-count", "printer-is-shared",
                                         "printer-info", "printer-location", "marker-names", "marker-levels",
                                         "printer-uri-supported"])]), 5)
    out = {}
    for g, d in groups:
        if g == 0x04 and d.get("printer-name"):
            out[_one(d, "printer-name")] = {
                "state": STATES.get(_one(d, "printer-state"), "unknown"),
                "reasons": [r for r in (d.get("printer-state-reasons") or []) if r and r != "none"],
                "message": _one(d, "printer-state-message", "") or "",
                "accepting": bool(_one(d, "printer-is-accepting-jobs", True)),
                "uri": _one(d, "device-uri", "") or "", "driver": _one(d, "printer-make-and-model", "") or "",
                "queued": _one(d, "queued-job-count", 0) or 0, "shared": bool(_one(d, "printer-is-shared", False)),
                "info": _one(d, "printer-info", "") or ""}
    return out


def cups_jobs(which):
    st, groups = ipp_post(*CUPS, "/", ipp_request("get-jobs", f"ipp://localhost:{PORT}/", [
        (T_KEY, "which-jobs", which), (T_BOOL, "my-jobs", False), (T_KEY, "requested-attributes", JOB_ATTRS)]), 5)
    jobs = []
    for g, d in groups:
        if g != 0x02 or not d.get("job-id"):
            continue
        puri = _one(d, "job-printer-uri", "") or ""
        jobs.append({"id": _one(d, "job-id"), "printer": puri.rsplit("/", 1)[-1],
                     "title": _one(d, "job-name", "") or "", "user": _one(d, "job-originating-user-name", "") or "",
                     "host": _one(d, "job-originating-host-name", "") or "",
                     "state": JSTATE.get(_one(d, "job-state"), "unknown"),
                     "reasons": [r for r in (d.get("job-state-reasons") or []) if r and r != "none"],
                     "message": _one(d, "job-printer-state-message", "") or _one(d, "job-state-message", "") or "",
                     "created": _one(d, "time-at-creation"), "started": _one(d, "time-at-processing"),
                     "done": _one(d, "time-at-completed"), "kb": _one(d, "job-k-octets"),
                     "pages": _one(d, "job-impressions-completed") or _one(d, "job-media-sheets-completed"),
                     "hold": _one(d, "job-hold-until", "") or ""})
    return jobs


CUPSD_CONF = """# von pagurus_drucker.py erzeugt – Aenderungen gehen beim Neustart verloren
LogLevel warn
MaxLogSize 1m
Listen 0.0.0.0:{port}
Listen [::]:{port}
Listen /run/cups/cups.sock
ServerAlias *
Browsing {browse}
BrowseLocalProtocols {proto}
DefaultShared Yes
DefaultAuthType Basic
WebInterface Yes
MaxJobs 300
PreserveJobHistory 30d
PreserveJobFiles 1d
MaxJobTime 0
ErrorPolicy retry-job
JobRetryInterval 30
JobRetryLimit 2880
<Location />
  Order allow,deny
  Allow all
</Location>
<Location /admin>
  Order allow,deny
  Allow from 127.0.0.1
  Allow from ::1
</Location>
<Location /admin/conf>
  AuthType Default
  Require user @SYSTEM
  Order allow,deny
  Allow from 127.0.0.1
</Location>
<Policy default>
  JobPrivateAccess all
  JobPrivateValues none
  SubscriptionPrivateAccess default
  SubscriptionPrivateValues default
  <Limit Create-Job Print-Job Print-URI Validate-Job>
    Order deny,allow
  </Limit>
  <Limit Send-Document Send-URI Hold-Job Release-Job Restart-Job Purge-Jobs Set-Job-Attributes Create-Job-Subscription Renew-Subscription Cancel-Subscription Get-Notifications Reprocess-Job Cancel-Current-Job Suspend-Current-Job Resume-Job Cancel-My-Jobs Close-Job CUPS-Move-Job CUPS-Get-Document>
    Order deny,allow
  </Limit>
  <Limit CUPS-Add-Modify-Printer CUPS-Delete-Printer CUPS-Add-Modify-Class CUPS-Delete-Class CUPS-Set-Default CUPS-Get-Devices Pause-Printer Resume-Printer Enable-Printer Disable-Printer Pause-Printer-After-Current-Job Hold-New-Jobs Release-Held-New-Jobs Deactivate-Printer Activate-Printer Restart-Printer Shutdown-Printer Startup-Printer Promote-Job Schedule-Job-After Cancel-Jobs CUPS-Accept-Jobs CUPS-Reject-Jobs Cancel-Job CUPS-Authenticate-Job>
    Order deny,allow
    Deny all
    Allow from 127.0.0.1
    Allow from ::1
  </Limit>
  <Limit All>
    Order deny,allow
  </Limit>
</Policy>
"""

_cupsd = {"p": None, "starts": 0}


def cupsd_up():
    p = _cupsd["p"]
    if p and p.poll() is None:
        return
    if p:
        log(f"CUPS beendet (Code {p.returncode}) – starte neu")
    Path("/etc/cups/cupsd.conf").write_text(CUPSD_CONF.format(
        port=PORT, browse="Yes" if MDNS else "No", proto="dnssd" if MDNS else "none"))
    for d in ("/run/cups", "/var/spool/cups/tmp", "/var/cache/cups"):
        Path(d).mkdir(parents=True, exist_ok=True)
    _cupsd["p"] = subprocess.Popen(["cupsd", "-f"])
    _cupsd["starts"] += 1
    for _ in range(40):
        time.sleep(0.25)
        try:
            cups_printers()
            return
        except OSError:
            continue


# ======================= Einrichten nach config.json =======================
def cfg():
    try:
        c = json.loads(CFG_F.read_text())
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def _applied():
    try:
        return json.loads(APPLIED_F.read_text())
    except (OSError, ValueError):
        return {}


def _save_applied(a):
    tmp = APPLIED_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(a))
    tmp.replace(APPLIED_F)


def dev_uri(p, dev):
    if p.get("uri"):
        return p["uri"]
    h, port = _host_port(p.get("host", ""))
    path = (dev or {}).get("path") or _paths.get(p.get("host", "")) or "/ipp/print"
    hh = f"[{h}]" if ":" in h else h
    return f"ipp://{hh}:{port}{path}" if port != 631 else f"ipp://{hh}{path}"


GENERIC = ["drv:///sample.drv/generpcl.ppd", "drv:///cupsfilters.drv/pwgrast.ppd"]


def _create(q, uri, reachable):
    if reachable:
        ok, out = run(["lpadmin", "-p", q, "-v", uri, "-m", "everywhere"], 90)
        if ok:
            return "everywhere", ""
        why = out
    else:
        why = "Drucker nicht erreichbar"
    for m in GENERIC:
        ok, out = run(["lpadmin", "-p", q, "-v", uri, "-m", m], 30)
        if ok:
            return "generic", why
    ok, out = run(["lpadmin", "-p", q, "-v", uri, "-m", "raw"], 30)
    return ("raw" if ok else ""), (out or why)


def reconcile(c, queues, devs):
    """Warteschlangen in CUPS so einrichten, wie die Cloud es will. Laeuft nur bei Aenderungen."""
    want = {p["id"]: p for p in (c.get("printers") or []) if QRE.match(str(p.get("id", "")))}
    ap = _applied()
    changed = False
    shared = bool(c.get("share", True))
    for q in list(queues):
        if q not in want:
            ok, out = run(["lpadmin", "-x", q])
            log(f"Warteschlange {q} entfernt" if ok else f"Entfernen {q}: {out}")
            ap.pop(q, None)
            changed = True
    for q, p in want.items():
        dev = devs.get(q) or {}
        uri = dev_uri(p, dev)
        a = ap.get(q) or {}
        if q not in queues:
            if not p.get("host") and not p.get("uri"):
                continue
            drv, why = _create(q, uri, dev.get("ok"))
            if not drv:
                log(f"Warteschlange {q} anlegen fehlgeschlagen: {why}")
                continue
            log(f"Warteschlange {q} angelegt ({uri}, Treiber {drv})" + (f" – {why}" if drv != "everywhere" else ""))
            a = {"driver": drv, "uri": uri}
            changed = True
        elif a.get("uri") != uri or queues[q]["uri"] != uri:
            ok, out = run(["lpadmin", "-p", q, "-v", uri])
            log(f"{q}: Adresse jetzt {uri}" if ok else f"{q}: Adresse ändern fehlgeschlagen: {out}")
            if ok:
                a["uri"] = uri
                changed = True
        # Ersatztreiber durch den richtigen ersetzen, sobald der Drucker antwortet (nicht mitten im Druck)
        if a.get("driver") in ("generic", "raw", None) and dev.get("ok") and q in queues and not queues[q]["queued"] \
                and time.time() - a.get("drv_try", 0) > 600:
            a["drv_try"] = time.time()
            ok, out = run(["lpadmin", "-p", q, "-v", uri, "-m", "everywhere"], 90)
            if ok:
                a["driver"] = "everywhere"
                a["opts"] = ""                                # Standardwerte neu setzen
                log(f"{q}: Treiber vom Drucker geholt (IPP Everywhere)")
            else:
                log(f"{q}: IPP Everywhere geht nicht ({out[:120]}) – bleibt beim Ersatztreiber")
            changed = True
        opts = {"name": p.get("name") or q, "loc": p.get("location") or "", "shared": shared and p.get("shared", True),
                "sides": p.get("sides") or "", "media": p.get("media") or "iso_a4_210x297mm", "v": 2}
        sig = json.dumps(opts, sort_keys=True)
        if a.get("opts") != sig:
            args = ["lpadmin", "-p", q, "-D", opts["name"], "-L", opts["loc"],
                    "-o", "printer-error-policy=retry-job", "-o", "printer-op-policy=default",
                    "-o", f"media-default={opts['media']}"]
            if opts["sides"]:
                args += ["-o", f"sides-default={opts['sides']}"]
            ok, out = run(args)
            if opts["shared"]:                           # Freigabe kurz aus/an: mDNS kuendigt den neuen Namen an
                run(["lpadmin", "-p", q, "-o", "printer-is-shared=false"])
            ok2, out2 = run(["lpadmin", "-p", q, "-o", f"printer-is-shared={'true' if opts['shared'] else 'false'}"])
            if not ok2:                                  # z. B. Ziel ist selbst eine CUPS-Warteschlange
                log(f"{q}: Freigabe: {out2}")
            if ok:
                a["opts"] = sig
                changed = True
            else:
                log(f"{q}: Einstellungen: {out}")
        paused = bool(p.get("paused"))
        qs = queues.get(q) or {}
        if paused:
            if a.get("paused") is not True or (qs and qs.get("state") != "stopped"):
                run(["cupsdisable", "-r", "angehalten in der Pagurus Cloud", q])
                if a.get("paused") is not True:
                    log(f"{q}: angehalten")
                a["paused"] = True
                changed = True
        elif a.get("paused") is not False or qs.get("state") == "stopped" or not qs.get("accepting", True):
            if qs.get("state") == "stopped" and a.get("paused") is False:
                log(f"{q}: war gestoppt ({qs.get('message') or ', '.join(qs.get('reasons') or [])}) – wieder an")
            run(["cupsenable", q])
            run(["cupsaccept", q])
            a["paused"] = False
            changed = True
        ap[q] = a
    dflt = c.get("default") if c.get("default") in want else (next(iter(want)) if want else "")
    if dflt and ap.get("_default") != dflt:
        ok, _ = run(["lpadmin", "-d", dflt])
        if ok:
            ap["_default"] = dflt
            changed = True
    if changed:
        _save_applied(ap)
    return ap


# ======================= Auftraege der Cloud =======================
SAFE_FILE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


def do_cmd(c, d):
    act = d.get("act")
    q = str(d.get("printer") or "")
    job = d.get("job")
    if q and not QRE.match(q):
        return False, "Drucker unbekannt"
    if job is not None:
        job = str(int(job))
    if act == "cancel" and job:
        return run(["cancel", job])
    if act == "cancel_all" and q:
        return run(["cancel", "-a", q])
    if act == "restart" and job:
        return run(["lp", "-i", job, "-H", "restart"])
    if act == "hold" and job:
        return run(["lp", "-i", job, "-H", "hold"])
    if act == "release" and job:
        return run(["lp", "-i", job, "-H", "resume"])
    if act == "top" and job:
        return run(["lp", "-i", job, "-q", "100"])
    if act == "test" and q:
        f = next((x for x in ("/usr/share/cups/data/testprint", "/usr/share/cups/data/default-testpage.pdf")
                  if Path(x).exists()), None)
        if not f:
            return False, "keine Testseite im Dienst"
        ok, out = run(["lp", "-d", q, "-t", "Testseite Pagurus Cloud", f])
        return ok, out
    if act == "print" and q:
        fn = str(d.get("file") or "")
        if not SAFE_FILE.match(fn) or not (INBOX / fn).is_file():
            return False, "Datei fehlt"
        args = ["lp", "-d", q, "-t", str(d.get("title") or fn)[:120], "-n", str(max(1, min(99, int(d.get("copies") or 1))))]
        if d.get("sides") in ("one-sided", "two-sided-long-edge", "two-sided-short-edge"):
            args += ["-o", f"sides={d['sides']}"]
        if re.match(r"^[0-9,\- ]{1,60}$", str(d.get("pages") or "")):
            args += ["-o", f"page-ranges={d['pages'].replace(' ', '')}"]
        if d.get("user") and re.match(r"^[A-Za-z0-9_.@ -]{1,40}$", str(d["user"])):
            args += ["-U", d["user"]]
        try:
            ok, out = run(args + [str(INBOX / fn)])
        finally:
            try:
                (INBOX / fn).unlink()
            except OSError:
                pass
        return ok, out
    if act == "probe":
        h = str(d.get("host") or "").strip()
        m = re.match(r"^ipps?://([^/]+)(/.*)?$", h)
        r = dev_query(m.group(1), 6, m.group(2) or "/") if m else dev_query(h, 6)
        with _lock:
            STATE["probe"] = {"host": d.get("host"), "ts": time.time(), **r}
        return r.get("ok"), r.get("err") or r.get("model", "")
    if act in ("refresh", "reconcile"):
        _wake.set()
        return True, ""
    if act == "reset_queue" and q:                 # Warteschlange neu anlegen (Treiber neu vom Drucker)
        run(["lpadmin", "-x", q])
        ap = _applied()
        ap.pop(q, None)
        _save_applied(ap)
        _wake.set()
        return True, "wird neu angelegt"
    return False, f"unbekannter Auftrag {act}"


def commands(c):
    if not CMD_D.is_dir():
        return
    for f in sorted(CMD_D.glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            d = {}
        try:
            f.unlink()
        except OSError:
            pass
        cid = re.sub(r"[^A-Za-z0-9_-]", "", str(d.get("id") or f.stem))[:40]
        try:
            ok, out = do_cmd(c, d)
        except Exception as e:                      # noqa: BLE001 – ein kaputter Auftrag darf den Dienst nicht stoppen
            ok, out = False, str(e)
        out = re.sub(r"\s+", " ", out or "").strip()[:300]
        if d.get("act") not in ("refresh", "probe"):
            log(f"Auftrag {d.get('act')} {d.get('printer') or ''} {d.get('job') or ''}: {'ok' if ok else out}".strip())
        with _lock:
            STATE["results"][cid] = {"ok": bool(ok), "msg": out, "ts": time.time(), "act": d.get("act")}
            for k in sorted(STATE["results"], key=lambda k: STATE["results"][k]["ts"])[:-30]:
                STATE["results"].pop(k, None)
        _wake.set()


# ======================= Hauptschleife =======================
_wake = threading.Event()


def write_state():
    with _lock:
        STATE["ts"] = time.time()
        txt = json.dumps(STATE, default=str)
    tmp = STATE_F.with_suffix(".tmp")
    tmp.write_text(txt)
    tmp.replace(STATE_F)


def local_addrs():
    out = []
    try:
        r = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True, timeout=3)
        for line in r.stdout.splitlines():
            m = re.search(r"^\d+:\s+(\S+)\s+inet\s+([0-9.]+)/", line)
            if m and m.group(1) != "lo" and not m.group(1).startswith(("docker", "br-", "veth")):
                out.append({"iface": m.group(1), "ip": m.group(2)})
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def main():
    for d in (CMD_D, INBOX):
        d.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: (_cupsd["p"] and _cupsd["p"].terminate(), sys.exit(0)))
    log(f"Pagurus Druckdienst {VER} startet (Port {PORT}, AirPrint/mDNS {'an' if MDNS else 'aus'})")
    STATE.update({"port": PORT, "mdns": MDNS, "addrs": local_addrs()})
    devs, dev_t, last_cfg, rec_t = {}, {}, None, 0
    while True:
        cupsd_up()
        c = cfg()
        commands(c)
        try:
            queues = cups_printers()
            cups_ok, cups_err = True, ""
        except (OSError, ValueError) as e:
            queues, cups_ok, cups_err = {}, False, str(e)
        jobs = []
        if cups_ok:
            try:
                jobs = cups_jobs("not-completed")
                done = sorted(cups_jobs("completed"), key=lambda j: j.get("done") or j.get("created") or 0)
                jobs += done[-40:]
            except (OSError, ValueError) as e:
                cups_err = f"Aufträge: {e}"
        active = {j["printer"] for j in jobs if j["state"] in ("pending", "processing", "held")}
        now = time.time()
        printers = c.get("printers") or []
        woke = False                                  # Drucker gerade erreichbar geworden: Treiber/Adresse pruefen
        for p in printers:
            q = p.get("id")
            if not q or not (p.get("host") or p.get("uri")):
                continue
            every = 8 if q in active else 30
            if now - dev_t.get(q, 0) >= every or p.get("host") != (devs.get(q) or {}).get("_host"):
                m = re.match(r"^ipps?://([^/]+)(/.*)?$", p.get("uri") or "")
                r = dev_query(m.group(1), path=m.group(2) or "/") if m else dev_query(p.get("host"))
                r["_host"] = p.get("host")
                woke = woke or bool(r.get("ok") and not (devs.get(q) or {}).get("ok"))
                if r.get("ok") != (devs.get(q) or {}).get("ok") and q in devs:
                    log(f"{q}: Drucker {'wieder erreichbar' if r.get('ok') else 'nicht erreichbar – ' + r.get('err', '')}")
                if r.get("ok"):
                    r["seen"] = now
                else:
                    r["seen"] = (devs.get(q) or {}).get("seen")
                    keep = devs.get(q) or {}
                    for k in ("model", "uuid", "mac", "markers", "firmware", "web"):   # letzte bekannte Werte
                        if keep.get(k) and not r.get(k):
                            r[k] = keep[k]
                devs[q] = r
                dev_t[q] = now
        rev = json.dumps(printers, sort_keys=True) + str(c.get("share")) + str(c.get("default"))
        ap = {}
        if cups_ok:
            try:
                if rev != last_cfg or now - rec_t > 60 or woke:
                    ap = reconcile(c, queues, devs)
                    queues = cups_printers()
                    rec_t = now
                else:
                    ap = _applied()
                last_cfg = rev
            except (OSError, ValueError) as e:
                log(f"Einrichten: {e}")
        out = {}
        for p in printers:
            q = p.get("id")
            out[q] = {"queue": queues.get(q), "dev": {k: v for k, v in (devs.get(q) or {}).items() if not k.startswith("_")},
                      "driver": (ap.get(q) or {}).get("driver") or ("" if q not in queues else "?"),
                      "uri": (queues.get(q) or {}).get("uri", "")}
        with _lock:
            STATE.update({"cups": {"ok": cups_ok, "err": cups_err, "starts": _cupsd["starts"]}, "printers": out,
                          "jobs": jobs, "default": ap.get("_default", ""), "cfg_rev": c.get("rev")})
            if now - STATE.get("addrs_t", 0) > 300:
                STATE["addrs"], STATE["addrs_t"] = local_addrs(), now
        write_state()
        _wake.wait(8 if active else 3)
        _wake.clear()


if __name__ == "__main__":
    main()
