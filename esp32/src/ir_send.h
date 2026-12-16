// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// IR-Sender (Variante DEV_IR): IR-Diode an GPIO4 (D4), optional IR-Empfaenger zum Anlernen.
// Protokolle aus crankyoldgit/IRremoteESP8266 (LGPL-2.1): NEC, Samsung, Sony, RC5/RC6, Panasonic, LG,
// JVC, Sharp, Denon … sowie Klimaanlagen-Protokolle (Zustand als Hex), RAW und Pronto.
//
// Code-Schreibweise (ueberall gleich: RPC, gespeicherte Tasten, Anlernen):
//   NEC:0x20DF10EF          Protokoll:Wert (Hex, Bits = Standard des Protokolls)
//   SONY:0xA90:12:2         Protokoll:Wert:Bits:Wiederholungen
//   DAIKIN:11DA2700C5…      Klima-Protokolle: kompletter Zustand als Hex-Bytes
//   RAW:38:9000,4500,560,…  Traegerfrequenz kHz, Puls/Pause in µs
//   PRONTO:0000 006D 0022 … Pronto-Hex
//
//   ir:0        Sender/Empfaenger, zuletzt gesendet/empfangen
//   switch:<n>  gespeicherte Eintraege vom Typ "switch" (z. B. TV an/aus) – Zustand angenommen
//   fan:<n>     Deckenventilatoren (Typ "fan"): feste Stufen 1–6 oder An/Aus + Plus/Minus, Licht, Drehrichtung – Zustand angenommen,
//               mit Empfaenger wird er von der Original-Fernbedienung nachgefuehrt
#pragma once
#include <IRremoteESP8266.h>
#include <IRsend.h>
#include <IRrecv.h>
#include <IRutils.h>
#include <vector>

void mqPub(const String& topic, JsonDocument& d, bool retain);   // aus main.cpp
String mqPre();

#define AC_METHODS "IR.GetStatus", "IR.GetConfig", "IR.SetConfig", "IR.Send", "IR.Add", "IR.Update", "IR.Delete", \
                   "IR.Protocols", "IR.ClearRecent", "Switch.GetStatus", "Switch.GetConfig", "Switch.SetConfig", \
                   "Switch.Set", "Switch.Toggle", "Fan.GetStatus", "Fan.GetConfig", "Fan.SetConfig", "Fan.Set", \
                   "Fan.Toggle", "Fan.LightToggle", "Fan.Reverse", "Fan.Up", "Fan.Down",

#ifndef IR_DEF_TX
#define IR_DEF_TX     4               // ESP32 DevKit: D4 (D1 mini: 14 = D5, per build_flags)
#endif
#define IR_MAX_ENTRIES 40
#define IR_MAX_STORE  12000           // Bytes JSON im NVS
#define IR_RECENT     10

struct IrEntry {
  int id = 0; String name, type = "button", code1, code2; int8_t state = -1; String src;
  String fc;                                    // Ventilator: Codes als JSON {off, s1..s6, power, up, down, light, light_on, light_off, rev, n}
  int8_t speed = 0, lastSpeed = 1, light = 0, dir = 0;
};
static const char* const FAN_KEYS[] = {"off", "s1", "s2", "s3", "s4", "s5", "s6", "power", "up", "down", "light", "light_on", "light_off", "rev"};
#define FAN_STEP_MS 350                         // Pause zwischen Plus/Minus-Tastendruecken
struct IrSeen { String code; uint32_t at; };

IRsend* irTx = nullptr;
IRrecv* irRx = nullptr;
decode_results irRes;
int irTxPin = IR_DEF_TX, irRxPin = -1, irRepeats = 0;   // 0 = Standard des Protokolls
bool irTxInv = false;                                  // Sender invertiert (Treiber aktiv low)
std::vector<IrEntry> irList;
std::vector<IrSeen> irRecent;
uint32_t irSent = 0, irFailed = 0, irLastAt = 0;
String irLastCode, irLastErr;

// ---------- Speichern ----------
void irSave() {
  JsonDocument d;
  d["tx"] = irTxPin; d["rx"] = irRxPin; d["rep"] = irRepeats; d["inv"] = irTxInv;
  JsonArray a = d["e"].to<JsonArray>();
  for (auto& e : irList) {
    JsonObject o = a.add<JsonObject>();
    o["i"] = e.id; o["n"] = e.name; o["t"] = e.type; o["c1"] = e.code1;
    if (e.code2.length()) o["c2"] = e.code2;
    if (e.fc.length()) o["f"] = e.fc;
  }
  String s; serializeJson(d, s);
  prefs.begin("pagurus-ir", false);
  prefs.putBytes("cfg", s.c_str(), s.length());
  prefs.end();
}

