// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Pagurus OS fuer ESP32 – Klimaanlagen am UART des WLAN-Moduls. Gemeinsamer Kern, die Anlage selbst
// steckt in ac_tcl.h (TCL/Kesser, ESP32 mit DHT22) bzw. ac_midea.h (Midea/Dimstal, ESP32-C3/-S3).
// Variante DEV_DISPLAY: Heizungsanzeige auf dem AZ-Touch MOD (disp_aztouch.h) statt Klimaanlage.
// Variante DEV_IR: IR-Sender an GPIO4 (ir_send.h), optional mit IR-Empfaenger zum Anlernen.
// Variante DEV_TUYA: Tuya-BLE-Gateway (tuya_ble.h) – Tuya-Bluetooth-Fuehler mit Original-Firmware auslesen.
// Variante DEV_BLE: Bluetooth-Bruecke (ble_bridge.h) – Shelly BLU/BTHome und Victron wie ein Shelly-BLU-Gateway an die Cloud.
// Variante DEV_BWWP: Brauchwasser-Waermepumpe (Vesttherm, Bosch/Buderus BW270 …) per Modbus RTU am RS485 (bwwp.h).
// Variante DEV_GAST: Gaesteanzeige 7" auf dem ESP32-8048S070 (gast_8048s070.h, Anzeige in src/gast/).
// Variante DEV_TUER: Tuerspion 7" auf dem ESP32-8048S070 (tuer_8048s070.h, Anzeige/Cloud in src/tuer/).
// Variante DEV_TUER + DEV_MUSIK: Musik-Fernbedienung 7" auf demselben Board (musik_8048s070.h, src/musik/).
// Variante DEV_SPRECH: Sprechstelle Haustuer auf dem ESP32 Audio Kit (ESP32-A1S/ES8388, sprech_a1s.h), 4 Klingeltaster.
// Variante DEV_SAT: Sprach-Satellit ESP32-S3 + INMP441 + MAX98357A (sat_s3.h) fuer das Add-on Sprache der Cloud.
// Spricht dieselbe Schnittstelle wie Pagurus OS auf den Shellys: JSON-RPC ueber HTTP und MQTT
// (Gen2-Format), Updates aus update.json mit SHA-256-Pruefung.
//   climate:0      Klimaanlage (output = an/aus, mode, target_C, current_C, fan, swing …)
//   temperature:0  DHT22 (nur TCL-Variante)
//   humidity:0     DHT22 (nur TCL-Variante)
#include <Arduino.h>
#ifdef ESP8266
// ESP8266 (z. B. Wemos D1 mini) – nur Variante DEV_IR. Gleiche Schnittstellen ueber kleine Anpassungen.
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
#include <ESP8266mDNS.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClientSecureBearSSL.h>
#include <bearssl/bearssl_hash.h>
typedef ESP8266WebServer WebServer;
typedef BearSSL::WiFiClientSecure WiFiClientSecure;
#define UPDATE_SIZE_UNKNOWN ((ESP.getFreeSketchSpace() - 0x1000) & 0xFFFFF000)
#else
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Update.h>
#include <mbedtls/sha256.h>
#endif
#include <DNSServer.h>
#ifdef ESP8266
#define SCAN_AUTH_OPEN ENC_TYPE_NONE
#else
#define SCAN_AUTH_OPEN WIFI_AUTH_OPEN
#endif
#include <Preferences.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <time.h>
#ifdef ESP8266
#include <eboot_command.h>
// ESP8266 kennt kein abort(). Achtung: end(false) verwirft nur ein UNVOLLSTAENDIGES Image – ein vollstaendiges
// (z. B. mit falscher SHA-256) wird trotzdem abgeschlossen und der Kopierbefehl fuer eboot im RTC-Speicher gesetzt.
// Ein spaeter abgebrochener Download ueberschreibt dann den Zwischenbereich, und beim naechsten Neustart kopiert
// eboot ein Mischimage -> Geraet startet nicht mehr (IR-Sender Schlafzimmer, 1.26.0). Darum den Befehl loeschen.
inline void updAbort() { Update.end(false); eboot_command_clear(); }
inline void updPrep() { eboot_command_clear(); }       // vor Update.begin(): kein alter Kopierbefehl
#else
inline void updAbort() { Update.abort(); }
inline void updPrep() {}
#endif
#ifdef DEV_DISPLAY
#include "webui_disp_gz.h"
#elif defined(DEV_IR)
#include "webui_ir_gz.h"
#elif defined(DEV_TUYA)
#include "webui_tuya_gz.h"
#elif defined(DEV_BLE)
#include "webui_ble_gz.h"
#elif defined(DEV_BWWP)
#include "webui_bwwp_gz.h"
#elif defined(DEV_GAST)
#include "webui_gast_gz.h"
#elif defined(DEV_WETTER)
#include "webui_wetter_gz.h"
#elif defined(DEV_TUER) && defined(DEV_MUSIK)
#include "webui_musik_gz.h"
#elif defined(DEV_TUER)
#include "webui_tuer_gz.h"
#elif defined(DEV_SPRECH)
#include "webui_sprech_gz.h"
#elif defined(DEV_SAT)
#include "webui_sat_gz.h"
#else
#include "webui_gz.h"
#endif

#include "../../src/netfallback.h"   // Ersatz-IP bei DHCP-Ausfall (gemeinsam mit der ESP8266-Firmware)
#include "../../src/garp.h"         // Gratuitous ARP jede Minute (ESP8266, gemeinsam mit der Shelly-Firmware)
#include "../../src/wsrpc.h"        // JSON-RPC per WebSocket wie Gen2 (gemeinsam mit der Shelly-Firmware)

#ifdef FW_VERSION_OVR                   // einzelne Variante vorab mit eigener Version (platformio.ini)
#undef FW_VERSION
#define FW_VERSION FW_VERSION_OVR
#endif
#ifndef FW_VERSION
#define FW_VERSION "0.0.0"
#endif
#define DEF_UPD_URL "https://raw.githubusercontent.com/riffos-dev/pagurus/main/update.json"

