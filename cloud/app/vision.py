# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Erkennung in Kamerabildern: Gesichter, QR-Codes und Kennzeichen – lokal in der Cloud, nur CPU.

Quelle ist jede Kamera aus cameras.py (Reolink oder beliebige Kamera per Standbild-URL/MJPEG/RTSP, z. B. ESP32-CAM).
- Gesichter: OpenCV YuNet (Erkennen) + SFace (Merkmale, 128 Werte). Personen lernt man mit ein paar Fotos ein
  (Hochladen, Bild der Kamera oder ein unbekanntes Gesicht aus dem Verlauf). Vergleich per Kosinus-Aehnlichkeit.
- QR-Codes: OpenCV QRCodeDetector(Aruco). Bekannte Codes (Name + Inhalt) loesen eigene Ereignisse aus.
- Kennzeichen: fast-alpr (YOLOv9-Kennzeichen-Finder + OCR, ONNX). Bekannte Kennzeichen (Name + Kennzeichen).

Modelle laden beim ersten Einschalten aus dem Netz nach data/vision/models (Gesichter ~39 MB, Kennzeichen ~13 MB).

Ereignisse fuer Regeln (Ausloeser "Ereignis", Geraet = Kamera):
  face.known / face.unknown / face.<person>     z. B. face.daniel
  qr.known   / qr.unknown   / qr.<code>         z. B. qr.paketbote
  plate.known/ plate.unknown/ plate.<kennzeichen-name>
MQTT (nicht gespeichert):  pagurus-cloud/vision/<kamera>/<face|qr|plate>   JSON
     (gespeichert, retain): pagurus-cloud/vision/<kamera>/<face|qr|plate>/last
