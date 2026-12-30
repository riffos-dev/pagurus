#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – RiffOS
"""Ziffern und Wettersymbole der Wetterstation (pagurus-wetter-8048s070) -> src/wetter/assets/.

Werkzeuge:  npm install -g lv_font_conv    pip install pillow
Schriften:  DSEG7Classic-Bold.ttf und DSEG14Classic-Bold.ttf (SIL OFL 1.1, github.com/keshikan/DSEG, npm-Paket „dseg“)
            in --fonts <ordner>. Texte nutzen die Schriften der Musik-Fernbedienung (src/musik/assets).
Aufruf (im Ordner esp32/):  python3 wetter_assets/make_assets.py --fonts <ordner> [--conv <lv_font_conv>]
"""
import argparse
import math
import pathlib
import re
import subprocess

from PIL import Image, ImageDraw

OUT = pathlib.Path(__file__).resolve().parent.parent / "src" / "wetter" / "assets"
FONTS = [("w_d130", "DSEG7Classic-Bold.ttf", 130, "0x2D,0x30-0x3A"), ("w_d72", "DSEG7Classic-Bold.ttf", 72, "0x2D,0x30-0x39"),
         ("w_d54", "DSEG7Classic-Bold.ttf", 54, "0x2D,0x2E,0x30-0x39"), ("w_d40", "DSEG7Classic-Bold.ttf", 40, "0x2D,0x30-0x39"),
         ("w_t60", "DSEG14Classic-Bold.ttf", 60, "0x41-0x5A")]
W, H, S = 200, 132, 4          # Symbolgroesse, Ueberabtastung
SUN, MOON, DROP, SNOW, BOLT = "#ffc93c", "#f3e6b0", "#4db4ff", "#e8f4ff", "#ffb02e"
CL, CD = ("#dfe8f0", "#9fb2c4"), ("#a9b8c6", "#6d8195")            # helle und dunkle Wolke: Flaeche, Rand


class Pic:
    def __init__(self):
        self.im = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def disc(self, x, y, r, col):
        self.d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=col)

    def poly(self, pts, col):
        self.d.polygon([(x * S, y * S) for x, y in pts], fill=col)

    def line(self, pts, w, col):
        self.d.line([(x * S, y * S) for x, y in pts], fill=col, width=int(w * S), joint="curve")
        for x, y in (pts[0], pts[-1]):
            self.disc(x, y, w / 2, col)

    def sun(self, x, y, r):
        for k in range(12):
            a = k * math.pi / 6
            c, s = math.cos(a), math.sin(a)
            i, o, b = r * 1.16, r * 1.62, r * 0.2
            self.poly([(x + c * i - s * b, y + s * i + c * b), (x + c * i + s * b, y + s * i - c * b), (x + c * o, y + s * o)], SUN)
        self.disc(x, y, r, SUN)

    def moon(self, x, y, r):
        m = Image.new("L", self.im.size, 0)
        d = ImageDraw.Draw(m)
        d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=255)
        q, ox, oy = r * 0.86, x + r * 0.46, y - r * 0.3
        d.ellipse([(ox - q) * S, (oy - q) * S, (ox + q) * S, (oy + q) * S], fill=0)
        self.im.paste(MOON, (0, 0), m)

    def cloud(self, x, y, k, cols):
        """Wolke, Mitte unten bei (x, y), Breite etwa 120*k."""
        for grow, col in ((3, cols[1]), (0, cols[0])):
            for dx, dy, r in ((-38, -20, 20), (-12, -38, 28), (22, -32, 24), (42, -18, 18)):
                self.disc(x + dx * k, y + dy * k, r * k + grow, col)
            self.d.rounded_rectangle([(x - 58 * k - grow) * S, (y - 24 * k - grow) * S, (x + 60 * k + grow) * S, (y + grow) * S],
                                     radius=(12 * k + grow) * S, fill=col)

    def drop(self, x, y, r=5):
        self.disc(x, y, r, DROP)
        self.poly([(x - r * 0.93, y - r * 0.4), (x + r * 0.93, y - r * 0.4), (x, y - r * 2.7)], DROP)

    def flake(self, x, y, r=7):
        for k in range(3):
            a = math.pi / 6 + k * math.pi / 3
            self.line([(x - r * math.cos(a), y - r * math.sin(a)), (x + r * math.cos(a), y + r * math.sin(a))], 2.4, SNOW)

    def done(self):
        return self.im.resize((W, H), Image.LANCZOS)


