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
- Mehrere Netze (ab 1.85.0): neben dem Hauptnetz (Setting dhcp) weitere Netze/VLANs (Setting dhcp_nets) mit
  eigener Betriebsart, Bereich, Gateway, Lease-Dauer und festen Adressen (dhcp_res.scope). Der Dienst braucht dafuer
  eine Karte im Netz (zweites macvlan-Bein, docker-compose.dhcp2.yml) oder ein DHCP-Relay im Router.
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
from datetime import datetime, timezone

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
HOOK_SKIP = ("fritz-", "wiz-", "denon-", "victron-", "elevate-", "tuya", "nuki", "blu-", "shellyblu", "zb-", "rtl-")
DEFAULTS = {"mode": "off", "iface": "", "net": "", "gateway": "", "pool": "", "dns": "", "domain": "lan",
            "lease_h": 24, "upstream": "", "dns_on": True, "probe": True, "auto_fix": True, "server_ip": "",
            "dns2": False, "ntp_opt": True, "name": "Gerätenetz"}
# weitere Netze (Setting dhcp_nets, Liste): nur die Werte eines Bereichs, der Rest (Domain, DNS weiter an …) gilt fuer alle
NET_DEFAULTS = {"key": "", "name": "", "mode": "off", "iface": "", "net": "", "gateway": "", "pool": "", "dns": "",
                "lease_h": 24, "ntp_opt": True, "relay": False}
SCOPE_KEYS = ("name", "mode", "iface", "net", "gateway", "pool", "dns", "lease_h", "ntp_opt", "relay")
GLOBAL_KEYS = ("domain", "upstream", "dns_on", "probe", "auto_fix", "dns2")


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "DHCP/DNS ist abgeschaltet (DHCP=1 in der .env)")


def init_db():
    """Feste Adressen je Netz: Schluessel (mac, scope). Alte Tabelle (nur mac) wird einmalig umgebaut."""
    new = """CREATE TABLE IF NOT EXISTS dhcp_res(mac TEXT, scope TEXT DEFAULT '', ip TEXT UNIQUE, name TEXT DEFAULT '',
             note TEXT DEFAULT '', auto INTEGER DEFAULT 0, created REAL, PRIMARY KEY(mac, scope))"""
    cols = [r["name"] for r in q("PRAGMA table_info(dhcp_res)")]
    if cols and "scope" not in cols:
        q("ALTER TABLE dhcp_res RENAME TO dhcp_res_v1")
    q(new)
    if q("SELECT name FROM sqlite_master WHERE type='table' AND name='dhcp_res_v1'"):
        q("INSERT OR IGNORE INTO dhcp_res(mac, scope, ip, name, note, auto, created) "
          "SELECT mac, '', ip, name, note, auto, created FROM dhcp_res_v1")
        q("DROP TABLE dhcp_res_v1")


def rk(mac, key):
    """Schluessel wie im Dienst: Hauptnetz = MAC, weitere Netze mac@netz."""
    return mac if not key else f"{mac}@{key}"


def rk_split(k):
    m, _, key = str(k).partition("@")
    return m, key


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
        import adopt
        ad = adopt.cfg()["nets"]
        m = re.search(r"\d+\.\d+\.\d+\.\d+/\d+", ad)
        c["net"] = m.group(0) if m else ""
    return c


def extra_nets():
    out = []
    for x in setting("dhcp_nets") or []:
        if isinstance(x, dict) and x.get("key"):
            d = dict(NET_DEFAULTS)
            d.update(x)
            out.append(d)
    return out


def scopes(c=None):
    """Alle Netze: [0] Hauptnetz (key ""), dann die weiteren. Jedes mit _n = ip_network oder None."""
    c = c or cfg()
    main = {k: c.get(k) for k in SCOPE_KEYS}
    main.update(key="", name=c.get("name") or "Gerätenetz", relay=False, server_ip=c.get("server_ip") or "")
    out = [main] + extra_nets()
    for sc in out:
        try:
            sc["_n"] = ipaddress.ip_network(sc["net"], strict=False) if sc.get("net") else None
        except ValueError:
            sc["_n"] = None
    return out


def scope_of(ip, scs=None):
    """key des Netzes, in dem ip liegt, sonst None."""
    for sc in scs or scopes():
        if _in(ip, sc["_n"]):
            return sc["key"]
    return None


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
    """mac@netz -> [Namen]. Reihenfolge: selbst gesetzter Name, Geraetename, DHCP-Hostname; dazu Geraete-ID.
    Ein Geraet mit festen Adressen in zwei Netzen bekommt im zweiten einen eigenen Namen (name-2)."""
    used, out = {"cloud", "pagurus", "pagurus-dhcp"}, {}
    rows = sorted(res, key=lambda r: (not r["name"], bool(r.get("scope")), r["created"] or 0))
    for r in rows:
        m, d, k = r["mac"], devs.get(r["mac"]), rk(r["mac"], r.get("scope") or "")
        base = label(r["name"]) or (label(d["name"]) if d and d["name"] else "") or \
            label((leases.get(k) or {}).get("host")) or (label(d["id"]) if d else "") or f"geraet-{m[-6:]}"
        n, i = base, 2
        while n in used:
            n, i = f"{base}-{i}", i + 1
        used.add(n)
        out[k] = [n]
        if d:
            alias = label(d["id"])
            if alias and alias not in used:
                used.add(alias)
                out[k].append(alias)
    return out


