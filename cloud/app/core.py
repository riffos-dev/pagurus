# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Gemeinsame Grundlagen: Konfiguration, Datenbank, Einstellungen, Meldungen, Push."""
import json
import os
import queue
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(os.environ.get("DATA_DIR", "/data"))
DB_PATH = DATA / "cloud.db"
try:
    TZ = ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
except Exception:                       # z. B. POSIX-Regel "CET-1CEST,..." statt Zonenname: nicht am Start scheitern
    TZ = ZoneInfo("Europe/Berlin")
    os.environ["TZ"] = "Europe/Berlin"
KEEP_POWER_DAYS = int(os.environ.get("KEEP_POWER_DAYS", "31"))
OFFLINE_AFTER = int(os.environ.get("OFFLINE_AFTER", "180"))
OFFLINE_ALERT_AFTER = int(os.environ.get("OFFLINE_ALERT_AFTER", "120"))   # kurze Aussetzer nicht melden
NUKI_OFFLINE_ALERT_AFTER = int(os.environ.get("NUKI_OFFLINE_ALERT_AFTER", "21600"))   # Nuki schlaeft zwischendurch

_lock = threading.RLock()
DB = None


def q(sql, args=(), one=False):
    with _lock:
        cur = DB.execute(sql, args)
        rows = cur.fetchall()
        DB.commit()
        last = cur.lastrowid
    if one is None:
        return last
    return (rows[0] if rows else None) if one else rows


def qid(sql, args=()):
    """INSERT ausfuehren und neue Zeilen-ID liefern."""
    return q(sql, args, one=None)


