// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Gaesteanzeige ESP32-8048S070: RGB-Panel (esp_lcd, Bildspeicher im PSRAM), Beleuchtung (PWM an GPIO2),
// Touch GT911 (I2C 19/20, Reset 38) und LVGL in einem eigenen Task (Kern 1).
#include "gast.h"
#include <Wire.h>
#include <esp_lcd_panel_rgb.h>
#include <esp_lcd_panel_ops.h>
#include <esp_heap_caps.h>
#include "lvgl.h"

static esp_lcd_panel_handle_t panel = nullptr;
static SemaphoreHandle_t uiMtx = nullptr;
static lv_disp_draw_buf_t drawBuf;
static lv_disp_drv_t dispDrv;
static lv_indev_drv_t indevDrv;

void gastUiLock() { xSemaphoreTakeRecursive(uiMtx, portMAX_DELAY); }
void gastUiUnlock() { xSemaphoreGiveRecursive(uiMtx); }

// ======================= Beleuchtung =======================
#define BL_CH 0
void gastBacklight(int pct) {
  pct = constrain(pct, 0, 100);
  // wahrnehmungsgerecht: unten feiner abgestuft
  uint32_t duty = pct ? (uint32_t)lroundf(1023.0f * powf(pct / 100.0f, 1.8f)) : 0;
  if (pct && duty < 8) duty = 8;
  ledcWrite(BL_CH, duty);
}

// ======================= Panel =======================
static bool panelBegin() {
  esp_lcd_rgb_panel_config_t c = {};
  c.clk_src = LCD_CLK_SRC_PLL160M;
  c.timings.pclk_hz = (uint32_t)constrain(gc.pclkMhz, 8, 20) * 1000000;
  c.timings.h_res = G_W; c.timings.v_res = G_H;
  // Werte des Herstellers (ST7262/EK9716): HSYNC 30/16/210, VSYNC 13/10/22, Daten bei fallender Flanke
  c.timings.hsync_pulse_width = 30; c.timings.hsync_back_porch = 16; c.timings.hsync_front_porch = 210;
  c.timings.vsync_pulse_width = 13; c.timings.vsync_back_porch = 10; c.timings.vsync_front_porch = 22;
  c.timings.flags.hsync_idle_low = 1; c.timings.flags.vsync_idle_low = 1;
  c.timings.flags.de_idle_high = 0; c.timings.flags.pclk_active_neg = 1; c.timings.flags.pclk_idle_high = 0;
  c.data_width = 16;
  c.sram_trans_align = 4; c.psram_trans_align = 64;
  c.hsync_gpio_num = G_PIN_HSYNC; c.vsync_gpio_num = G_PIN_VSYNC; c.de_gpio_num = G_PIN_DE; c.pclk_gpio_num = G_PIN_PCLK;
  // RGB565: D0..D4 = B0..B4, D5..D10 = G0..G5, D11..D15 = R0..R4
  static const int8_t d[16] = {15, 7, 6, 5, 4, 9, 46, 3, 8, 16, 1, 14, 21, 47, 48, 45};
  for (int i = 0; i < 16; i++) c.data_gpio_nums[i] = d[i];
  c.disp_gpio_num = -1;
  c.flags.fb_in_psram = 1;
  if (esp_lcd_new_rgb_panel(&c, &panel) != ESP_OK) { Serial.println("[gast] Panel: Start fehlgeschlagen"); return false; }
  esp_lcd_panel_reset(panel);
  esp_lcd_panel_init(panel);
  return true;
}

// Bildschirmfoto fuer /screen.bmp: nur auf Anfrage einmal komplett neu zeichnen und dabei mitschreiben.
// Dauernd mitschreiben hiesse doppelt so viel PSRAM-Verkehr – das RGB-Panel liest seinen Bildspeicher
// ebenfalls aus dem PSRAM, zu viel Last laesst das Bild zittern.
static uint16_t* shadow = nullptr;

static void flushCb(lv_disp_drv_t* drv, const lv_area_t* a, lv_color_t* px) {
  esp_lcd_panel_draw_bitmap(panel, a->x1, a->y1, a->x2 + 1, a->y2 + 1, px);   // kopiert in den Bildspeicher
  if (shadow) {
    int w = a->x2 - a->x1 + 1;
    for (int y = a->y1; y <= a->y2; y++) memcpy(shadow + y * G_W + a->x1, (uint16_t*)px + (y - a->y1) * w, w * 2);
  }
  lv_disp_flush_ready(drv);
}

uint16_t* gastScreenCopy() {
  uint16_t* c = (uint16_t*)heap_caps_calloc(G_W * G_H, 2, MALLOC_CAP_SPIRAM);
  if (!c) return nullptr;
  gastUiLock();
  shadow = c;
  lv_obj_invalidate(lv_scr_act());
  lv_obj_invalidate(lv_layer_top());
  lv_refr_now(nullptr);
  shadow = nullptr;
  gastUiUnlock();
  return c;
}

// ======================= Touch GT911 =======================
static uint8_t gtAddr = 0;
static uint16_t gtMaxX = G_W, gtMaxY = G_H;
static char gtId[5] = "";
static bool gtPressed = false;
static int16_t gtX = 0, gtY = 0;
static bool wakeHold = false;                      // Finger nach dem Wecken noch auf dem Glas

