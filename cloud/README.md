# Pagurus Cloud

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.
> Vor Updates eine Sicherung machen; Fehler bitte als Issue melden.

**Teil von RiffOS.**

Kleine Heim-Cloud für Pagurus-OS-Geräte (und Shelly Plus/Pro Gen2/Gen3). Läuft zu Hause als
Docker-Paket. Sie ist **optional**: Die Geräte arbeiten ohne sie genauso, die Cloud liest nur mit.

**Funktionen**
- **Geräte nach Räumen**, Schalten einzeln oder „alle an/aus“ je Raum, Energie und Kosten von heute
- **Wäsche:** Waschmaschine und Trockner mit Fertig-Erkennung – läuft/fertig, Restzeit aus früheren Läufen,
  Energie und Kosten je Lauf, Push „fertig“ und Erinnerung, wenn nicht ausgeräumt wird. Dazu Spülmaschine
  und beliebige Geräte (z. B. Akkuladegerät) mit Fertig-Meldung
- **Kühlgeräte:** Kompressor-Zyklen, Laufanteil, Kosten pro Jahr; Warnung bei Dauerlauf (Tür offen?),
  Stillstand und auffälligem Verbrauch
- **Energie:** Leistungsverlauf 6 h bis 30 Tage mit Spitzenwerten und Zoom, Energie pro Tag/Monat mit Kosten,
  Verbrauch je Gerät, **Grundlast/Standby** mit Kosten pro Jahr, **CSV-Export** für Excel
