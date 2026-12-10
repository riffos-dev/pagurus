// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// ADE7880 (Shelly 3EM) ueber I2C, Adresse 0x38. Ablauf und Umrechnung wie Tasmota (xnrg_23_ade7880):
//   Reset ueber GPIO16, danach zieht der Chip IRQ1 (GPIO5) auf LOW (RSTDONE).
//   IRQ0 (GPIO13) geht jede Sekunde auf LOW (Linienzyklus: 100 Halbwellen bei 50 Hz, LENERGY).
//   Spannung V = xVRMS / 10000    Strom A = xIRMS / 100000    Wirkleistung W = xWATT / 100
//   Scheinleistung VA = xVA / 100 Frequenz Hz = 256000 / xPERIOD
//   Energie Wh = xWATTHR * 24576 / 3600 / 100000  (Zaehler je Linienzyklus, negativ = Einspeisung)
// Kalibrierung je Geraet aus calib.dat der Original-Firmware:
//   {"rms":{"current_a":…,"current_b":…,"current_c":…,"current_s":…,"voltage_a":…,"voltage_b":…,"voltage_c":…},
//    "angles":{"angle0":…,"angle1":…,"angle2":…},"powers":{"totactive":{"a":…,"b":…,"c":…}},"freq":0}
// Ohne diese Werte stimmen Spannung, Strom und Leistung nur ungefaehr (Startwerte von Tasmota).

#include <Wire.h>
#include <ArduinoJson.h>

