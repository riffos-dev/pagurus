// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Tuerspion – Verbindung zur Pagurus Cloud (Wandtafel-Schnittstelle, ohne Anmeldung, Schluessel in der Adresse):
//   GET  /wd/<key>/door?after=<seq>&h=<hash>&timeout=20   Long-Polling: Schloss, Kameras, Gesichter, Klingeln
//   GET  /wd/<key>/snap/<kamera>.jpg?w=640&h=360          Kamerabild (Baseline-JPEG, von der Cloud verkleinert)
//   POST /wd/<key>/act {id, a:"lock", v, pin}             Oeffnen/Auf-/Abschliessen (PIN prueft die Cloud)
// Zwei Tasks auf Kern 0: "tuer-door" (Long-Polling) und "tuer-cam" (Bilder holen + dekodieren, Schlossbefehle).
#include "tuer.h"
#include <HTTPClient.h>
#include <WiFi.h>
#include <ArduinoJson.h>
#include <esp_heap_caps.h>
#include "tjpgd.h"

TuerCfg tc;
static TuerData td;
static SemaphoreHandle_t dMtx;
static volatile bool pollRestart = false;

void tuerDataLock() { xSemaphoreTakeRecursive(dMtx, portMAX_DELAY); }
void tuerDataUnlock() { xSemaphoreGiveRecursive(dMtx); }
TuerData& tuerData() { return td; }
void tuerNetRefresh() { pollRestart = true; }

static String base() {
  String c = tc.cloud; c.trim();
  while (c.endsWith("/")) c.remove(c.length() - 1);
  if (c.length() && !c.startsWith("http")) c = "http://" + c;
  return c;
}
static String keyPart() { String k = tc.key; k.trim(); return k.length() ? k : String("-"); }
String tuerDoorUrl() { return base() + "/wd/" + keyPart(); }

static String httpErr(int code, const String& body) {
  if (code < 0) return HTTPClient::errorToString(code);
  JsonDocument d;
  if (!deserializeJson(d, body) && d["detail"].is<const char*>()) return d["detail"].as<String>();
  if (code == 404) return "Tafel unbekannt – in der Cloud eine Wandtafel anlegen und an dieses Gerät binden (oder Schlüssel eintragen)";
  return "HTTP " + String(code);
}

// ======================= Long-Polling =======================
static void parseEvent(JsonObjectConst e, TEvent& t) {
  t.seq = e["seq"] | 0; t.ts = (time_t)(e["ts"] | 0.0);
  t.kind = e["kind"] | ""; t.cam = e["cam"] | ""; t.name = e["name"] | ""; t.what = e["what"] | "";
  t.person = e["person"] | ""; t.known = e["known"] | false;
  t.faces.clear();
  for (JsonVariantConst f : e["faces"].as<JsonArrayConst>()) t.faces.push_back(f.as<String>());
}

