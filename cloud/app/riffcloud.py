# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""RiffCloud (Plugin, RIFFCLOUD=1): Zugang der Haupt-App RiffCloud (Handy und Google TV) mit PIN.

Eine PIN allein oeffnet nichts. Ein Geraet wird einmal gekoppelt – mit Benutzer und Passwort der Cloud oder mit einem
Einmal-Code (8 Ziffern, 10 min gueltig, von einem Administrator unter Einstellungen → RiffCloud erzeugt) – und bekommt
dabei einen eigenen Geraeteschluessel. Entsperren = Geraeteschluessel + PIN; die Cloud prueft beides und gibt eine
Sitzung mit Ablaufzeit aus (SESSION_H). Schluessel und PIN liegen in der Cloud nur als Hash.

Fehlversuche zaehlt die Cloud je Geraet: nach 5 falschen PINs 5 min Pause, nach 10 30 min, nach 15 ist das Geraet
gesperrt, bis ein Administrator es freigibt oder neu koppelt. Kopplungsversuche sind ebenfalls begrenzt.

Hintergrund-Sitzung (scope 'bg'): Push, Widget und Schnellkacheln am Handy laufen, ohne dass die App offen ist. Dafuer gibt
es eine zweite Sitzung, die nur BG_RULES darf: Meldungen, Geraeteliste, Schalten, Szenen – aber kein Schloss, keinen
Tueroeffner, keine Einstellungen.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from core import alert, q, qid

ENABLED = os.environ.get("RIFFCLOUD", "0").strip().lower() not in ("0", "false", "no", "nein", "off", "aus", "")
router = APIRouter()

SESSION_H = 12                                   # Sitzung nach dem Entsperren (die App sperrt frueher von selbst)
CODE_S = 600
CODE_TRIES = 10                                  # falsche Codes, bis der Code verfaellt
PAUSE = {5: 300, 10: 1800}                       # Fehlversuche -> Pause in s
BLOCK_AT = 15
OPEN_PATHS = ("/api/riffcloud/pair", "/api/riffcloud/unlock", "/api/riffcloud/pin")   # pruefen selbst (Schluessel, PIN)

_lock = threading.Lock()                         # Zaehlen und Pruefen nacheinander (keine parallelen Rateversuche)
_code = {"code": "", "user": "", "until": 0.0, "fails": 0}
_pair_fail = []                                  # Zeitpunkte falscher Kopplungen mit Passwort

BG_RULES = (("GET", re.compile(r"^/api/(alerts/wait|alerts/\d+/img|devices|scenes)$")),
            ("POST", re.compile(r"^/api/devices/([^/]+)/switch$")),
            ("POST", re.compile(r"^/api/scenes/(\d+)/run$")))
DOOR_MODES = ("unlatch", "unlock", "lockngo", "lockngo_unlatch")


def init_db():
    import core
    q("""CREATE TABLE IF NOT EXISTS rc_devices(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, kind TEXT, user TEXT,
         key TEXT, pin TEXT, fails INTEGER DEFAULT 0, until REAL DEFAULT 0, blocked INTEGER DEFAULT 0,
         created REAL, seen REAL, ver TEXT)""")
    core._add_col("sessions", "exp", "REAL")               # Ablaufzeit (leer = wie bisher 365 Tage ohne Nutzung)
    core._add_col("sessions", "rc", "INTEGER")             # gehoert zu diesem RiffCloud-Geraet
    core._add_col("sessions", "scope", "TEXT")             # 'bg' = Hintergrund (BG_RULES)


# ======================= Sitzungen (auch fuer die Middleware in pagurus_cloud) =======================
def session_ok(s):
    """Sitzung noch gueltig? RiffCloud-Sitzungen laufen ab und gelten nur, solange das Plugin an ist."""
    if s["rc"] is None:
        return True
    return ENABLED and (s["exp"] is None or s["exp"] > time.time())