void irLoad() {
  prefs.begin("pagurus-ir", true);
  size_t n = prefs.getBytesLength("cfg");
  String s;
  if (n) { std::vector<char> b(n + 1, 0); prefs.getBytes("cfg", b.data(), n); s = b.data(); }
  prefs.end();
  if (!n) return;
  JsonDocument d;
  if (deserializeJson(d, s)) return;
  irTxPin = d["tx"] | IR_DEF_TX; irRxPin = d["rx"] | -1; irRepeats = d["rep"] | 0; irTxInv = d["inv"] | false;
  irList.clear();
  for (JsonObjectConst o : d["e"].as<JsonArrayConst>()) {
    IrEntry e; e.id = o["i"] | 0; e.name = jstr(o["n"], ""); e.type = jstr(o["t"], "button");
    e.code1 = jstr(o["c1"], ""); e.code2 = jstr(o["c2"], ""); e.fc = jstr(o["f"], "");
    irList.push_back(e);
  }
}

size_t irStoreSize() {
  size_t n = 64;
  for (auto& e : irList) n += 40 + e.name.length() + e.code1.length() + e.code2.length() + e.fc.length();
  return n;
}

// ---------- Codes ----------
// Hex-Zahl mit/ohne 0x -> uint64
bool parseHex64(String s, uint64_t& v) {
  s.trim(); if (s.startsWith("0x") || s.startsWith("0X")) s = s.substring(2);
  if (!s.length() || s.length() > 16) return false;
  v = 0;
  for (char c : s) {
    int x = isdigit(c) ? c - '0' : (c >= 'a' && c <= 'f') ? c - 'a' + 10 : (c >= 'A' && c <= 'F') ? c - 'A' + 10 : -1;
    if (x < 0) return false;
    v = (v << 4) | x;
  }
  return true;
}

bool parseHexBytes(String s, std::vector<uint8_t>& out) {
  s.trim(); if (s.startsWith("0x") || s.startsWith("0X")) s = s.substring(2);
  s.replace(" ", ""); s.replace(",", "");
  if (!s.length() || s.length() % 2) return false;
  out.clear();
  for (size_t i = 0; i < s.length(); i += 2) {
    char b[3] = {s[i], s[i + 1], 0}; char* e;
    long x = strtol(b, &e, 16); if (*e) return false;
    out.push_back((uint8_t)x);
  }
  return true;
}

String u64hex(uint64_t v) {
  char b[19]; uint32_t hi = v >> 32, lo = (uint32_t)v;
  if (hi) sprintf(b, "0x%X%08X", hi, lo); else sprintf(b, "0x%X", lo);
  return String(b);
}

