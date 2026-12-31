// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#ifndef PAGURUS_LOADER   // Pagurus Loader wird separat gebaut (src/loader.cpp)
// Pagurus OS – Shelly-Gen2-kompatible Firmware fuer Shelly 1 / 1PM (ESP8266)
// RPC-API wie Gen2 (/rpc/Switch.Set, POST /rpc JSON-RPC), Webhooks, Gen1-Kompat-API,
// WLAN mit AP-Fallback (192.168.33.1), OTA, Energiezaehler, Uebertemperatur/-leistung.

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
#include <ESP8266HTTPUpdateServer.h>
#include <ESP8266HTTPClient.h>
#include <bearssl/bearssl_hash.h>
#include <ESP8266mDNS.h>
#include <WiFiClientSecureBearSSL.h>
#include <DNSServer.h>
#include <LittleFS.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <time.h>
#include <vector>
#include <eboot_command.h>
#include "device.h"
#include "netfallback.h"
#include "garp.h"                   // Gratuitous ARP jede Minute (Router finden das Geraet sonst evtl. nicht mehr)
#include "webui_gz.h"          // aus src/webui.h gepackt (esp32/gzip_ui.py vor dem Bauen)
#include "tasmota_import.h"
#include "mgos_import.h"
#if HAS_HT
#include "ht_stm.h"            // Shelly H&T Gen1: STM32-Koprozessor (Fuehler, Weck-Timer, Stromschalter)
#endif
#if HAS_ADDON
#include "addon_sensors.h"     // Fuehler am Add-on: DS18B20 (1-Wire) / DHT22
#endif
#if HAS_DIM
#include "stm_dimmer.h"
#endif
#if PM_ADE
#include "ade7953.h"
#endif
#if PM_CSE
#include "cse7766.h"           // Gosund SP112 (aeltere Ausfuehrung)
#endif
#if HAS_EM
#include "ade7880.h"           // Shelly 3EM: drei Phasen (em:0 / emdata:0 wie Shelly Pro 3EM)
#endif

// Debug-Ausgaben ueber UART0 – beim Dimmer gehoert die Schnittstelle dem STM32
#if SERIAL_BUSY
  #define LOGLN(x) do {} while (0)
  #define LOGF(...) do {} while (0)
#else
  #define LOGLN(x) Serial.println(x)
  #define LOGF(...) Serial.printf(__VA_ARGS__)
#endif

#ifndef FW_VERSION
#define FW_VERSION "1.8.7"
#endif

// Alexa lokal (WeMo-/Hue-Emulation) – nicht bei Rollladen, Messfirmware und RF Bridge
#define HAS_ALEXA (!IS_COVER && !IS_METER && !HAS_RF && !LITE && !NO_OUTPUT)
// Regeln im Geraet (src/rules.h) – nicht beim H&T (schlaeft fast immer)
#define HAS_RULES (!HAS_HT)
// JSON-RPC per WebSocket wie Gen2 (src/wsrpc.h) – nicht beim H&T (schlaeft fast immer)
#define HAS_WS (!HAS_HT)
#if HAS_WS
#if FLASH_1M
#define WS_NO_OUT                       // 1 MB: nur eingehend (Platz fuer Loader + Update)
#endif
#include "wsrpc.h"
bool wsDirty = false;                       // Zustand geaendert: NotifyStatus per WebSocket nachschieben
#endif

// ======================= Konfiguration =======================
struct Hook {
  int id = 0;
  int cid = 0;
  bool enable = true;
  String event, name;
  std::vector<String> urls;
  bool hasThr = false;
  float thr = 0;
  bool armed = true;
};

// Einstellungen je Ausgangskanal (Shelly 2.5: zwei, sonst einer)
struct ChCfg {
  String name;
  String initial = DEF_INITIAL;     // off | on | restore_last | match_input
  String inMode = DEF_IN_MODE;      // follow | flip | momentary | detached
  bool autoOn = false;  float autoOnDelay = 60;
  bool autoOff = false; float autoOffDelay = 60;
  float powerLimit = DEF_POWER_LIMIT;
};

#if HAS_ADDON
#define XS_MAX 3                   // DS18B20 am Add-on: bis zu 3 Fuehler (wie Shelly), temperature:100…102
struct XTemp {
  String addr;                     // 1-Wire-Adresse „40:255:…“ (DS18B20), leer = Platz frei
  String name;
  float offset = 0, thr = 0.5f;    // Korrektur und Meldeschwelle in °C
  float overThr = NAN, underThr = NAN;           // Temperatur-Automatik wie Gen1 (über/unter → Relais)
  String overAct = "none", underAct = "none";    // none | on | off
};
#endif

struct Cfg {
  String name;
  String ssid, pass;
  bool staticIp = false;
  bool roam = true;                // bei mehreren Access Points mit gleichem Namen den staerksten nehmen
  int roamRssi = -70;              // unter dieser Signalstaerke alle 5 min nach einem besseren AP suchen
  String ip, mask, gw, dns;
  String apPass;
  ChCfg ch[NCH];
  String inName;
  String inType = DEF_IN_TYPE;     // switch | button
  bool inInvert = false;
  String inFilter = DEF_IN_FILTER;          // ac = 50-Hz-Halbwellen ueberbruecken | dc = reiner Pegel
  String exName;                   // Add-on-Taster (input:100)
  String exType = "button";        // switch | button
  bool exInvert = false;
  bool exOutLow = false;           // Add-on-Ausgang invertiert (Leitung mit LOW freigeben)
  String exRelay = "none";         // none | momentary | flip | follow
#if HAS_ADDON
  String exMode = "auto";          // Add-on: auto (beim Start erkennen) | input (Taster) | ds18b20 | dht22
  XTemp xt[XS_MAX];
  String xhName; float xhOffset = 0, xhThr = 2;   // DHT22-Feuchte (humidity:100)
#endif
  float vCal = V_CAL_DEFAULT, iCal = I_CAL_DEFAULT;   // Plug S: Spannung/Strom
  float tempLimit = DEF_TEMP_LIMIT;
  float pwrCal = PWR_CAL_DEFAULT;  // Watt pro Hz am CF-Pin (eigene Datei /calib)
  float pwrCal1 = PWR_CAL_DEFAULT, iCal1 = I_CAL_DEFAULT;   // zweiter Kanal (Shelly 2.5)
  // Rollladen (cover:0)
  float cvMaxOpen = 60, cvMaxClose = 60;  // Hoechstfahrzeit in s
  float cvTOpen = 0, cvTClose = 0;        // kalibrierte Fahrzeiten (eigene Datei /cover), 0 = keine Positionssteuerung
  bool cvSwapIn = false, cvInvert = false;
  float cvIdleThr = 5, cvIdleConf = 0.5f; // Endlage: unter … W fuer … s
  bool cvObst = false; float cvObstThr = 1000, cvObstHold = 1; String cvObstAction = "stop";
  String calSrc = "default";       // default | reference | tasmota | manual
  bool led = true;
  float transition = HAS_DIM ? 1.0f : 0.5f;   // Licht: Ueberblendzeit in s
  // Dimmer
  String in2Name, in2Type = "button";     // SW2 (input:1)
  String emName;                          // Shelly 3EM: Name des Zaehlers (em:0)
  bool in2Invert = false;
  String in3Name, in3Type = "button";     // SW3 (input:2, Shelly i3)
  bool in3Invert = false;
  int dimMin = 0, dimMax = 100;           // range_map in %
  bool leadEdge = false;                  // Phasenanschnitt statt -abschnitt
  int stmFade = 3, btnFade = 3;           // STM-Glaettung 1..5, Dimmgeschwindigkeit Taster 1..5
  bool nightEn = false; int nightBri = 10;           // Nachtmodus: beim Einschalten im Zeitfenster feste Helligkeit
  String nightFrom = "22:00", nightTo = "06:00";
  bool ctInvert = false;           // Licht: Farbtemperatur-Kanal umkehren
  String authPass;
  String tz = "CET-1CEST,M3.5.0,M10.5.0/3";
  String sntp = "pool.ntp.org";
  // Auto-Update
  String updUrl = "https://raw.githubusercontent.com/riffos-dev/pagurus/main/update.json";
  String updToken;                 // optional: GitHub-Token fuer privates Repo
  String updMode = "check";        // off | check | install
  int updHour = 3;                 // taegliche Pruefung um diese Stunde
  // MQTT (Gen2-Format) – optional, fuer Pagurus Cloud, Home Assistant, Node-RED …
  bool mqEnable = false;
  String mqServer;                 // host:port
  String mqUser, mqPass;
  String mqClientId, mqPrefix;     // leer = Geraete-ID
  bool mqRpcNtf = true, mqStatusNtf = true;
  String alexa = "off";            // Alexa lokal: off | wemo | hue
#if HAS_HT
  // Shelly H&T: Weckabstand und Schwellen gehen beim Abschalten an den STM32
  int htPeriod = 3600;             // Weckabstand in s (0 = nur Taste und Schwellen)
  float htTThr = 1.0f;             // frueher aufwachen bei Temperatur-Aenderung um … °C (0 = aus)
  float htHThr = 5.0f;             // … bzw. Feuchte-Aenderung um … % (0 = aus)
  float htUnit = 52.5f;            // Sekunden je STM-Einheit (interner Oszillator, je Geraet etwas anders)
  int htAwake = 600;               // nach Tastendruck / Batteriewechsel so lange wach (s)
  int htMaxRun = 25;               // Meldung: spaetestens nach … s abschalten (WLAN + MQTT)
  float htTOff = 0, htHOff = 0;    // Korrektur Temperatur (°C) / Feuchte (%)
  String htTName, htHName;         // Namen temperature:0 / humidity:0
#endif
  std::vector<Hook> hooks;
  int nextHookId = 1;
  int hookRev = 0;
  int cfgRev = 0;
} cfg;

#if HAS_ADDON
uint8_t exKind = 0;                // aktiv: 0 Taster (input:100), 1 DS18B20, 2 DHT22
struct XSt { float tC = NAN, rep = NAN; uint8_t fails = 0; int8_t zone = 2; };   // zone 2 = noch keine Messung
XSt xst[XS_MAX];
float xhRh = NAN, xhRep = NAN; uint8_t xhFails = 0;
#endif

static const char* EVENTS[] = {
#if !NO_OUTPUT
  EV_ON, EV_OFF,
#endif
#if HAS_RF
  "rf.button", "rf.open", "rf.closed", "rf.unknown",
#elif !HAS_LIGHT && !NO_OUTPUT
  EV_OVERPOWER, EV_OVERTEMP,
#endif
#if IS_METER
  "switch.reset",
#endif
#if IS_COVER
  "cover.opening", "cover.closing", "cover.stopped", "cover.calibrating", "cover.calibration_failed", "cover.obstruction",
#endif
#if HAS_PM
  EV_PABOVE, EV_PBELOW,
#endif
#if HAS_INPUT || HAS_ADDON
  "input.toggle_on", "input.toggle_off",
  "input.button_down", "input.button_up", "input.button_push",
  "input.button_longpush", "input.button_doublepush",
#endif
#if HAS_ADDON
  "temperature.above", "temperature.below", "humidity.above", "humidity.below",   // Add-on-Fuehler, mit Schwelle
#endif
  "sys.boot"
};

static const char* METHODS[] = {
  "Shelly.GetDeviceInfo", "Shelly.GetStatus", "Shelly.GetConfig", "Shelly.ListMethods",
  "Shelly.Reboot", "Shelly.FactoryReset", "Shelly.SetAuth",
  "Shelly.CheckForUpdate", "Shelly.Update",
#if IS_COVER
  "Cover.Open", "Cover.Close", "Cover.Stop", "Cover.GoToPosition", "Cover.Calibrate",
  "Cover.GetStatus", "Cover.GetConfig", "Cover.SetConfig", "Cover.ResetCounters",
  "Switch.Calibrate",
#elif HAS_RF
  "RF.GetStatus", "RF.GetConfig", "RF.SetConfig", "RF.Send", "RF.Add", "RF.Update", "RF.Delete", "RF.Beep",
  "RF.ClearRecent", "RF.Capture",
  "Switch.Set", "Switch.Toggle", "Switch.GetStatus",
#elif HAS_DIM
  "Light.Set", "Light.Toggle", "Light.GetStatus", "Light.GetConfig", "Light.SetConfig",
  "Light.DimUp", "Light.DimDown", "Light.DimStop", "Light.ResetCounters", "Light.Calibrate", "Pagurus.Stm", "Pagurus.StmSend", "Light.CalibrateDimming",
#elif NO_OUTPUT && HAS_HT
  "Temperature.GetStatus", "Temperature.GetConfig", "Temperature.SetConfig",
  "Humidity.GetStatus", "Humidity.GetConfig", "Humidity.SetConfig", "DevicePower.GetStatus",
  "HT.GetStatus", "HT.GetConfig", "HT.SetConfig", "HT.Sleep", "HT.Stay", "HT.Stm",
#elif NO_OUTPUT
                                   // Shelly i3: nur Eingaenge
#else
  "Switch.Set", "Switch.Toggle", "Switch.GetStatus", "Switch.GetConfig", "Switch.SetConfig",
#if HAS_PM
  "Switch.ResetCounters", "Switch.Calibrate",
#endif
#endif
#if HAS_EM
  "EM.GetStatus", "EM.GetConfig", "EM.SetConfig", "EMData.GetStatus", "EMData.GetConfig", "EMData.ResetCounters",
  "Pagurus.EmCalib", "Pagurus.EmTotals", "Pagurus.Ade",
#endif
#if HAS_INPUT || HAS_ADDON
  "Input.GetStatus", "Input.GetConfig", "Input.SetConfig", "Input.Diag",
#endif
#if HAS_ADDON
  "SensorAddon.GetPeripherals", "SensorAddon.AddPeripheral", "SensorAddon.RemovePeripheral", "SensorAddon.OneWireScan",
  "SensorAddon.GetConfig", "SensorAddon.SetConfig",
  "Temperature.GetStatus", "Temperature.GetConfig", "Temperature.SetConfig",
  "Humidity.GetStatus", "Humidity.GetConfig", "Humidity.SetConfig",
#endif
  "Sys.GetStatus", "Sys.GetConfig", "Sys.SetConfig",
  "WiFi.GetStatus", "WiFi.GetConfig", "WiFi.SetConfig", "WiFi.Scan",
#if !LITE
  "Webhook.List", "Webhook.Create", "Webhook.Update", "Webhook.Delete",
  "Webhook.DeleteAll", "Webhook.ListSupported",
#endif
  "MQTT.GetStatus", "MQTT.GetConfig", "MQTT.SetConfig",
#if HAS_WS
  "Ws.GetStatus", "Ws.GetConfig", "Ws.SetConfig",
#endif
#if HAS_ALEXA
  "Alexa.GetStatus", "Alexa.GetConfig", "Alexa.SetConfig",
#endif
#if HAS_RULES
  "Rules.Begin", "Rules.Add", "Rules.Commit", "Rules.Clear", "Rules.GetStatus", "Rules.Get", "Rules.Run",
#endif
};

// ======================= Laufzeit =======================
ESP8266WebServer server(80);
ESP8266HTTPUpdateServer updater;
DNSServer dnsServer;

String devId, macStr;
bool apActive = false, wifiWasUp = false, mdnsUp = false, bootEventSent = false, pendingReconnect = false;
uint32_t wifiLostMs = 0, wifiUpMs = 0, rebootAt = 0, staTryMs = 0;
bool staOn = false;          // STA sucht gerade das Heim-WLAN (bei aktivem AP nur zeitweise)
// Access-Point-Wahl: bei mehreren APs mit gleichem Namen gezielt den staerksten (BSSID) verwenden
uint8_t apBssid[6]; int32_t apChan = 0; bool apTarget = false;
#if HAS_HT
struct HtRun {
  bool link = false;               // STM32 antwortet
  uint32_t ver = 0;
  htstm::Status st; bool have = false;
  bool session = false;            // Wachphase
  bool forceAp = false;            // Taste lang: Zugangspunkt
  uint32_t t0 = 0;                 // Verbindung zum STM freigegeben (millis)
  uint32_t sessEndMs = 0;          // Ende der Wachphase (0 = offen, z. B. ohne STM am USB-Adapter)
  uint32_t deadlineMs = 0;         // Meldung: spaetestens dann abschalten
  bool sent = false; uint32_t sentMs = 0;
  bool down = false; uint32_t downMs = 0;
  bool wifiRetry = false;          // letzter AP nicht erreichbar: frei verbinden
  bool sleepReq = false;           // HT.Sleep: gleich abschalten, Bedienung verlaengert nicht mehr
  uint32_t sessStartMs = 0;
  String why;                      // Grund fuer Wachphase bzw. Abschalten
} ht;
// Letzter Access Point (BSSID + Kanal): beim Melden ohne Suche direkt verbinden (spart 2 s je Aufwachen)
bool htApLoad() {
  File f = LittleFS.open("/htap", "r");
  if (!f) return false;
  uint8_t b[7]; bool ok = f.read(b, 7) == 7; f.close();
  if (!ok || !b[6] || b[6] > 14) return false;
  memcpy(apBssid, b, 6); apChan = b[6];
  return true;
}
void htApSave() {
  uint8_t b[7]; memcpy(b, WiFi.BSSID(), 6); b[6] = (uint8_t)WiFi.channel();
  File f = LittleFS.open("/htap", "r");
  if (f) { uint8_t o[7]; bool same = f.read(o, 7) == 7 && !memcmp(o, b, 7); f.close(); if (same) return; }
  f = LittleFS.open("/htap", "w");
  if (f) { f.write(b, 7); f.close(); }
}
void htStart(bool firstBoot);
void htSleep(const char* why);
void htActivity();
void htExtend(uint16_t s);
void htLoop();
#endif
uint32_t staStartMs = 0, lastRoamCheck = 0, roamCount = 0;
volatile bool roamPending = false;
bool safeMode = false;       // nach mehreren Abstuerzen in Folge: keine Uebernahme, AP sofort
// Erster Start: alle gefundenen WLAN-Zugangsdaten werden der Reihe nach probiert (sichtbare Netze zuerst)
std::vector<WifiCand> wifiCands;
NetFallback nf;              // Ersatz-IP bei DHCP-Ausfall (netfallback.h)
Garp garp;                   // Gratuitous ARP (garp.h)
size_t candIdx = 0;
bool candActive = false;
uint32_t candStartMs = 0;

// Laufzustand je Ausgangskanal: Relais/Licht, Timer, Messung
struct Chan {
  bool on = false;
  String src = "init";
  bool tAct = false, tTarget = false;            // Timer (toggle_after, Auto-An/Aus)
  uint32_t tStartMs = 0, tDurMs = 0;
  time_t tStartedAt = 0;
  float apower = 0, avolt = NAN, acurr = NAN, pf = NAN, freq = NAN;
  double energyWh = 0, energySavedWh = 0, minuteAccWh = 0;
  float byMinute[3] = {0, 0, 0};
  bool overpower = false;
};
Chan CH[NCH];

volatile bool inPulse = false;
volatile uint8_t inActiveLevel = HIGH;
uint32_t inLastActiveMs = 0, inCandMs = 0;
bool inState = false, inCand = false;
#if HAS_IN2
volatile bool in2Pulse = false;
volatile uint8_t in2ActiveLevel = HIGH;
uint32_t in2LastActiveMs = 0, in2CandMs = 0;
bool in2State = false, in2Cand = false;
#endif
#if HAS_IN3
volatile bool in3Pulse = false;
volatile uint8_t in3ActiveLevel = HIGH;
uint32_t in3LastActiveMs = 0, in3CandMs = 0;
bool in3State = false, in3Cand = false;
#endif
int bootEdges = 0;

volatile uint32_t cfLastUs = 0, cfSumUs = 0, cfCnt = 0;
volatile uint32_t cf1LastUs = 0, cf1SumUs = 0, cf1Cnt = 0;
volatile bool cf1Arm = false;
bool selVolt = true; uint32_t selSinceMs = 0;
uint32_t minuteStartMs = 0;
time_t minuteTs = 0;
float tempC = NAN;
bool overtemp = false;
uint32_t lastPmMs = 0, lastTempMs = 0, lastEnergySaveMs = 0;

std::vector<String> httpQueue;
bool resetWifiPending = false;
uint32_t pcycleClearAt = 6000;

// ======================= Hilfen =======================
static String jstr(JsonVariantConst v, const String& def) {
  return v.is<const char*>() ? String(v.as<const char*>()) : def;
}
static bool validTime() { return time(nullptr) > 1600000000; }
static float r1(float v) { return roundf(v * 10) / 10; }
static double r3(double v) { return round(v * 1000) / 1000; }

// ======================= Speichern / Laden =======================
// Kalibrierung liegt in eigener Datei und uebersteht Werkseinstellungen
void saveCal() {
  File f = LittleFS.open("/calib", "w");
  if (f) {
    f.print(cfg.pwrCal, 6); f.print('\n'); f.print(cfg.calSrc); f.print('\n');
    f.print(cfg.vCal, 6); f.print('\n'); f.print(cfg.iCal, 6);
#if NCH > 1
    f.print('\n'); f.print(cfg.pwrCal1, 6); f.print('\n'); f.print(cfg.iCal1, 6);
#endif
    f.close();
  }
}
void loadCal() {
  File f = LittleFS.open("/calib", "r");
  if (!f) return;
  float v = f.readStringUntil('\n').toFloat();
  String src = f.readStringUntil('\n'); src.trim();
  float vv = f.readStringUntil('\n').toFloat(), ii = f.readStringUntil('\n').toFloat();
#if NCH > 1
  float p1 = f.readStringUntil('\n').toFloat(), i1 = f.readStringUntil('\n').toFloat();
  if (p1 > 0.05f && p1 < 100.0f) cfg.pwrCal1 = p1;
  if (i1 > 0.0001f && i1 < 10) cfg.iCal1 = i1;
#endif
  f.close();
  if (vv > 0.001f && vv < 10) cfg.vCal = vv;
  if (ii > 0.0001f && ii < (PM_ADE || PM_CSE ? 10 : 1)) cfg.iCal = ii;
  if (v > 0.05f && v < 100.0f) { cfg.pwrCal = v; cfg.calSrc = src.length() ? src : "manual"; }
}

void saveCfg() {
  cfg.cfgRev++;
  JsonDocument d;
  d["name"] = cfg.name; d["ssid"] = cfg.ssid; d["pass"] = cfg.pass;
  d["roam"] = cfg.roam; d["roamthr"] = cfg.roamRssi;
  d["static"] = cfg.staticIp; d["ip"] = cfg.ip; d["mask"] = cfg.mask; d["gw"] = cfg.gw; d["dns"] = cfg.dns;
  { JsonObject f = d["fb"].to<JsonObject>(); f["m"] = nf.mode;
    f["ip"] = nf.fixed.ip; f["mask"] = nf.fixed.mask; f["gw"] = nf.fixed.gw; f["dns"] = nf.fixed.dns; }
  d["appass"] = cfg.apPass; d["swname"] = cfg.ch[0].name; d["inname"] = cfg.inName;
  d["initial"] = cfg.ch[0].initial; d["inmode"] = cfg.ch[0].inMode; d["intype"] = cfg.inType; d["ininv"] = cfg.inInvert; d["infilt"] = cfg.inFilter;
  d["exname"] = cfg.exName; d["extype"] = cfg.exType; d["exinv"] = cfg.exInvert; d["exout"] = cfg.exOutLow; d["exrel"] = cfg.exRelay;
#if HAS_ADDON
  d["exmode"] = cfg.exMode;
  { JsonArray a = d["xt"].to<JsonArray>();
    for (int i = 0; i < XS_MAX; i++) {
      const XTemp& x = cfg.xt[i]; JsonObject o = a.add<JsonObject>();
      o["a"] = x.addr; o["n"] = x.name; o["o"] = x.offset; o["r"] = x.thr;
      if (!isnan(x.overThr)) o["ot"] = x.overThr;
      if (!isnan(x.underThr)) o["ut"] = x.underThr;
      o["oa"] = x.overAct; o["ua"] = x.underAct;
    }
    JsonObject h = d["xh"].to<JsonObject>(); h["n"] = cfg.xhName; h["o"] = cfg.xhOffset; h["r"] = cfg.xhThr; }
#endif
  d["aon"] = cfg.ch[0].autoOn; d["aond"] = cfg.ch[0].autoOnDelay; d["aoff"] = cfg.ch[0].autoOff; d["aoffd"] = cfg.ch[0].autoOffDelay;
  for (int c = 1; c < NCH; c++) {            // weitere Kanaele: eigenes Objekt ch1, ch2 …
    JsonObject k = d[String("ch") + c].to<JsonObject>(); ChCfg& kc = cfg.ch[c];
    k["name"] = kc.name; k["initial"] = kc.initial; k["inmode"] = kc.inMode;
    k["aon"] = kc.autoOn; k["aond"] = kc.autoOnDelay; k["aoff"] = kc.autoOff; k["aoffd"] = kc.autoOffDelay; k["plim"] = kc.powerLimit;
  }
  d["plim"] = cfg.ch[0].powerLimit; d["tlim"] = cfg.tempLimit; d["led"] = cfg.led; d["trans"] = cfg.transition; d["ctinv"] = cfg.ctInvert;
  d["in2name"] = cfg.in2Name; d["in2type"] = cfg.in2Type; d["in2inv"] = cfg.in2Invert;
#if HAS_IN3
  d["in3name"] = cfg.in3Name; d["in3type"] = cfg.in3Type; d["in3inv"] = cfg.in3Invert;
#endif
#if HAS_EM
  d["emname"] = cfg.emName;
#endif
#if IS_COVER
  { JsonObject v = d["cv"].to<JsonObject>();
    v["mo"] = cfg.cvMaxOpen; v["mc"] = cfg.cvMaxClose; v["si"] = cfg.cvSwapIn; v["inv"] = cfg.cvInvert;
    v["it"] = cfg.cvIdleThr; v["ic"] = cfg.cvIdleConf; v["ob"] = cfg.cvObst; v["ot"] = cfg.cvObstThr; v["oh"] = cfg.cvObstHold; v["oa"] = cfg.cvObstAction; }
#endif
  d["dmin"] = cfg.dimMin; d["dmax"] = cfg.dimMax; d["lead"] = cfg.leadEdge; d["sfade"] = cfg.stmFade; d["bfade"] = cfg.btnFade;
  d["nen"] = cfg.nightEn; d["nbri"] = cfg.nightBri; d["nfrom"] = cfg.nightFrom; d["nto"] = cfg.nightTo;
  d["auth"] = cfg.authPass; d["tz"] = cfg.tz; d["sntp"] = cfg.sntp;
  d["uurl"] = cfg.updUrl; d["utok"] = cfg.updToken; d["umode"] = cfg.updMode; d["uhour"] = cfg.updHour;
  { JsonObject q = d["mq"].to<JsonObject>();
    q["en"] = cfg.mqEnable; q["srv"] = cfg.mqServer; q["u"] = cfg.mqUser; q["p"] = cfg.mqPass;
    q["cid"] = cfg.mqClientId; q["pre"] = cfg.mqPrefix; q["rn"] = cfg.mqRpcNtf; q["sn"] = cfg.mqStatusNtf; }
#if HAS_WS
  { JsonObject w = d["ws"].to<JsonObject>(); w["en"] = wsrpc::outEnable; w["srv"] = wsrpc::outServer; }
#endif
  d["alexa"] = cfg.alexa;
#if HAS_HT
  { JsonObject h = d["ht"].to<JsonObject>();
    h["per"] = cfg.htPeriod; h["tt"] = cfg.htTThr; h["ht"] = cfg.htHThr; h["unit"] = cfg.htUnit; h["awake"] = cfg.htAwake;
    h["max"] = cfg.htMaxRun; h["to"] = cfg.htTOff; h["ho"] = cfg.htHOff; h["tn"] = cfg.htTName; h["hn"] = cfg.htHName; }
#endif
  d["hnext"] = cfg.nextHookId; d["hrev"] = cfg.hookRev; d["rev"] = cfg.cfgRev;
  JsonArray ha = d["hooks"].to<JsonArray>();
  for (auto& h : cfg.hooks) {
    JsonObject o = ha.add<JsonObject>();
    o["id"] = h.id; o["cid"] = h.cid; o["en"] = h.enable; o["ev"] = h.event; o["name"] = h.name;
    JsonArray u = o["urls"].to<JsonArray>();
    for (auto& s : h.urls) u.add(s);
    if (h.hasThr) o["thr"] = h.thr;
  }
  File f = LittleFS.open("/config.json", "w");
  if (f) { serializeJson(d, f); f.close(); }
}

// Letzte DHCP-Adresse fuer die Ersatz-IP: eigene kleine Datei, geschrieben nur bei Aenderung
void nfLoadLease() {
  File f = LittleFS.open("/lease", "r");
  if (!f) return;
  nf.leaseSsid = f.readStringUntil('\n'); nf.leaseSsid.trim();
  nf.lease.ip = f.readStringUntil('\n').toInt(); nf.lease.mask = f.readStringUntil('\n').toInt();
  nf.lease.gw = f.readStringUntil('\n').toInt(); nf.lease.dns = f.readStringUntil('\n').toInt();
  f.close();
}
void nfSaveLease() {
  File f = LittleFS.open("/lease", "w");
  if (!f) return;
  f.printf("%s\n%u\n%u\n%u\n%u\n", nf.leaseSsid.c_str(), nf.lease.ip, nf.lease.mask, nf.lease.gw, nf.lease.dns);
  f.close();
}

void loadCfg() {
  File f = LittleFS.open("/config.json", "r");
  if (!f) return;
  JsonDocument d;
  DeserializationError e = deserializeJson(d, f);
  f.close();
  if (e) return;
  cfg.name = jstr(d["name"], cfg.name); cfg.ssid = jstr(d["ssid"], ""); cfg.pass = jstr(d["pass"], "");
  cfg.staticIp = d["static"] | false;
  cfg.roam = d["roam"] | true; cfg.roamRssi = d["roamthr"] | -70;
  cfg.ip = jstr(d["ip"], ""); cfg.mask = jstr(d["mask"], ""); cfg.gw = jstr(d["gw"], ""); cfg.dns = jstr(d["dns"], "");
  { JsonObjectConst f = d["fb"];
    nf.mode = jstr(f["m"], "last"); nf.fixed.ip = f["ip"] | 0U; nf.fixed.mask = f["mask"] | 0U; nf.fixed.gw = f["gw"] | 0U; nf.fixed.dns = f["dns"] | 0U; }
  cfg.apPass = jstr(d["appass"], ""); cfg.ch[0].name = jstr(d["swname"], ""); cfg.inName = jstr(d["inname"], "");
  cfg.ch[0].initial = jstr(d["initial"], cfg.ch[0].initial); cfg.ch[0].inMode = jstr(d["inmode"], cfg.ch[0].inMode);
  cfg.inType = jstr(d["intype"], cfg.inType); cfg.inInvert = d["ininv"] | false; cfg.inFilter = jstr(d["infilt"], cfg.inFilter);
  cfg.exName = jstr(d["exname"], ""); cfg.exType = jstr(d["extype"], cfg.exType);
  cfg.exInvert = d["exinv"] | false; cfg.exOutLow = d["exout"] | false; cfg.exRelay = jstr(d["exrel"], cfg.exRelay);
#if HAS_ADDON
  cfg.exMode = jstr(d["exmode"], "input");      // bis 1.31 war das Add-on immer Taster – so bleibt es
  { int i = 0;
    for (JsonObjectConst o : d["xt"].as<JsonArrayConst>()) {
      if (i >= XS_MAX) break;
      XTemp& x = cfg.xt[i++];
      x.addr = jstr(o["a"], ""); x.name = jstr(o["n"], ""); x.offset = o["o"] | 0.0f; x.thr = o["r"] | 0.5f;
      x.overThr = o["ot"].is<float>() ? o["ot"].as<float>() : NAN;
      x.underThr = o["ut"].is<float>() ? o["ut"].as<float>() : NAN;
      x.overAct = jstr(o["oa"], "none"); x.underAct = jstr(o["ua"], "none");
    }
    JsonObjectConst h = d["xh"]; cfg.xhName = jstr(h["n"], ""); cfg.xhOffset = h["o"] | 0.0f; cfg.xhThr = h["r"] | 2.0f; }
#endif
  cfg.ch[0].autoOn = d["aon"] | false; cfg.ch[0].autoOnDelay = d["aond"] | 60.0f;
  cfg.ch[0].autoOff = d["aoff"] | false; cfg.ch[0].autoOffDelay = d["aoffd"] | 60.0f;
  cfg.ch[0].powerLimit = d["plim"] | cfg.ch[0].powerLimit; cfg.tempLimit = d["tlim"] | cfg.tempLimit;
  for (int c = 1; c < NCH; c++) {
    JsonObjectConst k = d[String("ch") + c]; ChCfg& kc = cfg.ch[c];
    if (k.isNull()) continue;
    kc.name = jstr(k["name"], ""); kc.initial = jstr(k["initial"], kc.initial); kc.inMode = jstr(k["inmode"], kc.inMode);
    kc.autoOn = k["aon"] | false; kc.autoOnDelay = k["aond"] | 60.0f; kc.autoOff = k["aoff"] | false; kc.autoOffDelay = k["aoffd"] | 60.0f;
    kc.powerLimit = k["plim"] | kc.powerLimit;
  }
  cfg.led = d["led"] | true;
  cfg.transition = d["trans"] | cfg.transition; cfg.ctInvert = d["ctinv"] | false;
  // Uebernahme aus Version 1.0.0 (Faktor stand in config.json, Standard war falsch 12.53)
  float old = d["pcal"] | 0.0f;
  if (old > 0 && fabsf(old - 12.53f) > 0.001f && !LittleFS.exists("/calib")) { cfg.pwrCal = old; cfg.calSrc = "reference"; saveCal(); }
  cfg.in2Name = jstr(d["in2name"], ""); cfg.in2Type = jstr(d["in2type"], cfg.in2Type); cfg.in2Invert = d["in2inv"] | false;
#if HAS_IN3
  cfg.in3Name = jstr(d["in3name"], ""); cfg.in3Type = jstr(d["in3type"], cfg.in3Type); cfg.in3Invert = d["in3inv"] | false;
#endif
#if HAS_EM
  cfg.emName = jstr(d["emname"], "");
#endif
#if IS_COVER
  { JsonObjectConst v = d["cv"];
    cfg.cvMaxOpen = v["mo"] | 60.0f; cfg.cvMaxClose = v["mc"] | 60.0f; cfg.cvSwapIn = v["si"] | false; cfg.cvInvert = v["inv"] | false;
    cfg.cvIdleThr = v["it"] | 5.0f; cfg.cvIdleConf = v["ic"] | 0.5f; cfg.cvObst = v["ob"] | false;
    cfg.cvObstThr = v["ot"] | 1000.0f; cfg.cvObstHold = v["oh"] | 1.0f; cfg.cvObstAction = jstr(v["oa"], "stop"); }
#endif
  cfg.dimMin = d["dmin"] | 0; cfg.dimMax = d["dmax"] | 100; cfg.leadEdge = d["lead"] | false;
  cfg.stmFade = d["sfade"] | 3; cfg.btnFade = d["bfade"] | 3;
  cfg.nightEn = d["nen"] | false; cfg.nightBri = d["nbri"] | 10;
  cfg.nightFrom = jstr(d["nfrom"], "22:00"); cfg.nightTo = jstr(d["nto"], "06:00");
  cfg.authPass = jstr(d["auth"], ""); cfg.tz = jstr(d["tz"], cfg.tz); cfg.sntp = jstr(d["sntp"], cfg.sntp);
  cfg.updUrl = jstr(d["uurl"], cfg.updUrl); cfg.updToken = jstr(d["utok"], "");
  cfg.updUrl.replace("/oeltensack/pagurus-os/", "/riffos-dev/pagurus/");   // Repo umgezogen (GitHub leitet nur weiter)
  // Vor 1.22 eingerichtet: Adresse zeigt noch auf update/hermit-<variante>.json – auf die eigene Datei umstellen
  { int u = cfg.updUrl.indexOf("/update/hermit-");
    if (u >= 0) cfg.updUrl = cfg.updUrl.substring(0, u) + "/update/" DEV_VARIANT ".json"; }
  cfg.updMode = jstr(d["umode"], cfg.updMode); cfg.updHour = d["uhour"] | cfg.updHour;
  { JsonObjectConst q = d["mq"];
    cfg.mqEnable = q["en"] | false; cfg.mqServer = jstr(q["srv"], ""); cfg.mqUser = jstr(q["u"], ""); cfg.mqPass = jstr(q["p"], "");
    cfg.mqClientId = jstr(q["cid"], ""); cfg.mqPrefix = jstr(q["pre"], "");
    cfg.mqRpcNtf = q["rn"] | true; cfg.mqStatusNtf = q["sn"] | true; }
#if HAS_WS
  { JsonObjectConst w = d["ws"]; wsrpc::outEnable = w["en"] | false; wsrpc::outServer = jstr(w["srv"], ""); }
#endif
  cfg.alexa = jstr(d["alexa"], "off");
#if HAS_HT
  { JsonObjectConst h = d["ht"];
    cfg.htPeriod = h["per"] | cfg.htPeriod; cfg.htTThr = h["tt"] | cfg.htTThr; cfg.htHThr = h["ht"] | cfg.htHThr;
    cfg.htUnit = h["unit"] | cfg.htUnit; cfg.htAwake = h["awake"] | cfg.htAwake; cfg.htMaxRun = h["max"] | cfg.htMaxRun;
    cfg.htTOff = h["to"] | 0.0f; cfg.htHOff = h["ho"] | 0.0f; cfg.htTName = jstr(h["tn"], ""); cfg.htHName = jstr(h["hn"], ""); }
#endif
  cfg.nextHookId = d["hnext"] | 1; cfg.hookRev = d["hrev"] | 0; cfg.cfgRev = d["rev"] | 0;
  cfg.hooks.clear();
  for (JsonObjectConst o : d["hooks"].as<JsonArrayConst>()) {
    Hook h;
    h.id = o["id"] | 0; h.cid = o["cid"] | 0; h.enable = o["en"] | true; h.event = jstr(o["ev"], ""); h.name = jstr(o["name"], "");
    for (JsonVariantConst u : o["urls"].as<JsonArrayConst>()) h.urls.push_back(jstr(u, ""));
    if (o["thr"].is<float>()) { h.hasThr = true; h.thr = o["thr"]; }
    h.armed = (h.event != EV_PBELOW);
    cfg.hooks.push_back(h);
  }
}

