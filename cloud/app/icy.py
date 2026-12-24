# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Laufender Titel eines Internetradio-Senders aus dem Stream selbst (ICY-Metadaten, StreamTitle).

title(url) liefert sofort den zuletzt bekannten Titel. Dahinter hoert je Sender ein Thread den Stream mit und wirft den
Ton weg – nur, solange jemand fragt (KEEP Sekunden). Mitgehoert wird durchgehend statt alle paar Sekunden neu: viele
Sender (streamabc: sunshine live, 90s90s) schicken beim Verbinden erst ihren Namen und den Titel spaeter.
"""
import html
import re
import threading
import time
import urllib.request

UA = "RiffOS-Cloud/1.0"
KEEP = 60                      # so lange nach der letzten Frage weiter mithoeren
RETRY = 15                     # nach Abbruch neu verbinden
RETRY_NONE = 900               # Sender ohne ICY-Metadaten erst spaeter wieder versuchen
MAX_WATCH = 6                  # hoechstens so viele Sender gleichzeitig (192 kbit/s je Sender)
_lock = threading.Lock()
_w = {}                        # Adresse -> {want, t, run, next}
_RE = re.compile(rb"StreamTitle='(.*?)';", re.S)


def parse(meta, names=()):
    """StreamTitle aus einem Metadaten-Block; None = keiner enthalten, "" = Sender nennt gerade keinen Titel."""
    m = _RE.search(meta.rstrip(b"\0") + b";")
    if not m:
        return None
    try:
        t = m[1].decode("utf-8")
    except UnicodeDecodeError:
        t = m[1].decode("latin-1")
    t = " ".join(html.unescape(t).split()).strip(" -")
    if t.lower() in {str(n or "").strip().lower() for n in names} or t.lower().startswith(("http://", "https://")):
        return ""
    return t[:160]


def _read(r, n):
    while n > 0:
        b = r.read(min(n, 16384))
        if not b:
            raise EOFError
        n -= len(b)


def _listen(url, w):
    """Stream mitlesen, bis niemand mehr fragt. False = der Sender schickt keine Metadaten."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Icy-MetaData": "1",
        "Accept-Encoding": "gzip"})              # „identity“ (Vorgabe von urllib) lehnt streamabc mit 502 ab
    with urllib.request.urlopen(req, timeout=12) as r:
        try:
            step = int(r.headers.get("icy-metaint") or 0)
        except ValueError:
            step = 0
        if step <= 0:
            return False
        name = r.headers.get("icy-name") or ""
        while time.time() - w["want"] < KEEP:
            _read(r, step)
            n = (r.read(1) or b"\0")[0] * 16
            if n:
                t = parse(r.read(n), (name, r.headers.get("icy-description")))
                if t is not None:
                    w["t"] = t
    return True


def _run(url, w):
    wait = RETRY
    try:
        if not _listen(url, w):
            wait = RETRY_NONE
    except Exception:           # Sender weg, Zeitueberschreitung, kein HTTP – spaeter neu
        pass
    with _lock:
        w.update(t="", run=False, next=time.time() + wait if time.time() - w["want"] < KEEP else 0)


def title(url):
    """„Interpret - Titel“ des Senders oder "" (noch) unbekannt. Blockiert nie."""
    if not str(url or "").lower().startswith(("http://", "https://")):
        return ""
    now = time.time()
    with _lock:
        w = _w.setdefault(url, {"want": now, "t": "", "run": False, "next": 0})
        w["want"] = now
        if not w["run"] and now >= w["next"] and sum(x["run"] for x in _w.values()) < MAX_WATCH:
            w["run"] = True
            threading.Thread(target=_run, args=(url, w), daemon=True).start()
        for k in [k for k, x in _w.items() if not x["run"] and now - x["want"] > 3600]:
            del _w[k]
        return w["t"]
