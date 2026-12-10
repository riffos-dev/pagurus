# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Sprach-Satelliten (Pagurus OS, z. B. ESP32-S3 + I2S-Mikrofon + Verstaerker): Audio per UDP, Aktivierungswort,
Sprachende, Befehl ueber die Cloud, Antwort als Sprache zurueck. Laeuft im Sprachdienst (pagurus-voice).

Protokoll, UDP-Port 10700 (SAT_PORT), Zahlen Little Endian, Audio 16 kHz 16 Bit mono:
  Satellit -> Dienst
    PVH {json}        Hallo, alle 2 s: id, name, fw, mode (wake|button), vol, room, rssi, ip
    PVA seq(u16) PCM  Mikrofon, typ. 20 ms je Paket. Im Modus wake laufend (Dienst hoert auf das Aktivierungswort),
                      im Modus button nur nach Tastendruck, bis der Dienst wieder idle meldet.
    PVB {json}        Taste: {"ev":"press"} = sofort zuhoeren / Antwort abbrechen, {"ev":"cancel"}
  Dienst -> Satellit
    PVK {json}        Antwort auf Hallo: {"st":…, "stream": true|false (Mikrofon laufend schicken), "wake": Wort}
    PVS {json}        Zustand fuer LED/Ton: {"st":"idle|listen|think|speak|error", "beep":"wake|ok|err"}
    PVA seq(u16) PCM  Wiedergabe (Antwort, Durchsage). Kommt in Echtzeit mit ~250 ms Vorlauf.
    PVE {json}        Ende der Wiedergabe
    PVC {json}        Einstellung setzen: {"vol":0…100, "mode":"wake|button", "led":0…100}
