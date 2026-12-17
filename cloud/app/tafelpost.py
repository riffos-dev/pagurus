# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Tafelpost: wichtige Nachrichten per Telegram an die Wandtafeln/Tuerspion-Tablets – mit Quittung.

Ablauf:
- Man schreibt dem Telegram-Bot der Cloud (derselbe Bot wie fuer die Benachrichtigungen) eine Nachricht.
- Nur Chats, die unter Einstellungen → Benachrichtigungen als Telegram-Empfaenger eingetragen sind, duerfen das.
  Andere bekommen ihre Chat-ID als Antwort (zum Eintragen) und sonst nichts.
- Die Nachricht erscheint gross auf allen Tafeln mit „Telegram-Nachrichten anzeigen“ (Tafel-Einstellung),
  das Tablet wird hell und gongt, bis jemand „Gelesen“ tippt (Erinnerung alle 2 min).
- Der Absender bekommt sofort „📨 Angezeigt auf …“ und nach dem Antippen „✔ Gelesen – <Tafel>, <Uhrzeit>“
  als Antwort auf seine Nachricht (dazu die Reaktion 👀 bzw. 👍). Gelesen an einer Tafel = erledigt auf allen.
- Befehle: /start bzw. /hilfe (Erklaerung), /offen (ungelesene Nachrichten), /weg (alle ungelesenen zurueckziehen).

