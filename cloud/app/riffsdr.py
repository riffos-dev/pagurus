# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""RiffSDR (Plugin, RIFFSDR=1): Kurzwelle hoeren ueber oeffentliche KiwiSDR-Empfaenger (0–30 MHz) – fuer die TV-App RiffSDR.

Die Cloud ist der Empfangsteil: Sie sucht einen Empfaenger, stellt Frequenz und Betriebsart ein, wandelt den Ton in MP3
und reicht Wasserfall und S-Meter weiter. Die App spielt nur /riffsdr/<Schluessel>.mp3 ab.

- Empfaenger: Verzeichnis http://rx.linkfanel.net (Auszug von kiwisdr.com/public, stuendlich). Genommen werden nur
  Empfaenger, die Fremdprogramme zulassen (ext_api > 0) und noch einen Platz frei haben. „Automatisch“ waehlt nach
  Rauschabstand und Entfernung und nimmt bei Ausfall den naechsten.
- Protokoll wie kiwiclient (github.com/jks-prv/kiwiclient): je Hoerer zwei WebSockets /<ts>/SND und /<ts>/W/F.
- Stationsnamen: EiBi-Sendeplan (eibispace.de, frei verwendbar), taeglich geprueft.
- Ein Platz beim Empfaenger ist belegt, solange jemand hoert – ohne Hoerer wird nach IDLE Sekunden getrennt.
Daten in data/riffsdr/ (Favoriten, zwischengespeicherte Listen).
"""
import array
import asyncio
import base64
import collections
import datetime as dt
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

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
EIBI_URL = "http://www.eibispace.de/dx/sked-%s.csv"
PROXY = None                                   # Empfaenger immer direkt ansprechen

IDLE = 20                                      # s ohne Hoerer -> Empfaenger freigeben
MAX_RX = 4                                     # hoechstens so viele Empfaenger gleichzeitig
OUT_RATE, OUT_KBPS = 24000, 64
WF_BINS, WF_MAXZOOM = 1024, 14
FMAX = 32000.0
# Betriebsart -> (untere, obere Filtergrenze Hz, Versatz der Traegerfrequenz kHz)
MODES = {"am": (-4900, 4900, 0), "amn": (-2500, 2500, 0), "sam": (-4900, 4900, 0), "lsb": (-2700, -300, 0),
         "usb": (300, 2700, 0), "cw": (300, 700, -0.5), "nbfm": (-6000, 6000, 0)}
BANDS = [                                      # Name, von, bis (kHz), Startfrequenz, Betriebsart, Raster
    ["Langwelle", 148, 284, 198, "am", 9], ["Mittelwelle", 526, 1607, 1008, "am", 9],
    ["80 m Amateurfunk", 3500, 3800, 3700, "lsb", 0.5], ["75 m Rundfunk", 3900, 4000, 3955, "am", 5],
    ["60 m Rundfunk", 4750, 5060, 4885, "am", 5], ["49 m Rundfunk", 5900, 6200, 6070, "am", 5],
    ["40 m Amateurfunk", 7000, 7200, 7130, "lsb", 0.5], ["41 m Rundfunk", 7200, 7450, 7300, "am", 5],
    ["31 m Rundfunk", 9400, 9900, 9670, "am", 5], ["25 m Rundfunk", 11600, 12100, 11800, "am", 5],
    ["22 m Rundfunk", 13570, 13870, 13700, "am", 5], ["20 m Amateurfunk", 14000, 14350, 14200, "usb", 0.5],
    ["19 m Rundfunk", 15100, 15800, 15400, "am", 5], ["16 m Rundfunk", 17480, 17900, 17700, "am", 5],
    ["15 m Amateurfunk", 21000, 21450, 21250, "usb", 0.5], ["CB-Funk", 26965, 27405, 27205, "am", 10],
    ["10 m Amateurfunk", 28000, 29700, 28500, "usb", 0.5]]
DEFAULT_FAV = [{"n": "Channel 292", "f": 6070, "m": "am"}, {"n": "Shannon Volmet", "f": 5505, "m": "usb"},
               {"n": "DCF77 Zeitzeichen", "f": 77.5, "m": "cw"}, {"n": "80 m Funkrunden", "f": 3700, "m": "lsb"},
               {"n": "40 m Amateurfunk", "f": 7130, "m": "lsb"}, {"n": "20 m Amateurfunk", "f": 14200, "m": "usb"},
               {"n": "CB-Funk Kanal 20", "f": 27205, "m": "am"}]
_lock = threading.RLock()


class Refused(Exception):
    """Empfaenger nimmt uns gerade nicht (voll, Passwort, Zeitlimit …)."""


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


# ======================= Empfaenger-Verzeichnis =======================
_dir = {"at": 0.0, "try": 0.0, "list": []}
_bad = {}                                      # Adresse -> gesperrt bis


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


def parse_list(txt):
    """kiwisdr_com.js -> [{u, host, port, n, loc, users, max, api, snr, lo, hi, off, ant, km, pos}]"""
    a, b = txt.find("["), txt.rfind("]")
    data = json.loads(re.sub(r",\s*([\]}])", r"\1", txt[a:b + 1]))
    here, out, seen = home(), [], set()
    for x in data:
        try:
            u = urllib.parse.urlsplit(str(x.get("url") or ""))
            if u.scheme not in ("http", "https") or not u.hostname or x.get("offline") == "yes" \
                    or x.get("status") not in ("active", None):
                continue
            port = u.port or (8073 if u.hostname.endswith(".proxy.kiwisdr.com") else 443 if u.scheme == "https" else 80)
            key = f"{u.hostname}:{port}"
            if key in seen:
                continue
            seen.add(key)
            g = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", x.get("gps") or "")]
            lo, _, hi = str(x.get("bands") or "0-30000000").split(",")[0].partition("-")
            off = _num(x.get("freq_offset"))
            snr = [_num(v) for v in str(x.get("snr") or "0").split(",")]
            out.append({"u": key, "host": u.hostname, "port": port, "tls": u.scheme == "https",
                        "n": " ".join(str(x.get("name") or key).split())[:90], "loc": str(x.get("loc") or "")[:60],
                        "users": int(_num(x.get("users"))), "max": int(_num(x.get("users_max"))),
                        "api": int(_num(x.get("ext_api"))), "snr": int(snr[-1]), "off": off,
                        "lo": _num(lo) / 1000 + off, "hi": min(_num(hi, 3e7) / 1000, FMAX) + off,
                        "ant": str(x.get("antenna") or "")[:100],
                        "km": int(_dist(here, g[:2])) if len(g) >= 2 else 99999,
                        "pos": g[:2] if len(g) >= 2 else None})
        except (ValueError, TypeError):
            continue
    return out


def receivers():
    with _lock:
        now = time.time()
        if now - _dir["at"] > 3600 and now - _dir["try"] > 60:
            _dir["try"] = now
            try:
                _dir["list"] = parse_list(_cached("empfaenger.js", LIST_URL, 3500).decode("utf-8", "replace"))
                _dir["at"] = now
            except Exception as e:
                if not _dir["list"]:
                    raise RuntimeError(f"Empfängerliste nicht erreichbar: {e}")
        return _dir["list"]


def usable(r, f):
    return r["api"] > 0 and r["lo"] <= f <= r["hi"] and r["users"] < r["max"]


def candidates(f):
    """Beste Empfaenger fuer „Automatisch“: guter Rauschabstand, nicht zu weit weg, Platz frei."""
    now = time.time()
    lst = [r for r in receivers() if usable(r, f) and r["km"] < 2500 and _bad.get(r["u"], 0) < now]
    return sorted(lst, key=lambda r: r["snr"] - r["km"] / 60, reverse=True)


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
    with _lock:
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
    out = []
    for f, (k, r) in sorted(best.items()):
        lang = ", ".join(_LANG.get(x, x) for x in r[6].split(",") if x)
        out.append({"f": f, "n": r[5], "l": lang, "c": r[4], "k": k})
    return out


# ======================= Ton: Sprachdaten -> MP3 =======================
class Audio:
    """Fortlaufender MP3-Strom. Kommt vom Empfaenger nichts (Verbindungsaufbau, Wechsel), laeuft Stille weiter, damit
    der Player nicht abbricht."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.rate = 0
        self.enc = None
        self.ring = collections.deque(maxlen=60)        # (Nr., Daten)
        self.n = 0
        self.last = time.monotonic()
        self.live = False                               # kommt gerade Ton vom Empfaenger?

    def _encoder(self, rate):
        if rate != self.rate or not self.enc:
            self.rate = rate
            e = lameenc.Encoder()
            e.set_bit_rate(OUT_KBPS)
            e.set_in_sample_rate(rate)
            e.set_out_sample_rate(OUT_RATE)
            e.set_channels(1)
            e.set_quality(5)
            try:
                e.silence()
            except AttributeError:
                pass
            self.enc = e

    def feed(self, pcm, rate, silence=False):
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


