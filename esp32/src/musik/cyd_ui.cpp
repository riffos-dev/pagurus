// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Musik-Fernbedienung – Oberflaeche fuer das kleine CYD (LVGL 8, 320x240, dunkel, resistiver Touch):
//   oben:     Ziel (antippen = wechseln), Ein/Aus (Receiver), Uhr (5x tippen = Geraeteinfo + Touch einstellen)
//   Jetzt:    Cover, Titel/Kuenstler/Album, Fortschritt (Suchlauf), Zurueck/Play-Pause/Weiter, Lautstaerke (-/+ halten,
//             Zahl antippen = stumm)
//   Listen:   Favoriten, Radio, Bibliothek, Warteschlange – seitenweise (60), nur die sichtbaren Zeilen sind Widgets
//   Suche:    eigene Bildschirmtastatur (mit Umlauten)
// Gleiche Datenschnittstelle wie die grosse Anzeige (musik_ui.cpp). Alles laeuft im LVGL-Task bzw. unter gastUiLock().
#include "musik.h"
#include "lvgl.h"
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
#define I_PREV     "\xEF\x81\x88"
#define I_NEXT     "\xEF\x81\x91"
#define I_MUTE     "\xEF\x9A\xA9"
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

#define TOP_H   32
#define NAV_Y   200
#define ROW_H   42
#define LIST_Y  38
#define LIST_H  (NAV_Y - LIST_Y - 2)
#define POOL_N  (LIST_H / ROW_H + 2)               // sichtbare Zeilen + eine
#define BAR_X   52
#define BAR_W   216

static lv_obj_t *scr, *pTop, *bTarget, *lTarget, *bPower, *lClock, *pNow, *pList, *nav[5];
static lv_obj_t *cBox, *imgCover, *lNoCover, *lSrc, *lTitle, *lArtist, *lAlbum;
static lv_obj_t *progBg, *progFill, *lPos, *lDur, *seekZone;
static lv_obj_t *bPrev, *bPlay, *bNext, *bVolDn, *bVol, *bVolUp;
static lv_obj_t *lListT, *bCtx, *listBox, *spacer, *lListMsg;
static lv_obj_t *ovKb, *lKbText, *ovInfo, *lInfo, *ovSetup, *lSetup, *qrSetup, *ovUpdate, *ovCal, *calX, *lCal, *toast;

struct Row { lv_obj_t *box, *ic, *t, *s; int idx; };
static Row rows[POOL_N];
static int listN = 0, listRows = 0;                // Eintraege der Seite, Zeilen samt „Vorherige/Weitere“
static bool hasPrev = false, hasMore = false;
static int listOff = 0, listTotal = 0, curRow = -1;

static lv_img_dsc_t cdsc;
static uint32_t seenVer = 0xFFFFFFFF, seenList = 0, seenAct = 0, toastUntil = 0, clockTaps = 0, clockTapAt = 0;
static int lastMin = -1;
static bool seekDrag = false, listWant = false;
struct LS { String k, id, q; int off; };
static std::vector<LS> stack;
static String kbText, curState;
static int volWant = -1; static uint32_t volAt = 0, volSentAt = 0;   // -/+ sammeln, dann einmal senden
static int calStep = -1; static int calPx[2], calPy[2];

// ======================= Bausteine =======================
static lv_obj_t* box(lv_obj_t* par, int x, int y, int w, int h, uint32_t bg, int radius = 8) {
  lv_obj_t* o = lv_obj_create(par);
  lv_obj_remove_style_all(o);
  lv_obj_set_pos(o, x, y); lv_obj_set_size(o, w, h);
  lv_obj_set_style_bg_color(o, lv_color_hex(bg), 0); lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
  lv_obj_set_style_radius(o, radius, 0);
  lv_obj_clear_flag(o, LV_OBJ_FLAG_SCROLLABLE);
  return o;
}
static lv_obj_t* label(lv_obj_t* par, const lv_font_t* f, uint32_t col, int x, int y, int w = 0, int lines = 1) {
  lv_obj_t* l = lv_label_create(par);
  lv_obj_set_style_text_font(l, f, 0);
  lv_obj_set_style_text_color(l, lv_color_hex(col), 0);
  lv_obj_set_pos(l, x, y);
  if (w > 0) {
    lv_obj_set_width(l, w);
    if (lines > 0) { lv_label_set_long_mode(l, LV_LABEL_LONG_DOT); lv_obj_set_height(l, lines * lv_font_get_line_height(f)); }
  }
  lv_label_set_text(l, "");
  lv_obj_clear_flag(l, LV_OBJ_FLAG_CLICKABLE);
  return l;
}
static void setText(lv_obj_t* l, const String& s) {
  const char* cur = lv_label_get_text(l);
  // gekuerzte Texte (LONG_DOT) enthalten Punkte statt Buchstaben: dann einfach neu setzen
  if (!cur || strcmp(cur, s.c_str())) lv_label_set_text(l, s.c_str());
}
static void setColor(lv_obj_t* o, uint32_t c) { lv_obj_set_style_text_color(o, lv_color_hex(c), 0); }
static void setBg(lv_obj_t* o, uint32_t c) { lv_obj_set_style_bg_color(o, lv_color_hex(c), 0); }
static bool shown(lv_obj_t* o) { return !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN); }
static void show(lv_obj_t* o, bool on) {
  if (on == shown(o)) return;
  if (on) lv_obj_clear_flag(o, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(o, LV_OBJ_FLAG_HIDDEN);
}
static void enable(lv_obj_t* b, bool on) {
  if (on) lv_obj_clear_state(b, LV_STATE_DISABLED); else lv_obj_add_state(b, LV_STATE_DISABLED);
  lv_obj_set_style_opa(b, on ? LV_OPA_COVER : LV_OPA_40, 0);
}
static lv_obj_t* button(lv_obj_t* par, const char* t, int x, int y, int w, int h, lv_event_cb_t cb, uint32_t bg,
                        const lv_font_t* f = &c_b16, void* ud = nullptr) {
  lv_obj_t* b = box(par, x, y, w, h, bg);
  lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(b, LV_OPA_50, LV_STATE_PRESSED);
  lv_obj_t* l = label(b, f, FG, 0, 0);
  lv_label_set_text(l, t);
  lv_obj_center(l);
  if (cb) lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, ud);
  return b;
}
static void btnText(lv_obj_t* b, const String& t) { lv_obj_t* l = lv_obj_get_child(b, 0); setText(l, t); lv_obj_center(l); }

