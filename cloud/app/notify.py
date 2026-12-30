# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Benachrichtigungen: wer bekommt welche Meldung auf welchem Weg.

Empfaenger (Einstellungen → Benachrichtigungen), je mit eigener Auswahl der Meldungsarten und Ruhezeit:
- Telegram: ein Bot fuer die ganze Cloud (Token von @BotFather), je Empfaenger eine Chat-ID. Die Chat-ID findet
  die Cloud selbst: dem Bot eine Nachricht schreiben, dann „Chats suchen“ (getUpdates).
- ntfy: Adresse mit Thema (ntfy.sh oder eigener Server), optional Token.
- E-Mail: SMTP-Zugang fuer die ganze Cloud, je Empfaenger eine Adresse. Bilder als Anhang.
- Pagurus-App: die App wartet per Long-Polling auf /api/alerts/wait (zu Hause) bzw. das Portal (unterwegs).
  Die Cloud markiert jede Meldung mit app=1/0 (soll die App klingeln?). App ab 1.8.0 beachtet das, aeltere
  Apps melden wie bisher alles ausser online/reset/update.

Ruhezeit je Empfaenger (z. B. 22:00–07:00, Wochentage): dann nur die erlaubten Arten (Standard: Rauch, Wasser,
Regel-Nachrichten mit Prioritaet „Alarm“). Gleiche Nachricht an denselben Empfaenger hoechstens einmal je Minute.

Feste Meldungen aus diesem Modul:
- Tuer/Fenster lange offen (Art open_long): je gewaehltem Kontakt (Status contact=True: BLU Door/Window,
  FRITZ!DECT-Fensterkontakt, Nuki-Tuersensor) nach N Minuten, optional wiederholt und mit „wieder zu“.
- Wasser (Art water): Shelly Flood Gen2+ (Ereignis flood:N alarm) und BTHome-Feuchte (moisture=True).
Gerät offline, Rauch, fremder DHCP usw. melden die jeweiligen Module ueber core.alert().

