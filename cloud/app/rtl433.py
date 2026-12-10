# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Funkfühler 433/868 MHz: Wetterstationen, Thermometer und andere Funksensoren, dekodiert mit rtl_433.

Quellen (alle gleichzeitig moeglich):
- RF Bridge mit Pagurus OS und Direktempfang (Umbau: Empfaenger-Ausgang ueber ~330 Ohm an GPIO4). Die Bridge
  filtert Rauschen und schickt erkannte Telegramme als Pulsfolge: <prefix>/rf/pulses (Base64, 16-Bit-Woerter little
  endian, us, Bit 15 = high). Die Cloud setzt sie in rtl_433-Pulsdaten um (-r ook:-) und dekodiert sie mit allen
  Dekodern von rtl_433 (Nexus, TFA, LaCrosse, Oregon, Bresser, Auriol, Prologue …).
  Mitschnitt zum Abstimmen: RF.Capture -> <prefix>/rf/raw (alle Pulse ungefiltert) -> data/rtl433/capture-*.txt.
- rtl_433 mit SDR-Stick (eigener Rechner oder Dienst): -F "mqtt://<cloud>:1883,user=…,pass=…,events=rtl_433[/hostname]/events"
- OpenMQTTGateway / rtl_433_ESP (ESP32 + CC1101): home/<gateway>/RTL_433toMQTT
Jeder Sender landet unter Einstellungen → Funk in „Empfangen“ (Modell, Kanal, ID, Werte, Abstand der Meldungen).
Erst „Übernehmen“ legt das Geraet rtl-<modell>-<kanal>-<id> an (comp sensor:0) – Sensoren der Nachbarn und
Reifendrucksensoren vorbeifahrender Autos landen so nicht ungefragt in der Geraeteliste. Wechselt ein Sensor nach dem
Batterietausch die ID, ordnet „Zuordnen“ den neuen Sender dem bisherigen Geraet zu (Name, Raum, Verlauf, Regeln bleiben).
Werte: Temperatur, Feuchte, Wind, Boeen, Windrichtung, Regen (heute), Luftdruck, UV, Helligkeit -> Fuehlertabelle
(Regel-Ausloeser „Messwert“, Beschattung, Matter-Fuehler, Verlauf). Kommt laenger als timeout_min nichts, ist der
Sensor offline (Meldung wie bei anderen Geraeten).
"""
import base64
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from core import DATA, alert, dev_name, q, set_setting, setting, today

router = APIRouter()
BUS = None
ENABLED = os.environ.get("RTL433", "1") != "0"
BIN = (os.environ.get("RTL433_BIN") or shutil.which("rtl_433") or "") if ENABLED else ""
CAP_DIR = DATA / "rtl433"
DEFAULT = {"timeout_min": 20, "topics": ["rtl_433/+/events", "home/+/RTL_433toMQTT/#"], "map": {}, "ignore": [],
           "tpms": False, "keep_days": 14}
BRIDGE_TOPICS = ["+/rf/pulses", "+/rf/raw"]
MAX_FOUND = 300
DUP_S = 4                         # gleiche Meldung innerhalb dieser Zeit = Wiederholung desselben Telegramms

FOUND = {}                        # key -> Eintrag (siehe _note)
SOURCES = {}                      # Quelle -> {"kind", "frames", "decoded", "last", "last_decoded"}
UNKNOWN = []                      # nicht dekodierte Telegramme (neueste zuerst)
CAPS = {}                         # dev -> {"file", "n", "last", "start"}
_lock = threading.RLock()
_q = queue.Queue(maxsize=200)
_dirty = {"found": False}
_ver = {"v": None}
_subs = set()


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def cfg():
    c = setting("rtl433") or {}
    for k, v in DEFAULT.items():
        c.setdefault(k, json.loads(json.dumps(v)))
    return c


def is_rtl(dev):
    return str(dev or "").startswith("rtl-")


def version():
    if _ver["v"] is None:
        _ver["v"] = ""
        if BIN:
            try:
                r = subprocess.run([BIN, "-V"], capture_output=True, text=True, timeout=5)
                m = re.search(r"rtl_433 version (\S+)", (r.stdout or "") + (r.stderr or ""))
                _ver["v"] = m.group(1) if m else "?"
            except Exception:
                pass
    return _ver["v"]


# ======================= Schluessel, Werte =======================
def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40] or "x"


def key_of(d):
    return "|".join(str(d.get(k, "")) if d.get(k) is not None else "" for k in ("model", "channel", "id"))


def dev_for_key(key):
    model, ch, sid = (key.split("|") + ["", ""])[:3]
    parts = ["rtl", _slug(model)] + ([_slug(ch)] if ch else []) + ([_slug(sid)] if sid else [])
    return "-".join(parts)[:80]


def _f(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) < 1e7 else None


def values(d):
    """rtl_433-Felder -> einheitliche Werte (metrisch)."""
    v = {}
    t = _f(d.get("temperature_C"))
    if t is None and _f(d.get("temperature_F")) is not None:
        t = (_f(d["temperature_F"]) - 32) * 5 / 9
    if t is None:
        t = _f(d.get("temperature_1_C"))
    if t is not None and -60 <= t <= 90:
        v["temp"] = round(t, 1)
    t2 = _f(d.get("temperature_2_C"))
    if t2 is not None and -60 <= t2 <= 150:
        v["temp2"] = round(t2, 1)
    h = _f(d.get("humidity"))
    if h is not None and 0 <= h <= 100:
        v["hum"] = round(h)
    for out, keys in (("wind", (("wind_avg_km_h", 1), ("wind_avg_m_s", 3.6), ("wind_avg_mi_h", 1.609344),
                                ("wind_speed_km_h", 1), ("wind_speed_m_s", 3.6))),
                      ("gust", (("wind_max_km_h", 1), ("wind_max_m_s", 3.6), ("wind_max_mi_h", 1.609344),
                                ("gust_speed_km_h", 1), ("gust_speed_m_s", 3.6))),
                      ("rain", (("rain_mm", 1), ("rain_in", 25.4))),
                      ("rain_rate", (("rain_rate_mm_h", 1), ("rain_rate_in_h", 25.4))),
                      ("pressure", (("pressure_hPa", 1), ("pressure_kPa", 10), ("pressure_inHg", 33.8639)))):
        for k, fac in keys:
            x = _f(d.get(k))
            if x is not None and x >= 0:
                v[out] = round(x * fac, 1)
                break
    wd = _f(d.get("wind_dir_deg"))
    if wd is not None and 0 <= wd <= 360:
        v["wdir"] = round(wd)
    uv = _f(d.get("uvi"))
    if uv is None:
        uv = _f(d.get("uv"))
    if uv is not None and 0 <= uv <= 30:
        v["uv"] = round(uv, 1)
    lx = _f(d.get("light_lux"))
    if lx is not None and lx >= 0:
        v["lux"] = round(lx)
    m = _f(d.get("moisture"))                  # Bodenfeuchte in %
    if m is not None and 0 <= m <= 100:
        v["soil"] = round(m)
    b = _f(d.get("battery_ok"))
    if b is not None:
        if b in (0.0, 1.0):
            v["bat_low"] = b == 0.0
        else:
            v["bat"] = max(0, min(100, round(b * 100)))
            v["bat_low"] = b < 0.2
    bv = _f(d.get("battery_V"))
    if bv is None and _f(d.get("battery_mV")) is not None:
        bv = _f(d["battery_mV"]) / 1000
    if bv is not None:
        v["bat_V"] = round(bv, 2)
    return v


WEATHER_KEYS = ("temp", "hum", "wind", "gust", "rain", "pressure", "uv", "lux", "soil")


# ======================= Pulsdaten (RF Bridge) -> rtl_433 =======================
def unpack(b64):
    raw = base64.b64decode(b64, validate=False)
    if len(raw) < 4 or len(raw) > 8000:
        raise ValueError("Länge")
    words = [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw) - 1, 2)]
    return [(1 if w & 0x8000 else 0, w & 0x7FFF) for w in words]


def to_ook(pulses):
    """(Pegel, us) -> rtl_433-Pulsdaten (Paare High/Low). Gleiche Pegel hintereinander werden zusammengefasst."""
    m = []
    for lv, d in pulses:
        if m and m[-1][0] == lv:
            m[-1] = (lv, m[-1][1] + d)
        else:
            m.append((lv, d))
    while m and m[0][0] == 0:
        m.pop(0)
    pairs = []
    for i in range(0, len(m), 2):
        hi = m[i][1]
        lo = m[i + 1][1] if i + 1 < len(m) else 20000
        pairs.append((hi, lo))
    if not pairs:
        return ""
    pairs[-1] = (pairs[-1][0], max(pairs[-1][1], 20000))
    lines = [";pulse data", ";version 1", ";timescale 1us", f";ook {len(pairs)} pulses", ";freq1 433920000"]
    lines += [f"{a} {b}" for a, b in pairs]
    lines.append(";end")
    return "\n".join(lines) + "\n"


def decode_ook(text, timeout=8):
    """Pulsdaten durch rtl_433 (alle Dekoder). Ueber eine .ook-Datei – das koennen alle rtl_433-Versionen."""
    if not BIN or not text:
        return []
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".ook", prefix="pagurus-rf-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        r = subprocess.run([BIN, "-r", path, "-F", "json", "-M", "protocol"], capture_output=True,
                           text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    out = []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                d = json.loads(line)
                if isinstance(d, dict) and d.get("model"):
                    out.append(d)
            except ValueError:
                pass
    return out


def summary(pulses):
    """Kurzbeschreibung eines nicht erkannten Telegramms: haeufigste Pulslaengen je Pegel."""
    cls = {0: [], 1: []}
    for lv, d in pulses:
        for c in cls[lv]:
            if abs(d - c[0]) <= max(c[0] / 6, 50):
                c[0] = (c[0] * c[1] + d) / (c[1] + 1)
                c[1] += 1
                break
        else:
            cls[lv].append([d, 1])
    txt = []
    for lv, name in ((1, "H"), (0, "L")):
        top = sorted(cls[lv], key=lambda c: -c[1])[:4]
        txt.append(name + " " + ", ".join(f"{round(c[0])}×{c[1]}" for c in top))
    return " · ".join(txt)


# ======================= Eingang =======================
def subscriptions():
    if not ENABLED:
        return []
    topics = list(BRIDGE_TOPICS) + [t for t in cfg()["topics"] if t]
    _subs.clear()
    _subs.update(topics)
    return [(t, 0) for t in topics]


def resubscribe():
    """Themen geaendert: neu abonnieren (ohne Neustart)."""
    if not BUS or not getattr(BUS, "connected", False):
        return
    new = set(BRIDGE_TOPICS) | {t for t in cfg()["topics"] if t}
    gone = _subs - new
    add = new - _subs
    try:
        if gone:
            BUS.c.unsubscribe(list(gone))
        if add:
            BUS.c.subscribe([(t, 0) for t in add])
    except Exception as e:
        print("Funk: Abonnieren", e, flush=True)
    _subs.clear()
    _subs.update(new)


def matches(topic):
    if not ENABLED:
        return False
    from paho.mqtt.client import topic_matches_sub
    if topic.endswith(("/rf/pulses", "/rf/raw")):
        return True
    return any(topic_matches_sub(s, topic) for s in _subs if s not in BRIDGE_TOPICS)


def on_msg(topic, payload, retained=False):
    if retained:
        return
    try:
        if topic.endswith("/rf/pulses"):
            _q.put_nowait(("pulses", topic[:-len("/rf/pulses")], payload))
        elif topic.endswith("/rf/raw"):
            _q.put_nowait(("raw", topic[:-len("/rf/raw")], payload))
        else:
            _q.put_nowait(("json", topic, payload))
    except queue.Full:
        pass


def _src(name, kind):
    s = SOURCES.get(name)
    if not s:
        s = SOURCES[name] = {"kind": kind, "frames": 0, "decoded": 0, "last": 0, "last_decoded": 0}
    return s


def _handle(kind, src, payload):
    now = time.time()
    if kind == "json":
        try:
            d = json.loads(payload)
        except ValueError:
            return
        if not isinstance(d, dict) or not d.get("model"):
            return
        gw = src.split("/")[1] if src.count("/") >= 1 else src
        s = _src(gw, "mqtt")
        s["frames"] += 1
        s["last"] = now
        s["topic"] = src
        if _note(d, gw, now):
            s["decoded"] += 1
            s["last_decoded"] = now
        return
    if kind == "raw":
        _capture(src, payload, now)
        return
    try:
        pulses = unpack(payload)
    except Exception:
        return
    s = _src(src, "bridge")
    s["frames"] += 1
    s["last"] = now
    found = decode_ook(to_ook(pulses))
    keys = []
    for d in found:
        k = _note(d, src, now)
        if k:
            keys.append(k)
    if keys:
        s["decoded"] += 1
        s["last_decoded"] = now
        uniq = sorted(set(keys))
        if len(uniq) > 1:                       # mehrere Dekoder auf demselben Telegramm
            with _lock:
                for k in uniq:
                    if k in FOUND:
                        tw = set(FOUND[k].get("twins") or []) | (set(uniq) - {k})
                        FOUND[k]["twins"] = sorted(tw)[:6]
    else:
        with _lock:
            UNKNOWN.insert(0, {"ts": now, "src": src, "n": len(pulses), "sum": summary(pulses),
                               "pulses": [(d if lv else -d) for lv, d in pulses[:400]]})
            del UNKNOWN[40:]


def _note(d, src, now):
    """Dekodiertes Telegramm verbuchen. Liefert den Schluessel (oder None, wenn ausgeblendet)."""
    c = cfg()
    if str(d.get("type", "")).upper() == "TPMS" and not c["tpms"]:
        return None
    key = key_of(d)
    v = values(d)
    with _lock:
        e = FOUND.get(key)
        if not e:
            if len(FOUND) >= MAX_FOUND:
                old = min((x for x in FOUND.values() if x["key"] not in c["map"]), key=lambda x: x["last"], default=None)
                if old:
                    FOUND.pop(old["key"], None)
            e = FOUND[key] = {"key": key, "model": d.get("model"), "channel": d.get("channel"), "id": d.get("id"),
                              "protocol": d.get("protocol"), "first": now, "last": 0, "count": 0, "times": [],
                              "src": src, "type": d.get("type")}
        same = e.get("vals") == v and now - e["last"] < DUP_S
        e["raw"] = {k: x for k, x in d.items() if k not in ("time", "model", "channel", "id", "protocol")}
        e["vals"] = v
        e["src"] = src
        e["weather"] = any(k in v for k in WEATHER_KEYS)
        if not same:
            if e["last"] and now - e["last"] >= DUP_S:
                e["times"] = (e["times"] + [round(now - e["last"])])[-8:]
            e["count"] += 1
        e["last"] = now
        _dirty["found"] = True
        dev = c["map"].get(key)
    if dev and not same:
        try:
            _apply(dev, key, d, v, src)
        except Exception as ex:
            print("Funk:", dev, ex, flush=True)
    return key


def interval(e):
    t = sorted(x for x in e.get("times") or [] if x > 0)
    return t[len(t) // 2] if t else None


# ======================= Geraete =======================
def _apply(dev, key, d, v, src):
    import bus
    import engine
    import history
    import shade
    if not bus.known(dev):
        return
    r = q("SELECT status FROM devices WHERE id=?", (dev,), one=True)
    old = json.loads(r["status"] or "{}") if r else {}
    st = {"rtl": {"model": d.get("model"), "channel": d.get("channel"), "id": d.get("id"), "key": key, "src": src,
                  "src_name": dev_name(src) if src and not src.startswith("rtl_433") else src}}
    if "temp" in v:
        st["temperature"] = {"tC": v["temp"]}
    if "hum" in v:
        st["humidity"] = {"rh": v["hum"]}
    if "temp2" in v:
        st["temp2"] = v["temp2"]
    for k, f in (("wind", "wind_kmh"), ("gust", "gust_kmh"), ("wdir", "wind_dir"), ("rain_rate", "rain_rate"),
                 ("pressure", "pressure_hpa"), ("uv", "uv"), ("lux", "lux"), ("soil", "soil"), ("bat", "battery"),
                 ("bat_V", "battery_V")):
        if k in v:
            st[f] = v[k]
    if "bat_low" in v:
        st["battery_low"] = v["bat_low"]
    if "rain" in v:                             # Zaehler seit Batteriewechsel -> Regen heute
        tot, day = v["rain"], today()
        last, rd = old.get("rain_mm"), old.get("rain_day")
        acc = old.get("rain_today") or 0.0 if rd == day else 0.0
        if last is not None:
            # kleiner: Zaehler neu gestartet (Batteriewechsel, faengt bei ~0 an) – sonst Lesefehler, ignorieren
            delta = tot - last if tot >= last else (tot if tot < 20 else 0)
            if 0 <= delta < 200:
                acc += delta
        st.update(rain_mm=tot, rain_today=round(acc, 1), rain_day=day)
    bus.set_status(dev, "sensor:0", st, merge=True)
    for kind, field, val in (("temperature:0", "tC", v.get("temp")), ("humidity:0", "rh", v.get("hum")),
                             ("illuminance:0", "lux", v.get("lux")), ("wind:0", "kmh", v.get("wind")),
                             ("gust:0", "kmh", v.get("gust")), ("rain:0", "mm", st.get("rain_today")),
                             ("pressure:0", "hpa", v.get("pressure")), ("uv:0", "uvi", v.get("uv"))):
        if val is not None:
            shade.sensor(dev, kind, {field: val})
    if "temp2" in v:
        shade.sensor(dev, "temperature:1", {"tC": v["temp2"]})
    if "soil" in v:
        history.value(dev, "soil", v["soil"])
    low = v.get("bat_low")
    if low and not old.get("bat_alerted"):
        alert(dev, "battery", f"{dev_name(dev)}: Batterie fast leer")
        q("UPDATE devices SET status=json_set(status, '$.bat_alerted', json('true')) WHERE id=?", (dev,))
        engine.on_event(dev, "sensor:0", "battery_low")
    elif low is False and old.get("bat_alerted"):
        q("UPDATE devices SET status=json_set(status, '$.bat_alerted', json('false')) WHERE id=?", (dev,))


def adopt(key, name=None):
    import bus
    with _lock:
        e = FOUND.get(key)
    if not e:
        raise ValueError("Sensor nicht in der Liste „Empfangen“")
    c = cfg()
    if key in c["map"]:
        return c["map"][key]
    dev = dev_for_key(key)
    n = 2
    base = dev
    while bus.known(dev) and dev not in c["map"].values():
        dev = f"{base}-{n}"
        n += 1
    bus.ensure(dev)
    label = name or " ".join(x for x in (str(e["model"]), f"K{e['channel']}" if e.get("channel") not in (None, "") else "",
                                         f"#{e['id']}" if e.get("id") not in (None, "") else "") if x)
    q("UPDATE devices SET comp='sensor:0', app='Funk 433', gen=0, model=?, name=COALESCE(NULLIF(name,''), ?), info=? "
      "WHERE id=?", (str(e["model"])[:60], label[:80], json.dumps({"rtl": {"key": key, "model": e["model"],
                                                                          "channel": e.get("channel"), "id": e.get("id")}}),
                     dev))
    c["map"][key] = dev
    c["ignore"] = [k for k in c["ignore"] if k != key]
    set_setting("rtl433", c)
    d = {"model": e["model"], "channel": e.get("channel"), "id": e.get("id"), **(e.get("raw") or {})}
    _apply(dev, key, d, e.get("vals") or {}, e.get("src"))
    alert(dev, "info", f"Funkfühler {e['model']} „{label}“ übernommen", push=False)
    return dev


def assign(key, dev):
    """Neuen Sender (z. B. nach Batteriewechsel neue ID) einem vorhandenen Funkfuehler zuordnen."""
    import bus
    if not is_rtl(dev) or not bus.known(dev):
        raise ValueError("Gerät ist kein Funkfühler")
    with _lock:
        e = FOUND.get(key)
    if not e:
        raise ValueError("Sensor nicht in der Liste „Empfangen“")
    c = cfg()
    c["map"] = {k: v for k, v in c["map"].items() if v != dev}
    c["map"][key] = dev
    set_setting("rtl433", c)
    r = q("SELECT info FROM devices WHERE id=?", (dev,), one=True)
    info = json.loads(r["info"] or "{}") if r else {}
    info["rtl"] = {"key": key, "model": e["model"], "channel": e.get("channel"), "id": e.get("id")}
    q("UPDATE devices SET info=?, model=? WHERE id=?", (json.dumps(info), str(e["model"])[:60], dev))
    d = {"model": e["model"], "channel": e.get("channel"), "id": e.get("id"), **(e.get("raw") or {})}
    _apply(dev, key, d, e.get("vals") or {}, e.get("src"))
    return dev


def forget(dev):
    """Geraet in der Cloud geloescht: Zuordnung loesen, Sender bleibt in „Empfangen“."""
    c = cfg()
    keys = [k for k, v in c["map"].items() if v == dev]
    if keys:
        for k in keys:
            c["map"].pop(k, None)
        set_setting("rtl433", c)
    return 0


# ======================= Mitschnitt =======================
def _capture(dev, payload, now):
    try:
        pulses = unpack(payload)
    except Exception:
        return
    CAP_DIR.mkdir(parents=True, exist_ok=True)
    c = CAPS.get(dev)
    if not c or now - c["last"] > 5:
        name = f"capture-{_slug(dev)}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}.txt"
        c = CAPS[dev] = {"file": name, "n": 0, "last": now, "start": now, "done": False, "decoded": None}
        files = sorted(CAP_DIR.glob("capture-*.txt"))
        for f in files[:-9]:                    # hoechstens 10 Mitschnitte behalten
            try:
                f.unlink()
            except OSError:
                pass
    with open(CAP_DIR / c["file"], "a") as f:
        f.write(" ".join(str(d if lv else -d) for lv, d in pulses) + "\n")
    c["n"] += len(pulses)
    c["last"] = now
    c["done"] = False


def _finish_captures():
    """Mitschnitt zu Ende (5 s nichts mehr): komplett durch rtl_433 schicken (an langen Pausen getrennt)."""
    now = time.time()
    for dev, c in list(CAPS.items()):
        if c["done"] or now - c["last"] < 5:
            continue
        c["done"] = True
        try:
            vals = []
            for line in open(CAP_DIR / c["file"]):
                vals += [int(x) for x in line.split()]
            blocks, cur = [], []
            for x in vals:
                cur.append((1 if x > 0 else 0, abs(x)))
                if x < 0 and abs(x) >= 30000 and len(cur) > 1:
                    blocks.append(cur)
                    cur = []
            if cur:
                blocks.append(cur)
            text = "".join(to_ook(b) for b in blocks if len(b) >= 16)
            found = decode_ook(text, timeout=30)
            keys = [k for k in (_note(d, dev, time.time()) for d in found) if k]
            c["decoded"] = sorted(set(keys))
        except Exception as e:
            print("Funk: Mitschnitt", e, flush=True)


def captures():
    out = []
    if CAP_DIR.exists():
        for f in sorted(CAP_DIR.glob("capture-*.txt"), reverse=True):
            meta = next((c for c in CAPS.values() if c["file"] == f.name), {})
            out.append({"file": f.name, "size": f.stat().st_size, "ts": f.stat().st_mtime,
                        "pulses": meta.get("n"), "decoded": meta.get("decoded"), "running": not meta.get("done", True)})
    return out


# ======================= Ablauf =======================
def _worker():
    while True:
        kind, src, payload = _q.get()
        try:
            _handle(kind, src, payload)
        except Exception as e:
            print("Funk:", e, flush=True)


def _offline():
    import bus
    lim = time.time() - max(2, int(cfg()["timeout_min"] or 20)) * 60
    for r in q("SELECT id FROM devices WHERE id LIKE 'rtl-%' AND online=1 AND COALESCE(last_seen,0)<?", (lim,)):
        bus.seen(r["id"], online=False)


def _save():
    if not _dirty["found"]:
        return
    _dirty["found"] = False
    c = cfg()
    lim = time.time() - max(1, int(c["keep_days"])) * 86400
    with _lock:
        for k in [k for k, e in FOUND.items() if e["last"] < lim and k not in c["map"]]:
            FOUND.pop(k, None)
        data = list(FOUND.values())
    set_setting("rtl433_found", data)


def _loop():
    n = 0
    while True:
        time.sleep(10)
        n += 1
        try:
            _finish_captures()
            if n % 3 == 0:
                _offline()
            if n % 12 == 0:
                _save()
        except Exception as e:
            print("Funk:", e, flush=True)


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if not ENABLED:
        return
    for e in setting("rtl433_found") or []:
        if isinstance(e, dict) and e.get("key"):
            FOUND[e["key"]] = e
    threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_loop, daemon=True).start()


def flush_now():
    _dirty["found"] = True
    _save()


# ======================= API =======================
def bridges():
    return [dict(r) for r in q("SELECT id, name, online, ver, model FROM devices WHERE (model LIKE '%RFBRIDGE%' OR "
                                "id LIKE '%rfbridge%') AND id NOT LIKE '%~%' ORDER BY name")]


def _found_view():
    c = cfg()
    names = {r["id"]: r["name"] for r in q("SELECT id, name FROM devices WHERE id LIKE 'rtl-%'")}
    out = []
    with _lock:
        items = [dict(e) for e in FOUND.values()]
    for e in items:
        dev = c["map"].get(e["key"])
        out.append({"key": e["key"], "model": e.get("model"), "channel": e.get("channel"), "id": e.get("id"),
                    "protocol": e.get("protocol"), "first": e.get("first"), "last": e.get("last"),
                    "count": e.get("count"), "interval": interval(e), "vals": e.get("vals") or {},
                    "src": e.get("src"), "src_name": dev_name(e["src"]) if e.get("src") in names or
                    (e.get("src") or "").count("-") >= 2 else e.get("src"),
                    "weather": e.get("weather"), "twins": e.get("twins") or [], "dev": dev,
                    "dev_name": names.get(dev) if dev else None, "ignored": e["key"] in c["ignore"],
                    "type": e.get("type")})
    out.sort(key=lambda x: (not x["dev"], not x["weather"], -(x["last"] or 0)))
    return out


async def _bridge_status():
    """Alle RF Bridges gleichzeitig fragen (RF.GetStatus), damit eine haengende Bridge die Seite nicht aufhaelt."""
    import asyncio

    async def one(b):
        st = None
        if b["online"] and BUS:
            try:
                st = await asyncio.wait_for(asyncio.to_thread(BUS.rpc, b["id"], "RF.GetStatus", None, 3), 4)
            except Exception:
                st = None
        d = (st or {}).get("direct") or {}
        return {"dev": b["id"], "name": b["name"] or b["id"], "online": bool(b["online"]), "ver": b["ver"],
                "known": st is not None, "direct": d, "supported": st is not None and "direct" in st,
                "src": SOURCES.get(b["id"])}
    return list(await asyncio.gather(*(one(b) for b in bridges())))


@router.get("/api/rtl433")
async def api_view(request: Request):
    need(request, "admin")
    c = cfg()
    return {"enabled": ENABLED, "bin": bool(BIN), "version": version(), "cfg": {k: c[k] for k in ("timeout_min", "topics", "tpms", "keep_days")},
            "bridges": await _bridge_status(),
            "sources": [{"name": k, **v} for k, v in SOURCES.items() if v["kind"] == "mqtt"],
            "found": _found_view(), "unknown": [{k: u[k] for k in ("ts", "src", "n", "sum")} for u in UNKNOWN],
            "captures": captures(),
            "devices": [dict(r) for r in q("SELECT id, name FROM devices WHERE id LIKE 'rtl-%' ORDER BY name")]}


@router.get("/api/rtl433/unknown/{i}")
def api_unknown(i: int, request: Request):
    need(request, "admin")
    with _lock:
        if i < 0 or i >= len(UNKNOWN):
            raise HTTPException(404, "Nicht mehr vorhanden")
        return UNKNOWN[i]


@router.post("/api/rtl433/config")
async def api_cfg(request: Request):
    need(request, "admin")
    d = await request.json()
    c = cfg()
    if "timeout_min" in d:
        try:
            c["timeout_min"] = max(2, min(1440, int(d["timeout_min"])))
        except (TypeError, ValueError):
            raise HTTPException(400, "Offline nach: Minuten")
    if "topics" in d:
        t = d["topics"]
        if isinstance(t, str):
            t = [x.strip() for x in re.split(r"[\n,]", t)]
        c["topics"] = [x for x in (t or []) if x and len(x) < 200 and not x.startswith("$")][:10]
    if "tpms" in d:
        c["tpms"] = bool(d["tpms"])
    if "keep_days" in d:
        c["keep_days"] = max(1, min(365, int(d["keep_days"] or 14)))
    set_setting("rtl433", c)
    resubscribe()
    return await api_view(request)


@router.post("/api/rtl433/adopt")
async def api_adopt(request: Request):
    import asyncio
    need(request, "admin")
    d = await request.json()
    try:
        dev = await asyncio.to_thread(adopt, str(d.get("key") or ""), (str(d.get("name") or "").strip() or None))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"dev": dev}


@router.post("/api/rtl433/assign")
async def api_assign(request: Request):
    import asyncio
    need(request, "admin")
    d = await request.json()
    try:
        dev = await asyncio.to_thread(assign, str(d.get("key") or ""), str(d.get("dev") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"dev": dev}


@router.post("/api/rtl433/ignore")
async def api_ignore(request: Request):
    need(request, "admin")
    d = await request.json()
    key = str(d.get("key") or "")
    c = cfg()
    c["ignore"] = [k for k in c["ignore"] if k != key] + ([key] if d.get("on", True) else [])
    set_setting("rtl433", c)
    return {"ok": True}


@router.post("/api/rtl433/remove")
async def api_remove(request: Request):
    """Eintrag aus „Empfangen“ entfernen (kommt wieder, wenn der Sender erneut empfangen wird)."""
    need(request, "admin")
    key = str((await request.json()).get("key") or "")
    if key in cfg()["map"]:
        raise HTTPException(400, "Sender ist einem Gerät zugeordnet – erst das Gerät entfernen")
    with _lock:
        FOUND.pop(key, None)
    flush_now()
    return {"ok": True}


@router.post("/api/rtl433/bridge")
async def api_bridge(request: Request):
    """Direktempfang an einer RF Bridge ein-/ausschalten bzw. einstellen (RF.SetConfig direct)."""
    import asyncio
    need(request, "admin")
    d = await request.json()
    dev = str(d.get("dev") or "")
    if dev not in [b["id"] for b in bridges()]:
        raise HTTPException(404, "Keine RF Bridge")
    direct = {k: d[k] for k in ("enable", "pin", "min_us", "min_pulses", "gap_us") if k in d}
    try:
        r = await asyncio.to_thread(BUS.rpc, dev, "RF.SetConfig", {"config": {"direct": direct}}, 6)
    except Exception as e:
        raise HTTPException(502, f"{dev_name(dev)}: {e}")
    if "direct" not in (r or {}):
        raise HTTPException(400, f"{dev_name(dev)}: Firmware kennt den Direktempfang noch nicht – Pagurus OS aktualisieren")
    return r


@router.post("/api/rtl433/capture")
async def api_capture(request: Request):
    import asyncio
    need(request, "admin")
    d = await request.json()
    dev = str(d.get("dev") or "")
    s = max(5, min(60, int(d.get("s") or 20)))
    try:
        return await asyncio.to_thread(BUS.rpc, dev, "RF.Capture", {"s": s}, 6)
    except Exception as e:
        raise HTTPException(502, f"{dev_name(dev)}: {e}")


@router.get("/api/rtl433/capture/{name}")
def api_capture_file(name: str, request: Request):
    need(request, "admin")
    if not re.fullmatch(r"capture-[a-z0-9-]+-\d{8}-\d{6}\.txt", name):
        raise HTTPException(404, "Unbekannt")
    p = CAP_DIR / name
    if not p.exists():
        raise HTTPException(404, "Unbekannt")
    return PlainTextResponse(p.read_text(), headers={"Content-Disposition": f'attachment; filename="{name}"'})
