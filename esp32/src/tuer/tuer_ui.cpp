// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Tuerspion – Oberflaeche (LVGL 8, 800x480, dunkel):
//   Start:    Name der Tafel, Uhr; Schloss (Zustand, Tuer, Akku, schlaeft/Befehl wartet); "Zuletzt" (Klingeln,
//             erkannte Gesichter); Knoepfe Kamera, Oeffnen, Aufschliessen, Abschliessen
//   Kamera:   Bild 640x360 (Einzelbilder von der Cloud), Klingel-Hinweis, erkannte Person; rechts Oeffnen, Kamera
//             wechseln, Schliessen. Oeffnet sich beim Klingeln von selbst, schliesst nach ringSec/viewSec.
//   PIN:      Ziffernblock (PIN prueft die Cloud) bzw. Rueckfrage, wenn die Tafel keine PIN hat.
//   5x auf die Uhr: Geraeteinfo.
// Alle Funktionen laufen im LVGL-Task (Timer/Ereignisse) bzw. unter gastUiLock().
#include "tuer.h"
#include "lvgl.h"
#include "../gast/assets/gast_assets.h"
#include "assets/tuer_fonts.h"

#define BG     0x0B1118
#define CARD   0x16212C
#define CARD2  0x223140
#define FG     0xEEF2F5
#define MUTED  0x93A1AE
#define BLUE   0x2F7FC0
#define GREEN  0x2E9E5B
#define AMBER  0xD29922
#define RED    0xD9483B
#define CLOCKED 0x163A2A
#define CUNLOCK 0x3D3214
#define COPEN   0x4A1F1A

#define I_BELL      "\xEF\x83\xB3"
#define I_LOCK      "\xEF\x80\xA3"
#define I_UNLOCK    "\xEF\x8F\x81"
#define I_DOOROPEN  "\xEF\x94\xAB"
#define I_DOOR      "\xEF\x94\xAA"
#define I_VIDEO     "\xEF\x80\xBD"
#define I_USER      "\xEF\x80\x87"
#define I_USERCHK   "\xEF\x93\xBC"
#define I_QUESTION  "\xEF\x84\xA8"
#define I_BKSP      "\xEF\x95\x9A"
#define I_CHECK     "\xEF\x80\x8C"
#define I_CLOSE     "\xEF\x80\x8D"
#define I_SYNC      "\xEF\x80\xA1"
#define I_WARN      "\xEF\x81\xB1"
#define I_WIFI      "\xEF\x87\xAB"
#define I_MOON      "\xEF\x86\x86"
#define I_SWITCH    "\xEF\x8D\xA2"

extern volatile bool tuerKeepOn;

static lv_obj_t* scr;
static lv_obj_t *lTitle, *lStatus, *lClock, *lDate;
static lv_obj_t *cLock, *lLockIc, *lLockTxt, *lLockSub, *lLockHint;
static lv_obj_t *cRecent, *lRecT[6], *lRecX[6], *lRecEmpty;
static lv_obj_t *bCam, *bOpen, *bUnlock, *bLock;
static lv_obj_t *ovView, *img, *lImgMsg, *ringBox, *lRing, *lLive, *lFace, *lFaceSub, *vOpen, *vSwitch, *vClose, *lVLock;
static lv_obj_t *ovPin, *lPinT, *lPinDots, *lPinMsg, *pinPad, *pinConfirm, *pinResult, *lResIc, *lResTxt, *bResClose;
static lv_obj_t *ovInfo, *lInfo;
static lv_obj_t *ovSetup, *lSetupSteps, *qrSetup;
static lv_obj_t *ovUpdate;
static lv_obj_t *toast; static uint32_t toastUntil = 0;

static lv_img_dsc_t dsc[2]; static int dscIdx = 0;
static bool imgShown = false;

static uint32_t seenVer = 0xFFFFFFFF, seenRing = 0, seenAct = 0;
static int lastMin = -1;
static uint32_t clockTaps = 0, clockTapAt = 0;

// Kameraansicht
static bool vOpenNow = false, vRing = false; static String vCam; static uint32_t vUntil = 0, vRingAt = 0; static String vRingName;
// Anfrage von aussen (RPC): unter tuerDataLock
static volatile uint32_t reqNo = 0; static uint32_t reqSeen = 0; static String reqCam; static int reqSec = 0;
// PIN
static String pinV;                 // unlatch | unlock
static char pinBuf[9] = ""; static int pinLen = 0;
static uint32_t pinActNo = 0, pinResAt = 0;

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