def bg_ok(method, path):
    """Darf die Hintergrund-Sitzung das? Nichts, was eine Tuer oeffnet."""
    for m, rx in BG_RULES:
        hit = rx.match(path)
        if method != m or not hit:
            continue
        if path.startswith("/api/devices/"):
            r = q("SELECT comp, push FROM devices WHERE id=?", (hit.group(1),), one=True)
            return bool(r) and not (r["comp"] or "").startswith("lock:") and not float(r["push"] or 0)
        if path.startswith("/api/scenes/"):
            r = q("SELECT actions FROM scenes WHERE id=?", (int(hit.group(1)),), one=True)
            return bool(r) and not _opens_door(json.loads(r["actions"] or "[]"))
        return True
    return False


def _opens_door(actions):
    for a in actions:
        if str(a.get("mode") or "").split(":")[0] in DOOR_MODES:
            return True
        kind, _, dev = str(a.get("target") or "").partition(":")
        if kind == "dev":
            r = q("SELECT comp, push FROM devices WHERE id=?", (dev,), one=True)
            if r and ((r["comp"] or "").startswith("lock:") or float(r["push"] or 0)):
                return True
    return False


def cleanup():
    q("DELETE FROM sessions WHERE exp IS NOT NULL AND exp<?", (time.time(),))


# ======================= Hilfen =======================
def _hash(v, salt=None):
    salt = salt or secrets.token_hex(8)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', v.encode(), salt.encode(), 120_000).hex()}"


def _same(v, stored):
    salt = (stored or "").partition("$")[0]
    return bool(salt) and hmac.compare_digest(_hash(v, salt), stored)


def _pin(v):
    v = str(v or "").strip()
    if not re.fullmatch(r"[0-9]{4,8}", v):
        raise HTTPException(400, "Die PIN hat 4 bis 8 Ziffern")
    return v


def _on():
    if not ENABLED:
        raise HTTPException(404, "Plugin RiffCloud ist nicht installiert (Einstellungen → Plugins)")


def _admin(request):
    _on()
    if request.state.user["role"] != "admin":
        raise HTTPException(403, "Keine Berechtigung")


def _by_key(key):
    did, _, sec = str(key or "").partition(".")
    r = q("SELECT * FROM rc_devices WHERE id=?", (int(did),), one=True) if re.fullmatch(r"[0-9]{1,9}", did) else None
    if not r or not hmac.compare_digest(hashlib.sha256(sec.encode()).hexdigest(), r["key"] or ""):
        raise HTTPException(410, "Dieses Gerät ist nicht (mehr) gekoppelt")
    return r


def _session(r, scope=None):
    tok = secrets.token_urlsafe(24)
    now = time.time()
    if scope:
        q("DELETE FROM sessions WHERE rc=? AND scope=?", (r["id"], scope))
    q("INSERT INTO sessions(token, name, created, seen, exp, rc, scope) VALUES(?,?,?,?,?,?,?)",
      (tok, r["user"], now, now, None if scope else now + SESSION_H * 3600, r["id"], scope))
    return tok


def _wait_txt(s):
    return f"{int(s // 60) + 1} min" if s >= 60 else f"{int(s) + 1} s"


def _user_ok(name):
    import pagurus_cloud as pc
    return not pc.users_exist() or bool(q("SELECT 1 FROM users WHERE name=?", (name,), one=True))


def _check_pin(r, pin):
    """PIN pruefen und Fehlversuche zaehlen. Der Versuch zaehlt schon vor dem Pruefen."""
    with _lock:
        r = q("SELECT * FROM rc_devices WHERE id=?", (r["id"],), one=True)
        if not r:
            raise HTTPException(410, "Dieses Gerät ist nicht (mehr) gekoppelt")
        if r["blocked"]:
            raise HTTPException(423, "Gerät gesperrt – in der Cloud unter Einstellungen → RiffCloud freigeben")
        now = time.time()
        if (r["until"] or 0) > now:
            raise HTTPException(429, f"Zu viele Fehlversuche – wieder in {_wait_txt(r['until'] - now)}")
        n = (r["fails"] or 0) + 1
        if _same(str(pin or ""), r["pin"]):
            q("UPDATE rc_devices SET fails=0, until=0, seen=? WHERE id=?", (now, r["id"]))
            return
        block = n >= BLOCK_AT
        q("UPDATE rc_devices SET fails=?, until=?, blocked=? WHERE id=?",
          (n, now + PAUSE.get(n, 0) if n in PAUSE else 0, 1 if block else 0, r["id"]))
        if block:
            q("DELETE FROM sessions WHERE rc=?", (r["id"],))
    if n in PAUSE or block:
        alert("cloud", "info", f"RiffCloud: {n} falsche PINs an „{r['name']}“"
              + (" – Gerät gesperrt" if block else f" – {PAUSE[n] // 60} min Pause"))
    if block:
        raise HTTPException(423, "Gerät gesperrt – in der Cloud unter Einstellungen → RiffCloud freigeben")
    if n in PAUSE:
        raise HTTPException(429, f"Zu viele Fehlversuche – wieder in {PAUSE[n] // 60} min")
    left = next(x for x in (*PAUSE, BLOCK_AT) if x > n) - n
    raise HTTPException(401, f"PIN falsch – noch {left} Versuch{'e' if left > 1 else ''}")