static void showToast(const String& t, uint32_t col = CARD2, uint32_t ms = 3500) {
  setText(lv_obj_get_child(toast, 0), t);
  setBg(toast, col);
  lv_obj_update_layout(toast);
  lv_obj_align(toast, LV_ALIGN_BOTTOM_MID, 0, -46);
  show(toast, true); lv_obj_move_foreground(toast);
  toastUntil = millis() + ms;
}
static String mmss(int s) { if (s < 0) s = 0; char b[12]; snprintf(b, sizeof b, "%d:%02d", s / 60, s % 60); return b; }
static bool canAct() {
  bool c, ok; tuerDataLock(); c = tuerData().control; ok = tuerData().ok; tuerDataUnlock();
  if (!ok) { showToast(I_WARN "  Keine Verbindung zur Cloud", RED); return false; }
  if (!c) { showToast(I_WARN "  In der Cloud bei dieser Tafel „Schalten erlaubt“ einschalten", AMBER, 5000); return false; }
  return true;
}
static MNow nowCopy() { tuerDataLock(); MNow n = tuerData().now; tuerDataUnlock(); return n; }

// ======================= Seiten =======================
static void openList(const String& k, const String& id = "", const String& q = "", int off = 0, bool push = true);
static void openKb();

static void setNav(int p) { for (int i = 0; i < 5; i++) setBg(nav[i], i == p ? BLUE : CARD); }
static void setPage(int p) {
  setNav(p);
  show(pNow, p == 0); show(pTop, p == 0); show(pList, p != 0);
  if (p == 0) { listWant = false; return; }
  stack.clear();
  if (p == 4) { int i = nowCopy().i; openList("queue", "", "", i > 0 ? (i - 1) / M_LIST_MAX * M_LIST_MAX : 0); }
  else openList(p == 1 ? "fav" : p == 2 ? "radio" : "lib");
}
static void onNav(lv_event_t* e) { setPage((int)(intptr_t)lv_event_get_user_data(e)); }
static void openExtra(const char* k) { stack.clear(); setNav(-1); show(pNow, false); show(pTop, false); show(pList, true); openList(k); }

// ======================= Jetzt =======================
static void onPlay(lv_event_t*) { if (canAct()) { musikAct("toggle"); btnText(bPlay, curState == "play" ? I_PLAY : I_PAUSE); } }
static void onPrev(lv_event_t*) { if (canAct()) musikAct("prev"); }
static void onNext(lv_event_t*) { if (canAct()) musikAct("next"); }
static void onPower(lv_event_t*) { if (canAct()) musikAct("power", nowCopy().power ? "0" : "1", -1, false, true); }
static void onMute(lv_event_t*) { if (canAct()) musikAct("mute", nowCopy().mute ? "0" : "1", -1, false, true); }
static void onTarget(lv_event_t*) { openExtra("targets"); }
static void onTitle(lv_event_t*) { if (nowCopy().n > 0) setPage(4); }

static void onVol(lv_event_t* e) {                   // tippen = 1 Schritt, halten = laufend
  lv_event_code_t c = lv_event_get_code(e);
  if (c != LV_EVENT_PRESSED && c != LV_EVENT_LONG_PRESSED_REPEAT) return;
  if (c == LV_EVENT_PRESSED && !canAct()) return;
  MNow n = nowCopy();
  if (n.vol < 0) return;
  int d = (int)(intptr_t)lv_event_get_user_data(e) * max(1, n.step);
  volWant = constrain((volWant >= 0 ? volWant : n.vol) + d, 0, n.vmax);
  volAt = millis();
  btnText(bVol, String(volWant));
}

