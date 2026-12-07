// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Gaesteanzeige – Oberflaeche (LVGL 8), Aufbau wie die Gast-App (gast-app/, Querformat):
//   Kopf:   Logo, Haus/Wohnung, "Herzlich willkommen, <Gast>!", Uhr und Datum
//   links:  WLAN mit QR-Code, Name, Passwort, gueltig bis
//   rechts: Wetter in Doese | Pegel Cuxhaven, darunter "Gut zu wissen" (Gaestemappe, 2 Karten je Seite,
//           blaettert selbst, Wischen blaettert, Antippen zeigt die ganze Karte)
//   Antippen Wetter/Pegel: Wetter und Pegelkurve der letzten 48 h. 5x auf die Uhr: Geraeteinfo.
// Alle Funktionen hier laufen im LVGL-Task (Timer/Ereignisse) bzw. unter gastUiLock().
#include "gast.h"
#include "lvgl.h"
#include "assets/gast_assets.h"

#define NAVY    0x14324A
#define NAVY2   0x1D4664
#define SEA     0x2F7A8C
#define SEAHELL 0x7FC0CF
#define SAND    0xF5F0E6
#define SAND2   0xEBE3D3
#define ROT     0xC4513A
#define INK     0x1F2A33
#define MUTED   0x5D6B75
#define PEACH   0xFFD9B8
#define WARN    0xFFB4A2
#define WHITE   0xFFFFFF

static lv_obj_t* scr;
static lv_obj_t *lEyebrow, *lTitle, *lClock, *lDate, *lFoot, *lOffline;
static lv_obj_t *cWlan, *lWTitle, *qr, *imgWLogo, *lWNameL, *lWName, *lWPassL, *lWPass, *lWValid, *lWInfo;
static lv_obj_t *cWx, *imgWx, *lTemp, *lCond, *lWind, *imgH, *lH, *imgM, *lM;
static lv_obj_t *cTide, *lTideBig, *lTideDir, *lT1, *lT2, *lTideNote;
static lv_obj_t *infoBox, *cInfo[2], *lInfoT[2], *lInfoX[2], *dotRow;
static lv_obj_t *ovDetail, *lDetT, *lDetX, *detScroll;
static lv_obj_t *ovWx, *wxL, *chart, *lChMax, *lChMin, *lChNow, *lCh1, *lCh2, *lChNote;
static lv_chart_series_t* chSer;
static lv_obj_t *ovAdmin, *lAdmin;
static lv_obj_t *ovSetup, *lSetupSteps, *qrSetup, *lSetupAp;
static lv_obj_t *ovUpdate;
static lv_obj_t *ovSlide, *imgSlide;
static int slideIdx = -1; static uint32_t slideAt = 0; static String slideSrc;

static uint32_t vW = 0xFFFFFFFF, vH = 0xFFFFFFFF, vM = 0xFFFFFFFF;
static int lastMin = -1, lastDay = -1;
static int page = 0, detIdx = 0;
static uint32_t pageAt = 0;
static std::vector<GCard> cards;                    // Kopie fuer die Anzeige
static uint32_t clockTaps = 0, clockTapAt = 0;
static bool fading = false;

// ======================= Bausteine =======================
static lv_obj_t* box(lv_obj_t* par, int x, int y, int w, int h, uint32_t bg, int radius = 12, int pad = 0) {
  lv_obj_t* o = lv_obj_create(par);
  lv_obj_remove_style_all(o);
  lv_obj_set_pos(o, x, y); lv_obj_set_size(o, w, h);
  lv_obj_set_style_bg_color(o, lv_color_hex(bg), 0); lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
  lv_obj_set_style_radius(o, radius, 0);
  lv_obj_set_style_pad_all(o, pad, 0);
  lv_obj_clear_flag(o, LV_OBJ_FLAG_SCROLLABLE);
  return o;
}

static lv_obj_t* label(lv_obj_t* par, const lv_font_t* f, uint32_t col, int x, int y, int w = 0,
                       lv_label_long_mode_t mode = LV_LABEL_LONG_WRAP) {
  lv_obj_t* l = lv_label_create(par);
  lv_obj_set_style_text_font(l, f, 0);
  lv_obj_set_style_text_color(l, lv_color_hex(col), 0);
  lv_obj_set_pos(l, x, y);
  if (w > 0) { lv_obj_set_width(l, w); lv_label_set_long_mode(l, mode); }
  lv_label_set_text(l, "");
  return l;
}

static void setText(lv_obj_t* l, const String& s) {
  const char* cur = lv_label_get_text(l);
  if (!cur || strcmp(cur, s.c_str())) lv_label_set_text(l, s.c_str());
}

static int textW(const lv_font_t* f, const String& s, int letter = 0) {
  lv_point_t p; lv_txt_get_size(&p, s.c_str(), f, letter, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE); return p.x;
}

// Grossbuchstaben fuer die kleinen Ueberschriften (UTF-8: ä ö ü -> Ä Ö Ü)
static String upper(const String& s) {
  String o; o.reserve(s.length());
  for (size_t i = 0; i < s.length(); i++) {
    uint8_t c = s[i];
    if (c == 0xC3 && i + 1 < s.length()) {
      uint8_t d = s[i + 1];
      if (d == 0xA4 || d == 0xB6 || d == 0xBC) d -= 0x20;
      o += (char)c; o += (char)d; i++;
    } else o += (char)toupper(c);
  }
  return o;
}

