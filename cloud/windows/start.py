# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Pagurus Cloud fuer Windows – Starter ohne Docker.

Startet den mitgelieferten MQTT-Broker (Mosquitto) und die Cloud (Python, eingebettet) aus diesem Ordner.
Einstellungen und Daten liegen in daten\\ (einstellungen.txt, cloud.db, Broker-Daten).

  start.py              starten (beim ersten Mal fragt er die Einstellungen ab)
  start.py --setup      Einstellungen neu abfragen
  start.py --auto       ohne Fragen (Standardwerte, Demo an) – z. B. fuer Tests
  start.py --no-browser Browser nicht oeffnen

Plugins: Schalter wie WIZ=0/1 in einstellungen.txt (fehlt einer, gilt der Standard = an). Das Setup schreibt die
Auswahl der Erstinstallation nach daten\\plugins-auswahl.txt, der erste Start uebernimmt sie. Einstellungen →
Plugins in der Oberflaeche schreibt einstellungen.txt und startet die Cloud ueber pagurus_host.restart() neu.
"""
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import types
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
MOSQ = ROOT / "mosquitto"
DATA = ROOT / "daten"
CONF = DATA / "einstellungen.txt"
CHOICE = DATA / "plugins-auswahl.txt"      # vom Setup (Erstinstallation)
WIN = os.name == "nt"
# Plugins, die es unter Windows gibt (nur Schalter, keine eigenen Dienste) – wie app/plugins.py (platforms windows)
PLUGIN_FLAGS = {"WIZ": "WiZ-Lampen und -Steckdosen", "DENON": "Denon-/Marantz-Receiver", "MUSIK": "Musik-Fernbedienung",
                "MESHCORE": "MeshCore-Proxy", "TVGRUSS": "TV-Begrüßung", "RIFFCLOUD": "RiffCloud (App mit PIN)",
                "OMADA": "Omada (WLAN und Netzwerk)", "FRITZ": "FRITZ!DECT",
                "VICTRON": "Victron per Bluetooth", "ANWESENHEIT": "Anwesenheit", "HISTORY": "Verlauf"}
RESTART = 3                                # Rueckgabewert der Cloud: bitte neu starten

DEFAULTS = {
    "CLOUD_PASSWORD": "",
    "MQTT_USER": "hermit",
    "MQTT_PASS": "",
    "WEB_PORT": "8080",
    "MQTT_PORT": "1883",
    "DEMO": "1",
    "PUBLIC_BROKER": "",
    "TZ": "Europe/Berlin",
    "BROWSER": "1",
}
HELP = {
    "CLOUD_PASSWORD": "Passwort der Weboberflaeche (Benutzer admin), leer = ohne Anmeldung",
    "MQTT_USER": "Benutzer fuer Geraete am MQTT-Broker",
    "MQTT_PASS": "Passwort fuer Geraete am MQTT-Broker",
    "WEB_PORT": "Port der Weboberflaeche",
    "MQTT_PORT": "Port des MQTT-Brokers",
    "DEMO": "1 = simulierte Demo-Geraete, 0 = aus",
    "PUBLIC_BROKER": "IP, die Geraeten als Broker genannt wird (leer = automatisch)",
    "TZ": "Zeitzone",
    "BROWSER": "1 = Browser beim Start oeffnen",
}


def say(*a):
    print(*a, flush=True)


def _read_kv(path, c):
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            c[k.strip()] = v.strip()


def read_conf():
    c = dict(DEFAULTS)
    if CONF.exists():
        _read_kv(CONF, c)
    elif CHOICE.exists():                  # Erstinstallation mit Auswahl aus dem Setup
        _read_kv(CHOICE, c)
    return c


def write_conf(c):
    DATA.mkdir(exist_ok=True)
    lines = ["# Pagurus Cloud fuer Windows – Einstellungen (mit Editor aenderbar, danach neu starten)"]
    for k in DEFAULTS:
        lines += [f"# {HELP[k]}", f"{k}={c.get(k, '')}"]
    for k, name in PLUGIN_FLAGS.items():
        if k in c:
            lines += [f"# Plugin {name} (1 = installiert, 0 = entfernt)", f"{k}={c[k]}"]
    CONF.write_text("\n".join(lines) + "\n", encoding="utf-8")
    CHOICE.unlink(missing_ok=True)


def ask(prompt, default):
    try:
        v = input(f"{prompt} [{default}]: ").strip()
    except EOFError:
        v = ""
    return v or default


def yes(prompt, default=True):
    v = ask(prompt + " (j/n)", "j" if default else "n").lower()
    return v.startswith(("j", "y", "1"))


def setup(c, auto=False):
    if not c.get("MQTT_PASS"):
        c["MQTT_PASS"] = secrets.token_urlsafe(9)
    if auto:
        write_conf(c)
        return c
    say("\n=== Pagurus Cloud – Einrichtung ===")
    say("Enter uebernimmt den Wert in Klammern.\n")
    c["CLOUD_PASSWORD"] = ask("Passwort fuer die Weboberflaeche (leer = ohne Anmeldung)", c["CLOUD_PASSWORD"])
    c["DEMO"] = "1" if yes("Demo-Geraete anzeigen (zum Vorfuehren ohne echte Geraete)?", c["DEMO"] == "1") else "0"
    if yes("Weitere Einstellungen (Ports, MQTT-Zugang) aendern?", False):
        c["WEB_PORT"] = ask("Port der Weboberflaeche", c["WEB_PORT"])
        c["MQTT_PORT"] = ask("Port des MQTT-Brokers", c["MQTT_PORT"])
        c["MQTT_USER"] = ask("MQTT-Benutzer fuer die Geraete", c["MQTT_USER"])
        c["MQTT_PASS"] = ask("MQTT-Passwort fuer die Geraete", c["MQTT_PASS"])
        c["PUBLIC_BROKER"] = ask("IP dieses PCs fuer die Geraete (leer = automatisch)", c["PUBLIC_BROKER"])
    write_conf(c)
    say(f"\nGespeichert in {CONF}\n")
    return c


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))           # kein Paket wird gesendet, nur die Route bestimmt
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def port_free(port):
    """Frei = niemand nimmt dort Verbindungen an (connect statt bind: TIME_WAIT-Reste stoeren nicht)."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return False
    except OSError:
        return True


