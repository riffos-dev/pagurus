# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Woher die Cloud Updates holt: zuerst vom eigenen Update-Server, ersatzweise von GitHub.

UPDATE_BASE (.env) = eine oder mehrere Adressen, durch Komma getrennt, z. B. http://192.168.0.36/riffos/.
Leer: der oeffentliche Update-Server. "github" = nur GitHub. GitHub ist immer die letzte Reserve.
Der Aufbau unter jeder Adresse ist derselbe wie im Repo (update.json, bin/…, cloud/app/version.json).
Der Update-Server (server/update-server/) schreibt nach jedem erfolgreichen Abgleich status.json; ist der letzte
Abgleich aelter als MAX_AGE, gilt er als veraltet und wird uebersprungen – sonst blieben Updates unbemerkt aus.
"""
import json
import os
import time
import urllib.request

GITHUB = "https://raw.githubusercontent.com/riffos-dev/pagurus/main/"
DEFAULT = "https://pagurus.dakonet.de/riffos/"
MAX_AGE = 24 * 3600
_fresh = {}                                      # Adresse -> (geprueft um, brauchbar?)


def bases():
    s = os.environ.get("UPDATE_BASE", "").strip() or DEFAULT
    own = [] if s.lower() == "github" else [b.strip().rstrip("/") + "/" for b in s.split(",") if b.strip()]
    return [b for b in own if b != GITHUB] + [GITHUB]


def _get(url, timeout):
    with urllib.request.urlopen(f"{url}?t={int(time.time())}", timeout=timeout) as r:
        return r.read()


def _usable(base):
    if base == GITHUB:
        return True
    t, ok = _fresh.get(base, (0, False))
    if time.time() - t > 300:
        try:
            ok = time.time() - float(json.loads(_get(base + "status.json", 8))["checked"]) < MAX_AGE
            if not ok:
                print(f"Update-Server {base}: letzter Abgleich zu alt, nehme die naechste Quelle", flush=True)
        except Exception as e:
            ok = False
            print(f"Update-Server {base}: {e}", flush=True)
        _fresh[base] = (time.time(), ok)
    return ok


def fetch(path, timeout=20, check=None):
    """Datei von der ersten brauchbaren Quelle; check(daten) wirft bei ungueltigem Inhalt → naechste Quelle."""
    err = None
    for b in bases():
        if not _usable(b):
            continue
        try:
            data = _get(b + path, timeout)
            if check:
                check(data)
            return data
        except Exception as e:
            err = e
    raise err
