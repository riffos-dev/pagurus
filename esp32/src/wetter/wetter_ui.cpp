// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Wetterstation – Oberflaeche (LVGL 8, 800x480), aufgebaut wie eine klassische Funk-Wetterstation mit LCD-Ziffern:
//   oben links aussen, oben rechts innen (Temperatur, Feuchte, Tendenz), Mitte Wettersymbol und Luftdruck-Tendenz,
//   unten Uhr mit Sekunden, Wochentag, Datum (5x tippen = Geraeteinfo).
// Alle Funktionen laufen im LVGL-Task (Timer/Ereignisse) bzw. unter gastUiLock().
#include "wetter.h"
#include "lvgl.h"
#include "../musik/assets/musik_fonts.h"
#include "assets/wetter_assets.h"

#define BG      0x05080B
#define FG      0xEEF2F5
#define MUTED   0x93A1AE
#define T_BG    0x0E2A33        // Temperatur: Feld, Ziffern, unbeleuchtete Segmente
#define T_FG    0xFFE27A
#define T_OFF   0x15353F
#define H_BG    0x0A2342        // Feuchte
#define H_FG    0x56C8FF
#define H_OFF   0x102D51
#define C_BG    0x0B2B20        // Uhr
#define C_FG    0x86F7A0
#define C_OFF   0x11382A
#define M_BG    0x0E141B        // Wetter
#define ORANGE  0xFFA766
#define RED     0xD9483B
#define CARD2   0x223140

#define I_WIFI  "\xEF\x87\xAB"
#define I_SYNC  "\xEF\x80\xA1"
#define I_CLOSE "\xEF\x80\x8D"
#define I_WARN  "\xEF\x81\xB1"

struct Arrow { lv_obj_t* l; lv_point_t p[5]; int v; };
struct Side { lv_obj_t *name, *tInt, *tDec, *rh; Arrow tt, rt; };
static Side sOut, sIn;
static lv_obj_t *icon, *lNoWx, *lTxt, *lDay, *lTend, *lHpa, *lHour, *lMin, *lSec, *lWday, *lDate, *lColon, *lNet;
static Arrow aTend;
static lv_obj_t *ovInfo, *lInfo, *ovSetup, *lSetupSteps, *qrSetup, *ovUpdate;
static uint32_t seenVer = 0xFFFFFFFF;
static time_t lastSec = 0;
static int clockTaps = 0; static uint32_t clockTapAt = 0;

// ======================= Bausteine =======================
static lv_obj_t* box(lv_obj_t* par, int x, int y, int w, int h, uint32_t bg, int radius = 14) {
  lv_obj_t* o = lv_obj_create(par);
  lv_obj_remove_style_all(o);
  lv_obj_set_pos(o, x, y); lv_obj_set_size(o, w, h);
  lv_obj_set_style_bg_color(o, lv_color_hex(bg), 0); lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
  lv_obj_set_style_radius(o, radius, 0);
  lv_obj_clear_flag(o, LV_OBJ_FLAG_SCROLLABLE);
  return o;
}
// Text; align bezieht sich auf die Breite w
static lv_obj_t* label(lv_obj_t* par, const lv_font_t* f, uint32_t col, int x, int y, int w = 0,
                       lv_text_align_t align = LV_TEXT_ALIGN_LEFT, bool oneLine = true) {
  lv_obj_t* l = lv_label_create(par);
  lv_obj_set_style_text_font(l, f, 0);
  lv_obj_set_style_text_color(l, lv_color_hex(col), 0);
  lv_obj_set_style_text_align(l, align, 0);
  lv_obj_set_pos(l, x, y);
  if (w > 0) {
    lv_obj_set_width(l, w);
    lv_label_set_long_mode(l, oneLine ? LV_LABEL_LONG_DOT : LV_LABEL_LONG_WRAP);
    if (oneLine) lv_obj_set_height(l, lv_font_get_line_height(f));
  }
  lv_label_set_text(l, "");
  lv_obj_clear_flag(l, LV_OBJ_FLAG_CLICKABLE);
  return l;
}
// LCD-Ziffern: dunkle, unbeleuchtete Segmente dahinter
static lv_obj_t* digits(lv_obj_t* par, const lv_font_t* f, uint32_t on, uint32_t off, const char* ghost, int x, int y, int w,
                        lv_text_align_t align = LV_TEXT_ALIGN_RIGHT) {
  lv_obj_t* g = label(par, f, off, x, y, w, align);
  lv_label_set_long_mode(g, LV_LABEL_LONG_CLIP);
  lv_label_set_text(g, ghost);
  lv_obj_t* l = label(par, f, on, x, y, w, align);
  lv_label_set_long_mode(l, LV_LABEL_LONG_CLIP);
  return l;
}
static void setText(lv_obj_t* l, const char* s) { if (strcmp(lv_label_get_text(l), s)) lv_label_set_text(l, s); }
static void show(lv_obj_t* o, bool on) {
  if (on == !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN)) return;
  if (on) lv_obj_clear_flag(o, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(o, LV_OBJ_FLAG_HIDDEN);
}
static bool shown(lv_obj_t* o) { return !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN); }

