// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// Weboberfläche im Heimnetz: Status, Geräte, Matter-Code, Einstellungen, Update
#include <string.h>
#include <esp_log.h>
#include <esp_http_server.h>
#include <esp_ota_ops.h>
#include <esp_image_format.h>
#include <esp_app_desc.h>
#include <esp_heap_caps.h>
#include <esp_wifi.h>
#include <esp_chip_info.h>
#include <mbedtls/base64.h>
#include <cJSON.h>
#include <lwip/sockets.h>
#include <qrcode.h>
#include "app.h"

static const char *TAG = "web";
extern const char index_html_start[] asm("_binary_index_html_start");
extern const char index_html_end[] asm("_binary_index_html_end");

// Fremde Webseiten im selben Browser dürfen nichts auslösen: Origin muss zu dieser Seite gehören
static bool origin_ok(httpd_req_t *r)
{
    char o[96], h[80];
    if (r->method != HTTP_POST) return true;
    size_t n = httpd_req_get_hdr_value_len(r, "Origin");
    if (!n) return true;                // kein Browser
    if (httpd_req_get_hdr_value_str(r, "Origin", o, sizeof(o)) != ESP_OK ||
        httpd_req_get_hdr_value_str(r, "Host", h, sizeof(h)) != ESP_OK) return false;
    const char *p = strstr(o, "://");
    return p && !strcasecmp(p + 3, h);
}

static bool auth_ok(httpd_req_t *r)
{
    if (!origin_ok(r)) {
        httpd_resp_send_err(r, HTTPD_403_FORBIDDEN, "Fremde Seite");
        return false;
    }
    if (!g_cfg.webpass[0]) return true;
    char hdr[160];
    if (httpd_req_get_hdr_value_str(r, "Authorization", hdr, sizeof(hdr)) == ESP_OK && !strncmp(hdr, "Basic ", 6)) {
        uint8_t dec[120];
        size_t n = 0;
        if (mbedtls_base64_decode(dec, sizeof(dec) - 1, &n, (const uint8_t *)hdr + 6, strlen(hdr + 6)) == 0) {
            dec[n] = 0;
            const char *colon = strchr((char *)dec, ':');
            if (colon && !strcmp(colon + 1, g_cfg.webpass)) return true;
        }
    }
    httpd_resp_set_status(r, "401 Unauthorized");
    httpd_resp_set_hdr(r, "WWW-Authenticate", "Basic realm=\"RiffOS Minicloud\"");
    httpd_resp_send(r, "Anmeldung nötig", HTTPD_RESP_USE_STRLEN);
    return false;
}

#define AUTH() do { if (!auth_ok(r)) return ESP_OK; } while (0)

static esp_err_t send_json(httpd_req_t *r, cJSON *j)
{
    char *s = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    httpd_resp_set_type(r, "application/json; charset=utf-8");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    esp_err_t e = httpd_resp_sendstr(r, s ? s : "{}");
    free(s);
    return e;
}

static esp_err_t send_ok(httpd_req_t *r, bool ok, const char *msg = nullptr)
{
    cJSON *j = cJSON_CreateObject();
    cJSON_AddBoolToObject(j, "ok", ok);
    if (msg) cJSON_AddStringToObject(j, "msg", msg);
    return send_json(r, j);
}

static cJSON *read_json(httpd_req_t *r)
{
    if (r->content_len > 4096) return nullptr;
    char *b = (char *)calloc(1, r->content_len + 1);
    int got = 0;
    while (got < (int)r->content_len) {
        int n = httpd_req_recv(r, b + got, r->content_len - got);
        if (n <= 0) break;
        got += n;
    }
    cJSON *j = cJSON_Parse(b);
    free(b);
    return j;
}

static const char *jstr(cJSON *j, const char *k, const char *def = "")
{
    cJSON *v = cJSON_GetObjectItem(j, k);
    return cJSON_IsString(v) ? v->valuestring : def;
}

static esp_err_t h_index(httpd_req_t *r)
{
    AUTH();
    httpd_resp_set_type(r, "text/html; charset=utf-8");
    return httpd_resp_send(r, index_html_start, index_html_end - index_html_start - 1);
}

