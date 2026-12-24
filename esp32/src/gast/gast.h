// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Gaesteanzeige ESP32-8048S070 – gemeinsame Schnittstelle von Anzeige (gast_hw/gast_ui), Daten (gast_data)
// und Pagurus-Kern (src/gast_8048s070.h, in main.cpp eingebunden).
#pragma once
#include <Arduino.h>
#include <vector>
#include <time.h>

#ifdef MUSIK_CYD
#include "../musik/cyd_board.h"      // kleines CYD 320x240 (Musik-Fernbedienung)
#else
// ---------------- Board: Sunton ESP32-8048S070 (C = kapazitiver Touch GT911) ----------------
#define G_W 800
#define G_H 480
#define G_PIN_BL     2            // Hintergrundbeleuchtung (PWM)
#define G_PIN_HSYNC  39
#define G_PIN_VSYNC  40
#define G_PIN_DE     41
#define G_PIN_PCLK   42
#define G_TOUCH_SDA  19
#define G_TOUCH_SCL  20
#define G_TOUCH_RST  38           // INT ist ab Werk nicht verbunden (nur per Loetbruecke an GPIO18)
#define G_PIN_SD_CS  10           // microSD (SPI)
#define G_PIN_SD_MOSI 11
#define G_PIN_SD_SCK 12
#define G_PIN_SD_MISO 13
#define G_PIR_DEF    17           // Stecker P4/P5: IO18, IO17, 3,3 V, GND
#endif

// ---------------- Einstellungen (NVS "gast") ----------------
struct GastCfg {
  // Inhalt
  String title = "Herzlich willkommen";
  String eyebrow = "Haus Elbstrom · Ferienwohnung Nr. 5 · Cuxhaven-Döse";
  String footer = "Wir wünschen Ihnen einen schönen Aufenthalt an der Nordsee!";
  String wlanUrl;                                   // gaeste_wlan.py --web: http://<LXC>:8080/tv/<token>.json
  String ssid = "Wohnung_5", pass;                  // festes WLAN, wenn keine Schnittstelle (oder als Name-Vorgabe)
  String heuteUrl = "https://fewo-elbstrom.de/heute.php";
  String mappeUrl = "https://fewo-elbstrom.de/gaestemappe/";
  int pageSec = 15;                                 // Sekunden je Seite "Gut zu wissen"
  int showSec = 120;                                // Diashow (Fotos von SD /bilder) nach so vielen s ohne Beruehrung, 0 = aus
  int slideSec = 10;                                // Sekunden je Foto
  // Bildschirm
  String mode = "always";                           // always | motion
  int bright = 80, dim = 15, nightBright = 10;       // Prozent
  String nightFrom = "22:00", nightTo = "07:00";    // gleich = keine Nacht
  int onSec = 300, dimSec = 600;                    // nach Bewegung/Beruehrung hell, dann gedimmt, dann aus (dimSec 0 = nie aus)
  // Bewegungsmelder
  int pirPin = G_PIR_DEF; bool pirInv = false;
  String motionTopic;                               // MQTT-Topic eines anderen Melders (optional)
  // Technik
  bool rot180 = false, tSwap = false, tMirX = false, tMirY = false;
  int pclkMhz = 14;
};
extern GastCfg gc;

// ---------------- Laufzeit-Zustand fuer Anzeige ----------------
struct GastSys {
  volatile bool staUp = false, apActive = false, mqUp = false, updating = false, hasSsid = false;
  volatile bool screenOff = false;                 // Beleuchtung aus: erste Beruehrung weckt nur
  volatile bool touchWake = false;                 // gesetzt vom Touch, abgeholt vom Kern
  volatile uint32_t lastTouch = 0;                 // millis() der letzten Beruehrung
  volatile bool refresh = false;                   // Daten sofort neu holen
  volatile bool cfgChanged = false;                // Texte/Seitenzeit geaendert -> Anzeige neu
  volatile int level = 0;                          // aktuelle Helligkeit %
  volatile bool sdOk = false; volatile uint32_t sdMb = 0; volatile int fotos = 0;   // SD-Karte, Anzahl /bilder/*.jpg
  char ip[16] = "", apSsid[33] = "", devId[40] = "", ver[16] = "";
};
extern GastSys gs;

// ---------------- Daten ----------------
struct GWlan {
  bool ok = false, cached = false, aktiv = false, fixed = false;
  String ssid, pass, sec = "WPA", qr, gast, anreise, abreise, ab, bis, naechsteAnreise;
  time_t wechsel = 0;
};
struct GDay { bool ok = false; float min = NAN, max = NAN, wind = NAN; int regen = -1; String icon; };
struct GWeather { bool ok = false; float temp = NAN, wind = NAN; int dir = -1; String icon; GDay heute, morgen; };
struct GTide {
  bool ok = false, steigt = false; int cm = 0;
  time_t nextHW = 0, nextNW = 0;
  std::vector<time_t> t; std::vector<int16_t> v;   // Messreihe (5 min, ~48 h)
};
struct GCard { String title, text; };
struct GSrc { uint32_t at = 0; String err; uint32_t ver = 0; };   // letzter Erfolg (millis), Fehler, Aenderungszaehler

struct GastData {
  GWlan wlan; GWeather wx; GTide tide; std::vector<GCard> cards; bool cardsNet = false;
  GSrc sWlan, sHeute, sMappe;
};

// Daten (gast_data.cpp) – Zugriff nur mit gastDataLock()
void gastSdBegin();                                  // SD-Karte einbinden, /bilder lesen (ohne Karte: nichts)
void gastSdScan();
String gastSdFoto(int i);                            // "S:bilder/name.jpg" fuer LVGL
void gastDataBegin();                               // Cache laden, Abruf-Task starten
void gastDataLock();
void gastDataUnlock();
GastData& gastData();
void gastTideUpdate(time_t now);                    // naechste Hoch-/Niedrigwasser neu rechnen (mit Lock aufrufen)

// Anzeige (gast_hw.cpp / gast_ui.cpp)
bool gastHwBegin();                                 // Panel, Touch, LVGL, Task
void gastBacklight(int pct);                        // 0..100 (sofort)
void gastUiLock();
void gastUiUnlock();
void gastUiBegin();                                 // Bildschirme anlegen (mit Lock)
String gastTouchInfo();
void gastLvStats(uint32_t& maxMs, uint32_t& frames);  // seit letztem Aufruf: laengster lv_timer_handler, Durchlaeufe
uint16_t* gastScreenCopy();                         // Bild als RGB565 (PSRAM, mit free() freigeben)

// Hilfen (gast_data.cpp)
String gIconText(const String& icon);
int gBft(float kmh);
const char* gHimmel(int deg);
String gHHMM(time_t t);
String gDayWord(time_t t);                          // heute / morgen / Mo 08.12.
String gDatumLang(time_t t);
String gDateDe(const String& iso, bool weekday);    // 2026-12-09 -> 09.12. bzw. Mi., 9.12.
bool gTimeValid();
