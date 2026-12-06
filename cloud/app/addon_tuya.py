"""Add-on Tuya (nicht in der Grundversion): Tuya-Bluetooth-Fuehler ueber das Pagurus Tuya-BLE-Gateway.

Aktiv nur, wenn das Paket tuya-mobile installiert ist (Docker: TUYA=1 in der .env, dann neu bauen;
nativ: pip install -r requirements-tuya.txt). Ohne Add-on ignoriert die Cloud status/tuyable:<n>, und der
Knopf "Tuya-Schluessel …" fehlt.

Tuya-Schluessel (LocalKey + SecKey) ueber den Login der Tuya-/Smart-Life-App holen.

Neuere Tuya-Bluetooth-Firmware (z. B. TH05Y, BLE-Modul 2.0) nimmt die Anmeldung nur mit
LocalKey + SecKey an. Den SecKey liefert die Tuya-Entwickler-Cloud nicht, nur die
App-Schnittstelle. Das Passwort wird nur fuer diesen einen Abruf benutzt und nicht gespeichert.
"""

import importlib.util

AVAILABLE = importlib.util.find_spec("tuya_mobile") is not None

APPS = {"smart_life": "Smart Life", "tuya_smart": "Tuya Smart"}


async def fetch(app, username, password, country, device_ids):
    """Liefert {device_id: {"local_key", "sec_key", "uuid"} oder {"error"}}."""
    import aiohttp
    from tuya_mobile import TuyaPasswordClient, TuyaMobileError
    if app not in APPS:
        raise ValueError("App unbekannt")
    out = {}
    async with aiohttp.ClientSession() as http:
        cl = TuyaPasswordClient.for_application(app, http, username=username.strip())
        try:
            await cl.login_with_password(password, str(country).lstrip("+").strip() or "49")
        except TuyaMobileError as e:
            raise ValueError(f"Tuya-Anmeldung fehlgeschlagen: {type(e).__name__}") from None
        for did in device_ids:
            try:
                c = await cl.get_device_credentials(did)
                out[did] = {"local_key": c.local_key, "sec_key": c.sec_key, "uuid": c.uuid}
            except TuyaMobileError as e:
                out[did] = {"error": type(e).__name__}
    return out


def status(gw, comp, st, live=True):
    """Tuya-Bluetooth-Fuehler ueber das Pagurus Tuya-BLE-Gateway (status/tuyable:<n>).
    Wie ein BLU-Geraet eine eigene Zeile "blu-<adresse>"; neue Werte erkennt man an age_s."""
    from bus import seen, set_status
    from blu import _row, GEN1_SENSOR
    import shade
    addr = st.get("addr")
    if not addr:
        return
    dev = _row(addr, st.get("name"), "Tuya BLE")
    new = {"via": gw}
    for k in ("battery", "rssi"):
        if st.get(k) is not None:
            new[k] = st[k]
    fresh = live and st.get("age_s") is not None and st["age_s"] < 900
    t, h = (st.get("temperature") or {}).get("tC"), (st.get("humidity") or {}).get("rh")
    if t is not None:
        new["temperature"] = {"tC": t}
        if fresh:
            shade.sensor(dev, "temperature:0", {"tC": t})
    if h is not None:
        new["humidity"] = {"rh": h}
        if fresh:
            shade.sensor(dev, "humidity:0", {"rh": h})
    new["error"] = st.get("error")              # None loescht eine alte Meldung
    set_status(dev, GEN1_SENSOR, new, merge=True, live=fresh)
    if fresh:
        seen(dev)