Abschaltbar: Einstellungen → Benachrichtigungen → „Benachrichtigungen senden“ (Meldungen werden weiter gelistet).
"""
import json
import os
import secrets
import smtplib
import ssl
import threading
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

import core
from core import DATA, alert, dev_name, fmt_dur, now_local, q, set_setting, setting

router = APIRouter()
TG_API = os.environ.get("TELEGRAM_API", "https://api.telegram.org").rstrip("/")   # anders nur zum Testen
IMG_DIR = DATA / "notify"
TYPES = {"telegram": "Telegram", "ntfy": "ntfy", "email": "E-Mail", "app": "Pagurus-App", "meshcore": "MeshCore"}
ALARM_KINDS = ("smoke", "water")
APP_SILENT = ("online", "reset", "update", "info", "smoke_test", "presence")   # nicht klingeln (presence: kommt/geht)
QUIET_ALLOW = ["smoke", "water", "alarm"]                # in der Ruhezeit trotzdem (Standard)
EXTRA_KINDS = {"alarm": "Regel-Nachricht mit Priorität „Alarm“"}
ICON = {"smoke": "🔥", "water": "💧", "doorbell": "🔔", "open_long": "🚪", "offline": "📴", "alarm": "🚨",
        "camera": "📷", "net": "🌐", "overpower": "⚡", "overtemp": "🌡", "lock": "🔒", "voicemail": "📼", "call": "📞", "omada": "📡"}
DEDUP_S = 60
KEEP_IMG_DAYS = 30

_q = []
_cv = threading.Condition()
_recent = {}                 # (empfaenger, text) -> ts
_doors = {}                  # dev -> {"since", "alerted"}
_water = {}                  # dev -> True (Alarm aktiv)
LOG = deque(maxlen=60)       # letzte Sendungen fuer die Oberflaeche
_cfg_cache = {"ts": 0, "c": None}


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


# ======================= Konfiguration =======================
def default_kinds(typ):
    if typ == "app":
        return [k for k in core.PUSH_KINDS if k not in APP_SILENT]
    return list(dict.fromkeys(list(core.DEFAULT_PUSH) + list(ALARM_KINDS)))


def _new_rec(typ, name, to="", kinds=None, token=""):
    return {"id": secrets.token_hex(4), "name": name, "type": typ, "to": to, "token": token, "enabled": True,
            "kinds": kinds if kinds is not None else default_kinds(typ), "img": True,
            "quiet": {"on": False, "from": "22:00", "to": "07:00", "days": 127, "allow": list(QUIET_ALLOW)}}


def _migrate():
    """Erster Start: bisherige Push-Einstellung (ein ntfy-Thema, ein Telegram-Chat, eine Auswahl) uebernehmen."""
    old = setting("push", {}) or {}
    kinds = list(setting("push_kinds", core.DEFAULT_PUSH) or [])
    kinds += [k for k in list(ALARM_KINDS) + ["open_long"] if k not in kinds]
    recs = [_new_rec("app", "Pagurus-App")]
    if old.get("tg_chat"):
        recs.append(_new_rec("telegram", "Telegram", str(old["tg_chat"]), list(kinds)))
    if old.get("ntfy_url"):
        recs.append(_new_rec("ntfy", "ntfy", old["ntfy_url"], list(kinds), old.get("ntfy_token") or ""))
    return {"enabled": True, "tg_token": old.get("tg_token") or "", "tg_bot": "", "smtp": {}, "recipients": recs,
            "doors": [], "water": True, "known_kinds": list(core.PUSH_KINDS) + list(EXTRA_KINDS)}


def cfg():
    """Einstellungen (kurz zwischengespeichert – wird bei jeder Meldung gelesen)."""
    if _cfg_cache["c"] is not None and time.time() - _cfg_cache["ts"] < 2:
        return _cfg_cache["c"]
    c = setting("notify")
    dirty = c is None
    if dirty:
        c = _migrate()
    c.setdefault("enabled", True)
    c.setdefault("tg_token", "")
    c.setdefault("smtp", {})
    c.setdefault("recipients", [])
    c.setdefault("doors", [])
    c.setdefault("water", True)
    # Neue Meldungsarten (spaetere Versionen, andere Module) bei Empfaengern ergaenzen, die sie noch nicht kannten
    known = set(c.get("known_kinds") or [])
    new = [k for k in list(core.PUSH_KINDS) + list(EXTRA_KINDS) if k not in known]
    if new:
        for r in c["recipients"]:
            dk = default_kinds(r["type"])
            r["kinds"] = list(r.get("kinds") or []) + [k for k in new if k in dk and k not in (r.get("kinds") or [])]
        c["known_kinds"] = sorted(known | set(new))
        dirty = True
    if dirty:
        set_setting("notify", c)
    _cfg_cache.update(ts=time.time(), c=c)
    return c


def save(c):
    set_setting("notify", c)
    _cfg_cache.update(ts=0, c=None)


def all_kinds():
    return {**core.PUSH_KINDS, **EXTRA_KINDS}


# ======================= Entscheiden: wer bekommt was =======================
def _quiet(r, kind, alarm, now=None):
    """True, wenn der Empfaenger gerade Ruhezeit hat und diese Art nicht durchgelassen wird."""
    qd = r.get("quiet") or {}
    f, t = qd.get("from") or "", qd.get("to") or ""
    if not qd.get("on") or not f or not t or f == t:
        return False
    now = now or now_local()
    cur = now.strftime("%H:%M")
    if f < t:
        inside, day = f <= cur < t, now.weekday()
    else:                                     # ueber Mitternacht: der Morgen gehoert zum Vortag
        inside = cur >= f or cur < t
        day = now.weekday() if cur >= f else (now.weekday() - 1) % 7
    if not inside or not (int(qd.get("days", 127)) >> day) & 1:
        return False
    allow = set(qd.get("allow") if qd.get("allow") is not None else QUIET_ALLOW)
    return not (kind in allow or (alarm and "alarm" in allow))


def wants(r, kind, alarm=False, to=None, now=None):
    if not r.get("enabled", True):
        return False
    if to:
        if r["id"] not in to:
            return False
    elif kind and kind not in (r.get("kinds") or []):
        return False
    return not _quiet(r, kind, alarm, now)


def app_wants(kind, alarm=False, to=None):
    """Soll die Pagurus-App bei dieser Meldung klingeln? (Wert der Spalte alerts.app)"""
    c = cfg()
    if not c["enabled"]:
        return False
    return any(wants(r, kind, alarm, to) for r in c["recipients"] if r["type"] == "app")


def _ready(r, c):
    t = r["type"]
    if t == "telegram":
        return bool(c.get("tg_token") and r.get("to"))
    if t == "email":
        return bool((c.get("smtp") or {}).get("host") and r.get("to"))
    if t == "ntfy":
        return bool(r.get("to"))
    if t == "meshcore":
        import meshcore
        return meshcore.notify_ready(r)
    return False


def dispatch(aid, dev, kind, title, text, prio, img=None, to=None, alarm=False, audio=None):
    """Aus core.alert: Meldung an alle passenden Empfaenger (ausser App) in die Warteschlange."""
    c = cfg()
    if not c["enabled"]:
        return
    for r in c["recipients"]:
        if r["type"] == "app" or not _ready(r, c) or not wants(r, kind, alarm, to):
            continue
        _put(r["id"], kind, title, text, prio, img if r.get("img", True) else None, alarm, audio=audio)


def _put(rid, kind, title, text, prio, img, alarm, test=False, audio=None):
    with _cv:
        _q.append((rid, kind, title, text, prio, img, alarm, test, audio))
        _cv.notify()


# ======================= Versand =======================
def _icon(kind, alarm):
    return ICON.get("alarm" if alarm and kind not in ICON else kind, "")


def _multipart(fields, file_field=None, jpeg=None, fname="bild.jpg", mime="image/jpeg"):
    b = "----pagurus" + secrets.token_hex(8)
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields]
    if jpeg:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{fname}"\r\n'
                     f'Content-Type: {mime}\r\n\r\n'.encode() + jpeg + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def _tg_api(token, method, data=None, timeout=15, raw=None, ctype=None):
    url = f"{TG_API}/bot{token}/{method}"
    if raw is not None:
        req = urllib.request.Request(url, data=raw, headers={"Content-Type": ctype})
    elif data is not None:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode())
    else:
        req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            out = json.loads(e.read() or b"{}")
        except Exception:
            out = {}
        raise RuntimeError(out.get("description") or f"HTTP {e.code}") from None
    if not out.get("ok"):
        raise RuntimeError(out.get("description") or "Telegram-Fehler")
    return out.get("result")


def send_telegram(c, r, title, text, img, prio, kind, alarm, audio=None):
    head = (_icon(kind, alarm) + " " + title).strip()
    body = f"{head}\n{text}"
    silent = "true" if prio <= 2 else "false"
    if audio:                                 # Aufnahme mit Text darunter; langer Text zusaetzlich ganz als Nachricht
        if len(body) > 1000:
            _tg_api(c["tg_token"], "sendMessage", {"chat_id": r["to"], "text": body[:4000],
                                                   "disable_notification": silent})
        raw, ct = _multipart([("chat_id", r["to"]), ("caption", head if len(body) > 1000 else body), ("title", title),
                              ("disable_notification", "true" if len(body) > 1000 else silent)],
                             "audio", audio, "nachricht.mp3", "audio/mpeg")
        _tg_api(c["tg_token"], "sendAudio", raw=raw, ctype=ct, timeout=60)
    elif img:
        raw, ct = _multipart([("chat_id", r["to"]), ("caption", body[:1000]), ("disable_notification", silent)],
                             "photo", img)
        _tg_api(c["tg_token"], "sendPhoto", raw=raw, ctype=ct, timeout=30)
    else:
        _tg_api(c["tg_token"], "sendMessage", {"chat_id": r["to"], "text": body[:4000], "disable_notification": silent})


def send_ntfy(c, r, title, text, img, prio, kind, alarm):
    url = r["to"].strip().rstrip("/")
    tags = [{"smoke": "fire", "water": "droplet", "doorbell": "bell", "open_long": "door"}.get(kind, "house")]
    if alarm:
        tags.append("rotating_light")
    h = {}
    if r.get("token"):
        h["Authorization"] = "Bearer " + r["token"]
    if img:
        enc = lambda s: "=?UTF-8?B?" + __import__("base64").b64encode(s.encode()).decode() + "?="  # noqa: E731
        h.update({"Title": enc(title), "Message": enc(text), "Priority": str(prio), "Filename": "bild.jpg",
                  "Tags": ",".join(tags), "Content-Type": "image/jpeg"})
        req = urllib.request.Request(url, data=img, headers=h, method="PUT")
    else:
        base, _, topic = url.rpartition("/")
        h["Content-Type"] = "application/json"
        body = json.dumps({"topic": topic, "title": title, "message": text, "priority": prio, "tags": tags}).encode()
        req = urllib.request.Request(base, data=body, headers=h, method="POST")
    urllib.request.urlopen(req, timeout=20).read()


def send_email(c, r, title, text, img, prio, kind, alarm, audio=None):
    s = c.get("smtp") or {}
    m = EmailMessage()
    m["Subject"] = ((_icon(kind, alarm) + " ") if alarm else "") + f"Pagurus: {title}"
    m["From"] = s.get("sender") or s.get("user") or "pagurus@localhost"
    m["To"] = r["to"]
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid("pagurus")
    if prio >= 5:
        m["X-Priority"] = "1"
    m.set_content(f"{text}\n\n{now_local().strftime('%d.%m.%Y %H:%M')} · Pagurus Cloud")
    if img:
        m.add_attachment(img, maintype="image", subtype="jpeg", filename="bild.jpg")
    if audio:
        m.add_attachment(audio, maintype="audio", subtype="mpeg", filename="nachricht.mp3")
    port = int(s.get("port") or (465 if s.get("sec") == "ssl" else 587))
    ctx = ssl.create_default_context()
    if s.get("sec") == "ssl":
        srv = smtplib.SMTP_SSL(s["host"], port, timeout=20, context=ctx)
    else:
        srv = smtplib.SMTP(s["host"], port, timeout=20)
    try:
        if s.get("sec", "starttls") == "starttls":
            srv.starttls(context=ctx)
        if s.get("user"):
            srv.login(s["user"], s.get("password") or "")
        srv.send_message(m)
    finally:
        try:
            srv.quit()
        except Exception:
            pass


def send_meshcore(c, r, title, text, img, prio, kind, alarm):
    import meshcore
    meshcore.notify_send(r, (_icon(kind, alarm) + " " + (title or "")).strip(), text, kind, alarm)


SENDERS = {"telegram": send_telegram, "ntfy": send_ntfy, "email": send_email, "meshcore": send_meshcore}


def _send_one(item):
    rid, kind, title, text, prio, img, alarm, test, audio = item
    c = cfg()
    r = next((x for x in c["recipients"] if x["id"] == rid), None)
    if not r or r["type"] not in SENDERS:
        return None
    now = time.time()
    if not test:
        k = (rid, title, text)
        if now - _recent.get(k, 0) < DEDUP_S:
            return None
        _recent[k] = now
        for x in [x for x, ts in _recent.items() if now - ts > DEDUP_S]:
            _recent.pop(x, None)
    err = ""
    try:
        kw = {"audio": audio} if audio and r["type"] in ("telegram", "email") else {}
        SENDERS[r["type"]](c, r, title, text, img, prio, kind, alarm, **kw)
    except Exception as e:
        err = str(e) or e.__class__.__name__
        print(f"Benachrichtigung an {r['name']} ({TYPES[r['type']]}): {err}", flush=True)
    LOG.appendleft({"ts": now, "to": r["name"], "type": r["type"], "title": title, "text": text[:160],
                    "img": bool(img), "err": err})
    return err


def _worker():
    while True:
        with _cv:
            while not _q:
                _cv.wait()
            item = _q.pop(0)
        try:
            _send_one(item)
        except Exception as e:
            print("Benachrichtigung:", e, flush=True)


# ======================= Bilder zu Meldungen =======================
def save_img(aid, jpeg):
    try:
        IMG_DIR.mkdir(parents=True, exist_ok=True)
        (IMG_DIR / f"{aid}.jpg").write_bytes(jpeg)
        return True
    except OSError as e:
        print("Benachrichtigung: Bild nicht gespeichert:", e, flush=True)
        return False


def _clean_imgs():
    lim = time.time() - KEEP_IMG_DAYS * 86400
    try:
        for f in IMG_DIR.glob("*.jpg"):
            if f.stat().st_mtime < lim:
                f.unlink()
    except OSError:
        pass


# ======================= Feste Meldungen: Tuer/Fenster lange offen, Wasser =======================
def _check_doors():
    c = cfg()
    if not c["enabled"]:
        return
    now = time.time()
    watched = {str(d.get("dev")): d for d in c.get("doors") or [] if d.get("dev")}
    for dev in list(_doors):
        if dev not in watched:
            _doors.pop(dev, None)
    for dev, d in watched.items():
        r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
        if not r:
            continue
        try:
            st = json.loads(r["status"] or "{}")
        except ValueError:
            continue
        s = _doors.setdefault(dev, {})
        if st.get("contact") is True:
            s.setdefault("since", now)
            mins = max(1.0, float(d.get("min") or 10))
            rep = float(d.get("repeat_min") or 0)
            due = now - s["since"] >= mins * 60
            if due and (not s.get("alerted") or (rep > 0 and now - s["alerted"] >= rep * 60)):
                s["alerted"] = now
                alert(dev, "open_long", f"{dev_name(dev)} ist seit {fmt_dur(now - s['since'])} offen",
                      title="Lange offen")
        else:
            if s.get("alerted") and st.get("contact") is False:
                alert(dev, "open_long", f"{dev_name(dev)} ist wieder zu (war {fmt_dur(now - s['since'])} offen)",
                      push=bool(d.get("closed")), title="Wieder zu")
            if st.get("contact") is False or st.get("contact") is None:
                _doors.pop(dev, None)


def _water_alarm(dev, on, why=""):
    if not cfg().get("water", True):
        return
    if on and not _water.get(dev):
        _water[dev] = True
        alert(dev, "water", f"{dev_name(dev)}: Wasser erkannt{(' (' + why + ')') if why else ''}!", prio=5,
              title="Wasseralarm")
    elif not on and _water.pop(dev, None):
        alert(dev, "water", f"{dev_name(dev)}: wieder trocken", push=False, title="Wasseralarm")


def on_status(dev, comp, new, old):
    """Aus engine.on_status: BTHome-Feuchte (moisture) und andere Wasserfuehler mit Status-Feld."""
    for k in ("moisture", "flood", "water_leak"):
        if k in new and new.get(k) is not None and new.get(k) != old.get(k):
            _water_alarm(dev, bool(new[k]))


def on_event(dev, comp, ev):
    """Aus engine.on_event: Shelly Flood Gen2+ (flood:N alarm / alarm_off / cable_unplugged)."""
    if (comp or "").startswith("flood:"):
        if ev in ("alarm", "flood_alarm"):
            _water_alarm(dev, True)
        elif ev in ("alarm_off", "flood_alarm_off"):
            _water_alarm(dev, False)
        elif ev == "cable_unplugged":
            alert(dev, "water", f"{dev_name(dev)}: Fühlerkabel abgezogen", title="Wassermelder")


def _watch_loop():
    n = 0
    while True:
        time.sleep(10)
        try:
            _check_doors()
            n += 1
            if n % 360 == 1:
                _clean_imgs()
        except Exception as e:
            print("Benachrichtigung/Überwachung:", e, flush=True)


# ======================= Telegram: Bot pruefen, Chats finden =======================
def tg_check(token):
    me = _tg_api(token, "getMe")
    return "@" + (me.get("username") or "?")


def tg_chats(token):
    """Chats, die dem Bot zuletzt geschrieben haben (Bot muss vorher eine Nachricht bekommen, z. B. /start)."""
    try:
        import tafelpost
        if tafelpost.RUNNING["on"]:              # Empfang fuer die Tafeln laeuft: nur ein getUpdates-Abrufer erlaubt
            return list(tafelpost._seen_chats.values())
    except Exception:
        pass
    res = _tg_api(token, "getUpdates", {"timeout": 0, "limit": 100}) or []
    out = {}
    for u in res:
        m = u.get("message") or u.get("channel_post") or u.get("edited_message") or \
            (u.get("my_chat_member") or {})
        ch = (m or {}).get("chat") or {}
        if "id" not in ch:
            continue
        name = ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) \
            or ch.get("username") or str(ch["id"])
        out[str(ch["id"])] = {"id": str(ch["id"]), "name": name, "type": ch.get("type", "")}
    return list(out.values())


# ======================= API =======================
def _view(c):
    s = dict(c.get("smtp") or {})
    pw = bool(s.pop("password", ""))
    recs = []
    for r in c["recipients"]:
        x = {k: v for k, v in r.items() if k != "token"}
        x["token_set"] = bool(r.get("token"))
        x["ready"] = r["type"] == "app" or _ready(r, c)
        recs.append(x)
    return {"enabled": c["enabled"], "tg_token_set": bool(c.get("tg_token")), "tg_bot": c.get("tg_bot", ""),
            "smtp": {**s, "password_set": pw}, "recipients": recs, "doors": c.get("doors") or [],
            "water": c.get("water", True), "kinds": core.PUSH_KINDS, "quiet_kinds": all_kinds(), "types": TYPES,
            "quiet_allow": QUIET_ALLOW,
            "log": list(LOG)[:30]}


@router.get("/api/notify")
def notify_get(request: Request):
    need(request, "admin")
    return _view(cfg())


@router.get("/api/notify/recipients")
def notify_recipients():
    """Fuer Regel-Aktionen: Empfaenger zur Auswahl (ohne Zugangsdaten)."""
    return [{"id": r["id"], "name": r["name"], "type": r["type"]} for r in cfg()["recipients"]]


def _clean_rec(d, old=None):
    typ = d.get("type") if d.get("type") in TYPES else (old or {}).get("type")
    if not typ:
        raise HTTPException(400, "Art des Empfängers fehlt")
    r = dict(old or _new_rec(typ, ""))
    r["type"] = typ
    r["name"] = (str(d.get("name") or "").strip() or TYPES[typ])[:40]
    r["to"] = str(d.get("to") or "").strip()[:300] if typ != "app" else ""
    if typ == "ntfy" and r["to"] and not r["to"].startswith(("http://", "https://")):
        r["to"] = "https://ntfy.sh/" + r["to"].lstrip("/")
    if typ == "meshcore" and r["to"]:
        import re
        r["to"] = r["to"].lower()
        if not re.fullmatch(r"ch:\d{1,2}|c:[0-9a-f]{12}", r["to"]):
            raise HTTPException(400, "MeshCore-Ziel: ch:<Kanal-Nr.> oder c:<Kontakt> (unter Einstellungen → MeshCore wählen)")
    if typ == "email" and r["to"] and "@" not in r["to"]:
        raise HTTPException(400, "E-Mail-Adresse prüfen")
    if typ == "ntfy" and d.get("token") is not None:
        r["token"] = str(d["token"]).strip()
    if d.get("token_clear"):
        r["token"] = ""
    r["enabled"] = bool(d.get("enabled", True))
    r["img"] = bool(d.get("img", True))
    ak = all_kinds()
    if "kinds" in d:
        r["kinds"] = [k for k in d.get("kinds") or [] if k in core.PUSH_KINDS or k in ALARM_KINDS]
    qd = d.get("quiet") or {}
    hm = lambda v, dflt: v if isinstance(v, str) and len(v) == 5 and v[2] == ":" else dflt  # noqa: E731
    r["quiet"] = {"on": bool(qd.get("on")), "from": hm(qd.get("from"), "22:00"), "to": hm(qd.get("to"), "07:00"),
                  "days": int(qd.get("days", 127)) & 127,
                  "allow": [k for k in (qd.get("allow") if qd.get("allow") is not None else QUIET_ALLOW) if k in ak]}
    return r


@router.post("/api/notify")
async def notify_set(request: Request):
    need(request, "admin")
    d = await request.json()
    c = cfg()
    c = json.loads(json.dumps(c))                    # Kopie, Zwischenspeicher nicht veraendern
    if "enabled" in d:
        c["enabled"] = bool(d["enabled"])
    if "water" in d:
        c["water"] = bool(d["water"])
    if d.get("tg_token_clear"):
        c["tg_token"], c["tg_bot"] = "", ""
    if d.get("tg_token"):
        tok = str(d["tg_token"]).strip()
        try:
            import asyncio
            c["tg_bot"] = await asyncio.to_thread(tg_check, tok)
        except Exception as e:
            raise HTTPException(400, f"Telegram-Bot-Token abgelehnt: {e}")
        c["tg_token"] = tok
    if "smtp" in d:
        s, old = d["smtp"] or {}, dict(c.get("smtp") or {})
        new = {"host": str(s.get("host") or "").strip(), "port": int(s.get("port") or 0) or None,
               "sec": s.get("sec") if s.get("sec") in ("starttls", "ssl", "none") else "starttls",
               "user": str(s.get("user") or "").strip(), "sender": str(s.get("sender") or "").strip(),
               "password": old.get("password", "")}
        if s.get("password"):
            new["password"] = str(s["password"])
        if s.get("password_clear"):
            new["password"] = ""
        c["smtp"] = new
    if "doors" in d:
        c["doors"] = [{"dev": str(x.get("dev")), "min": max(1, min(1440, int(float(x.get("min") or 10)))),
                       "repeat_min": max(0, min(1440, int(float(x.get("repeat_min") or 0)))),
                       "closed": bool(x.get("closed"))} for x in d["doors"] or [] if x.get("dev")]
    if "recipient" in d:
        x = d["recipient"] or {}
        recs = c["recipients"]
        i = next((n for n, r in enumerate(recs) if r["id"] == x.get("id")), None)
        if x.get("delete"):
            if i is not None:
                recs.pop(i)
        elif i is not None:
            recs[i] = _clean_rec(x, recs[i])
        else:
            if x.get("type") == "app" and any(r["type"] == "app" for r in recs):
                raise HTTPException(400, "Die Pagurus-App gibt es schon als Empfänger")
            recs.append(_clean_rec(x))
    save(c)
    return _view(cfg())


@router.post("/api/notify/test")
async def notify_test(request: Request):
    """Testnachricht an einen Empfaenger (id) oder an alle."""
    need(request, "admin")
    d = await request.json() if (await request.body()) else {}
    c = cfg()
    recs = [r for r in c["recipients"] if not d.get("id") or r["id"] == d["id"]]
    if not recs:
        raise HTTPException(404, "Empfänger nicht gefunden")
    errs = []
    import asyncio
    for r in recs:
        if r["type"] == "app":
            core.alert("cloud", "info", "Testnachricht – die App meldet sich.", push=False)
            q("UPDATE alerts SET app=1 WHERE id=(SELECT MAX(id) FROM alerts)")
            continue
        if not _ready(r, c):
            errs.append(f"{r['name']}: Zugangsdaten fehlen")
            continue
        err = await asyncio.to_thread(_send_one, (r["id"], "info", "Pagurus Cloud",
                                                  f"Testnachricht an {r['name']} – Benachrichtigungen funktionieren.",
                                                  3, None, False, True))
        if err:
            errs.append(f"{r['name']}: {err}")
    if errs:
        raise HTTPException(502, "; ".join(errs))
    return {"ok": True}


@router.post("/api/notify/tg_chats")
async def notify_tg_chats(request: Request):
    need(request, "admin")
    d = await request.json() if (await request.body()) else {}
    tok = str(d.get("token") or "").strip() or cfg().get("tg_token")
    if not tok:
        raise HTTPException(400, "Zuerst den Bot-Token eintragen")
    import asyncio
    try:
        return {"chats": await asyncio.to_thread(tg_chats, tok)}
    except Exception as e:
        raise HTTPException(502, f"Telegram: {e}")


@router.get("/api/alerts/{aid}/img")
def alert_img(aid: int):
    f = IMG_DIR / f"{int(aid)}.jpg"
    if not f.exists():
        raise HTTPException(404, "Kein Bild")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


def start():
    cfg()
    core.NOTIFY = sys.modules[__name__]
    threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_watch_loop, daemon=True).start()