static esp_err_t chunk(httpd_req_t *r, cJSON *j, bool cut)
{
    char *s = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    if (!s) return ESP_ERR_NO_MEM;
    size_t n = strlen(s);
    if (cut) n--;                       // schließende Klammer weg, es geht noch weiter
    esp_err_t e = httpd_resp_send_chunk(r, s, n);
    free(s);
    return e;
}

static cJSON *dev_json(rdev_t *d)        // Aufrufer hält g_lock
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddStringToObject(o, "id", d->id);
    cJSON_AddStringToObject(o, "ip", d->ip);
    cJSON_AddStringToObject(o, "name", d->name);
    cJSON_AddStringToObject(o, "app", d->app);
    cJSON_AddStringToObject(o, "ver", d->ver);
    cJSON_AddBoolToObject(o, "riffos", d->riffos);
    cJSON_AddBoolToObject(o, "auth", d->auth);
    cJSON_AddBoolToObject(o, "adopted", d->adopted);
    if (!d->adopted) return o;
    cJSON_AddBoolToObject(o, "ok", d->ok);
    if (d->err[0]) cJSON_AddStringToObject(o, "err", d->err);
    if (d->rssi) cJSON_AddNumberToObject(o, "rssi", d->rssi);
    cJSON *a = cJSON_AddArrayToObject(o, "f");
    for (func_t *f = g_funcs; f; f = f->next) {
        if (f->d != d) continue;
        cJSON *x = cJSON_CreateObject();
        char k[12];
        func_key(f, k, sizeof(k));
        cJSON_AddStringToObject(x, "key", k);
        cJSON_AddStringToObject(x, "label", func_label(f));
        cJSON_AddStringToObject(x, "fname", f->fname);
        cJSON_AddStringToObject(x, "name", f->name);
        cJSON_AddBoolToObject(x, "on", f->want_on >= 0 ? f->want_on : f->on);
        if (is_light(f)) cJSON_AddNumberToObject(x, "level", f->want_level >= 0 ? f->want_level : f->level);
        if (f->power_mw >= 0) cJSON_AddNumberToObject(x, "power", f->power_mw / 1000.0);
        if (f->energy_wh >= 0) cJSON_AddNumberToObject(x, "energy", f->energy_wh);
        cJSON_AddBoolToObject(x, "matter", f->ep != 0);
        if (f->nospace) cJSON_AddBoolToObject(x, "nospace", true);
        cJSON_AddItemToArray(a, x);
    }
    return o;
}