// Knopf: Text (mit Symbol), optional zweizeilig, mittig
static lv_obj_t* button(lv_obj_t* par, const char* t, int x, int y, int w, int h, lv_event_cb_t cb, uint32_t bg,
                        const lv_font_t* f = &t_b20, void* ud = nullptr) {
  lv_obj_t* b = box(par, x, y, w, h, bg, 12);
  lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(b, LV_OPA_70, LV_STATE_PRESSED);
  lv_obj_t* l = label(b, f, FG, 0, 0);
  lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
  lv_label_set_text(l, t);
  lv_obj_center(l);
  lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, ud);
  return b;
}
static void btnText(lv_obj_t* b, const String& t) { setText(lv_obj_get_child(b, 0), t); lv_obj_center(lv_obj_get_child(b, 0)); }

static void showToast(const String& t, uint32_t col = CARD2, uint32_t ms = 3500) {
  setText(lv_obj_get_child(toast, 0), t);
  setBg(toast, col);
  lv_obj_update_layout(toast);
  lv_obj_align(toast, LV_ALIGN_BOTTOM_MID, 0, -14);
  show(toast, true); lv_obj_move_foreground(toast);
  toastUntil = millis() + ms;
}

static String hhmm(time_t t) {
  struct tm lt; localtime_r(&t, &lt);
  char b[12];
  time_t now = time(nullptr);
  struct tm ln; localtime_r(&now, &ln);
  if (lt.tm_yday == ln.tm_yday && lt.tm_year == ln.tm_year) strftime(b, sizeof b, "%H:%M", &lt);
  else strftime(b, sizeof b, "%d.%m.", &lt);
  return b;
}

static String joinFaces(const std::vector<String>& f) {
  String s; int unk = 0;
  for (auto& n : f) { if (!n.length()) { unk++; continue; } if (s.length()) s += ", "; s += n; }
  if (unk) { if (s.length()) s += ", "; s += unk > 1 ? String(unk) + " Unbekannte" : String("Unbekannt"); }
  return s;
}

// ======================= Start-Bildschirm =======================
static void openView(const String& cam, bool ring, int sec);
static void openPin(const String& v);

static void onCam(lv_event_t*) {
  String c;
  tuerDataLock(); if (!tuerData().cams.empty()) c = tuerData().cams[0].id; tuerDataUnlock();
  if (c.length()) openView(c, false, tc.viewSec);
  else showToast(I_WARN "  Keine Kamera in der Tafel");
}
static void onOpen(lv_event_t*) { openPin("unlatch"); }
static void onUnlock(lv_event_t*) { openPin("unlock"); }
static void onLock(lv_event_t*) { tuerAction("lock", ""); pinActNo = 0; showToast(I_LOCK "  Abschließen …"); }

static void onClock(lv_event_t*) {
  if (millis() - clockTapAt > 1500) clockTaps = 0;
  clockTapAt = millis();
  if (++clockTaps >= 5) { clockTaps = 0; show(ovInfo, true); lv_obj_move_foreground(ovInfo); }
}

