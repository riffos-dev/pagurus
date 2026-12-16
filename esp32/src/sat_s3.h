// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Variante DEV_SAT: Sprach-Satellit auf dem ESP32-S3 (SuperMini, DevKitC-1, XIAO …) mit I2S-Mikrofon INMP441,
// I2S-Verstaerker MAX98357A (+ Lautsprecher 4–8 Ohm), Taster und WS2812-LED. Spricht mit dem Sprachdienst der
// Pagurus Cloud (Add-on Sprache, cloud/voice/sats.py) per UDP, Port 10700:
//   PVH {json}  -> Hallo alle 2 s            PVK {json} <- Antwort (stream = Mikrofon laufend schicken)
//   PVA seq PCM -> Mikrofon 16 kHz/16 Bit     PVA seq PCM <- Antwort/Durchsage, PVE <- Ende
//   PVB {json}  -> Taste                      PVS {json} <- Zustand idle|listen|think|speak|error + Ton
//                                             PVC {json} <- Lautstaerke, Betriebsart, LED, Raum
// Das Aktivierungswort erkennt der Dienst. Kurz druecken = zuhoeren bzw. Antwort abbrechen,
// 2 s halten = Mikrofon aus/an (LED rot). Status in der Cloud: voice:0.
#pragma once
#include <driver/i2s.h>
#include <lwip/sockets.h>
#include <fcntl.h>
#include <Adafruit_NeoPixel.h>

#define AC_METHODS "Satellite.GetStatus", "Satellite.GetConfig", "Satellite.SetConfig", "Satellite.Beep", "Satellite.Listen",

#define SAT_RATE  16000
#define SAT_FRAME 320                    // 20 ms
#define SAT_PORT  10700
#define SAT_RING  16384                  // Wiedergabepuffer 1 s, Zweierpotenz
#define SAT_NPIN  10

enum { ST_IDLE, ST_LISTEN, ST_THINK, ST_SPEAK, ST_ERROR };
static const char* const ST_NAME[] = {"idle", "listen", "think", "speak", "error"};
static const char* const PIN_KEY[SAT_NPIN] = {"mic_sck", "mic_ws", "mic_sd", "amp_bclk", "amp_lrc", "amp_din", "amp_sd",
                                              "button", "button2", "led"};

struct SatCfg {
  String server;                         // leer = Rechner des MQTT-Servers
  uint16_t port = SAT_PORT;
  String mode = "wake";                  // wake = Aktivierungswort (Mikrofon laufend), button = nur nach Tastendruck
  String room;                           // nur wenn das Geraet nicht in der Cloud eingebunden ist
  uint8_t vol = 60, led = 40, gain = 24; // Lautstaerke %, LED-Helligkeit %, Mikrofon-Verstaerkung dB (digital)
  uint8_t micCh = 0;                     // 0 = links (L/R des INMP441 an GND), 1 = rechts
  uint8_t ledN = 1;                      // Anzahl WS2812 (1 = LED auf dem Board, z. B. 12er-Ring)
  bool muted = false;
  //                  mic SCK, WS, SD, amp BCLK, LRC, DIN, SD, Taste, Taste 2 (BOOT), LED
  int8_t pin[SAT_NPIN] = {4, 5, 6, 7, 8, 9, 10, 1, 0, 48};
} sc;

struct SatState {
  volatile uint32_t srvIp = 0, pvkAt = 0, stAt = 0, helloAt = 0, errAt = 0, wakeAt = 0;
  volatile bool stream = false, pressReq = false, pve = false, playing = false;
  volatile uint8_t st = ST_IDLE;
  volatile int8_t beepReq = -1;
  volatile uint32_t rxPk = 0, txPk = 0, lost = 0, under = 0;
  volatile uint16_t micPeak = 0, spkPeak = 0;
  volatile bool saveReq = false;
  String wake, err, srvHost;
  uint32_t presses = 0, resolveAt = 0;
  bool i2sOk = false;
} ss;

Adafruit_NeoPixel* satLed = nullptr;
void mqPub(const String& topic, JsonDocument& d, bool retain);   // main.cpp
String mqPre();
void saveCfg();

