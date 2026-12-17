# Außenstelle mit Raspberry Pi

> **Beta:** RiffOS (Pagurus OS, Pagurus Cloud, Apps und Werkzeuge) ist in der **Beta-Phase**. Es läuft im Alltag,
> aber einzelne Funktionen sind noch nicht auf jeder Hardware getestet und können sich noch ändern.
> Vor Updates eine Sicherung machen; Fehler bitte als Issue melden.

Draußen hinter Plexiglas: ein helles 10,1″-Display (1280 × 800, hochkant) am Raspberry Pi zeigt die
Außenstellen-Seite der Pagurus Cloud (ab 1.74.0): Begrüßung und Uhr, nach dem Klingeln „Bitte warten“ und
die Nachricht, die man drinnen an einer Station antippt. Die Klingeltaster hängen direkt am Pi.
Der Pi ist auch die Türsprechstelle: Lautsprecher und Mikrofon an einer USB-Soundkarte, gleiches Protokoll wie
das ESP32 Audio Kit (UDP 7070, Wechselsprechen), die Tablets sprechen ihn ohne Update an. Beim Klingeln spielt
er draußen einen Gong.

## Teile

| Teil | Hinweis |
|---|---|
| Raspberry Pi 3 Model B+ (1 GB) | reicht für die Außenstellen-Seite im Kiosk, hat LAN, normales HDMI und 4 × USB; Pi 4/5 gehen auch |
| Kühlkörper/Gehäuse mit Lüfter | hinter Plexiglas wird es warm, Display mit 1200 nits heizt mit |
| microSD 32 GB, „High Endurance“ | läuft rund um die Uhr |
| HDMI-Kabel, kurz (beim Pi 4/5: Micro-HDMI → HDMI) | |
| Display 10,1″ 1280 × 800, 1200 nits, mit HDMI-Treiberplatine | Versorgung laut Platine, meist **12 V**, mit voller Helligkeit ca. 1,5–2 A |
| Netzteil 12 V, 3–4 A + Step-down 12 → 5 V, 3 A mit **Micro-USB**-Kabel für den Pi 3B+ | ein Netzteil für beides; oder getrennt: 12 V fürs Display, Pi-Netzteil 5,1 V/2,5 A Micro-USB |
| Netzwerkkabel (besser als WLAN) | optional PoE-Splitter 12 V, wenn am Einbauort nur LAN liegt |
| Klingeltaster (Schließer), bis 4 Stück | je Taster ein GPIO gegen GND |
| USB-Soundkarte mit Mikrofoneingang (z. B. Ugreen/Sabrent USB-Audio, C-Media-Chip) | Ton rein und raus |
| Verstärker-Platine 5 V, z. B. PAM8403 (2 × 3 W) | Eingang an den Kopfhörerausgang der USB-Karte, 5 V vom Step-down |
| Außenlautsprecher 4–8 Ω, 3 W, wetterfest (IP65), ca. 50–70 mm | hinter Gitter/Löcher, nicht hinter das Plexiglas |
| Elektret-Mikrofon mit Kabel (Klinke 3,5 mm) oder Mikrofon-Modul | hinter eine kleine Öffnung, mit Schaumstoff gegen Wind |

## Verkabelung Taster

Jeder Taster zwischen GPIO und GND, der interne Pull-up ist an. Voreinstellung:

| Taster | GPIO | Pin | GND |
|---|---|---|---|
| 1 | 17 | 11 | Pin 9 |
| 2 | 27 | 13 | Pin 14 |
| 3 | 22 | 15 | Pin 20 |
| 4 | 23 | 16 | Pin 25 |

Leitung länger als etwa 3 m: am Pi je Taster 1 kΩ in Reihe und 100 nF vom GPIO nach GND. Beleuchtete Taster:
LED getrennt versorgen, nie an die 3,3-V-GPIOs. Keine Fremdspannung an die GPIOs, sonst Optokoppler.

## Einrichten

1. Raspberry Pi OS **Lite** (64 bit, Bookworm) mit dem Raspberry Pi Imager auf die Karte: Benutzer, SSH dort eintragen (Pi 3B+ am LAN-Kabel).
2. Auf dem Pi:
   ```
   curl -fsSL https://raw.githubusercontent.com/riffos-dev/pagurus/main/aussen-pi/install.sh | sudo bash -s http://192.168.4.102:8080
   ```
3. In der Cloud je Taster eine Klingel anlegen: Kameras → Klingel → *Klingel hinzufügen*, Gerät „nur URL-Aufruf“,
   Stationen anhaken. Die angezeigte Adresse `…/hook/ring/<schlüssel>` in `/etc/pagurus-aussen.json` beim
   passenden GPIO eintragen.
4. Cloud: Einstellungen → Wandtafeln → neue Tafel, Art **Außenstelle**, Gerät „feste IP …“ = IP des Pi
   (im Router fest vergeben).
5. `sudo reboot` – der Pi startet direkt in die Außenstellen-Seite (hochkant).

Test eines Tasters ohne Drücken: `python3 /opt/pagurus-aussen/klingel.py --test 0`
Log der Taster: `journalctl -u pagurus-klingel -f`

## Ton

- `arecord -l` und `aplay -l` zeigen den Namen der USB-Karte (meist `Device`), in `/etc/pagurus-aussen.json`
  unter `audio` als `plughw:CARD=<Name>,DEV=0` für `in` und `out` eintragen.
- Pegel: `alsamixer` → F6 USB-Karte, Mikrofon hoch, AGC aus; Lautstärke am PAM8403 bzw. in alsamixer.
- Cloud: bei der Außenstelle *ist auch Türsprechstelle* anhaken. Die Tablets zeigen dann „Hören“ /
  „Halten zum Sprechen“ für den Pi. Hängt an einer Tafel ein ESP32 Audio Kit als Kachel, hat das Vorrang.
- Log: `journalctl -u pagurus-sprech -f` (Gesprächsende mit Paketzahlen, Verlusten, Aussetzern).

## Einstellungen `/etc/pagurus-aussen.json`

- `rotate`: Drehung des Bildes, 90 (Standard, hochkant), 270 andersherum, 0 quer.
- `buttons`: Liste aus `gpio`, `name`, `url` (Klingel-Adresse der Cloud).
- `bounce_ms` (Entprellen), `hold_ms` (so lange muss gedrückt sein, gegen Störimpulse).
- `audio`: `out`/`in` (ALSA-Gerät), `mic_gain` (Faktor), `hold_ms` (Pause nach dem Tablet-Ton, bevor der Pi
  wieder sendet), `ding`/`ding_vol` (Gong draußen beim Klingeln).

## Gut zu wissen

- Die Seite dunkelt nach 3 Minuten ohne Ereignis ab (schwarzes Bild). Die Hintergrundbeleuchtung des Displays
  bleibt dabei an; nachts dimmen ginge nur über die Helligkeitstasten bzw. den PWM-Eingang der Treiberplatine.
- Ist die Cloud beim Start nicht erreichbar, wartet die Startseite und versucht es alle 5 s neu.
- Mit SSH bleibt der Pi normal bedienbar; der Kiosk läuft nur auf dem Bildschirm (tty1).
