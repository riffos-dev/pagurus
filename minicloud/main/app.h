// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// RiffOS Minicloud: gemeinsame Typen und Funktionen
#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <esp_err.h>

#define APP_NAME "RiffOS Minicloud"
#define HOST_NAME "riffos-mini"     // http://riffos-mini.local

// ---------- Einstellungen (NVS-Partition "cfg") ----------
struct app_cfg_t {
    char devpass[65];   // Kennwort der RiffOS-/Shelly-Geräte (Benutzer admin), leer = keins
    char webpass[33];   // Kennwort für die Weboberfläche (leer = keins)
    uint16_t poll;      // Abfrage je Gerät alle … Sekunden
    bool autoadd;       // gefundene RiffOS-Geräte selbst aufnehmen
};
extern app_cfg_t g_cfg;
void cfg_load();
void cfg_save();
bool cfg_get_str(const char *key, char *out, size_t len);
void cfg_set_str(const char *key, const char *val);
void cfg_erase_all();

// ---------- Geräte und ihre Funktionen ----------
// Einträge werden nie freigegeben (nur abgewählt oder überschrieben, solange keine Funktion daran hängt),
// Zeiger bleiben deshalb über alle Tasks gültig.
struct rdev_t {
    char id[40];        // z. B. pagurus-sp1-e09806c67527
    char ip[16];
    char name[48];
    char app[24];
    char ver[16];
    bool riffos;        // sonst Original-Shelly Gen2+
    bool auth;          // Gerät verlangt ein Kennwort
    bool adopted;
    bool ok;            // antwortet und ist wirklich dieses Gerät
    uint8_t fails;
    char err[48];
    int rssi;
    uint64_t next_poll; // ms seit Start, 0 = sofort
    rdev_t *next;
};

struct func_t {
    rdev_t *d;
    char comp[8];       // switch | light | cct | rgbw
    uint8_t ch;
    char fname[48];     // Name aus dem Gerät
    char name[48];      // eigener Name (leer = Name aus dem Gerät)
    bool nomatter;      // vom Nutzer aus Matter genommen
    bool nospace;       // Matter-Grenze erreicht
    uint16_t ep;        // Matter-Endpunkt (0 = keiner)
    void *dev;          // esp_matter_bridge::device_t*
    // Zustand
    bool on;
    int level;          // 1–100 %
    int power_mw;       // -1 = misst nicht
    int energy_wh;      // -1 = misst nicht
    // Wunsch (neuester gewinnt, z. B. beim Ziehen am Helligkeitsregler)
    int8_t want_on;     // -1 = keiner
    int8_t want_level;  // -1 = keiner
    uint64_t hold_ms;   // bis dahin keine Abfragewerte übernehmen (alte Abfrage könnte noch laufen)
    func_t *next;
};

extern SemaphoreHandle_t g_lock;    // schützt Listen und Zustände
extern rdev_t *g_devs;
extern func_t *g_funcs;
static inline bool is_light(const func_t *f) { return f->comp[0] != 's'; }
const char *func_label(const func_t *f);
void func_key(const func_t *f, char *out, size_t len);      // "switch:0"
// Aufrufer hält g_lock:
rdev_t *dev_find(const char *id);
rdev_t *dev_get(const char *id);                             // finden oder anlegen (nullptr = Liste voll)
func_t *func_find(const rdev_t *d, const char *key);
func_t *func_get(rdev_t *d, const char *comp, int ch);
func_t *func_by_ep(uint16_t ep);
// Ablage
void devs_load();
void dev_save(rdev_t *d);
void dev_erase(rdev_t *d);
void ep_save(const func_t *f);
func_t *ep_load(uint16_t ep);                               // Funktion zum gespeicherten Endpunkt
void ep_erase(uint16_t ep);
void eps_erase_all();

// ---------- Verbindung zu den Geräten ----------
enum cmd_type_t { C_SET, C_ADOPT, C_ADOPT_ALL, C_FORGET, C_RENAME, C_MATTER, C_ADD_IP };
struct cmd_t {
    cmd_type_t type;
    char id[40];
    char key[12];
    int value;
    char text[48];
};
void riff_start();
bool riff_post(const cmd_t &c);
bool riff_want(func_t *f, int on, int level);               // schalten/dimmen, -1 = unverändert; Aufrufer hält g_lock
void riff_wake();                                           // Abfrage sofort weiterlaufen lassen
bool riff_probe(const char *ip, char *id, size_t len, int timeout_ms);  // GET /shelly, trägt das Gerät ein
const char *riff_msg();                                     // letzte Meldung für die Weboberfläche

// ---------- Suche ----------
void scan_start();
void scan_request();                                        // mDNS + Adressen im Netz durchgehen
bool scan_busy();

// ---------- Matter ----------
void bridge_init();
esp_err_t bridge_add(func_t *f);
void bridge_remove(func_t *f);
void bridge_report(func_t *f);
void bridge_label(func_t *f);
void bridge_reachable(func_t *f);
struct matter_info_t {
    char qr[64];
    char manual[24];
    int fabrics;
    bool window_open;
};
void matter_info(matter_info_t *mi);
esp_err_t matter_open_window();
void matter_factory_reset();

// ---------- Web ----------
void web_start();
void portal_run();                          // Einrichtungsmodus (kehrt nicht zurück)
bool wifi_sta_configured();
void wifi_info(char *ssid, size_t len, char *ip, size_t iplen, int *rssi);
uint32_t uptime_s();
uint64_t uptime_ms();