# ======================= App =======================
def _pair_user(d):
    """Wer koppelt? Einmal-Code oder Benutzer und Passwort. Liefert den Cloud-Benutzer."""
    import pagurus_cloud as pc
    now = time.time()
    code = re.sub(r"\D", "", str(d.get("code") or ""))
    with _lock:
        if code:
            if not _code["code"] or _code["until"] < now:
                raise HTTPException(401, "Kein gültiger Code – in der Cloud unter Einstellungen → RiffCloud neu erzeugen")
            if not hmac.compare_digest(code, _code["code"]):
                _code["fails"] += 1
                if _code["fails"] >= CODE_TRIES:
                    _code["code"] = ""
                raise HTTPException(401, "Code falsch")
            _code["code"] = ""                                 # einmalig
            return _code["user"]
        if not pc.users_exist():
            return "admin"                                     # Cloud ohne Anmeldung
        _pair_fail[:] = [t for t in _pair_fail if t > now - 600]
        if len(_pair_fail) >= 10:
            raise HTTPException(429, "Zu viele Fehlversuche – später noch einmal oder mit Code koppeln")
        name = str(d.get("user") or "admin").strip()
        r = q("SELECT pw FROM users WHERE name=?", (name,), one=True)
        if not r or not pc.pw_ok(str(d.get("password") or ""), r["pw"]):
            _pair_fail.append(now)
            raise HTTPException(401, "Name oder Passwort falsch")
        return name


@router.post("/api/riffcloud/pair")
def pair(d: dict):
    _on()
    pin = _pin(d.get("pin"))                                   # vor dem Code pruefen: der gilt nur einmal
    name = str(d.get("name") or "").strip()[:40] or "Gerät"
    kind = "tv" if d.get("kind") == "tv" else "phone"
    user = _pair_user(d)
    if not _user_ok(user):
        raise HTTPException(401, "Den Benutzer gibt es nicht mehr")
    sec, now = secrets.token_urlsafe(32), time.time()
    did = qid("INSERT INTO rc_devices(name, kind, user, key, pin, created, seen, ver) VALUES(?,?,?,?,?,?,?,?)",
              (name, kind, user, hashlib.sha256(sec.encode()).hexdigest(), _hash(pin), now, now, str(d.get("ver") or "")[:20]))
    r = q("SELECT * FROM rc_devices WHERE id=?", (did,), one=True)
    alert("cloud", "info", f"RiffCloud: „{name}“ gekoppelt (Benutzer {user})")
    return {"key": f"{did}.{sec}", "token": _session(r), "bg": _session(r, "bg") if kind == "phone" else "", "user": user}


@router.post("/api/riffcloud/unlock")
def unlock(d: dict):
    _on()
    r = _by_key(d.get("key"))
    if not _user_ok(r["user"]):
        raise HTTPException(410, "Den Benutzer dieses Geräts gibt es nicht mehr")
    _check_pin(r, d.get("pin"))
    if d.get("ver"):
        q("UPDATE rc_devices SET ver=? WHERE id=?", (str(d["ver"])[:20], r["id"]))
    out = {"token": _session(r), "name": r["name"]}
    if r["kind"] == "phone" and not q("SELECT 1 FROM sessions WHERE rc=? AND scope='bg' AND token=?",
                                      (r["id"], str(d.get("bg") or "")), one=True):
        out["bg"] = _session(r, "bg")                          # z. B. nach einer Passwortaenderung
    return out


