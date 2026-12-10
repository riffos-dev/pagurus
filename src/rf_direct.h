// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// RF Bridge mit Direktempfang: Ausgang des 433-MHz-Empfaengers (zusaetzlich zum EFM8) ueber ca. 330 Ohm an GPIO4
// (wahlweise GPIO5, Einstellung pin).
// Der EFM8 (Portisch) bleibt am Empfaenger und funktioniert weiter (Fernbedienungen, Senden).
//
// Die ISR misst jede Flanke (Dauer des eben beendeten Pegels in us, Bit 15 = war high) in einen Ringpuffer.
// poll() setzt daraus Telegramme zusammen und filtert Rauschen, denn der Superhet-Empfaenger liefert ohne Signal
// staendig Zufallspulse:
//  - Ein Telegramm ist eine Folge von Pulsen zwischen min_us und gap_us. Kuerzere Pulse (Stoerspitzen, bis 4 am
//    Stueck) werden in den vorigen Puls eingerechnet, laengere Pausen beenden das Telegramm.
//  - Pruefung auf Regelmaessigkeit: Echte Telegramme (PWM, PPM, Manchester) haben wenige Pulslaengen, Rauschen
//    viele verschiedene. Die Pulse werden je Pegel in Laengenklassen (+-17 %) sortiert; „Hauptklassen“ haben
//    mindestens 3 Pulse, je Pegel duerfen es hoechstens 5 sein. Rauschen vorn und hinten wird abgeschnitten (Anfang/Ende = erste/letzte 12 Pulse am Stueck in
//    Hauptklassen). Bleiben min_pulses Pulse, gilt es als Telegramm, sonst als Rauschen.
// Telegramme gehen per MQTT an die Cloud (<prefix>/rf/pulses, Base64 der 16-Bit-Woerter, little endian);
// die Cloud dekodiert sie mit rtl_433 (Wetterstationen, Thermometer, Fernbedienungen …).
// Mitschnitt: capture(s) schickt s Sekunden lang alle Pulse ungefiltert (<prefix>/rf/raw) – zum Abstimmen.

#include <Arduino.h>

#define RFD_RB 512          // Ringpuffer (Flanken), Zweierpotenz
#define RFD_FR 640          // laengstes Telegramm (Pulse) – passt Base64 in den MQTT-Puffer (2048)
#define RFD_CL 12           // Laengenklassen

namespace rfd {

volatile uint16_t rb[RFD_RB];
volatile uint16_t rbHead = 0, rbTail = 0;
volatile uint32_t rbLast = 0, edges = 0, ovf = 0;
volatile uint8_t pin = 4;                    // GPIO4 (R2 v1.0: Beschriftung IO4/IO5 auf der Platine vertauscht)

void IRAM_ATTR isr() {
  uint32_t now = micros();
  uint32_t d = now - rbLast;
  rbLast = now;
  uint16_t w = d > 0x7FFF ? 0x7FFF : (uint16_t)d;
  if (!GPIP(pin)) w |= 0x8000;              // jetzt low -> beendeter Pegel war high
  uint16_t h = rbHead, n = (h + 1) & (RFD_RB - 1);
  if (n != rbTail) { rb[h] = w; rbHead = n; } else ovf++;
  edges++;
}

struct Cfg { bool on = false; uint8_t pin = 4; uint16_t minUs = 100; uint16_t minPulses = 40; uint16_t gapUs = 16000; };

class Rx {
 public:
  Cfg cfg;
  uint32_t frames = 0, noise = 0, dropped = 0, lastFrameMs = 0;
  uint32_t rate = 0;                         // Flanken/s (gleitend ueber 10 s)
  // Telegramm fertig: Pulse (Bit 15 = high), Anzahl
  void (*onFrame)(const uint16_t* p, uint16_t n) = nullptr;
  // Mitschnitt: Block roher Pulse
  void (*onRaw)(const uint16_t* p, uint16_t n) = nullptr;