def _res_rows():
    return [dict(r) for r in q("SELECT * FROM dhcp_res ORDER BY ip")]


def auto_fix(c=None, st=None):
    """Feste Adresse fuer jedes Cloud-Geraet in einem der Netze (aktuelle IP), sofern frei. → Anzahl neuer Eintraege."""
    c = c or cfg()
    scs = scopes(c)
    if not any(sc["_n"] for sc in scs):
        return 0
    st = st or state()
    leases = st.get("leases") or {}
    taken = {r["ip"]: r["mac"] for r in q("SELECT mac, ip FROM dhcp_res")}
    have = {(r["mac"], r["scope"] or "") for r in q("SELECT mac, scope FROM dhcp_res")}
    gws = {sc.get("gateway") for sc in scs}
    new = 0
    # online zuerst: ein Offline-Geraet mit veralteter IP darf einem aktiven nicht die Adresse wegnehmen
    for m, d in sorted(_devices().items(), key=lambda x: not x[1]["online"]):
        cand = d["ip"]
        key = scope_of(cand, scs)
        lb = [(k, l) for k, l in leases.items() if rk_split(k)[0] == m and l.get("state") == "bound"
              and l.get("exp", 0) > time.time()]
        if lb:                                              # aktuelle Lease zaehlt vor der Geraete-IP
            cand = lb[0][1].get("ip")
            key = scope_of(cand, scs)
        if key is None or (m, key) in have:
            continue
        if not d["online"] and not lb:
            continue
        if cand in taken or cand in gws:
            continue
        q("INSERT OR IGNORE INTO dhcp_res(mac, scope, ip, name, auto, created) VALUES(?,?,?,?,?,?)",
          (m, key, cand, "", 1, time.time()))
        taken[cand] = m
        have.add((m, key))
        new += 1
    return new


def _pool_of(sc):
    n = sc["_n"]
    try:
        return _pool(sc["pool"], n) if sc.get("pool") else ([[str(n.network_address + 100),
                                                               str(n.network_address + 199)]]
                                                             if n and n.prefixlen <= 24 else [])
    except ValueError:
        return []


def write_config(force_probe=False):
    """data/net/config.json fuer den DHCP-Dienst schreiben (nur bei Aenderung, Zaehler rev).
    Hauptnetz auf oberster Ebene (wie bis 1.84 – ein aelterer Dienst arbeitet damit weiter), weitere unter scopes."""
    c = cfg()
    scs = scopes(c)
    n = scs[0]["_n"]
    st = state()
    sst = st.get("scopes") or {}
    res = _res_rows()
    devs = _devices()
    names = _names(res, devs, st.get("leases") or {})
    server_ip = c.get("server_ip") or st.get("server_ip") or ""
    dns = _ips(c.get("dns")) if c.get("dns") else []
    upstream = _ips(c.get("upstream")) if c.get("upstream") else ([c["gateway"]] if c.get("gateway") else [])
    if not dns and c.get("dns2") and upstream and server_ip:
        dns = [server_ip, upstream[0]]                      # zweiter DNS fuer den Notfall (ohne eigene Namen)
    cloud_ip = os.environ.get("PUBLIC_BROKER", "").split(":")[0].strip()
    cloud_ip = cloud_ip if re.match(r"^\d+\.\d+\.\d+\.\d+$", cloud_ip) else server_ip
    records = [{"name": "cloud", "ip": cloud_ip}, {"name": "pagurus", "ip": cloud_ip}] if cloud_ip else []
    if server_ip:
        records.append({"name": "pagurus-dhcp", "ip": server_ip})

    def rlist(key, net):
        return [{"mac": r["mac"], "ip": r["ip"], "names": names.get(rk(r["mac"], key), [])}
                for r in res if (r["scope"] or "") == key and _in(r["ip"], net)]
    out = {"mode": c["mode"], "iface": c["iface"], "net": str(n) if n else "", "gateway": c.get("gateway") or "",
           "pool": _pool_of(scs[0]), "dns": dns, "domain": label(c.get("domain")) or "lan", "name": scs[0]["name"],
           "lease": int(float(c.get("lease_h") or 24) * 3600), "upstream": upstream, "dns_on": bool(c["dns_on"]),
           "probe": bool(c["probe"]), "server_ip": c.get("server_ip") or "",
           "reservations": rlist("", n),
           "records": records, "seed": setting("dhcp_seed") or [], "probe_req": setting("dhcp_probe_req", 0),
           "ntp": [server_ip] if c.get("ntp_opt", True) and server_ip and (st.get("ntp") or {}).get("listen") else [],
           "scopes": []}
    for sc in scs[1:]:
        sip = (sst.get(sc["key"]) or {}).get("server_ip") or ""
        sdns = _ips(sc.get("dns")) if sc.get("dns") else []
        if not sdns and c.get("dns2") and upstream and sip:
            sdns = [sip, upstream[0]]
        out["scopes"].append({
            "key": sc["key"], "name": sc["name"], "mode": sc["mode"], "iface": sc.get("iface") or "",
            "net": str(sc["_n"]) if sc["_n"] else "", "gateway": sc.get("gateway") or "", "pool": _pool_of(sc),
            "dns": sdns, "lease": int(float(sc.get("lease_h") or 24) * 3600), "relay": bool(sc.get("relay")),
            "ntp_self": bool(sc.get("ntp_opt", True)), "reservations": rlist(sc["key"], sc["_n"])})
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


