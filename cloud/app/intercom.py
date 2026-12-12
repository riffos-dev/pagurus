# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Video-Gegensprechen zwischen Sprechstellen (Tuerspion-Tablets).

Bild und Ton laufen direkt von Tablet zu Tablet (WebRTC im Heimnetz, ohne STUN/TURN). Die Cloud vermittelt nur:
wer gerade erreichbar ist (Tafeln, deren Tuer-Seite in den letzten 60 s gefragt hat und Video kann) und die
Signalisierung (Klingeln, Annehmen, SDP, ICE, Auflegen) als kurze Nachrichten im Speicher mit Long-Polling.

Nachrichten: {"t": ring|accept|decline|busy|offer|answer|ice|hangup, "call": <id>, "d": <beliebig>}"""
import asyncio
import time

from core import q

SEEN_S = 60                 # so lange gilt eine Sprechstelle nach der letzten Anfrage als erreichbar
MSG_TTL = 60                # Nachrichten verfallen nach 60 s (Klingeln laeuft hoechstens 45 s)
TYPES = ("ring", "accept", "decline", "busy", "offer", "answer", "ice", "hangup")

_seen = {}                  # Tafel-ID -> {"ts": float, "video": bool}
_box = {}                   # Tafel-ID -> [Nachricht, ...]
_seq = 0
_waiters = set()            # je wartender Long-Poll ein Event, send() weckt alle


def seen(pid, video=None):
    s = _seen.setdefault(pid, {"ts": 0, "video": False})
    s["ts"] = time.time()
    if video is not None:
        s["video"] = bool(video)


def online(pid):
    s = _seen.get(pid)
    return bool(s and time.time() - s["ts"] < SEEN_S)


def peers(me):
    """Andere Sprechstellen: alle Tafeln, die schon einmal per Video erreichbar waren (seit Start der Cloud)."""
    out = []
    for r in q("SELECT id, name, kind FROM panels ORDER BY name"):
        s = _seen.get(r["id"])
        if r["id"] == me or not s or not s.get("video") or (r["kind"] or "") == "aussen":
            continue
        out.append({"id": r["id"], "name": r["name"], "online": online(r["id"])})
    return out


def send(frm, frm_name, to, msg):
    global _seq
    t = msg.get("t")
    if t not in TYPES:
        raise ValueError("Unbekannte Nachricht")
    if not q("SELECT id FROM panels WHERE id=?", (to,), one=True):
        raise LookupError("Sprechstelle unbekannt")
    if t == "ring" and not online(to):
        raise LookupError("Sprechstelle nicht erreichbar")
    _seq += 1
    box = _box.setdefault(to, [])
    now = time.time()
    box[:] = [m for m in box if now - m["ts"] < MSG_TTL]
    box.append({"seq": _seq, "ts": now, "from": frm, "from_name": frm_name, "t": t,
                "call": str(msg.get("call") or "")[:40], "d": msg.get("d")})
    for ev in list(_waiters):
        ev.set()
    return _seq


def after(pid, seq):
    now = time.time()
    box = _box.get(pid) or []
    box[:] = [m for m in box if now - m["ts"] < MSG_TTL]
    return [m for m in box if m["seq"] > seq], _seq


async def wait(pid, seq, timeout, disconnected):
    """Long-Poll: neue Nachrichten fuer diese Tafel (seq > after). after<0 -> nur aktuelle seq, nichts Altes."""
    end = time.time() + max(0, min(timeout, 30))
    seen(pid, True)
    if seq < 0:
        return [], _seq
    ev = asyncio.Event()
    _waiters.add(ev)
    try:
        while True:
            ev.clear()
            msgs, cur = after(pid, seq)
            if msgs or time.time() >= end or await disconnected():
                seen(pid, True)
                return msgs, cur
            try:
                await asyncio.wait_for(ev.wait(), timeout=min(2.0, max(0.05, end - time.time())))
            except asyncio.TimeoutError:
                pass
    finally:
        _waiters.discard(ev)
