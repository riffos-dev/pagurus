// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Musik-Fernbedienung auf dem kleinen CYD (Sunton ESP32-2432S028R, 2,8", 320x240, ESP32 ohne PSRAM):
// SPI-Panel ILI9341 oder ST7789 (wird am Panel ausgelesen), resistiver Touch XPT2046 (eigene Pins, per Software-SPI)
// oder kapazitiv CST820 (2432S028C, wird am I2C-Bus erkannt),
// Beleuchtung und LVGL-Task. Gleiche Funktionsnamen wie src/gast/gast_hw.cpp, damit der Kern unveraendert bleibt.
#include "musik.h"
#include <SPI.h>
#include <Wire.h>
#include <esp_heap_caps.h>
#include "lvgl.h"

static SPIClass lcd(HSPI);
static SemaphoreHandle_t uiMtx = nullptr;
static lv_disp_draw_buf_t drawBuf;
static lv_disp_drv_t dispDrv;
static lv_indev_drv_t indevDrv;
static bool isSt = false;                          // ST7789 statt ILI9341
static uint32_t panelId = 0;

void gastUiLock() { xSemaphoreTakeRecursive(uiMtx, portMAX_DELAY); }
void gastUiUnlock() { xSemaphoreGiveRecursive(uiMtx); }

// ======================= Beleuchtung =======================
#define BL_CH 0
void gastBacklight(int pct) {
  pct = constrain(pct, 0, 100);
  uint32_t duty = pct ? (uint32_t)lroundf(1023.0f * powf(pct / 100.0f, 1.8f)) : 0;
  if (pct && duty < 8) duty = 8;
  ledcWrite(BL_CH, duty);
}

// ======================= Panel =======================
#define SPI_WR 40000000
#define SPI_RD 6000000

static void cmd(uint8_t c, const uint8_t* d = nullptr, size_t n = 0) {
  digitalWrite(C_PIN_DC, LOW); lcd.write(c); digitalWrite(C_PIN_DC, HIGH);
  if (n) lcd.writeBytes(d, n);
}

static uint32_t readReg(uint8_t c) {               // Befehl + 4 Byte Antwort
  uint32_t v = 0;
  lcd.beginTransaction(SPISettings(SPI_RD, MSBFIRST, SPI_MODE0));
  digitalWrite(C_PIN_CS, LOW);
  digitalWrite(C_PIN_DC, LOW); lcd.transfer(c); digitalWrite(C_PIN_DC, HIGH);
  for (int i = 0; i < 4; i++) v = (v << 8) | lcd.transfer(0);
  digitalWrite(C_PIN_CS, HIGH);
  lcd.endTransaction();
  return v;
}

// Befehlsfolge: Befehl, Anzahl Daten, Daten …; Ende 0
static const uint8_t INIT_ILI[] = {
  0xEF, 3, 0x03, 0x80, 0x02, 0xCF, 3, 0x00, 0xC1, 0x30, 0xED, 4, 0x64, 0x03, 0x12, 0x81, 0xE8, 3, 0x85, 0x00, 0x78,
  0xCB, 5, 0x39, 0x2C, 0x00, 0x34, 0x02, 0xF7, 1, 0x20, 0xEA, 2, 0x00, 0x00, 0xC0, 1, 0x23, 0xC1, 1, 0x10,
  0xC5, 2, 0x3E, 0x28, 0xC7, 1, 0x86, 0xB1, 2, 0x00, 0x18, 0xB6, 3, 0x08, 0x82, 0x27, 0xF2, 1, 0x00, 0x26, 1, 0x01,
  0xE0, 15, 0x0F, 0x31, 0x2B, 0x0C, 0x0E, 0x08, 0x4E, 0xF1, 0x37, 0x07, 0x10, 0x03, 0x0E, 0x09, 0x00,
  0xE1, 15, 0x00, 0x0E, 0x14, 0x03, 0x11, 0x07, 0x31, 0xC1, 0x48, 0x08, 0x0F, 0x0C, 0x31, 0x36, 0x0F, 0};
