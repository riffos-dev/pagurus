#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Tuersprechstelle auf dem Raspberry Pi der Aussenstelle – gleiches Protokoll wie das ESP32 Audio Kit,
die Tuerspion-App (Tablets) spricht den Pi also ohne Aenderung an.

Audio: 16 kHz, 16 Bit mono, 20-ms-Pakete (320 Abtastwerte), UDP-Port 7070.
  "PGH"                 Tablet -> Pi: Hallo/Keepalive (mind. alle 2 s, sonst nach 4 s Ende)
  "PGK"                 Pi -> Tablet: Antwort auf Hallo
  "PGA" seq(u16 LE) PCM beide Richtungen: Audio. Solange vom Tablet Audio kommt (+hold_ms), schickt der Pi kein
                        Mikrofon (Wechselsprechen).
  "PGT"                 nur von 127.0.0.1 (klingel.py): Gong am Lautsprecher draussen

Ton ueber ALSA mit arecord/aplay (alsa-utils), Geraet in /etc/pagurus-aussen.json ("audio": {...}).
"""
import collections
import json
import math
import os
import socket
import struct
import subprocess
import threading
import time

CONF = os.environ.get("PAGURUS_AUSSEN_CONF", "/etc/pagurus-aussen.json")
RATE, FRAME, PORT = 16000, 320, 7070
FB = FRAME * 2                                     # Bytes je 20-ms-Paket


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def gong(vol):
    """659 Hz kurz, dann 523 Hz ausklingend (wie das Audio Kit). Liefert 16-Bit-PCM."""
    a, n, amp = 5600, 22400, vol / 100 * 14000
    out = bytearray()
    for i in range(n):
        if i < a:
            t, f, env = i / RATE, 659.25, math.exp(-i / RATE * 3.0)
        else:
            t, f, env = (i - a) / RATE, 523.25, math.exp(-(i - a) / RATE * 2.2)
        att = min(1.0, (i if i < a else i - a) / 80)
        v = amp * att * env * (0.8 * math.sin(2 * math.pi * f * t) + 0.2 * math.sin(4 * math.pi * f * t))
        out += struct.pack("<h", int(max(-32768, min(32767, v))))
    return bytes(out)


class Sprech:
    def __init__(self, cfg):
        au = cfg.get("audio") or {}
        self.dev_out = au.get("out") or "default"
        self.dev_in = au.get("in") or "default"
        self.hold = (au.get("hold_ms") or 250) / 1000
        self.gain = float(au.get("mic_gain") or 1.0)     # Software-Verstaerkung Mikrofon (zusaetzlich zu alsamixer)
        self.ding = au.get("ding", True)
        self.ding_vol = int(au.get("ding_vol") or 60)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", PORT))
        self.peer = None
        self.hello_at = 0.0
        self.rx_at = 0.0
        self.buf = collections.deque(maxlen=40)      # empfangene 20-ms-Pakete (max. 800 ms)
        self.tone = collections.deque()               # Gong-Pakete
        self.lock = threading.Lock()
        self.tx = self.rx = self.lost = self.under = 0
        self._gong = gong(self.ding_vol)

    def session(self):
        return time.time() - self.hello_at < 4.0

    # ---- Netz
    def recv_loop(self):
        last = None
        while True:
            pk, frm = self.sock.recvfrom(1500)
            now = time.time()
            if pk[:3] == b"PGH":
                if not self.session():
                    self.buf.clear()
                    log("Gespraech mit", frm[0])
                self.peer, self.hello_at = frm, now
                self.sock.sendto(b"PGK", frm)
            elif pk[:3] == b"PGA" and len(pk) >= 7:
                seq = pk[3] | (pk[4] << 8)
                if last is not None and 1 < (seq - last) & 0xFFFF < 50:
                    self.lost += ((seq - last) & 0xFFFF) - 1
                last = seq
                self.peer, self.hello_at, self.rx_at = frm, now, now
                self.rx += 1
                data = pk[5:]
                for o in range(0, len(data) - 1, FB):
                    self.buf.append(data[o:o + FB].ljust(FB, b"\0"))
            elif pk[:3] == b"PGT" and frm[0] == "127.0.0.1":
                if self.ding:
                    self.play_gong()

    def play_gong(self):
        with self.lock:
            self.tone.clear()
            g = self._gong
            for o in range(0, len(g), FB):
                self.tone.append(g[o:o + FB].ljust(FB, b"\0"))

    # ---- Lautsprecher: alle 20 ms ein Paket an aplay (blockiert im Takt der Soundkarte)
    def play_loop(self):
        silence = b"\0" * FB
        while True:
            p = subprocess.Popen(["aplay", "-q", "-D", self.dev_out, "-t", "raw", "-f", "S16_LE", "-r", str(RATE),
                                  "-c", "1", "--buffer-time=100000", "--period-time=20000"], stdin=subprocess.PIPE)
            playing = False
            try:
                while True:
                    if not playing and len(self.buf) >= 3:          # 60 ms Vorlauf gegen WLAN-Jitter
                        playing = True
                    fr = None
                    if playing:
                        if self.buf:
                            fr = self.buf.popleft()
                        else:
                            playing = False
                            self.under += 1
                    with self.lock:
                        t = self.tone.popleft() if self.tone else None
                    if t is not None:
                        fr = mix(fr, t) if fr else t
                    p.stdin.write(fr or silence)
                    p.stdin.flush()
            except Exception as e:
                log("Lautsprecher:", e)
            try:
                p.kill()
            except Exception:
                pass
            time.sleep(2)

    # ---- Mikrofon: arecord liefert 20-ms-Pakete, gesendet nur in einer Sitzung und wenn das Tablet nicht spricht
    def mic_loop(self):
        seq = 0
        while True:
            p = subprocess.Popen(["arecord", "-q", "-D", self.dev_in, "-t", "raw", "-f", "S16_LE", "-r", str(RATE),
                                  "-c", "1", "--buffer-time=100000", "--period-time=20000"], stdout=subprocess.PIPE)
            try:
                while True:
                    d = p.stdout.read(FB)
                    if not d or len(d) < FB:
                        break
                    now = time.time()
                    if self.peer and self.session() and now - self.rx_at > self.hold:
                        if self.gain != 1.0:
                            d = amp(d, self.gain)
                        self.sock.sendto(b"PGA" + struct.pack("<H", seq & 0xFFFF) + d, self.peer)
                        seq += 1
                        self.tx += 1
            except Exception as e:
                log("Mikrofon:", e)
            try:
                p.kill()
            except Exception:
                pass
            time.sleep(2)

    def status_loop(self):
        was = False
        while True:
            time.sleep(5)
            s = self.session()
            if was and not s:
                log(f"Gespraech beendet (gesendet {self.tx}, empfangen {self.rx}, verloren {self.lost}, Aussetzer {self.under})")
            was = s


def mix(a, b):
    n = FB // 2
    x, y = struct.unpack(f"<{n}h", a), struct.unpack(f"<{n}h", b)
    return struct.pack(f"<{n}h", *(max(-32768, min(32767, i + j)) for i, j in zip(x, y)))


def amp(d, g):
    n = len(d) // 2
    return struct.pack(f"<{n}h", *(max(-32768, min(32767, int(v * g))) for v in struct.unpack(f"<{n}h", d)))


def main():
    try:
        with open(CONF, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        cfg = {}
    s = Sprech(cfg)
    log(f"Sprechstelle auf UDP {PORT}, Lautsprecher {s.dev_out}, Mikrofon {s.dev_in}")
    for f in (s.play_loop, s.mic_loop, s.status_loop):
        threading.Thread(target=f, daemon=True).start()
    s.recv_loop()


if __name__ == "__main__":
    main()