// Sendet einen Code in der obigen Schreibweise. Leerer String = ok, sonst Fehlertext.
String irSendCode(String code, int repOverride = -1) {
  if (!irTx) return "Sender nicht bereit";
  code.trim();
  int c1 = code.indexOf(':');
  if (c1 <= 0) return "Format: PROTOKOLL:Wert";
  String proto = code.substring(0, c1); proto.toUpperCase();
  String rest = code.substring(c1 + 1);
  bool ok = false;
  if (proto == "RAW") {                                   // RAW:38:9000,4500,…
    int c2 = rest.indexOf(':');
    uint16_t khz = c2 > 0 ? rest.substring(0, c2).toInt() : 38;
    String list = c2 > 0 ? rest.substring(c2 + 1) : rest;
    std::vector<uint16_t> buf;
    int s = 0;
    while (s < (int)list.length()) {
      int e = list.indexOf(',', s); if (e < 0) e = list.length();
      long v = list.substring(s, e).toInt(); if (v < 0) v = -v;      // Pausen auch als negative Zahl erlaubt
      if (v > 0 && v < 65536) buf.push_back(v);
      s = e + 1;
    }
    if (buf.size() < 2 || buf.size() > 1000) return "RAW: 2–1000 Werte";
    if (khz < 10 || khz > 100) return "RAW: Frequenz 10–100 kHz";
    int rep = repOverride >= 0 ? repOverride : irRepeats;
    for (int i = 0; i <= rep; i++) { irTx->sendRaw(buf.data(), buf.size(), khz); if (i < rep) delay(40); }
    ok = true;
  } else if (proto == "PRONTO") {                         // PRONTO:0000 006D …
    std::vector<uint16_t> buf;
    rest.replace(",", " "); rest.trim();
    int s = 0;
    while (s < (int)rest.length()) {
      while (s < (int)rest.length() && rest[s] == ' ') s++;
      int e = rest.indexOf(' ', s); if (e < 0) e = rest.length();
      if (e > s) buf.push_back((uint16_t)strtoul(rest.substring(s, e).c_str(), nullptr, 16));
      s = e + 1;
    }
    if (buf.size() < 6) return "PRONTO: zu kurz";
    irTx->sendPronto(buf.data(), buf.size(), repOverride >= 0 ? repOverride : irRepeats);
    ok = true;
  } else {
    decode_type_t t = strToDecodeType(proto.c_str());
    if (t == decode_type_t::UNKNOWN) return "Protokoll unbekannt: " + proto;
    String val = rest, sb, sr;
    int c2 = rest.indexOf(':');
    if (c2 >= 0) { val = rest.substring(0, c2); sb = rest.substring(c2 + 1); int c3 = sb.indexOf(':'); if (c3 >= 0) { sr = sb.substring(c3 + 1); sb = sb.substring(0, c3); } }
    if (hasACState(t)) {                                  // Klima: Zustand als Bytes
      std::vector<uint8_t> st;
      if (!parseHexBytes(val, st)) return "Zustand ungültig (Hex-Bytes)";
      ok = irTx->send(t, st.data(), st.size());
    } else {
      uint64_t v;
      if (!parseHex64(val, v)) return "Wert ungültig (Hex)";
      uint16_t bits = sb.length() ? sb.toInt() : IRsend::defaultBits(t);
      uint16_t rep = repOverride >= 0 ? repOverride : sr.length() ? sr.toInt() : irRepeats ? irRepeats : IRsend::minRepeats(t);
      if (!bits || bits > 64) return "Bits ungültig";
      ok = irTx->send(t, v, bits, rep);
    }
    if (!ok) return "Senden für " + proto + " nicht unterstützt";
  }
  irSent++; irLastAt = millis(); irLastCode = code; irLastErr = "";
  return "";
}

String irSend(const String& code, int rep = -1) {
  String e = irSendCode(code, rep);
  if (e.length()) { irFailed++; irLastErr = e; }
  mqDirty = wsDirty = true;
  return e;
}

// Empfangenes Signal -> Code-String
String irResultCode(const decode_results& r) {
  if (r.decode_type == decode_type_t::UNKNOWN || r.decode_type == decode_type_t::UNUSED) {
    uint16_t* raw = resultToRawArray(&r);
    uint16_t n = getCorrectedRawLength(&r);
    String s = "RAW:38:";
    for (uint16_t i = 0; i < n && i < 600; i++) { if (i) s += ','; s += raw[i]; }
    delete[] raw;
    return s;
  }
  String s = typeToString(r.decode_type, false) + ":";
  if (hasACState(r.decode_type)) {
    char b[3];
    for (uint16_t i = 0; i < r.bits / 8; i++) { sprintf(b, "%02X", r.state[i]); s += b; }
  } else {
    s += u64hex(r.value);
    if (r.bits != IRsend::defaultBits(r.decode_type)) s += ":" + String(r.bits);
  }
  return s;
}

// ---------- Eintraege ----------
IrEntry* irFind(int id) { for (auto& e : irList) if (e.id == id) return &e; return nullptr; }
int irFreeId() { int id = 0; while (irFind(id)) id++; return id; }

String irSwitch(IrEntry& e, bool on, const String& src) {
  const String& c = (!on && e.code2.length()) ? e.code2 : e.code1;   // nur ein Code: Umschalter (TV-Power)
  String err = irSend(c);
  if (!err.length()) { e.state = on ? 1 : 0; e.src = src; }
  return err;
}

void irSwitchStatus(JsonObject o, const IrEntry& e) {
  o["id"] = e.id; o["output"] = e.state == 1; o["source"] = e.src.length() ? e.src : "init";
}