  void begin() {
    if (!cfg.on) return;
    pin = cfg.pin;
    pinMode(pin, INPUT);
    rbLast = micros();
    attachInterrupt(digitalPinToInterrupt(pin), isr, CHANGE);
    attached = true;
  }
  void end() {
    if (attached) detachInterrupt(digitalPinToInterrupt(pin));
    attached = false; n = 0;
  }
  void apply(const Cfg& c) {
    bool was = cfg.on, moved = cfg.pin != c.pin;
    cfg = c;
    if (cfg.pin != 4 && cfg.pin != 5) cfg.pin = 4;
    if (cfg.minUs < 50) cfg.minUs = 50;
    if (cfg.minPulses < 16) cfg.minPulses = 16;
    if (cfg.gapUs < 3000) cfg.gapUs = 3000;
    if (was && (!cfg.on || moved)) end();
    if (cfg.on && !attached) begin();
  }
  void capture(uint16_t s) { capUntil = s ? millis() + (uint32_t)min<uint16_t>(s, 60) * 1000UL : 0; rawN = 0; }
  bool capturing() const { return capUntil && (int32_t)(millis() - capUntil) < 0; }

  void poll() {
    if (!attached) return;
    uint32_t ms = millis();
    if (ms - rateMs >= 1000) {               // Flankenrate (zeigt, ob der Draht dran ist)
      uint32_t e = edges;
      uint32_t r = (e - rateEdges) * 1000UL / (ms - rateMs);
      rate = rate ? (rate * 9 + r) / 10 : r;
      rateEdges = e; rateMs = ms;
    }
    bool cap = capturing();
    if (!cap && capUntil) { flushRaw(); capUntil = 0; }
    uint16_t budget = 400;                   // nicht zu lange im loop() bleiben
    while (rbTail != rbHead && budget--) {
      uint16_t w = rb[rbTail];
      rbTail = (rbTail + 1) & (RFD_RB - 1);
      if (cap) { raw[rawN++] = w; if (rawN >= sizeof(raw) / 2) flushRaw(); }
      feed(w);
    }
    // Ende per Zeit: nach gap_us ohne Flanke ist das Telegramm vorbei (die naechste Flanke kommt evtl. spaet)
    if (n && rbTail == rbHead) {
      uint32_t idle = micros() - rbLast;
      if (idle > cfg.gapUs) {
        uint16_t w = (uint16_t)min<uint32_t>(idle, 0x7FFF);
        if (GPIP(pin)) w |= 0x8000;              // laufender Pegel
        add(w); finish();
      }
    }
  }

 private:
  bool attached = false;
  uint16_t fr[RFD_FR];
  uint16_t n = 0, merges = 0;
  uint16_t glitch = 0, gN = 0;               // Stoerspitzen (Summe, Anzahl), werden eingerechnet
  uint32_t capUntil = 0, rateMs = 0, rateEdges = 0, tokMs = 0;
  float tok = 4;
  uint16_t raw[256];
  uint16_t rawN = 0;
  uint16_t clC[2][RFD_CL], clN[2][RFD_CL];   // Laengenklassen je Pegel (0 low, 1 high)
  uint8_t ncl[2] = {0, 0};

  void flushRaw() { if (rawN && onRaw) onRaw(raw, rawN); rawN = 0; }

  void add(uint16_t w) {
    if (n >= RFD_FR) { finish(); }
    fr[n++] = w;
  }

  void feed(uint16_t w) {
    uint16_t d = w & 0x7FFF;
    if (d < cfg.minUs) {
      // Stoerspitze(n) im Telegramm: sammeln und spaeter in den vorigen Puls einrechnen (Pegelwechsel bleiben
      // dabei erhalten). Zu viele oder zu lange am Stueck = Rauschen -> Telegramm zu Ende.
      if (n >= 2 && merges * 8 < n + 8 && gN < 4 && glitch + d < 2 * cfg.minUs + 200) { glitch += d; gN++; return; }
      if (n) finish();
      glitch = 0; gN = 0;
      return;
    }
    if (gN) {
      uint32_t s = (uint32_t)(fr[n - 1] & 0x7FFF) + glitch;
      if (gN & 1) s += d;                      // ungerade: dieser Puls hat den Pegel des vorigen -> ein Puls
      fr[n - 1] = (fr[n - 1] & 0x8000) | (uint16_t)min<uint32_t>(s, 0x7FFF);
      bool odd = gN & 1;
      glitch = 0; gN = 0; merges++;
      if ((fr[n - 1] & 0x7FFF) > cfg.gapUs) { finish(); return; }
      if (odd) return;
    }
    if (d > cfg.gapUs) {
      if (n) { add(w); finish(); }
      return;
    }
    add(w);
  }

