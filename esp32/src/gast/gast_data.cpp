// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Gaesteanzeige: Daten holen (eigener Task auf Kern 0, blockiert die Anzeige nicht).
//   Gaeste-WLAN  gaeste_wlan.py --web  /tv/<token>.json     alle 2 min und zum geplanten Wechsel
//   Wetter+Pegel fewo-elbstrom.de/heute.php                 alle 10 min (Pegel 5-min-Werte, ~48 h)
//   Gaestemappe  fewo-elbstrom.de/gaestemappe/  (Karten)    stuendlich
// Letzter guter Stand von WLAN und Gaestemappe liegt im Flash (NVS "gastc") fuer den Start ohne Netz.
#include "gast.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Preferences.h>
#include <ArduinoJson.h>

static GastData D;
static SemaphoreHandle_t dMtx = nullptr;
void gastDataLock() { xSemaphoreTakeRecursive(dMtx, portMAX_DELAY); }
void gastDataUnlock() { xSemaphoreGiveRecursive(dMtx); }
GastData& gastData() { return D; }

// ======================= Hilfen =======================
bool gTimeValid() { return time(nullptr) > 1735689600; }   // nach 1.1.2025

static int64_t daysFromCivil(int y, unsigned m, unsigned d) {
  y -= m <= 2; const int era = (y >= 0 ? y : y - 399) / 400; const unsigned yoe = (unsigned)(y - era * 400);
  const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1; const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return (int64_t)era * 146097 + (int64_t)doe - 719468;
}
// "2026-12-01T14:31:00+01:00" bzw. "2026-12-03T14:40+01:00" -> Unixzeit
static time_t parseIso(const char* s) {
  if (!s) return 0;
  int Y, M, Dd, h = 0, mi = 0, se = 0; char rest[16] = "";
  int n = sscanf(s, "%d-%d-%dT%d:%d:%d%15s", &Y, &M, &Dd, &h, &mi, &se, rest);
  if (n < 6) { se = 0; n = sscanf(s, "%d-%d-%dT%d:%d%15s", &Y, &M, &Dd, &h, &mi, rest); if (n < 5) return 0; }
  int off = 0;
  if (rest[0] == '+' || rest[0] == '-') { int oh = 0, om = 0; sscanf(rest + 1, "%d:%d", &oh, &om); off = (oh * 60 + om) * 60 * (rest[0] == '-' ? -1 : 1); }
  return (time_t)(daysFromCivil(Y, M, Dd) * 86400 + h * 3600 + mi * 60 + se - off);
}
String gHHMM(time_t t) { struct tm lt; localtime_r(&t, &lt); char b[8]; strftime(b, sizeof b, "%H:%M", &lt); return b; }
static const char* WD_K[] = {"So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"};
String gDayWord(time_t t) {
  struct tm a, b; time_t now = time(nullptr); localtime_r(&t, &a); localtime_r(&now, &b);
  time_t mid = now - (b.tm_hour * 3600 + b.tm_min * 60 + b.tm_sec);
  long dd = (long)((t - mid) / 86400) - (t < mid ? 1 : 0);
  if (dd == 0) return "heute";
  if (dd == 1) return "morgen";
  char buf[16]; snprintf(buf, sizeof buf, "%s %02d.%02d.", WD_K[a.tm_wday], a.tm_mday, a.tm_mon + 1); return buf;
}
String gDatumLang(time_t t) {
  static const char* WD[] = {"Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"};
  static const char* MO[] = {"Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"};
  struct tm lt; localtime_r(&t, &lt);
  return String(WD[lt.tm_wday]) + ", " + lt.tm_mday + ". " + MO[lt.tm_mon];
}
String gDateDe(const String& iso, bool weekday) {
  int y, m, d; if (sscanf(iso.c_str(), "%d-%d-%d", &y, &m, &d) != 3) return "";
  char b[20];
  if (!weekday) { snprintf(b, sizeof b, "%02d.%02d.", d, m); return b; }
  int wd = (int)((daysFromCivil(y, m, d) % 7 + 11) % 7);   // 1.1.1970 war ein Donnerstag
  snprintf(b, sizeof b, "%s., %d.%d.", WD_K[wd], d, m); return b;
}
String gIconText(const String& i) {
  if (i == "clear-day") return "sonnig";
  if (i == "clear-night") return "klar";
  if (i.startsWith("partly-cloudy")) return "teils bewölkt";
  if (i == "cloudy") return "bewölkt";
  if (i == "fog") return "Nebel";
  if (i == "wind") return "windig";
  if (i == "rain") return "Regen";
  if (i == "sleet") return "Schneeregen";
  if (i == "snow") return "Schnee";
  if (i == "hail") return "Hagel";
  if (i == "thunderstorm") return "Gewitter";
  return "";
}
int gBft(float kmh) { static const int g[] = {1, 6, 12, 20, 29, 39, 50, 62, 75, 89, 103, 118}; for (int i = 0; i < 12; i++) if (kmh < g[i]) return i; return 12; }
const char* gHimmel(int gr) { static const char* r[] = {"N", "NO", "O", "SO", "S", "SW", "W", "NW"}; return gr < 0 ? "" : r[((gr + 22) / 45) % 8]; }

