// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Tuerspion 7" (Sunton ESP32-8048S070) – Anbindung an den Pagurus-Kern (main.cpp):
// Einstellungen, Bildschirm-Logik (Helligkeit, Nacht, Bewegungsmelder, Klingeln), Status, RPC und MQTT.
// Anzeige und Cloud-Verbindung stecken in src/tuer/, Panel/Touch/LVGL aus src/gast/gast_hw.cpp.
//   light:0   Beleuchtung des Displays: output, brightness (Cloud kann an/aus/dimmen)
//   tuer:0    Status: Bildschirm, Cloud/Tafel, Schloss, Kamerabild, letztes Klingeln
//   Ereignis  motion:0 motion / no_motion (Bewegungsmelder an IO17/IO18, MQTT-Topic oder Tuer.Motion)
// Daten kommen von der Pagurus Cloud ueber eine Wandtafel (Kamera(s) + Nuki), siehe src/tuer/tuer_net.cpp.
#pragma once
#include "tuer/tuer.h"
#include <esp_wifi.h>
#include <esp_heap_caps.h>

#define AC_METHODS "Tuer.GetStatus", "Tuer.GetConfig", "Tuer.SetConfig", "Tuer.Show", "Tuer.Wake", "Tuer.Motion", \
                   "Tuer.Refresh", "Light.GetStatus", "Light.Set", "Light.Toggle",

GastCfg gc;           // Hardware-Einstellungen fuer gast_hw.cpp (Bild drehen, Touch, Pixeltakt)
GastSys gs;           // Touch-/Bildschirm-/WLAN-Zustand fuer gast_hw.cpp und die Oberflaeche
volatile bool tuerKeepOn = false;   // Kameraansicht oder PIN offen: Bildschirm hell lassen

struct {
  int cur = 0, target = 0;
  uint32_t fadeAt = 0;
  bool manualOff = false;
  uint32_t lastMotion = 0;
  bool pir = false, pirRaw = false; uint32_t pirChg = 0;
  bool mqMotion = false; uint32_t mqMotionAt = 0;
  bool motion = false;
  uint32_t blFrom = 0;
  int pirPinActive = -1;
  uint32_t ringSeen = 0;
} tst;

// ======================= Einstellungen =======================
void tuerLoadCfg() {
  Preferences p; p.begin("tuer", true);
  TuerCfg d;
  tc.cloud = p.getString("cloud", d.cloud);
  tc.key = p.getString("key", d.key);
  tc.ringSec = p.getInt("ringS", d.ringSec);
  tc.viewSec = p.getInt("viewS", d.viewSec);
  tc.frameMs = p.getInt("frameMs", d.frameMs);
  tc.mode = p.getString("mode", d.mode);
  tc.bright = p.getInt("bright", d.bright);
  tc.dim = p.getInt("dim", d.dim);
  tc.nightBright = p.getInt("nBright", d.nightBright);
  tc.nightFrom = p.getString("nFrom", d.nightFrom);
  tc.nightTo = p.getString("nTo", d.nightTo);
  tc.onSec = p.getInt("onS", d.onSec);
  tc.dimSec = p.getInt("dimS", d.dimSec);
  tc.pirPin = p.getInt("pirPin", d.pirPin);
  tc.pirInv = p.getBool("pirInv", d.pirInv);
  tc.motionTopic = p.getString("mTopic", "");
  gc.rot180 = p.getBool("rot180", false);
  gc.tSwap = p.getBool("tSwap", false);
  gc.tMirX = p.getBool("tMirX", false);
  gc.tMirY = p.getBool("tMirY", false);
  gc.pclkMhz = p.getInt("pclk", 14);
  p.end();
}

