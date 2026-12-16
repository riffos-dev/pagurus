// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Gaesteanzeige 7" (Sunton ESP32-8048S070) – Anbindung an den Pagurus-Kern (main.cpp):
// Einstellungen, Bildschirm-Logik (Helligkeit, Nacht, Bewegungsmelder), Status, RPC und MQTT.
// Anzeige und Datenabruf stecken in src/gast/ (LVGL-Task auf Kern 1, Abruf-Task auf Kern 0).
//   light:0   Beleuchtung des Displays: output, brightness (Cloud kann an/aus/dimmen)
//   gast:0    Status der Anzeige: Bildschirm, Bewegung, Quellen (WLAN, Wetter/Pegel, Gaestemappe)
//   Ereignis  motion:0 motion / no_motion (Bewegungsmelder an GPIO, MQTT-Topic oder Gast.Motion)
// Bewegungsmelder: PIR-Ausgang an IO17 oder IO18 (Stecker P4/P5 mit 3,3 V und GND), aktiv HIGH.
#pragma once
#include "gast/gast.h"
#include <esp_wifi.h>
#include <esp_heap_caps.h>

#define AC_METHODS "Gast.GetStatus", "Gast.GetConfig", "Gast.SetConfig", "Gast.Refresh", "Gast.Wake", "Gast.Motion", \
                   "Light.GetStatus", "Light.Set", "Light.Toggle",

GastCfg gc;
GastSys gs;

struct {
  int cur = 0, target = 0;
  uint32_t fadeAt = 0;
  bool manualOff = false;
  uint32_t lastMotion = 0;             // millis() der letzten Bewegung (Start zaehlt als Bewegung)
  bool pir = false, pirRaw = false; uint32_t pirChg = 0;
  bool mqMotion = false; uint32_t mqMotionAt = 0;
  bool motion = false;                 // gemeldeter Zustand
  bool begun = false;
  uint32_t blFrom = 0;                 // Licht erst an, wenn WLAN gestartet und das erste Bild steht
  int pirPinActive = -1;
} gst;

// ======================= Einstellungen =======================
void gastLoadCfg() {
  Preferences p; p.begin("gast", true);
  GastCfg d;
  gc.title = p.getString("title", d.title);
  gc.eyebrow = p.getString("eyebrow", d.eyebrow);
  gc.footer = p.getString("footer", d.footer);
  gc.wlanUrl = p.getString("wlanUrl", "");
  gc.ssid = p.getString("ssid", d.ssid);
  gc.pass = p.getString("pass", "");
  gc.heuteUrl = p.getString("heute", d.heuteUrl);
  gc.mappeUrl = p.getString("mappe", d.mappeUrl);
  gc.pageSec = p.getInt("pageS", d.pageSec);
  gc.showSec = p.getInt("showS", d.showSec); gc.slideSec = p.getInt("slideS", d.slideSec);
  gc.mode = p.getString("mode", d.mode);
  gc.bright = p.getInt("bright", d.bright);
  gc.dim = p.getInt("dim", d.dim);
  gc.nightBright = p.getInt("nBright", d.nightBright);
  gc.nightFrom = p.getString("nFrom", d.nightFrom);
  gc.nightTo = p.getString("nTo", d.nightTo);
  gc.onSec = p.getInt("onS", d.onSec);
  gc.dimSec = p.getInt("dimS", d.dimSec);
  gc.pirPin = p.getInt("pirPin", d.pirPin);
  gc.pirInv = p.getBool("pirInv", d.pirInv);
  gc.motionTopic = p.getString("mTopic", "");
  gc.rot180 = p.getBool("rot180", false);
  gc.tSwap = p.getBool("tSwap", false);
  gc.tMirX = p.getBool("tMirX", false);
  gc.tMirY = p.getBool("tMirY", false);
  gc.pclkMhz = p.getInt("pclk", d.pclkMhz);
  p.end();
}