// ======================= Einstellungen =======================
void satLoadCfg() {
  prefs.begin("sat", true);
  sc.server = prefs.getString("srv", "");
  sc.port = prefs.getUShort("port", SAT_PORT);
  sc.mode = prefs.getString("mode", "wake");
  sc.room = prefs.getString("room", "");
  sc.vol = prefs.getUChar("vol", 60);
  sc.led = prefs.getUChar("led", 40);
  sc.gain = prefs.getUChar("gain", 24);
  sc.micCh = prefs.getUChar("mch", 0);
  sc.ledN = prefs.getUChar("ledn", 1);
  sc.muted = prefs.getBool("mute", false);
  for (int i = 0; i < SAT_NPIN; i++) sc.pin[i] = prefs.getChar(("p" + String(i)).c_str(), sc.pin[i]);
  prefs.end();
}

void satSaveCfg() {
  prefs.begin("sat", false);
  prefs.putString("srv", sc.server);
  prefs.putUShort("port", sc.port);
  prefs.putString("mode", sc.mode);
  prefs.putString("room", sc.room);
  prefs.putUChar("vol", sc.vol);
  prefs.putUChar("led", sc.led);
  prefs.putUChar("gain", sc.gain);
  prefs.putUChar("mch", sc.micCh);
  prefs.putUChar("ledn", sc.ledN);
  prefs.putBool("mute", sc.muted);
  for (int i = 0; i < SAT_NPIN; i++) prefs.putChar(("p" + String(i)).c_str(), sc.pin[i]);
  prefs.end();
}

bool satPinOk(int p) {                   // ESP32-S3: ohne USB (19/20), Flash/PSRAM (26–37) und Strapping 45/46
  if (p < 0) return true;
  return (p >= 0 && p <= 18) || p == 21 || (p >= 38 && p <= 44) || p == 47 || p == 48;
}

// ======================= I2S =======================
bool satI2sInit() {
  // Mikrofon INMP441: I2S0, 32-Bit-Slots (24 Bit Daten), ein Kanal
  i2s_config_t m = {};
  m.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  m.sample_rate = SAT_RATE;
  m.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  m.channel_format = sc.micCh ? I2S_CHANNEL_FMT_ONLY_RIGHT : I2S_CHANNEL_FMT_ONLY_LEFT;
  m.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  m.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  m.dma_buf_count = 4;
  m.dma_buf_len = SAT_FRAME;
  if (i2s_driver_install(I2S_NUM_0, &m, 0, nullptr) != ESP_OK) { ss.err = "I2S Mikrofon"; return false; }
  i2s_pin_config_t pm = {};
  pm.mck_io_num = I2S_PIN_NO_CHANGE;
  pm.bck_io_num = sc.pin[0]; pm.ws_io_num = sc.pin[1]; pm.data_in_num = sc.pin[2]; pm.data_out_num = I2S_PIN_NO_CHANGE;
  if (i2s_set_pin(I2S_NUM_0, &pm) != ESP_OK) { ss.err = "I2S Mikrofon: Pins"; return false; }
  // Verstaerker MAX98357A: I2S1, 16 Bit Stereo (gleiches Signal links/rechts)
  i2s_config_t a = {};
  a.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
  a.sample_rate = SAT_RATE;
  a.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
  a.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  a.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  a.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  a.dma_buf_count = 6;
  a.dma_buf_len = SAT_FRAME;
  a.tx_desc_auto_clear = true;          // nichts zu spielen = Stille
  if (i2s_driver_install(I2S_NUM_1, &a, 0, nullptr) != ESP_OK) { ss.err = "I2S Verstärker"; return false; }
  i2s_pin_config_t pa = {};
  pa.mck_io_num = I2S_PIN_NO_CHANGE;
  pa.bck_io_num = sc.pin[3]; pa.ws_io_num = sc.pin[4]; pa.data_out_num = sc.pin[5]; pa.data_in_num = I2S_PIN_NO_CHANGE;
  if (i2s_set_pin(I2S_NUM_1, &pa) != ESP_OK) { ss.err = "I2S Verstärker: Pins"; return false; }
  i2s_zero_dma_buffer(I2S_NUM_1);
  return true;
}

void satAmp(bool on) {
  static int8_t last = -1;
  if (sc.pin[6] < 0 || last == (int8_t)on) return;
  last = on;
  digitalWrite(sc.pin[6], on ? HIGH : LOW);
}