// ---------- Deckenventilator ----------
String fanCode(const IrEntry& e, const char* key) {
  JsonDocument d; if (deserializeJson(d, e.fc)) return "";
  return jstr(d[key], "");
}
bool fanAbs(const IrEntry& e) { return fanCode(e, "s1").length() > 0; }   // feste Stufen-Tasten
int fanSpeeds(const IrEntry& e) {
  JsonDocument d; if (deserializeJson(d, e.fc)) return 0;
  int n = 0; while (n < 6 && d["s" + String(n + 1)].is<const char*>() && strlen(d["s" + String(n + 1)].as<const char*>())) n++;
  if (n) return n;
  if (d["up"].is<const char*>() || d["down"].is<const char*>()) return constrain((int)(d["n"] | 3), 1, 10);
  return d["power"].is<const char*>() ? 1 : 0;
}
bool fanHasLight(const IrEntry& e) { return fanCode(e, "light").length() || fanCode(e, "light_on").length(); }
// Zustand nur bekannt, wenn es getrennte Codes gibt (Licht an + Licht aus, feste Stufen). Mit Umschalt-Tasten
// (Licht, An/Aus) weiss das Geraet nie sicher, was gerade ist – dann wird kein Zustand gemeldet, nur umgeschaltet.
bool fanLightKnown(const IrEntry& e) { return fanCode(e, "light_on").length() && fanCode(e, "light_off").length(); }
bool fanPowerKnown(const IrEntry& e) { return fanAbs(e); }

// Plus/Minus-Fernbedienung: An/Aus (Umschalter) und schrittweise auf die Stufe
String fanRel(IrEntry& e, int sp, const String& src) {
  String err;
  if (sp == 0) {
    if (!e.speed) return "";
    String c = fanCode(e, "off"); if (!c.length()) c = fanCode(e, "power");
    if (!c.length()) return "Kein Aus-/An-Aus-Code";
    if ((err = irSend(c)).length()) return err;
    e.speed = 0; e.src = src; return "";
  }
  if (!e.speed) {                                   // einschalten: Ventilator laeuft mit der letzten Stufe an
    String c = fanCode(e, "power");
    if (!c.length()) return "Kein An/Aus-Code";
    if ((err = irSend(c)).length()) return err;
    e.speed = e.lastSpeed; e.src = src;
    delay(FAN_STEP_MS);
  }
  int diff = sp - e.speed;
  String c = fanCode(e, diff > 0 ? "up" : "down");
  if (diff && !c.length()) return diff > 0 ? "Kein Plus-Code" : "Kein Minus-Code";
  for (int i = 0; i < abs(diff); i++) {
    if (i) delay(FAN_STEP_MS);
    if ((err = irSend(c)).length()) return err;
    e.speed += diff > 0 ? 1 : -1; e.lastSpeed = e.speed;
  }
  e.src = src;
  return "";
}

// Stufe 0 = aus. Leerer String = ok.
String fanSpeed(IrEntry& e, int sp, const String& src) {
  int n = fanSpeeds(e);
  if (sp < 0 || sp > n) return "Stufe 0–" + String(n);
  if (!fanAbs(e)) return fanRel(e, sp, src);
  String c = fanCode(e, sp ? ("s" + String(sp)).c_str() : "off");
  if (!c.length()) return sp ? "Kein Code für Stufe " + String(sp) : "Kein Aus-Code";
  String err = irSend(c);
  if (err.length()) return err;
  e.speed = sp; if (sp) e.lastSpeed = sp; e.src = src;
  return "";
}

String fanLight(IrEntry& e, int on, const String& src) {     // on: 1 an, 0 aus, -1 umschalten
  String c;
  bool want = on < 0 ? !e.light : on == 1;
  c = fanCode(e, want ? "light_on" : "light_off");
  if (!c.length()) {
    c = fanCode(e, "light");                                  // nur Umschalt-Code: senden, wenn noetig
    if (!c.length()) return "Kein Licht-Code";
    if (on >= 0 && (bool)e.light == want) return "";
  }
  String err = irSend(c);
  if (!err.length()) { e.light = want; e.src = src; }
  return err;
}

void fanStatus(JsonObject o, const IrEntry& e) {
  o["id"] = e.id; o["speeds"] = fanSpeeds(e);
  if (fanPowerKnown(e)) { o["output"] = e.speed > 0; o["speed"] = e.speed; }
  else o["power_toggle"] = true;                            // nur umschaltbar, Zustand unbekannt
  if (fanLightKnown(e)) o["light"] = (bool)e.light;
  else if (fanHasLight(e)) o["light_toggle"] = true;
  if (fanCode(e, "rev").length()) o["reverse"] = (bool)e.dir;
  if (!fanAbs(e)) o["relative"] = true;
  o["source"] = e.src.length() ? e.src : "init";
}