#if defined(DEV_SAT)
// Sprach-Satellit: ESP32-S3 (SuperMini, DevKitC-1, XIAO …), Mikrofon INMP441, Verstaerker MAX98357A – Serial = USB
#define DEV_PREFIX  "pagurus-sat"
#define DEV_MODEL   "PAGURUS-SAT-S3"
#define DEV_VARIANT "pagurus-sat-s3"
#define DEV_APP     "VoiceSatellite"
#define DEF_BEEP    false
#elif defined(DEV_SPRECH)
// Sprechstelle Haustuer: Ai-Thinker ESP32 Audio Kit (ESP32-A1S, ES8388), Mikrofon/Lautsprecher per UDP, 4 Klingeltaster
#define DEV_PREFIX  "pagurus-sprech"
#define DEV_MODEL   "PAGURUS-SPRECH-A1S"
#define DEV_VARIANT "pagurus-sprech-a1s"
#define DEV_APP     "Intercom"
#define DEF_BEEP    false
#elif defined(DEV_WETTER)
// Wetterstation 7" Sunton ESP32-8048S070 (Kern wie die Musik-Fernbedienung: DEV_TUER + DEV_MUSIK + DEV_WETTER) – Serial = UART0
#define DEV_PREFIX  "pagurus-wetter"
#define DEV_MODEL   "PAGURUS-WETTER-8048S070"
#define DEV_VARIANT "pagurus-wetter-8048s070"
#define DEV_APP     "WeatherStation"
#define DEF_BEEP    false
#define TUER_COMP   "wetter:0"
#elif defined(DEV_TUER) && defined(DEV_MUSIK)
// Musik-Fernbedienung 7" Sunton ESP32-8048S070 (wie Tuerspion gebaut, DEV_TUER + DEV_MUSIK) – Serial = UART0
#define DEV_PREFIX  "pagurus-musik"
#ifdef MUSIK_CYD                         // kleines CYD: Sunton ESP32-2432S028R (ESP32, 320x240, XPT2046)
#define DEV_MODEL   "PAGURUS-MUSIK-2432S028"
#define DEV_VARIANT "pagurus-musik-2432s028"
#else
#define DEV_MODEL   "PAGURUS-MUSIK-8048S070"
#define DEV_VARIANT "pagurus-musik-8048s070"
#endif
#define DEV_APP     "MusicRemote"
#define DEF_BEEP    false
#define TUER_COMP   "musik:0"
#elif defined(DEV_TUER)
// Tuerspion 7" Sunton ESP32-8048S070 (ESP32-S3 N16R8, 800x480, GT911) – Serial = UART0 (CH340, USB-C)
#define DEV_PREFIX  "pagurus-tuer"
#define DEV_MODEL   "PAGURUS-TUER-8048S070"
#define DEV_VARIANT "pagurus-tuer-8048s070"
#define DEV_APP     "DoorViewer"
#define DEF_BEEP    false
#define TUER_COMP   "tuer:0"
#elif defined(DEV_GAST)
// Gaesteanzeige 7" Sunton ESP32-8048S070 (ESP32-S3 N16R8, 800x480, GT911) – Serial = UART0 (CH340, USB-C)
#define DEV_PREFIX  "pagurus-gast"
#define DEV_MODEL   "PAGURUS-GAST-8048S070"
#define DEV_VARIANT "pagurus-gast-8048s070"
#define DEV_APP     "GuestDisplay"
#define DEF_BEEP    false
#elif defined(DEV_DISPLAY)
// Heizungsanzeige AZ-Touch MOD 2,4" (ESP32)
#define DEV_PREFIX  "pagurus-aztouch"
#define DEV_MODEL   "PAGURUS-AZTOUCH-ESP32"
#define DEV_VARIANT "pagurus-aztouch-esp32"
#define DEV_APP     "HeatDisplay"
#define DEF_BEEP    false
#elif defined(DEV_IR) && defined(ESP8266)
// IR-Sender am Wemos D1 mini (ESP8266) – IR-Diode an GPIO14 (D5)
#define DEV_PREFIX  "pagurus-ir"
#define DEV_MODEL   "PAGURUS-IR-D1MINI"
#define DEV_VARIANT "pagurus-ir-d1mini"
#define DEV_APP     "IrBlaster"
#define DEF_BEEP    false
#elif defined(DEV_IR)
// IR-Sender am ESP32 – IR-Diode an GPIO4 (D4)
#define DEV_PREFIX  "pagurus-ir"
#define DEV_MODEL   "PAGURUS-IR-ESP32"
#define DEV_VARIANT "pagurus-ir-esp32"
#define DEV_APP     "IrBlaster"
#define DEF_BEEP    false
#elif defined(DEV_TUYA)
// Tuya-BLE-Gateway am ESP32 (DevKit) – nur Bluetooth, keine Anschluesse
#define DEV_PREFIX  "pagurus-tuyable"
#define DEV_MODEL   "PAGURUS-TUYABLE-ESP32"
#define DEV_VARIANT "pagurus-tuyable-esp32"
#define DEV_APP     "TuyaBleGw"
#define DEF_BEEP    false
#elif defined(DEV_BLE)
// Bluetooth-Bruecke am ESP32 (DevKit, PICO-D4 …) – nur Bluetooth-Empfang, keine Anschluesse
#define DEV_PREFIX  "pagurus-ble"
#define DEV_MODEL   "PAGURUS-BLE-ESP32"
#define DEV_VARIANT "pagurus-ble-esp32"
#define DEV_APP     "BleBridge"
#define DEF_BEEP    false
#define MQ_BUF      4096                // Shelly.GetComponents per MQTT
#elif defined(DEV_BWWP) && defined(CONFIG_IDF_TARGET_ESP32S3)
// Brauchwasser-Waermepumpe am ESP32-S3 – RS485-Wandler an UART1 (Pins in der Weboberflaeche), Serial = USB
#define DEV_PREFIX  "pagurus-bwwp"
#define DEV_MODEL   "PAGURUS-BWWP-ESP32S3"
#define DEV_VARIANT "pagurus-bwwp-esp32s3"
#define DEV_APP     "Bwwp"
#define DEF_BEEP    false
#elif defined(DEV_BWWP)
// Brauchwasser-Waermepumpe am ESP32 (DevKit) – RS485-Wandler an UART1 (Standard TX 17, RX 16)
#define DEV_PREFIX  "pagurus-bwwp"
#define DEV_MODEL   "PAGURUS-BWWP-ESP32"
#define DEV_VARIANT "pagurus-bwwp-esp32"
#define DEV_APP     "Bwwp"
#define DEF_BEEP    false
#elif defined(AC_MIDEA) && defined(CONFIG_IDF_TARGET_ESP32S3)
// Midea/Dimstal am ESP32-S3 Mini (4 MB Flash) – Anlage an den mit TX/RX beschrifteten Pins (UART0-Pins GPIO43/44),
// Pagurus OS benutzt dafuer UART1, Serial ist der USB-Anschluss
#define DEV_PREFIX  "pagurus-midea"
#define DEV_LEGACY  "hermit-midea"   // bis 1.21
#define DEV_MODEL   "PAGURUS-MIDEA-ESP32S3"
#define DEV_VARIANT "pagurus-midea-esp32s3"
#define DEV_APP     "MideaAc"
#define PIN_AC_TX   43
#define PIN_AC_RX   44
#define DEF_BEEP    false
#elif defined(AC_MIDEA)
// Midea/Dimstal am ESP32-C3 – Belegung wie in der bisherigen ESPHome-Konfiguration
#define DEV_PREFIX  "pagurus-midea"
#define DEV_LEGACY  "hermit-midea"   // bis 1.21
#define DEV_MODEL   "PAGURUS-MIDEA-ESP32C3"
#define DEV_VARIANT "pagurus-midea-esp32c3"
#define DEV_APP     "MideaAc"
#define PIN_AC_TX   21
#define PIN_AC_RX   20
#define DEF_BEEP    false
#else
// TCL/Kesser am ESP32 – Belegung wie in der bisherigen ESPHome-Konfiguration
#define DEV_PREFIX  "pagurus-tclac"
#define DEV_LEGACY  "hermit-tclac"   // bis 1.21
#define DEV_MODEL   "PAGURUS-TCLAC-ESP32"
#define DEV_VARIANT "pagurus-tclac-esp32"
#define DEV_APP     "TclAc"
#define PIN_AC_TX   16
#define PIN_AC_RX   17
#define PIN_DHT     18
#define HAS_DHT     1
#define DEF_BEEP    true
#endif

#if defined(DEV_DISPLAY) || defined(DEV_IR) || defined(DEV_TUYA) || defined(DEV_BLE) || defined(DEV_BWWP) || defined(DEV_GAST) || defined(DEV_TUER) || defined(DEV_SPRECH) || defined(DEV_SAT)
#define NO_CLIMATE 1                    // keine Klimaanlage: kein climate:0
#endif
#ifndef MQ_BUF
#define MQ_BUF 2048
#endif

#ifdef HAS_DHT
#include <DHT.h>
#endif

WebServer server(80);
DNSServer dns;
Preferences prefs;
WiFiClient mqNet;
PubSubClient mq(mqNet);
#ifdef HAS_DHT
DHT dht(PIN_DHT, DHT22);
#endif

String devId, mac;
bool apActive = false;
uint32_t apSince = 0, wifiLostAt = 0, rebootAt = 0;
Garp garp;
NetFallback nf;

struct Cfg {
  String name, ssid, pass;
  bool mqEnable = false; String mqServer, mqUser, mqPass, mqPrefix;
  String updUrl = DEF_UPD_URL; String updMode = "check";   // check | auto | off
  bool beep = DEF_BEEP;
  float tOffset = 0;                    // Korrektur DHT22
  bool swap = false;                    // TX/RX zur Klimaanlage tauschen
} cfg;