def _scope_states(st):
    """key -> Zustand je Netz aus state.json (aelterer Dienst: nur Hauptnetz auf oberster Ebene)."""
    sst = dict(st.get("scopes") or {})
    if "" not in sst and st:
        sst[""] = {k: st.get(k) for k in ("mode", "iface", "iface_eff", "server_ip", "block", "active", "probe",
                                          "stats", "dhcp_err")}
    return sst


def _check(c, st):
    """Meldungen: fremder DHCP-Server blockiert, Dienst laeuft nicht."""
    now = time.time()
    scs = scopes(c)
    sst = _scope_states(st)
    multi = len(scs) > 1
    for sc in scs:
        k = "block" + sc["key"]
        blk = (sst.get(sc["key"]) or {}).get("block")
        if sc["mode"] == "on" and blk:
            if _alerted.get(k) != blk:
                _alerted[k] = blk
                alert("cloud", "net", f"{blk}" + (f" (Netz {sc['name']})" if multi else "") +
                      " – Pagurus-DHCP vergibt dort keine Adressen, bis er aus ist.")
        else:
            _alerted.pop(k, None)
    # Neuer fremder DHCP-Server (auch beim Mitlesen): einmal je Server und Netz melden. Beim ersten Mal gelten die
    # gerade gesehenen als bekannt (z. B. Technitium vor dem Umstieg), damit nur wirklich neue gemeldet werden.
    fr = {fk: f for fk, f in (st.get("foreign") or {}).items()
          if isinstance(f, dict) and now - float(f.get("seen") or 0) < 300}
    modes = {sc["key"]: sc["mode"] for sc in scs}
    if any(m in ("on", "watch") for m in modes.values()) and st:
        known = setting("dhcp_foreign_known")
        new = [fk for fk in fr if fk not in (known or [])]
        if known is None or new:
            set_setting("dhcp_foreign_known", sorted(set(known or []) | set(fr)))
        if known is not None:
            for fk in new:
                ip, key = rk_split(fk)
                if modes.get(key) != "watch":                # bei „on“ meldet das schon die Sperre oben
                    continue
                nm = next((sc["name"] for sc in scs if sc["key"] == key), key)
                alert("cloud", "net", f"Fremder DHCP-Server im Netz{' ' + nm if multi else ''}: {ip}" +
                      (f" ({fr[fk]['via']})" if fr[fk].get("via") else ""))
    dead = any(m in ("on", "watch") for m in modes.values()) and (not st or now - st.get("ts", 0) > 150)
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


def active_scopes(st=None):
    """keys der Netze, in denen Pagurus gerade Adressen vergibt."""
    st = st if st is not None else state()
    if not st or time.time() - st.get("ts", 0) > 90:
        return set()
    return {k for k, x in _scope_states(st).items() if x.get("active")}


