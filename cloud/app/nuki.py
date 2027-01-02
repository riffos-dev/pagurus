# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Nuki Smart Lock ueber die Nuki-MQTT-API (v1.6).

Das Schloss verbindet sich selbst mit dem Broker der Cloud (Nuki-App → Geraeteverwaltung → MQTT, Port 1883, nur LAN,
Benutzer/Passwort wie in der .env). Unterstuetzt: Smart Lock 3.0 Pro ab 3.5.12, alle Smart Locks ab 4. Generation.

Topics: nuki/<ID hex>/<topic>. Zustaende kommen retained mit QoS 0, Befehle gehen nach nuki/<ID>/lockAction
mit QoS 2 ohne retain. In der Cloud heisst das Geraet nuki-<id> mit der Komponente lock:0.

Ereignisse fuer Regeln (Ausloeser "Ereignis"): locked, unlocked, unlatched, lockngo, motor_blocked,
door_open, door_closed, door_tampered, battery_low, ring (Opener).
"""
import json
import threading
import time

import doorguard
from core import alert, dev_name, q, set_setting, setting

BUS = None
COMP = "lock:0"

STATE = {0: "nicht kalibriert", 1: "abgeschlossen", 2: "schließt auf …", 3: "aufgeschlossen", 4: "schließt ab …",
         5: "geöffnet (Falle)", 6: "aufgeschlossen (Lock 'n' Go)", 7: "öffnet …", 253: "startet",
         254: "Motor blockiert", 255: "unbekannt"}
STATE_OPENER = {0: "nicht eingelernt", 1: "online", 3: "Ring to Open aktiv", 5: "offen", 7: "öffnet …",
                255: "unbekannt"}
DOOR = {1: "deaktiviert", 2: "zu", 3: "offen", 4: "unbekannt", 5: "kalibriert …", 16: "nicht kalibriert",
        240: "manipuliert", 255: "unbekannt"}
ACTION = {1: "Aufschließen", 2: "Abschließen", 3: "Öffnen", 4: "Lock 'n' Go", 5: "Lock 'n' Go mit Öffnen",
          6: "Voll abschließen", 80: "Fob", 90: "Taste"}
TRIGGER = {0: "App/Bluetooth", 2: "Taste", 3: "Zeitsteuerung", 6: "Auto-Lock", 171: "HomeKit/Matter", 172: "MQTT"}
KEYPAD = {0: "Taste", 1: "Code", 2: "Fingerabdruck"}
TYPES = {0: "Nuki Smart Lock", 2: "Nuki Opener", 3: "Nuki Smart Door", 4: "Nuki Smart Lock 3.0/4.0",
         5: "Nuki Smart Lock Ultra/5. Gen/Go"}
CMD = {"unlock": 1, "lock": 2, "unlatch": 3, "lockngo": 4, "lockngo_unlatch": 5, "full_lock": 6}
STATE_EVENT = {1: "locked", 3: "unlocked", 5: "unlatched", 6: "lockngo", 254: "motor_blocked"}
DOOR_EVENT = {2: "door_closed", 3: "door_open", 240: "door_tampered"}

_topics = {}                 # dev -> gesehene Topics (zum Loeschen der retained Nachrichten)
_pending = {}                # dev -> {nid, action, ts, ttl, resend}: Befehl, der beim naechsten Verbinden nachgesendet wird
PENDING_MAX = 300            # so lange (s) wartet ein Befehl von Hand (App, Wandtafel …) auf das Aufwachen des Schlosses
AUTO_TTL = 15                # so lange (s) gilt ein Befehl aus Regel/Zeitplan (z. B. Gesicht erkannt), danach verworfen
OPENING = ("unlock", "unlatch", "lockngo_unlatch")
RESEND_WAIT = 8             # nach dem Aufwachen so lange auf die Bestaetigung warten, bevor nachgesendet wird
BUSY = 69                    # K_ERROR_BUSY (0x45): Schloss fuehrt gerade schon eine Aktion aus
_last_cmd = {}               # dev -> (Befehl, Zeit, schlief laut Cloud) fuer die Laufzeitmessung


def dev_id(nid):
    return "nuki-" + nid.lower()


def _val(raw):
    s = raw.decode("utf-8", "replace").strip()
    if s in ("true", "false"):
        return s == "true"
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return s


def on_msg(topic, payload, retained):
    import bus
    import engine
    parts = topic.split("/")
    if len(parts) != 3 or not parts[1]:
        return
    nid, key = parts[1], parts[2]
    dev = dev_id(nid)
    _topics.setdefault(dev, set()).add(topic)
    if not payload:
        return
    live = not retained
    v = _val(payload)
    if not bus.known(dev):
        if key.startswith("homeassistant") or (retained and key == "connected" and v is False):
            return
        bus.ensure(dev)
        q("UPDATE devices SET comp=?, model=COALESCE(model, 'Nuki'), app='Nuki', gen=0, info=? WHERE id=?",
          (COMP, json.dumps({"nuki_id": nid}), dev))
    r = q("SELECT status, name FROM devices WHERE id=?", (dev,), one=True)
    old = json.loads(r["status"] or "{}")
    if key == "connected":
        # Das Schloss (v. a. 3.0 Pro im WLAN-Energiesparmodus) trennt MQTT immer wieder und verbindet sich bei
        # Bedarf neu; der Broker meldet dann per Last Will „false“. Das ist Schlaf, kein Ausfall: die Anzeige
        # sagt „schläft“, die Offline-Meldung kommt erst nach NUKI_OFFLINE_ALERT_AFTER (bus.check_offline).
        now = time.time()
        if v:
            st = {"connected": True}
            if live:
                st["conn_ts"] = now
                if old.get("connected") is False and old.get("disc_ts"):
                    st["last_sleep_s"] = int(now - old["disc_ts"])
            if live:
                print(f"Nuki {dev}: verbunden" + (f" nach {st['last_sleep_s']} s Schlaf" if "last_sleep_s" in st else "")
                      + (" – Befehl offen" if dev in _pending else ""), flush=True)
            bus.seen(dev, online=True)
            bus.set_status(dev, COMP, st, merge=True, live=False)
            _flush_later(dev)
        else:
            st = {"connected": False}
            if live or not old.get("disc_ts"):
                st["disc_ts"] = now
            if live:
                day = time.strftime("%Y-%m-%d")
                st["drops_day"] = day
                st["drops"] = (old.get("drops", 0) if old.get("drops_day") == day else 0) + 1
            if live:
                print(f"Nuki {dev}: Verbindung getrennt (schläft)", flush=True)
            bus.seen(dev, online=False)
            bus.set_status(dev, COMP, st, merge=True, live=False)
        return
    if key == "name":
        if not r["name"]:
            q("UPDATE devices SET name=? WHERE id=?", (str(v), dev))
        bus.set_status(dev, COMP, {"lock_name": str(v)}, merge=True, live=False)
        return
    if key == "firmware":
        q("UPDATE devices SET ver=? WHERE id=?", (str(v), dev))
        return
    if key == "deviceType":
        q("UPDATE devices SET model=? WHERE id=?", (TYPES.get(v, f"Nuki Typ {v}"), dev))
        bus.set_status(dev, COMP, {"type": v}, merge=True, live=False)
        return
    st = {}
    opener = old.get("type") == 2
    if key == "state":
        st = {"state": v, "state_txt": (STATE_OPENER if opener else STATE).get(v, f"Zustand {v}"),
              "locked": v == 1}
    elif key == "doorsensorState":
        st = {"door": v, "door_txt": DOOR.get(v, f"Zustand {v}"),
              "contact": True if v == 3 else False if v == 2 else None}
    elif key == "batteryChargeState":
        st = {"battery": v}
    elif key == "batteryCritical":
        st = {"battery_critical": bool(v)}
    elif key == "batteryCharging":
        st = {"charging": bool(v)}
    elif key == "keypadBatteryCritical":
        st = {"keypad_battery_critical": bool(v)}
    elif key == "doorsensorBatteryCritical":
        st = {"door_battery_critical": bool(v)}
    elif key == "mode":
        st = {"mode": v}
    elif key == "serverConnected":
        st = {"server": bool(v)}
    elif key == "commandResponse":
        # 69 = beschaeftigt: kommt, wenn derselbe Befehl doppelt ankommt (Broker stellt den gemerkten zu und die
        # Cloud sendet nach). Harmlos – nicht als Fehler anzeigen.
        st = {"cmd_resp": 0 if v == BUSY else v, "cmd_ts": time.time()}
    elif key == "ringactionTimestamp":
        st = {"ring_ts": str(v)}
    elif key == "lockActionEvent":
        st = {"last_action": _action_event(str(v)), "last_action_ts": time.time()}
    elif key == "timestamp":
        st = {"ts": str(v)}
    else:
        return
    if live and old.get("connected") is False:
        st["connected"] = True                    # sendet → ist verbunden (Last Will kam evtl. verspaetet)
        st["conn_ts"] = time.time()
    if live and (key == "lockActionEvent" or (key == "state" and old.get("state") != v)):
        _pending.pop(dev, None)                   # Schloss hat sich bewegt: nicht noch einmal senden
    if live and key == "doorsensorState" and v == 3:
        _then_strike.pop(dev, None)               # Tuer ist schon offen
    if live and key == "doorsensorState" and v == 3 and old.get("door") != 3 and \
            (_pending.get(dev) or {}).get("action") in OPENING:
        drop_pending(dev, "Tür wurde schon geöffnet")
    if live and key == "doorsensorState" and v == 3 and \
            (_pending.get(dev) or {}).get("action") in ("lock", "full_lock"):
        drop_pending(dev, "Tür ist offen")        # nicht nachsenden: der Riegel faehrt sonst bei offener Tuer aus
    if key == "commandResponse" and live:
        _pending.pop(dev, None)
        lc = _last_cmd.pop(dev, None)
        if lc:
            d = round(time.time() - lc[1], 1)
            st.update({"cmd_delay_s": d, "cmd_slept": lc[2]})
            print(f"Nuki {dev}: Befehl {lc[0]} nach {d} s bestätigt (Antwort {v})", flush=True)
    bus.set_status(dev, COMP, st, merge=True, live=live)
    if "battery" in st:                           # Akkustand als Fuehler: Regel-Ausloeser „Messwert“ (Ladesteckdose)
        import shade
        shade.sensor(dev, "battery:0", st, live)
    if not live:
        return
    if key == "state":
        _on_state(dev, nid, v)
    if key != "commandResponse" and dev in _pending and time.time() - _pending[dev]["ts"] > 5:
        _flush_later(dev)
    name = dev_name(dev)
    if key == "state" and old.get("state") != v:
        ev = STATE_EVENT.get(v)
        if ev:
            engine.on_event(dev, COMP, ev)
        if v == 254:
            alert(dev, "lock", f"{name}: Motor blockiert")
        if v == 1:                                # eigener Thread: die Pruefung fragt evtl. einen Shelly ab
            threading.Thread(target=doorguard.on_lock_state, args=(dev,), daemon=True).start()
    elif key == "doorsensorState" and old.get("door") != v:
        ev = DOOR_EVENT.get(v)
        if ev:
            engine.on_event(dev, COMP, ev)
        if v == 240:
            alert(dev, "lock", f"{name}: Türsensor manipuliert")
    elif key in ("batteryCritical", "keypadBatteryCritical", "doorsensorBatteryCritical") and v and not old.get(
            {"batteryCritical": "battery_critical", "keypadBatteryCritical": "keypad_battery_critical",
             "doorsensorBatteryCritical": "door_battery_critical"}[key]):
        what = {"batteryCritical": "Schloss", "keypadBatteryCritical": "Keypad",
                "doorsensorBatteryCritical": "Türsensor"}[key]
        alert(dev, "battery", f"{name}: Batterie {what} fast leer")
        engine.on_event(dev, COMP, "battery_low")
    elif key == "ringactionTimestamp" and old.get("ring_ts") != str(v):
        engine.on_event(dev, COMP, "ring")
    elif key == "commandResponse" and v not in (0, None, BUSY):
        alert(dev, "lock", f"{name}: Befehl abgelehnt (Fehler {v})")


def _action_event(s):
    """'3,0,54321,12345,1' -> lesbarer Text."""
    p = [x.strip() for x in s.split(",")]
    try:
        a, t = int(p[0]), int(p[1])
    except (ValueError, IndexError):
        return {"raw": s}
    out = {"action": a, "action_txt": ACTION.get(a, f"Aktion {a}"), "trigger": t,
           "trigger_txt": TRIGGER.get(t, f"Auslöser {t}"), "raw": s}
    if len(p) > 3 and p[3] not in ("", "0"):           # Code-ID gesetzt: Keypad, X = Quelle
        out["code_id"] = p[3]
        out["via"] = "Keypad " + KEYPAD.get(int(p[4]) if len(p) > 4 and p[4].isdigit() else -1, "")
    elif len(p) > 2 and p[2] not in ("", "0"):
        out["auth_id"] = p[2]
    return out


# ======================= Tuerfalle (elektrischer Tueroeffner) =======================
UNLOCKED = (3, 5, 6)         # aufgeschlossen / Falle gezogen / Lock 'n' Go: da reicht der Tueroeffner
UNLOCK_FIRST = (1, 2)        # abgeschlossen / schliesst gerade auf: erst aufschliessen, dann Tueroeffner
STRIKE_HAND = 90             # s: von Hand – so lange nach dem Druecken darf der Tueroeffner noch ausloesen
STRIKE_MOTOR = 10            # s: Zuschlag fuer den Motor, wenn der Befehl nur kurz gilt (Regel, Sprache)
_then_strike = {}            # dev -> Zeitpunkt, bis zu dem nach „aufgeschlossen“ der Tueroeffner ausloest
STRIKE_S = 3                 # s: Impuls, wenn der Schalter nicht als Taster mit eigener Dauer eingerichtet ist


def openers():
    c = setting("nuki_opener", {})
    return c if isinstance(c, dict) else {}


def set_opener(dev, sw):
    """„Oeffnen“ dieses Schlosses ueber einen Schalter (Tuerfalle am Shelly) ausfuehren; leer = Schloss selbst."""
    c = openers()
    if sw:
        r = q("SELECT comp FROM devices WHERE id=?", (sw,), one=True)
        import devsched
        if not r or not (r["comp"] or "").startswith("switch:") or sw.startswith(devsched.SKIP):
            raise ValueError("Kein Schaltausgang")
        c[dev] = sw
    else:
        c.pop(dev, None)
    set_setting("nuki_opener", c)
    return {"opener": sw or ""}


def _state(dev):
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    return json.loads((r and r["status"]) or "{}").get("state")


def _opener_ready(dev):
    """Zugeordneter, erreichbarer Tueroeffner oder None."""
    sw = openers().get(dev)
    if not sw:
        return None
    s = q("SELECT online FROM devices WHERE id=?", (sw,), one=True)
    if not s or not s["online"]:
        print(f"Nuki {dev}: Türöffner {sw} nicht erreichbar – Schloss öffnet selbst", flush=True)
        return None
    return sw


def _strike(dev, sw):
    """Tueroeffner ausloesen. False = hat nicht geklappt."""
    s = q("SELECT comp, push FROM devices WHERE id=?", (sw,), one=True)
    try:
        import anwesenheit
        anwesenheit.mark_cmd(sw)
    except Exception:
        pass
    try:                                          # toggle_after: das Geraet schaltet selbst ab, auch ohne Cloud
        BUS.rpc(sw, "Switch.Set", {"id": int(s["comp"].split(":")[1]), "on": True,
                                   "toggle_after": float(s["push"] or STRIKE_S)})
    except Exception as e:
        print(f"Nuki {dev}: Türöffner {sw}: {e} – Schloss öffnet selbst", flush=True)
        return False
    print(f"Nuki {dev}: Öffnen über Türöffner {sw}", flush=True)
    return True


def _strike_after(dev, nid):
    """Schloss meldet „aufgeschlossen“ (eigener Thread, weil der Befehl auf die Antwort des Shelly wartet)."""
    sw = _opener_ready(dev)
    if not sw or not _strike(dev, sw):
        _publish(nid, "unlatch", AUTO_TTL)


def _on_state(dev, nid, v):
    """Live-Zustand: nach dem Aufschliessen den Tueroeffner ausloesen – nur innerhalb der Frist, nie verspaetet."""
    if v not in UNLOCKED:
        return
    until = _then_strike.pop(dev, None)
    if not until or v == 5:
        return
    if time.time() > until:
        print(f"Nuki {dev}: zu spät aufgeschlossen – Türöffner löst nicht mehr aus", flush=True)
        return
    threading.Thread(target=_strike_after, args=(dev, nid), daemon=True).start()


def command(dev, action, ttl=None):
    """Schlossbefehl senden (QoS 2, ohne retain). ttl: so viele Sekunden gilt der Befehl – kommt das Schloss
    (schlaeft, WLAN weg) nicht in dieser Zeit dran, wird er verworfen und nicht nachgeholt. Der Broker bekommt
    die Zeit als Ablaufzeit (MQTT 5) mit und stellt den Befehl danach auch selbst nicht mehr zu.
    Ohne ttl (Bedienung von Hand) gilt PENDING_MAX, aus Regeln/Zeitplaenen AUTO_TTL."""
    if action not in CMD:
        raise ValueError("Unbekannter Befehl")
    r = q("SELECT info, online FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        raise ValueError("Unbekanntes Schloss")
    nid = json.loads(r["info"] or "{}").get("nuki_id") or dev[len("nuki-"):].upper()
    if not BUS or not BUS.connected:
        raise RuntimeError("Broker nicht verbunden")
    ttl = PENDING_MAX if not ttl else max(3, min(PENDING_MAX, int(ttl)))
    via = None
    _then_strike.pop(dev, None)                   # ein neuer Befehl ersetzt ein wartendes Oeffnen
    doorguard.cancel(dev)                         # … und ein Abschliessen, das auf die offene Tuer wartet
    if action == "unlatch":
        sw, now = _opener_ready(dev), _state(dev)
        if sw and now in UNLOCKED and _strike(dev, sw):
            return {"sent": action, "ttl": 0, "via": "opener"}
        if sw and now in UNLOCK_FIRST:            # abgeschlossen: nur aufschliessen, die Falle zieht der Tueroeffner
            _then_strike[dev] = time.time() + min(STRIKE_HAND, ttl + STRIKE_MOTOR)
            action, via, ttl = "unlock", "unlock_opener", min(ttl, STRIKE_HAND)
    _publish(nid, action, ttl)
    st = json.loads((q("SELECT status FROM devices WHERE id=?", (dev,), one=True) or {"status": "{}"})["status"] or "{}")
    asleep = st.get("connected") is False or not r["online"]
    # Immer merken, bis das Schloss mit commandResponse bestaetigt: Schlaeft es (auch wenn der Broker die Trennung
    # noch nicht bemerkt hat, Last Will kommt erst nach dem Keepalive), wird beim Wiederverbinden nachgesendet –
    # aber nur innerhalb von ttl.
    _pending[dev] = {"nid": nid, "action": action, "ts": time.time(), "ttl": ttl, "resend": False}
    _last_cmd[dev] = (action, time.time(), asleep)
    print(f"Nuki {dev}: Befehl {action} gesendet (gilt {ttl} s)"
          + (" – schläft, wird beim Aufwachen nachgesendet" if asleep else ""), flush=True)
    return {"sent": action, "ttl": ttl, **({"queued": True} if asleep else {}), **({"via": via} if via else {})}


def _publish(nid, action, secs):
    """Befehl an den Broker: QoS 2, mit Ablaufzeit (Message Expiry, MQTT 5), damit ein schlafendes Schloss ihn
    nach dem Aufwachen nicht mehr ausfuehrt, wenn er zu alt ist."""
    props = None
    if getattr(BUS, "v5", False):
        from paho.mqtt.packettypes import PacketTypes
        from paho.mqtt.properties import Properties
        props = Properties(PacketTypes.PUBLISH)
        props.MessageExpiryInterval = max(1, int(secs))
    BUS.c.publish(f"nuki/{nid}/lockAction", str(CMD[action]), qos=2, retain=False, properties=props)


def drop_pending(dev, why):
    """Offenen Befehl verwerfen (nicht nachsenden)."""
    p = _pending.pop(dev, None)
    if p:
        _last_cmd.pop(dev, None)
        print(f"Nuki {dev}: Befehl {p['action']} verworfen – {why}", flush=True)


def _flush_later(dev):
    """Schloss ist wieder da. Der Broker stellt einen gemerkten Befehl (QoS 2) meist selbst zu – erst nachsenden,
    wenn nach RESEND_WAIT noch keine Bestaetigung kam. Sonst kommt er doppelt an (Antwort 69 „beschaeftigt“,
    beim Oeffnen schlimmstenfalls zweimal)."""
    p = _pending.get(dev)
    if not p or p["resend"]:                    # nichts offen oder Nachsenden schon geplant
        return
    if time.time() - p["ts"] + RESEND_WAIT > p["ttl"]:
        _pending.pop(dev, None)                 # Nachsenden kaeme zu spaet; der Broker verwirft ihn nach ttl selbst
        print(f"Nuki {dev}: Befehl {p['action']} wird nicht nachgesendet – gilt nur {p['ttl']} s", flush=True)
        return
    p["resend"] = True
    t = threading.Timer(RESEND_WAIT, _flush, args=(dev, p["ts"]))
    t.daemon = True
    t.start()


def _flush(dev, ts=None):
    p = _pending.get(dev)
    if not p or (ts is not None and p["ts"] != ts):
        return                                    # inzwischen bestaetigt oder neuer Befehl
    _pending.pop(dev, None)
    left = p["ttl"] - (time.time() - p["ts"])
    if left < 1:
        _last_cmd.pop(dev, None)
        print(f"Nuki {dev}: Befehl {p['action']} verworfen – älter als {p['ttl']} s, wird nicht nachgeholt", flush=True)
        return
    if not BUS or not BUS.connected:
        return
    print(f"Nuki {dev}: Befehl {p['action']} nachgesendet ({round(time.time() - p['ts'], 1)} s nach dem ersten Versuch,"
          f" gilt noch {int(left)} s)", flush=True)
    _publish(p["nid"], p["action"], left)


def forget(dev):
    """Retained Nachrichten eines geloeschten Schlosses beim Broker entfernen."""
    if not dev.startswith("nuki-") or not BUS or not BUS.connected:
        return 0
    r = q("SELECT info FROM devices WHERE id=?", (dev,), one=True)
    nid = (json.loads(r["info"] or "{}").get("nuki_id") if r else None) or dev[len("nuki-"):].upper()
    topics = set(_topics.pop(dev, set())) | {f"nuki/{nid}/{k}" for k in (
        "deviceType", "name", "firmware", "mode", "state", "batteryCritical", "batteryChargeState", "batteryCharging",
        "keypadBatteryCritical", "doorsensorState", "doorsensorBatteryCritical", "ringactionTimestamp",
        "serverConnected", "timestamp", "connected", "commandResponse", "lockActionEvent")}
    for t in topics:
        BUS.c.publish(t, b"", retain=True)
    return len(topics)


def start(bus_obj):
    global BUS
    BUS = bus_obj
    doorguard.start(bus_obj)
