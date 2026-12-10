# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Rollos versetzt fahren.

Zeitplaene, Regeln, Szenen und Beschattung fahren mehrere Rollos nicht gleichzeitig, sondern nacheinander im Abstand
von covers_stagger_s Sekunden (Standard 60, 0 = alle gleichzeitig). Die erste Fahrt startet sofort, wenn die letzte
versetzte Fahrt laenger als den Abstand her ist. Von Hand gilt das fuer mehrere Rollos auf einmal (Alle auf/zu, Raum,
Szene), wenn covers_stagger_manual an ist (Standard an); ein einzelnes Rollo von Hand faehrt immer sofort und nimmt
eine fuer dieses Rollo noch wartende Fahrt aus der Reihe.

Die Reihe lebt nur im Speicher: Ein Neustart der Cloud verwirft wartende Fahrten.
"""
import threading
import time

from core import alert, dev_name, setting

DEFAULT_S = 60
MAX_S = 900
_cv = threading.Condition()
_jobs = []                 # [{"dev", "fn", "why", "ts"}] in Reihenfolge
_last = [0.0]              # Start der letzten versetzten Fahrt
_tl = threading.local()    # .worker = True, solange der Arbeiter eine Fahrt ausfuehrt
_started = [False]


def gap():
    try:
        return max(0, min(MAX_S, int(float(setting("covers_stagger_s", DEFAULT_S)))))
    except (TypeError, ValueError):
        return DEFAULT_S


def manual_too():
    return bool(setting("covers_stagger_manual", True))


def in_worker():
    return bool(getattr(_tl, "worker", False))


def submit(dev, fn, why=""):
    """Fahrt einreihen. Ohne Abstand (0) sofort ausfuehren – Fehler gehen dann an den Aufrufer.
    Eine noch wartende Fahrt desselben Rollos wird ersetzt (der neueste Befehl gilt)."""
    if gap() <= 0:
        fn()
        return False
    with _cv:
        old = next((i for i, j in enumerate(_jobs) if j["dev"] == dev), None)
        job = {"dev": dev, "fn": fn, "why": why, "ts": time.time()}
        if old is None:
            _jobs.append(job)
        else:
            _jobs[old] = job                   # Platz in der Reihe behalten
        if not _started[0]:
            _started[0] = True
            threading.Thread(target=_worker, daemon=True, name="coverq").start()
        _cv.notify_all()
    return True


def cancel(dev):
    """Von Hand bedient: wartende Fahrt dieses Rollos verwerfen."""
    with _cv:
        n = len(_jobs)
        _jobs[:] = [j for j in _jobs if j["dev"] != dev]
        if len(_jobs) != n:
            _cv.notify_all()
            return True
    return False


def pending():
    """{dev: geschaetzter Start (Unix-Zeit)} der wartenden Fahrten."""
    g = gap()
    with _cv:
        t = max(time.time(), _last[0] + g)
        out = {}
        for j in _jobs:
            out[j["dev"]] = round(t)
            t += g
    return out


def _worker():
    while True:
        with _cv:
            while not _jobs:
                _cv.wait()
            wait = _last[0] + gap() - time.time()
            if wait > 0:
                _cv.wait(min(wait, 5))           # Abstand kann sich aendern, Reihe kann leer werden
                continue
            job = _jobs.pop(0)
            _last[0] = time.time()
        _tl.worker = True
        try:
            job["fn"]()
        except Exception as e:
            alert(job["dev"], "rule", f"{job['why'] or 'Automatik'}: {dev_name(job['dev'])}: {e}")
        finally:
            _tl.worker = False