// Energiezaehler: Kanal 0 in /energy, weitere in /energy1 …
static String energyFile(int c) { return c ? String("/energy") + c : String("/energy"); }
#if HAS_EM
double emSum(); void emSaveTotals();
#endif
void saveEnergy() {
#if HAS_PM
  for (int c = 0; c < NCH; c++) {
    File f = LittleFS.open(energyFile(c), "w");
    if (f) { f.print(CH[c].energyWh, 4); f.close(); CH[c].energySavedWh = CH[c].energyWh; }
  }
  lastEnergySaveMs = millis();
#endif
#if HAS_EM
  if (fabs(emSum() - em7880::savedSum) > 0.0005) emSaveTotals();
#endif
}
void loadEnergy() {
#if HAS_PM
  for (int c = 0; c < NCH; c++) {
    File f = LittleFS.open(energyFile(c), "r");
    if (f) { CH[c].energyWh = f.readString().toFloat(); CH[c].energySavedWh = CH[c].energyWh; f.close(); }
  }
#endif
}
#if HAS_EM
// Shelly 3EM: Zaehlerstaende je Phase (Wh Bezug/Einspeisung) in /emdata, Kalibrierung des ADE7880 in /em7880.
// Beide Dateien ueberstehen das Zuruecksetzen auf Werkseinstellungen.
double emSum() { double s = 0; for (int k = 0; k < 3; k++) s += em7880::ph[k].act + em7880::ph[k].ret; return s; }
void emSaveTotals() {
  File f = LittleFS.open("/emdata", "w");
  if (!f) return;
  for (int k = 0; k < 3; k++) { f.print(em7880::ph[k].act, 3); f.print('\n'); f.print(em7880::ph[k].ret, 3); f.print('\n'); }
  f.close();
  em7880::savedSum = emSum();
}
void emLoadTotals() {
  File f = LittleFS.open("/emdata", "r");
  if (!f) return;
  for (int k = 0; k < 3; k++) {
    em7880::ph[k].act = strtod(f.readStringUntil('\n').c_str(), nullptr);
    em7880::ph[k].ret = strtod(f.readStringUntil('\n').c_str(), nullptr);
  }
  f.close();
  em7880::savedSum = emSum();
}
void emSaveCal() {
  JsonDocument d;
  em7880::calToJson(d.to<JsonObject>(), em7880::cal);
  d["src"] = em7880::calSrc;
  File f = LittleFS.open("/em7880", "w");
  if (f) { serializeJson(d, f); f.close(); }
}
void emLoadCal() {
  File f = LittleFS.open("/em7880", "r");
  if (!f) return;
  JsonDocument d;
  if (!deserializeJson(d, f)) {
    em7880::Cal c;
    if (em7880::calFromJson(d.as<JsonVariantConst>(), c)) { em7880::cal = c; em7880::calSrc = jstr(d["src"], "manual"); }
  }
  f.close();
}
bool emStockFound = false;           // calib.dat beim ersten Start im Dateisystem der Original-Firmware gefunden
em7880::Cal emStockCal;
#endif

// Letzter Schaltzustand: ein Zeichen je Kanal ("1", "10" …)
void saveRelayState() {
  File f = LittleFS.open("/relay", "w");
  if (f) { for (int c = 0; c < NCH; c++) f.print(CH[c].on ? '1' : '0'); f.close(); }
}
bool loadRelayState(int c = 0) {
  File f = LittleFS.open("/relay", "r");
  if (!f) return false;
  String v = f.readString();
  f.close();
  return c < (int)v.length() && v[c] == '1';
}

// ======================= Ereignisse / Webhooks =======================
#if HAS_DIM
extern int lBri;
#endif
int h_cid_tmp = 0;
String expandUrl(String u, const String& ev) {
  u.replace("${event}", ev);
  u.replace("${cid}", String(h_cid_tmp));
  int hc = (h_cid_tmp >= 0 && h_cid_tmp < NCH) ? h_cid_tmp : 0;
  u.replace("${output}", CH[hc].on ? "true" : "false");
#if HAS_IN3
  u.replace("${input}", (h_cid_tmp == 2 ? in3State : h_cid_tmp == 1 ? in2State : inState) ? "true" : "false");
#elif HAS_IN2
  u.replace("${input}", (h_cid_tmp == 1 ? in2State : inState) ? "true" : "false");
#else
  u.replace("${input}", inState ? "true" : "false");
#endif
  u.replace("${id}", devId);
  u.replace("${name}", cfg.name);
  u.replace("${ip}", WiFi.localIP().toString());
  u.replace("${apower}", String(r1(CH[hc].apower), 1));
  u.replace("${aenergy}", String(CH[hc].energyWh, 3));
#if HAS_ADDON
  {                                          // Add-on-Fuehler: Aktion eines Fuehlers bzw. Geraet ohne eigene Temperatur
    float t = tempC;
    if (exKind && h_cid_tmp >= 100 && h_cid_tmp < 100 + XS_MAX) t = xst[h_cid_tmp - 100].tC;
    else if (exKind && !HAS_TEMP) t = xst[0].tC;
    u.replace("${tC}", isnan(t) ? String("null") : String(t, 1));
    u.replace("${rh}", isnan(xhRh) ? String("null") : String(xhRh, 1));
  }
#else
  u.replace("${tC}", isnan(tempC) ? String("null") : String(tempC, 1));
#endif
#if HAS_DIM
  u.replace("${brightness}", String(lBri));
#endif
  return u;
}

void fireHook(const Hook& h, const String& ev) {
  h_cid_tmp = h.cid;
  for (auto& u : h.urls)
    if (httpQueue.size() < 12) httpQueue.push_back(expandUrl(u, ev));
}

void mqttEvent(const String& ev, int cid);
#if HAS_RULES
void rulesEvent(const String& ev, int cid);
void rulesInfo(JsonObject o);
extern String rlRev;
#endif
void fireEvent(const String& ev, int cid = 0) {
  mqttEvent(ev, cid);
#if HAS_RULES
  rulesEvent(ev, cid);                      // Regeln im Geraet (Ausfuehrung in rulesLoop)
#endif
#if !LITE
  for (auto& h : cfg.hooks)
    if (h.enable && h.event == ev && h.cid == cid) fireHook(h, ev);
#endif
}

void processQueue() {
  if (httpQueue.empty() || WiFi.status() != WL_CONNECTED) return;
  String url = httpQueue.front();
  httpQueue.erase(httpQueue.begin());
  HTTPClient http;
  http.setTimeout(3000);
  if (url.startsWith("https://")) {
    BearSSL::WiFiClientSecure sc;
    sc.setInsecure();
    sc.setBufferSizes(1024, 512);
    if (http.begin(sc, url)) { http.GET(); http.end(); }
  } else {
    WiFiClient wc;
    if (http.begin(wc, url)) { http.GET(); http.end(); }
  }
}

// ======================= Nachtmodus (Duo, RGBW2, Dimmer 2) =======================
#if HAS_LIGHT || HAS_DIM
// Wie Shelly night_mode: beim Einschalten im Zeitfenster feste Helligkeit. Die Tageshelligkeit bleibt
// gespeichert und gilt beim naechsten Einschalten ausserhalb des Fensters wieder.
// Wer beim Einschalten selbst eine Helligkeit angibt oder spaeter dimmt, bekommt diese.
static int hhmm(const String& s) { int c = s.indexOf(':'); return s.toInt() * 60 + (c > 0 ? s.substring(c + 1).toInt() : 0); }
bool nightActive() {
  if (!cfg.nightEn || !validTime()) return false;
  time_t t = time(nullptr); struct tm lt; localtime_r(&t, &lt);
  int n = lt.tm_hour * 60 + lt.tm_min, a = hhmm(cfg.nightFrom), b = hhmm(cfg.nightTo);
  return a <= b ? (n >= a && n < b) : (n >= a || n < b);
}
#endif

// ======================= Licht (Duo, RGBW2) =======================
#if HAS_LIGHT
int lBri = 100, lCt = 4000;                  // Sollwerte (Helligkeit %, Farbtemperatur K)
#if IS_RGBW
int lRgb[3] = {255, 255, 255}, lWhite = 0;   // Farbe 0..255, Weisskanal 0..255
float curCh[4] = {0, 0, 0, 0}, fromCh[4] = {0, 0, 0, 0}, toCh[4] = {0, 0, 0, 0};   // PWM-Anteile 0..1
#endif
float curBri = 0, curCt = 4000, fromBri = 0, fromCt = 4000, toBri = 0, toCt = 4000;
uint32_t fadeStart = 0, fadeMs = 0, lightSaveAt = 0;
float nextTransition = -1;                   // einmalige Ueberblendzeit (CCT.Set/RGBW.Set transition_duration)
bool nightOn = false, briGiven = false; int dayBri = 100;   // Nachtmodus

static float gammaPwm(float v) {             // 0..1 -> 0..1023 mit Gamma 2.2, kleinster Wert sichtbar
  if (v <= 0) return 0;
  float d = 1023.0f * powf(v > 1 ? 1 : v, 2.2f);
  return d < 3 ? 3 : d;
}

#if IS_RGBW
static const uint8_t PWM_PINS[4] = {PIN_PWM_R, PIN_PWM_G, PIN_PWM_B, PIN_PWM_W};
void lightWrite() {
  for (int i = 0; i < 4; i++) analogWrite(PWM_PINS[i], (int)(gammaPwm(curCh[i]) + 0.5f));
}
static void rgbwTargets(float* t) {          // Zielanteile je Kanal aus Ein/Aus, Helligkeit, Farbe, Weiss
  float b = CH[0].on ? lBri / 100.0f : 0;
  for (int i = 0; i < 3; i++) t[i] = b * lRgb[i] / 255.0f;
  t[3] = b * lWhite / 255.0f;
}
void lightUpdate() {
  briGiven = false;
  fromBri = curBri; toBri = CH[0].on ? lBri : 0;
  for (int i = 0; i < 4; i++) fromCh[i] = curCh[i];
  rgbwTargets(toCh);
  float t = nextTransition >= 0 ? nextTransition : cfg.transition;
  nextTransition = -1;
  fadeMs = (uint32_t)(t * 1000); fadeStart = millis();
  if (!fadeMs) { curBri = toBri; for (int i = 0; i < 4; i++) curCh[i] = toCh[i]; lightWrite(); }
}
void saveLight() {
  File f = LittleFS.open("/light", "w");
  if (f) { f.printf("%d %d %d %d %d", nightOn ? dayBri : lBri, lRgb[0], lRgb[1], lRgb[2], lWhite); f.close(); }
}
void loadLight() {
  File f = LittleFS.open("/light", "r");
  if (!f) return;
  int b = f.parseInt(), r = f.parseInt(), g = f.parseInt(), bl = f.parseInt(), w = f.parseInt();
  f.close();
  if (b >= 1 && b <= 100) lBri = b;
  if (r >= 0 && r <= 255 && g >= 0 && g <= 255 && bl >= 0 && bl <= 255) { lRgb[0] = r; lRgb[1] = g; lRgb[2] = bl; }
  if (w >= 0 && w <= 255) lWhite = w;
}
void handleLight() {
  if (fadeMs) {
    float k = (millis() - fadeStart) / (float)fadeMs;
    if (k >= 1) { k = 1; fadeMs = 0; }
    curBri = fromBri + (toBri - fromBri) * k;
    for (int i = 0; i < 4; i++) curCh[i] = fromCh[i] + (toCh[i] - fromCh[i]) * k;
    lightWrite();
  }
  if (lightSaveAt && (int32_t)(millis() - lightSaveAt) >= 0) { lightSaveAt = 0; saveLight(); }
}
// Werte setzen (ohne Ein/Aus): Helligkeit %, Farbe (r/g/b < 0 = unveraendert), Weiss 0..255
void lightSetRgbw(int bri, int r, int g, int b, int w) {
  if (bri >= 0) { briGiven = true; nightOn = false; lBri = bri < 1 ? 1 : (bri > 100 ? 100 : bri); }
  if (r >= 0) lRgb[0] = r > 255 ? 255 : r;
  if (g >= 0) lRgb[1] = g > 255 ? 255 : g;
  if (b >= 0) lRgb[2] = b > 255 ? 255 : b;
  if (w >= 0) lWhite = w > 255 ? 255 : w;
  lightSaveAt = millis() + 5000;
}
void lightSet(int bri, int) { lightSetRgbw(bri, -1, -1, -1, -1); }   // fuer Alexa (nur Helligkeit)
#else
void lightWrite() {
  // Helligkeit (Gamma) auf Kalt- und Warmkanal verteilen; Summe = Gesamthelligkeit
  float d = gammaPwm(curBri / 100.0f);
  float warm = (6500.0f - curCt) / 3800.0f;
  if (warm < 0) warm = 0;
  if (warm > 1) warm = 1;
  if (cfg.ctInvert) warm = 1 - warm;
  analogWrite(PIN_PWM_WARM, (int)(d * warm + 0.5f));
  analogWrite(PIN_PWM_COLD, (int)(d * (1 - warm) + 0.5f));
}

void lightUpdate() {                          // neues Ziel aus relayOn/lBri/lCt, sanft ueberblenden
  briGiven = false;
  fromBri = curBri; fromCt = curCt;
  toBri = CH[0].on ? lBri : 0; toCt = lCt;
  float t = nextTransition >= 0 ? nextTransition : cfg.transition;
  nextTransition = -1;
  fadeMs = (uint32_t)(t * 1000); fadeStart = millis();
  if (!fadeMs) { curBri = toBri; curCt = toCt; lightWrite(); }
}

void saveLight() {
  File f = LittleFS.open("/light", "w");
  if (f) { f.printf("%d %d", nightOn ? dayBri : lBri, lCt); f.close(); }
}
void loadLight() {
  File f = LittleFS.open("/light", "r");
  if (!f) return;
  int b = f.parseInt(), c = f.parseInt();
  f.close();
  if (b >= 1 && b <= 100) lBri = b;
  if (c >= 2700 && c <= 6500) lCt = c;
  curCt = fromCt = toCt = lCt;
}

void handleLight() {
  if (fadeMs) {
    float k = (millis() - fadeStart) / (float)fadeMs;
    if (k >= 1) { k = 1; fadeMs = 0; }
    curBri = fromBri + (toBri - fromBri) * k;
    curCt = fromCt + (toCt - fromCt) * k;
    lightWrite();
  }
  if (lightSaveAt && (int32_t)(millis() - lightSaveAt) >= 0) { lightSaveAt = 0; saveLight(); }
}

// Werte setzen (ohne Ein/Aus); speichert verzoegert, um den Flash zu schonen
void lightSet(int bri, int ct) {
  if (bri >= 0) { briGiven = true; nightOn = false; lBri = bri < 1 ? 1 : (bri > 100 ? 100 : bri); }
  if (ct >= 0) lCt = ct < 2700 ? 2700 : (ct > 6500 ? 6500 : ct);
  lightSaveAt = millis() + 5000;
}
#endif

void nightTurnOn() {                          // beim Einschalten (aus -> an), vor lightUpdate()
  if (briGiven) { nightOn = false; return; }
  if (nightActive()) { if (!nightOn) dayBri = lBri; lBri = cfg.nightBri; nightOn = true; }
  else if (nightOn) { lBri = dayBri; nightOn = false; }
}

// Bei Lampen ohne Taster: WLAN-Reset durch 5x schnelles Aus/Ein am Wandschalter
void powerCycleCheck() {
#if HAS_INPUT
  return;                                     // Geraete mit Eingang: Reset ueber den Eingang
#endif
  // Nur echte Stromunterbrechungen zaehlen (nicht Neustart nach Update, Absturz, Watchdog)
  if (ESP.getResetInfoPtr()->reason != REASON_DEFAULT_RST) { LittleFS.remove("/pcycle"); return; }
  int n = 0;
  File f = LittleFS.open("/pcycle", "r");
  if (f) { n = f.parseInt(); f.close(); }
  n++;
  if (n >= 5) { LittleFS.remove("/pcycle"); resetWifiPending = true; return; }
  f = LittleFS.open("/pcycle", "w");
  if (f) { f.print(n); f.close(); }
}
#elif HAS_DIM
// ======================= Dimmer (Shelly Dimmer 2) =======================
// Helligkeit 1..100 % wird ueber range_map [min,max] auf 0..1000 des STM32 abgebildet.
// Ueberblenden und Dimmen per Taster rechnet der ESP und schickt die Zwischenwerte (max. alle 30 ms).
StmDimmer<HardwareSerial> stmd;
int lBri = 50;                               // Sollhelligkeit in %
bool nightOn = false, briGiven = false; int dayBri = 50;   // Nachtmodus
float curBri = 0, fromBri = 0, toBri = 0;
uint32_t fadeStart = 0, fadeMs = 0, lightSaveAt = 0, lastHwMs = 0;
uint16_t lastHw = 0xFFFF;
float nextTransition = -1;
int8_t rampDir = 0; float rampBri = 0; uint32_t rampLastMs = 0; float rampRate = 25;

static uint32_t msClock() { return millis(); }
static void msPause(uint32_t ms) { delay(ms); }
static void stmReset() {
  digitalWrite(PIN_STM_BOOT0, LOW);
  digitalWrite(PIN_STM_NRST, LOW);
  delay(50);
  while (Serial.available()) Serial.read();
  digitalWrite(PIN_STM_NRST, HIGH);
  delay(50);
}

uint16_t dimHw(float pct) {
  if (pct <= 0) return 0;
  float lo = cfg.dimMin * 10.0f, hi = cfg.dimMax * 10.0f;
  float v = lo + (hi - lo) * (pct > 100 ? 100 : pct) / 100.0f;
  if (v < 1) v = 1;
  return (uint16_t)(v > 1000 ? 1000 : v + 0.5f);
}
float dimPct(uint16_t hw) {                  // Umkehrung fuer die Uebernahme nach Neustart
  if (!hw) return 0;
  float lo = cfg.dimMin * 10.0f, hi = cfg.dimMax * 10.0f;
  float p = hi > lo ? (hw - lo) * 100.0f / (hi - lo) : 100;
  return p < 1 ? 1 : (p > 100 ? 100 : p);
}

extern bool dcalRun;
void dimWrite(bool force) {
  if (dcalRun) return;
  uint16_t v = dimHw(curBri);
  if (v == lastHw) return;
  if (!force && millis() - lastHwMs < 30) return;
  lastHw = v; lastHwMs = millis();
  stmd.setBrightness(v);
}

void lightUpdate() {                          // neues Ziel aus relayOn/lBri, sanft ueberblenden
  briGiven = false;
  rampDir = 0;
  fromBri = curBri;
  toBri = CH[0].on ? lBri : 0;
  float t = nextTransition >= 0 ? nextTransition : cfg.transition;
  nextTransition = -1;
  fadeMs = (uint32_t)(t * 1000); fadeStart = millis();
  if (!fadeMs) { curBri = toBri; dimWrite(true); }
}

void nightTurnOn() {                          // beim Einschalten (aus -> an), vor lightUpdate()
  if (briGiven) { nightOn = false; return; }
  if (nightActive()) { if (!nightOn) dayBri = lBri; lBri = cfg.nightBri; nightOn = true; }
  else if (nightOn) { lBri = dayBri; nightOn = false; }
}

void saveLight() {
  File f = LittleFS.open("/dim", "w");
  if (f) { f.print(nightOn ? dayBri : lBri); f.close(); }
}
void loadLight() {
  File f = LittleFS.open("/dim", "r");
  if (!f) return;
  int b = f.parseInt();
  f.close();
  if (b >= 1 && b <= 100) lBri = b;
}

void lightSet(int bri) {
  if (bri >= 0) { briGiven = true; nightOn = false; }
  if (bri >= 0) lBri = bri < 1 ? 1 : (bri > 100 ? 100 : bri);
  lightSaveAt = millis() + 5000;
}

// Dauerdimmen (Taster gehalten bzw. Light.DimUp/DimDown), dir +1/-1
void rampBegin(int8_t dir, float ratePct) {
  fadeMs = 0;
  rampBri = CH[0].on ? (curBri > 0 ? curBri : lBri) : 1;
  rampDir = dir; rampRate = ratePct; rampLastMs = millis();
}
void rampStop() {
  if (!rampDir) return;
  rampDir = 0;
  nightOn = false;
  lBri = (int)lroundf(rampBri);
  if (lBri < 1) lBri = 1;
  toBri = curBri = lBri;
  dimWrite(true);
  lightSaveAt = millis() + 3000;
}

// ---- Einmessen (wie Original-Shelly "Calibrate") ----
// Misst die Leistung der Lampe ueber die Helligkeit und schickt dem STM32 eine Tabelle (0x30/0x31), damit
// die Helligkeit zur Leistung passt (gleichmaessiges Dimmen, kein toter Bereich unten).
// Ablauf nach Shelly: 100 % -> 5 s -> Mittel aus 16 Messungen = Volllast; 0 % -> 5 s; dann in 0,5-%-Schritten
// je 0,8 s warten + 8 Messungen, bis die Volllast erreicht ist (max. 99 Punkte).
struct DimCal { uint8_t st = 0; uint32_t t = 0, lastPolls = 0; int n = 0, want = 0; float sum = 0, fullW = 0, thr = 0;
                uint16_t b = 0; int cnt = 0, progress = 0; String err; } dcal;
bool dcalRun = false;
uint16_t (*dcalTab)[2] = nullptr;               // Messpunkte nur waehrend des Einmessens im RAM

bool dimCalRead(uint8_t part, uint8_t* t) {     // 200 Byte (50 Paare, little endian) fuer 0x30/0x31
  File f = LittleFS.open("/dimcal", "r");
  bool ok = f && f.size() == 400 && f.seek(part * 200) && f.read(t, 200) == 200;
  if (f) f.close();
  return ok;
}
void dimCalLoad() {
  File f = LittleFS.open("/dimcal", "r");
  stmd.calValid = f && f.size() == 400;
  if (f) f.close();
  stmd.calRead = dimCalRead;
}
void dimCalEnd(const String& err) {
  dcalRun = false; dcal.st = 0; dcal.err = err;
  if (dcalTab) { free(dcalTab); dcalTab = nullptr; }
  stmd.pollIv = 1000;
  dimCalLoad();                                 // gespeicherte (neue oder alte) Tabelle
  stmd.sendSettings(msPause);
  lastHw = 0xFFFF; dimWrite(true);              // vorige Helligkeit wiederherstellen
}
String dimCalStart() {
  if (dcalRun) return "Einmessen läuft schon";
  if (!stmd.online || stmd.proto != stmd.STOCK) return "Einmessen nur mit Original-STM32-Firmware und erreichbarem STM32";
  dcalTab = (uint16_t(*)[2])malloc(400);
  if (!dcalTab) return "Zu wenig RAM";
  dcal = DimCal(); dcalRun = true; dcal.st = 1;
  stmd.calValid = false; stmd.sendSettings(msPause);      // ohne Tabelle messen (linear)
  stmd.pollIv = 200;
  stmd.setBrightness(1000); dcal.t = millis();
  return "";
}
static void dcalAvg(int want) { dcal.want = want; dcal.n = 0; dcal.sum = 0; dcal.lastPolls = stmd.polls; }
void dimCalLoop() {
  uint32_t now = millis();
  if (!stmd.online) { dimCalEnd("STM32 antwortet nicht"); return; }
  if (dcal.want && stmd.polls != dcal.lastPolls) { dcal.lastPolls = stmd.polls; dcal.sum += stmd.pW; dcal.n++; }
  bool avgDone = dcal.want && dcal.n >= dcal.want;
  float avg = avgDone ? dcal.sum / dcal.n : 0;
  switch (dcal.st) {
    case 1: if (now - dcal.t >= 5000) { dcalAvg(16); dcal.st = 2; } break;
    case 2:
      if (!avgDone) break;
      dcal.want = 0; dcal.fullW = avg;
      if (avg <= 1.0f) { dimCalEnd("Keine Last erkannt (unter 1 W bei 100 %)"); return; }
      dcal.thr = avg / 100.0f < 0.3f ? 0.3f : 0;
      stmd.setBrightness(0); dcal.t = now; dcal.st = 3; break;
    case 3: if (now - dcal.t >= 5000) { dcal.b = 0; dcal.cnt = 0; dcal.st = 4; } break;
    case 4: stmd.setBrightness(dcal.b); dcal.t = now; dcal.st = 5; break;
    case 5: if (now - dcal.t >= 800) { dcalAvg(8); dcal.st = 6; } break;
    case 6: {
      if (!avgDone) break;
      dcal.want = 0;
      if (avg >= dcal.cnt * dcal.thr) { uint16_t v = (uint16_t)(1000.0f / dcal.fullW * avg); dcalTab[dcal.cnt][0] = dcal.b; dcalTab[dcal.cnt][1] = v > 1000 ? 1000 : v; dcal.cnt++; }
      int pr = (int)(avg * 100.0f / dcal.fullW); if (pr > dcal.progress) dcal.progress = pr > 99 ? 99 : pr;
      dcal.b += 5;
      if (avg >= dcal.fullW || dcal.cnt >= 99 || dcal.b > 1000) {
        for (int i = dcal.cnt; i < 100; i++) { dcalTab[i][0] = 2000; dcalTab[i][1] = 2000; }
        File f = LittleFS.open("/dimcal", "w");   // ESP8266 ist little endian = Format fuer den STM32
        if (f) { f.write((const uint8_t*)dcalTab, 400); f.close(); }
        dcal.progress = 100;
        dimCalEnd("");
        return;
      }
      dcal.st = 4; break;
    }
  }
}

void handleLight() {
  stmd.tick(true, stmReset, msPause);
  uint32_t now = millis();
  if (dcalRun) { dimCalLoop(); return; }        // waehrend des Einmessens keine Helligkeitsbefehle
  if (rampDir) {
    float dt = (now - rampLastMs) / 1000.0f; rampLastMs = now;
    rampBri += rampDir * rampRate * dt;
    bool end = (rampDir > 0 && rampBri >= 100) || (rampDir < 0 && rampBri <= 1);
    if (rampBri >= 100) rampBri = 100;
    if (rampBri <= 1) rampBri = 1;
    curBri = toBri = rampBri;
    if (end) rampStop(); else dimWrite(false);
  } else if (fadeMs) {
    float k = (now - fadeStart) / (float)fadeMs;
    if (k >= 1) { k = 1; fadeMs = 0; }
    curBri = fromBri + (toBri - fromBri) * k;
    dimWrite(fadeMs == 0);
  } else dimWrite(true);                      // ausstehenden Endwert sicher senden
  if (lightSaveAt && (int32_t)(now - lightSaveAt) >= 0) { lightSaveAt = 0; saveLight(); }
}
#else
void handleLight() {}
#endif

// ======================= Relais =======================
void updateLed();

// Messfirmware: Abschaltung bleibt gespeichert (/trip), bis am Geraet quittiert wird
void setTrip(bool t) {
#if IS_METER
  if (t) { File f = LittleFS.open("/trip", "w"); if (f) { f.print(overtemp ? "overtemp" : "overpower"); f.close(); } }
  else LittleFS.remove("/trip");
#endif
}

#if HAS_RELAY
#ifdef PIN_RELAY2
static const uint8_t RELAY_PIN[NCH] = {PIN_RELAY, PIN_RELAY2};
#else
static const uint8_t RELAY_PIN[NCH] = {PIN_RELAY};
#endif
#endif

bool setRelayC(int c, bool on, const String& src, float toggleAfter = -1) {
  if (c < 0 || c >= NCH) return false;
  if (on && overtemp) return false;
#if IS_METER
  // nur Start, Hand-Reset und Schutzabschaltung duerfen das Relais bewegen
  if (!(src == "init" || src == "reset" || src == "overpower" || src == "overtemp")) return false;
  toggleAfter = 0;
#endif
  Chan& k = CH[c];
  ChCfg& kc = cfg.ch[c];
  bool was = k.on;
  k.on = on;
  k.src = src;
#if HAS_RELAY
  digitalWrite(RELAY_PIN[c], (on != (bool)((RELAY_INV_MASK >> c) & 1)) ? HIGH : LOW);
#endif
#if HAS_DIM || HAS_LIGHT
  if (on && !was) nightTurnOn();
#endif
#if HAS_LIGHT || HAS_DIM
  lightUpdate();
#endif
  if (on) k.overpower = false;
  k.tAct = false;
  float ta = toggleAfter;
  if (ta < 0) {
    if (on && kc.autoOff) ta = kc.autoOffDelay;
    else if (!on && kc.autoOn) ta = kc.autoOnDelay;
    else ta = 0;
  }
  if (ta > 0) {
    k.tAct = true; k.tTarget = !on;
    k.tStartMs = millis(); k.tDurMs = (uint32_t)(ta * 1000);
    k.tStartedAt = time(nullptr);
  }
  if (on && src == "reset") setTrip(false);
  if (was != on) {
    if (kc.initial == "restore_last") saveRelayState();
    fireEvent(on ? EV_ON : EV_OFF, c);
  }
  updateLed();
  return true;
}
bool setRelay(bool on, const String& src, float toggleAfter = -1) { return setRelayC(0, on, src, toggleAfter); }

void handleTimer() {
  for (int c = 0; c < NCH; c++)
    if (CH[c].tAct && millis() - CH[c].tStartMs >= CH[c].tDurMs) {
      CH[c].tAct = false;
      setRelayC(c, CH[c].tTarget, "timer");
    }
}

static bool anyOn() { for (int c = 0; c < NCH; c++) if (CH[c].on) return true; return false; }

void updateLed() {
#if HAS_LED
  if (apActive) return;
  digitalWrite(PIN_LED, (cfg.led && anyOn()) ? LED_ON_LEVEL : LED_OFF_LEVEL);
#endif
}


// ======================= Rollladen (Shelly 2.5, cover:0) =======================
// Relais 1 = auf, Relais 2 = zu (tauschbar). Nie beide zugleich; beim Richtungswechsel 0,5 s Pause.
// Endlagen: Motor schaltet ab -> Leistung faellt unter idle_power_thr. Position ueber Fahrzeit (nach Kalibrierung).
#if IS_COVER
enum CvState : uint8_t { CV_STOPPED, CV_OPENING, CV_CLOSING, CV_OPEN, CV_CLOSED, CV_CALIBRATING };
const char* CV_NAMES[] = {"stopped", "opening", "closing", "open", "closed", "calibrating"};
CvState cvState = CV_STOPPED;
String cvSrc = "init";
int8_t cvDir = 0, cvLastDir = 0;            // +1 auf, -1 zu
float cvPos = NAN, cvStartPos = NAN, cvTarget = NAN;
uint32_t cvStartMs = 0, cvMaxMs = 0, cvIdleMs = 0, cvPendMs = 0;
int8_t cvPendDir = 0; float cvPendTarget = NAN; String cvPendSrc;
time_t cvStartedAt = 0;
bool cvObstructed = false, cvOverpower = false, cvSeenPw = false;
bool pmOk();
// Kalibrierfahrt: 1 = zu bis Endlage, 2 = auf (Zeit messen), 3 = zu (Zeit messen)
uint8_t cvCal = 0; float cvCalOpen = 0, cvCalClose = 0;

bool coverMoving() { return cvDir != 0; }
float coverPower() { return CH[0].apower + CH[1].apower; }

void cvSave() {
  File f = LittleFS.open("/cover", "w");
  if (f) { f.printf("%.2f %.2f %.1f %d", cfg.cvTOpen, cfg.cvTClose, isnan(cvPos) ? -1.0f : cvPos, (int)cvLastDir); f.close(); }
}
void cvLoad() {
  File f = LittleFS.open("/cover", "r");
  if (!f) return;
  float to = f.parseFloat(), tc = f.parseFloat(), p = f.parseFloat(); int ld = f.parseInt();
  f.close();
  if (to > 0.5f && to < 600) cfg.cvTOpen = to;
  if (tc > 0.5f && tc < 600) cfg.cvTClose = tc;
  if (cfg.cvTOpen > 0 && cfg.cvTClose > 0 && p >= 0 && p <= 100) cvPos = p;
  cvLastDir = ld > 0 ? 1 : (ld < 0 ? -1 : 0);
}
bool cvPosControl() { return cfg.cvTOpen > 0 && cfg.cvTClose > 0; }

void cvRelays(int8_t dir) {
  uint8_t pOpen = RELAY_PIN[cfg.cvInvert ? 1 : 0], pClose = RELAY_PIN[cfg.cvInvert ? 0 : 1];
  // erst abschalten, dann einschalten – nie beide an
  if (dir <= 0) digitalWrite(pOpen, LOW);
  if (dir >= 0) digitalWrite(pClose, LOW);
  if (dir > 0) digitalWrite(pOpen, HIGH);
  if (dir < 0) digitalWrite(pClose, HIGH);
  CH[cfg.cvInvert ? 1 : 0].on = dir > 0;
  CH[cfg.cvInvert ? 0 : 1].on = dir < 0;
  updateLed();
}

// aktuelle Position waehrend der Fahrt
float cvLivePos() {
  if (!cvDir || isnan(cvStartPos) || !cvPosControl()) return cvPos;
  float t = (millis() - cvStartMs) / 1000.0f;
  float full = cvDir > 0 ? cfg.cvTOpen : cfg.cvTClose;
  float p = cvStartPos + cvDir * t / full * 100.0f;
  return p < 0 ? 0 : (p > 100 ? 100 : p);
}

void cvEvent(const char* ev) { fireEvent(String("cover.") + ev, 0); }

void coverStop(const String& src) {
  cvPendDir = 0;
  if (!cvDir) { cvRelays(0); return; }
  float p = cvLivePos();
  cvRelays(0);
  cvDir = 0; cvSrc = src; cvTarget = NAN;
  if (cvCal) { cvCal = 0; }                  // Kalibrierung abgebrochen
  cvPos = p;
  if (!isnan(p) && p >= 99.5f) { cvPos = 100; cvState = CV_OPEN; cvEvent("open"); }
  else if (!isnan(p) && p <= 0.5f) { cvPos = 0; cvState = CV_CLOSED; cvEvent("closed"); }
  else { cvState = CV_STOPPED; cvEvent("stopped"); }
  cvSave();
}

void cvStart(int8_t dir, const String& src, float target, float maxSec) {
  cvRelays(dir);
  cvDir = dir; cvLastDir = dir; cvSrc = src; cvTarget = target;
  cvStartPos = cvPos; cvStartMs = millis(); cvStartedAt = time(nullptr); cvIdleMs = 0;
  float mx = maxSec > 0 ? maxSec : (dir > 0 ? cfg.cvMaxOpen : cfg.cvMaxClose);
  cvMaxMs = (uint32_t)(mx * 1000);
  cvObstructed = false; cvOverpower = false; cvSeenPw = false;
  if (cvCal) cvState = CV_CALIBRATING;
  else { cvState = dir > 0 ? CV_OPENING : CV_CLOSING; cvEvent(dir > 0 ? "opening" : "closing"); }
}

// Fahrt anfordern; laeuft der Motor gerade andersherum, erst stoppen und kurz warten
bool coverMove(int8_t dir, const String& src, float target = NAN, float maxSec = 0) {
  if (overtemp) return false;
  if (cvDir == dir && isnan(target) && isnan(cvTarget)) return true;
  if (cvDir && cvDir != dir) {
    coverStop(src);
    cvPendDir = dir; cvPendTarget = target; cvPendSrc = src; cvPendMs = millis() + 500;
    return true;
  }
  if (cvDir == dir) { cvTarget = target; cvSrc = src; return true; }
  cvStart(dir, src, target, maxSec);
  return true;
}

bool coverGoTo(float pos, const String& src) {
  if (!cvPosControl() || isnan(cvPos)) return false;
  pos = pos < 0 ? 0 : (pos > 100 ? 100 : pos);
  float cur = cvLivePos();
  if (fabsf(pos - cur) < 0.5f && !cvDir) return true;
  if (pos >= 100) return coverMove(1, src);            // Endlagen anfahren: bis der Motor abschaltet
  if (pos <= 0) return coverMove(-1, src);
  return coverMove(pos > cur ? 1 : -1, src, pos);
}

void coverCalibrate(const String& src) {
  coverStop(src);
  cvCal = 1; cvPos = NAN;
  cvStart(-1, src, NAN, cfg.cvMaxClose);
  cvEvent("calibrating");
}

// Endlage erreicht (Motor hat abgeschaltet)
void cvEndReached() {
  int8_t d = cvDir;
  // Fahrzeit bis zum Abschalten des Motors (nicht bis zum Ende der Bestaetigungszeit)
  float t = ((cvIdleMs ? cvIdleMs : millis()) - cvStartMs) / 1000.0f;
  cvRelays(0);
  cvDir = 0; cvTarget = NAN;
  cvPos = d > 0 ? 100 : 0;
  if (cvCal == 1) { cvCal = 2; cvStart(1, cvSrc, NAN, cfg.cvMaxOpen); return; }
  if (cvCal == 2) { cvCalOpen = t; cvCal = 3; cvStart(-1, cvSrc, NAN, cfg.cvMaxClose); return; }
  if (cvCal == 3) {
    cvCalClose = t; cvCal = 0;
    if (cvCalOpen > 1 && cvCalClose > 1) { cfg.cvTOpen = cvCalOpen; cfg.cvTClose = cvCalClose; }
  }
  cvState = d > 0 ? CV_OPEN : CV_CLOSED;
  cvEvent(d > 0 ? "open" : "closed");
  cvSave();
}

void handleCover() {
  uint32_t now = millis();
  if (cvPendDir && (int32_t)(now - cvPendMs) >= 0) {
    int8_t d = cvPendDir; cvPendDir = 0;
    cvStart(d, cvPendSrc, cvPendTarget, 0);
  }
  if (!cvDir) return;
  uint32_t run = now - cvStartMs;
  float pw = coverPower();
  // Ziel erreicht (nur mit Positionssteuerung)
  if (!isnan(cvTarget) && !cvCal) {
    float p = cvLivePos();
    if ((cvDir > 0 && p >= cvTarget) || (cvDir < 0 && p <= cvTarget)) { coverStop(cvSrc); return; }
  }
  // Schutz: Leistungsgrenze, Hindernis
  if (cfg.ch[0].powerLimit > 0 && pw > cfg.ch[0].powerLimit) {
    coverStop("overpower"); cvOverpower = true; fireEvent(EV_OVERPOWER, 0); return;
  }
  if (cfg.cvObst && run > (uint32_t)(cfg.cvObstHold * 1000) && pw > cfg.cvObstThr) {
    int8_t d = cvDir;
    coverStop("obstruction"); cvObstructed = true; cvEvent("obstruction");
    if (cfg.cvObstAction == "reverse") coverMove(-d, "obstruction", NAN, 2);
    return;
  }
  // Endlage: Motor zieht nach dem Anlaufen keinen Strom mehr (nur wenn vorher Leistung gemessen wurde)
  if (pw > cfg.cvIdleThr * 3) cvSeenPw = true;
  if (run > 1500 && pmOk() && cvSeenPw) {
    if (pw < cfg.cvIdleThr) { if (!cvIdleMs) cvIdleMs = now; else if (now - cvIdleMs >= (uint32_t)(cfg.cvIdleConf * 1000)) { cvEndReached(); return; } }
    else cvIdleMs = 0;
  }
  // Hoechstfahrzeit
  if (run >= cvMaxMs) {
    if (cvCal) { cvCal = 0; coverStop("timeout"); cvEvent("calibration_failed"); return; }
    if (isnan(cvTarget)) { cvEndReached(); return; }   // ohne Leistungsabfall: Fahrzeit gilt als Endlage
    coverStop("timeout");
  }
}