void tuerSaveCfg() {
  Preferences p; p.begin("tuer", false);
  p.putString("cloud", tc.cloud); p.putString("key", tc.key);
  p.putInt("ringS", tc.ringSec); p.putInt("viewS", tc.viewSec); p.putInt("frameMs", tc.frameMs);
  p.putString("mode", tc.mode); p.putInt("bright", tc.bright); p.putInt("dim", tc.dim); p.putInt("nBright", tc.nightBright);
  p.putString("nFrom", tc.nightFrom); p.putString("nTo", tc.nightTo); p.putInt("onS", tc.onSec); p.putInt("dimS", tc.dimSec);
  p.putInt("pirPin", tc.pirPin); p.putBool("pirInv", tc.pirInv); p.putString("mTopic", tc.motionTopic);
  p.putBool("rot180", gc.rot180); p.putBool("tSwap", gc.tSwap); p.putBool("tMirX", gc.tMirX); p.putBool("tMirY", gc.tMirY);
  p.putInt("pclk", gc.pclkMhz);
  p.end();
}

// ======================= Bildschirm =======================
int hhmmMin(const String& s) { int h, m; if (sscanf(s.c_str(), "%d:%d", &h, &m) != 2 || h < 0 || h > 23 || m < 0 || m > 59) return -1; return h * 60 + m; }

bool tuerNight() {
  int a = hhmmMin(tc.nightFrom), b = hhmmMin(tc.nightTo);
  if (a < 0 || b < 0 || a == b || !gTimeValid()) return false;
  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  int m = lt.tm_hour * 60 + lt.tm_min;
  return a < b ? (m >= a && m < b) : (m >= a || m < b);
}

void tuerWakeUi() { tst.manualOff = false; gs.lastTouch = millis(); }

bool touchActive() { return gs.lastTouch && millis() - gs.lastTouch < (uint32_t)tc.onSec * 1000; }

int tuerTarget() {
  if (gs.updating) return max(tc.bright, 40);
  if (tuerKeepOn) return tc.bright;                    // Klingeln, Kamera, PIN: immer voll hell
  if (tst.manualOff) return 0;
  if (touchActive()) return tc.bright;
  bool night = tuerNight();
  if (tc.mode != "motion") return night ? tc.nightBright : tc.bright;
  uint32_t idle = tst.motion ? 0 : millis() - tst.lastMotion;
  if (idle < (uint32_t)tc.onSec * 1000) return night ? max(tc.nightBright, tc.dim) : tc.bright;
  if (tc.dimSec == 0 || idle < (uint32_t)(tc.onSec + tc.dimSec) * 1000) return night ? min(tc.dim, tc.nightBright) : tc.dim;
  return 0;
}

void mqPub(const String& topic, JsonDocument& d, bool retain);
String mqPre();
extern bool mqDirty;

void tuerMotionEvent(bool on) {
  JsonDocument n;
  n["src"] = devId; n["dst"] = mqPre() + "/events"; n["method"] = "NotifyEvent";
  double ts = (double)time(nullptr);
  n["params"]["ts"] = ts;
  JsonObject e = n["params"]["events"].add<JsonObject>();
  e["component"] = "motion:0"; e["id"] = 0; e["event"] = on ? "motion" : "no_motion"; e["ts"] = ts;
  mqPub(mqPre() + "/events/rpc", n, false);
}

void tuerExtMotion(bool on) {
  tst.mqMotion = on; tst.mqMotionAt = millis();
  if (on) { tst.lastMotion = millis(); tst.manualOff = false; }
}

void tuerMotionLoop() {
  if (tst.pirPinActive != tc.pirPin) {
    tst.pirPinActive = tc.pirPin;
    if (tc.pirPin >= 0) pinMode(tc.pirPin, tc.pirInv ? INPUT_PULLUP : INPUT_PULLDOWN);
    tst.pir = tst.pirRaw = false;
  }
  if (tc.pirPin >= 0) {
    bool raw = (digitalRead(tc.pirPin) == HIGH) != tc.pirInv;
    if (raw != tst.pirRaw) { tst.pirRaw = raw; tst.pirChg = millis(); }
    if (tst.pir != tst.pirRaw && millis() - tst.pirChg > (tst.pirRaw ? 80u : 1500u)) tst.pir = tst.pirRaw;
  } else tst.pir = false;
  if (tst.mqMotion && millis() - tst.mqMotionAt > 3600000UL) tst.mqMotion = false;
  bool m = tst.pir || tst.mqMotion;
  if (m) tst.lastMotion = millis();
  if (m && !tst.motion) tst.manualOff = false;
  if (m != tst.motion) { tst.motion = m; tuerMotionEvent(m); mqDirty = wsDirty = true; }
}

