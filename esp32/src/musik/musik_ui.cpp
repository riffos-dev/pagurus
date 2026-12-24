// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Musik-Fernbedienung – Oberflaeche (LVGL 8, 800x480, dunkel):
//   oben:     Ziel (Receiver/Tablet, antippen = wechseln), Zustand, Uhr (5x tippen = Geraeteinfo)
//   Jetzt:    Cover, Titel/Kuenstler/Album, Fortschritt, Zurueck/Play-Pause/Weiter, Lautstaerke, Ein/Aus, Eingang
//   Listen:   Favoriten (HEOS), Radio (Senderliste der Tafel), Bibliothek (Navidrome: Zufallsmix, neue Alben,
//             Kuenstler, Alben, Suche), Warteschlange – antippen spielt bzw. oeffnet die naechste Ebene
//   Suche:    eigene Bildschirmtastatur (mit Umlauten)
// Alle Funktionen laufen im LVGL-Task (Timer/Ereignisse) bzw. unter gastUiLock().
#include "musik.h"
#include "lvgl.h"
#include "../gast/assets/gast_assets.h"
#include "assets/musik_fonts.h"

#define BG     0x0B1118
#define CARD   0x16212C
#define CARD2  0x223140
#define FG     0xEEF2F5
#define MUTED  0x93A1AE
#define BLUE   0x2F7FC0
#define GREEN  0x2E9E5B
#define AMBER  0xD29922
#define RED    0xD9483B

#define I_PLAY     "\xEF\x81\x8B"
#define I_PAUSE    "\xEF\x81\x8C"
#define I_STOP     "\xEF\x81\x8D"
#define I_PREV     "\xEF\x81\x88"
#define I_NEXT     "\xEF\x81\x91"
#define I_MUTE     "\xEF\x9A\xA9"
#define I_VOLDN    "\xEF\x80\xA7"
#define I_VOLUP    "\xEF\x80\xA8"
#define I_MUSIC    "\xEF\x80\x81"
#define I_LIST     "\xEF\x80\xBA"
#define I_SEARCH   "\xEF\x80\x82"
#define I_POWER    "\xEF\x80\x91"
#define I_RANDOM   "\xEF\x81\xB4"
#define I_RADIO    "\xEF\x94\x99"
#define I_STAR     "\xEF\x80\x85"
#define I_CD       "\xEF\x94\x9F"
#define I_USER     "\xEF\x80\x87"
#define I_HEADPH   "\xEF\x80\xA5"
#define I_TV       "\xEF\x89\xAC"
#define I_TABLET   "\xEF\x8F\xBA"
#define I_LEFT     "\xEF\x81\x93"
#define I_RIGHT    "\xEF\x81\x94"
#define I_DOWN     "\xEF\x81\xB8"
#define I_CHECK    "\xEF\x80\x8C"
#define I_CLOSE    "\xEF\x80\x8D"
#define I_SYNC     "\xEF\x80\xA1"
#define I_WARN     "\xEF\x81\xB1"
#define I_WIFI     "\xEF\x87\xAB"
#define I_BKSP     "\xEF\x95\x9A"
#define I_PLUS     "\xEF\x81\xA7"
#define I_MINUS    "\xEF\x81\xA8"

#define TOP_H   60
#define NAV_Y   412
#define ROW_H   68

static lv_obj_t* scr;
static lv_obj_t *bTarget, *lTarget, *lStatus, *lClock;
static lv_obj_t *pNow, *pList;
static lv_obj_t* nav[5];
// Jetzt
static lv_obj_t *cBox, *imgCover, *lNoCover, *lSrc, *lTitle, *lArtist, *lAlbum;
static lv_obj_t *progBg, *progFill, *lPos, *lDur, *seekZone;
static bool seekDrag = false;
static lv_obj_t *bPrev, *bPlay, *bNext, *bPower, *bInput, *bMute, *bVolDn, *bVolUp, *volTrack, *volFill, *volKnob, *lVol;
// Liste
static lv_obj_t *bBack, *lListT, *bSearch, *listBox, *lListMsg;
struct Row { lv_obj_t *box = nullptr, *img = nullptr, *ic = nullptr, *t = nullptr, *s = nullptr; lv_img_dsc_t dsc; };
static Row rows[M_LIST_MAX];
static int rowsShown = 0;
// Overlays
static lv_obj_t *ovKb, *lKbText, *ovInfo, *lInfo, *ovSetup, *lSetupSteps, *qrSetup, *ovUpdate, *toast;
static uint32_t toastUntil = 0;

static lv_img_dsc_t cdsc[2]; static int cIdx = 0;
static uint32_t seenVer = 0xFFFFFFFF, seenList = 0, seenAct = 0;
static int lastMin = -1;
static uint32_t clockTaps = 0, clockTapAt = 0;
static int page = 0;                               // 0 Jetzt, 1 Favoriten, 2 Radio, 3 Bibliothek, 4 Warteschlange
struct LS { String k, id, q; };
static std::vector<LS> stack;                      // Listen-Ebenen (Bibliothek → Kuenstler → Album …)
static bool listWant = false;                      // auf Antwort warten
static String kbText;
static bool volDrag = false; static uint32_t volSentAt = 0; static int volShown = -1;
static String curState;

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