// Eingaenge: dual (SW1 auf, SW2 zu), single (SW1 auf/stopp/zu/stopp), detached
void coverInput(int in, bool st) {
  const String& mode = cfg.ch[0].inMode;
  if (mode == "detached") return;
  bool button = (in == 0 ? cfg.inType : cfg.in2Type) == "button";
  if (cfg.cvSwapIn) in = 1 - in;
  if (mode == "single") {
    if (in != 0) return;
    if (button && !st) return;
    if (cvDir) coverStop(button ? "button" : "switch");
    else coverMove(cvLastDir > 0 ? -1 : 1, button ? "button" : "switch");
    return;
  }
  int8_t dir = in == 0 ? 1 : -1;
  if (button) {
    if (!st) return;
    if (cvDir) coverStop("button"); else coverMove(dir, "button");
  } else {
    if (st) coverMove(dir, "switch");
    else if (cvDir == dir) coverStop("switch");
  }
}
#else
bool coverMoving() { return false; }
void handleCover() {}
#endif


// ======================= RF-Bridge (Sonoff RF Bridge 433) =======================
// Empfangene Codes erscheinen in „Zuletzt empfangen“ und koennen gespeichert werden als
//  - Taste   (Ereignis rf.button, cid = Eintrag)
//  - Kontakt (zwei Codes: offen/zu -> Ereignisse rf.open / rf.closed, Zustand)
//  - Schalter (zwei Codes: an/aus -> Gen2-Komponente switch:<id>, schaltbar, Fernbedienung aktualisiert den Zustand)
#if HAS_RF
#include "rf_bridge.h"
#include "rf_direct.h"
#include <base64.h>
RfEfm<HardwareSerial> efm;
rfd::Rx rfdx;                           // Direktempfang an GPIO4 (Umbau: Empfaenger-Ausgang -> GPIO4)
extern PubSubClient mq;
String mqPre();

struct RfEntry {
  int id = 0;
  String name, type = "button";        // button | contact | switch
  String code1, code2;                 // Taste/Kontakt offen/Schalter an · Kontakt zu/Schalter aus
  int state = -1;                      // Kontakt: 1 offen, 0 zu; Schalter: 1 an, 0 aus; -1 unbekannt
  String src = "init";
  uint32_t lastMs = 0;
};
std::vector<RfEntry> rfList;
struct RfSeen { String code; uint32_t ms; time_t ts; int id; int count; };
std::vector<RfSeen> rfRecent;           // neueste zuerst, max. 16
uint8_t rfMode = 0;                     // 0 Standard, 1 alle Protokolle (Portisch), 2 Rohdaten (Portisch)
uint8_t rfRepeats = 8;
String rfLastCode; uint32_t rfLastCodeMs = 0;
uint32_t rfLedMs = 0;                   // LED kurz an bei Empfang

String rfToStr(const RfCode& c) {
  String s = c.kind == RF_STD ? "S:" : c.kind == RF_PROTO ? "P:" : "R:";
  char b[3];
  for (int i = 0; i < c.len; i++) { snprintf(b, sizeof b, "%02X", c.d[i]); s += b; }
  return s;
}
bool rfFromStr(String s, RfCode& c) {
  s.trim(); s.toUpperCase(); s.replace(" ", "");
  if (s.length() < 4 || s[1] != ':') return false;
  c.kind = s[0] == 'S' ? RF_STD : s[0] == 'P' ? RF_PROTO : s[0] == 'R' ? RF_RAW : (RfKind)0;
  if (!c.kind) return false;
  String h = s.substring(2);
  if (h.length() % 2 || h.length() / 2 > sizeof(c.d)) return false;
  c.len = h.length() / 2;
  for (int i = 0; i < c.len; i++) {
    char t[3] = {h[i * 2], h[i * 2 + 1], 0};
    char* e; long v = strtol(t, &e, 16);
    if (*e) return false;
    c.d[i] = (uint8_t)v;
  }
  return (c.kind != RF_STD || c.len == 9) && c.len >= 2;
}
// Rohdaten sind nie zweimal gleich: Vergleich nur ueber die Daten (ohne Zeitstufen)
String rfKey(const String& code) {
  if (code.startsWith("R:") && code.length() > 4) {
    int n = strtol(code.substring(2, 4).c_str(), nullptr, 16);
    return "R:" + code.substring(4 + n * 4);
  }
  if (code.startsWith("S:") && code.length() == 20) return "S:" + code.substring(14);   // nur die 24 Bit
  return code;
}
String rfShort(const String& code) {
  if (code.startsWith("S:") && code.length() == 20) return code.substring(14);
  return code.length() > 26 ? code.substring(0, 24) + "…" : code;
}

void rfSave() {
  JsonDocument d;
  d["mode"] = rfMode; d["rep"] = rfRepeats;
  { JsonObject x = d["dir"].to<JsonObject>(); x["on"] = rfdx.cfg.on; x["pin"] = rfdx.cfg.pin; x["min"] = rfdx.cfg.minUs;
    x["len"] = rfdx.cfg.minPulses; x["gap"] = rfdx.cfg.gapUs; }
  JsonArray a = d["list"].to<JsonArray>();
  for (auto& e : rfList) {
    JsonObject o = a.add<JsonObject>();
    o["id"] = e.id; o["n"] = e.name; o["t"] = e.type; o["c1"] = e.code1; o["c2"] = e.code2; o["s"] = e.state;
  }
  File f = LittleFS.open("/rf.json", "w");
  if (f) { serializeJson(d, f); f.close(); }
}
void rfLoad() {
  File f = LittleFS.open("/rf.json", "r");
  if (!f) return;
  JsonDocument d;
  if (deserializeJson(d, f)) { f.close(); return; }
  f.close();
  rfMode = d["mode"] | 0; rfRepeats = d["rep"] | 8;
  { rfd::Cfg c; c.on = d["dir"]["on"] | false; c.pin = d["dir"]["pin"] | 4; c.minUs = d["dir"]["min"] | 100; c.minPulses = d["dir"]["len"] | 40;
    c.gapUs = d["dir"]["gap"] | 16000; rfdx.cfg = c; }
  rfList.clear();
  for (JsonObjectConst o : d["list"].as<JsonArrayConst>()) {
    RfEntry e; e.id = o["id"] | 0; e.name = jstr(o["n"], ""); e.type = jstr(o["t"], "button");
    e.code1 = jstr(o["c1"], ""); e.code2 = jstr(o["c2"], ""); e.state = o["s"] | -1;
    rfList.push_back(e);
  }
}
RfEntry* rfFind(int id) { for (auto& e : rfList) if (e.id == id) return &e; return nullptr; }
int rfFreeId() { for (int i = 0; i < 64; i++) if (!rfFind(i)) return i; return -1; }

bool rfSendStr(const String& code, uint8_t rep = 0) {
  RfCode c;
  if (!rfFromStr(code, c)) return false;
  return efm.send(c, rep ? rep : rfRepeats);
}

// Schalter (Funksteckdose) schalten: Code senden, Zustand merken
bool rfSwitch(RfEntry& e, bool on, const String& src) {
  const String& code = on ? e.code1 : e.code2;
  if (!code.length() || !rfSendStr(code)) return false;
  bool was = e.state == 1;
  e.state = on ? 1 : 0; e.src = src;
  rfLastCode = rfKey(code); rfLastCodeMs = millis();   // eigenes Echo nicht als Fernbedienung werten
  if (was != on) fireEvent(on ? "switch.on" : "switch.off", e.id);
  rfSave();
  return true;
}

void rfOnCode(const RfCode& c) {
  String code = rfToStr(c), key = rfKey(code);
  uint32_t now = millis();
  rfLedMs = now | 1;
  bool repeat = key == rfLastCode && now - rfLastCodeMs < 700;   // Fernbedienungen senden mehrfach
  rfLastCode = key; rfLastCodeMs = now;
  int match = -1;
  for (auto& e : rfList) {
    bool m1 = e.code1.length() && rfKey(e.code1) == key, m2 = e.code2.length() && rfKey(e.code2) == key;
    if (!m1 && !m2) continue;
    match = e.id;
    if (repeat) break;
    e.lastMs = now;
    if (e.type == "button") fireEvent("rf.button", e.id);
    else if (e.type == "contact") {
      int s = m1 ? 1 : 0;
      if (e.state != s) { e.state = s; fireEvent(s ? "rf.open" : "rf.closed", e.id); }
    } else if (e.type == "switch") {
      int s = m1 ? 1 : 0;
      e.src = "rf";
      if (e.state != s) { e.state = s; fireEvent(s ? "switch.on" : "switch.off", e.id); rfSave(); }
    }
    break;
  }
  if (!repeat && match < 0) fireEvent("rf.unknown", 0);
  for (auto it = rfRecent.begin(); it != rfRecent.end(); ++it)
    if (rfKey(it->code) == key) { RfSeen s = *it; rfRecent.erase(it); s.ms = now; s.ts = time(nullptr); s.count++; s.id = match; s.code = code; rfRecent.insert(rfRecent.begin(), s); return; }
  rfRecent.insert(rfRecent.begin(), RfSeen{code, now, time(nullptr), match, 1});
  if (rfRecent.size() > 16) rfRecent.pop_back();
}

void rfStatus(JsonObject o) {
  o["mode"] = rfMode == 1 ? "protocols" : rfMode == 2 ? "raw" : "standard";
  o["frames"] = efm.frames; o["acks"] = efm.acks; o["errors"] = efm.bad;
  if (efm.lastRxMs) o["last_rx_ago"] = (millis() - efm.lastRxMs) / 1000;
  { JsonObject x = o["direct"].to<JsonObject>(); x["enable"] = rfdx.cfg.on;
    if (rfdx.cfg.on) {
      x["edges_s"] = rfdx.rate; x["frames"] = rfdx.frames; x["noise"] = rfdx.noise; x["dropped"] = rfdx.dropped;
      x["overflow"] = rfd::ovf; x["capture"] = rfdx.capturing();
      if (rfdx.lastFrameMs) x["last_frame_ago"] = (millis() - rfdx.lastFrameMs) / 1000;
    } }
  JsonArray r = o["recent"].to<JsonArray>();
  for (auto& s : rfRecent) {
    JsonObject x = r.add<JsonObject>();
    x["code"] = s.code; x["short"] = rfShort(s.code); x["ago"] = (millis() - s.ms) / 1000; x["count"] = s.count;
    if (s.id >= 0) x["id"] = s.id;
  }
  JsonArray l = o["entries"].to<JsonArray>();
  for (auto& e : rfList) {
    JsonObject x = l.add<JsonObject>();
    x["id"] = e.id; x["name"] = e.name; x["type"] = e.type;
    if (e.state >= 0) x["state"] = e.state == 1; else x["state"] = nullptr;
    if (e.lastMs) x["last_ago"] = (millis() - e.lastMs) / 1000;
  }
}
void rfEntryJson(JsonObject x, const RfEntry& e) {
  x["id"] = e.id; x["name"] = e.name; x["type"] = e.type; x["code1"] = e.code1; x["code2"] = e.code2;
}
void rfSwitchStatus(JsonObject o, const RfEntry& e) {
  o["id"] = e.id; o["source"] = e.src; o["output"] = e.state == 1;
}

void rfdDirectJson(JsonObject x) {
  x["enable"] = rfdx.cfg.on; x["pin"] = rfdx.cfg.pin; x["min_us"] = rfdx.cfg.minUs; x["min_pulses"] = rfdx.cfg.minPulses; x["gap_us"] = rfdx.cfg.gapUs;
}
// Telegramm/Mitschnitt an die Cloud: Base64 der 16-Bit-Woerter (us, Bit 15 = high), little endian
void rfdPublish(const char* sub, const uint16_t* p, uint16_t n) {
  if (!mq.connected()) return;
  String b = base64::encode((const uint8_t*)p, n * 2, false);
  String t = mqPre() + sub;
  mq.publish(t.c_str(), (const uint8_t*)b.c_str(), b.length(), false);
  rfLedMs = millis() | 1;
}
void handleRf() { efm.poll(); rfdx.poll(); }
#endif

void handleLed() {
#if HAS_LED
  if (apActive) digitalWrite(PIN_LED, (millis() / 500) & 1 ? LED_ON_LEVEL : LED_OFF_LEVEL);
#if HAS_RF
  else digitalWrite(PIN_LED, (rfLedMs && millis() - rfLedMs < 150) ? LED_ON_LEVEL : LED_OFF_LEVEL);
#endif
#endif
#ifdef PIN_LED_LINK
  // WLAN-LED: AP blinkt, getrennt an, verbunden aus
  bool on = apActive ? ((millis() / 250) & 1) : (WiFi.status() != WL_CONNECTED);
  digitalWrite(PIN_LED_LINK, on ? LED_ON_LEVEL : LED_OFF_LEVEL);
#endif
}

// ======================= Eingang (AC-tauglich) =======================
#if HAS_INPUT && !INPUT_ADC
IRAM_ATTR void inIsr() {
  if (((GPI >> PIN_INPUT) & 1) == inActiveLevel) inPulse = true;
}
#endif
#if HAS_IN2
IRAM_ATTR void in2Isr() {
  if (((GPI >> PIN_INPUT2) & 1) == in2ActiveLevel) in2Pulse = true;
}
#endif
#if HAS_IN3
IRAM_ATTR void in3Isr() {
  if (((GPI >> PIN_INPUT3) & 1) == in3ActiveLevel) in3Pulse = true;
}
#endif

void resetWifiAndReboot() {
  cfg.ssid = ""; cfg.pass = ""; cfg.staticIp = false;
  ESP.eraseConfig();                 // auch WLAN-Speicher des ESP leeren (sonst Uebernahme beim Start)
  saveCfg();
  rebootAt = millis() + 500;
}

struct BtnState { uint32_t pressMs = 0, relMs = 0; uint8_t pushes = 0; };
BtnState bs0, bs100, bs1, bs2;

// Ereignisse eines Eingangs (Schalter: toggle_on/off, Taster: down/up/push/doublepush/longpush)
void btnEdge(int cid, const String& type, bool st, BtnState& b) {
  uint32_t now = millis();
  if (type == "button") {
    if (st) { b.pressMs = now; fireEvent("input.button_down", cid); }
    else {
      fireEvent("input.button_up", cid);
      if (now - b.pressMs >= 1000) { b.pushes = 0; fireEvent("input.button_longpush", cid); }
      else { b.pushes++; b.relMs = now; }
    }
  } else {
    fireEvent(st ? "input.toggle_on" : "input.toggle_off", cid);
  }
}

void btnTick(int cid, bool st, BtnState& b) {
  if (b.pushes && !st && millis() - b.relMs > 350) {
    fireEvent(b.pushes >= 2 ? "input.button_doublepush" : "input.button_push", cid);
    b.pushes = 0;
  }
}

// Relaisaktion eines Eingangs: follow | flip | momentary | detached/none
void inputAction(const String& mode, bool st, const char* src, int c = 0) {
  if (mode == "follow") setRelayC(c, st, src);
  else if (mode == "flip") setRelayC(c, !CH[c].on, src);
  else if (mode == "momentary") { if (st) setRelayC(c, !CH[c].on, src); }
}

#if HAS_DIM
// Taster am Dimmer: kurz = schalten, gehalten (ab 0,5 s) = dimmen
//  dim      : SW1 kurz an/aus, lang abwechselnd heller/dunkler (aus: ab Minimum heller)
//  dual_dim : SW1 kurz an, lang heller · SW2 kurz aus, lang dunkler
//  follow/flip/momentary/detached: SW1 wie beim Schalter, SW2 nur Ereignisse
struct DimBtn { bool down = false, ramping = false; uint32_t downMs = 0; };
DimBtn dbt[2];
bool dimUpNext = true;
static const float BTN_RATE[6] = {25, 10, 16, 25, 40, 60};   // %/s je Stufe 1..5

bool dimButtons(int cid) { return cfg.ch[0].inMode == "dual_dim" || (cfg.ch[0].inMode == "dim" && cid == 0); }

void dimEdge(int cid, bool st) {
  DimBtn& b = dbt[cid];
  if (dimButtons(cid)) {
    if (st) { b.down = true; b.ramping = false; b.downMs = millis(); return; }
    if (!b.down) return;
    b.down = false;
    if (b.ramping) { b.ramping = false; rampStop(); return; }
    if (cfg.ch[0].inMode == "dim") setRelay(!CH[0].on, "button");
    else setRelay(cid == 0, "button");
    return;
  }
  if (cid == 0) inputAction(cfg.ch[0].inMode, st, cfg.ch[0].inMode == "momentary" ? "button" : "switch");
}

void dimTick() {
  for (int cid = 0; cid < 2; cid++) {
    DimBtn& b = dbt[cid];
    if (!b.down || b.ramping || millis() - b.downMs < 500 || !dimButtons(cid)) continue;
    int8_t dir;
    if (cfg.ch[0].inMode == "dual_dim") dir = cid == 0 ? 1 : -1;
    else {
      dir = (!CH[0].on || dimUpNext) ? 1 : -1;
      if (CH[0].on && dir > 0 && lBri >= 100) dir = -1;
      if (CH[0].on && dir < 0 && lBri <= 1) dir = 1;
      dimUpNext = dir < 0;
    }
    if (!CH[0].on) {
      if (dir < 0) { b.down = false; continue; }
      int keep = lBri;
      lBri = 1; nextTransition = 0;
      if (!setRelay(true, "button")) { lBri = keep; b.down = false; continue; }   // z. B. Uebertemperatur
    }
    b.ramping = true;
    int k = cfg.btnFade < 1 ? 3 : (cfg.btnFade > 5 ? 5 : cfg.btnFade);
    rampBegin(dir, BTN_RATE[k]);
  }
}
#endif

void onInputEdge(bool st) {
  uint32_t now = millis();
  if (now < 60000 && ++bootEdges >= 10) { resetWifiAndReboot(); return; }
  btnEdge(0, cfg.inType, st, bs0);
#if IS_METER
  // Taster: Druck, Schalter/SW: jede Flanke – quittiert eine Schutzabschaltung
  if ((cfg.inType != "button" || st) && !CH[0].on && setRelay(true, "reset")) fireEvent("switch.reset");
#elif HAS_DIM
  dimEdge(0, st);
#elif IS_COVER
  coverInput(0, st);
#elif NO_OUTPUT
                                             // nur Ereignisse (Shelly i3)
#else
  inputAction(cfg.ch[0].inMode, st, cfg.ch[0].inMode == "momentary" ? "button" : "switch");
#endif
}

#if INPUT_ADC
// Taste am ADC: Ruhewert beim Start messen, gedrueckt = deutliche Abweichung davon (Richtung egal)
int adcIdle = -1; uint32_t adcLastMs = 0; bool adcPressed = false;
int adcRead() { return analogRead(A0); }
#endif

inline int pinLevel(int p) { return p == 16 ? (GP16I & 1) : ((GPI >> p) & 1); }   // GPIO16 haengt nicht in GPI

bool sampleInput(uint32_t now) {
#if !HAS_INPUT
  return false;
#elif INPUT_ADC
  if (now - adcLastMs >= 15) {
    adcLastMs = now;
    int v = adcRead();
    if (adcIdle < 0) adcIdle = v;
    adcPressed = abs(v - adcIdle) > 250;
    if (!adcPressed) adcIdle = (adcIdle * 15 + v) / 16;   // Ruhewert langsam nachfuehren
  }
  return adcPressed != cfg.inInvert;
#else
  if (cfg.inFilter == "dc") { inPulse = false; return pinLevel(PIN_INPUT) == inActiveLevel; }
  if (inPulse || (((GPI >> PIN_INPUT) & 1) == inActiveLevel)) { inPulse = false; inLastActiveMs = now; }
  return (now - inLastActiveMs) < 35;   // haelt bei 50-Hz-Halbwellen durch
#endif
}

void handleInput() {
#if !HAS_INPUT
  return;
#endif
  uint32_t now = millis();
  bool raw = sampleInput(now);
  if (raw != inCand) { inCand = raw; inCandMs = now; }
  if (inCand != inState && now - inCandMs >= 40) { inState = inCand; onInputEdge(inState); }
  btnTick(0, inState, bs0);
}

// ---- Taster auf der Platine (Shelly 2.5): 10 s halten = WLAN zuruecksetzen ----
#ifdef PIN_BTN
uint32_t pbDownMs = 0;
void handleBoardBtn() {
  bool down = digitalRead(PIN_BTN) == LOW;
  if (!down) { pbDownMs = 0; return; }
  if (!pbDownMs) pbDownMs = millis() | 1;
  else if (millis() - pbDownMs > 10000) { pbDownMs = 0; resetWifiAndReboot(); }
}
#else
void handleBoardBtn() {}
#endif

// ---- Zweiter Eingang (SW2, input:1) – gleicher Filter wie SW1 ----
#if HAS_IN2
bool sampleInput2(uint32_t now) {
  if (cfg.inFilter == "dc") { in2Pulse = false; return ((GPI >> PIN_INPUT2) & 1) == in2ActiveLevel; }
  if (in2Pulse || (((GPI >> PIN_INPUT2) & 1) == in2ActiveLevel)) { in2Pulse = false; in2LastActiveMs = now; }
  return (now - in2LastActiveMs) < 35;
}
void handleInput2() {
  uint32_t now = millis();
  bool raw = sampleInput2(now);
  if (raw != in2Cand) { in2Cand = raw; in2CandMs = now; }
  if (in2Cand != in2State && now - in2CandMs >= 40) {
    in2State = in2Cand;
    btnEdge(1, cfg.in2Type, in2State, bs1);
#if HAS_DIM
    dimEdge(1, in2State);
#elif IS_COVER
    coverInput(1, in2State);
#elif NCH > 1
    inputAction(cfg.ch[1].inMode, in2State, cfg.ch[1].inMode == "momentary" ? "button" : "switch", 1);
#endif
  }
  btnTick(1, in2State, bs1);
#if HAS_DIM
  dimTick();
#endif
}
#else
void handleInput2() {}
#endif

// ---- Dritter Eingang (Shelly i3: SW3, input:2) – gleicher Filter wie SW1, nur Ereignisse ----
#if HAS_IN3
bool sampleInput3(uint32_t now) {
  if (cfg.inFilter == "dc") { in3Pulse = false; return ((GPI >> PIN_INPUT3) & 1) == in3ActiveLevel; }
  if (in3Pulse || (((GPI >> PIN_INPUT3) & 1) == in3ActiveLevel)) { in3Pulse = false; in3LastActiveMs = now; }
  return (now - in3LastActiveMs) < 35;
}
void handleInput3() {
  uint32_t now = millis();
  bool raw = sampleInput3(now);
  if (raw != in3Cand) { in3Cand = raw; in3CandMs = now; }
  if (in3Cand != in3State && now - in3CandMs >= 40) { in3State = in3Cand; btnEdge(2, cfg.in3Type, in3State, bs2); }
  btnTick(2, in3State, bs2);
}
#else
void handleInput3() {}
#endif

// ---- Add-on: Taster (input:100) oder Fuehler (temperature:100…102, humidity:100) ----
#if HAS_ADDON
bool exState = false, exCand = false;
uint32_t exCandMs = 0;
String exDetect;                    // Ergebnis der automatischen Erkennung beim Start (Anzeige)
uint8_t xsPhase = 0, xsIdx = 0, dhtTries = 0;
uint32_t xsNext = 2500, xsConvAt = 0, xsScanAt = 0, xsReads = 0, xsErrs = 0;
uint8_t xsRoms[XS_MAX][8];
bool xsRomOk[XS_MAX];
void mqNotifyComp(const String& comp);

void addonRelease() { digitalWrite(PIN_ADDON_OUT, cfg.exOutLow ? LOW : HIGH); }

bool readAddon() {
  bool pressed = digitalRead(PIN_ADDON_IN) == LOW;   // Taster zieht DATA nach GND
  return cfg.exInvert ? !pressed : pressed;
}

void xsLoadRoms() {
  for (int i = 0; i < XS_MAX; i++) xsRomOk[i] = cfg.xt[i].addr.length() && xs::romParse(cfg.xt[i].addr, xsRoms[i]);
}
bool xsTempFamily(uint8_t f) { return f == 0x28 || f == 0x22 || f == 0x10; }   // DS18B20, DS1822, DS18S20

// 1-Wire-Bus absuchen. Neue Temperaturfuehler belegen freie Plaetze (temperature:100…102), bekannte behalten ihren.
// found/n: alles, was am Bus antwortet (fuer SensorAddon.OneWireScan). true = Zuordnung geaendert (gespeichert).
bool xsScan(uint8_t found[][8], int maxN, int& n, bool assign) {
  n = xs::owSearch(found, maxN);
  bool ch = false;
  for (int k = 0; k < n && assign; k++) {
    if (!xsTempFamily(found[k][0])) continue;
    String a = xs::romStr(found[k]);
    bool known = false;
    for (int i = 0; i < XS_MAX; i++) if (cfg.xt[i].addr == a) known = true;
    if (known) continue;
    for (int i = 0; i < XS_MAX; i++) if (!cfg.xt[i].addr.length()) { cfg.xt[i].addr = a; xst[i] = XSt(); ch = true; break; }
  }
  if (ch) { xsLoadRoms(); saveCfg(); }
  return ch;
}

// Betriebsart anwenden; bei „auto“ den Bus pruefen (1-Wire sofort, DHT22 erst ab 2 s nach dem Einschalten im loop)
void addonApplyMode() {
  xs::begin(PIN_ADDON_OUT, PIN_ADDON_IN, cfg.exOutLow);
  xsLoadRoms();
  for (int i = 0; i < XS_MAX; i++) xst[i] = XSt();
  xhRh = xhRep = NAN; xhFails = 0;
  xsPhase = 0; xsNext = millis() + 1000; dhtTries = 0;
  exKind = cfg.exMode == "ds18b20" ? 1 : cfg.exMode == "dht22" ? 2 : 0;
  if (cfg.exMode == "auto" && xs::owReset()) {
    uint8_t f[8][8]; int n = 0;
    xsScan(f, 8, n, true);
    bool any = false;
    for (int i = 0; i < XS_MAX; i++) if (xsRomOk[i]) any = true;
    if (any) { exKind = 1; exDetect = "ds18b20"; cfg.exMode = "ds18b20"; saveCfg(); }
  }
  if (exKind == 0) { exState = exCand = readAddon(); }
}

void xsHooks(bool temp, int cid, float v) {
#if !LITE
  const char* ab = temp ? "temperature.above" : "humidity.above";
  const char* be = temp ? "temperature.below" : "humidity.below";
  const float hy = temp ? 0.3f : 2.0f;       // Hysterese bis zum naechsten Ausloesen
  for (auto& h : cfg.hooks) {
    if (!h.enable || !h.hasThr || h.cid != cid) continue;
    if (h.event == ab) {
      if (h.armed && v > h.thr) { h.armed = false; fireHook(h, h.event); }
      else if (v < h.thr - hy) h.armed = true;
    } else if (h.event == be) {
      if (h.armed && v < h.thr) { h.armed = false; fireHook(h, h.event); }
      else if (v > h.thr + hy) h.armed = true;
    }
  }
#endif
}

// Temperatur-Automatik wie Gen1: beim Ueberschreiten bzw. Unterschreiten einmal schalten (0,3 K Hysterese)
void xtAuto(int i, float t) {
  XTemp& c = cfg.xt[i]; XSt& s = xst[i];
  int8_t z = s.zone;
  if (!isnan(c.overThr) && t > c.overThr) z = 1;
  else if (!isnan(c.underThr) && t < c.underThr) z = -1;
  else if (z == 2 || (z == 1 && (isnan(c.overThr) || t < c.overThr - 0.3f)) || (z == -1 && (isnan(c.underThr) || t > c.underThr + 0.3f))) z = 0;
  if (z == s.zone) return;
  s.zone = z;
  String act = z == 1 ? c.overAct : z == -1 ? c.underAct : String();
  if (act == "on" || act == "off") setRelay(act == "on", "temperature");
}

void xtValue(int i, float raw) {
  XSt& s = xst[i];
  float t = raw + cfg.xt[i].offset;
  s.tC = t; s.fails = 0;
  if (isnan(s.rep) || fabsf(t - s.rep) >= cfg.xt[i].thr) { s.rep = t; mqNotifyComp(String("temperature:") + (100 + i)); }
  xtAuto(i, t);
  xsHooks(true, 100 + i, t);
}
void xtFail(int i) {
  XSt& s = xst[i]; xsErrs++;
  if (s.fails < 255) s.fails++;
  if (s.fails == 3) { s.tC = s.rep = NAN; mqNotifyComp(String("temperature:") + (100 + i)); }   // Fuehler weg
}
void xhValue(float raw) {
  float h = raw + cfg.xhOffset;
  h = h < 0 ? 0 : h > 100 ? 100 : h;
  xhRh = h; xhFails = 0;
  if (isnan(xhRep) || fabsf(h - xhRep) >= cfg.xhThr) { xhRep = h; mqNotifyComp("humidity:100"); }
  xsHooks(false, 100, h);
}
void xhFail() {
  if (xhFails < 255) xhFails++;
  if (xhFails == 3) { xhRh = xhRep = NAN; mqNotifyComp("humidity:100"); }
}

void handleSensors() {
  uint32_t now = millis();
  if (exKind == 1) {                         // DS18B20: alle 5 s messen, je loop() einen Fuehler auslesen
    if (xsPhase == 0) {
      if ((int32_t)(now - xsNext) < 0) return;
      xsNext = now + 5000;
      bool any = false;
      for (int i = 0; i < XS_MAX; i++) if (xsRomOk[i]) any = true;
      if (!any || now - xsScanAt > 600000UL) {           // noch keiner bzw. alle 10 min: neue Fuehler suchen
        xsScanAt = now;
        uint8_t f[8][8]; int n = 0;
        xsScan(f, 8, n, true);
        any = false;
        for (int i = 0; i < XS_MAX; i++) if (xsRomOk[i]) any = true;
        if (!any) return;
      }
      if (xs::dsConvertAll()) { xsPhase = 1; xsConvAt = now; xsIdx = 0; }
      else for (int i = 0; i < XS_MAX; i++) if (xsRomOk[i]) xtFail(i);
      return;
    }
    if (now - xsConvAt < 800) return;        // 12 Bit: 750 ms
    while (xsIdx < XS_MAX && !xsRomOk[xsIdx]) xsIdx++;
    if (xsIdx >= XS_MAX) { xsPhase = 0; return; }
    int i = xsIdx++;
    float t;
    xsReads++;
    if (xs::dsRead(xsRoms[i], t) || xs::dsRead(xsRoms[i], t)) xtValue(i, t); else xtFail(i);
  } else if (exKind == 2) {                  // DHT22: alle 5 s (Sensor braucht mind. 2 s Pause)
    if ((int32_t)(now - xsNext) < 0) return;
    xsNext = now + 5000;
    float t, h;
    xsReads++;
    if (xs::dhtRead(t, h)) { xtValue(0, t); xhValue(h); }
    else { xtFail(0); xhFail(); }
  } else if (cfg.exMode == "auto" && dhtTries < 3 && now > 2500UL * (dhtTries + 1) && !exState) {
    dhtTries++;                              // Erkennung DHT22 (braucht ~2 s nach dem Einschalten)
    float t, h;
    if (xs::dhtRead(t, h)) {
      exKind = 2; exDetect = "dht22"; cfg.exMode = "dht22"; saveCfg();
      xtValue(0, t); xhValue(h); xsNext = now + 5000;
    }
    exState = exCand = readAddon();
  }
}

void handleAddon() {
  if (exKind) { handleSensors(); return; }
  handleSensors();                           // nur Erkennung im Modus „auto“
  uint32_t now = millis();
  bool raw = readAddon();
  if (raw != exCand) { exCand = raw; exCandMs = now; }
  if (exCand != exState && now - exCandMs >= 30) {
    exState = exCand;
    btnEdge(100, cfg.exType, exState, bs100);
    inputAction(cfg.exRelay, exState, "addon");
  }
  btnTick(100, exState, bs100);
}
#else
void handleAddon() {}
#endif

// ======================= Leistungsmessung / Temperatur =======================
#if HAS_PM && !PM_STM && !PM_ADE && !PM_CSE
IRAM_ATTR void cfIsr() {
  uint32_t now = micros();
  if (cfLastUs) { cfSumUs += now - cfLastUs; cfCnt++; }
  cfLastUs = now;
}
#endif

#if HAS_CF1
IRAM_ATTR void cf1Isr() {
  uint32_t now = micros();
  if (cf1Arm && cf1LastUs) { cf1SumUs += now - cf1LastUs; cf1Cnt++; }
  cf1LastUs = now;
}

// BL0937 CF1: abwechselnd 2 s Spannung (SEL LOW) und 2 s Strom (SEL HIGH), erste 300 ms verwerfen
void handleCf1() {
  uint32_t now = millis();
  if (!cf1Arm && now - selSinceMs > 300) { noInterrupts(); cf1SumUs = 0; cf1Cnt = 0; cf1LastUs = 0; cf1Arm = true; interrupts(); }
  if (now - selSinceMs < 2000) return;
  noInterrupts();
  uint32_t sum = cf1SumUs, cnt = cf1Cnt;
  cf1Arm = false;
  interrupts();
  float hz = (cnt > 0 && sum > 0) ? cnt * 1e6f / sum : 0;
  if (selVolt) CH[0].avolt = r1(cfg.vCal * hz);
  else CH[0].acurr = (CH[0].apower > 0.5f) ? roundf(cfg.iCal * hz * 1000) / 1000 : 0;
  selVolt = !selVolt;
  digitalWrite(PIN_SEL, selVolt ? SEL_VOLT_LEVEL : !SEL_VOLT_LEVEL);
  selSinceMs = now;
}
#endif

#if PM_ADE
bool pmOk() { return ade::ok; }
#elif PM_CSE
bool pmOk() { return cse::ok(); }
#else
bool pmOk() { return true; }
#endif
// Kalibrierfaktoren je Kanal (Kanal 0 wie bisher, Kanal 1 nur beim Shelly 2.5)
float& pcalOf(int c) { return c ? cfg.pwrCal1 : cfg.pwrCal; }
float& icalOf(int c) { return c ? cfg.iCal1 : cfg.iCal; }

void handlePm() {
#if PM_CSE
  cse::loop();
#endif
#if HAS_CF1
  handleCf1();
#endif
#if HAS_PM
  uint32_t now = millis();
  if (now - lastPmMs < (coverMoving() ? 200u : 1000u)) return;   // Rollladen: waehrend der Fahrt 5x/s messen
  float dt = (now - lastPmMs) / 1000.0f;
  lastPmMs = now;
  float p[NCH];
  for (int c = 0; c < NCH; c++) p[c] = 0;
#if PM_STM
  if (stmd.online) {
    if (CH[0].on || curBri > 0) p[0] = stmd.pW * cfg.pwrCal;
    CH[0].avolt = isnan(stmd.vV) ? NAN : r1(stmd.vV);
    CH[0].acurr = isnan(stmd.iA) ? NAN : (p[0] > 0.5f ? roundf(stmd.iA * 1000) / 1000 : 0);
  }
#elif PM_ADE
  ade::Val v[2];
  if (millis() > 2000 && ade::sample(v)) {
    for (int c = 0; c < NCH; c++) {
      p[c] = v[c].w * pcalOf(c);
      CH[c].avolt = r1(v[c].v * cfg.vCal);
      CH[c].acurr = roundf(v[c].a * icalOf(c) * 1000) / 1000;
      float va = v[c].va * pcalOf(c);
      CH[c].pf = (va > 1 && p[c] > 0.5f) ? roundf(fminf(p[c] / va, 1) * 100) / 100 : NAN;
      CH[c].freq = isnan(v[c].hz) ? NAN : roundf(v[c].hz * 10) / 10;
    }
  }
#elif PM_CSE
  if (cse::ok()) {
    // Unter 5 W misst der Chip unbrauchbar und zeigt auch bei offenem Relais rund 2 W an -> 0
    if (CH[0].on) { p[0] = cse::watt * cfg.pwrCal; if (p[0] < 5) p[0] = 0; }
    CH[0].avolt = isnan(cse::volt) ? NAN : r1(cse::volt * cfg.vCal);
    CH[0].acurr = p[0] > 0.5f ? roundf(cse::amp * cfg.iCal * 1000) / 1000 : 0;
  } else { CH[0].avolt = NAN; CH[0].acurr = NAN; }
#else
  noInterrupts();
  uint32_t sum = cfSumUs, cnt = cfCnt, last = cfLastUs;
  cfSumUs = 0; cfCnt = 0;
  interrupts();
#if PM_SHARED
  // Ein Messchip fuer beide Kanaele: Steckdose an -> Summe an Kanal 0, sonst gehoert alles dem USB-Anschluss
  int pc = CH[0].on ? 0 : CH[1].on ? 1 : -1;
#else
  int pc = CH[0].on ? 0 : -1;
#endif
  if (pc >= 0) {
    if (cnt > 0 && sum > 0) p[pc] = cfg.pwrCal * (cnt * 1e6f / sum);
    else if (last) {
      uint32_t since = micros() - last;
      if (since < 10000000UL) { float ub = cfg.pwrCal * 1e6f / since; p[pc] = CH[pc].apower < ub ? CH[pc].apower : ub; }
    }
  }
#endif
  bool minute = now - minuteStartMs >= 60000;
  for (int c = 0; c < NCH; c++) {
    Chan& k = CH[c];
    k.apower = p[c] < 0 ? 0 : p[c];
    double wh = k.apower * dt / 3600.0;
    k.energyWh += wh; k.minuteAccWh += wh;
    if (minute) {
      k.byMinute[2] = k.byMinute[1]; k.byMinute[1] = k.byMinute[0]; k.byMinute[0] = k.minuteAccWh * 1000.0;
      k.minuteAccWh = 0;
    }
#if !IS_COVER
    if (cfg.ch[c].powerLimit > 0 && k.on && k.apower > cfg.ch[c].powerLimit) {
      setRelayC(c, false, "overpower", 0);
      k.overpower = true;
      setTrip(true);
      fireEvent(EV_OVERPOWER, c);
    }
#endif
  }
  if (minute) { minuteStartMs = now; minuteTs = validTime() ? (time(nullptr) / 60) * 60 : 0; }
#if !LITE
  for (auto& h : cfg.hooks) {
    if (!h.enable || !h.hasThr) continue;
    float ap = CH[(h.cid >= 0 && h.cid < NCH) ? h.cid : 0].apower;
#if IS_COVER
    ap = CH[0].apower + CH[1].apower;
#endif
    if (h.event == EV_PABOVE) {
      if (h.armed && ap > h.thr) { h.armed = false; fireHook(h, h.event); }
      else if (ap < h.thr * 0.95f) h.armed = true;
    } else if (h.event == EV_PBELOW) {
      if (h.armed && ap < h.thr) { h.armed = false; fireHook(h, h.event); }
      else if (ap > h.thr * 1.05f + 0.5f) h.armed = true;
    }
  }
#endif
  bool dirty = false;
  for (int c = 0; c < NCH; c++) if (CH[c].energyWh - CH[c].energySavedWh > 0.01) dirty = true;
  if (now - lastEnergySaveMs > 900000UL && dirty) saveEnergy();
#endif
}
void handleTemp() {
#if HAS_TEMP
  if (millis() - lastTempMs < 2000) return;
  lastTempMs = millis();
  int adc = analogRead(A0);
  if (adc <= 0 || adc >= 1023) return;
  double rt = adc * 32000.0 / (3379.2 - adc);   // 32k-Bruecke, Formel wie Tasmota
  if (rt <= 0) return;
  double t = 1.0 / (1.0 / 298.15 + log(rt / 10000.0) / 3350.0) - 273.15;
  tempC = isnan(tempC) ? t : tempC * 0.7f + t * 0.3f;
  if (!overtemp && tempC > cfg.tempLimit) {
#if IS_COVER
    coverStop("overtemp");
#else
    for (int c = 0; c < NCH; c++) setRelayC(c, false, "overtemp", 0);
#endif
    overtemp = true;
    setTrip(true);
    fireEvent(EV_OVERTEMP);
  } else if (overtemp && tempC < cfg.tempLimit - 10) overtemp = false;
#endif
}

