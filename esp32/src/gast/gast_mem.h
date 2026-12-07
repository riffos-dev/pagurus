// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Speicher fuer LVGL: bevorzugt PSRAM (8 MB), interner RAM nur als Rueckfall.
#pragma once
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
void* gast_lv_malloc(size_t size);
void gast_lv_free(void* p);
void* gast_lv_realloc(void* p, size_t size);
#ifdef __cplusplus
}
#endif