void gastSaveCfg() {
  Preferences p; p.begin("gast", false);
  p.putString("title", gc.title); p.putString("eyebrow", gc.eyebrow); p.putString("footer", gc.footer);
  p.putString("wlanUrl", gc.wlanUrl); p.putString("ssid", gc.ssid); p.putString("pass", gc.pass);
  p.putString("heute", gc.heuteUrl); p.putString("mappe", gc.mappeUrl); p.putInt("pageS", gc.pageSec); p.putInt("showS", gc.showSec); p.putInt("slideS", gc.slideSec);
  p.putString("mode", gc.mode); p.putInt("bright", gc.bright); p.putInt("dim", gc.dim); p.putInt("nBright", gc.nightBright);
  p.putString("nFrom", gc.nightFrom); p.putString("nTo", gc.nightTo); p.putInt("onS", gc.onSec); p.putInt("dimS", gc.dimSec);
  p.putInt("pirPin", gc.pirPin); p.putBool("pirInv", gc.pirInv); p.putString("mTopic", gc.motionTopic);
  p.putBool("rot180", gc.rot180); p.putBool("tSwap", gc.tSwap); p.putBool("tMirX", gc.tMirX); p.putBool("tMirY", gc.tMirY);
  p.putInt("pclk", gc.pclkMhz);
  p.end();
}

// ======================= Bildschirm =======================
int hhmmMin(const String& s) { int h, m; if (sscanf(s.c_str(), "%d:%d", &h, &m) != 2 || h < 0 || h > 23 || m < 0 || m > 59) return -1; return h * 60 + m; }

bool gastNight() {
  int a = hhmmMin(gc.nightFrom), b = hhmmMin(gc.nightTo);
  if (a < 0 || b < 0 || a == b || !gTimeValid()) return false;
  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  int m = lt.tm_hour * 60 + lt.tm_min;
  return a < b ? (m >= a && m < b) : (m >= a || m < b);
}

bool touchActive() { return gs.lastTouch && millis() - gs.lastTouch < (uint32_t)gc.onSec * 1000; }

int gastTarget() {
  if (gs.updating) return max(gc.bright, 40);
  if (gst.manualOff) return 0;
  if (touchActive()) return gc.bright;
  bool night = gastNight();
  if (gc.mode != "motion") return night ? gc.nightBright : gc.bright;
  uint32_t idle = gst.motion ? 0 : millis() - gst.lastMotion;
  if (idle < (uint32_t)gc.onSec * 1000) return night ? gc.nightBright : gc.bright;
  if (gc.dimSec == 0 || idle < (uint32_t)(gc.onSec + gc.dimSec) * 1000) return night ? min(gc.dim, gc.nightBright) : gc.dim;
  return 0;
}

void mqPub(const String& topic, JsonDocument& d, bool retain);
String mqPre();
extern bool mqDirty;

void gastMotionEvent(bool on) {
  JsonDocument n;
  n["src"] = devId; n["dst"] = mqPre() + "/events"; n["method"] = "NotifyEvent";
  double ts = (double)time(nullptr);
  n["params"]["ts"] = ts;
  JsonObject e = n["params"]["events"].add<JsonObject>();
  e["component"] = "motion:0"; e["id"] = 0; e["event"] = on ? "motion" : "no_motion"; e["ts"] = ts;
  mqPub(mqPre() + "/events/rpc", n, false);
}

// Bewegung von aussen (MQTT-Topic, Gast.Motion): true = Bewegung, false = ruhig
void gastExtMotion(bool on) {
  gst.mqMotion = on; gst.mqMotionAt = millis();
  if (on) { gst.lastMotion = millis(); gst.manualOff = false; }
}

void pirSetup() {
  if (gst.pirPinActive == gc.pirPin) return;
  gst.pirPinActive = gc.pirPin;
  if (gc.pirPin >= 0) pinMode(gc.pirPin, gc.pirInv ? INPUT_PULLUP : INPUT_PULLDOWN);
  gst.pir = gst.pirRaw = false;
}

