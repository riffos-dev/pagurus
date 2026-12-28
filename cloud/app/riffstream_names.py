# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""RiffStream: aus Datei- und Ordnernamen lesbare Titel machen und Serien, Staffel und Folge erkennen.

    parse("Serien/Der.Unsichtbare.S01E04.Hokuspokus.German.1080p.mkv")
      -> Name(t="Der Unsichtbare", sub="Staffel 1, Folge 4 · Hokuspokus", key="derunsichtbare", s=1, e=4)
key/s/e sind leer, wenn das Video keine Folge ist.
"""
import re
import unicodedata
from collections import namedtuple
from functools import lru_cache

Name = namedtuple("Name", "t sub key s e")

# yt-dlp ersetzt in Dateinamen verbotene Zeichen durch breite Gegenstuecke
_WIDE = str.maketrans({"：": ":", "？": "?", "＂": '"', "｜": "|", "＊": "*", "＜": "<", "＞": ">", "⧸": "/", "⧹": "\\", "\u00a0": " "})
_SEP = r"[ ._-]*"
_B, _E = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
# Technisches: ab hier gehoert nichts mehr zum Titel
_JUNK = re.compile(r"[ ._(\[-]+(?:2160p|1080[pi]|720[pi]|576[pi]|540p|480p|360p|4k|uhd|u?hdtv\w*|dvd(?:rip|scr|-?r)|blu-?ray|bdrip|brrip|web-?dl"
                   r"|web-?hd|web-?rip|satrip|dvbrip|[xh][ .]?26[45]|hevc|avc|xvid|divx|remux|hdr10\+?|10bit|e?ac3|dts(?:-?hd)?|ddp?5[ .]?1)"
                   + _E + r".*$", re.I)
# Mediathek-Downloads: „2026-12-01_ZDF_Reihe - Titel__http_fhd_deu_TV_Ton“
_MEDIATHEK = re.compile(r"[ _.-]+(?:https?|hls|rtmpe?|dash)[ _]+(?:u?hd|fhd|sd|hq|lq|xl|\d+p?)(?:[ _].*)?$", re.I)
_DATE = re.compile(r"^(?:(?:19|20)\d\d[-_.](?:0\d|1[0-2])[-_.][0-3]\d|(?:19|20)\d\d(?:0\d|1[0-2])[0-3]\d)(?:[ _-]+\d{1,2}[-_:]\d\d(?:[-_:]\d\d)?)?[ _-]+(?=\S)")
_SENDER = re.compile(r"^(?:das erste|ard(?:[- ]?alpha)?|zdf(?:[- ]?(?:neo|info|kultur|tivi))?|3sat|arte(?:[ .]?(?:de|fr))?|br(?: fernsehen)?|hr|mdr|ndr|rbb"
                     r"|sr|swr|wdr|one|funk|kika|phoenix|orf(?: ?\d)?|srf(?: \w+)?|dw|servus ?tv)(?=[ :-]|$)[ :-]*", re.I)
_THEMA = re.compile(r"(?:spiel|kino|fernseh)?filme?\b|highlights?|kino\b|movies?|mediathek|sendung(?:en)?$|serien?$|doku(?:s|mentationen)?$", re.I)
_LANG = re.compile(r"(?:[ ._-]+(?:german|deutsch|ger|deu|dl|ml|dubbed|subbed|uncut|unrated|extended|remastered|repack|proper|internal|complete"
                   r"|fs|ws|multi))+$", re.I)
_YTID = re.compile(r"\s*\[[A-Za-z0-9_-]{11}\]$")

_NUM = r"(\d{1,3})(?!\d)"
_MORE = r"(?:" + _SEP + r"(?:E|EP|-E?|\+E?)(\d{1,3})(?![\dp]))?"             # Doppelfolge S01E01E02, S01E01-02
_FOLGE = r"(?:folgen?|episoden?|episodes?|ep|flg|fo|teil|part|kapitel|chapter|tl)"
_BOTH = [re.compile(x, re.I) for x in (
    _B + r"S(\d{1,2})[ ._/-]*(?:EP|E|F)[ ._]?" + _NUM + _MORE,                # S01E02, s1 e2, S01_E02, S01/E02
    _B + r"(?:staffel|season|series|st)" + _SEP + r"(\d{1,2})[ ,;:._/-]*" + _FOLGE + _SEP + _NUM + "()",
    _B + r"(\d{1,2})\." + _SEP + r"staffel[ ,;:._/-]*(?:" + _FOLGE + _SEP + r")?" + _NUM + r"(?:\." + _SEP + r"folge)?()",
    r"(?<![\dA-Za-z])(\d{1,2})x(\d{2,3})(?![\dA-Za-z])()")]
_ONE = [re.compile(x, re.I) for x in (
    _B + r"(?:folge|episode|epi?|flg|kapitel|chapter)" + _SEP + _NUM,
    _B + r"(\d{1,3})\." + _SEP + r"(?:folge|episode|teil)" + _E,
    _B + r"(?:teil|part)" + _SEP + _NUM,
    r"(?:^|[-._][ ]?)E(\d{2,3})" + _E,
    r"[(\[](\d{1,2})[ ]?(?:/|_|-|von|of)[ ]?\d{1,2}[)\]]",                    # (2/3), als Dateiname (2_3)
    r"(?<=\S)[ ]?\((\d{1,2})\)$")]
_GROUP = re.compile(r"^\[[^\]]{2,20}\][ _]*(?=\S)")                   # [Gruppe] Serie - 05 [1080p]
_DIR_S = re.compile(_B + r"(?:staffel|season|series)" + _SEP + r"(\d{1,2})" + _E + "|" + _B + r"S(\d{1,2})" + _E + "|" + _B + r"(\d{1,2})\." + _SEP + "staffel" + _E, re.I)
_YEAR = re.compile(r"[ ._]*[(\[]?(?<!\d)(?:19|20)\d\d[)\]]?$")


def norm(s):
    s = unicodedata.normalize("NFKD", s.casefold().replace("ß", "ss"))
    return "".join(c for c in s if c.isalnum())


def _spaces(n):
    """Punkte und Unterstriche als Leerzeichen, wenn der Name keine echten hat"""
    if " " not in n:
        n = re.sub(r"(?<!\d)[._]+|[._]+(?!\d)|_+|(?<=\d)[.](?=\d{3,4}(?!\d))", " ", n)
    return re.sub(r"\s+", " ", n.replace("_", " ")).strip()


def _trim(s):
    s = re.sub(r"[(\[{]\s*[)\]}]", "", s).strip(" -–.,;:|_/")
    for a, b in ("()", "[]"):                                      # halbe Klammer vom Abschneiden
        if s.count(a) > s.count(b):
            s = (s.rstrip()[:-1] if s.rstrip().endswith(a) else s + b)
        elif s.count(b) > s.count(a) and s.startswith(b):
            s = s[1:]
    return re.sub(r"\s+", " ", s).strip(" -–,;:|_/")


def _mediathek(n):
    """Datum, Sender und Rubrik vorn weg: „2026-12-01 ZDF Spielfilm-Highlights - James Bond 007 - Goldfinger“"""
    had = bool(_MEDIATHEK.search(n))
    n = _MEDIATHEK.sub("", n)
    if had or _DATE.match(n):
        n = re.sub(r"\s+", " ", re.sub(r"\((\d{1,2})_(\d{1,2})\)", r"(\1/\2)", n).replace("_", " "))
    cut = _DATE.sub("", n) or n
    m = _SENDER.match(cut)
    if not (m and (had or cut != n)):
        return cut if had else n
    parts = [p for p in re.split(r"\s+-\s+", cut[m.end():]) if p.strip()]
    if len(parts) > 1:
        a, b = norm(parts[0]), norm(" ".join(parts[1:]))
        if a in b or _THEMA.search(parts[0]):
            parts = parts[1:]
    return " - ".join(parts) or cut


def _clean(n, tech=False):
    """Rest eines Namens ohne Technik; tech: sicher eine Aufnahme/ein Release, dann auch Sprache am Ende weg"""
    dotted = " " not in n and ("." in n or "_" in n)
    k = _JUNK.sub("", n)
    tech = tech or dotted or k != n
    if tech:
        l = _LANG.sub("", k)
        k = l if _trim(l) else ""
    return _trim(_spaces(k)), tech


def _episode(n):
    """(Staffel oder None, Folge, letzte Folge oder None, Anfang, Ende) oder None"""
    for r in _BOTH:
        if m := r.search(n):
            last = int(m[3]) if m[3] and int(m[2]) < int(m[3]) <= int(m[2]) + 9 else None
            return int(m[1]), int(m[2]), last, m.start(), m.end()
    for r in _ONE:
        if m := r.search(n):
            return None, int(m[1]), None, m.start(), m.end()
    return None


def _season(folder):
    """(Staffel, Serienname davor) aus einem Ordnernamen"""
    m = _DIR_S.search(folder)
    return (int(m[1] or m[2] or m[3]), _clean(folder[:m.start()], True)[0]) if m else (None, "")


def _title(s):
    return s[:1].upper() + s[1:] if s == s.lower() else s


@lru_cache(maxsize=8192)
def parse(path):
    parts = [p.translate(_WIDE) for p in path.split("/")]          # erst teilen: aus ⧸ wird ein echtes /
    raw, dirs, ch = parts[-1], parts[1:-1], parts[0] if len(parts) > 1 else ""
    n = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", raw)
    n = _YTID.sub("", n)
    group = _GROUP.match(n)
    n = _mediathek(_GROUP.sub("", n))
    ep = _episode(n)
    if group and not ep and (m := re.search(r"[ _]-[ _](\d{2,3})(?:v\d)?(?=$|[ _]*[(\[])", n)):
        ep = (None, int(m[1]), None, m.start(), m.end())
    season, dname = None, ""
    for d in reversed(dirs):                                       # Staffelordner, auch „Serie Staffel 2“
        season, dname = _season(d)
        if season is not None:
            i = dirs.index(d)
            dname = dname or (_clean(dirs[i - 1], True)[0] if i else "")
            break
    if ep is None and season is not None and not _episode(dirs[-1]):
        if m := re.match(r"(\d{1,3})(?:[ ._)-]+|$)", n):             # Staffel 1/03 Titel.mkv
            ep = (None, int(m[1]), None, 0, m.end())
    # Ordner je Folge mit ordentlichem Namen, Datei nur ein Kuerzel (xyz-s01e04.mkv)
    if dirs and (dep := _episode(dirs[-1])) and dep[0] is not None:
        short = len(norm(n[:ep[3]])) < 6 or n[:ep[3]].islower() if ep else True
        if short and norm(dirs[-1][:dep[3]]):
            n, ep = dirs[-1], dep

    if ep:
        s, e, last, a, b = ep
        serie, rest = _clean(n[:a], True)[0], _clean(n[b:], True)[0]
        if not rest and " - " in serie and n[:b].endswith((")", "]")) or n[b:b + 1] in (")", "]") and not rest and " - " in serie:
            serie, rest = serie.split(" - ", 1)                    # Mediathek: Serie - Titel der Folge (S02/E05)
        if s is None and season is None and not serie and not dirs:
            serie = _spaces(re.sub(r"^\d+[ ._)-]+(?=\S)", "", ch))   # „Folge 5.mp4“ direkt im Sender
        if s is None and serie.isdigit() and dirs:                 # „01 - Kapitel 1“ im Serienordner
            serie = ""
        if not serie:
            serie = dname or (_clean(dirs[-1])[0] if dirs and season is None else "")
        s = s if s is not None else season
        what = (f"Staffel {s}, " if s is not None else "") + ("Teil " if re.match(r"\s*(?:teil|part|[(\[])", n[a:b], re.I) and s is None else "Folge ")
        what += f"{e}" + (f" + {last}" if last == e + 1 else f" bis {last}" if last else "")
        rest = "" if norm(rest) == norm(serie) else rest
        sub = what + (f" · {_title(rest)}" if rest else "")
        key = norm(_YEAR.sub("", serie) or serie)
        if serie:
            return Name(_title(serie), sub, key, s if s is not None else 1, e)
        return Name(sub, "", "", None, None)

    t, tech = _clean(n)
    if tech and (y := _YEAR.sub("", t)) and _trim(y):
        t = _trim(y)
    t = _title(t or _spaces(n) or raw)
    # Unterordner nur zeigen, wenn er etwas Neues sagt
    folder = _clean(dirs[-1])[0] if dirs and season is None else dname
    f, others = norm(_mediathek(folder)), (norm(t), norm(ch))
    if len(f) < 3 or any(f in o or (len(o) > 4 and o in f) for o in others):
        folder = ""
    return Name(t, folder, "", None, None)
