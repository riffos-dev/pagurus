// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Musik-Fernbedienung – Verbindung zur Pagurus Cloud (Wandtafel-Schnittstelle, Schluessel in der Adresse, musik.py):
//   GET  /wd/<key>/musik?h=<hash>&timeout=20        Long-Polling: Ziele, gewaehltes Ziel, was laeuft
//   POST /wd/<key>/musik {a, v, i?, shuffle?}        Bedienung (Antwort = neuer Zustand)
//   GET  /wd/<key>/musik/list?k=&id=&q=&o=           Listen (Favoriten, Radio, Bibliothek, Warteschlange …)
//   GET  /wd/<key>/musik/cover.jpg?k=<key>&s=<px>    Cover (Baseline-JPEG, quadratisch, von der Cloud verkleinert)
// Zwei Tasks auf Kern 0: "musik-poll" (Long-Polling) und "musik-work" (Befehle, Listen, Cover holen + dekodieren).
// Cover liegen auf Wunsch auch auf der SD-Karte (/musik/<key>_<px>.jpg), dann muss die Cloud sie nicht neu holen.
#include "musik.h"
#include <HTTPClient.h>
#include <WiFi.h>
#include <ArduinoJson.h>
#include <SD.h>
#include <SPI.h>
#include <esp_heap_caps.h>
#include "../tuer/tjpgd.h"

TuerCfg tc;
static TuerData td;
static SemaphoreHandle_t dMtx;
static volatile bool pollRestart = false;
static TaskHandle_t workTask = nullptr;

void tuerDataLock() { xSemaphoreTakeRecursive(dMtx, portMAX_DELAY); }
void tuerDataUnlock() { xSemaphoreGiveRecursive(dMtx); }
TuerData& tuerData() { return td; }
static void kick() { if (workTask) xTaskNotifyGive(workTask); }
void tuerNetRefresh() { pollRestart = true; kick(); }

static String base() {
  String c = tc.cloud; c.trim();
  while (c.endsWith("/")) c.remove(c.length() - 1);
  if (c.length() && !c.startsWith("http")) c = "http://" + c;
  return c;
}
static String keyPart() { String k = tc.key; k.trim(); return k.length() ? k : String("-"); }
String tuerDoorUrl() { return base() + "/wd/" + keyPart(); }

static String urlEnc(const String& s) {
  static const char* hex = "0123456789ABCDEF";
  String o; o.reserve(s.length() * 3);
  for (size_t i = 0; i < s.length(); i++) {
    uint8_t c = s[i];
    if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~') o += (char)c;
    else { o += '%'; o += hex[c >> 4]; o += hex[c & 15]; }
  }
  return o;
}

static String httpErr(int code, const String& body) {
  if (code < 0) return HTTPClient::errorToString(code);
  JsonDocument d;
  if (!deserializeJson(d, body) && d["detail"].is<const char*>()) return d["detail"].as<String>();
  if (code == 404) return "Tafel unbekannt – in der Cloud eine Wandtafel anlegen und an dieses Gerät binden (oder Schlüssel eintragen)";
  return "HTTP " + String(code);
}

// ======================= Zustand =======================
static void applyState(JsonDocument& d) {
  tuerDataLock();
  TuerData& x = td;
  x.ok = true; x.err = ""; x.okAt = millis();
  x.panel = d["name"] | ""; x.control = d["control"] | false; x.nd = d["nd"] | false; x.radio = d["radio"] | false;
  x.sel = d["sel"] | "";
  x.targets.clear();
  for (JsonObjectConst t : d["targets"].as<JsonArrayConst>()) {
    MTarget m; m.id = t["id"] | ""; m.n = t["n"] | ""; m.r = t["r"] | ""; m.k = t["k"] | ""; m.on = t["on"] | false;
    m.bt = t["bt"] | "";
    if (m.id.length()) x.targets.push_back(m);
  }
  JsonObjectConst n = d["now"];
  MNow w;
  w.id = n["id"] | ""; w.state = n["state"] | ""; w.src = n["src"] | ""; w.t = n["t"] | ""; w.a = n["a"] | "";
  w.al = n["al"] | ""; w.cover = n["cover"] | ""; w.err = n["err"] | ""; w.input = n["input"] | ""; w.bt = n["bt"] | "";
  w.online = n["online"] | false; w.power = n["power"] | false; w.mute = n["mute"] | false;
  w.vol = n["vol"].is<int>() ? n["vol"].as<int>() : -1; w.vmax = n["vmax"] | 98; w.step = n["step"] | 1;
  w.d = n["d"] | 0; w.pos = n["pos"] | 0; w.i = n["i"] | 0; w.n = n["n"] | 0; w.posAt = millis();
  x.now = w;
  x.ver++;
  tuerDataUnlock();
  kick();                                     // Cover pruefen
}

