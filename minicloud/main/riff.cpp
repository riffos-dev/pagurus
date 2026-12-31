// SPDX-License-Identifier: GPL-3.0-or-later
// Verbindung zu den RiffOS-/Shelly-Geräten (Gen2-RPC per HTTP): Abfrage und Befehle in getrennten Tasks,
// damit ein Gerät, das nicht antwortet, das Schalten der anderen nicht aufhält.
#include <string.h>
#include <stdlib.h>
#include <ctype.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <esp_log.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <lwip/inet.h>
#include <cJSON.h>
#include "app.h"

static const char *TAG = "riff";
#define MAXBODY 12288
#define HOLD_MS 1500
static QueueHandle_t s_q;
static TaskHandle_t s_poll;
static char s_msg[96];

const char *riff_msg() { return s_msg; }
#define MSG(...) do { snprintf(s_msg, sizeof(s_msg), __VA_ARGS__); ESP_LOGI(TAG, "%s", s_msg); } while (0)

// ======================= HTTP =======================
struct body_t { char *b; size_t n, cap; };

static void *big_realloc(void *p, size_t n)
{
#if CONFIG_SPIRAM
    void *q = heap_caps_realloc(p, n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (q) return q;
#endif
    return realloc(p, n);
}

static esp_err_t http_ev(esp_http_client_event_t *e)
{
    if (e->event_id != HTTP_EVENT_ON_DATA) return ESP_OK;
    body_t *b = (body_t *)e->user_data;
    if (esp_http_client_get_status_code(e->client) == 401) return ESP_OK;   // erst die Antwort nach der Anmeldung zählt
    if (b->n + e->data_len + 1 > MAXBODY) return ESP_OK;
    if (b->n + e->data_len + 1 > b->cap) {
        size_t nc = b->n + e->data_len + 1 + 1024;
        char *nb = (char *)big_realloc(b->b, nc);
        if (!nb) return ESP_OK;
        b->b = nb;
        b->cap = nc;
    }
    memcpy(b->b + b->n, e->data, e->data_len);
    b->n += e->data_len;
    b->b[b->n] = 0;
    return ESP_OK;
}

// GET http://ip/path; liefert JSON oder nullptr. status: HTTP-Status, -1 = keine Verbindung
static cJSON *get_json(const char *ip, const char *path, bool auth, int timeout_ms, int *status)
{
    char url[160];
    snprintf(url, sizeof(url), "http://%s%s", ip, path);
    body_t b = {};
    esp_http_client_config_t c = {};
    c.url = url;
    c.timeout_ms = timeout_ms;
    c.buffer_size = 1024;
    c.disable_auto_redirect = true;
    c.event_handler = http_ev;
    c.user_data = &b;
    if (auth && g_cfg.devpass[0]) {
        c.username = "admin";
        c.password = g_cfg.devpass;
        c.auth_type = HTTP_AUTH_TYPE_DIGEST;
        c.max_authorization_retries = 1;
    } else {
        c.max_authorization_retries = -1;
    }
    *status = -1;
    esp_http_client_handle_t h = esp_http_client_init(&c);
    if (!h) return nullptr;
    esp_err_t e = esp_http_client_perform(h);
    int st = esp_http_client_get_status_code(h);
    if (e == ESP_OK || st == 401) *status = st;
    esp_http_client_cleanup(h);
    cJSON *j = b.b && e == ESP_OK ? cJSON_Parse(b.b) : nullptr;
    free(b.b);
    return j;
}

static const char *js(cJSON *j, const char *k)
{
    cJSON *v = cJSON_GetObjectItem(j, k);
    return cJSON_IsString(v) ? v->valuestring : "";
}

// ======================= Gerät erkennen =======================
bool riff_probe(const char *ip, char *id, size_t len, int timeout_ms)
{
    if (id && len) id[0] = 0;
    int st;
    cJSON *j = get_json(ip, "/shelly", false, timeout_ms, &st);
    cJSON *gen = cJSON_GetObjectItem(j, "gen");
    const char *did = js(j, "id");
    if (st != 200 || !cJSON_IsNumber(gen) || gen->valueint < 2 || !did[0] || strlen(did) >= sizeof(rdev_t::id)) {
        cJSON_Delete(j);
        return false;
    }
    bool save = false, wake = false;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    rdev_t *d = dev_get(did);
    if (d) {
        if (strcmp(d->ip, ip)) {
            save = d->adopted;
            strlcpy(d->ip, ip, sizeof(d->ip));
            d->next_poll = 0;
            wake = true;
        }
        if (js(j, "name")[0] || !d->name[0]) strlcpy(d->name, js(j, "name"), sizeof(d->name));
        if (strcmp(d->ver, js(j, "ver"))) { strlcpy(d->ver, js(j, "ver"), sizeof(d->ver)); save |= d->adopted; }
        strlcpy(d->app, js(j, "app"), sizeof(d->app));
        d->auth = cJSON_IsTrue(cJSON_GetObjectItem(j, "auth_en"));
        d->riffos = !strncmp(js(j, "fw_id"), "pagurus", 7) || !strncmp(js(j, "fw_id"), "hermit", 6);
        if (id) strlcpy(id, d->id, len);
    }
    xSemaphoreGive(g_lock);
    cJSON_Delete(j);
    if (save) dev_save(d);
    if (wake) riff_wake();
    return d != nullptr;
}

// Antwortet unter der Adresse noch dasselbe Gerät? (nach einem Adresswechsel im Router kann es ein anderes sein)
static bool same_device(const char *id, cJSON *st)
{
    const char *mac = js(cJSON_GetObjectItem(st, "sys"), "mac");
    size_t n = strlen(id);
    if (strlen(mac) != 12 || n < 13 || id[n - 13] != '-') return true;
    for (int i = 0; i < 12; i++) if (!isxdigit((unsigned char)id[n - 12 + i])) return true;
    return !strcasecmp(mac, id + n - 12);
}

static const char *const COMPS[] = {"switch", "light", "cct", "rgbw"};

// Werte einer Komponente übernehmen; Aufrufer hält g_lock
static bool apply(func_t *f, cJSON *o)
{
    bool ch = false;
    if (f->want_on < 0 && f->want_level < 0 && uptime_ms() >= f->hold_ms) {
        cJSON *v = cJSON_GetObjectItem(o, "output");
        if (cJSON_IsBool(v) && f->on != (bool)cJSON_IsTrue(v)) { f->on = cJSON_IsTrue(v); ch = true; }
        v = cJSON_GetObjectItem(o, "brightness");
        if (cJSON_IsNumber(v)) {
            int l = v->valueint < 1 ? 1 : v->valueint > 100 ? 100 : v->valueint;
            if (f->level != l) { f->level = l; ch = true; }
        }
    }
    cJSON *p = cJSON_GetObjectItem(o, "apower");
    f->power_mw = cJSON_IsNumber(p) ? (int)(p->valuedouble * 1000) : -1;
    cJSON *t = cJSON_GetObjectItem(cJSON_GetObjectItem(o, "aenergy"), "total");
    f->energy_wh = cJSON_IsNumber(t) ? (int)t->valuedouble : -1;
    return ch;
}

static void set_offline(rdev_t *d, const char *err)
{
    bool was;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    was = d->ok;
    if (d->fails < 200) d->fails++;
    strlcpy(d->err, err, sizeof(d->err));
    bool down = d->fails >= 2;          // ein einzelner Aussetzer zählt nicht
    if (down) d->ok = false;
    d->next_poll = uptime_ms() + (d->fails < 3 ? 2000 : d->fails < 10 ? 15000 : 60000);
    xSemaphoreGive(g_lock);
    if (was && down) {
        ESP_LOGW(TAG, "%s: %s", d->id, err);
        for (func_t *f = g_funcs; f; f = f->next) if (f->d == d) bridge_reachable(f);
    }
}

static void poll_dev(rdev_t *d)
{
    char ip[16];
    xSemaphoreTake(g_lock, portMAX_DELAY);
    strlcpy(ip, d->ip, sizeof(ip));
    bool auth = d->auth;
    xSemaphoreGive(g_lock);
    int st;
    cJSON *j = get_json(ip, "/rpc/Shelly.GetStatus", auth, 3000, &st);
    if (!j || st != 200) {
        cJSON_Delete(j);
        if (st == 401) {
            d->auth = true;
            set_offline(d, g_cfg.devpass[0] ? "Geräte-Kennwort stimmt nicht" : "Geräte-Kennwort fehlt");
        } else {
            set_offline(d, st < 0 ? "antwortet nicht" : "Antwort unlesbar");
        }
        return;
    }
    if (!same_device(d->id, j)) {
        cJSON_Delete(j);
        set_offline(d, "Adresse gehört jetzt einem anderen Gerät");
        return;
    }
    func_t *chg[8];
    int n = 0;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    bool back = !d->ok;
    d->ok = true;
    d->fails = 0;
    d->err[0] = 0;
    cJSON *r = cJSON_GetObjectItem(cJSON_GetObjectItem(j, "wifi"), "rssi");
    d->rssi = cJSON_IsNumber(r) ? r->valueint : 0;
    for (func_t *f = g_funcs; f; f = f->next) {
        if (f->d != d) continue;
        char k[12];
        func_key(f, k, sizeof(k));
        cJSON *o = cJSON_GetObjectItem(j, k);
        if (o && (apply(f, o) || back) && n < 8) chg[n++] = f;
    }
    d->next_poll = uptime_ms() + g_cfg.poll * 1000;
    xSemaphoreGive(g_lock);
    cJSON_Delete(j);
    for (int i = 0; i < n; i++) {
        bridge_report(chg[i]);
        if (back) bridge_reachable(chg[i]);
    }
}

static void poll_task(void *)
{
    for (;;) {
        rdev_t *best = nullptr;
        int64_t now = uptime_ms(), wait = 1000;
        xSemaphoreTake(g_lock, portMAX_DELAY);
        for (rdev_t *d = g_devs; d; d = d->next) {       // das am längsten fällige Gerät zuerst
            if (!d->adopted) continue;
            int64_t w = (int64_t)d->next_poll - now;
            if (w < wait) { wait = w; best = d; }
        }
        xSemaphoreGive(g_lock);
        if (best && wait <= 0) poll_dev(best);
        else ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(wait) + 1);
    }
}

