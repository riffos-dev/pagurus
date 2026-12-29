# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus Telefondienst (Plugin Telefon der Pagurus Cloud): Anrufbeantworter mit Asterisk.

Asterisk meldet sich je Leitung mit einem SIP-Konto an: direkt beim Telefonanbieter oder als IP-Telefon an einer FRITZ!Box. Jeder Anruf
landet im Waehlplan bei genau einem Schritt: EAGI (bruecke.py) an dieses Programm. Es entscheidet, wann abgenommen
wird, spielt die Ansage, nimmt auf und legt die Aufnahme fuer die Cloud ab. Hinauswaehlen kann der Dienst nicht: im
Waehlplan gibt es kein Dial, und SIP nimmt nur Pakete von den eingetragenen Adressen an.

Abstimmung mit der Cloud nur ueber Dateien in /data (= data/telefon der Cloud):
  config.json          von der Cloud: Leitungen (Adresse, Zugang, Zeiten), Rufnummern-Regeln
  ansage/<id>.wav      von der Cloud: Ansage je Leitung (16 kHz, mono, 16 bit); fehlt sie, gilt die mitgelieferte
  calls/<id>.json      von hier: beendeter Anruf, die Cloud uebernimmt und loescht die Datei
  audio/<id>.wav/.mp3  von hier: Aufnahme (wav fuer die Spracherkennung, mp3 zum Anhoeren)
  state.json           von hier: Anmeldung je Leitung, laufende Anrufe, Protokoll
