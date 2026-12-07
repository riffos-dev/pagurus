#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Schriften fuer den Tuerspion (pagurus-tuer-8048s070) -> src/tuer/assets/.

Die Grundschriften (f_r16, f_rb16, f_rl46 …) kommen aus src/gast/assets (gast_assets/make_assets.py); hier nur
die zusaetzlichen Groessen mit Tuer-Symbolen (Schloss, Klingel, Person, Kamera …).

Werkzeuge:  npm install -g lv_font_conv    pip install fonttools
Schriften:  Roboto[wdth,wght].ttf (SIL OFL 1.1, github.com/google/fonts) in --fonts <ordner>
            FontAwesome5-Solid+Brands+Regular.woff liegt der LVGL-Bibliothek bei (scripts/built_in_font/).
Aufruf (im Ordner esp32/):
  python3 tuer_assets/make_fonts.py --fonts <ordner> --fa .pio/libdeps/tuer_8048s070/lvgl/scripts/built_in_font/FontAwesome5-Solid+Brands+Regular.woff
"""
import argparse
import pathlib
import re
import subprocess
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "src" / "tuer" / "assets"

TEXT = "0x20-0x7E,0xA0-0xFF,0x2013,0x2014,0x201E,0x201C,0x2022,0x2026"
# Klingel, Schloss zu/offen, Tuer offen/zu, Video, Kamera, Person, Person erkannt, Fragezeichen, Schluessel,
# Loeschen, Haken, Kreuz, Aktualisieren, Warnung, WLAN, Batterie 0–4, Mond, Kamera wechseln, Pfeile, Zahnrad
FA = ("0xF0F3,0xF023,0xF3C1,0xF52B,0xF52A,0xF03D,0xF030,0xF007,0xF4FC,0xF128,0xF084,0xF55A,0xF00C,0xF00D,0xF021,"
      "0xF071,0xF1EB,0xF240-0xF244,0xF186,0xF362,0xF053,0xF054,0xF013")

FONTS = [   # Name, Gewicht, Groesse, Zeichen, Symbole
    ("t_r18", 400, 18, TEXT, True),          # Verlauf, Hinweise
    ("t_b20", 700, 20, TEXT, True),          # Knoepfe
    ("t_b28", 700, 28, TEXT, True),          # Zustand, Name
    ("t_b40", 700, 40, "0x20,0x2A,0x30-0x39,0x2022", True),   # PIN-Tastatur
    ("t_i64", 700, 64, "0x20", True),        # grosse Symbole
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
    hdr = ["// automatisch erzeugt von tuer_assets/make_fonts.py – nicht bearbeiten", "#pragma once", '#include "lvgl.h"', ""]
    hdr += [f"LV_FONT_DECLARE({n});" for n, *_ in FONTS]
    (OUT / "tuer_fonts.h").write_text("\n".join(hdr) + "\n")
    print("fertig:", OUT)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", type=pathlib.Path, default=HERE)
    ap.add_argument("--fa", type=pathlib.Path, required=True)
    ARGS = ap.parse_args()
    main()
