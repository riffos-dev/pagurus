// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// FRITZ!Box AHA-HTTP (/webservices/homeautoswitch.lua): Anmeldung, Abfrage, Schalten.
// Gleiche Logik wie cloud/app/fritz.py der Pagurus Cloud.
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <esp_log.h>
#include <esp_http_client.h>
#include <esp_heap_caps.h>
#include <esp_timer.h>
#include <mbedtls/pkcs5.h>
#include <mbedtls/md.h>
#include <mbedtls/md5.h>
#include "app.h"
#include "funcs.h"

static const char *TAG = "fritz";
fritz_state_t g_fritz;
static QueueHandle_t s_q;
static char s_sid[17] = "";
static const char *NOSID = "0000000000000000";
static const int HOLD_S = 20;
static const size_t MAXBODY = 96 * 1024;

uint32_t uptime_s() { return (uint32_t)(esp_timer_get_time() / 1000000); }

// ======================= HTTP =======================
static void base_url(char *out, size_t len)
{
    const char *h = g_cfg.host;
    if (!strncmp(h, "http://", 7)) h += 7;
    else if (!strncmp(h, "https://", 8)) h += 8;      // nur HTTP: die Box steht im LAN, TLS spart RAM
    snprintf(out, len, "http://%.60s", h);
    size_t l = strlen(out);
    while (l && out[l - 1] == '/') out[--l] = 0;
}

static void *big_alloc(size_t n)
{
    void *p = heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    return p ? p : malloc(n);
}

// GET oder POST; liefert Body (malloc, 0-terminiert) oder nullptr; *status = HTTP-Status
static char *http_req(const char *url, const char *post, int *status)
{
    *status = 0;
    esp_http_client_config_t c = {};
    c.url = url;
    c.timeout_ms = 10000;
    c.buffer_size = 1536;
    c.disable_auto_redirect = true;
    esp_http_client_handle_t h = esp_http_client_init(&c);
    if (!h) return nullptr;
    char *body = nullptr;
    int plen = post ? strlen(post) : 0;
    if (post) {
        esp_http_client_set_method(h, HTTP_METHOD_POST);
        esp_http_client_set_header(h, "Content-Type", "application/x-www-form-urlencoded");
    }
    if (esp_http_client_open(h, plen) == ESP_OK) {
        if (plen) esp_http_client_write(h, post, plen);
        esp_http_client_fetch_headers(h);
        *status = esp_http_client_get_status_code(h);
        size_t cap = 4096, n = 0;
        body = (char *)big_alloc(cap);
        while (body) {
            if (n + 1024 + 1 > cap) {
                if (cap >= MAXBODY) break;
                size_t nc = cap * 2 > MAXBODY ? MAXBODY : cap * 2;
                char *nb = (char *)big_alloc(nc);
                if (!nb) break;
                memcpy(nb, body, n);
                free(body);
                body = nb;
                cap = nc;
            }
            int r = esp_http_client_read(h, body + n, cap - n - 1);
            if (r <= 0) break;
            n += r;
        }
        if (body) body[n] = 0;
    } else {
        *status = -1;
    }
    esp_http_client_close(h);
    esp_http_client_cleanup(h);
    return body;
}

static void urlenc(const char *in, char *out, size_t len)
{
    static const char *hex = "0123456789ABCDEF";
    size_t o = 0;
    for (; *in && o + 4 < len; in++) {
        unsigned char ch = *in;
        if (isalnum(ch) || ch == '-' || ch == '_' || ch == '.' || ch == '~') out[o++] = ch;
        else { out[o++] = '%'; out[o++] = hex[ch >> 4]; out[o++] = hex[ch & 15]; }
    }
    out[o] = 0;
}

