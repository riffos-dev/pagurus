// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Wetterstation – Verbindung zur Pagurus Cloud: GET /wd/<key>/wetter?h=<hash>&timeout=20 (Long-Polling, wetter.py)
// Antwort: {name, h, out: {n, t, rh, tt, rt, wx}, in: {…}, wx: {sym, txt, hpa, tend, max, min, rain} | null}
#include "wetter.h"
#include <HTTPClient.h>
#include <WiFi.h>
#include <ArduinoJson.h>

TuerCfg tc;
static TuerData td;
static SemaphoreHandle_t dMtx;
static volatile bool pollRestart = false;

bool gTimeValid() { return time(nullptr) > 1735689600; }   // nach 1.1.2025

void tuerDataLock() { xSemaphoreTakeRecursive(dMtx, portMAX_DELAY); }
void tuerDataUnlock() { xSemaphoreGiveRecursive(dMtx); }
TuerData& tuerData() { return td; }
void tuerNetRefresh() { pollRestart = true; }

String tuerDoorUrl() {
  String c = tc.cloud, k = tc.key; c.trim(); k.trim();
  while (c.endsWith("/")) c.remove(c.length() - 1);
  if (c.length() && !c.startsWith("http")) c = "http://" + c;
  return c + "/wd/" + (k.length() ? k : String("-"));
}

static String httpErr(int code, const String& body) {
  if (code < 0) return HTTPClient::errorToString(code);
  JsonDocument d;
  if (!deserializeJson(d, body) && d["detail"].is<const char*>() && d["detail"].as<String>() != "Not Found") return d["detail"].as<String>();
  if (code == 404) return "Cloud kennt die Wetterstation nicht – Cloud ab 1.146.0 nötig";
  return "HTTP " + String(code);
}

static int trend(JsonVariantConst v) { return v.is<int>() ? constrain(v.as<int>(), -1, 1) : W_NONE; }
static WSide side(JsonObjectConst o) {
  WSide s;
  s.n = o["n"] | "";
  s.t = o["t"].is<float>() ? o["t"].as<float>() : NAN;
  s.rh = o["rh"].is<int>() ? constrain(o["rh"].as<int>(), 0, 100) : -1;
  s.tt = trend(o["tt"]); s.rt = trend(o["rt"]); s.wx = o["wx"] | false;
  return s;
}

static void applyState(JsonDocument& d) {
  tuerDataLock();
  td.ok = true; td.err = ""; td.okAt = millis(); td.panel = d["name"] | "";
  td.out = side(d["out"]); td.in = side(d["in"]);
  JsonObjectConst w = d["wx"];
  WWeather x;
  x.ok = !w.isNull();
  x.sym = w["sym"] | ""; x.txt = w["txt"] | ""; x.hpa = w["hpa"] | 0; x.tend = trend(w["tend"]);
  x.rain = w["rain"].is<int>() ? w["rain"].as<int>() : -1;
  x.max = w["max"].is<float>() ? w["max"].as<float>() : NAN; x.min = w["min"].is<float>() ? w["min"].as<float>() : NAN;
  td.wx = x;
  td.ver++;
  tuerDataUnlock();
}

static void pollTask(void*) {
  String h, lastUrl; uint32_t backoff = 2000;
  for (;;) {
    if (!gs.staUp) { vTaskDelay(pdMS_TO_TICKS(500)); continue; }
    String u = tuerDoorUrl();
    if (u != lastUrl || pollRestart) { h = ""; lastUrl = u; pollRestart = false; }
    WiFiClient cl; HTTPClient http;
    http.setConnectTimeout(4000); http.setTimeout(30000); http.useHTTP10(true);
    bool ok = false; String err;
    if (!http.begin(cl, u + "/wetter?h=" + h + "&timeout=" + (h.length() ? "20" : "0"))) err = "Cloud-Adresse ungültig";
    else {
      int code = http.GET();
      if (code == 200) {
        JsonDocument d;
        DeserializationError e = deserializeJson(d, http.getStream());
        if (e) err = String("Antwort der Cloud unlesbar (") + e.c_str() + ")";
        else { applyState(d); h = d["h"] | ""; ok = true; }
      } else err = httpErr(code, code > 0 ? http.getString() : String());
      http.end();
    }
    if (ok) { backoff = 2000; vTaskDelay(pdMS_TO_TICKS(200)); continue; }
    Serial.printf("[wetter] Cloud: %s\n", err.c_str());
    tuerDataLock(); td.ok = false; td.err = err; td.ver++; tuerDataUnlock();
    h = "";
    for (uint32_t t = 0; t < backoff && !pollRestart; t += 200) vTaskDelay(pdMS_TO_TICKS(200));
    backoff = min<uint32_t>(backoff * 2, 30000);
  }
}

void tuerNetBegin() {
  dMtx = xSemaphoreCreateRecursiveMutex();
  xTaskCreatePinnedToCore(pollTask, "wetter-poll", 8192, nullptr, 1, nullptr, 0);
}
