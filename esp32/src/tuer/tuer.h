// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Tuerspion ESP32-8048S070 – gemeinsame Schnittstelle von Anzeige (tuer_ui), Netz (tuer_net) und Pagurus-Kern
// (src/tuer_8048s070.h). Panel, Touch, Beleuchtung und LVGL-Task kommen aus der Gaesteanzeige (src/gast/gast_hw.cpp):
// deren Hardware-Einstellungen stehen in gc (GastCfg), Touch-/Bildschirm-Zustand in gs (GastSys).
#pragma once
#include "../gast/gast.h"
#include <vector>

#define T_IMG_W 640              // Kamerabild: so gross holt die Anzeige das Bild von der Cloud (Seitenverhaeltnis bleibt)
#define T_IMG_H 360
#define T_RECENT 8

// ---------------- Einstellungen (NVS "tuer") ----------------
struct TuerCfg {
  String cloud = "http://192.168.4.102:8080";      // Pagurus Cloud
  String key = "-";                                 // Tafel-Schluessel; "-" = Tafel ist in der Cloud an dieses Geraet gebunden
  int ringSec = 90;                                 // Kamerabild nach dem Klingeln so lange zeigen
  int viewSec = 60;                                 // Kamera von Hand: so lange ohne Beruehrung
  int frameMs = 300;                                // Mindestabstand zwischen zwei Bildern
  // Bildschirm
  String mode = "motion";                           // always | motion (motion: hell bei Klingeln/Beruehrung/Bewegung)
  int bright = 80, dim = 10, nightBright = 5;
  String nightFrom = "22:00", nightTo = "06:30";
  int onSec = 60, dimSec = 300;                     // dimSec 0 = nie aus
  int pirPin = -1; bool pirInv = false;
  String motionTopic;
};
extern TuerCfg tc;

// ---------------- Daten aus der Cloud (/wd/<key>/door) – nur mit tuerDataLock() ----------------
struct TLock {
  bool ok = false;                                  // Tafel hat ein Schloss
  String id, name, txt, doorTxt, pending;
  bool online = false, sleep = false, batCrit = false, opener = false;
  int state = -1, door = -1, bat = -1;
};
struct TCam { String id, name, snap; bool online = false; };
struct TFace { String cam, name; bool known = false; };
struct TEvent {
  uint32_t seq = 0; time_t ts = 0;
  String kind, cam, name, what, person;            // kind ring|face; name = Klingel bzw. Kamera
  bool known = false;
  std::vector<String> faces;                        // Klingeln: gerade erkannte Personen ("" = unbekannt)
};

struct TuerData {
  bool ok = false; String err; uint32_t okAt = 0;   // letzte Antwort der Cloud
  String panel; bool control = false, pin = false;
  TLock lock;
  std::vector<TCam> cams;
  std::vector<TFace> faces;                         // gerade im Bild erkannte Gesichter
  std::vector<TEvent> recent;                       // Klingeln/Gesichter, neueste zuletzt
  uint32_t ver = 0;                                 // Aenderungszaehler
  // Klingeln (fuer die Anzeige)
  uint32_t ringNo = 0, ringAt = 0; String ringName; std::vector<String> ringCams;
  // Kamera
  String camId; uint32_t camFrames = 0, camAt = 0; String camErr; float fps = 0; int camW = 0, camH = 0; uint32_t decMs = 0, getMs = 0;
  // Schlossbefehl
  uint32_t actNo = 0; String actState, actMsg;      // actState: busy | ok | queued | error | pin
};

// Netz (tuer_net.cpp)
void tuerNetBegin();
void tuerDataLock();
void tuerDataUnlock();
TuerData& tuerData();
void tuerNetRefresh();                              // sofort neu fragen (z. B. nach Einstellungs-Aenderung)
void tuerCamWant(const String& cam);                // Bilder dieser Kamera holen ("" = keine)
void tuerAction(const String& v, const String& pin);  // unlatch | unlock | lock an das Schloss der Tafel
String tuerDoorUrl();

// Anzeige (tuer_ui.cpp, laeuft im LVGL-Task bzw. unter gastUiLock())
void tuerUiImage(uint16_t* px, int w, int h);       // neues Kamerabild zeigen (mit gastUiLock aufrufen)
void tuerUiShowCam(const String& cam, int sec);     // Kameraansicht oeffnen (von RPC; aus beliebigem Task)
bool tuerUiViewOpen();

// Kern (tuer_8048s070.h)
void tuerWakeUi();                                  // Bildschirm hell (Klingeln, Kamera, PIN)
