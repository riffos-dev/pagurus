# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""MeshCore-Proxy (Plugin, MESHCORE=1): Zustaende ueber das MeshCore-Funknetz (LoRa) melden und Befehle empfangen.

Verbindung: Companion-Knoten mit WLAN-Firmware per TCP (Standard-Port 5000), Companion-Protokoll wie die MeshCore-App:
- Rahmen App -> Knoten: '<' + Laenge (2 Byte LE) + Daten, Knoten -> App: '>' + Laenge + Daten
- APP_START (1) -> SELF_INFO (5), DEVICE_QUERY (22) -> DEVICE_INFO (13), SET_DEVICE_TIME (6), GET_CONTACTS (4)
  -> CONTACT (3) … END (4), GET_CHANNEL (31) -> CHANNEL_INFO (18)
- Nachrichten liegen im Knoten: MSG_WAITING (0x83) -> SYNC_NEXT_MESSAGE (10) bis NO_MORE_MSGS (10)
  -> CONTACT_MSG_RECV_V3 (16) / CHANNEL_MSG_RECV_V3 (17)
- Senden: SEND_TXT_MSG (2) an Kontakt (6 Byte Schluessel-Anfang) -> MSG_SENT (6), spaeter ACK (0x82);
  SEND_CHANNEL_TXT_MSG (3) an Kanal-Nr. -> OK (0)
Der Knoten nimmt nur eine TCP-Verbindung an: Solange die Cloud verbunden ist, hat die MeshCore-App per WLAN keinen
Zugang (per Bluetooth/USB weiter). Nachrichten holt, wer verbunden ist – die Cloud zeigt sie unter Einstellungen.

Umfang (alles in der Oberflaeche, Einstellungen → MeshCore):
- Melden: gewaehlte Geraete mit Kurzname, bei Zustandswechsel (an/aus, auf/zu, offline …) und/oder Wertsprung
  (Temperatur ≥ x °C), gesammelt, mit Mindestabstand je Geraet und Hoechstzahl je Stunde (Funkzeit ist knapp),
  dazu auf Wunsch eine Uebersicht alle n Minuten. Ziel: ein Kanal oder ein Kontakt.
- Befehle: von freigegebenen Kontakten (Direktnachricht, verschluesselt und dem Absender zugeordnet) und/oder
  freigegebenen Kanaelen (nur mit Vorzeichen, z. B. „!“), optional mit PIN. Verstanden wird, was die Sprachsteuerung
  versteht („Licht Küche an“, „Rollo Terrasse runter“, „Wie warm ist es im Bad?“, „Szene Gute Nacht“), dazu
  „status“, „status <Name>“, „hilfe“. Schalten nur fuer freigegebene Geraete und Szenen, lesen nur, was gemeldet wird.