void riff_wake() { if (s_poll) xTaskNotifyGive(s_poll); }

// ======================= Befehle =======================
bool riff_post(const cmd_t &c) { return s_q && xQueueSend(s_q, &c, 0) == pdTRUE; }

bool riff_want(func_t *f, int on, int level)
{
    bool pending = f->want_on >= 0 || f->want_level >= 0;
    if (on >= 0) f->want_on = on;
    if (level >= 0) f->want_level = level < 1 ? 1 : level > 100 ? 100 : level;
    if (pending) return true;           // Befehl steht schon in der Schlange, er nimmt den neuesten Wunsch
    cmd_t c = {};
    c.type = C_SET;
    strlcpy(c.id, f->d->id, sizeof(c.id));
    func_key(f, c.key, sizeof(c.key));
    if (riff_post(c)) return true;
    f->want_on = f->want_level = -1;
    return false;
}

static void do_set(func_t *f)
{
    xSemaphoreTake(g_lock, portMAX_DELAY);
    int on = f->want_on, lv = f->want_level;
    f->want_on = f->want_level = -1;
    bool ok = f->d->ok, auth = f->d->auth;
    char ip[16];
    strlcpy(ip, f->d->ip, sizeof(ip));
    f->hold_ms = uptime_ms() + 8000;    // laufende Abfrage bringt evtl. noch den alten Zustand
    xSemaphoreGive(g_lock);
    if (on < 0 && lv < 0) return;
    int st = 0;
    if (ok) {
        const char *m = f->comp[0] == 's' ? "Switch" : f->comp[0] == 'l' ? "Light" : f->comp[0] == 'c' ? "CCT" : "RGBW";
        char p[96];
        int o = snprintf(p, sizeof(p), "/rpc/%s.Set?id=%u", m, f->ch);
        if (on >= 0) o += snprintf(p + o, sizeof(p) - o, "&on=%s", on ? "true" : "false");
        if (lv >= 0) snprintf(p + o, sizeof(p) - o, "&brightness=%d", lv);
        // "set" ist wiederholbar, ein zweiter Versuch schadet also nicht
        for (int i = 0; i < 2; i++) {
            cJSON_Delete(get_json(ip, p, auth, 3000, &st));
            if (st > 0) break;
        }
    }
    xSemaphoreTake(g_lock, portMAX_DELAY);
    if (st == 200) {
        if (on >= 0) f->on = on;
        if (lv >= 0) f->level = lv;
        f->hold_ms = uptime_ms() + HOLD_MS;
        f->d->next_poll = f->hold_ms + 100;
    } else {
        f->hold_ms = uptime_ms();
        f->d->next_poll = 0;
    }
    xSemaphoreGive(g_lock);
    if (st == 200) ESP_LOGI(TAG, "%s %s:%u on=%d level=%d", f->d->id, f->comp, f->ch, on, lv);
    else MSG("%s lässt sich nicht schalten: %s", func_label(f), !ok ? "nicht erreichbar" : st == 401 ? "Geräte-Kennwort" : "keine Antwort");
    bridge_report(f);                   // bei einem Fehler geht damit der alte Stand an Matter zurück
    riff_wake();
}

