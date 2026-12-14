// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// Regeln im Geraet (RiffOS 1.38.0)
// Die Cloud bleibt der Editor: sie uebersetzt einfache Regeln und Zeitplaene in eine feste Tabelle und schickt sie
// mit Rules.Begin / Rules.Add / Rules.Commit (kleine Pakete, passt durch den 2-KB-MQTT-Puffer). Das Geraet fuehrt sie
// selbst aus – auch ohne Cloud, Broker oder Internet.
//
// Ausloeser:  ev  Ereignis (input.single_push, switch.on, cover.stopped …) an Eingang/Kanal c (255 = jeder)
//             tm  Uhrzeit (at = Minute des Tages) oder Sonnenauf-/-untergang (sun rise|set, at = Versatz in min)
//             pw  Leistung von Kanal c ueber/unter v W, mindestens for s
//             val Messwert (Add-on-Fuehler: c 100…102 Temperatur, 200 Feuchte) ueber/unter v, Hysterese hy, for s
// Bedingungen: days (Bit 0 = Montag), win [von, bis] in min – ohne gueltige Uhrzeit laufen solche Regeln nicht.
// Aktionen (bis 8, a[]): RPC-Aufruf {m, p, d (Verzoegerung s)} am eigenen Geraet, an einem anderen RiffOS-Geraet per
// UDP (ip, v "u": signiert mit dem Schluessel der Cloud, quittiert, 3 Versuche) oder an einem Original-Shelly per
// HTTP GET (ip, v "h").
// Nach jedem Ausloesen meldet das Geraet der Cloud „rules:<id> fired“ (Benachrichtigungen, „zuletzt“), Fehler als
// „rules:<id> failed“ mit act/err.
//
// UDP (Port 8268): "PG1" + Typ (Q Anfrage, A Antwort) + HMAC-SHA256 (16 Byte, hex) ueber Typ+JSON + JSON.
//   Anfrage {i: Folgenummer, s: Absender-ID, t: Unixzeit (0 = keine Uhr), m, p}, Antwort {i, s, c: Fehlercode, e}.
//   Nur Schalt-/Rollo-/Lichtbefehle; Wiederholungen werden erkannt und nicht noch einmal ausgefuehrt.
#include <WiFiUdp.h>
#include <bearssl/bearssl_hmac.h>

#ifndef RULES_MAX
#if FLASH_1M
#define RULES_MAX 16
#else
#define RULES_MAX 32
#endif
#endif
#define RL_ACT_MAX 8
#define RL_FILE "/rules.jl"
#define RL_TMP "/rules.tmp"
#define RL_KEY "/rkey"
#define RL_UDP_PORT 8268
#define RL_RTC_BLOCK 100          // RTC-Bloecke 100..103: heute schon gelaufene Zeitregeln (ueberlebt Neustarts)
#define RL_RTC_MAGIC 0x454C5552UL // "RULE"
#define RL_CATCHUP_MIN 10         // verpasste Zeitregel bis 10 min danach nachholen (wie die Cloud)

enum : uint8_t { RT_EV = 1, RT_TIME, RT_POWER, RT_VALUE };
enum : uint8_t { RF_ACTIVE = 1, RF_LT = 2, RF_SUNRISE = 4, RF_SUNSET = 8, RF_LOOP = 16 };

struct LRule {
  uint16_t id = 0;              // Regel-/Zeitplan-Nummer der Cloud (fuer Meldungen)
  uint8_t type = 0, c = 255;    // c: Eingang/Kanal (255 = jeder) bzw. Fuehler
  uint8_t days = 127, flags = 0, nact = 0, burst = 0;
  int16_t at = 0;               // Uhrzeit (min) bzw. Versatz zur Sonne (min)
  int16_t wFrom = -1, wTo = -1; // Zeitfenster (min), -1 = keins
  uint16_t evh = 0, forS = 0;   // Ereignis (Hash des Namens), Mindestdauer (s)
  float thr = 0, hyst = 0;
  uint32_t off = 0;             // Zeile in /rules.jl
  uint32_t since = 0;           // millis, seit die Schwelle erfuellt ist (0 = nicht)
  uint32_t lastMs = 0;          // letzte Ausfuehrung (millis, 0 = nie)
  uint32_t day = 0;             // Zeitregel: Tag der letzten Ausfuehrung (Jahr*1000 + Tag im Jahr)
};
struct RlPending { uint32_t due; uint8_t rule, act; uint16_t gen; };
struct RlUdp { uint32_t seq, due; IPAddress ip; uint8_t tries, rule, act; uint16_t gen; String pkt; };

