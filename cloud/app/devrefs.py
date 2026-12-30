# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Bezuege eines Geraets finden und beim Loeschen mit entfernen.

Ein Geraet steckt nicht nur in der Tabelle devices, sondern auch in Zeitplaenen, Regeln, Szenen, Beschattung,
Rollo-Automatik, Wandtafeln/Tuerspion, Favoriten, Matter-Bridge, Klingeln, Anwesenheit, MeshCore … Diese Stellen
sind ueber viele Module verteilt. Statt jede einzeln zu kennen, wird generisch gesucht (wie core.rename_everywhere):

- Tabellen mit Spalte dev (bzw. gw): Zeilen des Geraets loeschen (Messwerte, Rollo-Automatik, Fenster-offen …).
- Text-/JSON-Spalten aller anderen Tabellen und alle Einstellungen: Verweise entfernen. Ein Verweis ist ein Text
  gleich der ID, "dev:<id>", "<id>|…", "dev:<id>|…" oder "s:<id>|…" (Fuehlerquelle/Matter-Schluessel).
  Listen verlieren das Element (auch ein Objekt, das direkt auf das Geraet zeigt, z. B. eine Regel-Aktion),
  Objekte verlieren den Schluessel, einzelne Werte werden "".
- Ganze Eintraege fallen weg, wenn sie ohne das Geraet sinnlos sind: Zeitplan mit dem Geraet als Ziel, Regel mit
  dem Geraet als Ausloeser, Regel/Szene ohne verbleibende Aktion.