static bool openUrl(HTTPClient& http, WiFiClientSecure& sec, WiFiClient& plain, const String& url, int timeout = 15000) {
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setTimeout(timeout); http.setConnectTimeout(8000);
  http.setUserAgent("Pagurus-Gaesteanzeige");
  if (url.startsWith("https")) { sec.setInsecure(); return http.begin(sec, url); }
  return http.begin(plain, url);
}

static String httpErr(int code) {
  if (code > 0) return "HTTP " + String(code);
  return "nicht erreichbar (" + HTTPClient::errorToString(code) + ")";
}

// ======================= Gaeste-WLAN =======================
static bool parseWlan(const String& raw, GWlan& w, String& err) {
  JsonDocument d;
  DeserializationError e = deserializeJson(d, raw);
  if (e) { err = String("Antwort unlesbar: ") + e.c_str(); return false; }
  w = GWlan();
  w.ok = true;
  w.aktiv = d["aktiv"] | false;
  w.ssid = d["ssid"] | "";
  w.pass = d["passwort"] | "";
  w.sec = d["sicherheit"] | "WPA";
  w.qr = d["qr"] | "";
  w.gast = d["gast"] | "";
  w.anreise = d["anreise"] | "";
  w.abreise = d["abreise"] | "";
  w.ab = d["wlan_ab"] | "";
  w.bis = d["wlan_bis"] | "";
  w.naechsteAnreise = d["naechste_anreise"] | "";
  w.wechsel = d["naechster_wechsel"] | (int64_t)0;
  if (!w.ssid.length()) w.ssid = gc.ssid;
  return true;
}

static void wlanFixed() {
  GWlan w; w.ok = true; w.fixed = true; w.aktiv = gc.pass.length() > 0; w.ssid = gc.ssid; w.pass = gc.pass;
  w.sec = gc.pass.length() ? "WPA" : "nopass";
  gastDataLock(); D.wlan = w; D.sWlan.ver++; gastDataUnlock();
}

static void wlanFromCache() {
  Preferences p; p.begin("gastc", true); String raw = p.getString("wlan", ""); p.end();
  GWlan w; String err;
  if (!raw.length() || !parseWlan(raw, w, err)) return;
  if (w.wechsel && gTimeValid() && time(nullptr) >= w.wechsel) return;   // Stand veraltet
  w.cached = true;
  gastDataLock(); D.wlan = w; D.sWlan.ver++; gastDataUnlock();
}

static bool fetchWlan() {
  if (!gc.wlanUrl.length()) { wlanFixed(); return true; }
  WiFiClientSecure sec; WiFiClient plain; HTTPClient http;
  String err;
  if (!openUrl(http, sec, plain, gc.wlanUrl)) err = "Adresse ungültig";
  else {
    int code = http.GET();
    if (code != 200) err = httpErr(code);
    else {
      String raw = http.getString();
      GWlan w;
      if (parseWlan(raw, w, err)) {
        // "stand" aendert sich bei jedem Abruf – nur echte Aenderungen in den Flash schreiben
        JsonDocument d; deserializeJson(d, raw); d.remove("stand"); String norm; serializeJson(d, norm);
        Preferences p; p.begin("gastc", false);
        if (p.getString("wlan", "") != norm) p.putString("wlan", norm);
        p.end();
        gastDataLock();
        bool chg = D.wlan.cached || D.wlan.aktiv != w.aktiv || D.wlan.ssid != w.ssid || D.wlan.pass != w.pass || D.wlan.gast != w.gast ||
                   D.wlan.abreise != w.abreise || D.wlan.bis != w.bis || D.wlan.ab != w.ab || D.wlan.naechsteAnreise != w.naechsteAnreise ||
                   D.wlan.qr != w.qr || !D.wlan.ok;
        D.wlan = w; D.sWlan.at = millis(); D.sWlan.err = "";
        if (chg) D.sWlan.ver++;
        gastDataUnlock();
        http.end();
        return true;
      }
    }
    http.end();
  }
  gastDataLock();
  D.sWlan.err = err;
  // ohne Antwort: letzten Stand bis zum geplanten Wechsel behalten
  if (D.wlan.ok && D.wlan.wechsel && gTimeValid() && time(nullptr) >= D.wlan.wechsel) { D.wlan = GWlan(); D.sWlan.ver++; }
  else if (D.wlan.ok && !D.wlan.cached) { D.wlan.cached = true; D.sWlan.ver++; }
  gastDataUnlock();
  return false;
}

