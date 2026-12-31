// SPDX-License-Identifier: GPL-3.0-or-later
// Geräte- und Funktionslisten und ihre Ablage (Partition "cfg": "devs" je Gerät, "eps" je Matter-Endpunkt)
#include <string.h>
#include <stdlib.h>
#include <stdio.h>
#include <nvs.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <esp_rom_crc.h>
#include "app.h"

#if CONFIG_IDF_TARGET_ESP32
#define MAXDEVS 40          // ohne PSRAM knapp halten
#else
#define MAXDEVS 200
#endif
#define MAXCH 4

SemaphoreHandle_t g_lock;
rdev_t *g_devs;
func_t *g_funcs;

uint64_t uptime_ms() { return (uint64_t)(esp_timer_get_time() / 1000); }
uint32_t uptime_s() { return (uint32_t)(esp_timer_get_time() / 1000000); }

const char *func_label(const func_t *f)
{
    if (f->name[0]) return f->name;
    if (f->fname[0]) return f->fname;
    return f->d->name[0] ? f->d->name : f->d->id;
}

void func_key(const func_t *f, char *out, size_t len) { snprintf(out, len, "%s:%u", f->comp, f->ch); }

rdev_t *dev_find(const char *id)
{
    for (rdev_t *d = g_devs; d; d = d->next)
        if (!strcasecmp(d->id, id)) return d;
    return nullptr;
}

static bool has_funcs(const rdev_t *d)
{
    for (func_t *f = g_funcs; f; f = f->next) if (f->d == d) return true;
    return false;
}

rdev_t *dev_get(const char *id)
{
    rdev_t *d = dev_find(id);
    if (d) return d;
    int n = 0;
    rdev_t **pp = &g_devs;
    for (; *pp; pp = &(*pp)->next) n++;
    if (n < MAXDEVS) {
        d = (rdev_t *)calloc(1, sizeof(rdev_t));
        if (!d) return nullptr;
        *pp = d;
    } else {
        // Liste voll: RiffOS-Geräte verdrängen nicht aufgenommene Original-Shellys
        if (strncmp(id, "pagurus-", 8) && strncmp(id, "hermit-", 7)) return nullptr;
        for (d = g_devs; d; d = d->next) if (!d->adopted && !d->riffos && !has_funcs(d)) break;
        if (!d) return nullptr;
        rdev_t *nx = d->next;
        memset(d, 0, sizeof(*d));
        d->next = nx;
    }
    strlcpy(d->id, id, sizeof(d->id));
    return d;
}

func_t *func_find(const rdev_t *d, const char *key)
{
    char k[12];
    for (func_t *f = g_funcs; f; f = f->next) {
        if (f->d != d) continue;
        func_key(f, k, sizeof(k));
        if (!strcmp(k, key)) return f;
    }
    return nullptr;
}

func_t *func_get(rdev_t *d, const char *comp, int ch)
{
    char k[12];
    snprintf(k, sizeof(k), "%s:%d", comp, ch);
    func_t *f = func_find(d, k);
    if (f) return f;
    f = (func_t *)calloc(1, sizeof(func_t));
    if (!f) return nullptr;
    f->d = d;
    strlcpy(f->comp, comp, sizeof(f->comp));
    f->ch = ch;
    f->level = 100;
    f->power_mw = f->energy_wh = -1;
    f->want_on = f->want_level = -1;
    func_t **pp = &g_funcs;
    while (*pp) pp = &(*pp)->next;
    *pp = f;
    return f;
}

func_t *func_by_ep(uint16_t ep)
{
    if (!ep) return nullptr;
    for (func_t *f = g_funcs; f; f = f->next) if (f->ep == ep) return f;
    return nullptr;
}

// ---------- Ablage ----------
struct __attribute__((packed)) drec_t {
    uint8_t ver;
    char id[40], ip[16], name[48], app[24], fw[16];
    uint8_t flags;          // 1 = RiffOS, 2 = Kennwort
    uint8_t n;
    struct __attribute__((packed)) { char comp[8]; uint8_t ch; uint8_t flags; char fname[48]; char name[48]; } f[MAXCH];
};
struct __attribute__((packed)) erec_t { char id[40]; char key[12]; };

static nvs_handle_t open_ns(const char *ns, nvs_open_mode_t m)
{
    nvs_handle_t h = 0;
    if (nvs_open_from_partition("cfg", ns, m, &h) != ESP_OK) return 0;
    return h;
}

static void dkey(const char *id, char *k)
{
    snprintf(k, 12, "d%08lx", (unsigned long)esp_rom_crc32_le(0, (const uint8_t *)id, strlen(id)));
}

