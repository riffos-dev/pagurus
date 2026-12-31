#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""
RiffOS Flasher – grafische Oberflaeche fuer pagurus_flash.py

Start (Windows): Doppelklick auf pagurus_flash_gui.py  bzw.  pythonw tools\\pagurus_flash_gui.py
Nur Python-Standardbibliothek (tkinter).
"""
import argparse, concurrent.futures, ipaddress, json, pathlib, queue, sys, threading, time, urllib.request
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pagurus_flash as hf  # noqa: E402

VARIANTS = ["automatisch", "pagurus-1", "pagurus-1-addon", "pagurus-1pm", "pagurus-1pm-addon", "pagurus-plugs", "pagurus-plug", "pagurus-duo", "pagurus-rgbw2", "pagurus-dimmer2", "pagurus-25", "pagurus-25-cover", "pagurus-3em", "pagurus-rfbridge", "pagurus-plug1m", "pagurus-sp112", "pagurus-sp1", "pagurus-sp112-cse", "pagurus-i3",
            "pagurus-1pm-meter", "pagurus-plugs-meter", "pagurus-plug-meter"]
KIND_NAMES = {"stock": "Original-Shelly-Firmware", "tasmota": "Tasmota", "esphome": "ESPHome", "loader": "Pagurus Loader", "pagurus": "Pagurus OS"}


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.installing = False
        root.title("RiffOS Flasher (Beta)")
        root.minsize(720, 560)
        try:
            root.tk.call("tk", "scaling", 1.3)
        except tk.TclError:
            pass
        st = ttk.Style()
        if "vista" in st.theme_names():
            st.theme_use("vista")
        st.configure("Title.TLabel", font=("Segoe UI", 16, "bold"))
        st.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=8)

        main = ttk.Frame(root, padding=12)
        main.pack(fill="both", expand=True)
        ttk.Label(main, text="\U0001F41A  RiffOS Flasher", style="Title.TLabel").pack(anchor="w")
        ttk.Label(main, text="Shelly 1 · 1PM · 2.5 · 3EM · Plug · Plug S · Duo · Dimmer 2 (Gen1) – von Original-Firmware, Tasmota oder Pagurus",
                  foreground="#666").pack(anchor="w", pady=(0, 10))

        # --- Geraet
        dev = ttk.LabelFrame(main, text="Gerät", padding=10)
        dev.pack(fill="x")
        ttk.Label(dev, text="IP-Adresse").grid(row=0, column=0, sticky="w")
        self.ip = tk.StringVar()
        self.ipbox = ttk.Combobox(dev, textvariable=self.ip, width=28)
        self.ipbox.grid(row=0, column=1, sticky="we", padx=6)
        ttk.Button(dev, text="Netz durchsuchen", command=self.scan).grid(row=0, column=2, padx=3)
        ttk.Button(dev, text="Gerät prüfen", command=self.check).grid(row=0, column=3, padx=3)
        self.info = tk.StringVar(value="Noch kein Gerät geprüft")
        ttk.Label(dev, textvariable=self.info, foreground="#0a5").grid(row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))
        dev.columnconfigure(1, weight=1)

        # --- Optionen
        opt = ttk.LabelFrame(main, text="Optionen", padding=10)
        opt.pack(fill="x", pady=10)
        ttk.Label(opt, text="Firmware").grid(row=0, column=0, sticky="w")
        self.variant = tk.StringVar(value="automatisch")
        ttk.Combobox(opt, textvariable=self.variant, values=VARIANTS, state="readonly", width=22).grid(row=0, column=1, sticky="w", padx=6)
        self.addon = tk.BooleanVar()
        ttk.Checkbutton(opt, text="mit Add-on (Taster/Fühler)", variable=self.addon).grid(row=0, column=2, sticky="w", padx=10)
        self.meter = tk.BooleanVar()
        ttk.Checkbutton(opt, text="Messfirmware (1PM / Plug S / Plug)", variable=self.meter).grid(row=0, column=3, sticky="w", padx=10)

        ttk.Label(opt, text="Passwort (falls gesetzt)").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.pw = tk.StringVar()
        ttk.Entry(opt, textvariable=self.pw, show="•", width=24).grid(row=1, column=1, sticky="w", padx=6, pady=(8, 0))
        ttk.Label(opt, text="Port PC").grid(row=1, column=2, sticky="e", pady=(8, 0))
        self.port = tk.StringVar(value="8266")
        ttk.Entry(opt, textvariable=self.port, width=7).grid(row=1, column=3, sticky="w", padx=6, pady=(8, 0))

        ttk.Label(opt, text="WLAN für das Gerät").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.ssid = tk.StringVar()
        ttk.Entry(opt, textvariable=self.ssid, width=24).grid(row=3, column=1, sticky="w", padx=6, pady=(8, 0))
        ttk.Label(opt, text="WLAN-Passwort").grid(row=3, column=2, sticky="e", pady=(8, 0))
        self.wpass = tk.StringVar()
        ttk.Entry(opt, textvariable=self.wpass, show="•", width=20).grid(row=3, column=3, sticky="w", padx=6, pady=(8, 0))
        ttk.Label(opt, text="Wird beim Umstieg fest in Pagurus OS eingetragen – so findet das Gerät sein WLAN sicher wieder. "
                            "Leer lassen = aus der alten Firmware übernehmen.", foreground="#666", wraplength=640
                  ).grid(row=4, column=0, columnspan=4, sticky="w", pady=(2, 0))

        ttk.Label(opt, text="Eigene .bin (optional)").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.binpath = tk.StringVar()
        ttk.Entry(opt, textvariable=self.binpath).grid(row=2, column=1, columnspan=2, sticky="we", padx=6, pady=(8, 0))
        ttk.Button(opt, text="Auswählen …", command=self.pick_bin).grid(row=2, column=3, sticky="w", pady=(8, 0))
        opt.columnconfigure(1, weight=1)

        # --- Start
        bar = ttk.Frame(main)
        bar.pack(fill="x")
        self.startbtn = ttk.Button(bar, text="Pagurus OS installieren", style="Big.TButton", command=self.start)
        self.startbtn.pack(side="left")
        self.stopbtn = ttk.Button(bar, text="Abbrechen", command=self.cancel, state="disabled")
        self.stopbtn.pack(side="left", padx=(8, 0))
        self.prog = ttk.Progressbar(bar, mode="indeterminate", length=220)
        self.prog.pack(side="left", padx=12)
        self.status = tk.StringVar(value="Bereit")
        ttk.Label(bar, textvariable=self.status).pack(side="left")

        # --- Protokoll
        logf = ttk.LabelFrame(main, text="Protokoll", padding=6)
        logf.pack(fill="both", expand=True, pady=(10, 0))
        self.log = tk.Text(logf, height=14, wrap="word", font=("Consolas", 9), bg="#0f1419", fg="#e6e9ec",
                           insertbackground="#e6e9ec", relief="flat")
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set, state="disabled")
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.log.tag_configure("err", foreground="#ff6b6b")
        self.log.tag_configure("ok", foreground="#3fb950")

        # Ausgaben von pagurus_flash ins Fenster umleiten
        hf.log = lambda msg: self.q.put(("log", time.strftime("%H:%M:%S") + " " + msg))
        root.after(100, self.pump)

    # ------------------------------------------------------------ Hilfen
    def write(self, text):
        tag = "err" if "FEHLER" in text else ("ok" if "FERTIG" in text else None)
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.write(val)
                elif kind == "info":
                    self.info.set(val)
                elif kind == "ips":
                    self.ipbox["values"] = val
                    if val and not self.ip.get():
                        self.ip.set(val[0].split()[0])
                elif kind == "ssid":
                    if not self.ssid.get().strip():
                        self.ssid.set(val)
                        self.write(f"WLAN-Name vom Gerät übernommen: {val} – Passwort bitte eintragen")
                elif kind == "done":
                    self.set_busy(False, val)
                elif kind == "ask":
                    msg, ev, box = val
                    box.append(messagebox.askyesno("RiffOS Flasher", msg))
                    ev.set()
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    def set_busy(self, busy, text):
        self.busy = busy
        self.status.set(text)
        self.startbtn.configure(state="disabled" if busy else "normal")
        self.stopbtn.configure(state="normal" if busy else "disabled")
        if busy:
            self.prog.start(12)
        else:
            self.prog.stop()

    def ask(self, msg):                     # aus dem Arbeits-Thread im GUI-Thread fragen
        ev, box = threading.Event(), []
        self.q.put(("ask", (msg, ev, box)))
        ev.wait()
        return box[0]

    def cancel(self):
        if not self.busy or hf.CANCEL.is_set():
            return
        if self.installing and not messagebox.askyesno(
                "RiffOS Flasher", "Vorgang abbrechen?\n\nLäuft gerade eine Übertragung zum Gerät, wird sie noch zu Ende "
                "geführt. Das Gerät danach nicht sofort vom Strom trennen – es startet von selbst neu."):
            return
        hf.CANCEL.set()
        self.status.set("Breche ab …")
        self.stopbtn.configure(state="disabled")
        hf.log("Abbruch angefordert …")

    def pick_bin(self):
        f = filedialog.askopenfilename(title="Firmware wählen", filetypes=[("ESP8266-Firmware", "*.bin")],
                                       initialdir=str(hf.BIN_DIR))
        if f:
            self.binpath.set(f)

    def args(self):
        ip = self.ip.get().split()[0].strip() if self.ip.get().strip() else ""
        if not ip:
            raise ValueError("Bitte IP-Adresse eingeben oder Netz durchsuchen")
        return argparse.Namespace(ip=ip, addon=self.addon.get(), meter=self.meter.get(),
                                  variant=None if self.variant.get() == "automatisch" else self.variant.get(),
                                  bin=self.binpath.get() or None, user="admin", password=self.pw.get(),
                                  port=int(self.port.get() or 8266), serve_ip=None, mg2x_zip=None, yes=True)

    def thread(self, fn, busytext, installing=False):
        if self.busy:
            return
        hf.CANCEL.clear()
        self.installing = installing
        self.set_busy(True, busytext)

        def run():
            result = "Bereit"
            try:
                fn()
            except SystemExit:
                result = "Abgebrochen" if hf.CANCEL.is_set() else "Abgebrochen – siehe Protokoll"
            except Exception as e:
                self.q.put(("log", "FEHLER: " + str(e)))
                result = "Fehler"
            self.q.put(("done", result))
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ Aktionen
    def scan(self):
        def job():
            try:
                me = hf.local_ip_for("8.8.8.8")
            except OSError:
                me = hf.local_ip_for("192.168.0.1")
            net = ipaddress.ip_network(me + "/24", strict=False)
            hf.log(f"Durchsuche {net} nach Shellys …")

            def probe(ip):
                if hf.CANCEL.is_set():
                    return None
                try:
                    with urllib.request.urlopen(f"http://{ip}/shelly", timeout=1.2) as r:
                        j = json.loads(r.read())
                    if str(j.get("fw_id", "")).startswith(("pagurus-os", "hermit-os")):
                        return f"{ip}   Pagurus OS · {j.get('model')} · {j.get('name') or j.get('id')}"
                    if j.get("type") in hf.GEN1_MODELS:
                        return f"{ip}   Original · {hf.GEN1_MODELS[j['type']][0]}"
                    if j.get("type") or j.get("gen"):
                        return None                         # andere Shellys (Gen2 usw.) ausblenden
                except Exception:
                    pass
                try:
                    with urllib.request.urlopen(f"http://{ip}/cm?cmnd=Template", timeout=1.2) as r:
                        t = json.loads(r.read())
                    n = str(t.get("NAME", ""))
                    if "shelly" in n.lower():
                        return f"{ip}   Tasmota · {n}"
                except Exception:
                    pass
                try:
                    with urllib.request.urlopen(f"http://{ip}/", timeout=1.2) as r:
                        if hf.is_loader(r.read(4000)):
                            return f"{ip}   Pagurus Loader"
                except Exception:
                    pass
                return None

            hosts = [str(h) for h in net.hosts() if str(h) != me]
            with concurrent.futures.ThreadPoolExecutor(64) as ex:
                found = [r for r in ex.map(probe, hosts) if r]
            hf.check_cancel()
            found.sort(key=lambda s: tuple(int(x) for x in s.split()[0].split(".")))
            for f in found:
                hf.log("  " + f)
            hf.log(f"{len(found)} passende Geräte gefunden" if found else "Keine passenden Geräte gefunden")
            self.q.put(("ips", found))
        self.thread(job, "Suche …")

    def check(self):
        def job():
            a = self.args()
            dev = hf.Dev(a.ip, a.user, a.password)
            kind, info = hf.detect(dev)
            if not kind:
                self.q.put(("info", "Kein unterstützter Shelly erkannt"))
                hf.log(f"Unter {a.ip} kein unterstütztes Gerät gefunden")
                return
            v = a.variant or hf.variant_from(dev, kind, info, a.addon, a.meter) or "? (bitte Firmware wählen)"
            extra = ""
            if kind == "pagurus":
                extra = f" · {info.get('fw_id')}"
            elif kind == "stock":
                extra = f" · {info.get('fw', '')}"
            elif kind == "esphome":
                extra = f" · „{info.get('title', '')}“ – WLAN unten eintragen"
            if kind != "pagurus" and not self.ssid.get().strip():
                ss = hf.device_ssid(dev, kind, info)
                if ss:
                    self.q.put(("ssid", ss))
            text = f"{KIND_NAMES[kind]}{extra}  →  installiert wird: {v}"
            self.q.put(("info", text))
            hf.log(f"{a.ip}: {text}")
        self.thread(job, "Prüfe …")

    def start(self):
        def job():
            a = self.args()
            dev = hf.Dev(a.ip, a.user, a.password)
            kind, info = hf.detect(dev)
            if not kind:
                hf.die(f"Unter {a.ip} kein unterstütztes Gerät gefunden")
            variant = a.variant or hf.variant_from(dev, kind, info, a.addon, a.meter)
            if not variant:
                hf.die("Modell nicht erkannt – bitte Firmware im Auswahlfeld wählen")
            ssid, wpass = self.ssid.get().strip(), self.wpass.get()
            if kind != "pagurus" and not ssid:
                ss = hf.device_ssid(dev, kind, info)
                if ss:
                    self.q.put(("ssid", ss))
                    ssid = ss
            warn = ""
            if kind != "pagurus":
                warn += (f"\nWLAN: {ssid}" + ("" if wpass else "  (ohne Passwort!)")) if ssid else \
                        "\nWLAN: wird aus der alten Firmware übernommen (klappt nicht immer – besser oben eintragen)"
            if kind == "stock":
                warn = ("\n\nDabei wird per WLAN der Bootloader ersetzt. Strom während des Vorgangs nicht trennen. "
                        "Die Windows-Firewall muss Port " + str(a.port) + " zulassen.")
            if kind == "esphome" and not ssid:
                hf.die("ESPHome gibt seine WLAN-Daten nicht heraus – bitte oben „WLAN für das Gerät“ und Passwort eintragen")
            if not self.ask(f"Gefunden: {KIND_NAMES[kind]}\nInstalliert wird: {variant}\nGerät: {a.ip}{warn}\n\nFortfahren?"):
                hf.log("Abgebrochen")
                return
            if kind != "pagurus" and ssid and not wpass and not self.ask(
                    f"Für das WLAN „{ssid}“ ist kein Passwort eingetragen.\n\nNur fortfahren, wenn das WLAN offen ist."):
                hf.log("Abgebrochen – WLAN-Passwort fehlt")
                return
            fw = hf.apply_wifi(hf.load_bin(a, variant), kind, ssid, wpass)
            a.mac = hf.device_mac(dev, kind, info)
            {"stock": lambda: hf.flash_stock(dev, a, info, variant, fw),
             "tasmota": lambda: hf.flash_tasmota(dev, a, variant, fw),
             "esphome": lambda: hf.flash_esphome(dev, a, variant, fw),
             "loader": lambda: hf.flash_loader(dev, a, variant, fw),
             "pagurus": lambda: hf.flash_pagurus(dev, a, variant, fw)}[kind]()
        self.thread(job, "Installiere …", installing=True)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
