# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus Telefondienst (Plugin Telefon der Pagurus Cloud): Anrufbeantworter mit Asterisk.

Asterisk meldet sich je Leitung mit einem SIP-Konto an: direkt beim Telefonanbieter oder als IP-Telefon an einer FRITZ!Box. Jeder Anruf
landet im Waehlplan bei genau einem Schritt: AGI an dieses Programm (nur 127.0.0.1). Es entscheidet, wann abgenommen
wird, spielt die Ansage, nimmt auf und legt die Aufnahme fuer die Cloud ab. Hinauswaehlen kann der Dienst nicht: im
Waehlplan gibt es kein Dial, und SIP nimmt nur Pakete von den eingetragenen Adressen an.

Abstimmung mit der Cloud nur ueber Dateien in /data (= data/telefon der Cloud):
  config.json          von der Cloud: Leitungen (Adresse, Zugang, Zeiten), Rufnummern-Regeln
  ansage/<id>.wav      von der Cloud: Ansage je Leitung (16 kHz, mono, 16 bit); fehlt sie, gilt die mitgelieferte
  calls/<id>.json      von hier: beendeter Anruf, die Cloud uebernimmt und loescht die Datei
  audio/<id>.wav/.mp3  von hier: Aufnahme (wav fuer die Spracherkennung, mp3 zum Anhoeren)
  state.json           von hier: Anmeldung je Leitung, laufende Anrufe, Protokoll
"""
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

VER = "1.0.0"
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
AGI_PORT = _port("TELEFON_AGI_PORT", 14573)
ID_RE = re.compile(r"^[a-z0-9]{1,20}$")
LOG = []
_lock = threading.RLock()
_active = {}                                         # Anruf-ID -> Anruf
_reg = {}                                            # Leitung -> {"ok", "txt", "since"}
CFG = {"lines": [], "rules": []}
_ast = {"proc": None, "lines": [], "hash": "", "since": 0, "err": ""}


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
app_playback func_callerid func_channel res_security_log""".split()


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


def pjsip_conf(lines):
    out = ["; von pagurus_telefon.py erzeugt", "[global]", "type=global", "user_agent=RiffOS Telefon",
           "endpoint_identifier_order=line,ip", "", "[system]", "type=system", "timer_t1=500", "",
           "[udp]", "type=transport", "protocol=udp", f"bind=0.0.0.0:{SIP_PORT}", ""]
    ips = sorted({i for ln in lines for i in ln["ips"]})
    if ips:
        out += ["[nur-registrar]", "type=acl", "deny=0.0.0.0/0.0.0.0"] + [f"permit={i}/255.255.255.255" for i in ips] + [""]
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
                f"outbound_auth={i}-auth", f"aors={i}", "", f"[{i}]", "type=aor", "max_contacts=0", f"contact=sip:{ip}:{port}",
                f"qualify_frequency={keep}", "authenticate_qualify=yes", ""]
        new = [x for x in ln["ips"] if x not in seen]   # ohne „line“-Kennung: Absenderadresse, Leitung = gewaehlter Benutzer
        if new:
            seen.update(new)
            out += [f"[{i}-ip]", "type=identify", f"endpoint={i}"] + [f"match={x}" for x in new] + [""]
    return "\n".join(out) + "\n"


