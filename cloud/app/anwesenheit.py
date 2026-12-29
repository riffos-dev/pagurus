# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Anwesenheit: wer ist zuhause? Personen mit ihren Geraeten, Gaeste-Modus, Regeln „kommt / geht / alle weg“.

Quellen je Person (beliebig kombinierbar):
- WLAN-Handy (MAC und/oder IP):
  * Omada-Controller (Open API, Client-Modus): steht die MAC in der Liste der verbundenen Clients, ist das Handy da.
    Zuverlaessigste Quelle – schlafende Handys bleiben im WLAN angemeldet.
  * Netz-Probe: ICMP-Ping (Ping-Socket oder roh, im Docker-Container beides ueblich) und TCP-Anklopfen (offener Port,
    z. B. iPhone 62078). Die IP kommt aus dem Eintrag, aus den Leases des DHCP-Add-ons oder aus der Omada-Liste.
    Vorher ein UDP-Paket an 5353 (mDNS) – weckt schlafende iPhones.
- Bluetooth ueber Shelly Gen2+/Gen3/Gen4 (Script „pagurus-anwesenheit“, wie beim Victron-Empfaenger): Geraete mit
  fester Adresse (Schluesselanhaenger, manche Uhren) oder iBeacon (UUID, optional Major/Minor; z. B. Android-App als
  Sender) oder am gesendeten Namen: Schluesselfinder fuer Google „Mein Geraet finden“ wechseln ihre Adresse etwa
  alle 17 min, der Name (z. B. „FnR 6ATAG72R“) bleibt. Er steckt in der Scan-Antwort, daher sucht das Script aktiv.
  Handys selbst wechseln ihre Bluetooth-Adresse alle paar Minuten und sind so nicht erkennbar.
- Gesicht (Erkennung, vision.py): Person an der Kamera erkannt = kommt nach Hause.
- URL je Person (…/hook/anwesenheit/<schluessel>/home bzw. /away), z. B. aus iOS-Kurzbefehlen, Tasker, OwnTracks
  (HTTP-Modus, Ereignis „transition“ enter/leave).
- Von Hand in der Oberflaeche (Zuhause / Weg / Automatisch).

Auswertung: Eine Person ist zuhause, wenn eines ihrer WLAN-/Bluetooth-Geraete in den letzten „Weg nach“ Minuten
gesehen wurde. Ein Gegenstand (item, z. B. Schluesselbund) wird genauso verfolgt, zaehlt aber nicht als Bewohner oder
Gast und haelt das Haus nicht belegt. Meldungen (Hand, URL, Gesicht) gelten, bis sich das gemessene Bild aendert – das Neuere gewinnt.
Haus: „jemand zuhause“ (Bewohner, Gaeste oder Gaeste-Modus), „alle weg“, „alle Bewohner zuhause“, „Gaeste da“.

Regeln: Ausloeser „Anwesenheit“ (trig {type: presence, who, state}) feuert, wenn die Bedingung wahr wird; jede
Regel und jeder Zeitplan kann zusaetzlich „Nur wenn …“ haben (trig.presence bzw. schedules.cond = {who, state}).
who: Personen-ID | anyone | all | guest, state: home | away.
MQTT: pagurus-cloud/anwesenheit/<person-id> und …/haus (retain), Push-Art „presence“ (Standard aus).
Abschaltbar: ANWESENHEIT=0 in der .env (Standard an, keine zusaetzlichen Pakete).

Haus-Abwesenheit (who "house", ab Cloud 1.99.0): Das Haus gilt als leer, wenn
  - kein Praesenz-/Bewegungsmelder aus der Liste in den letzten „ruhig“ Minuten etwas gemeldet hat,
  - kein „Belegt solange an“-Geraet (z. B. TV/Receiver, optional ab x W) laeuft,
  - seit „ruhig“ Minuten nichts von Hand betaetigt wurde (Taster, Lichtschalter am Geraet, Alexa – nicht Cloud,
    Regeln, Zeitplaene, Timer),
  und dazu entweder alle Handys weg sind oder tagsueber (Zeitfenster) seit „Betaetigung“ Minuten (Standard 120)
  nichts von Hand betaetigt wurde. Ohne eingerichtete Haus-Abwesenheit ist „Haus leer“ = „alle weg“.