float dhtT = NAN, dhtH = NAN;
uint32_t dhtAt = 0, dhtOk = 0, dhtFail = 0;
bool mqDirty = false, wsDirty = false;    // wsDirty: NotifyStatus per WebSocket nachschieben
const String wsPass;                      // ESP32-Firmware hat kein Geraetepasswort
String updAvailVer, updAvailUrl, updAvailSha, updErr, updState = "idle";
uint32_t updNextCheck = 120000;
bool updPending = false;

// ======================= Einstellungen =======================
void loadCfg() {
  prefs.begin("pagurus", true);
  cfg.name = prefs.getString("name", "");
  cfg.ssid = prefs.getString("ssid", "");
  cfg.pass = prefs.getString("pass", "");
  cfg.mqEnable = prefs.getBool("mqEn", false);
  cfg.mqServer = prefs.getString("mqSrv", "");
  cfg.mqUser = prefs.getString("mqUser", "");
  cfg.mqPass = prefs.getString("mqPass", "");
  cfg.mqPrefix = prefs.getString("mqPre", "");
  cfg.updUrl = prefs.getString("updUrl", DEF_UPD_URL);
  cfg.updUrl.replace("/oeltensack/pagurus-os/", "/riffos-dev/pagurus/");   // Repo umgezogen (GitHub leitet nur weiter)
  // Vor 1.22 eingerichtet: Adresse zeigt noch auf update/hermit-<variante>.json – auf die eigene Datei umstellen
  { int u = cfg.updUrl.indexOf("/update/hermit-");
    if (u >= 0) cfg.updUrl = cfg.updUrl.substring(0, u) + "/update/" DEV_VARIANT ".json"; }
  cfg.updMode = prefs.getString("updMode", "check");
  cfg.beep = prefs.getBool("beep", DEF_BEEP);
  cfg.tOffset = prefs.getFloat("tOff", 0);
  cfg.swap = prefs.getBool("swap", false);
  wsrpc::outEnable = prefs.getBool("wsEn", false);
  wsrpc::outServer = prefs.getString("wsSrv", "");
  nf.mode = prefs.getString("fbMode", "last");
  nf.fixed.ip = prefs.getUInt("fbIp", 0); nf.fixed.mask = prefs.getUInt("fbMask", 0);
  nf.fixed.gw = prefs.getUInt("fbGw", 0); nf.fixed.dns = prefs.getUInt("fbDns", 0);
  nf.leaseSsid = prefs.getString("lSsid", "");
  nf.lease.ip = prefs.getUInt("lIp", 0); nf.lease.mask = prefs.getUInt("lMask", 0);
  nf.lease.gw = prefs.getUInt("lGw", 0); nf.lease.dns = prefs.getUInt("lDns", 0);
  prefs.end();
}

void saveCfg() {
  prefs.begin("pagurus", false);
  prefs.putString("name", cfg.name);
  prefs.putString("ssid", cfg.ssid);
  prefs.putString("pass", cfg.pass);
  prefs.putBool("mqEn", cfg.mqEnable);
  prefs.putString("mqSrv", cfg.mqServer);
  prefs.putString("mqUser", cfg.mqUser);
  prefs.putString("mqPass", cfg.mqPass);
  prefs.putString("mqPre", cfg.mqPrefix);
  prefs.putString("updUrl", cfg.updUrl);
  prefs.putString("updMode", cfg.updMode);
  prefs.putBool("beep", cfg.beep);
  prefs.putFloat("tOff", cfg.tOffset);
  prefs.putBool("swap", cfg.swap);
  prefs.putBool("wsEn", wsrpc::outEnable);
  prefs.putString("wsSrv", wsrpc::outServer);
  prefs.putString("fbMode", nf.mode);
  prefs.putUInt("fbIp", nf.fixed.ip); prefs.putUInt("fbMask", nf.fixed.mask);
  prefs.putUInt("fbGw", nf.fixed.gw); prefs.putUInt("fbDns", nf.fixed.dns);
  prefs.end();
}

// Letzte DHCP-Adresse (nur bei Aenderung geschrieben)
void nfSaveLease() {
  prefs.begin("pagurus", false);
  prefs.putString("lSsid", nf.leaseSsid);
  prefs.putUInt("lIp", nf.lease.ip); prefs.putUInt("lMask", nf.lease.mask);
  prefs.putUInt("lGw", nf.lease.gw); prefs.putUInt("lDns", nf.lease.dns);
  prefs.end();
}

String jstr(JsonVariantConst v, const char* def) { return v.is<const char*>() ? String(v.as<const char*>()) : String(def); }
int idxOf(const char* const* arr, int n, const String& s) { for (int i = 0; i < n; i++) if (s == arr[i]) return i; return -1; }

#if defined(DEV_SAT)
#include "sat_s3.h"
#elif defined(DEV_SPRECH)
#include "sprech_a1s.h"
#elif defined(DEV_TUER) && defined(DEV_MUSIK)
#include "musik_8048s070.h"
#elif defined(DEV_TUER)
#include "tuer_8048s070.h"
#elif defined(DEV_GAST)
#include "gast_8048s070.h"
#elif defined(DEV_DISPLAY)
#include "disp_aztouch.h"
#elif defined(DEV_IR)
#include "ir_send.h"
#include "alexa_ir.h"
#elif defined(DEV_TUYA)
void mqPub(const String& topic, JsonDocument& d, bool retain);   // weiter unten
String mqPre();
#include "tuya_ble.h"
#elif defined(DEV_BLE)
void mqPub(const String& topic, JsonDocument& d, bool retain);   // weiter unten
String mqPre();
#include "ble_bridge.h"
#elif defined(DEV_BWWP)
void mqPub(const String& topic, JsonDocument& d, bool retain);   // weiter unten
String mqPre();
#include "bwwp.h"
#elif defined(AC_MIDEA)
#include "ac_midea.h"
#else
#include "ac_tcl.h"
#endif

// ======================= Status =======================
#ifndef NO_CLIMATE
void climateStatus(JsonObject o) {
  o["id"] = 0;
  acStatus(o);
#ifdef HAS_DHT
  if (!acValid()) return;
  if (!isnan(dhtT)) o["ext_temperature_C"] = roundf((dhtT + cfg.tOffset) * 10) / 10;   // DHT22 fuer die Karte
  if (!isnan(dhtH)) o["ext_humidity"] = roundf(dhtH);
#endif
}
#endif
#ifdef HAS_DHT
void tempStatus(JsonObject o) { o["id"] = 0; o["reads_ok"] = dhtOk; o["reads_failed"] = dhtFail; if (!isnan(dhtT)) o["tC"] = roundf((dhtT + cfg.tOffset) * 10) / 10; else o["errors"].add("read"); }
void humStatus(JsonObject o) { o["id"] = 0; if (!isnan(dhtH)) o["rh"] = roundf(dhtH * 10) / 10; else o["errors"].add("read"); }
#endif

void deviceInfo(JsonObject o) {
  o["name"] = cfg.name.length() ? cfg.name : (const char*)nullptr;
  o["id"] = devId; o["mac"] = mac; o["model"] = DEV_MODEL; o["gen"] = 2;
  o["fw_id"] = String(FW_VERSION) + "-pagurus"; o["ver"] = FW_VERSION; o["app"] = DEV_APP;
  o["variant"] = DEV_VARIANT; o["auth_en"] = false;
  o["ws"] = true;                       // /rpc per WebSocket
}

void sysStatus(JsonObject o) {
  o["mac"] = mac; o["uptime"] = millis() / 1000;
#ifdef ESP8266
  o["ram_free"] = ESP.getFreeHeap(); o["ram_size"] = 81920;
#else
  o["ram_free"] = ESP.getFreeHeap(); o["ram_size"] = ESP.getHeapSize();
#endif
  o["fs_size"] = 0; o["fs_free"] = 0;
  JsonObject u = o["available_updates"].to<JsonObject>();
  if (updAvailVer.length()) u["stable"]["version"] = updAvailVer;
  o["restart_required"] = false;
  o["upd_state"] = updState;
  if (updErr.length()) o["upd_error"] = updErr;
}

