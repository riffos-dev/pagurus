# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS / Pagurus Cloud
"""UPnP/DLNA-Netzwerkplayer (MediaRenderer): Raspberry Pi mit Volumio/moOde/upmpdcli, WiiM, Bluesound, Yamaha …

Die Cloud ist der Steuerpunkt: SetAVTransportURI + Play mit der Adresse des Titels (Navidrome im Original, also
FLAC), Pause/Stop/Seek ueber AVTransport, Lautstaerke/Stumm ueber RenderingControl. Zustand per GetTransportInfo
und GetPositionInfo (musik.py fragt reihum ab und startet bei Titelende den naechsten).

Geraete per IP: die Cloud schickt ein M-SEARCH direkt an <ip>:1900 (geht auch ueber VLAN-Grenzen, wo Multicast
nicht durchkommt) und liest die Beschreibung (LOCATION). Suche: dasselbe fuer alle Adressen eines /24-Netzes.
"""
import html
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ST_MR = "urn:schemas-upnp-org:device:MediaRenderer:1"
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"
UA = "RiffOS-Cloud/1.0 UPnP/1.0"
_desc = {}                    # ip -> {loc, name, model, avt, rc, at}
_lock = threading.Lock()


def _msearch(ip, timeout=1.5, st=ST_MR):
    """Unicast-M-SEARCH an ip:1900 -> LOCATION oder ''."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\n"
           f"ST: {st}\r\nUSER-AGENT: {UA}\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(msg, (ip, 1900))
        t = time.time()
        while time.time() - t < timeout:
            data, addr = s.recvfrom(4096)
            if addr[0] != ip:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m:
                return m.group(1).decode()
    except OSError:
        pass
    finally:
        s.close()
    return ""


def _strip(tag):
    return tag.split("}", 1)[-1]


def describe(ip, force=False):
    """Beschreibung des Players (gecacht 10 min): {loc, name, model, avt, rc}."""
    d = _desc.get(ip)
    if d and not force and time.time() - d["at"] < 600:
        return d
    loc = _msearch(ip) or _msearch(ip, st="ssdp:all")
    if not loc:
        raise RuntimeError(f"Kein UPnP-Player auf {ip} gefunden")
    with urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": UA}), timeout=5) as r:
        root = ET.fromstring(r.read(512 * 1024))
    base = loc
    for el in root.iter():
        if _strip(el.tag) == "URLBase" and (el.text or "").strip():
            base = el.text.strip()
    out = {"loc": loc, "name": "", "model": "", "avt": "", "rc": "", "at": time.time()}
    for dev in root.iter():
        if _strip(dev.tag) != "device":
            continue
        kids = {_strip(c.tag): c for c in dev}
        dtype = (kids.get("deviceType").text or "") if kids.get("deviceType") is not None else ""
        if "MediaRenderer" in dtype or not out["name"]:
            out["name"] = (kids["friendlyName"].text or "").strip() if "friendlyName" in kids else out["name"]
            out["model"] = (kids["modelName"].text or "").strip() if "modelName" in kids else out["model"]
        sl = kids.get("serviceList")
        if sl is None:
            continue
        for sv in sl:
            f = {_strip(c.tag): (c.text or "").strip() for c in sv}
            if f.get("serviceType", "").startswith("urn:schemas-upnp-org:service:AVTransport:") and not out["avt"]:
                out["avt"] = urllib.parse.urljoin(base, f.get("controlURL", ""))
                out["avt_t"] = f["serviceType"]
            elif f.get("serviceType", "").startswith("urn:schemas-upnp-org:service:RenderingControl:") and not out["rc"]:
                out["rc"] = urllib.parse.urljoin(base, f.get("controlURL", ""))
                out["rc_t"] = f["serviceType"]
    if not out["avt"]:
        raise RuntimeError(f"{ip}: kein AVTransport (kein Player)")
    _desc[ip] = out
    return out


def _soap(url, stype, action, args, timeout=6):
    body = "".join(f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in args)
    env = ('<?xml version="1.0" encoding="utf-8"?>'
           '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
           's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
           f'<u:{action} xmlns:u="{stype}">{body}</u:{action}></s:Body></s:Envelope>').encode()
    req = urllib.request.Request(url, data=env, method="POST", headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{stype}#{action}"', "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(256 * 1024)
    except urllib.error.HTTPError as e:
        txt = e.read(4096).decode("utf-8", "replace")
        m = re.search(r"<errorDescription>(.*?)</errorDescription>", txt)
        raise RuntimeError(f"UPnP {action}: " + (m.group(1) if m else f"HTTP {e.code}"))
    out = {}
    for el in ET.fromstring(raw).iter():
        t = _strip(el.tag)
        if el.text is not None and not list(el):
            out[t] = el.text
    return out


def _avt(ip, action, *args, timeout=6):
    d = describe(ip)
    return _soap(d["avt"], d.get("avt_t", AVT), action, [("InstanceID", 0)] + list(args), timeout)


def _rc(ip, action, *args):
    d = describe(ip)
    if not d["rc"]:
        raise RuntimeError("Player ohne Lautstärkeregelung")
    return _soap(d["rc"], d.get("rc_t", RC), action, [("InstanceID", 0)] + list(args))


MIME = {"flac": "audio/flac", "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg",
        "opus": "audio/ogg", "wav": "audio/wav", "aiff": "audio/aiff", "alac": "audio/mp4", "dsf": "audio/x-dsf"}


def didl(url, title="", artist="", album="", image="", mime="audio/mpeg", dur=0):
    e = lambda v: html.escape(str(v or ""), quote=True)  # noqa: E731
    d = f' duration="{dur // 3600}:{dur % 3600 // 60:02d}:{dur % 60:02d}.000"' if dur else ""
    x = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
         'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
         '<item id="1" parentID="0" restricted="1">'
         f'<dc:title>{e(title)}</dc:title>'
         + (f'<upnp:artist>{e(artist)}</upnp:artist><dc:creator>{e(artist)}</dc:creator>' if artist else "")
         + (f'<upnp:album>{e(album)}</upnp:album>' if album else "")
         + (f'<upnp:albumArtURI>{e(image)}</upnp:albumArtURI>' if image else "")
         + '<upnp:class>object.item.audioItem.musicTrack</upnp:class>'
         f'<res protocolInfo="http-get:*:{mime}:*"{d}>{e(url)}</res></item></DIDL-Lite>')
    return x


def play(ip, url, title="", artist="", album="", image="", mime="audio/mpeg", dur=0):
    try:
        _avt(ip, "Stop")
    except Exception:
        pass
    _avt(ip, "SetAVTransportURI", ("CurrentURI", url),
         ("CurrentURIMetaData", didl(url, title, artist, album, image, mime, dur)), timeout=10)
    _avt(ip, "Play", ("Speed", "1"), timeout=10)


def pause(ip):
    _avt(ip, "Pause")


def resume(ip):
    _avt(ip, "Play", ("Speed", "1"))


def stop(ip):
    _avt(ip, "Stop")


def seek(ip, sec):
    sec = max(0, int(sec))
    _avt(ip, "Seek", ("Unit", "REL_TIME"), ("Target", f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"))


def volume(ip, level=None, muted=None):
    if level is not None:
        _rc(ip, "SetVolume", ("Channel", "Master"), ("DesiredVolume", max(0, min(100, int(level)))))
    if muted is not None:
        _rc(ip, "SetMute", ("Channel", "Master"), ("DesiredMute", 1 if muted else 0))


def _hms(t):
    try:
        p = [float(x) for x in str(t).split(":")]
        return int(p[0] * 3600 + p[1] * 60 + p[2]) if len(p) == 3 else 0
    except ValueError:
        return 0


def status(ip):
    """{ok, state (PLAYING/PAUSED_PLAYBACK/STOPPED/TRANSITIONING/NO_MEDIA_PRESENT), pos, dur, uri, vol, mute, err}"""
    try:
        t = _avt(ip, "GetTransportInfo", timeout=3)
        p = _avt(ip, "GetPositionInfo", timeout=3)
        o = {"ok": True, "state": t.get("CurrentTransportState") or "", "pos": _hms(p.get("RelTime")),
             "dur": _hms(p.get("TrackDuration")), "uri": p.get("TrackURI") or ""}
        try:
            o["vol"] = int(_rc(ip, "GetVolume", ("Channel", "Master")).get("CurrentVolume") or 0)
            o["mute"] = str(_rc(ip, "GetMute", ("Channel", "Master")).get("CurrentMute") or "0") in ("1", "true")
        except Exception:
            o["vol"], o["mute"] = None, False
        return o
    except Exception as e:
        _desc.pop(ip, None) if "Kein UPnP" not in str(e) else None
        return {"ok": False, "err": str(e)[:120], "state": ""}


def scan(nets):
    """Unicast-M-SEARCH an alle Adressen der /24-Netze -> [{ip, n, model}]."""
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.3)
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\n"
           f"ST: {ST_MR}\r\nUSER-AGENT: {UA}\r\n\r\n").encode()
    try:
        for net in nets:
            net = ".".join(str(net).strip().split(".")[:3])
            if net.count(".") != 2:
                continue
            for i in range(1, 255):
                try:
                    s.sendto(msg, (f"{net}.{i}", 1900))
                except OSError:
                    pass
        t = time.time()
        while time.time() - t < 3:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if re.search(rb"(?im)^location:", data):
                found.setdefault(addr[0], True)
    finally:
        s.close()
    out = []
    for ip in found:
        try:
            d = describe(ip, force=True)
            out.append({"ip": ip, "n": d["name"] or ip, "model": d["model"]})
        except Exception:
            pass
    return sorted(out, key=lambda x: tuple(int(p) for p in x["ip"].split(".")))
