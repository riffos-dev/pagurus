// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Variante DEV_SPRECH: Sprechstelle an der Haustuer auf dem Ai-Thinker ESP32 Audio Kit (ESP32-A1S, Codec ES8388).
// Mikrofon + Lautsprecher per UDP zur Tuerspion-App (Tablet), Wechselsprechen. Bis zu 4 Klingeltaster direkt am Board,
// jeder meldet sich in der Pagurus Cloud als eigener Eingang (input:0 … input:3, NotifyEvent single_push) –
// in der Cloud unter Kameras → Klingel je Taster eine Klingel anlegen.
//
// Audio: 16 kHz, 16 Bit mono, 20-ms-Pakete (320 Abtastwerte), UDP-Port 7070.
//   "PGH"                 Gegenstelle -> Sprechstelle: Hallo/Keepalive (mind. alle 2 s, sonst nach 4 s Ende)
//   "PGK"                 Sprechstelle -> Gegenstelle: Antwort auf Hallo
//   "PGA" seq(u16 LE) PCM beide Richtungen: Audio. Solange von der Gegenstelle Audio kommt (+250 ms), schickt die
//                         Sprechstelle kein Mikrofon (Wechselsprechen).
//   intercom:0   codec, session, peer, talk (idle|listen|speak), Taster, Pegel …
#pragma once
#include <driver/i2s.h>
#include <Wire.h>
#include <lwip/sockets.h>
#include <fcntl.h>

#define AC_METHODS "Intercom.GetStatus", "Intercom.GetConfig", "Intercom.SetConfig", "Intercom.Ring", "Intercom.Tone",

#define SP_RATE   16000
#define SP_FRAME  320                   // 20 ms
#define SP_PORT   7070
#define SP_NBTN   4
#define SP_RING   8192                  // Wiedergabepuffer (512 ms), Zweierpotenz
#define SP_ES8388 0x10
#define SP_AC101  0x1A

struct SpCfg {
  int8_t pin[SP_NBTN] = {36, 19, 23, 18};   // KEY1, KEY3, KEY4, KEY5 auf dem Board
  bool inv = true;                      // Taster schliesst gegen GND
  uint8_t vol = 80;                     // Lautsprecher %
  uint8_t gain = 8;                     // Mikrofonverstaerkung 0 … 8 (× 3 dB)
  uint8_t micIn = 0;                    // 0 = Mikrofone auf dem Board (LIN1/RIN1), 1 = LIN2/RIN2 (Klinke)
  bool alc = true;                      // automatische Pegelregelung Mikrofon
  bool ding = true;                     // Gong am Lautsprecher beim Klingeln
  uint8_t dingVol = 60;
  uint16_t holdMs = 250;                // Wechselsprechen: Mikrofon nach Empfang so lange stumm
} spc;

struct SpState {
  String codec = "none", err;
  bool ok = false;
  volatile uint32_t helloAt = 0, rxAt = 0, txAt = 0;
  volatile uint32_t rxPk = 0, txPk = 0, lost = 0, under = 0;
  volatile uint16_t micPeak = 0, spkPeak = 0;
  volatile bool toneReq = false;
  sockaddr_in peer{};
  bool btn[SP_NBTN] = {}, raw[SP_NBTN] = {};
  uint32_t chg[SP_NBTN] = {}, ringAt[SP_NBTN] = {};
  int lastBtn = -1; uint32_t lastBtnAt = 0;
  uint32_t presses = 0;
} sps;

void mqPub(const String& topic, JsonDocument& d, bool retain);   // main.cpp
String mqPre();

// ======================= Einstellungen =======================
void spLoadCfg() {
  prefs.begin("sprech", true);
  for (int i = 0; i < SP_NBTN; i++) spc.pin[i] = prefs.getChar(("p" + String(i)).c_str(), spc.pin[i]);
  spc.inv = prefs.getBool("inv", true);
  spc.vol = prefs.getUChar("vol", 80);
  spc.gain = prefs.getUChar("gain", 8);
  spc.micIn = prefs.getUChar("mic", 0);
  spc.alc = prefs.getBool("alc", true);
  spc.ding = prefs.getBool("ding", true);
  spc.dingVol = prefs.getUChar("dvol", 60);
  spc.holdMs = prefs.getUShort("hold", 250);
  prefs.end();
}

