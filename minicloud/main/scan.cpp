// SPDX-License-Identifier: GPL-3.0-or-later
// Geräte im WLAN finden: regelmäßig per mDNS (_shelly._tcp), auf Knopfdruck zusätzlich jede Adresse im Netz
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <lwip/sockets.h>
#include <mdns.h>
#include "app.h"

static const char *TAG = "scan";
static TaskHandle_t s_task;
static volatile bool s_busy, s_full;
#if CONFIG_IDF_TARGET_ESP32
#define MDNS_MAX 24
#else
#define MDNS_MAX 120
#endif

bool scan_busy() { return s_busy || s_full; }
void scan_request() { s_full = true; if (s_task) xTaskNotifyGive(s_task); }

// Nur nachfragen, wenn die Adresse noch zu keinem erreichbaren Gerät gehört
static bool known(const char *ip)
{
    bool k = false;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    for (rdev_t *d = g_devs; d; d = d->next) if (!strcmp(d->ip, ip) && (d->ok || !d->adopted)) { k = true; break; }
    xSemaphoreGive(g_lock);
    return k;
}

static void probe(const char *ip)
{
    char id[40];
    if (!riff_probe(ip, id, sizeof(id), 2000) || !g_cfg.autoadd) return;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    rdev_t *d = dev_find(id);
    bool add = d && d->riffos && !d->adopted;
    xSemaphoreGive(g_lock);
    if (!add) return;
    cmd_t c = {};
    c.type = C_ADOPT;
    strlcpy(c.id, id, sizeof(c.id));
    riff_post(c);
}

static void by_mdns()
{
    mdns_result_t *res = nullptr;
    if (mdns_query_ptr("_shelly", "_tcp", 4000, MDNS_MAX, &res) != ESP_OK) return;
    int n = 0;
    for (mdns_result_t *r = res; r; r = r->next)
        for (mdns_ip_addr_t *a = r->addr; a; a = a->next) {
            if (a->addr.type != ESP_IPADDR_TYPE_V4) continue;
            n++;
            char ip[16];
            snprintf(ip, sizeof(ip), IPSTR, IP2STR(&a->addr.u_addr.ip4));
            if (!known(ip)) probe(ip);
            break;
        }
    mdns_query_results_free(res);
    ESP_LOGI(TAG, "mDNS: %d Antworten", n);
}

// Offene Adressen (Port 80) im eigenen /24 finden, je vier gleichzeitig
static void by_address(uint32_t self)
{
    uint32_t net = ntohl(self) & 0xFFFFFF00;
    for (int base = 1; base < 255; base += 4) {
        int fd[4];
        fd_set w;
        FD_ZERO(&w);
        int mx = -1;
        for (int i = 0; i < 4; i++) {
            fd[i] = -1;
            uint32_t a = net + base + i;
            if (base + i > 254 || htonl(a) == self) continue;
            int s = socket(AF_INET, SOCK_STREAM, 0);
            if (s < 0) continue;
            fcntl(s, F_SETFL, O_NONBLOCK);
            sockaddr_in sa = {};
            sa.sin_family = AF_INET;
            sa.sin_port = htons(80);
            sa.sin_addr.s_addr = htonl(a);
            if (connect(s, (sockaddr *)&sa, sizeof(sa)) < 0 && errno != EINPROGRESS) { close(s); continue; }
            fd[i] = s;
            FD_SET(s, &w);
            if (s > mx) mx = s;
        }
        bool open[4] = {};
        TickType_t end = xTaskGetTickCount() + pdMS_TO_TICKS(450);
        while (mx >= 0) {
            int32_t left = (int32_t)(end - xTaskGetTickCount());
            if (left <= 0) break;
            fd_set t = w;
            uint32_t ms = pdTICKS_TO_MS(left);
            timeval tv = {(time_t)(ms / 1000), (suseconds_t)((ms % 1000) * 1000)};
            if (select(mx + 1, nullptr, &t, nullptr, &tv) <= 0) break;
            bool more = false;
            for (int i = 0; i < 4; i++) {
                if (fd[i] < 0 || !FD_ISSET(fd[i], &w)) continue;
                if (!FD_ISSET(fd[i], &t)) { more = true; continue; }
                int e = 0;
                socklen_t l = sizeof(e);
                getsockopt(fd[i], SOL_SOCKET, SO_ERROR, &e, &l);
                open[i] = e == 0;
                FD_CLR(fd[i], &w);
            }
            if (!more) break;
        }
        for (int i = 0; i < 4; i++) if (fd[i] >= 0) close(fd[i]);
        for (int i = 0; i < 4; i++) {
            if (!open[i]) continue;
            char ip[16];
            uint32_t a = net + base + i;
            snprintf(ip, sizeof(ip), "%u.%u.%u.%u", (unsigned)(a >> 24), (unsigned)(a >> 16 & 255), (unsigned)(a >> 8 & 255), (unsigned)(a & 255));
            if (!known(ip)) probe(ip);
        }
    }
}

// http://riffos-mini.local – Matter belegt den eigentlichen mDNS-Namen, deshalb als zweiter Name
static void announce(uint32_t ip)
{
    static uint32_t last;
    if (ip == last) return;
    mdns_ip_addr_t a = {};
    a.addr.type = ESP_IPADDR_TYPE_V4;
    a.addr.u_addr.ip4.addr = ip;
    esp_err_t e;
    if (!last) {
        e = mdns_delegate_hostname_add(HOST_NAME, &a);
        if (e == ESP_OK) mdns_service_add_for_host(APP_NAME, "_http", "_tcp", HOST_NAME, 80, nullptr, 0);
    } else {
        e = mdns_delegate_hostname_set_address(HOST_NAME, &a);
    }
    if (e == ESP_OK) last = ip;
    else ESP_LOGW(TAG, "%s.local: %s", HOST_NAME, esp_err_to_name(e));
}

static void task(void *)
{
    uint32_t next = 0;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(5000));
        esp_netif_t *n = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
        esp_netif_ip_info_t ii = {};
        if (!n || esp_netif_get_ip_info(n, &ii) != ESP_OK || !ii.ip.addr) { s_full = false; continue; }
        announce(ii.ip.addr);
        bool lost = false;
        xSemaphoreTake(g_lock, portMAX_DELAY);
        for (rdev_t *d = g_devs; d; d = d->next) if (d->adopted && !d->ok && d->fails >= 3) lost = true;
        xSemaphoreGive(g_lock);
        uint32_t now = uptime_s();
        if (lost && next > now + 60) next = now + 60;       // vermisstes Gerät: hat vielleicht eine neue Adresse
        if (!s_full && now < next) continue;
        s_busy = true;
        by_mdns();
        if (s_full) by_address(ii.ip.addr);
        s_full = false;
        s_busy = false;
        next = uptime_s() + 600;
    }
}

void scan_start() { xTaskCreate(task, "scan", 5120, nullptr, 3, &s_task); }
