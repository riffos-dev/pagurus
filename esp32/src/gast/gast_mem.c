// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#include "gast_mem.h"
#include <esp_heap_caps.h>

void* gast_lv_malloc(size_t size) {
  void* p = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return p ? p : heap_caps_malloc(size, MALLOC_CAP_8BIT);
}
void gast_lv_free(void* p) { heap_caps_free(p); }
void* gast_lv_realloc(void* p, size_t size) {
  void* n = heap_caps_realloc(p, size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return n ? n : heap_caps_realloc(p, size, MALLOC_CAP_8BIT);
}