// Tendenz-Pfeil 26x26: steigend, gleich, fallend
static void arrowInit(Arrow& a, lv_obj_t* par, int x, int y, uint32_t col) {
  a.l = lv_line_create(par);
  lv_obj_set_pos(a.l, x, y); lv_obj_set_size(a.l, 28, 28);
  lv_obj_set_style_line_color(a.l, lv_color_hex(col), 0);
  lv_obj_set_style_line_width(a.l, 4, 0);
  lv_obj_set_style_line_rounded(a.l, true, 0);
  lv_obj_clear_flag(a.l, LV_OBJ_FLAG_CLICKABLE);
  a.v = W_NONE;
  show(a.l, false);
}
static void arrowSet(Arrow& a, int v) {
  if (v == a.v) return;
  a.v = v;
  show(a.l, v != W_NONE);
  if (v == W_NONE) return;
  static const lv_point_t P[3][5] = {{{5, 5}, {22, 22}, {10, 22}, {22, 22}, {22, 10}},       // fallend
                                     {{3, 14}, {24, 14}, {16, 6}, {24, 14}, {16, 22}},       // gleich
                                     {{5, 22}, {22, 5}, {10, 5}, {22, 5}, {22, 17}}};        // steigend
  memcpy(a.p, P[v + 1], sizeof a.p);
  lv_line_set_points(a.l, a.p, 5);
}

// ======================= Aussen / Innen =======================
static void buildSide(Side& s, int x, const char* title) {
  lv_obj_t* scr = lv_scr_act();
  lv_obj_t* t = box(scr, x, 8, 240, 148, T_BG);
  lv_obj_t* h = label(t, &m_b20, FG, 14, 9);
  lv_label_set_text(h, title);
  s.name = label(t, &m_r18, MUTED, 90, 11, 138, LV_TEXT_ALIGN_RIGHT);
  s.tInt = digits(t, &w_d72, T_FG, T_OFF, "88", 2, 58, 178);
  s.tDec = digits(t, &w_d40, T_FG, T_OFF, "8", 190, 90, 36);
  box(t, 181, 122, 8, 8, T_FG, 1);                            // Komma
  lv_obj_t* c = label(t, &m_b20, T_FG, 192, 60);
  lv_label_set_text(c, "°C");
  arrowInit(s.tt, t, 12, 112, ORANGE);
  lv_obj_t* r = box(scr, x, 164, 240, 100, H_BG);
  lv_obj_t* f = label(r, &m_r18, MUTED, 14, 8);
  lv_label_set_text(f, "Feuchte");
  s.rh = digits(r, &w_d54, H_FG, H_OFF, "88", 40, 35, 146);
  lv_obj_t* p = label(r, &m_b28, H_FG, 194, 60);
  lv_label_set_text(p, "%");
  arrowInit(s.rt, r, 12, 58, ORANGE);
}