// ======================= Toene =======================
// Folgen aus (Frequenz Hz, Dauer ms); Frequenz 0 = Pause
static const uint16_t BEEP_WAKE[] = {880, 70, 0, 25, 1320, 90, 0, 0};
static const uint16_t BEEP_OK[] = {1320, 90, 0, 0};
static const uint16_t BEEP_ERR[] = {440, 120, 0, 30, 330, 180, 0, 0};
static const uint16_t BEEP_MUTE[] = {660, 90, 0, 25, 440, 140, 0, 0};
static const uint16_t BEEP_UNMUTE[] = {440, 90, 0, 25, 660, 140, 0, 0};
static const uint16_t BEEP_TEST[] = {523, 150, 659, 150, 784, 150, 1047, 300, 0, 0};
static const uint16_t* const BEEPS[] = {BEEP_WAKE, BEEP_OK, BEEP_ERR, BEEP_MUTE, BEEP_UNMUTE, BEEP_TEST};
enum { BP_WAKE, BP_OK, BP_ERR, BP_MUTE, BP_UNMUTE, BP_TEST };

static const uint16_t* bpSeq = nullptr;
static int bpIdx = 0;
static int32_t bpPos = 0;
static float bpPh = 0;

bool satBeeping() { return bpSeq != nullptr; }

int16_t satBeepSample() {
  while (bpSeq) {
    uint16_t f = bpSeq[bpIdx * 2], ms = bpSeq[bpIdx * 2 + 1];
    if (!ms) { bpSeq = nullptr; break; }
    int32_t n = ms * (SAT_RATE / 1000);
    if (bpPos >= n) { bpIdx++; bpPos = 0; bpPh = 0; continue; }
    int32_t i = bpPos++;
    if (!f) return 0;
    float env = min(1.0f, min(i, n - i) / 160.0f);             // 10 ms weich ein/aus
    bpPh += 2 * PI * f / SAT_RATE;
    if (bpPh > 2 * PI) bpPh -= 2 * PI;
    return (int16_t)(9000 * env * sinf(bpPh));
  }
  return 0;
}

void satBeepStart(int k) {
  if (k < 0 || k > BP_TEST) return;
  bpSeq = BEEPS[k]; bpIdx = 0; bpPos = 0; bpPh = 0;
  if (k == BP_ERR) ss.errAt = millis();
  if (k == BP_WAKE) ss.wakeAt = millis();
}

// ======================= Netz =======================
static int satSock = -1;
static int16_t satRing[SAT_RING];
static uint32_t rHead = 0, rTail = 0;

bool satConnected() { return ss.pvkAt && millis() - ss.pvkAt < 7000; }

void satSend(const char* kind, const uint8_t* data, size_t n) {
  if (satSock < 0 || !ss.srvIp) return;
  static uint8_t buf[700];
  if (n + 3 > sizeof buf) return;
  memcpy(buf, kind, 3);
  if (n) memcpy(buf + 3, data, n);
  sockaddr_in a{}; a.sin_family = AF_INET; a.sin_port = htons(sc.port); a.sin_addr.s_addr = ss.srvIp;
  sendto(satSock, buf, n + 3, 0, (sockaddr*)&a, sizeof a);
}

void satSendJson(const char* kind, JsonDocument& d) {
  char b[400];
  size_t n = serializeJson(d, b, sizeof b);
  satSend(kind, (const uint8_t*)b, n);
}

void satHello() {
  JsonDocument d;
  d["id"] = devId; d["name"] = cfg.name.length() ? cfg.name : devId; d["fw"] = FW_VERSION;
  d["mode"] = sc.mode; d["vol"] = sc.vol; d["led"] = sc.led; d["mic"] = sc.gain; d["muted"] = sc.muted;
  if (sc.room.length()) d["room"] = sc.room;
  d["rssi"] = WiFi.RSSI();
  satSendJson("PVH", d);
  ss.helloAt = millis();
}

void satSetState(uint8_t st) { if (ss.st != st) { ss.st = st; ss.stAt = millis(); mqDirty = wsDirty = true; } }

void satApplyPvc(JsonVariantConst c) {
  if (c["vol"].is<int>()) sc.vol = constrain(c["vol"].as<int>(), 0, 100);
  if (c["led"].is<int>()) sc.led = constrain(c["led"].as<int>(), 0, 100);
  if (c["mode"].is<const char*>()) { String m = c["mode"].as<const char*>(); if (m == "wake" || m == "button") sc.mode = m; }
  if (c["room"].is<const char*>()) sc.room = c["room"].as<const char*>();
  ss.saveReq = true;
}

