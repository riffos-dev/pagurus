// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// Shelly H&T Gen1 (SHHT-1): Verbindung zum STM32L031-Koprozessor.
//
// Der STM32 gehoert der Fuehler (SHT30), der Batterie-ADC, die Taste, der Weck-Timer und der Stromschalter des ESP8266.
// Er schaltet den ESP ein (Taste, Timer, Schwelle, Batterie eingelegt), liefert die fertigen Messwerte und schaltet ihn
// wieder ab, sobald der ESP „fertig“ meldet. Der ESP sieht den Fuehler nie selbst.
//
// Verbindung: Bit-Bang-SPI, ESP = Master, Modus 3 (Takt ruht HIGH, Daten wechseln bei fallender, gelten bei steigender
// Flanke), MSB zuerst, ein Byte je Uebertragung (CS fuer jedes Byte LOW). MISO GPIO12, MOSI GPIO13, SCLK GPIO14, CS GPIO15.
// GPIO4 (STM BOOT0) und GPIO5 (STM NRST) nie anfassen – darueber flasht die Original-Firmware den STM32.
//
// Rahmen: 0xAA (Sync), 0x99, cmd, len, Nutzdaten, chk = cmd ^ len ^ 0xFF ^ Nutzdaten (50 us Pause zwischen Kopf, Nutzdaten
// und Pruefsumme). Danach 0xAA takten, bis 0x79 (ACK) oder 0x1F (NACK) kommt. Antwort: Nutzdaten + chk = Nutzdaten ^ 0xFF.
// Befehle: 1 Status (11 Byte), 2 Zustand/Flags, 3 Weckparameter, 4 wach halten (s), 5 Version, 6 fertig (ohne Timer!).
// Abschalten wie die Original-Firmware: 3 (Weckwert), 2 {1, 1|4}, 100 ms, 2 {0, 4}, 4 {0}. Bit 2 (4) im Flag-Byte des
// letzten Befehls 2 schaltet den Weck-Timer scharf – ohne wacht das Geraet nur noch per Taste auf.
// Protokoll-Fakten nach docs/stm-protocol.md von github.com/oxynatOr/esphome-shelly_ht_gen1 (MIT), Code eigen.
#include <Arduino.h>

namespace htstm {

const uint8_t PIN_MISO = 12, PIN_MOSI = 13, PIN_SCLK = 14, PIN_CS = 15;
const uint8_t SYNC = 0xAA, START = 0x99, ACK = 0x79, NACK = 0x1F;
enum : uint8_t { CMD_STATUS = 1, CMD_STATE = 2, CMD_PARAMS = 3, CMD_KEEP = 4, CMD_VERSION = 5, CMD_DONE = 6 };
enum : uint8_t { FL_ALERT = 0x04, FL_RESET_AP = 0x10, FL_FACTORY = 0x20, FL_BUTTON = 0x40 };
enum : uint8_t { WK_BUTTON = 0x01, WK_SENSOR = 0x08, WK_PERIODIC = 0x10, WK_POWERUP = 0x20 };

struct Status {
  uint8_t flags = 0, unk = 0, wake = 0;
  uint16_t battRaw = 0, humRaw = 0;
  int32_t tempRaw = 0;
  float tC = NAN, rh = NAN, battV = NAN;
};

uint32_t errors = 0;               // Fehlversuche (NACK, kein ACK, Pruefsumme) seit dem Start
String lastErr;
uint8_t lastRaw[12]; uint8_t lastRawLen = 0;   // letzte Status-Antwort roh (Diagnose)

inline void begin() {
  digitalWrite(PIN_CS, HIGH);   pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_SCLK, HIGH); pinMode(PIN_SCLK, OUTPUT);    // Modus 3: Takt ruht HIGH
  digitalWrite(PIN_MOSI, HIGH); pinMode(PIN_MOSI, OUTPUT);
  pinMode(PIN_MISO, INPUT);
}

inline uint8_t xfer(uint8_t out) {
  uint8_t in = 0;
  digitalWrite(PIN_CS, LOW);
  delayMicroseconds(2);
  for (int i = 0; i < 8; i++) {
    digitalWrite(PIN_SCLK, LOW);                  // Daten wechseln bei fallender Flanke
    digitalWrite(PIN_MOSI, (out & 0x80) ? HIGH : LOW);
    out <<= 1;
    delayMicroseconds(2);
    digitalWrite(PIN_SCLK, HIGH);                 // und gelten bei steigender
    in = (in << 1) | (digitalRead(PIN_MISO) ? 1 : 0);
    delayMicroseconds(2);
  }
  digitalWrite(PIN_CS, HIGH);
  delayMicroseconds(2);
  return in;
}

