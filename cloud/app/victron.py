# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Victron per Bluetooth (\"Instant Readout\", wie die Uebersicht in VictronConnect) – lokal, ohne GX und VRM.

Victron-Geraete (SmartSolar/BlueSolar MPPT, SmartShunt/BMV, Smart Battery Sense, Orion Smart/XS, Phoenix,
Blue Smart/Skylla-Ladegeraete, MultiPlus/Quattro ueber VE.Bus-Dongle, Multi/Inverter RS, Lithium Smart,
Lynx Smart BMS, Smart BatteryProtect, DC-Energiezaehler) senden ihre Messwerte AES-verschluesselt in der
Bluetooth-Werbung (Hersteller 0x02E1). Den Schluessel zeigt VictronConnect je Geraet an:
Geraet → Zahnrad → ⋮ → Produktinfo → „Instant Readout über Bluetooth“ einschalten → „Anzeigen“.

Empfaenger ist ein Shelly Gen2+/Gen3/Gen4 in Funkreichweite: Die Cloud spielt das Script \"pagurus-victron\" auf,
das die Victron-Werbung per Shelly.emitEvent(\"victron\", {addr, rssi, data}) ueber MQTT weitergibt
(Bus.on_event). Hoeren mehrere Shellys dasselbe Geraet, bleibt es ein Geraet (\"victron-<adresse>\").
Nur lesen – Schalten geht ueber Instant Readout nicht.

Aufbau der Werbung (nach dem Hersteller-Code): 0-1 Kennung (0x10 …), 2-3 Modell-ID (LE), 4 Datensatz-Art,
5-6 Zaehler/IV (LE), 7 erstes Schluesselbyte (Pruefung), ab 8 verschluesselte Nutzdaten (AES-128-CTR, Zaehler
128 Bit little endian ab IV). Feldaufbau nach Victron „Extra manufacturer data“ (bitweise, LSB zuerst).
Modellnamen (victron_models.py) aus dem gemeinfreien Projekt victron-ble (keshavdv/victron-ble, Unlicense).
"""
import os
import re
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import q, set_setting, setting

router = APIRouter()
ENABLED = os.environ.get("VICTRON", "1").strip().lower() not in ("0", "false", "no", "nein", "off", "aus")   # Plugin Victron
BUS = None
SCRIPT_NAME = "pagurus-victron"
SCRIPT_VER = "1.0"
MIN_INTERVAL = 5            # s: haeufiger wird ein Geraet nicht verbucht (sendet ~1x/s)
OFFLINE_AFTER = 600         # s ohne Werbung -> offline
SEEN_KEEP = 3600            # s: gehoerte Geraete ohne Schluessel in der Liste halten
STATE = {"seen": {}}        # addr -> {model, mid, mode, rssi, via, ts, ok, err}
_last = {}
_lock = threading.Lock()

from victron_models import MODELS                    # Modell-ID -> Name

# ======================= AES-128 (nur Verschluesseln, fuer CTR) =======================
# Reines Python, damit weder Docker-Image noch Windows-Paket ein Zusatzpaket brauchen; ist `cryptography`
# installiert, wird es genommen.
def _mk_sbox():
    """AES-S-Box berechnen (Inverses in GF(2^8) + affine Abbildung) statt 256 Bytes abzutippen."""
    exp, log = [0] * 256, [0] * 256
    x = 1
    for i in range(255):
        exp[i], log[x] = x, i
        x ^= (x << 1) ^ (0x11B if x & 0x80 else 0)       # mal 3
        x &= 0xFF
    sb = []
    for a in range(256):
        b = 0 if a == 0 else exp[(255 - log[a]) % 255]
        s = b
        for k in range(1, 5):
            s ^= ((b << k) | (b >> (8 - k))) & 0xFF
        sb.append(s ^ 0x63)
    return bytes(sb)


_SBOX = _mk_sbox()
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xt(a):
    a <<= 1
    return (a ^ 0x1B) & 0xFF if a & 0x100 else a


def _expand(key):
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [_SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= _RCON[i // 4 - 1]
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def _enc_block(rk, block):
    s = [b ^ k for b, k in zip(block, rk[0])]
    for r in range(1, 11):
        s = [_SBOX[b] for b in s]
        s = [s[(i + 4 * (i % 4)) % 16] for i in range(16)]          # ShiftRows (spaltenweise Ablage)
        if r < 10:
            m = []
            for c in range(4):
                a = s[4 * c:4 * c + 4]
                x = a[0] ^ a[1] ^ a[2] ^ a[3]
                m += [a[i] ^ x ^ _xt(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
            s = m
        s = [b ^ k for b, k in zip(s, rk[r])]
    return bytes(s)


def _ecb(key):
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        return enc.update
    except Exception:
        rk = _expand(key)
        return lambda b: _enc_block(rk, b)


def decrypt(key, iv, data):
    """AES-128-CTR, Zaehlerblock = 128-Bit-Zahl little endian, beginnend beim IV aus der Werbung."""
    enc = _ecb(key)
    out = bytearray()
    for i in range(0, len(data), 16):
        ks = enc((iv + i // 16).to_bytes(16, "little"))
        out += bytes(a ^ b for a, b in zip(data[i:i + 16], ks))
    return bytes(out)


# ======================= Felder =======================
class _Bits:
    def __init__(self, data):
        self.v = int.from_bytes(data, "little")
        self.pos = 0
        self.n = len(data) * 8

    def u(self, bits):
        x = (self.v >> self.pos) & ((1 << bits) - 1)
        self.pos += bits
        return x

    def s(self, bits):
        x = self.u(bits)
        return x - (1 << bits) if x & (1 << (bits - 1)) else x


def _na(x, bits, signed=False):
    """Victron kennzeichnet „nicht verfuegbar“ mit dem groessten Wert des Felds."""
    return None if x == ((1 << (bits - 1)) - 1 if signed else (1 << bits) - 1) else x


def _sc(x, f):
    return None if x is None else round(x * f, 3)


STATES = {0: "Aus", 1: "Energiesparen", 2: "Fehler", 3: "Bulk", 4: "Absorption", 5: "Erhaltung", 6: "Lagerung",
          7: "Ausgleichen", 8: "Durchleiten", 9: "Wechselrichten", 10: "Netzunterstützung", 11: "Netzteil",
          245: "Startet", 246: "Wiederholte Absorption", 247: "Auffrischen", 248: "BatterySafe", 249: "Aktiv",
          252: "Externe Steuerung"}
AC_IN = {0: "AC-Eingang 1", 1: "AC-Eingang 2", 2: "kein Netz"}
AUX = {0: "starter", 1: "midpoint", 2: "temp", 3: None}
KINDS = {1: "Solarladeregler", 2: "Batteriemonitor", 3: "Wechselrichter", 4: "DC/DC-Wandler",
         5: "Lithium-Batterie", 6: "Inverter RS", 8: "Ladegerät", 9: "BatteryProtect", 10: "Lynx Smart BMS",
         11: "Multi RS", 12: "VE.Bus (Multi/Quattro)", 13: "DC-Energiezähler", 15: "Orion XS"}
SENSE = {0xA3A4, 0xA3A5}       # Smart Battery Sense: Batteriemonitor-Format, Temperatur im Aux-Feld


def _state(x):
    return None if x in (None, 0xFF) else STATES.get(x, f"Zustand {x}")


def _aux(r, out):
    aux, mode = r.u(16), r.u(2)
    m = AUX.get(mode)
    if m == "starter":
        v = aux - 0x10000 if aux & 0x8000 else aux
        out["starter_V"] = None if v == 0x7FFF else v / 100
    elif m == "midpoint":
        out["midpoint_V"] = None if aux == 0xFFFF else aux / 100
    elif m == "temp":
        out["temp_C"] = None if aux == 0xFFFF else round(aux / 100 - 273.15, 2)


def parse(mode, p, mid=0):
    """Entschluesselte Nutzdaten -> dict mit Einheiten im Feldnamen."""
    r = _Bits(p + bytes(max(0, 24 - len(p))))
    o = {}
    if mode == 1:                                                 # Solarladeregler
        o["state"] = _state(r.u(8))
        o["error"] = _na(r.u(8), 8)
        o["battery_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        o["battery_A"] = _sc(_na(r.s(16), 16, True), 0.1)
        o["yield_today_kWh"] = _sc(_na(r.u(16), 16), 0.01)
        o["pv_W"] = _na(r.u(16), 16)
        o["load_A"] = _sc(_na(r.u(9), 9), 0.1)
    elif mode in (2, 13):                                         # Batteriemonitor / DC-Energiezaehler
        if mode == 2:
            ttg = _na(r.u(16), 16)
            o["ttg_min"] = ttg
        else:
            o["meter_type"] = r.s(16)
        o["battery_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        alarm = r.u(16)
        o["alarm"] = alarm or None
        _aux(r, o)
        o["battery_A"] = _sc(_na(r.s(22), 22, True), 0.001)
        if mode == 2:
            ah = _na(r.u(20), 20)
            o["consumed_Ah"] = None if ah is None else -ah / 10
            o["soc"] = _sc(_na(r.u(10), 10), 0.1)
        if mid in SENSE:
            o = {"battery_V": o.get("battery_V"), "temp_C": o.get("temp_C")}
    elif mode == 3:                                               # Wechselrichter (Phoenix)
        o["state"] = _state(r.u(8))
        o["alarm"] = r.u(16) or None
        o["battery_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        o["ac_VA"] = _na(r.u(16), 16)
        o["ac_V"] = _sc(_na(r.u(15), 15), 0.01)
        o["ac_A"] = _sc(_na(r.u(11), 11), 0.1)
    elif mode == 4:                                               # Orion Smart DC/DC
        o["state"] = _state(r.u(8))
        o["error"] = _na(r.u(8), 8)
        o["in_V"] = _sc(_na(r.u(16), 16), 0.01)
        o["out_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        o["off_reason"] = r.u(32) or None
    elif mode == 5:                                               # Lithium Smart
        r.u(32)
        o["error"] = r.u(16) or None
        cells = [r.u(7) for _ in range(8)]
        o["cells_V"] = [None if c == 0x7F else (2.6 + c / 100 if c not in (0, 0x7E) else None) for c in cells]
        o["cells_V"] = [None if c is None else round(c, 2) for c in o["cells_V"]]
        o["battery_V"] = _sc(_na(r.u(12), 12), 0.01)
        bal = r.u(4)
        o["balancer"] = {1: "ausgeglichen", 2: "gleicht aus", 3: "ungleich"}.get(bal)
        t = _na(r.u(7), 7)
        o["temp_C"] = None if t is None else t - 40
    elif mode == 6:                                               # Inverter RS
        o["state"] = _state(r.u(8))
        o["error"] = _na(r.u(8), 8)
        o["battery_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        o["battery_A"] = _sc(_na(r.s(16), 16, True), 0.1)
        o["pv_W"] = _na(r.u(16), 16)
        o["yield_today_kWh"] = _sc(_na(r.u(16), 16), 0.01)
        o["ac_out_W"] = _na(r.s(16), 16, True)
    elif mode == 8:                                               # Ladegeraet (Blue Smart, Skylla)
        o["state"] = _state(r.u(8))
        o["error"] = _na(r.u(8), 8)
        for i in (1, 2, 3):
            o[f"out{i}_V"] = _sc(_na(r.u(13), 13), 0.01)
            o[f"out{i}_A"] = _sc(_na(r.u(11), 11), 0.1)
        t = _na(r.u(7), 7)
        o["temp_C"] = None if t is None else t - 40
        o["ac_A"] = _sc(_na(r.u(9), 9), 0.1)
    elif mode == 9:                                               # Smart BatteryProtect
        o["state"] = _state(r.u(8))
        out = r.u(8)
        o["output"] = {1: True, 4: False}.get(out)
        o["error"] = _na(r.u(8), 8) or None
        o["alarm"] = r.u(16) or None
        o["warning"] = r.u(16) or None
        o["in_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        o["out_V"] = _sc(_na(r.u(16), 16), 0.01)
        o["off_reason"] = r.u(32) or None
    elif mode == 10:                                              # Lynx Smart BMS
        o["error"] = r.u(8) or None
        o["ttg_min"] = _na(r.u(16), 16)
        o["battery_V"] = _sc(_na(r.s(16), 16, True), 0.01)
        o["battery_A"] = _sc(_na(r.s(16), 16, True), 0.1)
        r.u(16)
        o["alarm"] = r.u(18) or None
        o["soc"] = _sc(_na(r.u(10), 10), 0.1)
        ah = _na(r.u(20), 20)
        o["consumed_Ah"] = None if ah is None else ah / 10
        t = _na(r.u(7), 7)
        o["temp_C"] = None if t is None else t - 40
    elif mode == 11:                                              # Multi RS (Bytes, kein Bitfeld)
        st = r.u(8)
        o["state"] = _state(st)
        o["error"] = _na(r.u(8), 8)
        o["battery_A"] = _sc(_na(r.s(16), 16, True), 0.1)
        o["battery_V"] = _sc(_na(r.u(14), 14), 0.01)
        o["ac_in"] = AC_IN.get(r.u(2))
        o["ac_in_W"] = _na(r.s(16), 16, True)
        o["ac_out_W"] = _na(r.s(16), 16, True)
        o["pv_W"] = _na(r.u(16), 16)
        o["yield_today_kWh"] = _sc(_na(r.u(16), 16), 0.01)
    elif mode == 12:                                              # VE.Bus (MultiPlus/Quattro)
        o["state"] = _state(r.u(8))
        o["error"] = r.u(8) or None
        o["battery_A"] = _sc(_na(r.s(16), 16, True), 0.1)
        o["battery_V"] = _sc(_na(r.u(14), 14), 0.01)
        o["ac_in"] = AC_IN.get(r.u(2))
        o["ac_in_W"] = _na(r.s(19), 19, True)
        o["ac_out_W"] = _na(r.s(19), 19, True)
        o["alarm"] = {1: "Warnung", 2: "Alarm"}.get(r.u(2))
        t = _na(r.u(7), 7)
        o["temp_C"] = None if t is None else t - 40
        o["soc"] = _na(r.u(7), 7)
    elif mode == 15:                                              # Orion XS
        o["state"] = _state(r.u(8))
        o["error"] = _na(r.u(8), 8)
        o["out_V"] = _sc(_na(r.u(16), 16), 0.01)
        o["out_A"] = _sc(_na(r.u(16), 16), 0.1)
        o["in_V"] = _sc(_na(r.u(16), 16), 0.01)
        o["in_A"] = _sc(_na(r.u(16), 16), 0.1)
        o["off_reason"] = r.u(32) or None
    else:
        raise ValueError(f"Datensatz-Art 0x{mode:02X} wird nicht unterstützt")
    if o.get("error") == 0:
        o["error"] = None
    return o


def header(raw):
    if len(raw) < 9 or raw[0] != 0x10:
        raise ValueError("keine Victron-Instant-Readout-Werbung")
    mid = int.from_bytes(raw[2:4], "little")
    return {"mid": mid, "mode": raw[4], "iv": int.from_bytes(raw[5:7], "little"), "kb": raw[7],
            "model": MODELS.get(mid) or f"Victron 0x{mid:04X}"}


def decode(raw, key_hex):
    """Komplette Werbung (ab 0x10, ohne Hersteller-Code) + Schluessel (32 Hex) -> (Kopf, Werte)."""
    h = header(raw)
    key = bytes.fromhex(key_hex)
    if len(key) != 16:
        raise ValueError("Schlüssel muss 32 Hex-Zeichen haben")
    if key[0] != h["kb"]:
        raise ValueError("Schlüssel passt nicht (falsches Gerät oder in VictronConnect geändert)")
    return h, parse(h["mode"], decrypt(key, h["iv"], raw[8:]), h["mid"])


# ======================= Anzeige =======================
LABELS = [  # Feld, Beschriftung, Einheit, Nachkommastellen
    ("soc", "Ladung", "%", 1), ("battery_V", "Batterie", "V", 2), ("battery_A", "Strom", "A", 1),
    ("pv_W", "PV-Leistung", "W", 0), ("yield_today_kWh", "Ertrag heute", "kWh", 2), ("load_A", "Last", "A", 1),
    ("consumed_Ah", "Verbraucht", "Ah", 1), ("ttg_min", "Restzeit", "min", 0), ("starter_V", "Starterbatterie", "V", 2),
    ("midpoint_V", "Mittelpunkt", "V", 2), ("temp_C", "Temperatur", "°C", 1), ("in_V", "Eingang", "V", 2),
    ("in_A", "Eingang", "A", 1), ("out_V", "Ausgang", "V", 2), ("out_A", "Ausgang", "A", 1),
    ("out1_V", "Ausgang", "V", 2), ("out1_A", "Ausgang", "A", 1), ("out2_V", "Ausgang 2", "V", 2),
    ("out2_A", "Ausgang 2", "A", 1), ("out3_V", "Ausgang 3", "V", 2), ("out3_A", "Ausgang 3", "A", 1),
    ("ac_in_W", "AC-Eingang", "W", 0), ("ac_out_W", "AC-Ausgang", "W", 0), ("ac_VA", "AC-Ausgang", "VA", 0),
    ("ac_V", "AC-Spannung", "V", 1), ("ac_A", "AC-Strom", "A", 1),
]


def kv(v):
    """Werte fuer die Geraetekarte: [[Beschriftung, Wert, Einheit, Stellen], …] ohne leere Felder."""
    out = [[l, v[k], u, n] for k, l, u, n in LABELS if v.get(k) is not None]
    if v.get("battery_V") is not None and v.get("battery_A") is not None and "pv_W" not in v:
        out.insert(3, ["Leistung", round(v["battery_V"] * v["battery_A"], 1), "W", 0])
    if v.get("cells_V"):
        cs = [c for c in v["cells_V"] if c is not None]
        if cs:
            out.append(["Zellen", f"{min(cs):.2f}–{max(cs):.2f}", "V", None])
    if v.get("state"):
        out.insert(0, ["Zustand", v["state"], "", None])
    if v.get("ac_in"):
        out.append(["AC-Netz", v["ac_in"], "", None])
    if v.get("balancer"):
        out.append(["Balancer", v["balancer"], "", None])
    if v.get("output") is not None:
        out.insert(0, ["Ausgang", "an" if v["output"] else "aus", "", None])
    return out


# ======================= Konfiguration =======================
def cfg():
    c = setting("victron") or {}
    c.setdefault("devices", {})          # addr -> {"key": hex, "name": str}
    c.setdefault("ignore", [])
    return c


def norm_addr(a):
    a = re.sub(r"[^0-9a-f]", "", str(a or "").lower())
    if len(a) != 12:
        raise ValueError("Bluetooth-Adresse ungültig")
    return ":".join(a[i:i + 2] for i in range(0, 12, 2))


def dev_id(addr):
    return "victron-" + addr.replace(":", "").lower()


def is_victron(dev):
    return str(dev or "").startswith("victron-")


# ======================= Empfang =======================
def on_adv(gw, d):
    """Event \"victron\" vom Shelly-Script: {"addr", "rssi", "data": Hex ab 0x10}."""
    import bus
    try:
        addr = norm_addr(d.get("addr"))
        raw = bytes.fromhex(str(d.get("data") or ""))
        h = header(raw)
    except (ValueError, TypeError, AttributeError):
        return
    now = time.time()
    c = cfg()
    dc = c["devices"].get(addr)
    with _lock:
        seen = STATE["seen"].setdefault(addr, {})
        seen.update(model=h["model"], kind=KINDS.get(h["mode"], f"0x{h['mode']:02X}"), rssi=d.get("rssi"),
                    via=gw, ts=now)
        if now - _last.get(addr, 0) < MIN_INTERVAL:
            return
        _last[addr] = now
    if not dc or not dc.get("key") or addr in c["ignore"]:
        return
    dev = dev_id(addr)
    try:
        h, v = decode(raw, dc["key"])
    except ValueError as e:
        with _lock:
            seen.update(ok=False, err=str(e))
        bus.ensure(dev)
        bus.set_status(dev, "victron:0", {"err": str(e), "rssi": d.get("rssi"), "via": gw}, merge=True, live=False)
        return
    with _lock:
        seen.update(ok=True, err="")
    bus.ensure(dev)
    r = q("SELECT model, app FROM devices WHERE id=?", (dev,), one=True)
    if not r or r["app"] != "Victron" or r["model"] != h["model"]:
        q("UPDATE devices SET model=?, app='Victron', gen=0, ver=?, name=COALESCE(NULLIF(name,''), ?) WHERE id=?",
          (h["model"], "Instant Readout", dc.get("name") or h["model"], dev))
    st = {k: v.get(k) for k in v}
    kind = "Battery Sense" if h["mid"] in SENSE else KINDS.get(h["mode"], "")
    st.update(kind=kind, kv=kv(v), rssi=d.get("rssi"), via=gw, err=None, addr=addr)
    bus.set_status(dev, "victron:0", st)
    if v.get("temp_C") is not None:
        import shade
        shade.sensor(dev, "temperature:0", {"tC": v["temp_C"]})


def _loop():
    import bus
    while True:
        time.sleep(60)
        try:
            lim = time.time() - OFFLINE_AFTER
            for r in q("SELECT id FROM devices WHERE id LIKE 'victron-%' AND online=1 AND COALESCE(last_seen,0)<?",
                       (lim,)):
                bus.seen(r["id"], online=False)
            with _lock:
                for a in [a for a, s in STATE["seen"].items() if s.get("ts", 0) < time.time() - SEEN_KEEP]:
                    STATE["seen"].pop(a, None)
        except Exception as e:
            print("victron:", e)


def forget(dev):
    """Geraet in der Cloud geloescht: Schluessel entfernen, damit es nicht wieder angelegt wird."""
    c = cfg()
    for a in list(c["devices"]):
        if dev_id(a) == dev:
            c["devices"].pop(a)
    set_setting("victron", c)
    return 0


def start(bus_obj):
    global BUS
    BUS = bus_obj
    if not ENABLED:
        return
    threading.Thread(target=_loop, daemon=True).start()


# ======================= Shelly-Script =======================
SCRIPT = """// pagurus-victron v%s – Victron Instant Readout (Bluetooth) an die Pagurus Cloud
// Gibt die Bluetooth-Werbung von Victron-Geraeten (Hersteller 0x02E1) per Event \"victron\" weiter.
// Entschluesselt wird in der Cloud. Von der Pagurus Cloud aufgespielt – Aenderungen werden ueberschrieben.
let MIN_MS = %d;
let HX = "0123456789abcdef";
let last = {};
function hex(s) {
  let h = "";
  for (let i = 0; i < s.length; i++) { let c = s.at(i); h += HX.charAt(c >> 4) + HX.charAt(c & 15); }
  return h;
}
function onScan(ev, res) {
  if (ev !== BLE.Scanner.SCAN_RESULT || !res || !res.manufacturer_data) return;
  let d = res.manufacturer_data["02e1"];
  if (typeof d !== "string" || d.length < 9 || d.at(0) !== 0x10) return;
  let now = Shelly.getUptimeMs();
  if (last[res.addr] !== undefined && now - last[res.addr] < MIN_MS) return;
  last[res.addr] = now;
  Shelly.emitEvent("victron", { addr: res.addr, rssi: res.rssi, data: hex(d) });
}
BLE.Scanner.Subscribe(onScan);
if (!BLE.Scanner.isRunning()) {
  BLE.Scanner.Start({ duration_ms: BLE.Scanner.INFINITE_SCAN, active: false });
}
""" % (SCRIPT_VER, MIN_INTERVAL * 1000)


def install(gw):
    """Script auf einen Shelly Gen2+ spielen, Bluetooth einschalten, Script starten (Autostart)."""
    import scripts
    rpc = BUS.rpc
    try:
        reboot = bool((rpc(gw, "BLE.SetConfig", {"config": {"enable": True}}) or {}).get("restart_required"))
    except Exception as e:
        raise RuntimeError(f"Bluetooth am Gerät nicht einschaltbar: {e}") from None
    lst = (rpc(gw, "Script.List") or {}).get("scripts", [])
    sid = next((s["id"] for s in lst if s.get("name") == SCRIPT_NAME), None)
    if sid is None:
        sid = (rpc(gw, "Script.Create", {"name": SCRIPT_NAME}) or {}).get("id")
        if sid is None:
            raise RuntimeError("Gerät hat kein Script angelegt")
    else:
        try:
            rpc(gw, "Script.Stop", {"id": sid})
        except Exception:
            pass
    scripts.put(gw, sid, SCRIPT, False, f"Victron-Empfänger v{SCRIPT_VER}")
    rpc(gw, "Script.SetConfig", {"id": sid, "config": {"enable": True}})       # Autostart
    if reboot:                                  # Bluetooth war aus: erst nach Neustart aktiv, Script startet dann
        rpc(gw, "Shelly.Reboot")
    else:
        rpc(gw, "Script.Start", {"id": sid})
    c = cfg()
    gws = set(c.get("gateways", []))
    gws.add(gw)
    c["gateways"] = sorted(gws)
    set_setting("victron", c)
    return {"ok": True, "id": sid, "reboot": reboot}


def uninstall(gw):
    rpc = BUS.rpc
    lst = (rpc(gw, "Script.List") or {}).get("scripts", [])
    for s in lst:
        if s.get("name") == SCRIPT_NAME:
            try:
                rpc(gw, "Script.Stop", {"id": s["id"]})
            except Exception:
                pass
            rpc(gw, "Script.Delete", {"id": s["id"]})
    c = cfg()
    c["gateways"] = [g for g in c.get("gateways", []) if g != gw]
    set_setting("victron", c)
    return {"ok": True}


# ======================= API =======================
def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _view():
    c = cfg()
    now = time.time()
    with _lock:
        seen = {a: dict(s) for a, s in STATE["seen"].items()}
    out = []
    for a in sorted(set(seen) | set(c["devices"])):
        s = seen.get(a, {})
        dc = c["devices"].get(a, {})
        r = q("SELECT name, online FROM devices WHERE id=?", (dev_id(a),), one=True)
        out.append({"addr": a, "dev": dev_id(a), "model": s.get("model") or "", "kind": s.get("kind") or "",
                    "rssi": s.get("rssi"), "via": s.get("via"), "age": round(now - s["ts"]) if s.get("ts") else None,
                    "key_set": bool(dc.get("key")), "ok": s.get("ok"), "err": s.get("err") or "",
                    "name": (r["name"] if r else None) or dc.get("name") or "", "online": bool(r and r["online"])})
    gws = []
    for g in c.get("gateways", []):
        r = q("SELECT name, online FROM devices WHERE id=?", (g,), one=True)
        gws.append({"dev": g, "name": (r["name"] if r else None) or g, "online": bool(r and r["online"])})
    cand = [{"dev": r["id"], "name": r["name"] or r["id"]} for r in
            q("SELECT id, name FROM devices WHERE COALESCE(gen,1)>=2 AND id NOT LIKE '%~%' AND hidden=0 "
              "AND COALESCE(comp,'')!='sensor:0' AND id NOT LIKE 'fritz-%' AND id NOT LIKE 'elevate-%' "
              "AND id NOT LIKE 'victron-%' AND id NOT LIKE 'nuki-%' AND id NOT LIKE 'blu-%' "
              "AND UPPER(COALESCE(app,'')) NOT LIKE 'PAGURUS%' AND UPPER(COALESCE(app,'')) NOT LIKE 'HERMIT%' "
              "AND UPPER(COALESCE(model,'')) NOT LIKE 'PAGURUS%' AND UPPER(COALESCE(model,'')) NOT LIKE 'HERMIT%' "
              "ORDER BY name")]
    return {"devices": out, "gateways": gws, "candidates": cand, "script_ver": SCRIPT_VER}


@router.get("/api/victron")
def api_view(request: Request):
    need(request, "admin")
    return _view()


@router.post("/api/victron/key")
async def api_key(request: Request):
    """{"addr", "key", "name"?} – Schluessel eintragen; key "" loescht Schluessel und Geraet."""
    need(request, "admin")
    d = await request.json()
    try:
        addr = norm_addr(d.get("addr"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    key = re.sub(r"[^0-9a-fA-F]", "", str(d.get("key") or "")).lower()
    c = cfg()
    if not key:
        c["devices"].pop(addr, None)
    else:
        if len(key) != 32:
            raise HTTPException(400, "Schlüssel muss 32 Hex-Zeichen haben (VictronConnect → Produktinfo → Instant Readout)")
        c["devices"][addr] = {"key": key, "name": str(d.get("name") or "").strip()[:60]}
        c["ignore"] = [a for a in c["ignore"] if a != addr]
    set_setting("victron", c)
    with _lock:
        _last.pop(addr, None)
        if addr in STATE["seen"]:
            STATE["seen"][addr].update(ok=None, err="")
    return _view()


@router.post("/api/victron/gateway")
async def api_gateway(request: Request):
    """{"dev", "remove"?: true} – Shelly als Victron-Empfaenger einrichten bzw. Script entfernen."""
    import asyncio
    need(request, "admin")
    d = await request.json()
    dev = str(d.get("dev") or "")
    if not q("SELECT 1 FROM devices WHERE id=?", (dev,), one=True):
        raise HTTPException(404, "Unbekanntes Gerät")
    try:
        await asyncio.to_thread(uninstall if d.get("remove") else install, dev)
    except Exception as e:
        raise HTTPException(502, str(e))
    return _view()
