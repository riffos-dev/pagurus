# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Demo-Modus: simuliert einige Shelly-Gen2-Geraete ueber MQTT, damit die Cloud ohne echte Geraete etwas zeigt.

Einschalten mit DEMO=1 (Windows-Paket: Frage beim ersten Start, Linux: install.sh --demo bzw. DEMO=1 in der .env).
Die Geraete verhalten sich wie echte: Status per MQTT (<id>/status/…, <id>/online), RPC unter <id>/rpc mit Antwort
an <src>/rpc. Beim ersten Start legt die Demo Raeume, Waschmaschine, Kuehlschrank und eine Woche Verlauf an.
Echte Geraete koennen gleichzeitig verbunden sein. Demo-Geraete haben IDs mit "demo" und lassen sich loeschen.
"""
import json
import math
import os
import random
import threading
import time
from datetime import datetime

import paho.mqtt.client as mqtt

import core
from core import q, set_setting, setting

HOST = os.environ.get("MQTT_HOST", "mosquitto")
PORT = int(os.environ.get("MQTT_PORT", "1883"))
USER = os.environ.get("MQTT_USER", "")
PASS = os.environ.get("MQTT_PASS", "")
TICK = 5

# id, Modell, App, Komponente, Name, Raum, Art
DEVICES = [
    ("shellyplus1pm-demo0001", "SNSW-001P16EU", "Plus1PM", "switch:0", "Deckenlampe", "Wohnzimmer", "lamp"),
    ("shellyplusdimmer-demo0002", "SNDM-0013US", "PlusDimmer", "light:0", "Stehlampe", "Wohnzimmer", "dimmer"),
    ("shellyplus2pm-demo0003", "SNSW-102P16EU", "Plus2PM", "cover:0", "Rollladen Terrasse", "Wohnzimmer", "cover"),
    ("shellyplusplugs-demo0004", "SNPL-00112EU", "PlusPlugS", "switch:0", "Kühlschrank", "Küche", "fridge"),
    ("shellyplusplugs-demo0005", "SNPL-00112EU", "PlusPlugS", "switch:0", "Waschmaschine", "Bad", "washer"),
    ("shellyplusplugs-demo0006", "SNPL-00112EU", "PlusPlugS", "switch:0", "Schreibtisch", "Büro", "pc"),
    ("shellyplus1-demo0007", "SNSW-001X16EU", "Plus1", "switch:0", "Außenlicht", "Garten", "lamp"),
    ("shellyhtg3-demo0008", "S3SN-0U12A", "HTG3", "temperature:0", "Temperatur Garten", "Garten", "ht"),
    ("shellyplus2pm-demo0009", "SNSW-102P16EU", "Plus2PM", "cover:0", "Rollladen Fenster", "Wohnzimmer", "cover"),
    ("shellypro2pm-demo0010", "SPSW-202PE16EU", "Pro2PM", "cover:0", "Rollo Küche", "Küche", "cover"),
    ("shellyplus2pm-demo0011", "SNSW-102P16EU", "Plus2PM", "cover:0", "Rollladen Schlafzimmer", "Schlafzimmer", "cover"),
]

COVER_START = {"shellypro2pm-demo0010": 40, "shellyplus2pm-demo0011": 0}   # Startposition, sonst offen

# Zeitplaene direkt auf dem Geraet (wie aus der Shelly-App) – zum Ausprobieren von „Von Geraeten uebernehmen“
JOBS = {
    "shellyplus2pm-demo0003": [
        {"id": 1, "enable": True, "timespec": "0 30 7 * * MON,TUE,WED,THU,FRI", "calls": [{"method": "cover.open", "params": {"id": 0}}]},
        {"id": 2, "enable": True, "timespec": "@sunset+15m", "calls": [{"method": "Cover.Close", "params": {"id": 0}}]}],
    "shellyplus2pm-demo0009": [
        {"id": 1, "enable": True, "timespec": "@sunset+15m * * *", "calls": [{"method": "Cover.Close", "params": {"id": 0}}]}],
    "shellyplus1-demo0007": [
        {"id": 1, "enable": True, "timespec": "0 0 22 * * *", "calls": [{"method": "Switch.Set", "params": {"id": 0, "on": False}}]},
        {"id": 2, "enable": False, "timespec": "0 0 12 1 * *", "calls": [{"method": "Script.Start", "params": {"id": 1}}]}],
}

# Waschprogramm: (Dauer s, Leistung W) – Aufheizen, Waschen, Spuelen, Schleudern
WASH = [(240, 2050), (900, 180), (300, 90), (420, 260), (180, 520), (60, 3)]


class Dev:
    def __init__(self, did, model, app, comp, name, room, kind, n):
        self.id, self.model, self.app, self.comp, self.name, self.room, self.kind = did, model, app, comp, name, room, kind
        self.mac = "DEMO%08X" % n
        self.ip = f"10.99.0.{10 + n}"
        self.on = kind in ("fridge", "washer", "pc")
        self.bri = 60
        self.pos = COVER_START.get(did, 100)
        self.target = None
        self.state = "open" if self.pos == 100 else "closed" if self.pos == 0 else "stopped"
        self.last_dir = "open"
        self.total = random.uniform(5000, 90000)
        self.w = 0.0
        self.phase = random.uniform(0, 1)
        self.wash_t = None                 # laufendes Waschprogramm: Startzeit
        self.next_wash = time.time() + 120
        self.temp = 8.0
        self.rh = 70.0
        self.pub_ts = 0

    # ---- Physik ----
    def power(self, now):
        if not self.on and self.kind not in ("cover",):
            return 0.0
        k = self.kind
        if k == "lamp":
            return 42.0 + random.uniform(-0.4, 0.4)
        if k == "dimmer":
            return round(0.6 * self.bri + random.uniform(-0.3, 0.3), 1)
        if k == "fridge":                  # 9 min Kompressor, 21 min Pause
            c = (now / 1800.0 + self.phase) % 1.0
            return 78.0 + random.uniform(-3, 3) if c < 0.3 else 1.2
        if k == "pc":
            h = datetime.now().hour
            return (95.0 + random.uniform(-15, 25)) if 8 <= h < 22 else 4.5
        if k == "washer":
            if self.wash_t is None:
                if now >= self.next_wash:
                    self.wash_t = now
                return 0.8
            t = now - self.wash_t
            for dur, w in WASH:
                if t < dur:
                    return w * random.uniform(0.9, 1.1)
                t -= dur
            self.wash_t = None
            self.next_wash = now + random.uniform(1.5, 3) * 3600
            return 0.8
        if k == "cover":
            return 120.0 if self.state in ("opening", "closing") else 0.0
        return 0.0

    def step(self, now):
        if self.kind == "cover" and self.state in ("opening", "closing"):
            d = 4 if self.state == "opening" else -4
            self.pos = max(0, min(100, self.pos + d))
            if self.target is not None and ((d > 0 and self.pos >= self.target) or (d < 0 and self.pos <= self.target)):
                self.pos = self.target
                self.state, self.target = "stopped", None
            elif self.pos in (0, 100):
                self.state, self.target = ("open" if self.pos == 100 else "closed"), None
        if self.kind == "ht":
            h = datetime.now().hour + datetime.now().minute / 60.0
            self.temp = round(9 + 6 * math.sin((h - 9) / 24 * 2 * math.pi) + random.uniform(-0.2, 0.2), 1)
            self.rh = round(max(30, min(98, 75 - 2 * (self.temp - 9) + random.uniform(-1, 1))), 1)
        old = self.w
        self.w = round(self.power(now), 1)
        self.total += (old + self.w) / 2 * TICK / 3600.0
        return abs(self.w - old) > max(5.0, old * 0.1)

    # ---- Status wie ein Shelly ----
    def status(self):
        cid = int(self.comp.split(":")[1])
        en = {"total": round(self.total, 3), "by_minute": [0, 0, 0], "minute_ts": int(time.time())}
        if self.kind == "ht":
            return {"id": cid, "tC": self.temp, "tF": round(self.temp * 1.8 + 32, 1)}
        if self.kind == "cover":
            return {"id": cid, "source": "demo", "state": self.state, "apower": self.w, "voltage": 230.1,
                    "current": round(self.w / 230, 3), "pf": 0.9, "freq": 50.0, "aenergy": en,
                    "temperature": {"tC": 41.2, "tF": 106.2}, "pos_control": True, "last_direction": self.last_dir,
                    "current_pos": self.pos, **({"target_pos": self.target} if self.target is not None else {})}
        st = {"id": cid, "source": "demo", "output": self.on}
        if self.kind == "dimmer":
            st["brightness"] = self.bri
        if self.app != "Plus1":
            st.update(apower=self.w, voltage=round(230 + random.uniform(-1.5, 1.5), 1),
                      current=round(self.w / 230, 3), aenergy=en, temperature={"tC": 38.5, "tF": 101.3})
        return st

    def info(self):
        return {"name": self.name, "id": self.id, "mac": self.mac, "slot": 0, "model": self.model, "gen": 2,
                "fw_id": "20260101-000000/1.6.2-demo", "ver": "1.6.2", "app": self.app, "auth_en": False,
                "auth_domain": None, "ip": self.ip}


class Demo:
    def __init__(self):
        self.devs = [Dev(*d, n) for n, d in enumerate(DEVICES, 1)]
        self.by_id = {d.id: d for d in self.devs}
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"pagurus-demo-{os.getpid()}")
        if USER:
            self.c.username_pw_set(USER, PASS)
        self.c.on_connect = self.on_connect
        self.c.on_message = self.on_message
        self.lock = threading.Lock()

    def start(self):
        self.seed_history()
        self.c.connect_async(HOST, PORT, keepalive=60)
        self.c.loop_start()
        threading.Thread(target=self.loop, daemon=True, name="demo").start()
        print(f"Demo-Modus: {len(self.devs)} simulierte Geräte", flush=True)

    def on_connect(self, c, userdata, flags, rc, props=None):
        if rc.is_failure:
            return
        c.subscribe([(f"{d.id}/rpc", 0) for d in self.devs])
        for d in self.devs:
            self.announce(d)

    def announce(self, d):
        self.c.publish(f"{d.id}/online", "true", retain=True)
        self.c.publish(f"{d.id}/info", json.dumps(d.info()), retain=True)
        self.pub(d)
        threading.Timer(3, self.setup_row, args=(d,)).start()

    def pub(self, d):
        d.pub_ts = time.time()
        if d.kind == "ht":
            self.c.publish(f"{d.id}/status/temperature:0", json.dumps(d.status()))
            self.c.publish(f"{d.id}/status/humidity:0", json.dumps({"id": 0, "rh": d.rh}))
            self.c.publish(f"{d.id}/status/devicepower:0",
                           json.dumps({"id": 0, "battery": {"V": 5.9, "percent": 87}, "external": {"present": False}}))
            return
        self.c.publish(f"{d.id}/status/{d.comp}", json.dumps(d.status()))

    def setup_row(self, d):
        """Raum und Name einmalig setzen; Waschmaschine/Kuehlschrank anlegen. Spaetere Aenderungen bleiben."""
        try:
            if setting(f"demo_row_{d.id}"):
                return
            q("UPDATE devices SET room=?, name=? WHERE id=? AND COALESCE(room,'')=''", (d.room, d.name, d.id))
            if d.kind == "washer":
                import engine
                if not engine.appliance(d.id):
                    engine.set_appliance(d.id, {"type": "washer"})
            if d.kind == "fridge":
                import fridge
                if not fridge.get(d.id):
                    fridge.save(d.id, {"type": "fridge"})
            set_setting(f"demo_row_{d.id}", True)
        except Exception as e:
            print("Demo:", e, flush=True)

    # ---- RPC ----
    def on_message(self, c, userdata, msg):
        try:
            req = json.loads(msg.payload)
            d = self.by_id.get(msg.topic.split("/")[0])
            if not d or "method" not in req:
                return
            with self.lock:
                res, err = self.rpc(d, req["method"], req.get("params") or {})
            out = {"id": req.get("id"), "src": d.id, "dst": req.get("src")}
            if err:
                out["error"] = {"code": -114, "message": err}
            else:
                out["result"] = res
            if req.get("src"):
                c.publish(f"{req['src']}/rpc", json.dumps(out))
        except Exception as e:
            print("Demo-RPC:", e, flush=True)

    def rpc(self, d, m, p):
        now = time.time()
        if m == "Shelly.GetDeviceInfo":
            return d.info(), None
        if m in ("Shelly.GetStatus",):
            return {d.comp: d.status(), "sys": self.sys(d), "wifi": self.wifi(d)}, None
        if m == "Sys.GetStatus":
            return self.sys(d), None
        if m == "WiFi.GetStatus":
            return self.wifi(d), None
        if m == "MQTT.GetConfig":
            return {"enable": True, "server": f"{HOST}:{PORT}", "client_id": d.id, "topic_prefix": d.id,
                    "rpc_ntf": True, "status_ntf": True, "enable_control": True}, None
        if m == "Shelly.GetConfig":
            return {d.comp: {"id": 0, "name": d.name}, "sys": {"device": {"name": d.name, "mac": d.mac}}}, None
        kind, _, act = m.partition(".")
        if kind in ("Switch", "Light") and d.comp.split(":")[0] == kind.lower():
            was = {"was_on": d.on}
            if act == "Set":
                if "on" in p:
                    d.on = bool(p["on"])
                if "brightness" in p:
                    d.bri = max(1, min(100, int(p["brightness"])))
                if p.get("toggle_after") and d.on:
                    threading.Timer(float(p["toggle_after"]), self.toggle_off, args=(d,)).start()
            elif act == "Toggle":
                d.on = not d.on
            elif act != "GetStatus":
                return None, f"Methode {m} gibt es in der Demo nicht"
            if act != "GetStatus":
                d.step(now)
                self.pub(d)
                return was, None
            return d.status(), None
        if kind == "Cover" and d.kind == "cover":
            if act == "Open":
                d.state, d.target, d.last_dir = "opening", None, "open"
            elif act == "Close":
                d.state, d.target, d.last_dir = "closing", None, "close"
            elif act == "Stop":
                d.state, d.target = "stopped", None
            elif act == "Calibrate":                   # Demo: Kalibrierfahrt = einmal ganz zu
                d.state, d.target, d.last_dir = "closing", None, "close"
            elif act == "GoToPosition":
                t = max(0, min(100, int(p.get("pos", 0))))
                if t != d.pos:
                    d.target = t
                    d.state = "opening" if t > d.pos else "closing"
                    d.last_dir = "open" if t > d.pos else "close"
            elif act != "GetStatus":
                return None, f"Methode {m} gibt es in der Demo nicht"
            if act != "GetStatus":
                d.step(now)
                self.pub(d)
                return None, None
            return d.status(), None
        if m in ("Script.List",):
            return {"scripts": []}, None
        if m.startswith("Schedule."):
            jobs = setting(f"demo_jobs_{d.id}", JOBS.get(d.id, []))
            if m == "Schedule.List":
                return {"jobs": jobs, "rev": 1}, None
            if m == "Schedule.Delete":
                set_setting(f"demo_jobs_{d.id}", [j for j in jobs if j["id"] != p.get("id")])
                return {"rev": 2}, None
            if m == "Schedule.DeleteAll":
                set_setting(f"demo_jobs_{d.id}", [])
                return {"rev": 2}, None
        if m == "Sys.GetConfig":
            return {"device": {"name": d.name, "mac": d.mac}, "location": {"tz": "Europe/Berlin", "lat": 53.87, "lon": 8.69},
                    "sntp": {"server": setting(f"demo_sntp_{d.id}", "time.google.com")}}, None
        if m == "Sys.SetConfig":
            srv = ((p.get("config") or {}).get("sntp") or {}).get("server")
            if srv:
                set_setting(f"demo_sntp_{d.id}", srv)
            return {"restart_required": False}, None
        if m in ("Shelly.CheckForUpdate",):
            return {}, None
        return None, f"Demo-Gerät: {m} wird nicht unterstützt"

    def toggle_off(self, d):
        with self.lock:
            d.on = False
            self.pub(d)

    def sys(self, d):
        return {"mac": d.mac, "restart_required": False, "time": datetime.now().strftime("%H:%M"),
                "unixtime": int(time.time()), "uptime": int(time.time() - START), "ram_size": 260000,
                "ram_free": 140000, "fs_size": 458752, "fs_free": 200000, "available_updates": {}}

    def wifi(self, d):
        return {"sta_ip": d.ip, "status": "got ip", "ssid": "Demo-WLAN", "rssi": -55 - (hash(d.id) % 20)}

    # ---- Hauptschleife ----
    def loop(self):
        while True:
            time.sleep(TICK)
            now = time.time()
            with self.lock:
                for d in self.devs:
                    try:
                        changed = d.step(now)
                        moving = d.kind == "cover" and d.state in ("opening", "closing")
                        if changed or moving or now - d.pub_ts >= 30:
                            self.pub(d)
                    except Exception as e:
                        print("Demo:", d.id, e, flush=True)

    # ---- Verlauf der letzten 7 Tage (einmalig), damit Energie und Grafiken nicht leer sind ----
    def seed_history(self):
        if setting("demo_seeded"):
            return
        try:
            end = int(time.time()) // 60 * 60
            start = end - 7 * 86400
            rows, days, hours = [], {}, {}
            for d in self.devs:
                if d.kind in ("ht",) or d.app == "Plus1":
                    continue
                sim = Dev(d.id, d.model, d.app, d.comp, d.name, d.room, d.kind, 0)
                sim.phase = d.phase
                for ts in range(start, end, 300):
                    lt = datetime.fromtimestamp(ts, core.TZ)
                    h = lt.hour
                    if d.kind == "washer":
                        wash = lt.weekday() in (0, 2, 5) and h == 10
                        m = lt.minute
                        w = (2000 if m < 5 else 200 if m < 40 else 500 if m < 50 else 1) if wash else 0.8
                    elif d.kind == "cover":
                        w = 120.0 if h in (7, 21) and lt.minute < 5 else 0.0
                    else:
                        if d.kind == "lamp":
                            sim.on = h >= 18 or h < 1 or 6 <= h < 7
                        elif d.kind == "dimmer":
                            sim.on, sim.bri = 19 <= h < 23, 60
                        w = sim.power(ts)
                    wh = w * 300 / 3600.0
                    for k in range(5):
                        rows.append((d.id, ts + 60 * k, round(w, 1), round(w, 1)))
                    day = lt.strftime("%Y-%m-%d")
                    days[(d.id, day)] = days.get((d.id, day), 0) + wh
                    hk = lt.strftime("%Y-%m-%d %H")
                    hours[(d.id, hk)] = hours.get((d.id, hk), 0) + wh
            with core._lock:
                core.DB.executemany("INSERT OR IGNORE INTO power(dev, ts, w, wmax) VALUES(?,?,?,?)", rows)
                core.DB.executemany("INSERT OR IGNORE INTO energy(dev, day, wh) VALUES(?,?,?)",
                                    [(k[0], k[1], v) for k, v in days.items() if k[1] != core.today()])
                core.DB.executemany("INSERT OR IGNORE INTO energy_h(dev, hour, wh) VALUES(?,?,?)",
                                    [(k[0], k[1], v) for k, v in hours.items()
                                     if not k[1].startswith(core.today())])
                core.DB.commit()
            self.seed_more(start, end)
            set_setting("demo_seeded", True)
            core.alert("cloud", "info", "Demo-Modus: 8 simulierte Geräte und eine Woche Verlauf angelegt. "
                       "Echte Geräte können zusätzlich verbunden werden.", push=False)
        except Exception as e:
            print("Demo-Verlauf:", e, flush=True)

    def seed_more(self, start, end):
        """Verlauf (history.py): Temperatur/Feuchte des Fuehlers, Rollo-Positionen und Schaltzustaende."""
        try:
            import history
            for d in self.devs:
                if d.kind == "ht":
                    temp, rh = [], []
                    for ts in range(start, end, 60):
                        h = datetime.fromtimestamp(ts, core.TZ)
                        h = h.hour + h.minute / 60.0
                        t = round(9 + 6 * math.sin((h - 9) / 24 * 2 * math.pi) + random.uniform(-0.2, 0.2), 1)
                        temp.append((ts, t))
                        rh.append((ts, round(max(30, min(98, 75 - 2 * (t - 9) + random.uniform(-1, 1))), 1)))
                    history.seed(d.id, "temperature:0", temp)
                    history.seed(d.id, "humidity:0", rh)
                elif d.kind == "cover":
                    pos, chg = [], []
                    for ts in range(start, end, 60):
                        h = datetime.fromtimestamp(ts, core.TZ).hour
                        pos.append((ts, 100.0 if 7 <= h < 21 else 0.0))
                    history.seed(d.id, "position", pos)
                elif d.kind in ("lamp", "dimmer"):
                    chg, last = [], None
                    for ts in range(start, end, 300):
                        h = datetime.fromtimestamp(ts, core.TZ).hour
                        on = (h >= 18 or h < 1 or 6 <= h < 7) if d.kind == "lamp" else (19 <= h < 23)
                        if on != last:
                            chg.append((ts, 1 if on else 0))
                            last = on
                    history.seed_states(d.id, "on", chg)
        except Exception as e:
            print("Demo-Verlauf (Kurven):", e, flush=True)


START = time.time()
DEMO = None


def enabled():
    return os.environ.get("DEMO", "").strip().lower() in ("1", "true", "yes", "ja", "on")


def start():
    global DEMO
    if enabled() and DEMO is None:
        DEMO = Demo()
        DEMO.start()
