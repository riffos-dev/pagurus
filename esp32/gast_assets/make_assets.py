#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Erzeugt Schriften und Bilder der Gaesteanzeige (env gast_8048s070) als C-Dateien in src/gast/assets/.

Nur noetig, wenn sich Schriften, Groessen oder Symbole aendern – die erzeugten Dateien liegen im Repo.

Voraussetzungen:
  npm install -g lv_font_conv          (LVGL-Schriftkonverter, MIT)
  pip install fonttools pillow
  Schriften (SIL OFL 1.1) in diesem Ordner oder per --fonts <ordner>:
    Roboto[wdth,wght].ttf, RobotoMono[wght].ttf, NotoSerif[wdth,wght].ttf  (github.com/google/fonts)
    NotoColorEmoji.ttf (Wetter-Symbole, OFL; unter Linux meist /usr/share/fonts/truetype/noto/)
  FontAwesome5-Solid+Brands+Regular.woff liegt der LVGL-Bibliothek bei (scripts/built_in_font/).
  DejaVu Sans (Pfeile, die Roboto fehlen; frei, Bitstream-Vera-Lizenz), unter Linux /usr/share/fonts/truetype/dejavu/.

Aufruf (im Ordner esp32/):  python3 gast_assets/make_assets.py --fonts <ordner> --fa .pio/libdeps/gast_8048s070/lvgl/scripts/built_in_font/FontAwesome5-Solid+Brands+Regular.woff
"""
import argparse, pathlib, re, subprocess, tempfile

from PIL import Image, ImageDraw, ImageFont

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "src" / "gast" / "assets"

# Deutsch + Satzzeichen: ASCII, Latin-1, – — ‚ ‘ ’ „ “ ” • … € ← ↑ → ↓ −
TEXT = "0x20-0x7E,0xA0-0xFF,0x2013,0x2014,0x2018,0x2019,0x201A,0x201C,0x201D,0x201E,0x2022,0x2026,0x20AC,0x2190-0x2193,0x2212"
# FontAwesome: WLAN, Aktualisieren, Schliessen, Pfeile links/rechts, Einstellungen, Warnung
FA = "0xF1EB,0xF021,0xF00D,0xF053,0xF054,0xF013,0xF071"

# Name, Quelle (Variable-Font + Achsen), Groesse, Zeichen, FontAwesome dazu
FONTS = [
    ("f_r12", ("Roboto", {"wght": 400, "wdth": 100}), 12, TEXT, False),
    ("f_r14", ("Roboto", {"wght": 400, "wdth": 100}), 14, TEXT, False),
    ("f_r16", ("Roboto", {"wght": 400, "wdth": 100}), 16, TEXT, True),
    ("f_r19", ("Roboto", {"wght": 400, "wdth": 100}), 19, TEXT, True),
    ("f_rb11", ("Roboto", {"wght": 700, "wdth": 100}), 11, TEXT, False),
    ("f_rb16", ("Roboto", {"wght": 700, "wdth": 100}), 16, TEXT, True),
    ("f_rb20", ("Roboto", {"wght": 700, "wdth": 100}), 20, TEXT, False),
    ("f_rl46", ("Roboto", {"wght": 300, "wdth": 100}), 46, "0x20,0x2D,0x30-0x3A", False),   # Uhr
    ("f_m20", ("RobotoMono", {"wght": 500}), 20, TEXT, False),                              # Passwort
    ("f_s18", ("NotoSerif", {"wght": 700, "wdth": 100}), 18, TEXT, False),
    ("f_s22", ("NotoSerif", {"wght": 700, "wdth": 100}), 22, TEXT, False),
    ("f_s28", ("NotoSerif", {"wght": 700, "wdth": 100}), 28, TEXT, False),
    ("f_s36", ("NotoSerif", {"wght": 700, "wdth": 100}), 36, TEXT, False),
]
VF = {"Roboto": "Roboto[wdth,wght].ttf", "RobotoMono": "RobotoMono[wght].ttf", "NotoSerif": "NotoSerif[wdth,wght].ttf"}

# Wetter-Symbole (Schluessel wie "icon" in heute.php / Bright Sky) -> Emoji
ICONS = {
    "sun": "\u2600", "moon": "\U0001F319", "partly": "\u26C5", "cloud": "\u2601", "wind": "\U0001F32C",
    "rain": "\U0001F327", "snow_rain": "\U0001F328", "snow": "\u2744", "thunder": "\u26C8",
}
ICON_SIZES = (44, 22)


def instance(src, axes, dst):
    args = ["fonttools", "varLib.instancer", "-q", str(src)] + [f"{k}={v}" for k, v in axes.items()] + ["-o", str(dst)]
    subprocess.run(args, check=True)


def ranges(rng):
    out = []
    for part in rng.split(","):
        a, _, b = part.partition("-")
        out += range(int(a, 16), int(b or a, 16) + 1)
    return out


def compact(cps):
    cps, out, i = sorted(cps), [], 0
    while i < len(cps):
        j = i
        while j + 1 < len(cps) and cps[j + 1] == cps[j] + 1:
            j += 1
        out.append(f"0x{cps[i]:X}" + (f"-0x{cps[j]:X}" if j > i else ""))
        i = j + 1
    return ",".join(out)


def font(name, ttf, size, rng, fa, bold):
    """Zeichen, die der Schrift fehlen (Pfeile, Minus), kommen aus DejaVu Sans."""
    from fontTools.ttLib import TTFont
    have = set(TTFont(str(ttf)).getBestCmap())
    want = ranges(rng)
    own = [c for c in want if c in have]
    miss = [c for c in want if c not in have]
    cmd = ["lv_font_conv", "--bpp", "4", "--size", str(size), "--no-compress", "--format", "lvgl",
           "--lv-include", "lvgl.h", "--font", str(ttf), "-r", compact(own)]
    if miss:
        dv = ARGS.dejavu / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
        dvh = set(TTFont(str(dv)).getBestCmap())
        if [c for c in miss if c in dvh]:
            cmd += ["--font", str(dv), "-r", compact([c for c in miss if c in dvh])]
    if fa:
        cmd += ["--font", str(ARGS.fa), "-r", FA]
    cmd += ["-o", str(OUT / f"{name}.c")]
    subprocess.run(cmd, check=True)
    f = OUT / f"{name}.c"                               # Pfade aus der Kopfzeile entfernen (reproduzierbar)
    t = f.read_text()
    t = re.sub(r"(--font |-o )\S*/([^/\s]+)", r"\1\2", t)
    f.write_text(t)
    # Speicher sparen: Schriften liegen ohnehin im Flash (const)
    print("  ", name)


def c_image(name, img):
    """RGBA -> LVGL 8 LV_IMG_CF_TRUE_COLOR_ALPHA (RGB565 little endian + Alpha), LV_COLOR_16_SWAP 0."""
    img = img.convert("RGBA")
    w, h = img.size
    data = bytearray()
    for r, g, b, a in img.getdata():
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        data += bytes((v & 0xFF, v >> 8, a))
    rows = ",\n".join("  " + ",".join(f"0x{x:02x}" for x in data[i:i + 24]) for i in range(0, len(data), 24))
    return (f"static const uint8_t {name}_map[] = {{\n{rows}\n}};\n"
            f"const lv_img_dsc_t {name} = {{ .header = {{ .cf = LV_IMG_CF_TRUE_COLOR_ALPHA, .always_zero = 0, .reserved = 0, "
            f".w = {w}, .h = {h} }}, .data_size = {len(data)}, .data = {name}_map }};\n\n")


def emoji(ch, size):
    f = ImageFont.truetype(str(ARGS.emoji), 109)        # Noto Color Emoji gibt es nur in 109 px
    im = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((10, 10), ch, font=f, embedded_color=True)
    im = im.crop(im.getbbox())
    s = max(im.size)
    sq = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    sq.paste(im, ((s - im.size[0]) // 2, (s - im.size[1]) // 2))
    return sq.resize((size, size), Image.LANCZOS)


def logo(size):
    """Logo wie favicon.svg der Webseite (Gast-App): Navy-Quadrat, zwei Wellen, rote Sonne."""
    k = 8                                               # gross zeichnen, dann verkleinern (Kantenglaettung)
    S = 64 * k
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=(0x1D, 0x46, 0x64, 255))

    def welle(y, col):
        pts, x = [], 10.0
        for i in range(4):
            up = -4 if i % 2 == 0 else 4
            p0, p1, p2, p3 = (x, y), (x + 5, y), (x + 5, y + up), (x + 11, y + up)
            for t in range(0, 21):
                t /= 20
                bx = (1 - t) ** 3 * p0[0] + 3 * (1 - t) ** 2 * t * p1[0] + 3 * (1 - t) * t * t * p2[0] + t ** 3 * p3[0]
                by = (1 - t) ** 3 * p0[1] + 3 * (1 - t) ** 2 * t * p1[1] + 3 * (1 - t) * t * t * p2[1] + t ** 3 * p3[1]
                pts.append((bx * k, by * k))
            x += 11
            y += up
        d.line(pts, fill=col, width=4 * k, joint="curve")
        for p in (pts[0], pts[-1]):
            d.ellipse((p[0] - 2 * k, p[1] - 2 * k, p[0] + 2 * k, p[1] + 2 * k), fill=col)

    welle(40, (255, 255, 255, 255))
    welle(50, (0x7F, 0xC0, 0xCF, 255))
    d.ellipse(((44 - 8) * k, (20 - 8) * k, (44 + 8) * k, (20 + 8) * k), fill=(0xC4, 0x51, 0x3A, 255))
    return im.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        cache = {}
        for name, (fam, axes), size, rng, fa in FONTS:
            key = (fam, tuple(sorted(axes.items())))
            if key not in cache:
                cache[key] = tmp / f"{fam}-{'-'.join(f'{k}{v}' for k, v in sorted(axes.items()))}.ttf"
                instance(ARGS.fonts / VF[fam], axes, cache[key])
            font(name, cache[key], size, rng, fa, axes.get("wght", 400) >= 600)

    src = ["// automatisch erzeugt von gast_assets/make_assets.py – nicht bearbeiten",
           "// Wetter-Symbole: Noto Color Emoji (SIL OFL 1.1), Logo nach favicon.svg von fewo-elbstrom.de",
           '#include "lvgl.h"', ""]
    body = ""
    for key, ch in ICONS.items():
        for s in ICON_SIZES:
            body += c_image(f"img_{key}_{s}", emoji(ch, s))
    for s in (48, 120):
        body += c_image(f"img_logo_{s}", logo(s))
    (OUT / "gast_images.c").write_text("\n".join(src) + "\n" + body)
    hdr = ["// automatisch erzeugt von gast_assets/make_assets.py – nicht bearbeiten", "#pragma once", '#include "lvgl.h"', ""]
    for name, *_ in FONTS:
        hdr.append(f"LV_FONT_DECLARE({name});")
    for key in ICONS:
        for s in ICON_SIZES:
            hdr.append(f"LV_IMG_DECLARE(img_{key}_{s});")
    for s in (48, 120):
        hdr.append(f"LV_IMG_DECLARE(img_logo_{s});")
    (OUT / "gast_assets.h").write_text("\n".join(hdr) + "\n")
    print("fertig:", OUT)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", type=pathlib.Path, default=HERE)
    ap.add_argument("--fa", type=pathlib.Path, required=True)
    ap.add_argument("--dejavu", type=pathlib.Path, default=pathlib.Path("/usr/share/fonts/truetype/dejavu"))
    ap.add_argument("--emoji", type=pathlib.Path, default=pathlib.Path("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"))
    ARGS = ap.parse_args()
    main()