void satRecv() {
  static uint8_t pk[1500];
  static uint16_t lastSeq = 0;
  sockaddr_in from; socklen_t fl = sizeof from;
  int n;
  while ((n = recvfrom(satSock, pk, sizeof pk, 0, (sockaddr*)&from, &fl)) > 0) {
    fl = sizeof from;
    if (n < 3 || from.sin_addr.s_addr != ss.srvIp) continue;
    if (!memcmp(pk, "PVA", 3) && n > 5) {
      uint16_t seq = pk[3] | (pk[4] << 8);
      if (ss.rxPk && (uint16_t)(seq - lastSeq) > 1 && (uint16_t)(seq - lastSeq) < 50) ss.lost += (uint16_t)(seq - lastSeq) - 1;
      lastSeq = seq; ss.rxPk++;
      int cnt = (n - 5) / 2;
      const int16_t* s = (const int16_t*)(pk + 5);
      for (int i = 0; i < cnt; i++) satRing[(rHead + i) & (SAT_RING - 1)] = s[i];
      rHead += cnt;
      if (rHead - rTail > SAT_RING - SAT_FRAME) rTail = rHead - SAT_RING / 2;   // Ueberlauf: Haelfte verwerfen
      continue;
    }
    JsonDocument d;
    if (deserializeJson(d, (const char*)pk + 3, n - 3)) continue;
    if (!memcmp(pk, "PVK", 3)) {
      ss.pvkAt = millis(); ss.stream = d["stream"] | false; ss.wake = d["wake"] | "";
    } else if (!memcmp(pk, "PVS", 3)) {
      ss.pvkAt = millis();
      String st = d["st"] | "idle";
      for (uint8_t i = 0; i <= ST_ERROR; i++) if (st == ST_NAME[i]) satSetState(i);
      String b = d["beep"] | "";
      if (b == "wake") { if (millis() - ss.wakeAt > 800) ss.beepReq = BP_WAKE; }   // Taste hat schon gepiept
      else if (b == "ok") ss.beepReq = BP_OK;
      else if (b == "err") ss.beepReq = BP_ERR;
      if (ss.st == ST_SPEAK) ss.pve = false;
    } else if (!memcmp(pk, "PVE", 3)) {
      ss.pve = true;
    } else if (!memcmp(pk, "PVC", 3)) {
      satApplyPvc(d.as<JsonVariantConst>());
    }
  }
}

void satOpenSock() {
  int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
  if (s < 0) return;
  sockaddr_in a{}; a.sin_family = AF_INET; a.sin_port = htons(SAT_PORT); a.sin_addr.s_addr = htonl(INADDR_ANY);
  if (bind(s, (sockaddr*)&a, sizeof a) < 0) { close(s); return; }
  fcntl(s, F_SETFL, O_NONBLOCK);
  satSock = s;
}