static lv_obj_t* eyebrow(lv_obj_t* par, const char* t, uint32_t col = ROT, int x = 0, int y = 0) {
  lv_obj_t* l = label(par, &f_rb11, col, x, y);
  lv_obj_set_style_text_letter_space(l, 1, 0);
  lv_label_set_text(l, upper(t).c_str());
  return l;
}

static lv_obj_t* button(lv_obj_t* par, const char* t, int x, int y, int w, lv_event_cb_t cb, uint32_t bg = NAVY) {
  lv_obj_t* b = box(par, x, y, w, 46, bg, 10);
  lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(b, LV_OPA_80, LV_STATE_PRESSED);
  lv_obj_t* l = label(b, &f_rb16, WHITE, 0, 0);
  lv_label_set_text(l, t);
  lv_obj_center(l);
  lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, nullptr);
  return b;
}

static const lv_img_dsc_t* icon(const String& i, bool big) {
  if (i == "clear-day") return big ? &img_sun_44 : &img_sun_22;
  if (i == "clear-night") return big ? &img_moon_44 : &img_moon_22;
  if (i == "partly-cloudy-day") return big ? &img_partly_44 : &img_partly_22;
  if (i == "rain") return big ? &img_rain_44 : &img_rain_22;
  if (i == "sleet" || i == "hail") return big ? &img_snow_rain_44 : &img_snow_rain_22;
  if (i == "snow") return big ? &img_snow_44 : &img_snow_22;
  if (i == "thunderstorm") return big ? &img_thunder_44 : &img_thunder_22;
  if (i == "wind") return big ? &img_wind_44 : &img_wind_22;
  if (i.length()) return big ? &img_cloud_44 : &img_cloud_22;   // cloudy, partly-cloudy-night, fog
  return nullptr;
}

static void setIcon(lv_obj_t* img, const String& i, bool big) {
  const lv_img_dsc_t* d = icon(i, big);
  if (d) { lv_img_set_src(img, d); lv_obj_clear_flag(img, LV_OBJ_FLAG_HIDDEN); }
  else lv_obj_add_flag(img, LV_OBJ_FLAG_HIDDEN);
}

static String grad(float x) { return isnan(x) ? "–" : String((int)lroundf(x)); }

static String qrEsc(const String& s) {
  String o; for (char c : s) { if (c == '\\' || c == ';' || c == ',' || c == ':' || c == '"') o += '\\'; o += c; } return o;
}

// nur bei Aenderung: lv_obj_clear_flag(HIDDEN) erklaert das Objekt jedes Mal fuer neu zu zeichnen – beim
// bildschirmfuellenden Einrichtungsfenster hiess das 4x pro Sekunde alles neu (ca. 190 ms), das Bild zitterte
static void show(lv_obj_t* o, bool on) {
  if (on == !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN)) return;
  if (on) lv_obj_clear_flag(o, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(o, LV_OBJ_FLAG_HIDDEN);
}
static bool shown(lv_obj_t* o) { return !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN); }

// ======================= Kopf und Fuss =======================
static void renderTitle() {
  gastDataLock();
  String gast = (gastData().wlan.aktiv && gastData().wlan.gast.length()) ? gastData().wlan.gast : "";
  gastDataUnlock();
  String t = gc.title + (gast.length() ? ", " + gast : "") + "!";
  const lv_font_t* f = textW(&f_s28, t) <= 500 ? &f_s28 : &f_s22;
  lv_obj_set_style_text_font(lTitle, f, 0);
  lv_obj_set_y(lTitle, f == &f_s28 ? 30 : 35);
  setText(lTitle, t);
  setText(lEyebrow, upper(gc.eyebrow));
  setText(lFoot, gc.footer);
}

static void renderClock() {
  time_t now = time(nullptr);
  if (!gTimeValid()) { setText(lClock, "--:--"); setText(lDate, ""); return; }
  struct tm lt; localtime_r(&now, &lt);
  char b[8]; strftime(b, sizeof b, "%H:%M", &lt);
  setText(lClock, b);
  setText(lDate, gDatumLang(now));
}

static void renderStatus() {
  String s;
  gastDataLock();
  GastData& d = gastData();
  bool err = (gc.wlanUrl.length() && d.sWlan.err.length()) || d.sHeute.err.length() || d.sMappe.err.length();
  gastDataUnlock();
  if (!gs.staUp) s = "● offline";
  else if (err) s = "● Daten teils nicht aktuell";
  setText(lOffline, s);
}

// ======================= WLAN =======================
static void renderWlan() {
  gastDataLock();
  GWlan w = gastData().wlan;
  gastDataUnlock();
  bool pw = w.ok && w.aktiv && w.pass.length();
  setText(lWTitle, pw ? "Scannen und lossurfen" : "Internet in der Wohnung");
  setText(lWName, w.ssid.length() ? w.ssid : gc.ssid);
  show(qr, pw); show(imgWLogo, !pw);
  show(lWPassL, pw); show(lWPass, pw); show(lWInfo, !pw);
  if (pw) {
    String q = w.qr.length() ? w.qr : "WIFI:T:" + w.sec + ";S:" + qrEsc(w.ssid) + ";P:" + qrEsc(w.pass) + ";;";
    lv_qrcode_update(qr, q.c_str(), q.length());
    const lv_font_t* f = &f_rb20;
    if (textW(f, w.pass) > 220) f = &f_rb16;
    if (textW(f, w.pass) > 220) f = &f_r14;
    lv_obj_set_style_text_font(lWPass, f, 0);
    setText(lWPass, w.pass);
    setText(lWValid, w.abreise.length() ? "Gültig bis " + gDateDe(w.abreise, true) + ", " + (w.bis.length() ? w.bis : String("11:00")) + " Uhr" : "");
  } else {
    String t;
    if (!w.ok || w.fixed) t = "Das Passwort gilt nur für Ihren Aufenthalt und wurde Ihnen von uns mitgeteilt.";
    else if (!w.aktiv && w.ab.length()) t = "Das WLAN ist ab Ihrem Anreisetag um " + w.ab + " Uhr aktiv.";
    else t = "Das WLAN ist während Ihres Aufenthalts aktiv. Das Passwort haben Sie von uns erhalten.";
    setText(lWInfo, t);
    setText(lWValid, "");
  }
}