// Empfangener Code von der Original-Fernbedienung: angenommenen Zustand nachfuehren
bool irTrack(const String& c) {
  bool hit = false;
  for (auto& e : irList) {
    if (e.type == "fan") {
      for (const char* k : FAN_KEYS) {
        if (fanCode(e, k) != c) continue;
        String key = k; hit = true; e.src = "remote";
        if (key == "off") e.speed = 0;
        else if (key[0] == 's') { e.speed = key.substring(1).toInt(); e.lastSpeed = e.speed; }
        else if (key == "power") e.speed = e.speed ? 0 : e.lastSpeed;
        else if (key == "up") { if (e.speed) e.speed = min(e.speed + 1, fanSpeeds(e)); e.lastSpeed = max<int>(e.speed, 1); }
        else if (key == "down") { if (e.speed) e.speed = max(e.speed - 1, 1); e.lastSpeed = max<int>(e.speed, 1); }
        else if (key == "light") e.light = !e.light;
        else if (key == "light_on") e.light = 1;
        else if (key == "light_off") e.light = 0;
        else if (key == "rev") e.dir = !e.dir;
        break;
      }
    } else if (e.type == "switch" && (e.code1 == c || e.code2 == c)) {
      hit = true; e.src = "remote";
      e.state = e.code2.length() ? (e.code1 == c ? 1 : 0) : (e.state == 1 ? 0 : 1);
    }
  }
  return hit;
}

// ---------- Status / Config ----------
void irStatus(JsonObject o, bool full = false) {
  o["id"] = 0;
  o["tx_pin"] = irTxPin; o["rx_pin"] = irRxPin;
  o["sent"] = irSent; o["failed"] = irFailed;
  if (irLastCode.length()) { o["last"]["code"] = irLastCode; o["last"]["ago_s"] = (millis() - irLastAt) / 1000; }
  if (irLastErr.length()) o["last_error"] = irLastErr;
  o["entries"] = irList.size();
  if (full && irRxPin >= 0) {
    JsonArray a = o["recent"].to<JsonArray>();
    for (int i = irRecent.size() - 1; i >= 0; i--) {
      JsonObject x = a.add<JsonObject>(); x["code"] = irRecent[i].code; x["ago_s"] = (millis() - irRecent[i].at) / 1000;
    }
  }
}

void irConfig(JsonObject o) {
  o["id"] = 0; o["tx_pin"] = irTxPin; o["tx_inverted"] = irTxInv; o["rx_pin"] = irRxPin; o["repeats"] = irRepeats;
  JsonArray a = o["entries"].to<JsonArray>();
  for (auto& e : irList) {
    JsonObject x = a.add<JsonObject>();
    x["id"] = e.id; x["name"] = e.name; x["type"] = e.type; x["code1"] = e.code1;
    if (e.code2.length()) x["code2"] = e.code2;
    if (e.fc.length()) { JsonDocument f; if (!deserializeJson(f, e.fc)) x["codes"] = f; }
  }
}

// Fuer Shelly.GetStatus / NotifyStatus: ir:0 und alle switch:<n>
void irFullStatus(JsonObject o) {
  irStatus(o["ir:0"].to<JsonObject>());
  for (auto& e : irList) {
    if (e.type == "switch") irSwitchStatus(o["switch:" + String(e.id)].to<JsonObject>(), e);
    else if (e.type == "fan") fanStatus(o["fan:" + String(e.id)].to<JsonObject>(), e);
  }
}

void irMqStatus() {
  JsonDocument a; irStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/ir:0", a, true);
  for (auto& e : irList) if (e.type == "switch") {
    JsonDocument s; irSwitchStatus(s.to<JsonObject>(), e); mqPub(mqPre() + "/status/switch:" + String(e.id), s, true);
  }
  for (auto& e : irList) if (e.type == "fan") {
    JsonDocument s; fanStatus(s.to<JsonObject>(), e); mqPub(mqPre() + "/status/fan:" + String(e.id), s, true);
  }
}