static esp_err_t h_status(httpd_req_t *r)
{
    AUTH();
    cJSON *j = cJSON_CreateObject();
    const esp_app_desc_t *ad = esp_app_get_description();
    cJSON_AddStringToObject(j, "version", ad->version);
    cJSON_AddStringToObject(j, "chip", CONFIG_IDF_TARGET);
    cJSON_AddNumberToObject(j, "uptime", uptime_s());
    cJSON_AddNumberToObject(j, "heap", heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(j, "heap_min", heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(j, "heap_block", heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
    cJSON_AddNumberToObject(j, "psram", heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    char ssid[33], ip[16];
    int rssi;
    wifi_info(ssid, sizeof(ssid), ip, sizeof(ip), &rssi);
    cJSON *w = cJSON_AddObjectToObject(j, "wifi");
    cJSON_AddStringToObject(w, "ssid", ssid);
    cJSON_AddStringToObject(w, "ip", ip);
    cJSON_AddNumberToObject(w, "rssi", rssi);
    cJSON *c = cJSON_AddObjectToObject(j, "cfg");
    cJSON_AddBoolToObject(c, "has_devpass", g_cfg.devpass[0] != 0);
    cJSON_AddBoolToObject(c, "has_webpass", g_cfg.webpass[0] != 0);
    cJSON_AddNumberToObject(c, "poll", g_cfg.poll);
    cJSON_AddBoolToObject(c, "autoadd", g_cfg.autoadd);
    cJSON_AddBoolToObject(j, "scan", scan_busy());
    cJSON_AddStringToObject(j, "msg", riff_msg());
    matter_info_t mi;
    matter_info(&mi);
    cJSON *m = cJSON_AddObjectToObject(j, "matter");
    cJSON_AddStringToObject(m, "manual", mi.manual);
    cJSON_AddNumberToObject(m, "fabrics", mi.fabrics);
    cJSON_AddBoolToObject(m, "window", mi.window_open);
    int n = 0;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    for (func_t *f = g_funcs; f; f = f->next) if (f->ep) n++;
    xSemaphoreGive(g_lock);
    cJSON_AddNumberToObject(j, "endpoints", n);
    cJSON_AddNumberToObject(j, "endpoints_max", CONFIG_ESP_MATTER_MAX_DYNAMIC_ENDPOINT_COUNT - 2);
    // Geräte einzeln senden, damit die Antwort nicht komplett in den Speicher muss
    httpd_resp_set_type(r, "application/json; charset=utf-8");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    if (chunk(r, j, true) != ESP_OK) return ESP_FAIL;
    httpd_resp_send_chunk(r, ",\"devices\":[", HTTPD_RESP_USE_STRLEN);
    bool first = true;
    for (rdev_t *d = g_devs; d; d = d->next) {
        xSemaphoreTake(g_lock, portMAX_DELAY);
        cJSON *o = dev_json(d);
        xSemaphoreGive(g_lock);
        if (!first) httpd_resp_send_chunk(r, ",", 1);
        first = false;
        if (chunk(r, o, false) != ESP_OK) return ESP_FAIL;
    }
    httpd_resp_send_chunk(r, "]}", 2);
    return httpd_resp_send_chunk(r, nullptr, 0);
}

// ---------- QR-Code als SVG ----------
static char *s_svg;
static void qr_cb(esp_qrcode_handle_t q)
{
    int n = esp_qrcode_get_size(q);
    size_t cap = 256 + (size_t)n * n * 16;
    s_svg = (char *)malloc(cap);
    if (!s_svg) return;
    int b = 4, w = n + 2 * b;
    size_t o = snprintf(s_svg, cap, "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 %d %d\" shape-rendering=\"crispEdges\">"
                        "<rect width=\"%d\" height=\"%d\" fill=\"#fff\"/><path fill=\"#000\" d=\"", w, w, w, w);
    for (int y = 0; y < n; y++)
        for (int x = 0; x < n; x++)
            if (esp_qrcode_get_module(q, x, y) && o + 24 < cap) o += snprintf(s_svg + o, cap - o, "M%d %dh1v1h-1z", x + b, y + b);
    snprintf(s_svg + o, cap - o, "\"/></svg>");
}

static esp_err_t h_qr(httpd_req_t *r)
{
    AUTH();
    matter_info_t mi;
    matter_info(&mi);
    if (!mi.qr[0]) return httpd_resp_send_err(r, HTTPD_404_NOT_FOUND, "kein Code");
    esp_qrcode_config_t qc = {};
    qc.display_func = qr_cb;
    qc.max_qrcode_version = 10;
    qc.qrcode_ecc_level = ESP_QRCODE_ECC_MED;
    s_svg = nullptr;
    esp_qrcode_generate(&qc, mi.qr);
    if (!s_svg) return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "QR");
    httpd_resp_set_type(r, "image/svg+xml");
    esp_err_t e = httpd_resp_sendstr(r, s_svg);
    free(s_svg);
    s_svg = nullptr;
    return e;
}

// ---------- Einstellungen ----------
static esp_err_t h_config(httpd_req_t *r)
{
    AUTH();
    cJSON *j = read_json(r);
    if (!j) return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "JSON");
    if (cJSON_IsString(cJSON_GetObjectItem(j, "devpass"))) {
        strlcpy(g_cfg.devpass, jstr(j, "devpass"), sizeof(g_cfg.devpass));
        xSemaphoreTake(g_lock, portMAX_DELAY);
        for (rdev_t *d = g_devs; d; d = d->next) if (!d->ok) d->next_poll = 0;
        xSemaphoreGive(g_lock);
        riff_wake();
    }
    if (cJSON_IsString(cJSON_GetObjectItem(j, "webpass"))) strlcpy(g_cfg.webpass, jstr(j, "webpass"), sizeof(g_cfg.webpass));
    cJSON *p = cJSON_GetObjectItem(j, "poll");
    if (cJSON_IsNumber(p)) g_cfg.poll = p->valueint < 2 ? 2 : p->valueint > 300 ? 300 : p->valueint;
    cJSON *a = cJSON_GetObjectItem(j, "autoadd");
    if (cJSON_IsBool(a)) g_cfg.autoadd = cJSON_IsTrue(a);
    cJSON_Delete(j);
    cfg_save();
    return send_ok(r, true);
}

static esp_err_t h_scan(httpd_req_t *r)
{
    AUTH();
    scan_request();
    return send_ok(r, true, "Suche läuft, das dauert etwa eine Minute");
}

static esp_err_t h_device(httpd_req_t *r)
{
    AUTH();
    cJSON *j = read_json(r);
    if (!j) return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "JSON");
    cmd_t c = {};
    strlcpy(c.id, jstr(j, "id"), sizeof(c.id));
    strlcpy(c.key, jstr(j, "key"), sizeof(c.key));
    const char *a = jstr(j, "action");
    bool ok = true, post = true;
    if (!strcmp(a, "on") || !strcmp(a, "off") || !strcmp(a, "level")) {
        post = false;
        cJSON *v = cJSON_GetObjectItem(j, "value");
        xSemaphoreTake(g_lock, portMAX_DELAY);
        rdev_t *d = dev_find(c.id);
        func_t *f = d && d->adopted ? func_find(d, c.key) : nullptr;
        if (!f || !d->ok) ok = false;
        else if (a[0] == 'l') ok = is_light(f) && cJSON_IsNumber(v) && riff_want(f, 1, v->valueint);
        else ok = riff_want(f, a[1] == 'n', -1);
        xSemaphoreGive(g_lock);
    }
    else if (!strcmp(a, "rename")) { c.type = C_RENAME; strlcpy(c.text, jstr(j, "name"), sizeof(c.text)); }
    else if (!strcmp(a, "adopt")) c.type = C_ADOPT;
    else if (!strcmp(a, "adopt_all")) c.type = C_ADOPT_ALL;
    else if (!strcmp(a, "forget")) c.type = C_FORGET;
    else if (!strcmp(a, "matter")) { c.type = C_MATTER; c.value = cJSON_IsTrue(cJSON_GetObjectItem(j, "value")); }
    else if (!strcmp(a, "add_ip")) {
        c.type = C_ADD_IP;
        strlcpy(c.text, jstr(j, "ip"), sizeof(c.text));
        in_addr x;
        ok = inet_pton(AF_INET, c.text, &x) == 1;
    }
    else ok = false;
    cJSON_Delete(j);
    if (ok && post) ok = riff_post(c);
    return send_ok(r, ok);
}

static void reboot_task(void *)
{
    vTaskDelay(pdMS_TO_TICKS(1200));
    esp_restart();
}

static esp_err_t h_wifi(httpd_req_t *r)
{
    AUTH();
    cJSON *j = read_json(r);
    if (!j) return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "JSON");
    const char *ssid = jstr(j, "ssid"), *pw = jstr(j, "pass");
    bool ok = ssid[0] && strlen(ssid) <= 32 && strlen(pw) <= 63;
    if (ok) {
        wifi_config_t wc = {};
        strlcpy((char *)wc.sta.ssid, ssid, sizeof(wc.sta.ssid));
        strlcpy((char *)wc.sta.password, pw, sizeof(wc.sta.password));
        esp_wifi_set_storage(WIFI_STORAGE_FLASH);
        ok = esp_wifi_set_config(WIFI_IF_STA, &wc) == ESP_OK;
    }
    cJSON_Delete(j);
    send_ok(r, ok);
    if (ok) xTaskCreate(reboot_task, "rb", 2048, nullptr, 5, nullptr);
    return ESP_OK;
}

