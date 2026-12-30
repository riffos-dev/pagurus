"""Omada steuern (Teil des Plugins Omada, siehe omada.py): WLAN ein/aus, Name, Kennwort, Funkkanal, Neustart von Geraeten,
PoE-Ports, Clients sperren, LEDs. VLANs, Firewall und alles Uebrige bleiben im Omada-Controller.

Was sich schalten laesst, ist auch Ziel in Regeln, Zeitplaenen, Szenen und Tastern:
  omada:<controller>/ssid/<standort>/<ssid-id>        on | off | toggle
  omada:<controller>/dev/<standort>/<mac>             reboot
  omada:<controller>/poe/<standort>/<mac>/<port>      on | off | toggle | reboot (aus, kurz warten, ein)
  omada:<controller>/client/<standort>/<mac>          on (darf ins Netz) | off (gesperrt) | toggle
  omada:<controller>/led/<standort>                   on | off | toggle
Der Zugang braucht dafuer eine Rolle mit Schreibrecht; mit einer Leserolle lehnt der Controller ab.
"""
import re
import threading
import time

from core import set_setting, setting

CTL_S = 60                 # s: so oft WLANs, PoE-Ports, gesperrte Clients neu lesen
POE_OFF_S = 8              # s stromlos beim Neustart eines PoE-Ports
KINDS = ("ssid", "dev", "poe", "client", "led")
MODES = {"ssid": ("on", "off", "toggle"), "dev": ("reboot",), "poe": ("on", "off", "toggle", "reboot"),
         "client": ("on", "off", "toggle"), "led": ("on", "off", "toggle")}
SEC = {0: "offen", 2: "WPA-Enterprise", 3: "WPA-Personal", 4: "PPSK", 5: "PPSK (RADIUS)"}
# Felder von „SSID basic config“: alle mitschicken, die der Controller liefert, sonst setzt er sie zurueck
BASIC = ("autoWanAccess", "band", "broadcast", "condBroadcastCtrl", "enable11r", "enhancedIotConnectivity", "entSetting",
         "greEnable", "guestNetEnable", "hidePwd", "mloEnable", "name", "oweEnable", "pmfMode", "ppskSetting",
         "prohibitWifiShare", "pskSetting", "security", "sharingNetwork", "showOnScreen", "vlanEnable", "vlanId",
         "vlanSetting")
RADIO = (("radioSetting2g", "2,4 GHz", 0), ("radioSetting5g", "5 GHz", 1), ("radioSetting5g1", "5 GHz-1", 1),
         ("radioSetting5g2", "5 GHz-2", 2), ("radioSetting6g", "6 GHz", 3))
WIDTH = {2: 20, 3: 40, 5: 80, 7: 160, 9: 240, 10: 320}      # Code -> MHz; 4, 6, 8 = automatisch
_poe_lock = threading.Lock()
_act_lock = threading.Lock()


# ======================= Lesen =======================
def _omada():
    import omada
    return omada


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _dash(mac):
    return "-".join(mac[i:i + 2] for i in range(0, 12, 2)).upper()


def _ssids(api, site):
    """Liste der WLANs. Je nach Controller-Version kommt sie flach (v1 mit Kopfzeile api-version v2 oder unter /openapi/v2)
    oder nur als WLAN-Gruppen mit Namen – dann je Gruppe nachfragen."""
    base, err, groups = f"sites/{site}/wireless-network", None, []
    for v, h in (("v1", {"api-version": "v2"}), ("v2", None)):
        try:
            out = [x for x in api.pages("GET", f"/openapi/{v}/{{cid}}/{base}/ssids", 100, headers=h) if isinstance(x, dict)]
        except RuntimeError as e:
            err = err or e
            continue
        if any("ssidEnable" in x for x in out):
            return _ssid_rows(out, "")
        groups = groups or [x for x in out if "ssidList" in x]
        err = None
    if not groups:
        for h in ({"api-version": "v2"}, None):
            try:
                r = api.call("GET", f"/openapi/v1/{{cid}}/{base}/wlans?page=1&pageSize=100", headers=h)
            except RuntimeError as e:
                err = err or e
                continue
            r = r.get("gridWlanGroup") or r if isinstance(r, dict) else r
            groups = [x for x in (r.get("data") or [] if isinstance(r, dict) else r or []) if isinstance(x, dict)]
            if groups:
                break
    out = []
    for g in groups:
        w = str(g.get("wlanId") or g.get("id") or "")
        if w:
            out += _ssid_rows(api.pages("GET", f"/openapi/v1/{{cid}}/{base}/wlans/{w}/ssids", 100), w)
    if not groups and err:
        raise err
    seen = set()                                 # dasselbe WLAN kann in mehreren Gruppen stehen
    return [x for x in out if not (x["id"] in seen or seen.add(x["id"]))]


