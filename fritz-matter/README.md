# RiffOS Matter-Bridge für FRITZ!Box

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.
> Vor Updates eine Sicherung machen; Fehler bitte als Issue melden.

**Teil von RiffOS.** Eigenständige Matter-Bridge auf einem ESP32: Sie liest die FRITZ!DECT-Geräte einer
FRITZ!Box über die AHA-HTTP-Schnittstelle und stellt sie als Matter-Geräte bereit – für Alexa, Google Home,
Apple Home und jedes andere Matter-System. Ohne Pagurus Cloud, ohne Server, alles lokal im WLAN.
Technischer Name: `pagurus-fritz-matter`.

Lohnt sich für jede FRITZ!Box ohne eingebaute Matter-Bridge (AVM bietet sie bisher nur auf der 5690 Pro und
dem FRITZ!Smart Gateway an), z. B. 7530, 7590, 6660.

## Was durchgereicht wird

| FRITZ!-Gerät | Matter-Gerät | Steuerbar |
|---|---|---|
| Steckdosen (FRITZ!DECT 200/210, Smart Energy 200/250) | Steckdose (On/Off Plug-in Unit) | an/aus; in der Box gesperrte Dosen bleiben gesperrt |
| Heizkörperregler (FRITZ!DECT 301/302, Comet DECT, Smart Thermo) | Thermostat (nur Heizen) | Soll 8–28 °C in 0,5-°C-Schritten, Aus = Frostschutz (253), Heizen = Komforttemperatur |
| Lampen (FRITZ!DECT 500, HAN-FUN) | dimmbare Lampe | an/aus, Helligkeit |
| Fühler (FRITZ!DECT 440, Repeater) | Temperatur- und Feuchtefühler | – |
| Tür-/Fensterkontakte, Alarm (HAN-FUN, DECT 350) | Kontaktsensor | – |

Optional (Weboberfläche): die Temperatur der Steckdosen zusätzlich als eigenen Fühler. Rollläden und Gruppen
werden nicht übernommen. Name in Alexa & Co. = Name in der FRITZ!Box; in der Weboberfläche lässt sich je
Gerät ein eigener Name setzen (praktisch bei Namen wie „Radio“, die Alexa als eigenen Befehl versteht).

## Boards

| Variante | Board | Bemerkung |
|---|---|---|
| `s3-octal` | ESP32-S3 N16R8 / N8R8 (DevKitC-1 u. a.) | empfohlen, bis 62 Funktionen |
| `s3-quad` | ESP32-S3 N8R2, N8, N16 ohne PSRAM | bis 62 Funktionen (ohne PSRAM weniger) |
| `esp32` | klassischer ESP32 mit 4 MB (ESP32-PICO-D4, WROOM-32) | knapp: bis 18 Funktionen, Update über die Weboberfläche geht |

Eine Funktion = ein Matter-Gerät (ein DECT 440 zählt doppelt: Temperatur + Feuchte).

## Flashen

```
esptool --port COMx -b 921600 write-flash --erase-all 0x0 pagurus-fritz-matter-<variante>-<version>-factory.bin
```

Spätere Updates: Weboberfläche → System → Firmware-Update mit `…-ota.bin` der gleichen Variante.

## Einrichten

1. Nach dem Flashen öffnet die Bridge das offene WLAN **RiffOS-Matter-XXXX**. Verbinden, die Seite öffnet sich
   von selbst (sonst http://192.168.4.1).
2. WLAN und FRITZ!Box eintragen: Adresse (z. B. `192.168.178.1`), Benutzer und Kennwort. Der Benutzer braucht
   in der FRITZ!Box das Recht **Smart Home** (System → FRITZ!Box-Benutzer). Speichern – die Bridge startet neu
   und verbindet sich.
   Alternativ „Ohne WLAN starten“: Dann übergibt die Matter-App das WLAN per Bluetooth, die FRITZ!Box trägt man
   danach in der Weboberfläche ein.
3. Weboberfläche unter der IP der Bridge (FRITZ!Box → Heimnetz → Netzwerk) öffnen. Dort stehen QR-Code und
   Kopplungscode; die Geräte erscheinen nach der ersten Abfrage.
4. In der Alexa-, Google-Home- oder Apple-Home-App „Matter-Gerät hinzufügen“ und den QR-Code scannen. Die App
   meldet ein nicht zertifiziertes Gerät (Test-Hersteller-ID) – bestätigen.
5. Weiteres System (z. B. Apple Home zusätzlich zu Alexa): Weboberfläche → „Für weiteres System öffnen“, dann
   im zweiten System den Code eingeben (10 Minuten offen).

Die Bridge muss im selben Netz (Subnetz) stehen wie die Echos/Hubs, weil Matter mDNS nutzt. Die FRITZ!Box
selbst darf in einem anderen Netz stehen, sie wird per HTTP abgefragt.

## Bedienung

- **Geräte:** Zustand, Schalter für Steckdosen/Lampen, Name ändern, aus Matter entfernen / wieder aufnehmen.
  Neue Geräte in der Box erscheinen automatisch bei der nächsten Abfrage (Standard alle 10 s).
- **FRITZ!Box:** Adresse, Benutzer, Kennwort, Abfrageintervall, „Anmeldung testen“.
- **System:** WLAN wechseln, Kennwort für die Weboberfläche (Benutzername beliebig), Firmware-Update,
  Neustart, Matter zurücksetzen (Kopplungen weg, WLAN/FRITZ-Zugang bleiben), alles zurücksetzen.
- **BOOT-Taste (GPIO0):** 3–9 s halten = WLAN vergessen (Einrichtungs-WLAN startet), ab 10 s = alles zurücksetzen.

## Technik

ESP-IDF 5.5 + esp-matter 1.6 (Docker-Image `espressif/esp-matter:release-v1.6_idf_v5.5.5`). Ein Aggregator mit
dynamischen Bridged-Endpunkten; die Endpunkt-Nummern bleiben über Neustarts gleich (`esp_matter_bridge` +
eigene Zuordnung AIN ↔ Endpunkt in der NVS-Partition `cfg`). Anmeldung an der Box per `login_sid.lua?version=2`
(PBKDF2, Fallback MD5), Abfrage `getdevicelistinfos`, Schalten per `setswitchon/off`, `setsimpleonoff`,
`setlevelpercentage`, `sethkrtsoll`. Nach einem Befehl hält die Bridge den neuen Zustand bis zu 20 s, bis die
Box ihn per DECT bestätigt. Gleiche Logik wie `cloud/app/fritz.py` der Pagurus Cloud.

Matter-Kennung: Test-VID 0xFFF1 / PID 0x8000, Kopplungscode 20202021 / Diskriminator 3840 (Standard-Testdaten).

Bauen:

```
docker run --rm -v "$PWD":/p espressif/esp-matter:release-v1.6_idf_v5.5.5 bash -c "cd /p/fritz-matter && ./build.sh"
```

Ergebnis in `fritz-matter/dist/`. Neue Version: `version.txt` erhöhen → GitHub Actions baut alle Varianten,
legt das Release `fritz-matter-<Version>` an und sichert es nach Google Drive.
