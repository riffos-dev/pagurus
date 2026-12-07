// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// Einrichtungs-WLAN "RiffOS-Matter-XXXX" (offen, 192.168.4.1): WLAN + FRITZ!Box eintragen, dann Neustart
#include <string.h>
#include <esp_log.h>
#include <esp_wifi.h>
#include <esp_netif.h>
#include <esp_event.h>
#include <esp_mac.h>
#include <esp_http_server.h>
#include <lwip/sockets.h>
#include <cJSON.h>
#include "app.h"

static const char *TAG = "portal";
extern const char portal_html_start[] asm("_binary_portal_html_start");
extern const char portal_html_end[] asm("_binary_portal_html_end");

// ---------- DNS: jede Anfrage auf 192.168.4.1 (Handy öffnet die Seite von selbst) ----------
static void dns_task(void *)
{
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    sockaddr_in a = {};
    a.sin_family = AF_INET;
    a.sin_port = htons(53);
    a.sin_addr.s_addr = htonl(INADDR_ANY);
    bind(s, (sockaddr *)&a, sizeof(a));
    uint8_t b[512];
    for (;;) {
        sockaddr_in from;
        socklen_t fl = sizeof(from);
        int n = recvfrom(s, b, sizeof(b) - 16, 0, (sockaddr *)&from, &fl);
        if (n < 12) continue;
        b[2] = 0x81; b[3] = 0x80;               // Antwort, keine Fehler
        b[6] = 0; b[7] = 1;                     // eine Antwort
        b[8] = b[9] = b[10] = b[11] = 0;
        int p = 12;
        while (p < n && b[p]) p += b[p] + 1;    // Name überspringen
        p += 5;                                 // 0, Typ, Klasse
        if (p > n) continue;
        uint8_t ans[] = {0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 30, 0, 4, 192, 168, 4, 1};
        memcpy(b + p, ans, sizeof(ans));
        sendto(s, b, p + sizeof(ans), 0, (sockaddr *)&from, fl);
    }
}

static esp_err_t h_index(httpd_req_t *r)
{
    httpd_resp_set_type(r, "text/html; charset=utf-8");
    return httpd_resp_send(r, portal_html_start, portal_html_end - portal_html_start - 1);
}

static esp_err_t h_redirect(httpd_req_t *r)
{
    httpd_resp_set_status(r, "302 Found");
    httpd_resp_set_hdr(r, "Location", "http://192.168.4.1/");
    return httpd_resp_send(r, nullptr, 0);
}

static esp_err_t h_scan(httpd_req_t *r)
{
    wifi_scan_config_t sc = {};
    esp_wifi_scan_start(&sc, true);
    uint16_t n = 30;
    wifi_ap_record_t *ap = (wifi_ap_record_t *)calloc(n, sizeof(wifi_ap_record_t));
    esp_wifi_scan_get_ap_records(&n, ap);
    cJSON *arr = cJSON_CreateArray();
    for (int i = 0; i < n; i++) {
        bool dup = false;
        for (int j = 0; j < i; j++) dup |= !strcmp((char *)ap[i].ssid, (char *)ap[j].ssid);
        if (dup || !ap[i].ssid[0]) continue;
        cJSON *o = cJSON_CreateObject();
        cJSON_AddStringToObject(o, "ssid", (char *)ap[i].ssid);
        cJSON_AddNumberToObject(o, "rssi", ap[i].rssi);
        cJSON_AddBoolToObject(o, "open", ap[i].authmode == WIFI_AUTH_OPEN);
        cJSON_AddItemToArray(arr, o);
    }
    free(ap);
    char *s = cJSON_PrintUnformatted(arr);
    cJSON_Delete(arr);
    httpd_resp_set_type(r, "application/json");
    httpd_resp_sendstr(r, s);
    free(s);
    return ESP_OK;
}