@router.post("/api/riffcloud/lock")
def lock(request: Request):
    """Sitzung beenden (App sperrt)."""
    _on()
    a = request.headers.get("authorization", "")
    tok = a[7:].strip() if a.lower().startswith("bearer ") else request.cookies.get("hc", "")
    q("DELETE FROM sessions WHERE token=? AND rc IS NOT NULL AND scope IS NULL", (tok,))
    return {"ok": True}


@router.post("/api/riffcloud/pin")
def pin_change(d: dict):
    """Neue PIN: Geraeteschluessel und alte PIN (zaehlt bei den Fehlversuchen mit)."""
    _on()
    r, new = _by_key(d.get("key")), _pin(d.get("new"))
    _check_pin(r, d.get("pin"))
    q("UPDATE rc_devices SET pin=? WHERE id=?", (_hash(new), r["id"]))
    return {"ok": True}


# ======================= Verwaltung (Einstellungen → RiffCloud) =======================
def view():
    now = time.time()
    live = {r["rc"] for r in q("SELECT rc FROM sessions WHERE rc IS NOT NULL AND scope IS NULL AND exp>?", (now,))}
    return {"devices": [{**{k: r[k] for k in ("id", "name", "kind", "user", "created", "seen", "ver", "fails")},
                         "blocked": bool(r["blocked"]), "wait": max(0, int((r["until"] or 0) - now)),
                         "open": r["id"] in live}
                        for r in q("SELECT * FROM rc_devices ORDER BY name COLLATE NOCASE")],
            "code": _code["code"] if _code["until"] > now else "",
            "code_user": _code["user"], "code_left": max(0, int(_code["until"] - now))}


@router.get("/api/riffcloud")
def api_view(request: Request):
    _admin(request)
    return view()


@router.post("/api/riffcloud/code")
def api_code(d: dict, request: Request):
    _admin(request)
    user = str(d.get("user") or request.state.user["name"])
    if not _user_ok(user):
        raise HTTPException(400, "Benutzer unbekannt")
    with _lock:
        _code.update(code="".join(secrets.choice("0123456789") for _ in range(8)), user=user,
                     until=time.time() + CODE_S, fails=0)
    return view()


@router.post("/api/riffcloud/devices/{did}")
def api_dev(did: int, d: dict, request: Request):
    """Umbenennen, sperren/freigeben, neue PIN setzen, anderem Benutzer (= anderen Rechten) zuordnen."""
    _admin(request)
    if not q("SELECT 1 FROM rc_devices WHERE id=?", (did,), one=True):
        raise HTTPException(404, "Gerät unbekannt")
    pin = _pin(d["pin"]) if d.get("pin") else None
    user = str(d.get("user") or "")
    if user:
        if not _user_ok(user):
            raise HTTPException(400, "Benutzer unbekannt")
        q("UPDATE rc_devices SET user=? WHERE id=?", (user, did))
        q("UPDATE sessions SET name=? WHERE rc=?", (user, did))        # gilt sofort, auch fuer offene Sitzungen
    if str(d.get("name") or "").strip():
        q("UPDATE rc_devices SET name=? WHERE id=?", (str(d["name"]).strip()[:40], did))
    if pin:
        q("UPDATE rc_devices SET pin=?, fails=0, until=0 WHERE id=?", (_hash(pin), did))
    if "blocked" in d:
        q("UPDATE rc_devices SET blocked=?, fails=0, until=0 WHERE id=?", (1 if d["blocked"] else 0, did))
        if d["blocked"]:
            q("DELETE FROM sessions WHERE rc=?", (did,))
    return view()


@router.delete("/api/riffcloud/devices/{did}")
def api_del(did: int, request: Request):
    _admin(request)
    q("DELETE FROM sessions WHERE rc=?", (did,))
    q("DELETE FROM rc_devices WHERE id=?", (did,))
    return view()
