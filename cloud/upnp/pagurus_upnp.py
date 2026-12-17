# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus UPnP-Dienst (BETA): Portfreigaben per UPnP-IGD (und optional NAT-PMP/PCP) fuer ein eigenes LAN/VLAN,
fuer das die Cloud der Router ist. Container pagurus-upnp, Host-Netz, miniupnpd.

Abstimmung nur ueber Dateien in /data (= cloud/data/upnp):
  config.json   schreibt die Cloud (Einstellungen → UPnP): an/aus, LAN-Schnittstelle, Uplink, Subnetz, Portbereich …
  cmd/*.json    Auftraege der Cloud (Freigabe loeschen)
  state.json    schreibt dieser Dienst alle 10 s: laeuft, Schnittstellen vorhanden, aktive Freigaben, Fehler
  miniupnpd.conf, upnp.leases, first_seen.json – eigene Dateien
Ohne gueltige LAN-Schnittstelle (mit IPv4 im erlaubten Subnetz) und Uplink startet miniupnpd NICHT.
Firewall: miniupnpd fuehrt seine Ketten MINIUPNPD (filter/nat) selbst; Weiterleitung und NAT fuer das LAN liegen in
eigenen Ketten PAGURUS-UPNP im iptables-Backend von Docker. Beim Stoppen wird alles entfernt.
"""
import ipaddress
import json
import os
import secrets
import signal
import socket
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

VERSION = "1.0.0"
DATA = Path(os.environ.get("DATA_DIR", "/data"))
CFG_F = DATA / "config.json"
STATE_F = DATA / "state.json"
CMD_D = DATA / "cmd"
CONF_F = DATA / "miniupnpd.conf"
LEASE_F = DATA / "upnp.leases"
SEEN_F = DATA / "first_seen.json"
UUID_F = DATA / "uuid"
CHAIN = "PAGURUS-UPNP"
MU = ("MINIUPNPD", "MINIUPNPD-POSTROUTING")
MU_IPT = os.environ.get("UPNP_MINIUPNPD_IPTABLES", "iptables-legacy")   # miniupnpd (libiptc) schreibt hierhin

S = {"proc": None, "conf": None, "status": "aus", "reason": "", "err": "", "ipt": None, "fw": False,
     "seen": {}, "started": 0, "fails": 0, "pub": "", "pub_ts": 0, "pub_err": ""}
STUN_DEFAULT = "stun.sipgate.net:3478"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sh(args, check=False, timeout=15):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        if check:
            raise RuntimeError(f"{' '.join(args)}: {e}")
        return 127, "", str(e)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(args[:6])}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.returncode, r.stdout, r.stderr


# ======================= iptables =======================
def ipt_backend():
    if S["ipt"]:
        return S["ipt"]
    force = os.environ.get("UPNP_IPTABLES", "").strip()
    if force in ("nft", "legacy"):
        S["ipt"] = "iptables-" + force
        return S["ipt"]
    has = {b: "DOCKER" in sh([b, "-w", "5", "-S"])[1] for b in ("iptables-nft", "iptables-legacy")}
    S["ipt"] = "iptables-legacy" if has["iptables-legacy"] and not has["iptables-nft"] else "iptables-nft"
    log("iptables-Backend (Docker):", S["ipt"], "· miniupnpd:", MU_IPT)
    return S["ipt"]


def ipt(*args, table="filter", check=False, b=None):
    return sh([b or ipt_backend(), "-w", "5", "-t", table, *args], check=check)


def ensure_jump(table, parent, rule, b=None):
    if ipt("-C", parent, *rule, table=table, b=b)[0]:
        ipt("-I", parent, "1", *rule, table=table, check=True, b=b)


def chain_reset(table, chain, b=None):
    if ipt("-N", chain, table=table, b=b)[0]:
        ipt("-F", chain, table=table, check=True, b=b)


def drop_jumps(table, parent, chain, b=None):
    rc, out, _ = ipt("-S", parent, table=table, b=b)
    for ln in out.splitlines():
        if ln.startswith(f"-A {parent} ") and ln.endswith(f"-j {chain}"):
            ipt("-D", *ln.split()[1:], table=table, b=b)


def chain_drop(table, parent, chain, b=None):
    drop_jumps(table, parent, chain, b)
    ipt("-F", chain, table=table, b=b)
    ipt("-X", chain, table=table, b=b)


def firewall(c):
    ext, lan, net = c["ext_if"], c["lan_if"], c["subnet"]
    # Ketten fuer miniupnpd (es fuellt sie selbst)
    chain_reset("filter", MU[0], b=MU_IPT)
    chain_reset("nat", MU[0], b=MU_IPT)
    chain_reset("nat", MU[1], b=MU_IPT)
    for t, p, ch, rule in (("nat", "PREROUTING", MU[0], ["-i", ext, "-j", MU[0]]),
                           ("filter", "FORWARD", MU[0], ["-i", ext, "!", "-o", ext, "-j", MU[0]]),
                           ("nat", "POSTROUTING", MU[1], ["-o", ext, "-j", MU[1]])):
        drop_jumps(t, p, ch, b=MU_IPT)
        ensure_jump(t, p, rule, b=MU_IPT)
    # Weiterleitung + NAT fuer das LAN im Backend von Docker
    chain_reset("filter", CHAIN)
    ipt("-A", CHAIN, "-i", ext, "-o", lan, "-m", "conntrack", "--ctstate", "DNAT", "-j", "ACCEPT", check=True)
    ipt("-A", CHAIN, "-i", ext, "-o", lan, "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", "-j", "ACCEPT",
        check=True)
    ipt("-A", CHAIN, "-i", lan, "-o", ext, "-s", net, "-j", "ACCEPT", check=True)
    drop_jumps("filter", "FORWARD", CHAIN)
    ensure_jump("filter", "FORWARD", ["-j", CHAIN])
    chain_reset("nat", CHAIN)
    if c.get("nat", True):
        ipt("-A", CHAIN, "-s", net, "-o", ext, "-j", "MASQUERADE", table="nat", check=True)
    drop_jumps("nat", "POSTROUTING", CHAIN)
    ensure_jump("nat", "POSTROUTING", ["-j", CHAIN])
    S["fw"] = True


def firewall_off():
    if not S["fw"]:
        return
    for t, p, ch in (("nat", "PREROUTING", MU[0]), ("filter", "FORWARD", MU[0]), ("nat", "POSTROUTING", MU[1])):
        chain_drop(t, p, ch, b=MU_IPT)
    chain_drop("filter", "FORWARD", CHAIN)
    chain_drop("nat", "POSTROUTING", CHAIN)
    S["fw"] = False


def flush_mu():
    for t, ch in (("filter", MU[0]), ("nat", MU[0]), ("nat", MU[1])):
        ipt("-F", ch, table=t, b=MU_IPT)


# ======================= Schnittstellen =======================
def host_ifaces():
    rc, out, _ = sh(["ip", "-j", "-4", "addr", "show"])
    res = []
    try:
        for i in json.loads(out or "[]"):
            n = i.get("ifname", "")
            if n == "lo" or n.startswith(("veth", "docker", "br-", "pagurus-wg")):
                continue
            res.append({"name": n, "up": "UP" in (i.get("flags") or []),
                        "ipv4": [f"{a['local']}/{a['prefixlen']}" for a in i.get("addr_info", [])
                                 if a.get("family") == "inet"]})
    except ValueError:
        pass
    return res


def check_ifaces(c):
    """-> (ok, Grund). Ohne LAN-Schnittstelle mit Adresse im Subnetz startet nichts."""
    ifs = {i["name"]: i for i in host_ifaces()}
    lan, ext = c.get("lan_if") or "", c.get("ext_if") or ""
    if not lan:
        return False, "Keine LAN-/VLAN-Schnittstelle gewählt – UPnP startet erst, wenn das LAN steht."
    if not ext:
        return False, "Kein Uplink (Schnittstelle nach außen) gewählt."
    if lan == ext:
        return False, "LAN und Uplink dürfen nicht dieselbe Schnittstelle sein."
    if lan not in ifs:
        return False, f"Schnittstelle {lan} gibt es auf diesem Rechner nicht (VLAN noch nicht angelegt?)."
    if ext not in ifs:
        return False, f"Uplink {ext} gibt es auf diesem Rechner nicht."
    if not ifs[lan]["up"]:
        return False, f"Schnittstelle {lan} ist nicht aktiv."
    try:
        net = ipaddress.ip_network(c.get("subnet") or "", strict=False)
    except ValueError:
        return False, "Erlaubtes Subnetz fehlt oder ist ungültig."
    mine = [a for a in ifs[lan]["ipv4"] if ipaddress.ip_interface(a).ip in net]
    if not mine:
        return False, f"{lan} hat keine Adresse im Subnetz {net} – die Cloud muss dort Router sein."
    if not ifs[ext]["ipv4"]:
        return False, f"Uplink {ext} hat keine IPv4-Adresse."
    return True, ""


# ======================= oeffentliche Adresse (STUN) =======================
def stun(server):
    """Oeffentliche IPv4 per STUN (RFC 5389 Binding Request). -> IP oder '' """
    host, _, port = (server or STUN_DEFAULT).rpartition(":")
    if not host:
        host, port = port, "3478"
    tid = secrets.token_bytes(12)
    req = struct.pack(">HHI", 0x0001, 0, 0x2112A442) + tid
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3)
    try:
        s.sendto(req, (socket.gethostbyname(host), int(port)))
        d, _ = s.recvfrom(2048)
    finally:
        s.close()
    if len(d) < 20 or d[8:20] != tid:
        return ""
    i, end = 20, 20 + struct.unpack(">H", d[2:4])[0]
    while i + 4 <= min(end, len(d)):
        t, ln = struct.unpack(">HH", d[i:i + 4])
        v = d[i + 4:i + 4 + ln]
        if t in (0x0020, 0x0001) and len(v) >= 8 and v[1] == 1:
            ip = struct.unpack(">I", v[4:8])[0]
            if t == 0x0020:
                ip ^= 0x2112A442
            return str(ipaddress.IPv4Address(ip))
        i += 4 + ln + (-ln % 4)
    return ""


def public_ip(c):
    """Feste Adresse aus den Einstellungen, sonst per STUN (alle 10 min)."""
    if c.get("ext_ip"):
        return c["ext_ip"]
    if time.time() - S["pub_ts"] > (600 if S["pub"] else 60):
        S["pub_ts"] = time.time()
        try:
            ip = stun(c.get("stun") or STUN_DEFAULT)
            S["pub"], S["pub_err"] = ip or S["pub"], "" if ip else "STUN ohne Antwort"
        except (OSError, ValueError) as e:
            S["pub_err"] = f"STUN: {e}"
    return S["pub"]


# ======================= miniupnpd =======================
def ports(c):
    a, _, b = str(c.get("ports") or "").partition("-")
    a, b = int(a), int(b or a)
    if not (1 <= a <= b <= 65535):
        raise ValueError("Portbereich ungültig")
    return a, b


def conf_text(c):
    if not UUID_F.exists():
        UUID_F.write_text(str(uuid.uuid4()))
    a, b = ports(c)
    net = ipaddress.ip_network(c["subnet"], strict=False)
    life = int(c.get("max_hours") or 0) * 3600
    lines = [
        "# erzeugt von pagurus_upnp.py – Aenderungen in der Cloud (Einstellungen → UPnP)",
        f"ext_ifname={c['ext_if']}",
        f"listening_ip={c['lan_if']}",
        "http_port=0",
        "enable_upnp=yes",
        f"enable_natpmp={'yes' if c.get('natpmp') else 'no'}",
        "secure_mode=yes",
        "system_uptime=yes",
        "notify_interval=60",
        "clean_ruleset_interval=600",
        f"lease_file={LEASE_F}",
        f"uuid={UUID_F.read_text().strip()}",
        "friendly_name=RiffOS Cloud (BETA)",
        "manufacturer_name=RiffOS",
        "model_name=Pagurus Cloud UPnP",
        "model_number=" + VERSION,
        "serial=00000000",
        "bitrate_up=100000000",
        "bitrate_down=100000000",
    ]
    pub = public_ip(c)
    if pub:
        lines.append(f"ext_ip={pub}")
    if life:
        lines += [f"max_lifetime={life}", "min_lifetime=120"]
    lines += [f"allow {a}-{b} {net} 1-65535", "deny 0-65535 0.0.0.0/0 0-65535", ""]
    return "\n".join(lines)


def mu_alive():
    p = S["proc"]
    return bool(p) and p.poll() is None


def mu_stop():
    if mu_alive():
        S["proc"].terminate()
        try:
            S["proc"].wait(8)
        except subprocess.TimeoutExpired:
            S["proc"].kill()
    S["proc"] = None


def mu_start():
    pid = Path("/run/miniupnpd.pid")
    pid.unlink(missing_ok=True)
    S["proc"] = subprocess.Popen(["miniupnpd", "-d", "-f", str(CONF_F)], stdout=sys.stdout, stderr=sys.stderr)
    S["started"] = time.time()
    time.sleep(1.0)
    if not mu_alive():
        S["fails"] += 1
        raise RuntimeError("miniupnpd beendet sich gleich wieder (Protokoll: docker logs pagurus-upnp)")
    S["fails"] = 0


def apply(c):
    if not c.get("enabled"):
        if mu_alive() or S["fw"]:
            log("UPnP aus")
        mu_stop()
        firewall_off()
        S.update(status="aus", reason="", err="", conf=None)
        return
    ok, why = check_ifaces(c)
    if not ok:
        if mu_alive():
            log("UPnP gestoppt:", why)
        mu_stop()
        firewall_off()
        S.update(status="wartet", reason=why, err="", conf=None)
        return
    txt = conf_text(c)
    if txt != S["conf"] or not mu_alive():
        mu_stop()
        CONF_F.write_text(txt)
        firewall(c)
        mu_start()
        S["conf"] = txt
        log(f"miniupnpd läuft: LAN {c['lan_if']} ({c['subnet']}), Uplink {c['ext_if']}, Ports {c['ports']}")
    S.update(status="läuft", reason="", err="")


# ======================= Freigaben =======================
def leases():
    out = []
    try:
        lines = LEASE_F.read_text().splitlines()
    except OSError:
        return out
    for ln in lines:
        f = ln.split(":", 5)
        if len(f) < 6 or f[0] not in ("TCP", "UDP"):
            continue
        try:
            out.append({"proto": f[0], "ext": int(f[1]), "ip": f[2], "port": int(f[3]),
                        "expires": int(f[4] or 0) or None, "desc": f[5][:120], "line": ln})
        except ValueError:
            continue
    return out


def remove(keys, c):
    """Freigaben (proto, ext) entfernen: miniupnpd anhalten, Zeilen aus der Lease-Datei, Ketten leeren, neu starten."""
    keys = set(keys)
    if not keys:
        return 0
    was = mu_alive()
    mu_stop()
    keep, n = [], 0
    for m in leases():
        if (m["proto"], m["ext"]) in keys:
            n += 1
            S["seen"].pop(f"{m['proto']}:{m['ext']}", None)
        else:
            keep.append(m["line"])
    try:
        LEASE_F.write_text("".join(x + "\n" for x in keep))
    except OSError as e:
        log("Lease-Datei:", e)
    flush_mu()
    if was:
        mu_start()
    log(f"{n} Freigabe(n) entfernt")
    return n


def commands(c):
    try:
        files = sorted(CMD_D.glob("*.json"))
    except OSError:
        return 0
    for f in files:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            d = {}
        f.unlink(missing_ok=True)
        if d.get("act") == "delete":
            remove([(str(d.get("proto", "")).upper(), int(d.get("ext") or 0))], c)
        elif d.get("act") == "clear":
            remove([(m["proto"], m["ext"]) for m in leases()], c)
    return len(files)


def enforce(c):
    """Hoechstdauer durchsetzen (auch fuer Freigaben ohne Ablauf)."""
    now = time.time()
    ms = leases()
    cur = {f"{m['proto']}:{m['ext']}": m for m in ms}
    for k in list(S["seen"]):
        if k not in cur:
            S["seen"].pop(k)
    for k in cur:
        S["seen"].setdefault(k, now)
    try:
        SEEN_F.write_text(json.dumps(S["seen"]))
    except OSError:
        pass
    mx = int(c.get("max_hours") or 0) * 3600
    if mx and mu_alive():
        old = [(m["proto"], m["ext"]) for k, m in cur.items() if now - S["seen"][k] > mx]
        if old:
            remove(old, c)


def write_state(c):
    ms = [{k: v for k, v in m.items() if k != "line"} | {"since": S["seen"].get(f"{m['proto']}:{m['ext']}")}
          for m in leases()]
    ok, why = check_ifaces(c) if c.get("enabled") else (None, "")
    st = {"ts": time.time(), "version": VERSION, "enabled": bool(c.get("enabled")), "status": S["status"],
          "running": mu_alive(), "reason": S["reason"] or why, "err": S["err"], "iface_ok": ok,
          "iptables": (S["ipt"] or "").replace("iptables-", ""), "miniupnpd_iptables": MU_IPT.replace("iptables-", ""),
          "maps": ms, "ifaces": host_ifaces(), "rev": c.get("rev"),
          "public_ip": c.get("ext_ip") or S["pub"], "public_src": "fest" if c.get("ext_ip") else "STUN",
          "public_err": "" if c.get("ext_ip") else S["pub_err"]}
    tmp = STATE_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE_F)


def read_cfg():
    try:
        return json.loads(CFG_F.read_text())
    except (OSError, ValueError):
        return {"enabled": False}


def stop(*_):
    log("Stopp – miniupnpd und Regeln entfernen")
    try:
        mu_stop()
        firewall_off()
    finally:
        sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    DATA.mkdir(parents=True, exist_ok=True)
    CMD_D.mkdir(exist_ok=True)
    try:
        S["seen"] = json.loads(SEEN_F.read_text())
    except (OSError, ValueError):
        S["seen"] = {}
    log(f"Pagurus UPnP {VERSION} (BETA)")
    ipt_backend()
    last_state, last_apply, retry, last_try = 0, None, 0, 0
    while True:
        c = read_cfg()
        key = json.dumps(c, sort_keys=True)
        need = key != last_apply or (c.get("enabled") and S["status"] == "läuft" and not mu_alive()) or \
            (c.get("enabled") and time.time() - last_try > 10)
        if need and time.time() >= retry:
            last_try = time.time()
            try:
                apply(c)
                last_apply = key
            except (RuntimeError, OSError, KeyError, ValueError) as e:
                S.update(err=str(e), status="Fehler", conf=None)
                log("Fehler:", e)
                mu_stop()
                firewall_off()
                retry = time.time() + min(300, 15 * (S["fails"] or 1))
        try:
            if commands(c):
                last_state = 0
            enforce(c)
        except (RuntimeError, OSError, ValueError) as e:
            S["err"] = str(e)
        if time.time() - last_state > 10:
            try:
                write_state(c)
            except OSError as e:
                log("state.json:", e)
            last_state = time.time()
        time.sleep(2)


if __name__ == "__main__":
    main()