// ======================= XML (klein, für die AVM-Antworten reicht das) =======================
// Sucht <tag> bzw. <tag ...> in [b,e) und liefert den Inhalt bis </tag>.
static bool xml_child(const char *b, const char *e, const char *tag, const char **cb, const char **ce)
{
    size_t tl = strlen(tag);
    const char *p = b;
    while (p && p < e) {
        p = (const char *)memchr(p, '<', e - p);
        if (!p) return false;
        if (p + 1 + tl < e && !strncmp(p + 1, tag, tl) && (p[1 + tl] == '>' || p[1 + tl] == ' ' || p[1 + tl] == '/')) {
            const char *gt = (const char *)memchr(p, '>', e - p);
            if (!gt) return false;
            if (gt[-1] == '/') { *cb = *ce = gt; return true; }   // <tag/>
            char close[40];
            snprintf(close, sizeof(close), "</%s>", tag);
            const char *q = strstr(gt + 1, close);
            if (!q || q > e) return false;
            *cb = gt + 1;
            *ce = q;
            return true;
        }
        p++;
    }
    return false;
}

// Pfad "a/b/c"
static bool xml_path(const char *b, const char *e, const char *path, const char **cb, const char **ce)
{
    char part[32];
    while (*path) {
        const char *sl = strchr(path, '/');
        size_t l = sl ? (size_t)(sl - path) : strlen(path);
        if (l >= sizeof(part)) return false;
        memcpy(part, path, l);
        part[l] = 0;
        if (!xml_child(b, e, part, &b, &e)) return false;
        path += l + (sl ? 1 : 0);
    }
    *cb = b;
    *ce = e;
    return true;
}

static void xml_unescape(char *s)
{
    static const struct { const char *ent; char ch; } T[] = {
        {"&amp;", '&'}, {"&lt;", '<'}, {"&gt;", '>'}, {"&quot;", '"'}, {"&apos;", '\''}};
    char *o = s;
    for (char *p = s; *p;) {
        bool done = false;
        if (*p == '&')
            for (auto &t : T) {
                size_t l = strlen(t.ent);
                if (!strncmp(p, t.ent, l)) { *o++ = t.ch; p += l; done = true; break; }
            }
        if (!done) *o++ = *p++;
    }
    *o = 0;
}

static bool xml_text(const char *b, const char *e, const char *path, char *out, size_t len)
{
    const char *cb, *ce;
    out[0] = 0;
    if (!xml_path(b, e, path, &cb, &ce)) return false;
    size_t l = ce - cb;
    if (l >= len) l = len - 1;
    memcpy(out, cb, l);
    out[l] = 0;
    xml_unescape(out);
    return true;
}

static int xml_int(const char *b, const char *e, const char *path, int def)
{
    char t[24];
    if (!xml_text(b, e, path, t, sizeof(t)) || !t[0]) return def;
    char *end;
    long v = strtol(t, &end, 10);
    return end == t ? def : (int)v;
}

static bool attr(const char *tagstart, const char *name, char *out, size_t len)
{
    out[0] = 0;
    const char *gt = strchr(tagstart, '>');
    char pat[32];
    snprintf(pat, sizeof(pat), " %s=\"", name);
    const char *p = strstr(tagstart, pat);
    if (!p || (gt && p > gt)) return false;
    p += strlen(pat);
    const char *q = strchr(p, '"');
    if (!q) return false;
    size_t l = q - p;
    if (l >= len) l = len - 1;
    memcpy(out, p, l);
    out[l] = 0;
    xml_unescape(out);
    return true;
}

// ======================= Anmeldung =======================
static void hex(const uint8_t *in, size_t n, char *out)
{
    for (size_t i = 0; i < n; i++) sprintf(out + 2 * i, "%02x", in[i]);
}

static size_t unhex(const char *s, uint8_t *out, size_t max)
{
    size_t n = 0;
    while (s[0] && s[1] && n < max) {
        char b[3] = {s[0], s[1], 0};
        out[n++] = (uint8_t)strtoul(b, nullptr, 16);
        s += 2;
    }
    return n;
}

