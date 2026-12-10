# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Add-on DHCP + DNS: die Cloud verwaltet die Adressen der Geraete selbst (DHCP=1 in der .env, Standard aus).

Der eigentliche Server laeuft als eigener Container pagurus-dhcp mit eigener Adresse im Geraetenetz
(cloud/dhcp/pagurus_dhcp.py, docker-compose.dhcp.yml). Diese
Seite haelt die Einstellungen und festen Adressen in der Datenbank, schreibt data/net/config.json und liest
data/net/state.json (Leases, gesehene Geraete, fremde DHCP-Server, DNS-Zaehler).

- Jedes Geraet der Cloud bekommt automatisch eine feste Adresse (seine aktuelle IP) und einen DNS-Namen aus dem
  Geraetenamen (z. B. „Licht Treppe“ → licht-treppe, licht-treppe.lan) sowie die Geraete-ID als zweiten Namen.
- Uebernahme aus Technitium (API-Token): Bereich, Gateway, Lease-Dauer, Reservierungen und aktuelle Leases.
  Dort auf Knopfdruck den DHCP-Bereich ab- und wieder einschalten.
- Aktionen (Webhooks) der Geraete pruefen: URLs mit IP-Adressen auf den DNS-Namen umstellen, damit nichts mehr
  ins Leere zeigt, wenn eine Adresse wandert. Vorher wird die Geraete-Konfiguration gesichert.
