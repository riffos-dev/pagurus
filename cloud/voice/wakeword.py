# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Aktivierungswort auf dem Server (fuer die Sprach-Satelliten), kompatibel zu openWakeWord-Modellen.

Eigene, schlanke Umsetzung der openWakeWord-Kette mit onnxruntime (kommt ohnehin mit faster-whisper):
  Audio 16 kHz -> Mel-Spektrogramm (melspectrogram.onnx) -> Merkmale je 80 ms (embedding_model.onnx)
  -> Wortmodell (z. B. hey_jarvis_v0.1.onnx) ueber die letzten 16 Merkmale -> Wert 0 … 1.
Die fertigen Modelle laedt der Dienst beim ersten Gebrauch von GitHub (openWakeWord v0.5.1) nach /data/wakeword.
Eigene Modelle (z. B. spaeter „Hey Pagurus“) als <name>.onnx in /data/wakeword ablegen – sie erscheinen in der Auswahl.
Leises Audio vom Satelliten ist ok: die Modelle sind auf normalen Pegel trainiert, darum hebt Detector den Pegel an.
"""
import threading
import urllib.request
from pathlib import Path

import numpy as np

BASE_URL = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
BUILTIN = {          # Name -> (Datei, Anzeige)
    "hey_jarvis": ("hey_jarvis_v0.1.onnx", "Hey Jarvis"),
    "hey_mycroft": ("hey_mycroft_v0.1.onnx", "Hey Mycroft"),
    "hey_rhasspy": ("hey_rhasspy_v0.1.onnx", "Hey Rhasspy"),
    "alexa": ("alexa_v0.1.onnx", "Alexa (Achtung: weckt auch Echos)"),
}
FEATURES = ("melspectrogram.onnx", "embedding_model.onnx")
CHUNK = 1280                                          # 80 ms bei 16 kHz
_lock = threading.Lock()
_sess = {}


def _session(path):
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.inter_op_num_threads = 1
    o.intra_op_num_threads = 1
    o.log_severity_level = 3
    return ort.InferenceSession(str(path), sess_options=o, providers=["CPUExecutionProvider"])


def _fetch(d, name):
    p = d / name
    if not p.exists() or p.stat().st_size < 1000:
        d.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        with urllib.request.urlopen(BASE_URL + name, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                b = r.read(65536)
                if not b:
                    break
                f.write(b)
        tmp.replace(p)
    return p


def available(d):
    """Auswahl: eingebaute Woerter plus eigene .onnx-Dateien im Ordner"""
    out = [{"id": k, "name": v[1], "builtin": True, "local": (d / v[0]).exists()} for k, v in BUILTIN.items()]
    skip = set(FEATURES) | {v[0] for v in BUILTIN.values()}
    if d.exists():
        for p in sorted(d.glob("*.onnx")):
            if p.name not in skip:
                out.append({"id": p.stem, "name": p.stem.replace("_", " ").title(), "builtin": False, "local": True})
    return out


def model_path(d, word):
    if word in BUILTIN:
        return _fetch(d, BUILTIN[word][0])
    p = d / f"{Path(word).name}.onnx"
    if not p.exists():
        raise FileNotFoundError(f"Aktivierungswort {word}: {p} fehlt")
    return p


def sessions(d, word):
    """(melspec, embedding, wortmodell) – einmal laden, von allen Satelliten gemeinsam genutzt"""
    with _lock:
        for f in FEATURES:
            if f not in _sess:
                _sess[f] = _session(_fetch(d, f))
        key = f"w:{word}"
        if key not in _sess:
            _sess[key] = _session(model_path(d, word))
        return _sess[FEATURES[0]], _sess[FEATURES[1]], _sess[key]


class Detector:
    """Ein Audiostrom (Satellit). feed(int16) -> Werte je 80 ms."""

    def __init__(self, d, word, gain=1.0):
        self.mel_s, self.emb_s, self.ww_s = sessions(Path(d), word)
        self.word = word
        self.gain = gain
        self.n_in = int(self.ww_s.get_inputs()[0].shape[1] or 16)
        self.ww_in = self.ww_s.get_inputs()[0].name
        self.reset()

    def reset(self):
        self.raw = np.zeros(0, np.int16)
        self.rem = np.zeros(0, np.int16)
        self.mel = np.ones((76, 32), np.float32)
        noise = np.random.default_rng(1).integers(-1000, 1000, 16000 * 4).astype(np.int16)
        self.emb = self._embed_clip(noise)            # wie openWakeWord: Puffer mit Rauschen vorbelegen
        self.n = 0

    def _melspec(self, x):
        out = self.mel_s.run(None, {"input": x.astype(np.float32)[None, :]})
        return (np.squeeze(out[0]) / 10 + 2).astype(np.float32)

    def _embed(self, win):
        return self.emb_s.run(None, {"input_1": win})[0].reshape(-1, 96)

    def _embed_clip(self, x):
        spec = self._melspec(x)
        wins = [spec[i:i + 76] for i in range(0, spec.shape[0], 8) if spec[i:i + 76].shape[0] == 76]
        return self._embed(np.array(wins, np.float32)[..., None])

    def feed(self, pcm):
        if self.gain != 1.0:
            pcm = np.clip(pcm.astype(np.float32) * self.gain, -32768, 32767).astype(np.int16)
        x = np.concatenate([self.rem, pcm]) if len(self.rem) else pcm
        n = len(x) // CHUNK * CHUNK
        self.rem = x[n:].copy()
        scores = []
        for i in range(0, n, CHUNK):
            self.raw = np.concatenate([self.raw, x[i:i + CHUNK]])[-(CHUNK + 480):]
            self.mel = np.vstack([self.mel, self._melspec(self.raw)])[-970:]
            self.emb = np.vstack([self.emb, self._embed(self.mel[-76:][None, :, :, None])])[-120:]
            s = float(np.ravel(self.ww_s.run(None, {self.ww_in: self.emb[-self.n_in:][None].astype(np.float32)})[0])[0])
            self.n += 1
            scores.append(s if self.n >= 5 else 0.0)
        return scores


class StreamVAD:
    """Silero-VAD (aus faster-whisper) Stueck fuer Stueck: Sprachwahrscheinlichkeit je 32 ms."""

    def __init__(self):
        from faster_whisper.vad import get_vad_model
        self.s = get_vad_model().session
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.ctx = np.zeros(64, np.float32)
        self.buf = np.zeros(0, np.float32)

    def feed(self, a):
        """a: float32 -1…1 (16 kHz)"""
        self.buf = np.concatenate([self.buf, a.astype(np.float32)])
        out = []
        while len(self.buf) >= 512:
            ch, self.buf = self.buf[:512], self.buf[512:]
            o, self.h, self.c = self.s.run(None, {"input": np.concatenate([self.ctx, ch])[None, :], "h": self.h, "c": self.c})
            self.ctx = ch[-64:]
            out.append(float(np.ravel(o)[0]))
        return out
