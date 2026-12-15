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
Lampen mit Weisston (cct:0) bzw. Farbe (rgbw:0) – WiZ, Zigbee, Shelly Duo/RGBW2 – kommen ab Cloud 1.79.0 als
„Color Temperature Light“ bzw. „Extended Color Light“ (Typ ct/color, Befehle {ct: Kelvin} / {rgb: [r,g,b]});
in den Einstellungen laesst sich je Lampe wieder „Dimmer“ waehlen. WiZ-Szenen gibt es in Matter nicht (Alexa kennt
keine Szenen-/Modus-Cluster fuer Lampen): jede Szene laesst sich einzeln als Schalter freigeben (Schluessel
"<id>|scene:<n>", an = Szene starten, aus = Lampe aus, wenn die Szene noch laeuft). Ab Cloud 1.80.0 zusaetzlich je
WiZ-Lampe eine Auswahlliste „<Lampe> Effekt“ (Matter „Mode Select“, Schluessel "<id>|effect", Standard an):
Nummer = WiZ-Szene, 0 = kein Effekt (Weisslicht).
Deckenventilatoren am Pagurus-IR-Sender (fan:<n>, ab Cloud 1.57.1) kommen als zwei Geraete: Licht (Schluessel
"<id>|light") und An/Aus ("<id>|fan"). Hat die Fernbedienung nur Umschalt-Tasten, kennt niemand den Zustand: jeder
Befehl schaltet um, gemeldet wird der zuletzt verlangte Zustand (wie bei der Hue-Emulation im Geraet).
"""
import json
import math
import os
import re
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import q, set_setting, setting, dev_name

router = APIRouter()
ENABLED = os.environ.get("MATTER", "1").strip().lower() not in ("0", "false", "no", "nein", "off", "aus")   # Plugin Matter-Bridge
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
    c.setdefault("kind", {})                    # key -> plug | light (einfache Schalter) bzw. dimmer (Farblampen)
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


def _ct_range(r, st):
    """Weisston-Bereich (Kelvin) einer Lampe: WiZ/Zigbee melden ihn, Shelly Duo und Pagurus OS 2700–6500 K."""
    w, z = st.get("wiz") or {}, st.get("zb") or {}
    rng = [w.get("kmin"), w.get("kmax")] if w else (z.get("ct") or [None, None]) if z else [None, None]
    try:
        kmin, kmax = int(rng[0]), int(rng[1])
    except (TypeError, ValueError, IndexError):
        kmin, kmax = (2700, 6500) if (r["comp"] or "").startswith("cct:") else (2200, 6500)
    return (kmin, kmax) if 1000 <= kmin < kmax <= 10000 else (2700, 6500)


NO_EFFECT = "Kein Effekt"


def _effect_entry(r, st, name, c):
    """WiZ-Lampe: alle Szenen als eine Auswahlliste (Matter „Mode Select“) – in Alexa ein Aufklappmenue."""
    scenes = (st.get("wiz") or {}).get("scenes") or []
    key = f"{r['id']}|effect"
    cur = int(st.get("scene") or 0)
    return {"key": key, "name": f"{name} Effekt", "room": r["room"] or "", "model": "WiZ-Effekt",
            "online": bool(r["online"]), "door": False, "type": "mode", "label": "Effekt",
            "modes": [[0, NO_EFFECT]] + [[int(i), n] for i, n in scenes],
            "mode": cur if any(int(i) == cur for i, _ in scenes) else 0,
            "on_default": True, "selected": c["sel"].get(key, True)}


def _scene_entries(r, st, name, c):
    """WiZ-Szenen als einzelne Schalter (Standard: nicht freigegeben)."""
    import wiz
    out = []
    cur = st.get("scene") if st.get("output") else 0
    for sid, sname in (st.get("wiz") or {}).get("scenes") or []:
        key = f"{r['id']}|scene:{int(sid)}"
        out.append({"key": key, "name": f"{name} {sname}", "room": r["room"] or "", "model": "WiZ-Szene",
                    "online": bool(r["online"]), "door": False, "type": c["kind"].get(key) or "plug",
                    "on": bool(cur) and int(cur) == int(sid), "scene_of": r["id"], "on_default": False,
                    "selected": c["sel"].get(key, False)})
    return out if wiz.is_wiz(r["id"]) else []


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
            if kind in ("cct", "rgbw"):
                d["colorable"] = "color" if kind == "rgbw" else "ct"
            if kind in ("cct", "rgbw") and c["kind"].get(r["id"]) != "dimmer":
                kmin, kmax = _ct_range(r, st)
                rgb = st.get("rgb") if kind == "rgbw" else None
                d.update(type="color" if kind == "rgbw" else "ct", kmin=kmin, kmax=kmax, ct=st.get("ct") or None,
                         rgb=rgb if isinstance(rgb, list) and len(rgb) == 3 and any(rgb) else None)
        else:
            t = c["kind"].get(r["id"]) or ("light" if LIGHT_RE.search(name) else "plug")
            d.update(type=t if t in ("plug", "light") else "plug", on=bool(st.get("output")))
        d["on_default"] = not door
        d["selected"] = c["sel"].get(r["id"], not door)
        out.append(d)
        if kind in ("light", "cct", "rgbw") and (st.get("wiz") or {}).get("scenes"):
            out.append(_effect_entry(r, st, name, c))
            out.extend(_scene_entries(r, st, name, c))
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


def kelvin_rgb(k):
    """Weisston (Kelvin) als RGB fuer Farblampen ohne eigenen Weisston (Naeherung nach Tanner Helland)."""
    t = max(1000.0, min(10000.0, float(k))) / 100.0
    if t <= 66:
        r, g = 255.0, 99.4708025861 * math.log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * (t - 60) ** -0.1332047592
        g, b = 288.1221695283 * (t - 60) ** -0.0755148492, 255.0
    return [int(round(max(0.0, min(255.0, v)))) for v in (r, g, b)]


def set_color(dev, ct=None, rgb=None):
    """Weisston (Kelvin) oder Farbe [r,g,b] setzen – WiZ, Zigbee oder Shelly/Pagurus OS (CCT.Set / RGBW.Set).
    Schaltet die Lampe ein. Lampen ohne eigenen Weisston bekommen ihn als Farbe."""
    import bus
    import wiz
    import zigbee
    r = q("SELECT comp, status FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        raise RuntimeError(f"Unbekanntes Gerät {dev}")
    comp = r["comp"] or ""
    kind, _, cid = comp.partition(":")
    st = json.loads(r["status"] or "{}")
    if ct is not None:
        ct = int(round(float(ct)))
        kmin, kmax = _ct_range(r, st)
        ct = max(kmin, min(kmax, ct))
    if rgb is not None:
        rgb = [max(0, min(255, int(round(float(v))))) for v in list(rgb)[:3]]
        if len(rgb) != 3:
            raise RuntimeError("rgb: drei Werte 0–255")
    native_ct = kind == "cct" or (wiz.is_wiz(dev) and (st.get("wiz") or {}).get("cls") in ("RGB", "TW", "FANTW")) \
        or bool((st.get("zb") or {}).get("ct"))
    if ct is not None and not native_ct:
        if kind != "rgbw":
            raise RuntimeError("kein Weißton einstellbar")
        rgb, ct = kelvin_rgb(ct), None
    if rgb is not None and kind != "rgbw":
        raise RuntimeError("keine Farblampe")
    b = {"ct": ct} if ct is not None else {"rgb": rgb} if rgb is not None else None
    if b is None:
        raise RuntimeError("Nichts zu setzen (ct oder rgb)")
    if wiz.is_wiz(dev):
        return wiz.set_light(dev, b)
    if zigbee.is_zb(dev):
        return zigbee.set_light(dev, b)
    cid = int(cid or 0)
    if kind == "cct":
        res = BUS.rpc(dev, "CCT.Set", {"id": cid, "on": True, "ct": ct})
    else:
        res = BUS.rpc(dev, "RGBW.Set", {"id": cid, "on": True, "rgb": rgb, "white": 0})
    try:
        bus.set_status(dev, comp, BUS.rpc(dev, f"{'CCT' if kind == 'cct' else 'RGBW'}.GetStatus", {"id": cid}), merge=True)
    except Exception:
        pass
    return res


def payload():
    c = cfg()
    devs = []
    if c["enabled"]:
        for d in candidates(c):
            if not d["selected"]:
                continue
            devs.append({k: v for k, v in d.items() if k not in ("door", "on_default", "selected", "scene_of", "colorable")})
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
    dev, _, part = key.partition("|")             # "<id>|light" / "<id>|fan": Deckenventilator am IR-Sender,
    r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)   # "<id>|scene:<n>": WiZ-Szene
    scene = part.startswith("scene:")
    if not r or not cfg()["sel"].get(key, False if scene else True if part else not _door(r)):
        print(f"Matter: Befehl für {key} abgelehnt (nicht freigegeben)", flush=True)
        return
    if r["locked"]:
        print(f"Matter: {dev_name(dev)} ist gesperrt (nur Anzeige)", flush=True)
        return
    try:
        if part == "effect":                      # WiZ-Effekt aus der Auswahlliste: Szene bzw. 0 = Weisslicht
            if "mode" in d:
                _effect(dev, r, int(d["mode"]))
        elif scene:                               # WiZ-Szene: an = starten, aus = Lampe aus (nur wenn sie noch laeuft)
            import wiz
            if "on" not in d:
                return
            sid, st = int(part.split(":")[1]), json.loads(r["status"] or "{}")
            if d["on"]:
                wiz.set_light(dev, {"scene": sid})
            elif st.get("output") and int(st.get("scene") or 0) == sid:
                BUS.switch(dev, on=False)
        elif "ct" in d or "rgb" in d:             # Weisston (Kelvin) bzw. Farbe – schaltet die Lampe ein
            set_color(dev, ct=d.get("ct"), rgb=d.get("rgb") if "ct" not in d else None)
        elif part in ("light", "fan"):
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


def _effect(dev, r, sid):
    import wiz
    st = json.loads(r["status"] or "{}")
    if sid:
        return wiz.set_light(dev, {"scene": sid})
    w = st.get("wiz") or {}
    if w.get("cls") in ("RGB", "TW", "FANTW"):    # kein Effekt: Weisslicht, warm (wie nach dem Einschalten ueblich)
        return wiz.set_light(dev, {"ct": max(int(w.get("kmin") or 2700), 2700)})
    return wiz.set_light(dev, {"brightness": st.get("brightness") or 100})


def start(bus):
    global BUS
    BUS = bus
    if not ENABLED:
        return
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
        if v in ("plug", "light", "dimmer"):
            c["kind"][str(k)] = v
        elif v in ("ct", "color", "auto"):        # Farblampe wieder mit Farbe/Weisston
            c["kind"].pop(str(k), None)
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