# ======================= Empfang =======================
def _dur(f):
    return f"{f:.2f}".rstrip("0").rstrip(".")


class Rx:
    """Ein Hoerer (= eine TV-App): haelt Empfaenger, Ton und Wasserfall."""

    def __init__(self, key):
        self.key = key
        self.f, self.m, self.h = 6070.0, "am", ""
        self.z, self.cf = 8, 6070.0
        self.audio = Audio()
        self.rows = collections.deque(maxlen=80)
        self.wn = 0
        self.rssi = None
        self.state, self.err = "start", ""
        self.rx = None                                  # Eintrag aus dem Verzeichnis
        self.no_wf = 0                                  # Automatik: so oft wegen fehlendem Wasserfall gewechselt
        self.wf_ok = None                               # None = noch offen, False = Empfaenger ohne freien Wasserfall
        self.listeners = 0
        self.want = time.time()
        self.closed = False
        self.snd = self.wfs = None
        self.kick = threading.Event()                   # neuer Empfaenger gewuenscht bzw. erneut versuchen
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._ticker, daemon=True).start()

    # --- von aussen ---
    def tune(self, f, m, h=None, z=None, cf=None):
        switch = h is not None and h != self.h
        retune = (f, m) != (self.f, self.m)
        self.f, self.m = f, m
        if h is not None:
            self.h = h
        view = (self.z, self.cf)
        if z is not None:
            self.z = z
        self.cf = cf if cf is not None else self.cf
        self.want = time.time()
        if self.rx and not self.rx["lo"] <= f <= self.rx["hi"]:
            switch = True
        if switch or self.state == "fehler":
            self.kick.set()
            self._drop()
        else:
            if retune:
                self._cmd(self.snd, self._mod())
            if view != (self.z, self.cf):
                self._cmd(self.wfs, self._zoom())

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
        return {"state": self.state, "err": self.err, "f": self.f, "m": self.m, "h": self.h, "z": self.z, "cf": self.cf,
                "span": FMAX_SPAN(r) / 2 ** self.z, "rssi": self.rssi, "wf": self.wf_ok,
                "rx": {"u": r["u"], "n": r["n"], "loc": r["loc"], "km": r["km"], "ant": r["ant"]} if r else None}

    # --- Verbindung ---
    def _base(self, f):
        return f - (self.rx or {}).get("off", 0)

    def _mod(self):
        lo, hi, d = MODES[self.m]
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
            if self.listeners <= 0 and time.time() - self.want > IDLE:
                self.close()

    def _run(self):
        fails = 0
        while not self.closed:
            self.kick.clear()
            self.rssi, self.wf_ok = None, None
            self.state = "verbinde"
            try:
                if self.h:
                    r = next((x for x in receivers() if x["u"] == self.h), None)
                    if not r:
                        raise Refused("Der Empfänger steht nicht mehr im Verzeichnis")
                    if not r["lo"] <= self.f <= r["hi"]:
                        raise Refused("Frequenz außerhalb des Bereichs dieses Empfängers")
                else:
                    r = next(iter(candidates(self.f)), None)
                    if not r:
                        raise Refused("Kein freier Empfänger für diese Frequenz")
            except Exception as e:
                self.rx = None
                self._failed(str(e))
                fails = 0
                continue
            self.rx = r
            t0, why = time.time(), ""
            try:
                self._listen(r)
            except Refused as e:
                why = str(e)
            except Exception as e:
                why = "Verbindung verloren" if self.state == "hoert" else f"nicht erreichbar ({type(e).__name__})"
            finally:
                self._drop()
                self.snd = self.wfs = None
            if self.closed or self.kick.is_set():
                fails = 0
                continue
            self.err = f"{r['n'][:40]}: {why}"
            fails = 0 if time.time() - t0 > 60 else fails + 1
            if not self.h:
                _bad[r["u"]] = time.time() + 900
            if fails >= (2 if self.h else 6):
                fails = 0
                self._failed(self.err)
            else:
                self.kick.wait(1.5 if self.h else 0.3)

    def _failed(self, msg):
        """Aufgeben, bis neu eingestellt wird."""
        self.state, self.err = "fehler", msg
        while not self.closed and not self.kick.wait(1):
            pass

    def _open(self, r, ts, kind):
        uri = f"{'wss' if r['tls'] else 'ws'}://{r['host']}:{r['port']}/{ts}/{kind}"
        for _ in range(3):
            try:
                ws = ws_connect(uri, open_timeout=8, close_timeout=1, ping_interval=None, compression=None,
                                max_size=1 << 20, user_agent_header=UA, proxy=PROXY)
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
            ka, n = 0.0, self.wn
            while not self.closed and not self.kick.is_set() and self.snd is snd:
                b = ws.recv(timeout=12 if self.wn > n else 5)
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
    """Gesamtbreite des Empfaengers in kHz (30 MHz, manche 32 MHz)."""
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
    if not 5 <= f <= FMAX:
        raise ValueError("Frequenz muss zwischen 5 und 32000 kHz liegen")
    if m not in MODES:
        raise ValueError("Unbekannte Betriebsart")
    return f, m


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
async def api_info(request: Request):
    """Fuer den Start der App: Favoriten, Baender, Betriebsarten."""
    _on(request)
    return {"fav": await _do(favs), "bands": BANDS, "modes": list(MODES)}