static const uint8_t INIT_ST[] = {
  0xB2, 5, 0x0C, 0x0C, 0x00, 0x33, 0x33, 0xB7, 1, 0x35, 0xBB, 1, 0x28, 0xC0, 1, 0x0C, 0xC2, 2, 0x01, 0xFF,
  0xC3, 1, 0x10, 0xC4, 1, 0x20, 0xC6, 1, 0x0F, 0xD0, 2, 0xA4, 0xA1,
  0xE0, 14, 0xD0, 0x00, 0x02, 0x07, 0x0A, 0x28, 0x32, 0x44, 0x42, 0x06, 0x0E, 0x12, 0x14, 0x17,
  0xE1, 14, 0xD0, 0x00, 0x02, 0x07, 0x0A, 0x28, 0x31, 0x54, 0x47, 0x0E, 0x1C, 0x17, 0x1B, 0x1E, 0};

static void panelBegin() {
  pinMode(C_PIN_CS, OUTPUT); digitalWrite(C_PIN_CS, HIGH);
  pinMode(C_PIN_DC, OUTPUT); digitalWrite(C_PIN_DC, HIGH);
  lcd.begin(C_PIN_SCK, C_PIN_MISO, C_PIN_MOSI, -1);
  lcd.beginTransaction(SPISettings(SPI_RD, MSBFIRST, SPI_MODE0));
  digitalWrite(C_PIN_CS, LOW); cmd(0x01); digitalWrite(C_PIN_CS, HIGH);     // Reset per Befehl (RST haengt am EN)
  lcd.endTransaction();
  delay(150);
  uint32_t d3 = readReg(0xD3), id = readReg(0x04);
  panelId = (d3 & 0xFFFF) == 0x9341 ? 0x9341 : id;
  isSt = tc.panel == 2 || (tc.panel == 0 && (d3 & 0xFFFF) != 0x9341 && id != 0 && id != 0xFFFFFFFF);
  Serial.printf("[cyd] Panel D3=%08lx 04=%08lx -> %s\n", (unsigned long)d3, (unsigned long)id, isSt ? "ST7789" : "ILI9341");
  lcd.beginTransaction(SPISettings(SPI_WR, MSBFIRST, SPI_MODE0));
  digitalWrite(C_PIN_CS, LOW);
  if (isSt) { cmd(0x11); delay(120); }
  for (const uint8_t* p = isSt ? INIT_ST : INIT_ILI; *p;) { uint8_t c = *p++, n = *p++; cmd(c, p, n); p += n; }
  const uint8_t bgr = tc.rgb ? 0x00 : 0x08;
  uint8_t mad = (isSt ? (gc.rot180 ? 0xA0 : 0x60) : (gc.rot180 ? 0xE0 : 0x20)) | bgr, fmt = 0x55;
  cmd(0x36, &mad, 1); cmd(0x3A, &fmt, 1);
  cmd(tc.invert ? 0x21 : 0x20);
  if (!isSt) { cmd(0x11); delay(120); }
  cmd(0x29);
  digitalWrite(C_PIN_CS, HIGH);
  lcd.endTransaction();
}

// Bildschirmfoto: Streifen mitschreiben (fuer das ganze Bild reicht der Speicher nicht)
static uint16_t* shot = nullptr; static int shotY = 0, shotH = 0;

static void flushCb(lv_disp_drv_t* drv, const lv_area_t* a, lv_color_t* px) {
  int w = a->x2 - a->x1 + 1, h = a->y2 - a->y1 + 1;
  uint8_t cx[4] = {(uint8_t)(a->x1 >> 8), (uint8_t)a->x1, (uint8_t)(a->x2 >> 8), (uint8_t)a->x2};
  uint8_t cy[4] = {(uint8_t)(a->y1 >> 8), (uint8_t)a->y1, (uint8_t)(a->y2 >> 8), (uint8_t)a->y2};
  if (shot)
    for (int y = max((int)a->y1, shotY); y <= a->y2 && y < shotY + shotH; y++)
      memcpy(shot + (y - shotY) * G_W + a->x1, (uint16_t*)px + (y - a->y1) * w, w * 2);
  lcd.beginTransaction(SPISettings(SPI_WR, MSBFIRST, SPI_MODE0));
  digitalWrite(C_PIN_CS, LOW);
  cmd(0x2A, cx, 4); cmd(0x2B, cy, 4); cmd(0x2C);
  lcd.writePixels(px, w * h * 2);
  digitalWrite(C_PIN_CS, HIGH);
  lcd.endTransaction();
  lv_disp_flush_ready(drv);
}

