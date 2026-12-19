# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Add-on VPN (WireGuard, BETA): Einstellungen → VPN, Clients mit QR-Code und .conf.

Der Dienst pagurus-wg (docker-compose.wg.yml, Host-Netz, NET_ADMIN) betreibt die Schnittstelle. Diese Seite haelt die
Einstellungen (Setting wg) und die Clients (Tabelle wg_peers), schreibt data/wg/config.json und liest
data/wg/state.json (Handshakes, Datenmenge, Modus kernel/userspace, Fehler).

Schluessel: der private Server-Schluessel liegt nur in data/wg/server.key und geht nie ueber die API raus. Den privaten
Schluessel eines Clients erzeugt die Cloud beim Anlegen, zeigt ihn genau einmal (QR + .conf) und speichert ihn nicht –
„Neue Konfiguration“ tauscht die Schluessel. Gespeichert werden nur der oeffentliche Schluessel und ggf. der PresharedKey.
Meldungen (Art „vpn“): Client verbunden / getrennt (abschaltbar).
DynDNS (ab 1.108.0): Cloudflare – die Cloud haelt einen A-Eintrag (nur DNS, ohne Proxy) auf der oeffentlichen IP des
Anschlusses (Setting wg_ddns, API-Token wird nie ausgeliefert); ist keine Adresse von aussen eingetragen, gilt der Name.
"""
import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, HTTPException, Request

from core import DATA, alert, q, qid, set_setting, setting

ENABLED = os.environ.get("WG", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
DIR = DATA / "wg"
CFG_F = DIR / "config.json"
STATE_F = DIR / "state.json"
KEY_F = DIR / "server.key"
RELAY_KEY_F = DIR / "relay.key"            # Cloud-Seite des Relay-Tunnels
RELAY_PEER_KEY_F = DIR / "relay_peer.key"  # Relay-Seite (steht im Einrichtungsskript fuers Relay)
RELAY_DEFAULTS = {"enabled": False, "host": "", "port": 51830, "public_port": 51821, "net": "10.67.0.0/30",
                  "ext_if": ""}
router = APIRouter()
_lock = threading.RLock()
DEFAULTS = {"enabled": False, "port": 51820, "net": "10.66.0.0/24", "endpoint": "", "dns": None, "nets": [],
            "all": False, "keepalive": 25, "mtu": 1420, "notify": True, "nat": True, "c2c": False}
HOST_RE = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.\-]{1,253})(:\d{1,5})?$")
NAME_RE = re.compile(r"^[^\x00-\x1f<>\"'`\\]{1,40}$")
ONLINE_S = 180                       # Handshake juenger als 3 min = verbunden


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Add-on VPN ist nicht installiert (Einstellungen → Plugins)")


# ======================= X25519 (RFC 7748) – ohne Zusatzbibliothek =======================
_P = 2 ** 255 - 19


def _x25519(k, u):
    k = bytearray(k)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    k = int.from_bytes(k, "little")
    x1 = int.from_bytes(u, "little") & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        kt = (k >> t) & 1
        swap ^= kt
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = kt
        a, b = (x2 + z2) % _P, (x2 - z2) % _P
        aa, bb = a * a % _P, b * b % _P
        e = (aa - bb) % _P
        c, d = (x3 + z3) % _P, (x3 - z3) % _P
        da, cb = d * a % _P, c * b % _P
        x3, z3 = (da + cb) ** 2 % _P, x1 * (da - cb) ** 2 % _P
        x2, z2 = aa * bb % _P, e * (aa + 121665 * e) % _P
    if swap:
        x2, z2 = x3, z3
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(32, "little")


def genkey():
    k = bytearray(secrets.token_bytes(32))
    k[0] &= 248
    k[31] = (k[31] & 127) | 64
    return base64.b64encode(bytes(k)).decode()


def pubkey(priv_b64):
    return base64.b64encode(_x25519(base64.b64decode(priv_b64), (9).to_bytes(32, "little"))).decode()


def genpsk():
    return base64.b64encode(secrets.token_bytes(32)).decode()


def valid_key(s):
    try:
        return len(base64.b64decode(s, validate=True)) == 32
    except (ValueError, TypeError):
        return False


def _key_pub(f, create=False):
    """Oeffentlicher Schluessel zur Schluesseldatei f; legt sie an (create=True)."""
    with _lock:
        if not f.exists():
            if not create:
                return ""
            DIR.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(genkey() + "\n")
            tmp.replace(f)
        try:
            return pubkey(f.read_text().strip())
        except (OSError, ValueError):
            return ""


def server_pub(create=False):
    return _key_pub(KEY_F, create)


# ======================= Einstellungen, Clients =======================
def init_db():
    q("""CREATE TABLE IF NOT EXISTS wg_peers(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, ip TEXT UNIQUE,
         pub TEXT, psk TEXT DEFAULT '', note TEXT DEFAULT '', enabled INTEGER DEFAULT 1, created REAL,
         keyed REAL, cfg_hash TEXT DEFAULT '', last_hs REAL DEFAULT 0, last_ep TEXT DEFAULT '')""")


def cfg():
    c = dict(DEFAULTS)
    c.update(setting("wg") or {})
    if c.get("dns") is None:
        c["dns"] = dhcp_dns()
    r = relay_cfg()
    c["relay"] = r
    if r["enabled"] and r["host"]:
        c["endpoint"] = f"{r['host']}:{r['public_port']}"     # Clients kommen ueber das Relay
        c["mtu"] = min(int(c.get("mtu") or 1420), 1340)       # WireGuard im WireGuard: 80 Byte weniger
    elif not c.get("endpoint"):
        d = setting("wg_ddns") or {}
        if d.get("enabled") and d.get("name"):
            c["endpoint"] = d["name"]
    return c


def relay_cfg():
    r = dict(RELAY_DEFAULTS)
    r.update(setting("wg_relay") or {})
    return r


def relay_ips(r):
    n = ipaddress.ip_network(r["net"], strict=False)
    return str(n[1]), str(n[2]), n.prefixlen          # Relay, Cloud


def relay_script(c=None):
    """Einrichtung auf dem Relay (Linux mit WireGuard): eine Datei + wg-quick."""
    c = c or cfg()
    r = c["relay"]
    if not RELAY_PEER_KEY_F.exists():
        return ""
    rip, cip, pl = relay_ips(r)
    ext = f" -i {r['ext_if']}" if r.get("ext_if") else ""
    pp, sp = int(r["public_port"]), int(c["port"])
    up = (f"iptables -t nat -A PREROUTING{ext} -p udp --dport {pp} -j DNAT --to-destination {cip}:{sp}; "
          f"iptables -t nat -A POSTROUTING -o %i -p udp -d {cip} --dport {sp} -j MASQUERADE; "
          f"iptables -I FORWARD -o %i -p udp -d {cip} --dport {sp} -j ACCEPT; "
          f"iptables -I FORWARD -i %i -p udp -s {cip} --sport {sp} -j ACCEPT")
    down = up.replace(" -A ", " -D ").replace(" -I ", " -D ")
    conf = "\n".join([
        "[Interface]", "# RiffOS VPN-Relay (BETA): leitet UDP %d an die Pagurus Cloud weiter" % pp,
        f"Address = {rip}/{pl}", f"ListenPort = {int(r['port'])}",
        f"PrivateKey = {RELAY_PEER_KEY_F.read_text().strip()}",
        f"PostUp = sysctl -qw net.ipv4.ip_forward=1 || true; {up}", f"PostDown = {down}", "",
        "[Peer]", "# Pagurus Cloud", f"PublicKey = {_key_pub(RELAY_KEY_F)}", f"AllowedIPs = {cip}/32", ""])
    return ("# Auf dem Relay-Server als root einfügen (PuTTY):\n"
            "apt-get update -qq && apt-get install -y -qq wireguard-tools iptables >/dev/null\n"
            "mkdir -p /etc/wireguard\n"
            "umask 077; cat > /etc/wireguard/riffos.conf <<'RIFFOS'\n" + conf + "RIFFOS\n"
            "systemctl enable --now wg-quick@riffos && systemctl restart wg-quick@riffos && wg show riffos\n"
            f"# Firewall des Servers/Anbieters: UDP {int(r['port'])} und UDP {pp} von außen erlauben.\n")


def dhcp_dns():
    """DNS des Add-ons DHCP + DNS (falls an), sonst ''."""
    try:
        import dhcp
        if not dhcp.ENABLED:
            return ""
        c, st = dhcp.cfg(), dhcp.state()
        if c.get("mode", "off") == "off" and not st:
            return ""
        return c.get("server_ip") or st.get("server_ip") or ""
    except Exception:
        return ""


def net_of(c):
    return ipaddress.ip_network(c["net"], strict=False)


def server_ip(c):
    return str(net_of(c)[1])


def allowed_ips(c):
    """Netze, die der Client ueber das VPN schickt (AllowedIPs in seiner .conf)."""
    if c.get("all"):
        return ["0.0.0.0/0"]
    out = [str(net_of(c))]
    for n in c.get("nets") or []:
        if n not in out:
            out.append(n)
    return out


def client_hash(c):
    """Aendert sich, wenn die Client-Konfiguration neu verteilt werden muss."""
    s = json.dumps([c.get("endpoint"), c.get("port"), c.get("dns"), allowed_ips(c), c.get("keepalive"), c.get("mtu"),
                    server_pub()], sort_keys=True)
    return hashlib.sha1(s.encode()).hexdigest()[:12]


def peers():
    return [dict(r) for r in q("SELECT * FROM wg_peers ORDER BY name COLLATE NOCASE")]


def write_config(c=None):
    c = c or cfg()
    out = {"rev": int(time.time() * 1000), "enabled": bool(c.get("enabled")) and bool(server_pub()),
           "port": int(c["port"]), "net": str(net_of(c)), "server_ip": server_ip(c), "mtu": int(c.get("mtu") or 1420),
           "nets": allowed_ips(c) if c.get("all") else list(c.get("nets") or []), "nat": bool(c.get("nat", True)),
           "c2c": bool(c.get("c2c")), "dns": c.get("dns") or "", "relay": _relay_out(c),
           "peers": [{"id": p["id"], "pub": p["pub"], "ip": p["ip"], "psk": p["psk"] or "",
                      "enabled": bool(p["enabled"])} for p in peers()]}
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = CFG_F.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(out, f, indent=1)
        tmp.replace(CFG_F)
    except OSError as e:
        print("VPN: config.json:", e, flush=True)


def _relay_out(c):
    r = c.get("relay") or {}
    if not (r.get("enabled") and r.get("host") and RELAY_PEER_KEY_F.exists() and RELAY_KEY_F.exists()):
        return {"enabled": False}
    rip, cip, pl = relay_ips(r)
    return {"enabled": True, "endpoint": f"{r['host']}:{int(r['port'])}", "peer_pub": _key_pub(RELAY_PEER_KEY_F),
            "peer_ip": rip, "addr": f"{cip}/{pl}", "keepalive": 25, "mtu": 1420}


def state():
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def alive(st=None):
    st = st if st is not None else state()
    return bool(st) and time.time() - float(st.get("ts") or 0) < 60


def next_ip(c):
    n = net_of(c)
    used = {r["ip"] for r in q("SELECT ip FROM wg_peers")} | {server_ip(c)}
    for h in n.hosts():
        if str(h) not in used:
            return str(h)
    raise HTTPException(409, f"Keine freie Adresse mehr im VPN-Netz {n}")


def client_conf(c, p, priv):
    ep = c.get("endpoint") or ""
    if ep and not re.search(r":\d+$", ep):
        ep = f"{ep}:{c['port']}"
    lines = ["[Interface]", f"# {p['name']} – RiffOS VPN (BETA)", f"PrivateKey = {priv}",
             f"Address = {p['ip']}/32"]
    if c.get("dns"):
        lines.append(f"DNS = {c['dns']}")
    if c.get("mtu") and int(c["mtu"]) != 1420:
        lines.append(f"MTU = {int(c['mtu'])}")
    lines += ["", "[Peer]", f"PublicKey = {server_pub()}"]
    if p.get("psk"):
        lines.append(f"PresharedKey = {p['psk']}")
    lines.append(f"AllowedIPs = {', '.join(allowed_ips(c))}")
    lines.append(f"Endpoint = {ep or '<Adresse von außen eintragen>:' + str(c['port'])}")
    if int(c.get("keepalive") or 0):
        lines.append(f"PersistentKeepalive = {int(c['keepalive'])}")
    return "\n".join(lines) + "\n"


def qr_svg(text):
    import segno
    buf = io.BytesIO()
    segno.make(text, error="l").save(buf, kind="svg", scale=4, border=3, dark="#000", light="#fff", xmldecl=False)
    return buf.getvalue().decode()


def _fname(name):
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:15] or "riffos"
    return f"{s}.conf"


def _bundle(c, p, priv):
    conf = client_conf(c, p, priv)
    return {"conf": conf, "qr": qr_svg(conf), "file": _fname(p["name"])}


# ======================= DynDNS (Cloudflare) =======================
CF = "https://api.cloudflare.com/client/v4"
IP_URLS = ("https://1.1.1.1/cdn-cgi/trace", "https://api.ipify.org")
DDNS_DEFAULTS = {"enabled": False, "provider": "cloudflare", "name": "", "token": ""}
FQDN_RE = re.compile(r"^(?=.{4,253}$)([A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")
_ddns = {"ip": "", "ts": 0, "ok": None, "err": "", "set_ts": 0, "zone": None, "rec": None, "next": 0}


def ddns_cfg():
    c = dict(DDNS_DEFAULTS)
    c.update(setting("wg_ddns") or {})
    return c


def public_ip():
    """Oeffentliche IPv4 dieses Anschlusses (ueber den Weg, den die Cloud ins Internet nimmt)."""
    for u in IP_URLS:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "RiffOS"}), timeout=8) as r:
                t = r.read(2000).decode("utf-8", "replace")
            m = re.search(r"(?m)^ip=([0-9.]+)$", t) or re.match(r"^\s*([0-9.]+)\s*$", t)
            if m:
                ip = ipaddress.ip_address(m.group(1))
                if ip.version == 4 and ip.is_global:
                    return str(ip)
        except (OSError, ValueError):
            continue
    return ""


def _cf(token, method, path, body=None):
    req = urllib.request.Request(CF + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read())
        except ValueError:
            raise RuntimeError(f"Cloudflare HTTP {e.code}")
    except (OSError, ValueError) as e:
        raise RuntimeError(f"Cloudflare nicht erreichbar: {e}")
    if not d.get("success"):
        err = "; ".join(f"{x.get('code')}: {x.get('message')}" for x in d.get("errors") or []) or "Fehler"
        raise RuntimeError(f"Cloudflare: {err}")
    return d.get("result")


def _cf_zone(token, name):
    parts = name.split(".")
    for i in range(len(parts) - 1):
        z = ".".join(parts[i:])
        r = _cf(token, "GET", f"/zones?name={z}")
        if r:
            return r[0]["id"]
    raise RuntimeError(f"Keine Cloudflare-Zone für {name} gefunden (Token darf die Zone nicht sehen?)")


def ddns_update(force=False):
    """A-Eintrag auf die oeffentliche IP setzen, wenn noetig. -> Zustand"""
    c = ddns_cfg()
    if not c["enabled"] or not c["name"] or not c["token"]:
        return dict(_ddns)
    now = time.time()
    if not force and now < _ddns["next"]:
        return dict(_ddns)
    _ddns["next"] = now + 300
    ip = public_ip()
    _ddns["ts"] = now
    if not ip:
        _ddns.update(ok=False, err="Öffentliche IP nicht ermittelbar (kein Internet?)")
        return dict(_ddns)
    try:
        if not _ddns["zone"] or _ddns.get("for") != c["name"]:
            _ddns.update(zone=_cf_zone(c["token"], c["name"]), rec=None, **{"for": c["name"]})
        z = _ddns["zone"]
        if not _ddns["rec"]:
            r = _cf(c["token"], "GET", f"/zones/{z}/dns_records?type=A&name={c['name']}")
            _ddns["rec"] = r[0] if r else None
        rec = _ddns["rec"]
        body = {"type": "A", "name": c["name"], "content": ip, "ttl": 60, "proxied": False,
                "comment": "RiffOS VPN (DynDNS)"}
        if not rec:
            _ddns["rec"] = _cf(c["token"], "POST", f"/zones/{z}/dns_records", body)
            _ddns["set_ts"] = now
        elif rec.get("content") != ip or rec.get("proxied") or force:
            _ddns["rec"] = _cf(c["token"], "PUT", f"/zones/{z}/dns_records/{rec['id']}", body)
            _ddns["set_ts"] = now
        if _ddns["ip"] and _ddns["ip"] != ip:
            alert("wg:ddns", "vpn", f"VPN: neue öffentliche IP {ip} – {c['name']} aktualisiert", push=False,
                  title="VPN")
        _ddns.update(ip=ip, ok=True, err="")
    except RuntimeError as e:
        _ddns.update(ip=ip, ok=False, err=str(e), rec=None, next=now + 120)
    return dict(_ddns)


def ddns_view():
    c = ddns_cfg()
    return {"enabled": c["enabled"], "provider": c["provider"], "name": c["name"], "token_set": bool(c["token"]),
            "ip": _ddns["ip"], "ok": _ddns["ok"], "err": _ddns["err"], "checked": _ddns["ts"] or None,
            "set": _ddns["set_ts"] or None, "dns_ip": (_ddns["rec"] or {}).get("content")}


# ======================= Meldungen =======================
_seen = {}


def check(c=None, st=None):
    c, st = c or cfg(), st if st is not None else state()
    if not c.get("enabled") or not alive(st):
        return
    now = time.time()
    sp = st.get("peers") or {}
    for p in peers():
        x = sp.get(p["pub"]) or {}
        hs = float(x.get("hs") or 0)
        on = bool(p["enabled"]) and hs and now - hs < ONLINE_S
        if hs and hs != p["last_hs"]:
            q("UPDATE wg_peers SET last_hs=?, last_ep=? WHERE id=?", (hs, x.get("endpoint") or "", p["id"]))
        was = _seen.get(p["id"])
        _seen[p["id"]] = on
        if was is None or was == on:
            continue
        ep = (x.get("endpoint") or "").rsplit(":", 1)[0]
        alert(f"wg:{p['id']}", "vpn", f"VPN: „{p['name']}“ " + (f"hat sich verbunden (von {ep})" if on else "getrennt"),
              push=bool(c.get("notify", True)), title="VPN", prio=3)


def _loop():
    time.sleep(15)
    write_config()
    while True:
        try:
            check()
        except Exception as e:
            print("VPN:", e, flush=True)
        try:
            ddns_update()
        except Exception as e:
            print("VPN DynDNS:", e, flush=True)
        time.sleep(15)


def start(bus_obj=None):
    if ENABLED:
        init_db()
        threading.Thread(target=_loop, daemon=True).start()


# ======================= Ansicht =======================
def known_nets(st=None):
    st = st if st is not None else state()
    out = []

    def add(n, label):
        try:
            n = str(ipaddress.ip_network(n, strict=False))
        except ValueError:
            return
        if n not in [x["net"] for x in out] and not n.startswith(("127.", "169.254.", "172.17.")):
            out.append({"net": n, "label": label})
    for i in st.get("ifaces") or []:
        for a in i.get("ipv4") or []:
            add(a, f"Netzwerkkarte {i['name']}")
    try:
        import dhcp
        if dhcp.ENABLED:
            for sc in dhcp.scopes():
                if sc.get("net"):
                    add(sc["net"], f"DHCP: {sc.get('name') or sc['key']}")
    except Exception:
        pass
    for n in (cfg().get("nets") or []):
        add(n, "eigene Eingabe")
    return out


def view():
    c, st = cfg(), state()
    now = time.time()
    sp = st.get("peers") or {}
    h = client_hash(c)
    ps = []
    for p in peers():
        x = sp.get(p["pub"]) or {}
        hs = float(x.get("hs") or p["last_hs"] or 0)
        ps.append({"id": p["id"], "name": p["name"], "ip": p["ip"], "note": p["note"], "enabled": bool(p["enabled"]),
                   "created": p["created"], "keyed": p["keyed"], "psk": bool(p["psk"]),
                   "online": bool(p["enabled"]) and alive(st) and hs > 0 and now - hs < ONLINE_S,
                   "hs": hs or None, "endpoint": x.get("endpoint") or p["last_ep"] or "",
                   "rx": x.get("rx"), "tx": x.get("tx"), "stale": bool(p["cfg_hash"]) and p["cfg_hash"] != h})
    sc = {k: c.get(k) for k in DEFAULTS}
    return {"settings": sc, "server_pub": server_pub(), "server_ip": server_ip(c), "alive": alive(st),
            "state": {k: st.get(k) for k in ("mode", "running", "err", "warn", "kernel_err", "iptables", "ip_forward",
                                               "tun", "version", "ts", "iface", "dns", "pub")},
            "peers": ps, "nets_known": known_nets(st), "dhcp_dns": dhcp_dns(), "beta": True,
            "ddns": ddns_view(), "endpoint_saved": (setting("wg") or {}).get("endpoint") or "",
            "relay": {**{k: c["relay"].get(k) for k in RELAY_DEFAULTS}, "state": st.get("relay"),
                      "up": bool((st.get("relay") or {}).get("hs")) and time.time() - float((st.get("relay") or {})
                                                                                            .get("hs") or 0) < 180,
                      "script": relay_script(c) if c["relay"].get("enabled") else ""}}


@router.get("/api/wg")
def api_view(request: Request):
    _on()
    need(request, "admin")
    return view()


def _clean_settings(d, c):
    out = dict(c)
    if "enabled" in d:
        out["enabled"] = bool(d["enabled"])
    if "port" in d:
        try:
            port = int(d["port"])
        except (TypeError, ValueError):
            port = 0
        if not 1 <= port <= 65535:
            raise HTTPException(400, "Port 1–65535")
        out["port"] = port
    if "net" in d:
        try:
            n = ipaddress.ip_network(str(d["net"]).strip(), strict=False)
        except ValueError:
            raise HTTPException(400, "VPN-Netz z. B. 10.66.0.0/24")
        if n.version != 4 or not 16 <= n.prefixlen <= 29:
            raise HTTPException(400, "VPN-Netz: IPv4 mit /16 bis /29")
        if str(n) != c["net"] and q("SELECT 1 FROM wg_peers LIMIT 1"):
            raise HTTPException(409, "Das VPN-Netz lässt sich nur ändern, solange es keine Clients gibt")
        out["net"] = str(n)
    if "endpoint" in d:
        ep = str(d["endpoint"] or "").strip()
        if ep and not HOST_RE.match(ep):
            raise HTTPException(400, "Adresse von außen: DynDNS-Name oder IP, optional mit :Port")
        out["endpoint"] = ep
    if "dns" in d:
        ds = [x.strip() for x in str(d["dns"] or "").split(",") if x.strip()]
        for x in ds:
            try:
                ipaddress.ip_address(x)
            except ValueError:
                raise HTTPException(400, f"DNS: {x} ist keine IP-Adresse")
        out["dns"] = ", ".join(ds)
    if "nets" in d:
        nets = []
        for x in d["nets"] or []:
            try:
                n = ipaddress.ip_network(str(x).strip(), strict=False)
            except ValueError:
                raise HTTPException(400, f"Netz {x} ungültig (z. B. 192.168.3.0/24)")
            if n.version == 4 and str(n) not in nets and n.prefixlen > 0:
                nets.append(str(n))
        out["nets"] = nets[:32]
    for k in ("all", "notify", "nat", "c2c"):
        if k in d:
            out[k] = bool(d[k])
    if "keepalive" in d:
        out["keepalive"] = max(0, min(600, int(d["keepalive"] or 0)))
    if "mtu" in d:
        out["mtu"] = max(1280, min(1500, int(d["mtu"] or 1420)))
    return out


@router.post("/api/wg/settings")
async def api_settings(request: Request):
    _on()
    need(request, "admin")
    d = await request.json()
    with _lock:
        raw = dict(DEFAULTS)
        raw.update(setting("wg") or {})
        if raw.get("dns") is None:
            raw["dns"] = dhcp_dns()
        c = _clean_settings(d, raw)               # nur eigene Werte speichern (nicht Relay/DynDNS-Ableitungen)
        if c["enabled"]:
            server_pub(create=True)
        set_setting("wg", {k: c[k] for k in DEFAULTS})
        write_config()
    return view()


@router.post("/api/wg/peers")
async def api_add(request: Request):
    _on()
    need(request, "admin")
    d = await request.json()
    name = str(d.get("name") or "").strip()
    if not NAME_RE.match(name):
        raise HTTPException(400, "Name fehlt oder enthält ungültige Zeichen (max. 40)")
    with _lock:
        c = cfg()
        server_pub(create=True)
        ip = next_ip(c)
        priv = genkey()
        p = {"name": name, "ip": ip, "pub": pubkey(priv), "psk": genpsk() if d.get("psk", True) else "",
             "note": str(d.get("note") or "")[:200]}
        now = time.time()
        p["id"] = qid("INSERT INTO wg_peers(name, ip, pub, psk, note, enabled, created, keyed, cfg_hash) "
                      "VALUES(?,?,?,?,?,1,?,?,?)", (p["name"], ip, p["pub"], p["psk"], p["note"], now, now,
                                                    client_hash(c)))
        write_config(c)
    return {**_bundle(c, p, priv), "peer": {"id": p["id"], "name": name, "ip": ip}, "view": view()}


def _peer(pid):
    r = q("SELECT * FROM wg_peers WHERE id=?", (pid,), one=True)
    if not r:
        raise HTTPException(404, "Client nicht gefunden")
    return dict(r)


@router.post("/api/wg/peers/{pid}")
async def api_edit(pid: int, request: Request):
    _on()
    need(request, "admin")
    d = await request.json()
    with _lock:
        p = _peer(pid)
        if "name" in d:
            name = str(d.get("name") or "").strip()
            if not NAME_RE.match(name):
                raise HTTPException(400, "Name fehlt oder enthält ungültige Zeichen (max. 40)")
            p["name"] = name
        if "note" in d:
            p["note"] = str(d.get("note") or "")[:200]
        if "enabled" in d:
            p["enabled"] = 1 if d["enabled"] else 0
        q("UPDATE wg_peers SET name=?, note=?, enabled=? WHERE id=?", (p["name"], p["note"], p["enabled"], pid))
        write_config()
    return view()


@router.post("/api/wg/peers/{pid}/rekey")
async def api_rekey(pid: int, request: Request):
    """Neue Konfiguration: neue Schluessel (alte .conf gilt nicht mehr), aktuelle Einstellungen."""
    _on()
    need(request, "admin")
    d = await request.json()
    with _lock:
        c = cfg()
        p = _peer(pid)
        priv = genkey()
        p["pub"] = pubkey(priv)
        if "psk" in d:
            p["psk"] = genpsk() if d.get("psk") else ""
        elif p["psk"]:
            p["psk"] = genpsk()
        q("UPDATE wg_peers SET pub=?, psk=?, keyed=?, cfg_hash=?, last_hs=0 WHERE id=?",
          (p["pub"], p["psk"], time.time(), client_hash(c), pid))
        _seen.pop(pid, None)
        write_config(c)
    return {**_bundle(c, p, priv), "peer": {"id": pid, "name": p["name"], "ip": p["ip"]}, "view": view()}


@router.delete("/api/wg/peers/{pid}")
def api_del(pid: int, request: Request):
    _on()
    need(request, "admin")
    with _lock:
        _peer(pid)
        q("DELETE FROM wg_peers WHERE id=?", (pid,))
        _seen.pop(pid, None)
        write_config()
    return view()

@router.post("/api/wg/ddns")
async def api_ddns(request: Request):
    """DynDNS: {"enabled":true,"name":"vpn.example.de","token":"…"} (token leer = unveraendert), {"update":true}"""
    _on()
    need(request, "admin")
    d = await request.json()
    with _lock:
        c = ddns_cfg()
        if "name" in d:
            n = str(d["name"] or "").strip().lower().rstrip(".")
            if n and not FQDN_RE.match(n):
                raise HTTPException(400, "Name z. B. vpn.meinedomain.de")
            if n != c["name"]:
                _ddns.update(zone=None, rec=None)
            c["name"] = n
        if d.get("token"):
            t = str(d["token"]).strip()
            if not re.match(r"^[A-Za-z0-9_\-]{20,100}$", t):
                raise HTTPException(400, "API-Token sieht nicht richtig aus")
            c["token"] = t
            _ddns.update(zone=None, rec=None)
        if d.get("clear_token"):
            c["token"] = ""
        if "enabled" in d:
            c["enabled"] = bool(d["enabled"])
        if c["enabled"] and not (c["name"] and c["token"]):
            raise HTTPException(400, "Für DynDNS Name und API-Token eintragen")
        set_setting("wg_ddns", c)
        write_config()
    if c["enabled"]:
        import asyncio
        await asyncio.get_running_loop().run_in_executor(None, ddns_update, True)
    return view()

@router.post("/api/wg/relay")
async def api_relay(request: Request):
    """Relay: {"enabled":true,"host":"89.58.76.43","port":51830,"public_port":51821,"ext_if":""}"""
    _on()
    need(request, "admin")
    d = await request.json()
    with _lock:
        r = relay_cfg()
        if "host" in d:
            h = str(d["host"] or "").strip()
            if h and not re.match(r"^[A-Za-z0-9.\-]{1,253}$", h):
                raise HTTPException(400, "Relay: IP oder Name des Servers")
            r["host"] = h
        for k in ("port", "public_port"):
            if k in d:
                try:
                    v = int(d[k])
                except (TypeError, ValueError):
                    v = 0
                if not 1 <= v <= 65535:
                    raise HTTPException(400, "Port 1–65535")
                r[k] = v
        if "ext_if" in d:
            v = str(d["ext_if"] or "").strip()
            if v and not re.match(r"^[A-Za-z0-9_.@-]{1,15}$", v):
                raise HTTPException(400, "Schnittstelle ungültig")
            r["ext_if"] = v
        if "net" in d:
            try:
                n = ipaddress.ip_network(str(d["net"]).strip(), strict=False)
            except ValueError:
                raise HTTPException(400, "Tunnelnetz z. B. 10.67.0.0/30")
            if n.version != 4 or n.prefixlen > 30:
                raise HTTPException(400, "Tunnelnetz: IPv4, höchstens /30")
            r["net"] = str(n)
        if "enabled" in d:
            r["enabled"] = bool(d["enabled"])
        if r["enabled"] and not r["host"]:
            raise HTTPException(400, "Adresse des Relay-Servers eintragen")
        if r["enabled"]:
            _key_pub(RELAY_KEY_F, True)
            _key_pub(RELAY_PEER_KEY_F, True)
        if d.get("new_keys"):
            for f in (RELAY_KEY_F, RELAY_PEER_KEY_F):
                f.unlink(missing_ok=True)
                _key_pub(f, True)
        set_setting("wg_relay", r)
        write_config()
    return view()