def _wo(r):
    return land(*r["pos"]) if r["pos"] else ("", "", "")


@router.get("/api/riffsdr/receivers")
async def api_receivers(request: Request, f: float = 6070, q: str = "", land: str = "", kont: str = ""):
    """Empfaenger, die f (kHz) koennen und Fremdprogramme zulassen – beste zuerst.
    Mit land (z. B. JP) oder kont (z. B. AS) zaehlt nur der Rauschabstand, sonst auch die Entfernung."""
    _on(request)

    def run():
        t, wahl = q.strip().lower(), land or kont
        lst = [r for r in receivers() if usable(r, f) and (not t or t in (r["n"] + " " + r["loc"]).lower())]
        if wahl:
            lst = [r for r in lst if _wo(r)[0 if land else 2] == wahl]
        lst.sort(key=lambda r: r["snr"] - (0 if wahl else r["km"] / 60), reverse=True)
        return [{**{k: r[k] for k in ("u", "n", "loc", "km", "snr", "users", "max", "ant")}, "land": _wo(r)[1]}
                for r in lst[:120 if wahl else 80]]
    return {"list": await _do(run)}


@router.get("/api/riffsdr/places")
async def api_places(request: Request, f: float = 6070):
    """Kontinente und Laender mit Zahl der freien Empfaenger fuer f (kHz)."""
    _on(request)

    def run():
        c = collections.Counter(_wo(r) for r in receivers() if usable(r, f))
        out = []
        for k, name in KONT.items():
            ls = [{"id": a, "n": n, "count": z} for (a, n, kk), z in c.items() if kk == k]
            if ls:
                ls.sort(key=lambda x: x["n"].translate(str.maketrans("ÄÖÜÅ", "AOUA")))
                out.append({"id": k, "n": name, "count": sum(x["count"] for x in ls), "lands": ls})
        return out
    return {"list": await _do(run)}


