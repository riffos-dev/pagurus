"""Tuya-Schluessel (LocalKey + SecKey) ueber den Login der Tuya-/Smart-Life-App holen.

Neuere Tuya-Bluetooth-Firmware (z. B. TH05Y, BLE-Modul 2.0) nimmt die Anmeldung nur mit
LocalKey + SecKey an. Den SecKey liefert die Tuya-Entwickler-Cloud nicht, nur die
App-Schnittstelle. Das Passwort wird nur fuer diesen einen Abruf benutzt und nicht gespeichert.
"""

import aiohttp

APPS = {"smart_life": "Smart Life", "tuya_smart": "Tuya Smart"}


async def fetch(app, username, password, country, device_ids):
    """Liefert {device_id: {"local_key", "sec_key", "uuid"} oder {"error"}}."""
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