// Antwort auf die Challenge: PBKDF2 (FRITZ!OS ab 7.24) oder MD5 (älter)
static bool challenge_response(const char *ch, const char *pw, char *out, size_t len)
{
    if (!strncmp(ch, "2$", 2)) {
        char tmp[200];
        strlcpy(tmp, ch, sizeof(tmp));
        char *parts[5] = {};
        int n = 0;
        for (char *t = strtok(tmp, "$"); t && n < 5; t = strtok(nullptr, "$")) parts[n++] = t;
        if (n != 5) return false;
        uint8_t s1[64], s2[64], h1[32], h2[32];
        size_t l1 = unhex(parts[2], s1, sizeof(s1)), l2 = unhex(parts[4], s2, sizeof(s2));
        int i1 = atoi(parts[1]), i2 = atoi(parts[3]);
        if (mbedtls_pkcs5_pbkdf2_hmac_ext(MBEDTLS_MD_SHA256, (const uint8_t *)pw, strlen(pw), s1, l1, i1, 32, h1)) return false;
        if (mbedtls_pkcs5_pbkdf2_hmac_ext(MBEDTLS_MD_SHA256, h1, 32, s2, l2, i2, 32, h2)) return false;
        char hx[65];
        hex(h2, 32, hx);
        snprintf(out, len, "%s$%s", parts[4], hx);
        return true;
    }
    // MD5 über UTF-16LE von "<challenge>-<kennwort>", Zeichen > 255 werden zu '.'
    char s[200];
    snprintf(s, sizeof(s), "%s-%s", ch, pw);
    uint8_t u16[400];
    size_t n = 0;
    for (const unsigned char *p = (const unsigned char *)s; *p && n + 2 <= sizeof(u16);) {
        uint32_t cp;
        if (*p < 0x80) cp = *p++;
        else if ((*p & 0xE0) == 0xC0 && p[1]) { cp = ((p[0] & 0x1F) << 6) | (p[1] & 0x3F); p += 2; }
        else if ((*p & 0xF0) == 0xE0 && p[1] && p[2]) { cp = ((p[0] & 0x0F) << 12) | ((p[1] & 0x3F) << 6) | (p[2] & 0x3F); p += 3; }
        else { cp = '.'; p++; while ((*p & 0xC0) == 0x80) p++; }
        if (cp > 255) cp = '.';
        u16[n++] = cp & 0xFF;
        u16[n++] = 0;
    }
    uint8_t md[16];
    mbedtls_md5(u16, n, md);
    char hx[33];
    hex(md, 16, hx);
    snprintf(out, len, "%s-%s", ch, hx);
    return true;
}

// Meldet an; liefert true und SID oder false und Fehlertext
static bool login(char *sid, char *err, size_t elen)
{
    char base[96], url[160];
    base_url(base, sizeof(base));
    snprintf(url, sizeof(url), "%s/login_sid.lua?version=2", base);
    int st;
    char *b = http_req(url, nullptr, &st);
    if (!b || st != 200) {
        if (st < 0 || !b) snprintf(err, elen, "FRITZ!Box %s nicht erreichbar", g_cfg.host);
        else snprintf(err, elen, "FRITZ!Box antwortet mit HTTP %d", st);
        free(b);
        return false;
    }
    const char *e = b + strlen(b);
    int block = xml_int(b, e, "BlockTime", 0);
    char ch[160];
    xml_text(b, e, "Challenge", ch, sizeof(ch));
    free(b);
    if (block > 0) {
        snprintf(err, elen, "FRITZ!Box sperrt die Anmeldung noch %d s (zu viele Fehlversuche)", block);
        return false;
    }
    char resp[200], u[100], r[300], post[460];
    if (!challenge_response(ch, g_cfg.pass, resp, sizeof(resp))) {
        snprintf(err, elen, "Unbekannte Challenge der FRITZ!Box");
        return false;
    }
    urlenc(g_cfg.user, u, sizeof(u));
    urlenc(resp, r, sizeof(r));
    snprintf(post, sizeof(post), "username=%s&response=%s", u, r);
    b = http_req(url, post, &st);
    if (!b || st != 200) {
        snprintf(err, elen, "Anmeldung: HTTP %d", st);
        free(b);
        return false;
    }
    e = b + strlen(b);
    xml_text(b, e, "SID", sid, 17);
    bool has_rights = strstr(b, "<Rights>") && strstr(b, "<Name>");
    bool homeauto = strstr(b, "<Name>HomeAuto</Name>") != nullptr;
    free(b);
    if (!sid[0] || !strcmp(sid, NOSID)) {
        snprintf(err, elen, "Anmeldung abgelehnt – Benutzer/Kennwort prüfen");
        return false;
    }
    if (has_rights && !homeauto) {
        snprintf(err, elen, "Benutzer „%s“ hat in der FRITZ!Box kein Recht „Smart Home“", g_cfg.user);
        return false;
    }
    return true;
}