// ======================= Wetter und Pegel =======================
static void wetterTag(JsonVariantConst o, GDay& w) {
  if (!o.is<JsonObjectConst>()) return;
  w.ok = true;
  w.min = o["min"].is<float>() ? o["min"].as<float>() : NAN;
  w.max = o["max"].is<float>() ? o["max"].as<float>() : NAN;
  w.wind = o["wind"].is<float>() ? o["wind"].as<float>() : NAN;
  w.regen = o["regen"].is<float>() ? (int)lroundf(o["regen"].as<float>()) : -1;
  w.icon = o["icon"] | "";
}

// wie auswerten() in js/heute.js der Webseite: ±10 min glaetten, Extrema im ±2-h-Fenster,
// naechste Zeiten = letzte beobachtete + n * 12,42 h (auf 5 min gerundet)
void gastTideUpdate(time_t jetzt) {
  GTide& g = D.tide;
  size_t N = g.t.size();
  if (N < 100) { g.ok = false; return; }
  std::vector<float> s(N);
  for (size_t i = 0; i < N; i++) {
    float sum = 0; int n = 0;
    for (int k = i; k >= 0 && g.t[i] - g.t[k] <= 600; k--) { sum += g.v[k]; n++; }
    for (size_t k = i + 1; k < N && g.t[k] - g.t[i] <= 600; k++) { sum += g.v[k]; n++; }
    s[i] = sum / n;
  }
  const time_t F = 120 * 60; time_t lastExt = 0; bool haveExt = false, lastHw = false;
  time_t hw = 0, nw = 0;
  for (size_t i = 0; i < N; i++) {
    if (g.t[i] - g.t[0] < F || g.t[N - 1] - g.t[i] < 30 * 60) continue;
    bool mx = true, mn = true;
    for (int j = i - 1; j >= 0 && g.t[i] - g.t[j] <= F; j--) { if (s[j] > s[i]) mx = false; if (s[j] < s[i]) mn = false; }
    for (size_t j = i + 1; j < N && g.t[j] - g.t[i] <= F; j++) { if (s[j] >= s[i]) mx = false; if (s[j] <= s[i]) mn = false; }
    if ((mx || mn) && (!haveExt || g.t[i] - lastExt > 3 * 3600)) {
      lastExt = g.t[i]; haveExt = true; lastHw = mx;
      if (mx) hw = g.t[i]; else nw = g.t[i];
    }
  }
  (void)lastHw;
  size_t n = N - 1, k30 = n;
  while (k30 > 0 && g.t[n] - g.t[k30] < 30 * 60) k30--;
  const time_t HALB = (time_t)(12.42 * 3600);
  auto naechst = [&](time_t e) -> time_t { if (!e) return 0; time_t x = e; while (x < jetzt) x += HALB; return (x + 150) / 300 * 300; };
  g.steigt = s[n] > s[k30];
  g.cm = g.v[n];
  g.nextHW = naechst(hw); g.nextNW = naechst(nw);
  g.ok = hw || nw;
}

