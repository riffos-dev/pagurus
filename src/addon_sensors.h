// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// Fuehler am Shelly-Temperatur-Add-on (Gen1, Shelly 1 / 1PM): bis zu 3 x DS18B20 (1-Wire) oder 1 x DHT22/AM2302.
// Das Add-on fuehrt die Datenleitung getrennt: GPIO0 = Ausgang (zieht DATA nach GND bzw. gibt sie frei),
// GPIO3 = Eingang (liest DATA). Zeiten wie Tasmota im „Dual-Pin“-Betrieb (ds18x20.ino, dht.ino).
// Zeitkritische Teile laufen aus dem IRAM mit eigener Warteschleife (Taktzaehler) und kurz gesperrten Interrupts.
#include <Arduino.h>

namespace xs {

uint8_t pOut = 0, pIn = 3;
bool outInv = false;          // true: Leitung wird mit LOW freigegeben (Add-on-Ausgang invertiert)
uint32_t cyc = 80;            // Takte pro Mikrosekunde

inline void begin(uint8_t out, uint8_t in, bool inv) { pOut = out; pIn = in; outInv = inv; cyc = ESP.getCpuFreqMHz(); }

static inline void IRAM_ATTR lineLow()  { if (outInv) GPOS = (1UL << pOut); else GPOC = (1UL << pOut); }
static inline void IRAM_ATTR lineFree() { if (outInv) GPOC = (1UL << pOut); else GPOS = (1UL << pOut); }
static inline uint8_t IRAM_ATTR lineRead() { return (GPI >> pIn) & 1; }
static inline void IRAM_ATTR wus(uint32_t us) {
  uint32_t s = ESP.getCycleCount(), n = us * cyc;
  while (ESP.getCycleCount() - s < n) {}
}

// ---------- 1-Wire ----------
// Reset + Anwesenheitsimpuls. false = kein Fuehler (oder Leitung haengt auf LOW, z. B. Taster gedrueckt)
static bool IRAM_ATTR owReset() {
  lineFree();
  uint8_t tries = 125;
  while (!lineRead()) { if (--tries == 0) return false; wus(2); }
  lineLow();
  wus(480);
  uint32_t ps = xt_rsil(15);              // Interrupts aus
  lineFree();
  wus(70);
  uint8_t r = !lineRead();
  xt_wsr_ps(ps);
  wus(410);
  return r;
}

static void IRAM_ATTR owWriteBit(uint8_t v) {
  uint32_t ps = xt_rsil(15);
  lineLow();
  wus(v ? 10 : 65);
  lineFree();
  xt_wsr_ps(ps);
  wus(v ? 55 : 5);
}

static uint8_t IRAM_ATTR owReadBit() {
  uint32_t ps = xt_rsil(15);
  lineLow();
  wus(3);
  lineFree();
  wus(10);
  uint8_t r = lineRead();
  xt_wsr_ps(ps);
  wus(53);
  return r;
}

static void owWrite(uint8_t b) { for (int i = 0; i < 8; i++) owWriteBit((b >> i) & 1); }
static uint8_t owRead() { uint8_t r = 0; for (int i = 0; i < 8; i++) if (owReadBit()) r |= 1 << i; return r; }

static uint8_t crc8(const uint8_t* d, int n) {   // Dallas/Maxim, Polynom 0x31 (gespiegelt 0x8C)
  uint8_t c = 0;
  while (n--) {
    uint8_t b = *d++;
    for (int i = 0; i < 8; i++) { uint8_t mix = (c ^ b) & 1; c >>= 1; if (mix) c ^= 0x8C; b >>= 1; }
  }
  return c;
}

// Alle Fuehler am Bus suchen (Search ROM, Maxim AN187). Liefert die Anzahl gueltiger Adressen.
static int owSearch(uint8_t roms[][8], int maxN) {
  int n = 0, lastDisc = 0;
  bool lastDev = false;
  uint8_t rom[8] = {0};
  while (!lastDev && n < maxN) {
    if (!owReset()) break;
    owWrite(0xF0);
    int lastZero = 0;
    bool fail = false;
    for (int bit = 1; bit <= 64; bit++) {
      uint8_t a = owReadBit(), b = owReadBit();
      uint8_t dir;
      if (a && b) { fail = true; break; }  // niemand antwortet
      int by = (bit - 1) >> 3; uint8_t mask = 1 << ((bit - 1) & 7);
      if (a != b) dir = a;
      else {
        dir = bit < lastDisc ? ((rom[by] & mask) ? 1 : 0) : (bit == lastDisc);
        if (!dir) lastZero = bit;
      }
      if (dir) rom[by] |= mask; else rom[by] &= ~mask;
      owWriteBit(dir);
    }
    if (fail) break;
    lastDisc = lastZero;
    if (!lastDisc) lastDev = true;
    if (rom[0] && crc8(rom, 7) == rom[7]) {
      bool dup = false;
      for (int i = 0; i < n; i++) if (!memcmp(roms[i], rom, 8)) dup = true;
      if (!dup) memcpy(roms[n++], rom, 8);
    }
    yield();
  }
  return n;
}

// Messung an allen Fuehlern starten (Skip ROM + Convert T). Ergebnis nach 750 ms (12 Bit) abholen.
static bool dsConvertAll() {
  if (!owReset()) return false;
  owWrite(0xCC);
  owWrite(0x44);
  return true;
}

// Temperatur eines Fuehlers lesen (Match ROM + Read Scratchpad). DS18B20/DS1822 (0x28/0x22) und DS18S20 (0x10).
static bool dsRead(const uint8_t* rom, float& t) {
  if (!owReset()) return false;
  owWrite(0x55);
  for (int i = 0; i < 8; i++) owWrite(rom[i]);
  owWrite(0xBE);
  uint8_t d[9];
  for (int i = 0; i < 9; i++) d[i] = owRead();
  if (crc8(d, 8) != d[8]) return false;
  bool allFF = true; for (int i = 0; i < 9; i++) if (d[i] != 0xFF) allFF = false;
  if (allFF) return false;
  int16_t raw = (int16_t)((d[1] << 8) | d[0]);
  if (rom[0] == 0x10) t = raw * 0.5f;                       // DS18S20: 9 Bit
  else t = raw / 16.0f;
  if (rom[0] != 0x10 && raw == 0x0550) return false;      // 85 °C = Einschaltwert, noch keine Messung
  return t > -56 && t < 126;
}

static String romStr(const uint8_t* r) {                   // Schreibweise wie Shelly Plus Add-on: „40:255:100:…“
  String s;
  for (int i = 0; i < 8; i++) { if (i) s += ':'; s += r[i]; }
  return s;
}
static bool romParse(const String& s, uint8_t* r) {
  int p = 0;
  for (int i = 0; i < 8; i++) {
    int c = s.indexOf(':', p);
    String part = c < 0 ? s.substring(p) : s.substring(p, c);
    if (!part.length()) return false;
    long v = part.toInt();
    if (v < 0 || v > 255) return false;
    r[i] = v;
    if (c < 0) return i == 7;
    p = c + 1;
  }
  return false;
}

// ---------- DHT22 / AM2302 ----------
// Pulsdauer bis zum Pegelwechsel (in Takten), 0 = Zeitueberschreitung
static uint32_t IRAM_ATTR waitFor(uint8_t level, uint32_t maxUs) {
  uint32_t s = ESP.getCycleCount(), n = maxUs * cyc;
  while (lineRead() != level) { if (ESP.getCycleCount() - s > n) return 0; }
  uint32_t d = ESP.getCycleCount() - s;
  return d ? d : 1;
}

static bool IRAM_ATTR dhtBits(uint8_t* d) {
  // Antwort: 80 us LOW, 80 us HIGH; dann je Bit 50 us LOW + 26-28 us (0) bzw. 70 us (1) HIGH
  if (!waitFor(0, 120)) return false;
  if (!waitFor(1, 120)) return false;
  if (!waitFor(0, 120)) return false;
  const uint32_t thr = 48 * cyc;
  for (int i = 0; i < 40; i++) {
    if (!waitFor(1, 90)) return false;
    uint32_t hi = waitFor(0, 110);
    if (!hi) return false;
    d[i >> 3] <<= 1;
    if (hi > thr) d[i >> 3] |= 1;
  }
  return true;
}

static bool dhtRead(float& t, float& h) {
  uint8_t d[5] = {0, 0, 0, 0, 0};
  lineFree();
  wus(10);
  if (!lineRead()) return false;           // Leitung haengt auf LOW
  lineLow();
  delay(2);                                // Startsignal >= 1 ms (AM2302)
  uint32_t ps = xt_rsil(15);
  lineFree();
  bool ok = dhtBits(d);
  xt_wsr_ps(ps);
  lineFree();
  if (!ok) return false;
  if ((uint8_t)(d[0] + d[1] + d[2] + d[3]) != d[4]) return false;
  if (!(d[0] | d[1] | d[2] | d[3])) return false;
  h = ((d[0] << 8) | d[1]) * 0.1f;
  t = (((d[2] & 0x7F) << 8) | d[3]) * 0.1f;
  if (d[2] & 0x80) t = -t;
  return h >= 0 && h <= 100 && t > -41 && t < 81;
}

}  // namespace xs