- **Verlauf:** Messwerte und Zustände langfristig – Leistung, Phasen L1–L3 (3EM), Temperatur, Feuchte, Helligkeit,
  Klima, Rollo-Position, Batterie, Victron, dazu an/aus, Kontakte, Bewegung, Wasser, Rauch, Schloss, Eingänge und
  online/offline. Kurven je Tag/Woche/Monat/Jahr mit Min/Max, mehrere Geräte zum Vergleich, Zoom, CSV-Export.
  Alte Werte werden zu Stundenwerten verdichtet (siehe [Verlauf](#verlauf))
- **Rollos:** eigene Rubrik mit allen Rollläden/Rollos nach Räumen – Auf/Stopp/Zu, Position in %, ganzer Raum
  oder alle auf einmal, Szenen mit Rollos, welche Beschattung gerade hält, nächster Zeitplan, Fehler (Hindernis,
  Überlast …), Kalibrieren
- **Beschattung:** Rollläden nach Sonnenstand und Temperatur – je Fassade Himmelsrichtung und Sonnenhöhe,
  Temperatur von Fühlern (Shelly H&T, Add-on …) oder Wetter (Open-Meteo, ohne Schlüssel), optional Innentemperatur,
  Höchstwert-Vorhersage und Sonneneinstrahlung, Verzögerung, Zeitfenster, Frostschutz. Fährt nur nach unten,
  öffnet danach nur, wenn der Rollladen noch dort steht, und lässt von Hand bewegte Rollläden in Ruhe
- **Nuki Smart Lock über MQTT:** Zustand, Tür, Batterie, letzte Aktion (wer, womit), Abschließen/Aufschließen/
  Öffnen/Lock 'n' Go, Meldungen (Motor blockiert, Batterie, Türsensor manipuliert), Regel-Ereignisse
- **Shelly Wall Display mit ShellyElevate:** Relais, Wandtaster-Eingang, Tasten, Temperatur, Feuchte, Helligkeit,
  Bildschirm (wecken, schlafen, Helligkeit, Nachtmodus, neu laden) – statt der Shelly-Firmware, Anzeige = Cloud-Dashboard
- **FRITZ!DECT über die FRITZ!Box:** Steckdosen, Heizkörperregler, Lampen und Fühler als eigene Geräte –
  schalten, Leistung/Energie, Solltemperatur, in Regeln, Szenen, Zeitplänen und über Matter
- **WiZ-Lampen und -Steckdosen:** lokal per WLAN (UDP 38899), ohne WiZ-Cloud – Suche im Netz (auch über VLANs),
  an/aus, Helligkeit, Farbe, Weißton, Szenen, Leistung (Stecker mit Messung), in Regeln, Szenen, Zeitplänen und über Matter
- **Zigbee (Add-on):** Zigbee2MQTT als eigener Container am Broker der Cloud, Koordinator per USB oder Netz
  (SLZB-06 …). Fühler, Fensterkontakte, Bewegungs-, Wasser- und Rauchmelder, Funktaster, Lampen, Steckdosen mit
  Messung, Rollos und Heizkörperthermostate werden Cloud-Geräte – Anlernen aus der Cloud, Regeln, Szenen, Matter
- **Victron per Bluetooth:** Instant Readout wie in VictronConnect (MPPT, SmartShunt, Orion, Phoenix, Multi …),
  Shelly Gen2+ als Empfänger, lokal ohne GX
- **Klima-Raumregelung:** Solltemperatur am Innengerät nach externem Raumfühler (BLU, H&T, Wall Display,
  DHT22 am Gerät, Mittelwert mehrerer) nachführen – das Gerät misst unter der Decke zu warm; PI-Regler lernt die
  Abweichung, schaltet bei Erreichen ab, übernimmt Werte von der Fernbedienung; mehrere Anlagen auf einer Ebene
  teilen sich die Fühler
- **Parallel zur Shelly Cloud:** Shelly Gen2/Gen3/Gen4 mit Original-Firmware im Netz suchen und mit einem Klick
  verbinden – App, Szenen und Shelly Cloud laufen weiter
- **Immer der schnellste Weg:** zu jedem Shelly Gen2+ hält die Cloud einen **WebSocket** offen (Meldungen und Tasten
  sofort, Befehle direkt, ohne MQTT-Einrichtung). Fällt er aus, übernehmen MQTT und zuletzt HTTP – automatisch.
  Geräte in anderen Netzen/VLANs verbinden sich auf Wunsch selbst mit der Cloud (ausgehender WebSocket)
- **Hinter einem Shelly-Range-Extender:** Geräte im WLAN eines anderen Shelly (192.168.33.x …) sind nur über die
  Portweiterleitung des Extenders erreichbar. Die Cloud fragt alle 5 Minuten `WiFi.ListAPClients` ab, „Gerät öffnen“
  führt dann auf `http://<IP des Extenders>:<Port>/`. Am besten verbinden sich solche Geräte per ausgehendem
  WebSocket mit der Cloud. `APCLIENTS=0` schaltet die Abfrage ab
- **Automatik:** Zeitpläne (Uhrzeit oder Sonnenauf-/untergang ± Minuten, Wochentage, Gerät oder Raum) und
  **Regeln** (Wenn Leistung/Schalter/Ereignis/offline/fertig/URL-Aufruf → schalten, verzögert, automatisch
  wieder aus, Push), mit Zeitfenster; Rollläden: öffnen, schließen oder auf Position; Dimmer und Lampen:
  einschalten mit Helligkeit in %, auf Wunsch sanft ein- oder ausdimmen über einstellbare Minuten
- **Heizung:** Warmwasser (Ölkessel mit Shelly-Logik-Script), Zirkulationspumpe und Raumheizer (Heizlüfter,
  Konvektor) mit Live-Werten, Boost und allen Einstellungen; Warmwasser-Verlauf mit Brennerstarts und Öl je Tag; erkennt Duschen und Baden am Speicherabfall und zeigt ein Wochenprofil;
  Meldung bei Störung. Die Regelung bleibt auf den Shellys
- **Scripte:** Shelly-Scripte aller Gen2+-Geräte mit Version anzeigen, in der Cloud bearbeiten und übertragen,
  mit Sicherung der vorigen Fassung und Bibliothek zum Verteilen auf mehrere Geräte
- **Kameras und Klingel:** Reolink-Kameras mit Standbild, Livebild und Bewegungserkennung (Person, Fahrzeug,
  Tier) als Ereignis für Regeln und Push mit Bild; Klingel über einen Shelly-Eingang oder URL-Aufruf mit Bild der
  Haustür-Kamera, Einblendung auf dem Fernseher (Pagurus-TV-App). Außerdem **beliebige Kameras** per Standbild-URL,
  MJPEG oder RTSP (z. B. ESP32-CAM)
- **Erkennung in Kamerabildern** (lokal, nur CPU): **Gesichter** (Personen einlernen), **QR-Codes** und
  **Kennzeichen** – als Ereignis für Regeln (z. B. Türfalle öffnen), per MQTT und als Push mit Bild
- **Benachrichtigungen** an mehrere Empfänger über **Telegram**, **ntfy**, **E-Mail** und die **Pagurus-App** –
  je Empfänger eigene Meldungsarten und Ruhezeit, Kamerabild bei Klingel/Kamera/Regeln, feste Meldungen für
  Tür/Fenster lange offen und Wasseralarm
- **Firmware-Übersicht** mit Update einzeln oder für alle Geräte. Pagurus-Geräte laden das Update dabei per HTTP
  von der Cloud (Firmware-Spiegel `/fw/`, Dateien von GitHub mit SHA-256-Prüfung) – Geräte mit wenig freiem RAM
  schaffen das HTTPS-Update direkt von GitHub oft nicht.
- **Sicherung** der Geräte-Einstellungen (nachts automatisch) und Zurückspielen, auch auf ein Ersatzgerät
- **Benutzer** mit Rollen (Administrator, Benutzer, Betrachter)
- **Handy:** als App auf dem Startbildschirm (PWA)
- **Matter-Bridge:** alle Geräte lokal in Alexa, Google Home und Apple Home (QR-Code in den Einstellungen)
- **Selbst-Update** aus diesem Repo

![Wäsche](../docs/img/cloud-waesche.png)

```
Pagurus-Geräte ──MQTT (Gen2-Format)──►  Mosquitto :1883  ◄──►  Pagurus Cloud :8080  ──► Browser
Shelly Gen2+   ◄──WebSocket ws://<IP>/rpc──────────────────────►  (schnellster Weg)
               ──ausgehender WebSocket /shelly/ws/<Schlüssel>──►  (über VLAN-Grenzen)
```

## Installation unter Linux (Debian, Ubuntu, Linux Mint, Raspberry Pi OS)

Ein Befehl – lädt die Cloud nach `/opt/pagurus`, fragt Passwörter ab und richtet alles ein:

```bash
curl -fsSL https://raw.githubusercontent.com/riffos-dev/pagurus/main/cloud/install.sh | sudo bash
```

Zur Wahl stehen zwei Arten:
- **mit Docker** (Standard): Mosquitto, Cloud, Matter-Bridge und Updater als Container – Docker wird bei Bedarf
  aus der offiziellen Paketquelle installiert (auch auf Mint/LMDE)
- **ohne Docker** (`--native`): Python-venv + systemd-Dienste `pagurus-cloud`, `pagurus-matter`,
  `pagurus-cloud-updater`, Mosquitto aus der Distribution. Für die Matter-Bridge kommt Node.js 22 von NodeSource
  dazu (`--no-matter` lässt sie weg). Braucht Python ≥ 3.10 (Debian 12, Ubuntu 22.04, Mint 21 oder neuer)

Bei der Installation wählt das Skript die **Plugins** (siehe unten): eine Liste zum An- und Abwählen, Vorauswahl
Matter-Bridge und Verlauf. Ohne Rückfrage: `--plugins matter,history,vision` (oder `alle`/`keine`).

Weitere Optionen: `--demo` (simulierte Demo-Geräte), `--yes` (ohne Rückfragen; Werte aus
`CLOUD_PASSWORD`, `MQTT_USER`, `MQTT_PASS`, `PUBLIC_BROKER`, `WEB_PORT`), `--dir PFAD`. Beispiel:

```bash
curl -fsSL https://raw.githubusercontent.com/riffos-dev/pagurus/main/cloud/install.sh | sudo bash -s -- --native --demo
```

Danach gibt es den Befehl `pagurus-cloud`: `status`, `logs`, `update`, `restart`, `plugins`, `uninstall`
(`uninstall --purge` löscht auch Daten und `.env`). Einstellungen stehen in `/opt/pagurus/cloud/.env`, die Daten
in `/opt/pagurus/cloud/data`. Der Update-Knopf in der Oberfläche funktioniert in beiden Arten. Ist `ufw` aktiv,
gibt das Skript die Ports 8080/tcp, 1883/tcp, 5540/udp und 5353/udp frei.

**Eigener Rechner von Grund auf:** [debian/](debian/README.md) baut einen USB-Stick, der Debian und danach die Cloud
ohne Rückfragen installiert (Mini-PC, Thin Client, Signage-Player).

**Proxmox:** Debian-12-LXC (1 CPU, 1 GB RAM, 8 GB Disk). Für Docker im LXC unter *Optionen → Features*
**Nesting** einschalten – oder `--native` nehmen, dann geht es ohne Nesting.

Von Hand mit Docker geht es weiterhin: `git clone …`, `cd cloud`, `cp .env.example .env`, `.env` anpassen,
`docker compose up -d --build`.

Weboberfläche: `http://<IP>:8080`

## Windows (zum Ausprobieren und Vorführen)

Ohne Docker, ohne Installation von Python: unter [Releases](https://github.com/riffos-dev/pagurus/releases)
(`cloud-<Version>`) gibt es `pagurus-cloud-setup-<Version>.exe` (Installer ohne Adminrechte) und das portable
`pagurus-cloud-windows-<Version>.zip`. Mit dabei: eingebettetes Python, Mosquitto als MQTT-Broker und ein
**Demo-Modus** mit 8 simulierten Geräten (Lampen, Dimmer, Rollladen, Kühlschrank, Waschmaschine mit Waschgängen,
Steckdose, Temperaturfühler) samt einer Woche Verlauf. Beim ersten Start fragt das Fenster nach Passwort und
Demo; echte Geräte lassen sich zusätzlich verbinden (Broker-Zugang steht im Fenster). Nicht dabei: Matter-Bridge und
Selbst-Update. Gebaut wird das Paket von GitHub Actions (`cloud/windows/build.py`, Workflow *Cloud Windows*),
inklusive Starttest auf Windows.

Den Demo-Modus gibt es auch unter Linux: `DEMO=1` in der `.env` (bzw. `install.sh --demo`).

Plugins unter Windows: nur die ohne eigenen Dienst (WiZ, Denon/Marantz, MeshCore, FRITZ!DECT, Victron, Anwesenheit, Verlauf).
Das Setup fragt sie bei der Erstinstallation ab; danach *Einstellungen → Plugins*, die Cloud startet dabei neu.

## Plugins (Grundversion + Erweiterungen)

Die **Grundversion** enthält Geräte (Pagurus OS, Shelly Gen1/Gen2+), Räume, Rollos, Beschattung, Klima, Automatik
(Zeitpläne, Regeln, Szenen), Energie, Wäsche & Co., Kameras und Klingel, Wandtafeln, Benachrichtigungen, Firmware,
Sicherungen, Benutzer und Fernzugang. Alles Weitere ist ein **Plugin** – installieren und löschen unter
*Einstellungen → Plugins*, bei der Installation schon auswählbar (`install.sh`, Windows-Setup):

| Plugin | Art | Platz | Docker | ohne Docker | Windows |
|---|---|---|---|---|---|
| Matter-Bridge (`MATTER`) | Dienst `matter` | ≈ 540 MB | ✓ | ✓ | – |
| Sprachsteuerung (`VOICE`) | Dienst `voice`, Profil `voice` | 1–2 GB mit Modellen | ✓ | ✓ | – |
| Erkennung in Kamerabildern (`VISION`) | Bibliotheken im Cloud-Image | ≈ 470 MB | ✓ | ✓ | – |
| Zigbee (`ZIGBEE`) | Dienst `zigbee`, `docker-compose.zigbee.yml` | ≈ 200 MB | ✓ | – | – |
| Tuya-BLE-Gateway (`TUYA`) | Bibliotheken im Cloud-Image | ≈ 40 MB | ✓ | ✓ | – |
| Funkfühler 433/868 MHz (`RTL433`) | rtl_433 im Cloud-Image | ≈ 5 MB | ✓ | ✓ | – |
| RiffSDR (`RIFFSDR`, Kurzwelle für die TV-App) | Bibliotheken im Cloud-Image | ≈ 5 MB | ✓ | ✓ | – |
| RiffTV (`RIFFSTREAM`, Videos als Fernsehprogramm, TV-App) | ffmpeg im Cloud-Image, `docker-compose.riffstream.yml` | ≈ 400 MB | ✓ | ✓ | – |
| RiffCloud (`RIFFCLOUD`, Haupt-App für Handy und Google TV mit PIN) | Funktion | – | ✓ | ✓ | ✓ |
| WiZ (`WIZ`), Denon/Marantz (`DENON`), FRITZ!DECT (`FRITZ`), Victron (`VICTRON`) | Funktion | – | ✓ | ✓ | ✓ |
| Omada (`OMADA`, Access Points, WLAN-Empfang, Ausfall-Meldung) | Funktion | – | ✓ | ✓ | ✓ |
| MeshCore-Proxy (`MESHCORE`, Companion-Knoten per TCP) | Funktion | – | ✓ | ✓ | ✓ |
| DHCP + DNS (`DHCP`) | Dienst `dhcp`, `docker-compose.dhcp.yml` | ≈ 60 MB | ✓ | ✓ | – |
| Werbefilter im DNS (`DNSFILTER`, braucht DHCP + DNS) | Funktion | ≈ 5–10 MB Listen | ✓ | ✓ | – |
| Drucker-Warteschlange (`DRUCKER`, CUPS, AirPrint) | Dienst `drucker` | ≈ 330 MB | ✓ | – | – |
| Telefon (`TELEFON`, Anrufbeantworter mit Asterisk) | Dienst `telefon`, `docker-compose.telefon.yml` | ≈ 90 MB | ✓ | – | – |
| Anwesenheit (`ANWESENHEIT`), Verlauf (`HISTORY`) | Funktion | – | ✓ | ✓ | ✓ |
| Eigener Push-Server ntfy (`NTFY`) | Dienst `ntfy`, Profil `ntfy` | ≈ 40 MB | ✓ | – | – |

**Wie es geht:** Die Cloud legt einen Auftrag `data/plugins.request` an, der **Updater** (Docker: Container
`pagurus-cloud-updater`, ohne Docker: Dienst `pagurus-cloud-updater`) setzt den Schalter in der `.env`, ergänzt
`COMPOSE_FILE`/`COMPOSE_PROFILES`, baut das Cloud-Image neu bzw. baut/startet den Dienst und startet die Cloud neu.
Löschen stoppt den Dienst, entfernt sein Image bzw. die Bibliotheken und blendet alles in der Oberfläche aus;
Einstellungen bleiben, auf Wunsch werden auch die Daten des Plugins gelöscht (`data/vision`, `data/voice`,
`data/zigbee`, `data/net`, `data/net/filter…`, `data/matter`, `data/history.db`). Geht etwas schief, kommt die alte `.env` zurück
(`.env.vor-plugin`), die Cloud läuft weiter wie vorher. Protokoll: `data/plugins.log`, auch in der Oberfläche.

**Bestehende Installationen bleiben, wie sie sind:** Fehlt ein Schalter in der `.env`, gilt der bisherige Standard
(an: Matter, Erkennung, Funkfühler, WiZ, Denon, MeshCore (verbindet erst nach Einrichtung), FRITZ!DECT, Victron, Anwesenheit, Verlauf, Werbefilter mit DHCP;
aus: Sprache, Zigbee, Tuya, RiffSDR, RiffTV, RiffCloud, Omada, DHCP, Drucker, ntfy). Erst ein Klick auf *Löschen* nimmt etwas weg. Matter ist abschaltbar über `MATTER=0`
(`scale: 0` in `docker-compose.yml`), ohne Docker über den Dienst `pagurus-matter`.

## RiffTV

Hieß bis Cloud 1.135.0 „RiffStream“. Schalter, Dateien und Ordner heißen weiter `riffstream`.

Videos aus einem Ordner laufen als **lineares Fernsehprogramm** in der Google-TV-App RiffTV. Installieren unter
*Einstellungen → Plugins*, dort auch den Ordner angeben. Übersicht und Reihenfolge: *Multimedia → RiffTV*.

- **Jeder Unterordner ist ein Sender.** Videos direkt im Hauptordner laufen auf dem Sender „RiffTV“. Eine Nummer vorn
  (`1 Filme`, `2 Serien`) legt die Reihenfolge fest und erscheint nicht im Namen.
- Das Programm steht 36 Stunden im Voraus fest und läuft nach der Uhr weiter. Alle Fernseher zeigen dasselbe.
- Neue Videos nimmt die Cloud nach 1 bis 5 Minuten auf, sobald sie fertig kopiert sind; die laufende Sendung bleibt.
- **Serien am Stück** (Standard): Folgen einer Serie laufen hintereinander, nach Staffel und Folge, der Rest wird gemischt.
  Sonst *Serien abwechselnd*, *nach Name* oder *Zufall*. Wiederholt wird erst, wenn alles einmal lief.
- Serien erkennt die Cloud am Namen: `Serie S01E02 Titel`, `1x02`, `Staffel 1 Folge 2`, `Folge 12`, `Teil 2`, `(2/3)` oder
  am Ordner (`Serie/Staffel 1/02 Titel`). Gleiche Folge doppelt vorhanden: es läuft die mit der höheren Auflösung.
- Angezeigt wird der Titel ohne Datum, Sender, Auflösung und andere Technik, auch bei Downloads aus der Mediathek.
- Die Datei geht unverändert an den Fernseher. Nur wenn er Ton oder Bild nicht abspielen kann (DTS, AVI, MPEG-2 …), wandelt
  ffmpeg während des Abspielens um: Ton nebenbei, Bild mit höchstens 720p und zwei Fernsehern gleichzeitig.
- Der Videoordner wird nur gelesen.

## Verlauf

*Energie → Messwerte*: Gerät wählen, Messwerte und Zustände anklicken (bis zu 12, auch von mehreren Geräten – Haken
„vergleichen“ behält beim Gerätewechsel die bisherigen), Zeitraum Tag/Woche/Monat/Jahr, mit ‹ › blättern, mit der
Maus einen Bereich zum Vergrößern ziehen. Linie = Mittelwert, Fläche = kleinster bis größter Wert. Zustände
(an/aus, Kontakt offen, Bewegung, Schloss …) erscheinen als Zeitleiste, grau = Gerät war nicht erreichbar. Unter
der Grafik stehen Minimum, Maximum und Mittel mit Zeitpunkt, bei Leistung die Energie und Kosten des Zeitraums,
bei Schaltern die Einschaltdauer. **Als CSV** gibt den gewählten Zeitraum für Excel aus (Semikolon, Komma als
Dezimalzeichen). Auf jeder Gerätekarte führt „Verlauf“ direkt dorthin.

So wird gespeichert (eigene Datei `data/history.db`, unabhängig von `cloud.db`):
- Jede Minute wird der aktuelle Wert jeder Reihe abgetastet – der zuletzt gemeldete gilt, bis ein neuer kommt,
  solange das Gerät erreichbar ist (Batteriefühler höchstens 6 h). Das Mittel ist dadurch zeitgewichtet, bei
  Leistung ergibt sich daraus die Energie. Kleinster und größter Wert kommen aus allen Meldungen.
- **5-Minuten-Werte** (Standard 30 Tage), danach bleiben nur **Stundenwerte** (Standard unbegrenzt). Die Jahresansicht
  fasst sie zu Tagen zusammen.
- **Zustände** nur als Wechsel mit Zeitstempel (Standard unbegrenzt).
- Beim ersten Start wird der vorhandene Leistungsverlauf (31 Tage) und das Klima-Protokoll übernommen.

Unter *Verlauf → Aufzeichnung* (Administrator): Aufzeichnung an/aus, was aufgezeichnet wird (Leistung, Phasen,
Spannung/Strom der Steckdosen, Fühler, Klima, Rollo, Batterie, Victron, Elektronik-Temperatur, Zustände,
Erreichbarkeit), Aufbewahrung, Größe der Datei, einzelne Werte oder alles löschen. Grob 60 Bytes je Wert: 60 Reihen
brauchen etwa 35 MB für 30 Tage 5-Minuten-Werte und etwa 35 MB pro Jahr Stundenwerte. `HISTORY=0` in der `.env`
schaltet das Modul ganz ab. Verbrauch in kWh je Tag/Monat steht weiter unter *Energie → Verbrauch*.

API: `GET /api/history/series`, `GET /api/history/data?ids=1,2&kind=day|week|month|year&date=JJJJ-MM-TT`
(oder `start`/`end` als Unix-Zeit), `GET /api/history/export.csv?…` mit denselben Angaben.

## Geräte verbinden

**Pagurus OS** (ab 1.12.0): Geräteoberfläche → *System* → *Cloud / MQTT*
- Haken „MQTT einschalten“
- Server: `<IP-des-Containers>:1883`
- Benutzer/Passwort: `MQTT_USER` / `MQTT_PASS` aus der `.env`
- Topic-Präfix leer lassen (= Geräte-ID)

**Shelly Gen2/Gen3/Gen4 mit Original-Firmware** (Plus, Pro, Gen3, Gen4 – auch neben der Shelly Cloud):
am einfachsten in der Cloud unter *Einstellungen → Shelly → Gen2+ anbinden* das Netz durchsuchen und
„Verbinden“ klicken. Die Cloud verbindet sich danach per WebSocket mit dem Gerät (siehe *Verbindungswege*) und
trägt sich – Haken *MQTT als Reserveweg*, Standard an – zusätzlich als MQTT-Server ein (bei Gerätepasswort dieses
angeben; dann startet das Gerät kurz neu). Shelly-App und Shelly Cloud laufen weiter – nur ein anderer
MQTT-Server geht verloren (ein Gerät kann nur einen), darauf weist die Cloud vorher hin. Ohne den MQTT-Haken bleibt
das Gerät unverändert und hängt nur per WebSocket (bzw. HTTP) an der Cloud.

Von Hand geht es auch: *Einstellungen → MQTT*, gleicher Server und Zugang, Client-ID und Präfix = Geräte-ID,
„RPC status notifications over MQTT“ und „Generic status update over MQTT“ einschalten.

**Shelly Door/Window 2 und H&T (Gen1, Original-Firmware)** als Temperatur- und Helligkeitsfühler bzw.
Temperatur-/Feuchtefühler: Taster am Gerät kurz drücken (dann bleibt es einige Minuten wach), sofort unter
*Einstellungen → Shelly → Gen2+ anbinden* suchen und „Verbinden“. Die Cloud schaltet am Gerät MQTT ein
(Server, Zugang, ID) – bei Gen1 geht dabei die Shelly Cloud aus. Übernommen werden nur Temperatur,
Helligkeit (Lux), Feuchte und Batterie; Kontakt, Neigung und Vibration werden ignoriert. Die Fühler stehen
dann unter *Beschattung → Fühler* und als Temperaturquelle in den Beschattungsregeln.

Von Hand: Geräteoberfläche → *Internet & Security → Advanced – Developer Settings* → MQTT einschalten,
Server `<IP>:1883`, Benutzer/Passwort aus der `.env`, Client-ID unverändert lassen.

### Verbindungswege (WebSocket, MQTT, HTTP)

Zu einem Shelly Gen2+ gibt es bis zu vier Wege. Die Cloud nimmt für jeden Befehl den schnellsten, der gerade steht,
und hört auf allen gleichzeitig mit:

1. **WebSocket zum Gerät** (`ws://<IP>/rpc`): Die Cloud hält zu jedem Shelly Gen2+ mit bekannter IP eine Verbindung
   offen – ohne Einrichtung am Gerät, ohne Neustart. Zustände (`NotifyStatus`) und Ereignisse (`NotifyEvent`:
   Tasten, BLU, Scripte) kommen sofort, Befehle gehen direkt ohne Broker. Mit Gerätepasswort meldet sich die Cloud
   per Digest (SHA-256) an; das Passwort steht unter *Einstellungen → Shelly → Verbindungswege* (gemeinsam für alle
   oder je Gerät, beim Einbinden eingegebene Passwörter werden übernommen).
2. **Ausgehender WebSocket**: Das Gerät verbindet sich selbst mit der Cloud (`ws://<Cloud>:<Port>/shelly/ws/<Schlüssel>`,
   Shelly-Einstellung *Outbound Websocket*). Geht über VLAN-, NAT- und Firewall-Grenzen, weil keine Verbindung zum
   Gerät aufgebaut werden muss. Einrichten je Gerät (*ausgehend ein*) oder *Ausgehend bei allen Shellys einrichten*
   (Gerät startet kurz neu); ein Ziel eines anderen Systems (z. B. Home Assistant) ersetzt die Cloud nur nach Rückfrage.
   *Neuer Schlüssel* macht alte Adressen ungültig.
3. **MQTT** über den Broker wie bisher – für RiffOS-Geräte der Hauptweg.
4. **HTTP** (`/rpc`): letzter Weg für Befehle. Geräte, die gerade weder per WebSocket noch per MQTT melden, fragt die
   Cloud per HTTP ab (Standard alle 15 s, einstellbar, 0 = aus).

Reihenfolge bei Befehlen: WebSocket → MQTT → HTTP. Der nächste Weg kommt nur dran, wenn der Befehl sicher nicht
angekommen ist (keine Verbindung, Anmeldung abgelehnt) – nach einer Zeitüberschreitung nicht, sonst würde
„Umschalten“ doppelt ausgeführt. Dasselbe Ereignis über WebSocket und MQTT zählt nur einmal (Regeln laufen nicht
doppelt). Fällt nur MQTT aus, bleibt ein Gerät mit WebSocket online; fällt der WebSocket aus, prüft die Cloud per
HTTP, bevor sie „offline“ meldet.

Je Gerät einstellbar: *Automatisch* (Standard), *MQTT statt WebSocket* (kein eingehender WebSocket) oder *Nur HTTP*.
Die Tabelle zeigt je Gerät den Weg, über den es gerade meldet, den Zustand des WebSockets (verbunden, Passwort fehlt,
nicht unterstützt …) und MQTT. Im Gerätedialog steht der Weg unter *Verbindung*. Schlafende Batteriegeräte
(H&T, Rauchmelder) bekommen keinen eingehenden WebSocket. RiffOS-Geräte bleiben bei MQTT mit HTTP als Reserve, bis
ihre Firmware `/rpc` per WebSocket anbietet. `SHELLY_WS=0` in der `.env` schaltet WebSocket und HTTP-Abfrage ab
(dann wie bis 1.81).

Damit die Werte regelmäßig kommen, am Door/Window 2 unter *Settings* eine **Aufwachzeit** einstellen
(z. B. 30–60 min) – sonst meldet er nur bei Öffnen/Schließen. Die Beschattung nimmt Fühlerwerte bis 6 h
Alter; längere Abstände gelten als „Fühler-Wert zu alt“. Jede Meldung kostet Batterie.

**Shelly BLU (Bluetooth)** über Gen2+/Gen3-Shellys als Gateway, ohne Shelly Cloud: Die BLU-Geräte müssen
auf dem Shelly selbst angelegt sein (Shelly-App bzw. Geräteoberfläche → *Bluetooth / BTHome-Geräte* →
Gerät hinzufügen), und der Shelly muss an der Cloud hängen (WebSocket oder MQTT). Die Cloud liest die Zuordnung einmal
vom Shelly und legt jedes BLU-Gerät als eigenes Gerät `blu-<adresse>` an – hören es mehrere Shellys, bleibt
es eines. Übernommen werden Temperatur, Feuchte, Helligkeit (auch für die Beschattung), Fenster/Tür,
Bewegung, Neigung, Wasser, Batterie und Tasten. Für Regeln („Ereignis am Gerät“): `open` / `closed`,
`motion` / `no_motion`, `single_push` / `double_push` / `triple_push` / `long_push`, bei mehreren Tasten
`button:2.single_push`. Taster (Button1, RC Button 4, Wall Switch 4) haben an der Karte *Taster …* (je Taste
kurz/doppelt/lang → Gerät oder Szene). Tasten-Ereignisse kommen ab Shelly-Firmware 1.6 vom BLU-Gerät
(`bthomedevice`), ältere über `bthomesensor` (obj 58) – beides geht. Ein Taster sendet nur beim Drücken;
„zuletzt empfangen“ ist der Empfangszeitpunkt laut Gateway, nicht der Zeitpunkt, an dem der Shelly alte Werte
nach dem Neuverbinden erneut schickt.

**Rauchmelder (Shelly Plus Smoke, Original-Firmware)** bleiben bei Shelly-Firmware und Shelly Cloud, die Cloud
hängt sich nur per MQTT dazu. Der Melder schläft fast immer: Taste **3× kurz** drücken (Einrichtungsmodus, 2 min wach,
grüne LED blinkt schnell), sofort unter *Einstellungen → Shelly → Gen2+ anbinden* die IP suchen und „Verbinden“
(die bisherige Konfiguration landet vorher unter *Sicherungen*).
Danach meldet er sich alle 24 h (bzw. `sys.wakeup_period`), bei Rauch und beim Probealarm (Taste 3 s). Das Abmelden
zum Schlafen ist kein Ausfall; erst wenn er seinen Rhythmus um mehr als 3 h verpasst (`SMOKE_GRACE`), kommt
„Rauchmelder … meldet sich nicht mehr“. Die Karte zeigt Rauch/kein Rauch, Batterie, letzten Probealarm,
bei Rauch einen roten Hinweis oben auf der Geräteseite und **Stummschalten** (`Smoke.Mute`, geht nur während des
Alarms, dann ist der Melder wach). Rauchalarm geht immer als Push (Art „Rauchalarm“, höchste Priorität).
Für Regeln: Auslöser **Rauchalarm** (ein bestimmter oder jeder Melder; Rauch erkannt, Alarm vorbei, Probealarm),
z. B. alle Lichter an, Rollos auf, Haustür aufschließen. Am Gerät („Ereignis“): `smoke`, `smoke_off`,
`smoke_test`, `muted`, `battery_low`. In Matter erscheint er als „Smoke CO Alarm“ (nur Rauch, mit Batterie).

Mehrkanal-Geräte (Plus 2PM, Pro 4PM, Pro Dual Cover, Shelly 2.5 mit Pagurus OS) erscheinen je Kanal als
eigenes Gerät. Temperatur-, Feuchte- und Helligkeitsfühler stehen unter *Beschattung → Fühler*.

Die Geräte erscheinen automatisch, sobald sie verbunden sind.

## Shelly-Konfigurator

*Einstellungen → Shelly* (nur Admins): Einstellungen der Shellys an einer Stelle – Name, WLAN 1/2, Roaming, Access
Point und Range-Extender, MQTT, Shelly Cloud, ausgehender WebSocket an die Cloud, Zeit, Gerätepasswort, Firmware,
Neustart. Geräte der Cloud über ihren schnellsten Weg, andere über ihre Adresse (auch `IP:Port` einer
Range-Extender-Weiterleitung, Gen1 per `/settings`). Mehrere Geräte auf einmal über die Auswahl in der Liste.
*Empfang prüfen* listet dBm und Access Point aller Geräte und die schwachen zuerst, *WLAN-Suche* am Gerät zeigt,
welcher AP an seinem Platz stärker wäre. AP-Namen (je BSSID) lassen sich eintragen (Setting `shellycfg`).
API: `GET /api/shellycfg`, `GET /api/shellycfg/signal`, `POST /api/shellycfg/read|apply|scan|scanwifi|apname`.

## Rollos

Die Rubrik **Rollos** sammelt alle Rollläden (Pagurus OS auf Shelly 2.5 im Rollladenbetrieb, Shelly Plus/Pro 2PM
im Rollladenmodus) nach Räumen. Je Rollo: Bild mit der aktuellen Stellung, Position in % (100 = offen), ▲ ■ ▼,
Schieber und 25/50/75 %, Hinweis, wenn eine Beschattungsregel das Rollo gerade unten hält (☀) oder es während
der Beschattung von Hand bewegt wurde (✋), der nächste Zeitplan (auch über Raum oder Szene) und Fehler des Geräts.
Oben **Alle auf / Stopp / Alle zu**, je Raum mit mehreren Rollos dieselben Tasten und die Szenen, in denen Rollos
vorkommen. Gesperrte („Nur Anzeige“) und Offline-Rollos werden bei Raum/Alle übersprungen; Frostschutz gilt nur für
die Automatik, nicht fürs Fahren von Hand. Admins: *Einstellungen* des Geräts und **Kalibrieren** (Laufzeit
einmessen, danach Position in %).

**Versetzt fahren:** Zeitpläne, Regeln, Szenen und Beschattung fahren mehrere Rollos nacheinander, das erste sofort,
dann je eins im eingestellten Abstand (Standard 60 s, 0 = alle gleichzeitig; Karte *Versetzt fahren* unten in der
Rubrik). „Auch von Hand“ (Standard an) gilt für *Alle auf/zu*, Räume und Szenen. Ein einzelnes Rollo von Hand fährt
immer sofort und nimmt eine noch wartende Fahrt dieses Rollos aus der Reihe. Wartende Rollos zeigen „⏳ folgt ca. …“.
Die Reihe lebt im Speicher: Ein Neustart der Cloud verwirft wartende Fahrten.

**Ohne Internet:** Die Cloud rechnet Zeitpläne und Sonnenauf-/untergang selbst mit der Uhr des Rechners, das Internet
braucht sie dafür nicht. Zeitpläne, die direkt auf einem Shelly liegen (Shelly-App), brauchen dagegen die Uhr des
Geräts, und die kommt ab Werk aus dem Internet: Nach einem Stromausfall ohne Internet laufen sie nicht.
*Automatik → Zeitpläne → Von Geräten übernehmen* liest diese Pläne (`Schedule.List`), legt sie als Cloud-Zeitpläne an
(Uhrzeit, Sonnenauf-/untergang ± Versatz, Wochentage; öffnen, schließen, Position, Schalten, Helligkeit), sichert sie
vorher (`data/zeitplaene-geraete/<Gerät>_<Zeit>.json` und Geräte-Sicherung) und löscht sie auf dem Gerät. Nicht
Übertragbares (Script, HTTP-Aufruf, Tag im Monat, Wiederholung alle n Minuten) bleibt auf dem Gerät, außer
„Nicht übertragbare auch löschen“ ist an. Hat die Cloud keinen Standort, übernimmt sie ihn vom Gerät.
API: `GET /api/schedules/devices`, `POST /api/schedules/devices/import` `{"devs": [...], "delete_rest": false}`.

Ob Rollos zusätzlich unter *Geräte* stehen, steht unter *Einstellungen → Ansicht & Strom* (Standard: ja).
API: `GET /api/covers` (Beschattung, nächster Zeitplan, Fehler je Rollo), `POST /api/covers/move`
`{"ids": [...], "action": "open|close|stop|pos", "pos": 0–100}` (mehrere versetzt: Antwort `queued`, `gap`),
`POST /api/covers/<dev>/calibrate`, `POST /api/covers/settings` `{"in_devs", "stagger_s", "stagger_manual"}`.

## Beschattung

Unter *Einstellungen* den **Standort** eintragen (Breiten-/Längengrad), dann unter *Rollos → Beschattung* je Fassade
eine Regel anlegen:

| Einstellung | Bedeutung |
|---|---|
| Fassade | Himmelsrichtung der Fenster (Süd = 180°) und Bereich ± Grad, in dem die Sonne hereinscheint |
| Sonnenhöhe | z. B. ab 10° (tiefer verdecken oft Nachbarhäuser) |
| Beschatten auf | Position in % offen (0 = zu) – Rollläden ohne Positionssteuerung fahren ganz zu |
| Temperatur | Fühler oder Wetter; an ab … °C, aus unter … °C (Abstand verhindert Hin und Her) |
| Innentemperatur, Höchstwert heute, Einstrahlung | zusätzliche Bedingungen, leer = egal |
| Lichtsensor | Helligkeit vor Ort (BLU Motion, BLU Door/Window …) ≥ Schwelle in lx; ersetzt die Einstrahlung aus dem Wetter. Meldet der Sensor 30 min nichts, gilt wieder die Einstrahlung |
| Verzögerung | so lange müssen die Bedingungen anhalten (Standard 5 min an, 15 min aus) |
| Danach | ganz öffnen, vorige Position oder stehen lassen |

Die Regel fährt nur nach unten (ein Rollladen, der schon weiter zu ist, bleibt) und öffnet danach nur,
wenn er noch auf der Beschattungsposition steht. Wer während der Beschattung von Hand fährt – am Taster,
in der Shelly-App oder in der Cloud –, hat bis zum Ende der Beschattung Vorrang. „Heute pausieren“ setzt
eine Regel bis Mitternacht aus. **Frostschutz:** unter der eingestellten Außentemperatur bewegen Regeln und
Zeitpläne keine Rollläden (festgefrorener Behang).

Morgens öffnen und abends schließen geht über *Automatik → Zeitpläne* (Sonnenaufgang/-untergang ± Minuten,
Aktion „Rollladen auf Position“, „öffnen“ oder „schließen“).

## Wandtafel (Shelly Wall Display)

Eigene Bedienseite mit großen Kacheln für das Shelly Wall Display oder ein Tablet.

1. Cloud → Einstellungen → **Wandtafeln** → „Neue Wandtafel“: Name, Kacheln (Geräte, Klimaanlagen, Rollläden,
   Fühler, Szenen) und ob geschaltet werden darf
2. Am Wall Display unter **Einstellungen → Home Assistant** die Adresse eintragen:
   - mit **Gerät** (das Wall Display aus der Liste oder seine feste IP) genügt die kurze Adresse der Cloud,
     z. B. `http://192.168.4.102:8080` – die Cloud erkennt das Display an seiner IP und zeigt gleich die Tafel
   - ohne Gerät die lange Adresse mit Schlüssel (`http://<cloud>:8080/wd/<schlüssel>`), z. B. für ein Tablet

   Das Wall Display nimmt nur Adressen an, die wie ein Home Assistant antworten. Für gebundene Displays beantwortet
   die Cloud diese Prüfung (Anmelde-Schnittstelle nach der dokumentierten HA-API). Fragt das Display nach Benutzer
   und Passwort, irgendetwas eintragen – es wird nicht gebraucht und nicht gespeichert.

Oben Uhr, Datum und Außentemperatur (aus der Beschattung), darunter Räume als Reiter und die Szenen.
Tippen schaltet, langes Drücken auf ein dimmbares Licht öffnet den Helligkeitsregler. Klimaanlagen: Soll ±,
Modus, Lüfter, Ein/Aus. Die Adresse enthält einen geheimen Schlüssel – wer sie kennt, sieht und bedient genau die
Kacheln dieser Tafel. „Schlüssel neu erzeugen“ macht die alte Adresse ungültig. Geräte mit „nur Anzeige“ lassen sich
auch hier nicht schalten.

## Taster (Plus i4 u. a.)

Gerät → Bearbeiten → **Taster …**: je Taste kurz / doppelt / lang eine Aktion (Gerät oder Raum an, aus,
umschalten oder eine Szene). Der Eingang muss am Gerät als Taster („button“) eingestellt sein. Die Einträge sind
normale Regeln (Automatik → Regeln) und laufen ohne Shelly Cloud. Die Karte des i4 zeigt die zuletzt gedrückte Taste.

## WiZ (lokal per WLAN)

WiZ-Lampen und -Steckdosen (Philips WiZ, WiZ Connected) verstehen im WLAN JSON-Befehle auf **UDP-Port 38899**. Die
Cloud steuert sie direkt, ohne WiZ-Cloud und ohne zusätzliche Software.

1. WiZ-App → **Einstellungen → Sicherheit**: **Lokal zulassen** (ältere App: *Lokale Kommunikation zulassen*) und
   **Alle Steuerungen zulassen** einschalten.
2. Cloud → **Einstellungen → Andere Marken → WiZ-Lampen und -Steckdosen** → **Jetzt suchen**. Gesucht wird in den
   eingetragenen Netzen (leer = Netze von „Neue Pagurus-Geräte einbinden“, dort leer = Netz der Cloud als /24). Die Cloud fragt
   jede Adresse einzeln (Unicast) – das geht auch über VLAN-Grenzen und aus dem Docker-Netz. Einzelnes Gerät:
   IP eintragen → **Hinzufügen**.
3. Gefundene Geräte erscheinen sofort unter **Geräte** als `wiz-<MAC>`. Danach sucht die Cloud alle 10 Minuten nach
   neuen Geräten und nach geänderten IPs (abschaltbar).

| WiZ-Gerät | In der Cloud |
|---|---|
| RGB-Lampen (Modul `…RGB…`) | Licht mit Helligkeit, Farbe, Weißton (K) und Szenen |
| Weißton-Lampen (`…TW…`) | Licht mit Helligkeit, Weißton und Szenen |
| dimmbare Lampen (`…DW…`, Filament) | Licht mit Helligkeit und Szenen |
| Steckdosen (`…SOCKET…`) | Schalter, mit Leistung und Energie, wenn der Stecker misst |

Zustand: Abfrage alle 5 s (einstellbar, ein kleines UDP-Paket je Gerät). Eine Lampe, die am Wandschalter
ausgeschaltet ist, wird nach drei Abfragen offline. Schalten geht wie bei Shellys – also auch in Regeln, Szenen,
Zeitplänen, Wandtafel und **Matter** (Lampen mit Farbe und Weißton, Szenen als einzelne Schalter, Steckdosen als
Steckdose oder Licht). Farbe, Weißton und
Szene stellt die Gerätekarte ein; per API `POST /api/wiz/<dev>/set` mit `{"rgb":[255,120,0]}`, `{"ct":2700}`,
`{"scene":6}` oder `{"brightness":40}`.

**Neuere WiZ-Firmware** nimmt Befehle nur signiert an (Fehler *Invalid params* oder *Security error*; lesen geht
weiter). Dann aus der WiZ-App den Export für lokale Integration holen und unter **Signierschlüssel** einfügen – die
ganze Datei oder nur den Wert `udp_signing_key` (32 Zeichen, einer je WiZ-Zuhause). **Schlüssel löschen** entfernt ihn.

Ein in der Cloud entferntes WiZ-Gerät bleibt draußen, bis es in der Tabelle wieder eingebunden wird.
Abschalten: `WIZ=0` in der `.env`, dann `docker compose up -d`.

## Matter (Alexa, Google Home, Apple Home)

Der Container `pagurus-matter` (matter.js) meldet die Geräte der Cloud als **eine Matter-Bridge** an – auch
Gen1-Shellys mit Pagurus OS. Alexa, Google Home, Apple Home und Home Assistant steuern sie dann lokal, ohne
Hue-Emulation (die bleibt auf den Geräten trotzdem an, wo sie eingeschaltet ist).

- **Geräte:** Schalter (als Steckdose oder Licht), Dimmer (auch WiZ- und FRITZ!-Lampen), Rollläden (Position, Auf/Ab/Stopp), Temperatur- und
  Feuchtefühler. Tür, Schloss und Taster (Türfalle) sind von Haus aus **nicht** dabei, lassen sich aber einzeln
  freigeben (die Türfalle schaltet dann nur für die eingestellte Taster-Dauer). Deckenventilatoren am IR-Sender
  kommen als zwei Geräte: Licht und Ventilator an/aus (bei reinen Umschalt-Tasten schaltet jeder Befehl um).
  Rauchmelder kommen als „Smoke CO Alarm“ (Rauch, stumm, Batterie; ab Bridge 1.1.0). Klima und Messgeräte sind
  nicht dabei.
- **Farbe und Weißton** (ab Cloud 1.79.0 / Bridge 1.2.0): Lampen mit Weißton (WiZ TW, Zigbee, Shelly Duo) kommen als
  „Weißton-Licht“, Farblampen (WiZ RGB, Zigbee, RGBW2) als „Farblicht“ – Alexa: „Licht Wohnzimmer warmweiß“,
  „… blau“, „… wärmer“. Farblampen ohne eigenen Weißton bekommen ihn als Mischfarbe. Unter *Als* lässt sich je Lampe
  wieder **Dimmer** wählen. Beim Wechsel legt die Bridge das Gerät neu an: in der Alexa-App das alte (dann nicht
  erreichbare) Gerät löschen und Routinen auf das neue umstellen.
- **WiZ-Szenen:** Matter kennt keine Szenen für Lampen. Deshalb bekommt jede WiZ-Lampe ein eigenes Gerät
  „<Lampe> Effekt“ (Matter *Mode Select*, ab Cloud 1.80.0 / Bridge 1.3.0): in der Alexa-App ein Aufklappmenü mit
  allen Szenen und *Kein Effekt* (Weißlicht). Für Sprachbefehle lässt sich zusätzlich jede Szene einzeln als Schalter
  freigeben (*WiZ-Szenen als Schalter* unter der Lampe), z. B. „Stehlampe Gemütlich“: an = Szene starten, aus =
  Lampe aus (nur wenn die Szene noch läuft).
- **Koppeln:** *Einstellungen → Matter* zeigt QR-Code und Kopplungscode. In der App „Gerät hinzufügen → Matter“.
  Für ein zweites System dort „mit anderer App teilen“ oder hier **Kopplung öffnen** (15 min).
  Die Bridge ist nicht zertifiziert (Test-Hersteller 0xFFF1/0x8000): Apple fragt nach, Google Home braucht dafür
  einmal ein Projekt in der Google Home Developer Console mit diesen Werten.
- **Netz:** Der Container läuft im Host-Netz (mDNS, UDP 5540, IPv6). Echo/Nest/HomePod müssen im **selben Netz**
  sein wie der Docker-Rechner (mDNS geht nicht über Router). Sonst dem Docker-Rechner eine zweite Netzwerkkarte
  in diesem Netz geben und in der `.env` `MATTER_INTERFACE=eth1` setzen. IPv6 im Container nicht abschalten.
- Kopplungsdaten liegen in `cloud/data/matter/` – mit sichern. **Alle Verbindungen löschen** setzt die Bridge zurück.

Erstes Einrichten (einmal, danach über den Updater): `cd cloud && docker compose up -d --build`.

## DHCP und DNS (Add-on, Standard aus)

Die Cloud vergibt die Adressen im Gerätenetz selbst und löst die Namen der Geräte auf. Jedes Gerät der Cloud bekommt
automatisch eine **feste Adresse** (seine aktuelle) und einen **Namen** aus dem Gerätenamen: „Licht Treppe“ →
`licht-treppe` bzw. `licht-treppe.lan`, dazu die Geräte-ID (`pagurus-ir-cc50e341c04b`). Aktionen (Webhooks) können
damit per Name schalten statt per IP.

- Eigener Container `pagurus-dhcp` mit **eigener Adresse direkt im Gerätenetz** (macvlan an der Netzwerkkarte im
  Gerätenetz, z. B. der Matter-Karte). Das Routing des Cloud-Rechners bleibt unberührt, MQTT und Weboberfläche laufen
  weiter über die bisherige Adresse.
- **Fremde DHCP-Server:** Der Dienst schickt alle 5 min (blockiert: jede Minute, Knopf *Jetzt prüfen*) eine
  Test-Anfrage ins Netz und liest Antworten anderer Server mit. Solange ein anderer Server antwortet, vergibt Pagurus
  nichts (Meldung „Netz“).
- **Ohne Adresswechsel umsteigen:** Jedes Gerät behält die Adresse, die es anfragt, wenn sie frei ist. Neue Geräte
  bekommen eine freie Adresse aus dem Bereich (vorher Ping + ARP).
- **DNS:** eigene Namen (auch ohne Domain, `licht-treppe`), Rückwärtssuche, alles andere geht an *DNS weiter an*
  (z. B. `1.1.1.1, 9.9.9.9`, leer = Gateway). `cloud` bzw. `pagurus` zeigt auf `PUBLIC_BROKER`. Der Cloud-Rechner
  selbst darf nicht `DHCP_IP` als DNS nehmen (macvlan lässt den eigenen Host nicht an den Container).
- **Feste IPs an den Geräten:** findet Geräte mit statischer IP im WLAN und stellt sie auf DHCP um. Vorher Sicherung,
  und die bisherige Adresse wird als feste Adresse eingetragen – die IP bleibt gleich. Nur bei aktivem Pagurus-DHCP.
- **Aktionen per Name:** liest die Webhooks aller Pagurus-/Shelly-Geräte, stellt IP-URLs auf Namen um und ordnet
  Ziele zu, die es nicht mehr gibt. Vorher wird das Gerät gesichert.
- **Mehrere Netze (VLANs, ab Cloud 1.85.0 / Dienst 1.2.0):** neben dem Gerätenetz weitere Netze mit **+ Netz**, z. B.
  `192.168.5.0/24`. Jedes Netz hat eigene Betriebsart (Aus/Nur mitlesen/Aktiv), Bereich, Gateway, Lease-Dauer,
  feste Adressen und eine eigene Prüfung auf fremde DHCP-Server – ein fremder Server in VLAN 5 sperrt nur VLAN 5.
  Domain, DNS-Weiterleitung und die Namen gelten für alle Netze (`note-tablet.lan` geht aus jedem Netz). Der Dienst
  braucht im Netz ein eigenes Bein (zweite Karte, siehe *Weiteres Netz einrichten*) oder ein DHCP-Relay im Router.
- **Zeitserver (NTP, ab Dienst 1.1.0):** antwortet auf Port 123/UDP mit der Uhr des Rechners, unabhängig von der
  DHCP-Betriebsart – die Geräte behalten die richtige Zeit auch ohne Internet (der Rechner läuft mit seiner
  gepufferten Uhr weiter). Per DHCP-Option 42 mitgegeben (abschaltbar). Shellys werten die Option nicht aus:
  *Einstellungen → Firmware & Sicherung → Uhrzeit der Geräte* zeigt Zeitserver und Uhrzeit je Gerät und stellt alle Shellys
  (Gen2+) und Pagurus-Geräte auf die Adresse des Dienstes (`Sys.SetConfig sntp.server`; Shellys können nur einen).
  Steht die Rechneruhr vor 2026, antwortet er nicht. `NTP_PORT=0` in der .env schaltet ihn ab.
  API: `GET /api/clocks`, `POST /api/clocks` `{"server": "192.168.3.3"}`.

### Einrichten (Proxmox)

**Rechner hat schon eine Karte im Gerätenetz** (z. B. für Matter, `MATTER_INTERFACE`): keine neue Karte nötig.

1. Name der Karte: `ip -br a` – die Zeile mit `192.168.3.x` (z. B. `eth1`, `ens19` oder `eth0.30`).
   - Diese Adresse muss **fest** eingetragen sein (`iface … inet static` bzw. statisch im Proxmox-Netzwerk der
     LXC), nicht per DHCP: Der Rechner selbst erreicht den Dienst über die eigene Karte nicht (macvlan) und
     bekäme sonst nach dem Umstieg keine Verlängerung.
   - Proxmox-Firewall an dieser Karte: entweder aus (`firewall=0`) oder in *Firewall → Optionen* des Containers bzw.
     der VM **MAC-Filter aus** – sonst verwirft Proxmox die zweite MAC des Dienstes.
2. `.env` ergänzen, `DHCP_PARENT` = Name aus Schritt 1 (Adresse frei und außerhalb jedes DHCP-Bereichs wählen):
   ```
   DHCP=1
   COMPOSE_FILE=docker-compose.yml:docker-compose.dhcp.yml
   DHCP_PARENT=eth1
   DHCP_IP=192.168.3.2
   DHCP_SUBNET=192.168.3.0/24
   DHCP_GATEWAY=192.168.3.1
   ```
   dann `docker compose up -d --build`.
3. Cloud → *Einstellungen → DHCP & DNS → Adressen → Neu*: MAC und Adresse dieser Karte als feste Adresse (Name z. B.
   `hermitcloud`). Der Dienst sieht den eigenen Rechner nicht und würde die Adresse sonst für frei halten.

**Noch keine Karte im Gerätenetz:** `vmbr0` *VLAN aware*, Switch-Port führt das Geräte-VLAN getaggt, dann eine zweite
Karte mit VLAN-Tag, Firewall aus, ohne IP:
- **LXC:** `pct set <CTID> -net1 name=eth1,bridge=vmbr0,tag=<VLAN>,firewall=0`
- **VM:** `qm set <VMID> -net1 virtio,bridge=vmbr0,tag=<VLAN>,firewall=0` (Name in der VM mit `ip -br link`, z. B. `ens19`)
- im Container bzw. in der VM in `/etc/network/interfaces`: `auto eth1` und `iface eth1 inet manual`, dann `ifup eth1`.
Danach wie oben ab Schritt 2 (Schritt 3 entfällt).

**Umstieg:** Cloud → **Einstellungen → DHCP & DNS**: Bereich, Gateway und Lease-Dauer wie beim bisherigen DHCP eintragen,
Reservierungen unter *Adressen* anlegen → **Nur mitlesen** (Liste prüfen) → **Aktiv** → den bisherigen DHCP-Server aus,
z. B. Omada *Netzwerk → DHCP-Server*. *Jetzt prüfen* zeigt, welcher Server noch antwortet. Pagurus übernimmt innerhalb
einer Minute, nachdem kein anderer mehr antwortet. Zurück: bisherigen DHCP wieder an und hier *Aus*.

### Weiteres Netz einrichten (z. B. VLAN 5)

1. Karte im VLAN, ohne IP (Proxmox, LXC): `pct set <CTID> -net2 name=eth2,bridge=vmbr0,tag=5,firewall=0`
   (VM: `qm set <VMID> -net2 virtio,bridge=vmbr0,tag=5,firewall=0`). Bridge wie bei der Karte im Gerätenetz;
   hängt das VLAN an einer eigenen Brücke, die nehmen und `tag` weglassen. Im Container in
   `/etc/network/interfaces`: `auto eth2` und `iface eth2 inet manual`, dann `ifup eth2`; `ip -br link` zeigt sie
   *UP*. Ist die vorhandene Karte ein Trunk, geht statt einer neuen Karte auch
   `DHCP2_PARENT=eth1.5` (Docker legt das VLAN-Unterinterface selbst an). Fehlt nach dem Hinzufügen im
   laufenden Container die Standardroute (`ip route` ohne `default`), den Container neu starten.
2. `.env` ergänzen (Adresse frei und außerhalb jedes Bereichs):
   ```
   COMPOSE_FILE=docker-compose.yml:docker-compose.dhcp.yml:docker-compose.dhcp2.yml
   DHCP2_PARENT=eth2
   DHCP2_IP=192.168.5.3
   DHCP2_SUBNET=192.168.5.0/24
   DHCP2_GATEWAY=192.168.5.1
   ```
   dann `docker compose up -d --build dhcp`. Die Standardroute des Dienstes bleibt im Gerätenetz.
3. Cloud → *Einstellungen → DHCP & DNS* → **+ Netz** (Name, `192.168.5.0/24`). Das Netz zeigt dann seine Karte und
   „Adresse 192.168.5.3“.
4. Umstieg wie oben, mit dem neuen Netz oben ausgewählt: Bereich/Gateway/Lease-Dauer prüfen, feste Adressen unter
   *Adressen* → **Nur mitlesen** → *Jetzt prüfen* zeigt alle DHCP-Server im VLAN → **Aktiv** → bisherigen DHCP
   für dieses VLAN aus (auch ein DHCP-Relay im Router, das noch auf den alten Server zeigt).

Ohne zweite Karte: im Router für das VLAN ein DHCP-Relay auf `DHCP_IP` (z. B. 192.168.3.3) und beim Netz den Haken
*Anfragen kommen per DHCP-Relay* setzen. Dann gibt es dort keine Prüfung auf fremde Server.

Kommen die DHCP-Rundrufe der Geräte nicht bis zur zweiten Karte (Zähler *vergeben* im Netz bleibt 0, z. B. weil
Switch oder Access Points DHCP nur zum Router durchlassen), zusätzlich das DHCP-Relay des Routers für dieses VLAN auf
`DHCP_IP` stellen. Die Karte bleibt für die Prüfung auf fremde Server; die eigene Test-Anfrage über das Relay
erkennt der Dienst.

Neue feste Adresse eines Geräts gilt beim nächsten Verlängern (halbe Lease-Dauer) oder sofort nach **neu verbinden**.
Läuft der Dienst nicht, behalten die Geräte ihre Adresse bis zum Ablauf der Lease (Pagurus OS danach mit Ersatz-IP).
Ohne VLAN-Karte geht auch ein DHCP-Relay im Router auf die Cloud-Adresse (Dienst dann im Host-Netz,
`network_mode: host`, Karte unter *Netz* leer lassen).

### Werbefilter (DNS, ab Cloud 1.87.0 / Dienst 1.3.0)

Sperrt Werbung, Tracking und Schadseiten für alle Geräte, die den DNS des Add-ons nutzen – wie AdGuard Home oder
Pi-hole, aber ohne eigenen Dienst: Der Filter steckt im DNS von `pagurus-dhcp`. Geräte, die ihre Adresse vom
Pagurus-DHCP bekommen, nutzen ihn automatisch (*DNS für Geräte* leer lassen, *„DNS weiter an“ als zweiten DNS* aus).
*Einstellungen → Werbefilter*; `DNSFILTER=0` in der .env blendet ihn ganz aus.

- **Filterlisten:** Vorschläge zum Anhaken (AdGuard DNS-Filter und HaGeZi Bedrohungen sind vorausgewählt, dazu HaGeZi
  Light/Normal/Pro, OISD, StevenBlack, Erwachseneninhalte, Glücksspiel) und eigene Listen per Adresse. Formate:
  Adblock/AdGuard (`||domain^`, Ausnahmen `@@||domain^`), Hosts (`0.0.0.0 domain`), eine Domain je Zeile. Eine
  gesperrte Domain sperrt auch ihre Unterdomains. Regex, Platzhalter mitten im Namen und Modifikatoren wie `$client`
  werden übersprungen (stehen als Zahl bei der Liste). Die Cloud lädt die Listen alle 24 h (einstellbar, mit
  `If-Modified-Since`) in einem eigenen Prozess und legt sie unter `data/net/filter/` ab.
- **Speicher:** Der Dienst hält nur 8 Byte je Domain (sortierte 64-Bit-Hashes, `data/net/filter/block.bin`):
  AdGuard + HaGeZi Bedrohungen ≈ 330 000 Domains ≈ 2,6 MB, sieben große Listen zusammen ≈ 565 000 ≈ 4,5 MB. Gemessen:
  Dienst ohne Filter 23 MB, mit 330 000 Domains 27 MB; Prüfung je Anfrage ≈ 5 µs. Beim Laden der Listen braucht der
  Hilfsprozess kurz bis ≈ 100 MB, danach ist der Speicher wieder frei.
- **Antwort:** `0.0.0.0`/`::` (Standard) oder NXDOMAIN, TTL 10 s. **CNAME-Prüfung:** zeigt eine erlaubte Domain per
  CNAME auf eine gesperrte (getarnte Tracker), wird gesperrt. **Umgehung abschalten:** `use-application-dns.net`
  (Firefox schaltet DoH dann nicht selbst ein) und `mask.icloud.com` (iCloud Private Relay) → NXDOMAIN.
- **Eigene Regeln:** *Immer erlauben* (geht vor allem) und *Zusätzlich sperren*, je eine Domain je Zeile; im
  Protokoll mit einem Klick (*erlauben*/*sperren*). *Prüfen* bzw. *warum?* zeigt, welche Liste eine Domain sperrt.
- **Geräte und Netze:** Filter je Gerät (MAC – solange es seine Adresse vom Pagurus-DHCP hat – oder IP) oder Netz an/aus,
  z. B. aus für einen Arbeitsrechner oder nur im Kindernetz an. Gerät vor Netz, kleineres Netz vor größerem.
- **Pause** 10 min / 1 h, **Statistik** der letzten 24 h (Anfragen und Sperren je Stunde, häufigste gesperrte und
  angefragte Domains, Geräte; Stundenwerte 7 Tage) und **Protokoll** der letzten 500 Anfragen (abschaltbar). Der
  Dienst schreibt `data/net/filter_state.json`, die Stundenwerte überstehen einen Neustart (`filter_stats.json`).
- Eigene Namen (`licht-treppe.lan`) und Rückwärtssuche werden nie gefiltert.
- API: `GET /api/dnsfilter`, `POST /api/dnsfilter/config` `{"on": true}`, `POST /api/dnsfilter/pause` `{"min": 60}`,
  `POST /api/dnsfilter/rule` `{"domain": "x.de", "action": "allow|block|unallow|unblock"}`,
  `GET /api/dnsfilter/check?d=x.de`, `POST /api/dnsfilter/update`, Listen unter `/api/dnsfilter/lists`.

## Drucker (Plugin, Standard aus)

Druckwarteschlange vor den Netzwerkdruckern (CUPS im Dienst `pagurus-drucker`). Die Geräte drucken an die Cloud,
die Aufträge warten dort, bis der Drucker wach und erreichbar ist – kein „Drucker offline“ und keine verlorenen
Aufträge, wenn er im Tiefschlaf ist, kurz weg ist oder ins andere Netz umzieht. Zustand, Toner und Störungen stehen
unter *Einstellungen → Drucker*, Störungen kommen als Meldung (Art „Drucker“ unter Benachrichtigungen).

**Installieren:** *Einstellungen → Plugins → Drucker (Warteschlange)*. Von Hand: in der `.env` `DRUCKER=1` und
`docker-compose.drucker.yml` an `COMPOSE_FILE` anhängen, dann `docker compose up -d --build drucker cloud`.
Der Dienst läuft im Host-Netz (Port 631, `DRUCKER_PORT`), damit iPhone/Mac ihn per AirPrint finden.
`DRUCKER_MDNS=0` schaltet die Ankündigung ab, `DRUCKER_IFACES=eth0,eth1` begrenzt sie auf diese Karten,
`DRUCKER_HOSTNAME` (Standard `RiffOS`) ist der Name im Netz: „Brother @ RiffOS“, Adresse `RiffOS.local`.

**Drucker eintragen:** *Drucker hinzufügen* → IP, Name oder `ipp://…` → *Prüfen* (Modell, Zustand, MAC). Die MAC
liest die Cloud aus der UUID des Druckers. Mit *Adresse folgt der MAC* übernimmt sie nach einem Netzumbau die neue
IP aus dem DHCP der Cloud. *Fest vergeben* trägt die aktuelle IP als feste Adresse im DHCP ein (Name
`drucker-<name>` im DNS). Treiber: der Dienst holt ihn vom Drucker (IPP Everywhere, AirPrint-fähige Drucker);
antwortet der Drucker beim Anlegen nicht, gilt ein PCL-Ersatztreiber, der ersetzt wird, sobald er erreichbar ist.

**Geräte umstellen** (Anleitung auch in der Oberfläche):
- Windows: *Drucker und Scanner → Gerät hinzufügen → Manuell → Freigegebenen Drucker über den Namen auswählen* →
  `http://<IP der Cloud>:631/printers/<name>`. Den alten direkten Drucker (WSD/TCP) danach entfernen.
- iPhone, iPad, Mac: AirPrint im selben Netz wie die Cloud. Aus anderen VLANs mDNS-Weiterleitung (Bonjour) im
  Router/Omada einschalten oder per IP hinzufügen.
- Android: Standarddruckdienst/Mopria, Linux: `ipp://<IP der Cloud>:631/printers/<name>`.

Aufträge wiederholt der Dienst alle 30 s bis zu 24 h, fertige Aufträge bleiben 30 Tage in der Liste, ihre Dateien
1 Tag (*noch einmal* drucken). Daten: `data/drucker/` (Warteschlangen, Treiber, wartende Aufträge) – mitsichern.
Protokoll: *Protokoll des Druckdienstes* in der Oberfläche oder `docker logs pagurus-drucker`.

## Telefon (Plugin, Standard aus)

Anrufbeantworter mit Asterisk im Dienst `pagurus-telefon`. Die Cloud meldet sich mit einem SIP-Konto selbst beim
Telefonanbieter an, ohne FRITZ!Box dazwischen. Nimmt niemand ab, spielt sie die Ansage und nimmt auf. Anrufe und
Nachrichten stehen unter *Telefon*, eine neue Nachricht kommt als Meldung (Art „Anrufbeantworter“), an Telegram und
E-Mail mit Aufnahme. Den Text dazu macht das Plugin Sprachsteuerung (Whisper, läuft in der Cloud).

**Installieren:** *Einstellungen → Plugins → Telefon (Telefonanlage, Anrufbeantworter)*. Von Hand: in der `.env` `TELEFON=1` und
`docker-compose.telefon.yml` an `COMPOSE_FILE` anhängen, dann `docker compose up -d --build telefon cloud`.

**SIP-Konto:** *Einstellungen → Telefon → SIP-Konto hinzufügen*, Vorlagen für voip2gsm, Telekom, 1&1, Vodafone, sipgate,
easybell und FRITZ!Box (dort als IP-Telefon). Bei voip2gsm genau den SIP-Server eintragen, der im Nutzercenter unter
*Telefonie → Anschlüsse* steht (`v.vsip.eu` beim STARTER, sonst `a.vsip.eu` … `i.vsip.eu`): Anrufe kommen nur auf diesem an.
Lehnt der Anbieter die Anmeldung ab, versucht es der Dienst nur alle 15 Minuten wieder, damit er nicht gesperrt wird.
Andere Telefone am selben Konto klingeln weiter, wenn der Anbieter mehrere Anmeldungen je Konto zulässt.

**Einstellbar je Konto:** Annehmen nach x Sekunden, Zeitraum mit sofortiger Annahme (z. B. nachts), unterdrückte Nummern
sofort, nur Ansage, Länge, Ende nach Stille. Ansage: mitgeliefert, gesprochener Text oder eigene Tondatei. Je Rufnummer:
Name, sofort oder nie annehmen.

**Telefone:** *Einstellungen → Telefon → Telefon anlegen* erzeugt ein SIP-Konto mit Nebenstelle und Kennwort. *Zugangsdaten*
zeigt, was im IP-Telefon oder Softphone einzutragen ist: Server = Adresse der Cloud, Port 5062, UDP. Untereinander wählen die
Telefone die Nebenstelle, nach draußen direkt die Nummer, mit eingetragener *Ortsvorwahl* am SIP-Konto auch Ortsnummern.
Je Telefon einstellbar: nur intern, Deutschland (ohne 0900, 0180, 0137, 118 …) oder alles. 110 und 112 sind immer frei, ob und
wohin der Anbieter sie vermittelt, hängt von ihm ab. Anmelden geht nur aus privaten Netzen (Heimnetz, VPN).

**Eigene Rufnummern:** Nummer, SIP-Konto, welche Telefone klingeln und ob danach der Anrufbeantworter annimmt. Nimmt innerhalb
der eingestellten Sekunden niemand ab, übernimmt Ansage oder Assistent. Hat ein Konto mehrere Nummern, erkennt der Dienst die
angerufene an der SIP-Anfrage; geht das beim Anbieter nicht, klingeln die Telefone aller Nummern des Kontos. Abgehend sendet
er die gewählte Nummer als `P-Preferred-Identity`, das muss der Anbieter erlauben.

**Telefonassistent:** *Einstellungen → Telefon → Assistent …* je SIP-Konto. Statt der Ansage spricht eine künstliche Stimme
mit dem Anrufer, entweder als **freies Gespräch** mit einem Sprachmodell oder mit **festen Fragen** (Plugin Sprachsteuerung
genügt). Danach kommt eine Zusammenfassung mit Name, Anliegen und Rückrufzeit. Das Sprachmodell bekommt nur den Namen, für
den es spricht, die eingetragenen Hinweise und das Gespräch. Geräte schalten oder Daten der Cloud lesen kann es nicht.
Antwortet es nicht, laufen die festen Fragen.

Sprechweise: Stimme, Tempo und Pause zwischen den Sätzen stehen oben im Dialog. Im Text macht `…` eine Pause von 1 Sekunde,
`[2]` eine von 2 Sekunden. Die Stimme mit besserer Betonung (`thorsten-high`) rechnet etwa sechsmal so lange wie die normale.

Sprachmodell einrichten: Ein Rechner mit AVX2 (z. B. Core i5 ab 4. Generation) und etwa 5,5 GB freiem RAM genügt, auf einem
Celeron N4100 ist es zu langsam. Dort `cloud/ki/docker-compose.yml` starten (Modell Gemma 4 E2B, dazu Erkennung und Stimme),
in der Cloud unter *Sprachmodell für freie Gespräche* `http://<Rechner>:8099` und als Sprachdienst `http://<Rechner>:10300`
eintragen und *Testen* drücken: Das zeigt die Zeit bis zur ersten Antwort. Beide Ports in der Firewall des Rechners nur für die
Cloud öffnen. Es geht auch jeder andere Server mit OpenAI-Schnittstelle, dann mit Modellname und API-Schlüssel.

**Netz:** Host-Netz, SIP UDP 5062 (`TELEFON_SIP_PORT`), Ton UDP 16400–16600 (`TELEFON_RTP_PORT`). Am Router nichts
freigeben, die Verbindung geht von der Cloud aus. Pakete von anderen Adressen als denen des Anbieters verwirft der Dienst,
dazu kommen private Netze, sobald ein Telefon angelegt ist. Daten: `data/telefon/` (Aufnahmen, Ansagen). Protokoll: `docker logs pagurus-telefon`.

## VPN – WireGuard (Add-on, BETA, Standard aus)

Eigener VPN-Server in der Cloud (Dienst `pagurus-wg`): Handy, Laptop oder Tablet kommen von unterwegs ins Heimnetz.
Clients legt man unter *Einstellungen → VPN* an; jeder bekommt eine eigene Adresse im VPN-Netz und eine Konfiguration
als **QR-Code** (WireGuard-App) und **.conf** zum Herunterladen.

**Einschalten:** *Einstellungen → Plugins → VPN (WireGuard, BETA)*. Von Hand in der `.env`:

```
WG=1
COMPOSE_FILE=docker-compose.yml:docker-compose.wg.yml      # weitere Add-ons mit : anhängen
```

dann `docker compose up -d --build wg cloud`. Danach *Einstellungen → VPN*: „an“, Port (Standard **51820/UDP**),
VPN-Netz (Standard `10.66.0.0/24`, Server `.1`), **Adresse von außen** (DynDNS-Name oder feste IP, optional mit
`:Port`), DNS für die Clients (Vorschlag: DNS des Add-ons DHCP + DNS), erreichbare Netze (Auswahl aus den Netzen der
Cloud und des DHCP, eigene Eingabe) oder „alles über das VPN“ (`0.0.0.0/0`), Keepalive (Standard 25 s).

**Am Internet-Router** UDP 51820 (bzw. den gewählten Port) auf den Rechner der Cloud weiterleiten (FRITZ!Box:
*Internet → Freigaben → Portfreigaben*, Omada: *Transmission → NAT → Virtual Servers*).

**Technik:** Host-Netz, `NET_ADMIN`, `/dev/net/tun`. Ist das WireGuard-Kernelmodul da, läuft Kernel-WireGuard,
sonst `wireguard-go` (Anzeige „wireguard-go“). **Proxmox-LXC:** das Modul muss auf dem Host geladen sein
(`modprobe wireguard`, dauerhaft `wireguard` in `/etc/modules`), sonst braucht der Container `/dev/net/tun`
(`lxc.cgroup2.devices.allow: c 10:200 rwm` und `lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file`).
NAT (MASQUERADE vom VPN-Netz in die freigegebenen Netze) und Weiterleitung nur in eigenen Ketten `PAGURUS-WG`
(filter + nat) im iptables-Backend von Docker (nft oder legacy, erkannt; `WG_IPTABLES=nft|legacy` erzwingt);
`DOCKER-USER` und Docker-Ketten bleiben unberührt, beim Stoppen wird alles entfernt. Die Weboberfläche (8080) und
MQTT (1883) sind über das VPN unter der Server-Adresse (`10.66.0.1`) und den LAN-Adressen der Cloud erreichbar.
Das Routing des Rechners selbst ändert sich nicht. Änderungen übernimmt der Dienst ohne Neustart (`wg syncconf`).

**Relay-Server (ab Cloud 1.108.0) – ohne Portfreigabe zuhause:** Hat man einen eigenen Server mit fester IP
(z. B. netcup), baut die Cloud selbst einen Tunnel dorthin (`pagurus-rl`, Keepalive), und der Server leitet den
Client-Port (Standard UDP 51821) per DNAT durch diesen Tunnel an die Cloud. *Einstellungen → VPN → Relay-Server*:
IP des Servers, Port für die Clients, Port des Tunnels (Standard 51830), optional die öffentliche Netzwerkkarte.
Die Cloud zeigt danach ein fertiges Skript (`/etc/wireguard/riffos.conf` + `wg-quick@riffos`), das man als root per
PuTTY auf dem Server einfügt; in der Firewall des Servers UDP 51821 und 51830 öffnen. Die Clients bekommen dann
`Endpoint = <Server>:51821` und MTU 1340 (WireGuard im WireGuard). Läuft auf dem Server schon ein WireGuard auf
51820, stört das nicht.

**DynDNS mit Cloudflare (ab 1.108.0):** statt Relay: Name (z. B. `vpn.meinedomain.de`) und API-Token mit
„Zone → DNS → Bearbeiten“; die Cloud hält den A-Eintrag (ohne Proxy) auf der öffentlichen IP des Anschlusses
(alle 5 min geprüft) und nimmt den Namen als Adresse von außen. Dann braucht es die Portfreigabe am Router.

**Sicherheit:** Der private Server-Schlüssel liegt nur in `data/wg/server.key` (nie über die API). Den privaten
Schlüssel eines Clients zeigt die Cloud **nur direkt nach dem Anlegen** und speichert ihn nicht – verloren:
*Neue Konfiguration* (neue Schlüssel, die alte gilt nicht mehr). Standard mit PresharedKey. Clients lassen sich
sperren und löschen; ändern sich Adresse, Port, DNS oder Netze, zeigt die Liste „Konfiguration veraltet“.
Meldungen „verbunden/getrennt“ (Art „VPN“, abschaltbar). Daten: `data/wg/` – mitsichern.
Protokoll: `docker logs pagurus-wg`.

## UPnP-Portfreigaben (Add-on, BETA, Standard aus)

Für ein **eigenes LAN/VLAN, für das die Cloud der Router ist** (NAT ins Uplink-Netz), z. B. für ein System, das sich
nur per UPnP freigeben lässt. Dienst `pagurus-upnp` mit miniupnpd (UPnP-IGD v1/v2, optional NAT-PMP/PCP).
Vor der Cloud sitzt weiter der Internet-Router: der leitet als Exposed Host/DMZ oder mit einem festen Portbereich
auf die Cloud weiter.

**Einschalten:** *Einstellungen → Plugins → UPnP-Portfreigaben (BETA)*. Von Hand in der `.env`:

```
UPNP=1
COMPOSE_FILE=docker-compose.yml:docker-compose.upnp.yml    # weitere Add-ons mit : anhängen
```

dann `docker compose up -d --build upnp cloud`. Danach *Einstellungen → UPnP*: LAN-/VLAN-Schnittstelle, Uplink,
erlaubtes Subnetz, Portbereich (z. B. `20000-20999`, passend zur Weiterleitung am Router), Höchstdauer einer
Freigabe (Standard 24 h, 0 = unbegrenzt), NAT-PMP/PCP, öffentliche Adresse (leer = automatisch per STUN).
**Ohne LAN-Schnittstelle mit Adresse im Subnetz startet miniupnpd nicht** – die Seite zeigt nur den Grund.

**Sicherheit:** `secure_mode` immer an (ein Gerät darf nur auf sich selbst weiterleiten), nur das gewählte Subnetz
und der Portbereich sind erlaubt, alles andere wird abgelehnt. Die Liste *Aktive Freigaben* zeigt jede Freigabe
(Protokoll, Port außen, Ziel, Beschreibung, seit, Ablauf) mit *Löschen*; neue Freigaben kommen als Meldung
(Art „UPnP“, abschaltbar). Regeln: miniupnpd führt seine Ketten `MINIUPNPD` (iptables-legacy), Weiterleitung und
NAT des LANs liegen in `PAGURUS-UPNP` im Backend von Docker; beim Stoppen wird alles entfernt.
Daten: `data/upnp/`. Protokoll: `docker logs pagurus-upnp`.

## Omada (Plugin, Standard aus)

Zeigt, was der TP-Link-Omada-Controller weiß: Access Points, Switches und Router mit Zustand, Auslastung und Firmware, den
Internet-Zustand des Routers und welches Gerät mit welchem Empfang an welchem Access Point hängt. Gelesen und
geschaltet wird über die offizielle Open API. Der Controller bleibt eigenständig, das WLAN hängt nicht an der Cloud.

**Installieren:** *Einstellungen → Plugins → Omada* (oder `OMADA=1` in der `.env`).

**Zugang:** im Controller *Globale Ansicht → Einstellungen → Plattform-Integration → Open API → Neue Anmeldedaten*, Modus
*Client*, Rolle *Administrator* (mit einer Leserolle zeigt die Cloud nur an), Standorte wählen. In der Cloud unter *Einstellungen → Omada → Controller hinzufügen*
Adresse, Client-ID und Client-Secret eintragen. Mehrere Controller gehen auch. Bei Controllern in der TP-Link-Cloud zusätzlich
die Omada-ID angeben (*Erweitert*).

**Meldungen** (Art „Netzwerk“): Access Point, Switch oder Router ausgefallen, Internet weg, Controller nicht erreichbar, jeweils
nach einstellbarer Zeit (Standard 5 min) und wieder, sobald es läuft. Was noch nie in Ordnung war, z. B. ein unbenutzter
WAN-Port, meldet nichts.

**Steuern** (ab 1.144.0): WLAN ein- und ausschalten, Name, Kennwort und Sichtbarkeit ändern, Kanal, Kanalbreite und
Sendeleistung je Access Point, Geräte neu starten, PoE-Ports schalten oder kurz stromlos machen, Clients sperren, LEDs aus.
Alles außer den WLAN- und Funk-Einstellungen gibt es auch als Ziel in Regeln, Zeitplänen, Szenen und bei Tastern. Clients
erscheinen dort, wenn sie unter *Verbundene Geräte → sperren …* dafür angehakt sind. PoE-Ports lassen sich nur schalten, wenn
am Port im Controller *Profil überschreiben* an ist. VLANs, Firewall und alles Übrige bleiben im Controller.

**Anwesenheit:** Mit dem Haken am Controller kommen die Handys für die Anwesenheit aus dem Plugin. Bei mehreren Standorten zählt
nur der gewählte Standort als zuhause. Ein bisher unter *Anwesenheit* eingetragener Zugang wird übernommen.

## Funkfühler und Wetterstationen (433 MHz)

Die Cloud dekodiert Funkthermometer, Wetterstationen, Regen-, Wind- und Bodenfühler mit
[rtl_433](https://github.com/merbanan/rtl_433) (über 250 Modelle, auch die Sender der Nachbarn). Quellen:

- **RF Bridge mit Pagurus OS und Direktempfang** (ab OS 1.37.0, Umbau mit einem Draht + 330 Ω an GPIO4, siehe
  docs/GERAETE.md). Die Bridge schickt erkannte Telegramme als Pulsfolge, die Cloud dekodiert sie.
- **SDR-Stick mit rtl_433** auf einem beliebigen Rechner: `rtl_433 -F "mqtt://<Cloud>:1883,user=…,pass=…,events=rtl_433/stick1/events"`.
- **OpenMQTTGateway / rtl_433_ESP** (ESP32 + CC1101, auch 868 MHz): Thema `home/+/RTL_433toMQTT/#`.

Unter **Einstellungen → Funkfühler** stehen alle empfangenen Sender (Modell, Kanal, ID, Werte, Abstand der Meldungen).
**Übernehmen** legt ein Gerät `rtl-<modell>-<kanal>-<id>` an: Temperatur, Feuchte, Wind, Böen, Windrichtung, Regen
heute, Luftdruck, UV und Helligkeit erscheinen auf der Gerätekarte, im Verlauf, als Matter-Fühler (Temperatur/Feuchte)
und im Regel-Auslöser **Messwert** (z. B. „Böen über 50 km/h → Rollos hoch“, mit Rückschaltabstand gegen Flattern).
Wechselt ein Sensor nach dem Batterietausch die ID, ordnet **Zuordnen** den neuen Sender dem bisherigen Gerät zu.
Kommt länger als „Offline nach“ (Standard 20 min) nichts, ist der Fühler offline. Reifendrucksensoren vorbeifahrender
Autos werden ohne Haken nicht aufgenommen.

**Mitschnitt** an einer Bridge schickt 20 s alle Pulse ungefiltert (Datei zum Herunterladen, wird gleich durch
rtl_433 geschickt) – zum Abstimmen des Rauschfilters („Filter …“: kürzester Puls, Mindestlänge, Telegrammende).

rtl_433 ist im Docker-Image enthalten (`RTL433=0` in der .env baut ohne); ohne Docker installiert `install.sh` das
Paket `rtl-433`. Windows: `rtl_433.exe` herunterladen und den Pfad in `RTL433_BIN` angeben.

## Zigbee (Add-on, Standard aus)

Zigbee-Geräte über [Zigbee2MQTT](https://www.zigbee2mqtt.io/) – lokal, ohne Hersteller-Hub. Zigbee2MQTT läuft als
eigener Container `pagurus-zigbee` am Broker der Cloud; die Cloud liest dessen MQTT-Schnittstelle (`zigbee2mqtt/…`)
und macht aus jedem Gerät eine Cloud-Zeile `zb-<IEEE>`:

| Zigbee-Gerät | in der Cloud |
|---|---|
| Rollo-Aktor (Ubisys J1, Shelly 2PM Gen4 im Zigbee-Modus, Tuya …) | Rollo: auf/zu/stopp/Position, Rubrik Rollos, Beschattung, Matter |
| Lampe (Hue, IKEA, …) | Licht mit Helligkeit, Weißton, Farbe, sanftem Dimmen, Matter |
| Steckdose/Relais (auch mehrkanalig) | Schalter (Kanal 2 … als eigene Zeile), Leistung und Energie, Fertig-Erkennung, Matter |
| Heizkörperthermostat | Soll/Ist, an/aus, Komfort/Absenk/Boost, wenn das Gerät es kann |
| Fühler, Kontakt, Bewegung, Wasser, Rauch | Werte auf der Karte, Temperatur/Feuchte in Beschattung und Matter, Fenster-offen-Logik |
| Funktaster, Fernbedienungen | Regel-Ereignis = Aktion aus Zigbee2MQTT (`single`, `double`, `hold`, `on`, `off` …) |

Regel-Ereignisse (Automatik → Regel → *Ereignis*, Gerät = Zigbee-Gerät): Taster-Aktionen (Vorschläge in der Liste),
`open`/`closed`, `motion`/`no_motion`, `leak`/`dry`, `smoke`/`smoke_off`. Zigbee-Rauchmelder laufen wie die
Shelly-Rauchmelder (Push „Rauchalarm“, roter Hinweis oben, Regel-Auslöser *Rauchalarm*, Matter „Smoke CO Alarm“).
Wassermelder lösen den „Wasseralarm“ aus, Gas- und CO-Melder laufen unter der Push-Art „Rauchalarm“, Tür-/
Fensterkontakte stehen unter *Benachrichtigungen → Tür/Fenster lange offen* zur Wahl. Schwache Batterien melden sich
als „Batterie schwach“, neu angelernte Geräte als „Neues Gerät gefunden“, ein ausgefallenes Zigbee2MQTT als „Gerät
offline“.

**Cloud → Einstellungen → Zigbee:** Zustand (Koordinator, Kanal), **Anlernen** (4 min, auch gezielt neben einem
Router), Geräteliste mit Empfang und Batterie, Entfernen aus dem Zigbee-Netz, Link auf die eigene Oberfläche von
Zigbee2MQTT (Netzkarte, Firmware der Geräte, Feineinstellungen; Port `ZIGBEE_WEB_PORT`, Kennwort = `CLOUD_PASSWORD`).

### Koordinator

- **Netz-Koordinator (empfohlen bei Proxmox/LXC):** z. B. SMLIGHT SLZB-06MG24 oder SLZB-06M (LAN/PoE). Frei
  platzierbar, kein USB-Durchreichen. In dessen Weboberfläche *Zigbee → Modus Coordinator* (Port 6638), feste IP
  geben. Die Cloud muss ihn auf TCP 6638 erreichen (Firewall zwischen den Netzen).
  ```
  ZIGBEE=1
  COMPOSE_FILE=docker-compose.yml:docker-compose.zigbee.yml
  ZIGBEE_PORT=tcp://192.168.3.50:6638
  ZIGBEE_ADAPTER=ember        # Silabs EFR32 (SLZB-06M, -06MG24, Sonoff ZBDongle-E); TI CC2652 (SLZB-06, ZBDongle-P): zstack
  ```
- **USB-Stick** (Sonoff ZBDongle-E/-P, SLZB-07 …), am besten an einem USB-Verlängerungskabel weg von USB-3-Ports:
  ```
  ZIGBEE=1
  COMPOSE_FILE=docker-compose.yml:docker-compose.zigbee.yml:docker-compose.zigbee-usb.yml
  ZIGBEE_USB=/dev/serial/by-id/usb-…-if00-port0
  ZIGBEE_ADAPTER=ember        # wie oben; leer = Zigbee2MQTT erkennt den Stick selbst
  ```
  **Proxmox mit LXC** (Stick am Host, Cloud im Container):
  1. Auf dem Proxmox-Host feste Gerätedatei anlegen – Kennung mit `udevadm info -q property /dev/ttyUSB0 | grep -E 'ID_VENDOR_ID|ID_MODEL_ID'`
     (ZBDongle-E: `1a86`/`55d4`, ZBDongle-P: `10c4`/`ea60`), dann `/etc/udev/rules.d/99-zigbee.rules`:
     ```
     SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="55d4", SYMLINK+="ttyZigbee", MODE="0666"
     ```
     und `udevadm control --reload && udevadm trigger`.
  2. In den Container durchreichen: `pct set <CTID> -dev0 /dev/ttyZigbee,mode=0666` (oder *Ressourcen → Hinzufügen →
     Device Passthrough*), Container neu starten. Im Container gibt es dann `/dev/ttyZigbee`.
  3. In der `.env`: `ZIGBEE_USB=/dev/ttyZigbee`.
- Mit DHCP-Add-on zusammen: `COMPOSE_FILE=docker-compose.yml:docker-compose.dhcp.yml:docker-compose.zigbee.yml`.
- Schon ein Zigbee2MQTT am Broker (z. B. nativ installiert oder neben Home Assistant)? Dann reicht `ZIGBEE=1`
  (ohne Compose-Datei); Grundthema anders als `zigbee2mqtt`: `ZIGBEE_TOPIC`. Für „online/offline“ in Zigbee2MQTT
  *Availability* einschalten.

Dann `docker compose up -d`. Netzschlüssel, angelernte Geräte und die Sicherung des Koordinators liegen in
`data/zigbee/` – mitsichern. **Kanal** (`ZIGBEE_CHANNEL`, Standard 25; 15 oder 20, wenn ein WLAN-Zugangspunkt auf
Kanal 12/13 funkt) nur **vor** dem ersten Anlernen festlegen, ein späterer Wechsel verlangt oft neues Anlernen.
Zigbee2MQTT-Version: fest in `docker-compose.zigbee.yml` (mit Cloud-Updates neu geladen), eigene über `ZIGBEE_IMAGE`.
Protokoll: `docker logs pagurus-zigbee`.

## Sprachsteuerung (Add-on, Standard aus)

Sprachbefehle ohne Alexa und ohne Internet. Spracherkennung (faster-whisper) und Sprachausgabe (Piper) laufen im
eigenen Dienst `pagurus-voice` auf dem Cloud-Rechner, die Befehle versteht die Cloud selbst. Nur beim ersten Start
lädt der Dienst die Modelle einmal herunter (Hugging Face) und legt sie in `cloud/data/voice` ab.

- **Befehle:** Licht und Schalter („Licht Küche an“, „Küchenlicht aus“, „alle Lichter im Wohnzimmer aus“), Dimmen
  („Stehlampe auf 40 Prozent“, „Licht Treppe heller“), Rollos („Rollo Terrasse runter“, „Rollos im Wohnzimmer
  hoch“, „Rollo Schlafzimmer auf 30 Prozent“, „Rollo stopp“), Klima („Klima Flur auf 22 Grad“, „Klima kühlen“,
  „Klima Lüfter Stufe 2“), Ventilatoren („Ventilator Luca an“, „Ventilator Stufe 2“), Szenen („Szene Fernsehen“ oder
  einfach der Name, z. B. „Gute Nacht“), Fragen („Wie warm ist es im Bad?“, „Wie feucht ist es im Keller?“, „Wie viel
  Strom brauchen wir?“, „Ist die Stehlampe an?“, „Ist die Haustür abgeschlossen?“, „Wie spät ist es?“).
- **Namen:** Geräte, Räume und Szenen mit ihren Namen aus der Cloud, unscharf (Hörfehler, „Kueche_Arbeitsplatte“,
  zusammengesetzte Wörter). Unter *Einstellungen → Sprache* lassen sich je Gerät, Raum und Szene weitere
  **Sprachnamen** eintragen und Geräte für die Sprache sperren. Alle Namen gehen als Hinweis an Whisper – eigene
  Bezeichnungen werden damit deutlich sicherer erkannt.
- **Rückfragen:** Auf „Welcher Rollladen?“ reicht als nächster Satz „Terrasse“.
- **Raum des Mikrofons:** Kommt im Satz kein Raum vor, gilt der Raum des Mikrofons („Licht an“, „Rollos runter“).
- **Türen, Schlösser, Taster (Türfalle)** sind gesperrt, bis sie unter *Sprache* freigegeben werden. Ein Schlossbefehl
  per Sprache gilt nur 30 s (kein späteres Öffnen beim Aufwachen des Schlosses). „Nur Anzeige“ gilt auch für Sprache.
- **Ausprobieren:** *Einstellungen → Sprache*: Satz eintippen (oder „nur prüfen“), WAV-Datei prüfen oder – über
  https bzw. auf dem Cloud-Rechner selbst – das Mikrofon des Browsers (Knopf halten und sprechen). Die letzten
  Befehle stehen darunter.

| Modell (*Spracherkennung*) | Download | RAM | Zeit je Befehl (4 Kerne, 2,3 GHz) |
|---|---|---|---|
| `tiny` | 75 MB | ~300 MB | ~0,4 s, viele Hörfehler |
| `base` | 150 MB | ~400 MB | ~0,7 s |
| `small` (Standard) | 500 MB | ~800 MB | ~1,5 s |
| `medium` | 1,5 GB | ~2 GB | ~4 s |

Stimme (Piper, deutsch): Thorsten, Kerstin, Ramona, Eva, Karlsson, Pavoque u. a. (je 20–110 MB), Wechsel in der
Oberfläche. Das Image des Dienstes ist etwa 850 MB groß.

### Einschalten

In der `.env`:
```
VOICE=1
COMPOSE_PROFILES=voice
```
dann im Ordner `cloud/`: `docker compose up -d --build`. Der Updater baut den Dienst danach bei jedem Update mit.
Weitere Profile mit Komma (`COMPOSE_PROFILES=voice,ntfy`). Ohne Docker (`install.sh --native`): `VOICE=1` in die
`.env`, dann `sudo pagurus-cloud update` – das legt `venv-voice` und den Dienst `pagurus-voice` an.

Die Modelle in `data/voice` muss man nicht sichern, der Dienst lädt sie bei Bedarf neu.

### Sprach-Satelliten

Mikrofon und Lautsprecher im Raum: Pagurus OS auf einem ESP32-S3 mit I2S-Mikrofon (INMP441) und I2S-Verstärker
(MAX98357A), Variante `pagurus-sat-s3` (Bauteile und Anschlüsse: `esp32/README.md`). Der Satellit meldet sich von
selbst beim Sprachdienst und erscheint unter *Einstellungen → Sprache → Satelliten*.

- **Ablauf:** Der Satellit schickt sein Mikrofon per UDP an Port 10700 des Cloud-Rechners (16 kHz, rund 256 kbit/s).
  Der Dienst hört auf das **Aktivierungswort**, der Satellit piept und leuchtet, das Satzende erkennt der Dienst an der
  Sprechpause (Silero-VAD), die Cloud führt den Befehl aus – mit dem **Raum des Satelliten**, wenn im Satz keiner
  vorkommt – und die Antwort kommt als Sprache aus dem Satelliten. Auf eine Rückfrage („Welcher Rollladen?“)
  genügt die Antwort ohne neues Aktivierungswort.
- **Aktivierungswort:** Hey Jarvis (Standard), Hey Mycroft, Hey Rhasspy, Alexa (weckt dann auch Echos). Eigene
  openWakeWord-Modelle (`<name>.onnx`) in `data/voice/wakeword/` ablegen, sie erscheinen in der Auswahl. Die fertigen
  Modelle lädt der Dienst beim ersten Gebrauch von GitHub (openWakeWord v0.5.1, Lizenz CC BY-NC-SA 4.0).
  Rechenzeit: etwa 2 % eines Kerns je Satellit.
- **Betriebsart je Satellit:** *Aktivierungswort* oder *nur Taste* (dann schickt der Satellit nur nach einem
  Tastendruck Audio). Ein Tastendruck während der Antwort bricht sie ab.
- **Durchsage:** Text an alle oder einzelne Satelliten (*Einstellungen → Sprache*, `POST /api/voice/say`).

Ohne Docker gibt `install.sh` den Port 10700/udp in ufw frei. Mit Docker veröffentlicht `docker-compose.yml` ihn.

## Erkennung: Gesichter, QR-Codes, Kennzeichen

Läuft in der Cloud selbst (`app/vision.py`), nur CPU, ohne Internet – außer einmal zum Laden der Modelle
(Gesichter: OpenCV YuNet + SFace, ca. 39 MB; Kennzeichen: fast-alpr, ca. 13 MB) nach `data/vision/models`.
Bilder und Gesichtsmerkmale bleiben in `data/cloud.db`.

1. Kamera hinzufügen: Reolink oder *Andere Kamera* mit Adresse, z. B. ESP32-CAM `http://IP/capture`,
   MJPEG `http://IP:81/stream`, RTSP `rtsp://benutzer:passwort@IP:554/stream1`.
2. *Kameras → Erkennung → Einstellungen*: einschalten; je Kamera Gesichter, QR-Codes, Kennzeichen anhaken
   (Reolink: auf Wunsch nur bei Bewegung – spart CPU).
3. *Personen*: Person anlegen, 3–5 Fotos hochladen oder das Bild einer Kamera nehmen. Unbekannte Gesichter
   aus dem Verlauf lassen sich einer Person zuordnen. Bekannte QR-Codes und Kennzeichen mit Namen eintragen.
4. *Testbild* zeigt das aktuelle Kamerabild mit allen Treffern und der Rechenzeit.

**Regeln** (*Automatik → Ereignis*, Gerät = Kamera): `face.<person>`, `face.known`, `face.unknown`,
`qr.<code>`, `qr.known`, `qr.unknown`, `plate.<kennzeichen>`, `plate.known`, `plate.unknown`
(Kurznamen stehen in der Oberfläche). Beispiel: `face.daniel` → Türfalle 3 s an.

**MQTT** (Broker der Cloud): `pagurus-cloud/vision/<kamera>/face|qr|plate`, JSON
`{"kind","cam","cam_name","known","name","id","value","score","ts"}`; dazu `…/last` (retain).
Gemeldet wird einmal, solange etwas sichtbar bleibt (Sperrzeit, Standard 30 s). Ein unbekanntes Kennzeichen erst,
wenn es zweimal gleich gelesen wurde.

Ohne Erkennung bauen (kleineres Image, ~250 MB weniger): `VISION=0` in der `.env`, dann
`docker compose up -d --build`. Die Linux-Installation ohne Docker installiert sie mit, wenn es für das System
passende Pakete gibt; das Windows-Paket enthält sie nicht.

## Update

Die Cloud aktualisiert sich selbst. Unter **Info → Cloud-Update**:

| Modus | Verhalten |
|---|---|
| Aus | keine Prüfung |
| Nur prüfen | alle 6 h prüfen, Hinweis oben rechts, Installation mit **Jetzt aktualisieren** |
| Automatisch installieren (Standard) | zusätzlich täglich zur eingestellten Stunde installieren |

Installiert wird vom Container `pagurus-cloud-updater`: Er holt den neuen Stand (`git pull`, bei
entpacktem ZIP das Archiv von GitHub), baut die Container neu und startet sie. Die Oberfläche ist dabei
etwa eine Minute weg und lädt danach von selbst neu. Das Protokoll steht unter Info.

- `docker compose` immer **im Ordner `cloud/`** starten – der Updater merkt sich diesen Pfad.
- Der Updater braucht Zugriff auf `/var/run/docker.sock` und den Repo-Ordner. Wer das nicht will, nimmt den
  Dienst `updater` aus der `docker-compose.yml` und aktualisiert von Hand:
  `cd pagurus-os && git pull && cd cloud && docker compose up -d --build`
- Wer die Cloud aus dem ZIP installiert hat: in einem eigenen Ordner entpacken (z. B. `/opt/pagurus/cloud`).

**Ab 1.38.0 heißen die Container `pagurus-…`** (vorher `hermit-…`). Cloud, Mosquitto und Matter-Bridge benennt das
automatische Update selbst um; nur der Updater läuft unter dem alten Namen weiter, bis einmal von Hand
`docker compose up -d` im Ordner `cloud/` läuft. Das ist kosmetisch und eilt nicht.

**Von einer Version vor 1.2.3** einmal von Hand (danach geht es automatisch):
```bash
cd pagurus-os && git pull && cd cloud && docker compose up -d --build
```

Die Daten liegen in `cloud/data/cloud.db` (SQLite) und bleiben beim Update erhalten.
Sicherung: den Ordner `data/` kopieren.

## Einstellungen (.env)

| Variable | Bedeutung |
|---|---|
| `MQTT_USER`, `MQTT_PASS` | Zugang zum Broker für Geräte und Cloud (leer = Broker ohne Anmeldung) |
| `NUKI_MQTT_USER`, `NUKI_MQTT_PASS` | Optional: eigener Broker-Zugang für Nuki-Schlösser (je höchstens 32 Zeichen) |
| `MQTT_V5` | Standard `1`: Die Cloud verbindet sich mit MQTT 5 (Ablaufzeit für Nuki-Befehle). `0` nur für einen fremden Broker ohne MQTT 5 |
| `CLOUD_PASSWORD` | Passwort des Benutzers `admin` (leer und keine Benutzer = ohne Anmeldung) |
| `PUBLIC_BROKER` | IP des Rechners, wird in der Oberfläche unter *Info* angezeigt |
| `WEB_PORT` | Port der Weboberfläche (Standard 8080) |
| `FW_MIRROR_URL` | Adresse der Cloud für Firmware-Updates der Pagurus-Geräte (Standard `http://<PUBLIC_BROKER>:<WEB_PORT>`, `off` = Geräte laden direkt von GitHub). Auch als Einstellung `fw_mirror` |
| `TZ` | Zeitzone für die Tageswerte |
| `MATTER_INTERFACE` | Netzwerkkarte für Matter (nur bei mehreren, z. B. `eth1`) |
| `MATTER_PORT`, `MATTER_NAME` | Matter-Port (Standard 5540) und Name der Bridge |
| `VISION` | `1` (Standard) = Erkennung (OpenCV, ONNX) ins Image bauen, `0` = ohne |
| `RIFFSDR` | `0` (Standard) = ohne, `1` = RiffSDR mitbauen (Kurzwelle über öffentliche KiwiSDR-Empfänger, TV-App RiffSDR) |
| `RIFFSTREAM` | `0` (Standard) = ohne, `1` = RiffTV mitbauen (mit `COMPOSE_FILE`, siehe „RiffTV“) |
| `RIFFSTREAM_DIR` | Ordner mit den Videos auf dem Rechner der Cloud; leer = `data/riffstream/videos` |
| `OMADA` | `0` (Standard) = ohne, `1` = TP-Link-Omada-Controller anzeigen und steuern (Einstellungen → Omada) |
| `RIFFCLOUD` | `0` (Standard) = ohne, `1` = Zugang der App RiffCloud mit PIN (gekoppelte Geräte unter Einstellungen → RiffCloud) |
| `TUYA` | `0` (Standard) = ohne, `1` = Add-on Tuya mitbauen (Tuya-BLE-Gateway-Fühler, Knopf *Tuya-Schlüssel …*) |
| `WIZ` | `1` (Standard) = WiZ-Lampen/-Steckdosen lokal steuern, `0` = aus (keine Suche, keine Abfrage) |
| `DHCP` | `0` (Standard) = aus, `1` = Add-on DHCP + DNS (mit `COMPOSE_FILE`, `DHCP_PARENT`, `DHCP_IP`, `DHCP_SUBNET`, `DHCP_GATEWAY`, siehe „DHCP und DNS“) |
| `DHCP2_PARENT`, `DHCP2_IP`, `DHCP2_SUBNET`, `DHCP2_GATEWAY` | zweites Bein des DHCP-Dienstes in einem weiteren Netz/VLAN (mit `docker-compose.dhcp2.yml` in `COMPOSE_FILE`), siehe „Weiteres Netz einrichten“ |
| `DNSFILTER` | `1` (Standard) = Werbefilter im DNS des Add-ons DHCP + DNS anbieten (eingeschaltet wird er in der Cloud), `0` = ausblenden |
| `DNS_PORT` | Port des DNS-Servers im Add-on (Standard 53, `0` = kein DNS) |
| `ZIGBEE` | `0` (Standard) = aus, `1` = Add-on Zigbee (mit `COMPOSE_FILE`, `ZIGBEE_PORT` bzw. `ZIGBEE_USB`, `ZIGBEE_ADAPTER`, siehe „Zigbee“) |
| `ZIGBEE_CHANNEL`, `ZIGBEE_WEB_PORT`, `ZIGBEE_TOPIC` | Zigbee-Funkkanal (Standard 25, nur vor dem ersten Anlernen ändern), Port der Zigbee2MQTT-Oberfläche (8091), MQTT-Grundthema (`zigbee2mqtt`) |
| `VOICE` | `0` (Standard) = aus, `1` = Add-on Sprachsteuerung (mit `COMPOSE_PROFILES=voice`, siehe „Sprachsteuerung“) |
| `WHISPER_MODEL`, `PIPER_VOICE` | Startwerte für Spracherkennung (Standard `small`) und Stimme (`de_DE-thorsten-medium`); danach in der Oberfläche |
| `VOICE_THREADS` | Rechenkerne für die Spracherkennung (Standard `0` = alle) |
| `WAKE_WORD`, `SAT_PORT` | Startwert Aktivierungswort der Satelliten (`hey_jarvis`, `-` = nur Taste), UDP-Port der Satelliten (10700) |
| `ANWESENHEIT` | `1` (Standard) = Anwesenheit (wer ist zuhause), `0` = aus (keine Abfragen, Reiter weg) |
| `RTL433` | `1` (Standard) = Funkfühler/Wetterstationen 433 MHz (rtl_433 ins Image), `0` = aus; `RTL433_BIN` = Pfad zu rtl_433 |
| `SHELLY_WS` | `1` (Standard) = WebSocket zu Shelly Gen2+ und HTTP-Abfrage als Reserve (siehe „Verbindungswege“), `0` = nur MQTT wie bis 1.81 |
| `SHELLY_PASSWORD` | Optional: Gerätepasswort der Shellys (Benutzer `admin`), wenn in der Oberfläche keins eingetragen ist |

Weitere Werte im Container: `KEEP_POWER_DAYS` (Leistungsverlauf, Standard 31 Tage),
`OFFLINE_AFTER` (s ohne Lebenszeichen bis „offline“, Standard 180), `OFFLINE_ALERT_AFTER` (s offline bis zur
Meldung, Standard 120).

Ein abgezogenes Gerät meldet der Broker nach etwa 45 s (Pagurus OS ab 1.12.2) als offline; spätestens nach
`OFFLINE_AFTER` setzt die Cloud es selbst auf offline. Offline-Geräte bleiben mit ihren Werten in der Liste,
bis du sie mit **Entfernen** löschst.

## Erste Schritte

1. **Einstellungen → Strom & Standort:** Strompreis in ct/kWh, Breiten-/Längengrad (für Sonnenzeiten) und die
   Adresse der Cloud (z. B. `http://192.168.0.50:8080`, für URL-Auslöser).
2. **Einstellungen → Benachrichtigungen:** Empfänger anlegen (Telegram, ntfy, E-Mail, App), **Test** senden.
3. **Geräte → Bearbeiten:** Name und Raum vergeben.
4. **Kühlgeräte → Gerät hinzufügen:** die Messsteckdose von Kühlschrank bzw. Gefriergerät zuordnen.
5. **Wäsche → Gerät hinzufügen:** die Messsteckdose der Waschmaschine bzw. des Trockners zuordnen.
   Die Vorgaben passen für die meisten Geräte; nach ein paar Läufen zeigt die Cloud auch die Restzeit.

**Benachrichtigungen** (*Einstellungen → Benachrichtigungen*): beliebig viele Empfänger, jeder mit eigener
Auswahl der Meldungsarten (Überlast, offline, Klingel, Rauch, Wasser, Regel …) und **Ruhezeit** (z. B. 22–7 Uhr,
Wochentage). In der Ruhezeit gehen nur die dort erlaubten Arten raus – Standard: Rauch, Wasser und
Regel-Nachrichten mit Priorität „Alarm“. Gleiche Nachricht an denselben Empfänger höchstens einmal je Minute.
„Benachrichtigungen senden“ aus = nichts wird verschickt, die Meldungen werden weiter gelistet.

- **Telegram:** Bei @BotFather einen Bot anlegen und den Token unter *Telegram-Bot* eintragen. Jede Person schreibt
  dem Bot einmal (`/start`), dann beim Empfänger **Chats suchen** – die Chat-ID wird übernommen. Gruppen: Bot
  aufnehmen und dort etwas schreiben. Bilder kommen als Foto.
- **ntfy:** App „ntfy“ installieren, ein langes, zufälliges Thema abonnieren (z. B. `pagurus-k7f3q9x2`) und
  `https://ntfy.sh/pagurus-k7f3q9x2` als Ziel eintragen. Eigener Server: `docker compose --profile ntfy up -d`,
  Ziel `http://<IP>:8090/<thema>`.
- **E-Mail:** SMTP-Zugang einmal eintragen (Server, Port, STARTTLS/SSL, Benutzer, App-Passwort), je Empfänger
  eine Adresse. Bilder als Anhang.
- **Pagurus-App:** klingelt nur bei den Arten des Empfängers „Pagurus-App“ (ab App 1.8.0; ältere Apps melden wie
  bisher alles außer online/Reset/Update). Bilder zu Meldungen: `/api/alerts/<id>/img`.

Regel-Aktion **Benachrichtigen**: Text (`{why}` = Auslöser), wahlweise nur an bestimmte Empfänger, mit Bild einer
Kamera und Priorität normal/hoch/**Alarm** (Alarm geht auch in Ruhezeiten raus).
Feste Meldungen: **Tür/Fenster lange offen** (Kontakte von BLU Door/Window, FRITZ!DECT, Nuki-Türsensor; nach N
Minuten, optional wiederholt und „wieder zu“), **Wasseralarm** (Shelly Flood Gen2+ `flood:N`, BTHome-Feuchte),
**fremder DHCP-Server** (Add-on DHCP, auch beim Mitlesen; je Server einmal). Gerät offline, Rauch, Klingel,
Überlast usw. melden die jeweiligen Teile selbst. Bisherige Push-Einstellung (ein ntfy-Thema, ein Telegram-Chat)
wird beim ersten Start als Empfänger übernommen.

**Tür-/Fensterkontakt (z. B. Shelly Door/Window 2):** Regel mit Auslöser „URL-Aufruf“ anlegen, die angezeigte
URL am Kontakt unter *Actions → Open* eintragen. Beispiel: Fenster auf → Raum Bad ausschalten.

**Benutzer:** Der Administrator `admin` kommt aus `CLOUD_PASSWORD`. Weitere Benutzer unter Einstellungen;
ändert man dort das admin-Passwort, gilt ab dann dieses (die `.env` wird dann ignoriert).

## Von unterwegs

Nicht direkt ins Internet stellen. Am besten über den WireGuard-Tunnel ins Heimnetz
oder über einen Reverse-Proxy mit HTTPS und gesetztem `CLOUD_PASSWORD`.

Fürs Handy: **Pagurus App** für Android (separat), zu Hause direkt, unterwegs über das Portal.

Ohne offenen Port und ohne VPN: **Pagurus Portal** auf einem Webhosting (PHP). Die Cloud meldet sich dort
von sich aus, im Portal kann man schalten und Meldungen sehen. Einrichtung: [`portal/README.md`](../portal/README.md).

## Schnittstelle

| Methode | Pfad | |
|---|---|---|
| GET | `/api/devices` | alle Geräte mit Status und Energie heute |
| POST | `/api/devices/{id}/switch` | `{}` umschalten, `{"on":true}` setzen |
| POST | `/api/devices/{id}/rpc` | `{"method":"Switch.GetStatus","params":{"id":0}}` beliebige RPC |
| POST | `/api/devices/{id}/smoke/mute` | Rauchmelder: Alarm stummschalten (nur während des Alarms) |
| POST | `/api/devices/{id}/name` | `{"name":"…"}` |
| DELETE | `/api/devices/{id}` | Gerät und gespeicherte Werte entfernen |
| GET | `/api/devices/{id}/power?hours=24` | Leistung je Minute |
| GET | `/api/energy?dev=…&days=31` | Energie pro Tag (ohne `dev`: alle) |
| GET | `/api/energy/months?dev=…` | Energie pro Monat |
| GET | `/api/energy/by_device?days=30` | Verbrauch je Gerät |
| GET | `/api/alerts` · POST `/api/alerts/ack` | Meldungen, `{"id":…}` oder alle quittieren |
| POST | `/api/voice/text` | Sprachbefehl als Text: `{"text":"Licht Küche an","room":"Küche","run":true}` → Antwortsatz |
| POST | `/api/voice/audio?room=…` | Aufnahme (WAV oder PCM 16 bit mono, `rate=16000`) → erkannter Text, Antwort |
| GET | `/api/voice/tts?text=…` | Antwortsatz als WAV (Piper) |
| POST | `/api/voice/say` | Durchsage auf Satelliten: `{"text":"Essen ist fertig","sats":[…]}` bzw. `"rooms":[…]`, ohne beides alle |
| GET | `/api/voice/sats` · POST/DELETE `/api/voice/sats/{id}` | Satelliten; `{"vol":70,"mode":"wake\|button","room":"Küche"}` |
| GET | `/api/wg` | VPN (BETA, nur admin): Einstellungen, Zustand (`mode` kernel/userspace, Fehler), Clients mit `online`, `hs`, `rx`/`tx` |
| POST | `/api/wg/settings` | `{"enabled":true,"port":51820,"net":"10.66.0.0/24","endpoint":"haus.dyndns.org","dns":"192.168.3.3","nets":["192.168.3.0/24"],"all":false,"keepalive":25,"notify":true}` |
| POST | `/api/wg/peers` | Client anlegen `{"name":"Handy","note":"","psk":true}` → `conf`, `qr` (SVG), `file` – privater Schlüssel nur in dieser Antwort |
| POST | `/api/wg/peers/{id}` | `{"name":…,"note":…,"enabled":false}` umbenennen, sperren |
| POST | `/api/wg/peers/{id}/rekey` | neue Schlüssel → neue `conf`/`qr`, die alte gilt nicht mehr |
| DELETE | `/api/wg/peers/{id}` | Client löschen |
| POST | `/api/wg/relay` | Relay `{"enabled":true,"host":"89.58.76.43","public_port":51821,"port":51830,"ext_if":""}` → `relay.script` (Einrichtung für den Server) |
| POST | `/api/wg/ddns` | DynDNS Cloudflare `{"enabled":true,"name":"vpn.example.de","token":"…"}` (Token wird nie ausgegeben) |
| GET | `/api/upnp` | UPnP (BETA, nur admin): Einstellungen, Zustand, Schnittstellen, aktive Freigaben `maps` |
| POST | `/api/upnp/settings` | `{"enabled":true,"lan_if":"eth3","ext_if":"eth0","subnet":"192.168.77.0/24","ports":"20000-20999","max_hours":24,"natpmp":false,"ext_ip":""}` |
| POST | `/api/upnp/delete` | `{"proto":"TCP","ext":20001}` eine Freigabe, `{"all":true}` alle löschen |

## Nuki Smart Lock (MQTT)

Unterstützt werden Smart Lock 3.0 Pro (ab Firmware 3.5.12) und alle Smart Locks ab der 4. Generation. Das Schloss
verbindet sich selbst mit dem Broker der Cloud. Eine Nuki Bridge ist nicht nötig.

1. In der `.env` einen eigenen Zugang anlegen. Nuki erlaubt höchstens 32 Zeichen für Benutzer und Passwort:
   `NUKI_MQTT_USER=nuki` und `NUKI_MQTT_PASS=…`. Danach `docker compose up -d mosquitto`.
2. Nuki-App → Schloss → **Geräteverwaltung → MQTT**: aktivieren, Host = IP des Cloud-Servers, Benutzer/Passwort von
   oben. Port 1883 ist fest, TLS gibt es nicht, und der Server muss im LAN liegen.
   „Home Assistant Discovery“ kann aus bleiben. „Sperren erlauben“ muss an sein, wenn die Cloud schließen soll.
3. Das Schloss erscheint unter **Geräte** als `nuki-<ID>` mit Zustand, Tür, Batterie und Tasten.
   Aufschließen und Öffnen werden vor dem Senden bestätigt.

**Akku automatisch laden:** Der Akkustand ist Regel-Auslöser **Messwert** („Haustür · Akku“). Zwei Regeln genügen:
„Akku unter 51 → Ladesteckdose ein“ und „Akku über 94 → Ladesteckdose aus“ (lädt von 50 bis 95 %).

Ereignisse für Regeln (Auslöser „Ereignis“): `locked`, `unlocked`, `unlatched`, `lockngo`, `motor_blocked`,
`door_open`, `door_closed`, `door_tampered`, `battery_low`, `ring` (Opener).

Befehle an ein schlafendes Schloss merkt sich die Cloud und sendet sie beim Aufwachen nach, aber nur begrenzt:
von Hand (App, Wandtafel, Sprachassistent) 5 Minuten, aus Regeln und Zeitplänen nur kurz (Standard 15 s, in der
Regel unter „Schlossbefehl gilt“ einstellbar). Danach wird der Befehl verworfen; auch der Broker stellt ihn dann nicht
mehr zu (MQTT-Ablaufzeit). Regeln mit **Sperre** (z. B. „Gesicht erkannt → öffnen“): Was während der Sperre erkannt
wird oder klingelt, ist verworfen – nach Ablauf der Sperre öffnet erst eine neue Erkennung, nichts wird nachgeholt.

**Öffnen über die Türfalle:** Hängt an derselben Tür ein elektrischer Türöffner an einem Shelly, kann „Öffnen“ ihn
auslösen statt des Schlosses (Karte des Schlosses → **⚙ Öffnen über …**). Das gilt überall: Wandtafeln, Türspion, Regeln,
App und Sprache. Ist die Tür abgeschlossen, schließt das Schloss nur auf; die Türfalle löst aus, sobald es
„aufgeschlossen“ meldet. Dauert das zu lange, löst sie nicht mehr aus: von Hand nach 90 s, aus Regeln und per Sprache
10 s nach Ablauf des Schlossbefehls. Ist der Zustand unklar oder der Shelly nicht erreichbar, öffnet das Schloss selbst. Der Impuls dauert so lange wie unter „Taster“ am Shelly eingestellt, sonst 3 s.

**Nicht bei offener Tür abschließen:** Zeitpläne, Regeln und nachgeholte Zeitpläne warten, solange die Tür offen
gemeldet ist, und schließen ab, wenn sie 20 s zu ist (höchstens 6 Stunden lang). Von Hand wird immer sofort abgeschlossen.
Unter **⚙ Türkontakt …** lässt sich statt des Nuki-Türsensors ein anderer Kontakt oder ein Shelly-Eingang wählen
(Eingang auf „Schalter“, vom Relais getrennt). Ist er nicht erreichbar, gilt der Türsensor des Schlosses, und ist auch der
unbekannt, wird abgeschlossen. Der Nuki-Türsensor kommt über WLAN und kann rund eine Minute nachhängen.

## Shelly Wall Display mit ShellyElevate

[ShellyElevate](https://github.com/RapierXbox/ShellyElevate) ersetzt die Shelly-App auf dem Wall Display (Android).
Installation per ADB (erstes Modell SAWD-0A1XX10EU1: ADB vorher über die serielle Konsole einschalten, siehe
[Jailbreak](https://github.com/RapierXbox/ShellyElevate/wiki/Jailbreak)).

1. ShellyElevate → Einstellungen → **Web**: URL `http://<Cloud-IP>:8080/`.
2. **MQTT**: Broker `tcp://<Cloud-IP>:1883`, Benutzer/Passwort wie `MQTT_USER`/`MQTT_PASS` der `.env`,
   Client-ID z. B. `shellyelevate-flur`, **Home-Assistant-Discovery aus**.
3. Die Cloud legt das Display als `elevate-flur` an (Relais 1 = `switch:0`, Relais 2 = Zeile `elevate-flur~1`).
   Temperatur/Feuchte/Helligkeit stehen als Fühler `temperature:0`, `humidity:0`, `illuminance:0` für Klima- und
   Rollladenregeln zur Verfügung.

Ereignisse für Regeln (Auslöser „Ereignis“): Wandtaster-Eingang `input:0` (`btn_down`/`btn_up`), Tasten `button:<n>`
und Ein/Aus-Taste `power:0` (`single_push`, `double_push`, `triple_push`, `long_push`), Wischen `screen:0` `swipe`.
API: `POST /api/elevate/<id>/display` mit `{"action": "wake|sleep|refresh|reboot|night_on|night_off|bri", "value": 0–255}`.
Der Raumregler-Wert (virtuelle Zahl) der Shelly-Firmware fällt mit ShellyElevate weg.

## Victron per Bluetooth (Instant Readout)

Victron-Geräte senden ihre Messwerte verschlüsselt in der Bluetooth-Werbung. Ein Shelly Gen2+/Gen3/Gen4 mit
Original-Firmware in Reichweite empfängt sie (Script `pagurus-victron`, Event `victron` über MQTT), die Cloud
entschlüsselt mit dem Schlüssel aus VictronConnect. Nur lesen.

1. Cloud → **Einstellungen → Andere Marken → Victron per Bluetooth**: Shelly wählen → **Als Victron-Empfänger einrichten**.
2. VictronConnect → Gerät → Zahnrad → ⋮ → **Produktinfo** → **Instant Readout über Bluetooth** einschalten →
   **Anzeigen** (Schlüssel, 32 Zeichen).
3. Das Gerät erscheint in der Liste der Cloud → **Schlüssel …** → eintragen. Danach gibt es `victron-<adresse>`.

## Anwesenheit (wer ist zuhause?)

Reiter **Automatik → Anwesenheit**: Personen anlegen und ihnen Geräte zuordnen. Eine Person ist zuhause, wenn eines
ihrer Geräte in den letzten *Weg nach* Minuten (Standard 10) gesehen wurde.

| Quelle | Wie | Hinweis |
|---|---|---|
| Handy im WLAN, Omada | Open API des Controllers (Globale Ansicht → Einstellungen → Plattform-Integration → Open API → Neue Anmeldedaten, Modus *Client*), Abfrage alle 30 s | zuverlässigste Quelle, schlafende Handys bleiben angemeldet; MAC aus der Liste wählen |
| Handy im WLAN, Ping | ICMP-Ping und offener TCP-Port (iPhone 62078), vorher mDNS-Weckpaket | braucht feste IP, eine Reservierung oder das DHCP-Add-on (IP per MAC) |
| Bluetooth | Shelly Gen2+/Gen3/Gen4 mit Script `pagurus-anwesenheit` (wie beim Victron-Empfänger) oder Bluetooth-Brücke `pagurus-ble-esp32` ab RiffOS 1.40.2 | Anhänger/Uhren mit fester Adresse, iBeacon (UUID, optional Major/Minor) oder am gesendeten Namen (Schlüsselfinder für Google „Mein Gerät finden“ wechseln die Adresse, der Name bleibt); Handys wechseln ihre Bluetooth-Adresse |
| Gesicht | Erkennung an einer Kamera (`face.<person>`) | zählt als „kommt nach Hause“ |
| URL | `…/hook/anwesenheit/<schlüssel>/home` bzw. `/away`, GET oder POST; OwnTracks (HTTP-Modus, POST ohne `/home`, Ereignis *transition*) | z. B. iOS-Kurzbefehl „WLAN verbunden“; von unterwegs nur mit VPN |
| Von Hand | Knöpfe *Zuhause* / *Weg* / *Automatisch* | gilt, bis die Geräte etwas anderes melden |

Meldungen (Hand, URL, Gesicht) und gemessene Geräte: Das Neuere gewinnt. **Gäste:** Personen mit Haken *Gast* oder der
Gäste-Modus (an, für 24 h, 3 Tage, 1 Woche) zählen als „jemand zuhause“ und „Gäste da“.

**Gegenstände (ab 1.123.0):** Mit Haken *Gegenstand* wird z. B. ein Schlüsselbund mit Bluetooth-Finder verfolgt: *da* /
*weg* mit dem Empfänger, der ihn am stärksten hört (grober Standort). Er zählt nicht als Person, „alle weg“ und „Haus
leer“ bleiben davon unberührt. Einrichten: Empfänger (Shelly) wählen, *In der Nähe suchen*, neue Person anlegen, Haken
*Gegenstand*, Bluetooth → Name aus der Liste. Zwei Finder mit gleichem Namen lassen sich nicht unterscheiden.

**Regeln:** Wenn *Anwesenheit* – Person kommt/geht, „Jemand kommt nach Hause (vorher alle weg)“, „Alle weg“, „Alle
Bewohner zuhause“, „Gäste kommen/weg“. Jede Regel und jeder Zeitplan hat außerdem **Nur wenn …** (jemand zuhause, alle
weg, Person zuhause/weg, Gäste da …). Für die Haustür per Gesicht: *Nur wenn Daniel weg oder gerade gekommen*
(höchstens N min zuhause) – öffnet beim Heimkommen, aber nicht beim Rausgehen, auch wenn das Handy schon in der
Einfahrt im WLAN ist.

**MQTT** (retain): `pagurus-cloud/anwesenheit/<person-id>` `{"name","home","since","via","guest","item"}` und
`pagurus-cloud/anwesenheit/haus` `{"anyone_home","all_home","guests","guest_mode","home":[…]}`. Push-Art
*Anwesenheit* (Einstellungen → Benachrichtigungen, je Empfänger, Standard aus). Abschalten: `ANWESENHEIT=0`.

**Haus-Abwesenheit („Haus leer“, ab 1.99.0):** Karte *Abwesenheit (Haus leer)*. Das Haus ist leer, wenn kein gewählter
Präsenz-/Bewegungsmelder in den letzten *ruhig*-Minuten (Standard 15) etwas gemeldet hat, kein Gerät aus *Belegt
solange an* läuft (z. B. TV/Receiver; mit Watt-Grenze für Messsteckdosen) und seitdem nichts von Hand betätigt wurde –
**und** dazu alle Handys weg sind **oder** tagsüber (Standard 07:00–22:00) seit 120 min nichts von Hand betätigt wurde.
*Von Hand* = Taster (Shelly-Eingang, BLU, Zigbee, RF), Licht/Schalter am Gerät, Alexa; Schalten durch Cloud, App,
Regeln, Zeitpläne, Timer zählt nicht. Heimkommen einer Person zählt als Betätigung. Regeln: Auslöser *Haus leer –
Abwesenheit beginnt* / *Haus wieder belegt*, Bedingung *Nur wenn Haus leer/belegt*; MQTT `…/haus` mit `house_away`,
`house_why`. Ohne Einrichtung gilt *Haus leer* = *alle weg*.

## FRITZ!DECT (FRITZ!Box)

Die Cloud fragt die FRITZ!Box über die AHA-HTTP-Schnittstelle ab (`/webservices/homeautoswitch.lua`, Anmeldung per
Session-ID). Keine zusätzliche Software, kein Port nach außen.

1. FRITZ!Box → **System → FRITZ!Box-Benutzer**: Benutzer anlegen (z. B. `pagurus`) mit dem Recht **Smart Home**.
2. Cloud → **Einstellungen → Andere Marken → FRITZ!DECT über die FRITZ!Box**: Adresse der Box (IP oder `fritz.box`),
   Benutzer, Kennwort, „Speichern & verbinden“. Die Tabelle darunter zeigt alle DECT-Geräte der Box.
3. Die Geräte erscheinen unter **Geräte** als `fritz-<AIN>` (Abfrage alle 15 s, einstellbar):

| FRITZ!-Gerät | In der Cloud |
|---|---|
| DECT 200/210, Smart Energy 200/250 | Schalter mit Leistung, Energie (Verbrauchsstatistik), Spannung |
| DECT 301/302, Comet DECT, Smart Thermo | Heizkörperregler: Ist/Soll, −/+, Komfort/Absenk, Boost, Aus = Frostschutz; Ist-Temperatur als Fühler |
| DECT 500 und HAN-FUN-Lampen | Licht mit Helligkeit |
| DECT 440, Repeater, Tür-/Fensterkontakte | Fühler (Temperatur, Feuchte, Kontakt) |

Schalten geht wie bei Shellys – also auch in Regeln, Szenen, Zeitplänen, Wandtafel und Matter. Ein Heizkörperregler
„an“ heißt Komforttemperatur, „aus“ heißt Frostschutz. Ereignisse für Regeln: `open`/`close` (Kontakte),
`window_open` (Regler). Wird ein FRITZ!-Gerät in der Cloud entfernt, bleibt es draußen, bis es in der Tabelle wieder
eingebunden wird. Rollläden (Rollotron) und Gruppen der Box werden nicht übernommen.
