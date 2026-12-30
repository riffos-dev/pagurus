# SPDX-License-Identifier: GPL-3.0-or-later
"""Raumtemperatur fuer die App RiffCloud: je Raum die Temperatur und die Regler, mit denen man sie einstellt.

Regler (id): zone:<Name> = Ebene der Raumregelung (gemeinsamer Wunsch), heater:<ID> = Raumheizer aus heizung.py,
dev:<Geraet> = Klimaanlage ohne Ebene oder Heizkoerperregler (thermostat:0).
In welchen Raeumen ein Regler erscheint: Vorgabe nach dem Raum seiner Fuehler, sonst nach dem Raum des Geraets;
aenderbar in der App (Einstellung raumtemp: {"rooms": {id: [Raum, ...]}}).
"""
import heizung
import panel
import roomctl
from core import set_setting, setting


def _cfg():
    c = setting("raumtemp", {}) or {}
    return c if isinstance(c.get("rooms"), dict) else {"rooms": {}}


def _src_dev(s):
    return str(s).removeprefix("dev:").split("|")[0]


def _uniq(xs):
    return [x for x in dict.fromkeys(xs) if x]


def _heater_rooms(r, by, by_ip):
    """Raum eines Heizers: zuerst der des Fuehlers (dort soll es warm werden), sonst der des Geraets."""
    rooms = _uniq((by.get(_src_dev(s)) or {}).get("room") for s in r.get("srcs") or [])
    if rooms:
        return rooms
    d = by.get(str(r.get("dev") or "").split("~")[0])
    return _uniq([d.get("room")] if d else [by_ip.get(heizung.ip_of(r))])


def _items(devices):
    by = {d["id"]: d for d in devices}
    by_ip = {}
    for d in devices:
        if d.get("ip") and d.get("room"):
            by_ip.setdefault(d["ip"], d["room"])
    out, zoned = [], set()
    for z, raw in zip(panel._zones(devices), roomctl.zones()):
        zoned.update(raw["members"])
        rooms = _uniq((by.get(_src_dev(s["src"])) or {}).get("room") for s in raw["sensors"]) or \
            _uniq((by.get(m) or {}).get("room") for m in raw["members"])
        mem = [{k: m.get(k) for k in ("id", "name", "on", "online", "mode")} for m in z["members"]]
        run = [m for m in mem if m["on"]]
        txt = f"{len(run)} von {len(mem)} Geräten an" if len(mem) > 1 else ("an" if run else "aus")
        out.append({**{k: z[k] for k in ("id", "name", "target", "room_C", "sched", "min", "max", "step")},
                    "k": "zone", "online": any(m["online"] for m in mem), "on": None, "members": mem, "txt": txt,
                    "def": rooms})
    heaters = [r for r in heizung.cfg()["rooms"] if r["on"]]
    for r, v in zip(heaters, heizung.app_view(heaters)):
        out.append({**v, "k": "heater", "def": _heater_rooms(r, by, by_ip)})
    for d in devices:
        s, c = d.get("status") or {}, d.get("comp") or ""
        base = {"id": "dev:" + d["id"], "name": d.get("name") or d["id"], "online": bool(d.get("online")),
                "def": _uniq([d.get("room")])}
        if c == "thermostat:0":
            on = bool(s.get("output"))
            txt = "Fenster offen" if s.get("window_open") else "Boost" if s.get("boost") else "Komfort" if on else "abgesenkt"
            out.append({**base, "k": "thermo", "on": None, "target": s.get("target_C"), "room_C": s.get("current_C"),
                        "txt": txt, "min": 8, "max": 28, "step": 0.5})
        elif c.startswith("climate:") and d["id"] not in zoned:
            t, rc = panel._tile(d), roomctl.active(d["id"])
            out.append({**base, "k": "climate", "on": t["on"], "target": t["target"], "room_C": t["room_C"],
                        "txt": t["paused"] and "Fenster offen" or ("an" if t["on"] else "aus"),
                        "min": roomctl.WISH_MIN if rc else t["min"], "max": roomctl.WISH_MAX if rc else t["max"],
                        "step": 0.5 if rc else t["step"]})
    own = _cfg()["rooms"]
    for i in out:
        i["rooms"] = own.get(i["id"], i.pop("def", []))
        i.pop("def", None)
        if not i["online"] and not i.get("wait"):
            i["txt"] = "nicht erreichbar"
    return out


def view(devices):
    rooms = {}
    for d in devices:
        if d.get("room") and not d.get("meter_hidden"):
            rooms.setdefault(d["room"], []).extend(panel._temps(d))
    items = _items(devices)
    out = []
    for name, ts in rooms.items():
        ts = [x for x in ts if x["on"]]
        m = next((x for x in ts if x["src"] == "sensor"), None)
        if not m:                                 # eigener Fuehler des Heizers vor Zusatzfuehlern anderer Geraete
            h = next((i for i in items if i["k"] == "heater" and name in i["rooms"] and i.get("room_C") is not None), None)
            m = {"t": h["room_C"], "rh": None} if h else next(iter(ts), None)
        out.append({"name": name, "t": m["t"] if m else None, "rh": m["rh"] if m else None})
    return {"rooms": out, "items": items}


def save_rooms(iid, rooms, known):
    """Regler Raeumen zuordnen; None = wieder Vorgabe."""
    c = _cfg()
    if rooms is None:
        c["rooms"].pop(iid, None)
    elif isinstance(rooms, list):
        c["rooms"][iid] = [x for x in _uniq(str(r) for r in rooms) if x in known]
    else:
        raise ValueError("Räume ungültig")
    set_setting("raumtemp", c)