namespace em7880 {

const uint8_t ADDR = 0x38;

// Register (Datenblatt Rev. C)
enum : uint16_t {
  AIGAIN = 0x4380, AVGAIN = 0x4381, NIGAIN = 0x4386, APGAIN = 0x4389,
  AIRMS = 0x43C0, AVRMS = 0x43C1, NIRMS = 0x43C6,
  RUN = 0xE228,
  AWATTHR = 0xE400,
  STATUS0 = 0xE502, STATUS1 = 0xE503, MASK0 = 0xE50A,
  AWATT = 0xE513, AVA = 0xE519,
  LINECYC = 0xE60C, COMPMODE = 0xE60E, GAIN = 0xE60F, APHCAL = 0xE614,
  LCYCMODE = 0xE702, VERSION = 0xE707, DSPWP_SET = 0xE7E3, DSPWP_SEL = 0xE7FE,
  APERIOD = 0xE905, LAST_ADD = 0xE9FE, LAST_OP = 0xEA01, CONFIG2 = 0xEC01,
};

// Kalibrierung (Startwerte wie Tasmota, aus einem Shelly 3EM)
struct Cal {
  int32_t i[4] = {3166385, 3125691, 3131983, 1756557};   // current_a/b/c, current_s (Neutralleiter)
  int32_t v[3] = {-767262, -763439, -749854};            // voltage_a/b/c
  int32_t p[3] = {-1345820, -1347328, -1351979};         // powers.totactive a/b/c
  int16_t ang[3] = {180, 176, 176};                      // angles.angle0/1/2
  bool f60 = false;                                      // freq: 1 = 60-Hz-Netz
};
Cal cal;
String calSrc = "default";    // default | stock-fs (beim ersten Start gefunden) | import (Werkzeug) | manual

struct Phase {
  float v = NAN, a = NAN, w = NAN, va = NAN, hz = NAN;
  double act = 0, ret = 0;    // Wh Bezug / Einspeisung (fortlaufend)
};
Phase ph[3];
double savedSum = 0;          // Stand beim letzten Speichern (act+ret aller Phasen)

int pinIrq0 = -1, pinIrq1 = -1, pinRst = -1, pinSda = -1, pinScl = -1;
int8_t presentBoot = -1;      // Diagnose: antwortete der Chip beim Start schon vor dem Reset-Impuls?
uint32_t busClears = 0;
bool up = false;              // Chip eingerichtet
bool linecycle = false;       // IRQ0 kommt (sonst Abfrage ohne Linienzyklus)
uint8_t skip = 0;             // erste Zyklen nach dem Start verwerfen
uint32_t lastCycleMs = 0, lastIrqMs = 0, lastInitMs = 0, inits = 0, initFails = 0, cycles = 0, polls = 0, errors = 0;
int lastErr = 0;              // 1 = I2C-Fehler, 2 = Schreibpruefung, 3 = Registerpruefung, 10 = kein RSTDONE, 11 = Chip meldet keinen Reset
int version = -1;

// ---------------------------------------------------------------- I2C
int regSize(uint16_t reg) {
  switch ((reg >> 8) & 0x0F) {
    case 0x03: case 0x04: case 0x05: case 0x08: return 4;
    case 0x01: case 0x02: case 0x06: case 0x09: return 2;
    default: return 1;
  }
}

bool rawRead(uint16_t reg, int32_t& out) {
  int n = regSize(reg);
  Wire.beginTransmission(ADDR);
  Wire.write((reg >> 8) & 0xFF);
  Wire.write(reg & 0xFF);
  if (Wire.endTransmission(false) != 0) { lastErr = 1; return false; }
  if (Wire.requestFrom(ADDR, (uint8_t)n) != n) { lastErr = 1; return false; }
  uint32_t v = 0;
  for (int i = 0; i < n; i++) v = (v << 8) | Wire.read();
  out = (int32_t)v;
  return true;
}

int32_t rd(uint16_t reg, bool* okp = nullptr) {
  int32_t v = 0;
  bool r = rawRead(reg, v);
  if (!r) errors++;
  if (okp) *okp = *okp && r;
  return v;
}

void wr(uint16_t reg, uint32_t val) {
  int n = regSize(reg);
  Wire.beginTransmission(ADDR);
  Wire.write((reg >> 8) & 0xFF);
  Wire.write(reg & 0xFF);
  while (n--) Wire.write((val >> (8 * n)) & 0xFF);
  if (Wire.endTransmission() != 0) { errors++; lastErr = 1; }
  delayMicroseconds(5);
}

// Letzter Zugriff war ein Schreibzugriff auf reg? (LAST_OP 0xCA, LAST_ADD = reg)
bool verifyWrite(uint16_t reg) {
  int32_t op = 0, ad = 0;
  if (!rawRead(LAST_OP, op) || !rawRead(LAST_ADD, ad)) return false;
  return (op & 0xFF) == 0xCA && (ad & 0xFFFF) == reg;
}
bool wrv(uint16_t reg, uint32_t val) {
  wr(reg, val);
  if (verifyWrite(reg)) return true;
  lastErr = 2;
  return false;
}

// ---------------------------------------------------------------- Einrichten
bool setupChip() {
  bool ok = true;
  int32_t s1 = rd(STATUS1, &ok);
  if (!ok) return false;
  if (!(s1 & (1UL << 15))) { lastErr = 11; return false; }          // RSTDONE fehlt
  wrv(CONFIG2, 0x02);                                                // I2C festlegen
  wrv(STATUS1, 0x3FFE8930);                                          // RSTDONE quittieren, IRQ1 freigeben
  version = rd(VERSION) & 0xFF;
  wrv(GAIN, 0x0000);                                                 // Verstaerkung 1 fuer Strom und Spannung
  if (cal.f60) wrv(COMPMODE, 0x41FF);                                // 55–66-Hz-Netz
  for (int k = 0; k < 3; k++) {
    wrv(AVGAIN + k * 2, (uint32_t)cal.v[k]);
    wrv(AIGAIN + k * 2, (uint32_t)cal.i[k]);
    wrv(APGAIN + k * 2, (uint32_t)cal.p[k]);
    wrv(APHCAL + k, (uint32_t)(uint16_t)cal.ang[k]);
  }
  for (int r = 0; r < 3; r++) wrv(NIGAIN, (uint32_t)cal.i[3]);       // letzte DSP-Speicherstelle dreimal (S. 40)
  bool bad = false;
  for (int k = 0; k < 3 && !bad; k++) {
    if (rd(AVGAIN + k * 2) != (cal.v[k] & 0x0FFFFFFF)) bad = true;
    else if (rd(AIGAIN + k * 2) != (cal.i[k] & 0x0FFFFFFF)) bad = true;
    else if (rd(APGAIN + k * 2) != (cal.p[k] & 0x0FFFFFFF)) bad = true;
    else if (rd(APHCAL + k) != (cal.ang[k] & 0x00FF)) bad = true;
  }
  if (!bad && rd(NIGAIN) != (cal.i[3] & 0x0FFFFFFF)) bad = true;
  if (bad) { lastErr = 3; return false; }
  if (!wrv(LCYCMODE, 0x09)) return false;                            // Wh-Zaehler im Linienzyklus, Nulldurchgang Phase A
  if (!wrv(LINECYC, cal.f60 ? 120 : 100)) return false;              // 100/120 Halbwellen = 1 s
  if (!wrv(MASK0, 0x00000020)) return false;                         // IRQ0 bei LENERGY
  wr(MASK0, 0x00000020);
  wr(DSPWP_SEL, 0xAD);                                               // DSP-Schreibschutz waehlen
  wr(DSPWP_SET, 0x80);                                               // und setzen
  wrv(RUN, 0x0201);                                                  // DSP starten
  return true;
}

bool present() { Wire.beginTransmission(ADDR); return Wire.endTransmission() == 0; }

// I2C-Bus freimachen: haengt ein Teilnehmer mit SDA auf LOW (z. B. ESP mitten in einer Uebertragung neu
// gestartet), SCL bis zu 9x takten, dann STOP – danach Wire neu einrichten
void busClear() {
  if (pinSda < 0 || pinScl < 0) return;
  busClears++;
  pinMode(pinSda, INPUT_PULLUP); pinMode(pinScl, INPUT_PULLUP);
  delayMicroseconds(10);
  for (int i = 0; i < 9 && digitalRead(pinSda) == LOW; i++) {
    pinMode(pinScl, OUTPUT); digitalWrite(pinScl, LOW); delayMicroseconds(10);
    pinMode(pinScl, INPUT_PULLUP); delayMicroseconds(10);
  }
  pinMode(pinSda, OUTPUT); digitalWrite(pinSda, LOW); delayMicroseconds(10);   // STOP: SDA LOW -> HIGH bei SCL HIGH
  pinMode(pinSda, INPUT_PULLUP); delayMicroseconds(10);
  Wire.begin(pinSda, pinScl);
  Wire.setClock(100000);
  Wire.setClockStretchLimit(2000);
}

// Reset-Impuls, auf RSTDONE warten (max. 100 ms), einrichten
bool begin() {
  inits++;
  lastInitMs = millis();
  if (pinRst >= 0) {
    // wie ESPHome: Reset-Leitung danach aktiv HIGH halten (nicht offen lassen)
    digitalWrite(pinRst, HIGH); pinMode(pinRst, OUTPUT);
    digitalWrite(pinRst, LOW); delay(1); digitalWrite(pinRst, HIGH);
  }
  skip = 2;
  uint32_t t0 = millis();
  lastErr = 10;
  bool tried = false;
  while (millis() - t0 < 100) {
    if (pinIrq1 < 0 || digitalRead(pinIrq1) == LOW) {
      tried = true;
      if (setupChip()) {
        up = true; linecycle = true;
        lastIrqMs = lastCycleMs = millis();
        lastErr = 0;
        return true;
      }
    }
    delay(1);
  }
  if (!tried && setupChip()) {                                       // IRQ1 nicht gesehen: trotzdem versuchen
    up = true; linecycle = true;
    lastIrqMs = lastCycleMs = millis();
    lastErr = 0;
    return true;
  }
  if (!present()) busClear();                                        // naechster Versuch mit freiem Bus
  up = false; initFails++;
  return false;
}

void init(int sda, int scl, int irq0, int irq1, int rst) {
  pinIrq0 = irq0; pinIrq1 = irq1; pinRst = rst; pinSda = sda; pinScl = scl;
  pinMode(irq0, INPUT); pinMode(irq1, INPUT);
  Wire.begin(sda, scl);
  Wire.setClock(100000);
  Wire.setClockStretchLimit(2000);
  presentBoot = present() ? 1 : 0;
  begin();
}

// ---------------------------------------------------------------- Messen
// withEnergy: IRQ0 hat das Ende eines Linienzyklus gemeldet -> Energiezaehler lesen; sonst Energie aus Leistung
void cycle(bool withEnergy) {
  uint32_t now = millis();
  float dt = (now - lastCycleMs) / 1000.0f;
  lastCycleMs = now;
  bool ok = true;
  if (withEnergy) {
    rd(STATUS0, &ok);
    wr(STATUS0, 0x00000020);                                         // LENERGY quittieren, IRQ0 loslassen
  }
  if (!ok) return;
  if (skip) { skip--; return; }
  Phase np[3];
  int32_t e[3] = {0, 0, 0};
  for (int k = 0; k < 3; k++) {
    np[k].v = rd(AVRMS + k * 2, &ok) / 10000.0f;
    np[k].a = rd(AIRMS + k * 2, &ok) / 100000.0f;
    np[k].w = rd(AWATT + k, &ok) / 100.0f;
    np[k].va = rd(AVA + k, &ok) / 100.0f;
    int32_t per = rd(APERIOD + k, &ok) & 0xFFFF;
    np[k].hz = per > 0 ? 256000.0f / per : NAN;
    if (withEnergy) e[k] = rd(AWATTHR + k, &ok);
  }
  if (!ok) return;                                                   // Lesefehler: Werte verwerfen
  cycles++;
  if (!withEnergy) polls++;
  // Der Zaehler enthaelt nur den letzten Linienzyklus (1 s). Kam die Abfrage zu spaet (loop() blockiert),
  // sind Zyklen verpasst: mit dem letzten Wert hochrechnen (hoechstens 30 s)
  double mult = 1;
  if (withEnergy) {
    float hz = isnan(np[0].hz) || np[0].hz < 40 ? (cal.f60 ? 60.0f : 50.0f) : np[0].hz;
    float per = (cal.f60 ? 120 : 100) / (2 * hz);
    if (dt > per * 1.5f && dt < 30) mult = roundf(dt / per);
  }
  for (int k = 0; k < 3; k++) {
    double wh = withEnergy ? e[k] * 24576.0 / 3600.0 / 100000.0 * mult
                           : (dt > 0 && dt < 10 ? np[k].w * dt / 3600.0 : 0);
    if (wh > 0) ph[k].act += wh; else ph[k].ret -= wh;
    ph[k].v = np[k].v; ph[k].a = np[k].a; ph[k].w = np[k].w; ph[k].va = np[k].va; ph[k].hz = np[k].hz;
  }
}

// In loop() aufrufen
void loop() {
  if (pinIrq0 < 0) return;
  uint32_t now = millis();
  if (!up) {                                                         // Einrichten gescheitert: alle 10 s erneut
    if (now - lastInitMs > 10000) begin();
    return;
  }
  if (digitalRead(pinIrq0) == LOW) {
    if (!linecycle) linecycle = true;
    lastIrqMs = now;
    cycle(true);
    return;
  }
  if (now - lastIrqMs > 5000) {                                      // kein IRQ0 (z. B. Phase A ohne Spannung)
    if (linecycle) { linecycle = false; begin(); return; }           // einmal neu einrichten
    if (now - lastCycleMs >= 1000) cycle(false);                     // Werte trotzdem jede Sekunde abfragen
    if (now - lastInitMs > 300000) begin();                          // alle 5 min neuer Versuch
  }
}

bool ok() { return up && cycles > 0 && millis() - lastCycleMs < 10000; }

// ---------------------------------------------------------------- Kalibrierung
// calib.dat (Original-Firmware), Tasmota-Kurzform oder eigene Ausgabe einlesen. Alle Felder optional,
// gueltig nur, wenn danach alle Strom- und Spannungsfaktoren gesetzt sind.
bool calFromJson(JsonVariantConst j, Cal& c, bool requireAll = true) {
  if (!j.is<JsonObjectConst>()) return false;
  int have = 0;
  JsonVariantConst r = j["rms"];
  const char* ik[] = {"current_a", "current_b", "current_c", "current_s"};
  const char* vk[] = {"voltage_a", "voltage_b", "voltage_c"};
  for (int k = 0; k < 4; k++) if (r[ik[k]].is<long>()) { c.i[k] = r[ik[k]].as<long>(); if (k < 3) have++; }
  for (int k = 0; k < 3; k++) if (r[vk[k]].is<long>()) { c.v[k] = r[vk[k]].as<long>(); have++; }
  JsonVariantConst a = j["angles"];
  const char* ak[] = {"angle0", "angle1", "angle2"};
  for (int k = 0; k < 3; k++) if (a[ak[k]].is<int>()) c.ang[k] = a[ak[k]].as<int>();
  JsonVariantConst p = j["powers"]["totactive"];
  const char* pk[] = {"a", "b", "c"};
  for (int k = 0; k < 3; k++) if (p[pk[k]].is<long>()) c.p[k] = p[pk[k]].as<long>();
  if (j["freq"].is<int>()) c.f60 = j["freq"].as<int>() != 0;
  for (int k = 0; k < 4; k++) if (c.i[k] < -8388608 || c.i[k] > 8388607) return false;   // 24 Bit mit Vorzeichen
  for (int k = 0; k < 3; k++) if (c.v[k] < -8388608 || c.v[k] > 8388607 || c.p[k] < -8388608 || c.p[k] > 8388607) return false;
  return !requireAll || have == 6;
}

void calToJson(JsonObject o, const Cal& c) {
  JsonObject r = o["rms"].to<JsonObject>();
  r["current_a"] = c.i[0]; r["current_b"] = c.i[1]; r["current_c"] = c.i[2]; r["current_s"] = c.i[3];
  r["voltage_a"] = c.v[0]; r["voltage_b"] = c.v[1]; r["voltage_c"] = c.v[2];
  JsonObject a = o["angles"].to<JsonObject>();
  a["angle0"] = c.ang[0]; a["angle1"] = c.ang[1]; a["angle2"] = c.ang[2];
  JsonObject p = o["powers"]["totactive"].to<JsonObject>();
  p["a"] = c.p[0]; p["b"] = c.p[1]; p["c"] = c.p[2];
  o["freq"] = c.f60 ? 1 : 0;
}

// Zahl hinter "key" (mit beliebigen Leerzeichen und Doppelpunkt) im Bereich [from, to)
static bool numAfter(const String& t, int from, int to, const char* key, long& out) {
  String k = String("\"") + key + "\"";
  int p = t.indexOf(k, from);
  if (p < 0 || p >= to) return false;
  int i = p + k.length();
  while (i < (int)t.length() && (t[i] == ' ' || t[i] == ':')) i++;
  int s = i;
  if (i < (int)t.length() && t[i] == '-') i++;
  while (i < (int)t.length() && isdigit((unsigned char)t[i])) i++;
  if (i == s || (i == s + 1 && t[s] == '-')) return false;
  out = t.substring(s, i).toInt();
  return true;
}

// calib.dat im SPIFFS der Original-Firmware suchen (wie mgos_import.h: beide Bereiche, Seiten zu 256 Byte).
// Nur beim ersten Start vor dem Formatieren des eigenen Dateisystems aufrufen.
bool scanStock(Cal& out) {
  const uint32_t regions[] = {0x1BB000, 0xBB000};
  uint8_t* sec = (uint8_t*)malloc(4096);
  if (!sec) return false;
  bool found = false;
  for (uint32_t base : regions) {
    String tail;
    for (uint32_t off = 0; off < 0x40000 && !found; off += 4096) {
      if (!ESP.flashRead(base + off, (uint32_t*)sec, 4096)) break;
      String txt = tail;
      for (int pg = 0; pg < 16; pg++) {
        const uint8_t* h = sec + pg * 256;
        uint16_t obj = h[0] | (h[1] << 8);
        uint8_t fl = h[4];
        if (obj == 0xFFFF || obj == 0) continue;     // frei / Lookup
        if (!(fl & 0x80)) continue;                  // geloescht
        if (!(fl & 0x04)) continue;                  // Index-Seite
        for (int i = 5; i < 256; i++) txt += (char)(h[i] == 0xFF || h[i] == 0 ? ' ' : h[i]);
      }
      int p = 0;
      while (!found && (p = txt.indexOf("\"current_a\"", p)) >= 0) {
        int from = p > 200 ? p - 200 : 0, to = p + 900;
        Cal c; long v;
        int have = 0;
        const char* ik[] = {"current_a", "current_b", "current_c", "current_s"};
        const char* vk[] = {"voltage_a", "voltage_b", "voltage_c"};
        for (int k = 0; k < 4; k++) if (numAfter(txt, from, to, ik[k], v)) { c.i[k] = v; if (k < 3) have++; }
        for (int k = 0; k < 3; k++) if (numAfter(txt, from, to, vk[k], v)) { c.v[k] = v; have++; }
        const char* ak[] = {"angle0", "angle1", "angle2"};
        for (int k = 0; k < 3; k++) if (numAfter(txt, from, to, ak[k], v)) c.ang[k] = v;
        int ta = txt.indexOf("\"totactive\"", from);
        if (ta >= 0 && ta < to) {
          const char* pk[] = {"a", "b", "c"};
          for (int k = 0; k < 3; k++) if (numAfter(txt, ta, ta + 120, pk[k], v)) { c.p[k] = v; have++; }
        }
        if (numAfter(txt, from, to, "freq", v)) c.f60 = v != 0;
        bool plaus = have == 9;
        for (int k = 0; k < 3 && plaus; k++)
          plaus = c.i[k] > -8388608 && c.i[k] < 8388607 && c.v[k] > -8388608 && c.v[k] < 8388607 && c.i[k] != 0 && c.v[k] != 0;
        if (plaus) { out = c; found = true; }
        p += 11;
      }
      tail = txt.length() > 900 ? txt.substring(txt.length() - 900) : txt;
      yield();
    }
    if (found) break;
  }
  free(sec);
  return found;
}

// ---------------------------------------------------------------- Diagnose (Pagurus.Ade)
void diag(JsonObject o) {
  o["chip"] = "ADE7880"; o["up"] = up; o["ok"] = ok(); o["linecycle"] = linecycle;
  o["inits"] = inits; o["init_fails"] = initFails; o["cycles"] = cycles; o["polls"] = polls;
  o["errors"] = errors; o["last_err"] = lastErr; o["version"] = version;
  o["irq0"] = pinIrq0 >= 0 ? digitalRead(pinIrq0) : -1;
  o["irq1"] = pinIrq1 >= 0 ? digitalRead(pinIrq1) : -1;
  o["since_irq_s"] = (millis() - lastIrqMs) / 1000;
  o["present_at_boot"] = presentBoot; o["bus_clears"] = busClears;
  if (pinSda >= 0) { o["sda"] = digitalRead(pinSda); o["scl"] = digitalRead(pinScl); }
  if (pinRst >= 0) o["rst"] = digitalRead(pinRst);
  o["cal_source"] = calSrc;
  JsonArray a = o["scan"].to<JsonArray>();
  for (uint8_t ad = 1; ad < 127; ad++) { Wire.beginTransmission(ad); if (Wire.endTransmission() == 0) a.add(ad); }
}

}  // namespace em7880