void gastMotionLoop() {
  pirSetup();
  if (gc.pirPin >= 0) {
    bool raw = (digitalRead(gc.pirPin) == HIGH) != gc.pirInv;
    if (raw != gst.pirRaw) { gst.pirRaw = raw; gst.pirChg = millis(); }
    if (gst.pir != gst.pirRaw && millis() - gst.pirChg > (gst.pirRaw ? 80u : 1500u)) gst.pir = gst.pirRaw;
  } else gst.pir = false;
  if (gst.mqMotion && millis() - gst.mqMotionAt > 3600000UL) gst.mqMotion = false;   // kein "ruhig" gekommen
  bool m = gst.pir || gst.mqMotion;
  if (m) gst.lastMotion = millis();
  if (m && !gst.motion) gst.manualOff = false;
  if (m != gst.motion) { gst.motion = m; gastMotionEvent(m); mqDirty = wsDirty = true; }
}

void gastScreenLoop() {
  if (!gst.blFrom) gst.blFrom = millis() + 1500;
  if ((int32_t)(millis() - gst.blFrom) < 0 && !gs.updating) return;
  if (gs.touchWake) { gs.touchWake = false; gst.manualOff = false; gs.lastTouch = millis(); }
  int t = gastTarget();
  if ((t > 0) != (gst.target > 0)) mqDirty = wsDirty = true;
  gst.target = t;
  if (gst.cur != t && millis() - gst.fadeAt >= 12) {
    gst.fadeAt = millis();
    int step = max(1, abs(t - gst.cur) / 12);
    gst.cur += t > gst.cur ? min(step, t - gst.cur) : -min(step, gst.cur - t);
    gastBacklight(gst.cur);
  }
  gs.level = gst.cur;
  gs.screenOff = gst.cur == 0 && t == 0;
}

// ======================= Status / Config =======================
uint32_t ageS(uint32_t at) { return at ? (millis() - at) / 1000 : 0; }

void gastLightStatus(JsonObject o) {
  o["id"] = 0; o["source"] = "gast"; o["output"] = gst.target > 0; o["brightness"] = gc.bright;
}

void gastStatus(JsonObject o) {
  o["id"] = 0;
  JsonObject s = o["screen"].to<JsonObject>();
  s["level"] = gst.cur; s["target"] = gst.target; s["off"] = gst.target == 0; s["manual_off"] = gst.manualOff;
  s["mode"] = gc.mode; s["night"] = gastNight();
  JsonObject m = o["motion"].to<JsonObject>();
  m["active"] = gst.motion; m["pir"] = gst.pir; m["mqtt"] = gst.mqMotion; m["pin"] = gc.pirPin;
  if (gst.lastMotion) m["age_s"] = ageS(gst.lastMotion);
  gastDataLock();
  GastData& d = gastData();
  JsonObject w = o["wlan"].to<JsonObject>();
  w["configured"] = gc.wlanUrl.length() > 0; w["ok"] = d.wlan.ok; w["cached"] = d.wlan.cached; w["aktiv"] = d.wlan.aktiv;
  w["ssid"] = d.wlan.ssid; if (d.wlan.gast.length()) w["gast"] = d.wlan.gast;
  if (d.wlan.abreise.length()) w["abreise"] = d.wlan.abreise;
  if (d.sWlan.at) w["age_s"] = ageS(d.sWlan.at);
  if (d.sWlan.err.length()) w["error"] = d.sWlan.err;
  JsonObject x = o["wetter"].to<JsonObject>();
  x["ok"] = d.wx.ok; if (d.wx.ok && !isnan(d.wx.temp)) x["temp"] = roundf(d.wx.temp * 10) / 10;
  if (d.wx.icon.length()) x["icon"] = d.wx.icon;
  if (d.sHeute.at) x["age_s"] = ageS(d.sHeute.at);
  if (d.sHeute.err.length()) x["error"] = d.sHeute.err;
  JsonObject t = o["pegel"].to<JsonObject>();
  t["ok"] = d.tide.ok;
  if (d.tide.ok) {
    t["cm"] = d.tide.cm; t["steigt"] = d.tide.steigt;
    if (d.tide.nextHW) t["hw"] = gDayWord(d.tide.nextHW) + " " + gHHMM(d.tide.nextHW);
    if (d.tide.nextNW) t["nw"] = gDayWord(d.tide.nextNW) + " " + gHHMM(d.tide.nextNW);
  }
  JsonObject k = o["mappe"].to<JsonObject>();
  k["from_net"] = d.cardsNet; k["cards"] = (int)d.cards.size();
  if (d.sMappe.at) k["age_s"] = ageS(d.sMappe.at);
  if (d.sMappe.err.length()) k["error"] = d.sMappe.err;
  gastDataUnlock();
  JsonObject sd = o["sd"].to<JsonObject>();
  sd["ok"] = (bool)gs.sdOk; if (gs.sdOk) sd["size_mb"] = (uint32_t)gs.sdMb; sd["fotos"] = (int)gs.fotos;
  o["touch"] = gastTouchInfo();
}

