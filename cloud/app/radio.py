# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Internetradio auf den Tablets (Seite „Radio“ der Haussteuerung, Tafel-Einstellung radio).

Abspielen macht die Tuerspion-App (window.TuerApp.radio …) – der Ton geht ueber den Medien-Kanal, also auf einen
verbundenen Bluetooth-Lautsprecher. Die Cloud haelt Senderlisten und Einstellungen, neue Sender kommen aus dem freien
Verzeichnis radio-browser.info.

Senderlisten (Reiter „Multimedia“):
- gemeinsame Liste: Einstellung radio {sender, log} – gilt fuer alle Geraete ohne eigene Liste und fuer RiffBeat.
- eigene Liste: panels.cfg.sender. Beim Wechsel auf die gemeinsame Liste bleibt sie als cfg.sender_own liegen.
Aendern geht von beiden Seiten. Eine Aenderung am Geraet landet in der Liste, die das Geraet benutzt – bei der
gemeinsamen also auf allen. Geaendert wird mit einzelnen Schritten (edit), damit sich zwei Geraete nichts ueberschreiben.

Geraete-Einstellungen: cfg.radio_set {vs: Startlautstaerke, vm: hoechste Lautstaerke, off: aus nach … Minuten}.
"""
import json
import threading
import time
import urllib.parse
import urllib.request

from core import q, set_setting, setting

MAX_SENDER = 60
# Grundliste, solange an der Tafel nichts eingetragen ist (Norddeutschland + Bundesweit)
DEFAULT_SENDER = [
    {"n": "NDR 2", "u": "https://icecast.ndr.de/ndr/ndr2/niedersachsen/mp3/128/stream.mp3"},
    {"n": "NDR 1 Niedersachsen", "u": "https://icecast.ndr.de/ndr/ndr1niedersachsen/hannover/mp3/128/stream.mp3"},
    {"n": "NDR Info", "u": "https://icecast.ndr.de/ndr/ndrinfo/live/mp3/128/stream.mp3"},
    {"n": "N-JOY", "u": "https://icecast.ndr.de/ndr/njoy/live/mp3/128/stream.mp3"},
    {"n": "radio ffn", "u": "https://player.ffn.de/radioffn.mp3"},
    {"n": "Antenne Niedersachsen", "u": "https://stream.antenne.com/antenne-nds/mp3-192"},
    {"n": "Radio Hamburg", "u": "https://frontend.streamonkey.net/rhh-1036"},
    {"n": "Bremen Eins", "u": "https://icecast.radiobremen.de/rb/bremeneins/live/mp3/128/stream.mp3"},
    {"n": "Bremen Vier", "u": "https://icecast.radiobremen.de/rb/bremenvier/live/mp3/128/stream.mp3"},
    {"n": "Deutschlandfunk", "u": "https://st01.sslstream.dlf.de/dlf/01/128/mp3/stream.mp3"},
    {"n": "1LIVE", "u": "https://wdr-1live-live.icecastssl.wdr.de/wdr/1live/live/mp3/128/stream.mp3"},
    {"n": "delta radio", "u": "http://streams.deltaradio.de/delta-live/mp3-128/liveradio/"},
    {"n": "RADIO BOB!", "u": "http://streams.radiobob.de/bob-live/mp3-192/streams.radiobob.de/"},
    {"n": "Klassik Radio", "u": "https://live.streams.klassikradio.de/klassikradio-deutschland/stream/mp3"},
    {"n": "Schlagerparadies", "u": "https://webstream.schlagerparadies.de/schlagerparadies128.mp3"},
]
# Spiegel des Verzeichnisses – der Reihe nach, falls einer gerade nicht antwortet
SEARCH_HOSTS = ("de1.api.radio-browser.info", "de2.api.radio-browser.info", "fi1.api.radio-browser.info",
                "all.api.radio-browser.info")
UA = "RiffOS-Cloud/1.0"


def clean_sender(lst):
    """[{n, u, i?}] – nur http(s)-Adressen, Namen gekuerzt, keine doppelten Adressen."""
    out, seen = [], set()
    for s in lst if isinstance(lst, list) else []:
        if not isinstance(s, dict):
            continue
        u = str(s.get("u") or "").strip()[:500]
        n = str(s.get("n") or "").strip()[:60]
        if not u.lower().startswith(("http://", "https://")) or u in seen:
            continue
        seen.add(u)
        e = {"n": n or u.split("/")[2], "u": u}
        i = str(s.get("i") or "").strip()[:300]
        if i.lower().startswith(("http://", "https://")):
            e["i"] = i
        out.append(e)
        if len(out) >= MAX_SENDER:
            break
    return out


def parse_text(txt):
    """Textfeld der Tafel-Einstellung: je Zeile „Name | Adresse“ (oder nur die Adresse)."""
    out = []
    for line in str(txt or "").splitlines():
        n, _, u = line.rpartition("|")
        if not u.strip():
            continue
        out.append({"n": n.strip(), "u": u.strip()})
    return clean_sender(out)


_lock = threading.RLock()
MAX_LOG = 30
OFF_MAX = 720                   # „Aus nach“ hoechstens 12 h


def _store():
    c = setting("radio") or {}
    return c if isinstance(c, dict) else {}


def common():
    """Gemeinsame Senderliste (Grundliste, solange nichts eingetragen ist)."""
    return clean_sender(_store().get("sender")) or [dict(s) for s in DEFAULT_SENDER]


def common_set():
    return bool(clean_sender(_store().get("sender")))


def sender(cfg):
    """Senderliste einer Tafel: eigene, sonst die gemeinsame."""
    return clean_sender((cfg or {}).get("sender")) or common()


def clean_set(d):
    """Geraete-Einstellungen {vs, vm, off} – leere und 0 fallen weg (= nicht begrenzt / aus)."""
    out = {}
    for k, lo, hi in (("vs", 1, 100), ("vm", 1, 100), ("off", 1, OFF_MAX)):
        try:
            v = int((d or {}).get(k) or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if v:
            out[k] = max(lo, min(hi, v))
    if out.get("vm") == 100:
        out.pop("vm")
    if out.get("vm") and out.get("vs", 0) > out["vm"]:
        out["vs"] = out["vm"]
    return out


def _panel(pid):
    r = q("SELECT id, name, kind, cfg FROM panels WHERE id=?", (int(pid),), one=True)
    if not r or (r["kind"] or "") == "aussen":
        raise LookupError("Tafel unbekannt")
    return r, (json.loads(r["cfg"]) if r["cfg"] else {})


def _put(pid, cfg):
    q("UPDATE panels SET cfg=? WHERE id=?", (json.dumps(cfg, ensure_ascii=False) if cfg else None, int(pid)))


def _save_common(lst=None, who="", what=""):
    c = _store()
    if lst is not None:
        c["sender"] = lst
    if what:
        c["log"] = ([{"ts": time.time(), "who": str(who)[:40], "what": what[:120]}] + (c.get("log") or []))[:MAX_LOG]
    set_setting("radio", c)


def log():
    return _store().get("log") or []


def _apply(lst, d):
    """Einen Schritt auf eine Liste anwenden -> (neue Liste, Beschreibung)."""
    op, u = str(d.get("op") or ""), str(d.get("u") or "")
    if op == "set":
        return clean_sender(d.get("sender")), "Liste geändert"
    if op == "text":
        old = {x["u"]: x.get("i") for x in lst}
        new = parse_text(d.get("text"))
        for x in new:
            if old.get(x["u"]):
                x["i"] = old[x["u"]]
        return new, "Liste geändert"
    if op == "add":
        new = clean_sender([d])
        if not new:
            raise ValueError("Stream-Adresse muss mit http:// oder https:// beginnen")
        if any(x["u"] == new[0]["u"] for x in lst):
            return lst, ""
        if len(lst) >= MAX_SENDER:
            raise ValueError(f"Höchstens {MAX_SENDER} Sender je Liste")
        return lst + new, f"„{new[0]['n']}“ hinzugefügt"
    i = next((n for n, x in enumerate(lst) if x["u"] == u), None)
    if i is None:
        raise ValueError("Der Sender steht nicht mehr in der Liste")
    n = lst[i]["n"]
    if op == "del":
        if len(lst) == 1:
            raise ValueError("Der letzte Sender kann nicht entfernt werden")
        return lst[:i] + lst[i + 1:], f"„{n}“ entfernt"
    if op == "move":
        x = lst.pop(i)
        lst.insert(max(0, min(len(lst), i + int(d.get("d") or 0))), x)
        return lst, f"„{n}“ verschoben"
    if op == "edit":
        new = clean_sender([{"n": d.get("n"), "u": d.get("nu") or u,
                             "i": lst[i].get("i") if (d.get("nu") or u) == u else ""}])
        if not new:
            raise ValueError("Stream-Adresse muss mit http:// oder https:// beginnen")
        if any(k != i and x["u"] == new[0]["u"] for k, x in enumerate(lst)):
            raise ValueError("Diese Adresse steht schon in der Liste")
        lst[i] = new[0]
        return lst, f"„{n}“ geändert"
    raise ValueError("Unbekannte Änderung")


def edit(pid, d, who=""):
    """Senderliste aendern: pid None = gemeinsame Liste, sonst die Liste, die diese Tafel benutzt.
    d: {op: add, n, u, i?} | {op: del, u} | {op: move, u, d} | {op: edit, u, n, nu?} | {op: text, text} | {op: set, sender}"""
    with _lock:
        if pid is not None:
            r, cfg = _panel(pid)
            who = who or r["name"]
            if clean_sender(cfg.get("sender")):
                new, what = _apply(clean_sender(cfg["sender"]), d)
                if not new:
                    raise ValueError("Kein gültiger Sender in der Liste")
                if what:
                    cfg["sender"] = new
                    _put(pid, cfg)
                    _save_common(None, who, what + f" (Liste von {r['name']})")
                return new
        new, what = _apply(common(), d)
        if not new and d.get("op") not in ("text", "set"):
            raise ValueError("Kein gültiger Sender in der Liste")
        if what:
            _save_common(new, who, what + (" (gemeinsame Liste)" if new else " (Grundliste)"))
        return new or common()


def configure(pid, d, who=""):
    """Tafel einstellen: {own: bool, set: {vs, vm, off}, on: bool} – nur was dabei ist, wird geaendert."""
    with _lock:
        r, cfg = _panel(pid)
        who, what = who or r["name"], []
        if "on" in d and bool(d["on"]) != bool(cfg.get("radio")):
            cfg["radio"] = bool(d["on"])
            what.append("Radio " + ("eingeschaltet" if d["on"] else "ausgeschaltet"))
        own = bool(clean_sender(cfg.get("sender")))
        if "own" in d and bool(d["own"]) != own:
            if d["own"]:
                cfg["sender"] = clean_sender(cfg.pop("sender_own", None)) or common()
                what.append("eigene Senderliste")
            else:
                cfg["sender_own"] = cfg.pop("sender")
                what.append("gemeinsame Senderliste")
        if isinstance(d.get("set"), dict):
            new = clean_set({**(cfg.get("radio_set") or {}), **d["set"]})
            if new != (cfg.get("radio_set") or {}):
                cfg["radio_set"] = new
                what.append("Einstellungen geändert")
        if what:
            _put(pid, {k: v for k, v in cfg.items() if v not in (False, None, {}, [])})
            _save_common(None, who, r["name"] + ": " + ", ".join(what))
    return view(cfg)


def adopt(pid, who=""):
    """Liste einer Tafel zur gemeinsamen machen; die Tafel benutzt danach die gemeinsame."""
    with _lock:
        r, cfg = _panel(pid)
        _save_common(sender(cfg), who or r["name"], f"Liste von {r['name']} als gemeinsame Liste übernommen")
        return configure(pid, {"own": False}, who)


def view(cfg):
    """Radio-Einstellungen einer Tafel fuer Cloud und Geraet."""
    s = clean_set((cfg or {}).get("radio_set"))
    return {"own": bool(clean_sender((cfg or {}).get("sender"))), "vs": s.get("vs", 0), "vm": s.get("vm", 100),
            "off": s.get("off", 0)}


def need_radio(pid):
    if not _panel(pid)[1].get("radio"):
        raise PermissionError("Radio ist an dieser Tafel nicht eingeschaltet")


def search(text, limit=40):
    """Sender im Verzeichnis radio-browser.info suchen (beliebteste zuerst, nur funktionierende)."""
    text = str(text or "").strip()[:80]
    if len(text) < 2:
        return []
    qs = urllib.parse.urlencode({"name": text, "limit": limit, "hidebroken": "true", "order": "clickcount",
                                 "reverse": "true"})
    data, err = None, None
    for host in SEARCH_HOSTS:
        req = urllib.request.Request(f"https://{host}/json/stations/search?{qs}", headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.load(r)
            break
        except Exception as e:          # naechsten Spiegel versuchen
            err = e
    if data is None:
        raise err
    out = []
    for s in data:
        u = s.get("url_resolved") or s.get("url") or ""
        if not u.lower().startswith(("http://", "https://")):
            continue
        out.append({"n": (s.get("name") or "").strip()[:60], "u": u, "i": s.get("favicon") or "",
                    "c": s.get("countrycode") or "", "t": ", ".join((s.get("tags") or "").split(",")[:3]),
                    "k": f"{s.get('codec') or ''} {s.get('bitrate') or ''}".strip()})
    return out