find() liefert die Liste fuer die Warnung vor dem Loeschen, clean() raeumt auf. Beide nehmen eine Liste von IDs
(Geraet mit seinen Kanaelen id~1 …). orphans() findet Reste von Geraeten, die schon frueher geloescht wurden.
"""
import json

import core
from core import q, setting, set_setting, dev_name

# Tabellen, die nie angefasst werden (eigene Logik oder Protokolle ohne Bedeutung fuer die Steuerung)
SKIP = {"devices", "settings", "users", "sessions", "sqlite_sequence", "presence_log", "heat_log", "hw_draw",
        "vision_log", "vision_persons", "vision_samples", "vision_codes", "script_lib", "tafelpost", "rc_devices"}

# Tabellen mit Zeile je Geraet, die in der Warnung genannt werden (der Rest sind Messwerte/Protokolle)
DEV_TABLES = {
    "rollo_auto": "Rollo-Automatik",
    "climate_rc": "Raumregelung (Klima)",
    "climate_sched": "Klima-Zeitplan",
    "winopen": "Fenster-offen-Erkennung",
    "appliances": "Fertig-Erkennung (Waschmaschine …)",
    "fridges": "Kühlschrank-Überwachung",
    "blu_map": "Bluetooth-Empfänger",
}

# Tabellen mit Konfiguration in JSON-Spalten: Name der Spalte mit dem Anzeigenamen und Bezeichnung
CFG_TABLES = {
    "schedules": ("name", "Zeitplan"),
    "rules": ("name", "Regel"),
    "scenes": ("name", "Szene"),
    "shades": ("name", "Beschattung"),
    "panels": ("name", "Wandtafel/Türspion"),
    "climate_zone": ("name", "Klimazone"),
    "rollo_auto": ("dev", "Rollo-Automatik"),
    "climate_rc": ("dev", "Raumregelung"),
    "winopen": ("dev", "Fenster-offen-Erkennung"),
}

# Einstellungen: Bezeichnung in der Warnung; None = still mit aufraeumen (Zustaende/Zwischenspeicher)
SETTINGS = {
    "ui_layout": "Favoriten / Anordnung",
    "matter": "Matter-Bridge",
    "notify": "Benachrichtigungen",
    "doorbells": "Klingeln",
    "cameras": "Kameras",
    "anwesenheit": "Anwesenheit",
    "meshcore": "MeshCore",
    "heizung": "Heizung", "heizung_sp": None, "raumtemp": None,
    "voice": "Sprachsteuerung",
    "victron": "Victron",
    "zigbee": "Zigbee",
    "fritz": "FRITZ!DECT",
    "wiz": "WiZ",
    "wetter": "Wetterstation",
    "denon": "Denon/Marantz",
    "rtl433": "Funkfühler",
    "shellycfg": "Shelly-Konfigurator",
    "shellyws": "Verbindungswege",
    "history": "Verlauf",
    "push_kinds": "Benachrichtigungen",
    "nuki_door": "Türkontakt des Schlosses", "nuki_lock_wait": None,
    "adopt": None, "local_rules_pushed": None, "anwesenheit_state": None, "rtl433_found": None,
    "fw_mirror_seen": None, "dnsfilter_state": None, "dhcp_foreign_known": None,
}


# ======================= Verweise erkennen =======================
def _is_ref(s, ids):
    if not isinstance(s, str) or not s:
        return False
    if s in ids:
        return True
    base = s[4:] if s.startswith("dev:") else s[2:] if s.startswith("s:") else s
    if base in ids:
        return True
    head = base.split("|", 1)[0]
    return head != base and head in ids


def _has(obj, ids):
    """Kommt irgendwo (auch verschachtelt) ein Verweis vor?"""
    if isinstance(obj, str):
        return _is_ref(obj, ids)
    if isinstance(obj, dict):
        return any(_is_ref(k, ids) or _has(v, ids) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_has(v, ids) for v in obj)
    return False


PRIMARY = ("target", "dev", "id", "src", "key", "gw", "sensor")


def _direct(obj, ids):
    """Objekt in einer Liste steht fuer das Geraet (Aktion mit Ziel, Klingel am Geraet, Fuehlerquelle …).
    Nebenangaben wie ein Kamerabild an einer Meldung (cam) werden nur geleert, nicht das ganze Objekt."""
    return isinstance(obj, dict) and any(_is_ref(obj.get(k), ids) for k in PRIMARY)


def _strip(obj, ids):
    """Verweise entfernen (neues Objekt)."""
    if isinstance(obj, str):
        return "" if _is_ref(obj, ids) else obj
    if isinstance(obj, list):
        return [_strip(v, ids) for v in obj if not (_is_ref(v, ids) or _direct(v, ids))]
    if isinstance(obj, dict):
        return {k: _strip(v, ids) for k, v in obj.items() if not _is_ref(k, ids)}
    return obj


def _quick(text, ids):
    return isinstance(text, str) and any(i in text for i in ids)


def _load(text):
    try:
        return json.loads(text), True
    except Exception:
        return text, False


# ======================= Was passiert mit einem Eintrag =======================
def _fate(table, col, val, new, row):
    """'delete' = ganzer Eintrag faellt weg, sonst 'edit'."""
    if table == "schedules" and col == "target" and _is_ref(val, IDS[0]):
        return "delete"
    if table == "rules" and col == "trig" and isinstance(val, dict) and _is_ref(val.get("dev"), IDS[0]):
        return "delete"
    if table == "rules" and col == "action" and isinstance(val, list) and val and not new:
        return "delete"
    if table == "scenes" and col == "actions" and isinstance(val, list) and val and not new:
        return "delete"
    return "edit"


IDS = [set()]   # aktuelle ID-Menge fuer _fate (einfacher als durchreichen)


def _tables():
    return [r["name"] for r in q("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]


def _cols(t):
    return [(r["name"], (r["type"] or "").upper()) for r in q(f'PRAGMA table_info("{t}")')]


def _scan(ids, apply):
    """Gemeinsamer Lauf fuer find() und clean(). Liefert Liste {area, name, what, fate}."""
    ids = set(ids)
    IDS[0] = ids
    out = []
    names = {i: dev_name(i) for i in ids}
    for t in _tables():
        if t in SKIP:
            continue
        cols = _cols(t)
        cn = [c for c, _ in cols]
        keycol = "dev" if "dev" in cn else "gw" if t == "blu_map" else None
        # 1) Zeilen je Geraet
        if keycol:
            ph = ",".join("?" * len(ids))
            n = q(f'SELECT COUNT(*) AS n FROM "{t}" WHERE "{keycol}" IN ({ph})', tuple(ids), one=True)["n"]
            if n:
                if t in DEV_TABLES:
                    out.append({"area": DEV_TABLES[t], "name": names.get(next(iter(ids))) or "", "what": "Einstellung des Geräts",
                                "fate": "delete", "table": t})
                if apply:
                    q(f'DELETE FROM "{t}" WHERE "{keycol}" IN ({ph})', tuple(ids))
        # 2) Verweise in Text-/JSON-Spalten
        tcols = [c for c, ty in cols if ty in ("TEXT", "") and c not in ("dev", "name", "token", "pin")]
        if not tcols:
            continue
        pk = "id" if "id" in cn else keycol or "rowid"
        sel = ", ".join(f'"{c}"' for c in tcols)
        label_col, area = CFG_TABLES.get(t, (None, f"Tabelle {t}"))
        for r in q(f'SELECT {"rowid AS _rid" if pk == "rowid" else f"{pk} AS _rid"}, {sel}'
                   f'{"," + label_col if label_col and label_col not in tcols else ""}'
                   f'{"," + chr(34) + keycol + chr(34) + " AS _key" if keycol else ""} FROM "{t}"'):
            if keycol and r["_key"] in ids:
                continue                          # Zeile des Geraets selbst (faellt unter 1. weg)
            hits = [c for c in tcols if _quick(r[c], ids)]
            if not hits:
                continue
            fate, upd = "edit", {}
            for c in hits:
                val, js = _load(r[c])
                if not _has(val, ids):
                    continue
                new = _strip(val, ids)
                if _fate(t, c, val, new, r) == "delete":
                    fate = "delete"
                upd[c] = json.dumps(new, ensure_ascii=False) if js else new
            if not upd:
                continue
            nm = r[label_col] if label_col else ""
            if label_col == "dev":
                nm = dev_name(nm)
            out.append({"area": area, "name": nm or f"#{r['_rid']}", "fate": fate, "table": t, "id": r["_rid"],
                        "what": "wird gelöscht" if fate == "delete" else "Gerät wird daraus entfernt"})
            if apply:
                if fate == "delete":
                    q(f'DELETE FROM "{t}" WHERE {pk}=?', (r["_rid"],))
                else:
                    q(f'UPDATE "{t}" SET ' + ", ".join(f'"{c}"=?' for c in upd) + f" WHERE {pk}=?",
                      tuple(upd.values()) + (r["_rid"],))
    # 3) Einstellungen
    for r in q("SELECT k, v FROM settings"):
        if not _quick(r["v"], ids):
            continue
        val, js = _load(r["v"])
        if not js or not _has(val, ids):
            continue
        lbl = SETTINGS.get(r["k"], f"Einstellung „{r['k']}“")
        if lbl:
            out.append({"area": lbl, "name": "", "fate": "edit", "table": "settings", "id": r["k"],
                        "what": "Gerät wird daraus entfernt"})
        if apply:
            set_setting(r["k"], _strip(val, ids))
    # Gleiches Bereich+Name nur einmal nennen
    seen, uniq = set(), []
    for o in out:
        k = (o["area"], o["name"], o["fate"])
        if k not in seen:
            seen.add(k)
            uniq.append(o)
    return uniq


def ids_of(dev):
    """Geraet mit seinen Kanaelen (Shelly 2.5/2PM: id~1)."""
    if "~" in dev:
        return [dev]
    return [dev] + [r["id"] for r in q("SELECT id FROM devices WHERE id LIKE ?", (dev + "~%",))]


def find(ids):
    with core._lock:
        return _scan(ids, False)


def clean(ids):
    with core._lock:
        res = _scan(ids, True)
    _after()
    return res


def _after():
    """Module mit Zwischenspeichern neu laden lassen."""
    for mod, fn in (("localrules", "changed"), ("notify", None), ("meshcore", None)):
        try:
            m = __import__(mod)
            if fn:
                getattr(m, fn)()
            elif hasattr(m, "_cfg_cache"):
                m._cfg_cache.update(ts=0, c=None)
            elif hasattr(m, "_cache"):
                m._cache.update(ts=0, c=None)
        except Exception as e:
            print("devrefs:", mod, e, flush=True)
    try:
        import matter
        matter.publish(force=True)
    except Exception as e:
        print("devrefs: matter", e, flush=True)


# ======================= Reste frueher geloeschter Geraete =======================
ORPHAN_TABLES = {"sensors": "Fühlerwerte (Beschattung, Matter, Regeln)", "rollo_auto": "Rollo-Automatik",
                 "climate_rc": "Raumregelung", "climate_sched": "Klima-Zeitplan", "winopen": "Fenster-offen-Erkennung",
                 "appliances": "Fertig-Erkennung", "fridges": "Kühlschrank-Überwachung", "power": "Messwerte",
                 "energy": "Messwerte", "energy_h": "Messwerte", "runs": "Läufe", "fridge_cycles": "Läufe",
                 "climate_log": "Klima-Protokoll", "alerts": "Meldungen"}


def orphans():
    """IDs, die in Geraete-Tabellen noch vorkommen, aber kein Geraet mehr sind -> [{dev, refs}]."""
    have = {r["id"] for r in q("SELECT id FROM devices")}
    tables = set(_tables())
    where = {}
    for t, lbl in ORPHAN_TABLES.items():
        if t in tables:
            for r in q(f'SELECT DISTINCT dev FROM "{t}"'):
                if r["dev"] and r["dev"] not in have and r["dev"] != "cloud" and r["dev"].split("~")[0] not in have:
                    where.setdefault(r["dev"], set()).add(lbl)
    out = []
    for d in sorted(where):
        if set(where[d]) == {"Meldungen"}:
            continue                              # Meldungen allein (z. B. von Kameras/Diensten) sind kein Rest
        out.append({"dev": d, "where": sorted(where[d]), "refs": find([d])})
    return out
