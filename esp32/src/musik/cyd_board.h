// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus OS
// Board Sunton ESP32-2432S028R („Cheap Yellow Display“): ESP32-WROOM-32 (4 MB Flash, kein PSRAM), 2,8" 320x240 quer
#pragma once
#define G_W 320
#define G_H 240
#define C_PIN_MISO 12            // Panel (HSPI)
#define C_PIN_MOSI 13
#define C_PIN_SCK  14
#define C_PIN_CS   15
#define C_PIN_DC   2
#define C_PIN_BL   21            // Beleuchtung 2432S028R; 2432S028C/2432S024: 27
#define C_PIN_BL2  27
#define C_TP_SCK   25            // Touch XPT2046
#define C_TP_MOSI  32
#define C_TP_MISO  39
#define C_TP_CS    33
#define C_TP_IRQ   36
#define C_CT_SDA   33            // Variante mit kapazitivem Touch CST820 (2432S028C/2432S024C)
#define C_CT_SCL   32
#define C_CT_RST   25
#define G_PIN_SD_CS   5          // SD-Karte (VSPI)
#define G_PIN_SD_SCK  18
#define G_PIN_SD_MISO 19
#define G_PIN_SD_MOSI 23
#define G_PIR_DEF  -1            // frei: 22, 35 (35 nur Eingang)
