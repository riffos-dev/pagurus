# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Verpasste Tuer-Zeitplaene nachholen.

Laeuft genau zur Zeit eines Schloss-Zeitplans (z. B. Haustuer 23:00 abschliessen, 06:00 aufschliessen) ein
Cloud-Update, ein Neustart oder stand der Rechner, fiel der Befehl bisher aus. Nach dem Start (und nach einer
Pause der Automatik) prueft die Cloud deshalb, welche Schloss-Zeitplaene in der Ausfallzeit faellig waren, und
holt je Schloss nur den letzten davon nach – am aktuellen Zustand geprueft:

- Abschliessen: nur wenn das Schloss nicht schon abgeschlossen ist, bis door_catchup.lock_min nach der Zeit.
- Aufschliessen: nur wenn es abgeschlossen ist, der Zustand seit vor dem Ausfall unveraendert ist (sonst hat
  jemand in der Zwischenzeit von Hand bedient) und hoechstens door_catchup.unlock_min nach der Zeit.
- Oeffnen (Falle ziehen) und Szenen werden nie nachgeholt. „Nur wenn …“ (Anwesenheit) gilt wie sonst.
0 Minuten schaltet die jeweilige Richtung ab. Jedes Nachholen kommt als Meldung.
"""
import json
import threading
import time
from datetime import timedelta

from core import alert, dev_name, now_local, q, set_setting, setting

ALIVE_KEY = "engine_alive"            # letzter Lebenszeichen-Zeitpunkt der Automatik (Unix-Zeit)
ALIVE_EVERY = 60                      # s zwischen zwei Lebenszeichen
GAP = 10 * 60                         # so lange Pause der Automatik gilt als Ausfall (= Zeitfenster der Zeitplaene)
DEFAULTS = {"lock_min": 360, "unlock_min": 30}
MAX_MIN = 24 * 60
LOCK_ACT = {"off": "lock", "lock": "lock", "on": "unlock", "unlock": "unlock"}
LOCKED = 1                            # nuki.STATE: abgeschlossen
CHECK_AFTER = 90                      # s nach dem Nachholen pruefen, ob das Schloss ausgefuehrt hat

_snap = {}                            # dev -> Schloss-Zustand aus der Datenbank vor dem Start (vor dem Broker)
_last_alive = 0.0


def cfg():
    c = dict(DEFAULTS)
    c.update(setting("door_catchup", {}) or {})
    for k in DEFAULTS:
        try:
            c[k] = max(0, min(MAX_MIN, int(float(c[k]))))
        except (TypeError, ValueError):
            c[k] = DEFAULTS[k]
    return {k: c[k] for k in DEFAULTS}


def save(d):
    c = cfg()
    for k in DEFAULTS:
        if k in d:
            try:
                c[k] = max(0, min(MAX_MIN, int(float(d[k]))))
            except (TypeError, ValueError):
                raise ValueError("Minuten (0–1440)")
    set_setting("door_catchup", c)
    return view()


def view():
    return {**cfg(), "last": setting("door_catchup_last")}


def snapshot():
    """Vor dem Verbinden mit dem Broker aufrufen: Zustand der Schloesser, wie er vor dem Ausfall war."""
    for r in q("SELECT id, status FROM devices WHERE comp LIKE 'lock:%'"):
        try:
            _snap[r["id"]] = json.loads(r["status"] or "{}").get("state")
        except Exception:
            pass


def alive(force=False):
    """Lebenszeichen der Automatik (aus engine.loop). Liefert den vorigen Zeitpunkt."""
    global _last_alive
    now = time.time()
    prev = _last_alive or float(setting(ALIVE_KEY, 0) or 0)
    if force or now - _last_alive >= ALIVE_EVERY:
        _last_alive = now
        set_setting(ALIVE_KEY, now)
    return prev


def _lock_dev(target):
    if not (target or "").startswith("dev:"):
        return None
    dev = target[4:]
    r = q("SELECT comp FROM devices WHERE id=?", (dev,), one=True)
    return dev if r and (r["comp"] or "").startswith("lock:") else None


def missed(down_from, now=None):
    """Je Schloss der letzte in der Ausfallzeit (nach down_from) faellige, noch nicht gelaufene Zeitplan:
    {dev: (zeit, zeitplan, befehl, zu_spaet)}. down_from None = unbekannt (erster Start): nur das Zeitfenster zaehlt."""
    import engine
    now = now or now_local()
    c = cfg()
    out = {}
    for s in q("SELECT * FROM schedules WHERE enabled=1"):
        dev = _lock_dev(s["target"])
        act = LOCK_ACT.get(str(s["action"] or "").partition("~")[0])
        if not dev or not act:
            continue
        win = c["lock_min" if act == "lock" else "unlock_min"]
        if not win:
            continue
        for back in (0, 1):                      # heute und gestern (23:00 verpasst, Start nach Mitternacht)
            day = (now - timedelta(days=back)).date()
            if not (s["days"] >> day.weekday()) & 1:
                continue
            try:
                t = engine.sched_time(s["time"], day)
            except Exception:
                t = None
            if t is None or t > now:
                continue
            late = now - t > timedelta(minutes=win)
            if late and not down_from:
                continue                         # ohne Lebenszeichen nicht sicher, ob die Cloud da lief
            if s["last_run"] == day.strftime("%Y-%m-%d"):
                continue                         # lief schon
            if down_from and t.timestamp() <= down_from:
                continue                         # da lief die Cloud noch – nicht verpasst (z. B. Anwesenheit)
            if dev not in out or t > out[dev][0]:
                out[dev] = (t, s, act, late)
            break
    return out


def run(down_from, why="Neustart"):
    """Verpasste Tuer-Zeitplaene pruefen und nachholen. Liefert Liste der Meldungen."""
    import doorguard
    import engine
    import nuki
    now = now_local()
    msgs = []
    c = cfg()
    for dev, (t, s, act, too_late) in missed(down_from, now).items():
        name = f"Zeitplan „{s['name'] or dev_name(dev)}“ ({t.strftime('%H:%M')})"
        q("UPDATE schedules SET last_run=? WHERE id=?", (t.strftime("%Y-%m-%d"), s["id"]))
        late = int((now - t).total_seconds() // 60)
        if too_late:
            lim = c["lock_min" if act == "lock" else "unlock_min"]
            msgs.append(f"{name}: verpasst ({why}), nicht nachgeholt – liegt {late} min zurück, Grenze {lim} min")
            continue
        cond = s["cond"] if "cond" in s.keys() else None
        if cond and not engine.presence_ok(json.loads(cond)):
            msgs.append(f"{name}: verpasst ({why}), nicht nachgeholt – Anwesenheit passt nicht")
            continue
        r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
        state = json.loads((r and r["status"]) or "{}").get("state")
        before = _snap.get(dev, state)
        if act == "lock" and state == LOCKED:
            print(f"Tür-Zeitplan: {name} verpasst, {dev_name(dev)} ist schon abgeschlossen", flush=True)
            continue
        if act == "unlock":
            if state != LOCKED:
                print(f"Tür-Zeitplan: {name} verpasst, {dev_name(dev)} ist nicht abgeschlossen", flush=True)
                continue
            if before != state:
                msgs.append(f"{name}: verpasst ({why}), nicht nachgeholt – Schloss wurde zwischendurch bedient")
                continue
        sent = True
        try:
            if act == "lock":
                sent = doorguard.lock(dev, nuki.PENDING_MAX, name)
            else:
                nuki.command(dev, act, engine.auto_ttl())
        except Exception as e:
            msgs.append(f"{name}: verpasst ({why}), Nachholen fehlgeschlagen: {e}")
            continue
        if not sent:                               # Tuer offen: doorguard schliesst ab, sobald sie zu ist, und meldet das
            continue
        txt = "abgeschlossen" if act == "lock" else "aufgeschlossen"
        msgs.append(f"{name}: verpasst ({why}), {late} min später nachgeholt – {dev_name(dev)} wird {txt}")
        tm = threading.Timer(CHECK_AFTER, _verify, args=(dev, act, name))
        tm.daemon = True
        tm.start()
    for m in msgs:
        print("Tür-Zeitplan:", m, flush=True)
        alert("cloud", "lock", m)
    if msgs:
        set_setting("door_catchup_last", {"ts": time.time(), "msgs": msgs})
    return msgs


def _verify(dev, act, name):
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    state = json.loads((r and r["status"]) or "{}").get("state")
    if (state == LOCKED) != (act == "lock"):
        alert("cloud", "lock", f"{name}: nachgeholt, aber {dev_name(dev)} ist noch "
              + ("nicht abgeschlossen" if act == "lock" else "abgeschlossen") + " – bitte prüfen")


def on_start(bus, wait=120, settle=5):
    """Beim Start der Automatik: auf den Broker warten (retained Zustaende der Schloesser), dann nachholen."""
    down_from = alive()
    t0 = time.time()
    while not getattr(bus, "connected", False) and time.time() - t0 < wait:
        time.sleep(1)
    time.sleep(settle)                         # retained Nachrichten (Schloss-Zustand) abwarten
    try:
        run(down_from or None, "Cloud-Neustart/Update")
    except Exception as e:
        print("Tür-Zeitplan nachholen:", e, flush=True)
    alive(force=True)