std::vector<LRule> rl;
std::vector<RlPending> rlPend;     // verzoegerte Aktionen
std::vector<RlUdp> rlUdpQ;         // per UDP gesendet, Quittung steht aus
std::vector<uint8_t> rlFireQ;      // ausgeloeste Regeln – abgearbeitet in rulesLoop, nicht mitten im Schalten
String rlRev, rlErr;
uint16_t rlGen = 0;
float rlLat = NAN, rlLon = NAN;
uint8_t rlKey[32]; bool rlKeyOk = false;
WiFiUDP rlUdp; bool rlUdpUp = false;
uint32_t rlSeq = 0;
uint32_t rlSeen[8]; uint8_t rlSeenI = 0;
struct { uint32_t rx = 0, tx = 0, ack = 0, fail = 0, bad = 0, run = 0; } rlStat;
int16_t rlSunRise = -1, rlSunSet = -1; uint32_t rlSunDay = 0;
String rbRev; int rbN = -1, rbNext = 0;   // laufende Uebertragung

static uint32_t rlFnv(const char* s, uint32_t h = 2166136261UL) { while (*s) { h ^= (uint8_t)*s++; h *= 16777619UL; } return h; }
static uint16_t rlHash(const char* s) { uint32_t h = rlFnv(s); return (uint16_t)(h ^ (h >> 16)); }

// Ereignisname wie in der Cloud (Gen2): input.button_push -> input.single_push …
String rlEvName(const String& ev) {
  if (!ev.startsWith("input.button_")) return ev;
  String e = ev.substring(13);
  if (e == "push") return F("input.single_push");
  if (e == "doublepush") return F("input.double_push");
  if (e == "longpush") return F("input.long_push");
  if (e == "down") return F("input.btn_down");
  if (e == "up") return F("input.btn_up");
  return ev;
}

// ---- Zeit ----
static bool rlNow(struct tm& lt, int& mod, uint32_t& dk) {
  if (!validTime()) return false;
  time_t t = time(nullptr); localtime_r(&t, &lt);
  mod = lt.tm_hour * 60 + lt.tm_min;
  dk = (uint32_t)(lt.tm_year + 1900) * 1000 + lt.tm_yday;
  return true;
}
static uint8_t rlWday(const struct tm& lt) { return 1 << ((lt.tm_wday + 6) % 7); }   // Bit 0 = Montag (wie die Cloud)

// Kleine Winkelfunktionen (Bogenmass) statt libm: spart rund 6 KB Flash (wichtig auf 1-MB-Geraeten),
// Fehler unter 1e-5 – fuer Sonnenzeiten auf die Minute mehr als genug.
static float rlSin(float x) {
  const float P = 3.14159265f;
  x -= 2 * P * (int)(x / (2 * P));
  if (x > P) x -= 2 * P; else if (x < -P) x += 2 * P;
  if (x > P / 2) x = P - x; else if (x < -P / 2) x = -P - x;
  float x2 = x * x;
  return x * (1 - x2 / 6 * (1 - x2 / 20 * (1 - x2 / 42 * (1 - x2 / 72))));
}
static float rlCos(float x) { return rlSin(x + 1.57079633f); }
static float rlAcos(float x) {             // Abramowitz/Stegun 4.4.46
  bool neg = x < 0; x = fabsf(x);
  float r = sqrtf(1 - x) * (1.5707963050f + x * (-0.2145988016f + x * (0.0889789874f + x * (-0.0501743046f + x * (0.0308918810f
            + x * (-0.0170881256f + x * (0.0066700901f + x * -0.0012624911f)))))));
  return neg ? 3.14159265f - r : r;
}

// Sonnenauf-/-untergang in min ab Mitternacht (Ortszeit), NOAA-Naeherung wie die Cloud (engine.sun_times)
void rlSunCalc(const struct tm& lt) {
  rlSunRise = rlSunSet = -1;
  if (isnan(rlLat) || isnan(rlLon)) return;
  float g = 2 * PI / 365 * lt.tm_yday;
  float eqt = 229.18f * (0.000075f + 0.001868f * rlCos(g) - 0.032077f * rlSin(g) - 0.014615f * rlCos(2 * g) - 0.040849f * rlSin(2 * g));
  float decl = 0.006918f - 0.399912f * rlCos(g) + 0.070257f * rlSin(g) - 0.006758f * rlCos(2 * g) + 0.000907f * rlSin(2 * g)
               - 0.002697f * rlCos(3 * g) + 0.00148f * rlSin(3 * g);
  float lr = rlLat * PI / 180;
  float c = rlCos(90.833f * PI / 180) / (rlCos(lr) * rlCos(decl)) - (rlSin(lr) / rlCos(lr)) * (rlSin(decl) / rlCos(decl));
  if (c < -1 || c > 1) return;               // Polartag/-nacht
  float ha = rlAcos(c) * 180 / PI;
  time_t t = time(nullptr); struct tm gt; gmtime_r(&t, &gt);   // Abstand Ortszeit – UTC (kein tm_gmtoff)
  int off = (lt.tm_hour * 60 + lt.tm_min) - (gt.tm_hour * 60 + gt.tm_min);
  if (lt.tm_yday != gt.tm_yday) off += (lt.tm_year > gt.tm_year || (lt.tm_year == gt.tm_year && lt.tm_yday > gt.tm_yday)) ? 1440 : -1440;
  rlSunRise = (int16_t)lroundf(720 - 4 * (rlLon + ha) - eqt + off);
  rlSunSet = (int16_t)lroundf(720 - 4 * (rlLon - ha) - eqt + off);
}
static int rlTimeOf(const LRule& r) {
  int t = r.at;
  if (r.flags & RF_SUNRISE) t = rlSunRise < 0 ? -1 : rlSunRise + r.at;
  else if (r.flags & RF_SUNSET) t = rlSunSet < 0 ? -1 : rlSunSet + r.at;
  return t >= 0 && t < 1440 ? t : -1;
}

