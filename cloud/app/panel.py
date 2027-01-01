# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Wandtafeln: eigene Bedienseite fuer das Shelly Wall Display (Einstellungen -> Home Assistant -> URL) oder
jedes andere Tablet. Zugang ueber einen geheimen Schluessel in der Adresse, ohne Anmeldung – deshalb sieht und
bedient die Seite nur die Kacheln, die fuer diese Tafel ausgewaehlt sind.

Tuerspion (Pagurus-Anzeige ESP32-8048S070 oder Tablet): eine Tafel mit Kamera(s) und Nuki-Schloss. /wd/<key>/door
liefert Schloss, Kameras, Klingel- und Gesichts-Ereignisse (Long-Polling), /wd/<key>/snap/<kamera>.jpg das Bild.
Oeffnen/Aufschliessen ueber eine Tafel verlangt die Tuer-PIN der Tafel, wenn eine gesetzt ist (5 Fehlversuche ->
5 min Sperre)."""
import hashlib
import hmac
import json
import re
import secrets
import time

from core import q, qid

CLIMATE_KEYS = ("on", "mode", "target_C", "fan", "swing_v", "swing_h", "eco", "turbo", "mute", "sleep", "display")


def init_db():
    q("""CREATE TABLE IF NOT EXISTS panels(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, token TEXT UNIQUE,
         tiles TEXT DEFAULT '[]', control INTEGER DEFAULT 1, created REAL)""")
    cols = [r["name"] for r in q("PRAGMA table_info(panels)")]
    if "bind" not in cols:                                     # an ein Geraet (Wall Display) oder eine IP gebunden
        q("ALTER TABLE panels ADD COLUMN bind TEXT")
    if "pin" not in cols:                                      # Tuer-PIN (salt$sha256) fuer Oeffnen/Aufschliessen
        q("ALTER TABLE panels ADD COLUMN pin TEXT")
    if "kind" not in cols:                                     # '' = Tafel/Tuerspion, 'aussen' = Aussenstelle
        q("ALTER TABLE panels ADD COLUMN kind TEXT DEFAULT ''")
    if "cfg" not in cols:                                      # JSON: Aussenstelle (Begruessung, Vorlagen …)
        q("ALTER TABLE panels ADD COLUMN cfg TEXT")


def bind_ip(bind):
    """Bindung -> aktuelle IP: Geraete-ID (IP aus der Cloud, folgt DHCP-Wechseln) oder feste IP."""
    if not bind:
        return None
    r = q("SELECT ip FROM devices WHERE id=?", (bind,), one=True)
    return (r["ip"] if r else None) or (bind if bind.count(".") == 3 else None)


SEEN = {}            # Tafel-ID -> letzte Anfrage an /door (Long-Poll); fehlt = seit Cloud-Start nicht verbunden


def all_panels():
    return [{"id": r["id"], "name": r["name"], "token": r["token"], "tiles": json.loads(r["tiles"] or "[]"),
             "control": bool(r["control"]), "bind": r["bind"] or "", "bind_ip": bind_ip(r["bind"]),
             "pin_set": bool(r["pin"]), "seen": SEEN.get(r["id"]), "kind": r["kind"] or "", "cfg": aussen_cfg(r) or haus_cfg(r)}
            for r in q("SELECT * FROM panels ORDER BY name")]


def by_ip(ip):
    """Tafel fuer diesen Absender (kurze Adresse ohne Schluessel)."""
    if not ip:
        return None
    for r in q("SELECT * FROM panels WHERE bind IS NOT NULL AND bind!=''"):
        if bind_ip(r["bind"]) == ip:
            return r
    return None


def by_id(pid):
    return q("SELECT * FROM panels WHERE id=?", (int(pid),), one=True)


def by_token(tok):
    return q("SELECT * FROM panels WHERE token=?", (tok,), one=True) if tok else None


def save(d):
    tiles = []
    for t in d.get("tiles") or []:
        k, v = str(t).partition(":")[0], str(t).partition(":")[2]
        if k in ("dev", "scene") and v:
            tiles.append(f"{k}:{v}")
    name = str(d.get("name") or "Wandtafel").strip()[:40]
    ctl = 1 if d.get("control", True) else 0
    bind = str(d.get("bind") or "").strip()[:80] or None
    pin = str(d.get("pin") or "").strip()
    if pin and not (pin.isdigit() and 4 <= len(pin) <= 8):
        raise ValueError("Tür-PIN: 4 bis 8 Ziffern")
    old = q("SELECT kind, cfg FROM panels WHERE id=?", (int(d["id"]),), one=True) if d.get("id") else None
    if old and "kind" not in d:                 # z. B. „an Tafel binden“: Art und Einstellungen behalten
        kind, cfg = old["kind"] or "", json.loads(old["cfg"]) if old["cfg"] else None
    else:
        kind = "aussen" if d.get("kind") == "aussen" else ""
        cfg = _clean_cfg(d.get("cfg") or {}) if kind else _clean_haus(d.get("cfg") or {})
        if not kind and old and old["cfg"]:     # Radio stellt der Reiter Multimedia ein – hier nur mitnehmen
            try:
                oc = json.loads(old["cfg"])
            except ValueError:
                oc = {}
            new = d.get("cfg") or {}
            keep = {k: oc[k] for k in ("sender", "sender_own", "radio_set") if oc.get(k) and k not in new
                    and not (k == "sender" and "sender_text" in new)}
            if keep:
                cfg = {**(cfg or {}), **keep}
        if cfg and cfg.get("sender") and old and old["cfg"]:   # Senderlogos (vom Tablet gesucht) behalten
            try:
                icons = {x.get("u"): x.get("i") for x in (json.loads(old["cfg"]).get("sender") or []) if x.get("i")}
            except (ValueError, AttributeError):
                icons = {}
            for x in cfg["sender"]:
                if not x.get("i") and icons.get(x["u"]):
                    x["i"] = icons[x["u"]]
    if d.get("id"):
        pid = int(d["id"])
        q("UPDATE panels SET name=?, tiles=?, control=?, bind=? WHERE id=?", (name, json.dumps(tiles), ctl, bind, pid))
    else:
        pid = qid("INSERT INTO panels(name, token, tiles, control, created, bind) VALUES(?,?,?,?,?,?)",
                  (name, secrets.token_urlsafe(18), json.dumps(tiles), ctl, time.time(), bind))
    q("UPDATE panels SET kind=?, cfg=? WHERE id=?", (kind, json.dumps(cfg, ensure_ascii=False) if cfg else None, pid))
    if pin:
        q("UPDATE panels SET pin=? WHERE id=?", (_pin_hash(pin), pid))
        _fails.pop(pid, None)
    elif d.get("pin_clear"):
        q("UPDATE panels SET pin=NULL WHERE id=?", (pid,))
    return pid


def new_token(pid):
    q("UPDATE panels SET token=? WHERE id=?", (secrets.token_urlsafe(18), pid))


def kind(d):
    c = d.get("comp") or ""
    s = d.get("status") or {}
    if c == "camera:0":
        return "camera"
    if c == "lock:0":
        return "lock"
    if c.startswith("cover:"):
        return "cover"
    if c.startswith("climate:"):
        return "climate"
    if c == "sensor:0":
        return "sensor"
    if c.startswith("pm1:") or s.get("meter_only"):
        return "meter"
    if "output" in s:
        return "light" if "brightness" in s else "switch"
    if "apower" in s:
        return "meter"
    return "info"


def _tile(d):
    s = d.get("status") or {}
    k = kind(d)
    t = {"id": "dev:" + d["id"], "k": k, "name": d.get("name") or d["id"], "room": d.get("room") or "",
         "online": bool(d.get("online")), "locked": bool(d.get("locked"))}
    m = d.get("meter") or {}
    if "apower" in s:
        t["w"] = s.get("apower")
    elif m.get("online") and m.get("apower") is not None:
        t["w"] = m.get("apower")
    if k in ("switch", "light"):
        t["on"] = bool(s.get("output"))
        if "brightness" in s:
            t["bri"] = s.get("brightness")
    elif k == "cover":
        t.update(state=s.get("state"), pos=s.get("current_pos"), posc=bool(s.get("pos_control")))
    elif k == "climate":
        room = s.get("ext_temperature_C", s.get("current_C"))
        import roomctl
        rc = roomctl.view(d["id"])
        tgt = s.get("target_C")
        if rc and rc["wish"] is not None:                 # Raumregelung: Wunsch und Raumfuehler zeigen
            tgt = rc["wish"]
            room = rc["room"] if rc["room"] is not None else room
        t.update(on=bool(s.get("output")), link=s.get("link") is not False, mode=s.get("mode"),
                 target=tgt, fan=s.get("fan"), room_C=room, hum=s.get("ext_humidity"),
                 outdoor=s.get("outdoor_C"), modes=s.get("modes") or ["cool", "heat", "dry", "fan", "auto"],
                 fans=s.get("fans") or ["auto", "low", "low_mid", "mid", "mid_high", "high"], step=s.get("step_C") or 1,
                 min=s.get("min_C") or 16, max=s.get("max_C") or 31,
                 zone=rc["zone"] if rc else None,
                 paused=(d.get("winopen") or {}).get("reason") if (d.get("winopen") or {}).get("paused") else None)
    elif k == "lock":
        t.update(lock_view(d["id"], s))
    elif k == "camera":
        t["motion"] = bool(s.get("motion"))
    elif k == "sensor":
        tc = s.get("temperature")
        hu = s.get("humidity")
        t.update(tC=tc.get("tC") if isinstance(tc, dict) else None, rh=hu.get("rh") if isinstance(hu, dict) else None,
                 lux=s.get("lux"), contact=s.get("contact"), motion=s.get("motion"), bat=s.get("battery"))
    return t


def state(p, devices):
    """Kacheln einer Tafel mit aktuellem Zustand. devices = Liste aus /api/devices (dev_row)."""
    by = {d["id"]: d for d in devices}
    for d in devices:                          # Kanaele aus zusammengefassten Karten auch einzeln erreichbar
        for c in d.get("channels") or []:
            by[c["id"]] = c
    scenes = {r["id"]: r["name"] for r in q("SELECT id, name FROM scenes")}
    tiles, sc = [], []
    for t in json.loads(p["tiles"] or "[]"):
        k, _, v = t.partition(":")
        if k == "dev" and v in by:
            tiles.append(_tile(by[v]))
        elif k == "scene" and v.isdigit() and int(v) in scenes:
            sc.append({"id": t, "name": scenes[int(v)]})
    return {"name": p["name"], "control": bool(p["control"]), "tiles": tiles, "scenes": sc, "pin": bool(p["pin"]),
            "outdoor": _outdoor(), "ts": time.time()}


def _outdoor():
    try:
        import shade
        wx = shade.WX
        return wx.get("temp") if wx.get("ok") else None
    except Exception:
        return None


def allowed(p, tile_id):
    return tile_id in json.loads(p["tiles"] or "[]")


# ======================= Tuer-PIN =======================
_fails = {}                  # Tafel-ID -> [Fehlversuche, gesperrt bis]
PIN_TRIES, PIN_BLOCK_S = 5, 300


def _pin_hash(pin, salt=None):
    salt = salt or secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 20000).hex()


def check_pin(p, pin):
    """None = ok, sonst Fehlertext. Ohne gesetzte PIN immer ok."""
    if not p["pin"]:
        return None
    f = _fails.setdefault(p["id"], [0, 0])
    if time.time() < f[1]:
        return f"Zu viele falsche PINs – gesperrt für {int(f[1] - time.time()) // 60 + 1} min"
    salt, _, h = p["pin"].partition("$")
    if pin and hmac.compare_digest(_pin_hash(str(pin), salt), p["pin"]):
        _fails.pop(p["id"], None)
        return None
    f[0] += 1
    if f[0] >= PIN_TRIES:
        f[0], f[1] = 0, time.time() + PIN_BLOCK_S
        return "PIN falsch – 5 Fehlversuche, 5 min gesperrt"
    return f"PIN falsch (noch {PIN_TRIES - f[0]} Versuche)"


# ======================= Tuerspion =======================
def lock_view(dev, s):
    """Nuki-Zustand fuer Tafel/Tuerspion."""
    try:
        import nuki
        p = nuki._pending.get(dev)              # seit 1.58.0 ein dict {nid, action, ts, ttl, resend}
        pending = p.get("action") if isinstance(p, dict) else None
    except Exception:
        pending = None
    return {"state": s.get("state"), "txt": s.get("state_txt") or "unbekannt", "door": s.get("door"),
            "door_txt": s.get("door_txt"), "bat": s.get("battery"), "bat_crit": bool(s.get("battery_critical")),
            "sleep": s.get("connected") is False, "pending": pending,
            "opener": s.get("type") == 2}


def _devs(ids):
    if not ids:
        return {}
    rows = q(f"SELECT id, name, online, status, comp, app, ip FROM devices WHERE id IN ({','.join('?' * len(ids))})",
             tuple(ids))
    return {r["id"]: r for r in rows}


def door_state(p, tok):
    """Zustand fuer den Tuerspion: erstes Schloss der Tafel, alle Kameras der Tafel, aktuell erkannte Gesichter."""
    ids = [t.partition(":")[2] for t in json.loads(p["tiles"] or "[]") if t.startswith("dev:")]
    rows = _devs(ids)
    lock, cams = None, []
    for i in ids:
        r = rows.get(i)
        if not r:
            continue
        st = json.loads(r["status"] or "{}")
        if r["comp"] == "lock:0" and not lock:
            lock = {"id": "dev:" + i, "name": r["name"] or i, "online": bool(r["online"]), **lock_view(i, st)}
        elif r["comp"] == "camera:0":
            cams.append({"id": i, "name": r["name"] or i, "online": bool(r["online"]),
                         "snap": f"/wd/{tok}/snap/{i}.jpg"})
    faces = {}
    try:
        import vision
        for c in cams:
            f = vision.current_faces(c["id"])
            if f:
                faces[c["id"]] = f
    except Exception:
        pass
    st = {"name": p["name"], "control": bool(p["control"]), "pin": bool(p["pin"]), "lock": lock, "cams": cams,
          "faces": faces, "talk": _talk(ids, rows), "peers": _peers(p["id"])}
    if (p["kind"] or "") == "aussen":
        st.update(kind="aussen", cfg=aussen_cfg(p), say=say_view(p["id"]))
    else:
        st["aussen"] = [{**a, "say": say_view(a["id"])} for a in aussen_list()]
        ic = inner_cfg(p) or {}
        st["haus"] = bool(ic.get("haus"))
        st["bad"] = bool(ic.get("bad"))
        st["notuer"] = bool(ic.get("notuer"))
        st["ww"] = bool((ic.get("heiz") or {}).get("ww_ip"))   # Warmwasser auf der Temperatur-Seite
        if ic.get("wake"):
            import heizbad
            st["wake"] = heizbad.WAKE.get(p["id"], 0)
            st["awake"] = heizbad.awake(ic["wake"])
        if ic.get("radio"):                              # Internetradio-Seite (Abspielen macht die Tuerspion-App)
            import radio
            st["radio"] = radio.sender(ic)
            st["rset"] = radio.view(ic)                  # Liste gemeinsam/eigen, Lautstaerken, Aus nach … min
        if ic.get("radio"):                              # Musik-Fernbedienung: Befehle an die App (musik.py)
            try:
                import musik
                mc = musik.tab_cmds(p["id"])
                if mc:
                    st["mcmd"] = mc
            except Exception:
                pass
        if (inner_cfg(p) or {}).get("post"):            # Telegram-Nachrichten mit Quittung (tafelpost.py)
            try:
                import tafelpost
                st["post"] = tafelpost.unread(p["id"])
            except Exception:
                st["post"] = []
    return st


def _peers(pid):
    try:
        import intercom
        return intercom.peers(pid)
    except Exception:
        return []


TALK_PORT = 7070


def _talk(ids, rows):
    """Sprechstelle (Pagurus OS Intercom, ESP32 Audio Kit): als Kachel auf der Tafel, sonst die einzige/erste im Netz.
    Das Tablet spricht sie direkt per UDP an (Adresse + Port)."""
    r = next((rows[i] for i in ids if i in rows and rows[i]["app"] == "Intercom"), None)
    if not r:                                   # Aussenstelle mit Raspberry Pi, die selbst spricht (aussen-pi/sprech.py)
        for a in q("SELECT * FROM panels WHERE kind='aussen' ORDER BY id"):
            c = aussen_cfg(a)
            ip = bind_ip(a["bind"])
            if c and c.get("talk") and ip:
                try:
                    import intercom
                    on = intercom.online(a["id"])
                except Exception:
                    on = True
                return {"id": f"aussen-{a['id']}", "name": a["name"], "ip": ip, "port": TALK_PORT, "online": on}
    if not r:
        r = q("SELECT id, name, online, status, ip FROM devices WHERE app='Intercom' AND hidden=0 "
              "ORDER BY online DESC, id LIMIT 1", one=True)
    if not r or not r["ip"]:
        return None
    st = json.loads(r["status"] or "{}")
    return {"id": r["id"], "name": r["name"] or r["id"], "ip": r["ip"], "port": int(st.get("port") or TALK_PORT),
            "online": bool(r["online"])}


def door_events(evs, cams, pid=None, all_rings=False):
    """Klingel/Gesicht-Ereignisse, die diese Tafel betreffen (Kameras der Tafel; Klingel ohne Kamera immer).
    Klingel mit eigener Stationsliste (panels) nur an diese Stationen."""
    cids = {c["id"] for c in cams}
    now = time.time()
    out = []
    for e in evs:
        if e["kind"] not in ("ring", "face"):
            continue
        ec = set(e.get("cams") or [])
        if e["kind"] == "face" and e.get("cam") not in cids:
            continue
        if e["kind"] == "ring" and all_rings:                # Aussenstelle: jede Klingel an dieser Tuer
            pass
        elif e["kind"] == "ring" and e.get("panels") and pid is not None:
            if pid not in e["panels"]:
                continue
        elif e["kind"] == "ring" and ec and cids and not (ec & cids):
            continue
        out.append({**e, "age": round(now - e["ts"], 1)})
    return out


def door_hash(st):
    return hashlib.md5(json.dumps(st, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


# ======================= Aussenstelle =======================
# Tablet draussen (z. B. hinter Plexiglas): zeigt Begruessung, nach dem Klingeln „Bitte warten“ und Nachrichten,
# die man an einer Station drinnen antippt („Wir kommen gleich“, „Paket bitte vor die Tuer“ …).
DEFAULT_MSGS = ["Wir kommen gleich!", "Bitte einen Moment Geduld.", "Bitte das Paket vor die Tür legen.",
                "Bitte das Paket beim Nachbarn abgeben.", "Wir sind gerade nicht zu Hause.",
                "Bitte später noch einmal klingeln."]
_say = {}                   # Tafel-ID der Aussenstelle -> {"text", "ts", "until", "from"}


def _clean_cfg(c):
    msgs = c.get("msgs")
    if isinstance(msgs, str):
        msgs = msgs.splitlines()
    msgs = [str(m).strip()[:120] for m in (msgs or []) if str(m).strip()][:12]
    try:
        show = max(10, min(600, int(c.get("show_s") or 60)))
    except (TypeError, ValueError):
        show = 60
    return {"welcome": str(c.get("welcome") or "").strip()[:80], "sub": str(c.get("sub") or "").strip()[:120],
            "wait": str(c.get("wait") or "").strip()[:120], "msgs": msgs or list(DEFAULT_MSGS), "show_s": show,
            "talk": bool(c.get("talk"))}     # Raspberry-Pi-Aussenstelle ist auch Tuersprechstelle (UDP 7070)


def aussen_cfg(r):
    if (r["kind"] or "") != "aussen":
        return None
    try:
        c = json.loads(r["cfg"] or "{}")
    except ValueError:
        c = {}
    return _clean_cfg(c)


def aussen_list():
    return [{"id": r["id"], "name": r["name"], "msgs": aussen_cfg(r)["msgs"]}
            for r in q("SELECT * FROM panels WHERE kind='aussen' ORDER BY name")]


def say(frm, text, to=None):
    """Nachricht einer Station an die Aussenstelle(n). Leerer Text loescht die Anzeige."""
    text = str(text or "").strip()[:200]
    rows = [r for r in q("SELECT * FROM panels WHERE kind='aussen'") if to in (None, r["id"])]
    if not rows:
        raise LookupError("Keine Außenstelle eingerichtet")
    now = time.time()
    for r in rows:
        if text:
            _say[r["id"]] = {"text": text, "ts": now, "until": now + aussen_cfg(r)["show_s"], "from": frm["name"]}
        else:
            _say.pop(r["id"], None)
    return [r["id"] for r in rows]


def say_view(pid):
    m = _say.get(pid)
    if not m or time.time() >= m["until"]:
        return None
    return {"text": m["text"], "ts": m["ts"], "until": m["until"], "from": m["from"]}


# ======================= Haussteuerung =======================
# Station drinnen (Tablet mit Tuerspion-App) als Haussteuerung: Seiten Licht & Schalter, Rollos, Heizung,
# Temperaturen und Tuer, jeweils nach Raeumen. Gilt fuer alle Geraete mit Raum – ohne Kachelauswahl. Bedienbar:
# Lampen und Schalter, Rollos, Klimageraete, FRITZ!DECT-Heizkoerperregler. Nicht: Taster/Tueroeffner (push),
# Schloesser, Kameras (die bleiben an den Kacheln der Tafel), gesperrte Geraete (not_locked).

HAUS_KINDS = ("light", "switch", "cover", "climate")
LIGHT_NAME = re.compile(r"licht|lampe|leuchte|led|spot|strahler|beleuchtung|light|lamp|deckenl|stehl|nachtl|dimm|bett",
                        re.I)


def _clean_haus(c):
    """Einstellungen einer Station drinnen: haus = Haussteuerung, post = Telegram-Nachrichten anzeigen (tafelpost),
    bad = Seite Heizung & Bad wie das AZ-Touch (heizbad.py) mit Quellen heiz, notuer = keine Tuer-Seite und keine
    Klingel, wake = Eingaenge ("Geraet|input:N", z. B. Bewegungsmelder), die das Tablet hell machen,
    radio = Internetradio-Seite (radio.py), sender = eigene Senderliste [{n, u, i?}] (fehlt = gemeinsame Liste),
    sender_own = beiseitegelegte eigene Liste, radio_set = Lautstaerken und Abschaltzeit."""
    import heizbad
    out = {k: True for k in ("haus", "post", "bad", "notuer", "radio") if c.get(k)}
    h = heizbad.clean(c.get("heiz"))
    if h:
        out["heiz"] = h
    w = heizbad.clean_wake(c.get("wake"))
    if w:
        out["wake"] = w
    if "sender_text" in c:                       # Textfeld der Tafel-Einstellung („Name | Adresse“ je Zeile)
        import radio
        lst = radio.parse_text(c.get("sender_text"))
        if lst:
            out["sender"] = lst
    elif c.get("sender"):
        import radio
        lst = radio.clean_sender(c.get("sender"))
        if lst:
            out["sender"] = lst
    if c.get("sender_own") or c.get("radio_set"):
        import radio
        lst, rs = radio.clean_sender(c.get("sender_own")), radio.clean_set(c.get("radio_set"))
        if lst:
            out["sender_own"] = lst
        if rs:
            out["radio_set"] = rs
    return out or None


def inner_cfg(r):
    if (r["kind"] or "") == "aussen" or not r["cfg"]:
        return None
    try:
        c = json.loads(r["cfg"])
    except ValueError:
        return None
    return _clean_haus(c) if isinstance(c, dict) else None


haus_cfg = inner_cfg


def haus_on(p):
    return bool((inner_cfg(p) or {}).get("haus"))


def bad_on(p):
    return bool((inner_cfg(p) or {}).get("bad"))


def haus_dev_ok(d):
    """Darf die Haussteuerung dieses Geraet (dev_row) schalten?"""
    return not d.get("push") and not d.get("meter_hidden") and not (d.get("status") or {}).get("meter_only") \
        and (d.get("comp") == "thermostat:0" or kind(d) in HAUS_KINDS)


def _temps(d):
    """Raumtemperaturen eines Geraets: Fuehler (auch FRITZ!DECT, Zigbee, H&T), Raumwert von Klimaanlage und
    Heizkoerperregler, Add-on-Fuehler. Keine Chip-Temperaturen von Schaltern, Rollos und Messgeraeten."""
    s = d.get("status") or {}
    c = d.get("comp") or ""
    nm = d.get("name") or d["id"]
    on = bool(d.get("online"))
    out = []

    def add(i, t, rh, src):
        if isinstance(t, (int, float)):
            out.append({"id": i, "name": nm, "t": t, "rh": rh if isinstance(rh, (int, float)) else None,
                        "on": on, "src": src})
    if c.startswith("climate:"):
        t = s.get("ext_temperature_C", s.get("current_C"))
        try:
            import roomctl
            rc = roomctl.view(d["id"])
            if rc and rc["room"] is not None:
                t = rc["room"]
        except Exception:
            pass
        add(d["id"], t, s.get("ext_humidity"), "climate")
    elif c == "thermostat:0":
        add(d["id"], s.get("current_C"), None, "climate")
    elif not ("output" in s or "apower" in s or c.startswith(("cover:", "pm1:"))):
        tc, hu = s.get("temperature"), s.get("humidity")
        add(d["id"], tc.get("tC") if isinstance(tc, dict) else None, hu.get("rh") if isinstance(hu, dict) else None,
            "sensor")
    for x in d.get("addon") or []:
        if str(x.get("comp", "")).startswith("temperature:"):
            add(d["id"] + "/" + x["comp"], x.get("value"), None, "addon")
    return out


def _zones(devices):
    """Ebenen der Raumregelung fuer die Seite Heizung: gemeinsamer Wunsch, Raumfuehler, Anlagen, Zeitplan."""
    import climate
    import roomctl
    by = {d["id"]: d for d in devices}
    out = []
    for z in roomctl.zones():
        mem = [{**_tile(by[m]), "act": bool(by[m].get("room"))} for m in z["members"] if m in by]
        sched = sorted({(s["today"] or s["time"], s["action"]["target_C"]) for m in z["members"]
                        for s in climate.sched_list(m) if s["enabled"] and s["action"].get("target_C") is not None})
        out.append({"id": "zone:" + z["name"], "name": z["name"], "target": z["wish"],
                    "room_C": z["avg"] if z["avg"] is not None else z["room"],
                    "sensors": [{"n": s["label"].split(" · ")[0], "v": s["value"]} for s in z["sensors"]],
                    "members": mem, "hold": round(z["hold_until"]) if z["hold_until"] else None, "sched": [{"t": a, "v": b} for a, b in sched],
                    "min": roomctl.WISH_MIN, "max": roomctl.WISH_MAX, "step": 0.5})
    return out


def haus_state(p, devices):
    """Alle Raeume in der eingestellten Reihenfolge (devices ist schon danach sortiert) mit Temperaturen,
    Licht/Schaltern, Rollos, Klima und offenen Fenstern/Tueren. Geraete ohne Raum fehlen."""
    rooms = {}
    for d in devices:
        room = d.get("room") or ""
        if not room or d.get("meter_hidden"):
            continue
        R = rooms.setdefault(room, {"name": room, "temps": [], "lights": [], "covers": [],
                                    "climate": [], "open": []})
        R["temps"] += _temps(d)
        s = d.get("status") or {}
        if s.get("contact") is True:
            R["open"].append(d.get("name") or d["id"])
        if not haus_dev_ok(d):
            continue
        if d.get("comp") == "thermostat:0":           # FRITZ!DECT-Heizkoerperregler: Soll/Ist, an (Komfort)/aus
            R["climate"].append({"id": "dev:" + d["id"], "k": "thermo", "name": d.get("name") or d["id"],
                                 "online": bool(d.get("online")), "on": bool(s.get("output")),
                                 "target": s.get("target_C"), "room_C": s.get("current_C"),
                                 "win": bool(s.get("window_open")), "boost": bool(s.get("boost")),
                                 "bat_low": bool(s.get("battery_low")), "min": 8, "max": 28, "step": 0.5})
            continue
        t = _tile(d)
        k = t["k"]
        if k in ("light", "switch"):
            t["lamp"] = k == "light" or bool(LIGHT_NAME.search(t["name"]))
            R["lights"].append(t)
        elif k == "cover":
            R["covers"].append(t)
        elif k == "climate":
            R["climate"].append(t)
    out = []
    for R in rooms.values():
        if not (R["temps"] or R["lights"] or R["covers"] or R["climate"]):
            continue
        main = next((x for x in R["temps"] if x["src"] == "sensor" and x["on"]), None) or \
            next((x for x in R["temps"] if x["on"]), None)
        R["t"] = main["t"] if main else None
        R["rh"] = main["rh"] if main else None
        out.append(R)
    try:
        zones = _zones(devices)
    except Exception as e:
        print("Haussteuerung Ebenen:", e, flush=True)
        zones = []
    return {"name": p["name"], "control": bool(p["control"]), "rooms": out, "zones": zones, "outdoor": _outdoor(), "ts": time.time()}
