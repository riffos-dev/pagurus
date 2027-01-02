# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""RiffSDR (Plugin, RIFFSDR=1): Kurzwelle und UKW/VHF/UHF hoeren ueber oeffentliche Empfaenger (KiwiSDR 0–30 MHz,
OpenWebRX je nach Empfaenger bis ueber 1 GHz) – fuer die TV-App RiffSDR.

Die Cloud ist der Empfangsteil: Sie sucht einen Empfaenger, stellt Frequenz und Betriebsart ein, wandelt den Ton in MP3
und reicht Wasserfall und S-Meter weiter. Die App spielt nur /riffsdr/<Schluessel>.mp3 ab.

- Empfaenger: Verzeichnis http://rx.linkfanel.net (Auszug von kiwisdr.com/public, stuendlich). Genommen werden nur
  Empfaenger, die Fremdprogramme zulassen (ext_api > 0) und noch einen Platz frei haben. „Automatisch“ waehlt nach
  Rauschabstand und Entfernung und nimmt bei Ausfall den naechsten.
- Dazu das Verzeichnis https://www.receiverbook.de (taeglich): OpenWebRX-Empfaenger und KiwiSDR, die bei linkfanel
  fehlen. Was sie empfangen, sagen sie selbst (/status.json bzw. /status), hoechstens woechentlich gefragt.
- OpenWebRX empfaengt immer nur einen Ausschnitt („Profil“), und den hoeren alle dort gemeinsam. Umgestellt wird er
  deshalb nur, wenn sonst niemand zuhoert. Reicht der Ausschnitt nicht, geht es beim naechsten Empfaenger weiter.
- UKW-Rundfunk: Stereo („bcfm“) und RDS, DRM wo der Empfaenger es kann (sagt er in seiner Liste „modes“).
- Protokoll wie kiwiclient (github.com/jks-prv/kiwiclient): je Hoerer zwei WebSockets /<ts>/SND und /<ts>/W/F.
- Stationsnamen: EiBi-Sendeplan (eibispace.de, frei verwendbar) und fuer DRM der Plan des DRM Reception Project
  (drmrx.org), taeglich geprueft.