// RTC: welche Zeitregeln heute schon liefen (Neustart durch Update/Absturz mitten im Nachholfenster)
struct RlRtc { uint32_t magic, rev, day, mask; };
void rlRtcMark(uint8_t i, uint32_t dk) {
  if (i >= 32) return;
  RlRtc r; ESP.rtcUserMemoryRead(RL_RTC_BLOCK, (uint32_t*)&r, sizeof r);
  uint32_t rh = rlFnv(rlRev.c_str());
  if (r.magic != RL_RTC_MAGIC || r.rev != rh || r.day != dk) { r.magic = RL_RTC_MAGIC; r.rev = rh; r.day = dk; r.mask = 0; }
  r.mask |= 1UL << i;
  ESP.rtcUserMemoryWrite(RL_RTC_BLOCK, (uint32_t*)&r, sizeof r);
}
void rlRtcApply(uint32_t dk) {
  RlRtc r; ESP.rtcUserMemoryRead(RL_RTC_BLOCK, (uint32_t*)&r, sizeof r);
  if (r.magic != RL_RTC_MAGIC || r.rev != rlFnv(rlRev.c_str()) || r.day != dk) return;
  for (size_t i = 0; i < rl.size() && i < 32; i++) if (r.mask & (1UL << i)) rl[i].day = dk;
}

// ---- Messwerte ----
float rlValue(uint8_t c) {
#if HAS_ADDON
  if (c >= 100 && c < 100 + XS_MAX) return exKind ? xst[c - 100].tC : NAN;
  if (c == 200) return exKind == 2 ? xhRh : NAN;
#endif
  (void)c;
  return NAN;
}

bool rlCondOk(const LRule& r) {
  if (r.days == 127 && r.wFrom < 0) return true;
  struct tm lt; int mod; uint32_t dk;
  if (!rlNow(lt, mod, dk)) return false;     // Tage/Zeitfenster ohne Uhrzeit: nicht ausfuehren
  if (!(r.days & rlWday(lt))) return false;
  if (r.wFrom < 0 || r.wTo < 0) return true;
  return r.wFrom <= r.wTo ? (mod >= r.wFrom && mod < r.wTo) : (mod >= r.wFrom || mod < r.wTo);
}

// ---- Meldung an die Cloud (MQTT NotifyEvent, Komponente rules:<id>) ----
void rlNotify(const LRule& r, const char* ev, int act, const String& err) {
  if (err.length()) rlErr = String(r.id) + ": " + err;
  if (!cfg.mqEnable || !mq.connected()) return;
  JsonDocument d;
  d["src"] = devId; d["dst"] = mqPre() + "/events"; d["method"] = "NotifyEvent";
  double ts = validTime() ? (double)time(nullptr) + (millis() % 1000) / 1000.0 : (double)(millis() / 1000);
  d["params"]["ts"] = ts;
  JsonObject e = d["params"]["events"].to<JsonArray>().add<JsonObject>();
  e["component"] = String(F("rules:")) + r.id; e["id"] = r.id; e["event"] = ev; e["ts"] = ts;
  if (act >= 0) e["act"] = act;
  if (err.length()) e["err"] = err;
  mqPub(mqPre() + "/events/rpc", d);
}

void rlFire(uint8_t i) {
  LRule& r = rl[i];
  if (r.flags & RF_LOOP) return;
  uint32_t now = millis();
  r.burst = (r.lastMs && now - r.lastMs < 500) ? r.burst + 1 : 0;
  r.lastMs = now | 1;
  if (r.burst >= 10) {                       // Regeln loesen sich gegenseitig aus: anhalten bis zur naechsten Uebertragung
    r.flags |= RF_LOOP;
    rlNotify(r, "failed", -1, F("Schleife – Regel angehalten"));
    return;
  }
  if (rlFireQ.size() < 8) rlFireQ.push_back(i);
}

// Ereignis aus fireEvent (Taster, Ausgang, Rollo …)
void rulesEvent(const String& ev, int cid) {
  if (rl.empty()) return;
  uint16_t h = rlHash(rlEvName(ev).c_str());
  for (size_t i = 0; i < rl.size(); i++) {
    LRule& r = rl[i];
    if (r.type != RT_EV || r.evh != h || (r.c != 255 && r.c != cid)) continue;
    if (rlCondOk(r)) rlFire(i);
  }
}

