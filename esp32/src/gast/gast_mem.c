// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#include "gast_mem.h"
#include <esp_heap_caps.h>

// Kleine Objekte (Widgets, Stile, Texte) in den internen RAM: LVGL liest sie bei jedem Zeichnen, und jeder
// PSRAM-Zugriff konkurriert mit dem RGB-Panel. Grosse Puffer (Bilder, QR-Code, Diagramm) ins PSRAM.
#define SMALL 1024
#define KEEP_INTERNAL (64 * 1024)

static void* in_internal(size_t size) {
  if (size > SMALL || heap_caps_get_free_size(MALLOC_CAP_INTERNAL) < KEEP_INTERNAL) return 0;
  return heap_caps_malloc(size, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
}

void* gast_lv_malloc(size_t size) {
  void* p = in_internal(size);
  if (!p) p = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return p ? p : heap_caps_malloc(size, MALLOC_CAP_8BIT);
}
void gast_lv_free(void* p) { heap_caps_free(p); }
void* gast_lv_realloc(void* p, size_t size) {
  if (!p) return gast_lv_malloc(size);
  if (size <= SMALL) return heap_caps_realloc(p, size, MALLOC_CAP_8BIT);
  void* n = heap_caps_realloc(p, size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return n ? n : heap_caps_realloc(p, size, MALLOC_CAP_8BIT);
}
