#!/usr/bin/env python3
"""Baut den Gesamt-Changelog von RiffOS (docs/GESAMT-CHANGELOG.md, optional .html/.pdf).

Quellen:
  * CHANGELOG.md mit seiner Git-Historie: jeder Abschnitt "## …" bekommt das Datum des Commits,
    in dem er zum ersten Mal auftauchte (Umbenennungen Hermit -> Pagurus werden erkannt).
  * docs/changelog/*.md: Einträge aus anderen Repos (Android-App, Webseite …) im selben Format,
    jeweils mit einer Zeile "<!-- datum: JJJJ-MM-TT -->" direkt unter der Überschrift.

Älteste Änderung zuerst – neue Versionen landen also immer unten (angehängt).

  python3 tools/gesamt_changelog.py            -> docs/GESAMT-CHANGELOG.md
  python3 tools/gesamt_changelog.py --html X   -> zusätzlich HTML (für PDF per Chrome)
Braucht die volle Git-Historie (actions/checkout mit fetch-depth: 0).
"""
import argparse, datetime, glob, html, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]


def git(*a):
    return subprocess.run(["git", "-C", ROOT, *a], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


def sections(text):
    """[(überschrift, körper)] in Dateireihenfolge."""
    out, head, body = [], None, []
    for line in text.splitlines():
        if line.startswith("## "):
            if head is not None:
                out.append((head, "\n".join(body).strip("\n")))
            head, body = line[3:].strip(), []
        elif head is not None:
            body.append(line)
    if head is not None:
        out.append((head, "\n".join(body).strip("\n")))
    return out


def norm(s):
    s = s.lower().replace("hermit", "pagurus")
    s = re.sub(r"\bpagurus\s+", "", s)
    s = re.sub(r"[`*_]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def first_line(body):
    for l in body.splitlines():
        l = l.strip()
        if l:
            return norm(l)[:120]
    return None


def datum_aus_git(path="CHANGELOG.md"):
    """Für jede Überschrift/erste Zeile: (Commit-Nr., Datum) des ersten Auftretens."""
    seen_h, seen_b = {}, {}
    commits = git("log", "--reverse", "--format=%H %ad", "--date=short", "--", path).split("\n")
    for i, c in enumerate(x for x in commits if x):
        sha, d = c.split()
        try:
            text = git("show", f"{sha}:{path}")
        except subprocess.CalledProcessError:
            continue
        for h, b in sections(text):
            seen_h.setdefault(norm(h), (i, d))
            fl = first_line(b)
            if fl:
                seen_b.setdefault(fl, (i, d))
    return seen_h, seen_b


VER = r"(\d+\.\d+(?:\.(?:\d+|x))?)"


def produkt_versionen(text):
    """{(produkt, version)} aus einer Überschrift oder Commit-Zeile."""
    out = set()
    for part in re.split(r"\s+/\s+|,\s*", text.split(":")[0] if re.match(r"^\S*\d", text) else text):
        p = part.strip().lower().replace("hermit", "pagurus")
        m = re.match(r"^(?:(?:pagurus|shelly gen1) os |firmware )?" + VER + r"(?:\b|$)", p)
        if m:
            out.add(("os", m.group(1)))
            continue
        m = re.match(r"^(?:pagurus )?(cloud|portal|app|werkzeug|scanner|tv) " + VER, p)
        if m:
            out.add((m.group(1), m.group(2)))
    return out


def datum_aus_commits():
    """Frühestes Datum je (Produkt, Version) aus den Commit-Betreffzeilen."""
    best = {}
    lines = git("log", "--reverse", "--format=%ad %s", "--date=short").splitlines()
    if lines:  # der allererste Commit war Version 1.0.0 (noch ohne Nummer im Betreff)
        best[("os", "1.0.0")] = lines[0].split(" ", 1)[0]
    for line in lines:
        d, subj = line.split(" ", 1)
        for k in produkt_versionen(subj):
            best.setdefault(k, d)
            if k[1].count(".") == 2:  # 1.5.1 zählt auch für "1.5.x"
                best.setdefault((k[0], k[1].rsplit(".", 1)[0] + ".x"), d)
    return best


def eintraege():
    text = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
    secs = sections(text)
    seen_h, seen_b = datum_aus_git()
    cdates = datum_aus_commits()
    heute = datetime.date.today().isoformat()
    big = (10 ** 6, heute)
    out = []
    n = len(secs)
    for pos, (h, b) in enumerate(secs):
        cands = [seen_h.get(norm(h), big)]
        fl = first_line(b)
        if fl and fl in seen_b:
            cands.append(seen_b[fl])
        idx, d = min(cands)
        for k in produkt_versionen(h):
            if k in cdates and cdates[k] < d:
                d = cdates[k]
        if re.match(r"^\d", h):  # frühe Abschnitte hießen nur "1.8.0"
            h = "Pagurus OS " + h
        out.append({"head": h, "body": b, "date": d, "key": (idx, n - pos), "src": "CHANGELOG.md"})
    # Datumsfolge glätten: ein Abschnitt kann nicht älter sein als ein später hinzugefügter darunter
    out.sort(key=lambda e: e["key"])
    for f in sorted(glob.glob(os.path.join(ROOT, "docs", "changelog", "*.md"))):
        for pos, (h, b) in enumerate(sections(open(f, encoding="utf-8").read())):
            m = re.search(r"<!--\s*datum:\s*(\d{4}-\d{2}-\d{2})\s*-->", b)
            if not m:
                print(f"WARNUNG: {f}: '{h}' ohne <!-- datum: … -->", file=sys.stderr)
                continue
            b = re.sub(r"<!--\s*datum:[^>]*-->\n?", "", b).strip("\n")
            out.append({"head": h, "body": b, "date": m.group(1), "key": (10 ** 7, pos),
                        "src": os.path.relpath(f, ROOT)})
    order = {id(e): i for i, e in enumerate(out)}
    out.sort(key=lambda e: (e["date"], order[id(e)]))
    return out


PRODUKTE = [  # (Name, Regex auf einen Teil der Überschrift)
    ("RiffOS-Firmware (Pagurus OS)", r"^(?:(?:pagurus|hermit|shelly gen1) os |firmware )?(\d+\.\d+(?:\.\d+)?)\b"),
    ("Pagurus Cloud", r"^(?:pagurus|hermit) cloud (\d+\.\d+(?:\.\d+)?)"),
    ("Pagurus Portal", r"^pagurus portal (\d+\.\d+(?:\.\d+)?)"),
    ("Pagurus App (Android)", r"^pagurus app (\d+\.\d+(?:\.\d+)?)"),
    ("RiffControl (Fernseher)", r"^(?:riffcontrol|pagurus tv) (\d+\.\d+(?:\.\d+)?)"),
    ("RiffBeat (Fernseher)", r"^riffbeat (\d+\.\d+(?:\.\d+)?)"),
    ("RiffBeat (Handy)", r"^riffbeat fürs handy (\d+\.\d+(?:\.\d+)?)"),
    ("RiffSDR (Fernseher)", r"^riffsdr (\d+\.\d+(?:\.\d+)?)"),
    ("RiffSDR (Handy)", r"^riffsdr fürs handy (\d+\.\d+(?:\.\d+)?)"),
    ("Türspion-App", r"^türspion-app (\d+\.\d+(?:\.\d+)?)"),
    ("Pagurus Werkzeug", r"^pagurus werkzeug (\d+\.\d+(?:\.\d+)?)"),
    ("Scanner", r"^(?:pagurus|hermit) scanner (\d+\.\d+(?:\.\d+)?)"),
]


def stand(entries):
    best = {}
    for e in entries:
        for part in e["head"].split(" / "):
            p = part.strip().lower()
            for name, rx in PRODUKTE:
                m = re.match(rx, p)
                if m and not ("cloud" in p and name.startswith("RiffOS")):
                    v = tuple(int(x) for x in m.group(1).split("."))
                    if name not in best or v > best[name][0]:
                        best[name] = (v, e["date"])
                    break
    return best


def dat(d):
    y, m, t = (int(x) for x in d.split("-"))
    return f"{t}. {MONATE[m - 1]} {y}"


def demote(body):
    return re.sub(r"^(#{2,5}) ", lambda m: "#" + m.group(1) + " ", body, flags=re.M)


def markdown(entries):
    best = stand(entries)
    tage = sorted({e["date"] for e in entries})
    L = ["# RiffOS – Gesamt-Changelog", "",
         "Alle Änderungen an RiffOS von Anfang an: Firmware (Pagurus OS), Pagurus Cloud, Portal, Apps "
         "(Android, TV, Türspion), Werkzeug/Flasher und Zubehör. Älteste Änderung zuerst – jede neue "
         "Version wird unten angehängt.", "",
         f"Stand: {dat(entries[-1]['date'])} · {len(entries)} Einträge · {len(tage)} Tage "
         f"({dat(tage[0])} bis {dat(tage[-1])})", "",
         "*Wird automatisch erzeugt (`tools/gesamt_changelog.py`) aus `CHANGELOG.md` samt Git-Historie und "
         "`docs/changelog/`. Bitte nicht von Hand ändern.*", "",
         "## Aktueller Stand", "", "| Produkt | Version | seit |", "|---|---|---|"]
    for name, _ in PRODUKTE:
        if name in best:
            v, d = best[name]
            L.append(f"| {name} | {'.'.join(map(str, v))} | {dat(d)} |")
    L += [""]
    cur = None
    for e in entries:
        if e["date"][:7] != (cur or "")[:7]:
            y, m = e["date"][:4], int(e["date"][5:7])
            L += [f"## {MONATE[m - 1]} {y}", ""]
        if e["date"] != cur:
            cur = e["date"]
            L += [f"### {dat(cur)}", ""]
        L += [f"#### {e['head']}", ""]
        if e["body"]:
            L += [re.sub(r"^#{2,6} ", "##### ", e["body"], flags=re.M), ""]
    return "\n".join(L).rstrip() + "\n"


CSS = """
@page { size: A4; margin: 16mm 14mm 16mm 14mm; }
body { font-family: "DejaVu Sans", Arial, sans-serif; font-size: 9.5pt; line-height: 1.38; color: #1d2733; }
h1 { font-size: 22pt; color: #0b5c6b; margin: 0 0 6pt; }
h2 { font-size: 15pt; color: #0b5c6b; border-bottom: 2px solid #0b5c6b; padding-bottom: 2pt; margin: 18pt 0 6pt;
     break-after: avoid; }
h3 { font-size: 11.5pt; color: #fff; background: #0b5c6b; padding: 3pt 7pt; border-radius: 3pt; margin: 12pt 0 4pt;
     break-after: avoid; }
h4 { font-size: 10.5pt; color: #0b5c6b; margin: 8pt 0 2pt; break-after: avoid; }
h5, h6 { font-size: 9.5pt; margin: 6pt 0 2pt; }
ul { margin: 2pt 0 4pt 0; padding-left: 15pt; } li { margin: 1pt 0; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8.5pt; background: #eef3f5; padding: 0 2pt; border-radius: 2pt; }
pre { background: #eef3f5; padding: 5pt; font-size: 8pt; white-space: pre-wrap; }
table { border-collapse: collapse; margin: 4pt 0 8pt; } td, th { border: 1px solid #b9c9cf; padding: 2pt 8pt; text-align: left; }
th { background: #dbe8ec; } p { margin: 3pt 0; }
"""


def to_html(md):
    import markdown as mdlib
    body = mdlib.markdown(md, extensions=["tables", "sane_lists"])
    return ("<!DOCTYPE html><html lang=de><head><meta charset=utf-8><title>RiffOS – Gesamt-Changelog</title>"
            f"<style>{CSS}</style></head><body>{body}</body></html>")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "GESAMT-CHANGELOG.md"))
    ap.add_argument("--html")
    a = ap.parse_args()
    md = markdown(eintraege())
    open(a.out, "w", encoding="utf-8").write(md)
    if a.html:
        open(a.html, "w", encoding="utf-8").write(to_html(md))
    print(f"{a.out}: {md.count(chr(10) + '#### ')} Einträge")


if __name__ == "__main__":
    main()
