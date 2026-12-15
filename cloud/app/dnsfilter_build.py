# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 D.Koch – Pagurus OS
"""Werbefilter (DNS): Filterlisten laden, lesen und fuer den DNS-Dienst zusammenbauen.

Laeuft als eigener Prozess (python -I dnsfilter_build.py <ordner>), damit der Speicher fuer das Einlesen grosser
Listen danach wieder frei ist. Nur Standardbibliothek. Ablauf:
  job.json      schreibt die Cloud: Listen {id, url, on, fetch}, Zeitlimit
  lists/<id>.txt  je Liste die gelesenen Domains (eine je Zeile, Ausnahmen mit "@@" davor)
  block.bin     fuer den DNS-Dienst: Kopf + sortierte 64-Bit-Hashes (blake2b) aller gesperrten Domains, danach die
                Ausnahmen aus den Listen. Eine Domain sperrt auch alle Unterdomains (wie Technitium/AdGuard ||x^).
  result.json   je Liste Anzahl, Stand, Fehler

Erkannte Formate: Adblock/AdGuard (||domain^, @@||domain^, $important), Hosts (0.0.0.0 domain), reine Domains.
Regex, Platzhalter mitten im Namen und Modifikatoren wie $client/$dnsrewrite werden uebersprungen (gezaehlt).
"""
import array
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

MAGIC = b"PGF1"
MAX_BYTES = 64 * 1024 * 1024          # eine Liste hoechstens so gross (Schutz vor Fehlgriffen)
DOM_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+(?=[a-z0-9-]*[a-z])[a-z0-9-]{2,63}$")
HOSTS_IP = {"0.0.0.0", "127.0.0.1", "::", "::1", "0", "::0", "0:0:0:0:0:0:0:0"}
SKIP = {"localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost", "ip6-loopback",
        "ip6-localnet", "ip6-mcastprefix", "ip6-allnodes", "ip6-allrouters", "ip6-allhosts", "0.0.0.0"}
OK_MODS = {"important", "third-party", "3p", "all", "document", "popup"}


def h64(name):
    """64-Bit-Hash eines Namens (klein, ohne Punkt am Ende). Gleich im DNS-Dienst (pagurus_dhcp.py)."""
    return int.from_bytes(hashlib.blake2b(name.encode("ascii", "ignore"), digest_size=8).digest(), "little")


def clean(d):
    """Domain pruefen/normalisieren, sonst ''."""
    d = d.strip().lower().rstrip(".")
    if d.startswith("*."):
        d = d[2:]
    elif d.startswith("."):
        d = d[1:]
    if d in SKIP or not DOM_RE.match(d):
        try:                                            # Umlaut-Domains → Punycode
            p = d.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            return ""
        return p if p != d and DOM_RE.match(p) and p not in SKIP else ""
    return d


def parse_line(s):
    """(art, domain): art 'b' = sperren, 'a' = Ausnahme, '' = Kommentar/leer, '?' = nicht unterstuetzt."""
    s = s.strip()
    if not s or s[0] in "!#[" or s.startswith("//"):
        return "", ""
    allow = False
    if s.startswith("@@"):
        allow, s = True, s[2:]
    if s[0] == "/" and s.endswith("/") and len(s) > 2:
        return "?", ""                                  # Regex
    if s.startswith("||") or s.startswith("|") or s.endswith("^") or "$" in s or s[0] == ".":
        mods = ""
        if "$" in s:
            s, _, mods = s.partition("$")
            if any(m.strip().lstrip("~") not in OK_MODS for m in mods.split(",") if m.strip()):
                return "?", ""
        s = s.lstrip("|")
        s = s.rstrip("|")
        if s.endswith("^"):
            s = s[:-1]
        if "/" in s or "^" in s or ":" in s:
            return "?", ""
        if "*" in s.replace("*.", "", 1 if s.startswith("*.") else 0):
            return "?", ""
        d = clean(s)
        return ("a" if allow else "b", d) if d else ("?", "")
    if allow:
        d = clean(s)
        return ("a", d) if d else ("?", "")
    if "#" in s:                                        # Hosts: Kommentar am Zeilenende
        s = s.split("#", 1)[0].strip()
        if not s:
            return "", ""
    parts = s.split()
    if len(parts) >= 2 and all(p in SKIP for p in parts[1:]):
        return "", ""                                   # localhost, broadcasthost …
    if len(parts) >= 2 and (parts[0] in HOSTS_IP or re.match(r"^[\d.]+$|:", parts[0])):
        if parts[0] not in HOSTS_IP:                    # Hosts-Eintrag auf eine echte IP = Umleitung, keine Sperre
            return "?", ""
        out = [clean(p) for p in parts[1:]]
        out = [d for d in out if d]
        if not out:
            return ("", "") if parts[1] in SKIP else ("?", "")
        return "b", out[0] if len(out) == 1 else out
    if len(parts) == 1:
        if "*" in (s[2:] if s.startswith("*.") else s):
            return "?", ""
        d = clean(s)
        return ("b", d) if d else ("?", "")
    return "?", ""