def write_conf(lines):
    ETC.mkdir(parents=True, exist_ok=True)
    f = {
        "asterisk.conf": "[directories]\nastetcdir => /etc/asterisk\nastmoddir => /usr/lib/asterisk/modules\n"
                         "astvarlibdir => /var/lib/asterisk\nastdbdir => /var/lib/asterisk\n"
                         "astdatadir => /var/lib/asterisk\nastspooldir => /var/spool/asterisk\n"
                         "astrundir => /var/run/asterisk\nastlogdir => /var/log/asterisk\n\n"
                         "[options]\nverbose = 2\nmaxcalls = 10\nlive_dangerously = no\n",
        "modules.conf": "[modules]\nautoload=no\n" + "".join(f"load = {m}.so\n" for m in MODULES),
        "logger.conf": "[general]\ndateformat=%F %T\n[logfiles]\nmessages => notice,warning,error\n",
        "rtp.conf": f"[general]\nrtpstart={RTP_PORT}\nrtpend={RTP_PORT + 40}\nstrictrtp=yes\n",
        "extensions.conf": "[general]\nstatic=yes\nwriteprotect=yes\n\n[default]\n\n[ab]\n"
                           f"exten => _[+a-zA-Z0-9].,1,AGI(agi://127.0.0.1:{AGI_PORT}/)\n same => n,Hangup()\n"
                           f"exten => s,1,AGI(agi://127.0.0.1:{AGI_PORT}/)\n same => n,Hangup()\n",
        "pjsip.conf": pjsip_conf(lines),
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
    h = hashlib.sha256(json.dumps([[ln.get(k) for k in ("id", "host", "ip", "port", "user", "auth", "password", "keep")] for ln in lines])
                       .encode()).hexdigest()
    if h == _ast["hash"] and (running() or not lines):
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
    _ast.update(hash=h, lines=lines)
    if lines:
        write_conf(lines)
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


def poll_reg():
    if not running():
        return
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
        d = {"ver": VER, "ts": time.time(), "asterisk": running(), "sip_port": SIP_PORT, "lines": dict(_reg),
             "active": [{k: c[k] for k in ("id", "ts", "line", "num", "name", "state")} for c in _active.values()],
             "log": LOG[-100:]}
    write_json(STATE_F, d)


# ======================= AGI: ein Anruf =======================
class Hangup(Exception):
    pass


class Agi:
    def __init__(self, conn):
        self.conn, self.f, self.env, self.gone = conn, conn.makefile("rwb"), {}, False
        while True:
            line = self.f.readline().decode("utf-8", "replace").strip()
            if not line:
                break
            k, _, v = line.partition(":")
            self.env[k.strip()] = v.strip()

    def cmd(self, c, dead=False):
        """-> (result, Zusatz). Aufgelegt -> Hangup, ausser dead=True."""
        if self.gone and not dead:
            raise Hangup
        try:
            self.f.write((c + "\n").encode())
            self.f.flush()
            while True:
                raw = self.f.readline()
                if not raw:
                    self.gone = True
                    raise Hangup
                r = raw.decode("utf-8", "replace").strip()
                if r == "HANGUP":
                    self.gone = True
                    continue
                if r.startswith("520-"):               # mehrzeilige Hilfe bis „520 End …“
                    while not self.f.readline().startswith(b"520 "):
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


def sound(lid):
    """Ansage der Leitung als Asterisk-Datei (ohne Endung). Asterisk erkennt 16 kHz nur an der Endung .wav16."""
    src = ANSAGE / f"{lid}.wav"
    if not src.exists():
        return SND / "standard"
    dst = SND / f"{lid}.wav16"
    if not dst.exists() or dst.stat().st_mtime != src.stat().st_mtime:
        shutil.copy2(src, dst)
        os.chmod(dst, 0o644)
    return SND / lid


def run_call(a):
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
         "num": num, "name": name, "state": "klingelt", "result": "verpasst", "secs": 0, "audio": False}
    with _lock:
        _active[c["id"]] = c
    who = name or num or "unbekannt"
    log(f"Anruf von {who} auf {line.get('name') or line['id']}")
    raw = REC / c["id"]
    answered = False
    try:
        after = decide(line, num, CFG.get("rules") or [])
        a.cmd("EXEC Ringing")
        a.wait(600 if after is None else after)
        if after is None:
            return
        a.up()
        r, _ = a.cmd("ANSWER")
        if r == "-1":
            raise Hangup
        answered = True
        c.update(state="Ansage", result="aufgelegt")
        a.wait(0.6)
        a.play(sound(line["id"]), "#")
        if line.get("record", True):
            a.play(SND / "ton")
            c["state"] = "Aufnahme"
            mx = max(10, min(600, int(line.get("max_s", 180))))
            sil = max(0, min(30, int(line.get("silence", 8))))
            a.cmd(f'RECORD FILE {raw} wav16 "#" {mx * 1000}' + (f" s={sil}" if sil else ""))
        a.cmd("HANGUP")
    except Hangup:
        pass
    finally:
        if not answered and a.var("HANGUPCAUSE") == "26":      # 26 = an einem anderen Telefon angenommen
            c["result"] = "angenommen"
        c["end"] = time.time()
        try:
            finish(c, line, raw.with_suffix(".wav16"))
        finally:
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
    s = socket.create_server(("127.0.0.1", AGI_PORT), backlog=10)
    while True:
        conn, _ = s.accept()
        threading.Thread(target=_serve, args=(conn,), daemon=True).start()


def _serve(conn):
    try:
        with conn:
            conn.settimeout(900)
            run_call(Agi(conn))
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
    log(f"Telefondienst {VER} – SIP-Port {SIP_PORT}, Ton {RTP_PORT}–{RTP_PORT + 40}")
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