static void applyDoor(JsonDocument& d, bool first) {
  tuerDataLock();
  TuerData& x = td;
  x.ok = true; x.err = ""; x.okAt = millis();
  x.panel = d["name"] | ""; x.control = d["control"] | false; x.pin = d["pin"] | false;
  JsonObjectConst l = d["lock"];
  x.lock = TLock();
  if (!l.isNull()) {
    x.lock.ok = true;
    x.lock.id = l["id"] | ""; x.lock.name = l["name"] | ""; x.lock.online = l["online"] | false;
    x.lock.state = l["state"].is<int>() ? l["state"].as<int>() : -1; x.lock.txt = l["txt"] | "";
    x.lock.door = l["door"].is<int>() ? l["door"].as<int>() : -1; x.lock.doorTxt = l["door_txt"] | "";
    x.lock.bat = l["bat"].is<int>() ? l["bat"].as<int>() : -1; x.lock.batCrit = l["bat_crit"] | false;
    x.lock.sleep = l["sleep"] | false; x.lock.pending = l["pending"] | ""; x.lock.opener = l["opener"] | false;
  }
  x.cams.clear();
  for (JsonObjectConst c : d["cams"].as<JsonArrayConst>()) {
    TCam k; k.id = c["id"] | ""; k.name = c["name"] | ""; k.snap = c["snap"] | ""; k.online = c["online"] | false;
    if (k.id.length()) x.cams.push_back(k);
  }
  x.faces.clear();
  for (JsonPairConst p : d["faces"].as<JsonObjectConst>())
    for (JsonObjectConst f : p.value().as<JsonArrayConst>()) {
      TFace t; t.cam = p.key().c_str(); t.name = f["name"] | ""; t.known = f["known"] | false;
      x.faces.push_back(t);
    }
  if (first) {
    x.recent.clear();
    for (JsonObjectConst e : d["recent"].as<JsonArrayConst>()) { TEvent t; parseEvent(e, t); x.recent.push_back(t); }
  }
  for (JsonObjectConst e : d["events"].as<JsonArrayConst>()) {
    TEvent t; parseEvent(e, t);
    bool dup = false;
    for (auto& r : x.recent) if (r.seq == t.seq && r.ts == t.ts) dup = true;
    if (dup) continue;
    x.recent.push_back(t);
    float age = e["age"] | 999.0f;
    if (t.kind == "ring" && age < 30) {             // frisch geklingelt (alte Ereignisse nach Cloud-Neustart nicht)
      x.ringNo++; x.ringAt = millis(); x.ringName = t.name; x.ringCams.clear();
      for (JsonVariantConst c : e["cams"].as<JsonArrayConst>()) x.ringCams.push_back(c.as<String>());
      Serial.printf("[tuer] Klingel: %s\n", t.name.c_str());
    }
  }
  while (x.recent.size() > T_RECENT) x.recent.erase(x.recent.begin());
  x.ver++;
  tuerDataUnlock();
}

static void doorTask(void*) {
  long seq = -1; String h; uint32_t backoff = 2000; String lastUrl;
  for (;;) {
    if (!gs.staUp) { vTaskDelay(pdMS_TO_TICKS(500)); continue; }
    String u = tuerDoorUrl();
    if (u != lastUrl || pollRestart) { seq = -1; h = ""; lastUrl = u; pollRestart = false; }
    String url = u + "/door?after=" + String(seq) + "&h=" + h + "&timeout=" + (seq < 0 ? "0" : "20");
    WiFiClient cl; HTTPClient http;
    http.setConnectTimeout(4000); http.setTimeout(30000); http.useHTTP10(true);
    bool ok = false; String err;
    if (!http.begin(cl, url)) err = "Cloud-Adresse ungültig";
    else {
      int code = http.GET();
      if (code == 200) {
        JsonDocument d;
        DeserializationError e = deserializeJson(d, http.getStream());
        if (e) err = String("Antwort der Cloud unlesbar (") + e.c_str() + ")";
        else {
          applyDoor(d, seq < 0);
          seq = d["seq"] | 0L; h = d["h"] | "";
          ok = true;
        }
      } else err = httpErr(code, code > 0 ? http.getString() : String());
      http.end();
    }
    if (ok) { backoff = 2000; continue; }
    Serial.printf("[tuer] Cloud: %s\n", err.c_str());
    tuerDataLock(); td.ok = false; td.err = err; td.ver++; tuerDataUnlock();
    seq = -1; h = "";
    uint32_t until = millis() + backoff;
    while ((int32_t)(millis() - until) < 0 && !pollRestart) vTaskDelay(pdMS_TO_TICKS(100));
    backoff = min<uint32_t>(backoff * 2, 30000);
  }
}

// ======================= Kamerabild =======================
static String camWant;                  // unter dMtx
static String actV, actPin; static bool actGo = false;   // unter dMtx

void tuerCamWant(const String& cam) {
  tuerDataLock();
  if (cam != camWant) { camWant = cam; td.camId = cam; td.camErr = ""; td.camFrames = 0; td.fps = 0; }
  tuerDataUnlock();
}

void tuerAction(const String& v, const String& pin) {
  tuerDataLock();
  actV = v; actPin = pin; actGo = true;
  td.actNo++; td.actState = "busy"; td.actMsg = "";
  tuerDataUnlock();
}

struct Dec { const uint8_t* src; size_t len, pos; uint16_t* out; int ow, oh; };

static size_t decIn(JDEC* jd, uint8_t* buf, size_t n) {
  Dec* d = (Dec*)jd->device;
  if (n > d->len - d->pos) n = d->len - d->pos;
  if (buf) memcpy(buf, d->src + d->pos, n);
  d->pos += n;
  return n;
}

