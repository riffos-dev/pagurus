// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Variante DEV_BWWP: Brauchwasser-Waermepumpe am RS485 (Modbus RTU) – Vesttherm-Regler, verkauft als
// Bosch/Buderus BW270, BW400, Weider BWP, Ecodesign u. a. (Registerliste Bedienungsanleitung Kap. 10).
// Einzelgeraet: Bedienung ueber die eigene Weboberflaeche, HTTP-RPC (auch von Shelly-Scripten) und optional MQTT.
//
// Bus: RTU, 8 Datenbits, Paritaet keine -> 2 Stoppbits, gerade/ungerade -> 1 Stoppbit; 19200 oder 9600 Baud.
// Funktionen 3 (Holding lesen), 4 (Input lesen), 6 (ein Register schreiben). Schreiben nur, wenn am Geraet
// ModbusAllowWrite (Holding 117) = 1 ist.
//   bwwp:0   tC (Speicher T2), evap_C (Verdampfer T1), target_C, mode, Relais, PV-Eingang, Status, Alarm …
#pragma once

#define AC_METHODS "BWWP.GetStatus", "BWWP.Set", "BWWP.GetConfig", "BWWP.SetConfig", "BWWP.GetRegs", \
                   "BWWP.WriteReg", "BWWP.ReadRaw", "BWWP.Scan",

#ifndef BW_DEF_TX
#define BW_DEF_TX 17
#endif
#ifndef BW_DEF_RX
#define BW_DEF_RX 16
#endif
#ifndef BW_DEF_DE
#define BW_DEF_DE -1                    // -1: Wandler mit automatischer Richtungsumschaltung
#endif

HardwareSerial& bwSer = Serial1;

struct BwCfg {
  uint8_t addr = 1;
  uint32_t baud = 19200;
  uint8_t par = 0;                      // wie am Geraet: 0 keine, 1 ungerade, 2 gerade
  int8_t tx = BW_DEF_TX, rx = BW_DEF_RX, de = BW_DEF_DE;
  int8_t off = 0;                       // Adressversatz (falls die Liste ab 1 zaehlt: -1)
  uint16_t iv = 5;                      // Abfrage alle … s
  uint16_t to = 250;                    // Antwort-Timeout ms
} bwc;

