// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// Messchip CSE7766 / HLW8032: sendet von selbst rund alle 50 ms ein 24-Byte-Telegramm (4800 Baud, 8E1) an RX (GPIO3).
//   0     Zustand: 0x55 = ok, 0xAA = Chip nicht kalibriert, 0xFx = Messwert(e) ausserhalb des Bereichs
//         (Bit 3 Spannung, Bit 2 Strom, Bit 1 Leistung, Bit 0 Koeffizienten defekt)
//   1     0x5A
//   2..19 je 3 Byte: Koeffizient/Periodendauer fuer Spannung, Strom, Leistung  -> Wert = Koeffizient / Periode
//   20    Bit 6/5/4: Messung von Spannung/Strom/Leistung abgeschlossen;  21/22 CF-Impulse
//   23    Pruefsumme = Summe der Bytes 2..22
#include <Arduino.h>
#include <ArduinoJson.h>

namespace cse {

uint8_t buf[24]; uint8_t pos = 0;
float volt = NAN, amp = 0, watt = 0;
uint32_t lastMs = 0, frames = 0, bad = 0, idle = 0;
uint32_t raw[6];                         // Koeffizient/Periode Spannung, Strom, Leistung (Diagnose)
uint8_t lastSt = 0; uint16_t cf = 0;

static uint32_t u24(int i) { return ((uint32_t)buf[i] << 16) | ((uint32_t)buf[i + 1] << 8) | buf[i + 2]; }
static float ratio(int i) { uint32_t t = u24(i + 3); return t ? (float)u24(i) / t : 0; }

inline void parse() {
  uint8_t st = buf[0], adj = buf[20];
  bool range = (st & 0xF0) == 0xF0;
  if (st == 0xAA || (range && (st & 0x01))) { bad++; return; }
  for (int i = 0; i < 6; i++) raw[i] = u24(2 + 3 * i);
  lastSt = st; cf = (buf[21] << 8) | buf[22];
  if (range && (st & 0x08)) volt = 0; else if (adj & 0x40) volt = ratio(2);
  if (range && (st & 0x02)) { watt = 0; amp = 0; idle++; }            // keine Last
  else {
    if (adj & 0x10) watt = ratio(14);
    if (range && (st & 0x04)) amp = 0; else if (adj & 0x20) amp = ratio(8);
  }
  lastMs = millis(); frames++;
}

inline void begin() { Serial.begin(4800, SERIAL_8E1, SERIAL_RX_ONLY); }

inline void loop() {
  while (Serial.available()) {
    uint8_t b = Serial.read();
    if (pos == 0 && b != 0x55 && b != 0xAA && (b & 0xF0) != 0xF0) continue;
    if (pos == 1 && b != 0x5A) { pos = 0; if (b == 0x55 || b == 0xAA || (b & 0xF0) == 0xF0) buf[pos++] = b; continue; }
    buf[pos++] = b;
    if (pos < 24) continue;
    pos = 0;
    uint8_t sum = 0;
    for (int i = 2; i < 23; i++) sum += buf[i];
    if (sum == buf[23]) parse(); else bad++;
  }
}

inline void diag(JsonObject o) {
  o["frames"] = frames; o["bad"] = bad; o["idle"] = idle; o["state"] = lastSt; o["cf"] = cf;
  JsonArray a = o["raw"].to<JsonArray>(); for (uint32_t v : raw) a.add(v);
  o["volt"] = volt; o["amp"] = amp; o["watt"] = watt;
}

inline bool ok() { return lastMs ? millis() - lastMs < 10000 : millis() < 10000; }

}  // namespace cse