// ---- Regeln lesen / pruefen ----
String rlParse(JsonObjectConst o, LRule& r) {
  r.id = o["id"] | 0;
  String t = o["t"] | "";
  r.days = (uint8_t)((o["days"] | 127) & 127);
  if (!r.days) return F("days: kein Wochentag");
  if (o["win"].is<JsonArrayConst>()) {
    int f = o["win"][0] | -1, to = o["win"][1] | -1;
    if (f < 0 || f >= 1440 || to < 0 || to >= 1440) return F("win: [von, bis] in Minuten 0–1439");
    r.wFrom = f; r.wTo = to;
  }
  JsonArrayConst a = o["a"];
  if (!a.size()) return F("Aktion fehlt");
  if (a.size() > RL_ACT_MAX) return F("höchstens 8 Aktionen");
  for (JsonObjectConst x : a) {
    if (!x["m"].is<const char*>()) return F("Aktion ohne Methode (m)");
    if (x["ip"].is<const char*>()) { IPAddress ip; if (!ip.fromString(x["ip"].as<const char*>())) return F("Aktion: ip ungültig"); }
    if (!x["p"].isNull() && !x["p"].is<JsonObjectConst>()) return F("Aktion: p muss ein Objekt sein");
  }
  r.nact = a.size();
  if (t == "ev") {
    const char* e = o["e"] | "";
    if (!*e) return F("Ereignis (e) fehlt");
    r.type = RT_EV; r.evh = rlHash(e);
    r.c = o["c"].is<int>() ? (uint8_t)o["c"].as<int>() : 255;
  } else if (t == "tm") {
    r.type = RT_TIME;
    String s = o["sun"] | "";
    if (s == "rise") r.flags |= RF_SUNRISE;
    else if (s == "set") r.flags |= RF_SUNSET;
    else if (s.length()) return F("sun: rise oder set");
    r.at = o["at"] | 0;
    if (!(r.flags & (RF_SUNRISE | RF_SUNSET)) && (r.at < 0 || r.at >= 1440)) return F("at: Minute des Tages 0–1439");
    if ((r.flags & (RF_SUNRISE | RF_SUNSET)) && (r.at < -720 || r.at > 720)) return F("at: Versatz zur Sonne ±720 min");
  } else if (t == "pw" || t == "val") {
    r.type = t == "pw" ? RT_POWER : RT_VALUE;
    r.c = o["c"] | 0;
    if (strcmp(o["op"] | ">", "<") == 0) r.flags |= RF_LT;
    if (!o["v"].is<float>()) return F("Schwelle (v) fehlt");
    r.thr = o["v"]; r.hyst = fabsf(o["hy"] | 0.0f);
    r.forS = (uint16_t)constrain((long)(o["for"] | 0), 0L, 65535L);
#if HAS_PM
    if (r.type == RT_POWER && r.c >= NCH) return F("Leistung: Kanal gibt es nicht");
#else
    if (r.type == RT_POWER) return F("Gerät misst keine Leistung");
#endif
#if HAS_ADDON
    if (r.type == RT_VALUE && !((r.c >= 100 && r.c < 100 + XS_MAX) || r.c == 200)) return F("Messwert: c 100–102 (Temperatur) oder 200 (Feuchte)");
#else
    if (r.type == RT_VALUE) return F("Gerät hat keine Fühler");
#endif
  } else return String(F("unbekannter Auslöser „")) + t + F("“");
  return "";
}

void rulesLoadKey() {
  rlKeyOk = false;
  File f = LittleFS.open(RL_KEY, "r");
  if (f) { rlKeyOk = f.read(rlKey, 32) == 32; f.close(); }
}

void rulesLoad(bool atBoot) {
  rl.clear(); rl.shrink_to_fit();
  rlPend.clear(); rlFireQ.clear(); rlGen++;
  rlRev = ""; rlLat = rlLon = NAN; rlSunDay = 0;
  File f = LittleFS.open(RL_FILE, "r");
  if (!f) return;
  String line = f.readStringUntil('\n');
  JsonDocument d;
  if (deserializeJson(d, line)) { f.close(); rlErr = F("Regeldatei defekt"); return; }
  rlRev = d["rev"] | "";
  if (d["lat"].is<float>() && d["lon"].is<float>()) { rlLat = d["lat"]; rlLon = d["lon"]; }
  int n = constrain((int)(d["n"] | 0), 0, RULES_MAX);
  rl.reserve(n);
  for (int i = 0; i < n && f.available(); i++) {
    LRule r;
    r.off = f.position();
    line = f.readStringUntil('\n');
    d.clear();
    String e = deserializeJson(d, line) ? String(F("JSON defekt")) : rlParse(d.as<JsonObjectConst>(), r);
    if (e.length()) { r.type = 0; rlErr = String(r.id) + ": " + e; }   // Platz behalten (Reihenfolge = RTC-Bits)
    rl.push_back(r);
  }
  f.close();
  if (atBoot) return;
  // Neue Tabelle im laufenden Betrieb: Zeitregeln, deren Nachholfenster gerade laeuft, gelten als erledigt
  struct tm lt; int mod; uint32_t dk;
  if (!rlNow(lt, mod, dk)) return;
  rlSunCalc(lt); rlSunDay = dk; rlRtcApply(dk);
  for (size_t i = 0; i < rl.size(); i++) {
    int t = rl[i].type == RT_TIME ? rlTimeOf(rl[i]) : -1;
    if (t >= 0 && mod >= t && mod < t + RL_CATCHUP_MIN && rl[i].day != dk) { rl[i].day = dk; rlRtcMark(i, dk); }
  }
}