@router.get("/api/riffsdr/stations")
async def api_stations(request: Request, lo: float, hi: float):
    """Laut Sendeplan (EiBi) gerade auf Sendung zwischen lo und hi kHz."""
    _on(request)
    return {"list": (await _do(stations, lo, hi))[:400]}


@router.post("/api/riffsdr/tune")
async def api_tune(request: Request):
    """Einstellen {id, f, m, h?: Empfaenger oder "" = automatisch, z?: Zoom 0–14, cf?: Mitte des Wasserfalls,
    next?: true = anderen Empfaenger nehmen}. Startet den Empfang, wenn er noch nicht laeuft."""
    _on(request)
    d = await request.json()
    cid = _cid(d.get("id"))

    def run():
        f, m = check(d.get("f"), d.get("m"))
        z = max(0, min(WF_MAXZOOM, int(d["z"]))) if d.get("z") is not None else None
        cf = max(0.0, min(FMAX, float(d["cf"]))) if d.get("cf") is not None else None
        x = _session(cid)
        x.tune(f, m, str(d["h"] or "") if "h" in d else None, z, cf)
        if d.get("next"):
            x.next()
        return {"url": f"/riffsdr/{x.key}.mp3", **x.status()}
    return await _do(run)


@router.post("/api/riffsdr/stop")
async def api_stop(request: Request):
    _on(request)
    x = _session(_cid((await request.json()).get("id")), False)
    if x:
        await asyncio.to_thread(x.close)
    return {"ok": True}


@router.get("/api/riffsdr/live/{cid}")
async def api_live(cid: str, request: Request, n: int = 0):
    """Zustand + neue Wasserfall-Zeilen seit Nr. n (wartet bis 0,6 s darauf). Zeile: {lo: kHz links, z: Zoom, d: Base64
    mit 1024 Werten, dBm = Wert − 255}."""
    _on(request)
    x = _session(_cid(cid), False)
    if not x:
        return {"n": 0, "state": "aus", "rows": []}
    end = time.monotonic() + 0.6
    while x.wn - n < 3 and time.monotonic() < end and not x.closed:
        await asyncio.sleep(0.05)
    rows = [r for r in list(x.rows) if r[0] > n] if n <= x.wn else list(x.rows)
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
