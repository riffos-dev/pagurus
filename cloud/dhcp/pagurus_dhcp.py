#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus DHCP + DNS – Add-on der Pagurus Cloud (DHCP=1 in der .env, Standard aus).

Laeuft als eigener Container mit eigener Adresse direkt im Geraetenetz (macvlan an einer Netzwerkkarte mit VLAN-Tag,
docker-compose.dhcp.yml) oder im Host-Netz hinter einem DHCP-Relay. Kein Paket ausser Python 3. Abstimmung mit der Cloud nur ueber zwei Dateien im Datenordner (cloud/data/net/):
  config.json  schreibt die Cloud (Netze, Bereiche, feste Adressen, Namen, Betriebsart)
  state.json   schreibt dieser Dienst (Leases, gesehene Geraete, fremde DHCP-Server, DNS-Zaehler, Protokoll)
Faellt die Cloud aus, arbeitet der Dienst mit der zuletzt gelesenen config.json weiter.

DHCP
- Mehrere Netze (ab 1.2.0): Hauptnetz auf oberster Ebene von config.json, weitere (z. B. ein zweites VLAN) unter
  scopes[] – je Netz eigene Betriebsart, Bereich, Gateway, Lease-Dauer, feste Adressen und Pruefung auf fremde
  Server. Zuordnung: Karte mit Adresse im Netz (zweites macvlan-Bein) bzw. giaddr des Relays.
- Betriebsart je Netz off | watch (nur mitlesen, nie antworten) | on.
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
Werbefilter (ab 1.3.0, filter.json + filter/block.bin von der Cloud)
- Sperrt Domains aus Filterlisten (Werbung, Tracking, Schadseiten) samt Unterdomains: Antwort 0.0.0.0/:: oder
  NXDOMAIN. Listen liegen als sortierte 64-Bit-Hashes im Speicher (8 Byte je Eintrag, 500 000 Eintraege ≈ 4 MB).
- Eigene Ausnahmen/Sperren, je Geraet (MAC/IP) oder Netz an/aus, Pause, CNAME-Pruefung, Firefox-DoH/iCloud
  Private Relay abschalten. Statistik und Anfragen-Protokoll in filter_state.json.
- Ab 1.5.0 Tageslisten der gesperrten Domains (14 Tage, je Domain Anzahl, Regel, Geraete) in filter_stats.json –
  daraus baut die Cloud den Export „gesperrte Seiten“ (Text/CSV) zur Auswertung.
