# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""Internetradio auf den Tablets (Seite „Radio“ der Haussteuerung, Tafel-Einstellung radio).

Abspielen macht die Tuerspion-App (window.TuerApp.radio …) – der Ton geht ueber den Medien-Kanal, also auf einen
verbundenen Bluetooth-Lautsprecher. Die Cloud haelt nur die Senderliste je Tafel (panels.cfg.sender) und sucht
neue Sender im freien Verzeichnis radio-browser.info.
"""
import json
import urllib.parse
import urllib.request

from core import q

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


def sender(cfg):
    """Senderliste einer Tafel (Grundliste, wenn leer)."""
    return clean_sender((cfg or {}).get("sender")) or [dict(s) for s in DEFAULT_SENDER]


def save_sender(pid, lst):
    """Senderliste vom Tablet speichern (Sender hinzufuegen/entfernen/sortieren)."""
    r = q("SELECT kind, cfg FROM panels WHERE id=?", (pid,), one=True)
    if not r or (r["kind"] or "") == "aussen":
        raise LookupError("Tafel unbekannt")
    cfg = json.loads(r["cfg"]) if r["cfg"] else {}
    if not cfg.get("radio"):
        raise PermissionError("Radio ist an dieser Tafel nicht eingeschaltet")
    cfg["sender"] = clean_sender(lst)
    q("UPDATE panels SET cfg=? WHERE id=?", (json.dumps(cfg, ensure_ascii=False), pid))
    return cfg["sender"]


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