- Aufnahme: derselbe Ton als MP3 in data/riffsdr/aufnahmen/, hoechstens REC_MAX Sekunden, auch wenn die App zu ist.
- Ein Platz beim Empfaenger ist belegt, solange jemand hoert – ohne Hoerer wird nach IDLE Sekunden getrennt.
Daten in data/riffsdr/ (Favoriten, zwischengespeicherte Listen).
"""
import array
import asyncio
import base64
import collections
import datetime as dt
import html
import json
import math
import os
import re
import secrets
import shutil
import struct
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from core import DATA, setting

try:                                           # nur mit dem Plugin im Image (requirements-riffsdr.txt)
    import lameenc
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    from websockets.sync.client import connect as ws_connect
    LIBS = True
except Exception:
    LIBS = False

ENABLED = os.environ.get("RIFFSDR", "0").strip().lower() not in ("0", "false", "no", "off", "aus")
router = APIRouter()
DIR = DATA / "riffsdr"
UA = "RiffOS-Cloud/1.0 (RiffSDR)"
LIST_URL = "http://rx.linkfanel.net/kiwisdr_com.js"
BOOK_URL = "https://www.receiverbook.de/map"
DRM_URL = "https://www.drmrx.org/schedules/drmschedulessw.php"      # DRM Reception Project, fuer Programme wie dieses gedacht
EIBI_URL = "http://www.eibispace.de/dx/sked-%s.csv"
PROXY = None                                   # Empfaenger immer direkt ansprechen

IDLE = 20                                      # s ohne Hoerer -> Empfaenger freigeben
MAX_RX = 6                                     # hoechstens so viele Empfaenger gleichzeitig
OUT_RATE, OUT_KBPS, OUT_KBPS_HI = 32000, 64, 128     # immer Stereo-Strom; 128 fuer UKW-Rundfunk und DRM
HIFI = ("wfm", "drm")
UKW = (87500.0, 108000.0)
REC_MAX = 90 * 60                               # s, dann endet eine Aufnahme von selbst
REC_FREE = 1 << 30                              # so viel Platz (Byte) muss auf dem Server frei bleiben
WF_BINS, WF_MAXZOOM = 1024, 14
FMAX = 32000.0                                 # Kurzwelle (KiwiSDR), darueber nur OpenWebRX
FTOP = 2400000.0
# Betriebsart -> (untere, obere Filtergrenze Hz, Versatz der Traegerfrequenz kHz)
MODES = {"am": (-4900, 4900, 0), "amn": (-2500, 2500, 0), "sam": (-4900, 4900, 0), "lsb": (-2700, -300, 0),
         "usb": (300, 2700, 0), "cw": (300, 700, -0.5), "nbfm": (-6000, 6000, 0), "wfm": (-75000, 75000, 0),
         "drm": (-5000, 5000, 0)}
# dasselbe fuer OpenWebRX: Name dort, Filtergrenzen, Versatz kHz
OW_MODES = {"am": ("am", -4000, 4000, 0), "amn": ("am", -2500, 2500, 0), "sam": ("sam", -4000, 4000, 0),
            "lsb": ("lsb", -3000, -300, 0), "usb": ("usb", 300, 3000, 0), "cw": ("cw", 700, 900, -0.8),
            "nbfm": ("nfm", -4000, 4000, 0), "wfm": ("wfm", -75000, 75000, 0),
            "drm": ("drm", -5000, 5000, 0)}
# waehlbare Bandbreiten in Hz (der Ton ist 12 kHz abgetastet, mehr als 10–12 kHz gibt es nur auf UKW); 0 = Standard
_AM = [3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000]
_SSB = [1200, 1500, 1800, 2100, 2400, 2700, 3000, 3600]
WIDTHS = {"am": _AM, "amn": _AM, "sam": _AM, "lsb": _SSB, "usb": _SSB, "cw": [100, 200, 300, 400, 600, 800],
          "nbfm": [5000, 6000, 8000, 10000, 12000], "wfm": [80000, 100000, 120000, 150000, 180000, 200000], "drm": []}
BANDS = [                                      # Name, von, bis (kHz), Startfrequenz, Betriebsart, Raster
    ["Langwelle", 148, 284, 198, "am", 9], ["Mittelwelle", 526, 1710, 1008, "am", 9],
    ["80 m Amateurfunk", 3500, 3800, 3700, "lsb", 0.5], ["75 m Rundfunk", 3900, 4000, 3955, "am", 5],
    ["60 m Rundfunk", 4750, 5060, 4885, "am", 5], ["49 m Rundfunk", 5900, 6200, 6070, "am", 5],
    ["40 m Amateurfunk", 7000, 7200, 7130, "lsb", 0.5], ["41 m Rundfunk", 7200, 7450, 7300, "am", 5],
    ["31 m Rundfunk", 9400, 9900, 9670, "am", 5], ["25 m Rundfunk", 11600, 12100, 11800, "am", 5],
    ["22 m Rundfunk", 13570, 13870, 13700, "am", 5], ["20 m Amateurfunk", 14000, 14350, 14200, "usb", 0.5],
    ["19 m Rundfunk", 15100, 15800, 15400, "am", 5], ["16 m Rundfunk", 17480, 17900, 17700, "am", 5],
    ["15 m Amateurfunk", 21000, 21450, 21250, "usb", 0.5], ["CB-Funk", 26965, 27405, 27205, "am", 10],
    ["10 m Amateurfunk", 28000, 29700, 28500, "usb", 0.5]]
BANDS_UKW = [["UKW-Rundfunk", 87500, 108000, 98000, "wfm", 100], ["Flugfunk", 118000, 137000, 121500, "am", 25],
             ["2 m Amateurfunk", 144000, 146000, 145500, "nbfm", 12.5], ["Seefunk", 156000, 162050, 156800, "nbfm", 25],
             ["70 cm Amateurfunk", 430000, 440000, 438800, "nbfm", 12.5], ["PMR-Funk", 446000, 446200, 446006.25, "nbfm", 12.5]]
DEFAULT_FAV = [{"n": "Channel 292", "f": 6070, "m": "am"}, {"n": "Shannon Volmet", "f": 5505, "m": "usb"},
               {"n": "DCF77 Zeitzeichen", "f": 77.5, "m": "cw"}, {"n": "80 m Funkrunden", "f": 3700, "m": "lsb"},
               {"n": "40 m Amateurfunk", "f": 7130, "m": "lsb"}, {"n": "20 m Amateurfunk", "f": 14200, "m": "usb"},
               {"n": "CB-Funk Kanal 20", "f": 27205, "m": "am"}]
_lock = threading.RLock()                     # Sitzungen, Favoriten: nie waehrend eines Netzzugriffs halten
_dlock, _mlock, _elock = threading.Lock(), threading.Lock(), threading.Lock()   # Verzeichnis laden, mischen, Sendeplan


def cuts(m, bw=0, ow=False):
    """Filtergrenzen (Hz) fuer eine Bandbreite: bei SSB bleibt die Kante am Traeger, sonst gleich viel nach beiden Seiten"""
    lo, hi = (OW_MODES[m][1:3] if ow else MODES[m][:2])
    if not bw:
        return lo, hi
    if m == "lsb":
        return hi - bw, hi
    if m == "usb":
        return lo, lo + bw
    c = (lo + hi) // 2
    return c - bw // 2, c + bw // 2


def band_name(f):
    return next((b[0] for b in BANDS + BANDS_UKW if b[1] <= f <= b[2]), "")


class Refused(Exception):
    """Empfaenger nimmt uns gerade nicht (voll, Passwort, Zeitlimit …)."""


class Busy(Refused):
    """Ausschnitt dort gerade von anderen belegt (steht in _now), der Empfaenger selbst ist in Ordnung."""


# ======================= IMA-ADPCM =======================
_STEP = (7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107,
         118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876,
         963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871,
         5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385,
         24623, 27086, 29794, 32767)


def _table():
    """[Stufe][Nibble] -> (Differenz, naechste Stufe)"""
    adj = (-1, -1, -1, -1, 2, 4, 6, 8)
    out = []
    for i, s in enumerate(_STEP):
        row = []
        for c in range(16):
            d = (s >> 3) + (s >> 2 if c & 1 else 0) + (s >> 1 if c & 2 else 0) + (s if c & 4 else 0)
            row.append((-d if c & 8 else d, max(0, min(len(_STEP) - 1, i + adj[c & 7]))))
        out.append(row)
    return out


_TAB = _table()


class Adpcm:
    def __init__(self):
        self.i = self.p = 0

    def decode(self, data):
        i, p, tab = self.i, self.p, _TAB
        out = array.array("h", bytes(len(data) * 4))
        k = 0
        for b in data:
            for c in (b & 15, b >> 4):
                d, i = tab[i][c]
                p += d
                if p > 32767:
                    p = 32767
                elif p < -32768:
                    p = -32768
                out[k] = p
                k += 1
        self.i, self.p = i, p
        return out


class SyncAdpcm(Adpcm):
    """Ton von OpenWebRX: nach je 1001 Bytes steht „SYNC“ mit dem Stand des Decoders (Einstieg mitten im Strom)."""

    def __init__(self):
        super().__init__()
        self.buf, self.left = b"", 0

    def decode(self, data):
        self.buf += data
        out = array.array("h")
        while self.buf:
            if self.left <= 0:
                k = self.buf.find(b"SYNC")
                if k < 0:
                    self.buf = self.buf[-3:]
                    break
                if len(self.buf) < k + 8:
                    self.buf = self.buf[k:]
                    break
                i, self.p = struct.unpack("<hh", self.buf[k + 4:k + 8])
                self.i = max(0, min(len(_STEP) - 1, i))
                self.buf, self.left = self.buf[k + 8:], 1001
            part, self.buf = self.buf[:self.left], self.buf[self.left:]
            self.left -= len(part)
            out.extend(super().decode(part))
        return out


class SyncStereo:
    """Stereo-Ton von OpenWebRX+: nach je 1001 Bytepaaren (links, rechts) steht „SYNC“ mit dem Stand beider Decoder."""

    def __init__(self):
        self.a, self.b, self.buf, self.left = Adpcm(), Adpcm(), b"", 0

    def decode(self, data):
        self.buf += data
        out = array.array("h")
        while len(self.buf) > 1:
            if self.left <= 0:
                k = self.buf.find(b"SYNC")
                if k < 0:
                    self.buf = self.buf[-3:]
                    break
                if len(self.buf) < k + 12:
                    self.buf = self.buf[k:]
                    break
                i, self.a.p, j, self.b.p = struct.unpack("<4h", self.buf[k + 4:k + 12])
                self.a.i, self.b.i = (max(0, min(len(_STEP) - 1, x)) for x in (i, j))
                self.buf, self.left = self.buf[k + 12:], 2002
            n = min(self.left, len(self.buf)) & ~1
            if not n:
                break
            part, self.buf = self.buf[:n], self.buf[n:]
            self.left -= n
            both = array.array("h", bytes(n * 4))
            both[0::2], both[1::2] = self.a.decode(part[0::2]), self.b.decode(part[1::2])
            out.extend(both)
        return out


# ======================= Empfaenger-Verzeichnis =======================
_dir = {"at": 0.0, "try": 0.0, "list": [], "force": 0.0}
_bad = {}                                      # Adresse -> gesperrt bis
_now = {}                                      # OpenWebRX-Adresse -> (Zeit, von, bis, Hoerer): zuletzt gesehener Ausschnitt
_caps = {}                                     # OpenWebRX-Adresse -> Betriebsarten dort (drm, bcfm = UKW-Stereo …)
_locked = {}                                   # OpenWebRX-Adresse -> seit wann bekannt: Betreiber laesst kein Umstellen zu
_rds = {}                                      # OpenWebRX-Adresse -> kam dort bei gutem Empfang RDS? (10 / -10 Punkte)
_ps = {}                                       # Adresse -> {Frequenz: Sendername aus RDS}


def _get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
        return r.read(12 << 20)


def _cached(name, url, max_age):
    """Datei aus data/riffsdr, wenn frisch genug – sonst laden; ohne Netz gilt die alte weiter."""
    DIR.mkdir(parents=True, exist_ok=True)
    f = DIR / name
    if f.exists() and time.time() - f.stat().st_mtime < max_age:
        return f.read_bytes()
    try:
        b = _get(url)
        t = f.with_suffix(".neu")
        t.write_bytes(b)
        t.replace(f)
        return b
    except Exception:
        if f.exists():
            return f.read_bytes()
        raise


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def home():
    loc = setting("location") or {}
    return _num(loc.get("lat"), 52.0) or 52.0, _num(loc.get("lon"), 9.5) or 9.5


def _dist(a, b):
    la, lo, lb, lp = map(math.radians, (*a, *b))
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((lp - lo) / 2) ** 2
    return 12742 * math.asin(min(1, math.sqrt(h)))


# ---------- Land und Kontinent aus den Koordinaten ----------
KONT = {"EU": "Europa", "NA": "Nordamerika", "SA": "Südamerika", "AS": "Asien", "AF": "Afrika", "OC": "Ozeanien", "AN": "Antarktis"}
_geo = {"l": None}
_ort = {}                # (Breite, Laenge) -> (Land, Name, Kontinent)


def _laender():
    """laender.json (Umrisse aus Natural Earth 1:50 Mio., gemeinfrei) -> [(Kuerzel, Name, Kontinent, [(Rahmen, Punkte)])]"""
    if _geo["l"] is None:
        out = []
        for k, (n, c, rings) in json.loads((Path(__file__).parent / "laender.json").read_text("utf-8")).items():
            rs = []
            for g in rings:
                xs, ys = g[::2], g[1::2]
                rs.append(((min(xs), min(ys), max(xs), max(ys)), list(zip(xs, ys))))
            out.append((k, n, c, rs))
        _geo["l"] = out
    return _geo["l"]


def _in(x, y, pts):
    ok, (px, py) = False, pts[-1]
    for qx, qy in pts:
        if (qy > y) != (py > y) and x < (px - qx) * (y - qy) / (py - qy) + qx:
            ok = not ok
        px, py = qx, qy
    return ok


def land(la, lo):
    """(Kuerzel, Name, Kontinent); auf See das naechste Land bis etwa 300 km, sonst ("", "", "")"""
    key = (round(la, 2), round(lo, 2))
    if key in _ort:
        return _ort[key]
    hit, best = None, 2.7
    for k, n, c, rs in _laender():
        for (x0, y0, x1, y1), pts in rs:
            if x0 <= lo <= x1 and y0 <= la <= y1 and _in(lo, la, pts):
                hit = (k, n, c)                                 # nicht abbrechen: Enklaven (San Marino) stehen teils spaeter
                best = 0
                if k in ("SM", "VA", "LS"):
                    break
        else:
            continue
        break
    if not hit:
        f = max(0.1, math.cos(math.radians(la)))
        for k, n, c, rs in _laender():
            for (x0, y0, x1, y1), pts in rs:
                if x0 - 9 <= lo <= x1 + 9 and y0 - 3 <= la <= y1 + 3:
                    d = min(math.hypot((x - lo) * f, y - la) for x, y in pts)
                    if d < best:
                        best, hit = d, (k, n, c)
    if hit:
        k, n, c = hit
        if k == "RU" and lo < 60 and lo > 0:
            c = "EU"
        elif k in ("FR", "NL", "NO", "PT", "ES") and c == "EU" and la < 26:     # Ueberseegebiete
            c = "AF" if lo > -30 else "NA" if la > 8 else "SA"
        elif k == "US" and lo < -154 and la < 30:                               # Hawaii
            c = "OC"
        hit = (k, n, c)
    if len(_ort) > 5000:
        _ort.clear()
    _ort[key] = hit or ("", "", "")
    return _ort[key]


def _addr(url):
    """Adresse zerlegen -> (host, port, tls, Pfad mit / am Ende) oder None"""
    u = urllib.parse.urlsplit(str(url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname or "@" in u.netloc:
        return None
    port = u.port or (8073 if u.hostname.endswith(".proxy.kiwisdr.com") else 443 if u.scheme == "https" else 80)
    return u.hostname, port, u.scheme == "https", u.path.rstrip("/") + "/"


def _plain(t, n):
    """Betreiber schreiben gern HTML, Flaggen und Pfeile in Namen: nur lesbaren Text behalten"""
    t = re.sub(r"<[^>]*>?", " ", html.unescape(str(t or "")))
    t = "".join(c if c.isascii() or unicodedata.category(c)[0] in "LMNP" or c == "°" else " " for c in t)
    return " ".join(t.split()).strip("|-–_*~ ")[:n].strip()


def _kiwi(x, here):
    """Angaben eines KiwiSDR (Verzeichnis oder dessen /status) -> Eintrag, None = nicht brauchbar"""
    a = _addr(x.get("url"))
    if not a or x.get("offline") == "yes" or x.get("status") not in ("active", "private", None):
        return None
    g = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", x.get("gps") or "")]
    lo, _, hi = str(x.get("bands") or "0-30000000").split(",")[0].partition("-")
    off = _num(x.get("freq_offset"))
    snr = [_num(v) for v in str(x.get("snr") or "0").split(",")]
    key = f"{a[0]}:{a[1]}"
    n, loc = _plain(x.get("name"), 90), _plain(x.get("loc"), 60)
    kurz = re.sub(r"^0\s*-\s*3[02]\s*MHz\s*(Kiwi\s*SDR|SDR)?[\s|,@:-]*", "", n, flags=re.I)   # steht bei fast allen davor
    n = kurz if len(kurz) > 3 else n
    return {"u": key, "host": a[0], "port": a[1], "tls": a[2], "ow": False,
            "n": n or key, "loc": "" if loc and loc in n else loc,
            "users": int(_num(x.get("users"))), "max": int(_num(x.get("users_max"))),
            "api": int(_num(x.get("ext_api"))), "snr": int(snr[-1]), "off": off,
            "lo": _num(lo) / 1000 + off, "hi": min(_num(hi, 3e7) / 1000, FMAX) + off,
            "ant": str(x.get("antenna") or "")[:100],
            "km": int(_dist(here, g[:2])) if len(g) >= 2 else 99999,
            "pos": g[:2] if len(g) >= 2 else None}


def parse_list(txt):
    """kiwisdr_com.js -> [{u, host, port, n, loc, users, max, api, snr, lo, hi, off, ant, km, pos}]"""
    a, b = txt.find("["), txt.rfind("]")
    here, out, seen = home(), [], set()
    for x in json.loads(re.sub(r",\s*([\]}])", r"\1", txt[a:b + 1])):
        try:
            r = _kiwi(x, here)
        except (ValueError, TypeError):
            continue
        if r and r["u"] not in seen:
            seen.add(r["u"])
            out.append(r)
    return out


# ---------- receiverbook.de: OpenWebRX und weitere KiwiSDR ----------
INFO_AGE, INFO_RETRY = 7 * 86400, 86400
_info = {"d": None, "busy": False, "todo": 0}            # d: Adresse -> {at, ok, …} (Auskunft des Empfaengers)


def parse_book(txt):
    """Kartenseite -> [{t: ow|kiwi, url, n, loc, pos}]"""
    m = re.search(r"var receivers\s*=\s*(\[.*?\]);\s*\n", txt, re.S)
    if not m:
        raise ValueError("receiverbook.de: Liste nicht gefunden")
    out = []
    for s in json.loads(m[1]):
        c = (s.get("location") or {}).get("coordinates") or []
        pos = [float(c[1]), float(c[0])] if len(c) >= 2 else None
        for r in s.get("receivers") or []:
            t = {"OpenWebRX": "ow", "KiwiSDR": "kiwi"}.get(r.get("type"))
            if t and _addr(r.get("url")):
                out.append({"t": t, "url": r["url"], "n": _plain(r.get("label"), 90), "pos": pos})
    return out


def _slug(n):
    return re.sub(r"\W", "", n.lower())[:25]


def extra(book, kiwis):
    """Aus receiverbook nur, was noch fehlt. Viele KiwiSDR stehen dort unter zweitem Namen: Name und Ort vergleichen."""
    us, ns = {r["u"] for r in kiwis}, {_slug(r["n"]) for r in kiwis}
    ps = {(round(r["pos"][0], 1), round(r["pos"][1], 1)) for r in kiwis if r["pos"]}
    out, seen = [], set()
    for b in book:
        host, port, tls, path = _addr(b["url"])
        key = ("ow:" if b["t"] == "ow" else "") + f"{host}:{port}" + (path.rstrip("/") if b["t"] == "ow" else "")
        if key in seen or key in us:
            continue
        if b["t"] == "kiwi" and (_slug(b["n"]) in ns or (b["pos"] and (round(b["pos"][0], 1), round(b["pos"][1], 1)) in ps)):
            continue
        seen.add(key)
        out.append({**b, "u": key, "host": host, "port": port, "tls": tls, "path": path})
    return out


def _ask(b):
    """Empfaenger fragen, was er kann (oeffentliche Auskunft, /status.json bzw. /status)."""
    base = f"{'https' if b['tls'] else 'http'}://{b['host']}:{b['port']}{b['path']}"
    now = int(time.time())
    try:
        if b["t"] == "kiwi":
            t = _get(base + "status", 7).decode("utf-8", "replace")
            x = dict(z.split("=", 1) for z in t.splitlines() if "=" in z)
            keep = ("status", "offline", "name", "users_max", "ext_api", "bands", "freq_offset", "gps", "loc", "antenna", "snr")
            return {"at": now, "ok": "users_max" in x, "x": {k: x[k][:120] for k in keep if k in x}}
        j = json.loads(_get(base + "status.json", 7))
        bands = []
        for s in j["sdrs"]:
            for p in s["profiles"]:
                c, w = _num(p.get("center_freq")) / 1000, _num(p.get("sample_rate")) / 2000
                if c > 0 and w > 0:
                    bands.append([f"{s['name']} {p['name']}", round(max(0, c - w), 3), round(c + w, 3), _plain(p["name"], 30) or _plain(s["name"], 30)])
        return {"at": now, "ok": bool(bands), "bands": bands[:80], "max": int(_num(j.get("max_clients"))),
                "loc": _plain((j.get("receiver") or {}).get("location"), 60)}
    except Exception:
        return {"at": now, "ok": False}


def _info_load():
    if _info["d"] is None:
        try:
            _info["d"] = json.loads((DIR / "auskunft.json").read_text("utf-8"))
        except (OSError, ValueError):
            _info["d"] = {}
    return _info["d"]


def _info_save():
    DIR.mkdir(parents=True, exist_ok=True)
    t = DIR / "auskunft.neu"
    t.write_text(json.dumps(_info["d"], ensure_ascii=False), "utf-8")
    t.replace(DIR / "auskunft.json")


def _info_run(items):
    """Fehlende Auskuenfte im Hintergrund holen, die naechsten Empfaenger zuerst."""
    try:
        def one(b):
            _info["d"][b["u"]] = {**_ask(b)}
            _info["todo"] -= 1
            if _info["todo"] % 40 == 0:
                _merge()
        with ThreadPoolExecutor(16) as ex:
            list(ex.map(one, items))
        _merge()
        _info_save()
    except Exception:
        pass
    finally:
        _info.update(busy=False, todo=0)


def _merge():
    """Gesamtliste aus Verzeichnis und Auskuenften bauen."""
    with _mlock:
        here, d, out = home(), _info_load(), list(_dir.get("kiwi") or [])
        for b in _dir.get("extra") or []:
            i = d.get(b["u"])
            if not i or not i.get("ok"):
                continue
            try:
                if b["t"] == "kiwi":
                    r = _kiwi({**i["x"], "url": b["url"], "users": 0}, here)
                    if r and r["max"]:
                        if not r["pos"] and b["pos"]:
                            r.update(pos=b["pos"], km=int(_dist(here, b["pos"])))
                        out.append(r)
                    continue
                out.append({"u": b["u"], "host": b["host"], "port": b["port"], "tls": b["tls"], "path": b["path"], "ow": True,
                            "n": b["n"] or b["host"], "loc": i.get("loc", ""), "users": 0, "max": i.get("max") or 1, "api": 1,
                            "snr": None, "off": 0.0, "lo": min(x[1] for x in i["bands"]), "hi": max(x[2] for x in i["bands"]),
                            "bands": i["bands"], "ant": "OpenWebRX", "pos": b["pos"],
                            "km": int(_dist(here, b["pos"])) if b["pos"] else 99999})
                b = max((x[2] - x[1] for x in i["bands"] if x[2] > UKW[0] and x[1] < UKW[1]), default=0)
                out[-1]["ukw"] = round(ukw_range(out[-1]) * (0.4 + 0.6 * min(1, b / 10000)), 2)      # breite Ausschnitte: seltener umstellen
            except (ValueError, TypeError, KeyError):
                continue
        _dir["list"] = out


def _load_dir(now, force):
    _dir["try"] = now
    try:
        _dir["kiwi"] = parse_list(_cached("empfaenger.js", LIST_URL, 0 if force else 3500).decode("utf-8", "replace"))
        _dir["at"] = now
    except Exception as e:
        if not _dir["list"]:
            raise RuntimeError(f"Empfängerliste nicht erreichbar: {e}")
    try:
        book = parse_book(_cached("receiverbook.html", BOOK_URL, 0 if force else 86000).decode("utf-8", "replace"))
        _dir["extra"] = extra(book, _dir.get("kiwi") or [])
    except Exception:                                    # dann eben nur das erste Verzeichnis
        pass
    d, items = _info_load(), _dir.get("extra") or []
    _merge()
    alt = [b for b in items if b["u"] not in d or now - d[b["u"]]["at"] >
           (INFO_AGE if d[b["u"]].get("ok") else 3600 if force else INFO_RETRY)]
    if alt and not _info["busy"]:
        here = home()
        alt.sort(key=lambda b: _dist(here, b["pos"]) if b["pos"] else 99999)
        _info.update(busy=True, todo=len(alt))
        threading.Thread(target=_info_run, args=(alt,), daemon=True).start()


def receivers(force=False):
    with _dlock:
        now = time.time()
        if force and now - _dir["force"] > 60:
            _dir["force"] = now
            _load_dir(now, True)
        elif now - _dir["at"] > 3600 and now - _dir["try"] > 60:
            _load_dir(now, False)
        return _dir["list"]


def band_of(r, f):
    """Ausschnitt (Profil) eines OpenWebRX-Empfaengers, in dem f liegt: [Name, von, bis, kurz]"""
    hit = [b for b in r.get("bands") or [] if b[1] <= f <= b[2]]
    return min(hit, key=lambda b: abs((b[1] + b[2]) / 2 - f), default=None)


def ukw_range(r, f=None):
    """Zusammenhaengender UKW-Bereich um f ueber alle Ausschnitte (von, bis) – ohne f: wie viel vom Band insgesamt (0–1)"""
    lst, out = sorted([max(b[1], UKW[0]), min(b[2], UKW[1])] for b in r.get("bands") or [] if b[2] > UKW[0] and b[1] < UKW[1]), []
    for a, e in lst:
        if out and a <= out[-1][1] + 100:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([a, e])
    if f is None:
        return sum(e - a for a, e in out) / (UKW[1] - UKW[0])
    return next(((a, e) for a, e in out if a <= f <= e), None)


def elsewhere(r, f):
    """Dort laeuft ein Ausschnitt ohne f, den andere hoeren (vor kurzem gesehen) oder der fest eingestellt ist?"""
    now, (t, lo, hi, n) = time.time(), _now.get(r["u"], (0, 0, 0, 0))
    fest = now - _locked.get(r["u"], 0) < 86400
    return bool(t) and (fest or (now - t < 180 and n > 1)) and not lo <= f <= hi


def on_air(r, f):
    """f liegt in dem Ausschnitt, den der Empfaenger vor kurzem eingestellt hatte: kein Umstellen noetig"""
    t, lo, hi, _ = _now.get(r["u"], (0, 0, 0, 0))
    return time.time() - t < 180 and lo <= f <= hi


def probe(r):
    """OpenWebRX kurz fragen, welcher Ausschnitt gerade laeuft und wie viele hoeren (wir selbst zaehlen mit) -> _now"""
    try:
        with ws_connect(f"{'wss' if r['tls'] else 'ws'}://{r['host']}:{r['port']}{r['path']}ws/", open_timeout=4, close_timeout=1, ping_interval=None,
                        compression=None, max_size=1 << 22, user_agent_header=UA, proxy=PROXY) as ws:
            ws.send("SERVER DE CLIENT client=riffsdr type=receiver")
            cfg, n, end = {}, None, time.time() + 4
            while time.time() < end:
                b = ws.recv(timeout=3)
                j = json.loads(b) if isinstance(b, str) and b.startswith("{") else {}
                if j.get("type") == "backoff":
                    break
                if j.get("type") == "modes":
                    _caps[r["u"]] = {str(x.get("modulation")) for x in j.get("value") or [] if isinstance(x, dict)}
                elif j.get("type") == "clients":
                    n = int(_num(j.get("value")))
                elif j.get("type") == "config" and isinstance(j.get("value"), dict):
                    cfg.update(j["value"])
                if n is not None and cfg.get("center_freq") and cfg.get("samp_rate"):
                    c, w = cfg["center_freq"] / 1000, cfg["samp_rate"] / 2000
                    _now[r["u"]] = (time.time(), c - w, c + w, n)
                    return
    except Exception:
        pass
    _bad[r["u"]] = time.time() + 600


def inside(r, f):
    """Liegt f in einem Ausschnitt und nicht gerade an dessen Rand? Dort ist der Empfang taub."""
    edge = 100 if UKW[0] <= f <= UKW[1] else 12 if f > FMAX else 5
    return any(b[1] + min(edge, (b[2] - b[1]) / 20) <= f <= b[2] - min(edge, (b[2] - b[1]) / 20) for b in r.get("bands") or [])


def usable(r, f):
    return r["api"] > 0 and r["lo"] <= f <= r["hi"] and r["users"] < r["max"] and (not r["ow"] or inside(r, f))


def score(r, far=False):
    """Guete fuer die Reihenfolge: Rauschabstand (OpenWebRX nennt keinen: mittlerer Wert) und Entfernung"""
    return (15 if r["snr"] is None else r["snr"]) - (0 if far else r["km"] / (60 if r["lo"] < FMAX else 15))


def _wo(r):
    """(Land, Name, Kontinent) eines Empfaengers"""
    return land(*r["pos"]) if r.get("pos") else ("", "", "")


def in_region(r, wo):
    """wo: Land („US“) oder Kontinent („k:NA“)"""
    return _wo(r)[2] == wo[2:] if wo.startswith("k:") else _wo(r)[0] == wo


def region_name(wo):
    if wo.startswith("k:"):
        return KONT.get(wo[2:], wo[2:])
    return next((n for k, n, _, _ in _laender() if k == wo), wo)


def mw_raster(r):
    """Kanalraster auf Mittelwelle: in Amerika (ITU-Region 2) 10 kHz, sonst 9"""
    k, _, c = _wo(r)
    return 10 if c in ("NA", "SA") or k == "US" else 9


def fits(r, f, m=""):
    """Kann r jetzt die Frequenz f in Betriebsart m? (frei, im Bereich, kein anderer Ausschnitt belegt)"""
    return usable(r, f) and not (r["ow"] and elsewhere(r, f)) and not (m == "drm" and (not r["ow"] or "drm" not in _caps.get(r["u"], ("drm",)))) \
        and not (m == "wfm" and not r["ow"])


def listing(f, wo="", m=""):
    """Alle Empfaenger, die f koennen, beste zuerst: Reihenfolge der Liste in der App und fuer ⏮ ⏭"""
    lst = [r for r in receivers() if fits(r, f, m) and (not wo or in_region(r, wo))]
    return sorted(lst, key=lambda r: score(r, bool(wo)), reverse=True)


def candidates(f, wo="", drm=False):
    """Beste Empfaenger fuer „Automatisch“: guter Rauschabstand, nicht zu weit weg, Platz frei. Auf Kurzwelle nur
    KiwiSDR (immer frei abstimmbar), darueber OpenWebRX.
    Mit wo nur aus diesem Land oder Kontinent, gleich wie weit: lieber einen OpenWebRX oder einen, der gerade nicht
    wollte, als einen anderswo."""
    now, ow = time.time(), drm or f > FMAX              # DRM gibt es nur an OpenWebRX
    lst = [r for r in receivers() if fits(r, f, "drm" if drm else "")]

    def rate(r, far):                                   # UKW: lieber einen, der viel vom Band kann (weniger Wechsel)
        return score(r, far) + (15 if r["ow"] and on_air(r, f) else 0) + (30 * r.get("ukw", 0) + 10 * ("bcfm" in _caps.get(r["u"], ())) + _rds.get(r["u"], 0) if UKW[0] <= f <= UKW[1] else 0)
    if wo:
        lst = [r for r in lst if in_region(r, wo)]
        return sorted(lst, key=lambda r: (max(0, _bad.get(r["u"], 0) - now), r["ow"] != ow, -rate(r, True)))
    lst = [r for r in lst if r["ow"] == ow and r["km"] < 2500 and _bad.get(r["u"], 0) < now]
    return sorted(lst, key=lambda r: rate(r, False), reverse=True)


# ======================= Stationsnamen (EiBi) =======================
_eibi = {"at": 0.0, "season": "", "rows": [], "f": []}
_WD = {"Mo": 1, "Tu": 2, "We": 3, "Th": 4, "Fr": 5, "Sa": 6, "Su": 7}
_MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LANG = {"D": "Deutsch", "E": "Englisch", "F": "Französisch", "S": "Spanisch", "R": "Russisch", "M": "Chinesisch",
         "A": "Arabisch", "I": "Italienisch", "P": "Portugiesisch", "TU": "Türkisch", "PO": "Polnisch", "J": "Japanisch",
         "K": "Koreanisch", "RO": "Rumänisch", "NL": "Niederländisch", "GR": "Griechisch", "HI": "Hindi",
         "PS": "Paschtu", "FS": "Persisch", "UK": "Ukrainisch", "TB": "Tibetisch", "VN": "Vietnamesisch",
         "NO": "Norwegisch", "DR": "Dari", "UI": "Uigurisch", "CA": "Kantonesisch", "AM": "Amoy", "MO": "Mongolisch",
         "HA": "Hausa", "T": "Thai", "KZ": "Kasachisch", "BR": "Birmanisch", "HK": "Hakka", "UR": "Urdu", "IN":
         "Indonesisch", "AH": "Amharisch", "OO": "Oromo", "KH": "Khmer", "FI": "Finnisch", "BE": "Bengalisch", "SO":
         "Somali", "TIG": "Tigrinya", "SWA": "Suaheli", "TAM": "Tamil", "NE": "Nepali", "LAO": "Laotisch", "Q":
         "Quechua", "TAG": "Tagalog", "EO": "Esperanto", "BU": "Bulgarisch", "AR": "Armenisch", "CR": "Kreolisch",
         "HR": "Kroatisch", "KG": "Kirgisisch", "SR": "Serbisch", "SUD": "Arabisch (Sudan)", "HU": "Ungarisch", "ML":
         "Malaiisch", "AZ": "Aserbaidschanisch",
         "-CW": "Morse", "-TS": "Zeitzeichen", "-TY": "Fernschreiben/digital", "-HF": "HFDL-Daten", "-MX": "Musik",
         "-EC": "nur Träger"}


def season(d):
    """EiBi-Saison: Sommer A / Winter B, Wechsel am letzten Sonntag im Maerz bzw. Oktober."""
    def last_su(m):
        x = dt.date(d.year, m, 31)
        return x - dt.timedelta(days=(x.weekday() + 1) % 7)
    if d < last_su(3):
        return f"b{(d.year - 1) % 100:02d}"
    return f"a{d.year % 100:02d}" if d < last_su(10) else f"b{d.year % 100:02d}"


def day_ok(s, d):
    """Sendetage aus dem EiBi-Plan (UTC-Datum d); unregelmaessige Eintraege zaehlen nicht."""
    s = s.strip()
    if not s or s in ("LSB", "USB", "test", "tent"):
        return True
    wd = d.isoweekday()
    m = re.fullmatch(r"(\d{1,2})([A-Z][a-z]{2})", s)
    if m and m[2] in _MON:
        return d.day == int(m[1]) and d.month == _MON.index(m[2]) + 1
    if re.fullmatch(r"[1-7]+", s):
        return str(wd) in s
    m = re.fullmatch(r"([1-5])\.([A-Z][a-z])", s)
    if m and m[2] in _WD:
        return wd == _WD[m[2]] and (d.day - 1) // 7 + 1 == int(m[1])
    m = re.fullmatch(r"([A-Z][a-z])-([A-Z][a-z])", s)
    if m and m[1] in _WD and m[2] in _WD:
        a, b = _WD[m[1]], _WD[m[2]]
        return a <= wd <= b if a <= b else wd >= a or wd <= b
    p = re.findall(r"[A-Z][a-z]", s)
    if p and "".join(p) == s.replace(",", "") and all(x in _WD for x in p):
        return wd in [_WD[x] for x in p]
    return False


def _in_dates(a, b, d):
    try:
        x, y, n = (int(a[2:4]), int(a[:2])), (int(b[2:4]), int(b[:2])), (d.month, d.day)
    except (ValueError, IndexError):
        return True
    return x <= n <= y if x <= y else n >= x or n <= y


def parse_eibi(b):
    rows = []
    for line in b.decode("latin-1").splitlines()[1:]:
        c = line.split(";")
        if len(c) < 11 or c[8].strip().endswith("8"):
            continue
        m = re.fullmatch(r"(\d{4})-(\d{4})", c[1].strip())
        try:
            if m:
                rows.append((float(c[0]), int(m[1]), int(m[2]), c[2], c[3], c[4].strip(), c[5].strip(), c[6].strip(),
                             c[8].strip(), c[9].strip(), c[10].strip()))
        except ValueError:
            continue
    return sorted(rows, key=lambda r: r[0])


def eibi():
    with _elock:
        now = time.time()
        s = season(dt.datetime.now(dt.timezone.utc).date())
        if now - _eibi["at"] > 86400 or s != _eibi["season"]:
            _eibi.update(at=now - 85800, season=s)               # bei Fehler in 10 min wieder
            try:
                rows = parse_eibi(_cached(f"eibi-{s}.csv", EIBI_URL % s, 86400))
                _eibi.update(rows=rows, f=[r[0] for r in rows], at=now)
            except Exception:
                pass
        return _eibi


_drm = {"at": 0.0, "rows": []}
_DLANG = {"English": "Englisch", "German": "Deutsch", "French": "Französisch", "Spanish": "Spanisch", "Russian": "Russisch", "Chinese": "Chinesisch",
          "Italian": "Italienisch", "Romanian": "Rumänisch", "Korean": "Koreanisch", "Arabic": "Arabisch", "Dutch": "Niederländisch", "Various": "verschiedene"}


def parse_drm(b):
    """Sendeplan im Format von Dream (DRMSchedule.ini) -> [(kHz, von, bis, Tage ab Sonntag „1111111“, Name, Sprache, Land, Rang)]"""
    out = []
    for c in re.split(r"\r?\n\s*\n", b.decode("utf-8", "replace")):
        d = dict(z.split("=", 1) for z in c.splitlines() if "=" in z)
        m = re.fullmatch(r"(\d{4})-(\d{4})", d.get("StartStopTimeUTC", "").strip())
        f = _num(d.get("Frequency"))
        if m and 100 < f <= FMAX:
            z = d.get("Target", "").lower()
            out.append((f, int(m[1]), int(m[2]), d.get("Days[SMTWTFS]", "1111111").strip(), _plain(d.get("Programme"), 40),
                        _plain(d.get("Language"), 20), _plain(d.get("Country"), 20), 3 if "europe" in z else 2 if "various" in z else 0))
    return out


def drm_rows():
    with _elock:
        now = time.time()
        if now - _drm["at"] > 86400:
            _drm["at"] = now - 85800                             # bei Fehler in 10 min wieder
            try:
                _drm.update(rows=parse_drm(_cached("drm.ini", DRM_URL, 86400)), at=now)
            except Exception:
                pass
        return _drm["rows"]


def _rank(r):
    if r[4] in ("D", "AUT", "SUI"):
        return 4
    if r[7].endswith("Eu") or r[7] in ("D", "SEE", "Cau"):
        return 3
    if r[7] in ("Glo", "") or r[4] in ("G", "F", "I", "E", "POL", "HOL", "BEL", "DNK", "S", "NOR", "FIN", "ROU", "IRL"):
        return 2
    return 0 if r[7] in ("FE", "CHN", "SEA", "Oc", "WOc", "AUS", "KRE", "NIn", "INS", "PHL", "J") else 1


def stations(lo, hi, t=None):
    """Was laut Sendeplan jetzt zwischen lo und hi (kHz) sendet: je Frequenz der hier wahrscheinlichste Eintrag."""
    import bisect
    e = eibi()
    t = t or dt.datetime.now(dt.timezone.utc)
    hm, best = t.hour * 100 + t.minute, {}
    for r in e["rows"][bisect.bisect_left(e["f"], lo):bisect.bisect_right(e["f"], hi)]:
        a, b = r[1], r[2]
        day = t.date()
        if a < b:
            if not a <= hm < b:
                continue
        elif hm < b:
            day -= dt.timedelta(days=1)                          # Sendung hat vor Mitternacht begonnen
        elif hm < a:
            continue
        if not day_ok(r[3], day) or (r[8].endswith("6") and not _in_dates(r[9], r[10], day)):
            continue
        k = _rank(r)
        if r[0] not in best or k > best[r[0]][0]:
            best[r[0]] = (k, r)
    drm = {}
    for f, a, b, days, n, lang, c, k in drm_rows():
        d = t.date() - dt.timedelta(days=1 if b < a and hm < b else 0)
        on = a <= hm < b if a < b else hm >= a or hm < b
        if lo <= f <= hi and on and days[d.isoweekday() % 7:][:1] == "1" and (f not in best or k >= best[f][0]):
            drm[f] = {"f": f, "n": n, "l": " · ".join(x for x in (_DLANG.get(lang, lang), "DRM") if x), "c": c, "k": k, "m": "drm"}
            best.pop(f, None)
    out = list(drm.values())
    for f, (k, r) in sorted(best.items()):
        lang = ", ".join(_LANG.get(x, x) for x in r[6].split(",") if x)
        out.append({"f": f, "n": r[5], "l": lang, "c": r[4], "k": k})
    return sorted(out, key=lambda x: x["f"])


# ======================= Ton: Sprachdaten -> MP3 =======================
class Audio:
    """Fortlaufender MP3-Strom. Kommt vom Empfaenger nichts (Verbindungsaufbau, Wechsel), laeuft Stille weiter, damit
    der Player nicht abbricht."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.rate = self.kbps = 0
        self.hifi = False                               # UKW-Rundfunk, DRM: mehr Bitrate
        self.enc = None
        self.ring = collections.deque(maxlen=60)        # (Nr., Daten)
        self.n = 0
        self.last = time.monotonic()
        self.live = False                               # kommt gerade Ton vom Empfaenger?

    def _encoder(self, rate):
        kbps = OUT_KBPS_HI if self.hifi else OUT_KBPS
        if (rate, kbps) != (self.rate, self.kbps) or not self.enc:
            self.rate, self.kbps = rate, kbps
            e = lameenc.Encoder()
            e.set_bit_rate(kbps)
            e.set_in_sample_rate(rate)
            e.set_out_sample_rate(OUT_RATE)
            e.set_channels(2)
            e.set_quality(5)
            try:
                e.silence()
            except AttributeError:
                pass
            self.enc = e

    def feed(self, pcm, rate, silence=False, stereo=False):
        """pcm: 16 Bit, mono oder (stereo) links und rechts abwechselnd"""
        if not stereo:
            m = array.array("h", pcm)
            both = array.array("h", bytes(4 * len(m)))
            both[0::2] = both[1::2] = m
            pcm = both.tobytes()
        with self.cond:
            self._encoder(rate)
            b = bytes(self.enc.encode(pcm))
            self.last = time.monotonic()
            self.live = not silence
            if b:
                self.n += 1
                self.ring.append((self.n, b))
                self.cond.notify_all()

    def tick(self):
        """Luecke fuellen (regelmaessig aufrufen)."""
        gap = time.monotonic() - self.last
        if gap > (0.2 if not self.live else 0.8):
            rate = self.rate or 12000
            self.feed(bytes(2 * int(rate * min(gap, 1.5))), rate, True)

    def read(self, after, timeout=2.0):
        with self.cond:
            if self.n <= after:
                self.cond.wait(timeout)
            got = [b for i, b in self.ring if i > after]
            return self.n, b"".join(got)