- Benachrichtigungen: Empfaenger-Art „MeshCore“ (notify.py) – Meldungen und Regel-Nachrichten gehen dann auch ins Mesh.
"""
import json
import os
import queue
import re
import socket
import threading
import time
from collections import deque

from fastapi import APIRouter, HTTPException, Request

from core import DATA, alert, dev_name, now_local, q, set_setting, setting

ENABLED = os.environ.get("MESHCORE", "1").strip().lower() not in ("0", "false", "no", "off", "aus")
router = APIRouter()
BUS = None
MAX_TXT = 140                  # Bytes je Funk-Nachricht (Knoten erlaubt 160 inkl. Absendername bei Kanaelen)
RECENT_MAX = 50
LOG = deque(maxlen=150)        # Ein- und Ausgang fuer die Oberflaeche
STATE = {"connected": False, "since": 0, "err": "", "self": {}, "device": {}, "contacts": {}, "channels": [],
         "last_rx": 0, "last_tx": 0, "sent_hour": deque(maxlen=500)}
_out = queue.Queue()           # (ziel, text, art)
_wake = threading.Event()
_lock = threading.RLock()
_pend = {}                     # dev -> Text, der noch raus soll (gesammelt)
_pend_t = {}                   # dev -> Zeit der ersten Aenderung
_last = {}                     # dev -> {"key", "val", "ts"} zuletzt gemeldet
_acks = {}                     # erwarteter ACK (hex) -> Log-Eintrag
_ack_cb = {}                   # erwarteter ACK (hex) -> Rueckmeldung (Telegram)
_sock = None
_rbuf = {"b": b""}             # angefangener Rahmen vom Knoten

# Companion-Protokoll
CMD_APP_START, CMD_SEND_TXT, CMD_SEND_CHAN, CMD_GET_CONTACTS, CMD_GET_TIME, CMD_SET_TIME = 1, 2, 3, 4, 5, 6
CMD_SYNC_NEXT, CMD_DEVICE_QUERY, CMD_GET_CHANNEL = 10, 22, 31
R_OK, R_ERR, R_CONTACTS_START, R_CONTACT, R_CONTACTS_END, R_SELF_INFO, R_SENT = 0, 1, 2, 3, 4, 5, 6
R_CONTACT_MSG, R_CHANNEL_MSG, R_CURR_TIME, R_NO_MORE, R_DEVICE_INFO = 7, 8, 9, 10, 13
R_CONTACT_MSG3, R_CHANNEL_MSG3, R_CHANNEL_INFO = 16, 17, 18
P_ADVERT, P_ACK, P_MSG_WAITING, P_NEW_ADVERT = 0x80, 0x82, 0x83, 0x8A
ADV_TYPES = {1: "Chat", 2: "Repeater", 3: "Raum", 4: "Sensor"}


class MeshError(RuntimeError):
    pass


def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


_cache = {"ts": 0, "c": None}


def cfg():
    """Einstellungen (2 s zwischengespeichert – on_status fragt bei jeder Zustandsmeldung)."""
    if _cache["c"] is not None and time.time() - _cache["ts"] < 2:
        return _cache["c"]
    c = _cfg()
    _cache.update(ts=time.time(), c=c)
    return c


def _cfg():
    c = setting("meshcore") or {}
    c.setdefault("active", False)              # Verbindung halten
    c.setdefault("host", "")
    c.setdefault("port", 5000)
    c.setdefault("sync_time", True)            # Uhr des Knotens stellen
    r = c.setdefault("report", {})
    r.setdefault("on", False)
    r.setdefault("target", "ch:0")             # ch:<Nr> oder c:<12 hex>
    r.setdefault("items", [])                  # [{dev, alias, change, delta}]
    r.setdefault("batch_s", 20)                # Aenderungen so lange sammeln
    r.setdefault("gap_s", 120)                 # Mindestabstand je Geraet
    r.setdefault("max_hour", 20)               # hoechstens so viele Nachrichten je Stunde (alle zusammen)
    r.setdefault("summary_min", 0)             # Uebersicht alle n Minuten (0 = aus)
    r.setdefault("prefix", "")                 # vor jede Meldung, z. B. „Haus“
    m = c.setdefault("cmd", {})
    m.setdefault("on", False)
    m.setdefault("contacts", [])               # erlaubte Kontakte (12 hex)
    m.setdefault("channels", [])               # erlaubte Kanaele (Nr.)
    m.setdefault("trigger", "!")               # Vorzeichen in Kanaelen
    m.setdefault("pin", "")
    m.setdefault("ctl", [])                    # schaltbare Geraete
    m.setdefault("scenes", [])                 # ausfuehrbare Szenen (IDs als Text)
    m.setdefault("log_alert", False)           # eingehende Nachrichten als Meldung (Glocke)
    t = c.setdefault("tg", {})
    t.setdefault("on", False)
    t.setdefault("token", "")                  # eigener Bot nur fuer das Mesh (leer = Bot der Benachrichtigungen)
    t.setdefault("links", [])                  # [{mesh: "ch:N"|"c:<12hex>"|"dm", chat, send, names}]
    return c


def _save(c):
    set_setting("meshcore", c)
    _cache.update(ts=0, c=None)


def log(direction, peer, text, ok=True, err="", extra=None):
    e = {"ts": time.time(), "dir": direction, "peer": peer, "text": text[:300], "ok": ok, "err": err}
    if extra:
        e.update(extra)
    LOG.appendleft(e)
    return e


# ======================= Rahmen und Befehle =======================
def _frame(payload):
    return b"<" + len(payload).to_bytes(2, "little") + payload


def _read_frame(s, deadline):
    """Naechsten Rahmen vom Knoten lesen. None bei Zeitablauf."""
    buf = _rbuf["b"]
    while True:
        i = buf.find(b">")
        if i > 0:
            buf = buf[i:]
        elif i < 0:
            buf = b""
        if len(buf) >= 3:
            n = int.from_bytes(buf[1:3], "little")
            if n > 300 or n == 0:
                buf = buf[1:]                   # kein gueltiger Rahmen, weitersuchen
                continue
            if len(buf) >= 3 + n:
                _rbuf["b"] = buf[3 + n:]
                return buf[3:3 + n]
        left = deadline - time.time()
        if left <= 0:
            _rbuf["b"] = buf
            return None
        s.settimeout(min(left, 1.0))
        try:
            d = s.recv(1024)
        except socket.timeout:
            continue
        if not d:
            raise MeshError("Knoten hat die Verbindung beendet")
        buf += d


def _cmd(payload, want, timeout=6.0):
    """Befehl senden und auf eine Antwort mit einem der Codes in want warten. Andere Rahmen laufen nebenher durch
    _handle (Push-Meldungen, Nachrichten)."""
    s = _sock
    if s is None:
        raise MeshError("nicht verbunden")
    s.sendall(_frame(payload))
    deadline = time.time() + timeout
    while True:
        f = _read_frame(s, deadline)
        if f is None:
            raise MeshError(f"keine Antwort auf Befehl {payload[0]}")
        if f[0] in want:
            return f
        if f[0] == R_ERR and R_ERR not in want:
            raise MeshError(f"Knoten meldet Fehler {f[1] if len(f) > 1 else '?'} bei Befehl {payload[0]}")
        _handle(f)


def _cstr(b):
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


def _parse_self(f):
    if len(f) < 58:
        return {}
    d = {"type": f[1], "tx_power": f[2], "max_tx_power": f[3], "key": f[4:36].hex(),
         "lat": int.from_bytes(f[36:40], "little", signed=True) / 1e6,
         "lon": int.from_bytes(f[40:44], "little", signed=True) / 1e6,
         "freq": int.from_bytes(f[48:52], "little") / 1000, "bw": int.from_bytes(f[52:56], "little") / 1000,
         "sf": f[56], "cr": f[57], "name": f[58:].decode("utf-8", "replace").strip("\0")}
    return d


def _parse_devinfo(f):
    d = {"fw": f[1] if len(f) > 1 else 0}
    if d["fw"] >= 3 and len(f) >= 80:
        d.update(max_contacts=f[2] * 2, max_channels=f[3], build=_cstr(f[8:20]), model=_cstr(f[20:60]),
                 ver=_cstr(f[60:80]))
    return d


def _parse_contact(f):
    if len(f) < 148:
        return None
    key = f[1:33].hex()
    plen = f[35]
    return {"key": key, "id": key[:12], "type": f[33], "kind": ADV_TYPES.get(f[33], "?"),
            "path": "Flut" if plen == 255 else f"{plen & 0x3F} Sprünge",
            "name": _cstr(f[100:132]) or key[:12], "last_advert": int.from_bytes(f[132:136], "little")}


def _load_contacts():
    s = _sock
    s.sendall(_frame(bytes([CMD_GET_CONTACTS])))
    deadline = time.time() + 15
    out = {}
    while True:
        f = _read_frame(s, deadline)
        if f is None:
            raise MeshError("Kontaktliste unvollständig")
        if f[0] == R_CONTACT:
            c = _parse_contact(f)
            if c:
                out[c["id"]] = c
        elif f[0] == R_CONTACTS_END:
            break
        elif f[0] == R_ERR:
            raise MeshError("Kontaktliste: Fehler")
        elif f[0] != R_CONTACTS_START:
            _handle(f)
    STATE["contacts"] = out
    STATE["contacts_t"] = time.time()


def _load_channels():
    n = int(STATE["device"].get("max_channels") or 8)
    chans = []
    for i in range(min(n, 40)):
        try:
            f = _cmd(bytes([CMD_GET_CHANNEL, i]), (R_CHANNEL_INFO, R_ERR), 4)
        except MeshError:
            break
        if f[0] == R_ERR:
            break
        name = _cstr(f[2:34])
        if name or any(f[34:50]):
            chans.append({"idx": f[1], "name": name or f"Kanal {f[1]}"})
    STATE["channels"] = chans


def _sync_msgs():
    """Wartende Nachrichten abholen. Jede Antwort (< 0x80) auf SYNC_NEXT_MESSAGE zaehlt – neuere Firmware liefert
    auch Arten, die wir nicht auswerten (z. B. CHANNEL_DATA_RECV 27, Binaerdaten in Kanaelen)."""
    s = _sock
    for _ in range(100):
        s.sendall(_frame(bytes([CMD_SYNC_NEXT])))
        deadline = time.time() + 8
        while True:
            f = _read_frame(s, deadline)
            if f is None:
                STATE["err"] = "Knoten antwortet nicht auf Nachrichten-Abruf"
                return
            if f[0] >= 0x80:
                _handle(f)
                continue
            break
        if f[0] in (R_NO_MORE, R_ERR):
            return
        if f[0] in (R_CONTACT_MSG, R_CHANNEL_MSG, R_CONTACT_MSG3, R_CHANNEL_MSG3):
            _handle(f)
        else:
            STATE.setdefault("unk", {})[f[0]] = STATE.get("unk", {}).get(f[0], 0) + 1


# ======================= Eingang =======================
_need_sync = threading.Event()
_need_contacts = threading.Event()


def _handle(f):
    code = f[0]
    if code not in (P_MSG_WAITING, P_ADVERT, P_NEW_ADVERT, P_ACK, R_CONTACT_MSG, R_CONTACT_MSG3, R_CHANNEL_MSG,
                    R_CHANNEL_MSG3):
        STATE.setdefault("unk", {})[code] = STATE.get("unk", {}).get(code, 0) + 1
    if code == P_MSG_WAITING:
        _need_sync.set()
    elif code in (P_ADVERT, P_NEW_ADVERT):
        _need_contacts.set()
    elif code == P_ACK and len(f) >= 5:
        cb = _ack_cb.pop(f[1:5].hex(), None)
        if cb:
            threading.Thread(target=cb, args=("ack", ""), daemon=True).start()
        e = _acks.pop(f[1:5].hex(), None)
        if e is not None:
            e["ack"] = True
            if len(f) >= 9:
                e["trip_ms"] = int.from_bytes(f[5:9], "little")
    elif code in (R_CONTACT_MSG, R_CONTACT_MSG3):
        o = 4 if code == R_CONTACT_MSG3 else 1
        snr = (int.from_bytes(f[1:2], "little", signed=True) / 4) if code == R_CONTACT_MSG3 else None
        pre = f[o:o + 6].hex()
        txt_type = f[o + 7]
        p = o + 12 + (4 if txt_type == 2 else 0)
        text = f[p:].decode("utf-8", "replace").strip("\0")
        if txt_type in (0, 2):
            _on_text("c:" + pre, None, text, snr)
    elif code in (R_CHANNEL_MSG, R_CHANNEL_MSG3):
        o = 4 if code == R_CHANNEL_MSG3 else 1
        snr = (int.from_bytes(f[1:2], "little", signed=True) / 4) if code == R_CHANNEL_MSG3 else None
        idx = f[o]
        text = f[o + 7:].decode("utf-8", "replace").strip("\0")
        sender, _, body = text.partition(": ")
        if not body:
            sender, body = "", text
        _on_text(f"ch:{idx}", sender, body, snr)


def peer_name(target):
    if target.startswith("c:"):
        c = STATE["contacts"].get(target[2:])
        return c["name"] if c else target[2:]
    if target.startswith("ch:"):
        i = target[3:]
        ch = next((x for x in STATE["channels"] if str(x["idx"]) == i), None)
        return ("" if ch and ch["name"].startswith("#") else "#") + ch["name"] if ch else f"Kanal {i}"
    return target


# ======================= Verlauf je Kanal (fuer Anzeigen wie die TV-Begruessung) =======================
_RECENT_FILE = DATA / "meshcore_recent.json"
_recent = {}                     # "ch:N" -> [{ts, from, text, out}] (neueste zuletzt)
_recent_lock = threading.Lock()


def _recent_load():
    try:
        d = json.loads(_RECENT_FILE.read_text("utf-8"))
        if isinstance(d, dict):
            _recent.update({k: v[-RECENT_MAX:] for k, v in d.items() if isinstance(v, list)})
    except Exception:
        pass


def _recent_add(src, sender, text, out=False):
    if not str(src).startswith("ch:"):
        return                   # nur Kanaele – Direktnachrichten bleiben privat
    with _recent_lock:
        lst = _recent.setdefault(src, [])
        lst.append({"ts": time.time(), "from": sender or "", "text": text[:300], "out": out, "ch": peer_name(src)})
        del lst[:-RECENT_MAX]
        try:
            tmp = _RECENT_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_recent, ensure_ascii=False), "utf-8")
            tmp.replace(_RECENT_FILE)
        except Exception as ex:
            print("MeshCore Verlauf:", ex, flush=True)


def recent(src, n=6, max_age_h=24):
    """Letzte Nachrichten eines Kanals (neueste zuerst)."""
    lim = time.time() - max_age_h * 3600 if max_age_h else 0
    with _recent_lock:
        lst = [m for m in _recent.get(src, []) if m["ts"] >= lim]
    return lst[::-1][:n]


def channel_name(src):
    """Kanalname auch ohne Verbindung (aus dem gespeicherten Verlauf)."""
    if any(f"ch:{x['idx']}" == src for x in STATE["channels"]):
        return peer_name(src)
    with _recent_lock:
        for m in reversed(_recent.get(src, [])):
            if m.get("ch"):
                return m["ch"]
    return peer_name(src)


def channel_list():
    return [{"src": f"ch:{x['idx']}", "name": peer_name(f"ch:{x['idx']}")} for x in STATE["channels"]]


def _on_text(src, sender, text, snr):
    STATE["last_rx"] = time.time()
    _recent_add(src, sender, text)
    who = peer_name(src) + (f" · {sender}" if sender else "")
    e = log("in", who, text, extra={"snr": snr, "src": src})
    c = cfg()
    try:
        tg_from_mesh(src, sender, text, snr, c)
    except Exception as ex:
        print("MeshCore → Telegram:", ex, flush=True)
    if c["cmd"].get("log_alert"):
        try:
            alert("meshcore", "info", f"MeshCore {who}: {text}"[:300], push=False)
        except Exception:
            pass
    reply = None
    try:
        reply = command(src, text, c)
    except Exception as ex:
        reply = f"Fehler: {ex}"[:MAX_TXT]
    if reply:
        e["reply"] = reply
        send(src, reply, "reply")


# ======================= Befehle aus dem Mesh =======================
def _scope(c):
    return {"read": set(it["dev"] for it in c["report"]["items"]) | set(c["cmd"]["ctl"]),
            "ctl": set(c["cmd"]["ctl"]), "scenes": set(str(x) for x in c["cmd"]["scenes"]),
            "why": "für MeshCore nicht freigegeben"}


def command(src, text, c=None):
    """Text aus dem Mesh -> Antwort (oder None = nicht fuer uns)."""
    c = c or cfg()
    m = c["cmd"]
    if not m["on"]:
        return None
    t = text.strip()
    if src.startswith("ch:"):
        if int(src[3:]) not in [int(x) for x in m["channels"]]:
            return None
        trig = m.get("trigger") or ""
        if not trig or not t.startswith(trig):
            return None
        t = t[len(trig):].strip()
    elif src.startswith("c:"):
        if src[2:] not in m["contacts"]:
            return None
    elif src != "test":
        return None
    if m.get("pin"):
        first, _, rest = t.partition(" ")
        if first != m["pin"]:
            return "PIN fehlt oder falsch."
        t = rest.strip()
    low = t.lower().strip(" ?!.")
    if low in ("", "hilfe", "help", "befehle"):
        names = [x.get("alias") or dev_name(x["dev"]) for x in _items_all(c)]
        return _fit("Befehle: status · status <Name> · z.B. „Licht Küche an“, „Wie warm ist es im Bad?“"
                    + (f" · Geräte: {', '.join(names)}" if names else ""))
    if low in ("status", "s", "zustand", "stand") or t.strip() == "?":
        return summary(c, head=False) or "Keine Geräte freigegeben."
    if low.startswith(("status ", "s ")):
        want = low.split(" ", 1)[1].strip()
        hits = [it for it in _items_all(c) if want in (it.get("alias") or "").lower()
                or want in dev_name(it["dev"]).lower()]
        if not hits:
            return f"„{want}“ nicht gefunden."
        return _fit(" · ".join(f"{it.get('alias') or dev_name(it['dev'])}: {state_text(it['dev'])}" for it in hits))
    import voice
    res = voice.handle(t, None, True, _scope(c))
    if not res.get("ok") and res.get("intent") in ("unbekannt", "") and _bridged(src, c):
        return None                              # normaler Chat, geht nach Telegram – keine „nicht verstanden“-Antwort
    return _fit(res.get("reply") or ("Erledigt." if res.get("ok") else "Nicht verstanden – „hilfe“ schicken."))


def _bridged(src, c):
    return any(ln["mesh"] == src or (ln["mesh"] == "dm" and src.startswith("c:"))
               for ln in (c["tg"]["links"] if c.get("tg", {}).get("on") else []))


def _items_all(c):
    seen = {it["dev"] for it in c["report"]["items"]}
    return list(c["report"]["items"]) + [{"dev": d, "alias": ""} for d in c["cmd"]["ctl"] if d not in seen]


def _fit(text, n=MAX_TXT * 2):
    b = text.encode("utf-8")
    return text if len(b) <= n else b[:n - 1].decode("utf-8", "ignore") + "…"


# ======================= Zustaende als Kurztext =======================
def _num(v, dec=1):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    s = f"{v:.{dec}f}".rstrip("0").rstrip(".") if dec else f"{v:.0f}"
    return s.replace(".", ",")


def _row(dev):
    r = q("SELECT * FROM devices WHERE id=?", (dev,), one=True)
    if not r:
        return None
    d = dict(r)
    d["status"] = json.loads(r["status"] or "{}")
    return d


def _sensors(dev):
    """Frische Werte aus der Fuehlertabelle (H&T, BLU, Funkfuehler, Add-on-Fuehler): comp -> Wert."""
    lim = time.time() - 6 * 3600
    return {r["comp"]: r["value"] for r in q("SELECT comp, value, ts FROM sensors WHERE dev=?", (dev,))
            if r["value"] is not None and (r["ts"] or 0) >= lim}


def _addon_temp(sv):
    t = [v for k, v in sorted(sv.items()) if k.startswith("temperature:") and int(k.split(":")[1] or 0) >= 100]
    return t[0] if t else None


def state_parts(dev):
    """-> (Schluessel fuer Zustandswechsel, Messwert fuer Sprung, Text)."""
    d = _row(dev)
    if not d:
        return "gone", None, "unbekannt"
    if not d.get("online"):
        return "offline", None, "offline"
    import panel
    s = d["status"]
    k = panel.kind(d)
    sv = _sensors(dev)
    at = _addon_temp(sv)
    if at is not None and k in ("switch", "light", "cover", "meter"):
        key, val, txt = _state_main(dev, d, s, k, sv)
        return key, at, f"{txt} {_num(at)}°"
    return _state_main(dev, d, s, k, sv)


def _state_main(dev, d, s, k, sv):
    import panel
    if k in ("switch", "light"):
        on = bool(s.get("output"))
        txt = "an" if on else "aus"
        if on and s.get("brightness") is not None and k == "light":
            txt += f" {int(s['brightness'])}%"
        w = s.get("apower")
        if on and isinstance(w, (int, float)) and w >= 1:
            txt += f" {_num(w, 0)}W"
        return txt.split(" ")[0], w, txt
    if k == "cover":
        pos, st = s.get("current_pos"), s.get("state") or ""
        word = {"open": "auf", "closed": "zu", "opening": "öffnet", "closing": "schließt", "stopped": "steht"}.get(st, st)
        txt = f"{pos}%" if isinstance(pos, (int, float)) else word
        if word in ("öffnet", "schließt"):
            txt = word
        return f"{word}:{pos}", None, txt
    if k == "climate":
        on = bool(s.get("output"))
        room = s.get("ext_temperature_C", s.get("current_C"))
        mode = {"cool": "kühlen", "heat": "heizen", "dry": "trocknen", "fan": "lüften", "auto": "auto"}.get(
            s.get("mode"), s.get("mode") or "")
        txt = (f"an {mode} {_num(s.get('target_C'))}°" if on else "aus") + (f", Raum {_num(room)}°" if room is not None else "")
        return f"{on}:{s.get('mode')}:{s.get('target_C')}", room, txt
    if k == "lock":
        lv = panel.lock_view(dev, s)
        txt = lv["txt"] + (f", Tür {lv['door_txt']}" if lv.get("door_txt") else "")
        return f"{lv['state']}:{lv.get('door')}", None, txt
    if k == "meter":
        w = s.get("apower")
        return "meter", w, f"{_num(w, 0)}W" if w is not None else "–"
    parts, key, val = [], [], None
    tc, hu = s.get("temperature"), s.get("humidity")
    t = tc.get("tC") if isinstance(tc, dict) else (tc if isinstance(tc, (int, float)) else None)
    h = hu.get("rh") if isinstance(hu, dict) else (hu if isinstance(hu, (int, float)) else None)
    if t is None:
        t = sv.get("temperature:0", next((v for c, v in sorted(sv.items()) if c.startswith("temperature:")), None))
    if h is None:
        h = sv.get("humidity:0")
    if t is not None:
        parts.append(f"{_num(t)}°")
        val = t
    if h is not None:
        parts.append(f"{_num(h, 0)}%")
    if "contact" in s:
        o = s.get("contact") in (True, "open", 1)
        parts.append("offen" if o else "zu")
        key.append("offen" if o else "zu")
    if s.get("motion") is not None:
        parts.append("Bewegung" if s.get("motion") else "ruhig")
        key.append(str(bool(s.get("motion"))))
    if s.get("smoke") or s.get("alarm"):
        parts.append("ALARM")
        key.append("alarm")
    lux = s.get("lux", sv.get("illuminance:0"))
    if lux is not None:
        parts.append(f"{_num(lux, 0)}lx")
    if sv.get("wind:0") is not None:
        parts.append(f"Wind {_num(sv['wind:0'], 0)}km/h")
    if sv.get("rain:0"):
        parts.append(f"Regen {_num(sv['rain:0'])}mm")
    b = s.get("battery")
    b = b.get("percent") if isinstance(b, dict) else b
    if isinstance(b, (int, float)) and b < 20:
        parts.append(f"Akku {int(b)}%")
    if not parts and "output" in s:
        parts.append("an" if s.get("output") else "aus")
        key.append(str(bool(s.get("output"))))
    return ":".join(key) or "on", val, " ".join(parts) or "–"


def state_text(dev):
    return state_parts(dev)[2]


def summary(c=None, head=True):
    c = c or cfg()
    items = _items_all(c) if not head else c["report"]["items"]
    if not items:
        return ""
    body = " · ".join(f"{it.get('alias') or dev_name(it['dev'])}: {state_text(it['dev'])}" for it in items)
    if head:
        pre = (c["report"].get("prefix") or "").strip()
        body = f"{(pre + ' ') if pre else ''}{now_local():%H:%M} · " + body
    return body


# ======================= Melden bei Aenderung =======================
def on_status(dev, comp, new, old):
    """Aus bus.set_status: Geraete im Umfang auf Wechsel pruefen (leicht, nur vormerken)."""
    if not ENABLED:
        return
    c = cfg()
    if not (c["active"] and c["report"]["on"]):
        return
    for it in c["report"]["items"]:
        if it["dev"] == dev:
            _check_item(it, c)


def _check_item(it, c):
    dev = it["dev"]
    try:
        key, val, txt = state_parts(dev)
    except Exception as e:
        print("MeshCore:", dev, e, flush=True)
        return
    last = _last.get(dev)
    if last is None:
        _last[dev] = {"key": key, "val": val, "ts": 0}
        return
    changed = it.get("change", True) and key != last["key"]
    delta = it.get("delta")
    if not changed and delta and val is not None and last.get("val") is not None:
        try:
            changed = abs(float(val) - float(last["val"])) >= float(delta)
        except (TypeError, ValueError):
            pass
    if not changed:
        if last.get("val") is None and val is not None:
            last["val"] = val
        return
    with _lock:
        _pend[dev] = f"{it.get('alias') or dev_name(dev)}: {txt}"
        _pend_t.setdefault(dev, time.time())
        _last[dev] = {"key": key, "val": val, "ts": last.get("ts", 0)}
    _wake.set()


def _flush_reports(c):
    r = c["report"]
    now = time.time()
    ready = []
    with _lock:
        for dev, txt in list(_pend.items()):
            if now - _pend_t.get(dev, now) < float(r["batch_s"] or 0):
                continue
            if now - _last.get(dev, {}).get("ts", 0) < float(r["gap_s"] or 0):
                continue
            ready.append((dev, txt))
        for dev, _ in ready:
            _pend.pop(dev, None)
            _pend_t.pop(dev, None)
            _last.setdefault(dev, {})["ts"] = now
    if ready:
        pre = (r.get("prefix") or "").strip()
        send(r["target"], (pre + " " if pre else "") + " · ".join(t for _, t in ready), "report")


_summary_t = {"next": 0}


def _maybe_summary(c):
    m = int(c["report"].get("summary_min") or 0)
    if not m or not c["report"]["on"]:
        _summary_t["next"] = 0
        return
    now = time.time()
    if not _summary_t["next"]:
        _summary_t["next"] = now + m * 60
    if now >= _summary_t["next"]:
        _summary_t["next"] = now + m * 60
        txt = summary(c)
        if txt:
            send(c["report"]["target"], txt, "summary")


# ======================= Senden =======================
def _split(text):
    """In Stuecke <= MAX_TXT Bytes, bevorzugt an „ · “."""
    out, cur = [], ""
    for part in text.split(" · "):
        cand = part if not cur else cur + " · " + part
        if len(cand.encode()) <= MAX_TXT:
            cur = cand
            continue
        if cur:
            out.append(cur)
        while len(part.encode()) > MAX_TXT:
            cut = part.encode()[:MAX_TXT].decode("utf-8", "ignore")
            out.append(cut)
            part = part[len(cut):]
        cur = part
    if cur:
        out.append(cur)
    return out[:6]


def send(target, text, kind="manual", cb=None):
    """In die Warteschlange (Versand im Verbindungs-Thread, mit Pausen und Stundenhoechstzahl).
    cb(state, err): "sent" | "ack" | "error" – nur fuer das letzte Stueck."""
    if not ENABLED:
        raise MeshError("MeshCore ist abgeschaltet (MESHCORE=0)")
    if not re.fullmatch(r"ch:\d{1,2}|c:[0-9a-f]{12}", str(target or "")):
        raise MeshError("Ziel ungültig (Kanal oder Kontakt wählen)")
    parts = _split(" ".join(str(text).split()))
    for i, p in enumerate(parts):
        _out.put((target, p, kind, cb if i == len(parts) - 1 else None))
    _wake.set()


def _tx(target, text, kind, cb=None):
    ts = int(time.time()).to_bytes(4, "little")
    if target.startswith("ch:"):
        _cmd(bytes([CMD_SEND_CHAN, 0, int(target[3:])]) + ts + text.encode("utf-8"), (R_OK,), 8)
        e = log("out", peer_name(target), text, extra={"kind": kind})
        _recent_add(target, (STATE.get("self") or {}).get("name", ""), text, out=True)
    else:
        f = _cmd(bytes([CMD_SEND_TXT, 0, 0]) + ts + bytes.fromhex(target[2:]) + text.encode("utf-8"), (R_SENT,), 8)
        e = log("out", peer_name(target), text, extra={"kind": kind, "ack": False,
                                                      "flood": len(f) > 1 and f[1] == 1})
        if len(f) >= 6:
            _acks[f[2:6].hex()] = e
            while len(_acks) > 50:
                _acks.pop(next(iter(_acks)))
            if cb:
                _ack_cb[f[2:6].hex()] = cb
                while len(_ack_cb) > 50:
                    _ack_cb.pop(next(iter(_ack_cb)))
    STATE["last_tx"] = time.time()
    STATE["sent_hour"].append(time.time())


def _drain(c):
    """Eine Nachricht aus der Warteschlange senden, wenn Funkzeit frei ist."""
    if _out.empty():
        return
    now = time.time()
    hour = [t for t in STATE["sent_hour"] if now - t < 3600]
    lim = int(c["report"].get("max_hour") or 0)
    target, text, kind, cb = _out.queue[0]
    if kind in ("report", "summary", "notify") and lim and len(hour) >= lim:
        if not STATE.get("limit_logged"):
            log("out", peer_name(target), text, ok=False, err=f"Höchstzahl {lim}/h erreicht – verworfen")
        _out.get()
        STATE["limit_logged"] = True
        return
    STATE["limit_logged"] = False
    if now - STATE["last_tx"] < 3:
        return                                   # Pause zwischen Funk-Nachrichten
    _out.get()
    try:
        _tx(target, text, kind, cb)
    except MeshError as e:
        log("out", peer_name(target), text, ok=False, err=str(e))
        if cb:
            threading.Thread(target=cb, args=("error", str(e)), daemon=True).start()
        raise
    if cb:
        threading.Thread(target=cb, args=("sent", ""), daemon=True).start()


# ======================= Verbindung =======================
def _connect(c):
    global _sock
    s = socket.create_connection((c["host"], int(c["port"])), timeout=8)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    _rbuf["b"] = b""
    _sock = s
    f = _cmd(bytes([CMD_APP_START, 3]) + b" " * 6 + b"RiffOS", (R_SELF_INFO,), 8)
    STATE["self"] = _parse_self(f)
    try:
        STATE["device"] = _parse_devinfo(_cmd(bytes([CMD_DEVICE_QUERY, 3]), (R_DEVICE_INFO,), 6))
    except MeshError:
        STATE["device"] = {}
    if c.get("sync_time"):
        try:
            _cmd(bytes([CMD_SET_TIME]) + int(time.time()).to_bytes(4, "little"), (R_OK, R_ERR), 5)
        except MeshError:
            pass
    _load_contacts()
    _load_channels()
    STATE.update(connected=True, since=time.time(), err="")
    print(f"MeshCore: verbunden mit {STATE['self'].get('name')} ({c['host']}:{c['port']})", flush=True)
    _need_sync.set()


def _close():
    global _sock
    s, _sock = _sock, None
    STATE["connected"] = False
    if s is not None:
        try:
            s.close()
        except Exception:
            pass


def _loop():
    backoff = 5
    while True:
        c = cfg()
        if not (c["active"] and c["host"]):
            _close()
            STATE["err"] = ""
            _wake.wait(30)
            _wake.clear()
            continue
        if _sock is None:
            try:
                _connect(c)
                backoff = 5
            except Exception as e:
                _close()
                STATE["err"] = f"{c['host']}:{c['port']}: {e}"
                print("MeshCore:", STATE["err"], flush=True)
                _wake.wait(backoff)
                _wake.clear()
                backoff = min(300, backoff * 2)
                continue
        try:
            key = (c["host"], int(c["port"]))
            if STATE.get("key") not in (None, key):
                STATE["key"] = key
                raise MeshError("Adresse geändert – neu verbinden")
            STATE["key"] = key
            f = _read_frame(_sock, time.time() + 1.0)
            if f is not None:
                _handle(f)
            if _need_sync.is_set():
                _need_sync.clear()
                _sync_msgs()
            if _need_contacts.is_set() and time.time() - STATE.get("contacts_t", 0) > 60:
                _need_contacts.clear()
                _load_contacts()
            if time.time() - STATE.get("ping_t", 0) > 120:
                STATE["ping_t"] = time.time()
                _cmd(bytes([CMD_GET_TIME]), (R_CURR_TIME,), 6)   # lebt die Verbindung noch?
                _need_sync.set()                                  # sicherheitshalber, falls ein Hinweis fehlte
            if c["report"]["on"]:
                _flush_reports(c)
                _maybe_summary(c)
            _drain(c)
            _wake.clear()
        except Exception as e:
            STATE["err"] = str(e) or e.__class__.__name__
            print("MeshCore: Verbindung getrennt:", STATE["err"], flush=True)
            _close()
            time.sleep(3)


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if ENABLED:
        _recent_load()
        threading.Thread(target=_loop, daemon=True, name="meshcore").start()
        threading.Thread(target=_tg_loop, daemon=True, name="meshcore-tg").start()


# ======================= Benachrichtigungen (notify.py) =======================
def notify_ready(r):
    return ENABLED and cfg()["active"] and bool(re.fullmatch(r"ch:\d{1,2}|c:[0-9a-f]{12}", r.get("to") or ""))


def notify_send(r, title, text, kind, alarm):
    if not STATE["connected"]:
        raise MeshError("Knoten nicht verbunden")
    head = ("ALARM " if alarm else "") + (title or "")
    send(r["to"], f"{head}: {text}" if head.strip() else text, "notify")


# ======================= Telegram-Bruecke =======================
# Je Verknuepfung: ein Mesh-Kanal (ch:N), ein Kontakt (c:…) oder alle Direktnachrichten (dm) <-> ein Telegram-Chat
# (meist eine eigene Gruppe, der Bot ist Mitglied und Admin, damit er alle Nachrichten sieht). Mesh -> Telegram als
# „Absender: Text“; Telegram -> Mesh vom Knoten aus, auf Wunsch mit Namen davor. Antworten (Telegram-„Antworten“ auf
# eine weitergeleitete Nachricht) gehen an deren Absender bzw. Kanal zurueck. Ohne eigenen Bot-Token laeuft der
# Empfang ueber den Abruf der Tafelpost (Telegram erlaubt je Bot nur einen getUpdates-Abrufer).
from collections import OrderedDict

_tgmap = OrderedDict()         # (chat, message_id) -> Mesh-Quelle (ch:N / c:…)
_tg_seen = {}                  # eigener Bot: gesehene Chats (fuer „Chats suchen“)
TG = {"on": False, "err": "", "last": 0, "bot": ""}


def _tg_token(c=None):
    c = c or cfg()
    if c["tg"].get("token"):
        return c["tg"]["token"]
    try:
        import notify
        return notify.cfg().get("tg_token") or ""
    except Exception:
        return ""


def _tg(method, data, c=None, timeout=15):
    import notify
    tok = _tg_token(c)
    if not tok:
        raise MeshError("Kein Telegram-Bot eingetragen")
    return notify._tg_api(tok, method, data, timeout=timeout)


def _links(c):
    t = c["tg"]
    return t["links"] if t.get("on") else []


def _remember(chat, mid, src):
    _tgmap[(str(chat), int(mid))] = src
    while len(_tgmap) > 3000:
        _tgmap.popitem(last=False)


def tg_from_mesh(src, sender, text, snr, c=None):
    c = c or cfg()
    for ln in _links(c):
        mk = ln["mesh"]
        if not (mk == src or (mk == "dm" and src.startswith("c:"))):
            continue
        if src.startswith("c:"):
            body = f"✉️ {peer_name(src)}: {text}" if mk == "dm" else f"{peer_name(src)}: {text}"
        else:
            body = f"{sender or '?'}: {text}"
        try:
            r = _tg("sendMessage", {"chat_id": ln["chat"], "text": body[:4000], "disable_notification": "false"}, c)
            if r and r.get("message_id"):
                _remember(ln["chat"], r["message_id"], src)
        except Exception as e:
            TG["err"] = f"Senden an Telegram: {e}"
            print("MeshCore → Telegram:", e, flush=True)


def _tg_react(chat, mid, emoji, c=None):
    try:
        _tg("setMessageReaction", {"chat_id": chat, "message_id": mid,
                                   "reaction": json.dumps([{"type": "emoji", "emoji": emoji}])}, c)
    except Exception:
        pass


def _tg_reply(chat, mid, text, c=None):
    try:
        _tg("sendMessage", {"chat_id": chat, "text": text,
                            "reply_parameters": json.dumps({"message_id": mid, "allow_sending_without_reply": True})}, c)
    except Exception as e:
        print("MeshCore Telegram-Antwort:", e, flush=True)


def _find_contact(text):
    """„@Name Text“ -> (c:…, Text) – laengster passender Kontaktname (nur Chat-Knoten)."""
    if not text.startswith("@"):
        return None, text
    low = text[1:].lower()
    best = None
    for ct in STATE["contacts"].values():
        n = ct["name"].lower()
        if low.startswith(n) and (len(low) == len(n) or low[len(n)] in " :,") and (best is None or len(n) > len(best[1])):
            best = (ct, n)
    if not best:
        return None, text
    return "c:" + best[0]["id"], text[1 + len(best[1]):].lstrip(" :,")


def tg_handle(m, own=False):
    """Telegram-Nachricht. True = gehoert zu einer MeshCore-Verknuepfung (erledigt)."""
    if not ENABLED:
        return False
    c = cfg()
    ch = m.get("chat") or {}
    chat = str(ch.get("id", ""))
    if own:
        _tg_seen[chat] = {"id": chat, "type": ch.get("type", ""),
                          "name": ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name"))
                                                              if x) or ch.get("username") or chat}
    if m.get("migrate_to_chat_id"):              # Gruppe wurde zur Supergruppe: neue Chat-ID uebernehmen
        new = str(m["migrate_to_chat_id"])
        cc = _cfg()
        hit = False
        for ln in cc["tg"]["links"]:
            if str(ln["chat"]) == chat:
                ln["chat"], hit = new, True
        if hit:
            _save(cc)
        _tg_seen.pop(chat, None)
        return hit
    lns = [ln for ln in _links(c) if str(ln["chat"]) == chat]
    if not lns:
        return False
    fr = m.get("from") or {}
    if fr.get("is_bot"):
        return True
    text = (m.get("text") or m.get("caption") or "").strip()
    mid = m.get("message_id")
    if not text:
        return True
    if text.split()[0].lower().split("@")[0] in ("/start", "/hilfe", "/help", "/mesh"):
        _tg_reply(chat, mid, "Diese Gruppe ist mit MeshCore verbunden: " +
                  ", ".join("Direktnachrichten" if ln["mesh"] == "dm" else peer_name(ln["mesh"]) for ln in lns) +
                  ". Einfach schreiben – geht ins Mesh. „Antworten“ auf eine Nachricht aus dem Mesh geht an deren "
                  "Absender. In der Direktnachrichten-Gruppe neue Nachricht mit „@Kontaktname Text“." +
                  ("" if STATE["connected"] else " ⚠ Knoten gerade nicht verbunden."), c)
        return True
    ln = lns[0]
    target = None
    rt = m.get("reply_to_message") or {}
    if rt.get("message_id"):
        target = _tgmap.get((chat, int(rt["message_id"])))
    if target is None:
        t2, rest = _find_contact(text)
        if t2:
            target, text = t2, rest
    if target is None:
        target = ln["mesh"] if ln["mesh"] != "dm" else None
    if target is None:
        _tg_reply(chat, mid, "An wen? Auf eine Nachricht antworten oder „@Kontaktname Text“ schreiben.", c)
        return True
    if not any(x["mesh"] == target or (x["mesh"] == "dm" and target.startswith("c:")) for x in lns if x.get("send", True)):
        _tg_reply(chat, mid, "Senden ins Mesh ist für diese Gruppe aus.", c)
        return True
    if not text:
        return True
    name = " ".join(x for x in (fr.get("first_name"), fr.get("last_name")) if x) or fr.get("username") or ""
    body = f"{name}: {text}" if ln.get("names") and name else text
    if not STATE["connected"]:
        _tg_reply(chat, mid, "⚠ Knoten nicht verbunden – nicht gesendet.", c)
        return True

    def cb(state, err, chat=chat, mid=mid, target=target):
        if state == "sent":
            _tg_react(chat, mid, "👀" if target.startswith("c:") else "👍", c)
        elif state == "ack":
            _tg_react(chat, mid, "👍", c)
        else:
            _tg_reply(chat, mid, f"⚠ Nicht ins Mesh gesendet: {err}", c)
    try:
        send(target, body, "telegram", cb)
        _remember(chat, mid, target)
    except MeshError as e:
        _tg_reply(chat, mid, f"⚠ {e}", c)
    return True


def tg_wants_shared():
    """Fuer tafelpost: Empfang mit dem Bot der Benachrichtigungen noetig?"""
    if not ENABLED:
        return False
    c = cfg()
    return bool(c["tg"].get("on") and c["tg"]["links"] and not c["tg"].get("token") and c["active"])


def _tg_loop():
    """Eigener Bot: eigener Abruf."""
    off = 0
    while True:
        c = cfg()
        tok = c["tg"].get("token")
        if not (ENABLED and c["tg"].get("on") and tok):
            TG["on"] = False
            time.sleep(15)
            continue
        TG["on"] = True
        try:
            import notify
            if TG.get("bot_tok") != tok:
                TG["bot"] = notify.tg_check(tok)
                TG["bot_tok"] = tok
            res = notify._tg_api(tok, "getUpdates", {"offset": off, "timeout": 25, "allowed_updates":
                                                     json.dumps(["message", "my_chat_member"])}, timeout=35) or []
            TG.update(err="", last=time.time())
            for u in res:
                off = max(off, u["update_id"] + 1)
                mm = u.get("my_chat_member")
                if mm and (mm.get("chat") or {}).get("id"):       # Bot in eine Gruppe geholt: Chat-ID merken
                    ch = mm["chat"]
                    _tg_seen[str(ch["id"])] = {"id": str(ch["id"]), "type": ch.get("type", ""),
                                               "name": ch.get("title") or str(ch["id"]),
                                               "status": (mm.get("new_chat_member") or {}).get("status", "")}
                if u.get("message"):
                    try:
                        tg_handle(u["message"], own=True)
                    except Exception as e:
                        print("MeshCore Telegram:", e, flush=True)
        except Exception as e:
            TG["err"] = str(e)
            print("MeshCore Telegram-Empfang:", e, flush=True)
            time.sleep(20)


def _tg_view(c):
    t = c["tg"]
    try:
        import tafelpost
        shared = tafelpost.RUNNING
    except Exception:
        shared = {"on": False, "err": ""}
    own = bool(t.get("token"))
    return {"on": t.get("on"), "own": own, "token_set": own, "links": t["links"], "bot": TG.get("bot", "") if own else "",
            "running": TG["on"] if own else bool(shared.get("on")),
            "err": TG["err"] if own else (shared.get("err") or TG["err"]), "has_token": bool(_tg_token(c))}


# ======================= API =======================
def _view():
    c = cfg()
    now = time.time()
    cv = json.loads(json.dumps(c))
    cv["tg"].pop("token", None)
    return {"enabled": ENABLED, "cfg": cv, "tg": _tg_view(c), "connected": STATE["connected"], "since": STATE["since"],
            "err": STATE["err"], "self": STATE["self"], "device": STATE["device"],
            "contacts": sorted(STATE["contacts"].values(), key=lambda x: (x["type"] != 1, x["name"].lower())),
            "channels": STATE["channels"], "queue": _out.qsize(), "pending": len(_pend),
            "sent_hour": len([t for t in STATE["sent_hour"] if now - t < 3600]),
            "log": list(LOG)[:80], "unknown": {str(k): v for k, v in (STATE.get("unk") or {}).items()}, "preview": summary(c) if c["report"]["items"] else ""}


def _on():
    if not ENABLED:
        raise HTTPException(404, "MeshCore ist abgeschaltet (MESHCORE=0 in der .env)")


def _clean(d, c):
    if "active" in d:
        c["active"] = bool(d["active"])
    if "host" in d:
        h = str(d["host"] or "").strip()
        if h and not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", h):
            raise HTTPException(400, "Adresse ungültig")
        c["host"] = h
    if "port" in d:
        p = int(d["port"] or 5000)
        if not 1 <= p <= 65535:
            raise HTTPException(400, "Port ungültig")
        c["port"] = p
    if "sync_time" in d:
        c["sync_time"] = bool(d["sync_time"])
    tgt = re.compile(r"ch:\d{1,2}|c:[0-9a-f]{12}")
    if isinstance(d.get("report"), dict):
        r, x = c["report"], d["report"]
        if "on" in x:
            r["on"] = bool(x["on"])
        if "target" in x:
            if not tgt.fullmatch(str(x["target"])):
                raise HTTPException(400, "Ziel ungültig")
            r["target"] = x["target"]
        for k, lo, hi in (("batch_s", 0, 3600), ("gap_s", 0, 86400), ("max_hour", 0, 600), ("summary_min", 0, 10080)):
            if k in x:
                r[k] = max(lo, min(hi, int(x[k] or 0)))
        if "prefix" in x:
            r["prefix"] = str(x["prefix"] or "").strip()[:20]
        if "items" in x:
            items, seen = [], set()
            for it in x["items"] or []:
                dev = str(it.get("dev") or "")
                if not dev or dev in seen or not q("SELECT 1 FROM devices WHERE id=?", (dev,), one=True):
                    continue
                seen.add(dev)
                delta = it.get("delta")
                try:
                    delta = round(float(delta), 2) if delta not in (None, "", 0, "0") else None
                except (TypeError, ValueError):
                    delta = None
                items.append({"dev": dev, "alias": str(it.get("alias") or "").strip()[:20],
                              "change": bool(it.get("change", True)), "delta": delta})
            r["items"] = items
            for dev in list(_last):
                if dev not in seen:
                    _last.pop(dev, None)
    if isinstance(d.get("tg"), dict):
        t, x = c["tg"], d["tg"]
        if "on" in x:
            t["on"] = bool(x["on"])
        if x.get("token_clear"):
            t["token"] = ""
        elif x.get("token"):
            tok = str(x["token"]).strip()
            if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", tok):
                raise HTTPException(400, "Bot-Token sieht falsch aus (123456789:ABC… von @BotFather)")
            t["token"] = tok
        if "links" in x:
            out = []
            for ln in x["links"] or []:
                mk = str(ln.get("mesh") or "")
                chat = str(ln.get("chat") or "").strip()
                if not re.fullmatch(r"ch:\d{1,2}|c:[0-9a-f]{12}|dm", mk):
                    raise HTTPException(400, "Mesh-Ziel ungültig")
                if not re.fullmatch(r"-?\d{3,20}|@[A-Za-z0-9_]{4,64}", chat):
                    raise HTTPException(400, f"Telegram-Chat „{chat}“ ungültig (Chat-ID, z. B. -1001234567890)")
                out.append({"mesh": mk, "chat": chat, "send": bool(ln.get("send", True)),
                            "names": bool(ln.get("names", True))})
            t["links"] = out
    if isinstance(d.get("cmd"), dict):
        m, x = c["cmd"], d["cmd"]
        for k in ("on", "log_alert"):
            if k in x:
                m[k] = bool(x[k])
        if "contacts" in x:
            m["contacts"] = sorted({str(v).lower()[:12] for v in x["contacts"] or [] if re.fullmatch(r"[0-9a-fA-F]{12}", str(v))})
        if "channels" in x:
            m["channels"] = sorted({int(v) for v in x["channels"] or [] if str(v).isdigit() and int(v) < 64})
        if "trigger" in x:
            m["trigger"] = str(x["trigger"] or "").strip()[:8]
        if "pin" in x:
            p = str(x["pin"] or "").strip()
            if p and (" " in p or len(p) > 16):
                raise HTTPException(400, "PIN ohne Leerzeichen, höchstens 16 Zeichen")
            m["pin"] = p
        if "ctl" in x:
            m["ctl"] = [dv for dv in dict.fromkeys(str(v) for v in x["ctl"] or [])
                        if q("SELECT 1 FROM devices WHERE id=?", (dv,), one=True)]
        if "scenes" in x:
            m["scenes"] = list(dict.fromkeys(str(v) for v in x["scenes"] or []))
        if m["on"] and any(True for _ in m["channels"]) and not m["trigger"]:
            raise HTTPException(400, "In Kanälen braucht es ein Vorzeichen (z. B. !)")


@router.get("/api/meshcore")
def api_view(request: Request):
    need(request, "admin")
    if not ENABLED:
        return {"enabled": False}
    return _view()


@router.post("/api/meshcore/config")
async def api_cfg(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    c = json.loads(json.dumps(_cfg()))
    try:
        _clean(d, c)
    except (TypeError, ValueError):
        raise HTTPException(400, "Wert ungültig")
    _save(c)
    if c["report"]["on"]:
        for it in c["report"]["items"]:
            if it["dev"] not in _last:
                _check_item(it, c)              # Ausgangsstand merken, nicht gleich senden
    _summary_t["next"] = 0
    _wake.set()
    return _view()


@router.post("/api/meshcore/send")
async def api_send(request: Request):
    need(request, "admin")
    _on()
    d = await request.json()
    text = str(d.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Text fehlt")
    if not STATE["connected"]:
        raise HTTPException(409, "Knoten nicht verbunden")
    try:
        send(str(d.get("target") or ""), text[:600], "manual")
    except MeshError as e:
        raise HTTPException(400, str(e))
    return _view()


@router.post("/api/meshcore/summary")
async def api_summary(request: Request):
    need(request, "admin")
    _on()
    c = cfg()
    txt = summary(c)
    if not txt:
        raise HTTPException(400, "Keine Geräte zum Melden gewählt")
    if not STATE["connected"]:
        raise HTTPException(409, "Knoten nicht verbunden")
    send(c["report"]["target"], txt, "summary")
    return _view()


@router.post("/api/meshcore/test_cmd")
async def api_test(request: Request):
    """Befehl so pruefen, als kaeme er aus dem Mesh – ohne zu schalten."""
    need(request, "admin")
    _on()
    import asyncio
    import voice
    t = str((await request.json()).get("text") or "").strip()[:200]
    c = cfg()
    low = t.lower().strip(" ?!.")
    if low.startswith(("status", "hilfe", "help")) or low in ("s", "?", ""):
        return {"reply": await asyncio.to_thread(command, "test", t, {**c, "cmd": {**c["cmd"], "on": True}}) or ""}
    res = await asyncio.to_thread(voice.handle, t, None, False, _scope(c))
    return {"reply": _fit(res.get("reply") or ("würde ausgeführt" if res.get("ok") else "nicht verstanden")),
            "ok": res.get("ok")}


@router.post("/api/meshcore/tg_chats")
async def api_tg_chats(request: Request):
    """Telegram-Chats, in denen der Bot Nachrichten gesehen hat (vorher in der Gruppe etwas schreiben)."""
    import asyncio
    need(request, "admin")
    _on()
    c = cfg()
    if c["tg"].get("token"):
        if TG["on"]:
            return {"chats": list(_tg_seen.values()), "bot": TG.get("bot", "")}
        tok = c["tg"]["token"]
    else:
        tok = _tg_token(c)
    if not tok:
        raise HTTPException(400, "Kein Telegram-Bot – Token hier oder unter Benachrichtigungen eintragen")
    import notify
    try:
        chats = await asyncio.to_thread(notify.tg_chats, tok)
        try:
            TG["bot"] = await asyncio.to_thread(notify.tg_check, tok)
        except Exception:
            pass
    except Exception as e:
        raise HTTPException(502, f"Telegram: {e}")
    return {"chats": chats, "bot": TG.get("bot", "")}


@router.post("/api/meshcore/tg_test")
async def api_tg_test(request: Request):
    import asyncio
    need(request, "admin")
    _on()
    chat = str((await request.json()).get("chat") or "")
    try:
        await asyncio.to_thread(_tg, "sendMessage", {"chat_id": chat, "text": "📡 MeshCore-Brücke der RiffOS Cloud: "
                                                     "Verbindung klappt. /mesh zeigt, was hier verbunden ist."})
    except Exception as e:
        raise HTTPException(502, f"Telegram: {e}")
    return {"ok": True}


@router.post("/api/meshcore/reconnect")
async def api_reconnect(request: Request):
    need(request, "admin")
    _on()
    _close()
    STATE["key"] = None
    _wake.set()
    return {"ok": True}