static void pollTask(void*) {
  String h; uint32_t backoff = 2000; String lastUrl;
  for (;;) {
    if (!gs.staUp) { vTaskDelay(pdMS_TO_TICKS(500)); continue; }
    String u = tuerDoorUrl();
    bool first = false;
    if (u != lastUrl || pollRestart) { h = ""; lastUrl = u; pollRestart = false; first = true; }
    String url = u + "/musik?h=" + h + "&timeout=" + (first || !h.length() ? "0" : "20");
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
        else { applyState(d); h = d["h"] | ""; ok = true; }
      } else err = httpErr(code, code > 0 ? http.getString() : String());
      http.end();
    }
    if (ok) { backoff = 2000; continue; }
    Serial.printf("[musik] Cloud: %s\n", err.c_str());
    tuerDataLock(); td.ok = false; td.err = err; td.ver++; tuerDataUnlock();
    h = "";
    uint32_t until = millis() + backoff;
    while ((int32_t)(millis() - until) < 0 && !pollRestart) vTaskDelay(pdMS_TO_TICKS(100));
    backoff = min<uint32_t>(backoff * 2, 30000);
  }
}

// ======================= Auftraege (unter dMtx) =======================
struct Act { String a, v; int i; bool shuffle, numeric; uint32_t no; };
static std::vector<Act> acts;
static bool listGo = false; static String lK, lId, lQ; static int lOff = 0; static uint32_t lNo = 0;
static int thFirst = 0, thCount = 0;

void musikAct(const String& a, const String& v, int i, bool shuffle, bool numeric) {
  tuerDataLock();
  Act x{a, v, i, shuffle, numeric, ++td.actNo};
  acts.push_back(x);
  tuerDataUnlock();
  kick();
}

void musikList(const String& k, const String& id, const String& q, int off) {
  tuerDataLock();
  lK = k; lId = id; lQ = q; lOff = off; listGo = true; lNo = ++td.listNo;
#ifdef MUSIK_CYD
  td.items.clear(); td.items.shrink_to_fit();        // Speicher fuer die neue Seite frei machen
#endif
  tuerDataUnlock();
  kick();
}

void musikThumbsWanted(int first, int count) {
  tuerDataLock(); thFirst = max(0, first); thCount = count; tuerDataUnlock();
  kick();
}

// ======================= HTTP-Helfer =======================
static void doAct(const Act& x) {
  JsonDocument b;
  b["a"] = x.a;
  if (x.v.length()) { if (x.numeric) b["v"] = x.v.toInt(); else b["v"] = x.v; }
  if (x.i >= 0) b["i"] = x.i;
  if (x.shuffle) b["shuffle"] = true;
  String body; serializeJson(b, body);
  WiFiClient cl; HTTPClient http;
  http.setConnectTimeout(4000); http.setTimeout(20000); http.useHTTP10(true);
  String err;
  if (!http.begin(cl, tuerDoorUrl() + "/musik")) err = "Cloud-Adresse ungültig";
  else {
    http.addHeader("Content-Type", "application/json");
    int code = http.POST(body);
    if (code == 200) {
      JsonDocument d;
      if (!deserializeJson(d, http.getStream())) applyState(d);
    } else err = httpErr(code, code > 0 ? http.getString() : String());
    http.end();
  }
  if (err.length()) Serial.printf("[musik] %s %s: %s\n", x.a.c_str(), x.v.c_str(), err.c_str());
  tuerDataLock(); td.actDone = x.no; td.actErr = err; td.ver++; tuerDataUnlock();
}