void tuerScreenLoop() {
  if (!tst.blFrom) tst.blFrom = millis() + 1500;
  if ((int32_t)(millis() - tst.blFrom) < 0 && !gs.updating) return;
  if (gs.touchWake) { gs.touchWake = false; tst.manualOff = false; gs.lastTouch = millis(); }
  int t = tuerTarget();
  if ((t > 0) != (tst.target > 0)) mqDirty = wsDirty = true;
  tst.target = t;
  if (tst.cur != t && millis() - tst.fadeAt >= 12) {
    tst.fadeAt = millis();
    int step = max(1, abs(t - tst.cur) / 12);
    tst.cur += t > tst.cur ? min(step, t - tst.cur) : -min(step, tst.cur - t);
    gastBacklight(tst.cur);
  }
  gs.level = tst.cur;
  gs.screenOff = tst.cur == 0 && t == 0;
}

// ======================= Status / Config =======================
uint32_t ageS(uint32_t at) { return at ? (millis() - at) / 1000 : 0; }

void tuerLightStatus(JsonObject o) {
  o["id"] = 0; o["source"] = "tuer"; o["output"] = tst.target > 0; o["brightness"] = tc.bright;
}

void tuerStatus(JsonObject o) {
  o["id"] = 0;
  JsonObject s = o["screen"].to<JsonObject>();
  s["level"] = tst.cur; s["target"] = tst.target; s["off"] = tst.target == 0; s["manual_off"] = tst.manualOff;
  s["mode"] = tc.mode; s["night"] = tuerNight(); s["view"] = tuerUiViewOpen();
  JsonObject m = o["motion"].to<JsonObject>();
  m["active"] = tst.motion; m["pir"] = tst.pir; m["mqtt"] = tst.mqMotion; m["pin"] = tc.pirPin;
  if (tst.lastMotion) m["age_s"] = ageS(tst.lastMotion);
  tuerDataLock();
  TuerData& d = tuerData();
  JsonObject c = o["cloud"].to<JsonObject>();
  c["ok"] = d.ok; c["url"] = tuerDoorUrl();
  if (d.err.length()) c["error"] = d.err;
  if (d.okAt) c["age_s"] = ageS(d.okAt);
  c["panel"] = d.panel; c["control"] = d.control; c["pin"] = d.pin; c["cams"] = (int)d.cams.size();
  JsonObject l = o["lock"].to<JsonObject>();
  l["ok"] = d.lock.ok;
  if (d.lock.ok) {
    l["name"] = d.lock.name; l["state"] = d.lock.state; l["txt"] = d.lock.txt; l["door"] = d.lock.doorTxt;
    if (d.lock.bat >= 0) l["battery"] = d.lock.bat;
    l["sleep"] = d.lock.sleep; if (d.lock.pending.length()) l["pending"] = d.lock.pending;
  }
  JsonObject v = o["camera"].to<JsonObject>();
  v["id"] = d.camId; v["frames"] = d.camFrames; v["fps"] = roundf(d.fps * 10) / 10;
  if (d.camFrames) { v["w"] = d.camW; v["h"] = d.camH; v["get_ms"] = d.getMs; v["dec_ms"] = d.decMs; }
  if (d.camErr.length()) v["error"] = d.camErr;
  if (d.ringAt) { o["ring"]["name"] = d.ringName; o["ring"]["age_s"] = ageS(d.ringAt); }
  if (d.actNo) { o["action"]["state"] = d.actState; if (d.actMsg.length()) o["action"]["msg"] = d.actMsg; }
  tuerDataUnlock();
  o["touch"] = gastTouchInfo();
}