// ======================= Registerliste =======================
// Holding (4x): Adresse, Schluessel, Bezeichnung, min, max, Flags (1 = Kommunikation/Werksparameter: nur mit force)
struct BwReg { uint16_t a; const char* key; const char* label; int16_t mn, mx; uint8_t fl; };
const BwReg BW_H[] = {
  {4, "T_setpoint", "Solltemperatur (T Soll)", 5, 62, 0},
  {5, "T_min", "T min", 5, 62, 0},
  {6, "T2_min", "T2 min (Frostschutz/Ferien)", 5, 62, 0},
  {7, "Timer", "Zeitprogramm", 0, 1, 0},
  {8, "Start_HP_Hour", "WP Start Stunde", 0, 23, 0},
  {9, "Start_HP_Min", "WP Start Minute", 0, 59, 0},
  {10, "Stop_HP_Hour", "WP Stopp Stunde", 0, 23, 0},
  {11, "Stop_HP_Min", "WP Stopp Minute", 0, 59, 0},
  {12, "H_pump", "Betriebsart", 0, 5, 0},
  {13, "Legionel_Auto_function", "Legionellenschutz (0 aus, 1 60 °C, 2 65 °C)", 0, 2, 0},
  {14, "Wwprotec", "Tmin RL (°C)", 5, 20, 0},
  {15, "FanOper", "Lüfterstufe WP (WP_LS)", 0, 3, 0},
  {16, "FanCon", "Lüftung KWL", 0, 3, 0},
  {17, "Solacel", "PV-Modus (0 aus, 1 WP, 2 EL, 3 WP+EL)", 0, 3, 0},
  {18, "SC_HP", "PV-Soll WP (°C)", 5, 62, 0},
  {19, "SC_EL", "PV-Soll Heizstab (°C)", 5, 62, 0},
  {20, "Holiday", "Ferien (0 aus, 1–3 Wochen, 4 3 Tage, 5 manuell)", 0, 5, 0},
  {21, "Man_days_set", "Abwesenheit Tage", 1, 99, 0},
  {22, "Boost", "Boost", 0, 1, 0},
  {23, "FanPause", "Lüfterpause", 0, 6, 0},
  {25, "Language", "Sprache (1 Deutsch)", 0, 11, 0},
  {26, "Defrost", "Abtauart (Werk – nicht ändern)", 0, 2, 1},
  {27, "Anode", "Fremdstromanode", 0, 1, 0},
  {28, "T_max", "T max", 5, 62, 0},
  {29, "Fan_type", "Lüftertyp (0 AC, 1 EC)", 0, 1, 1},
  {30, "EC_Fan_Level1", "EC-Lüfter Stufe 1 (%)", 0, 100, 0},
  {31, "EC_Fan_Level2", "EC-Lüfter Stufe 2 (%)", 0, 100, 0},
  {32, "EC_Fan_Level3", "EC-Lüfter Stufe 3 (%)", 0, 100, 0},
  {33, "Legionel_Auto_function_days", "Legionellenschutz alle … Tage", 3, 14, 0},
  {103, "RTCSek", "Uhr Sekunde", 0, 59, 0},
  {104, "RTCMin", "Uhr Minute", 0, 59, 0},
  {105, "RTCHour", "Uhr Stunde", 0, 23, 0},
  {106, "RTCDay", "Uhr Wochentag", 0, 7, 0},
  {107, "RTCDate", "Uhr Tag", 1, 31, 0},
  {108, "RTCMonth", "Uhr Monat", 1, 12, 0},
  {109, "RTCYear", "Uhr Jahr", 0, 9999, 0},
  {114, "ModbusAdresse", "Modbus-Adresse", 1, 247, 1},
  {115, "ModbusBaudrate", "Modbus-Baudrate (1 19200, 2 9600)", 1, 2, 1},
  {116, "ModbusParitet", "Modbus-Parität (0 keine, 1 ungerade, 2 gerade)", 0, 2, 1},
  {117, "ModbusAllowWrite", "Schreiben über Modbus erlaubt", 0, 1, 1},
};
const int BW_HN = sizeof(BW_H) / sizeof(BW_H[0]);
// Bloecke zum Lesen; scheitert ein Block (Ausnahme 2 wegen Luecke), wird er einzeln gelesen
struct BwBlk { uint16_t a, n; bool split; };
BwBlk bwHB[] = {{4, 30, false}, {103, 7, false}, {114, 4, false}};
BwBlk bwIB[] = {{0, 2, false}, {7, 12, false}, {119, 1, false}};

const char* const BW_MODES[] = {"off", "hp", "el", "hp_el", "boiler", "hp_boiler"};

// Werte: Holding 0..119, Input 0..19 + 119 (FW)
int16_t bwH[120], bwI[120];
uint8_t bwHOk[15], bwIOk[15];           // Bitfelder: Wert gueltig
inline bool bwOk(const uint8_t* f, int a) { return f[a >> 3] & (1 << (a & 7)); }
inline void bwSetOk(uint8_t* f, int a, bool v) { if (v) f[a >> 3] |= 1 << (a & 7); else f[a >> 3] &= ~(1 << (a & 7)); }

uint32_t bwAt = 0, bwHAt = 0, bwOkN = 0, bwFailN = 0, bwLastOk = 0;
String bwErr;
bool bwHoldDirty = true, bwOnline = false;

// ======================= Einstellungen =======================
void bwLoadCfg() {
  Preferences p; p.begin("bwwp", true);
  bwc.addr = p.getUChar("addr", 1); bwc.baud = p.getUInt("baud", 19200); bwc.par = p.getUChar("par", 0);
  bwc.tx = p.getChar("tx", BW_DEF_TX); bwc.rx = p.getChar("rx", BW_DEF_RX); bwc.de = p.getChar("de", BW_DEF_DE);
  bwc.off = p.getChar("off", 0); bwc.iv = p.getUShort("iv", 5); bwc.to = p.getUShort("to", 250);
  p.end();
}

void bwSaveCfg() {
  Preferences p; p.begin("bwwp", false);
  p.putUChar("addr", bwc.addr); p.putUInt("baud", bwc.baud); p.putUChar("par", bwc.par);
  p.putChar("tx", bwc.tx); p.putChar("rx", bwc.rx); p.putChar("de", bwc.de);
  p.putChar("off", bwc.off); p.putUShort("iv", bwc.iv); p.putUShort("to", bwc.to);
  p.end();
}

uint32_t bwSerCfg(uint8_t par) { return par == 1 ? SERIAL_8O1 : par == 2 ? SERIAL_8E1 : SERIAL_8N2; }

