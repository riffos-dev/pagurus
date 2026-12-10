# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Matter-Bridge: Geraete der Cloud fuer Alexa, Google Home und Apple Home (lokal, ohne Hue-Emulation).

Die Bridge selbst laeuft als eigener Container (cloud/matter, matter.js, Host-Netz). Die Cloud liefert ihr per MQTT
die Liste der freigegebenen Geraete samt Zustand und fuehrt ihre Befehle aus:
  pagurus-cloud/matter/devices  Cloud -> Bridge (retained)
  pagurus-cloud/matter/cmd      Bridge -> Cloud
  pagurus-cloud/matter/bridge   Bridge -> Cloud (retained): Zustand, QR-/Kopplungscode, verbundene Systeme
  pagurus-cloud/matter/ctl      Cloud -> Bridge: {"action": "pair" | "reset"}
Bis Cloud 1.37 hiess das Praefix hermit-cloud/matter. Der Updater baut den Matter-Container nicht neu – solange
dort noch die alte Bridge laeuft, bedient die Cloud beide Praefixe (OLD_T).
Standard: alle Schalter, Lichter, Rolllaeden und Temperatur-/Feuchtefuehler. Tueren, Schloesser, Taster (Tuerfalle),
Klima und reine Messgeraete bleiben draussen; Tueren/Taster lassen sich einzeln freigeben.
Rauchmelder (smoke:<n>, ab Cloud 1.59.0; Zigbee-Rauchmelder ab 1.60.0) kommen als „Smoke CO Alarm“ (nur Rauch,
Anzeige: Alarm, stumm, Batterie).
Deckenventilatoren am Pagurus-IR-Sender (fan:<n>, ab Cloud 1.57.1) kommen als zwei Geraete: Licht (Schluessel
"<id>|light") und An/Aus ("<id>|fan"). Hat die Fernbedienung nur Umschalt-Tasten, kennt niemand den Zustand: jeder
Befehl schaltet um, gemeldet wird der zuletzt verlangte Zustand (wie bei der Hue-Emulation im Geraet).
"""
import json
import re
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import q, set_setting, setting, dev_name

router = APIRouter()
T = "pagurus-cloud/matter"
OLD_T = "hermit-cloud/matter"               # alte Bridge (bis 1.37), siehe oben
DOOR_RE = re.compile(r"t(ü|ue)r|schlo(ss|ß)|falle|\btor\b|garage|door|lock|öffner|oeffner", re.I)
LIGHT_RE = re.compile(r"licht|lampe|leuchte|spot|led|strahler|light|lamp", re.I)
BRIDGE = {"online": False, "ts": 0}
SEEN = {"ts": 0, "new": False}
BUS = None
_last = {"payload": None, "ts": 0}
FAN_ON = {}                                 # "<id>|light" / "<id>|fan" -> angenommener Zustand (nur Umschalt-Tasten)


def cfg():
    c = setting("matter") or {}
    c.setdefault("enabled", True)
    c.setdefault("sel", {})                     # key -> True/False (abweichend vom Standard)
    c.setdefault("kind", {})                    # key -> plug | light (fuer einfache Schalter)
    c.setdefault("sensors", True)
    return c


def _door(r):
    return bool(r["push"]) or r["id"].startswith("nuki-") or bool(DOOR_RE.search(r["name"] or ""))


def _fan_entries(r, st, name, c):
    """Deckenventilator am IR-Sender: Licht (falls Licht-Code) und An/Aus als eigene Matter-Geraete."""
    base = {"room": r["room"] or "", "model": r["model"] or "", "online": bool(r["online"]), "door": False,
            "on_default": True}
    out = []
    if "light" in st or st.get("light_toggle"):
        key = f"{r['id']}|light"
        out.append({**base, "key": key, "name": name if LIGHT_RE.search(name) else f"{name} Licht",
                    "type": c["kind"].get(key) or "light", "selected": c["sel"].get(key, True),
                    "on": bool(st["light"]) if "light" in st else FAN_ON.get(key, False)})
    key = f"{r['id']}|fan"
    fname = "Ventilator" + name[5:] if name.lower().startswith("licht ") else f"{name} Ventilator"
    out.append({**base, "key": key, "name": fname, "type": c["kind"].get(key) or "plug",
                "selected": c["sel"].get(key, True),
                "on": bool(st["output"]) if "output" in st else FAN_ON.get(key, False)})
    return out


def candidates(c=None):
    """Alle Geraete, die als Matter-Geraet in Frage kommen, mit Typ, Zustand und Auswahl."""
    c = c or cfg()
    out = []
    for r in q("SELECT * FROM devices WHERE hidden=0"):
        comp = r["comp"] or ""
        kind = comp.split(":")[0]
        if kind not in ("switch", "light", "cct", "rgbw", "cover", "fan"):
            continue
        st = json.loads(r["status"] or "{}")
        if st.get("meter_only"):
            continue
        name = r["name"] or dev_name(r["id"])
        if "~" in r["id"] and not r["name"]:
            base = q("SELECT name FROM devices WHERE id=?", (r["id"].split("~")[0],), one=True)
            name = f"{(base['name'] if base and base['name'] else r['id'].split('~')[0])} {int(r['id'].split('~')[1]) + 1}"
        if kind == "fan":
            out.extend(_fan_entries(r, st, name, c))
            continue
        door = _door(r)
        d = {"key": r["id"], "name": name, "room": r["room"] or "", "model": r["model"] or "",
             "online": bool(r["online"]), "door": door}
        if kind == "cover":
            d.update(type="cover", pos=st.get("current_pos"),
                     moving=st.get("state") if st.get("state") in ("opening", "closing") else "stopped")
        elif kind in ("light", "cct", "rgbw"):
            d.update(type="dimmer", on=bool(st.get("output")), level=st.get("brightness"))
        else:
            t = c["kind"].get(r["id"]) or ("light" if LIGHT_RE.search(name) else "plug")
            d.update(type=t if t in ("plug", "light") else "plug", on=bool(st.get("output")))
        d["on_default"] = not door
        d["selected"] = c["sel"].get(r["id"], not door)
        out.append(d)
    for r in q("SELECT * FROM devices WHERE hidden=0 AND comp LIKE 'smoke:%'"):
        st = json.loads(r["status"] or "{}")       # Rauchmelder (Matter „Smoke CO Alarm“, nur Anzeige)
        test = bool(st.get("test_ts") and time.time() - float(st["test_ts"]) < 60)
        out.append({"key": r["id"], "name": r["name"] or dev_name(r["id"]), "room": r["room"] or "",
                    "model": r["model"] or "Rauchmelder", "online": bool(r["online"]), "door": False, "type": "smoke",
                    "alarm": bool(st.get("alarm")), "mute": bool(st.get("mute")), "test": test,
                    "battery": st.get("battery"), "on_default": True, "selected": c["sel"].get(r["id"], True)})
    for r in q("SELECT * FROM devices WHERE hidden=0 AND id LIKE 'zb-%' AND id NOT LIKE '%~%' AND comp='sensor:0'"):
        st = json.loads(r["status"] or "{}")       # Zigbee-Rauchmelder (Add-on Zigbee): wie oben, ohne Stumm/Probe
        if "smoke" not in st:
            continue
        out.append({"key": r["id"], "name": r["name"] or dev_name(r["id"]), "room": r["room"] or "",
                    "model": r["model"] or "Rauchmelder", "online": bool(r["online"]), "door": False, "type": "smoke",
                    "alarm": bool(st.get("smoke")), "mute": False, "test": False,
                    "battery": st.get("battery"), "on_default": True, "selected": c["sel"].get(r["id"], True)})
    lim = time.time() - 6 * 3600
    for r in q("SELECT * FROM sensors WHERE comp LIKE 'temperature:%' OR comp LIKE 'humidity:%'"):
        key = f"s:{r['dev']}|{r['comp']}"
        hum = r["comp"].startswith("humidity:")
        dr = q("SELECT name, room, hidden FROM devices WHERE id=?", (r["dev"],), one=True)
        if dr and dr["hidden"]:
            continue
        base = (dr["name"] if dr and dr["name"] else dev_name(r["dev"]))
        n = r["comp"].split(":")[1]
        name = f"{base} {'Feuchte' if hum else 'Temperatur'}{'' if n in ('0', '100') else ' ' + n}"
        out.append({"key": key, "name": name, "room": (dr["room"] if dr else "") or "", "model": "Fühler",
                    "online": r["ts"] > lim, "door": False, "type": "hum" if hum else "temp",
                    "value": round(float(r["value"]), 2) if r["value"] is not None else None,
                    "on_default": bool(c["sensors"]), "selected": c["sel"].get(key, bool(c["sensors"]))})
    out.sort(key=lambda d: (d["room"] == "", d["room"].lower(), d["name"].lower()))
    return out


def payload():
    c = cfg()
    devs = []
    if c["enabled"]:
        for d in candidates(c):
            if not d["selected"]:
                continue
            devs.append({k: v for k, v in d.items() if k not in ("door", "on_default", "selected")})
    return {"enabled": c["enabled"], "devices": devs}


def publish(force=False):
    if not BUS or not BUS.connected:
        return
    p = json.dumps(payload(), ensure_ascii=False, sort_keys=True)
    if force or p != _last["payload"] or time.time() - _last["ts"] > 300:
        BUS.c.publish(f"{T}/devices", p.encode(), retain=True)
        if not SEEN["new"]:
            BUS.c.publish(f"{OLD_T}/devices", p.encode(), retain=True)
        _last.update(payload=p, ts=time.time())


def _loop():
    while True:
        time.sleep(1)
        try:
            publish()
        except Exception as e:
            print("Matter:", e, flush=True)


# ---- MQTT von der Bridge ----
def on_msg(topic, payload_b):
    try:
        d = json.loads(payload_b or b"{}")
    except Exception:
        return
    old = topic.startswith(OLD_T + "/")
    if old and SEEN["new"]:
        return                                    # neue Bridge laeuft – Reste der alten ignorieren
    if topic.endswith("/bridge"):
        if not old and not SEEN["new"] and BUS:
            SEEN["new"] = True                    # erste Meldung der neuen Bridge: gespeicherte alte Nachrichten loeschen
            for t in ("bridge", "devices"):
                BUS.c.publish(f"{OLD_T}/{t}", b"", retain=True)
        if not payload_b:
            return
        BRIDGE.clear()
        BRIDGE.update(d)
        SEEN["ts"] = time.time()
    elif topic.endswith("/cmd"):
        threading.Thread(target=_cmd, args=(d,), daemon=True).start()


def _cmd(d):
    key = str(d.get("key") or "")
    if not key or key.startswith("s:"):
        return
    dev, _, part = key.partition("|")             # "<id>|light" / "<id>|fan": Deckenventilator am IR-Sender
    r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)
    if not r or not cfg()["sel"].get(key, True if part else not _door(r)):
        print(f"Matter: Befehl für {key} abgelehnt (nicht freigegeben)", flush=True)
        return
    if r["locked"]:
        print(f"Matter: {dev_name(dev)} ist gesperrt (nur Anzeige)", flush=True)
        return
    try:
        if part in ("light", "fan"):
            if "on" not in d:
                return
            on, st = bool(d["on"]), json.loads(r["status"] or "{}")
            if part == "light" and "light" in st:
                BUS.fan(dev, "light_on" if on else "light_off")
            elif part == "fan" and "output" in st:
                BUS.fan(dev, "on" if on else "off")
            else:                                 # nur Umschalt-Taste: jeder Befehl schaltet um
                BUS.fan(dev, "light" if part == "light" else "toggle")
                FAN_ON[key] = on
        elif "pos" in d:
            BUS.switch(key, pos=d["pos"])
        elif "cover" in d:
            BUS.switch(key, cover=d["cover"] if d["cover"] in ("open", "close", "stop") else "stop")
        elif "level" in d:
            BUS.switch(key, brightness=d["level"])
        elif "on" in d and r["push"]:             # Taster/Tuerfalle: nur kurz einschalten
            if d["on"]:
                cid = int((r["comp"] or "switch:0").split(":")[1])
                BUS.rpc(key, "Switch.Set", {"id": cid, "on": True, "toggle_after": float(r["push"])})
        elif "on" in d:
            BUS.switch(key, on=bool(d["on"]))
        _last["payload"] = None                     # Zustand sofort zurueckmelden
    except Exception as e:
        print(f"Matter: {dev_name(dev)}: {e}", flush=True)


def start(bus):
    global BUS
    BUS = bus
    threading.Thread(target=_loop, daemon=True).start()


# ======================= API =======================
def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def view():
    c = cfg()
    b = dict(BRIDGE)
    b["alive"] = bool(b.get("online")) and time.time() - SEEN["ts"] < 180
    return {"enabled": c["enabled"], "sensors": c["sensors"], "bridge": b, "devices": candidates(c)}


@router.get("/api/matter")
def matter_get(request: Request):
    need(request, "admin")
    return view()


@router.post("/api/matter")
async def matter_save(request: Request):
    need(request, "admin")
    d = await request.json()
    c = cfg()
    if "enabled" in d:
        c["enabled"] = bool(d["enabled"])
    if "sensors" in d:
        c["sensors"] = bool(d["sensors"])
    for k, v in (d.get("sel") or {}).items():
        c["sel"][str(k)] = bool(v)
    for k, v in (d.get("kind") or {}).items():
        if v in ("plug", "light"):
            c["kind"][str(k)] = v
    set_setting("matter", c)
    publish(force=True)
    return view()


def _ctl(action):
    for t in (T,) if SEEN["new"] else (T, OLD_T):
        BUS.c.publish(f"{t}/ctl", json.dumps({"action": action}).encode())


@router.post("/api/matter/pair")
def matter_pair(request: Request):
    need(request, "admin")
    if not BUS or not BUS.connected:
        raise HTTPException(503, "Keine Verbindung zum MQTT-Broker")
    _ctl("pair")
    return {"ok": True}


@router.post("/api/matter/reset")
def matter_reset(request: Request):
    need(request, "admin")
    if not BUS or not BUS.connected:
        raise HTTPException(503, "Keine Verbindung zum MQTT-Broker")
    _ctl("reset")
    return {"ok": True}


@router.get("/api/matter/qr.svg")
def matter_qr(request: Request):
    from fastapi.responses import Response
    import io
    import segno
    need(request, "admin")
    code = str(BRIDGE.get("qr") or "")
    if not code.startswith("MT:"):
        raise HTTPException(404, "Kein Kopplungscode")
    buf = io.BytesIO()
    segno.make(code, error="m").save(buf, kind="svg", scale=6, border=2, dark="#000", light="#fff")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