# ======================= Ansicht =======================
def view():
    c, st = cfg(), state()
    scs = scopes(c)
    sst = _scope_states(st)
    now = time.time()
    leases, watch = st.get("leases") or {}, st.get("watch") or {}
    res = {rk(r["mac"], r["scope"] or ""): r for r in _res_rows()}
    devs = _devices()
    names = _names(list(res.values()), devs, leases)
    keys = {sc["key"] for sc in scs}
    rows = []
    by_ip = {}
    for sc in scs:
        n, key = sc["_n"], sc["key"]
        ks = {k for k, r in res.items() if (r["scope"] or "") == key} | \
            {k for k, l in leases.items() if rk_split(k)[1] == key and l.get("state") in ("bound", "offer")
             and l.get("exp", 0) > now} | \
            {k for k, w in watch.items() if rk_split(k)[1] == key and now - w.get("seen", 0) < 7 * 86400} | \
            {rk(m, key) for m, d in devs.items() if _in(d["ip"], n)}
        for k in ks:
            m = rk_split(k)[0]
            r, l, w, d = res.get(k), leases.get(k) or {}, watch.get(k) or {}, devs.get(m)
            cur = l.get("ip") if l.get("exp", 0) > now and l.get("state") == "bound" else None
            cur = cur or (d["ip"] if d and _in(d["ip"], n) else None) or w.get("ip")
            row = {"rk": k, "scope": key, "mac": m, "mac_f": mac_fmt(m), "ip": cur, "fixed": r["ip"] if r else None,
                   "auto": bool(r and r["auto"]), "name": (r or {}).get("name") or "",
                   "dns": names.get(k, []), "dev": d["id"] if d else None, "dev_name": dev_name(d["id"]) if d else "",
                   "online": bool(d and d["online"]), "host": l.get("host") or w.get("host") or "",
                   "vendor": l.get("vendor") or w.get("vendor") or "", "lease": l.get("state") if l else None,
                   "exp": l.get("exp"), "seen": max(l.get("seen") or 0, w.get("seen") or 0) or None,
                   "sid": w.get("sid"), "via": l.get("via"), "orphan": bool(r and not _in(r["ip"], n))}
            row["move"] = bool(r and cur and cur != r["ip"])
            # Offline-Geraet ohne Lease: IP ist nur die zuletzt bekannte – zaehlt nicht als doppelt
            row["stale"] = bool(d and not d["online"] and not l.get("state") == "bound" and not w and cur == d["ip"])
            if cur and not row["stale"]:
                by_ip.setdefault(cur, []).append(k)
            rows.append(row)
    for k, r in res.items():                               # feste Adressen eines geloeschten Netzes
        if (r["scope"] or "") not in keys:
            rows.append({"rk": k, "scope": r["scope"], "mac": r["mac"], "mac_f": mac_fmt(r["mac"]), "ip": None,
                         "fixed": r["ip"], "auto": bool(r["auto"]), "name": r["name"] or "", "dns": [],
                         "dev": None, "dev_name": "", "online": False, "host": "", "vendor": "", "lease": None,
                         "exp": None, "seen": None, "sid": None, "via": None, "orphan": True, "move": False,
                         "stale": False})
    for row in rows:
        row["dup"] = bool(row["ip"] and len(by_ip.get(row["ip"], [])) > 1)
    rows.sort(key=lambda x: tuple(int(p) for p in (x["fixed"] or x["ip"] or "999.0.0.0").split(".")))
    alive = bool(st) and now - st.get("ts", 0) < 90
    tech = setting("technitium") or {}
    tscopes = dict(tech.get("scopes") or {})
    if tech.get("scope"):
        tscopes[""] = tech["scope"]
    nets = []
    for sc in scs:
        x = sst.get(sc["key"]) or {}
        fo = {rk_split(fk)[0]: f for fk, f in (st.get("foreign") or {}).items() if rk_split(fk)[1] == sc["key"]}
        nets.append({"key": sc["key"], "name": sc["name"], "cfg": {k: v for k, v in sc.items() if not k.startswith("_")},
                     "known": sc["key"] in sst, "state": {**{k: x.get(k) for k in (
                         "iface_eff", "server_ip", "block", "active", "probe", "stats", "dhcp_err")}, "foreign": fo},
                     "tech_scope": tscopes.get(sc["key"], ""),
                     "n_fixed": sum(1 for r in res.values() if (r["scope"] or "") == sc["key"])})
    return {"enabled": ENABLED, "cfg": c, "alive": alive, "nets": nets, "state": {
        k: st.get(k) for k in ("ver", "ts", "started", "mode", "iface", "iface_eff", "block", "active", "server_ip", "ifaces",
                               "foreign", "probe", "dns", "dhcp_err", "stats", "names", "cfg_rev", "pkt_err")},
        "ntp": {**{k: (st.get("ntp") or {}).get(k) for k in ("q", "listen", "err")},
                "clients": len((st.get("ntp") or {}).get("clients") or {}), "server": ntp_server()},
        "log": (st.get("log") or [])[-40:][::-1], "rows": rows, "domain": label(c.get("domain")) or "lan",
        "technitium": {"url": tech.get("url", ""), "token_set": bool(tech.get("token")),
                       "scope": tech.get("scope", ""), "scopes": tscopes},
        "seed": len(setting("dhcp_seed") or [])}


# ======================= API =======================
@router.get("/api/dhcp")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False}
    return view()


def _ver(v):
    try:
        return tuple(int(x) for x in str(v or "0").split(".")[:3])
    except ValueError:
        return (0,)