// ======================= WLAN =======================
void startAP() {
  if (apActive) return;
  WiFi.mode(cfg.ssid.length() ? WIFI_AP_STA : WIFI_AP);
  staOn = cfg.ssid.length() > 0; staTryMs = millis();
  WiFi.softAPConfig(IPAddress(192, 168, 33, 1), IPAddress(192, 168, 33, 1), IPAddress(255, 255, 255, 0));
  WiFi.softAP(devId.c_str(), cfg.apPass.length() >= 8 ? cfg.apPass.c_str() : nullptr);
  dnsServer.start(53, "*", IPAddress(192, 168, 33, 1));
  apActive = true;
}

void stopAP() {
  if (!apActive) return;
  dnsServer.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  apActive = false;
  updateLed();
}

// Staerksten AP mit unserem Namen suchen (blockiert ca. 2 s). APs ohne Adresse/Netz meiden (netfallback.h).
bool pickBestAp() { return nf.pickAp(cfg.ssid, apBssid, apChan); }

// Ergebnis der Hintergrundsuche bei schwachem Empfang: deutlich besseren AP merken
void onRoamScan(int n) {
  int best = -1; int32_t br = -1000;
  for (int i = 0; i < n; i++)
    if (WiFi.SSID(i) == cfg.ssid && !nf.banned(WiFi.BSSID(i)) && WiFi.RSSI(i) > br) { best = i; br = WiFi.RSSI(i); }
  if (best >= 0 && WiFi.status() == WL_CONNECTED && memcmp(WiFi.BSSID(best), WiFi.BSSID(), 6) != 0
      && br >= WiFi.RSSI() + 8) {
    memcpy(apBssid, WiFi.BSSID(best), 6); apChan = WiFi.channel(best); apTarget = true;
    roamPending = true;
  }
  WiFi.scanDelete();
}

void startSTA(bool scan = true) {
  if (!cfg.ssid.length()) return;
  WiFi.hostname(devId);
  staStartMs = millis();
  NfAddr fb = nf.active ? nf.addr(cfg.ssid) : NfAddr();
  if (!cfg.staticIp && fb.ok()) {             // DHCP antwortet nicht: Ersatz-IP statisch
    WiFi.config(IPAddress(fb.ip), IPAddress(fb.gw), IPAddress(fb.mask), IPAddress(fb.dns ? fb.dns : fb.gw));
  } else if (cfg.staticIp) {
    IPAddress ip, gw, m, d;
    ip.fromString(cfg.ip); gw.fromString(cfg.gw); m.fromString(cfg.mask);
    if (!d.fromString(cfg.dns)) d = gw;
    WiFi.config(ip, gw, m, d);
  } else {
    WiFi.config(0U, 0U, 0U);
  }
#if HAS_HT
  if (!ht.session) {                          // Meldung: keine Suche – letzter AP, sonst irgendeiner mit dem Namen
    apTarget = !ht.wifiRetry && htApLoad();
    if (apTarget) WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str(), apChan, apBssid);
    else WiFi.begin(cfg.ssid, cfg.pass);
    return;
  }
#endif
  bool sw = nf.takeSwitch();                  // AP ohne Adresse/Netz gemieden: gezielt einen anderen nehmen
  if ((cfg.roam || sw) && (!scan || pickBestAp()) && apChan) {
    apTarget = true;
    WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str(), apChan, apBssid);
  } else {
    apTarget = false;
    WiFi.begin(cfg.ssid, cfg.pass);
  }
}

void onWifiUp() {
  configTime(cfg.tz.c_str(), cfg.sntp.c_str());
  bool mdnsWanted = true;
#if HAS_HT
  htApSave();
  mdnsWanted = ht.session;                    // Meldung: kein mDNS
#endif
  if (mdnsWanted && !mdnsUp && MDNS.begin(devId)) {
    MDNS.addService("http", "tcp", 80);
    MDNS.addService("shelly", "tcp", 80);
    MDNS.addServiceTxt("shelly", "tcp", "gen", "2");
    MDNS.addServiceTxt("shelly", "tcp", "app", DEV_APP);
    MDNS.addServiceTxt("shelly", "tcp", "ver", FW_VERSION);
    mdnsUp = true;
  }
  if (!bootEventSent) { bootEventSent = true; fireEvent("sys.boot"); }
}

void applyCand(size_t i);
bool mqLinkOk();
void handleWifi() {
  uint32_t now = millis();
  if (pendingReconnect) {
    pendingReconnect = false;
    WiFi.disconnect();
    wifiWasUp = false; wifiLostMs = now;
    if (apActive) WiFi.mode(WIFI_AP_STA);
    startSTA();
  }
  bool up = WiFi.status() == WL_CONNECTED;
  if (!candActive && nf.loop(!cfg.staticIp, up && (uint32_t)WiFi.localIP() != 0, cfg.ssid, mqLinkOk())) {
    LOGLN(nf.active ? "DHCP antwortet nicht: Ersatz-IP" : nf.switchAp ? "AP ohne Adresse/Netz: anderer AP" : "DHCP wieder da");
    pendingReconnect = true;
    return;
  }
  if (up && !cfg.staticIp && !nf.active && nf.noteLease(cfg.ssid)) nfSaveLease();
  garp.loop(up && (uint32_t)WiFi.localIP() != 0);
  if (candActive) {                          // erster Start: Kandidaten der Reihe nach probieren
    if (!candStartMs) candStartMs = now;
    if (up) { candActive = false; saveCfg(); wifiCands.clear(); }
    else if (now - candStartMs > 25000UL) {
      if (candIdx + 1 < wifiCands.size()) { applyCand(++candIdx); candStartMs = now; pendingReconnect = true; return; }
      candActive = false; applyCand(0); saveCfg();   // keiner passte: ersten behalten, Zugangspunkt folgt
    }
  }
  if (roamPending) {                         // deutlich staerkeren AP gefunden: direkt wechseln
    roamPending = false; roamCount++;
    wifiWasUp = false; wifiLostMs = now;
    startSTA(false);
    return;
  }
  if (up && cfg.roam && cfg.ssid.length() && !apActive && now - wifiUpMs > 60000UL && now - lastRoamCheck > 300000UL) {
    lastRoamCheck = now;
    if (WiFi.RSSI() < cfg.roamRssi) WiFi.scanNetworksAsync(onRoamScan, false);
  }
  if (up) {
    if (!wifiWasUp) { wifiWasUp = true; wifiUpMs = now; onWifiUp(); }
    if (apActive && now - wifiUpMs > 120000UL) stopAP();
  } else {
    if (wifiWasUp) { wifiWasUp = false; wifiLostMs = now; }
    // An einen bestimmten AP gebunden und der ist seit 30 s weg: neu suchen (sonst bliebe er an diesem AP
    // haengen). wifiLostMs bleibt stehen, damit nach 60 s ohne WLAN trotzdem der Zugangspunkt kommt.
    if (apTarget && !apActive && !candActive && cfg.ssid.length() && now - wifiLostMs > 30000UL
        && now - staStartMs > 30000UL) {
      WiFi.disconnect();
      startSTA();
      return;
    }
    if (!apActive && (!cfg.ssid.length() || (now - wifiLostMs > 60000UL && !candActive))) startAP();
    // Zugangspunkt erreichbar halten: Beim Suchen nach dem Heim-WLAN springt der ESP8266 durch die Kanaele,
    // der AP ist dann kaum zu finden. Deshalb STA nur alle 3 min fuer 30 s versuchen – und nie, solange
    // jemand mit dem AP verbunden ist.
    if (apActive && cfg.ssid.length()) {
      bool client = WiFi.softAPgetStationNum() > 0;
      if (staOn && (client || now - staTryMs > 30000UL)) { WiFi.mode(WIFI_AP); staOn = false; staTryMs = now; }
      else if (!staOn && !client && now - staTryMs > 180000UL) { WiFi.mode(WIFI_AP_STA); startSTA(); staOn = true; staTryMs = now; }
    }
  }
}

// ======================= Auto-Update =======================
// update.json (im Repo-Hauptverzeichnis):
// {"version":"1.4.0","files":{"pagurus-1pm":{"url":"bin/pagurus-1pm.bin","sha256":"…"}, …}}
// Relative URLs werden relativ zur update.json aufgeloest.
String updAvailVer, updAvailUrl, updAvailSha, updLastErr, updState = "idle";
#if FLASH_1M
#include "upd_handoff.h"
String updLoaderUrl, updLoaderSha;      // 1 MB: Zwischenschritt ueber den Loader
#endif
time_t updLastCheck = 0;
bool updPendingInstall = false, updPendingCheck = false;
String updManualUrl;
uint32_t updNextTryMs = 0, updBootCheckMs = 120000;
int updDoneDay = -1;

int verCmp(const String& a, const String& b) {
  int ia = 0, ib = 0;
  for (int k = 0; k < 3; k++) {
    long va = 0, vb = 0;
    while (ia < (int)a.length() && isdigit(a[ia])) va = va * 10 + (a[ia++] - '0');
    while (ib < (int)b.length() && isdigit(b[ib])) vb = vb * 10 + (b[ib++] - '0');
    if (va != vb) return va < vb ? -1 : 1;
    if (ia < (int)a.length()) ia++;
    if (ib < (int)b.length()) ib++;
  }
  return 0;
}

String resolveUrl(const String& base, const String& rel) {
  if (rel.startsWith("http://") || rel.startsWith("https://")) return rel;
  int q = base.lastIndexOf('/');
  return (q > 8 ? base.substring(0, q + 1) : base + "/") + rel;
}

// Oeffnet HTTP(S)-Verbindung; Client muss bis http.end() leben
void tlsFreeRam();
bool updOpen(HTTPClient& http, std::unique_ptr<WiFiClient>& cl, const String& url) {
  if (url.startsWith("https://")) {
    // TLS braucht ca. 27 KB Heap (16 KB Empfangspuffer, Kontext, 6 KB BearSSL-Stack). Beim Dimmer 2 reichte das
    // nicht – eine fehlgeschlagene Reservierung endete in einem Absturz (StoreProhibited). Darum vorher MQTT
    // trennen (Puffer + TCP) und abbrechen statt abstuerzen, wenn es trotzdem nicht reicht.
    tlsFreeRam();
    if (ESP.getFreeHeap() < TLS_MIN_HEAP || ESP.getMaxFreeBlockSize() < 17500) return false;
    auto* sc = new BearSSL::WiFiClientSecure();
    sc->setInsecure();            // Zertifikat wird nicht geprueft – Integritaet ueber SHA-256
    sc->setBufferSizes(16384, 512);
    cl.reset(sc);
  } else cl.reset(new WiFiClient());
  http.setTimeout(15000);
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  if (!http.begin(*cl, url)) return false;
  http.setUserAgent("PagurusOS/" FW_VERSION);
  if (cfg.updToken.length()) http.addHeader("Authorization", "token " + cfg.updToken);
  return true;
}

bool updCheck() {
  updLastErr = "";
  if (!cfg.updUrl.length()) { updLastErr = "Keine Update-URL"; return false; }
  if (WiFi.status() != WL_CONNECTED) { updLastErr = "Kein WLAN"; return false; }
  // Nur "version" und den eigenen Eintrag direkt aus dem Datenstrom lesen – die ganze Datei als String
  // braucht neben dem TLS-Puffer zu viel zusammenhaengenden RAM (v. a. RF Bridge/1 MB) und kam dann
  // abgeschnitten an ("update.json ungültig"). Bis zu 3 Versuche.
  JsonDocument filter;
  filter["version"] = true;
  filter["files"][DEV_VARIANT] = true;
  JsonDocument d;
  for (int attempt = 1; ; attempt++) {
    HTTPClient http; std::unique_ptr<WiFiClient> cl;
    if (!updOpen(http, cl, cfg.updUrl)) { updLastErr = "URL ungültig oder zu wenig RAM für HTTPS (" + String(ESP.getFreeHeap()) + " B)"; return false; }
    http.useHTTP10(true);                       // kein Chunked-Encoding im Datenstrom
    int code = http.GET();
    if (code == 200) {
      d.clear();
      DeserializationError e = deserializeJson(d, http.getStream(), DeserializationOption::Filter(filter));
      http.end();
      if (!e) break;
      updLastErr = String("update.json ungültig (") + e.c_str() + ", RAM " + String(ESP.getMaxFreeBlockSize()) + " B)";
    } else {
      http.end();
      updLastErr = "update.json: HTTP " + String(code);
    }
    if (attempt >= 3) return false;
    delay(500); yield();
  }
  updLastErr = "";
  JsonVariantConst f = d["files"][DEV_VARIANT];
  updLastCheck = time(nullptr);
  updAvailVer = ""; updAvailUrl = ""; updAvailSha = "";
  String ver = jstr(d["version"], "");
  if (!ver.length() || !f["url"].is<const char*>()) { updLastErr = "Keine Datei für " DEV_VARIANT; return false; }
#if FLASH_1M
  if (f["loader"].is<const char*>()) {
    updLoaderUrl = resolveUrl(cfg.updUrl, f["loader"].as<const char*>());
    updLoaderSha = jstr(f["loader_sha256"], ""); updLoaderSha.toLowerCase();
  }
#endif
  if (verCmp(ver, FW_VERSION) > 0) {
    updAvailVer = ver;
    updAvailUrl = resolveUrl(cfg.updUrl, f["url"].as<const char*>());
    updAvailSha = jstr(f["sha256"], "");
    updAvailSha.toLowerCase();
  }
  return true;
}

// Laedt und flasht; prueft SHA-256 vor dem Aktivieren. Gibt Fehlertext zurueck oder "".
// Update auch bei eingeschaltetem Relais: der Relais-Pin bleibt ueber den Neustart gehalten (resetPins)
#define UPD_RELAY_BLOCKS 0

String updFlash(const String& url, const String& sha);
String updInstall(const String& url, const String& sha) {
  if (UPD_RELAY_BLOCKS && CH[0].on) return "Relais ist an – Update nur bei ausgeschaltetem Relais";
#if FLASH_1M
  // 1 MB Flash: neue Firmware passt nicht neben die laufende. Erst den Pagurus Loader installieren;
  // er laedt nach dem Neustart die eigentliche Datei (Adresse und SHA-256 im RTC-Speicher).
  // Einstellungen (LittleFS) bleiben dabei erhalten.
  if (!updLoaderUrl.length()) updCheck();
  if (!updLoaderUrl.length()) return "update.json nennt keinen Loader für 1-MB-Geräte";
  if (url.length() >= sizeof(UpdHandoff::url)) return "URL zu lang";
  UpdHandoff h; memset(&h, 0, sizeof h);
  h.magic = UPD_MAGIC;
  updHexToSha(sha, h.sha);
  strncpy(h.url, url.c_str(), sizeof h.url - 1);
  String e = updFlash(updLoaderUrl, updLoaderSha);
  if (e.length()) return "Loader: " + e;
  updHandoffWrite(h);
  // Der Loader kennt nur den WLAN-Speicher des ESP – aktuelle Zugangsdaten dort ablegen
  if (cfg.ssid.length()) {
    struct station_config sc; memset(&sc, 0, sizeof sc);
    strncpy((char*)sc.ssid, cfg.ssid.c_str(), sizeof sc.ssid);
    strncpy((char*)sc.password, cfg.pass.c_str(), sizeof sc.password - 1);
    wifi_station_set_config(&sc);
  }
  updState = "loader";
  return "";
#else
  return updFlash(url, sha);
#endif
}

// Fehlgeschlagenes Update verwerfen. end(false) verwirft nur ein UNVOLLSTAENDIGES Image; ein vollstaendiges mit
// falscher SHA-256 wird trotzdem abgeschlossen und der eboot-Kopierbefehl gesetzt. Ein spaeter abgebrochener
// Download ueberschreibt dann den Zwischenbereich, beim Neustart kopiert eboot ein Mischimage und das Geraet startet
// nicht mehr. Darum den Kopierbefehl immer loeschen (auch vor jedem neuen Update).
void updDiscard() { Update.end(false); eboot_command_clear(); }

String updFlash(const String& url, const String& sha) {
  updState = "downloading";
  HTTPClient http; std::unique_ptr<WiFiClient> cl;
  if (!updOpen(http, cl, url)) { updState = "idle"; return "URL ungültig oder zu wenig RAM für HTTPS"; }
  int code = http.GET();
  if (code != 200) { http.end(); updState = "idle"; return "Download: HTTP " + String(code); }
  int len = http.getSize();
  if (len <= 0) { http.end(); updState = "idle"; return "Unbekannte Dateigröße"; }
  eboot_command_clear();
  if (!Update.begin(len)) { http.end(); updState = "idle"; return "Zu wenig Platz für Update"; }
  br_sha256_context ctx; br_sha256_init(&ctx);
  WiFiClient* st = http.getStreamPtr();
  uint8_t buf[1024];
  int left = len;
  uint32_t last = millis();
  while (left > 0 && millis() - last < 20000) {
    size_t av = st->available();
    if (!av) { if (!http.connected()) break; delay(1); continue; }
    int n = st->readBytes(buf, av > sizeof(buf) ? sizeof(buf) : av);
    if (n <= 0) continue;
    br_sha256_update(&ctx, buf, n);
    if (Update.write(buf, n) != (size_t)n) break;
    left -= n; last = millis();
    yield();
  }
  http.end();
  if (left > 0) { updDiscard(); updState = "idle"; return "Download abgebrochen"; }
  uint8_t h[32]; br_sha256_out(&ctx, h);
  char hex[65]; for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", h[i]);
  if (sha.length() && sha != hex) { updDiscard(); updState = "idle"; return "SHA-256 stimmt nicht – Update verworfen"; }
  if (!Update.end(true)) { updState = "idle"; return "Flash-Fehler " + String(Update.getError()); }
  updState = "done";
  rebootAt = millis() + 500;
  return "";
}

// Zeitplan: Pruefung kurz nach dem Start und einmal taeglich zur eingestellten Stunde
void handleUpdate() {
  uint32_t now = millis();
  if (updPendingCheck) { updPendingCheck = false; updCheck(); }
  if (updPendingInstall) {
    updPendingInstall = false;
    // Vor dem Installieren immer frisch pruefen: alte Treffer zeigen sonst auf eine inzwischen ersetzte
    // Datei in bin/ (SHA-256 passt nicht mehr -> Update wird jedes Mal verworfen)
    // Pruefung fehlgeschlagen (WLAN, HTTP): nicht mit dem alten Treffer installieren
    if (!updManualUrl.length()) {
      if (!updCheck()) return;
      if (!updAvailVer.length()) { updLastErr = "Keine neuere Version"; return; }
    }
    String url = updManualUrl.length() ? updManualUrl : updAvailUrl;
    String sha = updManualUrl.length() ? String("") : updAvailSha;
    updManualUrl = "";
#if HAS_HT
    htExtend(300);                              // H&T: Strom muss das ganze Update ueber bleiben
#endif
    if (url.length()) { updLastErr = updInstall(url, sha); }
    return;
  }
  if (cfg.updMode == "off" || WiFi.status() != WL_CONNECTED) return;
#if HAS_HT
  if (!ht.session) return;                    // Meldung: keine Update-Pruefung (Batterie)
#endif
  if (updBootCheckMs && now > updBootCheckMs) { updBootCheckMs = 0; updCheck(); }
  if (!validTime()) return;
  time_t t = time(nullptr); struct tm lt; localtime_r(&t, &lt);
  if (lt.tm_hour == cfg.updHour && lt.tm_yday != updDoneDay && (int32_t)(now - updNextTryMs) >= 0) {
    updNextTryMs = now + 600000UL;              // alle 10 min erneut, solange die Stunde laeuft
    updCheck();                                 // immer neu: update.json kann sich seit dem letzten Mal geaendert haben
    if (updAvailVer.length() && cfg.updMode == "install") {
      updLastErr = updInstall(updAvailUrl, updAvailSha);
    }
    if (!updAvailVer.length() || cfg.updMode != "install") updDoneDay = lt.tm_yday;
  }
}

#if HAS_ALEXA
#include "alexa.h"
#endif

// ======================= Status-Objekte =======================
void deviceInfo(JsonObject o) {
  if (cfg.name.length()) o["name"] = cfg.name; else o["name"] = nullptr;
  o["id"] = devId; o["mac"] = macStr; o["slot"] = 0;
  o["model"] = DEV_MODEL_STR; o["gen"] = 2;
  o["fw_id"] = String("pagurus-os/") + FW_VERSION;
  o["ver"] = FW_VERSION; o["app"] = DEV_APP;
  o["auth_en"] = cfg.authPass.length() > 0;
  if (cfg.authPass.length()) o["auth_domain"] = devId; else o["auth_domain"] = nullptr;
  o["type"] = GEN1_TYPE;   // fuer Gen1-Clients
#if HAS_WS
  o["ws"] = true;          // /rpc per WebSocket (Cloud nutzt dann den schnellsten Weg)
#endif
#if HAS_RULES
  rulesInfo(o);            // Regeln im Geraet: Hoechstzahl + Stand (rules_rev) fuer die Cloud
#endif
}

void switchStatus(JsonObject o, int c = 0) {
  Chan& k = CH[c];
  o["id"] = c; o["source"] = k.src; o["output"] = k.on;
#if IS_METER
  o["meter_only"] = true;
  o["tripped"] = !k.on;
#endif
  if (k.tAct) {
    o["timer_started_at"] = (long)k.tStartedAt;
    o["timer_duration"] = k.tDurMs / 1000.0;
  }
#if HAS_PM
  o["apower"] = r1(k.apower);
#if HAS_CF1 || PM_ADE || PM_CSE
  if (!isnan(k.avolt)) o["voltage"] = k.avolt;
  if (!isnan(k.acurr)) o["current"] = k.acurr;
  if (!isnan(k.avolt) && !isnan(k.acurr) && k.avolt * k.acurr > 1) {
    float pf = isnan(k.pf) ? k.apower / (k.avolt * k.acurr) : k.pf; o["pf"] = roundf((pf > 1 ? 1 : pf) * 100) / 100;
  }
  if (!isnan(k.freq)) o["freq"] = k.freq;
#endif
  JsonObject e = o["aenergy"].to<JsonObject>();
  e["total"] = r3(k.energyWh);
  JsonArray bm = e["by_minute"].to<JsonArray>();
  for (int i = 0; i < 3; i++) bm.add(r3(k.byMinute[i]));
  e["minute_ts"] = (long)minuteTs;
#endif
#if HAS_TEMP
  if (!isnan(tempC)) {
    JsonObject t = o["temperature"].to<JsonObject>();
    t["tC"] = r1(tempC); t["tF"] = r1(tempC * 1.8f + 32);
  }
#endif
  if (overtemp || k.overpower || ((PM_ADE || PM_CSE) && !pmOk())) {
    JsonArray er = o["errors"].to<JsonArray>();
    if (overtemp) er.add("overtemp");
    if (k.overpower) er.add("overpower");
    if ((PM_ADE || PM_CSE) && !pmOk()) er.add("pm_no_response");
  }
}

void switchConfig(JsonObject o, int c = 0) {
  ChCfg& kc = cfg.ch[c];
  o["id"] = c;
  if (kc.name.length()) o["name"] = kc.name; else o["name"] = nullptr;
  o["in_mode"] = kc.inMode; o["initial_state"] = kc.initial;
#if IS_METER
  o["meter_only"] = true;
#endif
  o["auto_on"] = kc.autoOn; o["auto_on_delay"] = kc.autoOnDelay;
  o["auto_off"] = kc.autoOff; o["auto_off_delay"] = kc.autoOffDelay;
#if HAS_PM
  o["power_limit"] = kc.powerLimit;
  JsonObject pc = o["pm_calibration"].to<JsonObject>();
  pc["factor"] = pcalOf(c); pc["source"] = cfg.calSrc; pc["default"] = PWR_CAL_DEFAULT;
#if HAS_CF1 || PM_ADE || PM_CSE
  pc["voltage_factor"] = cfg.vCal; pc["current_factor"] = icalOf(c);
#endif
#endif
#if HAS_TEMP
  o["temp_limit"] = cfg.tempLimit;
#endif
}

#if HAS_EM
// ---- Shelly 3EM: em:0 und emdata:0 wie Shelly Pro 3EM (Feldnamen a_/b_/c_ …) ----
static const char* EM_PH[3] = {"a_", "b_", "c_"};
static float emRound(float v, float m) { return roundf(v * m) / m; }
static void emPut(JsonObject o, const String& k, float v, float m) { if (isnan(v)) o[k] = nullptr; else o[k] = emRound(v, m); }
float emPf(const em7880::Phase& p) {               // cos φ = |P| / S, Vorzeichen wie P (negativ = Einspeisung)
  if (isnan(p.w) || isnan(p.va) || fabsf(p.va) < 1) return 0;
  float pf = fabsf(p.w) / fabsf(p.va);
  if (pf > 1) pf = 1;
  return p.w < 0 ? -pf : pf;
}
void emStatus(JsonObject o) {
  o["id"] = 0;
  bool ok = em7880::ok();
  float tA = 0, tW = 0, tVA = 0;
  for (int k = 0; k < 3; k++) {
    const em7880::Phase& p = em7880::ph[k];
    String pre = EM_PH[k];
    emPut(o, pre + "current", ok ? p.a : NAN, 1000);
    emPut(o, pre + "voltage", ok ? p.v : NAN, 10);
    emPut(o, pre + "act_power", ok ? p.w : NAN, 10);
    emPut(o, pre + "aprt_power", ok ? p.va : NAN, 10);
    emPut(o, pre + "pf", ok ? emPf(p) : NAN, 100);
    emPut(o, pre + "freq", ok ? p.hz : NAN, 10);
    if (ok) { tA += isnan(p.a) ? 0 : p.a; tW += isnan(p.w) ? 0 : p.w; tVA += isnan(p.va) ? 0 : p.va; }
  }
  o["n_current"] = nullptr;
  emPut(o, "total_current", ok ? tA : NAN, 1000);
  emPut(o, "total_act_power", ok ? tW : NAN, 10);
  emPut(o, "total_aprt_power", ok ? tVA : NAN, 10);
  o["user_calibrated_phase"].to<JsonArray>();
  if (!ok) o["errors"].to<JsonArray>().add("power_meter_failure");
}
void emDataStatus(JsonObject o) {
  o["id"] = 0;
  double ta = 0, tr = 0;
  for (int k = 0; k < 3; k++) {
    String pre = EM_PH[k];
    o[pre + "total_act_energy"] = r3(em7880::ph[k].act);
    o[pre + "total_act_ret_energy"] = r3(em7880::ph[k].ret);
    ta += em7880::ph[k].act; tr += em7880::ph[k].ret;
  }
  o["total_act"] = r3(ta); o["total_act_ret"] = r3(tr);
}
void emConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.emName.length()) o["name"] = cfg.emName; else o["name"] = nullptr;
  o["blink_mode_selector"] = "active_energy"; o["phase_selector"] = "all";
  o["monitor_phase_sequence"] = false; o["ct_type"] = "120A";
  JsonObject pc = o["pm_calibration"].to<JsonObject>();
  pc["source"] = em7880::calSrc; pc["freq_60hz"] = em7880::cal.f60;
}
#endif
#if HAS_LIGHT
void cctStatus(JsonObject o) {
  o["id"] = 0; o["source"] = CH[0].src; o["output"] = CH[0].on;
  o["brightness"] = lBri;
#if IS_RGBW
  JsonArray c = o["rgb"].to<JsonArray>(); c.add(lRgb[0]); c.add(lRgb[1]); c.add(lRgb[2]);
  o["white"] = lWhite;
#else
  o["ct"] = lCt;
#endif
  if (nightOn) o["night_mode"] = true;
  if (CH[0].tAct) { o["timer_started_at"] = (long)CH[0].tStartedAt; o["timer_duration"] = CH[0].tDurMs / 1000.0; }
}
void cctConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.ch[0].name.length()) o["name"] = cfg.ch[0].name; else o["name"] = nullptr;
#if HAS_INPUT
  o["in_mode"] = cfg.ch[0].inMode;
#endif
  o["initial_state"] = cfg.ch[0].initial;
  o["auto_on"] = cfg.ch[0].autoOn; o["auto_on_delay"] = cfg.ch[0].autoOnDelay;
  o["auto_off"] = cfg.ch[0].autoOff; o["auto_off_delay"] = cfg.ch[0].autoOffDelay;
  o["transition_duration"] = cfg.transition;
#if !IS_RGBW
  JsonObject r = o["ct_range"].to<JsonObject>(); r["min"] = 2700; r["max"] = 6500;
  o["ct_invert"] = cfg.ctInvert;
#endif
  JsonObject nm = o["night_mode"].to<JsonObject>();
  nm["enable"] = cfg.nightEn; nm["brightness"] = cfg.nightBri;
  JsonArray ab = nm["active_between"].to<JsonArray>(); ab.add(cfg.nightFrom); ab.add(cfg.nightTo);
}
#endif
#if HAS_DIM
void lightStatus(JsonObject o) {
  o["id"] = 0; o["source"] = CH[0].src; o["output"] = CH[0].on;
  o["brightness"] = lBri;
  if (CH[0].tAct) { o["timer_started_at"] = (long)CH[0].tStartedAt; o["timer_duration"] = CH[0].tDurMs / 1000.0; }
  if (fadeMs || rampDir) o["transition"]["target"]["brightness"] = CH[0].on ? lBri : 0;
  o["apower"] = r1(CH[0].apower);
  if (!isnan(CH[0].avolt)) o["voltage"] = CH[0].avolt;
  if (!isnan(CH[0].acurr)) o["current"] = CH[0].acurr;
  JsonObject e = o["aenergy"].to<JsonObject>();
  e["total"] = r3(CH[0].energyWh);
  JsonArray bm = e["by_minute"].to<JsonArray>();
  for (int i = 0; i < 3; i++) bm.add(r3(CH[0].byMinute[i]));
  e["minute_ts"] = (long)minuteTs;
  if (!isnan(tempC)) { JsonObject t = o["temperature"].to<JsonObject>(); t["tC"] = r1(tempC); t["tF"] = r1(tempC * 1.8f + 32); }
  if (overtemp || CH[0].overpower || !stmd.online) {
    JsonArray er = o["errors"].to<JsonArray>();
    if (overtemp) er.add("overtemp");
    if (CH[0].overpower) er.add("overpower");
    if (!stmd.online) er.add("stm_no_response");
  }
  o["calibrated"] = stmd.calValid;
  if (dcalRun || dcal.st || dcal.progress || dcal.err.length()) {
    JsonObject c = o["calibration"].to<JsonObject>();
    c["running"] = dcalRun; c["progress"] = dcal.progress;
    if (dcal.err.length()) c["error"] = dcal.err;
  }
}
void lightConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.ch[0].name.length()) o["name"] = cfg.ch[0].name; else o["name"] = nullptr;
  o["in_mode"] = cfg.ch[0].inMode; o["initial_state"] = cfg.ch[0].initial;
  o["auto_on"] = cfg.ch[0].autoOn; o["auto_on_delay"] = cfg.ch[0].autoOnDelay;
  o["auto_off"] = cfg.ch[0].autoOff; o["auto_off_delay"] = cfg.ch[0].autoOffDelay;
  o["transition_duration"] = cfg.transition;
  JsonArray rm = o["range_map"].to<JsonArray>(); rm.add(cfg.dimMin); rm.add(cfg.dimMax);
  o["leading_edge"] = cfg.leadEdge;
  o["fade_rate"] = cfg.stmFade; o["button_fade_rate"] = cfg.btnFade;
  JsonObject nm = o["night_mode"].to<JsonObject>();
  nm["enable"] = cfg.nightEn; nm["brightness"] = cfg.nightBri;
  JsonArray ab = nm["active_between"].to<JsonArray>(); ab.add(cfg.nightFrom); ab.add(cfg.nightTo);
  o["power_limit"] = cfg.ch[0].powerLimit; o["temp_limit"] = cfg.tempLimit;
  JsonObject pc = o["pm_calibration"].to<JsonObject>();
  pc["factor"] = cfg.pwrCal; pc["source"] = cfg.calSrc; pc["default"] = PWR_CAL_DEFAULT;
}
void stmInfo(JsonObject o) {
  o["proto"] = stmd.protoName(); o["online"] = stmd.online;
  if (stmd.proto != stmd.NONE) o["version"] = String(stmd.verMaj) + "." + String(stmd.verMin);
  o["brightness_raw"] = stmd.bri; o["power_raw_w"] = r1(stmd.pW);
  o["power_format"] = stmd.proto == stmd.OPEN ? "open" : (stmd.pwrFmt20 ? "w20" : "auto");
  String hex;
  for (int i = 0; i < stmd.pollLen; i++) { char b[4]; snprintf(b, sizeof b, "%02X ", stmd.pollRaw[i]); hex += b; }
  hex.trim();
  o["state_raw"] = hex;
  o["frames"] = stmd.frames; o["bad_frames"] = stmd.badFrames;
  o["tables"] = stmd.tables;
  JsonArray lg = o["log"].to<JsonArray>();
  for (int i = 0; i < stmd.logCnt; i++) {
    auto& e = stmd.log[(stmd.logPos + StmDimmer<HardwareSerial>::LOG_N - stmd.logCnt + i) % StmDimmer<HardwareSerial>::LOG_N];
    String h = String(e.ms) + (e.tx ? " > " : " < ");
    char b[8]; snprintf(b, sizeof b, "%02X/%u:", e.cmd, e.len); h += b;
    for (int k = 0; k < e.n; k++) { snprintf(b, sizeof b, " %02X", e.d[k]); h += b; }
    lg.add(h);
  }
}
#endif
#if IS_COVER
void coverStatus(JsonObject o) {
  o["id"] = 0; o["source"] = cvSrc; o["state"] = CV_NAMES[cvState];
  o["apower"] = r1(coverPower());
  if (!isnan(CH[0].avolt)) o["voltage"] = CH[0].avolt;
  float cur = (isnan(CH[0].acurr) ? 0 : CH[0].acurr) + (isnan(CH[1].acurr) ? 0 : CH[1].acurr);
  o["current"] = roundf(cur * 1000) / 1000;
  float pf = !isnan(CH[0].pf) ? CH[0].pf : CH[1].pf;
  if (!isnan(pf) && coverMoving()) o["pf"] = pf;
  if (!isnan(CH[0].freq)) o["freq"] = CH[0].freq;
  JsonObject e = o["aenergy"].to<JsonObject>();
  e["total"] = r3(CH[0].energyWh + CH[1].energyWh);
  JsonArray bm = e["by_minute"].to<JsonArray>();
  for (int i = 0; i < 3; i++) bm.add(r3(CH[0].byMinute[i] + CH[1].byMinute[i]));
  e["minute_ts"] = (long)minuteTs;
  if (!isnan(tempC)) { JsonObject t = o["temperature"].to<JsonObject>(); t["tC"] = r1(tempC); t["tF"] = r1(tempC * 1.8f + 32); }
  o["pos_control"] = cvPosControl();
  if (cvPosControl()) {
    float p = cvLivePos();
    if (isnan(p)) o["current_pos"] = nullptr; else o["current_pos"] = (int)lroundf(p);
    if (!isnan(cvTarget)) o["target_pos"] = (int)lroundf(cvTarget);
  }
  if (coverMoving()) {
    o["move_timeout"] = cvMaxMs / 1000.0;
    o["move_started_at"] = (long)cvStartedAt;
  }
  o["last_direction"] = cvLastDir > 0 ? "open" : (cvLastDir < 0 ? "close" : (const char*)nullptr);
  if (overtemp || cvOverpower || cvObstructed || !pmOk()) {
    JsonArray er = o["errors"].to<JsonArray>();
    if (overtemp) er.add("overtemp");
    if (cvOverpower) er.add("overpower");
    if (cvObstructed) er.add("obstruction");
    if (!pmOk()) er.add("pm_no_response");
  }
}
void coverConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.ch[0].name.length()) o["name"] = cfg.ch[0].name; else o["name"] = nullptr;
  o["in_mode"] = cfg.ch[0].inMode; o["initial_state"] = cfg.ch[0].initial;
  o["power_limit"] = cfg.ch[0].powerLimit;
  o["maxtime_open"] = cfg.cvMaxOpen; o["maxtime_close"] = cfg.cvMaxClose;
  o["swap_inputs"] = cfg.cvSwapIn; o["invert_directions"] = cfg.cvInvert;
  JsonObject m = o["motor"].to<JsonObject>();
  m["idle_power_thr"] = cfg.cvIdleThr; m["idle_confirm_period"] = cfg.cvIdleConf;
  JsonObject ob = o["obstruction_detection"].to<JsonObject>();
  ob["enable"] = cfg.cvObst; ob["direction"] = "both"; ob["action"] = cfg.cvObstAction;
  ob["power_thr"] = cfg.cvObstThr; ob["holdoff"] = cfg.cvObstHold;
  JsonObject pc = o["pos_calibration"].to<JsonObject>();
  pc["open_time"] = cfg.cvTOpen; pc["close_time"] = cfg.cvTClose;
  o["temp_limit"] = cfg.tempLimit;
  JsonArray cal = o["pm_calibration"].to<JsonArray>();
  for (int c = 0; c < 2; c++) {
    JsonObject k = cal.add<JsonObject>();
    k["factor"] = pcalOf(c); k["current_factor"] = icalOf(c);
  }
}
#endif
void inputStatus(JsonObject o) { o["id"] = 0; o["state"] = inState; }
#if HAS_IN2
void input2Status(JsonObject o) { o["id"] = 1; o["state"] = in2State; }
void input2Config(JsonObject o) {
  o["id"] = 1;
  if (cfg.in2Name.length()) o["name"] = cfg.in2Name; else o["name"] = nullptr;
  o["type"] = cfg.in2Type; o["invert"] = cfg.in2Invert; o["filter"] = cfg.inFilter;
}
#endif
#if HAS_IN3
void input3Status(JsonObject o) { o["id"] = 2; o["state"] = in3State; }
void input3Config(JsonObject o) {
  o["id"] = 2;
  if (cfg.in3Name.length()) o["name"] = cfg.in3Name; else o["name"] = nullptr;
  o["type"] = cfg.in3Type; o["invert"] = cfg.in3Invert; o["filter"] = cfg.inFilter;
}
#endif
#if HAS_ADDON
void addonStatus(JsonObject o) { o["id"] = 100; o["state"] = exState; }
void addonConfig(JsonObject o) {
  o["id"] = 100;
  if (cfg.exName.length()) o["name"] = cfg.exName; else o["name"] = nullptr;
  o["type"] = cfg.exType; o["invert"] = cfg.exInvert;
  o["addon_out_invert"] = cfg.exOutLow; o["relay_action"] = cfg.exRelay;
}
static void nOrNull(JsonObject o, const char* k, float v) { if (isnan(v)) o[k] = nullptr; else o[k] = v; }
void xtStatus(JsonObject o, int i) {
  o["id"] = 100 + i;
  float t = xst[i].tC;
  if (isnan(t)) { o["tC"] = nullptr; o["tF"] = nullptr; }
  else { o["tC"] = r1(t); o["tF"] = r1(t * 1.8f + 32); }
  if (xst[i].fails >= 3) o["errors"].to<JsonArray>().add("read");
}
void xhStatus(JsonObject o) {
  o["id"] = 100;
  if (isnan(xhRh)) o["rh"] = nullptr; else o["rh"] = r1(xhRh);
  if (xhFails >= 3) o["errors"].to<JsonArray>().add("read");
}
void xtConfig(JsonObject o, int i) {
  const XTemp& c = cfg.xt[i];
  o["id"] = 100 + i;
  if (c.name.length()) o["name"] = c.name; else o["name"] = nullptr;
  o["report_thr_C"] = c.thr; o["offset_C"] = c.offset;
  if (exKind == 1) o["addr"] = c.addr;
  nOrNull(o, "over_thr_C", c.overThr); o["over_act"] = c.overAct;     // Temperatur-Automatik (Pagurus, wie Gen1)
  nOrNull(o, "under_thr_C", c.underThr); o["under_act"] = c.underAct;
}
void xhConfig(JsonObject o) {
  o["id"] = 100;
  if (cfg.xhName.length()) o["name"] = cfg.xhName; else o["name"] = nullptr;
  o["report_thr"] = cfg.xhThr; o["offset"] = cfg.xhOffset;
}
bool xtActive(int i) { return exKind == 1 ? cfg.xt[i].addr.length() > 0 : exKind == 2 && i == 0; }
// Status bzw. Einstellungen aller aktiven Add-on-Komponenten (input:100 oder Fuehler)
void addonAll(JsonObject o, bool config) {
  if (exKind == 0) { if (config) addonConfig(o["input:100"].to<JsonObject>()); else addonStatus(o["input:100"].to<JsonObject>()); return; }
  for (int i = 0; i < XS_MAX; i++) if (xtActive(i)) {
    JsonObject t = o[String("temperature:") + (100 + i)].to<JsonObject>();
    if (config) xtConfig(t, i); else xtStatus(t, i);
  }
  if (exKind == 2) { JsonObject h = o["humidity:100"].to<JsonObject>(); if (config) xhConfig(h); else xhStatus(h); }
}
// Einzelne Komponente; false = gibt es nicht (bzw. gerade nicht aktiv)
bool addonComp(const String& comp, JsonObject o) {
  if (comp == "input:100") { if (exKind) return false; addonStatus(o); return true; }
  if (comp.startsWith("temperature:")) { int i = comp.substring(12).toInt() - 100; if (i < 0 || i >= XS_MAX || !xtActive(i)) return false; xtStatus(o, i); return true; }
  if (comp == "humidity:100" && exKind == 2) { xhStatus(o); return true; }
  return false;
}
const char* exKindName() { return exKind == 1 ? "ds18b20" : exKind == 2 ? "dht22" : "input"; }
#endif
void inputConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.inName.length()) o["name"] = cfg.inName; else o["name"] = nullptr;
  o["type"] = cfg.inType; o["invert"] = cfg.inInvert; o["filter"] = cfg.inFilter;
}