def parse_text(text):
    """→ (sperren: set, ausnahmen: set, uebersprungen: int)"""
    block, allow, bad = set(), set(), 0
    for line in text.splitlines():
        k, d = parse_line(line)
        if k == "b":
            if isinstance(d, list):
                block.update(d)
            else:
                block.add(d)
        elif k == "a":
            allow.add(d)
        elif k == "?":
            bad += 1
    return block, allow, bad


def fetch(url, timeout, etag="", modified=""):
    """→ (status, text, etag, last_modified). status 304 = unveraendert."""
    req = urllib.request.Request(url, headers={"User-Agent": "Pagurus-DNS-Filter/1.0", "Accept-Encoding": "identity"})
    if etag:
        req.add_header("If-None-Match", etag)
    if modified:
        req.add_header("If-Modified-Since", modified)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read(MAX_BYTES + 1)
            if len(b) > MAX_BYTES:
                raise ValueError(f"Liste größer als {MAX_BYTES // 1048576} MB")
            if b[:2] == b"\x1f\x8b":
                import gzip
                b = gzip.decompress(b)
            return 200, b.decode("utf-8", "replace"), r.headers.get("ETag") or "", r.headers.get("Last-Modified") or ""
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, "", etag, modified
        raise


def write_list(path, block, allow):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="ascii", errors="ignore") as f:
        for d in sorted(block):
            f.write(d + "\n")
        for d in sorted(allow):
            f.write("@@" + d + "\n")
    os.replace(tmp, path)


def read_list(path):
    """Hashes einer gespeicherten Liste → (block: array Q, allow: array Q)."""
    b, a = array.array("Q"), array.array("Q")
    with open(path, encoding="ascii", errors="ignore") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("@@"):
                a.append(h64(line[2:]))
            elif line:
                b.append(h64(line))
    return b, a


def _sorted_unique(arr):
    s = sorted(arr)
    out = array.array("Q")
    last = None
    for x in s:
        if x != last:
            out.append(x)
            last = x
    return out


def build(base, job):
    lists_dir = base / "lists"
    lists_dir.mkdir(parents=True, exist_ok=True)
    timeout = float(job.get("timeout") or 60)
    res = {"ts": round(time.time()), "lists": {}}
    for L in job.get("lists") or []:
        lid = re.sub(r"[^a-z0-9_-]", "", str(L.get("id") or ""))
        if not lid:
            continue
        p = lists_dir / f"{lid}.txt"
        r = {"ok": p.exists(), "err": ""}
        if L.get("fetch") and L.get("url"):
            t0 = time.time()
            try:
                st, text, etag, mod = fetch(L["url"], timeout, L.get("etag") or "" if p.exists() else "",
                                            L.get("modified") or "" if p.exists() else "")
                r.update(fetched=round(time.time()), etag=etag, modified=mod)
                if st == 200:
                    block, allow, bad = parse_text(text)
                    del text
                    if not block and not allow:
                        raise ValueError("keine Domains gefunden (falsches Format?)")
                    write_list(p, block, allow)
                    r.update(count=len(block), allow=len(allow), skipped=bad, changed=round(time.time()))
                    del block, allow
                r["ok"], r["sec"] = True, round(time.time() - t0, 1)
            except Exception as e:
                r["err"] = (str(getattr(e, "reason", "") or e) or e.__class__.__name__)[:200]
        res["lists"][lid] = r
    # zusammenbauen: alle eingeschalteten Listen
    blk, alw = array.array("Q"), array.array("Q")
    used = []
    for L in job.get("lists") or []:
        lid = re.sub(r"[^a-z0-9_-]", "", str(L.get("id") or ""))
        p = lists_dir / f"{lid}.txt"
        if not L.get("on") or not p.exists():
            continue
        try:
            b, a = read_list(p)
        except OSError as e:
            res["lists"].setdefault(lid, {})["err"] = str(e)[:200]
            continue
        res["lists"].setdefault(lid, {})["loaded"] = len(b)
        blk.extend(b)
        alw.extend(a)
        used.append(lid)
        del b, a
    blk = _sorted_unique(blk)
    alw = _sorted_unique(alw)
    tmp = base / "block.tmp"
    with open(tmp, "wb") as f:
        f.write(MAGIC + len(blk).to_bytes(4, "little") + len(alw).to_bytes(4, "little"))
        if sys.byteorder != "little":
            blk.byteswap()
            alw.byteswap()
        blk.tofile(f)
        alw.tofile(f)
    os.replace(tmp, base / "block.bin")
    res.update(total=len(blk), allow=len(alw), used=used, bytes=12 + 8 * (len(blk) + len(alw)),
               built=round(time.time()))
    return res


def main():
    base = Path(sys.argv[1])
    job = json.loads((base / "job.json").read_text())
    res = build(base, job)
    tmp = base / "result.tmp"
    tmp.write_text(json.dumps(res))
    os.replace(tmp, base / "result.json")


if __name__ == "__main__":
    main()
