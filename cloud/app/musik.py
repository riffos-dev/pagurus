# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Musik-Fernbedienung: Musik aus Navidrome, Internetradio und HEOS-Favoriten auf einem Ziel abspielen.

Bedient wird von der Musik-Fernbedienung (RiffOS pagurus-musik-8048s070, 7"-Display) ueber eine Wandtafel
(/wd/<schluessel>/musik…, kein Login, Schluessel in der Adresse bzw. Tafel an die IP gebunden).

Ziele
- denon-<MAC>  Denon-/Marantz-Receiver (denon.py): Titel laufen ueber HEOS „play_stream“ (eine Adresse je Titel,
               die Warteschlange fuehrt die Cloud: endet ein Titel, startet sie den naechsten), Radio ebenso,
               HEOS-Favoriten ueber play_preset. Lautstaerke/Ein/Eingang wie in denon.py.
- cast-<IP>    Google-Cast-Lautsprecher (Nest Audio/Mini, Chromecast, „Chromecast built-in“; cast.py): Titel und
               Radio per Default Media Receiver, Ende eines Titels meldet das Geraet (IDLE/FINISHED). Geraete per IP
               in der Einstellung musik.cast [{ip, n}] (Suche ueber Port 8009).
- upnp-<IP>    Netzwerkplayer UPnP/DLNA (Raspberry Pi mit moOde/Volumio, WiiM …; dlna.py): Titel im Original (FLAC)
               per SetAVTransportURI, Ende per GetTransportInfo (STOPPED), Suchlauf per Seek. Einstellung musik.upnp.
- tafel-<ID>   Tablet mit Tuerspion-App und Radio-Seite (Tafel-Einstellung radio): die Cloud legt Befehle in den
               Zustand der Tafel (door_state → mcmd), tuer.html fuehrt sie in der App aus und meldet den Zustand
               zurueck (POST /wd/<tok>/musik/rep). Ganze Titel (Ende erkennen) ab Tuerspion-App 1.3.3.

Navidrome (Subsonic-API, Token-Anmeldung): Einstellung musik {nd_url, nd_user, nd_pass}. Titel werden als MP3
(320 kbit/s, Navidrome wandelt FLAC um) gestreamt, das koennen HEOS und die Tablets sicher.
Radio: Senderlogo als Cover, der laufende Titel kommt aus dem Stream (icy.py).
Cover: /wd/<tok>/musik/cover.jpg – von der Cloud verkleinert (Baseline-JPEG fuer den Dekoder im ESP32).
"""
import hashlib
import io
import json
import os
import random
import re
import secrets
import socket
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import atv
import cast
import dlna
import icy
from core import q, set_setting, setting

ENABLED = os.environ.get("MUSIK", "1").strip().lower() not in ("0", "false", "no", "off", "aus")
UA = "RiffOS-Cloud/1.0"
PAGE = 60                      # Eintraege je Listen-Seite
MAX_QUEUE = 500
_lock = threading.RLock()
_wake = threading.Event()
PL = {}                        # Ziel -> Abspielzustand (Warteschlange der Cloud)
TAB = {}                       # tafel-<id> -> letzter Bericht des Tablets {state, url, name, title, vol, bt, err, at}
CMD = {}                       # Tafel-ID -> {"n": Zaehler, "c": [Befehle]} fuer tuer.html
_img = {}                      # Cover-Schluessel -> Adresse (HEOS/Radio-Logos)
_cover = {}                    # (schluessel, groesse) -> (zeit, jpeg)
_nd_cache = {}                 # (art, id) -> (zeit, daten)
VER = [0]                      # Aenderungszaehler fuer das Long-Polling der Fernbedienung


def bump():
    VER[0] += 1
    _wake.set()


def cfg():
    c = setting("musik") or {}
    c.setdefault("nd_url", "")
    c.setdefault("nd_user", "")
    c.setdefault("nd_pass", "")
    c.setdefault("sel", {})             # Tafel-ID -> gewaehltes Ziel
    c.setdefault("cast", [])            # Google-Cast-Geraete [{ip, n}]
    c.setdefault("upnp", [])            # UPnP/DLNA-Player [{ip, n}]
    return c


def _save(c):
    set_setting("musik", c)


# ======================= Navidrome (Subsonic) =======================
class NdError(RuntimeError):
    pass


def nd_ok():
    c = cfg()
    return bool(c["nd_url"] and c["nd_user"] and c["nd_pass"])


def _nd_params(c):
    salt = secrets.token_hex(6)
    return {"u": c["nd_user"], "t": hashlib.md5((c["nd_pass"] + salt).encode()).hexdigest(), "s": salt,
            "v": "1.16.1", "c": "riffos", "f": "json"}


def _nd_url(path, **kw):
    c = cfg()
    if not (c["nd_url"] and c["nd_user"] and c["nd_pass"]):
        raise NdError("Navidrome ist nicht eingerichtet (Multimedia → Musikquellen)")
    p = _nd_params(c)
    p.update({k: v for k, v in kw.items() if v is not None})
    return c["nd_url"].rstrip("/") + "/rest/" + path + "?" + urllib.parse.urlencode(p)


def nd(path, ttl=0, **kw):
    key = (path, json.dumps(kw, sort_keys=True))
    hit = _nd_cache.get(key)
    if ttl and hit and time.time() - hit[0] < ttl:
        return hit[1]
    req = urllib.request.Request(_nd_url(path, **kw), headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.load(r).get("subsonic-response") or {}
    except Exception as e:
        raise NdError(f"Navidrome nicht erreichbar: {e}")
    if d.get("status") != "ok":
        raise NdError("Navidrome: " + str((d.get("error") or {}).get("message") or "Fehler"))
    if ttl:
        _nd_cache[key] = (time.time(), d)
    return d


def stream_url(song_id, offset=0, raw=False):
    """MP3 320 (alle Ziele) – raw=True: Originaldatei (FLAC) fuer Netzwerkplayer."""
    if raw:
        return _nd_url("stream", id=song_id, format="raw").replace("&f=json", "")
    kw = {"timeOffset": int(offset)} if offset else {}
    # estimateContentLength: Navidrome schickt sonst beim Umwandeln keine Laenge (chunked) – HEOS bricht da sofort ab
    return _nd_url("stream", id=song_id, format="mp3", maxBitRate=320, estimateContentLength="true",
                   **kw).replace("&f=json", "")


def _song(s):
    return {"id": s.get("id"), "t": s.get("title") or "", "a": s.get("artist") or "", "al": s.get("album") or "",
            "c": s.get("coverArt") or s.get("albumId") or "", "d": int(s.get("duration") or 0),
            "x": (s.get("suffix") or "").lower()}


# ---------- vollstaendige LPs und Einzeltitel ----------
# Aus Wiedergabelisten geladene Titel bringen je ein Album mit nur einem oder wenigen Titeln mit. Unter „Alben“ stehen
# darum nur vollstaendige LPs, der Rest als Titelliste unter „Einzeltitel“. Navidrome kennt die Gesamttitelzahl nicht,
# also zaehlen die Titelnummern je CD.
LP_MIN = 4                      # weniger Titel: Single
LP_GAPS = 3                     # so viele Titel duerfen fehlen (und hoechstens ein Fuenftel)
_lib = {"sig": None, "at": 0, "lps": [], "singles": {}, "v": 0}      # singles: Fassung -> Titel (die letzten drei)
_lib_lock = threading.Lock()


def is_lp(name, songs):
    """songs: Subsonic-Titel eines Albums."""
    if len(songs) < LP_MIN:
        return False
    nr = {(int(s.get("discNumber") or 1), int(s.get("track") or 0)) for s in songs}
    if all(t == 0 for _, t in nr):                      # ganz ohne Titelnummern: nur benannte Sammlungen
        return bool(name) and "unknown album" not in name.lower()
    if any(t == 0 for _, t in nr):
        return False
    discs = {d for d, _ in nr}
    if max(discs) != len(discs):                        # eine CD fehlt ganz
        return False
    want = sum(max(t for d2, t in nr if d2 == d) for d in discs)
    gaps = want - len(nr)
    return gaps <= LP_GAPS and gaps * 5 <= want


def _lib_build(sig):
    albums, songs, off = [], {}, 0
    while True:
        r = nd("getAlbumList2", type="alphabeticalByName", size=500, offset=off).get("albumList2", {}).get("album") or []
        albums += r
        off += 500
        if len(r) < 500:
            break
    off = 0
    while True:
        r = (nd("search3", query="", artistCount=0, albumCount=0, songCount=500, songOffset=off).get("searchResult3")
             or {}).get("song") or []
        for s in r:
            songs.setdefault(s.get("albumId") or "", []).append(s)
        off += 500
        if len(r) < 500:
            break
    have, want = sum(len(x) for x in songs.values()), sum(int(a.get("songCount") or 0) for a in albums)
    # lieber nicht trennen als Titel verlieren; etwas Luft, weil songCount auch fehlende Dateien mitzaehlt, die Navidrome
    # sich nach dem Verschieben noch merkt (bei Daniel 6733 von 6923)
    if have < want * 0.9:
        raise NdError(f"Titelliste unvollständig ({have} von {want})")
    lps = [a for a in albums if is_lp(a.get("name") or "", songs.get(a["id"]) or [])]
    ids = {a["id"] for a in lps}
    single = [_song(s) for aid, l in songs.items() if aid not in ids for s in l]
    single.sort(key=lambda s: (_sort_key(s["t"]), s["a"].lower()))
    v = _lib["v"] + 1
    keep = {k: x for k, x in _lib["singles"].items() if k > v - 3}
    keep[v] = single
    _lib.update(sig=sig, at=time.time(), lps=lps, singles=keep, v=v)
    print(f"Musik: {len(lps)} vollständige Alben, {len(single)} Einzeltitel", flush=True)


_ARTIKEL = re.compile(r"^(the|el|la|los|las|le|les|os|as|o|a)\s+")       # wie Navidrome und die Buchstabenleiste der App


def _sort_key(t):
    t = "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if not unicodedata.combining(c))
    t = _ARTIKEL.sub("", re.sub(r"^[^\w]+|^_+", "", t))
    return (not t[:1].isalpha(), t)


def lib():
    """Aufteilung der Bibliothek; baut sie neu, wenn Navidrome etwas Neues eingelesen hat."""
    st = nd("getScanStatus", ttl=60).get("scanStatus") or {}
    sig = (st.get("count"), st.get("lastScan"))
    if _lib["v"] and (st.get("scanning") or sig == _lib["sig"]) and time.time() - _lib["at"] < 6 * 3600:
        return _lib
    if _lib["v"]:                                       # alten Stand sofort zeigen, neuen im Hintergrund holen
        if _lib_lock.acquire(blocking=False):
            def run():
                try:
                    _lib_build(sig)
                except Exception as e:
                    print("Musik: Alben ordnen", e, flush=True)
                finally:
                    _lib_lock.release()
            threading.Thread(target=run, daemon=True).start()
        return _lib
    with _lib_lock:
        if not _lib["v"]:
            _lib_build(sig)
    return _lib


def singles(aid=""):
    """Einzeltitel zur ID „singles“ bzw. „singles@<Fassung>“ (Nummern bleiben gueltig, auch wenn neu eingelesen wurde)."""
    li = lib()
    v = aid.partition("@")[2]
    return li["singles"].get(int(v) if v.isdigit() else 0) or li["singles"][li["v"]]


def window(songs, i):
    """Sehr lange Listen erst ab dem gewaehlten Titel: (titel, start, versatz)."""
    i = max(0, min(int(i or 0), max(0, len(songs) - 1)))
    if len(songs) <= MAX_QUEUE:
        return songs, i, 0
    return songs[i:i + MAX_QUEUE], 0, i


def album_songs(aid):
    """Titel eines Albums – oder einer Wiedergabeliste (ID „pl:<id>“) bzw. der Einzeltitel („singles“); die Anzeige
    behandelt beide wie ein Album."""
    if aid.split("@")[0] == "singles":
        return singles(aid), {"name": "Einzeltitel", "artist": ""}
    if aid.startswith("pl:"):
        pl = nd("getPlaylist", ttl=30, id=aid[3:]).get("playlist") or {}
        al = {"name": pl.get("name") or "Wiedergabeliste", "artist": "", "coverArt": pl.get("coverArt") or ""}
        return [_song(s) for s in pl.get("entry") or []][:MAX_QUEUE], al
    al = nd("getAlbum", ttl=300, id=aid).get("album") or {}
    return [_song(s) for s in al.get("song") or []], al


def artist_songs(arid):
    ar = nd("getArtist", ttl=300, id=arid).get("artist") or {}
    out = []
    for a in ar.get("album") or []:
        out += album_songs(a["id"])[0]
        if len(out) >= MAX_QUEUE:
            break
    return out[:MAX_QUEUE]


def random_songs(n=100):
    return [_song(s) for s in (nd("getRandomSongs", size=n).get("randomSongs") or {}).get("song") or []]


# ======================= Ziele =======================
def _denon():
    try:
        import denon
        return denon if denon.ENABLED else None
    except Exception:
        return None


def targets():
    out = []
    dn = _denon()
    if dn:
        c = dn.cfg()
        rows = {r["id"]: r for r in q("SELECT id, name, room, online FROM devices WHERE id LIKE 'denon-%'")}
        for mac, d in c["devices"].items():
            if mac in c["ignore"]:
                continue
            r = rows.get(dn.dev_id(mac))
            name = (r and r["name"]) or d.get("model") or "Receiver"
            room = (r and r["room"]) or ""
            out.append({"id": dn.dev_id(mac), "n": name, "r": room, "k": "denon", "on": bool(r and r["online"])})
    for x in cfg()["cast"]:
        st = cast.status(x["ip"])
        out.append({"id": cast_id(x["ip"]), "n": x.get("n") or x["ip"], "r": x.get("r") or "", "k": "cast",
                    "on": st.get("ok", False) or not st.get("err")})
    for x in cfg()["upnp"]:
        out.append({"id": "upnp-" + x["ip"].replace(".", "-"), "n": x.get("n") or x["ip"], "r": "", "k": "upnp",
                    "on": not _UPST.get(x["ip"], {}).get("err")})
    for p in q("SELECT id, name, kind, cfg FROM panels ORDER BY name"):
        if (p["kind"] or "") == "aussen":
            continue
        try:
            pc = json.loads(p["cfg"] or "{}")
        except ValueError:
            pc = {}
        if pc.get("radio"):
            rep = TAB.get(f"tafel-{p['id']}") or {}
            out.append({"id": f"tafel-{p['id']}", "n": p["name"], "r": "", "k": "tafel",
                        "on": time.time() - rep.get("at", 0) < 90, "bt": rep.get("bt") or ""})
    return out


def cast_id(ip):
    return "cast-" + ip.replace(".", "-")


def cast_ip(tid):
    return tid[5:].replace("-", ".")


_UPST = {}                     # ip -> letzter Status des UPnP-Players


def upnp_ip(tid):
    return tid[5:].replace("-", ".")


def _up_status(ip, fresh=False):
    st = _UPST.get(ip)
    if fresh or not st or time.time() - st.get("at", 0) > 3:
        st = dlna.status(ip)
        st["at"] = time.time()
        _UPST[ip] = st
    return st


def _atv(ip):
    """Cast-Geraet mit gekoppelter Android-TV-Fernbedienung (Hauptlautstaerke per Tasten)?"""
    return any(x["ip"] == ip and x.get("atv") for x in cfg()["cast"])


def selected(pid):
    c = cfg()
    ts = targets()
    t = c["sel"].get(str(pid))
    if not any(x["id"] == t for x in ts):
        t = ts[0]["id"] if ts else ""
    return t, ts


def select(pid, tid):
    if not any(x["id"] == tid for x in targets()):
        raise ValueError("Unbekanntes Ziel")
    with _lock:
        c = cfg()
        c["sel"][str(pid)] = tid
        _save(c)
    bump()


def _dev_status(dev):
    r = q("SELECT status, online, name FROM devices WHERE id=?", (dev,), one=True)
    return (json.loads(r["status"] or "{}"), bool(r["online"]), r["name"]) if r else ({}, False, "")


# ======================= Abspielen =======================
def _pl(tid):
    return PL.setdefault(tid, {"mode": None, "queue": [], "i": 0, "t0": 0, "paused_at": 0, "paused": 0.0,
                               "seen_play": False, "fp": None, "fails": 0, "radio": None, "err": ""})


def _img_key(url):
    if not url:
        return ""
    k = "u" + hashlib.md5(url.encode()).hexdigest()[:12]
    _img[k] = url
    return k


def _heos_np(d):
    """Rohdaten von HEOS: Spielzustand und was laeuft."""
    dn = _denon()
    mac = d["mac"]
    pid = dn._pid(mac, d)
    a, b = dn._heos(d["ip"], f"heos://player/get_play_state?pid={pid}", f"heos://player/get_now_playing_media?pid={pid}")
    return dn._msg(a).get("state"), b.get("payload") or {}


def _fp(m):
    # Nur die Medien-ID: bei Titeln liest HEOS nach ein paar Sekunden die Tags der Datei und aendert „song“
    # (vorher „Url Stream“) – das ist kein anderer Titel.
    if m.get("mid"):
        return "mid|" + str(m["mid"])
    return str(m.get("song") or "") + "|" + str(m.get("station") or "")


def _denon_dev(tid):
    dn = _denon()
    if not dn:
        raise RuntimeError("Denon ist abgeschaltet")
    mac, d = dn._dev(tid)
    return dn, mac, dict(d, mac=mac)


def _play_url(tid, url, name, once, meta=None):
    """Eine Adresse auf dem Ziel abspielen (Titel: once=True). meta: {t, a, al, img} fuer Cast-Anzeige."""
    if tid.startswith("upnp-"):
        m = meta or {}
        dlna.play(upnp_ip(tid), url, m.get("t") or name or "", m.get("a") or "", m.get("al") or "", m.get("img") or "",
                  m.get("mime") or "audio/mpeg", int(m.get("d") or 0))
        return
    if tid.startswith("cast-"):
        m = meta or {}
        cast.play(cast_ip(tid), url, m.get("t") or name or "", m.get("a") or "", m.get("al") or "", m.get("img") or "",
                  live=not once)
        return
    if tid.startswith("denon-"):
        dn, mac, d = _denon_dev(tid)
        st, _, _ = _dev_status(tid)
        if not st.get("output"):
            dn._cmd(d, "PWON")
            time.sleep(1.5)
        pid = dn._pid(mac, d)
        r = dn._heos(d["ip"], f"heos://browse/play_stream?pid={pid}&url={_heos_enc(url)}", timeout=8)[0]
        if (r.get("heos") or {}).get("result") != "success":
            raise RuntimeError("HEOS: " + str(dn._msg(r).get("text") or (r.get("heos") or {}).get("message") or "Fehler"))
        dn._set_net_as(mac, None)
        dn._wake.set()
    elif tid.startswith("tafel-"):
        _tab_cmd(tid, {"a": "play", "u": url, "n": name or "", "once": bool(once)})
    else:
        raise ValueError("Unbekanntes Ziel")


# ======================= Weiterleitung fuer HEOS =======================
# HEOS (Denon/Marantz) spielt Adressen mit Abfrageteil (?u=…&t=…&s=…) nicht zuverlaessig – Radio-Adressen ohne
# „?“ laufen, Navidrome-Adressen nicht. Der Receiver bekommt deshalb eine kurze Cloud-Adresse
# /musik/hs/<Schluessel>.<Endung>, die Cloud reicht den Navidrome-Stream durch (mit Range/Laenge).
_relay = {}                     # Schluessel -> (Navidrome-Adresse, gueltig bis)
RELAY_TTL = 12 * 3600


def relay_url(url, ext="mp3"):
    import fwmirror
    base = fwmirror.base_url()
    if not base:
        return url
    now = time.time()
    for k in [k for k, v in _relay.items() if v[1] < now]:
        _relay.pop(k, None)
    k = secrets.token_urlsafe(12)
    _relay[k] = (url, now + RELAY_TTL)
    return f"{base}/musik/hs/{k}.{(ext or 'mp3').lower()}"


def relay_target(name):
    v = _relay.get(str(name).split(".", 1)[0])
    return v[0] if v and v[1] > time.time() else None


def _heos_enc(v):
    """HEOS CLI: in Werten nur & = % maskieren (Spezifikation), der Rest bleibt wie er ist."""
    return str(v).replace("%", "%25").replace("&", "%26").replace("=", "%3D")


def _tab_cmd(tid, c):
    pid = int(tid.split("-", 1)[1])
    with _lock:
        x = CMD.setdefault(pid, {"n": 0, "c": []})
        x["n"] = max(x["n"] + 1, int(time.time() * 10))     # steigt auch ueber Neustarts der Cloud
        c["k"] = x["n"]
        x["c"] = (x["c"] + [c])[-5:]          # door_state traegt die Befehle -> Hash aendert sich -> Long-Poll kommt


def _tab_max(tid):
    """Hoechste Lautstaerke des Tablets (Multimedia → Geraete)."""
    import panel
    import radio
    r = q("SELECT * FROM panels WHERE id=?", (int(tid.split("-", 1)[1]),), one=True)
    return radio.view(panel.inner_cfg(r) if r else {})["vm"]


def tab_cmds(pid):
    """Fuer door_state: Befehle an diese Tafel (tuer.html fuehrt die mit k > zuletzt ausgefuehrt aus)."""
    x = CMD.get(pid)
    return {"n": x["n"], "c": x["c"]} if x else None


def _start_track(tid, p, offset=0):
    """Titel p["i"] starten; offset = ab Sekunde (Suchlauf: Navidrome wandelt ab dort um, timeOffset)."""
    s = p["queue"][p["i"]]
    p.update(t0=time.time() - offset, ts=time.time(), paused_at=0, paused=0.0, seen_play=False, fp=None, err="")
    up = tid.startswith("upnp-")
    raw = up or (tid.startswith("denon-") and not offset)   # Receiver: Originaldatei (FLAC/MP3/AAC, mit Laenge)
    img = _nd_url("getCoverArt", id=s["c"], size=500).replace("&f=json", "") \
        if s.get("c") and (tid.startswith("cast-") or up) else ""
    meta = {"t": s["t"], "a": s["a"], "al": s["al"], "img": img, "d": s.get("d") or 0,
            "mime": dlna.MIME.get(s.get("x") or "", "audio/mpeg")}
    url = stream_url(s["id"], 0 if up else offset, raw=raw)
    if tid.startswith("denon-"):
        url = relay_url(url, (s.get("x") or "mp3") if raw else "mp3")
    _play_url(tid, url, f"{s['a']} – {s['t']}" if s["a"] else s["t"], True, meta)
    if up and offset:                                   # Original-Datei: am Player selbst spulen
        for _ in range(20):
            if _up_status(upnp_ip(tid), True).get("state") == "PLAYING":
                break
            time.sleep(0.25)
        try:
            dlna.seek(upnp_ip(tid), offset)
        except Exception as e:
            print("Musik: Seek", tid, e, flush=True)
    bump()


def play_queue(tid, songs, start=0, shuffle=False):
    songs = [s for s in songs if s.get("id")][:MAX_QUEUE]
    if not songs:
        raise ValueError("Keine Titel gefunden")
    if shuffle:
        random.shuffle(songs)
        start = 0
    with _lock:
        p = _pl(tid)
        p.update(mode="queue", queue=songs, i=max(0, min(int(start), len(songs) - 1)), radio=None, fails=0)
        _start_track(tid, p)


def play_radio(tid, sender):
    with _lock:
        p = _pl(tid)
        p.update(mode="radio", queue=[], i=0, radio=sender, t0=time.time(), ts=time.time(), seen_play=False, fp=None, err="",
                 paused_at=0, paused=0.0)
        _play_url(tid, sender["u"], sender.get("n") or "Radio", False, {"t": sender.get("n") or "Radio", "img": sender.get("i") or ""})
    bump()


def _station(tid, lst=None):
    """Sender, der auf dem Ziel laeuft – auch wenn die Cloud ihn nicht (mehr) als eigenen fuehrt (Neustart, am Tablet
    gestartet): an der Adresse erkannt. None = kein bekannter Sender."""
    import radio
    p = _pl(tid)
    if p["mode"] == "radio" and p["radio"]:
        return p["radio"]
    if p["mode"]:
        return None
    if tid.startswith("cast-"):
        c = cast.status(cast_ip(tid))
        u = c.get("url") if c.get("ours") else ""
    elif tid.startswith("tafel-"):
        r = TAB.get(tid) or {}
        u = r.get("url") if r.get("state") in ("laeuft", "verbindet", "pause") else ""
    else:
        u = ""
    return next((x for x in (lst or []) + radio.common() if x["u"] == u), None) if u else None


def _radio_step(tid, n, pnl):
    """Weiter/Zurueck beim Radio: naechster bzw. voriger Sender der Liste, am Ende wieder von vorn."""
    import radio
    lists = [radio_list(pnl)]
    if tid.startswith("tafel-"):
        try:
            lists.append(radio.sender(radio._panel(int(tid[6:]))[1]))
        except (LookupError, ValueError):
            pass
    s = _station(tid, [x for y in lists for x in y])
    if not s:
        return False
    for lst in lists:                       # die Liste nehmen, in der der Sender steht
        i = next((k for k, x in enumerate(lst) if x["u"] == s["u"]), None)
        if i is not None:
            play_radio(tid, lst[(i + n) % len(lst)])
            return True
    if not lists[0]:
        return False
    play_radio(tid, lists[0][0 if n > 0 else -1])
    return True


def _step(tid, n):
    with _lock:
        p = _pl(tid)
        if p["mode"] != "queue":
            return False
        if n < 0 and time.time() - p["t0"] - p["paused"] > 5:        # zurueck: erst an den Anfang des Titels
            n = 0
        j = p["i"] + n
        if j < 0:
            j = 0
        if j >= len(p["queue"]):
            p["mode"] = None
            _stop(tid)
            bump()
            return True
        p["i"] = j
        _start_track(tid, p)
        return True


def _stop(tid):
    if tid.startswith("denon-"):
        dn, mac, d = _denon_dev(tid)
        dn._heos(d["ip"], f"heos://player/set_play_state?pid={dn._pid(mac, d)}&state=stop")
    elif tid.startswith("cast-"):
        cast.stop(cast_ip(tid))
    elif tid.startswith("upnp-"):
        dlna.stop(upnp_ip(tid))
    else:
        _tab_cmd(tid, {"a": "stop"})


def _pause(tid, on):
    p = _pl(tid)
    if tid.startswith("denon-"):
        dn, mac, d = _denon_dev(tid)
        if p["mode"] == "radio" and not on:          # Radio nach Pause neu verbinden (sonst alter Puffer)
            return play_radio(tid, p["radio"])
        dn._heos(d["ip"], f"heos://player/set_play_state?pid={dn._pid(mac, d)}&state={'pause' if on else 'play'}")
        dn._wake.set()
    elif tid.startswith("cast-"):
        if p["mode"] == "radio" and not on:
            return play_radio(tid, p["radio"])
        (cast.pause if on else cast.resume)(cast_ip(tid))
    elif tid.startswith("upnp-"):
        if p["mode"] == "radio" and not on:
            return play_radio(tid, p["radio"])
        (dlna.pause if on else dlna.resume)(upnp_ip(tid))
        _UPST.pop(upnp_ip(tid), None)
    else:
        if p["mode"] == "radio" and not on:
            return play_radio(tid, p["radio"])
        _tab_cmd(tid, {"a": "pause" if on else "resume"})
        if on:
            TAB.setdefault(tid, {})["state"] = "pause"
    if on and not p["paused_at"]:
        p["paused_at"] = time.time()
    elif not on and p["paused_at"]:
        p["paused"] += time.time() - p["paused_at"]
        p["paused_at"] = 0
    bump()


# ======================= Feine Lautstaerke am Google-TV-Streamer =======================
# Der Streamer kennt nur wenige Stufen (meist 15, also rund 7 %). Dazwischen senkt die Cloud die Lautstaerke des
# eigenen Cast-Streams ab: Stufe aufgerundet, Rest als Daempfung nach der ueblichen Android-Kennlinie.
FINE_STEP = 2
_fine = {}                     # ip -> (Prozent, Stufe), zuletzt so eingestellt


def _curve_db(pct):
    """Daempfung in dB der Android-Standardkennlinie fuer Medien (Prozent der Stufen)."""
    pts = ((0, -64.0), (1, -58.0), (20, -40.0), (60, -17.0), (100, 0.0))
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if pct <= x1:
            return y0 + (y1 - y0) * (pct - x0) / (x1 - x0)
    return 0.0


def _fine_split(pct, mx):
    """Prozent -> (Stufe, Stream-Lautstaerke in %)."""
    pct = max(0, min(100, int(pct)))
    lvl = -(-pct * mx // 100)
    return lvl, 100 if not lvl else max(1, round(100 * 10 ** ((_curve_db(pct) - _curve_db(lvl * 100 / mx)) / 20)))


def _fine_ok(c):
    return bool(c.get("ours")) and c.get("vctl") == "fixed"


def _atv_vol(ip):
    """(angezeigte Prozent, Stufen, stumm) oder None."""
    v = atv.volume_info(ip) or {}
    if not v.get("max"):
        return None
    lvl, mx = int(v.get("level") or 0), int(v["max"])
    f = _fine.get(ip)
    if f and (f[1] == lvl or atv.busy(ip)):
        return f[0], mx, bool(v.get("muted"))
    return round(lvl * 100 / mx), mx, bool(v.get("muted"))


def _set_fine(ip, pct):
    cur = _atv_vol(ip)
    if not cur or not _fine_ok(cast.status(ip)):
        _fine.pop(ip, None)
        return atv.set_volume(ip, pct)
    mx = cur[1]
    pct = max(0, min(100, int(pct)))
    lvl, stream = _fine_split(pct, mx)
    have = int((atv.volume_info(ip) or {}).get("level") or 0)
    _fine[ip] = (pct, lvl)
    if lvl == have and not atv.busy(ip):
        cast.volume(ip, stream)
    elif lvl > have:                       # erst den Stream senken, dann die Stufe hoch: kein lauter Sprung
        cast.volume(ip, stream)
        atv.set_volume(ip, lvl * 100 / mx)
    else:
        atv.set_volume(ip, lvl * 100 / mx, lambda: cast.volume(ip, stream))


# ======================= Zustand fuer die Anzeige =======================
def now(tid):
    """Was auf dem Ziel laeuft: {power, vol, vmax, mute, input, inputs, state, src, t, a, al, cover, d, pos, i, n}"""
    p = _pl(tid)
    o = {"id": tid, "state": "stop", "src": "", "t": "", "a": "", "al": "", "cover": "", "d": 0, "pos": 0}
    if tid.startswith("denon-"):
        st, online, name = _dev_status(tid)
        dn = _denon()
        c = dn.cfg() if dn else {"max_vol": 70}
        o.update(online=online, power=bool(st.get("output")), vol=st.get("volume"), vmax=c["max_vol"],
                 mute=bool(st.get("mute")), input=st.get("input") or "", step=1,
                 inputs=[list(x) for x in (dn.INPUTS if dn else [])])
        h = st.get("heos") or {}
        if o["power"] and st.get("input") == "NET":
            o["state"] = h.get("state") or "stop"
            if p["mode"] == "queue" and p["queue"]:
                s = p["queue"][p["i"]]
                o.update(src="Navidrome", t=s["t"], a=s["a"], al=s["al"], cover="n" + s["c"] if s["c"] else "",
                         d=s["d"], i=p["i"] + 1, n=len(p["queue"]))
            elif p["mode"] == "radio" and p["radio"]:
                o.update(src="Radio", t=p["radio"].get("n") or "Radio", a=h.get("title") or "",
                         cover=_img_key(p["radio"].get("i") or h.get("image") or ""))
                if o["a"] == o["t"] or "rest/stream" in o["a"] or o["a"].startswith("http"):
                    o["a"] = ""
            else:
                o.update(src="HEOS", t=h.get("title") or "", cover=_img_key(h.get("image") or ""))
                t = o["t"]
                if " – " in t:
                    a, _, t2 = t.partition(" – ")
                    o.update(a=a, t=t2)
        elif o["power"]:
            o.update(src="Eingang", t=dict(dn.INPUTS).get(st.get("input"), st.get("input") or "") if dn else "",
                     state="input")
        else:
            o["state"] = "off"
    elif tid.startswith("cast-"):
        ip = cast_ip(tid)
        try:
            cast.dev(ip)
        except Exception as e:
            o["err"] = str(e)[:120]
        c = cast.status(ip)
        o.update(online=c.get("ok", False), power=True, vol=c.get("vol"), vmax=100, mute=bool(c.get("mute")),
                 input="", inputs=[], step=2)
        if _atv(ip):
            v = _atv_vol(ip)
            if v:
                fine = _fine_ok(c)
                o.update(vol=v[0] if fine else round(int((atv.volume_info(ip) or {}).get("level") or 0) * 100 / v[1]),
                         mute=v[2], step=FINE_STEP if fine else max(1, round(100 / v[1])))
        o["state"] = {"PLAYING": "play", "BUFFERING": "play", "PAUSED": "pause"}.get(c.get("state"), "stop") \
            if c.get("ours") else "stop"
        if p["mode"] == "queue" and p["queue"]:
            s = p["queue"][p["i"]]
            o.update(src="Navidrome", t=s["t"], a=s["a"], al=s["al"], cover="n" + s["c"] if s["c"] else "",
                     d=s["d"], i=p["i"] + 1, n=len(p["queue"]))
        elif p["mode"] == "radio" and p["radio"]:
            o.update(src="Radio", t=p["radio"].get("n") or "Radio", cover=_img_key(p["radio"].get("i") or ""))
        elif c.get("app") and not c.get("ours"):
            o.update(src=c["app"], t=c["app"], state="input")
        elif c.get("ours") and c.get("title"):
            s = _station(tid)                # z. B. nach einem Neustart der Cloud: unser Sender laeuft noch
            if s:
                o.update(src="Radio", t=s.get("n") or "Radio", cover=_img_key(s.get("i") or ""))
            else:
                o.update(src="Cast", t=c["title"], a=c.get("artist") or "", cover=_img_key(c.get("image") or ""))
    elif tid.startswith("upnp-"):
        c = _up_status(upnp_ip(tid))
        o.update(online=c.get("ok", False), power=True, vol=c.get("vol"), vmax=100, mute=bool(c.get("mute")),
                 input="", inputs=[], step=2)
        o["state"] = {"PLAYING": "play", "TRANSITIONING": "play", "PAUSED_PLAYBACK": "pause"}.get(c.get("state"), "stop")
        if not c.get("ok"):
            o["err"] = c.get("err") or "Player nicht erreichbar"
        if p["mode"] == "queue" and p["queue"]:
            s = p["queue"][p["i"]]
            o.update(src="Navidrome" + (" · " + s["x"].upper() if s.get("x") else ""), t=s["t"], a=s["a"], al=s["al"],
                     cover="n" + s["c"] if s["c"] else "", d=s["d"], i=p["i"] + 1, n=len(p["queue"]))
        elif p["mode"] == "radio" and p["radio"]:
            o.update(src="Radio", t=p["radio"].get("n") or "Radio", cover=_img_key(p["radio"].get("i") or ""))
    elif tid.startswith("tafel-"):
        r = TAB.get(tid) or {}
        o.update(online=time.time() - r.get("at", 0) < 90, power=True, vol=r.get("vol"), vmax=_tab_max(tid), mute=False,
                 input="", inputs=[], step=2, bt=r.get("bt") or "")
        s0 = r.get("state") or "aus"
        o["state"] = {"laeuft": "play", "verbindet": "play", "pause": "pause", "fehler": "stop", "ende": "stop"}.get(s0, "stop")
        if r.get("err") and s0 == "fehler":
            o["err"] = r["err"]
        if p["mode"] == "queue" and p["queue"]:
            s = p["queue"][p["i"]]
            o.update(src="Navidrome", t=s["t"], a=s["a"], al=s["al"], cover="n" + s["c"] if s["c"] else "",
                     d=s["d"], i=p["i"] + 1, n=len(p["queue"]))
        elif r.get("name") or r.get("url"):
            sen = p["radio"] if p["mode"] == "radio" and p["radio"] else {}
            o.update(src="Radio", t=r.get("name") or sen.get("n") or "Radio", a=r.get("title") or "",
                     cover=_img_key(sen.get("i") or ""))
    if p["mode"] == "queue" and o["state"] in ("play", "pause") and tid.startswith("upnp-") \
            and _UPST.get(upnp_ip(tid), {}).get("pos"):
        o["pos"] = int(_UPST[upnp_ip(tid)]["pos"])           # Player kennt die echte Position
    elif p["mode"] == "queue" and o["state"] in ("play", "pause"):
        ref = p["paused_at"] or time.time()
        o["pos"] = max(0, int(ref - p["t0"] - p["paused"]))
        if o["d"]:
            o["pos"] = min(o["pos"], o["d"])
    if o["src"] == "Radio" and o["state"] == "play":          # laufender Titel aus dem Stream
        u = (_station(tid) or {}).get("u") or (TAB.get(tid) or {}).get("url")
        o["a"] = icy.title(u) or o["a"]
    if p["err"]:
        o["err"] = p["err"]
    return o


def state(pnl):
    tid, ts = selected(pnl["id"])
    o = {"name": pnl["name"], "control": bool(pnl["control"]), "targets": ts, "sel": tid, "nd": nd_ok(),
         "radio": bool(radio_list(pnl))}
    if tid:
        try:
            o["now"] = now(tid)
        except Exception as e:
            o["now"] = {"id": tid, "err": str(e)[:160]}
    return o


def state_hash(o):
    x = dict(o)
    n = dict(x.get("now") or {})
    n.pop("pos", None)               # Position zaehlt die Anzeige selbst weiter
    x["now"] = n
    return hashlib.md5(json.dumps(x, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def radio_list(pnl):
    import panel
    import radio
    return radio.sender(panel.inner_cfg(pnl) or {})


# ======================= Bedienung =======================
def act(pnl, a, v=None, extra=None, tid=None):
    """tid: Ziel vorgeben (Reiter Multimedia), sonst das an der Tafel gewaehlte."""
    extra = extra or {}
    if a == "target":
        return select(pnl["id"], str(v))
    if tid is None:
        tid, _ = selected(pnl["id"])
    elif not any(x["id"] == tid for x in targets()):
        raise ValueError("Unbekanntes Ziel")
    if not tid:
        raise ValueError("Kein Ziel – Denon einbinden oder an einer Tafel Radio einschalten")
    p = _pl(tid)
    dn = _denon()
    isd = tid.startswith("denon-")
    if a in ("vol", "step", "mute", "power", "input"):
        if isd:
            if a == "power":
                dn.switch(tid, bool(v) if v is not None else None)
            elif a == "vol":
                dn.set_av(tid, {"volume": int(v)})
            elif a == "step":
                dn.set_av(tid, {"step": 1 if int(v) > 0 else -1})
            elif a == "mute":
                dn.set_av(tid, {"mute": bool(v)})
            else:
                p["mode"] = None
                dn.set_av(tid, {"input": str(v)})
        elif tid.startswith("upnp-"):
            ip = upnp_ip(tid)
            if a == "vol":
                dlna.volume(ip, int(v))
            elif a == "step":
                cur = _up_status(ip, True).get("vol")
                dlna.volume(ip, max(0, min(100, int(cur if cur is not None else 30) + (2 if int(v) > 0 else -2))))
            elif a == "mute":
                dlna.volume(ip, muted=bool(int(v)) if str(v).isdigit() else bool(v))
            elif a == "power" and not v:
                p["mode"] = None
                dlna.stop(ip)
            _UPST.pop(ip, None)
        elif tid.startswith("cast-"):
            ip = cast_ip(tid)
            if _atv(ip) and a in ("vol", "step", "mute"):
                if a == "vol":
                    _set_fine(ip, int(v))
                elif a == "step" and _fine_ok(cast.status(ip)) and _atv_vol(ip):
                    _set_fine(ip, _atv_vol(ip)[0] + (FINE_STEP if int(v) > 0 else -FINE_STEP))
                elif a == "step":
                    atv.key(ip, "VOLUME_UP" if int(v) > 0 else "VOLUME_DOWN")
                else:
                    atv.key(ip, "VOLUME_MUTE")
                if a != "vol":
                    time.sleep(0.3)
            elif a == "vol":
                cast.volume(ip, int(v))
            elif a == "step":
                cur = cast.status(ip).get("vol")
                cast.volume(ip, max(0, min(100, int(cur if cur is not None else 30) + (2 if int(v) > 0 else -2))))
            elif a == "mute":
                cast.volume(ip, muted=bool(int(v)) if str(v).isdigit() else bool(v))
            elif a == "power" and not v:
                p["mode"] = None
                cast.stop(ip)
        else:
            r = TAB.setdefault(tid, {})
            top = _tab_max(tid)
            if a == "vol":
                r["vol"] = max(0, min(top, int(v)))
            elif a == "step":
                r["vol"] = max(0, min(top, int(r["vol"] if r.get("vol") is not None else 50) + (2 if int(v) > 0 else -2)))
            else:
                return bump()
            _tab_cmd(tid, {"a": "vol", "v": r["vol"]})
        return bump()
    if a == "toggle":
        st = now(tid)["state"]
        a = "pause" if st == "play" else "play"
    if a == "play":
        if p["mode"] in ("queue", "radio") and now(tid)["state"] == "pause":
            return _pause(tid, False)
        if p["mode"] == "queue" and p["queue"]:
            return _start_track(tid, p)
        if p["mode"] == "radio" and p["radio"]:
            return play_radio(tid, p["radio"])
        if isd:
            dn.set_av(tid, {"heos": "play"})
            return bump()
        return _pause(tid, False)
    if a == "pause":
        return _pause(tid, True)
    if a == "stop":
        p["mode"] = None
        _stop(tid)
        return bump()
    if a in ("next", "prev"):
        n = 1 if a == "next" else -1
        if _step(tid, n) or _radio_step(tid, n, pnl):
            return
        if isd:
            dn.set_av(tid, {"heos": a})
        return bump()
    if a == "fav":
        if not isd:
            raise ValueError("HEOS-Favoriten gibt es nur am Receiver")
        p["mode"] = None
        st, _, _ = _dev_status(tid)
        if not st.get("output"):
            dn.switch(tid, True)
            time.sleep(1.5)
        dn.set_av(tid, {"preset": int(v)})
        return bump()
    if a == "radio":
        lst = radio_list(pnl)
        i = int(v)
        if not 0 <= i < len(lst):
            raise ValueError("Sender unbekannt")
        return play_radio(tid, lst[i])
    if a == "album":
        songs, _ = album_songs(str(v))
        if extra.get("shuffle"):
            return play_queue(tid, random.sample(songs, min(len(songs), MAX_QUEUE)), 0, False)
        songs, i, _ = window(songs, extra.get("i"))
        return play_queue(tid, songs, i, False)
    if a == "artist":
        return play_queue(tid, artist_songs(str(v)), 0, True)
    if a == "random":
        return play_queue(tid, random_songs(100), 0, False)
    if a == "song":                          # einzelner Titel aus einer Suche
        s = nd("getSong", id=str(v)).get("song") or {}
        return play_queue(tid, [_song(s)], 0, False)
    if a == "seek":                          # Suchlauf: Titel ab Sekunde v neu starten
        with _lock:
            if p["mode"] != "queue" or not p["queue"]:
                raise ValueError("Spulen geht nur bei Titeln aus Navidrome")
            d = int(p["queue"][p["i"]].get("d") or 0)
            sec = max(0, int(float(v)))
            if d:
                sec = min(sec, max(0, d - 2))
            if tid.startswith("upnp-"):              # Netzwerkplayer spult selbst (Originaldatei)
                dlna.seek(upnp_ip(tid), sec)
                p["t0"] = time.time() - sec - p["paused"]
                _UPST.pop(upnp_ip(tid), None)
                return bump()
            return _start_track(tid, p, sec)
    if a == "qpos":                          # in der Warteschlange springen
        with _lock:
            if p["mode"] == "queue" and 0 <= int(v) < len(p["queue"]):
                p["i"] = int(v)
                return _start_track(tid, p)
        raise ValueError("Titel nicht in der Warteschlange")
    raise ValueError("Unbekannte Aktion")


# ======================= Listen =======================
def _it(id_, t, s="", c="", k=""):
    o = {"id": id_, "t": t}
    if s:
        o["s"] = s
    if c:
        o["c"] = c
    if k:
        o["k"] = k
    return o


def _fmt_d(sec):
    sec = int(sec or 0)
    return f"{sec // 60}:{sec % 60:02d}" if sec else ""


def listing(pnl, kind, id_="", text="", off=0, tid=None, page=PAGE):
    """Listen fuer die Fernbedienung: {title, items:[{id,t,s?,c?,k?}], total, off}. k = was ein Tipp tut.
    tid: Ziel vorgeben (Handy-App), sonst das an der Tafel gewaehlte."""
    off = max(0, int(off or 0))
    if tid is None:
        tid, _ = selected(pnl["id"])
    items, title = [], ""
    if kind == "fav":
        dn = _denon()
        if not tid.startswith("denon-") or not dn:
            return {"title": "Favoriten", "items": [], "total": 0, "off": 0, "msg": "HEOS-Favoriten gibt es nur am Receiver"}
        mac, d = dn._dev(tid)
        items = [_it(str(n), name, k="fav") for n, name in dn.favorites(mac, d)]
        title = "HEOS-Favoriten"
    elif kind == "radio":
        items = [_it(str(i), s["n"], s["u"].split("/")[2] if "/" in s["u"] else "", _img_key(s.get("i") or ""), "radio")
                 for i, s in enumerate(radio_list(pnl))]
        title = "Radio"
    elif kind == "lib":
        title = "Bibliothek"
        items = [_it("random", "Zufallsmix", "100 zufällige Titel", k="random"),
                 _it("playlists", "Wiedergabelisten", k="albums"),
                 _it("newest", "Neue Alben", k="albums"), _it("frequent", "Oft gehört", k="albums"),
                 _it("recent", "Zuletzt gehört", k="albums"), _it("artists", "Künstler A–Z", k="artists"),
                 _it("alphabeticalByName", "Alben A–Z", k="albums"),
                 _it("singles", "Einzeltitel A–Z", k="album"), _it("search", "Suchen …", k="search")]
    elif kind == "artists":
        idx = nd("getArtists", ttl=600).get("artists", {}).get("index") or []
        for g in idx:
            for a in g.get("artist") or []:
                items.append(_it(a["id"], a.get("name") or "", f"{a.get('albumCount') or 0} {'Album' if a.get('albumCount') == 1 else 'Alben'}",
                                 "n" + (a.get("coverArt") or a["id"]), "artist"))
        title = "Künstler"
    elif kind == "albums" and id_ == "playlists":          # Wiedergabelisten (oeffnen wie ein Album)
        r = nd("getPlaylists", ttl=30).get("playlists", {}).get("playlist") or []
        items = [_it("pl:" + x["id"], x.get("name") or "", f"{x.get('songCount') or 0} Titel" +
                     (f" · {int(x['duration']) // 3600}:{int(x['duration']) % 3600 // 60:02d} h" if int(x.get("duration") or 0) >= 3600
                      else f" · {_fmt_d(x.get('duration'))}" if x.get("duration") else ""),
                     "n" + x["coverArt"] if x.get("coverArt") else "", "album") for x in r]
        title = "Wiedergabelisten"
    elif kind == "albums":
        typ = id_ if id_ in ("newest", "frequent", "recent", "alphabeticalByName", "random", "starred") else "newest"
        lps = None
        if typ in ("newest", "alphabeticalByName"):         # nur vollstaendige LPs
            try:
                lps = lib()["lps"]
            except Exception as e:                          # Aufteilung nicht moeglich: alles zeigen wie bisher
                print("Musik: Alben ordnen", e, flush=True)
        if lps is not None:
            if typ == "newest":
                lps = sorted(lps, key=lambda a: a.get("created") or "", reverse=True)
            r = lps[off:off + page]
        else:
            r = nd("getAlbumList2", ttl=60, type=typ, size=page, offset=off).get("albumList2", {}).get("album") or []
        items = [_it(a["id"], a.get("name") or "", " · ".join(x for x in (a.get("artist") or "", str(a.get("year") or "")) if x),
                     "n" + (a.get("coverArt") or a["id"]), "album") for a in r]
        title = {"newest": "Neue Alben", "frequent": "Oft gehört", "recent": "Zuletzt gehört",
                 "alphabeticalByName": "Alben A–Z"}.get(typ, "Alben")
        if lps is not None:
            return {"title": title, "items": items, "total": len(lps), "off": off}
        more = len(r) == page
        return {"title": title, "items": items, "total": off + len(items) + (1 if more else 0), "off": off}
    elif kind == "artist":
        ar = nd("getArtist", ttl=300, id=id_).get("artist") or {}
        title = ar.get("name") or "Künstler"
        items = [_it("shuffle:" + id_, "Alle Titel gemischt", k="artist")]
        items += [_it(a["id"], a.get("name") or "", " · ".join(x for x in (str(a.get("year") or ""), f"{a.get('songCount') or 0} Titel") if x),
                      "n" + (a.get("coverArt") or a["id"]), "album") for a in ar.get("album") or []]
    elif kind == "album" and id_.split("@")[0] == "singles":
        songs = singles(id_)
        aid = id_ if "@" in id_ else f"singles@{_lib['v']}"
        n = len(songs) + 1
        items = [_it("shuffle:" + aid, "Alle gemischt", f"{len(songs)} Titel", k="shuffle")] if off == 0 else []
        a = max(0, off - 1)
        items += [_it(f"{aid}:{i}", s["t"], " · ".join(x for x in (s["a"], s["al"], _fmt_d(s["d"])) if x),
                      "n" + s["c"] if s["c"] else "", "track")
                  for i, s in enumerate(songs[a:off + page - 1], a)]
        return {"title": "Einzeltitel", "items": items, "total": n, "off": off}
    elif kind == "album":
        songs, al = album_songs(id_)
        title = al.get("name") or "Album"
        items = [_it("shuffle:" + id_, "Liste gemischt" if id_.startswith("pl:") else "Album gemischt",
                     al.get("artist") or "", k="shuffle")]
        items += [_it(f"{id_}:{i}", s["t"], " · ".join(x for x in (s["a"] if s["a"] != al.get("artist") else "", _fmt_d(s["d"])) if x), k="track")
                  for i, s in enumerate(songs)]
    elif kind == "search":
        text = str(text or "").strip()[:80]
        title = f"Suche „{text}“"
        if len(text) >= 2:
            r = nd("search3", query=text, artistCount=15, albumCount=25, songCount=40).get("searchResult3") or {}
            items += [_it(a["id"], a.get("name") or "", "Künstler", "n" + (a.get("coverArt") or a["id"]), "artist")
                      for a in r.get("artist") or []]
            items += [_it(a["id"], a.get("name") or "", "Album · " + (a.get("artist") or ""), "n" + (a.get("coverArt") or a["id"]), "album")
                      for a in r.get("album") or []]
            items += [_it(s["id"], s.get("title") or "", (s.get("artist") or "") + " · " + _fmt_d(s.get("duration")),
                          "n" + (s.get("coverArt") or ""), "song") for s in r.get("song") or []]
    elif kind == "queue":
        p = _pl(tid)
        title = "Warteschlange"
        if p["mode"] == "queue":
            items = [_it(str(i), s["t"], s["a"] + (" · " + _fmt_d(s["d"]) if s["d"] else ""), k="qpos")
                     for i, s in enumerate(p["queue"])]
            off = off if off else max(0, p["i"] - 2) // page * page
    elif kind == "inputs":
        dn = _denon()
        title = "Eingang"
        if tid.startswith("denon-") and dn:
            items = [_it(code, name, k="input") for code, name in dn.INPUTS]
    elif kind == "targets":
        title = "Wiedergabe auf"
        for t in targets():
            sub = ("Receiver" if t["k"] == "denon" else "Google Cast" if t["k"] == "cast" else
                   "Netzwerkplayer" if t["k"] == "upnp" else
                   "Tablet" + (" · " + t["bt"] if t.get("bt") else "")) + \
                  (" · " + t["r"] if t.get("r") else "") + ("" if t["on"] else " · nicht erreichbar")
            items.append(_it(t["id"], t["n"], sub, k="target"))
    else:
        raise ValueError("Unbekannte Liste")
    return {"title": title, "items": items[off:off + page], "total": len(items), "off": off}


# ======================= TV-App (Player auf dem Fernseher selbst) =======================
# Die Google-TV-App spielt selbst ab (ExoPlayer) und holt hier nur Listen und Titel-Adressen (Anmeldung ueber /api).
def tv_panel(ip=""):
    """Gedachte Tafel fuer die TV-App: gemeinsame Senderliste (Multimedia). Ist dort noch nichts eingetragen, die
    der ersten Tafel mit eigener Liste, sonst die Grundliste."""
    import radio
    cfg = "{}"
    for r in [] if radio.common_set() else q("SELECT kind, cfg FROM panels ORDER BY id"):
        try:
            c = json.loads(r["cfg"]) if r["cfg"] and (r["kind"] or "") != "aussen" else {}
        except ValueError:
            c = {}
        if isinstance(c, dict) and c.get("sender"):
            cfg = json.dumps({"sender": c["sender"]})
            break
    return {"id": "tv-" + (ip or "app"), "name": "Fernseher", "control": True, "kind": "", "cfg": cfg}


def _tv_track(s):
    return {"id": s["id"], "t": s["t"], "a": s["a"], "al": s["al"], "d": s["d"], "x": s.get("x") or "",
            "c": s.get("c") or "", "u": stream_url(s["id"], raw=True),
            "img": _nd_url("getCoverArt", id=s["c"], size=600).replace("&f=json", "") if s.get("c") else ""}


def tv_tracks(pnl, k, id_=""):
    """Titel zum Abspielen: k = album (auch pl:<id>, Titel „<album>:<i>“ ab i) | shuffle | artist | random | song |
    radio (Sender-Nr.). Liefert {items:[{t,a,al,d,u,img}], i, shuffle, base}; base = Nummer des ersten Titels in der
    ganzen Liste (nur bei sehr langen Listen nicht 0)."""
    start, shuffle, base = 0, False, 0
    if k == "track":
        id_, _, n = str(id_).rpartition(":")
        start, k = int(n or 0), "album"
    if k == "shuffle":
        k, shuffle = "album", True
        id_ = str(id_).removeprefix("shuffle:")
    if k == "album":
        songs = album_songs(id_)[0]
    elif k == "artist":
        songs, shuffle = artist_songs(str(id_).removeprefix("shuffle:")), True
    elif k == "random":
        songs = random_songs(100)
    elif k == "song":
        songs = [_song(nd("getSong", id=str(id_)).get("song") or {})]
    elif k == "radio":
        lst = radio_list(pnl)
        i = int(id_)
        if not 0 <= i < len(lst):
            raise ValueError("Sender unbekannt")
        x = lst[i]
        return {"items": [{"t": x.get("n") or "Radio", "a": "", "al": "Radio", "d": 0, "u": x["u"],
                           "img": x.get("i") or "", "radio": True}], "i": 0, "shuffle": False}
    else:
        raise ValueError("Unbekannte Auswahl")
    if shuffle:
        songs, start = random.sample(songs, min(len(songs), MAX_QUEUE)), 0
    else:
        songs, start, base = window(songs, start)
    items = [_tv_track(s) for s in songs if s.get("id")]
    return {"items": items, "i": min(start, max(0, len(items) - 1)), "shuffle": shuffle, "base": base}


# ======================= RiffBeat fuers Handy =======================
# Die App bedient die Ziele wie die Fernbedienung (Ziel waehlt sie selbst, nichts wird in der Cloud gemerkt) und
# spielt auch selbst. Unterwegs erreicht sie nur die Cloud, nicht Navidrome – darum laeuft der Ton durch die Cloud.
APP_Q = {"orig": 0, "320": 320, "192": 192, "128": 128}


def app_state(pnl, tid):
    """Zustand fuer die App: {targets, sel, now, nd, radio}; tid leer = nur die Ziele."""
    ts = targets()
    tid = tid if any(x["id"] == tid for x in ts) else ""
    o = {"targets": ts, "sel": tid, "nd": nd_ok(), "radio": bool(radio_list(pnl))}
    if tid:
        try:
            o["now"] = now(tid)
        except Exception as e:
            o["now"] = {"id": tid, "err": str(e)[:160]}
    return o


def app_tracks(pnl, k, id_=""):
    """Wie tv_tracks, aber ohne Navidrome-Adressen: Titel nur mit ID (Ton ueber app_stream) und Cover-Schluessel."""
    r = tv_tracks(pnl, k, id_)
    out = []
    for x in r["items"]:
        o = {"t": x["t"], "a": x["a"], "al": x["al"], "d": x["d"]}
        if x.get("radio"):
            o.update(id=str(id_), radio=True, u=x["u"], c=_img_key(x["img"]))
        else:
            o.update(id=x["id"], x=x["x"], c="n" + x["c"] if x.get("c") else "")
        out.append(o)
    return {**r, "items": out}


def _range_start(h):
    """„bytes=123-“ -> 123; anderes (mehrere Bereiche, vom Ende) kommt von der App nicht."""
    h = str(h or "").strip().lower()
    if h.startswith("bytes=") and "," not in h:
        a = h[6:].partition("-")[0]
        if a.isdigit():
            return int(a)
    return 0


def app_stream(song_id, quality="orig", rng=""):
    """Ton eines Titels fuer die App: (status, kopfzeilen, generator).

    Original oder fertig umgewandelt: Laenge und Range kommen von Navidrome. Wandelt Navidrome gerade erst um, kennt es
    die Laenge nicht; ohne Laenge faengt der Player nach einem Funkloch den Titel von vorn an. Die Cloud sagt dann eine
    etwas zu grosse Laenge an (feste Bitrate × Dauer) und fuellt am Ende mit Nullen auf."""
    br = APP_Q.get(quality)
    if br is None:
        raise ValueError("Unbekannte Qualität")
    start = _range_start(rng)
    if br:
        url = _nd_url("stream", id=song_id, format="mp3", maxBitRate=br)
    else:
        url = _nd_url("stream", id=song_id, format="raw")
    hdr = {"User-Agent": UA}
    if start:
        hdr["Range"] = f"bytes={start}-"
    try:
        up = urllib.request.urlopen(urllib.request.Request(url.replace("&f=json", ""), headers=hdr), timeout=20)
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 416:                       # genau am bzw. hinter dem Ende: fuer den Player ist der Titel fertig
            return 416, {"Content-Range": f"bytes */{start}"}, None
        raise LookupError("Titel nicht gefunden") if e.code == 404 else NdError(f"Navidrome: HTTP {e.code}")
    except Exception as e:
        raise NdError(f"Navidrome nicht erreichbar: {e}")
    mt = up.headers.get("Content-Type") or "audio/mpeg"
    if mt.startswith(("application/json", "text/", "application/xml")):          # Subsonic meldet Fehler mit HTTP 200
        up.close()
        raise LookupError("Titel nicht gefunden")
    out = {"Content-Type": mt, "Accept-Ranges": "bytes"}
    size = up.headers.get("Content-Length")
    if size is not None:
        for k in ("Content-Length", "Content-Range"):
            if up.headers.get(k):
                out[k] = up.headers[k]
        skip, total = (start if up.status == 200 else 0), int(size)
        if skip:                                # Navidrome hat den Bereich nicht beachtet: selbst ueberspringen
            if skip >= total:
                up.close()
                return 416, {"Content-Range": f"bytes */{start}"}, None
            out["Content-Length"] = str(total - skip)
            out["Content-Range"] = f"bytes {skip}-{total - 1}/{total}"
        return (206 if start else 200), out, _pump(up, skip, total - skip, False)
    try:
        d = int((nd("getSong", ttl=3600, id=song_id).get("song") or {}).get("duration") or 0)
    except Exception:
        up.close()
        raise
    if not br or not d:                         # nichts, woraus sich eine Laenge rechnen laesst
        return 200, out, _pump(up, 0, None, False)
    total = (d + 2) * br * 125 + 8192           # Rest unter 128 KB, so weit sucht der MP3-Dekoder nach dem naechsten Block
    if start >= total:
        up.close()
        return 416, {"Content-Range": f"bytes */{start}"}, None
    out["Content-Length"] = str(total - start)
    if start:
        out["Content-Range"] = f"bytes {start}-{total - 1}/{total}"
    return (206 if start else 200), out, _pump(up, start, total - start, True)


def _pump(up, skip, left, pad):
    """Daten durchreichen: skip Bytes ueberspringen, hoechstens left Bytes liefern, bei pad mit Nullen auffuellen."""
    try:
        while skip > 0:
            b = up.read(min(65536, skip))
            if not b:
                break
            skip -= len(b)
        while left is None or left > 0:
            b = up.read(65536 if left is None else min(65536, left))
            if not b:
                break
            if left is not None:
                left -= len(b)
            yield b
        while pad and left:
            b = bytes(min(65536, left))
            left -= len(b)
            yield b
    finally:
        up.close()


# ======================= Cover =======================
def cover(key, size):
    """Cover als Baseline-JPEG size×size. key: n<coverArt-ID> (Navidrome) oder u<hash> (Adresse aus HEOS/Radio)."""
    size = max(32, min(int(size or 240), 480))
    hit = _cover.get((key, size))
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    if key.startswith("n"):
        url = _nd_url("getCoverArt", id=key[1:], size=max(size, 300)).replace("&f=json", "")
    elif key.startswith("u") and key in _img:
        url = _img[key]
    else:
        raise LookupError("Cover unbekannt")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=8) as r:
        raw = r.read(4 * 1024 * 1024)
    from PIL import Image
    im = Image.open(io.BytesIO(raw))
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:      # Senderlogos: durchsichtig -> schwarz
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
        bg.alpha_composite(im)
        im = bg
    im = im.convert("RGB")
    w, h = im.size
    s = min(w, h)                                       # quadratisch zuschneiden (Senderlogos mittig)
    if w != h:
        im = im.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    im = im.resize((size, size), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85, progressive=False, subsampling=2)
    out = b.getvalue()
    if len(_cover) > 400:
        for k in sorted(_cover, key=lambda k: _cover[k][0])[:100]:
            _cover.pop(k, None)
    _cover[(key, size)] = (time.time(), out)
    return out


# ======================= Tablet meldet sich =======================
def tab_report(pid, d):
    tid = f"tafel-{pid}"
    old = TAB.get(tid) or {}
    r = {k: d.get(k) for k in ("state", "url", "name", "title", "vol", "bt", "err")}
    r["at"] = time.time()
    TAB[tid] = r
    p = _pl(tid)
    with _lock:
        if p["mode"] == "queue" and p["queue"]:
            cur = stream_url_id(r.get("url") or "")
            want = p["queue"][p["i"]]["id"]
            if r.get("state") == "ende" and cur == want and time.time() - p.get("ts", p["t0"]) > 3:
                _step(tid, 1)
            elif r.get("state") == "fehler" and cur == want:
                p["fails"] += 1
                if p["fails"] >= 3:
                    p["mode"], p["err"] = None, "Titel lassen sich auf dem Tablet nicht abspielen"
                else:
                    _step(tid, 1)
            elif cur and cur != want and r.get("state") in ("laeuft", "verbindet") and time.time() - p["t0"] > 10:
                p["mode"] = None                    # am Tablet etwas anderes gestartet
        elif p["mode"] == "radio" and p["radio"] and r.get("url") and r.get("url") != p["radio"]["u"] \
                and time.time() - p["t0"] > 10:
            p["mode"] = None
    if {k: old.get(k) for k in ("state", "url", "name", "title", "vol", "bt")} != \
            {k: r.get(k) for k in ("state", "url", "name", "title", "vol", "bt")}:
        bump()
    return {"ok": True}


def _cast_idle(ip, why):
    """Cast-Geraet meldet IDLE: Titel zu Ende (FINISHED), Fehler (ERROR) oder abgeloest (INTERRUPTED/CANCELLED)."""
    tid = cast_id(ip)
    p = PL.get(tid)
    if not p:
        return
    with _lock:
        age = time.time() - p.get("ts", p["t0"])
        if p["mode"] == "queue" and p["queue"]:
            if why == "FINISHED" and age > 3:
                p["fails"] = 0
                _step(tid, 1)
            elif why == "ERROR" and age > 3:
                p["fails"] += 1
                if p["fails"] >= 3:
                    p["mode"], p["err"] = None, "Der Lautsprecher spielt die Titel von Navidrome nicht ab – Adresse/Netz prüfen"
                    bump()
                else:
                    _step(tid, 1)
            elif why in ("INTERRUPTED", "CANCELLED") and age > 5:
                p["mode"] = None             # am Lautsprecher/Handy etwas anderes gestartet
                bump()
        elif p["mode"] == "radio" and why in ("INTERRUPTED", "CANCELLED") and age > 5:
            p["mode"] = None
            bump()
    bump()


def stream_url_id(url):
    if "/rest/stream" not in url:
        return ""
    return (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("id") or [""])[0]


# ======================= Ueberwachung (Warteschlange am Receiver) =======================
def _watch_denon(tid, p):
    dn, mac, d = _denon_dev(tid)
    st, m = _heos_np(d)
    fp = _fp(m)
    age = time.time() - p.get("ts", p["t0"])        # seit dem Start dieses Streams (ohne Suchlauf-Versatz)
    played_all = time.time() - p["t0"] - p["paused"]
    av, online, _ = _dev_status(tid)
    if age > 20 and online and (not av.get("output") or av.get("input") not in (None, "NET")):
        # Receiver aus oder auf einem anderen Eingang (z. B. TV): Schluss machen. Sonst holt der naechste play_stream den
        # Receiver am Titelende vom Fernseher weg – auch HEOS selbst, wenn es danach das vorherige Radio fortsetzt.
        p["mode"] = None
        if st == "play" and not d.get("net_as"):     # BT/USB laufen selbst ueber HEOS -> nicht anhalten
            _stop(tid)
        bump()
        return
    if st == "play":
        if p["fp"] is None and age > 1.5:
            p["fp"] = fp                        # das spielt jetzt – unser Titel bzw. Sender
        p["seen_play"] = True
        if p["paused_at"]:
            p["paused"] += time.time() - p["paused_at"]
            p["paused_at"] = 0
    if p["fp"] is not None and fp != p["fp"] and st == "play" and age > 8:
        if p["mode"] == "queue":
            s = p["queue"][p["i"]]
            if s.get("d") and played_all >= s["d"] - 15:
                # Titel zu Ende, HEOS hat von selbst das Vorherige (z. B. Radio) wieder gestartet -> naechster Titel
                p["fails"] = 0
                _step(tid, 1)
                return
        p["mode"] = None                        # anderes am Receiver/in der HEOS-App gestartet
        bump()
        return
    if p["mode"] != "queue":
        return
    s = p["queue"][p["i"]]
    if st == "play" and p["seen_play"] and s.get("d") and played_all > s["d"] + 8:
        # Titel ist durch, HEOS spielt aber weiter: es hat von selbst den vorherigen Stream (Radio) fortgesetzt –
        # beide melden nur „Url Stream“, am Fingerabdruck nicht zu erkennen -> naechster Titel bzw. am Ende Stopp
        p["fails"] = 0
        _step(tid, 1)
        return
    if st == "stop" and age > 4:
        s = p["queue"][p["i"]]
        played = age - p["paused"]
        if not p["seen_play"] or played < 6:
            p["fails"] += 1
            if p["fails"] >= 3:
                p["mode"], p["err"] = None, "HEOS spielt die Titel von Navidrome nicht ab – Adresse/Netz prüfen"
                bump()
                return
        else:
            p["fails"] = 0
        if s["d"] and played_all < s["d"] - 15 and p["seen_play"]:
            # deutlich vor dem Ende gestoppt: von Hand (HEOS-App, Fernbedienung) – Warteschlange anhalten
            p["mode"] = None
            bump()
            return
        _step(tid, 1)
    elif st == "pause" and not p["paused_at"]:
        p["paused_at"] = time.time()
        bump()


def _watch_upnp(tid, p):
    """Netzwerkplayer: Titelende = STOPPED/NO_MEDIA nach PLAYING -> naechster Titel; frueh gestoppt = von Hand."""
    ip = upnp_ip(tid)
    st = _up_status(ip, True)
    if not st.get("ok"):
        return
    age = time.time() - p.get("ts", p["t0"])
    s0 = st.get("state")
    if s0 == "PLAYING":
        p["seen_play"] = True
        if p["paused_at"]:
            p["paused"] += time.time() - p["paused_at"]
            p["paused_at"] = 0
        if p["mode"] == "queue" and st.get("uri") and "/rest/stream" in st["uri"] and age > 8 \
                and stream_url_id(st["uri"]) != p["queue"][p["i"]]["id"]:
            p["mode"] = None                    # am Player/in einer App anderes gestartet
            bump()
        return
    if s0 == "PAUSED_PLAYBACK":
        if not p["paused_at"]:
            p["paused_at"] = time.time()
            bump()
        return
    if p["mode"] != "queue" or s0 not in ("STOPPED", "NO_MEDIA_PRESENT") or age < 4:
        return
    s = p["queue"][p["i"]]
    played = time.time() - p["t0"] - p["paused"]
    if not p["seen_play"]:
        p["fails"] += 1
        if p["fails"] >= 3:
            p["mode"], p["err"] = None, "Der Netzwerkplayer spielt die Titel von Navidrome nicht ab – Adresse/Netz prüfen"
            bump()
            return
    else:
        p["fails"] = 0
        if s["d"] and played < s["d"] - 15:
            p["mode"] = None                    # von Hand gestoppt
            bump()
            return
    _step(tid, 1)


def _loop():
    while True:
        busy = False
        for tid, p in list(PL.items()):
            if not p["mode"] or not tid.startswith(("denon-", "upnp-")):
                continue
            busy = True
            try:
                with _lock:
                    (_watch_denon if tid.startswith("denon-") else _watch_upnp)(tid, p)
            except Exception as e:
                print("Musik:", tid, e, flush=True)
        for tid, r in list(TAB.items()):              # Tablet meldet sich nicht mehr
            if r.get("state") in ("laeuft", "verbindet") and time.time() - r.get("at", 0) > 30:
                r["state"] = "aus"
                bump()
        _wake.wait(2 if busy else 10)
        _wake.clear()


def start():
    cast.on_idle = _cast_idle
    cast.on_change = bump
    atv.on_change = bump
    if ENABLED:
        threading.Thread(target=_loop, daemon=True).start()


# ======================= Reiter Multimedia =======================
def multimedia():
    """Alles fuer den Reiter: gemeinsame Senderliste, Geraete mit ihren Radio-Einstellungen, Ziele mit Zustand."""
    import panel
    import radio
    import wetter
    devs, sel = [], cfg()["sel"]
    for p in q("SELECT * FROM panels ORDER BY name"):
        if (p["kind"] or "") == "aussen":
            continue
        c = panel.inner_cfg(p) or {}
        remote = str(p["id"]) in sel and not c.get("radio") and not wetter.is_station(p["id"])
        devs.append({"id": p["id"], "n": p["name"], "radio": bool(c.get("radio")), "remote": remote,
                     "sender": c.get("sender") or [], "seen": panel.SEEN.get(p["id"], 0), **radio.view(c)})
    tgs = []
    for t in targets() if ENABLED else []:
        try:
            n = now(t["id"])
        except Exception as e:
            n = {"id": t["id"], "state": "stop", "err": str(e)[:160]}
        p = _pl(t["id"])
        n["url"] = (TAB.get(t["id"]) or {}).get("url") or "" if t["id"].startswith("tafel-") else \
            ((p["radio"] or {}).get("u") or "" if p["mode"] == "radio" else "")
        n.pop("inputs", None)
        tgs.append({**t, "now": n})
    return {"sender": radio.common(), "standard": not radio.common_set(), "log": radio.log(), "devices": devs,
            "targets": tgs, "musik": ENABLED}


def mm_play(tid, u):
    """Sender (Adresse aus einer der Listen) auf einem Ziel starten."""
    import radio
    if not any(x["id"] == tid for x in targets()):
        raise ValueError("Unbekanntes Ziel")
    lst = radio.common()
    if tid.startswith("tafel-"):
        lst = radio.sender(radio._panel(int(tid[6:]))[1]) + lst
    s = next((x for x in lst if x["u"] == u), None)
    if not s:
        raise ValueError("Der Sender steht nicht mehr in der Liste")
    play_radio(tid, s)


# ======================= Einstellungen =======================
def view():
    c = cfg()
    return {"enabled": ENABLED, "nd_url": c["nd_url"], "nd_user": c["nd_user"], "nd_pass": bool(c["nd_pass"]),
            "upnp": c["upnp"],
            "cast": [dict(x, st=cast.status(x["ip"]), atv_st=atv.status(x["ip"]) if x.get("atv") else None)
                     for x in c["cast"]], "atv": atv.available(), "targets": targets()}


def save_cfg(d):
    with _lock:
        c = cfg()
        if "nd_url" in d:
            u = str(d["nd_url"] or "").strip().rstrip("/")
            if u and not u.lower().startswith(("http://", "https://")):
                u = "http://" + u
            c["nd_url"] = u[:200]
        if "nd_user" in d:
            c["nd_user"] = str(d["nd_user"] or "").strip()[:80]
        if d.get("nd_pass"):
            c["nd_pass"] = str(d["nd_pass"])[:200]
        if isinstance(d.get("upnp"), list):
            out = []
            for x in d["upnp"][:20]:
                ip = str((x or {}).get("ip") or "").strip()
                if ip.count(".") == 3 and all(p.isdigit() and int(p) < 256 for p in ip.split(".")) \
                        and ip not in [y["ip"] for y in out]:
                    out.append({"ip": ip, "n": str(x.get("n") or "").strip()[:40] or ip})
            c["upnp"] = out
        if isinstance(d.get("cast"), list):
            out = []
            for x in d["cast"][:20]:
                ip = str((x or {}).get("ip") or "").strip()
                if ip.count(".") == 3 and all(p.isdigit() and int(p) < 256 for p in ip.split(".")) \
                        and ip not in [y["ip"] for y in out]:
                    old = next((y for y in c["cast"] if y["ip"] == ip), {})
                    out.append({"ip": ip, "n": str(x.get("n") or "").strip()[:40] or ip, "atv": bool(old.get("atv"))})
            c["cast"] = out
        _save(c)
    _nd_cache.clear()
    bump()
    return view()


def test():
    d = nd("getArtists")
    n = sum(len(g.get("artist") or []) for g in (d.get("artists") or {}).get("index") or [])
    return {"ok": True, "artists": n}


def cast_scan(nets=None):
    nets = nets or ["192.168.3", "192.168.5"]
    have = {x["ip"] for x in cfg()["cast"]}
    return {"found": [dict(x, added=x["ip"] in have) for x in cast.scan(nets[:4])]}


def atv_pair(ip, code=None):
    """Android-TV-Fernbedienung koppeln: ohne code -> Code erscheint am Fernseher; mit code -> fertig."""
    if not any(x["ip"] == ip for x in cfg()["cast"]):
        raise ValueError("Gerät erst als Cast-Ziel eintragen")
    if not code:
        return atv.pair_start(ip)
    r = atv.pair_finish(ip, code)
    with _lock:
        c = cfg()
        for x in c["cast"]:
            if x["ip"] == ip:
                x["atv"] = True
        _save(c)
    bump()
    return r


def upnp_scan(nets=None):
    nets = nets or ["192.168.3", "192.168.5"]
    have = {x["ip"] for x in cfg()["upnp"]}
    return {"found": [dict(x, added=x["ip"] in have) for x in dlna.scan(nets[:4])]}
