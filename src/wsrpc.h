// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS
// JSON-RPC per WebSocket wie Shelly Gen2+ (gemeinsam fuer ESP8266 und ESP32):
//   eingehend   ws://<ip>/rpc  – Anfragen {id, src, method, params[, auth]} -> Antwort {id, src, dst, result|error}.
//               Wer einmal mit src gefragt hat, bekommt ab dann NotifyStatus / NotifyEvent auf dieser Verbindung.
//   ausgehend   Ws.SetConfig {enable, server: "ws://host:port/pfad"}: das Geraet verbindet sich selbst
//               (z. B. Pagurus Cloud /shelly/ws/<schluessel>), meldet sich mit NotifyFullStatus und beantwortet
//               Anfragen der Gegenstelle auf derselben Verbindung.
// Anmeldung wie Shelly: bei gesetztem Geraetepasswort traegt jede Anfrage ein Feld auth (Digest SHA-256,
// HA2 = sha256("dummy_method:dummy_uri")); sonst Fehler 401 mit der Aufforderung (nonce, realm …) als Text.
// RAM-schonend: hoechstens WS_MAX Verbindungen, Puffer nur fuer die laufende Nachricht.
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#ifdef ESP8266
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
#include <bearssl/bearssl_hash.h>
#else
#include <WiFi.h>
#include <WebServer.h>
#include <mbedtls/sha1.h>
#include <mbedtls/sha256.h>
#include <esp_system.h>
#endif

#ifndef WS_MAX
#ifdef ESP8266
#define WS_MAX 3                 // Cloud eingehend + ausgehend + eine weitere Gegenstelle
#else
#define WS_MAX 4
#endif
#endif
#ifndef WS_MAX_MSG
#ifdef ESP8266
#define WS_MAX_MSG 4096          // groessere Nachrichten -> Verbindung mit 1009 schliessen
#else
#define WS_MAX_MSG 16384
#endif
#endif