"""
import concurrent.futures
import ipaddress
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

from core import DATA, alert, dev_name, q, set_setting, setting

ENABLED = os.environ.get("DHCP", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
NET_DIR = DATA / "net"
CFG_F = NET_DIR / "config.json"
STATE_F = NET_DIR / "state.json"
router = APIRouter()
BUS = None
_lock = threading.RLock()
_alerted = {}
HOOK_SKIP = ("fritz-", "wiz-", "victron-", "elevate-", "tuya", "nuki", "blu-", "shellyblu", "zb-", "rtl-")
DEFAULTS = {"mode": "off", "iface": "", "net": "", "gateway": "", "pool": "", "dns": "", "domain": "lan",
            "lease_h": 24, "upstream": "", "dns_on": True, "probe": True, "auto_fix": True, "server_ip": "",
            "dns2": False, "ntp_opt": True}


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "DHCP/DNS ist abgeschaltet (DHCP=1 in der .env)")


def init_db():
    q("""CREATE TABLE IF NOT EXISTS dhcp_res(mac TEXT PRIMARY KEY, ip TEXT UNIQUE, name TEXT DEFAULT '',
         note TEXT DEFAULT '', auto INTEGER DEFAULT 0, created REAL)""")


def norm_mac(m):
    m = "".join(c for c in str(m or "").lower() if c in "0123456789abcdef")
    return m if len(m) == 12 else ""


def mac_fmt(m):
    return ":".join(m[i:i + 2] for i in range(0, 12, 2)).upper() if m else ""


def label(s):
    """DNS-Name aus Freitext: „Licht Treppe“ → licht-treppe."""
    s = str(s or "").lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:63]


def cfg():
    c = dict(DEFAULTS)
    c.update(setting("dhcp") or {})
    if not c["net"]:
        ad = (setting("adopt") or {}).get("nets") or "192.168.3.0/24"
        m = re.search(r"\d+\.\d+\.\d+\.\d+/\d+", ad)
        c["net"] = m.group(0) if m else ""
    return c


def _net(c=None):
    try:
        return ipaddress.ip_network((c or cfg())["net"], strict=False)
    except ValueError:
        return None


def _in(ip, n):
    try:
        return bool(n) and ipaddress.IPv4Address(ip) in n
    except (ValueError, TypeError):
        return False


def state():
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def _pool(text, n):
    """„192.168.3.100-192.168.3.199“ oder „100-199“ → [[a, b]]."""
    out = []
    for part in re.split(r"[,\s;]+", str(text or "").strip()):
        if not part:
            continue
        a, _, b = part.partition("-")
        base = str(n.network_address).rsplit(".", 1)[0] if n else ""
        a = a if "." in a else f"{base}.{a}"
        b = (b if "." in b else f"{a.rsplit('.', 1)[0]}.{b}") if b else a
        ia, ib = ipaddress.IPv4Address(a), ipaddress.IPv4Address(b)
        if n and (ia not in n or ib not in n):
            raise ValueError(f"Bereich {part} liegt nicht im Netz {n}")
        if ib < ia:
            raise ValueError(f"Bereich {part}: Ende vor Anfang")
        out.append([str(ia), str(ib)])
    return out


def _ips(text):
    out = []
    for x in re.split(r"[,\s;]+", str(text or "").strip()):
        if x:
            out.append(str(ipaddress.IPv4Address(x)))
    return out


# ======================= Namen und feste Adressen =======================
def _devices():
    """Geraete der Cloud mit MAC (ohne Zweitkanaele)."""
    out = {}
    for r in q("SELECT id, name, mac, ip, online, last_seen, hidden, model, app, info, gen FROM devices "
               "WHERE id NOT LIKE '%~%'"):
        m = norm_mac(r["mac"])
        if not m:
            continue
        cur = out.get(m)
        if cur and (cur["last_seen"] or 0) >= (r["last_seen"] or 0):
            continue
        out[m] = dict(r)
    return out


def _names(res, devs, leases):
    """mac -> [Namen]. Reihenfolge: selbst gesetzter Name, Geraetename, DHCP-Hostname; dazu Geraete-ID."""
    used, out = {"cloud", "pagurus", "pagurus-dhcp"}, {}
    rows = sorted(res, key=lambda r: (not r["name"], r["created"] or 0))
    for r in rows:
        m, d = r["mac"], devs.get(r["mac"])
        base = label(r["name"]) or (label(d["name"]) if d and d["name"] else "") or \
            label((leases.get(m) or {}).get("host")) or (label(d["id"]) if d else "") or f"geraet-{m[-6:]}"
        n, k = base, 2
        while n in used:
            n, k = f"{base}-{k}", k + 1
        used.add(n)
        out[m] = [n]
        if d:
            alias = label(d["id"])
            if alias and alias not in used:
                used.add(alias)
                out[m].append(alias)
    return out


def auto_fix(c=None, st=None):
    """Feste Adresse fuer jedes Cloud-Geraet im Netz (aktuelle IP), sofern frei. Liefert Anzahl neuer Eintraege."""
    c = c or cfg()
    n = _net(c)
    if not n:
        return 0
    st = st or state()
    leases = st.get("leases") or {}
    taken = {r["ip"]: r["mac"] for r in q("SELECT mac, ip FROM dhcp_res")}
    have = set(taken.values())
    new = 0
    # online zuerst: ein Offline-Geraet mit veralteter IP darf einem aktiven nicht die Adresse wegnehmen
    for m, d in sorted(_devices().items(), key=lambda x: not x[1]["online"]):
        if m in have:
            continue
        if not d["online"] and not (leases.get(m) or {}).get("state") == "bound":
            continue
        l = leases.get(m) or {}
        ip = l.get("ip") if l.get("state") == "bound" and l.get("exp", 0) > time.time() else d["ip"]
        if not _in(ip, n) or ip in taken or ip == c.get("gateway"):
            continue
        q("INSERT OR IGNORE INTO dhcp_res(mac, ip, name, auto, created) VALUES(?,?,?,?,?)", (m, ip, "", 1, time.time()))
        taken[ip] = m
        new += 1
    return new


def write_config(force_probe=False):
    """data/net/config.json fuer den DHCP-Dienst schreiben (nur bei Aenderung, Zaehler rev)."""
    c = cfg()
    n = _net(c)
    st = state()
    res = [dict(r) for r in q("SELECT * FROM dhcp_res ORDER BY ip")]
    devs = _devices()
    names = _names(res, devs, st.get("leases") or {})
    server_ip = c.get("server_ip") or st.get("server_ip") or ""
    try:
        pool = _pool(c["pool"], n) if c.get("pool") else ([[str(n.network_address + 100), str(n.network_address + 199)]]
                                                           if n and n.prefixlen <= 24 else [])
    except ValueError:
        pool = []
    dns = _ips(c.get("dns")) if c.get("dns") else []
    upstream = _ips(c.get("upstream")) if c.get("upstream") else ([c["gateway"]] if c.get("gateway") else [])
    if not dns and c.get("dns2") and upstream and server_ip:
        dns = [server_ip, upstream[0]]                      # zweiter DNS fuer den Notfall (ohne eigene Namen)
    cloud_ip = os.environ.get("PUBLIC_BROKER", "").split(":")[0].strip()
    cloud_ip = cloud_ip if re.match(r"^\d+\.\d+\.\d+\.\d+$", cloud_ip) else server_ip
    records = [{"name": "cloud", "ip": cloud_ip}, {"name": "pagurus", "ip": cloud_ip}] if cloud_ip else []
    if server_ip:
        records.append({"name": "pagurus-dhcp", "ip": server_ip})
    out = {"mode": c["mode"], "iface": c["iface"], "net": str(n) if n else "", "gateway": c.get("gateway") or "",
           "pool": pool, "dns": dns, "domain": label(c.get("domain")) or "lan",
           "lease": int(float(c.get("lease_h") or 24) * 3600), "upstream": upstream, "dns_on": bool(c["dns_on"]),
           "probe": bool(c["probe"]), "server_ip": c.get("server_ip") or "",
           "reservations": [{"mac": r["mac"], "ip": r["ip"], "names": names.get(r["mac"], [])} for r in res],
           "records": records, "seed": setting("dhcp_seed") or [], "probe_req": setting("dhcp_probe_req", 0),
           "ntp": [server_ip] if c.get("ntp_opt", True) and server_ip and (st.get("ntp") or {}).get("listen") else []}
    with _lock:
        try:
            old = json.loads(CFG_F.read_text())
        except (OSError, ValueError):
            old = {}
        rev = old.pop("rev", 0)
        if old == out and not force_probe:
            return False
        out["rev"] = rev + 1
        NET_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CFG_F.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=1))
        os.replace(tmp, CFG_F)
    return True


def _check(c, st):
    """Meldungen: fremder DHCP-Server blockiert, Dienst laeuft nicht."""
    now = time.time()
    if c["mode"] == "on" and st.get("block"):
        if _alerted.get("block") != st["block"]:
            _alerted["block"] = st["block"]
            alert("cloud", "net", f"{st['block']} – Pagurus-DHCP vergibt keine Adressen, bis er aus ist.")
    else:
        _alerted.pop("block", None)
    # Neuer fremder DHCP-Server (auch beim Mitlesen): einmal je Server melden. Beim ersten Mal gelten die gerade
    # gesehenen als bekannt (z. B. Technitium vor dem Umstieg), damit nur wirklich neue gemeldet werden.
    fr = {ip: f for ip, f in (st.get("foreign") or {}).items()
          if isinstance(f, dict) and now - float(f.get("seen") or 0) < 300}
    if c["mode"] in ("on", "watch") and st:
        known = setting("dhcp_foreign_known")
        new = [ip for ip in fr if ip not in (known or [])]
        if known is None or new:
            set_setting("dhcp_foreign_known", sorted(set(known or []) | set(fr)))
        if known is not None and c["mode"] == "watch":      # bei „on“ meldet das schon die Sperre oben
            for ip in new:
                alert("cloud", "net", f"Fremder DHCP-Server im Netz: {ip}" +
                      (f" ({fr[ip]['via']})" if fr[ip].get("via") else ""))
    dead = c["mode"] in ("on", "watch") and (not st or now - st.get("ts", 0) > 150)
    if dead and not _alerted.get("dead"):
        _alerted["dead"] = True
        alert("cloud", "net", "DHCP/DNS-Dienst (Container pagurus-dhcp) meldet sich nicht.")
    elif not dead:
        _alerted.pop("dead", None)


def _loop():
    time.sleep(5)
    while True:
        try:
            c, st = cfg(), state()
            if c.get("auto_fix"):
                auto_fix(c, st)
            write_config()
            _check(c, st)
        except Exception as e:
            print("DHCP:", e, flush=True)
        time.sleep(15)


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if ENABLED:
        init_db()
        threading.Thread(target=_loop, daemon=True).start()


def ntp_server():
    """Adresse des Zeitservers im Geraetenetz (Add-on DHCP/DNS), sonst ''."""
    if not ENABLED:
        return ""
    c, st = cfg(), state()
    if not (st.get("ntp") or {}).get("listen") or time.time() - st.get("ts", 0) > 150:
        return ""
    return c.get("server_ip") or st.get("server_ip") or ""


# ======================= Ansicht =======================
def view():
    c, st = cfg(), state()
    n = _net(c)
    now = time.time()
    leases, watch = st.get("leases") or {}, st.get("watch") or {}
    res = {r["mac"]: dict(r) for r in q("SELECT * FROM dhcp_res")}
    devs = _devices()
    names = _names(list(res.values()), devs, leases)
    macs = set(res) | {m for m, l in leases.items() if l.get("state") in ("bound", "offer") and l.get("exp", 0) > now} | \
        {m for m, w in watch.items() if now - w.get("seen", 0) < 7 * 86400} | \
        {m for m, d in devs.items() if _in(d["ip"], n)}
    rows = []
    by_ip = {}
    for m in macs:
        r, l, w, d = res.get(m), leases.get(m) or {}, watch.get(m) or {}, devs.get(m)
        cur = l.get("ip") if l.get("exp", 0) > now and l.get("state") == "bound" else None
        cur = cur or (d["ip"] if d and _in(d["ip"], n) else None) or w.get("ip")
        row = {"mac": m, "mac_f": mac_fmt(m), "ip": cur, "fixed": r["ip"] if r else None,
               "auto": bool(r and r["auto"]), "name": (r or {}).get("name") or "",
               "dns": names.get(m, []), "dev": d["id"] if d else None, "dev_name": dev_name(d["id"]) if d else "",
               "online": bool(d and d["online"]), "host": l.get("host") or w.get("host") or "",
               "vendor": l.get("vendor") or w.get("vendor") or "", "lease": l.get("state") if l else None,
               "exp": l.get("exp"), "seen": max(l.get("seen") or 0, w.get("seen") or 0) or None,
               "sid": w.get("sid"), "via": l.get("via")}
        row["move"] = bool(r and cur and cur != r["ip"])
        # Offline-Geraet ohne Lease: IP ist nur die zuletzt bekannte – zaehlt nicht als doppelt
        row["stale"] = bool(d and not d["online"] and not l.get("state") == "bound" and not w and cur == d["ip"])
        if cur and not row["stale"]:
            by_ip.setdefault(cur, []).append(m)
        rows.append(row)
    for row in rows:
        row["dup"] = bool(row["ip"] and len(by_ip.get(row["ip"], [])) > 1)
    rows.sort(key=lambda x: tuple(int(p) for p in (x["fixed"] or x["ip"] or "999.0.0.0").split(".")))
    alive = bool(st) and now - st.get("ts", 0) < 90
    return {"enabled": ENABLED, "cfg": c, "alive": alive, "state": {
        k: st.get(k) for k in ("ver", "ts", "started", "mode", "iface", "iface_eff", "block", "active", "server_ip", "ifaces",
                               "foreign", "probe", "dns", "dhcp_err", "stats", "names", "cfg_rev")},
        "ntp": {**{k: (st.get("ntp") or {}).get(k) for k in ("q", "listen", "err")},
                "clients": len((st.get("ntp") or {}).get("clients") or {}), "server": ntp_server()},
        "log": (st.get("log") or [])[-40:][::-1], "rows": rows, "domain": label(c.get("domain")) or "lan",
        "technitium": {"url": (setting("technitium") or {}).get("url", ""),
                       "token_set": bool((setting("technitium") or {}).get("token")),
                       "scope": (setting("technitium") or {}).get("scope", "")},
        "seed": len(setting("dhcp_seed") or [])}


# ======================= API =======================
@router.get("/api/dhcp")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False}
    return view()


@router.post("/api/dhcp/config")
async def api_cfg(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    c = cfg()
    try:
        if "net" in d:
            c["net"] = str(ipaddress.ip_network(str(d["net"]).strip(), strict=False)) if str(d["net"]).strip() else ""
        n = _net(c)
        for k in ("gateway", "server_ip"):
            if k in d:
                v = str(d[k] or "").strip()
                if v and not _in(v, n) and k == "gateway":
                    raise ValueError(f"Gateway {v} liegt nicht im Netz {n}")
                c[k] = str(ipaddress.IPv4Address(v)) if v else ""
        if "pool" in d:
            _pool(d["pool"], n)
            c["pool"] = str(d["pool"] or "").strip()
        for k in ("dns", "upstream"):
            if k in d:
                _ips(d[k])
                c[k] = str(d[k] or "").strip()
        if "domain" in d:
            c["domain"] = ".".join(label(x) for x in str(d["domain"]).split(".") if label(x)) or "lan"
        if "lease_h" in d:
            c["lease_h"] = max(0.1, min(24 * 30, float(str(d["lease_h"]).replace(",", "."))))
        if "iface" in d:
            c["iface"] = re.sub(r"[^A-Za-z0-9_.@-]", "", str(d["iface"] or ""))[:15]
        for k in ("dns_on", "probe", "auto_fix", "dns2", "ntp_opt"):
            if k in d:
                c[k] = bool(d[k])
        if "mode" in d:
            if d["mode"] not in ("off", "watch", "on"):
                raise ValueError("Betriebsart: off, watch oder on")
            if d["mode"] == "on":
                if not n or not c.get("gateway"):
                    raise ValueError("Erst Netz und Gateway eintragen")
                st = state()
                if not st or time.time() - st.get("ts", 0) > 90:
                    raise ValueError("Der DHCP-Dienst läuft nicht (Container pagurus-dhcp starten)")
                ifs = [x for x in st.get("ifaces") or [] if x.get("ip") and _in(x["ip"], n)]
                if not ifs and not c.get("server_ip"):
                    raise ValueError(f"Der DHCP-Dienst hat keine Adresse im Netz {n} (DHCP_IP/DHCP_PARENT in der .env "
                                     "prüfen)")
            c["mode"] = d["mode"]
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    set_setting("dhcp", c)
    if c.get("auto_fix"):
        auto_fix(c)
    write_config()
    return view()


@router.post("/api/dhcp/res")
async def api_res(request: Request):
    """Feste Adresse anlegen/aendern: {mac, ip, name}. Leerer ip-Wert = nur Name aendern."""
    need(request, "admin")
    _on()
    d = await request.json()
    m = norm_mac(d.get("mac"))
    if not m:
        raise HTTPException(400, "MAC-Adresse ungültig")
    n = _net()
    cur = q("SELECT * FROM dhcp_res WHERE mac=?", (m,), one=True)
    ip = str(d.get("ip") or (cur["ip"] if cur else "")).strip()
    if not _in(ip, n):
        raise HTTPException(400, f"Adresse muss im Netz {n} liegen")
    if ip == cfg().get("gateway") or ip in (str(n.network_address), str(n.broadcast_address)):
        raise HTTPException(400, "Adresse nicht verwendbar (Gateway/Netz/Broadcast)")
    o = q("SELECT mac FROM dhcp_res WHERE ip=? AND mac!=?", (ip, m), one=True)
    if o:
        raise HTTPException(409, f"{ip} ist schon fest für {mac_fmt(o['mac'])}")
    name = label(d.get("name")) if "name" in d else (cur["name"] if cur else "")
    if name:
        clash = [r for r in q("SELECT mac, name FROM dhcp_res WHERE mac!=?", (m,)) if label(r["name"]) == name]
        if clash:
            raise HTTPException(409, f"Name {name} ist schon vergeben")
    q("INSERT INTO dhcp_res(mac, ip, name, auto, created) VALUES(?,?,?,0,?) "
      "ON CONFLICT(mac) DO UPDATE SET ip=excluded.ip, name=excluded.name, auto=0", (m, ip, name, time.time()))
    write_config()
    return view()


@router.delete("/api/dhcp/res/{mac}")
def api_res_del(mac: str, request: Request):
    need(request, "admin")
    _on()
    q("DELETE FROM dhcp_res WHERE mac=?", (norm_mac(mac),))
    c = cfg()
    if c.get("auto_fix") and norm_mac(mac) in _devices():   # Cloud-Geraet: kaeme sofort wieder → Automatik aus
        c["auto_fix"] = False
        set_setting("dhcp", c)
    write_config()
    return view()


@router.post("/api/dhcp/fix")
async def api_fix(request: Request):
    """Aktuelle Adressen fest machen: {macs: [...]} oder {all: true} (alle Geraete mit Lease bzw. bekannter IP)."""
    need(request, "admin")
    _on()
    d = await request.json()
    v = view()
    want = {norm_mac(x) for x in d.get("macs") or []}
    n = 0
    for r in v["rows"]:
        if r["fixed"] or not r["ip"] or not (d.get("all") or r["mac"] in want):
            continue
        if q("SELECT 1 FROM dhcp_res WHERE ip=?", (r["ip"],), one=True):
            continue
        q("INSERT OR IGNORE INTO dhcp_res(mac, ip, name, auto, created) VALUES(?,?,?,0,?)",
          (r["mac"], r["ip"], "", time.time()))
        n += 1
    write_config()
    out = view()
    out["fixed_new"] = n
    return out


@router.post("/api/dhcp/probe")
def api_probe(request: Request):
    need(request, "admin")
    _on()
    set_setting("dhcp_probe_req", int(setting("dhcp_probe_req", 0) or 0) + 1)
    write_config(force_probe=True)
    return {"ok": True}


@router.post("/api/dhcp/reconnect/{dev}")
async def api_reconnect(dev: str, request: Request):
    """Geraet neu starten, damit es die feste Adresse sofort holt (sonst beim naechsten Verlaengern)."""
    import asyncio
    need(request, "admin")
    _on()
    try:
        await asyncio.to_thread(BUS.rpc, dev, "Shelly.Reboot", {"delay_ms": 500}, 6)
    except Exception as e:
        raise HTTPException(502, f"Neustart fehlgeschlagen: {e}")
    return {"ok": True}


# ======================= Technitium =======================
def _tech(path, params=None, url=None, token=None):
    t = setting("technitium") or {}
    url, token = (url or t.get("url") or "").rstrip("/"), token or t.get("token") or ""
    if not url or not token:
        raise ValueError("Technitium-Adresse und API-Token eintragen")
    if not re.match(r"^https?://", url):
        url = "http://" + url
    last = None
    for with_param in (False, True):                       # aeltere Versionen: Token als Parameter
        p = dict(params or {})
        if with_param:
            p["token"] = token
        u = f"{url}{path}" + ("?" + urllib.parse.urlencode(p) if p else "")
        req = urllib.request.Request(u, headers={"Authorization": f"Bearer {token}"})
        try:
            r = json.loads(urllib.request.urlopen(req, timeout=8).read())
        except Exception as e:
            raise ValueError(f"Technitium nicht erreichbar: {e}")
        if r.get("status") == "ok":
            return r.get("response") or {}
        last = r.get("errorMessage") or r.get("status")
        if r.get("status") != "invalid-token":
            break
    raise ValueError(f"Technitium: {last}")


def _tech_scope(n):
    scopes = _tech("/api/dhcp/scopes/list").get("scopes") or []
    pick = None
    for s in scopes:
        try:
            sn = ipaddress.ip_network(f"{s['networkAddress']}/{s['subnetMask']}", strict=False)
        except (KeyError, ValueError):
            continue
        if n and sn == n:
            pick = s
            break
        if not n and s.get("enabled") and not pick:
            pick = s
    return pick, scopes


def _tech_time(s):
    for f in ("%m/%d/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(str(s).split(".")[0].rstrip("Z"), f).timestamp()
        except ValueError:
            continue
    return time.time() + 86400


@router.post("/api/dhcp/technitium")
async def api_tech(request: Request):
    """{url, token, action: save|import|disable|enable}"""
    import asyncio
    need(request, "admin")
    _on()
    d = await request.json()
    t = setting("technitium") or {}
    if "url" in d:
        t["url"] = str(d["url"] or "").strip()
    if d.get("token"):
        t["token"] = str(d["token"]).strip()
    if d.get("forget"):
        t = {}
    set_setting("technitium", t)
    act = d.get("action") or "save"
    try:
        if act == "import":
            res = await asyncio.to_thread(tech_import)
            out = view()
            out["import"] = res
            return out
        if act in ("disable", "enable"):
            name = t.get("scope")
            if not name:
                s, _ = await asyncio.to_thread(_tech_scope, _net())
                name = s and s["name"]
            if not name:
                raise ValueError("Kein passender DHCP-Bereich im Technitium")
            await asyncio.to_thread(_tech, f"/api/dhcp/scopes/{act}", {"name": name})
            if act == "disable":
                set_setting("dhcp_probe_req", int(setting("dhcp_probe_req", 0) or 0) + 1)
                write_config(force_probe=True)
            out = view()
            out["msg"] = f"DHCP-Bereich „{name}“ im Technitium " + ("abgeschaltet" if act == "disable" else "eingeschaltet")
            return out
        if act == "test":
            s, scopes = await asyncio.to_thread(_tech_scope, _net())
            out = view()
            out["msg"] = ("Verbunden. DHCP-Bereiche: " + ", ".join(f"{x['name']} ({'an' if x.get('enabled') else 'aus'})"
                                                                    for x in scopes)) if scopes else "Verbunden, keine DHCP-Bereiche"
            return out
    except ValueError as e:
        raise HTTPException(400, str(e))
    return view()


def tech_import():
    """Bereich, Gateway, Lease-Dauer, Reservierungen und aktuelle Leases aus Technitium uebernehmen."""
    c = cfg()
    n = _net(c)
    s, _ = _tech_scope(n)
    if not s:
        raise ValueError(f"Kein DHCP-Bereich für {n} im Technitium")
    sc = _tech("/api/dhcp/scopes/get", {"name": s["name"]})
    t = setting("technitium") or {}
    t["scope"] = s["name"]
    set_setting("technitium", t)
    n = ipaddress.ip_network(f"{s['networkAddress']}/{s['subnetMask']}", strict=False)
    c["net"] = str(n)
    if sc.get("routerAddress"):
        c["gateway"] = sc["routerAddress"]
    if sc.get("startingAddress") and sc.get("endingAddress"):
        c["pool"] = f"{sc['startingAddress']}-{sc['endingAddress']}"
    lt = (sc.get("leaseTimeDays") or 0) * 24 + (sc.get("leaseTimeHours") or 0) + (sc.get("leaseTimeMinutes") or 0) / 60
    if lt:
        c["lease_h"] = round(min(lt, 24 * 7), 2)
    dom = label(sc.get("domainName") or "")
    if dom and dom != "local":
        c["domain"] = dom
    host = urllib.parse.urlsplit(t["url"] if "://" in t["url"] else "http://" + t["url"]).hostname
    if not c.get("upstream"):
        c["upstream"] = host if host and re.match(r"^\d+\.\d+\.\d+\.\d+$", host) else ",".join(sc.get("dnsServers") or [])
    set_setting("dhcp", c)
    added = skipped = 0
    for r in sc.get("reservedLeases") or []:
        m, ip = norm_mac(r.get("hardwareAddress")), r.get("address")
        if not m or not _in(ip, n):
            continue
        if q("SELECT 1 FROM dhcp_res WHERE mac=? OR ip=?", (m, ip), one=True):
            skipped += 1
            continue
        q("INSERT INTO dhcp_res(mac, ip, name, note, auto, created) VALUES(?,?,?,?,0,?)",
          (m, ip, label((r.get("hostName") or "").split(".")[0]), str(r.get("comments") or "")[:80], time.time()))
        added += 1
    seed = []
    for l in _tech("/api/dhcp/leases/list").get("leases") or []:
        m, ip = norm_mac(l.get("hardwareAddress")), l.get("address")
        if not m or not _in(ip, n) or (l.get("scope") and l["scope"] != s["name"]):
            continue
        seed.append({"mac": m, "ip": ip, "exp": _tech_time(l.get("leaseExpires")),
                     "host": label((l.get("hostName") or "").split(".")[0])})
    set_setting("dhcp_seed", seed)
    if c.get("auto_fix"):
        auto_fix(c)
    write_config()
    return {"scope": s["name"], "enabled": bool(s.get("enabled")), "reserved": added, "skipped": skipped,
            "leases": len(seed), "pool": c.get("pool"), "gateway": c.get("gateway"), "lease_h": c.get("lease_h")}


# ======================= Aktionen (Webhooks) per Name =======================
def _hook_devs():
    out = []
    for r in q("SELECT id, name, online, gen, info, model, app FROM devices WHERE online=1 AND hidden=0 "
               "AND id NOT LIKE '%~%' AND COALESCE(comp,'') NOT IN ('sensor:0','lock:0','camera:0')"):
        if r["id"].lower().startswith(HOOK_SKIP):
            continue
        out.append(r["id"])
    return out


def _swap_host(url, new):
    sp = urllib.parse.urlsplit(url)
    ui, at, hp = sp.netloc.rpartition("@")
    host = sp.hostname or ""
    if hp.lower().startswith(host):
        hp = new + hp[len(host):]
    return urllib.parse.urlunsplit((sp.scheme, ui + at + hp, sp.path, sp.query, sp.fragment))


def hooks_scan():
    v = view()
    n = _net()
    dom = v["domain"]
    by_ip, by_name = {}, {}
    for r in v["rows"]:
        for ip in {r["fixed"], r["ip"]} - {None}:
            by_ip.setdefault(ip, r)
        for nm in r["dns"]:
            by_name[nm] = r
            by_name[f"{nm}.{dom}"] = r
    targets = [{"dns": r["dns"][0], "fqdn": f"{r['dns'][0]}.{dom}", "label": r["dev_name"] or r["dns"][0],
                "ip": r["fixed"] or r["ip"]} for r in v["rows"] if r["dns"]]
    devs = _hook_devs()

    def one(dev):
        try:
            return dev, (BUS.rpc(dev, "Webhook.List", None, 6) or {}).get("hooks") or [], None
        except Exception as e:
            return dev, [], str(e)
    items, errors = [], []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        for dev, hooks, err in ex.map(one, devs):
            if err:
                if "not found" not in err.lower() and "-114" not in err:
                    errors.append({"dev": dev, "name": dev_name(dev), "err": err[:120]})
                continue
            for h in hooks:
                for i, u in enumerate(h.get("urls") or []):
                    try:
                        host = (urllib.parse.urlsplit(u).hostname or "").lower()
                    except ValueError:
                        continue
                    it = {"dev": dev, "dev_name": dev_name(dev), "id": h.get("id"), "idx": i, "urls": h.get("urls"),
                          "url": u, "event": h.get("event"), "hook": h.get("name") or "", "enable": h.get("enable"),
                          "host": host}
                    if re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
                        if not _in(host, n):
                            it["kind"] = "extern"
                        else:
                            r = by_ip.get(host)
                            if r and r["dns"]:
                                it.update(kind="ip", target=r["dev_name"] or r["dns"][0],
                                          new=_swap_host(u, f"{r['dns'][0]}.{dom}"))
                            else:
                                it["kind"] = "unbekannt"
                    elif host in by_name:
                        r = by_name[host]
                        it.update(kind="name", target=r["dev_name"] or r["dns"][0])
                    else:
                        it["kind"] = "extern"
                    items.append(it)
    return {"items": items, "errors": errors, "targets": targets, "scanned": len(devs)}


@router.get("/api/dhcp/hooks")
async def api_hooks(request: Request):
    import asyncio
    need(request, "admin")
    _on()
    return await asyncio.to_thread(hooks_scan)


@router.post("/api/dhcp/hooks")
async def api_hooks_fix(request: Request):
    """{items: [{dev, id, idx, url, new}]} – URLs umschreiben (vorher Sicherung der Geraete-Einstellungen)."""
    import asyncio
    import engine
    need(request, "admin")
    _on()
    d = await request.json()
    per = {}
    for it in d.get("items") or []:
        if not it.get("new") or not str(it["new"]).startswith(("http://", "https://")):
            continue
        per.setdefault(it["dev"], []).append(it)

    def run():
        log = []
        for dev, its in per.items():
            try:
                hooks = {h["id"]: h for h in (BUS.rpc(dev, "Webhook.List", None, 6) or {}).get("hooks") or []}
                engine.backup_device(dev)
            except Exception as e:
                log.append({"dev": dev, "name": dev_name(dev), "ok": False, "err": f"Lesen/Sichern: {e}"})
                continue
            for hid in {it["id"] for it in its}:
                h = hooks.get(hid)
                if not h:
                    continue
                urls = list(h.get("urls") or [])
                for it in its:
                    if it["id"] == hid and 0 <= int(it.get("idx", -1)) < len(urls) and urls[int(it["idx"])] == it["url"]:
                        urls[int(it["idx"])] = it["new"]
                if urls == h.get("urls"):
                    continue
                try:
                    BUS.rpc(dev, "Webhook.Update", {"id": hid, "urls": urls}, 6)
                    log.append({"dev": dev, "name": dev_name(dev), "ok": True, "hook": h.get("name") or h.get("event")})
                except Exception as e:
                    log.append({"dev": dev, "name": dev_name(dev), "ok": False, "err": str(e)[:120]})
        return log
    return {"log": await asyncio.to_thread(run)}


# ======================= Statische IPs an den Geraeten =======================
def _sta_modes(c):
    """WiFi.GetConfig → {sta|sta1: {...}} der eingeschalteten WLAN-Zugaenge."""
    out = {}
    for k in ("sta", "sta1"):
        s = (c or {}).get(k) or {}
        if not s or not s.get("ipv4mode") or (k == "sta1" and not s.get("enable")):
            continue
        out[k] = {"mode": s.get("ipv4mode"), "ip": s.get("ip") or "", "ssid": s.get("ssid") or "",
                  "gw": s.get("gw") or "", "dns": s.get("nameserver") or ""}
    return out


def _dev_row(dev):
    r = q("SELECT mac, ip FROM devices WHERE id=?", (dev,), one=True)
    return {"mac": norm_mac(r["mac"]), "ip": r["ip"]} if r else {"mac": "", "ip": None}


def ipmode_scan():
    n = _net()
    devs = _hook_devs()

    def one(dev):
        try:
            return dev, BUS.rpc(dev, "WiFi.GetConfig", None, 6) or {}, None
        except Exception as e:
            return dev, None, str(e)
    items, errors = [], []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        for dev, c, err in ex.map(one, devs):
            if err:
                if "not found" not in err.lower() and "-114" not in err:
                    errors.append({"dev": dev, "name": dev_name(dev), "err": err[:120]})
                continue
            row = _dev_row(dev)
            for k, s in _sta_modes(c).items():
                ip = s["ip"] if s["mode"] == "static" else (row["ip"] or "")
                items.append({"dev": dev, "name": dev_name(dev), "mac": row["mac"], "mac_f": mac_fmt(row["mac"]),
                              "sta": k, **s, "cur": row["ip"], "in_net": _in(ip, n)})
    items.sort(key=lambda x: (x["mode"] != "static", x["name"].lower()))
    return {"items": items, "errors": errors, "scanned": len(devs),
            "static": sum(1 for x in items if x["mode"] == "static")}


def _reserve(mac, ip):
    """Feste Adresse fuer mac sicherstellen (vorhandene Reservierung hat Vorrang). → Adresse oder Fehlertext."""
    cur = q("SELECT ip FROM dhcp_res WHERE mac=?", (mac,), one=True)
    if cur:
        return cur["ip"], None
    o = q("SELECT mac FROM dhcp_res WHERE ip=?", (ip,), one=True)
    if o:
        return None, f"{ip} ist schon fest für {mac_fmt(o['mac'])}"
    q("INSERT INTO dhcp_res(mac, ip, name, auto, created) VALUES(?,?,'',1,?)", (mac, ip, time.time()))
    return ip, None


@router.get("/api/dhcp/ipmode")
async def api_ipmode(request: Request):
    import asyncio
    need(request, "admin")
    _on()
    return await asyncio.to_thread(ipmode_scan)


@router.post("/api/dhcp/ipmode")
async def api_ipmode_fix(request: Request):
    """{items: [{dev, sta}], force} – Geraete von statischer IP auf DHCP umstellen.
    Vorher: Sicherung + feste Adresse (die bisherige statische) in Pagurus, damit sich nichts verschiebt."""
    import asyncio
    import engine
    need(request, "admin")
    _on()
    d = await request.json()
    st = state()
    active = bool(st) and time.time() - st.get("ts", 0) < 90 and st.get("active")
    if not active and not d.get("force"):
        raise HTTPException(409, "Pagurus-DHCP ist nicht aktiv. Erst auf Aktiv stellen, sonst vergibt der bisherige "
                                 "DHCP-Server womöglich andere Adressen.")
    n = _net()
    per = {}
    for it in d.get("items") or []:
        if it.get("dev") and it.get("sta") in ("sta", "sta1"):
            per.setdefault(it["dev"], set()).add(it["sta"])

    def run():
        log, go = [], []
        for dev, stas in per.items():
            name = dev_name(dev)
            try:
                c = BUS.rpc(dev, "WiFi.GetConfig", None, 6) or {}
            except Exception as e:
                log.append({"dev": dev, "name": name, "ok": False, "err": f"Lesen: {str(e)[:100]}"})
                continue
            modes = _sta_modes(c)
            todo = {k: modes[k] for k in stas if k in modes and modes[k]["mode"] == "static"}
            if not todo:
                log.append({"dev": dev, "name": name, "ok": True, "msg": "schon DHCP"})
                continue
            mac = _dev_row(dev)["mac"]
            ip = (todo.get("sta") or next(iter(todo.values())))["ip"]
            fixed = None
            if not (mac and _in(ip, n)) and not d.get("force"):
                log.append({"dev": dev, "name": name, "ok": False,
                            "err": f"{ip or '?'} liegt nicht im Netz {n} – Gerät bekäme eine neue Adresse"})
                continue
            try:
                engine.backup_device(dev)
            except Exception as e:
                log.append({"dev": dev, "name": name, "ok": False, "err": f"Sichern: {str(e)[:100]}"})
                continue
            if mac and _in(ip, n):
                fixed, err = _reserve(mac, ip)
                if err:
                    log.append({"dev": dev, "name": name, "ok": False, "err": err})
                    continue
            go.append((dev, name, todo, fixed))
        if go:
            write_config()
            time.sleep(4)                       # Dienst liest die neuen festen Adressen ein
        for dev, name, todo, fixed in go:
            try:
                BUS.rpc(dev, "WiFi.SetConfig", {"config": {k: {"ipv4mode": "dhcp"} for k in todo}}, 8)
                log.append({"dev": dev, "name": name, "ok": True, "ip": fixed,
                            "msg": f"auf DHCP, feste Adresse {fixed}" if fixed else "auf DHCP"})
            except Exception as e:
                log.append({"dev": dev, "name": name, "ok": False, "err": str(e)[:120]})
        return log
    res = await asyncio.to_thread(run)
    out = view()
    out["ipmode_log"] = res
    return out
