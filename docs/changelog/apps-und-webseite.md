# Weitere Änderungen für den Gesamt-Changelog

Einträge aus Repos ohne eigene CHANGELOG-Datei (Android-App im privaten Repo, RiffOS-Webseite).
Format wie in CHANGELOG.md, unter jeder Überschrift eine Zeile `<!-- datum: JJJJ-MM-TT -->`.
Neue Einträge einfach unten anhängen; `tools/gesamt_changelog.py` sortiert nach Datum ein.

## Pagurus App 1.1.0
<!-- datum: 2026-11-25 -->
- Updates der App aus einem geschützten Bereich auf dem eigenen Webhosting, Release-Skript

## Pagurus App 1.2.0
<!-- datum: 2026-11-25 -->
- Dimmer: Helligkeit in der App einstellbar

## Pagurus App 1.3.0
<!-- datum: 2026-11-26 -->
- Klimaanlagen bedienen: Solltemperatur ±, Modus, Lüfter

## Pagurus App 1.4.0
<!-- datum: 2026-11-26 -->
- Energiemesser an der Klimaanlage (Leistung, Verbrauch, Kosten auf der Klima-Karte)

## Pagurus App 1.5.0
<!-- datum: 2026-11-26 -->
- Hinweis „Pause – Fenster offen“ an der Klimaanlage

## Pagurus App 1.6.0
<!-- datum: 2026-11-26 -->
- Geräte mit Sperre werden nur angezeigt, nicht geschaltet

## Pagurus App 1.7.0
<!-- datum: 2026-11-26 -->
- Zusammengefasste Kanäle erscheinen in einer gemeinsamen Karte

## Pagurus App 1.7.1
<!-- datum: 2026-11-26 -->
- Gerätetemperatur wird nicht mehr als Raumtemperatur angezeigt

## RiffOS-Webseite
<!-- datum: 2026-12-01 -->
- Neues Repo `riffos-dev/riffos`: README und Projektseite, Impressum und Datenschutzerklärung,
  Lizenz PolyForm Noncommercial 1.0.0

## Pagurus App 1.7.2
<!-- datum: 2026-12-06 -->
- Reiterbeschriftung einzeilig, die Cloud-Seite weicht der Tastatur aus

## Pagurus App 1.7.3
<!-- datum: 2026-12-06 -->
- WebView mit fester Größe – Cloud-Dialoge schrumpfen nicht mehr; Korrektur wirkt unabhängig von der Cloud-Version

## Pagurus App 1.7.4
<!-- datum: 2026-12-06 -->
- Cloud-Dialoge ohne Höhenbegrenzung (WebView meldete Höhe 0)

## Pagurus App 1.8.0
<!-- datum: 2026-12-10 -->
- Nur gewählte Meldungen klingeln, Bild in der Benachrichtigung, eigener Alarm-Kanal

## Pagurus App 1.9.0
<!-- datum: 2026-12-10 -->
- Neue Reiter Favoriten (Startseite) und Räume statt Geräte; Einstellungen unter „Mehr“
- Kompakte Kacheln: Antippen schaltet, › oder langes Drücken öffnet die Details
- Räume auf-/zuklappen, Sprungleiste, Reihenfolge per Ziehen; Favoriten auswählen und ordnen, Stern in den Details
- Reihenfolge und Favoriten liegen in der Cloud (`/api/layout`, ab Cloud 1.69.0), sonst lokal
- Türöffner-Taster, Nuki-Bedienung, Hauszähler statt Summe, Meldungszähler
- Abfrage nur, solange die App sichtbar ist

## Pagurus App 1.9.1
<!-- datum: 2026-12-11 -->
- Neuer Standard-Update-Server; eine gespeicherte alte Adresse wird einmalig umgestellt
- Tägliche Update-Prüfung läuft auch ohne Passwort
- TV-Apps werden automatisch auf den Update-Server gespiegelt (alle 3 h)