// Befehl an homeautoswitch.lua; meldet sich bei Bedarf (neu) an
static char *aha(const char *switchcmd, const char *ain, const char *extra, int *status, char *err, size_t elen)
{
    char base[96];
    base_url(base, sizeof(base));
    for (int attempt = 0; attempt < 2; attempt++) {
        if (!s_sid[0] && !login(s_sid, err, elen)) { *status = -2; return nullptr; }
        char url[256];
        snprintf(url, sizeof(url), "%s/webservices/homeautoswitch.lua?sid=%s&switchcmd=%s%s%s%s%s", base, s_sid, switchcmd,
                 ain ? "&ain=" : "", ain ? ain : "", extra ? "&" : "", extra ? extra : "");
        char *b = http_req(url, nullptr, status);
        if (*status == 403 || *status == 401) {        // Sitzung abgelaufen
            free(b);
            s_sid[0] = 0;
            continue;
        }
        if (*status != 200) {
            snprintf(err, elen, *status == 400 ? "Befehl abgelehnt (Gerät nicht erreichbar?)" : "HTTP %d", *status);
            if (*status < 0) snprintf(err, elen, "FRITZ!Box nicht erreichbar");
            free(b);
            return nullptr;
        }
        return b;
    }
    snprintf(err, elen, "Keine Berechtigung (Recht „Smart Home“?)");
    return nullptr;
}

void fritz_test_login(char *msg, size_t len)
{
    char sid[17] = "";
    if (!g_cfg.host[0]) { snprintf(msg, len, "Keine FRITZ!Box eingetragen"); return; }
    if (login(sid, msg, len)) snprintf(msg, len, "Anmeldung an der FRITZ!Box klappt");
}

// ======================= Abfrage =======================
#define B_LIGHT 2
#define B_ALERT 4
#define B_HKR 6
#define B_SWITCH 9
#define B_ONOFF 15
#define B_BLIND 18

static int hkr_to_c(int v)   // 0,5-°C-Schritte -> 0,01 °C; 253 aus -> 0; 254 an -> -1
{
    if (v == 253) return 0;
    if (v == 254) return -1;
    if (v < 16 || v > 56) return INT16_MIN;
    return v * 50;
}

static bool held(func_t *f) { return f->hold_until && uptime_s() < f->hold_until; }

struct change_t { func_t *f; bool add, report, label, reach; };

// Wert einer Funktion aus dem <device>-Block übernehmen; liefert true, wenn sich etwas geändert hat
static bool apply(func_t *f, const char *b, const char *e)
{
    bool ch = false;
    auto set = [&](int &dst, int v) { if (dst != v) { dst = v; ch = true; } };
    auto setb = [&](bool &dst, bool v) { if (dst != v) { dst = v; ch = true; } };
    int bat = xml_int(b, e, "battery", -1);
    set(f->battery, bat);
    switch (f->kind) {
    case K_PLUG: {
        int s = xml_int(b, e, "switch/state", -1);
        f->locked = xml_int(b, e, "switch/lock", 0) == 1 || xml_int(b, e, "switch/devicelock", 0) == 1;
        if (s >= 0) {
            if (held(f) && (s == 1) != f->on) {}
            else { if ((s == 1) == f->on) f->hold_until = 0; setb(f->on, s == 1); }
        }
        set(f->power_mw, xml_int(b, e, "powermeter/power", -1));
        f->energy_wh = xml_int(b, e, "powermeter/energy", -1);
        break;
    }
    case K_LIGHT: {
        int s = xml_int(b, e, "simpleonoff/state", -1);
        int lv = xml_int(b, e, "levelcontrol/levelpercentage", -1);
        if (held(f) && s >= 0 && (s == 1) != f->on) {}
        else {
            if (s >= 0) { if ((s == 1) == f->on) f->hold_until = 0; setb(f->on, s == 1); }
            if (lv >= 0) set(f->level, lv < 1 ? 1 : lv);
        }
        break;
    }
    case K_THERMO: {
        const char *hb, *he;
        if (!xml_child(b, e, "hkr", &hb, &he)) break;
        int soll = hkr_to_c(xml_int(hb, he, "tsoll", -999));
        int ist = hkr_to_c(xml_int(hb, he, "tist", -999));
        set(f->temp, ist > 0 ? ist : INT16_MIN);
        f->komfort = hkr_to_c(xml_int(hb, he, "komfort", -999));
        f->absenk = hkr_to_c(xml_int(hb, he, "absenk", -999));
        if (soll != INT16_MIN) {
            if (held(f) && soll != f->tsoll) {}
            else { if (soll == f->tsoll) f->hold_until = 0; set(f->tsoll, soll); }
        }
        int hb2 = xml_int(hb, he, "battery", -1);
        if (bat < 0 && hb2 >= 0) set(f->battery, hb2);
        break;
    }
    case K_TEMP: {
        int t = xml_int(b, e, "temperature/celsius", INT16_MIN);
        set(f->temp, t == INT16_MIN ? INT16_MIN : t * 10);
        break;
    }
    case K_HUM: {
        int h = xml_int(b, e, "humidity/rel_humidity", -1);
        set(f->hum, (h >= 0 && h <= 100) ? h * 100 : -1);
        break;
    }
    case K_CONTACT: {
        int a = xml_int(b, e, "alert/state", 255);
        if (a != 255) setb(f->contact, a == 1);
        break;
    }
    }
    return ch;
}