"""
import asyncio
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.request

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

import core
from core import DATA, dev_name, q, qid, set_setting, setting

router = APIRouter()
VDIR = DATA / "vision"
# Plugin Erkennung: VISION=0 (Image ohne OpenCV/ONNX) – Tabellen bleiben, aber kein Ordner, kein Hintergrund-Thread
ENABLED = os.environ.get("VISION", "1").strip().lower() not in ("0", "false", "no", "nein", "off", "aus")
MDIR = VDIR / "models"
KINDS = ("face", "qr", "plate")
KIND_TEXT = {"face": "Gesicht", "qr": "QR-Code", "plate": "Kennzeichen"}
MQTT_BASE = "pagurus-cloud/vision"
_ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
FACE_MODELS = {
    "det": (_ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
            "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "rec": (_ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
            "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}
PLATE_DET = "yolo-v9-t-384-license-plate-end2end"
PLATE_OCR = ("cct-s-v2-global-model", "cct-xs-v2-global-model", "european-plates-mobile-vit-v2-model")
DEFAULT = {"enabled": False, "cams": {}, "interval_s": 1.0, "threads": 2,
           "face_threshold": 0.40, "min_face_px": 40, "cooldown_s": 30,
           "plate_ocr": PLATE_OCR[0], "plate_min_conf": 0.70, "plate_fuzzy": False,
           "push": {"face_known": False, "face_unknown": False, "qr_known": False, "qr_unknown": False,
                    "plate_known": False, "plate_unknown": False},
           "keep_days": 14}

_lock = threading.RLock()       # OpenCV-/ONNX-Objekte nicht gleichzeitig aus mehreren Threads
_eng = {}                        # "face" -> _Faces, "qr" -> QRCodeDetector, "plate" -> ALPR
_status = {k: "aus" for k in KINDS}
_gallery = None                  # (Matrix, [person-ids]) – neu bei Aenderungen
_last = {}                       # cam -> {"ts", "jpeg", "hits": [...], "ms"}
_cool = {}                       # (cam, kind, key) -> ts
_plate_seen = {}                 # (cam, text) -> ts  (Kennzeichen erst beim zweiten Lesen melden)
_thread = None


# ======================= Einstellungen / Datenbank =======================
def conf():
    c = json.loads(json.dumps(DEFAULT))
    c.update(setting("vision", {}) or {})
    c["push"] = {**DEFAULT["push"], **(c.get("push") or {})}
    return c


def _db():
    with core._lock:
        core.DB.executescript("""
        CREATE TABLE IF NOT EXISTS vision_persons(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, slug TEXT UNIQUE,
          created REAL);
        CREATE TABLE IF NOT EXISTS vision_samples(id INTEGER PRIMARY KEY AUTOINCREMENT, person INTEGER, emb BLOB,
          img BLOB, ts REAL);
        CREATE INDEX IF NOT EXISTS vision_samples_p ON vision_samples(person);
        CREATE TABLE IF NOT EXISTS vision_codes(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, slug TEXT,
          value TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS vision_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, cam TEXT, kind TEXT,
          known INTEGER, ref INTEGER, label TEXT, value TEXT, score REAL, emb BLOB, img BLOB);
        CREATE INDEX IF NOT EXISTS vision_log_ts ON vision_log(ts);
        """)
        core.DB.commit()


def slug(s):
    s = s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "x"
    return s + "-1" if s in ("known", "unknown") else s


def _uniq_slug(table, s, kind=None):
    base, n = s, 2
    while q(f"SELECT 1 FROM {table} WHERE slug=?" + (" AND kind=?" if kind else ""),
            (s, kind) if kind else (s,), one=True):
        s, n = f"{base}-{n}", n + 1
    return s


def plate_norm(s):
    return re.sub(r"[^A-Z0-9ÄÖÜ]", "", (s or "").upper())


def _plate_canon(s):
    """Fuer den Vergleich: leicht verwechselbare Zeichen gleich behandeln."""
    return plate_norm(s).translate(str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1"}))


def _lev1(a, b):
    """Abstand hoechstens 1 (ein Zeichen anders, fehlt oder zu viel)?"""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b):
        a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


# ======================= Modelle =======================
def _download(url, sha, dest):
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    req = urllib.request.Request(url, headers={"User-Agent": "PagurusCloud"})
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    got = hashlib.sha256(tmp.read_bytes()).hexdigest()
    if got != sha:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Prüfsumme von {dest.name} falsch")
    tmp.replace(dest)
    return dest


class _Faces:
    def __init__(self):
        import cv2
        det = _download(*FACE_MODELS["det"], MDIR / "face_detection_yunet_2023mar.onnx")
        rec = _download(*FACE_MODELS["rec"], MDIR / "face_recognition_sface_2021dec.onnx")
        self.cv2 = cv2
        self.det = cv2.FaceDetectorYN.create(str(det), "", (320, 320), 0.8, 0.3, 50)
        self.rec = cv2.FaceRecognizerSF.create(str(rec), "")

    def find(self, img):
        h, w = img.shape[:2]
        self.det.setInputSize((w, h))
        _, faces = self.det.detect(img)
        return [] if faces is None else list(faces)

    def embed(self, img, face):
        import numpy as np
        crop = self.rec.alignCrop(img, face)
        f = self.rec.feature(crop).flatten().astype(np.float32)
        return f / (np.linalg.norm(f) or 1.0)


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def _alpr_ok():
    try:
        import fast_alpr  # noqa: F401
        return True
    except ImportError:
        return False


def engine(kind):
    """Erkennung laden (beim ersten Mal mit Download). Fehler -> RuntimeError mit Klartext."""
    with _lock:
        if kind in _eng:
            return _eng[kind]
        cv2 = _cv2()
        if cv2 is None:
            _status[kind] = "OpenCV fehlt (pip install opencv-python-headless numpy)"
            raise RuntimeError(_status[kind])
        cv2.setNumThreads(int(conf().get("threads") or 2))
        _status[kind] = "lädt …"
        try:
            if kind == "face":
                e = _Faces()
            elif kind == "qr":
                e = cv2.QRCodeDetectorAruco() if hasattr(cv2, "QRCodeDetectorAruco") else cv2.QRCodeDetector()
            else:
                e = _load_alpr()
        except Exception as ex:
            _status[kind] = f"Fehler: {ex}"
            raise RuntimeError(_status[kind]) from ex
        _eng[kind] = e
        _status[kind] = "bereit"
        return e


def _load_alpr():
    try:
        import onnxruntime as ort
        from fast_alpr import ALPR
        import fast_plate_ocr.inference.hub as ph
        import open_image_models.detection.core.hub as dh
    except ImportError as ex:
        raise RuntimeError(f"fast-alpr fehlt (pip install fast-alpr onnxruntime): {ex}")
    ph.MODEL_CACHE_DIR = MDIR / "plate-ocr"          # Modelle im Datenordner statt ~/.cache
    dh.MODEL_CACHE_DIR = MDIR / "plate-det"
    opts = []
    for _ in range(2):
        o = ort.SessionOptions()
        o.intra_op_num_threads = int(conf().get("threads") or 2)
        o.inter_op_num_threads = 1
        opts.append(o)
    ocr = conf().get("plate_ocr") if conf().get("plate_ocr") in PLATE_OCR else PLATE_OCR[0]
    return ALPR(detector_model=PLATE_DET, ocr_model=ocr, ocr_device="cpu",
                detector_providers=["CPUExecutionProvider"], ocr_providers=["CPUExecutionProvider"],
                detector_sess_options=opts[0], ocr_sess_options=opts[1])


def _reset_engine(kind):
    with _lock:
        _eng.pop(kind, None)
        _status[kind] = "aus"


# ======================= Personen-Galerie =======================
def _load_gallery():
    global _gallery
    import numpy as np
    if _gallery is None:
        rows = q("SELECT person, emb FROM vision_samples ORDER BY person")
        if rows:
            m = np.stack([np.frombuffer(r["emb"], dtype=np.float32) for r in rows])
            _gallery = (m, [r["person"] for r in rows])
        else:
            _gallery = (np.zeros((0, 128), np.float32), [])
    return _gallery


def _changed():
    global _gallery
    _gallery = None


def match_face(emb, thr):
    m, ids = _load_gallery()
    if not ids:
        return None, 0.0
    s = m @ emb
    best = {}
    for pid, v in zip(ids, s.tolist()):
        best[pid] = max(best.get(pid, -1.0), v)
    pid, sc = max(best.items(), key=lambda x: x[1])
    return (pid if sc >= thr else None), float(sc)


# ======================= Bilder =======================
def _decode(data):
    cv2 = _cv2()
    import numpy as np
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "Bild nicht lesbar (JPEG oder PNG)")
    return img


def _limit(img, maxw=1280):
    cv2 = _cv2()
    h, w = img.shape[:2]
    if w <= maxw:
        return img, 1.0
    f = maxw / w
    return cv2.resize(img, (maxw, round(h * f)), interpolation=cv2.INTER_AREA), f


def _jpeg(img, q_=85):
    cv2 = _cv2()
    ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q_])
    return enc.tobytes() if ok else b""


def _crop(img, box, pad=0.25, size=200):
    cv2 = _cv2()
    h, w = img.shape[:2]
    x, y, bw, bh = [float(v) for v in box[:4]]
    px, py = bw * pad, bh * pad
    x0, y0 = max(0, int(x - px)), max(0, int(y - py))
    x1, y1 = min(w, int(x + bw + px)), min(h, int(y + bh + py))
    c = img[y0:y1, x0:x1]
    if c.size == 0:
        return b""
    if max(c.shape[:2]) > size:
        f = size / max(c.shape[:2])
        c = cv2.resize(c, (max(1, int(c.shape[1] * f)), max(1, int(c.shape[0] * f))), interpolation=cv2.INTER_AREA)
    return _jpeg(c, 85)


def _draw(jpeg, hits):
    """Rahmen + Beschriftung (mit Umlauten ueber Pillow)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return jpeg
    im = Image.open(io.BytesIO(jpeg)).convert("RGB")
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.load_default(size=max(14, im.width // 60))
    except TypeError:
        font = ImageFont.load_default()
    col = {"face": (0, 200, 120), "qr": (60, 140, 255), "plate": (255, 170, 0)}
    for h in hits:
        x, y, w, hh = h["box"]
        c = col.get(h["kind"], (255, 255, 255)) if h.get("known") or h["kind"] != "face" else (230, 60, 60)
        d.rectangle([x, y, x + w, y + hh], outline=c, width=max(2, im.width // 400))
        t = h.get("label") or h.get("value") or ""
        if h.get("score") is not None:
            t += f" {round(h['score'] * 100)}%"
        tb = d.textbbox((x, y), t, font=font)
        ty = y - (tb[3] - tb[1]) - 6 if y > 30 else y + hh + 2
        d.rectangle([x, ty, x + (tb[2] - tb[0]) + 8, ty + (tb[3] - tb[1]) + 6], fill=c)
        d.text((x + 4, ty + 1), t, fill=(0, 0, 0), font=font)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


# ======================= Erkennen =======================
def detect(img, kinds, cfg):
    """Ein Bild (BGR) untersuchen -> Liste von Treffern {kind, box(x,y,w,h), known, ref, label, slug, value,
    score, crop, emb}. Ohne Nebenwirkungen."""
    hits = []
    if "face" in kinds:
        fe = engine("face")
        small, f = _limit(img, 1280)
        with _lock:
            faces = fe.find(small)
            for fc in faces:
                if min(fc[2], fc[3]) / f < float(cfg["min_face_px"]):
                    continue
                emb = fe.embed(small, fc)
                pid, sc = match_face(emb, float(cfg["face_threshold"]))
                box = [float(v) / f for v in fc[:4]]
                p = q("SELECT name, slug FROM vision_persons WHERE id=?", (pid,), one=True) if pid else None
                hits.append({"kind": "face", "box": box, "known": bool(p), "ref": pid if p else None,
                             "label": p["name"] if p else "Unbekannt", "slug": p["slug"] if p else "",
                             "value": "", "score": sc, "emb": emb, "crop": _crop(img, box)})
    if "qr" in kinds:
        qd = engine("qr")
        cv2 = _cv2()
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        with _lock:
            try:
                ok, texts, pts, _ = qd.detectAndDecodeMulti(gray)
            except cv2.error:
                ok, texts, pts = False, [], None
        if ok:
            codes = {r["value"]: r for r in q("SELECT * FROM vision_codes WHERE kind='qr'")}
            for t, p in zip(texts, pts if pts is not None else []):
                if not t:
                    continue
                xs, ys = [float(a[0]) for a in p], [float(a[1]) for a in p]
                box = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
                k = codes.get(t)
                hits.append({"kind": "qr", "box": box, "known": bool(k), "ref": k["id"] if k else None,
                             "label": k["name"] if k else "QR", "slug": k["slug"] if k else "", "value": t,
                             "score": None, "crop": _crop(img, box, 0.1, 240)})
    if "plate" in kinds:
        al = engine("plate")
        with _lock:
            res = al.predict(img)
        known = q("SELECT * FROM vision_codes WHERE kind='plate'")
        for r in res:
            if not r.ocr or not r.ocr.text:
                continue
            conf_ = r.ocr.confidence
            conf_ = sum(conf_) / len(conf_) if isinstance(conf_, (list, tuple)) and conf_ else float(conf_ or 0)
            text = plate_norm(r.ocr.text.replace("_", ""))
            if len(text) < 3 or conf_ < float(cfg["plate_min_conf"]):
                continue
            b = r.detection.bounding_box
            box = [float(b.x1), float(b.y1), float(b.x2 - b.x1), float(b.y2 - b.y1)]
            cn, k = _plate_canon(text), None
            for row in known:
                kc = _plate_canon(row["value"])
                if kc == cn or (cfg.get("plate_fuzzy") and len(cn) >= 5 and _lev1(kc, cn)):
                    k = row
                    break
            hits.append({"kind": "plate", "box": box, "known": bool(k), "ref": k["id"] if k else None,
                         "label": k["name"] if k else text, "slug": k["slug"] if k else "", "value": text,
                         "score": conf_, "crop": _crop(img, box, 0.15, 320)})
    return hits


def _publish(cid, h):
    try:
        from bus import BUS
        p = json.dumps({"kind": h["kind"], "cam": cid, "cam_name": dev_name(cid), "known": h["known"],
                        "name": h["label"] if h["known"] else "", "id": h["slug"] or None, "value": h["value"],
                        "score": None if h["score"] is None else round(h["score"], 3), "ts": int(time.time())},
                       ensure_ascii=False).encode()
        BUS.c.publish(f"{MQTT_BASE}/{cid}/{h['kind']}", p)
        BUS.c.publish(f"{MQTT_BASE}/{cid}/{h['kind']}/last", p, retain=True)
    except Exception as e:
        print("Erkennung MQTT:", e, flush=True)


def _report(cid, h, cfg, frame_jpeg):
    """Treffer melden (mit Sperrzeit): Verlauf, Regeln, MQTT, Push."""
    import engine as rules
    now = time.time()
    key = (cid, h["kind"], h["slug"] or (h["value"] if h["kind"] != "face" else "?"))
    for ev in ("known" if h["known"] else "unknown", h["slug"]):   # „gerade zu sehen“ fuer Gesicht + Klingel
        if ev:
            rules.seen(cid, f"{h['kind']}.{ev}")
    if now - _cool.get(key, 0) < float(cfg["cooldown_s"]):
        _cool[key] = now                            # solange sichtbar: nicht erneut melden
        return
    _cool[key] = now
    emb = h.get("emb")
    q("INSERT INTO vision_log(ts, cam, kind, known, ref, label, value, score, emb, img) VALUES(?,?,?,?,?,?,?,?,?,?)",
      (now, cid, h["kind"], int(h["known"]), h["ref"], h["label"], h["value"], h["score"],
       emb.tobytes() if emb is not None else None, h.get("crop") or None))
    comp = f"{h['kind']}:0"
    rules.on_event(cid, comp, "known" if h["known"] else "unknown")
    if h["known"]:
        rules.on_event(cid, comp, h["slug"])
    _publish(cid, h)
    if h["kind"] == "face":                         # Kamera-Ereignisliste (Tuerspion, Verlauf in der Oberflaeche)
        try:
            import cameras
            cameras.face_event(cid, h["label"] if h["known"] else "", h["known"])
        except Exception as e:
            print("Erkennung/Ereignis:", e, flush=True)
    pk = f"{h['kind']}_{'known' if h['known'] else 'unknown'}"
    if cfg["push"].get(pk):
        what = {"face": h["label"] if h["known"] else "Unbekanntes Gesicht",
                "qr": f"QR-Code {h['label'] if h['known'] else '„' + h['value'][:60] + '“'}",
                "plate": f"Kennzeichen {h['value']}" + (f" ({h['label']})" if h["known"] else "")}[h["kind"]]
        text = f"{dev_name(cid)}: {what}" + (" erkannt" if h["kind"] != "face" or h["known"] else "")
        try:
            img = _draw(frame_jpeg, [h])
        except Exception:
            img = frame_jpeg
        core.alert(cid, "camera", text, title="Erkennung", prio=4, img=img)


def current_faces(cid, max_age=None):
    """Gesichter im zuletzt ausgewerteten Bild der Kamera (leer, wenn aelter als ein paar Durchlaeufe)."""
    last = _last.get(cid)
    if not last:
        return []
    if max_age is None:
        max_age = max(8.0, float(conf().get("interval_s") or 1) * 4)
    if time.time() - last["ts"] > max_age:
        return []
    return [{"name": h["label"] if h["known"] else "", "known": bool(h["known"])}
            for h in last["hits"] if h.get("kind") == "face"]


def _process(cid, cc, cfg):
    import cameras
    c = cameras.cam(cid)
    if not c:
        return
    if cc.get("motion_only") and cameras.kind(c) == "reolink" and not cameras._state.get(cid, {}).get("motion"):
        return
    kinds = [k for k in KINDS if cc.get(k)]
    try:
        jpeg = cameras.snap_cached(cid, 0, max(0.3, float(cfg["interval_s"]) * 0.8))
    except Exception:
        return
    last = _last.get(cid)
    if last and last["jpeg"] is jpeg:              # kein neues Bild
        return
    t0 = time.time()
    img = _decode(jpeg)
    hits = []
    for k in kinds:
        try:
            hits += detect(img, [k], cfg)
        except RuntimeError:
            pass                                    # Status steht in _status
        except Exception as e:
            _status[k] = f"Fehler: {e}"
    _last[cid] = {"ts": time.time(), "jpeg": jpeg, "ms": int((time.time() - t0) * 1000),
                  "hits": [{k: v for k, v in h.items() if k not in ("emb", "crop")} for h in hits]}
    for h in hits:
        if h["kind"] == "plate" and not h["known"]:     # unbekanntes Kennzeichen erst beim 2. gleichen Lesen
            k2 = (cid, h["value"])
            seen = _plate_seen.get(k2, 0)
            _plate_seen[k2] = time.time()
            if time.time() - seen > 10:
                continue
        _report(cid, h, cfg, jpeg)


def _loop():
    last_clean = 0
    while True:
        try:
            cfg = conf()
            act = [(cid, cc) for cid, cc in (cfg.get("cams") or {}).items() if any(cc.get(k) for k in KINDS)]
            if not cfg.get("enabled") or not act:
                time.sleep(2)
                continue
            for k in KINDS:                          # Modelle im Hintergrund laden
                if any(cc.get(k) for _, cc in act) and k not in _eng and not _status[k].startswith(("Fehler", "OpenCV")):
                    try:
                        engine(k)
                    except RuntimeError:
                        pass
            t0 = time.time()
            for cid, cc in act:
                _process(cid, cc, cfg)
            if time.time() - last_clean > 3600:
                last_clean = time.time()
                q("DELETE FROM vision_log WHERE ts < ?", (time.time() - 86400 * int(cfg.get("keep_days") or 14),))
                q("DELETE FROM vision_log WHERE id NOT IN (SELECT id FROM vision_log ORDER BY id DESC LIMIT 3000)")
                for k in [k for k, v in _plate_seen.items() if time.time() - v > 60]:
                    _plate_seen.pop(k, None)
            time.sleep(max(0.05, float(cfg["interval_s"]) - (time.time() - t0)))
        except Exception as e:
            print("Erkennung:", e, flush=True)
            time.sleep(5)


# ======================= API =======================
def need(request, role):
    u = request.state.user
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(u["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _persons():
    out = []
    for p in q("SELECT * FROM vision_persons ORDER BY name COLLATE NOCASE"):
        s = [r["id"] for r in q("SELECT id FROM vision_samples WHERE person=? ORDER BY id", (p["id"],))]
        out.append({"id": p["id"], "name": p["name"], "slug": p["slug"], "samples": s})
    return out


@router.get("/api/vision")
def vision_info(request: Request):
    need(request, "user")
    import cameras
    cfg = conf()
    return {"config": cfg, "status": dict(_status), "persons": _persons(),
            "codes": [dict(r) for r in q("SELECT id, kind, name, slug, value FROM vision_codes ORDER BY kind, name")],
            "cams": [{"id": c["id"], "name": dev_name(c["id"]), "kind": cameras.kind(c),
                      "last_ms": (_last.get(c["id"]) or {}).get("ms"),
                      "last_ts": (_last.get(c["id"]) or {}).get("ts")} for c in cameras.cams()],
            "available": {"opencv": _cv2() is not None, "plates": _alpr_ok()},
            "plate_ocr_models": list(PLATE_OCR), "mqtt": MQTT_BASE}


@router.post("/api/vision/config")
async def vision_config(request: Request):
    need(request, "admin")
    import cameras
    d = await request.json()
    old = conf()
    c = dict(old)

    def num(k, lo, hi, cast=float):
        if k in d:
            try:
                c[k] = max(lo, min(hi, cast(str(d[k]).replace(",", "."))))
            except ValueError:
                raise HTTPException(400, f"Ungültiger Wert für {k}")
    num("interval_s", 0.2, 60)
    num("threads", 1, 16, int)
    num("face_threshold", 0.2, 0.9)
    num("min_face_px", 16, 1000, int)
    num("cooldown_s", 0, 86400, int)
    num("plate_min_conf", 0.1, 1.0)
    num("keep_days", 1, 365, int)
    if "enabled" in d:
        c["enabled"] = bool(d["enabled"])
    if "plate_fuzzy" in d:
        c["plate_fuzzy"] = bool(d["plate_fuzzy"])
    if d.get("plate_ocr") in PLATE_OCR:
        c["plate_ocr"] = d["plate_ocr"]
    if isinstance(d.get("push"), dict):
        c["push"] = {k: bool(d["push"].get(k, v)) for k, v in old["push"].items()}
    if isinstance(d.get("cams"), dict):
        c["cams"] = {cid: {k: bool(v.get(k)) for k in (*KINDS, "motion_only")}
                     for cid, v in d["cams"].items() if cameras.cam(cid) and isinstance(v, dict)}
    set_setting("vision", c)
    if c["plate_ocr"] != old["plate_ocr"] or c["threads"] != old["threads"]:
        for k in KINDS:
            _reset_engine(k)
    for k in KINDS:                                   # Fehlerstatus zuruecksetzen -> neuer Versuch
        if _status[k].startswith(("Fehler", "OpenCV")):
            _status[k] = "aus"
    return {"ok": True, "config": conf()}


@router.post("/api/vision/persons")
async def person_add(request: Request):
    need(request, "admin")
    name = str((await request.json()).get("name") or "").strip()[:60]
    if not name:
        raise HTTPException(400, "Name fehlt")
    pid = qid("INSERT INTO vision_persons(name, slug, created) VALUES(?,?,?)",
              (name, _uniq_slug("vision_persons", slug(name)), time.time()))
    return {"id": pid}


@router.post("/api/vision/persons/{pid}")
async def person_edit(pid: int, request: Request):
    need(request, "admin")
    name = str((await request.json()).get("name") or "").strip()[:60]
    if not name:
        raise HTTPException(400, "Name fehlt")
    q("UPDATE vision_persons SET name=? WHERE id=?", (name, pid))   # Kurzname (slug) bleibt fuer Regeln gleich
    return {"ok": True}


@router.delete("/api/vision/persons/{pid}")
def person_delete(pid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM vision_samples WHERE person=?", (pid,))
    q("DELETE FROM vision_persons WHERE id=?", (pid,))
    _changed()
    return {"ok": True}


def _enroll(pid, img, crop_hint=None):
    """Groesstes Gesicht im Bild als Probe speichern."""
    fe = engine("face")
    small, f = _limit(img, 1600)
    with _lock:
        faces = fe.find(small)
        if not faces:
            raise HTTPException(400, "Kein Gesicht im Bild gefunden")
        fc = max(faces, key=lambda x: x[2] * x[3])
        emb = fe.embed(small, fc)
    box = [float(v) / f for v in fc[:4]]
    sid = qid("INSERT INTO vision_samples(person, emb, img, ts) VALUES(?,?,?,?)",
              (pid, emb.tobytes(), crop_hint or _crop(img, box), time.time()))
    _changed()
    return {"id": sid, "faces": len(faces)}


@router.post("/api/vision/persons/{pid}/samples")
async def sample_add(pid: int, request: Request):
    """Bild als Datei (Content-Type image/*) oder JSON {"cam": "<kamera>"} (aktuelles Bild)."""
    need(request, "admin")
    if not q("SELECT 1 FROM vision_persons WHERE id=?", (pid,), one=True):
        raise HTTPException(404, "Unbekannte Person")
    ct = request.headers.get("content-type", "")
    if ct.startswith("application/json"):
        import cameras
        cid = (await request.json()).get("cam")
        if not cameras.cam(cid):
            raise HTTPException(404, "Unbekannte Kamera")
        try:
            data = await asyncio.to_thread(cameras.snap_cached, cid, 0, 0.3)
        except Exception as e:
            raise HTTPException(502, f"Kamera: {e}")
    else:
        data = await request.body()
        if len(data) > 25 << 20:
            raise HTTPException(413, "Bild zu groß")
    try:
        img = _decode(data)
        return await asyncio.to_thread(_enroll, pid, img)
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@router.get("/api/vision/samples/{sid}.jpg")
def sample_img(sid: int, request: Request):
    need(request, "user")
    r = q("SELECT img FROM vision_samples WHERE id=?", (sid,), one=True)
    if not r or not r["img"]:
        raise HTTPException(404, "Kein Bild")
    return Response(r["img"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.delete("/api/vision/samples/{sid}")
def sample_delete(sid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM vision_samples WHERE id=?", (sid,))
    _changed()
    return {"ok": True}


@router.post("/api/vision/codes")
async def code_add(request: Request):
    """Bekannter QR-Code oder bekanntes Kennzeichen: {kind: qr|plate, name, value}."""
    need(request, "admin")
    d = await request.json()
    kind = d.get("kind")
    if kind not in ("qr", "plate"):
        raise HTTPException(400, "Art muss qr oder plate sein")
    value = str(d.get("value") or "").strip()
    if kind == "plate":
        value = plate_norm(value)
    name = str(d.get("name") or "").strip()[:60] or value[:40]
    if not value:
        raise HTTPException(400, "Inhalt bzw. Kennzeichen fehlt")
    if d.get("id"):
        q("UPDATE vision_codes SET name=?, value=? WHERE id=? AND kind=?", (name, value, int(d["id"]), kind))
        return {"id": int(d["id"])}
    cid = qid("INSERT INTO vision_codes(kind, name, slug, value, created) VALUES(?,?,?,?,?)",
              (kind, name, _uniq_slug("vision_codes", slug(name), kind), value, time.time()))
    return {"id": cid}


@router.delete("/api/vision/codes/{cid}")
def code_delete(cid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM vision_codes WHERE id=?", (cid,))
    return {"ok": True}


@router.get("/api/vision/log")
def vision_log(request: Request, limit: int = 60, kind: str = ""):
    need(request, "user")
    lim = max(1, min(limit, 500))
    rows = q("SELECT id, ts, cam, kind, known, ref, label, value, score, img IS NOT NULL AS has_img, "
             "emb IS NOT NULL AS has_emb FROM vision_log" + (" WHERE kind=?" if kind in KINDS else "") +
             " ORDER BY id DESC LIMIT ?", ((kind, lim) if kind in KINDS else (lim,)))
    return [{**dict(r), "cam_name": dev_name(r["cam"])} for r in rows]


@router.delete("/api/vision/log/{lid}")
def log_delete(lid: int, request: Request):
    need(request, "admin")
    q("DELETE FROM vision_log WHERE id=?", (lid,))
    return {"ok": True}


@router.delete("/api/vision/log")
def log_clear(request: Request, kind: str = ""):
    """Verlauf leeren (alles oder nur eine Art). Eingelernte Personen und Fotos bleiben."""
    need(request, "admin")
    n = q("SELECT COUNT(*) AS n FROM vision_log" + (" WHERE kind=?" if kind in KINDS else ""),
          (kind,) if kind in KINDS else (), one=True)["n"]
    q("DELETE FROM vision_log" + (" WHERE kind=?" if kind in KINDS else ""), (kind,) if kind in KINDS else ())
    return {"deleted": n}


@router.get("/api/vision/log/export.zip")
def log_export(request: Request, kind: str = ""):
    """Verlauf als ZIP: erkannt.csv (Semikolon, fuer Excel) + Bildausschnitte bilder/<id>.jpg."""
    need(request, "user")
    import csv
    import zipfile
    from datetime import datetime
    rows = q("SELECT id, ts, cam, kind, known, label, value, score, img FROM vision_log" +
             (" WHERE kind=?" if kind in KINDS else "") + " ORDER BY id", (kind,) if kind in KINDS else ())
    buf, txt = io.BytesIO(), io.StringIO()
    w = csv.writer(txt, delimiter=";")
    w.writerow(["Nr", "Zeit", "Kamera", "Art", "Bekannt", "Name", "Inhalt", "Sicherheit %", "Bild"])
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            img = f"bilder/{r['id']}.jpg" if r["img"] else ""
            if img:
                z.writestr(img, r["img"])
            w.writerow([r["id"], datetime.fromtimestamp(r["ts"], core.TZ).strftime("%d.%m.%Y %H:%M:%S"),
                        dev_name(r["cam"]), KIND_TEXT.get(r["kind"], r["kind"]), "ja" if r["known"] else "nein",
                        r["label"] if r["known"] else "", r["value"] or "",
                        "" if r["score"] is None else str(round(r["score"] * 100)).replace(".", ","), img])
        z.writestr("erkannt.csv", "\ufeff" + txt.getvalue())
    name = "erkannt-" + datetime.now(core.TZ).strftime("%Y-%m-%d_%H%M") + ".zip"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/api/vision/log/{lid}.jpg")
def log_img(lid: int, request: Request):
    need(request, "user")
    r = q("SELECT img FROM vision_log WHERE id=?", (lid,), one=True)
    if not r or not r["img"]:
        raise HTTPException(404, "Kein Bild")
    return Response(r["img"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/api/vision/log/{lid}/assign")
async def log_assign(lid: int, request: Request):
    """Gesicht aus dem Verlauf einer Person zuordnen ({person} oder {name} = neue Person);
    QR-Code/Kennzeichen aus dem Verlauf als bekannt speichern ({name})."""
    need(request, "admin")
    d = await request.json()
    r = q("SELECT * FROM vision_log WHERE id=?", (lid,), one=True)
    if not r:
        raise HTTPException(404, "Unbekannter Eintrag")
    name = str(d.get("name") or "").strip()[:60]
    if r["kind"] == "face":
        if not r["emb"]:
            raise HTTPException(400, "Zu diesem Eintrag gibt es keine Gesichtsmerkmale")
        pid = d.get("person")
        if not pid:
            if not name:
                raise HTTPException(400, "Person oder Name fehlt")
            pid = qid("INSERT INTO vision_persons(name, slug, created) VALUES(?,?,?)",
                      (name, _uniq_slug("vision_persons", slug(name)), time.time()))
        elif not q("SELECT 1 FROM vision_persons WHERE id=?", (int(pid),), one=True):
            raise HTTPException(404, "Unbekannte Person")
        sid = qid("INSERT INTO vision_samples(person, emb, img, ts) VALUES(?,?,?,?)",
                  (int(pid), r["emb"], r["img"], time.time()))
        p = q("SELECT name FROM vision_persons WHERE id=?", (int(pid),), one=True)
        q("UPDATE vision_log SET known=1, ref=?, label=? WHERE id=?", (int(pid), p["name"], lid))
        _changed()
        return {"sample": sid, "person": int(pid)}
    value = r["value"]
    cid = qid("INSERT INTO vision_codes(kind, name, slug, value, created) VALUES(?,?,?,?,?)",
              (r["kind"], name or value[:40], _uniq_slug("vision_codes", slug(name or value[:40]), r["kind"]), value,
               time.time()))
    q("UPDATE vision_log SET known=1, ref=?, label=? WHERE id=?", (cid, name or value[:40], lid))
    return {"code": cid}


@router.get("/api/vision/cams/{cid}/test.jpg")
async def cam_test(cid: str, request: Request, kinds: str = "face,qr,plate"):
    """Aktuelles Bild der Kamera einmal untersuchen und mit Rahmen zurueckgeben (ohne Meldungen)."""
    need(request, "user")
    import cameras
    if not cameras.cam(cid):
        raise HTTPException(404, "Unbekannte Kamera")
    try:
        jpeg = await asyncio.to_thread(cameras.snap_cached, cid, 0, 0.3)
    except Exception as e:
        raise HTTPException(502, f"Kamera: {e}")
    ks = [k for k in kinds.split(",") if k in KINDS and (k != "plate" or _alpr_ok())]
    img = _decode(jpeg)
    t0 = time.time()
    try:
        hits = await asyncio.to_thread(detect, img, ks, conf())
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    ms = int((time.time() - t0) * 1000)
    out = await asyncio.to_thread(_draw, jpeg, hits)
    summary = "; ".join(f"{KIND_TEXT[h['kind']]}: {h['label']}" + (f" ({h['value']})" if h["kind"] != "face" and
                        h["label"] != h["value"] else "") for h in hits) or "nichts gefunden"
    return Response(out, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Vision-Ms": str(ms),
                             "X-Vision-Hits": json.dumps(summary, ensure_ascii=True)})


@router.get("/api/vision/cams/{cid}/last.jpg")
async def cam_last(cid: str, request: Request):
    """Zuletzt untersuchtes Bild mit den gefundenen Rahmen."""
    need(request, "user")
    last = _last.get(cid)
    if not last:
        raise HTTPException(404, "Noch kein Bild untersucht")
    out = await asyncio.to_thread(_draw, last["jpeg"], last["hits"])
    return Response(out, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ======================= Start =======================
def _migrate_block():
    """Einmalig (1.43.0): Erkennungs-Regeln, die ein Schloss oeffnen, bekommen die Sperre nach Tueroeffnen."""
    if setting("mig_vision_block"):
        return
    locks = {r["id"] for r in q("SELECT id FROM devices WHERE comp LIKE 'lock:%'")}
    for r in q("SELECT id, trig, action FROM rules"):
        t, acts = json.loads(r["trig"] or "{}"), json.loads(r["action"] or "[]")
        if t.get("type") != "event" or not str(t.get("event", "")).startswith(("face.", "qr.", "plate.")) or t.get("block"):
            continue
        lock = next((a["target"][4:] for a in acts if str(a.get("target", "")).startswith("dev:")
                     and a["target"][4:] in locks and a.get("mode") in ("unlatch", "unlock", "on")), None)
        if lock:
            t["block"] = {"dev": lock, "min": 3}
            q("UPDATE rules SET trig=? WHERE id=?", (json.dumps(t), r["id"]))
    set_setting("mig_vision_block", True)


def start():
    global _thread
    _db()
    try:
        _migrate_block()
    except Exception as e:
        print("Erkennung Migration:", e, flush=True)
    if not ENABLED:
        return
    (VDIR / "models").mkdir(parents=True, exist_ok=True)
    if _thread is None:
        _thread = threading.Thread(target=_loop, daemon=True, name="vision")
        _thread.start()