# ======================= Aufnahme =======================
_rec = {}                                               # Dateiname -> laufende Aufnahme


def rec_dir():
    return DIR / "aufnahmen"


class Recording:
    """Schreibt den Ton eines Hoerers mit, so wie er ihn hoert (auch ueber einen Empfaengerwechsel hinweg)."""

    def __init__(self, x, name=""):
        d = rec_dir()
        d.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(d).free < REC_FREE + REC_MAX * OUT_KBPS_HI * 125:
            raise ValueError("Auf dem Server ist zu wenig Platz für eine Aufnahme")
        self.x, self.at, self.t0, self.end = x, time.time(), time.monotonic(), threading.Event()
        name = " ".join(str(name or "").split())[:60]
        t = unicodedata.normalize("NFKD", name.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})))
        t = re.sub(r"[^A-Za-z0-9]+", "-", t.encode("ascii", "ignore").decode()).strip("-")[:40]
        base = f"{dt.datetime.now():%Y-%m-%d_%H-%M-%S}_{_dur(x.f)}kHz_{x.m.upper()}" + (f"_{t}" if t else "")
        with _lock:
            n, self.file = 1, base + ".mp3"
            while self.file in _rec or (d / self.file).exists():
                n += 1
                self.file = f"{base}_{n}.mp3"
            self.out = open(d / self.file, "xb")
            _rec[self.file] = self
        self.info = {"n": name, "f": x.f, "m": x.m, "rx": (x.rx or {}).get("n", ""), "at": int(self.at), "log": []}
        self.nlock = threading.Lock()
        self._note()
        for fn in (self._run, self._watch):
            threading.Thread(target=fn, daemon=True).start()

    def _note(self):
        try:
            with self.nlock:
                p = (rec_dir() / self.file).with_suffix(".json")
                t = p.with_suffix(".neu")
                t.write_text(json.dumps(self.info, ensure_ascii=False), "utf-8")
                t.replace(p)
        except OSError:
            pass

    def _watch(self):
        """Log zur Aufnahme: ab welcher Sekunde welcher Sender ueber welchen Empfaenger lief (nur, was mindestens 3 s stand)"""
        x, log, seen, since, hint = self.x, self.info["log"], None, 0, self.info["n"]
        while not self.end.is_set() and len(log) < 300:
            rx = x.rx or {}
            now = (x.f, x.m, rx.get("u"))
            if now != seen:
                seen, since = now, self.sec()
            elif x.state == "hoert" and rx and self.sec() - since >= (3 if log else 1):
                f, m, u = now
                last = log[-1] if log else {}
                if (last.get("f"), last.get("m"), last.get("u")) != now:
                    log.append({"t": since if log else 0, "f": f, "m": m, "u": u, "rx": rx["n"][:60], "land": _wo(rx)[1],
                                "n": self._name(f, m) or (hint if not log else "")})
                    self._note()
                elif not last["n"] or (x.rds.get("ps") and not last.get("rds")):
                    n = _plain(x.rds.get("ps"), 30)             # RDS kommt erst nach ein paar Sekunden
                    if n:
                        last.update(n=n, rds=True)
                        self._note()
            self.end.wait(1)

    def _name(self, f, m):
        x = self.x
        if x.rds.get("ps"):
            return _plain(x.rds["ps"], 30)
        try:
            if f > FMAX:
                return next((y["n"] for y in x.marks if y["n"] and abs(y["f"] - f) < (60 if m == "wfm" else 3)), "")
            d = 1.5 if m in ("am", "amn", "sam", "drm") else 0.6
            return max((y for y in stations(f - d, f + d) if y["n"]), key=lambda y: y["k"] * 10 - abs(y["f"] - f), default={"n": ""})["n"][:60]
        except Exception:
            return ""

    def sec(self):
        return int(time.monotonic() - self.t0)

    def _run(self):
        x, n, look = self.x, self.x.audio.n, 0.0
        try:
            with self.out as o:
                while not self.end.is_set() and not x.closed and time.monotonic() - self.t0 < REC_MAX:
                    n, b = x.audio.read(n, 1.0)
                    o.write(b)
                    if time.monotonic() - look > 20:
                        look = time.monotonic()
                        o.flush()
                        self.info["sec"] = self.sec()
                        self._note()
                        if shutil.disk_usage(rec_dir()).free < REC_FREE:
                            break
        except OSError:                                         # Platte voll o. ae.: was da ist, bleibt
            pass
        finally:
            self.end.set()
            self.info["sec"] = self.sec()
            self._note()
            with _lock:
                _rec.pop(self.file, None)
                if x.rec is self:
                    x.rec = None
                    x.want = time.time()

    def stop(self):
        self.end.set()