static cJSON *read_json(httpd_req_t *r)
{
    if (r->content_len > 2048) return nullptr;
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

static const char *jstr(cJSON *j, const char *k)
{
    cJSON *v = cJSON_GetObjectItem(j, k);
    return cJSON_IsString(v) ? v->valuestring : "";
}

static void reboot_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(1500));
    if (arg) esp_wifi_set_mode(WIFI_MODE_STA);
    esp_restart();
}

static esp_err_t h_setup(httpd_req_t *r)
{
    cJSON *j = read_json(r);
    if (!j) return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "JSON");
    const char *ssid = jstr(j, "ssid"), *pw = jstr(j, "pass");
    if (!ssid[0] || strlen(ssid) > 32 || strlen(pw) > 63) {
        cJSON_Delete(j);
        return httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, "WLAN-Name fehlt");
    }
    strlcpy(g_cfg.host, jstr(j, "host"), sizeof(g_cfg.host));
    strlcpy(g_cfg.user, jstr(j, "user"), sizeof(g_cfg.user));
    strlcpy(g_cfg.pass, jstr(j, "fpass"), sizeof(g_cfg.pass));
    cfg_save();
    wifi_config_t wc = {};
    strlcpy((char *)wc.sta.ssid, ssid, sizeof(wc.sta.ssid));
    strlcpy((char *)wc.sta.password, pw, sizeof(wc.sta.password));
    esp_wifi_set_storage(WIFI_STORAGE_FLASH);
    esp_err_t e = esp_wifi_set_config(WIFI_IF_STA, &wc);
    cJSON_Delete(j);
    ESP_LOGI(TAG, "WLAN „%s“ gespeichert (%s), Neustart", ssid, esp_err_to_name(e));
    httpd_resp_set_type(r, "application/json");
    httpd_resp_sendstr(r, "{\"ok\":true}");
    xTaskCreate(reboot_task, "rb", 3072, (void *)1, 5, nullptr);
    return ESP_OK;
}

static esp_err_t h_skip(httpd_req_t *r)
{
    cfg_set_str("noportal", "1");
    httpd_resp_set_type(r, "application/json");
    httpd_resp_sendstr(r, "{\"ok\":true}");
    xTaskCreate(reboot_task, "rb", 3072, (void *)1, 5, nullptr);
    return ESP_OK;
}

void portal_run()
{
    ESP_ERROR_CHECK(esp_netif_init());
    esp_event_loop_create_default();
    esp_netif_create_default_wifi_ap();
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t ic = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&ic));
    esp_wifi_set_storage(WIFI_STORAGE_RAM);
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP);
    wifi_config_t ap = {};
    int l = snprintf((char *)ap.ap.ssid, sizeof(ap.ap.ssid), "RiffOS-Matter-%02X%02X", mac[4], mac[5]);
    ap.ap.ssid_len = l;
    ap.ap.channel = 6;
    ap.ap.max_connection = 4;
    ap.ap.authmode = WIFI_AUTH_OPEN;
    esp_wifi_set_mode(WIFI_MODE_APSTA);
    esp_wifi_set_config(WIFI_IF_AP, &ap);
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_LOGI(TAG, "Einrichtungs-WLAN %s offen, http://192.168.4.1/", ap.ap.ssid);

    xTaskCreate(dns_task, "dns", 3072, nullptr, 4, nullptr);
    httpd_config_t hc = HTTPD_DEFAULT_CONFIG();
    hc.uri_match_fn = httpd_uri_match_wildcard;
    hc.stack_size = 6144;
    httpd_handle_t srv;
    ESP_ERROR_CHECK(httpd_start(&srv, &hc));
    httpd_uri_t u[] = {
        {"/", HTTP_GET, h_index, nullptr},
        {"/api/scan", HTTP_GET, h_scan, nullptr},
        {"/api/setup", HTTP_POST, h_setup, nullptr},
        {"/api/skip", HTTP_POST, h_skip, nullptr},
        {"/*", HTTP_GET, h_redirect, nullptr},
    };
    for (auto &x : u) httpd_register_uri_handler(srv, &x);
    for (;;) vTaskDelay(portMAX_DELAY);
}