// ---- Aktionen ----
static String rlMac(char type, const char* body, size_t len) {
  br_hmac_key_context kc; br_hmac_context hc; uint8_t mac[32];
  br_hmac_key_init(&kc, &br_sha256_vtable, rlKey, 32);
  br_hmac_init(&hc, &kc, 16);
  br_hmac_update(&hc, &type, 1);
  br_hmac_update(&hc, body, len);
  br_hmac_out(&hc, mac);
  char hex[33];
  for (int i = 0; i < 16; i++) sprintf(hex + i * 2, "%02x", mac[i]);
  return String(hex);
}
static String rlSeal(char type, const String& body) { return String(F("PG1")) + type + rlMac(type, body.c_str(), body.length()) + body; }
static void rlUdpRaw(const IPAddress& ip, const String& pkt) {
  if (!rlUdpUp) return;
  rlUdp.beginPacket(ip, RL_UDP_PORT); rlUdp.write((const uint8_t*)pkt.c_str(), pkt.length()); rlUdp.endPacket();
}

static String rlUrlEnc(const String& s) {
  String o; char b[4];
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (isalnum((unsigned char)c) || c == '-' || c == '_' || c == '.') o += c;
    else { snprintf(b, sizeof b, "%%%02X", (uint8_t)c); o += b; }
  }
  return o;
}

void rlAct(uint8_t i, uint8_t k, JsonObjectConst x) {
  LRule& r = rl[i];
  const char* m = x["m"] | "";
  const char* ip = x["ip"] | "";
  if (!*ip) {                                // eigenes Geraet
    JsonDocument out; String err;
    if (rpcCall(m, x["p"], out, err, "rule")) rlNotify(r, "failed", k, err);
    return;
  }
  IPAddress a; a.fromString(ip);
  if (strcmp(x["v"] | "u", "h") == 0) {      // Original-Shelly: GET /rpc/<Methode>?id=0&on=true
    String u = String(F("http://")) + ip + "/rpc/" + m;
    char sep = '?';
    for (JsonPairConst kv : x["p"].as<JsonObjectConst>()) {
      String v; serializeJson(kv.value(), v);
      u += sep; u += kv.key().c_str(); u += '='; u += rlUrlEnc(v); sep = '&';
    }
    if (httpQueue.size() < 12) httpQueue.push_back(u);
    else rlNotify(r, "failed", k, F("HTTP-Warteschlange voll"));
    return;
  }
  if (!rlKeyOk || !rlUdpUp) { rlNotify(r, "failed", k, rlKeyOk ? F("UDP nicht bereit") : F("kein Schlüssel")); return; }
  uint32_t seq = ++rlSeq;
  String ps; serializeJson(x["p"], ps);
  if (!ps.length() || ps == "null") ps = "{}";
  String body = String(F("{\"i\":")) + seq + F(",\"s\":\"") + devId + F("\",\"t\":") + (validTime() ? (uint32_t)time(nullptr) : 0) +
                F(",\"m\":\"") + m + F("\",\"p\":") + ps + '}';
  RlUdp u; u.seq = seq; u.ip = a; u.tries = 1; u.rule = i; u.act = k; u.gen = rlGen; u.pkt = rlSeal('Q', body);
  u.due = millis() + 250;
  rlUdpRaw(a, u.pkt);
  rlStat.tx++;
  if (rlUdpQ.size() < 8) rlUdpQ.push_back(u);
}

// Regel ausfuehren (act < 0: alle Aktionen, verzoegerte vormerken) bzw. eine vorgemerkte Aktion
void rlRun(uint8_t i, int act = -1) {
  File f = LittleFS.open(RL_FILE, "r");
  if (!f) return;
  f.seek(rl[i].off);
  String line = f.readStringUntil('\n');
  f.close();
  JsonDocument d;
  if (deserializeJson(d, line)) return;
  JsonArrayConst a = d["a"];
  if (act >= 0) { if (act < (int)a.size()) rlAct(i, act, a[act].as<JsonObjectConst>()); return; }
  rlStat.run++;
  rlNotify(rl[i], "fired", -1, "");
  uint8_t k = 0;
  for (JsonObjectConst x : a) {
    float dl = x["d"] | 0.0f;
    if (dl > 0) {
      if (rlPend.size() < 16) rlPend.push_back({millis() + (uint32_t)(dl * 1000), i, k, rlGen});
      else rlNotify(rl[i], "failed", k, F("zu viele verzögerte Aktionen"));
    } else rlAct(i, k, x);
    k++;
  }
}