static void kinds_for(const char *b, const char *e, unsigned fb, char *out)
{
    const char *x, *y;
    int n = 0;
    if ((fb & (1u << B_HKR)) && xml_child(b, e, "hkr", &x, &y)) out[n++] = K_THERMO;
    else if ((fb & (1u << B_SWITCH)) && xml_child(b, e, "switch", &x, &y)) {
        out[n++] = K_PLUG;
        if (g_cfg.plug_temp && xml_child(b, e, "temperature", &x, &y)) out[n++] = K_TEMP;
    } else if (fb & (1u << B_BLIND)) {
    } else if ((fb & ((1u << B_LIGHT) | (1u << B_ONOFF))) && xml_child(b, e, "simpleonoff", &x, &y)) out[n++] = K_LIGHT;
    else {
        if (xml_child(b, e, "temperature", &x, &y)) out[n++] = K_TEMP;
        if (xml_child(b, e, "humidity", &x, &y)) out[n++] = K_HUM;
        if ((fb & (1u << B_ALERT)) && xml_child(b, e, "alert", &x, &y)) out[n++] = K_CONTACT;
    }
    out[n] = 0;
}

static void poll_once()
{
    if (!g_cfg.host[0] || !g_cfg.user[0]) {
        g_fritz.ok = false;
        strlcpy(g_fritz.err, "FRITZ!Box noch nicht eingerichtet", sizeof(g_fritz.err));
        return;
    }
    int st;
    char err[128] = "";
    char *xml = aha("getdevicelistinfos", nullptr, nullptr, &st, err, sizeof(err));
    if (!xml) {
        g_fritz.ok = false;
        strlcpy(g_fritz.err, err, sizeof(g_fritz.err));
        ESP_LOGW(TAG, "Abfrage: %s", err);
        // alle Funktionen nach 3 Fehlschlägen als nicht erreichbar melden
        static int fails;
        if (++fails == 3) {
            xSemaphoreTake(g_lock, portMAX_DELAY);
            for (func_t *f = g_funcs; f; f = f->next) f->present = false;
            xSemaphoreGive(g_lock);
            for (func_t *f = g_funcs; f; f = f->next) bridge_reachable(f);
        }
        if (fails > 1000) fails = 4;
        return;
    }
    const size_t MAXCH = 96;
    change_t *chg = (change_t *)calloc(MAXCH, sizeof(change_t));
    size_t nch = 0;
    int ndev = 0;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    for (func_t *f = g_funcs; f; f = f->next) f->seen = false;
    const char *end = xml + strlen(xml);
    for (const char *p = strstr(xml, "<device "); p; p = strstr(p + 1, "<device ")) {
        const char *db, *de;
        if (!xml_child(p, end, "device", &db, &de)) break;
        ndev++;
        char ain[40], fbs[16], prod[40];
        attr(p, "identifier", ain, sizeof(ain));
        attr(p, "functionbitmask", fbs, sizeof(fbs));
        attr(p, "productname", prod, sizeof(prod));
        // AIN ohne Leerzeichen
        char *o = ain;
        for (char *q = ain; *q; q++) if (*q != ' ') *o++ = *q;
        *o = 0;
        if (!ain[0] || strlen(ain) >= sizeof(((func_t *)0)->ain)) continue;
        char name[48];
        xml_text(db, de, "name", name, sizeof(name));
        bool present = xml_int(db, de, "present", 0) == 1;
        char kinds[6];
        kinds_for(db, de, (unsigned)strtoul(fbs, nullptr, 10), kinds);
        for (char *k = kinds; *k; k++) {
            func_t *f = func_find(ain, *k);
            change_t c = {};
            if (!f) {
                f = func_new(ain, *k);
                if (!f) continue;
                f->ignored = ign_get(ain, *k);
                if (!f->ignored) c.add = true;
            }
            f->seen = true;
            if (strcmp(f->fname, name)) {
                strlcpy(f->fname, name, sizeof(f->fname));
                if (!f->name[0]) c.label = true;
                if (f->ep) rec_save(f);
            }
            if (prod[0] && strcmp(f->model, prod)) {
                strlcpy(f->model, prod, sizeof(f->model));
                if (f->ep) rec_save(f);
            }
            if (f->present != present) { f->present = present; c.reach = true; }
            if (apply(f, db, de)) c.report = true;
            if (f->ignored) continue;
            if (!f->ep && !c.add) c.add = true;           // z. B. nach Fehler beim Anlegen
            c.f = f;
            if ((c.add || c.report || c.label || c.reach) && nch < MAXCH) chg[nch++] = c;
        }
    }
    // Funktionen, die die Box nicht mehr meldet: nicht erreichbar
    for (func_t *f = g_funcs; f; f = f->next)
        if (!f->seen && f->present) {
            f->present = false;
            if (f->ep && nch < MAXCH) chg[nch++] = {f, false, false, false, true};
        }
    xSemaphoreGive(g_lock);
    free(xml);

    for (size_t i = 0; i < nch; i++) {
        change_t &c = chg[i];
        if (c.add) {
            if (bridge_add(c.f) == ESP_OK) { rec_save(c.f); bridge_report(c.f); bridge_reachable(c.f); }
            continue;
        }
        if (!c.f->ep) continue;
        if (c.label) bridge_label(c.f);
        if (c.reach) bridge_reachable(c.f);
        if (c.report) bridge_report(c.f);
    }
    free(chg);
    g_fritz.ok = true;
    g_fritz.err[0] = 0;
    g_fritz.last = uptime_s();
    g_fritz.devices = ndev;
}