"""
import array
import bisect
import hashlib
import ipaddress
import json
import os
import random
import re
import select
import socket
import socketserver
import struct
import sys
import threading
import time
from collections import deque
from pathlib import Path

VERSION = "1.5.0"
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
    "sc": {},                 # netz -> {probe, stats, dhcp_err} (Hauptnetz "")
    "dns": {"q": 0, "local": 0, "fwd": 0, "fail": 0, "nx": 0, "err": "", "listen": []},
    "dhcp_err": "",           # Fehler beim Oeffnen der Sockets (alle Netze)
    "ntp": {"q": 0, "listen": "", "err": "", "clients": {}},
}
C = {}                        # aktuelle Konfiguration (abgeleitet, gemeinsame Werte)
SCOPES = []                   # Netze (Bereiche): [0] = Hauptnetz (key ""), weitere z. B. ein zweites VLAN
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


def clean_fqdn(h):
    parts = [clean_host(x) for x in str(h or "").lower().strip().rstrip(".").split(".")]
    return ".".join(parts)[:253] if parts and all(parts) else ""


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
def rk(mac, key):
    """Schluessel fuer Leases/gesehene Geraete/fremde Server: im Hauptnetz die MAC (wie bisher), sonst mac@netz."""
    return mac if not key else f"{mac}@{key}"


def rk_mac(k):
    return str(k).split("@", 1)[0]


def rk_key(k):
    return str(k).split("@", 1)[1] if "@" in str(k) else ""


def _scope(raw, key, glob):
    """Ein Netz (Bereich) aus der Konfiguration. Hauptnetz = oberste Ebene von config.json (key ""), weitere unter
    scopes[] (z. B. ein zweites VLAN)."""
    sc = {"key": key, "name": str(raw.get("name") or ("Gerätenetz" if not key else key))[:40],
          "mode": raw.get("mode", "off"), "iface": re.sub(r"[^A-Za-z0-9_.@-]", "", str(raw.get("iface") or ""))[:15],
          "lease": max(300, int(raw.get("lease") or glob.get("lease") or 86400)), "net": None,
          "relay": bool(raw.get("relay"))}
    if sc["mode"] not in ("off", "watch", "on"):
        sc["mode"] = "off"
    try:
        if raw.get("net"):
            sc["net"] = ipaddress.ip_network(raw["net"], strict=False)
    except ValueError:
        log(f"Netz ungültig: {raw.get('net')}")
    n = sc["net"]
    sc["gateway"] = raw.get("gateway") if _ip_ok(raw.get("gateway")) else None
    sc["dns"] = [x for x in raw.get("dns") or [] if _ip_ok(x)]
    sc["ntp"] = [x for x in raw.get("ntp") or [] if _ip_ok(x)]
    sc["ntp_self"] = bool(raw.get("ntp_self"))
    sc["server_ip"] = raw.get("server_ip") if _ip_ok(raw.get("server_ip")) else None
    pools = []
    for ab in raw.get("pool") or []:
        try:
            a, b = ip_i(ab[0]), ip_i(ab[1])
            if n and a in _net_range(n) and b in _net_range(n) and a <= b:
                pools.append((a, b))
        except (ValueError, TypeError, IndexError):
            pass
    sc["pool"] = pools
    res, res_ip = {}, {}
    for r in raw.get("reservations") or []:
        m, ip = norm_mac(r.get("mac")), r.get("ip")
        if not m or not _ip_ok(ip) or not n or ipaddress.IPv4Address(ip) not in n:
            continue
        res[m] = ip
        res_ip[ip] = m
    sc["res"], sc["res_ip"] = res, res_ip
    return sc


def load_cfg():
    try:
        raw = json.loads(CFG_F.read_text())
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError) as e:
        log(f"config.json unlesbar: {e}")
        return False
    c = {"raw": raw, "rev": raw.get("rev", 0),
         "domain": clean_dom(raw.get("domain") or "lan"), "lease": max(300, int(raw.get("lease") or 86400)),
         "dns_on": raw.get("dns_on", True) is not False, "probe": raw.get("probe", True) is not False,
         "upstream": [u for u in raw.get("upstream") or [] if _ip_ok(u)]}
    scopes = [_scope(raw, "", c)]
    seen = {""}
    for x in raw.get("scopes") or []:
        key = re.sub(r"[^a-z0-9-]", "", str(x.get("key") or "").lower())[:20]
        if not key or key in seen:
            continue
        seen.add(key)
        sc = _scope(x, key, c)
        if sc["net"] and any(o["net"] and o["net"].overlaps(sc["net"]) for o in scopes):
            log(f"Netz {sc['net']} ({sc['name']}) überschneidet sich mit einem anderen – ausgelassen")
            continue
        scopes.append(sc)
    names = {}
    for sc in scopes:                                       # Namen der festen Adressen (alle Netze)
        src = raw if not sc["key"] else next((x for x in raw.get("scopes") or [] if x.get("key") == sc["key"]), {})
        for r in src.get("reservations") or []:
            ip = r.get("ip")
            if norm_mac(r.get("mac")) in sc["res"] and sc["res"].get(norm_mac(r.get("mac"))) == ip:
                for nm in r.get("names") or []:
                    nm = clean_host(nm)
                    if nm and nm not in names:
                        names[nm] = ip
    for r in raw.get("records") or []:
        nm = clean_host(r.get("name"))
        if nm and _ip_ok(r.get("ip")) and nm not in names:
            names[nm] = r["ip"]
    hosts = {}                                  # eigene Namen mit Punkt (z. B. mail.noratech.de → interne IP)
    for r in raw.get("hosts") or []:
        nm = clean_fqdn(r.get("name"))
        if not nm or not _ip_ok(r.get("ip")):
            continue
        if "." in nm:
            hosts.setdefault(nm, r["ip"])
        else:
            names.setdefault(nm, r["ip"])
    c["names"] = names
    c["hosts"] = hosts
    c["probe_req"] = raw.get("probe_req", 0)
    for s in raw.get("seed") or []:            # uebernommene Leases (z. B. aus Technitium), Netz nach Adresse
        m = norm_mac(s.get("mac"))
        if not (m and _ip_ok(s.get("ip")) and float(s.get("exp") or 0) > time.time()):
            continue
        sc = next((x for x in scopes if x["net"] and ipaddress.IPv4Address(s["ip"]) in x["net"]), None)
        if not sc:
            continue
        k = rk(m, sc["key"])
        with LOCK:
            cur = S["leases"].get(k)
            if not cur or cur.get("exp", 0) < time.time():
                S["leases"][k] = {"ip": s["ip"], "exp": float(s["exp"]), "state": "bound", "scope": sc["key"],
                                  "host": clean_host(s.get("host")), "via": "import", "seen": 0, "first": time.time()}
    with LOCK:
        old = {x["key"]: x for x in SCOPES}
        for sc in scopes:                                    # Laufzeitwerte (Sockets) behalten
            for k in RUNTIME:
                if k in old.get(sc["key"], {}):
                    sc[k] = old[sc["key"]][k]
        old_rev = C.get("rev")
        C.clear()
        C.update(c)
        SCOPES[:] = scopes
    if old_rev != c["rev"]:
        log(f"Konfiguration {c['rev']} geladen: " + "; ".join(
            f"{x['name']} {x['mode']}, Netz {x['net'] or '–'}, Karte {x['iface'] or 'automatisch'}, {len(x['res'])} feste"
            for x in scopes) + f", {len(names)} Namen")
    return True


RUNTIME = ("iface_idx", "probe_sock", "probe_mac", "iface_eff", "iface_ip")


def scope(key):
    return next((x for x in SCOPES if x["key"] == key), None)


def scope_for_ip(ip):
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return None
    return next((x for x in SCOPES if x["net"] and a in x["net"]), None)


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


def auto_iface(sc):
    """Karte mit einer Adresse im Netz des Bereichs (z. B. eth0/eth1 im macvlan-Container), sonst ''."""
    n = sc.get("net")
    for d in ifaces():
        if d["ip"] and n and ipaddress.IPv4Address(d["ip"]) in n:
            return d["name"]
    return ""


def my_ip_in_net(sc):
    n = sc.get("net")
    for d in ifaces():
        if d["ip"] and n and ipaddress.IPv4Address(d["ip"]) in n:
            return d["ip"]
    return None


def sc_state(key):
    return S["sc"].setdefault(key, {"probe": {"ts": 0, "servers": [], "err": "", "n": 0}, "dhcp_err": "",
                                    "stats": {"offer": 0, "ack": 0, "nak": 0, "ignored": 0}})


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


def build(sc, req, mtype, yiaddr, sid, extra=True, flags=None):
    lease = sc["lease"]
    o = _opt(53, bytes([mtype])) + _opt(54, socket.inet_aton(sid))
    if mtype in (OFFER, ACK) and extra:
        n = sc["net"]
        if mtype == OFFER or req.type != INFORM:
            o += _opt(51, struct.pack("!I", lease)) + _opt(58, struct.pack("!I", lease // 2)) + \
                 _opt(59, struct.pack("!I", lease * 7 // 8))
        o += _opt(1, n.netmask.packed)
        if sc.get("gateway"):
            o += _opt(3, socket.inet_aton(sc["gateway"]))
        dns = sc["dns"] or ([sid] if C["dns_on"] else [])
        if dns:
            o += _opt(6, b"".join(socket.inet_aton(x) for x in dns[:3]))
        o += _opt(15, C["domain"].encode())
        o += _opt(28, n.broadcast_address.packed)
        ntp = sc["ntp"] or ([sid] if sc.get("ntp_self") and NTP_SOCK else [])
        if ntp:
            o += _opt(42, b"".join(socket.inet_aton(x) for x in ntp[:3]))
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


def blocked(sc):
    """Grund, warum „on“ in diesem Netz gerade nicht antwortet (fremder DHCP-Server), sonst ''."""
    act = active_foreign(sc["key"])
    return f"Fremder DHCP-Server aktiv: {', '.join(sorted(act))}" if act else ""


def active_foreign(key=""):
    t, pr = _now(), sc_state(key)["probe"]
    seen_by_probe = {x["server"] for x in pr.get("servers") or []}
    out = []
    for fk, f in S["foreign"].items():
        if rk_key(fk) != key or t - f["seen"] >= FOREIGN_HOLD:
            continue
        ip = rk_mac(fk)
        if pr.get("ts", 0) > f["seen"] + 1 and not pr.get("err") and ip not in seen_by_probe:
            continue                       # spaeterer Test: dieser Server antwortet nicht mehr
        out.append(ip)
    return out


def own_ips():
    s = local_ips()
    for sc in SCOPES:
        if sc.get("server_ip"):
            s.add(sc["server_ip"])
    return s


def usable(sc, ip):
    n = sc.get("net")
    if not n:
        return False
    a = ipaddress.IPv4Address(ip)
    if a not in n or a in (n.network_address, n.broadcast_address):
        return False
    return ip != sc.get("gateway") and ip not in own_ips() and ip not in C["upstream"]


def free_for(sc, mac, ip, t=None):
    t = t or _now()
    if not usable(sc, ip):
        return False
    owner = sc["res_ip"].get(ip)
    if owner and owner != mac:
        return False
    me = rk(mac, sc["key"])
    for k, l in S["leases"].items():
        if k != me and l["ip"] == ip and l["state"] in ("bound", "offer") and l["exp"] > t:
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


def choose(sc, mac, req_ip):
    """Adresse fuer DISCOVER: fest > bisherige Lease > angefragte (frei) > freie aus dem Bereich."""
    r = sc["res"].get(mac)
    if r:
        return r
    with LOCK:
        l = S["leases"].get(rk(mac, sc["key"]))
        cand = l["ip"] if l and free_for(sc, mac, l["ip"]) else None
        if not cand and req_ip and free_for(sc, mac, req_ip):
            cand = req_ip
            check = True
        else:
            check = False
    if cand and not (check and taken_by_other(mac, cand)):
        return cand
    with LOCK:
        used = {l["ip"]: l["exp"] for l in S["leases"].values()}
        order = []
        for a, b in sc["pool"]:
            for i in range(a, b + 1):
                ip = ip_s(i)
                if free_for(sc, mac, ip):
                    order.append((ip in used, used.get(ip, 0), i, ip))
        order.sort()
    for n, (_u, _e, _i, ip) in enumerate(order[:8]):
        if not taken_by_other(mac, ip):
            return ip
    return None


# ======================= DHCP-Server =======================
class Ctx:
    def __init__(self, sock, kind, iface=None, key=None):
        self.sock, self.kind, self.iface, self.key = sock, kind, iface, key   # kind: "if" (Karte im Netz) | "any"


def sid_for(ctx, sc, dst):
    if ctx.kind == "if" and ctx.iface:
        return ctx.iface["ip"]
    if sc.get("server_ip"):
        return sc["server_ip"]
    if dst and dst in own_ips():
        return dst
    return my_ip_in_net(sc) or my_ip_in_net(SCOPES[0]) or next(iter(local_ips() - {"127.0.0.1"}), "0.0.0.0")


def note_watch(p, ip, key):
    w = S["watch"].setdefault(rk(p.mac, key), {"n": 0, "first": round(_now())})
    w.update({"seen": round(_now()), "type": MT.get(p.type, str(p.type)), "n": w["n"] + 1})
    if key:
        w["scope"] = key
    if ip:
        w["ip"] = ip
    if p.host:
        w["host"] = p.host
    sid = p.opt_ip(54)
    if sid:
        w["sid"] = sid
    if p.vendor:
        w["vendor"] = p.vendor


def note_foreign(sid, via, key, offer=None, src=None):
    if not sid or sid in own_ips():
        return
    fk = rk(sid, key)
    with LOCK:
        f = S["foreign"].get(fk)
        new = not f or _now() - f["seen"] > FOREIGN_HOLD
        f = S["foreign"].setdefault(fk, {"first": round(_now()), "n": 0})
        f.update({"seen": round(_now()), "via": via, "n": f["n"] + 1})
        if key:
            f["scope"] = key
        if offer:
            f["offer"] = offer
        if src and src != sid:
            f["src"] = src
    sc = scope(key) or {}
    if new:
        log(f"Fremder DHCP-Server {sid} gesehen ({via})" + (f" im Netz {sc['name']}" if len(SCOPES) > 1 and sc else "") +
            (" – Pagurus-DHCP bleibt dort stumm" if sc.get("mode") == "on" else ""))
    DIRTY.set()


def accept(p, ctx, src, dst):
    """Netz (Bereich), zu dem dieses Paket gehoert, oder None (nicht beantworten). Nie Broadcasts von fremden Karten:
    Relay (giaddr) → Netz des Relays; Karte im Netz → deren Netz; sonst nur Unicast-Verlaengerung aus einem Netz."""
    g, ci = b2ip(p.giaddr), b2ip(p.ciaddr)
    unicast = bool(dst) and dst in own_ips()
    if g != "0.0.0.0":
        sc = scope_for_ip(g)
    elif unicast and ci != "0.0.0.0" and src == ci and scope_for_ip(ci):
        sc = scope_for_ip(ci)       # Verlaengerung per Unicast: Netz des Geraets, auch wenn sie ueber eine andere
    elif ctx.kind == "if":          # Karte kommt (Relay-Netz: Server-ID ist die Adresse im Hauptnetz)
        sc = scope(ctx.key)
    else:
        sc = None
    return sc if sc and sc.get("net") and sc["mode"] != "off" else None


def send(ctx, pkt, req, mtype, yiaddr, sc):
    g, ci = b2ip(req.giaddr), b2ip(req.ciaddr)
    sock = ctx.sock
    if g != "0.0.0.0":
        dst = (g, SERVER_PORT)
        sock = ANY_SOCK[0] if ANY_SOCK else sock          # Relay: normal routen, nicht an eine Karte gebunden
    elif ci != "0.0.0.0" and mtype != NAK:
        dst = (ci, CLIENT_PORT)
    elif ctx.kind == "if":
        dst = ("255.255.255.255", CLIENT_PORT)
    else:
        return
    try:
        sock.sendto(pkt, dst)
    except OSError as e:
        sc_state(sc["key"])["dhcp_err"] = f"Senden an {dst[0]}: {e}"
        log(sc_state(sc["key"])["dhcp_err"])


def handle(p, ctx, src, dst, ifidx):
    if p.op != 1 or not p.type:
        return
    mac = p.mac
    if mac in {d["mac"] for d in ifaces() if d.get("mac")}:     # eigene Test-Anfrage (Pruefung auf fremde Server)
        return
    if ctx.kind == "any" and ifidx and ifidx in IF_IDX:
        return                                                    # kam ueber eine Karte im Netz – erledigt ctx "if"
    sc = accept(p, ctx, src, dst)
    if not sc:
        IGNORED[0] += 1
        return
    key, ss = sc["key"], sc_state(sc["key"])
    lk = rk(mac, key)
    t = p.type
    req_ip = p.opt_ip(50) or (b2ip(p.ciaddr) if p.ciaddr != b"\0\0\0\0" else None)
    sid_opt = p.opt_ip(54)
    my_sid = sid_for(ctx, sc, dst)
    with LOCK:
        note_watch(p, req_ip, key)
        DIRTY.set()
    if t == REQUEST and sid_opt and sid_opt != my_sid:
        note_foreign(sid_opt, f"Gerät {mac_fmt(mac)} fragt dort an", key)
        with LOCK:
            l = S["leases"].get(lk)
            if l and l["state"] == "offer":
                l["state"], l["exp"] = "free", _now()
        return
    if sc["mode"] != "on":
        return
    if blocked(sc):
        return
    via = "relay " + b2ip(p.giaddr) if p.giaddr != b"\0\0\0\0" else ctx.kind
    if t == DISCOVER:
        ip = choose(sc, mac, req_ip)
        if not ip:
            log(f"Kein freie Adresse für {mac_fmt(mac)} ({p.host or '?'})" + (f" im Netz {sc['name']}" if key else ""))
            return
        with LOCK:
            l = S["leases"].setdefault(lk, {"first": round(_now())})
            if l.get("state") != "bound" or l.get("ip") != ip or l.get("exp", 0) < _now():
                l.update({"ip": ip, "state": "offer", "exp": _now() + OFFER_HOLD})
            l.update({"seen": round(_now()), "via": via, "scope": key})
            if p.host:
                l["host"] = p.host
            ss["stats"]["offer"] += 1
        send(ctx, build(sc, p, OFFER, ip, my_sid), p, OFFER, ip, sc)
    elif t == REQUEST:
        ci = b2ip(p.ciaddr) if p.ciaddr != b"\0\0\0\0" else None
        ip = req_ip
        if not ip:
            return
        res = sc["res"].get(mac)
        with LOCK:
            l = S["leases"].get(lk)
            known = bool(l and l.get("ip") == ip)
            ok = (not res or res == ip) and free_for(sc, mac, ip)
        if ok and sid_opt is None and not ci and not known and not res:
            ok = not taken_by_other(mac, ip)            # INIT-REBOOT mit fremder Adresse: uebernehmen, wenn frei
        if not ok:
            with LOCK:
                ss["stats"]["nak"] += 1
            log(f"NAK {ip} für {mac_fmt(mac)} {p.host or ''}".rstrip() + (f" (fest: {res})" if res and res != ip else ""))
            send(ctx, build(sc, p, NAK, None, my_sid, flags=0x8000 if p.giaddr != b"\0\0\0\0" else None), p, NAK, None, sc)
            return
        with LOCK:
            l = S["leases"].setdefault(lk, {"first": round(_now())})
            was = l.get("ip") if l.get("state") == "bound" else None
            l.update({"ip": ip, "state": "bound", "exp": _now() + sc["lease"], "seen": round(_now()), "via": via,
                      "scope": key})
            if p.host:
                l["host"] = p.host
            if p.vendor:
                l["vendor"] = p.vendor
            ss["stats"]["ack"] += 1
        if was != ip:
            log(f"{ip} → {mac_fmt(mac)} {p.host or ''}".rstrip())
        send(ctx, build(sc, p, ACK, ip, my_sid), p, ACK, ip, sc)
    elif t == RELEASE:
        with LOCK:
            l = S["leases"].get(lk)
            if l and l["ip"] == b2ip(p.ciaddr):
                l["state"], l["exp"] = "free", _now()
    elif t == DECLINE:
        ip = p.opt_ip(50)
        if ip:
            with LOCK:
                S["declined"][ip] = _now() + 600
                l = S["leases"].get(lk)
                if l and l["ip"] == ip:
                    l["state"], l["exp"] = "free", _now()
            log(f"{mac_fmt(mac)} meldet {ip} als belegt (DECLINE)")
    elif t == INFORM and p.ciaddr != b"\0\0\0\0":
        send(ctx, build(sc, p, ACK, None, my_sid), p, ACK, None, sc)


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
            S["pkt_err"] = f"{type(e).__name__}: {e}"
            log("Fehler: " + S["pkt_err"])


def _client_loop(sock, gen, key):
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
        note_foreign(sid, "Testanfrage beantwortet" if lst is not None else f"{MT.get(p.type, '?')} mitgelesen", key,
                     offer=b2ip(p.yiaddr), src=addr[0])


GEN = {"dhcp": 0}
SOCKS = []
ANY_SOCK = []                 # Socket ohne Kartenbindung (Relay/Unicast), fuer Antworten an Relays
IF_IDX = set()                # Karten, auf denen ein Netz eigene Sockets hat
IGNORED = [0]


def open_dhcp():
    """Sockets (neu) oeffnen: Relay/Unicast auf allen Karten, dazu je Netz Broadcast + Port 68 auf seiner Karte."""
    GEN["dhcp"] += 1
    gen = GEN["dhcp"]
    for s in SOCKS:
        try:
            s.close()
        except OSError:
            pass
    SOCKS.clear()
    ANY_SOCK.clear()
    IF_IDX.clear()
    for sc in SCOPES:
        sc["iface_idx"] = sc["probe_sock"] = sc["probe_mac"] = sc["iface_ip"] = None
        sc["iface_eff"] = ""
        sc_state(sc["key"])["dhcp_err"] = ""
    S["dhcp_err"] = ""
    live = [sc for sc in SCOPES if sc["mode"] != "off" and sc["net"]]
    if not live:
        return
    errs = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
        s.bind(("0.0.0.0", SERVER_PORT))
        SOCKS.append(s)
        ANY_SOCK.append(s)
        threading.Thread(target=_recv_loop, args=(Ctx(s, "any"), gen), daemon=True).start()
    except OSError as e:
        errs.append(f"Port {SERVER_PORT}: {e}")
    used = {}
    msgs = []
    for sc in live:
        name = sc["iface"] or auto_iface(sc)
        sc["iface_eff"] = name
        sce = []
        if not name:
            msgs.append(f"{sc['name']}: nur Relay")
            continue
        if name in used:
            sce.append(f"Karte {name} gehört schon zum Netz {used[name]}")
        d = next((x for x in ifaces() if x["name"] == name), None)
        if not sce and (not d or not d.get("ip")):
            sce.append(f"Netzwerkkarte {name} fehlt oder hat keine IPv4-Adresse")
        if sce:
            sc_state(sc["key"])["dhcp_err"] = "; ".join(sce)
            errs += [f"{sc['name']}: {x}" for x in sce]
            continue
        used[name] = sc["name"]
        if ipaddress.IPv4Address(d["ip"]) not in sc["net"]:
            sce.append(f"{name} hat {d['ip']}, liegt nicht im Netz {sc['net']}")
        sc["iface_idx"], sc["iface_ip"] = d["idx"], d["ip"]
        IF_IDX.add(d["idx"])
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, name.encode())
            s.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
            s.bind(("0.0.0.0", SERVER_PORT))
            SOCKS.append(s)
            threading.Thread(target=_recv_loop, args=(Ctx(s, "if", d, sc["key"]), gen), daemon=True).start()
            c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            c.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            c.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            c.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, name.encode())
            c.bind(("0.0.0.0", CLIENT_PORT))
            SOCKS.append(c)
            sc["probe_sock"] = c
            sc["probe_mac"] = d.get("mac")
            threading.Thread(target=_client_loop, args=(c, gen, sc["key"]), daemon=True).start()
        except OSError as e:
            sce.append(f"{name}: {e}")
        if sce:
            sc_state(sc["key"])["dhcp_err"] = "; ".join(sce)
            errs += [f"{sc['name']}: {x}" for x in sce]
        else:
            msgs.append(f"{sc['name']} ({sc['mode']}) Karte {name} ({d['ip']})" + ("" if sc["iface"] else " automatisch"))
    S["dhcp_err"] = "; ".join(errs)
    if errs:
        log("DHCP: " + S["dhcp_err"])
    log("DHCP lauscht: " + ", ".join(msgs or ["–"]) + " und Relay")


def probe(sc, wait=3.0):
    """Test-DISCOVER auf der Karte im Netz; sammelt Antworten fremder Server."""
    ss = sc_state(sc["key"])
    sock, mac = sc.get("probe_sock"), sc.get("probe_mac")
    if not sock or not mac:
        ss["probe"].update({"ts": round(_now()), "err": "nur mit Netzwerkkarte im Netz möglich", "servers": []})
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
    ss["probe"] = {"ts": round(_now()), "servers": list(srv.values()), "err": err, "n": ss["probe"].get("n", 0) + 1}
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


def _reply(q, qend, rcode, answers=(), aa=True, ttl=60):
    qid, flags = struct.unpack("!HH", q[:4])
    f = 0x8000 | (flags & 0x7900) | 0x0080 | rcode | (0x0400 if aa else 0)
    out = struct.pack("!HHHHHH", qid, f, 1, len(answers), 0, 0) + q[12:qend]
    for typ, data in answers:
        out += b"\xc0\x0c" + struct.pack("!HHIH", typ, 1, ttl, len(data)) + data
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
    hosts = C.get("hosts") or {}
    if name.endswith(".in-addr.arpa") and qtype in (12, 255):
        parts = name[:-13].split(".")
        if len(parts) == 4:
            ip = ".".join(reversed(parts))
            hit = sorted(n for n, a in names.items() if a == ip)
            if hit:
                return _reply(q, qend, 0, [(12, _enc_name(f"{hit[0]}.{dom}"))])
            hit = sorted(n for n, a in hosts.items() if a == ip)
            if hit:
                return _reply(q, qend, 0, [(12, _enc_name(hit[0]))])
        return None
    if name in hosts:                                       # eigener Name (Split-DNS): A von hier, Rest weiter
        if qtype in (1, 255):
            S["dns"]["local"] += 1
            return _reply(q, qend, 0, [(1, socket.inet_aton(hosts[name]))])
        if qtype in (28, 65):                               # AAAA/HTTPS leer → Geräte nehmen die interne IPv4
            S["dns"]["local"] += 1
            return _reply(q, qend, 0)
        return None                                         # MX, TXT … von außen
    short = None
    if name == dom:
        return _reply(q, qend, 0)
    if name.endswith("." + dom):
        short = name[:-len(dom) - 1]
    elif "." not in name and name and (qtype in (1, 28, 255) or name in names):
        short = name                                        # einzelnes Wort: nur A/AAAA/ANY lokal
    if short is None:                                       # (DS/DNSKEY für „com“ usw. → weiter, sonst DNSSEC kaputt)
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


def dns_answer(q, tcp=False, client=None):
    S["dns"]["q"] += 1
    t0 = time.time()
    try:
        r = dns_local(q)
    except Exception:
        r = None
    F = FLT
    if F is None:                                       # kein Werbefilter eingerichtet
        if r is not None:
            return r
        return (dns_forward_tcp(q) if tcp else dns_forward_udp(q)) or _servfail(q)
    qi = _qinfo(q)
    if r is not None:
        if qi:
            flt_note(client, qi, "l", "", t0)
        return r
    v = flt_decide(F, q, qi, client) if qi else None       # (Antwort bei Sperre | None, Status, Regel, CNAME pruefen)
    if v and v[0] is not None:
        flt_note(client, qi, v[1], v[2], t0)
        return v[0]
    r = (dns_forward_tcp(q) if tcp else dns_forward_udp(q))
    if r and v and v[3]:
        for cn in _cnames(r)[:8]:
            hit = flt_match(F, cn)
            if hit[0] == "b":
                flt_note(client, qi, "c", f"{hit[1]} (CNAME {cn})", t0)
                return flt_reply(F, q, qi)
    if qi:
        flt_note(client, qi, (v[1] if v else "") or ("f" if r else "x"), v[2] if v else "", t0)
    return r or _servfail(q)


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
            r = dns_answer(q, client=addr[0])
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
                r = dns_answer(q, tcp=True, client=self.client_address[0])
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
            try:
                u.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)   # Spitzen (viele Anfragen auf einmal)
            except OSError:
                pass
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


# ======================= Werbefilter (DNS) =======================
FILTER_F = DATA / "filter.json"         # schreibt die Cloud (Einstellungen, eigene Regeln, Geraete)
FBIN_F = DATA / "filter" / "block.bin"  # baut die Cloud aus den Filterlisten (cloud/app/dnsfilter_build.py)
FSTATE_F = DATA / "filter_state.json"   # schreibt dieser Dienst (Statistik, Protokoll) – fuer die Anzeige
FSTATS_F = DATA / "filter_stats.json"   # schreibt dieser Dienst (Stundenwerte) – ueberlebt einen Neustart
FLT = None                    # aktuelle Filter-Konfiguration (wird als Ganzes ersetzt), None = nicht eingerichtet
FBIN = {"key": None, "block": array.array("Q"), "allow": array.array("Q"), "ts": 0, "err": ""}
FLOCK = threading.Lock()
FST = {"hours": {}, "since": 0, "reset": None,   # hour -> {q, b, qd{}, bd{}, cl{ip: [q, b]}}
       "days": {}}                               # "JJJJ-MM-TT" -> {q, b, over, d{domain: [n, regel, status, {ip: n}]}}
FLOG = deque(maxlen=500)
FDIRTY = threading.Event()
TOP_CAP = 300                 # je Stunde hoechstens so viele verschiedene Domains/Clients zaehlen
DAY_CAP = 20000               # je Tag hoechstens so viele verschiedene gesperrte Domains merken (Export)
DAY_CLI = 30                  # je gesperrter Domain hoechstens so viele Geraete merken
DAY_KEEP = 14                 # Tage
BYPASS = {"use-application-dns.net": "Firefox-DoH aus", "mask.icloud.com": "iCloud Private Relay aus",
          "mask-h2.icloud.com": "iCloud Private Relay aus"}
QTYPES = {1: "A", 2: "NS", 5: "CNAME", 6: "SOA", 12: "PTR", 15: "MX", 16: "TXT", 28: "AAAA", 33: "SRV", 64: "SVCB",
          65: "HTTPS", 255: "ANY"}
_ipmac = {"t": 0, "m": {}}


def h64(name):
    """64-Bit-Hash eines Namens – gleich wie in cloud/app/dnsfilter_build.py."""
    return int.from_bytes(hashlib.blake2b(name.encode("ascii", "ignore"), digest_size=8).digest(), "little")


def _has(arr, h):
    i = bisect.bisect_left(arr, h)
    return i < len(arr) and arr[i] == h


def _dom(d):
    d = str(d or "").strip().lower().rstrip(".")
    for p in ("||", "@@||", "*.", "."):
        if d.startswith(p):
            d = d[len(p):]
    return d.rstrip("^").strip()


def load_filter_bin():
    try:
        st = FBIN_F.stat()
        key = (st.st_size, st.st_mtime)
    except OSError:
        key = None
    if key == FBIN["key"]:
        return
    blk, alw, err = array.array("Q"), array.array("Q"), ""
    if key:
        try:
            with open(FBIN_F, "rb") as f:
                head = f.read(12)
                if head[:4] != b"PGF1":
                    raise ValueError("unbekanntes Format")
                nb, na = int.from_bytes(head[4:8], "little"), int.from_bytes(head[8:12], "little")
                blk.fromfile(f, nb)
                alw.fromfile(f, na)
                if sys.byteorder != "little":
                    blk.byteswap()
                    alw.byteswap()
        except (OSError, ValueError, EOFError) as e:
            err = f"block.bin: {e}"
            blk, alw = array.array("Q"), array.array("Q")
    FBIN.update(key=key, block=blk, allow=alw, ts=round(time.time()), err=err)
    log(f"Werbefilter: {len(blk)} gesperrte Domains geladen, {len(alw)} Ausnahmen" + (f" – {err}" if err else ""))
    FDIRTY.set()


def load_filter():
    """filter.json lesen → FLT (None = Datei fehlt, Filter nicht eingerichtet)."""
    global FLT
    try:
        raw = json.loads(FILTER_F.read_text())
    except FileNotFoundError:
        FLT = None
        return
    except (OSError, ValueError) as e:
        log(f"filter.json unlesbar: {e}")
        return
    rules = []
    for r in raw.get("clients") or []:
        on = bool(r.get("on"))
        if norm_mac(r.get("mac")):
            rules.append(("mac", norm_mac(r["mac"]), on, 999))
        elif _ip_ok(r.get("ip")):
            rules.append(("ip", r["ip"], on, 998))
        elif r.get("net"):
            try:
                n = ipaddress.ip_network(r["net"], strict=False)
                rules.append(("net", n, on, n.prefixlen))
            except ValueError:
                pass
    rules.sort(key=lambda x: -x[3])
    f = {"rev": raw.get("rev"), "on": bool(raw.get("on")), "default": raw.get("default", True) is not False,
         "resp": "nx" if raw.get("resp") == "nx" else "null", "cname": raw.get("cname", True) is not False,
         "bypass": raw.get("bypass", True) is not False, "log": raw.get("log", True) is not False,
         "pause": float(raw.get("pause_until") or 0), "rules": rules,
         "allow": {d for d in map(_dom, raw.get("allow") or []) if d},
         "block": {d for d in map(_dom, raw.get("block") or []) if d}}
    if FST["reset"] is None:
        FST["reset"] = raw.get("reset", 0)
    elif raw.get("reset", 0) != FST["reset"]:
        FST["reset"] = raw.get("reset", 0)
        with FLOCK:
            FST["hours"].clear()
            FST["days"].clear()
            FLOG.clear()
            FST["since"] = round(time.time())
        log("Werbefilter: Statistik zurückgesetzt")
    old = FLT
    FLT = f
    load_filter_bin()
    if not old or old.get("rev") != f["rev"]:
        log(f"Werbefilter {'an' if f['on'] else 'aus'} (Konfiguration {f['rev']}, {len(f['allow'])} Ausnahmen, "
            f"{len(f['block'])} eigene Sperren, {len(rules)} Geräte-/Netzregeln)")
    FDIRTY.set()


def _qinfo(q):
    try:
        if len(q) < 17 or struct.unpack("!H", q[4:6])[0] != 1 or q[2] & 0x80:
            return None
        name, i = _qname(q, 12)
        qtype = struct.unpack("!H", q[i:i + 2])[0]
        return name.lower().rstrip("."), qtype, i + 4
    except (ValueError, struct.error, IndexError):
        return None


def flt_match(F, name):
    """('a'|'b'|'', Regel): eigene Ausnahme > eigene Sperre > Ausnahme aus Liste > Liste. Mit Unterdomains."""
    parts = name.split(".")
    if len(parts) < 2:
        return "", ""
    suf = [".".join(parts[i:]) for i in range(len(parts) - 1)]
    for d in suf:
        if d in F["allow"]:
            return "a", d
    for d in suf:
        if d in F["block"]:
            return "b", d
    blk, alw = FBIN["block"], FBIN["allow"]
    if not blk:
        return "", ""
    hs = [h64(d) for d in suf]
    if alw:
        for d, h in zip(suf, hs):
            if _has(alw, h):
                return "a", d
    for d, h in zip(suf, hs):
        if _has(blk, h):
            return "b", d
    return "", ""


def _client_mac(ip):
    if time.time() - _ipmac["t"] > 30:
        m = {}
        with LOCK:
            for k, l in S["leases"].items():
                if l.get("ip") and l.get("state") == "bound":
                    m[l["ip"]] = rk_mac(k)
        _ipmac.update(t=time.time(), m=m)
    return _ipmac["m"].get(ip)


def flt_client_on(F, ip):
    """Filter fuer diesen Client an? Regeln: MAC/IP vor Netz (kleinstes zuerst), sonst Standard."""
    if not F["on"] or F["pause"] > time.time():
        return False
    if not ip or not F["rules"]:
        return F["default"]
    mac = None
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return F["default"]
    for kind, v, on, _ in F["rules"]:
        if kind == "mac":
            mac = mac if mac is not None else (_client_mac(ip) or "")
            if mac == v:
                return on
        elif kind == "ip":
            if ip == v:
                return on
        elif a in v:
            return on
    return F["default"]


def flt_reply(F, q, qi):
    _, qtype, qend = qi
    if F["resp"] == "nx":
        return _reply(q, qend, 3, aa=False, ttl=10)
    if qtype == 1:
        return _reply(q, qend, 0, [(1, b"\0\0\0\0")], aa=False, ttl=10)
    if qtype == 28:
        return _reply(q, qend, 0, [(28, b"\0" * 16)], aa=False, ttl=10)
    return _reply(q, qend, 0, aa=False, ttl=10)                # NODATA (HTTPS, TXT …)


def flt_decide(F, q, qi, client):
    """→ (Antwort | None, Status, Regel, CNAME pruefen). Status: b gesperrt, a erlaubt (Ausnahme), o Filter aus,
    p Umgehung abgeschaltet (Firefox-DoH/iCloud Private Relay → NXDOMAIN)."""
    name, qtype, qend = qi
    if not flt_client_on(F, client):
        return None, "o" if F["on"] else "", "", False
    if F["bypass"] and name in BYPASS:
        return _reply(q, qend, 3, aa=False, ttl=10), "p", BYPASS[name], False
    if qtype == 12 or name.endswith(".arpa"):
        return None, "", "", False
    k, rule = flt_match(F, name)
    if k == "b":
        return flt_reply(F, q, qi), "b", rule, False
    if k == "a":
        return None, "a", rule, False
    return None, "", "", F["cname"]


def _cnames(r):
    """CNAME-Ziele aus einer DNS-Antwort."""
    out = []
    try:
        qd, an = struct.unpack("!HH", r[4:8])
        i = 12
        for _ in range(qd):
            _, i = _qname(r, i)
            i += 4
        for _ in range(min(an, 30)):
            _, i = _qname(r, i)
            typ, _, _, rdl = struct.unpack("!HHIH", r[i:i + 10])
            i += 10
            if typ == 5:
                out.append(_qname(r, i)[0].lower().rstrip("."))
            i += rdl
    except (ValueError, struct.error, IndexError):
        pass
    return out


def flt_note(client, qi, status, rule, t0):
    """Zaehlen + Protokoll. status: b gesperrt, c gesperrt per CNAME, a Ausnahme, f weitergeleitet, l eigener Name,
    x Fehler, o Filter fuer dieses Geraet aus, p Umgehung abgeschaltet."""
    F = FLT
    if F is None:
        return
    t = time.time()
    name, qtype = qi[0], qi[1]
    blocked = status in ("b", "c", "p")
    hr = int(t // 3600) * 3600
    with FLOCK:
        H = FST["hours"].get(hr)
        if H is None:
            H = FST["hours"][hr] = {"q": 0, "b": 0, "qd": {}, "bd": {}, "cl": {}}
            _flt_trim(hr)
        H["q"] += 1
        dk = time.strftime("%Y-%m-%d", time.localtime(t))
        D = FST["days"].get(dk)
        if D is None:
            D = FST["days"][dk] = {"q": 0, "b": 0, "over": 0, "d": {}}
            for k in sorted(FST["days"])[:-DAY_KEEP]:
                del FST["days"][k]
        D["q"] += 1
        if blocked:
            D["b"] += 1
            e = D["d"].get(name)
            if e is None and len(D["d"]) < DAY_CAP:
                e = D["d"][name] = [0, rule or "", status, {}]
            if e is None:
                D["over"] += 1
            else:
                e[0] += 1
                if client and (client in e[3] or len(e[3]) < DAY_CLI):
                    e[3][client] = e[3].get(client, 0) + 1
            H["b"] += 1
            if name in H["bd"] or len(H["bd"]) < TOP_CAP:
                H["bd"][name] = H["bd"].get(name, 0) + 1
        if name in H["qd"] or len(H["qd"]) < TOP_CAP:
            H["qd"][name] = H["qd"].get(name, 0) + 1
        if client:
            c = H["cl"].get(client)
            if c is None and len(H["cl"]) < TOP_CAP:
                c = H["cl"][client] = [0, 0]
            if c is not None:
                c[0] += 1
                c[1] += 1 if blocked else 0
        if F["log"]:
            FLOG.append([round(t, 1), client or "", name, QTYPES.get(qtype, str(qtype)), status, rule,
                         round((t - t0) * 1000)])
    FDIRTY.set()


def _flt_trim(hr):
    """Stunden aelter als 7 Tage weg, Top-Listen nur fuer die letzten 24 h behalten."""
    for h in list(FST["hours"]):
        if h < hr - 7 * 86400:
            del FST["hours"][h]
        elif h <= hr - 86400 and FST["hours"][h].get("qd"):
            FST["hours"][h].update(qd={}, bd={}, cl={})


def _top(d, n=25):
    return sorted(d.items(), key=lambda x: -x[1])[:n]


def flt_save(full=False):
    """filter_state.json (Anzeige) und – mit full – filter_stats.json (Stundenwerte fuer einen Neustart)."""
    F = FLT
    t = time.time()
    with FLOCK:
        hrs = dict(FST["hours"])
        day = [H for h, H in hrs.items() if h > t - 86400]
        qd, bd, cl = {}, {}, {}
        for H in day:
            for k, v in H["qd"].items():
                qd[k] = qd.get(k, 0) + v
            for k, v in H["bd"].items():
                bd[k] = bd.get(k, 0) + v
            for k, v in H["cl"].items():
                x = cl.setdefault(k, [0, 0])
                x[0] += v[0]
                x[1] += v[1]
        out = {"ver": VERSION, "ts": round(t), "since": FST["since"], "rev": (F or {}).get("rev"),
               "on": bool(F and F["on"]), "pause": (F or {}).get("pause", 0),
               "loaded": {"block": len(FBIN["block"]), "allow": len(FBIN["allow"]), "ts": FBIN["ts"],
                          "err": FBIN["err"], "bytes": 8 * (len(FBIN["block"]) + len(FBIN["allow"]))},
               "q24": sum(H["q"] for H in day), "b24": sum(H["b"] for H in day),
               "series": sorted([h, H["q"], H["b"]] for h, H in hrs.items()),
               "top_q": _top(qd), "top_b": _top(bd),
               "top_c": sorted(([k, v[0], v[1]] for k, v in cl.items()), key=lambda x: -x[1])[:25],
               "log": list(FLOG)[-300:]}
        keep = {str(h): H for h, H in hrs.items()} if full else None
        lg = list(FLOG) if full else None
        days = {k: {"q": D["q"], "b": D["b"], "over": D["over"],
                    "d": {n: [e[0], e[1], e[2], dict(e[3])] for n, e in D["d"].items()}}
                for k, D in FST["days"].items()} if full else None
    for path, data in ((FSTATE_F, out),
                       (FSTATS_F, {"since": FST["since"], "ts": round(t), "hours": keep, "log": lg, "days": days}
                        if full else None)):
        if data is None:
            continue
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            os.replace(tmp, path)
        except OSError as e:
            print(f"{path.name}:", e, flush=True)


def flt_load_stats():
    try:
        st = json.loads(FSTATS_F.read_text())
    except (OSError, ValueError):
        FST["since"] = round(time.time())
        return
    FST["since"] = st.get("since") or round(time.time())
    for h, H in (st.get("hours") or {}).items():
        try:
            FST["hours"][int(h)] = {"q": int(H.get("q", 0)), "b": int(H.get("b", 0)), "qd": dict(H.get("qd") or {}),
                                    "bd": dict(H.get("bd") or {}), "cl": dict(H.get("cl") or {})}
        except (ValueError, TypeError, AttributeError):
            continue
    for e in st.get("log") or []:
        FLOG.append(e)
    for k, D in sorted((st.get("days") or {}).items())[-DAY_KEEP:]:
        try:
            FST["days"][str(k)] = {"q": int(D.get("q", 0)), "b": int(D.get("b", 0)), "over": int(D.get("over", 0)),
                                   "d": {str(n): [int(e[0]), str(e[1] or ""), str(e[2] or "b"), dict(e[3] or {})]
                                         for n, e in (D.get("d") or {}).items()}}
        except (ValueError, TypeError, AttributeError, IndexError):
            continue
    _flt_trim(int(time.time() // 3600) * 3600)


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


def _sc_out(sc):
    """Zustand eines Netzes fuer state.json."""
    ss = sc_state(sc["key"])
    blk = blocked(sc) if sc["mode"] == "on" else ""
    ip = sc.get("iface_ip") or sc.get("server_ip") or my_ip_in_net(sc)
    return {"key": sc["key"], "name": sc["name"], "net": str(sc["net"]) if sc["net"] else "", "mode": sc["mode"],
            "iface": sc["iface"], "iface_eff": sc.get("iface_eff") or "", "server_ip": ip, "block": blk,
            "active": sc["mode"] == "on" and not blk and not ss["dhcp_err"], "probe": ss["probe"],
            "stats": ss["stats"], "dhcp_err": ss["dhcp_err"], "relay": sc.get("relay", False)}


def save_state():
    t = _now()
    with LOCK:
        for m in [m for m, l in S["leases"].items() if l.get("state") == "offer" and l["exp"] < t]:
            S["leases"][m]["state"] = "free"
        S["declined"] = {ip: u for ip, u in S["declined"].items() if u > t}
        S["inuse"] = {ip: u for ip, u in S["inuse"].items() if u["until"] > t}
        scs = {sc["key"]: _sc_out(sc) for sc in SCOPES}
        main = scs.get("") or {}
        st = {"ver": VERSION, "ts": round(t), "started": STARTED, "enabled": ENABLED, "cfg_rev": C.get("rev"),
              # Hauptnetz wie bisher auf oberster Ebene, alle Netze unter scopes
              "mode": main.get("mode"), "iface": main.get("iface"), "block": main.get("block", ""),
              "active": bool(main.get("active")) and not S["dhcp_err"], "iface_eff": main.get("iface_eff") or "",
              "server_ip": main.get("server_ip"), "probe": main.get("probe") or {}, "stats": main.get("stats") or {},
              "scopes": scs, "ignored": IGNORED[0], "pkt_err": S.get("pkt_err", ""),
              "ifaces": [{k: d.get(k) for k in ("name", "ip", "net", "mac")} for d in ifaces()],
              "leases": S["leases"], "watch": S["watch"], "foreign": S["foreign"],
              "dns": S["dns"], "dhcp_err": S["dhcp_err"], "ntp": S["ntp"],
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
    flt_load_stats()
    load_filter()
    open_dhcp()
    open_dns()
    open_ntp()
    dhcp_key = _dhcp_key()
    dns_key = C.get("dns_on")
    last_m, last_save, last_retry = None, 0, _now()
    last_fm, last_fsave, last_fstats, last_fbin = _mtime(FILTER_F), 0, _now(), _now()
    last_probe = {}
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
        k = _dhcp_key()
        if k != dhcp_key or (S["dhcp_err"] and t - last_retry > 60):
            dhcp_key, last_retry = k, t
            open_dhcp()
        if C.get("dns_on") != dns_key or (C.get("dns_on") and not S["dns"]["listen"] and t - last_retry > 60):
            dns_key, last_retry = C.get("dns_on"), t
            open_dns()
        if NTP_PORT > 0 and not NTP_SOCK and t - last_retry > 60:
            last_retry = t
            open_ntp()
        req = C.get("probe_req") != last_probe_req
        last_probe_req = C.get("probe_req")
        for sc in list(SCOPES):
            want = C.get("probe") and sc["mode"] in ("on", "watch") and sc.get("probe_sock")
            every = PROBE_EVERY_BLOCKED if (sc["mode"] == "on" and blocked(sc)) else PROBE_EVERY
            if (req and sc["mode"] != "off") or (want and t - last_probe.get(sc["key"], 0) > every):
                last_probe[sc["key"]] = t
                threading.Thread(target=probe, args=(sc,), daemon=True).start()
        if DIRTY.is_set() and t - last_save > 2 or t - last_save > 30:
            DIRTY.clear()
            last_save = t
            save_state()
        fm = _mtime(FILTER_F)
        if fm != last_fm:
            last_fm = fm
            load_filter()
        elif FLT is not None and t - last_fbin > 10:
            last_fbin = t
            load_filter_bin()                                # neue Listen ohne neue filter.json
        if FLT is not None and (FDIRTY.is_set() and t - last_fsave > 5 or t - last_fsave > 60):
            FDIRTY.clear()
            last_fsave = t
            full = t - last_fstats > 300
            if full:
                last_fstats = t
            flt_save(full)


def _mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return None


def _dhcp_key():
    return tuple((sc["key"], sc["mode"] == "off", sc["iface"], str(sc["net"])) for sc in SCOPES)


def _term(*_):
    if FLT is not None:
        flt_save(True)                                   # Stundenwerte beim Stoppen des Containers sichern
    sys.exit(0)


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, _term)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