def rename_everywhere(old, new):
    """Geraete-ID in allen Tabellen umschreiben: exakte Treffer, Kanaele (id~…) und Vorkommen in JSON-Texten
    (Regeln, Szenen, Wandtafeln …). IDs enthalten die MAC und sind eindeutig, ein Textersatz ist daher sicher."""
    n = 0
    with _lock:
        tables = [r[0] for r in DB.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            for c in DB.execute(f"PRAGMA table_info({t})").fetchall():
                if (c[2] or "").upper() not in ("TEXT", ""):
                    continue
                cur = DB.execute(f'UPDATE OR IGNORE "{t}" SET "{c[1]}"=REPLACE("{c[1]}", ?, ?) WHERE instr("{c[1]}", ?) > 0',
                                 (old, new, old))
                n += cur.rowcount
        DB.commit()
    return n


def _cols(table):
    return {r[1] for r in DB.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_col(table, col, decl):
    if col not in _cols(table):
        DB.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def init_db():
    global DB
    DATA.mkdir(parents=True, exist_ok=True)
    DB = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15)
    DB.row_factory = sqlite3.Row
    DB.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS devices(
      id TEXT PRIMARY KEY, name TEXT, model TEXT, app TEXT, ver TEXT, mac TEXT, ip TEXT, gen INTEGER,
      online INTEGER DEFAULT 0, last_seen REAL DEFAULT 0, first_seen REAL,
      comp TEXT, status TEXT DEFAULT '{}', info TEXT DEFAULT '{}',
      last_total REAL, today_wh REAL DEFAULT 0, hidden INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS power(dev TEXT, ts INTEGER, w REAL, PRIMARY KEY(dev, ts));
    CREATE TABLE IF NOT EXISTS energy(dev TEXT, day TEXT, wh REAL, PRIMARY KEY(dev, day));
    CREATE TABLE IF NOT EXISTS energy_h(dev TEXT, hour TEXT, wh REAL, PRIMARY KEY(dev, hour));
    CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, dev TEXT,
      kind TEXT, text TEXT, ack INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS alerts_ts ON alerts(ts);
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, pw TEXT, role TEXT, created REAL);
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT, created REAL, seen REAL);
    CREATE TABLE IF NOT EXISTS appliances(dev TEXT PRIMARY KEY, type TEXT, label TEXT,
      start_w REAL, start_s INTEGER, end_w REAL, end_s INTEGER, remind_min INTEGER,
      state TEXT DEFAULT 'idle', since REAL, run_id INTEGER, cand REAL, low REAL);
    CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY AUTOINCREMENT, dev TEXT, type TEXT,
      start REAL, end REAL, wh REAL, start_total REAL, peak_w REAL, cost REAL, ack INTEGER DEFAULT 0,
      reminded INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS runs_dev ON runs(dev, start);
    CREATE TABLE IF NOT EXISTS schedules(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, enabled INTEGER DEFAULT 1,
      days INTEGER DEFAULT 127, time TEXT, target TEXT, action TEXT, last_run TEXT);
    CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, enabled INTEGER DEFAULT 1,
      trig TEXT, action TEXT, last_fire REAL, active INTEGER DEFAULT 0, token TEXT);
    CREATE TABLE IF NOT EXISTS scenes(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, sort INTEGER DEFAULT 0,
      actions TEXT, last_run REAL);
    CREATE TABLE IF NOT EXISTS fridges(dev TEXT PRIMARY KEY, type TEXT, label TEXT, on_w REAL, max_run_min INTEGER,
      max_off_min INTEGER, dev_pct INTEGER, state TEXT, since REAL, alarm_run INTEGER DEFAULT 0,
      alarm_off INTEGER DEFAULT 0, last_dev_check TEXT);
    CREATE TABLE IF NOT EXISTS fridge_cycles(id INTEGER PRIMARY KEY AUTOINCREMENT, dev TEXT, start REAL, end REAL,
      peak_w REAL);
    CREATE INDEX IF NOT EXISTS fridge_cycles_dev ON fridge_cycles(dev, start);
    CREATE TABLE IF NOT EXISTS backups(id INTEGER PRIMARY KEY AUTOINCREMENT, dev TEXT, ts REAL, model TEXT,
      ver TEXT, data TEXT);
    CREATE INDEX IF NOT EXISTS backups_dev ON backups(dev, ts);
    """)
    _add_col("devices", "room", "TEXT DEFAULT ''")
    _add_col("power", "wmax", "REAL")
    _add_col("devices", "off_since", "REAL")
    _add_col("devices", "off_alerted", "INTEGER DEFAULT 0")
    _add_col("devices", "meter", "TEXT")                  # gekoppelter Energiemesser (z. B. Klimaanlage)
    _add_col("devices", "meter_hide", "INTEGER DEFAULT 1")
    _add_col("devices", "locked", "INTEGER DEFAULT 0")
    _add_col("devices", "combine", "INTEGER DEFAULT 0")    # Kanaele (2PM, 2.5) in einer Karte zusammenfassen
    _add_col("devices", "push", "REAL DEFAULT 0")          # Taster/Tueroeffner: nur fuer N Sekunden einschalten
    _add_col("devices", "push_label", "TEXT")              # Beschriftung des Tasters (Standard „Öffnen“)
    _add_col("devices", "ch_label", "TEXT")                # Name von Kanal 1 in der zusammengefassten Karte     # nur Anzeige: kein Schalten von Hand (Automatik laeuft)
    _add_col("alerts", "app", "INTEGER DEFAULT 1")        # Pagurus-App soll klingeln (notify.app_wants)
    _add_col("alerts", "img", "INTEGER DEFAULT 0")        # Bild unter /api/alerts/<id>/img
    DB.commit()


def setting(k, default=None):
    r = q("SELECT v FROM settings WHERE k=?", (k,), one=True)
    if r is None:
        return default
    try:
        return json.loads(r["v"])
    except Exception:
        return r["v"]


def set_setting(k, v):
    q("INSERT OR REPLACE INTO settings(k, v) VALUES(?,?)", (k, json.dumps(v)))


def now_local():
    return datetime.now(TZ)


def today():
    return now_local().strftime("%Y-%m-%d")


def price_eur_kwh():
    try:
        return float(setting("price_ct", 30.0)) / 100.0
    except Exception:
        return 0.30


def dev_name(dev):
    r = q("SELECT name FROM devices WHERE id=?", (dev,), one=True)
    return (r["name"] if r and r["name"] else dev)


# Offline-Geraete: Schaltzustand und Messwerte gelten nur, solange das Geraet erreichbar ist
LIVE_KINDS = ("switch", "light", "cct", "rgbw", "cover", "pm1", "climate", "fan", "em")
LIVE_KEYS = ("output", "apower", "voltage", "current", "freq", "pf", "temperature", "compressor", "phases",
             "current_C", "outlet_C", "outdoor_C", "ext_temperature_C", "ext_humidity")   # Klima: Messwerte


def offline_status(comp, st):
    """Zustand eines Offline-Geraets fuer Oberflaeche, Wandtafel, Portal und Apps: Schaltzustand, Leistung,
    Spannung, Strom und Temperatur der Elektronik sind unbekannt (None statt des letzten Werts – sonst stuende ein
    im Betrieb abgezogener Stecker weiter mit „AN, 1633 W“ da). Bei Klimaanlagen ebenso Raum-, Ausblas- und
    Außentemperatur sowie der Fuehler am Dongle (DHT22). Die Schluessel bleiben, weil Oberflaeche und Apps
    daran die Art des Geraets erkennen (Schalter, Messung, Licht). Zaehlerstand, Helligkeit, Rollo-Position und
    Einstellungen bleiben; ein fahrendes Rollo steht. Die Datenbank behaelt den letzten Stand (Regeln vergleichen
    beim Wiederkommen damit)."""
    if (comp or "").split(":")[0] not in LIVE_KINDS or not isinstance(st, dict):
        return st
    out = {**st, **{k: None for k in LIVE_KEYS if k in st}}
    if out.get("state") in ("opening", "closing", "calibrating"):
        out["state"] = "stopped"
    return out


def fmt_kwh(wh):
    return f"{wh / 1000:.2f} kWh".replace(".", ",") if wh >= 1000 else f"{wh:.0f} Wh"


def fmt_eur(e):
    return f"{e:.2f} €".replace(".", ",")


def fmt_dur(s):
    s = int(s)
    h, m = s // 3600, (s % 3600) // 60
    return f"{h}:{m:02d} h" if h else f"{m} min"


# ======================= Meldungen + Push =======================
PUSH_KINDS = {
    "overpower": "Überlast", "overtemp": "Übertemperatur", "offline": "Gerät offline",
    "online": "Gerät wieder online", "reset": "Reset am Gerät", "finished": "Gerät fertig",
    "reminder": "Erinnerung", "fridge": "Kühlgerät-Warnung", "rule": "Regel", "update": "Updates",
    "window": "Fenster offen (Heizen/Kühlen pausiert)", "heating": "Heizungs-Störung",
    "lock": "Türschloss", "battery": "Batterie schwach", "doorbell": "Klingel",
    "camera": "Kamera: Person/Fahrzeug erkannt", "adopt": "Neues Gerät gefunden",
    "net": "Netz (DHCP/DNS)", "smoke": "Rauchalarm", "smoke_test": "Rauchmelder-Probealarm",
    "water": "Wasseralarm", "open_long": "Tür/Fenster lange offen",
    "cover": "Rollo-Automatik (Sturmschutz, Aussperrschutz)",
    "printer": "Drucker (Störung, Toner, Auftrag hängt)",
    "vpn": "VPN: Client verbunden/getrennt",
    "upnp": "UPnP: neue Portfreigabe",
    "voicemail": "Anrufbeantworter: neue Nachricht",
    "call": "Verpasster Anruf",
    "omada": "Netzwerk: Access Point, Switch oder Internet ausgefallen",
}
DEFAULT_PUSH = ["overpower", "overtemp", "offline", "finished", "reminder", "fridge", "rule", "window", "heating",
                "lock", "battery", "doorbell", "camera", "adopt", "net", "smoke", "water", "open_long", "cover", "printer", "vpn", "upnp",
                "voicemail", "call", "omada"]
_pushq = queue.Queue()
NOTIFY = None                 # Modul notify (Empfaenger, Ruhezeiten, Versand) – setzt notify.start()


def default_prio(kind):
    return 5 if kind in ("overpower", "overtemp", "fridge", "heating", "smoke", "water") else \
        4 if kind in ("finished", "offline", "doorbell", "open_long") else 3


# Meldungen, deren dev keine Geraete-ID ist (z. B. „r:<Heizer-ID>“, „ww“ fuer Warmwasser): Module tragen hier
# einen Namensgeber ein (Praefix -> fn(dev) -> Name oder None), sonst stuende die rohe ID in Liste, App und Portal.
ALERT_NAMES = {}
KIND_LABEL = {"heating": "Heizung"}     # Kurzname der Art fuer Apps (Feld kl), wo er vom alten App-Text abweicht


def alert_rows(rows):
    """Zeilen aus alerts (mit name aus dem devices-JOIN) fuer Oberflaeche/App/Portal aufbereiten."""
    out = []
    for r in rows:
        d = dict(r)
        dev = d.get("dev") or ""
        if d.get("name") == dev:
            for pre, fn in ALERT_NAMES.items():
                if dev == pre or dev.startswith(pre):
                    try:
                        n = fn(dev)
                    except Exception:
                        n = None
                    if n:
                        d["name"] = n
                    break
        if d.get("kind") in KIND_LABEL:
            d["kl"] = KIND_LABEL[d["kind"]]
        out.append(d)
    return out


def alert(dev, kind, text, push=True, title=None, prio=None, img=None, to=None, alarm=False, audio=None):
    """Meldung speichern und (push=True) an die Empfaenger schicken, die diese Art wollen.
    img: JPEG-Bytes (Kamerabild), to: Liste von Empfaenger-IDs (sonst nach Art), alarm: auch in Ruhezeiten.
    audio: MP3-Bytes (Anrufbeantworter), gehen an Telegram und E-Mail mit."""
    n = NOTIFY
    app = 1 if push else 0
    if push and n:
        try:
            app = 1 if n.app_wants(kind, alarm, to) else 0
        except Exception as e:
            print("Benachrichtigung:", e, flush=True)
    aid = qid("INSERT INTO alerts(ts, dev, kind, text, app, img) VALUES(?,?,?,?,?,?)",
              (time.time(), dev, kind, text, app, 1 if img else 0))
    if img and n and not n.save_img(aid, img):
        q("UPDATE alerts SET img=0 WHERE id=?", (aid,))
    if push:
        title = title or PUSH_KINDS.get(kind, "Pagurus Cloud")
        prio = prio or default_prio(kind)
        if n:
            n.dispatch(aid, dev, kind, title, text, prio, img, to, alarm, audio)
        elif kind in (setting("push_kinds", DEFAULT_PUSH) or []):
            notify(title, text, prio)
    return aid


def notify(title, text, prio=3):
    """Nachricht ohne Eintrag in den Meldungen an alle Empfaenger (aeltere Aufrufe)."""
    n = NOTIFY
    if n:
        c = n.cfg()
        if c["enabled"]:
            for r in c["recipients"]:
                if r["type"] != "app" and r.get("enabled", True) and n._ready(r, c):
                    n._put(r["id"], "rule", title, text, prio, None, False)
        return
    _pushq.put((title, text, prio))


def _send(cfg, title, text, prio):
    errs = []
    if cfg.get("ntfy_url"):
        try:
            # JSON-Veroeffentlichung: Umlaute in Titel/Text ohne Header-Probleme
            base, _, topic = cfg["ntfy_url"].rstrip("/").rpartition("/")
            body = json.dumps({"topic": topic, "title": title, "message": text, "priority": prio,
                               "tags": ["house"]}).encode()
            h = {"Content-Type": "application/json"}
            if cfg.get("ntfy_token"):
                h["Authorization"] = "Bearer " + cfg["ntfy_token"]
            req = urllib.request.Request(base, data=body, headers=h, method="POST")
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:
            errs.append(f"ntfy: {e}")
    if cfg.get("tg_token") and cfg.get("tg_chat"):
        try:
            data = urllib.parse.urlencode({"chat_id": cfg["tg_chat"], "text": f"{title}\n{text}"}).encode()
            urllib.request.urlopen(f"https://api.telegram.org/bot{cfg['tg_token']}/sendMessage", data=data,
                                   timeout=10).read()
        except Exception as e:
            errs.append(f"Telegram: {e}")
    return errs


def push_cfg():
    return setting("push", {}) or {}


def push_test():
    cfg = push_cfg()
    if not cfg.get("ntfy_url") and not (cfg.get("tg_token") and cfg.get("tg_chat")):
        return ["Kein Push-Dienst eingetragen"]
    return _send(cfg, "Pagurus Cloud", "Testnachricht – Push funktioniert.", 3)


def _push_worker():
    while True:
        title, text, prio = _pushq.get()
        try:
            errs = _send(push_cfg(), title, text, prio)
            if errs:
                print("Push:", "; ".join(errs), flush=True)
        except Exception as e:
            print("Push:", e, flush=True)


def start_push():
    threading.Thread(target=_push_worker, daemon=True).start()