static esp_err_t h_window(httpd_req_t *r)
{
    AUTH();
    return send_ok(r, matter_open_window() == ESP_OK);
}

static esp_err_t h_reboot(httpd_req_t *r)
{
    AUTH();
    send_ok(r, true);
    xTaskCreate(reboot_task, "rb", 2048, nullptr, 5, nullptr);
    return ESP_OK;
}

static void reset_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(1000));
    if (arg) {                      // alles: auch Geräte und WLAN
        cfg_erase_all();
        esp_wifi_restore();
    }
    matter_factory_reset();
    esp_restart();
}

static esp_err_t h_reset(httpd_req_t *r)
{
    AUTH();
    cJSON *j = read_json(r);
    bool all = j && !strcmp(jstr(j, "what"), "all");
    cJSON_Delete(j);
    send_ok(r, true);
    xTaskCreate(reset_task, "rst", 4096, all ? (void *)1 : nullptr, 5, nullptr);
    return ESP_OK;
}

// ---------- Update: Rohdaten der .bin im Body ----------
static esp_err_t h_ota(httpd_req_t *r)
{
    AUTH();
    const esp_partition_t *part = esp_ota_get_next_update_partition(nullptr);
    if (!part || r->content_len < 100000 || r->content_len > part->size)
        return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "Datei passt nicht");
    esp_ota_handle_t oh;
    if (esp_ota_begin(part, r->content_len, &oh) != ESP_OK) return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "OTA");
    char *buf = (char *)malloc(4096);
    int left = r->content_len;
    bool ok = buf != nullptr;
    bool first = true;
    while (ok && left > 0) {
        int n = httpd_req_recv(r, buf, left < 4096 ? left : 4096);
        if (n == HTTPD_SOCK_ERR_TIMEOUT) continue;
        if (n <= 0) { ok = false; break; }
        if (first) {
            first = false;
            // Kopf prüfen: richtiger Chip?
            if (n < (int)(sizeof(esp_image_header_t)) || ((esp_image_header_t *)buf)->magic != 0xE9 ||
                ((esp_image_header_t *)buf)->chip_id != CONFIG_IDF_FIRMWARE_CHIP_ID) { ok = false; break; }
        }
        ok = esp_ota_write(oh, buf, n) == ESP_OK;
        left -= n;
    }
    free(buf);
    if (ok) ok = esp_ota_end(oh) == ESP_OK;
    else esp_ota_abort(oh);
    if (ok) ok = esp_ota_set_boot_partition(part) == ESP_OK;
    ESP_LOGI(TAG, "Update %s", ok ? "fertig, Neustart" : "fehlgeschlagen");
    send_ok(r, ok, ok ? "Update geladen, Neustart" : "Update fehlgeschlagen (falsche Datei für diesen Chip?)");
    if (ok) xTaskCreate(reboot_task, "rb", 2048, nullptr, 5, nullptr);
    return ESP_OK;
}