void gastConfig(JsonObject o) {
  o["id"] = 0;
  o["title"] = gc.title; o["eyebrow"] = gc.eyebrow; o["footer"] = gc.footer;
  o["wlan_url"] = gc.wlanUrl; o["ssid"] = gc.ssid; o["pass_set"] = gc.pass.length() > 0;
  o["heute_url"] = gc.heuteUrl; o["mappe_url"] = gc.mappeUrl; o["page_s"] = gc.pageSec; o["show_s"] = gc.showSec; o["slide_s"] = gc.slideSec;
  o["mode"] = gc.mode; o["bright"] = gc.bright; o["dim"] = gc.dim; o["night_bright"] = gc.nightBright;
  o["night_from"] = gc.nightFrom; o["night_to"] = gc.nightTo; o["on_s"] = gc.onSec; o["dim_s"] = gc.dimSec;
  o["pir_pin"] = gc.pirPin; o["pir_inv"] = gc.pirInv; o["motion_topic"] = gc.motionTopic;
  o["rot180"] = gc.rot180; o["touch_swap"] = gc.tSwap; o["touch_mx"] = gc.tMirX; o["touch_my"] = gc.tMirY;
  o["pclk_mhz"] = gc.pclkMhz;
}

extern uint32_t rebootAt, mqNext;
extern PubSubClient mq;

