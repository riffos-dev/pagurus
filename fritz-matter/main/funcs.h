#pragma once
#include "app.h"
func_t *func_new(const char *ain, char kind);
void func_delete(func_t *f);
void rec_save(const func_t *f);
bool rec_load(uint16_t ep, func_t *f);
void rec_erase(uint16_t ep);
bool ign_get(const char *ain, char kind);
void ign_set(const char *ain, char kind, bool on);
void recs_erase_all();