void tuerConfig(JsonObject o) {
  o["id"] = 0;
  o["cloud"] = tc.cloud; o["key"] = tc.key; o["ring_s"] = tc.ringSec; o["view_s"] = tc.viewSec; o["frame_ms"] = tc.frameMs;
  o["mode"] = tc.mode; o["bright"] = tc.bright; o["dim"] = tc.dim; o["night_bright"] = tc.nightBright;
  o["night_from"] = tc.nightFrom; o["night_to"] = tc.nightTo; o["on_s"] = tc.onSec; o["dim_s"] = tc.dimSec;
  o["pir_pin"] = tc.pirPin; o["pir_inv"] = tc.pirInv; o["motion_topic"] = tc.motionTopic;
  o["rot180"] = gc.rot180; o["touch_swap"] = gc.tSwap; o["touch_mx"] = gc.tMirX; o["touch_my"] = gc.tMirY;
  o["pclk_mhz"] = gc.pclkMhz;
}

extern uint32_t rebootAt, mqNext;
extern PubSubClient mq;

String tuerSetConfig(JsonVariantConst c, bool& restart) {
  restart = false;
  auto str = [&](const char* k, String& dst, size_t maxLen) -> bool {
    if (!c[k].is<const char*>()) return false;
    String v = c[k].as<const char*>(); v.trim();
    if (v.length() > maxLen) v = v.substring(0, maxLen);
    if (v == dst) return false;
    dst = v; return true;
  };
  auto num = [&](const char* k, int& dst, int lo, int hi, String& err) -> bool {
    if (!c[k].is<int>()) return false;
    int v = c[k]; if (v < lo || v > hi) { err = String(k) + " " + lo + "–" + hi; return false; }
    if (v == dst) return false;
    dst = v; return true;
  };
  auto flag = [&](const char* k, bool& dst) -> bool { if (!c[k].is<bool>() || c[k].as<bool>() == dst) return false; dst = c[k]; return true; };
  String err;
  bool net = false, topic = false;
  net |= str("cloud", tc.cloud, 120); net |= str("key", tc.key, 64);
  if (!tc.key.length()) tc.key = "-";
  num("ring_s", tc.ringSec, 10, 600, err); num("view_s", tc.viewSec, 10, 600, err); num("frame_ms", tc.frameMs, 100, 5000, err);
  if (c["mode"].is<const char*>()) { String m = c["mode"].as<const char*>(); if (m != "always" && m != "motion") err = "mode always|motion"; else tc.mode = m; }
  num("bright", tc.bright, 1, 100, err); num("dim", tc.dim, 0, 100, err); num("night_bright", tc.nightBright, 0, 100, err);
  if (c["night_from"].is<const char*>()) { String v = c["night_from"].as<const char*>(); if (hhmmMin(v) < 0) err = "night_from HH:MM"; else tc.nightFrom = v; }
  if (c["night_to"].is<const char*>()) { String v = c["night_to"].as<const char*>(); if (hhmmMin(v) < 0) err = "night_to HH:MM"; else tc.nightTo = v; }
  num("on_s", tc.onSec, 10, 86400, err); num("dim_s", tc.dimSec, 0, 86400, err);
  if (c["pir_pin"].is<int>()) { int v = c["pir_pin"]; if (v != -1 && v != 17 && v != 18) err = "pir_pin -1, 17 oder 18"; else tc.pirPin = v; }
  if (flag("pir_inv", tc.pirInv)) tst.pirPinActive = -2;
  topic |= str("motion_topic", tc.motionTopic, 128);
  restart |= flag("rot180", gc.rot180);
  flag("touch_swap", gc.tSwap); flag("touch_mx", gc.tMirX); flag("touch_my", gc.tMirY);
  restart |= num("pclk_mhz", gc.pclkMhz, 8, 20, err);
  if (err.length()) { tuerLoadCfg(); restart = false; return err; }
  tuerSaveCfg();
  if (net) tuerNetRefresh();
  if (topic) { mq.disconnect(); mqNext = 0; }
  mqDirty = wsDirty = true;
  return "";
}

