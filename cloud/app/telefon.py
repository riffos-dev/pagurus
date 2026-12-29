# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Plugin Telefon: Anrufbeantworter mit Asterisk und eigenem SIP-Konto, Anrufliste, Nachrichten als Text.

Der Dienst pagurus-telefon (docker-compose.telefon.yml, Host-Netz) meldet sich mit einem SIP-Konto direkt beim
Telefonanbieter an (oder als IP-Telefon an einer FRITZ!Box), nimmt ab, spielt die
Ansage und nimmt auf. Diese Seite haelt Leitungen und Regeln (Setting telefon), schreibt data/telefon/config.json, liest
data/telefon/state.json und uebernimmt beendete Anrufe aus data/telefon/calls/ in die Tabelle calls.

Text: Aufnahmen gehen an den Sprachdienst (Plugin Sprachsteuerung, Whisper, lokal). Fehlt er, gibt es nur die Aufnahme.
Meldungen: „voicemail“ (neue Nachricht mit Text, Aufnahme an Telegram/E-Mail) und „call“ (verpasster Anruf, wahlweise).
"""
import io
import json
import os
import queue
import re
import secrets
import threading
import time
import urllib.parse
import wave

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

import core
import voice
from core import DATA, alert, q, set_setting, setting

ENABLED = os.environ.get("TELEFON", "0").strip().lower() in ("1", "true", "yes", "on", "an", "ja")
DIR = DATA / "telefon"
CFG_F, STATE_F = DIR / "config.json", DIR / "state.json"
CALLS, AUDIO, ANSAGE = DIR / "calls", DIR / "audio", DIR / "ansage"
router = APIRouter()
_lock = threading.RLock()
_sttq = queue.Queue()
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?(:\d{1,5})?$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
ACTS = {"normal": "normal", "sofort": "sofort annehmen", "nie": "nie annehmen"}
RESULT = {"nachricht": "Nachricht", "aufgelegt": "ohne Nachricht aufgelegt", "verpasst": "nicht angenommen",
          "angenommen": "am Telefon angenommen"}
DEFAULTS = {"lines": [], "rules": [], "missed": False, "send_audio": True, "keep_days": 90, "stt": True}
PROVIDERS = [      # Registrar; Benutzername und Kennwort hat der Anbieter vergeben. keep: Verbindung offen halten alle … s
    {"id": "voip2gsm", "name": "voip2gsm", "host": "", "user": "SIP-ID komplett, mit .01 am Ende", "keep": 0,
     "host_ph": "v.vsip.eu (STARTER) oder a.vsip.eu … i.vsip.eu",
     "hint": "SIP-ID, Passwort und SIP-Server stehen im Nutzercenter (config.voip2gsm.eu) unter Telefonie → Anschlüsse. "
             "Genau den dort angezeigten Server eintragen: Anrufe kommen nur auf diesem an."},
    {"id": "telekom", "name": "Telekom", "host": "tel.t-online.de", "user": "Rufnummer mit Vorwahl, z. B. 04721123456",
     "hint": "Anmeldename: E-Mail-Adresse @t-online.de, Kennwort: E-Mail-Passwort bzw. Passwort für Telefonie."},
    {"id": "1und1", "name": "1&1", "host": "sip.1und1.de", "user": "Rufnummer mit 49 statt der ersten 0",
     "hint": "Kennwort: das Telefonie-Passwort dieser Rufnummer aus dem 1&1 Control-Center."},
    {"id": "vodafone", "name": "Vodafone", "host": "", "user": "Benutzername aus MeinVodafone",
     "hint": "Registrar, Benutzername und Kennwort stehen in MeinVodafone unter SIP-Daten."},
    {"id": "sipgate", "name": "sipgate", "host": "sipgate.de", "user": "SIP-ID, z. B. 1234567e0",
     "hint": "SIP-ID und SIP-Passwort stehen in den Zugangsdaten des Telefons."},
    {"id": "easybell", "name": "easybell", "host": "sip.easybell.de", "user": "SIP-Benutzername", "hint": ""},
    {"id": "fritz", "name": "FRITZ!Box (IP-Telefon)", "host": "", "user": "Benutzername des IP-Telefons",
     "hint": "In der FRITZ!Box anlegen: Telefonie → Telefoniegeräte → Neues Gerät → Telefon → LAN/WLAN (IP-Telefon)."},
    {"id": "andere", "name": "anderer Anbieter", "host": "", "user": "Benutzername oder Rufnummer", "hint": ""},
]
LINE = {"provider": "andere", "auth": "", "proxy": "", "keep": 30, "on": True, "delay": 20, "record": True, "max_s": 180, "silence": 8, "min_s": 2, "anon_fast": False,
        "night": {"on": False, "from": "22:00", "to": "07:00"}, "text": ""}
WAV_MAX = 16000 * 2 * 120 + 4096


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Plugin Telefon ist nicht installiert (Einstellungen → Plugins)")


# ======================= Einstellungen =======================
def cfg():
    c = {**DEFAULTS, **(setting("telefon", {}) or {})}
    c["lines"] = [{**LINE, **ln, "night": {**LINE["night"], **(ln.get("night") or {})}} for ln in c["lines"]]
    return c


def save(c):
    with _lock:
        set_setting("telefon", c)
        write_config(c)


def write_config(c=None):
    c = c or cfg()
    out = {"rev": int(time.time() * 1000), "rules": c["rules"],
           "lines": [{k: v for k, v in ln.items() if k != "text"} for ln in c["lines"]]}
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = CFG_F.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1))       # enthaelt das SIP-Kennwort
        tmp.replace(CFG_F)
    except OSError as e:
        print("Telefon: config.json:", e, flush=True)


def state():
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def alive(st):
    return bool(st) and time.time() - float(st.get("ts") or 0) < 30


# ======================= Anrufe =======================
def init_db():
    q("CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, ts REAL, line TEXT, num TEXT, name TEXT, result TEXT, "
      "secs REAL, audio INTEGER DEFAULT 0, text TEXT, stt TEXT DEFAULT '', seen INTEGER DEFAULT 0)")
    q("CREATE INDEX IF NOT EXISTS calls_ts ON calls(ts)")


def norm(n):
    n = re.sub(r"[^\d+*#]", "", str(n or ""))
    if n.startswith("+"):
        n = "00" + n[1:]
    return "0" + n[4:] if n.startswith("0049") else n


def who(num, name, c=None):
    """Name aus den eigenen Regeln, sonst der, den der Anbieter mitschickt, sonst die Nummer."""
    n = norm(num)
    own = next((r.get("name") for r in (c or cfg())["rules"] if n and norm(r["num"]) == n and r.get("name")), "")
    nm = own or name
    return f"{nm} ({num})" if nm and num else nm or num or "Unbekannte Nummer"


def _ingest(f):
    d = json.loads(f.read_text())
    cid = str(d.get("id") or "")
    if not CID_RE.match(cid) or d.get("result") not in RESULT:
        raise ValueError("ungültiger Eintrag")
    c = cfg()
    audio = bool(d.get("audio"))
    stt = "wartet" if audio and c["stt"] and voice.ENABLED else ""
    q("INSERT OR IGNORE INTO calls(id, ts, line, num, name, result, secs, audio, stt, seen) VALUES(?,?,?,?,?,?,?,?,?,?)",
      (cid, float(d["ts"]), str(d.get("line") or ""), str(d.get("num") or "")[:32], str(d.get("name") or "")[:60],
       d["result"], float(d.get("secs") or 0), int(audio), stt, 0 if audio else 1))
    f.unlink()
    if audio:
        _sttq.put((cid, True))
    elif d["result"] in ("verpasst", "aufgelegt"):
        t = who(d.get("num"), d.get("name"), c) + (" hat ohne Nachricht aufgelegt" if d["result"] == "aufgelegt" else "")
        alert("telefon", "call", t, push=bool(c["missed"]), title="Verpasster Anruf")


def transcribe(cid):
    """Aufnahme -> Text (Sprachdienst). Liefert den Text, bei Fehler None; Ergebnis steht in der Tabelle."""
    f = AUDIO / f"{cid}.wav"
    try:
        c = cfg()
        names = ", ".join(r["name"] for r in c["rules"] if r.get("name"))
        prompt = "Nachricht auf dem Anrufbeantworter." + (f" Namen: {names}." if names else "")
        r = json.loads(voice._post(f"/stt?long=1&prompt={urllib.parse.quote(prompt[:600])}", f.read_bytes(), "audio/wav", 600))
        text = str(r.get("text") or "").strip()
        q("UPDATE calls SET text=?, stt=? WHERE id=?", (text, "ok" if text else "leer", cid))
        return text
    except Exception as e:
        q("UPDATE calls SET stt=? WHERE id=?", (f"Fehler: {e}"[:200], cid))
        print("Telefon: Spracherkennung:", e, flush=True)
        return None


def _stt_loop():
    while True:
        cid, tell = _sttq.get()
        try:
            r = q("SELECT * FROM calls WHERE id=?", (cid,), one=True)
            if not r:
                continue
            c = cfg()
            text = transcribe(cid) if c["stt"] and voice.ENABLED else None
            if tell:
                mp3 = AUDIO / f"{cid}.mp3"
                audio = mp3.read_bytes() if c["send_audio"] and mp3.exists() else None
                body = f"{who(r['num'], r['name'], c)}, {int(r['secs'])} s" + \
                       (f"\n„{text}“" if text else "\nKein Text erkannt" if text == "" else "")
                alert("telefon", "voicemail", body, title="Anrufbeantworter", prio=4, audio=audio)
        except Exception as e:
            print("Telefon:", e, flush=True)


def _drop(cid):
    for ext in ("wav", "mp3"):
        (AUDIO / f"{cid}.{ext}").unlink(missing_ok=True)
    q("DELETE FROM calls WHERE id=?", (cid,))


_svc = {"down": 0.0, "told": False, "reg": {}}


def _watch(c, st):
    """Meldung (Art net), wenn der Anrufbeantworter laenger nicht angemeldet ist – sonst merkt es keiner."""
    if not c["lines"]:
        return
    now = time.time()
    ok = alive(st)
    bad = "Telefondienst läuft nicht" if not ok else next(
        (f"{ln['name']}: {(st.get('lines') or {}).get(ln['id'], {}).get('txt') or 'nicht angemeldet'}" for ln in c["lines"]
         if ln["on"] and not (st.get("lines") or {}).get(ln["id"], {}).get("ok")), "")
    if bad:
        _svc["down"] = _svc["down"] or now
        if now - _svc["down"] > 600 and not _svc["told"]:
            _svc["told"] = True
            alert("telefon", "net", f"Anrufbeantworter nimmt nicht an. {bad}", title="Telefon")
    else:
        if _svc["told"]:
            alert("telefon", "net", "Anrufbeantworter ist wieder angemeldet", push=False, title="Telefon")
        _svc.update(down=0.0, told=False)


def _loop():
    write_config()
    for r in q("SELECT id FROM calls WHERE stt='wartet' ORDER BY ts"):      # beim Neustart liegen geblieben
        _sttq.put((r["id"], True))
    n = 0
    while True:
        try:
            for f in sorted(CALLS.glob("*.json")) if CALLS.is_dir() else []:
                try:
                    _ingest(f)
                except (ValueError, KeyError, TypeError) as e:
                    print(f"Telefon: {f.name}: {e}", flush=True)
                    f.replace(f.with_suffix(".defekt"))
            if n % 15 == 0:
                _watch(cfg(), state())
            if n % 3600 == 0:
                days = int(cfg()["keep_days"])
                if days > 0:
                    for r in q("SELECT id FROM calls WHERE ts<?", (time.time() - days * 86400,)):
                        _drop(r["id"])
        except Exception as e:
            print("Telefon:", e, flush=True)
        n += 1
        time.sleep(1)


def start(bus_obj=None):
    if not ENABLED:
        return
    init_db()
    core.ALERT_NAMES["telefon"] = lambda dev: "Telefon"
    threading.Thread(target=_loop, daemon=True).start()
    threading.Thread(target=_stt_loop, daemon=True).start()


# ======================= Ansicht =======================
def _calls(limit=100, only=""):
    c = cfg()
    names = {ln["id"]: ln["name"] for ln in c["lines"]}
    rows = q("SELECT * FROM calls " + ("WHERE audio=1 " if only == "nachrichten" else "") + "ORDER BY ts DESC LIMIT ?",
             (max(1, min(500, limit)),))
    return [{**dict(r), "who": who(r["num"], r["name"], c), "result_t": RESULT.get(r["result"], r["result"]),
             "line_name": names.get(r["line"], ""), "wav": (AUDIO / f"{r['id']}.wav").exists()} for r in rows]


def unseen():
    return q("SELECT COUNT(*) n FROM calls WHERE audio=1 AND seen=0", one=True)["n"] if ENABLED else 0


def view(admin):
    c, st = cfg(), state()
    ok = alive(st)
    lines = []
    for ln in c["lines"]:
        rg = (st.get("lines") or {}).get(ln["id"]) or {} if ok else {}
        d = {"id": ln["id"], "name": ln["name"], "on": ln["on"], "reg": rg.get("ok"),
             "reg_t": rg.get("txt") or ("Dienst läuft nicht" if not ok else "wird eingerichtet …")}
        if admin:
            d.update({k: v for k, v in ln.items() if k != "password"}, has_pw=bool(ln.get("password")),
                     own=(ANSAGE / f"{ln['id']}.wav").exists())
        lines.append(d)
    act = [{**a, "who": who(a.get("num"), a.get("name"), c)} for a in st.get("active") or []] if ok else []
    out = {"enabled": ENABLED, "alive": ok, "ver": st.get("ver") or "", "asterisk": bool(st.get("asterisk")),
           "lines": lines, "active": act, "unseen": unseen(), "voice": voice.ENABLED}
    if admin:
        fz = (setting("fritz") or {}).get("host") or ""
        fz = re.sub(r"^https?://", "", fz).split("/")[0].split(":")[0]
        out.update({k: c[k] for k in ("rules", "missed", "send_audio", "keep_days", "stt")}, acts=ACTS, fritz=fz, providers=PROVIDERS,
                   log=list(reversed(st.get("log") or [])))
    return out


# ======================= API =======================
@router.get("/api/telefon")
def api_view(request: Request):
    need(request, "user")
    if not ENABLED:
        return {"enabled": False}
    return view(request.state.user["role"] == "admin")


@router.get("/api/telefon/calls")
def api_calls(request: Request, limit: int = 100, only: str = ""):
    need(request, "user")
    _on()
    return {"calls": _calls(limit, only), "unseen": unseen()}


def _row(cid):
    r = q("SELECT * FROM calls WHERE id=?", (cid,), one=True) if CID_RE.match(cid) else None
    if not r:
        raise HTTPException(404, "Anruf unbekannt")
    return r


@router.get("/api/telefon/calls/{cid}/audio")
def api_audio(cid: str, request: Request):
    need(request, "user")
    _on()
    _row(cid)
    for ext, mt in (("mp3", "audio/mpeg"), ("wav", "audio/wav")):
        f = AUDIO / f"{cid}.{ext}"
        if f.exists():
            return FileResponse(f, media_type=mt, headers={"Cache-Control": "private, max-age=3600"})
    raise HTTPException(404, "Aufnahme fehlt")


@router.post("/api/telefon/seen")
async def api_seen(request: Request):
    """{id, seen} – ohne id: alle als gehoert markieren"""
    need(request, "user")
    _on()
    d = await request.json()
    if d.get("id"):
        q("UPDATE calls SET seen=? WHERE id=?", (0 if d.get("seen") is False else 1, _row(str(d["id"]))["id"]))
    else:
        q("UPDATE calls SET seen=1")
    return {"ok": True, "unseen": unseen()}


@router.post("/api/telefon/calls/{cid}/text")
def api_retry(cid: str, request: Request):
    """Spracherkennung noch einmal (z. B. nach Modellwechsel oder Ausfall)"""
    need(request, "user")
    _on()
    _row(cid)
    if not voice.ENABLED:
        raise HTTPException(409, "Für Text das Plugin Sprachsteuerung installieren (Einstellungen → Plugins)")
    if not (AUDIO / f"{cid}.wav").exists():
        raise HTTPException(409, "Aufnahme fehlt")
    q("UPDATE calls SET stt='läuft' WHERE id=?", (cid,))
    _sttq.put((cid, False))
    return {"ok": True}


@router.delete("/api/telefon/calls/{cid}")
def api_del(cid: str, request: Request):
    need(request, "user")
    _on()
    _drop(_row(cid)["id"])
    return {"ok": True}


def _int(d, k, lo, hi, label):
    try:
        v = int(d[k])
    except (TypeError, ValueError):
        raise HTTPException(400, f"{label}: Zahl angeben")
    if not lo <= v <= hi:
        raise HTTPException(400, f"{label}: {lo} bis {hi}")
    return v


def _txt(v, n):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", " ", str(v or ""))).strip()[:n]


@router.post("/api/telefon/lines")
async def api_line(request: Request):
    """Leitung anlegen (ohne id) oder aendern; nur uebergebene Felder"""
    need(request, "admin")
    _on()
    d = await request.json()
    with _lock:
        c = cfg()
        old = next((x for x in c["lines"] if x["id"] == d.get("id")), None)
        if d.get("id") and not old:
            raise HTTPException(404, "Leitung unbekannt")
        if not old and len(c["lines"]) >= 8:
            raise HTTPException(400, "Höchstens 8 Leitungen")
        ln = old or {**json.loads(json.dumps(LINE)), "id": "l" + secrets.token_hex(3), "name": "", "host": "", "user": "",
                     "password": ""}
        moved = False
        if "name" in d:
            ln["name"] = _txt(d["name"], 40)
        ln["name"] = ln["name"] or "Festnetz"
        if "host" in d:
            h = re.sub(r"^(https?://|sip:)", "", _txt(d["host"], 260)).split("/")[0]
            if not HOST_RE.match(h):
                raise HTTPException(400, "Registrar: Name oder IP, z. B. tel.t-online.de")
            moved, ln["host"] = h != ln["host"], h
        if "user" in d:
            u = str(d["user"] or "").strip()
            u = re.sub(r"[\s/()]", "", u)
            if not re.match(r"^[A-Za-z0-9+][A-Za-z0-9._+\-]{1,63}$", u):
                raise HTTPException(400, "Rufnummer/Benutzername: so, wie der Anbieter sie vorgibt (ohne @…)")
            ln["user"] = u
        if "auth" in d:
            u = str(d["auth"] or "").strip()
            if u and not re.match(r"^[A-Za-z0-9._+@\-#*]{1,128}$", u):
                raise HTTPException(400, "Anmeldename: unerlaubte Zeichen")
            ln["auth"] = u
        if "proxy" in d:
            h = re.sub(r"^sip:", "", _txt(d["proxy"], 260))
            if h and not HOST_RE.match(h):
                raise HTTPException(400, "Proxy: Name oder IP, oder leer lassen")
            moved = moved or h != ln["proxy"]
            ln["proxy"] = h
        if d.get("provider") in {p["id"] for p in PROVIDERS}:
            ln["provider"] = d["provider"]
        if d.get("password"):
            pw = str(d["password"])
            if len(pw) > 128 or re.search(r"[\x00-\x1f]", pw) or pw != pw.strip():
                raise HTTPException(400, "Kennwort: höchstens 128 Zeichen, ohne Leerzeichen am Rand")
            ln["password"] = pw
        elif moved and old and ln["password"]:
            raise HTTPException(400, "Neue Adresse: Kennwort bitte noch einmal eingeben")
        if not ln["host"] or not ln["user"] or not ln["password"]:
            raise HTTPException(400, "Registrar, Rufnummer/Benutzername und Kennwort angeben")
        if any(x["id"] != ln["id"] and (x["host"], x["user"]) == (ln["host"], ln["user"]) for x in c["lines"]):
            raise HTTPException(400, "Dieses SIP-Konto ist schon eingetragen")
        for k in ("on", "record", "anon_fast"):
            if k in d:
                ln[k] = bool(d[k])
        for k, lo, hi, label in (("delay", 0, 120, "Annehmen nach Sekunden"), ("max_s", 10, 600, "Aufnahme höchstens"),
                                 ("silence", 0, 30, "Ende nach Stille"), ("min_s", 1, 20, "Mindestlänge"),
                                 ("keep", 0, 600, "Verbindung offen halten")):
            if k in d:
                ln[k] = _int(d, k, lo, hi, label)
        if "night" in d:
            n = d["night"] or {}
            if not TIME_RE.match(str(n.get("from"))) or not TIME_RE.match(str(n.get("to"))):
                raise HTTPException(400, "Zeit: Form 22:00")
            ln["night"] = {"on": bool(n.get("on")), "from": n["from"], "to": n["to"]}
        if not old:
            c["lines"].append(ln)
        save(c)
    return {**view(True), "id": ln["id"]}


@router.delete("/api/telefon/lines/{lid}")
def api_line_del(lid: str, request: Request):
    need(request, "admin")
    _on()
    with _lock:
        c = cfg()
        if lid not in {x["id"] for x in c["lines"]}:
            raise HTTPException(404, "Leitung unbekannt")
        c["lines"] = [x for x in c["lines"] if x["id"] != lid]
        save(c)
    (ANSAGE / f"{lid}.wav").unlink(missing_ok=True)
    return view(True)


@router.post("/api/telefon/settings")
async def api_settings(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    with _lock:
        c = cfg()
        for k in ("missed", "send_audio", "stt"):
            if k in d:
                c[k] = bool(d[k])
        if "keep_days" in d:
            c["keep_days"] = _int(d, "keep_days", 0, 3650, "Aufheben (Tage)")
        if "rules" in d:
            out = []
            for r in list(d["rules"] or [])[:300]:
                n = re.sub(r"[^\d+*#]", "", str(r.get("num") or ""))[:32]
                if not n:
                    raise HTTPException(400, "Rufnummer fehlt")
                if r.get("act", "normal") not in ACTS:
                    raise HTTPException(400, "Verhalten unbekannt")
                out.append({"num": n, "name": _txt(r.get("name"), 60), "act": r.get("act", "normal")})
            c["rules"] = out
        save(c)
    return view(True)


def _line(lid):
    ln = next((x for x in cfg()["lines"] if x["id"] == lid), None)
    if not ln:
        raise HTTPException(404, "Leitung unbekannt")
    return ln


def _set_text(lid, text):
    with _lock:
        c = cfg()
        for x in c["lines"]:
            if x["id"] == lid:
                x["text"] = text
        save(c)


@router.get("/api/telefon/ansage/{lid}")
def api_ansage(lid: str, request: Request):
    need(request, "admin")
    _on()
    _line(lid)
    f = ANSAGE / f"{lid}.wav"
    f = f if f.exists() else ANSAGE / "standard.wav"
    if not f.exists():
        raise HTTPException(404, "Ansage fehlt – läuft der Telefondienst?")
    return FileResponse(f, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/api/telefon/ansage/{lid}/text")
async def api_ansage_text(lid: str, request: Request):
    """{text, test} – Ansage mit der Stimme des Plugins Sprachsteuerung sprechen; test: nur anhoeren"""
    need(request, "admin")
    _on()
    _line(lid)
    d = await request.json()
    text = _txt(d.get("text"), 600)
    if not text:
        raise HTTPException(400, "Text der Ansage fehlt")
    if not voice.ENABLED:
        raise HTTPException(409, "Für gesprochenen Text das Plugin Sprachsteuerung installieren – oder eine Datei hochladen")
    import asyncio
    try:
        wav = await asyncio.to_thread(voice.tts, text, 16000)
    except Exception as e:
        raise HTTPException(502, f"Sprachausgabe: {e}")
    if d.get("test"):
        return Response(wav, media_type="audio/wav")
    _store(lid, wav)
    _set_text(lid, text)
    return view(True)


@router.post("/api/telefon/ansage/{lid}/datei")
async def api_ansage_file(lid: str, request: Request):
    """WAV 16 kHz mono 16 bit als Body (die Oberflaeche wandelt jede Tondatei vorher um)"""
    need(request, "admin")
    _on()
    _line(lid)
    if int(request.headers.get("content-length") or 0) > WAV_MAX:
        raise HTTPException(413, "Ansage: höchstens 2 Minuten")
    _store(lid, await request.body())
    _set_text(lid, "")
    return view(True)


@router.delete("/api/telefon/ansage/{lid}")
def api_ansage_del(lid: str, request: Request):
    need(request, "admin")
    _on()
    _line(lid)
    (ANSAGE / f"{lid}.wav").unlink(missing_ok=True)
    _set_text(lid, "")
    return view(True)


def _store(lid, wav):
    """Pruefen und neu schreiben, damit Asterisk sicher einen schlichten Kopf bekommt."""
    if len(wav) > WAV_MAX:
        raise HTTPException(413, "Ansage: höchstens 2 Minuten")
    try:
        with wave.open(io.BytesIO(wav)) as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000):
                raise HTTPException(400, "Ansage: WAV mit 16 kHz, mono, 16 bit erwartet")
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        raise HTTPException(400, "Ansage: keine lesbare WAV-Datei")
    if len(raw) < 16000:
        raise HTTPException(400, "Ansage: kürzer als eine halbe Sekunde")
    ANSAGE.mkdir(parents=True, exist_ok=True)
    tmp = ANSAGE / f"{lid}.tmp"
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(raw)
    tmp.replace(ANSAGE / f"{lid}.wav")