def _apply_scope(sc, d, c, others):
    """Werte eines Netzes aus d uebernehmen (prueft Netz/Gateway/Bereich/Betriebsart). sc wird veraendert."""
    if "name" in d:
        sc["name"] = re.sub(r"\s+", " ", str(d["name"] or "")).strip()[:40] or sc.get("name") or "Netz"
    if "net" in d:
        sc["net"] = str(ipaddress.ip_network(str(d["net"]).strip(), strict=False)) if str(d["net"]).strip() else ""
    try:
        n = ipaddress.ip_network(sc["net"], strict=False) if sc.get("net") else None
    except ValueError:
        n = None
    if n:
        for o in others:
            if o["_n"] and o["_n"].overlaps(n):
                raise ValueError(f"Netz {n} überschneidet sich mit {o['name']} ({o['_n']})")
    for k in ("gateway", "server_ip"):
        if k in d and (k == "gateway" or not sc.get("key")):
            v = str(d[k] or "").strip()
            if v and not _in(v, n) and k == "gateway":
                raise ValueError(f"Gateway {v} liegt nicht im Netz {n}")
            sc[k] = str(ipaddress.IPv4Address(v)) if v else ""
    if "pool" in d:
        _pool(d["pool"], n)
        sc["pool"] = str(d["pool"] or "").strip()
    if "dns" in d:
        _ips(d["dns"])
        sc["dns"] = str(d["dns"] or "").strip()
    if "lease_h" in d:
        sc["lease_h"] = max(0.1, min(24 * 30, float(str(d["lease_h"]).replace(",", "."))))
    if "iface" in d:
        sc["iface"] = re.sub(r"[^A-Za-z0-9_.@-]", "", str(d["iface"] or ""))[:15]
    for k in ("ntp_opt", "relay"):
        if k in d and (k != "relay" or sc.get("key")):
            sc[k] = bool(d[k])
    if "mode" in d:
        if d["mode"] not in ("off", "watch", "on"):
            raise ValueError("Betriebsart: off, watch oder on")
        if d["mode"] == "on":
            if not n or not sc.get("gateway"):
                raise ValueError("Erst Netz und Gateway eintragen")
            st = state()
            if not st or time.time() - st.get("ts", 0) > 90:
                raise ValueError("Der DHCP-Dienst läuft nicht (Container pagurus-dhcp starten)")
            if sc.get("key") and _ver(st.get("ver")) < (1, 2, 0):
                raise ValueError("Der DHCP-Dienst ist zu alt für mehrere Netze – in PuTTY im Ordner cloud: "
                                 "docker compose up -d --build dhcp")
            ifs = [x for x in st.get("ifaces") or [] if x.get("ip") and _in(x["ip"], n)]
            if not ifs and not sc.get("server_ip") and not sc.get("relay"):
                raise ValueError(f"Der DHCP-Dienst hat keine Adresse im Netz {n} – zweites Bein einrichten "
                                 "(DHCP2_PARENT/DHCP2_IP in der .env) oder „Anfragen per DHCP-Relay“ setzen")
        sc["mode"] = d["mode"]
    return sc


@router.post("/api/dhcp/config")
async def api_cfg(request: Request):
    """Einstellungen speichern. {scope: key} waehlt das Netz (leer = Hauptnetz); Domain, DNS weiter an und die
    Optionen DNS/Pruefung/Automatik/zweiter DNS gelten immer fuer alle Netze."""
    need(request, "admin")
    _on()
    d = await request.json()
    c = cfg()
    key = str(d.get("scope") or "")
    try:
        if "domain" in d:
            c["domain"] = ".".join(label(x) for x in str(d["domain"]).split(".") if label(x)) or "lan"
        if "upstream" in d:
            _ips(d["upstream"])
            c["upstream"] = str(d["upstream"] or "").strip()
        for k in ("dns_on", "probe", "auto_fix", "dns2"):
            if k in d:
                c[k] = bool(d[k])
        scs = scopes(c)
        if not key:
            sc = {k: c.get(k) for k in DEFAULTS}
            _apply_scope(sc, d, c, scs[1:])
            c.update({k: sc[k] for k in DEFAULTS if k in sc and k not in GLOBAL_KEYS})
            set_setting("dhcp", c)
        else:
            nets = extra_nets()
            sc = next((x for x in nets if x["key"] == key), None)
            if not sc:
                raise ValueError("Netz nicht gefunden")
            _apply_scope(sc, d, c, [x for x in scs if x["key"] != key])
            set_setting("dhcp", c)
            set_setting("dhcp_nets", nets)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    if c.get("auto_fix"):
        auto_fix(c)
    write_config()
    return view()


@router.post("/api/dhcp/nets")
async def api_net_add(request: Request):
    """Weiteres Netz anlegen: {name, net, gateway?, pool?} → Betriebsart „aus“."""
    need(request, "admin")
    _on()
    d = await request.json()
    nets = extra_nets()
    used = {x["key"] for x in nets}
    i = 2
    while f"n{i}" in used:
        i += 1
    sc = dict(NET_DEFAULTS)
    sc.update(key=f"n{i}", name=f"Netz {i}")
    try:
        if not str(d.get("net") or "").strip():
            raise ValueError("Netz angeben, z. B. 192.168.5.0/24")
        _apply_scope(sc, {k: v for k, v in d.items() if k in ("name", "net", "gateway", "pool", "lease_h", "dns")},
                     cfg(), scopes())
        if not sc.get("gateway"):
            n = ipaddress.ip_network(sc["net"], strict=False)
            sc["gateway"] = str(n.network_address + 1)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    nets.append(sc)
    set_setting("dhcp_nets", nets)
    write_config()
    out = view()
    out["new_key"] = sc["key"]
    return out