// Fehlertext oder "" ; restart = Neustart noetig (Bild drehen, Pixeltakt)
String gastSetConfig(JsonVariantConst c, bool& restart) {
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
  bool texts = false, urls = false, topic = false;
  texts |= str("title", gc.title, 80); texts |= str("eyebrow", gc.eyebrow, 100); texts |= str("footer", gc.footer, 120);
  urls |= str("wlan_url", gc.wlanUrl, 200); urls |= str("ssid", gc.ssid, 32);
  if (c["pass"].is<const char*>()) { String v = c["pass"].as<const char*>(); if (v != gc.pass) { gc.pass = v; urls = true; } }
  urls |= str("heute_url", gc.heuteUrl, 200); urls |= str("mappe_url", gc.mappeUrl, 200);
  texts |= num("page_s", gc.pageSec, 5, 600, err);
  num("show_s", gc.showSec, 0, 86400, err); num("slide_s", gc.slideSec, 3, 3600, err);
  if (c["mode"].is<const char*>()) { String m = c["mode"].as<const char*>(); if (m != "always" && m != "motion") err = "mode always|motion"; else gc.mode = m; }
  num("bright", gc.bright, 1, 100, err); num("dim", gc.dim, 0, 100, err); num("night_bright", gc.nightBright, 0, 100, err);
  if (c["night_from"].is<const char*>()) { String v = c["night_from"].as<const char*>(); if (hhmmMin(v) < 0) err = "night_from HH:MM"; else gc.nightFrom = v; }
  if (c["night_to"].is<const char*>()) { String v = c["night_to"].as<const char*>(); if (hhmmMin(v) < 0) err = "night_to HH:MM"; else gc.nightTo = v; }
  num("on_s", gc.onSec, 10, 86400, err); num("dim_s", gc.dimSec, 0, 86400, err);
  if (c["pir_pin"].is<int>()) { int v = c["pir_pin"]; if (v != -1 && v != 17 && v != 18) err = "pir_pin -1, 17 oder 18"; else gc.pirPin = v; }
  if (flag("pir_inv", gc.pirInv)) gst.pirPinActive = -2;
  topic |= str("motion_topic", gc.motionTopic, 128);
  restart |= flag("rot180", gc.rot180);
  flag("touch_swap", gc.tSwap); flag("touch_mx", gc.tMirX); flag("touch_my", gc.tMirY);
  restart |= num("pclk_mhz", gc.pclkMhz, 8, 20, err);
  if (err.length()) { gastLoadCfg(); restart = false; return err; }   // nichts halb uebernehmen
  gastSaveCfg();
  if (texts || urls) gs.cfgChanged = true;
  if (urls) {
    if (!gc.wlanUrl.length()) { Preferences p; p.begin("gastc", false); p.remove("wlan"); p.end(); }
    gs.refresh = true;
  }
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

// MQTT: Topic eines fremden Melders (true = Bewegung)
void gastMqConnected() { if (gc.motionTopic.length()) mq.subscribe(gc.motionTopic.c_str()); }
bool gastMqMessage(const char* topic, const uint8_t* payload, unsigned int len) {
  if (!gc.motionTopic.length() || gc.motionTopic != topic) return false;
  bool on; if (parseMotion((const char*)payload, len, on)) gastExtMotion(on);
  return true;
}

void gastWake() { gst.manualOff = false; gs.lastTouch = millis(); }

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "gast.getstatus") { gastStatus(o); return true; }
  if (m == "gast.getconfig") { gastConfig(o); return true; }
  if (m == "gast.setconfig") {
    bool restart = false;
    e = gastSetConfig(p["config"], restart);
    if (!e.length() && restart) rebootAt = millis() + 1500;
    o["restart_required"] = restart;
    return true;
  }
  if (m == "gast.refresh") { gs.refresh = true; gastSdScan(); return true; }
  if (m == "gast.wake") { gastWake(); return true; }
  if (m == "gast.motion") { gastExtMotion(p["on"].is<bool>() ? p["on"].as<bool>() : true); return true; }
  if (m == "light.getstatus") { gastLightStatus(o); return true; }
  if (m == "light.toggle") { if (gst.target > 0) gst.manualOff = true; else gastWake(); o["was_on"] = gst.target > 0; return true; }
  if (m == "light.set") {
    o["was_on"] = gst.target > 0;
    if (p["brightness"].is<int>()) {
      int b = p["brightness"];
      if (b > 0) { gc.bright = constrain(b, 1, 100); gastSaveCfg(); }
    }
    if (p["on"].is<bool>()) { if (p["on"].as<bool>()) gastWake(); else gst.manualOff = true; }
    else if (p["brightness"].is<int>()) gastWake();
    return true;
  }
  return false;
}

