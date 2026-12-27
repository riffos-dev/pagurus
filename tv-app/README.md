# Pagurus TV – Google-TV-Apps (RiffOS)

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.
> Vor Updates eine Sicherung machen; Fehler bitte als Issue melden.

Apps aus einem Code (Gradle-Flavors):

| App | Paket | Release-Tag | Zweck |
|---|---|---|---|
| Pagurus | `de.pagurus.tv` | `tv-<Version>` | Anzeige: Zustände, Leistung, Temperaturen, Kameras, Klingel |
| Pagurus Licht & Rollos | `de.pagurus.tv.schalten` | `tv-schalten-<Version>` | Licht und Rollos schalten |
| RiffBeat | `de.pagurus.tv.riffbeat` | `tv-riffbeat-<Version>` | Musik-Player (Navidrome über die Cloud) |
| RiffSDR | `de.pagurus.tv.riffsdr` | `tv-riffsdr-<Version>` | Kurzwelle 0–30 MHz über öffentliche KiwiSDR-Empfänger |

## RiffSDR (ab 1.0.0)

![RiffSDR](../docs/img/tv-riffsdr.png)

(Bild aus dem Emulator, Signal simuliert.)

- Braucht das Plugin **RiffSDR** in der Cloud (ab 1.128.0, Einstellungen → Plugins). Anmeldung wie bei den anderen Apps.
- Wasserfall gewählt: ◀ ▶ stimmt in der eingestellten Schrittweite ab (halten = schneller), **OK** nächster Sender laut
  Sendeplan, ▼ zu den Tasten. Überall: Zifferntasten = Frequenz in kHz, Programm +/− = nächster/voriger Sender,
  Play/Pause hält an.
- **Empfänger:** *Automatisch* nimmt einen freien mit gutem Rauschabstand in der Nähe und wechselt bei Ausfall. Beim
  Anhalten oder Verlassen der App wird der Platz freigegeben, Ton im Hintergrund gibt es deshalb nicht.
- **Nach Land oder Kontinent** (ab 1.1.0, Cloud ab 1.129.0): freie Empfänger weltweit für die eingestellte Frequenz.
- **WebSDR Twente** (ab 1.1.0) steht in der Empfängerliste: die Originalseite http://websdr.ewi.utwente.nl:8901/ in einem
  WebView, bedient über die Funktionen der Seite (`setfreqb`, `set_mode`, `wfset_freq`). Ton und Bild laufen direkt am
  Fernseher, die Cloud liefert nur Stationsnamen und Bänder. Ändert Twente die Seite, betrifft das `TwenteView` in `Sdr.kt`.
- Stationsnamen kommen aus dem EiBi-Sendeplan, nicht aus dem Signal.

## Klima (ab 1.5.0)

![Klima](../docs/img/tv-app-klima.png)