static bool to_matter(func_t *f)
{
    if (f->ep || f->nomatter) return true;
    f->nospace = bridge_add(f) != ESP_OK;
    if (f->nospace) return false;
    ep_save(f);
    bridge_report(f);
    bridge_reachable(f);
    return true;
}

static void adopt(rdev_t *d)
{
    if (d->adopted) return;
    char ip[16];
    strlcpy(ip, d->ip, sizeof(ip));
    int st;
    cJSON *j = get_json(ip, "/rpc/Shelly.GetStatus", d->auth, 5000, &st);
    if (!j || st != 200 || !same_device(d->id, j)) {
        cJSON_Delete(j);
        MSG("%s: %s", d->name[0] ? d->name : d->id, st == 401 ? "Geräte-Kennwort fehlt oder stimmt nicht" : "antwortet nicht");
        return;
    }
    func_t *fs[4];
    int n = 0, total = 0;
    for (const char *comp : COMPS)
        for (int ch = 0; ch < 4; ch++) {
            char k[12];
            snprintf(k, sizeof(k), "%s:%d", comp, ch);
            cJSON *o = cJSON_GetObjectItem(j, k);
            if (o && !cJSON_IsTrue(cJSON_GetObjectItem(o, "meter_only"))) total++;
        }
    for (const char *comp : COMPS)
        for (int ch = 0; ch < 4 && n < 4; ch++) {
            char k[12], p[48], nm[48] = "";
            snprintf(k, sizeof(k), "%s:%d", comp, ch);
            cJSON *o = cJSON_GetObjectItem(j, k);
            if (!o || cJSON_IsTrue(cJSON_GetObjectItem(o, "meter_only"))) continue;
            const char *m = comp[0] == 's' ? "Switch" : comp[0] == 'l' ? "Light" : comp[0] == 'c' ? "CCT" : "RGBW";
            snprintf(p, sizeof(p), "/rpc/%s.GetConfig?id=%d", m, ch);
            int s2;
            cJSON *c = get_json(ip, p, d->auth, 3000, &s2);
            if (s2 == 200) strlcpy(nm, js(c, "name"), sizeof(nm));
            cJSON_Delete(c);
            if (!nm[0]) {
                const char *dn = d->name[0] ? d->name : d->id;
                if (total > 1) snprintf(nm, sizeof(nm), "%.43s %d", dn, ch + 1);
                else strlcpy(nm, dn, sizeof(nm));
            }
            xSemaphoreTake(g_lock, portMAX_DELAY);
            func_t *f = func_get(d, comp, ch);
            if (f) {
                strlcpy(f->fname, nm, sizeof(f->fname));
                f->nomatter = false;
                apply(f, o);
                fs[n++] = f;
            }
            xSemaphoreGive(g_lock);
        }
    cJSON_Delete(j);
    if (!n) { MSG("%s hat nichts zum Schalten", d->name[0] ? d->name : d->id); return; }
    xSemaphoreTake(g_lock, portMAX_DELAY);
    d->adopted = true;
    d->ok = true;
    d->fails = 0;
    d->err[0] = 0;
    d->next_poll = 0;
    xSemaphoreGive(g_lock);
    dev_save(d);
    bool room = true;
    for (int i = 0; i < n; i++) room &= to_matter(fs[i]);
    MSG("%s aufgenommen%s", d->name[0] ? d->name : d->id, room ? "" : ", in Matter ist kein Platz mehr");
    riff_wake();
}