void spSaveCfg() {
  prefs.begin("sprech", false);
  for (int i = 0; i < SP_NBTN; i++) prefs.putChar(("p" + String(i)).c_str(), spc.pin[i]);
  prefs.putBool("inv", spc.inv);
  prefs.putUChar("vol", spc.vol);
  prefs.putUChar("gain", spc.gain);
  prefs.putUChar("mic", spc.micIn);
  prefs.putBool("alc", spc.alc);
  prefs.putBool("ding", spc.ding);
  prefs.putUChar("dvol", spc.dingVol);
  prefs.putUShort("hold", spc.holdMs);
  prefs.end();
}

// ======================= Codec ES8388 =======================
bool spI2cProbe(uint8_t a) { Wire.beginTransmission(a); return Wire.endTransmission() == 0; }
bool esW(uint8_t r, uint8_t v) { Wire.beginTransmission(SP_ES8388); Wire.write(r); Wire.write(v); return Wire.endTransmission() == 0; }

void spApplyMic() {
  if (sps.codec != "es8388") return;
  uint8_t g = min<uint8_t>(spc.gain, 8);
  esW(0x09, (g << 4) | g);              // PGA links/rechts
  esW(0x0A, spc.micIn ? 0x50 : 0x00);   // LIN1/RIN1 bzw. LIN2/RIN2
  if (spc.alc) {                        // ALC Stereo, max. PGA +35,5 dB, Ziel -4,5 dB … , Rauschsperre
    esW(0x12, 0xE2); esW(0x13, 0xC0); esW(0x14, 0x12); esW(0x15, 0x06); esW(0x16, 0xC3);
  } else {
    esW(0x12, 0x22); esW(0x16, 0x00);
  }
}

void spApplyVol() {
  if (sps.codec != "es8388") return;
  uint8_t v = (uint32_t)min<uint8_t>(spc.vol, 100) * 33 / 100;   // 0 … 0x21 (-45 … +4,5 dB)
  esW(0x2E, v); esW(0x2F, v); esW(0x30, v); esW(0x31, v);
  digitalWrite(21, spc.vol ? HIGH : LOW);                         // Verstaerker NS4150
}

bool spEs8388Init() {
  bool ok = true;
  ok &= esW(0x19, 0x04);                // DAC stumm
  ok &= esW(0x01, 0x50);
  ok &= esW(0x02, 0x00);
  ok &= esW(0x08, 0x00);                // Slave, ESP32 liefert BCLK/LRCK/MCLK
  ok &= esW(0x04, 0xC0);                // DAC/Ausgaenge aus
  ok &= esW(0x00, 0x12);
  ok &= esW(0x17, 0x18);                // DAC 16 Bit I2S
  ok &= esW(0x18, 0x02);                // DAC 256 fs
  ok &= esW(0x26, 0x00);
  ok &= esW(0x27, 0x90);                // linker DAC -> linker Mischer
  ok &= esW(0x2A, 0x90);                // rechter DAC -> rechter Mischer
  ok &= esW(0x2B, 0x80);                // ADC und DAC mit gemeinsamem LRCK
  ok &= esW(0x2D, 0x00);
  ok &= esW(0x1A, 0x00); ok &= esW(0x1B, 0x00);   // DAC digital 0 dB
  ok &= esW(0x04, 0x3C);                // LOUT1/ROUT1 (Kopfhoerer) + LOUT2/ROUT2 (Lautsprecher)
  ok &= esW(0x03, 0xFF);                // ADC aus
  ok &= esW(0x0B, 0x02);
  ok &= esW(0x0C, 0x0C);                // ADC 16 Bit I2S
  ok &= esW(0x0D, 0x02);                // ADC 256 fs
  ok &= esW(0x10, 0x00); ok &= esW(0x11, 0x00);   // ADC digital 0 dB
  spApplyMic();
  ok &= esW(0x03, 0x09);                // ADC an, LIN/RIN an, Mikrofon-Bias aus (Elektret-Speisung auf dem Board)
  ok &= esW(0x02, 0x00);                // alles an
  ok &= esW(0x19, 0x00);                // DAC laut
  spApplyVol();
  return ok;
}

// ======================= I2S =======================
bool spI2sInit() {
  i2s_config_t c = {};
  c.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX | I2S_MODE_RX);
  c.sample_rate = SP_RATE;
  c.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
  c.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  c.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  c.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  c.dma_buf_count = 4;
  c.dma_buf_len = SP_FRAME;
  c.use_apll = true;
  c.tx_desc_auto_clear = true;
  c.fixed_mclk = 256 * SP_RATE;
  if (i2s_driver_install(I2S_NUM_0, &c, 0, nullptr) != ESP_OK) return false;
  i2s_pin_config_t p = {};
  p.mck_io_num = GPIO_NUM_0;
  p.bck_io_num = 27; p.ws_io_num = 25; p.data_out_num = 26; p.data_in_num = 35;
  if (i2s_set_pin(I2S_NUM_0, &p) != ESP_OK) return false;
  i2s_zero_dma_buffer(I2S_NUM_0);
  return true;
}