void sysStatus(JsonObject o) {
  o["mac"] = macStr; o["restart_required"] = false;
  if (validTime()) {
    time_t t = time(nullptr); struct tm lt; localtime_r(&t, &lt);
    char b[6]; snprintf(b, sizeof b, "%02d:%02d", lt.tm_hour, lt.tm_min);
    o["time"] = b; o["unixtime"] = (long)t;
  } else { o["time"] = nullptr; o["unixtime"] = nullptr; }
  o["uptime"] = millis() / 1000;
  o["reset_reason"] = ESP.getResetReason();
  o["ram_size"] = 81920; o["ram_free"] = ESP.getFreeHeap(); o["ram_max_block"] = ESP.getMaxFreeBlockSize();
  { rst_info* ri = ESP.getResetInfoPtr();
    if (ri && ri->reason == REASON_EXCEPTION_RST) {
      char b[48]; snprintf(b, sizeof b, "cause %u epc1 0x%08x addr 0x%08x", ri->exccause, ri->epc1, ri->excvaddr);
      o["reset_info"] = b;
    } }
  FSInfo fi; LittleFS.info(fi);
  o["fs_size"] = fi.totalBytes; o["fs_free"] = fi.totalBytes - fi.usedBytes;
  o["flash_size"] = ESP.getFlashChipSize();          // laut Firmware-Header
  o["flash_real"] = ESP.getFlashChipRealSize();      // tatsaechlicher Chip (JEDEC-ID)
  o["flash_id"] = String(ESP.getFlashChipId(), HEX);
  o["ota_free"] = ESP.getFreeSketchSpace();
  o["cfg_rev"] = cfg.cfgRev; o["webhook_rev"] = cfg.hookRev;
#if HAS_RULES
  o["rules_rev"] = rlRev;
#endif
  JsonObject au = o["available_updates"].to<JsonObject>();
  if (updAvailVer.length()) au["stable"]["version"] = updAvailVer;
}

void sysConfig(JsonObject o) {
  JsonObject d = o["device"].to<JsonObject>();
  if (cfg.name.length()) d["name"] = cfg.name; else d["name"] = nullptr;
  d["mac"] = macStr; d["fw_id"] = String("pagurus-os/") + FW_VERSION;
  o["location"]["tz"] = cfg.tz;
  o["sntp"]["server"] = cfg.sntp;
  o["ui"]["led"] = cfg.led;
  JsonObject u = o["updates"].to<JsonObject>();
  u["url"] = cfg.updUrl; u["mode"] = cfg.updMode; u["hour"] = cfg.updHour;
  u["token_set"] = cfg.updToken.length() > 0; u["variant"] = DEV_VARIANT;
  u["state"] = updState; u["last_error"] = updLastErr;
  u["last_check"] = (long)updLastCheck; u["available"] = updAvailVer;
}

void wifiStatus(JsonObject o) {
  bool up = WiFi.status() == WL_CONNECTED;
  if (up) { o["sta_ip"] = WiFi.localIP().toString(); o["status"] = "got ip"; o["ssid"] = WiFi.SSID(); o["rssi"] = WiFi.RSSI();
            o["bssid"] = WiFi.BSSIDstr(); o["channel"] = WiFi.channel(); }
  else { o["sta_ip"] = nullptr; o["status"] = cfg.ssid.length() ? "connecting" : "disconnected"; o["ssid"] = nullptr; o["rssi"] = nullptr; }
  o["ap_active"] = apActive;
  o["roams"] = roamCount;
  o["garp"] = garp.sent;
  nf.status(o);
}

void wifiConfig(JsonObject o) {
  JsonObject s = o["sta"].to<JsonObject>();
  s["ssid"] = cfg.ssid; s["is_open"] = cfg.pass.length() == 0; s["enable"] = cfg.ssid.length() > 0;
  s["ipv4mode"] = cfg.staticIp ? "static" : "dhcp";
  s["ip"] = cfg.ip; s["netmask"] = cfg.mask; s["gw"] = cfg.gw; s["nameserver"] = cfg.dns;
  nf.toJson(s["fallback"].to<JsonObject>(), true);
  JsonObject r = o["roam"].to<JsonObject>();
  r["enable"] = cfg.roam; r["rssi_thr"] = cfg.roamRssi; r["interval"] = 300;
  JsonObject a = o["ap"].to<JsonObject>();
  a["ssid"] = devId; a["is_open"] = cfg.apPass.length() < 8;
}

#if HAS_HT
// ======================= Shelly H&T: Fuehler und Wachphasen =======================
// Ablauf je Aufwachen: STM32 abfragen (Version, Parameter, Status), dann
//  - Meldung (Timer, Schwelle): WLAN, MQTT, Werte senden, sauber trennen, abschalten – spaetestens nach htMaxRun s.
//  - Wachphase (Taste, Batterie eingelegt, kein WLAN eingerichtet, Neustart per RPC): STM haelt den ESP htAwake s wach,
//    Weboberflaeche und Updates gehen; Bedienung verlaengert. Ende bei 80 % (der STM selbst schaltet bei ~88 % ab und
//    stellt dann seinen Weck-Timer NICHT – dann kaeme das Geraet nur noch per Taste).

uint16_t htWakeValue() {
  if (cfg.htPeriod <= 0) return 0;
  long r = lroundf(cfg.htPeriod / (cfg.htUnit > 1 ? cfg.htUnit : 52.5f));
  return r < 1 ? 1 : (r > 65535 ? 65535 : r);
}
uint16_t htTThrRaw() { return cfg.htTThr <= 0 ? 0 : (uint16_t)lroundf(cfg.htTThr * 8); }
uint8_t htHThrRaw() { float v = cfg.htHThr * 2; return cfg.htHThr <= 0 ? 0 : (v > 200 ? 200 : (uint8_t)lroundf(v)); }
float htT() { return (!ht.have || isnan(ht.st.tC)) ? NAN : ht.st.tC + cfg.htTOff; }
float htH() {
  if (!ht.have || isnan(ht.st.rh)) return NAN;
  float h = ht.st.rh + cfg.htHOff;
  return h < 0 ? 0 : (h > 100 ? 100 : h);
}
float htV() { return ht.have ? ht.st.battV : NAN; }

void htTempStatus(JsonObject o) {
  o["id"] = 0;
  float t = htT();
  if (isnan(t)) { o["tC"] = nullptr; o["tF"] = nullptr; }
  else { o["tC"] = r1(t); o["tF"] = r1(t * 1.8f + 32); }
  if (!ht.have) o["errors"].to<JsonArray>().add("read");
}
void htHumStatus(JsonObject o) {
  o["id"] = 0;
  float h = htH();
  if (isnan(h)) o["rh"] = nullptr; else o["rh"] = r1(h);
  if (!ht.have) o["errors"].to<JsonArray>().add("read");
}
void htPowerStatus(JsonObject o) {                // wie Shelly Plus H&T: devicepower:0
  o["id"] = 0;
  JsonObject b = o["battery"].to<JsonObject>();
  float v = htV();
  if (isnan(v)) { b["V"] = nullptr; b["percent"] = nullptr; }
  else { b["V"] = round(v * 100) / 100.0; b["percent"] = htstm::battPct(v); }
  o["external"]["present"] = false;
}
void htStatus(JsonObject o) {
  o["link"] = ht.link;
  char b[12]; snprintf(b, sizeof b, "0x%02X", (unsigned)ht.ver); o["stm_ver"] = ht.link ? b : nullptr;
  o["wake"] = ht.have ? htstm::wakeName(ht.st.wake) : "unknown";
  o["flags"] = ht.st.flags;
  o["session"] = ht.session;
  if (ht.session && ht.sessEndMs) o["awake_left"] = (int32_t)(ht.sessEndMs - millis()) > 0 ? (ht.sessEndMs - millis()) / 1000 : 0;
  o["period"] = cfg.htPeriod; o["wake_value"] = htWakeValue();
  o["errors"] = htstm::errors;
  if (htstm::lastErr.length()) o["last_error"] = htstm::lastErr;
  if (ht.why.length()) o["reason"] = ht.why;
}
void htTempConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.htTName.length()) o["name"] = cfg.htTName; else o["name"] = nullptr;
  o["report_thr_C"] = cfg.htTThr; o["offset_C"] = cfg.htTOff;
}
void htHumConfig(JsonObject o) {
  o["id"] = 0;
  if (cfg.htHName.length()) o["name"] = cfg.htHName; else o["name"] = nullptr;
  o["report_thr"] = cfg.htHThr; o["offset"] = cfg.htHOff;
}
void htConfig(JsonObject o) {
  o["period"] = cfg.htPeriod; o["temp_thr"] = cfg.htTThr; o["hum_thr"] = cfg.htHThr;
  o["stm_unit"] = cfg.htUnit; o["awake"] = cfg.htAwake; o["max_run"] = cfg.htMaxRun;
}
#endif

void hookJson(JsonObject o, const Hook& h) {
  o["id"] = h.id; o["cid"] = h.cid; o["enable"] = h.enable; o["event"] = h.event; o["name"] = h.name;
  JsonArray u = o["urls"].to<JsonArray>();
  for (auto& s : h.urls) u.add(s);
  if (h.hasThr) o["threshold"] = h.thr;
}

bool eventSupported(const String& ev) {
  for (auto e : EVENTS) if (ev == e) return true;
  return false;
}

// Gemeinsame Felder fuer Webhook.Create/Update; gibt Fehlertext zurueck oder ""
String applyHook(Hook& h, JsonVariantConst p) {
  if (p["event"].is<const char*>()) {
    String ev = p["event"].as<const char*>();
    if (!eventSupported(ev)) return "Unbekanntes Ereignis: " + ev;
    h.event = ev;
  }
  if (p["cid"].is<int>()) h.cid = p["cid"];
  if (h.event.startsWith("input.")) {
    if (h.cid != 0 && !(HAS_ADDON && h.cid == 100) && !(HAS_IN2 && h.cid == 1) && !(HAS_IN3 && h.cid == 2))
      return HAS_ADDON ? "cid: 0 (SW) oder 100 (Add-on)" : HAS_IN3 ? "cid: 0 (SW1), 1 (SW2) oder 2 (SW3)" : HAS_IN2 ? "cid: 0 (SW1) oder 1 (SW2)" : "cid muss 0 sein";
#if HAS_ADDON
  } else if (h.event.startsWith("temperature.") || h.event.startsWith("humidity.")) {
    int mx = h.event.startsWith("humidity.") ? 100 : 100 + XS_MAX - 1;
    if (h.cid < 100 || h.cid > mx) return h.event.startsWith("humidity.") ? "cid: 100 (humidity:100)" : "cid: 100–102 (temperature:100…102)";
#endif
  } else if (HAS_RF && (h.event.startsWith("rf.") || h.event.startsWith("switch."))) {
    if (h.event == "rf.unknown") h.cid = 0;
    else if (h.cid < 0 || h.cid > 63) return "cid: Nummer des gespeicherten Codes";
  } else if (h.cid < 0 || h.cid >= NCH || h.event.startsWith("sys.")) h.cid = 0;   // Schalter-Ereignisse: Kanal
  if (p["enable"].is<bool>()) h.enable = p["enable"];
  if (p["name"].is<const char*>()) h.name = p["name"].as<const char*>();
  if (p["urls"].is<JsonArrayConst>()) {
    h.urls.clear();
    for (JsonVariantConst u : p["urls"].as<JsonArrayConst>()) {
      String s = jstr(u, "");
      if (!s.startsWith("http://") && !s.startsWith("https://")) return "URL muss mit http:// oder https:// beginnen";
      if (h.urls.size() < 5) h.urls.push_back(s);
    }
  }
  JsonVariantConst t = p["threshold"].isNull() ? p["condition"] : p["threshold"];
  if (t.is<float>()) { h.hasThr = true; h.thr = t; }
  else if (t.is<const char*>() && String(t.as<const char*>()).length()) { h.hasThr = true; h.thr = String(t.as<const char*>()).toFloat(); }
  if ((h.event == EV_PABOVE || h.event == EV_PBELOW) && !h.hasThr) return "threshold (Watt) fehlt";
  if ((h.event.startsWith("temperature.") || h.event.startsWith("humidity.")) && !h.hasThr) return "threshold (°C bzw. %) fehlt";
  h.armed = (h.event != EV_PBELOW);
  return "";
}

// ======================= MQTT (Gen2-Format) =======================
// Topics wie bei Shelly Plus/Pro:
//   <prefix>/online               "true"/"false" (retained, Last Will)
//   <prefix>/rpc                  eingehende JSON-RPC-Anfragen, Antwort an <src>/rpc
//   <prefix>/events/rpc           NotifyStatus / NotifyEvent
//   <prefix>/status/<komponente>  Status je Komponente (retained)
//   <prefix>/info                 Shelly.GetDeviceInfo + IP (retained, Pagurus-Erweiterung)
WiFiClient mqNet;
PubSubClient mq(mqNet);
// MQTT-Server erreichbar oder nicht eingerichtet (Pruefung der Ersatz-IP, netfallback.h)
bool mqLinkOk() { return !cfg.mqEnable || !cfg.mqServer.length() || safeMode || mq.connected(); }
uint32_t mqNextTry = 0, mqLastStatus = 0, mqBackoff = 5000, mqFails = 0;
int mqErr = 0;                      // PubSubClient::state() beim letzten Fehlversuch
void tlsFreeRam() {
  if (mq.connected()) mq.disconnect();
  mqNet.stop();
  mq.setBufferSize(16);                     // wird beim Wiederverbinden wieder auf 2048 gesetzt
  mqNextTry = millis() + 15000;
}
bool mqDirty = false;

String mqPre() { return cfg.mqPrefix.length() ? cfg.mqPrefix : devId; }
void mqttStatus(JsonObject o) {
  o["connected"] = mq.connected();
  if (mqFails) o["fails"] = mqFails;
  if (mqErr) o["err"] = mqErr;      // -4 Zeitueberschreitung, -2 TCP-Aufbau gescheitert, 1-5 Broker lehnt ab
}
void mqttConfig(JsonObject o) {
  o["enable"] = cfg.mqEnable; o["server"] = cfg.mqServer.length() ? cfg.mqServer : (const char*)nullptr;
  o["client_id"] = cfg.mqClientId.length() ? cfg.mqClientId : devId;
  o["user"] = cfg.mqUser.length() ? cfg.mqUser : (const char*)nullptr;
  o["pass_set"] = cfg.mqPass.length() > 0;
  o["topic_prefix"] = mqPre();
  o["rpc_ntf"] = cfg.mqRpcNtf; o["status_ntf"] = cfg.mqStatusNtf;
  o["ssl_ca"] = nullptr;
}
void mqttRestart() { if (mq.connected()) mq.disconnect(); mqNextTry = 0; mqBackoff = 5000; }

bool mqPub(const String& t, JsonDocument& d, bool retain = false) {
  if (!mq.connected()) return false;
  String s; serializeJson(d, s);
  return mq.publish(t.c_str(), (const uint8_t*)s.c_str(), s.length(), retain);
}

// ======================= RPC =======================
#define ERR(c, m) do { err = m; return c; } while (0)