void wifiStatus(JsonObject o) {
  bool c = WiFi.status() == WL_CONNECTED;
  o["sta_ip"] = c ? WiFi.localIP().toString() : (const char*)nullptr;
  o["status"] = c ? "got ip" : "disconnected";
  o["ssid"] = c ? WiFi.SSID() : (const char*)nullptr;
  if (c) { o["rssi"] = WiFi.RSSI(); o["bssid"] = WiFi.BSSIDstr(); o["channel"] = WiFi.channel(); }
#ifndef ESP8266
  o["tx_dbm"] = WiFi.getTxPower() / 4.0;
#endif
  o["ap"] = apActive;
#ifdef ESP8266
  o["garp"] = garp.sent;
#endif
  nf.status(o);
}

void mqttStatus(JsonObject o);   // MQTT-Teil, weiter unten

void fullStatus(JsonObject o) {
  sysStatus(o["sys"].to<JsonObject>());
  wifiStatus(o["wifi"].to<JsonObject>());
  mqttStatus(o["mqtt"].to<JsonObject>());
  wsrpc::status(o["ws"].to<JsonObject>());
#ifdef DEV_SAT
  satFullStatus(o);
#elif defined(DEV_SPRECH)
  spFullStatus(o);
#elif defined(DEV_TUER)
  tuerLightStatus(o["light:0"].to<JsonObject>());
  tuerStatus(o[TUER_COMP].to<JsonObject>());
#elif defined(DEV_GAST)
  gastLightStatus(o["light:0"].to<JsonObject>());
  gastStatus(o["gast:0"].to<JsonObject>());
#elif defined(DEV_DISPLAY)
  dispStatus(o["display:0"].to<JsonObject>());
#elif defined(DEV_IR)
  irFullStatus(o);
#elif defined(DEV_TUYA)
  tbFullStatus(o);
#elif defined(DEV_BLE)
  bbFullStatus(o);
#elif defined(DEV_BWWP)
  bwFullStatus(o);
#else
  climateStatus(o["climate:0"].to<JsonObject>());
#endif
#ifdef HAS_DHT
  tempStatus(o["temperature:0"].to<JsonObject>());
  humStatus(o["humidity:0"].to<JsonObject>());
#endif
}

void fullConfig(JsonObject o) {
  o["sys"]["device"]["name"] = cfg.name;
  o["sys"]["device"]["mac"] = mac;
  wsrpc::config(o["ws"].to<JsonObject>());
  JsonObject m = o["mqtt"].to<JsonObject>();
  m["enable"] = cfg.mqEnable; m["server"] = cfg.mqServer; m["user"] = cfg.mqUser;
  m["topic_prefix"] = cfg.mqPrefix.length() ? cfg.mqPrefix : devId;
  o["wifi"]["sta"]["ssid"] = cfg.ssid;
  nf.toJson(o["wifi"]["sta"]["fallback"].to<JsonObject>(), true);
#ifdef DEV_SAT
  satConfig(o["voice:0"].to<JsonObject>());
#elif defined(DEV_SPRECH)
  spConfig(o["intercom:0"].to<JsonObject>());
#elif defined(DEV_TUER)
  tuerConfig(o[TUER_COMP].to<JsonObject>());
#elif defined(DEV_GAST)
  gastConfig(o["gast:0"].to<JsonObject>());
#elif defined(DEV_DISPLAY)
  dispConfig(o["display:0"].to<JsonObject>());
#elif defined(DEV_IR)
  irConfig(o["ir:0"].to<JsonObject>());
#elif defined(DEV_TUYA)
  tbConfig(o["tuyable"].to<JsonObject>());
#elif defined(DEV_BLE)
  bbConfig(o["blebridge"].to<JsonObject>());
#elif defined(DEV_BWWP)
  bwConfig(o["bwwp:0"].to<JsonObject>());
#else
  acConfig(o["climate:0"].to<JsonObject>());
#endif
#ifdef HAS_DHT
  o["temperature:0"]["offset_C"] = cfg.tOffset;
#endif
  o["update"]["url"] = cfg.updUrl; o["update"]["mode"] = cfg.updMode;
}

// ======================= MQTT (Gen2-Format) =======================
uint32_t mqNext = 0, mqLast = 0, mqBackoff = 5000;
// Diagnose und Selbsthilfe, wenn der Broker bei stehendem WLAN nicht mehr erreichbar ist (1.31.1)
uint32_t mqDownAt = 0, mqFails = 0, mqDrops = 0, mqRejoins = 0;
int mqErr = 0;                                   // PubSubClient::state() beim letzten Abbruch/Fehlversuch
bool mqUp = false, mqEverUp = false, mqRejoined = false;
void staAddr(); void staBegin(bool pick);        // weiter unten
void mqttStatus(JsonObject o) {
  o["connected"] = mq.connected();
  if (mqDownAt) o["down_s"] = (millis() - mqDownAt) / 1000;
  o["fails"] = mqFails; o["drops"] = mqDrops; o["rejoins"] = mqRejoins;
  if (mqErr) o["err"] = mqErr;   // -4 Zeitueberschreitung, -3 Verbindung verloren, -2 TCP-Aufbau gescheitert, 1-5 Broker lehnt ab
}
String mqPre() { return cfg.mqPrefix.length() ? cfg.mqPrefix : devId; }

void mqPub(const String& topic, JsonDocument& d, bool retain = false) {
  if (mq.connected()) {
    String s; serializeJson(d, s);
    mq.publish(topic.c_str(), s.c_str(), retain);
  }
  // Tastendruck & Co. (NotifyEvent) auch per WebSocket; NotifyStatus schickt wsNtfLoop()
  if (d["method"] == "NotifyEvent" && topic.endsWith("/events/rpc") && wsrpc::any()) { wsrpc::notify(d); wsDirty = true; }
}

// NotifyStatus mit dem Hauptkomponenten-Status (MQTT events/rpc und WebSocket)
void ntfStatusDoc(JsonDocument& n) {
  n["src"] = devId; n["dst"] = mqPre() + "/events"; n["method"] = "NotifyStatus";
  n["params"]["ts"] = (double)time(nullptr);
#ifdef DEV_SAT
  satFullStatus(n["params"].as<JsonObject>());
#elif defined(DEV_SPRECH)
  spFullStatus(n["params"].as<JsonObject>());
#elif defined(DEV_TUER)
  tuerLightStatus(n["params"]["light:0"].to<JsonObject>());
#elif defined(DEV_GAST)
  gastLightStatus(n["params"]["light:0"].to<JsonObject>());
#elif defined(DEV_DISPLAY)
  dispStatus(n["params"]["display:0"].to<JsonObject>());
#elif defined(DEV_IR)
  irFullStatus(n["params"].as<JsonObject>());
#elif defined(DEV_TUYA)
  tbFullStatus(n["params"].as<JsonObject>());
#elif defined(DEV_BLE)
  bbFullStatus(n["params"].as<JsonObject>());
#elif defined(DEV_BWWP)
  bwFullStatus(n["params"].as<JsonObject>());
#else
  climateStatus(n["params"]["climate:0"].to<JsonObject>());
#endif
}

// NotifyStatus per WebSocket: nach Aenderungen (hoechstens alle 100 ms) und alle 30 s wie bei MQTT
void wsNtfLoop() {
  static uint32_t last = 0;
  if (!wsrpc::any()) { wsDirty = false; return; }
  if ((wsDirty && millis() - last > 100) || millis() - last > 30000) {
    wsDirty = false; last = millis();
    JsonDocument n; ntfStatusDoc(n); wsrpc::notify(n);
  }
}