static void buildHome() {
  scr = lv_scr_act();
  lv_obj_set_style_bg_color(scr, lv_color_hex(BG), 0);
  lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
  lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

  lTitle = label(scr, &t_b28, FG, 24, 18, 520, LV_LABEL_LONG_DOT);
  lStatus = label(scr, &t_r18, MUTED, 24, 58, 560, LV_LABEL_LONG_DOT);
  lClock = label(scr, &f_rl46, FG, 560, 6, 220);
  lv_obj_set_style_text_align(lClock, LV_TEXT_ALIGN_RIGHT, 0);
  lv_obj_add_flag(lClock, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(lClock, onClock, LV_EVENT_CLICKED, nullptr);
  lDate = label(scr, &f_r16, MUTED, 480, 62, 300);
  lv_obj_set_style_text_align(lDate, LV_TEXT_ALIGN_RIGHT, 0);

  cLock = box(scr, 16, 96, 480, 288, CARD, 18);
  lLockIc = label(cLock, &t_i64, FG, 28, 34);
  lLockTxt = label(cLock, &t_b28, FG, 128, 36, 330, LV_LABEL_LONG_DOT);
  lLockSub = label(cLock, &t_r18, MUTED, 128, 80, 330);
  lLockHint = label(cLock, &t_r18, AMBER, 28, 196, 424);

  cRecent = box(scr, 512, 96, 272, 288, CARD, 18);
  lv_obj_t* h = label(cRecent, &f_rb11, MUTED, 18, 16);
  lv_obj_set_style_text_letter_space(h, 1, 0);
  lv_label_set_text(h, "ZULETZT");
  for (int i = 0; i < 6; i++) {
    lRecT[i] = label(cRecent, &t_r18, MUTED, 18, 44 + i * 40, 60, LV_LABEL_LONG_CLIP);
    lRecX[i] = label(cRecent, &t_r18, FG, 78, 44 + i * 40, 180, LV_LABEL_LONG_DOT);
  }
  lRecEmpty = label(cRecent, &t_r18, MUTED, 18, 48, 236);

  bCam = button(scr, I_VIDEO "  Kamera", 16, 400, 185, 64, onCam, BLUE);
  bOpen = button(scr, I_DOOROPEN "  Öffnen", 213, 400, 185, 64, onOpen, RED);
  bUnlock = button(scr, I_UNLOCK "  Aufschließen", 410, 400, 185, 64, onUnlock, CARD2);
  bLock = button(scr, I_LOCK "  Abschließen", 607, 400, 177, 64, onLock, CARD2);
}

static void lockLook(const TLock& l, const char*& ic, uint32_t& bg, uint32_t& col) {
  ic = I_LOCK; bg = CARD; col = FG;
  if (!l.ok) { ic = I_QUESTION; col = MUTED; return; }
  bool open = l.state == 5 || l.state == 7 || l.door == 3;
  bool unl = l.state == 3 || l.state == 6 || l.state == 2;
  if (open) { ic = I_DOOROPEN; bg = COPEN; col = 0xFF9C8C; }
  else if (unl) { ic = I_UNLOCK; bg = CUNLOCK; col = 0xF2CF73; }
  else if (l.state == 1 || l.state == 4) { ic = I_LOCK; bg = CLOCKED; col = 0x7FD9A4; }
  else col = MUTED;
}

static String cap(const String& s) { if (!s.length()) return s; String o = s; o.setCharAt(0, toupper(o[0])); return o; }

static void renderHome() {
  tuerDataLock();
  TuerData& d = tuerData();
  TLock l = d.lock;
  String title = d.panel.length() ? d.panel : (l.ok ? l.name : String("Türspion"));
  bool ok = d.ok, control = d.control, hasCam = !d.cams.empty();
  String err = d.err;
  std::vector<TEvent> rec = d.recent;
  tuerDataUnlock();

  setText(lTitle, title);
  String st;
  if (!gs.staUp) { st = I_WIFI "  kein WLAN"; setColor(lStatus, RED); }
  else if (!ok && err.length()) { st = I_WARN "  " + err; setColor(lStatus, RED); }
  else if (!ok) { st = "Verbinde mit der Cloud …"; setColor(lStatus, MUTED); }
  else if (!control) { st = "Tafel nur zur Anzeige – in der Cloud „Schalten erlaubt“ einschalten"; setColor(lStatus, AMBER); }
  else st = "";
  setText(lStatus, st);

  const char* ic; uint32_t bg, col;
  lockLook(l, ic, bg, col);
  setBg(cLock, bg);
  setText(lLockIc, ic); setColor(lLockIc, col);
  if (l.ok) {
    setText(lLockTxt, cap(l.txt));
    String sub;
    if (l.doorTxt.length() && l.door != 1) sub = "Tür " + l.doorTxt;
    if (l.bat >= 0) sub += String(sub.length() ? " · " : "") + "Akku " + l.bat + " %";
    if (!l.online && !l.sleep) sub += String(sub.length() ? " · " : "") + "offline";
    setText(lLockSub, sub);
    String hint;
    if (l.pending.length()) hint = I_SYNC "  Befehl wartet – das Schloss führt ihn beim Aufwachen aus";
    else if (l.sleep) hint = I_MOON "  Schloss schläft – Befehle werden beim Aufwachen ausgeführt";
    if (l.batCrit) hint = I_WARN "  Batterie fast leer" + String(hint.length() ? "\n" + hint : String());
    setText(lLockHint, hint);
    setColor(lLockHint, l.batCrit ? RED : AMBER);
    lv_obj_set_y(lLockHint, 288 - 24 - (hint.indexOf('\n') >= 0 ? 52 : 26));
  } else {
    setText(lLockTxt, ok ? "Kein Schloss" : "–");
    setText(lLockSub, ok ? "In der Cloud der Tafel ein Nuki-Schloss hinzufügen." : "");
    setText(lLockHint, "");
  }
  enable(bOpen, l.ok && control); enable(bUnlock, l.ok && control); enable(bLock, l.ok && control);
  enable(bCam, hasCam);

  int n = 0;
  for (int i = (int)rec.size() - 1; i >= 0 && n < 6; i--) {
    const TEvent& e = rec[i];
    String t;
    if (e.kind == "ring") {
      String f = joinFaces(e.faces);
      t = I_BELL "  " + (f.length() ? f : (e.name.length() ? e.name : String("Klingel")));
    } else if (e.kind == "face") {
      t = e.known ? I_USERCHK "  " + e.person : String(I_USER "  Unbekannt");
    } else continue;
    setText(lRecT[n], hhmm(e.ts)); setText(lRecX[n], t);
    setColor(lRecX[n], e.kind == "ring" ? FG : (e.known ? 0x7FD9A4 : MUTED));
    show(lRecT[n], true); show(lRecX[n], true);
    n++;
  }
  for (int i = n; i < 6; i++) { show(lRecT[i], false); show(lRecX[i], false); }
  setText(lRecEmpty, n ? "" : (ok ? "Noch nicht geklingelt." : ""));
}

static void renderClock() {
  if (!gTimeValid()) { setText(lClock, "--:--"); setText(lDate, ""); return; }
  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  char b[8]; strftime(b, sizeof b, "%H:%M", &lt);
  setText(lClock, b);
  setText(lDate, gDatumLang(now));
}

// ======================= Kameraansicht =======================
static void closeView() {
  if (!vOpenNow) return;
  vOpenNow = false; vRing = false;
  tuerCamWant("");
  show(ovView, false);
  lv_img_set_src(img, nullptr);
  imgShown = false;
  tuerKeepOn = shown(ovPin);
}

static void openView(const String& cam, bool ring, int sec) {
  vCam = cam; vRing = ring; vUntil = millis() + (uint32_t)max(10, sec) * 1000;
  if (!vOpenNow) { imgShown = false; show(img, false); }
  vOpenNow = true;
  tuerCamWant(cam);
  show(ovView, true);
  if (shown(ovPin)) lv_obj_move_foreground(ovPin);
  tuerKeepOn = true;
  tuerWakeUi();
}

static void onViewClose(lv_event_t*) { closeView(); }
static void onViewOpen(lv_event_t*) { vUntil = max<uint32_t>(vUntil, millis() + 60000); openPin("unlatch"); }
static void onViewSwitch(lv_event_t*) {
  String next;
  tuerDataLock();
  auto& c = tuerData().cams;
  for (size_t i = 0; i < c.size(); i++) if (c[i].id == vCam) { next = c[(i + 1) % c.size()].id; break; }
  if (!next.length() && !c.empty()) next = c[0].id;
  tuerDataUnlock();
  if (next.length() && next != vCam) { imgShown = false; lv_img_set_src(img, nullptr); openView(next, vRing, max<int>(tc.viewSec, (vUntil - millis()) / 1000)); }
}
static void onViewTouch(lv_event_t*) { vUntil = max<uint32_t>(vUntil, millis() + (uint32_t)tc.viewSec * 1000); }

static void buildView() {
  ovView = box(lv_layer_top(), 0, 0, G_W, G_H, 0x000000, 0);
  lv_obj_add_flag(ovView, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(ovView, onViewTouch, LV_EVENT_PRESSED, nullptr);
  img = lv_img_create(ovView);
  lv_obj_set_pos(img, 0, 0);
  lImgMsg = label(ovView, &t_r18, MUTED, 20, 160, 600);
  lv_obj_set_style_text_align(lImgMsg, LV_TEXT_ALIGN_CENTER, 0);

  ringBox = box(ovView, 12, 12, 400, 48, RED, 12);
  lv_obj_set_style_bg_opa(ringBox, LV_OPA_90, 0);
  lRing = label(ringBox, &t_b20, FG, 14, 0, 0);
  lv_obj_align(lRing, LV_ALIGN_LEFT_MID, 14, 0);

  lLive = label(ovView, &f_r14, FG, 0, 0);
  lv_obj_set_style_bg_color(lLive, lv_color_hex(0x000000), 0);
  lv_obj_set_style_bg_opa(lLive, LV_OPA_60, 0);
  lv_obj_set_style_pad_hor(lLive, 8, 0); lv_obj_set_style_pad_ver(lLive, 3, 0);
  lv_obj_set_style_radius(lLive, 6, 0);

  lv_obj_t* bottom = box(ovView, 0, T_IMG_H, 640, G_H - T_IMG_H, BG, 0);
  lFace = label(bottom, &t_b28, FG, 22, 18, 600, LV_LABEL_LONG_DOT);
  lFaceSub = label(bottom, &t_r18, MUTED, 22, 64, 600, LV_LABEL_LONG_DOT);

  lv_obj_t* side = box(ovView, 640, 0, 160, G_H, BG, 0);
  lVLock = label(side, &f_rb16, MUTED, 12, 12, 136);
  lv_obj_set_style_text_align(lVLock, LV_TEXT_ALIGN_CENTER, 0);
  vOpen = button(side, I_DOOROPEN "\nÖffnen", 12, 60, 136, 168, onViewOpen, RED, &t_b28);
  vSwitch = button(side, I_SWITCH "\nKamera", 12, 240, 136, 104, onViewSwitch, CARD2);
  vClose = button(side, I_CLOSE "\nSchließen", 12, 356, 136, 112, onViewClose, CARD2);
  show(ovView, false);
}

static void renderView() {
  tuerDataLock();
  TuerData& d = tuerData();
  TLock l = d.lock;
  bool control = d.control;
  String camName = vCam; bool camOnline = true;
  for (auto& c : d.cams) if (c.id == vCam) { camName = c.name; camOnline = c.online; }
  size_t ncam = d.cams.size();
  std::vector<String> faces;
  for (auto& f : d.faces) if (f.cam == vCam) faces.push_back(f.known ? f.name : String(""));
  uint32_t camAt = d.camAt; String camErr = d.camErr; float fps = d.fps;
  tuerDataUnlock();

  // Klingel-Hinweis
  show(ringBox, vRing);
  if (vRing) {
    time_t now = time(nullptr) - (millis() - vRingAt) / 1000;
    setText(lRing, I_BELL "  Es klingelt · " + (vRingName.length() ? vRingName : String("Klingel")) +
            (gTimeValid() ? " · " + gHHMM(now) : String("")));
    lv_obj_update_layout(lRing);
    lv_obj_set_width(ringBox, min<int>(616, lv_obj_get_width(lRing) + 28));
  }
  // Bildzustand
  String live;
  if (camAt && imgShown) {
    uint32_t age = (millis() - camAt) / 1000;
    live = camName + (age < 4 ? String(" · live") + (fps > 0 ? " " + String(fps, 1) + " B/s" : String("")) : " · Bild " + String(age) + " s alt");
  } else live = camName;
  setText(lLive, live);
  lv_obj_update_layout(lLive);
  lv_obj_set_pos(lLive, 640 - lv_obj_get_width(lLive) - 10, T_IMG_H - lv_obj_get_height(lLive) - 10);
  if (!imgShown) setText(lImgMsg, camErr.length() ? I_WARN "  " + camErr : (camOnline ? String("Bild wird geladen …") : camName + " ist offline"));
  show(lImgMsg, !imgShown);
  // Person
  if (!faces.empty()) {
    bool anyKnown = false; for (auto& f : faces) if (f.length()) anyKnown = true;
    setText(lFace, String(anyKnown ? I_USERCHK "  " : I_USER "  ") + joinFaces(faces));
    setColor(lFace, anyKnown ? 0x7FD9A4 : 0xF2CF73);
    setText(lFaceSub, anyKnown ? "Gesicht erkannt" : "Gesicht nicht erkannt");
  } else {
    setText(lFace, vRing ? "Besuch an der Tür" : camName);
    setColor(lFace, FG);
    setText(lFaceSub, "Keine Person erkannt");
  }
  // Schloss
  String ls = l.ok ? cap(l.txt) : String("");
  if (l.ok && l.pending.length()) ls += "\nBefehl wartet";
  else if (l.ok && l.sleep) ls += "\nschläft";
  setText(lVLock, ls);
  enable(vOpen, l.ok && control);
  show(vSwitch, ncam > 1);
}

// Neues Kamerabild (aus dem Kamera-Task, mit gastUiLock)
void tuerUiImage(uint16_t* px, int w, int h) {
  if (!vOpenNow) return;
  dscIdx ^= 1;
  lv_img_dsc_t& d = dsc[dscIdx];
  memset(&d, 0, sizeof d);
  d.header.always_zero = 0; d.header.cf = LV_IMG_CF_TRUE_COLOR; d.header.w = w; d.header.h = h;
  d.data_size = w * h * 2; d.data = (const uint8_t*)px;
  lv_img_set_src(img, &d);
  show(img, true);
  lv_obj_set_pos(img, (640 - w) / 2, (T_IMG_H - h) / 2);
  if (!imgShown) { imgShown = true; show(lImgMsg, false); }
}

void tuerUiShowCam(const String& cam, int sec) {
  tuerDataLock(); reqCam = cam; reqSec = sec; reqNo++; tuerDataUnlock();
}
bool tuerUiViewOpen() { return vOpenNow; }

// ======================= PIN / Rueckfrage =======================
static void pinRender() {
  String s;
  for (int i = 0; i < pinLen; i++) s += i ? " \xE2\x80\xA2" : "\xE2\x80\xA2";
  setText(lPinDots, pinLen ? s : String(""));
}

static void closePin() {
  memset(pinBuf, 0, sizeof pinBuf); pinLen = 0;
  show(ovPin, false);
  tuerKeepOn = vOpenNow;
}

static void pinShow(int m) {         // 0 PIN-Block, 1 Rueckfrage, 2 Ergebnis
  bool pin; tuerDataLock(); pin = tuerData().pin; tuerDataUnlock();
  show(pinPad, m == 0); show(lPinDots, m == 0);
  show(pinConfirm, m == 1); show(pinResult, m == 2);
  show(lPinMsg, m != 2);
  if (m == 0) setText(lPinMsg, pinLen ? "" : "PIN eingeben");
  if (m == 1) setText(lPinMsg, pinV == "unlatch" ? "Die Tür wird entriegelt und geöffnet." : "Das Schloss wird aufgeschlossen.");
  setColor(lPinMsg, MUTED);
  (void)pin;
}

static void openPin(const String& v) {
  bool pin, ok, control;
  tuerDataLock(); pin = tuerData().pin; ok = tuerData().lock.ok; control = tuerData().control; tuerDataUnlock();
  if (!ok) { showToast(I_WARN "  Kein Schloss in der Tafel"); return; }
  if (!control) { showToast(I_WARN "  Tafel nur zur Anzeige"); return; }
  pinV = v; memset(pinBuf, 0, sizeof pinBuf); pinLen = 0; pinActNo = 0;
  setText(lPinT, v == "unlatch" ? I_DOOROPEN "  Tür öffnen" : I_UNLOCK "  Aufschließen");
  btnText(lv_obj_get_child(pinConfirm, 1), v == "unlatch" ? I_DOOROPEN "  Öffnen" : I_UNLOCK "  Aufschließen");
  pinRender();
  pinShow(pin ? 0 : 1);
  show(ovPin, true); lv_obj_move_foreground(ovPin);
  tuerKeepOn = true;
  tuerWakeUi();
}

static void sendAction() {
  String p(pinBuf);
  tuerAction(pinV, p);
  for (size_t i = 0; i < p.length(); i++) p[i] = '0';
  memset(pinBuf, 0, sizeof pinBuf); pinLen = 0; pinRender();
  tuerDataLock(); pinActNo = tuerData().actNo; tuerDataUnlock();
  setText(lResIc, I_SYNC); setColor(lResIc, FG);
  setText(lResTxt, pinV == "unlatch" ? "Wird geöffnet …" : "Wird aufgeschlossen …");
  show(bResClose, false);
  pinShow(2);
}

static void onKey(lv_event_t* e) {
  int k = (int)(intptr_t)lv_event_get_user_data(e);
  gs.lastTouch = millis();
  if (k >= 0 && k <= 9) { if (pinLen < 8) { pinBuf[pinLen++] = '0' + k; pinBuf[pinLen] = 0; } }
  else if (k == 10) { if (pinLen) pinBuf[--pinLen] = 0; }
  else if (k == 11) { if (pinLen >= 4) { sendAction(); return; } setText(lPinMsg, "Mindestens 4 Ziffern"); setColor(lPinMsg, AMBER); return; }
  setText(lPinMsg, pinLen ? "" : "PIN eingeben"); setColor(lPinMsg, MUTED);
  pinRender();
}
static void onPinClose(lv_event_t*) { closePin(); }
static void onConfirm(lv_event_t*) { sendAction(); }

static void buildPin() {
  ovPin = box(lv_layer_top(), 0, 0, G_W, G_H, 0x000000, 0);
  lv_obj_set_style_bg_opa(ovPin, LV_OPA_80, 0);
  lv_obj_add_flag(ovPin, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_t* c = box(ovPin, 180, 8, 440, 464, CARD, 20);
  lPinT = label(c, &t_b28, FG, 24, 20, 330, LV_LABEL_LONG_DOT);
  button(c, I_CLOSE, 372, 12, 56, 52, onPinClose, CARD2);
  lPinDots = label(c, &t_b40, FG, 24, 64, 392);
  lv_obj_set_style_text_align(lPinDots, LV_TEXT_ALIGN_CENTER, 0);
  lPinMsg = label(c, &t_r18, MUTED, 24, 112, 392);
  lv_obj_set_style_text_align(lPinMsg, LV_TEXT_ALIGN_CENTER, 0);

  pinPad = lv_obj_create(c); lv_obj_remove_style_all(pinPad);
  lv_obj_set_pos(pinPad, 24, 140); lv_obj_set_size(pinPad, 392, 310); lv_obj_clear_flag(pinPad, LV_OBJ_FLAG_SCROLLABLE);
  static const char* keys[12] = {"1", "2", "3", "4", "5", "6", "7", "8", "9", I_BKSP, "0", I_CHECK};
  static const int code[12] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0, 11};
  for (int i = 0; i < 12; i++) {
    int r = i / 3, col = i % 3;
    button(pinPad, keys[i], col * 134, r * 78, 124, 68, onKey, i == 11 ? GREEN : CARD2, &t_b40, (void*)(intptr_t)code[i]);
  }

  pinConfirm = lv_obj_create(c); lv_obj_remove_style_all(pinConfirm);
  lv_obj_set_pos(pinConfirm, 24, 300); lv_obj_set_size(pinConfirm, 392, 140); lv_obj_clear_flag(pinConfirm, LV_OBJ_FLAG_SCROLLABLE);
  button(pinConfirm, "Abbrechen", 0, 40, 186, 88, onPinClose, CARD2);
  button(pinConfirm, I_DOOROPEN "  Öffnen", 206, 40, 186, 88, onConfirm, RED);

  pinResult = lv_obj_create(c); lv_obj_remove_style_all(pinResult);
  lv_obj_set_pos(pinResult, 24, 90); lv_obj_set_size(pinResult, 392, 360); lv_obj_clear_flag(pinResult, LV_OBJ_FLAG_SCROLLABLE);
  lResIc = label(pinResult, &t_i64, FG, 0, 30, 392);
  lv_obj_set_style_text_align(lResIc, LV_TEXT_ALIGN_CENTER, 0);
  lResTxt = label(pinResult, &t_b20, FG, 0, 130, 392);
  lv_obj_set_style_text_align(lResTxt, LV_TEXT_ALIGN_CENTER, 0);
  bResClose = button(pinResult, "Schließen", 103, 270, 186, 72, onPinClose, CARD2);
  show(ovPin, false);
}

static void pinTick() {
  if (!shown(ovPin)) return;
  if (pinActNo) {
    String st, msg; uint32_t no;
    tuerDataLock(); st = tuerData().actState; msg = tuerData().actMsg; no = tuerData().actNo; tuerDataUnlock();
    if (no != pinActNo || st == "busy") return;
    pinActNo = 0;
    if (st == "ok" || st == "queued") {
      setText(lResIc, I_CHECK); setColor(lResIc, 0x7FD9A4);
      setText(lResTxt, st == "queued" ? "Schloss schläft – es führt den Befehl beim Aufwachen aus"
                                      : (pinV == "unlatch" ? "Tür wird geöffnet" : "Wird aufgeschlossen"));
      show(bResClose, false);
      pinResAt = millis();
    } else if (st == "pin") {
      pinShow(0);
      setText(lPinMsg, msg); setColor(lPinMsg, RED);
    } else {
      setText(lResIc, I_WARN); setColor(lResIc, RED);
      setText(lResTxt, msg.length() ? msg : String("Fehler"));
      show(bResClose, true);
    }
  }
  if (pinResAt && millis() - pinResAt > 2500) { pinResAt = 0; closePin(); }
}

// ======================= Einrichtung, Update, Info =======================
static void buildSetup() {
  ovSetup = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_t* t = label(ovSetup, &t_b28, FG, 40, 40, 460);
  lv_label_set_text(t, "Türspion einrichten");
  lSetupSteps = label(ovSetup, &t_r18, FG, 40, 100, 440);
  lv_obj_set_style_text_line_space(lSetupSteps, 8, 0);
  qrSetup = lv_qrcode_create(ovSetup, 220, lv_color_hex(0x000000), lv_color_hex(0xFFFFFF));
  lv_obj_set_pos(qrSetup, 530, 110);
  lv_obj_set_style_border_color(qrSetup, lv_color_hex(0xFFFFFF), 0);
  lv_obj_set_style_border_width(qrSetup, 8, 0);
  show(ovSetup, false);

  ovUpdate = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_t* u = label(ovUpdate, &t_b28, FG, 0, 0);
  lv_label_set_text(u, I_SYNC "  Update wird installiert …");
  lv_obj_center(u);
  show(ovUpdate, false);
}

static void renderSetup() {
  String ap = gs.apSsid;
  String s = "1.  Mit dem WLAN „" + ap + "“ verbinden\n      (QR-Code rechts scannen)\n"
             "2.  Im Browser http://192.168.33.1 öffnen\n"
             "3.  WLAN wählen und speichern\n"
             "4.  In der Pagurus Cloud unter Einstellungen /\n      Wandtafeln eine Tafel mit Kamera und Nuki\n"
             "      anlegen und an dieses Gerät binden";
  setText(lSetupSteps, s);
  String q = "WIFI:T:nopass;S:" + ap + ";;";
  lv_qrcode_update(qrSetup, q.c_str(), q.length());
}

static void onInfoClose(lv_event_t*) { show(ovInfo, false); }
static void buildInfo() {
  ovInfo = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovInfo, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_t* t = label(ovInfo, &t_b28, FG, 40, 30, 600);
  lv_label_set_text(t, "Geräteinfo");
  lInfo = label(ovInfo, &f_r16, FG, 40, 86, 720);
  lv_obj_set_style_text_line_space(lInfo, 6, 0);
  button(ovInfo, I_SYNC "  Cloud neu fragen", 40, 400, 260, 56, [](lv_event_t*) { tuerNetRefresh(); }, CARD2);
  button(ovInfo, I_CLOSE "  Schließen", 560, 400, 200, 56, onInfoClose, CARD2);
  show(ovInfo, false);
}

static void renderInfo() {
  tuerDataLock();
  TuerData& d = tuerData();
  String s = "Gerät: " + String(gs.devId) + "\nFirmware: Pagurus OS " + gs.ver +
             "\nIP: " + (gs.staUp ? String(gs.ip) : String("kein WLAN")) + (gs.mqUp ? "   MQTT verbunden" : "   MQTT getrennt") +
             "\nCloud: " + tuerDoorUrl() + "\nZustand: " + (d.ok ? "verbunden" + String(d.panel.length() ? " · Tafel „" + d.panel + "“" : String("")) : (d.err.length() ? d.err : String("–"))) +
             "\nSchloss: " + (d.lock.ok ? d.lock.name + " (" + d.lock.id + ")" : String("keins")) +
             "\nKameras: " + String((int)d.cams.size()) + (d.pin ? "   Tür-PIN: ja" : "   Tür-PIN: nein") +
             "\nBild: " + (d.camFrames ? String(d.camW) + "×" + d.camH + ", holen " + d.getMs + " ms, dekodieren " + d.decMs + " ms" : String("–")) +
             "\nSpeicher: " + String(ESP.getFreeHeap() / 1024) + " KB intern, " + String(ESP.getFreePsram() / 1024) + " KB PSRAM";
  tuerDataUnlock();
  setText(lInfo, s);
}

// ======================= Takt =======================
static void tick(lv_timer_t*) {
  bool setup = !gs.staUp && (gs.apActive || !gs.hasSsid);
  if (setup != shown(ovSetup)) { show(ovSetup, setup); if (setup) { renderSetup(); lv_obj_move_foreground(ovSetup); } }
  if (gs.updating != shown(ovUpdate)) { show(ovUpdate, gs.updating); if (gs.updating) lv_obj_move_foreground(ovUpdate); }

  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  if (lt.tm_min != lastMin) { lastMin = lt.tm_min; renderClock(); seenVer = 0xFFFFFFFF; }

  uint32_t ver, ringNo, rq; String rcam; int rsec = 0; std::vector<String> rcams; String rname; uint32_t rAt = 0;
  tuerDataLock();
  TuerData& d = tuerData();
  ver = d.ver; ringNo = d.ringNo; rcams = d.ringCams; rname = d.ringName; rAt = d.ringAt;
  rq = reqNo; rcam = reqCam; rsec = reqSec;
  String first = d.cams.empty() ? String("") : d.cams[0].id;
  bool known = false; for (auto& c : d.cams) for (auto& r : rcams) if (c.id == r && !known) { known = true; first = c.id; }
  tuerDataUnlock();

  if (ringNo != seenRing) {
    bool firstRun = seenRing == 0 && millis() - rAt > 30000;
    seenRing = ringNo;
    if (!firstRun) {
      vRingName = rname; vRingAt = rAt;
      if (first.length()) openView(first, true, tc.ringSec);
      else { showToast(I_BELL "  Es klingelt – " + rname, RED, 15000); tuerWakeUi(); }
    }
  }
  if (rq != reqSeen) {
    reqSeen = rq;
    String c = rcam.length() ? rcam : first;
    if (c.length()) openView(c, false, rsec > 0 ? rsec : tc.viewSec);
  }
  if (ver != seenVer) { seenVer = ver; renderHome(); }

  static uint32_t viewAt = 0;
  if (vOpenNow && millis() - viewAt > 500) { viewAt = millis(); renderView(); }
  if (vOpenNow && !shown(ovPin) && (int32_t)(millis() - vUntil) > 0) closeView();
  if (vOpenNow && vRing && millis() - vRingAt > (uint32_t)tc.ringSec * 1000 + 5000) vRing = false;

  pinTick();
  uint32_t actNo; String st, msg;
  tuerDataLock(); actNo = tuerData().actNo; st = tuerData().actState; msg = tuerData().actMsg; tuerDataUnlock();
  if (actNo != seenAct && st != "busy") {
    seenAct = actNo;
    if (!shown(ovPin)) {                                  // Abschliessen (ohne PIN-Fenster)
      if (st == "ok") showToast(I_LOCK "  Wird abgeschlossen", GREEN);
      else if (st == "queued") showToast(I_MOON "  Schloss schläft – schließt beim Aufwachen ab", CARD2, 5000);
      else showToast(I_WARN "  " + msg, RED, 6000);
    }
  }
  if (toastUntil && (int32_t)(millis() - toastUntil) > 0) { toastUntil = 0; show(toast, false); }
  static uint32_t infoAt = 0;
  if (shown(ovInfo) && millis() - infoAt > 1000) { infoAt = millis(); renderInfo(); }
}

// Wird von gastHwBegin() unter gastUiLock() aufgerufen (Name aus der Gaesteanzeige)
void gastUiBegin() {
  buildHome();
  buildView();
  buildPin();
  buildInfo();
  buildSetup();
  toast = box(lv_layer_top(), 0, 0, 10, 10, CARD2, 12);
  lv_obj_set_size(toast, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
  lv_obj_set_style_pad_hor(toast, 20, 0); lv_obj_set_style_pad_ver(toast, 12, 0);
  label(toast, &t_b20, FG, 0, 0, 0);
  show(toast, false);
  renderClock();
  renderHome();
  lv_timer_create(tick, 200, nullptr);
}