// ======================= Wetter und Pegel =======================
static String tagZeile(const char* name, const GDay& d) {
  String s = String(name) + " " + grad(d.min) + "–" + grad(d.max) + " °C";
  if (d.regen >= 0) s += " · Regen " + String(d.regen) + " %";
  return s;
}

static void tideLines(const GTide& g, String& a, String& b) {
  a = b = "";
  struct E { const char* n; time_t t; } e[2] = {{"Hochwasser", g.nextHW}, {"Niedrigwasser", g.nextNW}};
  if (e[1].t && (!e[0].t || e[1].t < e[0].t)) std::swap(e[0], e[1]);
  if (e[0].t) a = String(e[0].n) + ": " + gDayWord(e[0].t) + " " + gHHMM(e[0].t);
  if (e[1].t) b = String(e[1].n) + ": " + gDayWord(e[1].t) + " " + gHHMM(e[1].t);
}

static void renderHeute() {
  gastDataLock();
  GWeather w = gastData().wx;
  GTide g; g.ok = gastData().tide.ok; g.steigt = gastData().tide.steigt; g.cm = gastData().tide.cm;
  g.nextHW = gastData().tide.nextHW; g.nextNW = gastData().tide.nextNW;
  bool loaded = gastData().sHeute.at != 0;
  gastDataUnlock();

  if (w.ok) {
    setIcon(imgWx, w.icon, true);
    setText(lTemp, grad(w.temp) + " °C");
    lv_obj_update_layout(lTemp);
    int x = lv_obj_get_x(lTemp) + lv_obj_get_width(lTemp) + 10;
    lv_obj_set_x(lCond, x); lv_obj_set_width(lCond, 220 - x);
    lv_obj_set_x(lWind, x); lv_obj_set_width(lWind, 220 - x);
    setText(lCond, gIconText(w.icon));
    setText(lWind, isnan(w.wind) ? String("") : "Wind " + String(gHimmel(w.dir)) + " " + gBft(w.wind) + " Bft");
    show(imgH, w.heute.ok); show(imgM, w.morgen.ok);
    setIcon(imgH, w.heute.icon, false); setIcon(imgM, w.morgen.icon, false);
    setText(lH, w.heute.ok ? tagZeile("Heute", w.heute) : String(""));
    setText(lM, w.morgen.ok ? tagZeile("Morgen", w.morgen) : String(""));
  } else {
    show(imgWx, false); show(imgH, false); show(imgM, false);
    setText(lTemp, ""); setText(lWind, ""); setText(lM, "");
    lv_obj_set_x(lCond, 0); lv_obj_set_width(lCond, 220);
    setText(lCond, "");
    setText(lH, loaded ? "Wetter gerade nicht verfügbar" : "Wird geladen …");
  }

  if (g.ok) {
    setText(lTideBig, g.steigt ? "Flut" : "Ebbe");
    lv_obj_update_layout(lTideBig);
    lv_obj_set_x(lTideDir, lv_obj_get_width(lTideBig) + 10);
    setText(lTideDir, g.steigt ? "das Wasser steigt ↑" : "das Wasser fällt ↓");
    String a, b; tideLines(g, a, b);
    setText(lT1, a); setText(lT2, b);
    setText(lTideNote, "Zeiten geschätzt, Tidekalender gilt");
  } else {
    setText(lTideBig, ""); setText(lTideDir, ""); setText(lT2, ""); setText(lTideNote, "");
    setText(lT1, loaded ? "Pegel gerade nicht verfügbar" : "Wird geladen …");
  }
}

// ======================= Gut zu wissen =======================
static int pages() { return cards.empty() ? 0 : (int)(cards.size() + 1) / 2; }

static void renderDots() {
  lv_obj_clean(dotRow);
  int n = pages();
  if (n < 2) return;
  for (int i = 0; i < n; i++) {
    lv_obj_t* d = box(dotRow, 0, 0, 8, 8, WHITE, LV_RADIUS_CIRCLE);
    lv_obj_set_style_bg_opa(d, i == page ? LV_OPA_COVER : LV_OPA_30, 0);
    lv_obj_clear_flag(d, LV_OBJ_FLAG_CLICKABLE);
  }
}

static void renderInfo() {
  int n = pages();
  if (page >= n) page = 0;
  for (int k = 0; k < 2; k++) {
    int i = page * 2 + k;
    bool has = i < (int)cards.size();
    show(cInfo[k], has);
    if (has) { setText(lInfoT[k], cards[i].title); setText(lInfoX[k], cards[i].text); }
  }
  renderDots();
}

static void fadeExec(void* o, int32_t v) { lv_obj_set_style_opa((lv_obj_t*)o, (lv_opa_t)v, 0); }
static void fadeInDone(lv_anim_t*) { fading = false; }
static void fadeOutDone(lv_anim_t* a) {
  renderInfo();
  lv_anim_t b; lv_anim_init(&b);
  lv_anim_set_var(&b, a->var); lv_anim_set_exec_cb(&b, fadeExec);
  lv_anim_set_values(&b, LV_OPA_TRANSP, LV_OPA_COVER); lv_anim_set_time(&b, 260);
  lv_anim_set_ready_cb(&b, fadeInDone);
  lv_anim_start(&b);
}

