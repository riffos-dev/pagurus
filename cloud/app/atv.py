# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Android-TV-Fernbedienung (Protokoll v2, wie die Google-Home-App): Lautstaerke von Google TV / Android TV.

Gebraucht fuer Cast-Ziele, deren Cast-Lautstaerke fest ist (Google TV Streamer per HDMI am Verstaerker): die
Cloud drueckt dann die Lautstaerketasten wie die Fernbedienung (Hauptregler des Geraets).

Einmal koppeln: pair_start(ip) -> am Fernseher erscheint ein Code -> pair_finish(ip, code). Das Zertifikat der Cloud
liegt in DATA/atv/ (bleibt ueber Updates erhalten). Bibliothek androidtvremote2 (asyncio, eigener Thread).
"""
import asyncio
import threading
import time

from core import DATA

DIR = DATA / "atv"
_loop = None
_rem = {}                    # ip -> AndroidTVRemote
_pairing = {}                # ip -> AndroidTVRemote waehrend des Koppelns
_err = {}
_errt = {}
on_change = None


def available():
    try:
        import androidtvremote2  # noqa: F401
        return True
    except ImportError:
        return False


def _ensure_loop():
    global _loop
    if _loop is None:
        _loop = asyncio.new_event_loop()
        threading.Thread(target=_loop.run_forever, daemon=True).start()
    return _loop


def _run(coro, timeout=20):
    return asyncio.run_coroutine_threadsafe(coro, _ensure_loop()).result(timeout)


def _new(ip):
    from androidtvremote2 import AndroidTVRemote
    DIR.mkdir(parents=True, exist_ok=True)
    return AndroidTVRemote("Pagurus Cloud", str(DIR / "cert.pem"), str(DIR / "key.pem"), ip, loop=_ensure_loop(),
                           enable_ime=False)


def pair_start(ip):
    if not available():
        raise RuntimeError("androidtvremote2 fehlt in der Cloud")

    async def go():
        r = _new(ip)
        await r.async_generate_cert_if_missing()
        await r.async_start_pairing()
        return r
    _pairing[ip] = _run(go())
    return {"ok": True, "msg": "Code am Fernseher ablesen und eintragen"}


def pair_finish(ip, code):
    r = _pairing.get(ip)
    if not r:
        raise RuntimeError("Erst „Koppeln“ starten")

    async def go():
        await r.async_finish_pairing(str(code).strip().upper())
    try:
        _run(go())
    finally:
        _pairing.pop(ip, None)
    _rem.pop(ip, None)
    connect(ip)
    return {"ok": True}


def connect(ip):
    r = _rem.get(ip)
    if r:
        return r
    if not available():
        raise RuntimeError("androidtvremote2 fehlt in der Cloud")
    if not (DIR / "cert.pem").exists():
        raise RuntimeError("Nicht gekoppelt")
    if ip in _err and time.time() - _errt.get(ip, 0) < 30:      # nicht bei jeder Abfrage neu versuchen
        raise RuntimeError(_err[ip])

    async def go():
        x = _new(ip)
        await x.async_connect()
        x.keep_reconnecting()
        if on_change:
            x.add_volume_info_updated_callback(lambda v: on_change())
        return x
    try:
        r = _run(go(), timeout=8)
    except Exception as e:
        n = type(e).__name__
        _err[ip] = ("Nicht gekoppelt – in den Einstellungen koppeln" if "Invalid" in n or "Auth" in n
                    else f"{n}: {e}"[:120])
        _errt[ip] = time.time()
        raise RuntimeError(_err[ip])
    _err.pop(ip, None)
    _rem[ip] = r
    return r


def volume_info(ip):
    """{level, max, muted} oder None."""
    try:
        r = connect(ip)
    except RuntimeError:
        return None
    return r.volume_info


def _key(r, k):
    _loop.call_soon_threadsafe(r.send_key_command, k)


def key(ip, k):
    _key(connect(ip), k)


_after = {}
_want = {}                   # ip -> gewuenschte Lautstaerke (Prozent), arbeitet ein Hintergrund-Thread ab


def set_volume(ip, pct, after=None):
    """Prozent merken und im Hintergrund einstellen (kehrt sofort zurueck, nur der letzte Wunsch zaehlt).
    after() laeuft, wenn der Stand erreicht ist."""
    connect(ip)
    _after[ip] = after
    first = ip not in _want
    _want[ip] = max(0, min(100, int(pct)))
    if first:
        threading.Thread(target=_vol_worker, args=(ip,), daemon=True).start()


def _vol_worker(ip):
    try:
        while ip in _want:
            pct = _want[ip]
            _set_volume(ip, pct)
            if _want.get(ip) == pct:
                _want.pop(ip, None)
                fn = _after.pop(ip, None)
                if fn:
                    fn()
    except Exception as e:
        _want.pop(ip, None)
        print("ATV Lautstaerke:", ip, e, flush=True)


def _set_volume(ip, pct):
    """so oft Laut/Leise druecken, bis der Stand passt (das Protokoll kennt keinen absoluten Wert)."""
    r = connect(ip)
    v = r.volume_info or {}
    mx = int(v.get("max") or 0)
    if not mx:
        return
    want = round(max(0, min(100, int(pct))) * mx / 100)
    for _ in range(mx + 2):
        cur = int((r.volume_info or {}).get("level") or 0)
        if cur == want or _want.get(ip, pct) != pct:
            break
        _key(r, "VOLUME_UP" if want > cur else "VOLUME_DOWN")
        t = time.time()
        while time.time() - t < 0.6 and int((r.volume_info or {}).get("level") or 0) == cur:
            time.sleep(0.03)


def busy(ip):
    return ip in _want


def status(ip):
    r = _rem.get(ip)
    v = (r.volume_info if r else None) or {}
    return {"paired": (DIR / "cert.pem").exists(), "connected": bool(r), "err": _err.get(ip, ""),
            "level": v.get("level"), "max": v.get("max"), "muted": v.get("muted"), "pairing": ip in _pairing}
