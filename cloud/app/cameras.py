# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Kameras (Reolink, HTTP-API, oder beliebige Kamera per Standbild-URL, MJPEG oder RTSP) und Klingel.

Andere Kameras (kind "url"): ESP32-CAM (http://IP/capture), MJPEG-Stream (http://IP:81/stream), RTSP
(rtsp://benutzer:passwort@IP:554/…, braucht OpenCV). Benutzer/Passwort fuer HTTP per Basic oder Digest.
Keine eigene Bewegungserkennung – dafuer gibt es vision.py (Gesichter, QR-Codes, Kennzeichen).

Kameras: Die Cloud meldet sich mit Benutzer/Passwort aus den Einstellungen an (Token), fragt im Sekundentakt
GetMdState/GetAiState (Bewegung, Person, Fahrzeug, Tier) und holt Standbilder (cmd=Snap). Zugangsdaten bleiben in der
Cloud; TV-App und Browser holen Bilder ueber /api/cameras/<id>/snap.jpg bzw. live.mjpg, auch aus anderen Subnetzen.
Jede Kamera ist ein Geraet cam-<name> mit Komponente camera:0 (Raum, online/offline, Regeln).

Ereignisse fuer Regeln (Ausloeser "Ereignis", Geraet = Kamera): motion, no_motion, person, vehicle, animal.

Klingel: Eingang eines Shelly Gen2+ (z. B. i4, input:0, Taster-Modus) oder URL-Aufruf /hook/ring/<token>.
Beim Klingeln: Meldung + Push (mit Bild der ersten Kamera), Ereignis kind=ring mit den zugeordneten Kameras fuer die
TV-App (/api/cameras/events/wait).
"""
import asyncio
import io
import json
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

import core
from core import alert, dev_name, q, set_setting, setting

router = APIRouter()
COMP = "camera:0"
POLL_S = 1.0
AI_KINDS = {"people": "person", "vehicle": "vehicle", "dog_cat": "animal"}
AI_TEXT = {"motion": "Bewegung", "person": "Person", "vehicle": "Fahrzeug", "animal": "Tier"}
RING_EVENTS = ("single_push", "long_push", "double_push", "btn_down", "toggle_on")

_SSL = ssl.create_default_context()        # Reolink nutzt selbstsignierte Zertifikate
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE

_lock = threading.Lock()
_sess = {}            # cam id -> {"token", "exp", "base"}
_state = {}           # cam id -> {"motion", "kinds", "motion_ts", "ring_ts", "err", "model", "last_push"}
_snap = {}            # (cam id, w) -> (ts, jpeg)
_events = []          # [{seq, ts, kind, cam, cams, name, what}]
_seq = 0
_ring_last = {}       # doorbell id -> ts


def need(request, role):
    u = request.state.user
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(u["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


# ======================= Konfiguration =======================
def cams():
    return setting("cameras", []) or []


def cam(cid):
    for c in cams():
        if c["id"] == cid:
            return c
    return None


def bells():
    return setting("doorbells", []) or []


def slug(s):
    s = s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "kamera"


def public(c):
    st = _state.get(c["id"], {})
    r = q("SELECT online, room, name FROM devices WHERE id=?", (c["id"],), one=True)
    return {"id": c["id"], "name": (r["name"] if r and r["name"] else c["name"]), "room": r["room"] if r else "",
            "model": st.get("model") or c.get("model") or "", "host": c["host"],
            "online": bool(r and r["online"]), "motion": bool(st.get("motion")), "kinds": st.get("kinds", []),
            "motion_ts": st.get("motion_ts"), "ring_ts": st.get("ring_ts"), "err": st.get("err", ""),
            "snap": f"/api/cameras/{c['id']}/snap.jpg", "live": f"/api/cameras/{c['id']}/live.mjpg"}


def admin_view(c):
    v = {k: c.get(k) for k in ("id", "name", "host", "port", "proto", "user", "channel", "push_motion",
                                "push_kinds", "cooldown_s")}
    v["kind"] = kind(c)
    v["url"] = _url_safe(c.get("url") or "")
    v["pass_set"] = bool(c.get("password"))
    return v


def kind(c):
    return "url" if c.get("kind") == "url" else "reolink"


def _url_safe(u):
    """URL ohne Passwort (fuer Anzeige)."""
    try:
        p = urllib.parse.urlsplit(u)
        if p.password:
            net = f"{p.username}:***@{p.hostname}" + (f":{p.port}" if p.port else "")
            return urllib.parse.urlunsplit((p.scheme, net, p.path, p.query, p.fragment))
    except ValueError:
        pass
    return u


# ======================= Andere Kameras (URL) =======================
def _http_open(c, url, timeout=8):
    p = urllib.parse.urlsplit(url)
    user, pw = c.get("user") or "", c.get("password") or ""
    if p.username:                                  # Zugangsdaten in der URL haben Vorrang
        user, pw = urllib.parse.unquote(p.username), urllib.parse.unquote(p.password or "")
        net = p.hostname + (f":{p.port}" if p.port else "")
        url = urllib.parse.urlunsplit((p.scheme, net, p.path, p.query, p.fragment))
    handlers = [urllib.request.HTTPSHandler(context=_SSL)]
    if user:
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, url, user, pw)
        handlers += [urllib.request.HTTPDigestAuthHandler(mgr), urllib.request.HTTPBasicAuthHandler(mgr)]
    return urllib.request.build_opener(*handlers).open(url, timeout=timeout)


def _first_jpeg(resp, limit=8 << 20):
    """Erstes vollstaendiges JPEG aus einem MJPEG-Stream (multipart/x-mixed-replace)."""
    buf = b""
    while len(buf) < limit:
        chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(16384)
        if not chunk:
            break
        buf += chunk
        a = buf.find(b"\xff\xd8")
        if a >= 0:
            e = buf.find(b"\xff\xd9", a + 2)
            if e >= 0:
                return buf[a:e + 2]
    raise RuntimeError("kein Bild im Stream")


class _Rtsp:
    """Liest einen RTSP-Stream dauerhaft (OpenCV/FFmpeg) und haelt das neueste Bild bereit.
    Beendet sich, wenn 60 s lang niemand ein Bild wollte."""
    def __init__(self, url):
        self.url, self.jpeg, self.ts, self.err, self.want = url, None, 0, "", time.time()
        self.cond = threading.Condition()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            import cv2
        except ImportError:
            self.err = "RTSP braucht OpenCV (opencv-python-headless)"
            return
        cap = None
        try:
            while time.time() - self.want < 60:
                if cap is None:
                    cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
                    if not cap.isOpened():
                        self.err = "RTSP-Stream nicht erreichbar"
                        cap = None
                        time.sleep(5)
                        continue
                ok, frame = cap.read()
                if not ok:
                    self.err = "RTSP-Stream abgebrochen"
                    cap.release()
                    cap = None
                    time.sleep(2)
                    continue
                if time.time() - self.ts >= 0.25:     # hoechstens 4 Bilder/s kodieren, Rest nur lesen
                    ok, enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                    if ok:
                        with self.cond:
                            self.jpeg, self.ts, self.err = enc.tobytes(), time.time(), ""
                            self.cond.notify_all()
        finally:
            if cap is not None:
                cap.release()

    def get(self, timeout=10):
        self.want = time.time()
        fresh = lambda: self.jpeg and time.time() - self.ts <= 5  # noqa: E731
        with self.cond:
            if not fresh():
                self.cond.wait_for(fresh, timeout)
            if not fresh():
                raise RuntimeError(self.err or "kein Bild vom RTSP-Stream")
            return self.jpeg

    def alive(self):
        return time.time() - self.want < 55


_rtsp = {}


def _url_snapshot(c):
    url = c.get("url") or ""
    if url.lower().startswith("rtsp"):
        r = _rtsp.get(c["id"])
        if not r or r.url != url or not r.alive():
            r = _rtsp[c["id"]] = _Rtsp(url)
        return r.get()
    with _http_open(c, url) as resp:
        ct = (resp.headers.get("Content-Type") or "").lower()
        data = _first_jpeg(resp) if "multipart" in ct else resp.read(16 << 20)
    if data[:2] != b"\xff\xd8":
        try:                                        # PNG o. a. -> JPEG
            from PIL import Image
            out = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(out, "JPEG", quality=85)
            return out.getvalue()
        except Exception:
            raise RuntimeError("Kamera liefert kein Bild")
    return data


# ======================= Reolink-API =======================
def _base(c, proto=None):
    proto = proto or c.get("proto") or "http"
    port = int(c.get("port") or (443 if proto == "https" else 80))
    dflt = 443 if proto == "https" else 80
    return f"{proto}://{c['host']}" + ("" if port == dflt else f":{port}")


def _open(url, data=None, timeout=5):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    return urllib.request.urlopen(req, timeout=timeout, context=_SSL if url.startswith("https") else None)


def _login(c):
    protos = [c.get("proto")] if c.get("proto") in ("http", "https") else ["http", "https"]
    err = None
    for p in protos:
        base = _base(c, p)
        body = json.dumps([{"cmd": "Login", "action": 0, "param": {"User": {
            "Version": "0", "userName": c.get("user") or "admin", "password": c.get("password") or ""}}}]).encode()
        try:
            r = json.loads(_open(base + "/cgi-bin/api.cgi?cmd=Login", body).read())[0]
        except Exception as e:
            err = e
            continue
        if r.get("code") != 0:
            det = (r.get("error") or {}).get("detail") or "Anmeldung abgelehnt"
            raise RuntimeError(f"Anmeldung: {det}")
        tok = r["value"]["Token"]
        s = {"token": tok["name"], "exp": time.time() + int(tok.get("leaseTime", 3600)) - 60, "base": base}
        _sess[c["id"]] = s
        return s
    raise RuntimeError(f"nicht erreichbar ({err})")


def _session(c):
    s = _sess.get(c["id"])
    if not s or s["exp"] < time.time():
        s = _login(c)
    return s


def api(c, cmds, retry=True):
    """Mehrere Befehle in einer Anfrage: cmds = [(cmd, param), ...] -> Liste der Antworten."""
    s = _session(c)
    body = json.dumps([{"cmd": k, "action": 0, "param": p} for k, p in cmds]).encode()
    res = json.loads(_open(f"{s['base']}/cgi-bin/api.cgi?cmd={cmds[0][0]}&token={s['token']}", body).read())
    if retry and any(r.get("code") != 0 and (r.get("error") or {}).get("rspCode") in (-6, -5) for r in res):
        _sess.pop(c["id"], None)                   # Token abgelaufen/ungueltig
        return api(c, cmds, retry=False)
    return res


def snapshot(c, retry=True):
    if kind(c) == "url":
        return _url_snapshot(c)
    s = _session(c)
    url = (f"{s['base']}/cgi-bin/api.cgi?cmd=Snap&channel={int(c.get('channel') or 0)}"
           f"&rs={secrets.token_hex(4)}&token={s['token']}")
    data = _open(url, timeout=8).read()
    if data[:2] != b"\xff\xd8":                    # JSON-Fehler statt JPEG
        if retry:
            _sess.pop(c["id"], None)
            return snapshot(c, retry=False)
        raise RuntimeError("Kamera liefert kein Bild")
    return data


def _scale(jpeg, w):
    if not w:
        return jpeg
    try:
        from PIL import Image
    except ImportError:
        return jpeg
    im = Image.open(io.BytesIO(jpeg))
    if im.width <= w:
        return jpeg
    im = im.resize((w, round(im.height * w / im.width)), Image.BILINEAR)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()


def snap_cached(cid, w=0, max_age=0.8):
    w = max(0, min(int(w or 0), 4096))
    k = (cid, w)
    hit = _snap.get(k)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    c = cam(cid)
    if not c:
        raise KeyError(cid)
    full = _snap.get((cid, 0))
    if not full or time.time() - full[0] >= max_age:
        full = (time.time(), snapshot(c))
        _snap[(cid, 0)] = full
    if w:
        _snap[k] = (full[0], _scale(full[1], w))
    return _snap[k][1]


def device_info(c):
    r = api(c, [("GetDevInfo", {})])[0]
    if r.get("code") != 0:
        raise RuntimeError((r.get("error") or {}).get("detail") or "GetDevInfo fehlgeschlagen")
    return r["value"]["DevInfo"]


# ======================= Ereignisse =======================
def _event(kind, cam_id="", cams_=None, name="", what="", **extra):
    global _seq
    with _lock:
        _seq += 1
        e = {"seq": _seq, "ts": time.time(), "kind": kind, "cam": cam_id, "cams": cams_ or ([cam_id] if cam_id else []),
             "name": name, "what": what, **extra}
        _events.append(e)
        del _events[:-200]
    return e


def face_event(cid, name, known):
    """Gesicht erkannt (aus vision._report, mit dessen Sperrzeit): fuer Tuerspion und Ereignisliste."""
    _event("face", cid, name=dev_name(cid), what=(f"{name} erkannt" if known else "unbekanntes Gesicht"),
           person=name if known else "", known=bool(known))


def faces_now(ids):
    """Namen der gerade erkannten Personen auf diesen Kameras (fuer das Klingel-Ereignis)."""
    try:
        import vision
    except Exception:
        return []
    out = []
    for x in ids:
        for f in vision.current_faces(x):
            n = f["name"] if f["known"] else ""
            if n not in out:
                out.append(n)
    return out


def snap_fit(cid, w, h, max_age=0.8):
    """Bild fuer Anzeigen: in w×h einpassen (Seitenverhaeltnis bleibt), zwischengespeichert."""
    w, h = max(16, min(int(w or 640), 1920)), max(16, min(int(h or 0), 1080))
    k = (cid, f"{w}x{h}")
    hit = _snap.get(k)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    full = snap_cached(cid, 0, max_age)
    ts = _snap[(cid, 0)][0]
    out = full
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(full))
        if im.width > w or im.height > h or im.mode != "RGB" or im.info.get("progressive") or im.info.get("progression"):
            im = im.convert("RGB")
            im.thumbnail((w, h), Image.BILINEAR)
            b = io.BytesIO()
            im.save(b, "JPEG", quality=80, progressive=False, subsampling=2)   # baseline 4:2:0 fuer den ESP32-Decoder
            out = b.getvalue()
    except Exception:
        pass
    _snap[k] = (ts, out)
    return out


def events_after(seq):
    with _lock:
        if seq > _seq:                            # Cloud neu gestartet: alles Neue liefern
            seq = 0
        return [e for e in _events if e["seq"] > seq], _seq


def push_photo(title, text, jpeg, prio=4):
    """Push mit Bild an alle Empfaenger ohne Eintrag in den Meldungen (aeltere Aufrufe; neu: core.alert(img=…))."""
    n = core.NOTIFY
    if n:
        c = n.cfg()
        if c["enabled"]:
            for r in c["recipients"]:
                if r["type"] != "app" and r.get("enabled", True) and n._ready(r, c):
                    n._put(r["id"], "camera", title, text, prio, jpeg if r.get("img", True) else None, False)
        return
    cfg = core.push_cfg()
    if not jpeg:
        core.notify(title, text, prio)
        return

    def go():
        errs = []
        if cfg.get("ntfy_url"):
            try:
                enc = lambda s: "=?UTF-8?B?" + __import__("base64").b64encode(s.encode()).decode() + "?="  # noqa: E731
                h = {"Title": enc(title), "Message": enc(text), "Priority": str(prio), "Filename": "kamera.jpg",
                     "Tags": "camera"}
                if cfg.get("ntfy_token"):
                    h["Authorization"] = "Bearer " + cfg["ntfy_token"]
                urllib.request.urlopen(urllib.request.Request(cfg["ntfy_url"].rstrip("/"), data=jpeg, headers=h,
                                                              method="PUT"), timeout=15).read()
            except Exception as e:
                errs.append(f"ntfy: {e}")
        if cfg.get("tg_token") and cfg.get("tg_chat"):
            try:
                b = "----pagurus" + secrets.token_hex(8)
                parts = []
                for k, v in (("chat_id", str(cfg["tg_chat"])), ("caption", f"{title}\n{text}")):
                    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
                parts.append(f'--{b}\r\nContent-Disposition: form-data; name="photo"; filename="kamera.jpg"\r\n'
                             f'Content-Type: image/jpeg\r\n\r\n'.encode() + jpeg + b"\r\n")
                parts.append(f"--{b}--\r\n".encode())
                req = urllib.request.Request(f"https://api.telegram.org/bot{cfg['tg_token']}/sendPhoto",
                                             data=b"".join(parts),
                                             headers={"Content-Type": f"multipart/form-data; boundary={b}"})
                urllib.request.urlopen(req, timeout=20).read()
            except Exception as e:
                errs.append(f"Telegram: {e}")
        if errs:
            print("Push (Bild):", "; ".join(errs), flush=True)
    threading.Thread(target=go, daemon=True).start()


def _push_ok(kind):
    if core.NOTIFY:                               # Auswahl je Empfaenger (notify.py)
        return True
    return kind in (setting("push_kinds", core.DEFAULT_PUSH) or [])


def _motion(c, active, kinds):
    import engine
    st = _state.setdefault(c["id"], {})
    was, old_kinds = st.get("motion", False), set(st.get("kinds", []))
    st["motion"], st["kinds"] = active, sorted(kinds)
    new_kinds = set(kinds) - old_kinds
    if active and not was:
        st["motion_ts"] = time.time()
        engine.on_event(c["id"], COMP, "motion")
    for k in sorted(new_kinds):
        engine.on_event(c["id"], COMP, k)
    if not active and was:
        engine.on_event(c["id"], COMP, "no_motion")
        return
    fresh = ({"motion"} if active and not was else set()) | new_kinds
    if not fresh:
        return
    what = next((k for k in ("person", "vehicle", "animal") if k in kinds), "motion")
    name = dev_name(c["id"])
    _event("motion", c["id"], name=name, what=what)
    want = set(c.get("push_kinds") or ["person", "vehicle"])
    if c.get("push_motion") and (fresh & want) and _push_ok("camera"):
        now = time.time()
        if now - st.get("last_push", 0) >= float(c.get("cooldown_s") or 120):
            st["last_push"] = now
            text = f"{name}: {AI_TEXT[what]} erkannt"
            try:
                img = snap_cached(c["id"], 1280, 0.3)
            except Exception:
                img = None
            alert(c["id"], "camera", text, title="Kamera", prio=4, img=img)


def _poll_url(c):
    """Andere Kamera: nur erreichbar ja/nein (Bild alle paar Sekunden, nutzt den Bild-Zwischenspeicher)."""
    import bus
    st = _state.setdefault(c["id"], {})
    try:
        snap_cached(c["id"], 0, 4.5)
        if st.get("err"):
            print(f"Kamera {c['id']}: wieder erreichbar", flush=True)
        st["err"] = ""
        st["model"] = c.get("model") or "IP-Kamera"
        bus.seen(c["id"])
        time.sleep(4)
    except Exception as e:
        if not st.get("err"):
            print(f"Kamera {c['id']}: {e}", flush=True)
        st["err"] = str(e)
        bus.seen(c["id"], online=False)
        time.sleep(10)


def _poll_one(c):
    import bus
    if kind(c) == "url":
        return _poll_url(c)
    st = _state.setdefault(c["id"], {})
    try:
        ch = int(c.get("channel") or 0)
        cmds = [("GetMdState", {"channel": ch})]
        if st.get("ai", True):
            cmds.append(("GetAiState", {"channel": ch}))
        res = api(c, cmds)
        md = res[0]
        if md.get("code") != 0:
            raise RuntimeError((md.get("error") or {}).get("detail") or "GetMdState fehlgeschlagen")
        active = bool(md["value"].get("state"))
        kinds = set()
        if len(res) > 1:
            ai = res[1]
            if ai.get("code") != 0:
                st["ai"] = False                    # Modell ohne KI-Erkennung
            else:
                for k, n in AI_KINDS.items():
                    v = ai["value"].get(k) or {}
                    if v.get("support") and v.get("alarm_state"):
                        kinds.add(n)
        if kinds:
            active = True
        if st.get("err"):
            print(f"Kamera {c['id']}: wieder erreichbar", flush=True)
        st["err"] = ""
        bus.seen(c["id"])
        _motion(c, active, kinds)
        if not st.get("model"):
            try:
                info = device_info(c)
                st["model"] = info.get("model", "")
                q("UPDATE devices SET model=?, ver=?, app='Reolink' WHERE id=?",
                  (info.get("model"), info.get("firmVer"), c["id"]))
            except Exception:
                st["model"] = c.get("model") or "Reolink"
    except Exception as e:
        if not st.get("err"):
            print(f"Kamera {c['id']}: {e}", flush=True)
        st["err"] = str(e)
        _sess.pop(c["id"], None)
        bus.seen(c["id"], online=False)
        if st.get("motion"):
            _motion(c, False, set())
        time.sleep(10)                             # nicht erreichbare Kamera nicht dauernd anfragen


def _cam_loop(cid):
    while True:
        c = cam(cid)
        if not c:
            _state.pop(cid, None)
            return
        t0 = time.time()
        _poll_one(c)
        time.sleep(max(0.2, POLL_S - (time.time() - t0)))


_threads = {}


def _ensure_threads():
    for c in cams():
        t = _threads.get(c["id"])
        if not t or not t.is_alive():
            _threads[c["id"]] = threading.Thread(target=_cam_loop, args=(c["id"],), daemon=True)
            _threads[c["id"]].start()


def _register(c):
    import bus
    bus.ensure(c["id"])
    app = "Reolink" if kind(c) == "reolink" else "Kamera"
    q("UPDATE devices SET comp=?, app=?, gen=0, ip=?, name=COALESCE(NULLIF(name,''), ?), "
      "model=COALESCE(model, ?) WHERE id=?",
      (COMP, app, c["host"], c["name"], "Reolink" if app == "Reolink" else "IP-Kamera", c["id"]))


# ======================= Klingel =======================
def ring(b, why=""):
    now = time.time()
    if now - _ring_last.get(b["id"], 0) < float(b.get("debounce_s") or 5):
        return False
    _ring_last[b["id"]] = now
    name = b.get("name") or "Klingel"
    if b.get("silent"):
        # Kamera-Knopf: zaehlt nur fuer Regeln mit „Nur wenn geklingelt“ (z. B. Gesicht + Knopf -> Tuer auf),
        # klingelt aber nirgends – kein Gong/Banner auf den Tablets, kein Fernseher, kein Push, kein Relais.
        print(f"Kamera-Knopf „{name}“ gedrückt (klingelt nicht)", flush=True)
        try:
            import engine
            engine.note_ring(b["id"], name)
        except Exception as e:
            print("Kamera-Knopf/Regeln:", e, flush=True)
        return True
    ids = [x for x in (b.get("cams") or []) if cam(x)]
    for x in ids:
        _state.setdefault(x, {})["ring_ts"] = now
    _event("ring", ids[0] if ids else "", ids, name=name, what=why, faces=faces_now(ids), bell=b.get("id") or "",
           panels=[int(x) for x in (b.get("panels") or [])])
    try:
        import engine
        engine.note_ring(b["id"], name)
    except Exception as e:
        print("Klingel/Regeln:", e, flush=True)
    if b.get("relay"):
        threading.Thread(target=_relay, args=(b,), daemon=True).start()
    text = f"Es klingelt – {name}" + (f" ({why})" if why else "")
    img = None
    if b.get("push", True) and ids:
        try:
            img = snap_cached(ids[0], 1280, 0.3)
        except Exception:
            pass
    alert(b.get("dev") or "cloud", "doorbell", text, push=bool(b.get("push", True)), title="Klingel", prio=5, img=img)
    return True


def _relay(b):
    """Relais beim Klingeln (Gong, Licht …): einschalten, nach relay_s Sekunden wieder aus (0 = anlassen)."""
    import engine
    t = "dev:" + b["relay"]
    errs = engine.do_switch(t, "on")
    if errs:
        alert("cloud", "doorbell", f"Klingel „{b.get('name')}“: " + "; ".join(errs), push=False)
        return
    secs = float(b.get("relay_s") or 0)
    if secs > 0:
        threading.Timer(secs, engine.do_switch, args=(t, "off")).start()


def on_input(dev, comp, ev):
    """Aus bus.on_event: Eingang eines Shelly (Rohgeraete-ID, Komponente input:N, Ereignis)."""
    if not comp.startswith("input:"):
        return
    for b in bells():
        if b.get("dev") == dev and b.get("comp", "input:0") == comp and ev in (b.get("events") or RING_EVENTS):
            threading.Thread(target=ring, args=(b, ""), daemon=True).start()


def ring_hook(token):
    for b in bells():
        if b.get("token") and secrets.compare_digest(b["token"], token):
            return ring(b, "")
    return None


# ======================= API =======================
@router.get("/api/cameras")
def cameras_list():
    return [public(c) for c in cams()]


@router.get("/api/cameras/config")
def cameras_config(request: Request):
    need(request, "admin")
    return {"cameras": [admin_view(c) for c in cams()], "doorbells": bells(), "ai": AI_TEXT,
            "ring_events": list(RING_EVENTS)}


def _num(v, d, lo, hi):
    try:
        return max(lo, min(hi, int(float(str(v).replace(",", ".")))))
    except (TypeError, ValueError):
        return d


def _clean_cam(d, old):
    if d.get("kind") == "url":
        return _clean_url_cam(d, old)
    host = str(d.get("host") or "").strip()
    host = re.sub(r"^https?://", "", host).strip("/")
    if not host or not re.fullmatch(r"[A-Za-z0-9.\-]+", host):
        raise HTTPException(400, "IP-Adresse bzw. Hostname der Kamera fehlt oder ist ungültig")
    name = str(d.get("name") or "").strip() or host
    c = dict(old or {})
    c.pop("kind", None)
    c.pop("url", None)
    c.update(name=name, host=host, port=_num(d.get("port"), 0, 0, 65535) or None,
             proto=d.get("proto") if d.get("proto") in ("http", "https") else "auto",
             user=str(d.get("user") or "admin").strip(), channel=_num(d.get("channel"), 0, 0, 15),
             push_motion=bool(d.get("push_motion")),
             push_kinds=[k for k in (d.get("push_kinds") or ["person", "vehicle"]) if k in AI_TEXT],
             cooldown_s=_num(d.get("cooldown_s"), 120, 10, 86400))
    if d.get("password") is not None:
        c["password"] = str(d["password"])
    return c


def _clean_url_cam(d, old):
    url = str(d.get("url") or "").strip()
    old_url = (old or {}).get("url") or ""
    if "***@" in url and old_url and _url_safe(old_url) == url:
        url = old_url                               # Passwort in der URL unveraendert
    try:
        p = urllib.parse.urlsplit(url)
        host = p.hostname or ""
    except ValueError:
        p, host = None, ""
    if not p or p.scheme.lower() not in ("http", "https", "rtsp", "rtsps") or not host:
        raise HTTPException(400, "Adresse der Kamera fehlt oder ist ungültig (http://…, https://… oder rtsp://…)")
    c = dict(old or {})
    c.update(kind="url", url=url, host=host, name=str(d.get("name") or "").strip() or host,
             user=str(d.get("user") or "").strip(), push_motion=False)
    if d.get("password") is not None:
        c["password"] = str(d["password"])
    return c


@router.post("/api/cameras")
async def camera_save(request: Request):
    need(request, "admin")
    d = await request.json()
    lst = cams()
    old = next((c for c in lst if c["id"] == d.get("id")), None)
    c = _clean_cam(d, old)
    if not old:
        base, n = "cam-" + slug(c["name"]), 2
        cid = base
        while any(x["id"] == cid for x in lst) or q("SELECT 1 FROM devices WHERE id=?", (cid,), one=True):
            cid, n = f"{base}-{n}", n + 1
        c["id"] = cid
        lst.append(c)
    else:
        lst = [c if x["id"] == c["id"] else x for x in lst]
    set_setting("cameras", lst)
    _sess.pop(c["id"], None)
    _rtsp.pop(c["id"], None)
    for k in [k for k in _snap if k[0] == c["id"]]:
        _snap.pop(k, None)
    _state.get(c["id"], {}).pop("model", None)
    _register(c)
    if old and old.get("name") != c["name"]:
        q("UPDATE devices SET name=? WHERE id=?", (c["name"], c["id"]))
    _ensure_threads()
    return admin_view(c)


@router.delete("/api/cameras/{cid}")
def camera_delete(cid: str, request: Request):
    need(request, "admin")
    set_setting("cameras", [c for c in cams() if c["id"] != cid])
    set_setting("doorbells", [{**b, "cams": [x for x in b.get("cams", []) if x != cid]} for b in bells()])
    q("DELETE FROM devices WHERE id=?", (cid,))
    _sess.pop(cid, None)
    _rtsp.pop(cid, None)
    for k in [k for k in _snap if k[0] == cid]:
        _snap.pop(k, None)
    return {"ok": True}


@router.post("/api/cameras/test")
async def camera_test(request: Request):
    """Zugang pruefen, ohne zu speichern (Passwort leer = gespeichertes der Kamera id)."""
    need(request, "admin")
    d = await request.json()
    old = cam(d.get("id")) if d.get("id") else None
    c = _clean_cam(d, old)
    c["id"] = "_test"
    _sess.pop("_test", None)
    if kind(c) == "url":
        _rtsp.pop("_test", None)
        try:
            img = await asyncio.to_thread(snapshot, c)
        except Exception as e:
            raise HTTPException(502, f"Kamera: {e}")
        finally:
            _rtsp.pop("_test", None)
        size = ""
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(img))
            size = f"{im.width}×{im.height}, "
        except Exception:
            pass
        return {"model": "IP-Kamera", "name": "", "firmware": f"Bild {size}{len(img) // 1024} KB", "serial": ""}
    try:
        info = await asyncio.to_thread(device_info, c)
        await asyncio.to_thread(snapshot, c)
    except Exception as e:
        raise HTTPException(502, f"Kamera: {e}")
    finally:
        _sess.pop("_test", None)
    return {"model": info.get("model"), "name": info.get("name"), "firmware": info.get("firmVer"),
            "serial": info.get("serial") or info.get("uid")}


@router.get("/api/cameras/events")
def cameras_events(limit: int = 50):
    with _lock:
        return {"events": _events[-max(1, min(limit, 200)):], "seq": _seq}


@router.get("/api/cameras/events/wait")
async def cameras_events_wait(after: int = 0, timeout: int = 25):
    """Long-Polling fuer TV-App und Browser: kommt zurueck, sobald es Ereignisse mit seq > after gibt."""
    end = time.time() + max(0, min(timeout, 55))
    while True:
        ev, seq = events_after(after)
        if ev or time.time() >= end:
            return {"seq": seq, "events": ev}
        await asyncio.sleep(0.3)


@router.get("/api/cameras/{cid}/snap.jpg")
async def camera_snap(cid: str, w: int = 0):
    if not cam(cid):
        raise HTTPException(404, "Unbekannte Kamera")
    try:
        img = await asyncio.to_thread(snap_cached, cid, w)
    except Exception as e:
        raise HTTPException(502, f"Kamera: {e}")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/cameras/{cid}/live.mjpg")
async def camera_live(cid: str, request: Request, w: int = 0, fps: float = 2.0):
    if not cam(cid):
        raise HTTPException(404, "Unbekannte Kamera")
    pause = 1.0 / max(0.2, min(fps, 5.0))
    b = "pagurusframe"

    async def gen():
        last = None
        t_end = time.time() + 3600                 # spaetestens nach 1 h neu verbinden
        while time.time() < t_end and not await request.is_disconnected():
            t0 = time.time()
            try:
                img = await asyncio.to_thread(snap_cached, cid, w, pause * 0.8)
            except Exception:
                await asyncio.sleep(2)
                continue
            if img is not last:
                last = img
                yield (f"--{b}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(img)}\r\n\r\n").encode() + img + b"\r\n"
            await asyncio.sleep(max(0.05, pause - (time.time() - t0)))

    return StreamingResponse(gen(), media_type=f"multipart/x-mixed-replace; boundary={b}",
                             headers={"Cache-Control": "no-store"})


def _clean_bell(d, old):
    b = dict(old or {})
    b.update(name=str(d.get("name") or "Klingel").strip(), dev=str(d.get("dev") or "").strip(),
             comp=d.get("comp") if re.fullmatch(r"input:\d{1,2}", str(d.get("comp") or "")) else "input:0",
             events=[e for e in (d.get("events") or ["single_push"]) if e in RING_EVENTS] or ["single_push"],
             cams=[x for x in (d.get("cams") or []) if cam(x)], push=bool(d.get("push", True)),
             debounce_s=_num(d.get("debounce_s"), 5, 1, 300), relay=str(d.get("relay") or "").strip(),
             relay_s=_num(d.get("relay_s"), 2, 0, 3600), silent=bool(d.get("silent")),
             panels=[int(x) for x in (d.get("panels") or []) if str(x).isdigit()])   # Stationen (Tafeln), leer = alle
    if not b.get("token"):
        b["token"] = secrets.token_urlsafe(12)
    return b


@router.post("/api/doorbells")
async def doorbell_save(request: Request):
    need(request, "admin")
    d = await request.json()
    lst = bells()
    old = next((b for b in lst if b["id"] == d.get("id")), None)
    b = _clean_bell(d, old)
    if not old:
        b["id"] = "bell-" + secrets.token_hex(3)
        lst.append(b)
    else:
        lst = [b if x["id"] == b["id"] else x for x in lst]
    set_setting("doorbells", lst)
    return b


@router.delete("/api/doorbells/{bid}")
def doorbell_delete(bid: str, request: Request):
    need(request, "admin")
    set_setting("doorbells", [b for b in bells() if b["id"] != bid])
    return {"ok": True}


@router.post("/api/doorbells/{bid}/test")
def doorbell_test(bid: str, request: Request):
    need(request, "user")
    b = next((x for x in bells() if x["id"] == bid), None)
    if not b:
        raise HTTPException(404, "Unbekannte Klingel")
    _ring_last.pop(bid, None)
    ring(b, "Test")
    return {"ok": True}


@router.api_route("/hook/ring/{token}", methods=["GET", "POST"])
def hook_ring(token: str):
    r = ring_hook(token)
    if r is None:
        raise HTTPException(404, "Unbekannt")
    return {"ok": True, "rang": r}


# ======================= Start =======================
def start():
    pk = setting("push_kinds")                   # neue Push-Art Klingel in bestehende Auswahl aufnehmen (einmalig)
    if pk is not None and "doorbell" not in pk and not setting("mig_push_doorbell"):
        set_setting("push_kinds", pk + ["doorbell", "camera"])
    set_setting("mig_push_doorbell", True)
    for c in cams():
        _register(c)
    _ensure_threads()