static void gotoPage(int p, bool anim) {
  int n = pages(); if (n == 0) return;
  page = ((p % n) + n) % n; pageAt = millis();
  if (!anim || !gs.level) { renderInfo(); return; }
  if (fading) return;
  fading = true;
  lv_anim_t a; lv_anim_init(&a);
  lv_anim_set_var(&a, infoBox); lv_anim_set_exec_cb(&a, fadeExec);
  lv_anim_set_values(&a, LV_OPA_COVER, LV_OPA_TRANSP); lv_anim_set_time(&a, 220);
  lv_anim_set_ready_cb(&a, fadeOutDone);
  lv_anim_start(&a);
}

// ======================= Overlays =======================
static void closeOverlays() { show(ovDetail, false); show(ovWx, false); show(ovAdmin, false); }

static void renderDetail() {
  if (cards.empty()) return;
  detIdx = ((detIdx % (int)cards.size()) + cards.size()) % cards.size();
  setText(lDetT, cards[detIdx].title);
  setText(lDetX, cards[detIdx].text);
  lv_obj_scroll_to_y(detScroll, 0, LV_ANIM_OFF);
}

static void onInfoClick(lv_event_t* e) {
  if (lv_indev_get_gesture_dir(lv_indev_get_act()) != LV_DIR_NONE) return;
  int k = (int)(intptr_t)lv_event_get_user_data(e);
  detIdx = page * 2 + k; renderDetail(); show(ovDetail, true);
}

static void onInfoGesture(lv_event_t*) {
  lv_dir_t d = lv_indev_get_gesture_dir(lv_indev_get_act());
  if (d == LV_DIR_LEFT) gotoPage(page + 1, true);
  else if (d == LV_DIR_RIGHT) gotoPage(page - 1, true);
  else return;
  lv_indev_wait_release(lv_indev_get_act());
}

static void renderChart() {
  gastDataLock();
  GTide& g = gastData().tide;
  size_t N = g.t.size();
  std::vector<int16_t> v;
  const size_t STEP = 4, P = 144;                   // 5-min-Werte -> 20 min, 48 h
  if (N) for (size_t i = (N > P * STEP ? N - P * STEP : 0); i < N; i += STEP) v.push_back(g.v[i]);
  GTide t; t.ok = g.ok; t.steigt = g.steigt; t.cm = g.cm; t.nextHW = g.nextHW; t.nextNW = g.nextNW;
  gastDataUnlock();
  if (v.size() < 10) {
    show(chart, false); setText(lChNow, "Pegel gerade nicht verfügbar"); setText(lCh1, ""); setText(lCh2, "");
    setText(lChMax, ""); setText(lChMin, ""); return;
  }
  show(chart, true);
  int mn = 10000, mx = -10000;
  for (auto x : v) { mn = min<int>(mn, x); mx = max<int>(mx, x); }
  mn = (mn / 50) * 50; mx = (mx + 49) / 50 * 50;
  lv_chart_set_point_count(chart, v.size());
  lv_chart_set_range(chart, LV_CHART_AXIS_PRIMARY_Y, mn, mx);
  for (size_t i = 0; i < v.size(); i++) chSer->y_points[i] = v[i];
  lv_chart_refresh(chart);
  setText(lChMax, String(mx) + " cm"); setText(lChMin, String(mn) + " cm");
  setText(lChNow, "Jetzt " + String(t.cm) + " cm – " + (t.steigt ? "Flut, das Wasser steigt ↑" : "Ebbe, das Wasser fällt ↓"));
  String a, b; tideLines(t, a, b);
  setText(lCh1, a.length() ? "Nächstes " + a : ""); setText(lCh2, b.length() ? "Nächstes " + b : "");
}

static void renderWxDetail() {
  gastDataLock();
  GWeather w = gastData().wx;
  gastDataUnlock();
  lv_obj_clean(wxL);
  if (!w.ok) { lv_label_set_text(label(wxL, &f_r16, INK, 0, 24, 240), "Wetter gerade nicht verfügbar"); return; }
  lv_obj_t* i = lv_img_create(wxL); lv_obj_set_pos(i, 0, 24); setIcon(i, w.icon, true);
  lv_obj_t* t = label(wxL, &f_s36, NAVY, 52, 16); lv_label_set_text(t, (grad(w.temp) + " °C").c_str());
  lv_label_set_text(label(wxL, &f_r19, INK, 0, 76, 250), gIconText(w.icon).c_str());
  if (!isnan(w.wind))
    lv_label_set_text(label(wxL, &f_r16, MUTED, 0, 102, 250),
                      ("Wind " + String(gHimmel(w.dir)) + " " + gBft(w.wind) + " Bft (" + String((int)lroundf(w.wind)) + " km/h)").c_str());
  int y = 146;
  auto tag = [&](const char* n, const GDay& d) {
    if (!d.ok) return;
    lv_obj_t* l = label(wxL, &f_rb16, NAVY, 0, y); lv_label_set_text(l, n);
    lv_obj_t* im = lv_img_create(wxL); lv_obj_set_pos(im, 0, y + 24); setIcon(im, d.icon, false);
    lv_label_set_text(label(wxL, &f_r16, INK, 30, y + 24, 220), (grad(d.min) + " bis " + grad(d.max) + " °C, " + gIconText(d.icon)).c_str());
    String s; if (d.regen >= 0) s = "Regen " + String(d.regen) + " %";
    if (!isnan(d.wind)) s += (s.length() ? " · " : "") + String("Wind bis ") + gBft(d.wind) + " Bft";
    lv_label_set_text(label(wxL, &f_r14, MUTED, 30, y + 46, 220), s.c_str());
    y += 82;
  };
  tag("Heute", w.heute);
  tag("Morgen", w.morgen);
  lv_label_set_text(label(wxL, &f_r12, MUTED, 0, 330, 250), "Deutscher Wetterdienst, Station Cuxhaven");
}