// ---------- Start / Loop ----------
void irBegin() {
  irLoad();
  irTx = new IRsend(irTxPin, irTxInv);
  irTx->begin();
  if (irRxPin >= 0) {
    irRx = new IRrecv(irRxPin, 1024, 50, true);          // 50 ms Pause: reicht fuer lange Klima-Rahmen
    irRx->setUnknownThreshold(12);
    irRx->enableIRIn();
  }
}

void irLoop() {
  if (!irRx || !irRx->decode(&irRes)) return;
  if (!irRes.repeat) {                                    // NEC-Wiederholrahmen nicht als eigenen Code
    String c = irResultCode(irRes);
    if (irTrack(c)) mqDirty = wsDirty = true;
    if (irRecent.empty() || irRecent.back().code != c || millis() - irRecent.back().at > 1500) {
      irRecent.push_back({c, millis()});
      if (irRecent.size() > IR_RECENT) irRecent.erase(irRecent.begin());
      if (mq.connected()) {                               // Ereignis fuer Cloud/Automationen
        JsonDocument n;
        n["src"] = devId; n["dst"] = mqPre() + "/events"; n["method"] = "NotifyEvent";
        n["params"]["ts"] = (double)time(nullptr);
        JsonObject ev = n["params"]["events"].add<JsonObject>();
        ev["component"] = "ir:0"; ev["id"] = 0; ev["event"] = "ir_received"; ev["code"] = c;
        for (auto& e : irList) if (e.code1 == c || e.code2 == c || (e.fc.length() && e.fc.indexOf("\"" + c + "\"") >= 0)) { ev["entry"] = e.id; ev["name"] = e.name; break; }
        mqPub(mqPre() + "/events/rpc", n, false);
      }
    } else irRecent.back().at = millis();
  }
  irRx->resume();
}