namespace wsrpc {

typedef int (*RpcFn)(const String& method, JsonVariantConst params, JsonDocument& out, String& err);
typedef void (*FullFn)(JsonObject o);           // Shelly.GetStatus (fuer NotifyFullStatus ausgehend)

// ---------- Einstellungen (persistiert das Hauptprogramm) ----------
bool outEnable = false;
String outServer;                // ws://host[:port]/pfad

// ---------- intern ----------
static RpcFn rpcFn = nullptr;
static FullFn fullFn = nullptr;
static const String* devIdP = nullptr;
static const String* passP = nullptr;
static uint32_t stIn = 0, stOut = 0, stFrames = 0, stAuthFail = 0, outFails = 0;
static String outErr;

enum : uint8_t { K_FREE = 0, K_IN = 1, K_OUT = 2 };
enum : uint8_t { S_HS = 0, S_OPEN = 1 };       // S_HS: ausgehend, warte auf "101"

struct Conn {
  WiFiClient c;
  uint8_t kind = K_FREE, st = S_OPEN;
  bool ntf = false;              // Benachrichtigungen senden
  String src;                    // Gegenstelle (dst fuer Benachrichtigungen)
  uint32_t nonce = 0, nc = 0;    // Anmeldung je Verbindung
  uint32_t lastRx = 0, lastTx = 0, since = 0;
  // Empfang
  uint8_t hb[14]; uint8_t hn = 0, hneed = 2;
  uint8_t op = 0, fop = 0; bool fin = false, masked = false; uint8_t mask[4];
  uint32_t plen = 0, got = 0;
  char* buf = nullptr; uint32_t blen = 0;        // gesammelte Nachricht (auch ueber Fortsetzungsrahmen)
  bool drop = false;
  String hs;                     // Antwortkopf beim Verbindungsaufbau (ausgehend)
};
static Conn C[WS_MAX];
static uint32_t outNext = 0, outBackoff = 5000;

// ---------- Hilfen ----------
static uint32_t rnd() {
#ifdef ESP8266
  return ESP.random();
#else
  return esp_random();
#endif
}

static void hexOut(const uint8_t* h, size_t n, char* o) {
  static const char* x = "0123456789abcdef";
  for (size_t i = 0; i < n; i++) { o[2 * i] = x[h[i] >> 4]; o[2 * i + 1] = x[h[i] & 15]; }
  o[2 * n] = 0;
}

static String sha256Hex(const String& s) {
  uint8_t h[32]; char o[65];
#ifdef ESP8266
  br_sha256_context ctx; br_sha256_init(&ctx); br_sha256_update(&ctx, s.c_str(), s.length()); br_sha256_out(&ctx, h);
#else
  mbedtls_sha256_context ctx; mbedtls_sha256_init(&ctx); mbedtls_sha256_starts(&ctx, 0);
  mbedtls_sha256_update(&ctx, (const uint8_t*)s.c_str(), s.length()); mbedtls_sha256_finish(&ctx, h); mbedtls_sha256_free(&ctx);
#endif
  hexOut(h, 32, o);
  return String(o);
}

static String b64(const uint8_t* d, size_t n) {
  static const char* t = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  String o; o.reserve((n + 2) / 3 * 4);
  for (size_t i = 0; i < n; i += 3) {
    uint32_t v = (uint32_t)d[i] << 16 | (i + 1 < n ? d[i + 1] << 8 : 0) | (i + 2 < n ? d[i + 2] : 0);
    o += t[v >> 18 & 63]; o += t[v >> 12 & 63];
    o += i + 1 < n ? t[v >> 6 & 63] : '='; o += i + 2 < n ? t[v & 63] : '=';
  }
  return o;
}

static String acceptKey(const String& key) {
  String s = key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
  uint8_t h[20];
#ifdef ESP8266
  br_sha1_context ctx; br_sha1_init(&ctx); br_sha1_update(&ctx, s.c_str(), s.length()); br_sha1_out(&ctx, h);
#else
  mbedtls_sha1_context ctx; mbedtls_sha1_init(&ctx); mbedtls_sha1_starts(&ctx);
  mbedtls_sha1_update(&ctx, (const uint8_t*)s.c_str(), s.length()); mbedtls_sha1_finish(&ctx, h); mbedtls_sha1_free(&ctx);
#endif
  return b64(h, 20);
}

// ---------- Senden ----------
static bool sendFrame(Conn& k, uint8_t op, const char* data, size_t len) {
  if (!k.c.connected()) { k.drop = true; return false; }
  uint8_t h[14]; size_t hl = 0;
  bool mk = k.kind == K_OUT;                     // Client -> Server: maskiert
  h[hl++] = 0x80 | op;
  if (len < 126) h[hl++] = (mk ? 0x80 : 0) | len;
  else if (len < 65536) { h[hl++] = (mk ? 0x80 : 0) | 126; h[hl++] = len >> 8; h[hl++] = len & 255; }
  else { h[hl++] = (mk ? 0x80 : 0) | 127; for (int i = 7; i >= 0; i--) h[hl++] = i >= 4 ? 0 : (len >> (8 * i)) & 255; }
  uint8_t m[4] = {0, 0, 0, 0};
  if (mk) { uint32_t r = rnd(); memcpy(m, &r, 4); memcpy(h + hl, m, 4); hl += 4; }
  if (k.c.write(h, hl) != hl) { k.drop = true; return false; }
  if (!mk) {
    size_t w = 0;
    while (w < len) {
      size_t n = k.c.write((const uint8_t*)data + w, len - w);
      if (!n) { k.drop = true; return false; }
      w += n;
    }
  } else {
    uint8_t t[128];
    for (size_t o = 0; o < len; o += sizeof(t)) {
      size_t n = min(sizeof(t), len - o);
      for (size_t i = 0; i < n; i++) t[i] = data[o + i] ^ m[(o + i) & 3];
      if (k.c.write(t, n) != n) { k.drop = true; return false; }
    }
  }
  k.lastTx = millis();
  return true;
}

static bool sendDoc(Conn& k, JsonDocument& d) {
  String s; serializeJson(d, s);
  return sendFrame(k, 1, s.c_str(), s.length());
}

static void closeConn(Conn& k, uint16_t code = 0) {
  if (k.kind == K_FREE) return;
  if (code && k.st == S_OPEN && k.c.connected()) { uint8_t b[2] = {(uint8_t)(code >> 8), (uint8_t)code}; sendFrame(k, 8, (const char*)b, 2); }
  k.c.stop();
  if (k.buf) { free(k.buf); k.buf = nullptr; }
  if (k.kind == K_OUT) { outNext = millis() + outBackoff; }
  k.kind = K_FREE; k.ntf = false; k.src = String(); k.hs = String(); k.drop = false;
  k.blen = 0; k.hn = 0; k.hneed = 2;
}

static Conn* slot() {
  for (auto& k : C) if (k.kind == K_FREE) return &k;
  return nullptr;
}

static void initConn(Conn& k, uint8_t kind) {
  k.kind = kind; k.st = kind == K_OUT ? S_HS : S_OPEN;
  k.ntf = kind == K_OUT; k.src = String(); k.nonce = (rnd() & 0x7fffffff) | 1; k.nc = 0;
  k.since = k.lastRx = k.lastTx = millis(); k.hn = 0; k.hneed = 2; k.blen = 0; k.drop = false;
  k.c.setNoDelay(true);
}

// ---------- Anmeldung ----------
static String challenge(Conn& k) {
  JsonDocument d;
  d["auth_type"] = "digest"; d["nonce"] = k.nonce; d["nc"] = k.nc + 1; d["realm"] = *devIdP; d["algorithm"] = "SHA-256";
  String s; serializeJson(d, s);
  return s;
}

static bool authOk(Conn& k, JsonVariantConst a) {
  if (!a.is<JsonObjectConst>()) return false;
  String nonce = a["nonce"].is<const char*>() ? String(a["nonce"].as<const char*>()) : String(a["nonce"].as<uint32_t>());
  if (nonce != String(k.nonce)) return false;
  uint32_t nc = a["nc"].is<const char*>() ? (uint32_t)atol(a["nc"].as<const char*>()) : a["nc"].as<uint32_t>();
  if (!nc || nc <= k.nc) return false;           // Wiederholung
  const char* cn = a["cnonce"] | "";
  const char* resp = a["response"] | "";
  static const char* HA2 = nullptr;
  static String ha2;
  if (!HA2) { ha2 = sha256Hex("dummy_method:dummy_uri"); HA2 = ha2.c_str(); }
  String ha1 = sha256Hex(String("admin:") + *devIdP + ":" + *passP);
  String exp = sha256Hex(ha1 + ":" + nonce + ":" + String(nc) + ":" + cn + ":auth:" + ha2);
  if (!exp.equalsIgnoreCase(resp)) return false;
  k.nc = nc;
  return true;
}

// ---------- Nachricht bearbeiten ----------
static void onText(Conn& k, char* txt, size_t len) {
  stFrames++;
  JsonDocument req;
  if (deserializeJson(req, txt, len)) return;
  if (!req["method"].is<const char*>()) return;   // Antworten der Gegenstelle (wir fragen nichts)
  String method = req["method"].as<const char*>();
  if (req["src"].is<const char*>()) {
    k.src = req["src"].as<const char*>();
    if (k.kind == K_IN) k.ntf = true;            // wie Gen2: ab der ersten Anfrage mit src
  }
  if (req["id"].isNull()) return;                // Benachrichtigung an uns – nichts zu tun
  JsonDocument res;
  res["id"] = req["id"]; res["src"] = *devIdP;
  if (k.src.length()) res["dst"] = k.src;
  bool needAuth = passP && passP->length() && !method.equalsIgnoreCase("Shelly.GetDeviceInfo");
  if (needAuth && !authOk(k, req["auth"])) {
    if (!req["auth"].isNull()) stAuthFail++;
    k.nonce = (rnd() & 0x7fffffff) | 1; k.nc = 0;    // neue Aufforderung
    res["error"]["code"] = 401; res["error"]["message"] = challenge(k);
    sendDoc(k, res);
    return;
  }
  JsonDocument out; String err;
  int code = rpcFn ? rpcFn(method, req["params"], out, err) : 404;
  if (code == 0) res["result"] = out;
  else { res["error"]["code"] = code; res["error"]["message"] = err; }
  out.clear();
  req.clear();
  sendDoc(k, res);
}

// Eingehende Bytes einer Verbindung verarbeiten (Rahmen zusammensetzen)
static void pump(Conn& k) {
  int budget = 2048;                              // nicht zu lange in einem loop()-Durchlauf bleiben
  while (k.c.available() > 0 && budget > 0 && !k.drop) {
    if (k.hn < k.hneed) {                         // Rahmenkopf
      int b = k.c.read(); if (b < 0) break; budget--;
      k.hb[k.hn++] = b;
      if (k.hn == 2) {
        k.fin = k.hb[0] & 0x80; k.op = k.hb[0] & 15; k.masked = k.hb[1] & 0x80;
        uint8_t l = k.hb[1] & 127;
        k.hneed = 2 + (l == 126 ? 2 : l == 127 ? 8 : 0) + (k.masked ? 4 : 0);
      }
      if (k.hn < k.hneed) continue;
      uint8_t l = k.hb[1] & 127; int p = 2;
      if (l == 126) { k.plen = k.hb[2] << 8 | k.hb[3]; p = 4; }
      else if (l == 127) {
        if (k.hb[2] | k.hb[3] | k.hb[4] | k.hb[5]) { closeConn(k, 1009); return; }
        k.plen = (uint32_t)k.hb[6] << 24 | (uint32_t)k.hb[7] << 16 | k.hb[8] << 8 | k.hb[9]; p = 10;
      } else k.plen = l;
      if (k.masked) memcpy(k.mask, k.hb + p, 4);
      k.got = 0;
      bool ctl = k.op & 8;
      if (ctl && k.plen > 125) { closeConn(k, 1002); return; }
      if (!ctl) {
        if (k.op != 0) { k.fop = k.op; k.blen = 0; }
        uint32_t need = k.blen + k.plen;
        if (need > WS_MAX_MSG || ESP.getFreeHeap() < need + 6000) { closeConn(k, 1009); return; }
        char* nb = (char*)realloc(k.buf, need + 1);
        if (!nb) { closeConn(k, 1009); return; }
        k.buf = nb;
      } else {
        if (!k.buf) k.buf = (char*)malloc(126);
        else { char* nb = (char*)realloc(k.buf, k.blen + 126); if (nb) k.buf = nb; }
        if (!k.buf) { closeConn(k, 1011); return; }
      }
    }
    // Nutzdaten
    bool ctl = k.op & 8;
    uint32_t base = k.blen;                        // Steuerrahmen hinter die laufende Nachricht legen
    while (k.got < k.plen && budget > 0) {
      int a = k.c.available(); if (a <= 0) break;
      uint32_t n = min((uint32_t)a, k.plen - k.got);
      n = min(n, (uint32_t)budget);
      int r = k.c.read((uint8_t*)k.buf + base + k.got, n);
      if (r <= 0) break;
      if (k.masked) for (int i = 0; i < r; i++) k.buf[base + k.got + i] ^= k.mask[(k.got + i) & 3];
      k.got += r; budget -= r;
    }
    if (k.got < k.plen) break;                     // Rest kommt spaeter
    k.lastRx = millis();
    k.hn = 0; k.hneed = 2;
    if (ctl) {
      if (k.op == 8) { closeConn(k, 1000); return; }
      if (k.op == 9) sendFrame(k, 10, k.buf + base, k.plen);   // ping -> pong
      if (!k.blen) { free(k.buf); k.buf = nullptr; }
      continue;                                    // pong: nichts
    }
    k.blen += k.plen;
    if (!k.fin) continue;                          // Fortsetzung folgt
    if (k.fop == 1 || k.fop == 2) { k.buf[k.blen] = 0; onText(k, k.buf, k.blen); }
    k.blen = 0;
    free(k.buf); k.buf = nullptr;                  // Speicher sofort zurueckgeben
  }
}

// ---------- eingehend: Upgrade an Port 80 ----------
static bool upgrade(WiFiClient& cl, const String& key, bool proto) {
  Conn* k = slot();
  if (!k) { cl.print(F("HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")); return false; }
  String r = F("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ");
  r += acceptKey(key); r += F("\r\n");
  if (proto) r += F("Sec-WebSocket-Protocol: json-rpc\r\n");
  r += F("\r\n");
  cl.print(r);
  k->c = cl;
  initConn(*k, K_IN);
  stIn++;
  return true;
}

#ifdef ESP8266
// ESP8266WebServer: Hook sieht die Anfrage vor dem Lesen der Kopfzeilen und uebernimmt die Verbindung
template <typename S>
void attach(S& server) {
  server.addHook([](const String& method, const String& url, WiFiClient* cl, typename S::ContentTypeFunction) {
    if (url != "/rpc" || method != "GET") return S::CLIENT_REQUEST_CAN_CONTINUE;
    String key; bool up = false, proto = false;
    uint32_t t0 = millis();
    while (cl->connected() && millis() - t0 < 2000) {
      String l = cl->readStringUntil('\n'); l.trim();
      if (!l.length()) break;
      int c = l.indexOf(':'); if (c < 0) continue;
      String n = l.substring(0, c); n.toLowerCase();
      String v = l.substring(c + 1); v.trim();
      if (n == "upgrade") { v.toLowerCase(); up = v == "websocket"; }
      else if (n == "sec-websocket-key") key = v;
      else if (n == "sec-websocket-protocol") proto = v.indexOf("json-rpc") >= 0;
    }
    if (!up || !key.length()) {
      cl->print(F("HTTP/1.1 400 Bad Request\r\nContent-Type: text/plain\r\nConnection: close\r\nContent-Length: 20\r\n\r\nNur WebSocket (/rpc)"));
      return S::CLIENT_MUST_STOP;
    }
    return upgrade(*cl, key, proto) ? S::CLIENT_IS_GIVEN : S::CLIENT_MUST_STOP;
  });
}
#else
// ESP32 WebServer: Kopien des WiFiClient teilen sich den Socket – Handler uebernimmt die Verbindung
static WebServer* srvP = nullptr;
inline void attach(WebServer& server) {
  srvP = &server;
  static const char* hk[] = {"Upgrade", "Sec-WebSocket-Key", "Sec-WebSocket-Protocol"};
  server.collectHeaders(hk, 3);
  server.on("/rpc", HTTP_GET, []() {
    String up = srvP->header("Upgrade"); up.toLowerCase();
    String key = srvP->header("Sec-WebSocket-Key");
    if (up != "websocket" || !key.length()) { srvP->send(400, "text/plain", "Nur WebSocket (/rpc)"); return; }
    WiFiClient cl = srvP->client();
    upgrade(cl, key, srvP->header("Sec-WebSocket-Protocol").indexOf("json-rpc") >= 0);
  });
}
#endif

// ---------- ausgehend ----------
#ifndef WS_NO_OUT
static bool parseUrl(const String& u, String& host, uint16_t& port, String& path) {
  if (!u.startsWith("ws://")) return false;
  String r = u.substring(5);
  int sl = r.indexOf('/');
  String hp = sl >= 0 ? r.substring(0, sl) : r;
  path = sl >= 0 ? r.substring(sl) : "/";
  int c = hp.lastIndexOf(':');
  port = 80;
  if (c > 0) { port = hp.substring(c + 1).toInt(); hp = hp.substring(0, c); }
  host = hp;
  return host.length() && port;
}

static Conn* outConn() {
  for (auto& k : C) if (k.kind == K_OUT) return &k;
  return nullptr;
}

static void outFail(const String& e) {
  outErr = e; outFails++;
  outNext = millis() + outBackoff;
  outBackoff = min<uint32_t>(outBackoff * 2, 60000);
}

static void outHello(Conn& k) {
  JsonDocument d;
  d["src"] = *devIdP; d["dst"] = "ws"; d["method"] = "NotifyFullStatus";
  JsonObject p = d["params"].to<JsonObject>();
  if (fullFn) fullFn(p);
  p["ts"] = time(nullptr) > 1600000000 ? (double)time(nullptr) : (double)(millis() / 1000);
  sendDoc(k, d);
}

static void outLoop() {
  Conn* k = outConn();
  if (!outEnable || !outServer.length() || WiFi.status() != WL_CONNECTED) {
    if (k) closeConn(*k, 1001);
    return;
  }
  if (!k) {
    if ((int32_t)(millis() - outNext) < 0) return;
    String host, path; uint16_t port;
    if (!parseUrl(outServer, host, port, path)) { outFail("Adresse ungültig (nur ws://)"); return; }
    k = slot();
    if (!k) { outNext = millis() + 10000; return; }
    k->c.setTimeout(2000);
    if (!k->c.connect(host.c_str(), port)) { k->c.stop(); outFail("keine Verbindung zu " + host + ":" + port); return; }
    initConn(*k, K_OUT);
    uint8_t kb[16]; for (int i = 0; i < 16; i += 4) { uint32_t r = rnd(); memcpy(kb + i, &r, 4); }
    String req = "GET " + path + " HTTP/1.1\r\nHost: " + host + ":" + port +
                 "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: " + b64(kb, 16) +
                 "\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: json-rpc\r\n\r\n";
    k->c.print(req);
    return;
  }
  if (k->st == S_HS) {
    while (k->c.available() > 0 && k->hs.length() < 1024) {
      char ch = k->c.read(); k->hs += ch;
      if (k->hs.endsWith("\r\n\r\n")) {
        if (k->hs.indexOf(" 101") < 0 || k->hs.indexOf(" 101") > 12) {
          String l = k->hs.substring(0, k->hs.indexOf('\r'));
          closeConn(*k); outFail("abgelehnt: " + l); return;
        }
        k->hs = String(); k->st = S_OPEN; k->lastRx = millis();
        outErr = String(); outBackoff = 5000; stOut++;
        outHello(*k);
        return;
      }
    }
    if (!k->c.connected() || millis() - k->since > 6000) { closeConn(*k); outFail("keine Antwort beim Verbindungsaufbau"); }
    return;
  }
  // offen: Lebenszeichen
  if (millis() - k->lastTx > 30000) sendFrame(*k, 9, "", 0);
  if (millis() - k->lastRx > 95000) { closeConn(*k); outFail("Gegenstelle antwortet nicht mehr"); }
}

#else
static Conn* outConn() { return nullptr; }
static void outLoop() {}
static void outFail(const String&) {}
#endif

// ---------- oeffentlich ----------
inline void begin(const String& devId, const String& pass, RpcFn rpc, FullFn full) {
  devIdP = &devId; passP = &pass; rpcFn = rpc; fullFn = full;
}

inline void loop() {
  for (auto& k : C) {
    if (k.kind == K_FREE) continue;
    if (k.kind == K_OUT && k.st == S_HS) continue;
    if (k.drop || !k.c.connected()) { bool wasOut = k.kind == K_OUT; closeConn(k); if (wasOut) outFail("getrennt"); continue; }
    pump(k);
    if (k.kind == K_IN && millis() - k.lastRx > 150000) closeConn(k, 1001);   // Gegenstelle schweigt (Cloud pingt alle 25 s)
  }
  outLoop();
}

// Verbindung neu aufbauen (nach Ws.SetConfig)
inline void restartOut() {
  Conn* k = outConn();
  if (k) closeConn(*k, 1001);
  outNext = 0; outBackoff = 5000; outErr = String(); outFails = 0;
}

inline bool any() {
  for (auto& k : C) if (k.kind != K_FREE && k.st == S_OPEN && k.ntf) return true;
  return false;
}

// Benachrichtigung (NotifyStatus/NotifyEvent …) an alle, die sie wollen. dst wird je Gegenstelle gesetzt.
inline void notify(JsonDocument& d) {
  for (auto& k : C) {
    if (k.kind == K_FREE || k.st != S_OPEN || !k.ntf || k.drop) continue;
    d["dst"] = k.src.length() ? k.src : String("ws");
    sendDoc(k, d);
  }
}

inline void config(JsonObject o) {
  o["enable"] = outEnable; o["server"] = outServer.length() ? outServer : (const char*)nullptr; o["ssl_ca"] = nullptr;
}

inline void status(JsonObject o) {
  Conn* k = outConn();
  o["connected"] = k && k->st == S_OPEN;
  int n = 0; for (auto& x : C) if (x.kind == K_IN) n++;
  o["clients"] = n; o["max"] = WS_MAX;
  o["in_total"] = stIn; o["out_total"] = stOut; o["frames"] = stFrames;
  if (stAuthFail) o["auth_fail"] = stAuthFail;
  if (outErr.length()) o["err"] = outErr;
}

// Ws.SetConfig: true = uebernommen (Hauptprogramm speichert), sonst err
inline bool setConfig(JsonVariantConst c, String& err) {
#ifdef WS_NO_OUT
  (void)c; err = "Ausgehender WebSocket fehlt auf diesem Gerät (1 MB Flash) – eingehend ws://<IP>/rpc geht";
  return false;
#else
  if (!c.is<JsonObjectConst>()) { err = "config fehlt"; return false; }
  bool en = c["enable"].is<bool>() ? c["enable"].as<bool>() : outEnable;
  String srv = c["server"].is<const char*>() ? String(c["server"].as<const char*>()) : outServer;
  srv.trim();
  if (srv.startsWith("wss://")) { err = "wss:// wird nicht unterstützt – bitte ws:// verwenden"; return false; }
  String h, p; uint16_t port;
  if (en && !parseUrl(srv, h, port, p)) { err = "server muss ws://host[:port]/pfad sein"; return false; }
  bool ch = en != outEnable || srv != outServer;
  outEnable = en; outServer = srv;
  if (ch) restartOut();
  return true;
#endif
}

}  // namespace wsrpc