// ======================= Befehle =======================
static void run_cmd(const cmd_t &c)
{
    if (c.type == C_POLL || c.type == C_CFG_CHANGED) {
        if (c.type == C_CFG_CHANGED) s_sid[0] = 0;
        return;
    }
    xSemaphoreTake(g_lock, portMAX_DELAY);
    func_t *f = func_find(c.ain, c.kind);
    xSemaphoreGive(g_lock);
    if (!f) return;
    switch (c.type) {
    case C_RENAME:
        xSemaphoreTake(g_lock, portMAX_DELAY);
        strlcpy(f->name, c.text, sizeof(f->name));
        xSemaphoreGive(g_lock);
        rec_save(f);
        bridge_label(f);
        return;
    case C_REMOVE:
        bridge_remove(f);
        xSemaphoreTake(g_lock, portMAX_DELAY);
        f->ignored = true;
        xSemaphoreGive(g_lock);
        ign_set(f->ain, f->kind, true);
        return;
    case C_READD:
        ign_set(f->ain, f->kind, false);
        xSemaphoreTake(g_lock, portMAX_DELAY);
        f->ignored = false;
        xSemaphoreGive(g_lock);
        if (!f->ep && bridge_add(f) == ESP_OK) { rec_save(f); bridge_report(f); bridge_reachable(f); }
        return;
    default:
        break;
    }
    // Schaltbefehle an die Box
    char extra[40] = "";
    const char *cmd = nullptr;
    bool on = c.value != 0;
    bool was_on = f->on;
    int newsoll = f->tsoll, newlevel = f->level;
    if (f->kind == K_PLUG && c.type == C_SWITCH) {
        if (f->locked) { ESP_LOGW(TAG, "%s: in der Box gegen Schalten gesperrt", func_label(f)); bridge_report(f); return; }
        cmd = on ? "setswitchon" : "setswitchoff";
    } else if (f->kind == K_LIGHT && c.type == C_SWITCH) {
        cmd = "setsimpleonoff";
        snprintf(extra, sizeof(extra), "onoff=%d", on ? 1 : 0);
    } else if (f->kind == K_LIGHT && c.type == C_LEVEL) {
        newlevel = c.value < 1 ? 1 : c.value > 100 ? 100 : c.value;
        cmd = "setlevelpercentage";
        snprintf(extra, sizeof(extra), "level=%d", newlevel);
    } else if (f->kind == K_THERMO && c.type == C_SWITCH) {
        cmd = "sethkrtsoll";
        if (!on) { snprintf(extra, sizeof(extra), "param=253"); newsoll = 0; }
        else if (f->komfort > 0) { snprintf(extra, sizeof(extra), "param=%d", f->komfort / 50); newsoll = f->komfort; }
        else { snprintf(extra, sizeof(extra), "param=254"); newsoll = -1; }
    } else if (f->kind == K_THERMO && c.type == C_TSOLL) {
        int v = (c.value + 25) / 50;                  // 0,01 °C -> 0,5-°C-Schritte
        if (v < 16) v = 16;
        if (v > 56) v = 56;
        cmd = "sethkrtsoll";
        snprintf(extra, sizeof(extra), "param=%d", v);
        newsoll = v * 50;
    } else {
        return;
    }
    int st;
    char err[128];
    char *r = aha(cmd, f->ain, extra[0] ? extra : nullptr, &st, err, sizeof(err));
    if (!r) {
        ESP_LOGW(TAG, "%s %s: %s", func_label(f), cmd, err);
        bridge_report(f);       // alten Stand zurückmelden
        return;
    }
    free(r);
    xSemaphoreTake(g_lock, portMAX_DELAY);
    if (c.type == C_SWITCH && f->kind != K_THERMO) f->on = on;
    if (c.type == C_LEVEL) { f->level = newlevel; f->on = true; }
    if (f->kind == K_THERMO) f->tsoll = newsoll;
    f->hold_until = uptime_s() + HOLD_S;
    xSemaphoreGive(g_lock);
    if (c.type == C_LEVEL && !was_on) {
        char e2[64];
        char *r2 = aha("setsimpleonoff", f->ain, "onoff=1", &st, e2, sizeof(e2));
        free(r2);
    }
    bridge_report(f);
    ESP_LOGI(TAG, "%s: %s %s", func_label(f), cmd, extra);
}