void mqStatusAll() {
  JsonDocument w; wifiStatus(w.to<JsonObject>()); mqPub(mqPre() + "/status/wifi", w, true);   // RSSI/AP in der Cloud
#ifdef DEV_SAT
  satMqStatus();
#elif defined(DEV_SPRECH)
  spMqStatus();
#elif defined(DEV_TUER)
  JsonDocument a; tuerLightStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/light:0", a, true);
  JsonDocument g; tuerStatus(g.to<JsonObject>()); mqPub(mqPre() + "/status/" TUER_COMP, g, true);
#elif defined(DEV_GAST)
  JsonDocument a; gastLightStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/light:0", a, true);
  JsonDocument g; gastStatus(g.to<JsonObject>()); mqPub(mqPre() + "/status/gast:0", g, true);
#elif defined(DEV_DISPLAY)
  JsonDocument a; dispStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/display:0", a, true);
#elif defined(DEV_IR)
  irMqStatus();
#elif defined(DEV_TUYA)
  tbMqStatus();
#elif defined(DEV_BLE)
  bbMqStatus();
#elif defined(DEV_BWWP)
  bwMqStatus();
#else
  JsonDocument a; climateStatus(a.to<JsonObject>()); mqPub(mqPre() + "/status/climate:0", a, true);
#endif
#ifdef HAS_DHT
  JsonDocument b; tempStatus(b.to<JsonObject>());    mqPub(mqPre() + "/status/temperature:0", b, true);
  JsonDocument c; humStatus(c.to<JsonObject>());     mqPub(mqPre() + "/status/humidity:0", c, true);
#endif
  JsonDocument d; sysStatus(d.to<JsonObject>());     mqPub(mqPre() + "/status/sys", d, true);
  JsonDocument n;
  ntfStatusDoc(n);
  mqPub(mqPre() + "/events/rpc", n);
  mqLast = millis();
}

void mqInfo() {
  JsonDocument d; JsonObject o = d.to<JsonObject>();
  deviceInfo(o); o["ip"] = WiFi.localIP().toString();
  mqPub(mqPre() + "/info", d, true);
}

int rpcCall(const String& method, JsonVariantConst p, JsonDocument& out, String& err);

void mqCallback(char* topic, uint8_t* payload, unsigned int len) {
#ifdef DEV_GAST
  if (gastMqMessage(topic, payload, len)) return;   // Bewegungsmelder eines anderen Geraets
#endif
#ifdef DEV_TUER
  if (tuerMqMessage(topic, payload, len)) return;
#endif
  JsonDocument req, out, res;
  if (deserializeJson(req, payload, len)) return;
  String method = jstr(req["method"], ""), src = jstr(req["src"], "");
  if (!method.length()) return;
  String err;
  int code = rpcCall(method, req["params"], out, err);
  if (!src.length()) return;
  res["id"] = req["id"]; res["src"] = devId; res["dst"] = src;
  if (code == 0) res["result"] = out; else { res["error"]["code"] = code; res["error"]["message"] = err; }
  mqPub(src + "/rpc", res);
  mqDirty = wsDirty = true;
}

// Broker seit 10 min nicht zu erreichen, obwohl das WLAN steht (Fehlversuche, Internet geht evtl. noch):
// einmal neu im WLAN anmelden – frische Adresse/ARP, ggf. anderer AP. Hilft das nicht und war der Broker seit dem
// Start schon erreichbar, nach 30 min einmal neu starten (danach nicht wieder, falls der Broker selbst weg ist).
bool mqWatch() {
  if (!mqDownAt || mqFails < 3) return false;
  uint32_t down = millis() - mqDownAt;
  if (!mqRejoined && down > 600000UL) {
    mqRejoined = true; mqRejoins++;
    WiFi.disconnect(); staAddr(); staBegin(true);
    return true;
  }
  if (mqEverUp && down > 1800000UL && !rebootAt) rebootAt = millis() + 500;
  return false;
}

void handleMqtt() {
  if (!cfg.mqEnable) { if (mq.connected()) mq.disconnect(); mqUp = false; mqDownAt = 0; return; }
  if (WiFi.status() != WL_CONNECTED) { mqDownAt = 0; return; }   // WLAN weg: zaehlt nicht als Broker-Ausfall
  if (!mq.connected()) {
    if (mqUp) { mqUp = false; mqDrops++; mqErr = mq.state(); }
    if (!mqDownAt) mqDownAt = millis();
    if (mqWatch()) return;
    if ((int32_t)(millis() - mqNext) < 0) return;
    String host = cfg.mqServer; int port = 1883;
    int c = host.lastIndexOf(':');
    if (c > 0) { port = host.substring(c + 1).toInt(); host = host.substring(0, c); }
    if (!host.length()) { mqNext = millis() + 30000; return; }
    mq.setServer(host.c_str(), port);
    mq.setBufferSize(MQ_BUF); mq.setKeepAlive(30); mq.setSocketTimeout(5);
    mq.setCallback(mqCallback);
    String will = mqPre() + "/online";
    bool ok = cfg.mqUser.length()
      ? mq.connect(devId.c_str(), cfg.mqUser.c_str(), cfg.mqPass.c_str(), will.c_str(), 0, true, "false")
      : mq.connect(devId.c_str(), nullptr, nullptr, will.c_str(), 0, true, "false");
    if (!ok) {
      mqFails++; mqErr = mq.state();
      garp.now();                                  // Router findet uns evtl. nicht mehr (ARP): sofort neu melden
      mqNext = millis() + mqBackoff; mqBackoff = min<uint32_t>(mqBackoff * 2, 30000); return;
    }
    mqBackoff = 5000; mqUp = mqEverUp = true; mqDownAt = 0; mqFails = 0; mqRejoined = false;
    mq.publish(will.c_str(), "true", true);
    mq.subscribe((mqPre() + "/rpc").c_str());
#ifdef DEV_GAST
    gastMqConnected();
#endif
#ifdef DEV_TUER
    tuerMqConnected();
#endif
    mqInfo(); mqStatusAll();
    return;
  }
  mq.loop();
  if (mqDirty || millis() - mqLast > 30000) { mqDirty = false; mqStatusAll(); }
}

// ======================= Updates =======================
String resolveUrl(const String& base, const String& rel) {
  if (rel.startsWith("http")) return rel;
  int s = base.lastIndexOf('/');
  return (s > 8 ? base.substring(0, s + 1) : base + "/") + rel;
}

int verCmp(const String& a, const String& b) {
  int ia = 0, ib = 0;
  while (ia < (int)a.length() || ib < (int)b.length()) {
    long x = a.substring(ia).toInt(), y = b.substring(ib).toInt();
    if (x != y) return x < y ? -1 : 1;
    int da = a.indexOf('.', ia), db = b.indexOf('.', ib);
    ia = da < 0 ? a.length() : da + 1; ib = db < 0 ? b.length() : db + 1;
  }
  return 0;
}

bool openUrl(HTTPClient& http, WiFiClientSecure& sec, WiFiClient& plain, const String& url) {
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setTimeout(15000);
#ifdef ESP8266
  if (url.startsWith("https")) { sec.setInsecure(); sec.setBufferSizes(16384, 512); return http.begin(sec, url); }
#else
  if (url.startsWith("https")) { sec.setInsecure(); return http.begin(sec, url); }   // Echtheit ueber SHA-256
#endif
  return http.begin(plain, url);
}

bool updCheck() {
  updErr = "";
  WiFiClientSecure sec; WiFiClient plain; HTTPClient http;
  if (!openUrl(http, sec, plain, cfg.updUrl)) { updErr = "URL ungültig"; return false; }
  http.useHTTP10(true);
  int code = http.GET();
  if (code != 200) { updErr = "update.json: HTTP " + String(code); http.end(); return false; }
  JsonDocument filter; filter["version"] = true; filter["files"][DEV_VARIANT] = true;
  JsonDocument d;
  DeserializationError e = deserializeJson(d, http.getStream(), DeserializationOption::Filter(filter));
  http.end();
  if (e) { updErr = String("update.json ungültig (") + e.c_str() + ")"; return false; }
  JsonVariantConst f = d["files"][DEV_VARIANT];
  String ver = jstr(f["version"], jstr(d["version"], "").c_str());   // eigene Version je Variante (Vorab-Stand) hat Vorrang
  if (!ver.length() || !f["url"].is<const char*>()) { updErr = "Keine Datei für " DEV_VARIANT; return false; }
  if (verCmp(ver, FW_VERSION) > 0) {
    updAvailVer = ver; updAvailUrl = resolveUrl(cfg.updUrl, f["url"].as<const char*>());
    updAvailSha = jstr(f["sha256"], ""); updAvailSha.toLowerCase();
  } else { updAvailVer = ""; }
  return true;
}

