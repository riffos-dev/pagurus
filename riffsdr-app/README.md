# RiffSDR fürs Handy (Beta)

Funkempfänger für Android ab 8.0, Paket `de.pagurus.riffsdr`, mit Android Auto. Braucht Pagurus Cloud **1.151.0** oder neuer mit
dem Plugin **RiffSDR** (Einstellungen → Plugins). Empfangen wird über öffentliche Empfänger (KiwiSDR 0–30 MHz, OpenWebRX
für UKW, Flugfunk, 2 m, 70 cm …), die Verbindung dorthin hält die Cloud.

- **Abstimmen:** Wasserfall ziehen, Sender antippen, mit zwei Fingern oder +/− zoomen, Frequenz antippen zum Eintippen.
  ‹ › ein Rasterschritt, ⏮ ⏭ voriger/nächster Sender laut Sendeplan.
- **Listen:** Favoriten (dieselben wie am Fernseher), Sender in der Nähe der Frequenz mit Suche über alle Bänder, Bänder, Empfänger.
- **Hintergrund:** Der Ton läuft bei gesperrtem Bildschirm weiter. Pause gibt den Platz am Empfänger frei, Play holt ihn neu.
- **Android Auto:** Favoriten, Bänder, Auf Sendung (nach Sprache), Empfänger. ⏮ ⏭ (auch am Lenkrad) schalten in der
  zuletzt gewählten Liste weiter, sonst in den Favoriten. Sprachbefehl: Sendername, Band oder Frequenz („145,5 MHz“).

## Einrichten
1. APK aus dem Release `riffsdr-app-<Version>` installieren.
2. Adresse der Cloud zu Hause eintragen, für unterwegs zusätzlich die `https://`-Adresse eines Reverse-Proxys vor der Cloud
   (mit optionalem Vorschalt-Login per Basic-Auth), dann den Cloud-Login.
3. Android Auto zeigt Apps von außerhalb des Play Stores erst nach einmaligem Freischalten: Android-Auto-Einstellungen →
   ganz unten 10-mal auf „Version“ tippen → ⋮ → Entwicklereinstellungen → „Unbekannte Quellen“.

Die App nimmt die Heimadresse, wenn sie antwortet, sonst die für unterwegs; reines Mobilfunknetz geht direkt zu der für
unterwegs. Ein VPN ist nicht nötig. Der Ton braucht rund 30 MB je Stunde (64 kbit/s), der Wasserfall kommt nur bei offener App
dazu und ist unterwegs auf „Sparsam“ gestellt (Einstellungen: Voll, Sparsam, Aus).

## Bauen
`./gradlew assembleRelease` (JDK 17, Android SDK 35). Neue Version: `APP_VERSION` und `APP_CODE` in `version.properties` erhöhen,
der Workflow legt das Release an. Signiert wird mit dem Schlüssel der TV-Apps.

Test des Dienstes, wie Android Auto ihn benutzt (Emulator, Cloud mit Plugin RiffSDR auf dem PC):
`adb shell am instrument -w -e cloud http://10.0.2.2:8080 -e pass <Passwort> de.pagurus.riffsdr.test/androidx.test.runner.AndroidJUnitRunner`