  int cls(uint8_t l, uint16_t d) const {
    for (uint8_t j = 0; j < ncl[l]; j++) {
      uint16_t c = clC[l][j], tol = max<uint16_t>(c / 6, 50);   // +-17 %
      if (d + tol >= c && d <= c + tol) return j;
    }
    return -1;
  }

  bool major(uint16_t w) const {
    uint8_t l = w >> 15;
    int j = cls(l, w & 0x7FFF);
    return j >= 0 && clN[l][j] >= 3;
  }

  void finish() {
    uint16_t cnt = n;
    n = 0; merges = 0; glitch = 0; gN = 0;
    if (cnt < cfg.minPulses) { if (cnt >= 8) noise++; return; }
    // Laengenklassen je Pegel bilden (ohne den letzten Puls: Schlusspause)
    ncl[0] = ncl[1] = 0;
    for (uint16_t i = 0; i + 1 < cnt; i++) {
      uint16_t d = fr[i] & 0x7FFF;
      uint8_t l = fr[i] >> 15;
      int j = cls(l, d);
      if (j >= 0) { clC[l][j] = (uint16_t)(((uint32_t)clC[l][j] * clN[l][j] + d) / (clN[l][j] + 1)); if (clN[l][j] < 0xFFFF) clN[l][j]++; }
      else if (ncl[l] < RFD_CL) { clC[l][ncl[l]] = d; clN[l][ncl[l]] = 1; ncl[l]++; }
    }
    // Anfang: erste Stelle mit 12 Pulsen am Stueck in Hauptklassen; Ende ebenso von hinten
    const uint16_t RUN = 12;
    int a = -1, b = -1;
    uint16_t run = 0;
    for (uint16_t i = 0; i + 1 < cnt; i++) {
      run = major(fr[i]) ? run + 1 : 0;
      if (run >= RUN) { a = i - RUN + 1; break; }
    }
    run = 0;
    for (int i = cnt - 2; i >= 0; i--) {
      run = major(fr[i]) ? run + 1 : 0;
      if (run >= RUN) { b = i + RUN - 1; break; }
    }
    if (a < 0 || b < a || (uint16_t)(b - a + 1) < cfg.minPulses) { noise++; return; }
    // Anteil Pulse ausserhalb der Hauptklassen im Kern: Rauschen hat viele
    // Echte Telegramme: hoechstens 5 Pulslaengen je Pegel (PWM, PPM, Manchester, Sync), Rauschen streut breit
    uint16_t odd = 0;
    uint8_t majors[2] = {0, 0};
    for (int i = a; i <= b; i++) if (!major(fr[i])) odd++;
    for (uint8_t l = 0; l < 2; l++) for (uint8_t j = 0; j < ncl[l]; j++) if (clN[l][j] >= 3) majors[l]++;
    uint16_t len = b - a + 1;
    if (odd * 8 > len || majors[0] > 5 || majors[1] > 5) { noise++; return; }
    // Schluss: Pause nach dem Kern mitnehmen (rtl_433 trennt daran Zeilen/Telegramme)
    uint16_t end = (uint16_t)b + 1 < cnt ? b + 1 : b;
    if ((fr[a] & 0x8000) == 0 && a < end) a++;   // mit einem High-Puls beginnen
    uint32_t ms = millis();
    tok += (ms - tokMs) / 500.0f;              // hoechstens 2 Telegramme/s, kurz bis zu 4 am Stueck
    if (tok > 4) tok = 4;
    tokMs = ms;
    if (tok < 1) { dropped++; return; }
    tok -= 1;
    frames++; lastFrameMs = ms;
    if (onFrame) onFrame(fr + a, end - a + 1);
  }
};

}  // namespace rfd
