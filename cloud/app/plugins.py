# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Plugins: Grundversion der Cloud + nachladbare Erweiterungen (Einstellungen → Plugins).

Ein Plugin ist eine Funktion, die nicht jeder braucht und Platz, RAM oder einen eigenen Dienst kostet. Der Code der
Plugins ist klein und gehoert zur Cloud. Installiert werden die Abhaengigkeiten (Bibliotheken im Cloud-Image, eigene
Container, Modelle) und der Schalter in der .env; Loeschen nimmt das wieder weg (auf Wunsch auch die Daten).

Wer schaltet:
- Docker: der Updater-Container (Zugriff auf Docker und die .env). Die Cloud legt data/plugins.request an, der Updater
  aendert die .env, baut/startet/entfernt Container und schreibt data/plugins.log und data/plugins.state.
- ohne Docker (install.sh --native): der Dienst pagurus-cloud-updater (install.sh plugins-apply), gleiche Dateien.
- Windows: die Cloud selbst (daten\\einstellungen.txt), danach Neustart ueber den Starter (start.py).
Der Updater meldet in data/plugins.host, was auf dem Rechner wirklich laeuft (Dienste, Schalter der .env).

Bestehende Installationen: Fehlt ein Schalter in der .env, gilt der bisherige Standard (DEFAULT) – ein Update schaltet
nichts ab. Neuinstallationen (install.sh, Windows-Setup) schreiben ihre Auswahl ausdruecklich in die .env.

Auftrag an den Updater (eine Zeile je Schritt, Werte vorher hier geprueft):
  id <plugin>             action install|remove      env KEY=WERT        build 1 (Cloud-Image neu bauen)
  down <dienst>           file_add|file_del <compose-datei>              profile_add|profile_del <profil>
  up <dienst>             rmimage <image>            purge <pfad in data/>
