# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Sprachsteuerung (Add-on, VOICE=1): deutscher Satz -> Aktion -> Antwortsatz, alles lokal.

Spracherkennung (Whisper) und Sprachausgabe (Piper) laufen im eigenen Dienst cloud/voice (Container pagurus-voice),
die Befehle versteht die Cloud selbst. Erkannt werden u. a.:
  „Licht Küche an“, „Küchenlicht aus“, „schalte die Stehlampe ein“, „alle Lichter im Wohnzimmer aus“
  „Stehlampe auf 40 Prozent“, „Licht Treppe heller“
  „Rollo Terrasse runter“, „alle Rollos hoch“, „Rollo Schlafzimmer auf 30 Prozent“, „Rollo stopp“
  „Klima Flur auf 22 Grad“, „Klimaanlage aus“, „Klima kühlen“, „Klima Lüfter Stufe 2“
  „Ventilator Luca Stufe 2“, „Ventilator aus“, „Ventilator Licht an“
  „Szene Fernsehen“, „Gute Nacht“ (Name einer Szene)
  „Wie warm ist es im Bad?“, „Wie feucht ist es im Keller?“, „Wie viel Strom brauchen wir?“, „Ist die Stehlampe an?“,
  „Ist die Haustür abgeschlossen?“, „Läuft die Waschmaschine?“, „Wie spät ist es?“, „Welcher Tag ist heute?“
Geraete-, Raum- und Szenennamen kommen aus der Cloud, dazu eigene Sprachnamen (Einstellungen → Sprache).
Schreibweisen wie „Kueche_Arbeitsplatte“ und zusammengesetzte Woerter („Küchenlicht“) werden unscharf zugeordnet.
Tueren, Schloesser und Taster (Tuerfalle) sind von Haus aus gesperrt.