// ======================= Audio-Task =======================
static int16_t spRingBuf[SP_RING];
static uint32_t spHead = 0, spTail = 0;     // nur im Audio-Task
static int spSock = -1;

void spPush(const int16_t* s, int n) {
  for (int i = 0; i < n; i++) spRingBuf[(spHead + i) & (SP_RING - 1)] = s[i];
  spHead += n;
  if (spHead - spTail > 6400) spTail = spHead - 1600;   // > 400 ms Verzug: auf 100 ms kuerzen
}

bool spSession() { return sps.helloAt && millis() - sps.helloAt < 4000; }

void spOpenSock() {
  int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
  if (s < 0) return;
  sockaddr_in a{}; a.sin_family = AF_INET; a.sin_port = htons(SP_PORT); a.sin_addr.s_addr = htonl(INADDR_ANY);
  if (bind(s, (sockaddr*)&a, sizeof a) < 0) { close(s); return; }
  fcntl(s, F_SETFL, O_NONBLOCK);
  spSock = s;
}

void spRecv() {
  static uint8_t pk[1500];
  static uint16_t lastSeq = 0;
  sockaddr_in from; socklen_t fl = sizeof from;
  int n;
  while ((n = recvfrom(spSock, pk, sizeof pk, 0, (sockaddr*)&from, &fl)) > 0) {
    uint32_t now = millis();
    if (n >= 3 && !memcmp(pk, "PGH", 3)) {
      if (!spSession()) { spHead = spTail = 0; }
      sps.peer = from; sps.helloAt = now;
      sendto(spSock, "PGK", 3, 0, (sockaddr*)&from, sizeof from);
    } else if (n >= 7 && !memcmp(pk, "PGA", 3)) {
      uint16_t seq = pk[3] | (pk[4] << 8);
      if (sps.rxPk && (uint16_t)(seq - lastSeq) > 1 && (uint16_t)(seq - lastSeq) < 50) sps.lost += (uint16_t)(seq - lastSeq) - 1;
      lastSeq = seq;
      sps.peer = from; sps.helloAt = now; sps.rxAt = now; sps.rxPk++;
      spPush((const int16_t*)(pk + 5), (n - 5) / 2);
    }
    fl = sizeof from;
  }
}

// Gong: 659 Hz (E5) kurz, dann 523 Hz (C5) ausklingend
static int32_t spTonePos = -1;
int16_t spToneSample() {
  if (spTonePos < 0) return 0;
  const int32_t a = 5600, n = 22400;
  int32_t i = spTonePos++;
  if (i >= n) { spTonePos = -1; return 0; }
  float t, f, env;
  if (i < a) { t = i / (float)SP_RATE; f = 659.25f; env = expf(-t * 3.0f); }
  else { t = (i - a) / (float)SP_RATE; f = 523.25f; env = expf(-t * 2.2f); }
  float att = min(1.0f, (i < a ? i : i - a) / 80.0f);
  float amp = spc.dingVol / 100.0f * 14000.0f;
  return (int16_t)(amp * att * env * (0.8f * sinf(2 * PI * f * t) + 0.2f * sinf(4 * PI * f * t)));
}

void spTask(void*) {
  static int16_t in[SP_FRAME * 2], out[SP_FRAME * 2], mic[SP_FRAME];
  static uint8_t tx[5 + SP_FRAME * 2];
  uint16_t seq = 0;
  bool playing = false;
  uint32_t peakAt = 0; uint16_t mp = 0, sp = 0;
  for (;;) {
    if (spSock < 0 && WiFi.status() == WL_CONNECTED) spOpenSock();
    size_t got = 0;
    i2s_read(I2S_NUM_0, in, sizeof in, &got, pdMS_TO_TICKS(100));
    uint32_t now = millis();
    if (spSock >= 0) spRecv();
    if (sps.toneReq) { sps.toneReq = false; spTonePos = 0; }
    // Wiedergabe: erst nach 60 ms Vorlauf starten (Jitter im WLAN)
    uint32_t fill = spHead - spTail;
    if (!playing && fill >= 960) playing = true;
    for (int i = 0; i < SP_FRAME; i++) {
      int32_t v = 0;
      if (playing) {
        if (spHead != spTail) v = spRingBuf[spTail++ & (SP_RING - 1)];
        else { playing = false; sps.under++; }
      }
      v += spToneSample();
      v = constrain(v, -32768, 32767);
      if ((uint16_t)abs(v) > sp) sp = abs(v);
      out[2 * i] = out[2 * i + 1] = (int16_t)v;
    }
    size_t w;
    i2s_write(I2S_NUM_0, out, sizeof out, &w, pdMS_TO_TICKS(100));
    // Mikrofon: beide Kanaele mitteln
    int frames = got / 4;
    for (int i = 0; i < frames; i++) {
      int32_t v = ((int32_t)in[2 * i] + in[2 * i + 1]) / 2;
      mic[i] = (int16_t)v;
      if ((uint16_t)abs(v) > mp) mp = abs(v);
    }
    if (now - peakAt > 300) { sps.micPeak = mp; sps.spkPeak = sp; mp = sp = 0; peakAt = now; }
    if (spSock >= 0 && frames == SP_FRAME && spSession() && now - sps.rxAt > spc.holdMs) {
      memcpy(tx, "PGA", 3); tx[3] = seq & 0xFF; tx[4] = seq >> 8; seq++;
      memcpy(tx + 5, mic, SP_FRAME * 2);
      sockaddr_in p = sps.peer;
      if (sendto(spSock, tx, sizeof tx, 0, (sockaddr*)&p, sizeof p) > 0) { sps.txPk++; sps.txAt = now; }
    }
    if (!got) vTaskDelay(pdMS_TO_TICKS(10));
  }
}