"""
import ipaddress
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from core import DATA, alert

router = APIRouter()

REQ = DATA / "plugins.request"
RUNNING = DATA / "plugins.running"
STATE = DATA / "plugins.state"
LOG = DATA / "plugins.log"
HOST = DATA / "plugins.host"
WIN_CONF = DATA / "einstellungen.txt"

GROUPS = ["Sprachassistenten", "Kameras", "Geräte und Hersteller", "Netz", "Daten", "Benachrichtigungen"]

# kind: modul = nur Schalter (Python-Code der Cloud) · paket = Bibliotheken im Cloud-Image · dienst = eigener Container
# default: Wert, wenn der Schalter in der .env fehlt (wie in docker-compose.yml) – so bleiben alte Installationen gleich
CATALOG = [
    {"id": "matter", "data_hint": "Kopplung mit Alexa/Google/Apple", "name": "Matter-Bridge", "group": "Sprachassistenten", "kind": "dienst", "flag": "MATTER",
     "default": "1", "service": "matter", "image": "pagurus-matter:latest", "size": "≈ 540 MB", "ram": "≈ 120 MB",
     "platforms": ["docker", "native"], "data": ["matter"],
     "desc": "Alle freigegebenen Geräte in Alexa, Google Home und Apple Home – lokal, ohne Hersteller-Cloud.",
     "note": "Braucht das Host-Netz im selben Netz wie Echo, Nest oder HomePod."},
    {"id": "voice", "data_hint": "Sprachmodelle und Stimmen", "name": "Sprachsteuerung", "group": "Sprachassistenten", "kind": "dienst", "flag": "VOICE",
     "default": "0", "service": "voice", "profile": "voice", "image": "pagurus-voice:latest",
     "size": "≈ 1–2 GB mit Modellen", "ram": "0,5–2 GB", "platforms": ["docker", "native"], "data": ["voice"],
     "desc": "Spracherkennung (Whisper) und Sprachausgabe (Piper), alles lokal, mit Sprach-Satelliten.",
     "fields": [{"key": "WHISPER_MODEL", "label": "Erkennungsmodell", "default": "small",
                 "choices": ["tiny", "base", "small", "medium", "large-v3-turbo"],
                 "hint": "small ≈ 1 GB RAM, medium ≈ 2 GB; tiny/base für Raspberry Pi"}]},
    {"id": "vision", "data_hint": "Modelle, Personen-Fotos und erkannte Bilder", "name": "Erkennung in Kamerabildern", "group": "Kameras", "kind": "paket", "flag": "VISION",
     "default": "1", "size": "≈ 470 MB", "ram": "bis ≈ 400 MB", "platforms": ["docker", "native"], "data": ["vision"],
     "desc": "Gesichter, QR-Codes und Kennzeichen erkennen (OpenCV, ONNX) – für Regeln, Tür und Meldungen."},
    {"id": "zigbee", "data_hint": "Netzschlüssel und angelernte Zigbee-Geräte", "name": "Zigbee", "group": "Geräte und Hersteller", "kind": "dienst", "flag": "ZIGBEE",
     "default": "0", "service": "zigbee", "file": "docker-compose.zigbee.yml", "size": "≈ 200 MB", "ram": "≈ 150 MB",
     "image_env": ("ZIGBEE_IMAGE", "ghcr.io/koenkk/zigbee2mqtt:2.14.4"),
     "platforms": ["docker"], "data": ["zigbee"],
     "desc": "Zigbee-Geräte über Zigbee2MQTT – mit Netz-Koordinator (SLZB-06 …) oder USB-Stick.",
     "fields": [{"key": "ZIGBEE_PORT", "label": "Koordinator im Netz", "default": "", "placeholder": "tcp://192.168.3.50:6638",
                 "hint": "leer lassen bei USB-Stick"},
                {"key": "ZIGBEE_ADAPTER", "label": "Chip des Koordinators", "default": "ember",
                 "choices": ["ember", "zstack", "deconz", "zigate", "zboss"],
                 "hint": "ember = Silabs (SLZB-06M, ZBDongle-E), zstack = TI (SLZB-06, ZBDongle-P)"},
                {"key": "ZIGBEE_USB", "label": "USB-Stick", "default": "", "placeholder": "/dev/serial/by-id/usb-…",
                 "hint": "nur ohne Netz-Koordinator"},
                {"key": "ZIGBEE_CHANNEL", "label": "Funkkanal", "default": "25", "hint": "11–26, nur vor dem ersten Anlernen ändern"}]},
    {"id": "tuya", "name": "Tuya-BLE-Gateway", "group": "Geräte und Hersteller", "kind": "paket", "flag": "TUYA",
     "default": "0", "size": "≈ 40 MB", "ram": "≈ 20 MB", "platforms": ["docker", "native"],
     "desc": "Tuya-Bluetooth-Geräte über das Tuya-Gateway, Schlüssel per Anmeldung mit der Tuya-App."},
    {"id": "rtl433", "name": "Funkfühler 433/868 MHz", "group": "Geräte und Hersteller", "kind": "paket",
     "flag": "RTL433", "default": "1", "size": "≈ 5 MB", "ram": "≈ 10 MB", "platforms": ["docker", "native"],
     "desc": "Wetterstationen und Funkthermometer (rtl_433), z. B. über die RF Bridge mit Direktempfang."},
    {"id": "wiz", "name": "WiZ-Lampen und -Steckdosen", "group": "Geräte und Hersteller", "kind": "modul",
     "flag": "WIZ", "default": "1", "size": "–", "ram": "≈ 2 MB", "platforms": ["docker", "native", "windows"],
     "desc": "WiZ-Geräte lokal per WLAN steuern (UDP 38899), ohne WiZ-Cloud."},
    {"id": "denon", "name": "Denon-/Marantz-Receiver", "group": "Geräte und Hersteller", "kind": "modul",
     "flag": "DENON", "default": "1", "size": "–", "ram": "≈ 2 MB", "platforms": ["docker", "native", "windows"],
     "desc": "AV-Receiver im Netz: Ein/Aus, Lautstärke, Quelle, Klangmodus."},
    {"id": "musik", "name": "Musik-Fernbedienung", "group": "Geräte und Hersteller", "kind": "modul",
     "flag": "MUSIK", "default": "1", "size": "–", "ram": "≈ 3 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Musik aus Navidrome, Internetradio und HEOS-Favoriten auf dem Receiver oder den Tablets abspielen – "
             "bedient vom 7\"-Display (RiffOS Musik) mit Cover, Titel, Lautstärke und Auswahl.",
     "note": "Einrichten unter Multimedia → Musikquellen."},
    {"id": "meshcore", "name": "MeshCore-Proxy (Funknetz)", "group": "Geräte und Hersteller", "kind": "modul",
     "flag": "MESHCORE", "default": "1", "size": "–", "ram": "≈ 2 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Zustände über das MeshCore-Funknetz (LoRa) melden und Befehle von dort empfangen – über einen "
             "Companion-Knoten mit WLAN (TCP), Umfang, Kanal und Kontakte einstellbar.",
     "note": "Einrichten unter Einstellungen → MeshCore."},
    {"id": "tvgruss", "data_hint": "Einstellungen, Bilder und ADB-Schlüssel", "name": "TV-Begrüßung",
     "group": "Geräte und Hersteller", "kind": "modul", "flag": "TVGRUSS", "default": "0", "size": "–", "ram": "≈ 3 MB",
     "platforms": ["docker", "native", "windows"], "data": ["tvgruss"],
     "desc": "Begrüßungsbild für Fernseher (Fire TV mit Fully Kiosk, Google TV): Uhr, Wetter, Termine, Geburtstage, "
             "Müllabfuhr, Feiertage, WLAN-QR und Diashow – TVs per ADB ein-/ausschalten.",
     "note": "Einrichten unter Einstellungen → TV-Begrüßung. TV-Steuerung braucht adb (im Docker-Image enthalten)."},
    {"id": "riffsdr", "data_hint": "Favoriten, Aufnahmen und zwischengespeicherte Listen", "name": "RiffSDR (Funkempfänger für Fernseher und Handy)",
     "group": "Geräte und Hersteller", "kind": "paket", "flag": "RIFFSDR", "default": "0", "size": "≈ 5 MB",
     "ram": "≈ 15 MB", "platforms": ["docker", "native"], "data": ["riffsdr"],
     "desc": "Kurz-, Mittel- und Langwelle, UKW, Flugfunk, Amateurfunk und CB über öffentliche Empfänger (KiwiSDR, OpenWebRX) hören – "
             "mit Wasserfall, S-Meter und Stationsnamen in der App RiffSDR für Google TV und fürs Handy (mit Android Auto).",
     "note": "Braucht Internet (je Hörer rund 0,2 Mbit/s) und die App RiffSDR mit Anmeldung an dieser Cloud."},
    {"id": "riffstream", "data_hint": "Programm und Laufzeiten – die Videos bleiben", "name": "RiffTV (eigenes Fernsehprogramm)",
     "group": "Geräte und Hersteller", "kind": "paket", "flag": "RIFFSTREAM", "default": "0", "size": "≈ 400 MB (ffmpeg)",
     "ram": "≈ 10 MB", "platforms": ["docker", "native"], "data": ["riffstream/state"], "file": "docker-compose.riffstream.yml",
     "desc": "Videos aus einem Ordner laufen als lineares Fernsehprogramm: jeder Unterordner ist ein Sender, alle Fernseher "
             "zeigen dasselbe. Bedient mit der Google-TV-App RiffTV.",
     "note": "Übersicht unter Multimedia → RiffTV. Der Videoordner wird nur gelesen, nie verändert.",
     "fields": [{"key": "RIFFSTREAM_DIR", "label": "Ordner mit den Videos", "default": "", "placeholder": "/mnt/videos",
                 "hint": "auf dem Rechner der Cloud; leer = cloud/data/riffstream/videos"}]},
    {"id": "riffcloud", "name": "RiffCloud (App mit PIN)", "group": "Netz", "kind": "modul", "flag": "RIFFCLOUD",
     "default": "0", "size": "–", "ram": "≈ 1 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Zugang für die Haupt-App RiffCloud auf Handy und Google TV: Gerät einmal koppeln, danach reicht die PIN. "
             "Die Cloud prüft die PIN, sperrt nach Fehlversuchen und zeigt alle gekoppelten Geräte.",
     "note": "Einrichten unter Einstellungen → RiffCloud."},
    {"id": "omada", "name": "Omada (WLAN und Netzwerk)", "group": "Netz", "kind": "modul", "flag": "OMADA",
     "default": "0", "size": "–", "ram": "≈ 3 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Access Points, Switches und Router vom TP-Link-Omada-Controller: Zustand, Auslastung, welches Gerät an "
             "welchem Access Point hängt, Meldung bei Ausfall. WLAN, PoE-Ports und Neustarts schalten, Geräte sperren.",
     "note": "Einrichten unter Einstellungen → Omada. Braucht einen Open-API-Zugang aus dem Controller."},
    {"id": "fritz", "name": "FRITZ!DECT", "group": "Geräte und Hersteller", "kind": "modul", "flag": "FRITZ",
     "default": "1", "size": "–", "ram": "≈ 2 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Steckdosen, Heizkörperregler und Fühler über die FRITZ!Box."},
    {"id": "victron", "name": "Victron per Bluetooth", "group": "Geräte und Hersteller", "kind": "modul",
     "flag": "VICTRON", "default": "1", "size": "–", "ram": "≈ 2 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Batterie, Solar und Ladegeräte von Victron (Instant Readout), Empfang über Shelly Gen2+."},
    {"id": "dhcp", "data_hint": "Leases, Reservierungen, Filterlisten", "name": "DHCP + DNS", "group": "Netz", "kind": "dienst", "flag": "DHCP", "default": "0",
     "service": "dhcp", "file": "docker-compose.dhcp.yml", "image": "pagurus-dhcp:latest", "size": "≈ 60 MB",
     "ram": "≈ 25 MB", "platforms": ["docker", "native"], "data": ["net"],
     "desc": "Die Cloud vergibt Adressen und Namen für die Geräte – eigener Dienst direkt im Gerätenetz.",
     "note": "Braucht eine Netzwerkkarte im Gerätenetz und eine freie feste Adresse für den Dienst.",
     "fields": [{"key": "DHCP_PARENT", "label": "Netzwerkkarte im Gerätenetz", "default": "eth1", "docker": True},
                {"key": "DHCP_IP", "label": "Adresse des Dienstes", "default": "", "placeholder": "192.168.3.3",
                 "docker": True, "hint": "frei und außerhalb jedes Bereichs"},
                {"key": "DHCP_SUBNET", "label": "Netz", "default": "", "placeholder": "192.168.3.0/24", "docker": True},
                {"key": "DHCP_GATEWAY", "label": "Router", "default": "", "placeholder": "192.168.3.1", "docker": True}]},
    {"id": "dnsfilter", "data_hint": "geladene Filterlisten und Statistik", "name": "Werbefilter (DNS)", "group": "Netz",
     "kind": "modul", "flag": "DNSFILTER", "default": "1", "requires": ["dhcp"], "size": "≈ 5–10 MB (Listen)",
     "ram": "≈ 5 MB im DNS-Dienst", "platforms": ["docker", "native"],
     "drop": ["net/filter.json"],          # immer weg beim Loeschen: ohne filter.json filtert der DNS-Dienst nicht
     "data": ["net/filter", "net/filter_state.json", "net/filter_stats.json"],
     "desc": "Sperrt Werbung, Tracker und Schadseiten im DNS für alle Geräte – wie AdGuard Home, mit Filterlisten, "
             "eigenen Regeln und Ausnahmen je Gerät oder Netz.",
     "note": "Wirkt bei Geräten, die den DNS der Cloud bekommen. Eingeschaltet wird er unter Einstellungen → Werbefilter."},
    {"id": "wg", "data_hint": "Server-Schlüssel, Konfiguration und Zustand", "name": "VPN (WireGuard, BETA)",
     "group": "Netz", "kind": "dienst", "flag": "WG", "default": "0", "service": "wg",
     "file": "docker-compose.wg.yml", "image": "pagurus-wg:latest", "size": "≈ 25 MB", "ram": "≈ 10 MB",
     "platforms": ["docker"], "data": ["wg"],
     "desc": "Eigener VPN-Server: von unterwegs ins Heimnetz, Clients mit QR-Code fürs Handy oder .conf für den PC.",
     "note": "BETA. Am Internet-Router UDP 51820 auf diesen Rechner weiterleiten. Einrichten unter Einstellungen → VPN."},
    {"id": "upnp", "data_hint": "Freigaben und Konfiguration", "name": "UPnP-Portfreigaben (BETA)", "group": "Netz",
     "kind": "dienst", "flag": "UPNP", "default": "0", "service": "upnp", "file": "docker-compose.upnp.yml",
     "image": "pagurus-upnp:latest", "size": "≈ 15 MB", "ram": "≈ 5 MB", "platforms": ["docker"], "data": ["upnp"],
     "desc": "UPnP-IGD (miniupnpd) für ein eigenes LAN/VLAN, für das die Cloud der Router ist: Geräte dort dürfen "
             "Ports im erlaubten Bereich freigeben.",
     "note": "BETA. Braucht eine LAN-/VLAN-Schnittstelle der Cloud – ohne startet der Dienst nicht. "
             "Einrichten unter Einstellungen → UPnP."},
    {"id": "drucker", "data_hint": "Warteschlangen, Treiber und wartende Aufträge", "name": "Drucker (Warteschlange)",
     "group": "Geräte und Hersteller", "kind": "dienst", "flag": "DRUCKER", "default": "0", "service": "drucker",
     "file": "docker-compose.drucker.yml", "image": "pagurus-drucker:latest", "size": "≈ 330 MB", "ram": "≈ 30 MB",
     "platforms": ["docker"], "data": ["drucker"],
     "desc": "Druckwarteschlange (CUPS) vor den Netzwerkdruckern: Aufträge warten, bis der Drucker wach und "
             "erreichbar ist, AirPrint für iPhone/Mac, Zustand, Toner und Störungen in der Cloud mit Meldung.",
     "note": "Läuft im Host-Netz (Port 631). Drucker eintragen unter Einstellungen → Drucker.",
     "fields": [{"key": "DRUCKER_HOSTNAME", "label": "Name im Netz", "default": "RiffOS",
                 "hint": "AirPrint zeigt „<Drucker> @ <Name>“, Adresse <Name>.local"}]},
    {"id": "telefon", "data_hint": "Aufnahmen und Ansagen", "name": "Telefon (Telefonanlage, Anrufbeantworter)",
     "group": "Geräte und Hersteller", "kind": "dienst", "flag": "TELEFON", "default": "0", "service": "telefon",
     "file": "docker-compose.telefon.yml", "image": "pagurus-telefon:latest", "size": "≈ 90 MB", "ram": "≈ 50 MB",
     "platforms": ["docker"], "data": ["telefon"],
     "desc": "Telefonanlage mit Asterisk: SIP-Konten für eigene Telefone, Rufnummern und Anrufbeantworter. Die Cloud meldet sich selbst beim Telefonanbieter an (SIP-Konto), dazu "
             "Ansage oder Telefonassistent, Aufnahme, Anrufliste und Meldung mit Aufnahme und Text.",
     "note": "SIP-Konto eintragen unter Einstellungen → Telefon. Nachrichten als Text brauchen das Plugin "
             "Sprachsteuerung."},
    {"id": "anwesenheit", "name": "Anwesenheit", "group": "Daten", "kind": "modul", "flag": "ANWESENHEIT",
     "default": "1", "size": "–", "ram": "≈ 3 MB", "platforms": ["docker", "native", "windows"],
     "desc": "Wer ist zuhause: WLAN (Omada), Ping, Bluetooth, Gesicht oder Adresse – als Auslöser in Regeln."},
    {"id": "history", "data_hint": "gespeicherter Verlauf", "name": "Verlauf", "group": "Daten", "kind": "modul", "flag": "HISTORY", "default": "1",
     "size": "≈ 30–40 MB pro Jahr", "ram": "≈ 5 MB", "platforms": ["docker", "native", "windows"],
     "data": ["history.db", "history.db-wal", "history.db-shm"],
     "desc": "Messwerte und Zustände langfristig speichern, Reiter Verlauf mit Diagrammen."},
    {"id": "ntfy", "name": "Eigener Push-Server (ntfy)", "group": "Benachrichtigungen", "kind": "dienst",
     "flag": "NTFY", "default": "0", "service": "ntfy", "profile": "ntfy", "image": "binwiederhier/ntfy",
     "size": "≈ 40 MB", "ram": "≈ 15 MB", "platforms": ["docker"],
     "desc": "Push-Nachrichten aufs Handy ohne fremden Dienst – Adresse http://<IP>:8090/<thema> in der ntfy-App."},
]
BY_ID = {p["id"]: p for p in CATALOG}
# Plugins, die erst mit einem anderen funktionieren (id -> benoetigt)
for _p in CATALOG:
    _p.setdefault("requires", [])
    _p.setdefault("fields", [])
    _p.setdefault("data", [])

OFF = ("0", "false", "no", "nein", "off", "aus", "")
_lock = threading.Lock()
_BOOT = time.time()                     # Windows: Auftrag „restart“ von vor diesem Start ist damit erledigt


def platform():
    p = os.environ.get("PAGURUS_PLATFORM", "").strip().lower()
    if p:
        return p
    return "docker" if Path("/.dockerenv").exists() else "native"


def flag_on(p, env=None):
    env = os.environ if env is None else env
    v = env.get(p["flag"])
    if v is None:
        v = p["default"]
    return str(v).strip().lower() not in OFF


_host = {"t": 0, "d": {}}


def host():
    """Bericht des Updaters: {"v":1,"mode":..,"ts":..,"services":{name: state},"env":{KEY: WERT}}"""
    if time.time() - _host["t"] > 5:
        try:
            h = json.loads(HOST.read_text())
            _host["d"] = h if isinstance(h, dict) else {}
        except Exception:
            _host["d"] = {}
        _host["t"] = time.time()
    return _host["d"]


def _libs_ok(pid):
    try:
        if pid == "vision":
            import vision
            return vision._cv2() is not None
        if pid == "tuya":
            import addon_tuya
            return bool(addon_tuya.AVAILABLE)
        if pid == "rtl433":
            import rtl433
            return bool(rtl433.BIN)
        if pid == "riffstream":
            import riffstream
            return bool(riffstream.ffbin("ffprobe"))
    except Exception:
        return False
    return True


def installed(pid):
    """Ist das Plugin hier eingeschaltet? (fuer Oberflaeche und Module)"""
    p = BY_ID[pid]
    on = flag_on(p)
    if p["kind"] == "paket" and p["flag"] not in os.environ:
        on = _libs_ok(pid)                                       # alter Stand ohne Schalter: was im Image ist
    if p["kind"] == "dienst" and not on:
        svc = (host().get("services") or {}).get(p.get("service"))
        on = svc in ("running", "restarting", "created")         # z. B. ntfy per Profil ohne Schalter
    if on and p["requires"]:
        on = all(installed(r) for r in p["requires"])            # Werbefilter ohne DHCP + DNS: nicht da
    return on


def flags():
    """Fuer /api/info: welche Plugins da sind (Oberflaeche blendet den Rest aus). Erkennung und Tuya nur, wenn ihre
    Bibliotheken auch wirklich geladen werden koennen."""
    return {p["id"]: installed(p["id"]) and (p["id"] not in ("vision", "tuya") or _libs_ok(p["id"])) for p in CATALOG}


def manager():
    """Wer Plugins installieren kann: updater | self | none (+ Grund)."""
    pf = platform()
    if pf == "windows":
        return "self", ""
    try:
        alive = time.time() - float((DATA / "updater.alive").read_text()) < 120
    except Exception:
        alive = False
    if not alive:
        return "none", ("Der Updater läuft nicht – Plugins lassen sich nur mit laufendem Updater installieren "
                        "(Docker: Dienst updater in docker-compose.yml, ohne Docker: pagurus-cloud-updater).")
    if int(host().get("v") or 0) < 1:
        return "none", "Der Updater ist noch die alte Fassung – nach dem nächsten Cloud-Update geht es."
    return "updater", ""


def job():
    """Laufender oder letzter Auftrag (aus data/plugins.state)."""
    st = {}
    try:
        for line in STATE.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                st[k.strip()] = v.strip()
    except Exception:
        pass
    if REQ.exists():
        try:
            pid = REQ.read_text().split("\n", 1)[0].split(" ", 1)[1].strip()
        except Exception:
            pid = ""
        return {"id": pid, "state": "wartet", "ts": REQ.stat().st_mtime}
    if RUNNING.exists() and st.get("state") != "running":
        st["state"] = "running"
    if st:
        try:
            st["ts"] = float(st.get("ts") or 0)
        except ValueError:
            st["ts"] = 0
        if st.get("state") == "restart" and st["ts"] < _BOOT:
            st["state"] = "ok"
    return st or None


def busy():
    j = job()
    return bool(j and j.get("state") in ("wartet", "running"))


def log_tail(n=60):
    try:
        return "\n".join(LOG.read_text(errors="replace").splitlines()[-n:])
    except Exception:
        return ""


# ======================= Werte pruefen =======================
_SAFE = re.compile(r"^[A-Za-z0-9_./:,@+\-]*$")


def _check_field(pid, f, v):
    v = str(v or "").strip()
    k = f["key"]
    if not _SAFE.match(v) or len(v) > 200:
        raise HTTPException(400, f"{f['label']}: unerlaubte Zeichen")
    if f.get("choices") and v and v not in f["choices"]:
        raise HTTPException(400, f"{f['label']}: {v} gibt es nicht")
    try:
        if k in ("DHCP_IP", "DHCP_GATEWAY") and v:
            ipaddress.IPv4Address(v)
        if k == "DHCP_SUBNET" and v:
            ipaddress.IPv4Network(v, strict=False)
        if k == "ZIGBEE_CHANNEL" and v and not 11 <= int(v) <= 26:
            raise ValueError
    except ValueError:
        raise HTTPException(400, f"{f['label']}: {v} ist ungültig")
    if k == "DHCP_PARENT" and v and not re.match(r"^[A-Za-z0-9_.\-]{1,15}$", v):
        raise HTTPException(400, f"{f['label']}: {v} ist kein Name einer Netzwerkkarte")
    if k == "ZIGBEE_PORT" and v and not re.match(r"^tcp://[A-Za-z0-9.\-]+:\d{1,5}$", v):
        raise HTTPException(400, "Koordinator im Netz: Form tcp://IP:6638")
    if k == "DRUCKER_HOSTNAME" and v and not re.match(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$", v):
        raise HTTPException(400, "Name im Netz: Buchstaben, Ziffern und Bindestrich")
    if k == "RIFFSTREAM_DIR" and v and (not v.startswith("/") or ".." in v or ":" in v or v.rstrip("/") == ""):
        raise HTTPException(400, "Ordner mit den Videos: vollständiger Pfad, z. B. /mnt/videos")
    if k == "ZIGBEE_USB" and v and not v.startswith("/dev/"):
        raise HTTPException(400, "USB-Stick: Pfad unter /dev/ angeben")
    return v


def _values(p, given, pf):
    vals = {}
    for f in p["fields"]:
        if f.get("docker") and pf != "docker":
            continue
        v = _check_field(p["id"], f, given.get(f["key"], f.get("default", "")))
        vals[f["key"]] = v
    if p["id"] == "dhcp" and pf == "docker":
        if not vals.get("DHCP_IP") or not vals.get("DHCP_SUBNET") or not vals.get("DHCP_GATEWAY"):
            raise HTTPException(400, "Adresse des Dienstes, Netz und Router angeben")
        net = ipaddress.IPv4Network(vals["DHCP_SUBNET"], strict=False)
        if ipaddress.IPv4Address(vals["DHCP_IP"]) not in net or ipaddress.IPv4Address(vals["DHCP_GATEWAY"]) not in net:
            raise HTTPException(400, "Adresse des Dienstes und Router müssen im angegebenen Netz liegen")
    if p["id"] == "zigbee" and not vals.get("ZIGBEE_PORT") and not vals.get("ZIGBEE_USB"):
        raise HTTPException(400, "Koordinator im Netz oder USB-Stick angeben")
    return vals


# ======================= Auftrag bauen =======================
def plan(pid, action, given=None, purge=False, pf=None):
    """Schritte fuer den Updater (Liste von (Befehl, Argument))."""
    p = BY_ID[pid]
    pf = pf or platform()
    steps = [("id", pid), ("action", action)]
    if action == "install":
        vals = _values(p, given or {}, pf)
        steps.append(("env", f"{p['flag']}=1"))
        steps += [("env", f"{k}={v}") for k, v in vals.items()]
        if p.get("file"):
            steps.append(("file_add", p["file"]))
        if p["id"] == "zigbee":                    # USB-Stick: Zusatzdatei nach docker-compose.zigbee.yml
            steps.append(("file_add" if vals.get("ZIGBEE_USB") else "file_del", "docker-compose.zigbee-usb.yml"))
        if p.get("profile"):
            steps.append(("profile_add", p["profile"]))
        if p["kind"] == "paket":
            steps.append(("build", "1"))
        if p.get("service"):
            steps.append(("up", p["service"]))
            if p.get("image") and p["image"].startswith("pagurus-"):
                steps.append(("undo_image", p["image"]))      # nur bei Fehler: selbst gebautes Image wieder weg
    else:
        if p.get("service"):
            steps.append(("down", p["service"]))
        steps.append(("env", f"{p['flag']}=0"))
        if p.get("file"):
            steps.append(("file_del", p["file"]))
        if p["id"] == "zigbee":
            steps.append(("file_del", "docker-compose.zigbee-usb.yml"))
        if p["id"] == "dhcp":                      # zweites Bein (weiteres Netz) haengt am Dienst dhcp
            steps.append(("file_del", "docker-compose.dhcp2.yml"))
        if p.get("profile"):
            steps.append(("profile_del", p["profile"]))
        if p["kind"] == "paket":
            steps.append(("build", "1"))
        img = p.get("image")
        if p.get("image_env"):
            k, d = p["image_env"]
            img = (host().get("env") or {}).get(k) or d
        if img:
            steps.append(("rmimage", img))
        steps += [("purge", d) for d in p.get("drop", [])]
        if purge:
            steps += [("purge", d) for d in p["data"]]
    for cmd, arg in steps:                         # letzte Sicherung gegen kaputte Zeilen
        if "\n" in arg or "\r" in arg or not _SAFE.match(arg.replace("=", "", 1)):
            raise HTTPException(400, f"ungültiger Wert: {arg}")
    return steps


def _write_request(steps, user):
    txt = "".join(f"{c} {a}\n" for c, a in steps) + f"by {re.sub(r'[^A-Za-z0-9_.@-]', '', user or 'admin')}\n"
    tmp = REQ.with_suffix(".tmp")
    tmp.write_text(txt)
    tmp.replace(REQ)


# ======================= Windows: selbst schalten =======================
def _win_apply(pid, action):
    p = BY_ID[pid]
    lines = WIN_CONF.read_text(encoding="utf-8").splitlines() if WIN_CONF.exists() else []
    val = "1" if action == "install" else "0"
    out, done = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == p["flag"]:
            if not done:
                out.append(f"{p['flag']}={val}")
                done = True
            continue
        out.append(line)
    if not done:
        out += [f"# Plugin {p['name']} (1 = installiert, 0 = entfernt)", f"{p['flag']}={val}"]
    WIN_CONF.write_text("\n".join(out) + "\n", encoding="utf-8")
    STATE.write_text(f"id={pid}\naction={action}\nstate=restart\nts={time.time()}\n")
    LOG.write_text(f"== {time.strftime('%d.%m.%Y %H:%M:%S')} {p['name']}: "
                   f"{'installiert' if val == '1' else 'entfernt'} – wirkt nach dem Neustart der Cloud\n")


def win_restart():
    host_mod = sys.modules.get("pagurus_host")
    if not host_mod or not hasattr(host_mod, "restart"):
        raise HTTPException(409, "Neustart von hier aus nicht möglich – Pagurus Cloud bitte selbst neu starten")
    threading.Timer(1.0, host_mod.restart).start()


# ======================= API =======================
def need(request, role):
    order = {"viewer": 0, "user": 1, "admin": 2}
    if order.get(request.state.user["role"], -1) < order[role]:
        raise HTTPException(403, "Keine Berechtigung")


def _view(p, pf, h):
    hs = (h.get("services") or {})
    on = installed(p["id"])
    d = {k: p.get(k) for k in ("id", "name", "group", "kind", "desc", "note", "size", "ram", "requires")}
    d["installed"] = on
    d["has_data"] = bool(p["data"])
    d["data_hint"] = p.get("data_hint", "")
    d["available"] = pf in p["platforms"]
    d["platforms"] = p["platforms"]
    d["service_state"] = hs.get(p.get("service")) if p.get("service") else None
    d["problem"] = ""
    if on and p["kind"] == "paket" and not _libs_ok(p["id"]):
        d["problem"] = "Bibliotheken fehlen – noch einmal installieren"
    elif on and p.get("service") and pf in ("docker", "native") and hs and d["service_state"] not in (
            "running", "restarting", "active", "activating"):
        d["problem"] = f"Dienst {p['service']} läuft nicht ({d['service_state'] or 'fehlt'})"
    env = h.get("env") or {}
    d["fields"] = [dict(f, value=env.get(f["key"], f.get("default", ""))) for f in p["fields"]
                   if not (f.get("docker") and pf != "docker")]
    return d


@router.get("/api/plugins")
def api_list(request: Request):
    need(request, "admin")
    pf = platform()
    h = host()
    mgr, why = manager()
    return {"platform": pf, "manager": mgr, "why": why, "groups": GROUPS, "job": job(), "busy": busy(),
            "log": log_tail(), "plugins": [_view(p, pf, h) for p in CATALOG]}


@router.get("/api/plugins/log")
def api_log(request: Request):
    need(request, "admin")
    return {"log": log_tail(400), "job": job()}


@router.post("/api/plugins/{pid}")
async def api_change(pid: str, request: Request):
    need(request, "admin")
    if pid not in BY_ID:
        raise HTTPException(404, "Plugin unbekannt")
    d = await request.json()
    action = d.get("action")
    if action not in ("install", "remove"):
        raise HTTPException(400, "action: install oder remove")
    p, pf = BY_ID[pid], platform()
    if pf not in p["platforms"]:
        raise HTTPException(409, f"{p['name']} gibt es hier nicht (nur {', '.join(p['platforms'])})")
    for r in p["requires"]:
        if action == "install" and not installed(r):
            raise HTTPException(409, f"Erst {BY_ID[r]['name']} installieren")
    if action == "remove":
        dep = [q["name"] for q in CATALOG if pid in q["requires"] and installed(q["id"])]
        if dep:
            raise HTTPException(409, f"Wird noch gebraucht von: {', '.join(dep)} – das zuerst löschen")
    mgr, why = manager()
    with _lock:
        if mgr == "self":
            _win_apply(pid, action)
            alert("cloud", "plugin", f"Plugin {p['name']} {'installiert' if action == 'install' else 'entfernt'}"
                  " – Neustart nötig", push=False)
            return {"ok": True, "restart": True, "job": job()}
        if mgr != "updater":
            raise HTTPException(409, why)
        if busy() or (DATA / "update.request").exists():
            raise HTTPException(409, "Es läuft schon ein Auftrag – bitte warten")
        steps = plan(pid, action, d.get("values") or {}, bool(d.get("purge")), pf)
        _write_request(steps, request.state.user.get("name"))
    alert("cloud", "plugin", f"Plugin {p['name']}: {'Installation' if action == 'install' else 'Entfernen'} gestartet",
          push=False)
    return {"ok": True, "job": job()}


@router.post("/api/plugins-cancel")
def api_cancel(request: Request):
    need(request, "admin")
    with _lock:
        if not REQ.exists():
            raise HTTPException(409, "Kein wartender Auftrag")
        REQ.unlink()
    return {"ok": True}


@router.post("/api/plugins-restart")
def api_restart(request: Request):
    need(request, "admin")
    if platform() != "windows":
        raise HTTPException(409, "Neustart übernimmt der Updater")
    win_restart()
    return {"ok": True}