// Ein Befehl mit bis zu 3 Versuchen. rxLen = Nutzdaten der Antwort (ohne Pruefsumme), rx braucht rxLen + 1 Byte.
inline bool cmd(uint8_t c, const uint8_t* tx, uint8_t txLen, uint8_t* rx = nullptr, uint8_t rxLen = 0) {
  uint8_t chk = c ^ txLen ^ 0xFF;
  for (int i = 0; i < txLen; i++) chk ^= tx[i];
  for (int attempt = 0; attempt < 3; attempt++) {
    xfer(SYNC);
    xfer(START); xfer(c); xfer(txLen);
    delayMicroseconds(50);
    for (int i = 0; i < txLen; i++) xfer(tx[i]);
    if (txLen) delayMicroseconds(50);
    xfer(chk);
    delayMicroseconds(50);
    uint8_t a = 0;
    for (int k = 0; k < 4 && a != ACK && a != NACK; k++) a = xfer(SYNC);
    if (a == NACK) { errors++; lastErr = String("cmd ") + c + ": NACK"; continue; }
    if (a != ACK) {
      errors++; lastErr = String("cmd ") + c + ": 0x" + String(a, HEX) + " statt ACK";
      for (int k = 0; k < 24; k++) xfer(SYNC);    // neu synchronisieren
      continue;
    }
    if (!rx || !rxLen) return true;
    uint8_t x = 0xFF;
    for (int i = 0; i <= rxLen; i++) { rx[i] = xfer(SYNC); if (i < rxLen) x ^= rx[i]; }
    if (x == rx[rxLen]) return true;
    errors++; lastErr = String("cmd ") + c + ": Prüfsumme";
  }
  return false;
}

inline uint16_t be16(const uint8_t* p) { return (uint16_t)(p[0] << 8 | p[1]); }
inline uint32_t be32(const uint8_t* p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }

inline bool version(uint32_t& v) {
  uint8_t b[5];
  if (!cmd(CMD_VERSION, nullptr, 0, b, 4)) return false;
  v = be32(b);
  return true;
}

// Weckparameter: Temperatur-Schwelle in 1/8 °C, Feuchte-Schwelle in 0,5 %, Weckabstand in STM-Einheiten (0 = kein Timer)
inline bool params(uint16_t tThr, uint8_t hThr, uint16_t period) {
  uint8_t p[5] = {(uint8_t)(tThr >> 8), (uint8_t)tThr, hThr, (uint8_t)(period >> 8), (uint8_t)period};
  return cmd(CMD_PARAMS, p, 5);
}

// ESP fuer s Sekunden wach halten (der STM haelt etwa 88 % davon), 0 = freigeben
inline bool keepAwake(uint16_t s) {
  uint8_t p[2] = {(uint8_t)(s >> 8), (uint8_t)s}, r[3];
  return cmd(CMD_KEEP, p, 2, r, 2) && be16(r) == s;
}

// Antwort auf Befehl 1 (11 Byte Nutzdaten) auswerten
inline void decode(const uint8_t* b, Status& s) {
  memcpy(lastRaw, b, 12); lastRawLen = 12;
  s.flags = b[0]; s.unk = b[1]; s.wake = b[2];
  s.battRaw = be16(b + 3);
  s.tempRaw = (int32_t)be32(b + 5);
  s.humRaw = be16(b + 9);
  s.battV = s.battRaw * 3.0f / 1024.0f;
  s.tC = s.tempRaw * 0.125f;
  if (s.tC < -40 || s.tC > 125) s.tC = NAN;       // wie die Original-Firmware: „unreal temperature“
  s.rh = (s.humRaw > 200 ? 200 : s.humRaw) * 0.5f;
}

inline bool status(Status& s) {
  uint8_t b[12];
  if (!cmd(CMD_STATUS, nullptr, 0, b, 11)) return false;
  decode(b, s);
  return true;
}

// Abschalten wie die Original-Firmware; danach nimmt der STM den Strom weg und weckt nach 'period' Einheiten wieder.
inline void shutdown(uint16_t tThr, uint8_t hThr, uint16_t period) {
  params(tThr, hThr, period);
  uint8_t a[2] = {1, 1 | 4}, b[2] = {0, 4};
  cmd(CMD_STATE, a, 2);
  delay(100);
  cmd(CMD_STATE, b, 2);
  keepAwake(0);
}

inline const char* wakeName(uint8_t w) {
  if (w & WK_BUTTON) return "button";
  if (w & WK_SENSOR) return "sensor";
  if (w & WK_PERIODIC) return "periodic";
  if (w & WK_POWERUP) return "powerup";
  return "unknown";
}

// Batterie in %: linear wie die Original-Firmware (2,65 V = 0 %), CR123A-Lithium voll bei 2,95 V
inline int battPct(float v) {
  if (isnan(v)) return -1;
  float p = (v - 2.65f) * 100.0f / 0.30f;
  return p < 0 ? 0 : (p > 100 ? 100 : (int)lroundf(p));
}

}  // namespace htstm