// ---- UDP empfangen ----
static bool rlUdpAllowed(const String& m) {
  // Schalt-, Licht- und Rollobefehle (eine Zeichenkette im Flash, durch | getrennt)
  static const char OK[] PROGMEM = "|switch.set|switch.toggle|light.set|light.toggle|cct.set|cct.toggle|rgbw.set|rgbw.toggle"
                                   "|cover.open|cover.close|cover.stop|cover.gotoposition|";
  String k = "|" + m + "|";
  char b[sizeof OK];
  strcpy_P(b, OK);
  return strstr(b, k.c_str()) != nullptr;
}
static void rlUdpAnswer(const IPAddress& ip, uint16_t port, uint32_t seq, int code, const String& err) {
  JsonDocument a; a["i"] = seq; a["s"] = devId; a["c"] = code;
  if (err.length()) a["e"] = err;
  String body; serializeJson(a, body);
  String pkt = rlSeal('A', body);
  rlUdp.beginPacket(ip, port); rlUdp.write((const uint8_t*)pkt.c_str(), pkt.length()); rlUdp.endPacket();
}
bool rlUdpPoll() {
  int len = rlUdp.parsePacket();
  if (len <= 0) return false;
  char buf[601];
  if (len > 600) { rlUdp.flush(); rlStat.bad++; return true; }
  int n = rlUdp.read(buf, 600); buf[n < 0 ? 0 : n] = 0;
  IPAddress from = rlUdp.remoteIP(); uint16_t port = rlUdp.remotePort();
  if (n < 36 || memcmp(buf, "PG1", 3) || (buf[3] != 'Q' && buf[3] != 'A')) { rlStat.bad++; return true; }
  String mac = rlMac(buf[3], buf + 36, n - 36);
  uint8_t diff = 0;
  for (int i = 0; i < 32; i++) diff |= (uint8_t)(mac[i] ^ buf[4 + i]);
  if (diff) { rlStat.bad++; return true; }
  JsonDocument d;
  if (deserializeJson(d, (uint8_t*)buf + 36, n - 36)) { rlStat.bad++; return true; }
  uint32_t seq = d["i"] | 0;
  if (buf[3] == 'A') {                       // Quittung
    for (size_t j = 0; j < rlUdpQ.size(); j++) {
      RlUdp& u = rlUdpQ[j];
      if (u.seq != seq || u.ip != from) continue;
      int c = d["c"] | 0;
      if (c) { rlStat.fail++; if (u.gen == rlGen && u.rule < rl.size()) rlNotify(rl[u.rule], "failed", u.act, String(d["s"] | "?") + ": " + (d["e"] | "Fehler")); }
      else rlStat.ack++;
      rlUdpQ.erase(rlUdpQ.begin() + j);
      break;
    }
    return true;
  }
  uint32_t t = d["t"] | 0;
  if (t && validTime() && labs((long)time(nullptr) - (long)t) > 120) { rlStat.bad++; rlUdpAnswer(from, port, seq, 401, F("Zeit weicht ab")); return true; }
  uint32_t key = rlFnv(d["s"] | "") ^ seq;
  for (auto s : rlSeen) if (s == key) { rlUdpAnswer(from, port, seq, 0, ""); return true; }   // Wiederholung: nur quittieren
  rlSeen[rlSeenI++ % 8] = key;
  String m = d["m"] | "";
  m.toLowerCase();
  rlStat.rx++;
  if (!rlUdpAllowed(m)) { rlUdpAnswer(from, port, seq, 403, String(F("nicht erlaubt: ")) + m); return true; }
  JsonDocument out; String err;
  int code = rpcCall(m, d["p"], out, err, "udp");
  rlUdpAnswer(from, port, seq, code, err);
  return true;
}

// ---- Schwellen und Uhrzeiten (alle 500 ms) ----
void rlThresholds() {
  uint32_t now = millis();
  for (size_t i = 0; i < rl.size(); i++) {
    LRule& r = rl[i];
    if (r.type != RT_POWER && r.type != RT_VALUE) continue;
    float v = NAN;
#if HAS_PM
    if (r.type == RT_POWER && r.c < NCH) v = CH[r.c].apower;
#endif
    if (r.type == RT_VALUE) v = rlValue(r.c);
    if (isnan(v)) { r.since = 0; continue; }
    bool lt = r.flags & RF_LT;
    bool cond = lt ? v < r.thr : v > r.thr;
    bool back = r.type == RT_POWER ? !cond : (lt ? v >= r.thr + r.hyst : v <= r.thr - r.hyst);
    if (cond) {
      if (!r.since) r.since = now | 1;
      if (!(r.flags & RF_ACTIVE) && now - r.since >= (uint32_t)r.forS * 1000) {
        r.flags |= RF_ACTIVE;                // wie die Cloud: auch ausserhalb des Zeitfensters „verbraucht“
        if (rlCondOk(r)) rlFire(i);
      }
    } else {
      r.since = 0;
      if (back) r.flags &= ~RF_ACTIVE;
    }
  }
}

void rlTimes() {
  struct tm lt; int mod; uint32_t dk;
  if (!rlNow(lt, mod, dk)) return;
  if (rlSunDay != dk) { rlSunCalc(lt); rlSunDay = dk; rlRtcApply(dk); }
  for (size_t i = 0; i < rl.size(); i++) {
    LRule& r = rl[i];
    if (r.type != RT_TIME || r.day == dk || !(r.days & rlWday(lt))) continue;
    int t = rlTimeOf(r);
    if (t < 0 || mod < t || mod >= t + RL_CATCHUP_MIN) continue;
    r.day = dk; rlRtcMark(i, dk);
    if (rlCondOk(r)) rlFire(i);
  }
}