def _ssid_rows(rows, wlan):
    return [{"id": str(s.get("ssidId") or s.get("id")), "wlan": wlan, "name": s.get("name") or s.get("ssidName") or "?",
             "on": s.get("ssidEnable") is not False, "guest": bool(s.get("guestNetEnable")),
             "hidden": s.get("broadcast") is False, "band": _i(s.get("band")) or 0, "sec": SEC.get(_i(s.get("security")), "")}
            for s in rows if s.get("id") or s.get("ssidId")]


def _poe(api, site):
    om, out = _omada(), []
    for p in api.pages("GET", f"/openapi/v1/{{cid}}/sites/{site}/switches/ports/poe-info", 1000):
        mac = om.norm_mac(p.get("switchMac"))
        if not mac or not p.get("supportPoe") or _i(p.get("port")) is None:
            continue
        w = p.get("power")
        out.append({"mac": mac, "sw": p.get("switchName") or "Switch", "port": int(p["port"]),
                    "name": p.get("portName") or f"Port {p['port']}", "on": _i(p.get("poe")) != 0,
                    "w": round(float(w), 1) if isinstance(w, (int, float)) else None,
                    "link": _i(p.get("connectedStatus")) == 0})
    return sorted(out, key=lambda p: (p["sw"], p["port"]))


def _blocked(api, site):
    om = _omada()
    if api.clients_v != "v2":
        return []
    return [{"mac": om.norm_mac(e.get("mac")), "name": e.get("name") or e.get("hostName") or ""}
            for e in api.pages("POST", f"/openapi/v2/{{cid}}/sites/{site}/clients", 1000, {"scope": 3})
            if om.norm_mac(e.get("mac")) and e.get("blocked") is not False]


def _led(api, site):
    v = (api.call("GET", f"/openapi/v1/{{cid}}/sites/{site}/led") or {}).get("enable")
    return v if isinstance(v, bool) else None


def refresh(c, st, api, site, force=False):
    """Schaltbares eines Standorts lesen. Was der Controller nicht hergibt, steht in err, der Rest bleibt nutzbar."""
    ctl = st.setdefault("ctl", {})
    x = ctl.get(site)
    if x and not force and time.time() - x["ts"] < CTL_S:
        return x
    n = {"ts": time.time(), "err": {}}
    for key, fn in (("ssids", _ssids), ("poe", _poe), ("blocked", _blocked), ("led", _led)):
        try:
            n[key] = fn(api, site)
        except OSError:
            raise                                        # Controller weg: das meldet poll()
        except Exception as e:                           # unerwartete Antwort darf Abfrage und Meldungen nicht aufhalten
            n["err"][key] = (str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}")[:200]
            n[key] = (x or {}).get(key, None if key == "led" else [])
    ctl[site] = n
    _remember(c, st, site, n)
    return n


def _remember(c, st, site, n):
    """Namen merken: Regeln sollen auch lesbar sein, solange der Controller nicht antwortet."""
    names = {tid(c["id"], "ssid", site, s["id"]): f"WLAN {s['name']}" for s in n["ssids"]}
    names.update({tid(c["id"], "poe", site, p["mac"], p["port"]): f"PoE {p['sw']} {p['name']}" for p in n["poe"]})
    s = next((s for s in st["sites"] if s["id"] == site), None) or {}
    names.update({tid(c["id"], "dev", site, d["mac"]): d["name"] for d in s.get("devices") or []})
    names[tid(c["id"], "led", site)] = "LEDs der Omada-Geräte" + (f" ({s['name']})" if len(st["sites"]) > 1 else "")
    old = setting("omada_names") or {}
    if any(old.get(k) != v for k, v in names.items()):
        set_setting("omada_names", {**old, **names})