static void renderSide(Side& s, const WSide& d, bool fresh, bool name) {
  char b[12];
  setText(s.name, name ? d.n.c_str() : "");
  if (!fresh || isnan(d.t)) { setText(s.tInt, "--"); setText(s.tDec, "-"); }
  else {
    int v = (int)lroundf(d.t * 10), a = abs(v);
    snprintf(b, sizeof b, "%s%d", v < 0 ? "-" : "", a / 10); setText(s.tInt, b);
    snprintf(b, sizeof b, "%d", a % 10); setText(s.tDec, b);
  }
  if (!fresh || d.rh < 0) setText(s.rh, "--");
  else { snprintf(b, sizeof b, "%d", d.rh); setText(s.rh, b); }
  arrowSet(s.tt, fresh ? d.tt : W_NONE); arrowSet(s.rt, fresh ? d.rt : W_NONE);
}

// ======================= Wetter =======================
static void buildWeather() {
  lv_obj_t* m = box(lv_scr_act(), 256, 8, 288, 256, M_BG);
  icon = lv_img_create(m);
  lv_obj_set_pos(icon, 44, 10);
  lNoWx = label(m, &m_r18, MUTED, 14, 70, 260, LV_TEXT_ALIGN_CENTER, false);
  lTxt = label(m, &m_b20, FG, 8, 146, 272, LV_TEXT_ALIGN_CENTER);
  lDay = label(m, &m_r18, MUTED, 4, 173, 280, LV_TEXT_ALIGN_CENTER);
  lv_obj_t* t = box(m, 12, 204, 264, 42, M_BG, 8);
  lv_obj_set_style_border_color(t, lv_color_hex(ORANGE), 0);
  lv_obj_set_style_border_width(t, 2, 0);
  lTend = label(t, &m_b20, ORANGE, 10, 7);
  lv_label_set_text(lTend, "Tendenz");
  lHpa = label(t, &m_r18, ORANGE, 100, 8, 116, LV_TEXT_ALIGN_CENTER);
  arrowInit(aTend, t, 222, 5, ORANGE);
}

static void renderWeather(const WWeather& w, bool fresh, const char* err) {
  static const struct { const char* k; const lv_img_dsc_t* i; } M[] = {
      {"klar", &wi_klar}, {"klar_n", &wi_klar_n}, {"heiter", &wi_heiter}, {"heiter_n", &wi_heiter_n}, {"wolken", &wi_wolken},
      {"nebel", &wi_nebel}, {"regen", &wi_regen}, {"schneeregen", &wi_schneeregen}, {"schnee", &wi_schnee}, {"gewitter", &wi_gewitter}};
  bool ok = w.ok && fresh;
  show(icon, ok); show(lNoWx, !ok);
  if (!ok) {
    setText(lNoWx, err[0] ? err : "Kein Wetter");
    setText(lTxt, ""); setText(lDay, ""); setText(lHpa, "– hPa"); arrowSet(aTend, W_NONE);
    return;
  }
  for (auto& m : M) if (w.sym == m.k && lv_img_get_src(icon) != m.i) lv_img_set_src(icon, m.i);
  setText(lTxt, w.txt.c_str());
  char b[64] = "";
  if (!isnan(w.max) && !isnan(w.min)) {
    int n = snprintf(b, sizeof b, "%ld° bis %ld°", lroundf(w.min), lroundf(w.max));
    if (w.rain >= 0) snprintf(b + n, sizeof b - n, "  ·  Regen %d %%", w.rain);
  }
  setText(lDay, b);
  if (w.hpa) snprintf(b, sizeof b, "%d hPa", w.hpa); else strcpy(b, "– hPa");
  setText(lHpa, b);
  arrowSet(aTend, w.tend);
}

// ======================= Uhr =======================
static void renderInfo();
static void onClock(lv_event_t*) {
  if (millis() - clockTapAt > 1500) clockTaps = 0;
  clockTapAt = millis();
  if (++clockTaps >= 5) { clockTaps = 0; show(ovInfo, true); lv_obj_move_foreground(ovInfo); renderInfo(); }
}