void bwOpen(uint32_t baud, uint8_t par) {
  bwSer.end();
  bwSer.begin(baud, bwSerCfg(par), bwc.rx, bwc.tx);
  if (bwc.de >= 0) { pinMode(bwc.de, OUTPUT); digitalWrite(bwc.de, LOW); }
}

// ======================= Modbus RTU =======================
uint16_t bwCrc(const uint8_t* d, size_t n) {
  uint16_t c = 0xFFFF;
  for (size_t i = 0; i < n; i++) { c ^= d[i]; for (int b = 0; b < 8; b++) c = (c & 1) ? (c >> 1) ^ 0xA001 : c >> 1; }
  return c;
}

const char* bwExc(uint8_t e) {
  switch (e) { case 1: return "Funktion nicht unterstützt"; case 2: return "Adresse ungültig";
               case 3: return "Wert ungültig (oder Schreiben gesperrt)"; case 4: return "Gerätefehler"; default: return "Ausnahme"; }
}

// Anfrage senden, Antwort mit erwarteter Laenge lesen. Rueckgabe "" = ok.
String bwXfer(uint8_t addr, const uint8_t* pdu, size_t pn, uint8_t* resp, size_t expect, uint16_t to) {
  uint8_t req[16]; req[0] = addr; memcpy(req + 1, pdu, pn);
  uint16_t c = bwCrc(req, pn + 1); req[pn + 1] = c & 0xFF; req[pn + 2] = c >> 8;
  while (bwSer.available()) bwSer.read();
  delay(4);                                                 // Ruhe zwischen Rahmen (> 3,5 Zeichen bei 9600)
  if (bwc.de >= 0) digitalWrite(bwc.de, HIGH);
  bwSer.write(req, pn + 3); bwSer.flush();
  if (bwc.de >= 0) digitalWrite(bwc.de, LOW);
  size_t got = 0; uint32_t t0 = millis(), last = 0;
  while (got < expect) {
    if (bwSer.available()) {
      int b = bwSer.read();
      if (got == 0 && b != addr) continue;                  // Echo/Stoerung vor der Antwort ueberspringen
      resp[got++] = b; last = millis();
      if (got == 5 && (resp[1] & 0x80)) break;              // Ausnahme: 5 Byte
    } else {
      if (millis() - t0 > to && (!last || millis() - last > 20)) break;
      delay(1);
    }
  }
  if (got == 0) return "keine Antwort";
  if (resp[1] & 0x80) {
    if (got < 5 || bwCrc(resp, 3) != (resp[3] | resp[4] << 8)) return "Antwort gestört";
    return String("Ausnahme ") + resp[2] + " (" + bwExc(resp[2]) + ")";
  }
  if (got < expect) return "Antwort unvollständig (" + String(got) + "/" + String(expect) + " Byte)";
  if (bwCrc(resp, expect - 2) != (resp[expect - 2] | resp[expect - 1] << 8)) return "CRC falsch";
  if (resp[1] != pdu[0]) return "falsche Funktion in der Antwort";
  return "";
}

String bwRead(uint8_t fc, uint16_t reg, uint16_t n, int16_t* out, uint8_t addr = 0) {
  if (n < 1 || n > 60) return "Anzahl 1–60";
  int a = (int)reg + bwc.off; if (a < 0) return "Adresse < 0";
  uint8_t pdu[5] = {fc, (uint8_t)(a >> 8), (uint8_t)a, (uint8_t)(n >> 8), (uint8_t)n};
  uint8_t r[130];
  String e = bwXfer(addr ? addr : bwc.addr, pdu, 5, r, 5 + 2 * n, bwc.to);
  if (e.length()) return e;
  if (r[2] != 2 * n) return "Länge falsch";
  for (int i = 0; i < n; i++) out[i] = (int16_t)(r[3 + 2 * i] << 8 | r[4 + 2 * i]);
  return "";
}

String bwWrite(uint16_t reg, uint16_t v) {
  int a = (int)reg + bwc.off; if (a < 0) return "Adresse < 0";
  uint8_t pdu[5] = {6, (uint8_t)(a >> 8), (uint8_t)a, (uint8_t)(v >> 8), (uint8_t)v};
  uint8_t r[8];
  String e = bwXfer(bwc.addr, pdu, 5, r, 8, bwc.to + 100);
  if (e.length()) return e;
  if (r[4] != pdu[3] || r[5] != pdu[4]) return "Wert nicht übernommen";
  return "";
}

