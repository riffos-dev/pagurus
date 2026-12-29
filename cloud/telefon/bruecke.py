#!/usr/bin/python3 -IS
# SPDX-License-Identifier: GPL-3.0-or-later
"""EAGI-Bruecke: Asterisk startet sie je Anruf. Sie reicht Steuerung (0, 1) und den Ton des Anrufers (3) an den
Telefondienst weiter und bleibt liegen, bis der Dienst fertig ist. Auflegen meldet Asterisk per SIGHUP."""
import signal
import socket

s = socket.socket(socket.AF_UNIX)
s.connect("/run/pagurus/agi.sock")
signal.signal(signal.SIGHUP, lambda *_: s.send(b"H"))
socket.send_fds(s, [b"A"], [0, 1, 3])
while True:
    try:
        if not s.recv(1):
            break
    except InterruptedError:
        pass
    except OSError:
        break