# ======================= Ziele =======================
def tid(cid, kind, site, *ref):
    return "omada:" + "/".join([cid, kind, site] + [str(r) for r in ref])


def parse(target):
    """-> (controller-id, art, standort, ref, port) oder None"""
    p = str(target or "")[6:].split("/") if str(target or "").startswith("omada:") else []
    if len(p) < 3 or p[1] not in KINDS or not all(re.fullmatch(r"[A-Za-z0-9_\-]+", x) for x in p):
        return None
    if len(p) != {"led": 3, "poe": 5}.get(p[1], 4):
        return None
    if p[1] in ("dev", "poe", "client") and not re.fullmatch(r"[0-9a-f]{12}", p[3]):
        return None
    if p[1] == "poe" and not p[4].isdigit():
        return None
    return p[0], p[1], p[2], p[3] if len(p) > 3 else "", p[4] if len(p) > 4 else ""


def mode_ok(target, mode):
    t = parse(target)
    return bool(t and mode in MODES[t[1]])


def favs():
    return [f for f in setting("omada_favs") or [] if isinstance(f, dict) and parse(f.get("t"))]


def label(target):
    f = next((f for f in favs() if f["t"] == target), None)
    return (f and f["name"]) or (setting("omada_names") or {}).get(target) or "Omada (nicht mehr vorhanden)"


def targets():
    """Auswahl fuer Regeln, Zeitplaene, Szenen. Clients nur, wenn sie dafuer angehakt sind – sonst waeren es Hunderte."""
    om = _omada()
    if not om.ENABLED:
        return []
    out, seen = [], set()

    def add(t, k, n):
        if t not in seen:
            seen.add(t)
            out.append({"t": t, "k": k, "n": n})
    for c in om.cfg()["controllers"]:
        st = om.ST.get(c["id"]) or {}
        for s in st.get("sites") or []:
            x = (st.get("ctl") or {}).get(s["id"]) or {}
            wo = f" ({s['name']})" if len(st["sites"]) > 1 else ""
            for w in x.get("ssids") or []:
                add(tid(c["id"], "ssid", s["id"], w["id"]), "ssid", f"WLAN {w['name']}{wo}")
            for d in s.get("devices") or []:
                add(tid(c["id"], "dev", s["id"], d["mac"]), "dev", f"{d['name']}{wo}")
            for p in x.get("poe") or []:
                add(tid(c["id"], "poe", s["id"], p["mac"], p["port"]), "poe", f"PoE {p['sw']} {p['name']}{wo}")
            if x.get("led") is not None:
                add(tid(c["id"], "led", s["id"]), "led", f"LEDs der Omada-Geräte{wo}")
    for f in favs():
        add(f["t"], "client", f["name"])
    return out


# ======================= Schalten =======================
HINT = ((r"permission|not authorized|no access|privilege|forbidden|HTTP 403",
         "der Zugang darf nur lesen – im Controller beim Open-API-Zugang eine Rolle mit Schreibrecht wählen"),
        (r"profile.?override",
         "der Port folgt noch seinem Profil – im Controller am Switch-Port „Profil überschreiben“ einschalten"),
        (r"unsupported path|HTTP 404", "das kann diese Controller-Version nicht"))


def explain(e):
    s = str(e)
    return next((f"{t} (Controller: {s})" for rx, t in HINT if re.search(rx, s, re.I)), s)


def _ctx(cid):
    om = _omada()
    c = next((x for x in om.cfg()["controllers"] if x["id"] == cid), None)
    if not c or not om.ready(c):
        raise RuntimeError("Controller ist nicht mehr eingetragen")
    return c, om.ST.setdefault(cid, om._new_st()), om.api_of(c)


