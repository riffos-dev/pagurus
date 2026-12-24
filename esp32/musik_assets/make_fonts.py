#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Schriften fuer die Musik-Fernbedienung (pagurus-musik-8048s070) -> src/musik/assets/.

Die Grundschriften (f_r16, f_rb16, f_rl46 …) kommen aus src/gast/assets (gast_assets/make_assets.py); hier nur
die Groessen mit Musik-Symbolen (Play, Pause, Weiter, Lautstaerke, Radio, Liste …) und erweitertem Latein
(Titel und Kuenstler aus aller Welt).

Werkzeuge:  npm install -g lv_font_conv    pip install fonttools
Schriften:  Roboto[wdth,wght].ttf (SIL OFL 1.1, github.com/google/fonts) in --fonts <ordner>
            FontAwesome5-Solid+Brands+Regular.woff liegt der LVGL-Bibliothek bei (scripts/built_in_font/).
Aufruf (im Ordner esp32/):
  python3 musik_assets/make_fonts.py --fonts <ordner> --fa .pio/libdeps/musik_8048s070/lvgl/scripts/built_in_font/FontAwesome5-Solid+Brands+Regular.woff
"""
import argparse
import pathlib
import re
import subprocess
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "src" / "musik" / "assets"

TEXT = "0x20-0x7E,0xA0-0x17F,0x2013,0x2014,0x2018,0x2019,0x201A,0x201C,0x201D,0x201E,0x2022,0x2026"
# Play, Pause, Stop, Zurueck/Weiter, Lautstaerke aus/leise/laut, Musik, Liste, Suche, Ein/Aus, Zufall, Funkturm (Radio),
# Stern, CD, Person, Kopfhoerer, Fernseher, Tablet, Pfeile, Haken, Kreuz, Aktualisieren, Warnung, WLAN, Mond, Zahnrad,
# Wiederholen, Pfeil runter, Ruecktaste, Tastatur
FA = ("0xF04B,0xF04C,0xF04D,0xF048,0xF051,0xF6A9,0xF027,0xF028,0xF001,0xF03A,0xF002,0xF011,0xF074,0xF519,0xF005,"
      "0xF51F,0xF007,0xF025,0xF26C,0xF3FA,0xF053,0xF054,0xF078,0xF00C,0xF00D,0xF021,0xF071,0xF1EB,0xF186,0xF013,"
      "0xF01E,0xF55A,0xF11C,0xF067,0xF068")

FONTS = [   # Name, Gewicht, Groesse, Zeichen, Symbole
    ("m_r18", 400, 18, TEXT, True),          # Listen, Hinweise
    ("m_r22", 400, 22, TEXT, True),          # Kuenstler
    ("m_b20", 700, 20, TEXT, True),          # Knoepfe, Listen-Titel
    ("m_b28", 700, 28, TEXT, True),          # Titel
    ("m_i40", 700, 40, "0x20", True),        # Bedien-Symbole
    ("m_i64", 700, 64, "0x20", True),        # grosse Symbole (Play/Pause, kein Cover)
    ("c_r14", 400, 14, TEXT, True),          # kleines Display (CYD 320x240): Listen, Hinweise
    ("c_b16", 700, 16, TEXT, True),          # Knoepfe, Listen-Titel
    ("c_b19", 700, 19, TEXT, True),          # Titel
    ("c_i28", 700, 28, "0x20", True),        # Bedien-Symbole
]


def compact(cps):
    cps, out, i = sorted(cps), [], 0
    while i < len(cps):
        j = i
        while j + 1 < len(cps) and cps[j + 1] == cps[j] + 1:
            j += 1
        out.append(f"0x{cps[i]:X}" + (f"-0x{cps[j]:X}" if j > i else ""))
        i = j + 1
    return ",".join(out)


def ranges(rng):
    out = []
    for part in rng.split(","):
        a, _, b = part.partition("-")
        out += range(int(a, 16), int(b or a, 16) + 1)
    return out


def main():
    from fontTools.ttLib import TTFont
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        inst = {}
        for name, wght, size, rng, fa in FONTS:
            if wght not in inst:
                inst[wght] = tmp / f"Roboto-{wght}.ttf"
                subprocess.run(["fonttools", "varLib.instancer", "-q", str(ARGS.fonts / "Roboto[wdth,wght].ttf"),
                                f"wght={wght}", "wdth=100", "-o", str(inst[wght])], check=True)
            have = set(TTFont(str(inst[wght])).getBestCmap())
            own = [c for c in ranges(rng) if c in have]
            cmd = ["lv_font_conv", "--bpp", "4", "--size", str(size), "--no-compress", "--format", "lvgl",
                   "--lv-include", "lvgl.h", "--font", str(inst[wght]), "-r", compact(own)]
            if fa:
                cmd += ["--font", str(ARGS.fa), "-r", FA]
            cmd += ["-o", str(OUT / f"{name}.c")]
            subprocess.run(cmd, check=True)
            f = OUT / f"{name}.c"
            f.write_text(re.sub(r"(--font |-o )\S*/([^/\s]+)", r"\1\2", f.read_text()))
            print("  ", name)
    hdr = ["// automatisch erzeugt von musik_assets/make_fonts.py – nicht bearbeiten", "#pragma once", '#include "lvgl.h"', ""]
    hdr += [f"LV_FONT_DECLARE({n});" for n, *_ in FONTS]
    (OUT / "musik_fonts.h").write_text("\n".join(hdr) + "\n")
    print("fertig:", OUT)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", type=pathlib.Path, default=HERE)
    ap.add_argument("--fa", type=pathlib.Path, required=True)
    ARGS = ap.parse_args()
    main()
