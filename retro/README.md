# RiffOS Retro – Retrokonsole auf dem Sunton ESP32-8048S070 (Test)

Retro-Go ([ducalex/retro-go](https://github.com/ducalex/retro-go), GPLv2) mit einem eigenen Geräteziel
`esp32-8048s070` für das 7"-Board, auf dem auch Türspion und Gästeanzeige laufen. Kein Pagurus-Release,
nur ein Test. Der Code liegt als Patch gegen einen festen Retro-Go-Stand hier, Retro-Go selbst wird beim
Bauen geholt.

## Was der Patch macht

| Datei | Inhalt |
|---|---|
| `targets/esp32-8048s070/` | Pins, Panel-Timing, SD (SPI2), I2S (MAX98357: BCLK 0, WS 18, DATA 17), Sprache Deutsch, Partitionen für 16 MB |
| `drivers/display/rgb_panel.h` | RGB-Panel über `esp_lcd` (IDF 5.3), Bildspeicher 800×480 im PSRAM, zwei Bounce-Puffer à 10 Zeilen, Bounce-Interrupt auf Kern 1. Retro-Go sieht nur die Mitte (512×480, `RG_SCREEN_VISIBLE_AREA`), alles andere wird abgeschnitten |
| `drivers/display/rgb_pad.h` | Touch-Gamepad links/rechts (Grafik mit Kantenglättung, Treffer, gedrückte Tasten blau) |
| `rgb_touchpad_read()` | GT911 über I2C 19/20, Reset 38, bis 5 Finger, 8-Wege-Steuerkreuz, A+B gleichzeitig |
| `rg_input.c` | Touch-Gamepad als Eingabetreiber (`RG_GAMEPAD_TOUCHPAD`) |
| `rg_network.c` | WLAN nimmt bei gleicher SSID den stärksten AP (Omada) |
| `tools/pad_preview.c` | Gamepad am PC rendern und Trefferzonen prüfen |
| `rg_system.c` | Uhr ohne WLAN: unplausible RTC-Zeit wird durch die Bauzeit ersetzt |
| `stella-go/` | Neue App **Atari 2600**: Kern aus Stella 3.9.3, eigene Anpassungsschicht (`components/stella/port/`: Konsole, Ton, Spielstände, Einstellungen ohne OSystem/SDL), Startseiten-Reiter `a26` |

Aufteilung des Panels:

```
 0        144                         656       800
 +---------+---------------------------+---------+
 | MENÜ    |                           | OPTION  |
 | SELECT  |   Retro-Go 512×480        | START   |
 |         |   (NES 2×, GB 3,2×,       |      A  |
 |   ✚     |    SMS 2×)                |   B     |
 +---------+---------------------------+---------+
```

Panel: 16 MHz Pixeltakt, Herstellertiming (HSYNC 30/16/210, VSYNC 13/10/22), etwa 29 Hz.
Datenpins wie `esp32/src/gast/gast_hw.cpp` (auf dem Gerät farbrichtig geprüft).

## Atari 2600 (stella-go)

Der Emulationskern ist Stella 3.9.3 (GPLv2+, Stand 2014, schlank genug für den ESP32-S3).
`build.sh` holt `stella_3.9.3.orig.tar.gz` aus dem Debian-Snapshot-Archiv (SHA-256 geprüft), entpackt nur
die nötigen Dateien nach `stella-go/components/stella/stella/` und spielt `stella-3.9.3-esp32.patch` ein:
ohne C++-Exceptions, 32-Bit-Typen für IDF 5, Datenbank-Tabelle im Flash, große TIA-Tabelle im PSRAM, C++20.

Modultyp, Controller, NTSC/PAL und Nachleuchten kommen aus Stellas eingebauter Datenbank (MD5).
Tasten: Steuerkreuz/A = Joystick und Feuer, B = zweiter Knopf (Booster-Grip/Genesis, sonst auch Feuer),
START = Reset, SELECT = Select. Schwierigkeit links/rechts, Farbe/SW und Nachleuchten unter OPTION.

`tools/mk_a26_testrom.py` erzeugt `riffos-test.a26`, ein eigenes 4-KB-Testprogramm (Farbverlauf, Rahmen,
bewegliches Symbol, Ton auf Feuer) zum Prüfen von Bild, Ton und Tasten.

## Bauen

```
./build.sh test2
```

Braucht Docker (Image `espressif/idf:v5.3.2`) und Netz für GitHub und snapshot.debian.org. Ergebnis:
`out/riffos-retro-8048s070-test2-factory.bin`, ab 0x0 mit 460800 Baud flashen.

Stella-Anpassung ändern: Dateien unter `work/retro-go/stella-go/components/stella/stella/` bearbeiten und
den Unterschied zum Original als `stella-3.9.3-esp32.patch` speichern (Pfade `a/emucore/…`, `-p1`).

Patch ändern: `work/retro-go` bearbeiten, committen, dann
`git -C work/retro-go format-patch -1 --stdout > retro-go-8048s070.patch`.
Labels des Gamepads neu erzeugen: `python3 tools/mk_pad_labels.py components/retro-go/drivers/display/rgb_pad_labels.h`.

## Lizenz

Retro-Go und dieser Patch: GPLv2. Stella: GPLv2 oder später. Das Flashpaket enthält Patches,
Bauskript und Lizenztexte.