// ======================= Audio-Task =======================
void satTask(void*) {
  static int32_t raw[SAT_FRAME];
  static int16_t mic[SAT_FRAME], out[SAT_FRAME * 2];
  static uint8_t tx[2 + SAT_FRAME * 2];
  uint16_t seq = 0;
  float dcX = 0, dcY = 0;
  uint32_t peakAt = 0, quietAt = 0; uint16_t mp = 0, sp = 0;
  for (;;) {
    if (satSock < 0 && WiFi.status() == WL_CONNECTED) satOpenSock();
    size_t got = 0;
    i2s_read(I2S_NUM_0, raw, sizeof raw, &got, pdMS_TO_TICKS(100));
    uint32_t now = millis();
    if (satSock >= 0) {
      satRecv();
      if (ss.srvIp && now - ss.helloAt > 2000) satHello();
    }
    if (ss.beepReq >= 0) { satBeepStart(ss.beepReq); ss.beepReq = -1; }
    if (ss.pressReq) {                  // Taste: zuhoeren bzw. Antwort abbrechen
      ss.pressReq = false;
      if (satConnected()) {
        const char* ev = "{\"ev\":\"press\"}";
        satSend("PVB", (const uint8_t*)ev, strlen(ev));
        if (ss.st == ST_SPEAK) { rTail = rHead; ss.playing = false; satSetState(ST_IDLE); }
        else if (ss.st == ST_IDLE) { satSetState(ST_LISTEN); satBeepStart(BP_WAKE); }
      } else satBeepStart(BP_ERR);
    }
    // Mikrofon: 24 Bit -> 16 Bit, Gleichanteil weg, Verstaerkung
    int frames = got / 4;
    float g = powf(10.0f, sc.gain / 20.0f);
    for (int i = 0; i < frames; i++) {
      float x = (float)(raw[i] >> 16);
      dcY = x - dcX + 0.995f * dcY; dcX = x;
      int32_t v = (int32_t)(dcY * g);
      v = constrain(v, -32768, 32767);
      mic[i] = (int16_t)v;
      if ((uint16_t)abs(v) > mp) mp = abs(v);
    }
    bool listen = ss.st == ST_LISTEN || (ss.st == ST_IDLE && ss.stream && sc.mode == "wake");
    if (satSock >= 0 && frames == SAT_FRAME && satConnected() && !sc.muted && listen) {
      tx[0] = seq & 0xFF; tx[1] = seq >> 8; seq++;
      if (satBeeping()) memset(tx + 2, 0, SAT_FRAME * 2);   // eigener Ton nicht ins Mikrofon
      else memcpy(tx + 2, mic, SAT_FRAME * 2);
      satSend("PVA", tx, sizeof tx);
      ss.txPk++;
    }
    // Wiedergabe: Antwort aus dem Puffer (ab 100 ms Vorlauf bzw. Ende gemeldet) plus Toene
    uint32_t fill = rHead - rTail;
    if (!ss.playing && fill && (fill >= 1600 || ss.pve)) ss.playing = true;
    bool active = ss.playing || satBeeping();
    if (active) {
      float vg = sc.vol * sc.vol / 10000.0f;
      float bg = sc.vol ? max(0.15f, vg) : 0;
      for (int i = 0; i < SAT_FRAME; i++) {
        float v = 0;
        if (ss.playing) {
          if (rHead != rTail) v = satRing[rTail++ & (SAT_RING - 1)] * vg;
          else if (ss.pve) { ss.playing = false; ss.pve = false; }
          else { ss.playing = false; ss.under++; }
        }
        v += satBeepSample() * bg;
        int32_t s = constrain((int32_t)v, -32768, 32767);
        if ((uint16_t)abs(s) > sp) sp = abs(s);
        out[2 * i] = out[2 * i + 1] = (int16_t)s;
      }
      satAmp(true);
      quietAt = now;
      size_t w;
      i2s_write(I2S_NUM_1, out, sizeof out, &w, pdMS_TO_TICKS(40));
    } else if (now - quietAt > 600) satAmp(false);                // Verstaerker aus, kein Rauschen
    if (now - peakAt > 250) { ss.micPeak = mp; ss.spkPeak = sp; mp = sp = 0; peakAt = now; }
    if (!got) vTaskDelay(pdMS_TO_TICKS(10));
  }
}

// ======================= Taster =======================
void satButtons() {
  static bool raw[2], btn[2];
  static uint32_t chg[2], downAt[2];
  static bool longDone[2];
  uint32_t now = millis();
  for (int k = 0; k < 2; k++) {
    int p = sc.pin[7 + k];
    if (p < 0) continue;
    bool r = digitalRead(p) == LOW;
    if (r != raw[k]) { raw[k] = r; chg[k] = now; continue; }
    if (r != btn[k] && now - chg[k] >= 30) {
      btn[k] = r;
      if (r) { downAt[k] = now; longDone[k] = false; }
      else if (!longDone[k]) { ss.presses++; ss.pressReq = true; }
    }
    if (btn[k] && !longDone[k] && now - downAt[k] >= 2000) {      // 2 s halten: Mikrofon aus/an
      longDone[k] = true;
      sc.muted = !sc.muted;
      ss.beepReq = sc.muted ? BP_MUTE : BP_UNMUTE;
      ss.saveReq = true; mqDirty = wsDirty = true;
    }
  }
}