void dev_save(rdev_t *d)
{
    drec_t *r = (drec_t *)calloc(1, sizeof(drec_t));
    if (!r) return;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    r->ver = 1;
    strlcpy(r->id, d->id, sizeof(r->id));
    strlcpy(r->ip, d->ip, sizeof(r->ip));
    strlcpy(r->name, d->name, sizeof(r->name));
    strlcpy(r->app, d->app, sizeof(r->app));
    strlcpy(r->fw, d->ver, sizeof(r->fw));
    r->flags = (d->riffos ? 1 : 0) | (d->auth ? 2 : 0);
    for (func_t *f = g_funcs; f && r->n < MAXCH; f = f->next) {
        if (f->d != d) continue;
        auto &x = r->f[r->n++];
        strlcpy(x.comp, f->comp, sizeof(x.comp));
        x.ch = f->ch;
        x.flags = f->nomatter ? 1 : 0;
        strlcpy(x.fname, f->fname, sizeof(x.fname));
        strlcpy(x.name, f->name, sizeof(x.name));
    }
    xSemaphoreGive(g_lock);
    nvs_handle_t h = open_ns("devs", NVS_READWRITE);
    if (h) {
        char k[12];
        dkey(r->id, k);
        esp_err_t e = nvs_set_blob(h, k, r, offsetof(drec_t, f) + r->n * sizeof(r->f[0]));
        if (e != ESP_OK) ESP_LOGE("devs", "%s speichern: %s", r->id, esp_err_to_name(e));
        nvs_commit(h);
        nvs_close(h);
    }
    free(r);
}

void dev_erase(rdev_t *d)
{
    nvs_handle_t h = open_ns("devs", NVS_READWRITE);
    if (!h) return;
    char k[12];
    dkey(d->id, k);
    nvs_erase_key(h, k);
    nvs_commit(h);
    nvs_close(h);
}

void devs_load()
{
    nvs_handle_t h = open_ns("devs", NVS_READONLY);
    if (!h) return;
    drec_t *r = (drec_t *)malloc(sizeof(drec_t));
    nvs_iterator_t it = nullptr;
    esp_err_t e = nvs_entry_find("cfg", "devs", NVS_TYPE_BLOB, &it);
    int n = 0;
    while (r && e == ESP_OK) {
        nvs_entry_info_t i;
        nvs_entry_info(it, &i);
        memset(r, 0, sizeof(*r));
        size_t len = sizeof(*r);
        if (nvs_get_blob(h, i.key, r, &len) == ESP_OK && r->ver == 1 && r->n <= MAXCH &&
            len == offsetof(drec_t, f) + r->n * sizeof(r->f[0])) {
            rdev_t *d = dev_get(r->id);
            if (d) {
                strlcpy(d->ip, r->ip, sizeof(d->ip));
                strlcpy(d->name, r->name, sizeof(d->name));
                strlcpy(d->app, r->app, sizeof(d->app));
                strlcpy(d->ver, r->fw, sizeof(d->ver));
                d->riffos = r->flags & 1;
                d->auth = r->flags & 2;
                d->adopted = true;
                for (int k = 0; k < r->n; k++) {
                    func_t *f = func_get(d, r->f[k].comp, r->f[k].ch);
                    if (!f) continue;
                    f->nomatter = r->f[k].flags & 1;
                    strlcpy(f->fname, r->f[k].fname, sizeof(f->fname));
                    strlcpy(f->name, r->f[k].name, sizeof(f->name));
                }
                n++;
            }
        }
        e = nvs_entry_next(&it);
    }
    nvs_release_iterator(it);
    nvs_close(h);
    free(r);
    ESP_LOGI("devs", "%d Geräte geladen", n);
}

void ep_save(const func_t *f)
{
    if (!f->ep) return;
    erec_t r = {};
    strlcpy(r.id, f->d->id, sizeof(r.id));
    func_key(f, r.key, sizeof(r.key));
    nvs_handle_t h = open_ns("eps", NVS_READWRITE);
    if (!h) return;
    char k[8];
    snprintf(k, sizeof(k), "e%u", f->ep);
    nvs_set_blob(h, k, &r, sizeof(r));
    nvs_commit(h);
    nvs_close(h);
}

func_t *ep_load(uint16_t ep)
{
    nvs_handle_t h = open_ns("eps", NVS_READONLY);
    if (!h) return nullptr;
    char k[8];
    snprintf(k, sizeof(k), "e%u", ep);
    erec_t r;
    size_t len = sizeof(r);
    bool ok = nvs_get_blob(h, k, &r, &len) == ESP_OK && len == sizeof(r);
    nvs_close(h);
    if (!ok) return nullptr;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    rdev_t *d = dev_find(r.id);
    func_t *f = d && d->adopted ? func_find(d, r.key) : nullptr;
    xSemaphoreGive(g_lock);
    return f;
}

void ep_erase(uint16_t ep)
{
    nvs_handle_t h = open_ns("eps", NVS_READWRITE);
    if (!h) return;
    char k[8];
    snprintf(k, sizeof(k), "e%u", ep);
    nvs_erase_key(h, k);
    nvs_commit(h);
    nvs_close(h);
}

void eps_erase_all()
{
    nvs_handle_t h = open_ns("eps", NVS_READWRITE);
    if (!h) return;
    nvs_erase_all(h);
    nvs_commit(h);
    nvs_close(h);
}