- Reiter **Klima** in beiden Apps, sobald die Cloud eine Klimaanlage kennt: je Anlage Ein/Aus, Solltemperatur, Betriebsart;
  *Mehr* (oder OK auf der Kachel in *Favoriten*/*Räume*) öffnet Lüfter, Zusatzfunktionen, 24-h-Verlauf und Zeitplan.
- **Ebenen** (Raumregelung der Cloud) mit gemeinsamem Wunsch stehen oben. −/+ sammelt mehrere Tastendrücke zu einem Befehl.
- Zeitpunkte lassen sich an- und ausschalten (Rolle *admin*); anlegen, Raumregelung und Fenster-Pause: in der Cloud.
- Anzeige-App: Bedienen nur mit ⚙ → *Schalten mit OK*.

![Klima-Details](../docs/img/tv-app-klima-details.png)

## Neu in 1.3.0 – wie die Handy-App

![Favoriten](../docs/img/tv-app-favoriten.png)

- **Favoriten sind die Startseite.** Es sind dieselben Favoriten wie in der Weboberfläche und der Handy-App
  (Cloud ab 1.69.0, `/api/layout`, gilt für den ganzen Haushalt). Kacheln für Geräte und Szenen, oben eine Zeile
  mit Strom, Lichtern, offenen Fenstern und Außentemperatur. Ändern: letzte Kachel *Favoriten bearbeiten*,
  ⚙ → *Favoriten …* oder **OK lang** auf einer Kachel → *Als Favorit*.
- **Räume in der Reihenfolge aus der Cloud** (wie Web und Handy), jeder Raum mit seinen Kacheln. Sortieren
  unten in *Räume* oder unter ⚙ → *Räume sortieren …* – das speichert die Reihenfolge in der Cloud.
  Ältere Cloud (vor 1.69.0): Favoriten und Reihenfolge bleiben nur auf dem Fernseher.
- **Kacheln:** OK schaltet Lichter, Steckdosen und Taster direkt. Rollos, Klima, Fühler und mehrkanalige Geräte
  öffnen mit OK ein **Detailfenster**; OK lang öffnet es bei jedem Gerät (Dimmen in Stufen, Kanäle einzeln,
  alle Werte, Favorit). Zurück schließt es, der Fokus steht danach wieder auf der Kachel.
- **Reiter Rollos** mit der **Automatik je Rollo** (Cloud 1.71.0): je Rollo Position, ▲ ■ ▼ 50 %, darunter
  die Automatik (▲ Öffnen-Zeit · ▼ Schließen-Zeit · ☀ Beschattung · 🌬 Sturm · 🚪 Aussperrschutz), nächster Schritt,
  Hinweise (Sturmschutz aktiv, Tür offen, heute pausiert, ruht nach Handbedienung) und die Knöpfe
  *Automatik an/aus*, *Heute pausieren* und *Jetzt so fahren*. Oben *Alle auf / Stopp / Alle zu* (fahren über die
  Cloud versetzt und mit Aussperrschutz) und *Automatik alle an/aus*. Eingerichtet wird die Automatik in der Cloud.
  Die alten TV-Zeitpläne „Rollos nach Sonne“ lassen sich dort mit einem Knopf löschen.
- **RiffOS** als Dachmarke in Kopfzeile und Startbanner, Farben wie Cloud und Handy-App.
- **Selbst aktualisieren:** ⚙ → *Nach Update suchen* / *Jetzt aktualisieren* lädt die neueste APK vom
  Update-Server `https://pagurus.dakonet.de/release/tv/` (ab 1.3.1, mit SHA-256-Prüfung; ist er nicht erreichbar,
  direkt aus dem GitHub-Release `tv-…` bzw. `tv-schalten-…`) und startet die Installation; der Fernseher fragt
  einmal nach. Der Update-Server spiegelt die GitHub-Releases alle 3 Stunden (Workflow im privaten App-Repo).
  Die App sucht auch selbst (höchstens alle 6 h) und zeigt dann oben *Update x.y.z*.
  Einmalig nötig: *Unbekannte Apps installieren* für die App erlauben, oder per adb:
  `adb shell appops set de.pagurus.tv REQUEST_INSTALL_PACKAGES allow` (bzw. `de.pagurus.tv.schalten`).
- **Fernbedienung:** Alles ist mit dem Steuerkreuz erreichbar. Beim Start steht der Fokus auf der ersten Kachel,
  Zurück springt erst zu *Favoriten* und beendet dann die App. Knöpfe bleiben während einer Anfrage wählbar,
  damit der Fokus nicht verloren geht.

![Rollos mit Automatik](../docs/img/tv-app-rollos.png)
![Detailfenster](../docs/img/tv-app-details.png)

## Pagurus (Anzeige)

Zeigt auf Google TV / Android TV die Geräte aus der Pagurus Cloud: Zustände (an/aus, Rollladen,
Klima, Schlösser, Lüfter), Leistung und Tagesverbrauch sowie alle Temperaturen und Feuchten.
Aktualisiert alle 5 s.

![Räume](../docs/img/tv-app-raeume.png)
![Temperaturen](../docs/img/tv-app-temperaturen.png)

### Übersicht, Kameras, Meldungen (ab 1.1.0)

- Reiter **Übersicht**: Kacheln für Strom jetzt/heute, PV jetzt/heute (Geräte mit PV, Solar, Balkonkraftwerk,
  Wechselrichter im Namen), Außen- und Innentemperatur, Luftfeuchte, Lichter an, Fenster/Türen offen, offline.
- **📷 Kameras**: Live-Bild (1 Bild/s), Kameras einzeln, *Abwechselnd* (10 s) oder *Beide*. Quelle: Kameras der
  Pagurus Cloud (`/api/cameras`, sobald vorhanden) und/oder direkt eingetragene Reolink-Kameras
  (⚙ → IP, Benutzer, Passwort; Kamera 1 = Klingel-Kamera).
- **Meldungen über allen Apps**: ein Hintergrunddienst holt die Cloud-Meldungen (`/api/alerts/wait`) und blendet
  sie oben rechts ein, z. B. „Waschmaschine fertig“, Fenster offen. Online/Offline-Meldungen bleiben stumm.
- **Klingel**: ⚙ → *Klingel einrichten …* → Shelly mit dem Klingeltaster und Eingang wählen → *Speichern* legt
  in der Cloud die Regel „TV-Klingel“ an (Ereignis `single_push`, Meldung „Es klingelt …“) und zusätzlich
  „TV-Klingel (URL)“ als Webhook. Beim Klingeln erscheint auf allen Fernsehern das Kamerabild (60 s).
- **Tür öffnen** (ab 1.6.0): Kennt die Cloud ein Schloss (Nuki), steht unter dem Kamerabild *Tür öffnen*. Zweimal OK
  innerhalb von 5 s öffnet (`/api/locks/<id>/action` `unlatch`, also über den zugeordneten Türöffner), Zurück schließt.
  Braucht die Rolle *user*; ⚙ → *Tür öffnen beim Klingeln* schaltet den Knopf ab. *Klingel testen* öffnet nichts.
- Einblenden über anderen Apps braucht die Freigabe:
  `adb shell appops set de.pagurus.tv SYSTEM_ALERT_WINDOW allow`. Ohne sie erscheinen Meldungen nur in der App.
- Einstellungen per adb: `adb shell am start -n de.pagurus.tv/.MainActivity --es cam1_host 192.168.0.11
  --es cam1_name Eingang --es cam1_user … --es cam1_pass …` (ebenso `cam2_…`, `notify 0/1`).

## Pagurus Licht & Rollos

![Licht & Rollos](../docs/img/tv-app-schalten.png)

- Reiter *Favoriten*, *Räume* (oben die Szenen, je Raum „Licht aus“ und ▲/▼ für alle Rollos) und *Rollos*.
- Lichter: OK = an/aus, Dimmer im Detailfenster (OK lang) in Stufen. Rollos: OK öffnet das Detailfenster.
- Welche Geräte: automatisch Rollos, Dimmer und Schalter mit Licht/Lampe/Leuchte/LED/Spot … im Namen;
  ⚙ → *Geräte auswählen …* für die eigene Auswahl. Gesperrte Geräte (🔒) lassen sich nicht schalten.
- **Szenen** (ab 1.1.0): Knöpfe für alle Szenen der Cloud (🎬 Film, 🌙 Abend, ⏻ Aus …). *＋ Szene speichern*
  speichert den jetzigen Zustand der angezeigten Lichter und Rollos als Film, Abend oder Aus (Rolle *admin*).
  Ohne Cloud-Szene „Aus“ schaltet ⏻ Aus alle angezeigten Lichter aus.
- **☀ Rollos nach Sonne** (nur bei Cloud vor 1.71.0, danach übernimmt die Automatik je Rollo): legt in der Cloud
  je Rollo zwei Zeitpläne an (Name „TV-Sonne …“); nochmal drücken löscht sie.
- **Statusleiste**: welche Lichter an sind, welche Fenster offen, welche Rollos gerade fahren.
- Interne Gerätetemperaturen werden in keiner der Apps angezeigt.

## Installation

APK aus dem GitHub-Release `tv-<Version>`, von `https://pagurus.dakonet.de/release/tv/` (oder Drive:
*Pagurus Sicherung/Releases/TV-App*) auf den
Fernseher bringen, z. B.:

- `adb connect <tv-ip>` und `adb install -r pagurus-tv-<version>.apk` (Entwickleroptionen → USB-/Netzwerk-Debugging)
- oder die App *Downloader* mit der Release-Adresse

Neue Versionen lassen sich über die alte installieren (fester Signierschlüssel `signing/pagurus-tv.jks`).

## Bedienung

- Erster Start: Adresse der Cloud (Standard `http://192.168.4.102:8080`), Benutzer, Passwort → *Anmelden*.
  Die App holt sich über `/api/login` ein Token und benutzt danach nur noch `Authorization: Bearer …`.
- Oben: Reiter *Favoriten* / *Räume* / *Rollos* / *Klima* / *Übersicht* / *Temperaturen*, Uhr, 📷, ⚙ für die Einstellungen.
- *Bildschirm anlassen*: TV geht nicht in den Bildschirmschoner (Standard an).
- *Schalten mit OK*: Geräte lassen sich mit OK umschalten, Rollos und Automatik bedienen (Standard aus, braucht
  Rolle *user*). Ohne den Haken öffnet OK nur das Detailfenster. Gesperrte Geräte (🔒) bleiben unberührt.

## Bauen

Push auf `main` mit Änderungen unter `tv-app/` → Workflow *TV-App* baut beide APKs. Bei neuer
`TV_VERSION` bzw. `CTRL_VERSION` in `version.properties` (auch `TV_CODE`/`CTRL_CODE` hochzählen!)
entsteht ein Release und eine Sicherung in Google Drive.

Lokal: `cd tv-app && ./gradlew assembleStatusRelease assembleControlRelease` (Android SDK in `local.properties` bzw. `ANDROID_HOME`).
