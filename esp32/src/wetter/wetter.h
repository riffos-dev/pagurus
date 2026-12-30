// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Wetterstation 7" ESP32-8048S070 – gemeinsame Schnittstelle von Anzeige (wetter_ui), Netz (wetter_net) und RiffOS-Kern
// (src/musik_8048s070.h mit DEV_WETTER). Panel, Touch, Beleuchtung und LVGL-Task kommen aus src/gast/gast_hw.cpp.
// Werte liefert die Pagurus Cloud (wetter.py) ueber eine Wandtafel, die Uhr laeuft per NTP im Geraet.
#pragma once
#include "../gast/gast.h"

// ---------------- Einstellungen (NVS "musik", damit sie beim Wechsel von der Musik-Fernbedienung bleiben) ----------------
struct TuerCfg {
  String cloud = "http://192.168.4.102:8080";      // Pagurus Cloud
  String key = "-";                                 // Tafel-Schluessel; "-" = Tafel ist in der Cloud an dieses Geraet gebunden
  String mode = "always";                           // always | motion (motion: hell bei Beruehrung/Bewegung)
  int bright = 80, dim = 15, nightBright = 30;
  String nightFrom = "22:30", nightTo = "06:30";
  int onSec = 120, dimSec = 600;                    // dimSec 0 = nie aus
  int pirPin = -1; bool pirInv = false;
  String motionTopic;
  bool sdCache = true;                              // nur Musik-Fernbedienung, Wert bleibt erhalten
};
extern TuerCfg tc;

// ---------------- Daten aus der Cloud (/wd/<key>/wetter) – nur mit tuerDataLock() ----------------
#define W_NONE 9                                    // Tendenz unbekannt (sonst -1, 0, 1)
struct WSide { String n; float t = NAN; int rh = -1; int tt = W_NONE, rt = W_NONE; bool wx = false; };
struct WWeather { bool ok = false; String sym, txt; int hpa = 0, tend = W_NONE, rain = -1; float max = NAN, min = NAN; };

struct TuerData {
  bool ok = false; String err; uint32_t okAt = 0;   // letzte Antwort der Cloud
  String panel;
  WSide out, in; WWeather wx;
  uint32_t ver = 0;                                 // Aenderungszaehler
};

void tuerNetBegin();
void tuerDataLock();
void tuerDataUnlock();
TuerData& tuerData();
void tuerNetRefresh();                              // sofort neu fragen
String tuerDoorUrl();                               // <cloud>/wd/<schluessel>
void tuerWakeUi();