"""
import concurrent.futures
import errno
import json
import os
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

import core
from core import q, set_setting, setting

ENABLED = os.environ.get("ANWESENHEIT", "1").strip().lower() not in ("0", "false", "no", "off", "aus")
router = APIRouter()
BUS = None
core.PUSH_KINDS.setdefault("presence", "Anwesenheit (kommt/geht, Gäste)")

SCRIPT_NAME = "pagurus-anwesenheit"
SCRIPT_VER = "1.1"
MQTT_BASE = "pagurus-cloud/anwesenheit"
EVAL_S = 5                  # s zwischen zwei Auswertungen
PING_S = 20                 # s zwischen zwei Netz-Proben je Handy
BLE_MIN_MS = 10000          # Script: ein Geraet hoechstens alle 10 s melden
SCAN_MAX_S = 300
NEAR_S = 30                 # s: so lange gilt der Empfaenger mit dem staerksten Signal als Standort
TCP_PORTS = (62078, 8009, 7000, 80, 443, 5555)
LOG_KEEP_DAYS = 180
WHO_FIXED = ("anyone", "all", "guest", "house")
HAUS_DEF = {"on": False, "sensors": [], "quiet_min": 15, "act": True, "act_min": 120, "day_from": "07:00",
            "day_to": "22:00", "busy": []}
AUTO_SRC = {"init", "timer", "schedule", "sched", "rule", "rules", "loopback", "overpower", "overtemp", "overvoltage",
            "undervoltage", "temperature", "reset", "auto", "shc", "cloud", "ws_in", "mqtt"}
BUTTON_EVENTS = {"single_push", "double_push", "triple_push", "long_push", "long_double_push", "btn_down",
                 "toggle_on", "toggle_off", "single", "double", "triple", "hold", "long", "press"}
CMD_S = 30                  # s nach einem Schaltbefehl der Cloud zaehlt die Aenderung nicht als „von Hand“
DEF = {"persons": [], "away_min": 10, "haus": HAUS_DEF,
       "omada": {"url": "", "cid": "", "client_id": "", "secret": "", "site": "", "verify": False, "poll": 30},
       "ble": {"gateways": [], "rssi": -100}}

_lock = threading.RLock()
SEEN = {}                   # (person-id, geraete-schluessel) -> {"ts", "src", "rssi", "ip"}
SCAN = {}                   # BLE-Suche: adresse -> {"ts", "rssi", "name", "via", "beacon", "major", "minor"}
STATE = {"omada": {"ok": None, "err": "", "ts": 0, "clients": [], "api": None},
         "icmp": None, "scan_until": 0}
_OM = {"tok": "", "exp": 0, "cid": ""}
CMD = {}                    # Geraet -> Zeit des letzten Schaltbefehls aus der Cloud (Regel, Zeitplan, App, Automatik)
ACT = {"ts": 0, "via": ""}  # letzte Betaetigung von Hand
_started = time.time()
_wake = threading.Event()


def _off():
    if not ENABLED:
        raise HTTPException(404, "Anwesenheit ist abgeschaltet (ANWESENHEIT=1 in der .env)")


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


# ======================= Datenbank =======================
def init_db():
    with core._lock:
        core.DB.execute("""CREATE TABLE IF NOT EXISTS presence_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL,
                           who TEXT, name TEXT, state TEXT, via TEXT)""")
        core.DB.execute("CREATE INDEX IF NOT EXISTS presence_log_ts ON presence_log(ts)")
        core._add_col("schedules", "cond", "TEXT")          # Zeitplan „Nur wenn …“ (Anwesenheit)
        core.DB.commit()


def _log(who, name, state, via):
    q("INSERT INTO presence_log(ts, who, name, state, via) VALUES(?,?,?,?,?)", (time.time(), who, name, state, via))


# ======================= Konfiguration =======================
def cfg():
    c = setting("anwesenheit") or {}
    out = {**DEF, **{k: v for k, v in c.items() if k in DEF}}
    out["omada"] = {**DEF["omada"], **(c.get("omada") or {})}
    out["ble"] = {**DEF["ble"], **(c.get("ble") or {})}
    out["haus"] = {**HAUS_DEF, **(c.get("haus") or {})}
    out["persons"] = [p for p in (c.get("persons") or []) if isinstance(p, dict) and p.get("id")]
    for p in out["persons"]:
        p.setdefault("devices", [])
        p.setdefault("guest", False)
        p.setdefault("item", False)
    return out


def _save(c):
    set_setting("anwesenheit", c)
    _wake.set()


def norm_mac(m):
    m = re.sub(r"[^0-9a-f]", "", str(m or "").lower())
    return m if len(m) == 12 else ""


def mac_fmt(m):
    return ":".join(m[i:i + 2] for i in range(0, 12, 2)) if m else ""


def norm_uuid(u):
    u = re.sub(r"[^0-9a-f]", "", str(u or "").lower())
    return u if len(u) == 32 else ""


def norm_bname(n):
    """Gesendeter Bluetooth-Name; nur druckbares ASCII (Shelly liefert Rohbytes). "" = kein Name angegeben."""
    n = str(n or "").strip()
    if not n:
        return ""
    if len(n) > 29 or not re.fullmatch(r"[ -~]+", n):
        raise ValueError("Bluetooth-Name: höchstens 29 Zeichen, ohne Umlaute und Sonderzeichen")
    if re.fullmatch(r"[0-9A-Fa-f]{1,2}([:\-][0-9A-Fa-f]{0,2})+", n):
        raise ValueError(f"Bluetooth-Adresse unvollständig: {n}")
    return n


def dkey(d):
    k = d.get("kind")
    if k == "wlan":
        return "wlan:" + (d.get("mac") or d.get("ip") or "")
    if k == "ble":
        if d.get("beacon"):
            return f"ibc:{d['beacon']}:{d.get('major', '')}:{d.get('minor', '')}"
        if d.get("bname"):
            return "bname:" + d["bname"]
        return "ble:" + (d.get("addr") or "")
    if k == "face":
        return "face:" + (d.get("slug") or "")
    return "?"


def _clean_dev(d):
    k = d.get("kind")
    lab = str(d.get("label") or "").strip()[:40]
    if k == "wlan":
        mac, ip = norm_mac(d.get("mac")), str(d.get("ip") or "").strip()[:64]
        if not mac and not ip:
            raise ValueError("WLAN-Gerät braucht MAC-Adresse oder IP/Name")
        if ip and not re.fullmatch(r"[A-Za-z0-9.\-:]+", ip):
            raise ValueError(f"IP/Name ungültig: {ip}")
        return {"kind": "wlan", "mac": mac, "ip": ip, "label": lab or "Handy"}
    if k == "ble":
        u = norm_uuid(d.get("beacon"))
        if u:
            out = {"kind": "ble", "beacon": u, "label": lab or "iBeacon"}
            for f in ("major", "minor"):
                v = str(d.get(f) if d.get(f) is not None else "").strip()
                if v:
                    if not v.isdigit() or int(v) > 65535:
                        raise ValueError(f"iBeacon {f} muss 0–65535 sein")
                    out[f] = int(v)
        else:
            a = norm_mac(d.get("addr"))
            n = "" if a else norm_bname(d.get("bname"))
            if n:
                out = {"kind": "ble", "bname": n, "label": lab or "Bluetooth"}
            elif a:
                out = {"kind": "ble", "addr": mac_fmt(a), "label": lab or "Bluetooth"}
            else:
                raise ValueError("Bluetooth: Adresse (aa:bb:cc:dd:ee:ff), Name oder iBeacon-UUID (32 Hex-Zeichen) fehlt")
        if str(d.get("rssi") or "").strip():
            out["rssi"] = max(-120, min(0, int(float(d["rssi"]))))
        return out
    if k == "face":
        s = re.sub(r"[^a-z0-9_\-]", "", str(d.get("slug") or "").lower())
        if not s:
            raise ValueError("Gesicht: Person aus der Erkennung wählen")
        return {"kind": "face", "slug": s, "label": lab or s}
    raise ValueError("Unbekannte Geräteart")


# ======================= Zustand =======================
def _state():
    st = setting("anwesenheit_state") or {}
    st.setdefault("p", {})
    st.setdefault("guest", {"on": False, "since": 0, "until": 0})
    return st


def _away_s(c, p):
    try:
        m = float(p.get("away_min") or c.get("away_min") or 10)
    except (TypeError, ValueError):
        m = 10
    return max(1.0, min(720.0, m)) * 60


def seen(pid, key, src, rssi=None, ip=None, gw=None):
    now = time.time()
    with _lock:
        s = SEEN.get((pid, key)) or {}
        if gw and s.get("gw") not in (None, gw) and now - s.get("near_ts", 0) <= NEAR_S and \
                (s.get("rssi") if s.get("rssi") is not None else -200) >= (rssi if rssi is not None else -200):
            s["ts"] = now                        # ein anderer Empfaenger hoert es staerker: Standort bleibt
            return
        SEEN[(pid, key)] = {"ts": now, "src": src, "rssi": rssi, "ip": ip, "gw": gw, "near_ts": now}


def report(pid, state, src):
    """Meldung von Hand, per URL oder Gesicht: gilt, bis sich das gemessene Bild aendert. state home|away|auto."""
    with _lock:
        st = _state()
        ps = st["p"].setdefault(pid, {})
        if state == "auto":
            ps.pop("rep", None)
        else:
            ps["rep"] = {"state": "home" if state == "home" else "away", "ts": time.time(), "src": src}
        set_setting("anwesenheit_state", st)
    evaluate()


def snapshot(c=None, st=None):
    c = c or cfg()
    st = st or _state()
    g = st["guest"]
    return {"p": {p["id"]: bool((st["p"].get(p["id"]) or {}).get("home")) for p in c["persons"]},
            "since": {p["id"]: float((st["p"].get(p["id"]) or {}).get("since") or 0) for p in c["persons"]},
            "members": [p["id"] for p in c["persons"] if not p.get("guest") and not p.get("item")],
            "guests": [p["id"] for p in c["persons"] if p.get("guest") and not p.get("item")],
            "gm": bool(g.get("on")),
            "house": _house_home(c, st)}


def _persons_home(c, st):
    """Jemand zuhause (Bewohner oder Gast, ohne Gegenstaende) oder Gaeste-Modus an."""
    return any((st["p"].get(p["id"]) or {}).get("home") for p in c["persons"] if not p.get("item")) or \
        bool(st["guest"].get("on"))


def _house_home(c, st):
    hs = st.get("haus") or {}
    if "away" in hs:
        return not hs["away"]
    return _persons_home(c, st)


def pred(snap, who, state, win_min=None):
    """state home|away, bei Personen auch came = „weg oder seit hoechstens win_min Minuten zuhause“ (z. B. Haustuer
    per Gesicht nur beim Heimkommen oeffnen, nicht beim Rausgehen – das WLAN meldet das Handy oft schon vor der Tuer)."""
    want = state != "away"
    p = snap["p"]
    if state == "came":
        if who not in p:
            return False
        win = max(1.0, min(240.0, float(win_min or 10))) * 60
        return not p[who] or time.time() - (snap.get("since") or {}).get(who, 0) <= win
    anyone = any(p.get(i) for i in snap["members"] + snap["guests"]) or snap["gm"]
    if who == "anyone":
        v = anyone
    elif who == "all":
        m = [p[i] for i in snap["members"] if i in p]
        v = bool(m) and all(m)
    elif who == "guest":
        v = snap["gm"] or any(p.get(i) for i in snap["guests"])
    elif who == "house":
        v = snap.get("house", anyone)
    elif who in p:
        v = p[who]
    else:
        return False                             # Person geloescht: Bedingung nie erfuellt
    return v == want


def norm_cond(c, trigger=False):
    """{"who", "state", "min"?} pruefen; None = keine Bedingung. Ausloeser kennen nur home/away."""
    if not c:
        return None
    if not isinstance(c, dict):
        raise ValueError("Anwesenheit: Bedingung ungültig")
    who, st = str(c.get("who") or "").strip(), str(c.get("state") or "home")
    if st not in (("home", "away") if trigger else ("home", "away", "came")) or not who:
        raise ValueError("Anwesenheit: wer/zuhause/weg fehlt")
    if who not in WHO_FIXED and not any(p["id"] == who for p in cfg()["persons"]):
        raise ValueError("Anwesenheit: Person gibt es nicht")
    if st == "came":
        if who in WHO_FIXED:
            raise ValueError("Anwesenheit: „gerade gekommen“ nur für eine Person")
        try:
            m = max(1, min(240, int(float(str(c.get("min") or 10).replace(",", ".")))))
        except ValueError:
            raise ValueError("Anwesenheit: Minuten für „gerade gekommen“")
        return {"who": who, "state": st, "min": m}
    return {"who": who, "state": st}


def cond_ok(c):
    """Regel-/Zeitplan-Bedingung. Abgeschaltetes Modul oder unbekannte Person: nicht erfuellt."""
    if not c:
        return True
    if not ENABLED:
        return False
    return pred(snapshot(), c.get("who") or "anyone", c.get("state") or "home", c.get("min"))


def describe(who, state, c=None, win_min=None):
    c = c or cfg()
    home = state != "away"
    if state == "came":
        p = next((x for x in c["persons"] if x["id"] == who), None)
        return f"{p['name'] if p else '(gelöschte Person)'} weg oder seit höchstens {win_min or 10} min zuhause"
    if who == "anyone":
        return "jemand zuhause" if home else "alle weg"
    if who == "all":
        return "alle Bewohner zuhause" if home else "nicht alle Bewohner zuhause"
    if who == "guest":
        return "Gäste da" if home else "keine Gäste"
    if who == "house":
        return "Haus belegt" if home else "Haus leer (Abwesenheit)"
    p = next((x for x in c["persons"] if x["id"] == who), None)
    here = "da" if p and p.get("item") else "zuhause"
    return f"{p['name'] if p else '(gelöschte Person)'} {here if home else 'weg'}"


def _eval_person(c, p, ps, now):
    sens = [d for d in p["devices"] if d.get("kind") in ("wlan", "ble")]
    if sens:
        lim = now - _away_s(c, p)
        best, via = 0, ""
        with _lock:
            for d in sens:
                s = SEEN.get((p["id"], dkey(d))) or {}
                if s.get("ts", 0) > best:
                    best, via = s["ts"], s.get("src") or d.get("label")
        sensed = best >= lim
        if not sensed and ps.get("sensed") and now - _started < _away_s(c, p):
            sensed = True                        # nach Neustart erst die Wartezeit abwarten
        if sensed != ps.get("sensed"):
            ps["sensed"], ps["sensed_ts"] = sensed, now
        if sensed and via:
            ps["sensed_via"] = via
        if best:
            ps["last_seen"] = best
    else:
        ps["sensed"] = None
    rep = ps.get("rep")
    if rep and (ps.get("sensed") is None or rep.get("ts", 0) >= ps.get("sensed_ts", 0)):
        return rep.get("state") == "home", rep.get("src") or "Meldung"
    if ps.get("sensed") is None:
        return False, ""
    return bool(ps["sensed"]), (ps.get("sensed_via") if ps["sensed"] else "nicht mehr gesehen")


def evaluate():
    """Alle Personen neu bewerten; bei Aenderung speichern, protokollieren, MQTT, Push, Regeln."""
    if not ENABLED:
        return
    c = cfg()
    now = time.time()
    changes = []
    with _lock:
        st = _state()
        old = snapshot(c, st)
        before = json.dumps(st, sort_keys=True)
        g = st["guest"]
        if g.get("on") and g.get("until") and now >= float(g["until"]):
            g.update(on=False, since=now, until=0)
            changes.append(("guest", "Gäste-Modus", "away", "Zeit abgelaufen"))
        ids = {p["id"] for p in c["persons"]}
        for pid in [k for k in st["p"] if k not in ids]:
            st["p"].pop(pid, None)
        for p in c["persons"]:
            ps = st["p"].setdefault(p["id"], {})
            home, via = _eval_person(c, p, ps, now)
            if "home" not in ps:                 # neue Person: Anfangszustand ohne Ereignis
                ps.update(home=home, since=now, via=via)
            elif home != ps["home"]:
                ps.update(home=home, since=now, via=via)
                changes.append((p["id"], p["name"], "home" if home else "away", via))
                if home and not p.get("item"):
                    ACT.update(ts=now, via=f"{p['name']} kommt")   # Heimkommen zaehlt wie eine Betaetigung
        hc = _eval_house(c, st, now)
        if hc:
            changes.append(hc)
        new = snapshot(c, st)
        if json.dumps(st, sort_keys=True) != before:
            set_setting("anwesenheit_state", st)
    if changes or old != new:
        _after_change(c, st, old, new, changes)


def _after_change(c, st, old, new, changes):
    import engine
    items = {p["id"] for p in c["persons"] if p.get("item")}
    for who, name, state, via in changes:
        _log(who, name, state, via)
        if who == "guest":
            text = "Gäste-Modus " + ("an" if state == "home" else "aus") + (f" ({via})" if via else "")
        elif who == "house":
            text = ("Haus wieder belegt" if state == "home" else "Haus leer – Abwesenheit") + (f" ({via})" if via else "")
        elif who in items:
            text = f"{name} ist {'wieder da' if state == 'home' else 'weg'}" + (f" ({via})" if via else "")
        else:
            text = f"{name} {'kommt nach Hause' if state == 'home' else 'ist weg'}" + (f" ({via})" if via else "")
        print("Anwesenheit:", text, flush=True)
        if _push_wanted():
            core.alert("anwesenheit", "presence", text, title="Anwesenheit")
    if pred(old, "anyone", "home") != pred(new, "anyone", "home"):
        _log("haus", "Haus", "home" if pred(new, "anyone", "home") else "away",
             "jemand zuhause" if pred(new, "anyone", "home") else "alle weg")
    _publish(c, st, new)
    why = "; ".join(f"Gäste-Modus {'an' if s == 'home' else 'aus'}" if w == "guest" else
                    (f"Haus {'belegt' if s == 'home' else 'leer'}" if w == "house" else
                     f"{n} {'kommt' if s == 'home' else 'geht'}") for w, n, s, _v in changes) or "Anwesenheit"
    try:
        for r, t in engine._rules(None, "presence"):
            who, state = t.get("who") or "anyone", t.get("state") or "home"
            if not pred(old, who, state) and pred(new, who, state):
                engine.fire(r, f"{describe(who, state, c)} ({why})")
    except Exception as e:
        print("Anwesenheit/Regeln:", e, flush=True)


def _push_wanted():
    """Kommt/geht nur in die Meldungen, wenn jemand die Art „Anwesenheit“ haben will (sonst voll mit Alltag)."""
    n = getattr(core, "NOTIFY", None)
    if n:
        try:
            c = n.cfg()
            return bool(c.get("enabled")) and any(n.wants(r, "presence") for r in c.get("recipients") or [])
        except Exception as e:
            print("Anwesenheit/Benachrichtigung:", e, flush=True)
            return False
    return "presence" in (setting("push_kinds", core.DEFAULT_PUSH) or [])


def _publish(c, st, snap):
    try:
        if BUS is None or BUS.c is None:
            return
        for p in c["persons"]:
            ps = st["p"].get(p["id"]) or {}
            BUS.c.publish(f"{MQTT_BASE}/{p['id']}", json.dumps(
                {"name": p["name"], "home": bool(ps.get("home")), "since": int(ps.get("since") or 0),
                 "via": ps.get("via") or "", "guest": bool(p.get("guest")),
                 "item": bool(p.get("item"))}, ensure_ascii=False).encode(), retain=True)
        BUS.c.publish(f"{MQTT_BASE}/haus", json.dumps(
            {"anyone_home": pred(snap, "anyone", "home"), "all_home": pred(snap, "all", "home"),
             "guests": pred(snap, "guest", "home"), "guest_mode": snap["gm"],
             "house_away": not snap["house"], "house_why": (st.get("haus") or {}).get("why", ""),
             "home": [p["name"] for p in c["persons"] if snap["p"].get(p["id"]) and not p.get("item")]}, ensure_ascii=False).encode(),
            retain=True)
    except Exception as e:
        print("Anwesenheit MQTT:", e, flush=True)


# ======================= Haus-Abwesenheit =======================
def mark_cmd(dev):
    """Aus bus.switch: die Cloud schaltet gleich – die folgende Statusaenderung ist keine Betaetigung von Hand."""
    CMD[str(dev).split("~")[0]] = time.time()


def _activity(via):
    ACT.update(ts=time.time(), via=via)
    _wake.set()


def on_status(dev, comp, new, old):
    """Aus bus.set_status (nur live): Licht/Schalter am Geraet umgeschaltet = Betaetigung von Hand."""
    if not ENABLED or not isinstance(new, dict) or not isinstance(old, dict):
        return
    if comp.split(":")[0] not in ("switch", "light", "cct", "rgbw"):
        return
    if "output" not in new or "output" not in old or bool(new["output"]) == bool(old["output"]):
        return
    if new.get("meter_only"):
        return
    src = str(new.get("source") or "").strip().lower()
    if src in AUTO_SRC:
        return
    if time.time() - CMD.get(str(dev).split("~")[0], 0) < CMD_S:
        return
    from core import dev_name
    _activity(f"{dev_name(dev)} {'an' if new['output'] else 'aus'}" + (f" ({src})" if src else ""))


def on_event(dev, comp, ev):
    """Aus engine.on_event: Tastendruck (Shelly-Eingang, BLU-, Zigbee-Taster, RF) = Betaetigung von Hand."""
    if not ENABLED or ev not in BUTTON_EVENTS:
        return
    if comp.startswith(("face:", "rules:", "smoke:", "camera:")):
        return
    from core import dev_name
    _activity(f"{dev_name(dev)}: Taster")


def _hm(s, d):
    try:
        h, m = str(s or d).split(":")
        return max(0, min(23, int(h))) * 60 + max(0, min(59, int(m)))
    except (ValueError, TypeError):
        h, m = d.split(":")
        return int(h) * 60 + int(m)


def _daytime(h):
    n = core.now_local()
    t = n.hour * 60 + n.minute
    a, b = _hm(h.get("day_from"), "07:00"), _hm(h.get("day_to"), "22:00")
    return a <= t < b if a <= b else (t >= a or t < b)


def _dev_status(dev):
    r = q("SELECT name, status, online FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        return None, {}, False
    try:
        st = json.loads(r["status"] or "{}")
    except ValueError:
        st = {}
    return r["name"] or dev, st, bool(r["online"])


def _busy(h):
    """„Belegt solange an“: erstes laufendes Geraet (Name) oder ''."""
    for b in h.get("busy") or []:
        name, st, online = _dev_status(b.get("dev"))
        if not name or not online:
            continue
        w = float(b.get("w") or 0)
        if w > 0:
            if float(st.get("apower") or 0) >= w:
                return name
        elif st.get("output") and not st.get("meter_only"):
            return name
    return ""


def _eval_house(c, st, now):
    """Haus-Zustand neu bewerten (unter _lock). Rueckgabe: Aenderung fuer _after_change oder None."""
    h = c["haus"]
    hs = st.setdefault("haus", {})
    persons_home = _persons_home(c, st)
    if ACT["ts"] > (hs.get("act") or 0):
        hs.update(act=ACT["ts"], act_via=ACT["via"])
    elif not hs.get("act"):
        hs["act"], hs["act_via"] = _started, "Neustart"
    if not h.get("on"):
        away, why = not persons_home, ("alle weg" if not persons_home else "jemand zuhause")
    else:
        quiet = max(1.0, float(h.get("quiet_min") or 15)) * 60
        pres = ""
        for dev in h.get("sensors") or []:
            name, ds, online = _dev_status(dev)
            if name and online and ds.get("motion"):
                hs["pres"], hs["pres_via"] = now, name
                pres = name
        if not hs.get("pres"):
            hs["pres"], hs["pres_via"] = _started, "Neustart"
        busy = _busy(h)
        since_act = now - float(hs.get("act") or 0)
        since_pres = now - float(hs.get("pres") or 0)
        act_lim = max(5.0, float(h.get("act_min") or 120)) * 60
        if pres:
            away, why = False, f"Präsenz {pres}"
        elif since_pres < quiet:
            away, why = False, f"Präsenz vor {int(since_pres // 60)} min ({hs.get('pres_via') or 'Melder'})"
        elif busy:
            away, why = False, f"{busy} an"
        elif since_act < quiet:
            away, why = False, f"von Hand: {hs.get('act_via') or 'Betätigung'}"
        elif not persons_home:
            away, why = True, "alle Handys weg, keine Präsenz"
        elif h.get("act", True) and _daytime(h) and since_act >= act_lim:
            away, why = True, f"tagsüber {int(since_act // 60)} min nichts betätigt, keine Präsenz"
        else:
            away, why = False, "Handy zuhause"
    hs["why"] = why
    if "away" not in hs:
        hs.update(away=away, since=now)
        return None
    if away != hs["away"]:
        hs.update(away=away, since=now)
        return ("house", "Haus", "away" if away else "home", why)
    return None


def house_view(c, st):
    h = c["haus"]
    hs = st.get("haus") or {}
    sens = [{"dev": r["id"], "name": r["name"] or r["id"]} for r in
            q("SELECT id, name FROM devices WHERE hidden=0 AND (comp='presence' OR status LIKE '%\"motion\"%') ORDER BY name")]
    busy = [{"dev": r["id"], "name": r["name"] or r["id"]} for r in
            q("SELECT id, name FROM devices WHERE hidden=0 AND (comp LIKE 'switch:%' OR comp LIKE 'light:%' "
              "OR comp LIKE 'cct:%' OR comp LIKE 'rgbw:%') ORDER BY name")]
    return {**h, "away": bool(hs.get("away")), "since": hs.get("since"), "why": hs.get("why") or "",
            "last_act": hs.get("act"), "act_via": hs.get("act_via") or "", "last_pres": hs.get("pres"),
            "pres_via": hs.get("pres_via") or "", "day": _daytime(h), "cand_sensors": sens, "cand_busy": busy}


def set_guest(on, until=0, src="von Hand"):
    with _lock:
        st = _state()
        g = st["guest"]
        was = bool(g.get("on"))
        g.update(on=bool(on), until=float(until or 0) if on else 0)
        if was != bool(on):
            g["since"] = time.time()
        old = snapshot(None, {**st, "guest": {"on": was}})
        set_setting("anwesenheit_state", st)
    if was != bool(on):
        c = cfg()
        _after_change(c, st, old, snapshot(c, st), [("guest", "Gäste-Modus", "home" if on else "away", src)])


# ======================= Quelle: Omada-Controller (Open API) =======================
def _ctx(c):
    if c.get("verify"):
        return ssl.create_default_context()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE                # Controller im Heimnetz hat meist ein eigenes Zertifikat
    return ctx


def _om_req(c, method, path, body=None, tok=None):
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if tok:
        h["Authorization"] = "AccessToken=" + tok
    req = urllib.request.Request(c["url"].rstrip("/") + path, method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=10, context=_ctx(c)) as r:
        return json.loads(r.read() or b"{}")


def _om_cid(c):
    if c.get("cid"):
        return c["cid"]
    j = _om_req(c, "GET", "/api/info")
    cid = (j.get("result") or {}).get("omadacId")
    if not cid:
        raise RuntimeError("Omada-ID nicht gefunden – im Controller unter Open API → Anzeigen ablesen")
    return cid


def _om_token(c, force=False):
    cid = _om_cid(c)
    if not force and _OM["tok"] and _OM["cid"] == cid and time.time() < _OM["exp"]:
        return cid, _OM["tok"]
    j = _om_req(c, "POST", "/openapi/authorize/token?grant_type=client_credentials",
                {"omadacId": cid, "client_id": c["client_id"], "client_secret": c["secret"]})
    if j.get("errorCode") != 0:
        raise RuntimeError(f"Anmeldung am Controller abgelehnt: {j.get('msg') or j.get('errorCode')}")
    r = j.get("result") or {}
    _OM.update(tok=r.get("accessToken") or "", exp=time.time() + int(r.get("expiresIn") or 7200) - 120, cid=cid)
    return cid, _OM["tok"]


TOKEN_ERR = (-44106, -44111, -44112, -44113, -44116)


def _om_call(c, method, path, body=None):
    cid, tok = _om_token(c)
    for attempt in (0, 1):
        try:
            j = _om_req(c, method, path.replace("{cid}", cid), body, tok)
        except urllib.error.HTTPError as e:
            if e.code == 401 and not attempt:
                cid, tok = _om_token(c, True)
                continue
            raise
        if j.get("errorCode") in TOKEN_ERR and not attempt:
            cid, tok = _om_token(c, True)
            continue
        return j
    return j


def _om_sites(c):
    if c.get("site"):
        return [c["site"]]
    j = _om_call(c, "GET", "/openapi/v1/{cid}/sites?page=1&pageSize=100")
    if j.get("errorCode") != 0:
        raise RuntimeError(f"Standorte: {j.get('msg') or j.get('errorCode')}")
    return [s.get("siteId") or s.get("id") for s in (j.get("result") or {}).get("data") or [] if s.get("siteId") or s.get("id")]


def _om_clients_site(c, site):
    """Verbundene Clients eines Standorts. Controller 5.x: GET v1; ab 6.x: POST v2 (page/pageSize im Body)."""
    order = [STATE["omada"]["api"]] if STATE["omada"]["api"] else []
    order += [v for v in ("v1", "v2") if v not in order]
    err = ""
    for v in order:
        out, page = [], 1
        try:
            while page <= 10:
                if v == "v1":
                    j = _om_call(c, "GET", f"/openapi/v1/{{cid}}/sites/{site}/clients?page={page}&pageSize=1000")
                else:
                    j = _om_call(c, "POST", f"/openapi/v2/{{cid}}/sites/{site}/clients", {"page": page, "pageSize": 1000})
                if j.get("errorCode") != 0:
                    raise RuntimeError(j.get("msg") or f"Fehler {j.get('errorCode')}")
                data = (j.get("result") or {}).get("data") or []
                out += data
                if len(data) < 1000:
                    break
                page += 1
            STATE["omada"]["api"] = v
            return out
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}"
        except RuntimeError as e:
            err = str(e)
    raise RuntimeError(f"Client-Liste: {err}")


def omada_poll(c=None):
    c = c or cfg()
    o = c["omada"]
    om = STATE["omada"]
    try:
        clients = []
        for s in _om_sites(o):
            clients += _om_clients_site(o, s)
        now = time.time()
        lst = []
        for e in clients:
            if e.get("active") is False:
                continue
            mac = norm_mac(e.get("mac"))
            if not mac:
                continue
            lst.append({"mac": mac, "name": e.get("name") or e.get("hostName") or "", "ip": e.get("ip") or "",
                        "ssid": e.get("ssid") or "", "ap": e.get("apName") or "", "wireless": e.get("wireless")})
        by_mac = {x["mac"]: x for x in lst}
        for p in c["persons"]:
            for d in p["devices"]:
                if d.get("kind") == "wlan" and d.get("mac") in by_mac:
                    x = by_mac[d["mac"]]
                    seen(p["id"], dkey(d), f"WLAN {d.get('label') or ''}{' · ' + x['ap'] if x['ap'] else ''}".strip(),
                         ip=x["ip"] or None)
        om.update(ok=True, err="", ts=now, clients=lst)
        return lst
    except Exception as e:
        om.update(ok=False, err=str(e)[:200], ts=time.time())
        raise


def _omada_loop():
    while True:
        c = cfg()
        o = c["omada"]
        if ENABLED and o.get("url") and o.get("client_id") and o.get("secret"):
            try:
                omada_poll(c)
            except Exception as e:
                print("Anwesenheit/Omada:", e, flush=True)
            _wake.set()
            time.sleep(max(15, min(600, int(o.get("poll") or 30))))
        else:
            time.sleep(30)


# ======================= Quelle: Netz-Probe (Ping / TCP) =======================
def _cksum(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    return ~s & 0xFFFF


def _icmp_sock():
    """Ping-Socket: erst unprivilegiert (SOCK_DGRAM, Linux/Docker), sonst roh (root/CAP_NET_RAW, Docker-Standard)."""
    for kind in ((socket.SOCK_DGRAM, "dgram"), (socket.SOCK_RAW, "raw")):
        if STATE["icmp"] not in (None, True, kind[1]):
            continue
        try:
            return socket.socket(socket.AF_INET, kind[0], socket.IPPROTO_ICMP), kind[1]
        except (OSError, AttributeError):
            continue
    STATE["icmp"] = False
    return None, None


def _icmp(ip, timeout=1.0):
    """ICMP-Echo. True/False; None = Ping geht hier nicht (dann nur TCP)."""
    if STATE["icmp"] is False:
        return None
    s, kind = _icmp_sock()
    if not s:
        return None
    ident = secrets.randbelow(0xFFFF)
    try:
        s.settimeout(timeout)
        body = b"pagurus-anwesenheit"
        hdr = struct.pack("!BBHHH", 8, 0, 0, ident, 1)
        s.sendto(struct.pack("!BBHHH", 8, 0, _cksum(hdr + body), ident, 1) + body, (ip, 0))
        STATE["icmp"] = kind
        end = time.time() + timeout
        while time.time() < end:
            data, addr = s.recvfrom(1024)
            if addr[0] != ip:
                continue
            if kind == "raw":                    # mit IP-Kopf; Kennung muss passen (roher Socket sieht alles)
                data = data[(data[0] & 0x0F) * 4:]
                if len(data) < 8 or struct.unpack("!H", data[4:6])[0] != ident:
                    continue
            if data[:1] == b"\0":
                return True
        return False
    except (socket.timeout, OSError):
        return False
    finally:
        s.close()


def _tcp(ip, timeout=0.7):
    """TCP anklopfen: nur ein offener Port zaehlt (iPhone 62078, Chromecast/AirPlay/Web). „Port zu“ (RST) zaehlt
    nicht – das schickt auch eine Firewall fuer Adressen, die es gar nicht gibt."""
    for port in TCP_PORTS:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        except OSError:
            return False
        s.settimeout(timeout)
        try:
            r = s.connect_ex((ip, port))
        except OSError:
            r = -1
        finally:
            s.close()
        if r == 0:
            return True
        if r in (errno.EHOSTUNREACH, errno.ENETUNREACH, 10065, 10051):
            return False
    return False


def probe(host):
    """Antwortet das Geraet? Erst mDNS-Weckpaket, dann Ping, dann TCP."""
    try:
        ip = socket.gethostbyname(host)
    except OSError:
        return False, None
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.sendto(b"\0" * 12, (ip, 5353))
        u.close()
    except OSError:
        pass
    if _icmp(ip):
        return True, ip
    return _tcp(ip), ip


def _lease_ips():
    """MAC -> IP aus dem DHCP-Add-on (Leases + Reservierungen)."""
    out = {}
    try:
        import dhcp
        if dhcp.ENABLED:
            for r in q("SELECT mac, ip FROM dhcp_res"):
                out[norm_mac(r["mac"])] = r["ip"]
            for m, l in ((dhcp.state() or {}).get("leases") or {}).items():   # Schluessel mac oder mac@netz
                if l.get("ip") and l.get("state") in (None, "bound"):
                    out[norm_mac(m.split("@")[0])] = l["ip"]
    except Exception:
        pass
    return out


def ip_of(d):
    if d.get("ip"):
        return d["ip"]
    mac = d.get("mac")
    if not mac:
        return None
    ip = _lease_ips().get(mac)
    if ip:
        return ip
    return next((x["ip"] for x in STATE["omada"]["clients"] if x["mac"] == mac and x.get("ip")), None)


def _ping_loop():
    pool = concurrent.futures.ThreadPoolExecutor(8)
    while True:
        try:
            c = cfg()
            jobs = []
            for p in c["persons"] if ENABLED else []:
                for d in p["devices"]:
                    if d.get("kind") != "wlan":
                        continue
                    ip = ip_of(d)
                    if ip:
                        jobs.append((p["id"], d, ip, pool.submit(probe, ip)))
            for pid, d, host, fut in jobs:
                try:
                    ok, ip = fut.result(timeout=15)
                except Exception:
                    ok, ip = False, None
                if ok:
                    seen(pid, dkey(d), f"WLAN {d.get('label') or ''} ({host})".replace("  ", " "), ip=ip)
            if jobs:
                _wake.set()
        except Exception as e:
            print("Anwesenheit/Ping:", e, flush=True)
        time.sleep(PING_S)


# ======================= Quelle: Bluetooth ueber Shelly =======================
def _watch(c):
    addrs, uuids, names = set(), set(), set()
    for p in c["persons"]:
        for d in p["devices"]:
            if d.get("kind") == "ble":
                if d.get("beacon"):
                    uuids.add(d["beacon"])
                elif d.get("bname"):
                    names.add(d["bname"])
                elif d.get("addr"):
                    addrs.add(d["addr"].lower())
    return sorted(addrs), sorted(uuids), sorted(names)


def script_code(c=None):
    return SCRIPT % (SCRIPT_VER, *(json.dumps({x: 1 for x in w}) for w in _watch(c or cfg())), BLE_MIN_MS)


def on_ble(gw, d):
    """Event „anwesenheit“ vom Shelly-Script: {a|b,M,m|n, r, s?}."""
    if not ENABLED or not isinstance(d, dict):
        return
    rssi = d.get("r")
    now = time.time()
    if d.get("s"):                               # Suche: alles in der Naehe, fuer die Auswahl
        a = str(d.get("a") or "").lower()
        with _lock:
            SCAN[a] = {"ts": now, "rssi": rssi, "name": str(d.get("n") or "")[:40], "via": gw,
                       "beacon": d.get("b") or "", "major": d.get("M"), "minor": d.get("m")}
            if len(SCAN) > 200:
                for k in sorted(SCAN, key=lambda k: SCAN[k]["ts"])[:50]:
                    SCAN.pop(k, None)
        return
    c = cfg()
    gname = core.dev_name(gw)
    hit = False
    for p in c["persons"]:
        for dv in p["devices"]:
            if dv.get("kind") != "ble":
                continue
            if dv.get("beacon"):
                ok = d.get("b") == dv["beacon"] and dv.get("major") in (None, d.get("M")) and \
                    dv.get("minor") in (None, d.get("m"))
            elif dv.get("bname"):
                ok = d.get("n") == dv["bname"]
            else:
                ok = str(d.get("a") or "").lower() == dv.get("addr")
            lim = dv.get("rssi", c["ble"].get("rssi", -100))
            if ok and (rssi is None or lim is None or rssi >= lim):
                seen(p["id"], dkey(dv), f"Bluetooth {dv.get('label') or ''} · {gname}", rssi=rssi, gw=gw)
                hit = True
    if hit:
        _wake.set()


def is_bridge(dev):
    """Bluetooth-Bruecke (ESP32, pagurus-ble): kein Script, die Liste geht per BleBridge.SetPresence ans Geraet."""
    r = q("SELECT model FROM devices WHERE id=?", (dev,), one=True)
    return bool(r) and str(r["model"] or "").upper().startswith("PAGURUS-BLE")


def _bridge_rpc(gw, method, params):
    try:
        return BUS.rpc(gw, method, params)
    except Exception as e:
        if "handler" in str(e).lower() or "404" in str(e) or "method" in str(e).lower():
            raise RuntimeError("Bluetooth-Brücke braucht RiffOS ab 1.40.2 – erst aktualisieren") from None
        raise


def _gw_add(gw):
    c = cfg()
    c["ble"]["gateways"] = sorted(set(c["ble"].get("gateways") or []) | {gw})
    _save(c)


def install(gw, c=None):
    """Shelly Gen2+: Script aufspielen (bzw. Liste aktualisieren), Bluetooth ein, Autostart. Bruecke: Liste schicken."""
    import scripts
    rpc = BUS.rpc
    if is_bridge(gw):
        a, u, n = _watch(c or cfg())
        _bridge_rpc(gw, "BleBridge.SetPresence", {"addr": a, "uuid": u, "name": n, "min_ms": BLE_MIN_MS})
        _gw_add(gw)
        return {"ok": True, "id": None, "reboot": False}
    try:
        reboot = bool((rpc(gw, "BLE.SetConfig", {"config": {"enable": True}}) or {}).get("restart_required"))
    except Exception as e:
        raise RuntimeError(f"Bluetooth am Gerät nicht einschaltbar: {e}") from None
    lst = (rpc(gw, "Script.List") or {}).get("scripts", [])
    sid = next((s["id"] for s in lst if s.get("name") == SCRIPT_NAME), None)
    if sid is None:
        sid = (rpc(gw, "Script.Create", {"name": SCRIPT_NAME}) or {}).get("id")
        if sid is None:
            raise RuntimeError("Gerät hat kein Script angelegt")
    scripts.put(gw, sid, script_code(c), False, f"Anwesenheit v{SCRIPT_VER}")
    rpc(gw, "Script.SetConfig", {"id": sid, "config": {"enable": True}})
    if reboot:
        rpc(gw, "Shelly.Reboot")
    else:
        rpc(gw, "Script.Start", {"id": sid})
    _gw_add(gw)
    return {"ok": True, "id": sid, "reboot": reboot}


def uninstall(gw):
    rpc = BUS.rpc
    try:
        if is_bridge(gw):
            _bridge_rpc(gw, "BleBridge.SetPresence", {"addr": [], "uuid": [], "name": []})
        else:
            for s in (rpc(gw, "Script.List") or {}).get("scripts", []):
                if s.get("name") == SCRIPT_NAME:
                    try:
                        rpc(gw, "Script.Stop", {"id": s["id"]})
                    except Exception:
                        pass
                    rpc(gw, "Script.Delete", {"id": s["id"]})
    finally:
        c = cfg()
        c["ble"]["gateways"] = [g for g in c["ble"].get("gateways") or [] if g != gw]
        _save(c)
    return {"ok": True}


def _sync_gateways(old_watch):
    """Liste der Bluetooth-Geraete geaendert: Script auf allen Empfaengern neu schreiben (im Hintergrund)."""
    c = cfg()
    if _watch(c) == old_watch or not c["ble"].get("gateways"):
        return

    def run():
        for gw in c["ble"]["gateways"]:
            try:
                install(gw, c)
            except Exception as e:
                print(f"Anwesenheit: Empfänger {gw} nicht aktualisiert – {e}", flush=True)
    threading.Thread(target=run, daemon=True).start()


def ble_scan(secs):
    """Alle Empfaenger melden fuer secs Sekunden alles in der Naehe (RSSI > -80) – zum Finden der Adresse."""
    secs = max(10, min(SCAN_MAX_S, int(secs)))
    errs = []
    for gw in cfg()["ble"].get("gateways") or []:
        try:
            if is_bridge(gw):
                _bridge_rpc(gw, "BleBridge.PresenceScan", {"duration": secs})
                continue
            lst = (BUS.rpc(gw, "Script.List") or {}).get("scripts", [])
            sid = next((s["id"] for s in lst if s.get("name") == SCRIPT_NAME), None)
            if sid is None:
                raise RuntimeError("Script fehlt – Empfänger neu einrichten")
            BUS.rpc(gw, "Script.Eval", {"id": sid, "code": f"scan({secs})"})
        except Exception as e:
            errs.append(f"{core.dev_name(gw)}: {e}")
    STATE["scan_until"] = time.time() + secs
    return errs


SCRIPT = """// pagurus-anwesenheit v%s – Bluetooth-Anwesenheit an die Pagurus Cloud
// Meldet bekannte Geraete (feste Adresse, iBeacon-UUID oder Name) per Event "anwesenheit"; scan(s) meldet s Sekunden lang
// alles in der Naehe. Von der Pagurus Cloud aufgespielt – Aenderungen werden ueberschrieben.
let ADDR = %s;
let UUID = %s;
let NAME = %s;
let MIN_MS = %d;
let HX = "0123456789abcdef";
let last = {};
let nlast = 0;
let scanEnd = 0;
let known = {};
let nknown = 0;
function hex(s, a, b) {
  let h = "";
  for (let i = a; i < b; i++) { let c = s.at(i); h += HX.charAt(c >> 4) + HX.charAt(c & 15); }
  return h;
}
function scan(sec) { scanEnd = Shelly.getUptimeMs() + sec * 1000; }
function send(k, o) {
  let now = Shelly.getUptimeMs();
  if (last[k] !== undefined && now - last[k] < MIN_MS) return;
  if (last[k] === undefined) { nlast++; if (nlast > 80) { last = {}; nlast = 0; } }
  last[k] = now;
  Shelly.emitEvent("anwesenheit", o);
}
function onScan(ev, res) {
  if (ev !== BLE.Scanner.SCAN_RESULT || !res) return;
  let a = res.addr;
  let md = res.manufacturer_data;
  let u = null; let ma = 0; let mi = 0;
  if (md && typeof md["004c"] === "string") {
    let d = md["004c"];
    if (d.length >= 22 && d.at(0) === 0x02 && d.at(1) === 0x15) {
      u = hex(d, 2, 18); ma = d.at(18) * 256 + d.at(19); mi = d.at(20) * 256 + d.at(21);
    }
  }
  if (ADDR[a]) { send(a, { a: a, r: res.rssi }); return; }
  if (u !== null && UUID[u]) { send(u + ma + ":" + mi, { b: u, M: ma, m: mi, r: res.rssi }); return; }
  let n = res.local_name;
  if (typeof n === "string" && NAME[n]) {          // Adresse merken: viele Pakete kommen ohne Namen an
    if (!known[a]) { if (++nknown > 20) { known = {}; nknown = 1; } known[a] = n; }
  } else if (known[a]) n = known[a];
  if (known[a]) { send("n" + n, { n: n, r: res.rssi }); return; }
  if (scanEnd > Shelly.getUptimeMs() && res.rssi > -80) {
    send("s" + a, { s: 1, a: a, r: res.rssi, n: n || "", b: u, M: ma, m: mi });
  }
}
BLE.Scanner.Subscribe(onScan);
// Namen kommen meist erst mit der Scan-Antwort: mit Namen immer aktiv starten, auch ueber einen laufenden (passiven)
// Scan hinweg. Nie BLE.Scanner.Stop(): danach liefert die Firmware (1.7.6) trotz Start nichts mehr.
let byName = false;
for (let k in NAME) byName = true;
if (byName || !BLE.Scanner.isRunning()) {
  BLE.Scanner.Start({ duration_ms: BLE.Scanner.INFINITE_SCAN, active: true });
}
"""


# ======================= Quelle: Gesicht (Erkennung) =======================
def on_face(slug, cam):
    """Aus engine.on_event: bekanntes Gesicht erkannt -> Person kommt nach Hause."""
    if not ENABLED:
        return
    for p in cfg()["persons"]:
        if any(d.get("kind") == "face" and d.get("slug") == slug for d in p["devices"]):
            seen(p["id"], "face:" + slug, f"Gesicht · {core.dev_name(cam)}")
            report(p["id"], "home", f"Gesicht erkannt ({core.dev_name(cam)})")


# ======================= Hintergrund =======================
def _eval_loop():
    while True:
        _wake.wait(EVAL_S)
        _wake.clear()
        try:
            evaluate()
        except Exception as e:
            print("Anwesenheit:", e, flush=True)


def _cleanup_loop():
    while True:
        time.sleep(3600)
        try:
            q("DELETE FROM presence_log WHERE ts<?", (time.time() - LOG_KEEP_DAYS * 86400,))
            with _lock:
                for k in [k for k, v in SCAN.items() if v["ts"] < time.time() - 3600]:
                    SCAN.pop(k, None)
        except Exception as e:
            print("Anwesenheit:", e, flush=True)


def start(bus_obj):
    global BUS, _started
    BUS = bus_obj
    _started = time.time()
    if not ENABLED:
        return
    for f in (_eval_loop, _omada_loop, _ping_loop, _cleanup_loop):
        threading.Thread(target=f, daemon=True).start()


# ======================= API =======================
def hook_base(request):
    return (setting("public_url", "") or str(request.base_url)).rstrip("/")


def view(request):
    c = cfg()
    st = _state()
    snap = snapshot(c, st)
    admin = request.state.user.get("role") == "admin"
    base = hook_base(request)
    now = time.time()
    persons = []
    for p in c["persons"]:
        ps = st["p"].get(p["id"]) or {}
        devs = []
        for d in p["devices"]:
            with _lock:
                s = dict(SEEN.get((p["id"], dkey(d))) or {})
            x = {**d, "key": dkey(d), "seen": s.get("ts"), "src": s.get("src") or "", "rssi": s.get("rssi")}
            if s.get("gw"):
                x["near"] = core.dev_name(s["gw"])
            if d.get("kind") == "wlan":
                x["ip_now"] = s.get("ip") or ip_of(d) or ""
            devs.append(x)
        rep = ps.get("rep")
        manual = bool(rep and (ps.get("sensed") is None or rep.get("ts", 0) >= ps.get("sensed_ts", 0)))
        e = {"id": p["id"], "name": p["name"], "guest": bool(p.get("guest")),
             "item": bool(p.get("item")), "away_min": p.get("away_min"),
             "home": bool(ps.get("home")), "since": ps.get("since"), "via": ps.get("via") or "",
             "last_seen": ps.get("last_seen"), "manual": manual, "report": rep if manual else None,
             "devices": devs}
        if admin and p.get("token"):
            e["urls"] = {s: f"{base}/hook/anwesenheit/{p['token']}/{s}" for s in ("home", "away")}
        persons.append(e)
    out = {"enabled": ENABLED, "persons": persons, "guest": st["guest"],
           "house": {"anyone": pred(snap, "anyone", "home"), "all": pred(snap, "all", "home"),
                     "guests": pred(snap, "guest", "home"), "house": snap["house"]},
           "haus": house_view(c, st),
           "away_min": c["away_min"],
           "log": [dict(r) for r in q("SELECT ts, who, name, state, via FROM presence_log ORDER BY id DESC LIMIT 60")]}
    if admin:
        o = c["omada"]
        om = STATE["omada"]
        out["omada"] = {**{k: o.get(k) for k in ("url", "cid", "client_id", "site", "verify", "poll")},
                        "secret_set": bool(o.get("secret")), "ok": om["ok"], "err": om["err"], "ts": om["ts"],
                        "n": len(om["clients"]), "api": om["api"]}
        out["clients"] = om["clients"][:400]
        lips = _lease_ips()
        out["leases"] = [{"mac": m, "ip": ip} for m, ip in sorted(lips.items())][:400]
        gws = []
        for g in c["ble"].get("gateways") or []:
            r = q("SELECT name, online FROM devices WHERE id=?", (g,), one=True)
            gws.append({"dev": g, "name": (r["name"] if r else None) or g, "online": bool(r and r["online"])})
        cand = [{"dev": r["id"], "name": r["name"] or r["id"]} for r in
                q("SELECT id, name FROM devices WHERE COALESCE(gen,1)>=2 AND id NOT LIKE '%~%' AND hidden=0 "
                  "AND COALESCE(comp,'')!='sensor:0' AND id NOT LIKE 'fritz-%' AND id NOT LIKE 'elevate-%' "
                  "AND id NOT LIKE 'victron-%' AND id NOT LIKE 'nuki-%' AND id NOT LIKE 'blu-%' AND id NOT LIKE 'wiz-%' "
                  "AND (UPPER(COALESCE(model,'')) LIKE 'PAGURUS-BLE%' OR ("
                  "UPPER(COALESCE(app,'')) NOT LIKE 'PAGURUS%' AND UPPER(COALESCE(app,'')) NOT LIKE 'HERMIT%' "
                  "AND UPPER(COALESCE(model,'')) NOT LIKE 'PAGURUS%' AND UPPER(COALESCE(model,'')) NOT LIKE 'HERMIT%')) "
                  "ORDER BY name")]
        with _lock:
            scan = sorted(({"addr": a, **v} for a, v in SCAN.items()), key=lambda x: -(x.get("rssi") or -200))[:80]
        out["ble"] = {"gateways": gws, "candidates": cand, "rssi": c["ble"].get("rssi"), "scan": scan,
                      "scan_left": max(0, round(STATE["scan_until"] - now)), "script_ver": SCRIPT_VER}
        out["icmp"] = STATE["icmp"]
    try:
        out["faces"] = [{"slug": r["slug"], "name": r["name"]} for r in q("SELECT slug, name FROM vision_persons ORDER BY name")]
    except Exception:                            # Erkennung nie gestartet: keine Tabelle
        out["faces"] = []
    return out


@router.get("/api/anwesenheit")
def api_view(request: Request):
    _off()
    return view(request)


@router.post("/api/anwesenheit/person")
async def api_person(request: Request):
    """{id?, name, guest, item, away_min, devices:[{kind, …}], new_token?} – Person anlegen/aendern."""
    _off()
    need(request, "admin")
    d = await request.json()
    name = str(d.get("name") or "").strip()[:40]
    if not name:
        raise HTTPException(400, "Name fehlt")
    try:
        devs = [_clean_dev(x) for x in d.get("devices") or [] if isinstance(x, dict)]
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    keys = [dkey(x) for x in devs]
    if len(set(keys)) != len(keys):
        raise HTTPException(400, "Ein Gerät steht doppelt in der Liste")
    am = str(d.get("away_min") if d.get("away_min") is not None else "").strip().replace(",", ".")
    try:
        am = max(1, min(720, float(am))) if am else None
    except ValueError:
        raise HTTPException(400, "„Weg nach“ in Minuten")
    with _lock:
        c = cfg()
        old_watch = _watch(c)
        pid = str(d.get("id") or "")
        p = next((x for x in c["persons"] if x["id"] == pid), None) if pid else None
        if p is None:
            pid = "p" + secrets.token_hex(3)
            p = {"id": pid, "token": secrets.token_urlsafe(12)}
            c["persons"].append(p)
        if d.get("new_token") or not p.get("token"):
            p["token"] = secrets.token_urlsafe(12)
        item = bool(d.get("item"))
        p.update(name=name, item=item, guest=bool(d.get("guest")) and not item, away_min=am, devices=devs)
        _save(c)
    _sync_gateways(old_watch)
    return {**view(request), "saved": pid}


@router.delete("/api/anwesenheit/person/{pid}")
def api_person_del(pid: str, request: Request):
    _off()
    need(request, "admin")
    with _lock:
        c = cfg()
        old_watch = _watch(c)
        c["persons"] = [p for p in c["persons"] if p["id"] != pid]
        _save(c)
        for k in [k for k in SEEN if k[0] == pid]:
            SEEN.pop(k, None)
    _sync_gateways(old_watch)
    return view(request)


@router.post("/api/anwesenheit/person/{pid}/state")
async def api_person_state(pid: str, request: Request):
    """{state: home|away|auto} – von Hand setzen bzw. wieder automatisch."""
    _off()
    need(request, "user")
    d = await request.json()
    s = d.get("state")
    if s not in ("home", "away", "auto"):
        raise HTTPException(400, "state: home, away oder auto")
    if not any(p["id"] == pid for p in cfg()["persons"]):
        raise HTTPException(404, "Person gibt es nicht")
    report(pid, s, f"von Hand ({request.state.user.get('name') or 'Oberfläche'})")
    return view(request)


@router.post("/api/anwesenheit/guest")
async def api_guest(request: Request):
    """{on: bool, hours?: Zahl (0 = bis zum Ausschalten)}"""
    _off()
    need(request, "user")
    d = await request.json()
    try:
        h = float(str(d.get("hours") or 0).replace(",", "."))
    except ValueError:
        h = 0
    set_guest(bool(d.get("on")), time.time() + h * 3600 if d.get("on") and h > 0 else 0,
              f"von Hand ({request.state.user.get('name') or 'Oberfläche'})")
    return view(request)


@router.post("/api/anwesenheit/settings")
async def api_settings(request: Request):
    """{away_min?, rssi?, omada?: {url, cid, client_id, secret?, site, verify, poll, clear?}, test?: true}"""
    _off()
    need(request, "admin")
    d = await request.json()
    with _lock:
        c = cfg()
        if d.get("away_min") is not None:
            try:
                c["away_min"] = max(1, min(720, float(str(d["away_min"]).replace(",", "."))))
            except ValueError:
                raise HTTPException(400, "„Weg nach“ in Minuten")
        if d.get("rssi") is not None:
            try:
                c["ble"]["rssi"] = max(-120, min(0, int(float(d["rssi"]))))
            except ValueError:
                raise HTTPException(400, "Mindest-Signal in dBm, z. B. -90")
        o = d.get("omada")
        if isinstance(o, dict):
            if o.get("clear"):
                c["omada"] = dict(DEF["omada"])
            else:
                url = str(o.get("url") or "").strip().rstrip("/")
                if url and not re.match(r"^https?://", url):
                    url = "https://" + url
                c["omada"].update(url=url, cid=str(o.get("cid") or "").strip(),
                                  client_id=str(o.get("client_id") or "").strip(),
                                  site=str(o.get("site") or "").strip(), verify=bool(o.get("verify")),
                                  poll=max(15, min(600, int(o.get("poll") or 30))))
                if o.get("secret"):
                    c["omada"]["secret"] = str(o["secret"]).strip()
            _OM.update(tok="", exp=0)
            STATE["omada"].update(ok=None, err="", api=None, clients=[] if o.get("clear") else STATE["omada"]["clients"])
        _save(c)
    if d.get("test") and c["omada"].get("url"):
        import asyncio
        try:
            await asyncio.to_thread(omada_poll, c)
        except Exception as e:
            raise HTTPException(502, f"Omada: {e}")
    return view(request)


@router.post("/api/anwesenheit/haus")
async def api_haus(request: Request):
    """{on, sensors:[dev], quiet_min, act, act_min, day_from, day_to, busy:[{dev, w}]} – Haus-Abwesenheit."""
    _off()
    need(request, "admin")
    d = await request.json()

    def num(k, lo, hi, dflt):
        try:
            return max(lo, min(hi, float(str(d.get(k) if d.get(k) not in (None, "") else dflt).replace(",", "."))))
        except ValueError:
            raise HTTPException(400, f"{k}: Zahl erwartet")

    def hm(k, dflt):
        v = str(d.get(k) or dflt).strip()
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", v):
            raise HTTPException(400, f"Uhrzeit {v} ungültig (HH:MM)")
        return v.zfill(5)
    sensors = [str(x) for x in d.get("sensors") or [] if q("SELECT 1 FROM devices WHERE id=?", (str(x),), one=True)]
    busy = []
    for b in d.get("busy") or []:
        if isinstance(b, dict) and q("SELECT 1 FROM devices WHERE id=?", (str(b.get("dev")),), one=True):
            try:
                w = max(0.0, min(5000.0, float(str(b.get("w") or 0).replace(",", "."))))
            except ValueError:
                raise HTTPException(400, "Watt: Zahl erwartet")
            busy.append({"dev": str(b["dev"]), "w": w})
    with _lock:
        c = cfg()
        c["haus"] = {"on": bool(d.get("on")), "sensors": sensors, "quiet_min": num("quiet_min", 1, 240, 15),
                     "act": bool(d.get("act", True)), "act_min": num("act_min", 5, 1440, 120),
                     "day_from": hm("day_from", "07:00"), "day_to": hm("day_to", "22:00"), "busy": busy}
        _save(c)
    evaluate()
    return view(request)


@router.post("/api/anwesenheit/gateway")
async def api_gateway(request: Request):
    """{dev, remove?: true} – Shelly als Bluetooth-Empfaenger einrichten bzw. Script entfernen."""
    import asyncio
    _off()
    need(request, "admin")
    d = await request.json()
    dev = str(d.get("dev") or "")
    if not q("SELECT 1 FROM devices WHERE id=?", (dev,), one=True):
        raise HTTPException(404, "Unbekanntes Gerät")
    try:
        await asyncio.to_thread(uninstall if d.get("remove") else install, dev)
    except Exception as e:
        raise HTTPException(502, str(e))
    return view(request)


@router.post("/api/anwesenheit/scan")
async def api_scan(request: Request):
    """{secs} – Bluetooth-Geraete in der Naehe suchen (fuer die Auswahl)."""
    import asyncio
    _off()
    need(request, "admin")
    d = await request.json()
    if not cfg()["ble"].get("gateways"):
        raise HTTPException(400, "Erst einen Shelly oder eine Bluetooth-Brücke als Bluetooth-Empfänger einrichten")
    errs = await asyncio.to_thread(ble_scan, d.get("secs") or 60)
    return {**view(request), "errors": errs}


@router.post("/api/anwesenheit/probe")
async def api_probe(request: Request):
    """{host} – Netz-Probe von Hand (zum Pruefen eines Eintrags)."""
    import asyncio
    _off()
    need(request, "admin")
    d = await request.json()
    host = str(d.get("host") or "").strip()
    if not host or not re.fullmatch(r"[A-Za-z0-9.\-:]+", host):
        raise HTTPException(400, "IP oder Name fehlt")
    ok, ip = await asyncio.to_thread(probe, host)
    return {"ok": ok, "ip": ip, "icmp": STATE["icmp"]}


@router.api_route("/hook/anwesenheit/{token}/{state}", methods=["GET", "POST"])
@router.api_route("/hook/anwesenheit/{token}", methods=["POST"])
async def hook(token: str, request: Request, state: str = ""):
    """Meldung von aussen: …/home, …/away (auch kommt/geht) oder OwnTracks-HTTP (POST, _type transition)."""
    if not ENABLED:
        return PlainTextResponse("abgeschaltet", status_code=404)
    p = next((x for x in cfg()["persons"] if x.get("token") and secrets.compare_digest(x["token"], token)), None)
    if not p:
        return PlainTextResponse("unbekannt", status_code=404)
    s = {"home": "home", "kommt": "home", "zuhause": "home", "an": "home", "away": "away", "geht": "away",
         "weg": "away", "aus": "away", "auto": "auto"}.get(state.lower(), "")
    src = "URL"
    if not s and request.method == "POST":
        try:
            j = await request.json()
        except Exception:
            j = {}
        if isinstance(j, dict) and j.get("_type") == "transition":
            s = {"enter": "home", "leave": "away"}.get(j.get("event"), "")
            src = f"OwnTracks ({j.get('desc') or 'Region'})"
        elif isinstance(j, dict):
            return _json_list()                         # OwnTracks erwartet eine JSON-Liste als Antwort
    if not s:
        return PlainTextResponse("Zustand fehlt: …/home oder …/away", status_code=400)
    report(p["id"], s, src)
    if src.startswith("OwnTracks"):
        return _json_list()
    return PlainTextResponse("ok")


def _json_list():
    from fastapi.responses import JSONResponse
    return JSONResponse([])