void web_start()
{
    httpd_config_t hc = HTTPD_DEFAULT_CONFIG();
    hc.stack_size = 7168;
    hc.max_uri_handlers = 16;
    hc.lru_purge_enable = true;
    hc.max_open_sockets = 4;
    httpd_handle_t srv;
    if (httpd_start(&srv, &hc) != ESP_OK) { ESP_LOGE(TAG, "Webserver startet nicht"); return; }
    httpd_uri_t u[] = {
        {"/", HTTP_GET, h_index, nullptr},
        {"/api/status", HTTP_GET, h_status, nullptr},
        {"/api/qr.svg", HTTP_GET, h_qr, nullptr},
        {"/api/config", HTTP_POST, h_config, nullptr},
        {"/api/scan", HTTP_POST, h_scan, nullptr},
        {"/api/device", HTTP_POST, h_device, nullptr},
        {"/api/wifi", HTTP_POST, h_wifi, nullptr},
        {"/api/window", HTTP_POST, h_window, nullptr},
        {"/api/reboot", HTTP_POST, h_reboot, nullptr},
        {"/api/reset", HTTP_POST, h_reset, nullptr},
        {"/api/ota", HTTP_POST, h_ota, nullptr},
    };
    for (auto &x : u) httpd_register_uri_handler(srv, &x);
    ESP_LOGI(TAG, "Weboberfläche läuft (Port 80)");
}