void rulesBegin() {
  rlSeq = RANDOM_REG32 & 0x7fffffff;           // nach Neustart nicht wieder bei 1 (Empfaenger kennt die alten Nummern)
  rulesLoadKey(); rulesLoad(true);
}

void rulesLoop() {
  if (rlKeyOk && WiFi.status() == WL_CONNECTED) {
    if (!rlUdpUp) rlUdpUp = rlUdp.begin(RL_UDP_PORT);
    for (int k = 0; k < 4 && rlUdpUp && rlUdpPoll(); k++) {}
  }
  while (!rlFireQ.empty()) {
    uint8_t i = rlFireQ.front();
    rlFireQ.erase(rlFireQ.begin());
    if (i < rl.size()) rlRun(i);
  }
  for (size_t j = 0; j < rlPend.size();) {
    if ((int32_t)(millis() - rlPend[j].due) < 0) { j++; continue; }
    RlPending p = rlPend[j];
    rlPend.erase(rlPend.begin() + j);
    if (p.gen == rlGen && p.rule < rl.size()) rlRun(p.rule, p.act);
  }
  for (size_t j = 0; j < rlUdpQ.size();) {
    RlUdp& u = rlUdpQ[j];
    if ((int32_t)(millis() - u.due) < 0) { j++; continue; }
    if (u.tries >= 3) {
      rlStat.fail++;
      if (u.gen == rlGen && u.rule < rl.size()) rlNotify(rl[u.rule], "failed", u.act, String(F("keine Antwort von ")) + u.ip.toString());
      rlUdpQ.erase(rlUdpQ.begin() + j);
      continue;
    }
    rlUdpRaw(u.ip, u.pkt);
    u.tries++; u.due = millis() + 250 * u.tries * 2;
    j++;
  }
  static uint32_t tick = 0;
  if (!rl.empty() && millis() - tick >= 500) { tick = millis(); rlThresholds(); rlTimes(); }
}

// ---- RPC ----
static int rlHexKey(const String& h, uint8_t* out) {
  if (h.length() != 64) return -1;
  for (int i = 0; i < 32; i++) {
    char b[3] = {h[i * 2], h[i * 2 + 1], 0}; char* e;
    out[i] = (uint8_t)strtol(b, &e, 16);
    if (*e) return -1;
  }
  return 0;
}
String rlKeyId() {
  if (!rlKeyOk) return "";
  br_sha256_context c; uint8_t h[32];
  br_sha256_init(&c); br_sha256_update(&c, rlKey, 32); br_sha256_out(&c, h);
  char x[9]; snprintf(x, sizeof x, "%02x%02x%02x%02x", h[0], h[1], h[2], h[3]);
  return x;
}

void rulesInfo(JsonObject o) { o["rules"] = RULES_MAX; o["rules_rev"] = rlRev; }