## RiffOS-Webseite und Pagurus App: Beta-Kennzeichnung
<!-- datum: 2026-12-17 -->
- Webseite (riffos-dev/riffos): „Beta“-Schild neben dem Logo, Beta im Seitentitel und in der Kopfzeile, Status
  „Beta-Phase“ im Fahrplan; README mit Beta-Hinweis
- Pagurus App (Handy): zeigt „RiffOS Beta“ neben der Version (ab der nächsten App-Version); README mit Beta-Hinweis

## Pagurus App 1.9.2
<!-- datum: 2026-12-21 -->
- Heizungs-Meldungen heißen „Heizung“ statt „Warmwasser“ (Liste und Benachrichtigung)
- Die App zeigt die Art einer Meldung so, wie die Cloud sie benennt (Feld `kl`, ab Cloud 1.117.1)

## RiffCloud 2.0.0 (BETA)
<!-- datum: 2026-12-27 -->
- Die Handy-App „Pagurus“ heißt jetzt **RiffCloud** und läuft auch auf Google TV. Kommt als Update, Favoriten, Widget und
  Kacheln bleiben.
- **PIN:** Handy oder Fernseher einmal mit der Cloud koppeln, danach öffnet die PIN die App. Das Passwort der Cloud wird nicht
  mehr gespeichert. Automatische Sperre einstellbar. Braucht Cloud 1.130.0 mit dem Plugin RiffCloud, ohne läuft die
  Handy-App wie bisher.
- **Fernseher:** die ganze Cloud im Vollbild, bedient mit dem Steuerkreuz.
- **Unterwegs:** zusätzlich zum Portal eine eigene https-Adresse, auch mit Vorschalt-Login.
- **Fehler behoben:** Rückfragen der Cloud-Seite (Löschen, Umbenennen …) wurden in der App verschluckt. Hochladen und
  Herunterladen gehen jetzt auch.

## RiffCloud 2.1.0 (Handy, BETA)
<!-- datum: 2026-12-30 -->
- **Temperatur für jeden Raum**: unter *Räume* steht bei jedem Raum mit Heizung eine Zeile mit Ist, Soll und − / + in 0,5-°-Schritten
- Neue Seite *Temperaturen* (Thermometer oben rechts) mit allen Räumen auf einen Blick
- Antippen öffnet Ein/Aus, Boost, Zeitplan und die Zuordnung zu Räumen. Die Wohnebene hat einen gemeinsamen Sollwert
- Braucht Cloud 1.141.0

## RiffCloud 2.1.1 (Handy, BETA)
<!-- datum: 2026-12-31 -->
- **Fehler behoben:** Mit einem falschen Portal-Passwort probierte die App unterwegs von allein immer weiter und löste so die
  15-Minuten-Sperre des Portals selbst aus. Jetzt schickt sie ein abgelehntes Passwort nicht noch einmal, sondern zeigt den Fehler,
  bis unter *Mehr* ein neues gespeichert ist. Das Portal bleibt unverändert.

## RiffCloud 2.1.2 (Handy, BETA)
<!-- datum: 2026-12-31 -->
- **Rechte gelten auch unterwegs über das Portal**: Ein Handy, das als *Benutzer* oder *Betrachter* gekoppelt ist, hat dort jetzt
  dieselben Rechte wie zu Hause. Vorher waren es über das Portal immer Adminrechte.
- Beim Sperren der App endet die Sitzung in der Cloud auch über das Portal sofort.
- Braucht Cloud 1.147.0

## Webseite und RiffCloud: „RiffOS, die lokale Hauszentrale“
<!-- datum: 2027-01-01 -->
- Webseite (riffos-dev/riffos): RiffOS heißt in Seitentitel, Kopfbereich und Suchmaschinentext jetzt „die lokale Hauszentrale“
  statt „lokale IoT- und Steuerungsplattform“; README ebenso
- RiffCloud (Handy und TV): dieselbe Zeile bei PIN-Eingabe, Kopplung, TV-Menü und in den Einstellungen (ab der nächsten
  App-Version)