Empfang per getUpdates (Long-Polling, kein Webhook noetig). Laeuft nur, wenn ein Bot-Token gesetzt ist und
mindestens eine Tafel Telegram-Nachrichten anzeigt oder die MeshCore-Bruecke den Bot nutzt (deren Chats gehen an
meshcore.tg_handle). Solange der Empfang laeuft, liefert „Chats suchen“ die Chats,
die der Empfang gesehen hat (Telegram erlaubt nur einen getUpdates-Abrufer)."""
import json
import threading
import time

from datetime import datetime

from core import TZ, now_local, q, qid

KEEP_S = 3 * 86400          # ungelesene Nachrichten verfallen nach 3 Tagen
_seen_chats = {}            # Chat-ID -> {"id", "name", "type"} (fuer „Chats suchen“, solange der Empfang laeuft)
RUNNING = {"on": False, "err": "", "last": 0}


def init_db():
    q("""CREATE TABLE IF NOT EXISTS tafelpost(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, chat TEXT, mid INTEGER,
         sender TEXT, text TEXT, panels TEXT, read_ts REAL, read_by TEXT, gone INTEGER DEFAULT 0)""")


def _notify():
    import notify
    return notify


def post_panels():
    """Tafeln, die Telegram-Nachrichten anzeigen."""
    import panel
    return [r for r in q("SELECT * FROM panels") if (panel.inner_cfg(r) or {}).get("post")]


def allowed_chats():
    c = _notify().cfg()
    return {str(r.get("to")).strip(): r.get("name") or "" for r in c.get("recipients") or []
            if r.get("type") == "telegram" and str(r.get("to") or "").strip()}


def unread(pid):
    """Ungelesene Nachrichten fuer diese Tafel (aelteste zuerst)."""
    out = []
    for r in q("SELECT * FROM tafelpost WHERE read_ts IS NULL AND gone=0 AND ts>? ORDER BY id",
               (time.time() - KEEP_S,)):
        if pid in json.loads(r["panels"] or "[]"):
            out.append({"id": r["id"], "ts": r["ts"], "from": r["sender"], "text": r["text"]})
    return out


def _tg(method, data):
    n = _notify()
    tok = n.cfg().get("tg_token")
    if not tok:
        raise RuntimeError("Kein Telegram-Bot eingetragen")
    return n._tg_api(tok, method, data, timeout=15)


def _reply(chat, mid, text):
    d = {"chat_id": chat, "text": text}
    if mid:
        d["reply_parameters"] = json.dumps({"message_id": mid, "allow_sending_without_reply": True})
    try:
        _tg("sendMessage", d)
    except Exception as e:
        print("Tafelpost: Antwort an Telegram:", e, flush=True)


def _react(chat, mid, emoji):
    try:
        _tg("setMessageReaction", {"chat_id": chat, "message_id": mid,
                                   "reaction": json.dumps([{"type": "emoji", "emoji": emoji}])})
    except Exception:
        pass                                     # aeltere Bots/Gruppen ohne Reaktionen: egal


def ack(pid, mid_id):
    """„Gelesen“ an einer Tafel: gilt fuer alle Tafeln, Absender bekommt Bescheid."""
    p = q("SELECT name FROM panels WHERE id=?", (pid,), one=True)
    r = q("SELECT * FROM tafelpost WHERE id=?", (mid_id,), one=True)
    if not r or not p or pid not in json.loads(r["panels"] or "[]"):
        raise LookupError("Nachricht unbekannt")
    if r["read_ts"]:
        return {"ok": True, "already": True}
    now = time.time()
    q("UPDATE tafelpost SET read_ts=?, read_by=? WHERE id=? AND read_ts IS NULL", (now, p["name"], mid_id))
    t = now_local().strftime("%H:%M")
    threading.Thread(target=lambda: (_reply(r["chat"], r["mid"], f"✔ Gelesen – {p['name']}, {t} Uhr"),
                                     _react(r["chat"], r["mid"], "👍")), daemon=True).start()
    return {"ok": True}


# ======================= Empfang =======================
def _name(m):
    f = m.get("from") or {}
    return " ".join(x for x in (f.get("first_name"), f.get("last_name")) if x) or f.get("username") or "Telegram"


def _handle(m):
    ch = m.get("chat") or {}
    chat = str(ch.get("id", ""))
    if not chat:
        return
    _seen_chats[chat] = {"id": chat, "type": ch.get("type", ""),
                         "name": ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name"))
                                                             if x) or ch.get("username") or chat}
    try:
        import meshcore
        if meshcore.tg_handle(m):                # Gruppe/Chat mit MeshCore verknuepft: geht ins Funknetz
            return
    except Exception as e:
        print("Tafelpost → MeshCore:", e, flush=True)
    if ch.get("type") in ("group", "supergroup", "channel") and chat not in allowed_chats():
        return                                   # fremde Gruppen: nicht dazwischenreden
    text = (m.get("text") or m.get("caption") or "").strip()
    mid = m.get("message_id")
    if chat not in allowed_chats():
        if text.startswith("/start") or text:
            _reply(chat, mid, f"Dieser Chat ist für die Pagurus Cloud nicht freigegeben. Chat-ID: {chat} – in der "
                              "Cloud unter Einstellungen → Benachrichtigungen als Telegram-Empfänger eintragen.")
        return
    if not text:
        _reply(chat, mid, "Bitte als Text schreiben – Bilder kann die Anzeige noch nicht.")
        return
    cmd = text.split()[0].lower().split("@")[0]
    if cmd in ("/start", "/hilfe", "/help"):
        names = ", ".join(p["name"] for p in post_panels()) or "– noch keine (Tafel-Einstellung „Telegram-Nachrichten "\
                                                                "anzeigen“) –"
        _reply(chat, mid, "Schreib mir einfach eine Nachricht – sie erscheint groß auf: " + names +
               ". Sobald jemand dort „Gelesen“ tippt, bekommst du Bescheid.\n/offen – ungelesene Nachrichten\n"
               "/weg – ungelesene zurückziehen")
        return
    if cmd == "/offen":
        rs = q("SELECT * FROM tafelpost WHERE read_ts IS NULL AND gone=0 AND ts>? ORDER BY id",
               (time.time() - KEEP_S,))
        _reply(chat, mid, "Ungelesen:\n" + "\n".join(f"• {datetime.fromtimestamp(r['ts'], TZ).strftime('%d.%m. %H:%M')} {r['text'][:60]}"
                                                     for r in rs) if rs else "Alles gelesen. ✔")
        return
    if cmd == "/weg":
        n = q("SELECT COUNT(*) AS n FROM tafelpost WHERE read_ts IS NULL AND gone=0", one=True)["n"]
        q("UPDATE tafelpost SET gone=1 WHERE read_ts IS NULL AND gone=0")
        _reply(chat, mid, f"{n} ungelesene Nachricht(en) zurückgezogen." if n else "Nichts offen.")
        return
    ps = post_panels()
    if not ps:
        _reply(chat, mid, "Keine Anzeige eingestellt – in der Cloud bei einer Wandtafel „Telegram-Nachrichten "
                          "anzeigen“ anhaken.")
        return
    qid("INSERT INTO tafelpost(ts, chat, mid, sender, text, panels) VALUES(?,?,?,?,?,?)",
        (time.time(), chat, mid, _name(m)[:60], text[:1000], json.dumps([p["id"] for p in ps])))
    _react(chat, mid, "👀")
    _reply(chat, mid, "📨 Angezeigt auf " + ", ".join(f"„{p['name']}“" for p in ps) + " – warte auf „Gelesen“.")


def _mesh_wants():
    try:
        import meshcore
        return meshcore.tg_wants_shared()
    except Exception:
        return False


def _loop():
    off = 0
    while True:
        tok = _notify().cfg().get("tg_token")
        if not tok or not (post_panels() or _mesh_wants()):
            RUNNING.update(on=False)
            time.sleep(15)
            continue
        RUNNING["on"] = True
        try:
            res = _notify()._tg_api(tok, "getUpdates", {"offset": off, "timeout": 25,
                                                        "allowed_updates": json.dumps(["message"])}, timeout=35) or []
            RUNNING.update(err="", last=time.time())
            for u in res:
                off = max(off, u["update_id"] + 1)
                m = u.get("message")
                if m:
                    try:
                        _handle(m)
                    except Exception as e:
                        print("Tafelpost:", e, flush=True)
        except Exception as e:
            RUNNING["err"] = str(e)
            print("Tafelpost: Telegram-Empfang:", e, flush=True)
            time.sleep(20)


def start():
    init_db()
    threading.Thread(target=_loop, daemon=True).start()
