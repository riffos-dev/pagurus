"""Geraete hinter einem Shelly-Range-Extender: Adresse fuer „Geraet oeffnen“.

Ein Shelly Gen2+ mit eingeschaltetem Range-Extender spannt ein eigenes WLAN auf (192.168.33.x, 192.168.34.x …) und
leitet fuer jedes Geraet darin einen Port weiter (mport). Von aussen ist das Geraet nur ueber <IP des Extenders>:<mport>
erreichbar, seine eigene IP fuehrt ins Leere. Die Cloud fragt darum regelmaessig WiFi.ListAPClients bei allen
Shelly Gen2+ ab und merkt sich je MAC die Weiterleitungsadresse. Der Port kann sich nach einem Neustart aendern,
deshalb wird die Liste laufend erneuert und nur im Speicher gehalten.

APCLIENTS=0 schaltet die Abfrage ab.
"""
import os
import threading
import time

from core import q
import shellyws

ENABLED = os.environ.get("APCLIENTS", "1") != "0"
INTERVAL = 300                # Sekunden zwischen zwei Runden
FIRST = 45                    # erste Runde kurz nach dem Start
KEEP = 3 * INTERVAL           # Eintrag gilt noch, wenn eine Runde fehlschlaegt

BUS = None
MAP = {}                      # MAC (12 hex, gross) -> {via, host, port, ip, ts}
NO_AP = {}                    # Geraet -> Zeitpunkt, bis zu dem es nicht mehr gefragt wird (kein Range-Extender)
_lock = threading.Lock()


def norm_mac(m):
    return "".join(c for c in str(m or "") if c.isalnum()).upper()


def _candidates():
    rows = q("SELECT * FROM devices WHERE online=1 AND hidden=0")
    return [r for r in rows if "~" not in r["id"] and shellyws.SHELLY_ID.match(r["id"])
            and (r["gen"] or 0) >= 2 and r["ip"] and not shellyws.sleepy(r["id"], r["comp"])]


def scan_once():
    now = time.time()
    found = {}
    for r in _candidates():
        if NO_AP.get(r["id"], 0) > now:
            continue
        try:
            res = BUS.rpc(r["id"], "WiFi.ListAPClients", timeout=5)
        except Exception as e:
            if "404" in str(e) or "-114" in str(e) or "not found" in str(e).lower():
                NO_AP[r["id"]] = now + 6 * 3600          # Geraet kennt die Methode nicht
            continue
        cl = (res or {}).get("ap_clients") if isinstance(res, dict) else None
        if not cl:
            NO_AP[r["id"]] = now + 2 * INTERVAL            # kein Extender/keine Clients: seltener fragen
            continue
        for c in cl:
            mac, port = norm_mac(c.get("mac")), c.get("mport")
            if len(mac) == 12 and port:
                found[mac] = {"via": r["id"], "host": r["ip"], "port": int(port), "ip": c.get("ip"), "ts": now}
    with _lock:
        for mac, v in list(MAP.items()):
            if mac not in found and now - v["ts"] > KEEP:
                del MAP[mac]
        MAP.update(found)


def lookup(mac):
    """Weiterleitung fuer ein Geraet: {'url', 'via', 'ip'} oder None."""
    with _lock:
        v = MAP.get(norm_mac(mac))
    if not v:
        return None
    return {"url": f"http://{v['host']}:{v['port']}/", "via": v["via"], "ip": v["ip"]}


def _loop():
    time.sleep(FIRST)
    while True:
        try:
            scan_once()
        except Exception as e:
            print("AP-Clients:", e, flush=True)
        time.sleep(INTERVAL)


def start(bus):
    global BUS
    BUS = bus
    if ENABLED:
        threading.Thread(target=_loop, daemon=True, name="apclients").start()