// Bildschirmfoto /screen.bmp (24 bit) – zum Pruefen aus der Ferne
void gastHandleShot() {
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
void gastBegin() {
  Serial.printf("\n[gast] RiffOS %s %s, Reset-Grund %d, Heap %u, PSRAM %u\n", FW_VERSION, DEV_VARIANT,
                (int)esp_reset_reason(), ESP.getFreeHeap(), ESP.getFreePsram());
  gastLoadCfg();
  strlcpy(gs.devId, devId.c_str(), sizeof gs.devId);
  strlcpy(gs.ver, FW_VERSION, sizeof gs.ver);
  gs.hasSsid = cfg.ssid.length() > 0;
  String ap = String(DEV_PREFIX) + "-" + mac.substring(6);      // wie startAP() in main.cpp (Gross-/Kleinschreibung!)
  strlcpy(gs.apSsid, ap.c_str(), sizeof gs.apSsid);
  gst.lastMotion = millis();
  gastSdBegin();
  gastDataBegin();
  if (!gastHwBegin()) Serial.println("[gast] Anzeige nicht gestartet");
  server.on("/screen.bmp", HTTP_GET, gastHandleShot);
  gst.begun = true;
  WiFi.onEvent([](arduino_event_id_t e, arduino_event_info_t i) {
    if (e == ARDUINO_EVENT_WIFI_STA_CONNECTED) {
      const uint8_t* b = i.wifi_sta_connected.bssid;
      Serial.printf("[gast] WLAN verbunden mit %02x:%02x:%02x:%02x:%02x:%02x Kanal %d, %d dBm\n", b[0], b[1], b[2], b[3], b[4], b[5],
                    i.wifi_sta_connected.channel, WiFi.RSSI());
    } else if (e == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
      const uint8_t* b = i.wifi_sta_disconnected.bssid;
      Serial.printf("[gast] WLAN getrennt von %02x:%02x:%02x:%02x:%02x:%02x Grund %d (SSID %s, Passwort %u Zeichen)\n", b[0], b[1], b[2], b[3], b[4], b[5],
                    i.wifi_sta_disconnected.reason, cfg.ssid.c_str(), cfg.pass.length());
    } else Serial.printf("[gast] WLAN-Ereignis %d\n", (int)e);
  });
  Serial.printf("[gast] bereit, Heap %u, PSRAM %u\n", ESP.getFreeHeap(), ESP.getFreePsram());
}

void gastLoop() {
  bool up = WiFi.status() == WL_CONNECTED && (uint32_t)WiFi.localIP() != 0;
  if (up && !gs.staUp) strlcpy(gs.ip, WiFi.localIP().toString().c_str(), sizeof gs.ip);
  gs.staUp = up;
  gs.apActive = apActive;
  gs.mqUp = mq.connected();
  gs.hasSsid = cfg.ssid.length() > 0;
  gastMotionLoop();
  gastScreenLoop();
  // Lebenszeichen auf der seriellen Schnittstelle (USB, 115200): WLAN, Speicher, Anzeige
  static uint32_t hbAt = 0, loops = 0;
  loops++;
  if (millis() - hbAt >= (millis() < 600000 ? 10000UL : 60000UL)) {   // erste 10 min alle 10 s, dann jede Minute
    hbAt = millis();
    uint32_t lvMs, lvN; gastLvStats(lvMs, lvN);
    wifi_mode_t wm = WIFI_MODE_NULL; esp_wifi_get_mode(&wm);
    Serial.printf("[gast] %lus WLAN mode %d sta %d %s ap %d %s clients %d | heap %u max %u psram %u | lvgl %lu max %lums | loop %lu | bl %d%%\n",
                  (unsigned long)(millis() / 1000), (int)wm, (int)WiFi.status(), gs.ip, (int)apActive,
                  apActive ? WiFi.softAPSSID().c_str() : "-", apActive ? WiFi.softAPgetStationNum() : 0,
                  heap_caps_get_free_size(MALLOC_CAP_INTERNAL), heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
                  ESP.getFreePsram(), (unsigned long)lvN, (unsigned long)lvMs, (unsigned long)loops, gst.cur);
    loops = 0;
  }
}

void gastUpdating() { gs.updating = true; gastScreenLoop(); delay(400); }
void gastUpdateFailed(const String& e) { Serial.printf("[gast] Update abgebrochen: %s\n", e.c_str()); gs.updating = false; }
