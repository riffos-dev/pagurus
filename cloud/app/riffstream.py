# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""RiffStream (Plugin, RIFFSTREAM=1): Videos aus einem Ordner als lineares Fernsehprogramm – fuer die TV-App RiffStream.

- Jeder Unterordner ist ein Sender, Videos direkt im Hauptordner laufen auf dem Sender „RiffStream“. Nummern vorn im
  Ordnernamen („1 Filme“) legen nur die Reihenfolge fest.
- Das Programm steht im Voraus fest (HORIZON) und laeuft nach der Uhr weiter, auch wenn niemand zuschaut: Wer einschaltet,
  landet mitten in der Sendung, alle Fernseher zeigen dasselbe. Neue Dateien kommen nach der laufenden Sendung dazu.
- Folgen einer Serie (S01E02, 1x02, Staffel 1 Folge 2 …, siehe riffstream_names.py) laufen hintereinander in der richtigen
  Reihenfolge, der Rest wird gemischt. Wiederholt wird erst, wenn alles einmal gelaufen ist.
- Ausgeliefert wird die Datei selbst (mit Bereichsabfragen). Kann der Fernseher Ton oder Bild nicht, wandelt ffmpeg
  beim Abspielen um (?m=a nur den Ton, ?m=v auch das Bild).