def icons():
    def klar(p): p.sun(100, 66, 38)
    def klar_n(p): p.moon(96, 66, 48)
    def heiter(p): p.sun(74, 46, 27); p.cloud(114, 118, 1.0, CL)
    def heiter_n(p): p.moon(72, 46, 38); p.cloud(114, 118, 1.0, CL)
    def wolken(p): p.cloud(128, 84, 0.86, CD); p.cloud(86, 118, 1.08, CL)

    def nebel(p):
        p.cloud(100, 78, 0.98, CL)
        for y, a, b in ((92, 42, 150), (106, 58, 166), (120, 38, 138)):
            p.line([(a, y), (b, y)], 6, CD[0])

    def regen(p):
        p.cloud(100, 82, 1.08, CD)
        for x, y in ((56, 104), (86, 104), (116, 104), (146, 104), (71, 124), (101, 124), (131, 124)):
            p.drop(x, y)

    def schnee(p):
        p.cloud(100, 82, 1.08, CL)
        for x, y in ((58, 101), (100, 101), (142, 101), (79, 121), (121, 121)):
            p.flake(x, y)

    def schneeregen(p):
        p.cloud(100, 82, 1.08, CD)
        for x, y in ((58, 104), (100, 104), (142, 104)):
            p.drop(x, y)
        for x, y in ((79, 118), (121, 118)):
            p.flake(x, y)

    def gewitter(p):
        p.cloud(100, 82, 1.08, CD)
        p.poly([(104, 74), (80, 106), (97, 106), (88, 131), (120, 97), (102, 97), (114, 74)], BOLT)
        for x, y in ((56, 104), (146, 104), (66, 124), (136, 124)):
            p.drop(x, y)
    return [klar, klar_n, heiter, heiter_n, wolken, nebel, regen, schneeregen, schnee, gewitter]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, ttf, size, rng in FONTS:
        subprocess.run([ARGS.conv, "--bpp", "4", "--size", str(size), "--no-compress", "--format", "lvgl", "--lv-include",
                        "lvgl.h", "--font", str(ARGS.fonts / ttf), "-r", rng, "-o", str(OUT / f"{name}.c")], check=True)
        f = OUT / f"{name}.c"
        f.write_text(re.sub(r"(--font |-o )\S*/([^/\s]+)", r"\1\2", f.read_text()))
    src = ["// automatisch erzeugt von wetter_assets/make_assets.py – nicht bearbeiten", '#include "lvgl.h"', ""]
    names = []
    for fn in icons():
        p = Pic(); fn(p)
        im = p.done()
        if ARGS.png:
            ARGS.png.mkdir(parents=True, exist_ok=True); im.save(ARGS.png / f"{fn.__name__}.png")
        raw = bytearray()
        for r, g, b, a in im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata():
            c = (r >> 3) << 11 | (g >> 2) << 5 | b >> 3
            raw += bytes((c & 255, c >> 8, a))
        names.append(fn.__name__)
        src.append(f"static const uint8_t d_{fn.__name__}[] = {{")
        src += [",".join(map(str, raw[i:i + 60])) + "," for i in range(0, len(raw), 60)]
        src.append(f"}};\nconst lv_img_dsc_t wi_{fn.__name__} = {{.header = {{.cf = LV_IMG_CF_TRUE_COLOR_ALPHA, .always_zero = 0, "
                   f".reserved = 0, .w = {W}, .h = {H}}}, .data_size = {len(raw)}, .data = d_{fn.__name__}}};\n")
    (OUT / "wetter_icons.c").write_text("\n".join(src))
    hdr = ["// automatisch erzeugt von wetter_assets/make_assets.py – nicht bearbeiten", "#pragma once", '#include "lvgl.h"', ""]
    hdr += [f"LV_FONT_DECLARE({n[0]});" for n in FONTS] + [f"LV_IMG_DECLARE(wi_{n});" for n in names]
    (OUT / "wetter_assets.h").write_text("\n".join(hdr) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", type=pathlib.Path, required=True)
    ap.add_argument("--conv", default="lv_font_conv")
    ap.add_argument("--png", type=pathlib.Path, help="Symbole zusaetzlich als PNG ablegen (zum Ansehen)")
    ARGS = ap.parse_args()
    main()
