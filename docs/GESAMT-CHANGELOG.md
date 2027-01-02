# RiffOS – Gesamt-Changelog

Alle Änderungen an RiffOS von Anfang an: Firmware (Pagurus OS), Pagurus Cloud, Portal, Apps (Android, TV, Türspion), Werkzeug/Flasher und Zubehör. Älteste Änderung zuerst – jede neue Version wird unten angehängt.

Stand: 2. Januar 2027 · 432 Einträge · 42 Tage (20. November 2026 bis 2. Januar 2027)

*Wird automatisch erzeugt (`tools/gesamt_changelog.py`) aus `CHANGELOG.md` samt Git-Historie und `docs/changelog/`. Bitte nicht von Hand ändern.*

## Aktueller Stand

| Produkt | Version | seit |
|---|---|---|
| RiffOS-Firmware (Pagurus OS) | 1.40.1 | 17. Dezember 2026 |
| Pagurus Cloud | 1.154.0 | 2. Januar 2027 |
| Pagurus Portal | 1.9 | 26. November 2026 |
| Pagurus App (Android) | 1.9.2 | 21. Dezember 2026 |
| RiffControl (Fernseher) | 2.0.1 | 27. Dezember 2026 |
| RiffBeat (Fernseher) | 1.1.8 | 23. Dezember 2026 |
| RiffBeat (Handy) | 1.0.2 | 27. Dezember 2026 |
| RiffSDR (Fernseher) | 1.5.0 | 2. Januar 2027 |
| RiffSDR (Handy) | 1.3.0 | 2. Januar 2027 |
| Türspion-App | 1.3.1 | 16. Dezember 2026 |
| Pagurus Werkzeug | 1.0.12 | 15. Dezember 2026 |
| Scanner | 1.1.0 | 26. November 2026 |

## November 2026

### 20. November 2026

#### Pagurus OS 1.0.0

- Erste Version für Shelly 1 und 1PM: Gen2-RPC, Webhooks, Weboberfläche, OTA, Energiemessung

#### Pagurus OS 1.1.0

- 1PM: Standardkalibrierung für den BL0937 (vorher ca. 7-fach zu hoch), Kalibrierung über Referenz,
  Tasmota-`PowerCal` oder Faktor, bleibt bei Werkseinstellungen erhalten

#### Pagurus OS 1.2.0

- Umbenennung in Hermit OS

#### Pagurus OS 1.3.0

- Add-on-Variante: Gen1-Temperatur-Add-on als potenzialfreier Taster (`input:100`)

#### Pagurus OS 1.4.x

- Auto-Update über `update.json` mit SHA-256-Prüfung, `Shelly.CheckForUpdate`/`Shelly.Update`
- Eingangsdiagnose und Eingangsfilter Wechselspannung/Pegel

#### Pagurus OS 1.5.x

- Hermit Loader für den direkten Wechsel von Tasmota (ca. 230 KB)
- WLAN-Übernahme aus den Tasmota-Einstellungen und dem WLAN-Speicher des ESP

### 21. November 2026

#### Pagurus OS 1.6.0

- Flash-Tool `hermit_flash.py`: Original-Firmware (mg2hermit), Tasmota, Loader, Hermit OS
- WLAN-Übernahme aus der Konfiguration der Original-Firmware

#### Pagurus OS 1.7.0

- Shelly Plug S mit Leistung, Spannung, Strom, cos φ, Gerätetaster und LEDs

#### Pagurus OS 1.8.0

- Shelly Duo (E27/GU10) mit `cct:0` wie die Duo Bulb Gen3, Gen1-Endpunkt `/light/0`
- WLAN-Übernahme nur noch beim allerersten Start

#### Flasher

- Grafische Oberfläche mit Netzsuche (`Hermit-Flasher.pyw`), EXE-Bau per `tools/build_exe.bat`
- mg2hermit wird unkomprimiert gepackt (die Original-Firmware kann kein DEFLATE)
- Port wird nach Abbruch freigegeben und unter Windows exklusiv belegt
- Protokoll zeigt OTA-Antwort, Update-Status, jede Verbindung und einen Selbsttest
- Ein Zip-Paket pro Modell

#### Pagurus OS 1.8.1

- Plug S: Spannung und Strom waren vertauscht (SEL HIGH = Spannung)

#### Pagurus OS 1.8.2

- WLAN-Übernahme aus der Original-Firmware erkennt die Mongoose-Schreibweise mit Leerzeichen
- Diagnose `Hermit.TestImport`

#### Pagurus OS 1.8.3

- Feste IP wird aus Original-Firmware und Tasmota übernommen
- Flasher sucht das Gerät nach dem Flashen per MAC-Adresse, falls es eine neue IP hat
- Duo: Anzeige „Eingang SW“ entfällt

#### Pagurus OS 1.8.4

- Diagnose `Hermit.Gpio` für unbekannte Hardware

#### Pagurus OS 1.8.5

- Duo: zwei Weißkanäle (GPIO5 kalt, GPIO4 warm) statt Helligkeit/Farbtemperatur – Ein/Aus und Dimmen funktionieren
- Duo: WLAN-Reset zählt nur echte Stromunterbrechungen
- `Sys.GetStatus` meldet `reset_reason`

#### Pagurus OS 1.8.6

- Duo: Regler und Farbknöpfe schalten die Lampe nicht mehr ein
- Duo: Reiter „Licht“ statt „Schalter“, nur passende Einstellungen

#### Pagurus OS 1.8.7

- Geräte ohne Eingang (Duo) bieten keine Eingangs-Ereignisse mehr für Aktionen an
- Dokumentation neu gegliedert: README, `docs/FLASHEN.md`, `docs/GERAETE.md`, `docs/API.md`

#### Pagurus OS 1.9.0

- Neues Gerät: Shelly Plug (16 A, `SHPLG-1`/`SHPLG2-1`) als `hermit-plug` – Relais GPIO4, Taster GPIO12,
  HLW8012-Leistungsmessung (12,53 W/Hz), LEDs rot/blau
- LED-Polarität je Gerät einstellbar (`LED_ON_LEVEL`)
- Tasmota-`PowerCal` wird je nach Messchip (BL0937/HLW8012) richtig umgerechnet
- Flasher: Plug von Original-Firmware (mg2tasmota-ShellyPlug2) und von Tasmota

#### Pagurus OS 1.10.0

- Neue Messfirmware für Shelly 1PM (`hermit-1pm-meter`) und Plug S (`hermit-plugs-meter`): nur
  Energiemessung, Relais dauerhaft an, nicht fernschaltbar; Schutzabschaltung bei Überlast/Übertemperatur
  bleibt gespeichert und wird nur am Taster bzw. SW-Eingang zurückgesetzt (Ereignis `switch.reset`)
- Flasher: Option „Messfirmware“ (`--meter`)

#### Pagurus OS 1.10.1

- Messfirmware auch für den Shelly Plug (16 A): `hermit-plug-meter` (Reset am Gerätetaster, ohne Temperaturschutz)

### 22. November 2026

#### Pagurus OS 1.10.2

- Messfirmware: Auto-Update und Update per RPC trotz dauerhaft angezogenem Relais; automatisch erst bei Last unter 20 W.
  Beim Neustart fällt das Relais ca. 1 s ab, eine gespeicherte Schutzabschaltung bleibt erhalten.

#### Pagurus OS 1.11.0

- Relais bleibt bei Software-Neustart (Update, Neustart-Befehl, Absturz) im bisherigen Zustand – wie bei der
  Original-Firmware. Der Arduino-Core setzte vorher alle GPIOs beim Start auf Eingang.
- Updates deshalb auch bei eingeschaltetem Relais (alle Geräte); die 20-W-Wartegrenze der Messfirmware entfällt

#### Pagurus OS 1.12.0

- MQTT im Gen2-Format (optional): `MQTT.GetConfig/SetConfig/GetStatus`, Topics `…/online`, `…/rpc`,
  `…/events/rpc` (NotifyEvent/NotifyStatus), `…/status/<komponente>`, `…/info`; Karte „Cloud / MQTT“ unter System
- Neu: **Hermit Cloud** (`cloud/`) – Heim-Cloud als Docker-Paket mit Mosquitto: Geräteübersicht, Schalten,
  Energieverlauf (24 h, Tage, Monate, je Gerät) und Meldungen (Überlast, Übertemperatur, offline)

### 23. November 2026

#### Pagurus OS 1.12.1

- Repo ist öffentlich: Auto-Update ohne Token, Hinweise zum Token nur noch für private Forks
- README überarbeitet (Download, Hermit Cloud mit Bild, Mitmachen, English summary), Issue-Vorlagen
- Hermit Cloud: Link „Energie“ nur bei Geräten mit Messung

#### Hermit Cloud 1.1.0

- Selbst-Update: Prüfung auf GitHub, Knopf „Jetzt aktualisieren“, automatische Installation zur eingestellten
  Stunde; neuer Container `hermit-cloud-updater` (git pull bzw. Archiv, Neubau, Neustart)

#### Hermit Cloud 1.1.1 / Hermit OS 1.12.2

- Cloud: Nach einem Neustart der Cloud (z. B. Update) wurden abgezogene Geräte durch gespeicherte
  Broker-Nachrichten wieder als online angezeigt – gespeicherte Nachrichten zählen jetzt nicht mehr als Lebenszeichen
- Firmware: MQTT-Keepalive 30 s – ein abgezogenes Gerät erscheint nach ca. 45 s als offline

#### Hermit Cloud 1.2.0

- **Wäsche:** Fertig-Erkennung für Waschmaschine, Trockner, Spülmaschine und beliebige Geräte – Läufe mit Dauer,
  Energie, Kosten und Spitzenleistung, Restzeit-Schätzung, Push bei „fertig“ und Erinnerung
- **Kosten:** Strompreis einstellbar, Euro überall neben kWh
- **Push** über ntfy (optional eigener Server per Compose-Profil) oder Telegram, Arten wählbar, Testnachricht
- **Räume** und Schalten je Raum
- **Zeitpläne** mit Uhrzeit oder Sonnenauf-/untergang, **Regeln** (Leistung, Schalter, Ereignis, online/offline,
  fertig/startet, URL-Aufruf) mit Zeitfenster, Verzögerung, automatischem Ausschalten und Push
- **Grundlast/Standby** je Gerät mit Kosten pro Jahr, **CSV-Export** (Energie, Leistung, Läufe)
- Leistungsverlauf 6 h bis 30 Tage mit Spitzenwerten und Zoom
- **Firmware-Übersicht** mit Update einzeln/alle, **Sicherung und Rücksicherung** der Geräte-Einstellungen
- **Benutzer mit Rollen** (Administrator, Benutzer, Betrachter)
- **PWA:** als App auf dem Handy-Startbildschirm

#### Hermit Cloud 1.2.1

- Updater: erneuert sich jetzt über einen Hilfscontainer – vorher blieb er nach einem Update, das ihn selbst
  betraf, gestoppt („Updater-Container läuft nicht“)

#### Pagurus OS 1.12.3

- WLAN-Übernahme von der Original-Firmware: deren Konfiguration hat jetzt Vorrang vor dem SDK-Speicher
  (der kann einen alten Stand enthalten); feste IP nur, wenn IP, Maske und Gateway zusammenpassen
- Zugangspunkt bleibt erreichbar, während das Gerät das Heim-WLAN sucht: Suche nur noch alle 3 min für 30 s
  und nie, solange jemand mit dem Zugangspunkt verbunden ist
- Absturzschutz: nach 3 Abstürzen in Folge abgesicherter Start (keine Übernahme, kein MQTT, Zugangspunkt sofort)

#### Pagurus OS 1.12.4

- WLAN-Übernahme von der Original-Firmware: Mongoose OS hat zwei Dateisystem-Bereiche, ein Werksreset leert
  nur den aktiven. Bisher wurde der erste Treffer aus dem zweiten Bereich genommen – das konnte ein altes
  Passwort sein. Jetzt werden alle gefundenen Zugangsdaten (Chip-Speicher, beide Bereiche, Tasmota)
  gesammelt und beim ersten Start der Reihe nach je 25 s probiert, sichtbare Netze zuerst
- `Hermit.TestImport` zeigt alle gefundenen Einträge (`mgos_all`) und die probierten (`tried`)

#### Hermit Cloud 1.2.2

- Kurze Verbindungsaussetzer (z. B. bei schwachem WLAN) erzeugen keine Meldungen mehr: „offline“ wird erst
  gemeldet, wenn ein Gerät länger als 2 Minuten weg ist (`OFFLINE_ALERT_AFTER`), „wieder online“ nur danach.
  Auch Regeln mit Auslöser offline/online warten diese Zeit ab.

#### Hermit Cloud 1.2.3

- Updater erneuert seinen eigenen Container nicht mehr (das hat ihn zweimal gestoppt). Sein Skript liegt im
  Repo-Ordner und ist nach dem `git pull` schon neu – er liest es nach dem Update einfach neu ein.

#### Pagurus OS 1.13.0

- **Mehrere Access Points mit gleichem Namen:** Hermit OS sucht vor dem Verbinden den stärksten AP und verbindet
  sich gezielt mit ihm. Liegt der Empfang unter −70 dBm (einstellbar), sucht es alle 5 min nach einem AP, der
  mindestens 8 dB besser ist, und wechselt. Ist der gewählte AP weg, wird nach 30 s neu gesucht.
  Einstellung unter WLAN, Status zeigt AP (BSSID), Kanal und Anzahl der Wechsel

#### Hermit Cloud 1.3.0

- Neuer Reiter **Kühlgeräte** (Kühlschrank, Gefrierschrank, Kombi): Kompressor-Zeitleiste der letzten 24 h,
  Laufanteil, Zyklen, Ø Laufzeit/Pause, Energie heute und Ø pro Tag, Kosten pro Jahr
- Warnungen per Push: Kompressor läuft ohne Pause (Tür offen?), läuft nicht mehr an (kühlt es noch?),
  Tagesverbrauch deutlich über dem Schnitt der letzten 14 Tage (Vereisung, Dichtung)

#### Hermit Cloud 1.3.1

- Kühlgerät anlegen ergab „HTTP 500“ (Geräte-ID fehlte beim Speichern)

#### Hermit Cloud 1.4.0

- **Verbrauch je Zeitraum** (wie in der Shelly-App): Tag (Stunden), Woche, Monat, Jahr – mit Blättern,
  gestrichelter Linie für den Zeitraum davor, Gesamt mit Kosten, Abweichung in %, Durchschnitt, Max, Min
- Stundenwerte werden ab jetzt gespeichert (für ältere Tage aus dem Leistungsverlauf berechnet)
- Diagramme: feinere Skalen, auf dem Handy größere Beschriftung

#### Hermit Scanner 1.0.0

- Neues Windows-Programm `Hermit-Scanner` (tools/hermit_scanner.py): findet Shelly Gen1, Shelly Gen2/Gen3, Tasmota und
  Hermit OS in einem oder mehreren Netzen; Name, Modell, Firmware, MAC, Empfang, Zustand, Leistung, Update, Laufzeit;
  Filter, Sortierung, Browser öffnen, Neustart, CSV-Export; EXE über tools/build_exe.bat

#### Hermit Cloud 1.4.1

- Dimmer: Helligkeitsregler in der Gerätekarte (auch für die Duo), Fehler „Dimmer-Chip antwortet nicht“

#### Pagurus OS 1.14.0

- **Shelly Dimmer 2** (`hermit-dimmer2`): verhält sich wie ein Shelly Dimmer Gen3 (`light:0`, `Light.Set`,
  `Light.DimUp/DimDown/DimStop`), zwei Eingänge (`input:0` SW1, `input:1` SW2)
  - Taster: kurz an/aus, halten dimmt (Richtung wechselt); oder zwei Taster (SW1 heller, SW2 dunkler); oder Schalter
  - Mindest-/Höchsthelligkeit, Phasenab-/-anschnitt, Überblendzeit, Dimmgeschwindigkeit
  - Leistung und Energie vom STM32, Temperatur, Abschaltung bei 250 W / 85 °C
  - Licht bleibt bei Update und Neustart an; nach Stromausfall standardmäßig letzter Zustand
  - Läuft mit der Original-STM32-Firmware (2.x) und der quelloffenen (51.x) – es wird nichts am STM32 geflasht
- Flasher: Dimmer 2 von Original-Firmware (über mg2tasmota-ShellyDimmer2) und Tasmota

#### Hermit Cloud 1.5.0

- Shelly 2.5: Kanal 2 erscheint als eigenes Gerät (eigene Leistung, Energie, Raum, Regeln)
- Rollladen: Auf/Stopp/Zu und Positionsregler in der Gerätekarte; in Zeitplänen und Regeln gilt
  „an“ = öffnen, „aus“ = schließen; Meldungen bei Hindernis und fehlgeschlagener Kalibrierung
- Gerät löschen entfernt auch die Stundenwerte

#### Pagurus OS 1.15.0

- **Shelly 2.5** – zwei Firmwares:
  - `hermit-25`: zwei Schaltkanäle wie Shelly Plus 2PM (`switch:0`, `switch:1`), je Kanal Leistung, Spannung,
    Strom, cos φ, Frequenz und Energie (ADE7953), eigene Einstellungen, Timer, Aktionen, Kalibrierung
  - `hermit-25-cover`: Rollladen wie Shelly Plus 2PM (`cover:0`) – Auf/Ab/Stopp, Position nach Kalibrierfahrt,
    Endlagen am Motorstrom, Höchstfahrzeit, Hinderniserkennung, ein oder zwei Eingänge (Schalter/Taster),
    Richtungs- und Eingangstausch, 0,5 s Pause beim Richtungswechsel, nie beide Relais an
  - WLAN-Reset auch über den Taster auf der Platine (10 s)
- Firmware intern auf mehrere Kanäle umgebaut (Relais, Timer, Messung, Einstellungen)
- Flasher: Shelly 2.5 von Original-Firmware (erkennt Rollladenbetrieb) und Tasmota; `--cover` / `--switch`

#### Hermit Cloud 1.6.0

- **Beschattung:** neuer Reiter – Rollläden nach Sonnenstand (Azimut/Höhe je Fassade) und Temperatur
  (Fühler oder Wetter von Open-Meteo), optional Innentemperatur, Höchstwert-Vorhersage, Einstrahlung;
  Verzögerung, Zeitfenster, Tage, Frostschutz; nur nach unten, Handbedienung hat Vorrang, „heute pausieren“;
  Kompass mit Sonnenstand und Fassaden
- **Shelly Gen2+ mit Original-Firmware parallel zur Shelly Cloud:** Netz durchsuchen, mit einem Klick als
  MQTT-Server eintragen (auch mit Gerätepasswort, Digest SHA-256), Warnung bei vorhandenem MQTT-Server
- Mehrkanal-Geräte (Plus 2PM, Pro 4PM, Pro Dual Cover) je Kanal als eigenes Gerät
- Fühler (Temperatur, Feuchte, Helligkeit) werden gesammelt
- Zeitpläne und Regeln: Aktion „Rollladen auf Position“; Rollläden in der Zielauswahl

#### Hermit Cloud 1.7.0

- **Shelly Door/Window 2 und H&T (Gen1, Original-Firmware) als Fühler:** MQTT im Gen1-Format
  (`shellies/<id>/sensor/…`); Temperatur, Helligkeit, Feuchte und Batterie gehen in die Fühler und in die
  Beschattung, Kontakt/Neigung/Vibration werden ignoriert
- Gen1-Fühler werden beim Netzsuchen erkannt (wenn wach) und per Klick auf die Cloud als MQTT-Server gestellt
- Gerätekarte für Batteriefühler: Temperatur, Helligkeit, Feuchte, Batterie, letzte Meldung; kein Schalten,
  keine Sicherung, nicht in Raum-Schaltungen

#### Hermit Cloud 1.7.1

- Gelöschte Geräte kommen nach einem Neustart oder Update der Cloud nicht mehr zurück: Beim Löschen werden
  die beim Broker gespeicherten (retained) Nachrichten des Geräts entfernt, und gespeicherte Nachrichten
  legen kein unbekanntes Gerät mehr an – nur ein Gerät, das wirklich sendet

#### Hermit Cloud 1.7.2

- Fehler aus 1.7.1 behoben: Beim Löschen kam das Gerät sofort ohne Daten zurück (leere Nachricht zum
  Entfernen der gespeicherten Daten wurde als „offline“ gelesen). Leere Nachrichten und die Offline-Meldung
  eines unbekannten Geräts legen kein Gerät mehr an

#### Hermit Cloud 1.7.3

- Regeln mit Ereignis einer bestimmten Komponente, z. B. `rf:3.button` oder `rf:2.open` (RF Bridge)

#### Pagurus OS 1.16.0

- **Sonoff RF Bridge 433** (`hermit-rfbridge`, R2 mit EFM8BB1, Original- oder Portisch-Firmware im Funkchip):
  - Empfangene Codes anzeigen, übernehmen und speichern als Taste, Kontakt (offen/zu) oder Schalter (Funksteckdose)
  - Funksteckdosen erscheinen als `switch:<n>` – schaltbar per RPC, Zeitplan, Regel, Hermit Cloud; Fernbedienung
    aktualisiert den Zustand
  - Ereignisse `rf.button`, `rf.open`, `rf.closed`, `rf.unknown`, `switch.on/off` je gespeichertem Code (Aktionen, MQTT)
  - Empfangsmodi Standard (24 Bit), alle Protokolle und Rohdaten (Portisch); Senden beliebiger Codes; Summer
  - RPC `RF.*`, Reiter „Funk“ in der Oberfläche
- **1-MB-Geräte:** Update über den neuen **Hermit Loader 1 MB** (lädt per HTTPS, prüft SHA-256, Einstellungen
  bleiben); WLAN aus Tasmota wird vor dem ersten Formatieren gelesen
- Flasher: RF Bridge von Tasmota (bei Platzmangel automatisch über tasmota-minimal) und Hermit-zu-Hermit-Update über den Loader

#### Pagurus OS 1.16.1

- Update-Fehler behoben: Ein einmal gefundenes Update wurde nie neu geprüft. Kam danach eine neuere Version,
  passte die SHA-256 nicht mehr zur Datei in `bin/` und das Update wurde jedes Mal verworfen (z. B. Duo blieb
  auf 1.12 mit „1.13.0 verfügbar“). Jetzt wird vor jeder Installation und bei jedem Termin frisch geprüft

#### Pagurus OS 1.17.0 / Pagurus Cloud 1.8.0

- **Neuer Name: Pagurus OS** (vorher Hermit OS – der Name gehört schon dem Rust-Unikernel HermitOS).
  Pagurus ist der Einsiedlerkrebs. Umbenannt sind Oberfläche, Doku, Flasher (`Pagurus-Flasher`, `pagurus-flash`),
  Scanner (`Pagurus-Scanner`), Loader-Seite, Cloud und das GitHub-Repo (`oeltensack/pagurus-os`)
- Unverändert für die Verträglichkeit: Gerätekennungen (`hermit-duo-…`), Varianten (`hermit-1pm`, Dateien in `bin/`),
  `fw_id` (`hermit-os/…`), MQTT-Topics, Zugangspunkt `hermit-…`. Vorhandene Geräte updaten weiter und bleiben in der Cloud
- Flasher erkennt den Loader unter altem und neuem Namen

### 24. November 2026

#### Pagurus OS 1.17.1 / Pagurus Cloud 1.8.1

- RF Bridge: Taste **„Leeren“** bei „Zuletzt empfangen“ (neue RPC `RF.ClearRecent`); gespeicherte Codes bleiben
- Cloud: **„Alle löschen“** bei den Meldungen (mit Rückfrage), neben „Alle quittieren“

#### Pagurus OS 1.17.2

- Update-Prüfung: sporadisches „update.json ungültig“ behoben (v. a. RF Bridge). Die Datei wird nicht mehr
  komplett in den RAM geladen; das Gerät liest nur Version und den eigenen Eintrag direkt aus dem Datenstrom,
  mit bis zu 3 Versuchen. Schlägt es trotzdem fehl, steht der Grund und der freie RAM in der Meldung

#### Pagurus Cloud 1.8.2

- Geräteübersicht: Tasten „alle an“ / „alle aus“ bei den Räumen entfernt

### 25. November 2026

#### Pagurus Cloud 1.9.0 / Pagurus Portal 1.0

- **Pagurus Portal** (neu, Ordner `portal/`): Fernzugang als PHP-Seite für ein normales Webhosting.
  Die Cloud meldet sich dort von sich aus per HTTPS (kein offener Port, kein VPN), überträgt Geräte und
  Meldungen und holt Schaltbefehle per Long-Polling ab – Befehle kommen sofort an. Schalten, Rollläden,
  Fühlerwerte, Meldungen; Anmeldung mit Passwort und Sperre nach Fehlversuchen, optional nur Anzeige
- Cloud: *Einstellungen → Fernzugang-Portal* (Adresse, Schlüssel, Verbindungsstatus)

#### Pagurus Cloud 1.10.0 / Pagurus Portal 1.1

- **Szenen:** mehrere Geräte/Räume/Rollläden mit einem Klick („Gute Nacht“: alles aus, Rollläden zu).
  Anlegen unter *Automatik → Szenen*; Tasten oben in der Geräteübersicht; Szenen sind Ziel in Zeitplänen
  und Regeln. Alle Aktionen einer Szene laufen gleichzeitig
- Portal: Szenen-Tasten, Leistung jetzt und Energie heute oben, als App installierbar
  (Startbildschirm, Vollbild, Symbol)
- Portal: Fehler behoben – nach einem Befehl blieb der Schaltknopf auf „…“ stehen (falsche Befehlsnummer)

#### Pagurus Cloud 1.11.0 / Pagurus Portal 1.2

- **Shelly BLU** über Gen2+/Gen3-Shellys als Gateway (BTHome-Komponenten per MQTT, ohne Shelly Cloud):
  jedes BLU-Gerät eigenes Gerät, Temperatur/Feuchte/Helligkeit auch für die Beschattung, Fenster/Tür,
  Bewegung, Neigung, Wasser, Batterie, Tasten. Ereignisse `open`/`closed`, `motion`/`no_motion`,
  `single_push` … als Regel-Auslöser; mehrere Gateways lösen nur einmal aus
- Fehler behoben: Batteriefühler (DW2, H&T, BLU) wurden nach 3 Minuten Funkstille als „offline“ gemeldet
- Portal: Kontakt und Bewegung auf den Fühler-Karten

#### Pagurus App 1.0.0 (Android) / Pagurus Cloud 1.12.0 / Pagurus Portal 1.3

- **Neue Android-App** (liegt separat): zu Hause direkt zur Cloud, unterwegs
  automatisch über das Portal. Geräte, Rollläden, Szenen, Fühler, Meldungen, die volle Cloud-Oberfläche,
  Push-Meldungen ohne Google-Dienste, Widget mit Favoriten, drei Schnellkacheln
- Portal: reicht Anfragen der App an die Cloud durch (Long-Polling, ~0,5 s) und wartet für den Push auf
  neue Meldungen; bei `READ_ONLY` nur lesend
- Cloud: Anmeldung per Token (`Authorization: Bearer …`, Login liefert `token`), Long-Polling
  `/api/alerts/wait`, interner Zugang für das Portal

#### Repo

- Die Android-App liegt nicht mehr in diesem Repo

#### Pagurus Cloud 1.12.1 / Pagurus Portal 1.4

- Portal: Dimmer zeigen die Helligkeit und haben einen Regler (vorher nur an/aus)

#### Pagurus OS 1.17.3

- Geräteseite: Zahlen mit deutschem Komma (0,0 W, 1,154 kWh, Faktor 1,0234); IP-Adressen bleiben mit Punkt

#### Pagurus OS 1.17.4

- **Neue Variante `hermit-plug1m`:** einfache WLAN-Steckdose mit ESP8285 (1 MB), Touch-Taste, ohne
  Leistungsmessung (Relais GPIO12, Taste GPIO13, LEDs GPIO4/GPIO5). Updates wie bei der RF Bridge über einen
  eigenen 1-MB-Loader (`hermit-loader-1m-plug1m`); Weg von ESPHome in docs/FLASHEN.md

#### Pagurus OS 1.18.0 / Pagurus Cloud 1.13.0

- **Pagurus OS für ESP32** (`esp32/`, Variante `hermit-tclac-esp32`): steuert TCL-/Kesser-Klimaanlagen
  über den UART des WLAN-Moduls (eigene Protokollumsetzung), DHT22 für Raumtemperatur und Feuchte.
  Weboberfläche, JSON-RPC, MQTT im Gen2-Format, Updates über update.json mit SHA-256; Umstieg von ESPHome
  per Browser-Upload, Komplettabbild fürs Kabel
- Cloud: Klimaanlagen (`climate:0`) mit Modus, Solltemperatur ±, Lüfter und Swing auf der Gerätekarte,
  An/Aus wie ein Schalter (auch in Portal, App, Szenen und Regeln); DHT22 als Fühler für die Beschattung

#### Pagurus OS 1.18.1

- ESP32-Klima: Diagnose auf der Seite (gesendete/empfangene UART-Rahmen und Bytes, DHT22-Lesungen), Schalter „TX/RX tauschen“ ohne Umlöten, DHT22 liest nach dem Start schneller nach

#### Pagurus OS 1.18.2

- ESP32-Klima: Zustandsrahmen werden auch ohne Richtungsbyte `01 00` / Kennung `04` angenommen (Anlage antwortete, wurde aber verworfen); Diagnose zeigt letzten Rahmen und Rohdaten als Hex, eigenes Echo wird erkannt

#### Pagurus OS 1.18.3

- ESP32-Klima: Update brach ab, wenn GitHub die Verbindung vor dem letzten Lesen schloss; Firmware-Datei lässt sich zusätzlich im Reiter System hochladen

#### Pagurus OS 1.18.4

- ESP32-Klima: Weboberfläche lädt deutlich schneller (WLAN-Modem-Sleep aus, Seite gepackt)

#### Pagurus OS 1.18.5

- ESP32-Klima: Online-Update lädt per HTTP/1.0 (GitHub lieferte beim ersten Abruf in Chunks, dadurch falsche Prüfsumme und „Download abgebrochen“); Fehlermeldung zeigt geladene Bytes
- Kleine `update/<variante>.json` je Gerät: alte Firmware (bis 1.17) scheiterte mit „update.json ungültig“ an der gewachsenen Gesamtdatei (zu wenig RAM); `update.json` kompakt geschrieben

#### Pagurus OS 1.18.6

- ESP32-Klima: Online-Update konnte beim Lesen hängen bleiben (Weboberfläche tot, Gerät nur noch per Ping erreichbar); Abbruch jetzt immer nach 20 s ohne Fortschritt

#### Pagurus App 1.1.0

- Updates der App aus einem geschützten Bereich auf dem eigenen Webhosting, Release-Skript

#### Pagurus App 1.2.0

- Dimmer: Helligkeit in der App einstellbar

### 26. November 2026

#### Pagurus Cloud 1.14.0 / Pagurus Portal 1.5

- Klimaanlage im Portal: Solltemperatur −/+, Modus und Lüfter, Raumtemperatur/Feuchte vom Fühler. Neue Spalte `arg` in der Befehlstabelle wird beim ersten Aufruf automatisch angelegt
- Cloud führt Klima-Befehle aus dem Portal aus (Climate.Set, danach frischer Status)

#### Pagurus Cloud 1.15.0

- Klimaanlagen lassen sich mit einem Energiemesser koppeln (Gerät bearbeiten → Energiemesser): Leistung, Verbrauch heute und Kosten erscheinen auf der Klima-Karte, auch im Portal und in der App (ab 1.4.0); der Messer kann als eigenes Gerät ausgeblendet werden

#### Pagurus OS 1.18.7

- ESP32-Klima: Hex-Anzeige (letzter Rahmen, Rohdaten) und Schalter „TX/RX tauschen“ von der Seite entfernt, die Diagnosezeile bleibt; Status-Meldungen dadurch kleiner

#### Pagurus Cloud 1.16.0 / Pagurus Portal 1.6

- Fenster/Tür offen an Klimaanlagen (Gerät bearbeiten → „Fenster offen …“): Steht ein gewählter Kontakt (z. B. BLU Door/Window) länger offen, wird die Anlage ausgeschaltet und nach dem Schließen mit dem vorigen Modus wieder eingeschaltet; wahlweise auch ohne Kontakt über einen Temperatursturz am DHT22 mit fester Pause. Gilt standardmäßig nur beim Heizen, Kühlen usw. zuschaltbar. Selbst einschalten beendet die Pause. Meldung „Fenster offen“ (auch als Push)
- Portal zeigt die Pause auf der Klima-Karte

#### Pagurus Cloud 1.17.0

- Eigener Bereich **Klima**: je Anlage Bedienung (Ein/Aus, Soll ±, Modus, Lüfter, Swing ↕/↔, Eco, Turbo, Leise), Raum-/Geräte-/Ausblastemperatur, Feuchte, Leistung, Verbrauch und Kosten heute/30 Tage, Laufzeit und Kompressorzeit heute, 24-h-Verlauf (Temperaturen, Soll, Leistung, Heiz-/Kühlbetrieb) und 14-Tage-Balken, Stand der Fenster-offen-Erkennung
- Klima-Verlauf wird minütlich aufgezeichnet (Tabelle `climate_log`, Aufbewahrung wie die Leistungswerte)

#### Pagurus Cloud 1.18.0

- Klima-Zeitpläne je Anlage (Bereich Klima → „+ Zeitpunkt“): Wochentage, Uhrzeit oder Sonnenauf-/-untergang ± Minuten, Einschalten mit Modus/Soll/Lüfter (jeweils auch „unverändert“) oder Ausschalten. Läuft eine Fenster-offen-Pause, wird das Einschalten für danach vorgemerkt, Ausschalten beendet die Pause
- Nach einer Fenster-offen-Pause werden neben dem Modus auch Solltemperatur und Lüfter wiederhergestellt

#### Pagurus Cloud 1.19.0 / Pagurus Portal 1.7

- „Nur Anzeige“ je Gerät (Bearbeiten → Bedienung): Der Schaltknopf zeigt nur noch den Zustand, Schalten von Hand ist in Cloud, Portal und App (ab 1.6.0) gesperrt – auch Helligkeit, Rollladen und Klima. Automatik, Zeitpläne, Regeln und Szenen schalten weiter

#### Pagurus OS 1.19.0 / Pagurus Cloud 1.20.0 / Pagurus Portal 1.8

- **Neue Variante `hermit-midea-esp32c3`:** Midea-Klimaanlagen (auch Dimstal, Comfee, Qlima, Electrolux, Artel …)
  an einem ESP32-C3 statt WLAN-Stick bzw. ESPHome, UART TX GPIO21 / RX GPIO20 (9600 8N1). Protokoll über die
  Bibliothek dudanov/MideaUART (MIT), dieselbe wie in ESPHome. Fähigkeiten werden bei der Anlage abgefragt
  (Modi, Swing, Eco, Turbo); Soll in 0,5 °C, Raum- und Außentemperatur, Lüfter Auto/1/2/3, Leise, Turbo,
  Nachtmodus, Anzeige an/aus, Piepton abschaltbar (Standard aus). Umstieg von ESPHome per Browser-Upload,
  Komplettabbild fürs Kabel (`esp32c3`, ab 0x0)
- ESP32-Projekt aufgeteilt: gemeinsamer Kern, Anbindung je Anlage (`ac_tcl.h`, `ac_midea.h`); TCL unverändert
- Klima-Seite am Gerät zeigt Modi, Lüfter, Extras und Messwerte nach dem, was die Anlage meldet
- Cloud (Gerätekarte und Bereich Klima) und Portal: zeigen nur die Modi/Lüfterstufen des Geräts (`modes`, `fans`), Soll ± in der
  Schrittweite des Geräts (halbe Grad), Außentemperatur; Nachtmodus (`sleep`) wird durchgereicht

#### Pagurus Cloud 1.21.0 / Pagurus Portal 1.9

- Mehrkanalige Geräte (2PM, 2.5): Kanäle wahlweise in einer Karte zusammenfassen (Kanal 1 bearbeiten → Kanäle). Je Kanal eigener Schaltknopf mit Namen (z. B. Stufe 1/Stufe 2), Leistung und Verbrauch, dazu die Summe; auch im Portal und in der App (ab 1.7.0). Zeitpläne, Regeln und Energieauswertung behandeln die Kanäle weiter einzeln

#### Pagurus Cloud 1.21.1

- Gen2/Gen3-Geräte ohne MQTT-Statusmeldungen (z. B. Shelly Plus 1 mit ausgeschalteten „Generic status update“ und „RPC status notifications“) blieben ohne Schaltzustand und ließen sich nicht schalten: Die Cloud holt den Status jetzt beim Verbinden per RPC und fragt solche Geräte alle 30 s ab; ein Hinweis erscheint unter Meldungen

#### Pagurus Scanner 1.1.0

- Gründlicher: zwei Durchgänge (zweiter mit längeren Zeitlimits für alle, die nicht geantwortet haben), mDNS-Suche und ARP-Tabelle als zusätzliche Quellen, bis zu drei Versuche je Abfrage, weniger gleichzeitige Verbindungen – langsame oder beschäftigte Geräte (v. a. Gen1) wurden vorher teils übersprungen
- Geräte mit Webserver, aber ohne Shelly/Tasmota-Antwort erscheinen als „Unbekannt“ (Filter, anfangs aus)
- Letzte Hermit-Reste umbenannt (Kennung, Einstellungsordner – alte Einstellungen werden übernommen); eigenes Paket `Pagurus-Scanner-1.1.0.zip` mit `build_scanner.bat`

#### Pagurus Cloud 1.21.2

- Falsche Offline-Meldungen behoben: Geräte ohne Leistungsmessung (Plus 1, Plus 1 Mini, Plus i4, Mini G3 …) senden oft minutenlang nichts und galten nach 3 min als offline. Die Cloud fragt solche Geräte jetzt erst per `Sys.GetStatus` ab und meldet nur, wer wirklich nicht antwortet

#### Pagurus Cloud 1.21.3

- Reine Messgeräte (Shelly Plus PM Mini, Mini PM G3, Komponente `pm1:0`) werden erkannt: Leistung, Spannung, Strom, Verbrauch und Kosten, Energieverlauf; kein Schaltknopf mehr. Auch für Kühlgerät-/Fertig-Erkennung und als Energiemesser der Klimaanlage nutzbar; Raum-Schalten und Szenen lassen sie aus

#### Pagurus Cloud 1.21.4

- Bereich Klima, Midea: Raumtemperatur im 24-h-Verlauf kommt vom Gerätefühler, wenn kein DHT22 da ist; „Kompressor“ nur bei Anlagen, die ihn melden (TCL)

#### Pagurus Cloud 1.22.0

- **Wandtafeln** für das Shelly Wall Display oder ein Tablet (Einstellungen → Wandtafeln): eigene Seite `/wd/<schlüssel>` mit großen Kacheln, Räumen als Reiter, Szenen, Uhr und Außentemperatur. Schalten, Helligkeit (lange drücken), Rollladen ▲■▼, Klima (Soll ±, Modus, Lüfter, Ein/Aus), Fühler und Messgeräte. Zugriff nur auf die ausgewählten Kacheln, wahlweise nur Anzeige; „nur Anzeige“ einzelner Geräte gilt auch hier
- **Taster** (Gerät → Bearbeiten → Taster …): Plus i4 und andere Gen2+-Eingänge – je Taste kurz/doppelt/lang Gerät, Raum oder Szene, ohne Shelly Cloud. i4-Karte ohne Schaltknopf, zeigt die zuletzt gedrückte Taste

#### Pagurus Cloud 1.22.1

- Wandtafel an ein Gerät binden (Wall Display aus der Liste oder feste IP): Am Display genügt dann die kurze Adresse der Cloud (`http://<cloud>:8080`), die Cloud erkennt es an seiner IP und zeigt gleich die Tafel. Die IP folgt DHCP-Wechseln, wenn das Display in der Cloud verbunden ist

#### Pagurus Cloud 1.22.2

- Shelly Wall Display: Die Cloud beantwortet für gebundene Displays die Home-Assistant-Prüfung (`/auth/login_flow`, `/auth/providers`, `/auth/token`, `/api/`, `/api/config`, `/api/websocket`, `/manifest.json`) – vorher meldete das Display „keine gültige HA-Instanz“. Andere Geräte bekommen dort weiterhin 404; die ausgegebenen Tokens gelten für nichts

#### Pagurus Cloud 1.22.3

- IP von Gen2+/Gen3-Geräten, die per MQTT verbunden sind, wird jetzt ermittelt (`WiFi.GetStatus` beim Verbinden und aus den Statusmeldungen) – vorher blieb sie leer, und eine an ein Gerät gebundene Wandtafel fand das Wall Display nicht
- Einstellungen → Wandtafeln zeigt die letzten Anfragen von Displays an die Home-Assistant-Prüfung mit IP und Ergebnis

#### Pagurus Cloud 1.22.4

- Wandtafeln: Display direkt aus der Anfrageliste an eine Tafel binden („an … binden“)

#### Pagurus Cloud 1.22.5

- Wall Display: Antworten der Home-Assistant-Prüfung hatten eine zu große Längenangabe (Content-Length) – der Client des Displays wartete auf fehlende Bytes und meldete „keine gültige HA-Instanz“. Jetzt passend; Manifest wie bei Home Assistant, `/api` auch ohne Schrägstrich

#### Pagurus Cloud 1.22.6

- Gerätekarten: Die Temperatur der Elektronik in Schaltern, Steckdosen und Messgeräten steht nur noch klein als „intern … °C“ unten in der Karte; als „Temperatur“ erscheinen nur noch echte Fühler. Das Portal zeigt sie gar nicht mehr.

#### Pagurus OS 1.19.1

- Flash-Tool: Feld „WLAN für das Gerät“ (SSID wird vom Gerät vorbelegt, Passwort eintragen). Die Daten werden vor
  dem Aufspielen fest in die Firmware eingetragen und haben beim ersten Start Vorrang – der Umstieg von
  Original-Firmware oder Tasmota verliert das WLAN nicht mehr. Kommandozeile: `--ssid … --wifi-pass …`.
- Flash-Tool: Knopf „Abbrechen“; Suche und Warten lassen sich jederzeit beenden.
- Flash-Tool: Nach dem Aufspielen wird früher per MAC nach dem Gerät gesucht (neue IP) statt erst nach 3 Minuten.

#### Pagurus App 1.3.0

- Klimaanlagen bedienen: Solltemperatur ±, Modus, Lüfter

#### Pagurus App 1.4.0

- Energiemesser an der Klimaanlage (Leistung, Verbrauch, Kosten auf der Klima-Karte)

#### Pagurus App 1.5.0

- Hinweis „Pause – Fenster offen“ an der Klimaanlage

#### Pagurus App 1.6.0

- Geräte mit Sperre werden nur angezeigt, nicht geschaltet

#### Pagurus App 1.7.0

- Zusammengefasste Kanäle erscheinen in einer gemeinsamen Karte

#### Pagurus App 1.7.1

- Gerätetemperatur wird nicht mehr als Raumtemperatur angezeigt

### 27. November 2026

#### Pagurus Cloud 1.22.7

- Vorbereitung Umbenennung hermit → pagurus (docs/UMBENENNUNG.md, Schritt 1): Die Cloud erkennt Pagurus OS auch an
  `pagurus-os` und Modellen `PAGURUS-…`. Meldet sich ein Gerät als `pagurus-…`, das noch als `hermit-…` bekannt ist,
  wird der vorhandene Eintrag mit Kanälen, Verlauf, Energie, Regeln, Szenen und Wandtafeln auf die neue ID umgeschrieben.
- Flash-Tool erkennt ebenfalls beide Namen.

#### Pagurus OS 1.19.2 / Pagurus Cloud 1.22.8

- TCL-Klima: Anzeige am Innengerät schaltbar (Knopf „Anzeige“ in Cloud, Wandtafel, Portal und Modul-Webseite).
  Bisher schaltete jeder Befehl aus der Cloud die Anzeige wieder ein – auch wenn sie per Fernbedienung aus war.
  Jetzt bleibt der zuletzt gemeldete Zustand erhalten.

#### Pagurus OS 1.19.3

- TCL-Klima: „Fernbedienungstasten lernen“ auf der Modul-Webseite. Zeichnet auf, welche Bytes im Zustand der Anlage
  sich ändern, wenn an der Fernbedienung eine Funktion geschaltet wird (für Sleep, Health, 8 °C, I Feel).

#### Pagurus OS 1.19.4

- TCL-Klima: Lernmodus war nicht erreichbar (Methodennamen werden klein verglichen) – behoben.

#### Pagurus Cloud 1.22.9

- Geräte-Seite: Räume als eigene, farbig markierte Bereiche mit Kopfzeile (Temperatur/Feuchte eines Fühlers im Raum,
  „x von y an“, Gesamtleistung, Anzahl Geräte). Räume lassen sich zuklappen (merkt sich der Browser);
  oben Sprungleiste zu jedem Raum.

#### Pagurus Cloud 1.23.0

- Neuer Bereich **Heizung**: Warmwasser (Ölkessel mit Shelly-Logik-Script), Zirkulationspumpe und Raumheizer
  (Heizlüfter-Script v11, Konvektor-Logik v1.6) an einer Stelle. Live-Werte, Boost, Ein/Aus, Quittieren sowie alle
  Einstellungen: beim Warmwasser Zeiten, Sollwerte, Kessel, Ladepumpe, Brenner, Cloud-Vorgaben und gelerntes
  Nachheizen, bei den Heizern Halte-Temperatur, Zeitfenster, Boost und beim Konvektor die Höchststufe.
  Die Regelung bleibt auf den Shellys; die Cloud spricht sie direkt per HTTP an (kein CORS-Problem wie im Browser).
  Geräte unter *Heizung → Geräte*: Cloud-Gerät wählen (IP folgt automatisch) oder IP eintragen.
- Neue Meldungsart „Heizung-Störung“ (Fühlerstörung am Warmwasser, Störung eines Heizers), mit Push.

#### Pagurus Cloud 1.23.1

- Heizung: Warmwasser-Logik ohne externe Cloud (ab V13.2) – der Schalter „Cloud darf vorgeben“ wird dann ausgeblendet.

#### Pagurus Cloud 1.24.0

- Heizung: **Warmwasser-Verlauf**. Die Cloud zeichnet jede Minute Speicher, Kessel, Rücklauf, Soll, Brenner,
  Pumpe und Ölzähler auf. Diagramm über 24 h, 3 oder 7 Tage (Brenner und Pumpe als Balken darunter, Werte beim
  Darüberfahren) und eine Tabelle der letzten 14 Tage: Öl, Brennerlaufzeit, Starts, Ø Laufzeit je Start, Pumpe,
  Speicher min–max. Aufbewahrung wie der Leistungsverlauf (mindestens 30 Tage).

#### Pagurus Cloud 1.24.1

- Einstellungen in Unterreiter aufgeteilt: Allgemein (Strom, Standort, Push), Geräte (Anbinden, Firmware, Sicherungen),
  Wandtafeln, Zugang (Benutzer, Fernzugang), System (Cloud-Update). Der zuletzt gewählte Unterreiter bleibt gemerkt.
- Sicherungen: je Gerät nur die neueste Zeile, ältere zum Aufklappen. Firmware: nur Geräte mit Update, „Alle Geräte
  zeigen“ blendet den Rest ein.

#### Pagurus Cloud 1.25.0

- Neuer Reiter **Scripte** (nur Administratoren): alle Scripte der Shelly Gen2+ mit Version (aus der ersten
  Kommentarzeile), Zustand, Autostart und freiem Speicher. Code in der Cloud bearbeiten und auf das Gerät speichern,
  starten/stoppen, Autostart, neue Scripte anlegen. Vor jedem Überschreiben sichert die Cloud den alten Code (je Script
  die letzten 20 Fassungen, zurückholbar) und prüft nach dem Start, ob das Script läuft.
- **Bibliothek:** Scripte zentral pflegen und auf ein oder mehrere Geräte übertragen.

#### Pagurus Cloud 1.25.1

- Scripte: Übertragen auf die Shellys schlug mit „Missing or bad argument 'code'“ fehl, sobald der Code Zeichen
  außerhalb von Latin-1 enthielt (z. B. Gedankenstrich, Emojis). Die Cloud sendet RPC jetzt als UTF-8 statt mit
  \uXXXX-Escapes, die der JSON-Parser der Shellys nicht versteht. Umlaute kamen vorher ebenfalls verfälscht an.

#### Pagurus Cloud 1.26.0

- Beschattung: neue Bedingung **Lichtsensor**. Ein Helligkeitsfühler vor Ort (z. B. Shelly BLU Motion oder
  BLU Door/Window) mit Schwelle in Lux entscheidet, ob die Sonne scheint – genauer als die Einstrahlung aus dem
  Wetter. Beim Beschatten gilt 60 % der Schwelle, damit kurze Wolken die Rollläden nicht hochfahren. Meldet der
  Sensor 30 Minuten nichts, nimmt die Regel wieder die Wetter-Einstrahlung und zeigt das als Hinweis an.

#### Pagurus Cloud 1.27.0

- Heizung: **Duschen und Baden erkennen.** Die Cloud wertet die minütliche Warmwasser-Aufzeichnung aus: Fällt der
  Speicher schnell (ab 0,3 K in 3 min, insgesamt ab 0,8 K), ist das eine Zapfung – kleine Zapfung, Duschen (ab 1,5 K)
  oder Baden (ab 5 K oder 20 min). Liste der letzten 14 Tage und Wochenprofil (Mo–Fr / Sa–So in 30-Minuten-Fenstern,
  28 Tage) im Heizung-Reiter unter dem Verlauf. Gespeichert wird ein Jahr lang. Vorerst nur Erfassung, die Heizzeiten
  werden nicht verstellt. API: `GET /api/heizung/draws?days=28`.

#### Pagurus OS ESP32: Heizungsanzeige AZ-Touch

- Neue Variante **`pagurus-aztouch-esp32`**: die Heizungsanzeige (bisher Arduino-Sketch AZ_Touch_Heizung v12.1)
  auf Pagurus OS. Gleiche Anzeige und Bedienung (Boost, Zirkulation), aber WLAN über den Zugangspunkt,
  Adressen von Warmwasser-Logik und Zirkulation in der Weboberfläche, MQTT für die Pagurus Cloud und
  Firmware-Updates über `update.json`. Komponente `display:0`, RPC `Display.*`. Firmware-Stand 1.19.4 wie die
  übrigen ESP32-Varianten; Klima-Varianten unverändert.
- Zweite Seite **BAD** für einen Heizlüfter (wie AZ_Touch v13.0, mit Taste BETRIEB wie CYD v14): Adresse und Name
  im Reiter *Anzeige*, Wechsel über die Kopfzeile. Startausgabe auf der seriellen Schnittstelle (115200).
- WLAN-Seite (Anzeige und Klima): nach „Netze suchen“ ist kein Netz mehr vorausgewählt – vorher wurde beim Speichern
  ohne Auswahl das stärkste fremde Netz übernommen. Rückfrage mit dem Netznamen vor dem Speichern.
- AZ-Touch: Scheitert ein Firmware-Update (Download, Prüfsumme), blieb die Anzeige auf „Firmware-Update …“ stehen
  und der Watchdog aus. Jetzt geht es mit Watchdog normal weiter.
- AZ-Touch: neue Oberfläche – dunkle Karten, große Zahlen, schlanke Balken mit Soll-Marke, runde Tasten, Seite BAD mit
  Ring um die Raumtemperatur; Umlaute und Gradzeichen. Gezeichnet wird nur, was sich ändert (kein Flackern mehr).
  Liest von der Warmwasser-Logik `status` (Soll, Rücklauf, Fühlerstörung), bei älterer Logik weiter `api_data`.
- AZ-Touch heißt jetzt **`pagurus-aztouch-esp32`** (Gerät `pagurus-aztouch-…`, Zugangspunkt `pagurus-aztouch-xxxxxx`,
  Modell `PAGURUS-AZTOUCH-ESP32`). Ein Gerät mit der bisherigen Kennung findet das Update weiterhin; danach meldet es
  sich unter dem neuen Namen in der Cloud (der alte Eintrag kann gelöscht werden).

#### Pagurus Cloud 1.27.1

- Fertig-Erkennung: Ein neuer Lauf nach „fertig“ wird zuverlässig erkannt und setzt „fertig“ samt Erinnerung zurück.
  Bisher musste die Leistung die ganze Startzeit am Stück über der Schwelle liegen – Waschmaschinen mit Pausen
  (Wasserzulauf, Trommel steht) wurden erst beim Heizen erkannt, Kaltwäsche gar nicht. Jetzt reicht: Startzeit
  vergangen und davon mindestens die Hälfte über der Schwelle; Pausen bis 90 s (Wäsche) bzw. 30 s brechen den Start
  nicht ab. Knitterschutz eines fertigen Trockners (kurze Drehungen) zählt weiterhin nicht als neuer Lauf.

#### Pagurus Cloud 1.27.2

- Update-Protokoll: Uhrzeiten in deutscher Zeit statt UTC (der Updater-Container hatte keine Zeitzone), „FERTIG“
  jetzt mit Datum. Greift ab dem nächsten Update ohne Neubau des Updaters; `docker-compose.yml` und das
  Updater-Image setzen die Zeitzone künftig auch selbst.

#### Pagurus Cloud 1.27.3

- Fertig-Erkennung: im Dialog des Geräts neuer Link **„Regel ‚bei fertig' anlegen“** – öffnet eine vorbereitete Regel
  (Auslöser „Gerät fertig“, Aktion Push-Nachricht), die sich um Schalten, Szenen oder Rollläden erweitern lässt.
- Regeln mit Auslöser „Gerät fertig“/„Gerät startet“ bieten nur Geräte mit Fertig-Erkennung an und sagen, wo man sie
  einrichtet, falls noch keine da ist.

#### Pagurus Cloud 1.27.4

- **Wächter:** Der Updater prüft jede Minute, ob die Cloud läuft und antwortet. Ist der Container beendet, startet er
  ihn wieder; antwortet die Cloud 4 Minuten lang nicht, startet er sie neu. Jeder Eingriff steht mit den letzten
  Protokollzeilen der Cloud in `data/watchdog.log` und unter Einstellungen → System beim Update („Wächter: Cloud
  wurde neu gestartet“). Aktiv nach dem Update auf 1.27.4 (der Updater liest sein Skript danach neu ein).

#### Pagurus Cloud 1.27.5

- **Behoben:** Nach einem Update über den Updater startete die Cloud nicht mehr („ZoneInfoNotFoundError … CET-1CEST“).
  Der Updater hatte seit 1.27.2 für die Protokoll-Uhrzeiten `TZ` als POSIX-Regel gesetzt, und `docker compose` gab
  das an die Cloud weiter. Jetzt gilt die Regel nur noch für die Uhrzeiten im Protokoll; außerdem fällt die Cloud bei
  einer unbrauchbaren `TZ` auf Europe/Berlin zurück, statt abzubrechen.

### 28. November 2026

#### Pagurus Cloud 1.27.6

- Klima-Verlauf: Die Leistungsbalken werden mindestens auf 500 W skaliert. Bisher füllte bei einem Gerät, das den
  ganzen Tag nur im Standby lief (z. B. 12 W), schon der Standby die Balken voll aus und sah aus wie Dauerbetrieb.

#### Pagurus Cloud 1.27.7

- Klimaanlagen mit „Nur Anzeige“ sperren jetzt nur noch das Ein-/Ausschalten von Hand. Solltemperatur, Modus,
  Lüfter, Swing, Eco/Turbo/Leise und Anzeige lassen sich wieder bedienen. Vorher waren alle Bedienelemente
  ausgeblendet. Die Karte zeigt dann „🔒 Ein/Aus gesperrt“.

#### Pagurus Cloud 1.28.0

- **Raumregelung für Klimaanlagen** (Karte → „Raumregelung …“). Die eingestellte Temperatur gilt für den Raum. Die
  Cloud misst ihn mit einem oder mehreren Fühlern (Mittelwert) und verstellt jede Minute die Solltemperatur am
  Innengerät: Gerät = Wunsch + P·(Wunsch − Raum) + Ausgleich. Der Ausgleich (I-Anteil) lernt die Abweichung des
  Gerätefühlers. Ab Wunsch + 0,5 K geht das Gerät auf seine kleinste Temperatur (Kompressor aus), beim Kühlen auf
  die größte. Das Gerät wird höchstens alle 4 min verstellt.
- Zeitpläne, Karte, Wandtafel und Portal setzen bei aktiver Raumregelung den Wunsch, nicht den Gerätewert.
  Angezeigt werden Wunsch und Raumfühler, dazu auf der Karte „Raum … → Gerät …“. Der Verlauf zeigt als Soll den Wunsch.
- Eine an der Fernbedienung eingestellte Temperatur wird als neuer Wunsch übernommen.
- Mehrere Anlagen auf einer Ebene: dieselben Fühler wählen, dann heizt die Anlage mit dem höchsten Wunsch.

#### Pagurus Cloud 1.28.1

- Raumregelung: Begrenzt die Anlage einen gesendeten Wert (Midea heizt erst ab 17 °C), wird das nicht mehr als
  Eingabe an der Fernbedienung übernommen. Als Fernbedienung zählt nur eine Änderung, die nicht auf einen eigenen
  Befehl folgt. Derselbe Wert wird erst nach 30 min erneut gesendet.
- Bleibt die Antwort des Geräts aus (schwaches WLAN), gilt der Befehl als gesendet. Die Karte zeigt „Gerät bestätigt
  Befehle nicht“.
- Klima-Befehle warten bis zu 15 s auf die Antwort statt 6 s. Der Midea-ESP wartet selbst bis zu 4 s auf die Anlage.

#### Firmware 1.19.5 – nur Midea (ESP32-C3), vorab

- Die Sendeleistung des WLAN ist auf 8,5 dBm begrenzt. Beim ESP32-C3 SuperMini sitzt der Quarz direkt an der
  Keramikantenne. Mit voller Leistung riss die Verbindung ständig ab (−73 dBm, MQTT getrennt, Befehle ohne Antwort).
  Die Leistung wird nach jedem WLAN-Moduswechsel neu gesetzt. `Wifi.GetStatus` zeigt sie als `tx_dbm`.
- MQTT verbindet nach einem Abbruch spätestens nach 30 s neu, bisher erst nach 120 s.
- Vorab-Version über `FW_VERSION_OVR`, nur für die Variante `midea_c3`. `tools/make_release.py` entfernt sie beim
  nächsten Release. **Das nächste Release muss mindestens 1.19.6 heißen**, sonst bekommt die Midea es nicht angeboten.

#### Pagurus Cloud 1.29.0

- **Ebenen für die Klima-Raumregelung.** Anlagen mit gleichem Ebenen-Namen (Raumregelung → „Ebene“) regeln auf einen
  gemeinsamen Wunsch. Karte, Zeitpläne, Fernbedienung und Wall Display stellen ihn für alle Anlagen der Ebene, die
  anderen ziehen sofort nach.
- Klimaanlagen-Seite: Leiste je Ebene mit Sollwert, −/+, Raumtemperatur und den beteiligten Anlagen.
- **Regler auf dem Shelly Wall Display.** Unter „Ebene …“ ein Wall Display wählen. Die Cloud legt dort einen virtuellen
  Regler „Heizen Ebene“ (number:200, 16–26 °C, Schritt 0,5) an und gleicht ihn in beide Richtungen ab.
  Wird am Display verstellt, gilt der Wert sofort für die ganze Ebene.
- API: `GET /api/climate-zones`, `POST /api/climate-zones/{name}` mit `{wish}` (Benutzer) bzw. `{wd}` (Admin).

#### Pagurus Cloud 1.29.1

- Die Ebenen-Leiste zeigt den Zeitplan der Ebene, z. B. Nachtabsenkung „23:30 → 17 °C · 05:30 → 19 °C“, mit
  Hinweis, auf welcher Anlagenkarte er bearbeitet wird.

#### Pagurus Cloud 1.30.0

- **Nuki Smart Lock über MQTT** (Nuki-MQTT-API v1.6, ohne Bridge). Unterstützt: Smart Lock 3.0 Pro ab 3.5.12 und
  alle Smart Locks ab der 4. Generation. Das Schloss verbindet sich selbst mit dem Broker. Die Cloud liest
  `nuki/<ID>/…` und legt das Gerät `nuki-<id>` an (Komponente `lock:0`).
- Gerätekarte: Zustand (abgeschlossen/aufgeschlossen/geöffnet/Motor blockiert), Tür auf/zu, Batterie in %, „lädt“,
  Batteriewarnungen von Schloss, Keypad und Türsensor, letzte Aktion mit Auslöser (App, Taste, Keypad-Code,
  Auto-Lock, MQTT …). Tasten Abschließen, Aufschließen, Öffnen und Lock 'n' Go. Aufschließen und Öffnen werden
  vor dem Senden bestätigt. Befehle gehen mit QoS 2 und ohne retain nach `nuki/<ID>/lockAction`.
- Meldungen: Motor blockiert, Türsensor manipuliert, Batterie fast leer, Befehl abgelehnt. Neue Push-Arten
  „Türschloss“ und „Batterie schwach“.
- Regel-Ereignisse: `locked`, `unlocked`, `unlatched`, `lockngo`, `motor_blocked`, `door_open`, `door_closed`,
  `door_tampered`, `battery_low`, `ring`.
- Mosquitto: optional ein eigener Zugang `NUKI_MQTT_USER` / `NUKI_MQTT_PASS`, weil Nuki höchstens 32 Zeichen
  zulässt.
- Beim Entfernen eines Schlosses löscht die Cloud seine gespeicherten Topics beim Broker.

### 29. November 2026

#### Pagurus Cloud 1.30.1

- Nuki: Das Schloss meldet sich nur bei Änderungen und schickt kein Lebenszeichen. Der Wächter hat es deshalb nach
  3 min als offline markiert. Online/offline kommt beim Schloss jetzt nur noch aus dem Topic `connected`
  (Last Will des Brokers).

#### Pagurus Cloud 1.30.2

- Klima −/+: Der neue Wert wird sofort angezeigt. Mehrere Klicks werden gesammelt und erst nach 0,7 s Pause einmal
  gesendet. Vorher wartete jeder Klick auf das Klimagerät (Midea bis ~4 s) und das Neuladen, schnelle Klicks
  gingen verloren. Das gilt für Klimakarte, Gerätekarte und die Ebenen-Leiste.
- Bei aktiver Raumregelung merkt sich die Cloud eine neue Solltemperatur nur noch und antwortet sofort. Die
  Regelung stellt die Anlagen der Ebene etwa 2 s später.

#### Pagurus Cloud 1.30.3

- Neue Bezeichnungen: Der Reiter „Klima“ heißt jetzt **„Heizen/Kühlen“**, „Heizung“ heißt **„Warmwasser“**.
- Die Heizgeräte (Heizlüfter, Konvektor) stehen jetzt unter Heizen/Kühlen unterhalb der Klimaanlagen, mit eigenem
  Knopf „Geräte“. Unter Warmwasser bleiben Speicher, Zirkulation und das Protokoll.
- Push-Arten heißen jetzt „Warmwasser-Störung“ und „Fenster offen (Heizen/Kühlen pausiert)“.

#### Pagurus OS 1.19.6

- Neues Gerät: **Gosund SP112 v3.4** (`hermit-sp112`, ESP8266 mit 1 MB) – Steckdose (`switch:0`) und
  USB-Anschlüsse (`switch:1`) getrennt schaltbar, Leistungsmessung über BL0937, Taste am ADC, rote/blaue LED.
  Update über den eigenen 1-MB-Loader `hermit-loader-1m-sp112`. Flasher erkennt die SP112 unter Tasmota.
- Firmware-Unterbau: Relais mit invertierter Ansteuerung je Kanal, Taste am ADC.
- Alle Varianten einheitlich 1.19.6 (Midea war vorab 1.19.5).

#### Pagurus OS 1.19.7

- Flasher: **ESPHome** wird erkannt (Web-Server mit OTA). Weil ESPHome seine WLAN-Daten nicht im ESP ablegt,
  verlangt der Flasher dort WLAN-Name und Passwort und schreibt sie in Loader bzw. Firmware.
  Variante wird am Gerätenamen erkannt (SP112, RF Bridge), sonst im Auswahlfeld wählen.
- Loader: WLAN-Platzhalter wie in Pagurus OS (hat Vorrang); nach Eingabe des WLANs im Zugangspunkt
  installiert der 1-MB-Loader Pagurus OS nach 60 s selbst (bisher nur nach Neustart).
- Loader 1 MB: LED als Lebenszeichen – schnell blinkend = Zugangspunkt offen, langsam = verbunden, an = Download
  (SP112 blau, RF Bridge blau, 1-MB-Steckdose rot).
- Tasmota-Weg: WLAN aus dem Flasher wird ebenfalls in den Loader eingetragen.

## Dezember 2026

### 1. Dezember 2026

#### Pagurus OS 1.19.8 (vorab: nur `pagurus-ir-esp32`)

- Neue Variante **`pagurus-ir-esp32`**: IR-Sender am ESP32, IR-Diode an GPIO4 (D4). Sendet NEC, Samsung, Sony,
  RC5/RC6, LG, Panasonic, JVC, Klima-Protokolle (Zustand als Hex), RAW und Pronto (IRremoteESP8266 2.8.6).
  Tasten speichern (bis 40), Einträge vom Typ Schalter als `switch:<n>` für Cloud und Automationen.
  Optional IR-Empfänger zum Anlernen (Pin in der Weboberfläche), empfangene Codes als `NotifyEvent`.
  **Deckenventilatoren** als `fan:<n>`: feste Stufen 1–6 oder An/Aus + Plus/Minus, Licht (an/aus oder Umschalter), Drehrichtung;
  Codes feldweise von der Original-Fernbedienung anlernen; Zustand folgt der Original-Fernbedienung.
  Sender-Signal invertierbar (`tx_inverted`).
  Anleitung in [esp32/README.md](esp32/README.md).

#### Pagurus OS 1.19.9 (vorab: nur `pagurus-ir-esp32`)

- ESP32: Eine Variante kann in `update.json` eine eigene `version` haben (Vorab-Stand einzelner Varianten,
  ohne dass alle anderen Geräte ein Update angeboten bekommen). Gilt ab dieser Firmware.
- IR-Sender: Ventilatoren mit An/Aus + Plus/Minus, Signal invertierbar.

#### Pagurus OS 1.19.10 (vorab: nur `pagurus-ir-esp32`, `pagurus-ir-d1mini`)

- Neue Variante **`pagurus-ir-d1mini`**: IR-Sender auf dem Wemos D1 mini (ESP8266), IR-Diode an GPIO14 (D5).
- ESP32: RPC per GET liest ganze Zahlen als Ganzzahl (`/rpc/Fan.Toggle?id=0` fand die id 0 nicht).

#### Pagurus Cloud 1.30.4

- **Deckenventilatoren** (Pagurus OS IR-Sender, `fan:<n>`): eigene Karte mit An/Aus, Licht, Plus/Minus bzw. Stufen
  und Drehrichtung. An/Aus geht auch über Zeitpläne, Regeln und Szenen. Zustand ist angenommen (IR ohne Rückmeldung).
  Anbinden wie Gen2-Geräte über „Gerät verbinden“ mit der IP des IR-Senders.

#### Pagurus Cloud 1.30.5

- Ventilator-Karte: bei Umschalt-Tasten „Licht umschalten“ und „An/Aus“ ohne Zustandsanzeige.

#### Pagurus OS 1.19.11 (vorab: nur IR-Sender)

- Ventilator: Mit Umschalt-Tasten (Licht, An/Aus) meldet das Gerät keinen angenommenen Zustand mehr
  (`light_toggle`, `power_toggle` statt `light`/`output`) – es weiß ohne getrennte Codes nicht, was gerade ist.
  `Fan.Set` mit `light`/`on`/`speed` geht dann nicht, nur `Fan.LightToggle`, `Fan.Toggle`, `Fan.Up`/`Fan.Down`.
  Getrennte Codes (Licht an/aus, feste Stufen) zeigen weiter den Zustand.

#### Pagurus OS 1.20.0

- Neu: **Alexa ohne Cloud** als Zwischenlösung bis zur eigenen Sprachsteuerung (wie Tasmota *Emulation*), abschaltbar,
  Standard aus. *System → Alexa (lokal)* bzw. `Alexa.SetConfig`:
  `wemo` = je Kanal eine Belkin-WeMo-Steckdose (An/Aus), `hue` = Hue Bridge mit Lampen (Dimmer 2 mit Helligkeit,
  Duo mit Helligkeit und Farbtemperatur). RF Bridge: Funk-Schalter als Geräte. Nicht bei Rollladen und Messfirmware.
  Beschreibung in [docs/API.md](docs/API.md#alexa-lokal-optional).

#### Pagurus OS 1.20.2

(1.20.1 wurde nicht veröffentlicht: die RF-Bridge-Firmware passte nicht mehr ins 1-MB-Update.)
- 1-MB-Geräte (RF Bridge, 1-MB-Steckdose, SP112): Alexa nur als **Hue** – WeMo braucht zu viel Flash für das
  Update über den Loader. War dort WeMo eingestellt, läuft Hue.
- Alexa (WeMo/Hue): Geräte wurden vom Echo nicht gefunden. SSDP-Suche wie Tasmota tolerant ausgewertet
  (`ST` als Teilstring), Antwort mit kurzer Zufallspause, WLAN-Modem-Schlaf aus, solange Alexa an ist
  (sonst gehen Multicast-Pakete verloren). `setup.xml` wie Tasmota mit `presentationURL` und `metainfo`-Dienst.
- `Alexa.GetStatus` zeigt eine Diagnose (`diag`: Suchanfragen, beantwortet, `setup.xml` abgerufen, geschaltet,
  letzter Absender) – auch in der Karte *Alexa (lokal)*.

#### Pagurus OS 1.20.3

- RF Bridge: Alexa entfernt (wird dort nicht gebraucht) – mehr Platz für das 1-MB-Update.

#### Pagurus OS 1.20.4

- Weboberfläche wird gepackt (gzip) ausgeliefert: alle ESP8266-Geräte ca. 36 KB kleiner, mehr Reserve für das 1-MB-Update.
- Gosund SP112 abgespeckt: keine Aktionen (Webhooks, auch Leistungsschwellen) und kein Alexa, keine GPIO-Diagnose.
  Schalten, Messung, MQTT/RPC, Gen1-Status und Updates bleiben – Abläufe kommen aus der Cloud.
  Der Reiter *Aktionen* wird ausgeblendet. Zusammen ca. 53 KB kleiner.

#### RiffOS-Webseite

- Neues Repo `riffos-dev/riffos`: README und Projektseite, Impressum und Datenschutzerklärung,
  Lizenz PolyForm Noncommercial 1.0.0

### 2. Dezember 2026

#### Pagurus OS 1.20.5

- IR-Sender (ESP32 und D1 mini): lokale Alexa-Steuerung als **Hue**. IR-Schalter und das Licht von
  Deckenventilatoren erscheinen als Lampen. Gibt es nur eine, heißt sie wie das Gerät (Gerätename).
  Licht nur mit Umschalt-Code: jeder Alexa-Befehl schaltet um. Ein/Aus mit `Alexa.SetConfig`
  (`{"mode":"hue"}` bzw. `"off"`), Diagnose mit `Alexa.GetStatus`.

#### Pagurus OS 1.20.6

- IR-Sender: Alexa in der Weboberfläche (Reiter *System*, Karte *Alexa (lokal)*): Modus Aus/Hue, Lampen und Diagnose.

#### Pagurus Cloud 1.31.0

- Tuya-Bluetooth-Fühler vom Pagurus Tuya-BLE-Gateway erscheinen als eigene Geräte `blu-<adresse>`
  (Temperatur, Feuchte, Batterie, Empfang), Temperatur und Feuchte auch unter *Beschattung → Fühler*.

#### Pagurus OS 1.21.0

- Neu: **Tuya-BLE-Gateway** (`pagurus-tuyable-esp32`, ESP32 DevKit): liest Tuya-Bluetooth-Fühler mit
  Original-Firmware aus (z. B. Temperatur/Feuchte TH05/TH5). Verbindet sich regelmäßig (Standard alle 5 min),
  meldet sich mit dem Local Key aus der Tuya-Cloud an und holt die Datenpunkte. Bis zu 4 Fühler, Suche nach
  Tuya-Geräten in Reichweite, Datenpunkte einstellbar. Werte per MQTT als `tuyable:<n>`.
  Beschreibung in [esp32/README.md](esp32/README.md#tuya-ble-gateway-pagurus-tuyable-esp32).

### 3. Dezember 2026

#### Pagurus TV 1.1.0 / Licht & Rollos 1.1.0

- Pagurus TV: neuer Reiter **Übersicht** (Strom/PV jetzt und heute, Außen/Innen, Luftfeuchte, Lichter an,
  Fenster offen), **📷 Kameras** (einzeln, abwechselnd, beide), **Meldungen über allen Apps** (z. B.
  Waschmaschine fertig) und **Klingel mit Kamerabild** auf allen Fernsehern. Kameras direkt (IP/Benutzer/Passwort)
  oder aus der Cloud (`/api/cameras`).
- Licht & Rollos: **Szenen** (Film, Abend, Aus; jetzigen Zustand als Szene speichern), **Rollos nach
  Sonnenauf-/-untergang** per Knopf, **Statusleiste** mit Lichtern an, offenen Fenstern und fahrenden Rollos.

#### Pagurus Cloud 1.32.0

- Neu: **Kameras** (Reolink, z. B. RLC-410/510A) im Reiter *Kameras*: IP, Benutzer und Passwort als Eingabefelder
  (Passwort bleibt in der Cloud), Verbindungstest, Standbild und Livebild (MJPEG aus Standbildern) – die Cloud holt
  die Bilder, Fernseher und Handy brauchen keinen Zugang zum Kamera-Netz.
- **Bewegungserkennung**: Bewegung, Person, Fahrzeug, Tier (KI der Kamera) im Sekundentakt; Push mit Bild
  (ntfy-Anhang, Telegram-Foto) mit Sperrzeit; Ereignisse `motion`, `no_motion`, `person`, `vehicle`, `animal` für Regeln.
  Kameras sind Geräte (`cam-<name>`, Raum, online/offline-Meldung).
- **Klingel**: Eingang eines Shelly Gen2+ (z. B. i4) oder URL-Aufruf `/hook/ring/<token>` → Meldung „Es klingelt“,
  Push mit Bild der ersten Kamera, wählbares Relais (Gong, Licht, Türöffner) für einstellbare Sekunden,
  Ereignis für die TV-App mit den zugeordneten Kameras.
- API für die TV-App: `/api/cameras`, `/api/cameras/<id>/snap.jpg?w=`, `/api/cameras/<id>/live.mjpg`,
  `/api/cameras/events/wait`. Neue Push-Arten *Klingel* und *Kamera*.

#### Pagurus TV 1.1.1 / Licht & Rollos 1.1.1

- Kameras der Cloud (`camera:0`) erscheinen nicht mehr als Geräte; Klingel-Ereignisse nach einem Neustart der Cloud gehen nicht verloren.

#### Pagurus Cloud 1.32.1

- Shelly BLU über Gateway: neu gekoppelte Geräte erscheinen nach spätestens einer Minute (vorher bis zu 5 min,
  nach einem Lesefehler auch länger). Geräte ohne Namen am Gateway heißen jetzt nach dem Modell plus Adressende
  (z. B. „BLU H&T Display 2119“) statt `blu-…`, das Modell wird erkannt (BLU H&T Display ZB, H&T, Door/Window,
  Motion, Button, RC Button 4, Wall Switch 4 u. a.).

#### Pagurus OS 1.21.1

- Neu: **Midea/Dimstal-Klima am ESP32-S3 Mini** (`hermit-midea-esp32s3`, 4 MB Flash): gleiche Funktionen wie
  die C3-Variante, Anlage an den Pins TX (GPIO43) / RX (GPIO44), USB als Konsole. Komplettabbild
  `hermit-midea-esp32s3-factory.bin` ab 0x0. Anschluss in [esp32/README.md](esp32/README.md#per-kabel).

#### Pagurus Cloud 1.33.0

- Neu: **Shelly Presence Gen4** (mmWave-Präsenzmelder, Original-Firmware über MQTT): die Hauptzone erscheint als
  Bewegung/ruhig mit Anzahl Personen, dazu die Helligkeit (dunkel/dämmrig/hell bzw. Lux). Auch in den TV-Apps.
  Regeln: Ereignis `motion` / `no_motion` (Hauptzone), weitere Zonen `presencezone:201.motion`, dazu `enter`, `leave`.
- BLU über Gateway: Modell wird jetzt auch dann erkannt, wenn der Shelly die Attribute nur ohne `include` liefert.

#### Pagurus TV 1.2.0 / Licht & Rollos 1.2.0

- Taster/Türöffner aus der Cloud erscheinen in *Licht & Rollos* als eigene Zeile (🚪, OK = Öffnen) und zählen
  nicht als Licht (kein „Alle Lichter aus“, nicht in Szenen). In der Anzeige-App löst „Schalten mit OK“ den Taster aus.

#### Pagurus Cloud 1.34.0

- Neu: **Taster/Türöffner**: Schalter lassen sich in den Geräte-Einstellungen als *Taster* markieren (Dauer in
  Sekunden, Beschriftung, Standard „Öffnen“). Die Karte zeigt dann einen Knopf statt An/Aus; er schaltet den Ausgang
  mit `toggle_after` nur für die eingestellte Dauer ein – das Abschalten macht das Gerät selbst. API:
  `POST /api/devices/<id>/push`. Gedacht z. B. für die Türfalle.

#### Pagurus Werkzeug 1.0.2

- Der WLAN-Flasher heißt jetzt **RiffOS Flasher** (Fenstertitel, `RiffOS-Flasher.exe` aus `build_exe.bat`, Knopf im Werkzeug).
- WLAN-Flasher (Gen1-Umstieg): fehlt eine Firmware in `bin/`, lädt der Flasher sie jetzt selbst aus GitHub
  (riffos-dev/pagurus, main, mit SHA-256-Prüfung gegen `update.json`) und legt sie in `bin/` ab – vorher Abbruch mit
  „Firmware … nicht gefunden“. Gilt auch für die Loader-Dateien. Schlägt eine einzelne Datei beim Vorladen fehl,
  werden die übrigen trotzdem genutzt.

#### Pagurus Cloud 1.35.0

- Neu: **Neue Pagurus-Geräte einbinden (Adopt)**: Die Cloud sucht alle 10 Minuten (und auf Knopfdruck) in den
  eingestellten Netzen (Standard `192.168.3.0/24`) nach Pagurus-Geräten, die noch nicht verbunden sind – z. B. frisch
  mit dem RiffOS Flasher aufgespielt. Neue Geräte erscheinen oben unter *Geräte* („Einbinden …“) und als Meldung
  (Push-Art *Neues Gerät gefunden*). Ein Klick stellt MQTT auf die Cloud (Benutzer/Passwort aus der `.env`,
  Topic = Geräte-ID `hermit-<variante>-<mac>`), setzt Name und Raum, Alexa (bei Tür/Schloss/Falle aus, sonst Hue)
  und auf Wunsch den Taster-Modus; Zeitzone, Zeitserver, LED und Auto-Update kommen von einer Vorlage
  (Standard `192.168.3.240`). Einstellungen unter *Einstellungen → Geräte*. Auch Pagurus-Geräte in der
  Gen2+-Suche haben jetzt den Knopf „Einbinden“. API: `/api/adopt`, `/api/adopt/scan`, `/api/adopt/device`.

#### Pagurus Cloud 1.35.1

- Oberfläche mit mehr Kontrast: hellere Neben-Texte (z. B. „1 von 6 an“, „7 Geräte“), dunklerer Seitenhintergrund,
  deutlichere Rahmen um Räume, Karten und Geräte. Raumfarben bleiben unverändert.

#### Pagurus Cloud 1.36.0

- Neu: **Matter-Bridge** (Container `hermit-matter`, matter.js, Host-Netz): Die Cloud meldet Schalter, Dimmer,
  Rollläden sowie Temperatur- und Feuchtefühler als eine Matter-Bridge an – auch Gen1-Shellys mit Pagurus OS.
  Alexa, Google Home, Apple Home und Home Assistant steuern sie lokal. *Einstellungen → Matter*: QR- und
  Kopplungscode, verbundene Systeme, Auswahl je Gerät, Schalter als Steckdose oder Licht, „Kopplung öffnen“ für
  ein weiteres System, „Alle Verbindungen löschen“. Tür, Schloss und Taster (Türfalle) sind standardmäßig nicht
  dabei. Daten in `data/matter/`. API: `/api/matter`, `/api/matter/pair`, `/api/matter/reset`, `/api/matter/qr.svg`.
- Der Updater baut und startet jetzt auch den Matter-Container. Einmalig von Hand: `docker compose up -d --build`.

### 4. Dezember 2026

#### Pagurus Cloud 1.37.0

- Neu: **Installer für Linux** (`cloud/install.sh`, Debian/Ubuntu/Mint/Raspberry Pi OS):
  `curl -fsSL https://raw.githubusercontent.com/riffos-dev/pagurus/main/cloud/install.sh | sudo bash`.
  Mit Docker (richtet Docker bei Bedarf ein) oder ohne Docker (`--native`: venv + systemd, Mosquitto aus dem System,
  Node.js 22 für die Matter-Bridge). Fragt Passwörter/IP ab, schreibt die `.env`, gibt Ports in ufw frei. Befehl
  `pagurus-cloud status|logs|update|restart|uninstall`. Update-Knopf der Oberfläche auch ohne Docker
  (Dienst `pagurus-cloud-updater`).
- Neu: **Windows-Paket ohne Docker** zum Ausprobieren und Vorführen: Installer `pagurus-cloud-setup-<Version>.exe`
  (ohne Adminrechte) und portables ZIP, mit eingebettetem Python und Mosquitto. Gebaut und auf Windows getestet
  von GitHub Actions (Workflow *Cloud Windows*), Release `cloud-<Version>` mit Sicherung nach Google Drive.
- Neu: **Demo-Modus** (`DEMO=1`): 8 simulierte Shelly-Geräte über MQTT – Lampe, Dimmer, Rollladen, Kühlschrank mit
  Kompressor-Zyklen, Waschmaschine mit Waschgängen, Steckdose, Außenlicht, Temperatur-/Feuchtefühler – mit Räumen,
  Wäsche- und Kühlgeräte-Erkennung und einer Woche Verlauf. Schalten, Dimmen und Rollladen fahren funktionieren.

#### Pagurus Werkzeug 1.0.3 / Scanner 1.1.1

- RiffOS Flasher und Werkzeug arbeiten mit den Variantennamen `pagurus-…` (`--variant pagurus-1pm`), erkennen
  Geräte mit alter Firmware (`HERMIT-…`) weiterhin und laden `bin/pagurus-*.bin`. mg2hermit heißt jetzt mg2pagurus.

#### Pagurus OS 1.22.0

Umbenennung hermit → pagurus, Schritt 2 und 3 aus [docs/UMBENENNUNG.md](docs/UMBENENNUNG.md). Vorhandene Geräte merken nichts davon.
- Firmware meldet sich als **`pagurus-os/<ver>`**, Modelle heißen **`PAGURUS-…`**, Varianten **`pagurus-…`**
  (z. B. `pagurus-1pm`, `pagurus-midea-esp32s3`), Loader `pagurus-loader-…`, User-Agent `PagurusOS/…`.
- **Geräte-ID bleibt:** Ein Gerät, das schon eingerichtet war, behält beim Update seine ID `hermit-<modell>-<mac>` –
  und damit MQTT-Präfix, Hostname/mDNS, Zugangspunkt und den Eintrag in der Cloud. Gemerkt in `/idpre`
  (ESP32: Einstellung `idPre`), übersteht auch das Zurücksetzen. Nur frisch geflashte Geräte heißen `pagurus-…`.
- RPC `Pagurus.Gpio`, `Pagurus.Stm`, `Pagurus.TestImport`; die alten Namen `Hermit.*` gehen weiter.
- Update-Adresse jetzt `riffos-dev/pagurus`; eine gespeicherte alte Adresse (`oeltensack/pagurus-os`) wird beim Start umgestellt.
- Release: `bin/pagurus-*.bin` und `update/pagurus-*.json`. Die alten Namen (`hermit-*` in `update.json`, `update/hermit-*.json`,
  `bin/hermit-*.bin`) bleiben als Weiterleitung auf dieselben Dateien – Geräte mit älterer Firmware finden ihr Update.

#### Pagurus Cloud 1.38.0

Umbenennung hermit → pagurus, Schritt 4 aus [docs/UMBENENNUNG.md](docs/UMBENENNUNG.md) – ohne Handarbeit.
- Container und Images heißen `pagurus-cloud`, `pagurus-mosquitto`, `pagurus-matter`, `pagurus-ntfy`,
  `pagurus-cloud-updater`. Das automatische Update legt Cloud, Mosquitto und Matter-Bridge unter dem neuen Namen neu
  an (Daten, Volumes und `.env` bleiben). Der Updater selbst behält seinen alten Namen bis zu einem `docker compose up -d` von Hand.
- Updater findet die Cloud über das Compose-Label statt über den Namen; `PAGURUS_CLOUD_DIR` (alt: `HERMIT_CLOUD_DIR`
  wird weiter gelesen); Archiv-Download von `riffos-dev/pagurus`.
- `hermit_cloud.py` → `pagurus_cloud.py`; `hermit_cloud` bleibt als Verweis, damit bestehende systemd-Dienste
  (`uvicorn hermit_cloud:app`) weiterlaufen.
- MQTT: Cloud schickt RPCs als `pagurus-cloud`, Matter-Topics `pagurus-cloud/matter/…`. Die alten Namen
  `hermit-cloud/…` werden weiter bedient, bis sich die neue Matter-Bridge meldet; dann löscht die Cloud die alten
  gespeicherten Nachrichten.
- Adopt kennt auch Geräte-IDs `pagurus-…` (frisch geflashte Geräte ab Pagurus OS 1.22.0).
- Pagurus-OS-Versionsprüfung und Cloud-Updates über `riffos-dev/pagurus`.
- Oberfläche und Doku zeigen **RiffOS** als Dachmarke (technische Namen bleiben `pagurus-…`).
- **Bleibt:** MQTT-Benutzer `hermit` (steht auf jedem Gerät), API-Felder `hermit`/`hermit_latest` (Oberfläche, TV-App).

#### Pagurus Cloud 1.39.0

- Neu: **Erkennung in Kamerabildern**, lokal in der Cloud, nur CPU (`app/vision.py`, *Kameras → Erkennung*):
  - **Gesichter** (OpenCV YuNet + SFace): Personen mit Fotos einlernen (Hochladen, Kamerabild oder unbekanntes
    Gesicht aus dem Verlauf zuordnen), Ähnlichkeit und Mindestgröße einstellbar.
  - **QR-Codes** (OpenCV): bekannte Codes mit Namen.
  - **Kennzeichen** (fast-alpr, YOLOv9 + OCR `cct-s-v2-global`): bekannte Kennzeichen mit Namen, O/0 und I/1
    gelten als gleich, auf Wunsch ein Zeichen Abweichung; unbekannte erst nach zweimal gleichem Lesen.
  - Je Kamera einzeln an/aus, Reolink auf Wunsch nur bei Bewegung. *Testbild* mit Rahmen und Rechenzeit,
    Verlauf mit Bildausschnitten (Standard 14 Tage).
  - Ereignisse für Regeln: `face.<person>`/`face.known`/`face.unknown`, `qr.<code>`/`qr.known`/`qr.unknown`,
    `plate.<name>`/`plate.known`/`plate.unknown` (Gerät = Kamera). MQTT `pagurus-cloud/vision/<kamera>/<art>`
    (+ `…/last` retain). Push mit Bild je Art einstellbar.
  - Modelle laden beim ersten Einschalten nach `data/vision/models`. Abschaltbar beim Bauen mit `VISION=0`
    (eigene `requirements-vision.txt`) – die Cloud läuft ohne die Pakete normal weiter.
- Neu: **beliebige Kameras** neben Reolink: Standbild-URL (z. B. ESP32-CAM `http://IP/capture`), MJPEG-Stream,
  RTSP (über OpenCV/FFmpeg), Anmeldung per Basic/Digest oder in der URL. Standbild, Livebild, Klingel-Bild und
  Erkennung funktionieren damit genauso.
- Einmalig: Das Update baut das Cloud-Image neu (OpenCV/ONNX, dauert einige Minuten länger).

#### Pagurus Cloud 1.39.1

- Erkennung: **„+ Aktion festlegen“** direkt bei jeder Person, jedem QR-Code und Kennzeichen sowie für unbekannte
  Gesichter/Codes/Kennzeichen (*Kameras → Erkennung*). Öffnet eine fertig ausgefüllte Regel (Kamera + Ereignis),
  nur noch das Ziel wählen, z. B. Türfalle einschalten. Vorhandene Regeln stehen daneben und lassen sich anklicken.
- Regel-Dialog: Bei einer Kamera schlägt das Feld *Ereignis* die passenden Ereignisse vor (`face.<person>`, `qr.…`,
  `plate.…`, `motion` …). Hilfetext unter *Ereignis* nutzt wieder die volle Breite.

#### Pagurus Cloud 1.39.2

- Regeln, Szenen und Zeitpläne können jetzt auch **Schlösser** (Nuki) schalten: *Tür öffnen*, *aufschließen*,
  *abschließen*. Die Haustür steht in der Ziel-Auswahl als „(Schloss)“. *Tür öffnen* bei einem Schalter
  (Türfalle) schaltet ihn ein.
- „+ Aktion festlegen“ unter *Kameras → Erkennung* schlägt jetzt *Tür öffnen* vor.

#### Pagurus OS 1.23.0

- **Dimmer 2:** dimmt jetzt auch mit STM32-Firmware 3.x (z. B. 3.111). Pagurus schickte die Befehle an den STM32 zu dicht
  hintereinander; er hängte sich auf, bis sein Watchdog ihn neu startete – Licht ließ sich nicht dimmen, Leistung 0 W.
  Jetzt wird vor jedem Befehl seine Antwort abgewartet. Leistung bei STM 3.x im W×20-Format.
- **Dimmer 2:** Fehler „STM antwortet nicht“ wird wieder gemeldet (blieb bisher während der Neuerkennung aus).
- **Dimmer 2:** `Pagurus.Stm` zeigt die letzten Rahmen (`log`), `Pagurus.StmSend` sendet Rohbefehle (Diagnose).
- **Update über HTTPS:** stürzte beim Dimmer 2 aus Speichermangel ab (Update-Prüfung 2 min nach dem Start → Neustart
  im Kreis). MQTT wird jetzt vor der TLS-Verbindung getrennt; reicht der Speicher trotzdem nicht, gibt es eine
  Fehlermeldung statt eines Absturzes.
- **RPC per GET:** Parameter in der URL (`/rpc/Light.Set?id=0&on=true`) wurden ignoriert, jetzt wieder ausgewertet.
- `Sys.GetStatus`: `ram_max_block` und nach einem Absturz `reset_info` (Ursache, Adresse).

#### Pagurus Cloud 1.40.0

- **FRITZ!DECT über die FRITZ!Box:** Unter *Einstellungen → Geräte* Adresse, Benutzer (Recht „Smart Home“) und
  Kennwort eintragen. Steckdosen (DECT 200/210) schalten mit Leistung und Energie, Heizkörperregler
  (DECT 301/302, Comet) mit Ist/Soll, Komfort/Absenk und Boost, Lampen (DECT 500) mit Helligkeit, Fühler (DECT 440,
  Kontakte) mit Temperatur/Feuchte. Alle als normale Geräte in Regeln, Szenen, Zeitplänen und über Matter.

#### Pagurus Cloud 1.40.1

- FRITZ!DECT: Nach dem Schalten meldet die FRITZ!Box per DECT einige Sekunden lang noch den alten Zustand. Die Cloud
  übernahm diesen und zeigte (auch in Matter/Alexa) wieder „an“, obwohl gerade ausgeschaltet wurde. Der geschaltete
  Zustand gilt jetzt, bis die Box ihn bestätigt (höchstens 20 s). Umschalten nutzt den bekannten Zustand statt
  `setswitchtoggle`.

### 5. Dezember 2026

#### Pagurus OS 1.24.0

- **Dimmer 2: Nachtmodus** wie beim Original-Shelly: Wird das Licht im Zeitfenster (z. B. 22:00–06:00) eingeschaltet,
  geht es mit fester Helligkeit an. Außerhalb gilt wieder die vorige Helligkeit. Dimmen per Taster oder eine beim
  Einschalten angegebene Helligkeit haben Vorrang. Einstellbar unter *Schalter / Licht → Nachtmodus* bzw. per
  `Light.SetConfig` `{"night_mode":{"enable":true,"brightness":10,"active_between":["22:00","06:00"]}}` (wie Shelly Gen2+).

#### Pagurus Cloud 1.41.0

- Shelly RGBW2 mit Pagurus OS (`rgbw:0`): Schalten, Helligkeit, Regeln/Szenen, Taster-Modus und Matter wie andere Lichter.

#### Pagurus OS 1.25.0

- **Neu: Shelly RGBW2** (`pagurus-rgbw2`, Farbmodus): RGB + Weiß als ein Licht `rgbw:0` wie die Shelly Plus RGBW PM
  (`RGBW.Set` mit `brightness`, `rgb`, `white`), Gen1-kompatibel über `/color/0`. Eingang SW mit Folgen/Umschalten/Taster,
  Überblenden, Nachtmodus, Alexa (Helligkeit). Weboberfläche mit Farbwähler und Weiß-Regler. Umstieg von der
  Original-Firmware mit dem Flasher.
- **Duo: Nachtmodus** wie beim Dimmer 2 (`CCT.SetConfig` `night_mode`, Weboberfläche *Licht → Nachtmodus*).

#### Pagurus OS 1.25.1

- **Shelly 2.5: Leistungsmessung (ADE7953)** robuster: I2C-Bus wird vor dem Start freigeräumt, Clock-Stretching
  erlaubt, Lesen fällt bei Fehlern auf STOP statt Repeated Start zurück, nach Fehlern wird der Chip neu aufgesetzt.
  Neue Diagnose `Pagurus.Ade` (Busscan, Fehlercode, Lesetest; `{"reinit":true}` setzt neu auf).

#### Pagurus Cloud 1.41.1

- **Nuki: Schlaf statt „keine Verbindung zum Broker“.** Das Smart Lock 3.0 Pro trennt im WLAN-Energiesparmodus MQTT
  immer wieder (Last Will `connected=false`). Die Karte zeigt jetzt „schläft seit …“ und wie oft es heute eingeschlafen
  ist; jede Meldung vom Schloss gilt als verbunden. Offline-Meldung erst nach 6 h (`NUKI_OFFLINE_ALERT_AFTER`).
- Befehle (Karte und Regeln) an ein schlafendes Schloss werden gemerkt und beim Wiederverbinden nachgesendet
  (höchstens 5 min, nicht doppelt, wenn das Schloss den Befehl schon bestätigt hat).

#### Pagurus OS 1.26.0

- **Ersatz-IP bei DHCP-Ausfall** (alle Varianten, ESP8266 und ESP32): Das Gerät merkt sich die zuletzt per DHCP
  bezogene Adresse (IP, Maske, Gateway, DNS; gespeichert nur bei Änderung). Ist es mit dem WLAN verbunden, bekommt
  aber 20 s lang keine Adresse (Router-Neustart, DHCP-Server aus, Lease abgelaufen), nimmt es diese Adresse statisch.
  So schalten Taster, Aktionen und MQTT untereinander weiter. Solange die Ersatz-IP aktiv ist, fragt das Gerät jede
  Minute per DHCPDISCOVER nach (ohne Verbindungsabbruch) und wechselt zurück auf DHCP, sobald ein Server antwortet.
- Statt der letzten Adresse lässt sich eine **feste Ersatz-IP** eintragen oder die Funktion abschalten:
  Weboberfläche *WLAN → Wenn DHCP ausfällt*, API `WiFi.SetConfig` `{"config":{"sta":{"fallback":{"mode":"last|static|off",
  "ip","netmask","gw","nameserver"}}}}`. `WiFi.GetConfig` zeigt zusätzlich `sta.fallback.last`, `WiFi.GetStatus`
  `fallback` (aktiv), `fallback_s`, `fallback_uses`. Bei statischer IP ohne Wirkung.

#### Unveröffentlicht

- **Neu: Brauchwasser-Wärmepumpe per Modbus RTU** (`pagurus-bwwp-esp32s3`, `pagurus-bwwp-esp32`): ESP32-S3 oder
  ESP32 mit RS485-Wandler am Vesttherm-Regler (Bosch/Buderus BW270, BW400, Weider BWP, Ecodesign …). Eigene
  Weboberfläche: Temperaturen, Relais, Soll, Betriebsart, PV-Modus, Ferien, Boost, alle Holding-Register
  lesen/schreiben, Busparameter suchen. RPC `BWWP.*`, Status `bwwp:0`, MQTT optional.
  Beschreibung in [esp32/README.md](esp32/README.md#brauchwasser-wärmepumpe-per-modbus-pagurus-bwwp-esp32s3-pagurus-bwwp-esp32).

#### Pagurus Cloud 1.41.2

- Nuki: Ein Befehl bleibt gemerkt, bis das Schloss ihn bestätigt (`commandResponse`) oder sich bewegt. Hat sich das
  Schloss schlafen gelegt, bevor der Broker die Trennung bemerkt (Last Will erst nach dem Keepalive), wird beim
  Wiederverbinden nachgesendet.
- Laufzeitmessung: Karte zeigt „letzter Befehl nach X s bestätigt (schlief)“, Log (`docker logs`) zeigt
  Senden, Trennen, Wiederverbinden mit Schlafdauer und Nachsenden.

#### Pagurus OS 1.26.1

- Tuya-BLE-Gateway: startete in einer Schleife neu (WLAN ohne Modem-Sleep ist mit Bluetooth nicht erlaubt). Modem-Sleep jetzt an.

### 6. Dezember 2026

#### Pagurus Cloud 1.42.0

- Tuya-BLE-Gateway: Knopf *Tuya-Schlüssel …* im Gerätedialog. Die Cloud meldet sich einmal mit dem Login der
  Smart-Life- oder Tuya-Smart-App an, holt LocalKey und SecKey aller am Gateway eingetragenen Fühler und schreibt
  sie ins Gateway. Das Passwort wird nicht gespeichert. Neue Abhängigkeit `tuya-mobile`.

#### Pagurus OS 1.26.2

- Tuya-BLE-Gateway: neuere Tuya-Bluetooth-Fühler (Dienst 0xFD50, z. B. TH05Y mit BLE-Modul 2.0). Anmeldung mit
  LocalKey + SecKey (Schlüssel v2), FD50-Rahmen, MTU 247. Neues Feld *SecKey* je Fühler (`TuyaBle.SetConfig`
  `sec_key`, `GetConfig` zeigt `sec_key_set`).
- Das Gateway probiert die Anmelde-Varianten der Reihe nach durch und merkt sich die passende
  (`TuyaBle.Poll` `{"mode":N}` erzwingt eine). `TuyaBle.GetStatus` zeigt `diag` (je Variante MTU und empfangene
  Meldungen), `gatt` (Dienste) und mit `nearby=true` alle Bluetooth-Geräte in Reichweite.

#### Pagurus Cloud 1.42.1

- Behoben: Weboberfläche blieb leer (Zeilenumbruch in einer Zeichenkette des Tuya-Schlüssel-Dialogs).

#### Pagurus Cloud 1.43.0

- Regeln mit Auslöser *Ereignis* (z. B. Gesichtserkennung `face.daniel`) haben zwei neue Bedingungen:
  - **Sperre:** nicht ausführen, wenn ein Schloss bzw. Türkontakt in den letzten N Minuten (Standard 3) offen,
    aufgeschlossen oder geöffnet war oder gerade offen ist – die Haustür geht nicht mehr auf, wenn man rausgeht oder
    vor der Tür steht.
  - **Nur wenn geklingelt:** eine bestimmte oder beliebige Klingel (*Kameras → Klingel*, z. B. Eingang 2 eines i4)
    innerhalb von N Sekunden (Standard 30) vor oder nach dem Ereignis.
- Bestehende Erkennungs-Regeln, die ein Schloss öffnen, bekommen beim Update einmalig die Sperre (3 min).
  „+ Aktion festlegen“ setzt Schloss und Sperre gleich mit ein.
- Log-Zeilen „Regel … nicht ausgeführt – Sperre …“ bzw. „wartet … auf Klingel“ in `docker logs pagurus-cloud`.

#### Pagurus Cloud 1.44.0

- **Tuya ist jetzt ein Add-on** und nicht mehr Teil der Grundversion: Auswertung der Tuya-BLE-Gateway-Fühler
  (`status/tuyable:<n>`), Knopf *Tuya-Schlüssel …* und die Bibliothek `tuya-mobile`. Einschalten mit `TUYA=1` in
  der `.env`, dann Cloud neu bauen (nativ: `requirements-tuya.txt`). Ohne Add-on ignoriert die Cloud diese Meldungen.
- Firmware **Tuya-BLE-Gateway** (`pagurus-tuyable-esp32`) ist nicht mehr im Release und bekommt keine Updates mehr.
  Der Quellcode bleibt (`pio run -e tuyable`).

#### Pagurus Cloud 1.44.1

- Erkennung, Liste *Erkannt*: **Löschen** je Eintrag, **Liste leeren** (alles oder nur die gewählte Art) und
  **Als Datei sichern** – ZIP mit `erkannt.csv` (Semikolon, für Excel) und den Bildausschnitten (`bilder/<Nr>.jpg`).
  Eingelernte Personen, QR-Codes und Kennzeichen bleiben beim Leeren erhalten.
  API: `DELETE /api/vision/log/<id>`, `DELETE /api/vision/log[?kind=…]`, `GET /api/vision/log/export.zip[?kind=…]`.

#### Pagurus Cloud 1.44.2

- **Gesicht + Klingel reagiert sofort:** Stand jemand länger als die Klingel-Zeit (Standard 30 s) vor der Tür, bevor er
  klingelte, passierte nichts, bis das Gesicht nach der Sperrzeit der Erkennung (30 s) erneut gemeldet wurde – oder gar
  nicht. Jetzt zählt beim Klingeln, ob das Gesicht in den letzten N Sekunden **zu sehen war**; die Regel läuft im
  selben Moment. Kein doppeltes Auslösen, wenn das Gesicht danach noch einmal gemeldet wird.
- Log-Zeile „Regel …: Klingel … + face.… (vor N s gesehen) – ausführen“ in `docker logs pagurus-cloud`.

#### Pagurus Cloud 1.45.0

- **Shelly Wall Display mit ShellyElevate** (Android-App statt Shelly-Firmware): Die Cloud hört auf
  `shellyelevatev2/<Client-ID>/…` und führt das Display als `elevate-<Name>` – Relais schalten (auch in Regeln,
  Szenen, Zeitplänen, Matter), zweites Relais als eigene Zeile, Temperatur/Feuchte/Helligkeit als Fühler, Taster und
  Wischgesten als Regel-Ereignisse, Online/Offline per Last Will. Karte mit Messwerten und Knöpfen für Bildschirm
  wecken/schlafen, Helligkeit, Nachtmodus, Seite neu laden. Einrichtung im README.
- API: `POST /api/elevate/<id>/display`.

#### Pagurus Cloud 1.45.1

- Nuki: Nach dem Aufwachen stellt der Broker den gemerkten Befehl selbst zu. Die Cloud sendet jetzt erst nach, wenn
  8 s nach dem Wiederverbinden keine Bestätigung kam – vorher kam der Befehl doppelt an (Antwort 69 „beschäftigt“).
- Antwort 69 (Schloss beschäftigt) wird nicht mehr als „Befehl abgelehnt“ angezeigt oder gemeldet.

#### Pagurus Cloud 1.45.2

- Fehlermeldungen in Dialogen (z. B. Regel bearbeiten) waren hinter dem offenen Dialog versteckt – beim Speichern
  passierte scheinbar nichts. Die Meldung erscheint jetzt im Dialog, der Dialog bleibt bei einem Fehler offen.
- Regel speichern: Fehler beim Zusammenstellen der Regel werden angezeigt statt still abzubrechen.

#### Pagurus Cloud 1.45.3

- Erkennung: „+ Aktion festlegen“ legte bei jedem Klick eine **neue** Regel an – wer darüber „bearbeitet“ hat, bekam
  doppelte Regeln, und die alten (z. B. Sperre 3 min) lösten weiter aus. Vorhandene Regeln stehen jetzt mit Klingel/Sperre
  und „bearbeiten“ in der Liste, der Link für neue Regeln heißt „+ zusätzliche Regel“.
- Mehrere Regeln für dasselbe Ereignis werden markiert; „nur die neueste behalten“ löscht nach Rückfrage die älteren.

#### Pagurus Cloud 1.45.4

- **Abmelden** überall, wo die Cloud Zugangsdaten speichert:
  - *FRITZ!DECT*: „Abmelden“ löscht Adresse, Benutzer und Kennwort, beendet die Sitzung an der Box und stoppt die
    Abfrage. Die FRITZ!-Geräte bleiben offline in der Liste.
  - *Fernzugang-Portal*: „Trennen“ löscht Adresse und Schlüssel.
  - *Push-Nachrichten*: „Abmelden“ löscht ntfy-Adresse/-Token sowie Telegram-Token und Chat-ID.
  - *Kameras*: „gespeichertes Passwort löschen“ im Kamera-Dialog.
  - Matter hatte schon „Alle Verbindungen löschen“. Gen2-Passwort und Tuya-Login werden nicht gespeichert.

#### Pagurus OS 1.27.0

- **Dimmer 2: Einmessen** wie beim Original-Shelly (nur mit Original-STM32-Firmware): Weboberfläche → Licht →
  „Einmessen starten“. Der Dimmer misst bei 100 % die Volllast und fährt dann in 0,5-%-Schritten hoch; die
  Tabelle geht an den STM32 (Befehle 0x30/0x31), wird gespeichert und nach jedem Start wieder gesendet.
  Abbrechen und „Einmessung löschen“ möglich. API: `Light.CalibrateDimming`, Stand in `Light.GetStatus`
  (`calibrated`, `calibration`).

#### Pagurus OS 1.27.1

- **Dimmer 2:** Meldung „stm_no_response“ und ständiges Neu-Erkennen des STM32 behoben. Kam eine Antwort genau
  beim Millisekundenwechsel, lief die Zeitrechnung über und der STM32 galt sofort als ausgefallen; danach wurden
  Einstellungen und Tabellen jedes Mal neu gesendet.

#### Pagurus Cloud 1.46.0

- **Übersichtlichere Navigation:** 8 Hauptbereiche statt 12 Reiter – Geräte · Klima (Heizen/Kühlen, Warmwasser,
  Beschattung) · Haushalt (Wäsche, Kühlgeräte) · Energie · Kameras · Automatik (Regeln & Zeitpläne, Scripte) ·
  Meldungen · Einstellungen. Unterreiter erscheinen unter der Hauptzeile, der zuletzt benutzte Unterreiter je Bereich
  wird gemerkt. Alte Links mit `#hz`, `#kg` usw. funktionieren weiter.
- **Ungenutzte Bereiche ausgeblendet:** Bereiche ohne Geräte (keine Kamera/Klingel, kein Warmwasser, keine Rollläden …)
  verschwinden aus der Navigation. Bleibt nur ein Unterreiter übrig, heißt der Bereich wie dieser (z. B. „Beschattung“).
  Zum Einrichten: *Einstellungen → Allgemein → Ansicht → Alle Bereiche anzeigen*. `/api/info` liefert dafür `used`.

- **Handy-Ansicht** (Browser und Cloud-Reiter der Pagurus-App):
  - Dialoge wie „Bearbeiten“ setzen auf dem Handy den Cursor nicht mehr ins erste Feld. Vorher sprang die Tastatur
    auf, der Dialog schrumpfte auf das Namensfeld zusammen und lag über den Gerätekarten. Dialoge sind jetzt
    bildschirmbreit, scrollen in sich und haben eine Mindesthöhe.
  - Die Reiter stehen in einer wischbaren Zeile statt in vier Zeilen, der aktive Reiter wird in die Mitte gerollt.
  - Gerätekarten in Räumen einspaltig mit weniger Rand, Links (Gerät öffnen, Energie, Bearbeiten) größer zum Tippen,
    Raum-Sprungleiste wischbar.
  - Beschattung → Frostschutz: Eingabe und Beschriftung brechen nicht mehr auseinander.

#### Pagurus Cloud 1.47.0

- **Victron per Bluetooth** (Instant Readout wie in VictronConnect, lokal, ohne GX und VRM, nur lesen):
  SmartSolar/BlueSolar MPPT, SmartShunt/BMV, Smart Battery Sense, Orion Smart/XS, Phoenix-Wechselrichter,
  Blue Smart/Skylla-Ladegeräte, MultiPlus/Quattro (VE.Bus-Dongle), Multi/Inverter RS, Lithium Smart, Lynx Smart BMS,
  Smart BatteryProtect, DC-Energiezähler.
  - Empfänger ist ein Shelly Gen2+/Gen3/Gen4 mit Original-Firmware in Reichweite: *Einstellungen → Geräte →
    Victron per Bluetooth → Als Victron-Empfänger einrichten* spielt das Script `pagurus-victron` auf und schaltet
    Bluetooth ein. Mehrere Empfänger möglich, ein Victron-Gerät bleibt ein Gerät (`victron-<adresse>`).
  - Gehörte Victron-Geräte erscheinen in der Liste; Schlüssel aus VictronConnect (Produktinfo → Instant Readout →
    Anzeigen) eintragen, dann wird das Gerät angelegt. Falscher Schlüssel wird angezeigt.
  - Gerätekarte zeigt Zustand, Batteriespannung/-strom, Ladung, PV-Leistung, Ertrag heute, Restzeit, Temperatur usw.
    Temperatur geht in die Fühlerdaten. Nach 10 Minuten ohne Empfang: offline.
  - Entschlüsselung (AES-CTR) in reinem Python, kein Zusatzpaket nötig. API `/api/victron`, `/api/victron/key`,
    `/api/victron/gateway`.

#### Pagurus Cloud 1.47.1

- Pagurus-App (Android-WebView): Bearbeiten-Dialoge schrumpften auf eine Zeile, weil die WebView `vh` als 0 meldet.
  Die Seite misst die Höhe jetzt selbst (`--vh`), Dialoge haben zusätzlich eine Höhe relativ zum Bildschirm.
- Touch-Erkennung für „kein automatischer Fokus“ auch über `maxTouchPoints`.

#### Pagurus Cloud 1.47.2

- Handy/App: Dialoge erscheinen auf Touch-Geräten als scrollbarer Abschnitt an der aktuellen Stelle der Seite statt
  als Fenster mit fester Höhe. Damit spielt es keine Rolle mehr, welche Bildschirmhöhe die Android-WebView meldet
  (dort schrumpfte der Bearbeiten-Dialog auf einen schmalen Schlitz).

#### Pagurus OS 1.27.2

- **Dimmer 2:** Die Einmess-Tabelle liegt nicht mehr dauerhaft im RAM, sondern wird beim Senden an den STM32 aus
  dem Dateisystem gelesen (Messpunkte nur während des Einmessens im RAM). Mit 1.27.0 fehlte dem Dimmer dadurch
  der Speicher für das HTTPS-Update („update.json: HTTP -1“).

#### Pagurus App 1.7.2

- Reiterbeschriftung einzeilig, die Cloud-Seite weicht der Tastatur aus

#### Pagurus App 1.7.3

- WebView mit fester Größe – Cloud-Dialoge schrumpfen nicht mehr; Korrektur wirkt unabhängig von der Cloud-Version

#### Pagurus App 1.7.4

- Cloud-Dialoge ohne Höhenbegrenzung (WebView meldete Höhe 0)

### 7. Dezember 2026

#### Pagurus OS 1.28.0

- **Neu: Gästeanzeige 7"** (`pagurus-gast-8048s070`) für das Sunton ESP32-8048S070 (ESP32-S3, 800×480, Touch GT911),
  gedacht für die Ferienwohnung Haus Elbstrom. Zeigt Gäste-WLAN mit Name, Passwort und QR-Code (aus dem
  Gäste-WLAN-Programm oder fest eingetragen), Wetter heute/morgen, Ebbe/Flut mit Pegel und 48-Stunden-Verlauf,
  Hausinfos aus der Gästemappe als blätterbare Karten, Uhr und Datum. Letzter Stand bleibt im Flash und wird
  auch ohne Netz angezeigt.
  - Bildschirm *immer an* (Tag/Nacht) oder *bei Bewegung*: hell bei Bewegung oder Berührung, dann gedimmt, dann aus.
  - Bewegungsmelder an IO17/IO18 (Stecker P4/P5), über ein MQTT-Topic oder per `Gast.Motion`.
  - Pagurus Cloud: Hintergrundlicht als `light:0`, Bewegungen als Ereignis `motion:0`, Einstellungen in der
    Weboberfläche (Reiter *Anzeige*, *Bildschirm*, *Inhalt*).
  - Foto-Diashow von microSD (FAT32, Ordner `bilder`, JPG 800×480) nach einstellbarer Zeit ohne Berührung.
  - Erstes Aufspielen per USB mit `pagurus-gast-8048s070-factory.bin` ab 0x0, danach Updates wie bei allen Geräten.
- Release-Skript: Komplettabbild auch für 16-MB-Flash.
- ESP32 allgemein: Bei mehreren Access Points mit gleicher SSID (Omada, Mesh) wird der stärkste gewählt statt des
  ersten gefundenen. Ist der Einrichtungs-WLAN offen, versucht das Gerät die Anmeldung nur noch jede Minute, damit
  das Handy den Einrichtungs-WLAN zuverlässig sieht.

#### Pagurus Cloud 1.48.0

- **Türspion / Wandtafeln:** Kameras und Nuki-Schlösser lassen sich als Kacheln auf Wandtafeln legen (zwei Felder
  breit). Kamera-Kachel mit laufend erneuertem Standbild, Schloss-Kachel mit Öffnen/Auf/Zu.
- Neue **Tür-PIN** je Wandtafel (4–8 Ziffern, gespeichert als Hash). Öffnen und Aufschließen über die Tafel
  verlangen die PIN, Abschließen nicht. 5 Fehlversuche sperren 5 Minuten. Jede Öffnung über eine Tafel landet als
  Meldung im Protokoll.
- Neue Schnittstellen für Anzeigen: `/wd/<tafel>/door` (Schloss, Kameras, erkannte Gesichter, Klingel- und
  Gesichts-Ereignisse per Long-Poll) und `/wd/<tafel>/snap/<kamera>.jpg?w=&h=` (verkleinertes Baseline-JPEG).
- Erkennung: bekannte und unbekannte Gesichter erscheinen als Ereignis in der Kamera-Liste; beim Klingeln wird
  mitgeschickt, wer gerade erkannt ist.

#### Pagurus OS 1.29.0

- **Neu: Türspion 7"** (`pagurus-tuer-8048s070`) für das Sunton ESP32-8048S070 (ESP32-S3, 800×480, Touch GT911).
  Zeigt den Zustand der Haustür (Nuki: zu/auf/offen, Tür, Akku, schläft) und die letzten Klingel- und
  Gesichts-Ereignisse. Beim Klingeln springt der Bildschirm an und zeigt das Kamerabild als Einzelbilder
  (640×360, je nach Kamera 2–3 Bilder/s) mit erkanntem Namen oder „Unbekannt“.
  - Tür öffnen, auf- und abschließen per Touch. Öffnen und Aufschließen fragen die Tür-PIN der Wandtafel ab
    (Ziffernblock), ohne PIN eine Rückfrage. Nach 5 falschen PINs ist die Tafel 5 Minuten gesperrt.
  - Daten kommen aus einer Wandtafel der Pagurus Cloud (Kamera + Schloss, „Schalten erlaubt“), gebunden an die
    IP des Geräts oder über den Schlüssel. Ereignisse kommen sofort per Long-Poll.
  - Bildschirm wie bei der Gästeanzeige (immer an oder bei Bewegung, Nachtzeit), Hintergrundlicht als `light:0`,
    Bewegung als `motion:0`, Status `tuer:0`, RPC `Tuer.*`.
  - Erstes Aufspielen per USB mit `pagurus-tuer-8048s070-factory.bin` ab 0x0.

#### Pagurus Cloud 1.49.0

- **Neu: WiZ-Lampen und -Steckdosen** lokal per WLAN (UDP 38899, JSON), ohne WiZ-Cloud. *Einstellungen → Geräte →
  WiZ-Lampen und -Steckdosen → Jetzt suchen* fragt jede Adresse der eingestellten Netze einzeln ab (geht auch über
  VLANs und aus dem Docker-Netz), einzelne Geräte auch per IP. Gefundene Geräte erscheinen als `wiz-<MAC>`:
  RGB-Lampen mit Farbe, Weißton und Szenen, Weißton-Lampen, dimmbare Lampen und Steckdosen (mit Leistung und
  Energie, wenn der Stecker misst).
  - Schalten und Dimmen wie bei Shellys: Gerätekarte, Regeln, Szenen, Zeitpläne, Wandtafel und **Matter**
    (Lampen als Dimmer, Steckdosen als Steckdose oder Licht). Farbe, Weißton und WiZ-Szene direkt auf der Karte,
    per API `POST /api/wiz/<dev>/set`.
  - Zustand alle 5 s (einstellbar). Alle 10 Minuten Suche nach neuen Geräten und geänderten IPs (DHCP), sofort
    auch, wenn ein Gerät nicht mehr antwortet.
  - Neuere WiZ-Firmware mit signierten Befehlen: Signierschlüssel (`udp_signing_key` bzw. der ganze Export der
    WiZ-App) eintragen, mehrere Zuhause möglich, **Schlüssel löschen** entfernt ihn.
  - Abschaltbar wie ein Add-on: `WIZ=0` in der `.env`.

### 8. Dezember 2026

#### Pagurus Cloud 1.50.0

- **Zeitpläne, Regeln und Szenen: Helligkeit für Dimmer.** Neue Aktion *einschalten mit Helligkeit* (1–100 %) für
  Dimmer, Weißton- und RGBW-Lampen (Shelly/Pagurus, WiZ, FRITZ!DECT). Bei Räumen gilt die Helligkeit für die
  Lampen, Schalter im Raum werden einfach eingeschaltet.
- **Sanft ein- und ausdimmen:** bei *einschalten mit Helligkeit* und *ausschalten* lässt sich eine Dauer in Minuten
  einstellen (z. B. bei Sonnenuntergang über 30 min auf 70 % eindimmen, um 23 Uhr über 15 min ausdimmen). Das Dimmen
  beginnt zur eingestellten Zeit, bei aus mit 1 %; Pagurus-/Shelly-Lampen blenden jeden Schritt selbst über
  (`transition_duration`). Wer zwischendurch schaltet (Karte, Taster, Matter, Wandtafel), beendet das Dimmen.
- Die Aktionsliste passt jetzt zum Ziel: Lampen und Schalter *einschalten/ausschalten*, Rollläden *öffnen/
  schließen/auf Position*, Schlösser *öffnen/auf-/abschließen*. In den Listen steht z. B. „Licht Treppe auf 70 %
  eindimmen über 30 min“ statt „einschalten (Rollladen: öffnen)“.
- Regeln: „wieder aus nach“ gilt auch für *einschalten mit Helligkeit*.

#### Pagurus Werkzeug 1.0.4

- USB-Flasher bietet Türspion 7" und Gästeanzeige 7" (ESP32-8048S070) an, nur bei ESP32-S3 mit 16 MB Flash.

#### Pagurus Cloud 1.50.1

- Wandtafel bearbeiten: Kameras (📷, „Kamera“) und Schlösser (🔒) sind in der Geräteliste erkennbar.

#### Pagurus Cloud 1.51.0

- **Neu: eigene Rubrik „Rollos“** (Hauptmenü neben *Geräte*). Alle Rollläden/Rollos nach Räumen, je Rollo ein Bild
  der aktuellen Stellung, Position in %, ▲ Auf / ■ Stopp / ▼ Zu, Schieber und 25/50/75 %. Beim Fahren zeigt die
  Karte „öffnet auf 40 %“ und aktualisiert sich schneller.
  - **Alle auf / Stopp / Alle zu** oben und je Raum (bei mehreren Rollos im Raum), gleichzeitig statt
    nacheinander; gesperrte und Offline-Rollos werden übersprungen und genannt.
  - Je Rollo: welche **Beschattung** es gerade unten hält (☀), ob es währenddessen **von Hand** bewegt wurde (✋),
    der **nächste Zeitplan** (auch über Raum oder Szene, z. B. „morgen 07:30 öffnen · Morgens auf“) und
    **Fehler** des Geräts (Hindernis, Überlast, Übertemperatur …).
  - Szenen, in denen Rollos vorkommen, als Knöpfe; Hinweis bei aktivem Frostschutz und aktiver Beschattung.
  - Admins: Geräte-Einstellungen und **Kalibrieren** (Laufzeit einmessen) direkt an der Karte.
- *Beschattung* liegt jetzt unter *Rollos* (vorher unter *Klima*).
- Einstellung *Rollos auch unter „Geräte“ zeigen* (*Einstellungen → Allgemein → Ansicht*, Standard an).
- API: `GET /api/covers`, `POST /api/covers/move`, `POST /api/covers/<dev>/calibrate`.
- Demo-Modus: drei Rollos mehr (Wohnzimmer, Küche, Schlafzimmer).

#### Pagurus Cloud 1.51.1

- **Offline-Geräte zeigen keinen alten Stand mehr.** Wird ein Gerät im Betrieb vom Strom getrennt, stand die Karte
  bisher weiter auf „AN“ mit der letzten Leistung, Spannung und Gerätetemperatur (z. B. „offline seit 6 h · 1.633,7 W“).
  Jetzt zeigt der Knopf gestrichelt „OFFLINE“, Leistung „–“, Spannung, Strom, interne Temperatur und Helligkeit
  verschwinden. Der Verbrauch *heute* (kWh/€) bleibt stehen. Rollos zeigen „offline · zuletzt 40 %“, Klimaanlagen
  und Ventilatoren „offline“.
  - Gilt überall, wo Geräte angezeigt werden: Geräte, Rollos, Klima, Wandtafel, Fernzugang-Portal, TV- und
    Handy-App (`/api/devices` liefert für Offline-Geräte Schaltzustand und Messwerte als `null`).
  - Raumzeile („1 von 3 an · ⚡ 245 W“) zählt Offline-Geräte nicht mehr als an und nicht mehr in die Leistung.
  - Kombinierte Kanäle (2PM/2.5) und Energiemesser von Klimaanlagen: offline ebenfalls „–“.
- **Automatik rechnet nicht mit dem eingefrorenen Wert weiter:**
  - Leistungsregeln mit Dauer („seit 10 min über 1000 W“): die Zeit offline zählt nicht mehr mit, nach dem
    Wiederkommen beginnt die Dauer neu (vorher konnte die Regel sofort auslösen).
  - Kühlschrank-Überwachung: der laufende Kompressorlauf endet beim Offline-Gehen; nach dem Wiederkommen gab es
    sonst sofort „Dauerlauf“ bzw. „kein Kühlen“, gerechnet ab der Zeit vor dem Ausfall.
  - Fertig-Erkennung (Waschmaschine & Co.): Leistung wird nicht über die Lücke hochgerechnet, „jetzt“ zeigt offline „–“.
  - Energiezählung war nicht betroffen (zählt nur echte Zählerstände), Matter meldet Offline-Geräte schon als
    „nicht erreichbar“.

#### Pagurus OS 1.30.0

- **Kein Hängenbleiben mehr an einem AP ohne Netz** (alle Varianten, ESP8266 und ESP32). Bisher: Gab ein AP keine
  Adresse (z. B. falsches VLAN oder AP defekt), nahm das Gerät nach 20 s die Ersatz-IP fest und blieb damit für immer
  an diesem AP – im Netz nicht mehr erreichbar, kein MQTT, kein Setup-AP. Anlass: Der IR-Sender Schlafzimmer
  (D1 mini, 1.26.0) war nach 2,5 Tagen Laufzeit spurlos aus dem Netz verschwunden.
  - Gibt ein AP 20 s keine Adresse, wird er 15 min gemieden und erst der stärkste **andere AP mit gleichem Namen**
    probiert (bis zu zwei). Erst wenn auch dort keine Adresse kommt, gilt der DHCP-Server als ausgefallen und die
    Ersatz-IP greift.
  - Mit Ersatz-IP prüft das Gerät, ob es den MQTT-Server erreicht. Klappt das 15 min lang nicht, wird der AP
    gemieden und neu gesucht (DHCP). Ohne eingerichtetes MQTT bleibt es wie bisher.
  - Gemiedene APs gelten auch für die AP-Suche (Roaming) der Shellys und für die Anmeldeversuche im Setup-Modus.
  - `WiFi.GetStatus` meldet `ap_switches` (so oft AP ohne Adresse/Netz gemieden). ESP32-/D1-mini-Varianten
    zusätzlich `bssid` und `channel` und schicken `status/wifi` per MQTT (RSSI, AP und Ersatz-IP in der Cloud).

### 9. Dezember 2026

#### Pagurus OS 1.30.1

- **Fehlgeschlagene Updates können ESP8266-Geräte nicht mehr unbrauchbar machen** (alle ESP8266-Varianten: Shellys,
  Steckdosen, RF-Bridge, IR-Sender D1 mini, Loader). Ursache beim IR-Sender Schlafzimmer (startete nicht mehr,
  Bootloader `e:2`): Ein Download mit falscher SHA-256 (z. B. veralteter GitHub-Cache direkt nach einem Release)
  wurde zwar als „verworfen“ gemeldet, der ESP8266-Updater merkte das vollständige Image aber trotzdem für den
  nächsten Neustart vor. Ein späterer, abgebrochener Download überschrieb den Zwischenbereich nur zur Hälfte, und
  beim nächsten Neustart kopierte der Bootloader dieses Mischimage (Anfang 1.29.0, Rest 1.27.2).
  - Nach SHA-Fehler oder Abbruch wird der Kopierbefehl für den Bootloader jetzt gelöscht, ebenso vor jedem neuen
    Update (Online-Update, Datei-Upload, Loader). ESP32 war nicht betroffen.
  - Geräte, die schon so hängen, brauchen einmal USB (Image ab 0x0 schreiben, Einstellungen bleiben).

#### Pagurus OS 1.30.2

- **Vor jedem Update wird frisch geprüft.** IR-Sender, Klima, Anzeigen und die anderen ESP32/D1-mini-Varianten nahmen
  beim Update-Knopf bzw. `Shelly.Update` die Version, URL und SHA-256 der letzten Prüfung (bis zu 6 h alt). Lag unter
  derselben URL inzwischen eine neuere Datei, passte die Prüfsumme nicht und das Update wurde verworfen (so beim
  IR-Sender Schlafzimmer mit 1.27.2/1.29.0). Jetzt wird update.json direkt vor dem Download neu geladen.
- Shellys: Schlägt diese Prüfung fehl (WLAN, HTTP), wird nicht mehr mit dem alten Treffer installiert.

#### Türspion-App 1.0.0

- Neue Android-App `de.pagurus.tuer` (tuer-app/) für Tablets: zeigt die Türspion-Ansicht im Vollbild, Kiosk per
  Device Owner, Bildschirm hell bei Klingel und Berührung, gedimmt im Leerlauf, Klingelton, Admin-Menü (5× Uhr).

#### Pagurus Cloud 1.52.0

- **Türspion für Tablets:** neue Ansicht `/wd/<tafel>/tuer` (Link in *Einstellungen → Wandtafeln*). Großes Kamerabild
  mit erkanntem Namen, Nuki-Zustand, Öffnen/Auf/Zu mit eigenem PIN-Ziffernblock, Klingel-Banner mit Gong,
  Verlauf der letzten Klingel- und Gesichts-Ereignisse, Kamera umschaltbar. Nach 90 s ohne Berührung dunkel.

#### Türspion-App 1.0.1

- Klingel: eigener Tür-Gong (Ding-Dong) statt Benachrichtigungston, über den Wecker-Kanal (klingelt auch bei
  stummen Medien). Lautstärke und Anzahl Gongs einstellbar (Admin-Menü → Einstellungen), „Klingelton testen“.

#### Pagurus Werkzeug 1.0.5

- Sprechstelle (ESP32 Audio Kit) in der USB-Liste.

#### Türspion-App 1.1.0

- Gegensprechen mit der Sprechstelle: Audio direkt per UDP (Mikrofon nur, solange die Sprechtaste gehalten wird),
  Mikrofon-Berechtigung als Device Owner automatisch, Lautstärke fürs Gespräch einstellbar.

#### Pagurus Cloud 1.53.0

- Türspion-Ansicht `/wd/<tafel>/tuer`: **Gegensprechen** mit der Sprechstelle. Die Tafel liefert Adresse und Port der
  Sprechstelle (Kachel auf der Tafel, sonst die erste Sprechstelle im Netz). In der Türspion-App „🔊 Hören“ und
  „🎤 Halten zum Sprechen“, beim Klingeln hört das Tablet automatisch nach draußen.

#### Pagurus OS 1.31.0

- **Neue Variante Sprechstelle** `pagurus-sprech-a1s` für das Ai-Thinker ESP32 Audio Kit (ESP32-A1S, Codec ES8388):
  Sprechstelle an der Haustür mit Mikrofon und Lautsprecher, Gegensprechen mit der Türspion-App (Tablet) über UDP
  (16 kHz, Port 7070, Wechselsprechen).
  - Bis zu **4 Klingeltaster** direkt am Board (Standard KEY1, KEY3, KEY4, KEY5 = GPIO 36, 19, 23, 18, gegen GND,
    Pins in der Weboberfläche änderbar). Jeder Taster meldet sich in der Cloud als eigener Eingang (`input:0` … `input:3`),
    dazu leiser Gong am Lautsprecher draußen.
  - Weboberfläche: Pegel Mikrofon/Lautsprecher, Lautstärke, Mikrofon-Verstärkung, Eingang (Board-Mikrofone oder
    Klinke), ALC, Taster testen. RPC `Intercom.GetStatus/GetConfig/SetConfig/Ring/Tone`.
  - Board mit Codec AC101 (ältere A1S-Ausführung) wird erkannt und gemeldet, aber noch nicht unterstützt.

### 10. Dezember 2026

#### Pagurus OS 1.31.1

- **Gratuitous ARP jede Minute** (alle ESP8266-Geräte: Shellys, Plugs, RF Bridge, D1 mini): Das Gerät meldet seine
  IP und MAC selbst im Netz, zusätzlich sofort nach jedem gescheiterten MQTT-Versuch. Anlass: IR-Sender Schlafzimmer
  (D1 mini) war nach einem AP-Wechsel 30 min offline. Er beantwortete keine ARP-Anfragen mehr (ESP8266 verpasst dann
  Broadcasts), der Router auf dem Rückweg vom Broker fand ihn nicht, alle Verbindungsversuche zum Broker liefen ins
  Leere, während HTTP und Internet weiter gingen. Erst eine ARP-Anfrage des Geräts selbst (DNS) brachte ihn zurück.
- **MQTT-Wächter** (ESP32-Firmware inkl. D1 mini): Broker bei stehendem WLAN 10 min nicht erreichbar → einmal neu im
  WLAN anmelden (stärksten AP), nach 30 min einmal neu starten (nur wenn der Broker seit dem Start schon erreichbar
  war, also kein Neustart-Kreislauf, wenn der Broker selbst weg ist).
- Diagnose: `MQTT.GetStatus` (auch in `Shelly.GetStatus`) meldet `fails` und `err` (Fehlercode des letzten Versuchs),
  ESP32/D1 mini zusätzlich `down_s`, `drops`, `rejoins`. `WiFi.GetStatus` meldet `garp` (gesendete ARP-Meldungen).
  `MQTT.GetStatus` gibt es jetzt auch auf ESP32/D1 mini.

#### Pagurus Werkzeug 1.0.6

- Flasher erkennt bei Original-Firmware (Shelly 1/1PM) ein Add-on mit Fühler und nimmt die Add-on-Variante selbst.

#### Pagurus Cloud 1.54.0

- Gerätekarte zeigt die **Fühler am Shelly Add-on** (`temperature:100…`, `humidity:100`, z. B. Pagurus OS 1.32.0
  oder Shelly Plus Add-on). Die Temperatur zählt auch für die Raumanzeige.

#### Pagurus OS 1.32.0

- **Fühler am Shelly Add-on** (Varianten `pagurus-1-addon`, `pagurus-1pm-addon`): Das Gen1-Temperatur-Add-on kann
  jetzt außer einem Taster auch **bis zu 3 × DS18B20** oder **1 × DHT22/AM2302** bedienen, wie mit der
  Original-Firmware. Komponenten wie beim Shelly Plus Add-on: `temperature:100…102`, `humidity:100`, gemessen alle 5 s.
  - Betriebsart `auto` (Standard bei neu umgestellten Geräten): beim Start wird ein 1-Wire-Fühler gesucht, sonst ein
    DHT22, sonst bleibt es ein Taster. Das Ergebnis wird gespeichert. Geräte, die bisher einen Add-on-Taster hatten,
    bleiben unverändert beim Taster. Umschalten in der Weboberfläche (Schalter → Shelly Add-on) oder per
    `SensorAddon.SetConfig`.
  - **Temperatur-Automatik wie Gen1**: über/unter einer Schwelle das Relais einmal ein- oder ausschalten
    (`over_thr_C`/`over_act`, `under_thr_C`/`under_act`, 0,3 K Hysterese).
  - Aktionen `temperature.above`/`below` und `humidity.above`/`below` mit Schwelle, Platzhalter `${tC}`/`${rh}`.
  - MQTT: `status/temperature:100` usw. und `NotifyStatus`, sobald sich der Wert um die Meldeschwelle ändert
    (Standard 0,5 °C bzw. 2 %). Gen1-Kompat-`/status` mit `ext_temperature`/`ext_humidity`.
  - RPC: `Temperature.*`, `Humidity.*`, `SensorAddon.GetConfig/SetConfig/OneWireScan/AddPeripheral/RemovePeripheral`.
  - Anlass: Shelly 1 „Ventilator“ (Zimmer Luca) mit DS18B20 am Add-on.
- **Ersatz-IP spätestens nach 30 min echt per DHCP erneuern** (alle Geräte mit Ersatz-IP, ESP8266 und ESP32): Kam
  die Antwort auf die minütliche DHCP-Nachfrage nie an, blieb ein Gerät auf der alten Adresse hängen. So hielt das
  Display Bad (1.26.0) 52 h lang 192.168.3.248, obwohl der DHCP-Server die Adresse längst an den Ventilator-Shelly
  vergeben hatte, und beide waren nur abwechselnd erreichbar. `WiFi.GetStatus` meldet `fallback_retries`.

#### Pagurus Werkzeug 1.0.7

- Flasher und Werkzeug brechen nicht mehr ab, wenn die Windows-Konsole oder eine umgeleitete Ausgabe nur cp1252
  kann (UnicodeEncodeError beim „→“ in der Logzeile). Nicht darstellbare Zeichen werden ersetzt.

#### Pagurus OS 1.32.1

- **Heizungsdisplay (AZ-Touch): Badheizer im Hintergrund.** Auf der Seite HEIZUNG liest das Display den Heizlüfter
  jetzt alle 20 s mit (Soll und Verbrauch alle 60 s, nach einem Fehler erst nach 60 s wieder). Die Seite BAD zeigt
  beim Öffnen sofort aktuelle Werte und liest gleich danach frisch nach. `Display.GetStatus` meldet `bad.ok` damit
  auch auf der Seite HEIZUNG richtig (vorher fast immer `false`, weil nur auf der Seite BAD abgefragt wurde).

#### Pagurus Cloud 1.55.0

- **Add-on DHCP + DNS** (Standard aus, `DHCP=1` und `docker-compose.dhcp.yml`): Die Cloud verwaltet die Adressen im
  Gerätenetz selbst. Anlass: IP-Konflikte im IoT-Netz (IR-Sender/Ventilator auf .116, Display Bad/Ventilator auf
  .248) und Taster-Aktionen, die auf alte Adressen zeigten.
  - Eigener Container `pagurus-dhcp` mit eigener Adresse direkt im Gerätenetz (macvlan an einer zweiten
    Netzwerkkarte mit VLAN-Tag, ohne IP auf dem Rechner). Routing, MQTT und Weboberfläche bleiben unverändert.
  - Jedes Cloud-Gerät bekommt automatisch eine **feste Adresse** (seine aktuelle) und **DNS-Namen** aus Gerätename und
    Geräte-ID (`licht-treppe`, `licht-treppe.lan`, `pagurus-ir-cc50e341c04b`). Doppelt vergebene Adressen werden
    angezeigt.
  - **Prüfung auf fremde DHCP-Server** (z. B. Technitium): Test-Anfrage alle 5 min bzw. jede Minute, solange einer
    antwortet, dazu mitgelesene Antworten und Anfragen. Solange ein fremder Server aktiv ist, vergibt Pagurus nichts
    und meldet es (neue Push-Art „Netz“).
  - Umstieg ohne Adresswechsel: angefragte Adressen werden übernommen, wenn sie frei sind; neue Geräte bekommen eine
    freie Adresse aus dem Bereich (Ping + ARP vorher, Geräte mit Ersatz-IP erkennt die ARP-Prüfung).
  - **Übernahme aus Technitium** (API-Token): Bereich, Gateway, Lease-Dauer, Reservierungen, aktuelle Leases; DHCP-Bereich
    dort per Knopf ab- und wieder einschalten.
  - **Aktionen per Name**: Webhooks aller Pagurus-/Shelly-Geräte lesen, IP-URLs auf DNS-Namen umstellen, unbekannte
    Ziele einem Gerät zuordnen (vorher Sicherung).
  - Einstellungen → **Netz**: Betriebsart Aus / Nur mitlesen / Aktiv, Netz, Bereich, Lease-Dauer, Domain, DNS-Weiterleitung,
    Adressliste mit festen Adressen, „neu verbinden“, Protokoll. Native Installation: Dienst `pagurus-dhcp`.

#### Pagurus Cloud 1.55.1

- **Netz → Feste IPs an den Geräten:** liest per `WiFi.GetConfig` alle Pagurus- und Shelly-Gen2+-Geräte und zeigt, welche
  eine statische IP im WLAN haben (auch zweites WLAN `sta1`). **Auf DHCP umstellen** einzeln oder alle: vorher Sicherung
  des Geräts, dann wird die bisherige statische Adresse als feste Adresse in Pagurus eingetragen, erst danach
  `WiFi.SetConfig ipv4mode dhcp` – das Gerät bekommt dieselbe IP wieder. Nur bei aktivem Pagurus-DHCP; Adressen
  außerhalb des Netzes werden nicht umgestellt.
- README: Einrichtung an einer vorhandenen Netzwerkkarte im Gerätenetz (z. B. Matter-Karte).

#### Pagurus Cloud 1.55.2

- Netz → Adressen: Offline-Geräte ohne Lease zeigen ihre letzte IP nur als „zuletzt bekannt“ und lösen kein
  „doppelt vergeben!“ mehr aus. Automatische feste Adressen nur für Geräte, die online sind oder eine Lease haben –
  ein Gerät mit veralteter IP nimmt einem aktiven die Adresse nicht mehr weg.

#### Pagurus Werkzeug 1.0.8

- Shelly i3 (`SHIX3-1`): Flasher erkennt das Original und spielt `pagurus-i3` über mg2tasmota-`ShellyI3` auf,
  USB-Variante „Shelly i3 (3 Eingänge)“. Aus Tasmota über die Vorlage „Shelly i3“.

#### Pagurus Cloud 1.56.0

- Shelly i3 mit Pagurus OS (`PAGURUS-I3`) erscheint wie ein Plus i4: kein Schaltknopf, „Taster …“ mit drei Tasten.
- Beim Entfernen eines Geräts werden auch `status/input:1` und `status/input:2` beim Broker gelöscht.

#### Pagurus OS 1.33.0

- **Shelly i3** (`SHIX3-1`) wird unterstützt: neue Variante `pagurus-i3` mit drei Eingängen und ohne Relais – wie ein
  Shelly Plus i4 nur `input:0…2` (SW1 GPIO14, SW2 GPIO12, SW3 GPIO13). Je Eingang Taster oder Schalter, Name,
  Invertierung, Aktionen (Webhooks mit `cid` 0–2), MQTT-Status `status/input:0…2`. Weboberfläche mit Reiter
  „Eingänge“. Umstieg von der Original-Firmware über mg2tasmota-`ShellyI3`. Anlass: Shelly i3 unter 192.168.3.102.
- **MQTT: Tasterereignisse mit Gen2-Namen.** `NotifyEvent` meldet Taster jetzt wie Shelly Plus/Pro als
  `single_push`, `double_push`, `long_push`, `btn_down`, `btn_up` (vorher `button_push` usw.). Damit funktionieren
  Pagurus-Eingänge in der Cloud als Taster und als Klingel. Webhook-Namen (`input.button_push` …) bleiben gleich.

#### Pagurus Werkzeug 1.0.9

- Shelly 3EM (`SHEM-3`): Flasher spielt `pagurus-3em` über mg2tasmota-`ShellyEM` (App-Name `shellyem3`) auf. Vorher
  werden `calib.dat`, Zählerstände und Einstellungen nach `backups/3em_<MAC>_<Zeit>.json` gesichert, danach
  automatisch eingespielt. USB-Variante „Shelly 3EM (drei Phasen)“, Tasmota-Vorlage „Shelly 3EM“.

#### Pagurus Cloud 1.57.0

- Energiezähler (Pagurus-3EM und Shelly Pro 3EM, `em:0`/`emdata:0`): Karte zeigt Gesamtleistung, Strom, Spannung,
  Phasen L1–L3 und Einspeisung; Energieauswertung aus `total_act`. Beim Pagurus-3EM bleibt der Schaltknopf für das Relais.

#### Pagurus OS 1.34.0

- **Shelly 3EM** (`SHEM-3`) wird unterstützt: neue Variante `pagurus-3em` mit eigenem ADE7880-Treiber (I2C 0x38, IRQ0
  jede Sekunde, Rückfall auf Abfrage). API wie Shelly Pro 3EM: `em:0` (Leistung, Scheinleistung, Spannung, Strom,
  cos φ, Frequenz je Phase, Summen) und `emdata:0` (Bezug/Einspeisung je Phase in Wh), dazu `switch:0` für das Relais.
  Gen1 `/status` mit `emeters[]`, `/emeter/0…2`. MQTT `status/em:0`, `status/emdata:0`, alle 15 s.
- Kalibrierung aus der Original-Firmware: beim ersten Start wird `calib.dat` im alten Dateisystem gesucht und
  übernommen; `Pagurus.EmCalib` liest/setzt sie, `Pagurus.EmTotals` übernimmt Zählerstände. Weboberfläche mit Karte
  „Energiezähler“. Anlass: Shelly 3EM unter 192.168.3.105.

#### Pagurus OS 1.34.1

- **Umstieg von der Original-Firmware: WLAN und Kalibrierung werden jetzt wirklich aus deren Dateisystem gelesen.**
  `LittleFS.begin()` formatierte das alte Dateisystem bisher selbst (autoFormat), bevor Pagurus es lesen konnte –
  übernommen wurde das WLAN dann nur, wenn es zusätzlich im SDK-Speicher stand. Fehlte es dort (vermutlich heute beim Shelly i3),
  blieb das Gerät im Zugangspunkt. Jetzt wird zuerst `conf9.json` (beide Bereiche) und beim 3EM `calib.dat` gesucht,
  erst danach formatiert.

#### Pagurus Werkzeug 1.0.10

- Flasher: Eine früher geladene Firmware in `bin/` wird nicht mehr ungeprüft wiederverwendet. Ohne Repo-Stand (Werkzeug-Zip,
  EXE) wird sie gegen die aktuelle `update.json` geprüft und bei Abweichung neu geladen. Vorher konnte nach einem
  Release noch die alte Version aufgespielt werden (passiert beim 3EM: 1.34.0 statt 1.34.1).

#### Pagurus Cloud 1.57.1

- Matter: Deckenventilatoren am Pagurus-IR-Sender (`fan:<n>`) kommen jetzt in die Matter-Bridge, als zwei Geräte:
  Licht (z. B. „Licht Schlafzimmer“, Typ Licht) und Ventilator an/aus („Ventilator Schlafzimmer“, Typ Steckdose).
  Hat die Fernbedienung nur Umschalt-Tasten, schaltet jeder Befehl um; angezeigt wird der zuletzt verlangte Zustand.
  Anlass: Alexa schaltete den IR-Sender Schlafzimmer bisher über dessen eigene Hue-Emulation, die nach dem
  Neu-Flashen aus war; neue Echos (Alexa+) finden Hue-Geräte ohnehin nicht mehr.

#### Pagurus Cloud 1.58.0

- **Gesichtsregel holt nichts mehr nach.** Ein Öffnen per Regel (z. B. „Daniel erkannt“ → Haustür öffnen) gilt nur
  noch kurz: Kommt das Nuki-Schloss nicht innerhalb von 15 s dran (schläft, WLAN weg), wird der Befehl verworfen.
  Bisher merkte die Cloud ihn bis zu 5 min und sendete ihn beim Aufwachen nach, und der Broker stellte den gemerkten
  QoS-2-Befehl sogar ohne Zeitgrenze selbst zu. Anlass: Am 10.12. ging die Haustür auf, als Daniel schon drin war.
- Nuki-Befehle bekommen eine MQTT-Ablaufzeit (Message Expiry): Regeln/Zeitpläne 15 s (in der Regel unter
  „Schlossbefehl gilt“ einstellbar, 3–300 s), von Hand (App, Wandtafel, Sprachassistent) wie bisher 5 min.
  Dafür verbindet sich die Cloud jetzt mit **MQTT 5** zum Broker (Mosquitto 2 verwirft abgelaufene Befehle auch für
  das Schloss, das selbst MQTT 3.1.1 spricht). Fremder Broker ohne MQTT 5: `MQTT_V5=0`.
- Wird die Tür geöffnet, während ein Öffnen-Befehl noch auf das Schloss wartet, wird er verworfen.
- Regeln mit Sperre: Ein Gesicht (allgemein: das Ereignis), das während der Sperre zu sehen ist, ist für diese
  Sichtung verworfen. Eine Klingel nach Ablauf der Sperre öffnet dafür nicht mehr; erst eine neue Erkennung (Gesicht
  war eine Weile weg). Auch ein Klingeln während der Sperre zählt danach nicht mit.

#### Pagurus Cloud 1.59.0

- **Rauchmelder (Shelly Plus Smoke) mit Original-Firmware** per MQTT: eigene Karte mit Rauch/kein Rauch, Batterie
  (%, V), letztem Probealarm und Rhythmus („schläft · meldet sich alle 24 h · zuletzt vor …“). Bei Rauch roter Hinweis
  oben auf der Geräteseite und Knopf **Stummschalten** (`Smoke.Mute`, nur während des Alarms möglich).
- Schlafen ist kein Ausfall: Das Abmelden nach dem Aufwachen gilt nicht als offline, der Watchdog fragt den Melder
  nicht ab. „Meldet sich nicht mehr“ kommt erst, wenn er seinen Rhythmus (`sys.wakeup_period`, Standard 24 h) um mehr
  als `SMOKE_GRACE` (3 h) verpasst.
- Push: neue Art **Rauchalarm** (höchste Priorität, wird bei bestehender Auswahl einmalig eingeschaltet) und
  „Rauchmelder-Probealarm“ (standardmäßig nur Meldung). Batterie unter 20 % meldet einmal „Batterie schwach“.
- Regeln: neuer Auslöser **Rauchalarm** (bestimmter oder jeder Melder; Rauch erkannt, Alarm vorbei, Probealarm),
  Ereignisse am Gerät `smoke`, `smoke_off`, `smoke_test`, `muted`, `battery_low`. Link „Regel bei Rauch …“ in der Karte.
- „Verbinden“ unter *Shelly Gen2+ anbinden* sichert vorher die bisherige Konfiguration des Geräts per HTTP
  (Config, Webhooks, Zeitpläne, KVS, Status → *Einstellungen → Sicherungen*) und führt Rauchmelder sofort als solche
  (kein Offline-Alarm beim ersten Schlafen). Rauchmelder werden einmal am Tag beim Aufwachen gesichert, die nächtliche
  Sicherung lässt sie aus (sie schlafen).
- Matter-Bridge 1.1.0: Rauchmelder als „Smoke CO Alarm“ (Rauchzustand, stumm, Probealarm, Batterie als Stromquelle).
- Schnittstelle: `POST /api/devices/{id}/smoke/mute`. Anlass: Rauchmelder „Smoke Flur“ (Eingang).

#### Pagurus Cloud 1.60.0

- **Benachrichtigungen** (Einstellungen → Benachrichtigungen, neues Modul `notify.py`): beliebig viele Empfänger
  über **Telegram** (ein Bot, je Empfänger ein Chat; „Chats suchen“ findet die Chat-ID), **ntfy** (je Empfänger
  eigenes Thema/Token), **E-Mail** (SMTP mit STARTTLS/SSL, Bild als Anhang) und die **Pagurus-App**. Je Empfänger
  eigene Meldungsarten, Bilder an/aus und **Ruhezeit** mit Wochentagen; in der Ruhezeit nur erlaubte Arten
  (Standard Rauch, Wasser, Alarm-Regeln). Test je Empfänger, Liste „Zuletzt gesendet“ mit Fehlern, Hauptschalter.
  Die bisherige Push-Einstellung wird beim ersten Start als Empfänger übernommen.
- Regel-Aktion **Benachrichtigen**: Empfänger wählbar, Kamerabild anhängen, Priorität normal/hoch/Alarm.
- Neue feste Meldungen: **Tür/Fenster lange offen** (je Kontakt nach N min, Wiederholung, „wieder zu“),
  **Wasseralarm** (Shelly Flood Gen2+, BTHome-Feuchte), **neuer fremder DHCP-Server** auch beim Mitlesen.
- Meldungen haben jetzt `app` (soll die App klingeln) und `img` (Bild unter `/api/alerts/<id>/img`); Klingel,
  Kamera und Erkennung speichern ihr Bild dort, die Meldungsliste zeigt „📷 Bild“. Portal reicht `app` und `img` durch
  (portal/ neu hochladen, sonst klingelt die App unterwegs wie bisher).

#### Pagurus Cloud 1.61.0

- **Neuer Reiter „Verlauf“:** Messwerte und Zustände werden langfristig gespeichert und als Kurven gezeigt –
  Leistung, beim Energiezähler (3EM/Pro 3EM) Leistung, Spannung und Strom je Phase L1–L3, Temperatur, Feuchte und
  Helligkeit aller Fühler (H&T, BLU, Add-on, Wall Display, FRITZ!DECT), Klimageräte und Thermostate (Raum-, Soll-,
  Ausblastemperatur), Rollo-Position, Batterie, Victron. Zustände als Zeitleiste: an/aus, Kontakt offen/zu,
  Bewegung, Wasser, Rauch, Nuki-Schloss und -Tür, Eingänge im Schaltermodus, online/offline.
- Zeitraum Tag/Woche/Monat/Jahr mit Blättern und Zoom, mehrere Werte und Geräte in einer Ansicht (je Einheit eine
  Grafik), Min/Max/Mittel mit Zeitpunkt, Energie und Kosten bei Leistung, Einschaltdauer bei Schaltern,
  **CSV-Export**. „Verlauf“-Link auf jeder Gerätekarte und bei Klimageräten.
- Speicherung in eigener Datei `data/history.db`: jede Minute abgetastet (zeitgewichtetes Mittel), 5-Minuten-Werte
  30 Tage, danach Stundenwerte unbegrenzt (beides einstellbar), Zustände nur als Wechsel. Der bisherige
  Leistungsverlauf (31 Tage) und das Klima-Protokoll werden beim ersten Start übernommen.
- Abschaltbar: Aufzeichnung und einzelne Bereiche unter *Verlauf → Aufzeichnung*, das ganze Modul mit `HISTORY=0`.
- Demo-Modus: eine Woche Temperatur, Feuchte, Rollo-Positionen und Schaltzustände.

#### Pagurus Cloud 1.62.0

- **Sprachsteuerung (Add-on, Standard aus):** Sprachbefehle ohne Alexa und ohne Internet. Neuer Dienst
  `pagurus-voice` (cloud/voice) mit Spracherkennung faster-whisper und Sprachausgabe Piper, die Befehle versteht die
  Cloud selbst (voice.py). Einschalten mit `VOICE=1` und `COMPOSE_PROFILES=voice` in der `.env`, ohne Docker legt
  `install.sh` `venv-voice` und den Dienst `pagurus-voice` an.
- Versteht Licht/Schalter, Dimmen, Rollos (auch Position, Raum, alle, stopp), Klima (Temperatur, Modus, Lüfter),
  Deckenventilatoren am IR-Sender, Szenen und Fragen nach Temperatur, Feuchte, Strom, Zustand, Uhrzeit und Datum.
  Namen unscharf (Hörfehler, zusammengesetzte Wörter), Rückfragen („Welcher Rollladen?“ → „Terrasse“), Raum des
  Mikrofons als Vorgabe. Türen, Schlösser und Taster nur nach Freigabe, Schlossbefehle gelten dann 30 s.
- *Einstellungen → Sprache:* Modell (tiny bis large-v3-turbo) und Stimme wählbar, Sprechtempo, Rechenkerne, Antworten
  vorlesen; je Gerät, Raum und Szene Freigabe und eigene Sprachnamen (auch als Hinweis für Whisper); Ausprobieren
  per Text, WAV-Datei oder Browser-Mikrofon (https/localhost); letzte Befehle.
- Schnittstelle: `POST /api/voice/text`, `POST /api/voice/audio`, `GET /api/voice/tts`. Grundlage für die
  Sprach-Satelliten (eigene Firmware folgt).
- Gemessen (Xeon 2,3 GHz, 4 Kerne): Modell `small` ~1,5 s je Befehl, ~800 MB RAM; Image ~850 MB.

#### Pagurus Cloud 1.63.0

- **Anwesenheit: wer ist zuhause?** Neuer Reiter *Automatik → Anwesenheit* (Modul `anwesenheit.py`, abschaltbar mit
  `ANWESENHEIT=0`). Personen mit ihren Geräten; erkannt wird über
  - **WLAN per Omada-Controller** (Open API, Client-Modus – verbundene Clients, MAC aus der Liste wählbar),
  - **WLAN per Ping/TCP** (feste IP oder IP aus dem DHCP-Add-on; ICMP über Ping-Socket bzw. roh, iPhone-Port 62078),
  - **Bluetooth** über Shelly Gen2+/Gen3/Gen4 (Script `pagurus-anwesenheit`): Anhänger mit fester Adresse oder
    iBeacon, mit Suche „In der Nähe suchen“ und Mindest-Signal,
  - **Gesicht** (Erkennung an der Kamera = kommt nach Hause),
  - **URL je Person** (`/hook/anwesenheit/<schlüssel>/home|away`, auch OwnTracks-HTTP) und **von Hand**.
- Gäste: Personen als *Gast* oder **Gäste-Modus** (an, 24 h, 3 Tage, 1 Woche).
- Regeln: neuer Auslöser **Anwesenheit** (Person kommt/geht, jemand kommt nach Hause, alle weg, alle Bewohner
  zuhause, Gäste kommen/weg) und bei jeder Regel und jedem Zeitplan **Nur wenn …** (Anwesenheit). Für Gesichtsregeln
  an der Haustür: „Person weg oder gerade gekommen“ – öffnet beim Heimkommen, nicht beim Rausgehen.
- Verlauf der Wechsel, MQTT `pagurus-cloud/anwesenheit/…` (retain), Meldungsart *Anwesenheit* (je Empfänger unter
  Benachrichtigungen, Standard aus; die App klingelt dafür nicht von selbst).

#### Pagurus Cloud 1.64.0

- **Rollos fahren versetzt.** Zeitpläne, Regeln, Szenen und Beschattung fahren mehrere Rollos nacheinander: das erste
  sofort, dann je eins im Abstand von 60 s (Rubrik Rollos → *Versetzt fahren*, 0 = alle gleichzeitig). „Auch von
  Hand“ (Standard an) gilt für *Alle auf/zu*, Räume und Szenen; ein einzelnes Rollo von Hand fährt immer sofort und
  nimmt seine wartende Fahrt aus der Reihe. Wartende Rollos zeigen „⏳ folgt ca. …“.
- **Zeitpläne von den Shellys übernehmen** (*Automatik → Zeitpläne → Von Geräten übernehmen*). Pläne, die direkt auf
  einem Shelly liegen, brauchen dessen Uhr – die kommt aus dem Internet und fehlt nach einem Stromausfall ohne
  Internet. Die Cloud rechnet Zeit und Sonnenauf-/untergang selbst. Übernommen werden Uhrzeit, Sonnenauf-/untergang
  ± Versatz und Wochentage mit öffnen/schließen/Position, Schalten und Helligkeit; vorher Sicherung
  (`data/zeitplaene-geraete/`), danach werden sie auf dem Gerät gelöscht. Anlass: Rollos sollen auch ohne Internet
  nach Zeitplan fahren.
- **Zeitserver im Gerätenetz** (Add-on DHCP/DNS, Dienst 1.1.0): NTP auf Port 123 mit der Uhr des Rechners, per
  DHCP-Option 42 mitgegeben. *Einstellungen → Geräte → Uhrzeit der Geräte* zeigt Zeitserver und Uhrzeit je Gerät
  und stellt Shellys und Pagurus-Geräte auf den eigenen Zeitserver.
- Geräte-Sicherung (Einstellungen → Geräte) enthält bei Shellys jetzt auch die Zeitpläne des Geräts.
- Demo: einige Demo-Geräte haben eigene Zeitpläne zum Ausprobieren.

#### Pagurus Cloud 1.65.0

- **Add-on Zigbee** (Standard aus, `ZIGBEE=1`): Zigbee2MQTT 2.14.4 als eigener Container `pagurus-zigbee`
  (`docker-compose.zigbee.yml`) am Broker der Cloud, startet ohne Einrichtungs-Assistenten. Koordinator per Netz
  (SLZB-06…, `ZIGBEE_PORT=tcp://IP:6638`, `ZIGBEE_ADAPTER`) oder USB-Stick (`docker-compose.zigbee-usb.yml`,
  `ZIGBEE_USB`); README „Zigbee“ beschreibt auch das Durchreichen des Sticks in einen Proxmox-LXC.
- Jedes Zigbee-Gerät wird ein Cloud-Gerät `zb-<IEEE>`, die Art kommt aus den Fähigkeiten in Zigbee2MQTT: Rollos
  (auf/zu/stopp/Position, Rubrik Rollos, Beschattung), Lampen (Helligkeit, Weißton, Farbe, sanftes Dimmen),
  Steckdosen/Relais (mehrere Kanäle, Leistung und Energie), Heizkörperthermostate (Soll/Ist, an/aus, Komfort/Absenk/
  Boost), Fühler, Kontakte, Bewegungs-, Wasser- und Rauchmelder, Funktaster. Schalten läuft wie bei Shellys –
  Zeitpläne, Regeln, Szenen, Wandtafel und Matter-Bridge (Alexa, Google, Apple) gehen ohne Sonderweg.
- Regel-Ereignisse: Taster-Aktionen wie in Zigbee2MQTT (`single`, `double`, `hold`, `on`, `off` …, Vorschläge in der
  Liste), `open`/`closed`, `motion`/`no_motion`, `leak`/`dry`, `smoke`/`smoke_off`.
- Zigbee-Rauchmelder laufen wie die Shelly-Rauchmelder: Push „Rauchalarm“, roter Hinweis oben, Regel-Auslöser
  **Rauchalarm**, Matter „Smoke CO Alarm“. Gas- und CO-Melder melden sich ebenfalls als „Rauchalarm“, Wassermelder
  als „Wasseralarm“, Kontakte stehen bei „Tür/Fenster lange offen“ zur Wahl, Messwerte und Zustände landen im
  Verlauf. Schwache Batterie, neu angelernte Geräte und ein ausgefallenes Zigbee2MQTT melden sich wie gewohnt.
- **Einstellungen → Zigbee:** Zustand (Koordinator, Kanal), Anlernen (4 min, auch gezielt neben einem Router),
  Geräteliste mit Empfang und Batterie, Entfernen aus dem Zigbee-Netz, Wieder-Einbinden, Neustart, Link auf die
  Oberfläche von Zigbee2MQTT (Port 8091, Kennwort = `CLOUD_PASSWORD`).
- Updater lädt bei eingebundenem Zigbee-Add-on die in der Compose-Datei festgelegte Zigbee2MQTT-Version mit.

#### Pagurus Cloud 1.66.0

- **Sprach-Satelliten** für das Add-on Sprache: Mikrofon und Lautsprecher im Raum (Pagurus OS auf ESP32-S3,
  Firmware folgt als Variante `pagurus-sat-s3`). Der Satellit schickt sein Mikrofon per UDP an den Sprachdienst
  (Port 10700), der hört auf das **Aktivierungswort** (openWakeWord-Modelle: Hey Jarvis, Hey Mycroft, Hey Rhasspy,
  Alexa; eigene als `.onnx` in `data/voice/wakeword`), erkennt das Satzende an der Sprechpause (Silero-VAD), die
  Cloud führt den Befehl mit dem **Raum des Satelliten** aus und die Antwort kommt als Sprache zurück. Rückfragen
  („Welcher Rollladen?“) gehen ohne neues Aktivierungswort. Etwa 2 % eines Kerns je Satellit, Befehl bis Antwort
  rund 1,7 s mit `small`.
- Je Satellit: Raum, Lautstärke, Betriebsart *Aktivierungswort* oder *nur Taste*, Test, letzter Befehl
  (*Einstellungen → Sprache → Satelliten*). Aktivierungswort, Empfindlichkeit und Satzende unter *Sprachsteuerung*.
- **Durchsagen** auf alle Satelliten, einzelne oder die eines Raums (Oberfläche, `POST /api/voice/say`).
- Antwort auf eine Rückfrage, deren Gerät nicht erreichbar ist, meldet jetzt das Gerät statt erneut zu fragen.

#### Pagurus Cloud 1.66.1

- **Türspion/Wandtafel: HTTP 500 nach Aufschließen/Öffnen behoben.** Seit 1.58.0 merkt sich die Cloud einen offenen
  Nuki-Befehl anders (mit Gültigkeitsdauer); die Anzeige des wartenden Befehls las noch das alte Format und brach ab.
  Dadurch lieferten `/wd/<tafel>/door` und die Tafel-Kacheln Fehler 500, bis das Schloss den Befehl bestätigt hatte.

#### Pagurus OS 1.34.2

- **Geräte zeigen jetzt „RiffOS“ statt „Pagurus OS“:** Kopfzeile, Fenstertitel und Versionszeile der
  Weboberfläche, Rollladen-Hinweis, Loader-Seite (1-MB-Geräte und Tasmota-Umstieg), ESP32-Oberflächen
  („RiffOS Klima“, „RiffOS IR“, „RiffOS Türspion“ …), Bildschirme von Heizungsanzeige, Gästeanzeige und Türspion,
  Startmeldung im seriellen Log. Technische Namen bleiben unverändert, damit Updates, Cloud und Flash-Tool weiter
  funktionieren: Geräte-ID und Zugangspunkt `pagurus-…`, Varianten und Update-Adressen, `fw_id` `pagurus-os/<ver>`,
  Modell/`app`, RPC `Pagurus.*`, MQTT-Präfix, User-Agent, Name der Alexa-Bridge. Die Loader-Seite trägt
  „Pagurus Loader“ weiter als unsichtbare Kennung, ältere Flash-Tools erkennen sie also; `tools/pagurus_flash.py`
  kennt zusätzlich „RiffOS Loader“.
- **Neue Variante Sprach-Satellit `pagurus-sat-s3`:** ESP32-S3 (SuperMini, DevKitC-1, XIAO) mit I2S-Mikrofon INMP441,
  I2S-Verstärker MAX98357A, Taster und WS2812-LED für das Add-on Sprache der Cloud (ab 1.66.0). Mikrofon per UDP zum
  Sprachdienst (Aktivierungswort dort), Antwort und Durchsagen über den Lautsprecher, Töne und LED für hört zu /
  denkt nach / spricht / Fehler. Taste kurz = zuhören bzw. abbrechen, 2 s = Mikrofon aus. Pins, Lautstärke,
  Mikrofon-Verstärkung, Betriebsart und Sprachdienst in der Weboberfläche. Teileliste und Anschlüsse:
  `esp32/README.md`. Pagurus Werkzeug kennt die Variante.
- Sprechstelle Haustür: Weboberfläche las ihre Einstellungen unter falschem Namen (`intercom` statt `intercom:0`).
- **Updates für Geräte aus der Hermit-Zeit:** Wer vor 1.22 mit `update/hermit-<variante>.json` eingerichtet wurde
  (z. B. Shelly Duo), heißt seit der Umbenennung `pagurus-<variante>` und fand in dieser Datei keinen passenden
  Eintrag mehr („Keine Datei für pagurus-duo“). Die Firmware stellt die Update-Adresse beim Start jetzt auf
  `update/pagurus-<variante>.json` um. Für ältere Stände enthält `update/hermit-*.json` ab sofort zusätzlich den
  Eintrag `pagurus-<variante>` (Release-Skript und aktuelle 1.34.1-Dateien) – die Geräte finden ihr Update damit
  auch ohne neue Firmware.

#### Pagurus Cloud 1.66.2

- **Firmware-Updates per HTTP über die Cloud.** „Aktualisieren“ in der Firmware-Liste lässt Pagurus-Geräte das Update
  jetzt von der Cloud laden statt per HTTPS von GitHub. HTTPS braucht auf dem ESP8266 rund 27 KB freien Speicher;
  Geräte mit wenig RAM (Dimmer 2, RF Bridge, D1 mini, Shelly 1 …) lasen die update.json nur halb
  („update.json ungültig (IncompleteInput …)“), installierten mit veralteter Prüfsumme oder starteten beim Laden per
  Watchdog neu. Ablauf wie der lokale Spiegel im Werkzeug: Update-Adresse kurz auf `http://<cloud>/fw/update.json`,
  prüfen, installieren, auf die neue Version warten, Adresse zurück. Die Cloud lädt Dateien von GitHub und liefert
  nur solche aus, deren SHA-256 zur update.json passt (Zwischenspeicher `data/fw/`); das Gerät prüft selbst noch einmal.
- Fortschritt und Fehler je Gerät in der Firmware-Liste, Fehler zusätzlich unter Meldungen (ohne Push).
- Adresse der Cloud für die Geräte: `http://<PUBLIC_BROKER>:<WEB_PORT>` (neu: `WEB_PORT` wird in den Container
  durchgereicht), sonst `FW_MIRROR_URL` bzw. Einstellung `fw_mirror`; `off` = wie bisher direkt von GitHub.

#### Pagurus Cloud 1.66.3

- **Offline-Klimaanlagen ohne alte Messwerte.** Seit 1.51.1 zeigen Offline-Geräte keinen alten Schaltzustand und keine
  alte Leistung mehr; bei Klimaanlagen blieben aber Raum-, Ausblas- und Außentemperatur, der Fühler am Dongle
  (DHT22, Temperatur/Feuchte) und die Lüfterzeile stehen, z. B. „Raum 26,0 °C · Fühler 21,3 °C / 41 % · Lüfter 1“
  Stunden nach dem Abbruch. Diese Werte sind offline jetzt unbekannt (Geräte, Klima-Reiter, Wandtafel, Portal, Apps);
  die Gerätekarte zeigt nur noch „offline“. Leistung und kWh eines gekoppelten Energiemessers bleiben, solange der
  Messer selbst online ist – das ist der echte Verbrauch der Anlage.

#### Pagurus Werkzeug 1.0.11

- USB flashen: Variante **Shelly H&T Gen1 (Batterie)** (`pagurus-ht`); bei ihr ist „Flash vorher komplett löschen“
  aus, damit das WLAN aus der Original-Firmware übernommen wird.
- Flasher: Ein Shelly H&T (`SHHT-1`) im Netz wird mit Hinweis auf den USB-Weg abgelehnt statt als „kein unterstütztes
  Gerät“.

#### Pagurus Cloud 1.67.0

- **Shelly H&T mit Pagurus OS** (`pagurus-ht-…`) erscheint als Batteriefühler: Temperatur, Feuchte, Batterie in % und
  Volt, „meldet spätestens alle … min“, in der Wachphase „wach (Taste gedrückt)“. Schlafen ist kein Ausfall; offline
  erst nach dreimal Weckabstand ohne Meldung (mindestens 3 h). Befehle an den schlafenden Fühler enden mit
  „schläft – Taste am Gerät kurz drücken …“.
- War der H&T vorher mit Original-Firmware per MQTT eingebunden (`shellyht-<MAC>`), übernimmt die Cloud Name, Raum,
  Verlauf und Regeln auf die neue ID. Das gilt jetzt auch, wenn ein Gerät über „Einbinden“ (Adopt) kommt: bisher legte
  Adopt die neue ID an, bevor die Übernahme von `hermit-…` greifen konnte.

#### Pagurus OS 1.35.0

- **Shelly H&T Gen1** (`SHHT-1`) wird unterstützt: neue Variante `pagurus-ht`. Der Fühler hängt am STM32-Koprozessor,
  der auch Batterie, Taste, Weck-Timer und den Strom des ESP verwaltet; Pagurus spricht dessen SPI-Protokoll
  (GPIO12–15, nach [oxynatOr/esphome-shelly_ht_gen1](https://github.com/oxynatOr/esphome-shelly_ht_gen1), MIT) und
  fasst BOOT0/NRST (GPIO4/5) nie an. Komponenten wie der Shelly Plus H&T: `temperature:0`, `humidity:0`,
  `devicepower:0` (Batterie V/%), dazu `ht` (Weckgrund, Wachphase, STM-Status).
- Meldung: Werte lesen, WLAN mit gemerktem Access Point/Kanal (kein Suchlauf), MQTT senden, abschalten – spätestens
  nach 25 s. Standard: stündlich und bei 1 °C / 5 % Änderung (einstellbar, `HT.SetConfig`).
- Wachphase nach Tastendruck, Batteriewechsel, erstem Start oder ohne WLAN: gut 8 Minuten Weboberfläche, RPC, MQTT
  und Updates, jede Bedienung verlängert; „Jetzt schlafen“ bzw. `HT.Sleep`, `HT.Stay`, Diagnose `HT.Stm`.
- Weboberfläche: Reiter **Fühler** mit Weckabstand, Schwellen, Korrekturwerten, Wachzeit; Status mit Temperatur,
  Feuchte, Batterie und Weckgrund. Gen1-`/status` mit `tmp`, `hum`, `bat`, `act_reasons`.
- Flashen nur per USB-Seriell, ohne Löschen (WLAN wird aus der Original-Firmware übernommen); Anleitung in
  [docs/SHELLY-HT.md](docs/SHELLY-HT.md). Noch nicht am Gerät getestet.

#### Pagurus Cloud 1.69.0

- **Räume sortieren:** Die Reihenfolge der Räume lässt sich festlegen (Geräte → „⇅ Räume sortieren“, am Griff ☰
  ziehen oder ▲▼). Sie gilt unter Geräte und Rollos, in `/api/rooms` und `/api/devices` und in der Pagurus App.
  Neue Räume kommen alphabetisch dahinter, „Ohne Raum“ bleibt am Ende.
- **Favoriten:** Die wichtigsten Geräte und Szenen stehen als eigener Block „★ Favoriten“ oben unter Geräte
  (Geräte → „☆ Favoriten wählen“, Reihenfolge per Ziehen). Die App zeigt sie auf ihrer Startseite.
- Gespeichert für den ganzen Haushalt unter `GET/POST /api/layout` (`{"rooms": […], "favs": ["dev:<id>", "scene:<id>"]}`,
  Ändern ab Rolle Benutzer) – Weboberfläche, App zu Hause und App über das Portal sehen dasselbe.

#### Pagurus Cloud 1.70.0

- **Funkfühler und Wetterstationen (433 MHz)** – auch die der Nachbarn. Neuer Reiter Einstellungen → **Funk**:
  RF Bridges mit Direktempfang (an/aus, Flanken/s, Telegramme, Filter, Mitschnitt), weitere Quellen per MQTT
  (rtl_433 mit SDR-Stick, OpenMQTTGateway), Liste **Empfangen** mit Modell, Kanal, ID, Werten und Meldeabstand.
  Dekodiert wird mit rtl_433 (im Docker-Image, `RTL433=0` = ohne).
- **Übernehmen** macht aus einem Sender ein Gerät `rtl-…`: Temperatur, Feuchte, Wind, Böen, Windrichtung, Regen heute,
  Luftdruck, UV, Helligkeit, Bodenfeuchte, Batterie schwach (Meldung). Offline nach 20 min ohne Meldung
  (einstellbar). **Zuordnen** übernimmt einen neuen Sender (neue ID nach Batteriewechsel) in ein vorhandenes Gerät.
  Nicht erkannte Telegramme und Mitschnitte (Download) zum Abstimmen.
- Neuer Regel-Auslöser **Messwert**: beliebiger Fühler (auch Shelly H&T, Add-on-Fühler, Zigbee) über/unter einer
  Schwelle, optional „für N min“ und mit Rückschaltabstand, z. B. „Böen über 50 km/h → Rollos hoch“.
- Verlauf zeichnet Wind, Böen, Regen, Luftdruck, UV und Bodenfeuchte auf; Werte von Funkfühlern gelten nur bis
  „offline“, nicht 6 h. Fühlerliste (Beschattung, Raumregelung) mit deutschen Namen statt `temperature:0`.

#### Pagurus OS 1.37.0

- **RF Bridge: Direktempfang für Wetterstationen und Funkthermometer.** Deren Telegramme (Manchester/PWM, 40–200 Bit)
  liefert der EFM8 auch mit Portisch nur in Bruchstücken. Nach einem kleinen Umbau (Ausgang des Empfängers über
  330 Ω an GPIO4, Anleitung als PDF) misst Pagurus OS die Pulse selbst per Interrupt, fasst Störspitzen zusammen,
  schneidet das Telegramm aus (Pulslängen-Klassen je Pegel, Mindestlänge, Pause als Ende), verwirft Rauschen und
  begrenzt die Rate (2/s). Erkannte Telegramme gehen an `<prefix>/rf/pulses`, die Pagurus Cloud dekodiert sie mit
  rtl_433. Am PC geprüft mit Nexus, TFA 30.3208 (F007TH) und LaCrosse TX141TH-Bv2, auch mit Zeitversatz und Zittern;
  60 s Rauschen ergeben keine bzw. vereinzelte Fehltelegramme. Der EFM8 empfängt und sendet weiter wie bisher.
- `RF.SetConfig` mit `direct: {enable, pin, min_us, min_pulses, gap_us}`, Status `direct` in `RF.GetStatus`
  (Flanken/s, Telegramme, Rauschen, verworfen), neu `RF.Capture` (Mitschnitt: s Sekunden alle Pulse an `rf/raw`).
  Weboberfläche: Haken „Direktempfang an GPIO4“ unter Funk. Standard aus – ohne Umbau ändert sich nichts.

#### Pagurus App 1.8.0

- Nur gewählte Meldungen klingeln, Bild in der Benachrichtigung, eigener Alarm-Kanal

#### Pagurus App 1.9.0

- Neue Reiter Favoriten (Startseite) und Räume statt Geräte; Einstellungen unter „Mehr“
- Kompakte Kacheln: Antippen schaltet, › oder langes Drücken öffnet die Details
- Räume auf-/zuklappen, Sprungleiste, Reihenfolge per Ziehen; Favoriten auswählen und ordnen, Stern in den Details
- Reihenfolge und Favoriten liegen in der Cloud (`/api/layout`, ab Cloud 1.69.0), sonst lokal
- Türöffner-Taster, Nuki-Bedienung, Hauszähler statt Summe, Meldungszähler
- Abfrage nur, solange die App sichtbar ist

### 11. Dezember 2026

#### Pagurus Cloud 1.71.0

- **Automatik je Rollo.** Jedes Rollo hat in der Rubrik Rollos eine eigene Steuerung (Zeile „Automatik“ unten in der
  Karte mit Ein/Aus-Schalter, ⚙ öffnet die Einstellungen). Jeder Baustein einzeln an/aus:
  - **Öffnen / Schließen:** Uhrzeit, Sonnenauf-/-untergang mit Versatz oder Helligkeit (Dämmerung, Lichtsensor im
    Zeitfenster, „mindestens N min“), frühestens/spätestens, eigene Zeit am Wochenende, Zufall ± min, Tage, Position.
  - **Beschattung:** Sonnenstand (Fassade, Höhe – abschaltbar), Temperatur außen/innen mit Ein-/Ausschwelle,
    Höchstwert-Vorhersage, Helligkeit, Einstrahlung, Bewölkung (neu), Zeitfenster, Tage, Position, Verzögerung,
    danach öffnen / vorige Position / stehen lassen.
  - **Sturmschutz:** Wind oder Böen vom Fühler (z. B. Funk-Wetterstation) oder aus dem Wetter, ab km/h → Position,
    frei erst nach N min unter (Schwelle − Abstand). Fährt sofort; Zeitpläne, Regeln und Szenen fahren das Rollo so lange nicht.
  - **Aussperrschutz:** Tür-/Fensterkontakte. Offen → keine Automatik (auch Zeitpläne, Regeln, Szenen,
    Beschattungsregeln, auf Wunsch „Alle zu“) fährt unter die Mindestposition; Tür geht auf → hochfahren; Tür zu →
    Verpasstes nachholen.
  - **Frostschutz** je Rollo: wie allgemein, eigene Schwelle (auch mit Fühler) oder aus. Verpasstes wird nachgeholt.
  - **Von Hand bewegt:** Automatik ruht bis zum nächsten Öffnen/Schließen, bis zum nächsten Schaltpunkt oder N min.
  - „Heute pausieren“, „Jetzt so fahren“, Protokoll der letzten Fahrten, Anzeige in der Karte (Zeiten heute,
    Sturmschutz, Tür offen, Automatik ruht, Beschattung, wartet wegen Frost/offline).
- **Vorlagen:** Tag/Nacht, Heiß (alte Shelly-Szene: 6–16 Uhr, > 25 °C, klar/leicht bewölkt → 30 %), Sturm (alte
  Szene: Windstärke 10 → zu), Hell (alte Szene „Hell Westen“: > 8.500 lx, 11–22 Uhr → 30 %).
- **Übernehmen statt doppeln:** Der Dialog zeigt Zeitpläne, Regeln „Messwert“ (Wind/Temperatur/Helligkeit) und
  Beschattungsregeln, die das Rollo fahren, und übernimmt sie für alle betroffenen Rollos; das Original wird
  ausgeschaltet (nicht gelöscht). **Auf andere Rollos übertragen** (Teile wählbar).
- Neue Meldungsart „Rollo-Automatik“ (Sturmschutz). Wetter liefert zusätzlich Wind (Mittel).
- API: `GET /api/rolloauto`, `GET/POST/DELETE /api/rolloauto/<dev>`, `POST …/on`, `…/pause`, `…/apply`, `…/copy`,
  `…/takeover`, `POST /api/rolloauto-all`.

#### Pagurus TV 1.3.0 / Licht & Rollos 1.3.0

- **Übersichtlicher, wie die Handy-App 1.9.0.** Startseite sind die **Favoriten** (dieselben wie in Weboberfläche und
  Handy-App, Cloud `/api/layout` ab 1.69.0) als Kacheln für Geräte und Szenen, darüber eine Zeile mit Strom,
  Lichtern, offenen Fenstern und Außentemperatur. Favoriten auswählen und sortieren direkt am Fernseher
  (Kachel *Favoriten bearbeiten*, ⚙ oder OK lang auf einer Kachel).
- **Räume in der Reihenfolge aus der Cloud**, je Raum Kacheln statt Zeilen; *Räume sortieren* speichert die
  Reihenfolge in der Cloud (gilt dann auch für Web und Handy). Ältere Cloud: nur auf dem Fernseher.
- **Detailfenster** je Gerät (OK lang, bei Rollos/Klima/Fühlern schon mit OK): An/Aus, Dimmen in Stufen, Kanäle
  einzeln, Rollo ▲ ■ ▼ und 25/50/75 %, alle Werte, Favorit an/aus.
- **Reiter Rollos mit der Automatik je Rollo** (Cloud 1.71.0): Zeiten, Beschattung, Sturm-/Aussperrschutz, nächster
  Schritt und Hinweise je Rollo; *Automatik an/aus*, *Heute pausieren*, *Jetzt so fahren*, *Automatik alle an/aus*.
  *Alle auf/zu* fährt über die Cloud (versetzt, mit Aussperrschutz). „Rollos nach Sonne“ nur noch bei älterer Cloud,
  alte TV-Sonne-Zeitpläne lassen sich löschen.
- **RiffOS** in Kopfzeile, Startbanner und Farben.
- **Selbst aktualisieren** über ⚙ (neueste APK aus dem GitHub-Release, der Fernseher fragt einmal nach); die App
  meldet neue Versionen oben rechts.
- Fernbedienung: Fokus beim Start auf der ersten Kachel, Zurück erst zu den Favoriten, Fokus bleibt beim Schalten,
  Verschieben und Schließen von Fenstern erhalten.

#### Pagurus TV 1.3.1 / Licht & Rollos 1.3.1

- **Updates von pagurus.dakonet.de:** Beide TV-Apps holen neue Versionen zuerst vom eigenen Update-Server
  (`/release/tv/tv.json` bzw. `schalten.json`, dort gespiegelt aus den GitHub-Releases) und prüfen die APK per SHA-256.
  Ist der Server nicht erreichbar, suchen sie wie bisher direkt bei GitHub.

#### Pagurus Cloud 1.71.1

- **Türspion-Ansicht (Tablet): „Öffnen“ und „Auf“ gingen ohne Tür-PIN nicht.** Ohne PIN an der Tafel blieb die
  Rückfrage leer (nur Titel und ✕, kein Bestätigen-Knopf). Jetzt erscheint „Abbrechen“ / „Öffnen“ bzw. „Aufschließen“.

#### Pagurus Cloud 1.71.2

- **Türspion-Ansicht (Tablet): Tür-PIN nur einmal nach dem Neustart.** Nach der ersten richtigen Eingabe merkt sich
  die Seite die PIN (nur im Arbeitsspeicher der App, `sessionStorage`). „Öffnen“/„Auf“ zeigen danach nur noch die
  Rückfrage. Nach Neustart von Tablet oder App bzw. bei geänderter PIN wird sie wieder abgefragt.

#### Türspion-App 1.1.1

- **Nach Stromausfall/Neustart blieb das Tablet auf „Webseite nicht verfügbar“ stehen.** Die App lädt beim Start
  oft, bevor das WLAN verbunden ist. Die Fehlerseite galt als „geladen“, der Neuversuch alle 10 s lief nie an.
  Jetzt zählt nur die echte Seite, die App lädt alle 10 s neu und zusätzlich sofort, sobald das WLAN da ist.

#### Pagurus App 1.9.1

- Neuer Standard-Update-Server; eine gespeicherte alte Adresse wird einmalig umgestellt
- Tägliche Update-Prüfung läuft auch ohne Passwort
- TV-Apps werden automatisch auf den Update-Server gespiegelt (alle 3 h)

### 12. Dezember 2026

#### Türspion-App 1.1.2

- **Noch nicht gebundenes Tablet blieb auf „Unbekannte Wandtafel“ (schwarze Schrift auf schwarz) stehen.** Eine
  HTTP-Fehlerantwort der Cloud (z. B. 404) galt als geladene Seite. Jetzt zeigt die App den roten Hinweis und lädt
  alle 10 s neu, sodass die Tür-Seite nach dem Binden in der Cloud von selbst erscheint.

#### Pagurus Cloud 1.71.3

- **Neue Pagurus-Geräte einbinden: Netz kommt automatisch.** Bisher war 192.168.3.0/24 mit Vorlage 192.168.3.240
  fest vorgegeben, in jedem anderen Netz (z. B. FRITZ!Box 192.168.178.0/24) fand die Suche nichts. Jetzt sucht die
  Cloud im eigenen Netz (/24 aus `PUBLIC_BROKER` bzw. der eingetragenen Broker-Adresse, sonst aus der eigenen
  Adresse). Feld „Netze“ leer = automatisch (das Feld zeigt an, welches Netz gilt). Vorlage ist jetzt standardmäßig leer.
- Bestehende Anlagen mit Geräten in 192.168.3.x behalten beim Update 192.168.3.0/24 und Vorlage .240, sofern dort
  nichts Eigenes eingetragen war. Was schon eingetragen ist, bleibt unverändert.
- DHCP-Add-on und WiZ-Suche nehmen bei leerem Netz ebenfalls dieses Netz.

#### Pagurus Cloud 1.72.0 / Türspion-App 1.2.0

- **Video-Gegensprechen zwischen den Sprechstellen (Tablets).** Auf der Türspion-Seite erscheint die Karte
  *Sprechstellen* mit allen anderen Tablets. Antippen ruft an: Das andere Tablet klingelt (Gong, Bildschirm hell)
  und zeigt *Annehmen* / *Ablehnen*. Danach Bild und Ton in beide Richtungen (Frontkamera, Echounterdrückung),
  *Stumm* und *Auflegen*. Nach 45 s ohne Antwort endet der Anruf, ein zweiter Anruf bekommt „Besetzt“.
- Bild und Ton gehen direkt von Tablet zu Tablet (WebRTC im Heimnetz), die Cloud vermittelt nur
  (`/wd/<tafel>/call`, neues Modul `intercom.py`). Zwischen den Netzen der Tablets muss UDP erlaubt sein.
- Türspion-App 1.2.0: lädt die Seite über einen Weiterleiter auf `127.0.0.1` (Kamera/Mikrofon gibt Android nur
  sicheren Seiten frei; die Cloud sieht weiter die IP des Tablets), erlaubt als Device Owner Kamera und Mikrofon
  von selbst und schaltet während des Gesprächs auf Lautsprecher mit der Gegensprech-Lautstärke.
  Ältere App-Versionen zeigen die Karte nicht.

#### Pagurus Cloud 1.73.0

- **Mehrere Klingelknöpfe, je Knopf eigene Stationen.** Unter Kameras → Klingel → Bearbeiten gibt es jetzt
  *Stationen*: Dort hakt man an, auf welchen Türspion-Tablets/Wandtafeln diese Klingel ankommt (z. B. Knopf 1 →
  Wohnung oben, Knopf 2 → Wohnung unten). Nichts angehakt = wie bisher alle Stationen mit einer der Kameras.
  Die vier Taster der Sprechstelle (ESP32 Audio Kit) richtet man je als eigene Klingel ein (Eingang 1–4).

#### Pagurus Cloud 1.73.1

- **Video-Sprechen mit Tablets ohne funktionierende Kamera.** Fällt die Kamera eines Tablets aus (Galaxy Note 10.1
  mit LineageOS 16: Kameradienst stürzt beim Öffnen ab), läuft das Gespräch mit Ton weiter, das Tablet sieht das
  Bild der Gegenseite trotzdem und sendet ab dann nur noch Ton. Die Gegenseite zeigt „Nur Ton – kein Bild von dort“.
  Zurücksetzen: Tür-Seite einmal mit `?kamera=1` laden.

#### Pagurus Cloud 1.74.0

- **Außenstelle: Tablet draußen zeigt Nachrichten nach dem Klingeln.** Neue Art einer Wandtafel (Einstellungen →
  Wandtafeln → Art „Außenstelle“). Das Tablet draußen (z. B. hinter Plexiglas, gleiche Türspion-App) zeigt groß
  Begrüßung und Uhr, nach jedem Klingeln „Es hat geklingelt – bitte einen Moment warten“ und die Nachricht, die man
  drinnen antippt. Begrüßung, Wartetext, Vorlagen (eine je Zeile) und Anzeigedauer sind einstellbar.
- Stationen drinnen haben dafür die Karte *An die Außenstelle* mit den Vorlagen („Wir kommen gleich!“,
  „Bitte das Paket vor die Tür legen.“ …), *Eigener Text* und *Ausblenden*; nach dem Klingeln ist sie hervorgehoben.

#### Außenstelle mit Raspberry Pi (aussen-pi/)

- Vorbereitet für später: Raspberry Pi mit hellem 10,1″-Display (hochkant, hinter Plexiglas) zeigt die
  Außenstellen-Seite der Cloud (ab 1.74.0) im Kiosk (cage + Chromium, Startseite wartet auf die Cloud), die
  Klingeltaster hängen an GPIO 17/27/22/23 und rufen die Klingel-Adressen der Cloud auf (`klingel.py`,
  Dienst `pagurus-klingel`). Einrichtung mit `install.sh`, Teileliste und Verkabelung in `aussen-pi/README.md`.

#### Pagurus Cloud 1.75.0 / Außenstelle Raspberry Pi: Ton

- **Der Pi der Außenstelle kann auch die Türsprechstelle sein** (`aussen-pi/sprech.py`, Dienst `pagurus-sprech`):
  USB-Soundkarte mit Lautsprecher und Mikrofon, gleiches Protokoll wie das ESP32 Audio Kit (UDP 7070,
  Wechselsprechen), die Tablets brauchen kein Update. Gong draußen beim Klingeln.
- Cloud: bei einer Außenstelle *ist auch Türsprechstelle* anhaken – dann sprechen die Stationen mit dem Pi
  (ein ESP32 Audio Kit als Kachel einer Tafel hat weiter Vorrang), „bereit/offline“ nach der Außenstellen-Seite.

#### Pagurus Cloud 1.76.0

- **Haussteuerung auf dem Türspion-Tablet.** Neue Einstellung bei einer Wandtafel (*Haussteuerung*): die
  Türspion-Ansicht bekommt unten eine Leiste mit **Räume**, **Licht**, **Rollos** und **Tür**.
  *Räume* zeigt jeden Raum mit Temperatur und Luftfeuchte (Fühler, sonst Klimagerät/Heizkörperregler), Lichtern an,
  Rollostand, laufender Klimaanlage und offenen Fenstern; Antippen öffnet die Raumseite mit allen Temperaturen,
  Klima (Soll ±, an/aus), Licht (*Alle aus*) und Rollos (*Alle ▲/▼*). *Licht* und *Rollos* zeigen alles nach Räumen,
  mit *Alle aus* bzw. *Alle ▲ ■ ▼*. Dimmer: halten → Helligkeit, Rollos mit Positionierung: % → Position.
- Gilt für alle Geräte mit Raum, ohne Kachelauswahl. Bedienbar sind Lampen (Dimmer bzw. Schalter mit Licht/Lampe/LED …
  im Namen), Rollos und Klimageräte – keine Steckdosen, Taster/Türöffner; das Schloss bleibt auf der Tür-Seite mit PIN.
- Klingel oder Anruf springen sofort zur Tür-Seite, beim Dimmen geht es zurück zu *Räume*; das Kamerabild läuft nur
  auf der Tür-Seite.
- Fix: „an Tafel binden“ in der Anfrage-Liste setzte die Art einer Tafel (Außenstelle) zurück.

#### Pagurus Cloud 1.76.1

- **Haussteuerung auf einer Seite.** Statt Räume/Licht/Rollos gibt es nur noch *Haus* und *Tür*: jeder Raum ist
  eine Karte mit Temperatur, Luftfeuchte, offenen Fenstern, allen Lampen (tippen = an/aus, halten = dimmen), Rollos
  (▲ ■ ▼) und Klima (Soll −/+, an/aus). Oben *Alle aus*, *Rollos ▲* und *Rollos ▼*. Der Raumname öffnet weiter die
  Raumseite mit allen Fühlern und der Rollo-Position.

#### Pagurus Cloud 1.77.0

- **Haussteuerung mit Seiten nach Art:** *Licht* (alle Lampen **und Schalter**), *Rollos*, *Heizung*,
  *Temperatur* und *Tür* – jede Seite zeigt alles ihrer Art auf einmal, nach Räumen (Karte mit Raumtemperatur).
  Lampen: tippen an/aus, halten dimmen, *Alle Lichter aus* (nur Lampen, keine Steckdosen). Rollos: ▲ ■ ▼ und %,
  oben *Alle ▲ ■ ▼*. Heizung: Klimageräte und FRITZ!DECT-Heizkörperregler mit Soll −/+ und an/aus (neue
  Tafel-Aktion `target` für Heizkörperregler). Temperatur: jeder Fühler groß mit Raum und Luftfeuchte.
- Schalter (Steckdosen) sind jetzt auch auf der Tafel bedienbar; Taster/Türöffner und Schlösser weiterhin nicht,
  gesperrte Geräte bleiben gesperrt.

#### Pagurus Cloud 1.78.0

- **Telegram-Nachrichten aufs Display, mit Gelesen-Bestätigung** (`tafelpost.py`). Tafel-Einstellung
  *Telegram-Nachrichten anzeigen*: was man dem Telegram-Bot der Cloud schreibt, erscheint groß auf dem Tablet
  (wird hell, gongt, Erinnerung alle 2 Minuten) mit dem Knopf *✔ Gelesen*. Der Absender bekommt sofort
  „📨 Angezeigt auf …“ (Reaktion 👀) und nach dem Antippen „✔ Gelesen – <Tafel>, <Uhrzeit>“ (Reaktion 👍).
  Gelesen an einer Tafel gilt für alle. Mehrere Nachrichten nacheinander („1 von 2“).
- Nur Chats, die unter Benachrichtigungen als Telegram-Empfänger eingetragen sind, dürfen schreiben; andere
  bekommen ihre Chat-ID zum Eintragen. Befehle: /hilfe, /offen (ungelesene), /weg (ungelesene zurückziehen).
- Empfang per getUpdates ohne Webhook, nur wenn ein Bot-Token gesetzt ist und eine Tafel Nachrichten anzeigt.
  Solange er läuft, zeigt „Chats suchen“ die zuletzt gesehenen Chats.

### 13. Dezember 2026

#### Pagurus Cloud 1.79.0

- **Matter: Farbe und Weißton für Lampen** (Bridge 1.2.0). Bisher kamen alle Lampen nur als Dimmer in Alexa,
  Google und Apple. Jetzt: Lampen mit Weißton (WiZ TW, Zigbee, Shelly Duo) als *Color Temperature Light*,
  Farblampen (WiZ RGB, Zigbee, RGBW2) als *Extended Color Light* – Weißton, Farbe, wärmer/kälter per Sprache.
  Befehle gehen als `{ct}` bzw. `{rgb}` an die Cloud (WiZ `setPilot`, Zigbee2MQTT, `CCT.Set`/`RGBW.Set`).
  Farblampen ohne eigenen Weißton bekommen ihn als Mischfarbe. Je Lampe unter *Als* wieder *Dimmer* wählbar.
- **WiZ-Szenen über Matter:** jede Szene einer WiZ-Lampe lässt sich in *Einstellungen → Matter* einzeln als
  Schalter freigeben (z. B. „Stehlampe Gemütlich“). An startet die Szene, aus schaltet die Lampe aus, wenn die
  Szene noch läuft. Standard: keine freigegeben.
- Hinweis: Weil sich der Gerätetyp ändert, legt die Bridge diese Lampen neu an. In der Alexa-App das alte, dann
  nicht erreichbare Gerät löschen und Routinen auf das neue umstellen.

#### Pagurus Cloud 1.80.0

- **WiZ-Effekte als Auswahlliste in Alexa** (Bridge 1.3.0). Jede WiZ-Lampe bekommt in Matter ein zusätzliches
  Gerät „<Lampe> Effekt“ (Matter *Mode Select*): in der Alexa-App ein Aufklappmenü mit allen Szenen der Lampe
  plus *Kein Effekt* (zurück auf Weißlicht, warm). Zeigt den gerade laufenden Effekt an. Standard: freigegeben,
  abwählbar in *Einstellungen → Matter*. Die einzelnen Szenen-Schalter aus 1.79.0 bleiben für Sprachbefehle.

#### Pagurus Cloud 1.81.0

- **BLU-Taster (RC Button 4, Wall Switch 4, Button1) richtig eingebunden.** Ab Shelly-Firmware 1.6 melden
  Gen3/Gen4-Gateways Tastendrücke nicht mehr über eine `bthomesensor`-Komponente, sondern über das BLU-Gerät
  selbst (`bthomedevice:2xx`, Ereignis `single_push` … mit `idx` = Taste). Diese Ereignisse landeten bisher beim
  Gateway (z. B. Rollo Schlafzimmer) statt beim Taster. Jetzt: Karte zeigt die letzte Taste („Taste 2 kurz“),
  Regel-Auslöser `button:<n>.single_push` usw., *Taster …* an der Karte wie bei Shelly-Eingängen (je Taste kurz,
  doppelt, lang), Vorschläge im Regel-Ereignisfeld. Batterie kommt mit dem Tastendruck mit. Auch `triple_push`,
  `long_double_push`, `long_triple_push`, Drehen (`rotate_left/right`).
- **„zuletzt“ bei BLU-Geräten stimmt jetzt.** Shellys schicken nach jedem MQTT-Neuverbinden alle Komponenten
  erneut – auch BLU-Werte, die Wochen alt sind. Die Cloud hielt das für frischen Empfang („zuletzt 24 h“, obwohl
  der Taster seit Oktober nicht gehört wurde). Maßgeblich ist jetzt der Empfangszeitpunkt des Gateways
  (`last_updated_ts`), je Gateway gemerkt; „zuletzt“ = jüngster echter Empfang, falsche Werte werden korrigiert.
  Karte: „Taster“ bzw. „Bluetooth-Fühler“ · zuletzt empfangen vor … über <Gateway> (dBm).

### 14. Dezember 2026

#### Pagurus Cloud 1.82.0

- **Shelly Gen2+ per WebSocket – immer der schnellste Weg** (`shellyws.py`). Die Cloud hält zu jedem Shelly
  Gen2/Gen3/Gen4 mit bekannter IP einen WebSocket offen (`ws://<IP>/rpc`), ohne Einrichtung und ohne Neustart am
  Gerät. Zustände und Ereignisse (Tasten, BLU, Scripte) kommen sofort, Befehle gehen direkt ohne Broker. Mit
  Gerätepasswort per Digest SHA-256 im Rahmen (auch Firmware 2.x mit steigendem `nc`).
- **Automatische Wegwahl mit Rückfall:** Befehle nehmen WebSocket → MQTT → HTTP, je nachdem, was gerade steht.
  Der nächste Weg kommt nur dran, wenn der Befehl sicher nicht angekommen ist – nie nach einer Zeitüberschreitung.
  Meldungen kommen auf allen Wegen an; dasselbe Ereignis über WebSocket und MQTT zählt nur einmal, Regeln laufen
  nicht doppelt. Fällt nur MQTT aus, bleibt ein Gerät mit WebSocket online; fällt der WebSocket weg, fragt die
  Cloud erst per HTTP nach, bevor sie „offline“ meldet.
- **Ausgehender WebSocket** für Geräte hinter VLAN-/Firewall-Grenzen: Endpunkt `/shelly/ws/<Schlüssel>`, je Gerät
  oder für alle Shellys auf Knopfdruck eingerichtet (`Ws.SetConfig`, fremde Ziele wie Home Assistant nur nach
  Rückfrage). Befehle gehen auch über diesen Weg zurück.
- **HTTP-Abfrage als Reserve:** Gen2+- und RiffOS-Geräte, die gerade weder per WebSocket noch per MQTT melden, fragt
  die Cloud per HTTP ab (Standard alle 15 s, mit Rückzug bei Fehlern). RiffOS-Geräte mit ausgefallenem MQTT bleiben
  so schalt- und sichtbar.
- **Einstellungen → Geräte → Verbindungswege:** WebSocket an/aus, ausgehender WebSocket an/aus, Adresse für die
  Geräte, neuer Schlüssel, Passwort (gemeinsam oder je Gerät), HTTP-Abfrage; Tabelle mit dem Weg je Gerät, Zustand
  von WebSocket und MQTT, bevorzugtem Weg (*Automatisch*, *MQTT statt WebSocket*, *Nur HTTP*). Beim Einbinden von
  Gen2+ sind MQTT (Reserveweg) und ausgehender WebSocket wählbar; das Passwort wird übernommen. Der Gerätedialog
  zeigt die *Verbindung*. `SHELLY_WS=0` schaltet alles ab, `SHELLY_PASSWORD` gibt ein Passwort vor.
- Gerätedialog: Zeilen nach „Taster“ stehen wieder richtig in ihren Spalten.

#### Pagurus Cloud 1.83.0

- **Denon-/Marantz-AV-Receiver** (`denon.py`), lokal ohne Hersteller-Cloud. Einbinden per IP unter
  *Einstellungen → Geräte → Denon-/Marantz-Receiver*. Der Receiver ist ein Gerät `denon-<MAC>` mit Schalter
  (an = Receiver an, aus = Standby) – damit auch in Regeln, Szenen, Zeitplänen, auf der Wandtafel und über Matter.
- In der Gerätekarte: Lautstärke (Regler, −/+, in dB), Stumm, Eingang, Klangmodus und **HEOS**: was gerade läuft
  (Sender/Titel, Cover), ⏮ ⏯ ⏭ und HEOS-Favoriten abspielen.
- Schnittstellen: HTTP der Denon-App (Port 8080, Zustand alle 5 s) und HEOS CLI (Port 1255).
  *Höchste Lautstärke* (Standard 70 von 98) – lauter stellt die Cloud nie. Abschaltbar mit `DENON=0` in der .env.

#### Pagurus OS 1.38.0

- **Regeln im Gerät** (`src/rules.h`, alle ESP8266-Varianten außer H&T): Tabelle mit bis zu 32 Regeln (1-MB-Geräte
  16) in `/rules.jl`, von der Pagurus Cloud gepflegt. Auslöser Ereignis (Taster, Schalter, Rollo …), Leistung über/
  unter W für s, Messwert der Add-on-Fühler mit Hysterese, Uhrzeit oder Sonnenauf-/-untergang ± min (eigene
  Rechnung, Standort kommt von der Cloud); Bedingungen Wochentage und Zeitfenster; bis 8 Aktionen mit Verzögerung
  am eigenen Gerät, an anderen RiffOS-Geräten (UDP 8268, HMAC-SHA256, Quittung, Wiederholungsschutz, Zeitfenster
  120 s, nur Schalt-/Licht-/Rollobefehle) oder an Original-Shellys (HTTP).
- Zeitregeln brauchen die Uhrzeit (NTP, z. B. vom DHCP-Add-on); ohne Uhr laufen nur Ereignisregeln. Was heute schon
  gelaufen ist, steht im RTC-Speicher – kein Doppellauf nach Neustart, verpasste Zeiten bis 10 min nachgeholt.
  Schleifenschutz: eine Regel, die sich selbst immer wieder auslöst, wird angehalten.
- RPC `Rules.Begin {rev, n, key, lat, lon}`, `Rules.Add {i, r}`, `Rules.Commit {rev}`, `Rules.Clear`, `Rules.Get`,
  `Rules.GetStatus`, `Rules.Run {id}`; `rules`/`rules_rev` in Geräteinfo und `Sys.GetStatus`. Nach dem Auslösen
  meldet das Gerät `rules:<id>` *fired* bzw. *failed* per MQTT an die Cloud.

#### Pagurus Cloud 1.84.0

- **Regeln im Gerät** (`localrules.py`, braucht RiffOS 1.38.0). Einfache Regeln und Zeitpläne laufen direkt in den
  RiffOS-Geräten – Taster, Uhrzeit, Sonnenauf-/-untergang, Leistung und Add-on-Fühler schalten dann auch, wenn
  Cloud, Broker, Router oder Internet ausfallen, und ohne Umweg übers Netz. Die Cloud bleibt der Editor: beim
  Speichern entscheidet sie je Regel bzw. Zeitplan, ob er im Gerät oder in der Cloud läuft, und überträgt die
  Tabelle (`Rules.Begin/Add/Commit` über den schnellsten Weg).
- **Was ins Gerät geht:** Regeln mit Auslöser *Ereignis/Taster*, *Schalter an/aus*, *Leistung* oder *Messwert*
  (Add-on-Fühler) an einem RiffOS-Gerät und Aktionen *Schalten* (Ein/Aus/Umschalten/Helligkeit/sanft bis 30 s,
  Rollo auf/zu/Position, „nach x wieder aus“, Verzögerung), Bedingungen Wochentage und Zeitfenster. Zeitpläne
  (Uhrzeit oder Sonne ± min, Wochentage) gehen als Zeitregel ins jeweilige Zielgerät; mehrere Rollos fahren wie
  in der Cloud versetzt (feste Verzögerung je Rollo). Andere RiffOS-Geräte schaltet ein Gerät direkt per UDP
  (Port 8268, mit dem Schlüssel der Cloud signiert, quittiert, 3 Versuche), Original-Shellys Gen2+ ohne Passwort
  per HTTP.
- **Was in der Cloud bleibt** (mit Grund an der Regel): Anwesenheit, Kamera/Klingel/Sperre, Nuki, WiZ, Zigbee,
  FRITZ!DECT, AV-Receiver, Klima/Ventilator, Rollos mit Sturm-/Frost-/Aussperrschutz, Rollo umschalten, sanftes
  Dimmen über 30 s, Original-Shellys mit Passwort, Geräte ohne RiffOS 1.38, Auslöser online/offline/URL/Rauch/
  Fertig. Gemischte Zeitpläne: Geräte mit Regeln schalten selbst, den Rest schaltet die Cloud.
- **Benachrichtigungen** einer Regel schickt weiter die Cloud, sobald das Gerät „ausgelöst“ meldet; „zuletzt“ wird
  aktualisiert. Quittiert ein anderes Gerät eine Aktion nicht, schaltet die Cloud auf ihrem Weg nach (nur Ein/Aus/
  Position, nie Umschalten) und meldet das.
- **Kein Doppelschalten:** Die Cloud lässt eine Regel bzw. einen Zeitplan nur aus, wenn das Gerät genau den Stand
  (`rules_rev`) meldet, den sie übertragen hat, und die Regel darin steht. Abgleich beim Speichern, wenn ein Gerät
  online kommt oder einen anderen Stand meldet, sonst jede Minute; Fehler mit Rückzug.
- Oberfläche: Plakette *im Gerät* / *Cloud* / *teils im Gerät* an jeder Regel und jedem Zeitplan (Hinweis mit
  Grund), Auswahl *Ausführung: im Gerät, wenn möglich / nur in der Cloud* in beiden Dialogen. *Einstellungen →
  Geräte → Regeln im Gerät*: an/aus, Schlüssel (neu erzeugen), Tabelle je Gerät mit Stand, *Zustand* (Zähler,
  Regeln, Uhr) und *neu übertragen*. „Test“ an einer Regel im Gerät löst sie im Gerät aus. `LOCAL_RULES=0` in der
  .env schaltet alles ab.

#### Pagurus Cloud 1.84.1

- **Denon/Marantz: Klangmodus wird angezeigt.** Die Gerätekarte zeigt, was der Receiver gerade spielt (z. B.
  *Klang: Dolby Audio - Dolby Surround*), gelesen über `AppCommand.xml` (Modelle ab 2016).
- **Bluetooth und USB werden richtig angezeigt.** HEOS-Receiver melden beide als HEOS/NET. Hat die Cloud Bluetooth
  oder USB gewählt, steht das in der Karte, bis der Receiver einen anderen Eingang meldet oder HEOS wieder spielt;
  die HEOS-Zeile mit dem alten Sender wird dann ausgeblendet.

#### Pagurus Cloud 1.85.0

- **DHCP + DNS für mehrere Netze (VLANs).** Das Add-on DHCP/DNS vergibt Adressen jetzt auch in weiteren Netzen,
  z. B. VLAN 5 (`192.168.5.0/24`) neben dem Gerätenetz. *Einstellungen → Netz → + Netz*; jedes Netz hat eigene
  Betriebsart (Aus/Nur mitlesen/Aktiv), Bereich, Gateway, Lease-Dauer, DNS- und Zeitserver-Angabe und eigene feste
  Adressen. Domain, DNS-Weiterleitung und Namen gelten für alle Netze.
- **Prüfung auf fremde DHCP-Server je Netz:** Test-Anfrage und Mitlesen laufen in jedem Netz mit eigenem Bein; ein
  fremder Server (Technitium, Router) sperrt nur das Netz, in dem er antwortet. Meldungen nennen das Netz.
- **Feste Adressen je Netz** (Tabelle `dhcp_res` mit Spalte `scope`, wird beim ersten Start einmalig umgebaut): ein
  Gerät kann in zwei Netzen je eine feste Adresse haben; das Netz ergibt sich aus der Adresse. *Adressen* zeigt das
  gewählte Netz oder alle.
- **Technitium je Netz:** *Übernehmen*, *DHCP im Technitium aus/wieder an* wirken auf den Technitium-Bereich des
  oben gewählten Netzes (z. B. „vlasn5“). Lease-Zeiten aus Technitium (ISO mit `Z`) werden jetzt als UTC gelesen –
  vorher eine Stunde zu früh abgelaufen.
- **Zweites Bein des Dienstes:** `docker-compose.dhcp2.yml` (macvlan, `DHCP2_PARENT`, `DHCP2_IP`, `DHCP2_SUBNET`,
  `DHCP2_GATEWAY`). Ohne Bein geht ein DHCP-Relay im Router (Haken *per DHCP-Relay*). Anleitung im README unter
  „Weiteres Netz einrichten“.
- **Dienst pagurus-dhcp 1.2.0:** `config.json` bekommt `scopes[]` (Hauptnetz bleibt oben, ein älterer Dienst
  arbeitet damit unverändert weiter), `state.json` `scopes{}`; Leases/gesehene Geräte weiterer Netze unter
  `mac@netz`. Antworten an Relays gehen über den ungebundenen Socket.
- Anwesenheit liest Leases aller Netze (z. B. Handys im VLAN 5).

### 15. Dezember 2026

#### Pagurus Cloud 1.85.1

- **Dienst pagurus-dhcp 1.2.1:** Verlängerungen per Unicast gehören zum Netz des Geräts, auch wenn sie über die
  Karte im Hauptnetz ankommen. Nötig, wenn ein weiteres Netz per DHCP-Relay auf `DHCP_IP` (z. B. 192.168.3.3)
  läuft: vorher landete das Verlängern im Hauptnetz und wurde abgelehnt, das Gerät kam erst beim Neu-Binden durch.
  Unicast aus einem Netz mit Betriebsart *Aus* wird nicht mehr beantwortet. Dienst neu bauen:
  `docker compose up -d --build dhcp`.
- README: Relay zusätzlich zur zweiten Karte, wenn die DHCP-Rundrufe der Geräte die Karte nicht erreichen.

#### Pagurus Werkzeug 1.0.12

- Flasher kennt die Bluetooth-Brücke (`pagurus-ble-esp32`, ESP32).

#### Pagurus OS 1.39.0

- **Neue Variante Bluetooth-Brücke** (`pagurus-ble-esp32`, `esp32/src/ble_bridge.h`): ein ESP32 ohne Anschlüsse
  (DevKit oder USB-Stick mit ESP32-PICO-D4) hört Shelly BLU / BTHome v2 und Victron Instant Readout mit und meldet
  sie der Pagurus Cloud wie ein Shelly-BLU-Gateway – `bthomedevice`/`bthomesensor`-Komponenten,
  `Shelly.GetComponents`, Tasten als `NotifyEvent` (`single_push` … mit `idx`), Victron als Ereignis `victron`
  wie das Script `pagurus-victron`. Die Cloud (`blu.py`, `victron.py`) braucht keine Änderung.
- Bis zu 32 BTHome-Geräte, verschlüsselte mit Schlüssel (AES-CCM, Zähler gegen Wiederholung); unverschlüsselte
  Geräte ab −85 dBm werden selbst übernommen, die übrigen unter *Gefunden* (Übernehmen/Ignorieren). Passiver
  Empfang, kurze aktive Abfrage für Name und Modell (`attrs.model_idname`, z. B. `SBHT-103C`).
- Weboberfläche mit Geräten und Messwerten, Gefundenen, Victron-Liste; Einrichten auch per USB (JSON-RPC je Zeile).
- RPC `BleBridge.GetStatus/GetConfig/SetConfig/SetDevice/Scan`; Anleitung in `esp32/README.md`.
- ESP32-Kern: MQTT-Puffer je Variante (`MQ_BUF`, Standard wie bisher 2048 Byte).

#### Pagurus Cloud 1.86.0

- **Übernahme aus Technitium entfernt.** Der DHCP/DNS der Cloud läuft jetzt allein; Karte *Übernahme aus Technitium*
  (Verbindung testen, Übernehmen, DHCP im Technitium aus/wieder an) und `/api/dhcp/technitium` sind weg. Beim Start
  werden die gespeicherte Technitium-Adresse samt API-Token und die übernommenen Leases (`dhcp_seed`) gelöscht.
  Feste Adressen, Netze und Einstellungen bleiben unverändert.
- *DNS weiter an* schlägt `1.1.1.1, 9.9.9.9` vor (leer = Gateway). README: Umstieg ohne Technitium, Hinweis zur
  fehlenden Standardroute nach dem Hinzufügen einer Karte im laufenden Container.

#### Pagurus Cloud 1.87.0

- **Werbefilter im DNS** (wie AdGuard Home/Pi-hole), Teil des Add-ons DHCP + DNS: *Einstellungen → Werbefilter*.
  Sperrt Werbung, Tracking und Schadseiten für alle Geräte, die den Pagurus-DNS nutzen, samt Unterdomains.
  Filterlisten zum Anhaken (AdGuard DNS-Filter und HaGeZi Bedrohungen vorausgewählt, HaGeZi Light/Normal/Pro, OISD,
  StevenBlack, Erwachseneninhalte, Glücksspiel) und eigene Listen (Adblock-, Hosts- oder Domain-Format), Laden alle
  24 h in einem eigenen Prozess (`dnsfilter_build.py`). Eigene Ausnahmen und Sperren, Filter je Gerät/Netz an/aus,
  Pause 10 min/1 h, CNAME-Prüfung, Firefox-DoH und iCloud Private Relay abschalten, Antwort 0.0.0.0 oder NXDOMAIN.
  Statistik der letzten 24 h (Diagramm je Stunde, häufigste gesperrte/angefragte Domains, Geräte), Protokoll der
  letzten 500 Anfragen mit *erlauben*/*sperren*/*warum?*. `DNSFILTER=0` blendet den Filter aus.
- **Dienst pagurus-dhcp 1.3.0:** Filter im DNS. Listen als sortierte 64-Bit-Hashes (8 Byte je Domain, 330 000
  Domains ≈ 2,6 MB), Prüfung ≈ 5 µs je Anfrage. Liest `filter.json` und `filter/block.bin`, schreibt
  `filter_state.json`/`filter_stats.json`. Größerer Empfangspuffer für DNS-Spitzen. Ohne `filter.json` arbeitet er
  wie bisher. Der Cloud-Updater baut den Dienst mit; von Hand: `docker compose up -d --build dhcp`.

#### Pagurus Cloud 1.88.0

- **Grundversion + Plugins.** Neuer Reiter *Einstellungen → Plugins*: 15 Plugins lassen sich per Klick installieren
  und löschen – Matter-Bridge, Sprachsteuerung, Erkennung in Kamerabildern, Zigbee, Tuya-BLE-Gateway, Funkfühler
  433/868 MHz, WiZ, Denon/Marantz, FRITZ!DECT, Victron, DHCP + DNS, Werbefilter, Anwesenheit, Verlauf und eigener
  Push-Server (ntfy). Je Plugin: Beschreibung, Platz, RAM, Zustand des Dienstes; Zigbee, DHCP und Sprache fragen ihre Angaben
  (Koordinator, Netzwerkkarte/Adresse, Modell) im Dialog ab.
- **Werbefilter (DNS) aus Cloud 1.87.0 ist ebenfalls ein Plugin** (`DNSFILTER`, braucht DHCP + DNS): Löschen nimmt
  der DNS-Dienst sofort ernst (`data/net/filter.json` weg = kein Filter), auf Wunsch auch Listen und Statistik.
- **Installieren/Löschen über den Updater** (`app/plugins.py`, `updater/update.sh`): Schalter in der `.env`,
  `COMPOSE_FILE`/`COMPOSE_PROFILES`, Cloud-Image neu bauen (Erkennung, Tuya, Funkfühler), Dienst bauen/starten bzw.
  stoppen und sein Image löschen, Cloud neu starten; auf Wunsch auch die Daten des Plugins. Geht etwas schief, kommt
  die alte `.env` zurück (`.env.vor-plugin`). Protokoll `data/plugins.log`; der Updater meldet in
  `data/plugins.host`, welche Dienste wirklich laufen. Ohne Docker übernimmt das `install.sh plugins-apply`
  (Dienst `pagurus-cloud-updater`), unter Windows die Cloud selbst mit Neustart über den Starter.
- **Oberfläche blendet nicht installierte Plugins aus** (Reiter Matter, Karten FRITZ!DECT und Victron, Erkennung im
  Kamera-Reiter, wie bisher Zigbee, Sprache, Netz, Funk, Verlauf, Anwesenheit, WiZ, Denon).
- **Bestehende Installationen bleiben unverändert:** Fehlt ein Schalter in der `.env`, gilt der bisherige Standard.
  Neue Schalter `MATTER`, `DENON`, `FRITZ`, `VICTRON`, `NTFY` (Standard wie bisher), `VISION`/`TUYA` gehen jetzt
  auch in den Cloud-Container. Matter-Bridge: `scale: ${MATTER:-1}` – `MATTER=0` heißt kein Container; Update baut
  Matter nur noch mit Plugin.
- **install.sh:** Plugin-Auswahl bei der Neuinstallation (Liste zum An-/Abwählen, Vorauswahl Matter + Verlauf),
  `--plugins matter,history,vision` bzw. `alle`/`keine`, Zigbee und DHCP fragen ihre Angaben; Befehl
  `pagurus-cloud plugins` zeigt den Stand. Bestehende `.env` wird nicht angefasst.
- **Windows:** Setup fragt bei der Erstinstallation die Plugins ab (WiZ, Denon, FRITZ!DECT, Victron, Anwesenheit,
  Verlauf); die Cloud läuft jetzt als eigener Prozess des Starters und kann für Plugin-Änderungen neu starten.
- Actions-Artefakte des Windows-Builds werden nur noch 14 Tage aufbewahrt (statt 90).

#### Pagurus Cloud 1.88.1

- **Netz → DHCP: keine falsche „doppelt“-Markierung mehr**, wenn ein Gerät über seine API eine andere MAC meldet als
  sein DHCP-Client (z. B. Denon AVR-S750H: Gerät `…:E9`, DHCP `…:EB`, beide 192.168.5.175). Die Zeile aus der
  Geräteliste wird mit der Lease-Zeile gleicher IP im gleichen Netz zusammengelegt (nur wenn eindeutig).

#### Pagurus Cloud 1.89.0

- **Neues Plugin Drucker (Warteschlange).** Dienst `pagurus-drucker` (CUPS, `docker-compose.drucker.yml`, Host-Netz,
  Port 631): Handys, PCs und Tablets drucken an die Cloud, die Aufträge warten dort, bis der Drucker wach und
  erreichbar ist (Wiederholung alle 30 s bis 24 h statt Abbruch). Treiber holt der Dienst vom Drucker selbst
  (IPP Everywhere), solange der Drucker nicht antwortet, nimmt er einen PCL-Ersatztreiber. AirPrint-Ankündigung per
  mDNS (`DRUCKER_MDNS=0` aus, `DRUCKER_IFACES` begrenzt die Karten). Warteschlangen, Treiber und wartende Aufträge
  bleiben bei Updates erhalten (`data/drucker/`).
- **Einstellungen → Drucker:** Drucker hinzufügen mit *Prüfen* (Modell, Zustand, MAC per IPP), Vorschläge aus dem
  DHCP der Cloud; Zustand je Drucker (bereit/druckt/Störung/nicht erreichbar), Toner- und Trommelstand,
  Seitenzähler, Firmware; Testseite, Anhalten/Fortsetzen, Aufträge löschen. Warteschlange mit abbrechen, anhalten,
  freigeben, vorziehen, noch einmal drucken (bis 1 Tag). *Datei drucken* direkt aus der Cloud (PDF, Bilder, Text,
  Kopien, Seiten, beidseitig). Anleitung, wie Windows, iPhone/Mac, Android und Linux an die Cloud drucken.
- **Adresse folgt dem Drucker:** Die Cloud lernt die MAC aus der UUID des Druckers. Ändert sich das Netz und der
  Drucker bekommt seine Adresse vom DHCP der Cloud, übernimmt sie die neue IP von selbst. *Fest vergeben* trägt die
  Adresse als feste Adresse im DHCP ein (Name `drucker-…` im DNS). Statt IP geht auch ein Name oder `ipp://…`.
- **Meldungen (neue Art „Drucker“):** Papierstau, Papier/Toner leer, Klappe offen, Drucker nicht erreichbar und
  Aufträge warten länger als 5 min, Auftrag hängt über 20 min, Auftrag fehlgeschlagen, Druckdienst läuft nicht;
  Toner/Trommel bald leer höchstens einmal pro Woche. Behoben/wieder erreichbar ohne Push in den Meldungen.
- Plugin-Liste, `install.sh` (Auswahl bei Neuinstallation, nur Docker) und Updater kennen den Dienst `drucker`.

#### Pagurus Cloud 1.89.1

- **Drucker: Name im Netz „RiffOS“ statt Rechnername.** AirPrint/mDNS zeigt den Drucker jetzt als
  „<Druckername> @ RiffOS“ mit Adresse `RiffOS.local` (bisher „brother @ hermitcloud“). Einstellbar über
  `DRUCKER_HOSTNAME` in der `.env` bzw. beim Installieren des Plugins. Der Rechnername selbst bleibt unverändert.
- Ein geänderter Druckername wird sofort neu angekündigt (Freigabe kurz aus/an), bisher erst nach Neustart von CUPS.
  Dienst `pagurus-drucker` 1.0.1.

### 16. Dezember 2026

#### Pagurus Cloud 1.90.0

- **„Gerät öffnen“ für Geräte hinter einem Shelly-Range-Extender.** Hängt ein Gerät im WLAN eines anderen Shelly
  (z. B. 192.168.33.80 am AP „Fichero1“), führte der Link ins Leere. Die Cloud fragt jetzt alle 5 Minuten bei allen
  Shelly Gen2+ `WiFi.ListAPClients` ab und merkt sich je MAC die Portweiterleitung. Karte und Rollo-Dialog öffnen
  dann `http://<IP des Extenders>:<Port>/`, der Tooltip nennt den Extender. Der Port wird laufend erneuert, weil er
  sich nach einem Neustart ändern kann. Abschalten mit `APCLIENTS=0`.

#### Pagurus Cloud 1.91.0

- **Neu: Shelly-Konfigurator** (*Einstellungen → Shelly*). Einstellungen der Shellys an einer Stelle lesen und setzen:
  Name, WLAN 1 und 2 (DHCP/statisch), Roaming, Access Point mit Range-Extender, MQTT (Broker der Cloud und
  Präfix = Geräte-ID per Knopf), Shelly Cloud an/aus, ausgehender WebSocket an diese Cloud, Zeitzone/SNTP,
  Gerätepasswort setzen/entfernen, Firmware prüfen/aktualisieren (stabil/Beta), Neustart. Geändert wird nur, was
  im Formular geändert wurde; leeres Passwortfeld = bleibt. Passwörter werden nicht gespeichert (außer dem
  Gerätepasswort, das sich die Cloud für ihre eigene Verbindung merkt).
- Geräte der Cloud gehen über ihren schnellsten Weg (WebSocket > MQTT > HTTP), auch Geräte hinter dem Range-Extender
  eines anderen Shelly. Andere Shellys über ihre Adresse, auch `IP:Port` einer Range-Extender-Weiterleitung
  (z. B. `192.168.3.81:10708`) – Gen2/3/4 und RiffOS per `/rpc`, Gen1 mit Original-Firmware per `/settings`.
- **Range-Extender:** Am Eltern-Shelly stehen die Geräte an seinem AP mit Adresse und Weiterleitung, per Klick öffnen.
- **Mehrere Geräte auf einmal:** Auswahl in der Liste, angehakte Bereiche (MQTT, Shelly Cloud, WebSocket, Roaming,
  Ersatz-WLAN, Zeit, danach Neustart/Firmware) werden je Gerät gesetzt, Ergebnis je Schritt. Was ein Gerät nicht
  kennt (z. B. Shelly Cloud bei RiffOS), wird übersprungen.
- **Empfang prüfen:** fragt alle Geräte ab (dBm, AP/BSSID, Kanal), Einstufung gut/mittel/schwach/kritisch, Liste der
  schwachen Geräte, Übersicht je Access Point (Anzahl, schwache, Durchschnitt) mit eigenen AP-Namen.
  **WLAN-Suche am Gerät** zeigt, welche Netze es an seinem Platz wie stark sieht, und meldet einen stärkeren AP im
  selben Netz.
- **Netz durchsuchen:** findet Shellys (Gen1 und Gen2+) auch außerhalb der Cloud, mit Hinweis, ob schon eingebunden.

#### Pagurus Cloud 1.91.1

- **Shelly-Konfigurator, WLAN-Suche:** Der Hinweis auf einen stärkeren AP kommt jetzt auch bei RiffOS-Geräten, deren
  Suche keine BSSID liefert (Vergleich mit dem stärksten Signal desselben Netzes). Beispiel: Display Bad hängt mit
  −80 dBm am AP, sieht aber „SHA“ mit −53 dBm.

#### Pagurus OS 1.40.0

- **Neu: JSON-RPC per WebSocket wie Shelly Gen2+** (`src/wsrpc.h`, gemeinsam für ESP8266 und ESP32). Shellys mit
  RiffOS reagieren damit so schnell wie Original-Shellys: Befehl und Rückmeldung laufen über eine offene
  Verbindung statt über MQTT oder je Befehl eine neue HTTP-Anfrage.
  - **Eingehend** `ws://<IP>/rpc`: Anfragen `{id, src, method, params}` wie per HTTP/MQTT. Wer einmal mit `src`
    gefragt hat, bekommt auf dieser Verbindung `NotifyStatus` (sofort nach jeder Änderung, sonst alle 15 s bei
    Messgeräten bzw. 60 s/30 s) und `NotifyEvent` (Tasten, Schaltvorgänge). Ping/Pong, bis zu 3 Verbindungen
    (ESP32: 4), Nachrichten bis 4 KB (ESP32: 16 KB).
  - **Ausgehend** `Ws.SetConfig {"config":{"enable":true,"server":"ws://host:port/pfad"}}`: das Gerät verbindet
    sich selbst (z. B. mit der Pagurus Cloud `/shelly/ws/<schlüssel>`), meldet sich mit `NotifyFullStatus` und
    beantwortet Befehle auf derselben Verbindung. Neuer Versuch nach 5 s … 60 s, Lebenszeichen alle 30 s. Nur
    `ws://` (kein TLS, spart RAM). `Ws.GetConfig`, `Ws.GetStatus` (Verbindung, Zähler, letzter Fehler); beides
    auch in `Shelly.GetStatus`/`GetConfig` unter `ws`.
  - **Anmeldung** bei gesetztem Gerätepasswort wie Shelly: Digest SHA-256 im Feld `auth` jeder Anfrage, sonst
    Fehler 401 mit Aufforderung (nonce, realm = Geräte-ID). `Shelly.GetDeviceInfo` geht ohne.
  - `Shelly.GetDeviceInfo` meldet `ws: true` – die Cloud (ab 1.82.0) baut dann von selbst die WebSocket-Verbindung
    auf und nimmt den schnellsten Weg (WebSocket > MQTT > HTTP). MQTT bleibt unverändert erhalten, auch auf den
    1-MB-Geräten (RF Bridge, Plug 1M, SP112). Dort gibt es nur den eingehenden WebSocket, sonst passen Firmware und
    Loader beim Update nicht mehr nebeneinander.
  - Nicht beim Shelly H&T (schläft fast immer).
- WLAN-Suche (`WiFi.Scan`) liefert BSSID und Kanal – der Shelly-Konfigurator der Cloud zeigt damit, welcher AP
  stärker ist (ESP8266 + ESP32).

#### Pagurus Cloud 1.92.0

- **Neu: Seite „Heizung & Bad“ für Tablets** (Türspion-App/Haussteuerung, `heizbad.py`). Dieselbe Anzeige und
  Bedienung wie das AZ-Touch-Display: Speicher (Soll, Pumpe), Kessel (Rücklauf, Brenner, Fühlerstörung), Öl heute,
  Leitungstemperatur, Tasten Boost und Zirkulation; daneben der Heizlüfter Bad mit Raumtemperatur, Lüfter/Heizt/
  Fenster, Status, Soll −/+ (schreibt erst 1,5 s nach der letzten Taste), Betrieb und Boost bzw. „Störung
  quittieren“. Die Cloud fragt Warmwasser-Logik, Zirkulation und Heizlüfter-KVS ab (alle Tablets teilen sich eine
  Abfrage) und schreibt nur `hl_cfg`/`hl_cmd` – die Regelung bleibt im Script.
  Einschalten bei der Tafel: *Einstellungen → Wandtafeln → Bearbeiten → Heizung & Bad*, Adressen per
  „vom AZ-Touch übernehmen“.
- **Ohne Tür und Klingel:** Tafel-Einstellung für Tablets, die kein Türspion sind (z. B. im Bad) – keine
  Tür-Seite, keine Klingel, keine Kamera-Abfrage.
- **Hell bei Bewegung:** Bei der Tafel Eingänge wählen (z. B. Bewegungsmelder am Dimmer, Eingang 1). Meldet der
  Eingang „an“, wird das Tablet sofort hell und bleibt hell, solange er an ist; danach dimmt es wie gewohnt.
  Test: `POST /api/panels/<id>/wake`.

#### Türspion-App 1.3.0

- **Internetradio** für die Radio-Seite (Cloud ab 1.93.0): spielt MP3/AAC/HLS-Streams (Media3/ExoPlayer) über den
  Medien-Kanal, also auf einem verbundenen Bluetooth-Lautsprecher; zeigt den Liedtitel, wenn der Sender ihn schickt.
  Bei Abbruch bis zu 5 neue Versuche. Klingel: Radio 30 s leiser; Gegensprechen/Video-Anruf: Radio pausiert und
  läuft danach weiter. `window.TuerApp`: `radio(url, name)`, `radioStop()`, `radioVol(0…100)`, `radioState()`, `bt()`.
- **Bluetooth-Lautsprecher koppeln im Kiosk:** Dialog mit gekoppelten und gefundenen Geräten (Antippen = koppeln bzw.
  verbinden), Rechte erteilt sich die App als Device Owner selbst. Im Admin-Menü zusätzlich „Bluetooth-Lautsprecher
  koppeln“ und „Bluetooth-Einstellungen (Android)“.

#### Pagurus Cloud 1.93.0

- **Neu: Radio auf den Tablets.** Neue Tafel-Einstellung *Radio* (bei Wandtafeln mit Haussteuerung): die Leiste
  unten bekommt die Seite **📻 Radio** mit Senderkacheln, laufendem Sender samt Liedtitel, Lautstärke und Stopp.
  Abgespielt wird in der Türspion-App (ab 1.3.0) – ist ein Bluetooth-Lautsprecher verbunden, kommt der Ton dort heraus.
  - Senderliste je Tafel: leer = Grundliste (NDR 2, NDR 1, NDR Info, N-JOY, ffn, Antenne Niedersachsen, Radio Hamburg,
    Bremen Eins/Vier, Deutschlandfunk, 1LIVE, delta radio, RADIO BOB!, Klassik Radio, Schlagerparadies). In der Cloud
    als Textfeld „Name | Stream-Adresse“, am Tablet mit **＋ Sender** (Suche im freien Verzeichnis radio-browser.info,
    Probehören, Hinzufügen mit Senderlogo) und **✎ Bearbeiten** (verschieben, entfernen).
  - **🔵 Bluetooth** öffnet am Tablet das Koppeln eines Lautsprechers, ohne den Kiosk zu verlassen.
  - Neue Endpunkte `GET /wd/<tafel>/radio/search?q=` und `POST /wd/<tafel>/radio` (Senderliste); `door` liefert `radio`.

#### Türspion-App 1.3.1

- **Bluetooth-Lautsprecher koppeln repariert:** Im Kiosk konnte Android den Koppel-Dialog nicht anzeigen, das Koppeln
  aus der App-Liste schlug deshalb fehl. Radio → 🔵 Bluetooth öffnet jetzt die Bluetooth-Einstellungen von Android
  im Kiosk (deren Paket ist dafür kurz freigegeben). Zurück mit der Zurück-Taste, nach 5 Minuten kommt die
  Tür-Seite von selbst wieder. Die bisherige App-Liste bleibt als Ersatz im Admin-Menü.

#### Pagurus Cloud 1.94.0

- **Tablet, Seite Temperatur aufgeräumt:** oben Außentemperatur und **Warmwasser** (Speicher, dazu Kessel/Brenner/Boost
  aus der Warmwasser-Logik), darunter je Raum eine Kachel mit der Raumtemperatur (und Luftfeuchte) statt jedem
  einzelnen Fühler. Warmwasser erscheint, wenn an der Tafel die *Warmwasser-Logik IP* eingetragen ist – das Feld
  steht jetzt auch bei Haussteuerung (nicht nur bei Heizung & Bad); `GET /wd/<tafel>/heiz` darf dann lesen.

#### Pagurus Cloud 1.95.0

- **Neu: Plugin MeshCore-Proxy** (`meshcore.py`, Schalter `MESHCORE`, Standard an – verbindet erst, wenn unter
  *Einstellungen → MeshCore* ein Knoten eingetragen und „Verbindung halten“ gesetzt ist). Die Cloud spricht per TCP
  mit einem MeshCore-Companion-Knoten mit WLAN-Firmware (Companion-Protokoll wie die MeshCore-App, Port 5000).
  - **Melden:** gewählte Geräte mit Kurzname schicken ihren Zustand an einen Kanal oder Kontakt – bei Wechsel
    (an/aus, auf/zu, offen/zu, Schloss, offline) und/oder Messwert-Sprung (z. B. Temperatur ≥ 0,5 °C), gesammelt,
    mit Mindestabstand je Gerät, Höchstzahl je Stunde und optionaler Übersicht alle n Minuten. Fühlerwerte aus
    H&T, BLU, Funkfühlern und Add-on-Fühlern werden mitgenommen.
  - **Befehle aus dem Mesh:** von freigegebenen Kontakten (Direktnachricht) und/oder Kanälen (nur mit Vorzeichen,
    z. B. `!`), optional mit PIN. Verstanden wird, was die Sprachsteuerung versteht („Licht Küche an“, „Wie warm ist
    es im Bad?“, „Szene Gute Nacht“), dazu `status`, `status <Name>`, `hilfe`; Antwort an den Absender. Schalten nur
    für freigegebene Geräte und Szenen, Abfragen sehen nur gemeldete und schaltbare Geräte (`voice.handle` mit Scope).
  - **Benachrichtigungen:** neuer Empfänger-Weg „MeshCore“ (Ziel `ch:<Nr>` oder `c:<Kontakt>`) – Meldungen und
    Regel-Nachrichten gehen damit auch ins Mesh.
  - Oberfläche: Verbindung mit Knotenangaben (Funkparameter, Kontakte, Kanäle), Geräteauswahl, Befehl ausprobieren,
    Nachricht senden, Protokoll mit Eingang/Ausgang, SNR und Zustellbestätigung. Wiederverbinden automatisch.
  - Hinweis: Der Knoten lässt nur eine WLAN-Verbindung zu – solange die Cloud verbunden ist, die App per Bluetooth/USB.

#### Pagurus Cloud 1.95.1

- **MeshCore:** Nachrichten-Abruf mit neuerer Knoten-Firmware (v1.18) repariert. Der Knoten liefert beim Abruf auch
  Arten, die die Cloud nicht auswertet (z. B. Binärdaten in Kanälen); die Cloud wartete dann vergeblich und trennte
  die Verbindung. Jetzt zählt jede Antwort, unbekannte Arten werden übersprungen (Zähler in `/api/meshcore`).

### 17. Dezember 2026

#### Pagurus Cloud 1.96.0

- **Kamera-Knopf klingelt nicht mehr:** Klingeln haben unter *Kameras → Klingel* die neue Einstellung **Art**:
  „Klingel“ (wie bisher) oder „Kamera-Knopf – klingelt nicht“. Ein Kamera-Knopf zählt nur für Regeln mit
  „Nur wenn geklingelt“ (z. B. Gesicht erkannt + Knopf → Tür auf), löst aber keinen Gong und kein Banner auf den
  Türspion-Tablets aus, nichts am Fernseher, keinen Push und kein Relais. In der Liste steht der Hinweis
  „Kamera-Knopf, klingelt nicht“.

#### Pagurus Cloud 1.97.0

- **Gerät entfernen räumt überall auf:** Vor dem Löschen zeigt die Cloud jetzt eine Warnung, in welchen Regeln,
  Zeitplänen, Szenen und anderen Logiken das Gerät noch steckt – mit **Abbrechen** oder **Trotzdem löschen**.
  Beim Löschen wird es überall mit entfernt: Zeitpläne mit dem Gerät als Ziel und Regeln mit dem Gerät als Auslöser
  werden gelöscht, Aktionen in Regeln und Szenen fallen weg (Regel/Szene ohne Aktion wird gelöscht), Sperren und
  Kamerabilder in Regeln werden geleert. Außerdem bereinigt: Beschattung, Rollo-Automatik, Raumregelung,
  Fenster-offen, Fertig-Erkennung, Kühlgeräte, Wandtafeln/Türspion (Kacheln, Bindung), Favoriten, Matter-Bridge,
  Klingeln, Anwesenheit, MeshCore, Benachrichtigungen, Fühlerwerte, Meldungen und Verlauf. Regeln im Gerät
  (RiffOS) werden danach neu übertragen, die Matter-Bridge neu veröffentlicht.
- **Neu: Einstellungen → Geräte → „Reste gelöschter Geräte“** findet Überbleibsel von Geräten, die mit älteren
  Versionen entfernt wurden (z. B. Fühlerwerte eines Wall Displays, die noch in Beschattung, Rollo-Automatik und
  Matter auftauchten), und entfernt sie auf Knopfdruck.
- Technik: `devrefs.py` sucht Verweise generisch in allen Tabellen und Einstellungen (ID, `dev:<id>`,
  `<id>|…`, `s:<id>|…`); API `GET /api/devices/{dev}/refs`, `DELETE /api/devices/{dev}` (bereinigt, `clean=0`
  wie früher), `GET /api/orphans`, `POST /api/orphans/clean`.

#### Pagurus OS 1.40.1

- **Beta-Kennzeichnung:** Die Weboberfläche aller RiffOS-Geräte (Shelly-Firmware und ESP32-Geräte wie Klima, IR,
  Bluetooth-Brücke, Türspion, Gästeanzeige, Sprechstelle, Satellit) zeigt neben dem Namen ein **BETA**-Schild.
  Sonst keine Änderungen – das Update ist optional.

#### Pagurus Cloud 1.98.0

- **RiffOS ist jetzt als Beta gekennzeichnet.** Die Weboberfläche zeigt neben dem Namen ein **BETA**-Schild (auch im
  Browser-Tab), ebenso das Pagurus Portal, das Windows-Paket (Setup und LIESMICH) und die Ausgabe von `install.sh`.
  Es ändert sich nichts an Funktionen oder Einstellungen.
- GitHub-Releases aller RiffOS-Teile (Pagurus OS, Cloud, Türspion-, TV- und Gäste-App, Matter-Bridge) werden ab
  jetzt als **Pre-release** mit „(Beta)“ im Titel veröffentlicht; die bisherigen Releases sind ebenfalls als
  Pre-release markiert. Geräte und Apps holen Updates weiter wie bisher (über `update.json` bzw. feste Tags).
- READMEs mit Beta-Hinweis; RiffOS Flasher, Pagurus Scanner und Pagurus Werkzeug zeigen „Beta“ im Fenstertitel bzw.
  Kopf (ab dem nächsten Bau der Werkzeuge). Türspion- und TV-App zeigen „Beta“ bei der Version ab ihrem nächsten
  Release.

#### Pagurus Cloud 1.99.0

- **Haus-Abwesenheit („Haus leer“)** unter Anwesenheit: Das Haus gilt als leer, wenn kein gewählter Präsenz-/
  Bewegungsmelder (z. B. Shelly Presence Gen4) in den letzten „ruhig“-Minuten (Standard 15) etwas gemeldet hat,
  kein Gerät aus „Belegt solange an“ läuft (z. B. TV/Receiver, wahlweise ab x Watt) und seitdem nichts von Hand
  betätigt wurde – **und** dazu entweder alle Handys weg sind **oder** tagsüber (Zeitfenster, Standard 07:00–22:00)
  seit 120 min (einstellbar) nichts von Hand betätigt wurde (Handy liegt zuhause, niemand da).
- „Von Hand“ = Taster (Shelly-Eingang, BLU, Zigbee, RF), Licht/Schalter direkt am Gerät oder per Alexa; Schalten
  durch Cloud, App, Regeln, Zeitpläne, Timer und Geräte-Regeln zählt nicht. Heimkommen einer Person zählt wie eine
  Betätigung.
- Regeln: Auslöser „Anwesenheit“ → „Haus leer – Abwesenheit beginnt“ / „Haus wieder belegt“, Bedingung „Nur wenn
  Haus leer“ bzw. „Haus belegt“. Verlauf, Meldungsart „Anwesenheit“ und MQTT `pagurus-cloud/anwesenheit/haus`
  (neu: `house_away`, `house_why`). API `POST /api/anwesenheit/haus`.

#### Pagurus Cloud 1.100.0

- **VPN mit WireGuard (Add-on, BETA, Standard aus):** eigener Dienst `pagurus-wg` (docker-compose.wg.yml, `WG=1`),
  Einstellungen → VPN: Port (51820/UDP), VPN-Netz (10.66.0.0/24), Adresse von außen, DNS für Clients (Vorschlag
  DHCP-DNS), erreichbare Netze oder „alles über VPN“, Keepalive. Clients anlegen mit **QR-Code** und **.conf**,
  privater Client-Schlüssel nur direkt nach dem Anlegen (nicht gespeichert), „Neue Konfiguration“ tauscht die
  Schlüssel, sperren/umbenennen/löschen, Zustand je Client (verbunden, letzter Kontakt, Datenmenge), Hinweis
  „Konfiguration veraltet“. Kernel-WireGuard oder automatisch wireguard-go (Proxmox-LXC ohne Modul), NAT nur in
  eigenen Ketten `PAGURUS-WG`, Änderungen ohne Neustart (`wg syncconf`), Prüfung ob der Client-DNS antwortet.
  Meldungsart „VPN“ (verbunden/getrennt).
- **UPnP-Portfreigaben (Add-on, BETA, Standard aus):** Dienst `pagurus-upnp` mit miniupnpd (docker-compose.upnp.yml,
  `UPNP=1`) für ein eigenes LAN/VLAN, für das die Cloud der Router ist. Einstellungen → UPnP: LAN/VLAN, Uplink,
  erlaubtes Subnetz, Portbereich, Höchstdauer, NAT-PMP/PCP, öffentliche Adresse (STUN). `secure_mode` immer an,
  Liste der aktiven Freigaben mit Löschen, Meldungsart „UPnP“. Ohne LAN-Schnittstelle startet der Dienst nicht.
- Beide in Plugins und install.sh wählbar; ohne `WG=1`/`UPNP=1` ändert sich nichts. Routing für MQTT und
  Weboberfläche bleibt unberührt. Hinweisboxen (`.warn`) in den Einstellungen jetzt sichtbar abgesetzt.

#### Pagurus Cloud 1.101.0

- **TV-Begrüßung (Plugin, Standard aus, `TVGRUSS=1`):** die frühere TV-Begrüßung vom eigenen tv-server (Flask-App,
  LXC) ist jetzt Teil der Cloud. Anzeige für Fernseher (Fire TV mit Fully Kiosk, Google TV, Tablet) unter
  `/tvg/<Schlüssel>/` ohne Anmeldung: Uhr, Gruß nach Tageszeit mit Tageszeile morgens, Wetter (Open-Meteo) mit
  Regenwarnung, Termine und Geburtstage aus iCal-Links, Müllabfuhr-Banner, Feiertage (Hessen), WLAN-Karte mit
  QR-Code, Diashow. Testen mit `?at=2026-12-24T16:00`.
- Einstellungen → TV-Begrüßung: Adresse kopieren/neu erzeugen, Vorschau, Texte, Ort, Schalter, Kalender, WLAN,
  Bilder hochladen/löschen, Fernseher per ADB (Begrüßung zeigen, an, Standby, Startseite), `config.json` des alten
  tv-servers übernehmen. Daten in `data/tvgruss/`. Docker-Image enthält jetzt `adb`, requirements um `icalendar`
  und `recurring-ical-events` ergänzt.
- In Plugins, install.sh und Windows-Paket wählbar; ohne `TVGRUSS=1` ändert sich nichts.

#### Pagurus Cloud 1.101.1

- **Dialog „Wandtafel bearbeiten“ repariert:** der Dialog lief seitlich über (waagerechter Rollbalken, Beschriftungen
  links abgeschnitten), weil lange Gerätenamen in der Auswahl „Hell bei Bewegung“ die Formularspalte aufgedrückt
  haben. Formularspalten schrumpfen jetzt mit, Auswahlfelder bleiben in der Breite.
- Die Felder für Heizung &amp; Bad haben jetzt sichtbare Beschriftungen (Warmwasser-Logik IP, Script-ID, Zirkulation
  IP, Fühler-ID, Heizlüfter IP, Heizlüfter Name) in einem sauberen Raster; Haken stehen oben neben dem umbrechenden
  Text, die Beschriftungen links („Art“, „Gerät“ …) stehen oben an ihrem Feld statt mittig im langen Block.

#### Pagurus Cloud 1.101.2

- IP-Adressen und andere Links sind im dunklen Design jetzt gut lesbar: hellblau, schon besuchte hellviolett (vorher dunkelblau/dunkelviolett auf fast schwarzem Grund, z. B. im Shelly-Konfigurator).

#### Pagurus Cloud 1.102.0

- **Neu: MeshCore ↔ Telegram-Brücke** (Einstellungen → MeshCore → Telegram-Brücke). Je Verknüpfung ein Mesh-Kanal
  (z. B. #wetterau), ein Kontakt oder „alle Direktnachrichten“ mit einer Telegram-Gruppe:
  - Mesh → Telegram als „Absender: Text“ (Direktnachrichten als „✉️ Kontakt: Text“).
  - Telegram → Mesh: der Knoten sendet in den Kanal bzw. an den Kontakt, wahlweise mit Telegram-Namen davor.
    **Antworten** auf eine weitergeleitete Nachricht gehen an deren Absender/Kanal zurück; in der
    Direktnachrichten-Gruppe neue Nachrichten mit „@Kontaktname Text“. Reaktion 👀 = unterwegs, 👍 = gesendet bzw.
    vom Kontakt bestätigt, Fehler als Antwort. `/mesh` in der Gruppe zeigt, was verbunden ist.
  - Bot: eigener Token nur fürs Mesh oder der Bot der Benachrichtigungen (Empfang dann gemeinsam mit der Tafelpost,
    Telegram erlaubt je Bot nur einen Abrufer). „Chats suchen“ und „Test“ je Verknüpfung.
  - Direktnachrichten, die nach Telegram gehen, bekommen keine „nicht verstanden“-Antwort der Befehle mehr.
- Tafelpost antwortet in fremden Telegram-Gruppen nicht mehr mit „nicht freigegeben“.

#### Pagurus Cloud 1.103.0

- **Licht am Deckenventilator per Taster, Regel und Szene schalten.** Für Ventilatoren am Pagurus-IR-Sender
  (`fan:<n>`) gibt es jetzt die Aktionen *Licht umschalten*, *Licht an*, *Licht aus* (`light`, `light_on`,
  `light_off` → `Fan.LightToggle` / `Fan.Set light`). Bisher ging „umschalten“ immer an den Motor
  (`Fan.Toggle`), auch wenn das Gerät „Licht …“ heißt. Im Taster-Dialog (auch BLU-Taster) und bei Regel-Aktionen
  wählbar; bei anderen Geräten wirken sie wie umschalten/an/aus.

#### Pagurus Cloud 1.103.1

- **MeshCore-Telegram-Brücke findet Gruppen zuverlässiger:** Mit eigenem Mesh-Bot merkt sich die Cloud jetzt die
  Chat-ID, sobald der Bot in eine Gruppe aufgenommen wird (auch ohne Admin-Rechte und ohne Nachricht). Wird eine
  Gruppe zur Supergruppe (neue Chat-ID -100…), stellt sich die Verknüpfung selbst um. „Chats suchen“ zeigt den
  Namen des eigenen Bots, Antippen ersetzt auch eine unvollständige Chat-ID wie „-100“.
- Kanalnamen, die schon mit # beginnen, erscheinen nicht mehr doppelt („##wetterau“).

#### Pagurus Cloud 1.104.0

- **TV-Begrüßung zeigt MeshCore-Kanäle:** unter Einstellungen → TV-Begrüßung → „MeshCore-Nachrichten“ bis zu
  3 Mesh-Kanäle wählen (z. B. #wetterau). Die Anzeige zeigt rechts einen Kasten mit den letzten Nachrichten je Kanal
  (Uhrzeit, Absender, Text; eigene grün), neue Nachrichten leuchten kurz auf und kommen nach spätestens 20 Sekunden.
  Anzahl je Kanal (1–10) und Höchstalter (1–168 Stunden) einstellbar. Direktnachrichten erscheinen nie.
- MeshCore merkt sich die letzten 50 Nachrichten je Kanal (`data/meshcore_recent.json`), auch über Neustarts.

#### RiffOS-Webseite und Pagurus App: Beta-Kennzeichnung

- Webseite (riffos-dev/riffos): „Beta“-Schild neben dem Logo, Beta im Seitentitel und in der Kopfzeile, Status
  „Beta-Phase“ im Fahrplan; README mit Beta-Hinweis
- Pagurus App (Handy): zeigt „RiffOS Beta“ neben der Version (ab der nächsten App-Version); README mit Beta-Hinweis

### 18. Dezember 2026

#### Pagurus Cloud 1.105.0

- **Verpasste Tür-Zeitpläne werden nachgeholt.** Läuft genau zur Zeit eines Schloss-Zeitplans (z. B. Haustür 23:00
  abschließen, 06:00 aufschließen) ein Cloud-Update, ein Neustart oder stand der Rechner, prüft die Cloud danach,
  was in der Ausfallzeit fällig war, und holt je Schloss nur den letzten Zeitplan nach – am aktuellen Zustand geprüft:
  - Abschließen nur, wenn das Schloss nicht schon zu ist (Standard: bis 360 min danach).
  - Aufschließen nur, wenn es abgeschlossen ist und seit vor dem Ausfall niemand bedient hat (Standard: bis 30 min).
  - „Öffnen“ (Falle) und Szenen werden nie nachgeholt; „Nur wenn …“ (Anwesenheit) gilt wie sonst.
  - Einstellbar unter Regeln & Zeitpläne → Zeitpläne (erscheint, sobald ein Zeitplan ein Schloss schaltet), 0 = aus.
  - Jedes Nachholen (oder bewusste Nicht-Nachholen) kommt als Meldung; 90 s später prüft die Cloud, ob das Schloss
    ausgeführt hat. Grundlage ist ein Lebenszeichen der Automatik jede Minute (`engine_alive`).

#### Pagurus Cloud 1.106.0

- **Mittelwert der Raumfühler bei der Ebene:** Heizen & Kühlen → Karte der Ebene zeigt rechts groß den berechneten
  Mittelwert aller ausgewählten Raumfühler der Anlagen dieser Ebene (jeder Fühler einmal), darunter jeder Fühler mit
  seinem Wert. Fühler ohne aktuellen Wert zählen nicht mit und stehen mit „–“ da (Grund beim Darüberfahren).

#### Pagurus Cloud 1.107.0

- **Ebene → Tablets statt Wall Display:** Der Dialog „Ebene …“ (Heizen & Kühlen) zeigt jetzt, welche Tablets die Ebene
  stellen (Haussteuerung → Seite Heizung oder Kachel einer Anlage, mit Hinweis wenn „Schalten erlaubt“ fehlt), und wie
  man ein Tablet dafür einrichtet. Die Auswahl „Wall Display“ mit virtuellem Regler entfällt; ein noch eingetragenes
  altes Wall Display lässt sich dort austragen. Die Ebenen-Karte nennt die Tablets statt „Regler auf dem Wall Display“.
- Einstellungen: Überschrift „Wandtafeln (Tablets)“.

#### Pagurus Cloud 1.107.1

- **TV-Begrüßung: Geburtstage stehen jetzt zwischen den Terminen** (nach Datum einsortiert, „Geburtstag 🎂 Name wird N“,
  heutige gelb). Der eigene Geburtstage-Kasten entfällt, dadurch hat der MeshCore-Kasten die ganze rechte Seite.
- MeshCore-Kasten schneidet keine halbe Zeile mehr ab: ältere Nachrichten fallen weg, bis alles passt.

#### Pagurus Cloud 1.107.2

- **Regel-Dialog „Gerät fertig“ / „Gerät startet“ verrutschte nicht mehr:** Der Hinweis zur Fertig-Erkennung steht
  jetzt über die ganze Breite, die Felder darunter (Nur wenn, Nur zwischen, Tage, Ausführung) bleiben in ihren Spalten.
- Nachrichten solcher Regeln sagen `{why}` jetzt auf Deutsch: „Waschmaschine fertig“ bzw. „Waschmaschine gestartet“
  statt „finished“/„started“.

#### Pagurus Cloud 1.108.0

- **VPN über Relay-Server (BETA):** Einstellungen → VPN → Relay-Server. Die Cloud baut selbst einen Tunnel zu einem
  eigenen Server mit fester IP (z. B. netcup), der leitet den Client-Port (UDP 51821) an die Cloud weiter – zuhause
  keine Portfreigabe und kein DynDNS nötig. Fertiges Einrichtungsskript für den Server zum Einfügen per PuTTY,
  Zustand des Tunnels in der Oberfläche, Clients bekommen automatisch Endpoint des Servers und MTU 1340.
  VPN-Dienst 1.1.0 (zweite Schnittstelle `pagurus-rl`).
- **DynDNS mit Cloudflare:** A-Eintrag (ohne Proxy) wird automatisch auf die öffentliche IP gesetzt, Name gilt als
  Adresse von außen; API-Token wird nie ausgegeben.
- Speichern der VPN-Einstellungen übernimmt keine abgeleiteten Werte (Relay/DynDNS) mehr in die eigenen Einstellungen.

### 19. Dezember 2026

#### Pagurus Cloud 1.108.1

- **Tablets (Türspion-Seite): hängende Verbindung wird neu aufgebaut.** Die Abfrage, über die Klingel, Bewegung
  („hell bei Bewegung“) und Telegram-Nachrichten ankommen, wird nach 35 s ohne Antwort abgebrochen und neu
  gestellt. Vorher konnte eine im WLAN halb abgerissene Verbindung sie für immer anhalten – das Bad-Tablet blieb
  dann trotz Präsenzmelder dunkel, Antippen ging weiter.
- Wandtafeln: Liste zeigt „verbunden“ bzw. „zuletzt HH:MM“, je nachdem, wann das Tablet zuletzt nachgefragt hat.

#### Pagurus Cloud 1.108.2

- **VPN-Relay-Skript läuft auf frisch installiertem Server:** holt vorher die Paketlisten (`apt-get update`) und legt
  `/etc/wireguard` an; ein Fehler bei der Installation bricht das Skript sichtbar ab statt still weiterzulaufen.

#### Pagurus Cloud 1.108.3

- **„Kopieren“ geht auch über http://** (Cloud ohne HTTPS): VPN-Relay-Skript, Wandtafel-Adressen und Telegram-Adresse
  werden jetzt notfalls über ein verstecktes Textfeld kopiert; klappt das nicht, sagt die Cloud es statt still nichts zu tun.

### 20. Dezember 2026

#### Pagurus Cloud 1.108.4 + Türspion-App 1.3.2

- **Tablets: „gedimmt“-Helligkeit wirkt wieder.** Die Türspion-Seite legte beim Dimmen immer eine fast schwarze
  Abdeckung (93 %) über den Bildschirm – egal was in der App unter „Helligkeit hell / gedimmt in %“ eingestellt war.
  Auch bei 99 % war es deshalb dunkel. Läuft die Seite in der App, regelt jetzt nur noch die App die
  Hintergrundbeleuchtung; die schwarze Abdeckung kommt nur noch bei „gedimmt 0 %“ (App 1.3.2 meldet den Wert der
  Seite). Im normalen Browser bleibt es wie bisher.

#### Pagurus Cloud 1.109.0 (DHCP/DNS-Dienst 1.4.0)

- **Eigene DNS-Namen (Split-DNS):** Netz → Für alle Netze → „Eigene Namen“, je Zeile Name und IP wie in einer
  hosts-Datei (z. B. `mail.noratech.de 192.168.5.121`). Geräte, die Pagurus als DNS nutzen, bekommen für diese Namen
  die interne Adresse statt der öffentlichen – nötig für eigene Server hinter NAT ohne Hairpin. Nur die A-Abfrage
  kommt von Pagurus (AAAA leer), MX/TXT usw. weiter von außen. Rückwärtsauflösung der IP liefert den Namen.
  Namen ohne Punkt gelten wie bisher unter der eigenen Domain. Der DHCP-Dienst wird beim Update neu gebaut.

#### Pagurus Cloud 1.109.1 (DHCP/DNS-Dienst 1.4.1)

- **DNSSEC über das Pagurus-DNS geht wieder:** Abfragen nach einzelnen Wörtern wie `com` (DS/DNSKEY für die
  DNSSEC-Prüfung) beantwortete der Dienst mit „gibt es nicht“, weil er sie für Gerätenamen hielt. Prüfende Resolver
  (z. B. ein Mailserver wie Stalwart) brachen dann mit „DNSSEC validation failed“ ab. Einzelne Wörter beantwortet
  der Dienst jetzt nur noch für A/AAAA/ANY oder bekannte Namen selbst, alles andere geht nach außen.

#### Pagurus Cloud 1.110.0 + Türspion-App 1.3.3 + RiffOS Musik-Fernbedienung (BETA)

- **Musik-Fernbedienung (neu, Plugin „Musik-Fernbedienung“, `MUSIK=1`):** Das 7"-Display ESP32-8048S070 mit der
  neuen Variante `pagurus-musik-8048s070` steuert Musik – mit Cover, Titel, Fortschritt, Play/Pause/Weiter,
  Lautstärke und Auswahl. Abgespielt wird auf einem **Ziel**, das man oben am Display wählt:
  - **Denon-/Marantz-Receiver** (HEOS): HEOS-Favoriten, Internetradio und Titel aus **Navidrome** (über HEOS
    „Adresse abspielen“). Die Warteschlange führt die Cloud: endet ein Titel, startet sie den nächsten. Ein/Standby,
    Stumm und Eingang direkt am Display.
  - **Tablets mit Türspion-App und Radio-Seite** (z. B. mit Bluetooth-Lautsprecher): Radio und Navidrome-Titel, die
    Tafel-Seite führt die Befehle in der App aus und meldet zurück, was läuft.
- Navidrome (Subsonic-API): Zufallsmix, neue/oft/zuletzt gehörte Alben, Künstler, Alben A–Z, Suche; Titel als MP3
  320 kbit/s. Einrichten unter Einstellungen → Geräte → Musik-Fernbedienung, Display an eine Wandtafel binden.
- Cover verkleinert die Cloud passend fürs Display (`/wd/<tafel>/musik/cover.jpg`), das Display legt sie auf der
  SD-Karte ab.
- **Türspion-App 1.3.3:** spielt einen ganzen Titel einmal (am Ende „ende“ statt neu verbinden) und kann
  anhalten/weiterspielen – für die Musik-Fernbedienung. Radio wie bisher.
- Die Display-Firmware kommt mit dem nächsten RiffOS-Release in die Updates; bis dahin wird sie per USB aufgespielt.

#### Pagurus Cloud 1.111.0 (BETA)

- **Musik-Fernbedienung: Google Cast als Ziel.** Chromecast, Google TV Streamer, Nest Audio/Mini und Geräte mit
  „Chromecast built-in“ (z. B. ein Streamer am Verstärker) spielen jetzt Radio und Navidrome-Titel direkt – mit
  Titel, Künstler und Cover auf dem Fernseher/Gerät. Endet ein Titel, startet die Cloud den nächsten; Pause, Weiter,
  Lautstärke und Stumm laufen über Cast. Startet jemand am Gerät etwas anderes (Handy castet), gibt die Cloud die
  Warteschlange frei.
- Einrichtung unter Einstellungen → Geräte → Musik-Fernbedienung: je Zeile „Name | IP“, oder **Suchen** (Port 8009
  in den angegebenen Netzen, Name vom Gerät). Angesprochen wird per IP, daher klappt es auch über VLAN-Grenzen
  (ohne mDNS). Eigener kleiner Cast-Sender (`cast.py`), keine zusätzlichen Pakete.

#### Pagurus Cloud 1.111.1 (BETA)

- Musik-Fernbedienung/Google Cast: Geräte mit fester Lautstärke (z. B. Google TV Streamer per HDMI am Verstärker)
  ließen sich nicht leiser/lauter stellen. Dann regelt die Cloud jetzt die Lautstärke des Streams selbst.
  Einstellungen zeigen je Cast-Gerät den Zustand (Lautstärke-Art, Verbindung).

#### Pagurus Cloud 1.112.0 (BETA)

- **Musik-Fernbedienung: Hauptlautstärke bei Google TV.** Google TV Streamer, Chromecast mit Google TV und
  Android-TV-Geräte geben bei Cast oft nur eine feste Lautstärke frei. Die Cloud kann sich jetzt wie die
  Google-Home-App als Fernbedienung koppeln (Android-TV-Remote-Protokoll v2, einmal Code vom Fernseher eingeben) und
  regelt dann die Lautstärke des Geräts selbst – wie mit der Fernbedienung (Regler, ±, Stumm). Einstellungen →
  Geräte → Musik-Fernbedienung → „Koppeln“ beim Cast-Gerät. Neue Abhängigkeit `androidtvremote2`.

#### Pagurus Cloud 1.112.1 (BETA)

- Musik-Fernbedienung: Lautstärke über die Google-TV-Kopplung blockierte die Bedienung (jeder Reglerwert wartete,
  bis alle Tastendrücke durch waren, die Befehle stauten sich) – jetzt im Hintergrund, nur der letzte Wert zählt.
- Google Cast: ein von einem neueren Titel abgelöster Ladevorgang („LOAD_CANCELLED“) zählte als Fehler und stoppte
  nach drei Mal die Warteschlange („Der Lautsprecher spielt die Titel von Navidrome nicht ab“). Behoben.

#### Pagurus Cloud 1.113.0 (BETA)

- **Werbefilter: gesperrte Seiten exportieren.** *Einstellungen → Werbefilter → Gesperrte Seiten exportieren*:
  alle gesperrten Domains von heute, 3, 7 oder 14 Tagen mit Anzahl, auslösender Regel, Liste (bzw. eigene Sperre,
  CNAME), Tagen und Geräten (Name + IP). Als **Textdatei für eine KI-Auswertung** (Kopf mit Zeitraum, Summen und
  einer fertigen Frage: Fehlalarme, auffällige Geräte, Listen „erlauben“/„zusätzlich sperren“) oder als **CSV für
  Excel**. API: `GET /api/dnsfilter/export?days=3&fmt=txt|csv|json` (Admin).
- **Dienst pagurus-dhcp 1.5.0:** führt je Tag eine Liste der gesperrten Domains (bis 20 000 je Tag, je Domain bis
  30 Geräte, 14 Tage) in `data/net/filter_stats.json`, übersteht Neustarts, „Leeren“ setzt sie mit zurück. Die Daten
  sammeln sich ab dem Update; der Export ist höchstens 5 Minuten alt. Der Cloud-Updater baut den Dienst mit; von
  Hand: `docker compose up -d --build dhcp`.

#### Pagurus Cloud 1.114.0 (BETA) + Musik-Fernbedienung test3

- **Suchlauf:** Bei Titeln aus Navidrome den Fortschrittsbalken am Display antippen oder ziehen – der Titel springt an
  die Stelle. Die Cloud startet den Titel ab dieser Sekunde neu (Navidrome `timeOffset`), das klappt so auf allen
  Zielen: Denon/HEOS, Google Cast und Tablets. Ende-Erkennung und Fortschritt rechnen den Versatz mit.

#### Pagurus Cloud 1.115.0 (BETA)

- **Musik-Fernbedienung: Wiedergabelisten.** Unter Bibliothek → *Wiedergabelisten* stehen die Navidrome-Listen
  (mit Titelzahl, Dauer, Cover). Eine Liste öffnet sich wie ein Album: ganz abspielen, gemischt oder ab einem Titel.
  Kein Firmware-Update nötig.

#### Pagurus Cloud 1.116.0 (BETA)

- **Musik-Fernbedienung: Netzwerkplayer (UPnP/DLNA) als Ziel.** Raspberry Pi mit DAC (moOde, Volumio, upmpdcli),
  WiiM, Bluesound und andere UPnP-Player am Verstärker. Navidrome-Titel gehen im **Original (FLAC)** an den Player,
  mit Titel, Künstler, Album und Cover. Endet ein Titel, startet die Cloud den nächsten; Pause, Weiter, Suchlauf
  (spult am Player selbst), Lautstärke und Stumm über UPnP; Radio ebenso.
- Einrichtung unter Einstellungen → Geräte → Musik-Fernbedienung: „Name | IP“ oder **Suchen** (M-SEARCH an jede
  Adresse der Netze – geht auch über VLAN-Grenzen, wo Multicast nicht durchkommt).

#### Pagurus Cloud 1.117.0 (BETA)

- **Heizgerät aus Steckdose + Temperaturfühler.** Neuer Raumheizer-Typ *Steckdose + Temperaturfühler (Cloud regelt)*:
  irgendeine schaltbare Steckdose (Shelly Plug, RiffOS-Steckdose, FRITZ!DECT, Zigbee, WiZ …) plus ein oder mehrere
  Temperaturfühler (H&T, BLU H&T, Add-on, Funkfühler …; mehrere = Mittelwert). Kein Script auf dem Gerät nötig – die
  Cloud schaltet selbst: ein unter *Ziel − Hysterese*, aus beim Ziel, wieder ein frühestens 1 min nach dem letzten
  Schalten.
- Gleiche Bedienung wie die Script-Heizer (Karte unter *Heizen/Kühlen → Heizgeräte*): Halten, Zeitfenster, Boost,
  Ein/Aus, dazu **Frostschutz** (außerhalb des Zeitfensters, bei „Aus“ und bei offenem Fenster), **Hysterese**,
  **Höchstlaufzeit** (Sicherheits-Aus bis zum Quittieren) und **Fühlerwert gilt … min**. Optional **Fensterkontakte**:
  offen → nur Frostschutz. Leistung und kWh heute/gestern kommen von der Steckdose.
- Sicherheit: kommt kein gültiger Fühlerwert, ist die Steckdose offline oder greift die Höchstlaufzeit, bleibt/geht die
  Steckdose aus und es gibt eine Meldung (Art Heizung). Wird ein Heizer entfernt, ausgeblendet oder auf ein anderes
  Gerät umgestellt, schaltet die Cloud die alte Steckdose einmal aus.
- Einrichtung: *Heizen/Kühlen → Heizgeräte → Geräte → + Heizer*, Typ wählen, Steckdose, Fühler und ggf. Kontakte
  anhaken; Sollwerte danach über *Einstellungen* auf der Karte.

### 21. Dezember 2026

#### Pagurus Cloud 1.117.1 (BETA)

- **Heizungs-Meldungen richtig benannt.** Störungen eines Raumheizers (z. B. Steckdose offline) standen in Liste und
  App mit der internen Kennung („r:rmxwcm9z7“) statt des Heizer-Namens und unter der Art „Warmwasser“. Jetzt steht
  dort der Name des Heizers (bzw. „Warmwasser“ für die Warmwasser-Logik) und die Art heißt **Heizung** – auch für
  ältere Meldungen, in der App, im Portal und im Push-Titel („Heizungs-Störung“).
- Die Cloud liefert je Meldung zusätzlich einen Kurznamen der Art (`kl`), den neue App-Versionen bevorzugt anzeigen.

#### Pagurus App 1.9.2

- Heizungs-Meldungen heißen „Heizung“ statt „Warmwasser“ (Liste und Benachrichtigung)
- Die App zeigt die Art einer Meldung so, wie die Cloud sie benennt (Feld `kl`, ab Cloud 1.117.1)

### 22. Dezember 2026

#### Pagurus Cloud 1.117.2 (BETA)

- Musik-Fernbedienung/Denon: Navidrome-Titel liefen am Receiver nicht an, die Warteschlange sprang sofort zum
  nächsten Titel. Navidrome schickte beim Umwandeln nach MP3 keine Dateilänge, damit bricht HEOS ab. Der Receiver
  bekommt jetzt die Originaldatei (FLAC/MP3/AAC mit Länge); beim Suchlauf und für alle anderen Ziele fordert die
  Cloud die Länge mit an (`estimateContentLength`).

#### Pagurus Cloud 1.117.3 (BETA)

- Musik-Fernbedienung/Denon: HEOS spielt Adressen mit Abfrageteil (Navidrome `?u=…&t=…`) nicht ab, Radio dagegen
  schon. Der Receiver bekommt jetzt eine kurze Cloud-Adresse `/musik/hs/<Schlüssel>.<Endung>`, die Cloud reicht den
  Navidrome-Stream durch (mit Länge und Range).

#### Pagurus Cloud 1.117.4 (BETA)

- Musik-Fernbedienung/Denon: Titel laufen jetzt, aber die Warteschlange hielt nach ein paar Sekunden an. HEOS liest
  die Tags der Datei nach und ändert den Titelnamen – das galt als „anderes gestartet“. Erkennung nur noch über die
  Medien-ID.

#### Pagurus Cloud 1.117.5 (BETA)

- Musik-Fernbedienung/Denon: Am Titelende startete HEOS von selbst das vorher gespielte Radio wieder, die Cloud
  hielt das für eine Bedienung von Hand und beendete die Warteschlange. Passiert das am Titelende, kommt jetzt der
  nächste Titel.

#### Pagurus Cloud 1.117.6 (BETA)

- Musik-Fernbedienung/Denon: Nach einem einzelnen Titel (bzw. am Ende der Warteschlange) lief weiter Radio. HEOS
  setzt nach dem Titel von selbst den vorherigen Stream fort und meldet beides nur als „Url Stream“. Die Cloud
  erkennt das Titelende jetzt an der Laufzeit: nächster Titel, am Ende Stopp.

#### Pagurus Cloud 1.118.0 + TV-Apps 1.4.0 (BETA)

- TV-Apps (Anzeige und Licht & Rollos): neuer Reiter „Musik“. Der Fernseher bzw. Google TV Streamer spielt selbst ab
  (Navidrome im Original, z. B. FLAC, und Radio): Bibliothek mit Wiedergabelisten, Alben, Künstlern, Zufallsmix und
  Suche, links Cover, Titel, Fortschritt, Zurück/Weiter, Spulen, Pause und Stopp. Spielt im Hintergrund weiter,
  Play/Pause der TV-Fernbedienung wirkt. Der Reiter erscheint, sobald die Cloud Musik anbietet.
- Cloud: `/api/musik/tv/list`, `/api/musik/tv/tracks` (Titel mit Stream-Adressen), `/api/musik/tv/cover.jpg`.
  Radio nimmt die Senderliste der ersten Tafel mit eigener Liste.

#### TV-Apps 1.4.1 (BETA)

- Der Reiter „Musik“ aus 1.4.0 ist wieder entfernt (Musik gibt es jetzt nur in RiffBeat). Bedienfeld in RiffBeat:
  Cover kleiner neben dem Titel, Tasten in voller Breite darunter (war unten abgeschnitten).

#### RiffBeat 1.0.0 – Musik-Player für Google TV (BETA)

- Neue eigene App „RiffBeat“ (de.pagurus.tv.riffbeat): nur der Musik-Player, startet direkt in Bibliothek/Radio,
  spielt auf dem Fernseher bzw. Streamer selbst. Release-Tag `tv-riffbeat-<Version>`, Selbst-Update wie die
  anderen TV-Apps.

#### RiffBeat 1.0.1 (BETA)

- Einstellungen/Anmeldung zeigen jetzt „RiffBeat“ und nur noch, was der Musik-Player braucht (keine Kameras,
  Klingel, Favoriten oder Räume mehr).

#### RiffBeat 1.0.2 (BETA)

- Größere Anzeige: Cover und Titel größer, darunter „Als Nächstes“ mit den folgenden Titeln.
- Neuer Hintergrund: das Cover des laufenden Titels groß, unscharf und abgedunkelt (weicher Übergang beim
  Titelwechsel), ohne Titel ein dunkelblau-violetter Verlauf; Listen leicht durchscheinend.
- Lange Listen (Künstler A–Z, Alben A–Z, Neue Alben …) laden beim Runterscrollen weiter – bisher endeten sie nach
  60 Einträgen (bei A).

#### Pagurus Cloud 1.119.0 (BETA)

- Neuer Bereich „Multimedia“: alle Radio-Einstellungen an einer Stelle.
  - Gemeinsame Senderliste für Tablets, Musik-Fernbedienung und RiffBeat: suchen, eintragen, sortieren, bearbeiten.
    Jedes Gerät kann stattdessen eine eigene Liste haben. Bestehende eigene Listen bleiben erhalten und lassen sich mit
    einem Klick zur gemeinsamen machen.
  - Je Tablet: Radio an/aus, Lautstärke beim Einschalten, höchste Lautstärke, Radio nach … Minuten ausschalten.
  - Wiedergabe: auf jedem Abspielgerät (Tablet, Receiver, Cast, Netzwerkplayer) Sender starten, Pause, Stopp, Lautstärke.
  - Navidrome, Google Cast und Netzwerkplayer sind von Einstellungen → Geräte hierher umgezogen.
- Tablet, Seite Radio: neue Taste ⚙ mit denselben Einstellungen. Änderungen am Tablet stehen sofort in der Cloud und
  umgekehrt; bei der gemeinsamen Liste gelten sie auf allen Geräten. Zwei Geräte überschreiben sich dabei nichts mehr.
- Geänderte Tafel-Einstellungen kommen sofort am Tablet an (vorher bis zu 20 s später).
- Behoben: Der erste Befehl an ein neues Tablet (Sender starten) ging verloren.
- Die Tablets müssen die Seite nach dem Update einmal neu laden.

#### RiffBeat 1.0.3 (BETA)

- Neuer Hintergrund: Blau-Violett-Verlauf mit Lichtflecken und Klangwellen, die sich bei Musik bewegen;
  das unscharfe Cover dahinter ist heller.
- Künstler/Alben A–Z laden jetzt vollständig im Hintergrund (hingen bisher am Scrollen). Rechts daneben eine
  Buchstabenleiste zum Springen; „Zurück“ landet wieder an der letzten Stelle der Liste.
- Linke Seite bei Radio und im Leerlauf weiter unten, Radio hat ein eigenes Symbol.
- Tastenreihe links: alle sechs Tasten passen wieder (linke Seite breiter).

#### RiffBeat 1.1.0 (BETA)

- Neu: „Bühne“ – Vollbild mit drehender Schallplatte (Cover als Etikett) und Lichtring, der das Spektrum der laufenden
  Musik zeigt. Öffnet über die Taste „Bühne“ oben oder von selbst nach 1 Minute ohne Tastendruck. OK = Pause,
  Links/Rechts = Titel, Hoch/Runter/Zurück = zur Auswahl. Der Bildschirmschoner bleibt dabei aus, solange Musik läuft.
- Hintergrund, Wellen und Lichtring übernehmen die Farben des Covers und bewegen sich zur Musik (synchron zum Ton,
  das Tonsignal selbst bleibt unverändert).
- Radio: laufender Song wird angezeigt, wenn der Sender ihn mitschickt.

#### RiffBeat 1.1.1 (BETA)

- Animationen flüssiger: Hintergrund wird klein berechnet und hochgezogen, Schallplatte und Glanz sind fertige Bilder.
- Nebentexte heller (auf farbigem Hintergrund besser lesbar), lange Wörter im Titel werden nicht mehr zerteilt.

### 23. Dezember 2026

#### RiffBeat 1.1.2 (BETA)

- Bühne: Ist die Liste zu Ende (oder ein Titel nicht abspielbar), springt sie zurück zur Auswahl. „Play“ startet eine
  zu Ende gespielte Liste wieder von vorn.
- Schneller zur Bühne: in der Liste (bzw. Buchstabenleiste) die Rechts-Taste, oder OK auf dem laufenden Titel. Der
  laufende Titel ist in der Liste markiert.
- Kleineres Label auf der Schallplatte, wie bei einer echten LP.

#### RiffBeat 1.1.3 (BETA)

- Label auf der Schallplatte noch kleiner (30 % der Platte).
- Play-Taste der Fernbedienung startet eine beendete Liste von vorn statt nur den letzten Titel.
- Radio: Schickt der Sender nur seinen Namen, steht er nicht mehr doppelt da.

#### Pagurus Cloud 1.120.0 (BETA)

- Oberfläche aufgeräumt: Hauptmenü am PC links, am Handy als Leiste unten mit „Mehr“ (in der Pagurus-App oben).
- Geräte: ein Raum (oder die Favoriten) auf einmal statt aller Räume untereinander. „Alle“ zeigt die bisherige Ansicht.
- Automatik: Regeln, Zeitpläne und Szenen haben je eine eigene Seite, daneben Anwesenheit und Scripte.
- Verlauf steht jetzt unter Energie → Messwerte, die Erkennung unter Kameras & Tür → Erkennung, Navidrome, Cast und
  Geräteeinstellungen unter Multimedia → Einrichtung.
- Einstellungen in fünf Gruppen (Allgemein, Geräte, Anzeigen, Dienste, Netzwerk). Die lange Seite „Geräte“ ist aufgeteilt
  in Einbinden & Aufräumen, Shelly, Andere Marken sowie Firmware & Sicherung.
- Musik: Künstler mit einem Album zeigen „1 Album“ statt „1 Alben“.
- Funktionen, Geräte, Regeln und Einstellungen sind unverändert, gespeicherte Adressen (z. B. #en, #vl) gelten weiter.

#### RiffBeat 1.1.4, TV-Apps 1.4.2 (BETA)

- Anmeldung und andere Eingabefelder: Die Pfeiltasten springen jetzt über die Felder, die Tastatur öffnet erst mit OK.
  Hoch/Runter, „Weiter“ und Zurück verlassen die Eingabe. Vorher hing man in den Feldern fest.

#### RiffBeat 1.1.5 (BETA)

- Bühne: Links/Rechts halten spult (wird schneller, je länger man hält, die Zeit steht groß dabei), beim Loslassen
  geht es an der Stelle weiter. Kurz drücken wechselt wie bisher den Titel.

#### RiffBeat 1.1.6 (BETA)

- Format und Bitrate des laufenden Titels auf der Startseite und der Bühne, bei FLAC mit Bittiefe und Abtastrate. Bei
  Radio, soweit der Sender die Bitrate mitschickt.

#### Pagurus Cloud 1.121.0 (BETA)

- Multimedia: Schnittstelle für RiffBeat auf dem Handy (`/api/musik/app/…`): Ziele bedienen, Listen, Cover und der Ton
  selbst (Original oder MP3 128/192/320, mit Spulen). Navidrome muss dafür nicht von außen erreichbar sein.

#### RiffBeat fürs Handy 1.0.0 (BETA)

- Neue Android-App: Musik-Fernbedienung für alle Ziele (Receiver, Google Cast, Netzwerkplayer, Tablets) mit Lautstärke,
  Spulen, Warteschlange, Eingängen und HEOS-Favoriten.
- Das Handy spielt auch selbst: Navidrome und Radio, mit Sperrbildschirm-Steuerung und Android Auto (Bibliothek, Listen,
  Radio, Suche, Sprachbefehl).
- Alben und Wiedergabelisten aufs Handy laden, laufen ohne Netz.
- Unterwegs verschlüsselt über die https-Adresse der Cloud, ohne VPN. Titel werden weit vorausgeladen; nach einem Funkloch lädt die App von selbst weiter.

#### RiffBeat 1.1.7 (BETA)

- „by RiffOS“ unter dem Namen: Startseite, Einstellungen/Anmeldung und Kachel auf dem Fernseher.

#### RiffBeat 1.1.8 (BETA)

- „Einzeltitel A–Z“ (ab Cloud 1.122.0) mit Buchstabenleiste.

#### Pagurus Cloud 1.122.0 (BETA)

- Musik: „Alben A–Z“ und „Neue Alben“ zeigen nur noch vollständige LPs (ab 4 Titeln, bis zu 3 fehlende Titel sind
  erlaubt). Alle übrigen Titel stehen in der Bibliothek unter „Einzeltitel A–Z“. Suche, Künstler, „Oft gehört“ und
  „Zuletzt gehört“ zeigen weiterhin alles. Gilt für RiffBeat (Fernseher und Handy) und die 7"-Fernbedienung.

#### RiffBeat fürs Handy 1.0.1 (BETA)

- „by RiffOS“ klein unter dem Namen in der Kopfzeile, bei der Einrichtung und in den Einstellungen.
- „Einzeltitel A–Z“ (ab Cloud 1.122.0) mit Buchstabenleiste, in Android Auto nach Buchstaben geordnet.

#### Pagurus Cloud 1.123.0 (BETA)

- Anwesenheit: Bluetooth-Geräte lassen sich am gesendeten Namen erkennen. Damit gehen auch Schlüsselfinder für Google
  „Mein Gerät finden“, die ihre Adresse regelmäßig wechseln.
- Neuer Haken „Gegenstand“ (z. B. Schlüsselbund): „da / weg“ mit dem Shelly, der ihn am stärksten hört, auch als Auslöser
  und Bedingung in Regeln. Gegenstände zählen nicht als Person; „alle weg“ und „Haus leer“ bleiben unberührt.
- Shelly-Script `pagurus-anwesenheit` 1.1: sucht aktiv, damit die Namen ankommen. Bestehende Empfänger bekommen es, sobald
  sich die Liste der Bluetooth-Geräte ändert.

#### Pagurus Cloud 1.123.1 (BETA)

- Behoben: Die Trennung in vollständige LPs und Einzeltitel griff nicht, wenn Navidrome sich noch verschobene Dateien
  gemerkt hat („Titelliste unvollständig“).

#### Pagurus Cloud 1.124.0 (BETA)

- Türschloss: „Öffnen“ kann die Türfalle an einem Shelly auslösen statt des Nuki, weil dessen WLAN oft langsam ist. Gilt
  für Wandtafeln, Türspion, Regeln, App und Sprache. Ist abgeschlossen oder der Shelly nicht erreichbar, öffnet das Nuki.

#### Pagurus Cloud 1.125.0 (BETA)

- Türschloss mit Türfalle: Ist abgeschlossen, schließt das Nuki bei „Öffnen“ nur noch auf, danach löst die Türfalle aus.
  Kommt die Bestätigung zu spät (von Hand 90 s, in Regeln kurz nach „Schlossbefehl gilt“), bleibt die Tür zu.

### 24. Dezember 2026

#### TV-Apps 1.5.0 (BETA)

- Beide TV-Apps (Anzeige und Licht & Rollos): neuer Reiter „Klima“ wie in der Cloud. Je Anlage Ein/Aus, Solltemperatur
  mit −/+, Betriebsart, Raum- und Außentemperatur, Leistung und Verbrauch heute. „Mehr“ öffnet Lüfter, Swing, Eco, Turbo,
  Leise und Nacht (nur was die Anlage kann), den Verlauf der letzten 24 Stunden und den Zeitplan mit Schalter je Zeitpunkt.
- Ebenen mit gemeinsamem Wunsch stehen oben im Reiter. Bei Raumregelung gilt −/+ wie in der Cloud für den Raum.
- In der Anzeige-App braucht das Bedienen „Schalten mit OK“ (⚙), sonst ist der Reiter reine Anzeige.
- Behoben: Ausgeschaltete Klimaanlagen zeigten auf der Kachel weiter „Kühlen“ oder „Heizen“ statt „Aus“.

#### RiffOS Musik-Fernbedienung fürs kleine CYD (BETA)

- Neu `pagurus-musik-2432s028`: die Musik-Fernbedienung auf dem Sunton ESP32-2432S028R (2,8", 320×240, ESP32 ohne PSRAM).
  Gleiche Cloud-Anbindung wie das 7"-Display: Ziel wählen, Cover, Titel, Suchlauf, Lautstärke, Favoriten, Radio,
  Bibliothek, Suche und Warteschlange. Listen kommen in Seiten zu 60 Einträgen und ohne Bilder.
- Panel (ILI9341/ST7789) und Touch (XPT2046/CST820) werden erkannt, der Touch lässt sich am Gerät einstellen.
- Kommt mit dem nächsten RiffOS-Release in die Updates; bis dahin wird sie per USB aufgespielt.

#### Pagurus Cloud 1.125.1 (BETA)

- Musik: Lautstärke in 2er-Schritten statt 5 bzw. 7 (Google Cast und Tablets). Der Google-TV-Streamer kennt selbst nur
  15 Stufen; dazwischen senkt die Cloud die Lautstärke des laufenden Streams ab. Spielt dort eine andere App, bleibt es
  bei den Stufen des Geräts.

#### RiffOS Musik-Fernbedienung (BETA)

- Kleines CYD: Cover und Senderlogos werden auf einer microSD-Karte (FAT32, bis 32 GB) gespeichert, wenn eine steckt.
- Der Reiter „Jetzt“ hat eine Note als Symbol statt eines zweiten Play-Zeichens (beide Displays).
- Kommt mit dem nächsten RiffOS-Release in die Updates.

#### Pagurus Cloud 1.126.0 (BETA)

- Radio: Unter dem Sender steht jetzt der laufende Titel mit Interpret. Er kommt aus dem Stream selbst, auf allen Zielen
  (Google Cast, Denon, Netzwerkplayer, Tablets).
- Radio: „Weiter“ und „Zurück“ schalten zum nächsten bzw. vorigen Sender der Liste, am Ende geht es von vorn los.
- Behoben: Nach einem Senderwechsel auf einem Cast-Gerät vergaß die Cloud den Sender und zeigte „Cast“ statt „Radio“. Auch
  nach einem Neustart der Cloud wird der laufende Sender wieder erkannt.
- Durchsichtige Senderlogos bekommen einen sauberen schwarzen Hintergrund.

#### Pagurus Cloud 1.126.1 (BETA)

- Behoben: Lief am Denon-/Marantz-Receiver noch eine Titelliste, holte die Cloud ihn am Titelende vom Fernseher zurück auf
  HEOS. Wird der Receiver auf einen anderen Eingang gestellt oder ausgeschaltet, endet die Wiedergabe jetzt.

#### Pagurus TV 1.6.0 (BETA)

- Tür am Fernseher öffnen: Klingelt es, steht unter dem Kamerabild der Knopf „Tür öffnen“, auch über Netflix oder TV.
  Zweimal OK öffnet, einmal OK allein löst nichts aus, Zurück schließt die Einblendung.
- Geöffnet wird wie am Tablet: über den zugeordneten Türöffner; ist abgeschlossen, schließt vorher das Schloss auf.
- Abschaltbar unter ⚙ → „Tür öffnen beim Klingeln“. „Klingel testen“ zeigt den Knopf, öffnet aber nichts.

### 25. Dezember 2026

#### Pagurus Cloud 1.126.2 (BETA)

- Behoben: Die Raumregelung der Klimaanlagen verlor ihre Bluetooth-Raumfühler („Fühler-Wert zu alt“), wenn die Temperatur
  länger als 30 Minuten gleich blieb, und regelte dann ohne Raumtemperatur. Solange der Fühler gehört wird, gilt sein
  Wert jetzt weiter.
- Behoben: Wer kurz nach einem Regelschritt eine neue Temperatur einstellte, bekam sie nach gut einer Minute
  überschrieben („übernimmt 17 °C von der Fernbedienung“), bei gemeinsamer Ebene für alle Anlagen.

### 27. Dezember 2026

#### RiffBeat fürs Handy 1.0.2 (BETA)

- Updates kommen zuerst vom eigenen Update-Server, GitHub bleibt als Reserve.

#### Pagurus Cloud 1.127.0 (BETA)

- Eigener Update-Server: Die Cloud holt ihre Updates und die Firmware der Geräte zuerst vom eigenen Server. Antwortet er
  nicht oder ist sein Stand älter als ein Tag, nimmt sie wie bisher GitHub.
- Neu in der .env: UPDATE_BASE (Adresse des Update-Servers, „github“ = nur GitHub) und UPDATE_GIT (eigener Spiegel des
  Repos für das Cloud-Update). Anleitung zum Selbstaufsetzen: server/update-server/README.md.

#### Pagurus Cloud 1.128.0 (BETA)

- Neues Plugin „RiffSDR“ (Einstellungen → Plugins) für die gleichnamige App am Fernseher. Es sucht einen guten freien
  Empfänger in der Nähe und wechselt bei Ausfall von selbst zum nächsten.
- Der Ton kommt als MP3 (64 kbit/s), dazu Wasserfall, S-Meter und Stationsnamen aus dem EiBi-Sendeplan. Favoriten liegen in
  der Cloud und gelten für alle Fernseher. Gleichzeitig laufen bis zu vier Empfänger.
- Wird die App verlassen, ist der Platz am Empfänger gleich wieder frei.

#### RiffSDR 1.0.0 (BETA)

- Neue App für Google TV: Kurz-, Mittel- und Langwelle, Amateurfunk und CB (0–30 MHz) live hören. Empfangen wird über
  öffentliche KiwiSDR-Empfänger, die Verbindung hält die Pagurus Cloud.
- Große Frequenz, Stationsname laut Sendeplan, S-Meter, Spektrum und Wasserfall mit Namen über den Trägern.
- Bedienung per Fernbedienung: ◀ ▶ stimmt ab (halten = schneller), OK springt zum nächsten Sender, Zifferntasten geben die
  Frequenz direkt ein, Programm +/− wechselt den Sender. Dazu Betriebsart, Schrittweite, Zoom, Favoriten, Bänder,
  die Liste „Sender“ und die Wahl des Empfängers.
- Braucht das Plugin „RiffSDR“ in der Cloud ab 1.128.0.

#### Pagurus Cloud 1.128.1 (BETA)

- RiffSDR: Bricht die Wasserfall-Verbindung zum Empfänger ab, wird sie neu aufgebaut. Bisher blieb das Bild stehen, während
  der Ton weiterlief.
- RiffSDR: Hat ein Empfänger keinen Wasserfall frei, nimmt die Automatik den nächsten mit Bild.
- RiffSDR: Meldet sich ein Empfänger, schickt aber keinen Ton, geht es nach 5 statt 12 Sekunden zum nächsten.

#### Pagurus Cloud 1.129.0 (BETA)

- **RiffSDR:** Empfänger nach Kontinent und Land auswählen. Das Land kommt aus den Koordinaten des Empfängers
  (`laender.json`, Umrisse aus Natural Earth). In der gewohnten Liste steht das Land jetzt dabei.

#### RiffSDR 1.1.0 (BETA)

- **WebSDR Twente** (Universität Twente, Enschede) als weiterer Empfänger: *Empfänger* → *WebSDR Twente*. Die App zeigt die
  Originalseite mit ihrem Wasserfall und stellt Frequenz, Betriebsart und Zoom mit der Fernbedienung ein. Bis 29160 kHz.
- Der Ton kommt bei Twente direkt am Fernseher an, nicht über die Cloud.
- **Empfänger weltweit:** *Empfänger* → *Nach Land oder Kontinent* zeigt, wo für die eingestellte Frequenz gerade etwas frei
  ist, danach die Empfänger dort, beste zuerst (braucht Cloud 1.129.0).
- Bleibt der Wasserfall eines anderen Empfängers stehen, zeigt die App das an, statt das alte Bild stehen zu lassen.

#### RiffSDR 1.1.1 (BETA)

- **WebSDR Twente:** Der Wasserfall füllt jetzt den ganzen Rahmen, die Skala sitzt am unteren Rand. Die Bedienfelder der Seite
  sind nicht mehr angeschnitten zu sehen.

#### RiffSDR 1.1.2 (BETA)

- **Fehler behoben:** Mit WebSDR Twente stürzte die App beim Start ab, solange das S-Meter der Seite noch leer war.

#### Pagurus Licht & Rollos 1.6.0 (BETA)

- Letzte Version: gibt die Geräteauswahl an RiffControl weiter und öffnet oder installiert RiffControl.

#### RiffControl 2.0.0 (BETA)

- **RiffControl** ersetzt die beiden TV-Apps „Pagurus“ (Anzeige) und „Pagurus Licht & Rollos“. Neuer Name, neues Symbol,
  alles in einer App: Favoriten, Räume, Licht, Rollos, Klima, Übersicht, Temperatur, Kameras, Meldungen und Klingel.
- Kommt als Update der Anzeige-App: Anmeldung, Kameras, Klingel und Freigaben bleiben erhalten.
- Neuer Reiter „Licht“ mit Szenen und Lichtern je Raum. Was dort und unter „Rollos“ steht, legt ⚙ → *Licht & Rollos
  auswählen* fest. Eine eigene Auswahl aus „Licht & Rollos“ wird beim ersten Start übernommen (dafür dort Version 1.6.0).
- Schalten mit OK ist jetzt von Haus aus an. Eine eigene Einstellung bleibt.
- ⚙ → *Alte App „Licht & Rollos“ entfernen* räumt die alte App weg.

#### RiffControl 2.0.1 (BETA)

- **Fehler behoben:** Die App konnte rund 30 Sekunden nach dem Öffnen abstürzen, wenn der Klingel-Dienst schon im
  Hintergrund lief (beobachtet auf einem TCL nach dem Update). Den Fehler hatte schon die Anzeige-App 1.6.0.

#### Pagurus Cloud 1.130.0 (BETA)

- Neues Plugin **RiffCloud**: Zugang der Haupt-App RiffCloud für Handy und Google TV mit **PIN**. Installieren unter
  Einstellungen → Plugins.
- Jedes Gerät wird einmal gekoppelt, mit einem Einmal-Code (Einstellungen → RiffCloud, 10 min gültig) oder mit Benutzer und
  Passwort. Danach genügt die PIN. Die Cloud prüft sie: nach 5 falschen PINs 5 min Pause, nach 10 30 min, nach 15 ist das
  Gerät gesperrt. Eine PIN allein, ohne gekoppeltes Gerät, öffnet nichts.
- Liste der gekoppelten Geräte: umbenennen, neue PIN, sperren, entfernen.
- Meldungen, Widget und Schnellkacheln am Handy laufen auch bei gesperrter App. Sie dürfen melden, schalten und Szenen
  starten, aber keine Tür öffnen und nichts einstellen.
- Die Cloud-Oberfläche lässt sich in der App mit dem Steuerkreuz der Fernbedienung bedienen.

#### Pagurus Cloud 1.131.0 (BETA)

- Neues Plugin **RiffStream** (Einstellungen → Plugins): macht aus einem Ordner mit Videos ein Fernsehprogramm. Jeder
  Unterordner ist ein Sender. Das Programm steht 36 Stunden im Voraus und läuft auf allen Fernsehern gleich.
- Neue Videos kommen von selbst dazu. Serien laufen in der richtigen Reihenfolge, wiederholt wird erst, wenn alles einmal lief.
- Kann ein Fernseher Ton oder Bild einer Datei nicht abspielen (DTS, AVI, MPEG-2 …), wandelt die Cloud beim Abspielen um.
- Übersicht unter Multimedia → RiffStream: Programm, Reihenfolge je Sender, Sender ausblenden, nicht lesbare Dateien.

#### RiffStream 1.0.0 (BETA)

- Neue Google-TV-App **RiffStream**: eigene Videos laufen wie lineares Fernsehen. Einschalten und mitten in der laufenden
  Sendung landen, umschalten mit ▲ ▼, Programm +/− oder Sendernummer.
- Einblendung mit Sendung, Zeiten, Fortschritt und „Danach“, Programmübersicht aller Sender mit OK.
- Anhalten und 30-Sekunden-Sprünge bis zu 5 Stunden zurück, dann „Zurück zu live“.
- Braucht das Plugin „RiffStream“ in der Cloud ab 1.131.0.

#### Pagurus Cloud 1.132.0 (BETA)

- Warmwasser: **Brennerstörung** wird erkannt und gemeldet. Ist der Brenner eingeschaltet, nimmt aber nach der Ölvorwärmung
  keine Leistung auf (normal rund 170 W), kommt nach 5 Minuten eine Meldung der Art „Heizung“, und noch eine, sobald er
  wieder läuft.
- Anzeige in der Warmwasser-Karte und auf den Tablets (Heizung & Bad, Temperatur). Sie bleibt stehen, bis der Brenner
  wieder mit Flamme läuft, auch wenn die Regelung zwischendurch abschaltet.
- Zeit einstellbar unter Warmwasser → Geräte („Brennerstörung melden nach“, 0 = aus).

#### Pagurus Cloud 1.133.0 (BETA)

- Haustür (Nuki): Zeitpläne, Regeln und das Nachholen schließen **nicht mehr ab, solange die Tür offen gemeldet ist**.
  Sie warten bis zu 6 Stunden und schließen ab, sobald die Tür 20 Sekunden zu ist. Dazu kommt eine Meldung.
- Woher „Tür offen“ kommt, ist einstellbar (Karte des Schlosses → ⚙ Türkontakt …): Türsensor des Schlosses, ein anderer
  Tür-/Fensterkontakt oder ein Eingang an einem Shelly, z. B. ein Reed-Kontakt.
- Schließt das Schloss trotzdem bei offener Tür ab, kommt eine Meldung.

#### RiffCloud 2.0.0 (BETA)

- Die Handy-App „Pagurus“ heißt jetzt **RiffCloud** und läuft auch auf Google TV. Kommt als Update, Favoriten, Widget und
  Kacheln bleiben.
- **PIN:** Handy oder Fernseher einmal mit der Cloud koppeln, danach öffnet die PIN die App. Das Passwort der Cloud wird nicht
  mehr gespeichert. Automatische Sperre einstellbar. Braucht Cloud 1.130.0 mit dem Plugin RiffCloud, ohne läuft die
  Handy-App wie bisher.
- **Fernseher:** die ganze Cloud im Vollbild, bedient mit dem Steuerkreuz.
- **Unterwegs:** zusätzlich zum Portal eine eigene https-Adresse, auch mit Vorschalt-Login.
- **Fehler behoben:** Rückfragen der Cloud-Seite (Löschen, Umbenennen …) wurden in der App verschluckt. Hochladen und
  Herunterladen gehen jetzt auch.

### 28. Dezember 2026

#### Pagurus Cloud 1.134.0 (BETA)

- Tablets mit Haussteuerung, Seite Heizung: **Solltemperatur für die Ebene** in einer Karte. Sie gilt für alle Anlagen der
  Ebene, mit Raumtemperatur, Fühlern und Zeitplan. Ein/Aus je Anlage bleibt daneben.
- Dort lassen sich jetzt auch die **Heizgeräte der Räume** einstellen (Konvektor, Steckdose + Temperaturfühler): Soll,
  Ein/Aus und Boost, mit Raumtemperatur und Heizzeit.
- Die Tasten − und + reagieren sofort, gesendet wird kurz nach dem letzten Druck.
- Je Heizgerät einstellbar, ob es auf den Tablets erscheint (Heizgeräte → Geräte → „Auf Tablets“). Heizlüfter mit Script
  (Bad) sind dort ab Werk aus, die Seite Heizung & Bad bleibt unverändert.

#### Pagurus Cloud 1.135.0 (BETA)

- RiffStream: Folgen einer Serie laufen jetzt **hintereinander in der richtigen Reihenfolge** (Staffel, dann Folge), auch wenn
  die Dateien ohne eigenen Ordner direkt im Sender liegen. Neue Folgen reihen sich ein. Neue Auswahl „Serien abwechselnd“.
- RiffStream erkennt Staffel und Folge in mehr Schreibweisen (`S01E02`, `1x02`, `Staffel 1 Folge 2`, `Folge 12`, `Teil 2`, `(2/3)`,
  Staffelordner, Doppelfolgen). Ist eine Folge doppelt da, läuft die mit der höheren Auflösung.
- RiffStream zeigt saubere Titel: ohne Datum, Sender und „http fhd deu TV Ton“ bei Mediathek-Downloads, ohne „German“,
  Auflösung und Release-Kürzel.

#### RiffSDR 1.1.3 (BETA)

- **WebSDR Twente:** Der Wasserfall hält jetzt die volle Rahmenhöhe. War die Seite beim Start langsam, blieb er bisher klein und
  darüber war ein Teil der Homepage zu sehen.
- Fehlen die Sendernamen unter der Twente-Skala, lädt die App sie nach.

#### RiffSDR 1.1.4 (BETA)

- **WebSDR Twente:** Die App stellt den größeren Tonpuffer der Seite ein (0,5 statt 0,125 s). Mit dem kleinen konnte der Ton,
  vor allem über Bluetooth, zurückspringen und sich wie Echo anhören.

### 29. Dezember 2026

#### Pagurus Cloud 1.136.0 (BETA)

- Das Plugin RiffStream heißt jetzt **RiffTV** (Multimedia → RiffTV). Videos direkt im Hauptordner laufen auf dem Sender
  „RiffTV“. Videoordner, Reihenfolge und Einstellungen bleiben, in der `.env` heißt es weiter `RIFFSTREAM`.

#### RiffTV 1.1.0 (BETA)

- **RiffStream heißt jetzt RiffTV:** neuer Name und neues Banner auf dem Fernseher. Die App aktualisiert sich über die
  vorhandene, Anmeldung und Einstellungen bleiben.

#### Bluetooth-Brücke RiffOS 1.40.2 (BETA)

- **Anwesenheit:** hört Anhänger mit fester Adresse, iBeacons und Geräte mit bestimmtem Namen (Schlüsselfinder). Die Liste
  kommt von der Cloud und bleibt nach einem Neustart erhalten. Nur diese Variante, alle anderen bleiben auf 1.40.1.
- **Behoben:** Nach einer aktiven Suche (20 s nach dem Start, „Suchen“) empfing die Brücke bis zum Neustart nichts mehr.
  Kommt 60 s lang gar keine Werbung an, setzt sie die Suche jetzt außerdem selbst neu auf (`scan_restarts` im Status).

#### Pagurus Cloud 1.137.0 (BETA)

- Anwesenheit: Die **Bluetooth-Brücke** (ESP32, `pagurus-ble-esp32`) lässt sich als Bluetooth-Empfänger wählen, wie ein
  Shelly Gen2+. Sie meldet Anhänger, iBeacons und Schlüsselfinder und macht bei „Suchen“ mit. Braucht RiffOS 1.40.2.

#### Pagurus Cloud 1.138.0 (BETA)

- Neues Plugin **Telefon (Anrufbeantworter)** mit Asterisk: Die Cloud meldet sich mit einem SIP-Konto direkt beim Anbieter an
  (Vorlagen für voip2gsm, Telekom, 1&1, Vodafone, sipgate, easybell, FRITZ!Box), spielt die Ansage und nimmt auf.
- Neuer Bereich **Telefon** mit Anrufliste, Aufnahmen zum Anhören und dem Text dazu (Plugin Sprachsteuerung).
- Neue Meldungen „Anrufbeantworter“ und „Verpasster Anruf“. Telegram und E-Mail bekommen die Aufnahme mit.
- Einstellbar: Annehmen nach x Sekunden, Zeitraum mit sofortiger Annahme, unterdrückte Nummern, Verhalten je Rufnummer,
  Ansage als gesprochener Text oder eigene Tondatei.

#### Pagurus Cloud 1.139.0 (BETA)

- Telefon: **Telefonassistent**. Eine künstliche Stimme nimmt an und führt ein freies Gespräch: fragt nach Name, Anliegen
  und Rückruf, antwortet auf Rückfragen und verabschiedet sich. Danach kommt eine Zusammenfassung als Meldung, das ganze
  Gespräch steht unter *Telefon* zum Lesen und Anhören.
- Das Sprachmodell läuft im eigenen Netz (llama.cpp oder jeder Server mit OpenAI-Schnittstelle), Erkennung und Stimme
  ebenso. `cloud/ki/` bringt beides fertig für einen zweiten Rechner mit. Antwortet es nicht, stellt der Assistent feste Fragen.
- Alternativ ohne Sprachmodell: **feste Fragen**, frei einstellbar, jede Antwort einzeln als Text.
- Einstellbar je SIP-Konto: für wen er spricht, Hinweise, Begrüßung, Fragen, Sätze, Pausen und Höchstdauer.
- Der Telefondienst erkennt Sprechpausen jetzt selbst, auch bei Netzen, die in Pausen keinen Ton senden.

#### Pagurus Cloud 1.140.0 (BETA)

- Telefon wird zur **Telefonanlage**: SIP-Konten für IP-Telefone und Softphones anlegen, mit Nebenstelle, Kennwort und fertigen
  Zugangsdaten zum Eintragen. Die Übersicht zeigt, welches Telefon angemeldet ist.
- **Eigene Rufnummern**: welche Telefone bei welcher Nummer klingeln, mit oder ohne Anrufbeantworter danach.
- Telefone rufen sich untereinander an, verbinden weiter und wählen nach draußen. Je Telefon einstellbar: nur intern, Deutschland
  ohne teure Sondernummern oder alles, dazu die Rufnummer, mit der es rausruft.
- Namen bekannter Anrufer erscheinen auf dem Telefondisplay. Die Anrufliste zeigt auch ausgehende und angenommene Anrufe.

### 30. Dezember 2026

#### Pagurus Cloud 1.141.0 (BETA)

- **Raumtemperatur für die App RiffCloud** (ab App 2.1.0): Temperatur je Raum und die Regler dazu, also Ebenen der Raumregelung,
  Raumheizer, Klimaanlagen und Heizkörperregler.
- Zugeordnet wird automatisch nach dem Raum des Temperaturfühlers, sonst nach dem Raum des Geräts. In der App je Regler änderbar.
- Ein stromloser Heizer hält die Anzeige der übrigen nicht mehr auf.

#### Pagurus Cloud 1.142.0 (BETA)

- Neues Plugin **Omada**: Access Points, Switches und Router vom TP-Link-Omada-Controller mit Zustand, Auslastung und Firmware,
  dazu der Internet-Zustand des Routers. Mehrere Controller möglich. Die Cloud liest nur.
- **WLAN je Gerät**: an welchem Access Point ein Gerät hängt und wie gut der Empfang ist, auch beim Bearbeiten eines Geräts und
  als Name des Access Points in der Shelly-Empfangsübersicht.
- Neue Meldung „Netzwerk“, wenn ein Access Point, Switch, der Router oder das Internet ausfällt, und wenn es wieder läuft.
- Anwesenheit nimmt die Handys aus dem Plugin, bei mehreren Standorten nur aus dem gewählten.

#### Pagurus Cloud 1.143.0 (BETA)

- Telefonassistent: **Pausen und Sprechweise einstellbar**. Pause zwischen den Sätzen (Standard 0,6 s), Sprechtempo (Standard
  etwas langsamer) und Stimme, mit *Anhören* vor dem Speichern. Gilt für Begrüßung, Fragen und das freie Gespräch.
- Eigene Pausen im Text: `…` macht 1 Sekunde, `[2]` macht 2 Sekunden.
- Neue Stimme mit besserer Betonung zur Auswahl. Sie braucht länger zum Sprechen, das freie Gespräch antwortet damit später.

#### Pagurus Cloud 1.144.0 (BETA)

- **Omada steuern**: WLAN ein- und ausschalten, Name, Kennwort und Sichtbarkeit ändern, Kanal, Kanalbreite und Sendeleistung
  je Access Point, Access Point, Switch oder Router neu starten, PoE-Ports schalten oder kurz stromlos machen, Geräte sperren
  und freigeben, LEDs aus.
- **In Regeln, Zeitplänen, Szenen und bei Tastern**: WLAN, PoE-Port, Neustart, LEDs und gesperrte Geräte als Ziel, z. B.
  Gäste-WLAN für vier Stunden an oder das Tablet abends sperren.
- Der Zugang im Controller braucht dafür die Rolle Administrator. VLANs und Firewall bleiben im Controller.
- Laufzeit der Omada-Geräte in Tagen statt „28day(s)“.

#### Pagurus Cloud 1.144.1 (BETA)

- Omada: Antwortet der Controller bei WLANs, PoE oder LEDs anders als erwartet, laufen Anzeige, Anwesenheit und Ausfall-Meldungen
  trotzdem weiter, und die Seite zeigt den Grund.

#### Pagurus Cloud 1.144.2 (BETA)

- Omada: WLANs erscheinen auch bei Controllern, die sie nur nach WLAN-Gruppen ausgeben (z. B. 6.3.0).

#### Pagurus Cloud 1.145.0 (BETA)

- Tablet-Seite **Heizung & Bad neu gestaltet**: links das Bad mit Temperaturring, Soll daneben mit großen Tasten, rechts
  Warmwasser mit Kessel, Leitung und Ölverbrauch. Pumpe, Brenner, Lüfter und Fenster erscheinen nur, wenn sie aktiv sind.
- Nachts steht beim Warmwasser „Nacht, nur Frostschutz“ statt eines Solls von 8 °C.

#### Pagurus Cloud 1.146.0 (BETA)

- **Wetterstation auf dem 7"-Display** (neue Firmware `pagurus-wetter-8048s070` für das ESP32-8048S070): große Uhr mit
  Sekunden, Wochentag und Datum, außen und innen Temperatur und Feuchte mit Tendenz, Wettersymbol, Tageswerte,
  Regenwahrscheinlichkeit und Luftdruck-Tendenz.
- Fühler für außen und innen wählt man unter **Einstellungen → Wandtafeln → Wetterstation**. Meldet der Außenfühler nichts,
  zeigt das Display den Wert des Wetterdienstes und schreibt das dazu.

#### RiffCloud 2.1.0 (Handy, BETA)

- **Temperatur für jeden Raum**: unter *Räume* steht bei jedem Raum mit Heizung eine Zeile mit Ist, Soll und − / + in 0,5-°-Schritten
- Neue Seite *Temperaturen* (Thermometer oben rechts) mit allen Räumen auf einen Blick
- Antippen öffnet Ein/Aus, Boost, Zeitplan und die Zuordnung zu Räumen. Die Wohnebene hat einen gemeinsamen Sollwert
- Braucht Cloud 1.141.0

### 31. Dezember 2026

#### Pagurus Cloud 1.147.0 (BETA)

- **RiffCloud, Benutzer ohne Adminrechte**: Benutzer lassen sich direkt unter **Einstellungen → RiffCloud** anlegen, die
  Auswahl zeigt die Rechte (Administrator, Benutzer, Betrachter), und ein gekoppeltes Gerät kann nachträglich einem anderen
  Benutzer zugeordnet werden. Das gilt sofort, ohne neu zu koppeln.
- **Rechte gelten auch über das Portal**: Bisher hatte die App unterwegs über das Portal immer Adminrechte. Ab App 2.1.2 gelten
  die des gekoppelten Benutzers. Ältere Apps können über das Portal weiter schalten, aber nichts mehr einstellen. Am Portal
  selbst ist nichts zu ändern.
- Der erste angelegte Benutzer muss Administrator sein, sonst käme niemand mehr an die Einstellungen.

#### Pagurus Cloud 1.147.1 (BETA)

- Einstellungen: Die Überschriften im Menü (Allgemein, Geräte, Anzeigen, Dienste, Netzwerk) sind größer, farbig und mit einer
  Linie abgesetzt und damit klar von den Menüpunkten zu unterscheiden.

#### Pagurus OS 1.40.1 – neue Varianten pagurus-sp1 und pagurus-sp112-cse (BETA)

- Neues Gerät: **Gosund SP1 v2.3/2.4** (`pagurus-sp1`, ESP8285 mit 1 MB, 16 A) – Steckdose als `switch:0` mit Leistung,
  Spannung, Strom und Energie, Taste und beide LEDs. Wechsel von Tasmota und Updates über den eigenen 1-MB-Loader
  `pagurus-loader-1m-sp1`. Der Flasher erkennt die SP1 an der Tasmota-Vorlage.
- Abgespeckt wie die SP112: keine Aktionen im Gerät und kein Alexa, Regeln und Zeitpläne kommen aus der Cloud.
- Neues Gerät: **Gosund SP112, ältere Ausführung** (`pagurus-sp112-cse`, baugleich BlitzWolf SHP5) mit Messchip CSE7766 –
  Steckdose als `switch:0`, USB-Anschlüsse als `switch:1`. Die bisherige Firmware `pagurus-sp112` ist nur für die v3.4.
- **Gosund SP112 v3.4** (`pagurus-sp112`): Spannung und Strom waren vertauscht, das ist behoben. Spannung und Leistung
  sind ab Werk auf den Spannungsteiler dieser Ausführung abgestimmt.
  Gemessen wird nur die Steckdose: `switch:1` (USB) zeigt keine Leistung mehr statt immer 0 W.
  Die Update-Prüfung über HTTPS führte wegen zu wenig RAM zum Neustart, sie wird jetzt mit einer Meldung abgelehnt.
  Updates laufen über den HTTP-Spiegel der Cloud.
- Release-Skript: SP1 wird beim nächsten Release mitgebaut, die SP112 behält ihren alten Update-Namen.
- Alle anderen Varianten sind unverändert.

#### RiffCloud 2.1.1 (Handy, BETA)

- **Fehler behoben:** Mit einem falschen Portal-Passwort probierte die App unterwegs von allein immer weiter und löste so die
  15-Minuten-Sperre des Portals selbst aus. Jetzt schickt sie ein abgelehntes Passwort nicht noch einmal, sondern zeigt den Fehler,
  bis unter *Mehr* ein neues gespeichert ist. Das Portal bleibt unverändert.

#### RiffCloud 2.1.2 (Handy, BETA)

- **Rechte gelten auch unterwegs über das Portal**: Ein Handy, das als *Benutzer* oder *Betrachter* gekoppelt ist, hat dort jetzt
  dieselben Rechte wie zu Hause. Vorher waren es über das Portal immer Adminrechte.
- Beim Sperren der App endet die Sitzung in der Cloud auch über das Portal sofort.
- Braucht Cloud 1.147.0

## Januar 2027

### 1. Januar 2027

#### Pagurus Cloud 1.148.0 (BETA)

- Klima, Ebene: Eine **von Hand gestellte Temperatur gilt mindestens 4 Stunden**, auch wenn der Zeitplan dazwischen
  umstellen würde. Danach gilt der Wert, der laut Zeitplan inzwischen dran ist.
- Karte der Ebene und Tablets zeigen, bis wann der Wert gilt, mit Timer **+1 h** und „Zum Zeitplan“ (beendet ihn sofort).
- Die 4 Stunden sind je Ebene einstellbar (Klima → Ebene … → „Handwert halten“, 0 = aus).

#### Pagurus Cloud 1.149.0 / RiffSDR 1.2.0 (BETA)

- **Mehr Empfänger:** Neben KiwiSDR (0–30 MHz) gibt es jetzt **OpenWebRX-Empfänger** aus dem Verzeichnis receiverbook.de,
  je nach Standort mit UKW-Rundfunk, Flugfunk, 2 m, Seefunk, 70 cm und PMR. Dazu kommen KiwiSDR, die im bisherigen
  Verzeichnis fehlen. Die Liste zeigt bis zu 300 statt 80 Empfänger je Frequenz.
- **Liste aktualisieren:** neuer Eintrag im Empfängerfenster, mit Uhrzeit des letzten Stands und Anzahl. Ohne Druck lädt
  die Cloud die Verzeichnisse stündlich bzw. täglich.
- **Empfänger umschalten mit einem Druck:** neue Zeile unter dem Wasserfall mit ⏮ voriger, Name (öffnet die Liste),
  ⏭ nächster und „Automatisch“. Die zuletzt gehörten Empfänger stehen oben in der Liste. Ein langsamer Empfänger hält das
  Weiterschalten nicht mehr auf.
- Neue Betriebsart **FM Rundfunk**, neue Bänder über 30 MHz, Rauschsperre für FM, Anzeige in MHz, Eingabe in kHz oder MHz.
  Über 32 MHz sucht „Automatisch“ einen passenden Empfänger in der Nähe. Der Pegel steht dort in dB über dem Rauschen,
  Stationsnamen sind die Lesezeichen des Empfängers.
- OpenWebRX-Empfänger hören immer nur einen Ausschnitt, und den teilen sich alle Hörer. RiffSDR stellt ihn nur um, wenn
  dort sonst niemand zuhört.
- **WebSDR Twente ist entfernt.** War er gewählt, gilt „Automatisch“.

#### Pagurus Cloud 1.150.0 / RiffSDR fürs Handy 1.0.0 (BETA)

- **Neue App RiffSDR fürs Handy** (Android ab 8.0) für das Plugin RiffSDR: Spektrum und Wasserfall, mit dem Finger ziehen zum
  Abstimmen, antippen für einen Sender, mit zwei Fingern zoomen. Dazu S-Meter, Stationsnamen, Betriebsarten, Raster,
  Rauschsperre, Bänder, Empfängerwahl (Automatisch, weiter/zurück, nach Land, Liste aktualisieren) und Sendersuche.
  Die Favoriten sind dieselben wie am Fernseher.
- **Android Auto:** Favoriten, Bänder, „Auf Sendung“ nach Sprache und Empfänger; ⏮ ⏭ schalten in der gewählten Liste weiter.
  Knöpfe für den nächsten Sender auf dem Band, einen anderen Empfänger und Favorit. Sprachbefehl mit Sendername oder Frequenz.
- Der Ton läuft bei gesperrtem Bildschirm weiter. Pause gibt den Platz am Empfänger frei.
- Zu Hause direkt, unterwegs über die https-Adresse der Cloud, ohne VPN. Unterwegs kommt der Wasserfall sparsam
  (halbe Breite, weniger Zeilen), abschaltbar.
- Cloud: Suche über Favoriten, Bänder und Sendeplan, Wasserfall in halber Breite, 6 statt 4 Hörer gleichzeitig.

#### Pagurus Cloud 1.150.1 (BETA)

- RiffSDR: „Automatisch“ wechselt jetzt auch dann zum nächsten Empfänger, wenn einer zwar Ton liefert und sich beim
  Wasserfall meldet, aber kein Bild schickt. Bisher blieb es bei „Wasserfall wird verbunden“.

#### Webseite und RiffCloud: „RiffOS, die lokale Hauszentrale“

- Webseite (riffos-dev/riffos): RiffOS heißt in Seitentitel, Kopfbereich und Suchmaschinentext jetzt „die lokale Hauszentrale“
  statt „lokale IoT- und Steuerungsplattform“; README ebenso
- RiffCloud (Handy und TV): dieselbe Zeile bei PIN-Eingabe, Kopplung, TV-Menü und in den Einstellungen (ab der nächsten
  App-Version)

### 2. Januar 2027

#### Pagurus Cloud 1.151.0 / RiffSDR 1.3.0 (TV) / RiffSDR fürs Handy 1.1.0 (BETA)

- RiffSDR: **Aufnehmen auf den Server.** Der neue Knopf ● am Fernseher und in der Handy-App (auch in Android Auto) speichert den
  Ton als MP3 auf dem Rechner der Cloud, bis zum Stopp oder höchstens 90 Minuten (rund 43 MB), auch wenn die App geschlossen wird.
  Aufgenommen wird, was zu hören ist, also auch nach dem Umstellen. Anhören und löschen in beiden Apps („Aufnahmen“) und in der
  Cloud unter Multimedia → Funkaufnahmen, dort auch herunterladen. Ist auf dem Server weniger als 1 GB frei, wird nicht aufgenommen.
- RiffSDR: **Das gewählte Land bleibt.** Wer unter „Nach Land oder Kontinent“ einen Empfänger wählt, bleibt danach auch mit
  „Automatisch“, mit voriger/nächster Empfänger, bei einem Ausfall und beim Wechsel auf ein anderes Band in diesem Land oder
  Kontinent. Bisher ging es dabei zurück zu einem Empfänger in der Nähe.
- Neu in jeder Länderliste: „Automatisch in …“. Zurück geht es mit „Alle Länder“ im Empfängerfenster.
- **Mittelwelle mit Empfänger in Nord- oder Südamerika:** Die Schrittweite stellt sich von selbst auf 10 kHz, zurück in Europa
  wieder auf 9 kHz, auf anderen Bändern auf 5 kHz. Von Hand gewählte Schrittweiten bleiben bis zum nächsten Wechsel.
  Das Band Mittelwelle reicht jetzt bis 1710 kHz.

#### Pagurus Cloud 1.152.0 / RiffSDR 1.4.0 (TV) / RiffSDR fürs Handy 1.2.0 (BETA)

- RiffSDR: **UKW über das ganze Band.** Die Empfänger übertragen immer nur einen Ausschnitt von meist 2 bis 10 MHz, bisher war am
  Rand Schluss. Jetzt schaltet die Cloud beim Weiterdrehen auf den nächsten Ausschnitt desselben Empfängers, wenn dort niemand
  sonst zuhört. Geht das nicht, sucht sie einen anderen Empfänger, auch hier im gewählten Land. Das gilt ebenso für 2 m, 70 cm usw.
- **Stereo** auf UKW, wenn Empfänger und Sender es hergeben (OpenWebRX+ ab 1.2.129). Der Ton kommt dafür mit 128 statt 64 kbit/s.
- **RDS:** Sendername und laufender Text (Titel, Interpret) stehen unter der Frequenz, am Handy auch auf dem Sperrbildschirm
  und in Android Auto. Erkannte Sender werden im Spektrum beschriftet.
- **DRM** (digitaler Rundfunk auf Kurzwelle) als neue Betriebsart an Empfängern, die es können. Was gerade in DRM sendet, steht mit
  in der Senderliste (Sendeplan des DRM Reception Project, drmrx.org). Ohne lesbares Signal steht dort „noch kein Signal erkannt“.
- „Automatisch“ fragt auf UKW, 2 m und 70 cm mehrere Empfänger gleichzeitig, was dort gerade läuft, und bevorzugt die, die viel
  vom Band und Stereo können. Das spart beim Verbinden oft einige Sekunden.
- Aufnahmen: Länge wird mitgeschrieben, auf UKW und DRM brauchen 90 Minuten rund 86 MB.

#### Pagurus Cloud 1.153.0 / RiffSDR 1.5.0 (TV) / RiffSDR fürs Handy 1.3.0 (BETA)

- RiffSDR: **Empfänger wechseln, im Band bleiben.** Vorheriger/nächster Empfänger behält Frequenz und Betriebsart und geht nur
  noch zu Empfängern, die diese Frequenz auch liefern. Belegte, nicht erreichbare und solche, an denen gerade andere etwas
  anderes hören, werden übersprungen. Bisher gab ein solcher Empfänger seine eigene Frequenz vor und das Band sprang um.
  Kann ein fest gewählter Empfänger die Frequenz nicht liefern, übernimmt ein passender anderer, mit Hinweis.
- Die Empfängerlisten und „Zuletzt“ zeigen beim Wechseln nur Empfänger, die zur eingestellten Frequenz passen.
- Liegt der Sender genau am Rand des Ausschnitts, den ein Empfänger überträgt, nimmt die Cloud diesen nicht mehr (dort ist er taub).
- **Bandbreite einstellbar:** neuer Knopf „Breite“ am Fernseher und in der Handy-App, je Betriebsart gemerkt, zum Beispiel
  3 bis 10 kHz bei AM, 1,2 bis 3,6 kHz bei SSB, 100 bis 800 Hz bei CW und 80 bis 200 kHz auf UKW. Der gewählte Bereich ist im
  Spektrum markiert. „Standard“ stellt den alten Wert wieder her, bei DRM gibt der Sender die Breite vor.
- **Aufnahmen mit Log:** Zu jeder Aufnahme wird mitgeschrieben, wann welcher Sender, welche Frequenz, Betriebsart und welcher
  Empfänger liefen. In beiden Apps und in der Cloud (Multimedia → Funkaufnahmen) lässt sich das Log öffnen und ab jeder Stelle
  abspielen. Die Liste zeigt Datum, Frequenz, Band, Empfänger und Länge, in der Cloud und am Handy mit Suchfeld.
  Am Fernseher öffnet langes OK auf einer Aufnahme das Log. Ältere Aufnahmen haben nur die Angaben vom Start.

#### Pagurus Cloud 1.153.1 (BETA)

- Telefon: **neues SIP-Konto ohne „Fehler 500“.** Beim Anlegen eines Kontos kam die Meldung, obwohl es gespeichert war. Der
  Telefondienst bekam das Konto dadurch erst bei der nächsten Änderung oder nach einem Neustart der Cloud. Jetzt meldet er es
  sofort an. Betroffen war jedes neue Konto, nicht nur das erste.

#### Pagurus Cloud 1.154.0 (BETA)

- Regeln: **Akkustand der Nuki als Auslöser.** Unter *Regeln → Messwert* steht das Schloss jetzt als Fühler „Akku“ zur Wahl.
  Damit schaltet die Cloud z. B. eine Ladesteckdose bei 50 % ein und bei 95 % wieder aus.
