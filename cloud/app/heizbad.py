# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Heizung & Bad auf einer Tafel (Tablet mit Tuerspion-App): dieselbe Anzeige und Bedienung wie das AZ-Touch-
Display (esp32/src/disp_aztouch.h), nur dass die Cloud die Quellen abfragt und das Tablet die Seite zeigt.

Quellen (Tafel-Einstellung heiz, Vorbelegung aus einem RiffOS-AZ-Touch per „vom AZ-Touch übernehmen“):
- Warmwasser-Logik (Shelly-Script): http://<ww_ip>/script/<ww_sid>/status (aeltere Logik: api_data), Boost per
  boost_trigger.
- Zirkulation: Shelly Switch.GetStatus/Set id 0, Leitungstemperatur Temperature.GetStatus id <zirk_tid>.
- Heizluefter Bad (Shelly-Script ab v11): KVS hl_state, hl_cfg (Soll t, on, boost), hl_stats (d0 = kWh heute);
  Befehle KVS hl_cmd boost_on/boost_off/ack. Die Regelung bleibt im Script – hier wird nur der KVS geschrieben.

Aufwecken (Tafel-Einstellung wake, Liste "Geraet|input:N"): meldet ein Eingang (z. B. Bewegungsmelder am Dimmer)
state true, wird das Tablet hell (door_state liefert wake = Zeitstempel, tuer.html ruft wake())."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from core import q

TIMEOUT = 2.5
SOLL_MIN, SOLL_MAX = 5.0, 28.0
KEYS = {"ww_ip": str, "ww_sid": int, "zirk_ip": str, "zirk_tid": int, "hl_ip": str, "hl_name": str}
_pool = ThreadPoolExecutor(4, thread_name_prefix="heizbad")
_cache = {}                 # json(cfg) -> (ts, state)
WAKE = {}                   # Tafel-ID -> Zeitpunkt des letzten Aufweckens


def _ip(s):
    s = str(s or "").strip()
    if s.startswith("http://"):
        s = s[7:]
    return s.strip("/")[:64]


def clean(c):
    """Quellen-Einstellung aufraeumen (None = keine)."""
    if not isinstance(c, dict):
        return None
    out = {}
    for k, t in KEYS.items():
        v = c.get(k)
        if v in (None, ""):
            continue
        try:
            out[k] = _ip(v) if k.endswith("_ip") else str(v).strip()[:30] if t is str else int(v)
        except (TypeError, ValueError):
            pass
    out = {k: v for k, v in out.items() if v not in ("", None)}
    return out if any(out.get(k) for k in ("ww_ip", "zirk_ip", "hl_ip")) else None


def clean_wake(v):
    if not isinstance(v, list):
        return None
    out = [str(x)[:100] for x in v if isinstance(x, str) and "|input:" in x]
    return out[:8] or None


# ---------------- HTTP ----------------
def _get(url):
    with urllib.request.urlopen(url, timeout=TIMEOUT) as r:
        if r.status != 200:
            raise OSError(f"HTTP {r.status}")
        return json.loads(r.read(8192).decode("utf-8", "replace") or "null")


def _post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read(8192).decode("utf-8", "replace") or "null")


def _err(e):
    s = str(getattr(e, "reason", "") or e)
    return "keine Antwort" if "timed out" in s or "refused" in s or "No route" in s else s[:60]


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ---------------- Warmwasser-Logik ----------------
def _ww_url(c, ep):
    return f"http://{c['ww_ip']}/script/{c.get('ww_sid', 1)}/{ep}"


def _burner(ip):
    """Brennerstoerung erkennt heizung.py (Leistung am Brenner-Relais) – nur fuer dieselbe Warmwasser-Logik."""
    import heizung
    return bool(heizung.burner_ip() == ip and heizung.burner_fault())


def fetch_ww(c):
    if not c.get("ww_ip"):
        return {"configured": False}
    try:
        try:
            d = _get(_ww_url(c, "status"))
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            d = _get(_ww_url(c, "api_data"))           # Logik vor V13
        f = str(d.get("fault") or "").replace("speicher", "Speicher").replace("kessel", "Kessel").replace(",", ", ")
        boost = d["boost_manual"] if isinstance(d.get("boost_manual"), bool) else d.get("boost") == 1
        return {"configured": True, "ok": True, "s": _num(d.get("temp_s")), "k": _num(d.get("temp_k")),
                "r": _num(d.get("temp_r")), "soll": _num(d.get("soll")), "mode": str(d.get("mode") or ""), "pump": d.get("pump") == 1,
                "burn": d.get("burn") == 1, "cons": _num(d.get("cons_today")) or 0.0, "boost": bool(boost), "fault": f, "bf": _burner(c["ww_ip"])}
    except Exception as e:
        return {"configured": True, "ok": False, "err": _err(e)}