def act(target, mode):
    """Schalten; Fehler als RuntimeError. Danach ist der neue Stand gelesen."""
    if not _omada().ENABLED:
        raise RuntimeError("Plugin Omada ist nicht installiert")
    t = parse(target)
    if not t or mode not in MODES[t[1]]:
        raise RuntimeError("Aktion passt nicht zum Ziel")
    cid, kind, site, ref, port = t
    c, st, api = _ctx(cid)
    base = f"/openapi/v1/{{cid}}/sites/{site}"
    try:
        if kind == "dev":
            api.call("POST", f"{base}/devices/{_dash(ref)}/reboot")
            return
        if kind == "poe":
            url = f"{base}/switches/{_dash(ref)}/ports/{port}/poe-mode"
            if mode == "reboot":
                _poe_restart(target, api, url)
            else:
                on = mode == "on" if mode != "toggle" else not _state(refresh(c, st, api, site, True), kind, ref, port)
                _poe_forget(target)                      # von Hand geschaltet: laufenden Neustart nicht mehr beenden
                api.call("PUT", url, {"poeMode": int(on)})
        else:
            with _act_lock:                              # zweimal „umschalten“ kurz hintereinander: nacheinander
                on = mode == "on" if mode != "toggle" else not _state(refresh(c, st, api, site, True), kind, ref)
                if kind == "ssid":
                    api.call("PATCH", f"{base}/wireless-network/ssids/{ref}/enable", {"ssidEnable": on})
                elif kind == "led":
                    api.call("PUT", f"{base}/led", {"enable": on})
                else:
                    api.call("POST", f"{base}/clients/{_dash(ref)}/{'unblock' if on else 'block'}")
                refresh(c, st, api, site, True)
            return
        refresh(c, st, api, site, True)
    except (RuntimeError, OSError) as e:
        raise RuntimeError(explain(e))


def _state(x, kind, ref, port=""):
    if kind in x["err"] or kind + "s" in x["err"] or kind == "client" and "blocked" in x["err"]:
        raise RuntimeError("Zustand unbekannt, umschalten geht nicht")
    if kind == "led":
        return bool(x["led"])
    if kind == "poe":
        p = next((p for p in x["poe"] if p["mac"] == ref and str(p["port"]) == port), None)
        if not p:
            raise RuntimeError("Port gibt es nicht mehr")
        return p["on"]
    if kind == "client":
        return not any(b["mac"] == ref for b in x["blocked"])
    s = next((s for s in x["ssids"] if s["id"] == ref), None)
    if not s:
        raise RuntimeError("WLAN gibt es nicht mehr")
    return s["on"]


def switch(target, mode):
    """Aus engine.do_switch: Fehlerliste."""
    try:
        act(target, mode)
        return []
    except RuntimeError as e:
        return [f"{label(target)}: {e}"]


# PoE-Neustart: „noch einschalten“ steht in den Einstellungen, damit der Port auch nach einem Neustart der Cloud mitten
# in den Sekunden ohne Strom wieder angeht.
def _poe_pending(target, add):
    with _poe_lock:
        p = [t for t in setting("omada_poe") or [] if t != target]
        had = len(p) != len(setting("omada_poe") or [])
        set_setting("omada_poe", p + [target] if add else p)
        return had


def _poe_forget(target):
    if target in (setting("omada_poe") or []):
        _poe_pending(target, False)


def _poe_restart(target, api, url):
    _poe_pending(target, True)
    try:
        api.call("PUT", url, {"poeMode": 0})
    except RuntimeError:                                 # abgelehnt: der Port ist noch an
        _poe_pending(target, False)
        raise
    time.sleep(POE_OFF_S)
    if target not in (setting("omada_poe") or []):
        return
    err = None
    for i in range(3):
        try:
            api.call("PUT", url, {"poeMode": 1})
            _poe_pending(target, False)
            return
        except (RuntimeError, OSError) as e:
            err = e
            time.sleep(2)
    raise RuntimeError(f"Port ist noch aus, die Cloud versucht es weiter ({err})")