static lv_obj_t* label(lv_obj_t* par, const lv_font_t* f, uint32_t col, int x, int y, int w = 0,
                       lv_label_long_mode_t mode = LV_LABEL_LONG_WRAP) {
  lv_obj_t* l = lv_label_create(par);
  lv_obj_set_style_text_font(l, f, 0);
  lv_obj_set_style_text_color(l, lv_color_hex(col), 0);
  lv_obj_set_pos(l, x, y);
  if (w > 0) { lv_obj_set_width(l, w); lv_label_set_long_mode(l, mode); }
  if (w > 0 && mode != LV_LABEL_LONG_WRAP) lv_obj_set_height(l, lv_font_get_line_height(f));
  lv_label_set_text(l, "");
  lv_obj_clear_flag(l, LV_OBJ_FLAG_CLICKABLE);
  return l;
}

static void setText(lv_obj_t* l, const String& s) {
  const char* cur = lv_label_get_text(l);
  if (!cur || strcmp(cur, s.c_str())) lv_label_set_text(l, s.c_str());
}
static void setColor(lv_obj_t* o, uint32_t c) { lv_obj_set_style_text_color(o, lv_color_hex(c), 0); }
static void setBg(lv_obj_t* o, uint32_t c) { lv_obj_set_style_bg_color(o, lv_color_hex(c), 0); }
static void show(lv_obj_t* o, bool on) {
  if (on == !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN)) return;
  if (on) lv_obj_clear_flag(o, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(o, LV_OBJ_FLAG_HIDDEN);
}
static bool shown(lv_obj_t* o) { return !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN); }
static void enable(lv_obj_t* b, bool on) {
  if (on) { lv_obj_clear_state(b, LV_STATE_DISABLED); lv_obj_set_style_opa(b, LV_OPA_COVER, 0); }
  else { lv_obj_add_state(b, LV_STATE_DISABLED); lv_obj_set_style_opa(b, LV_OPA_40, 0); }
}

static lv_obj_t* button(lv_obj_t* par, const char* t, int x, int y, int w, int h, lv_event_cb_t cb, uint32_t bg,
                        const lv_font_t* f = &m_b20, void* ud = nullptr) {
  lv_obj_t* b = box(par, x, y, w, h, bg, 12);
  lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(b, LV_OPA_60, LV_STATE_PRESSED);
  lv_obj_t* l = label(b, f, FG, 0, 0);
  lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
  lv_label_set_text(l, t);
  lv_obj_center(l);
  if (cb) lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, ud);
  return b;
}
static void btnText(lv_obj_t* b, const String& t) { setText(lv_obj_get_child(b, 0), t); lv_obj_center(lv_obj_get_child(b, 0)); }

static void showToast(const String& t, uint32_t col = CARD2, uint32_t ms = 3500) {
  setText(lv_obj_get_child(toast, 0), t);
  setBg(toast, col);
  lv_obj_update_layout(toast);
  lv_obj_align(toast, LV_ALIGN_BOTTOM_MID, 0, -78);
  show(toast, true); lv_obj_move_foreground(toast);
  toastUntil = millis() + ms;
}

static String mmss(int s) { if (s < 0) s = 0; char b[12]; snprintf(b, sizeof b, "%d:%02d", s / 60, s % 60); return b; }

static bool control() { bool c; tuerDataLock(); c = tuerData().control && tuerData().ok; tuerDataUnlock(); return c; }
static bool canAct() {
  if (!control()) { showToast(I_WARN "  Tafel nur zur Anzeige – in der Cloud „Schalten erlaubt“ einschalten", AMBER, 5000); return false; }
  return true;
}

// ======================= Seiten =======================
static void openList(const String& k, const String& id = "", const String& q = "", bool push = true);
static void renderList();

static void setPage(int p) {
  page = p;
  for (int i = 0; i < 5; i++) setBg(nav[i], i == p ? BLUE : CARD);
  show(pNow, p == 0); show(pList, p != 0);
  if (p == 1) { stack.clear(); openList("fav"); }
  else if (p == 2) { stack.clear(); openList("radio"); }
  else if (p == 3) { stack.clear(); openList("lib"); }
  else if (p == 4) { stack.clear(); openList("queue"); }
}
static void onNav(lv_event_t* e) { setPage((int)(intptr_t)lv_event_get_user_data(e)); }

// ======================= Jetzt =======================
static void onPlay(lv_event_t*) { if (canAct()) { musikAct("toggle"); btnText(bPlay, curState == "play" ? I_PLAY : I_PAUSE); } }
static void onPrev(lv_event_t*) { if (canAct()) musikAct("prev"); }
static void onNext(lv_event_t*) { if (canAct()) musikAct("next"); }
static void onPower(lv_event_t*) {
  if (!canAct()) return;
  bool on; tuerDataLock(); on = tuerData().now.power; tuerDataUnlock();
  musikAct("power", on ? "0" : "1", -1, false, true);
}
static void onInput(lv_event_t*) { stack.clear(); show(pNow, false); show(pList, true); for (int i = 0; i < 5; i++) setBg(nav[i], CARD); page = 5; openList("inputs"); }
static void onMute(lv_event_t*) {
  if (!canAct()) return;
  bool m; tuerDataLock(); m = tuerData().now.mute; tuerDataUnlock();
  musikAct("mute", m ? "0" : "1", -1, false, true);
}
static void onVolDn(lv_event_t*) { if (canAct()) { musikAct("step", "-1", -1, false, true); volSentAt = millis(); } }
static void onVolUp(lv_event_t*) { if (canAct()) { musikAct("step", "1", -1, false, true); volSentAt = millis(); } }
static void onTitle(lv_event_t*) {
  int n; tuerDataLock(); n = tuerData().now.n; tuerDataUnlock();
  if (n > 0) setPage(4);
}
static void onTarget(lv_event_t*) { stack.clear(); show(pNow, false); show(pList, true); for (int i = 0; i < 5; i++) setBg(nav[i], CARD); page = 6; openList("targets"); }