static bool fetchHeute() {
  if (!gc.heuteUrl.length()) return false;
  WiFiClientSecure sec; WiFiClient plain; HTTPClient http;
  String err;
  if (!openUrl(http, sec, plain, gc.heuteUrl)) err = "Adresse ungültig";
  else {
    http.useHTTP10(true);
    int code = http.GET();
    if (code != 200) err = httpErr(code);
    else {
      JsonDocument d;                                  // ~20 KB Antwort, Dokument im PSRAM
      DeserializationError e = deserializeJson(d, http.getStream());
      if (e) err = String("Antwort unlesbar: ") + e.c_str();
      else {
        GWeather wx;
        JsonVariantConst w = d["wetter"];
        if (w["jetzt"].is<JsonObjectConst>()) {
          wx.ok = true;
          wx.temp = w["jetzt"]["temp"].is<float>() ? w["jetzt"]["temp"].as<float>() : NAN;
          wx.wind = w["jetzt"]["wind"].is<float>() ? w["jetzt"]["wind"].as<float>() : NAN;
          wx.dir = w["jetzt"]["richtung"].is<float>() ? (int)w["jetzt"]["richtung"].as<float>() : -1;
          wx.icon = w["jetzt"]["icon"] | "";
          wetterTag(w["heute"], wx.heute);
          wetterTag(w["morgen"], wx.morgen);
        }
        std::vector<time_t> t; std::vector<int16_t> v;
        JsonArrayConst p = d["pegel"];
        t.reserve(p.size()); v.reserve(p.size());
        for (JsonArrayConst x : p) {
          time_t tt = parseIso(x[0]);
          if (tt && x[1].is<float>()) { t.push_back(tt); v.push_back((int16_t)lroundf(x[1].as<float>())); }
        }
        gastDataLock();
        D.wx = wx;
        D.tide.t.swap(t); D.tide.v.swap(v);
        gastTideUpdate(time(nullptr));
        D.sHeute.at = millis(); D.sHeute.err = wx.ok ? "" : "kein Wetter in der Antwort"; D.sHeute.ver++;
        gastDataUnlock();
        http.end();
        return true;
      }
    }
    http.end();
  }
  gastDataLock(); D.sHeute.err = err; gastDataUnlock();
  return false;
}

// ======================= Gaestemappe =======================
static void utf8(String& o, uint32_t cp) {
  if (cp < 0x80) o += (char)cp;
  else if (cp < 0x800) { o += (char)(0xC0 | (cp >> 6)); o += (char)(0x80 | (cp & 0x3F)); }
  else if (cp < 0x10000) { o += (char)(0xE0 | (cp >> 12)); o += (char)(0x80 | ((cp >> 6) & 0x3F)); o += (char)(0x80 | (cp & 0x3F)); }
  else { o += (char)(0xF0 | (cp >> 18)); o += (char)(0x80 | ((cp >> 12) & 0x3F)); o += (char)(0x80 | ((cp >> 6) & 0x3F)); o += (char)(0x80 | (cp & 0x3F)); }
}

static uint32_t entity(const String& e) {
  static const struct { const char* n; uint32_t c; } T[] = {
    {"amp", '&'}, {"lt", '<'}, {"gt", '>'}, {"quot", '"'}, {"apos", '\''}, {"nbsp", ' '}, {"ndash", 0x2013}, {"mdash", 0x2014},
    {"hellip", 0x2026}, {"auml", 0xE4}, {"ouml", 0xF6}, {"uuml", 0xFC}, {"Auml", 0xC4}, {"Ouml", 0xD6}, {"Uuml", 0xDC},
    {"szlig", 0xDF}, {"euro", 0x20AC}, {"bdquo", 0x201E}, {"ldquo", 0x201C}, {"rdquo", 0x201D}, {"lsquo", 0x2018},
    {"rsquo", 0x2019}, {"sbquo", 0x201A}, {"bull", 0x2022}, {"middot", 0xB7}, {"deg", 0xB0}, {"shy", 0}, {"copy", 0xA9}};
  if (e.startsWith("#x") || e.startsWith("#X")) return strtoul(e.c_str() + 2, nullptr, 16);
  if (e.startsWith("#")) return strtoul(e.c_str() + 1, nullptr, 10);
  for (auto& x : T) if (e == x.n) return x.c;
  return 0xFFFFFFFF;
}