def poe_resume(c, api, running_since):
    """Nach jeder Abfrage: Ports, die nach einem Neustart noch aus sind, wieder einschalten."""
    for t in list(setting("omada_poe") or []):
        p = parse(t)
        if not p:
            _poe_pending(t, False)
        elif p[0] == c["id"] and time.time() - running_since.setdefault(t, time.time()) > POE_OFF_S + 30:
            try:
                api.call("PUT", f"/openapi/v1/{{cid}}/sites/{p[2]}/switches/{_dash(p[3])}/ports/{p[4]}/poe-mode", {"poeMode": 1})
                _poe_pending(t, False)
                running_since.pop(t, None)
            except (RuntimeError, OSError) as e:
                print(f"Omada: {label(t)} bleibt aus: {e}", flush=True)
    for t in [t for t in running_since if t not in (setting("omada_poe") or [])]:
        running_since.pop(t, None)


# ======================= WLAN bearbeiten =======================
def _ssid_url(st, site, sid):
    """-> (Lesen, Schreiben). WLANs, die nur ueber ihre Gruppe lesbar waren, liegen unter dem aelteren Weg."""
    base = f"/openapi/v1/{{cid}}/sites/{site}/wireless-network"
    w = next((x["wlan"] for x in ((st["ctl"].get(site) or {}).get("ssids") or []) if x["id"] == sid), "")
    if w:
        return f"{base}/wlans/{w}/ssids/{sid}", f"{base}/wlans/{w}/ssids/{sid}/update-basic-config"
    return f"{base}/ssids/{sid}", f"{base}/ssids/{sid}/basic-config"


def _key_known(d):
    k = (d.get("pskSetting") or {}).get("securityKey")
    return bool(k) and set(str(k)) != {"*"}


def ssid_get(cid, site, sid):
    _, st, api = _ctx(cid)
    try:
        d = api.call("GET", _ssid_url(st, site, sid)[0]) or {}
    except (RuntimeError, OSError) as e:
        raise RuntimeError(explain(e))
    return {"name": d.get("name") or "", "hidden": d.get("broadcast") is False, "guest": bool(d.get("guestNetEnable")),
            "band": _i(d.get("band")) or 0, "sec": SEC.get(_i(d.get("security")), "?"), "psk": _i(d.get("security")) == 3,
            "key_known": _key_known(d), "vlan": d.get("vlanId") if d.get("vlanEnable") else None}


def ssid_save(cid, site, sid, new):
    """new: {name?, key?, hidden?}. Alles andere geht unveraendert zurueck und wird danach verglichen."""
    c, st, api = _ctx(cid)
    try:
        with _act_lock:
            get, put = _ssid_url(st, site, sid)
            d = api.call("GET", get) or {}
            if "name" not in d or "security" not in d:
                raise RuntimeError("der Controller liefert die Einstellungen dieses WLANs nicht vollständig, nichts geändert")
            body = {k: d[k] for k in BASIC if d.get(k) is not None}
            if new.get("name"):
                body["name"] = new["name"]
            if new.get("hidden") is not None:
                body["broadcast"] = not new["hidden"]
            if _i(d.get("security")) == 3:
                if new.get("key"):
                    body["pskSetting"] = {**(d.get("pskSetting") or {}), "securityKey": new["key"]}
                elif not _key_known(d):
                    raise RuntimeError("der Controller gibt das Kennwort nicht heraus – bitte das Kennwort mit eintragen, "
                                       "nichts geändert")
            elif new.get("key"):
                raise RuntimeError("dieses WLAN hat kein gemeinsames Kennwort")
            if body == {k: d[k] for k in BASIC if d.get(k) is not None}:
                return []
            api.call("PATCH", put, body)
            n = api.call("GET", get) or {}
            refresh(c, st, api, site, True)
    except (RuntimeError, OSError) as e:
        raise RuntimeError(explain(e))
    # nur die Namen der Felder melden, nie Werte: dort steht auch das Kennwort
    return [k for k in body if n.get(k) != body[k] and not (k == "pskSetting" and not _key_known(n))]


