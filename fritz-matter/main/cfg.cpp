// SPDX-License-Identifier: GPL-3.0-or-later
// Einstellungen in der eigenen NVS-Partition "cfg" – überlebt "Matter zurücksetzen"
#include <string.h>
#include <nvs.h>
#include <nvs_flash.h>
#include <esp_log.h>
#include "app.h"

static const char *TAG = "cfg";
static const char *PART = "cfg";
static const char *NS = "riff";
app_cfg_t g_cfg;

static bool s_init;
static void init_part()
{
    if (s_init) return;
    esp_err_t e = nvs_flash_init_partition(PART);
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase_partition(PART);
        e = nvs_flash_init_partition(PART);
    }
    if (e != ESP_OK) ESP_LOGE(TAG, "cfg-Partition: %s", esp_err_to_name(e));
    s_init = true;
}

bool cfg_get_str(const char *key, char *out, size_t len)
{
    init_part();
    nvs_handle_t h;
    out[0] = 0;
    if (nvs_open_from_partition(PART, NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t l = len;
    bool ok = nvs_get_str(h, key, out, &l) == ESP_OK;
    if (!ok) out[0] = 0;
    nvs_close(h);
    return ok;
}

void cfg_set_str(const char *key, const char *val)
{
    init_part();
    nvs_handle_t h;
    if (nvs_open_from_partition(PART, NS, NVS_READWRITE, &h) != ESP_OK) return;
    if (val && *val) nvs_set_str(h, key, val);
    else nvs_erase_key(h, key);
    nvs_commit(h);
    nvs_close(h);
}

void cfg_load()
{
    memset(&g_cfg, 0, sizeof(g_cfg));
    char b[16];
    cfg_get_str("host", g_cfg.host, sizeof(g_cfg.host));
    cfg_get_str("user", g_cfg.user, sizeof(g_cfg.user));
    cfg_get_str("pass", g_cfg.pass, sizeof(g_cfg.pass));
    cfg_get_str("webpass", g_cfg.webpass, sizeof(g_cfg.webpass));
    g_cfg.poll = cfg_get_str("poll", b, sizeof(b)) ? atoi(b) : 10;
    if (g_cfg.poll < 5) g_cfg.poll = 5;
    if (g_cfg.poll > 300) g_cfg.poll = 300;
    g_cfg.plug_temp = cfg_get_str("plugtemp", b, sizeof(b)) && b[0] == '1';
}

void cfg_save()
{
    char b[16];
    cfg_set_str("host", g_cfg.host);
    cfg_set_str("user", g_cfg.user);
    cfg_set_str("pass", g_cfg.pass);
    cfg_set_str("webpass", g_cfg.webpass);
    snprintf(b, sizeof(b), "%u", g_cfg.poll);
    cfg_set_str("poll", b);
    cfg_set_str("plugtemp", g_cfg.plug_temp ? "1" : "0");
}

void cfg_erase_all()
{
    init_part();
    nvs_handle_t h;
    if (nvs_open_from_partition(PART, NS, NVS_READWRITE, &h) != ESP_OK) return;
    nvs_erase_all(h);
    nvs_commit(h);
    nvs_close(h);
}