static void doList(const String& k, const String& id, const String& q, int off, uint32_t no) {
  String url = tuerDoorUrl() + "/musik/list?k=" + urlEnc(k) + "&id=" + urlEnc(id) + "&q=" + urlEnc(q) + "&o=" + off;
  WiFiClient cl; HTTPClient http;
  http.setConnectTimeout(4000); http.setTimeout(20000); http.useHTTP10(true);
  String err; JsonDocument d; bool ok = false;
  if (!http.begin(cl, url)) err = "Cloud-Adresse ungültig";
  else {
    int code = http.GET();
    if (code == 200) {
      DeserializationError e = deserializeJson(d, http.getStream());
      if (e) err = String("Antwort unlesbar (") + e.c_str() + ")"; else ok = true;
    } else err = httpErr(code, code > 0 ? http.getString() : String());
    http.end();
  }
  tuerDataLock();
  if (no == td.listNo) {                       // inzwischen keine neuere Liste verlangt
    td.listErr = err;
#ifdef MUSIK_CYD
    td.listAppend = false;                     // kein Platz zum Anhaengen: jede Seite ersetzt die vorige
#else
    td.listAppend = off > 0;
#endif
    if (!td.listAppend) td.items.clear();
    if (ok) {
      td.listTitle = d["title"] | ""; td.listMsg = d["msg"] | ""; td.listTotal = d["total"] | 0; td.listOff = d["off"] | 0;
      for (JsonObjectConst it : d["items"].as<JsonArrayConst>()) {
        if (td.items.size() >= M_LIST_MAX) break;
        MItem m; m.id = it["id"] | ""; m.t = it["t"] | ""; m.s = it["s"] | ""; m.c = it["c"] | ""; m.k = it["k"] | "";
        td.items.push_back(m);
      }
    }
    td.listDone = no;
  }
  tuerDataUnlock();
}

// ======================= Cover =======================
#ifdef MUSIK_CYD
#define M_STACK_POLL 7168
#define M_STACK_WORK 8192
#define JPG_MAX (20 * 1024)
#define POOL_SZ (11 * 1024)
#else
#define M_STACK_POLL 8192
#define M_STACK_WORK 10240
#define JPG_MAX (160 * 1024)
#define POOL_SZ (16 * 1024)
#endif
static uint8_t* jpg = nullptr;
static uint8_t* pool = nullptr;
static uint16_t* cbuf[2] = {nullptr, nullptr}; static int cBack = 0;
static uint16_t* thumbBuf = nullptr;            // M_LIST_MAX Bilder M_THUMB×M_THUMB
static String thumbKey[M_LIST_MAX];
static uint32_t thumbList = 0;                  // Listen-Nr., zu der die Bilder gehoeren
static bool sdOk = false;
#ifdef MUSIK_CYD
static SPIClass sdSpi(VSPI);                   // Panel haengt am HSPI, der Touch laeuft per Software
#define SD_FILES 1                             // ohne PSRAM: je offene Datei rund 4 KB
#else
static SPIClass sdSpi(FSPI);
#define SD_FILES 4
#endif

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

// JPEG in out (maxW×maxH, kleiner wird mittig gesetzt nicht – Cloud liefert genau die Groesse)
static bool decode(size_t len, uint16_t* out, int maxW, int maxH, int& w, int& h, String& err) {
  JDEC jd; Dec d = {jpg, len, 0, out, 0, 0};
  JRESULT r = tj_prepare(&jd, decIn, pool, POOL_SZ, &d);
  if (r != JDR_OK) { err = "JPEG fehlerhaft (" + String((int)r) + ")"; return false; }
  uint8_t sc = 0;
  while (sc < 3 && (((jd.width + (1 << sc) - 1) >> sc) > maxW || ((jd.height + (1 << sc) - 1) >> sc) > maxH)) sc++;
  d.ow = min<int>((jd.width + (1 << sc) - 1) >> sc, maxW);
  d.oh = min<int>((jd.height + (1 << sc) - 1) >> sc, maxH);
  memset(out, 0, maxW * maxH * 2);
  r = tj_decomp(&jd, decOut, sc);
  if (r != JDR_OK && r != JDR_INTR) { err = "JPEG fehlerhaft (" + String((int)r) + ")"; return false; }
  w = d.ow; h = d.oh;
  return true;
}

