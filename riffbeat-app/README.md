# RiffBeat fürs Handy (Beta)

Musik-Fernbedienung und Player für Android ab 8.0, Paket `de.pagurus.riffbeat`. Braucht Pagurus Cloud **1.121.0** oder neuer
mit eingerichteter Musik (Multimedia → Musikquellen).

- **Fernbedienung:** dieselben Ziele wie das 7"-Display (Receiver, Google Cast, Netzwerkplayer, Tablets) mit Lautstärke,
  Spulen, Warteschlange, Eingängen und HEOS-Favoriten. Die Lautstärketasten stellen das gewählte Gerät, solange die App offen ist.
- **Dieses Handy:** spielt Navidrome-Titel und Radio selbst, auch bei gesperrtem Bildschirm.
- **Android Auto:** Bibliothek, Listen, Radio und Heruntergeladenes, Suche und Sprachbefehl.
- **Herunterladen:** Alben und Wiedergabelisten aufs Handy, laufen ohne Netz.

## Einrichten
1. APK aus dem Release `riffbeat-app-<Version>` installieren.
2. Adresse der Cloud zu Hause eintragen, für unterwegs zusätzlich die `https://`-Adresse eines Reverse-Proxys vor der Cloud
   (mit optionalem Vorschalt-Login per Basic-Auth), dann den Cloud-Login.
3. Android Auto zeigt Apps von außerhalb des Play Stores erst nach einmaligem Freischalten: Android-Auto-Einstellungen →
   ganz unten 10-mal auf „Version“ tippen → ⋮ → Entwicklereinstellungen → „Unbekannte Quellen“.

Navidrome muss von außen nicht erreichbar sein: Der Ton läuft durch die Cloud (`/api/musik/app/stream/…`), Qualität für zu Hause,
unterwegs und Downloads getrennt einstellbar. Die App nimmt die Heimadresse, wenn sie antwortet, sonst die für unterwegs; reines
Mobilfunknetz geht direkt zu der für unterwegs. Ein VPN ist nicht nötig.

## Bauen
`./gradlew assembleRelease` (JDK 17, Android SDK 35). Neue Version: `APP_VERSION` und `APP_CODE` in `version.properties` erhöhen,
der Workflow legt das Release an. Signiert wird mit dem Schlüssel der TV-Apps.

Test des Dienstes, wie Android Auto ihn benutzt (Emulator, Cloud mit Navidrome auf dem PC):
`adb shell am instrument -w -e cloud http://10.0.2.2:8080 -e pass <Passwort> de.pagurus.riffbeat.test/androidx.test.runner.AndroidJUnitRunner`