void cydShotBand(uint16_t* out, int y, int h) {
  gastUiLock();
  memset(out, 0, G_W * h * 2);
  lv_refr_now(nullptr);                               // Ausstehendes zuerst
  shot = out; shotY = y; shotH = h;
  lv_area_t a = {0, (lv_coord_t)y, G_W - 1, (lv_coord_t)(y + h - 1)};
  lv_obj_invalidate_area(lv_layer_top(), &a);
  lv_refr_now(nullptr);
  shot = nullptr;
  gastUiUnlock();
}

// ======================= Touch XPT2046 / CST820 =======================
static bool cap = false;                             // kapazitiv (CST820)
static int rawX = 0, rawY = 0, rawZ = 0;
static bool pressed = false, wakeHold = false;
static int16_t tX = 0, tY = 0;

static uint16_t xpt(uint8_t c) {                      // Befehl senden, 12 Bit lesen
  for (int i = 7; i >= 0; i--) {
    digitalWrite(C_TP_MOSI, (c >> i) & 1);
    digitalWrite(C_TP_SCK, HIGH); delayMicroseconds(1); digitalWrite(C_TP_SCK, LOW); delayMicroseconds(1);
  }
  digitalWrite(C_TP_MOSI, LOW);
  uint16_t v = 0;
  for (int i = 0; i < 16; i++) {
    digitalWrite(C_TP_SCK, HIGH); delayMicroseconds(1);
    digitalWrite(C_TP_SCK, LOW); delayMicroseconds(1);
    v = (v << 1) | digitalRead(C_TP_MISO);
  }
  return v >> 4;                                      // gelesen nach fallender Flanke: 12 Bit, 4 Fuellbits
}

static bool capBegin() {
  pinMode(C_CT_RST, OUTPUT); digitalWrite(C_CT_RST, LOW); delay(10); digitalWrite(C_CT_RST, HIGH); delay(100);
  Wire.begin(C_CT_SDA, C_CT_SCL, 400000);
  Wire.beginTransmission(0x15);
  if (Wire.endTransmission() == 0) {
    Wire.beginTransmission(0x15); Wire.write(0xFE); Wire.write(0xFF); Wire.endTransmission();   // nicht schlafen legen
    return true;
  }
  Wire.end();
  return false;
}

static bool capRead(int& x, int& y) {                 // Bild quer: Touch misst hochkant 240x320
  uint8_t b[5];
  Wire.beginTransmission(0x15); Wire.write(0x02);
  if (Wire.endTransmission(false) != 0 || Wire.requestFrom(0x15, 5) != 5) return false;
  for (uint8_t& v : b) v = Wire.read();
  if (!(b[0] & 0x0F)) return false;
  int px = ((b[1] & 0x0F) << 8) | b[2], py = ((b[3] & 0x0F) << 8) | b[4];
  x = py; y = G_H - 1 - px;
  rawX = px; rawY = py;
  return true;
}

static void touchBegin() {
  cap = capBegin();
  Serial.printf("[cyd] Touch %s\n", cap ? "CST820" : "XPT2046");
  if (cap) return;
  pinMode(C_TP_CS, OUTPUT); digitalWrite(C_TP_CS, HIGH);
  pinMode(C_TP_SCK, OUTPUT); digitalWrite(C_TP_SCK, LOW);
  pinMode(C_TP_MOSI, OUTPUT); pinMode(C_TP_MISO, INPUT); pinMode(C_TP_IRQ, INPUT);
}

static int med3(int a, int b, int c) { return max(min(a, b), min(max(a, b), c)); }

static bool touchRead() {
  digitalWrite(C_TP_CS, LOW);
  int z1 = xpt(0xB1), z2 = xpt(0xC1);
  int z = z1 + 4095 - z2;
  bool ok = z > 400;
  if (ok) {
    int x[3], y[3];
    xpt(0x91);                                        // erste Messung ist unruhig
    for (int i = 0; i < 3; i++) { x[i] = xpt(0x91); y[i] = xpt(0xD1); }
    rawX = med3(x[0], x[1], x[2]); rawY = med3(y[0], y[1], y[2]);
  }
  xpt(0x80);                                          // Strom sparen, IRQ wieder frei
  digitalWrite(C_TP_CS, HIGH);
  rawZ = z;
  return ok;
}