static int volMax() { int m; tuerDataLock(); m = tuerData().now.vmax; tuerDataUnlock(); return max(1, m); }
static void volDraw(int v) {
  int w = lv_obj_get_width(volTrack), vm = volMax();
  v = constrain(v, 0, vm);
  int x = (int)((long)v * (w - 32) / vm);
  lv_obj_set_width(volFill, x + 16);
  lv_obj_set_x(volKnob, x);
  volShown = v;
}
static void onVolTouch(lv_event_t* e) {
  lv_event_code_t c = lv_event_get_code(e);
  lv_indev_t* in = lv_indev_get_act();
  if (!in) return;
  lv_point_t p; lv_indev_get_point(in, &p);
  lv_area_t a; lv_obj_get_coords(volTrack, &a);
  int w = a.x2 - a.x1 + 1, vm = volMax();
  int v = constrain((int)((long)(p.x - a.x1 - 16) * vm / max(1, w - 32)), 0, vm);
  if (c == LV_EVENT_PRESSED || c == LV_EVENT_PRESSING) { volDrag = true; volDraw(v); setText(lVol, String(v)); }
  else if (c == LV_EVENT_RELEASED || c == LV_EVENT_PRESS_LOST) {
    volDrag = false;
    if (canAct()) { musikAct("vol", String(volShown), -1, false, true); volSentAt = millis(); }
  }
}

// Suchlauf: Fortschrittsbalken antippen/ziehen, beim Loslassen springt die Cloud an die Stelle
static void onSeek(lv_event_t* e) {
  lv_event_code_t c = lv_event_get_code(e);
  lv_indev_t* in = lv_indev_get_act();
  if (!in) return;
  tuerDataLock();
  int d = tuerData().now.d;
  tuerDataUnlock();
  if (d <= 0) return;
  lv_point_t p; lv_indev_get_point(in, &p);
  lv_area_t a; lv_obj_get_coords(progBg, &a);
  int w = a.x2 - a.x1 + 1;
  int sec = constrain((int)((long)(p.x - a.x1) * d / max(1, w)), 0, d);
  if (c == LV_EVENT_PRESSED || c == LV_EVENT_PRESSING) {
    seekDrag = true;
    setText(lPos, mmss(sec));
    lv_obj_set_width(progFill, max(8, (int)((long)sec * w / d)));
  } else if (c == LV_EVENT_RELEASED || c == LV_EVENT_PRESS_LOST) {
    seekDrag = false;
    if (canAct()) {
      tuerDataLock();
      tuerData().now.pos = sec; tuerData().now.posAt = millis();
      tuerDataUnlock();
      musikAct("seek", String(sec), -1, false, true);
    }
  }
}

