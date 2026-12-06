// SPDX-License-Identifier: GPL-3.0-or-later
// Liste der FRITZ!-Funktionen und ihre Ablage (Partition "cfg": Namensraum "eps" je Endpunkt, "ign" für entfernte)
#include <string.h>
#include <initializer_list>
#include <stdio.h>
#include <nvs.h>
#include <esp_log.h>
#include <esp_rom_crc.h>
#include "app.h"
#include "funcs.h"

SemaphoreHandle_t g_lock;
func_t *g_funcs;

const char *func_label(const func_t *f)
{
    if (f->name[0]) return f->name;
    if (f->fname[0]) return f->fname;
    return f->ain;
}

func_t *func_find(const char *ain, char kind)
{
    for (func_t *f = g_funcs; f; f = f->next)
        if (f->kind == kind && strcmp(f->ain, ain) == 0) return f;
    return nullptr;
}

func_t *func_by_ep(uint16_t ep)
{
    if (!ep) return nullptr;
    for (func_t *f = g_funcs; f; f = f->next)
        if (f->ep == ep) return f;
    return nullptr;
}

func_t *func_new(const char *ain, char kind)
{
    func_t *f = (func_t *)calloc(1, sizeof(func_t));
    if (!f) return nullptr;
    strlcpy(f->ain, ain, sizeof(f->ain));
    f->kind = kind;
    f->temp = INT16_MIN;
    f->hum = -1;
    f->battery = -1;
    f->power_mw = -1;
    f->energy_wh = -1;
    f->level = 100;
    // hinten anhängen, damit die Reihenfolge der Box erhalten bleibt
    func_t **pp = &g_funcs;
    while (*pp) pp = &(*pp)->next;
    *pp = f;
    return f;
}

void func_delete(func_t *f)
{
    for (func_t **pp = &g_funcs; *pp; pp = &(*pp)->next)
        if (*pp == f) { *pp = f->next; free(f); return; }
}

// ---------- Ablage ----------
struct __attribute__((packed)) rec_t {
    uint8_t ver;
    char ain[24];
    char kind;
    char fname[48];
    char name[48];
    char model[32];
};

static nvs_handle_t open_ns(const char *ns, nvs_open_mode_t m)
{
    nvs_handle_t h = 0;
    if (nvs_open_from_partition("cfg", ns, m, &h) != ESP_OK) return 0;
    return h;
}

void rec_save(const func_t *f)
{
    if (!f->ep) return;
    rec_t r = {};
    r.ver = 1;
    strlcpy(r.ain, f->ain, sizeof(r.ain));
    r.kind = f->kind;
    strlcpy(r.fname, f->fname, sizeof(r.fname));
    strlcpy(r.name, f->name, sizeof(r.name));
    strlcpy(r.model, f->model, sizeof(r.model));
    nvs_handle_t h = open_ns("eps", NVS_READWRITE);
    if (!h) return;
    char k[8];
    snprintf(k, sizeof(k), "e%u", f->ep);
    nvs_set_blob(h, k, &r, sizeof(r));
    nvs_commit(h);
    nvs_close(h);
}

bool rec_load(uint16_t ep, func_t *f)
{
    nvs_handle_t h = open_ns("eps", NVS_READONLY);
    if (!h) return false;
    char k[8];
    snprintf(k, sizeof(k), "e%u", ep);
    rec_t r;
    size_t len = sizeof(r);
    bool ok = nvs_get_blob(h, k, &r, &len) == ESP_OK && len == sizeof(r) && r.ver == 1;
    nvs_close(h);
    if (!ok) return false;
    strlcpy(f->ain, r.ain, sizeof(f->ain));
    f->kind = r.kind;
    strlcpy(f->fname, r.fname, sizeof(f->fname));
    strlcpy(f->name, r.name, sizeof(f->name));
    strlcpy(f->model, r.model, sizeof(f->model));
    f->ep = ep;
    return true;
}

void rec_erase(uint16_t ep)
{
    nvs_handle_t h = open_ns("eps", NVS_READWRITE);
    if (!h) return;
    char k[8];
    snprintf(k, sizeof(k), "e%u", ep);
    nvs_erase_key(h, k);
    nvs_commit(h);
    nvs_close(h);
}

static void ign_key(const char *ain, char kind, char *k)
{
    char s[32];
    snprintf(s, sizeof(s), "%s#%c", ain, kind);
    snprintf(k, 12, "i%08lx", (unsigned long)esp_rom_crc32_le(0, (const uint8_t *)s, strlen(s)));
}

bool ign_get(const char *ain, char kind)
{
    nvs_handle_t h = open_ns("ign", NVS_READONLY);
    if (!h) return false;
    char k[12];
    ign_key(ain, kind, k);
    uint8_t v = 0;
    bool r = nvs_get_u8(h, k, &v) == ESP_OK && v;
    nvs_close(h);
    return r;
}

void ign_set(const char *ain, char kind, bool on)
{
    nvs_handle_t h = open_ns("ign", NVS_READWRITE);
    if (!h) return;
    char k[12];
    ign_key(ain, kind, k);
    if (on) nvs_set_u8(h, k, 1);
    else nvs_erase_key(h, k);
    nvs_commit(h);
    nvs_close(h);
}

void recs_erase_all()
{
    for (const char *ns : {"eps", "ign"}) {
        nvs_handle_t h = open_ns(ns, NVS_READWRITE);
        if (!h) continue;
        nvs_erase_all(h);
        nvs_commit(h);
        nvs_close(h);
    }
}
