// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// RiffOS Minicloud – Start, WLAN-Hilfen, BOOT-Taste
#include <string.h>
#include <esp_log.h>
#include <esp_app_desc.h>
#include <esp_wifi.h>
#include <esp_netif.h>
#include <nvs_flash.h>
#include <nvs.h>
#include <driver/gpio.h>
#include <esp_matter.h>
#include <platform/CHIPDeviceLayer.h>
#include "app.h"

static const char *TAG = "main";
using namespace esp_matter;
using namespace esp_matter::endpoint;

void bridge_set_node(node_t *node, uint16_t aggregator);
esp_err_t bridge_attribute_cb(attribute::callback_type_t type, uint16_t ep, uint32_t cl, uint32_t at,
                              esp_matter_attr_val_t *val, void *priv);

// Station-WLAN im NVS des WLAN-Treibers hinterlegt? (gesetzt vom Einrichtungs-WLAN oder per Matter-App)
bool wifi_sta_configured()
{
    nvs_handle_t h;
    if (nvs_open("nvs.net80211", NVS_READONLY, &h) != ESP_OK) return false;
    uint8_t buf[40] = {};
    size_t len = sizeof(buf);
    bool ok = nvs_get_blob(h, "sta.ssid", buf, &len) == ESP_OK && len >= 5;
    nvs_close(h);
    if (!ok) return false;
    uint32_t l;
    memcpy(&l, buf, 4);
    return l > 0 && l <= 32;
}

void wifi_info(char *ssid, size_t len, char *ip, size_t iplen, int *rssi)
{
    ssid[0] = 0;
    ip[0] = 0;
    *rssi = 0;
    wifi_ap_record_t ap;
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
        strlcpy(ssid, (const char *)ap.ssid, len);
        *rssi = ap.rssi;
    }
    esp_netif_t *n = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    esp_netif_ip_info_t ii;
    if (n && esp_netif_get_ip_info(n, &ii) == ESP_OK) snprintf(ip, iplen, IPSTR, IP2STR(&ii.ip));
}

static void event_cb(const ChipDeviceEvent *event, intptr_t)
{
    switch (event->Type) {
    case chip::DeviceLayer::DeviceEventType::kCommissioningComplete:
        ESP_LOGI(TAG, "Matter: eingebunden");
        break;
    case chip::DeviceLayer::DeviceEventType::kFailSafeTimerExpired:
        ESP_LOGW(TAG, "Matter: Einbinden abgebrochen");
        break;
    case chip::DeviceLayer::DeviceEventType::kCommissioningWindowOpened:
        ESP_LOGI(TAG, "Matter: Kopplungsfenster offen");
        break;
    default:
        break;
    }
}

static esp_err_t identify_cb(identification::callback_type_t, uint16_t, uint8_t, uint8_t, void *) { return ESP_OK; }

// BOOT-Taste (GPIO0): 3–9 s halten = WLAN vergessen (Einrichtungs-WLAN startet), ab 10 s = alles zurücksetzen
static void button_task(void *arg)
{
    bool matter_running = arg != nullptr;
    gpio_config_t io = {};
    io.pin_bit_mask = 1ULL << GPIO_NUM_0;
    io.mode = GPIO_MODE_INPUT;
    io.pull_up_en = GPIO_PULLUP_ENABLE;
    gpio_config(&io);
    uint32_t down = 0;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(100));
        bool pressed = gpio_get_level(GPIO_NUM_0) == 0;
        if (pressed) { down++; continue; }
        if (down >= 100) {
            ESP_LOGW(TAG, "BOOT-Taste: alles zurücksetzen");
            cfg_erase_all();
            esp_wifi_restore();
            if (matter_running) matter_factory_reset();
            nvs_flash_erase();
            esp_restart();
        } else if (down >= 30) {
            ESP_LOGW(TAG, "BOOT-Taste: WLAN vergessen");
            cfg_set_str("noportal", nullptr);
            esp_wifi_restore();
            vTaskDelay(pdMS_TO_TICKS(300));
            esp_restart();
        }
        down = 0;
    }
}

extern "C" void app_main()
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    cfg_load();
    g_lock = xSemaphoreCreateMutex();
    devs_load();
    ESP_LOGI(TAG, "%s %s", APP_NAME, esp_app_get_description()->version);

    char skip[4];
    cfg_get_str("noportal", skip, sizeof(skip));
    if (!wifi_sta_configured() && skip[0] != '1') {
        xTaskCreate(button_task, "btn", 3072, nullptr, 2, nullptr);
        portal_run();       // kehrt nicht zurück
    }

    node::config_t nc;
    node_t *node = node::create(&nc, bridge_attribute_cb, identify_cb);
    if (!node) { ESP_LOGE(TAG, "Matter-Knoten fehlt"); return; }
    aggregator::config_t ac;
    endpoint_t *agg = aggregator::create(node, &ac, ENDPOINT_FLAG_NONE, nullptr);
    if (!agg) { ESP_LOGE(TAG, "Aggregator fehlt"); return; }
    bridge_set_node(node, endpoint::get_id(agg));

    err = esp_matter::start(event_cb);
    if (err != ESP_OK) { ESP_LOGE(TAG, "Matter-Start: %d", err); return; }

    bridge_init();
    riff_start();
    scan_start();
    web_start();
    xTaskCreate(button_task, "btn", 3072, (void *)1, 2, nullptr);
}