String updInstall() {
  // Immer frisch pruefen: ein frueherer Treffer zeigt sonst evtl. auf eine inzwischen ersetzte Datei in bin/
  // (gleiche URL, neue Version) -> SHA-256 passt nicht, Update wird verworfen
  if (!updCheck()) return updErr;
  if (!updAvailVer.length()) return "Firmware ist aktuell";
  updState = "updating";
  WiFiClientSecure sec; WiFiClient plain; HTTPClient http;
  if (!openUrl(http, sec, plain, updAvailUrl)) { updState = "idle"; return "URL ungültig"; }
  http.useHTTP10(true);   // kein Chunked-Encoding (GitHub-Cache liefert beim ersten Abruf sonst Chunks)
  int code = http.GET();
  if (code != 200) { http.end(); updState = "idle"; return "Download: HTTP " + String(code); }
  int len = http.getSize();
  updPrep();
  if (!Update.begin(len > 0 ? len : UPDATE_SIZE_UNKNOWN)) { http.end(); updState = "idle"; return "Kein Platz für das Update"; }
#ifdef ESP8266
  br_sha256_context ctx; br_sha256_init(&ctx);
#else
  mbedtls_sha256_context ctx; mbedtls_sha256_init(&ctx); mbedtls_sha256_starts(&ctx, 0);
#endif
  WiFiClient* s = http.getStreamPtr();
  uint8_t buf[1024]; int got = 0; uint32_t last = millis();
  // weiterlesen, solange Daten im Puffer sind – GitHub schliesst die Verbindung oft vor dem letzten Lesen
  while ((len < 0 || got < len) && (http.connected() || s->available())) {
    if (millis() - last > 20000) break;                       // 20 s ohne Fortschritt: abbrechen
    int n = s->available();
    if (n > 0) n = s->read(buf, min(n, (int)sizeof buf));     // read() statt readBytes(): kehrt sofort zurueck
    if (n > 0) {
#ifdef ESP8266
      br_sha256_update(&ctx, buf, n);
#else
      mbedtls_sha256_update(&ctx, buf, n);
#endif
      if (Update.write(buf, n) != (size_t)n) break;
      got += n; last = millis();
    } else delay(2);
  }
  http.end();
#ifdef ESP8266
  uint8_t h[32]; br_sha256_out(&ctx, h);
#else
  uint8_t h[32]; mbedtls_sha256_finish(&ctx, h); mbedtls_sha256_free(&ctx);
#endif
  char hex[65]; for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", h[i]);
  if ((len > 0 && got != len) || (updAvailSha.length() && updAvailSha != hex)) {
    updAbort(); updState = "idle";
    return (len > 0 && got != len) ? "Download abgebrochen (" + String(got) + "/" + String(len) + ")"
                                   : "SHA-256 stimmt nicht – Update verworfen";
  }
  if (!Update.end(true)) { updState = "idle"; return "Update fehlgeschlagen (" + String(Update.getError()) + ")"; }
  updState = "done"; rebootAt = millis() + 1500;
  return "";
}

void handleUpdates() {
  if (WiFi.status() != WL_CONNECTED || cfg.updMode == "off") return;
  if ((int32_t)(millis() - updNextCheck) < 0) return;
  updNextCheck = millis() + 6UL * 3600 * 1000;
  if (updCheck() && updAvailVer.length() && cfg.updMode == "auto") updPending = true;
}

// ======================= RPC =======================
#define ERR(c, m) do { err = m; return c; } while (0)

int rpcCall(const String& method, JsonVariantConst p, JsonDocument& out, String& err) {
  String m = method; m.toLowerCase();
  JsonObject o = out.to<JsonObject>();
  if (m == "shelly.getdeviceinfo") { deviceInfo(o); return 0; }
  if (m == "shelly.getstatus") { fullStatus(o); return 0; }
  if (m == "shelly.getconfig") { fullConfig(o); return 0; }
  if (m == "shelly.listmethods") {
    JsonArray a = o["methods"].to<JsonArray>();
    for (const char* x : {"Shelly.GetDeviceInfo", "Shelly.GetStatus", "Shelly.GetConfig", "Shelly.Reboot",
                          "Shelly.CheckForUpdate", "Shelly.Update", "Sys.GetStatus", "Sys.SetConfig",
                          "WiFi.GetStatus", "WiFi.SetConfig", "WiFi.Scan", "MQTT.GetStatus", "MQTT.GetConfig", "MQTT.SetConfig",
                          "Ws.GetStatus", "Ws.GetConfig", "Ws.SetConfig",
#ifndef NO_CLIMATE
                          "Climate.GetStatus", "Climate.Set", "Climate.Toggle", "Climate.SetConfig",
#endif
                          AC_METHODS
#ifdef DEV_IR
                          "Alexa.GetStatus", "Alexa.GetConfig", "Alexa.SetConfig",
#endif
#ifdef HAS_DHT
                          "Temperature.GetStatus", "Temperature.SetConfig", "Humidity.GetStatus"
#endif
                          }) a.add(x);
    return 0;
  }
  if (m == "shelly.reboot") { rebootAt = millis() + 1000; return 0; }
  if (m == "sys.getstatus") { sysStatus(o); return 0; }
  if (m == "sys.setconfig") {
    if (p["config"]["device"]["name"].is<const char*>()) { cfg.name = p["config"]["device"]["name"].as<const char*>(); saveCfg(); }
    if (p["config"]["update"]["url"].is<const char*>()) cfg.updUrl = p["config"]["update"]["url"].as<const char*>();
    if (p["config"]["update"]["mode"].is<const char*>()) cfg.updMode = p["config"]["update"]["mode"].as<const char*>();
    saveCfg(); mqDirty = wsDirty = true;
    o["restart_required"] = false; return 0;
  }
  if (m == "wifi.getstatus") { wifiStatus(o); return 0; }
  if (m == "wifi.setconfig") {
    JsonVariantConst s = p["config"]["sta"];
    String fe = nf.fromJson(s["fallback"]);
    if (fe.length()) ERR(-103, fe);
    if (!s["ssid"].is<const char*>()) {       // nur Ersatz-IP geaendert: kein Neustart
      if (s["fallback"].isNull()) ERR(-103, "config.sta.ssid fehlt");
      saveCfg(); o["restart_required"] = false; return 0;
    }
    cfg.ssid = s["ssid"].as<const char*>();
    if (s["pass"].is<const char*>()) cfg.pass = s["pass"].as<const char*>();
    saveCfg(); rebootAt = millis() + 1500;
    o["restart_required"] = true; return 0;
  }
  if (m == "wifi.scan") {
    int n = WiFi.scanNetworks();
    JsonArray a = o["results"].to<JsonArray>();
    for (int i = 0; i < n; i++) { JsonObject x = a.add<JsonObject>(); x["ssid"] = WiFi.SSID(i); x["rssi"] = WiFi.RSSI(i);
      x["channel"] = WiFi.channel(i); x["bssid"] = WiFi.BSSIDstr(i); x["auth"] = WiFi.encryptionType(i) == SCAN_AUTH_OPEN ? 0 : 1; }
    WiFi.scanDelete();
    return 0;
  }
  if (m == "ws.getstatus") { wsrpc::status(o); return 0; }
  if (m == "ws.getconfig") { wsrpc::config(o); return 0; }
  if (m == "ws.setconfig") {
    if (!wsrpc::setConfig(p["config"], err)) return -103;
    saveCfg(); o["restart_required"] = false; return 0;
  }
  if (m == "mqtt.getstatus") { mqttStatus(o); return 0; }
  if (m == "mqtt.getconfig") { JsonDocument t; fullConfig(t.to<JsonObject>()); out.set(t["mqtt"]); return 0; }
  if (m == "mqtt.setconfig") {
    JsonVariantConst c = p["config"];
    if (c["enable"].is<bool>()) cfg.mqEnable = c["enable"];
    if (c["server"].is<const char*>()) cfg.mqServer = c["server"].as<const char*>();
    if (c["user"].is<const char*>()) cfg.mqUser = c["user"].as<const char*>();
    if (c["pass"].is<const char*>()) cfg.mqPass = c["pass"].as<const char*>();
    if (c["topic_prefix"].is<const char*>()) cfg.mqPrefix = c["topic_prefix"].as<const char*>();
    if (cfg.mqPrefix == devId) cfg.mqPrefix = "";
    saveCfg(); mq.disconnect(); mqNext = 0; mqUp = false; mqDownAt = 0; mqFails = 0; mqRejoined = false;
    o["restart_required"] = false; return 0;
  }
  if (m == "shelly.checkforupdate") {
    if (!updCheck()) ERR(-114, updErr);
    if (updAvailVer.length()) o["stable"]["version"] = updAvailVer;
    return 0;
  }
  if (m == "shelly.update") { updPending = true; return 0; }
#ifndef NO_CLIMATE
  if (m == "climate.getstatus") { climateStatus(o); return 0; }
  if (m == "climate.set") { String e = acSet(p); if (e.length()) ERR(-103, e); o["was_on"] = acPower(); return 0; }
  if (m == "climate.toggle") {
    JsonDocument q; q["on"] = !acPower();
    String e = acSet(q.as<JsonVariantConst>()); if (e.length()) ERR(-103, e); return 0;
  }
  if (m == "climate.setconfig") { acSetConfig(p["config"]); o["restart_required"] = false; return 0; }
#endif
#ifdef DEV_IR
  { String e; if (alexaRpc(m, p, o, e)) { if (e.length()) ERR(-103, e); return 0; } }
#endif
  { String e; if (acRpc(m, p, o, e)) { if (e.length()) ERR(-103, e); mqDirty = wsDirty = true; return 0; } }
#ifdef HAS_DHT
  if (m == "temperature.getstatus") { tempStatus(o); return 0; }
  if (m == "temperature.setconfig") {
    if (p["config"]["offset_C"].is<float>()) { cfg.tOffset = p["config"]["offset_C"]; saveCfg(); }
    o["restart_required"] = false; return 0;
  }
  if (m == "humidity.getstatus") { humStatus(o); return 0; }
#endif
  ERR(-114, "Methode unbekannt: " + method);
}

