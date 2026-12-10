#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus DHCP + DNS – Add-on der Pagurus Cloud (DHCP=1 in der .env, Standard aus).

Laeuft als eigener Container mit eigener Adresse direkt im Geraetenetz (macvlan an einer Netzwerkkarte mit VLAN-Tag,
docker-compose.dhcp.yml) oder im Host-Netz hinter einem DHCP-Relay. Kein Paket ausser Python 3. Abstimmung mit der Cloud nur ueber zwei Dateien im Datenordner (cloud/data/net/):
  config.json  schreibt die Cloud (Netz, Bereich, feste Adressen, Namen, Betriebsart)
  state.json   schreibt dieser Dienst (Leases, gesehene Geraete, fremde DHCP-Server, DNS-Zaehler, Protokoll)
Faellt die Cloud aus, arbeitet der Dienst mit der zuletzt gelesenen config.json weiter.

DHCP
- Betriebsart off | watch (nur mitlesen, nie antworten) | on.
- Direkt auf einer Netzwerkkarte im Geraetenetz (iface, z. B. eth1) oder ueber ein DHCP-Relay (giaddr im Netz).
  Broadcasts von anderen Karten werden nie beantwortet – kein Fremd-DHCP im Hauptnetz.
- Feste Adressen (MAC → IP) aus der Cloud. Sonst behaelt jedes Geraet die Adresse, die es anfragt (Uebernahme ohne
  Adresswechsel beim Umstieg), wenn sie frei ist; neue Geraete bekommen eine freie Adresse aus dem Bereich
  (vorher Ping + ARP-Pruefung).
- Pruefung auf fremde DHCP-Server: Test-DISCOVER ins Netz (iface), mitgelesene OFFER/ACK anderer Server und
  Client-Anfragen an andere Server. Solange ein fremder Server antwortet, bleibt „on“ stumm (blockiert) und meldet ihn.
NTP (Zeitserver, NTP_PORT, Standard 123, 0 = aus)
- Antwortet mit der Uhr des Rechners (SNTP, RFC 4330) – Geraete behalten die richtige Zeit auch ohne Internet; der
  Rechner selbst laeuft mit seiner gepufferten Uhr weiter. Unabhaengig von der DHCP-Betriebsart. Nur private Netze.
  Steht die Rechneruhr offensichtlich falsch (vor 2026), antwortet er nicht (lieber keine Zeit als eine falsche).
DNS
- Antwortet fuer die Namen der festen Adressen und Leases (name und name.<domain>, dazu PTR), alles andere geht an
  den Upstream (z. B. Technitium). Nur Anfragen aus privaten Netzen.
