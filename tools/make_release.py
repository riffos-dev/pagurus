#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Baut alle Varianten, kopiert sie nach bin/ und schreibt update.json fuer das Auto-Update.

Aufruf im Projektverzeichnis:  python3 tools/make_release.py
Danach committen und pushen – die Geraete finden die neue Version ueber update.json.
"""
import gzip, hashlib, json, re, shutil, subprocess, pathlib, sys, zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
VARIANTS = {               # PlatformIO-Env -> Name in bin/ und Schluessel in update.json
    "shelly1": "pagurus-1",
    "shelly1pm": "pagurus-1pm",
    "shelly1_addon": "pagurus-1-addon",
    "shelly1pm_addon": "pagurus-1pm-addon",
    "plugs": "pagurus-plugs",
    "plug": "pagurus-plug",
    "duo": "pagurus-duo",
    "rgbw2": "pagurus-rgbw2",
    "dimmer2": "pagurus-dimmer2",
    "shelly25": "pagurus-25",
    "shelly25_cover": "pagurus-25-cover",
    "i3": "pagurus-i3",
    "shelly3em": "pagurus-3em",
    "shellyht": "pagurus-ht",
    "shelly1pm_meter": "pagurus-1pm-meter",
    "plugs_meter": "pagurus-plugs-meter",
    "plug_meter": "pagurus-plug-meter",
    "rfbridge": "pagurus-rfbridge",
    "plug1m": "pagurus-plug1m",
    "sp112": "pagurus-sp112",
    "sp1": "pagurus-sp1",
    "sp112cse": "pagurus-sp112-cse",
}
# 1 MB Flash: Update ueber den passenden 1-MB-Loader, Datei gepackt
ONE_MB = {"pagurus-rfbridge": "pagurus-loader-1m", "pagurus-plug1m": "pagurus-loader-1m-plug1m",
          "pagurus-sp112": "pagurus-loader-1m-sp112", "pagurus-sp1": "pagurus-loader-1m-sp1",
          "pagurus-sp112-cse": "pagurus-loader-1m-sp112-cse"}

ini = (ROOT / "platformio.ini").read_text()
version = re.search(r'FW_VERSION=\\"([0-9.]+)\\"', ini).group(1)

subprocess.run(["pio", "run"], cwd=ROOT, check=True)

# ESP32 (Klimaanlagen TCL und Midea, Heizungsanzeige AZ-Touch, IR-Sender, Tuya-BLE-Gateway, Bluetooth-Bruecke, Gaesteanzeige 7",
# Tuerspion 7", Sprechstelle, Sprach-Satellit): eigenes PlatformIO-Projekt in esp32/, gleiche Versionsnummer
e32 = ROOT / "esp32"
e32ini = (e32 / "platformio.ini").read_text()
e32ini = re.sub(r' -DFW_VERSION_OVR=\\"[0-9.]+\\"', '', e32ini)   # Vorab-Version einer Variante endet mit dem Release
(e32 / "platformio.ini").write_text(re.sub(r'FW_VERSION=\\"[0-9.]+\\"', f'FW_VERSION=\\\\"{version}\\\\"', e32ini))
subprocess.run(["pio", "run", "-d", str(e32)], check=True)

bindir = ROOT / "bin"
bindir.mkdir(exist_ok=True)
for f in bindir.glob("*.bin*"):
    f.unlink()

files = {}
for env, name in VARIANTS.items():
    src = ROOT / ".pio" / "build" / env / "firmware.bin"
    dst = bindir / f"{name}.bin"
    shutil.copy(src, dst)
    data = dst.read_bytes()
    with gzip.open(bindir / f"{name}.bin.gz", "wb", compresslevel=9) as g:
        g.write(data)
    files[name] = {"url": f"bin/{name}.bin", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}

# ESP32: Programm fuer OTA (update.json) und Komplettabbild fuer das erste Flashen per Kabel (ab 0x0).
# Env -> (Name, Chip, Adresse des Bootloaders: ESP32 0x1000, ESP32-C3/-S3 0x0[, Flash-Groesse, Standard 4MB])
ESP32 = {"tclac": ("pagurus-tclac-esp32", "esp32", "0x1000"),
         "midea_c3": ("pagurus-midea-esp32c3", "esp32c3", "0x0"),
         "midea_s3": ("pagurus-midea-esp32s3", "esp32s3", "0x0"),
         "aztouch": ("pagurus-aztouch-esp32", "esp32", "0x1000"),
         "irsend": ("pagurus-ir-esp32", "esp32", "0x1000"),
         "ble": ("pagurus-ble-esp32", "esp32", "0x1000"),
         "bwwp_s3": ("pagurus-bwwp-esp32s3", "esp32s3", "0x0"),
         "bwwp": ("pagurus-bwwp-esp32", "esp32", "0x1000"),
         "gast_8048s070": ("pagurus-gast-8048s070", "esp32s3", "0x0", "16MB"),
         "tuer_8048s070": ("pagurus-tuer-8048s070", "esp32s3", "0x0", "16MB"),
         "musik_8048s070": ("pagurus-musik-8048s070", "esp32s3", "0x0", "16MB"),
         "wetter_8048s070": ("pagurus-wetter-8048s070", "esp32s3", "0x0", "16MB"),
         "musik_2432s028": ("pagurus-musik-2432s028", "esp32", "0x1000"),
         "sprech_a1s": ("pagurus-sprech-a1s", "esp32", "0x1000"),
         "sat_s3": ("pagurus-sat-s3", "esp32s3", "0x0"),
         "ir_d1mini": ("pagurus-ir-d1mini", "esp8266", None)}   # ESP8266: firmware.bin ab 0x0 ist schon komplett
boot_app0 = next(pathlib.Path.home().glob(".platformio/packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin"))
esptool = str(next(pathlib.Path.home().glob(".platformio/packages/tool-esptoolpy/esptool.py")))
for env, (name, chip, boot, *fsize) in ESP32.items():
    b32 = e32 / ".pio" / "build" / env
    shutil.copy(b32 / "firmware.bin", bindir / f"{name}.bin")
    data = (bindir / f"{name}.bin").read_bytes()
    files[name] = {"url": f"bin/{name}.bin", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    if chip == "esp8266":
        continue
    subprocess.run([sys.executable, esptool, "--chip", chip, "merge_bin", "-o", str(bindir / f"{name}-factory.bin"),
                    "--flash_mode", "dio", "--flash_size", (fsize or ["4MB"])[0],
                    boot, str(b32 / "bootloader.bin"), "0x8000", str(b32 / "partitions.bin"),
                    "0xe000", str(boot_app0), "0x10000", str(b32 / "firmware.bin")], check=True, stdout=subprocess.DEVNULL)

# Pagurus Loader – fuer den Wechsel von Tasmota; der 1-MB-Loader zusaetzlich als Zwischenstufe beim Update
for env, name in (("loader", "pagurus-loader"), ("loader_1m", "pagurus-loader-1m"), ("loader_1m_plug1m", "pagurus-loader-1m-plug1m"),
                  ("loader_1m_sp112", "pagurus-loader-1m-sp112"), ("loader_1m_sp1", "pagurus-loader-1m-sp1"),
                  ("loader_1m_sp112cse", "pagurus-loader-1m-sp112-cse")):
    shutil.copy(ROOT / ".pio" / "build" / env / "firmware.bin", bindir / f"{name}.bin")
    with gzip.open(bindir / f"{name}.bin.gz", "wb", compresslevel=9) as g:
        g.write((bindir / f"{name}.bin").read_bytes())

# 1 MB (Layout 1m64): Sketch-Bereich 0x1000..0xEB000. Neue Datei muss neben die laufende passen.
up = lambda n: (n + 4095) // 4096 * 4096
AREA = 0xEB000 - 0x1000
for name, lname in ONE_MB.items():
    ldr = (bindir / f"{lname}.bin.gz").read_bytes()
    ldr_bin = (bindir / f"{lname}.bin").stat().st_size
    gz = (bindir / f"{name}.bin.gz").read_bytes()
    fw_bin = (bindir / f"{name}.bin").stat().st_size
    if AREA - up(fw_bin) < up(len(ldr)) or AREA - up(ldr_bin) < up(len(gz)):
        raise SystemExit(f"{name}: passt nicht ins 1-MB-Update (frei {(AREA - up(fw_bin)) // 1024} KB für Loader "
                         f"{len(ldr) // 1024} KB, frei {(AREA - up(ldr_bin)) // 1024} KB für Firmware {len(gz) // 1024} KB)")
    print(f"   {name}: 1-MB-Reserve {(AREA - up(fw_bin) - up(len(ldr))) // 1024} KB")
    files[name] = {"url": f"bin/{name}.bin.gz", "sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz),
                   "loader": f"bin/{lname}.bin.gz", "loader_sha256": hashlib.sha256(ldr).hexdigest()}

# Uebergang: bis 1.21 hiessen die Varianten hermit-… (AZ-Touch bis 1.19.4). Alte Firmware fragt in update.json
# und update/<variante>.json nach ihrem alten Namen – der zeigt auf die neue Datei. Dazu bin/hermit-*.bin als
# Kopie fuer aeltere Flash-Tools (gleicher Inhalt, kostet im Repo keinen Platz). Siehe docs/UMBENENNUNG.md.
NEU_SEIT_PAGURUS = ("pagurus-ir-", "pagurus-tuyable-", "pagurus-ble-", "pagurus-bwwp-", "pagurus-gast-", "pagurus-tuer-", "pagurus-musik-", "pagurus-wetter-", "pagurus-sp1.", "pagurus-loader-1m-sp1.", "pagurus-sp112-cse", "pagurus-loader-1m-sp112-cse", "pagurus-sprech-", "pagurus-sat-")       # gab es nie als hermit-…
for name in [n for n in files if n.startswith("pagurus-") and not (n + ".").startswith(NEU_SEIT_PAGURUS)]:
    files["hermit-" + name[len("pagurus-"):]] = dict(files[name])
for f in sorted(bindir.glob("pagurus-*.bin*")):
    if not f.name.startswith(NEU_SEIT_PAGURUS):
        shutil.copy(f, bindir / ("hermit-" + f.name[len("pagurus-"):]))

(ROOT / "update.json").write_text(json.dumps({"version": version, "files": files}, separators=(",", ":")) + "\n")
print(f"update.json fuer Version {version} geschrieben")

# Kleine update.json pro Variante: alte Firmware (bis 1.17) liest die ganze Datei in den RAM und
# scheitert an der grossen Gesamtdatei. Adressen absolut, weil die Datei in einem Unterordner liegt.
RAW = "https://raw.githubusercontent.com/riffos-dev/pagurus/main/"
udir = ROOT / "update"; udir.mkdir(exist_ok=True)
for old in udir.glob("*.json"):
    old.unlink()
for name, f in files.items():
    g = {k: (RAW + v if k in ("url", "loader") else v) for k, v in f.items()}
    (udir / f"{name}.json").write_text(json.dumps({"version": version, "files": {name: g}}, separators=(",", ":")) + "\n")

# hermit-<variante>.json enthaelt zusaetzlich den Eintrag pagurus-<variante>: Geraete, die vor 1.22 mit dieser Adresse
# eingerichtet wurden, heissen nach dem Update pagurus-…, fragen aber weiter hier – ohne den Eintrag meldeten sie
# "Keine Datei für pagurus-…" und bekamen keine Updates mehr. Firmware ab dem naechsten Release stellt die Adresse um.
for name in [n for n in files if n.startswith("hermit-")]:
    p = udir / f"{name}.json"
    d = json.loads(p.read_text())
    d["files"]["pagurus-" + name[len("hermit-"):]] = d["files"][name]
    p.write_text(json.dumps(d, separators=(",", ":")) + "\n")

# Pro Modell eine Zip: Firmware (+Add-on-Variante), Loader, Flash-Tool, Anleitung
MODELS = {
    "Shelly-1":      ["pagurus-1", "pagurus-1-addon"],
    "Shelly-1PM":    ["pagurus-1pm", "pagurus-1pm-addon", "pagurus-1pm-meter"],
    "Shelly-Plug-S": ["pagurus-plugs", "pagurus-plugs-meter"],
    "Shelly-Plug":   ["pagurus-plug", "pagurus-plug-meter"],
    "Shelly-Duo":    ["pagurus-duo"],
    "Shelly-RGBW2":  ["pagurus-rgbw2"],
    "Shelly-Dimmer-2": ["pagurus-dimmer2"],
    "Shelly-2.5":    ["pagurus-25", "pagurus-25-cover"],
    "Shelly-i3":     ["pagurus-i3"],
    "Shelly-3EM":    ["pagurus-3em"],
    "Shelly-HT":     ["pagurus-ht"],
    "Sonoff-RF-Bridge": ["pagurus-rfbridge"],
    "Steckdose-1MB-ESP8285": ["pagurus-plug1m"],
    "Gosund-SP112": ["pagurus-sp112", "pagurus-sp112-cse"],
    "Gosund-SP1": ["pagurus-sp1"],
}
EXTRA = {"Klima-TCL-ESP32": ["pagurus-tclac-esp32.bin", "pagurus-tclac-esp32-factory.bin"],
         "Klima-Midea-ESP32-C3": ["pagurus-midea-esp32c3.bin", "pagurus-midea-esp32c3-factory.bin"],
         "Klima-Midea-ESP32-S3": ["pagurus-midea-esp32s3.bin", "pagurus-midea-esp32s3-factory.bin"],
         "Heizungsanzeige-AZ-Touch": ["pagurus-aztouch-esp32.bin", "pagurus-aztouch-esp32-factory.bin"],
         "IR-Sender-ESP32": ["pagurus-ir-esp32.bin", "pagurus-ir-esp32-factory.bin"],
         "Bluetooth-Bruecke-ESP32": ["pagurus-ble-esp32.bin", "pagurus-ble-esp32-factory.bin"],
         "Warmwasser-WP-Modbus-ESP32-S3": ["pagurus-bwwp-esp32s3.bin", "pagurus-bwwp-esp32s3-factory.bin"],
         "Warmwasser-WP-Modbus-ESP32": ["pagurus-bwwp-esp32.bin", "pagurus-bwwp-esp32-factory.bin"],
         "Gaesteanzeige-ESP32-8048S070": ["pagurus-gast-8048s070.bin", "pagurus-gast-8048s070-factory.bin"],
         "Tuerspion-ESP32-8048S070": ["pagurus-tuer-8048s070.bin", "pagurus-tuer-8048s070-factory.bin"],
         "Sprechstelle-ESP32-Audio-Kit": ["pagurus-sprech-a1s.bin", "pagurus-sprech-a1s-factory.bin"],
         "Sprach-Satellit-ESP32-S3": ["pagurus-sat-s3.bin", "pagurus-sat-s3-factory.bin"],
         "IR-Sender-D1-mini": ["pagurus-ir-d1mini.bin"]}
dist = ROOT / "dist"
dist.mkdir(exist_ok=True)
for f in dist.glob("*.zip"):
    f.unlink()
for model, names in MODELS.items():
    top = f"Pagurus-OS-{version}-{model}"
    out = dist / f"{top}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(bindir / f"{n}.bin", f"{top}/bin/{n}.bin")
            z.write(bindir / f"{n}.bin.gz", f"{top}/bin/{n}.bin.gz")
        ld = next((ONE_MB[n] for n in names if n in ONE_MB), "pagurus-loader")
        z.write(bindir / f"{ld}.bin.gz", f"{top}/bin/{ld}.bin.gz")
        z.write(ROOT / "tools" / "pagurus_flash.py", f"{top}/tools/pagurus_flash.py")
        z.write(ROOT / "tools" / "pagurus_flash_gui.py", f"{top}/tools/pagurus_flash_gui.py")
        z.write(ROOT / "Pagurus-Flasher.pyw", f"{top}/Pagurus-Flasher.pyw")
        z.write(ROOT / "tools" / "pagurus_scanner.py", f"{top}/tools/pagurus_scanner.py")
        z.write(ROOT / "Pagurus-Scanner.pyw", f"{top}/Pagurus-Scanner.pyw")
        z.write(ROOT / "tools" / "build_exe.bat", f"{top}/tools/build_exe.bat")
        z.write(ROOT / "README.md", f"{top}/README.md")
        z.write(ROOT / "CHANGELOG.md", f"{top}/CHANGELOG.md")
        z.write(ROOT / "LICENSE", f"{top}/LICENSE")
        for d in sorted((ROOT / "docs").glob("*.md")):
            z.write(d, f"{top}/docs/{d.name}")
    print("  ", out.name)


# Scanner einzeln (ohne Firmware)
sv = re.search(r'VERSION = "([^"]+)"', (ROOT / "tools" / "pagurus_scanner.py").read_text()).group(1)
top = f"Pagurus-Scanner-{sv}"
with zipfile.ZipFile(dist / f"{top}.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.write(ROOT / "Pagurus-Scanner.pyw", f"{top}/Pagurus-Scanner.pyw")
    z.write(ROOT / "tools" / "pagurus_scanner.py", f"{top}/tools/pagurus_scanner.py")
    z.write(ROOT / "tools" / "build_scanner.bat", f"{top}/tools/build_scanner.bat")
    z.write(ROOT / "docs" / "SCANNER.md", f"{top}/SCANNER.md")
    z.write(ROOT / "LICENSE", f"{top}/LICENSE")
print("  ", f"{top}.zip")


# Pagurus Werkzeug einzeln: USB-Flasher + Netzwerk-Updater (+ WLAN-Flasher und Scanner, die es mitnutzt)
wv = re.search(r'VERSION = "([^"]+)"', (ROOT / "tools" / "pagurus_werkzeug.py").read_text()).group(1)
top = f"Pagurus-Werkzeug-{wv}"
with zipfile.ZipFile(dist / f"{top}.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in ("Pagurus-Werkzeug.pyw", "Pagurus-Flasher.pyw", "Pagurus-Scanner.pyw", "LICENSE"):
        z.write(ROOT / f, f"{top}/{f}")
    for f in ("pagurus_werkzeug.py", "pagurus_flash.py", "pagurus_flash_gui.py", "pagurus_scanner.py", "build_exe.bat",
              "build_werkzeug.bat"):
        z.write(ROOT / "tools" / f, f"{top}/tools/{f}")
    for f in sorted((ROOT / "tools" / "web").iterdir()):
        z.write(f, f"{top}/tools/web/{f.name}")
    z.write(ROOT / "docs" / "WERKZEUG.md", f"{top}/WERKZEUG.md")
print("  ", f"{top}.zip")


# ESP32-Klima: Programm (OTA) + Komplettabbild (Kabel) + Anleitung
for model, fnames in EXTRA.items():
    top = f"Pagurus-OS-{version}-{model}"
    out = dist / f"{top}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in fnames:
            z.write(bindir / n, f"{top}/bin/{n}")
        z.write(ROOT / "esp32" / "README.md", f"{top}/README.md")
        z.write(ROOT / "LICENSE", f"{top}/LICENSE")
    print("  ", out.name)
