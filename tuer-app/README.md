# Türspion-App (de.pagurus.tuer)

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.
> Vor Updates eine Sicherung machen; Fehler bitte als Issue melden.

Macht aus einem günstigen Android-Tablet (z. B. 7", ab Android 6) einen Türspion für die Pagurus Cloud:
Kamerabild mit erkanntem Gesicht, Nuki öffnen/auf/zu mit Tür-PIN, Klingel mit Ton und hellem Bildschirm.
Die App zeigt die Seite `/wd/<tafel>/tuer` der Cloud (ab Cloud 1.52.0) im Vollbild und steuert Helligkeit und Ton.

## Cloud
*Einstellungen → Wandtafeln* → Tafel anlegen oder bearbeiten: Kamera(s) 📷 und Nuki 🔒 anhaken, *Schalten erlaubt*,
*Tür-PIN* setzen, unter *Gerät* „feste IP …“ mit der IP des Tablets (feste DHCP-Zuweisung im Router). Dann braucht
die App keinen Schlüssel (`-`). Ohne Bindung den Schlüssel aus der Tafel-Adresse eintragen.

## Tablet
1. APK installieren (`adb install pagurus-tuer-<version>.apk` oder Datei auf dem Tablet öffnen).
2. Kiosk (einmalig, **ohne Google-Konto** auf dem Tablet, sonst verweigert Android den Device Owner):
   `adb shell dpm set-device-owner de.pagurus.tuer/.AdminReceiver`
   Danach ist die App Startbildschirm, Statusleiste und Sperrbildschirm sind aus, der Bildschirm bleibt am Netzteil an.
3. Beim ersten Start Cloud-Adresse, Schlüssel und Admin-PIN eintragen. Oder per adb:
   `adb shell am start -n de.pagurus.tuer/.MainActivity --es cloud http://192.168.4.102:8080 --es key - --es pin 5555`

## Bedienung
- Nach 90 s ohne Berührung dunkel (Helligkeit `dunkel`, Standard 1 %), Klingel oder Berührung → hell.
- Klingel: Tür-Gong über den Wecker-Kanal, Lautstärke `laut` (Standard 80 %) und Anzahl `gongs` (Standard 2).
- 5× auf die Uhr tippen → Admin-PIN → Einstellungen, Neu laden, Kiosk beenden, Android-Einstellungen.
- Radio (Cloud ab 1.93.0, Tafel-Einstellung *Radio*): Seite 📻 Radio in der Leiste, Ton über Bluetooth-Lautsprecher.
  Senderliste, Lautstärken und Abschaltzeit: ab Cloud 1.119.0 unter *Multimedia* oder am Tablet über ⚙.
  Koppeln: Radio → 🔵 Bluetooth (oder Admin-Menü → „Bluetooth-Lautsprecher koppeln“), Lautsprecher in den Koppelmodus.
- Seitenparameter: `…/tuer?dim=90&ring=90&frame=600` (Sekunden bis dunkel, Klingelanzeige, Bildabstand in ms).

## Strom
Das Tablet hängt dauerhaft am Netzteil. Li-Ion-Akkus altern bei 100 % Ladung und Wärme schnell und können sich
aufblähen: wenn das Tablet eine Ladegrenze hat, einschalten, sonst Akku ausbauen und über die Akkukontakte versorgen.