static void onSeek(lv_event_t* e) {
  lv_event_code_t c = lv_event_get_code(e);
  lv_indev_t* in = lv_indev_get_act();
  if (!in) return;
  int d = nowCopy().d;
  if (d <= 0) return;
  lv_point_t p; lv_indev_get_point(in, &p);
  int sec = constrain((int)((long)(p.x - BAR_X) * d / BAR_W), 0, d);
  if (c == LV_EVENT_PRESSED || c == LV_EVENT_PRESSING) {
    seekDrag = true;
    setText(lPos, mmss(sec));
    lv_obj_set_width(progFill, max(6, (int)((long)sec * BAR_W / d)));
  } else if (c == LV_EVENT_RELEASED || c == LV_EVENT_PRESS_LOST) {
    seekDrag = false;
    if (!canAct()) return;
    tuerDataLock(); tuerData().now.pos = sec; tuerData().now.posAt = millis(); tuerDataUnlock();
    musikAct("seek", String(sec), -1, false, true);
  }
}

static void buildNow() {
  pNow = box(scr, 0, TOP_H, G_W, NAV_Y - TOP_H, BG, 0);
  cBox = box(pNow, 6, 4, M_COVER, M_COVER, CARD, 0);
  imgCover = lv_img_create(cBox);
  show(imgCover, false);
  lNoCover = label(cBox, &c_i28, MUTED, 0, 0);
  lv_label_set_text(lNoCover, I_MUSIC);
  lv_obj_center(lNoCover);

  const int X = 114, W = 202;
  lv_obj_t* tb = box(pNow, X, 2, W, 104, BG, 0);              // Titelbereich: antippen = Warteschlange
  lv_obj_add_flag(tb, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(tb, onTitle, LV_EVENT_CLICKED, nullptr);
  lSrc = label(tb, &c_r14, MUTED, 0, 0, W);
  lTitle = label(tb, &c_b19, FG, 0, 19, W, 2);
  lArtist = label(tb, &c_r14, FG, 0, 67, W);
  lAlbum = label(tb, &c_r14, MUTED, 0, 86, W);

  lPos = label(pNow, &c_r14, MUTED, 4, 108, 46);
  lDur = label(pNow, &c_r14, MUTED, G_W - 50, 108, 46);
  lv_obj_set_style_text_align(lDur, LV_TEXT_ALIGN_RIGHT, 0);
  progBg = box(pNow, BAR_X, 113, BAR_W, 6, CARD2, 3);
  progFill = box(progBg, 0, 0, 6, 6, BLUE, 3);
  seekZone = box(pNow, BAR_X - 10, 105, BAR_W + 20, 19, BG, 0);
  lv_obj_set_style_bg_opa(seekZone, LV_OPA_TRANSP, 0);
  lv_obj_add_flag(seekZone, LV_OBJ_FLAG_CLICKABLE);
  for (lv_event_code_t c : {LV_EVENT_PRESSED, LV_EVENT_PRESSING, LV_EVENT_RELEASED, LV_EVENT_PRESS_LOST})
    lv_obj_add_event_cb(seekZone, onSeek, c, nullptr);

  const int y = 126, h = 39;
  bPrev = button(pNow, I_PREV, 4, y, 50, h, onPrev, CARD2);
  bPlay = button(pNow, I_PLAY, 58, y, 66, h, onPlay, BLUE, &c_i28);
  bNext = button(pNow, I_NEXT, 128, y, 50, h, onNext, CARD2);
  bVolDn = button(pNow, I_MINUS, 190, y, 40, h, nullptr, CARD2);
  bVol = button(pNow, "", 234, y, 38, h, onMute, CARD);
  bVolUp = button(pNow, I_PLUS, 276, y, 40, h, nullptr, CARD2);
  lv_obj_add_event_cb(bVolDn, onVol, LV_EVENT_ALL, (void*)(intptr_t)-1);
  lv_obj_add_event_cb(bVolUp, onVol, LV_EVENT_ALL, (void*)(intptr_t)1);
}

static void renderNow() {
  tuerDataLock();
  TuerData& d = tuerData();
  MNow n = d.now;
  String name, err = d.err; bool ok = d.ok, on = false; String sel = d.sel; int nt = d.targets.size();
  for (auto& t : d.targets) if (t.id == sel) { name = t.n; on = t.on; }
  tuerDataUnlock();
  bool isD = n.id.startsWith("denon-"), isC = n.id.startsWith("cast-");
  setText(lTarget, String(I_HEADPH "  ") + (name.length() ? name : String("kein Ziel")) + (nt > 1 ? "  " I_DOWN : ""));

  // Zeile ueber dem Titel: Stoerung, sonst Quelle
  String src = n.src; uint32_t col = MUTED;
  if (n.n > 0) src += " · " + String(n.i) + "/" + String(n.n);
  if (n.state == "off") src = "Aus (Standby)";
  if (!gs.staUp) { src = I_WIFI "  kein WLAN"; col = RED; }
  else if (!ok) { src = err.length() ? I_WARN "  keine Cloud" : "Verbinde …"; col = err.length() ? RED : MUTED; }
  else if (!sel.length()) { src = "kein Ziel gewählt"; col = AMBER; }
  else if (!on) { src = I_WARN "  Ziel nicht erreichbar"; col = AMBER; }
  else if (n.err.length()) { src = I_WARN "  " + n.err; col = AMBER; }
  setText(lSrc, src); setColor(lSrc, col);

  curState = n.state;
  String t = n.t, a = n.a, al = n.al;
  if (!ok && err.startsWith("Tafel unbekannt")) { t = "Tafel fehlt"; a = "In der Cloud eine Wandtafel"; al = "an dieses Gerät binden"; }
  else if (!ok && err.length()) { t = err; a = al = ""; }     // Fehlertext der Cloud im Titelfeld lesbar
  else if (!t.length()) t = n.state == "off" ? String("") : (n.state == "input" ? n.input : String("Nichts ausgewählt"));
  setText(lTitle, t); setText(lArtist, a); setText(lAlbum, al);
  bool prog = n.d > 0;
  show(progBg, prog); show(lPos, prog); show(lDur, prog); show(seekZone, prog);
  setText(lDur, prog ? mmss(n.d) : String(""));
  btnText(bPlay, n.state == "play" ? I_PAUSE : I_PLAY);
  bool act = n.power || !isD;
  enable(bPlay, act && n.state != "input"); enable(bPrev, act); enable(bNext, act);
  show(bPower, isD); setBg(bPower, n.power ? GREEN : CARD2);
  bool vol = n.vol >= 0 && act;
  show(bVolDn, vol); show(bVolUp, vol); show(bVol, vol);
  if (isD || isC) lv_obj_add_flag(bVol, LV_OBJ_FLAG_CLICKABLE); else lv_obj_clear_flag(bVol, LV_OBJ_FLAG_CLICKABLE);
  setBg(bVol, n.mute ? AMBER : CARD);
  if (vol && volWant < 0 && millis() - volSentAt > 1500) btnText(bVol, n.mute ? String(I_MUTE) : String(n.vol));
  if (n.state == "off" && shown(imgCover)) { show(imgCover, false); show(lNoCover, true); }
}

static void renderPos() {
  MNow n = nowCopy();
  if (n.d <= 0 || seekDrag) return;
  int pos = constrain(n.pos + (n.state == "play" ? (int)((millis() - n.posAt) / 1000) : 0), 0, n.d);
  setText(lPos, mmss(pos));
  lv_obj_set_width(progFill, max(6, (int)((long)pos * BAR_W / n.d)));
}

void musikUiCover(uint16_t* px, int w, int h, const String&) {
  if (!px) { show(imgCover, false); show(lNoCover, true); return; }
  memset(&cdsc, 0, sizeof cdsc);
  cdsc.header.cf = LV_IMG_CF_TRUE_COLOR; cdsc.header.w = w; cdsc.header.h = h;
  cdsc.data_size = w * h * 2; cdsc.data = (const uint8_t*)px;
  lv_img_cache_invalidate_src(&cdsc);
  lv_img_set_src(imgCover, &cdsc);
  lv_obj_set_pos(imgCover, (M_COVER - w) / 2, (M_COVER - h) / 2);
  show(imgCover, true); show(lNoCover, false);
  lv_obj_invalidate(imgCover);
}
void musikUiThumb(int, uint16_t*, const String&) {}   // keine Bilder in Listen (Speicher)

// ======================= Listen =======================
static void onBack(lv_event_t*) {
  if (stack.size() > 1) { stack.pop_back(); LS l = stack.back(); openList(l.k, l.id, l.q, l.off, false); }
  else setPage(0);
}
static String ctxKind;                                // Knopf rechts oben: "search" oder "inputs"
static void onCtx(lv_event_t*) { if (ctxKind == "inputs") openList("inputs"); else openKb(); }

static void bindRows();
static void openList(const String& k, const String& id, const String& q, int off, bool push) {
  if (push) stack.push_back({k, id, q, off});
  else if (!stack.empty()) stack.back().off = off;
  listRows = listN = 0; bindRows();
  musikList(k, id, q, off);
  listWant = true;
  setText(lListT, "");
  setText(lListMsg, I_SYNC "  Lade …"); setColor(lListMsg, MUTED); show(lListMsg, true);
  bool inputs = k == "targets" && nowCopy().id.startsWith("denon-");
  bool lib = k == "lib" || k == "artists" || k == "albums" || k == "artist" || k == "album" || k == "search";
  ctxKind = inputs ? "inputs" : "search";
  btnText(bCtx, inputs ? "Eingang" : I_SEARCH);
  show(bCtx, inputs || lib);
}

static const char* kindIcon(const String& k) {
  if (k == "fav") return I_STAR;
  if (k == "radio") return I_RADIO;
  if (k == "random" || k == "shuffle") return I_RANDOM;
  if (k == "albums" || k == "album") return I_CD;
  if (k == "artists" || k == "artist") return I_USER;
  if (k == "search") return I_SEARCH;
  if (k == "track" || k == "song" || k == "qpos") return I_MUSIC;
  if (k == "target") return I_HEADPH;
  return I_RIGHT;
}

static void onRow(lv_event_t* e) {
  int r = rows[(int)(intptr_t)lv_event_get_user_data(e)].idx;
  if (r < 0 || r >= listRows || stack.empty()) return;
  LS l = stack.back();
  if (hasPrev && r == 0) { openList(l.k, l.id, l.q, max(0, listOff - M_LIST_MAX), false); return; }
  if (hasMore && r == listRows - 1) { openList(l.k, l.id, l.q, listOff + listN, false); return; }
  int i = r - (hasPrev ? 1 : 0);
  MItem it;
  tuerDataLock();
  if (i < (int)tuerData().items.size()) it = tuerData().items[i];
  tuerDataUnlock();
  const String& k = it.k;
  if (!k.length()) return;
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
  else if (k == "target") { if (canAct()) { musikAct("target", it.id); showToast(I_CHECK "  „" + it.t + "“", GREEN, 2500); setPage(0); } }
}

// Zeilen-Widgets auf die sichtbaren Eintraege setzen (Zeile r liegt immer im Widget r % POOL_N)
static void bindRows() {
  int first = max(0, (int)lv_obj_get_scroll_y(listBox) / ROW_H);
  for (int r = first; r < first + POOL_N; r++) {
    Row& w = rows[r % POOL_N];
    if (r >= listRows) { show(w.box, false); w.idx = -1; continue; }
    if (w.idx == r) continue;
    w.idx = r;
    String t, s; const char* ic = I_MUSIC;
    if (hasPrev && r == 0) { t = "Vorherige"; s = String(max(0, listOff - M_LIST_MAX) + 1) + "–" + String(listOff); ic = I_LEFT; }
    else if (hasMore && r == listRows - 1) { t = "Weitere"; s = "ab " + String(listOff + listN + 1) + " von " + String(listTotal); ic = I_RIGHT; }
    else {
      int i = r - (hasPrev ? 1 : 0);
      tuerDataLock();
      if (i < (int)tuerData().items.size()) { MItem& it = tuerData().items[i]; t = it.t; s = it.s; ic = kindIcon(it.k); }
      tuerDataUnlock();
    }
    setText(w.t, t); setText(w.s, s); setText(w.ic, ic);
    lv_obj_set_y(w.t, s.length() ? 2 : 10);
    setBg(w.box, r == curRow ? BLUE : CARD); setColor(w.s, r == curRow ? FG : MUTED); setColor(w.ic, r == curRow ? FG : MUTED);
    lv_obj_set_y(w.box, r * ROW_H);
    show(w.box, true);
  }
}
static void onListScroll(lv_event_t*) { bindRows(); }

static void renderList() {
  String title, err, msg;
  tuerDataLock();
  TuerData& d = tuerData();
  title = d.listTitle; err = d.listErr; msg = d.listMsg; listTotal = d.listTotal; listOff = d.listOff; listN = d.items.size();
  int cur = d.now.i - 1;
  tuerDataUnlock();
  setText(lListT, title);
  hasPrev = listOff > 0 && !err.length();
  hasMore = listN > 0 && listOff + listN < listTotal;
  listRows = listN + hasPrev + hasMore;
  curRow = -1;
  if (!stack.empty() && stack.back().k == "queue" && cur >= listOff && cur < listOff + listN) curRow = cur - listOff + hasPrev;
  for (Row& r : rows) r.idx = -1;
  lv_obj_set_y(spacer, max(0, listRows * ROW_H - 3));
  lv_obj_update_layout(listBox);
  int maxY = max(0, listRows * ROW_H - LIST_H);
  int y = curRow > 0 ? (curRow - 1) * ROW_H : hasPrev && curRow < 0 ? ROW_H : 0;
  lv_obj_scroll_to_y(listBox, min(y, maxY), LV_ANIM_OFF);
  bindRows();
  if (err.length()) { setText(lListMsg, I_WARN "  " + err); setColor(lListMsg, RED); show(lListMsg, true); }
  else if (!listN) { setText(lListMsg, msg.length() ? msg : String("Keine Einträge")); setColor(lListMsg, MUTED); show(lListMsg, true); }
  else show(lListMsg, false);
}

static void buildList() {
  pList = box(scr, 0, 0, G_W, NAV_Y, BG, 0);
  button(pList, I_LEFT, 4, 2, 48, 33, onBack, CARD2);
  lListT = label(pList, &c_b16, FG, 60, 9, 172);
  bCtx = button(pList, I_SEARCH, 238, 2, 78, 33, onCtx, CARD2);
  listBox = box(pList, 4, LIST_Y, G_W - 8, LIST_H, BG, 0);
  lv_obj_add_flag(listBox, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_set_scroll_dir(listBox, LV_DIR_VER);
  lv_obj_set_scrollbar_mode(listBox, LV_SCROLLBAR_MODE_ACTIVE);
  lv_obj_set_style_bg_color(listBox, lv_color_hex(MUTED), LV_PART_SCROLLBAR);
  lv_obj_set_style_bg_opa(listBox, LV_OPA_50, LV_PART_SCROLLBAR);
  lv_obj_set_style_width(listBox, 4, LV_PART_SCROLLBAR);
  lv_obj_add_event_cb(listBox, onListScroll, LV_EVENT_SCROLL, nullptr);
  spacer = box(listBox, 0, 0, 1, 1, BG, 0);           // haelt die Hoehe der ganzen Liste
  for (int i = 0; i < POOL_N; i++) {
    Row& r = rows[i];
    r.idx = -1;
    r.box = box(listBox, 0, 0, G_W - 8, ROW_H - 3, CARD, 6);
    lv_obj_add_flag(r.box, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_bg_opa(r.box, LV_OPA_50, LV_STATE_PRESSED);
    lv_obj_add_event_cb(r.box, onRow, LV_EVENT_CLICKED, (void*)(intptr_t)i);
    r.ic = label(r.box, &c_b16, MUTED, 2, 10, 32);
    lv_obj_set_style_text_align(r.ic, LV_TEXT_ALIGN_CENTER, 0);
    r.t = label(r.box, &c_b16, FG, 38, 2, G_W - 54);
    r.s = label(r.box, &c_r14, MUTED, 38, 21, G_W - 54);
    show(r.box, false);
  }
  lListMsg = label(pList, &c_r14, MUTED, 10, 80, G_W - 20, 4);
  lv_obj_set_style_text_align(lListMsg, LV_TEXT_ALIGN_CENTER, 0);
  show(pList, false);
}

// ======================= Suche (Bildschirmtastatur, erst beim ersten Oeffnen angelegt) =======================
static const char* KB[4][12] = {
  {"1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "ß", nullptr},
  {"q", "w", "e", "r", "t", "z", "u", "i", "o", "p", "ü", nullptr},
  {"a", "s", "d", "f", "g", "h", "j", "k", "l", "ö", "ä", nullptr},
  {"y", "x", "c", "v", "b", "n", "m", "-", "'", "&", ".", nullptr}};

static void kbRender() { setText(lKbText, kbText + "_"); }
static void onKey(lv_event_t* e) { if (kbText.length() < 40) kbText += (const char*)lv_event_get_user_data(e); kbRender(); }
static void onKbBk(lv_event_t*) {
  if (!kbText.length()) return;
  int i = kbText.length() - 1;
  while (i > 0 && ((uint8_t)kbText[i] & 0xC0) == 0x80) i--;     // ganzes UTF-8-Zeichen
  kbText.remove(i);
  kbRender();
}
static void onKbSpace(lv_event_t*) { if (kbText.length() && !kbText.endsWith(" ")) kbText += " "; kbRender(); }
static void kbClose() { if (ovKb) { lv_obj_del_async(ovKb); ovKb = nullptr; } }   // Speicher wieder frei
static void onKbClose(lv_event_t*) { kbClose(); }
static void onKbGo(lv_event_t*) {
  String t = kbText; t.trim();
  if (t.length() < 2) { showToast("Mindestens 2 Zeichen"); return; }
  kbClose();
  setNav(3);
  if (stack.empty()) stack.push_back({"lib", "", "", 0});
  openList("search", "", t);
}
static void openKb() {
  if (ovKb) return;
  ovKb = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovKb, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_t* tb = box(ovKb, 3, 3, 262, 34, CARD);
  lKbText = label(tb, &c_b16, FG, 8, 8, 246);
  button(ovKb, I_CLOSE, 269, 3, 48, 34, onKbClose, CARD2);
  const int sx = 29, kw = 27, sy = 40, kh = 37, y0 = 41;
  for (int r = 0; r < 4; r++)
    for (int c = 0; KB[r][c]; c++) button(ovKb, KB[r][c], 1 + c * sx, y0 + r * sy, kw, kh, onKey, CARD2, &c_b16, (void*)KB[r][c]);
  int y = y0 + 4 * sy;
  button(ovKb, I_BKSP, 1, y, 2 * sx + kw, kh, onKbBk, CARD2);
  button(ovKb, "Leer", 1 + 3 * sx, y, 3 * sx + kw, kh, onKbSpace, CARD2);
  button(ovKb, I_SEARCH "  Suchen", 1 + 7 * sx, y, 3 * sx + kw, kh, onKbGo, BLUE);
  kbRender();
}

// ======================= Einrichtung, Update, Info, Touch =======================
static void openSetup() {
  if (ovSetup) return;
  ovSetup = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovSetup, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_t* t = label(ovSetup, &c_b16, FG, 8, 6, 304);
  lv_label_set_text(t, "Musik-Fernbedienung einrichten");
  String ap = gs.apSsid;
  lSetup = label(ovSetup, &c_r14, FG, 8, 32, 176, 0);
  setText(lSetup, "1. WLAN verbinden:\n" + ap + "\n(QR-Code scannen)\n2. Im Browser öffnen:\nhttp://192.168.33.1\n"
                  "3. WLAN wählen, speichern\n4. In der Cloud unter Wandtafeln eine Tafel anlegen und an dieses Gerät binden");
  qrSetup = lv_qrcode_create(ovSetup, 112, lv_color_hex(0x000000), lv_color_hex(0xFFFFFF));
  lv_obj_set_pos(qrSetup, 190, 60);
  lv_obj_set_style_border_color(qrSetup, lv_color_hex(0xFFFFFF), 0);
  lv_obj_set_style_border_width(qrSetup, 6, 0);
  String q = "WIFI:T:nopass;S:" + ap + ";;";
  lv_qrcode_update(qrSetup, q.c_str(), q.length());
}

static void openInfo();
static void calDraw() {
  const int m = 20;
  int x = calStep ? G_W - 1 - m : m, y = calStep ? G_H - 1 - m : m;
  lv_obj_set_pos(calX, x - 10, y - 10);
  setText(lCal, String("Kreuz ") + (calStep + 1) + " von 2 genau antippen");
}
static void onCal(lv_event_t*) {                      // Kreuze bei (20,20) und (299,219); kurz und fest antippen
  int rx, ry; cydTouchRaw(rx, ry);
  if (gc.tSwap) std::swap(rx, ry);
  calPx[calStep] = rx; calPy[calStep] = ry;
  if (++calStep < 2) { calDraw(); return; }
  calStep = -1;
  int dx = calPx[1] - calPx[0], dy = calPy[1] - calPy[0];
  bool ok = abs(dx) > 1200 && abs(dy) > 1200;
  if (ok) {                                           // auf die Bildraender hochrechnen; Spiegelung steckt im Vorzeichen
    const int m = 20;
    int x0 = calPx[0] - (long)dx * m / (G_W - 1 - 2 * m), x1 = calPx[1] + (long)dx * m / (G_W - 1 - 2 * m);
    int y0 = calPy[0] - (long)dy * m / (G_H - 1 - 2 * m), y1 = calPy[1] + (long)dy * m / (G_H - 1 - 2 * m);
    if (gc.rot180) { std::swap(x0, x1); std::swap(y0, y1); }
    tc.tx0 = x0; tc.tx1 = x1; tc.ty0 = y0; tc.ty1 = y1;
    gc.tMirX = gc.tMirY = false;
    tuerSaveCfg();
  }
  lv_obj_del_async(ovCal); ovCal = nullptr;
  showToast(ok ? I_CHECK "  Touch eingestellt" : I_WARN "  Nicht erkannt, bitte wiederholen", ok ? GREEN : RED);
}
static void openCal() {
  if (ovCal) return;
  calStep = 0;
  ovCal = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovCal, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(ovCal, onCal, LV_EVENT_CLICKED, nullptr);
  lCal = label(ovCal, &c_b16, FG, 30, 110, 260);
  lv_obj_set_style_text_align(lCal, LV_TEXT_ALIGN_CENTER, 0);
  calX = box(ovCal, 0, 0, 21, 21, BG, 0);
  lv_obj_clear_flag(calX, LV_OBJ_FLAG_CLICKABLE);
  for (int i = 0; i < 2; i++) {
    lv_obj_t* l = box(calX, i ? 10 : 0, i ? 0 : 10, i ? 1 : 21, i ? 21 : 1, AMBER, 0);
    lv_obj_clear_flag(l, LV_OBJ_FLAG_CLICKABLE);
  }
  calDraw();
}

static void renderInfo() {
  if (!ovInfo) return;
  tuerDataLock();
  TuerData& d = tuerData();
  String s = String(gs.devId) + "\nRiffOS " + gs.ver + "   IP " + (gs.staUp ? String(gs.ip) : String("–")) +
             "\nMQTT " + (gs.mqUp ? "verbunden" : "getrennt") + "   Ziele " + String((int)d.targets.size()) +
             "   Navidrome " + (d.nd ? "ja" : "nein") +
             "\nCloud: " + (d.ok ? "verbunden" + (d.panel.length() ? " · „" + d.panel + "“" : String("")) : (d.err.length() ? d.err : String("–"))) +
             "\nCover: " + (d.coverErr.length() ? d.coverErr : String(d.coverMs) + " ms" + (d.coverSd ? " (SD)" : "")) +
             "   SD-Karte: " + (gs.sdOk ? String(gs.sdMb) + " MB" : String("keine")) +
             "\nSpeicher frei: " + String(ESP.getFreeHeap() / 1024) + " KB, kleinster Stand " + String(ESP.getMinFreeHeap() / 1024) + " KB";
  tuerDataUnlock();
  setText(lInfo, s);
}
static void closeInfo() { if (ovInfo) { lv_obj_del_async(ovInfo); ovInfo = nullptr; } }
static void openInfo() {
  if (ovInfo) return;
  ovInfo = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_add_flag(ovInfo, LV_OBJ_FLAG_CLICKABLE);
  lv_label_set_text(label(ovInfo, &c_b16, FG, 8, 8, 300), "Geräteinfo");
  lInfo = label(ovInfo, &c_r14, FG, 8, 34, 304, 0);
  lv_obj_set_style_text_line_space(lInfo, 3, 0);
  button(ovInfo, "Neu laden", 4, 198, 100, 38, [](lv_event_t*) { tuerNetRefresh(); }, CARD2);
  button(ovInfo, "Touch", 110, 198, 100, 38, [](lv_event_t*) { closeInfo(); openCal(); }, CARD2);
  button(ovInfo, "Schließen", 216, 198, 100, 38, [](lv_event_t*) { closeInfo(); }, CARD2);
  renderInfo();
}

// ======================= Kopf + Navigation =======================
static void renderClock() {
  if (!gTimeValid()) { setText(lClock, "--:--"); return; }
  setText(lClock, gHHMM(time(nullptr)));
}
static void onClock(lv_event_t*) {
  if (millis() - clockTapAt > 1500) clockTaps = 0;
  clockTapAt = millis();
  if (++clockTaps >= 5) { clockTaps = 0; openInfo(); }
}

static void buildTop() {
  scr = lv_scr_act();
  lv_obj_set_style_bg_color(scr, lv_color_hex(BG), 0);
  lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
  lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);
  pTop = box(scr, 0, 0, G_W, TOP_H, BG, 0);
  bTarget = box(pTop, 4, 2, 206, 28, CARD);
  lv_obj_add_flag(bTarget, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_set_style_bg_opa(bTarget, LV_OPA_50, LV_STATE_PRESSED);
  lv_obj_add_event_cb(bTarget, onTarget, LV_EVENT_CLICKED, nullptr);
  lTarget = label(bTarget, &c_b16, FG, 8, 5, 192);
  bPower = button(pTop, I_POWER, 214, 2, 44, 28, onPower, CARD2);
  lv_obj_t* ck = box(pTop, 262, 0, 58, TOP_H, BG, 0);
  lv_obj_add_flag(ck, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(ck, onClock, LV_EVENT_CLICKED, nullptr);
  lClock = label(ck, &c_b16, FG, 0, 7, 54);
  lv_obj_set_style_text_align(lClock, LV_TEXT_ALIGN_RIGHT, 0);
  static const char* names[5] = {I_MUSIC, I_STAR, I_RADIO, I_CD, I_LIST};
  for (int i = 0; i < 5; i++)
    nav[i] = button(scr, names[i], 2 + i * 64, NAV_Y + 1, 60, 38, onNav, i ? CARD : BLUE, &c_b16, (void*)(intptr_t)i);
}

// ======================= Takt =======================
static void tick(lv_timer_t*) {
  bool setup = !gs.staUp && (gs.apActive || !gs.hasSsid);
  if (setup && !ovSetup) openSetup();
  else if (!setup && ovSetup) { lv_obj_del(ovSetup); ovSetup = nullptr; }
  if (gs.updating != shown(ovUpdate)) { show(ovUpdate, gs.updating); if (gs.updating) lv_obj_move_foreground(ovUpdate); }

  time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt);
  if (lt.tm_min != lastMin) { lastMin = lt.tm_min; renderClock(); }

  uint32_t ver, listDone, actDone; String actErr; bool hasFav;
  tuerDataLock();
  ver = tuerData().ver; listDone = tuerData().listDone; actDone = tuerData().actDone; actErr = tuerData().actErr;
  hasFav = tuerData().now.id.startsWith("denon-");
  bool listCur = listDone == tuerData().listNo;
  tuerDataUnlock();
  static bool staSeen = false;
  if (ver != seenVer || staSeen != gs.staUp) { seenVer = ver; staSeen = gs.staUp; renderNow(); enable(nav[1], hasFav); }
  if (listDone != seenList) { seenList = listDone; if (listWant && listCur && shown(pList)) renderList(); }
  if (actDone != seenAct) { seenAct = actDone; if (actErr.length()) showToast(I_WARN "  " + actErr, RED, 6000); }
  if (volWant >= 0 && millis() - volAt > 250) {
    musikAct("vol", String(volWant), -1, false, true);
    volWant = -1; volSentAt = millis();
  }
  static uint32_t posAt = 0, infoAt = 0;
  if (shown(pNow) && millis() - posAt > 1000) { posAt = millis(); renderPos(); }
  if (toastUntil && (int32_t)(millis() - toastUntil) > 0) { toastUntil = 0; show(toast, false); }
  if (ovInfo && millis() - infoAt > 1000) { infoAt = millis(); renderInfo(); }
}

// Wird von gastHwBegin() unter gastUiLock() aufgerufen (Name aus der Gaesteanzeige)
void gastUiBegin() {
  buildTop();
  buildNow();
  buildList();
  ovUpdate = box(lv_layer_top(), 0, 0, G_W, G_H, BG, 0);
  lv_obj_t* u = label(ovUpdate, &c_b16, FG, 0, 0);
  lv_label_set_text(u, I_SYNC "  Update wird installiert …");
  lv_obj_center(u);
  show(ovUpdate, false);
  toast = box(lv_layer_top(), 0, 0, 10, 10, CARD2);
  lv_obj_set_size(toast, 300, LV_SIZE_CONTENT);
  lv_obj_set_style_pad_all(toast, 8, 0);
  label(toast, &c_r14, FG, 0, 0, 284, 0);
  show(toast, false);
  renderClock();
  renderNow();
  lv_timer_create(tick, 100, nullptr);
}