static void renderAdmin() {
  gastDataLock();
  GastData& d = gastData();
  auto st = [&](const char* n, const GSrc& s, bool on) -> String {
    if (!on) return String(n) + ": aus";
    String r = String(n) + ": ";
    if (s.at) r += "vor " + String((millis() - s.at) / 60000) + " min";
    else r += "noch nicht geholt";
    if (s.err.length()) r += " – " + s.err;
    return r;
  };
  String t = String("Pagurus Gästeanzeige ") + gs.ver + "\n" + gs.devId + "\n\n";
  t += gs.staUp ? String("WLAN verbunden, Adresse ") + gs.ip + "\nEinstellungen im Browser: http://" + gs.ip + "\n"
                : String("WLAN nicht verbunden") + (gs.apActive ? String("\nEinrichtung: WLAN ") + gs.apSsid + ", http://192.168.33.1" : "") + "\n";
  t += String("MQTT ") + (gs.mqUp ? "verbunden" : "nicht verbunden") + "\n\n";
  t += st("Gäste-WLAN", d.sWlan, gc.wlanUrl.length()) + "\n";
  t += st("Wetter und Pegel", d.sHeute, gc.heuteUrl.length()) + "\n";
  t += st("Gästemappe", d.sMappe, gc.mappeUrl.length()) + "\n";
  gastDataUnlock();
  t += "Touch: " + gastTouchInfo() + " · Helligkeit " + String(gs.level) + " %";
  setText(lAdmin, t);
}

static void onClose(lv_event_t*) { closeOverlays(); }
static void onDetPrev(lv_event_t*) { detIdx--; renderDetail(); }
static void onDetNext(lv_event_t*) { detIdx++; renderDetail(); }
static void onWxOpen(lv_event_t*) { renderWxDetail(); renderChart(); show(ovWx, true); }
static void onRefresh(lv_event_t*) { gs.refresh = true; closeOverlays(); }
static void onClockTap(lv_event_t*) {
  if (millis() - clockTapAt > 4000) clockTaps = 0;
  clockTapAt = millis();
  if (++clockTaps >= 5) { clockTaps = 0; renderAdmin(); show(ovAdmin, true); }
}
static void onBackdrop(lv_event_t* e) { if (lv_event_get_target(e) == lv_event_get_current_target(e)) closeOverlays(); }