bool fritz_post(const cmd_t &c)
{
    return s_q && xQueueSend(s_q, &c, pdMS_TO_TICKS(100)) == pdTRUE;
}

static void task(void *)
{
    vTaskDelay(pdMS_TO_TICKS(3000));
    uint32_t next = 0;
    for (;;) {
        uint32_t now = uptime_s();
        if (now >= next) {
            poll_once();
            next = uptime_s() + g_cfg.poll;
        }
        cmd_t c;
        uint32_t wait = next > uptime_s() ? next - uptime_s() : 0;
        if (xQueueReceive(s_q, &c, pdMS_TO_TICKS(wait * 1000 + 50)) == pdTRUE) {
            run_cmd(c);
            // weitere Befehle gleich abarbeiten, dann kurz warten und neu abfragen
            while (xQueueReceive(s_q, &c, pdMS_TO_TICKS(300)) == pdTRUE) run_cmd(c);
            if (c.type == C_CFG_CHANGED || c.type == C_POLL) next = 0;
            else { uint32_t soon = uptime_s() + 2; if (soon < next) next = soon; }
        }
    }
}

void fritz_start()
{
    s_q = xQueueCreate(16, sizeof(cmd_t));
    xTaskCreate(task, "fritz", 8192, nullptr, 4, nullptr);
}