def rec_list():
    out = []
    for p in rec_dir().glob("*.mp3") if rec_dir().is_dir() else ():
        try:
            size = p.stat().st_size
            try:
                i = json.loads(p.with_suffix(".json").read_text("utf-8"))
            except (OSError, ValueError):
                i = {}
            r = _rec.get(p.name)
            log = [{k: e.get(k) for k in ("t", "f", "m", "n", "rx", "land")} for e in i.get("log") or [] if isinstance(e, dict)]
            a = log[0] if log else {}
            out.append({"file": p.name, "n": str(i.get("n") or a.get("n") or ""), "f": _num(i.get("f")), "m": str(i.get("m") or ""),
                        "rx": str(a.get("rx") or i.get("rx") or ""), "land": str(a.get("land") or ""), "band": band_name(_num(i.get("f"))), "log": log, "at": int(_num(i.get("at")) or p.stat().st_mtime), "size": size,
                        "sec": r.sec() if r else int(_num(i.get("sec"))) or size // (OUT_KBPS * 125), "run": bool(r)})
        except OSError:                                         # gerade geloescht
            continue
    return sorted(out, key=lambda e: (e["at"], e["file"]), reverse=True)


def rec_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{5,160}\.mp3", name) or not (p := rec_dir() / name).is_file():
        raise HTTPException(404, "Diese Aufnahme gibt es nicht mehr")
    return p


# ======================= Empfang =======================
def _dur(f):
    return f"{f:.2f}".rstrip("0").rstrip(".")


class Rx:
    """Ein Hoerer (= eine App am Fernseher oder Handy): haelt Empfaenger, Ton und Wasserfall."""

    def __init__(self, key):
        self.key = key
        self.f, self.m, self.h = 6070.0, "am", ""
        self.wo = ""                                    # Automatik nur in diesem Land („US“) oder Kontinent („k:NA“)
        self.z, self.cf = 8, 6070.0
        self.audio = Audio()
        self.rows = collections.deque(maxlen=80)
        self.wn = 0
        self.rssi = None
        self.state, self.err = "start", ""
        self.rx = None                                  # Eintrag aus dem Verzeichnis
        self.no_wf = 0                                  # Automatik: so oft wegen fehlendem Wasserfall gewechselt
        self.wf_ok = None                               # None = noch offen, False = Empfaenger ohne freien Wasserfall
        self.jump = 0                                   # so oft hat der Empfaenger Frequenz/Betriebsart vorgegeben
        self.note = ""
        self.sq, self.sq_open, self.over = True, True, None   # Rauschsperre (FM bei OpenWebRX), Pegel ueber Rauschen in dB
        self.sig = 0.0
        self.rds, self.rds_t, self.ps_t = {}, 0.0, 0.0  # Sendername, Text (RDS bzw. DRM); gilt erst ab rds_t
        self.stereo = False                             # kommen links und rechts verschieden an?
        self.marks = []                                 # Lesezeichen des Empfaengers: Stationsnamen
        self.listeners = 0
        self.rec = None                                 # laufende Aufnahme: haelt den Empfang auch ohne Hoerer
        self.want = time.time()
        self.closed = False
        self.snd = self.wfs = None
        self.kick = threading.Event()                   # neuer Empfaenger gewuenscht bzw. erneut versuchen
        self.bw = {}                                    # Betriebsart -> gewaehlte Bandbreite in Hz, 0 = Standard
        self.way, self.tried, self.gone = 0, set(), {}  # ⏮ ⏭: Richtung und schon versuchte; gerade verlassene Empfaenger
        self.started = False                            # verbunden wird erst mit dem ersten tune()

    # --- von aussen ---
    def tune(self, f, m, h=None, z=None, cf=None, sq=None, wo=None, bw=None):
        if h and h != self.h and time.time() - self.gone.get(h, 0) < 4:
            h = None                                    # die App weiss noch nicht, dass wir dort schon weitergeschaltet haben
        switch = h is not None and h != self.h
        if wo is not None and wo != self.wo:
            self.wo = wo
            switch = switch or not (self.h if h is None else h)
        retune, wide = (f, m) != (self.f, self.m), False
        if switch:
            self.way = 0
        if bw is not None and bw != self.bw.get(m, 0):
            self.bw[m] = bw
            wide = True
        if sq is not None:
            self.sq = sq
        r = self.rx
        self.f, self.m = f, m
        if retune or switch:
            self.note = ""
            self.rds, self.rds_t, self.ps_t, self.stereo = {}, time.time() + 0.7, 0.0, False
        if h is not None:
            self.h = h
        if r and not switch and ((r["ow"] and not r["lo"] <= f <= r["hi"] and not band_of(r, f)) or (m == "drm" and not r["ow"])):
            switch = True                               # kann dieser Empfaenger nicht: die Automatik sucht einen anderen
            if self.h:
                self._auto("Anderer Empfänger, der vorige kann das nicht")
        view = (self.z, self.cf)
        if z is not None:
            self.z = z
        self.cf = cf if cf is not None else self.cf
        self.want = time.time()
        if not self.started:
            self.started = True
            for fn in (self._run, self._ticker):
                threading.Thread(target=fn, daemon=True).start()
            return
        if r and not r["ow"] and not r["lo"] <= f <= r["hi"]:
            switch = True                               # OpenWebRX wechselt seinen Ausschnitt ohne neue Verbindung
        if switch or self.state == "fehler":
            self.kick.set()
            self._drop()
        else:
            if retune or wide:
                self._cmd(self.snd, self._ow_mod() if r and r["ow"] else self._mod())
            if view != (self.z, self.cf):
                self._cmd(self.wfs, self._zoom())

    def _auto(self, note):
        """Vom fest gewaehlten Empfaenger auf Automatik umstellen; die App uebernimmt h mit dem naechsten „jump“."""
        self._goto("", note)

    def _goto(self, h, note=""):
        if self.h:
            self.gone[self.h] = time.time()
        self.h, self.note = h, note
        self.jump += 1

    def _following(self, u, n=1):
        """Die naechsten n ab u in Richtung self.way, die diese Frequenz koennen; gestoerte nur, wenn sonst keiner da ist"""
        lst, now = listing(self.f, self.wo, self.m), time.time()
        i = next((k for k, r in enumerate(lst) if r["u"] == u), -1 if self.way > 0 else 0)
        lst = [lst[(i + k * self.way) % len(lst)] for k in range(1, len(lst) + 1)]
        lst = [r for r in lst if r["u"] not in self.tried and r["u"] != u]
        return ([r for r in lst if _bad.get(r["u"], 0) < now] or lst)[:n]

    def _ahead(self, r):
        """⏮ ⏭: bei OpenWebRX erst bei r und den drei danach gleichzeitig nachsehen, dann den ersten nehmen, der passt"""
        lst = [r] + self._following(r["u"], 3)
        ths = {x["u"]: threading.Thread(target=probe, args=(x,), daemon=True) for x in lst if x["ow"] and time.time() - _now.get(x["u"], (0,))[0] > 180}
        if r["u"] not in ths:
            return r
        for t in ths.values():
            t.start()
        end = time.time() + 5
        while time.time() < end and not self.kick.is_set() and not self.closed:
            for x in lst:
                if x["u"] in ths and ths[x["u"]].is_alive():
                    break
                if _bad.get(x["u"], 0) < time.time() and fits(x, self.f, self.m):
                    return x
                self.tried.add(x["u"])
            else:
                break
            time.sleep(0.05)
        return r

    def step(self, d):
        """⏮ ⏭: voriger oder naechster Empfaenger der Liste. Frequenz und Betriebsart bleiben: wer sie gerade nicht
        liefern kann, wird in _run uebersprungen."""
        u = self.h or (self.rx or {}).get("u", "")
        old, self.way, self.tried = self.way, d, {u}
        r = next(iter(self._following(u)), None)
        if not r:
            self.way = old
            raise ValueError("Kein weiterer Empfänger für diese Frequenz" + (f" in {region_name(self.wo)}" if self.wo else ""))
        self._goto(r["u"])
        self.gone.pop(r["u"], None)
        self.rds, self.rds_t, self.ps_t, self.stereo = {}, time.time() + 0.7, 0.0, False
        self.want = time.time()
        self.kick.set()
        self._drop()
        return r["n"]

    def next(self):
        """Anderen Empfaenger nehmen (Automatik): den jetzigen eine Weile auslassen."""
        if self.rx:
            _bad[self.rx["u"]] = time.time() + 1800
        self.want = time.time()
        self.kick.set()
        self._drop()

    def close(self):
        self.closed = True
        self.kick.set()
        self._drop()
        with self.audio.cond:
            self.audio.cond.notify_all()

    def status(self):
        r = self.rx or {}
        return {"state": self.state, "err": self.err, "f": self.f, "m": self.m, "h": self.h, "wo": self.wo, "z": self.z, "cf": self.cf,
                "span": FMAX_SPAN(r) / 2 ** self.z, "rssi": self.rssi, "wf": self.wf_ok,
                "rec": {"sec": rec.sec(), "max": REC_MAX, "file": rec.file} if (rec := self.rec) else None,
                "jump": self.jump, "note": self.note, "over": self.over, "sq": self.sq, "sq_open": self.sq_open,
                "rds": self.rds, "stereo": self.stereo, "free": True, "bw": self._bw(),
                "ow": bool(r.get("ow")), "lo": r["lo"] if r.get("ow") else 0, "hi": r["hi"] if r else 0, "zmax": r.get("zmax", 12),
                "rx": {"u": r["u"], "n": r["n"], "loc": r["loc"], "km": r["km"], "ant": r["ant"],
                       "land": _wo(r)[0], "land_n": _wo(r)[1], "mw": mw_raster(r)} if r else None}

    # --- Verbindung ---
    def _base(self, f):
        return f - (self.rx or {}).get("off", 0)

    def _bw(self):
        """Bandbreite fuer die App: eingestellt (0 = Standard), Standard, Auswahl und Filtergrenzen um die Anzeigefrequenz"""
        m, ow = self.m, bool((self.rx or {}).get("ow"))
        (a, b), (lo, hi), d = cuts(m, 0, ow), cuts(m, self.bw.get(m, 0), ow), (OW_MODES if ow else MODES)[m][-1] * 1000
        return {"m": m, "v": self.bw.get(m, 0), "std": b - a, "opt": WIDTHS[m], "cut": [round(lo + d), round(hi + d)]}

    def _mod(self):
        (lo, hi), d = cuts(self.m, self.bw.get(self.m, 0)), MODES[self.m][2]
        return f"SET mod={self.m} low_cut={lo} high_cut={hi} freq={self._base(self.f) + d:.3f}"

    def _zoom(self):
        return f"SET zoom={self.z} cf={self._base(self.cf):.3f}"

    @staticmethod
    def _cmd(ws, *msgs):
        try:
            for m in msgs:
                if ws:
                    ws.send(m)
        except Exception:                               # Verbindung weg: der Empfangsteil merkt es selbst
            pass

    def _drop(self):
        for ws in (self.snd, self.wfs):
            try:
                if ws:
                    ws.close_socket()
            except Exception:
                pass

    def _ticker(self):
        while not self.closed:
            time.sleep(0.2)
            try:
                self.audio.tick()
            except Exception:
                pass
            if self.listeners <= 0 and not self.rec and time.time() - self.want > IDLE:
                self.close()

    def _run(self):
        fails = 0
        while not self.closed:
            self.kick.clear()
            self.rssi, self.wf_ok, self.over, self.sq_open, self.marks = None, None, None, True, []
            self.rds, self.stereo = {}, False
            self.state = "verbinde"
            try:
                if self.h:
                    r = next((x for x in receivers() if x["u"] == self.h), None)
                    if not r:
                        raise Refused("Der Empfänger steht nicht mehr im Verzeichnis")
                    if not r["ow"] and self.m == "drm":
                        self._auto("DRM geht nur an anderen Empfängern")
                        continue
                    if not r["ow"] and not r["lo"] <= self.f <= r["hi"]:
                        raise Refused("Frequenz außerhalb des Bereichs dieses Empfängers")
                    if self.way:
                        n = self._ahead(r)
                        if self.kick.is_set():
                            continue
                        if n["u"] != r["u"]:
                            self._goto(n["u"])
                            r = n
                else:
                    r = self._best()
                    if not r:
                        raise Refused(("Kein freier DRM-Empfänger" if self.m == "drm" else "Kein freier Empfänger") + " für diese Frequenz" + (f" in {region_name(self.wo)}" if self.wo else ""))
            except Exception as e:
                self.rx = None
                self._failed(str(e))
                fails = 0
                continue
            self.rx = r = dict(r)
            t0, why, busy = time.time(), "", False
            try:
                (self._listen_ow if r["ow"] else self._listen)(r)
            except Refused as e:
                why, busy = str(e), isinstance(e, Busy)
            except Exception as e:
                why = "Verbindung verloren" if self.state == "hoert" else f"nicht erreichbar ({type(e).__name__})"
            finally:
                self._drop()
                self.snd = self.wfs = None
            if self.closed or self.kick.is_set():
                fails = 0
                continue
            self.err = f"{r['n'][:40]}: {why}"
            if self.way and self.h and self.state != "hoert":   # ⏮ ⏭: gleich weiter zum uebernaechsten
                self.tried.add(r["u"])
                n = self._following(r["u"])
                if n:
                    self._goto(n[0]["u"])
                else:
                    self.way = 0
                    self._auto("Anderer Empfänger, in der Liste ist gerade keiner frei")
                fails = 0
                continue
            fails = 0 if time.time() - t0 > 60 else fails + 1
            if not self.h and not busy:
                _bad[r["u"]] = time.time() + 900
            if fails >= (2 if self.h else 12 if r["ow"] else 6):
                fails = 0
                self._failed(self.err)
            else:
                self.kick.wait(1.5 if self.h else 0.3)

    def _best(self):
        """Bester freier Empfaenger. Bei OpenWebRX erst bei den ersten vier gleichzeitig nachsehen, was dort gerade laeuft:
        sonst kostet jeder, an dem andere etwas anderes hoeren, ein paar Sekunden."""
        def look():
            return candidates(self.f, self.wo, self.m == "drm")
        lst = look()
        ask = [r for r in lst[:4] if r["ow"] and time.time() - _now.get(r["u"], (0,))[0] > 180]
        if ask:
            ths = [threading.Thread(target=probe, args=(r,), daemon=True) for r in ask]
            for t in ths:
                t.start()
            end = time.time() + 3.5
            while any(t.is_alive() for t in ths) and time.time() < end and not self.kick.is_set() and not self.closed:
                time.sleep(0.05)
            lst = look()
        return next(iter(lst), None)

    def _failed(self, msg):
        """Aufgeben, bis neu eingestellt wird."""
        self.state, self.err = "fehler", msg
        t = time.time()
        while not self.closed and not self.kick.wait(1):
            if self.rec and time.time() - t > 60:       # Aufnahme laeuft: weiter versuchen
                break

    def _connect(self, uri, size=1 << 20):
        """Verbinden, aber sofort aufhoeren, sobald ein anderer Empfaenger gewuenscht ist (schnelles Weiterschalten)."""
        box, gone = {}, threading.Event()

        def run():
            try:
                ws = ws_connect(uri, open_timeout=8, close_timeout=1, ping_interval=None, compression=None, max_size=size,
                                user_agent_header=UA, proxy=PROXY)
                box["ws"] = ws
                if gone.is_set():
                    ws.close()
            except Exception as e:
                box["e"] = e
        th = threading.Thread(target=run, daemon=True)
        th.start()
        while th.is_alive() and not box:
            if self.kick.is_set() or self.closed:
                gone.set()
                if "ws" in box:
                    box["ws"].close()
                raise Refused("abgebrochen")
            th.join(0.05)
        if "e" in box:
            raise box["e"]
        return box["ws"]

    def _open(self, r, ts, kind):
        uri = f"{'wss' if r['tls'] else 'ws'}://{r['host']}:{r['port']}/{ts}/{kind}"
        for _ in range(3):
            try:
                ws = self._connect(uri)
                ws.send("SET auth t=kiwi p=")
                return ws
            except InvalidStatus as e:
                loc = e.response.headers.get("Location")
                if e.response.status_code not in (301, 302, 307, 308) or not loc:
                    raise
                u = urllib.parse.urlsplit(urllib.parse.urljoin(uri.replace("ws", "http", 1), loc))
                uri = f"{'wss' if u.scheme == 'https' else 'ws'}://{u.netloc}/{ts}/{kind}"
        raise Refused("leitet endlos weiter")

    @staticmethod
    def _params(b):
        for p in b[4:].decode("utf-8", "replace").split(" "):
            k, _, v = p.partition("=")
            if k == "too_busy":
                raise Refused("alle Plätze belegt")
            if k == "badp" and v not in ("0", ""):
                raise Refused("nimmt keine Verbindung an (Passwort oder Mehrfachverbindung)")
            if k == "down":
                raise Refused("außer Betrieb")
            if k == "redirect":
                raise Refused("leitet weiter")
            if k in ("ip_limit", "inactivity_timeout"):
                raise Refused("Hörzeit bei diesem Empfänger abgelaufen")
            yield k, v

    def _listen(self, r):
        ts = int(time.time()) + secrets.randbelow(100000)
        ws = self.snd = self._open(r, ts, "SND")
        dec, rate, ka, wf = Adpcm(), 12000, 0.0, None
        while not self.closed and not self.kick.is_set():
            try:
                b = ws.recv(timeout=12 if self.state == "hoert" else 5)
            except TimeoutError:
                raise Refused("schickt keinen Ton")
            except ConnectionClosed:
                raise Refused("hat die Verbindung beendet")
            if isinstance(b, str):
                b = b.encode()
            tag = b[:3]
            if tag == b"MSG":
                for k, v in self._params(b):
                    if k == "audio_rate":
                        ws.send(f"SET AR OK in={int(v)} out=44100")
                    elif k == "sample_rate":
                        rate = int(round(float(v)))
                        for m in ("SET squelch=0 max=0", "SET genattn=0", "SET gen=0 mix=-1", "SET ident_user=RiffSDR",
                                  self._mod(), "SET agc=1 hang=0 thresh=-100 slope=6 decay=1000 manGain=50",
                                  "SET compression=1", "SET keepalive"):
                            ws.send(m)
            elif tag == b"SND" and len(b) > 10:
                flags = b[3]
                self.rssi = round(((b[8] << 8) | b[9]) * 0.1 - 127, 1)
                if flags & 0x10:
                    pcm = dec.decode(b[10:])
                else:
                    pcm = array.array("h", b[10:len(b) - (len(b) & 1)])
                    if not flags & 0x80:
                        pcm.byteswap()
                self.audio.feed(pcm.tobytes(), rate)
                if self.state != "hoert":
                    self.state, self.err = "hoert", ""
                if wf is None:
                    wf = threading.Thread(target=self._waterfall, args=(r, ts, ws), daemon=True)
                    wf.start()
                if self.wf_ok is False and not self.h and self.no_wf < 3:
                    self.no_wf += 1                             # lieber einen mit Bild, aber nicht endlos suchen
                    raise Refused("hat keinen Wasserfall frei")
            if time.time() - ka > 1:
                ka = time.time()
                ws.send("SET keepalive")

    # --- OpenWebRX ---
    def _ow_mod(self):
        m, _, _, d = OW_MODES[self.m]
        bw = self.bw.get(self.m, 0)
        lo, hi = cuts(self.m, bw, True)
        c = self.rx.get("center", self.f)
        cut = {"low_cut": lo, "high_cut": hi}
        if m == "wfm" and "bcfm" in self.rx.get("modes", ()):
            m, cut = "bcfm", cut if bw else {}                                 # Stereo, ab OpenWebRX+ 1.2.129
        return json.dumps({"type": "dspcontrol", "params": {
            **cut, "offset_freq": int(round((self.f + d - c) * 1000)), "mod": m,
            "dmr_filter": 3, "audio_service_id": 0, "squelch_level": -150, "secondary_mod": False}})

    def _listen_ow(self, r):
        """Ein WebSocket fuer alles: JSON-Nachrichten, 1 = Spektrum, 2 = Ton 12 kHz, 4 = Ton 48 kHz (UKW-Rundfunk),
        6 = dasselbe in Stereo."""
        uri = f"{'wss' if r['tls'] else 'ws'}://{r['host']}:{r['port']}{r['path']}ws/"
        ws = self.snd = self._connect(uri, 1 << 22)
        ws.send("SERVER DE CLIENT client=riffsdr type=receiver")
        ws.send(json.dumps({"type": "connectionproperties", "params": {"output_rate": 12000, "hd_output_rate": 48000}}))
        wish, cfg, prof, clients = self.f, {}, {}, None
        dec = {2: SyncAdpcm(), 4: SyncAdpcm(), 6: SyncStereo()}
        t0, t_wf, t_snd, t_open, asked, ready = time.time(), 0.0, time.time(), 0.0, set(), False
        moved = 0.0                                             # Zeitpunkt der letzten Umstellung durch uns
        st = 0.0                                                # Anteil links-rechts, geglaettet
        again = []                                              # Zeitpunkte, zu denen die Einstellung nochmals gesendet wird
        while not self.closed and not self.kick.is_set():
            try:
                b = ws.recv(timeout=10 if moved and not ready else 5)    # Anlaufen nach dem Umstellen dauert bei manchen
            except TimeoutError:
                raise Refused("antwortet nicht")
            except ConnectionClosed:
                raise Refused("hat die Verbindung beendet")
            now = time.time()
            if ready and not r["lo"] <= self.f <= r["hi"]:      # ueber den Rand gedreht: anderer Ausschnitt noetig
                ready, t0, t_snd, asked, self.state = False, now, now, set(), "verbinde"
                wish = self.f
                self.rows.clear()
            if self.m == "drm" and "modes" in r and "drm" not in r["modes"]:
                if self.h:
                    self._auto("DRM geht nur an anderen Empfängern")
                raise Refused("kann kein DRM")
            if isinstance(b, str):
                if not b.startswith("{"):
                    continue
                j = json.loads(b)
                t, v = j.get("type"), j.get("value")
                if t == "backoff":
                    raise Refused("alle Plätze belegt")
                if t in ("sdr_error", "demodulator_error") and not ready:
                    raise Refused("Empfangsteil dort gestört")
                if t == "clients":
                    clients = int(_num(v))
                elif t == "modes":
                    _caps[r["u"]] = r["modes"] = {str(x.get("modulation")) for x in v or [] if isinstance(x, dict)}
                elif t == "log_message" and "locked" in str(v).lower():
                    _locked[r["u"]], moved = now, 0.0
                elif t == "metadata" and isinstance(v, dict):
                    self._meta(v, r, now)
                elif t == "profiles":
                    prof = {str(p.get("name")): str(p.get("id")) for p in v or []}
                elif t in ("bookmarks", "dial_frequencies") and isinstance(v, list):
                    k = "b" if t == "bookmarks" else "d"
                    self.marks = [x for x in self.marks if x["src"] != k] + [
                        {"src": k, "f": round(_num(x.get("frequency")) / 1000, 3), "n": str(x.get("name") or x.get("mode") or "")[:40],
                         "m": {"nfm": "nbfm", "wfm": "wfm", "bcfm": "wfm", "drm": "drm", "am": "am", "usb": "usb", "lsb": "lsb", "cw": "cw"}.get(x.get("modulation"), "")}
                        for x in v[:300] if k == "b" and isinstance(x, dict)]
                elif t == "config" and isinstance(v, dict):
                    cfg.update(v)
                    if cfg.get("center_freq") and cfg.get("samp_rate") and {"center_freq", "samp_rate", "profile_id"} & set(v):
                        c, w = cfg["center_freq"] / 1000, cfg["samp_rate"] / 2000
                        was = (r.get("lo"), r.get("hi"))
                        r.update(center=c, lo=max(0.0, c - w), hi=c + w, left=c - w, full=2 * w,
                                 zmax=max(0, min(8, int(math.log2(max(1, _num(cfg.get("fft_size"), 4096) / 128))))))
                        if ready and was != (r["lo"], r["hi"]):
                            ready, t0 = False, now              # jemand hat dort den Ausschnitt gewechselt
                            self.note = "Bereich wurde dort gewechselt"
                            self.rows.clear()
                        if moved > now:
                            moved = now + 0.3                   # Umstellung ist angekommen
                if r.get("center") and clients is not None and t in ("clients", "config"):
                    _now[r["u"]] = (now, r["lo"], r["hi"], clients)
                if not ready and r.get("center") and prof and clients is not None and now > moved:
                    if not r["lo"] <= wish <= r["hi"]:
                        p = next((prof[x[0]] for x in sorted(r["bands"], key=lambda x: abs(x[1] + x[2] - 2 * wish)) if x[1] <= wish <= x[2] and x[0] in prof and prof[x[0]] not in asked), None)
                        if p:
                            sdr = p.split("|")[0]
                            if sdr != str(cfg.get("sdr_id")) and "s" + sdr not in asked:
                                asked.add("s" + sdr)            # anderes Empfangsteil desselben Standorts: stoert niemanden
                                ws.send(json.dumps({"type": "setsdr", "params": {"sdr": sdr}}))
                                moved = now + 1.5
                                continue
                            asked.add(p)
                            if clients <= 1:                    # Ausschnitt wechseln nur, wenn sonst niemand zuhoert
                                ws.send(json.dumps({"type": "selectprofile", "params": {"profile": p}}))
                                moved = now + 2.5
                                continue
                        if self.h and not self.way:             # Frequenz und Band bleiben, der Empfaenger wechselt
                            self._auto("Anderer Empfänger, am gewählten hören andere mit" if clients > 1 else "Anderer Empfänger, der gewählte kann das nicht")
                        raise (Busy if clients > 1 else Refused)("dort läuft gerade ein anderer Frequenzbereich")
                    elif now - t0 < 30 and not self.note.startswith("Anderer"):
                        self.note = ""
                    ready, wish, t_snd = True, self.f, now
                    dec = {2: SyncAdpcm(), 4: SyncAdpcm(), 6: SyncStereo()}
                    ws.send(json.dumps({"type": "dspcontrol", "action": "start"}))
                    ws.send(self._ow_mod())
                    again = [now + 1, now + 3]                  # der Wechsel dort kann die Betriebsart noch zuruecksetzen
            elif b and ready:
                k, d = b[0], b[1:]
                if k == 1 and now - t_wf > 0.07:
                    t_wf = now
                    row = self._ow_row(d, cfg, r)
                    if row:
                        self.wf_ok = True
                        self.wn += 1
                        self.rows.append((self.wn, *row))
                    if self.over is not None:
                        if self.m == "wfm" and not self.rds and self.over > 20 and min(now - self.rds_t, now - t0) > 20:
                            _rds.setdefault(r["u"], -10)
                        if self.sig > 5:
                            t_open = now
                        self.sq_open = not (self.sq and self.m == "nbfm") or now - t_open < 1.2
                elif k in dec:
                    pcm = dec[k].decode(d) if cfg.get("audio_compression") == "adpcm" else array.array("h", d[:len(d) & ~1])
                    if not len(pcm):
                        continue
                    t_snd = now
                    self.audio.hifi = self.m in HIFI
                    if k == 6:
                        a, e = pcm[0::40], pcm[1::40]           # links und rechts verschieden = echtes Stereo
                        mid, side = sum(abs(x + y) for x, y in zip(a, e)), sum(abs(x - y) for x, y in zip(a, e))
                        st = 0.9 * st + 0.1 * (side / mid if mid else 0)
                        self.stereo = (0.01 if self.stereo else 0.02) < st < 0.85     # darueber ist es nur Rauschen
                    self.audio.feed(pcm.tobytes() if self.sq_open else bytes(2 * len(pcm)), 12000 if k == 2 else 48000, stereo=k == 6)
                    if self.state != "hoert":
                        self.state, self.err = "hoert", ""
            if ready and again and now > again[0]:
                again.pop(0)
                ws.send(self._ow_mod())
            if ready and self.m == "drm":                       # Ton kommt erst, wenn ein Signal entschluesselt ist
                t_snd = now
                if self.state != "hoert":
                    self.state, self.err = "hoert", ""
            if now - t_snd > 12 and (ready or now - t0 > 12):
                raise Refused("schickt keinen Ton")
            wish = self.f

    def _meta(self, v, r, now):
        """RDS (OpenWebRX „WFM“, OpenWebRX+ „RDS“) und DRM-Zustand -> self.rds {ps, rt, pi | drm, snr}"""
        if now < self.rds_t:                                    # gehoert noch zur Frequenz davor
            return
        mode = v.get("mode")
        if mode in ("RDS", "WFM") and self.m == "wfm":
            _rds[r["u"]] = 10
            old = self.rds if v.get("pi") in (None, self.rds.get("pi")) else {}
            new = {"pi": v.get("pi") or old.get("pi") or ""}
            ps = _plain(v.get("ps"), 12) or old.get("ps", "")
            if not ps and _wo(r)[0] in ("US", "CA", "MX"):
                ps = _plain(v.get("callsign"), 12)
            plus = v.get("radiotext_plus") if isinstance(v.get("radiotext_plus"), dict) else {}
            rt = _plain(v.get("radiotext"), 90) or old.get("rt", "")
            tags = {x.get("content-type"): _plain(x.get("data"), 44) for x in plus.get("tags") or [] if isinstance(x, dict)}
            if plus.get("item_running", True) and tags.get("item.artist") and tags.get("item.title"):
                rt = f"{tags['item.artist']} – {tags['item.title']}"
            if ps and ps == old.get("ps"):
                if now - self.ps_t > 6:                         # steht fest (manche lassen hier Text durchlaufen)
                    _ps.setdefault(r["u"], {})[self.f] = ps
            else:
                self.ps_t = now
            self.rds = {**new, "ps": ps, "rt": rt}
        elif mode == "DRM" and self.m == "drm":
            sv = v.get("service_list") or []
            sv = next((x for x in sv if isinstance(x, dict) and x.get("label")), {}) if isinstance(sv, list) else {}
            st, sig = v.get("status") or {}, v.get("signal") or {}
            # Dream meldet 0 = fehlerfrei, 1 = Prüfsumme falsch, −1 = nicht da; Ton gibt es nur bei msc 0
            on = st.get("fac") == 0
            self.rds = {"drm": on, "snr": round(_num(sig.get("snr_db")), 1), "ps": _plain(sv.get("label"), 30),
                        "rt": _plain(sv.get("text"), 90) if st.get("msc") == 0 or not on else "Signal zu schwach für den Ton"}

    def _ow_row(self, d, cfg, r):
        """Spektrum (ganzer Ausschnitt, dB) -> Zeile wie beim KiwiSDR: 1024 Werte des gewaehlten Zooms. Nebenbei: wie weit
        liegt das Signal ueber dem Rauschen?"""
        if cfg.get("fft_compression") == "adpcm":
            v = Adpcm().decode(d)[10:]
            k = 0.01
        else:
            v, k = array.array("f", d[:len(d) & ~3]), 1.0
        n = len(v)
        if n < 64:
            return None
        per = n / r["full"]                                     # Werte je kHz
        lo, hi = MODES[self.m][:2]
        a = int((self.f + max(lo, -4000 if self.m == "nbfm" else lo) / 1000 - r["left"]) * per)
        e = int((self.f + min(hi, 4000 if self.m == "nbfm" else hi) / 1000 - r["left"]) * per) + 1
        a, e = max(0, a), min(n, e)
        if e > a:
            near = sorted(v[max(0, a - n // 16):min(n, e + n // 16)])
            floor = near[len(near) // 3] * k
            sig = sum(v[a:e]) * k / (e - a) - floor
            self.sig = sig if self.over is None else self.sig + (sig - self.sig) * 0.5
            top = max(v[a:e]) * k - floor
            self.over = round(top if self.over is None else self.over + (top - self.over) * 0.3, 1)
        z = min(self.z, r["zmax"])
        w = n >> z
        s = max(0, min(n - w, int(round((self.cf - r["left"]) * per - w / 2))))
        q = w / WF_BINS
        if q >= 2:
            vals = [max(v[s + int(i * q):s + int((i + 1) * q)]) for i in range(WF_BINS)]
        else:
            vals = [v[s + int(i * q)] for i in range(WF_BINS)]
        return round(r["left"] + s / per, 3), z, bytes(0 if x < 0 else 255 if x > 255 else int(x) for x in (x * k + 190 for x in vals))

    def _waterfall(self, r, ts, snd):
        """Wasserfall neben dem Ton. Bricht er ab, wird er neu aufgebaut, solange der Ton vom selben Empfaenger laeuft."""
        wait = 1
        while not self.closed and not self.kick.is_set() and self.snd is snd:
            n = self.wn
            self._wf_run(r, ts, snd)
            if self.wn == n and self.snd is snd:
                self.wf_ok = False                              # kein Platz frei oder weg: Automatik wechselt
            wait = 1 if self.wn > n + 50 else min(wait * 2, 30)
            if self.kick.wait(wait):
                break

    def _wf_run(self, r, ts, snd):
        ws = None
        try:
            ws = self.wfs = self._open(r, ts, "W/F")
            ka, n, t0 = 0.0, self.wn, time.time()
            while not self.closed and not self.kick.is_set() and self.snd is snd:
                b = ws.recv(timeout=12 if self.wn > n else 5)
                if self.wn == n and time.time() - t0 > 8:       # meldet sich, schickt aber kein Bild
                    raise Refused("schickt keinen Wasserfall")
                if isinstance(b, str):
                    b = b.encode()
                if b[:3] == b"MSG":
                    for k, v in self._params(b):
                        if k == "wf_setup":
                            for m in (self._zoom(), "SET maxdb=-10 mindb=-110", "SET wf_speed=3", "SET wf_comp=1",
                                      "SET interp=13", "SET ident_user=RiffSDR", "SET keepalive"):
                                ws.send(m)
                elif b[:3] == b"W/F" and len(b) > 16:
                    x, z = int.from_bytes(b[4:8], "little"), int.from_bytes(b[8:12], "little")
                    d = b[16:]
                    if z & 0x10000:                             # komprimiert, die ersten 10 Werte sind Vorlauf
                        s = Adpcm().decode(d)[10:]
                        d = bytes(0 if v < 0 else 255 if v > 255 else v for v in s)
                        d = d[4:5] * 4 + d[4:]                  # Der Decoder braucht ein paar Werte bis zum echten Pegel
                    if len(d) >= WF_BINS:
                        self.wf_ok, self.no_wf = True, 0
                        full = FMAX_SPAN(r)
                        lo = x / (WF_BINS << WF_MAXZOOM) * full + r["off"]
                        self.wn += 1
                        self.rows.append((self.wn, round(lo, 3), z & 0xFF, d[:WF_BINS]))
                if time.time() - ka > 1:
                    ka = time.time()
                    ws.send("SET keepalive")
        except Exception:                                       # Ton laeuft weiter, nur ohne Wasserfall
            pass
        finally:
            try:
                ws.close()
            except Exception:
                pass


def FMAX_SPAN(r):
    """Gesamtbreite des Empfaengers in kHz (30 MHz, manche 32 MHz; OpenWebRX: sein Ausschnitt)."""
    if r and r.get("ow"):
        return r.get("full", 2048.0)
    return 32000.0 if r and r.get("hi", 0) - r.get("off", 0) > 30500 else 30000.0


_rx = {}                                                # App-Kennung -> Rx
_keys = {}                                              # Stream-Schluessel -> App-Kennung


def _session(cid, create=True):
    with _lock:
        for k in [k for k, v in _rx.items() if v.closed]:
            _keys.pop(_rx.pop(k).key, None)
        x = _rx.get(cid)
        if not x and create:
            if len(_rx) >= MAX_RX:
                raise ValueError(f"Es laufen schon {MAX_RX} Empfänger")
            x = Rx(secrets.token_urlsafe(12))
            _rx[cid] = x
            _keys[x.key] = cid
        return x


# ======================= Favoriten =======================
def _fav_file():
    return DIR / "favoriten.json"


def clean_fav(lst):
    out = []
    for x in lst if isinstance(lst, list) else []:
        try:
            f, m = check(x.get("f"), x.get("m"))
        except (ValueError, AttributeError):
            continue
        n = " ".join(str(x.get("n") or "").split())[:40] or f"{_dur(f)} kHz"
        if not any(y["f"] == f and y["m"] == m for y in out):
            out.append({"n": n, "f": f, "m": m})
    return out[:100]


def favs():
    try:
        return clean_fav(json.loads(_fav_file().read_text("utf-8")))
    except (OSError, ValueError):
        return [dict(x) for x in DEFAULT_FAV]


def fav_edit(d):
    with _lock:
        lst = favs()
        f, m = check(d.get("f"), d.get("m"))
        i = next((k for k, x in enumerate(lst) if x["f"] == f and x["m"] == m), None)
        op = d.get("op")
        if op == "add":
            if i is None:
                lst.append({"n": d.get("n"), "f": f, "m": m})
            elif d.get("n"):
                lst[i]["n"] = d["n"]
        elif op == "del":
            if i is not None:
                lst.pop(i)
        elif op == "move":
            if i is not None:
                x = lst.pop(i)
                lst.insert(max(0, min(len(lst), i + int(d.get("d") or 0))), x)
        else:
            raise ValueError("Unbekannte Änderung")
        lst = clean_fav(lst)
        DIR.mkdir(parents=True, exist_ok=True)
        t = _fav_file().with_suffix(".neu")
        t.write_text(json.dumps(lst, ensure_ascii=False), "utf-8")
        t.replace(_fav_file())
        return lst


def check(f, m):
    f = round(float(f if f is not None else "x"), 3)
    m = str(m or "am").lower()
    if not 5 <= f <= FTOP:
        raise ValueError("Frequenz muss zwischen 5 kHz und 2400 MHz liegen")
    if m not in MODES:
        raise ValueError("Unbekannte Betriebsart")
    return f, m


def halve(b):
    """Wasserfall-Zeile auf halbe Breite: je zwei Werte der staerkere, damit schmale Traeger sichtbar bleiben."""
    return bytes(map(max, b[::2], b[1::2]))


def _words(t):
    return re.sub(r"[^a-z0-9äöüß]+", " ", str(t).lower()).split()


def search(q):
    t = " ".join(str(q).lower().split())
    w = _words(t)
    if not w:
        return []
    bands = BANDS + BANDS_UKW
    x = re.fullmatch(r"(\d+(?:[.,]\d+)?) ?(?:(k|m)(?:hz|ilohertz|egahertz))?", t)
    if x:
        v = float(x[1].replace(",", "."))
        mhz = x[2] == "m" or (not x[2] and ("," in x[1] or "." in x[1] or v < 148) and 87.5 <= v <= 1300)
        f = round(v * 1000 if mhz else v, 3)
        if 5 <= f <= FTOP:
            b = next((b for b in bands if b[1] <= f <= b[2]), None)
            return [{"f": f, "n": b[0] if b else "", "m": b[4] if b else "am" if f <= FMAX else "nbfm", "l": "", "c": "", "k": 4}]
    out = [{"f": y["f"], "n": y["n"], "m": y["m"], "l": "", "c": "", "k": 5} for y in favs()]
    out += [{"f": b[3], "n": b[0], "m": b[4], "l": "", "c": "", "k": 4} for b in bands]
    out += [{**y, "m": ""} for y in stations(5, FMAX)]
    hit = []
    for y in out:
        n = _words(y["n"])
        if all(any(k.startswith(a) for k in n) for a in w) or "".join(w) in "".join(n):
            hit.append((n != w, -y["k"], y["f"], y))
    hit.sort(key=lambda h: h[:3])
    one = {}
    for h in hit:
        one.setdefault((h[3]["f"], h[3]["n"]), h[3])
    return list(one.values())[:60]


# ======================= Schnittstelle =======================
def _on(request, role=None):
    if not ENABLED:
        raise HTTPException(404, "RiffSDR ist nicht installiert (Cloud → Einstellungen → Plugins)")
    if not LIBS:
        raise HTTPException(503, "RiffSDR: Bibliotheken fehlen – Plugin in der Cloud neu installieren")
    if role == "user" and request.state.user["role"] not in ("user", "admin"):
        raise HTTPException(403, "Keine Berechtigung")


async def _do(fn, *a):
    try:
        return await asyncio.to_thread(fn, *a)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e) or type(e).__name__)


def _cid(v):
    v = str(v or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,40}", v):
        raise HTTPException(400, "Kennung fehlt")
    return v


@router.get("/api/riffsdr")
async def api_info(request: Request, v: int = 1, id: str = ""):
    """Fuer den Start der App: Favoriten, Baender, Betriebsarten. v=2: App kann auch ueber 32 MHz (ab 1.2.0)."""
    _on(request)
    fav = await _do(favs)
    if v < 2:
        return {"fav": [x for x in fav if x["f"] <= FMAX], "bands": BANDS, "modes": [m for m in MODES if m != "wfm"]}
    x = _session(_cid(id), False) if id else None
    return {"fav": fav, "bands": BANDS + BANDS_UKW, "modes": list(MODES), "rec": x.status()["rec"] if x else None}


def _stand():
    l = _dir["list"]
    return {"at": int(_dir["at"]), "kiwi": sum(1 for r in l if not r["ow"] and r["api"] > 0), "ow": sum(1 for r in l if r["ow"]),
            "todo": max(0, _info["todo"])}


@router.post("/api/riffsdr/refresh")
async def api_refresh(request: Request):
    """Verzeichnisse sofort neu laden (hoechstens einmal je Minute) -> {at, kiwi, ow, todo: noch gefragte Empfaenger}"""
    _on(request)
    await _do(receivers, True)
    return _stand()


@router.get("/api/riffsdr/receivers")
async def api_receivers(request: Request, f: float = 6070, q: str = "", land: str = "", kont: str = "", v: int = 1, m: str = "", u: str = ""):
    """Empfaenger, die f (kHz) koennen und Fremdprogramme zulassen – beste zuerst.
    Mit land (z. B. JP) oder kont (z. B. AS) zaehlt nur der Rauschabstand, sonst auch die Entfernung.
    m: Betriebsart. u: Adressen mit Komma -> can: welche davon f auch koennen (fuer „zuletzt gehoert“)."""
    _on(request)

    def run():
        t = q.strip().lower()
        lst = [r for r in listing(f, land or (f"k:{kont}" if kont else ""), m) if (v > 1 or not r["ow"]) and (not t or t in (r["n"] + " " + r["loc"]).lower())]
        out = []
        for r in lst[:300]:
            b = band_of(r, f)
            if b and (w := ukw_range(r, f)):                    # UKW: alles, was er nacheinander abdecken kann
                b = ["", *w, "UKW"]
            out.append({**{k: r[k] for k in ("u", "n", "loc", "km", "snr", "users", "max", "ant", "ow")}, "land": _wo(r)[1],
                        "band": [b[3], b[1], b[2]] if b else None})
        ask = set(u.split(",")) - {""}
        return {"list": out, "can": [r["u"] for r in receivers() if r["u"] in ask and fits(r, f, m)] if ask else []}
    return {**await _do(run), **_stand()}


@router.get("/api/riffsdr/places")
async def api_places(request: Request, f: float = 6070, v: int = 1):
    """Kontinente und Laender mit Zahl der freien Empfaenger fuer f (kHz)."""
    _on(request)

    def run():
        c = collections.Counter(_wo(r) for r in receivers() if usable(r, f) and (v > 1 or not r["ow"]))
        out = []
        for k, name in KONT.items():
            ls = [{"id": a, "n": n, "count": z} for (a, n, kk), z in c.items() if kk == k]
            if ls:
                ls.sort(key=lambda x: x["n"].translate(str.maketrans("ÄÖÜÅ", "AOUA")))
                out.append({"id": k, "n": name, "count": sum(x["count"] for x in ls), "lands": ls})
        return out
    return {"list": await _do(run)}


@router.get("/api/riffsdr/stations")
async def api_stations(request: Request, lo: float, hi: float, id: str = ""):
    """Laut Sendeplan (EiBi) gerade auf Sendung zwischen lo und hi kHz. Ueber 32 MHz: Lesezeichen des laufenden
    Empfaengers der App id (mark = true, m = Betriebsart)."""
    _on(request)
    if lo > FMAX:
        x = _session(_cid(id), False) if id else None
        rds = _ps.get((x.rx or {}).get("u"), {}) if x else {}
        marks = [y for y in (x.marks if x else []) if not any(abs(y["f"] - f) < 60 for f in rds)]
        marks += [{"f": f, "n": n, "m": "wfm"} for f, n in list(rds.items())]
        return {"list": [{"f": y["f"], "n": y["n"], "l": "", "c": "", "k": 3, "m": y["m"], "mark": True}
                         for y in sorted(marks, key=lambda y: y["f"]) if lo <= y["f"] <= hi and y["n"]][:400]}
    return {"list": (await _do(stations, lo, hi))[:400]}


@router.get("/api/riffsdr/search")
async def api_search(request: Request, q: str = ""):
    """Suche ueber alles (Sprachbefehl im Auto): Frequenz („6070“, „145,5 MHz“), Favoriten, Baender, Sendeplan jetzt.
    -> {list: [{f, n, m, l, c, k}]}, m leer = nach Art des Senders"""
    _on(request)
    return {"list": await _do(search, q)}


@router.post("/api/riffsdr/tune")
async def api_tune(request: Request):
    """Einstellen {id, f, m, h?: Empfaenger oder "" = automatisch, wo?: Automatik nur in diesem Land
    („US“) oder Kontinent („k:NA“), "" = ueberall, z?: Zoom 0–14, cf?: Mitte des Wasserfalls,
    next?: true = anderen Empfaenger nehmen, step?: 1|-1 = naechster/voriger Empfaenger der Liste (dann hn = Name),
    sq?: Rauschsperre, bw?: Bandbreite in Hz, 0 = Standard}. Startet den Empfang, wenn er noch nicht laeuft."""
    _on(request)
    d = await request.json()
    cid = _cid(d.get("id"))

    def run():
        f, m = check(d.get("f"), d.get("m"))
        z = max(0, min(WF_MAXZOOM, int(d["z"]))) if d.get("z") is not None else None
        cf = max(0.0, min(FTOP, float(d["cf"]))) if d.get("cf") is not None else None
        wo = str(d["wo"] or "") if "wo" in d else None
        if wo and not re.fullmatch(r"(k:)?[A-Z]{2}", wo):
            raise ValueError("Unbekanntes Land")
        bw = int(float(d["bw"] or 0)) if "bw" in d else None
        if bw and bw not in WIDTHS[m]:
            bw = min(WIDTHS[m], key=lambda w: abs(w - bw), default=0)
        x = _session(cid)
        x.tune(f, m, str(d["h"] or "") if "h" in d else None, z, cf, bool(d["sq"]) if "sq" in d else None, wo, bw)
        more = {}
        if d.get("step"):
            more = {"hn": x.step(1 if int(d["step"]) > 0 else -1)}
        elif d.get("next"):
            x.next()
        return {"url": f"/riffsdr/{x.key}.mp3", **x.status(), **more}
    return await _do(run)


@router.post("/api/riffsdr/stop")
async def api_stop(request: Request):
    _on(request)
    x = _session(_cid((await request.json()).get("id")), False)
    if x and not x.rec:                                 # sonst laeuft die Aufnahme weiter, danach wird der Platz frei
        await asyncio.to_thread(x.close)
    return {"ok": True}


@router.get("/api/riffsdr/rec")
async def api_recs(request: Request):
    """Aufnahmen auf dem Server, neueste zuerst: {list: [{file, n, f, m, band, rx, land, at, size, sec, run,
    log: [{t: Sekunde, f, m, n, rx, land}]}], free, max}"""
    _on(request)

    def run():
        l = rec_list()
        return {"list": l, "free": shutil.disk_usage(DIR if DIR.is_dir() else DATA).free, "max": REC_MAX}
    return await _do(run)


@router.post("/api/riffsdr/rec")
async def api_rec(request: Request):
    """Aufnahme {id, on, n?: Name} der laufenden App oder {file, on: false} (von woanders beenden) -> {rec}"""
    _on(request, "user")
    d = await request.json()
    if d.get("file"):
        if d.get("on"):
            raise HTTPException(400, "Unbekannte Änderung")
        r = _rec.get(str(d["file"]))
        if r:
            r.stop()
        return {"rec": None}
    x = _session(_cid(d.get("id")), False)
    if not d.get("on"):
        if x and x.rec:
            x.rec.stop()
        return {"rec": None}
    if not x or not x.started:
        raise HTTPException(400, "Erst einen Sender einstellen, dann aufnehmen")

    def run():
        with _lock:
            if not x.rec:
                x.rec = Recording(x, d.get("n"))
        return {"rec": x.status()["rec"]}
    return await _do(run)


@router.get("/api/riffsdr/rec/{name}")
async def api_rec_file(name: str, request: Request, dl: int = 0):
    _on(request)
    return FileResponse(rec_path(name), media_type="audio/mpeg", filename=name, content_disposition_type="attachment" if dl else "inline")


@router.delete("/api/riffsdr/rec/{name}")
async def api_rec_del(name: str, request: Request):
    _on(request, "user")
    p = rec_path(name)
    if name in _rec:
        raise HTTPException(400, "Diese Aufnahme läuft noch")
    p.unlink(missing_ok=True)
    p.with_suffix(".json").unlink(missing_ok=True)
    return {"list": await _do(rec_list)}


@router.get("/api/riffsdr/live/{cid}")
async def api_live(cid: str, request: Request, n: int = 0, w: int = 1024):
    """Zustand + neue Wasserfall-Zeilen seit Nr. n (wartet bis 0,6 s darauf). Zeile: {lo: kHz links, z: Zoom, d: Base64
    mit 1024 Werten, dBm = Wert − 255}. Fuer unterwegs: w=512 halbe Breite und jede zweite Zeile, w=0 nur der Zustand."""
    _on(request)
    x = _session(_cid(cid), False)
    if not x:
        return {"n": 0, "state": "aus", "rows": []}
    if w <= 0:
        return {"n": x.wn, **x.status(), "rows": []}
    end = time.monotonic() + 0.6
    while x.wn - n < 3 and time.monotonic() < end and not x.closed:
        await asyncio.sleep(0.05)
    rows = [r for r in list(x.rows) if r[0] > n] if n <= x.wn else list(x.rows)
    if w <= 512:
        rows = [(*r[:3], halve(r[3])) for r in rows[::2]]
    return {"n": x.wn, **x.status(),
            "rows": [{"lo": r[1], "z": r[2], "d": base64.b64encode(r[3]).decode()} for r in rows[-40:]]}


@router.post("/api/riffsdr/fav")
async def api_fav(request: Request):
    """Favoriten: {op: add|del|move, f, m, n?, d?}"""
    _on(request, "user")
    return {"fav": await _do(fav_edit, await request.json())}


@router.api_route("/riffsdr/{name}", methods=["GET", "HEAD"])
async def stream(name: str, request: Request):
    """Der Ton als MP3 (ohne Anmeldung, der Schluessel ist der Zugang)."""
    _on(request)
    x = _session(_keys.get(name.removesuffix(".mp3"), ""), False)
    if not x:
        raise HTTPException(404, "unbekannt")
    hdr = {"Cache-Control": "no-store", "icy-name": "RiffSDR"}
    if request.method == "HEAD":
        return Response(headers=hdr, media_type="audio/mpeg")

    async def gen():
        x.listeners += 1
        try:
            n = max(0, x.audio.n - 6)                   # kleiner Vorrat, damit der Player sofort anfaengt
            while not x.closed:
                n, b = await asyncio.to_thread(x.audio.read, n)
                if b:
                    yield b
        finally:
            x.listeners -= 1
            x.want = time.time()
    return StreamingResponse(gen(), headers=hdr, media_type="audio/mpeg")
