# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Bei offener Tuer nicht abschliessen.

Zeitplaene, Regeln und das Nachholen (doorcatch) schicken „abschliessen“ nicht direkt ans Schloss, sondern ueber
lock(): Meldet die Tuer „offen“, wartet der Befehl und geht raus, sobald die Tuer SETTLE Sekunden am Stueck zu ist,
laengstens MAX_WAIT. Von Hand (App, Tafel, Sprache) wird sofort abgeschlossen, das ersetzt ein Warten.

Woher „Tuer offen“ kommt, ist je Schloss einstellbar (Einstellung nuki_door = {schloss: {src, open_on}}):
- ""                 Tuersensor des Schlosses (Standard)
- "off"              nicht pruefen
- "<geraet>"         Kontakt eines anderen Geraets (BLU Door/Window, FRITZ!DECT, Zigbee …)
- "<geraet>|input:N" Eingang eines Shelly/RiffOS-Geraets im Schaltermodus, wird im Moment der Pruefung abgefragt.
                     open_on: true = Eingang an heisst Tuer offen.
Ist ein anderer Kontakt nicht erreichbar, gilt der Tuersensor des Schlosses. Weiss auch der nichts, wird
abgeschlossen wie bisher.

Der Tuersensor des Nuki kommt ueber dessen WLAN-Verbindung und kann eine Minute nachhaengen. Ganz ausschliessen
laesst sich ein Abschliessen bei offener Tuer damit nicht – dann kommt wenigstens eine Meldung (on_lock_state).
"""
import json
import threading
import time

from core import alert, dev_name, q, set_setting, setting

BUS = None
KEY = "nuki_door"
WAIT_KEY = "nuki_lock_wait"           # ueberlebt einen Neustart: {schloss: {ts, ttl, why}}
SETTLE = 20                           # s: so lange muss die Tuer zu sein, bevor nachtraeglich abgeschlossen wird
MAX_WAIT = 6 * 3600                   # s: danach wird nicht mehr abgeschlossen (Meldung)
LOCKED = 1                            # nuki.STATE
_closed = {}                          # schloss -> Zeitpunkt, seit dem die Tuer beim Warten zu ist
_lk = threading.RLock()


# ======================= Einstellung =======================
def cfg(dev):
    c = setting(KEY, {})
    c = (c if isinstance(c, dict) else {}).get(dev) or {}
    return {"src": str(c.get("src") or ""), "open_on": bool(c.get("open_on"))}


def save(dev, d):
    src = str(d.get("src") or "")
    if src and src != "off":
        base, _, inp = src.partition("|")
        r = q("SELECT status FROM devices WHERE id=?", (base,), one=True)
        if not r or base == dev:
            raise ValueError("Unbekannter Kontakt")
        if inp:
            if not inp.startswith("input:") or not inp[6:].isdigit():
                raise ValueError("Unbekannter Eingang")
            try:
                st = _input(src)
            except Exception as e:
                raise ValueError(f"Eingang nicht abfragbar: {e}")
            if st is None:
                raise ValueError("Der Eingang steht auf Taster – am Gerät auf Schalter umstellen")
        elif "contact" not in json.loads(r["status"] or "{}"):
            raise ValueError("Das Gerät hat keinen Kontakt")
    c = setting(KEY, {})
    c = c if isinstance(c, dict) else {}
    if src:
        c[dev] = {"src": src, "open_on": bool(d.get("open_on"))}
    else:
        c.pop(dev, None)
    set_setting(KEY, c)
    return view(dev)


def view(dev):
    w = _waits().get(dev)
    return {**cfg(dev), "open": is_open(dev), "waiting": w["ts"] if w else None}


# ======================= Tuer offen? =======================
def _status(dev):
    r = q("SELECT status, online FROM devices WHERE id=?", (dev,), one=True)
    return (json.loads(r["status"] or "{}"), bool(r["online"])) if r else ({}, False)


def _own(dev):
    """Tuersensor des Schlosses: True offen, False zu, None unbekannt/deaktiviert."""
    return {3: True, 2: False}.get(_status(dev)[0].get("door"))


def _input(src):
    base, _, inp = src.partition("|")
    v = (BUS.rpc(base, "Input.GetStatus", {"id": int(inp[6:])}, timeout=4) or {}).get("state")
    return v if isinstance(v, bool) else None


def is_open(dev):
    """True offen, False zu, None unbekannt oder Pruefung abgeschaltet."""
    c = cfg(dev)
    src = c["src"]
    if src == "off":
        return None
    if src:
        try:
            if "|" in src:
                v = _input(src)
                if v is not None:
                    return v == c["open_on"]
            else:
                st, online = _status(src)
                if online and isinstance(st.get("contact"), bool):
                    return st["contact"]
        except Exception as e:
            print(f"Tür {dev}: Kontakt {src} nicht abfragbar ({e}) – Türsensor des Schlosses gilt", flush=True)
    return _own(dev)


# ======================= Abschliessen =======================
def _waits():
    w = setting(WAIT_KEY, {})
    return w if isinstance(w, dict) else {}


def waiting(dev):
    return dev in _waits()


def cancel(dev):
    """Wartendes Abschliessen verwerfen (neuer Befehl ans Schloss)."""
    with _lk:
        _closed.pop(dev, None)
        w = _waits()
        if w.pop(dev, None) is not None:
            set_setting(WAIT_KEY, w)
            print(f"Tür {dev}: wartendes Abschließen verworfen", flush=True)


def lock(dev, ttl, why=""):
    """Abschliessen aus Zeitplan, Regel oder Nachholen. True = Befehl gesendet, False = wartet auf die Tuer."""
    import nuki
    if is_open(dev) is not True:
        nuki.command(dev, "lock", ttl)
        return True
    with _lk:
        w = _waits()
        new = dev not in w
        w[dev] = {"ts": time.time(), "ttl": ttl, "why": why}
        set_setting(WAIT_KEY, w)
        _closed.pop(dev, None)
    if new:
        alert(dev, "lock", f"{dev_name(dev)} ist offen – wird abgeschlossen, sobald sie zu ist" + (f" ({why})" if why else ""))
    return False


def tick():
    """Aus engine.loop (alle 15 s): wartende Befehle ausfuehren, sobald die Tuer lange genug zu ist."""
    import nuki
    for dev, w in _waits().items():
        try:
            now = time.time()
            st, _ = _status(dev)
            if not st or st.get("state") == LOCKED and is_open(dev) is False:
                cancel(dev)                        # Schloss geloescht oder schon von Hand abgeschlossen
                continue
            if now - float(w.get("ts") or 0) > MAX_WAIT:
                cancel(dev)
                alert(dev, "lock", f"{dev_name(dev)} wurde nicht abgeschlossen – sie war {MAX_WAIT // 3600} Stunden offen")
                continue
            if is_open(dev) is not False:          # offen oder unbekannt: weiter warten
                _closed.pop(dev, None)
                continue
            if now - _closed.setdefault(dev, now) < SETTLE:
                continue
            nuki.command(dev, "lock", w.get("ttl"))   # verwirft das Warten selbst (cancel)
        except Exception as e:
            print(f"Tür {dev}: Abschließen nach dem Schließen: {e}", flush=True)


def on_lock_state(dev):
    """Schloss meldet live „abgeschlossen“: Steht die Tuer dabei offen, melden."""
    if is_open(dev) is True:
        alert(dev, "lock", f"{dev_name(dev)} hat bei offener Tür abgeschlossen – der Riegel ist draußen")


def start(bus):
    global BUS
    BUS = bus
