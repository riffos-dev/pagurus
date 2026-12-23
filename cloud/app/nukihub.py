# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Schlossbefehle per Bluetooth ueber einen ESP32 mit Nuki Hub (https://github.com/technyon/nuki_hub).

Das WLAN des Smart Lock 3.0 Pro laesst Befehle teils minutenlang liegen, obwohl es verbunden aussieht. Ein ESP32 in
Tuernaehe schickt sie dagegen per Bluetooth. Zustand, Tuer und Batterie kommen weiter ueber nuki.py vom Schloss.

Topics (Wurzel in Nuki Hub einstellbar, Standard nukihub):
  <wurzel>/maintenance/mqttConnectionState  online|offline (retained, Last Will)
  <wurzel>/lock/action                      Befehl; Antwort im selben Topic: ack|denied|error|ignored|unknown_action
  <wurzel>/lock/commandResult               Ergebnis JEDES Versuchs (retained): success|failed|timeOut|…
  <wurzel>/lock/retry                       „failed“ = alle Versuche gescheitert

Antwortet der ESP32 nicht oder meldet er einen Fehler, geht der Befehl ueber das WLAN des Schlosses (Rueckfall).
Einstellung nuki_ble: {geraet: wurzel}. Ohne Eintrag bleibt alles beim WLAN-Weg.
"""
import re
import threading
import time

from core import q, set_setting, setting

ACTIONS = {"unlock": "unlock", "lock": "lock", "unlatch": "unlatch", "lockngo": "lockNgo",
           "lockngo_unlatch": "lockNgoUnlatch", "full_lock": "fullLock"}
REFUSED = ("denied", "error", "ignored", "unknown_action")
KEYS = ("maintenance/mqttConnectionState", "lock/action", "lock/commandResult", "lock/retry", "lock/rssi")
ACK_WAIT = 3                 # s: so lange darf die Annahme durch den ESP32 dauern
DONE_WAIT = 20               # s: so lange darf der Bluetooth-Befehl samt Wiederholungen dauern
HUBS = {}                    # wurzel -> {"online": bool, "rssi": int}
_ack = {}                    # geraet -> Zeitstempel des angenommenen Befehls


def subscriptions():
    return [("+/" + k, 0) for k in KEYS]


def matches(topic):
    return topic.partition("/")[2] in KEYS


def cfg():
    c = setting("nuki_ble", {})
    return c if isinstance(c, dict) else {}


def save(dev, root):
    """Bluetooth-Weg fuer ein Schloss einschalten (root) oder ausschalten (leer)."""
    root = str(root or "").strip().strip("/")
    if root and not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", root):
        raise ValueError("Ungültiger MQTT-Pfad")
    c = cfg()
    if root in [r for d, r in c.items() if d != dev]:
        raise ValueError("Dieser ESP32 bedient schon ein anderes Schloss")
    if root:
        c[dev] = root
    else:
        c.pop(dev, None)
    set_setting("nuki_ble", c)
    refresh()
    return {"root": root}


def refresh():
    """Zustand des ESP32 in die Karte des Schlosses schreiben. Noch nicht zugeordnete ESP32 werden angeboten."""
    import bus
    c = cfg()
    free = next((r for r in HUBS if r not in c.values()), None)
    for r in q("SELECT id FROM devices WHERE comp='lock:0' AND id LIKE 'nuki-%'"):
        root = c.get(r["id"])
        h = HUBS.get(root or free) or {}
        ble = {"on": bool(root), "root": root or free, "online": bool(h.get("online")), "rssi": h.get("rssi")} \
            if root or free else None
        bus.set_status(r["id"], "lock:0", {"ble": ble}, merge=True, live=False)


def route(dev):
    """Wurzel des ESP32, wenn Befehle fuer dieses Schloss jetzt per Bluetooth gehen sollen, sonst None."""
    root = cfg().get(dev)
    return root if root and HUBS.get(root, {}).get("online") else None


def send(dev, root, action, ts, ttl):
    """Befehl an den ESP32. Die Ablaufzeit ist kurz, damit er ihn nach dem Rueckfall nicht doch noch ausfuehrt."""
    import nuki
    _ack.pop(dev, None)
    nuki.publish(f"{root}/lock/action", ACTIONS[action], min(ACK_WAIT, ttl))
    for wait, why in ((ACK_WAIT, "ESP32 antwortet nicht"), (DONE_WAIT, "Bluetooth zu langsam")):
        t = threading.Timer(wait, _check, args=(dev, ts, why, wait == ACK_WAIT))
        t.daemon = True
        t.start()


def _check(dev, ts, why, only_unacked):
    import nuki
    if only_unacked and _ack.get(dev) == ts:
        return
    nuki.ble_failed(dev, why, ts)


def on_msg(topic, payload, retained):
    import nuki
    root, _, key = topic.partition("/")
    v = payload.decode("utf-8", "replace").strip()
    if key == "maintenance/mqttConnectionState":
        h = HUBS.setdefault(root, {})
        on = v == "online"
        if h.get("online") != on:
            h["online"] = on
            print(f"Nuki Hub {root}: {'verbunden' if on else 'getrennt'}", flush=True)
            refresh()
        return
    if root not in HUBS:
        return
    if key == "lock/rssi":
        try:
            n = int(v)
        except ValueError:
            return
        h = HUBS[root]
        if h.get("rssi") is None or time.time() - h.get("rssi_ts", 0) > 60:
            h.update(rssi=n, rssi_ts=time.time())
            refresh()
        return
    dev = next((d for d, r in cfg().items() if r == root), None)
    if retained or not dev:                       # alte Ergebnisse vom Broker sind keine Antwort
        return
    if key == "lock/action":
        if v == "ack":
            ts = nuki.ble_pending(dev)
            if ts:
                _ack[dev] = ts
        elif v in REFUSED:
            nuki.ble_failed(dev, f"ESP32 meldet „{v}“")
    elif key == "lock/commandResult" and v == "success":
        nuki.ble_done(dev)
    elif key == "lock/retry" and v == "failed":
        nuki.ble_failed(dev, "Bluetooth-Verbindung zum Schloss gescheitert")
