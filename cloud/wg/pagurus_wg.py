# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus VPN-Dienst (BETA): WireGuard-Server neben der Cloud (Container pagurus-wg, Host-Netz).

Abstimmung nur ueber Dateien in /data (= cloud/data/wg):
  config.json  schreibt die Cloud (Einstellungen → VPN): an/aus, Port, VPN-Netz, erreichbare Netze, Clients
  server.key   privater Schluessel des Servers (legt die Cloud an, verlaesst den Rechner nie)
  state.json   schreibt dieser Dienst alle 15 s: Modus kernel/userspace, Fehler, Clients (Handshake, rx/tx, Endpoint),
               Netzwerkkarten des Rechners (fuer die Auswahl in der Cloud)
Aenderungen werden ohne Neustart uebernommen (wg syncconf). NAT/Weiterleitung nur in eigenen Ketten PAGURUS-WG
(filter + nat), im selben iptables-Backend wie Docker; DOCKER-USER und Docker-Ketten bleiben unberuehrt. Beim Stoppen
(SIGTERM) oder Ausschalten wird alles wieder entfernt. Routing des Rechners (MQTT, Weboberflaeche) bleibt wie es ist.
"""
import ipaddress
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

VERSION = "1.1.0"
DATA = Path(os.environ.get("DATA_DIR", "/data"))
CFG_F = DATA / "config.json"
STATE_F = DATA / "state.json"
KEY_F = DATA / "server.key"
IFACE = os.environ.get("WG_IFACE", "pagurus-wg")[:15]
CHAIN = "PAGURUS-WG"
RUN_CONF = Path("/run/pagurus-wg.conf")

S = {"mode": "off", "err": "", "warn": [], "applied": None, "rev": None, "proc": None, "ipt": None,
     "kernel_err": "", "dns": None, "dns_ts": 0, "fwd": None}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sh(args, check=False, inp=None, timeout=15):
    try:
        r = subprocess.run(args, input=inp, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        if check:
            raise RuntimeError(f"{' '.join(args)}: {e}")
        return 127, "", str(e)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(args[:4])}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.returncode, r.stdout, r.stderr


# ======================= iptables (gleiches Backend wie Docker) =======================
def ipt_backend():
    """Docker legt seine Ketten in iptables-nft oder iptables-legacy an – wir nehmen dasselbe Backend."""
    if S["ipt"]:
        return S["ipt"]
    force = os.environ.get("WG_IPTABLES", "").strip()
    if force in ("nft", "legacy"):
        S["ipt"] = "iptables-" + force
        return S["ipt"]
    found = {}
    for b in ("iptables-nft", "iptables-legacy"):
        rc, out, _ = sh([b, "-w", "5", "-S"])
        found[b] = (rc == 0, "DOCKER" in out, len(out.splitlines()))
    if found["iptables-legacy"][1] and not found["iptables-nft"][1]:
        S["ipt"] = "iptables-legacy"
    elif found["iptables-nft"][1]:
        S["ipt"] = "iptables-nft"
    elif found["iptables-legacy"][2] > 3 and found["iptables-nft"][2] <= 3:
        S["ipt"] = "iptables-legacy"
    else:
        S["ipt"] = "iptables-nft"
    log("iptables-Backend:", S["ipt"])
    return S["ipt"]


def ipt(*args, table="filter", check=False):
    return sh([ipt_backend(), "-w", "5", "-t", table, *args], check=check)


def ensure_jump(table, parent, chain):
    if ipt("-C", parent, "-j", chain, table=table)[0]:
        ipt("-I", parent, "1", "-j", chain, table=table, check=True)


def chain_reset(table, chain):
    if ipt("-N", chain, table=table)[0]:
        ipt("-F", chain, table=table, check=True)


def chain_drop(table, parent, chain):
    for _ in range(20):
        if ipt("-D", parent, "-j", chain, table=table)[0]:
            break
    ipt("-F", chain, table=table)
    ipt("-X", chain, table=table)


def firewall(c):
    net = c["net"]
    nets = c.get("nets") or []
    full = any(n == "0.0.0.0/0" for n in nets)
    chain_reset("filter", CHAIN)
    # Antworten zu den Clients
    ipt("-A", CHAIN, "-o", IFACE, "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", "-j", "ACCEPT", check=True)
    # Ziele auf diesem Rechner, die Docker per DNAT weiterreicht (Weboberflaeche 8080, MQTT 1883): Dockers Regeln
    ipt("-A", CHAIN, "-i", IFACE, "-m", "conntrack", "--ctstate", "DNAT", "-j", "RETURN", check=True)
    if c.get("c2c"):
        ipt("-A", CHAIN, "-i", IFACE, "-o", IFACE, "-j", "ACCEPT", check=True)
    for n in (["0.0.0.0/0"] if full else nets):
        ipt("-A", CHAIN, "-i", IFACE, "-d", n, "-j", "ACCEPT", check=True)
    ipt("-A", CHAIN, "-i", IFACE, "-j", "DROP", check=True)
    ensure_jump("filter", "FORWARD", CHAIN)
    chain_reset("nat", CHAIN)
    if c.get("nat", True):
        if full:
            ipt("-A", CHAIN, "-s", net, "!", "-d", net, "!", "-o", IFACE, "-j", "MASQUERADE", table="nat", check=True)
        else:
            for n in nets:
                ipt("-A", CHAIN, "-s", net, "-d", n, "!", "-o", IFACE, "-j", "MASQUERADE", table="nat", check=True)
    ensure_jump("nat", "POSTROUTING", CHAIN)


def firewall_off():
    if not S["ipt"]:
        return
    chain_drop("filter", "FORWARD", CHAIN)
    chain_drop("nat", "POSTROUTING", CHAIN)


def ip_forward():
    p = Path("/proc/sys/net/ipv4/ip_forward")
    try:
        if p.read_text().strip() == "1":
            return True
        p.write_text("1\n")
        return p.read_text().strip() == "1"
    except OSError:
        return False


# ======================= Schnittstelle =======================
RIFACE = os.environ.get("WG_RELAY_IFACE", "pagurus-rl")[:15]
RELAY_KEY_F = DATA / "relay.key"
RUN_RCONF = Path("/run/pagurus-rl.conf")
PROCS = {}                          # Schnittstelle -> wireguard-go-Prozess
MODES = {}                          # Schnittstelle -> kernel | userspace


def link_exists(name=IFACE):
    return sh(["ip", "link", "show", "dev", name])[0] == 0


def proc_alive(name=IFACE):
    p = PROCS.get(name)
    return bool(p) and p.poll() is None


def iface_up(name=IFACE):
    """Kernel-Modul versuchen, sonst wireguard-go. -> 'kernel' | 'userspace'"""
    if link_exists(name):
        m = MODES.get(name)
        if m == "kernel" or (m == "userspace" and proc_alive(name)):
            return m
        # Rest eines frueheren Laufs: neu anlegen
        sh(["ip", "link", "del", "dev", name])
    rc, _, err = sh(["ip", "link", "add", "dev", name, "type", "wireguard"])
    if rc == 0:
        S["kernel_err"] = ""
        MODES[name] = "kernel"
        return "kernel"
    S["kernel_err"] = (err or "").strip()[:200]
    if not Path("/dev/net/tun").exists():
        raise RuntimeError("Kein WireGuard-Kernelmodul und kein /dev/net/tun für wireguard-go. Proxmox-LXC: auf dem "
                           "Host »modprobe wireguard« (dauerhaft: wireguard in /etc/modules) oder /dev/net/tun an den "
                           "Container durchreichen.")
    env = dict(os.environ, WG_PROCESS_FOREGROUND="1", LOG_LEVEL="error")
    PROCS[name] = subprocess.Popen(["wireguard-go", "-f", name], env=env, stdout=sys.stdout, stderr=sys.stderr)
    for _ in range(50):
        if link_exists(name):
            MODES[name] = "userspace"
            return "userspace"
        if PROCS[name].poll() is not None:
            break
        time.sleep(0.1)
    raise RuntimeError("wireguard-go startet nicht (Rechte? cap_add NET_ADMIN und /dev/net/tun nötig)")


def iface_down(name=IFACE):
    p = PROCS.pop(name, None)
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
    MODES.pop(name, None)
    if link_exists(name):
        sh(["ip", "link", "del", "dev", name])


def addr_put(name, want, mtu):
    rc, out, _ = sh(["ip", "-j", "-4", "addr", "show", "dev", name])
    have = []
    try:
        for i in json.loads(out or "[]"):
            have += [f"{a['local']}/{a['prefixlen']}" for a in i.get("addr_info", [])]
    except ValueError:
        pass
    if have != [want]:
        sh(["ip", "-4", "addr", "flush", "dev", name])
        sh(["ip", "-4", "addr", "add", want, "dev", name], check=True)
    sh(["ip", "link", "set", "dev", name, "mtu", str(int(mtu)), "up"], check=True)


# ======================= Relay (z. B. netcup-Server mit fester IP) =======================
# Die Cloud baut selbst einen Tunnel zum Relay auf (pagurus-rl, Keepalive). Das Relay leitet den oeffentlichen
# VPN-Port per DNAT durch diesen Tunnel an die Cloud weiter – zuhause keine Portfreigabe, kein DynDNS.
def relay_apply(r):
    if not r or not r.get("enabled"):
        if link_exists(RIFACE):
            log("Relay aus")
        iface_down(RIFACE)
        S["relay"] = None
        return
    if not RELAY_KEY_F.exists():
        raise RuntimeError("relay.key fehlt – die Cloud legt ihn beim Einschalten des Relays an")
    m = iface_up(RIFACE)
    lines = ["[Interface]", f"PrivateKey = {RELAY_KEY_F.read_text().strip()}", "",
             "[Peer]", f"PublicKey = {r['peer_pub']}", f"AllowedIPs = {r['peer_ip']}/32",
             f"Endpoint = {r['endpoint']}", f"PersistentKeepalive = {int(r.get('keepalive') or 25)}", ""]
    RUN_RCONF.write_text("\n".join(lines))
    os.chmod(RUN_RCONF, 0o600)
    sh(["wg", "syncconf", RIFACE, str(RUN_RCONF)], check=True)
    addr_put(RIFACE, r["addr"], r.get("mtu") or 1420)
    if S.get("relay") != r["endpoint"]:
        log(f"Relay-Tunnel zu {r['endpoint']} ({'Kernel' if m == 'kernel' else 'wireguard-go'})")
    S["relay"] = r["endpoint"]


def relay_state():
    if not link_exists(RIFACE):
        return None
    rc, out, _ = sh(["wg", "show", RIFACE, "dump"])
    lines = out.strip().splitlines() if rc == 0 else []
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) >= 8:
            return {"endpoint": "" if f[2] == "(none)" else f[2], "hs": int(f[4] or 0), "rx": int(f[5] or 0),
                    "tx": int(f[6] or 0)}
    return {"hs": 0}


def wg_conf(c):
    key = KEY_F.read_text().strip()
    lines = ["[Interface]", f"PrivateKey = {key}", f"ListenPort = {int(c['port'])}", ""]
    for p in c.get("peers") or []:
        if not p.get("enabled", True) or not p.get("pub"):
            continue
        lines += ["[Peer]", f"PublicKey = {p['pub']}", f"AllowedIPs = {p['ip']}/32"]
        if p.get("psk"):
            lines.append(f"PresharedKey = {p['psk']}")
        lines.append("")
    return "\n".join(lines)


def addr_set(c):
    n = ipaddress.ip_network(c["net"], strict=False)
    addr_put(IFACE, f"{c.get('server_ip') or n[1]}/{n.prefixlen}", c.get("mtu") or 1420)


def apply(c):
    if not c.get("enabled"):
        if S["mode"] != "off" or link_exists():
            log("VPN aus")
        iface_down()
        relay_apply(None)
        firewall_off()
        S.update(mode="off", err="", warn=[])
        return
    if not KEY_F.exists():
        raise RuntimeError("server.key fehlt – die Cloud legt ihn beim Einschalten an")
    mode = iface_up()
    if mode != S["mode"]:
        log("WireGuard läuft:", "Kernel" if mode == "kernel" else "wireguard-go (Userspace)",
            S["kernel_err"] and f"(Kernel: {S['kernel_err']})" or "")
    S["mode"] = mode
    RUN_CONF.write_text(wg_conf(c))
    os.chmod(RUN_CONF, 0o600)
    sh(["wg", "syncconf", IFACE, str(RUN_CONF)], check=True)
    addr_set(c)
    warn = []
    S["fwd"] = ip_forward()
    if not S["fwd"]:
        warn.append("Weiterleitung (ip_forward) ist aus und lässt sich aus dem Container nicht einschalten – auf dem "
                    "Rechner: sysctl -w net.ipv4.ip_forward=1 (dauerhaft in /etc/sysctl.conf)")
    firewall(c)
    try:
        relay_apply(c.get("relay"))
    except (RuntimeError, OSError, KeyError) as e:
        warn.append(f"Relay: {e}")
    if mode == "userspace":
        warn.append("WireGuard-Kernelmodul fehlt – läuft mit wireguard-go (langsamer). Proxmox-LXC: auf dem Host "
                    "»modprobe wireguard« und »wireguard« in /etc/modules eintragen, dann Dienst neu starten.")
    S["warn"] = warn
    S["err"] = ""


# ======================= Zustand =======================
def wg_dump():
    rc, out, _ = sh(["wg", "show", IFACE, "dump"])
    if rc:
        return None, {}
    lines = out.strip().splitlines()
    pub = lines[0].split("\t")[1] if lines else ""
    peers = {}
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) < 8:
            continue
        peers[f[0]] = {"endpoint": "" if f[2] == "(none)" else f[2], "hs": int(f[4] or 0),
                       "rx": int(f[5] or 0), "tx": int(f[6] or 0)}
    return pub, peers


def host_ifaces():
    rc, out, _ = sh(["ip", "-j", "-4", "addr", "show"])
    res = []
    try:
        for i in json.loads(out or "[]"):
            n = i.get("ifname", "")
            if n in ("lo", IFACE, RIFACE) or n.startswith(("veth", "docker", "br-")):
                continue
            a = [f"{x['local']}/{x['prefixlen']}" for x in i.get("addr_info", []) if x.get("family") == "inet"]
            res.append({"name": n, "ipv4": a, "up": "UP" in (i.get("flags") or []), "mac": i.get("address", "")})
    except ValueError:
        pass
    return res


def dns_probe(ip):
    """Antwortet der DNS-Server fuer die Clients von hier aus? (Abfrage example.com A)"""
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return None
    pkt = struct.pack(">HHHHHH", 0x5047, 0x0100, 1, 0, 0, 0) + b"\x07example\x03com\x00" + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(2.5)
    try:
        s.sendto(pkt, (ip, 53))
        d, _ = s.recvfrom(512)
        return d[:2] == pkt[:2]
    except OSError:
        return False
    finally:
        s.close()


def write_state(c):
    pub, peers = wg_dump() if S["mode"] != "off" else (None, {})
    dns = (c.get("dns") or "").split(",")[0].strip()
    if dns and S["mode"] != "off" and (S["dns"] is None or time.time() - S["dns_ts"] > 300 or S["dns"][0] != dns):
        S["dns"], S["dns_ts"] = (dns, dns_probe(dns)), time.time()
    st = {"ts": time.time(), "version": VERSION, "iface": IFACE, "enabled": bool(c.get("enabled")),
          "mode": S["mode"], "running": S["mode"] != "off" and link_exists(), "err": S["err"], "warn": S["warn"],
          "kernel_err": S["kernel_err"], "pub": pub or "", "port": c.get("port"), "rev": S["rev"],
          "iptables": (S["ipt"] or "").replace("iptables-", ""), "ip_forward": S["fwd"],
          "tun": Path("/dev/net/tun").exists(), "peers": peers, "ifaces": host_ifaces(),
          "dns": {"ip": S["dns"][0], "ok": S["dns"][1]} if S["dns"] else None,
          "relay": relay_state() if S["mode"] != "off" else None}
    tmp = STATE_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE_F)


def read_cfg():
    try:
        return json.loads(CFG_F.read_text())
    except (OSError, ValueError):
        return {"enabled": False}


def stop(*_):
    log("Stopp – Schnittstelle und Regeln entfernen")
    try:
        iface_down()
        iface_down(RIFACE)
        firewall_off()
    finally:
        try:
            write_state({"enabled": False})
        except OSError:
            pass
        sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    DATA.mkdir(parents=True, exist_ok=True)
    log(f"Pagurus VPN {VERSION} (BETA), Schnittstelle {IFACE}")
    last_state, retry = 0, 0
    while True:
        c = read_cfg()
        key = json.dumps(c, sort_keys=True)
        need = key != S["applied"] or (c.get("enabled") and not link_exists()) or \
            (S["mode"] == "userspace" and not proc_alive()) or \
            (c.get("enabled") and (c.get("relay") or {}).get("enabled") and not link_exists(RIFACE))
        if need and time.time() >= retry:
            try:
                apply(c)
                S["applied"], S["rev"] = key, c.get("rev")
            except (RuntimeError, OSError, KeyError, ValueError) as e:
                S["err"] = str(e)
                log("Fehler:", e)
                retry = time.time() + 30
            last_state = 0
        if time.time() - last_state > 15:
            try:
                write_state(c)
            except OSError as e:
                log("state.json:", e)
            last_state = time.time()
        time.sleep(2)


if __name__ == "__main__":
    main()