static void buildClock() {
  lv_obj_t* c = box(lv_scr_act(), 8, 272, 784, 200, C_BG);
  lv_obj_add_flag(c, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(c, onClock, LV_EVENT_CLICKED, nullptr);
  lHour = digits(c, &w_d130, C_FG, C_OFF, "88", 6, 35, 214);
  lColon = digits(c, &w_d130, C_FG, C_OFF, ":", 224, 35, 30);
  lMin = digits(c, &w_d130, C_FG, C_OFF, "88", 258, 35, 214);
  lSec = digits(c, &w_d54, C_FG, C_OFF, "88", 490, 111, 96);
  lWday = label(c, &w_t60, C_FG, 640, 35, 130, LV_TEXT_ALIGN_RIGHT);
  lDate = digits(c, &w_d54, C_FG, C_OFF, "88.88", 586, 111, 186);
  lNet = label(c, &m_i40, C_FG, 516, 38);
  lv_label_set_text(lNet, I_WIFI);
}

static void renderClock(time_t now) {
  static const char* WD[] = {"SO", "MO", "DI", "MI", "DO", "FR", "SA"};
  if (!gTimeValid()) { setText(lHour, "--"); setText(lMin, "--"); setText(lSec, "--"); setText(lWday, ""); setText(lDate, "--.--"); return; }
  struct tm lt; localtime_r(&now, &lt);
  char b[16];
  snprintf(b, sizeof b, "%d", lt.tm_hour); setText(lHour, b);
  snprintf(b, sizeof b, "%02d", lt.tm_min); setText(lMin, b);
  snprintf(b, sizeof b, "%02d", lt.tm_sec); setText(lSec, b);
  setText(lWday, WD[lt.tm_wday]);
  snprintf(b, sizeof b, "%02d.%02d", lt.tm_mday, lt.tm_mon + 1); setText(lDate, b);
}

// ======================= Einrichtung, Update, Info =======================
static void onInfoClose(lv_event_t*) { show(ovInfo, false); }
static void onInfoSync(lv_event_t*) { tuerNetRefresh(); }
static void button(lv_obj_t* par, const char* t, int x, int y, int w, int h, lv_event_cb_t cb) {
  lv_obj_t* b = box(par, x, y, w, h, CARD2, 12);
  lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(b, LV_OPA_60, LV_STATE_PRESSED);
  lv_obj_t* l = label(b, &m_b20, FG, 0, 0);
  lv_label_set_text(l, t); lv_obj_center(l);
  lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, nullptr);
}

static void buildOverlays() {
  ovInfo = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovInfo, LV_OBJ_FLAG_CLICKABLE);
  lv_label_set_text(label(ovInfo, &m_b28, FG, 40, 30), "Geräteinfo");
  lInfo = label(ovInfo, &m_r18, FG, 40, 86, 720, LV_TEXT_ALIGN_LEFT, false);
  lv_obj_set_style_text_line_space(lInfo, 6, 0);
  button(ovInfo, I_SYNC "  Cloud neu fragen", 40, 400, 260, 56, onInfoSync);
  button(ovInfo, I_CLOSE "  Schließen", 560, 400, 200, 56, onInfoClose);
  show(ovInfo, false);

  ovSetup = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_label_set_text(label(ovSetup, &m_b28, FG, 40, 40), "Wetterstation einrichten");
  lSetupSteps = label(ovSetup, &m_r18, FG, 40, 100, 460, LV_TEXT_ALIGN_LEFT, false);
  lv_obj_set_style_text_line_space(lSetupSteps, 8, 0);
  qrSetup = lv_qrcode_create(ovSetup, 220, lv_color_hex(0x000000), lv_color_hex(0xFFFFFF));
  lv_obj_set_pos(qrSetup, 530, 110);
  lv_obj_set_style_border_color(qrSetup, lv_color_hex(0xFFFFFF), 0);
  lv_obj_set_style_border_width(qrSetup, 8, 0);
  show(ovSetup, false);

  ovUpdate = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_t* u = label(ovUpdate, &m_b28, FG, 0, 0);
  lv_label_set_text(u, I_SYNC "  Update wird installiert …");
  lv_obj_center(u);
  show(ovUpdate, false);
}