# ======================= Funk je Access Point =======================
def _channels(api, site, mac):
    out = {}
    for r in api.call("GET", f"/openapi/v1/{{cid}}/sites/{site}/aps/{_dash(mac)}/available-channel") or []:
        out[_i(r.get("radioId"))] = [{"ch": _i(x.get("channel")), "idx": _i(x.get("index")), "freq": _i(x.get("freq")),
                                      "w": [w for w in x.get("availableChannelWidthList") or [] if isinstance(w, int)]}
                                     for x in r.get("apChannelDetailList") or []
                                     if _i(x.get("channel")) and _i(x.get("index")) is not None]
    return out


def _radio_view(key, band, rid, r, chans):
    ci = _i(r.get("channel")) or 0
    ch = (next((x for x in chans if x["freq"] and x["freq"] == _i(r.get("freq"))), None)
          or next((x for x in chans if x["idx"] == ci), None)) if ci else None
    w = _i(r.get("channelWidth"))
    return {"key": key, "band": band, "on": r.get("radioEnable") is not False, "ch": ch["ch"] if ch else 0,
            "ch_unknown": bool(ci and not ch), "width": WIDTH.get(w, 0), "power": _i(r.get("txPowerLevel")),
            "dbm": _i(r.get("txPower")), "chans": [{"ch": x["ch"], "w": x["w"]} for x in chans]}


def _radio_read(api, site, mac):
    cfg = api.call("GET", f"/openapi/v1/{{cid}}/sites/{site}/aps/{_dash(mac)}/radio-config") or {}
    return cfg, _channels(api, site, mac)


def radio_get(cid, site, mac):
    _, _, api = _ctx(cid)
    try:
        cfg, ch = _radio_read(api, site, mac)
    except (RuntimeError, OSError) as e:
        raise RuntimeError(explain(e))
    return [_radio_view(k, b, i, cfg[k], ch.get(i) or []) for k, b, i in RADIO if isinstance(cfg.get(k), dict) and cfg[k]]


def radio_save(cid, site, mac, new):
    """new: {key, on, ch (0 = automatisch), width (MHz, 0 = automatisch), power (0-2, 4)} fuer ein Band."""
    c, st, api = _ctx(cid)
    try:
        with _act_lock:
            cfg, chans = _radio_read(api, site, mac)
            key, _, rid = next((r for r in RADIO if r[0] == new.get("key") and isinstance(cfg.get(r[0]), dict)), (None,) * 3)
            if not key:
                raise RuntimeError("dieses Band hat der Access Point nicht")
            old, chans = cfg[key], chans.get(rid) or []
            cur = _radio_view(key, "", rid, old, chans)
            r = dict(old)
            if new.get("on") is not None:
                r["radioEnable"] = bool(new["on"])
            if new.get("ch") is not None and new["ch"] != cur["ch"]:
                x = next((x for x in chans if x["ch"] == new["ch"]), None)
                if new["ch"] and not x:
                    raise RuntimeError(f"Kanal {new['ch']} kann dieser Access Point nicht")
                r["channel"], r["freq"] = (str(x["idx"]), x["freq"]) if x else ("0", 0)
            ch = cur["ch"] if new.get("ch") is None else new["ch"]
            w = cur["width"] if new.get("width") is None else new["width"]
            x = next((x for x in chans if x["ch"] == ch), None)
            if (ch, w) != (cur["ch"], cur["width"]) and w and (w not in WIDTH.values() or x and x["w"] and w not in x["w"]):
                raise RuntimeError(f"{w} MHz geht auf diesem Kanal nicht")
            if w != cur["width"]:
                r["channelWidth"] = str(next(k for k, v in WIDTH.items() if v == w) if w else 4 if rid == 0 else 6)
            if new.get("power") is not None and new["power"] != cur["power"]:
                if new["power"] not in (0, 1, 2, 4):
                    raise RuntimeError("Sendeleistung: niedrig, mittel, hoch oder automatisch")
                r["txPowerLevel"] = new["power"]
            if r != old:
                api.call("PATCH", f"/openapi/v1/{{cid}}/sites/{site}/aps/{_dash(mac)}/radio-config", {key: r})
            st["radio_ts"].pop(mac, None)                # Kanal in der Uebersicht bald neu lesen
    except (RuntimeError, OSError) as e:
        raise RuntimeError(explain(e))
    return radio_get(cid, site, mac)