@router.delete("/api/dhcp/nets/{key}")
def api_net_del(key: str, request: Request):
    """Netz entfernen (samt festen Adressen dort). Der Dienst hoert dort sofort auf."""
    need(request, "admin")
    _on()
    if not key:
        raise HTTPException(400, "Das Hauptnetz lässt sich nicht entfernen")
    nets = [x for x in extra_nets() if x["key"] != key]
    set_setting("dhcp_nets", nets)
    q("DELETE FROM dhcp_res WHERE scope=?", (key,))
    t = setting("technitium") or {}
    if key in (t.get("scopes") or {}):
        t["scopes"].pop(key, None)
        set_setting("technitium", t)
    write_config()
    return view()


@router.post("/api/dhcp/res")
async def api_res(request: Request):
    """Feste Adresse anlegen/aendern: {mac, ip, name, scope?}. Das Netz ergibt sich aus der Adresse; scope = Netz der
    bisherigen Zeile (beim Aendern in ein anderes Netz wird sie dorthin verschoben). Leerer ip-Wert = nur Name."""
    need(request, "admin")
    _on()
    d = await request.json()
    m = norm_mac(d.get("mac"))
    if not m:
        raise HTTPException(400, "MAC-Adresse ungültig")
    scs = scopes()
    move = "scope" in d                                     # bestehende Zeile (mac, scope) aendern/verschieben
    old_key = str(d.get("scope") or "")
    cur = q("SELECT * FROM dhcp_res WHERE mac=? AND scope=?", (m, old_key), one=True) if move else None
    ip = str(d.get("ip") or (cur["ip"] if cur else "")).strip()
    key = scope_of(ip, scs)
    if not move and key is not None:                       # neu: nur die Zeile im Netz der Adresse zaehlt
        old_key = key
        cur = q("SELECT * FROM dhcp_res WHERE mac=? AND scope=?", (m, key), one=True)
    if key is None:
        raise HTTPException(400, "Adresse muss in einem der Netze liegen: " +
                            ", ".join(str(sc["_n"]) for sc in scs if sc["_n"]))
    sc = next(x for x in scs if x["key"] == key)
    n = sc["_n"]
    if ip == sc.get("gateway") or ip in (str(n.network_address), str(n.broadcast_address)):
        raise HTTPException(400, "Adresse nicht verwendbar (Gateway/Netz/Broadcast)")
    o = q("SELECT mac FROM dhcp_res WHERE ip=? AND NOT (mac=? AND scope=?)", (ip, m, old_key), one=True)
    if o:
        raise HTTPException(409, f"{ip} ist schon fest für {mac_fmt(o['mac'])}")
    name = label(d.get("name")) if "name" in d else (cur["name"] if cur else "")
    if name:
        clash = [r for r in q("SELECT mac, scope, name FROM dhcp_res") if label(r["name"]) == name
                 and not (r["mac"] == m and (r["scope"] or "") in (old_key, key))]
        if clash:
            raise HTTPException(409, f"Name {name} ist schon vergeben")
    if cur and old_key != key:
        q("DELETE FROM dhcp_res WHERE mac=? AND scope=?", (m, old_key))
    q("DELETE FROM dhcp_res WHERE mac=? AND scope=? AND ip!=?", (m, key, ip))
    q("INSERT INTO dhcp_res(mac, scope, ip, name, auto, created) VALUES(?,?,?,?,0,?) "
      "ON CONFLICT(mac, scope) DO UPDATE SET ip=excluded.ip, name=excluded.name, auto=0",
      (m, key, ip, name, time.time()))
    write_config()
    return view()


@router.delete("/api/dhcp/res/{mac}")
def api_res_del(mac: str, request: Request, scope: str = ""):
    need(request, "admin")
    _on()
    m, key = rk_split(mac)
    key = key or scope or ""
    q("DELETE FROM dhcp_res WHERE mac=? AND scope=?", (norm_mac(m), key))
    c = cfg()
    if c.get("auto_fix") and norm_mac(m) in _devices():   # Cloud-Geraet: kaeme sofort wieder → Automatik aus
        c["auto_fix"] = False
        set_setting("dhcp", c)
    write_config()
    return view()