static void renderSetup() {
  String ap = gs.apSsid;
  String s = "1.  Mit dem WLAN „" + ap + "“ verbinden\n      (QR-Code rechts scannen)\n"
             "2.  Im Browser http://192.168.33.1 öffnen\n"
             "3.  WLAN wählen und speichern\n"
             "4.  In der Pagurus Cloud unter Einstellungen /\n      Wandtafeln eine Tafel anlegen und an dieses\n"
             "      Gerät binden";
  setText(lSetupSteps, s.c_str());
  String q = "WIFI:T:nopass;S:" + ap + ";;";
  lv_qrcode_update(qrSetup, q.c_str(), q.length());
}

static void renderInfo() {
  tuerDataLock();
  TuerData& d = tuerData();
  String s = "Gerät: " + String(gs.devId) + "\nFirmware: RiffOS " + String(gs.ver) +
             "\nIP: " + (gs.staUp ? String(gs.ip) : String("kein WLAN")) + (gs.mqUp ? "   MQTT verbunden" : "   MQTT getrennt") +
             "\nCloud: " + tuerDoorUrl() + "\nZustand: " + (d.ok ? "verbunden, Tafel „" + d.panel + "“" : (d.err.length() ? d.err : String("–"))) +
             "\nFühler außen: " + (d.out.n.length() ? d.out.n : String("keiner")) + "\nFühler innen: " + (d.in.n.length() ? d.in.n : String("keiner")) +
             "\nSpeicher: " + String(ESP.getFreeHeap() / 1024) + " KB intern, " + String(ESP.getFreePsram() / 1024) + " KB PSRAM";
  tuerDataUnlock();
  setText(lInfo, s.c_str());
}

// ======================= Takt =======================
static void renderData() {
  tuerDataLock();
  TuerData& d = tuerData();
  bool fresh = d.okAt && millis() - d.okAt < 15UL * 60000;      // kurze Aussetzer der Cloud ueberbruecken
  WSide o = d.out, i = d.in; WWeather w = d.wx; String err = d.err; bool ok = d.ok;
  tuerDataUnlock();
  renderSide(sOut, o, fresh, o.wx); renderSide(sIn, i, fresh, true);
  renderWeather(w, fresh, !gs.staUp ? "Kein WLAN" : err.c_str());
  lv_obj_set_style_text_color(lNet, lv_color_hex(!gs.staUp ? RED : ok ? C_FG : ORANGE), 0);
}

static void tick(lv_timer_t*) {
  bool setup = !gs.staUp && (gs.apActive || !gs.hasSsid);
  if (setup != shown(ovSetup)) { show(ovSetup, setup); if (setup) { renderSetup(); lv_obj_move_foreground(ovSetup); } }
  if (gs.updating != shown(ovUpdate)) { show(ovUpdate, gs.updating); if (gs.updating) lv_obj_move_foreground(ovUpdate); }

  struct timeval tv; gettimeofday(&tv, nullptr);
  if (tv.tv_sec != lastSec) { lastSec = tv.tv_sec; renderClock(tv.tv_sec); }
  setText(lColon, tv.tv_usec < 500000 ? ":" : "");

  uint32_t ver; tuerDataLock(); ver = tuerData().ver; tuerDataUnlock();
  static uint32_t dataAt = 0;                                    // auch ohne neue Daten: veraltet, WLAN weg
  if (ver != seenVer || millis() - dataAt > 5000) { seenVer = ver; dataAt = millis(); renderData(); }
  static uint32_t infoAt = 0;
  if (shown(ovInfo) && millis() - infoAt > 1000) { infoAt = millis(); renderInfo(); }
}

// Wird von gastHwBegin() unter gastUiLock() aufgerufen (Name aus der Gaesteanzeige)
void gastUiBegin() {
  lv_obj_t* scr = lv_scr_act();
  lv_obj_set_style_bg_color(scr, lv_color_hex(BG), 0);
  lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
  lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);
  buildSide(sOut, 8, "Außen");
  buildWeather();
  buildSide(sIn, 552, "Innen");
  buildClock();
  buildOverlays();
  renderData();
  renderClock(time(nullptr));
  lv_timer_create(tick, 100, nullptr);
}
