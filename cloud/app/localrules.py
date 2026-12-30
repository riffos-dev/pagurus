# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus Cloud
"""Regeln im Geraet (Cloud 1.84.0, RiffOS ab 1.38.0).

Die Cloud bleibt Editor und Verwaltung. Einfache Regeln und Zeitplaene laufen direkt im RiffOS-Geraet – auch wenn
Cloud, Broker, Router oder Internet ausfallen, und ohne Umweg ueber das Netz:

- Regel mit Ausloeser an einem RiffOS-Geraet (Taster/Ereignis, Schalter an/aus, Leistung, Messwert eines
  Add-on-Fuehlers) und Aktionen „Schalten“ -> Regeltabelle dieses Geraets. Ziele: das Geraet selbst, andere
  RiffOS-Geraete (UDP 8268, mit Schluessel signiert, quittiert) oder Original-Shellys Gen2+ ohne Passwort (HTTP).
- Zeitplan -> je Zielgeraet eine Zeitregel im Zielgeraet selbst (Uhrzeit oder Sonne, der Standort geht mit).
  Mehrere Rollos in einem Zeitplan fahren wie in der Cloud versetzt (feste Verzoegerung je Rollo).
- Benachrichtigungen einer Regel schickt weiter die Cloud, sobald das Geraet „ausgeloest“ meldet (rules:<id> fired).
  Kommt eine Aktion an einem anderen Geraet nicht an (keine Quittung), schaltet die Cloud nach – nur Ein/Aus/Position,
  nie Umschalten.
- Bleibt in der Cloud (mit Grund in der Oberflaeche): Anwesenheit, Kamera/Klingel/Sperre, Nuki, WiZ/Zigbee/FRITZ,
  Klima/Ventilator, Rollos mit Sturm-/Frost-/Aussperrschutz, Rollo umschalten, sanftes Dimmen ueber 30 s,
  Original-Shellys mit Passwort, Geraete ohne RiffOS 1.38, Ausloeser wie online/offline/URL/Rauch/Fertig.

Abgleich: Stand (rev) = Hash der Tabelle eines Geraets (+ Standort, Schluessel). Uebertragung mit Rules.Begin/Add/
Commit ueber BUS.rpc (schnellster Weg). Welche Regeln ein Geraet gerade hat, merkt sich die Cloud je Stand (Setting
local_rules_pushed); die Cloud fuehrt eine Regel/einen Zeitplan nur dann nicht selbst aus, wenn das Geraet genau
diesen Stand meldet (Geraeteinfo rules_rev) und die Regel darin steht – waehrend einer Uebertragung laeuft also
hoechstens die alte Fassung im Geraet, nie beide.

Einstellungen: local_rules {enabled, key}; je Regel trig.run, je Zeitplan Spalte run: "auto" (im Geraet, wenn moeglich)
oder "cloud". LOCAL_RULES=0 in der Umgebung schaltet alles ab.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time

from core import alert, dev_name, q, setting, set_setting

BUS = None
ENV_OFF = os.environ.get("LOCAL_RULES", "1").strip().lower() in ("0", "false", "nein", "aus", "off")
SCHED_BIT = 0x8000            # Regel-Nummer im Geraet: Zeitplan = 0x8000 | id, Regel = id
ACT_MAX = 8
FADE_MAX_LOCAL = 30           # s: laengeres sanftes Dimmen rechnet die Cloud (Schritte)
INPUT_EVENTS = ("single_push", "double_push", "triple_push", "long_push", "btn_down", "btn_up", "toggle_on",
                "toggle_off")
SHELLY_ID = re.compile(r"^shelly[a-z0-9]+-[0-9a-f]{12}$", re.I)
PAGURUS_ID = re.compile(r"^(pagurus|hermit)-[a-z0-9-]+-[0-9a-f]{12}$", re.I)
KINDS = {"switch": "Switch", "light": "Light", "cct": "CCT", "rgbw": "RGBW"}

_lock = threading.RLock()
_sync_lock = threading.Lock()
PLAN = {"items": {}, "devs": {}, "ts": 0.0}
STATE = {}                    # dev -> {"ok", "err", "ts", "next", "busy"}
_dirty = threading.Event()
_alerted = {}                 # (dev, id, art) -> ts (Fehlermeldungen hoechstens alle 10 min)


# ======================= Einstellungen =======================
def cfg():
    c = setting("local_rules", None) or {}
    if not isinstance(c, dict):
        c = {}
    if not c.get("key"):
        c = {**c, "key": secrets.token_hex(32)}
        set_setting("local_rules", c)
    c.setdefault("enabled", True)
    return c


def enabled():
    return not ENV_OFF and bool(cfg().get("enabled", True))


def set_enabled(on):
    c = cfg()
    c["enabled"] = bool(on)
    set_setting("local_rules", c)
    changed()


def new_key():
    c = cfg()
    c["key"] = secrets.token_hex(32)
    set_setting("local_rules", c)
    changed()


def key_id(k=None):
    return hashlib.sha256(bytes.fromhex(k or cfg()["key"])).hexdigest()[:8]


def _pushed():
    p = setting("local_rules_pushed", None)
    return p if isinstance(p, dict) else {}


# ======================= Geraete =======================
def _info(r):
    try:
        return json.loads(r["info"] or "{}")
    except (TypeError, ValueError):
        return {}


def _real(dev):
    return str(dev or "").split("~", 1)[0]


def _chan(row_id, comp):
    """Kanal einer Zeile: dev~1 -> 1, sonst die Nummer der Komponente."""
    if "~" in row_id:
        try:
            return int(row_id.split("~", 1)[1])
        except ValueError:
            return 0
    try:
        return int(str(comp or "switch:0").split(":")[1])
    except (IndexError, ValueError):
        return 0


def capable(r):
    """RiffOS-Geraet mit Regeln (ab 1.38.0, nicht H&T): Hoechstzahl, sonst 0."""
    if not r:
        return 0
    try:
        n = int(_info(r).get("rules") or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 and (PAGURUS_ID.match(_real(r["id"])) or str(_info(r).get("fw_id", "")).startswith(("pagurus", "hermit"))) else 0


def _ip_ok(ip):
    return bool(re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", str(ip or ""))) and not str(ip).startswith(("127.", "0."))


def _stock_pw(dev):
    try:
        import shellyws
        return bool(shellyws.password(dev))
    except Exception:
        return False


def _rows():
    return {r["id"]: r for r in q("SELECT id, name, comp, ip, info, gen, model, ver, online, status, hidden FROM devices")}


def _vt(v):
    try:
        return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:3])
    except ValueError:
        return ()


def _no_rules(real, row):
    """Warum ein Geraet keine Regeln ausfuehren kann (Text fuer die Oberflaeche)."""
    name = dev_name(real)
    if not (PAGURUS_ID.match(real) or str(_info(row).get("fw_id", "")).startswith(("pagurus", "hermit"))):
        return f"{name}: kein RiffOS-Gerät"
    try:
        ver = row["ver"]
    except (IndexError, KeyError):
        ver = ""
    if ver and _vt(ver) < (1, 38, 0):
        return f"{name}: braucht RiffOS 1.38 (hat {ver})"
    return f"{name}: ohne Regeln im Gerät (H&T/ESP32)" if ver else f"{name}: braucht RiffOS 1.38"


# ======================= Uebersetzen =======================
class Cloud(Exception):
    """Teil muss in der Cloud laufen (Text = Grund)."""


def _guarded_cover(dev):
    """Rollo mit Schutzfunktion, die die Cloud je Fahrt prueft -> Grund, sonst ''."""
    try:
        import rolloauto
        c = rolloauto.get_cfg(dev) if rolloauto._row(dev) and rolloauto._row(dev)["enabled"] else None
    except Exception:
        c = None
    if c:
        if (c.get("wind") or {}).get("on"):
            return "Sturmschutz"
        if (c.get("lock") or {}).get("on"):
            return "Aussperrschutz"
        fm = (c.get("frost") or {}).get("mode", "global")
        if fm == "own":
            return "Frostschutz"
        if fm == "off":
            return ""
    if setting("frost_c", None) not in (None, ""):
        return "Frostschutz"
    return ""


def compile_act(row, mode):
    """Aktion (Modus wie engine.do_switch) fuer eine Geraetezeile -> [(Methode, params, Verzoegerung s)]."""
    from engine import split_mode
    from engine import LIGHT_PLAIN
    m, fade = split_mode(mode)
    m = LIGHT_PLAIN.get(m, m)                    # Ventilator-Licht: Ventilatoren laufen nie lokal, sonst wie umschalten
    comp = row["comp"] or "switch:0"
    kind = comp.split(":")[0]
    cid = _chan(row["id"], comp) if kind == "switch" else int(comp.split(":")[1] or 0)
    name = dev_name(row["id"])
    if fade > FADE_MAX_LOCAL:
        raise Cloud(f"sanftes Dimmen über {FADE_MAX_LOCAL} s")
    if m in ("unlock", "lock", "lockngo"):
        raise Cloud("Schloss")
    if kind == "cover":
        if m == "toggle":
            raise Cloud(f"{name}: Rollo umschalten")
        if m.startswith("dim:"):
            return []
        g = _guarded_cover(row["id"])
        if g:
            raise Cloud(f"{name}: {g}")
        if m.startswith("pos:"):
            return [("Cover.GoToPosition", {"id": cid, "pos": max(0, min(100, int(m[4:])))}, 0)]
        return [("Cover.Open" if m in ("on", "unlatch") else "Cover.Close", {"id": cid}, 0)]
    if kind not in KINDS:
        raise Cloud(f"{name}: {kind} nur über die Cloud")
    if json.loads(row["status"] or "{}").get("meter_only"):
        raise Cloud(f"{name}: Messfirmware")
    M = KINDS[kind]
    if m.startswith("pos:"):
        return []
    if m == "toggle":
        return [(f"{M}.Toggle", {"id": cid}, 0)]
    if m.startswith("dim:") and kind != "switch":
        p = {"id": cid, "on": True, "brightness": max(1, min(100, int(m[4:])))}
    elif m == "off":
        p = {"id": cid, "on": False}
    else:                                          # on, unlatch, dim bei Schaltern
        p = {"id": cid, "on": True}
    if fade and kind != "switch":
        p["transition_duration"] = round(float(fade), 1)
    elif fade and m == "off":
        return [(f"{M}.Set", p, float(fade))]    # Schalter: wie die Cloud erst am Ende des Ausdimmens aus
    return [(f"{M}.Set", p, 0)]


def _addr(src_real, row, rows):
    """Wie das Geraet src das Ziel erreicht: {} (selbst), {ip, v: u|h} – sonst Cloud."""
    tr = _real(row["id"])
    if tr == src_real:
        return {}
    base = rows.get(tr) or row
    name = dev_name(row["id"])
    if not _ip_ok(base["ip"]):
        raise Cloud(f"{name}: IP unbekannt")
    if capable(base):
        return {"ip": base["ip"], "v": "u"}
    if PAGURUS_ID.match(tr) or str(_info(base).get("fw_id", "")).startswith(("pagurus", "hermit")):
        raise Cloud(_no_rules(tr, base))
    if SHELLY_ID.match(tr) and (base["gen"] or 0) >= 2:
        if _stock_pw(tr):
            raise Cloud(f"{name}: Shelly mit Passwort")
        return {"ip": base["ip"], "v": "h"}
    raise Cloud(f"{name}: nur über die Cloud erreichbar")


def _expand(target, mode):
    """Ziel (dev:, room:, scene:) -> [(Zeilen-ID, Modus)]."""
    from engine import resolve
    if (target or "").startswith("omada:"):
        raise Cloud("Omada läuft über die Cloud")
    if (target or "").startswith("scene:"):
        r = q("SELECT actions FROM scenes WHERE id=?", (int(target[6:] or 0),), one=True)
        if not r:
            raise Cloud("Szene fehlt")
        out = []
        for a in json.loads(r["actions"] or "[]"):
            if str(a.get("target", "")).startswith("scene:"):
                continue
            if str(a.get("target", "")).startswith("omada:"):
                raise Cloud("Omada läuft über die Cloud")
            out += [(d, a.get("mode") or "on") for d in resolve(a.get("target"))]
        return out
    return [(d, mode) for d in resolve(target)]


def _special(dev):
    """Geraete, die nicht ueber Shelly-RPC laufen (FRITZ, WiZ, Zigbee …) -> Grund."""
    for mod, fn, label in (("fritz", "is_fritz", "FRITZ!DECT"), ("wiz", "is_wiz", "WiZ"), ("denon", "is_denon", "AV-Receiver"),
                           ("zigbee", "is_zb", "Zigbee"),
                           ("elevate", "is_elevate", "Wall Display"), ("victron", "is_victron", "Victron"),
                           ("rtl433", "is_rtl", "Funkfühler")):
        try:
            if getattr(__import__(mod), fn)(dev):
                return label
        except Exception:
            pass
    return ""


def _acts_for(src_real, pairs, rows, delay=0.0, covers=None):
    """[(Zeile, Modus)] -> Aktionen fuer die Tabelle von src. covers: Zaehler fuer versetzte Rollos."""
    import coverq
    out = []
    gap = coverq.gap()
    for d, mode in pairs:
        row = rows.get(d)
        if not row:
            raise Cloud(f"Gerät {d} fehlt")
        sp = _special(_real(d))
        if sp:
            raise Cloud(f"{dev_name(d)}: {sp} nur über die Cloud")
        if (row["comp"] or "").startswith(("lock:", "climate:", "fan:", "ir:", "camera:")):
            raise Cloud(f"{dev_name(d)}: nur über die Cloud")
        acts = compile_act(row, mode)
        if not acts:
            continue
        adr = _addr(src_real, row, rows)
        extra = 0.0
        if (row["comp"] or "").startswith("cover:") and covers is not None:
            extra = covers[0] * gap                 # wie coverq: erstes Rollo sofort, dann je gap s
            covers[0] += 1
        for m, p, dl in acts:
            a = {"m": m, "p": p, **adr}
            if delay + extra + dl > 0:
                a["d"] = round(delay + extra + dl, 1)
            out.append((a, {"dev": d, "m": m, "p": p}))
    return out


def _hm(s):
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _cond(trig):
    out = {}
    days = int(trig.get("days", 127) or 127) & 127
    if days != 127:
        out["days"] = days
    w = trig.get("window") or {}
    if w.get("from") and w.get("to"):
        f, t = _hm(w["from"]), _hm(w["to"])
        if f is None or t is None:
            raise Cloud("Zeitfenster ungültig")
        out["win"] = [f, t]
    return out


def compile_rule(r, rows):
    """Regel -> (Geraet, Eintrag, meta, cloud_teil) oder Cloud(Grund)."""
    t = json.loads(r["trig"] or "{}")
    acts = json.loads(r["action"] or "[]")
    if (t.get("run") or "auto") == "cloud":
        raise Cloud("auf „nur Cloud“ gestellt")
    if r["id"] >= SCHED_BIT:
        raise Cloud("Regelnummer zu groß")
    typ = t.get("type")
    if typ not in ("event", "switch", "power", "value"):
        raise Cloud({"online": "Auslöser online", "offline": "Auslöser offline", "webhook": "URL-Aufruf",
                     "smoke": "Rauchalarm", "presence": "Anwesenheit", "finished": "Fertig-Erkennung",
                     "started": "Fertig-Erkennung"}.get(typ, "Auslöser") + " läuft in der Cloud")
    if t.get("presence"):
        raise Cloud("Bedingung Anwesenheit")
    if t.get("block") or t.get("need_ring"):
        raise Cloud("Sperre/Klingel")
    dev = t.get("dev") or ""
    real = _real(dev)
    row = rows.get(dev) or rows.get(real)
    if not row:
        raise Cloud("Auslöser-Gerät fehlt")
    base = rows.get(real) or row
    if not capable(base):
        raise Cloud(_no_rules(real, base))
    e = {"id": r["id"]}
    comp = row["comp"] or "switch:0"
    if typ == "event":
        ev = str(t.get("event") or "")
        if t.get("comp"):
            ck, _, ci = str(t["comp"]).partition(":")
            evn = ev.split(".")[-1]
            e.update(t="ev", e=f"{ck}.{evn}", c=int(ci) if ci.isdigit() else 255)
        elif "." in ev:
            pre, _, evn = ev.rpartition(".")
            ck, _, ci = pre.partition(":")
            e.update(t="ev", e=f"{ck}.{evn}", c=int(ci) if ci.isdigit() else 255)
        elif ev in INPUT_EVENTS:
            e.update(t="ev", e=f"input.{ev}", c=255)
        else:
            raise Cloud(f"Ereignis „{ev}“ läuft in der Cloud")
        if not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", e["e"]):
            raise Cloud(f"Ereignis „{ev}“ läuft in der Cloud")
    elif typ == "switch":
        k = comp.split(":")[0]
        if k not in KINDS:
            raise Cloud("Schalter-Auslöser nur bei Schaltern/Lampen")
        e.update(t="ev", e=f"{k}.{'off' if t.get('state') == 'off' else 'on'}", c=_chan(dev, comp))
    elif typ == "power":
        st = json.loads(row["status"] or "{}")
        if "apower" not in st or st.get("em"):
            raise Cloud("Gerät misst keine Leistung je Kanal")
        e.update(t="pw", c=_chan(dev, comp), op="<" if t.get("op") == "<" else ">", v=float(t.get("w") or 0))
        if float(t.get("for_s") or 0) > 0:
            e["for"] = int(float(t["for_s"]))
    elif typ == "value":
        c = str(t.get("comp") or "temperature:0")
        m = re.fullmatch(r"(temperature|humidity):(\d+)", c)
        n = int(m.group(2)) if m else -1
        if not m or not (100 <= n <= 102 if m.group(1) == "temperature" else n == 100):
            raise Cloud("Messwert nur von Add-on-Fühlern im Gerät")
        e.update(t="val", c=n if m.group(1) == "temperature" else 200, op="<" if t.get("op") == "<" else ">",
                 v=float(t.get("v")))
        if float(t.get("hyst") or 0):
            e["hy"] = abs(float(t["hyst"]))
        if float(t.get("for_s") or 0) > 0:
            e["for"] = int(float(t["for_s"]))
    e.update(_cond(t))
    out, cloud_part, covers = [], False, [0]
    for step in acts:
        if step.get("type") == "notify":
            cloud_part = True
            continue
        if step.get("type") != "switch":
            raise Cloud("Aktion läuft in der Cloud")
        target, mode = step.get("target"), step.get("mode") or "on"
        delay = float(step.get("delay_s") or 0)
        pairs = _expand(target, mode)
        out += _acts_for(real, pairs, rows, delay, covers)
        from engine import split_mode
        base_m = split_mode(mode)[0]
        if float(step.get("auto_off_s") or 0) > 0 and (base_m == "on" or base_m.startswith("dim:")) \
                and not str(target).startswith("scene:"):
            out += _acts_for(real, [(d, "off") for d, _ in pairs], rows, delay + float(step["auto_off_s"]))
    if not out:
        raise Cloud("keine Schaltaktion")
    if len(out) > ACT_MAX:
        raise Cloud(f"mehr als {ACT_MAX} Aktionen")
    e["a"] = [a for a, _ in out]
    return real, e, [m for _, m in out], cloud_part


def _sched_time(spec):
    s = (spec or "").strip()
    if s.startswith(("sunrise", "sunset")):
        loc = setting("location", {}) or {}
        if loc.get("lat") in (None, "") or loc.get("lon") in (None, ""):
            raise Cloud("Standort fehlt")
        rest = s[7:] if s.startswith("sunrise") else s[6:]
        try:
            off = int(rest) if rest else 0
        except ValueError:
            raise Cloud("Zeitangabe ungültig")
        return {"sun": "rise" if s.startswith("sunrise") else "set", "at": off}
    v = _hm(s)
    if v is None or not 0 <= v < 1440:
        raise Cloud("Zeitangabe ungültig")
    return {"at": v}


def compile_sched(s, rows):
    """Zeitplan -> {Geraet: (Eintrag, meta)}, [Zeilen fuer die Cloud], Grund fuer die Cloud-Zeilen."""
    if ("run" in s.keys() and (s["run"] or "auto") == "cloud"):
        raise Cloud("auf „nur Cloud“ gestellt")
    if s["id"] >= SCHED_BIT:
        raise Cloud("Zeitplannummer zu groß")
    if "cond" in s.keys() and s["cond"]:
        raise Cloud("Bedingung Anwesenheit")
    tm = _sched_time(s["time"])
    days = int(s["days"] or 0) & 127
    if not days:
        raise Cloud("kein Wochentag")
    scene = str(s["target"] or "").startswith("scene:")
    pairs = _expand(s["target"], s["action"])
    per, cloud_rows, why = {}, [], ""
    covers = {}
    for d, mode in sorted(pairs):
        row = rows.get(d)
        real = _real(d)
        try:
            if not row:
                raise Cloud(f"Gerät {d} fehlt")
            if not capable(rows.get(real) or row):
                raise Cloud(_no_rules(real, rows.get(real) or row))
            cv = covers.setdefault("all", [0])
            acts = _acts_for(real, [(d, mode)], rows, 0.0, cv)
            if acts:
                per.setdefault(real, []).extend(acts)
        except Cloud as e:
            if scene:
                raise                                  # Szene: ganz oder gar nicht
            cloud_rows.append(d)
            why = why or str(e)
    out = {}
    for real, acts in per.items():
        if len(acts) > ACT_MAX:
            cloud_rows += sorted({m["dev"] for _, m in acts})
            why = why or f"mehr als {ACT_MAX} Aktionen"
            continue
        e = {"id": SCHED_BIT | s["id"], "t": "tm", **tm}
        if days != 127:
            e["days"] = days
        e["a"] = [a for a, _ in acts]
        out[real] = (e, [m for _, m in acts])
    if not out:
        raise Cloud(why or "kein Ziel im Gerät")
    return out, cloud_rows, why


def build():
    """Plan neu berechnen: wo laeuft was, Tabelle und Stand je Geraet."""
    rows = _rows()
    items, tables = {}, {}
    on = enabled()
    c = cfg()
    loc = setting("location", {}) or {}
    for r in q("SELECT * FROM rules ORDER BY id"):
        k = f"r{r['id']}"
        if not r["enabled"]:
            items[k] = {"where": "off"}
            continue
        if not on:
            items[k] = {"where": "cloud", "why": "Regeln im Gerät ausgeschaltet"}
            continue
        try:
            dev, e, meta, split = compile_rule(r, rows)
            tables.setdefault(dev, []).append((k, e, meta))
            items[k] = {"where": "device", "devs": [dev], "split": split}
        except Cloud as x:
            items[k] = {"where": "cloud", "why": str(x)}
        except Exception as x:
            items[k] = {"where": "cloud", "why": f"Fehler: {x}"}
    for s in q("SELECT * FROM schedules ORDER BY id"):
        k = f"s{s['id']}"
        if not s["enabled"]:
            items[k] = {"where": "off"}
            continue
        if not on:
            items[k] = {"where": "cloud", "why": "Regeln im Gerät ausgeschaltet"}
            continue
        try:
            per, cloud_rows, why = compile_sched(s, rows)
            for dev, (e, meta) in per.items():
                tables.setdefault(dev, []).append((k, e, meta))
            items[k] = {"where": "mixed" if cloud_rows else "device", "devs": sorted(per), "cloud_rows": cloud_rows,
                        "why": why}
        except Cloud as x:
            items[k] = {"where": "cloud", "why": str(x)}
        except Exception as x:
            items[k] = {"where": "cloud", "why": f"Fehler: {x}"}
    devs = {}
    for rid, r in rows.items():
        mx = capable(r)
        if not mx or "~" in rid or r["hidden"]:
            continue
        tab = tables.get(rid, [])
        if len(tab) > mx:                           # Tabelle voll: Rest in der Cloud
            for k, _, _ in tab[mx:]:
                it = items[k]
                if it["where"] == "device" and k.startswith("r"):
                    items[k] = {"where": "cloud", "why": f"Regeltabelle von {dev_name(rid)} voll ({mx})"}
                else:
                    it["devs"] = [d for d in it.get("devs", []) if d != rid]
                    it["cloud_rows"] = it.get("cloud_rows", []) + [rid]
                    it["where"] = "mixed" if it["devs"] else "cloud"
                    it["why"] = it.get("why") or f"Regeltabelle von {dev_name(rid)} voll ({mx})"
            tab = tab[:mx]
        body = {"rules": [e for _, e, _ in tab], "key": key_id(c["key"])}
        if loc.get("lat") not in (None, "") and loc.get("lon") not in (None, ""):
            body["lat"], body["lon"] = round(float(loc["lat"]), 4), round(float(loc["lon"]), 4)
        rev = hashlib.sha1(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:8]
        devs[rid] = {"rev": rev, "rules": body["rules"], "lat": body.get("lat"), "lon": body.get("lon"),
                     "keys": [k for k, _, _ in tab], "meta": [m for _, _, m in tab], "max": mx}
    with _lock:
        PLAN.update(items=items, devs=devs, ts=time.time())
    return PLAN


def plan():
    """Aktueller Plan (neu berechnet bei Aenderungen und jede Minute im Hintergrund)."""
    with _lock:
        if PLAN["ts"]:
            return PLAN
    return build()


def changed():
    """Regel/Zeitplan/Szene/Geraet geaendert: neu planen und uebertragen (im Hintergrund)."""
    _dirty.set()


# ======================= Wer fuehrt aus? =======================
def _have(dev):
    r = q("SELECT info FROM devices WHERE id=?", (_real(dev),), one=True)
    return str(_info(r).get("rules_rev") or "") if r else ""


def device_runs(dev, key):
    """Hat das Geraet die Regel/den Zeitplan key (r12, s3) gerade in seiner Tabelle?"""
    dev = _real(dev)
    p = _pushed().get(dev) or {}
    rev = _have(dev)
    return bool(rev) and p.get("rev") == rev and key in (p.get("keys") or [])


def rule_local(rid):
    """engine.fire: diese Regel fuehrt das Geraet aus (die Cloud nicht)."""
    if ENV_OFF:
        return False
    it = plan()["items"].get(f"r{rid}") or {}
    devs = it.get("devs") or []
    if not devs:                                  # nicht (mehr) geplant – laeuft evtl. noch mit altem Stand im Geraet
        return any(device_runs(d, f"r{rid}") for d in _pushed())
    return all(device_runs(d, f"r{rid}") for d in devs)


def sched_local_rows(sid, rows):
    """engine._schedules: Zeilen dieses Zeitplans, die ein Geraet selbst schaltet."""
    if ENV_OFF:
        return set()
    return {d for d in rows if device_runs(d, f"s{sid}")}


def cloud_pairs(sid, target, action):
    """engine._schedules: None = Zeitplan laeuft in keinem Geraet (Cloud wie bisher), sonst [(Zeile, Modus)], die die
    Cloud noch selbst schalten muss (der Rest laeuft im jeweiligen Geraet)."""
    if ENV_OFF:
        return None
    key = f"s{sid}"
    try:
        pairs = _expand(target, action)
    except Cloud:
        return None
    local = {d for d, _ in pairs if device_runs(d, key)}
    if not local:
        return None
    return [(d, m) for d, m in pairs if d not in local]


# ======================= Uebertragen =======================
def sync(dev, force=False):
    """Tabelle an ein Geraet schicken (Rules.Begin/Add/Commit). -> (ok, Text)."""
    dev = _real(dev)
    p = plan()["devs"].get(dev)
    if not p:
        return False, "kein RiffOS-Gerät mit Regeln"
    st = STATE.setdefault(dev, {})
    if not force and _have(dev) == p["rev"] and (_pushed().get(dev) or {}).get("rev") == p["rev"]:
        st.update(ok=True, err="", ts=st.get("ts") or time.time())
        return True, "aktuell"
    with _sync_lock:
        st["busy"] = True
        try:
            b = {"rev": p["rev"], "n": len(p["rules"]), "key": cfg()["key"]}
            if p.get("lat") is not None:
                b["lat"], b["lon"] = p["lat"], p["lon"]
            BUS.rpc(dev, "Rules.Begin", b, timeout=8)
            for i, e in enumerate(p["rules"]):
                BUS.rpc(dev, "Rules.Add", {"i": i, "r": e}, timeout=8)
            res = BUS.rpc(dev, "Rules.Commit", {"rev": p["rev"]}, timeout=8) or {}
            if res.get("rev") != p["rev"]:
                raise RuntimeError(f"Gerät meldet Stand {res.get('rev')}")
            allp = _pushed()
            allp[dev] = {"rev": p["rev"], "keys": p["keys"], "ts": time.time()}
            set_setting("local_rules_pushed", allp)
            r = q("SELECT info FROM devices WHERE id=?", (dev,), one=True)
            inf = {**_info(r), "rules_rev": p["rev"]}
            q("UPDATE devices SET info=? WHERE id=?", (json.dumps(inf), dev))
            st.update(ok=True, err="", ts=time.time(), next=0, fails=0)
            print(f"Regeln im Gerät: {dev_name(dev)} – {len(p['rules'])} Regel(n), Stand {p['rev']}", flush=True)
            return True, f"{len(p['rules'])} Regel(n) übertragen"
        except Exception as e:
            n = int(st.get("fails") or 0) + 1
            st.update(ok=False, err=str(e), ts=time.time(), fails=n, next=time.time() + min(1800, 30 * 2 ** min(n, 6)))
            return False, str(e)
        finally:
            st["busy"] = False


def sync_all(force=False):
    out = {}
    p = plan()
    for dev in p["devs"]:
        r = q("SELECT online FROM devices WHERE id=?", (dev,), one=True)
        if not r or not r["online"]:
            continue
        st = STATE.get(dev) or {}
        if not force and st.get("next") and time.time() < st["next"]:
            continue
        if not force and _have(dev) == p["devs"][dev]["rev"] and (_pushed().get(dev) or {}).get("rev") == p["devs"][dev]["rev"]:
            continue
        out[dev] = sync(dev, force)
    return out


def on_info(dev, info):
    """bus.set_info: Geraet meldet seinen Stand – passt er nicht, neu uebertragen."""
    if "rules_rev" not in info or ENV_OFF:
        return
    p = (PLAN["devs"] or {}).get(_real(dev))
    if p and info.get("rules_rev") != p["rev"]:
        STATE.setdefault(_real(dev), {})["next"] = 0
        _dirty.set()
    elif not p and int(info.get("rules") or 0) > 0:
        _dirty.set()                              # neues RiffOS-Geraet mit Regeln: einplanen


def _loop():
    while True:
        _dirty.wait(60)
        _dirty.clear()
        try:
            time.sleep(1.0)                       # mehrere Aenderungen zusammenfassen
            build()
            sync_all()
        except Exception as e:
            print("Regeln im Gerät:", e, flush=True)


def start(bus):
    global BUS
    BUS = bus
    if ENV_OFF:
        return
    threading.Thread(target=_loop, daemon=True).start()
    _dirty.set()


# ======================= Meldungen der Geraete =======================
def _alert_once(dev, rid, art, text):
    k = (dev, rid, art)
    if time.time() - _alerted.get(k, 0) < 600:
        return
    _alerted[k] = time.time()
    alert(dev, "rule", text)


def on_device_event(dev, e):
    """bus.on_event: rules:<id> fired | failed (act, err)."""
    import engine
    dev = _real(dev)
    try:
        num = int(e.get("id"))
    except (TypeError, ValueError):
        return
    ev = e.get("event")
    sched = bool(num & SCHED_BIT)
    iid = num & ~SCHED_BIT
    row = q(f"SELECT * FROM {'schedules' if sched else 'rules'} WHERE id=?", (iid,), one=True)
    name = (row["name"] if row else "") or f"{'Zeitplan' if sched else 'Regel'} {iid}"
    label = f"{'Zeitplan' if sched else 'Regel'} „{name}“"
    if ev == "fired":
        print(f"{label} im Gerät {dev_name(dev)} ausgeführt", flush=True)
        if not row:
            return
        if sched:
            q("UPDATE schedules SET last_run=? WHERE id=?", (engine.now_local().strftime("%Y-%m-%d"), iid))
            return
        q("UPDATE rules SET last_fire=? WHERE id=?", (time.time(), iid))
        why = f"{dev_name(dev)} (im Gerät)"
        for step in json.loads(row["action"] or "[]"):
            if step.get("type") != "notify":
                continue
            d = float(step.get("delay_s") or 0)
            if d > 0:
                threading.Timer(d, engine._run_step, args=(row["name"], step, why)).start()
            else:
                threading.Thread(target=engine._run_step, args=(row["name"], step, why), daemon=True).start()
        return
    if ev != "failed":
        return
    err = str(e.get("err") or "Fehler")
    act = e.get("act")
    fb = ""
    p = (PLAN["devs"] or {}).get(dev) or {}
    meta = None
    if act is not None and _have(dev) == p.get("rev"):
        key = f"{'s' if sched else 'r'}{iid}"
        for k, m in zip(p.get("keys", []), p.get("meta", [])):
            if k == key and 0 <= int(act) < len(m):
                meta = m[int(act)]
                break
    if meta and not meta["m"].endswith(".Toggle") and _real(meta["dev"]) != dev:
        try:                                      # Ziel hat nicht quittiert: die Cloud schaltet auf ihrem Weg nach
            BUS.rpc(_real(meta["dev"]), meta["m"], meta["p"])
            fb = " – die Cloud hat nachgeschaltet"
        except Exception as x:
            fb = f" – auch die Cloud erreicht {dev_name(meta['dev'])} nicht ({x})"
    print(f"{label} im Gerät {dev_name(dev)}: {err}{fb}", flush=True)
    _alert_once(dev, num, err[:40], f"{label} im Gerät {dev_name(dev)}: {err}{fb}")


# ======================= Oberflaeche =======================
def place(key):
    """Anzeige je Regel/Zeitplan: {where: device|mixed|cloud|off, devs, why, state: ok|pending|error}."""
    it = dict(plan()["items"].get(key) or {"where": "cloud", "why": ""})
    devs = it.get("devs") or []
    if devs:
        ok = [d for d in devs if device_runs(d, key)]
        err = [d for d in devs if (STATE.get(d) or {}).get("err")]
        it["state"] = "ok" if len(ok) == len(devs) else "error" if err else "pending"
        it["dev_names"] = [dev_name(d) for d in devs]
        if err and len(ok) < len(devs):
            it["err"] = (STATE.get(err[0]) or {}).get("err")
    if it.get("cloud_rows"):
        it["cloud_names"] = [dev_name(d) for d in it["cloud_rows"]]
    return it


def overview():
    p = plan()
    allp = _pushed()
    out = []
    for dev, d in sorted(p["devs"].items(), key=lambda x: dev_name(x[0]).lower()):
        r = q("SELECT online, info FROM devices WHERE id=?", (dev,), one=True)
        st = STATE.get(dev) or {}
        have = _have(dev)
        out.append({"dev": dev, "name": dev_name(dev), "online": bool(r and r["online"]), "n": len(d["rules"]),
                    "max": d["max"], "rev": d["rev"], "have": have,
                    "state": "ok" if have == d["rev"] and (allp.get(dev) or {}).get("rev") == d["rev"]
                    else "error" if st.get("err") else "pending",
                    "err": st.get("err") or "", "ts": st.get("ts"), "busy": bool(st.get("busy"))})
    n_dev = sum(1 for v in p["items"].values() if v.get("where") in ("device", "mixed"))
    return {"enabled": enabled(), "env_off": ENV_OFF, "key_id": key_id(), "devices": out,
            "items_device": n_dev, "items_cloud": sum(1 for v in p["items"].values() if v.get("where") == "cloud")}


def device_status(dev):
    return BUS.rpc(_real(dev), "Rules.GetStatus", timeout=8)