static int decOut(JDEC* jd, void* bmp, JRECT* r) {
  Dec* d = (Dec*)jd->device;
  const uint16_t* s = (const uint16_t*)bmp;
  int w = r->right - r->left + 1;
  int cw = min(w, d->ow - (int)r->left);
  for (int y = r->top; y <= r->bottom; y++, s += w) {
    if (y >= d->oh || cw <= 0) continue;
    memcpy(d->out + y * d->ow + r->left, s, cw * 2);
  }
  return 1;
}

#define JPG_MAX (300 * 1024)
static uint8_t* jpg = nullptr;
static uint16_t* fb[2] = {nullptr, nullptr};
static int fbBack = 0;
static uint8_t* pool = nullptr;
#define POOL_SZ (16 * 1024)

// Bild holen: Laenge oder 0 (err gesetzt)
static size_t fetch(const String& url, String& err) {
  WiFiClient cl; HTTPClient http;
  http.setConnectTimeout(3000); http.setTimeout(6000); http.useHTTP10(true);
  if (!http.begin(cl, url)) { err = "Adresse ungültig"; return 0; }
  int code = http.GET();
  if (code != 200) { err = httpErr(code, code > 0 ? http.getString() : String()); http.end(); return 0; }
  int len = http.getSize();
  WiFiClient* s = http.getStreamPtr();
  size_t got = 0;
  if (len > 0) {
    if (len > JPG_MAX) { err = "Bild zu groß"; http.end(); return 0; }
    got = s->readBytes(jpg, len);
    if ((int)got != len) { err = "Bild unvollständig"; http.end(); return 0; }
  } else {
    uint32_t t0 = millis();
    while (got < JPG_MAX && millis() - t0 < 6000) {
      int a = s->available();
      if (a > 0) got += s->readBytes(jpg + got, min<size_t>(a, JPG_MAX - got));
      else if (!s->connected()) break;
      else vTaskDelay(1);
    }
  }
  http.end();
  if (got < 4 || jpg[0] != 0xFF || jpg[1] != 0xD8) { err = "kein JPEG"; return 0; }
  return got;
}

static bool decode(size_t len, uint16_t* out, int& w, int& h, String& err) {
  JDEC jd; Dec d = {jpg, len, 0, out, 0, 0};
  JRESULT r = tj_prepare(&jd, decIn, pool, POOL_SZ, &d);
  if (r != JDR_OK) { err = r == JDR_FMT3 ? "JPEG-Format nicht unterstützt (progressiv?)" : "JPEG fehlerhaft (" + String((int)r) + ")"; return false; }
  uint8_t sc = 0;
  while (sc < 3 && (((jd.width + (1 << sc) - 1) >> sc) > T_IMG_W || ((jd.height + (1 << sc) - 1) >> sc) > T_IMG_H)) sc++;
  d.ow = min<int>((jd.width + (1 << sc) - 1) >> sc, T_IMG_W);
  d.oh = min<int>((jd.height + (1 << sc) - 1) >> sc, T_IMG_H);
  r = tj_decomp(&jd, decOut, sc);
  if (r != JDR_OK && r != JDR_INTR) { err = "JPEG fehlerhaft (" + String((int)r) + ")"; return false; }
  w = d.ow; h = d.oh;
  return true;
}

static void doAction(const String& v, String pin) {
  String lockId;
  tuerDataLock(); lockId = td.lock.id; tuerDataUnlock();
  String st, msg;
  if (!lockId.length()) { st = "error"; msg = "Kein Schloss in der Tafel"; }
  else {
    JsonDocument b; b["id"] = lockId; b["a"] = "lock"; b["v"] = v; if (pin.length()) b["pin"] = pin;
    String body; serializeJson(b, body);
    for (size_t i = 0; i < pin.length(); i++) pin[i] = '0';
    WiFiClient cl; HTTPClient http;
    http.setConnectTimeout(4000); http.setTimeout(15000);
    if (!http.begin(cl, tuerDoorUrl() + "/act")) { st = "error"; msg = "Cloud-Adresse ungültig"; }
    else {
      http.addHeader("Content-Type", "application/json");
      int code = http.POST(body);
      String resp = code > 0 ? http.getString() : String();
      http.end();
      if (code == 200) {
        JsonDocument r; deserializeJson(r, resp);
        st = (r["queued"] | false) ? "queued" : "ok";
      } else {
        msg = httpErr(code, resp);
        st = (code == 403 && msg.indexOf("PIN") >= 0) ? "pin" : "error";
      }
    }
    for (size_t i = 0; i < body.length(); i++) body[i] = ' ';
  }
  Serial.printf("[tuer] Schloss %s: %s %s\n", v.c_str(), st.c_str(), msg.c_str());
  tuerDataLock(); td.actState = st; td.actMsg = msg; td.ver++; tuerDataUnlock();
  tuerNetRefresh();
}

