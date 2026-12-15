# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Plugin Drucker: Druckwarteschlange (CUPS) vor den Netzwerkdruckern, Zustand und Meldungen in der Cloud.

Der Dienst pagurus-drucker (docker-compose.drucker.yml, Host-Netz, Port 631) nimmt Auftraege der Geraete an
(IPP/AirPrint) und schickt sie an den Drucker, sobald der erreichbar ist. Diese Seite haelt die Drucker (Setting
drucker), schreibt data/drucker/config.json, liest data/drucker/state.json und gibt Auftraege ueber data/drucker/cmd/.

Adresse: fest (IP oder Name) – oder per MAC aus dem DHCP der Cloud. Kennt die Cloud die MAC (lernt sie aus der UUID des
Druckers), folgt sie dem Drucker nach einem Netzumbau automatisch auf seine neue Adresse.
Meldungen (Art „printer“): Papierstau, Papier/Toner leer, Klappe offen, Drucker nicht erreichbar mit wartenden
Auftraegen, Auftrag haengt oder wurde abgebrochen, Toner/Trommel bald leer (hoechstens einmal pro Woche).
"""
import ipaddress
import json
import os
import re
import threading
import time

from fastapi import APIRouter, HTTPException, Request

import dhcp
from core import DATA, alert, q, set_setting, setting

ENABLED = os.environ.get("DRUCKER", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
DIR = DATA / "drucker"
CFG_F = DIR / "config.json"
STATE_F = DIR / "state.json"
CMD_D = DIR / "cmd"
INBOX = DIR / "inbox"
router = APIRouter()
_lock = threading.RLock()
QID = re.compile(r"^[a-z0-9_-]{1,40}$")
HOST_RE = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.\-]{1,253})(:\d{1,5})?$")
URI_RE = re.compile(r"^ipps?://[A-Za-z0-9.\-\[\]:]{1,260}(/[A-Za-z0-9._~/%\-]*)?$")
SIDES = ("", "one-sided", "two-sided-long-edge", "two-sided-short-edge")
MEDIA = {"iso_a4_210x297mm": "A4", "iso_a5_148x210mm": "A5", "na_letter_8.5x11in": "Letter",
         "na_legal_8.5x14in": "Legal"}
UPLOAD_MAX = 50 * 1024 * 1024
UPLOAD_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".txt", ".ps", ".gif", ".tif", ".tiff", ".bmp", ".pwg", ".urf"}
DEFAULTS = {"printers": [], "share": True, "default": ""}

# printer-state-reasons (RFC 8011/PWG 5100.x) -> (Text, Stufe) – Stufe 2 = Stoerung, 1 = Hinweis
REASONS = {
    "media-jam": ("Papierstau", 2), "media-empty": ("Papier leer", 2), "media-needed": ("Papier einlegen", 2),
    "media-low": ("Papier fast leer", 1), "toner-empty": ("Toner leer", 2), "toner-low": ("Toner fast leer", 1),
    "marker-supply-empty": ("Toner leer", 2), "marker-supply-low": ("Toner fast leer", 1),
    "developer-empty": ("Trommel verbraucht", 2), "developer-low": ("Trommel bald ersetzen", 1),
    "opc-near-eol": ("Trommel bald ersetzen", 1), "opc-life-over": ("Trommel verbraucht", 2),
    "door-open": ("Klappe offen", 2), "cover-open": ("Abdeckung offen", 2), "interlock-open": ("Klappe offen", 2),
    "input-tray-missing": ("Papierfach fehlt", 2), "output-area-full": ("Ablage voll", 2),
    "output-tray-missing": ("Ausgabefach fehlt", 2), "marker-waste-full": ("Resttonerbehälter voll", 2),
    "fuser-over-temp": ("Fixiereinheit zu heiß", 2), "fuser-under-temp": ("Fixiereinheit heizt auf", 1),
    "offline": ("offline", 2), "paused": ("angehalten", 1), "shutdown": ("ausgeschaltet", 2),
    "spool-area-full": ("Speicher voll", 2), "other": ("Störung", 1), "moving-to-paused": ("hält an", 1),
    "connecting-to-device": ("verbindet …", 0), "cups-waiting-for-job-completed": ("druckt …", 0),
    "cups-remote-stopped": ("Drucker meldet Stopp", 1), "cups-missing-filter": ("Treiber/Filter fehlt", 2),
}
JOB_TXT = {"pending": "wartet", "held": "angehalten", "processing": "druckt", "stopped": "gestoppt",
           "canceled": "abgebrochen", "aborted": "fehlgeschlagen", "completed": "gedruckt"}


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Plugin Drucker ist nicht installiert (Einstellungen → Plugins)")


def reason(r):
    """'media-jam-error' -> ('Papierstau', 2)"""
    base = re.sub(r"-(error|warning|report)$", "", str(r or ""))
    if base.startswith("cups-") and base not in REASONS:          # interne Gruende von CUPS: nicht anzeigen
        return base, 0, base
    t, lvl = REASONS.get(base, (base, 1))
    if r.endswith("-report"):
        lvl = 0
    elif r.endswith("-warning") and lvl > 1:
        lvl = 1
    return t, lvl, base


# ======================= Einstellungen =======================
def cfg():
    c = dict(DEFAULTS)
    c.update(setting("drucker", {}) or {})
    c["printers"] = [dict(p) for p in (c.get("printers") or []) if QID.match(str(p.get("id", "")))]
    return c


def save(c):
    with _lock:
        set_setting("drucker", c)
        write_config(c)


def write_config(c=None):
    c = c or cfg()
    keys = ("id", "name", "host", "uri", "location", "sides", "media", "paused", "shared")
    out = {"rev": int(time.time() * 1000), "share": bool(c.get("share", True)), "default": c.get("default") or "",
           "printers": [{k: p.get(k) for k in keys if p.get(k) not in (None, "")} for p in c["printers"]]}
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = CFG_F.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1))
        tmp.replace(CFG_F)
    except OSError as e:
        print("Drucker: config.json:", e, flush=True)


def state():
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def alive(st=None):
    st = st if st is not None else state()
    return bool(st) and time.time() - float(st.get("ts") or 0) < 45


# ======================= Auftraege an den Dienst =======================
def send(d, wait=8.0):
    """Auftrag an den Dienst, auf das Ergebnis warten (bis wait s). -> (ok, Meldung)"""
    if not alive():
        raise HTTPException(409, "Der Druckdienst läuft nicht (Container pagurus-drucker). Unter Einstellungen → "
                                 "Plugins den Zustand prüfen oder in PuTTY im Ordner cloud: "
                                 "docker compose up -d --build drucker")
    cid = f"{int(time.time() * 1000)}{os.getpid() % 1000:03d}{threading.get_ident() % 1000:03d}"
    d = {**d, "id": cid}
    CMD_D.mkdir(parents=True, exist_ok=True)
    tmp = CMD_D / f".{cid}.tmp"
    tmp.write_text(json.dumps(d))
    tmp.replace(CMD_D / f"{cid}.json")
    end = time.time() + wait
    while time.time() < end:
        time.sleep(0.4)
        r = (state().get("results") or {}).get(cid)
        if r:
            return bool(r.get("ok")), r.get("msg") or ""
    return True, "Auftrag übergeben"


# ======================= Adresse per MAC (DHCP der Cloud) =======================
def dhcp_ip(mac):
    """Aktuelle Adresse einer MAC laut DHCP der Cloud (Lease, sonst feste Adresse). -> (ip, Quelle)"""
    if not dhcp.ENABLED:
        return None, ""
    m = dhcp.norm_mac(mac)
    if not m:
        return None, ""
    now = time.time()
    st = dhcp.state()
    best = None
    for k, ls in (st.get("leases") or {}).items():
        if dhcp.rk_split(k)[0] == m and ls.get("state") == "bound" and ls.get("exp", 0) > now and ls.get("ip"):
            if not best or (ls.get("seen") or 0) > (best.get("seen") or 0):
                best = ls
    if best:
        return best["ip"], "DHCP"
    try:
        for r in dhcp._res_rows():
            if dhcp.norm_mac(r["mac"]) == m:
                return r["ip"], "feste Adresse"
    except Exception:
        pass
    return None, ""


def _is_ip(h):
    try:
        ipaddress.ip_address(re.sub(r":\d+$", "", h or "").strip("[]"))
        return True
    except ValueError:
        return False


def _port(h):
    m = re.search(r"(:\d{1,5})$", h or "")
    return m.group(1) if m and h.count(":") == 1 else ""


# ======================= Ueberwachung + Meldungen =======================
_note = {}           # Schluessel -> Zeitpunkt/Wert, damit nichts doppelt gemeldet wird
_svc = {"down_since": 0, "told": False}


def _tell(p, text, push=True, prio=None, key=None, every=None):
    """Meldung (Art printer). key+every: hoechstens einmal je every Sekunden."""
    now = time.time()
    if key:
        if every and now - _note.get(key, 0) < every:
            return
        _note[key] = now
    alert(f"drucker:{p['id']}", "printer", f"{p.get('name') or p['id']}: {text}", push=push, prio=prio,
          title="Drucker")


def check(c=None, st=None):
    c, st = c or cfg(), st if st is not None else state()
    now = time.time()
    if not c["printers"]:
        return
    # Dienst selbst
    if not alive(st):
        if not _svc["down_since"]:
            _svc["down_since"] = now
        if now - _svc["down_since"] > 300 and not _svc["told"]:
            _svc["told"] = True
            alert("drucker", "printer", "Druckdienst (pagurus-drucker) läuft nicht – es wird nicht gedruckt",
                  title="Drucker", prio=4)
        return
    if _svc["told"]:
        alert("drucker", "printer", "Druckdienst läuft wieder", push=False, title="Drucker")
    _svc.update(down_since=0, told=False)
    jobs = st.get("jobs") or []
    changed = False
    for p in c["printers"]:
        ps = (st.get("printers") or {}).get(p["id"]) or {}
        dev, qu = ps.get("dev") or {}, ps.get("queue") or {}
        waiting = [j for j in jobs if j.get("printer") == p["id"] and j.get("state") in ("pending", "processing")]
        pid = p["id"]
        # MAC lernen (aus der UUID des Druckers) – Grundlage fuer „Adresse folgt per DHCP“
        if dev.get("mac") and not p.get("mac"):
            p["mac"] = dev["mac"].lower()
            changed = True
        # Adresse folgt der MAC (nur bei IP-Adresse, nicht bei Namen)
        if p.get("follow", True) and p.get("mac") and p.get("host") and _is_ip(p["host"]) and not p.get("uri"):
            ip, src = dhcp_ip(p["mac"])
            cur = re.sub(r":\d+$", "", p["host"]).strip("[]")
            if ip and ip != cur and (not dev.get("ok") or now - float(dev.get("seen") or 0) > 120):
                old = p["host"]
                p["host"] = ip + _port(p["host"])
                changed = True
                _tell(p, f"neue Adresse {p['host']} (vorher {old}, laut {src})", push=False)
        # Stoerungen am Drucker (steigende Flanke)
        lv = {}
        for r in (dev.get("reasons") or []) if dev.get("ok") else []:
            t, lvl, base = reason(r)
            if lvl:
                lv[base] = (t, lvl)
        prev = _note.get(f"{pid}:reasons") or {}
        for base, (t, lvl) in lv.items():
            if base in prev:
                continue
            if lvl >= 2:
                _tell(p, t + (f" – {len(waiting)} Auftrag/Aufträge warten" if waiting else ""), prio=4)
            elif base in ("toner-low", "marker-supply-low", "developer-low", "opc-near-eol", "media-low"):
                _tell(p, t, prio=3, key=f"{pid}:low:{base}", every=7 * 86400)
        for base, (t, lvl) in prev.items():
            if base not in lv and lvl >= 2 and dev.get("ok"):
                _tell(p, f"{t} behoben", push=False)
        _note[f"{pid}:reasons"] = lv
        # nicht erreichbar, Auftraege warten
        k = f"{pid}:unreach"
        if not dev.get("ok") and waiting:
            first = min(float(j.get("created") or now) for j in waiting)
            if now - first > 300 and not _note.get(k):
                _note[k] = now
                _tell(p, f"nicht erreichbar ({dev.get('err') or 'keine Antwort'}) – {len(waiting)} "
                         f"Auftrag/Aufträge warten. Drucker an? Adresse {p.get('host') or p.get('uri')} richtig?", prio=4)
        elif dev.get("ok") and _note.get(k):
            _note.pop(k, None)
            _tell(p, "wieder erreichbar – wartende Aufträge werden gedruckt", push=False)
        # haengender Auftrag (Drucker erreichbar, trotzdem > 20 min nicht fertig)
        for j in waiting:
            jk = f"{pid}:stuck:{j.get('id')}"
            if dev.get("ok") and now - float(j.get("created") or now) > 1200 and not _note.get(jk):
                _note[jk] = now
                _tell(p, f"Auftrag „{j.get('title') or j.get('id')}“ hängt seit "
                         f"{int((now - float(j.get('created') or now)) / 60)} min"
                         + (f" ({j['message']})" if j.get("message") else ""), prio=3)
        # fehlgeschlagene Auftraege
        for j in jobs:
            if j.get("printer") == pid and j.get("state") == "aborted" and now - float(j.get("done") or 0) < 600:
                jk = f"{pid}:abort:{j.get('id')}"
                if not _note.get(jk):
                    _note[jk] = now
                    _tell(p, f"Auftrag „{j.get('title') or j.get('id')}“ fehlgeschlagen"
                             + (f": {j['message']}" if j.get("message") else ""), prio=3)
        # Warteschlange gestoppt (sollte durch retry-job nicht passieren – der Dienst schaltet sie wieder an)
        if qu.get("state") == "stopped" and not p.get("paused"):
            _tell(p, "Warteschlange gestoppt" + (f": {qu['message']}" if qu.get("message") else ""), prio=3,
                  key=f"{pid}:stopped", every=3600)
    if changed:
        save(c)
    for k in [k for k, v in _note.items() if isinstance(v, float) and ":stuck:" in k and now - v > 7 * 86400]:
        _note.pop(k, None)


def _loop():
    time.sleep(20)
    write_config()
    while True:
        try:
            check()
        except Exception as e:
            print("Drucker:", e, flush=True)
        time.sleep(15)


def start(bus_obj=None):
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= Ansicht =======================
def _candidates():
    """Drucker im DHCP der Cloud (Hersteller/Name) – Vorschlaege beim Hinzufuegen."""
    out = []
    if not dhcp.ENABLED:
        return out
    try:
        st = dhcp.state()
        now = time.time()
        pat = re.compile(r"brother|brn|brw|canon|epson|hp|hewlett|kyocera|xerox|ricoh|lexmark|oki|samsung|"
                         r"konica|sharp|print|drucker|npi", re.I)
        seen = set()
        for src in ("leases", "watch"):
            for k, x in (st.get(src) or {}).items():
                m = dhcp.rk_split(k)[0]
                txt = f"{x.get('host') or ''} {x.get('vendor') or ''}"
                if m in seen or not x.get("ip") or not pat.search(txt):
                    continue
                if src == "leases" and x.get("exp", 0) < now:
                    continue
                seen.add(m)
                out.append({"ip": x["ip"], "mac": dhcp.mac_fmt(m), "host": x.get("host") or "",
                            "vendor": x.get("vendor") or ""})
    except Exception:
        pass
    return out[:20]


def view(admin=True):
    c, st = cfg(), state()
    now = time.time()
    ok = alive(st)
    printers = []
    for p in c["printers"]:
        ps = (st.get("printers") or {}).get(p["id"]) or {}
        dev, qu = dict(ps.get("dev") or {}), ps.get("queue") or {}
        rs = []
        for r in (dev.get("reasons") or []) if dev.get("ok") else []:
            t, lvl, base = reason(r)
            if lvl:
                rs.append({"r": base, "t": t, "lvl": lvl})
        for r in qu.get("reasons") or []:
            t, lvl, base = reason(r)
            if lvl and base not in ("paused",) and not any(x["r"] == base for x in rs):
                rs.append({"r": base, "t": t, "lvl": lvl, "queue": True})
        if not dev.get("ok"):
            status, lvl = "nicht erreichbar", 2
        elif any(x["lvl"] >= 2 for x in rs):
            status, lvl = ", ".join(x["t"] for x in rs if x["lvl"] >= 2), 2
        elif p.get("paused"):
            status, lvl = "angehalten (Aufträge werden gesammelt)", 1
        elif dev.get("state") == "processing" or qu.get("state") == "processing":
            status, lvl = "druckt", 0
        else:
            status, lvl = "bereit", 0
        ip_dhcp, src = dhcp_ip(p.get("mac")) if p.get("mac") else (None, "")
        res = None
        if dhcp.ENABLED and p.get("mac"):
            try:
                r = q("SELECT ip, scope FROM dhcp_res WHERE mac=?", (dhcp.norm_mac(p["mac"]),), one=True)
                res = dict(r) if r else None
            except Exception:
                res = None
        printers.append({**p, "dev": dev, "queue": qu, "driver": ps.get("driver") or "", "uri_eff": ps.get("uri") or "",
                         "reasons": rs, "status": status, "lvl": lvl, "dhcp_ip": ip_dhcp, "dhcp_src": src,
                         "reserved": res,
                         "waiting": sum(1 for j in st.get("jobs") or [] if j.get("printer") == p["id"]
                                        and j.get("state") in ("pending", "processing", "held"))})
    jobs = []
    names = {p["id"]: p.get("name") or p["id"] for p in c["printers"]}
    for j in reversed(st.get("jobs") or []):
        jobs.append({**j, "state_t": JOB_TXT.get(j.get("state"), j.get("state")), "printer_name":
                     names.get(j.get("printer"), j.get("printer"))})
    jobs.sort(key=lambda j: (j.get("state") not in ("processing", "pending", "held"),
                             -(j.get("done") or j.get("created") or 0) if j.get("state") not in
                             ("processing", "pending", "held") else (j.get("created") or 0)))
    out = {"enabled": ENABLED, "alive": ok, "ver": st.get("ver") or "", "port": st.get("port") or 631,
           "mdns": st.get("mdns"), "addrs": st.get("addrs") or [], "cups": st.get("cups") or {},
           "share": bool(c.get("share", True)), "default": c.get("default") or "", "printers": printers,
           "jobs": jobs[:60], "dhcp": dhcp.ENABLED, "media": MEDIA, "since": st.get("started")}
    if admin:
        out["log"] = list(reversed(st.get("log") or []))[:60]
        out["probe"] = st.get("probe") or {}
        out["candidates"] = _candidates()
    if ok and now - float(st.get("ts") or 0) > 20:
        out["slow"] = True
    return out


# ======================= API =======================
@router.get("/api/drucker")
def api_view(request: Request):
    need(request, "user")
    if not ENABLED:
        return {"enabled": False}
    return view(request.state.user["role"] == "admin")


def _clean_printer(d, old=None):
    p = dict(old or {})
    name = re.sub(r"\s+", " ", str(d.get("name") if "name" in d else p.get("name", ""))).strip()[:60]
    if not name:
        raise HTTPException(400, "Name fehlt")
    p["name"] = name
    if "host" in d:
        h = str(d.get("host") or "").strip()
        h = re.sub(r"^(https?|ipps?)://", "", h).split("/")[0] if not URI_RE.match(h) else h
        if h and URI_RE.match(h):
            p["uri"], p["host"] = h, re.match(r"^ipps?://([^/]+)", h).group(1)
        elif h:
            if not HOST_RE.match(h):
                raise HTTPException(400, f"Adresse {h} ist ungültig (IP, Name oder ipp://…)")
            p["host"], p["uri"] = h, ""
        else:
            p["host"], p["uri"] = "", ""
    if "mac" in d:
        m = dhcp.norm_mac(d.get("mac"))
        if d.get("mac") and not m:
            raise HTTPException(400, "MAC ist ungültig")
        p["mac"] = ":".join(m[i:i + 2] for i in range(0, 12, 2)) if m else ""
    if not p.get("host") and not (p.get("mac") and dhcp_ip(p["mac"])[0]):
        raise HTTPException(400, "Adresse fehlt (IP oder Name des Druckers)")
    if not p.get("host"):
        p["host"] = dhcp_ip(p["mac"])[0]
    for k in ("location",):
        if k in d:
            p[k] = re.sub(r"\s+", " ", str(d.get(k) or "")).strip()[:60]
    if "sides" in d:
        if d["sides"] not in SIDES:
            raise HTTPException(400, "Duplex: ungültig")
        p["sides"] = d["sides"]
    if "media" in d:
        if d["media"] not in MEDIA:
            raise HTTPException(400, "Papier: ungültig")
        p["media"] = d["media"]
    for k in ("follow", "shared", "paused"):
        if k in d:
            p[k] = bool(d[k])
    return p


def _qid(name, taken):
    base = dhcp.label(name).replace(".", "-")[:30] or "drucker"
    qid, n = base, 2
    while qid in taken:
        qid, n = f"{base}-{n}", n + 1
    return qid


@router.post("/api/drucker/printers")
async def api_add(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    with _lock:
        c = cfg()
        p = _clean_printer(d)
        p["id"] = _qid(p["name"], {x["id"] for x in c["printers"]})
        p.setdefault("follow", True)
        p.setdefault("media", "iso_a4_210x297mm")
        c["printers"].append(p)
        if not c.get("default"):
            c["default"] = p["id"]
        save(c)
    try:
        send({"act": "refresh"}, 0)
    except HTTPException:
        pass
    return view()


@router.post("/api/drucker/printers/{pid}")
async def api_edit(pid: str, request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    with _lock:
        c = cfg()
        i = next((i for i, x in enumerate(c["printers"]) if x["id"] == pid), None)
        if i is None:
            raise HTTPException(404, "Drucker unbekannt")
        if set(d) <= {"paused"}:
            c["printers"][i]["paused"] = bool(d.get("paused"))
        else:
            c["printers"][i] = _clean_printer(d, c["printers"][i])
        if d.get("default"):
            c["default"] = pid
        save(c)
    return view()


@router.delete("/api/drucker/printers/{pid}")
def api_del(pid: str, request: Request):
    need(request, "admin")
    _on()
    with _lock:
        c = cfg()
        n = len(c["printers"])
        c["printers"] = [x for x in c["printers"] if x["id"] != pid]
        if len(c["printers"]) == n:
            raise HTTPException(404, "Drucker unbekannt")
        if c.get("default") == pid:
            c["default"] = c["printers"][0]["id"] if c["printers"] else ""
        save(c)
    return view()


@router.post("/api/drucker/settings")
async def api_settings(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    with _lock:
        c = cfg()
        if "share" in d:
            c["share"] = bool(d["share"])
        if d.get("default") is not None:
            if d["default"] and d["default"] not in {x["id"] for x in c["printers"]}:
                raise HTTPException(400, "Drucker unbekannt")
            c["default"] = d["default"]
        save(c)
    return view()


@router.post("/api/drucker/probe")
async def api_probe(request: Request):
    """{host} – Drucker unter dieser Adresse abfragen (Modell, Zustand, MAC)."""
    need(request, "admin")
    _on()
    d = await request.json()
    h = str(d.get("host") or "").strip()
    if not h or not (HOST_RE.match(re.sub(r"^(https?)://", "", h).split("/")[0]) or URI_RE.match(h)):
        raise HTTPException(400, "Adresse angeben (IP, Name oder ipp://…)")
    if not URI_RE.match(h):
        h = re.sub(r"^(https?|ipps?)://", "", h).split("/")[0]
    import asyncio
    ok, msg = await asyncio.to_thread(send, {"act": "probe", "host": h}, 12)
    pr = state().get("probe") or {}
    return {"ok": ok, "msg": msg, "probe": pr if pr.get("host") == h else {}}


@router.post("/api/drucker/cmd")
async def api_cmd(request: Request):
    """{act, printer, job} – cancel, restart, hold, release, top, cancel_all, test, reset_queue"""
    need(request, "user")
    _on()
    d = await request.json()
    act = d.get("act")
    if act not in ("cancel", "restart", "hold", "release", "top", "cancel_all", "test", "reset_queue", "refresh"):
        raise HTTPException(400, "Auftrag unbekannt")
    if act in ("cancel_all", "reset_queue") and request.state.user["role"] != "admin":
        raise HTTPException(403, "Keine Berechtigung")
    pid = str(d.get("printer") or "")
    if pid and pid not in {x["id"] for x in cfg()["printers"]}:
        raise HTTPException(404, "Drucker unbekannt")
    job = d.get("job")
    if job is not None:
        try:
            job = int(job)
        except (TypeError, ValueError):
            raise HTTPException(400, "Auftragsnummer ungültig")
    import asyncio
    ok, msg = await asyncio.to_thread(send, {"act": act, "printer": pid, "job": job}, 8)
    if not ok:
        raise HTTPException(409, msg or "fehlgeschlagen")
    return {"ok": True, "msg": msg, **view(request.state.user["role"] == "admin")}


@router.post("/api/drucker/print")
async def api_print(request: Request, printer: str = "", name: str = "", copies: int = 1, sides: str = "",
                    pages: str = ""):
    """Datei drucken: Inhalt als Body (application/octet-stream), Werte als Parameter."""
    need(request, "user")
    _on()
    c = cfg()
    pid = printer or c.get("default") or (c["printers"][0]["id"] if c["printers"] else "")
    if pid not in {x["id"] for x in c["printers"]}:
        raise HTTPException(404, "Drucker unbekannt")
    ext = os.path.splitext(name.lower())[1]
    if ext not in UPLOAD_EXT:
        raise HTTPException(400, "Dateityp: PDF, Bild (JPG/PNG …) oder Text")
    if sides not in SIDES:
        raise HTTPException(400, "Duplex ungültig")
    if pages and not re.match(r"^[0-9,\- ]{1,60}$", pages):
        raise HTTPException(400, "Seiten: z. B. 1-3,5")
    body = await request.body()
    if not body:
        raise HTTPException(400, "Datei leer")
    if len(body) > UPLOAD_MAX:
        raise HTTPException(413, "Datei zu groß (höchstens 50 MB)")
    INBOX.mkdir(parents=True, exist_ok=True)
    fn = f"{int(time.time() * 1000)}{ext}"
    (INBOX / fn).write_bytes(body)
    title = re.sub(r"[\x00-\x1f]", "", name)[:120] or fn
    user = re.sub(r"[^A-Za-z0-9_.@ -]", "", request.state.user.get("name") or "")[:40]
    import asyncio
    ok, msg = await asyncio.to_thread(send, {"act": "print", "printer": pid, "file": fn, "title": title,
                                             "copies": max(1, min(99, int(copies or 1))), "sides": sides,
                                             "pages": pages, "user": user}, 10)
    if not ok:
        raise HTTPException(409, msg or "Drucken fehlgeschlagen")
    return {"ok": True, "msg": msg, **view(request.state.user["role"] == "admin")}


@router.post("/api/drucker/reserve/{pid}")
def api_reserve(pid: str, request: Request):
    """Aktuelle Adresse des Druckers im DHCP der Cloud fest vergeben (Name drucker-<id> im DNS)."""
    need(request, "admin")
    _on()
    if not dhcp.ENABLED:
        raise HTTPException(409, "DHCP + DNS ist nicht installiert")
    c = cfg()
    p = next((x for x in c["printers"] if x["id"] == pid), None)
    if not p:
        raise HTTPException(404, "Drucker unbekannt")
    m = dhcp.norm_mac(p.get("mac"))
    if not m:
        raise HTTPException(409, "MAC des Druckers unbekannt – erst eintragen (Bearbeiten)")
    ip = dhcp_ip(m)[0] or re.sub(r":\d+$", "", p.get("host") or "")
    if not _is_ip(ip):
        raise HTTPException(409, "Keine IP-Adresse bekannt")
    key = dhcp.scope_of(ip)
    if key is None:
        raise HTTPException(409, f"{ip} liegt in keinem Netz des Cloud-DHCP – erst Netz anlegen oder den "
                                 "Drucker per DHCP aus der Cloud versorgen")
    got, err = dhcp._reserve(m, ip, key)
    if err:
        raise HTTPException(409, err)
    q("UPDATE dhcp_res SET name=?, auto=0 WHERE mac=? AND scope=? AND (name IS NULL OR name='')",
      (dhcp.label(f"drucker {p.get('name') or pid}")[:40], m, key))
    try:
        dhcp.write_config()
    except Exception as e:
        print("Drucker: DHCP schreiben:", e, flush=True)
    return {"ok": True, "ip": got, **view()}