static void buildNow() {
  pNow = box(scr, 0, TOP_H, G_W, NAV_Y - TOP_H, BG, 0);
  cBox = box(pNow, 20, 8, M_COVER, M_COVER, CARD, 16);
  lv_obj_set_style_clip_corner(cBox, true, 0);
  imgCover = lv_img_create(cBox);
  lv_obj_set_pos(imgCover, 0, 0);
  show(imgCover, false);
  lNoCover = label(cBox, &m_i64, MUTED, 0, 0);
  lv_label_set_text(lNoCover, I_MUSIC);
  lv_obj_center(lNoCover);

  const int X = 324, W = 456;
  lv_obj_t* tb = box(pNow, X, 2, W, 160, BG, 0);              // Titelbereich: antippen = Warteschlange
  lv_obj_add_flag(tb, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(tb, onTitle, LV_EVENT_CLICKED, nullptr);
  lSrc = label(tb, &m_r18, MUTED, 0, 0, W, LV_LABEL_LONG_DOT);
  lTitle = label(tb, &m_b28, FG, 0, 26, W, LV_LABEL_LONG_WRAP);
  lv_obj_set_height(lTitle, 2 * lv_font_get_line_height(&m_b28));
  lv_label_set_long_mode(lTitle, LV_LABEL_LONG_DOT);
  lArtist = label(tb, &m_r22, FG, 0, 98, W, LV_LABEL_LONG_DOT);
  lAlbum = label(tb, &m_r18, MUTED, 0, 130, W, LV_LABEL_LONG_DOT);

  progBg = box(pNow, X, 166, W, 8, CARD2, 4);
  progFill = box(progBg, 0, 0, 0, 8, BLUE, 4);
  lPos = label(pNow, &m_r18, MUTED, X, 176);
  lDur = label(pNow, &m_r18, MUTED, X + W - 80, 176, 80);
  lv_obj_set_style_text_align(lDur, LV_TEXT_ALIGN_RIGHT, 0);
  seekZone = box(pNow, X - 10, 150, W + 20, 50, BG, 0);       // grosse Tippflaeche um den Balken
  lv_obj_set_style_bg_opa(seekZone, LV_OPA_TRANSP, 0);
  lv_obj_add_flag(seekZone, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_clear_flag(seekZone, LV_OBJ_FLAG_SCROLL_CHAIN_HOR);
  lv_obj_add_event_cb(seekZone, onSeek, LV_EVENT_PRESSED, nullptr);
  lv_obj_add_event_cb(seekZone, onSeek, LV_EVENT_PRESSING, nullptr);
  lv_obj_add_event_cb(seekZone, onSeek, LV_EVENT_RELEASED, nullptr);
  lv_obj_add_event_cb(seekZone, onSeek, LV_EVENT_PRESS_LOST, nullptr);

  bPrev = button(pNow, I_PREV, X, 210, 100, 76, onPrev, CARD2, &m_i40);
  bPlay = button(pNow, I_PLAY, X + 112, 204, 136, 88, onPlay, BLUE, &m_i64);
  bNext = button(pNow, I_NEXT, X + 260, 210, 100, 76, onNext, CARD2, &m_i40);
  bPower = button(pNow, I_POWER, X + 372, 210, 84, 76, onPower, CARD2, &m_i40);

  bInput = button(pNow, "Eingang", 20, 302, 136, 44, onInput, CARD2, &m_b20);
  bMute = button(pNow, I_MUTE, 164, 302, 136, 44, onMute, CARD2, &m_b20);

  bVolDn = button(pNow, I_MINUS, X, 304, 56, 42, onVolDn, CARD2, &m_b20);
  volTrack = box(pNow, X + 66, 304, W - 66 - 66 - 60, 42, CARD, 21);
  lv_obj_add_flag(volTrack, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_clear_flag(volTrack, LV_OBJ_FLAG_SCROLL_CHAIN_HOR);
  volFill = box(volTrack, 0, 0, 16, 42, BLUE, 21);
  lv_obj_clear_flag(volFill, LV_OBJ_FLAG_CLICKABLE);
  volKnob = box(volTrack, 0, 5, 32, 32, FG, 16);
  lv_obj_clear_flag(volKnob, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(volTrack, onVolTouch, LV_EVENT_PRESSED, nullptr);
  lv_obj_add_event_cb(volTrack, onVolTouch, LV_EVENT_PRESSING, nullptr);
  lv_obj_add_event_cb(volTrack, onVolTouch, LV_EVENT_RELEASED, nullptr);
  lv_obj_add_event_cb(volTrack, onVolTouch, LV_EVENT_PRESS_LOST, nullptr);
  bVolUp = button(pNow, I_PLUS, X + W - 116, 304, 56, 42, onVolUp, CARD2, &m_b20);
  lVol = label(pNow, &m_b20, FG, X + W - 54, 313, 54);
  lv_obj_set_style_text_align(lVol, LV_TEXT_ALIGN_RIGHT, 0);
}

static void renderTop() {
  tuerDataLock();
  TuerData& d = tuerData();
  String sel = d.sel, name, sub; bool on = false; String kind;
  for (auto& t : d.targets) if (t.id == sel) { name = t.n; kind = t.k; on = t.on; sub = t.r; }
  bool ok = d.ok; String err = d.err; int nt = d.targets.size();
  String nerr = d.now.err;
  tuerDataUnlock();
  String ic = kind == "denon" ? I_TV : kind == "tafel" ? I_TABLET : I_HEADPH;
  setText(lTarget, name.length() ? ic + "  " + name + (nt > 1 ? "  " I_DOWN : "") : String(I_HEADPH "  kein Ziel"));
  String st; uint32_t col = MUTED;
  if (!gs.staUp) { st = I_WIFI "  kein WLAN"; col = RED; }
  else if (!ok && err.length()) { st = I_WARN "  " + err; col = RED; }
  else if (!ok) st = "Verbinde mit der Cloud …";
  else if (!sel.length()) { st = "Kein Ziel – in der Cloud Denon einbinden oder an einer Tafel Radio einschalten"; col = AMBER; }
  else if (!on) { st = I_WARN "  Ziel nicht erreichbar"; col = AMBER; }
  else if (nerr.length()) { st = I_WARN "  " + nerr; col = AMBER; }
  setText(lStatus, st); setColor(lStatus, col);
}

static void renderNow() {
  tuerDataLock();
  MNow n = tuerData().now;
  bool isD = n.id.startsWith("denon-"), isC = n.id.startsWith("cast-");
  tuerDataUnlock();
  curState = n.state;
  String src = n.src;
  if (n.n > 0) src += "  ·  " + String(n.i) + " von " + String(n.n);
  if (n.state == "off") src = "Aus (Standby)";
  setText(lSrc, src);
  String t = n.t;
  if (!t.length()) t = n.state == "off" ? String("") : (n.state == "input" ? n.input : String("Nichts ausgewählt"));
  setText(lTitle, t);
  setText(lArtist, n.a);
  setText(lAlbum, n.al);
  show(progBg, n.d > 0); show(lPos, n.d > 0); show(lDur, n.d > 0); show(seekZone, n.d > 0);
  setText(lDur, n.d ? mmss(n.d) : String(""));
  btnText(bPlay, n.state == "play" ? I_PAUSE : I_PLAY);
  bool on = n.power || !isD;
  enable(bPlay, on && n.state != "input"); enable(bPrev, on); enable(bNext, on);
  show(bPower, isD); show(bInput, isD); show(bMute, isD || isC);
  setBg(bPower, n.power ? GREEN : CARD2);
  setBg(bMute, n.mute ? AMBER : CARD2);
  btnText(bMute, n.mute ? I_MUTE "  stumm" : I_MUTE);
  bool hasVol = n.vol >= 0 && on;
  show(volTrack, hasVol); show(bVolDn, hasVol); show(bVolUp, hasVol); show(lVol, hasVol);
  if (hasVol && !volDrag && millis() - volSentAt > 1500) { volDraw(n.vol); setText(lVol, String(n.vol)); }
  if (n.state == "off" && shown(imgCover)) { show(imgCover, false); show(lNoCover, true); }
}

static void renderPos() {
  tuerDataLock();
  MNow n = tuerData().now;
  tuerDataUnlock();
  if (n.d <= 0 || seekDrag) return;
  int pos = n.pos + (n.state == "play" ? (int)((millis() - n.posAt) / 1000) : 0);
  pos = constrain(pos, 0, n.d);
  setText(lPos, mmss(pos));
  lv_obj_set_width(progFill, max(8, (int)((long)pos * 456 / n.d)));
}

// Neues grosses Cover (aus dem Arbeits-Task, mit gastUiLock); px = nullptr: Platzhalter
void musikUiCover(uint16_t* px, int w, int h, const String& key) {
  if (!px) { show(imgCover, false); show(lNoCover, true); return; }
  cIdx ^= 1;
  lv_img_dsc_t& d = cdsc[cIdx];
  memset(&d, 0, sizeof d);
  d.header.always_zero = 0; d.header.cf = LV_IMG_CF_TRUE_COLOR; d.header.w = w; d.header.h = h;
  d.data_size = w * h * 2; d.data = (const uint8_t*)px;
  lv_img_set_src(imgCover, &d);
  lv_obj_set_pos(imgCover, (M_COVER - w) / 2, (M_COVER - h) / 2);
  show(imgCover, true); show(lNoCover, false);
}

// ======================= Listen =======================
static void onBack(lv_event_t*) {
  if (stack.size() > 1) { stack.pop_back(); LS l = stack.back(); openList(l.k, l.id, l.q, false); }
  else setPage(0);
}

static void openKb();
static void onSearch(lv_event_t*) { openKb(); }

static void openList(const String& k, const String& id, const String& q, bool push) {
  if (push) stack.push_back({k, id, q});
  musikList(k, id, q, 0);
  listWant = true;
  setText(lListT, "");
  setText(lListMsg, I_SYNC "  Lade …"); setColor(lListMsg, MUTED); show(lListMsg, true);
  for (int i = 0; i < rowsShown; i++) show(rows[i].box, false);
  rowsShown = 0;
  lv_obj_scroll_to_y(listBox, 0, LV_ANIM_OFF);
  bool lib = k == "lib" || k == "artists" || k == "albums" || k == "artist" || k == "album" || k == "search";
  show(bSearch, lib);
  show(bBack, true);
}

static void thumbsVisible() {
  int y = lv_obj_get_scroll_y(listBox);
  int first = max(0, y / ROW_H);
  musikThumbsWanted(first, (lv_obj_get_height(listBox) / ROW_H) + 3);
}
static void onListScroll(lv_event_t*) { thumbsVisible(); }

static void onRow(lv_event_t* e) {
  int i = (int)(intptr_t)lv_event_get_user_data(e);
  MItem it; bool okI = false; int total = 0, n = 0;
  tuerDataLock();
  if (i < (int)tuerData().items.size()) { it = tuerData().items[i]; okI = true; }
  total = tuerData().listTotal; n = tuerData().items.size();
  tuerDataUnlock();
  if (!okI) {                                   // „Weitere laden“
    if (i == n && n < total && !stack.empty()) { LS l = stack.back(); musikList(l.k, l.id, l.q, n); listWant = true; }
    return;
  }
  const String& k = it.k;
  auto play = [&](const String& a, const String& v, int idx = -1, bool sh = false, bool num = false) {
    if (!canAct()) return;
    musikAct(a, v, idx, sh, num);
    showToast(I_PLAY "  " + (it.t.length() ? it.t : String("Wird gespielt")), CARD2, 2500);
    setPage(0);
  };
  if (k == "fav") play("fav", it.id, -1, false, true);
  else if (k == "radio") play("radio", it.id, -1, false, true);
  else if (k == "random") play("random", "");
  else if (k == "albums") openList("albums", it.id);
  else if (k == "artists") openList("artists");
  else if (k == "search") openKb();
  else if (k == "artist") { if (it.id.startsWith("shuffle:")) play("artist", it.id.substring(8)); else openList("artist", it.id); }
  else if (k == "album") openList("album", it.id);
  else if (k == "shuffle") play("album", it.id.substring(8), 0, true);
  else if (k == "track") { int c = it.id.lastIndexOf(':'); play("album", it.id.substring(0, c), it.id.substring(c + 1).toInt()); }
  else if (k == "song") play("song", it.id);
  else if (k == "qpos") play("qpos", it.id, -1, false, true);
  else if (k == "input") { if (canAct()) { musikAct("input", it.id); setPage(0); } }
  else if (k == "target") { if (canAct()) { musikAct("target", it.id); showToast(I_CHECK "  Wiedergabe auf „" + it.t + "“", GREEN, 2500); setPage(0); } }
}

static const char* kindIcon(const String& k) {
  if (k == "fav") return I_STAR;
  if (k == "radio") return I_RADIO;
  if (k == "random" || k == "shuffle") return I_RANDOM;
  if (k == "albums" || k == "album") return I_CD;
  if (k == "artists" || k == "artist") return I_USER;
  if (k == "search") return I_SEARCH;
  if (k == "track" || k == "song" || k == "qpos") return I_MUSIC;
  if (k == "input") return I_RIGHT;
  if (k == "target") return I_HEADPH;
  return I_RIGHT;
}

static Row& rowAt(int i) {
  Row& r = rows[i];
  if (r.box) return r;
  r.box = box(listBox, 0, i * ROW_H, 744, ROW_H - 6, CARD, 12);
  lv_obj_add_flag(r.box, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(r.box, LV_OPA_60, LV_STATE_PRESSED);
  lv_obj_add_event_cb(r.box, onRow, LV_EVENT_CLICKED, (void*)(intptr_t)i);
  r.ic = label(r.box, &m_b20, MUTED, 0, 0, M_THUMB);
  lv_obj_set_pos(r.ic, 4, (ROW_H - 6 - 24) / 2);
  lv_obj_set_style_text_align(r.ic, LV_TEXT_ALIGN_CENTER, 0);
  r.img = lv_img_create(r.box);
  lv_obj_set_pos(r.img, 4, (ROW_H - 6 - M_THUMB) / 2);
  lv_obj_clear_flag(r.img, LV_OBJ_FLAG_CLICKABLE);
  show(r.img, false);
  r.t = label(r.box, &m_b20, FG, 72, 8, 650, LV_LABEL_LONG_DOT);
  r.s = label(r.box, &m_r18, MUTED, 72, 34, 650, LV_LABEL_LONG_DOT);
  return r;
}

static void renderList() {
  String title, err, msg; int total, n; bool app; std::vector<MItem> items;
  tuerDataLock();
  TuerData& d = tuerData();
  title = d.listTitle; err = d.listErr; msg = d.listMsg; total = d.listTotal; items = d.items; app = d.listAppend;
  tuerDataUnlock();
  n = items.size();
  setText(lListT, title);
  int from = app ? max(0, rowsShown - 1) : 0;    // anhaengen: nur neue Zeilen (+ alte „Weitere“-Zeile) neu
  for (int i = from; i < n; i++) {
    Row& r = rowAt(i);
    setText(r.t, items[i].t);
    setText(r.s, items[i].s);
    lv_obj_set_y(r.t, items[i].s.length() ? 8 : 18);
    setText(r.ic, kindIcon(items[i].k));
    show(r.ic, true);
    if (!app || i >= rowsShown - 1) show(r.img, false);
    setBg(r.box, CARD);
    show(r.box, true);
  }
  int shownRows = n;
  if (n < total && n < M_LIST_MAX) {             // es gibt mehr: Zeile „Weitere laden“
    Row& r = rowAt(n);
    setText(r.t, "Weitere laden …"); setText(r.s, String(n) + " von " + String(total));
    lv_obj_set_y(r.t, 8);
    setText(r.ic, I_DOWN); show(r.img, false); setBg(r.box, CARD2);
    show(r.box, true);
    shownRows = n + 1;
  }
  for (int i = shownRows; i < rowsShown; i++) show(rows[i].box, false);
  rowsShown = shownRows;
  if (err.length()) { setText(lListMsg, I_WARN "  " + err); setColor(lListMsg, RED); show(lListMsg, true); }
  else if (!n) { setText(lListMsg, msg.length() ? msg : String("Keine Einträge")); setColor(lListMsg, MUTED); show(lListMsg, true); }
  else show(lListMsg, false);
  // Warteschlange: laufenden Titel hervorheben und hinscrollen
  if (!stack.empty() && stack.back().k == "queue") {
    int cur; tuerDataLock(); cur = tuerData().now.i - 1; tuerDataUnlock();
    if (cur >= 0 && cur < n) { setBg(rows[cur].box, CARD2); if (!app) lv_obj_scroll_to_y(listBox, max(0, (cur - 1) * ROW_H), LV_ANIM_OFF); }
  }
  thumbsVisible();
}

// Cover einer Listenzeile (aus dem Arbeits-Task, mit gastUiLock)
void musikUiThumb(int row, uint16_t* px, const String&) {
  if (row < 0 || row >= rowsShown || !rows[row].box) return;
  Row& r = rows[row];
  memset(&r.dsc, 0, sizeof r.dsc);
  r.dsc.header.cf = LV_IMG_CF_TRUE_COLOR; r.dsc.header.w = M_THUMB; r.dsc.header.h = M_THUMB;
  r.dsc.data_size = M_THUMB * M_THUMB * 2; r.dsc.data = (const uint8_t*)px;
  lv_img_set_src(r.img, &r.dsc);
  show(r.img, true); show(r.ic, false);
}

static void buildList() {
  pList = box(scr, 0, TOP_H, G_W, NAV_Y - TOP_H, BG, 0);
  bBack = button(pList, I_LEFT, 20, 4, 64, 48, onBack, CARD2, &m_b20);
  lListT = label(pList, &m_b28, FG, 98, 12, 560, LV_LABEL_LONG_DOT);
  bSearch = button(pList, I_SEARCH "  Suchen", 636, 4, 144, 48, onSearch, CARD2, &m_b20);
  listBox = box(pList, 20, 60, 760, NAV_Y - TOP_H - 64, BG, 0);
  lv_obj_add_flag(listBox, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_set_scroll_dir(listBox, LV_DIR_VER);
  lv_obj_set_scrollbar_mode(listBox, LV_SCROLLBAR_MODE_ACTIVE);
  lv_obj_set_style_bg_color(listBox, lv_color_hex(MUTED), LV_PART_SCROLLBAR);
  lv_obj_set_style_bg_opa(listBox, LV_OPA_50, LV_PART_SCROLLBAR);
  lv_obj_set_style_width(listBox, 6, LV_PART_SCROLLBAR);
  lv_obj_add_event_cb(listBox, onListScroll, LV_EVENT_SCROLL_END, nullptr);
  lListMsg = label(pList, &m_b20, MUTED, 20, 120, 760);
  lv_obj_set_style_text_align(lListMsg, LV_TEXT_ALIGN_CENTER, 0);
  show(pList, false);
}

// ======================= Suche (Bildschirmtastatur) =======================
static const char* KB[4][12] = {
  {"1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "ß", nullptr},
  {"q", "w", "e", "r", "t", "z", "u", "i", "o", "p", "ü", nullptr},
  {"a", "s", "d", "f", "g", "h", "j", "k", "l", "ö", "ä", nullptr},
  {"y", "x", "c", "v", "b", "n", "m", "-", "'", "&", ".", nullptr}};

static void kbRender() { setText(lKbText, kbText + "_"); }
static void onKey(lv_event_t* e) {
  const char* k = (const char*)lv_event_get_user_data(e);
  if (kbText.length() < 60) kbText += k;
  kbRender();
}
static void onKbBk(lv_event_t*) {
  if (!kbText.length()) return;
  int i = kbText.length() - 1;
  while (i > 0 && ((uint8_t)kbText[i] & 0xC0) == 0x80) i--;     // ganzes UTF-8-Zeichen
  kbText.remove(i);
  kbRender();
}
static void onKbSpace(lv_event_t*) { if (kbText.length() && !kbText.endsWith(" ")) kbText += " "; kbRender(); }
static void onKbClose(lv_event_t*) { show(ovKb, false); }
static void onKbGo(lv_event_t*) {
  String t = kbText; t.trim();
  if (t.length() < 2) { showToast("Mindestens 2 Zeichen"); return; }
  show(ovKb, false);
  show(pNow, false); show(pList, true); for (int i = 0; i < 5; i++) setBg(nav[i], i == 3 ? BLUE : CARD); page = 3;
  if (stack.empty()) stack.push_back({"lib", "", ""});
  openList("search", "", t);
}
static void openKb() { show(ovKb, true); lv_obj_move_foreground(ovKb); kbRender(); }

static void buildKb() {
  ovKb = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovKb, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_t* tb = box(ovKb, 16, 12, 640, 56, CARD, 12);
  lKbText = label(tb, &m_b28, FG, 16, 10, 608, LV_LABEL_LONG_DOT);
  button(ovKb, I_CLOSE, 668, 12, 116, 56, onKbClose, CARD2, &m_b20);
  const int kw = 64, kh = 62, gap = 6, x0 = 16, y0 = 84;
  for (int r = 0; r < 4; r++)
    for (int c = 0; KB[r][c]; c++)
      button(ovKb, KB[r][c], x0 + c * (kw + gap), y0 + r * (kh + gap), kw, kh, onKey, CARD2, &m_b28, (void*)KB[r][c]);
  int y = y0 + 4 * (kh + gap);
  button(ovKb, I_BKSP, x0, y, 2 * kw + gap, kh, onKbBk, CARD2, &m_b20);
  button(ovKb, "Leerzeichen", x0 + 2 * (kw + gap), y, 5 * kw + 4 * gap, kh, onKbSpace, CARD2, &m_b20);
  button(ovKb, I_SEARCH "  Suchen", x0 + 7 * (kw + gap), y, 4 * kw + 3 * gap, kh, onKbGo, BLUE, &m_b20);
  lv_obj_t* h = label(ovKb, &m_r18, MUTED, 16, y + kh + 14, 768);
  lv_label_set_text(h, "Künstler, Alben und Titel in Navidrome – Groß/klein egal");
  show(ovKb, false);
}

// ======================= Einrichtung, Update, Info =======================
static void buildSetup() {
  ovSetup = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_t* t = label(ovSetup, &m_b28, FG, 40, 40, 460);
  lv_label_set_text(t, "Musik-Fernbedienung einrichten");
  lSetupSteps = label(ovSetup, &m_r18, FG, 40, 100, 450);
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
             "4.  In der Pagurus Cloud unter Einstellungen /\n      Wandtafeln eine Tafel anlegen („Schalten\n"
             "      erlaubt“) und an dieses Gerät binden";
  setText(lSetupSteps, s);
  String q = "WIFI:T:nopass;S:" + ap + ";;";
  lv_qrcode_update(qrSetup, q.c_str(), q.length());
}

static void onInfoClose(lv_event_t*) { show(ovInfo, false); }
static void buildInfo() {
  ovInfo = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovInfo, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_t* t = label(ovInfo, &m_b28, FG, 40, 30, 600);
  lv_label_set_text(t, "Geräteinfo");
  lInfo = label(ovInfo, &m_r18, FG, 40, 86, 720);
  lv_obj_set_style_text_line_space(lInfo, 6, 0);
  button(ovInfo, I_SYNC "  Cloud neu fragen", 40, 400, 260, 56, [](lv_event_t*) { tuerNetRefresh(); }, CARD2);
  button(ovInfo, I_CLOSE "  Schließen", 560, 400, 200, 56, onInfoClose, CARD2);
  show(ovInfo, false);
}

static void renderInfo() {
  tuerDataLock();
  TuerData& d = tuerData();
  String s = "Gerät: " + String(gs.devId) + "\nFirmware: RiffOS " + gs.ver +
             "\nIP: " + (gs.staUp ? String(gs.ip) : String("kein WLAN")) + (gs.mqUp ? "   MQTT verbunden" : "   MQTT getrennt") +
             "\nCloud: " + tuerDoorUrl() + "\nZustand: " + (d.ok ? "verbunden" + String(d.panel.length() ? " · Tafel „" + d.panel + "“" : String("")) : (d.err.length() ? d.err : String("–"))) +
             "\nZiel: " + (d.sel.length() ? d.sel : String("–")) + "   Ziele: " + String((int)d.targets.size()) +
             "   Navidrome: " + (d.nd ? "ja" : "nein") +
             "\nCover: " + (d.coverNo ? String(d.coverMs) + " ms" + (d.coverSd ? " (SD)" : "") : String("–")) +
             (d.coverErr.length() ? "  " + d.coverErr : String("")) + "   Listen-Cover: " + String(d.thumbs) +
             "\nSD-Karte: " + (gs.sdOk ? String(gs.sdMb) + " MB" + (tc.sdCache ? ", Cover-Speicher an" : "") : String("keine")) +
             "\nSpeicher: " + String(ESP.getFreeHeap() / 1024) + " KB intern, " + String(ESP.getFreePsram() / 1024) + " KB PSRAM";
  tuerDataUnlock();
  setText(lInfo, s);
}

// ======================= Kopf + Navigation =======================
static void renderClock() {
  if (!gTimeValid()) { setText(lClock, "--:--"); return; }
  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  char b[8]; strftime(b, sizeof b, "%H:%M", &lt);
  setText(lClock, b);
}
static void onClock(lv_event_t*) {
  if (millis() - clockTapAt > 1500) clockTaps = 0;
  clockTapAt = millis();
  if (++clockTaps >= 5) { clockTaps = 0; show(ovInfo, true); lv_obj_move_foreground(ovInfo); renderInfo(); }
}

static void buildTop() {
  scr = lv_scr_act();
  lv_obj_set_style_bg_color(scr, lv_color_hex(BG), 0);
  lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
  lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);
  bTarget = box(scr, 16, 8, 380, 46, CARD, 12);
  lv_obj_add_flag(bTarget, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(bTarget, LV_OPA_60, LV_STATE_PRESSED);
  lv_obj_add_event_cb(bTarget, onTarget, LV_EVENT_CLICKED, nullptr);
  lTarget = label(bTarget, &m_b20, FG, 14, 11, 352, LV_LABEL_LONG_DOT);
  lStatus = label(scr, &m_r18, MUTED, 408, 20, 290, LV_LABEL_LONG_DOT);
  lClock = label(scr, &m_b28, FG, 690, 12, 94);
  lv_obj_set_style_text_align(lClock, LV_TEXT_ALIGN_RIGHT, 0);
  lv_obj_add_flag(lClock, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(lClock, onClock, LV_EVENT_CLICKED, nullptr);
  static const char* names[5] = {I_MUSIC "  Jetzt", I_STAR "  Favoriten", I_RADIO "  Radio", I_CD "  Bibliothek", I_LIST "  Liste"};
  for (int i = 0; i < 5; i++) nav[i] = button(scr, names[i], 16 + i * 155, NAV_Y + 6, 147, 58, onNav, i ? CARD : BLUE, &m_b20, (void*)(intptr_t)i);
}

// ======================= Takt =======================
static void tick(lv_timer_t*) {
  bool setup = !gs.staUp && (gs.apActive || !gs.hasSsid);
  if (setup != shown(ovSetup)) { show(ovSetup, setup); if (setup) { renderSetup(); lv_obj_move_foreground(ovSetup); } }
  if (gs.updating != shown(ovUpdate)) { show(ovUpdate, gs.updating); if (gs.updating) lv_obj_move_foreground(ovUpdate); }

  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  if (lt.tm_min != lastMin) { lastMin = lt.tm_min; renderClock(); }

  uint32_t ver, listDone, actDone; String actErr; bool hasFav;
  tuerDataLock();
  ver = tuerData().ver; listDone = tuerData().listDone; actDone = tuerData().actDone; actErr = tuerData().actErr;
  hasFav = tuerData().now.id.startsWith("denon-");
  tuerDataUnlock();
  if (ver != seenVer) { seenVer = ver; renderTop(); renderNow(); enable(nav[1], hasFav); }
  if (listDone != seenList) { seenList = listDone; if (listWant && shown(pList)) renderList(); }
  if (actDone != seenAct) { seenAct = actDone; if (actErr.length()) showToast(I_WARN "  " + actErr, RED, 6000); }

  static uint32_t posAt = 0;
  if (shown(pNow) && millis() - posAt > 1000) { posAt = millis(); renderPos(); }
  // Liste: von „Jetzt“ geaendert (Warteschlange) – beim Oeffnen frisch
  if (toastUntil && (int32_t)(millis() - toastUntil) > 0) { toastUntil = 0; show(toast, false); }
  static uint32_t infoAt = 0;
  if (shown(ovInfo) && millis() - infoAt > 1000) { infoAt = millis(); renderInfo(); }
}

// Wird von gastHwBegin() unter gastUiLock() aufgerufen (Name aus der Gaesteanzeige)
void gastUiBegin() {
  buildTop();
  buildNow();
  buildList();
  buildKb();
  buildInfo();
  buildSetup();
  toast = box(lv_layer_top(), 0, 0, 10, 10, CARD2, 12);
  lv_obj_set_size(toast, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
  lv_obj_set_style_pad_hor(toast, 20, 0); lv_obj_set_style_pad_ver(toast, 12, 0);
  label(toast, &m_b20, FG, 0, 0, 0);
  show(toast, false);
  renderClock();
  renderTop();
  renderNow();
  lv_timer_create(tick, 200, nullptr);
}
