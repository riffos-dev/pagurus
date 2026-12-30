# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus Sprachdienst – Add-on der Pagurus Cloud (VOICE=1), laeuft als eigener Dienst neben der Cloud.

Alles lokal: Spracherkennung mit faster-whisper, Sprachausgabe mit Piper. Nur beim ersten Gebrauch werden die
Modelle einmal heruntergeladen (Hugging Face) und danach im Datenordner (/data) aufbewahrt.

POST /stt     Audio -> Text. WAV oder rohes PCM (16 bit, mono, ?rate=16000). ?prompt= Woerter, die vorkommen
              koennen (Geraete-, Raum- und Szenennamen) – Whisper erkennt eigene Namen damit deutlich sicherer.
              ?long=1: bis 10 min statt 30 s, mit Beam 5 (Anrufbeantworter)
POST /tts     {"text": "...", "rate": 22050, "speed": 1.0, "voice": "..."} -> WAV (16 bit, mono, gewuenschte Abtastrate)
GET  /config  Modell, Stimme, Threads; POST /config aendert sie (wird in /data/config.json gemerkt)
GET  /voices  deutsche Piper-Stimmen
GET  /health  Zustand und geladene Modelle

Sprach-Satelliten (sats.py): UDP-Port 10700 (SAT_PORT), Aktivierungswort auf dem Server (wakeword.py),
Befehle gehen an die Cloud (CLOUD_URL, Schluessel data/voice/cloud.key legt die Cloud an).
GET  /sats            Satelliten mit Zustand und letztem Befehl
POST /sats/say        {"text": "...", "sats": [id, …]} Durchsage (ohne sats: alle erreichbaren)
POST /sats/{id}       {"vol", "mode": "wake|button", "led", "name", "room"} an den Satelliten schicken
DELETE /sats/{id}     vergessen
GET  /wakewords       Aktivierungswoerter (eingebaut + eigene .onnx in data/voice/wakeword)
"""
import asyncio
import io
import json
import os
import threading
import time
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Request, Response

import sats
import wakeword

DATA = Path(os.environ.get("VOICE_DATA", "/data"))
CFG_FILE = DATA / "config.json"
DEFAULTS = {
    "whisper_model": os.environ.get("WHISPER_MODEL", "small"),     # tiny | base | small | medium | HF-Name (CTranslate2)
    "whisper_compute": os.environ.get("WHISPER_COMPUTE", "int8"),
    "piper_voice": os.environ.get("PIPER_VOICE", "de_DE-thorsten-medium"),
    "threads": int(os.environ.get("VOICE_THREADS", "0") or 0),       # 0 = alle Kerne
    "beam": 1,
    "wake_word": os.environ.get("WAKE_WORD", "hey_jarvis"),        # "-" = aus (Satelliten nur per Taste)
    "wake_threshold": 0.5,
    "listen_end": 0.8,                                              # Sekunden Stille = Satzende
    "listen_max": 10,
}
FLOATS = ("wake_threshold", "listen_end", "listen_max")
SAT_PORT = int(os.environ.get("SAT_PORT", "10700") or 10700)
CLOUD_URL = os.environ.get("CLOUD_URL") or ("http://cloud:8080" if os.path.exists("/.dockerenv") else
                                            f"http://127.0.0.1:{os.environ.get('WEB_PORT') or 8080}")
WHISPER_MODELS = ("tiny", "base", "small", "medium", "large-v3-turbo")
VOICES = {   # Name -> (Beschreibung, MB)
    "de_DE-thorsten-medium": ("Thorsten (männlich, mittel)", 63),
    "de_DE-thorsten-high": ("Thorsten (männlich, hoch – langsamer)", 113),
    "de_DE-thorsten-low": ("Thorsten (männlich, einfach)", 63),
    "de_DE-thorsten_emotional-medium": ("Thorsten emotional (8 Sprechweisen)", 76),
    "de_DE-kerstin-medium": ("Kerstin (weiblich, mittel)", 63),
    "de_DE-kerstin-low": ("Kerstin (weiblich, einfach)", 63),
    "de_DE-ramona-low": ("Ramona (weiblich, einfach)", 63),
    "de_DE-eva_k-x_low": ("Eva K. (weiblich, sehr klein)", 20),
    "de_DE-karlsson-low": ("Karlsson (männlich, einfach)", 63),
    "de_DE-pavoque-low": ("Pavoque (männlich, einfach)", 63),
    "de_DE-mls-medium": ("MLS (viele Sprecher)", 76),
}

app = FastAPI(title="Pagurus Sprachdienst")
CFG = dict(DEFAULTS)
_stt = {"model": None, "name": ""}
_tts = {"voice": None, "name": ""}
_tts2 = {"voice": None, "name": ""}               # zweite Stimme, wenn ein Dienst (Telefon) eine andere will als eingestellt
_stt_lock, _tts_lock = threading.Lock(), threading.Lock()
_state = {"stt": "", "tts": "", "stt_err": "", "tts_err": "", "started": time.time(), "stt_n": 0, "tts_n": 0,
          "stt_ms": 0, "tts_ms": 0}
_cache = OrderedDict()                            # (text, rate, speed, volume, voice) -> int16; Antworten wiederholen sich oft


def load_cfg():
    try:
        CFG.update({k: v for k, v in json.loads(CFG_FILE.read_text()).items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except Exception as e:
        print("config.json:", e, flush=True)


def save_cfg():
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = CFG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: CFG[k] for k in DEFAULTS}, indent=1))
    tmp.replace(CFG_FILE)


def threads():
    return int(CFG.get("threads") or 0) or max(1, os.cpu_count() or 2)


def stt_model():
    """Whisper-Modell (beim ersten Gebrauch laden bzw. herunterladen). Wechsel ueber /config."""
    with _stt_lock:
        name = CFG["whisper_model"]
        if _stt["model"] is None or _stt["name"] != name:
            _stt.update(model=None, name="")
            _state["stt"] = f"lädt {name}"
            from faster_whisper import WhisperModel
            t0 = time.time()
            try:
                m = WhisperModel(name, device="cpu", compute_type=CFG.get("whisper_compute") or "int8",
                                 cpu_threads=threads(), download_root=str(DATA / "whisper"))
            except Exception as e:
                _state.update(stt="", stt_err=f"{name}: {e}"[:300])
                raise
            _stt.update(model=m, name=name)
            _state.update(stt=f"{name} geladen ({time.time() - t0:.0f} s)", stt_err="")
            print(f"Whisper {name} geladen in {time.time() - t0:.1f} s", flush=True)
        return _stt["model"]


def _piper():
    try:
        import piper_tts as p                     # piper-tts >= 1.9
    except ImportError:
        import piper as p
    return p


def tts_voice(name=""):
    with _tts_lock:
        name = name or CFG["piper_voice"]
        slot = _tts if name == CFG["piper_voice"] else _tts2
        if slot["voice"] is None or slot["name"] != name:
            slot.update(voice=None, name="")
            _state["tts"] = f"lädt {name}"
            p = _piper()
            d = DATA / "piper"
            d.mkdir(parents=True, exist_ok=True)
            onnx = d / f"{name}.onnx"
            try:
                if not onnx.exists() or not (d / f"{name}.onnx.json").exists():
                    from importlib import import_module
                    import_module(p.__name__ + ".download_voices").download_voice(name, d)
                v = p.PiperVoice.load(str(onnx))
            except Exception as e:
                _state.update(tts="", tts_err=f"{name}: {e}"[:300])
                raise
            slot.update(voice=v, name=name)
            _state.update(tts=f"{name} geladen", tts_err="")
        return _tts["voice"]


def resample(x, src, dst):
    """Lineare Umrechnung der Abtastrate – fuer Sprache ausreichend. Beim Verkleinern vorher Tiefpass."""
    if src == dst or not len(x):
        return x.astype(np.float32)
    if dst < src:
        fc = 0.45 * dst / src                     # Grenzfrequenz relativ zur Quell-Abtastrate
        t = np.arange(-24, 25)
        h = 2 * fc * np.sinc(2 * fc * t) * np.hamming(len(t))
        x = np.convolve(x.astype(np.float32), (h / h.sum()).astype(np.float32), mode="same")
    n = int(round(len(x) * dst / src))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def read_audio(body, ctype, rate):
    """WAV oder rohes PCM16 -> float32 mono 16 kHz"""
    if body[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(body)) as w:
                sw, ch, sr = w.getsampwidth(), w.getnchannels(), w.getframerate()
                raw = w.readframes(w.getnframes())
        except Exception as e:
            raise HTTPException(400, f"WAV nicht lesbar: {e}")
        if sw == 2:
            a = np.frombuffer(raw[: len(raw) // 2 * 2], "<i2").astype(np.float32) / 32768
        elif sw == 4:
            a = np.frombuffer(raw[: len(raw) // 4 * 4], "<i4").astype(np.float32) / 2147483648
        elif sw == 1:
            a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
        else:
            raise HTTPException(400, "WAV mit 8, 16 oder 32 bit erwartet")
        if ch > 1:
            a = a[: len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
        return resample(a, sr, 16000)
    a = np.frombuffer(body[: len(body) // 2 * 2], "<i2").astype(np.float32) / 32768
    return resample(a, max(4000, min(48000, int(rate or 16000))), 16000)


def wav_bytes(a16, rate):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(a16.tobytes())
    return b.getvalue()


@app.post("/stt")
async def stt(request: Request, rate: int = 16000, prompt: str = "", lang: str = "de", long: int = 0):
    body = await request.body()
    if len(body) < 3200:
        raise HTTPException(400, "Zu wenig Audio")
    a = read_audio(body, request.headers.get("content-type", ""), rate)
    if long:                                      # Anrufbeantworter: bis 10 min, im Hintergrund, genauer (Beam 5)
        return await asyncio.to_thread(transcribe, a[: 16000 * 600], prompt, lang, True)
    return transcribe(a[: 16000 * 30], prompt, lang)      # Befehle sind kurz – mehr als 30 s nicht auswerten


def transcribe(a, prompt="", lang="de", long=False):
    peak = float(np.max(np.abs(a))) if len(a) else 0.0
    if 0.0005 < peak < 0.25:                      # leise Aufnahme (Fernfeld-Mikrofon) anheben
        a = a * min(8.0, 0.5 / peak)
    t0 = time.time()
    try:
        m = stt_model()
        seg, info = m.transcribe(a, language=lang or None, beam_size=5 if long else int(CFG.get("beam") or 1), vad_filter=True,
                                 initial_prompt=prompt[:800] or None, condition_on_previous_text=False,
                                 without_timestamps=not long)
        text = " ".join(s.text.strip() for s in seg).strip()
        _state["stt_err"] = ""
    except HTTPException:
        raise
    except Exception as e:
        _state["stt_err"] = str(e)[:300]
        raise HTTPException(500, f"Spracherkennung: {e}")
    ms = int((time.time() - t0) * 1000)
    _state["stt_n"] += 1
    _state["stt_ms"] = ms
    return {"text": text, "ms": ms, "secs": round(len(a) / 16000, 2), "model": _stt["name"]}


def synth(text, rate=22050, speed=1.0, volume=1.0, name=""):
    """Text -> float32 (gewuenschte Abtastrate). Zwischen Saetzen kurze Pause."""
    p = _piper()
    v = tts_voice(name)
    cfg = p.SynthesisConfig(length_scale=1.0 / speed, volume=volume)
    chunks = list(v.synthesize(text, syn_config=cfg))
    if not chunks:
        raise RuntimeError("Keine Ausgabe")
    sr = chunks[0].sample_rate
    gap = np.zeros(int(sr * 0.15), np.float32)
    parts = []
    for c in chunks:
        parts += [c.audio_float_array.astype(np.float32), gap]
    return resample(np.concatenate(parts), sr, rate)


def tts_pcm(text, rate=22050, speed=1.0, volume=1.0, name=""):
    """int16 mit Zwischenspeicher (Antworten wiederholen sich oft)"""
    key = (text, rate, speed, volume, name or CFG["piper_voice"])
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    t0 = time.time()
    try:
        a = synth(text, rate, speed, volume, name)
        _state["tts_err"] = ""
    except Exception as e:
        _state["tts_err"] = str(e)[:300]
        raise
    out = (np.clip(a, -1, 1) * 32767).astype("<i2")
    _cache[key] = out
    while len(_cache) > 80:
        _cache.popitem(last=False)
    _state["tts_n"] += 1
    _state["tts_ms"] = int((time.time() - t0) * 1000)
    return out


@app.post("/tts")
async def tts(request: Request):
    d = await request.json()
    text = " ".join(str(d.get("text") or "").split())[:600]
    if not text:
        raise HTTPException(400, "Text fehlt")
    rate = max(8000, min(48000, int(d.get("rate") or 22050)))
    speed = max(0.5, min(2.0, float(d.get("speed") or 1.0)))
    vol = max(0.1, min(2.0, float(d.get("volume") or 1.0)))
    name = d.get("voice") if d.get("voice") in VOICES else ""
    try:
        a = tts_pcm(text, rate, speed, vol, name)
    except Exception as e:
        raise HTTPException(500, f"Sprachausgabe: {e}")
    return Response(wav_bytes(a, rate), media_type="audio/wav")


@app.get("/config")
def config_get():
    return {"cfg": {k: CFG[k] for k in DEFAULTS}, "threads_used": threads(), "whisper_models": WHISPER_MODELS,
            "voices": {k: v[0] for k, v in VOICES.items()}, "wakewords": wakewords(), "sat_port": SAT_PORT}


@app.post("/config")
async def config_set(request: Request):
    d = await request.json()
    ch = {}
    for k in DEFAULTS:
        if k in d and d[k] is not None and d[k] != "":
            v = int(d[k]) if k in ("threads", "beam") else float(d[k]) if k in FLOATS else str(d[k]).strip()
            if k == "wake_threshold":
                v = max(0.1, min(0.95, v))
            if k == "listen_end":
                v = max(0.3, min(3.0, v))
            if k == "listen_max":
                v = max(3.0, min(30.0, v))
            if k == "beam":
                v = max(1, min(5, v))
            if k == "threads":
                v = max(0, min(64, v))
            if CFG.get(k) != v:
                ch[k] = v
    CFG.update(ch)
    save_cfg()
    if "wake_word" in ch and HUB:
        HUB.reload_word()
    if ch.keys() & {"whisper_model", "piper_voice", "whisper_compute", "threads"}:
        warm()                                    # neues Modell bzw. neue Stimme gleich im Hintergrund laden
    return config_get()


@app.get("/voices")
def voices():
    return [{"id": k, "name": v[0], "mb": v[1]} for k, v in VOICES.items()]


@app.get("/health")
def health():
    return {"ok": True, "stt_model": CFG["whisper_model"], "stt_loaded": _stt["name"] == CFG["whisper_model"],
            "tts_voice": CFG["piper_voice"], "tts_loaded": _tts["name"] == CFG["piper_voice"], "threads": threads(),
            "stt": _state["stt"], "tts": _state["tts"], "stt_err": _state["stt_err"], "tts_err": _state["tts_err"],
            "stt_n": _state["stt_n"], "tts_n": _state["tts_n"], "stt_ms": _state["stt_ms"], "tts_ms": _state["tts_ms"],
            "up_s": int(time.time() - _state["started"]),
            "sats": sum(1 for x in HUB.list() if x["online"]) if HUB else 0, "sat_err": HUB.err if HUB else ""}


# ======================= Satelliten =======================
HUB = None


def wakewords():
    return wakeword.available(DATA / "wakeword")


@app.get("/wakewords")
def wakewords_get():
    return wakewords()


@app.get("/sats")
def sats_get():
    return {"sats": HUB.list() if HUB else [], "port": SAT_PORT, "err": HUB.err if HUB else "", "cloud": CLOUD_URL,
            "key": bool(HUB and HUB.key())}


@app.post("/sats/say")
async def sats_say(request: Request):
    d = await request.json()
    text = " ".join(str(d.get("text") or "").split())[:600]
    if not text:
        raise HTTPException(400, "Text fehlt")
    ids = [str(x) for x in (d.get("sats") or [])]
    return {"n": HUB.say(text, ids, d.get("speed")) if HUB else 0}


@app.post("/sats/{sid}")
async def sats_set(sid: str, request: Request):
    if not HUB or not HUB.set(sid, await request.json()):
        raise HTTPException(404, "Satellit unbekannt")
    return {"ok": True}


@app.delete("/sats/{sid}")
def sats_del(sid: str):
    if not HUB or not HUB.forget(sid):
        raise HTTPException(404, "Satellit unbekannt")
    return {"ok": True}


def sat_tts(text, speed=1.0):
    return tts_pcm(text, 16000, max(0.5, min(2.0, float(speed or 1.0))))


def warm():
    def load():                                   # Modelle im Hintergrund laden, damit der erste Befehl schnell ist
        for f in (tts_voice, stt_model):
            try:
                f()
            except Exception as e:
                print("Laden fehlgeschlagen:", e, flush=True)
    threading.Thread(target=load, daemon=True).start()


@app.on_event("startup")
def startup():
    global HUB
    load_cfg()
    warm()
    HUB = sats.Hub(DATA, SAT_PORT, sat_tts, lambda: CFG, CLOUD_URL)
    HUB.start()