// ======================= Klingeltaster =======================
bool spPinOk(int p) {
  static const int8_t ok[] = {2, 4, 5, 12, 13, 14, 15, 18, 19, 22, 23, 34, 36, 39};
  if (p < 0) return true;
  for (int8_t x : ok) if (x == p) return true;
  return false;
}

void spPinsSetup() {
  for (int i = 0; i < SP_NBTN; i++) {
    int p = spc.pin[i];
    if (p < 0) continue;
    pinMode(p, p >= 34 ? INPUT : (spc.inv ? INPUT_PULLUP : INPUT_PULLDOWN));   // 34–39 ohne interne Widerstaende
    sps.raw[i] = sps.btn[i] = (digitalRead(p) == (spc.inv ? LOW : HIGH));
  }
}

void spRingEvent(int i) {
  sps.lastBtn = i; sps.lastBtnAt = millis(); sps.presses++;
  if (spc.ding) sps.toneReq = true;
  JsonDocument n;
  n["src"] = devId; n["dst"] = mqPre() + "/events"; n["method"] = "NotifyEvent";
  double ts = (double)time(nullptr);
  n["params"]["ts"] = ts;
  JsonObject e = n["params"]["events"].add<JsonObject>();
  e["component"] = "input:" + String(i); e["id"] = i; e["event"] = "single_push"; e["ts"] = ts;
  mqPub(mqPre() + "/events/rpc", n, false);
  Serial.printf("[sprech] Taster %d\n", i + 1);
}

void spButtons() {
  uint32_t now = millis();
  for (int i = 0; i < SP_NBTN; i++) {
    int p = spc.pin[i];
    if (p < 0) continue;
    bool r = digitalRead(p) == (spc.inv ? LOW : HIGH);
    if (r != sps.raw[i]) { sps.raw[i] = r; sps.chg[i] = now; continue; }
    if (r != sps.btn[i] && now - sps.chg[i] >= 30) {           // 30 ms entprellt
      sps.btn[i] = r;
      mqDirty = wsDirty = true;
      if (r && (!sps.ringAt[i] || now - sps.ringAt[i] > 1500)) { sps.ringAt[i] = now; spRingEvent(i); }
    }
  }
}

// ======================= Status/Konfiguration =======================
void spStatus(JsonObject o) {
  o["id"] = 0;
  o["codec"] = sps.codec; o["ok"] = sps.ok;
  if (sps.err.length()) o["error"] = sps.err;
  bool s = spSession();
  o["session"] = s;
  if (s) o["peer"] = IPAddress(sps.peer.sin_addr.s_addr).toString();
  uint32_t now = millis();
  o["talk"] = !s ? "idle" : (now - sps.rxAt < 300 ? "listen" : "speak");   // Sicht der Sprechstelle: hoert Tablet / spricht
  o["port"] = SP_PORT;
  o["rx_pkts"] = sps.rxPk; o["tx_pkts"] = sps.txPk; o["lost"] = sps.lost; o["underruns"] = sps.under;
  o["mic_peak"] = sps.micPeak * 100 / 32767; o["spk_peak"] = sps.spkPeak * 100 / 32767;
  JsonArray b = o["buttons"].to<JsonArray>();
  for (int i = 0; i < SP_NBTN; i++) b.add(spc.pin[i] >= 0 && sps.btn[i]);
  if (sps.lastBtn >= 0) { o["last_button"] = sps.lastBtn + 1; o["last_button_ago_s"] = (now - sps.lastBtnAt) / 1000; }
  o["presses"] = sps.presses;
}