def kill_old_broker(pidfile):
    """Broker eines vorigen, abgestuerzten Laufs beenden (nur unsere eigene PID)."""
    try:
        pid = int(pidfile.read_text().strip())
    except Exception:
        return
    if WIN:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    time.sleep(1)


def exe(name):
    return str(MOSQ / f"{name}.exe") if WIN else name        # unter Linux (Tests): Mosquitto aus dem System


def start_broker(c):
    """Mosquitto mit eigener Konfiguration in daten\\mosquitto starten."""
    md = DATA / "mosquitto"
    md.mkdir(parents=True, exist_ok=True)
    pidfile = md / "broker.pid"
    port = int(c["MQTT_PORT"])
    if not port_free(port):
        kill_old_broker(pidfile)
    if not port_free(port):
        say(f"\nFEHLER: Port {port} ist belegt (laeuft schon ein MQTT-Broker oder die Cloud?).")
        say(f"Anderen Port in {CONF} eintragen (MQTT_PORT) oder das andere Programm beenden.")
        return None
    pw = md / "passwd"
    pw.unlink(missing_ok=True)
    r = subprocess.run([exe("mosquitto_passwd"), "-c", "-b", "passwd", c["MQTT_USER"], c["MQTT_PASS"]],
                       cwd=md, capture_output=True, text=True)
    if r.returncode != 0:
        say("FEHLER beim Anlegen des MQTT-Zugangs:", r.stderr or r.stdout)
        return None
    (md / "mosquitto.conf").write_text(
        "# wird bei jedem Start neu geschrieben\n"
        f"listener {port}\n"
        "allow_anonymous false\n"
        "password_file passwd\n"
        "persistence true\n"
        "persistence_location ./\n"
        "log_dest file broker.log\n"
        "log_type error\nlog_type warning\nlog_type notice\n", encoding="ascii")
    (md / "broker.log").unlink(missing_ok=True)
    p = subprocess.Popen([exe("mosquitto"), "-c", "mosquitto.conf"], cwd=md,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pidfile.write_text(str(p.pid))
    for _ in range(50):
        time.sleep(0.1)
        if p.poll() is not None:
            say("FEHLER: MQTT-Broker beendet sich sofort. Protokoll:")
            try:
                say((md / "broker.log").read_text(errors="replace")[-2000:])
            except Exception:
                pass
            return None
        if not port_free(port):
            return p
    return p


def open_browser_when_ready(url):
    for _ in range(120):
        try:
            urllib.request.urlopen(url.rstrip("/") + "/api/info/public", timeout=2).read()
            webbrowser.open(url)
            return
        except Exception:
            time.sleep(1)


def main():
    args = set(sys.argv[1:])
    auto = "--auto" in args
    if WIN:
        os.system("title Pagurus Cloud")
    c = read_conf()
    if "--setup" in args or not CONF.exists():
        c = setup(c, auto=auto or not sys.stdin or not sys.stdin.isatty())
    port = int(c["WEB_PORT"])
    ip = c["PUBLIC_BROKER"] or local_ip()
    if not port_free(port):
        say(f"FEHLER: Port {port} ist belegt – laeuft die Cloud schon? Sonst WEB_PORT in {CONF} aendern.")
        return 1
    broker = start_broker(c)
    if not broker:
        return 1
    os.environ.update({
        "DATA_DIR": str(DATA), "MQTT_HOST": "127.0.0.1", "MQTT_PORT": c["MQTT_PORT"],
        "MQTT_USER": c["MQTT_USER"], "MQTT_PASS": c["MQTT_PASS"], "CLOUD_PASSWORD": c["CLOUD_PASSWORD"],
        "PUBLIC_BROKER": ip, "TZ": c["TZ"] or "Europe/Berlin", "DEMO": c["DEMO"], "PORT": str(port),
        "PYTHONUNBUFFERED": "1", "PAGURUS_PLATFORM": "windows",
    })
    url = f"http://localhost:{port}"
    say("")
    say("=" * 64)
    say(f"  Pagurus Cloud  –  {url}   (im Netz: http://{ip}:{port})")
    say(f"  MQTT-Broker fuer Geraete: {ip}:{c['MQTT_PORT']}  Benutzer {c['MQTT_USER']}  Passwort {c['MQTT_PASS']}")
    if c["CLOUD_PASSWORD"]:
        say("  Anmeldung: Benutzer admin mit dem eingestellten Passwort")
    if c["DEMO"] == "1":
        say("  Demo-Modus an: 8 simulierte Geraete")
    say(f"  Einstellungen: {CONF}")
    say("  Beenden: dieses Fenster schliessen oder Strg+C")
    say("=" * 64)
    say("")
    if c.get("BROWSER", "1") == "1" and "--no-browser" not in args and not auto:
        threading.Thread(target=open_browser_when_ready, args=(url,), daemon=True).start()
    rc, retry = 0, 0
    try:
        while True:                        # Cloud als eigener Prozess: Neustart (Plugins) ohne den Broker
            os.environ.update(plugin_env(read_conf()))
            t0 = time.time()
            p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--child", str(port)])
            try:
                rc = p.wait()
            except KeyboardInterrupt:      # Strg+C erreicht auch die Cloud: ihr Zeit zum sauberen Beenden lassen
                try:
                    rc = p.wait(15)
                except BaseException:
                    p.kill()
                rc = 0
                break
            if rc == RESTART:
                say("Pagurus Cloud startet neu (Plugins geändert) …")
                retry = 3
                continue
            if rc and retry and time.time() - t0 < 20:      # Port nach dem Neustart noch belegt: kurz warten
                retry -= 1
                time.sleep(3)
                continue
            break
    except KeyboardInterrupt:
        rc = 0
    finally:
        say("Pagurus Cloud wird beendet …")
        try:
            broker.terminate()
            broker.wait(5)
        except Exception:
            pass
        (DATA / "mosquitto" / "broker.pid").unlink(missing_ok=True)
    return rc


def plugin_env(c):
    """Plugin-Schalter aus einstellungen.txt; fehlt einer, gilt der Standard der Cloud (an)."""
    for k in PLUGIN_FLAGS:
        os.environ.pop(k, None)
    return {k: c[k] for k in PLUGIN_FLAGS if k in c}


def child(port):
    """Die Cloud selbst (vom Starter als eigener Prozess gestartet). Einstellungen → Plugins ruft
    pagurus_host.restart(): sauber beenden, Rueckgabewert RESTART = Starter startet neu."""
    sys.path.insert(0, str(APP))
    os.chdir(APP)
    import uvicorn
    want = []
    server = uvicorn.Server(uvicorn.Config("pagurus_cloud:app", host="0.0.0.0", port=port, proxy_headers=True,
                                           log_level="warning"))

    def restart():
        want.append(1)
        server.should_exit = True
    host = types.ModuleType("pagurus_host")
    host.restart = restart
    sys.modules["pagurus_host"] = host
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    return RESTART if want else 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--child":
        sys.exit(child(int(sys.argv[2])))
    try:
        rc = main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        say(f"\nFEHLER: {e}")
        rc = 1
    if rc and WIN and sys.stdin and sys.stdin.isatty():
        input("\nEnter zum Schliessen …")
    sys.exit(rc)
