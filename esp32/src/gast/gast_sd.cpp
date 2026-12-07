// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Gaesteanzeige: SD-Karte (SPI, Slot auf der Rueckseite) fuer die Foto-Diashow. Ohne Karte passiert nichts.
#include "gast.h"
#include <SD.h>
#include <SPI.h>
#include <vector>

static SPIClass sdSpi(FSPI);
static std::vector<String> fotos;
static SemaphoreHandle_t fMtx;

static bool isJpg(String n) {
  n.toLowerCase();
  return (n.endsWith(".jpg") || n.endsWith(".jpeg")) && !n.startsWith(".") && !n.startsWith("_");
}

void gastSdScan() {
  std::vector<String> v;
  if (gs.sdOk) {
    File d = SD.open("/bilder");
    if (d && d.isDirectory()) {
      for (File f = d.openNextFile(); f && v.size() < 200; f = d.openNextFile()) {
        String n = f.name();
        int s = n.lastIndexOf('/'); if (s >= 0) n = n.substring(s + 1);
        if (!f.isDirectory() && isJpg(n)) v.push_back(n);
        f.close();
      }
    }
    if (d) d.close();
    std::sort(v.begin(), v.end());
  }
  xSemaphoreTake(fMtx, portMAX_DELAY); fotos = v; gs.fotos = v.size(); xSemaphoreGive(fMtx);
  Serial.printf("[gast] SD: %s, %d Fotos in /bilder\n", gs.sdOk ? "ok" : "keine Karte", (int)v.size());
}

String gastSdFoto(int i) {
  String r;
  xSemaphoreTake(fMtx, portMAX_DELAY);
  if (!fotos.empty()) r = "S:bilder/" + fotos[((i % fotos.size()) + fotos.size()) % fotos.size()];
  xSemaphoreGive(fMtx);
  return r;
}

void gastSdBegin() {
  fMtx = xSemaphoreCreateMutex();
  sdSpi.begin(G_PIN_SD_SCK, G_PIN_SD_MISO, G_PIN_SD_MOSI, G_PIN_SD_CS);
  gs.sdOk = SD.begin(G_PIN_SD_CS, sdSpi, 20000000, "/sd", 4);
  if (gs.sdOk) gs.sdMb = SD.cardSize() / (1024 * 1024);
  gastSdScan();
}