"""
import ipaddress
import json
import os
import random
import select
import socket
import socketserver
import struct
import sys
import threading
import time
from collections import deque
from pathlib import Path

VERSION = "1.1.0"
DATA = Path(os.environ.get("DATA_DIR", "/data"))
CFG_F = DATA / "config.json"
STATE_F = DATA / "state.json"
ENABLED = os.environ.get("DHCP", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
SERVER_PORT = int(os.environ.get("DHCP_SERVER_PORT", "67"))
CLIENT_PORT = int(os.environ.get("DHCP_CLIENT_PORT", "68"))
DNS_PORT = int(os.environ.get("DNS_PORT", "53"))
NTP_PORT = int(os.environ.get("NTP_PORT", "123"))
MAGIC = b"\x63\x82\x53\x63"
DISCOVER, OFFER, REQUEST, DECLINE, ACK, NAK, RELEASE, INFORM = 1, 2, 3, 4, 5, 6, 7, 8
MT = {1: "DISCOVER", 2: "OFFER", 3: "REQUEST", 4: "DECLINE", 5: "ACK", 6: "NAK", 7: "RELEASE", 8: "INFORM"}
OFFER_HOLD = 60              # angebotene Adresse so lange fuer das Geraet freihalten
FOREIGN_HOLD = 180           # fremder Server gilt so lange als aktiv nach dem letzten Lebenszeichen
PROBE_EVERY = 300            # Test-DISCOVER (on/watch)
PROBE_EVERY_BLOCKED = 60     # ... solange ein fremder Server blockiert
SIOCGIFADDR, SIOCGIFNETMASK, SIOCGIFHWADDR = 0x8915, 0x891B, 0x8927
IP_PKTINFO = getattr(socket, "IP_PKTINFO", 8)
PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
                                              "169.254.0.0/16", "100.64.0.0/10")]

LOCK = threading.RLock()
EVENTS = deque(maxlen=150)
S = {                         # Laufzeitzustand (wird in state.json gesichert)
    "leases": {},             # mac -> {ip, exp, state offer|bound|free, host, vendor, via, seen, first}
    "watch": {},              # mac -> {ip, host, type, sid, seen, n}
    "foreign": {},            # server-ip -> {seen, first, via, offer, n}
    "declined": {},           # ip -> bis
    "inuse": {},              # ip -> {mac, until} (Ping/ARP beim Vergeben)
    "probe": {"ts": 0, "servers": [], "err": "", "n": 0},
    "dns": {"q": 0, "local": 0, "fwd": 0, "fail": 0, "nx": 0, "err": "", "listen": []},
    "dhcp_err": "", "stats": {"offer": 0, "ack": 0, "nak": 0, "ignored": 0},
    "ntp": {"q": 0, "listen": "", "err": "", "clients": {}},
}
C = {}                        # aktuelle Konfiguration (abgeleitet)
DIRTY = threading.Event()
WAKE = threading.Event()
PROBES = {}                   # xid -> Liste der Antworten
_probe_lock = threading.Lock()


def log(text):
    ts = time.time()
    EVENTS.append([round(ts), text])
    print(time.strftime("%d.%m. %H:%M:%S ", time.localtime(ts)) + text, flush=True)
    DIRTY.set()


def mac_s(b):
    return b.hex()


def mac_fmt(m):
    return ":".join(m[i:i + 2] for i in range(0, 12, 2)).upper()


def norm_mac(m):
    m = "".join(c for c in str(m or "").lower() if c in "0123456789abcdef")
    return m if len(m) == 12 else ""


def ip_i(ip):
    return int(ipaddress.IPv4Address(ip))


def ip_s(i):
    return str(ipaddress.IPv4Address(i))


def b2ip(b):
    return socket.inet_ntoa(b)


def clean_host(h):
    h = "".join(c if (c.isalnum() and c.isascii()) or c == "-" else "-" for c in str(h or "").lower()).strip("-")
    while "--" in h:
        h = h.replace("--", "-")
    return h[:63]


# ======================= Netzwerkkarten =======================
def _ioctl(name, req):
    import fcntl
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        return fcntl.ioctl(s.fileno(), req, struct.pack("256s", name.encode()[:15]))
    finally:
        s.close()


def ifaces():
    out = []
    for idx, name in socket.if_nameindex():
        if name == "lo":
            continue
        d = {"name": name, "idx": idx, "ip": None, "mask": None, "mac": None}
        try:
            d["ip"] = socket.inet_ntoa(_ioctl(name, SIOCGIFADDR)[20:24])
            d["mask"] = socket.inet_ntoa(_ioctl(name, SIOCGIFNETMASK)[20:24])
            d["net"] = str(ipaddress.ip_network(f"{d['ip']}/{d['mask']}", strict=False))
        except OSError:
            pass
        try:
            d["mac"] = _ioctl(name, SIOCGIFHWADDR)[18:24].hex()
        except OSError:
            pass
        out.append(d)
    return out


def local_ips():
    return {d["ip"] for d in ifaces() if d["ip"]} | {"127.0.0.1"}


def arp_mac(ip):
    """MAC zu einer IP aus dem ARP-Cache (nur im selben Netz), sonst None."""
    try:
        for line in Path("/proc/net/arp").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) >= 4 and f[0] == ip and f[2] != "0x0":
                return norm_mac(f[3]) or None
    except OSError:
        pass
    return None


# ======================= Ping =======================
def _cksum(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    return ~s & 0xFFFF


def ping(ip, timeout=0.4):
    """True = antwortet, False = keine Antwort, None = Ping nicht moeglich."""
    ident = random.randint(1, 0xFFFF)
    for kind in (socket.SOCK_RAW, socket.SOCK_DGRAM):
        try:
            s = socket.socket(socket.AF_INET, kind, socket.IPPROTO_ICMP)
        except OSError:
            continue
        try:
            hdr = struct.pack("!BBHHH", 8, 0, 0, ident, 1)
            data = b"pagurus-dhcp"
            pkt = struct.pack("!BBHHH", 8, 0, _cksum(hdr + data), ident, 1) + data
            s.sendto(pkt, (ip, 0))
            end = time.time() + timeout
            while True:
                left = end - time.time()
                if left <= 0:
                    return False
                r, _, _ = select.select([s], [], [], left)
                if not r:
                    return False
                b, a = s.recvfrom(1500)
                if a[0] != ip:
                    continue
                if kind == socket.SOCK_RAW:
                    b = b[(b[0] & 0x0F) * 4:]
                if b and b[0] == 0:
                    return True
        except OSError:
            continue
        finally:
            s.close()
    return None


# ======================= Konfiguration =======================
def load_cfg():
    try:
        raw = json.loads(CFG_F.read_text())
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError) as e:
        log(f"config.json unlesbar: {e}")
        return False
    c = {"raw": raw, "rev": raw.get("rev", 0), "mode": raw.get("mode", "off"), "iface": raw.get("iface") or "",
         "domain": clean_dom(raw.get("domain") or "lan"), "lease": max(300, int(raw.get("lease") or 86400)),
         "dns_on": raw.get("dns_on", True) is not False, "probe": raw.get("probe", True) is not False,
         "upstream": [u for u in raw.get("upstream") or [] if _ip_ok(u)], "net": None}
    if c["mode"] not in ("off", "watch", "on"):
        c["mode"] = "off"
    try:
        if raw.get("net"):
            c["net"] = ipaddress.ip_network(raw["net"], strict=False)
    except ValueError:
        log(f"Netz ungültig: {raw.get('net')}")
    n = c["net"]
    c["gateway"] = raw.get("gateway") if _ip_ok(raw.get("gateway")) else None
    c["dns"] = [x for x in raw.get("dns") or [] if _ip_ok(x)]
    c["ntp"] = [x for x in raw.get("ntp") or [] if _ip_ok(x)]
    c["server_ip"] = raw.get("server_ip") if _ip_ok(raw.get("server_ip")) else None
    pools = []
    for a, b in raw.get("pool") or []:
        try:
            a, b = ip_i(a), ip_i(b)
            if n and a in _net_range(n) and b in _net_range(n) and a <= b:
                pools.append((a, b))
        except (ValueError, TypeError):
            pass
    c["pool"] = pools
    res, res_ip, names = {}, {}, {}
    for r in raw.get("reservations") or []:
        m, ip = norm_mac(r.get("mac")), r.get("ip")
        if not m or not _ip_ok(ip):
            continue
        res[m] = ip
        res_ip[ip] = m
        for nm in r.get("names") or []:
            nm = clean_host(nm)
            if nm and nm not in names:
                names[nm] = ip
    for r in raw.get("records") or []:
        nm = clean_host(r.get("name"))
        if nm and _ip_ok(r.get("ip")) and nm not in names:
            names[nm] = r["ip"]
    c["res"], c["res_ip"], c["names"] = res, res_ip, names
    c["probe_req"] = raw.get("probe_req", 0)
    for s in raw.get("seed") or []:            # uebernommene Leases (z. B. aus Technitium)
        m = norm_mac(s.get("mac"))
        if m and _ip_ok(s.get("ip")) and float(s.get("exp") or 0) > time.time():
            with LOCK:
                cur = S["leases"].get(m)
                if not cur or cur.get("exp", 0) < time.time():
                    S["leases"][m] = {"ip": s["ip"], "exp": float(s["exp"]), "state": "bound",
                                      "host": clean_host(s.get("host")), "via": "import", "seen": 0,
                                      "first": time.time()}
    with LOCK:
        old = C.copy()
        for k in ("iface_idx", "probe_sock", "probe_mac", "iface_eff"):
            if k in old:
                c[k] = old[k]
        C.clear()
        C.update(c)
    if old.get("rev") != c["rev"]:
        log(f"Konfiguration {c['rev']} geladen: {c['mode']}, Netz {n or '–'}, Karte {c['iface'] or 'automatisch'}, "
            f"{len(res)} feste Adressen, {len(names)} Namen")
    return True


def clean_dom(d):
    return ".".join(clean_host(x) for x in str(d).strip(".").split(".") if clean_host(x)) or "lan"


def _ip_ok(x):
    try:
        ipaddress.IPv4Address(str(x))
        return True
    except ValueError:
        return False


def _net_range(n):
    return range(int(n.network_address), int(n.broadcast_address) + 1)


def auto_iface():
    """Karte mit einer Adresse im Geraetenetz (z. B. eth0 im macvlan-Container), sonst ''."""
    n = C.get("net")
    for d in ifaces():
        if d["ip"] and n and ipaddress.IPv4Address(d["ip"]) in n:
            return d["name"]
    return ""


def my_ip_in_net():
    n = C.get("net")
    for d in ifaces():
        if d["ip"] and n and ipaddress.IPv4Address(d["ip"]) in n:
            return d["ip"]
    return None


# ======================= DHCP-Pakete =======================
class Pkt:
    __slots__ = ("raw", "op", "xid", "flags", "ciaddr", "yiaddr", "giaddr", "chaddr", "mac", "opts", "secs", "hops")

    @staticmethod
    def parse(b):
        if len(b) < 240 or b[236:240] != MAGIC:
            return None
        p = Pkt()
        p.raw = b
        p.op, _htype, hlen, p.hops, p.xid, p.secs, p.flags = struct.unpack("!BBBBIHH", b[:12])
        p.ciaddr, p.yiaddr, p.giaddr = b[12:16], b[16:20], b[24:28]
        p.chaddr = b[28:44]
        p.mac = b[28:28 + min(hlen or 6, 16)].hex() if hlen == 6 else b[28:34].hex()
        p.opts = {}
        i = 240
        while i < len(b):
            code = b[i]
            if code == 255:
                break
            if code == 0:
                i += 1
                continue
            if i + 1 >= len(b):
                break
            ln = b[i + 1]
            p.opts[code] = p.opts.get(code, b"") + b[i + 2:i + 2 + ln]
            i += 2 + ln
        return p

    @property
    def type(self):
        v = self.opts.get(53)
        return v[0] if v else 0

    def opt_ip(self, code):
        v = self.opts.get(code)
        return b2ip(v[:4]) if v and len(v) >= 4 else None

    @property
    def host(self):
        v = self.opts.get(12)
        return clean_host(v.decode("ascii", "replace")) if v else ""

    @property
    def vendor(self):
        v = self.opts.get(60)
        return v.decode("ascii", "replace")[:60] if v else ""


def _opt(code, val):
    out = b""
    while True:                                    # lange Optionen aufteilen (RFC 3396)
        part, val = val[:255], val[255:]
        out += bytes([code, len(part)]) + part
        if not val:
            return out


def build(req, mtype, yiaddr, sid, extra=True, flags=None):
    lease = C["lease"]
    o = _opt(53, bytes([mtype])) + _opt(54, socket.inet_aton(sid))
    if mtype in (OFFER, ACK) and extra:
        n = C["net"]
        if mtype == OFFER or req.type != INFORM:
            o += _opt(51, struct.pack("!I", lease)) + _opt(58, struct.pack("!I", lease // 2)) + \
                 _opt(59, struct.pack("!I", lease * 7 // 8))
        o += _opt(1, n.netmask.packed)
        if C.get("gateway"):
            o += _opt(3, socket.inet_aton(C["gateway"]))
        dns = C["dns"] or ([sid] if C["dns_on"] else [])
        if dns:
            o += _opt(6, b"".join(socket.inet_aton(x) for x in dns[:3]))
        o += _opt(15, C["domain"].encode())
        o += _opt(28, n.broadcast_address.packed)
        if C["ntp"]:
            o += _opt(42, b"".join(socket.inet_aton(x) for x in C["ntp"][:3]))
    if mtype == NAK:
        o += _opt(56, "Adresse passt nicht".encode())
    if 82 in req.opts:                              # Relay-Infos unveraendert zurueck (RFC 3046)
        o += _opt(82, req.opts[82])
    o += b"\xff"
    hdr = struct.pack("!BBBBIHH", 2, 1, 6, 0, req.xid, 0, req.flags if flags is None else flags)
    body = hdr + (req.ciaddr if mtype != NAK else b"\0" * 4) + (socket.inet_aton(yiaddr) if yiaddr else b"\0" * 4) + \
        b"\0" * 4 + req.giaddr + req.chaddr + b"\0" * 192 + MAGIC + o
    return body + b"\0" * max(0, 300 - len(body))


def probe_pkt(mac, xid):
    hdr = struct.pack("!BBBBIHH", 1, 1, 6, 0, xid, 0, 0x8000)
    o = _opt(53, bytes([DISCOVER])) + _opt(55, bytes([1, 3, 6, 15, 51, 54])) + \
        _opt(12, b"pagurus-dhcp-test") + _opt(61, b"\x01" + bytes.fromhex(mac)) + b"\xff"
    body = hdr + b"\0" * 16 + bytes.fromhex(mac) + b"\0" * 10 + b"\0" * 192 + MAGIC + o
    return body + b"\0" * max(0, 300 - len(body))


# ======================= Adressvergabe =======================
def _now():
    return time.time()


def blocked():
    """Grund, warum „on“ gerade nicht antwortet (fremder DHCP-Server), sonst ''."""
    act = active_foreign()
    return f"Fremder DHCP-Server aktiv: {', '.join(sorted(act))}" if act else ""


def active_foreign():
    t, pr = _now(), S["probe"]
    seen_by_probe = {x["server"] for x in pr.get("servers") or []}
    out = []
    for ip, f in S["foreign"].items():
        if t - f["seen"] >= FOREIGN_HOLD:
            continue
        if pr.get("ts", 0) > f["seen"] + 1 and not pr.get("err") and ip not in seen_by_probe:
            continue                       # spaeterer Test: dieser Server antwortet nicht mehr
        out.append(ip)
    return out


def own_ips():
    s = local_ips()
    if C.get("server_ip"):
        s.add(C["server_ip"])
    return s


def usable(ip):
    n = C.get("net")
    if not n:
        return False
    a = ipaddress.IPv4Address(ip)
    if a not in n or a in (n.network_address, n.broadcast_address):
        return False
    return ip != C.get("gateway") and ip not in own_ips() and ip not in C["upstream"]


def free_for(mac, ip, t=None):
    t = t or _now()
    if not usable(ip):
        return False
    owner = C["res_ip"].get(ip)
    if owner and owner != mac:
        return False
    for m, l in S["leases"].items():
        if m != mac and l["ip"] == ip and l["state"] in ("bound", "offer") and l["exp"] > t:
            return False
    if S["declined"].get(ip, 0) > t:
        return False
    iu = S["inuse"].get(ip)
    if iu and iu["until"] > t and iu.get("mac") != mac:
        return False
    return True


def taken_by_other(mac, ip):
    """Ping/ARP: antwortet ein anderes Geraet auf dieser Adresse? (Eigenes Geraet mit Ersatz-IP zaehlt nicht)"""
    r = ping(ip)
    if not r:
        return False
    other = arp_mac(ip)
    if other == mac:
        return False
    with LOCK:
        S["inuse"][ip] = {"mac": other, "until": _now() + 3600}
    log(f"{ip} ist schon belegt ({mac_fmt(other) if other else 'antwortet auf Ping'}) – wird übersprungen")
    return True


def choose(mac, req_ip):
    """Adresse fuer DISCOVER: fest > bisherige Lease > angefragte (frei) > freie aus dem Bereich."""
    r = C["res"].get(mac)
    if r:
        return r
    with LOCK:
        l = S["leases"].get(mac)
        cand = l["ip"] if l and free_for(mac, l["ip"]) else None
        if not cand and req_ip and free_for(mac, req_ip):
            cand = req_ip
            check = True
        else:
            check = False
    if cand and not (check and taken_by_other(mac, cand)):
        return cand
    with LOCK:
        used = {l["ip"]: l["exp"] for l in S["leases"].values()}
        order = []
        for a, b in C["pool"]:
            for i in range(a, b + 1):
                ip = ip_s(i)
                if free_for(mac, ip):
                    order.append((ip in used, used.get(ip, 0), i, ip))
        order.sort()
    for n, (_u, _e, _i, ip) in enumerate(order[:8]):
        if not taken_by_other(mac, ip):
            return ip
    return None


# ======================= DHCP-Server =======================
class Ctx:
    def __init__(self, sock, kind, iface=None):
        self.sock, self.kind, self.iface = sock, kind, iface     # kind: "if" (Karte im Netz) | "any" (Relay)


def sid_for(ctx, dst):
    if ctx.kind == "if" and ctx.iface:
        return ctx.iface["ip"]
    if C.get("server_ip"):
        return C["server_ip"]
    if dst and dst in own_ips():
        return dst
    return my_ip_in_net() or next(iter(local_ips() - {"127.0.0.1"}), "0.0.0.0")


def note_watch(p, ip):
    w = S["watch"].setdefault(p.mac, {"n": 0, "first": round(_now())})
    w.update({"seen": round(_now()), "type": MT.get(p.type, str(p.type)), "n": w["n"] + 1})
    if ip:
        w["ip"] = ip
    if p.host:
        w["host"] = p.host
    sid = p.opt_ip(54)
    if sid:
        w["sid"] = sid
    if p.vendor:
        w["vendor"] = p.vendor


def note_foreign(sid, via, offer=None, src=None):
    if not sid or sid in own_ips():
        return
    with LOCK:
        f = S["foreign"].get(sid)
        new = not f or _now() - f["seen"] > FOREIGN_HOLD
        f = S["foreign"].setdefault(sid, {"first": round(_now()), "n": 0})
        f.update({"seen": round(_now()), "via": via, "n": f["n"] + 1})
        if offer:
            f["offer"] = offer
        if src and src != sid:
            f["src"] = src
    if new:
        log(f"Fremder DHCP-Server {sid} gesehen ({via})" + (" – Pagurus-DHCP bleibt stumm" if C.get("mode") == "on" else ""))
    DIRTY.set()


def accept(p, ctx, src, dst, ifidx):
    """Darf dieses Paket beantwortet werden? Nur im eigenen Netz, nie Broadcasts von fremden Karten."""
    n = C.get("net")
    if not n:
        return False
    g = b2ip(p.giaddr)
    if g != "0.0.0.0":
        return ipaddress.IPv4Address(g) in n
    if ctx.kind == "if":
        return True
    ci = b2ip(p.ciaddr)
    unicast = bool(dst) and dst in own_ips()
    return bool(unicast and ci != "0.0.0.0" and ipaddress.IPv4Address(ci) in n and src == ci)


def send(ctx, pkt, req, mtype, yiaddr):
    g, ci = b2ip(req.giaddr), b2ip(req.ciaddr)
    if g != "0.0.0.0":
        dst = (g, SERVER_PORT)
    elif ci != "0.0.0.0" and mtype != NAK:
        dst = (ci, CLIENT_PORT)
    elif ctx.kind == "if":
        dst = ("255.255.255.255", CLIENT_PORT)
    else:
        return
    try:
        ctx.sock.sendto(pkt, dst)
    except OSError as e:
        S["dhcp_err"] = f"Senden an {dst[0]}: {e}"
        log(S["dhcp_err"])


def handle(p, ctx, src, dst, ifidx):
    if p.op != 1 or not p.type:
        return
    mac = p.mac
    if mac in {d["mac"] for d in ifaces() if d.get("mac")}:     # eigene Test-Anfrage (Pruefung auf fremde Server)
        return
    if ctx.kind == "any" and ifidx and C.get("iface_idx") == ifidx:
        return                                                    # kam ueber die Karte im Netz – erledigt ctx "if"
    if not accept(p, ctx, src, dst, ifidx):
        S["stats"]["ignored"] += 1
        return
    t = p.type
    req_ip = p.opt_ip(50) or (b2ip(p.ciaddr) if p.ciaddr != b"\0\0\0\0" else None)
    sid_opt = p.opt_ip(54)
    my_sid = sid_for(ctx, dst)
    with LOCK:
        note_watch(p, req_ip)
        DIRTY.set()
    if t == REQUEST and sid_opt and sid_opt != my_sid:
        note_foreign(sid_opt, f"Gerät {mac_fmt(mac)} fragt dort an")
        with LOCK:
            l = S["leases"].get(mac)
            if l and l["state"] == "offer":
                l["state"], l["exp"] = "free", _now()
        return
    mode = C.get("mode")
    if mode != "on":
        return
    if blocked():
        return
    via = "relay " + b2ip(p.giaddr) if p.giaddr != b"\0\0\0\0" else ctx.kind
    if t == DISCOVER:
        ip = choose(mac, req_ip)
        if not ip:
            log(f"Kein freie Adresse für {mac_fmt(mac)} ({p.host or '?'})")
            return
        with LOCK:
            l = S["leases"].setdefault(mac, {"first": round(_now())})
            if l.get("state") != "bound" or l.get("ip") != ip or l.get("exp", 0) < _now():
                l.update({"ip": ip, "state": "offer", "exp": _now() + OFFER_HOLD})
            l.update({"seen": round(_now()), "via": via})
            if p.host:
                l["host"] = p.host
            S["stats"]["offer"] += 1
        send(ctx, build(p, OFFER, ip, my_sid), p, OFFER, ip)
    elif t == REQUEST:
        ci = b2ip(p.ciaddr) if p.ciaddr != b"\0\0\0\0" else None
        ip = req_ip
        if not ip:
            return
        res = C["res"].get(mac)
        with LOCK:
            l = S["leases"].get(mac)
            known = bool(l and l.get("ip") == ip)
            ok = (not res or res == ip) and free_for(mac, ip)
        if ok and sid_opt is None and not ci and not known and not res:
            ok = not taken_by_other(mac, ip)            # INIT-REBOOT mit fremder Adresse: uebernehmen, wenn frei
        if not ok:
            with LOCK:
                S["stats"]["nak"] += 1
            log(f"NAK {ip} für {mac_fmt(mac)} {p.host or ''}".rstrip() + (f" (fest: {res})" if res and res != ip else ""))
            send(ctx, build(p, NAK, None, my_sid, flags=0x8000 if p.giaddr != b"\0\0\0\0" else None), p, NAK, None)
            return
        with LOCK:
            l = S["leases"].setdefault(mac, {"first": round(_now())})
            was = l.get("ip") if l.get("state") == "bound" else None
            l.update({"ip": ip, "state": "bound", "exp": _now() + C["lease"], "seen": round(_now()), "via": via})
            if p.host:
                l["host"] = p.host
            if p.vendor:
                l["vendor"] = p.vendor
            S["stats"]["ack"] += 1
        if was != ip:
            log(f"{ip} → {mac_fmt(mac)} {p.host or ''}".rstrip())
        send(ctx, build(p, ACK, ip, my_sid), p, ACK, ip)
    elif t == RELEASE:
        with LOCK:
            l = S["leases"].get(mac)
            if l and l["ip"] == b2ip(p.ciaddr):
                l["state"], l["exp"] = "free", _now()
    elif t == DECLINE:
        ip = p.opt_ip(50)
        if ip:
            with LOCK:
                S["declined"][ip] = _now() + 600
                l = S["leases"].get(mac)
                if l and l["ip"] == ip:
                    l["state"], l["exp"] = "free", _now()
            log(f"{mac_fmt(mac)} meldet {ip} als belegt (DECLINE)")
    elif t == INFORM and p.ciaddr != b"\0\0\0\0":
        send(ctx, build(p, ACK, None, my_sid), p, ACK, None)


def _recv_loop(ctx, gen):
    s = ctx.sock
    while GEN["dhcp"] == gen:
        try:
            r, _, _ = select.select([s], [], [], 1.0)
            if not r:
                continue
            data, anc, _fl, addr = s.recvmsg(2048, socket.CMSG_SPACE(12))
        except (OSError, ValueError):
            if GEN["dhcp"] != gen:
                return
            time.sleep(1)
            continue
        ifidx, dst = None, None
        for lvl, typ, val in anc:
            if lvl == socket.IPPROTO_IP and typ == IP_PKTINFO and len(val) >= 12:
                ifidx = struct.unpack("I", val[:4])[0]
                dst = socket.inet_ntoa(val[8:12])
        p = Pkt.parse(data)
        if not p:
            continue
        try:
            handle(p, ctx, addr[0], dst, ifidx)
        except Exception as e:                                  # ein kaputtes Paket darf den Dienst nicht stoppen
            S["dhcp_err"] = f"{type(e).__name__}: {e}"
            log("Fehler: " + S["dhcp_err"])


def _client_loop(sock, gen):
    """Port 68 auf der Karte im Netz: Antworten fremder Server (Test-DISCOVER und mitgelesene Broadcasts)."""
    while GEN["dhcp"] == gen:
        try:
            r, _, _ = select.select([sock], [], [], 1.0)
            if not r:
                continue
            data, addr = sock.recvfrom(2048)
        except (OSError, ValueError):
            if GEN["dhcp"] != gen:
                return
            time.sleep(1)
            continue
        p = Pkt.parse(data)
        if not p or p.op != 2:
            continue
        sid = p.opt_ip(54) or addr[0]
        if sid in own_ips():
            continue
        with _probe_lock:
            lst = PROBES.get(p.xid)
            if lst is not None:
                lst.append({"server": sid, "src": addr[0], "offer": b2ip(p.yiaddr), "type": MT.get(p.type, "?")})
        note_foreign(sid, "Testanfrage beantwortet" if lst is not None else f"{MT.get(p.type, '?')} mitgelesen",
                     offer=b2ip(p.yiaddr), src=addr[0])


GEN = {"dhcp": 0}
SOCKS = []


def open_dhcp():
    """Sockets (neu) oeffnen: Relay/Unicast auf allen Karten, dazu Broadcast + Port 68 auf der Karte im Netz."""
    GEN["dhcp"] += 1
    gen = GEN["dhcp"]
    for s in SOCKS:
        try:
            s.close()
        except OSError:
            pass
    SOCKS.clear()
    C["iface_idx"] = C["probe_sock"] = C["probe_mac"] = None
    C["iface_eff"] = ""
    if C.get("mode", "off") == "off":
        S["dhcp_err"] = ""
        return
    errs = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
        s.bind(("0.0.0.0", SERVER_PORT))
        SOCKS.append(s)
        threading.Thread(target=_recv_loop, args=(Ctx(s, "any"), gen), daemon=True).start()
    except OSError as e:
        errs.append(f"Port {SERVER_PORT}: {e}")
    name = C.get("iface") or auto_iface()
    C["iface_eff"] = name
    if name:
        d = next((x for x in ifaces() if x["name"] == name), None)
        if not d or not d.get("ip"):
            errs.append(f"Netzwerkkarte {name} fehlt oder hat keine IPv4-Adresse")
        else:
            if C.get("net") and ipaddress.IPv4Address(d["ip"]) not in C["net"]:
                errs.append(f"{name} hat {d['ip']}, liegt nicht im Netz {C['net']}")
            C["iface_idx"] = d["idx"]
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, name.encode())
                s.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
                s.bind(("0.0.0.0", SERVER_PORT))
                SOCKS.append(s)
                threading.Thread(target=_recv_loop, args=(Ctx(s, "if", d), gen), daemon=True).start()
                c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                c.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                c.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                c.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, name.encode())
                c.bind(("0.0.0.0", CLIENT_PORT))
                SOCKS.append(c)
                C["probe_sock"] = c
                C["probe_mac"] = d.get("mac")
                threading.Thread(target=_client_loop, args=(c, gen), daemon=True).start()
            except OSError as e:
                errs.append(f"{name}: {e}")
    S["dhcp_err"] = "; ".join(errs)
    if errs:
        log("DHCP: " + S["dhcp_err"])
    else:
        log(f"DHCP lauscht ({C.get('mode')}): " + (f"Karte {name} ({d['ip']}){' automatisch' if not C.get('iface') else ''} und Relay"
                                                   if name else "nur Relay/Unicast"))


def probe(wait=3.0):
    """Test-DISCOVER auf der Karte im Netz; sammelt Antworten fremder Server."""
    sock, mac = C.get("probe_sock"), C.get("probe_mac")
    if not sock or not mac:
        S["probe"].update({"ts": round(_now()), "err": "nur mit Netzwerkkarte im Gerätenetz möglich", "servers": []})
        return
    xid = random.randint(1, 0xFFFFFFFF)
    with _probe_lock:
        PROBES[xid] = []
    err = ""
    try:
        for _ in range(2):
            sock.sendto(probe_pkt(mac, xid), ("255.255.255.255", SERVER_PORT))
            time.sleep(wait / 2)
    except OSError as e:
        err = str(e)
    with _probe_lock:
        got = PROBES.pop(xid, [])
    srv = {}
    for g in got:
        srv.setdefault(g["server"], g)
    S["probe"] = {"ts": round(_now()), "servers": list(srv.values()), "err": err, "n": S["probe"].get("n", 0) + 1}
    DIRTY.set()


# ======================= DNS =======================
def _names():
    """name -> ip: feste Adressen/Eintraege aus der Cloud, dazu Hostnamen aktueller Leases."""
    with LOCK:
        m = dict(C.get("names") or {})
        t = _now()
        for l in S["leases"].values():
            h = l.get("host")
            if h and l["state"] == "bound" and l["exp"] > t and h not in m:
                m[h] = l["ip"]
    return m


def _qname(b, i):
    labels = []
    jumps = 0
    end = None
    while True:
        if i >= len(b):
            raise ValueError("kurz")
        ln = b[i]
        if ln == 0:
            i += 1
            break
        if ln & 0xC0 == 0xC0:
            if end is None:
                end = i + 2
            i = ((ln & 0x3F) << 8) | b[i + 1]
            jumps += 1
            if jumps > 10:
                raise ValueError("Schleife")
            continue
        labels.append(b[i + 1:i + 1 + ln].decode("ascii", "replace"))
        i += 1 + ln
    return ".".join(labels), (end if end is not None else i)


def _reply(q, qend, rcode, answers=(), aa=True):
    qid, flags = struct.unpack("!HH", q[:4])
    f = 0x8000 | (flags & 0x7900) | 0x0080 | rcode | (0x0400 if aa else 0)
    out = struct.pack("!HHHHHH", qid, f, 1, len(answers), 0, 0) + q[12:qend]
    for typ, data in answers:
        out += b"\xc0\x0c" + struct.pack("!HHIH", typ, 1, 60, len(data)) + data
    return out


def _enc_name(n):
    return b"".join(bytes([len(x)]) + x.encode() for x in n.split(".") if x) + b"\0"


def dns_local(q):
    """Antwort aus der eigenen Tabelle oder None (= weiterleiten)."""
    if len(q) < 17:
        return None
    qd = struct.unpack("!H", q[4:6])[0]
    if qd != 1 or q[2] & 0x80:
        return None
    name, i = _qname(q, 12)
    qtype, qclass = struct.unpack("!HH", q[i:i + 4])
    qend = i + 4
    name = name.lower().rstrip(".")
    dom = C.get("domain") or "lan"
    names = _names()
    if name.endswith(".in-addr.arpa") and qtype in (12, 255):
        parts = name[:-13].split(".")
        if len(parts) == 4:
            ip = ".".join(reversed(parts))
            hit = sorted(n for n, a in names.items() if a == ip)
            if hit:
                return _reply(q, qend, 0, [(12, _enc_name(f"{hit[0]}.{dom}"))])
        return None
    short = None
    if name == dom:
        return _reply(q, qend, 0)
    if name.endswith("." + dom):
        short = name[:-len(dom) - 1]
    elif "." not in name and name:
        short = name
    if short is None:
        return None
    ip = names.get(short)
    if not ip:
        S["dns"]["nx"] += 1
        return _reply(q, qend, 3)                               # NXDOMAIN
    S["dns"]["local"] += 1
    if qtype in (1, 255):
        return _reply(q, qend, 0, [(1, socket.inet_aton(ip))])
    return _reply(q, qend, 0)                                   # AAAA, HTTPS … → keine Daten


def _upstreams():
    me = own_ips()
    return [u for u in (C.get("upstream") or []) if u not in me]


def dns_forward_udp(q):
    for up in _upstreams():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2.5)
        try:
            s.sendto(q, (up, 53))
            while True:
                r, a = s.recvfrom(4096)
                if r[:2] == q[:2]:
                    S["dns"]["fwd"] += 1
                    return r
        except OSError:
            continue
        finally:
            s.close()
    S["dns"]["fail"] += 1
    return None


def dns_forward_tcp(q):
    for up in _upstreams():
        try:
            with socket.create_connection((up, 53), timeout=4) as s:
                s.sendall(struct.pack("!H", len(q)) + q)
                ln = struct.unpack("!H", _readn(s, 2))[0]
                S["dns"]["fwd"] += 1
                return _readn(s, ln)
        except (OSError, struct.error):
            continue
    S["dns"]["fail"] += 1
    return None


def _readn(s, n):
    b = b""
    while len(b) < n:
        x = s.recv(n - len(b))
        if not x:
            raise OSError("zu")
        b += x
    return b


def _servfail(q):
    try:
        _, i = _qname(q, 12)
        return _reply(q, i + 4, 2, aa=False)
    except Exception:
        return None


def _private(ip):
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return any(a in n for n in PRIVATE)


def dns_answer(q, tcp=False):
    S["dns"]["q"] += 1
    try:
        r = dns_local(q)
    except Exception:
        r = None
    if r is not None:
        return r
    return (dns_forward_tcp(q) if tcp else dns_forward_udp(q)) or _servfail(q)


DNS_SOCKS = []
GEN["dns"] = 0


def _dns_udp_loop(s, gen, pool):
    while GEN["dns"] == gen:
        try:
            r, _, _ = select.select([s], [], [], 1.0)
            if not r:
                continue
            q, addr = s.recvfrom(4096)
        except (OSError, ValueError):
            if GEN["dns"] != gen:
                return
            time.sleep(0.5)
            continue
        if not _private(addr[0]):
            continue

        def work(q=q, addr=addr):
            r = dns_answer(q)
            if r:
                try:
                    s.sendto(r, addr)
                except OSError:
                    pass
        pool.submit(work)


class _TcpHandler(socketserver.BaseRequestHandler):
    def handle(self):
        if not _private(self.client_address[0]):
            return
        self.request.settimeout(10)
        try:
            while True:
                ln = struct.unpack("!H", _readn(self.request, 2))[0]
                q = _readn(self.request, ln)
                r = dns_answer(q, tcp=True)
                if not r:
                    return
                self.request.sendall(struct.pack("!H", len(r)) + r)
        except (OSError, struct.error):
            return


class _TcpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def open_dns():
    import concurrent.futures
    GEN["dns"] += 1
    gen = GEN["dns"]
    for s in DNS_SOCKS:
        try:
            s.shutdown() if isinstance(s, socketserver.BaseServer) else s.close()
            if isinstance(s, socketserver.BaseServer):
                s.server_close()
        except OSError:
            pass
    DNS_SOCKS.clear()
    S["dns"]["listen"], S["dns"]["err"] = [], ""
    if not C.get("dns_on") or DNS_PORT <= 0:
        return
    pool = concurrent.futures.ThreadPoolExecutor(16)
    want = os.environ.get("DNS_LISTEN", "").strip()
    addrs = [a.strip() for a in want.split(",") if a.strip()] if want else ["0.0.0.0"]
    errs = []
    for a in list(addrs):
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.bind((a, DNS_PORT))
        except OSError as e:
            u.close()
            if a == "0.0.0.0" and not want:                   # z. B. systemd-resolved auf 127.0.0.53: einzeln binden
                addrs += [d["ip"] for d in ifaces() if d["ip"]]
                errs.append(f"0.0.0.0:{DNS_PORT} belegt ({e.strerror}) – binde einzeln")
                continue
            errs.append(f"{a}:{DNS_PORT}: {e.strerror or e}")
            continue
        DNS_SOCKS.append(u)
        threading.Thread(target=_dns_udp_loop, args=(u, gen, pool), daemon=True).start()
        try:
            t = _TcpServer((a, DNS_PORT), _TcpHandler)
            DNS_SOCKS.append(t)
            threading.Thread(target=t.serve_forever, kwargs={"poll_interval": 1.0}, daemon=True).start()
        except OSError as e:
            errs.append(f"TCP {a}:{DNS_PORT}: {e.strerror or e}")
        S["dns"]["listen"].append(f"{a}:{DNS_PORT}")
    S["dns"]["err"] = "; ".join(errs)
    log(f"DNS lauscht auf {', '.join(S['dns']['listen']) or '–'}" + (f" ({S['dns']['err']})" if errs else ""))


# ======================= NTP (Zeitserver) =======================
NTP_EPOCH = 2208988800        # 1900 -> 1970
NTP_MIN_VALID = 1767225600    # 2026-01-01: davor ist die Rechneruhr sicher falsch
NTP_SOCK = []


def _ntp_ts(t):
    s = int(t)
    return struct.pack("!II", (s + NTP_EPOCH) & 0xFFFFFFFF, int((t - s) * 4294967296) & 0xFFFFFFFF)


def ntp_reply(req, rx):
    """SNTP-Antwort (Server, Stratum 3) auf eine Client-Anfrage – None, wenn keine Antwort."""
    if len(req) < 48:
        return None
    vn, mode = (req[0] >> 3) & 7, req[0] & 7
    if mode != 3 or not 1 <= vn <= 4:
        return None
    if rx < NTP_MIN_VALID:
        S["ntp"]["err"] = "Uhr des Rechners steht vor 2026 – keine Antwort"
        return None
    hdr = struct.pack("!BBbb", (vn << 3) | 4, 3, max(4, min(17, req[2] or 6)), -20)
    hdr += struct.pack("!II", 0x00000400, 0x00000A00)       # Wurzel-Laufzeit ~16 ms, -Streuung ~40 ms
    return hdr + b"PAGU" + _ntp_ts(rx - 64) + req[40:48] + _ntp_ts(rx) + _ntp_ts(time.time())


def _ntp_loop(sock):
    while True:
        try:
            req, addr = sock.recvfrom(512)
        except OSError:
            return
        rx = time.time()
        if not _private(addr[0]):
            continue
        r = ntp_reply(req, rx)
        if r is None:
            continue
        try:
            sock.sendto(r, addr)
        except OSError:
            continue
        n = S["ntp"]
        n["q"] += 1
        n["err"] = ""
        cl = n["clients"]
        cl[addr[0]] = round(rx)
        if len(cl) > 300:
            for k in sorted(cl, key=cl.get)[:len(cl) - 300]:
                cl.pop(k, None)


def open_ntp():
    if NTP_PORT <= 0 or NTP_SOCK:
        return
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        u.bind(("0.0.0.0", NTP_PORT))
    except OSError as e:
        u.close()
        S["ntp"]["err"] = f"Port {NTP_PORT}/UDP: {e.strerror or e}"
        log(f"NTP: {S['ntp']['err']}")
        return
    NTP_SOCK.append(u)
    S["ntp"]["listen"], S["ntp"]["err"] = f"0.0.0.0:{NTP_PORT}", ""
    threading.Thread(target=_ntp_loop, args=(u,), daemon=True).start()
    log(f"Zeitserver (NTP) lauscht auf Port {NTP_PORT}/UDP")


# ======================= Zustand =======================
def load_state():
    try:
        st = json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return
    t = _now()
    for k in ("leases", "watch", "foreign"):
        if isinstance(st.get(k), dict):
            S[k] = st[k]
    S["leases"] = {m: l for m, l in S["leases"].items() if l.get("ip") and l.get("exp", 0) > t - 30 * 86400}
    S["watch"] = {m: w for m, w in S["watch"].items() if w.get("seen", 0) > t - 30 * 86400}
    for e in st.get("log") or []:
        EVENTS.append(e)


def save_state():
    t = _now()
    with LOCK:
        for m in [m for m, l in S["leases"].items() if l.get("state") == "offer" and l["exp"] < t]:
            S["leases"][m]["state"] = "free"
        S["declined"] = {ip: u for ip, u in S["declined"].items() if u > t}
        S["inuse"] = {ip: u for ip, u in S["inuse"].items() if u["until"] > t}
        st = {"ver": VERSION, "ts": round(t), "started": STARTED, "enabled": ENABLED, "cfg_rev": C.get("rev"),
              "mode": C.get("mode"), "iface": C.get("iface"), "block": blocked() if C.get("mode") == "on" else "",
              "active": C.get("mode") == "on" and not blocked() and not S["dhcp_err"],
              "iface_eff": C.get("iface_eff") or "",
              "server_ip": (next((d["ip"] for d in ifaces() if d["name"] == C.get("iface_eff")), None)
                            if C.get("iface_eff") else None) or C.get("server_ip") or my_ip_in_net(),
              "ifaces": [{k: d.get(k) for k in ("name", "ip", "net", "mac")} for d in ifaces()],
              "leases": S["leases"], "watch": S["watch"], "foreign": S["foreign"], "probe": S["probe"],
              "dns": S["dns"], "dhcp_err": S["dhcp_err"], "stats": S["stats"], "ntp": S["ntp"],
              "names": len(_names()), "log": list(EVENTS)[-80:]}
    tmp = STATE_F.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(st, separators=(",", ":")))
        os.replace(tmp, STATE_F)
    except OSError as e:
        print("state.json:", e, flush=True)


STARTED = round(time.time())


def main():
    if not ENABLED:
        print("Pagurus DHCP/DNS ist aus (DHCP=1 in der .env einschalten). Warte.", flush=True)
        while True:
            time.sleep(3600)
    DATA.mkdir(parents=True, exist_ok=True)
    load_state()
    log(f"Pagurus DHCP/DNS {VERSION} startet")
    load_cfg()
    open_dhcp()
    open_dns()
    open_ntp()
    dhcp_key = (C.get("mode") == "off", C.get("iface"), str(C.get("net")))
    dns_key = C.get("dns_on")
    last_m, last_save, last_probe, last_retry = None, 0, 0, _now()
    last_probe_req = C.get("probe_req")
    while True:
        WAKE.wait(2)
        WAKE.clear()
        try:
            m = CFG_F.stat().st_mtime if CFG_F.exists() else None
        except OSError:
            m = None
        t = _now()
        if m != last_m:
            last_m = m
            load_cfg()
        k = (C.get("mode") == "off", C.get("iface"), str(C.get("net")))
        if k != dhcp_key or (S["dhcp_err"] and t - last_retry > 60):
            dhcp_key, last_retry = k, t
            open_dhcp()
        if C.get("dns_on") != dns_key or (C.get("dns_on") and not S["dns"]["listen"] and t - last_retry > 60):
            dns_key, last_retry = C.get("dns_on"), t
            open_dns()
        if NTP_PORT > 0 and not NTP_SOCK and t - last_retry > 60:
            last_retry = t
            open_ntp()
        want_probe = C.get("probe") and C.get("mode") in ("on", "watch") and C.get("probe_sock")
        every = PROBE_EVERY_BLOCKED if (C.get("mode") == "on" and blocked()) else PROBE_EVERY
        if C.get("probe_req") != last_probe_req or (want_probe and t - last_probe > every):
            last_probe_req = C.get("probe_req")
            last_probe = t
            threading.Thread(target=probe, daemon=True).start()
        if DIRTY.is_set() and t - last_save > 2 or t - last_save > 30:
            DIRTY.clear()
            last_save = t
            save_state()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
