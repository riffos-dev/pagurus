// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// RiffOS Matter-Bridge für FRITZ!Box: gemeinsame Typen und Funktionen
#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <esp_err.h>

#define APP_NAME "RiffOS Matter-Bridge"

// ---------- Einstellungen (NVS-Partition "cfg") ----------
struct app_cfg_t {
    char host[64];      // FRITZ!Box, z. B. 192.168.5.105 oder http://fritz.box
    char user[33];
    char pass[65];
    uint16_t poll;      // Sekunden
    char webpass[33];   // Kennwort für die Weboberfläche (leer = keins)
    bool plug_temp;     // Temperaturfühler der Steckdosen/Regler zusätzlich als Fühler anbieten
};
extern app_cfg_t g_cfg;
void cfg_load();
void cfg_save();
bool cfg_get_str(const char *key, char *out, size_t len);
void cfg_set_str(const char *key, const char *val);
void cfg_erase_all();

// ---------- Funktionen = Matter-Endpunkte ----------
// Eine FRITZ!-Funktion wird ein Matter-Gerät hinter der Bridge.
enum fkind_t : char {
    K_PLUG = 's',       // Steckdose (DECT 200/210, Smart Energy 200/250 …)
    K_LIGHT = 'l',      // Lampe (DECT 500 u. a.), dimmbar
    K_THERMO = 'k',     // Heizkörperregler (DECT 301/302, Comet DECT, Smart Thermo …)
    K_TEMP = 't',       // Temperaturfühler (DECT 440, Repeater …)
    K_HUM = 'h',        // Luftfeuchte (DECT 440)
    K_CONTACT = 'c',    // Tür-/Fensterkontakt, Alarm (DECT 350, HAN-FUN)
};

struct func_t {
    char ain[24];       // AIN ohne Leerzeichen
    char kind;          // fkind_t
    char fname[48];     // Name in der FRITZ!Box
    char name[48];      // eigener Name (leer = FRITZ-Name)
    char model[32];
    uint16_t ep;        // Matter-Endpunkt (0 = keiner)
    void *dev;          // esp_matter_bridge::device_t*
    bool present;      // in der Box gemeldet und erreichbar
    bool seen;         // in der letzten Abfrage enthalten
    bool ignored;      // vom Nutzer entfernt
    bool locked;       // Steckdose in der Box gegen Schalten gesperrt
    // Zustand (Box)
    bool on;
    int level;          // 0–100 %
    int temp;           // 0,01 °C (INT16_MIN = unbekannt)
    int hum;            // 0,01 %
    int tsoll;          // 0,01 °C, 0 = aus, -1 = an (ohne Wert)
    int komfort, absenk;// 0,01 °C
    bool contact;       // true = offen / Alarm
    int battery;        // %, -1 unbekannt
    int power_mw;       // Steckdose
    int energy_wh;
    // Optimistischer Stand nach einem Befehl (DECT braucht ein paar Sekunden)
    uint32_t hold_until;
    func_t *next;
};

extern SemaphoreHandle_t g_lock;     // schützt die Funktionsliste
extern func_t *g_funcs;
const char *func_label(const func_t *f);  // Anzeigename
func_t *func_find(const char *ain, char kind);
func_t *func_by_ep(uint16_t ep);

// ---------- FRITZ!Box ----------
struct fritz_state_t {
    bool ok;
    uint32_t last;      // Uptime-Sekunden der letzten erfolgreichen Abfrage
    char err[128];
    int devices;        // Geräte in der Box
};
extern fritz_state_t g_fritz;
void fritz_start();

// Befehle an die Box / an die Bridge (laufen alle im FRITZ-Task)
enum cmd_type_t {
    C_SWITCH, C_LEVEL, C_TSOLL, C_POLL, C_RENAME, C_REMOVE, C_READD, C_CFG_CHANGED,
};
struct cmd_t {
    cmd_type_t type;
    char ain[24];
    char kind;
    int value;
    char text[48];
};
bool fritz_post(const cmd_t &c);
void fritz_test_login(char *msg, size_t len);   // für die Weboberfläche: Anmeldung prüfen

// ---------- Matter ----------
void bridge_init();                         // nach esp_matter::start
esp_err_t bridge_add(func_t *f);            // Endpunkt anlegen (Chip-Lock wird intern genommen)
void bridge_remove(func_t *f);
void bridge_report(func_t *f);              // Zustand an Matter melden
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