// HTML einer Karte -> Text: <br> Zeilenumbruch, <li> "• ", neuer Absatz Leerzeile, Tags weg, Entities aufloesen
static String htmlText(const String& h) {
  String o; o.reserve(h.length());
  bool sp = false;
  auto put = [&](const String& s) { o += s; sp = false; };
  for (size_t i = 0; i < h.length();) {
    char c = h[i];
    if (c == '<') {
      int e = h.indexOf('>', i);
      if (e < 0) break;
      String tag = h.substring(i + 1, e); tag.toLowerCase();
      bool close = tag.startsWith("/");
      String name = tag.substring(close ? 1 : 0);
      int s2 = name.indexOf(' '); if (s2 >= 0) name = name.substring(0, s2);
      if (name.endsWith("/")) name.remove(name.length() - 1);
      if (name == "br") put("\n");
      else if (name == "li" && !close) put("\n• ");
      else if (name == "p" && !close && o.length()) put("\n\n");
      else if ((name == "ul" || name == "ol") && !close && o.length()) put("\n");
      i = e + 1; continue;
    }
    if (c == '&') {
      int e = h.indexOf(';', i);
      if (e > 0 && e - i <= 8) {
        uint32_t cp = entity(h.substring(i + 1, e));
        if (cp != 0xFFFFFFFF) { if (cp == ' ') { if (!sp) { o += ' '; sp = true; } } else if (cp) { utf8(o, cp); sp = false; } i = e + 1; continue; }
      }
    }
    if (c == ' ' || c == '\n' || c == '\r' || c == '\t') { if (!sp) { o += ' '; sp = true; } i++; continue; }
    o += c; sp = false; i++;
  }
  o.replace(" (Karte)", ""); o.replace("(Karte)", "");
  // Zeilen trimmen, mehr als eine Leerzeile zusammenfassen
  String r; int nl = 0; int start = 0;
  while (start <= (int)o.length()) {
    int e = o.indexOf('\n', start); if (e < 0) e = o.length();
    String line = o.substring(start, e); line.trim();
    if (!line.length()) nl++;
    else { if (r.length()) { r += '\n'; if (nl) r += '\n'; } r += line; nl = 0; }
    start = e + 1;
  }
  return r;
}

static std::vector<GCard> parseMappe(const String& html) {
  std::vector<GCard> out;
  int m0 = html.indexOf("<main"), m1 = html.indexOf("</main>", m0 < 0 ? 0 : m0);
  if (m0 < 0) m0 = 0;
  if (m1 < 0) m1 = html.length();
  int pos = m0;
  for (;;) {
    int p = html.indexOf("<div class=\"card\"", pos);
    if (p < 0 || p >= m1) break;
    int gt = html.indexOf('>', p), end = html.indexOf("</div>", gt);
    if (gt < 0 || end < 0) break;
    pos = end + 6;
    String inner = html.substring(gt + 1, end);
    int h0 = inner.indexOf("<h3"); if (h0 < 0) continue;
    int h1 = inner.indexOf('>', h0), h2 = inner.indexOf("</h3>", h1); if (h1 < 0 || h2 < 0) continue;
    GCard k; k.title = htmlText(inner.substring(h1 + 1, h2)); k.text = htmlText(inner.substring(h2 + 5));
    if (!k.title.length() || !k.text.length()) continue;
    String lt = k.title; lt.toLowerCase();
    if (lt.indexOf("wlan") >= 0 || lt.indexOf("wetter") >= 0 || lt.indexOf("ebbe") >= 0 || lt.indexOf("flut") >= 0) continue;
    out.push_back(k);
  }
  return out;
}

// Stand der Gaestemappe vom 03.12.2026 – nur bis zum ersten erfolgreichen Abruf sichtbar (wie die Gast-App)
static void mappeStandard() {
  D.cards = {
    {"An- & Abreise", "Die Wohnung steht Ihnen am Anreisetag ab 14:00 Uhr zur Verfügung. Am Abreisetag bitten wir Sie, die Wohnung bis 10:00 Uhr zu räumen. Die Endreinigung ist inklusive."},
    {"Hausregeln", "Die Wohnung ist allergikerfreundlich – bitte rauchen Sie nicht in der Wohnung. Haustiere sind nicht erlaubt."},
    {"Müll", "Bitte trennen Sie Restmüll, Bio, Verpackungen und Papier. Die Müllboxen stehen am Haus und lassen sich mit Ihrem Schlüssel öffnen. Glas bringen Sie zum Glascontainer bei der Kugelbake, etwa 150 m entfernt."},
    {"Im Notfall", "• 112 – Notruf, Feuerwehr, Rettungsdienst\n• 110 – Polizei\n• 116 117 – ärztlicher Bereitschaftsdienst\n• 04721 46877 – Rettungsstation Kugelbake/Döse (Watt)"},
    {"Ihre Gastgeber", "Gerti und Bernd Koch\nTelefon: 06036 2802\nMobil: 0171 5126951\nE-Mail: buchung@fewo-elbstrom.de"},
  };
}

static String cardsJson(const std::vector<GCard>& v) {
  JsonDocument d; JsonArray a = d.to<JsonArray>();
  for (auto& k : v) { JsonArray x = a.add<JsonArray>(); x.add(k.title); x.add(k.text); }
  String s; serializeJson(d, s); return s;
}