Sprach-Satelliten (Pagurus OS auf ESP32-S3 mit Mikrofon und Lautsprecher) sprechen per UDP mit dem Sprachdienst;
der schickt jede Aufnahme an POST /api/voice/sat (Schluessel in data/voice/cloud.key, legt die Cloud beim Start an).
Raum des Satelliten = Raum des Geraets in der Cloud – „Licht an“ meint dann das Licht dort.
"""
import asyncio
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from collections import deque
from difflib import SequenceMatcher
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response

from core import DATA, dev_name, now_local, q, set_setting, setting, today

ENABLED = os.environ.get("VOICE", "0") == "1"
VOICE_URL = os.environ.get("VOICE_URL") or ("http://voice:10300" if Path("/.dockerenv").exists()
                                            else "http://127.0.0.1:10300")
BUS = None
LOG = deque(maxlen=60)
router = APIRouter()
KEY_FILE = DATA / "voice" / "cloud.key"               # gemeinsamer Ordner mit dem Sprachdienst (./data/voice)
KEY_PATHS = ("/api/voice/sat",)                       # nur mit Schluessel des Sprachdienstes, ohne Anmeldung
_key = ""

ON = ("an", "ein", "einschalten", "anschalten", "anmachen", "aktivieren", "starten", "start")
OFF = ("aus", "ausschalten", "ausmachen", "abschalten", "deaktivieren", "stoppen")
TOGGLE = ("um", "umschalten")
UP = ("hoch", "auf", "oeffnen", "oeffne", "rauf", "aufmachen", "hochfahren", "nach oben")
DOWN = ("runter", "zu", "schliessen", "schliesse", "herunter", "zumachen", "runterfahren", "ab", "nach unten", "unten")
STOP = ("stopp", "stop", "halt", "anhalten", "stehen", "stoppe")
LIGHT_W = ("licht", "lichter", "lampe", "lampen", "leuchte", "leuchten", "beleuchtung", "spot", "spots")
COVER_W = ("rollo", "rollos", "rollladen", "rolladen", "rolllaeden", "rollaeden", "jalousie", "jalousien", "markise",
           "rolo", "rolos", "beschattung", "rollaladen")
CLIMA_W = ("klima", "klimaanlage", "klimageraet", "klimaanlagen", "klimas")
FAN_W = ("ventilator", "ventilatoren", "deckenventilator")
MODES = {"heizen": "heat", "heizung": "heat", "heize": "heat", "waerme": "heat", "kuehlen": "cool", "kuehle": "cool",
         "kuehlung": "cool", "entfeuchten": "dry", "trocknen": "dry", "lueften": "fan", "umluft": "fan",
         "automatik": "auto", "automatisch": "auto"}
FILL = {"bitte", "mal", "doch", "jetzt", "gleich", "schnell", "das", "den", "die", "der", "dem", "des", "im", "in", "am",
        "beim", "vom", "von", "zum", "zur", "mir", "mach", "mache", "macht", "machen", "schalte", "schalt", "schaltet",
        "schalten", "stelle", "stell", "setze", "setz", "fahre", "fahr", "kannst", "du", "hey", "hallo", "okay", "ok",
        "pagurus", "jarvis", "mycroft", "rhasspy", "und", "ist", "es", "auch", "noch", "einmal", "dann", "sofort", "gerade", "wieder", "alle", "alles",
        "ganze", "ganzen", "eine", "einen", "ein", "auf", "bei", "fuer", "mit", "wir", "ihr", "sie", "er", "danke",
        "lass", "lasse", "dreh", "drehe", "prozent", "%", "grad", "stufe", "bis", "uns", "unser", "unsere"}
NUMW = {"null": 0, "eins": 1, "einen": 1, "eine": 1, "zwei": 2, "zwo": 2, "drei": 3, "vier": 4, "fuenf": 5,
        "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwoelf": 12, "dreizehn": 13,
        "vierzehn": 14, "fuenfzehn": 15, "sechzehn": 16, "siebzehn": 17, "achtzehn": 18, "neunzehn": 19,
        "zwanzig": 20, "dreissig": 30, "vierzig": 40, "fuenfzig": 50, "sechzig": 60, "siebzig": 70, "achtzig": 80,
        "neunzig": 90, "hundert": 100, "einhundert": 100}
LIGHT_RE = re.compile(r"licht|lampe|leuchte|spot|led|strahler|beleuchtung", re.I)
DOOR_RE = re.compile(r"t(ü|ue)r|schlo(ss|ß)|falle|\btor\b|garage|door|lock|öffner|oeffner", re.I)
GENERIC = set(LIGHT_W) | set(COVER_W) | set(CLIMA_W) | set(FAN_W) | FILL
WAKE = ("hey", "hallo", "okay", "ok", "hi", "he", "pagurus", "pagurous", "pagorus")


# ======================= Einstellungen =======================
def cfg():
    c = setting("voice") or {}
    c.setdefault("reply", True)          # Antworten vorlesen (Test in der Oberflaeche, Satelliten)
    c.setdefault("doors", False)         # Tueren, Schloesser, Taster per Sprache
    c.setdefault("off", [])              # Schluessel, die per Sprache nicht gehen (dev:<id>, scene:<id>)
    c.setdefault("alias", {})            # Schluessel -> "Name 1, Name 2" (zusaetzliche Sprachnamen, auch room:<Raum>)
    c.setdefault("speed", 1.0)           # Sprechtempo der Antworten
    return c


# ======================= Text aufbereiten =======================
def norm(s):
    s = str(s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("_", " "), ("-", " "), ("/", " "), ("é", "e")):
        s = s.replace(a, b)
    s = re.sub(r"(\d),(\d)", r"\1.\2", s)
    s = re.sub(r"(\d)\s*%", r"\1 %", s)
    s = re.sub(r"[^a-z0-9. %]", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    return " ".join(s.split())


def _word_num(w):
    if w in NUMW:
        return NUMW[w]
    m = re.fullmatch(r"(ein|zwei|drei|vier|fuenf|sechs|sieben|acht|neun)und(zwanzig|dreissig|vierzig|fuenfzig|"
                     r"sechzig|siebzig|achtzig|neunzig)", w)
    if m:
        return NUMW["eins" if m.group(1) == "ein" else m.group(1)] + NUMW[m.group(2)]
    return None


def numbers(toks):
    """Zahlen aus Ziffern und Zahlwoertern; „22 komma 5“, „21 einhalb“ -> 22.5 / 21.5. Artikel („ein“, „eine“)
    zaehlen nur vor einer Einheit als Zahl."""
    out = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if re.fullmatch(r"\d+(\.\d+)?", t):
            v = float(t)
        elif t in ("ein", "einen", "eine"):
            v = 1.0 if i + 1 < len(toks) and toks[i + 1] in ("grad", "prozent", "%", "stufe") else None
        else:
            v = _word_num(t)
        if v is not None:
            if i + 2 < len(toks) and toks[i + 1] == "komma" and (toks[i + 2].isdigit() or _word_num(toks[i + 2]) is not None):
                d = toks[i + 2] if toks[i + 2].isdigit() else str(_word_num(toks[i + 2]))
                v = float(f"{int(v)}.{d}")
                i += 2
            elif i + 1 < len(toks) and toks[i + 1] == "einhalb":
                v += 0.5
                i += 1
            out.append(float(v))
        i += 1
    return out


def _stem(w):
    for suf in ("en", "n", "e", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tok_match(a, b):
    """Wie gut passt Wort a (aus einem Namen) auf Wort b (aus dem Satz)? 0..1 – auch Wortteile („kueche“ in
    „kuechenlicht“) und kleine Hoerfehler der Erkennung („koeche“)."""
    if a == b:
        return 1.0
    if len(a) >= 4 and (a in b or _stem(a) in b):
        return 0.9
    if len(b) >= 4 and b in a:
        return 0.8
    if len(a) < 3 or len(b) < 3:
        return 0.0
    r = SequenceMatcher(None, a, b).ratio()
    return r if r >= 0.8 or (r >= 0.72 and min(len(a), len(b)) >= 7) else 0.0


def name_score(name_toks, utt):
    if not name_toks:
        return 0.0
    return sum(max((tok_match(t, u) for u in utt), default=0) for t in name_toks) / len(name_toks)


def _toks(name):
    return [t for t in norm(name).split() if not (t.isdigit() and len(t) == 1)] or norm(name).split()


def clean(name):
    return " ".join(str(name or "").replace("_", " ").split())


# ======================= Wissen aus der Cloud =======================
def _aliases(c, key):
    return [a.strip() for a in re.split(r"[,;]", str(c["alias"].get(key) or "")) if a.strip()]


def entities(c=None, scope=None):
    """Alle Geraete, Raeume und Szenen mit Namen, Art und Freigabe fuer die Sprache.
    scope (z. B. MeshCore): {"read": Geraete-IDs, "ctl": Geraete-IDs, "scenes": Szenen-IDs, "why": Text} – nur diese
    Geraete sind sichtbar, nur ctl/scenes schaltbar, unabhaengig von den Spracheinstellungen."""
    c = c or cfg()
    off = set(c["off"])
    try:
        import matter
        mkind = (matter.cfg().get("kind") or {})
    except Exception:
        mkind = {}
    devs = []
    for r in q("SELECT * FROM devices WHERE hidden=0"):
        comp = r["comp"] or ""
        kind = comp.split(":")[0]
        st = json.loads(r["status"] or "{}")
        name = clean(r["name"] or dev_name(r["id"]))
        if "~" in r["id"] and not r["name"]:
            base = q("SELECT name FROM devices WHERE id=?", (r["id"].split("~")[0],), one=True)
            name = clean(f"{(base['name'] if base and base['name'] else r['id'].split('~')[0])} {int(r['id'].split('~')[1]) + 1}")
        base = {"id": r["id"], "room": r["room"] or "", "online": bool(r["online"]), "locked": bool(r["locked"]),
                "st": st, "comp": comp, "push": float(r["push"] or 0)}
        ents = []
        if kind == "fan":                              # Deckenventilator am IR-Sender: Licht und Ventilator getrennt
            if "light" in st or st.get("light_toggle"):
                ents.append({**base, "key": f"dev:{r['id']}|light", "k": "fanlight",
                             "name": name if LIGHT_RE.search(name) else f"{name} Licht"})
            ents.append({**base, "key": f"dev:{r['id']}|fan", "k": "fan",
                         "name": "Ventilator" + name[5:] if name.lower().startswith("licht ") else
                         (name if re.search(r"ventilator|lüfter|luefter", name, re.I) else f"{name} Ventilator")})
        else:
            if kind == "cover":
                k = "cover"
            elif kind == "climate":
                k = "climate"
            elif kind == "lock":
                k = "lock"
            elif kind == "camera":
                k = "camera"
            elif st.get("meter_only") or kind in ("pm1", "em", "emdata"):
                k = "meter"
            elif kind in ("light", "cct", "rgbw"):
                k = "light"
            elif kind == "switch":
                k = "door" if r["push"] else (
                    "light" if mkind.get(r["id"]) == "light" or LIGHT_RE.search(name) else "switch")
            else:
                k = "sensor"
            ents.append({**base, "key": f"dev:{r['id']}", "k": k, "name": name})
        for e in ents:
            e["dim"] = kind in ("light", "cct", "rgbw")
            e["door"] = e["k"] in ("lock", "door") or (e["k"] == "switch" and bool(DOOR_RE.search(e["name"])))
            e["alias"] = _aliases(c, e["key"])
            e["names"] = [_toks(n) for n in [e["name"]] + e["alias"]]
            e["voice"] = e["key"] not in off and e["k"] not in ("camera",) and (not e["door"] or bool(c["doors"]))
            if scope is not None:
                if r["id"] not in scope["read"] and r["id"] not in scope["ctl"]:
                    continue
                e["voice"] = r["id"] in scope["ctl"] and e["k"] != "camera"
                e["nope"] = scope.get("why")
            devs.append(e)
    rooms = {}
    for d in devs:
        if d["room"]:
            rooms.setdefault(d["room"], [_toks(d["room"])])
    for rn in list(rooms):
        rooms[rn] += [_toks(a) for a in _aliases(c, f"room:{rn}")]
    scenes = []
    for r in q("SELECT id, name FROM scenes ORDER BY sort, name"):
        key = f"scene:{r['id']}"
        al = _aliases(c, key)
        scenes.append({"key": key, "id": r["id"], "name": clean(r["name"]), "alias": al,
                       "names": [_toks(n) for n in [r["name"]] + al],
                       "voice": key not in off if scope is None else str(r["id"]) in scope["scenes"]})
    return devs, rooms, scenes


def prompt_words(ents=None):
    """Namen als Hinweis fuer Whisper – verbessert die Erkennung eigener Bezeichnungen deutlich."""
    devs, rooms, scenes = ents or entities()
    names = [d["name"] for d in devs if d["voice"] and d["k"] not in ("sensor", "meter")]
    names += [a for d in devs if d["voice"] for a in d["alias"]]
    names += list(rooms) + [s["name"] for s in scenes if s["voice"]] + [a for s in scenes if s["voice"] for a in s["alias"]]
    names = list(dict.fromkeys(n for n in names if n))
    return ("Licht, Rollo, Rollladen, Klima, Ventilator, Szene, Prozent, Grad. " + ", ".join(names))[:780]


def find_room(utt, rooms):
    best, score = None, 0.0
    for rn, alts in rooms.items():
        s = max(name_score(t, utt) for t in alts)
        if s > score or (s == score and best and len(rn) > len(best)):
            best, score = rn, s
    return best if score >= 0.85 else None


def dev_score(d, utt, room=None):
    """Passt der Satz auf das Geraet? Bewertet werden die eigenen Namensteile (ohne „Licht“, „Rollo“ …)."""
    best = 0.0
    for toks in d["names"]:
        spec = [t for t in toks if t not in GENERIC]
        s = name_score(spec or toks, utt)
        if spec and s and len(spec) < len(toks) and name_score([t for t in toks if t in GENERIC], utt) >= 0.8:
            s += 0.05                                 # „Licht Treppe“: auch „Licht“ gesagt
        best = max(best, s)
    if best and room and d["room"] == room:
        best += 0.25
    return best


def find_devices(utt, devs, room=None):
    """-> [(punkte, geraet)] absteigend"""
    sc = [(dev_score(d, utt, room), d) for d in devs]
    return sorted([x for x in sc if x[0] > 0], key=lambda x: -x[0])


def specific(utt, devs, rooms):
    """Nennt der Satz ein bestimmtes Geraet (nicht nur Raum + „Licht“)? -> bestes Geraet oder None"""
    room_toks = {t for alts in rooms.values() for a in alts for t in a}
    rest = [u for u in utt if u not in GENERIC and u not in ON + OFF + UP + DOWN + STOP + TOGGLE]
    if not rest:
        return None
    best, bs = None, 0.0
    for d in devs:
        for toks in d["names"]:
            spec = [t for t in toks if t not in GENERIC]
            if not spec or all(any(tok_match(t, r) >= 0.9 for r in room_toks) for t in spec):
                continue                              # Name besteht nur aus Raum und Gattung („Licht Küche“)
            s = name_score(spec, rest)
            if s >= 0.85 and s > bs:
                best, bs = d, s
    return best


# ======================= Ausfuehren =======================
def _check(d, online=True):
    if not d["voice"]:
        raise RuntimeError(f"{d['name']} ist {d.get('nope') or 'für die Sprache gesperrt'}")
    if d["locked"]:
        raise RuntimeError(f"{d['name']} ist auf „nur Anzeige“ gestellt")
    if online and not d["online"]:
        raise RuntimeError(f"{d['name']} ist nicht erreichbar")


def _switch(d, mode):
    import engine
    _check(d)
    if d["k"] in ("fan", "fanlight"):
        return _fan(d, mode)
    errs = engine.do_switch(f"dev:{d['id']}", mode)
    if errs:
        raise RuntimeError("; ".join(errs))


def _fan(d, mode, speed=None):
    import matter
    _check(d)
    st, key = d["st"], d["key"][4:]
    if d["k"] == "fanlight":
        if mode in ("on", "off") and "light" in st:
            BUS.fan(d["id"], "light_on" if mode == "on" else "light_off")
        else:                                         # nur Umschalt-Taste: Zustand merken wie die Matter-Bridge
            want = (not matter.FAN_ON.get(key, False)) if mode == "toggle" else mode == "on"
            if mode == "toggle" or matter.FAN_ON.get(key, False) != want:
                BUS.fan(d["id"], "light")
            matter.FAN_ON[key] = want
        return
    if speed is not None:
        if "output" in st and st.get("speeds"):
            BUS.fan(d["id"], "speed", max(1, min(int(st["speeds"]), int(speed))))
            return
        raise RuntimeError(f"{d['name']}: Stufen gehen nur mit Fernbedienung mit Stufentasten")
    if mode in ("on", "off") and "output" in st:
        BUS.fan(d["id"], mode)
    else:
        want = (not matter.FAN_ON.get(key, False)) if mode == "toggle" else mode == "on"
        if mode == "toggle" or matter.FAN_ON.get(key, False) != want:
            BUS.fan(d["id"], "toggle")
        matter.FAN_ON[key] = want


def _cover(d, act, pos=None):
    import engine
    _check(d)
    if act == "stop":
        BUS.switch(d["id"], cover="stop")
        return
    errs = engine.do_switch(f"dev:{d['id']}", f"pos:{int(pos)}" if act == "pos" else ("on" if act == "open" else "off"))
    if errs:
        raise RuntimeError("; ".join(errs))


def _climate(d, p):
    import roomctl
    from bus import set_status
    if "on" in p or not d["voice"] or not d["online"]:
        _check(d)                                     # „nur Anzeige“ sperrt bei Klimageraeten nur Ein/Aus
    if set(p) == {"target_C"} and roomctl.active(d["id"]):
        roomctl.set_wish(d["id"], float(p["target_C"]))
        return
    p = roomctl.filter_set(d["id"], {"id": 0, **p})
    BUS.rpc(d["id"], "Climate.Set", p)
    set_status(d["id"], "climate:0", BUS.rpc(d["id"], "Climate.GetStatus", {"id": 0}), merge=True)


def _door(d, act):
    """Tuer/Schloss: nur wenn in den Einstellungen freigegeben (sonst ist d['voice'] False)."""
    _check(d, online=d["k"] != "lock")              # Nuki schlaeft zwischendurch – Befehl wartet kurz
    if d["k"] == "lock":
        import nuki
        # Gilt nur 30 s: Ein Sprachbefehl soll nicht Minuten spaeter beim Aufwachen des Schlosses ausgefuehrt werden
        nuki.command(d["id"], {"open": "unlatch", "unlock": "unlock", "lock": "lock"}[act], ttl=30)
    elif act == "open":                               # Taster/Tuerfalle: kurz einschalten
        cid = int((d["comp"] or "switch:0").split(":")[1] or 0)
        BUS.rpc(d["id"], "Switch.Set", {"id": cid, "on": True, "toggle_after": d["push"] or 1.0})
    else:
        raise RuntimeError(f"{d['name']} kann nur öffnen")


def _say_list(names, conj="und"):
    names = [clean(n) for n in names]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {conj} " + names[-1]


def _num_de(v, dec=1):
    return (f"{v:.{dec}f}".rstrip("0").rstrip(".") if dec else f"{v:.0f}").replace(".", ",")


def _in(room):
    return f"im {room}" if room else ""


def _temps(devs, room, hum=False, scoped=False):
    """Werte aus der Fuehler-Tabelle (alle Fuehler der Cloud) und von Klimaanlagen des Raums.
    scoped: nur Fuehler der uebergebenen Geraete (MeshCore-Freigabe)."""
    ids = {d["id"].split("~")[0] for d in devs if d["room"] == room} if room else \
        ({d["id"].split("~")[0] for d in devs} if scoped else None)
    lim = time.time() - 6 * 3600
    vals = []
    for r in q("SELECT dev, comp, value, ts FROM sensors WHERE comp LIKE ?", ("humidity:%" if hum else "temperature:%",)):
        if r["value"] is None or r["ts"] < lim or (ids is not None and r["dev"] not in ids):
            continue
        vals.append(float(r["value"]))
    if not hum:
        for d in devs:
            if d["k"] == "climate" and d["online"] and (room is None or d["room"] == room):
                v = d["st"].get("ext_temperature_C", d["st"].get("current_C"))
                if isinstance(v, (int, float)):
                    vals.append(float(v))
    return vals


# ======================= Befehl verstehen =======================
def handle(text, room=None, execute=True, scope=None):
    """-> {"ok", "reply", "intent", "done": [...], "text"}. room = Raum des Mikrofons (Vorgabe, wenn keiner genannt)."""
    t0 = time.time()
    c = cfg()
    devs, rooms, scenes = entities(c, scope)
    res = {"ok": False, "reply": "", "intent": "", "done": [], "text": text, "room": room or ""}

    def out(ok, reply, intent, done=()):
        res.update(ok=ok, reply=" ".join(clean(reply).split()), intent=intent, done=list(done),
                   ms=int((time.time() - t0) * 1000))
        return res

    utt = norm(text).split()
    while utt and utt[0] in WAKE:                     # „Hey Pagurus, …“
        utt = utt[1:]
    n = " ".join(utt)
    if not utt:
        return out(False, "Ich habe nichts verstanden.", "leer")
    if room and room not in rooms:
        room = next((r for r in rooms if norm(r) == norm(room)), room)
    said_room = find_room(utt, rooms)
    ctx_room = said_room or room
    nums = numbers(utt)
    has = lambda words: any(w in utt or (" " in w and w in n) for w in words)    # noqa: E731
    has_part = lambda parts: any(any(p in u for p in parts) for u in utt)          # noqa: E731
    question = utt[0] in ("wie", "wieviel", "welche", "welcher", "welches", "was", "wo", "wann", "ist", "sind",
                          "laeuft", "brennt", "steht") or "?" in str(text)
    act_devs = [d for d in devs if d["k"] not in ("sensor", "meter", "camera")]
    sp_all = specific(utt, act_devs, rooms)          # Geraet beim Namen genannt (auch ohne „Rollo“, „Klima“ …)
    sp_kind = sp_all["k"] if sp_all else ""

    # --- Abbrechen, Hilfe
    if n in ("abbrechen", "nichts", "vergiss es", "egal", "danke", "stopp", "stop"):
        return out(True, "", "abbrechen")
    if n.startswith(("was kannst du", "hilfe")):
        return out(True, "Ich schalte Licht und Geräte, fahre Rollos, stelle Klima und Ventilatoren, starte Szenen "
                         "und sage dir Temperatur, Strom und Uhrzeit.", "hilfe")

    # --- Uhrzeit und Datum
    if has(("spaet", "uhrzeit")) or n.startswith(("wie viel uhr", "wieviel uhr")):
        t = now_local()
        return out(True, f"Es ist {t.hour} Uhr {t.minute}." if t.minute else f"Es ist {t.hour} Uhr.", "zeit")
    if question and (has(("datum",)) or (has(("tag", "heute")) and has(("welcher", "welchen", "was")))):
        t = now_local()
        wd = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")[t.weekday()]
        mo = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
              "November", "Dezember")[t.month - 1]
        return out(True, f"Heute ist {wd}, der {t.day}. {mo}.", "datum")

    # --- Abfragen: Temperatur / Feuchte
    if question and (has(("warm", "kalt", "temperatur", "grad", "heiss")) or has_part(("feucht",))):
        hum = has_part(("feucht",))
        what = "Feuchte" if hum else "Temperatur"
        if ("draussen" in utt or "aussen" in utt or "draussen" in n) and not hum:
            import panel
            o = panel._outdoor()
            return out(o is not None, f"Draußen sind es {_num_de(o)} Grad." if o is not None else
                       "Für draußen habe ich keinen Wert.", "temperatur")
        vals = _temps(devs, ctx_room, hum, scope is not None)
        if (not vals or not ctx_room) and not said_room and not hum:
            import panel
            o = panel._outdoor()
            if o is not None:
                return out(True, f"{('Im ' + ctx_room + ' kenne ich keinen Fühler. ') if ctx_room else ''}"
                                 f"Draußen sind es {_num_de(o)} Grad.", "temperatur")
        if not vals:
            return out(False, f"Für {'den Raum ' + ctx_room if ctx_room else 'diese Frage'} habe ich keinen "
                              f"{what}fühler.", "temperatur")
        if not ctx_room and len(vals) > 1:
            return out(False, "Welcher Raum?", "temperatur")
        v = sum(vals) / len(vals)
        val = f"{_num_de(v, 0)} Prozent Luftfeuchte" if hum else f"{_num_de(v)} Grad"
        return out(True, f"Im {ctx_room} sind es {val}." if ctx_room else f"Es sind {val}.", "temperatur")

    # --- Abfragen: Strom
    if question and has(("strom", "verbrauch", "verbrauchen", "leistung", "watt", "brauchen", "braucht")):
        em = [d for d in devs if d["online"] and ("em" in d["st"] or "phases" in d["st"]) and "~" not in d["id"]]
        if em and not said_room:                      # Hauptzaehler (3EM): ganzes Haus
            w = sum(float(d["st"].get("apower") or 0) for d in em)
            ids = [d["id"] for d in em]
        else:
            sel = [d for d in devs if d["online"] and (not said_room or d["room"] == said_room)
                   and not ("em" in d["st"] or "phases" in d["st"])]
            w = sum(float(d["st"].get("apower") or 0) for d in sel)
            ids = [d["id"] for d in sel]
        wh = 0.0
        if ids:
            r = q(f"SELECT SUM(wh) AS wh FROM energy WHERE day=? AND dev IN ({','.join('?' * len(ids))})",
                  (today(), *ids), one=True)
            wh = float(r["wh"] or 0) if r else 0.0
        p = f"{_num_de(w / 1000, 1)} Kilowatt" if abs(w) >= 1000 else f"{_num_de(w, 0)} Watt"
        return out(True, f"{('Im ' + said_room + ' ') if said_room else ''}{'g' if said_room else 'G'}erade "
                         f"{p}, heute bisher {_num_de(wh / 1000, 1)} Kilowattstunden.", "strom")

    # --- Abfragen: Zustand
    if utt[0] in ("ist", "sind", "laeuft", "brennt", "steht", "leuchtet") and len(utt) > 1:
        rest = utt[1:]
        sp = specific(rest, devs, rooms)
        cand = find_devices(rest, devs, ctx_room)
        d = sp or (cand[0][1] if cand and cand[0][0] >= 0.5 else None)
        if not d and has_part(LIGHT_W) and ctx_room:
            lights = [x for x in devs if x["room"] == ctx_room and x["k"] in ("light", "fanlight")]
            if lights:
                on = [x["name"] for x in lights if x["st"].get("output") or x["st"].get("light")]
                return out(True, f"Im {ctx_room} ist {'alles aus' if not on else 'an: ' + _say_list(on)}.", "zustand")
        if not d:
            return out(False, "Das Gerät kenne ich nicht.", "zustand")
        st = d["st"]
        if not d["online"]:
            return out(True, f"{d['name']} ist nicht erreichbar.", "zustand")
        if d["k"] == "cover":
            pos = st.get("current_pos")
            txt = {"opening": "am Öffnen", "closing": "am Schließen"}.get(st.get("state")) or (
                "offen" if pos == 100 else "zu" if pos == 0 else f"auf {pos} Prozent" if pos is not None else
                {"open": "offen", "closed": "zu"}.get(st.get("state"), "in unbekannter Stellung"))
            return out(True, f"{d['name']} ist {txt}.", "zustand")
        if d["k"] == "lock":
            txt = st.get("state_txt") or "unbekannt"
            if st.get("door_txt") and st.get("door") in (2, 3):
                txt += f", die Tür ist {st['door_txt']}"
            return out(True, f"{d['name']}: {txt}.", "zustand")
        if "contact" in st:
            return out(True, f"{d['name']} ist {'offen' if st['contact'] else 'zu'}.", "zustand")
        import engine
        a = engine.appliance(d["id"])
        if a and a["state"]:
            txt = {"running": "läuft", "done": "ist fertig", "idle": "ist aus", "off": "ist aus"}.get(a["state"], a["state"])
            return out(True, f"{d['name']} {txt}.", "zustand")
        if d["k"] == "fanlight":
            if "light" in st:
                return out(True, f"{d['name']} ist {'an' if st['light'] else 'aus'}.", "zustand")
            return out(True, f"Den Zustand von {d['name']} kenne ich nicht.", "zustand")
        if d["k"] == "fan" and "output" in st:
            return out(True, f"{d['name']} ist {'an, Stufe ' + str(st.get('speed')) if st['output'] else 'aus'}.", "zustand")
        if d["k"] == "climate":
            m = {"heat": "heizt", "cool": "kühlt", "dry": "entfeuchtet", "fan": "lüftet", "auto": "regelt automatisch"}
            if st.get("on") or st.get("output"):
                return out(True, f"{d['name']} {m.get(st.get('mode'), 'ist an')}, Soll {_num_de(st.get('target_C') or 0)} Grad.",
                           "zustand")
            return out(True, f"{d['name']} ist aus.", "zustand")
        if "output" in st:
            b = f" mit {st['brightness']} Prozent" if st.get("output") and st.get("brightness") is not None and d["dim"] else ""
            return out(True, f"{d['name']} ist {'an' if st['output'] else 'aus'}{b}.", "zustand")
        return out(False, f"Den Zustand von {d['name']} kenne ich nicht.", "zustand")

    # --- Szenen
    best, bs = None, 0.0
    for sc in scenes:
        if room and all(t in GENERIC or t in ON + OFF for t in sc["names"][0]) and len(sc["names"]) == 1:
            continue                                  # Szene „Licht aus“: am Mikrofon im Raum gilt das Raumlicht
        s = max(name_score(t, utt) for t in sc["names"])
        if s > bs:
            best, bs = sc, s
    scene_kw = has(("modus", "stimmung")) or has_part(("szene", "scene"))   # auch „Szenefernsehen“
    if best:
        used = {u for u in utt for t in best["names"] for x in t if tok_match(x, u) >= 0.8}
        rest = [u for u in utt if u not in used and u not in FILL and u not in ("szene", "scene", "modus", "starten",
                                                                                "start", "aktivieren", "los")]
        if (bs >= 0.99 and len(rest) <= 1 and not (rest and find_room(rest, rooms))) or (scene_kw and bs >= 0.6):
            if not best["voice"]:
                return out(False, f"Die Szene {best['name']} ist {'hier nicht freigegeben' if scope else 'für die Sprache gesperrt'}.", "szene")
            if execute:
                import engine
                errs = engine.run_scene(best["id"])
                if errs:
                    return out(False, f"Szene {best['name']}: {'; '.join(errs)[:160]}", "szene")
            return out(True, f"Szene {best['name']}.", "szene", [best["key"]])
    if scene_kw:
        return out(False, "Diese Szene kenne ich nicht.", "szene")

    # --- Tueren und Schloesser
    if (has_part(("tuer", "schloss", "falle")) or has(("tor", "garagentor", "eingang"))) and not has_part(COVER_W) and (
            has(("aufschliessen", "abschliessen", "zuschliessen", "oeffnen", "oeffne", "aufmachen", "auf", "zu",
                 "verriegeln", "entriegeln", "schliessen", "schliess"))):
        doors = [d for d in devs if d["door"]]
        if not doors:
            return out(False, "Ich kenne keine Tür.", "tuer")
        if not c["doors"]:
            return out(False, "Türen und Schlösser schalte ich per Sprache nicht. Das lässt sich unter Einstellungen, "
                              "Sprache freigeben.", "tuer")
        act = ("lock" if has(("abschliessen", "zuschliessen", "verriegeln", "zu", "schliessen", "schliess")) else
               "unlock" if has(("aufschliessen", "entriegeln")) else "open")
        if act != "open":
            doors = [d for d in doors if d["k"] == "lock"] or doors
        cand = find_devices(utt, doors, ctx_room)
        d = cand[0][1] if cand and cand[0][0] >= 0.5 else (doors[0] if len(doors) == 1 else None)
        if not d:
            return out(False, f"Welche Tür? {_say_list([x['name'] for x in doors], 'oder')}?", "tuer")
        if execute:
            try:
                _door(d, act)
            except Exception as e:
                return out(False, str(e), "tuer")
        return out(True, f"{d['name']} {({'lock': 'wird abgeschlossen', 'unlock': 'wird aufgeschlossen', 'open': 'öffnet'})[act]}.",
                   "tuer", [d["key"]])

    # --- Klima
    clima_kw = has_part(CLIMA_W) or sp_kind == "climate"
    if clima_kw or (has(("heizen", "kuehlen", "entfeuchten")) and any(d["k"] == "climate" for d in devs)):
        cl = [d for d in devs if d["k"] == "climate"]
        if not cl:
            return out(False, "Ich kenne keine Klimaanlage.", "klima")
        cand = find_devices(utt, cl, ctx_room)
        inroom = [x for x in cl if ctx_room and x["room"] == ctx_room]
        d = cand[0][1] if cand and cand[0][0] >= 0.5 else (inroom[0] if len(inroom) == 1 else cl[0] if len(cl) == 1 else None)
        if not d:
            return out(False, f"Welche Klimaanlage? {_say_list([x['name'] for x in cl], 'oder')}?", "klima")
        p, say = {}, []
        temps = [v for v in nums if 10 <= v <= 35]
        if temps:
            p["target_C"] = round(temps[0] * 2) / 2
            say.append(f"auf {_num_de(p['target_C'])} Grad")
        elif has(("waermer", "kaelter")):
            cur = float(d["st"].get("target_C") or 22)
            p["target_C"] = cur + (1 if "waermer" in utt else -1)
            say.append(f"auf {_num_de(p['target_C'])} Grad")
        mode = next((MODES[w] for w in utt if w in MODES), None)
        if mode:
            p["mode"], p["on"] = mode, True
            say.append({"heat": "heizt", "cool": "kühlt", "dry": "entfeuchtet", "fan": "lüftet",
                        "auto": "regelt automatisch"}[mode])
        if has_part(("luefter",)):
            fans = [f for f in (d["st"].get("fans") or ["auto", "low", "low_mid", "mid", "mid_high", "high"]) if f != "auto"]
            lv = [int(v) for v in nums if 1 <= v <= len(fans) and v == int(v)]
            if "auto" in utt or "automatisch" in utt:
                p["fan"] = "auto"
                say.append("Lüfter automatisch")
            elif lv:
                p["fan"] = fans[lv[0] - 1]
                say.append(f"Lüfter Stufe {lv[0]}")
        if has(OFF) and "mode" not in p:
            p, say = {"on": False}, ["aus"]
        elif has(ON) and "on" not in p:
            p["on"] = True
            say.insert(0, "an")
        if not p:
            return out(False, f"Was soll {d['name']} tun?", "klima")
        if execute:
            try:
                _climate(d, p)
            except Exception as e:
                return out(False, f"{d['name']}: {e}", "klima")
        return out(True, f"{d['name']} {' '.join(say)}.", "klima", [d["key"]])

    want = "toggle" if has(TOGGLE) else ("on" if has(ON) else "off" if has(OFF) else None)

    # --- Ventilator
    fans = [d for d in devs if d["k"] == "fan" or (d["k"] == "switch" and re.search(r"ventilator|l(ü|ue)fter", d["name"], re.I))]
    if fans and (has_part(FAN_W) or (has_part(("luefter",)) and not clima_kw)) and not has_part(LIGHT_W):
        cand = find_devices(utt, fans, ctx_room)
        inroom = [x for x in fans if ctx_room and x["room"] == ctx_room]
        d = cand[0][1] if cand and cand[0][0] >= 0.5 else (inroom[0] if len(inroom) == 1 else fans[0] if len(fans) == 1 else None)
        if not d:
            return out(False, f"Welcher Ventilator? {_say_list([x['name'] for x in fans], 'oder')}?", "ventilator")
        lv = [int(v) for v in nums if 1 <= v <= 9 and v == int(v)] if d["k"] == "fan" else []
        if not lv and not want:
            return out(False, f"Was soll {d['name']} tun?", "ventilator")
        if execute:
            try:
                if d["k"] == "fan":
                    _fan(d, want or "on", lv[0] if lv and want != "off" else None)
                else:
                    _switch(d, want)
            except Exception as e:
                return out(False, str(e), "ventilator")
        what = f"Stufe {lv[0]}" if lv and want != "off" else {"on": "an", "off": "aus", "toggle": "umgeschaltet"}[want]
        return out(True, f"{d['name']} {what}.", "ventilator", [d["key"]])

    # --- Rollladen
    if has_part(COVER_W) or sp_kind == "cover" or any(tok_match(w, u) >= 0.72 for w in ("rollladen", "rollo") for u in utt):
        cov = [d for d in devs if d["k"] == "cover"]
        if not cov:
            return out(False, "Ich kenne keine Rollläden.", "rollo")
        pct = [v for v in nums if 0 <= v <= 100]
        act = ("stop" if has(STOP) else
               "pos" if pct and (has(("prozent", "%")) or ("auf" in utt and not has(("hoch", "runter", "zu")))) else
               "half" if has(("halb", "halbe", "mitte")) else
               "open" if has(UP) or want == "on" else "close" if has(DOWN) or want == "off" else None)
        if act == "half":
            act, pct = "pos", [50]
        if not act:
            return out(False, "Soll der Rollladen hoch oder runter?", "rollo")
        sp = specific(utt, cov, rooms)
        cand = find_devices(utt, cov, ctx_room)
        in_room = lambda rn: [d for d in cov if d["room"] == rn]       # noqa: E731
        plural = has(("rollos", "rolllaeden", "rollaeden", "jalousien", "rolos"))
        scope = said_room                              # fuer die Antwort: Rollläden im …
        if sp and "alle" not in utt:
            targets = [sp]
        elif said_room:
            targets = in_room(said_room)
        elif "alle" in utt:
            targets = cov
        elif plural and room and in_room(room):
            targets, scope = in_room(room), room
        elif plural:
            targets = cov
        elif cand and cand[0][0] >= 0.5:
            targets = [cand[0][1]]
        elif room and in_room(room):
            targets, scope = in_room(room), room
        elif len(cov) == 1:
            targets = cov
        elif act == "stop":                            # „Rollo stopp“: alle, die gerade fahren
            targets = [d for d in cov if d["st"].get("state") in ("opening", "closing")] or cov
        else:
            return out(False, "Welcher Rollladen?", "rollo")
        if not targets:
            return out(False, f"Im {ctx_room} kenne ich keinen Rollladen." if ctx_room else "Welcher Rollladen?", "rollo")
        errs, done = [], []
        for d in targets:
            try:
                if execute:
                    _cover(d, act, pct[0] if act == "pos" else None)
                done.append(d["key"])
            except Exception as e:
                errs.append(str(e))
        many = len(targets) > 1
        what = {"open": "fahren hoch" if many else "fährt hoch", "close": "fahren runter" if many else "fährt runter",
                "stop": "halten an" if many else "hält an",
                "pos": f"{'fahren' if many else 'fährt'} auf {int(pct[0]) if pct else 0} Prozent"}[act]
        subj = targets[0]["name"] if not many else (f"Die Rollläden im {scope}" if scope else "Alle Rollläden")
        if not done:
            return out(False, "; ".join(errs) or "Hat nicht geklappt.", "rollo")
        return out(True, f"{subj} {what}." + (f" Nicht erreichbar: {len(errs)}." if errs and many else
                                              f" {errs[0]}" if errs else ""), "rollo", done)

    # --- Licht / Schalter / Dimmen
    pct = [v for v in nums if 0 <= v <= 100]
    dim = None
    if pct and (has(("prozent", "%", "helligkeit")) or (not want and len(pct) == 1)):
        dim = int(pct[0])
    elif has(("heller", "dunkler")):
        dim = "+" if "heller" in utt else "-"
    elif has(("hell", "voll", "maximal", "maximum", "volle")) and not want:
        dim = 100
    elif has(("gedimmt", "schwach", "minimal", "minimum")) and not want:
        dim = 10
    if not want and dim is None:
        return out(False, f"Das habe ich nicht verstanden: „{clean(text)}“", "unbekannt")
    sw = [d for d in act_devs if d["k"] in ("switch", "light", "fanlight", "door")]
    light_kw = has_part(("licht", "lampe", "leucht", "beleuchtung", "lichter"))
    sp = specific(utt, sw, rooms)
    group = (has(("alle", "alles", "lichter", "lampen")) or (light_kw and not sp and (said_room or room))) and not sp
    if group:
        targets = [d for d in sw if (not ctx_room or d["room"] == ctx_room) and d["k"] in ("light", "fanlight")
                   and d["voice"]]
        if not targets:
            return out(False, f"Im {ctx_room} kenne ich kein Licht." if ctx_room else "Ich kenne keine Lichter.", "licht")
        if dim is not None:
            targets = [d for d in targets if d["dim"]] or targets
    else:
        cand = [x for x in find_devices(utt, sw, ctx_room) if x[0] >= 0.5]
        if sp:
            cand = [(9.0, sp)] + cand
        if not cand:
            if light_kw:
                return out(False, "Welches Licht? Sag den Raum dazu.", "schalten")
            return out(False, f"Das Gerät habe ich nicht gefunden: „{clean(text)}“", "schalten")
        s, d = cand[0]
        tie = [x for sx, x in cand[1:] if abs(sx - s) < 0.05 and x["key"] != d["key"]]
        if tie and not sp:
            return out(False, f"Meinst du {_say_list([d['name']] + [x['name'] for x in tie[:2]], 'oder')}?", "schalten")
        targets = [d]
    errs, done = [], []
    for d in targets:
        try:
            if dim is not None and d["dim"]:
                cur = int(d["st"].get("brightness") or 50) if d["st"].get("output") else 0
                b = dim if isinstance(dim, int) else max(5, min(100, cur + (25 if dim == "+" else -25)))
                if execute:
                    _switch(d, "off" if b <= 0 else f"dim:{b}")
            elif dim is not None and want is None:
                raise RuntimeError(f"{d['name']} lässt sich nicht dimmen")
            elif d["k"] == "door":
                raise RuntimeError(f"{d['name']}: dafür „{d['name']} öffnen“ sagen")
            elif execute:
                _switch(d, want)
            done.append(d["key"])
        except Exception as e:
            errs.append(str(e))
    if dim is not None and done:
        what = f"auf {dim} Prozent" if isinstance(dim, int) else ("heller" if dim == "+" else "dunkler")
    else:
        what = {"on": "an", "off": "aus", "toggle": "umgeschaltet"}.get(want, "")
    if len(targets) == 1:
        reply = f"{targets[0]['name']} {what}." if done else (errs[0] if errs else "Hat nicht geklappt.")
    else:
        reply = (f"{'Licht ' + _in(ctx_room) if ctx_room else 'Alle Lichter'} {what}." if done else
                 (errs[0] if errs else "Hat nicht geklappt.")) + (f" Nicht erreichbar: {len(errs)}." if errs and done else "")
    return out(bool(done), reply, "schalten", done)


PENDING = {}                                          # Quelle -> (Zeit, Satz), wenn die Antwort eine Rueckfrage war


def ask(text, room=None, execute=True, src="web"):
    """handle() mit Rueckfrage: Auf „Welcher Rollladen?“ reicht als naechster Satz „Terrasse“."""
    prev = PENDING.pop(src, None)
    res = None
    if prev and time.time() - prev[0] < 30 and len(norm(text).split()) <= 4:
        r2 = handle(f"{prev[1]} {text}", room, execute)
        # zusammen verstanden, aber nicht geklappt (z. B. nicht erreichbar): trotzdem diese Antwort –
        # ausser die Antwort allein ist ein eigener gueltiger Befehl
        if r2["ok"] or (not r2["reply"].endswith("?") and not handle(text, room, False)["ok"]):
            res = r2
            res["text"] = text
    if res is None:
        res = handle(text, room, execute)
    if not res["ok"] and res["reply"].endswith("?"):
        PENDING[src] = (time.time(), text)
    return res


# ======================= Sprachdienst =======================
def _post(path, data, ctype, timeout=30):
    req = urllib.request.Request(VOICE_URL.rstrip("/") + path, data=data, method="POST", headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("detail")
        except Exception:
            msg = str(e)
        raise RuntimeError(msg)


def _get(path, timeout=4):
    with urllib.request.urlopen(VOICE_URL.rstrip("/") + path, timeout=timeout) as r:
        return json.loads(r.read())


def stt(audio, rate=16000, prompt=""):
    body = _post(f"/stt?rate={int(rate)}&prompt={urllib.parse.quote(prompt)}", audio,
                 "audio/wav" if audio[:4] == b"RIFF" else "application/octet-stream", 90)
    return json.loads(body)


def tts(text, rate=22050):
    return _post("/tts", json.dumps({"text": text, "rate": int(rate), "speed": float(cfg().get("speed") or 1.0)}).encode(),
                 "application/json", 60)


def health():
    try:
        return {**_get("/health"), "alive": True}
    except Exception as e:
        return {"alive": False, "err": str(e)[:160], "url": VOICE_URL}


def log(src, text, res, extra=None):
    LOG.appendleft({"ts": time.time(), "src": src, "text": text, "reply": res.get("reply"), "ok": res.get("ok"),
                    "intent": res.get("intent"), "room": res.get("room") or "", **(extra or {})})


def run_audio(audio, rate=16000, room=None, execute=True, src="web"):
    """Aufnahme -> Text -> Befehl. Liefert das Ergebnis von handle() plus heard/stt_ms."""
    t0 = time.time()
    r = stt(audio, rate, prompt_words())
    heard = (r.get("text") or "").strip()
    if not heard:
        res = {"ok": False, "reply": "Ich habe nichts verstanden.", "intent": "leer", "done": [], "text": "",
               "room": room or ""}
    else:
        res = ask(heard, room, execute, src)
    res.update(heard=heard, stt_ms=r.get("ms"), secs=r.get("secs"), total_ms=int((time.time() - t0) * 1000))
    log(src, heard, res, {"stt_ms": r.get("ms")})
    return res


def start(bus):
    global BUS
    BUS = bus
    if ENABLED:
        print(f"Sprachsteuerung an ({VOICE_URL})", flush=True)
        load_key()


def load_key():
    """Schluessel fuer den Sprachdienst (Satelliten). Einmal erzeugen, dann behalten."""
    global _key
    try:
        _key = KEY_FILE.read_text().strip()
    except OSError:
        _key = ""
    if len(_key) < 32:
        _key = secrets.token_hex(24)
        try:
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = KEY_FILE.with_suffix(".tmp")
            tmp.write_text(_key)
            os.chmod(tmp, 0o600)
            tmp.replace(KEY_FILE)
        except OSError as e:
            print("Sprachsteuerung: Schlüssel nicht gespeichert:", e, flush=True)
    return _key


def key_ok(k):
    return bool(ENABLED and _key and k and hmac.compare_digest(str(k), _key))


# ======================= API =======================
def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Sprachsteuerung ist aus (VOICE=1 in der .env)")


@router.get("/api/voice")
def voice_get(request: Request):
    _on()
    need(request, "viewer")
    out = {"enabled": True, "health": health(), "log": list(LOG)[:40]}
    if request.state.user["role"] == "admin":
        c = cfg()
        try:
            out["service"] = _get("/config")
        except Exception:
            out["service"] = None
        devs, rooms, scenes = entities(c)
        out["cfg"] = {k: c[k] for k in ("reply", "doors", "speed")}
        out["devices"] = [{"key": d["key"], "name": d["name"], "room": d["room"], "k": d["k"], "door": d["door"],
                           "voice": d["key"] not in set(c["off"]), "alias": ", ".join(d["alias"])}
                          for d in sorted(devs, key=lambda d: (d["room"] == "", d["room"].lower(), d["name"].lower()))
                          if d["k"] not in ("camera",)]
        out["scenes"] = [{"key": s["key"], "name": s["name"], "voice": s["voice"], "alias": ", ".join(s["alias"])}
                         for s in scenes]
        out["rooms"] = [{"key": f"room:{r}", "name": r, "alias": ", ".join(_aliases(c, f"room:{r}"))}
                        for r in sorted(rooms, key=str.lower)]
        out["prompt"] = prompt_words((devs, rooms, scenes))
        out["rooms_all"] = sorted({r["room"] for r in q("SELECT DISTINCT room FROM devices WHERE room IS NOT NULL AND room<>''")},
                                  key=str.lower)
    out["sats"] = sats()
    return out


def sats():
    """Satelliten vom Sprachdienst, Name und Raum aus der Geraeteliste der Cloud (falls dort eingebunden)."""
    try:
        r = _get("/sats")
    except Exception as e:
        return {"err": str(e)[:160], "list": []}
    lst = []
    for x in r.get("sats") or []:
        d = q("SELECT name, room FROM devices WHERE id=?", (x["id"],), one=True)
        lst.append({**x, "cloud": bool(d), "name": (d["name"] if d and d["name"] else x.get("name")) or x["id"],
                    "room": (d["room"] if d and d["room"] else x.get("room")) or ""})
    return {"list": lst, "port": r.get("port"), "err": r.get("err") or "", "key": r.get("key"),
            "cloud_url": r.get("cloud")}


@router.post("/api/voice")
async def voice_save(request: Request):
    _on()
    need(request, "admin")
    d = await request.json()
    c = cfg()
    for k in ("reply", "doors"):
        if k in d:
            c[k] = bool(d[k])
    if "speed" in d:
        c["speed"] = max(0.5, min(2.0, float(d["speed"] or 1.0)))
    if "key" in d:                                    # eine Zeile der Tabelle: Freigabe und Sprachnamen
        key = str(d["key"])
        if "voice" in d:
            off = set(c["off"])
            (off.discard if d["voice"] else off.add)(key)
            c["off"] = sorted(off)
        if "alias" in d:
            a = ", ".join(x.strip() for x in re.split(r"[,;]", str(d["alias"] or "")) if x.strip())[:200]
            if a:
                c["alias"][key] = a
            else:
                c["alias"].pop(key, None)
    set_setting("voice", c)
    svc = {k: d[k] for k in ("whisper_model", "piper_voice", "threads", "beam", "wake_word", "wake_threshold",
                             "listen_end") if k in d}
    if svc:
        try:
            await asyncio.to_thread(_post, "/config", json.dumps(svc).encode(), "application/json", 10)
        except Exception as e:
            raise HTTPException(502, f"Sprachdienst: {e}")
    return voice_get(request)


@router.post("/api/voice/text")
async def voice_text(request: Request):
    """Satz ausfuehren (bzw. mit run=false nur pruefen, was passieren wuerde)."""
    _on()
    d = await request.json()
    run = bool(d.get("run", True))
    need(request, "user" if run else "viewer")
    text = str(d.get("text") or "").strip()[:300]
    if not text:
        raise HTTPException(400, "Text fehlt")
    res = await asyncio.to_thread(ask, text, str(d.get("room") or "") or None, run, f"web:{request.state.user['name']}")
    log("text" if run else "test", text, res)
    return res


@router.post("/api/voice/audio")
async def voice_audio(request: Request, room: str = "", run: bool = True, rate: int = 16000):
    """Aufnahme (WAV oder PCM16 mono) -> erkannter Text -> Befehl."""
    _on()
    need(request, "user" if run else "viewer")
    body = await request.body()
    if len(body) < 3200:
        raise HTTPException(400, "Zu wenig Audio")
    if len(body) > 4_000_000:
        raise HTTPException(413, "Aufnahme zu lang")
    try:
        return await asyncio.to_thread(run_audio, body, rate, room or None, run, f"web:{request.state.user['name']}")
    except RuntimeError as e:
        raise HTTPException(502, f"Sprachdienst: {e}")
    except OSError as e:
        raise HTTPException(502, f"Sprachdienst nicht erreichbar ({VOICE_URL}): {e}")


@router.get("/api/voice/tts")
async def voice_tts(request: Request, text: str, rate: int = 22050):
    _on()
    need(request, "viewer")
    text = " ".join(str(text).split())[:600]
    if not text:
        raise HTTPException(400, "Text fehlt")
    try:
        wav = await asyncio.to_thread(tts, text, max(8000, min(48000, rate)))
    except Exception as e:
        raise HTTPException(502, f"Sprachdienst: {e}")
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "private, max-age=3600"})


# ======================= Satelliten =======================
def sat_room(sat, room=""):
    d = q("SELECT name, room FROM devices WHERE id=?", (sat,), one=True) if sat else None
    return ((d["room"] if d and d["room"] else room) or None), ((d["name"] if d and d["name"] else "") or sat)


@router.post("/api/voice/sat")
async def voice_sat(request: Request, sat: str = "", room: str = "", name: str = "", rate: int = 16000):
    """Aufnahme eines Satelliten (vom Sprachdienst): erkennen, ausfuehren, Antworttext zurueck."""
    _on()
    if not key_ok(request.headers.get("x-pagurus-voice", "")):
        raise HTTPException(403, "Schlüssel falsch")
    body = await request.body()
    if len(body) < 3200:
        return {"heard": "", "reply": "", "ok": False, "follow": False}
    r_room, r_name = sat_room(sat, room)
    try:
        res = await asyncio.to_thread(run_audio, body[:4_000_000], rate, r_room, True, f"sat:{name or r_name}")
    except (RuntimeError, OSError) as e:
        raise HTTPException(502, f"Sprachdienst: {e}")
    c = cfg()
    follow = not res.get("ok") and str(res.get("reply") or "").endswith("?")
    return {"heard": res.get("heard") or "", "reply": res.get("reply") or "", "ok": bool(res.get("ok")),
            "follow": follow, "speak": bool(c.get("reply", True)) or follow or not res.get("ok"),
            "speed": float(c.get("speed") or 1.0), "intent": res.get("intent")}


@router.get("/api/voice/sats")
async def voice_sats(request: Request):
    _on()
    need(request, "viewer")
    return await asyncio.to_thread(sats)


@router.post("/api/voice/sats/{sid}")
async def voice_sat_set(sid: str, request: Request):
    """Lautstaerke, Betriebsart, Raum eines Satelliten"""
    _on()
    need(request, "admin")
    d = await request.json()
    if "room" in d and q("SELECT 1 FROM devices WHERE id=?", (sid,), one=True):
        q("UPDATE devices SET room=? WHERE id=?", (str(d["room"] or "").strip(), sid))
    body = {k: d[k] for k in ("vol", "mode", "led", "room", "name") if k in d}
    try:
        await asyncio.to_thread(_post, f"/sats/{urllib.parse.quote(sid, safe='')}", json.dumps(body).encode(),
                                "application/json", 8)
    except Exception as e:
        raise HTTPException(502, f"Sprachdienst: {e}")
    return {"sats": sats()}


@router.delete("/api/voice/sats/{sid}")
async def voice_sat_del(sid: str, request: Request):
    _on()
    need(request, "admin")
    req = urllib.request.Request(VOICE_URL.rstrip("/") + f"/sats/{urllib.parse.quote(sid, safe='')}", method="DELETE")
    try:
        await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=8).read())
    except Exception as e:
        raise HTTPException(502, f"Sprachdienst: {e}")
    return {"sats": sats()}


def say(text, sat_ids=None, rooms=None):
    """Durchsage auf Satelliten (alle, bestimmte oder die in bestimmten Raeumen). Liefert die Anzahl."""
    text = " ".join(str(text or "").split())[:600]
    if not ENABLED or not text:
        return 0
    ids = list(sat_ids or [])
    if rooms:
        want = {norm(r) for r in rooms}
        ids += [x["id"] for x in sats()["list"] if x.get("online") and norm(x.get("room") or "") in want]
        if not ids:
            return 0
    r = _post("/sats/say", json.dumps({"text": text, "sats": ids, "speed": float(cfg().get("speed") or 1.0)}).encode(),
              "application/json", 10)
    return int(json.loads(r).get("n") or 0)


@router.post("/api/voice/say")
async def voice_say(request: Request):
    """Durchsage: {"text": "...", "sats": [id …] oder "rooms": [Raum …]; ohne beides alle Satelliten}"""
    _on()
    need(request, "user")
    d = await request.json()
    if not str(d.get("text") or "").strip():
        raise HTTPException(400, "Text fehlt")
    try:
        n = await asyncio.to_thread(say, d.get("text"), d.get("sats"), d.get("rooms"))
    except Exception as e:
        raise HTTPException(502, f"Sprachdienst: {e}")
    return {"n": n}