#if HAS_RULES
int rulesRpc(const String& m, JsonVariantConst p, JsonDocument& out, String& err);
#endif
int rpcCall(String m, JsonVariantConst p, JsonDocument& out, String& err, const String& src) {
  m.toLowerCase();
  if (m.startsWith("hermit.")) m = "pagurus." + m.substring(7);   // alte Namen (bis 1.21) weiter annehmen
#if HAS_RULES
  { int rc = rulesRpc(m, p, out, err); if (rc != -1) return rc; }
#endif

  // ---- Shelly ----
  if (m == "shelly.getdeviceinfo") { deviceInfo(out.to<JsonObject>()); return 0; }
  if (m == "shelly.getstatus") {
    JsonObject o = out.to<JsonObject>();
    sysStatus(o["sys"].to<JsonObject>()); wifiStatus(o["wifi"].to<JsonObject>());
#if HAS_LIGHT
    cctStatus(o[COMP ":0"].to<JsonObject>());
#elif HAS_DIM
    lightStatus(o["light:0"].to<JsonObject>());
#elif IS_COVER
    coverStatus(o["cover:0"].to<JsonObject>());
#elif HAS_RF
    rfStatus(o["rf"].to<JsonObject>());
    for (auto& e : rfList) if (e.type == "switch") rfSwitchStatus(o[String("switch:") + e.id].to<JsonObject>(), e);
#elif !NO_OUTPUT
    for (int c = 0; c < NCH; c++) switchStatus(o[String("switch:") + c].to<JsonObject>(), c);
#endif
#if HAS_EM
    emStatus(o["em:0"].to<JsonObject>());
    emDataStatus(o["emdata:0"].to<JsonObject>());
#endif
#if HAS_INPUT
    inputStatus(o["input:0"].to<JsonObject>());
#endif
#if HAS_IN2
    input2Status(o["input:1"].to<JsonObject>());
#endif
#if HAS_IN3
    input3Status(o["input:2"].to<JsonObject>());
#endif
#if HAS_ADDON
    addonAll(o, false);
#endif
#if HAS_HT
    htTempStatus(o["temperature:0"].to<JsonObject>());
    htHumStatus(o["humidity:0"].to<JsonObject>());
    htPowerStatus(o["devicepower:0"].to<JsonObject>());
    htStatus(o["ht"].to<JsonObject>());
#endif
    mqttStatus(o["mqtt"].to<JsonObject>());
#if HAS_WS
    wsrpc::status(o["ws"].to<JsonObject>());
#endif
    return 0;
  }
#if HAS_WS
  if (m == "ws.getstatus") { wsrpc::status(out.to<JsonObject>()); return 0; }
  if (m == "ws.getconfig") { wsrpc::config(out.to<JsonObject>()); return 0; }
  if (m == "ws.setconfig") {
    if (!wsrpc::setConfig(p["config"], err)) return -103;
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
#endif
  if (m == "mqtt.getstatus") { mqttStatus(out.to<JsonObject>()); return 0; }
#if HAS_ALEXA
  if (m == "alexa.getstatus") { alexaStatus(out.to<JsonObject>()); return 0; }
  if (m == "alexa.getconfig") { out["mode"] = cfg.alexa; return 0; }
  if (m == "alexa.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["mode"].is<const char*>()) {
      String v = c["mode"].as<const char*>();
      if (v != "off" && v != "wemo" && v != "hue") ERR(-103, "mode: off|wemo|hue");
      if (v == "wemo" && !AX_WEMO) ERR(-103, "WeMo gibt es auf 1-MB-Geräten nicht – bitte hue");
      cfg.alexa = v;
    }
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
#endif
  if (m == "mqtt.getconfig") { mqttConfig(out.to<JsonObject>()); return 0; }
  if (m == "mqtt.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["enable"].is<bool>()) cfg.mqEnable = c["enable"];
    if (c["server"].is<const char*>()) cfg.mqServer = c["server"].as<const char*>();
    if (c["user"].is<const char*>()) cfg.mqUser = c["user"].as<const char*>();
    else if (c["user"].isNull() && c.containsKey("user")) cfg.mqUser = "";
    if (c["pass"].is<const char*>()) cfg.mqPass = c["pass"].as<const char*>();
    else if (c["pass"].isNull() && c.containsKey("pass")) cfg.mqPass = "";
    if (c["client_id"].is<const char*>()) cfg.mqClientId = c["client_id"].as<const char*>();
    if (c["topic_prefix"].is<const char*>()) cfg.mqPrefix = c["topic_prefix"].as<const char*>();
    if (c["rpc_ntf"].is<bool>()) cfg.mqRpcNtf = c["rpc_ntf"];
    if (c["status_ntf"].is<bool>()) cfg.mqStatusNtf = c["status_ntf"];
    if (cfg.mqEnable && !cfg.mqServer.length()) ERR(-103, "server (host:port) fehlt");
    saveCfg();
    mqttRestart();
    out["restart_required"] = false;
    return 0;
  }
  if (m == "shelly.getconfig") {
    JsonObject o = out.to<JsonObject>();
    sysConfig(o["sys"].to<JsonObject>()); wifiConfig(o["wifi"].to<JsonObject>());
#if HAS_LIGHT
    cctConfig(o[COMP ":0"].to<JsonObject>());
#elif HAS_DIM
    lightConfig(o["light:0"].to<JsonObject>());
#elif IS_COVER
    coverConfig(o["cover:0"].to<JsonObject>());
#elif HAS_RF
    { JsonObject r = o["rf"].to<JsonObject>(); r["mode"] = rfMode == 1 ? "protocols" : rfMode == 2 ? "raw" : "standard"; r["repeats"] = rfRepeats;
      rfdDirectJson(r["direct"].to<JsonObject>());
      JsonArray a = r["entries"].to<JsonArray>(); for (auto& e : rfList) rfEntryJson(a.add<JsonObject>(), e);
      for (auto& e : rfList) if (e.type == "switch") { JsonObject k = o[String("switch:") + e.id].to<JsonObject>(); k["id"] = e.id; k["name"] = e.name; } }
#elif !NO_OUTPUT
    for (int c = 0; c < NCH; c++) switchConfig(o[String("switch:") + c].to<JsonObject>(), c);
#endif
#if HAS_EM
    emConfig(o["em:0"].to<JsonObject>());
    o["emdata:0"]["id"] = 0;
#endif
#if HAS_INPUT
    inputConfig(o["input:0"].to<JsonObject>());
#endif
#if HAS_IN2
    input2Config(o["input:1"].to<JsonObject>());
#endif
#if HAS_IN3
    input3Config(o["input:2"].to<JsonObject>());
#endif
#if HAS_ADDON
    addonAll(o, true);
    { JsonObject a = o["sensoraddon"].to<JsonObject>(); a["mode"] = cfg.exMode; a["active"] = exKindName(); }
#endif
#if HAS_HT
    htTempConfig(o["temperature:0"].to<JsonObject>());
    htHumConfig(o["humidity:0"].to<JsonObject>());
    htConfig(o["ht"].to<JsonObject>());
#endif
    mqttConfig(o["mqtt"].to<JsonObject>());
#if HAS_WS
    wsrpc::config(o["ws"].to<JsonObject>());
#endif
    return 0;
  }
  if (m == "shelly.listmethods") {
    JsonArray a = out["methods"].to<JsonArray>();
    for (auto s : METHODS) a.add(s);
    return 0;
  }
#if !LITE
  if (m == "pagurus.gpio") {
    // Diagnose: {"pin":5,"value":512} PWM 0..1023 ausgeben | {"pin":5} Pegel als Eingang lesen
    // | {"scan":true} alle freien Pins als Eingang lesen
    if (p["scan"] | false) {
      JsonObject o = out.to<JsonObject>();
#if HAS_DIM
      const int pins[] = {0, 2, 12, 13, 14, 15};          // 1/3 = UART, 4/5 = STM32, 16 = LED
#elif HAS_HT
      const int pins[] = {0, 2, 16};                      // 4/5 und 12…15 gehoeren dem STM32
#else
      const int pins[] = {0, 1, 2, 3, 4, 5, 12, 13, 14, 15, 16};
#endif
      for (int pn : pins) { pinMode(pn, INPUT); o[String("gpio") + pn] = digitalRead(pn); }
      return 0;
    }
    int pin = p["pin"] | -1;
    if (pin < 0 || pin > 16 || (pin >= 6 && pin <= 11)) ERR(-103, "pin: 0-5 oder 12-16");
#if HAS_DIM
    if (pin == 1 || pin == 3 || pin == PIN_STM_BOOT0 || pin == PIN_STM_NRST) ERR(-103, "Pin gehört dem STM32");
#endif
#if HAS_HT
    if (pin == 4 || pin == 5 || (pin >= 12 && pin <= 15)) ERR(-103, "Pin gehört dem STM32");
#endif
    if (p["value"].is<int>()) {
      int v = p["value"]; v = v < 0 ? 0 : (v > 1023 ? 1023 : v);
      pinMode(pin, OUTPUT); analogWrite(pin, v);
      out["pin"] = pin; out["pwm"] = v;
    } else {
      pinMode(pin, INPUT);
      out["pin"] = pin; out["level"] = digitalRead(pin);
    }
    return 0;
  }
#endif
  if (m == "pagurus.testimport") {
    // Diagnose: WLAN-Uebernahme erneut ausfuehren (aendert nichts). Passwort wird nie ausgegeben.
    String ss, pw;
    JsonObject mg = out["mgos"].to<JsonObject>();
    ImportIp di;
    bool f = mgosimport::readWifi(ss, pw, &di);
    mg["found"] = f;
    if (f) { mg["ssid"] = ss; mg["pass_len"] = pw.length(); mg["sector"] = String(mgosimport::lastFoundRegion, HEX);
             mg["ip"] = di.ip; mg["netmask"] = di.mask; mg["gw"] = di.gw; mg["dns"] = di.dns; }
    ss = ""; pw = "";
    JsonObject ta = out["tasmota"].to<JsonObject>();
    ImportIp ti;
    f = tasimport::readWifi(ss, pw, &ti);
    ta["found"] = f;
    if (f) { ta["ssid"] = ss; ta["pass_len"] = pw.length(); ta["ip"] = ti.ip; ta["netmask"] = ti.mask; ta["gw"] = ti.gw; }
    struct station_config sc;
    JsonObject sd = out["sdk"].to<JsonObject>();
    if (wifi_station_get_config_default(&sc) && sc.ssid[0]) { char b[33] = {0}; memcpy(b, sc.ssid, 32); sd["ssid"] = b; }
    {
      std::vector<WifiCand> all;
      mgosimport::readAll(all);
      JsonArray a = out["mgos_all"].to<JsonArray>();
      for (auto& c : all) { JsonObject o = a.add<JsonObject>(); o["ssid"] = c.ssid; o["pass_len"] = c.pass.length(); o["src"] = c.src; o["ip"] = c.ip.ip; }
      JsonArray t = out["tried"].to<JsonArray>();
      for (auto& c : wifiCands) { JsonObject o = t.add<JsonObject>(); o["ssid"] = c.ssid; o["pass_len"] = c.pass.length(); o["src"] = c.src; }
    }
    // Rohtext-Probe: kommt "ssid" ueberhaupt in fs0/fs1 vor?
    JsonArray hits = out["raw_ssid_hits"].to<JsonArray>();
    uint8_t* buf = (uint8_t*)malloc(4096);
    if (buf) {
      const uint32_t regs[] = {0xBB000, 0x1BB000};
      for (uint32_t base : regs)
        for (uint32_t off = 0; off < 0x40000 && hits.size() < 8; off += 4096) {
          if (!ESP.flashRead(base + off, (uint32_t*)buf, 4096)) break;
          for (int i = 0; i + 6 < 4096 && hits.size() < 8; i++)
            if (!memcmp(buf + i, "\"ssid\"", 6)) {
              char ctx[40] = {0}; int n = 0;
              for (int k = i; k < 4096 && n < 38; k++) {     // nur bis Ende des SSID-Werts (kein Passwort)
                char c = buf[k]; if (c == ',' || c == '}') break;
                ctx[n++] = (c >= 32 && c < 127) ? c : '.';
              }
              JsonObject h = hits.add<JsonObject>(); h["addr"] = String(base + off + i, HEX); h["text"] = ctx;
            }
        }
      free(buf);
    }
    return 0;
  }
  if (m == "shelly.checkforupdate") {
    if (!updCheck()) ERR(-114, updLastErr);
    if (updAvailVer.length()) out["stable"]["version"] = updAvailVer;
    else out.to<JsonObject>();
    return 0;
  }
  if (m == "shelly.update") {
    // {"stage":"stable"} oder {"url":"http(s)://…/pagurus-1pm.bin"}
    if (UPD_RELAY_BLOCKS && CH[0].on) ERR(-114, "Relais ist an – Update nur bei ausgeschaltetem Relais");
    if (p["url"].is<const char*>()) updManualUrl = p["url"].as<const char*>();
    else {
      if (!updAvailVer.length() && !updCheck()) ERR(-114, updLastErr);
      if (!updAvailVer.length()) ERR(-114, "Firmware ist aktuell");
    }
    updPendingInstall = true;
    out.set(nullptr);
    return 0;
  }
  if (m == "shelly.reboot") {
    int d = p["delay_ms"] | 1000;
    rebootAt = millis() + (d < 200 ? 200 : d);
    out.set(nullptr);
    return 0;
  }
  if (m == "shelly.factoryreset") {
    LittleFS.remove("/config.json"); LittleFS.remove("/energy"); LittleFS.remove("/relay");
    LittleFS.remove("/light"); LittleFS.remove("/dim"); LittleFS.remove("/cover");
    { File nf = LittleFS.open("/noimport", "w"); if (nf) nf.close(); }   // kein WLAN-Import nach Werksreset
    ESP.eraseConfig();
    rebootAt = millis() + 500;
    out.set(nullptr);
    return 0;
  }
  if (m == "shelly.setauth") {
    if (p["pass"].isNull()) cfg.authPass = "";
    else if (p["pass"].is<const char*>()) cfg.authPass = p["pass"].as<const char*>();
    else ERR(-103, "pass (String oder null) fehlt");
    saveCfg();
    updater.updateCredentials("admin", cfg.authPass);
    out.set(nullptr);
    return 0;
  }

#if HAS_HT
  // ---- Shelly H&T: Fuehler wie Shelly Plus H&T, dazu HT.* (Wachphasen, STM32) ----
  if (m == "temperature.getstatus" || m == "humidity.getstatus" || m == "devicepower.getstatus" ||
      m == "temperature.getconfig" || m == "humidity.getconfig" || m == "temperature.setconfig" || m == "humidity.setconfig") {
    if ((p["id"] | 0) != 0) ERR(-103, "Ungültige id – nur 0");
  }
  if (m == "temperature.getstatus") { htTempStatus(out.to<JsonObject>()); return 0; }
  if (m == "humidity.getstatus") { htHumStatus(out.to<JsonObject>()); return 0; }
  if (m == "devicepower.getstatus") { htPowerStatus(out.to<JsonObject>()); return 0; }
  if (m == "temperature.getconfig") { htTempConfig(out.to<JsonObject>()); return 0; }
  if (m == "humidity.getconfig") { htHumConfig(out.to<JsonObject>()); return 0; }
  if (m == "temperature.setconfig" || m == "humidity.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    bool t = m[0] == 't';
    if (c["name"].is<const char*>()) (t ? cfg.htTName : cfg.htHName) = c["name"].as<const char*>();
    else if (c.containsKey("name") && c["name"].isNull()) (t ? cfg.htTName : cfg.htHName) = "";
    const char* kThr = t ? "report_thr_C" : "report_thr";
    const char* kOff = t ? "offset_C" : "offset";
    if (c[kThr].is<float>()) {
      float v = c[kThr];
      if (v < 0 || v > (t ? 20 : 50)) ERR(-103, t ? "report_thr_C: 0 … 20 °C (0 = aus)" : "report_thr: 0 … 50 % (0 = aus)");
      (t ? cfg.htTThr : cfg.htHThr) = v;
    }
    if (c[kOff].is<float>()) {
      float v = c[kOff];
      if (fabsf(v) > (t ? 10 : 30)) ERR(-103, t ? "offset_C: -10 … 10 °C" : "offset: -30 … 30 %");
      (t ? cfg.htTOff : cfg.htHOff) = v;
    }
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
  if (m == "ht.getstatus") { htStatus(out.to<JsonObject>()); return 0; }
  if (m == "ht.getconfig") { htConfig(out.to<JsonObject>()); return 0; }
  if (m == "ht.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["period"].is<int>()) {
      int v = c["period"];
      if (v != 0 && (v < 300 || v > 86400)) ERR(-103, "period: 0 (aus) oder 300 … 86400 s");
      cfg.htPeriod = v;
    }
    if (c["temp_thr"].is<float>()) { float v = c["temp_thr"]; if (v < 0 || v > 20) ERR(-103, "temp_thr: 0 … 20 °C"); cfg.htTThr = v; }
    if (c["hum_thr"].is<float>()) { float v = c["hum_thr"]; if (v < 0 || v > 50) ERR(-103, "hum_thr: 0 … 50 %"); cfg.htHThr = v; }
    if (c["stm_unit"].is<float>()) { float v = c["stm_unit"]; if (v < 20 || v > 120) ERR(-103, "stm_unit: 20 … 120 s"); cfg.htUnit = v; }
    if (c["awake"].is<int>()) { int v = c["awake"]; if (v < 60 || v > 1800) ERR(-103, "awake: 60 … 1800 s"); cfg.htAwake = v; }
    if (c["max_run"].is<int>()) { int v = c["max_run"]; if (v < 10 || v > 60) ERR(-103, "max_run: 10 … 60 s"); cfg.htMaxRun = v; }
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
  if (m == "ht.sleep") {                       // jetzt abschalten (nach der Antwort)
    if (!ht.link) ERR(-114, "STM32 antwortet nicht – Abschalten nicht möglich");
    ht.session = true; ht.sleepReq = true; ht.sessEndMs = millis() + 1500; ht.why = "HT.Sleep";
    out.set(nullptr);
    return 0;
  }
  if (m == "ht.stay") {                        // Wachphase verlaengern: {"s":300}
    int s = p["s"] | 300;
    if (s < 30 || s > 1800) ERR(-103, "s: 30 … 1800");
    if (ht.link && !htstm::keepAwake((uint16_t)(s * 10 / 8 + 5))) ERR(-114, "STM32 hat nicht bestätigt");
    ht.session = true; ht.sleepReq = false; ht.sessStartMs = millis(); ht.sessEndMs = millis() + (uint32_t)s * 1000; ht.why = "HT.Stay";
    out["awake_left"] = s;
    return 0;
  }
  if (m == "ht.stm") {
    // Diagnose: {"cmd":5} bzw. {"cmd":3,"data":[0,8,10,0,69],"rx":0}. Nur Lesen und Parameter – kein Befehl 6/7.
    int c = p["cmd"] | 0, rxn = p["rx"] | (c == 1 ? 11 : c == 5 ? 4 : c == 4 ? 2 : 0);
    if (c < 1 || c > 5) ERR(-103, "cmd: 1 … 5");
    uint8_t tx[8], rx[16]; int n = 0;
    for (JsonVariantConst v : p["data"].as<JsonArrayConst>()) { if (n < 8) tx[n++] = v.as<int>(); }
    if (rxn < 0 || rxn > 15) ERR(-103, "rx: 0 … 15");
    bool ok = htstm::cmd(c, tx, n, rxn ? rx : nullptr, rxn);
    out["ok"] = ok;
    if (ok && rxn) { JsonArray a = out["rx"].to<JsonArray>(); for (int i = 0; i < rxn; i++) a.add(rx[i]); }
    out["errors"] = htstm::errors; out["last_error"] = htstm::lastErr;
    if (c == 1 && ok && rxn == 11) { htstm::decode(rx, ht.st); ht.have = true; }   // Werte uebernehmen
    return 0;
  }
#endif
  // ---- Switch / Input: nur id 0 ----
  int pid = p["id"] | 0;
  if (NO_OUTPUT && (m.startsWith("switch.") || m.startsWith("light."))) ERR(404, HAS_HT ? "Gerät hat keinen Ausgang – nur Fühler" : "Gerät hat keinen Ausgang – nur Eingänge input:0…2");
  if (!HAS_RF && m.startsWith("switch.") && (pid < 0 || pid >= NCH)) ERR(-103, NCH > 1 ? "Ungültige id – Schalter: 0 oder 1" : "Ungültige id – Schalter hat nur id 0");
  if (!HAS_INPUT && m.startsWith("input.")) ERR(404, "Gerät hat keinen Eingang");
  if (m.startsWith("input.") && pid != 0 && !(HAS_ADDON && pid == 100) && !(HAS_IN2 && pid == 1) && !(HAS_IN3 && pid == 2))
    ERR(-103, HAS_ADDON ? "Ungültige id – Eingänge: 0 (SW), 100 (Add-on)" : HAS_IN3 ? "Ungültige id – Eingänge: 0 (SW1), 1 (SW2), 2 (SW3)" : HAS_IN2 ? "Ungültige id – Eingänge: 0 (SW1), 1 (SW2)" : "Ungültige id – Eingang hat nur id 0");
#if HAS_LIGHT
#if IS_RGBW
#define LPFX "rgbw."
  if (m.startsWith("switch.")) ERR(404, "Licht: RGBW.* verwenden (wie Shelly Plus RGBW PM)");
  if (m.startsWith("rgbw.") && pid != 0) ERR(-103, "Ungültige id – Licht hat nur rgbw:0");
  if (m == "rgbw.set") {
    // {id, on?, brightness?, rgb?:[r,g,b], white?, transition_duration?, toggle_after?}
    if (p["on"].isNull() && p["brightness"].isNull() && p["rgb"].isNull() && p["white"].isNull()) ERR(-103, "on, brightness, rgb oder white angeben");
    int b = p["brightness"].is<float>() ? (int)lroundf(p["brightness"].as<float>()) : -1;
    int r = -1, g = -1, bl = -1, w = p["white"].is<float>() ? (int)lroundf(p["white"].as<float>()) : -1;
    if (p["rgb"].is<JsonArrayConst>()) {
      JsonArrayConst c = p["rgb"];
      if (c.size() != 3) ERR(-103, "rgb: [r, g, b] mit 0–255");
      r = constrain((int)lroundf(c[0].as<float>()), 0, 255); g = constrain((int)lroundf(c[1].as<float>()), 0, 255); bl = constrain((int)lroundf(c[2].as<float>()), 0, 255);
    }
    if (w >= 0) w = constrain(w, 0, 255);
    if (p["transition_duration"].is<float>()) nextTransition = p["transition_duration"].as<float>();
    lightSetRgbw(b, r, g, bl, w);
#else
#define LPFX "cct."
  if (m.startsWith("switch.")) ERR(404, "Lampe: CCT.* verwenden (wie Shelly Duo Bulb Gen3)");
  if (m.startsWith("cct.") && pid != 0) ERR(-103, "Ungültige id – Lampe hat nur cct:0");
  if (m == "cct.set") {
    // {id, on?, brightness?, ct?, transition_duration?, toggle_after?}
    if (p["on"].isNull() && p["brightness"].isNull() && p["ct"].isNull()) ERR(-103, "on, brightness oder ct angeben");
    int b = p["brightness"].is<float>() ? (int)lroundf(p["brightness"].as<float>()) : -1;
    int c = p["ct"].is<float>() ? (int)lroundf(p["ct"].as<float>()) : -1;
    if (p["transition_duration"].is<float>()) nextTransition = p["transition_duration"].as<float>();
    lightSet(b, c);
#endif
    float ta = p["toggle_after"].is<float>() ? p["toggle_after"].as<float>() : -1;
    if (p["on"].is<bool>()) setRelay(p["on"].as<bool>(), src, ta);
    else lightUpdate();
    out.set(nullptr);
    return 0;
  }
  if (m == LPFX "toggle") { setRelay(!CH[0].on, src); out.set(nullptr); return 0; }
  if (m == LPFX "getstatus") { cctStatus(out.to<JsonObject>()); return 0; }
  if (m == LPFX "getconfig") { cctConfig(out.to<JsonObject>()); return 0; }
  if (m == LPFX "setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["name"].is<const char*>()) cfg.ch[0].name = c["name"].as<const char*>();
#if HAS_INPUT
    if (c["in_mode"].is<const char*>()) {
      String v = c["in_mode"].as<const char*>();
      if (v != "follow" && v != "flip" && v != "momentary" && v != "detached") ERR(-103, "in_mode: follow|flip|momentary|detached");
      cfg.ch[0].inMode = v;
    }
#endif
    if (c["initial_state"].is<const char*>()) {
      String v = c["initial_state"].as<const char*>();
      if (v != "off" && v != "on" && v != "restore_last") ERR(-103, "initial_state: off|on|restore_last");
      cfg.ch[0].initial = v;
    }
    if (c["auto_on"].is<bool>()) cfg.ch[0].autoOn = c["auto_on"];
    if (c["auto_on_delay"].is<float>()) cfg.ch[0].autoOnDelay = c["auto_on_delay"];
    if (c["auto_off"].is<bool>()) cfg.ch[0].autoOff = c["auto_off"];
    if (c["auto_off_delay"].is<float>()) cfg.ch[0].autoOffDelay = c["auto_off_delay"];
    if (c["transition_duration"].is<float>()) cfg.transition = c["transition_duration"];
#if !IS_RGBW
    if (c["ct_invert"].is<bool>()) { cfg.ctInvert = c["ct_invert"]; lightWrite(); }
#endif
    JsonVariantConst nm = c["night_mode"];
    if (!nm.isNull()) {
      JsonVariantConst ab = nm["active_between"];
      if (ab.is<JsonArrayConst>()) {
        String a = ab[0] | "", b = ab[1] | "";
        auto ok = [](const String& t) { int c = t.indexOf(':'); return c > 0 && t.toInt() >= 0 && t.toInt() < 24 &&
                                          t.substring(c + 1).toInt() >= 0 && t.substring(c + 1).toInt() < 60; };
        if (!ok(a) || !ok(b)) ERR(-103, "night_mode.active_between: [\"HH:MM\", \"HH:MM\"]");
        cfg.nightFrom = a; cfg.nightTo = b;
      }
      if (nm["brightness"].is<float>()) cfg.nightBri = constrain((int)lroundf(nm["brightness"].as<float>()), 1, 100);
      if (nm["enable"].is<bool>()) cfg.nightEn = nm["enable"];
    }
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
#undef LPFX
#endif
#if HAS_RF
  if (m == "rf.getstatus") { rfStatus(out.to<JsonObject>()); return 0; }
  if (m == "rf.getconfig" || m == "rf.setconfig") {
    if (m == "rf.setconfig") {
      JsonVariantConst c = p["config"];
      if (c["mode"].is<const char*>()) {
        String v = c["mode"].as<const char*>();
        if (v != "standard" && v != "protocols" && v != "raw") ERR(-103, "mode: standard|protocols|raw");
        rfMode = v == "protocols" ? 1 : v == "raw" ? 2 : 0;
        efm.setMode(rfMode);
      }
      if (c["repeats"].is<int>()) rfRepeats = constrain(c["repeats"].as<int>(), 1, 40);
      JsonVariantConst x = c["direct"];         // Direktempfang an GPIO4 (Umbau)
      if (x.is<JsonObjectConst>()) {
        rfd::Cfg n = rfdx.cfg;
        if (x["enable"].is<bool>()) n.on = x["enable"].as<bool>();
        if (x["pin"].is<int>()) n.pin = x["pin"].as<int>() == 5 ? 5 : 4;
        if (x["min_us"].is<int>()) n.minUs = constrain(x["min_us"].as<int>(), 50, 2000);
        if (x["min_pulses"].is<int>()) n.minPulses = constrain(x["min_pulses"].as<int>(), 16, 600);
        if (x["gap_us"].is<int>()) n.gapUs = constrain(x["gap_us"].as<int>(), 3000, 30000);
        rfdx.apply(n);
      }
      rfSave();
    }
    JsonObject o = out.to<JsonObject>();
    o["mode"] = rfMode == 1 ? "protocols" : rfMode == 2 ? "raw" : "standard"; o["repeats"] = rfRepeats;
    rfdDirectJson(o["direct"].to<JsonObject>());
    JsonArray a = o["entries"].to<JsonArray>(); for (auto& e : rfList) rfEntryJson(a.add<JsonObject>(), e);
    return 0;
  }
  if (m == "rf.send") {
    // {code} oder {id, on?}: Taste/Kontakt -> code1, Schalter -> an/aus
    if (p["code"].is<const char*>()) {
      if (!rfSendStr(p["code"].as<const char*>(), p["repeats"] | 0)) ERR(-103, "Code ungültig (S:/P:/R: + Hex)");
      out.set(nullptr); return 0;
    }
    RfEntry* e = rfFind(p["id"] | -1);
    if (!e) ERR(-103, "id unbekannt");
    if (e->type == "switch") { if (!rfSwitch(*e, p["on"].is<bool>() ? p["on"].as<bool>() : e->state != 1, src)) ERR(-114, "Kein Code für diesen Zustand"); }
    else if (!rfSendStr(p["on"].is<bool>() && !p["on"].as<bool>() && e->code2.length() ? e->code2 : e->code1)) ERR(-114, "Code ungültig");
    out.set(nullptr); return 0;
  }
  if (m == "rf.add" || m == "rf.update") {
    RfEntry ne, *e = &ne;
    if (m == "rf.update") { e = rfFind(p["id"] | -1); if (!e) ERR(-103, "id unbekannt"); }
    else { if (rfList.size() >= 40) ERR(-114, "Höchstens 40 Einträge"); ne.id = rfFreeId(); }
    if (p["name"].is<const char*>()) e->name = p["name"].as<const char*>();
    if (p["type"].is<const char*>()) {
      String t = p["type"].as<const char*>();
      if (t != "button" && t != "contact" && t != "switch") ERR(-103, "type: button|contact|switch");
      e->type = t;
    }
    RfCode tc;
    if (p["code1"].is<const char*>()) { e->code1 = p["code1"].as<const char*>(); e->code1.toUpperCase(); if (e->code1.length() && !rfFromStr(e->code1, tc)) ERR(-103, "code1 ungültig"); }
    if (p["code2"].is<const char*>()) { e->code2 = p["code2"].as<const char*>(); e->code2.toUpperCase(); if (e->code2.length() && !rfFromStr(e->code2, tc)) ERR(-103, "code2 ungültig"); }
    if (!e->code1.length()) ERR(-103, "code1 fehlt");
    if (m == "rf.add") rfList.push_back(ne);
    rfSave();
    out["id"] = e->id;
    return 0;
  }
  if (m == "rf.delete") {
    int id = p["id"] | -1;
    for (auto it = rfList.begin(); it != rfList.end(); ++it) if (it->id == id) { rfList.erase(it); rfSave(); out.set(nullptr); return 0; }
    ERR(-103, "id unbekannt");
  }
  if (m == "rf.clearrecent") { rfRecent.clear(); out.set(nullptr); return 0; }   // Liste „Zuletzt empfangen“ leeren
  if (m == "rf.capture") {                   // Mitschnitt: s Sekunden alle Pulse ungefiltert an <prefix>/rf/raw
    if (!rfdx.cfg.on) ERR(-103, "Direktempfang (GPIO4) ist aus");
    rfdx.capture(constrain((int)(p["s"] | 20), 0, 60));
    JsonObject o = out.to<JsonObject>(); o["capture"] = rfdx.capturing(); return 0;
  }
  if (m == "rf.beep") { efm.beep(constrain((int)(p["ms"] | 200), 10, 2000)); out.set(nullptr); return 0; }
  if (m.startsWith("switch.")) {
    RfEntry* e = rfFind(pid);
    if (!e || e->type != "switch") ERR(-103, "Kein Funk-Schalter mit dieser id");
    if (m == "switch.getstatus") { rfSwitchStatus(out.to<JsonObject>(), *e); return 0; }
    if (m == "switch.getconfig") { out["id"] = e->id; out["name"] = e->name; return 0; }
    if (m == "switch.setconfig") {
      if (p["config"]["name"].is<const char*>()) { e->name = p["config"]["name"].as<const char*>(); rfSave(); }
      out["restart_required"] = false; return 0;
    }
    bool was = e->state == 1;
    bool on = m == "switch.toggle" ? !was : (p["on"] | false);
    if (m != "switch.toggle" && !p["on"].is<bool>()) ERR(-103, "on fehlt");
    if (!rfSwitch(*e, on, src)) ERR(-114, "Kein Code für diesen Zustand");
    out["was_on"] = was;
    return 0;
  }
#endif
#if IS_COVER
  if (m.startsWith("cover.") && pid != 0) ERR(-103, "Ungültige id – Rollladen hat nur cover:0");
  if (m.startsWith("switch.") && m != "switch.calibrate" && m != "switch.resetcounters")
    ERR(404, "Rollladen-Firmware: Cover.* verwenden (wie Shelly Plus 2PM)");
  if (m == "cover.open" || m == "cover.close") {
    float dur = p["duration"].is<float>() ? p["duration"].as<float>() : 0;
    if (overtemp) ERR(-114, "Übertemperatur – Fahrt gesperrt");
    coverMove(m == "cover.open" ? 1 : -1, src, NAN, dur);
    out.set(nullptr); return 0;
  }
  if (m == "cover.stop") { coverStop(src); out.set(nullptr); return 0; }
  if (m == "cover.gotoposition") {
    if (!cvPosControl()) ERR(-114, "Nicht kalibriert – erst Cover.Calibrate");
    if (isnan(cvPos)) ERR(-114, "Position unbekannt – einmal ganz auf oder zu fahren");
    float pos;
    if (p["pos"].is<float>()) pos = p["pos"];
    else if (p["rel"].is<float>()) pos = cvLivePos() + p["rel"].as<float>();
    else ERR(-103, "pos (0–100) oder rel angeben");
    if (overtemp) ERR(-114, "Übertemperatur – Fahrt gesperrt");
    coverGoTo(pos, src);
    out.set(nullptr); return 0;
  }
  if (m == "cover.calibrate") {
    if (overtemp) ERR(-114, "Übertemperatur – Fahrt gesperrt");
    coverCalibrate(src); out.set(nullptr); return 0;
  }
  if (m == "cover.getstatus") { coverStatus(out.to<JsonObject>()); return 0; }
  if (m == "cover.getconfig") { coverConfig(out.to<JsonObject>()); return 0; }
  if (m == "cover.resetcounters") {
    for (int c = 0; c < NCH; c++) { CH[c].energyWh = 0; CH[c].minuteAccWh = 0; CH[c].byMinute[0] = CH[c].byMinute[1] = CH[c].byMinute[2] = 0; }
    saveEnergy();
    out["aenergy"]["total"] = 0;
    return 0;
  }
  if (m == "cover.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["name"].is<const char*>()) cfg.ch[0].name = c["name"].as<const char*>();
    if (c["in_mode"].is<const char*>()) {
      String v = c["in_mode"].as<const char*>();
      if (v != "dual" && v != "single" && v != "detached") ERR(-103, "in_mode: dual|single|detached");
      cfg.ch[0].inMode = v;
    }
    if (c["initial_state"].is<const char*>()) {
      String v = c["initial_state"].as<const char*>();
      if (v != "stopped" && v != "open" && v != "closed") ERR(-103, "initial_state: stopped|open|closed");
      cfg.ch[0].initial = v;
    }
    if (c["power_limit"].is<float>()) cfg.ch[0].powerLimit = c["power_limit"];
    if (c["maxtime_open"].is<float>()) cfg.cvMaxOpen = constrain(c["maxtime_open"].as<float>(), 1.0f, 600.0f);
    if (c["maxtime_close"].is<float>()) cfg.cvMaxClose = constrain(c["maxtime_close"].as<float>(), 1.0f, 600.0f);
    if (c["swap_inputs"].is<bool>()) cfg.cvSwapIn = c["swap_inputs"];
    if (c["invert_directions"].is<bool>()) { if (coverMoving()) coverStop(src); cfg.cvInvert = c["invert_directions"]; }
    JsonVariantConst mo = c["motor"];
    if (mo["idle_power_thr"].is<float>()) cfg.cvIdleThr = constrain(mo["idle_power_thr"].as<float>(), 1.0f, 200.0f);
    if (mo["idle_confirm_period"].is<float>()) cfg.cvIdleConf = constrain(mo["idle_confirm_period"].as<float>(), 0.2f, 10.0f);
    JsonVariantConst ob = c["obstruction_detection"];
    if (ob["enable"].is<bool>()) cfg.cvObst = ob["enable"];
    if (ob["action"].is<const char*>()) {
      String v = ob["action"].as<const char*>();
      if (v != "stop" && v != "reverse") ERR(-103, "obstruction_detection.action: stop|reverse");
      cfg.cvObstAction = v;
    }
    if (ob["power_thr"].is<float>()) cfg.cvObstThr = ob["power_thr"];
    if (ob["holdoff"].is<float>()) cfg.cvObstHold = constrain(ob["holdoff"].as<float>(), 0.5f, 30.0f);
    JsonVariantConst pc = c["pos_calibration"];         // Fahrzeiten von Hand (0 = keine Positionssteuerung)
    if (pc["open_time"].is<float>() || pc["close_time"].is<float>()) {
      float to = pc["open_time"] | cfg.cvTOpen, tc = pc["close_time"] | cfg.cvTClose;
      if ((to != 0 && (to < 1 || to > 600)) || (tc != 0 && (tc < 1 || tc > 600))) ERR(-103, "Fahrzeiten 1–600 s oder 0");
      cfg.cvTOpen = to; cfg.cvTClose = tc;
      if (!cvPosControl()) cvPos = NAN;
      cvSave();
    }
    if (c["temp_limit"].is<float>()) cfg.tempLimit = c["temp_limit"];
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
#endif
#if HAS_DIM
  if (m == "pagurus.stm") { stmInfo(out.to<JsonObject>()); return 0; }
#endif
#if HAS_EM
  if (m == "em.getstatus") { emStatus(out.to<JsonObject>()); return 0; }
  if (m == "em.getconfig") { emConfig(out.to<JsonObject>()); return 0; }
  if (m == "em.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["name"].is<const char*>()) cfg.emName = c["name"].as<const char*>();
    else if (c["name"].isNull() && c.containsKey("name")) cfg.emName = "";
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
  if (m == "emdata.getstatus") { emDataStatus(out.to<JsonObject>()); return 0; }
  if (m == "emdata.getconfig") { out["id"] = 0; return 0; }
  if (m == "emdata.resetcounters") {
    for (int k = 0; k < 3; k++) em7880::ph[k].act = em7880::ph[k].ret = 0;
    emSaveTotals();
    out.set(nullptr);
    return 0;
  }
  if (m == "pagurus.emtotals") {
    // Zaehlerstaende setzen (Wh), z. B. aus der Original-Firmware: {"a_total_act_energy":6647067.8,
    // "a_total_act_ret_energy":0, "b_…", "c_…"} – fehlende Felder bleiben unveraendert
    bool any = false;
    for (int k = 0; k < 3; k++) {
      String pre = EM_PH[k];
      JsonVariantConst a = p[pre + "total_act_energy"], r = p[pre + "total_act_ret_energy"];
      if (a.is<double>()) { double v = a; if (v < 0 || v > 1e11) ERR(-103, "Zählerstand unplausibel"); em7880::ph[k].act = v; any = true; }
      if (r.is<double>()) { double v = r; if (v < 0 || v > 1e11) ERR(-103, "Zählerstand unplausibel"); em7880::ph[k].ret = v; any = true; }
    }
    if (!any) ERR(-103, "a_total_act_energy … c_total_act_ret_energy (Wh) angeben");
    emSaveTotals();
    emDataStatus(out.to<JsonObject>());
    return 0;
  }
  if (m == "pagurus.emcalib") {
    // Kalibrierung des ADE7880: ohne Parameter lesen | {"calib":{…Inhalt von calib.dat…}} setzen
    // (optional "source":"import"|"manual", "partial":true fuer einzelne Werte) | {"reset":true} Startwerte
    if (p["calib"].is<JsonObjectConst>()) {
      bool partial = p["partial"] | false;
      em7880::Cal c = partial ? em7880::cal : em7880::Cal();
      if (!em7880::calFromJson(p["calib"], c, !partial)) ERR(-103, "calib unvollständig oder unplausibel (rms.current_a/b/c, rms.voltage_a/b/c nötig)");
      em7880::cal = c;
      em7880::calSrc = jstr(p["source"], partial ? "manual" : "import");
      emSaveCal();
      em7880::begin();
    } else if (p["reset"] | false) {
      em7880::cal = em7880::Cal(); em7880::calSrc = "default";
      LittleFS.remove("/em7880");
      em7880::begin();
    }
    JsonObject o = out.to<JsonObject>();
    o["source"] = em7880::calSrc; o["chip_ok"] = em7880::up;
    em7880::calToJson(o["calib"].to<JsonObject>(), em7880::cal);
    return 0;
  }
  if (m == "pagurus.ade") {
    if (p["reinit"] | false) em7880::begin();
    em7880::diag(out.to<JsonObject>()); return 0;
  }
#endif
#if PM_ADE
  if (m == "pagurus.ade") {
    if (p["reinit"] | false) ade::init(PIN_SDA, PIN_SCL);
    ade::diag(out.to<JsonObject>()); return 0;
  }
#endif
#if PM_CSE
  if (m == "pagurus.cse") { cse::diag(out.to<JsonObject>()); return 0; }
#endif
#if HAS_DIM
  if (m == "pagurus.stmsend") {            // Diagnose: {cmd, data:"hex"} roh an den STM32, {tables}, {log_polls}
    if (p["tables"].is<bool>()) stmd.tables = p["tables"];
    if (p["log_polls"].is<bool>()) stmd.logPolls = p["log_polls"];
    if (p["cmd"].is<int>()) {
      String hx = p["data"] | "";
      uint8_t buf[200]; uint8_t n = 0;
      for (unsigned i = 0; i + 1 < hx.length() && n < sizeof buf; ) {
        if (hx[i] == ' ') { i++; continue; }
        buf[n++] = (uint8_t)strtoul(hx.substring(i, i + 2).c_str(), nullptr, 16); i += 2;
      }
      stmd.send((uint8_t)p["cmd"].as<int>(), buf, n);
    }
    if (p["settings"].is<bool>()) stmd.sendSettings(msPause);
    delay(150); stmd.receive();
    stmInfo(out.to<JsonObject>()); return 0;
  }
  if (m == "light.calibratedimming") {      // Einmessen: {} starten, {stop:true} abbrechen, {reset:true} Tabelle loeschen
    if (p["stop"] | false) { if (dcalRun) dimCalEnd("Abgebrochen"); out.set(nullptr); return 0; }
    if (p["reset"] | false) {
      if (dcalRun) ERR(-114, "Einmessen läuft");
      LittleFS.remove("/dimcal"); dimCalLoad(); stmd.sendSettings(msPause); lastHw = 0xFFFF;
      out.set(nullptr); return 0;
    }
    String e = dimCalStart();
    if (e.length()) ERR(-114, e);
    out.set(nullptr); return 0;
  }
  if (m.startsWith("switch.")) ERR(404, "Dimmer: Light.* verwenden (wie Shelly Dimmer Gen3)");
  if (m.startsWith("light.") && pid != 0) ERR(-103, "Ungültige id – Dimmer hat nur light:0");
  if (m == "light.set") {
    // {id, on?, brightness?, transition_duration?, toggle_after?}
    if (p["on"].isNull() && p["brightness"].isNull()) ERR(-103, "on oder brightness angeben");
    bool hasB = p["brightness"].is<float>();
    int b = hasB ? (int)lroundf(p["brightness"].as<float>()) : -1;
    if (p["transition_duration"].is<float>()) nextTransition = p["transition_duration"].as<float>();
    float ta = p["toggle_after"].is<float>() ? p["toggle_after"].as<float>() : -1;
    if (hasB && b <= 0) { setRelay(false, src, ta); out.set(nullptr); return 0; }   // Helligkeit 0 = aus
    if (b > 0) lightSet(b);
    if (p["on"].is<bool>()) {
      bool on = p["on"].as<bool>();
      if (on && overtemp) ERR(-114, "Übertemperatur – Einschalten gesperrt");
      setRelay(on, src, ta);
    } else lightUpdate();
    out.set(nullptr);
    return 0;
  }
  if (m == "light.toggle") {
    if (!CH[0].on && overtemp) ERR(-114, "Übertemperatur – Einschalten gesperrt");
    setRelay(!CH[0].on, src); out.set(nullptr); return 0;
  }
  if (m == "light.dimup" || m == "light.dimdown") {
    int fr = p["fade_rate"] | cfg.btnFade; fr = fr < 1 ? 1 : (fr > 5 ? 5 : fr);
    static const float R[6] = {25, 10, 16, 25, 40, 60};
    bool up = m == "light.dimup";
    if (!CH[0].on) {
      if (!up) { out.set(nullptr); return 0; }
      if (overtemp) ERR(-114, "Übertemperatur – Einschalten gesperrt");
      lBri = 1; nextTransition = 0;
      if (!setRelay(true, src)) ERR(-114, "Einschalten nicht möglich");
    }
    rampBegin(up ? 1 : -1, R[fr]);
    out.set(nullptr);
    return 0;
  }
  if (m == "light.dimstop") { rampStop(); out.set(nullptr); return 0; }
  if (m == "light.getstatus") { lightStatus(out.to<JsonObject>()); return 0; }
  if (m == "light.getconfig") { lightConfig(out.to<JsonObject>()); return 0; }
  if (m == "light.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["name"].is<const char*>()) cfg.ch[0].name = c["name"].as<const char*>();
    if (c["in_mode"].is<const char*>()) {
      String v = c["in_mode"].as<const char*>();
      if (v != "dim" && v != "dual_dim" && v != "follow" && v != "flip" && v != "momentary" && v != "detached")
        ERR(-103, "in_mode: dim|dual_dim|follow|flip|momentary|detached");
      cfg.ch[0].inMode = v;
    }
    if (c["initial_state"].is<const char*>()) {
      String v = c["initial_state"].as<const char*>();
      if (v != "off" && v != "on" && v != "restore_last") ERR(-103, "initial_state: off|on|restore_last");
      cfg.ch[0].initial = v;
    }
    if (c["auto_on"].is<bool>()) cfg.ch[0].autoOn = c["auto_on"];
    if (c["auto_on_delay"].is<float>()) cfg.ch[0].autoOnDelay = c["auto_on_delay"];
    if (c["auto_off"].is<bool>()) cfg.ch[0].autoOff = c["auto_off"];
    if (c["auto_off_delay"].is<float>()) cfg.ch[0].autoOffDelay = c["auto_off_delay"];
    if (c["transition_duration"].is<float>()) cfg.transition = constrain(c["transition_duration"].as<float>(), 0.0f, 30.0f);
    if (c["range_map"].is<JsonArrayConst>()) {
      int a = c["range_map"][0] | cfg.dimMin, b = c["range_map"][1] | cfg.dimMax;
      if (a < 0 || b > 100 || a >= b) ERR(-103, "range_map: [min, max] in %, 0 ≤ min < max ≤ 100");
      cfg.dimMin = a; cfg.dimMax = b;
    }
    bool stmChg = false;
    if (c["leading_edge"].is<bool>()) { cfg.leadEdge = c["leading_edge"]; stmChg = true; }
    if (c["fade_rate"].is<int>()) { cfg.stmFade = constrain(c["fade_rate"].as<int>(), 1, 5); stmChg = true; }
    if (c["button_fade_rate"].is<int>()) cfg.btnFade = constrain(c["button_fade_rate"].as<int>(), 1, 5);
    JsonVariantConst nm = c["night_mode"];
    if (!nm.isNull()) {
      JsonVariantConst ab = nm["active_between"];
      if (ab.is<JsonArrayConst>()) {
        String a = ab[0] | "", b = ab[1] | "";
        auto ok = [](const String& t) { int c = t.indexOf(':'); return c > 0 && t.toInt() >= 0 && t.toInt() < 24 &&
                                          t.substring(c + 1).toInt() >= 0 && t.substring(c + 1).toInt() < 60; };
        if (!ok(a) || !ok(b)) ERR(-103, "night_mode.active_between: [\"HH:MM\", \"HH:MM\"]");
        cfg.nightFrom = a; cfg.nightTo = b;
      }
      if (nm["brightness"].is<float>()) cfg.nightBri = constrain((int)lroundf(nm["brightness"].as<float>()), 1, 100);
      if (nm["enable"].is<bool>()) cfg.nightEn = nm["enable"];
    }
    if (c["power_limit"].is<float>()) cfg.ch[0].powerLimit = c["power_limit"];
    if (c["temp_limit"].is<float>()) cfg.tempLimit = c["temp_limit"];
    saveCfg();
    stmd.leading = cfg.leadEdge; stmd.fadeRate = cfg.stmFade;
    if (stmChg) stmd.sendSettings(msPause);
    lastHw = 0xFFFF;                         // Helligkeit mit neuer range_map neu senden
    out["restart_required"] = false;
    return 0;
  }
  if (m == "light.resetcounters") m = "switch.resetcounters";
  if (m == "light.calibrate") m = "switch.calibrate";
#endif
#if IS_METER
  if (m == "switch.set" || m == "switch.toggle")
    ERR(-114, "Messfirmware: Relais wird nicht ferngeschaltet, Reset nach Abschaltung nur am Taster/SW");
#endif
  if (m == "switch.set") {
    if (!p["on"].is<bool>()) ERR(-103, "Parameter on (true/false) fehlt");
    bool on = p["on"];
    float ta = p["toggle_after"].is<float>() ? p["toggle_after"].as<float>() : -1;
    if (on && overtemp) ERR(-114, "Übertemperatur – Einschalten gesperrt");
    bool was = CH[pid].on;
    setRelayC(pid, on, src, ta);
    out["was_on"] = was;
    return 0;
  }
  if (m == "switch.toggle") {
    if (!CH[pid].on && overtemp) ERR(-114, "Übertemperatur – Einschalten gesperrt");
    bool was = CH[pid].on;
    setRelayC(pid, !CH[pid].on, src);
    out["was_on"] = was;
    return 0;
  }
  if (m == "switch.getstatus") { switchStatus(out.to<JsonObject>(), pid); return 0; }
  if (m == "switch.getconfig") { switchConfig(out.to<JsonObject>(), pid); return 0; }
  if (m == "switch.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["name"].is<const char*>()) cfg.ch[pid].name = c["name"].as<const char*>();
    if (c["in_mode"].is<const char*>()) {
      String v = c["in_mode"].as<const char*>();
      if (v != "follow" && v != "flip" && v != "momentary" && v != "detached") ERR(-103, "in_mode: follow|flip|momentary|detached");
      cfg.ch[pid].inMode = v;
    }
    if (c["initial_state"].is<const char*>()) {
      String v = c["initial_state"].as<const char*>();
      if (v != "off" && v != "on" && v != "restore_last" && v != "match_input") ERR(-103, "initial_state: off|on|restore_last|match_input");
      cfg.ch[pid].initial = v;
    }
    if (c["auto_on"].is<bool>()) cfg.ch[pid].autoOn = c["auto_on"];
    if (c["auto_on_delay"].is<float>()) cfg.ch[pid].autoOnDelay = c["auto_on_delay"];
    if (c["auto_off"].is<bool>()) cfg.ch[pid].autoOff = c["auto_off"];
    if (c["auto_off_delay"].is<float>()) cfg.ch[pid].autoOffDelay = c["auto_off_delay"];
    if (c["power_limit"].is<float>()) cfg.ch[pid].powerLimit = c["power_limit"];
    if (c["temp_limit"].is<float>()) cfg.tempLimit = c["temp_limit"];
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
#if HAS_PM
  if (m == "switch.resetcounters") {
    CH[pid].energyWh = 0; CH[pid].minuteAccWh = 0; CH[pid].byMinute[0] = CH[pid].byMinute[1] = CH[pid].byMinute[2] = 0;
    saveEnergy();
    out["aenergy"]["total"] = 0;
    return 0;
  }
  if (m == "switch.calibrate") {
    // Moeglichkeiten:
    //   {"apower": 1985.4}          Referenzlast laeuft, gemessene Wirkleistung in W
    //   {"tasmota_powercal": 12530} Wert von Tasmota "PowerCal" (BL0937 bzw. HLW8012 beim Plug) uebernehmen
    //   {"factor": 1.7066}          Faktor in W/Hz direkt setzen
    //   {"reset": true}             zurueck auf Standard
#if HAS_CF1 || PM_ADE || PM_CSE
    //   {"voltage": 231.5} / {"current": 4.35}   Spannung bzw. Strom mit Messgeraet (Plug S)
    if (p["voltage"].is<float>() || p["current"].is<float>()) {
      if (p["voltage"].is<float>()) {
        float ref = p["voltage"];
        if (isnan(CH[pid].avolt) || CH[pid].avolt < 10 || ref < 50) ERR(-114, "Keine Spannung gemessen");
        cfg.vCal = cfg.vCal * ref / CH[pid].avolt; CH[pid].avolt = ref;
      }
      if (p["current"].is<float>()) {
        float ref = p["current"];
        if (isnan(CH[pid].acurr) || CH[pid].acurr < 0.02f || ref <= 0) ERR(-114, "Kein Strom gemessen – Last anschließen, Relais an");
        icalOf(pid) = icalOf(pid) * ref / CH[pid].acurr; CH[pid].acurr = ref;
      }
      saveCal();
      out["voltage_factor"] = cfg.vCal; out["current_factor"] = icalOf(pid);
      return 0;
    }
#endif
    if (p["reset"].is<bool>() && p["reset"].as<bool>()) {
      pcalOf(pid) = PWR_CAL_DEFAULT; cfg.calSrc = "default";
      cfg.vCal = V_CAL_DEFAULT; icalOf(pid) = I_CAL_DEFAULT;
    } else if (p["tasmota_powercal"].is<float>()) {
      if (PM_STM || PM_ADE || PM_CSE) ERR(-103, "Hier nicht möglich – apower (Referenzlast) oder factor verwenden");
      float pc = p["tasmota_powercal"];
      if (pc < 1000 || pc > 100000) ERR(-103, "tasmota_powercal unplausibel (typ. 8000–20000)");
      pcalOf(pid) = PWR_TASMOTA_PREF * pc / 1e7f; cfg.calSrc = "tasmota";
    } else if (p["factor"].is<float>()) {
      float f = p["factor"];
      if (f < 0.05f || f > 100) ERR(-103, "factor unplausibel");
      pcalOf(pid) = f; cfg.calSrc = "manual";
    } else if (p["apower"].is<float>()) {
      float ref = p["apower"];
      if (ref <= 0 || CH[pid].apower < 1) ERR(-114, "Keine Leistung gemessen – Relais an und Last angeschlossen?");
      float nf = pcalOf(pid) * ref / CH[pid].apower;
      if (nf < 0.05f || nf > 100) ERR(-103, "Ergebnis unplausibel – Referenzwert prüfen");
      pcalOf(pid) = nf; cfg.calSrc = "reference";
    } else ERR(-103, "apower, tasmota_powercal, factor oder reset angeben");
    saveCal();
    out["factor"] = pcalOf(pid);
    out["source"] = cfg.calSrc;
    out["default"] = PWR_CAL_DEFAULT;
    return 0;
  }
#endif
#if HAS_ADDON
  if (pid == 100 && m.startsWith("input.") && exKind) ERR(-105, "Add-on ist auf Fühler eingestellt (SensorAddon.SetConfig mode input für Taster)");
  if (pid == 100 && m.startsWith("input.")) {
    if (m == "input.getstatus") { addonStatus(out.to<JsonObject>()); return 0; }
    if (m == "input.getconfig") { addonConfig(out.to<JsonObject>()); return 0; }
    if (m == "input.setconfig") {
      JsonVariantConst c = p["config"];
      if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
      if (c["name"].is<const char*>()) cfg.exName = c["name"].as<const char*>();
      if (c["type"].is<const char*>()) {
        String v = c["type"].as<const char*>();
        if (v != "switch" && v != "button") ERR(-103, "type: switch|button");
        cfg.exType = v;
      }
      if (c["relay_action"].is<const char*>()) {
        String v = c["relay_action"].as<const char*>();
        if (v != "none" && v != "momentary" && v != "flip" && v != "follow") ERR(-103, "relay_action: none|momentary|flip|follow");
        cfg.exRelay = v;
      }
      if (c["invert"].is<bool>()) cfg.exInvert = c["invert"];
      if (c["addon_out_invert"].is<bool>()) { cfg.exOutLow = c["addon_out_invert"]; xs::outInv = cfg.exOutLow; addonRelease(); }
      saveCfg();
      exCand = exState = readAddon();
      out["restart_required"] = false;
      return 0;
    }
  }
  // Fuehler: Temperature.* (id 100…102) und Humidity.* (id 100) wie Shelly Plus Add-on
  if (m.startsWith("temperature.") || m.startsWith("humidity.")) {
    bool hum = m.startsWith("humidity.");
    int i = pid - 100;
    if (hum ? !(exKind == 2 && pid == 100) : !(i >= 0 && i < XS_MAX && xtActive(i)))
      ERR(-105, "Komponente gibt es nicht – vorhandene Fühler: SensorAddon.GetPeripherals");
    String op = m.substring(m.indexOf('.') + 1);
    if (op == "getstatus") { if (hum) xhStatus(out.to<JsonObject>()); else xtStatus(out.to<JsonObject>(), i); return 0; }
    if (op == "getconfig") { if (hum) xhConfig(out.to<JsonObject>()); else xtConfig(out.to<JsonObject>(), i); return 0; }
    if (op == "setconfig") {
      JsonVariantConst c = p["config"];
      if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
      if (hum) {
        if (c["name"].is<const char*>()) cfg.xhName = c["name"].as<const char*>(); else if (c["name"].isNull() && c.containsKey("name")) cfg.xhName = "";
        if (c["report_thr"].is<float>()) { float v = c["report_thr"]; if (v < 0.1f || v > 50) ERR(-103, "report_thr: 0.1–50 %"); cfg.xhThr = v; }
        if (c["offset"].is<float>()) { float v = c["offset"]; if (v < -50 || v > 50) ERR(-103, "offset: -50–50 %"); cfg.xhOffset = v; }
      } else {
        XTemp x = cfg.xt[i];
        if (c["name"].is<const char*>()) x.name = c["name"].as<const char*>(); else if (c["name"].isNull() && c.containsKey("name")) x.name = "";
        if (c["report_thr_C"].is<float>()) { float v = c["report_thr_C"]; if (v < 0.1f || v > 20) ERR(-103, "report_thr_C: 0.1–20 °C"); x.thr = v; }
        if (c["offset_C"].is<float>()) { float v = c["offset_C"]; if (v < -50 || v > 50) ERR(-103, "offset_C: -50–50 °C"); x.offset = v; }
        if (c.containsKey("over_thr_C")) x.overThr = c["over_thr_C"].is<float>() ? c["over_thr_C"].as<float>() : NAN;
        if (c.containsKey("under_thr_C")) x.underThr = c["under_thr_C"].is<float>() ? c["under_thr_C"].as<float>() : NAN;
        for (const char* k : {"over_act", "under_act"}) if (c[k].is<const char*>()) {
          String v = c[k].as<const char*>();
          if (v != "none" && v != "on" && v != "off") ERR(-103, String(k) + ": none|on|off");
          (k[0] == 'o' ? x.overAct : x.underAct) = v;
        }
        if (!isnan(x.overThr) && !isnan(x.underThr) && x.underThr >= x.overThr) ERR(-103, "under_thr_C muss kleiner als over_thr_C sein");
        float oldOff = cfg.xt[i].offset;
        cfg.xt[i] = x;
        xst[i].zone = 2;                          // Automatik mit dem naechsten Messwert neu bewerten
        if (!isnan(xst[i].tC)) { xst[i].tC += x.offset - oldOff; xst[i].rep = NAN; }
      }
      saveCfg();
      out["restart_required"] = false;
      return 0;
    }
  }
  if (m == "sensoraddon.getperipherals") {
    if (exKind == 0) out["digital_in"]["input:100"].to<JsonObject>();
    else if (exKind == 1) {
      JsonObject d = out["ds18b20"].to<JsonObject>();
      for (int i = 0; i < XS_MAX; i++) if (xtActive(i)) d[String("temperature:") + (100 + i)]["addr"] = cfg.xt[i].addr;
    } else {
      JsonObject d = out["dht22"].to<JsonObject>();
      d["temperature:100"].to<JsonObject>(); d["humidity:100"].to<JsonObject>();
    }
    return 0;
  }
  if (m == "sensoraddon.getconfig") {
    out["mode"] = cfg.exMode; out["active"] = exKindName();
    if (exDetect.length()) out["detected"] = exDetect;
    out["addon_out_invert"] = cfg.exOutLow; out["reads"] = xsReads; out["errors"] = xsErrs;
    return 0;
  }
  if (m == "sensoraddon.setconfig") {
    JsonVariantConst c = p["config"].is<JsonObjectConst>() ? p["config"] : p;
    if (c["addon_out_invert"].is<bool>()) { cfg.exOutLow = c["addon_out_invert"]; addonRelease(); }
    if (c["mode"].is<const char*>()) {
      String v = c["mode"].as<const char*>();
      if (v != "auto" && v != "input" && v != "ds18b20" && v != "dht22") ERR(-103, "mode: auto|input|ds18b20|dht22");
      cfg.exMode = v;
    }
    saveCfg();
    addonRelease();
    addonApplyMode();
    out["mode"] = cfg.exMode; out["active"] = exKindName();
    out["restart_required"] = false;
    mqDirty = true;
    return 0;
  }
  if (m == "sensoraddon.onewirescan") {
    if (exKind == 2) ERR(-105, "Add-on ist auf DHT22 eingestellt");
    uint8_t f[8][8]; int n = 0;
    xsScan(f, 8, n, exKind == 1);
    JsonArray a = out["devices"].to<JsonArray>();
    for (int k = 0; k < n; k++) {
      JsonObject d = a.add<JsonObject>();
      String ad = xs::romStr(f[k]);
      d["type"] = xsTempFamily(f[k][0]) ? "ds18b20" : "unknown"; d["addr"] = ad;
      d["component"] = nullptr;
      for (int i = 0; i < XS_MAX; i++) if (exKind == 1 && cfg.xt[i].addr == ad) d["component"] = String("temperature:") + (100 + i);
    }
    return 0;
  }
  if (m == "sensoraddon.addperipheral") {
    String t = jstr(p["type"], "");
    if (t == "digital_in" || t == "dht22") {
      cfg.exMode = t == "dht22" ? "dht22" : "input"; saveCfg(); addonApplyMode();
      if (t == "dht22") { out["temperature:100"].to<JsonObject>(); out["humidity:100"].to<JsonObject>(); } else out["input:100"].to<JsonObject>();
      return 0;
    }
    if (t != "ds18b20") ERR(-103, "type: ds18b20, dht22 oder digital_in");
    JsonVariantConst at = p["attrs"];
    String ad = jstr(at["addr"], "");
    uint8_t r[8];
    if (!xs::romParse(ad, r) || !xsTempFamily(r[0])) ERR(-103, "attrs.addr: Adresse aus SensorAddon.OneWireScan");
    int cid = at["cid"] | -1, i = -1;
    for (int k = 0; k < XS_MAX; k++) if (cfg.xt[k].addr == ad) i = k;
    if (i < 0) {
      if (cid >= 100 && cid < 100 + XS_MAX) i = cid - 100;
      else for (int k = 0; k < XS_MAX && i < 0; k++) if (!cfg.xt[k].addr.length()) i = k;
      if (i < 0) ERR(-109, "Alle 3 Plätze belegt – erst SensorAddon.RemovePeripheral");
      cfg.xt[i] = XTemp(); cfg.xt[i].addr = ad; xst[i] = XSt();
    }
    if (cfg.exMode != "ds18b20") { cfg.exMode = "ds18b20"; saveCfg(); addonApplyMode(); }
    else { saveCfg(); xsLoadRoms(); }
    out[String("temperature:") + (100 + i)].to<JsonObject>();
    return 0;
  }
  if (m == "sensoraddon.removeperipheral") {
    String comp = jstr(p["component"], "");
    if (exKind != 1 || !comp.startsWith("temperature:")) ERR(-103, "component: temperature:100…102 (nur DS18B20; DHT22/Taster über SensorAddon.SetConfig)");
    int i = comp.substring(12).toInt() - 100;
    if (i < 0 || i >= XS_MAX || !cfg.xt[i].addr.length()) ERR(-105, "Komponente gibt es nicht");
    cfg.xt[i] = XTemp(); xst[i] = XSt();
    saveCfg(); xsLoadRoms();
    xsScanAt = millis();                         // nicht gleich wieder automatisch aufnehmen
    out.set(nullptr);
    return 0;
  }
#endif
#if HAS_IN3
  if (pid == 2) {
    if (m == "input.getstatus") { input3Status(out.to<JsonObject>()); return 0; }
    if (m == "input.getconfig") { input3Config(out.to<JsonObject>()); return 0; }
    if (m == "input.setconfig") {
      JsonVariantConst c = p["config"];
      if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
      if (c["name"].is<const char*>()) cfg.in3Name = c["name"].as<const char*>();
      if (c["type"].is<const char*>()) {
        String v = c["type"].as<const char*>();
        if (v != "switch" && v != "button") ERR(-103, "type: switch|button");
        cfg.in3Type = v;
      }
      if (c["invert"].is<bool>()) { cfg.in3Invert = c["invert"]; in3ActiveLevel = cfg.in3Invert ? LOW : HIGH; }
      if (c["filter"].is<const char*>()) {
        String v = c["filter"].as<const char*>();
        if (v != "ac" && v != "dc") ERR(-103, "filter: ac|dc");
        cfg.inFilter = v;
      }
      saveCfg();
      out["restart_required"] = false;
      return 0;
    }
  }
#endif
#if HAS_IN2
  if (pid == 1) {
    if (m == "input.getstatus") { input2Status(out.to<JsonObject>()); return 0; }
    if (m == "input.getconfig") { input2Config(out.to<JsonObject>()); return 0; }
    if (m == "input.setconfig") {
      JsonVariantConst c = p["config"];
      if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
      if (c["name"].is<const char*>()) cfg.in2Name = c["name"].as<const char*>();
      if (c["type"].is<const char*>()) {
        String v = c["type"].as<const char*>();
        if (v != "switch" && v != "button") ERR(-103, "type: switch|button");
        cfg.in2Type = v;
      }
      if (c["invert"].is<bool>()) { cfg.in2Invert = c["invert"]; in2ActiveLevel = cfg.in2Invert ? LOW : HIGH; }
      if (c["filter"].is<const char*>()) {
        String v = c["filter"].as<const char*>();
        if (v != "ac" && v != "dc") ERR(-103, "filter: ac|dc");
        cfg.inFilter = v;
      }
      saveCfg();
      out["restart_required"] = false;
      return 0;
    }
  }
#endif
  if (m == "input.getstatus") { inputStatus(out.to<JsonObject>()); return 0; }
  if (m == "input.getconfig") { inputConfig(out.to<JsonObject>()); return 0; }
#if HAS_INPUT && !INPUT_ADC
  if (m == "input.diag") {
    // 200 ms den rohen Pin abtasten (ca. alle 100 µs): Anteil HIGH, Flanken -> Netzfrequenz?
    uint32_t hi = 0, n = 0, edges = 0;
#if HAS_IN3
    const int dpin = pid == 2 ? PIN_INPUT3 : pid == 1 ? PIN_INPUT2 : PIN_INPUT;
#elif HAS_IN2
    const int dpin = pid == 1 ? PIN_INPUT2 : PIN_INPUT;
#else
    const int dpin = PIN_INPUT;
#endif
    int last = pinLevel(dpin);
    uint32_t t0 = micros();
    while (micros() - t0 < 200000UL) {
      int v = pinLevel(dpin);
      if (v != last) { edges++; last = v; }
      hi += v; n++;
      delayMicroseconds(100);
    }
    out["samples"] = n; out["high_pct"] = r1(100.0f * hi / n);
    out["edges"] = edges; out["approx_hz"] = r1(edges / 2.0f / 0.2f);
#if HAS_IN3
    if (pid == 2) { out["state"] = in3State; out["filter"] = cfg.inFilter; out["invert"] = cfg.in3Invert; return 0; }
#endif
#if HAS_IN2
    if (pid == 1) { out["state"] = in2State; out["filter"] = cfg.inFilter; out["invert"] = cfg.in2Invert; return 0; }
#endif
    out["state"] = inState; out["filter"] = cfg.inFilter; out["invert"] = cfg.inInvert;
    return 0;
  }
#endif
  if (m == "input.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["name"].is<const char*>()) cfg.inName = c["name"].as<const char*>();
    if (c["type"].is<const char*>()) {
      String v = c["type"].as<const char*>();
      if (v != "switch" && v != "button") ERR(-103, "type: switch|button");
      cfg.inType = v;
    }
    if (c["invert"].is<bool>()) { cfg.inInvert = c["invert"]; inActiveLevel = (cfg.inInvert != (bool)INPUT_ACTIVE_LOW) ? LOW : HIGH; }
    if (c["filter"].is<const char*>()) {
      String v = c["filter"].as<const char*>();
      if (v != "ac" && v != "dc") ERR(-103, "filter: ac|dc");
      cfg.inFilter = v;
    }
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }

  // ---- Sys ----
  if (m == "sys.getstatus") { sysStatus(out.to<JsonObject>()); return 0; }
  if (m == "sys.getconfig") { sysConfig(out.to<JsonObject>()); return 0; }
  if (m == "sys.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    if (c["device"]["name"].is<const char*>()) cfg.name = c["device"]["name"].as<const char*>();
    bool timeChg = false;
    if (c["location"]["tz"].is<const char*>()) { cfg.tz = c["location"]["tz"].as<const char*>(); timeChg = true; }
    if (c["sntp"]["server"].is<const char*>()) { cfg.sntp = c["sntp"]["server"].as<const char*>(); timeChg = true; }
    if (c["ui"]["led"].is<bool>()) { cfg.led = c["ui"]["led"]; updateLed(); }
    JsonVariantConst uc = c["updates"];
    if (uc["url"].is<const char*>()) cfg.updUrl = uc["url"].as<const char*>();
    if (uc["token"].is<const char*>()) cfg.updToken = uc["token"].as<const char*>();
    if (uc["mode"].is<const char*>()) {
      String v = uc["mode"].as<const char*>();
      if (v != "off" && v != "check" && v != "install") ERR(-103, "updates.mode: off|check|install");
      cfg.updMode = v;
    }
    if (uc["hour"].is<int>()) { int h = uc["hour"]; if (h < 0 || h > 23) ERR(-103, "updates.hour: 0–23"); cfg.updHour = h; }
    saveCfg();
    if (timeChg && WiFi.status() == WL_CONNECTED) configTime(cfg.tz.c_str(), cfg.sntp.c_str());
    out["restart_required"] = false;
    return 0;
  }

  // ---- WiFi ----
  if (m == "wifi.getstatus") { wifiStatus(out.to<JsonObject>()); return 0; }
  if (m == "wifi.getconfig") { wifiConfig(out.to<JsonObject>()); return 0; }
  if (m == "wifi.setconfig") {
    JsonVariantConst c = p["config"];
    if (!c.is<JsonObjectConst>()) ERR(-103, "config fehlt");
    JsonVariantConst s = c["sta"];
    if (s.is<JsonObjectConst>()) {
      if (s["ssid"].is<const char*>()) cfg.ssid = s["ssid"].as<const char*>();
      if (s["pass"].is<const char*>()) cfg.pass = s["pass"].as<const char*>();
      if (s["enable"].is<bool>() && !s["enable"].as<bool>()) cfg.ssid = "";
      if (s["ipv4mode"].is<const char*>()) cfg.staticIp = String(s["ipv4mode"].as<const char*>()) == "static";
      if (s["ip"].is<const char*>()) cfg.ip = s["ip"].as<const char*>();
      if (s["netmask"].is<const char*>()) cfg.mask = s["netmask"].as<const char*>();
      if (s["gw"].is<const char*>()) cfg.gw = s["gw"].as<const char*>();
      if (s["nameserver"].is<const char*>()) cfg.dns = s["nameserver"].as<const char*>();
      String fe = nf.fromJson(s["fallback"]);
      if (fe.length()) ERR(-103, fe);
      if (cfg.staticIp) {
        IPAddress t;
        if (!t.fromString(cfg.ip) || !t.fromString(cfg.mask) || !t.fromString(cfg.gw)) ERR(-103, "Statische IP: ip, netmask und gw nötig");
      }
      pendingReconnect = true;
    }
    if (c["ap"]["pass"].is<const char*>()) cfg.apPass = c["ap"]["pass"].as<const char*>();
    if (c["roam"]["enable"].is<bool>()) cfg.roam = c["roam"]["enable"];
    if (c["roam"]["rssi_thr"].is<int>()) cfg.roamRssi = constrain(c["roam"]["rssi_thr"].as<int>(), -90, -50);
    saveCfg();
    out["restart_required"] = false;
    return 0;
  }
  if (m == "wifi.scan") {
    int n = WiFi.scanNetworks();
    JsonArray a = out["results"].to<JsonArray>();
    for (int i = 0; i < n; i++) {
      JsonObject o = a.add<JsonObject>();
      o["ssid"] = WiFi.SSID(i); o["rssi"] = WiFi.RSSI(i); o["channel"] = WiFi.channel(i); o["bssid"] = WiFi.BSSIDstr(i);
      o["auth"] = WiFi.encryptionType(i) == ENC_TYPE_NONE ? 0 : 1;
    }
    WiFi.scanDelete();
    return 0;
  }

  // ---- Webhook ----
#if !LITE
  if (m == "webhook.listsupported") {
    JsonObject t = out["types"].to<JsonObject>();
    for (auto e : EVENTS) t[e].to<JsonObject>();
    return 0;
  }
  if (m == "webhook.list") {
    JsonArray a = out["hooks"].to<JsonArray>();
    for (auto& h : cfg.hooks) hookJson(a.add<JsonObject>(), h);
    out["rev"] = cfg.hookRev;
    return 0;
  }
  if (m == "webhook.create") {
    if (cfg.hooks.size() >= 20) ERR(-109, "Maximal 20 Aktionen");
    if (!p["event"].is<const char*>()) ERR(-103, "event fehlt");
    if (!p["urls"].is<JsonArrayConst>()) ERR(-103, "urls (Array) fehlt");
    Hook h;
    String e = applyHook(h, p);
    if (e.length()) ERR(-103, e);
    h.id = cfg.nextHookId++;
    cfg.hooks.push_back(h);
    cfg.hookRev++;
    saveCfg();
    out["id"] = h.id; out["rev"] = cfg.hookRev;
    return 0;
  }
  if (m == "webhook.update") {
    int id = p["id"] | -1;
    for (auto& h : cfg.hooks) if (h.id == id) {
      Hook tmp = h;
      String e = applyHook(tmp, p);
      if (e.length()) ERR(-103, e);
      h = tmp;
      cfg.hookRev++;
      saveCfg();
      out["rev"] = cfg.hookRev;
      return 0;
    }
    ERR(-105, "Aktion nicht gefunden");
  }
  if (m == "webhook.delete") {
    int id = p["id"] | -1;
    for (size_t i = 0; i < cfg.hooks.size(); i++) if (cfg.hooks[i].id == id) {
      cfg.hooks.erase(cfg.hooks.begin() + i);
      cfg.hookRev++;
      saveCfg();
      out["rev"] = cfg.hookRev;
      return 0;
    }
    ERR(-105, "Aktion nicht gefunden");
  }
  if (m == "webhook.deleteall") {
    cfg.hooks.clear(); cfg.hookRev++; saveCfg();
    out["rev"] = cfg.hookRev;
    return 0;
  }
#endif

  err = "No handler for " + m;
  return 404;
}

#if HAS_RULES
#include "rules.h"             // Regeln im Geraet (Cloud = Editor), Geraet-zu-Geraet per UDP
#endif

// ======================= HTTP =======================
void sendJson(int code, const JsonDocument& d) {
  String s;
  serializeJson(d, s);
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(code, "application/json", s);
}

bool checkAuth() {
  if (!cfg.authPass.length()) return true;
  if (server.authenticate("admin", cfg.authPass.c_str())) return true;
  server.requestAuthentication(DIGEST_AUTH, devId.c_str());
  return false;
}

void setArg(JsonVariant dst, const String& s) {
  if (s == "true") { dst.set(true); return; }
  if (s == "false") { dst.set(false); return; }
  if (s == "null") { dst.set(nullptr); return; }
  if (s.length() && (s[0] == '{' || s[0] == '[' || s[0] == '"')) {
    JsonDocument t;
    if (!deserializeJson(t, s)) { dst.set(t.as<JsonVariantConst>()); return; }
  }
  char* end = nullptr;
  const char* c = s.c_str();
  if (s.length()) {
    long l = strtol(c, &end, 10);
    if (*end == 0) { dst.set(l); return; }
    double d = strtod(c, &end);
    if (*end == 0) { dst.set(d); return; }
  }
  dst.set(s);
}

void handleRpcPost() {
  if (!checkAuth()) return;
  JsonDocument req, res, out;
  if (deserializeJson(req, server.arg("plain"))) {
    res["id"] = nullptr; res["src"] = devId;
    res["error"]["code"] = -32700; res["error"]["message"] = "Ungültiges JSON";
    sendJson(200, res);
    return;
  }
  String method = jstr(req["method"], "");
  String err;
  int code = rpcCall(method, req["params"], out, err, "http");
  res["id"] = req["id"];
  res["src"] = devId;
  if (req["src"].is<const char*>()) res["dst"] = req["src"];
  if (code == 0) res["result"] = out;
  else { res["error"]["code"] = code; res["error"]["message"] = err; }
  sendJson(200, res);
}

void handleRpcGet(const String& method) {
  if (!checkAuth()) return;
  JsonDocument params, out, res;
  if (server.method() == HTTP_POST && server.hasArg("plain") && server.arg("plain").length()) {
    deserializeJson(params, server.arg("plain"));
  } else {
    for (int i = 0; i < server.args(); i++) {
      String n = server.argName(i);
      if (n == "plain") continue;
      setArg(params[n].to<JsonVariant>(), server.arg(i));
    }
  }
  String err;
  int code = rpcCall(method, params, out, err, "http");
  if (code == 0) { sendJson(200, out); return; }
  res["code"] = code; res["message"] = err;
  sendJson(code == 404 ? 404 : (code == -103 ? 400 : 500), res);
}

// ---- Gen1-Kompatibilitaet ----
void gen1Relay(int c = 0) {
  if (!checkAuth()) return;
  Chan& k = CH[c];
  if (server.hasArg("turn")) {
    String t = server.arg("turn");
    float timer = server.hasArg("timer") ? server.arg("timer").toFloat() : -1;
    bool on = t == "on" ? true : t == "off" ? false : !k.on;
    setRelayC(c, on, "http", timer);   // Messfirmware: wird in setRelay ignoriert
  }
  JsonDocument d;
  d["ison"] = k.on; d["has_timer"] = k.tAct;
  d["timer_started"] = k.tAct ? (long)k.tStartedAt : 0;
  d["timer_duration"] = k.tAct ? k.tDurMs / 1000 : 0;
  d["timer_remaining"] = k.tAct ? (k.tDurMs - (millis() - k.tStartMs)) / 1000 : 0;
  d["overpower"] = k.overpower; d["source"] = k.src;
  sendJson(200, d);
}

void gen1Status() {
  if (!checkAuth()) return;
  JsonDocument d;
  JsonObject w = d["wifi_sta"].to<JsonObject>();
  w["connected"] = WiFi.status() == WL_CONNECTED; w["ssid"] = WiFi.SSID();
  w["ip"] = WiFi.localIP().toString(); w["rssi"] = WiFi.RSSI();
#if HAS_DIM
  JsonObject r = d["lights"].to<JsonArray>().add<JsonObject>();
  r["ison"] = CH[0].on; r["brightness"] = lBri; r["has_timer"] = CH[0].tAct; r["source"] = CH[0].src;
  d["overtemperature"] = overtemp; d["loaderror"] = !stmd.online;
#elif HAS_RF
  JsonArray ra = d["relays"].to<JsonArray>();
  for (auto& e : rfList) if (e.type == "switch") { JsonObject r = ra.add<JsonObject>(); r["id"] = e.id; r["ison"] = e.state == 1; r["source"] = e.src; }
  if (!rfRecent.empty()) { JsonObject lc = d["rfcode"].to<JsonObject>(); lc["code"] = rfRecent[0].code; lc["ago"] = (millis() - rfRecent[0].ms) / 1000; }
#elif IS_COVER
  JsonObject ro = d["rollers"].to<JsonArray>().add<JsonObject>();
  ro["state"] = cvDir > 0 ? "open" : (cvDir < 0 ? "close" : "stop");
  ro["power"] = r1(coverPower()); ro["is_valid"] = pmOk(); ro["safety_switch"] = false; ro["overtemperature"] = overtemp;
  ro["stop_reason"] = cvObstructed ? "obstacle" : (cvOverpower ? "overpower" : "normal");
  ro["last_direction"] = cvLastDir > 0 ? "open" : "close";
  ro["current_pos"] = (cvPosControl() && !isnan(cvPos)) ? (int)lroundf(cvLivePos()) : 101;
  ro["calibrating"] = cvCal != 0; ro["positioning"] = cvPosControl();
#elif !NO_OUTPUT
  JsonArray ra = d["relays"].to<JsonArray>();
  for (int c = 0; c < NCH; c++) {
    JsonObject r = ra.add<JsonObject>();
    r["ison"] = CH[c].on; r["has_timer"] = CH[c].tAct; r["overpower"] = CH[c].overpower; r["source"] = CH[c].src;
  }
#endif
#if HAS_PM
  JsonArray ma = d["meters"].to<JsonArray>();
  for (int c = 0; c < NCH; c++) {
    JsonObject mt = ma.add<JsonObject>();
    mt["power"] = r1(CH[c].apower); mt["is_valid"] = true; mt["total"] = (long)(CH[c].energyWh * 60);  // Watt-Minuten wie Gen1
  }
#endif
#if HAS_EM
  { JsonArray ea = d["emeters"].to<JsonArray>();
    bool ok = em7880::ok(); float tp = 0;
    for (int k = 0; k < 3; k++) {
      const em7880::Phase& ph = em7880::ph[k];
      JsonObject e = ea.add<JsonObject>();
      e["power"] = ok ? emRound(ph.w, 100) : 0; e["pf"] = ok ? emRound(emPf(ph), 100) : 0;
      e["current"] = ok ? emRound(ph.a, 100) : 0; e["voltage"] = ok ? emRound(ph.v, 100) : 0;
      e["is_valid"] = ok; e["total"] = round(ph.act * 10) / 10; e["total_returned"] = round(ph.ret * 10) / 10;
      if (ok) tp += ph.w;
    }
    d["total_power"] = emRound(tp, 100); }
#endif
#if HAS_TEMP
  if (!isnan(tempC)) { d["temperature"] = r1(tempC); d["overtemperature"] = overtemp; }
#endif
  JsonArray ins = d["inputs"].to<JsonArray>();
#if HAS_INPUT
  ins.add<JsonObject>()["input"] = inState ? 1 : 0;
#endif
#if HAS_IN2
  ins.add<JsonObject>()["input"] = in2State ? 1 : 0;
#endif
#if HAS_IN3
  ins.add<JsonObject>()["input"] = in3State ? 1 : 0;
#endif
#if HAS_ADDON
  if (exKind == 0) ins.add<JsonObject>()["input"] = exState ? 1 : 0;
  else {                                     // wie Gen1 mit Add-on: ext_temperature / ext_humidity
    JsonObject et = d["ext_temperature"].to<JsonObject>();
    for (int i = 0; i < XS_MAX; i++) if (xtActive(i) && !isnan(xst[i].tC)) {
      JsonObject t = et[String(i)].to<JsonObject>();
      String hw; if (exKind == 1) for (int k = 0; k < 8; k++) { char b[3]; snprintf(b, 3, "%02x", xsRoms[i][k]); hw += b; }
      t["hwID"] = hw; t["tC"] = r1(xst[i].tC); t["tF"] = r1(xst[i].tC * 1.8f + 32);
    }
    JsonObject eh = d["ext_humidity"].to<JsonObject>();
    if (exKind == 2 && !isnan(xhRh)) eh["0"]["value"] = r1(xhRh);
  }
#endif
#if HAS_HT
  {                                          // wie Shelly H&T Gen1: tmp / hum / bat / act_reasons
    float t = htT(), h = htH(), v = htV();
    JsonObject tm = d["tmp"].to<JsonObject>();
    tm["is_valid"] = !isnan(t); if (!isnan(t)) { tm["value"] = r1(t); tm["units"] = "C"; tm["tC"] = r1(t); tm["tF"] = r1(t * 1.8f + 32); }
    JsonObject hu = d["hum"].to<JsonObject>();
    hu["is_valid"] = !isnan(h); if (!isnan(h)) hu["value"] = r1(h);
    JsonObject bt = d["bat"].to<JsonObject>();
    if (!isnan(v)) { bt["value"] = htstm::battPct(v); bt["voltage"] = round(v * 100) / 100.0; }
    d["act_reasons"].to<JsonArray>().add(ht.have ? htstm::wakeName(ht.st.wake) : "unknown");
  }
#endif
  d["mac"] = macStr; d["uptime"] = millis() / 1000;
  d["ram_free"] = ESP.getFreeHeap();
  sendJson(200, d);
}

void handleNotFound() {
  String uri = server.uri();
  if (uri.startsWith("/rpc/")) { handleRpcGet(uri.substring(5)); return; }
#if HAS_ALEXA
  if (alexaHttp()) return;                  // ohne Passwort, Alexa kann sich nicht anmelden
#endif
#if IS_COVER
  if (uri == "/roller/0" || uri == "/roller") {
    // Gen1: go=open|close|stop|to_pos (roller_pos=0..100), duration=s
    if (!checkAuth()) return;
    String go = server.arg("go");
    float dur = server.hasArg("duration") ? server.arg("duration").toFloat() : 0;
    if (go == "open") coverMove(1, "http", NAN, dur);
    else if (go == "close") coverMove(-1, "http", NAN, dur);
    else if (go == "stop") coverStop("http");
    else if (go == "to_pos" && server.hasArg("roller_pos")) coverGoTo(server.arg("roller_pos").toFloat(), "http");
    else if (server.hasArg("roller_pos")) coverGoTo(server.arg("roller_pos").toFloat(), "http");
    JsonDocument d;
    d["state"] = cvDir > 0 ? "open" : (cvDir < 0 ? "close" : "stop");
    d["power"] = r1(coverPower()); d["last_direction"] = cvLastDir > 0 ? "open" : "close";
    d["current_pos"] = (cvPosControl() && !isnan(cvPos)) ? (int)lroundf(cvLivePos()) : 101;
    d["positioning"] = cvPosControl(); d["calibrating"] = cvCal != 0;
    sendJson(200, d);
    return;
  }
#elif !NO_OUTPUT
  if (uri == "/relay/0" || uri == "/relay") { gen1Relay(0); return; }
#if NCH > 1
  if (uri == "/relay/1") { gen1Relay(1); return; }
#endif
#endif
#if IS_RGBW
  // Gen1-API der RGBW2 im Farbmodus: /color/0?turn=on&red=&green=&blue=&white=&gain=&transition=&timer=
  if (uri == "/color/0" || uri == "/color" || uri == "/light/0" || uri == "/light") {
    if (!checkAuth()) return;
    auto arg = [](const char* k) { return server.hasArg(k) ? (int)server.arg(k).toInt() : -1; };
    int r = arg("red"), g = arg("green"), b = arg("blue"), w = arg("white"), gain = arg("gain");
    if (gain < 0) gain = arg("brightness");
    if (server.hasArg("transition")) nextTransition = server.arg("transition").toFloat() / 1000.0f;   // Gen1: ms
    bool chg = r >= 0 || g >= 0 || b >= 0 || w >= 0 || gain >= 0;
    if (chg) lightSetRgbw(gain, r < 0 ? -1 : constrain(r, 0, 255), g < 0 ? -1 : constrain(g, 0, 255), b < 0 ? -1 : constrain(b, 0, 255), w < 0 ? -1 : constrain(w, 0, 255));
    float timer = server.hasArg("timer") ? server.arg("timer").toFloat() : -1;
    if (server.hasArg("turn")) {
      String t = server.arg("turn");
      setRelay(t == "on" ? true : t == "off" ? false : !CH[0].on, "http", timer);
    } else if (chg) lightUpdate();
    JsonDocument d;
    d["ison"] = CH[0].on; d["source"] = CH[0].src; d["has_timer"] = CH[0].tAct;
    d["mode"] = "color"; d["red"] = lRgb[0]; d["green"] = lRgb[1]; d["blue"] = lRgb[2];
    d["white"] = lWhite; d["gain"] = lBri; d["effect"] = 0;
    d["transition"] = (int)(cfg.transition * 1000);
    sendJson(200, d);
    return;
  }
#elif HAS_LIGHT
  if (uri == "/light/0" || uri == "/light") {
    if (!checkAuth()) return;
    int b = server.hasArg("brightness") ? server.arg("brightness").toInt() : -1;
    int c = server.hasArg("temp") ? server.arg("temp").toInt() : -1;
    if (server.hasArg("transition")) nextTransition = server.arg("transition").toFloat() / 1000.0f;   // Gen1: ms
    if (b >= 0 || c >= 0) lightSet(b, c);
    float timer = server.hasArg("timer") ? server.arg("timer").toFloat() : -1;
    if (server.hasArg("turn")) {
      String t = server.arg("turn");
      setRelay(t == "on" ? true : t == "off" ? false : !CH[0].on, "http", timer);
    } else if (b >= 0 || c >= 0) lightUpdate();
    JsonDocument d;
    d["ison"] = CH[0].on; d["source"] = CH[0].src; d["has_timer"] = CH[0].tAct;
    d["mode"] = "white"; d["brightness"] = lBri; d["white"] = 0; d["temp"] = lCt;
    d["transition"] = (int)(cfg.transition * 1000);
    sendJson(200, d);
    return;
  }
#endif
#if HAS_DIM
  if (uri == "/light/0" || uri == "/light") {
    if (!checkAuth()) return;
    int b = server.hasArg("brightness") ? server.arg("brightness").toInt() : -1;
    if (server.hasArg("transition")) nextTransition = server.arg("transition").toFloat() / 1000.0f;   // Gen1: ms
    if (b > 0) lightSet(b);
    float timer = server.hasArg("timer") ? server.arg("timer").toFloat() : -1;
    if (server.hasArg("turn")) {
      String t = server.arg("turn");
      setRelay(t == "on" ? true : t == "off" ? false : !CH[0].on, "http", timer);
    } else if (b > 0) lightUpdate();
    JsonDocument d;
    d["ison"] = CH[0].on; d["source"] = CH[0].src; d["has_timer"] = CH[0].tAct;
    d["mode"] = "white"; d["brightness"] = lBri;
    d["transition"] = (int)(cfg.transition * 1000);
    sendJson(200, d);
    return;
  }
#endif
#if HAS_EM
  if (uri == "/emeter/0" || uri == "/emeter/1" || uri == "/emeter/2") {
    if (!checkAuth()) return;
    int k = uri[8] - '0';
    const em7880::Phase& ph = em7880::ph[k];
    bool ok = em7880::ok();
    JsonDocument d;
    d["power"] = ok ? emRound(ph.w, 100) : 0; d["pf"] = ok ? emRound(emPf(ph), 100) : 0;
    d["current"] = ok ? emRound(ph.a, 100) : 0; d["voltage"] = ok ? emRound(ph.v, 100) : 0;
    d["is_valid"] = ok; d["total"] = round(ph.act * 10) / 10; d["total_returned"] = round(ph.ret * 10) / 10;
    sendJson(200, d);
    return;
  }
#endif
  if (uri == "/meter/0" || (NCH > 1 && uri == "/meter/1")) {
    if (!checkAuth()) return;
    int c = uri.endsWith("1") ? 1 : 0;
    JsonDocument d; d["power"] = r1(CH[c].apower); d["total"] = (long)(CH[c].energyWh * 60);
    sendJson(200, d);
    return;
  }
  if (apActive) {   // Captive Portal
    server.sendHeader("Location", "http://192.168.33.1/", true);
    server.send(302, "text/plain", "");
    return;
  }
  server.send(404, "text/plain", "Nicht gefunden");
}

void setupServer() {
  server.on("/", HTTP_GET, []() {
    if (!checkAuth()) return;
    server.sendHeader("Content-Encoding", "gzip");
    server.send_P(200, "text/html; charset=utf-8", (const char*)INDEX_HTML_GZ, INDEX_HTML_GZ_LEN);
  });
  server.on("/rpc", HTTP_POST, handleRpcPost);
  server.on("/rpc", HTTP_OPTIONS, []() {
    server.sendHeader("Access-Control-Allow-Origin", "*");
    server.sendHeader("Access-Control-Allow-Headers", "Content-Type");
    server.send(204);
  });
  server.on("/shelly", HTTP_GET, []() {
    JsonDocument d; deviceInfo(d.to<JsonObject>()); d["auth"] = cfg.authPass.length() > 0; d["fw"] = FW_VERSION;
    sendJson(200, d);
  });
  server.on("/status", HTTP_GET, gen1Status);
  server.onNotFound(handleNotFound);
#if HAS_HT
  server.addHook([](const String&, const String&, WiFiClient*, ESP8266WebServer::ContentTypeFunction) {
    htActivity();                             // Bedienung haelt die Wachphase offen
    return ESP8266WebServer::CLIENT_REQUEST_CAN_CONTINUE;
  });
#endif
#if HAS_WS
  wsrpc::begin(devId, cfg.authPass,
    [](const String& m, JsonVariantConst p, JsonDocument& o, String& e) { return rpcCall(m, p, o, e, "ws"); },
    [](JsonObject o) { JsonDocument t; String e; if (!rpcCall("Shelly.GetStatus", JsonVariantConst(), t, e, "ws")) o.set(t.as<JsonObjectConst>()); });
  wsrpc::attach(server);                    // GET /rpc mit Upgrade: websocket
#endif
  updater.setup(&server, "/update", "admin", cfg.authPass);
  server.begin();
}

// WLAN-Daten vom Flash-Tool: tools/pagurus_flash.py traegt SSID und Passwort vor dem Aufspielen hinter dem
// Marker ein ("MARKER\0ssid\0pass\0") und korrigiert die Pruefsummen der Datei. Hat beim ersten Start Vorrang
// vor allen uebernommenen Daten.
#define PROV_MARK "PAGURUS-WLAN-SLOT1"
static const char provSlot[128] PROGMEM __attribute__((used, aligned(4))) = PROV_MARK;
static bool provWifi(String& ss, String& pw) {
  char b[129] = {0};
  const char* p = provSlot;
  asm volatile("" : "+r"(p));                    // Inhalt erst zur Laufzeit lesen (wird nachtraeglich gepatcht)
  memcpy_P(b, p, 128);
  const size_t m = sizeof(PROV_MARK);            // inkl. \0
  if (memcmp(b, PROV_MARK, m) || !b[m]) return false;
  ss = String(b + m);
  size_t o = m + ss.length() + 1;
  pw = o < 128 ? String(b + o) : String();
  return ss.length() > 0 && ss.length() <= 32;
}

// Kandidat i als WLAN uebernehmen (feste IP nur, wenn IP, Maske und Gateway zusammenpassen)
void applyCand(size_t i) {
  const WifiCand& c = wifiCands[i];
  cfg.ssid = c.ssid; cfg.pass = c.pass; cfg.staticIp = false;
  IPAddress a, m, g;
  bool ok = c.ip.ip.length() && a.fromString(c.ip.ip) && m.fromString(c.ip.mask) && g.fromString(c.ip.gw)
            && (uint32_t)m != 0 && (uint32_t)a != 0 && (uint32_t)a != (uint32_t)g
            && (((uint32_t)a & (uint32_t)m) == ((uint32_t)g & (uint32_t)m));
  if (ok) {
    cfg.staticIp = true; cfg.ip = c.ip.ip; cfg.mask = c.ip.mask; cfg.gw = c.ip.gw;
    cfg.dns = c.ip.dns.length() ? c.ip.dns : c.ip.gw;
  }
  LOGF("WLAN-Kandidat %u/%u: %s (%s)\n", (unsigned)i + 1, (unsigned)wifiCands.size(), c.ssid.c_str(), c.src.c_str());
}

// ======================= Setup / Loop =======================
bool softReset = false;      // Neustart ohne Stromausfall (Update, Restart, Absturz)
#if HAS_DIM
// STM32-Reset- und Boot-Pins nicht anfassen: der Dimmer leuchtet ueber einen Neustart des ESP weiter
extern "C" void resetPins() {
  for (int i = 0; i <= 16; ++i)
    if (!isFlashInterfacePin(i) && i != PIN_STM_NRST && i != PIN_STM_BOOT0) pinMode(i, INPUT);
}
#endif
#if HAS_RELAY
// Bei einem Software-Neustart (Update, Restart, Absturz) behaelt der ESP8266 seine GPIO-Ausgaenge.
// Der Arduino-Core setzt sie in initPins() aber alle auf INPUT -> Relais faellt ab. Die Original-
// Firmware macht das nicht; deshalb wird der Relais-Pin hier ausgelassen.
extern "C" void resetPins() {
  for (int i = 0; i <= 16; ++i) {
    bool rel = false;
    for (int c = 0; c < NCH; c++) if (i == RELAY_PIN[c]) rel = true;
    if (!isFlashInterfacePin(i) && !rel) pinMode(i, INPUT);
  }
}
bool relayLatched[NCH];      // Relais war vor dem Neustart an
#endif

// Geraete-ID-Praefix: bis 1.21 hiessen alle Geraete hermit-<variante>-<mac>. Die ID ist zugleich MQTT-Praefix,
// Hostname und Schluessel in der Cloud – vorhandene Geraete behalten sie deshalb. Gemerkt in /idpre
// (ueberlebt auch das Zuruecksetzen); nur frisch geflashte Geraete heissen pagurus-…
String devPrefix() {
  File f = LittleFS.open("/idpre", "r");
  if (f) {
    String s = f.readString(); f.close(); s.trim();
    if (s.startsWith("hermit-") || s.startsWith("pagurus-")) return s;
  }
  String pre = DEV_PREFIX;
  if (LittleFS.exists("/config.json")) pre = "hermit-" + pre.substring(8);   // Update von hermit-Firmware
  f = LittleFS.open("/idpre", "w");
  if (f) { f.print(pre); f.close(); }
  return pre;
}

void setup() {
  {
    uint32_t r = ESP.getResetInfoPtr()->reason;
    softReset = r == REASON_SOFT_RESTART || r == REASON_EXCEPTION_RST || r == REASON_SOFT_WDT_RST;
  }
#if HAS_DIM
  digitalWrite(PIN_STM_BOOT0, LOW);  pinMode(PIN_STM_BOOT0, OUTPUT);   // erst Pegel, dann Ausgang:
  digitalWrite(PIN_STM_NRST, HIGH);  pinMode(PIN_STM_NRST, OUTPUT);    // kein kurzer Reset-Impuls
#endif
#if HAS_RELAY
  for (int c = 0; c < NCH; c++) {
    uint8_t pin = RELAY_PIN[c];
    const bool inv = (RELAY_INV_MASK >> c) & 1;
    relayLatched[c] = softReset && (GPE & (1UL << pin)) && (((GPO >> pin) & 1) != inv);
#if IS_COVER
    relayLatched[c] = false;                 // Rollladen: nach Neustart steht der Motor (Position waere unbekannt)
#endif
    digitalWrite(pin, (relayLatched[c] != inv) ? HIGH : LOW);
    pinMode(pin, OUTPUT);
  }
#endif
#if IS_RGBW
  analogWriteRange(1023); analogWriteFreq(1000);
  for (int i = 0; i < 4; i++) { pinMode(PWM_PINS[i], OUTPUT); analogWrite(PWM_PINS[i], 0); }
#elif HAS_LIGHT
  analogWriteRange(1023); analogWriteFreq(1000);
  pinMode(PIN_PWM_COLD, OUTPUT); pinMode(PIN_PWM_WARM, OUTPUT);
  analogWrite(PIN_PWM_COLD, 0); analogWrite(PIN_PWM_WARM, 0);
#endif
#if HAS_LED
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, LED_OFF_LEVEL);
#endif
#ifdef PIN_LED_LINK
  pinMode(PIN_LED_LINK, OUTPUT);
  digitalWrite(PIN_LED_LINK, LED_OFF_LEVEL);
#endif
#ifdef PIN_LED_AUX
  pinMode(PIN_LED_AUX, OUTPUT);
  digitalWrite(PIN_LED_AUX, LED_OFF_LEVEL);
#endif
#if HAS_ADDON
  Serial.begin(115200, SERIAL_8N1, SERIAL_TX_ONLY);   // RX (GPIO3) gehoert dem Add-on
#elif HAS_RF
  Serial.begin(19200);                                 // UART0 gehoert dem EFM8 (Portisch)
#elif PM_CSE
  cse::begin();
#elif !UART_AS_GPIO
  Serial.begin(115200);
#endif
#if HAS_HT
  htstm::begin(); ht.t0 = millis();            // STM32 will 500 ms Ruhe nach dem Freigeben der Leitungen
#endif
  LOGLN(F("\nRiffOS " FW_VERSION));
  LOGF("Flash: Header %u KB, Chip %u KB, OTA frei %u KB\n",
                ESP.getFlashChipSize() / 1024, ESP.getFlashChipRealSize() / 1024, ESP.getFreeSketchSpace() / 1024);
  if (ESP.getFlashChipRealSize() < ESP.getFlashChipSize())
    LOGLN(F("WARNUNG: Chip kleiner als Firmware-Layout!"));

  // Erster Start (Dateisystem noch nicht formatiert): vorher WLAN der Original-Shelly-Firmware sichern
  std::vector<WifiCand> mgCands;
  // Absturzschutz: zaehlt Neustarts durch Absturz/Watchdog in Folge (RTC-Speicher ueberlebt Soft-Resets)
  {
    struct { uint32_t magic, n; } rb;
    ESP.rtcUserMemoryRead(96, (uint32_t*)&rb, sizeof rb);
    uint32_t r = ESP.getResetInfoPtr()->reason;
    if (rb.magic != 0x48524D54) rb.n = 0;
    rb.magic = 0x48524D54;
    rb.n = (r == REASON_EXCEPTION_RST || r == REASON_SOFT_WDT_RST || r == REASON_WDT_RST) ? rb.n + 1 : 0;
    ESP.rtcUserMemoryWrite(96, (uint32_t*)&rb, sizeof rb);
    safeMode = rb.n >= 3;
    if (safeMode) LOGLN(F("Abgesicherter Start: mehrere Abstuerze in Folge"));
  }
#if FLASH_1M
  // 1 MB: das Dateisystem liegt ueber den Tasmota-Einstellungen – WLAN vor dem Formatieren lesen
  if (!safeMode) { WifiCand c; if (tasimport::readWifi(c.ssid, c.pass, &c.ip)) { c.src = "tasmota"; mgCands.push_back(c); } }
#endif
  // Ohne das formatiert LittleFS.begin() ein fremdes Dateisystem selbst (autoFormat ist Standard) und liefert
  // true – dann liefen WLAN-Import und calib.dat-Suche nie, und fs1 der Original-Firmware waere schon geloescht.
  LittleFS.setConfig(LittleFSConfig(false));
  if (!LittleFS.begin()) {
#if HAS_MGOS
    if (!safeMode) mgosimport::readAll(mgCands);
#endif
#if HAS_EM
    if (!safeMode) emStockFound = em7880::scanStock(emStockCal);   // calib.dat der Original-Firmware
#endif
    LittleFS.format(); LittleFS.begin();
  }

  uint8_t mac[6];
  WiFi.macAddress(mac);
  char b[13];
  snprintf(b, sizeof b, "%02X%02X%02X%02X%02X%02X", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
  macStr = b;
  String lower = macStr; lower.toLowerCase();
  devId = devPrefix() + "-" + lower;

  loadCal();
#if HAS_EM
  emLoadCal();
  if (emStockFound && em7880::calSrc == "default") { em7880::cal = emStockCal; em7880::calSrc = "stock-fs"; emSaveCal(); }
  emLoadTotals();
#endif
  bool firstBoot = !LittleFS.exists("/config.json") && !LittleFS.exists("/noimport");
  loadCfg();
  if (firstBoot && !cfg.ssid.length() && !safeMode) {   // nur beim allerersten Start: WLAN (und feste IP) uebernehmen
    // Kandidaten: SDK-Speicher (zuletzt vom Chip benutzt) -> Original-Firmware (beide Bereiche) -> Tasmota
    { WifiCand c; if (provWifi(c.ssid, c.pass)) { c.src = "flash-tool"; addCand(wifiCands, c); } }
    struct station_config sc;
    if (wifi_station_get_config_default(&sc) && sc.ssid[0]) {
      char ss[33] = {0}, pw[65] = {0};
      memcpy(ss, sc.ssid, 32); memcpy(pw, sc.password, 64);
      WifiCand c; c.ssid = ss; c.pass = pw; c.src = "sdk";
      addCand(wifiCands, c);
    }
    for (auto& c : mgCands) addCand(wifiCands, c);
    { WifiCand c; if (tasimport::readWifi(c.ssid, c.pass, &c.ip)) { c.src = "tasmota"; addCand(wifiCands, c); } }
    if (wifiCands.size() > 1) {
      // Netze, die gerade zu sehen sind, nach vorn (Reihenfolge sonst beibehalten)
      WiFi.mode(WIFI_STA);
      int n = WiFi.scanNetworks(false, true);
      std::vector<WifiCand> vis, rest;
      for (auto& c : wifiCands) {
        bool seen = false;
        for (int k = 0; k < n && !seen; k++) seen = WiFi.SSID(k) == c.ssid;
        (seen ? vis : rest).push_back(c);
      }
      WiFi.scanDelete();
      wifiCands = vis; wifiCands.insert(wifiCands.end(), rest.begin(), rest.end());
    }
    if (!wifiCands.empty()) {
      applyCand(0);
      saveCfg();
      if (wifiCands.size() > 1) { candActive = true; candIdx = 0; }
      else wifiCands.clear();
    }
  }
  loadEnergy();
#if HAS_RULES
  rulesBegin();
#endif
#if PM_ADE
  ade::init(PIN_SDA, PIN_SCL);
#endif
#if HAS_EM
  em7880::init(PIN_SDA, PIN_SCL, PIN_EM_IRQ0, PIN_EM_IRQ1, PIN_EM_RST);
#endif
#ifdef PIN_BTN
  pinMode(PIN_BTN, INPUT_PULLUP);
#endif

#if HAS_ADDON
  pinMode(PIN_ADDON_OUT, OUTPUT);
  addonRelease();
  pinMode(PIN_ADDON_IN, INPUT_PULLUP);
  delay(20);
  exState = exCand = readAddon();
  addonApplyMode();                          // Taster oder Fuehler (bei „auto“: 1-Wire-Fuehler suchen)
#endif

#if HAS_INPUT
  // Eingang
  inActiveLevel = (cfg.inInvert != (bool)INPUT_ACTIVE_LOW) ? LOW : HIGH;
#if INPUT_ADC
  { long a = 0; for (int i = 0; i < 8; i++) { a += adcRead(); delay(2); } adcIdle = a / 8; }
#else
  pinMode(PIN_INPUT, INPUT_ACTIVE_LOW && PIN_INPUT != 16 ? INPUT_PULLUP : INPUT);   // GPIO16 kennt keinen Pull-up
#if PIN_INPUT != 16
  attachInterrupt(digitalPinToInterrupt(PIN_INPUT), inIsr, CHANGE);
#endif
#endif
  inLastActiveMs = millis() - 1000;
  uint32_t t0 = millis();
  while (millis() - t0 < 80) { inState = inCand = sampleInput(millis()); delay(1); }
  inCandMs = millis();
#endif
#if HAS_IN2
  in2ActiveLevel = cfg.in2Invert ? LOW : HIGH;
  pinMode(PIN_INPUT2, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_INPUT2), in2Isr, CHANGE);
  in2LastActiveMs = millis() - 1000;
  { uint32_t t1 = millis(); while (millis() - t1 < 80) { in2State = in2Cand = sampleInput2(millis()); delay(1); } }
  in2CandMs = millis();
#endif
#if HAS_IN3
  in3ActiveLevel = cfg.in3Invert ? LOW : HIGH;
  pinMode(PIN_INPUT3, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_INPUT3), in3Isr, CHANGE);
  in3LastActiveMs = millis() - 1000;
  { uint32_t t1 = millis(); while (millis() - t1 < 80) { in3State = in3Cand = sampleInput3(millis()); delay(1); } }
  in3CandMs = millis();
#endif
#if HAS_DIM
  // STM32: nach Stromausfall neu starten; nach Neustart des ESP laeuft er weiter und behaelt die Helligkeit
  loadLight();
  bool stmAdopt = false, stmOn = false;
  stmd.begin(&Serial, msClock); stmd.pauseFn = msPause;
  dimCalLoad();
  stmd.leading = cfg.leadEdge; stmd.fadeRate = cfg.stmFade;
  if (softReset) stmd.keepState(); else stmReset();
  {
    uint32_t t1 = millis();
    while (millis() - t1 < 1500 && (stmd.proto == stmd.NONE || !stmd.briValid)) { stmd.tick(true, stmReset, msPause); delay(2); }
  }
  if (softReset && stmd.briValid) {
    stmAdopt = true; stmOn = stmd.bri > 0;
    if (stmOn) { lBri = (int)lroundf(dimPct(stmd.bri)); curBri = lBri; lastHw = stmd.bri; }
  }
#endif
#if HAS_LIGHT
  loadLight();
  powerCycleCheck();
  if (resetWifiPending) { resetWifiPending = false; cfg.ssid = ""; cfg.pass = ""; cfg.staticIp = false; ESP.eraseConfig(); saveCfg(); }
#endif

  // Startzustand Relais
#if IS_COVER
  cvLoad();
  cvRelays(0);
  if (cvPosControl() && !isnan(cvPos)) cvState = cvPos >= 100 ? CV_OPEN : (cvPos <= 0 ? CV_CLOSED : CV_STOPPED);
  if (!softReset) {                          // nach Stromausfall
    if (cfg.ch[0].initial == "open") coverMove(1, "init");
    else if (cfg.ch[0].initial == "closed") coverMove(-1, "init");
  }
#endif
#if HAS_RF
  rfLoad();
  efm.begin(&Serial, []() -> uint32_t { return millis(); }, rfOnCode);
  delay(50);
  efm.setMode(rfMode);
  rfdx.onFrame = [](const uint16_t* p, uint16_t n) { rfdPublish("/rf/pulses", p, n); };
  rfdx.onRaw = [](const uint16_t* p, uint16_t n) { rfdPublish("/rf/raw", p, n); };
  rfdx.begin();
#endif
#if !IS_COVER && !HAS_RF && !NO_OUTPUT
  for (int c = NCH - 1; c >= 0; c--) {      // Kanal 0 zuletzt (setRelay unten)
  bool start = false;
  const String& ini = cfg.ch[c].initial;
  if (ini == "on") start = true;
  else if (ini == "restore_last") start = loadRelayState(c);
#if HAS_IN2
  else if (ini == "match_input") start = c == 0 ? inState : in2State;
#else
  else if (ini == "match_input") start = inState;
#endif
#if HAS_RELAY
  if (softReset) start = relayLatched[c];   // Neustart ohne Stromausfall: Zustand unveraendert lassen
#endif
#if HAS_DIM
  if (stmAdopt) start = stmOn;
#endif
#if IS_METER
  start = true;
  if (LittleFS.exists("/trip")) {           // Abschaltung vor dem Stromausfall noch nicht quittiert
    File f = LittleFS.open("/trip", "r");
    String r = f ? f.readString() : "";
    if (f) f.close();
    if (r == "overtemp") overtemp = true; else CH[0].overpower = true;
    start = false;
  }
#endif
  setRelayC(c, start, "init");
  }
#endif

#if HAS_PM && !PM_STM && !PM_ADE && !PM_CSE
  pinMode(PIN_CF, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_CF), cfIsr, RISING);
#if HAS_CF1
  pinMode(PIN_SEL, OUTPUT); digitalWrite(PIN_SEL, SEL_VOLT_LEVEL);   // mit Spannung beginnen
  pinMode(PIN_CF1, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_CF1), cf1Isr, RISING);
  selSinceMs = millis();
#endif
#endif
#if HAS_PM
  lastPmMs = minuteStartMs = lastEnergySaveMs = millis();
#endif

#if HAS_HT
  htStart(firstBoot);
#endif
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.mode(WIFI_STA);
  nfLoadLease(); nf.begin();
  wifiLostMs = millis();
  if (cfg.ssid.length()) startSTA();
  bool apNow = !cfg.ssid.length() || safeMode;
#if HAS_HT
  apNow = apNow || ht.forceAp;
#endif
  if (apNow) startAP();

  setupServer();
  LOGLN("ID: " + devId);
}


// ---- MQTT: Status, Ereignisse, RPC ----
void mqStatusComp(const String& comp) {
  if (!cfg.mqStatusNtf) return;
  JsonDocument d; JsonObject o = d.to<JsonObject>();
  if (comp == "sys") sysStatus(o);
  else if (comp == "wifi") wifiStatus(o);
#if HAS_LIGHT
  else if (comp == COMP ":0") cctStatus(o);
#elif HAS_DIM
  else if (comp == "light:0") lightStatus(o);
#elif IS_COVER
  else if (comp == "cover:0") coverStatus(o);
#elif HAS_RF
  else if (comp == "rf") rfStatus(o);
  else if (comp.startsWith("switch:")) { RfEntry* e = rfFind(comp.substring(7).toInt()); if (e) rfSwitchStatus(o, *e); else return; }
#elif !NO_OUTPUT
  else if (comp.startsWith("switch:") && comp.substring(7).toInt() < NCH) switchStatus(o, comp.substring(7).toInt());
#endif
#if HAS_EM
  else if (comp == "em:0") emStatus(o);
  else if (comp == "emdata:0") emDataStatus(o);
#endif
#if HAS_INPUT
  else if (comp == "input:0") inputStatus(o);
#endif
#if HAS_IN2
  else if (comp == "input:1") input2Status(o);
#endif
#if HAS_IN3
  else if (comp == "input:2") input3Status(o);
#endif
#if HAS_ADDON
  else if (addonComp(comp, o)) {}
#endif
#if HAS_HT
  else if (comp == "temperature:0") htTempStatus(o);
  else if (comp == "humidity:0") htHumStatus(o);
  else if (comp == "devicepower:0") htPowerStatus(o);
  else if (comp == "ht") htStatus(o);
#endif
  else return;
  mqPub(mqPre() + "/status/" + comp, d, true);
}

// Eine Komponente sofort melden: status/<komp> und NotifyStatus (Fuehlerwerte bei Aenderung)
void mqNotifyComp(const String& comp) {
  bool toMq = cfg.mqEnable && mq.connected();
  if (toMq) mqStatusComp(comp);
  toMq = toMq && cfg.mqRpcNtf;
#if HAS_WS
  bool toWs = wsrpc::any();
#else
  const bool toWs = false;
#endif
  if (!toMq && !toWs) return;
  JsonDocument d;
  d["src"] = devId; d["dst"] = mqPre() + "/events"; d["method"] = "NotifyStatus";
  JsonObject p = d["params"].to<JsonObject>();
  p["ts"] = validTime() ? (double)time(nullptr) : (double)(millis() / 1000);
#if HAS_ADDON
  if (!addonComp(comp, p[comp].to<JsonObject>())) return;
#else
  return;
#endif
  if (toMq) mqPub(mqPre() + "/events/rpc", d);
#if HAS_WS
  if (toWs) wsrpc::notify(d);
#endif
}

// NotifyStatus mit dem Hauptkomponenten-Status (MQTT events/rpc und WebSocket)
void ntfStatusDoc(JsonDocument& d) {
  d["src"] = devId; d["dst"] = mqPre() + "/events"; d["method"] = "NotifyStatus";
  JsonObject p = d["params"].to<JsonObject>();
  p["ts"] = validTime() ? (double)time(nullptr) : (double)(millis() / 1000);
#if HAS_LIGHT
  cctStatus(p[COMP ":0"].to<JsonObject>());
#elif HAS_DIM
  lightStatus(p["light:0"].to<JsonObject>());
#elif IS_COVER
  coverStatus(p["cover:0"].to<JsonObject>());
#elif HAS_RF
  for (auto& e : rfList) if (e.type == "switch") rfSwitchStatus(p[String("switch:") + e.id].to<JsonObject>(), e);
#elif HAS_HT
  htTempStatus(p["temperature:0"].to<JsonObject>());   // Shelly H&T: Fuehler sind die Hauptkomponenten
  htHumStatus(p["humidity:0"].to<JsonObject>());
  htPowerStatus(p["devicepower:0"].to<JsonObject>());
#elif NO_OUTPUT
  inputStatus(p["input:0"].to<JsonObject>());   // Shelly i3: Eingaenge sind die Hauptkomponenten
  input2Status(p["input:1"].to<JsonObject>());
  input3Status(p["input:2"].to<JsonObject>());
#else
  for (int c = 0; c < NCH; c++) switchStatus(p[String("switch:") + c].to<JsonObject>(), c);
#endif
#if HAS_EM
  emStatus(p["em:0"].to<JsonObject>());
  emDataStatus(p["emdata:0"].to<JsonObject>());
#endif
}

void mqStatusAll() {
  static const char* comps[] = {
#if HAS_LIGHT
    COMP ":0",
#elif HAS_DIM
    "light:0",
#elif IS_COVER
    "cover:0",
#elif HAS_RF
    "rf",
#elif !NO_OUTPUT
    "switch:0",
#if NCH > 1
    "switch:1",
#endif
#endif
#if HAS_EM
    "em:0", "emdata:0",
#endif
#if HAS_INPUT
    "input:0",
#endif
#if HAS_IN2
    "input:1",
#endif
#if HAS_IN3
    "input:2",
#endif
#if HAS_HT
    "temperature:0", "humidity:0", "devicepower:0", "ht",
#endif
    "sys", "wifi" };
  for (auto c : comps) mqStatusComp(c);
#if HAS_ADDON
  if (exKind == 0) mqStatusComp("input:100");
  else {
    for (int i = 0; i < XS_MAX; i++) if (xtActive(i)) mqStatusComp(String("temperature:") + (100 + i));
    if (exKind == 2) mqStatusComp("humidity:100");
  }
#endif
#if HAS_RF
  for (auto& e : rfList) if (e.type == "switch") mqStatusComp(String("switch:") + e.id);
#endif
  if (cfg.mqRpcNtf) {                       // NotifyStatus mit dem Hauptkomponenten-Status
    JsonDocument d;
    ntfStatusDoc(d);
    mqPub(mqPre() + "/events/rpc", d);
  }
  mqLastStatus = millis();
}

void mqInfo() {
  JsonDocument d; JsonObject o = d.to<JsonObject>();
  deviceInfo(o);
  o["ip"] = WiFi.localIP().toString();
  o["name"] = cfg.name.length() ? cfg.name : (const char*)nullptr;
  mqPub(mqPre() + "/info", d, true);
}

void mqttEvent(const String& ev, int cid) {
  bool toMq = cfg.mqEnable && mq.connected() && cfg.mqRpcNtf;
#if HAS_WS
  bool toWs = wsrpc::any();
  wsDirty = true;
#else
  const bool toWs = false;
#endif
  if (toMq || toWs) {
    int dot = ev.indexOf('.');
    String comp = dot > 0 ? ev.substring(0, dot) : ev;
    String evn = dot > 0 ? ev.substring(dot + 1) : ev;
    if (comp == "input") {                  // Tasterereignisse mit den Gen2-Namen wie Shelly Plus i4
      if (evn == "button_push") evn = "single_push";
      else if (evn == "button_doublepush") evn = "double_push";
      else if (evn == "button_longpush") evn = "long_push";
      else if (evn == "button_down") evn = "btn_down";
      else if (evn == "button_up") evn = "btn_up";
    }
    JsonDocument d;
    d["src"] = devId; d["dst"] = mqPre() + "/events"; d["method"] = "NotifyEvent";
    double ts = validTime() ? (double)time(nullptr) : (double)(millis() / 1000);
    d["params"]["ts"] = ts;
    JsonObject e = d["params"]["events"].to<JsonArray>().add<JsonObject>();
    e["component"] = comp == "sys" ? comp : comp + ":" + String(cid);
    e["id"] = cid; e["event"] = evn; e["ts"] = ts;
    if (toMq) mqPub(mqPre() + "/events/rpc", d);
#if HAS_WS
    if (toWs) wsrpc::notify(d);
#endif
  }
  mqDirty = true;                           // Status zeitnah nachschieben
}

void mqCallback(char* topic, uint8_t* payload, unsigned int len) {
  JsonDocument req, out, res;
  if (deserializeJson(req, payload, len)) return;
  String method = jstr(req["method"], "");
  String src = jstr(req["src"], "");
  if (!method.length()) return;
#if HAS_HT
  htActivity();
#endif
  String err;
  int code = rpcCall(method, req["params"], out, err, "mqtt");
  if (!src.length()) return;                // ohne src keine Antwort (wie Gen2)
  res["id"] = req["id"]; res["src"] = devId; res["dst"] = src;
  if (code == 0) res["result"] = out;
  else { res["error"]["code"] = code; res["error"]["message"] = err; }
  mqPub(src + "/rpc", res);
  mqDirty = true;
#if HAS_WS
  wsDirty = true;
#endif
}

void handleMqtt() {
  if (!cfg.mqEnable || safeMode) { if (mq.connected()) mq.disconnect(); return; }
  if (WiFi.status() != WL_CONNECTED) return;
  if (!mq.connected()) {
    if ((int32_t)(millis() - mqNextTry) < 0) return;
    String host = cfg.mqServer; int port = 1883;
    int c = host.lastIndexOf(':');
    if (c > 0) { port = host.substring(c + 1).toInt(); host = host.substring(0, c); }
    if (!host.length()) { mqNextTry = millis() + 30000; return; }
    mq.setServer(host.c_str(), port);
    mq.setBufferSize(2048);
    mq.setKeepAlive(30);            // Broker meldet ein abgezogenes Geraet nach ca. 45 s offline
    mq.setSocketTimeout(5);
    mq.setCallback(mqCallback);
    mqNet.setTimeout(2000);
    String cid = cfg.mqClientId.length() ? cfg.mqClientId : devId;
    String will = mqPre() + "/online";
    bool ok = cfg.mqUser.length()
      ? mq.connect(cid.c_str(), cfg.mqUser.c_str(), cfg.mqPass.c_str(), will.c_str(), 0, true, "false")
      : mq.connect(cid.c_str(), nullptr, nullptr, will.c_str(), 0, true, "false");
    if (!ok) {
      mqFails++; mqErr = mq.state();
      garp.now();                   // Router findet uns evtl. nicht mehr (ARP): sofort neu melden
      mqNextTry = millis() + mqBackoff; mqBackoff = min<uint32_t>(mqBackoff * 2, 120000); return;
    }
    mqFails = 0;
    mqBackoff = 5000;
    mq.publish(will.c_str(), "true", true);
    mq.subscribe((mqPre() + "/rpc").c_str());
    mqInfo();
    mqStatusAll();
#if HAS_HT
    if (!ht.sent) { ht.sent = true; ht.sentMs = millis(); }
#endif
    return;
  }
  mq.loop();
#if HAS_PM || HAS_EM
  const uint32_t iv = 15000;
#else
  const uint32_t iv = 60000;
#endif
  if (mqDirty || millis() - mqLastStatus > iv) { mqDirty = false; mqStatusAll(); }
}

#if HAS_HT
// ---- Shelly H&T: Wachphasen ----
void htStart(bool firstBoot) {
  while (millis() - ht.t0 < 500) delay(5);
  for (int i = 0; i < 6 && !ht.link; i++) { ht.link = htstm::version(ht.ver); if (!ht.link) delay(30); }
  if (ht.link) {
    if (!htstm::params(htTThrRaw(), htHThrRaw(), 0)) LOGLN(F("H&T: Parameter nicht bestaetigt"));   // wie Original: erst 0
    for (int i = 0; i < 9 && !ht.have; i++) { ht.have = htstm::status(ht.st); if (!ht.have) delay(30); }
  }
  uint8_t w = ht.have ? ht.st.wake : 0, f = ht.have ? ht.st.flags : 0;
  LOGF("H&T: STM %s (0x%02X), Weckgrund %s, Flags 0x%02X, %.2f C, %.1f %%, %.2f V, Fehler %u\n",
       ht.link ? "ok" : "antwortet nicht", (unsigned)ht.ver, htstm::wakeName(w), f, ht.st.tC, ht.st.rh, ht.st.battV,
       (unsigned)htstm::errors);
  bool btn = w & htstm::WK_BUTTON;
  if (btn && (f & htstm::FL_FACTORY) && LittleFS.exists("/config.json")) {
    LOGLN(F("H&T: Werksreset per Taste"));
    LittleFS.remove("/config.json"); LittleFS.remove("/htap"); LittleFS.remove("/lease");
    { File nf = LittleFS.open("/noimport", "w"); if (nf) nf.close(); }
    ESP.eraseConfig();
    cfg = Cfg();
  }
  if (btn && (f & htstm::FL_RESET_AP)) ht.forceAp = true;
  bool soft = ESP.getResetInfoPtr()->reason == REASON_SOFT_RESTART;
  const char* why = !ht.link ? "STM32 antwortet nicht" : !ht.have ? "kein Status vom STM32" : btn ? "Taste" :
                    (w & htstm::WK_POWERUP) ? "Batterie eingelegt" : !cfg.ssid.length() ? "WLAN nicht eingerichtet" :
                    safeMode ? "abgesicherter Start" : firstBoot ? "erster Start" : soft ? "Neustart" : nullptr;
  if (why) {
    ht.session = true; ht.why = why; ht.sessStartMs = millis();
    if (ht.link) {
      if (htstm::keepAwake((uint16_t)cfg.htAwake)) ht.sessEndMs = millis() + (uint32_t)cfg.htAwake * 800;
      else { ht.sessEndMs = millis() + 20000; LOGLN(F("H&T: wach halten nicht bestaetigt")); }
    } else {
      ht.sessEndMs = 0;                       // ohne STM (z. B. Strom vom USB-Adapter): wach bleiben
    }
    LOGF("H&T: Wachphase (%s), %lu s\n", why, ht.sessEndMs ? (unsigned long)(ht.sessEndMs - millis()) / 1000 : 0UL);
  } else {
    ht.why = htstm::wakeName(w);
    ht.deadlineMs = millis() + (uint32_t)cfg.htMaxRun * 1000;
  }
}

// Wachphase verlaengern (der STM haelt etwa 88 % der Anfrage, wir enden bei 80 %)
void htExtend(uint16_t s) {
  if (!ht.session || !ht.link || ht.down || ht.sleepReq) return;
  uint32_t now = millis();
  if (ht.sessEndMs && (int32_t)(ht.sessEndMs - now) > (int32_t)s * 600) return;   // noch genug Zeit
  if (htstm::keepAwake(s)) ht.sessEndMs = now + (uint32_t)s * 800;
}

// Bedienung (Weboberflaeche, RPC): Wachphase offen halten, hoechstens 30 min am Stueck
void htActivity() {
  if (!ht.session || millis() - ht.sessStartMs > 1800000UL) return;
  htExtend(300);
}

void htSleep(const char* why) {
  if (ht.down) return;
  ht.why = why;
  LOGF("H&T: abschalten (%s) nach %lu ms, Weckwert %u (%d s)\n", why, (unsigned long)millis(), htWakeValue(), cfg.htPeriod);
  if (mq.connected()) {
    if (ht.session) { ht.session = false; mqStatusComp("ht"); }   // Cloud: Sitzung vorbei, schlaeft wieder
    mq.loop(); mq.disconnect();               // sauber trennen: kein Last Will „offline“
  }
  delay(20);
  ht.down = true; ht.downMs = millis();
  if (ht.link) htstm::shutdown(htTThrRaw(), htHThrRaw(), htWakeValue());
}

void htLoop() {
  uint32_t now = millis();
  if (ht.down) {
    if (now - ht.downMs > 5000) {             // noch Strom (z. B. USB-Adapter): wach bleiben, in 2 min erneut
      LOGLN(F("H&T: STM hat nicht abgeschaltet – bleibe wach"));
      ht.down = false; ht.sleepReq = false; ht.session = true; ht.why = "nicht abgeschaltet";
      ht.sessStartMs = now; ht.sessEndMs = now + 120000;
    }
    return;
  }
  if (ht.session) {
    if (!ht.sessEndMs || (int32_t)(now - ht.sessEndMs) < 0) return;
    if (updPendingInstall || updPendingCheck || rebootAt) { htExtend(120); return; }   // Update/Neustart abwarten
    htSleep(ht.sleepReq ? "HT.Sleep" : "Wachzeit abgelaufen");
    return;
  }
  // Meldung: WLAN, MQTT, Werte, abschalten
  bool up = WiFi.status() == WL_CONNECTED;
  if (!up && apTarget && !ht.wifiRetry && now - staStartMs > 7000) {   // letzter AP nicht da: frei verbinden
    ht.wifiRetry = true;
    WiFi.disconnect();
    startSTA();
  }
  if (!ht.sent && up && (!cfg.mqEnable || !cfg.mqServer.length()) && now - wifiUpMs > 1500) { ht.sent = true; ht.sentMs = now; }
  if (ht.sent && now - ht.sentMs >= 400) htSleep("gemeldet");
  else if ((int32_t)(now - ht.deadlineMs) >= 0) htSleep(up ? "Zeitlimit (MQTT)" : "Zeitlimit (WLAN)");
}
#endif

#if HAS_WS
// NotifyStatus per WebSocket: nach Aenderungen (hoechstens alle 100 ms) und regelmaessig wie bei MQTT
void wsNtfLoop() {
  static uint32_t last = 0;
  if (!wsrpc::any()) { wsDirty = false; return; }
#if HAS_PM || HAS_EM
  const uint32_t iv = 15000;
#else
  const uint32_t iv = 60000;
#endif
  if ((wsDirty && millis() - last > 100) || millis() - last > iv) {
    wsDirty = false; last = millis();
    JsonDocument d;
    ntfStatusDoc(d);
    wsrpc::notify(d);
  }
}
#endif

void loop() {
  static bool bootOk = false;
  if (!bootOk && millis() > 60000) {        // eine Minute stabil: Absturzzaehler zuruecksetzen
    bootOk = true;
    struct { uint32_t magic, n; } rb = {0x48524D54, 0};
    ESP.rtcUserMemoryWrite(96, (uint32_t*)&rb, sizeof rb);
  }
  server.handleClient();
  if (apActive) dnsServer.processNextRequest();
  if (mdnsUp) MDNS.update();
  handleWifi();
  handleInput();
  handleInput2();
  handleInput3();
  handleBoardBtn();
  handleLight();
#if HAS_LIGHT
  if (pcycleClearAt && millis() > pcycleClearAt) { pcycleClearAt = 0; LittleFS.remove("/pcycle"); }
#endif
  handleAddon();
  handleTimer();
  handlePm();
#if HAS_EM
  em7880::loop();
  { static uint32_t emSaveMs = 0;            // Zaehlerstaende alle 5 min sichern (nur bei Aenderung)
    if (millis() - emSaveMs > 300000UL) { emSaveMs = millis(); if (fabs(emSum() - em7880::savedSum) > 0.5) emSaveTotals(); } }
#endif
  handleCover();
#if HAS_RF
  handleRf();
#endif
  handleTemp();
  handleLed();
  processQueue();
  handleMqtt();
#if HAS_WS
  wsrpc::loop();
  wsNtfLoop();
#endif
#if HAS_RULES
  rulesLoop();
#endif
#if HAS_ALEXA
  alexaLoop();
#endif
  handleUpdate();
#if HAS_HT
  htLoop();
#endif
  if (rebootAt && (int32_t)(millis() - rebootAt) >= 0) {
    saveEnergy();
    delay(100);
    ESP.restart();
  }
}

#endif  // PAGURUS_LOADER