// ======================= LED =======================
void satLedShow() {
  if (!satLed) return;
  uint32_t now = millis();
  float b = sc.led / 100.0f;
  uint8_t r = 0, g = 0, bl = 0;
  float t = now / 1000.0f;
  if (WiFi.status() != WL_CONNECTED || !satConnected()) {           // kein Sprachdienst: orange blinken
    if ((now / 500) % 4 == 0) { r = 255; g = 90; b *= 0.4f; }
  } else if (ss.st == ST_ERROR || (ss.errAt && now - ss.errAt < 900)) {
    if ((now / 120) % 2 == 0) r = 255;
  } else if (ss.st == ST_LISTEN) { bl = 255; g = 40; }
  else if (ss.st == ST_THINK) { float p = 0.35f + 0.65f * (0.5f + 0.5f * sinf(t * 9)); bl = 255 * p; g = 120 * p; }
  else if (ss.st == ST_SPEAK) { float p = 0.3f + 0.7f * min(1.0f, ss.spkPeak / 12000.0f); g = 255 * p; bl = 60 * p; }
  else if (sc.muted) { r = 255; b *= 0.25f; }
  for (int i = 0; i < sc.ledN; i++) satLed->setPixelColor(i, satLed->Color(r * b, g * b, bl * b));
  satLed->show();
}

// ======================= Server-Adresse =======================
void satResolve() {
  if (WiFi.status() != WL_CONNECTED) return;
  String h = sc.server;
  if (!h.length()) { h = cfg.mqServer; int c = h.lastIndexOf(':'); if (c > 0) h = h.substring(0, c); }
  h.trim();
  ss.srvHost = h;
  if (!h.length()) { ss.srvIp = 0; ss.err = "Kein Sprachdienst eingetragen (und kein MQTT-Server)"; return; }
  IPAddress ip;
  if (ip.fromString(h) || WiFi.hostByName(h.c_str(), ip)) {
    if (ss.srvIp != (uint32_t)ip) { ss.srvIp = (uint32_t)ip; ss.helloAt = 0; }
    if (ss.err.startsWith("Kein Sprachdienst") || ss.err.startsWith("Name ")) ss.err = "";
  } else ss.err = "Name " + h + " nicht auflösbar";
}

// ======================= Status/Konfiguration =======================
void satStatus(JsonObject o) {
  o["id"] = 0;
  o["state"] = ST_NAME[ss.st];
  o["connected"] = satConnected();
  o["server"] = ss.srvHost; o["port"] = sc.port;
  if (ss.srvIp) o["server_ip"] = IPAddress(ss.srvIp).toString();
  o["mode"] = sc.mode; o["wake"] = ss.wake; o["streaming"] = ss.stream && sc.mode == "wake" && !sc.muted;
  o["muted"] = sc.muted; o["vol"] = sc.vol;
  o["ok"] = ss.i2sOk;
  if (ss.err.length()) o["error"] = ss.err;
  o["rx_pkts"] = ss.rxPk; o["tx_pkts"] = ss.txPk; o["lost"] = ss.lost; o["underruns"] = ss.under;
  o["mic_peak"] = ss.micPeak * 100 / 32767; o["spk_peak"] = ss.spkPeak * 100 / 32767;
  o["presses"] = ss.presses;
}

void satConfig(JsonObject o) {
  o["server"] = sc.server; o["port"] = sc.port; o["mode"] = sc.mode; o["room"] = sc.room;
  o["vol"] = sc.vol; o["led"] = sc.led; o["mic_gain"] = sc.gain; o["mic_ch"] = sc.micCh; o["led_n"] = sc.ledN;
  o["muted"] = sc.muted;
  JsonObject p = o["pins"].to<JsonObject>();
  for (int i = 0; i < SAT_NPIN; i++) p[PIN_KEY[i]] = sc.pin[i];
}