static void leave_matter(func_t *f)
{
    if (f->ep) bridge_remove(f);
    f->nospace = false;
}

static void run_cmd(const cmd_t &c)
{
    if (c.type == C_ADD_IP) {
        char id[40];
        if (!riff_probe(c.text, id, sizeof(id), 4000)) { MSG("Unter %s antwortet kein RiffOS- oder Shelly-Gerät (Gen2)", c.text); return; }
        xSemaphoreTake(g_lock, portMAX_DELAY);
        rdev_t *d = dev_find(id);
        xSemaphoreGive(g_lock);
        if (d && d->adopted) MSG("%s ist schon aufgenommen", d->name[0] ? d->name : d->id);
        else if (d) adopt(d);
        return;
    }
    if (c.type == C_ADOPT_ALL) {
        for (rdev_t *d = g_devs; d; d = d->next) if (d->riffos && !d->adopted && d->ip[0]) adopt(d);
        return;
    }
    xSemaphoreTake(g_lock, portMAX_DELAY);
    rdev_t *d = dev_find(c.id);
    func_t *f = d && c.key[0] ? func_find(d, c.key) : nullptr;
    xSemaphoreGive(g_lock);
    if (!d) return;
    switch (c.type) {
    case C_ADOPT:
        adopt(d);
        return;
    case C_FORGET:
        xSemaphoreTake(g_lock, portMAX_DELAY);
        d->adopted = false;
        xSemaphoreGive(g_lock);
        for (func_t *x = g_funcs; x; x = x->next) if (x->d == d) { leave_matter(x); x->name[0] = 0; }
        dev_erase(d);
        MSG("%s entfernt", d->name[0] ? d->name : d->id);
        return;
    default:
        break;
    }
    if (!f || !d->adopted) return;
    switch (c.type) {
    case C_SET:
        do_set(f);
        break;
    case C_RENAME:
        xSemaphoreTake(g_lock, portMAX_DELAY);
        strlcpy(f->name, c.text, sizeof(f->name));
        xSemaphoreGive(g_lock);
        dev_save(d);
        bridge_label(f);
        break;
    case C_MATTER:
        f->nomatter = !c.value;
        if (f->nomatter) leave_matter(f);
        else if (!to_matter(f)) MSG("%s: in Matter ist kein Platz mehr", func_label(f));
        dev_save(d);
        break;
    default:
        break;
    }
}

static void cmd_task(void *)
{
    // Funktionen ohne Endpunkt nachholen (z. B. nach „Matter zurücksetzen“)
    for (func_t *f = g_funcs; f; f = f->next) if (f->d->adopted) to_matter(f);
    cmd_t c;
    for (;;) if (xQueueReceive(s_q, &c, portMAX_DELAY) == pdTRUE) run_cmd(c);
}

void riff_start()
{
    s_q = xQueueCreate(20, sizeof(cmd_t));
    xTaskCreate(cmd_task, "cmd", 6144, nullptr, 5, nullptr);
    xTaskCreate(poll_task, "poll", 5120, nullptr, 4, &s_poll);
}