"""
import array
import base64
import hashlib
import json
import math
import os
import queue
import re
import secrets
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from pathlib import Path

VER = "1.2.0"
DATA = Path(os.environ.get("DATA_DIR", "/data"))
CFG_F, STATE_F = DATA / "config.json", DATA / "state.json"
CALLS, AUDIO, ANSAGE, REC = DATA / "calls", DATA / "audio", DATA / "ansage", DATA / "rec"
SND = Path("/var/lib/pagurus")                       # Toene fuer Asterisk (Name ohne Endung, Format .wav16 = 16 kHz)
ETC = Path("/etc/asterisk")
ALOG = Path("/var/log/asterisk/messages")


def _port(key, default):
    try:
        v = int(os.environ.get(key) or default)
        return v if 1024 <= v <= 65000 else default
    except ValueError:
        return default


SIP_PORT = _port("TELEFON_SIP_PORT", 5062)
RTP_PORT = _port("TELEFON_RTP_PORT", 16400)
ID_RE = re.compile(r"^[a-z0-9]{1,20}$")
LOG = []
_lock = threading.RLock()
_active = {}                                         # Anruf-ID -> Anruf
_reg = {}                                            # Leitung -> {"ok", "txt", "since"}
_phones = {}                                         # Nebenstelle -> [Adressen angemeldeter Geraete]
CFG = {"lines": [], "rules": []}
_ast = {"proc": None, "lines": [], "phones": [], "hash": "", "since": 0, "err": ""}


def log(msg):
    print(msg, flush=True)
    with _lock:
        LOG.append({"ts": round(time.time()), "msg": str(msg)[:300]})
        del LOG[:-150]


def write_json(path, d):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


# ======================= Rufnummern + Zeiten =======================
def norm(n):
    """+49 40 123 / 004940123 / 040123 -> 040123 (Vergleich von Rufnummern)"""
    n = re.sub(r"[^\d+*#]", "", str(n or ""))
    if n.startswith("+"):
        n = "00" + n[1:]
    return "0" + n[4:] if n.startswith("0049") else n


EXT_RE = re.compile(r"^[1-9]\d{1,3}$")
EMERGENCY = ("110", "112")


def may_dial(n, level):
    """Darf ein Telefon diese Nummer waehlen? Notruf immer. de: Deutschland ohne teure Sondernummern."""
    n = norm(n)
    if n in EMERGENCY or level == "alles":
        return True
    if level != "de" or not n.isdigit():
        return False
    return not n.startswith(("00", "010", "0118", "0137", "0138", "0180", "0190", "0900", "118"))


def out_number(n, area=""):
    """Gewaehlte Nummer fuer den Anbieter: + wird 00, Ortsnummern bekommen die Vorwahl der Leitung"""
    n = re.sub(r"[^\d+*#]", "", str(n or ""))
    if n.startswith("+"):
        n = "00" + n[1:]
    if area and n[:1] in "123456789" and not n.startswith("11"):
        n = area + n
    return n


def own_numbers(cfg, line, called=()):
    """Eigene Rufnummern der Leitung, die angerufen wurden. Ist es nicht zu erkennen: alle der Leitung."""
    ns = [x for x in cfg.get("numbers") or [] if x.get("line") == line["id"]]
    want = {norm(c) for c in called if c}
    hit = [x for x in ns if any(w and (norm(x["num"]) == w or len(w) >= 7 and norm(x["num"]).endswith(w.lstrip("0")[-8:]))
                                for w in want)]
    return hit or ns


def in_time(frm, to, now=None):
    if not frm or not to or frm == to:
        return False
    cur = now or time.strftime("%H:%M")
    return frm <= cur < to if frm < to else (cur >= frm or cur < to)


def decide(line, num, rules, now=None):
    """Nach wie vielen Sekunden abnehmen? None = gar nicht (nur in die Anrufliste)."""
    n = norm(num)
    act = next((r.get("act") for r in rules if n and norm(r.get("num")) == n), None)
    if act == "nie":
        return None
    if not line.get("on", True):
        return None
    if act == "sofort" or (not n and line.get("anon_fast")):
        return 0
    nt = line.get("night") or {}
    if nt.get("on") and in_time(nt.get("from"), nt.get("to"), now):
        return 0
    return max(0, min(120, int(line.get("delay", 20))))


# ======================= Asterisk: Konfiguration =======================
MODULES = """res_pjproject res_sorcery_config res_sorcery_memory res_sorcery_astdb res_timing_timerfd res_timing_pthread
res_rtp_asterisk res_pjsip res_pjsip_acl res_pjsip_session res_pjsip_sdp_rtp res_pjsip_caller_id
res_pjsip_authenticator_digest res_pjsip_outbound_authenticator_digest res_pjsip_outbound_registration
res_pjsip_endpoint_identifier_ip res_pjsip_nat res_pjsip_dtmf_info res_pjsip_empty_info res_pjsip_rfc3326
res_speech res_pjsip_diversion res_pjsip_pubsub chan_pjsip bridge_simple bridge_builtin_features
codec_alaw codec_ulaw codec_g722 codec_resample format_wav format_pcm format_sln pbx_config res_agi
app_playback func_callerid func_channel res_security_log app_dial app_stack bridge_native_rtp bridge_softmix
res_pjsip_registrar res_pjsip_endpoint_identifier_user res_pjsip_header_funcs res_pjsip_refer""".split()


def dns_srv(name, timeout=3.0):
    """_sip._udp-Eintraege eines Anbieters: [(prio, gewicht, ziel, port)]. Telekom hat fuer tel.t-online.de nur die."""
    servers = []
    try:
        for ln in open("/etc/resolv.conf"):
            p = ln.split()
            if len(p) > 1 and p[0] == "nameserver" and ":" not in p[1]:
                servers.append(p[1])
    except OSError:
        pass
    qid = secrets.token_bytes(2)
    pkt = qid + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + \
        b"".join(bytes([len(x)]) + x.encode() for x in name.split(".")) + b"\x00\x00\x21\x00\x01"

    def rd(d, i):
        out, jump, n = [], None, 0
        while d[i]:
            n += 1
            if n > 60:
                raise ValueError("DNS-Name")
            if d[i] >= 0xC0:
                jump = jump or i + 2
                i = (d[i] & 0x3F) << 8 | d[i + 1]
                continue
            out.append(d[i + 1:i + 1 + d[i]].decode("ascii", "replace"))
            i += 1 + d[i]
        return ".".join(out), jump or i + 1

    for srv in servers[:3]:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(timeout)
                s.connect((srv, 53))
                s.send(pkt)
                d = s.recv(4096)
            if d[:2] != qid:
                continue
            i, res = rd(d, 12)[1] + 4, []
            for _ in range(struct.unpack(">H", d[6:8])[0]):
                i = rd(d, i)[1]
                typ, _cl, _ttl, ln = struct.unpack(">HHIH", d[i:i + 10])
                i += 10
                if typ == 33:
                    pr, w, port = struct.unpack(">HHH", d[i:i + 6])
                    res.append((pr, -w, rd(d, i + 6)[0], port))
                i += ln
            return sorted(res)
        except (OSError, ValueError, IndexError, struct.error):
            continue
    return []


def targets(host):
    """'tel.t-online.de' / 'fritz.box' / '192.168.5.105:5060' -> [(ip, port)] in der Reihenfolge des Anbieters"""
    h, _, p = str(host).partition(":")
    out = []

    def add(name, port):
        for x in socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_DGRAM):
            if (x[4][0], port) not in out:
                out.append((x[4][0], port))
    if not p and not re.match(r"^[\d.]+$", h) and "." in h:
        for _pr, _w, name, port in dns_srv("_sip._udp." + h):
            try:
                add(name, port)
            except OSError:
                pass
    if not out:
        add(h, int(p or 5060))
    return out


_pin = {}                                            # Leitung -> benutzter Server (bleibt, solange er im DNS steht)


def pick(lid, tg):
    """Server der Leitung. Antwortet er laenger nicht, ist der naechste aus dem DNS dran."""
    cur, r = _pin.get(lid), _reg.get(lid) or {}
    if cur in tg:
        if len(tg) > 1 and r.get("ok") is False and "keine Antwort" in r.get("txt", "") and time.time() - r["since"] > 60:
            cur = tg[(tg.index(cur) + 1) % len(tg)]
            log(f"Leitung {lid}: Server antwortet nicht, nehme {cur[0]}")
    else:
        cur = tg[0]
    _pin[lid] = cur
    return cur


def clean(v):
    """Wert fuer pjsip.conf: keine Steuerzeichen, Semikolon (Kommentar) maskiert"""
    return re.sub(r"[\x00-\x1f]", "", str(v or "")).replace(";", "\\;")


def pjsip_phones(phones):
    out = []
    for p in phones:
        e = p["ext"]
        nm = re.sub(r"[\x00-\x1f\"\\\\<>;]", "", str(p.get("name") or e))[:40]
        out += [f"[{e}-auth]", "type=auth", "auth_type=userpass", f"username={e}", f"password={clean(p['password'])}", "",
                f"[{e}]", "type=endpoint", "transport=udp", "context=tel", "disallow=all", "allow=g722,alaw,ulaw",
                "direct_media=no", "rtp_symmetric=yes", "force_rport=yes", "rewrite_contact=yes", "dtmf_mode=auto",
                "identify_by=auth_username,username", "rtp_timeout=60", "rtp_timeout_hold=1800", "allow_subscribe=no",
                "allow_transfer=yes", f"auth={e}-auth", f"aors={e}", f'callerid="{nm}" <{e}>', "",
                f"[{e}]", "type=aor", "max_contacts=4", "remove_existing=yes", "remove_unavailable=yes",
                "default_expiration=300", "minimum_expiration=60", "maximum_expiration=3600", "qualify_frequency=60", ""]
    return out


def pjsip_conf(lines, phones=()):
    out = ["; von pagurus_telefon.py erzeugt", "[global]", "type=global", "user_agent=RiffOS Telefon",
           "endpoint_identifier_order=line,ip,auth_username,username", "", "[system]", "type=system", "timer_t1=500", "",
           "[udp]", "type=transport", "protocol=udp", f"bind=0.0.0.0:{SIP_PORT}", ""]
    ips = sorted({i for ln in lines for i in ln["ips"]})
    if ips or phones:
        out += ["[nur-registrar]", "type=acl", "deny=0.0.0.0/0.0.0.0"] + [f"permit={i}/255.255.255.255" for i in ips] + \
            (["permit=10.0.0.0/8", "permit=172.16.0.0/12", "permit=192.168.0.0/16"] if phones else []) + [""]      # Telefone: nur aus dem Heimnetz
    seen = set()
    for ln in lines:
        i, ip, port = ln["id"], ln["ip"], ln["port"]
        # Verbindung im Router (NAT) offen halten: OPTIONS alle keep Sekunden. 0 = keine, dafuer alle 2 min neu anmelden
        # (Anbieter wie voip2gsm sperren, wer sich zu oft meldet)
        keep = max(0, min(600, int(ln.get("keep", 30) or 0)))
        out += [f"[{i}-auth]", "type=auth", "auth_type=userpass", f"username={clean(ln.get('auth') or ln['user'])}",
                f"password={clean(ln['password'])}", "",
                f"[{i}]", "type=registration", "transport=udp", f"outbound_auth={i}-auth",
                f"server_uri=sip:{ln['host']}", f"client_uri=sip:{clean(ln['user'])}@{ln['host']}",
                f"outbound_proxy=sip:{ip}:{port}\\;lr", f"contact_user={clean(ln['user'])}", f"expiration={300 if keep else 120}", "retry_interval=60",
                "forbidden_retry_interval=900", "fatal_retry_interval=900", "auth_rejection_permanent=yes",
                "max_retries=1000000",
                "line=yes", f"endpoint={i}", "",
                f"[{i}]", "type=endpoint", "transport=udp", "context=ab", "disallow=all", "allow=g722,alaw,ulaw",
                "direct_media=no", "rtp_symmetric=yes", "force_rport=yes", "rewrite_contact=yes",
                "trust_id_inbound=yes", "dtmf_mode=auto", "rtp_timeout=30", "allow_subscribe=no",
                f"outbound_auth={i}-auth", f"aors={i}", f"from_user={clean(ln['user'])}", f"from_domain={ln['host'].split(':')[0]}",
                f"outbound_proxy=sip:{ip}:{port}\\;lr", "", f"[{i}]", "type=aor", "max_contacts=0", f"contact=sip:{ip}:{port}",
                f"qualify_frequency={keep}", "authenticate_qualify=yes", ""]
        new = [x for x in ln["ips"] if x not in seen]   # ohne „line“-Kennung: Absenderadresse, Leitung = gewaehlter Benutzer
        if new:
            seen.update(new)
            out += [f"[{i}-ip]", "type=identify", f"endpoint={i}"] + [f"match={x}" for x in new] + [""]
    return "\n".join(out + pjsip_phones(phones)) + "\n"


def write_conf(lines, phones=()):
    ETC.mkdir(parents=True, exist_ok=True)
    f = {
        "asterisk.conf": "[directories]\nastetcdir => /etc/asterisk\nastmoddir => /usr/lib/asterisk/modules\n"
                         "astvarlibdir => /var/lib/asterisk\nastdbdir => /var/lib/asterisk\n"
                         "astdatadir => /var/lib/asterisk\nastspooldir => /var/spool/asterisk\n"
                         "astrundir => /var/run/asterisk\nastlogdir => /var/log/asterisk\n\n"
                         "[options]\nverbose = 2\nmaxcalls = 40\nlive_dangerously = no\n",
        "modules.conf": "[modules]\nautoload=no\n" + "".join(f"load = {m}.so\n" for m in MODULES),
        "logger.conf": "[general]\ndateformat=%F %T\n[logfiles]\nmessages => notice,warning,error\n",
        "rtp.conf": f"[general]\nrtpstart={RTP_PORT}\nrtpend={RTP_PORT + 200}\nstrictrtp=yes\n",
        "extensions.conf": "[general]\nstatic=yes\nwriteprotect=yes\n\n[default]\n\n[ab]\n"
                           "exten => _[+a-zA-Z0-9].,1,Set(EAGI_AUDIO_FORMAT=slin16)\n same => n,EAGI(/app/bruecke.py)\n same => n,Hangup()\n"
                           "exten => s,1,Set(EAGI_AUDIO_FORMAT=slin16)\n same => n,EAGI(/app/bruecke.py)\n same => n,Hangup()\n"
                           # Telefone: Wohin und ob ueberhaupt, entscheidet run_out
                           "\n[tel]\nexten => _[+*#0-9]!,1,EAGI(/app/bruecke.py)\n same => n,Hangup()\n"
                           "\n[absender]\nexten => s,1,Set(PJSIP_HEADER(add,P-Preferred-Identity)=<sip:${ARG1}@${ARG2}>)\n"
                           " same => n,Return()\n",
        "pjsip.conf": pjsip_conf(lines, phones),
    }
    for n, t in f.items():
        (ETC / n).write_text(t)
        os.chmod(ETC / n, 0o640)
        shutil.chown(ETC / n, "root", "asterisk")


def cli(cmd, timeout=6):
    try:
        return subprocess.run(["asterisk", "-rx", cmd], capture_output=True, text=True, timeout=timeout,
                              errors="replace").stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def running():
    p = _ast["proc"]
    return bool(p and p.poll() is None)


def stop_asterisk():
    p = _ast["proc"]
    if running():
        cli("core stop now")
        try:
            p.wait(8)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)
    _ast["proc"] = None


def start_asterisk():
    for d in ("/var/run/asterisk", "/var/log/asterisk", "/var/spool/asterisk", "/var/lib/asterisk"):
        os.makedirs(d, exist_ok=True)
        shutil.chown(d, "asterisk", "asterisk")
    ALOG.unlink(missing_ok=True)
    _ast["proc"] = subprocess.Popen(["asterisk", "-f", "-U", "asterisk", "-G", "asterisk"], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    _ast["since"] = time.time()
    log("Asterisk gestartet")


def usable_lines(cfg):
    """Vollstaendige Leitungen mit aufgeloester Adresse; Fehler landen im Zustand der Leitung."""
    out = []
    for ln in cfg.get("lines") or []:
        if not ID_RE.match(str(ln.get("id") or "")):
            continue
        if not ln.get("host") or not ln.get("user") or not ln.get("password"):
            _reg[ln["id"]] = {"ok": False, "txt": "Zugang unvollständig", "since": time.time()}
            continue
        try:
            tg = targets(ln.get("proxy") or ln["host"])
            ip, port = pick(ln["id"], tg)
        except (OSError, ValueError):
            _reg[ln["id"]] = {"ok": False, "txt": f"Adresse {ln['host']} nicht gefunden", "since": time.time()}
            continue
        out.append({**ln, "ip": ip, "port": port, "ips": sorted({t[0] for t in tg})})
    return out


_miss = {"t": 0}


def apply():
    """Konfiguration lesen; Asterisk nur neu starten, wenn sich am SIP-Teil etwas geaendert hat und niemand spricht."""
    global CFG
    try:
        cfg = json.loads(CFG_F.read_text())
        if isinstance(cfg, dict):
            CFG = cfg
    except FileNotFoundError:
        pass
    except ValueError as e:
        log(f"config.json: {e}")
        return
    if running() and time.time() - _miss["t"] < 60 and _miss.get("rev") == CFG.get("rev"):
        return                                         # Namen nur einmal je Minute neu aufloesen
    _miss.update(t=time.time(), rev=CFG.get("rev"))
    lines = usable_lines(CFG)
    phones = [p for p in CFG.get("phones") or [] if EXT_RE.match(str(p.get("ext"))) and p.get("password") and p.get("on", True)]
    h = hashlib.sha256(json.dumps([[ln.get(k) for k in ("id", "host", "ip", "port", "user", "auth", "password", "keep")] for ln in lines]
                                  + [[p.get(k) for k in ("ext", "name", "password")] for p in phones])
                       .encode()).hexdigest()
    if h == _ast["hash"] and (running() or not lines and not phones):
        return
    if _active:
        _miss["t"] = 0                                 # laufenden Anruf nicht abwuergen, gleich noch einmal
        return
    if h == _ast["hash"] and time.time() - _ast["since"] < 10:
        return                                         # abgestuerzt: nicht im Sekundentakt neu starten
    if h == _ast["hash"]:
        log("Asterisk hat sich beendet – neuer Start")
    stop_asterisk()
    for k in [k for k in _reg if k not in {ln["id"] for ln in lines} and _reg[k].get("txt") == "angemeldet"]:
        _reg.pop(k)
    _ast.update(hash=h, lines=lines, phones=phones)
    if lines or phones:
        write_conf(lines, phones)
        for ln in lines:
            _reg[ln["id"]] = {"ok": None, "txt": "meldet sich an …", "since": time.time()}
        start_asterisk()


# ======================= Anmeldung ueberwachen =======================
def reg_reason(user):
    """Letzter Grund aus dem Asterisk-Protokoll, warum die Anmeldung nicht klappt."""
    try:
        with open(ALOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 20000))
            rows = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for r in reversed(rows):
        if "registration" not in r.lower() or f"sip:{user}@" not in r:
            continue
        if "No response" in r:
            return "keine Antwort vom Server – Adresse prüfen"
        m = re.search(r"response '?(\d{3})|\b(401|403|404|408|503)\b", r)
        code = m and (m.group(1) or m.group(2))
        if code in ("401", "403", "407"):
            return f"abgelehnt ({code}) – Rufnummer/Benutzername oder Kennwort stimmt nicht"
        if code == "404":
            return "abgelehnt (404) – diese Rufnummer kennt der Server nicht"
        if code:
            return f"abgelehnt ({code})"
    return ""


_retry = {}


def poll_phones():
    now = {}
    if running() and _ast["phones"]:
        for m in re.finditer(r"^\s*Contact:\s+(\d+)/sips?:(?:[^@\s]*@)?([\d.]+)\S*\s+\S+\s+(\w+)", cli("pjsip show contacts"), re.M):
            if m.group(3) not in ("Unavail", "Removed"):
                now.setdefault(m.group(1), []).append(m.group(2))
    for p in _ast["phones"]:
        e = p["ext"]
        if (e in now) != (e in _phones):
            log(f"Telefon {e} {p.get('name') or ''}: " + (f"angemeldet ({', '.join(now[e])})" if e in now else "abgemeldet"))
    _phones.clear()
    _phones.update(now)


def poll_reg():
    if not running():
        return
    poll_phones()
    txt = cli("pjsip show registrations")
    for ln in _ast["lines"]:
        i = ln["id"]
        m = re.search(rf"^\s*{re.escape(i)}/sip:\S+\s+\S+\s+(\w+)", txt, re.M)
        if not m:
            continue
        st = m.group(1)
        ok = st == "Registered"
        old = _reg.get(i) or {}
        if ok:
            t = "angemeldet"
        else:
            t = reg_reason(ln["user"]) or ("meldet sich an …" if time.time() - _ast["since"] < 40 else "nicht angemeldet")
            ok = None if t.startswith("meldet") else False
            # abgelehnt: Asterisk gibt auf (sonst sperrt der Anbieter nach Fehlversuchen); alle 15 min ein neuer Versuch
            if st in ("Rejected", "Stopped") and time.time() - _retry.get(i, _ast["since"]) > 900:
                _retry[i] = time.time()
                cli(f"pjsip send register {i}")
        if old.get("txt") != t:
            _reg[i] = {"ok": ok, "txt": t, "since": time.time()}
            log(f"Leitung {ln.get('name') or i}: {t}")


def write_state():
    with _lock:
        d = {"ver": VER, "ts": time.time(), "asterisk": running(), "sip_port": SIP_PORT, "lines": dict(_reg), "phones": dict(_phones),
             "active": [{k: c[k] for k in ("id", "ts", "line", "num", "name", "state", "dir", "by")} for c in _active.values()],
             "log": LOG[-100:]}
    write_json(STATE_F, d)


# ======================= AGI: ein Anruf =======================
class Hangup(Exception):
    pass


CLOUD_URL = os.environ.get("CLOUD_URL") or "http://127.0.0.1:8080"
NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Agi:
    """Steuerung eines Anrufs. fds: Befehle lesen, Befehle schreiben, Ton des Anrufers (16 kHz, 16 bit, mono)."""

    def __init__(self, fds, sock):
        self.r, self.w, self.sock = os.fdopen(fds[0], "rb"), os.fdopen(fds[1], "wb"), sock
        self.audio, self.env, self.gone = fds[2], {}, False
        os.set_blocking(self.audio, False)
        sock.setblocking(False)
        while True:
            line = self.r.readline().decode("utf-8", "replace").strip()
            if not line:
                break
            k, _, v = line.partition(":")
            self.env[k.strip()] = v.strip()

    def close(self):
        for x in (self.r, self.w):
            try:
                x.close()
            except OSError:
                pass
        os.close(self.audio)

    def pcm(self, s):
        """Ton des Anrufers aus den naechsten s Sekunden; Hangup, wenn aufgelegt wurde"""
        if self.gone:
            raise Hangup
        ok, _, _ = select.select([self.audio, self.sock], [], [], s)
        if self.sock in ok:
            try:
                self.sock.recv(16)
            except OSError:
                pass
            self.gone = True
            raise Hangup
        if self.audio in ok:
            try:
                d = os.read(self.audio, 65536)
            except BlockingIOError:
                return b""
            if not d:
                self.gone = True
                raise Hangup
            return d
        return b""

    def drain(self):
        while self.pcm(0):
            pass

    def cmd(self, c, dead=False):
        """-> (result, Zusatz). Aufgelegt -> Hangup, ausser dead=True."""
        if self.gone and not dead:
            raise Hangup
        try:
            self.w.write((c + "\n").encode())
            self.w.flush()
            while True:
                raw = self.r.readline()
                if not raw:
                    self.gone = True
                    raise Hangup
                r = raw.decode("utf-8", "replace").strip()
                if r == "HANGUP":
                    self.gone = True
                    continue
                if r.startswith("520-"):               # mehrzeilige Hilfe bis „520 End …“
                    while not self.r.readline().startswith(b"520 "):
                        pass
                    return "-1", ""
                break
        except (OSError, ValueError):
            self.gone = True
            raise Hangup from None
        if r.startswith("511"):
            self.gone = True
            raise Hangup
        m = re.match(r"200 result=(-?\w*)\s*(.*)$", r)
        if not m:
            log(f"AGI: {r[:120]}")
            return "-1", ""
        return m.group(1), m.group(2)

    def var(self, name):
        try:
            r, x = self.cmd(f"GET VARIABLE {name}", dead=True)
            return x.strip("()") if r == "1" else ""
        except Hangup:
            return ""

    def full(self, expr):
        """Ausdruck auswerten, z. B. ${PJSIP_HEADER(read,To)}"""
        try:
            r, x = self.cmd(f'GET FULL VARIABLE "{expr}"', dead=True)
            return x[1:-1] if r == "1" else ""
        except Hangup:
            return ""

    def setvar(self, name, v):
        self.cmd(f'SET VARIABLE {name} "' + re.sub(r'[\x00-\x1f"\\]', "", str(v)) + '"')

    def dial(self, target, secs, opts=""):
        """Waehlen und verbinden. -> (DIALSTATUS, Sekunden Gespraech, wer abgenommen hat)"""
        target = re.sub(r'[\x00-\x20",\\]', "", target)
        try:
            self.cmd(f'EXEC Dial "{target},{int(secs)},{opts}"')
        finally:
            st = self.var("DIALSTATUS")
            m = re.match(r"PJSIP/([a-z0-9]+)-", self.var("DIALEDPEERNAME"))
            sec = self.var("ANSWEREDTIME")
            self.last = (st, int(sec) if sec.isdigit() else 0, m.group(1) if m else "")
        return self.last

    last = ("", 0, "")

    def up(self):
        """Ist der Anrufer noch da?"""
        r, _ = self.cmd("CHANNEL STATUS")
        if r == "-1" or self.gone:
            raise Hangup
        return r

    def wait(self, s):
        end = time.time() + s
        while time.time() < end:
            r, _ = self.cmd(f"EXEC Wait {min(1.0, max(0.1, end - time.time())):.1f}")
            if r == "-1" or self.gone:
                raise Hangup

    def play(self, path, keys=""):
        r, _ = self.cmd(f'STREAM FILE {path} "{keys}"')
        if r == "-1":
            raise Hangup
        return r


def wav_len(p):
    try:
        with wave.open(str(p)) as w:
            return w.getnframes() / w.getframerate()
    except (OSError, EOFError, wave.Error):
        return 0.0


def sound(lid, fallback="standard"):
    """Ansage der Leitung als Asterisk-Datei (ohne Endung). Asterisk erkennt 16 kHz nur an der Endung .wav16."""
    src = ANSAGE / f"{lid}.wav"
    if not src.exists():
        return SND / fallback if fallback else None
    dst = SND / f"{lid}.wav16"
    if not dst.exists() or dst.stat().st_mtime != src.stat().st_mtime:
        shutil.copy2(src, dst)
        os.chmod(dst, 0o644)
    return SND / lid


def talk_sounds(line):
    """Gespraech der Leitung mit fertigen Tondateien; None, wenn aus oder eine Datei fehlt (dann normale Ansage)."""
    t = line.get("talk") or {}
    if not t.get("on") or not t.get("qs"):
        return None
    try:
        out = {**t, **{k: sound(t[k], None) if t.get(k) else "" for k in ("greet", "again", "bye", "hi", "wait_t")},
               "qs": [{**x, "snd": sound(x["file"], None)} for x in t["qs"]]}
    except (KeyError, TypeError, OSError):
        return None
    if None in (out["greet"], out["again"], out["bye"], out["hi"], out["wait_t"]) or any(x["snd"] is None for x in out["qs"]):
        log(f"Gespräch {line.get('name') or line['id']}: Tondateien fehlen, es läuft die normale Ansage")
        return None
    return out


def level(d):
    return sum(map(abs, array.array("h", d))) / (len(d) // 2)


def listen(a, f, mx, pause, wait=0):
    """Anrufer aufnehmen, bis er pause Sekunden schweigt (0 = nie). -> (Datei oder None, aufgelegt?)

    wait: so lange darf er vorher ueberlegen (0 = wie pause).
    Die Schwelle folgt dem Grundrauschen. Kommt gar kein Ton (manche Netze senden in Pausen nichts), zaehlt das als Stille."""
    size = 640                                     # 20 ms
    rec, rest, floor, loud, first, last, gone = bytearray(), b"", 60.0, 0, 0, 0, False
    t0 = quiet = time.time()
    wait = wait or pause
    try:
        a.drain()
        while True:
            d = a.pcm(0.1)
            now = time.time()
            rest += d
            while len(rest) >= size:
                x, rest = rest[:size], rest[size:]
                v = level(x)
                floor = v if v < floor else min(floor * 1.003 + 0.05, 600)
                if v > max(250, floor * 3):
                    loud = min(loud + 1, 25)
                    if loud >= 3:                  # 60 ms am Stueck, kein Knacken
                        quiet, last = now, len(rec)
                        first = first or max(1, len(rec) - 10 * size)
                else:
                    loud = 0
                rec += x
            if now - t0 >= mx:
                break
            if first and pause and now - quiet >= pause:
                break
            if not first and wait and now - t0 >= wait:
                break
    except Hangup:
        gone = True
    if not first:
        return None, gone
    if pause:               # Stille davor und danach weg, kurzer Rand bleibt
        rec = rec[(first // size) * size:last + 15 * size]
    if len(rec) < 12 * size:
        return None, gone
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(rec))
    return f, gone


class Assistant:
    """Freies Gespraech: Die Cloud erkennt, fragt das Sprachmodell und schickt die Antwort satzweise als Ton."""

    def __init__(self, line, c):
        self.line, self.c, self.turns, self.up = line, c, [], None
        threading.Thread(target=self._warm, daemon=True).start()

    def _req(self, audio=None, timeout=30):
        body = {"line": self.line["id"], "num": self.c["num"], "name": self.c["name"], "turns": self.turns}
        if audio:
            body["audio"] = base64.b64encode(audio).decode()
        r = urllib.request.Request(CLOUD_URL.rstrip("/") + "/api/telefon/ki", json.dumps(body).encode(),
                                   {"Content-Type": "application/json", "X-Pagurus-Telefon": CFG.get("ki_key") or ""})
        return NOPROXY.open(r, timeout=timeout)

    def _warm(self):
        try:
            self.turns = [{"r": "k", "text": self.line["talk"].get("hi_text") or ""}]
            with self._req() as r:
                r.read()
            self.up = True
        except Exception as e:
            self.up = False
            log(f"Sprachmodell antwortet nicht, es laufen die festen Fragen: {str(e)[:120]}")

    def ready(self, a, secs=4):
        end = time.time() + secs
        while self.up is None and time.time() < end:
            a.pcm(0.1)
        return self.up is not False          # noch beim Laden: trotzdem versuchen

    def ask(self, f):
        """Antwort holen, laeuft neben dem Gespraech her; liefert eine Warteschlange, None = fertig"""
        out = queue.Queue()

        def go():
            try:
                with self._req(f.read_bytes(), 40) as r:
                    for raw in r:
                        out.put(json.loads(raw))
            except Exception as e:
                out.put({"err": str(e)[:160]})
            out.put(None)
        threading.Thread(target=go, daemon=True).start()
        return out


def run_ki(a, c, t, parts, ast):
    """Freies Gespraech. True = fertig, False = Sprachmodell ausgefallen (dann stellt run_talk die festen Fragen)."""
    if not ast.ready(a):
        return False
    c["state"] = "Gespräch"
    end = time.time() + 60 * max(1, min(20, int(t.get("ki_max", 5))))
    a.play(t["hi"], "#")
    parts.append(({"r": "k", "text": t.get("hi_text") or ""}, t["hi"].with_suffix(".wav16")))
    silent = n = 0
    while True:
        f, gone = listen(a, REC / f"{c['id']}-k{n}.wav16", 60, float(t.get("ki_pause", 1)), int(t.get("wait", 6)))
        n += 1
        if not f:
            if gone:
                raise Hangup
            silent += 1
            if silent >= 2:
                break
            if t["again"]:
                a.play(t["again"], "#")
            continue
        me = {"r": "a", "text": ""}
        parts.append((me, f))
        if gone:
            raise Hangup
        c["state"] = "Assistent überlegt"
        box, t0, told, done, spoke = ast.ask(f), time.time(), False, False, []
        while True:
            a.drain()
            try:
                d = box.get(timeout=0.1)
            except queue.Empty:
                if not told and not spoke and t["wait_t"] and time.time() - t0 > 5:
                    told = True
                    a.play(t["wait_t"])
                continue
            if d is None:
                break
            if d.get("err"):
                log(f"Gespräch abgebrochen: {d['err']}")
                return False
            if d.get("heard"):
                me["text"] = d["heard"]
            if d.get("say"):
                p = SND / f"{c['id']}-{n}-{len(spoke)}"
                p.with_suffix(".wav16").write_bytes(base64.b64decode(d["wav"]))
                os.chmod(p.with_suffix(".wav16"), 0o644)
                parts.append(({"r": "k", "text": d["say"]}, p.with_suffix(".wav16")))
                spoke.append(d["say"])
                c["state"] = "Gespräch"
                a.play(p)
            done = done or bool(d.get("end"))
        if done:
            return True
        if not spoke:                 # nichts verstanden
            silent += 1
            if silent >= 2:
                break
            a.play(t["again"] or t["hi"], "#")
            continue
        silent = 0
        ast.turns += [{"r": "a", "text": me["text"]}, {"r": "k", "text": " ".join(spoke)}]
        if time.time() > end or n >= 30:
            break
    if t["bye"]:
        a.play(t["bye"])
    return True


def run_talk(a, c, t, parts, greet=True):
    """Fragen stellen und Antworten sammeln; parts bleibt auch beim Auflegen erhalten."""
    qs = [x for x in t["qs"] if not (x.get("anon") and c["num"])]
    if t["greet"] and greet:
        a.play(t["greet"], "#")
    silent = 0
    for i, x in enumerate(qs):
        c["state"] = f"Frage {i + 1} von {len(qs)}" + (f": {x['label']}" if x.get("label") else "")
        mx = max(5, min(300, int(x.get("max_s", 60))))
        for n in range(2 if t.get("repeat", True) else 1):
            if n and t["again"]:
                a.play(t["again"], "#")
            a.play(x["snd"], "#")
            if t.get("beep"):
                a.play(SND / "ton")
            f, gone = listen(a, REC / f"{c['id']}-{i}-{n}.wav16", mx, float(t.get("pause", 2)), int(t.get("wait", 6)))
            if f:
                parts.append((x, f))
            if gone:
                raise Hangup
            if f:
                break
        silent = 0 if f else silent + 1
        if silent >= 2:            # zweimal hintereinander keine Antwort: da ist niemand mehr
            break
    if t["bye"]:
        c["state"] = "Verabschiedung"
        a.play(t["bye"])


def join(parts, dst):
    """Antworten zu einer Aufnahme verbinden; liefert Beschriftung und Zeitbereich je Antwort."""
    out, pos, gap = [], 0, 8000
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        for x, f in parts:
            with wave.open(str(f)) as r:
                pcm = r.readframes(r.getnframes())
            n = len(pcm) // 2
            w.writeframes(pcm + b"\0" * (gap * 2))
            out.append({"label": x.get("label") or "", "q": "" if "r" in x else x.get("text") or "", "from": round(pos / 16000, 3),
                        "to": round((pos + n) / 16000, 3), "r": x.get("r", "a"),
                        "text": x["text"] if "r" in x else ""})
            pos += n + gap
    return out


def phone_target(a, exts):
    """Dial-Ziel fuer alle angemeldeten Geraete dieser Nebenstellen"""
    have = {p["ext"] for p in _ast["phones"]}
    out = [a.full("${PJSIP_DIAL_CONTACTS(%s)}" % e) for e in dict.fromkeys(exts) if e in have]
    return "&".join(x for x in out if x and "," not in x)


def ring_phones(a, c, line, ns, secs):
    """Telefone klingeln lassen. True = Gespraech gefuehrt; sonst geht es mit dem Anrufbeantworter weiter."""
    # Leitung ohne eingetragene Rufnummer: alle Telefone
    exts = [e for x in ns for e in x.get("ring") or []] if ns else [p["ext"] for p in _ast["phones"]]
    t = phone_target(a, exts)
    if not t:
        return False
    rn = next((r["name"] for r in CFG.get("rules") or [] if c["num"] and norm(r.get("num")) == norm(c["num"]) and r.get("name")), "")
    who = rn or c["name"] or c["num"] or "Unbekannt"
    if len(CFG.get("numbers") or []) > 1 and len(ns) == 1 and ns[0].get("name"):
        who = f"{ns[0]['name']}: {who}"
    a.setvar("CALLERID(name)", who[:60])
    try:
        st, sec, by = a.dial(t, secs, "g")
    except Hangup:
        st, sec, by = a.last
        if st == "ANSWER":
            c.update(result="angenommen", by=by, dur=sec)
        raise
    if st == "ANSWER":
        c.update(result="angenommen", by=by, dur=sec)
        return True
    return st == "BUSY" and None                    # None = abgewiesen oder besetzt: nicht weiter klingeln lassen


def run_out(a):
    """Ein Telefon waehlt: Nebenstelle oder nach draussen."""
    m = re.match(r"PJSIP/(\d+)-", a.env.get("agi_channel", ""))
    me = next((p for p in _ast["phones"] if m and p["ext"] == m.group(1)), None)
    want = re.sub(r"[^\d+*#]", "", a.env.get("agi_extension", ""))[:32]
    if not me and not any(p["ext"] == want for p in _ast["phones"]):      # weiterverbundener Anrufer: nur zu Nebenstellen
        return
    me = next((p for p in CFG.get("phones") or [] if me and p["ext"] == me["ext"]), me or {"ext": ""})      # Rechte: aktueller Stand
    if any(p["ext"] == want for p in _ast["phones"]):
        t = phone_target(a, [want]) if want != me["ext"] else ""
        st = a.dial(t, 60)[0] if t else ""
        if st != "ANSWER":
            a.cmd("EXEC Hangup " + ("17" if st == "BUSY" else "19" if st == "NOANSWER" else "20"))
        return
    if len(want) < 3:                                # vertippte Nebenstelle nicht als Ortsnummer waehlen
        a.cmd("EXEC Hangup 1")
        return
    ns = CFG.get("numbers") or []
    n = next((x for x in ns if x["id"] == me.get("out")), None) or (ns[0] if ns else {})
    line = next((x for x in _ast["lines"] if x["id"] == n.get("line")), None) or (_ast["lines"][0] if _ast["lines"] and not n else None)
    num = out_number(want, (next((x.get("area") for x in CFG.get("lines") or [] if line and x["id"] == line["id"]), "") or ""))
    c = {"id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3), "ts": time.time(), "line": line["id"] if line else "",
         "num": num, "name": "", "state": "wählt", "result": "unerreicht", "secs": 0, "audio": False, "dir": "out", "by": me["ext"], "dur": 0}
    try:
        if not may_dial(num, me.get("level", "de")):
            c["result"] = "gesperrt"
            log(f"Telefon {me['ext']} darf {num} nicht wählen")
            a.cmd("EXEC Hangup 21")
            return
        if not line or not (_reg.get(line["id"]) or {}).get("ok"):
            log(f"Telefon {me['ext']}: keine angemeldete Leitung für {num}")
            a.cmd("EXEC Hangup 38")
            return
        with _lock:
            _active[c["id"]] = c
        log(f"Telefon {me['ext']} ruft {num} an")
        host = line["host"].split(":")[0]
        own = norm(n.get("num")) if sum(x["line"] == line["id"] for x in ns) > 1 else ""      # mehrere Nummern je Konto
        st, _, _ = a.dial(f"PJSIP/{line['id']}/sip:{num.replace('#', '%23')}@{host}", 120,
                          f"b(absender^s^1({own}^{host}))" if own.isdigit() else "")
        if st != "ANSWER":
            a.cmd("EXEC Hangup " + ("17" if st == "BUSY" else "19" if st == "NOANSWER" else "38"))
    except Hangup:
        pass
    finally:
        st, sec, _ = a.last
        if c["result"] != "gesperrt":
            c.update(result={"ANSWER": "verbunden", "BUSY": "besetzt"}.get(st, "unerreicht"), dur=sec)
        c["end"] = time.time()
        with _lock:
            _active.pop(c["id"], None)
        write_json(CALLS / f"{c['id']}.json", {k: v for k, v in c.items() if k != "state"})


def run_call(a):
    if a.env.get("agi_context") == "tel":
        return run_out(a)
    lid = a.env.get("agi_extension", "")
    lines = [x for x in CFG.get("lines") or [] if ID_RE.match(str(x.get("id") or ""))]
    chan = re.match(r"PJSIP/([a-z0-9]+)-", a.env.get("agi_channel", ""))
    line = next((x for x in lines if lid and x.get("user") == lid), None) or \
        next((x for x in lines if chan and x["id"] == chan.group(1)), None)
    if not line:
        log(f"Anruf für unbekannte Leitung {lid[:20]}")
        return
    num = a.env.get("agi_callerid", "")
    num = "" if num.lower() in ("unknown", "anonymous", "") else re.sub(r"[^\d+*#]", "", num)[:32]
    name = a.env.get("agi_calleridname", "")
    name = "" if name.lower() in ("unknown", "anonymous", "") or norm(name) == norm(num) != "" else \
        re.sub(r"[\x00-\x1f]", "", name)[:60]
    c = {"id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3), "ts": time.time(), "line": line["id"],
         "num": num, "name": name, "state": "klingelt", "result": "verpasst", "secs": 0, "audio": False, "dir": "in", "by": "", "dur": 0}
    with _lock:
        _active[c["id"]] = c
    who = name or num or "unbekannt"
    log(f"Anruf von {who} auf {line.get('name') or line['id']}")
    raw = REC / c["id"]
    answered = False
    parts = []
    try:
        after = decide(line, num, CFG.get("rules") or [])
        # angerufene Nummer: je nach Anbieter in der Anfrage selbst, in To oder in P-Called-Party-ID
        ns = own_numbers(CFG, line, [lid] + [x for h in ("To", "P-Called-Party-ID")
                                             for x in re.findall(r"sips?:([^@;>]+)@", a.full("${PJSIP_HEADER(read,%s)}" % h))[:1]])
        if ns and not any(x.get("ab", True) for x in ns):
            after = None                             # fuer diese Rufnummer kein Anrufbeantworter
        tk = line.get("talk") or {}
        ast = Assistant(line, c) if after is not None and tk.get("on") and tk.get("mode") == "ki" and CFG.get("ki_key") else None
        a.cmd("EXEC Ringing")
        t0, busy = time.time(), False
        if after != 0:
            r = ring_phones(a, c, line, ns, 120 if after is None else after)
            if r:
                return
            busy = r is None
        if after is None and busy:
            a.cmd("EXEC Hangup 17")
            return
        if not busy:
            a.wait(max(0, (600 if after is None else after) - (time.time() - t0)))
        if after is None:
            return
        a.up()
        r, _ = a.cmd("ANSWER")
        if r == "-1":
            raise Hangup
        answered = True
        c.update(state="Ansage", result="aufgelegt")
        a.wait(0.6)
        talk = talk_sounds(line)
        if talk:
            if not (ast and talk["hi"] and run_ki(a, c, talk, parts, ast)):
                run_talk(a, c, talk, parts, greet=not parts)
        else:
            a.play(sound(line["id"]), "#")
        if not talk and line.get("record", True):
            a.play(SND / "ton")
            c["state"] = "Aufnahme"
            mx = max(10, min(600, int(line.get("max_s", 180))))
            sil = max(0, min(30, int(line.get("silence", 8))))
            _, gone = listen(a, raw.with_suffix(".wav16"), mx, sil)
            if gone:
                raise Hangup
        a.cmd("HANGUP")
    except Hangup:
        pass
    finally:
        if not answered and a.var("HANGUPCAUSE") == "26":      # 26 = an einem anderen Telefon angenommen
            c["result"] = "angenommen"
        c["end"] = time.time()
        try:
            if any(x.get("r") != "k" for x, _ in parts):      # sonst hat nur der Assistent gesprochen
                c["answers"] = join(parts, raw.with_suffix(".wav16"))
            finish(c, {**line, "min_s": 0} if c.get("answers") else line, raw.with_suffix(".wav16"))
        finally:
            for _, f in parts:
                if c["id"] in f.name:
                    f.unlink(missing_ok=True)
            with _lock:
                _active.pop(c["id"], None)
        log(f"Anruf von {who} beendet: {c['result']}" + (f", {c['secs']} s Aufnahme" if c["audio"] else ""))


def finish(c, line, rec):
    secs = wav_len(rec)
    if secs >= max(0.5, float(line.get("min_s", 2))):
        wav, mp3 = AUDIO / f"{c['id']}.wav", AUDIO / f"{c['id']}.mp3"
        shutil.move(rec, wav)
        r = subprocess.run(["lame", "--quiet", "-m", "m", "-b", "32", "-q", "5", str(wav), str(mp3)],
                           capture_output=True, timeout=120)
        if r.returncode:
            log(f"MP3 nicht erzeugt: {r.stderr.decode(errors='replace')[:160]}")
        for f in (wav, mp3):
            if f.exists():
                shutil.chown(f, "root", "root")
                os.chmod(f, 0o600)
        c.update(result="nachricht", secs=round(secs, 1), audio=True)
    rec.unlink(missing_ok=True)
    write_json(CALLS / f"{c['id']}.json", {k: v for k, v in c.items() if k != "state"})


def agi_server():
    p = Path("/run/pagurus/agi.sock")
    p.parent.mkdir(exist_ok=True)
    p.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(p))
    shutil.chown(p, "asterisk", "asterisk")
    os.chmod(p, 0o600)
    s.listen(10)
    while True:
        conn, _ = s.accept()
        threading.Thread(target=_serve, args=(conn,), daemon=True).start()


def _serve(conn):
    try:
        with conn:
            conn.settimeout(5)
            _, fds, _, _ = socket.recv_fds(conn, 1, 3)
            if len(fds) != 3:
                raise OSError("Brücke unvollständig")
            a = Agi(fds, conn)
            try:
                run_call(a)
            finally:
                a.close()
    except Exception as e:
        log(f"Anruf: {e.__class__.__name__}: {e}")


# ======================= Start =======================
def make_tone(path, freq=1000, secs=0.45, rate=16000):
    n = int(rate * secs)
    pcm = b"".join(struct.pack("<h", int(9000 * min(1, i / 160, (n - i) / 160) * math.sin(2 * math.pi * freq * i / rate)))
                   for i in range(n))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def prepare():
    for d in (DATA, CALLS, AUDIO, ANSAGE, REC, SND):
        d.mkdir(parents=True, exist_ok=True)
    shutil.chown(REC, "asterisk", "asterisk")          # nur hier schreibt Asterisk
    if DATA.stat().st_mode & 0o001 == 0:
        os.chmod(DATA, DATA.stat().st_mode | 0o011)    # Asterisk muss bis rec/ durchkommen
    for f in REC.iterdir():                            # Rest eines abgebrochenen Laufs
        f.unlink(missing_ok=True)
    shutil.copyfile("/app/ansage.wav", SND / "standard.wav16")
    shutil.copyfile("/app/ansage.wav", ANSAGE / "standard.wav")
    make_tone(SND / "ton.wav16")


def main():
    prepare()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    log(f"Telefondienst {VER} – SIP-Port {SIP_PORT}, Ton {RTP_PORT}–{RTP_PORT + 200}")
    threading.Thread(target=agi_server, daemon=True).start()
    n = 0
    try:
        while True:
            try:
                apply()
                if n % 5 == 0:
                    poll_reg()
                write_state()
            except Exception as e:
                log(f"{e.__class__.__name__}: {e}")
            n += 1
            time.sleep(1)
    finally:
        stop_asterisk()


if __name__ == "__main__":
    main()