static bool gtWrite(uint16_t reg, const uint8_t* d, size_t n) {
  Wire.beginTransmission(gtAddr); Wire.write(reg >> 8); Wire.write(reg & 0xFF);
  if (n) Wire.write(d, n);
  return Wire.endTransmission() == 0;
}
static bool gtRead(uint16_t reg, uint8_t* d, size_t n) {
  Wire.beginTransmission(gtAddr); Wire.write(reg >> 8); Wire.write(reg & 0xFF);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)gtAddr, (int)n) != (int)n) return false;
  for (size_t i = 0; i < n; i++) d[i] = Wire.read();
  return true;
}

static void touchBegin() {
  Wire.begin(G_TOUCH_SDA, G_TOUCH_SCL, 400000);
  pinMode(G_TOUCH_RST, OUTPUT);
  digitalWrite(G_TOUCH_RST, LOW); delay(12);
  digitalWrite(G_TOUCH_RST, HIGH); delay(80);
  for (uint8_t a : {0x5D, 0x14}) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) { gtAddr = a; break; }
  }
  if (!gtAddr) { Serial.println("[gast] Touch GT911 nicht gefunden"); return; }
  uint8_t b[4];
  if (gtRead(0x8140, b, 4)) { memcpy(gtId, b, 4); gtId[4] = 0; }
  if (gtRead(0x8048, b, 4)) {
    uint16_t mx = b[0] | (b[1] << 8), my = b[2] | (b[3] << 8);
    if (mx >= 100 && mx <= 4096 && my >= 100 && my <= 4096) { gtMaxX = mx; gtMaxY = my; }
  }
  Serial.printf("[gast] Touch GT%s an 0x%02X, Raster %ux%u\n", gtId, gtAddr, gtMaxX, gtMaxY);
}

String gastTouchInfo() {
  if (!gtAddr) return "nicht gefunden";
  char b[48]; snprintf(b, sizeof b, "GT%s an 0x%02X, %ux%u", gtId, gtAddr, gtMaxX, gtMaxY); return b;
}

static void touchCb(lv_indev_drv_t*, lv_indev_data_t* data) {
  if (gtAddr) {
    uint8_t st = 0;
    if (gtRead(0x814E, &st, 1) && (st & 0x80)) {          // Bit 7: neue Daten
      int n = st & 0x0F;
      bool p = false;
      if (n > 0 && n <= 5) {
        uint8_t q[7];
        if (gtRead(0x814F, q, 7)) {
          int x = q[1] | (q[2] << 8), y = q[3] | (q[4] << 8);
          if (gtMaxX != G_W) x = x * G_W / gtMaxX;
          if (gtMaxY != G_H) y = y * G_H / gtMaxY;
          if (gc.tSwap) { int t = x * G_H / G_W; x = y * G_W / G_H; y = t; }
          if (gc.tMirX) x = G_W - 1 - x;
          if (gc.tMirY) y = G_H - 1 - y;
          gtX = constrain(x, 0, G_W - 1); gtY = constrain(y, 0, G_H - 1); p = true;
        }
      }
      uint8_t z = 0; gtWrite(0x814E, &z, 1);
      gtPressed = p;
    }
  }
  if (gtPressed) gs.lastTouch = millis();
  // Bildschirm aus: Beruehrung weckt nur, bis der Finger wieder oben ist
  if (gtPressed && gs.screenOff) { gs.touchWake = true; wakeHold = true; }
  if (!gtPressed) wakeHold = false;
  data->point.x = gtX; data->point.y = gtY;
  data->state = (gtPressed && !wakeHold) ? LV_INDEV_STATE_PR : LV_INDEV_STATE_REL;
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
  ledcSetup(BL_CH, 2000, 10);
  ledcAttachPin(G_PIN_BL, BL_CH);
  ledcWrite(BL_CH, 0);
  if (!panelBegin()) return false;
  touchBegin();

  lv_init();
  const size_t lines = 40;
  lv_color_t* buf = (lv_color_t*)heap_caps_malloc(G_W * lines * sizeof(lv_color_t), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (!buf) buf = (lv_color_t*)heap_caps_malloc(G_W * lines * sizeof(lv_color_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  lv_disp_draw_buf_init(&drawBuf, buf, nullptr, G_W * lines);
  lv_disp_drv_init(&dispDrv);
  dispDrv.hor_res = G_W; dispDrv.ver_res = G_H;
  dispDrv.flush_cb = flushCb; dispDrv.draw_buf = &drawBuf;
  if (gc.rot180) { dispDrv.sw_rotate = 1; dispDrv.rotated = LV_DISP_ROT_180; }
  lv_disp_drv_register(&dispDrv);
  lv_indev_drv_init(&indevDrv);
  indevDrv.type = LV_INDEV_TYPE_POINTER;
  indevDrv.read_cb = touchCb;
  lv_indev_drv_register(&indevDrv);

  gastUiLock();
  gastUiBegin();
  lv_timer_handler();                                   // erstes Bild zeichnen, dann Licht an
  gastUiUnlock();
  xTaskCreatePinnedToCore(lvTask, "lvgl", 12288, nullptr, 3, nullptr, 1);
  return true;
}