@router.post("/api/dhcp/fix")
async def api_fix(request: Request):
    """Aktuelle Adressen fest machen: {macs: [mac bzw. mac@netz …]} oder {all: true, scope?} (alle Geraete mit Lease
    bzw. bekannter IP, mit scope nur in diesem Netz)."""
    need(request, "admin")
    _on()
    d = await request.json()
    v = view()
    want = set()
    for x in d.get("macs") or []:
        m, key = rk_split(x)
        want.add(rk(norm_mac(m), key))
    only = d.get("scope")
    n = 0
    for r in v["rows"]:
        if r["fixed"] or not r["ip"] or r.get("orphan"):
            continue
        if not ((d.get("all") and (only is None or r["scope"] == only)) or r["rk"] in want):
            continue
        if q("SELECT 1 FROM dhcp_res WHERE ip=?", (r["ip"],), one=True):
            continue
        q("INSERT OR IGNORE INTO dhcp_res(mac, scope, ip, name, auto, created) VALUES(?,?,?,?,0,?)",
          (r["mac"], r["scope"], r["ip"], "", time.time()))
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
    s = str(s or "").strip()
    utc = s.endswith("Z")                                   # Technitium 13+: ISO mit Z = UTC, nicht Ortszeit
    for f in ("%m/%d/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s.rstrip("Z").split(".")[0], f)
            return (dt.replace(tzinfo=timezone.utc) if utc else dt).timestamp()
        except ValueError:
            continue
    return time.time() + 86400


def _tech_name(key, t=None):
    t = t if t is not None else (setting("technitium") or {})
    return t.get("scope") if not key else (t.get("scopes") or {}).get(key)


@router.post("/api/dhcp/technitium")
async def api_tech(request: Request):
    """{url, token, action: save|test|import|disable|enable, scope: key des Netzes (leer = Hauptnetz)}"""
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
    key = str(d.get("scope") or "")
    sc = next((x for x in scopes() if x["key"] == key), None)
    try:
        if not sc:
            raise ValueError("Netz nicht gefunden")
        if act == "import":
            res = await asyncio.to_thread(tech_import, key)
            out = view()
            out["import"] = res
            return out
        if act in ("disable", "enable"):
            name = _tech_name(key, t)
            if not name:
                s, _ = await asyncio.to_thread(_tech_scope, sc["_n"])
                name = s and s["name"]
            if not name:
                raise ValueError(f"Kein passender DHCP-Bereich im Technitium für {sc['_n'] or sc['name']}")
            await asyncio.to_thread(_tech, f"/api/dhcp/scopes/{act}", {"name": name})
            if act == "disable":
                set_setting("dhcp_probe_req", int(setting("dhcp_probe_req", 0) or 0) + 1)
                write_config(force_probe=True)
            out = view()
            out["msg"] = f"DHCP-Bereich „{name}“ im Technitium " + ("abgeschaltet" if act == "disable" else "eingeschaltet")
            return out
        if act == "test":
            s, scopes_ = await asyncio.to_thread(_tech_scope, sc["_n"])
            out = view()
            out["msg"] = ("Verbunden. DHCP-Bereiche: " + ", ".join(f"{x['name']} ({'an' if x.get('enabled') else 'aus'})"
                                                                    for x in scopes_)) if scopes_ else "Verbunden, keine DHCP-Bereiche"
            if scopes_:
                out["msg"] += f" · passend zu {sc['name']}: " + (f"„{s['name']}“" if s and sc["_n"] else "keiner")
            return out
    except ValueError as e:
        raise HTTPException(400, str(e))
    return view()


def tech_import(key=""):
    """Bereich, Gateway, Lease-Dauer, Reservierungen und aktuelle Leases aus Technitium in das Netz key uebernehmen.
    Ist fuer ein weiteres Netz noch kein Netz eingetragen, nimmt es den Technitium-Bereich nicht automatisch –
    das Netz muss passen (Bereich == Netz)."""
    c = cfg()
    scs = scopes(c)
    sc = next((x for x in scs if x["key"] == key), None)
    if not sc:
        raise ValueError("Netz nicht gefunden")
    n = sc["_n"]
    if key and not n:
        raise ValueError("Erst das Netz eintragen (z. B. 192.168.5.0/24)")
    s, _ = _tech_scope(n)
    if not s:
        raise ValueError(f"Kein DHCP-Bereich für {n} im Technitium")
    sd = _tech("/api/dhcp/scopes/get", {"name": s["name"]})
    t = setting("technitium") or {}
    if key:
        t.setdefault("scopes", {})[key] = s["name"]
    else:
        t["scope"] = s["name"]
    set_setting("technitium", t)
    n = ipaddress.ip_network(f"{s['networkAddress']}/{s['subnetMask']}", strict=False)
    for o in scs:
        if o["key"] != key and o["_n"] and o["_n"].overlaps(n):
            raise ValueError(f"Bereich {n} überschneidet sich mit {o['name']}")
    vals = {"net": str(n)}
    if sd.get("routerAddress"):
        vals["gateway"] = sd["routerAddress"]
    if sd.get("startingAddress") and sd.get("endingAddress"):
        vals["pool"] = f"{sd['startingAddress']}-{sd['endingAddress']}"
    lt = (sd.get("leaseTimeDays") or 0) * 24 + (sd.get("leaseTimeHours") or 0) + (sd.get("leaseTimeMinutes") or 0) / 60
    if lt:
        vals["lease_h"] = round(min(lt, 24 * 7), 2)
    if not key:
        c.update(vals)
        dom = label(sd.get("domainName") or "")
        if dom and dom != "local":
            c["domain"] = dom
    else:
        nets = extra_nets()
        for x in nets:
            if x["key"] == key:
                x.update(vals)
        set_setting("dhcp_nets", nets)
    host = urllib.parse.urlsplit(t["url"] if "://" in t["url"] else "http://" + t["url"]).hostname
    if not c.get("upstream"):
        c["upstream"] = host if host and re.match(r"^\d+\.\d+\.\d+\.\d+$", host) else ",".join(sd.get("dnsServers") or [])
    set_setting("dhcp", c)
    added = skipped = 0
    for r in sd.get("reservedLeases") or []:
        m, ip = norm_mac(r.get("hardwareAddress")), r.get("address")
        if not m or not _in(ip, n):
            continue
        if q("SELECT 1 FROM dhcp_res WHERE (mac=? AND scope=?) OR ip=?", (m, key, ip), one=True):
            skipped += 1
            continue
        q("INSERT INTO dhcp_res(mac, scope, ip, name, note, auto, created) VALUES(?,?,?,?,?,0,?)",
          (m, key, ip, label((r.get("hostName") or "").split(".")[0]), str(r.get("comments") or "")[:80], time.time()))
        added += 1
    seed = [x for x in setting("dhcp_seed") or [] if not _in(x.get("ip"), n)]   # andere Netze behalten
    cnt = 0
    for l in _tech("/api/dhcp/leases/list").get("leases") or []:
        m, ip = norm_mac(l.get("hardwareAddress")), l.get("address")
        if not m or not _in(ip, n) or (l.get("scope") and l["scope"] != s["name"]):
            continue
        seed.append({"mac": m, "ip": ip, "exp": _tech_time(l.get("leaseExpires")),
                     "host": label((l.get("hostName") or "").split(".")[0])})
        cnt += 1
    set_setting("dhcp_seed", seed)
    if c.get("auto_fix"):
        auto_fix(c)
    write_config()
    sc2 = next((x for x in scopes() if x["key"] == key), {})
    return {"scope": s["name"], "enabled": bool(s.get("enabled")), "reserved": added, "skipped": skipped,
            "leases": cnt, "pool": sc2.get("pool"), "gateway": sc2.get("gateway"), "lease_h": sc2.get("lease_h"),
            "net": str(n), "name": sc2.get("name")}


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
    scs = scopes()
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
                        if scope_of(host, scs) is None:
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
    scs = scopes()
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
                key = scope_of(ip, scs)
                items.append({"dev": dev, "name": dev_name(dev), "mac": row["mac"], "mac_f": mac_fmt(row["mac"]),
                              "sta": k, **s, "cur": row["ip"], "in_net": key is not None, "scope": key})
    items.sort(key=lambda x: (x["mode"] != "static", x["name"].lower()))
    return {"items": items, "errors": errors, "scanned": len(devs),
            "static": sum(1 for x in items if x["mode"] == "static")}


def _reserve(mac, ip, key=""):
    """Feste Adresse fuer mac im Netz key sicherstellen (vorhandene hat Vorrang). → (Adresse, Fehlertext)."""
    cur = q("SELECT ip FROM dhcp_res WHERE mac=? AND scope=?", (mac, key), one=True)
    if cur:
        return cur["ip"], None
    o = q("SELECT mac FROM dhcp_res WHERE ip=?", (ip,), one=True)
    if o:
        return None, f"{ip} ist schon fest für {mac_fmt(o['mac'])}"
    q("INSERT INTO dhcp_res(mac, scope, ip, name, auto, created) VALUES(?,?,?,'',1,?)", (mac, key, ip, time.time()))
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
    act = active_scopes()
    if not act and not d.get("force"):
        raise HTTPException(409, "Pagurus-DHCP ist nicht aktiv. Erst auf Aktiv stellen, sonst vergibt der bisherige "
                                 "DHCP-Server womöglich andere Adressen.")
    scs = scopes()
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
            key = scope_of(ip, scs)
            if not (mac and key is not None) and not d.get("force"):
                log.append({"dev": dev, "name": name, "ok": False,
                            "err": f"{ip or '?'} liegt in keinem der Netze – Gerät bekäme eine neue Adresse"})
                continue
            if key is not None and key not in act and not d.get("force"):
                nm = next((x["name"] for x in scs if x["key"] == key), key)
                log.append({"dev": dev, "name": name, "ok": False,
                            "err": f"Pagurus-DHCP ist im Netz {nm} nicht aktiv"})
                continue
            try:
                engine.backup_device(dev)
            except Exception as e:
                log.append({"dev": dev, "name": name, "ok": False, "err": f"Sichern: {str(e)[:100]}"})
                continue
            if mac and key is not None:
                fixed, err = _reserve(mac, ip, key)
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