String satSetConfig(JsonVariantConst c, bool& restart) {
  if (c["pins"].is<JsonObjectConst>()) {
    int8_t np[SAT_NPIN]; memcpy(np, sc.pin, sizeof np);
    for (int i = 0; i < SAT_NPIN; i++) {
      if (!c["pins"][PIN_KEY[i]].is<int>()) continue;
      int p = c["pins"][PIN_KEY[i]];
      if (!satPinOk(p)) return "GPIO " + String(p) + " nicht erlaubt (USB, Flash/PSRAM oder Strapping)";
      np[i] = p;
    }
    for (int i = 0; i < SAT_NPIN; i++)
      for (int j = 0; j < i; j++) if (np[i] >= 0 && np[i] == np[j]) return "GPIO " + String(np[i]) + " doppelt";
    if (np[0] < 0 || np[1] < 0 || np[2] < 0 || np[3] < 0 || np[4] < 0 || np[5] < 0) return "Mikrofon und Verstärker brauchen je 3 Pins";
    if (memcmp(np, sc.pin, sizeof np)) { memcpy(sc.pin, np, sizeof np); restart = true; }
  }
  if (c["server"].is<const char*>()) { sc.server = c["server"].as<const char*>(); sc.server.trim(); ss.resolveAt = 0; }
  if (c["port"].is<int>()) { int p = c["port"]; if (p > 0 && p < 65536) sc.port = p; }
  if (c["mode"].is<const char*>()) { String m = c["mode"].as<const char*>(); if (m == "wake" || m == "button") sc.mode = m; }
  if (c["room"].is<const char*>()) sc.room = c["room"].as<const char*>();
  if (c["vol"].is<int>()) sc.vol = constrain(c["vol"].as<int>(), 0, 100);
  if (c["led"].is<int>()) sc.led = constrain(c["led"].as<int>(), 0, 100);
  if (c["mic_gain"].is<int>()) sc.gain = constrain(c["mic_gain"].as<int>(), 0, 42);
  if (c["muted"].is<bool>()) sc.muted = c["muted"];
  if (c["mic_ch"].is<int>()) { uint8_t m = c["mic_ch"].as<int>() ? 1 : 0; if (m != sc.micCh) { sc.micCh = m; restart = true; } }
  if (c["led_n"].is<int>()) { uint8_t n = constrain(c["led_n"].as<int>(), 0, 64); if (n != sc.ledN) { sc.ledN = n; restart = true; } }
  satSaveCfg();
  ss.helloAt = 0;                       // gleich neu melden
  return "";
}

void satFullStatus(JsonObject o) { satStatus(o["voice:0"].to<JsonObject>()); }
void satMqStatus() { JsonDocument a; satStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/voice:0", a, true); }

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "satellite.getstatus") { satStatus(o); return true; }
  if (m == "satellite.getconfig") { satConfig(o); return true; }
  if (m == "satellite.setconfig") {
    bool rs = false;
    e = satSetConfig(p["config"], rs);
    o["restart_required"] = rs;
    return true;
  }
  if (m == "satellite.beep") {
    String k = p["tone"] | "test";
    ss.beepReq = k == "wake" ? BP_WAKE : k == "ok" ? BP_OK : k == "err" ? BP_ERR : BP_TEST;
    return true;
  }
  if (m == "satellite.listen") { ss.pressReq = true; return true; }
  return false;
}

// ======================= Start/Schleife =======================
void satBegin() {
  satLoadCfg();
  if (sc.pin[6] >= 0) { pinMode(sc.pin[6], OUTPUT); digitalWrite(sc.pin[6], LOW); }
  for (int k = 0; k < 2; k++) if (sc.pin[7 + k] >= 0) pinMode(sc.pin[7 + k], INPUT_PULLUP);
  if (sc.pin[9] >= 0 && sc.ledN) {
    satLed = new Adafruit_NeoPixel(sc.ledN, sc.pin[9], NEO_GRB + NEO_KHZ800);
    satLed->begin(); satLed->clear(); satLed->show();
  }
  ss.i2sOk = satI2sInit();
  Serial.printf("[sat] I2S %s\n", ss.i2sOk ? "ok" : ss.err.c_str());
  if (ss.i2sOk) xTaskCreatePinnedToCore(satTask, "sat", 8192, nullptr, 5, nullptr, 1);
}

void satLoop() {
  static uint32_t at = 0, ledAt = 0;
  uint32_t now = millis();
  if (now - at >= 5) { at = now; satButtons(); }
  if (now - ledAt >= 40) { ledAt = now; satLedShow(); }
  if (WiFi.status() == WL_CONNECTED && (!ss.resolveAt || now - ss.resolveAt > 60000)) { ss.resolveAt = now; satResolve(); }
  if (ss.saveReq) { ss.saveReq = false; satSaveCfg(); }
  static bool lastConn = false;
  bool c = satConnected();
  if (c != lastConn) { lastConn = c; mqDirty = wsDirty = true; }
}
