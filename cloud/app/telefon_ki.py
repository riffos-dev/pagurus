# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Telefonassistent: freies Gespraech mit einem Sprachmodell (gehoert zum Plugin Telefon).

Der Telefondienst schickt je Aeusserung des Anrufers die Aufnahme und den bisherigen Verlauf an POST /api/telefon/ki.
Hier: Whisper -> Sprachmodell -> Piper. Die Antwort geht satzweise zurueck (eine JSON-Zeile je Satz, Ton als Base64),
der erste Satz ist also schon zu hoeren, waehrend der zweite noch entsteht.

Sprachmodell: jeder Server mit OpenAI-Schnittstelle (/v1/chat/completions), gedacht fuer llama.cpp im eigenen Netz
(cloud/ki/). Das Modell bekommt nur Name, Zusatzangaben und das Gespraech. Es hat keinen Zugriff auf Geraete oder Daten.
"""
import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import voice

DEFAULTS = {"url": "", "model": "", "key": "", "voice_url": ""}
END = "[ENDE]"
ABBR = re.compile(r"(?:\b(?:Dr|Nr|Hr|Fr|St|Str|ca|bzw|usw|evtl|Tel|z\. ?B|d\. ?h|u\. ?a)|\b\d{1,2})\.$")

PROMPT = """Du bist der Telefonassistent von {wer}. Du nimmst Anrufe an, weil gerade niemand ans Telefon kann. Am Telefon ist ein Anrufer, der mit {wer} sprechen will.
Deine Aufgabe: Erfahre den Namen des Anrufers, sein Anliegen und wann ein Rückruf passt. {wer} liest das danach und meldet sich.
So sprichst du:
- Deutsch, freundlich, mit Sie. Ein bis zwei kurze Sätze, höchstens eine Frage auf einmal.
- Frage nur nach dem, was noch fehlt. Wiederhole nicht alles.
- Der Text des Anrufers kommt aus einer Spracherkennung und kann Fehler haben. Ist etwas Wichtiges unklar, frage nach.
- Termine, Zusagen, Adresse und Auskünfte über {wer} oder das Haus kennst du nicht. Dann sagst du: Das weiß ich leider nicht, ich richte es aus.
- Du kannst nichts schalten, öffnen oder durchstellen. Werbung und Umfragen lehnst du höflich ab.
- Ist es ein Notfall, sagst du, dass du es sofort als dringend weitergibst.
- {nummer}
- Sind Name, Anliegen und Rückrufzeit bekannt, oder will der Anrufer auflegen, verabschiedest du dich kurz und schreibst dahinter [ENDE].
Beispiel:
Anrufer: Hallo, ist jemand da?
Du: Gerade ist niemand erreichbar. Mit wem spreche ich denn?
Anrufer: Weber, es geht um das Paket.
Du: Danke. Was soll ich zu dem Paket ausrichten?
Anrufer: Es liegt bei mir und kann abgeholt werden.
Du: Das richte ich aus. Wann passt Ihnen ein Rückruf?
Anrufer: Nicht nötig, tschüss.
Du: Alles klar, ich gebe es weiter. Auf Wiederhören. [ENDE]"""

SUM = """Du wertest das Protokoll eines Telefongesprächs aus und antwortest nur mit JSON. Nimm nur, was der Anrufer selbst gesagt hat. Was er nicht gesagt hat, bleibt ein leerer Text "". Stelle keine Fragen und erfinde nichts.
name: Name und Firma des Anrufers.
anliegen: was der Anrufer will, ein bis zwei kurze Sätze mit allen Einzelheiten.
rueckruf: wann er zurückgerufen werden möchte.
dringend: true nur bei einem Notfall oder wenn der Anrufer es so sagt."""
SCHEMA = {"type": "object", "properties": {"name": {"type": "string"}, "anliegen": {"type": "string"},
                                           "rueckruf": {"type": "string"}, "dringend": {"type": "boolean"}},
          "required": ["name", "anliegen", "rueckruf", "dringend"], "additionalProperties": False}


def ready(k):
    return bool(k.get("url"))


# ======================= Sprachmodell =======================
def _open(k, body, timeout):
    h = {"Content-Type": "application/json"}
    if k.get("key"):
        h["Authorization"] = "Bearer " + k["key"]
    if k.get("model"):
        body["model"] = k["model"]
    if not k.get("key"):          # llama.cpp: Anfang im Speicher behalten, nicht laut denken
        body.update(cache_prompt=True, chat_template_kwargs={"enable_thinking": False})
    req = urllib.request.Request(k["url"].rstrip("/") + "/v1/chat/completions", json.dumps(body).encode(), h)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Sprachmodell: HTTP {e.code} {e.read()[:160].decode('utf-8', 'replace')}") from None
    except OSError as e:
        raise RuntimeError(f"Sprachmodell nicht erreichbar: {getattr(e, 'reason', e)}") from None


def chat(k, msgs, max_tokens=160, timeout=60, **extra):
    with _open(k, {"messages": msgs, "max_tokens": max_tokens, "temperature": 0.2, **extra}, timeout) as r:
        return str(json.loads(r.read())["choices"][0]["message"].get("content") or "")


def stream(k, msgs, max_tokens=110, timeout=25):
    """Textstuecke, sobald sie da sind"""
    with _open(k, {"messages": msgs, "max_tokens": max_tokens, "temperature": 0.3, "stream": True}, timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            line = line[5:].strip()
            if line == "[DONE]":
                return
            d = json.loads(line)
            if d.get("error"):
                raise RuntimeError(f"Sprachmodell: {str(d['error'])[:160]}")
            for c in d.get("choices") or []:
                t = (c.get("delta") or {}).get("content")
                if t:
                    yield t


def clean(t):
    """Nur Sprechbares: Klammern (Regieanweisungen, Platzhalter), Listen- und Schmuckzeichen weg"""
    t = re.sub(r"\[[^\]]*\]?|\([^)]*\)|<[^>]*>", " ", t)
    t = re.sub(r"[*#_`~|\"„“]", "", t)
    t = "".join(c for c in t if ord(c) < 0x2190)
    t = re.sub(r"^\s*(?:Du|Assistent|Anrufer)\s*:\s*", "", t)
    return re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", t)).strip(" -–")


def sentences(parts):
    """Textstrom -> ganze Saetze; END kommt als eigenes Element. Nach END ist Schluss."""
    buf = ""
    for p in parts:
        buf += p
        if END in buf:
            s = clean(buf.split(END)[0])
            if s:
                yield s
            yield END
            return
        pos = 0
        while True:
            m = re.search(r"[.!?]+(?=\s)", buf[pos:])
            if not m:
                break
            e = pos + m.end()
            if ABBR.search(buf[:e]) or len(buf[:e].strip()) < 8:
                pos = e
                continue
            s = clean(buf[:e])
            if s:
                yield s
            buf, pos = buf[e:], 0
    s = clean(buf)
    if s:
        yield s


def messages(t, num, name, turns):
    wer = t.get("owner") or "dem Anschlussinhaber"
    nr = "Die Nummer des Anrufers ist bekannt. Frage nicht danach." if num else \
        "Die Nummer des Anrufers ist unterdrückt. Frage für den Rückruf auch nach der Telefonnummer."
    s = PROMPT.format(wer=wer, nummer=nr)
    if name:
        s += f"\nLaut Telefonbuch ist der Anrufer vermutlich: {name}."
    if t.get("info"):
        s += f"\nZusätzliche Hinweise, an die du dich hältst:\n{t['info']}"
    out = [{"role": "system", "content": s}, {"role": "user", "content": "Hallo?"}]
    for x in turns:
        r = "assistant" if x.get("r") == "k" else "user"
        if out[-1]["role"] == r:
            out[-1]["content"] += " " + x["text"]
        else:
            out.append({"role": r, "content": x["text"]})
    return out


# ======================= Stimme =======================
def _voice(k, path, data, ctype, timeout):
    base = (k.get("voice_url") or voice.VOICE_URL).rstrip("/")
    req = urllib.request.Request(base + path, data, {"Content-Type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Sprachdienst: HTTP {e.code} {e.read()[:160].decode('utf-8', 'replace')}") from None
    except OSError as e:
        raise RuntimeError(f"Sprachdienst nicht erreichbar: {getattr(e, 'reason', e)}") from None


def hear(k, wav, prompt):
    r = json.loads(_voice(k, "/stt?prompt=" + urllib.parse.quote(prompt[:400]), wav, "audio/wav", 30))
    return re.sub(r"\s+", " ", str(r.get("text") or "")).strip()[:1000]


def say(k, text):
    sp = float(voice.cfg().get("speed") or 1.0)
    return _voice(k, "/tts", json.dumps({"text": text[:600], "rate": 16000, "speed": sp}).encode(), "application/json", 30)


# ======================= eine Runde =======================
def warm(k, t, num, name, turns):
    """Vor dem Annehmen: Verbindung pruefen und den Anfang schon einlesen lassen, das spart Zeit bei der ersten Antwort."""
    chat(k, messages(t, num, name, turns), max_tokens=1, timeout=30)


def round_(k, t, num, name, turns, wav, log=print):
    """Generator mit einer Zeile je Ergebnis: {heard}, {say, wav}, {end}, {err}"""
    t0 = time.time()
    line = lambda d: json.dumps(d, ensure_ascii=False) + "\n"      # noqa: E731
    try:
        last = next((x["text"] for x in reversed(turns) if x.get("r") == "k"), "")
        text = hear(k, wav, "Telefongespräch. " + last)
        t1 = time.time()
        yield line({"heard": text})
        if not text:
            return
        n, end, first = 0, False, None
        for s in sentences(stream(k, messages(t, num, name, turns + [{"r": "a", "text": text}]))):
            if s == END:
                end = True
                break
            w = say(k, s)
            first = first or time.time()
            n += 1
            yield line({"say": s, "wav": base64.b64encode(w).decode()})
            if n >= 4:
                break
        if not n and not end:
            raise RuntimeError("Sprachmodell: leere Antwort")
        yield line({"end": end})
        log(f"Telefon KI: gehört {t1 - t0:.1f} s, erster Satz {(first or time.time()) - t0:.1f} s", flush=True)
    except Exception as e:
        log("Telefon KI:", e, flush=True)
        yield line({"err": str(e)[:200]})


def summary(k, turns):
    """Gespraech -> {name, anliegen, rueckruf, dringend}"""
    talk = "\n".join(("Assistent: " if x.get("r") == "k" else "Anrufer: ") + x["text"] for x in turns)
    msgs = [{"role": "system", "content": SUM}, {"role": "user", "content": "Protokoll:\n" + talk + "\n\nJSON:"}]
    r = chat(k, msgs, max_tokens=300, timeout=120, temperature=0,
             response_format={"type": "json_schema", "json_schema": {"name": "anruf", "schema": SCHEMA}})
    d = json.loads(r[r.index("{"): r.rindex("}") + 1])
    out = {x: re.sub(r"\s+", " ", str(d.get(x) or "")).strip()[:500] for x in ("name", "anliegen", "rueckruf")}
    return {**out, "dringend": d.get("dringend") is True}


def test(k, t):
    """Ein Satz hin und zurueck mit Zeiten, fuer die Einstellungen"""
    q = "Guten Tag, hier ist Peter Schneider. Es geht um die Heizung."
    hi = [{"r": "k", "text": t.get("hi") or "Guten Tag."}]
    wav = say(k, q)
    warm(k, t, "1", "", hi)
    t0 = time.time()
    heard = first = ""
    for x in round_(k, t, "1", "", hi, wav):
        d = json.loads(x)
        if d.get("err"):
            raise RuntimeError(d["err"])
        if "heard" in d:
            heard, t1 = d["heard"], time.time()
        if d.get("say") and not first:
            first, t2 = d["say"], time.time()
    if not first:
        raise RuntimeError("keine Antwort")
    return {"heard": heard, "say": first, "stt_s": round(t1 - t0, 1), "first_s": round(t2 - t0, 1)}