// Block lesen und in Werte/Bitfeld eintragen; bei Ausnahme einzeln
bool bwReadBlk(uint8_t fc, BwBlk& b, int16_t* vals, uint8_t* ok, String& err) {
  int16_t t[60];
  if (!b.split) {
    String e = bwRead(fc, b.a, b.n, t);
    if (!e.length()) { for (int i = 0; i < b.n; i++) { vals[b.a + i] = t[i]; bwSetOk(ok, b.a + i, true); } return true; }
    if (!e.startsWith("Ausnahme")) { err = e; return false; }
    b.split = true;                                         // Luecke im Block: ab jetzt einzeln
  }
  bool any = false;
  for (int i = 0; i < b.n; i++) {
    String e = bwRead(fc, b.a + i, 1, t);
    if (!e.length()) { vals[b.a + i] = t[0]; bwSetOk(ok, b.a + i, true); any = true; }
    else if (e.startsWith("Ausnahme")) bwSetOk(ok, b.a + i, false);
    else { err = e; return false; }
  }
  return any;
}

void bwPoll(bool withHold) {
  String err; bool ok = true;
  for (auto& b : bwIB) if (!bwReadBlk(4, b, bwI, bwIOk, err) && err.length()) { ok = false; break; }
  if (ok && withHold) {
    for (auto& b : bwHB) if (!bwReadBlk(3, b, bwH, bwHOk, err) && err.length()) { ok = false; break; }
    if (ok) { bwHAt = millis(); bwHoldDirty = false; }
  }
  bwAt = millis();
  if (ok) { bwOkN++; bwLastOk = millis(); bwErr = ""; } else { bwFailN++; bwErr = err; }
  bool on = bwLastOk && millis() - bwLastOk < max<uint32_t>(30000, bwc.iv * 3000UL);
  if (on != bwOnline || ok) mqDirty = wsDirty = true;
  bwOnline = on;
}

// ======================= Status =======================
const BwReg* bwFind(uint16_t a) { for (int i = 0; i < BW_HN; i++) if (BW_H[i].a == a) return &BW_H[i]; return nullptr; }
const BwReg* bwFindKey(const String& k) { for (int i = 0; i < BW_HN; i++) if (k.equalsIgnoreCase(BW_H[i].key)) return &BW_H[i]; return nullptr; }

void bwStatus(JsonObject o) {
  o["id"] = 0;
  o["online"] = bwOnline;
  if (bwErr.length()) o["error"] = bwErr;
  if (bwLastOk) o["age_s"] = (millis() - bwLastOk) / 1000;
  o["reads_ok"] = bwOkN; o["reads_failed"] = bwFailN;
  if (!bwLastOk) return;
  auto I = [](int a) { return bwOk(bwIOk, a); };
  auto H = [](int a) { return bwOk(bwHOk, a); };
  if (I(8)) o["tC"] = bwI[8] / 10.0;
  if (I(7)) o["evap_C"] = bwI[7] / 10.0;
  if (I(0)) o["pressostat"] = bwI[0] != 0;
  if (I(1)) o["pv_in"] = bwI[1] != 0;
  if (I(9)) o["compressor"] = bwI[9] != 0;
  if (I(10)) o["heater"] = bwI[10] != 0;
  if (I(11)) o["boiler"] = bwI[11] != 0;
  if (I(12)) o["valve"] = bwI[12] != 0;
  if (I(13)) o["condenser"] = bwI[13] != 0;
  if (I(14)) o["fan"] = bwI[14] != 0;
  if (I(15)) o["fan_v"] = bwI[15] / 100.0;
  if (I(16)) o["status"] = (uint16_t)bwI[16];
  if (I(17)) o["rest_days"] = bwI[17];
  if (I(18)) o["alarm"] = (uint16_t)bwI[18];
  if (I(119)) o["fw"] = String(bwI[119] / 10.0, 1);
  if (I(9) && I(10)) o["output"] = bwI[9] != 0 || bwI[10] != 0;
  if (H(4)) o["target_C"] = bwH[4];
  if (H(5)) o["tmin_C"] = bwH[5];
  if (H(28)) o["tmax_C"] = bwH[28];
  if (H(12)) { o["mode_id"] = bwH[12]; if (bwH[12] >= 0 && bwH[12] <= 5) o["mode"] = BW_MODES[bwH[12]]; }
  if (H(22)) o["boost"] = bwH[22] != 0;
  if (H(17)) o["pv_mode"] = bwH[17];
  if (H(18)) o["pv_hp_C"] = bwH[18];
  if (H(19)) o["pv_el_C"] = bwH[19];
  if (H(20)) o["holiday"] = bwH[20];
  if (H(13)) o["legionella"] = bwH[13];
  if (H(117)) o["write_allowed"] = bwH[117] != 0;
  if (H(105) && H(104)) { char b[9]; sprintf(b, "%02d:%02d", bwH[105], bwH[104]); o["clock"] = b; }
}