static String sdPath(const String& key, int px) {
  String k = key;
  for (size_t i = 0; i < k.length(); i++) { char c = k[i]; if (!isalnum((uint8_t)c) && c != '-' && c != '_') k.setCharAt(i, '_'); }
  if (k.length() > 60) k = k.substring(0, 60);
  return "/musik/" + k + "_" + px + ".jpg";
}

// Cover holen (SD oder Cloud). Laenge oder 0 (err gesetzt).
static size_t fetchCover(const String& key, int px, String& err, bool& fromSd) {
  fromSd = false;
  String path = sdPath(key, px);
  if (sdOk && tc.sdCache) {
    File f = SD.open(path, FILE_READ);
    if (f) {
      size_t n = f.size();
      if (n > 4 && n <= JPG_MAX && f.read(jpg, n) == n && jpg[0] == 0xFF && jpg[1] == 0xD8) { f.close(); fromSd = true; return n; }
      f.close();
    }
  }
  String url = tuerDoorUrl() + "/musik/cover.jpg?k=" + urlEnc(key) + "&s=" + px;
  WiFiClient cl; HTTPClient http;
  http.setConnectTimeout(3000); http.setTimeout(12000); http.useHTTP10(true);
  if (!http.begin(cl, url)) { err = "Adresse ungültig"; return 0; }
  int code = http.GET();
  if (code != 200) { err = httpErr(code, code > 0 ? http.getString() : String()); http.end(); return 0; }
  int len = http.getSize();
  WiFiClient* s = http.getStreamPtr();
  size_t got = 0;
  if (len > 0) {
    if (len > JPG_MAX) { err = "Bild zu groß"; http.end(); return 0; }
    got = s->readBytes(jpg, len);
  } else {
    uint32_t t0 = millis();
    while (got < JPG_MAX && millis() - t0 < 8000) {
      int a = s->available();
      if (a > 0) got += s->readBytes(jpg + got, min<size_t>(a, JPG_MAX - got));
      else if (!s->connected()) break;
      else vTaskDelay(1);
    }
  }
  http.end();
  if (got < 4 || jpg[0] != 0xFF || jpg[1] != 0xD8 || (len > 0 && (int)got != len)) { err = "kein JPEG"; return 0; }
  if (sdOk && tc.sdCache) {
    File f = SD.open(path, FILE_WRITE);
    if (f) { f.write(jpg, got); f.close(); }
  }
  return got;
}

static String coverHave;                       // zuletzt gezeigtes grosses Cover

static bool workCover() {
  String want;
  tuerDataLock(); want = td.now.cover; tuerDataUnlock();
  if (want == coverHave) return false;
  coverHave = want;
  if (!want.length()) {
    gastUiLock(); musikUiCover(nullptr, 0, 0, ""); gastUiUnlock();
    return true;
  }
  uint32_t t0 = millis();
  String err; bool sd = false; int w = 0, h = 0;
  size_t n = fetchCover(want, M_COVER, err, sd);
#ifdef MUSIK_CYD                                // nur ein Bildpuffer: altes Bild wegnehmen, bevor er ueberschrieben wird
  if (n) { gastUiLock(); musikUiCover(nullptr, 0, 0, ""); gastUiUnlock(); }
#endif
  bool ok = n && decode(n, cbuf[cBack], M_COVER, M_COVER, w, h, err);
  gastUiLock();
  bool still; tuerDataLock(); still = td.now.cover == want; tuerDataUnlock();
  if (ok && still) { musikUiCover(cbuf[cBack], w, h, want); cBack ^= 1; }
  else if (!ok) musikUiCover(nullptr, 0, 0, want);
  gastUiUnlock();
  tuerDataLock(); td.coverKey = want; td.coverNo++; td.coverMs = millis() - t0; td.coverErr = err; td.coverSd = sd; tuerDataUnlock();
  if (!ok) Serial.printf("[musik] Cover %s: %s\n", want.c_str(), err.c_str());
  return true;
}