bool parseMotion(const char* s, size_t n, bool& on) {
  String v; v.reserve(n); for (size_t i = 0; i < n; i++) v += s[i];
  v.trim(); String l = v; l.toLowerCase();
  if (l == "true" || l == "1" || l == "on" || l == "motion" || l == "detected" || l == "active" || l == "yes") { on = true; return true; }
  if (l == "false" || l == "0" || l == "off" || l == "no_motion" || l == "clear" || l == "inactive" || l == "no") { on = false; return true; }
  JsonDocument d;
  if (deserializeJson(d, v)) return false;
  for (const char* k : {"motion", "value", "presence", "occupancy", "state", "output", "active"}) {
    JsonVariantConst x = d[k];
    if (x.is<bool>()) { on = x; return true; }
    if (x.is<int>()) { on = x.as<int>() != 0; return true; }
    if (x.is<const char*>()) return parseMotion(x.as<const char*>(), strlen(x.as<const char*>()), on);
  }
  return false;
}

void tuerMqConnected() { if (tc.motionTopic.length()) mq.subscribe(tc.motionTopic.c_str()); }
bool tuerMqMessage(const char* topic, const uint8_t* payload, unsigned int len) {
  if (!tc.motionTopic.length() || tc.motionTopic != topic) return false;
  bool on; if (parseMotion((const char*)payload, len, on)) tuerExtMotion(on);
  return true;
}

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "tuer.getstatus") { tuerStatus(o); return true; }
  if (m == "tuer.getconfig") { tuerConfig(o); return true; }
  if (m == "tuer.setconfig") {
    bool restart = false;
    e = tuerSetConfig(p["config"], restart);
    if (!e.length() && restart) rebootAt = millis() + 1500;
    o["restart_required"] = restart;
    return true;
  }
  if (m == "tuer.show") { tuerUiShowCam(p["cam"] | "", p["s"] | 0); tuerWakeUi(); return true; }
  if (m == "tuer.refresh") { tuerNetRefresh(); return true; }
  if (m == "tuer.wake") { tuerWakeUi(); return true; }
  if (m == "tuer.motion") { tuerExtMotion(p["on"].is<bool>() ? p["on"].as<bool>() : true); return true; }
  if (m == "light.getstatus") { tuerLightStatus(o); return true; }
  if (m == "light.toggle") { if (tst.target > 0) tst.manualOff = true; else tuerWakeUi(); o["was_on"] = tst.target > 0; return true; }
  if (m == "light.set") {
    o["was_on"] = tst.target > 0;
    if (p["brightness"].is<int>()) {
      int b = p["brightness"];
      if (b > 0) { tc.bright = constrain(b, 1, 100); tuerSaveCfg(); }
    }
    if (p["on"].is<bool>()) { if (p["on"].as<bool>()) tuerWakeUi(); else tst.manualOff = true; }
    else if (p["brightness"].is<int>()) tuerWakeUi();
    return true;
  }
  return false;
}

// Bildschirmfoto /screen.bmp (24 bit) – zum Pruefen aus der Ferne
void tuerHandleShot() {
  uint16_t* fb = gastScreenCopy();
  if (!fb) { server.send(503, "text/plain", "kein Bild"); return; }
  const uint32_t row = G_W * 3, size = 54 + row * G_H;
  uint8_t h[54] = {'B', 'M'};
  auto le32 = [&](int o, uint32_t v) { h[o] = v; h[o + 1] = v >> 8; h[o + 2] = v >> 16; h[o + 3] = v >> 24; };
  le32(2, size); le32(10, 54); le32(14, 40); le32(18, G_W); le32(22, (uint32_t)(-G_H)); h[26] = 1; h[28] = 24; le32(34, row * G_H);
  server.setContentLength(size);
  server.send(200, "image/bmp", "");
  server.sendContent((const char*)h, 54);
  uint8_t* line = (uint8_t*)malloc(row);
  for (int y = 0; y < G_H && line; y++) {
    for (int x = 0; x < G_W; x++) {
      uint16_t c = fb[y * G_W + x];
      uint8_t r = (c >> 11) & 0x1F, g = (c >> 5) & 0x3F, b = c & 0x1F;
      line[x * 3] = (b << 3) | (b >> 2); line[x * 3 + 1] = (g << 2) | (g >> 4); line[x * 3 + 2] = (r << 3) | (r >> 2);
    }
    server.sendContent((const char*)line, row);
  }
  free(line); free(fb);
}

