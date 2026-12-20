# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Google Cast (Nest Audio/Mini, Chromecast, Lautsprecher mit „Chromecast built-in“) – kleiner Sender ohne Zusatzpakete.

Weg: TLS auf Port 8009, Nachrichten CastMessage (Protobuf, hier von Hand kodiert: 4 Byte Laenge + Felder 1–6).
Abgespielt wird ueber den „Default Media Receiver“ (App CC1AD845): LOAD mit der Adresse (Navidrome-MP3 oder Radio).
Die Geraete werden per IP angesprochen (Cloud und Lautsprecher liegen meist in verschiedenen Netzen, mDNS kommt
dann nicht durch). Suche: Port 8009 in den angegebenen /24-Netzen, Name ueber http://<ip>:8008/setup/eureka_info.

Je Geraet haelt ein Hintergrund-Thread die Verbindung (PING/PONG, Empfaenger- und Medienstatus). Endet ein Titel
(IDLE/FINISHED) oder bricht er ab (IDLE/ERROR), ruft er on_idle(ip, grund) – musik.py startet dann den naechsten.
"""
import json
import socket
import ssl
import struct
import threading
import time
import urllib.request

APP = "CC1AD845"                       # Default Media Receiver
NS_CONN = "urn:x-cast:com.google.cast.tp.connection"
NS_HB = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RCV = "urn:x-cast:com.google.cast.receiver"
NS_MEDIA = "urn:x-cast:com.google.cast.media"
SRC = "sender-pagurus"

on_idle = None                          # Rueckruf (ip, grund) – setzt musik.py
on_change = None                        # Rueckruf () – Zustand hat sich geaendert
_devs = {}
_lock = threading.Lock()


# ======================= Protobuf (nur CastMessage) =======================
def _varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def _str(field, s):
    b = s.encode()
    return bytes([(field << 3) | 2]) + _varint(len(b)) + b


def encode(src, dst, ns, payload):
    m = bytes([0x08, 0]) + _str(2, src) + _str(3, dst) + _str(4, ns) + bytes([0x28, 0]) + _str(6, payload)
    return struct.pack(">I", len(m)) + m


def decode(m):
    i, o = 0, {}
    while i < len(m):
        key = m[i]
        i += 1
        f, t = key >> 3, key & 7
        if t == 0:
            v = 0
            sh = 0
            while True:
                b = m[i]
                i += 1
                v |= (b & 0x7F) << sh
                sh += 7
                if not b & 0x80:
                    break
            o[f] = v
        elif t == 2:
            n = 0
            sh = 0
            while True:
                b = m[i]
                i += 1
                n |= (b & 0x7F) << sh
                sh += 7
                if not b & 0x80:
                    break
            o[f] = m[i:i + n]
            i += n
        else:
            raise ValueError("Cast: unbekannter Feldtyp")
    return {"src": o.get(2, b"").decode(), "dst": o.get(3, b"").decode(), "ns": o.get(4, b"").decode(),
            "data": o.get(6, b"").decode("utf-8", "replace")}


# ======================= Verbindung je Geraet =======================
class Dev:
    def __init__(self, ip):
        self.ip = ip
        self.sock = None
        self.wlock = threading.Lock()
        self.rid = 0
        self.wait = {}                  # requestId -> [Event, Antwort]
        self.vol = None                 # 0..100
        self.mute = False
        self.vctl = ""                  # controlType: attenuation | master | fixed (fest -> Lautstaerke im Stream)
        self.svol = 100                 # Stream-Lautstaerke (nur bei fixed)
        self.app = None                 # laufende App {appId, sessionId, transportId, displayName}
        self.media = {}                 # letzter MEDIA_STATUS-Eintrag
        self.connected = set()
        self.ok = False
        self.err = ""
        self.last = 0
        self.want = 0                   # zuletzt benutzt (Verbindung nur halten, solange gebraucht)
        self.t = None

    # --- Senden/Empfangen ---
    def _send(self, dst, ns, obj):
        with self.wlock:
            if not self.sock:
                raise RuntimeError("Cast: keine Verbindung")
            self.sock.sendall(encode(SRC, dst, ns, json.dumps(obj)))

    def _req(self, dst, ns, obj, timeout=8):
        with self.wlock:
            self.rid += 1
            rid = self.rid
        obj["requestId"] = rid
        ev = [threading.Event(), None]
        self.wait[rid] = ev
        try:
            self._connect_to(dst)
            self._send(dst, ns, obj)
            if not ev[0].wait(timeout):
                raise RuntimeError("Cast: keine Antwort von " + self.ip)
            return ev[1]
        finally:
            self.wait.pop(rid, None)

    def _connect_to(self, dst):
        if dst not in self.connected:
            self._send(dst, NS_CONN, {"type": "CONNECT", "origin": {}, "userAgent": "RiffOS-Cloud"})
            self.connected.add(dst)

    def _open(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE                 # Cast-Geraete haben eigene, nicht pruefbare Zertifikate
        s = socket.create_connection((self.ip, 8009), timeout=5)
        self.sock = ctx.wrap_socket(s, server_hostname=self.ip)
        self.sock.settimeout(1.0)
        self.connected = set()
        self._connect_to("receiver-0")
        self._send("receiver-0", NS_RCV, {"type": "GET_STATUS", "requestId": 0})
        self.ok, self.err = True, ""

    def _close(self):
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None
        self.ok = False
        self.connected = set()

    def ensure(self):
        self.want = time.time()
        if not self.t or not self.t.is_alive():
            self.t = threading.Thread(target=self._run, daemon=True)
            self.t.start()
        for _ in range(60):
            if self.sock:
                return
            if self.err and not self.sock and time.time() - self.last < 1:
                break
            time.sleep(0.1)
        if not self.sock:
            raise RuntimeError("Cast: " + self.ip + " nicht erreichbar" + (f" ({self.err})" if self.err else ""))

    def _run(self):
        buf = b""
        ping = 0
        while time.time() - self.want < 900:          # 15 min ohne Bedienung -> Verbindung schliessen
            if not self.sock:
                try:
                    self._open()
                    buf = b""
                except OSError as e:
                    self.err = str(e)[:80]
                    self.last = time.time()
                    time.sleep(5)
                    continue
            try:
                if time.time() - ping > 5:
                    ping = time.time()
                    self._send("receiver-0", NS_HB, {"type": "PING"})
                try:
                    d = self.sock.recv(65536)
                    if not d:
                        raise OSError("Verbindung beendet")
                    buf += d
                    self.last = time.time()
                except (socket.timeout, ssl.SSLWantReadError):
                    pass
                while len(buf) >= 4:
                    n = struct.unpack(">I", buf[:4])[0]
                    if len(buf) < 4 + n:
                        break
                    m, buf = decode(buf[4:4 + n]), buf[4 + n:]
                    self._handle(m)
                if time.time() - self.last > 30:
                    raise OSError("keine Antwort (PONG)")
            except (OSError, ValueError) as e:
                self.err = str(e)[:80]
                self._close()
                if on_change:
                    on_change()
                time.sleep(2)
        self._close()

    def _handle(self, m):
        try:
            j = json.loads(m["data"] or "{}")
        except ValueError:
            return
        typ = j.get("type")
        if typ == "PING":
            self._send(m["src"], NS_HB, {"type": "PONG"})
            return
        if typ == "CLOSE":
            self.connected.discard(m["src"])
            return
        changed = False
        if typ == "RECEIVER_STATUS":
            st = j.get("status") or {}
            v = st.get("volume") or {}
            if "level" in v:
                self.vol = int(round(float(v["level"]) * 100))
            self.mute = bool(v.get("muted"))
            self.vctl = v.get("controlType") or self.vctl
            apps = st.get("applications") or []
            self.app = apps[0] if apps else None
            if not self.app or self.app.get("appId") != APP:
                self.media = {}
            changed = True
        elif typ == "MEDIA_STATUS":
            ss = j.get("status") or []
            if ss:
                old = self.media.get("playerState")
                new = dict(self.media)
                new.update(ss[0])
                if "idleReason" not in ss[0]:
                    new.pop("idleReason", None)
                self.media = new
                if new.get("playerState") == "IDLE" and old != "IDLE" and new.get("idleReason") and on_idle:
                    threading.Thread(target=on_idle, args=(self.ip, new.get("idleReason")), daemon=True).start()
            changed = True
        elif typ in ("LOAD_FAILED", "LOAD_CANCELLED", "INVALID_REQUEST") and on_idle:
            threading.Thread(target=on_idle, args=(self.ip, "ERROR"), daemon=True).start()
        rid = j.get("requestId")
        if rid and rid in self.wait:
            self.wait[rid][1] = j
            self.wait[rid][0].set()
        if changed and on_change:
            on_change()


def dev(ip):
    with _lock:
        d = _devs.get(ip)
        if not d:
            d = _devs[ip] = Dev(ip)
    d.ensure()
    return d


def _session(d):
    """Default Media Receiver starten (falls nicht schon da) -> transportId."""
    if not d.app or d.app.get("appId") != APP:
        r = d._req("receiver-0", NS_RCV, {"type": "LAUNCH", "appId": APP}, timeout=15)
        if (r or {}).get("type") == "LAUNCH_ERROR":
            raise RuntimeError("Cast: App startet nicht (" + str(r.get("reason")) + ")")
        for _ in range(30):
            if d.app and d.app.get("appId") == APP and d.app.get("transportId"):
                break
            time.sleep(0.2)
    if not d.app or not d.app.get("transportId"):
        raise RuntimeError("Cast: keine Sitzung")
    return d.app["transportId"]


def play(ip, url, title="", artist="", album="", image="", live=False):
    d = dev(ip)
    tr = _session(d)
    md = {"metadataType": 3 if not live else 0, "title": title or ""}
    if artist:
        md["artist"] = artist
    if album:
        md["albumName"] = album
    if image:
        md["images"] = [{"url": image}]
    ct = "audio/mpeg" if "/rest/stream" in url or url.lower().split("?")[0].endswith(".mp3") else "audio/mpeg"
    r = d._req(tr, NS_MEDIA, {"type": "LOAD", "autoplay": True, "currentTime": 0, "sessionId": d.app.get("sessionId"),
                              "media": {"contentId": url, "contentType": ct, "streamType": "LIVE" if live else "BUFFERED",
                                        "metadata": md}}, timeout=20)
    if (r or {}).get("type") in ("LOAD_FAILED", "LOAD_CANCELLED", "INVALID_REQUEST"):
        raise RuntimeError("Cast: Titel laesst sich nicht laden")
    if d.vctl == "fixed" and d.svol < 100:
        try:
            volume(ip, d.svol)
        except RuntimeError:
            pass
    return r


def _media(ip, typ):
    d = dev(ip)
    if not d.app or d.app.get("appId") != APP or not d.media.get("mediaSessionId"):
        return
    d._req(d.app["transportId"], NS_MEDIA, {"type": typ, "mediaSessionId": d.media["mediaSessionId"]})


def pause(ip):
    _media(ip, "PAUSE")


def resume(ip):
    _media(ip, "PLAY")


def stop(ip):
    d = dev(ip)
    if d.app and d.app.get("appId") == APP:
        try:
            d._req("receiver-0", NS_RCV, {"type": "STOP", "sessionId": d.app.get("sessionId")})
        except RuntimeError:
            pass


def volume(ip, level=None, muted=None):
    d = dev(ip)
    if d.vctl == "fixed" and level is not None:
        # Geraetelautstaerke fest (z. B. Google TV am Verstaerker per HDMI): Lautstaerke des Streams setzen
        d.svol = max(0, min(100, int(level)))
        if d.app and d.app.get("appId") == APP and d.media.get("mediaSessionId"):
            d._req(d.app["transportId"], NS_MEDIA, {"type": "SET_VOLUME", "mediaSessionId": d.media["mediaSessionId"],
                                                   "volume": {"level": d.svol / 100}})
        if on_change:
            on_change()
        return
    v = {}
    if level is not None:
        v["level"] = max(0.0, min(1.0, int(level) / 100))
    if muted is not None:
        v["muted"] = bool(muted)
    d._req("receiver-0", NS_RCV, {"type": "SET_VOLUME", "volume": v})


def status(ip):
    """{ok, vol, mute, app, state, title, artist, image, pos, dur, idle}"""
    d = _devs.get(ip)
    if not d:
        return {"ok": False}
    m = d.media or {}
    md = (m.get("media") or {}).get("metadata") or {}
    img = ((md.get("images") or [{}])[0] or {}).get("url") or ""
    return {"ok": bool(d.sock), "vol": d.svol if d.vctl == "fixed" else d.vol, "vctl": d.vctl, "mute": d.mute, "app": (d.app or {}).get("displayName") or "",
            "ours": bool(d.app and d.app.get("appId") == APP), "state": m.get("playerState") or "",
            "idle": m.get("idleReason") or "", "title": md.get("title") or "", "artist": md.get("artist") or "",
            "image": img, "pos": m.get("currentTime") or 0,
            "url": (m.get("media") or {}).get("contentId") or "", "err": d.err}


# ======================= Suche =======================
def name_of(ip):
    try:
        with urllib.request.urlopen(f"http://{ip}:8008/setup/eureka_info?params=name,device_info", timeout=3) as r:
            j = json.loads(r.read(65536) or b"{}")
        n = j.get("name") or ""
        mdl = (j.get("device_info") or {}).get("model_name") or ""
        return n, mdl
    except Exception:
        return "", ""


def _probe(ip, out):
    try:
        s = socket.create_connection((ip, 8009), timeout=0.6)
        s.close()
    except OSError:
        return
    n, mdl = name_of(ip)
    out.append({"ip": ip, "n": n or f"Google Cast {ip}", "model": mdl})


def scan(nets):
    """nets: ['192.168.3', '192.168.5'] -> Geraete mit offenem Port 8009."""
    out, th = [], []
    for net in nets:
        net = ".".join(str(net).strip().split(".")[:3])
        if net.count(".") != 2:
            continue
        for i in range(1, 255):
            t = threading.Thread(target=_probe, args=(f"{net}.{i}", out), daemon=True)
            t.start()
            th.append(t)
            if len(th) >= 64:
                for x in th:
                    x.join()
                th = []
    for x in th:
        x.join()
    return sorted(out, key=lambda x: tuple(int(p) for p in x["ip"].split(".")))