static void mappeFromCache() {
  Preferences p; p.begin("gastc", true);
  size_t n = p.getBytesLength("mappe");
  String s;
  if (n > 0 && n < 60000) { std::vector<char> b(n + 1, 0); p.getBytes("mappe", b.data(), n); s = b.data(); }
  p.end();
  JsonDocument d;
  if (!s.length() || deserializeJson(d, s)) return;
  std::vector<GCard> v;
  for (JsonArrayConst x : d.as<JsonArrayConst>()) v.push_back({x[0] | "", x[1] | ""});
  if (v.empty()) return;
  gastDataLock(); D.cards = v; D.sMappe.ver++; gastDataUnlock();
}

static bool fetchMappe() {
  if (!gc.mappeUrl.length()) return false;
  WiFiClientSecure sec; WiFiClient plain; HTTPClient http;
  String err;
  if (!openUrl(http, sec, plain, gc.mappeUrl)) err = "Adresse ungültig";
  else {
    int code = http.GET();
    if (code != 200) err = httpErr(code);
    else {
      int len = http.getSize();
      if (len > 300000) err = "Seite zu groß";
      else {
        String html = http.getString();
        std::vector<GCard> v = parseMappe(html);
        if (v.empty()) err = "keine Karten gefunden";
        else {
          String js = cardsJson(v);
          Preferences p; p.begin("gastc", false);
          size_t n = p.getBytesLength("mappe");
          bool same = false;
          if (n == js.length()) { std::vector<char> b(n + 1, 0); p.getBytes("mappe", b.data(), n); same = js == b.data(); }
          if (!same) p.putBytes("mappe", js.c_str(), js.length());
          p.end();
          gastDataLock();
          bool chg = !D.cardsNet || cardsJson(D.cards) != js;
          D.cards = v; D.cardsNet = true; D.sMappe.at = millis(); D.sMappe.err = "";
          if (chg) D.sMappe.ver++;
          gastDataUnlock();
          http.end();
          return true;
        }
      }
    }
    http.end();
  }
  gastDataLock(); D.sMappe.err = err; gastDataUnlock();
  return false;
}

// ======================= Task =======================
static void dataTask(void*) {
  uint32_t nextW = 0, nextH = 0, nextM = 0, failW = 0, failH = 0, failM = 0;
  uint32_t lastTide = 0;
  time_t wechDone = 0;
  bool wasUp = false;
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(300));
    bool up = gs.staUp;
    if (!up || gs.updating) { wasUp = false; continue; }
    uint32_t now = millis();
    if (!wasUp) { wasUp = true; nextW = nextH = nextM = now + 1500; }   // frisch verbunden: gleich holen
    if (gs.refresh) { gs.refresh = false; nextW = nextH = nextM = now; }
    // geplanter WLAN-Wechsel (Anreise/Abreise) nicht verpassen
    gastDataLock();
    time_t wech = D.wlan.wechsel;
    gastDataUnlock();
    if (wech && wech != wechDone && gTimeValid() && time(nullptr) >= wech + 20) { wechDone = wech; nextW = now; }

    if ((int32_t)(now - nextW) >= 0) {
      bool ok = fetchWlan(); failW = ok ? 0 : failW + 1;
      nextW = millis() + (ok ? 120000UL : min<uint32_t>(30000UL * failW, 300000UL));
    }
    if ((int32_t)(now - nextH) >= 0) {
      bool ok = fetchHeute(); failH = ok ? 0 : failH + 1;
      nextH = millis() + (ok ? 600000UL : min<uint32_t>(60000UL * failH, 600000UL));
    }
    if ((int32_t)(now - nextM) >= 0) {
      bool ok = fetchMappe(); failM = ok ? 0 : failM + 1;
      nextM = millis() + (ok ? 3600000UL : min<uint32_t>(120000UL * failM, 1800000UL));
    }
    if (millis() - lastTide > 60000) {                 // naechste Zeiten ohne neuen Abruf weiterrechnen
      lastTide = millis();
      gastDataLock();
      if (D.tide.ok) { time_t a = D.tide.nextHW, b = D.tide.nextNW; gastTideUpdate(time(nullptr)); if (a != D.tide.nextHW || b != D.tide.nextNW) D.sHeute.ver++; }
      gastDataUnlock();
    }
  }
}

void gastDataBegin() {
  dMtx = xSemaphoreCreateRecursiveMutex();
  mappeStandard();
  mappeFromCache();
  if (gc.wlanUrl.length()) wlanFromCache(); else wlanFixed();
  xTaskCreatePinnedToCore(dataTask, "gastdata", 16384, nullptr, 1, nullptr, 0);
}