bool cydTouchRaw(int& x, int& y) { x = rawX; y = rawY; return pressed; }

String gastTouchInfo() {
  char b[96];
  snprintf(b, sizeof b, "%s, roh %d/%d, Druck %d; Panel %s (%06lX)", cap ? "CST820" : "XPT2046", rawX, rawY, rawZ, isSt ? "ST7789" : "ILI9341",
           (unsigned long)panelId);
  return b;
}

static void touchCb(lv_indev_drv_t*, lv_indev_data_t* data) {
  int x = 0, y = 0;
  bool p = cap ? capRead(x, y) : touchRead();
  if (p) {
    int rx = gc.tSwap ? rawY : rawX, ry = gc.tSwap ? rawX : rawY;
    if (!cap) x = (long)(rx - tc.tx0) * G_W / (tc.tx1 == tc.tx0 ? 1 : tc.tx1 - tc.tx0);
    if (!cap) y = (long)(ry - tc.ty0) * G_H / (tc.ty1 == tc.ty0 ? 1 : tc.ty1 - tc.ty0);
    if (gc.rot180 != gc.tMirX) x = G_W - 1 - x;
    if (gc.rot180 != gc.tMirY) y = G_H - 1 - y;
    tX = constrain(x, 0, G_W - 1); tY = constrain(y, 0, G_H - 1);
    gs.lastTouch = millis();
  }
  pressed = p;
  if (p && gs.screenOff) { gs.touchWake = true; wakeHold = true; }   // dunkel: erste Beruehrung weckt nur
  if (!p) wakeHold = false;
  data->point.x = tX; data->point.y = tY;
  data->state = (p && !wakeHold) ? LV_INDEV_STATE_PR : LV_INDEV_STATE_REL;
}

// ======================= LVGL-Task =======================
static volatile uint32_t lvMax = 0, lvRuns = 0;
void gastLvStats(uint32_t& maxMs, uint32_t& frames) { maxMs = lvMax; frames = lvRuns; lvMax = 0; lvRuns = 0; }

static void lvTask(void*) {
  for (;;) {
    gastUiLock();
    uint32_t t0 = millis();
    uint32_t d = lv_timer_handler();
    uint32_t dt = millis() - t0;
    gastUiUnlock();
    if (dt > lvMax) lvMax = dt;
    lvRuns++;
    vTaskDelay(pdMS_TO_TICKS(constrain(d, 5, 30)));
  }
}

bool gastHwBegin() {
  uiMtx = xSemaphoreCreateRecursiveMutex();
  for (int p : {4, 16, 17}) { pinMode(p, OUTPUT); digitalWrite(p, HIGH); }    // RGB-LED auf der Rueckseite aus
  touchBegin();                                       // zuerst: davon haengt der Pin der Beleuchtung ab
  ledcSetup(BL_CH, 5000, 10);
  if (tc.blPin) ledcAttachPin(tc.blPin, BL_CH);
  else { ledcAttachPin(C_PIN_BL2, BL_CH); if (!cap) ledcAttachPin(C_PIN_BL, BL_CH); }   // GPIO21 ist beim CST820 der INT
  ledcWrite(BL_CH, 0);
  panelBegin();
  lv_init();
  const size_t lines = 24;
  lv_color_t* buf = (lv_color_t*)heap_caps_malloc(G_W * lines * sizeof(lv_color_t), MALLOC_CAP_8BIT);
  if (!buf) return false;
  lv_disp_draw_buf_init(&drawBuf, buf, nullptr, G_W * lines);
  lv_disp_drv_init(&dispDrv);
  dispDrv.hor_res = G_W; dispDrv.ver_res = G_H;
  dispDrv.flush_cb = flushCb; dispDrv.draw_buf = &drawBuf;
  lv_disp_drv_register(&dispDrv);
  lv_indev_drv_init(&indevDrv);
  indevDrv.type = LV_INDEV_TYPE_POINTER;
  indevDrv.read_cb = touchCb;
  indevDrv.scroll_limit = 8;
  lv_indev_drv_register(&indevDrv);
  gastUiLock();
  gastUiBegin();
  lv_timer_handler();                                   // erstes Bild zeichnen, dann Licht an
  gastUiUnlock();
  xTaskCreatePinnedToCore(lvTask, "lvgl", 8192, nullptr, 3, nullptr, 1);
  return true;
}