// ---------- RPC ----------
#ifdef ESP8266
bool irPinOk(int p, bool) { return p >= 0 && p <= 16 && !(p >= 6 && p <= 11); }
#else
bool irPinOk(int p, bool out) { return p >= 0 && p <= 39 && !(p >= 6 && p <= 11) && (!out || p <= 33); }
#endif

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "ir.getstatus") { irStatus(o, true); return true; }
  if (m == "ir.getconfig") { irConfig(o); return true; }
  if (m == "ir.setconfig") {
    JsonVariantConst c = p["config"];
    bool reboot = false;
    if (c["tx_pin"].is<int>()) { int v = c["tx_pin"]; if (!irPinOk(v, true)) { e = "tx_pin ungültig"; return true; } reboot |= v != irTxPin; irTxPin = v; }
    if (c["rx_pin"].is<int>()) { int v = c["rx_pin"]; if (v != -1 && !irPinOk(v, false)) { e = "rx_pin: -1 oder gültiger GPIO"; return true; } reboot |= v != irRxPin; irRxPin = v; }
    if (irRxPin >= 0 && irRxPin == irTxPin) { e = "tx_pin und rx_pin gleich"; return true; }
    if (c["repeats"].is<int>()) irRepeats = constrain(c["repeats"].as<int>(), 0, 20);
    if (c["tx_inverted"].is<bool>()) { reboot |= c["tx_inverted"].as<bool>() != irTxInv; irTxInv = c["tx_inverted"]; }
    irSave();
    if (reboot) rebootAt = millis() + 1500;
    o["restart_required"] = reboot;
    return true;
  }
  if (m == "ir.protocols") {
    JsonArray a = o["protocols"].to<JsonArray>();
    for (int i = 1; i <= kLastDecodeType; i++) {
      decode_type_t t = (decode_type_t)i;
      String n = typeToString(t, false);
      if (n == "UNKNOWN" || !n.length()) continue;
      if (!hasACState(t) && !IRsend::defaultBits(t)) continue;
      JsonObject x = a.add<JsonObject>(); x["name"] = n;
      if (hasACState(t)) x["state"] = true; else x["bits"] = IRsend::defaultBits(t);
    }
    a.add<JsonObject>()["name"] = "RAW"; a.add<JsonObject>()["name"] = "PRONTO";
    return true;
  }
  if (m == "ir.send") {
    // {code} | {protocol, value, bits?, repeats?} | {id, on?}
    int rep = p["repeats"].is<int>() ? constrain(p["repeats"].as<int>(), 0, 20) : -1;
    if (p["code"].is<const char*>()) { e = irSend(p["code"].as<const char*>(), rep); return true; }
    if (p["protocol"].is<const char*>()) {
      String c = String(p["protocol"].as<const char*>()) + ":";
      if (p["value"].is<const char*>()) c += p["value"].as<const char*>();
      else if (p["value"].is<uint64_t>()) c += u64hex(p["value"].as<uint64_t>());
      else { e = "value fehlt"; return true; }
      if (p["bits"].is<int>()) c += ":" + String(p["bits"].as<int>());
      e = irSend(c, rep); return true;
    }
    IrEntry* x = irFind(p["id"] | -1);
    if (!x) { e = "code, protocol/value oder id angeben"; return true; }
    if (x->type == "fan" && !fanPowerKnown(*x)) {
      String c = fanCode(*x, "power"); e = c.length() ? irSend(c, rep) : String("Kein An/Aus-Code");
    } else if (x->type == "fan") {
      if (p["speed"].is<int>()) e = fanSpeed(*x, p["speed"], "rpc");
      else e = fanSpeed(*x, p["on"].is<bool>() ? (p["on"].as<bool>() ? x->lastSpeed : 0) : (x->speed ? 0 : x->lastSpeed), "rpc");
    } else if (x->type == "switch") e = irSwitch(*x, p["on"].is<bool>() ? p["on"].as<bool>() : x->state != 1, "rpc");
    else e = irSend(p["on"].is<bool>() && !p["on"].as<bool>() && x->code2.length() ? x->code2 : x->code1, rep);
    return true;
  }
  if (m == "ir.add" || m == "ir.update") {
    IrEntry ne, *x = &ne;
    if (m == "ir.update") { x = irFind(p["id"] | -1); if (!x) { e = "id unbekannt"; return true; } }
    else { if (irList.size() >= IR_MAX_ENTRIES) { e = "Höchstens 40 Einträge"; return true; } ne.id = irFreeId(); }
    IrEntry old = *x;
    if (p["name"].is<const char*>()) x->name = p["name"].as<const char*>();
    if (p["type"].is<const char*>()) {
      String t = p["type"].as<const char*>();
      if (t != "button" && t != "switch" && t != "fan") { *x = old; e = "type: button|switch|fan"; return true; }
      x->type = t;
    }
    if (p["code1"].is<const char*>()) { x->code1 = p["code1"].as<const char*>(); x->code1.trim(); }
    if (p["code2"].is<const char*>()) { x->code2 = p["code2"].as<const char*>(); x->code2.trim(); }
    if (p["codes"].is<JsonObjectConst>()) {                 // Ventilator: nur bekannte Felder, leere weglassen
      JsonDocument f;
      for (const char* k : FAN_KEYS) {
        String v = jstr(p["codes"][k], ""); v.trim();
        if (!v.length()) continue;
        if (v.indexOf(':') <= 0) { *x = old; e = String("codes.") + k + " ungültig"; return true; }
        f[k] = v;
      }
      if (p["steps"].is<int>()) f["n"] = constrain(p["steps"].as<int>(), 1, 10);
      else { JsonDocument o2; if (!deserializeJson(o2, old.fc) && o2["n"].is<int>()) f["n"] = o2["n"]; }
      x->fc = ""; serializeJson(f, x->fc);
    } else if (p["steps"].is<int>() && x->fc.length()) {
      JsonDocument f; if (!deserializeJson(f, x->fc)) { f["n"] = constrain(p["steps"].as<int>(), 1, 10); x->fc = ""; serializeJson(f, x->fc); }
    }
    if (x->type == "fan") {
      if (!fanSpeeds(*x)) { *x = old; e = "Ventilator: Code für Stufe 1 oder An/Aus nötig"; return true; }
      x->code1 = ""; x->code2 = "";
    } else if (!x->code1.length() || x->code1.indexOf(':') <= 0) { *x = old; e = "code1 fehlt oder ungültig"; return true; }
    if (x->code2.length() && x->code2.indexOf(':') <= 0) { *x = old; e = "code2 ungültig"; return true; }
    if (m == "ir.add") irList.push_back(ne);
    if (irStoreSize() > IR_MAX_STORE) {
      if (m == "ir.add") irList.pop_back(); else *x = old;
      e = "Speicher voll (lange RAW-Codes?)"; return true;
    }
    irSave();
    o["id"] = (m == "ir.add" ? irList.back().id : x->id);
    return true;
  }
  if (m == "ir.delete") {
    int id = p["id"] | -1;
    for (auto it = irList.begin(); it != irList.end(); ++it)
      if (it->id == id) { irList.erase(it); irSave(); return true; }
    e = "id unbekannt"; return true;
  }
  if (m == "ir.clearrecent") { irRecent.clear(); return true; }
  if (m.startsWith("fan.")) {
    IrEntry* x = irFind(p["id"] | -1);
    if (!x || x->type != "fan") { e = "Kein Ventilator mit dieser id"; return true; }
    if (m == "fan.getstatus") { fanStatus(o, *x); return true; }
    if (m == "fan.getconfig") { o["id"] = x->id; o["name"] = x->name; o["speeds"] = fanSpeeds(*x); return true; }
    if (m == "fan.setconfig") {
      if (p["config"]["name"].is<const char*>()) { x->name = p["config"]["name"].as<const char*>(); irSave(); }
      o["restart_required"] = false; return true;
    }
    bool was = x->speed > 0, known = fanPowerKnown(*x), lknown = fanLightKnown(*x);
    if (m == "fan.set") {                                    // {id, on?, speed?, light?}
      if (!known && (p["speed"].is<int>() || p["on"].is<bool>())) { e = "Ventilator nur umschaltbar (An/Aus-Taste) – Fan.Toggle, Fan.Up, Fan.Down"; return true; }
      if (!lknown && p["light"].is<bool>()) { e = "Licht nur umschaltbar – Fan.LightToggle"; return true; }
      if (p["speed"].is<int>()) e = fanSpeed(*x, p["speed"], "rpc");
      else if (p["on"].is<bool>()) e = fanSpeed(*x, p["on"].as<bool>() ? x->lastSpeed : 0, "rpc");
      if (!e.length() && p["light"].is<bool>()) { if (p["speed"].is<int>() || p["on"].is<bool>()) delay(300); e = fanLight(*x, p["light"].as<bool>() ? 1 : 0, "rpc"); }
      if (!p["speed"].is<int>() && !p["on"].is<bool>() && !p["light"].is<bool>()) e = "on, speed oder light angeben";
    } else if (m == "fan.toggle") {
      if (known) e = fanSpeed(*x, was ? 0 : x->lastSpeed, "rpc");
      else { String c = fanCode(*x, "power"); e = c.length() ? irSend(c) : String("Kein An/Aus-Code"); }
    } else if (m == "fan.lighttoggle") {
      if (lknown) e = fanLight(*x, -1, "rpc");
      else { String c = fanCode(*x, "light"); e = c.length() ? irSend(c) : String("Kein Licht-Code"); }
    }
    else if (m == "fan.reverse") {
      String c = fanCode(*x, "rev");
      if (!c.length()) e = "Kein Richtungs-Code"; else { e = irSend(c); if (!e.length()) x->dir = !x->dir; }
    } else if (m == "fan.up" || m == "fan.down") {
      bool up = m == "fan.up";
      if (fanAbs(*x)) e = fanSpeed(*x, constrain(x->speed + (up ? 1 : -1), up ? 1 : 1, fanSpeeds(*x)), "rpc");
      else {
        String c = fanCode(*x, up ? "up" : "down");
        if (!c.length()) e = up ? "Kein Plus-Code" : "Kein Minus-Code";
        else if (!(e = irSend(c)).length() && x->speed) { x->speed = constrain(x->speed + (up ? 1 : -1), 1, fanSpeeds(*x)); x->lastSpeed = x->speed; x->src = "rpc"; }
      }
    } else return false;
    o["was_on"] = was;
    return true;
  }
  if (m.startsWith("switch.")) {
    IrEntry* x = irFind(p["id"] | -1);
    if (!x || x->type != "switch") { e = "Kein IR-Schalter mit dieser id"; return true; }
    if (m == "switch.getstatus") { irSwitchStatus(o, *x); return true; }
    if (m == "switch.getconfig") { o["id"] = x->id; o["name"] = x->name; return true; }
    if (m == "switch.setconfig") {
      if (p["config"]["name"].is<const char*>()) { x->name = p["config"]["name"].as<const char*>(); irSave(); }
      o["restart_required"] = false; return true;
    }
    bool was = x->state == 1;
    if (m == "switch.set" && !p["on"].is<bool>()) { e = "on fehlt"; return true; }
    bool on = m == "switch.toggle" ? !was : p["on"].as<bool>();
    if (m != "switch.set" && m != "switch.toggle") return false;
    e = irSwitch(*x, on, "rpc");
    o["was_on"] = was;
    return true;
  }
  return false;
}