void mqInfo();
int rulesRpc(const String& m, JsonVariantConst p, JsonDocument& out, String& err) {
  if (!m.startsWith("rules.")) return -1;
  if (m == "rules.begin") {                 // {rev, n, key?: 64 hex ("" = loeschen), lat?, lon?}
    String rev = p["rev"] | "";
    int n = p["n"] | -1;
    if (!rev.length()) ERR(-103, F("rev fehlt"));
    if (n < 0 || n > RULES_MAX) ERR(-103, String(F("n: 0–")) + RULES_MAX + " Regeln");
    if (p["key"].is<const char*>()) {
      String k = p["key"].as<const char*>();
      if (!k.length()) { LittleFS.remove(RL_KEY); rlKeyOk = false; }
      else {
        uint8_t kb[32];
        if (rlHexKey(k, kb)) ERR(-103, F("key: 64 Hex-Zeichen"));
        if (!rlKeyOk || memcmp(kb, rlKey, 32)) {   // nur bei Aenderung schreiben (Flash schonen)
        File f = LittleFS.open(RL_KEY, "w");
        if (!f || f.write(kb, 32) != 32) { if (f) f.close(); ERR(-114, F("Schlüssel nicht gespeichert")); }
        f.close();
        memcpy(rlKey, kb, 32); rlKeyOk = true;
        }
      }
    }
    File f = LittleFS.open(RL_TMP, "w");
    if (!f) ERR(-114, F("Dateisystem voll"));
    JsonDocument h; h["rev"] = rev; h["n"] = n;
    if (p["lat"].is<float>() && p["lon"].is<float>()) { h["lat"] = p["lat"].as<float>(); h["lon"] = p["lon"].as<float>(); }
    String hs; serializeJson(h, hs);
    f.print(hs); f.print('\n'); f.close();
    rbRev = rev; rbN = n; rbNext = 0;
    out["max"] = RULES_MAX;
    return 0;
  }
  if (m == "rules.add") {                   // {i, r: Regel}
    if (rbN < 0) ERR(-114, F("erst Rules.Begin"));
    int i = p["i"] | -1;
    if (i != rbNext || i >= rbN) ERR(-103, String(F("i: erwartet ")) + rbNext);
    LRule r;
    String e = rlParse(p["r"].as<JsonObjectConst>(), r);
    if (e.length()) ERR(-103, String(F("Regel ")) + i + ": " + e);
    File f = LittleFS.open(RL_TMP, "a");
    if (!f) ERR(-114, F("Dateisystem"));
    String line; serializeJson(p["r"], line);
    size_t w = f.print(line); w += f.print('\n'); f.close();
    if (w < 3) ERR(-114, F("Dateisystem voll"));
    rbNext++;
    out["next"] = rbNext;
    return 0;
  }
  if (m == "rules.commit") {                // {rev}
    if (rbN < 0) ERR(-114, F("erst Rules.Begin"));
    if (rbRev != (p["rev"] | "")) ERR(-103, F("rev passt nicht zu Rules.Begin"));
    if (rbNext != rbN) ERR(-103, String(F("erst ")) + rbNext + " von " + rbN + " Regeln");
    LittleFS.remove(RL_FILE);
    if (!LittleFS.rename(RL_TMP, RL_FILE)) ERR(-114, F("Umbenennen fehlgeschlagen"));
    rbN = -1; rlErr = "";
    rulesLoad(false);
    mqInfo();
    out["rev"] = rlRev; out["n"] = rl.size();
    return 0;
  }
  if (m == "rules.clear") {
    LittleFS.remove(RL_FILE); LittleFS.remove(RL_TMP); rbN = -1;
    if (p["key"] | false) { LittleFS.remove(RL_KEY); rlKeyOk = false; }
    rulesLoad(false);
    mqInfo();
    out["rev"] = rlRev;
    return 0;
  }
  if (m == "rules.getstatus") {
    out["rev"] = rlRev; out["n"] = rl.size(); out["max"] = RULES_MAX;
    out["key_id"] = rlKeyId();
    out["time"] = validTime();
    if (!isnan(rlLat)) { out["lat"] = rlLat; out["lon"] = rlLon; }
    char b[8];
    if (rlSunRise >= 0) { snprintf(b, sizeof b, "%02d:%02d", rlSunRise / 60, rlSunRise % 60); out["sunrise"] = b; }
    if (rlSunSet >= 0) { snprintf(b, sizeof b, "%02d:%02d", rlSunSet / 60, rlSunSet % 60); out["sunset"] = b; }
    JsonObject u = out["udp"].to<JsonObject>();
    u["port"] = RL_UDP_PORT; u["up"] = rlUdpUp; u["rx"] = rlStat.rx; u["tx"] = rlStat.tx;
    u["ack"] = rlStat.ack; u["fail"] = rlStat.fail; u["bad"] = rlStat.bad;
    out["runs"] = rlStat.run;
    if (rlErr.length()) out["last_error"] = rlErr;
    JsonArray a = out["rules"].to<JsonArray>();
    for (auto& r : rl) {
      JsonObject x = a.add<JsonObject>();
      x["id"] = r.id;
      x["t"] = r.type == RT_EV ? "ev" : r.type == RT_TIME ? "tm" : r.type == RT_POWER ? "pw" : r.type == RT_VALUE ? "val" : "err";
      if (r.lastMs) x["ago"] = (millis() - r.lastMs) / 1000;
      if (r.flags & RF_ACTIVE) x["active"] = true;
      if (r.flags & RF_LOOP) x["stopped"] = true;
      if (r.type == RT_TIME) { int t = rlTimeOf(r); if (t >= 0) { snprintf(b, sizeof b, "%02d:%02d", (t / 60) % 24, t % 60); x["at"] = b; } }
    }
    return 0;
  }
  if (m == "rules.get") {                   // {i}: gespeicherte Regel Nr. i
    int i = p["i"] | 0;
    if (i < 0 || i >= (int)rl.size()) ERR(-103, String(F("i: 0–")) + ((int)rl.size() - 1));
    File f = LittleFS.open(RL_FILE, "r");
    if (!f) ERR(-114, F("keine Regeln"));
    f.seek(rl[i].off);
    String line = f.readStringUntil('\n'); f.close();
    line.trim();
    out["i"] = i; out["n"] = rl.size(); out["rev"] = rlRev; out["r"] = serialized(line);
    return 0;
  }
  if (m == "rules.run") {                   // {id} oder {i}: jetzt ausfuehren (ohne Bedingungen)
    int i = -1;
    if (p["i"].is<int>()) i = p["i"];
    else for (size_t k = 0; k < rl.size(); k++) if (rl[k].id == (p["id"] | -1)) { i = k; break; }
    if (i < 0 || i >= (int)rl.size() || !rl[i].type) ERR(-103, F("Regel nicht gefunden"));
    rlFireQ.push_back(i);
    out.set(nullptr);
    return 0;
  }
  err = "No handler for " + m;
  return 404;
}
