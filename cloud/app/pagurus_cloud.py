# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus Cloud – kleine Heim-Cloud fuer Pagurus-OS- und Shelly-Gen2+-Geraete.

Die Geraete verbinden sich per MQTT (Gen2-Format) mit dem Broker. Diese App liest mit, speichert Status,
Leistung und Energie in SQLite und bietet die Weboberflaeche: Geraete und Raeume, Waesche & Co. mit
Fertig-Erkennung, Energie und Kosten, Zeitplaene und Regeln, Meldungen mit Push, Firmware, Sicherungen.
"""
import asyncio
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse, FileResponse, JSONResponse, PlainTextResponse

import addon_tuya
import adopt
import apclients
import anwesenheit
import blu
import cameras
import climate
import core
import covers
import coverq
import doorcatch
import demo
import devrefs
import devsched
import dhcp
import dnsfilter
import drucker
import upnp
import updsrc
import wireguard
import energy_view
import engine
import fridge
import fwmirror
import gen2
import hacompat
import intercom
import localrules
import matter
import heizung
import history
import scripts
import panel
import elevate
import heizbad
import shellycfg
import fritz
import tafelpost
import telefon
import denon
import musik
import meshcore
import omada
import riffcloud
import riffsdr
import riffstream
import tvgruss
import victron
import wiz
import rtl433
import radio
import raumtemp
import zigbee
import notify
import doorguard
import nuki
import plugins
import portal
import roomctl
import rolloauto
import shade
import shellyws
import smoke
import vision
import voice
import wetter
import winopen
from bus import BUS, check_offline, ht_overdue, on_frame, seen, set_status
from core import (DATA, dev_name, KEEP_POWER_DAYS, OFFLINE_AFTER, TZ, alert, alert_rows, now_local, price_eur_kwh, q, qid,
                  set_setting, setting, today)

VERSION = json.loads((Path(__file__).parent / "version.json").read_text())["version"]
UPDATE_URL = os.environ.get("UPDATE_URL", "")    # leer = Update-Server mit Reserve GitHub (updsrc.py)
PASSWORD = os.environ.get("CLOUD_PASSWORD", "")
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Pagurus Cloud (RiffOS Beta)", version=VERSION)


# ======================= Benutzer =======================
ROLES = ("admin", "user", "viewer")      # Admin: alles · Benutzer: schalten · Betrachter: nur lesen


def pw_hash(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()
    return f"{salt}${h}"


def pw_ok(pw, stored):
    try:
        salt, _ = stored.split("$", 1)
        return hmac.compare_digest(pw_hash(pw, salt), stored)
    except Exception:
        return False


def users_exist():
    return bool(q("SELECT 1 FROM users LIMIT 1", one=True))


def ensure_admin():
    """CLOUD_PASSWORD legt beim ersten Start den Benutzer 'admin' an (bzw. setzt sein Passwort)."""
    if not PASSWORD:
        return
    r = q("SELECT pw FROM users WHERE name='admin'", one=True)
    if not r:
        q("INSERT INTO users(name, pw, role, created) VALUES('admin',?,'admin',?)", (pw_hash(PASSWORD), time.time()))
    elif setting("admin_pw_from_env", True) and not pw_ok(PASSWORD, r["pw"]):
        q("UPDATE users SET pw=? WHERE name='admin'", (pw_hash(PASSWORD),))


# Interner Zugang fuer Anfragen, die das Fernzugang-Portal durchreicht (nur von diesem Rechner aus,
# Schluessel wechselt bei jedem Start). Rolle: portal._relay_auth.
INTERNAL_KEY = secrets.token_hex(24)


def current_user(request: Request):
    ik = request.headers.get("x-pagurus-internal", "")
    if ik and hmac.compare_digest(ik, INTERNAL_KEY) and request.client and request.client.host in ("127.0.0.1", "::1"):
        role = request.headers.get("x-pagurus-role", "viewer")
        return {"name": "portal", "role": role if role in ROLES else "viewer"}
    if not users_exist():
        return {"name": "admin", "role": "admin", "open": True}
    auth_h = request.headers.get("authorization", "")
    tok = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else request.cookies.get("hc", "")
    if tok:
        s = q("SELECT s.name, s.exp, s.rc, s.scope, u.role FROM sessions s JOIN users u ON u.name=s.name WHERE s.token=?",
              (tok,), one=True)
        if s and riffcloud.session_ok(s):
            q("UPDATE sessions SET seen=? WHERE token=?", (time.time(), tok))
            return {"name": s["name"], "role": s["role"], "scope": s["scope"]}
    return None


def need(request, role):
    u = request.state.user
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(u["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


OPEN_PATHS = ("/api/login", "/api/info/public") + riffcloud.OPEN_PATHS


@app.middleware("http")
async def auth(request: Request, call_next):
    p = request.url.path
    ip = request.client.host if request.client else None
    ha = p in hacompat.PATHS and panel.by_ip(ip)                     # Wall-Display-Pruefung
    vk = p in voice.KEY_PATHS and voice.key_ok(request.headers.get("x-pagurus-voice", ""))   # Sprachdienst
    vk = vk or p in telefon.KEY_PATHS and telefon.key_ok(request.headers.get("x-pagurus-telefon", ""))   # Telefondienst
    if p.startswith("/api/") and p not in OPEN_PATHS and not ha and not vk:
        u = current_user(request)
        if not u:
            if hacompat.watched(p):
                hacompat.note(ip, request.method, p, 401)
            return JSONResponse({"detail": "Anmeldung erforderlich"}, status_code=401)
        if u.get("scope") == "bg" and not riffcloud.bg_ok(request.method, p):   # RiffCloud: Push/Widget ohne PIN
            return JSONResponse({"detail": "Dafür RiffCloud öffnen und die PIN eingeben"}, status_code=403)
        request.state.user = u
    resp = await call_next(request)
    if hacompat.watched(p):
        hacompat.note(ip, request.method, p, resp.status_code)
    return resp


@app.post("/api/login")
async def login(request: Request, response: Response):
    d = await request.json()
    if not users_exist():
        return {"ok": True}
    name = str(d.get("name") or "admin").strip()
    r = q("SELECT pw FROM users WHERE name=?", (name,), one=True)
    if not r or not pw_ok(str(d.get("password", "")), r["pw"]):
        raise HTTPException(401, "Name oder Passwort falsch")
    tok = secrets.token_urlsafe(24)
    q("INSERT INTO sessions(token, name, created, seen) VALUES(?,?,?,?)", (tok, name, time.time(), time.time()))
    response.set_cookie("hc", tok, max_age=365 * 86400, httponly=True, samesite="lax")
    return {"ok": True, "token": tok}         # Token fuer die App (Authorization: Bearer …)


@app.post("/api/logout")
def logout(request: Request, response: Response):
    q("DELETE FROM sessions WHERE token=?", (request.cookies.get("hc", ""),))
    response.delete_cookie("hc")
    return {"ok": True}


@app.get("/api/users")
def users(request: Request):
    need(request, "admin")
    return [{"name": r["name"], "role": r["role"], "created": r["created"]}
            for r in q("SELECT * FROM users ORDER BY name")]


@app.post("/api/users")
async def user_save(request: Request):
    need(request, "admin")
    d = await request.json()
    name, role, pw = str(d.get("name", "")).strip(), d.get("role", "user"), d.get("password") or ""
    if not name or role not in ROLES:
        raise HTTPException(400, "Name und Rolle angeben")
    r = q("SELECT 1 FROM users WHERE name=?", (name,), one=True)
    if not r:
        if len(pw) < 6:
            raise HTTPException(400, "Passwort mindestens 6 Zeichen")
        if role != "admin" and not users_exist():              # sonst kommt niemand mehr an die Einstellungen
            raise HTTPException(400, "Zuerst einen Administrator anlegen")
        q("INSERT INTO users(name, pw, role, created) VALUES(?,?,?,?)", (name, pw_hash(pw), role, time.time()))
    else:
        if name == "admin" and role != "admin":
            raise HTTPException(400, "admin bleibt Administrator")
        q("UPDATE users SET role=? WHERE name=?", (role, name))
        if pw:
            if len(pw) < 6:
                raise HTTPException(400, "Passwort mindestens 6 Zeichen")
            q("UPDATE users SET pw=? WHERE name=?", (pw_hash(pw), name))
            q("DELETE FROM sessions WHERE name=?", (name,))
            if name == "admin":
                set_setting("admin_pw_from_env", False)
    return {"ok": True}


@app.delete("/api/users/{name}")
def user_delete(name: str, request: Request):
    need(request, "admin")
    if name == "admin":
        raise HTTPException(400, "admin kann nicht gelöscht werden")
    q("DELETE FROM users WHERE name=?", (name,))
    q("DELETE FROM rc_devices WHERE user=?", (name,))
    q("DELETE FROM sessions WHERE name=?", (name,))
    return {"ok": True}


# ======================= Start =======================
def ping_devices(devs):
    """Lebenszeichen per RPC abfragen; liefert die Geraete, die geantwortet haben."""
    import concurrent.futures
    if not devs:                                 # Weg waehlt BUS.rpc: WebSocket, MQTT oder HTTP
        return set()

    def one(d):
        try:
            BUS.rpc(d, "Sys.GetStatus", None, 5)
            return d
        except Exception:
            return None
    with concurrent.futures.ThreadPoolExecutor(min(8, len(devs))) as ex:
        return {d for d in ex.map(one, devs) if d}


def watchdog():
    while True:
        time.sleep(20)
        try:
            lim = time.time() - OFFLINE_AFTER
            # Batteriefuehler (BLU, Door/Window, H&T) schlafen zwischen den Meldungen – nicht als offline melden.
            # Geraete ohne Leistungsmessung (Plus 1, Mini, i4 …) senden oft minutenlang nichts: vor „offline“
            # erst selbst nachfragen (Sys.GetStatus). Nur wer nicht antwortet, gilt als offline.
            # Nuki meldet nur bei Aenderungen; online/offline kommt dort ueber „connected“ (Last Will des Brokers).
            # Kameras fragt cameras.py selbst ab.
            # Rauchmelder schlafen bis zu 24 h – smoke.check() prueft ihren eigenen Rhythmus.
            # Zigbee: online/offline meldet Zigbee2MQTT selbst (availability) – nicht per RPC nachfragen.
            stale = [r["id"] for r in q("SELECT id FROM devices WHERE online=1 AND last_seen<? AND id NOT LIKE 'zb-%' "
                                        "AND COALESCE(comp,'') NOT IN ('sensor:0','lock:0','camera:0') "
                                        "AND COALESCE(comp,'') NOT LIKE 'smoke:%'", (lim,))]
            alive = ping_devices({d.split("~")[0] for d in stale})
            for d in stale:
                seen(d, online=None if d.split("~")[0] in alive else False)
            ht_overdue()                          # Shelly H&T mit Pagurus OS: zu lange nichts gemeldet
            check_offline()
            smoke.check()
            q("DELETE FROM power WHERE ts<?", (int(time.time()) - KEEP_POWER_DAYS * 86400,))
            q("DELETE FROM alerts WHERE ts<? AND ack=1", (time.time() - 180 * 86400,))
            q("DELETE FROM sessions WHERE seen<?", (time.time() - 365 * 86400,))
            riffcloud.cleanup()
            fridge.cleanup()
        except Exception as e:
            print("Watchdog:", e, flush=True)


@app.on_event("startup")
def startup():
    core.init_db()
    history.init_db()                           # eigene Datei data/history.db (HISTORY=0: aus)
    blu.init_db()
    anwesenheit.init_db()
    winopen.init_db()
    rolloauto.init_db()
    riffcloud.init_db()
    core._add_col("schedules", "run", "TEXT DEFAULT 'auto'")   # auto = im Geraet, wenn moeglich (localrules)
    climate.init_db()
    panel.init_db()
    blu.BUS = BUS
    fwmirror.BUS = BUS
    ensure_admin()
    pk = setting("push_kinds")                 # neue Push-Art in bestehende Auswahl aufnehmen (einmalig)
    if pk is not None and "fridge" not in pk and not setting("mig_push_fridge"):
        set_setting("push_kinds", pk + ["fridge"])
    set_setting("mig_push_fridge", True)
    pk = setting("push_kinds")
    if pk is not None and "window" not in pk and not setting("mig_push_window"):
        set_setting("push_kinds", pk + ["window"])
    set_setting("mig_push_window", True)
    pk = setting("push_kinds")
    if pk is not None and "heating" not in pk and not setting("mig_push_heating"):
        set_setting("push_kinds", pk + ["heating"])
    set_setting("mig_push_heating", True)
    pk = setting("push_kinds")
    if pk is not None and "adopt" not in pk and not setting("mig_push_adopt"):
        set_setting("push_kinds", pk + ["adopt"])
    set_setting("mig_push_adopt", True)
    pk = setting("push_kinds")
    if pk is not None and "net" not in pk and not setting("mig_push_net"):
        set_setting("push_kinds", pk + ["net"])
    set_setting("mig_push_net", True)
    pk = setting("push_kinds")
    if pk is not None and "smoke" not in pk and not setting("mig_push_smoke"):
        set_setting("push_kinds", pk + ["smoke"])     # Rauchalarm muss auch bei alter Auswahl ankommen
    set_setting("mig_push_smoke", True)
    core.start_push()
    notify.start()                              # Empfaenger, Ruhezeiten, Tuer lange offen, Wasser
    tafelpost.start()                           # Telegram-Nachrichten an die Tafeln, mit „Gelesen“
    doorcatch.snapshot()                        # Schloss-Zustand vor dem Ausfall (fuer verpasste Tuer-Zeitplaene)
    BUS.start()
    shellyws.start(BUS, on_frame)               # Shelly Gen2+ per WebSocket (schnellster Weg), HTTP-Abfrage als Reserve
    apclients.start(BUS)                        # Geraete hinter Shelly-Range-Extender: Adresse fuer „Geraet oeffnen“
    engine.start(BUS)
    localrules.start(BUS)                       # Regeln/Zeitplaene im RiffOS-Geraet (Cloud = Editor)
    shade.start(BUS)
    covers.start(BUS)
    rolloauto.start(BUS)                        # Automatik je Rollo (Zeiten, Beschattung, Sturm, Aussperrschutz)
    devsched.start(BUS)
    winopen.start(BUS)
    climate.start(BUS)
    roomctl.start(BUS)
    nuki.start(BUS)
    fritz.start(BUS)
    victron.start(BUS)
    wiz.start(BUS)
    denon.start(BUS)                            # Denon/Marantz-Receiver lokal, DENON=0 schaltet ab
    musik.start()                               # Musik-Fernbedienung (Navidrome/Radio/HEOS), MUSIK=0 schaltet ab
    riffstream.start()                          # nur mit RIFFSTREAM=1: Videos als Fernsehprogramm
    meshcore.start(BUS)                         # MeshCore-Proxy (Funknetz), MESHCORE=0 schaltet ab
    zigbee.start(BUS)                           # nur mit ZIGBEE=1: Zigbee-Geraete ueber Zigbee2MQTT
    rtl433.start(BUS)                           # Funkfuehler 433/868 MHz (rtl_433), RTL433=0 schaltet ab
    elevate.start(BUS)
    shellycfg.start(BUS)                        # Shelly-Konfigurator (Einstellungen → Shelly)
    heizung.start(BUS)                          # Raumheizer „Steckdose + Fühler“ regelt die Cloud selbst
    cameras.start()
    adopt.start()
    dhcp.start(BUS)                             # nur mit DHCP=1: Adressen und Namen selbst verwalten
    dnsfilter.start(BUS)                        # Werbefilter im DNS (mit DHCP=1, DNSFILTER=0 = aus)
    drucker.start(BUS)                          # Plugin Drucker (DRUCKER=1): Warteschlange, Zustand, Meldungen
    telefon.start(BUS)                          # Plugin Telefon (TELEFON=1): Anrufbeantworter, Anrufliste
    wireguard.start(BUS)                        # Add-on VPN (WG=1, BETA): WireGuard-Server, Clients, Meldungen
    upnp.start(BUS)                             # Add-on UPnP (UPNP=1, BETA): Portfreigaben fuer ein eigenes LAN
    matter.start(BUS)
    vision.start()
    scripts.start(BUS)
    voice.start(BUS)                            # nur mit VOICE=1: Sprachsteuerung (Whisper/Piper)
    omada.start(BUS)                            # Plugin Omada (OMADA=1): Access Points, Clients, Ausfall-Meldungen
    anwesenheit.start(BUS)                      # Anwesenheit (ANWESENHEIT=0 schaltet ab)
    demo.start()                                # nur mit DEMO=1: simulierte Geraete
    history.start()                             # Verlauf: Abtasten, Verdichten, bisherigen Verlauf uebernehmen
    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=updater_loop, daemon=True).start()
    portal.start(devices)


@app.on_event("shutdown")
def shutdown():
    history.flush_now()                         # offene 5-Minuten-Werte nicht verlieren
    rtl433.flush_now()                          # Liste „Empfangen“ sichern


app.include_router(hacompat.router)
app.include_router(heizung.router)
app.include_router(cameras.router)
app.include_router(scripts.router)
app.include_router(adopt.router)
app.include_router(dhcp.router)
app.include_router(dnsfilter.router)
app.include_router(drucker.router)
app.include_router(telefon.router)
app.include_router(wireguard.router)
app.include_router(upnp.router)
app.include_router(matter.router)
app.include_router(vision.router)
app.include_router(fritz.router)
app.include_router(victron.router)
app.include_router(wiz.router)
app.include_router(denon.router)
app.include_router(meshcore.router)
app.include_router(omada.router)
app.include_router(tvgruss.router)
app.include_router(riffcloud.router)
app.include_router(riffsdr.router)
app.include_router(riffstream.router)
app.include_router(zigbee.router)
app.include_router(rtl433.router)
app.include_router(elevate.router)
app.include_router(shellycfg.router)
app.include_router(notify.router)
app.include_router(history.router)
app.include_router(voice.router)
app.include_router(anwesenheit.router)
app.include_router(shellyws.router)
app.include_router(plugins.router)


@app.get("/")
def index(request: Request):
    if request.client and panel.by_ip(request.client.host):   # gebundenes Wall Display: gleich seine Tafel
        return RedirectResponse("/wd", status_code=302)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


def _static(f, t):
    return lambda: FileResponse(STATIC / f, media_type=t, headers={"Cache-Control": "no-cache"})


for _f, _t in (("manifest.webmanifest", "application/manifest+json"), ("sw.js", "text/javascript"),
               ("tvnav.js", "text/javascript"),
               ("icon-192.png", "image/png"), ("icon-512.png", "image/png"), ("apple-touch-icon.png", "image/png")):
    app.get("/" + _f, include_in_schema=False)(_static(_f, _t))


# ======================= Geraete =======================
async def rpc_async(dev, method, params=None, timeout=6):
    try:
        return await asyncio.to_thread(BUS.rpc, dev, method, params, timeout)
    except Exception as e:
        raise HTTPException(502, str(e))


def is_pagurus(r):
    info = json.loads(r["info"] or "{}")
    return str(info.get("fw_id", "")).startswith(("hermit", "pagurus")) or \
        str(r["model"] or "").upper().startswith(("HERMIT", "PAGURUS"))


def dev_row(r, latest=None):
    st = json.loads(r["status"] or "{}")
    if not r["online"]:                           # offline: kein „AN“ und keine Leistung vom letzten Stand
        st = core.offline_status(r["comp"], st)
    e = q("SELECT wh FROM energy WHERE dev=? AND day=?", (r["id"], today()), one=True)
    wh = round(e["wh"], 1) if e else 0.0
    pag = is_pagurus(r)
    out = {
        "id": r["id"], "name": r["name"] or "", "room": r["room"] or "", "model": r["model"], "app": r["app"],
        "ver": r["ver"], "mac": r["mac"], "ip": r["ip"], "gen": r["gen"], "online": bool(r["online"]),
        "last_seen": r["last_seen"], "comp": r["comp"], "status": st, "hermit": pag,   # Feldname bleibt (Oberflaeche, TV-App)
        "today_wh": wh, "today_cost": round(wh / 1000 * price_eur_kwh(), 2), "fw_new": None,
        "locked": bool(r["locked"]),
        "via": shellyws.via(r["id"]),               # Weg der Meldungen: ws, wso, mqtt, http
    }
    ap = apclients.lookup(r["mac"]) if r["mac"] else None
    if ap:                                        # hinter Shelly-Range-Extender: nur ueber Portweiterleitung erreichbar
        out["web"] = ap["url"]
        out["ap_via"] = ap["via"]
    wl = omada.wifi_of(r["mac"]) if r["mac"] else None
    if wl:                                        # Plugin Omada: Access Point und Empfang laut Controller
        out["wlan"] = wl
    if r["push"]:                                 # Taster/Tueroeffner: Knopf statt An/Aus
        out["push"] = r["push"]
        out["push_label"] = r["push_label"] or "Öffnen"
    if "~" in r["id"]:                           # zweiter Kanal eines Geraets
        base = q("SELECT name FROM devices WHERE id=?", (r["id"].split("~")[0],), one=True)
        out["channel_of"] = r["id"].split("~")[0]
        if not out["name"]:
            out["name"] = f"{(base['name'] if base and base['name'] else out['channel_of'])} · Kanal {int(r['id'].split('~')[1]) + 1}"
    elif pag and latest:
        out["fw_new"] = latest if engine.ver_tuple(latest) > engine.ver_tuple(r["ver"]) else None
    elif r["id"] in engine.FW["gen2"]:
        out["fw_new"] = engine.FW["gen2"][r["id"]]
    a = engine.appliance(r["id"])
    if a:
        out["appliance"] = {"type": a["type"], "label": a["label"], "state": a["state"]}
    f = fridge.get(r["id"])
    if f:
        out["fridge"] = {"label": f["label"], "state": f["state"], "alarm": bool(f["alarm_run"] or f["alarm_off"])}
    if r["meter"]:                                 # gekoppelter Energiemesser: Leistung und Verbrauch uebernehmen
        m = q("SELECT * FROM devices WHERE id=?", (r["meter"],), one=True)
        if m:
            ms = json.loads(m["status"] or "{}")
            me = q("SELECT wh FROM energy WHERE dev=? AND day=?", (m["id"], today()), one=True)
            mwh = round(me["wh"], 1) if me else 0.0
            out["meter"] = {"id": m["id"], "name": m["name"] or m["id"], "online": bool(m["online"]),
                            "apower": ms.get("apower") if m["online"] else None, "today_wh": mwh,
                            "today_cost": round(mwh / 1000 * price_eur_kwh(), 2), "hide": bool(r["meter_hide"])}
    if "~" not in r["id"]:                        # Fuehler am Shelly Add-on (temperature:100…, humidity:100)
        xs = q("""SELECT comp, value, unit, ts FROM sensors WHERE dev=? AND
                  (comp LIKE 'temperature:1__' OR comp LIKE 'humidity:1__') ORDER BY comp""", (r["id"],))
        if xs:
            out["addon"] = [{"comp": x["comp"], "value": x["value"], "unit": x["unit"],
                             "age": round(time.time() - x["ts"])} for x in xs]
    if (r["comp"] or "").startswith("climate:"):
        w = winopen.view(r["id"])
        if w:
            out["winopen"] = w
    p = q("SELECT id, meter_hide FROM devices WHERE meter=? LIMIT 1", (r["id"],), one=True)
    if p:                                          # ist selbst Energiemesser eines anderen Geraets
        out["meter_of"] = p["id"]
        out["meter_hidden"] = bool(p["meter_hide"])
    return out


@app.get("/api/devices")
def devices():
    latest = engine.FW["pagurus"]
    rows = q("SELECT * FROM devices WHERE hidden=0 ORDER BY COALESCE(NULLIF(room,''),'~'), COALESCE(NULLIF(name,''), id)")
    out = [dev_row(r, latest) for r in rows]
    rk = room_key(layout()["rooms"])             # Raeume in der eingestellten Reihenfolge
    out.sort(key=lambda d: (rk(d["room"]), (d["name"] or d["id"]).lower()))   # Kanal 2 neben Kanal 1
    comb = {r["id"]: r for r in rows if r["combine"] and "~" not in r["id"]}
    if comb:                                     # mehrkanalige Geraete: Kanaele in der Karte von Kanal 1
        by = {d["id"]: d for d in out}
        for base, r in comb.items():
            kids = [d for d in out if d.get("channel_of") == base]
            if base in by and kids:
                by[base]["combined"] = True
                by[base]["ch_label"] = r["ch_label"] or "Kanal 1"
                by[base]["channels"] = kids
                for k in kids:
                    k["combined_into"] = base
    return out


def get_dev(dev):
    r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        raise HTTPException(404, "Unbekanntes Gerät")
    return r


def not_locked(r):
    if r["locked"]:
        raise HTTPException(423, "Gesperrt – Schalten von Hand ist für dieses Gerät abgeschaltet")


@app.post("/api/devices/{dev}/rpc")
async def dev_rpc(dev: str, request: Request):
    need(request, "admin")
    get_dev(dev)
    d = await request.json()
    return {"result": await rpc_async(dev, d["method"], d.get("params"))}


@app.post("/api/devices/{dev}/switch")
async def dev_switch(dev: str, request: Request):
    need(request, "user")
    not_locked(get_dev(dev))
    d = await request.json()
    try:
        res = await asyncio.to_thread(BUS.switch, dev, d.get("on") if "on" in d else None, d.get("brightness"),
                                      d.get("cover"), d.get("pos"))
    except Exception as e:
        raise HTTPException(502, str(e))
    return {"result": res}


@app.post("/api/devices/{dev}/push")
async def dev_push(dev: str, request: Request):
    """Taster/Tueroeffner (z. B. Tuerfalle): Ausgang fuer die eingestellte Dauer einschalten, danach schaltet das
    Geraet selbst ab (toggle_after) – auch wenn die Verbindung zur Cloud danach abreisst."""
    need(request, "user")
    r = get_dev(dev)
    not_locked(r)
    secs = float(r["push"] or 0) or 1.0
    comp = r["comp"] or "switch:0"
    kind, _, cid = comp.partition(":")
    if kind not in ("switch", "light", "cct", "rgbw"):
        raise HTTPException(400, "Kein Schaltausgang")
    m = {"switch": "Switch", "light": "Light", "cct": "CCT", "rgbw": "RGBW"}[kind]
    try:
        import anwesenheit
        anwesenheit.mark_cmd(dev)
    except Exception:
        pass
    res = await rpc_async(dev, f"{m}.Set", {"id": int(cid or 0), "on": True, "toggle_after": secs})
    try:
        set_status(dev, comp, await rpc_async(dev, f"{m}.GetStatus", {"id": int(cid or 0)}), merge=True)
    except HTTPException:
        pass
    return {"result": res, "secs": secs}


@app.post("/api/devices/{dev}/smoke/mute")
async def dev_smoke_mute(dev: str, request: Request):
    """Rauchmelder: Alarm stummschalten (Smoke.Mute) – geht nur, solange der Melder wach ist."""
    need(request, "user")
    r = get_dev(dev)
    if not (r["comp"] or "").startswith("smoke:"):
        raise HTTPException(400, "Kein Rauchmelder")
    try:
        res = await asyncio.to_thread(smoke.mute, dev)
    except Exception as e:
        raise HTTPException(502, str(e))
    return {"result": res}


@app.post("/api/devices/{dev}/fan")
async def dev_fan(dev: str, request: Request):
    """Deckenventilator (Pagurus OS IR-Sender): an/aus, Stufe, Plus/Minus, Licht, Drehrichtung."""
    need(request, "user")
    not_locked(get_dev(dev))
    d = await request.json()
    try:
        res = await asyncio.to_thread(BUS.fan, dev, str(d.get("action") or ""), d.get("speed"))
    except Exception as e:
        raise HTTPException(502, str(e))
    return {"result": res}


@app.post("/api/devices/{dev}/climate")
async def dev_climate(dev: str, request: Request):
    """Klimaanlage (Pagurus OS ESP32): Modus, Solltemperatur, Luefter, Swing, Eco/Turbo/Leise/Nacht."""
    need(request, "user")
    d = await request.json()
    if "on" in d:                       # "Nur Anzeige" sperrt bei Klimageraeten nur Ein/Aus
        not_locked(get_dev(dev))
    p = {"id": 0}
    for k in ("on", "mode", "target_C", "fan", "swing_v", "swing_h", "eco", "turbo", "mute", "sleep", "display", "display_toggle"):
        if k in d:
            p[k] = d[k]
    if set(p) == {"id", "target_C"} and roomctl.active(dev):
        # Raumregelung: nur den Wunsch merken und sofort antworten – die Regelung stellt die Anlagen (der ganzen
        # Ebene) gleich danach. Sonst wartet jeder Tastendruck auf das Klimageraet (Midea bis ~4 s).
        try:
            w = float(p["target_C"])
        except (TypeError, ValueError):
            raise HTTPException(400, "target_C ungültig")
        await asyncio.to_thread(roomctl.set_wish, dev, w)
        return {"result": {"wish": w}}
    try:
        p = await asyncio.to_thread(roomctl.filter_set, dev, p)
        res = await asyncio.to_thread(BUS.rpc, dev, "Climate.Set", p)
        st = await asyncio.to_thread(BUS.rpc, dev, "Climate.GetStatus", {"id": 0})
        set_status(dev, "climate:0", st, merge=True)
    except Exception as e:
        raise HTTPException(502, str(e))
    return {"result": res}


# ======================= Taster (Plus i4 u. a.) =======================
BTN_EVENTS = ("single_push", "double_push", "triple_push", "long_push")


def _btn_rules(dev):
    out = []
    for r in q("SELECT * FROM rules"):
        t = json.loads(r["trig"] or "{}")
        if t.get("type") == "event" and t.get("dev") == dev and str(t.get("comp", "")).startswith(("input:", "button:")) \
                and t.get("event") in BTN_EVENTS and t.get("btn"):
            out.append((r, t))
    return out


def _btn_comp(dev, inp):
    """Komponente einer Taste (inp ab 0): Shelly-Eingang input:<n>, BLU-Taster button:<n+1> (wie blu.py meldet)."""
    return f"button:{inp + 1}" if dev.startswith("blu-") else f"input:{inp}"


def _btn_inp(comp):
    k, n = comp.split(":")
    return int(n) - 1 if k == "button" else int(n)


@app.get("/api/buttons/{dev}")
def buttons_get(dev: str, request: Request):
    """Zuordnung Eingang × Druckart -> Aktion (intern als Regeln mit Kennzeichen btn gespeichert)."""
    need(request, "admin")
    get_dev(dev)
    m = []
    for r, t in _btn_rules(dev):
        a = (json.loads(r["action"] or "[]") or [{}])[0]
        m.append({"input": _btn_inp(t["comp"]), "event": t["event"], "target": a.get("target"),
                  "mode": a.get("mode", "toggle"), "enabled": bool(r["enabled"])})
    return {"map": m, "events": BTN_EVENTS}


@app.post("/api/buttons/{dev}")
async def buttons_save(dev: str, request: Request):
    need(request, "admin")
    get_dev(dev)
    d = await request.json()
    rows = []
    for x in d.get("map") or []:
        if not x.get("target"):
            continue
        if x.get("event") not in BTN_EVENTS:
            raise HTTPException(400, "Unbekannte Druckart")
        _target_ok(x["target"])
        mode = x.get("mode") or "toggle"
        if x["target"].startswith("scene:"):
            mode = "on"
        elif x["target"].startswith("omada:"):
            if "/dev/" in x["target"]:
                mode = "reboot"                          # Access Point, Switch, Router: nur Neustart
            if not engine.act_ok(x["target"], mode):
                raise HTTPException(400, "Aktion passt nicht zum Ziel")
        elif mode not in ("on", "off", "toggle") + engine.LIGHT_MODES:
            raise HTTPException(400, "Aktion: an, aus, umschalten oder Licht")
        rows.append((int(x.get("input", 0)), x["event"], x["target"], mode))
    for r, _ in _btn_rules(dev):
        q("DELETE FROM rules WHERE id=?", (r["id"],))
    names = {"single_push": "kurz", "double_push": "doppelt", "triple_push": "dreifach", "long_push": "lang"}
    for inp, ev, target, mode in rows:
        trig = {"type": "event", "dev": dev, "comp": _btn_comp(dev, inp), "event": ev, "btn": True}
        act = [{"type": "switch", "target": target, "mode": mode}]
        qid("INSERT INTO rules(name, enabled, trig, action) VALUES(?,?,?,?)",
            (f"Taster {dev_name(dev)} {inp + 1} {names[ev]}", 1, json.dumps(trig), json.dumps(act)))
    return {"ok": True, "count": len(rows)}


# ======================= Wandtafeln (Wall Display) =======================
@app.get("/api/panels")
def panels_list(request: Request):
    need(request, "admin")
    return panel.all_panels()


@app.post("/api/panels")
async def panels_save(request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        pid = panel.save(d)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if d.get("new_token"):
        panel.new_token(pid)
    return {"id": pid}


@app.get("/api/panels/heiz-aztouch")
async def panels_heiz_aztouch(request: Request):
    """Quellen fuer die Seite Heizung & Bad aus einem RiffOS-AZ-Touch-Display lesen (Vorbelegung im Tafel-Dialog)."""
    need(request, "admin")
    try:
        return await asyncio.to_thread(heizbad.from_aztouch)
    except RuntimeError as e:
        raise HTTPException(404, str(e))


@app.post("/api/panels/{pid}/wake")
def panels_wake(pid: int, request: Request):
    """Tafel/Tablet hell machen (Test des Aufweckens)."""
    need(request, "user")
    heizbad.wake(pid)
    return {"ok": True}


@app.get("/api/panels/log")
def panels_log(request: Request):
    """Letzte Anfragen von Displays an die Home-Assistant-Pruefung – zeigt, mit welcher IP das Display kommt."""
    need(request, "admin")
    return list(hacompat.LOG)


@app.delete("/api/panels/{pid}")
def panels_delete(pid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM panels WHERE id=?", (pid,))
    return {"ok": True}


def _panel(tok, request=None):
    """Tafel ueber den Schluessel in der Adresse oder – kurze Adresse /wd – ueber die IP des Absenders."""
    p = panel.by_ip(request.client.host if request and request.client else None) if tok == "-" else panel.by_token(tok)
    if not p:
        raise HTTPException(404, "Unbekannte Wandtafel – Adresse prüfen bzw. Gerät in der Cloud an die Tafel binden")
    return p


@app.get("/wd")
def wd_short(request: Request):
    _panel("-", request)
    return FileResponse(STATIC / "wd.html", headers={"Cache-Control": "no-store"})


@app.get("/wd/{tok}")
def wd_page(tok: str, request: Request):
    _panel(tok, request)
    return FileResponse(STATIC / "wd.html", headers={"Cache-Control": "no-store"})


@app.get("/wd/{tok}/tuer")
def wd_tuer_page(tok: str, request: Request):
    """Tuerspion fuer Tablets/Tuerspion-App: Kamera gross, Nuki mit PIN-Block, Klingel."""
    p = _panel(tok, request)
    page = "aussen.html" if (p["kind"] or "") == "aussen" else "tuer.html"     # Aussenstelle: eigene Anzeige
    return FileResponse(STATIC / page, headers={"Cache-Control": "no-store"})


@app.get("/wd/{tok}/state")
def wd_state(tok: str, request: Request):
    return panel.state(_panel(tok, request), devices())


@app.get("/wd/{tok}/haus")
def wd_haus(tok: str, request: Request):
    """Haussteuerung der Tafel: alle Raeume mit Temperaturen, Licht, Rollos, Klima."""
    p = _panel(tok, request)
    if not panel.haus_on(p):
        raise HTTPException(403, "Haussteuerung ist für diese Tafel nicht eingeschaltet")
    return panel.haus_state(p, devices())


@app.get("/wd/{tok}/heizer")
async def wd_heizer(tok: str, request: Request):
    """Raumheizer fuer die Seite Heizung der Haussteuerung (eigener Aufruf: fragt die Geraete ab)."""
    p = _panel(tok, request)
    if not panel.haus_on(p):
        raise HTTPException(403, "Haussteuerung ist für diese Tafel nicht eingeschaltet")
    return {"heaters": await asyncio.to_thread(heizung.tab_view)}


async def _haus_heat(p, tid, a, v):
    """Ebene (zone:<Name>) oder Raumheizer (heater:<ID>) vom Tablet stellen."""
    if not p["control"] or not panel.haus_on(p):
        raise HTTPException(403, "Nicht erlaubt")
    kind, _, ref = tid.partition(":")
    try:
        if kind == "heater":
            await asyncio.to_thread(heizung.tab_act, ref, a, v)
        elif a == "target":
            await asyncio.to_thread(roomctl.zone_wish, ref, v)
        elif a == "hold":                                 # Timer am Handwert: Stunden dazu, 0 = zurueck zum Zeitplan
            await asyncio.to_thread(roomctl.hold_set, ref, v)
        else:
            raise HTTPException(400, "Unbekannte Aktion")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


def _haus_ok(p, tid):
    """Tafel mit Haussteuerung darf Licht/Schalter, Rollos und Klima aller Raeume bedienen (keine Taster/Schloesser)."""
    kind, _, ref = tid.partition(":")
    if kind != "dev" or not panel.haus_on(p):
        return False
    r = q("SELECT * FROM devices WHERE id=? AND hidden=0", (ref,), one=True)
    if not r or not (r["room"] or ""):
        return False
    d = dev_row(r)
    if q("SELECT 1 FROM devices WHERE meter=? AND meter_hide=1", (ref,), one=True):
        d["meter_hidden"] = True
    return panel.haus_dev_ok(d)


@app.get("/wd/{tok}/heiz")
async def wd_heiz(tok: str, request: Request):
    """Seite Heizung & Bad (wie AZ-Touch): Warmwasser-Logik, Zirkulation, Heizluefter Bad."""
    p = _panel(tok, request)
    heiz = (panel.inner_cfg(p) or {}).get("heiz")
    if not panel.bad_on(p) and not (heiz or {}).get("ww_ip"):     # Lesen auch fuer die Warmwasser-Kachel (Temperatur-Seite)
        raise HTTPException(403, "Heizung & Bad ist für diese Tafel nicht eingeschaltet")
    return await asyncio.to_thread(heizbad.state, heiz)


@app.post("/wd/{tok}/heiz")
async def wd_heiz_act(tok: str, request: Request):
    p = _panel(tok, request)
    if not panel.bad_on(p) or not p["control"]:
        raise HTTPException(403, "Nicht erlaubt")
    d = await request.json()
    try:
        await asyncio.to_thread(heizbad.act, (panel.inner_cfg(p) or {}).get("heiz"), d.get("a"), d.get("v"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return await asyncio.to_thread(heizbad.state, (panel.inner_cfg(p) or {}).get("heiz"), 0)


@app.post("/wd/{tok}/act")
async def wd_act(tok: str, request: Request):
    """Bedienung von der Tafel: nur Kacheln dieser Tafel, nur wenn die Tafel bedienen darf."""
    p = _panel(tok, request)
    d = await request.json()
    tid, a, v = str(d.get("id") or ""), d.get("a"), d.get("v")
    if tid.startswith(("zone:", "heater:")):
        return await _haus_heat(p, tid, a, v)
    if not p["control"] or not (panel.allowed(p, tid) or _haus_ok(p, tid)):
        raise HTTPException(403, "Nicht erlaubt")
    kind, _, ref = tid.partition(":")
    try:
        if kind == "scene":
            errs = await asyncio.to_thread(engine.run_scene, int(ref))
            return {"errors": errs}
        r = get_dev(ref)
        not_locked(r)
        if a == "lock" and r["comp"] == "lock:0" and v in ("unlatch", "unlock", "lock"):
            if v != "lock":
                err = panel.check_pin(p, d.get("pin"))
                if err:
                    raise HTTPException(403, err)
            try:
                res = await asyncio.to_thread(nuki.command, ref, v)
            except ValueError as e:
                raise HTTPException(400, str(e))
            what = {"unlatch": "geöffnet", "unlock": "aufgeschlossen", "lock": "abgeschlossen"}[v]
            q("INSERT INTO alerts(ts, dev, kind, text) VALUES(?,?,?,?)",
              (time.time(), ref, "lock", f"{dev_name(ref)}: {what} über „{p['name']}“"))
            return {"ok": True, **res}
        if a == "toggle":
            await asyncio.to_thread(BUS.switch, ref)
        elif a == "set":                                  # gezielt an/aus (z. B. „Alle Lichter aus“)
            await asyncio.to_thread(BUS.switch, ref, bool(v))
        elif a == "target" and r["comp"] == "thermostat:0":   # Heizkoerperregler (FRITZ!DECT): Solltemperatur
            await asyncio.to_thread(fritz.set_target, ref, float(v))
        elif a == "bri":
            await asyncio.to_thread(BUS.switch, ref, None, int(v))
        elif a == "cover" and v in ("open", "stop", "close"):
            await asyncio.to_thread(BUS.switch, ref, None, None, v)
        elif a == "pos":
            await asyncio.to_thread(BUS.switch, ref, None, None, None, int(v))
        elif a == "climate" and isinstance(v, dict):
            prm = {"id": 0, **{k: x for k, x in v.items() if k in panel.CLIMATE_KEYS}}
            prm = await asyncio.to_thread(roomctl.filter_set, ref, prm)
            await asyncio.to_thread(BUS.rpc, ref, "Climate.Set", prm)
            st = await asyncio.to_thread(BUS.rpc, ref, "Climate.GetStatus", {"id": 0})
            set_status(ref, "climate:0", st, merge=True)
        else:
            raise HTTPException(400, "Unbekannte Aktion")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, str(e))
    return {"ok": True}


@app.get("/wd/{tok}/snap/{cid}.jpg")
async def wd_snap(tok: str, cid: str, request: Request, w: int = 640, h: int = 360):
    """Kamerabild fuer Tafel/Tuerspion: nur Kameras dieser Tafel, eingepasst in w×h (Baseline-JPEG)."""
    p = _panel(tok, request)
    if not panel.allowed(p, "dev:" + cid) or not cameras.cam(cid):
        raise HTTPException(404, "Kamera gehört nicht zu dieser Tafel")
    try:
        img = await asyncio.to_thread(cameras.snap_fit, cid, w, h)
    except Exception as e:
        raise HTTPException(502, f"Kamera: {e}")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/wd/{tok}/door")
async def wd_door(tok: str, request: Request, after: int = -1, h: str = "", timeout: int = 20):
    """Tuerspion (Long-Polling): Schloss, Kameras, gerade erkannte Gesichter und neue Klingel-/Gesicht-Ereignisse.
    Kommt sofort zurueck, wenn es Ereignisse mit seq > after gibt oder sich der Zustand (Hash h) geaendert hat.
    after=-1: nur aktuelle seq (keine alten Ereignisse); recent = letzte 8 Ereignisse fuer die Verlaufsliste."""
    p = _panel(tok, request)
    panel.SEEN[p["id"]] = time.time()           # fuer die Liste: wann die Tafel zuletzt nachgefragt hat
    if (p["kind"] or "") == "aussen":
        intercom.seen(p["id"])                  # Aussenstelle erreichbar (fuer „Sprechstelle bereit/offline“)
    end = time.time() + max(0, min(timeout, 30))
    first = after < 0
    while True:
        st = await asyncio.to_thread(panel.door_state, p, tok)
        hs = panel.door_hash(st)
        evs, seq = cameras.events_after(max(after, 0))
        mine = [] if st.get("notuer") else panel.door_events(evs, st["cams"], p["id"],
                                                             all_rings=st.get("kind") == "aussen")
        new = [] if first else mine
        if first or new or hs != h or time.time() >= end or await request.is_disconnected():
            return {**st, "h": hs, "seq": seq, "events": new, "recent": mine[-8:] if first else [], "ts": time.time()}
        await asyncio.sleep(0.4)
        p = panel.by_id(p["id"]) or p           # geaenderte Tafel-Einstellungen (Radio …) sofort ausliefern


@app.post("/wd/{tok}/post/{mid}/ok")
def wd_post_ok(tok: str, mid: int, request: Request):
    """„Gelesen“ fuer eine Telegram-Nachricht an der Tafel – Absender bekommt Bescheid."""
    p = _panel(tok, request)
    try:
        return tafelpost.ack(p["id"], mid)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.get("/wd/{tok}/radio/search")
async def wd_radio_search(tok: str, request: Request, q: str = ""):
    """Radio-Seite: Sender im Verzeichnis radio-browser.info suchen."""
    p = _panel(tok, request)
    if not (panel.inner_cfg(p) or {}).get("radio"):
        raise HTTPException(403, "Radio ist an dieser Tafel nicht eingeschaltet")
    try:
        return {"list": await asyncio.to_thread(radio.search, q)}
    except Exception as e:
        raise HTTPException(502, f"Senderverzeichnis nicht erreichbar: {e}")


@app.post("/wd/{tok}/radio")
async def wd_radio_save(tok: str, request: Request):
    """Radio-Seite am Geraet: Senderliste aendern {op: add|del|move, …} (radio.edit; {sender: […]} = ganze Liste, alte
    Seiten) oder Radio-Einstellungen {cfg: {own?, set?: {vs, vm, off}}}. Antwort: neuer Stand."""
    p = _panel(tok, request)
    d = await request.json()
    try:
        radio.need_radio(p["id"])
        if isinstance(d.get("cfg"), dict):
            radio.configure(p["id"], {k: d["cfg"][k] for k in ("own", "set") if k in d["cfg"]})
        else:
            radio.edit(p["id"], d if d.get("op") else {"op": "set", "sender": d.get("sender")})
        c = panel.inner_cfg(panel.by_id(p["id"])) or {}
        return {"sender": radio.sender(c), "rset": radio.view(c)}
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


# ======================= Reiter Multimedia (radio.py, musik.py) =======================
async def _mm(fn, *a):
    try:
        await asyncio.to_thread(fn, *a)
        return await asyncio.to_thread(musik.multimedia)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e) or type(e).__name__)


@app.get("/api/multimedia")
async def api_mm():
    return await asyncio.to_thread(musik.multimedia)


@app.get("/api/multimedia/search")
async def api_mm_search(request: Request, q: str = ""):
    """Sender im Verzeichnis radio-browser.info suchen."""
    need(request, "user")
    try:
        return {"list": await asyncio.to_thread(radio.search, q)}
    except Exception as e:
        raise HTTPException(502, f"Senderverzeichnis nicht erreichbar: {e}")


@app.post("/api/multimedia/sender")
async def api_mm_sender(request: Request):
    """Senderliste aendern {panel?: Tafel-ID, op: add|del|move|edit|text, …}; ohne panel die gemeinsame Liste."""
    need(request, "user")
    d = await request.json()
    pid = int(d["panel"]) if d.get("panel") else None
    return await _mm(radio.edit, pid, d, request.state.user["name"])


@app.post("/api/multimedia/device/{pid}")
async def api_mm_device(pid: int, request: Request):
    """Geraet einstellen {on?, own?, set?: {vs, vm, off}, adopt?: true = seine Liste zur gemeinsamen machen}"""
    need(request, "admin")
    d = await request.json()
    who = request.state.user["name"]
    return await (_mm(radio.adopt, pid, who) if d.get("adopt") else _mm(radio.configure, pid, d, who))


@app.post("/api/multimedia/play")
async def api_mm_play(request: Request):
    """Ziel bedienen {id, u: Sender-Adresse} oder {id, a: play|pause|stop|next|prev|vol|mute, v?}"""
    need(request, "user")
    _musik_on()
    d = await request.json()
    tid, a = str(d.get("id") or ""), str(d.get("a") or "")
    if d.get("u"):
        return await _mm(musik.mm_play, tid, str(d["u"]))
    if a not in ("play", "pause", "stop", "next", "prev", "vol", "mute"):
        raise HTTPException(400, "Unbekannter Befehl")
    return await _mm(musik.act, {"id": "mm", "name": "Cloud", "control": 1, "kind": "", "cfg": ""}, a, d.get("v"), {}, tid)


# ======================= Wetterstation 7"-Display (wetter.py) =======================
@app.get("/wd/{tok}/wetter")
async def wd_wetter(tok: str, request: Request, h: str = "", timeout: int = 20):
    """Wetterstation (Long-Polling): aussen, innen, Wetterdienst. Antwortet sofort, wenn sich etwas geaendert hat."""
    p = _panel(tok, request)
    panel.SEEN[p["id"]] = time.time()
    end = time.time() + max(0, min(timeout, 30))
    while True:
        st = await asyncio.to_thread(wetter.state, p)
        hs = wetter.state_hash(st)
        if hs != h or time.time() >= end or await request.is_disconnected():
            return {**st, "h": hs}
        await asyncio.sleep(2)


@app.get("/api/wetter")
def api_wetter(request: Request):
    need(request, "admin")
    return wetter.view()


@app.post("/api/wetter/{pid}")
async def api_wetter_save(pid: int, request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        return await asyncio.to_thread(wetter.save, pid, d)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ======================= Musik-Fernbedienung (musik.py) =======================
def _musik_on():
    if not musik.ENABLED:
        raise HTTPException(404, "Musik-Fernbedienung ist abgeschaltet (MUSIK=0 in der .env)")


@app.get("/wd/{tok}/musik")
async def wd_musik(tok: str, request: Request, h: str = "", timeout: int = 20):
    """Musik-Fernbedienung (Long-Polling): Ziele, gewaehltes Ziel, was laeuft. Kommt sofort zurueck, wenn sich der
    Zustand (Hash h) geaendert hat, sonst nach timeout s."""
    _musik_on()
    p = _panel(tok, request)
    panel.SEEN[p["id"]] = time.time()
    end = time.time() + max(0, min(timeout, 30))
    while True:
        st = await asyncio.to_thread(musik.state, p)
        hs = musik.state_hash(st)
        if hs != h or time.time() >= end or await request.is_disconnected():
            return {**st, "h": hs, "ts": time.time()}
        await asyncio.sleep(0.4)


@app.post("/wd/{tok}/musik")
async def wd_musik_act(tok: str, request: Request):
    """Bedienung: {a: target|play|pause|toggle|stop|next|prev|vol|step|mute|power|input|fav|radio|album|artist|
    random|song|qpos, v, i?, shuffle?}"""
    _musik_on()
    p = _panel(tok, request)
    if not p["control"]:
        raise HTTPException(403, "Tafel nur zur Anzeige – in der Cloud „Schalten erlaubt“ einschalten")
    d = await request.json()
    try:
        await asyncio.to_thread(musik.act, p, str(d.get("a") or ""), d.get("v"), d)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))
    st = await asyncio.to_thread(musik.state, p)
    return {**st, "h": musik.state_hash(st), "ts": time.time()}


@app.api_route("/musik/hs/{name}", methods=["GET", "HEAD"])
async def musik_relay(name: str, request: Request):
    """Navidrome-Stream fuer HEOS durchreichen (Adresse ohne Abfrageteil, siehe musik.relay_url)."""
    from fastapi.responses import StreamingResponse
    url = musik.relay_target(name)
    if not url:
        raise HTTPException(404, "unbekannt")
    hdr = {"User-Agent": "RiffOS-Musik"}
    if request.headers.get("range"):
        hdr["Range"] = request.headers["range"]
    try:
        up = await asyncio.to_thread(lambda: urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=20))
    except urllib.error.HTTPError as e:
        raise HTTPException(e.code, "Navidrome")
    except Exception as e:
        raise HTTPException(502, str(e))
    out = {k: up.headers[k] for k in ("Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified")
           if up.headers.get(k)}
    out.setdefault("Accept-Ranges", "bytes")
    mt = up.headers.get("Content-Type") or "audio/mpeg"
    if request.method == "HEAD":
        up.close()
        return Response(status_code=up.status, headers=out, media_type=mt)

    async def gen():
        try:
            while True:
                b = await asyncio.to_thread(up.read, 65536)
                if not b:
                    break
                yield b
        finally:
            up.close()
    return StreamingResponse(gen(), status_code=up.status, headers=out, media_type=mt)


@app.get("/wd/{tok}/musik/list")
async def wd_musik_list(tok: str, request: Request, k: str = "lib", id: str = "", q: str = "", o: int = 0):
    """Listen: k = lib|fav|radio|artists|albums|artist|album|search|queue|inputs|targets"""
    _musik_on()
    p = _panel(tok, request)
    try:
        return await asyncio.to_thread(musik.listing, p, k, id, q, o)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))


@app.get("/wd/{tok}/musik/cover.jpg")
async def wd_musik_cover(tok: str, request: Request, k: str = "", s: int = 240):
    _musik_on()
    _panel(tok, request)
    try:
        img = await asyncio.to_thread(musik.cover, k, s)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"Cover: {e}")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.post("/wd/{tok}/musik/rep")
async def wd_musik_rep(tok: str, request: Request):
    """Tablet (tuer.html) meldet, was die App abspielt: {state, url, name, title, vol, bt, err}"""
    _musik_on()
    p = _panel(tok, request)
    return await asyncio.to_thread(musik.tab_report, p["id"], await request.json())


@app.get("/api/musik/tv/list")
async def api_musik_tv_list(request: Request, k: str = "lib", id: str = "", q: str = "", o: int = 0):
    """TV-App: Listen wie die Fernbedienung (lib|radio|artists|albums|artist|album|search)."""
    _musik_on()
    p = musik.tv_panel(request.client.host if request.client else "")
    try:
        return await asyncio.to_thread(musik.listing, p, k, id, q, o)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))


@app.get("/api/musik/tv/tracks")
async def api_musik_tv_tracks(request: Request, k: str = "album", id: str = ""):
    """TV-App: Titel mit Stream-Adresse (Original/FLAC) zum Abspielen auf dem Fernseher selbst."""
    _musik_on()
    p = musik.tv_panel(request.client.host if request.client else "")
    try:
        return await asyncio.to_thread(musik.tv_tracks, p, k, id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))


@app.get("/api/musik/tv/cover.jpg")
async def api_musik_tv_cover(k: str = "", s: int = 240):
    _musik_on()
    try:
        img = await asyncio.to_thread(musik.cover, k, s)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"Cover: {e}")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


# RiffBeat fuers Handy (riffbeat-app/): Fernbedienung fuer alle Ziele und eigener Player, zu Hause wie unterwegs
def _app_panel(request):
    return musik.tv_panel(request.client.host if request.client else "")


async def _app(fn, *a, **kw):
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e) or type(e).__name__)


@app.get("/api/musik/app/state")
async def api_musik_app_state(request: Request, t: str = "", h: str = "", timeout: int = 20):
    """Zustand des Ziels t (Long-Polling wie /wd/<tok>/musik)."""
    _musik_on()
    p = _app_panel(request)
    end = time.time() + max(0, min(timeout, 30))
    while True:
        st = await _app(musik.app_state, p, t)
        hs = musik.state_hash(st)
        if hs != h or time.time() >= end or await request.is_disconnected():
            return {**st, "h": hs, "ts": time.time()}
        await asyncio.sleep(0.4)


@app.post("/api/musik/app/act")
async def api_musik_app_act(request: Request):
    """Ziel bedienen: {t: Ziel, a, v, i?, shuffle?} – Befehle wie an der Fernbedienung (musik.act)."""
    need(request, "user")
    _musik_on()
    d = await request.json()
    p, t, a = _app_panel(request), str(d.get("t") or ""), str(d.get("a") or "")
    if a == "target":
        raise HTTPException(400, "Das Ziel wählt die App selbst")
    await _app(musik.act, p, a, d.get("v"), d, t)
    st = await _app(musik.app_state, p, t)
    return {**st, "h": musik.state_hash(st), "ts": time.time()}


@app.get("/api/musik/app/list")
async def api_musik_app_list(request: Request, k: str = "lib", id: str = "", q: str = "", o: int = 0, t: str = "",
                             n: int = 200):
    """Listen (n Eintraege je Seite); fav, queue und inputs gelten fuer das Ziel t."""
    _musik_on()
    return await _app(musik.listing, _app_panel(request), k, id, q, o, t, max(1, min(n, 500)))


@app.get("/api/musik/app/tracks")
async def api_musik_app_tracks(request: Request, k: str = "album", id: str = ""):
    """Titel zum Selbstabspielen: {items: [{id, t, a, al, d, c, x?, radio?, u?}], i, shuffle}"""
    _musik_on()
    return await _app(musik.app_tracks, _app_panel(request), k, id)


@app.get("/api/musik/app/stream/{sid}")
async def api_musik_app_stream(sid: str, request: Request, quality: str = "orig"):
    """Ton eines Titels: quality = orig | 320 | 192 | 128 (MP3), mit Range."""
    from fastapi.responses import StreamingResponse
    _musik_on()
    code, hdr, gen = await _app(musik.app_stream, sid, quality, request.headers.get("range", ""))
    if gen is None:
        return Response(status_code=code, headers=hdr)
    return StreamingResponse(gen, status_code=code, headers=hdr, media_type=hdr.pop("Content-Type"))


@app.get("/api/musik/app/cover.jpg")
async def api_musik_app_cover(k: str = "", s: int = 240):
    _musik_on()
    return Response(await _app(musik.cover, k, s), media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.get("/api/musik")
def api_musik(request: Request):
    need(request, "admin")
    return musik.view()


@app.post("/api/musik/config")
async def api_musik_cfg(request: Request):
    need(request, "admin")
    _musik_on()
    return await asyncio.to_thread(musik.save_cfg, await request.json())


@app.post("/api/musik/upnpscan")
async def api_musik_upnpscan(request: Request):
    """UPnP/DLNA-Player suchen (M-SEARCH an jede Adresse) in den Netzen {nets: ["192.168.3", ...]}"""
    need(request, "admin")
    _musik_on()
    d = await request.json()
    return await asyncio.to_thread(musik.upnp_scan, [str(x) for x in (d.get("nets") or [])][:4])


@app.post("/api/musik/castscan")
async def api_musik_castscan(request: Request):
    """Google-Cast-Geraete suchen (Port 8009) in den Netzen {nets: ["192.168.3", ...]}"""
    need(request, "admin")
    _musik_on()
    d = await request.json()
    return await asyncio.to_thread(musik.cast_scan, [str(x) for x in (d.get("nets") or [])][:4])


@app.post("/api/musik/atv")
async def api_musik_atv(request: Request):
    """Android-TV-Fernbedienung koppeln {ip, code?} (Hauptlautstaerke eines Google TV ueber dessen Tasten)"""
    need(request, "admin")
    _musik_on()
    d = await request.json()
    try:
        return await asyncio.to_thread(musik.atv_pair, str(d.get("ip") or ""), str(d.get("code") or "").strip() or None)
    except Exception as e:
        raise HTTPException(400, str(e) or type(e).__name__)


@app.post("/api/musik/test")
async def api_musik_test(request: Request):
    need(request, "admin")
    _musik_on()
    try:
        return await asyncio.to_thread(musik.test)
    except Exception as e:
        raise HTTPException(502, str(e))


@app.post("/wd/{tok}/say")
async def wd_say(tok: str, request: Request):
    """Station drinnen -> Aussenstelle: {text, to?}. Leerer Text loescht die Anzeige."""
    p = _panel(tok, request)
    if (p["kind"] or "") == "aussen":
        raise HTTPException(403, "Die Außenstelle schickt keine Nachrichten")
    d = await request.json()
    try:
        ids = panel.say(p, d.get("text"), int(d["to"]) if str(d.get("to") or "").isdigit() else None)
    except LookupError as e:
        raise HTTPException(404, str(e))
    if d.get("text"):
        q("INSERT INTO alerts(ts, dev, kind, text) VALUES(?,?,?,?)",
          (time.time(), "", "info", f"Außenstelle zeigt: „{str(d.get('text'))[:80]}“ (von „{p['name']}“)"))
    return {"ok": True, "to": ids}


@app.get("/wd/{tok}/call")
async def wd_call_poll(tok: str, request: Request, after: int = -1, timeout: int = 20):
    """Video-Gegensprechen (Long-Polling): Nachrichten an diese Sprechstelle. Wer hier fragt, gilt als erreichbar."""
    p = _panel(tok, request)
    msgs, seq = await intercom.wait(p["id"], after, timeout, request.is_disconnected)
    return {"seq": seq, "msgs": msgs, "me": p["id"], "peers": intercom.peers(p["id"])}


@app.post("/wd/{tok}/call")
async def wd_call_send(tok: str, request: Request):
    """Nachricht an eine andere Sprechstelle: {to, t: ring|accept|decline|busy|offer|answer|ice|hangup, call, d}"""
    p = _panel(tok, request)
    d = await request.json()
    try:
        to = int(d.get("to"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ziel fehlt")
    if to == p["id"]:
        raise HTTPException(400, "Das ist diese Sprechstelle")
    try:
        seq = intercom.send(p["id"], p["name"], to, d)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    if d.get("t") == "ring":
        to_name = (q("SELECT name FROM panels WHERE id=?", (to,), one=True) or {"name": "?"})["name"]
        q("INSERT INTO alerts(ts, dev, kind, text) VALUES(?,?,?,?)",
          (time.time(), "", "info", f"Sprechstelle „{p['name']}“ ruft „{to_name}“"))
    return {"ok": True, "seq": seq}


@app.get("/api/climates")
def climates():
    """Eigener Bereich Klimaanlagen: Zustand, Laufzeiten, Verbrauch, 24-h-Verlauf, 14 Tage."""
    out = []
    for r in q("SELECT * FROM devices WHERE comp LIKE 'climate:%' AND hidden=0 "
               "ORDER BY COALESCE(NULLIF(room,''),'~'), COALESCE(NULLIF(name,''), id)"):
        d = dev_row(r)
        w = winopen.get(r["id"])
        wo = None
        if w:
            wo = {**winopen.view(r["id"]), "sensors": len(w["cfg"]["sensors"]), "drop": w["cfg"]["drop"],
                  "modes": w["cfg"]["modes"]}
        v = climate.view(d, wo)
        v["rc"] = roomctl.view(r["id"])
        out.append(v)
    return out


@app.post("/api/climates/{dev}/sched")
async def climate_sched_save(dev: str, request: Request):
    need(request, "admin")
    r = get_dev(dev)
    if not (r["comp"] or "").startswith("climate:"):
        raise HTTPException(400, "Keine Klimaanlage")
    try:
        return {"id": climate.sched_save(dev, await request.json())}
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e) or "Zeit als HH:MM oder sunrise±Minuten / sunset±Minuten")


@app.delete("/api/climates/{dev}/sched/{sid}")
def climate_sched_delete(dev: str, sid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM climate_sched WHERE id=? AND dev=?", (sid, dev))
    return {"ok": True}


@app.post("/api/locks/{dev}/action")
async def lock_action(dev: str, request: Request):
    """Nuki: unlock | lock | unlatch | lockngo | lockngo_unlatch | full_lock"""
    need(request, "user")
    r = get_dev(dev)
    not_locked(r)
    if r["comp"] != "lock:0":
        raise HTTPException(400, "Kein Türschloss")
    a = (await request.json()).get("action")
    try:
        res = await asyncio.to_thread(nuki.command, dev, a)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return res


@app.get("/api/locks/openers")
def lock_openers():
    """Zuordnung Schloss -> Tueroeffner (Tuerfalle)."""
    return nuki.openers()


@app.post("/api/locks/{dev}/opener")
async def lock_opener(dev: str, request: Request):
    """„Oeffnen“ ueber einen Tueroeffner am Schaltausgang: {"dev": "<schalter>"} oder leer = Schloss selbst."""
    need(request, "admin")
    r = get_dev(dev)
    if r["comp"] != "lock:0":
        raise HTTPException(400, "Kein Türschloss")
    try:
        return nuki.set_opener(dev, str((await request.json()).get("dev") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/locks/{dev}/door")
def lock_door(dev: str):
    """Türkontakt eines Schlosses: Quelle, aktueller Zustand (null = unbekannt) und Auswahl."""
    r = get_dev(dev)
    if r["comp"] != "lock:0":
        raise HTTPException(400, "Kein Türschloss")
    import rolloauto
    return {**doorguard.view(dev), "contacts": [c for c in rolloauto.sources()["contacts"] if c["id"] != dev]}


@app.post("/api/locks/{dev}/door")
def lock_door_set(dev: str, request: Request, d: dict = Body(...)):
    """{"src": "" | "off" | "<gerät>" | "<gerät>|input:0", "open_on": true|false}"""
    need(request, "admin")
    r = get_dev(dev)
    if r["comp"] != "lock:0":
        raise HTTPException(400, "Kein Türschloss")
    try:
        return doorguard.save(dev, d)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/climate-zones")
def climate_zones(request: Request):
    need(request, "user")
    wds = [{"id": r["id"], "name": r["name"] or r["id"]}
           for r in q("SELECT id, name FROM devices WHERE app='WallDisplay' OR model LIKE 'SAWD%'")]
    zs = roomctl.zones()
    try:                                       # Tablets, die die Ebene stellen: Haussteuerung (Heizung-Seite) oder Kachel
        import panel as _pn
        for z in zs:
            z["tablets"] = []
            for p in _pn.all_panels():
                if p["kind"]:
                    continue
                haus = bool((p["cfg"] or {}).get("haus"))
                tile = any(str(t).split("|")[0] in [f"dev:{m}" for m in z["members"]] for t in p["tiles"])
                if haus or tile:
                    z["tablets"].append({"id": p["id"], "name": p["name"], "control": p["control"],
                                         "via": "Haussteuerung → Heizung" if haus else "Kachel"})
    except Exception as e:
        print("Ebene Tablets:", e, flush=True)
    return {"zones": zs, "walldisplays": wds}


@app.post("/api/climate-zones/{name}")
async def climate_zone_save(name: str, request: Request):
    """Ebene: gemeinsamer Wunsch (user) bzw. Wall-Display-Regler (admin)."""
    d = await request.json()
    need(request, "admin" if "wd" in d or "hold_h" in d else "user")
    try:
        z = await asyncio.to_thread(roomctl.zone_save, name, d)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Wall Display: {e}")
    return {"name": z["name"], "wish": z["wish"], "wd": z["wd"]}


@app.get("/api/raumtemp")
async def raumtemp_get(request: Request):
    """App RiffCloud: Temperatur je Raum und die Regler dazu (Ebenen, Raumheizer, Klima, Heizkoerperregler)."""
    lvl = {"viewer": 0, "user": 1, "admin": 2}.get(request.state.user["role"], 0)
    v = await asyncio.to_thread(lambda: raumtemp.view(devices()))
    return {**v, "control": lvl >= 1, "admin": lvl >= 2}


@app.post("/api/raumtemp")
async def raumtemp_set(request: Request):
    """{"id": Regler, "a": target|set|boost|rooms, "v": Wert}"""
    need(request, "user")
    d = await request.json()
    iid, a, v = str(d.get("id") or ""), d.get("a"), d.get("v")
    kind, _, ref = iid.partition(":")
    try:
        if a == "rooms":
            need(request, "admin")
            await asyncio.to_thread(raumtemp.save_rooms, iid, v, {x.get("room") for x in devices()})
        elif kind == "heater":
            await asyncio.to_thread(heizung.app_act, ref, a, v)
        elif kind == "zone" and a == "target":
            await asyncio.to_thread(roomctl.zone_wish, ref, v)
        elif kind == "dev" and a == "target" and get_dev(ref)["comp"] == "thermostat:0":
            await asyncio.to_thread(fritz.set_target, ref, float(v))
        else:                                    # Klimaanlage: die App nimmt /api/devices/<id>/climate
            raise HTTPException(400, "Unbekannte Aktion")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return {"ok": True}


@app.get("/api/climates/{dev}/rc")
def roomctl_get(dev: str, request: Request):
    need(request, "admin")
    get_dev(dev)
    r = roomctl.get(dev)
    sens = [x for x in shade.sensors() if x["unit"] == "°C"]
    return {"cfg": r["cfg"] if r else roomctl.DEFAULT, "state": roomctl.view(dev), "sensors": sens}


@app.post("/api/climates/{dev}/rc")
async def roomctl_save(dev: str, request: Request):
    """Raumregelung: Solltemperatur am Geraet nach externem Raumfuehler nachfuehren."""
    need(request, "admin")
    r = get_dev(dev)
    if not (r["comp"] or "").startswith("climate:"):
        raise HTTPException(400, "Keine Klimaanlage")
    try:
        return {"cfg": await asyncio.to_thread(roomctl.save, dev, await request.json())}
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/devices/{dev}/winopen")
def winopen_get(dev: str, request: Request):
    get_dev(dev)
    r = winopen.get(dev)
    return {"cfg": r["cfg"] if r else None, "default": winopen.DEFAULT, "state": winopen.view(dev)}


@app.post("/api/devices/{dev}/winopen")
async def winopen_save(dev: str, request: Request):
    """Fenster/Tuer offen: Klimaanlage pausieren (Kontakte und/oder Temperatursturz)."""
    need(request, "admin")
    get_dev(dev)
    try:
        return {"cfg": winopen.save(dev, await request.json())}
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.delete("/api/devices/{dev}/winopen")
def winopen_delete(dev: str, request: Request):
    need(request, "admin")
    winopen.delete(dev)
    return {"ok": True}


@app.post("/api/devices/{dev}/tuya-keys")
async def tuya_keys(dev: str, request: Request):
    """Tuya-BLE-Gateway: LocalKey + SecKey aller eingetragenen Fuehler per Tuya-App-Login holen und ans
    Gateway schreiben. Das Passwort wird nicht gespeichert und nicht protokolliert."""
    need(request, "admin")
    if not addon_tuya.AVAILABLE:
        raise HTTPException(404, "Add-on Tuya ist nicht installiert (TUYA=1 in der .env, Cloud neu bauen)")
    get_dev(dev)
    d = await request.json()
    if not d.get("username") or not d.get("password"):
        raise HTTPException(400, "Benutzername und Passwort fehlen")
    cfg = await rpc_async(dev, "TuyaBle.GetConfig")
    devs = [x for x in (cfg or {}).get("devices", []) if x.get("device_id")]
    if not devs:
        raise HTTPException(400, "Am Gateway ist kein Fuehler mit Device-ID eingetragen")
    try:
        keys = await addon_tuya.fetch(d.get("app") or "smart_life", d["username"], d["password"],
                                    d.get("country") or "49", [x["device_id"] for x in devs])
    except ValueError as e:
        raise HTTPException(400, str(e))
    res = []
    for x in devs:
        k = keys.get(x["device_id"], {})
        r = {"id": x["id"], "name": x.get("name") or x["device_id"]}
        if "sec_key" in k:
            c = {"local_key": k["local_key"], "sec_key": k["sec_key"]}
            if k.get("uuid"):
                c["uuid"] = k["uuid"]
            await rpc_async(dev, "TuyaBle.SetConfig", {"id": x["id"], "config": c})
            r["ok"] = True
        else:
            r["error"] = k.get("error") or "nicht gefunden"
        res.append(r)
    return {"devices": res}


@app.post("/api/devices/{dev}/meta")
async def dev_meta(dev: str, request: Request):
    """Name und Raum (der Name wird auch am Geraet gesetzt, wenn es erreichbar ist)."""
    need(request, "admin")
    get_dev(dev)
    d = await request.json()
    if "room" in d:
        q("UPDATE devices SET room=? WHERE id=?", (str(d["room"]).strip(), dev))
    if "combine" in d and "~" not in dev:
        q("UPDATE devices SET combine=? WHERE id=?", (1 if d["combine"] else 0, dev))
    if "ch_label" in d:
        q("UPDATE devices SET ch_label=? WHERE id=?", (str(d["ch_label"] or "").strip() or None, dev))
    if "locked" in d:
        q("UPDATE devices SET locked=? WHERE id=?", (1 if d["locked"] else 0, dev))
    if "push" in d:
        try:
            secs = max(0.0, min(60.0, float(d["push"] or 0)))
        except (TypeError, ValueError):
            raise HTTPException(400, "Taster-Dauer ungültig")
        q("UPDATE devices SET push=?, push_label=? WHERE id=?",
          (secs, str(d.get("push_label") or "").strip()[:20] or None, dev))
    if "meter" in d:
        m = str(d["meter"] or "").strip()
        if m and (m == dev or not q("SELECT id FROM devices WHERE id=?", (m,), one=True)):
            raise HTTPException(400, "Unbekannter Energiemesser")
        q("UPDATE devices SET meter=?, meter_hide=? WHERE id=?", (m or None, 1 if d.get("meter_hide", True) else 0, dev))
    if "name" in d:
        name = str(d["name"]).strip()
        q("UPDATE devices SET name=? WHERE id=?", (name, dev))
        try:
            if "~" in dev:                         # zweiter Kanal: Name des Schaltkanals am Geraet
                await asyncio.to_thread(BUS.rpc, dev, "Switch.SetConfig",
                                        {"id": int(dev.split("~")[1]), "config": {"name": name}}, 4)
            else:
                await asyncio.to_thread(BUS.rpc, dev, "Sys.SetConfig", {"config": {"device": {"name": name}}}, 4)
        except Exception:
            pass
    return {"ok": True}


@app.post("/api/devices/{dev}/name")
async def dev_rename(dev: str, request: Request):
    return await dev_meta(dev, request)


@app.get("/api/devices/{dev}/refs")
def dev_refs(dev: str, request: Request):
    """Wo steckt das Geraet noch drin (Regeln, Zeitplaene, Szenen, Favoriten, Matter …)? Fuer die Warnung vor dem
    Loeschen; geht auch fuer schon geloeschte Geraete (Reste)."""
    need(request, "admin")
    return {"dev": dev, "refs": devrefs.find(devrefs.ids_of(dev))}


@app.delete("/api/devices/{dev}")
def dev_delete(dev: str, request: Request, clean: int = 1):
    """Geraet entfernen – mit clean=1 (Standard) auch alle Bezuege: Zeitplaene/Regeln mit dem Geraet als Ziel bzw.
    Ausloeser, Aktionen in Regeln/Szenen, Beschattung, Rollo-Automatik, Wandtafeln, Favoriten, Matter, Klingeln …"""
    need(request, "admin")
    get_dev(dev)
    rows = devrefs.ids_of(dev)
    done = []
    if clean:
        done = devrefs.clean(rows)
    for d in rows:                               # mit zweitem Kanal (Shelly 2.5)
        for t in ("power", "energy", "energy_h", "appliances", "runs", "backups", "fridges", "fridge_cycles", "winopen", "climate_log", "climate_sched"):
            try:
                q(f"DELETE FROM {t} WHERE dev=?", (d,))
            except Exception:
                pass
        q("DELETE FROM devices WHERE id=?", (d,))
        q("UPDATE devices SET meter=NULL WHERE meter=?", (d,))
        history.forget(d)
    if "~" not in dev:
        BUS.forget(dev)                          # sonst legt der Broker es beim naechsten Neustart wieder an
    return {"ok": True, "cleaned": done}


@app.get("/api/orphans")
def orphans_get(request: Request):
    """Reste frueher geloeschter Geraete (Fuehlerwerte, Rollo-Automatik, Verweise in Regeln …)."""
    need(request, "admin")
    return {"orphans": devrefs.orphans()}


@app.post("/api/orphans/clean")
async def orphans_clean(request: Request):
    """{"devs": [...]}: Reste dieser (nicht mehr vorhandenen) Geraete ueberall entfernen."""
    need(request, "admin")
    d = await request.json()
    have = {r["id"] for r in q("SELECT id FROM devices")}
    devs = [str(x) for x in d.get("devs") or [] if str(x) and str(x) not in have]
    res = {}
    for x in devs:
        res[x] = await asyncio.to_thread(devrefs.clean, [x])
        history.forget(x)
    return {"cleaned": res, "orphans": await asyncio.to_thread(devrefs.orphans)}


# ======================= Anordnung (Reihenfolge der Raeume, Favoriten) =======================
# Gilt fuer den ganzen Haushalt: Weboberflaeche, App (zu Hause und ueber das Portal) teilen sie.
def layout():
    L = setting("ui_layout", {}) or {}
    return {"rooms": [str(x) for x in L.get("rooms") or []], "favs": [str(x) for x in L.get("favs") or []]}


def room_key(order):
    """Sortierschluessel: zuerst die gespeicherte Reihenfolge, neue Raeume alphabetisch dahinter, ohne Raum zuletzt."""
    pos = {r: i for i, r in enumerate(order)}
    return lambda r: (r == "", pos.get(r, len(pos)), r.lower())


@app.get("/api/layout")
def layout_get():
    return layout()


@app.post("/api/layout")
async def layout_save(request: Request):
    need(request, "user")
    d = await request.json()
    L = layout()

    def clean(v, n, pat=None):
        if not isinstance(v, list):
            raise HTTPException(400, "Liste erwartet")
        out = []
        for x in v[:n]:
            x = str(x).strip()[:120]
            if x and x not in out and (pat is None or x.split(":", 1)[0] in pat and ":" in x):
                out.append(x)
        return out
    if "rooms" in d:
        L["rooms"] = clean(d["rooms"], 200)
    if "favs" in d:
        L["favs"] = clean(d["favs"], 100, ("dev", "scene"))
    set_setting("ui_layout", L)
    return L


@app.get("/api/rooms")
def rooms():
    rs = [r["room"] for r in q("SELECT DISTINCT room FROM devices WHERE room!='' AND hidden=0")]
    return sorted(rs, key=room_key(layout()["rooms"]))


@app.post("/api/rooms/switch")
async def room_switch(request: Request):
    need(request, "user")
    d = await request.json()
    errs = await asyncio.to_thread(engine.do_switch, f"room:{d['room']}", "on" if d.get("on") else "off")
    return {"errors": errs}


# ======================= Leistung, Energie, Kosten =======================
@app.get("/api/devices/{dev}/power")
def dev_power(dev: str, hours: float = 24, start: float = 0, end: float = 0, points: int = 800):
    end = end or time.time()
    start = start or end - min(hours, KEEP_POWER_DAYS * 24) * 3600
    rows = q("SELECT ts, w, COALESCE(wmax, w) AS wmax FROM power WHERE dev=? AND ts>=? AND ts<=? ORDER BY ts",
             (dev, int(start), int(end)))
    if len(rows) <= points:
        return {"start": start, "end": end, "data": [[r["ts"], r["w"], r["wmax"]] for r in rows], "bucket_s": 60}
    step = (end - start) / points
    buckets = {}
    for r in rows:
        b = int((r["ts"] - start) // step)
        s = buckets.setdefault(b, [0.0, 0, 0.0])
        s[0] += r["w"]
        s[1] += 1
        s[2] = max(s[2], r["wmax"])
    data = [[int(start + (b + 0.5) * step), s[0] / s[1], s[2]] for b, s in sorted(buckets.items())]
    return {"start": start, "end": end, "data": data, "bucket_s": step}


@app.get("/api/energy")
def energy(dev: str = "", days: int = 31):
    start = (now_local() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    if dev:
        rows = q("SELECT day, wh FROM energy WHERE dev=? AND day>=? ORDER BY day", (dev, start))
    else:
        rows = q("SELECT day, SUM(wh) AS wh FROM energy WHERE day>=? GROUP BY day ORDER BY day", (start,))
    have = {r["day"]: r["wh"] for r in rows}
    out = []
    for i in range(days):
        d = (now_local() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        out.append([d, round(have.get(d, 0.0), 1)])
    return out


@app.get("/api/energy/period")
def energy_period(dev: str = "", kind: str = "month", date: str = ""):
    return energy_view.period(dev, kind, date)


@app.get("/api/energy/months")
def energy_months(dev: str = ""):
    p = price_eur_kwh()
    if dev:
        rows = q("SELECT substr(day,1,7) AS m, SUM(wh) AS wh FROM energy WHERE dev=? GROUP BY m ORDER BY m DESC LIMIT 24", (dev,))
    else:
        rows = q("SELECT substr(day,1,7) AS m, SUM(wh) AS wh FROM energy GROUP BY m ORDER BY m DESC LIMIT 24")
    return [[r["m"], round(r["wh"], 1), round(r["wh"] / 1000 * p, 2)] for r in rows]


@app.get("/api/energy/by_device")
def energy_by_device(days: int = 30):
    start = (now_local() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    p = price_eur_kwh()
    rows = q("""SELECT e.dev, COALESCE(NULLIF(d.name,''), e.dev) AS name, SUM(e.wh) AS wh FROM energy e
                LEFT JOIN devices d ON d.id=e.dev WHERE e.day>=? GROUP BY e.dev ORDER BY wh DESC""", (start,))
    return [{"dev": r["dev"], "name": r["name"], "wh": round(r["wh"], 1), "cost": round(r["wh"] / 1000 * p, 2)}
            for r in rows]


@app.get("/api/baseload")
def baseload(days: int = 7):
    """Grundlast je Geraet: 10-%-Quantil der Minutenwerte der letzten Tage."""
    since = int(time.time()) - days * 86400
    p = price_eur_kwh()
    out = []
    for d in q("SELECT id, name FROM devices WHERE hidden=0"):
        ws = [r["w"] for r in q("SELECT w FROM power WHERE dev=? AND ts>=? ORDER BY w", (d["id"], since))]
        if len(ws) < 60:
            continue
        base = ws[len(ws) // 10]
        if base < 0.3:
            continue
        kwh_y = base * 8.76
        out.append({"dev": d["id"], "name": d["name"] or d["id"], "w": round(base, 1), "kwh_year": round(kwh_y, 1),
                    "cost_year": round(kwh_y * p, 2), "hours": round(len(ws) / 60)})
    out.sort(key=lambda x: -x["w"])
    return {"devices": out, "total_w": round(sum(x["w"] for x in out), 1),
            "total_kwh_year": round(sum(x["kwh_year"] for x in out), 1),
            "total_cost_year": round(sum(x["cost_year"] for x in out), 2)}


def csv_response(name, header, rows):
    buf = io.StringIO()
    buf.write("﻿")                         # BOM: Excel erkennt UTF-8
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    for r in rows:
        w.writerow([str(x).replace(".", ",") if isinstance(x, float) else x for x in r])
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/export/energy.csv")
def export_energy(start: str = "", end: str = "", dev: str = ""):
    start = start or (now_local() - timedelta(days=30)).strftime("%Y-%m-%d")
    end = end or today()
    p = price_eur_kwh()
    sql = """SELECT e.day, e.dev, COALESCE(NULLIF(d.name,''), e.dev) AS name, d.room, e.wh FROM energy e
             LEFT JOIN devices d ON d.id=e.dev WHERE e.day>=? AND e.day<=?"""
    args = [start, end]
    if dev:
        sql += " AND e.dev=?"
        args.append(dev)
    rows = q(sql + " ORDER BY e.day, name", args)
    return csv_response(f"energie_{start}_{end}.csv", ["Tag", "Gerät", "Name", "Raum", "kWh", "Kosten €"],
                        [[r["day"], r["dev"], r["name"], r["room"] or "", round(r["wh"] / 1000, 3),
                          round(r["wh"] / 1000 * p, 2)] for r in rows])


@app.get("/api/export/power.csv")
def export_power(dev: str, hours: float = 24):
    since = int(time.time() - hours * 3600)
    rows = q("SELECT ts, w, wmax FROM power WHERE dev=? AND ts>=? ORDER BY ts", (dev, since))
    return csv_response(f"leistung_{dev}.csv", ["Zeit", "Leistung W", "Spitze W"],
                        [[datetime.fromtimestamp(r["ts"], TZ).strftime("%d.%m.%Y %H:%M"), float(r["w"]),
                          float(r["wmax"] if r["wmax"] is not None else r["w"])] for r in rows])


@app.get("/api/export/runs.csv")
def export_runs(dev: str = ""):
    sql = """SELECT r.*, COALESCE(NULLIF(d.name,''), r.dev) AS name FROM runs r LEFT JOIN devices d ON d.id=r.dev
             WHERE r.end IS NOT NULL"""
    args = []
    if dev:
        sql += " AND r.dev=?"
        args.append(dev)
    rows = q(sql + " ORDER BY r.start", args)
    lbl = {k: v["label"] for k, v in engine.TYPES.items()}
    return csv_response("laeufe.csv", ["Start", "Ende", "Dauer min", "Gerät", "Art", "kWh", "Kosten €", "Spitze W"],
                        [[datetime.fromtimestamp(r["start"], TZ).strftime("%d.%m.%Y %H:%M"),
                          datetime.fromtimestamp(r["end"], TZ).strftime("%d.%m.%Y %H:%M"),
                          round((r["end"] - r["start"]) / 60), r["name"], lbl.get(r["type"], r["type"]),
                          round((r["wh"] or 0) / 1000, 3), round(r["cost"] or 0, 2), float(r["peak_w"] or 0)]
                         for r in rows])


# ======================= Waesche & Co. =======================
@app.get("/api/appliances")
def appliances():
    return {"types": engine.TYPES,
            "items": [engine.appliance_view(a) for a in q("SELECT * FROM appliances ORDER BY type, dev")]}


@app.post("/api/appliances/{dev}")
async def appliance_save(dev: str, request: Request):
    need(request, "admin")
    get_dev(dev)
    try:
        engine.set_appliance(dev, await request.json())
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/appliances/{dev}")
def appliance_delete(dev: str, request: Request):
    need(request, "admin")
    q("DELETE FROM appliances WHERE dev=?", (dev,))
    return {"ok": True}


@app.post("/api/appliances/{dev}/ack")
def appliance_ack(dev: str, request: Request):
    need(request, "user")
    engine.ack_appliance(dev)
    return {"ok": True}


@app.get("/api/runs")
def runs(dev: str = "", limit: int = 50):
    sql = """SELECT r.*, COALESCE(NULLIF(d.name,''), r.dev) AS name FROM runs r LEFT JOIN devices d ON d.id=r.dev
             WHERE r.end IS NOT NULL"""
    args = []
    if dev:
        sql += " AND r.dev=?"
        args.append(dev)
    return [dict(r) for r in q(sql + " ORDER BY r.start DESC LIMIT ?", args + [limit])]


@app.delete("/api/runs/{rid}")
def run_delete(rid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM runs WHERE id=? AND end IS NOT NULL", (rid,))
    return {"ok": True}


# ======================= Kuehlgeraete =======================
@app.get("/api/fridges")
def fridges():
    return {"types": fridge.TYPES, "items": [fridge.view(f) for f in q("SELECT * FROM fridges ORDER BY label, dev")]}


@app.post("/api/fridges/{dev}")
async def fridge_save(dev: str, request: Request):
    need(request, "admin")
    get_dev(dev)
    try:
        fridge.save(dev, await request.json())
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/fridges/{dev}")
def fridge_delete(dev: str, request: Request):
    need(request, "admin")
    fridge.delete(dev)
    return {"ok": True}


# ======================= Zeitplaene + Regeln =======================
def _target_ok(t, scene=True):
    if not t or t.partition(":")[0] not in (("dev", "room", "omada", "scene") if scene else ("dev", "room", "omada")) \
            or not t.partition(":")[2]:
        raise HTTPException(400, "Ziel fehlt")


# ======================= Szenen =======================
@app.get("/api/scenes")
def scenes():
    out = []
    for r in q("SELECT * FROM scenes ORDER BY sort, name COLLATE NOCASE"):
        d = dict(r)
        d["actions"] = json.loads(r["actions"] or "[]")
        out.append(d)
    return out


@app.post("/api/scenes")
async def scene_save(request: Request):
    need(request, "admin")
    d = await request.json()
    name = str(d.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name fehlt")
    acts = []
    for a in d.get("actions") or []:
        _target_ok(a.get("target"), scene=False)
        m = str(a.get("mode") or "on")
        if not engine.act_ok(a["target"], m):
            raise HTTPException(400, "Aktion fehlt")
        acts.append({"target": a["target"], "mode": m})
    if not acts:
        raise HTTPException(400, "Mindestens eine Aktion")
    vals = (name, int(d.get("sort") or 0), json.dumps(acts))
    localrules.changed()
    if d.get("id"):
        q("UPDATE scenes SET name=?, sort=?, actions=? WHERE id=?", vals + (int(d["id"]),))
        return {"id": int(d["id"])}
    return {"id": qid("INSERT INTO scenes(name, sort, actions) VALUES(?,?,?)", vals)}


@app.delete("/api/scenes/{sid}")
def scene_delete(sid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM scenes WHERE id=?", (sid,))
    localrules.changed()
    return {"ok": True}


@app.post("/api/scenes/{sid}/run")
async def scene_run(sid: int, request: Request):
    need(request, "user")
    return {"errors": await asyncio.to_thread(engine.run_scene, sid)}


@app.get("/api/schedules")
def schedules():
    out = []
    for s in q("SELECT * FROM schedules ORDER BY time"):
        d = dict(s)
        d["target_label"] = engine.target_label(s["target"])
        d["cond"] = json.loads(s["cond"]) if "cond" in s.keys() and s["cond"] else None
        d["run"] = (s["run"] if "run" in s.keys() else None) or "auto"
        d["place"] = localrules.place(f"s{s['id']}")
        try:
            t = engine.sched_time(s["time"], now_local().date())
            d["today"] = t.strftime("%H:%M") if t else None
        except Exception:
            d["today"] = None
        out.append(d)
    return out


@app.get("/api/schedules/door_catchup")
def door_catchup_get():
    return doorcatch.view()


@app.post("/api/schedules/door_catchup")
async def door_catchup_set(request: Request):
    """Verpasste Tuer-Zeitplaene (Update/Neustart) nachholen: Zeitfenster in Minuten, 0 = aus."""
    need(request, "admin")
    try:
        return doorcatch.save(await request.json())
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/schedules")
async def schedule_save(request: Request):
    need(request, "admin")
    d = await request.json()
    _target_ok(d.get("target"))
    act = str(d.get("action") or "")
    if d["target"].startswith("scene:"):
        d["action"] = act = "run"
    if not engine.act_ok(d["target"], act, ("run",)):
        raise HTTPException(400, "Aktion fehlt")
    try:
        engine.sched_time(d.get("time"), now_local().date())
    except Exception:
        raise HTTPException(400, "Zeit als HH:MM oder sunrise±Minuten / sunset±Minuten")
    try:
        cond = anwesenheit.norm_cond(d.get("cond"))  # „Nur wenn …“ (Anwesenheit)
    except ValueError as e:
        raise HTTPException(400, str(e))
    vals = (d.get("name") or "", 1 if d.get("enabled", True) else 0, int(d.get("days", 127)), d["time"].strip(),
            d["target"], d["action"])
    if d.get("id"):
        sid = int(d["id"])
        q("UPDATE schedules SET name=?, enabled=?, days=?, time=?, target=?, action=?, last_run=NULL WHERE id=?",
          vals + (sid,))
    else:
        sid = qid("INSERT INTO schedules(name, enabled, days, time, target, action) VALUES(?,?,?,?,?,?)", vals)
    q("UPDATE schedules SET cond=?, run=? WHERE id=?", (json.dumps(cond) if cond else None,
                                                     "cloud" if d.get("run") == "cloud" else "auto", sid))
    localrules.changed()
    return {"ok": True}


@app.get("/api/schedules/devices")
async def schedules_devices(request: Request):
    """Zeitplaene, die direkt auf den Shellys liegen, und wie die Cloud sie uebernimmt."""
    need(request, "admin")
    return await asyncio.to_thread(devsched.scan)


@app.post("/api/schedules/devices/import")
async def schedules_devices_import(request: Request):
    """{"devs": [...], "delete_rest": bool}: sichern, als Cloud-Zeitplaene anlegen, auf den Geraeten loeschen."""
    need(request, "admin")
    d = await request.json()
    return {"devices": await asyncio.to_thread(devsched.import_devices, d.get("devs") or [], bool(d.get("delete_rest")))}


@app.get("/api/clocks")
async def clocks_get(request: Request):
    """Zeitserver (sntp.server) und Uhrzeit je Geraet."""
    need(request, "admin")
    return {"devices": await asyncio.to_thread(devsched.clocks), "suggest": dhcp.ntp_server()}


@app.post("/api/clocks")
async def clocks_set(request: Request):
    """{"server": "192.168.3.3", "devs": [...] (leer = alle)}: Geraete-Uhren auf diesen Zeitserver stellen."""
    need(request, "admin")
    d = await request.json()
    try:
        return {"devices": await asyncio.to_thread(devsched.set_clocks, d.get("server"), d.get("devs") or None)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/schedules/{sid}")
def schedule_delete(sid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM schedules WHERE id=?", (sid,))
    localrules.changed()
    return {"ok": True}


def hook_base(request):
    return (setting("public_url", "") or str(request.base_url)).rstrip("/")


@app.get("/api/rules")
def rules(request: Request):
    base = hook_base(request)
    out = []
    for r in q("SELECT * FROM rules ORDER BY id"):
        d = dict(r)
        d["trig"] = json.loads(r["trig"])
        d["action"] = json.loads(r["action"] or "[]")
        if d["trig"].get("type") == "webhook" and r["token"]:
            d["hook_url"] = f"{base}/hook/{r['token']}"
        d["place"] = localrules.place(f"r{r['id']}")
        out.append(d)
    return out


RULE_TYPES = ("power", "switch", "event", "online", "offline", "webhook", "finished", "started", "smoke",
              "presence", "value")


@app.post("/api/rules")
async def rule_save(request: Request):
    need(request, "admin")
    d = await request.json()
    trig, action = d.get("trig") or {}, d.get("action") or []
    if trig.get("type") not in RULE_TYPES:
        raise HTTPException(400, "Auslöser fehlt")
    if trig["type"] not in ("webhook", "smoke", "presence") and not trig.get("dev"):   # Rauchalarm: leer = jeder Melder
        raise HTTPException(400, "Gerät für den Auslöser fehlt")
    if trig["type"] == "smoke" and trig.get("state", "alarm") not in ("alarm", "clear", "test"):
        raise HTTPException(400, "Rauchalarm: Zustand alarm, clear oder test")
    try:                                        # Anwesenheit: Ausloeser „kommt/geht“ bzw. Bedingung „Nur wenn …“
        if trig["type"] == "presence":
            trig.pop("dev", None)
            trig.update(anwesenheit.norm_cond({"who": trig.get("who"), "state": trig.get("state")}, trigger=True))
        trig["presence"] = anwesenheit.norm_cond(trig.get("presence"))
        if not trig["presence"]:
            trig.pop("presence")
    except ValueError as e:
        raise HTTPException(400, str(e))
    if trig["type"] == "power":
        try:
            trig["w"] = float(str(trig.get("w")).replace(",", "."))
        except Exception:
            raise HTTPException(400, "Leistungsschwelle fehlt")
    if trig["type"] == "value":                  # Messwert eines Fuehlers (auch Funkfuehler/Wetterstation)
        if not re.fullmatch(r"[a-z]+:\d+", str(trig.get("comp") or "")):
            raise HTTPException(400, "Messwert: Fühler fehlt")
        try:
            trig["v"] = float(str(trig.get("v")).replace(",", "."))
            trig["hyst"] = abs(float(str(trig.get("hyst") or 0).replace(",", ".")))
        except Exception:
            raise HTTPException(400, "Messwert: Schwelle fehlt")
        trig["op"] = "<" if trig.get("op") == "<" else ">"
    if not action:
        raise HTTPException(400, "Mindestens eine Aktion")
    if trig.get("run") not in (None, "auto", "cloud"):
        raise HTTPException(400, "Ausführung: auto oder cloud")
    if trig.get("run") == "auto":
        trig.pop("run")
    for a in action:
        if a.get("type") == "switch":
            _target_ok(a.get("target"))
            if not engine.act_ok(a["target"], a.get("mode") or "on"):
                raise HTTPException(400, "Aktion fehlt")
    vals = (d.get("name") or "Regel", 1 if d.get("enabled", True) else 0, json.dumps(trig), json.dumps(action))
    if d.get("id"):
        r = q("SELECT token FROM rules WHERE id=?", (int(d["id"]),), one=True)
        tok = (r["token"] if r and r["token"] else engine.new_token()) if trig["type"] == "webhook" else None
        q("UPDATE rules SET name=?, enabled=?, trig=?, action=?, active=0, token=? WHERE id=?",
          vals + (tok, int(d["id"])))
    else:
        tok = engine.new_token() if trig["type"] == "webhook" else None
        qid("INSERT INTO rules(name, enabled, trig, action, token) VALUES(?,?,?,?,?)", vals + (tok,))
    localrules.changed()
    return {"ok": True}


@app.delete("/api/rules/{rid}")
def rule_delete(rid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM rules WHERE id=?", (rid,))
    localrules.changed()
    return {"ok": True}


@app.post("/api/rules/{rid}/run")
def rule_run(rid: int, request: Request):
    need(request, "admin")
    r = q("SELECT * FROM rules WHERE id=?", (rid,), one=True)
    if not r:
        raise HTTPException(404, "Regel nicht gefunden")
    if localrules.rule_local(rid):              # laeuft im Geraet: dort ausloesen (prueft den ganzen Weg)
        dev = (localrules.plan()["items"].get(f"r{rid}") or {}).get("devs", [""])[0]
        try:
            BUS.rpc(dev, "Rules.Run", {"id": rid})
            return {"ok": True, "where": "device", "dev": dev_name(dev)}
        except Exception as e:
            print(f"Regel {rid}: Test im Gerät fehlgeschlagen ({e}) – Cloud führt aus", flush=True)
    engine.fire({**dict(r), "enabled": 1, "trig": json.dumps({"type": "test"})}, "Test")
    return {"ok": True, "where": "cloud"}


# ======================= Regeln im Geraet (localrules) =======================
@app.get("/api/localrules")
def localrules_get(request: Request):
    """Ueberblick: an/aus, Schluessel, je RiffOS-Geraet Anzahl Regeln und Stand (aktuell/wird uebertragen/Fehler)."""
    need(request, "admin")
    return localrules.overview()


@app.post("/api/localrules")
async def localrules_set(request: Request):
    """{"enabled": bool} und/oder {"new_key": true} (neuer Schluessel fuer Geraet-zu-Geraet)."""
    need(request, "admin")
    d = await request.json()
    if "enabled" in d:
        await asyncio.to_thread(localrules.set_enabled, bool(d["enabled"]))
    if d.get("new_key"):
        await asyncio.to_thread(localrules.new_key)
    return await asyncio.to_thread(localrules.overview)


@app.post("/api/localrules/sync")
async def localrules_sync(request: Request):
    """{"dev": id} oder {} (alle): Regeln jetzt (neu) uebertragen."""
    need(request, "admin")
    d = await request.json()
    await asyncio.to_thread(localrules.build)
    if d.get("dev"):
        ok, msg = await asyncio.to_thread(localrules.sync, d["dev"], True)
        res = {d["dev"]: [ok, msg]}
    else:
        res = {k: list(v) for k, v in (await asyncio.to_thread(localrules.sync_all, True)).items()}
    return {"results": res, **(await asyncio.to_thread(localrules.overview))}


@app.get("/api/localrules/{dev}")
async def localrules_dev(dev: str, request: Request):
    """Rules.GetStatus des Geraets (Uhr, Sonnenzeiten, UDP-Zaehler, Regeln mit „zuletzt“)."""
    need(request, "admin")
    try:
        return await asyncio.to_thread(localrules.device_status, dev)
    except Exception as e:
        raise HTTPException(502, str(e))


@app.api_route("/hook/{token}", methods=["GET", "POST"])
def hook(token: str):
    """Ausloeser fuer Regeln vom Typ 'URL-Aufruf' (z. B. Aktion eines Tuer-/Fensterkontakts)."""
    r = engine.fire_webhook(token)
    if r is None:
        return PlainTextResponse("unbekannt", status_code=404)
    return PlainTextResponse("ok" if r else "ausserhalb des Zeitfensters")


# ======================= Meldungen =======================
@app.get("/api/alerts")
def alerts(limit: int = 200):
    rows = q("""SELECT a.*, COALESCE(NULLIF(d.name,''), a.dev) AS name FROM alerts a
                LEFT JOIN devices d ON d.id=a.dev ORDER BY a.id DESC LIMIT ?""", (limit,))
    return alert_rows(rows)


@app.get("/api/alerts/wait")
async def alerts_wait(after: int = 0, timeout: int = 25):
    """Long-Polling fuer die App: wartet, bis es Meldungen mit id > after gibt (hoechstens timeout s)."""
    end = time.time() + max(0, min(timeout, 55))
    while True:
        rows = q("""SELECT a.*, COALESCE(NULLIF(d.name,''), a.dev) AS name FROM alerts a
                    LEFT JOIN devices d ON d.id=a.dev WHERE a.id>? ORDER BY a.id LIMIT 50""", (after,))
        if rows or time.time() >= end:
            last = q("SELECT MAX(id) AS m FROM alerts", one=True)["m"] or 0
            return {"alerts": alert_rows(rows), "last": last}
        await asyncio.sleep(1)


@app.post("/api/alerts/ack")
async def alerts_ack(request: Request):
    need(request, "user")
    d = await request.json() if (await request.body()) else {}
    if d.get("id"):
        q("UPDATE alerts SET ack=1 WHERE id=?", (int(d["id"]),))
    else:
        q("UPDATE alerts SET ack=1 WHERE ack=0")
    return {"ok": True}


@app.delete("/api/alerts")
def alerts_clear(request: Request, id: int = 0):
    """Meldungen loeschen: eine (id) oder alle."""
    need(request, "user")
    if id:
        q("DELETE FROM alerts WHERE id=?", (id,))
    else:
        q("DELETE FROM alerts")
    return {"ok": True}


# ======================= Rollos =======================
@app.get("/api/covers")
def covers_get():
    """Rubrik Rollos: Beschattung, naechster Zeitplan und Fehler je Rollo (Zustand kommt aus /api/devices)."""
    return covers.view()


@app.post("/api/covers/move")
async def covers_move(request: Request):
    """Mehrere Rollos gleichzeitig: {"ids": [...], "action": "open"|"close"|"stop"|"pos", "pos": 0..100}."""
    need(request, "user")
    d = await request.json()
    try:
        return await asyncio.to_thread(covers.move_many, d.get("ids") or [], d.get("action"), d.get("pos"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/covers/{dev}/calibrate")
async def covers_calibrate(dev: str, request: Request):
    need(request, "admin")
    not_locked(get_dev(dev))
    try:
        return {"result": await asyncio.to_thread(covers.calibrate, dev)}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))


@app.post("/api/covers/settings")
async def covers_settings(request: Request):
    need(request, "admin")
    d = await request.json()
    if "in_devs" in d:
        set_setting("covers_in_devs", bool(d["in_devs"]))
    if "stagger_s" in d:                                  # Rollos versetzt fahren: Abstand in s (0 = gleichzeitig)
        try:
            set_setting("covers_stagger_s", max(0, min(coverq.MAX_S, int(float(d["stagger_s"])))))
        except (TypeError, ValueError):
            raise HTTPException(400, "Abstand in Sekunden (0–900)")
    if "stagger_manual" in d:
        set_setting("covers_stagger_manual", bool(d["stagger_manual"]))
    return covers.view()


# ======================= Automatik je Rollo =======================
def _ra_cover(dev):
    r = get_dev(dev)
    if not (r["comp"] or "").startswith("cover:"):
        raise HTTPException(400, "Kein Rollo")
    return r


@app.get("/api/rolloauto")
def rolloauto_all():
    """Automatik aller Rollos (Einstellungen + Zustand), Vorlagen, Grundwerte und Auswahllisten (Fuehler, Kontakte)."""
    return {"covers": rolloauto.view_all(), "default": rolloauto.DEFAULT, "templates": rolloauto.TEMPLATES,
            "sources": rolloauto.sources()}


@app.get("/api/rolloauto/{dev}")
def rolloauto_get(dev: str):
    _ra_cover(dev)
    r = q("SELECT enabled FROM rollo_auto WHERE dev=?", (dev,), one=True)
    return {"enabled": bool(r["enabled"]) if r else False, "cfg": rolloauto.get_cfg(dev),
            "view": rolloauto.view(dev), "existing": rolloauto.existing(dev), "default": rolloauto.DEFAULT,
            "templates": rolloauto.TEMPLATES, "sources": rolloauto.sources()}


@app.post("/api/rolloauto/{dev}")
async def rolloauto_save(dev: str, request: Request):
    """Einstellungen speichern: {"enabled": bool, "cfg": {open, close, shade, wind, frost, lock, manual}}."""
    need(request, "admin")
    _ra_cover(dev)
    d = await request.json()
    try:
        await asyncio.to_thread(rolloauto.save, dev, d.get("enabled", True), d.get("cfg") or {})
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return rolloauto_get(dev)


@app.delete("/api/rolloauto/{dev}")
def rolloauto_delete(dev: str, request: Request):
    need(request, "admin")
    rolloauto.delete(dev)
    return {"ok": True}


@app.post("/api/rolloauto/{dev}/on")
async def rolloauto_on(dev: str, request: Request):
    need(request, "user")
    d = await request.json() if (await request.body()) else {}
    try:
        rolloauto.set_enabled(dev, bool(d.get("on", True)))
    except ValueError as e:
        raise HTTPException(400, str(e))
    await asyncio.to_thread(rolloauto.step)
    return rolloauto.view(dev)


@app.post("/api/rolloauto/{dev}/pause")
async def rolloauto_pause(dev: str, request: Request):
    need(request, "user")
    d = await request.json() if (await request.body()) else {}
    try:
        rolloauto.pause_today(dev, bool(d.get("on", True)))
    except ValueError as e:
        raise HTTPException(400, str(e))
    await asyncio.to_thread(rolloauto.step)
    return rolloauto.view(dev)


@app.post("/api/rolloauto/{dev}/apply")
async def rolloauto_apply(dev: str, request: Request):
    """„Jetzt so fahren“: auf die Soll-Position der Automatik."""
    need(request, "user")
    not_locked(_ra_cover(dev))
    try:
        res = await asyncio.to_thread(rolloauto.apply_now, dev)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"result": res, "view": rolloauto.view(dev)}


@app.post("/api/rolloauto/{dev}/copy")
async def rolloauto_copy(dev: str, request: Request):
    """Einstellungen auf andere Rollos uebertragen: {"to": [ids], "parts": ["open", "close", "shade", …]}."""
    need(request, "admin")
    _ra_cover(dev)
    d = await request.json()
    try:
        done = await asyncio.to_thread(rolloauto.copy_to, dev, d.get("to") or [], d.get("parts"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"done": [dev_name(x) for x in done]}


@app.post("/api/rolloauto/{dev}/takeover")
async def rolloauto_takeover(dev: str, request: Request):
    """Vorhandene Zeitplaene/Regeln/Beschattungsregeln uebernehmen: {"items": [{"kind", "id"}]} – fuer alle
    betroffenen Rollos; die Quelle wird ausgeschaltet (nicht geloescht)."""
    need(request, "admin")
    _ra_cover(dev)
    d = await request.json()
    try:
        res = await asyncio.to_thread(rolloauto.takeover, d.get("items") or [])
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {**res, **rolloauto_get(dev)}


@app.post("/api/rolloauto-all")
async def rolloauto_all_on(request: Request):
    """Automatik aller eingerichteten Rollos an/aus: {"on": bool}."""
    need(request, "user")
    d = await request.json()
    for r in q("SELECT dev FROM rollo_auto"):
        rolloauto.set_enabled(r["dev"], bool(d.get("on", True)))
    await asyncio.to_thread(rolloauto.step)
    return covers.view()


# ======================= Beschattung =======================
@app.get("/api/shade")
def shade_get():
    return shade.overview()


@app.post("/api/shade")
async def shade_save(request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        rid = shade.save_rule(d)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"id": rid}


@app.delete("/api/shade/{rid}")
def shade_delete(rid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM shades WHERE id=?", (rid,))
    return {"ok": True}


@app.post("/api/shade/{rid}/pause")
async def shade_pause(rid: int, request: Request):
    need(request, "user")
    d = await request.json() if (await request.body()) else {}
    shade.pause_today(rid, d.get("on", True))
    await asyncio.to_thread(shade.step)
    return shade.overview()


@app.post("/api/shade/settings")
async def shade_settings(request: Request):
    need(request, "admin")
    d = await request.json()
    if "frost_c" in d:
        v = d["frost_c"]
        set_setting("frost_c", float(str(v).replace(",", ".")) if v not in (None, "") else None)
    if "weather_on" in d:
        set_setting("weather_on", bool(d["weather_on"]))
    await asyncio.to_thread(shade.fetch_weather)
    return shade.overview()


@app.post("/api/shade/check")
async def shade_check(request: Request):
    """Sofort pruefen (statt bis zur naechsten Minute zu warten)."""
    need(request, "user")
    await asyncio.to_thread(shade.fetch_weather)
    await asyncio.to_thread(shade.step)
    return shade.overview()


# ======================= Gen2+ (Original-Firmware) anbinden =======================
@app.post("/api/gen2/scan")
async def gen2_scan(request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        return await asyncio.to_thread(gen2.scan, d.get("net", ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/gen2/connect")
async def gen2_connect(request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        return await asyncio.to_thread(gen2.connect, str(d.get("ip", "")).strip(), d.get("password") or "",
                                       str(d.get("broker") or "").strip(), bool(d.get("force")),
                                       d.get("mqtt", True) is not False, bool(d.get("ws_out")),
                                       shellyws.out_url(request))
    except Exception as e:
        raise HTTPException(400, str(e))


# ======================= Einstellungen + Push =======================
@app.get("/api/settings")
def settings_get():
    p = core.push_cfg()
    return {"price_ct": setting("price_ct", 30.0), "push_kinds": setting("push_kinds", core.DEFAULT_PUSH),
            "push_all": core.PUSH_KINDS, "location": setting("location", {}) or {},
            "push": {"ntfy_url": p.get("ntfy_url", ""), "ntfy_token_set": bool(p.get("ntfy_token")),
                     "tg_chat": p.get("tg_chat", ""), "tg_token_set": bool(p.get("tg_token"))},
            "public_url": setting("public_url", ""), "nav_all": bool(setting("nav_all", False)),
            "portal": {"url": (setting("portal", {}) or {}).get("url", ""),
                       "token_set": bool((setting("portal", {}) or {}).get("token")), **portal.STATE}}


@app.post("/api/settings")
async def settings_set(request: Request):
    need(request, "admin")
    d = await request.json()
    try:
        if "price_ct" in d:
            set_setting("price_ct", max(0.0, float(str(d["price_ct"]).replace(",", "."))))
        if "location" in d:
            loc = d["location"] or {}
            f = lambda v: float(str(v).replace(",", ".")) if v not in (None, "") else None   # noqa: E731
            set_setting("location", {"lat": f(loc.get("lat")), "lon": f(loc.get("lon"))})
    except ValueError:
        raise HTTPException(400, "Zahl erwartet")
    if "push_kinds" in d:
        set_setting("push_kinds", [k for k in d["push_kinds"] if k in core.PUSH_KINDS])
    if "public_url" in d:
        set_setting("public_url", str(d["public_url"]).strip())
    if "nav_all" in d:
        set_setting("nav_all", bool(d["nav_all"]))
    if "portal" in d:
        p = dict(setting("portal", {}) or {})
        if d["portal"].get("clear"):                 # Trennen: Adresse und Schluessel loeschen
            p = {}
        if "url" in d["portal"]:
            p["url"] = str(d["portal"]["url"]).strip()
        if d["portal"].get("token") is not None:
            p["token"] = str(d["portal"]["token"]).strip()
        set_setting("portal", p)
        portal.STATE.update(ok=None, err="")
    if "push" in d:
        p = core.push_cfg()
        if d["push"].get("clear"):                   # Abmelden: ntfy und Telegram komplett loeschen
            for k in ("ntfy_url", "ntfy_token", "tg_token", "tg_chat"):
                p[k] = ""
        for k in ("ntfy_url", "tg_chat"):
            if k in d["push"]:
                p[k] = str(d["push"][k]).strip()
        for k in ("ntfy_token", "tg_token"):
            if d["push"].get(k) is not None:
                p[k] = str(d["push"][k]).strip()
        set_setting("push", p)
    return settings_get()


@app.post("/api/push/test")
async def push_test(request: Request):
    need(request, "admin")
    if core.NOTIFY:                              # neue Empfaenger-Verwaltung: Test an alle
        return await notify.notify_test(request)
    errs = await asyncio.to_thread(core.push_test)
    if errs:
        raise HTTPException(502, "; ".join(errs))
    return {"ok": True}


# ======================= Firmware =======================
@app.get("/api/firmware")
def firmware():
    latest = engine.FW["pagurus"]
    out = []
    for r in q("SELECT * FROM devices WHERE hidden=0 AND id NOT LIKE '%~%' ORDER BY COALESCE(NULLIF(name,''), id)"):
        d = dev_row(r, latest)
        row = {k: d.get(k) for k in ("id", "name", "model", "ver", "online", "hermit", "fw_new")}
        row["job"] = fwmirror.job(r["id"])
        out.append(row)
    return {"hermit_latest": latest, "checked": engine.FW["checked"], "devices": out, "mirror": fwmirror.base_url()}


@app.post("/api/firmware/check")
async def firmware_check(request: Request):
    need(request, "admin")
    await asyncio.to_thread(engine.fw_check, True)
    for r in q("SELECT * FROM devices WHERE online=1 AND hidden=0 AND id NOT LIKE '%~%'"):
        if is_pagurus(r) or r["comp"] == "sensor:0" or zigbee.is_zb(r["id"]):
            continue
        try:                                     # Shelly Gen2+: beim Geraet nachfragen
            res = await asyncio.to_thread(BUS.rpc, r["id"], "Shelly.CheckForUpdate", None, 10)
            engine.FW["gen2"][r["id"]] = ((res or {}).get("stable") or {}).get("version")
        except Exception:
            pass
    return firmware()


@app.post("/api/firmware/update")
async def firmware_update(request: Request):
    need(request, "admin")
    d = await request.json()
    base = fwmirror.base_url(request)
    res = {}
    for dev in d.get("devices") or []:
        r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)
        try:
            if base and r and is_pagurus(r):             # Pagurus OS: per HTTP ueber den Spiegel der Cloud (kein TLS)
                res[dev] = fwmirror.start(dev, base)
                continue
            await asyncio.to_thread(BUS.rpc, dev, "Shelly.Update", {"stage": "stable"}, 10)
            res[dev] = "gestartet"
        except Exception as e:
            res[dev] = f"Fehler: {e}"
    return {"result": res}


# ======================= Firmware-Spiegel (fuer die Geraete, ohne Anmeldung) =======================
@app.get("/fw/update.json")
def fw_manifest():
    try:
        return JSONResponse(fwmirror.manifest(), headers={"Cache-Control": "no-store"})
    except Exception as e:
        raise HTTPException(503, f"update.json nicht ladbar: {e}")


@app.get("/fw/bin/{name}")
def fw_file(name: str):
    try:
        p = fwmirror.file_path(name)
    except FileNotFoundError:
        raise HTTPException(404, "Unbekannte Datei")
    except Exception as e:
        raise HTTPException(503, str(e))
    return FileResponse(p, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


# ======================= Sicherungen =======================
@app.get("/api/backups")
def backups():
    rows = q("""SELECT b.id, b.dev, b.ts, b.model, b.ver, length(b.data) AS size,
                COALESCE(NULLIF(d.name,''), b.dev) AS name FROM backups b LEFT JOIN devices d ON d.id=b.dev
                ORDER BY b.ts DESC LIMIT 300""")
    return [dict(r) for r in rows]


@app.post("/api/backups")
async def backup_now(request: Request):
    need(request, "admin")
    d = await request.json() if (await request.body()) else {}
    devs = [d["dev"]] if d.get("dev") else [r["id"] for r in q("SELECT id FROM devices WHERE online=1 AND hidden=0 AND id NOT LIKE '%~%' AND COALESCE(comp,'')!='sensor:0' AND COALESCE(comp,'') NOT LIKE 'smoke:%' AND id NOT LIKE 'fritz-%' AND id NOT LIKE 'elevate-%' AND id NOT LIKE 'victron-%' AND id NOT LIKE 'wiz-%' AND id NOT LIKE 'denon-%' AND id NOT LIKE 'zb-%'")]
    res = {}
    for dev in devs:
        try:
            res[dev] = await asyncio.to_thread(engine.backup_device, dev)
        except Exception as e:
            res[dev] = f"Fehler: {e}"
    return {"result": res}


@app.get("/api/backups/{bid}")
def backup_get(bid: int):
    b = q("SELECT * FROM backups WHERE id=?", (bid,), one=True)
    if not b:
        raise HTTPException(404, "Sicherung nicht gefunden")
    return Response(b["data"], media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="sicherung_{b["dev"]}_{int(b["ts"])}.json"'})


@app.post("/api/backups/{bid}/restore")
async def backup_restore(bid: int, request: Request):
    need(request, "admin")
    d = await request.json()
    dev = d.get("dev")
    get_dev(dev)
    try:
        log = await asyncio.to_thread(engine.restore_backup, bid, dev, bool(d.get("hooks", True)))
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"log": log}


@app.delete("/api/backups/{bid}")
def backup_delete(bid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM backups WHERE id=?", (bid,))
    return {"ok": True}


# ======================= Update der Cloud =======================
# Die App prueft version.json auf dem Update-Server (updsrc.py, Reserve GitHub). Installiert wird vom Container "updater": die App legt
# data/update.request ab, der Updater holt den neuen Stand (git pull bzw. Archiv) und baut neu.
UPD = {"available": None, "last_check": 0, "error": ""}


def upd_check():
    try:
        if UPDATE_URL:
            with urllib.request.urlopen(UPDATE_URL + f"?t={int(time.time())}", timeout=15) as r:
                v = json.loads(r.read())["version"]
        else:
            v = json.loads(updsrc.fetch("cloud/app/version.json", 15, json.loads))["version"]
        UPD["available"] = v if engine.ver_tuple(v) > engine.ver_tuple(VERSION) else None
        UPD["error"] = ""
    except Exception as e:
        UPD["error"] = f"Prüfung fehlgeschlagen: {e}"
    UPD["last_check"] = time.time()
    return UPD["available"]


def updater_present():
    try:
        return time.time() - float((DATA / "updater.alive").read_text()) < 120
    except Exception:
        return False


def upd_request():
    if not updater_present():
        raise RuntimeError("Updater-Container läuft nicht (siehe cloud/README.md)")
    (DATA / "update.request").write_text(UPD["available"] or "manual")
    alert("cloud", "update", f"Cloud-Update auf {UPD['available'] or 'aktuellen Stand'} gestartet", push=False)


def updater_loop():
    time.sleep(60)
    last_day = None
    while True:
        try:
            mode, hour = setting("upd_mode", "install"), int(setting("upd_hour", 4))
            now = now_local()
            if mode != "off" and (time.time() - UPD["last_check"] > 6 * 3600 or
                                  (now.hour == hour and last_day != now.date())):
                if upd_check() and mode == "install" and now.hour == hour and last_day != now.date() \
                        and updater_present() and not (DATA / "update.request").exists():
                    upd_request()
                if now.hour == hour:
                    last_day = now.date()
        except Exception as e:
            print("Update:", e, flush=True)
        time.sleep(300)


@app.get("/api/update")
def update_info():
    def rd(n):
        try:
            return (DATA / n).read_text()[-3000:]
        except Exception:
            return ""
    return {"current": VERSION, "available": UPD["available"], "last_check": UPD["last_check"],
            "error": UPD["error"], "mode": setting("upd_mode", "install"), "hour": int(setting("upd_hour", 4)),
            "updater": updater_present(), "running": (DATA / "update.request").exists(), "log": rd("update.log"),
            "watchdog": rd("watchdog.log")}


@app.post("/api/update/check")
def update_check(request: Request):
    need(request, "admin")
    upd_check()
    return update_info()


@app.post("/api/update/install")
def update_install(request: Request):
    need(request, "admin")
    try:
        upd_request()
    except Exception as e:
        raise HTTPException(409, str(e))
    return update_info()


@app.post("/api/update/config")
async def update_config(request: Request):
    need(request, "admin")
    d = await request.json()
    if d.get("mode") in ("off", "check", "install"):
        set_setting("upd_mode", d["mode"])
    if "hour" in d and 0 <= int(d["hour"]) <= 23:
        set_setting("upd_hour", int(d["hour"]))
    return update_info()


def _has(sql):
    try:
        return bool(q(sql))
    except Exception:
        return True                     # im Zweifel anzeigen


def used_areas():
    """Welche Bereiche der Oberflaeche etwas zu zeigen haben – leere Reiter blendet die Seite aus."""
    h = heizung.cfg()
    hz = any((h.get(k) or {}).get("on") and heizung.ip_of(h[k]) for k in ("ww", "zirk"))
    return {"km": bool(cameras.cams() or cameras.bells()),
            "wa": _has("SELECT 1 FROM appliances LIMIT 1"),
            "kg": _has("SELECT 1 FROM fridges LIMIT 1"),
            "kl": _has("SELECT 1 FROM devices WHERE comp LIKE 'climate:%' AND hidden=0 LIMIT 1")
                  or any(r.get("on") for r in h["rooms"]),
            "hz": hz,
            "rl": _has("SELECT 1 FROM devices WHERE comp LIKE 'cover:%' AND hidden=0 LIMIT 1"),
            "sh": _has("SELECT 1 FROM devices WHERE comp LIKE 'cover:%' AND hidden=0 LIMIT 1")
                  or _has("SELECT 1 FROM shades LIMIT 1"),
            "vl": history.has_data(),
            "an": anwesenheit.ENABLED,
            "mm": musik.ENABLED or riffstream.ENABLED or _has("SELECT 1 FROM panels WHERE cfg LIKE '%\"radio\": true%' LIMIT 1")}


@app.get("/api/info")
def info(request: Request):
    return {"version": VERSION, "mqtt": BUS.connected, "auth": users_exist(), "update": UPD["available"],
            "broker": os.environ.get("PUBLIC_BROKER", ""), "user": request.state.user,
            "price_ct": setting("price_ct", 30.0),
            "addons": {"tuya": addon_tuya.AVAILABLE, "wiz": wiz.ENABLED, "denon": denon.ENABLED, "musik": musik.ENABLED, "meshcore": meshcore.ENABLED, "omada": omada.ENABLED, "tvgruss": tvgruss.ENABLED, "riffsdr": riffsdr.ENABLED, "riffstream": riffstream.ENABLED, "riffcloud": riffcloud.ENABLED, "dhcp": dhcp.ENABLED, "dnsfilter": dnsfilter.ENABLED, "drucker": drucker.ENABLED, "telefon": telefon.ENABLED, "wg": wireguard.ENABLED, "upnp": upnp.ENABLED,
                       "history": history.ENABLED, "voice": voice.ENABLED,
                       "anwesenheit": anwesenheit.ENABLED, "zigbee": zigbee.ENABLED,
                       "rtl433": rtl433.ENABLED},
            "plugins": plugins.flags(),
            "used": used_areas(), "nav_all": bool(setting("nav_all", False)),
            "covers_in_devs": bool(setting("covers_in_devs", True))}


@app.get("/api/info/public")
def info_public():
    return {"version": VERSION, "auth": users_exist(), "riffcloud": riffcloud.ENABLED}
