# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Baut das Windows-Paket der Pagurus Cloud (ohne Docker): eingebettetes Python + Pakete, Mosquitto, Starter.

  python cloud/windows/build.py            -> cloud/windows/dist/pagurus-cloud-windows-<Version>.zip
                                              (+ dist/paket/ als Quelle fuer den Inno-Setup-Installer)

Laeuft unter Windows und Linux (braucht 7z zum Auspacken des Mosquitto-Installers, pip und Pillow).
Die Windows-Pakete kommen als fertige win_amd64-Wheels von PyPI, es wird nichts kompiliert.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

PY_VER = "3.12.10"                       # letzte 3.12 mit Windows-Binaerpaketen (wie das Docker-Image: 3.12)
MOSQ_VER = "2.0.22"
PACKAGES = [                             # wie app/requirements.txt, aber ohne Linux-Extras von uvicorn[standard]
    "fastapi==0.115.*", "uvicorn==0.32.*", "httptools", "websockets", "colorama",
    "paho-mqtt==2.1.*", "Pillow==11.*", "segno==1.6.*", "tzdata",
    "icalendar==6.*", "recurring-ical-events==3.*", "androidtvremote2==0.3.*",
]
MOSQ_FILES = ["mosquitto.exe", "mosquitto_passwd.exe", "mosquitto.dll", "libssl-3-x64.dll", "libcrypto-3-x64.dll",
              "websockets.dll", "uv.dll", "zlib1.dll", "pthreadVC3.dll", "cjson.dll",
              "epl-v20", "edl-v10", "NOTICE.md"]

HERE = Path(__file__).resolve().parent
CLOUD = HERE.parent
REPO = CLOUD.parent
CACHE = HERE / "cache"
DIST = HERE / "dist"
OUT = DIST / "paket"


def log(*a):
    print(*a, flush=True)


def fetch(url, name):
    CACHE.mkdir(exist_ok=True)
    f = CACHE / name
    if not f.exists():
        log("Lade", url)
        tmp = f.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as o:
            shutil.copyfileobj(r, o)
        tmp.rename(f)
    return f


def seven_zip():
    for c in ("7z", "7za", r"C:\Program Files\7-Zip\7z.exe"):
        if shutil.which(c) or Path(c).exists():
            return c
    sys.exit("7z fehlt (Linux: apt install p7zip-full, Windows: 7-Zip installieren)")


def build_python():
    z = fetch(f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip",
              f"python-{PY_VER}-embed-amd64.zip")
    pyd = OUT / "python"
    with zipfile.ZipFile(z) as zf:
        zf.extractall(pyd)
    site = pyd / "Lib" / "site-packages"
    site.mkdir(parents=True)
    pth = next(pyd.glob("python3*._pth"))
    pth.write_text(pth.read_text().replace("#import site", "import site") + "Lib\\site-packages\n..\\app\n")
    log("Installiere Pakete fuer win_amd64 …")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                    "--target", str(site), "--platform", "win_amd64", "--python-version", PY_VER.rsplit(".", 1)[0],
                    "--implementation", "cp", "--only-binary=:all:", "--no-compile", *PACKAGES], check=True)
    for p in site.glob("**/__pycache__"):
        shutil.rmtree(p, ignore_errors=True)
    shutil.rmtree(site / "bin", ignore_errors=True)


def build_mosquitto():
    exe = fetch(f"https://mosquitto.org/files/binary/win64/mosquitto-{MOSQ_VER}-install-windows-x64.exe",
                f"mosquitto-{MOSQ_VER}-install-windows-x64.exe")
    tmp = CACHE / f"mosquitto-{MOSQ_VER}"
    if not (tmp / "mosquitto.exe").exists():
        subprocess.run([seven_zip(), "x", "-y", f"-o{tmp}", str(exe)], check=True, stdout=subprocess.DEVNULL)
    md = OUT / "mosquitto"
    md.mkdir()
    for f in MOSQ_FILES:
        shutil.copy2(tmp / f, md / f)
    for f in ("vcruntime140.dll", "vcruntime140_1.dll"):    # Mosquitto braucht die VC-Laufzeit: aus dem Python-Paket
        if (OUT / "python" / f).exists():
            shutil.copy2(OUT / "python" / f, md / f)


def crlf(text):
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def build_files(ver):
    shutil.copytree(CLOUD / "app", OUT / "app", ignore=shutil.ignore_patterns("__pycache__", "Dockerfile", "*.pyc"))
    shutil.copy2(HERE / "start.py", OUT / "start.py")
    shutil.copy2(REPO / "LICENSE", OUT / "LICENSE.txt")
    (OUT / "Pagurus Cloud starten.cmd").write_bytes(crlf(
        '@echo off\nchcp 65001 >nul\ncd /d "%~dp0"\n"python\\python.exe" start.py %*\n'))
    (OUT / "Einstellungen.cmd").write_bytes(crlf(
        '@echo off\nchcp 65001 >nul\ncd /d "%~dp0"\n"python\\python.exe" start.py --setup %*\n'))
    (OUT / "LIESMICH.txt").write_bytes(crlf((HERE / "LIESMICH.txt").read_text(encoding="utf-8").replace("@VERSION@", ver)))
    try:
        from PIL import Image
        Image.open(CLOUD / "app" / "static" / "icon-512.png").save(
            OUT / "pagurus.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    except ImportError:
        log("Pillow fehlt – ohne Symbol (pagurus.ico)")


def make_zip(ver):
    z = DIST / f"pagurus-cloud-windows-{ver}.zip"
    top = f"Pagurus-Cloud-{ver}"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(OUT.rglob("*")):
            if p.is_file():
                zf.write(p, f"{top}/{p.relative_to(OUT).as_posix()}")
    h = hashlib.sha256(z.read_bytes()).hexdigest()
    (DIST / (z.name + ".sha256")).write_text(f"{h}  {z.name}\n")
    log(f"Fertig: {z}  ({z.stat().st_size / 1e6:.1f} MB)  sha256 {h}")
    return z


def main():
    ver = json.loads((CLOUD / "app" / "version.json").read_text())["version"]
    shutil.rmtree(DIST, ignore_errors=True)
    OUT.mkdir(parents=True)
    build_python()
    build_mosquitto()
    build_files(ver)
    make_zip(ver)
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a") as f:
            f.write(f"version={ver}\n")


if __name__ == "__main__":
    main()