// ======================= HTTP =======================
void sendJson(int code, JsonDocument& d) { String s; serializeJson(d, s); server.send(code, "application/json", s); }

void handleRpcPost() {
  JsonDocument req, out, res;
  if (deserializeJson(req, server.arg("plain"))) { res["error"]["code"] = -32700; res["error"]["message"] = "JSON ungültig"; sendJson(400, res); return; }
  String err;
  int code = rpcCall(jstr(req["method"], ""), req["params"], out, err);
  res["id"] = req["id"]; res["src"] = devId;
  if (code == 0) res["result"] = out; else { res["error"]["code"] = code; res["error"]["message"] = err; }
  sendJson(200, res);
}

void handleRpcGet(const String& method) {
  JsonDocument p, out;
  for (int i = 0; i < server.args(); i++) {
    String k = server.argName(i), v = server.arg(i);
    if (v == "true" || v == "false") p[k] = v == "true";
    else if (v.length() && (isdigit(v[0]) || v[0] == '-') && v.indexOf('.') < 0 && String(v.toInt()) == v) p[k] = v.toInt();   // ganze Zahl (id=0)
    else if (v.length() && (isdigit(v[0]) || v[0] == '-') && v.toFloat() == v.toFloat()) p[k] = v.toFloat();
    else if (v.startsWith("{") || v.startsWith("[")) { JsonDocument t; if (!deserializeJson(t, v)) p[k] = t; else p[k] = v; }
    else p[k] = v;
  }
  String err;
  int code = rpcCall(method, p.as<JsonVariantConst>(), out, err);
  if (code) { JsonDocument e; e["code"] = code; e["message"] = err; sendJson(500, e); return; }
  sendJson(200, out);
}

// ======================= WLAN =======================
// ESP32-C3 SuperMini: Quarz direkt an der Keramikantenne, schlecht angepasst. Mit voller Sendeleistung bricht die
// Verbindung staendig ab; 8,5 dBm (WIFI_TX_X4=34) laeuft stabil. Muss nach jedem WiFi.mode()/begin() neu gesetzt werden.
void applyTx() {
#ifdef WIFI_TX_X4
  WiFi.setTxPower((wifi_power_t)WIFI_TX_X4);
#endif
}

void startAP() {
  if (apActive) return;
  String ssid = String(DEV_PREFIX) + "-" + mac.substring(6);
  WiFi.mode(cfg.ssid.length() ? WIFI_AP_STA : WIFI_AP);
  applyTx();
  WiFi.softAPConfig(IPAddress(192, 168, 33, 1), IPAddress(192, 168, 33, 1), IPAddress(255, 255, 255, 0));
  WiFi.softAP(ssid.c_str());
  dns.start(53, "*", IPAddress(192, 168, 33, 1));
  apActive = true; apSince = millis();
}

void stopAP() {
  if (!apActive) return;
  dns.stop(); WiFi.softAPdisconnect(true); WiFi.mode(WIFI_STA); applyTx(); apActive = false;
}

// IP-Einstellung vor WiFi.begin(): DHCP oder (bei DHCP-Ausfall) die Ersatz-IP
void staAddr() {
  NfAddr a = nf.active ? nf.addr(cfg.ssid) : NfAddr();
  if (a.ok()) WiFi.config(IPAddress(a.ip), IPAddress(a.gw), IPAddress(a.mask), IPAddress(a.dns ? a.dns : a.gw));
  else WiFi.config(IPAddress((uint32_t)0), IPAddress((uint32_t)0), IPAddress((uint32_t)0));
}

// Anmelden; pick = gezielt den staerksten AP nehmen, der nicht gemieden wird (kein Netz/keine Adresse, netfallback.h)
void staBegin(bool pick) {
  uint8_t b[6]; int32_t ch = 0;
  if (pick && nf.pickAp(cfg.ssid, b, ch)) WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str(), ch, b);
  else WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str());
}

// MQTT-Server erreichbar oder nicht eingerichtet (Pruefung der Ersatz-IP)
bool mqLinkOk() { return !cfg.mqEnable || !cfg.mqServer.length() || mq.connected(); }

void handleWifi() {
  if (!cfg.ssid.length()) { startAP(); return; }
  bool up = WiFi.status() == WL_CONNECTED && (uint32_t)WiFi.localIP() != 0;
  if (nf.loop(true, up, cfg.ssid, mqLinkOk())) {   // DHCP weg/wieder da, AP ohne Netz: passend neu verbinden
    WiFi.disconnect();
    staAddr();
    staBegin(nf.takeSwitch());
    return;
  }
  if (up && !nf.active && nf.noteLease(cfg.ssid)) nfSaveLease();
  garp.loop(up);
  static bool staPaused = false; static uint32_t staTryAt = 0;
  if (WiFi.status() == WL_CONNECTED) {
    wifiLostAt = 0;
    if (staPaused) { staPaused = false; WiFi.setAutoReconnect(true); }
    if (apActive && millis() - apSince > 300000) stopAP();   // nach Einrichtung 5 min AP, dann aus
    return;
  }
  if (!wifiLostAt) wifiLostAt = millis();
  if (millis() - wifiLostAt > 60000) startAP();             // 1 min kein WLAN: Zugangspunkt zum Einrichten
  // Zugangspunkt offen: die Anmeldeversuche alle 2-3 s wechseln den Kanal, der Zugangspunkt ist dann fuers Handy
  // kaum zu sehen. Darum nur noch jede Minute 15 s lang versuchen, und gar nicht, solange jemand verbunden ist.
  if (apActive) {
    if (!staPaused) { staPaused = true; WiFi.setAutoReconnect(false); WiFi.disconnect(false); staTryAt = millis(); }
    else if (WiFi.softAPgetStationNum() > 0) staTryAt = millis();
    else if (millis() - staTryAt > 60000) { staTryAt = millis(); staAddr(); staBegin(nf.hasBan()); }
    else if (millis() - staTryAt > 15000 && WiFi.status() != WL_DISCONNECTED && WiFi.status() != WL_IDLE_STATUS) WiFi.disconnect(false);
  }
}