// ein fehlendes Listen-Cover laden; true = es gab etwas zu tun
static bool workThumb() {
  if (!thumbBuf) return false;
  int row = -1; String key; uint32_t no;
  tuerDataLock();
  no = td.listDone;
  if (thumbList != no) {                       // neue Liste: Anhaengen behaelt die Bilder, sonst alle neu
    if (!td.listAppend) for (int i = 0; i < M_LIST_MAX; i++) thumbKey[i] = "";
    thumbList = no;
  }
  int end = min<int>(thFirst + thCount, td.items.size());
  for (int i = thFirst; i < end; i++)
    if (td.items[i].c.length() && thumbKey[i] != td.items[i].c) { row = i; key = td.items[i].c; break; }
  tuerDataUnlock();
  if (row < 0) return false;
  thumbKey[row] = key;
  String err; bool sd = false; int w = 0, h = 0;
  uint16_t* out = thumbBuf + row * M_THUMB * M_THUMB;
  size_t n = fetchCover(key, M_THUMB, err, sd);
  bool ok = n && decode(n, out, M_THUMB, M_THUMB, w, h, err);
  if (!ok) return true;
  gastUiLock();
  bool still;
  tuerDataLock(); still = thumbList == td.listDone && row < (int)td.items.size() && td.items[row].c == key; td.thumbs++; tuerDataUnlock();
  if (still) musikUiThumb(row, out, key);
  gastUiUnlock();
  return true;
}

static void workLoop(void*) {
  for (;;) {
    bool did = false;
    if (gs.staUp) {
      Act a; bool haveAct = false;
      bool l = false; String k, id, q; int off = 0; uint32_t no = 0;
      tuerDataLock();
      if (!acts.empty()) { a = acts.front(); acts.erase(acts.begin()); haveAct = true; }
      else if (listGo) { l = true; listGo = false; k = lK; id = lId; q = lQ; off = lOff; no = lNo; }
      tuerDataUnlock();
      if (haveAct) { doAct(a); did = true; }
      else if (l) { doList(k, id, q, off, no); did = true; }
      else if (jpg && pool && cbuf[0] && cbuf[1] && workCover()) did = true;
      else if (jpg && pool && workThumb()) did = true;
    }
    if (!did) ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(500));
  }
}

static void sdBegin() {
  sdSpi.begin(G_PIN_SD_SCK, G_PIN_SD_MISO, G_PIN_SD_MOSI, G_PIN_SD_CS);
  sdOk = SD.begin(G_PIN_SD_CS, sdSpi, 20000000, "/sd", SD_FILES);
  if (sdOk) {
    gs.sdOk = true; gs.sdMb = SD.cardSize() / (1024 * 1024);
    if (!SD.exists("/musik")) SD.mkdir("/musik");
  }
  Serial.printf("[musik] SD: %s\n", sdOk ? "ok" : "keine Karte");
}

void tuerNetBegin() {
  dMtx = xSemaphoreCreateRecursiveMutex();
#ifdef MUSIK_CYD
  jpg = (uint8_t*)malloc(JPG_MAX);
  cbuf[0] = cbuf[1] = (uint16_t*)heap_caps_calloc(M_COVER * M_COVER, 2, MALLOC_CAP_8BIT);
#else
  jpg = (uint8_t*)heap_caps_malloc(JPG_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  for (int i = 0; i < 2; i++) cbuf[i] = (uint16_t*)heap_caps_calloc(M_COVER * M_COVER, 2, MALLOC_CAP_SPIRAM);
  thumbBuf = (uint16_t*)heap_caps_calloc(M_LIST_MAX * M_THUMB * M_THUMB, 2, MALLOC_CAP_SPIRAM);
#endif
  pool = (uint8_t*)heap_caps_malloc(POOL_SZ, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (!pool) pool = (uint8_t*)heap_caps_malloc(POOL_SZ, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!jpg || !pool || !cbuf[0] || !cbuf[1]) Serial.println("[musik] kein Speicher fuer Cover");
  sdBegin();
  xTaskCreatePinnedToCore(pollTask, "musik-poll", M_STACK_POLL, nullptr, 2, nullptr, 0);
  xTaskCreatePinnedToCore(workLoop, "musik-work", M_STACK_WORK, nullptr, 2, &workTask, 0);
}