Daten in data/riffstream/state/. Der Videoordner wird nie veraendert.
"""
import asyncio
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from core import DATA
from riffstream_names import parse

ENABLED = os.environ.get("RIFFSTREAM", "0").strip().lower() not in ("0", "false", "no", "nein", "off", "aus", "")
router = APIRouter()
DIR = DATA / "riffstream" / "state"
# Docker: der Ordner aus RIFFSTREAM_DIR haengt im Container unter RIFFSTREAM_PATH (docker-compose.riffstream.yml)
ROOT = Path(os.environ.get("RIFFSTREAM_PATH") or os.environ.get("RIFFSTREAM_DIR") or DATA / "riffstream" / "videos")
SHOWN = os.environ.get("RIFFSTREAM_DIR") or ("cloud/data/riffstream/videos" if os.environ.get("RIFFSTREAM_PATH") else str(ROOT))

EXT = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg", ".vob", ".wmv", ".flv",
       ".ogv", ".3gp", ".divx"}
# Zwischendateien laufender Downloads (yt-dlp/MeTube: x.f137.mp4, x.temp.mp4, x.part)
TEMP = re.compile(r"\.(f\d+[\w-]*|temp|part|tmp|crdownload)\.[^.]+$|^[.~]", re.I)
DIRECT = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".ts", ".m2ts", ".mts"}      # Behaelter, die der Player selbst liest
MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
        ".webm": "video/webm", ".ts": "video/mp2t", ".m2ts": "video/mp2t", ".mts": "video/mp2t"}
NO_VIDEO = {"mpeg4", "msmpeg4v1", "msmpeg4v2", "msmpeg4v3", "wmv1", "wmv2", "wmv3", "vc1", "mpeg1video", "mpeg2video", "flv1",
            "h263", "theora", "rv30", "rv40", "prores", "mjpeg"}                 # das kann kaum ein Fernseher-Decoder
HORIZON = 36 * 3600                              # so weit steht das Programm fest
BACK = 6 * 3600                                  # so lange bleibt Gelaufenes abrufbar (Pause, Zurueckspulen)
MAX_ITEMS = 1000
MIN_DUR = 5
SETTLE = 30                                      # s ohne Aenderung, dann gilt eine Datei als fertig kopiert
URL_S = 12 * 3600
MAX_CONV = 2                                     # gleichzeitige Bild-Umwandlungen
ORDERS = ("mix", "alt", "name", "random")
PLAN_V = 2                                       # steigt, wenn sich die Planung aendert: Programm einmal neu machen

_lock = threading.RLock()
_wake = threading.Event()
_index = {}                                      # Pfad -> {id, sz, mt, d, v, a, w, h, de, m, err, seen}
_plan = {}                                       # Sender-ID -> {rnd, done, items: [[Start, Dauer, Pfad, Runde]], past: […]}
_cfg = {}                                        # Sender-ID -> {order, off}
_st = {"scan": 0.0, "err": "", "todo": 0, "used": 0.0, "gone": False}
_key = b""
_conv = 0


# ======================= Dateien merken =======================
def _load(name, default):
    try:
        v = json.loads((DIR / name).read_text("utf-8"))
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def _save(name, v):
    DIR.mkdir(parents=True, exist_ok=True)
    t = DIR / (name + ".neu")
    t.write_text(json.dumps(v, ensure_ascii=False), "utf-8")
    t.replace(DIR / name)


def _init():
    global _key
    DIR.mkdir(parents=True, exist_ok=True)
    f = DIR / "schluessel"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    with _lock:
        _key = f.read_text().strip().encode()
        _index.update(_load("dateien.json", {}))
        _plan.update(_load("programm.json", {}))
        _cfg.update(_load("sender.json", {}))


# ======================= Namen =======================
def natkey(s):
    return [int(x) if n % 2 else x.casefold() for n, x in enumerate(re.split(r"(\d+)", s))]


def fid(path):
    return hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def title(path):
    n = parse(path)
    return n.t, n.sub


def channel_of(path):
    return path.split("/", 1)[0] if "/" in path else ""


def ch_name(ch):
    return re.sub(r"^\d+(?:\s*[-_.)]+\s*|\s+)(?=\S)", "", ch) or ch if ch else "RiffStream"


# ======================= Ordner einlesen =======================
def ffbin(name):
    from shutil import which
    return which(name)


def probe(p):
    """Laufzeit und Codecs mit ffprobe"""
    r = subprocess.run([ffbin("ffprobe") or "ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                       capture_output=True, timeout=90)
    try:
        j = json.loads(r.stdout or b"{}")
    except ValueError:
        j = {}
    vs = [s for s in j.get("streams", []) if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    au = [s for s in j.get("streams", []) if s.get("codec_type") == "audio"]
    if not vs:
        return {"err": "kein Bild gefunden" if j.get("streams") else "nicht lesbar"}
    v = vs[0]
    d = 0.0
    for x in (j.get("format") or {}).get("duration"), v.get("duration"):
        try:
            d = d or float(x)
        except (TypeError, ValueError):
            pass
    if d < MIN_DUR:
        return {"err": "Laufzeit unbekannt" if d <= 0 else "zu kurz"}
    c = v.get("codec_name") or ""
    lang = [((s.get("tags") or {}).get("language") or "").lower() for s in au]
    ten = c == "h264" and "10" in (v.get("pix_fmt") or "")
    mode = "v" if c in NO_VIDEO or ten or Path(str(p)).suffix.lower() not in DIRECT else ""
    return {"d": round(d, 2), "v": c, "a": au[0].get("codec_name", "") if au else "", "w": v.get("width") or 0,
            "h": v.get("height") or 0, "de": next((i for i, x in enumerate(lang) if x in ("ger", "deu", "de")), 0), "m": mode}


def walk():
    """{Pfad: (Groesse, Aenderung, letzte Beruehrung)} aller Videos; Fehler, wenn der Ordner nicht da ist"""
    if not ROOT.is_dir():
        raise OSError(f"Ordner {SHOWN} nicht gefunden")
    out, bad = {}, []

    def err(e):
        if Path(e.filename or "") == ROOT:
            raise OSError(f"Ordner {SHOWN} nicht lesbar: {e.strerror}")
        bad.append(e)
    for base, dirs, files in os.walk(ROOT, onerror=err):
        dirs[:] = [d for d in dirs if not d.startswith((".", "@", "_", "$")) and d.lower() not in ("lost+found", "system volume information")]
        rel = Path(base).relative_to(ROOT).as_posix()
        for f in files:
            if Path(f).suffix.lower() not in EXT or TEMP.search(f):
                continue
            p = Path(base) / f
            try:
                if p.is_symlink():
                    continue
                s = p.stat()
                f.encode("utf-8")
            except (OSError, UnicodeEncodeError):
                continue
            out[f if rel == "." else f"{rel}/{f}"] = (s.st_size, int(s.st_mtime), max(s.st_mtime, s.st_ctime))
    return out


def scan():
    """Ordner abgleichen, neue Dateien untersuchen, Programm nachziehen"""
    now = time.time()
    try:
        found = walk()
        _st.update(err="", gone=False)
    except OSError as e:
        _st.update(err=str(e), scan=now, gone=True)               # Programm behalten, bis der Ordner wieder da ist
        return
    with _lock:
        todo = []
        for p, (sz, mt, touched) in found.items():
            x = _index.get(p)
            if x and x["sz"] == sz and x["mt"] == mt:
                x["seen"] = now
            elif sz and not 0 <= now - touched < SETTLE:           # wird gerade noch kopiert: naechster Durchlauf
                todo.append((p, sz, mt))
        _st["todo"] = len(todo)
    replan(now)
    for n, (p, sz, mt) in enumerate(sorted(todo, key=lambda x: natkey(x[0])), 1):
        try:
            r = probe(ROOT / p)
        except (OSError, subprocess.SubprocessError) as e:
            r = {"err": "ffmpeg fehlt" if isinstance(e, FileNotFoundError) else "nicht lesbar"}
        with _lock:
            if r.get("err") != "ffmpeg fehlt":
                _index[p] = {"id": fid(p), "sz": sz, "mt": mt, "seen": time.time(), **r}
            else:
                _st["err"] = "ffmpeg fehlt – Plugin RiffStream neu installieren"
            _st["todo"] = len(todo) - n
        if n % 20 == 0:
            replan(time.time())
    replan(time.time())
    with _lock:
        for p in [p for p, x in _index.items() if now - x["seen"] > 7 * 86400 and p not in found]:
            del _index[p]                                          # eine Weile behalten: Platte kurz weg, nichts neu messen
        _st["scan"] = now
        _save("dateien.json", _index)


def library():
    """{Sender-ID: [Pfade]} – nur lesbare Videos, die noch da sind"""
    out = {}
    for p, x in _index.items():
        if x.get("d") and (ROOT / p).is_file():
            out.setdefault(channel_of(p), []).append(p)
    return out


# ======================= Programm =======================
def series(files):
    """{Datei: (Serie, Staffel, Folge)} – erkannte Folgen, dazu Unterordner mit durchnummerierten Dateien (01 …, 02 …)"""
    out, dirs = {}, {}
    for p in files:
        n = parse(p)
        if n.key:
            out[p] = (n.key, n.s or 999, n.e)                      # Staffel 0 = Extras: ans Ende
        elif p.count("/") > 1:
            dirs.setdefault(p.rsplit("/", 1)[0], []).append(p)
    for d, l in dirs.items():
        nr = [re.match(r"\d{1,3}(?=[ ._)-])", p.rsplit("/", 1)[1]) for p in l]
        if len(l) > 1 and all(nr) and len({int(m[0]) for m in nr}) == len(l):
            out.update({p: (d, 1, int(m[0])) for p, m in zip(l, nr)})
    return out


def single(files, ser):
    """Dieselbe Folge doppelt da (z. B. 720p und 1080p, gleich lang): nur die bessere senden"""
    best = {}
    for p in sorted(files, key=lambda p: (-_index[p].get("h", 0), natkey(p))):
        l = best.setdefault(ser.get(p) or p, [])
        if not any(abs(_index[p]["d"] - _index[q]["d"]) < 0.05 * _index[q]["d"] for q in l):
            l.append(p)
    return [p for l in best.values() for p in l]


def order(files, how, ser, last=""):
    """Reihenfolge fuer den Rest einer Runde. last = letzte geplante Sendung derselben Runde: ihre Serie laeuft weiter."""
    def pos(p):
        return (ser[p][1:] if p in ser else (0, 0)), natkey(p)
    if how == "name":
        return sorted(files, key=lambda p: (natkey(parse(p).t), *pos(p)))
    files = sorted(files, key=pos)
    if how == "random":
        random.shuffle(files)
        return files
    groups = {}
    for p in files:                                                # eine Serie bleibt zusammen, alles andere steht fuer sich
        groups.setdefault(ser[p][0] if p in ser else p, []).append(p)
    if how == "alt":                                               # Serien abwechselnd
        draw = [g for g, l in groups.items() for _ in l]
        random.shuffle(draw)
        its = {g: iter(l) for g, l in groups.items()}
        return [next(its[g]) for g in draw]
    units = list(groups)
    random.shuffle(units)
    if last in ser and ser[last][0] in groups:                     # angefangene Serie zu Ende bringen, dann Nachgeliefertes
        g = ser[last][0]
        units.remove(g)
        units.insert(0, g)
        groups[g] = [p for p in groups[g] if pos(p) > pos(last)] + [p for p in groups[g] if pos(p) <= pos(last)]
    return [p for g in units for p in groups[g]]


def advance(c, now):
    """Gelaufenes abhaken"""
    while c["items"] and c["items"][0][0] + c["items"][0][1] <= now:
        it = c["items"].pop(0)
        if it[3] != c["rnd"]:
            c["rnd"], c["done"] = it[3], []
        c["done"].append(it[2])
        c["past"].append(it)
    c["past"] = [i for i in c["past"] if i[0] + i[1] > now - BACK]


def extend(c, files, how, now):
    ser = series(files)
    files = single(files, ser)
    t = c["items"][-1][0] + c["items"][-1][1] if c["items"] else now
    rnd = max(c["items"][-1][3], c["rnd"]) if c["items"] else c["rnd"]
    used = {i[2] for i in c["items"] if i[3] == rnd} | (set(c["done"]) if rnd == c["rnd"] else set())
    while files and t < now + HORIZON and len(c["items"]) < MAX_ITEMS:
        rest = [p for p in files if p not in used]
        last = c["items"][-1] if c["items"] else (c["past"][-1] if c["past"] else (0, 0, "", -1))
        if not rest:
            rnd, used, rest = rnd + 1, set(), list(files)
        lst = order(rest, how, ser, last[2] if last[3] == rnd else "")
        if len(lst) > 1 and lst[0] == last[2]:                     # nicht zweimal hintereinander dasselbe
            lst.append(lst.pop(0))
        for p in lst:
            if t >= now + HORIZON or len(c["items"]) >= MAX_ITEMS:
                break
            d = _index[p]["d"]
            c["items"].append([round(t, 2), d, p, rnd])
            used.add(p)
            t += d


def replan(now, force=None):
    """Programm aller Sender fortschreiben. Aendert sich der Bestand, bleibt die laufende Sendung, danach wird neu geplant."""
    with _lock:
        lib = library()
        for ch in [c for c in _plan if c not in lib]:
            del _plan[ch]
        for ch, files in lib.items():
            c = _plan.setdefault(ch, {"rnd": 0, "done": [], "items": [], "past": [], "files": "", "v": PLAN_V})
            sig = hashlib.sha256("\n".join(f"{p}|{_index[p]['d']}" for p in sorted(files)).encode()).hexdigest()[:16]
            advance(c, now)
            fresh = force == ch or c.get("v") != PLAN_V            # neue Runde: Serien beginnen mit der ersten Folge
            if fresh:
                c["rnd"], c["done"], c["v"] = max([c["rnd"]] + [i[3] for i in c["items"]]) + 1, [], PLAN_V
            if sig != c["files"] or fresh:
                have = set(files)
                c["items"] = [i for i in c["items"][:1] if i[0] <= now and i[2] in have and _index[i[2]]["d"] == i[1]]
                c["past"] = [i for i in c["past"] if i[2] in have]
                c["done"] = [p for p in c["done"] if p in have]
                c["files"] = sig
            extend(c, files, (_cfg.get(ch) or {}).get("order", "mix"), now)
        _save("programm.json", _plan)


def channels(all_=False):
    lst = sorted(_plan, key=lambda c: (c == "", natkey(c)))        # lose Dateien zuletzt
    return [c for c in lst if all_ or not (_cfg.get(c) or {}).get("off")]


def sign(i, exp):
    return hmac.new(_key, f"{i}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def item(it, now):
    s, d, p, _ = it
    x = _index[p]
    t, sub = title(p)
    exp = int(max(now, s + d) + URL_S)
    return {"s": s, "d": d, "t": t, "sub": sub, "m": x.get("m", ""), "h": x.get("h", 0), "u": f"/riffstream/{x['id']}/{exp}/{sign(x['id'], exp)}"}


def programme(hours, back=0.0):
    now = time.time()
    _st["used"] = now
    with _lock:
        for c in _plan.values():
            advance(c, now)
            if not c["items"]:
                _wake.set()
        out = []
        for nr, ch in enumerate([] if _st["gone"] else channels(), 1):
            c = _plan[ch]
            lst = [i for i in c["past"] if i[0] + i[1] > now - back * 3600] if back else []
            lst += [i for n, i in enumerate(c["items"]) if n < 3 or i[0] < now + hours * 3600]
            out.append({"id": ch, "nr": nr, "n": ch_name(ch), "items": [item(i, now) for i in lst[:400]]})
    return {"now": time.time(), "err": _st["err"], "todo": _st["todo"], "folder": SHOWN, "channels": out}


def overview():
    with _lock:
        lib, now = library(), time.time()
        chs = []
        for ch in channels(True):
            fs, c = lib.get(ch, []), _plan[ch]
            advance(c, now)
            chs.append({"id": ch, "n": ch_name(ch), "count": len(fs), "dur": sum(_index[p]["d"] for p in fs),
                        "order": (_cfg.get(ch) or {}).get("order", "mix"), "off": bool((_cfg.get(ch) or {}).get("off")),
                        "conv": sum(1 for p in fs if _index[p]["m"]),
                        "next": [{"s": i[0], "d": i[1], "t": title(i[2])[0], "sub": title(i[2])[1]} for i in c["items"][:12]]})
        bad = [{"f": p, "err": x["err"]} for p, x in sorted(_index.items()) if x.get("err") and (ROOT / p).is_file()]
    return {"folder": SHOWN, "err": _st["err"], "todo": _st["todo"], "scan": _st["scan"], "now": now, "channels": chs,
            "bad": bad[:50], "nbad": len(bad)}


def set_channel(ch, d):
    with _lock:
        if ch not in _plan:
            raise ValueError("Sender unbekannt")
        c = dict(_cfg.get(ch) or {})
        if "order" in d:
            if d["order"] not in ORDERS:
                raise ValueError("Reihenfolge: mix, alt, name oder random")
            c["order"] = d["order"]
        if "off" in d:
            c["off"] = bool(d["off"])
        _cfg[ch] = c
        _save("sender.json", _cfg)
        if "order" in d or d.get("new"):
            replan(time.time(), force=ch)


# ======================= Schleife =======================
def _loop():
    at = 0.0
    while True:
        try:
            now = time.time()
            if _wake.is_set() or now - at > (60 if now - _st["used"] < 600 else 300):
                _wake.clear()
                scan()
                at = time.time()
            elif not _st["gone"]:
                replan(now)
        except Exception as e:                                     # Schleife muss weiterlaufen
            _st["err"] = f"Abgleich fehlgeschlagen: {e}"
        _wake.wait(60)


def start():
    if ENABLED:
        _init()
        threading.Thread(target=_loop, daemon=True, name="riffstream").start()


# ======================= Schnittstelle =======================
def _on(request, admin=False):
    if not ENABLED:
        raise HTTPException(404, "RiffStream ist nicht installiert (Cloud → Einstellungen → Plugins)")
    if admin and request.state.user["role"] != "admin":
        raise HTTPException(403, "Keine Berechtigung")


@router.get("/api/riffstream")
def api_programme(request: Request, h: float = 6, back: float = 0):
    """Sender mit laufender und kommenden Sendungen (h Stunden voraus, back Stunden zurueck). Zeiten in Unix-Sekunden,
    now = Uhr der Cloud. m: "" = Datei direkt abspielbar, "v" = nur umgewandelt (?m=v&t=Sekunde)."""
    _on(request)
    return programme(max(0.0, min(36.0, h)), max(0.0, min(6.0, back)))


@router.get("/api/riffstream/overview")
def api_overview(request: Request):
    _on(request)
    return overview()


@router.post("/api/riffstream/channel")
async def api_channel(request: Request):
    """Sender einstellen: {id, order?: mix|alt|name|random, off?: bool, new?: true = neu wuerfeln}"""
    _on(request, True)
    d = await request.json()
    try:
        await asyncio.to_thread(set_channel, str(d.get("id") or ""), d)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return await asyncio.to_thread(overview)


@router.post("/api/riffstream/scan")
def api_scan(request: Request):
    _on(request)
    _wake.set()
    return {"ok": True}


def command(p, x, mode, t):
    """ffmpeg-Aufruf: Matroska auf die Standardausgabe, ab Sekunde t"""
    c = [ffbin("ffmpeg") or "ffmpeg", "-v", "error", "-nostdin"]
    if t > 0:
        if mode == "a":
            c.append("-noaccurate_seek")                           # Bild startet am Schluesselbild, der Ton dann auch
        c += ["-ss", f"{t:.2f}"]
    c += ["-i", str(p), "-map", "0:V:0", "-map", f"0:a:{x['de']}?", "-sn", "-dn"]
    if mode == "a":
        c += ["-c:v", "copy"]
    else:
        c += ["-vf", "yadif=deint=interlaced,scale='min(1280,iw)':-2", "-c:v", "libx264", "-preset", "superfast", "-crf", "22",
              "-maxrate", "6M", "-bufsize", "12M", "-pix_fmt", "yuv420p", "-g", "100", "-threads", "3"]
    return c + ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-f", "matroska", "pipe:1"]


class Convert(StreamingResponse):
    """Ausgabe von ffmpeg. Beendet ffmpeg, sobald die Antwort endet – auch wenn der Fernseher einfach umschaltet
    (der Generator allein wuerde dann erst irgendwann aufgeraeumt)."""

    def __init__(self, cmd, heavy):
        self.cmd, self.heavy, self.proc = cmd, heavy, None
        super().__init__(self._read(), media_type="video/x-matroska", headers={"Cache-Control": "no-store"})

    async def _read(self):
        self.proc = await asyncio.create_subprocess_exec(*self.cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        while b := await self.proc.stdout.read(256 * 1024):
            yield b

    async def __call__(self, scope, receive, send):
        global _conv
        _conv += self.heavy
        try:
            await super().__call__(scope, receive, send)
        finally:
            _conv -= self.heavy
            if self.proc and self.proc.returncode is None:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass


def convert(p, x, mode, t):
    if mode == "v" and _conv >= MAX_CONV:
        raise HTTPException(503, f"Es laufen schon {MAX_CONV} Umwandlungen")
    nice = ffbin("nice")                                           # Haussteuerung geht vor
    return Convert(([nice, "-n", "15"] if nice else []) + command(p, x, mode, t), mode == "v")


@router.api_route("/riffstream/{i}/{exp}/{sig}", methods=["GET", "HEAD"])
async def media(i: str, exp: int, sig: str, request: Request, m: str = "", t: float = 0):
    """Das Video (ohne Anmeldung, die Adresse ist unterschrieben und laeuft ab)."""
    _on(request)
    if not hmac.compare_digest(sig.encode(), sign(i, exp).encode()) or exp < time.time():
        raise HTTPException(403, "Adresse ungültig oder abgelaufen")
    with _lock:
        p, x = next(((p, x) for p, x in _index.items() if x["id"] == i and x.get("d")), (None, None))
    if not p or not (ROOT / p).is_file():
        raise HTTPException(404, "Video ist nicht mehr da")
    if m in ("a", "v") and request.method == "GET":
        return convert(ROOT / p, x, m, max(0.0, min(x["d"], t)))
    return FileResponse(ROOT / p, media_type=MIME.get(Path(p).suffix.lower(), "application/octet-stream"))