static lv_obj_t* overlay() {
  lv_obj_t* o = box(lv_layer_top(), 0, 0, G_W, G_H, NAVY, 0);
  lv_obj_set_style_bg_opa(o, LV_OPA_70, 0);
  lv_obj_add_flag(o, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(o, onBackdrop, LV_EVENT_CLICKED, nullptr);
  show(o, false);
  return o;
}

// ======================= Aufbau =======================
static void buildMain() {
  scr = lv_scr_act();
  lv_obj_remove_style_all(scr);
  lv_obj_set_style_bg_color(scr, lv_color_hex(NAVY), 0);
  lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
  lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

  // Kopf
  lv_obj_t* logo = lv_img_create(scr); lv_img_set_src(logo, &img_logo_48); lv_obj_set_pos(logo, 20, 18);
  lEyebrow = label(scr, &f_rb11, PEACH, 80, 16, 500, LV_LABEL_LONG_DOT);
  lv_obj_set_style_text_letter_space(lEyebrow, 1, 0);
  lTitle = label(scr, &f_s28, WHITE, 80, 30, 500, LV_LABEL_LONG_DOT);
  lClock = label(scr, &f_rl46, WHITE, 580, 12, 200, LV_LABEL_LONG_CLIP);
  lv_obj_set_style_text_align(lClock, LV_TEXT_ALIGN_RIGHT, 0);
  lv_obj_add_flag(lClock, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_ext_click_area(lClock, 10);
  lv_obj_add_event_cb(lClock, onClockTap, LV_EVENT_CLICKED, nullptr);
  lDate = label(scr, &f_r14, SAND2, 560, 52, 220, LV_LABEL_LONG_CLIP);
  lv_obj_set_style_text_align(lDate, LV_TEXT_ALIGN_RIGHT, 0);

  // WLAN
  cWlan = box(scr, 20, 84, 248, 356, WHITE, 12, 14);
  eyebrow(cWlan, "WLAN");
  lWTitle = label(cWlan, &f_s18, NAVY, 0, 16, 220, LV_LABEL_LONG_DOT);
  qr = lv_qrcode_create(cWlan, 168, lv_color_hex(NAVY), lv_color_hex(WHITE));
  lv_obj_set_pos(qr, 26, 48);
  imgWLogo = lv_img_create(cWlan); lv_img_set_src(imgWLogo, &img_logo_120); lv_obj_set_pos(imgWLogo, 50, 72);
  lWNameL = label(cWlan, &f_r12, MUTED, 0, 224); lv_label_set_text(lWNameL, "WLAN-Name");
  lWName = label(cWlan, &f_rb20, INK, 0, 238, 220, LV_LABEL_LONG_DOT);
  lWPassL = label(cWlan, &f_r12, MUTED, 0, 266); lv_label_set_text(lWPassL, "Passwort");
  lWPass = label(cWlan, &f_rb20, INK, 0, 280, 220, LV_LABEL_LONG_DOT);
  lWValid = label(cWlan, &f_r12, MUTED, 0, 311, 220, LV_LABEL_LONG_DOT);
  lWInfo = label(cWlan, &f_r14, MUTED, 0, 268, 220, LV_LABEL_LONG_WRAP);

  // Wetter
  cWx = box(scr, 280, 84, 244, 134, SAND, 12, 12);
  lv_obj_add_flag(cWx, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(cWx, onWxOpen, LV_EVENT_CLICKED, nullptr);
  eyebrow(cWx, "Wetter in Döse");
  imgWx = lv_img_create(cWx); lv_obj_set_pos(imgWx, 0, 18);
  lTemp = label(cWx, &f_s36, NAVY, 50, 10);
  lCond = label(cWx, &f_r14, INK, 130, 22, 90, LV_LABEL_LONG_DOT);
  lWind = label(cWx, &f_r12, MUTED, 130, 40, 90, LV_LABEL_LONG_DOT);
  imgH = lv_img_create(cWx); lv_obj_set_pos(imgH, 0, 62);
  lH = label(cWx, &f_r14, INK, 26, 64, 194, LV_LABEL_LONG_DOT);
  imgM = lv_img_create(cWx); lv_obj_set_pos(imgM, 0, 86);
  lM = label(cWx, &f_r14, INK, 26, 88, 194, LV_LABEL_LONG_DOT);

  // Pegel
  cTide = box(scr, 536, 84, 244, 134, SAND, 12, 12);
  lv_obj_add_flag(cTide, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(cTide, onWxOpen, LV_EVENT_CLICKED, nullptr);
  eyebrow(cTide, "Pegel Cuxhaven");
  lTideBig = label(cTide, &f_s36, NAVY, 0, 10);
  lTideDir = label(cTide, &f_r14, MUTED, 100, 30, 0);
  lT1 = label(cTide, &f_r14, INK, 0, 58, 220, LV_LABEL_LONG_DOT);
  lT2 = label(cTide, &f_r14, INK, 0, 76, 220, LV_LABEL_LONG_DOT);
  lTideNote = label(cTide, &f_r12, MUTED, 0, 96, 220, LV_LABEL_LONG_DOT);

  // Gut zu wissen
  infoBox = box(scr, 280, 230, 500, 210, NAVY, 0);
  lv_obj_set_style_bg_opa(infoBox, LV_OPA_TRANSP, 0);
  lv_obj_add_event_cb(infoBox, onInfoGesture, LV_EVENT_GESTURE, nullptr);
  for (int k = 0; k < 2; k++) {
    cInfo[k] = box(infoBox, k * 256, 0, 244, 210, SAND2, 12, 14);
    lv_obj_add_flag(cInfo[k], LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(cInfo[k], onInfoClick, LV_EVENT_SHORT_CLICKED, (void*)(intptr_t)k);
    lv_obj_add_event_cb(cInfo[k], onInfoGesture, LV_EVENT_GESTURE, nullptr);
    lv_obj_clear_flag(cInfo[k], LV_OBJ_FLAG_GESTURE_BUBBLE);
    eyebrow(cInfo[k], "Gut zu wissen");
    lInfoT[k] = label(cInfo[k], &f_s22, NAVY, 0, 16, 216, LV_LABEL_LONG_DOT);
    lInfoX[k] = label(cInfo[k], &f_r14, INK, 0, 50, 216, LV_LABEL_LONG_DOT);
    lv_obj_set_height(lInfoX[k], 132);
    lv_obj_set_style_text_line_space(lInfoX[k], 2, 0);
  }
  dotRow = box(scr, 280, 445, 500, 8, NAVY, 0);
  lv_obj_set_style_bg_opa(dotRow, LV_OPA_TRANSP, 0);
  lv_obj_set_flex_flow(dotRow, LV_FLEX_FLOW_ROW);
  lv_obj_set_flex_align(dotRow, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
  lv_obj_set_style_pad_column(dotRow, 7, 0);
  lv_obj_clear_flag(dotRow, LV_OBJ_FLAG_CLICKABLE);

  // Fuss
  lFoot = label(scr, &f_r14, SAND2, 20, 455, 560, LV_LABEL_LONG_DOT);
  lOffline = label(scr, &f_r12, WARN, 580, 457, 200, LV_LABEL_LONG_CLIP);
  lv_obj_set_style_text_align(lOffline, LV_TEXT_ALIGN_RIGHT, 0);
}

static void buildOverlays() {
  // ganze Karte der Gaestemappe
  ovDetail = overlay();
  lv_obj_t* c = box(ovDetail, 50, 28, 700, 424, SAND2, 16, 24);
  eyebrow(c, "Gut zu wissen");
  lDetT = label(c, &f_s28, NAVY, 0, 18, 652, LV_LABEL_LONG_DOT);
  detScroll = box(c, 0, 64, 652, 270, SAND2, 0);
  lv_obj_add_flag(detScroll, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_set_scroll_dir(detScroll, LV_DIR_VER);
  lDetX = label(detScroll, &f_r19, INK, 0, 0, 640, LV_LABEL_LONG_WRAP);
  lv_obj_set_style_text_line_space(lDetX, 5, 0);
  button(c, LV_SYMBOL_LEFT "  zurück", 0, 330, 150, onDetPrev, SEA);
  button(c, "weiter  " LV_SYMBOL_RIGHT, 162, 330, 150, onDetNext, SEA);
  button(c, LV_SYMBOL_CLOSE "  Schließen", 492, 330, 160, onClose);

  // Wetter und Pegel ausfuehrlich
  ovWx = overlay();
  c = box(ovWx, 24, 20, 752, 440, SAND, 16, 20);
  eyebrow(c, "Wetter in Döse");
  wxL = box(c, 0, 0, 260, 360, SAND, 0);
  lv_obj_set_style_bg_opa(wxL, LV_OPA_TRANSP, 0);
  lv_obj_clear_flag(wxL, LV_OBJ_FLAG_CLICKABLE);
  eyebrow(c, "Pegel Cuxhaven-Steubenhöft · letzte 48 Stunden", ROT, 290, 0);
  chart = lv_chart_create(c);
  lv_obj_set_pos(chart, 330, 22); lv_obj_set_size(chart, 380, 196);
  lv_chart_set_type(chart, LV_CHART_TYPE_LINE);
  lv_chart_set_div_line_count(chart, 5, 0);
  lv_obj_set_style_bg_opa(chart, LV_OPA_TRANSP, 0);
  lv_obj_set_style_border_width(chart, 0, 0);
  lv_obj_set_style_pad_all(chart, 0, 0);
  lv_obj_set_style_line_color(chart, lv_color_hex(SAND2), LV_PART_MAIN);
  lv_obj_set_style_line_width(chart, 1, LV_PART_MAIN);
  lv_obj_set_style_line_width(chart, 3, LV_PART_ITEMS);
  lv_obj_set_style_size(chart, 0, LV_PART_INDICATOR);
  lv_obj_clear_flag(chart, LV_OBJ_FLAG_CLICKABLE);
  chSer = lv_chart_add_series(chart, lv_color_hex(SEA), LV_CHART_AXIS_PRIMARY_Y);
  lChMax = label(c, &f_r12, MUTED, 270, 20, 56); lv_obj_set_style_text_align(lChMax, LV_TEXT_ALIGN_RIGHT, 0);
  lChMin = label(c, &f_r12, MUTED, 270, 206, 56); lv_obj_set_style_text_align(lChMin, LV_TEXT_ALIGN_RIGHT, 0);
  lv_obj_t* x0 = label(c, &f_r12, MUTED, 330, 222); lv_label_set_text(x0, "vor 48 h");
  lv_obj_t* x1 = label(c, &f_r12, MUTED, 500, 222); lv_label_set_text(x1, "vor 24 h");
  lv_obj_t* x2 = label(c, &f_r12, MUTED, 650, 222, 60); lv_label_set_text(x2, "jetzt");
  lv_obj_set_style_text_align(x2, LV_TEXT_ALIGN_RIGHT, 0);
  lChNow = label(c, &f_rb16, NAVY, 290, 246, 420, LV_LABEL_LONG_DOT);
  lCh1 = label(c, &f_r16, INK, 290, 272, 420, LV_LABEL_LONG_DOT);
  lCh2 = label(c, &f_r16, INK, 290, 294, 420, LV_LABEL_LONG_DOT);
  lChNote = label(c, &f_r12, MUTED, 290, 320, 420, LV_LABEL_LONG_WRAP);
  lv_label_set_text(lChNote, "Zeiten aus den Messwerten geschätzt – verbindlich ist der Tidekalender des Nordseeheilbads.");
  button(c, LV_SYMBOL_CLOSE "  Schließen", 552, 354, 160, onClose);

  // Geraeteinfo (5x auf die Uhr)
  ovAdmin = overlay();
  c = box(ovAdmin, 110, 40, 580, 400, NAVY2, 16, 22);
  lv_obj_t* t = label(c, &f_s22, WHITE, 0, 0); lv_label_set_text(t, "Gerät");
  lAdmin = label(c, &f_r16, SAND2, 0, 40, 536, LV_LABEL_LONG_WRAP);
  lv_obj_set_style_text_line_space(lAdmin, 3, 0);
  button(c, LV_SYMBOL_REFRESH "  Daten neu laden", 0, 310, 230, onRefresh, SEA);
  button(c, LV_SYMBOL_CLOSE "  Schließen", 376, 310, 160, onClose);

  // Einrichtung (noch kein WLAN eingetragen)
  ovSetup = box(lv_layer_top(), 0, 0, G_W, G_H, NAVY, 0);
  lv_obj_t* lg = lv_img_create(ovSetup); lv_img_set_src(lg, &img_logo_48); lv_obj_set_pos(lg, 40, 36);
  eyebrow(ovSetup, "RiffOS · Pagurus Gästeanzeige", PEACH, 102, 38);
  t = label(ovSetup, &f_s28, WHITE, 102, 52); lv_label_set_text(t, "Einrichtung");
  lSetupSteps = label(ovSetup, &f_r19, SAND2, 40, 120, 440, LV_LABEL_LONG_WRAP);
  lv_obj_set_style_text_line_space(lSetupSteps, 6, 0);
  lv_obj_t* qb = box(ovSetup, 520, 110, 240, 240, WHITE, 14, 0);
  qrSetup = lv_qrcode_create(qb, 200, lv_color_hex(NAVY), lv_color_hex(WHITE));
  lv_obj_center(qrSetup);
  lSetupAp = label(ovSetup, &f_rb16, WHITE, 520, 362, 240, LV_LABEL_LONG_WRAP);
  lv_obj_set_style_text_align(lSetupAp, LV_TEXT_ALIGN_CENTER, 0);
  show(ovSetup, false);

  // Update
  ovUpdate = box(lv_layer_top(), 0, 0, G_W, G_H, NAVY, 0);
  t = label(ovUpdate, &f_s28, WHITE, 0, 180, G_W); lv_obj_set_style_text_align(t, LV_TEXT_ALIGN_CENTER, 0);
  lv_label_set_text(t, "Update wird installiert …");
  t = label(ovUpdate, &f_r19, SAND2, 0, 232, G_W); lv_obj_set_style_text_align(t, LV_TEXT_ALIGN_CENTER, 0);
  lv_label_set_text(t, "Bitte nicht ausschalten. Die Anzeige startet danach neu.");
  show(ovUpdate, false);

  // Diashow: Fotos von der SD-Karte im Vollbild, Antippen beendet sie
  ovSlide = box(lv_layer_top(), 0, 0, G_W, G_H, 0x000000, 0);
  lv_obj_add_flag(ovSlide, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(ovSlide, [](lv_event_t*) { gs.lastTouch = millis(); }, LV_EVENT_PRESSED, nullptr);
  imgSlide = lv_img_create(ovSlide);
  lv_obj_center(imgSlide);
  show(ovSlide, false);
}

static void slideShow(bool on) {
  if (!on) {
    if (shown(ovSlide)) {
      show(ovSlide, false);
      lv_img_set_src(imgSlide, nullptr);
      if (slideSrc.length()) lv_img_cache_invalidate_src(nullptr);   // Speicher des Fotos freigeben
      slideSrc = "";
    }
    return;
  }
  if (shown(ovSlide) && millis() - slideAt < (uint32_t)max(3, gc.slideSec) * 1000) return;
  String src = gastSdFoto(++slideIdx);
  if (!src.length()) { slideShow(false); return; }
  slideAt = millis();
  if (src == slideSrc && shown(ovSlide)) return;
  lv_img_cache_invalidate_src(nullptr);
  slideSrc = src;
  lv_img_set_src(imgSlide, slideSrc.c_str());
  lv_obj_center(imgSlide);
  show(ovSlide, true);
}

static String setupAp;
static void renderSetup() {
  String ap = gs.apSsid;
  if (ap == setupAp) return;
  setupAp = ap;
  String q = "WIFI:T:nopass;S:" + qrEsc(ap) + ";;";
  lv_qrcode_update(qrSetup, q.c_str(), q.length());
  setText(lSetupAp, "WLAN „" + ap + "“");
  setText(lSetupSteps, "1. Mit dem Handy das WLAN „" + ap + "“ verbinden (QR-Code scannen).\n"
                       "2. Die Einrichtungsseite öffnet sich von selbst, sonst http://192.168.33.1 aufrufen.\n"
                       "3. Reiter WLAN: Netz wählen, Passwort eingeben, speichern.\n"
                       "4. Danach im Browser unter der neuen Adresse im Reiter Inhalt die Gäste-WLAN-Schnittstelle eintragen.");
}

// ======================= Zyklus =======================
static void uiTimer(lv_timer_t*) {
  // Update / Einrichtung
  show(ovUpdate, gs.updating);
  bool setup = !gs.hasSsid;
  if (setup) renderSetup();
  show(ovSetup, setup && !gs.updating);

  // Daten
  gastDataLock();
  uint32_t w = gastData().sWlan.ver, h = gastData().sHeute.ver, m = gastData().sMappe.ver;
  bool newCards = m != vM;
  if (newCards) cards = gastData().cards;
  gastDataUnlock();
  if (w != vW || gs.cfgChanged) { vW = w; renderWlan(); renderTitle(); }
  if (h != vH) { vH = h; renderHeute(); if (shown(ovWx)) { renderWxDetail(); renderChart(); } }
  if (newCards || gs.cfgChanged) { vM = m; renderInfo(); }
  gs.cfgChanged = false;

  // Uhr, Tageswechsel
  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  if (lt.tm_min != lastMin) {
    lastMin = lt.tm_min; renderClock(); renderStatus();
    if (lt.tm_yday != lastDay) { lastDay = lt.tm_yday; renderHeute(); renderWlan(); }
    if (shown(ovAdmin)) renderAdmin();
  }

  // Blaettern, Overlays nach 90 s ohne Beruehrung schliessen
  bool ov = shown(ovDetail) || shown(ovWx) || shown(ovAdmin) || shown(ovSetup) || shown(ovUpdate);
  uint32_t idle = millis() - gs.lastTouch;
  slideShow(!ov && !gs.screenOff && gs.fotos > 0 && gc.showSec > 0 && idle > (uint32_t)gc.showSec * 1000);
  if (ov && (idle > 90000 || gs.screenOff)) closeOverlays();
  if (!ov && !shown(ovSlide) && !gs.screenOff && pages() > 1 && idle > 8000 && millis() - pageAt > (uint32_t)max(5, gc.pageSec) * 1000) gotoPage(page + 1, true);
}

void gastUiBegin() {
  buildMain();
  buildOverlays();
  renderTitle(); renderClock(); renderWlan(); renderHeute();
  gastDataLock(); cards = gastData().cards; vM = gastData().sMappe.ver; gastDataUnlock();
  renderInfo(); renderStatus();
  pageAt = millis();
  lv_timer_create(uiTimer, 250, nullptr);
  uiTimer(nullptr);
}
