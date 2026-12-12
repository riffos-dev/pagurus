#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Klingeltaster am Raspberry Pi der Aussenstelle -> Pagurus Cloud.

Jeder Taster liegt zwischen einem GPIO und GND (interner Pull-up). Beim Druecken ruft der Pi die Klingel-Adresse
der Cloud auf (Kameras -> Klingel -> Bearbeiten -> „URL-Aufruf“, /hook/ring/<schluessel>). Die Cloud macht den
Rest: Gong und Bild auf den Stationen, Push, „Bitte warten“ auf der Aussenstelle.

Einstellungen: /etc/pagurus-aussen.json
  {"buttons": [{"gpio": 17, "name": "Wohnung oben", "url": "http://192.168.4.102:8080/hook/ring/…"}, …],
   "bounce_ms": 60, "hold_ms": 40}
Test ohne Taster:  python3 klingel.py --test 0   (loest Taster 0 einmal aus)
"""
import json
import socket
import os
import sys
import threading
import time
import urllib.request

CONF = os.environ.get("PAGURUS_AUSSEN_CONF", "/etc/pagurus-aussen.json")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def melden(b):
    """Klingel-Adresse aufrufen, bei Netzfehler bis zu 5× wiederholen (Klingeln soll nicht verloren gehen)."""
    for n in range(5):
        try:
            req = urllib.request.Request(b["url"], data=b"", method="POST")
            with urllib.request.urlopen(req, timeout=5) as r:
                log(f"Klingel {b.get('name') or b['gpio']}: Cloud {r.status}")
                return True
        except Exception as e:
            log(f"Klingel {b.get('name') or b['gpio']}: Fehler {e} (Versuch {n + 1})")
            time.sleep(1 + n)
    return False


def main():
    with open(CONF, encoding="utf-8") as f:
        cfg = json.load(f)
    buttons = [b for b in cfg.get("buttons") or [] if b.get("url") and b.get("gpio") is not None]
    if len(sys.argv) >= 3 and sys.argv[1] == "--test":
        return 0 if melden(buttons[int(sys.argv[2])]) else 1
    if not buttons:
        log("Keine Taster in", CONF, "– nichts zu tun")
        while True:
            time.sleep(3600)
    from gpiozero import Button                       # Pi 4 und Pi 5 (lgpio)
    bounce = max(10, int(cfg.get("bounce_ms") or 60)) / 1000
    hold = max(0, int(cfg.get("hold_ms") or 40)) / 1000
    keep = []
    for b in buttons:
        btn = Button(int(b["gpio"]), pull_up=True, bounce_time=bounce)

        def pressed(b=b, btn=btn):
            if hold:                                   # Stoerimpulse auf langen Leitungen ignorieren
                time.sleep(hold)
                if not btn.is_pressed:
                    return
            threading.Thread(target=melden, args=(b,), daemon=True).start()
            try:                                       # Gong am Lautsprecher draussen (sprech.py)
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"PGT", ("127.0.0.1", 7070))
            except OSError:
                pass

        btn.when_pressed = pressed
        keep.append(btn)
        log(f"Taster GPIO{b['gpio']} = {b.get('name') or '?'}")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    sys.exit(main())
