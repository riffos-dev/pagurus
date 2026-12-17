# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""TV-Begrüßung (Plugin, TVGRUSS=1): Begrüßungsbild für Fernseher (Fire TV mit Fully Kiosk, Google TV …).

Übernommen vom früheren tv-server (Flask-App /opt/tv-begruessung, CT 105) – gleiche Anzeige, gleiche Daten:
- Anzeige http://<cloud>:8080/tvg/<token>/ ohne Anmeldung (Token = Zugang, steht unter Einstellungen → TV-Begrüßung).
  Uhr, Begrüßung nach Tageszeit, Wetter (Open-Meteo) mit Regenwarnung, Termine und Geburtstage aus iCal-Links,
  Müllabfuhr-Banner, Feiertage (Hessen), WLAN-Karte mit QR-Code, Diashow im Hintergrund.
- Einstellungen in der Cloud (Admin): Texte, Ort, Kalender, Schalter, WLAN, Bilder, TVs per ADB steuern.
- Daten in data/tvgruss/ (config.json wie beim alten Server, Bilder in images/). Alte config.json lässt sich in der
  Oberfläche übernehmen („Vom alten tv-server übernehmen“).
"""
import datetime as dt
import io
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from core import DATA

try:                                           # Kalender: nur mit den Bibliotheken (requirements.txt)
    import icalendar
    import recurring_ical_events
except Exception:                              # pragma: no cover
    icalendar = recurring_ical_events = None

ENABLED = os.environ.get("TVGRUSS", "0").strip().lower() not in ("0", "false", "no", "off", "aus")
router = APIRouter()
DIR = DATA / "tvgruss"
IMAGES = DIR / "images"
CONFIG_FILE = DIR / "config.json"
STATIC = Path(__file__).parent / "static"
ALLOWED = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_IMG = 30 << 20
TZ = ZoneInfo("Europe/Berlin")
UA = "RiffOS-Cloud/1.0 (TV-Begruessung)"

DEFAULTS = {
    "title": "Herzlich willkommen",
    "subtitle": "Schön, dass du da bist.",
    "city": "", "lat": None, "lon": None,
    "wifi_ssid": "", "wifi_password": "", "wifi_security": "WPA", "wifi_hidden": False,
    "show_wifi": False, "show_weather": True,
    "slide_seconds": 12,
    "cal_urls": "", "bday_urls": "", "cal_days": 7, "bday_days": 30,
    "tv_adb": "",
    "show_daygreet": True, "show_rain": True, "show_waste": True, "show_holidays": True,
    "mesh_srcs": [], "mesh_count": 5, "mesh_hours": 24,
    "version": 0,
    "token": "",
}
FLAGS = ("show_daygreet", "show_rain", "show_waste", "show_holidays", "show_wifi", "show_weather", "wifi_hidden")
TEXTS = ("title", "subtitle", "wifi_ssid", "wifi_password", "cal_urls", "bday_urls")
_lock = threading.RLock()


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _on():
    if not ENABLED:
        raise HTTPException(404, "Plugin TV-Begrüßung ist nicht installiert (Einstellungen → Plugins)")


# ---------------------------------------------------------------- Einstellungen
def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_FILE.read_text("utf-8")))
    except Exception:
        pass
    return cfg


def save_cfg(cfg, bump=True):
    with _lock:
        DIR.mkdir(parents=True, exist_ok=True)
        if bump:
            cfg["version"] = int(cfg.get("version", 0) or 0) + 1
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(CONFIG_FILE)


def token():
    with _lock:
        cfg = load_cfg()
        if not cfg.get("token"):
            cfg["token"] = secrets.token_urlsafe(9)
            save_cfg(cfg, bump=False)
        return cfg["token"]


def tv_targets(text):
    """ADB-Adressen aus Textfeld (Zeilen/Komma/Leerzeichen) -> Liste host:port."""
    out = []
    for t in re.split(r"[\s,;]+", str(text or "")):
        t = t.strip()
        if not t or t.startswith("#"):
            continue
        if ":" not in t:
            t += ":5555"
        if re.fullmatch(r"[A-Za-z0-9.\-]+:\d{1,5}", t) and t not in out:
            out.append(t)
    return out


def list_images():
    try:
        return sorted(p.name for p in IMAGES.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED)
    except FileNotFoundError:
        return []


def wifi_visible(cfg):
    return bool(cfg.get("show_wifi") and cfg.get("wifi_ssid"))


def public_cfg(cfg):
    """Was die Anzeige braucht – ohne Kalender-Links, TV-Adressen und Token. WLAN nur bei eingeschalteter Karte."""
    c = {k: v for k, v in cfg.items()
         if not k.startswith(("fully_", "wifi_")) and k not in ("cal_urls", "bday_urls", "tv_adb", "token")}
    c["images"] = list_images()
    if wifi_visible(cfg):
        c["wifi"] = {"ssid": cfg["wifi_ssid"],
                     "password": "" if cfg.get("wifi_security") == "nopass" else cfg.get("wifi_password", ""),
                     "open": cfg.get("wifi_security") == "nopass"}
    return c


def wifi_payload(cfg):
    def esc(s):
        return re.sub(r'([\\;,:"])', r"\\\1", s or "")
    sec = cfg.get("wifi_security", "WPA")
    p = f"WIFI:T:{sec};S:{esc(cfg['wifi_ssid'])};"
    if sec != "nopass":
        p += f"P:{esc(cfg['wifi_password'])};"
    if cfg.get("wifi_hidden"):
        p += "H:true;"
    return p + ";"


def http_get_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def now_local(at=""):
    """Aktuelle Zeit; zum Testen per ?at=2026-12-24T16:00 überschreibbar."""
    if at:
        try:
            d = dt.datetime.fromisoformat(at)
            return d if d.tzinfo else d.replace(tzinfo=TZ)
        except ValueError:
            pass
    return dt.datetime.now(TZ)


# ---------------------------------------------------------------- Wetter
_weather = {"t": 0, "key": None, "data": None}


def weather(cfg, now):
    key = (cfg["lat"], cfg["lon"])
    if not (_weather["key"] == key and time.time() - _weather["t"] < 600):
        qs = urllib.parse.urlencode({
            "latitude": cfg["lat"], "longitude": cfg["lon"],
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "hourly": "precipitation_probability,precipitation",
            "timezone": "Europe/Berlin", "forecast_days": 4})
        try:
            data = http_get_json("https://api.open-meteo.com/v1/forecast?" + qs)
            _weather.update(t=time.time(), key=key, data=data)
        except Exception as e:
            if _weather["key"] != key or not _weather["data"]:
                raise HTTPException(502, str(e))
    out = dict(_weather["data"])
    out["rain"] = rain_info(out, now) if cfg.get("show_rain", True) else None
    return out


def rain_info(data, now, hours=12):
    """Regen in den nächsten 12 h: warnen bei Wahrscheinlichkeit >= 60 % oder Summe >= 1 mm."""
    h = data.get("hourly") or {}
    times = h.get("time") or []
    probs = [p or 0 for p in (h.get("precipitation_probability") or [])]
    mm = [m or 0 for m in (h.get("precipitation") or [])]
    key = now.strftime("%Y-%m-%dT%H:00")
    idx = next((i for i, t in enumerate(times) if t >= key), None)
    if idx is None or not probs or not mm:
        return None
    win = range(idx, min(idx + hours, len(times), len(probs), len(mm)))
    if not win:
        return None
    max_p = max(probs[i] for i in win)
    total = round(sum(mm[i] for i in win), 1)
    start = next((i for i in win if probs[i] >= 60 or mm[i] >= 0.3), None)
    if start is None:
        start = next((i for i in win if mm[i] > 0 or probs[i] == max_p), win[0])
    return {"warn": max_p >= 60 or total >= 1, "from": times[start][11:13], "now": start == idx,
            "max_prob": max_p, "sum_mm": total}


def geocode(city):
    qs = urllib.parse.urlencode({"name": city, "count": 1, "language": "de"})
    res = http_get_json("https://geocoding-api.open-meteo.com/v1/search?" + qs)
    return (res.get("results") or [None])[0]


# ---------------------------------------------------------------- Kalender
_ics = {}                                      # url -> (zeit, Calendar)
_ics_lock = threading.Lock()


def url_list(text):
    out = []
    for line in str(text or "").splitlines():
        u = line.strip()
        if u and not u.startswith("#"):
            out.append("https://" + u[len("webcal://"):] if u.startswith("webcal://") else u)
    return [u for u in out if u.lower().startswith(("http://", "https://"))]


def fetch_ics(url, max_age=600):
    if icalendar is None:
        return None
    with _ics_lock:
        hit = _ics.get(url)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            cal = icalendar.Calendar.from_ical(r.read(8 << 20))
        with _ics_lock:
            _ics[url] = (time.time(), cal)
        return cal
    except Exception as e:
        print(f"[tvgruss] Kalender {url[:50]}…: {e}", flush=True)
        return hit[1] if hit else None


def to_local(v):
    """date/datetime -> (datetime lokal, ganztägig?)"""
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=TZ)
        return v.astimezone(TZ), False
    return dt.datetime(v.year, v.month, v.day, tzinfo=TZ), True


WASTE_RE = re.compile(
    r"müll(?!er)|abfall|tonne|wertstoff|altglas|altpapier|sperrgut|glascontainer|grünschnitt|grüngut|schadstoff"
    r"|\bgelbe[rn]?\s+s[aä]ck|\b(?:bio|papier|glas|rest)\b", re.I)


def occurrences(cfg, start, end):
    """Alle Termin-Vorkommen aus allen Kalendern zwischen start und end."""
    out = []
    for url in url_list(cfg.get("cal_urls")):
        cal = fetch_ics(url)
        if cal is None:
            continue
        try:
            occ = recurring_ical_events.of(cal).between(start, end)
        except Exception as e:
            print(f"[tvgruss] Kalender-Auswertung: {e}", flush=True)
            continue
        for ev in occ:
            if "DTSTART" not in ev:
                continue
            s, allday = to_local(ev["DTSTART"].dt)
            e_raw = ev.get("DTEND")
            e = to_local(e_raw.dt)[0] if e_raw else s
            out.append({"s": s, "e": e, "allday": allday,
                        "title": str(ev.get("SUMMARY", "")).strip() or "(ohne Titel)",
                        "location": str(ev.get("LOCATION", "")).strip()})
    return out


def get_events(occ, now):
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for o in occ:
        s, e, allday = o["s"], o["e"], o["allday"]
        if (not allday and e < now) or (allday and e <= today):
            continue
        out.append({"start": s.isoformat(), "end": e.isoformat(), "allday": allday,
                    "title": o["title"], "location": o["location"], "waste": bool(WASTE_RE.search(o["title"]))})
    return out


def waste_banner(occ, now):
    """Ab 15 Uhr am Vortag „Morgen: …“, am Tag selbst bis 12 Uhr „Heute: …“."""
    today = now.date()
    groups = {}
    for o in sorted(occ, key=lambda o: o["s"]):
        if not WASTE_RE.search(o["title"]):
            continue
        d = o["s"].date()
        if d == today + dt.timedelta(days=1) and now.hour >= 15:
            when = "Morgen"
        elif d == today and now.hour < 12:
            when = "Heute"
        else:
            continue
        titles = groups.setdefault(when, [])
        if o["title"] not in titles:
            titles.append(o["title"])
    return [w + ": " + " & ".join(t) for w, t in groups.items()]


def easter(y):
    """Ostersonntag (Anonymous Gregorian algorithm)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    return dt.date(y, (h + l_ - 7 * m + 114) // 31, (h + l_ - 7 * m + 114) % 31 + 1)


def holidays_he(y):
    o, td = easter(y), dt.timedelta
    return [(dt.date(y, 1, 1), "Neujahr"), (o - td(days=2), "Karfreitag"), (o, "Ostersonntag"),
            (o + td(days=1), "Ostermontag"), (dt.date(y, 5, 1), "Tag der Arbeit"),
            (o + td(days=39), "Christi Himmelfahrt"), (o + td(days=49), "Pfingstsonntag"),
            (o + td(days=50), "Pfingstmontag"), (o + td(days=60), "Fronleichnam"),
            (dt.date(y, 10, 3), "Tag der Deutschen Einheit"), (dt.date(y, 12, 25), "1. Weihnachtsfeiertag"),
            (dt.date(y, 12, 26), "2. Weihnachtsfeiertag")]


def upcoming_holidays(today, days=14):
    end = today + dt.timedelta(days=days)
    return sorted((d, n) for y in (today.year, today.year + 1) for d, n in holidays_he(y) if today <= d <= end)


def get_birthdays(cfg, now):
    today = now.date()
    days = int(cfg.get("bday_days", 30) or 30)
    seen, out = set(), []
    for url in url_list(cfg.get("bday_urls")):
        cal = fetch_ics(url)
        if cal is None:
            continue
        for ev in cal.walk("VEVENT"):
            if "DTSTART" not in ev:
                continue
            d0 = ev["DTSTART"].dt
            d0 = d0.date() if isinstance(d0, dt.datetime) else d0
            name = str(ev.get("SUMMARY", "")).strip()
            for y in (today.year, today.year + 1):                 # nächstes Vorkommen (29.02. -> 28.02.)
                try:
                    nxt = dt.date(y, d0.month, d0.day)
                except ValueError:
                    nxt = dt.date(y, 2, 28)
                if nxt >= today:
                    break
            delta = (nxt - today).days
            if delta > days:
                continue
            age = nxt.year - d0.year if ("RRULE" in ev and 1900 < d0.year < nxt.year) else None
            if (name, nxt) in seen:                                 # doppelt: Eintrag mit Alter bevorzugen
                if age is not None:
                    for b in out:
                        if b["name"] == name and b["date"] == nxt.isoformat() and b["age"] is None:
                            b["age"] = age
                continue
            seen.add((name, nxt))
            out.append({"date": nxt.isoformat(), "days": delta, "name": name, "age": age})
    out.sort(key=lambda x: x["days"])
    return out


def agenda(cfg, now):
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    occ = occurrences(cfg, today, today + dt.timedelta(days=max(2, int(cfg.get("cal_days", 7) or 7)) + 1))
    events = get_events(occ, now)
    holiday_today = ""
    if cfg.get("show_holidays", True):
        for d, n in upcoming_holidays(now.date()):
            if d == now.date():
                holiday_today = n
            s = dt.datetime(d.year, d.month, d.day, tzinfo=TZ)
            events.append({"start": s.isoformat(), "end": (s + dt.timedelta(days=1)).isoformat(), "allday": True,
                           "title": n, "location": "", "waste": False, "holiday": True})
    events.sort(key=lambda x: (x["start"][:10], not x["allday"], not x.get("holiday"), x["start"]))
    return {"now": now.isoformat(timespec="minutes"), "events": events, "birthdays": get_birthdays(cfg, now),
            "waste": waste_banner(occ, now) if cfg.get("show_waste", True) else [], "holiday_today": holiday_today}


# ---------------------------------------------------------------- TV per ADB
TV_CMDS = {
    "wake": ("TV eingeschaltet", ["input", "keyevent", "224"]),
    "sleep": ("TV in Standby", ["input", "keyevent", "223"]),
    "dream": ("Begrüßung gestartet", ["am", "start", "-n", "de.tvbegruessung.schoner/.PreviewActivity"]),
    "home": ("Startseite", ["input", "keyevent", "3"]),
}
ADB_HOME = DIR / "adb"                         # adbkey bleibt erhalten (TV fragt nur einmal „Debugging zulassen?“)


def adb(target, *args, timeout=8):
    env = dict(os.environ, HOME=str(ADB_HOME))
    ADB_HOME.mkdir(parents=True, exist_ok=True)
    c = subprocess.run(["adb", "connect", target], capture_output=True, text=True, timeout=timeout, env=env)
    cout = (c.stdout + c.stderr).strip()
    if any(w in cout.lower() for w in ("failed", "cannot", "unable")):
        return 1, cout
    r = subprocess.run(["adb", "-s", target, *args], capture_output=True, text=True, timeout=timeout, env=env)
    return r.returncode, (r.stdout + r.stderr).strip()


def tv_run(target, cmd):
    """Einen Befehl auf einem TV ausführen -> kurze Rückmeldung."""
    try:
        if cmd == "dream":
            adb(target, "shell", "input", "keyevent", "224")
        rc, out = adb(target, "shell", *TV_CMDS[cmd][1])
        if "unauthorized" in out:
            return "nicht freigegeben – am TV „Debugging zulassen“ bestätigen"
        if "failed to connect" in out or "No route" in out or "Connection refused" in out:
            return "nicht erreichbar"
        if rc != 0 or "error" in out.lower():
            return f"Fehler: {out[:150]}"
        return "OK"
    except FileNotFoundError:
        return "adb ist in der Cloud nicht installiert"
    except subprocess.TimeoutExpired:
        return "nicht erreichbar (Zeitüberschreitung)"
    except Exception as e:
        return f"nicht erreichbar: {e}"


# ---------------------------------------------------------------- Anzeige (ohne Anmeldung, mit Token)
def _tok(tok):
    _on()
    if not secrets.compare_digest(str(tok), token()):
        raise HTTPException(404, "Unbekannte Adresse – Link unter Einstellungen → TV-Begrüßung prüfen")


@router.get("/tvg/{tok}")
def tvg_redirect(tok: str):
    _tok(tok)
    return Response(status_code=307, headers={"Location": f"/tvg/{tok}/"})


@router.get("/tvg/{tok}/")
def tvg_page(tok: str):
    _tok(tok)
    return FileResponse(STATIC / "tvgruss.html", headers={"Cache-Control": "no-store"})


@router.get("/tvg/{tok}/config")
def tvg_config(tok: str):
    _tok(tok)
    return JSONResponse(public_cfg(load_cfg()), headers={"Cache-Control": "no-store"})


@router.get("/tvg/{tok}/weather")
def tvg_weather(tok: str, at: str = ""):
    _tok(tok)
    cfg = load_cfg()
    if cfg.get("lat") is None:
        raise HTTPException(404, "kein Ort gesetzt")
    return weather(cfg, now_local(at))


@router.get("/tvg/{tok}/agenda")
def tvg_agenda(tok: str, at: str = ""):
    _tok(tok)
    return agenda(load_cfg(), now_local(at))


def mesh_feed(cfg):
    """MeshCore-Kanaele fuer die Anzeige (bis 3, je die letzten Nachrichten)."""
    srcs = cfg.get("mesh_srcs") or []
    if not srcs:
        return []
    try:
        import meshcore
        if not meshcore.ENABLED:
            return []
    except Exception:
        return []
    out = []
    for s in srcs[:3]:
        out.append({"src": s, "name": meshcore.channel_name(s),
                    "msgs": [{"ts": int(m["ts"]), "from": m["from"], "text": m["text"], "out": m["out"]}
                             for m in meshcore.recent(s, int(cfg.get("mesh_count") or 5),
                                                      int(cfg.get("mesh_hours") or 24))]})
    return out


@router.get("/tvg/{tok}/mesh")
def tvg_mesh(tok: str):
    _tok(tok)
    return JSONResponse({"channels": mesh_feed(load_cfg())}, headers={"Cache-Control": "no-store"})


@router.get("/tvg/{tok}/wifi.svg")
def tvg_wifi(tok: str):
    _tok(tok)
    cfg = load_cfg()
    if not wifi_visible(cfg):
        raise HTTPException(404)
    import segno
    buf = io.BytesIO()
    segno.make(wifi_payload(cfg), error="m").save(buf, kind="svg", scale=10, border=2, dark="#111", light="#fff")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.get("/tvg/{tok}/images/{name}")
def tvg_image(tok: str, name: str):
    _tok(tok)
    p = (IMAGES / name).resolve()
    if p.parent != IMAGES.resolve() or not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


# ---------------------------------------------------------------- Einstellungen (Admin)
def view():
    cfg = load_cfg()
    tok = token()
    cfg["token"] = tok
    try:
        import meshcore
        mesh = meshcore.channel_list() if meshcore.ENABLED else None
    except Exception:
        mesh = None
    return {"enabled": ENABLED, "cfg": cfg, "images": list_images(), "tvs": tv_targets(cfg.get("tv_adb")),
            "path": f"/tvg/{tok}/", "ical": icalendar is not None, "mesh": mesh}


@router.get("/api/tvgruss")
def api_get(request: Request):
    need(request, "admin")
    _on()
    return view()


@router.post("/api/tvgruss/config")
async def api_save(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    msg = "Gespeichert."
    with _lock:
        cfg = load_cfg()
        for k in TEXTS:
            if k in d:
                cfg[k] = str(d[k] or "").strip()[:4000]
        if d.get("wifi_security") in ("WPA", "WEP", "nopass"):
            cfg["wifi_security"] = d["wifi_security"]
        for k in FLAGS:
            if k in d:
                cfg[k] = bool(d[k])
        if "tv_adb" in d:
            cfg["tv_adb"] = "\n".join(tv_targets(d["tv_adb"]))
        if "mesh_srcs" in d:
            cfg["mesh_srcs"] = [str(x) for x in (d["mesh_srcs"] or []) if re.fullmatch(r"ch:\d{1,2}", str(x))][:3]
        for k, lo, hi in (("slide_seconds", 3, 3600), ("cal_days", 1, 60), ("bday_days", 1, 366),
                          ("mesh_count", 1, 10), ("mesh_hours", 1, 168)):
            if k in d:
                try:
                    cfg[k] = min(hi, max(lo, int(d[k])))
                except (TypeError, ValueError):
                    pass
        if "cal_urls" in d or "bday_urls" in d:
            with _ics_lock:
                _ics.clear()
        city = str(d.get("city", cfg.get("city")) or "").strip()
        if city and city != cfg.get("city"):
            try:
                hit = geocode(city)
                if hit:
                    cfg["city"], cfg["lat"], cfg["lon"] = hit["name"], hit["latitude"], hit["longitude"]
                    msg += f" Ort: {hit['name']} ({hit.get('admin1', '')})"
                else:
                    msg += f" Ort „{city}“ nicht gefunden."
            except Exception as e:
                msg += f" Ortssuche fehlgeschlagen: {e}"
        elif not city:
            cfg["city"], cfg["lat"], cfg["lon"] = "", None, None
        save_cfg(cfg)
    r = view()
    r["msg"] = msg
    return r


@router.post("/api/tvgruss/import")
async def api_import(request: Request):
    """config.json des alten tv-servers übernehmen (alle bekannten Felder, Token bleibt)."""
    need(request, "admin")
    _on()
    try:
        d = await request.json()
    except Exception:
        raise HTTPException(400, "Keine gültige config.json")
    if not isinstance(d, dict):
        raise HTTPException(400, "Keine gültige config.json")
    with _lock:
        cfg = load_cfg()
        n = 0
        for k in DEFAULTS:
            if k in d and k not in ("version", "token"):
                cfg[k] = d[k]
                n += 1
        if cfg.get("lat") is not None:
            try:
                cfg["lat"], cfg["lon"] = float(cfg["lat"]), float(cfg["lon"])
            except (TypeError, ValueError):
                cfg["lat"] = cfg["lon"] = None
        cfg["tv_adb"] = "\n".join(tv_targets(cfg.get("tv_adb")))
        save_cfg(cfg)
    with _ics_lock:
        _ics.clear()
    r = view()
    r["msg"] = f"{n} Einstellungen übernommen."
    return r


@router.post("/api/tvgruss/token")
def api_token(request: Request):
    """Neue Adresse für die Anzeige (alte gilt dann nicht mehr)."""
    need(request, "admin")
    _on()
    with _lock:
        cfg = load_cfg()
        cfg["token"] = secrets.token_urlsafe(9)
        save_cfg(cfg, bump=False)
    return view()


@router.post("/api/tvgruss/image")
async def api_upload(request: Request, name: str = ""):
    """Ein Bild hochladen (Rohdaten im Body, Dateiname als ?name=…)."""
    need(request, "admin")
    _on()
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(400, "Nur JPG, PNG, WebP oder GIF")
    body = await request.body()
    if not body or len(body) > MAX_IMG:
        raise HTTPException(400, "Bild leer oder größer als 30 MB")
    IMAGES.mkdir(parents=True, exist_ok=True)
    (IMAGES / f"{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}").write_bytes(body)
    save_cfg(load_cfg())
    return view()


@router.get("/api/tvgruss/image/{name}")
def api_image(name: str, request: Request):
    need(request, "admin")
    _on()
    p = (IMAGES / name).resolve()
    if p.parent != IMAGES.resolve() or not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


@router.delete("/api/tvgruss/image/{name}")
def api_image_del(name: str, request: Request):
    need(request, "admin")
    _on()
    p = (IMAGES / name).resolve()
    if p.parent == IMAGES.resolve() and p.is_file():
        p.unlink()
    save_cfg(load_cfg())
    return view()


@router.post("/api/tvgruss/tv/{cmd}")
async def api_tv(cmd: str, request: Request):
    need(request, "admin")
    _on()
    if cmd not in TV_CMDS:
        raise HTTPException(400, "Unbekannter Befehl")
    d = await request.json() if (await request.body()) else {}
    targets = tv_targets(load_cfg().get("tv_adb"))
    sel = str(d.get("target") or "all")
    if sel != "all":
        targets = [t for t in targets if t == sel]
    if not targets:
        raise HTTPException(400, "TV-Adresse fehlt")
    import asyncio

    def go():
        with ThreadPoolExecutor(max_workers=len(targets)) as ex:
            return list(ex.map(lambda t: tv_run(t, cmd), targets))
    res = await asyncio.to_thread(go)
    return {"label": TV_CMDS[cmd][0], "results": [{"tv": t.rsplit(":", 1)[0], "res": r} for t, r in zip(targets, res)]}
