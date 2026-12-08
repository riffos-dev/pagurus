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

## Bauen

```
./build.sh test1
```

Braucht Docker (Image `espressif/idf:v5.3.2`) und Netz für GitHub. Ergebnis:
`out/riffos-retro-8048s070-test1-factory.bin`, ab 0x0 mit 460800 Baud flashen.

Patch ändern: `work/retro-go` bearbeiten, committen, dann
`git -C work/retro-go format-patch -1 --stdout > retro-go-8048s070.patch`.
Labels des Gamepads neu erzeugen: `python3 tools/mk_pad_labels.py components/retro-go/drivers/display/rgb_pad_labels.h`.

## Lizenz

Retro-Go und dieser Patch: GPLv2. Das Flashpaket enthält Patch, Bauskript und Lizenztext.