def fetch_zirk(c):
    if not c.get("zirk_ip"):
        return {"configured": False}
    try:
        d = _get(f"http://{c['zirk_ip']}/rpc/Switch.GetStatus?id=0")
        out = {"configured": True, "ok": True, "on": bool(d.get("output")), "t": None}
        tid = c.get("zirk_tid", 101)
        if tid is not None and tid >= 0:
            try:
                t = _num(_get(f"http://{c['zirk_ip']}/rpc/Temperature.GetStatus?id={tid}").get("tC"))
                if t is not None and -50 < t < 150:
                    out["t"] = t
            except Exception:
                pass
        return out
    except Exception as e:
        return {"configured": True, "ok": False, "err": _err(e)}


# ---------------- Heizluefter Bad (KVS) ----------------
def _kvs(c, key):
    d = _get(f"http://{c['hl_ip']}/rpc/KVS.Get?key=" + urllib.parse.quote(json.dumps(key)))
    v = d.get("value")
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def _kvs_many(c):
    """Alle hl_*-Schluessel auf einmal (ein Aufruf statt drei)."""
    d = _get(f"http://{c['hl_ip']}/rpc/KVS.GetMany?match=" + urllib.parse.quote(json.dumps("hl_*")))
    out = {}
    items = d.get("items") or []
    if isinstance(items, dict):                      # aeltere Shelly-Firmware: {key: {value, etag}}
        items = [{"key": k, **v} for k, v in items.items()]
    for it in items:
        v = it.get("value")
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        out[it.get("key")] = v
    return out


def _kvs_set(c, key, value):
    _post(f"http://{c['hl_ip']}/rpc", {"id": 1, "method": "KVS.Set", "params": {"key": key, "value": value}})


def _status(st, heat, boost, soll, err):
    if err:
        return "Störung: " + err, "red"
    if "FENSTER" in st:
        return "Fenster offen", "blue"
    if "FROST" in st:
        return "Frostschutz heizt", "blue"
    if heat:
        return ("Heizt (Boost)" if boost else f"Heizt auf {soll:.1f} °C".replace(".", ",") if soll is not None
                else "Heizt"), "orange"
    if "VORLAUF" in st:
        return "Vorlauf (Lüfter)", "text"
    if "NACHLAUF" in st:
        return "Nachlauf (Lüfter)", "text"
    if "BEREIT" in st:
        return "Bereit, Soll erreicht", "teal"
    if "PAUSE" in st:
        return st.strip(), "dim"
    return "Aus", "dim"


def _strip_emoji(s):
    return "".join(ch for ch in str(s or "") if ord(ch) < 0x2000 or ch == "°").strip()


def fetch_bad(c):
    if not c.get("hl_ip"):
        return {"configured": False}
    out = {"configured": True, "name": c.get("hl_name") or "Bad"}
    try:
        kv = _kvs_many(c)
        d = kv.get("hl_state")
        if not isinstance(d, dict):
            raise ValueError("hl_state fehlt")
    except Exception as e:
        return {**out, "ok": False, "err": _err(e)}
    soll, bmin, on_cfg, today = None, 30, None, None
    try:
        cf = kv.get("hl_cfg")
        if isinstance(cf, (int, float)):
            soll = float(cf)
        elif isinstance(cf, dict):
            soll = _num(cf.get("t"))
            bmin = int(cf.get("boost") or 30)
            on_cfg = cf.get("on") if isinstance(cf.get("on"), bool) else None
    except Exception:
        pass
    try:
        s = kv.get("hl_stats")
        today = _num(s.get("d0")) if isinstance(s, dict) else None
    except Exception:
        pass
    st = str(d.get("status") or "")
    heat, boost = bool(d.get("isH")), bool(d.get("isB"))
    err = _strip_emoji(d.get("err"))
    pwr = d.get("pwr")
    try:
        pwr = int(float(pwr or 0))
    except (TypeError, ValueError):
        pwr = 0
    text, col = _status(st, heat, boost, soll, err)
    on = d["on"] if isinstance(d.get("on"), bool) else on_cfg
    return {**out, "ok": True, "temp": _num(d.get("temp")), "soll": soll, "on": bool(on), "boost": boost,
            "rest": int(d.get("rest") or 0), "boost_min": bmin, "pwr": pwr, "heat": heat,
            "fan": heat or "VORLAUF" in st or "NACHLAUF" in st, "win": d.get("winOpen") is True, "err": err,
            "status": text, "col": col, "today": today}


# ---------------- Zustand / Befehle ----------------
def state(c, max_age=2.0):
    """Alle drei Quellen parallel lesen (kurz zwischengespeichert, mehrere Tablets teilen sich die Abfrage)."""
    if not c:
        return {"configured": False}
    key = json.dumps(c, sort_keys=True)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    fw, fz, fb = _pool.submit(fetch_ww, c), _pool.submit(fetch_zirk, c), _pool.submit(fetch_bad, c)
    st = {"configured": True, "ww": fw.result(), "zirk": fz.result(), "bad": fb.result(), "ts": time.time()}
    _cache[key] = (time.time(), st)
    return st