static bool camMem = false;

static void camTask(void*) {
  uint32_t lastAt = 0; float fps = 0;
  for (;;) {
    String cam, act, pin; bool go = false;
    tuerDataLock();
    cam = camWant;
    if (actGo) { go = true; act = actV; pin = actPin; actGo = false; for (size_t i = 0; i < actPin.length(); i++) actPin[i] = '0'; actPin = ""; }
    String snap;
    for (auto& c : td.cams) if (c.id == cam) snap = c.snap;
    tuerDataUnlock();
    if (go) { doAction(act, pin); continue; }
    if (!cam.length() || !gs.staUp || !camMem) { vTaskDelay(pdMS_TO_TICKS(40)); continue; }
    uint32_t t0 = millis();
    if (!snap.length()) snap = "/wd/" + keyPart() + "/snap/" + cam + ".jpg";
    String url = base() + snap + "?w=" + T_IMG_W + "&h=" + T_IMG_H;
    String err; int w = 0, h = 0;
    size_t len = fetch(url, err);
    uint32_t t1 = millis();
    bool ok = len && decode(len, fb[fbBack], w, h, err);
    uint32_t t2 = millis();
    if (ok) {
      gastUiLock();
      bool still;
      tuerDataLock(); still = camWant == cam; tuerDataUnlock();
      if (still) { tuerUiImage(fb[fbBack], w, h); fbBack ^= 1; }
      gastUiUnlock();
      if (lastAt) { float f = 1000.0f / max<uint32_t>(1, t2 - lastAt); fps = fps ? fps * 0.7f + f * 0.3f : f; }
      lastAt = t2;
    } else lastAt = 0;
    tuerDataLock();
    if (camWant == cam) {
      if (ok) { td.camFrames++; td.camAt = millis(); td.camErr = ""; td.fps = fps; td.camW = w; td.camH = h; td.getMs = t1 - t0; td.decMs = t2 - t1; }
      else { td.camErr = err; td.fps = 0; }
    }
    tuerDataUnlock();
    if (!ok) Serial.printf("[tuer] Kamera %s: %s\n", cam.c_str(), err.c_str());
    int wait = (ok ? tc.frameMs : 2000) - (int)(millis() - t0);
    while (wait > 0) {                                  // Schlossbefehl wartet nicht auf das naechste Bild
      bool a; tuerDataLock(); a = actGo || camWant != cam; tuerDataUnlock();
      if (a) break;
      vTaskDelay(pdMS_TO_TICKS(20)); wait -= 20;
    }
  }
}

void tuerNetBegin() {
  dMtx = xSemaphoreCreateRecursiveMutex();
  jpg = (uint8_t*)heap_caps_malloc(JPG_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  for (int i = 0; i < 2; i++) fb[i] = (uint16_t*)heap_caps_calloc(T_IMG_W * T_IMG_H, 2, MALLOC_CAP_SPIRAM);
  pool = (uint8_t*)heap_caps_malloc(POOL_SZ, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (!pool) pool = (uint8_t*)heap_caps_malloc(POOL_SZ, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  xTaskCreatePinnedToCore(doorTask, "tuer-door", 8192, nullptr, 2, nullptr, 0);
  camMem = jpg && fb[0] && fb[1] && pool;
  if (!camMem) Serial.println("[tuer] kein Speicher fuer Kamerabilder");
  xTaskCreatePinnedToCore(camTask, "tuer-cam", 8192, nullptr, 2, nullptr, 0);   // auch ohne Bildspeicher: Schlossbefehle
}
