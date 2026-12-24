// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Musik-Fernbedienung ESP32-8048S070 – gemeinsame Schnittstelle von Anzeige (musik_ui), Netz (musik_net) und
// RiffOS-Kern (src/musik_8048s070.h). Panel, Touch, Beleuchtung und LVGL-Task kommen aus der Gaesteanzeige
// (src/gast/gast_hw.cpp), der JPEG-Dekoder aus dem Tuerspion (src/tuer/tjpgd.c).
// Abgespielt wird nicht auf dem Display: die Pagurus Cloud (musik.py) steuert den Receiver bzw. die Tablets.
#pragma once
#include "../gast/gast.h"
#include <vector>

#ifdef MUSIK_CYD                 // kleines CYD 320x240, ESP32 ohne PSRAM: kleines Cover, Listen seitenweise ohne Bilder
#define M_COVER 100
#define M_THUMB 0
#define M_LIST_MAX 60
#else
#define M_COVER 280              // grosses Cover (quadratisch)
#define M_THUMB 56               // Cover in Listen
#define M_LIST_MAX 120           // so viele Listeneintraege haelt die Anzeige (2 Seiten der Cloud)
#endif

// ---------------- Einstellungen (NVS "musik") ----------------
struct TuerCfg {
  String cloud = "http://192.168.4.102:8080";      // Pagurus Cloud
  String key = "-";                                 // Tafel-Schluessel; "-" = Tafel ist in der Cloud an dieses Geraet gebunden
  // Bildschirm
  String mode = "motion";                           // always | motion (motion: hell bei Beruehrung/Bewegung)
  int bright = 80, dim = 15, nightBright = 5;
  String nightFrom = "22:30", nightTo = "06:30";
  int onSec = 120, dimSec = 600;                    // dimSec 0 = nie aus
  int pirPin = -1; bool pirInv = false;
  String motionTopic;
  bool sdCache = true;                              // Cover auf der SD-Karte zwischenspeichern
#ifdef MUSIK_CYD
  int panel = 0;                                    // 0 = erkennen, 1 = ILI9341, 2 = ST7789
  bool invert = false, rgb = false;                 // Farben umkehren / Rot und Blau tauschen
  int blPin = 0;                                    // Beleuchtung: 0 = selbst waehlen, 21 oder 27
  int tx0 = 200, tx1 = 3700, ty0 = 240, ty1 = 3800; // Touch-Rohwerte an den Bildraendern (5x auf die Uhr -> Touch)
#endif
};
extern TuerCfg tc;

// ---------------- Daten aus der Cloud (/wd/<key>/musik) – nur mit tuerDataLock() ----------------
struct MTarget { String id, n, r, k, bt; bool on = false; };
struct MInput { String code, name; };
struct MNow {
  String id, state, src, t, a, al, cover, err, input, bt;
  bool online = false, power = false, mute = false;
  int vol = -1, vmax = 98, step = 1, d = 0, pos = 0, i = 0, n = 0;
  uint32_t posAt = 0;                               // millis() beim Empfang von pos
};
struct MItem { String id, t, s, c, k; };

struct TuerData {
  bool ok = false; String err; uint32_t okAt = 0;   // letzte Antwort der Cloud
  String panel; bool control = false, nd = false, radio = false;
  std::vector<MTarget> targets;
  String sel;
  MNow now;
  uint32_t ver = 0;                                 // Aenderungszaehler (Zustand)
  // Liste (Antwort auf musikList)
  uint32_t listNo = 0, listDone = 0;                // Anfrage-Nr., beantwortet bis
  bool listAppend = false;
  String listTitle, listErr, listMsg;
  int listTotal = 0, listOff = 0;
  std::vector<MItem> items;
  // Befehle
  uint32_t actNo = 0, actDone = 0; String actErr;
  // Cover
  String coverKey; uint32_t coverNo = 0; uint32_t coverMs = 0; String coverErr; bool coverSd = false;
  uint32_t thumbs = 0;
};

// Netz (musik_net.cpp)
void tuerNetBegin();
void tuerDataLock();
void tuerDataUnlock();
TuerData& tuerData();
void tuerNetRefresh();                              // sofort neu fragen (z. B. nach Einstellungs-Aenderung)
String tuerDoorUrl();                               // <cloud>/wd/<schluessel>
void musikAct(const String& a, const String& v = "", int i = -1, bool shuffle = false, bool numeric = false);
void musikList(const String& k, const String& id = "", const String& q = "", int off = 0);   // Ergebnis in items
void musikThumbsWanted(int first, int count);        // diese Listenzeilen sind sichtbar (Cover nachladen)

// Anzeige (musik_ui.cpp, laeuft im LVGL-Task bzw. unter gastUiLock())
void musikUiCover(uint16_t* px, int w, int h, const String& key);   // grosses Cover (mit gastUiLock aufrufen)
void musikUiThumb(int row, uint16_t* px, const String& key);        // Cover einer Listenzeile (mit gastUiLock)

#ifdef MUSIK_CYD
void cydShotBand(uint16_t* out, int y, int h);      // Bildschirmfoto streifenweise (G_W x h Punkte)
bool cydTouchRaw(int& x, int& y);                   // Rohwerte der letzten Beruehrung, true = gerade gedrueckt
void tuerSaveCfg();
#endif

// Kern (musik_8048s070.h)
void tuerWakeUi();