// ======================= Start / Schleife =======================
void tuerBegin() {
  Serial.printf("\n[tuer] RiffOS %s %s, Reset-Grund %d, Heap %u, PSRAM %u\n", FW_VERSION, DEV_VARIANT,
                (int)esp_reset_reason(), ESP.getFreeHeap(), ESP.getFreePsram());
  tuerLoadCfg();
  strlcpy(gs.devId, devId.c_str(), sizeof gs.devId);
  strlcpy(gs.ver, FW_VERSION, sizeof gs.ver);
  gs.hasSsid = cfg.ssid.length() > 0;
  String ap = String(DEV_PREFIX) + "-" + mac.substring(6);      // wie startAP() in main.cpp
  strlcpy(gs.apSsid, ap.c_str(), sizeof gs.apSsid);
  tst.lastMotion = millis();
  tuerNetBegin();
  if (!gastHwBegin()) Serial.println("[tuer] Anzeige nicht gestartet");
  server.on("/screen.bmp", HTTP_GET, tuerHandleShot);
  WiFi.onEvent([](arduino_event_id_t e, arduino_event_info_t i) {
    if (e == ARDUINO_EVENT_WIFI_STA_CONNECTED) {
      const uint8_t* b = i.wifi_sta_connected.bssid;
      Serial.printf("[tuer] WLAN verbunden mit %02x:%02x:%02x:%02x:%02x:%02x Kanal %d\n", b[0], b[1], b[2], b[3], b[4], b[5],
                    i.wifi_sta_connected.channel);
    } else if (e == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
      Serial.printf("[tuer] WLAN getrennt, Grund %d\n", i.wifi_sta_disconnected.reason);
    }
  });
  Serial.printf("[tuer] bereit, Heap %u, PSRAM %u\n", ESP.getFreeHeap(), ESP.getFreePsram());
}

void tuerLoop() {
  bool up = WiFi.status() == WL_CONNECTED && (uint32_t)WiFi.localIP() != 0;
  if (up && !gs.staUp) strlcpy(gs.ip, WiFi.localIP().toString().c_str(), sizeof gs.ip);
  gs.staUp = up;
  gs.apActive = apActive;
  gs.mqUp = mq.connected();
  gs.hasSsid = cfg.ssid.length() > 0;
  tuerMotionLoop();
  tuerScreenLoop();
  static uint32_t verSeen = 0;            // Schloss/Klingeln geaendert -> Status an die Cloud
  uint32_t v; tuerDataLock(); v = tuerData().ver; tuerDataUnlock();
  if (v != verSeen) { verSeen = v; mqDirty = wsDirty = true; }
  static uint32_t hbAt = 0;
  if (millis() - hbAt >= (millis() < 600000 ? 10000UL : 60000UL)) {
    hbAt = millis();
    uint32_t lvMs, lvN; gastLvStats(lvMs, lvN);
    TuerData& d = tuerData();
    tuerDataLock();
    Serial.printf("[tuer] %lus WLAN %d %s | Cloud %s %s | Bilder %lu %.1f/s | heap %u psram %u | lvgl %lu max %lums | bl %d%%\n",
                  (unsigned long)(millis() / 1000), (int)WiFi.status(), gs.ip, d.ok ? "ok" : "-", d.err.c_str(),
                  (unsigned long)d.camFrames, d.fps, heap_caps_get_free_size(MALLOC_CAP_INTERNAL), ESP.getFreePsram(),
                  (unsigned long)lvN, (unsigned long)lvMs, tst.cur);
    tuerDataUnlock();
  }
}

void tuerUpdating() { gs.updating = true; tuerScreenLoop(); delay(400); }
void tuerUpdateFailed(const String& e) { Serial.printf("[tuer] Update abgebrochen: %s\n", e.c_str()); gs.updating = false; }