// ======================= Start =======================
// Geraete-ID-Praefix: Klima-Geraete hiessen bis 1.21 hermit-…. Die ID ist zugleich MQTT-Praefix, Hostname
// und Schluessel in der Cloud – vorhandene Geraete behalten sie (gemerkt als "idPre"), nur frisch geflashte heissen pagurus-…
String devPrefix() {
  prefs.begin("pagurus", false);
  String pre = prefs.getString("idPre", "");
  if (!pre.length()) {
    pre = DEV_PREFIX;
#ifdef DEV_LEGACY
    if (cfg.ssid.length()) pre = DEV_LEGACY;    // schon eingerichtet: Update von hermit-Firmware
#endif
    prefs.putString("idPre", pre);
  }
  prefs.end();
  return pre;
}

void setup() {
#ifndef AC_MIDEA
  Serial.begin(115200);                     // nicht beim ESP32-C3: dort liegt die Klimaanlage auf den UART0-Pins
#endif
  uint8_t m[6]; WiFi.macAddress(m);
  char b[13]; sprintf(b, "%02x%02x%02x%02x%02x%02x", m[0], m[1], m[2], m[3], m[4], m[5]);
  mac = String(b); mac.toUpperCase();
  loadCfg();
  devId = devPrefix() + "-" + String(b);
#ifdef DEV_SAT
  satBegin();
#elif defined(DEV_SPRECH)
  spBegin();
#elif defined(DEV_TUER)
  tuerBegin();
#elif defined(DEV_GAST)
  gastBegin();
#elif defined(DEV_DISPLAY)
  dispBegin();
#elif defined(DEV_IR)
  irBegin();
  axLoadCfg();
#elif defined(DEV_TUYA)
  tbBegin();
#elif defined(DEV_BLE)
  bbBegin();
#elif defined(DEV_BWWP)
  bwBegin();
#else
  acBegin();
#endif
#ifdef HAS_DHT
  dht.begin();
#endif

  WiFi.persistent(false);
#ifdef ESP8266
  WiFi.hostname(devId);
#else
  WiFi.setHostname(devId.c_str());
#endif
  WiFi.mode(WIFI_STA);
  applyTx();
#ifndef ESP8266
  // Mehrere Access Points mit gleicher SSID (Omada, Mesh): alle Kanaele absuchen und den staerksten nehmen,
  // nicht den ersten gefundenen (sonst oft ein weit entfernter, Anmeldung scheitert mit Timeout/AUTH_FAIL)
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
#endif
  nf.begin();
  if (cfg.ssid.length()) WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str());
  else startAP();
  applyTx();
  WiFi.setAutoReconnect(true);
#ifdef ESP8266
  WiFi.setSleepMode(WIFI_NONE_SLEEP);
#else
#if defined(DEV_TUYA) || defined(DEV_BLE)
  WiFi.setSleep(true);                      // WLAN + Bluetooth: Modem-Sleep ist Pflicht, sonst bricht der ESP32 ab
#else
  WiFi.setSleep(false);                     // kein Modem-Sleep: sonst antwortet die Weboberflaeche traege
#endif
#endif
  configTzTime("CET-1CEST,M3.5.0,M10.5.0/3", "pool.ntp.org", "time.cloudflare.com");

  server.on("/", HTTP_GET, []() {             // Seite gepackt ausliefern (spart ~70 %)
    server.sendHeader("Cache-Control", "no-store");
    server.sendHeader("Content-Encoding", "gzip");
    server.send_P(200, "text/html; charset=utf-8", (const char*)INDEX_HTML_GZ, INDEX_HTML_GZ_LEN);
  });
  server.on("/rpc", HTTP_POST, handleRpcPost);
  wsrpc::begin(devId, wsPass, rpcCall, fullStatus);
  wsrpc::attach(server);                      // GET /rpc mit Upgrade: websocket
  // Firmware von Hand hochladen (System → Datei)
  server.on("/update", HTTP_POST, []() {
    bool ok = !Update.hasError();
    server.send(ok ? 200 : 500, "text/plain", ok ? "OK – Neustart" : "Fehler " + String(Update.getError()));
    if (ok) rebootAt = millis() + 1000;
  }, []() {
    HTTPUpload& u = server.upload();
#ifdef DEV_DISPLAY
    esp_task_wdt_reset();                     // grosse Datei: Watchdog nicht ausloesen
#endif
#if defined(DEV_GAST) || defined(DEV_TUER)
    if (u.status == UPLOAD_FILE_START) gs.updating = true;
    else if (u.status == UPLOAD_FILE_ABORTED) gs.updating = false;
#endif
    if (u.status == UPLOAD_FILE_START) { updPrep(); Update.begin(UPDATE_SIZE_UNKNOWN); }
    else if (u.status == UPLOAD_FILE_WRITE) Update.write(u.buf, u.currentSize);
    else if (u.status == UPLOAD_FILE_END) Update.end(true);
    else if (u.status == UPLOAD_FILE_ABORTED) updAbort();
  });
  server.on("/shelly", HTTP_GET, []() { JsonDocument d; deviceInfo(d.to<JsonObject>()); sendJson(200, d); });
  server.onNotFound([]() {
    String u = server.uri();
    if (u.startsWith("/rpc/")) { handleRpcGet(u.substring(5)); return; }
#ifdef DEV_IR
    if (alexaHttp()) return;
#endif
    if (apActive) { server.sendHeader("Location", "http://192.168.33.1/"); server.send(302); return; }
    server.send(404, "text/plain", "Nicht gefunden");
  });
  server.begin();
  MDNS.begin(devId.c_str());
  MDNS.addService("http", "tcp", 80);
}

void loop() {
  server.handleClient();
#ifdef ESP8266
  MDNS.update();
#endif
  if (apActive) dns.processNextRequest();
  handleWifi();
#ifdef DEV_SAT
  satLoop();
#elif defined(DEV_SPRECH)
  spLoop();
#elif defined(DEV_TUER)
  tuerLoop();
#elif defined(DEV_GAST)
  gastLoop();
#elif defined(DEV_DISPLAY)
  dispLoop();
#elif defined(DEV_IR)
  irLoop();
  alexaLoop();
#elif defined(DEV_TUYA)
  tbLoop();
#elif defined(DEV_BLE)
  bbLoop();
#elif defined(DEV_BWWP)
  bwLoop();
#else
  acLoop();
#endif
#ifdef HAS_DHT
  if (millis() - dhtAt > (dhtOk ? 30000UL : 5000UL) && millis() > 3000) {   // DHT22 braucht ~2 s nach dem Start
    dhtAt = millis();
    float t = dht.readTemperature(), h = dht.readHumidity();
    if (!isnan(t) && !isnan(h)) { dhtT = t; dhtH = h; dhtOk++; } else dhtFail++;
    mqDirty = wsDirty = true;
  }
#endif
  handleMqtt();
  wsrpc::loop();
  wsNtfLoop();
  handleUpdates();
  if (updPending) {
    updPending = false;
#ifdef DEV_DISPLAY
    dispUpdating();
#endif
#ifdef DEV_GAST
    gastUpdating();
#endif
#ifdef DEV_TUER
    tuerUpdating();
#endif
    String e = updInstall();
    if (e.length()) updErr = e;
#ifdef DEV_DISPLAY
    if (e.length()) dispUpdateFailed(e);
#endif
#ifdef DEV_GAST
    if (e.length()) gastUpdateFailed(e);
#endif
#ifdef DEV_TUER
    if (e.length()) tuerUpdateFailed(e);
#endif
  }
  if (rebootAt && (int32_t)(millis() - rebootAt) >= 0) ESP.restart();
  delay(2);
}