def _hl_cfg_update(c, **kw):
    """hl_cfg lesen und nur die genannten Felder aendern – nichts anderes ueberschreiben."""
    cf = _kvs(c, "hl_cfg")
    if not isinstance(cf, dict):
        raise RuntimeError("Heizlüfter: Einstellungen nicht lesbar")
    cf.update(kw)
    _kvs_set(c, "hl_cfg", json.dumps(cf, separators=(",", ":")))


def act(c, a, v=None):
    """boost | zirk (v: true/false/None = umschalten) | soll (v °C) | bad_on (v bool) | bad_boost"""
    if not c:
        raise RuntimeError("Keine Heizungsquellen eingestellt")
    _cache.clear()
    try:
        if a == "boost":
            if not c.get("ww_ip"):
                raise RuntimeError("Warmwasser-Logik nicht eingestellt")
            _get(_ww_url(c, "boost_trigger"))
        elif a == "zirk":
            if not c.get("zirk_ip"):
                raise RuntimeError("Zirkulation nicht eingestellt")
            if v is None:
                v = not _get(f"http://{c['zirk_ip']}/rpc/Switch.GetStatus?id=0").get("output")
            _get(f"http://{c['zirk_ip']}/rpc/Switch.Set?id=0&on={'true' if v else 'false'}")
        elif a in ("soll", "bad_on", "bad_boost"):
            if not c.get("hl_ip"):
                raise RuntimeError("Heizlüfter nicht eingestellt")
            if a == "soll":
                t = round(max(SOLL_MIN, min(SOLL_MAX, float(v))) * 2) / 2
                _hl_cfg_update(c, t=t)
            elif a == "bad_on":
                _hl_cfg_update(c, on=bool(v))            # ueber hl_cfg: gleichzeitiger Sollwert geht nicht verloren
            else:
                d = _kvs(c, "hl_state") or {}
                if isinstance(d, dict) and _strip_emoji(d.get("err")):
                    _kvs_set(c, "hl_cmd", "ack")
                else:
                    _kvs_set(c, "hl_cmd", "boost_off" if isinstance(d, dict) and d.get("isB") else "boost_on")
        else:
            raise ValueError("Unbekannte Aktion")
    except (ValueError, RuntimeError):
        raise
    except Exception as e:
        raise RuntimeError(_err(e))
    return {"ok": True}


def from_aztouch(dev_id=None):
    """Quellen aus einem RiffOS-AZ-Touch (display:0-Konfiguration) uebernehmen."""
    sql = "SELECT id, ip FROM devices WHERE id LIKE 'pagurus-aztouch-%' OR id LIKE 'hermit-aztouch-%'"
    rows = [r for r in q(sql) if r["ip"] and (not dev_id or r["id"] == dev_id)]
    for r in rows:
        try:
            d = _get(f"http://{r['ip']}/rpc/Display.GetConfig")
            return clean({"ww_ip": d.get("ww_ip"), "ww_sid": d.get("ww_sid"), "zirk_ip": d.get("zirk_ip"),
                          "zirk_tid": d.get("zirk_tid"), "hl_ip": d.get("hl_ip"), "hl_name": d.get("hl_name")})
        except Exception:
            continue
    raise RuntimeError("Kein erreichbares AZ-Touch-Display gefunden")


# ---------------- Aufwecken ----------------
ACTIVE = {}                 # "Geraet|input:N" -> seit wann true (Bewegung haelt das Tablet hell)
ACTIVE_MAX_S = 1800         # laenger true: als haengend betrachten, Tablet darf wieder dunkel werden


def on_input(dev, comp, d):
    """Eingang meldet Zustand (Schaltermodus, z. B. Bewegungsmelder am Dimmer): bei true Tafeln aufwecken,
    solange true bleibt das Tablet hell."""
    if not isinstance(d, dict) or not isinstance(d.get("state"), bool):
        return
    key = f"{dev}|{comp}"
    if not d["state"]:
        ACTIVE.pop(key, None)
        return
    if key in ACTIVE:
        return                                   # Wiederholung desselben Zustands: kein neues Aufwecken
    ACTIVE[key] = time.time()
    for r in q("SELECT id, cfg FROM panels WHERE cfg LIKE ?", (f"%{dev}%",)):
        try:
            if key in (json.loads(r["cfg"] or "{}").get("wake") or []):
                wake(r["id"])
        except ValueError:
            pass


def wake(pid):
    WAKE[int(pid)] = time.time()


def awake(keys):
    """Haelt gerade ein Aufweck-Eingang dieser Tafel (Bewegung) an?"""
    now = time.time()
    return any(now - ACTIVE[k] < ACTIVE_MAX_S for k in keys or [] if k in ACTIVE)