void bwFullStatus(JsonObject o) { bwStatus(o["bwwp:0"].to<JsonObject>()); }

void bwMqStatus() { JsonDocument a; bwStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/bwwp:0", a, true); }

void bwConfig(JsonObject o) {
  o["addr"] = bwc.addr; o["baud"] = bwc.baud; o["parity"] = bwc.par;
  o["tx"] = bwc.tx; o["rx"] = bwc.rx; o["de"] = bwc.de;
  o["reg_offset"] = bwc.off; o["interval_s"] = bwc.iv; o["timeout_ms"] = bwc.to;
}

// ======================= Schreiben =======================
String bwSetReg(const BwReg* r, long v, bool force) {
  if (!r) return "Register unbekannt";
  if ((r->fl & 1) && !force) return String(r->key) + ": nur mit force=true";
  if (v < r->mn || v > r->mx) return String(r->key) + ": " + r->mn + "–" + r->mx;
  String e = bwWrite(r->a, (uint16_t)v);
  if (e.length()) return String(r->key) + ": " + e;
  bwH[r->a] = v; bwSetOk(bwHOk, r->a, true); bwHoldDirty = true; mqDirty = wsDirty = true;
  return "";
}

// BWWP.Set: target_C, mode ("off|hp|el|hp_el|boiler|hp_boiler" oder 0–5), boost, pv_mode, pv_hp_C, pv_el_C,
// holiday, tmin_C, tmax_C, legionella
String bwSet(JsonVariantConst p) {
  struct { const char* k; uint16_t a; } m[] = {{"target_C", 4}, {"tmin_C", 5}, {"tmax_C", 28}, {"pv_mode", 17},
    {"pv_hp_C", 18}, {"pv_el_C", 19}, {"holiday", 20}, {"legionella", 13}, {"holiday_days", 21}};
  String e;
  for (auto& x : m) if (p[x.k].is<float>()) { e = bwSetReg(bwFind(x.a), lroundf(p[x.k].as<float>()), false); if (e.length()) return e; }
  if (p["mode"].is<const char*>()) {
    int i = idxOf(BW_MODES, 6, p["mode"].as<const char*>());
    if (i < 0) return "mode: off, hp, el, hp_el, boiler, hp_boiler";
    if ((e = bwSetReg(bwFind(12), i, false)).length()) return e;
  } else if (p["mode"].is<int>()) { if ((e = bwSetReg(bwFind(12), p["mode"].as<int>(), false)).length()) return e; }
  if (p["boost"].is<bool>()) { if ((e = bwSetReg(bwFind(22), p["boost"].as<bool>() ? 1 : 0, false)).length()) return e; }
  return "";
}

// Busparameter suchen: alle Baudraten/Paritaeten (und Adressen 1..max) durchprobieren, Input 8 lesen
String bwScan(JsonObject o, int maxAddr) {
  const uint32_t bauds[] = {19200, 9600};
  uint16_t to = bwc.to; bwc.to = 150;
  int8_t off = bwc.off;
  for (uint32_t b : bauds) for (uint8_t par = 0; par < 3; par++) {
    bwOpen(b, par);
    for (int a = 1; a <= maxAddr; a++) {
      for (int8_t of : {off, (int8_t)(off ? 0 : -1)}) {
        bwc.off = of; int16_t v;
        String e = bwRead(4, 8, 1, &v, a);
        if (!e.length() || e.startsWith("Ausnahme")) {
          bwc.addr = a; bwc.baud = b; bwc.par = par; bwc.to = to;
          bwSaveCfg(); bwOpen(b, par); bwHoldDirty = true; bwAt = 0;
          o["addr"] = a; o["baud"] = b; o["parity"] = par; o["reg_offset"] = of;
          if (!e.length()) o["tC"] = v / 10.0; else o["note"] = e;
          return "";
        }
      }
      delay(1);
    }
  }
  bwc.off = off; bwc.to = to; bwOpen(bwc.baud, bwc.par);
  return "Nichts gefunden – A/B tauschen, Pins und Abschluss prüfen";
}

// ======================= Schnittstelle zum Kern =======================
void bwBegin() {
  bwLoadCfg();
  memset(bwHOk, 0, sizeof bwHOk); memset(bwIOk, 0, sizeof bwIOk);
  bwOpen(bwc.baud, bwc.par);
}

void bwLoop() {
  if (millis() < 3000) return;
  if (bwAt && millis() - bwAt < bwc.iv * 1000UL) return;
  bool hold = bwHoldDirty || !bwHAt || millis() - bwHAt > 60000;
  bwPoll(hold);
}

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "bwwp.getstatus") { bwStatus(o); return true; }
  if (m == "bwwp.getconfig") { bwConfig(o); return true; }
  if (m == "bwwp.set") { e = bwSet(p); if (!e.length()) { bwPoll(true); bwStatus(o); } return true; }
  if (m == "bwwp.setconfig") {
    JsonVariantConst c = p["config"];
    if (c["addr"].is<int>()) bwc.addr = constrain(c["addr"].as<int>(), 1, 247);
    if (c["baud"].is<int>()) bwc.baud = c["baud"].as<int>() == 9600 ? 9600 : 19200;
    if (c["parity"].is<int>()) bwc.par = constrain(c["parity"].as<int>(), 0, 2);
    if (c["tx"].is<int>()) bwc.tx = constrain(c["tx"].as<int>(), 0, 48);
    if (c["rx"].is<int>()) bwc.rx = constrain(c["rx"].as<int>(), 0, 48);
    if (c["de"].is<int>()) bwc.de = constrain(c["de"].as<int>(), -1, 48);
    if (c["reg_offset"].is<int>()) bwc.off = constrain(c["reg_offset"].as<int>(), -1, 1);
    if (c["interval_s"].is<int>()) bwc.iv = constrain(c["interval_s"].as<int>(), 1, 3600);
    if (c["timeout_ms"].is<int>()) bwc.to = constrain(c["timeout_ms"].as<int>(), 50, 2000);
    bwSaveCfg(); bwOpen(bwc.baud, bwc.par);
    memset(bwHOk, 0, sizeof bwHOk); memset(bwIOk, 0, sizeof bwIOk);
    for (auto& b : bwHB) b.split = false;
    for (auto& b : bwIB) b.split = false;
    bwHoldDirty = true; bwAt = 0; bwLastOk = 0;
    o["restart_required"] = false;
    return true;
  }
  if (m == "bwwp.getregs") {
    if (p["refresh"] == true) bwPoll(true);
    JsonArray a = o["holding"].to<JsonArray>();
    for (int i = 0; i < BW_HN; i++) {
      const BwReg& r = BW_H[i]; JsonObject x = a.add<JsonObject>();
      x["reg"] = r.a; x["key"] = r.key; x["label"] = r.label; x["min"] = r.mn; x["max"] = r.mx;
      if (r.fl & 1) x["guard"] = true;
      if (bwOk(bwHOk, r.a)) x["value"] = bwH[r.a];
    }
    JsonObject in = o["input"].to<JsonObject>();
    for (int i = 0; i < 120; i++) if (bwOk(bwIOk, i)) in[String(i)] = bwI[i];
    if (bwHAt) o["age_s"] = (millis() - bwHAt) / 1000;
    return true;
  }
  if (m == "bwwp.writereg") {
    const BwReg* r = p["reg"].is<int>() ? bwFind(p["reg"].as<int>()) : p["key"].is<const char*>() ? bwFindKey(p["key"].as<const char*>()) : nullptr;
    if (!p["value"].is<int>()) { e = "value fehlt"; return true; }
    e = bwSetReg(r, p["value"].as<long>(), p["force"] == true);
    if (!e.length()) o["value"] = p["value"];
    return true;
  }
  if (m == "bwwp.readraw") {                                // Diagnose: {"fc":3|4,"reg":0,"n":1}
    int fc = p["fc"].is<int>() ? p["fc"].as<int>() : 3;
    int reg = p["reg"].is<int>() ? p["reg"].as<int>() : 0, n = p["n"].is<int>() ? p["n"].as<int>() : 1;
    if (fc != 3 && fc != 4) { e = "fc 3 oder 4"; return true; }
    int16_t t[60];
    e = bwRead(fc, reg, n, t);
    if (!e.length()) { JsonArray a = o["values"].to<JsonArray>(); for (int i = 0; i < n; i++) a.add(t[i]); }
    return true;
  }
  if (m == "bwwp.scan") { e = bwScan(o, p["max_addr"].is<int>() ? constrain(p["max_addr"].as<int>(), 1, 247) : 10); return true; }
  return false;
}
