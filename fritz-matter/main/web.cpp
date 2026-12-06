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
#include <qrcode.h>
#include "app.h"

static const char *TAG = "web";
extern const char index_html_start[] asm("_binary_index_html_start");
extern const char index_html_end[] asm("_binary_index_html_end");

static bool auth_ok(httpd_req_t *r)
{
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
    httpd_resp_set_hdr(r, "WWW-Authenticate", "Basic realm=\"RiffOS Matter-Bridge\"");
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

static const char *kind_name(char k)
{
    switch (k) {
    case K_PLUG: return "Steckdose";
    case K_LIGHT: return "Lampe";
    case K_THERMO: return "Heizkörperregler";
    case K_TEMP: return "Temperatur";
    case K_HUM: return "Luftfeuchte";
    case K_CONTACT: return "Kontakt";
    }
    return "?";
}

static esp_err_t h_status(httpd_req_t *r)
{
    AUTH();
    cJSON *j = cJSON_CreateObject();
    const esp_app_desc_t *d = esp_app_get_description();
    cJSON_AddStringToObject(j, "version", d->version);
    cJSON_AddStringToObject(j, "chip", CONFIG_IDF_TARGET);
    cJSON_AddNumberToObject(j, "uptime", uptime_s());
    cJSON_AddNumberToObject(j, "heap", heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(j, "heap_min", heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(j, "psram", heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    char ssid[33], ip[16];
    int rssi;
    wifi_info(ssid, sizeof(ssid), ip, sizeof(ip), &rssi);
    cJSON *w = cJSON_AddObjectToObject(j, "wifi");
    cJSON_AddStringToObject(w, "ssid", ssid);
    cJSON_AddStringToObject(w, "ip", ip);
    cJSON_AddNumberToObject(w, "rssi", rssi);
    cJSON *fz = cJSON_AddObjectToObject(j, "fritz");
    cJSON_AddBoolToObject(fz, "ok", g_fritz.ok);
    cJSON_AddStringToObject(fz, "err", g_fritz.err);
    cJSON_AddNumberToObject(fz, "age", g_fritz.last ? (int)(uptime_s() - g_fritz.last) : -1);
    cJSON_AddNumberToObject(fz, "devices", g_fritz.devices);
    cJSON *c = cJSON_AddObjectToObject(j, "cfg");
    cJSON_AddStringToObject(c, "host", g_cfg.host);
    cJSON_AddStringToObject(c, "user", g_cfg.user);
    cJSON_AddBoolToObject(c, "has_pass", g_cfg.pass[0] != 0);
    cJSON_AddBoolToObject(c, "has_webpass", g_cfg.webpass[0] != 0);
    cJSON_AddNumberToObject(c, "poll", g_cfg.poll);
    cJSON_AddBoolToObject(c, "plug_temp", g_cfg.plug_temp);
    matter_info_t mi;
    matter_info(&mi);
    cJSON *m = cJSON_AddObjectToObject(j, "matter");
    cJSON_AddStringToObject(m, "qr", mi.qr);
    cJSON_AddStringToObject(m, "manual", mi.manual);
    cJSON_AddNumberToObject(m, "fabrics", mi.fabrics);
    cJSON_AddBoolToObject(m, "window", mi.window_open);
    cJSON *arr = cJSON_AddArrayToObject(j, "devices");
    int n = 0;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    for (func_t *f = g_funcs; f; f = f->next) {
        cJSON *o = cJSON_CreateObject();
        char k[2] = {f->kind, 0};
        cJSON_AddStringToObject(o, "ain", f->ain);
        cJSON_AddStringToObject(o, "kind", k);
        cJSON_AddStringToObject(o, "type", kind_name(f->kind));
        cJSON_AddStringToObject(o, "label", func_label(f));
        cJSON_AddStringToObject(o, "fname", f->fname);
        cJSON_AddStringToObject(o, "name", f->name);
        cJSON_AddStringToObject(o, "model", f->model);
        cJSON_AddNumberToObject(o, "ep", f->ep);
        cJSON_AddBoolToObject(o, "present", f->present);
        cJSON_AddBoolToObject(o, "ignored", f->ignored);
        cJSON_AddBoolToObject(o, "seen", f->seen);
        if (f->kind == K_PLUG || f->kind == K_LIGHT) cJSON_AddBoolToObject(o, "on", f->on);
        if (f->kind == K_LIGHT) cJSON_AddNumberToObject(o, "level", f->level);
        if (f->kind == K_PLUG && f->power_mw >= 0) cJSON_AddNumberToObject(o, "power", f->power_mw / 1000.0);
        if (f->kind == K_PLUG) cJSON_AddBoolToObject(o, "locked", f->locked);
        if (f->temp != INT16_MIN && (f->kind == K_THERMO || f->kind == K_TEMP)) cJSON_AddNumberToObject(o, "temp", f->temp / 100.0);
        if (f->kind == K_HUM && f->hum >= 0) cJSON_AddNumberToObject(o, "hum", f->hum / 100.0);
        if (f->kind == K_THERMO) {
            if (f->tsoll > 0) cJSON_AddNumberToObject(o, "tsoll", f->tsoll / 100.0);
            cJSON_AddBoolToObject(o, "on", f->tsoll != 0);
        }
        if (f->kind == K_CONTACT) cJSON_AddBoolToObject(o, "open", f->contact);
        if (f->battery >= 0) cJSON_AddNumberToObject(o, "battery", f->battery);
        cJSON_AddItemToArray(arr, o);
        if (f->ep) n++;
    }
    xSemaphoreGive(g_lock);
    cJSON_AddNumberToObject(j, "endpoints", n);
    cJSON_AddNumberToObject(j, "endpoints_max", CONFIG_ESP_MATTER_MAX_DYNAMIC_ENDPOINT_COUNT - 2);
    return send_json(r, j);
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
    bool plug_before = g_cfg.plug_temp;
    if (cJSON_GetObjectItem(j, "host")) strlcpy(g_cfg.host, jstr(j, "host"), sizeof(g_cfg.host));
    if (cJSON_GetObjectItem(j, "user")) strlcpy(g_cfg.user, jstr(j, "user"), sizeof(g_cfg.user));
    if (cJSON_IsString(cJSON_GetObjectItem(j, "pass")) && jstr(j, "pass")[0]) strlcpy(g_cfg.pass, jstr(j, "pass"), sizeof(g_cfg.pass));
    if (cJSON_IsString(cJSON_GetObjectItem(j, "webpass"))) strlcpy(g_cfg.webpass, jstr(j, "webpass"), sizeof(g_cfg.webpass));
    cJSON *p = cJSON_GetObjectItem(j, "poll");
    if (cJSON_IsNumber(p)) g_cfg.poll = p->valueint < 5 ? 5 : p->valueint > 300 ? 300 : p->valueint;
    cJSON *pt = cJSON_GetObjectItem(j, "plug_temp");
    if (cJSON_IsBool(pt)) g_cfg.plug_temp = cJSON_IsTrue(pt);
    cJSON_Delete(j);
    cfg_save();
    cmd_t c = {};
    c.type = C_CFG_CHANGED;
    fritz_post(c);
    (void)plug_before;
    return send_ok(r, true);
}

static esp_err_t h_test(httpd_req_t *r)
{
    AUTH();
    char msg[128];
    fritz_test_login(msg, sizeof(msg));
    return send_ok(r, strstr(msg, "klappt") != nullptr, msg);
}

static esp_err_t h_device(httpd_req_t *r)
{
    AUTH();
    cJSON *j = read_json(r);
    if (!j) return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "JSON");
    cmd_t c = {};
    strlcpy(c.ain, jstr(j, "ain"), sizeof(c.ain));
    c.kind = jstr(j, "kind", "?")[0];
    const char *a = jstr(j, "action");
    bool ok = true;
    if (!strcmp(a, "rename")) { c.type = C_RENAME; strlcpy(c.text, jstr(j, "name"), sizeof(c.text)); }
    else if (!strcmp(a, "remove")) c.type = C_REMOVE;
    else if (!strcmp(a, "readd")) c.type = C_READD;
    else if (!strcmp(a, "on") || !strcmp(a, "off")) { c.type = C_SWITCH; c.value = !strcmp(a, "on"); }
    else ok = false;
    cJSON_Delete(j);
    if (ok) ok = fritz_post(c);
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
    if (arg) {                      // alles: auch FRITZ-Zugang und WLAN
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
        {"/api/test", HTTP_POST, h_test, nullptr},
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
