# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Rauchmelder mit Original-Firmware (Shelly Plus Smoke und Nachfolger, Komponente smoke:<n>) per MQTT.

Der Melder laeuft auf Batterie und schlaeft fast immer. Er wacht auf
  - alle wakeup_period Sekunden (Standard 24 h, steht in sys),
  - bei Rauch und beim Probealarm (Taste 3 s),
  - per Taste (3x kurz = Einrichtungsmodus fuer 2 min),
verbindet sich kurz mit MQTT (<id>/online true, NotifyFullStatus, status/…) und schlaeft wieder (<id>/online false).
Waehrend eines Alarms bleibt er wach; nur dann geht Smoke.Mute.

„online“ heisst hier deshalb: meldet sich im erwarteten Rhythmus. Das Abmelden zum Schlafen ist kein Ausfall.
Erst wenn der Melder laenger als wakeup_period + SMOKE_GRACE nichts geschickt hat, gilt er als offline und es kommt
eine Meldung (Batterie leer, WLAN weg, abgenommen). Rauchalarm geht immer als Push (Art „smoke“, Prioritaet 5).

Ereignisse fuer Regeln: Ausloeser „Rauchalarm“ (type smoke, ein bestimmter oder jeder Melder, state alarm/clear/test)
und am Geraet (type event) smoke, smoke_off, smoke_test, muted, battery_low.
"""
import json
import os
import threading
import time

import history
from core import alert, dev_name, q

BUS = None                     # bus.BUS, wird von bus.py gesetzt
WAKE_DEFAULT = 86400           # s, Plus Smoke meldet sich ab Werk einmal am Tag
GRACE = int(os.environ.get("SMOKE_GRACE", str(3 * 3600)))   # s Spielraum, bevor „meldet sich nicht mehr“
ID_PREFIXES = ("shellyplussmoke-", "shellysmoke-", "shellysmokeg3-", "shellysmokeg4-")
BAT_LOW = 20                   # %: Warnung
BAT_OK = 30                    # %: Warnung wieder scharf (neue Batterie)
CAUSES = {"button": "Taste", "periodic": "Rhythmus", "alarm": "Alarm", "status_update": "Meldung",
          "ext_power": "Netzteil", "poweron": "Batterie eingelegt", "software_restart": "Neustart"}
_full = {}                     # dev -> Zeit des letzten vollstaendigen Status (NotifyFullStatus)


def is_smoke(dev, comp=None):
    """Rauchmelder? Erkennt die Zeile (comp smoke:<n>) oder das MQTT-Praefix ab Werk (shellyplussmoke-…)."""
    if (comp or "").startswith("smoke:") or str(dev).startswith(ID_PREFIXES):
        return True
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    return bool(r and (r["comp"] or "").startswith("smoke:"))


def _row(dev):
    r = q("SELECT comp, status, online FROM devices WHERE id=?", (dev,), one=True)
    return r, (json.loads(r["status"] or "{}") if r else {})


def _save(dev, st, comp=None):
    """Status speichern, ohne set_status (keine Energie-/Leistungsbuchung, eigene Regeln)."""
    from bus import ensure
    ensure(dev)
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    cur = r["comp"] if r else None
    q("UPDATE devices SET status=?, comp=? WHERE id=?",
      (json.dumps(st), comp or (cur if (cur or "").startswith("smoke:") else "smoke:0"), dev))


def _where(dev):
    r = q("SELECT room FROM devices WHERE id=?", (dev,), one=True)
    return f" ({r['room']})" if r and r["room"] else ""


def _rules(dev, comp, ev, state, why):
    import engine
    engine.on_event(dev, comp, ev)
    engine.on_smoke(dev, state, why)


# ======================= Meldungen vom Melder =======================
def status(dev, comp, d, live=True):
    """status/<comp> bzw. Teil eines NotifyStatus/NotifyFullStatus: smoke:<n>, devicepower:<n>, sys."""
    if not isinstance(d, dict):
        return
    if comp.startswith("smoke:"):
        _smoke(dev, comp, d, live)
    elif comp.startswith("devicepower:"):
        _power(dev, d, live)
    elif comp == "sys":
        _sys(dev, d)


def full(dev):
    """NotifyFullStatus angekommen (Melder ist gerade aufgewacht)."""
    _full[dev] = time.time()


def _smoke(dev, comp, d, live):
    _r, st = _row(dev)
    was = bool(st.get("alarm"))
    if "alarm" in d:
        st["alarm"] = bool(d["alarm"])
    if "mute" in d:
        st["mute"] = bool(d["mute"])
    st["smoke_ts"] = time.time() if live else st.get("smoke_ts")
    _save(dev, st, comp)
    if not live or "alarm" not in d:
        return
    now = bool(d["alarm"])
    history.state(dev, "smoke", 1 if now else 0)          # Verlauf: Zeitleiste Rauch
    if now and not was:
        _alarm_on(dev, comp, st)
    elif was and not now:
        _alarm_off(dev, comp, st)


def _alarm_on(dev, comp, st):
    st.update(alarm=True, alarm_ts=time.time(), mute=bool(st.get("mute")))
    _save(dev, st, comp)
    name = dev_name(dev)
    print(f"RAUCHALARM {dev} ({name})", flush=True)
    alert(dev, "smoke", f"🔥 Rauchalarm: {name}{_where(dev)}", prio=5)
    _rules(dev, comp, "smoke", "alarm", f"Rauch: {name}")


def _alarm_off(dev, comp, st):
    st.update(alarm=False, mute=False, clear_ts=time.time())
    _save(dev, st, comp)
    name = dev_name(dev)
    print(f"Rauchalarm vorbei {dev} ({name})", flush=True)
    alert(dev, "smoke", f"Rauchalarm vorbei: {name}{_where(dev)}", prio=4)
    _rules(dev, comp, "smoke_off", "clear", f"Rauchalarm vorbei: {name}")


def _power(dev, d, live):
    _r, st = _row(dev)
    b = d.get("battery") or {}
    if b.get("percent") is not None:
        st["battery"] = b["percent"]
    if b.get("V") is not None:
        st["battery_V"] = b["V"]
    if isinstance(d.get("external"), dict):
        st["ext_power"] = bool(d["external"].get("present"))
    p = st.get("battery")
    if live and isinstance(p, (int, float)):
        history.value(dev, "battery", p)
        if p <= BAT_LOW and not st.get("bat_warned"):
            st["bat_warned"] = True
            alert(dev, "battery", f"{dev_name(dev)}: Batterie schwach ({p:.0f} %) – Rauchmelder-Batterie (CR123A) tauschen")
            import engine
            engine.on_event(dev, "devicepower:0", "battery_low")
        elif p >= BAT_OK and st.get("bat_warned"):
            st["bat_warned"] = False
    _save(dev, st)


def _sys(dev, d):
    _r, st = _row(dev)
    if d.get("wakeup_period"):
        st["wakeup_period"] = int(d["wakeup_period"])
    wr = d.get("wakeup_reason")
    if isinstance(wr, dict) and wr.get("cause"):
        st["wake_cause"] = wr.get("cause")
    _save(dev, st)


def event(dev, comp, ev):
    """NotifyEvent einer smoke:<n>-Komponente (alarm, alarm_off, alarm_test, mute …)."""
    ev = str(ev or "")
    base = ev.split(".")[-1]
    if base in ("alarm", "alarm_on", "smoke"):
        _smoke(dev, comp, {"alarm": True}, True)
    elif base in ("alarm_off", "clear", "smoke_off"):
        _smoke(dev, comp, {"alarm": False}, True)
    elif base in ("alarm_test", "test", "smoke_test"):
        _r, st = _row(dev)
        st["test_ts"] = time.time()
        _save(dev, st, comp)
        name = dev_name(dev)
        alert(dev, "smoke_test", f"Probealarm: {name}{_where(dev)}")
        _rules(dev, comp, "smoke_test", "test", f"Probealarm: {name}")
    elif base in ("mute", "muted", "alarm_muted"):
        _r, st = _row(dev)
        st["mute"] = True
        _save(dev, st, comp)
        import engine
        engine.on_event(dev, comp, "muted")
    else:
        import engine
        engine.on_event(dev, comp, ev)


def online(dev, on, retained=False):
    """<id>/online: true = aufgewacht, false = schlaeft (kein Ausfall)."""
    from bus import seen
    _r, st = _row(dev)
    if on:
        st.update(awake=True, wake_ts=time.time() if not retained else st.get("wake_ts"))
        _save(dev, st)
        if not retained:
            seen(dev, online=True)
            threading.Thread(target=_after_wake, args=(dev,), daemon=True).start()
    else:
        st.update(awake=False, sleep_ts=time.time() if not retained else st.get("sleep_ts"))
        _save(dev, st)


def _after_wake(dev):
    """Solange der Melder wach ist: kam kein NotifyFullStatus (RPC-Benachrichtigungen aus), den Status selbst holen;
    einmal am Tag die Konfiguration sichern."""
    t0 = time.time()
    time.sleep(3)
    if not BUS:
        return
    if _full.get(dev, 0) < t0:
        try:
            st = BUS.rpc(dev, "Shelly.GetStatus", timeout=4) or {}
        except Exception:
            st = {}
        for k, v in st.items():
            if k == "wifi" and isinstance(v, dict) and v.get("sta_ip"):
                from bus import set_ip
                set_ip(dev, v["sta_ip"])
            status(dev, k, v)
    last = q("SELECT MAX(ts) AS t FROM backups WHERE dev=?", (dev,), one=True)
    if last and last["t"] and time.time() - last["t"] < 20 * 3600:
        return
    try:
        import engine
        engine.backup_device(dev)          # einmal am Tag, solange wach (die naechtliche Sicherung erreicht ihn nicht)
    except Exception as e:
        print(f"Sicherung {dev}: {e}", flush=True)


def mute(dev):
    """Alarm am Melder stummschalten. Geht nur, solange er wach ist (waehrend eines Alarms)."""
    r, st = _row(dev)
    if not r:
        raise RuntimeError("Unbekanntes Gerät")
    cid = int((r["comp"] or "smoke:0").split(":")[1] or 0)
    try:
        res = BUS.rpc(dev, "Smoke.Mute", {"id": cid}, timeout=8)
    except TimeoutError:
        raise RuntimeError(f"{dev_name(dev)} schläft – stummschalten geht nur während eines Alarms "
                           "(dann ist der Melder wach) oder direkt am Melder (Taste kurz drücken).")
    st["mute"] = True
    _save(dev, st)
    return res


# ======================= Ueberwachung (Watchdog) =======================
def period(st):
    try:
        return max(600, int(st.get("wakeup_period") or WAKE_DEFAULT))
    except Exception:
        return WAKE_DEFAULT


def check():
    """Alle 20 s aus dem Watchdog: Melder, die ihren Rhythmus verpassen, als offline melden – und umgekehrt."""
    import engine
    now = time.time()
    for r in q("SELECT id, online, last_seen, first_seen, off_alerted, hidden, status FROM devices "
               "WHERE comp LIKE 'smoke:%'"):
        st = json.loads(r["status"] or "{}")
        last = r["last_seen"] or 0
        due = period(st) + GRACE
        if now - (last or r["first_seen"] or now) > due:
            if r["online"] or not r["off_alerted"]:
                q("UPDATE devices SET online=0, off_since=COALESCE(off_since, ?), off_alerted=1 WHERE id=?",
                  (last or now, r["id"]))
                if not r["hidden"]:
                    h = (now - last) / 3600 if last else 0
                    alert(r["id"], "offline",
                          f"Rauchmelder {dev_name(r['id'])} meldet sich nicht mehr"
                          + (f" (seit {h:.0f} h)" if last else "") + " – Batterie, WLAN und Montage prüfen", prio=5)
                engine.on_online(r["id"], False)
        elif not r["online"] and last and now - last <= due:
            q("UPDATE devices SET online=1, off_since=NULL, off_alerted=0 WHERE id=?", (r["id"],))   # schlaeft nur


def view(dev):
    """Fuer die Matter-Bridge und Apps: kurzer Zustand."""
    r, st = _row(dev)
    if not r:
        return None
    return {"alarm": bool(st.get("alarm")), "mute": bool(st.get("mute")), "battery": st.get("battery"),
            "awake": bool(st.get("awake")), "test": bool(st.get("test_ts") and time.time() - st["test_ts"] < 60),
            "online": bool(r["online"])}