"""
import json
import queue
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

import wakeword

FRAME = 320                                            # 20 ms bei 16 kHz
ONLINE_S = 7                                           # ohne Hallo so lange -> offline
LEAD_S = 0.25                                          # Vorlauf der Wiedergabe
PRE_S = 0.15                                           # Audio vor dem Erkennen mitnehmen (Satzanfang)


class Hub:
    """Alle Satelliten, gemeinsamer UDP-Socket. tts(text, speed) -> int16 16 kHz; cfg() -> Einstellungen des Dienstes."""

    def __init__(self, data, port, tts, cfg, cloud_url):
        self.data = Path(data)
        self.port = port
        self.tts = tts
        self.cfg = cfg
        self.cloud_url = cloud_url.rstrip("/")
        self.sats = {}
        self.by_addr = {}
        self.sock = None
        self.err = ""
        self.lock = threading.Lock()
        self.store = self.data / "sats.json"
        self._dirty = 0
        try:
            for sid, v in json.loads(self.store.read_text()).items():
                s = Sat(self, sid)
                s.meta.update({k: v.get(k) for k in ("name", "ip", "fw", "room", "mode", "vol") if v.get(k) is not None})
                s.seen = float(v.get("seen") or 0)
                self.sats[sid] = s
        except FileNotFoundError:
            pass
        except Exception as e:
            print("sats.json:", e, flush=True)

    # ---------- Netz ----------
    def start(self):
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            self.sock.bind(("0.0.0.0", self.port))
        except OSError as e:
            self.err = f"UDP {self.port}: {e}"
            print("Satelliten:", self.err, flush=True)
            return
        threading.Thread(target=self._rx, daemon=True, name="sat-rx").start()
        threading.Thread(target=self._house, daemon=True, name="sat-house").start()
        print(f"Satelliten: UDP {self.port}", flush=True)

    def send(self, addr, kind, payload):
        if self.sock and addr:
            try:
                self.sock.sendto(kind + payload, addr)
            except OSError:
                pass

    def send_json(self, addr, kind, d):
        self.send(addr, kind, json.dumps(d, separators=(",", ":")).encode())

    def _rx(self):
        while True:
            try:
                pkt, addr = self.sock.recvfrom(4096)
            except OSError:
                time.sleep(0.2)
                continue
            if len(pkt) < 3:
                continue
            kind = pkt[:3]
            try:
                if kind == b"PVA":
                    s = self.by_addr.get(addr)
                    if s and len(pkt) > 5:
                        s.audio(np.frombuffer(pkt[5: 5 + (len(pkt) - 5) // 2 * 2], "<i2"))
                elif kind == b"PVH":
                    self._hello(json.loads(pkt[3:] or b"{}"), addr)
                elif kind == b"PVB":
                    s = self.by_addr.get(addr)
                    if s:
                        s.q_put(("btn", json.loads(pkt[3:] or b"{}").get("ev", "press")))
            except Exception as e:
                print("Satellit", addr, e, flush=True)

    def _hello(self, d, addr):
        sid = str(d.get("id") or "").strip()[:64]
        if not sid:
            return
        with self.lock:
            s = self.sats.get(sid)
            if not s:
                s = self.sats[sid] = Sat(self, sid)
                self._dirty = 1
            if s.addr != addr:
                self.by_addr.pop(s.addr, None)
                s.addr = addr
                self._dirty = 1
            self.by_addr[addr] = s
        new = {"ip": addr[0], **{k: d[k] for k in ("name", "fw", "mode", "vol", "room", "rssi", "led", "mic")
                                 if d.get(k) is not None}}
        if any(s.meta.get(k) != v for k, v in new.items() if k not in ("rssi",)):
            self._dirty = 1
        s.meta.update(new)
        s.seen = time.time()
        s.ensure()
        self.send_json(addr, b"PVK", {"st": s.st, "stream": s.streaming(), "wake": s.word or "", "port": self.port})

    def _house(self):
        while True:
            time.sleep(2)
            if self._dirty:
                self._dirty = 0
                self.save()

    def save(self):
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            tmp = self.store.with_suffix(".tmp")
            tmp.write_text(json.dumps({k: {**s.meta, "seen": s.seen} for k, s in self.sats.items()}, indent=1))
            tmp.replace(self.store)
        except Exception as e:
            print("sats.json:", e, flush=True)

    # ---------- fuer die HTTP-Schnittstelle ----------
    def list(self):
        now = time.time()
        return [{"id": k, **s.meta, "online": now - s.seen < ONLINE_S, "seen": s.seen, "st": s.st, "word": s.word,
                 "wake_err": s.wake_err, "last": s.last, "score": round(s.peak, 2)}
                for k, s in sorted(self.sats.items(), key=lambda x: (x[1].meta.get("name") or x[0]).lower())]

    def say(self, text, ids=None, speed=None):
        n = 0
        for k, s in list(self.sats.items()):
            if (not ids or k in ids) and s.online():
                s.q_put(("say", (text, speed)))
                n += 1
        return n

    def set(self, sid, d):
        s = self.sats.get(sid)
        if not s:
            return False
        c = {}
        if "vol" in d:
            c["vol"] = max(0, min(100, int(d["vol"])))
        if "led" in d:
            c["led"] = max(0, min(100, int(d["led"])))
        if d.get("mode") in ("wake", "button"):
            c["mode"] = d["mode"]
        if "name" in d:
            c["name"] = str(d["name"])[:40]
        if "room" in d:
            c["room"] = str(d["room"])[:40]
        if c:
            s.meta.update(c)
            self._dirty = 1
            self.send_json(s.addr, b"PVC", c)
        return True

    def forget(self, sid):
        s = self.sats.pop(sid, None)
        if s:
            self.by_addr.pop(s.addr, None)
            s.q_put(("stop", None))
            self._dirty = 1
        return bool(s)

    def reload_word(self):
        for s in self.sats.values():
            s.q_put(("word", None))

    # ---------- Cloud ----------
    def key(self):
        try:
            return (self.data / "cloud.key").read_text().strip()
        except OSError:
            return ""

    def command(self, s, pcm):
        """Aufnahme an die Cloud: Spracherkennung, Befehl ausfuehren, Antworttext zurueck."""
        k = self.key()
        if not k:
            raise RuntimeError("Schlüssel der Cloud fehlt (data/voice/cloud.key) – VOICE=1 in der Cloud?")
        qs = urllib.parse.urlencode({"sat": s.id, "room": s.meta.get("room") or "", "name": s.meta.get("name") or "",
                                     "rate": 16000})
        req = urllib.request.Request(f"{self.cloud_url}/api/voice/sat?{qs}", data=pcm.astype("<i2").tobytes(),
                                     method="POST", headers={"Content-Type": "application/octet-stream",
                                                             "X-Pagurus-Voice": k})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("detail")
            except Exception:
                msg = str(e)
            raise RuntimeError(f"Cloud: {msg}")


class Sat:
    def __init__(self, hub, sid):
        self.hub = hub
        self.id = sid
        self.addr = None
        self.meta = {"name": "", "mode": "wake"}
        self.seen = 0.0
        self.st = "idle"
        self.q = None
        self.det = None
        self.vad = None
        self.word = ""
        self.wake_err = ""
        self.peak = 0.0
        self.last = {}
        self.seq = 0

    def online(self):
        return time.time() - self.seen < ONLINE_S

    def streaming(self):
        return self.meta.get("mode", "wake") == "wake" and self.det is not None

    def ensure(self):
        if self.q is None:
            self.q = queue.Queue(maxsize=400)
            threading.Thread(target=self._run, daemon=True, name=f"sat-{self.id}").start()

    def q_put(self, item):
        if self.q is None:
            return
        try:
            self.q.put_nowait(item)
        except queue.Full:
            pass

    def audio(self, pcm):
        self.q_put(("a", pcm))

    def state(self, st, beep=None):
        self.st = st
        d = {"st": st}
        if beep:
            d["beep"] = beep
        self.hub.send_json(self.addr, b"PVS", d)

    # ---------- Ablauf ----------
    def _load_word(self):
        c = self.hub.cfg()
        word = c.get("wake_word") or "hey_jarvis"
        self.det = None
        self.word = ""
        if not word or word == "-":
            self.wake_err = ""
            return
        try:
            self.det = wakeword.Detector(self.hub.data / "wakeword", word, gain=1.0)
            self.word = word
            self.wake_err = ""
        except Exception as e:
            self.wake_err = f"{word}: {e}"[:200]
            print("Aktivierungswort", self.wake_err, flush=True)

    def _run(self):
        self._load_word()
        if self.vad is None:
            try:
                self.vad = wakeword.StreamVAD()
            except Exception as e:
                print("VAD:", e, flush=True)
        pre = np.zeros(0, np.int16)
        hits = 0
        while True:
            try:
                kind, v = self.q.get(timeout=1)
            except queue.Empty:
                continue
            if kind == "stop":
                return
            if kind == "word":
                self._load_word()
                continue
            if kind == "say":
                self._speak(*v)
                self._idle()
                continue
            if kind == "btn":
                if v == "press":
                    self._session("Taste")
                continue
            if kind != "a" or self.st != "idle":
                continue
            pre = np.concatenate([pre, v])[-int(16000 * PRE_S):]
            if not self.det or self.meta.get("mode", "wake") != "wake":
                continue
            thr = float(self.hub.cfg().get("wake_threshold") or 0.5)
            for sc in self.det.feed(v):
                self.peak = max(self.peak * 0.995, sc)
                hits = hits + 1 if sc >= thr else 0
                if hits >= 1:
                    hits = 0
                    self.last = {"ts": time.time(), "wake": round(sc, 2)}
                    self._session("Aktivierungswort", pre)
                    pre = np.zeros(0, np.int16)
                    break

    def _idle(self):
        self.state("idle")
        if self.det:
            self.det.reset()
        while not self.q.empty():                     # liegengebliebenes Audio verwerfen
            try:
                it = self.q.get_nowait()
                if it[0] in ("say", "word", "stop"):
                    self.q.put_nowait(it)
                    break
            except queue.Empty:
                break

    def _session(self, why, pre=None):
        follow = True
        rounds = 0
        while follow and rounds < 3:
            rounds += 1
            pcm = self._listen(pre)
            pre = None
            if pcm is None:
                self.state("idle", "err" if rounds == 1 else None)
                break
            follow = self._answer(pcm)
        self._idle()

    def _listen(self, pre=None):
        """Aufnehmen bis zum Satzende. None = nichts gesagt bzw. abgebrochen."""
        c = self.hub.cfg()
        self.state("listen", "wake")
        t0 = time.time()
        buf = [pre] if pre is not None and len(pre) else []
        if self.vad:
            self.vad.reset()
        speech = 0.0
        quiet = 0.0
        max_s = float(c.get("listen_max") or 10)
        end_s = float(c.get("listen_end") or 0.8)
        start_s = float(c.get("listen_start") or 5)
        # Satellit beginnt nach dem Ton zu senden; Ton (~150 ms) selbst nicht als Sprache werten
        skip = int(16000 * 0.12)
        while True:
            el = time.time() - t0
            if el > max_s or (not speech and el > start_s):
                break
            try:
                kind, v = self.q.get(timeout=0.5)
            except queue.Empty:
                if el > 3 and not buf:
                    return None                       # Satellit schickt nichts
                continue
            if kind == "btn":
                if v == "press" and speech:
                    break                             # zweiter Druck = fertig
                if v == "cancel":
                    return None
                continue
            if kind in ("say", "word", "stop"):
                self.q_put((kind, v))
                return None
            if kind != "a":
                continue
            buf.append(v)
            a = v
            if skip > 0:
                cut = min(skip, len(a))
                skip -= cut
                a = a[cut:]
            if not len(a):
                continue
            if self.vad:
                for p in self.vad.feed(a.astype(np.float32) / 32768):
                    if p >= 0.5:
                        speech += 0.032
                        quiet = 0.0
                    elif speech:
                        quiet += 0.032
            else:                                     # ohne VAD: Pegel
                lvl = float(np.sqrt(np.mean((a.astype(np.float32) / 32768) ** 2)))
                if lvl > 0.02:
                    speech += len(a) / 16000
                    quiet = 0.0
                elif speech:
                    quiet += len(a) / 16000
            if speech >= 0.25 and quiet >= end_s:
                break
        if speech < 0.25:
            return None
        return np.concatenate(buf)

    def _answer(self, pcm):
        """Befehl ausfuehren und antworten. True = Rueckfrage, weiter zuhoeren."""
        self.state("think")
        t0 = time.time()
        try:
            r = self.hub.command(self, pcm)
        except Exception as e:
            self.last = {**self.last, "ts": time.time(), "err": str(e)[:200]}
            print(f"Satellit {self.id}: {e}", flush=True)
            self.state("error", "err")
            time.sleep(0.5)
            return False
        self.last = {"ts": time.time(), "heard": r.get("heard") or "", "reply": r.get("reply") or "",
                     "ok": bool(r.get("ok")), "ms": int((time.time() - t0) * 1000), "secs": round(len(pcm) / 16000, 1)}
        if not r.get("heard"):
            self.state("idle", "err")
            return False
        if r.get("speak", True) and r.get("reply"):
            self._speak(r["reply"], r.get("speed"))
        else:
            self.state("idle", "ok" if r.get("ok") else "err")
        return bool(r.get("follow"))

    def _speak(self, text, speed=None):
        try:
            pcm = self.hub.tts(text, speed or 1.0)
        except Exception as e:
            print(f"Satellit {self.id}: Sprachausgabe {e}", flush=True)
            self.state("error", "err")
            return
        self.play(pcm)

    def play(self, pcm):
        self.state("speak")
        n = (len(pcm) + FRAME - 1) // FRAME
        t0 = time.monotonic()
        for k in range(n):
            due = t0 + k * FRAME / 16000 - LEAD_S
            d = due - time.monotonic()
            if d > 0:
                time.sleep(d)
            self.seq = (self.seq + 1) & 0xFFFF
            self.hub.send(self.addr, b"PVA", struct.pack("<H", self.seq) + pcm[k * FRAME:(k + 1) * FRAME].astype("<i2").tobytes())
            if k % 10 == 0 and self._cancelled():
                break
        self.hub.send_json(self.addr, b"PVE", {"n": n})
        rest = t0 + n * FRAME / 16000 - time.monotonic() + 0.1
        if rest > 0:
            time.sleep(rest)

    def _cancelled(self):
        """Tastendruck waehrend der Ausgabe bricht ab; Mikrofon-Audio dabei verwerfen."""
        keep = []
        stop = False
        while True:
            try:
                it = self.q.get_nowait()
            except queue.Empty:
                break
            if it[0] == "btn":
                stop = True
            elif it[0] != "a":
                keep.append(it)
        for it in keep:
            self.q_put(it)
        return stop