void spConfig(JsonObject o) {
  JsonArray p = o["pins"].to<JsonArray>();
  for (int i = 0; i < SP_NBTN; i++) p.add(spc.pin[i]);
  o["inv"] = spc.inv; o["vol"] = spc.vol; o["mic_gain"] = spc.gain; o["mic_in"] = spc.micIn;
  o["alc"] = spc.alc; o["ding"] = spc.ding; o["ding_vol"] = spc.dingVol; o["hold_ms"] = spc.holdMs;
  o["port"] = SP_PORT;
}

String spSetConfig(JsonVariantConst c) {
  if (c["pins"].is<JsonArrayConst>()) {
    JsonArrayConst a = c["pins"];
    int8_t np[SP_NBTN]; memcpy(np, spc.pin, sizeof np);
    for (int i = 0; i < SP_NBTN && i < (int)a.size(); i++) {
      int p = a[i] | -1;
      if (!spPinOk(p)) return "GPIO " + String(p) + " nicht erlaubt (Audio/Flash)";
      for (int j = 0; j < i; j++) if (p >= 0 && np[j] == p) return "GPIO " + String(p) + " doppelt";
      np[i] = p;
    }
    memcpy(spc.pin, np, sizeof np);
  }
  if (c["inv"].is<bool>()) spc.inv = c["inv"];
  if (c["vol"].is<int>()) spc.vol = constrain(c["vol"].as<int>(), 0, 100);
  if (c["mic_gain"].is<int>()) spc.gain = constrain(c["mic_gain"].as<int>(), 0, 8);
  if (c["mic_in"].is<int>()) spc.micIn = c["mic_in"].as<int>() ? 1 : 0;
  if (c["alc"].is<bool>()) spc.alc = c["alc"];
  if (c["ding"].is<bool>()) spc.ding = c["ding"];
  if (c["ding_vol"].is<int>()) spc.dingVol = constrain(c["ding_vol"].as<int>(), 0, 100);
  if (c["hold_ms"].is<int>()) spc.holdMs = constrain(c["hold_ms"].as<int>(), 0, 2000);
  spSaveCfg();
  spPinsSetup(); spApplyMic(); spApplyVol();
  return "";
}

void spFullStatus(JsonObject o) { spStatus(o["intercom:0"].to<JsonObject>()); }
void spMqStatus() { JsonDocument a; spStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/intercom:0", a, true); }

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "intercom.getstatus") { spStatus(o); return true; }
  if (m == "intercom.getconfig") { spConfig(o); return true; }
  if (m == "intercom.setconfig") { e = spSetConfig(p["config"]); o["restart_required"] = false; return true; }
  if (m == "intercom.ring") {           // Taster nachstellen (Test)
    int i = p["id"] | 0;
    if (i < 0 || i >= SP_NBTN) { e = "id 0 … 3"; return true; }
    spRingEvent(i); return true;
  }
  if (m == "intercom.tone") { sps.toneReq = true; return true; }
  return false;
}

// ======================= Start/Schleife =======================
void spBegin() {
  spLoadCfg();
  pinMode(21, OUTPUT); digitalWrite(21, LOW);
  spPinsSetup();
  Wire.begin(33, 32, 100000);
  if (spI2cProbe(SP_ES8388)) sps.codec = "es8388";
  else if (spI2cProbe(SP_AC101)) sps.codec = "ac101";
  if (!spI2sInit()) { sps.err = "I2S-Start fehlgeschlagen"; return; }
  if (sps.codec == "es8388") {
    sps.ok = spEs8388Init();
    if (!sps.ok) sps.err = "ES8388 antwortet nicht richtig";
  } else if (sps.codec == "ac101") sps.err = "Codec AC101 (ältere A1S-Ausführung) wird noch nicht unterstützt";
  else sps.err = "Kein Codec gefunden (I2C 0x10/0x1A)";
  Serial.printf("[sprech] Codec %s %s\n", sps.codec.c_str(), sps.ok ? "ok" : sps.err.c_str());
  xTaskCreatePinnedToCore(spTask, "sprech", 6144, nullptr, 5, nullptr, 1);
}

void spLoop() {
  static uint32_t at = 0;
  if (millis() - at < 5) return;
  at = millis();
  spButtons();
  static bool lastSess = false;
  bool s = spSession();
  if (s != lastSess) { lastSess = s; mqDirty = wsDirty = true; }
}
