// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Variante DEV_BLE: Bluetooth-Bruecke (ESP32). Hoert Bluetooth-Werbung passiv mit (sendet selbst nichts) und gibt sie
// so an die Pagurus Cloud weiter, wie es ein Shelly Gen2+/Gen3 als BLU-Gateway tut – die Cloud braucht dafuer nichts Neues:
//   BTHome v2 (Shelly BLU Button/RC Button 4/Wall Switch 4, H&T, Door/Window, Motion …, ATC/PVVX-Fuehler):
//     Komponenten bthomedevice:<200+platz> (Empfang, Batterie) und bthomesensor:<id> (je Messwert), Abfrage per
//     Shelly.GetComponents, Werte als <praefix>/status/<komponente>, Tastendruck als NotifyEvent der bthomedevice-
//     Komponente (single_push … mit idx = Taste ab 0) – genau das wertet cloud/app/blu.py aus.
//     Verschluesselte Geraete (AES-CCM, BTHome-Schluessel) gehen mit eingetragenem Schluessel.
//   Victron Instant Readout (Hersteller 0x02E1): Ereignis "victron" {addr, rssi, data} wie das Shelly-Script
//     pagurus-victron (je Geraet hoechstens alle 5 s) – entschluesselt wird in der Cloud (cloud/app/victron.py).
//   Anwesenheit: Anhaenger, iBeacons und Schluesselfinder als Ereignis "anwesenheit" wie das Shelly-Script
//     pagurus-anwesenheit; die Cloud (cloud/app/anwesenheit.py) schickt die Liste per BleBridge.SetPresence.
// Format nach bthome.io (Objekt-IDs, Verschluesselung) und Shelly-BLE-Doku (Herstellerdaten 0x0BA9, Modell-IDs).
#pragma once
#include <NimBLEDevice.h>
#include <mbedtls/ccm.h>
#include <sys/time.h>

#define AC_METHODS "Shelly.GetComponents", "BleBridge.GetStatus", "BleBridge.GetConfig", "BleBridge.SetConfig", "BleBridge.SetDevice", "BleBridge.Scan", "BleBridge.SetPresence", "BleBridge.PresenceScan",
#define BB_MAX 32            // BTHome-Geraete (Plaetze)
#define BB_VAL 10            // Messwerte je Geraet
#define BB_SEEN 16           // gehoerte, (noch) nicht uebernommene BTHome-Geraete
#define BB_VIC 12            // Victron-Geraete
#define BB_IGN 16            // ignorierte Adressen
#define BB_VIC_MS 5000       // Victron je Geraet hoechstens alle 5 s weitergeben (wie das Shelly-Script)
#define BB_BEAT_MS 60000     // Geraete ohne Paketnummer: unveraenderte Werte hoechstens jede Minute melden
#define BP_ADDR 32           // Anwesenheit: feste Adressen
#define BP_UUID 8            // … iBeacon-UUIDs
#define BP_NAME 8            // … gesendete Namen
#define BP_KNOWN 16          // Adressen, die zuletzt einen gesuchten Namen gesendet haben
#define BP_LAST 64           // Drossel je Geraet
#define BP_NAME_MS 90000     // Name so lange nicht gehoert: jede Minute kurz aktiv nach Namen fragen
#define BB_PAGE 8            // Shelly.GetComponents: Komponenten je Antwort (MQTT-Puffer)

// ======================= Daten =======================
struct BbAdv {               // eine Werbung, vom Bluetooth-Task an loop() (Queue)
  uint8_t addr[6];           // in Anzeige-Reihenfolge (aa:bb:cc:dd:ee:ff)
  int8_t rssi;
  uint8_t kind;              // 1 BTHome (Service 0xFCD2), 2 Victron (Hersteller 0x02E1)
  uint8_t len;
  uint8_t d[29];             // BTHome: Service-Daten ab Geraeteinfo-Byte; Victron: Herstellerdaten ab 0x10
  uint16_t model;            // Shelly-Modell-ID aus Herstellerdaten 0x0BA9 (0 = keine)
  char name[16];
};
struct BbVal { uint8_t obj = 0, idx = 0; bool isBool = false; double v = 0; uint32_t at = 0; time_t ts = 0; };
struct BbDev {
  bool used = false;
  uint8_t addr[6] = {0};
  String name, model, fw;    // model = Shelly-Modellkennung (SBHT-003C …), sonst leer
  String adName;             // Name aus der Werbung (nur Anzeige)
  uint16_t modelId = 0;
  uint8_t key[16] = {0}; bool hasKey = false;
  // Laufzeit
  int rssi = 0, bat = -1, pid = -1; uint32_t ctr = 0; bool enc = false;
  uint32_t at = 0, pubAt = 0, pkts = 0, errs = 0; time_t ts = 0;
  String err;
  BbVal val[BB_VAL]; uint8_t nv = 0;
};
struct BbSeen { uint8_t addr[6]; int rssi; bool enc; uint16_t model; char name[16]; uint32_t at, n; };
struct BbVic { uint8_t addr[6]; int rssi; uint16_t mid; uint8_t mode; uint32_t at, sentAt, n; };

BbDev bbd[BB_MAX];
BbSeen bbSeen[BB_SEEN]; int bbSeenN = 0;
BbVic bbVic[BB_VIC]; int bbVicN = 0;
uint8_t bbIgn[BB_IGN][6]; int bbIgnN = 0;
bool bbAuto = true;          // neue unverschluesselte BTHome-Geraete selbst uebernehmen
int bbMinRssi = -85;         // … ab diesem Empfang
bool bbVicOn = true;         // Victron weitergeben
uint32_t bbRev = 1;          // Stand der Komponentenliste (cfg_rev)
volatile uint32_t bbAdvN = 0, bbDrops = 0, bbBtN = 0, bbVicRx = 0;
uint32_t bbSent = 0, bbEvents = 0;
bool bbAllSent = false;
QueueHandle_t bbQ;
double bbLastTs = 0;

// Anwesenheit: Liste der Cloud und Treffer. bpMx schuetzt Liste und Zuordnung (Bluetooth-Task <-> loop)
struct BpHit { uint8_t kind; uint8_t addr[6]; int8_t rssi; bool beacon; uint8_t uuid[16]; uint16_t major, minor; char name[30]; };
enum { BP_K_ADDR = 1, BP_K_UUID, BP_K_NAME, BP_K_SCAN };
struct BpLast { uint32_t key = 0, at = 0; };
struct BpKnown { bool used = false; uint8_t addr[6]; uint8_t n; };
SemaphoreHandle_t bpMx; QueueHandle_t bpQ;
uint8_t bpAddr[BP_ADDR][6]; int bpAddrN = 0;
uint8_t bpUuid[BP_UUID][16]; int bpUuidN = 0;
char bpName[BP_NAME][30]; volatile uint32_t bpNameAt[BP_NAME] = {0}; int bpNameN = 0;
BpKnown bpKnown[BP_KNOWN]; int bpKnownPos = 0;
BpLast bpLast[BP_LAST];
uint32_t bpMinMs = 10000, bpHits = 0;
volatile bool bpScanOn = false; uint32_t bpScanAt = 0, bpScanMs = 0;

// Shelly-Modell-ID (Herstellerdaten 0x0BA9 bzw. BTHome-Objekt 0xF0) -> Modellkennung, wie sie die Cloud kennt (blu.py)
struct BbModel { uint16_t id; const char* idn; };
static const BbModel BB_MODELS[] = {
  {0x0001, "SBBT-002C"}, {0x0002, "SBDW-002C"}, {0x0003, "SBHT-003C"}, {0x0005, "SBMO-003Z"},
  {0x0006, "SBBT-EU01B"}, {0x0007, "SBBT-004CEU"}, {0x0008, "SBTR-001AEU"}, {0x0009, "SBRC-005B"},
  {0x000B, "SBWS-90CM"}, {0x000C, "SBHT-103C"},
};
const char* bbModelName(uint16_t id) {
  for (auto& m : BB_MODELS) if (m.id == id) return m.idn;
  return nullptr;
}

// BTHome-v2-Objekte: ID, Laenge, vorzeichenbehaftet, Faktor, Nachkommastellen, Ja/Nein-Wert
struct BbObj { uint8_t id, len; bool sgn; float f; uint8_t dec; bool isBool; };
static const BbObj BB_OBJ[] = {
  {0x00, 1, 0, 1, 0, 0}, {0x01, 1, 0, 1, 0, 0}, {0x02, 2, 1, 0.01f, 2, 0}, {0x03, 2, 0, 0.01f, 2, 0},
  {0x04, 3, 0, 0.01f, 2, 0}, {0x05, 3, 0, 0.01f, 2, 0}, {0x06, 2, 0, 0.01f, 2, 0}, {0x07, 2, 0, 0.01f, 2, 0},
  {0x08, 2, 1, 0.01f, 2, 0}, {0x09, 1, 0, 1, 0, 0}, {0x0A, 3, 0, 0.001f, 3, 0}, {0x0B, 3, 0, 0.01f, 2, 0},
  {0x0C, 2, 0, 0.001f, 3, 0}, {0x0D, 2, 0, 1, 0, 0}, {0x0E, 2, 0, 1, 0, 0}, {0x0F, 1, 0, 1, 0, 1},
  {0x10, 1, 0, 1, 0, 1}, {0x11, 1, 0, 1, 0, 1}, {0x12, 2, 0, 1, 0, 0}, {0x13, 2, 0, 1, 0, 0},
  {0x14, 2, 0, 0.01f, 2, 0},
  {0x15, 1, 0, 1, 0, 1}, {0x16, 1, 0, 1, 0, 1}, {0x17, 1, 0, 1, 0, 1}, {0x18, 1, 0, 1, 0, 1}, {0x19, 1, 0, 1, 0, 1},
  {0x1A, 1, 0, 1, 0, 1}, {0x1B, 1, 0, 1, 0, 1}, {0x1C, 1, 0, 1, 0, 1}, {0x1D, 1, 0, 1, 0, 1}, {0x1E, 1, 0, 1, 0, 1},
  {0x1F, 1, 0, 1, 0, 1}, {0x20, 1, 0, 1, 0, 1}, {0x21, 1, 0, 1, 0, 1}, {0x22, 1, 0, 1, 0, 1}, {0x23, 1, 0, 1, 0, 1},
  {0x24, 1, 0, 1, 0, 1}, {0x25, 1, 0, 1, 0, 1}, {0x26, 1, 0, 1, 0, 1}, {0x27, 1, 0, 1, 0, 1}, {0x28, 1, 0, 1, 0, 1},
  {0x29, 1, 0, 1, 0, 1}, {0x2A, 1, 0, 1, 0, 1}, {0x2B, 1, 0, 1, 0, 1}, {0x2C, 1, 0, 1, 0, 1}, {0x2D, 1, 0, 1, 0, 1},
  {0x2E, 1, 0, 1, 0, 0}, {0x2F, 1, 0, 1, 0, 0},
  {0x3A, 1, 0, 1, 0, 0}, {0x3C, 2, 0, 1, 0, 0}, {0x3D, 2, 0, 1, 0, 0}, {0x3E, 4, 0, 1, 0, 0},
  {0x3F, 2, 1, 0.1f, 1, 0}, {0x40, 2, 0, 1, 0, 0}, {0x41, 2, 0, 0.1f, 1, 0}, {0x42, 3, 0, 0.001f, 3, 0},
  {0x43, 2, 0, 0.001f, 3, 0}, {0x44, 2, 0, 0.01f, 2, 0}, {0x45, 2, 1, 0.1f, 1, 0}, {0x46, 1, 0, 0.1f, 1, 0},
  {0x47, 2, 0, 0.1f, 1, 0}, {0x48, 2, 0, 1, 0, 0}, {0x49, 2, 0, 0.001f, 3, 0}, {0x4A, 2, 0, 0.1f, 1, 0},
  {0x4B, 3, 0, 0.001f, 3, 0}, {0x4C, 4, 0, 0.001f, 3, 0}, {0x4D, 4, 0, 0.001f, 3, 0}, {0x4E, 4, 0, 0.001f, 3, 0},
  {0x4F, 4, 0, 0.001f, 3, 0}, {0x50, 4, 0, 1, 0, 0}, {0x51, 2, 0, 0.001f, 3, 0}, {0x52, 2, 0, 0.001f, 3, 0},
  {0x55, 4, 0, 0.001f, 3, 0}, {0x56, 2, 0, 1, 0, 0}, {0x57, 1, 1, 1, 0, 0}, {0x58, 1, 1, 0.35f, 2, 0},
  {0x59, 1, 1, 1, 0, 0}, {0x5A, 2, 1, 1, 0, 0}, {0x5B, 4, 1, 1, 0, 0}, {0x5C, 4, 1, 0.01f, 2, 0},
  {0x5D, 2, 1, 0.001f, 3, 0}, {0x5E, 2, 0, 0.01f, 2, 0}, {0x5F, 2, 0, 0.1f, 1, 0}, {0x60, 1, 0, 1, 0, 0},
  {0x61, 2, 0, 1, 0, 0}, {0x62, 4, 1, 0.000001f, 6, 0}, {0x63, 4, 1, 0.000001f, 6, 0}, {0x64, 1, 0, 1, 0, 0},
  {0x65, 1, 0, 1, 0, 0}, {0x66, 2, 0, 0.01f, 2, 0}, {0x67, 1, 0, 1, 0, 0},
  {0xF0, 2, 0, 1, 0, 0}, {0xF1, 4, 0, 1, 0, 0}, {0xF2, 3, 0, 1, 0, 0},
};
const BbObj* bbObj(uint8_t id) {
  for (auto& o : BB_OBJ) if (o.id == id) return &o;
  return nullptr;
}

// Tastenereignis (Objekt 0x3A) -> Shelly-Ereignis
const char* bbPress(uint8_t v) {
  switch (v) {
    case 1: return "single_push"; case 2: return "double_push"; case 3: return "triple_push";
    case 4: return "long_push"; case 5: return "long_double_push"; case 6: return "long_triple_push";
    default: return nullptr;   // 0 = nichts, 0x80/0x81 Halten: wertet die Cloud nicht aus
  }
}

// ======================= Hilfen =======================
String bbAddrStr(const uint8_t* a) {
  char b[18]; snprintf(b, sizeof b, "%02x:%02x:%02x:%02x:%02x:%02x", a[0], a[1], a[2], a[3], a[4], a[5]);
  return String(b);
}
bool bbParseAddr(const char* s, uint8_t* out) {
  int n = 0; unsigned v;
  while (*s && n < 6) {
    while (*s == ':' || *s == '-' || *s == ' ') s++;
    if (sscanf(s, "%2x", &v) != 1) return false;
    out[n++] = v; s += 2;
  }
  return n == 6;
}
bool bbHex(const char* s, uint8_t* out, size_t n) {
  if (strlen(s) != n * 2) return false;
  for (size_t i = 0; i < n; i++) { unsigned v; if (sscanf(s + i * 2, "%2x", &v) != 1) return false; out[i] = v; }
  return true;
}
int bbFind(const uint8_t* a) { for (int i = 0; i < BB_MAX; i++) if (bbd[i].used && !memcmp(bbd[i].addr, a, 6)) return i; return -1; }
bool bbIgnored(const uint8_t* a) { for (int i = 0; i < bbIgnN; i++) if (!memcmp(bbIgn[i], a, 6)) return true; return false; }
int bbDevId(int i) { return 200 + i; }
int bbSensId(int i, const BbVal& v) { return 10000 + i * 1000 + v.obj * 8 + v.idx; }   // fest je Platz, Objekt, Index

bool bbTimeOk() { return time(nullptr) > 1700000000; }
double bbNow() {                                   // Unix-Zeit mit ms, je Meldung eindeutig (Doppel-Erkennung der Cloud)
  struct timeval tv; gettimeofday(&tv, nullptr);
  double t = tv.tv_sec + (tv.tv_usec / 1000) / 1000.0;
  if (t <= bbLastTs) t = bbLastTs + 0.001;
  bbLastTs = t;
  return t;
}

// ======================= Einstellungen =======================
void bbLoadCfg() {
  Preferences p; p.begin("blebr", true);
  bbAuto = p.getBool("auto", true); bbMinRssi = p.getInt("rssi", -85); bbVicOn = p.getBool("vic", true);
  bbIgnN = p.getBytes("ign", bbIgn, sizeof bbIgn) / 6;
  for (int i = 0; i < BB_MAX; i++) {
    String s(i); BbDev& d = bbd[i];
    d.used = p.getBytes(("a" + s).c_str(), d.addr, 6) == 6;
    if (!d.used) continue;
    d.name = p.getString(("n" + s).c_str(), "");
    d.model = p.getString(("m" + s).c_str(), "");
    d.modelId = p.getUShort(("i" + s).c_str(), 0);
    d.hasKey = p.getBytes(("k" + s).c_str(), d.key, 16) == 16;
  }
  p.end();
}

void bbSaveGlobal() {
  Preferences p; p.begin("blebr", false);
  p.putBool("auto", bbAuto); p.putInt("rssi", bbMinRssi); p.putBool("vic", bbVicOn);
  p.putBytes("ign", bbIgn, bbIgnN * 6);
  p.end();
}

void bbSaveDev(int i) {
  Preferences p; p.begin("blebr", false);
  String s(i); const BbDev& d = bbd[i];
  if (!d.used) {
    for (const char* k : {"a", "n", "m", "i", "k"}) p.remove((k + s).c_str());
  } else {
    p.putBytes(("a" + s).c_str(), d.addr, 6);
    p.putString(("n" + s).c_str(), d.name);
    p.putString(("m" + s).c_str(), d.model);
    p.putUShort(("i" + s).c_str(), d.modelId);
    if (d.hasKey) p.putBytes(("k" + s).c_str(), d.key, 16); else p.remove(("k" + s).c_str());
  }
  p.end();
}

// ======================= Bluetooth (eigener Task von NimBLE) =======================
// Werbung gegen die Anwesenheits-Liste pruefen (Reihenfolge wie im Shelly-Script: Adresse, iBeacon, Name, Suche)
void bpCheck(NimBLEAdvertisedDevice* dev) {
  if (!bpAddrN && !bpUuidN && !bpNameN && !bpScanOn) return;
  BpHit h; memset(&h, 0, sizeof h);
  const uint8_t* n = dev->getAddress().getNative();
  for (int k = 0; k < 6; k++) h.addr[k] = n[5 - k];
  h.rssi = dev->getRSSI();
  for (int m = 0; m < dev->getManufacturerDataCount(); m++) {
    std::string md = dev->getManufacturerData(m);
    const uint8_t* d = (const uint8_t*)md.data();
    if (md.size() >= 24 && d[0] == 0x4C && d[1] == 0x00 && d[2] == 0x02 && d[3] == 0x15) {
      h.beacon = true; memcpy(h.uuid, d + 4, 16);
      h.major = d[20] << 8 | d[21]; h.minor = d[22] << 8 | d[23];
      break;
    }
  }
  if (dev->haveName()) { std::string nm = dev->getName(); strlcpy(h.name, nm.c_str(), sizeof h.name); }
  if (xSemaphoreTake(bpMx, pdMS_TO_TICKS(5)) != pdTRUE) return;
  for (int i = 0; i < bpAddrN && !h.kind; i++) if (!memcmp(bpAddr[i], h.addr, 6)) h.kind = BP_K_ADDR;
  if (h.beacon) for (int i = 0; i < bpUuidN && !h.kind; i++) if (!memcmp(bpUuid[i], h.uuid, 16)) h.kind = BP_K_UUID;
  if (!h.kind && bpNameN) {
    int slot = -1, idx = -1;
    for (int i = 0; i < BP_KNOWN; i++) if (bpKnown[i].used && !memcmp(bpKnown[i].addr, h.addr, 6)) slot = i;
    if (h.name[0]) for (int i = 0; i < bpNameN; i++) if (!strcmp(bpName[i], h.name)) idx = i;
    if (idx >= 0) {                                  // Adresse merken: viele Pakete kommen ohne Namen an
      if (slot < 0) { slot = bpKnownPos; bpKnownPos = (bpKnownPos + 1) % BP_KNOWN; }
      bpKnown[slot].used = true; memcpy(bpKnown[slot].addr, h.addr, 6); bpKnown[slot].n = idx;
    } else if (slot >= 0) idx = bpKnown[slot].n;
    if (idx >= 0) { h.kind = BP_K_NAME; strlcpy(h.name, bpName[idx], sizeof h.name); bpNameAt[idx] = millis(); }
  }
  xSemaphoreGive(bpMx);
  if (!h.kind && bpScanOn && h.rssi > -80) h.kind = BP_K_SCAN;
  if (h.kind) xQueueSend(bpQ, &h, 0);
}

class BbScanCb : public NimBLEAdvertisedDeviceCallbacks {
 public:
  void onResult(NimBLEAdvertisedDevice* dev) override {
    bbAdvN++;
    bpCheck(dev);
    BbAdv a; memset(&a, 0, sizeof a);
    std::string sd = dev->getServiceData(NimBLEUUID((uint16_t)0xFCD2));
    if (sd.size() >= 1) {
      a.kind = 1; a.len = min(sd.size(), sizeof a.d); memcpy(a.d, sd.data(), a.len);
    }
    for (int m = 0; m < dev->getManufacturerDataCount(); m++) {
      std::string md = dev->getManufacturerData(m);
      if (md.size() < 3) continue;
      uint16_t co = (uint8_t)md[0] | (uint8_t)md[1] << 8;
      if (co == 0x0BA9) {                                   // Shelly: Bloecke Typ + Daten (Flags 2, MAC 6, Modell 2)
        for (size_t k = 2; k < md.size();) {
          uint8_t t = md[k++];
          size_t l = t == 0x01 ? 2 : t == 0x0A ? 6 : t == 0x0B ? 2 : 0;
          if (!l || k + l > md.size()) break;
          if (t == 0x0B) a.model = (uint8_t)md[k] | (uint8_t)md[k + 1] << 8;
          k += l;
        }
      } else if (co == 0x02E1 && !a.kind && md.size() >= 2 + 9 && (uint8_t)md[2] == 0x10) {   // Victron Instant Readout
        a.kind = 2; a.len = min(md.size() - 2, sizeof a.d); memcpy(a.d, md.data() + 2, a.len);
      }
    }
    if (!a.kind) return;
    if (a.kind == 1) bbBtN++; else bbVicRx++;
    const uint8_t* n = dev->getAddress().getNative();       // little endian -> Anzeige-Reihenfolge
    for (int k = 0; k < 6; k++) a.addr[k] = n[5 - k];
    a.rssi = dev->getRSSI();
    if (dev->haveName()) { std::string nm = dev->getName(); strlcpy(a.name, nm.c_str(), sizeof a.name); }
    if (xQueueSend(bbQ, &a, 0) != pdTRUE) bbDrops++;
  }
};
BbScanCb bbCb;

// Passiv liefert die Werbung oft keinen Namen/kein Modell (steht in der Scan-Antwort). Darum kurz aktiv fragen:
// 20 s nach dem Start und danach alle 10 min, solange ein Geraet noch ohne Modell ist (Dauer 8 s).
// Die Dauer zaehlt bbLoop selbst: Ohne Verbindungs-Rollen (platformio.ini: CENTRAL/PERIPHERAL aus) meldet NimBLE 1.4.3
// das Ende einer befristeten Suche nicht und setzt seinen Zustand nicht zurueck (ble_gap_disc_complete, nur unter
// NIMBLE_BLE_CONNECT). Der Funkteil sucht dann nicht mehr, isScanning() bleibt aber wahr. Darum immer unbefristet starten.
bool bbActive = false; uint32_t bbActiveAt = 0, bbActiveMs = 0, bbActiveN = 0;
uint32_t bbScanFails = 0, bbScanRestarts = 0;      // Suche liess sich nicht umschalten / kam ohne Werbung neu in Gang

bool bbStopScan() {
  NimBLEScan* sc = NimBLEDevice::getScan();
  int rc = ble_gap_disc_cancel();                  // nicht sc->stop(): das leert die Liste, waehrend der Host-Task sie noch nutzt
  if (rc != 0 && rc != BLE_HS_EALREADY) { bbScanFails++; return false; }
  delay(20);                                       // Host-Task arbeitet wartende Werbungen ab
  NimBLEScanResults rest = sc->getResults();       // aktiv gesehen, aber ohne Scan-Antwort: noch nicht gemeldet
  for (auto it = rest.begin(); it != rest.end(); ++it) bbCb.onResult(*it);
  return true;                                     // die Liste leert der naechste start()
}

bool bbStartScan() {
  NimBLEScan* sc = NimBLEDevice::getScan();
  sc->setAdvertisedDeviceCallbacks(&bbCb, true);   // jede Werbung melden (Tasten, Paketnummern)
  sc->setActiveScan(false);                        // passiv: nur zuhoeren, Batterien der Fuehler schonen
  sc->setInterval(100); sc->setWindow(80);         // WLAN braucht Luft (Koexistenz)
  sc->setDuplicateFilter(false);
  sc->setMaxResults(0);                            // nichts speichern, nur Rueckruf
  bool ok = sc->start(0, nullptr, false);
  if (!ok) bbScanFails++;
  return ok;
}

void bbActiveScan(uint32_t sec) {
  if (!bbStopScan()) return;
  NimBLEScan* sc = NimBLEDevice::getScan();
  sc->setActiveScan(true);
  bbActiveAt = millis(); bbActiveMs = sec * 1000; bbActiveN++;
  bbActive = sc->start(0, nullptr, false);
  if (!bbActive) { bbScanFails++; bbStartScan(); }
}

// ======================= MQTT (Shelly-Format) =======================
void bbDevStatus(int i, JsonObject o) {
  const BbDev& d = bbd[i];
  o["id"] = bbDevId(i);
  if (d.at) o["rssi"] = d.rssi;
  if (d.bat >= 0) o["battery"] = d.bat;
  if (d.pid >= 0) o["packet_id"] = d.pid;
  if (d.ts) o["last_updated_ts"] = (double)d.ts;
  o["paired"] = true;
}

void bbValJson(JsonVariant dst, const BbVal& v) {
  if (v.isBool) { dst.set(v.v != 0); return; }
  const BbObj* o = bbObj(v.obj);
  int dec = o ? o->dec : 2;
  double m = pow(10, dec);
  double r = round(v.v * m) / m;
  if (dec == 0) dst.set((long long)r); else dst.set(r);
}

void bbSensStatus(int i, const BbVal& v, JsonObject o) {
  o["id"] = bbSensId(i, v);
  bbValJson(o["value"].to<JsonVariant>(), v);
  if (v.ts) o["last_updated_ts"] = (double)v.ts;
}

void bbPubDev(int i) {
  JsonDocument a; bbDevStatus(i, a.to<JsonObject>());
  mqPub(mqPre() + "/status/bthomedevice:" + String(bbDevId(i)), a, true); bbSent++;
}
void bbPubVal(int i, const BbVal& v) {
  JsonDocument a; bbSensStatus(i, v, a.to<JsonObject>());
  mqPub(mqPre() + "/status/bthomesensor:" + String(bbSensId(i, v)), a, true); bbSent++;
}

void bbPubEvent(const String& comp, int id, const char* ev, JsonVariantConst extra) {
  JsonDocument n;
  n["src"] = devId; n["dst"] = mqPre() + "/events"; n["method"] = "NotifyEvent";
  bool tok = bbTimeOk(); double ts = tok ? bbNow() : 0;
  if (tok) n["params"]["ts"] = ts;
  JsonObject e = n["params"]["events"].to<JsonArray>().add<JsonObject>();
  e["component"] = comp; e["id"] = id; e["event"] = ev;
  if (tok) e["ts"] = ts;
  if (!extra.isNull()) for (JsonPairConst kv : extra.as<JsonObjectConst>()) e[kv.key()] = kv.value();
  mqPub(mqPre() + "/events/rpc", n, false); bbEvents++;
}

// Neue Komponenten: die Cloud liest die Liste neu ein (wie beim Shelly nach "new_objects")
void bbNewObjects(int i) {
  bbRev++;
  if (!mq.connected()) return;
  JsonDocument x;
  bbPubEvent("bthomedevice:" + String(bbDevId(i)), bbDevId(i), "new_objects", x.as<JsonVariantConst>());
}

// ======================= Auswertung (loop) =======================
void bbNoteSeen(const BbAdv& a, bool enc) {
  int j = 0; while (j < bbSeenN && memcmp(bbSeen[j].addr, a.addr, 6)) j++;
  if (j == bbSeenN) {
    if (bbSeenN < BB_SEEN) bbSeenN++;
    else { j = 0; for (int k = 1; k < BB_SEEN; k++) if (bbSeen[k].at < bbSeen[j].at) j = k; }
    memset(&bbSeen[j], 0, sizeof bbSeen[j]); memcpy(bbSeen[j].addr, a.addr, 6);
  }
  BbSeen& s = bbSeen[j];
  s.rssi = a.rssi; s.enc = enc; s.at = millis(); s.n++;
  if (a.model) s.model = a.model;
  if (a.name[0]) strlcpy(s.name, a.name, sizeof s.name);
}

void bbDropSeen(const uint8_t* a) {
  for (int j = 0; j < bbSeenN; j++) if (!memcmp(bbSeen[j].addr, a, 6)) { bbSeen[j] = bbSeen[--bbSeenN]; return; }
}

int bbAdd(const uint8_t* a) {
  int i = bbFind(a); if (i >= 0) return i;
  for (i = 0; i < BB_MAX; i++) if (!bbd[i].used) break;
  if (i == BB_MAX) return -1;
  bbd[i] = BbDev(); bbd[i].used = true; memcpy(bbd[i].addr, a, 6);
  for (int j = 0; j < bbSeenN; j++) if (!memcmp(bbSeen[j].addr, a, 6)) {   // was schon bekannt ist uebernehmen
    bbd[i].modelId = bbSeen[j].model;
    if (bbSeen[j].model && bbModelName(bbSeen[j].model)) bbd[i].model = bbModelName(bbSeen[j].model);
  }
  bbDropSeen(a);
  bbSaveDev(i); bbRev++;
  return i;
}

void bbModel(BbDev& d, int i, uint16_t id, const char* name) {
  String m = d.model; uint16_t mi = d.modelId;
  if (id) { d.modelId = id; if (bbModelName(id)) m = bbModelName(id); }
  if (name && name[0] == 'S' && name[1] == 'B' && strchr(name, '-')) {   // Shelly BLU nennt sich nach dem Modell
    m = name; int sp = m.indexOf(' '); if (sp > 0) m = m.substring(0, sp);
  }
  if (m != d.model || mi != d.modelId) { d.model = m; bbSaveDev(i); bbRev++; }
}

void bbBthome(const BbAdv& a) {
  if (a.len < 2) return;
  uint8_t info = a.d[0];
  if ((info >> 5) != 2) return;                   // nur BTHome v2
  bool enc = info & 1;
  int i = bbFind(a.addr);
  if (i < 0) {
    if (bbIgnored(a.addr)) return;
    bbNoteSeen(a, enc);
    if (!bbAuto || enc || a.rssi < bbMinRssi) return;
    i = bbAdd(a.addr);
    if (i < 0) return;
  }
  BbDev& d = bbd[i];
  d.rssi = a.rssi; d.enc = enc;
  if (a.model || a.name[0]) { bbModel(d, i, a.model, a.name); if (a.name[0]) d.adName = a.name; }   // auch bei Wiederholungen
  const uint8_t* p = a.d + 1; size_t n = a.len - 1;
  uint8_t pl[32];
  bool fresh = false;                              // neues Paket (Zaehler bzw. Paketnummer)
  if (enc) {
    if (!d.hasKey) { d.err = "verschlüsselt – Schlüssel fehlt"; d.at = millis(); return; }
    if (n < 9) { d.errs++; return; }
    size_t cl = n - 8;
    uint32_t ctr = p[cl] | p[cl + 1] << 8 | p[cl + 2] << 16 | (uint32_t)p[cl + 3] << 24;
    if (d.ctr && ctr == d.ctr) { d.at = millis(); return; }          // dieselbe Werbung noch einmal
    uint8_t nonce[13]; memcpy(nonce, a.addr, 6); nonce[6] = 0xD2; nonce[7] = 0xFC; nonce[8] = info; memcpy(nonce + 9, p + cl, 4);
    mbedtls_ccm_context c; mbedtls_ccm_init(&c);
    int r = mbedtls_ccm_setkey(&c, MBEDTLS_CIPHER_ID_AES, d.key, 128);
    if (!r) r = mbedtls_ccm_auth_decrypt(&c, cl, nonce, 13, nullptr, 0, p, pl, p + cl + 4, 4);
    mbedtls_ccm_free(&c);
    if (r) { d.errs++; d.err = "Schlüssel passt nicht"; d.at = millis(); return; }
    if (d.ctr && ctr < d.ctr && d.ctr - ctr < 1000) return;          // alter Zaehler: Wiederholung, verwerfen
    d.ctr = ctr; p = pl; n = cl; fresh = true;
  }
  // Objekte lesen
  struct Upd { uint8_t obj, idx; bool isBool; double v; } u[16]; int nu = 0;
  uint8_t btn[8]; int nb = 0; uint8_t dimEv = 0, dimSteps = 0;
  int pid = -1, bat = -1; uint16_t dtype = 0; String fw;
  uint8_t cnt[0x68] = {0};
  size_t pos = 0;
  while (pos < n) {
    uint8_t id = p[pos++];
    if (id == 0x53 || id == 0x54) { if (pos >= n) break; pos += 1 + p[pos]; continue; }   // Text/Rohdaten
    const BbObj* o = bbObj(id);
    if (!o || pos + o->len > n) break;            // unbekanntes Objekt: Rest nicht auswertbar (BTHome-Regel)
    uint32_t raw = 0;
    for (int k = 0; k < o->len; k++) raw |= (uint32_t)p[pos + k] << (8 * k);
    pos += o->len;
    int32_t sv = (int32_t)raw;
    if (o->sgn && o->len < 4 && (raw & (1UL << (o->len * 8 - 1)))) sv = (int32_t)(raw | (0xFFFFFFFFUL << (o->len * 8)));
    uint8_t idx = id < sizeof cnt ? cnt[id]++ : 0;
    switch (id) {
      case 0x00: pid = raw; break;
      case 0x01: bat = raw; break;
      case 0x3A: if (nb < 8) btn[nb++] = raw; break;
      case 0x3C: dimEv = raw & 0xFF; dimSteps = raw >> 8; break;
      case 0xF0: dtype = raw; break;
      case 0xF1: fw = String(raw >> 24) + "." + String((raw >> 16) & 0xFF) + "." + String((raw >> 8) & 0xFF); break;
      case 0xF2: fw = String(raw >> 16) + "." + String((raw >> 8) & 0xFF) + "." + String(raw & 0xFF); break;
      case 0x50: break;                            // Zeitstempel des Geraets
      default:
        if (nu < 16) u[nu++] = {id, idx, o->isBool, o->sgn ? sv * (double)o->f : raw * (double)o->f};
    }
  }
  if (!enc) {
    if (pid >= 0 && pid == d.pid) { d.at = millis(); return; }       // gleiches Paket mehrfach gesendet
    fresh = pid >= 0;
  }
  d.err = ""; d.pkts++; d.at = millis();
  d.ts = bbTimeOk() ? time(nullptr) : 0;
  if (pid >= 0) d.pid = pid;
  if (bat >= 0) d.bat = bat;
  if (fw.length()) d.fw = fw;
  if (dtype) bbModel(d, i, dtype, nullptr);
  // Werte uebernehmen
  bool changed = false, newObj = false;
  bool pubIdx[BB_VAL] = {false};
  for (int k = 0; k < nu; k++) {
    int j = 0; while (j < d.nv && !(d.val[j].obj == u[k].obj && d.val[j].idx == u[k].idx)) j++;
    if (j == d.nv) { if (d.nv >= BB_VAL) continue; d.nv++; d.val[j].obj = u[k].obj; d.val[j].idx = u[k].idx; d.val[j].at = 0; newObj = true; }
    BbVal& v = d.val[j];
    bool ch = !v.at || v.v != u[k].v;
    v.isBool = u[k].isBool; v.v = u[k].v; v.at = millis(); v.ts = d.ts;
    changed |= ch;
    pubIdx[j] = true;
  }
  if (newObj) bbNewObjects(i);
  bool events = nb > 0 || dimEv;
  bool beat = millis() - d.pubAt > BB_BEAT_MS;
  if (!mq.connected() || !(fresh || changed || events || beat)) return;
  d.pubAt = millis();
  bbPubDev(i);
  for (int j = 0; j < d.nv; j++) if (pubIdx[j]) bbPubVal(i, d.val[j]);
  String comp = "bthomedevice:" + String(bbDevId(i));
  for (int k = 0; k < nb; k++) {
    const char* ev = bbPress(btn[k]);
    if (!ev) continue;
    JsonDocument x; x["idx"] = k;
    bbPubEvent(comp, bbDevId(i), ev, x.as<JsonVariantConst>());
  }
  if (dimEv == 1 || dimEv == 2) {
    JsonDocument x; x["idx"] = 0; x["steps"] = dimSteps;
    bbPubEvent(comp, bbDevId(i), dimEv == 1 ? "rotate_left" : "rotate_right", x.as<JsonVariantConst>());
  }
}

void bbVictron(const BbAdv& a) {
  int j = 0; while (j < bbVicN && memcmp(bbVic[j].addr, a.addr, 6)) j++;
  if (j == bbVicN) {
    if (bbVicN < BB_VIC) bbVicN++;
    else { j = 0; for (int k = 1; k < BB_VIC; k++) if (bbVic[k].at < bbVic[j].at) j = k; }
    memset(&bbVic[j], 0, sizeof bbVic[j]); memcpy(bbVic[j].addr, a.addr, 6);
  }
  BbVic& v = bbVic[j];
  v.rssi = a.rssi; v.at = millis(); v.mid = a.d[2] | a.d[3] << 8; v.mode = a.d[4];
  if (!bbVicOn || !mq.connected()) return;
  if (v.sentAt && millis() - v.sentAt < BB_VIC_MS) return;
  v.sentAt = millis(); v.n++;
  char hex[sizeof a.d * 2 + 1];
  for (int k = 0; k < a.len; k++) sprintf(hex + k * 2, "%02x", a.d[k]);
  hex[a.len * 2] = 0;
  JsonDocument x;
  x["data"]["addr"] = bbAddrStr(a.addr); x["data"]["rssi"] = a.rssi; x["data"]["data"] = String(hex);
  bbPubEvent("script:1", 1, "victron", x.as<JsonVariantConst>());   // wie das Shelly-Script pagurus-victron
}

// ======================= Anwesenheit =======================
String bpHexStr(const uint8_t* d, int n) {
  String s; char b[3];
  for (int i = 0; i < n; i++) { snprintf(b, sizeof b, "%02x", d[i]); s += b; }
  return s;
}

// {addr:[…], uuid:[…], name:[…], min_ms} uebernehmen; leere Listen = aus
bool bpApply(JsonVariantConst p, String& e) {
  static uint8_t A[BP_ADDR][6], U[BP_UUID][16]; static char N[BP_NAME][30];
  int a = 0, u = 0, n = 0;
  if (p["addr"].size() > BP_ADDR || p["uuid"].size() > BP_UUID || p["name"].size() > BP_NAME) {
    e = "Liste zu lang (höchstens " + String(BP_ADDR) + " Adressen, " + String(BP_UUID) + " iBeacons, " + String(BP_NAME) + " Namen)";
    return false;
  }
  for (JsonVariantConst v : p["addr"].as<JsonArrayConst>()) if (!bbParseAddr(v | "", A[a++])) { e = "Adresse ungültig"; return false; }
  for (JsonVariantConst v : p["uuid"].as<JsonArrayConst>()) if (!bbHex(v | "", U[u++], 16)) { e = "UUID ungültig"; return false; }
  for (JsonVariantConst v : p["name"].as<JsonArrayConst>()) {
    const char* s = v | "";
    if (!*s || strlen(s) > 29) { e = "Name ungültig"; return false; }
    strlcpy(N[n++], s, 30);
  }
  xSemaphoreTake(bpMx, portMAX_DELAY);
  memcpy(bpAddr, A, sizeof A); memcpy(bpUuid, U, sizeof U); memcpy(bpName, N, sizeof N);
  bpAddrN = a; bpUuidN = u; bpNameN = n;
  for (auto& k : bpKnown) k.used = false;
  for (auto& t : bpNameAt) t = 0;
  bpMinMs = constrain((int)(p["min_ms"] | 10000), 1000, 600000);
  xSemaphoreGive(bpMx);
  return true;
}

void bpLoad() {
  Preferences p; p.begin("blebr", true); String s = p.getString("pres", ""); p.end();
  JsonDocument d; String e;
  if (s.length() && !deserializeJson(d, s)) bpApply(d.as<JsonVariantConst>(), e);
}

bool bpNameMissing() {                               // gesuchter Name laenger nicht gehoert
  for (int i = 0; i < bpNameN; i++) if (!bpNameAt[i] || millis() - bpNameAt[i] > BP_NAME_MS) return true;
  return false;
}

bool bpDue(const BpHit& h) {                         // je Geraet hoechstens alle bpMinMs
  uint32_t k = 2166136261u;
  auto add = [&](const void* d, size_t n) { for (size_t i = 0; i < n; i++) k = (k ^ ((const uint8_t*)d)[i]) * 16777619u; };
  add(&h.kind, 1);
  if (h.kind == BP_K_UUID) { add(h.uuid, 16); add(&h.major, 2); add(&h.minor, 2); }
  else if (h.kind == BP_K_NAME) add(h.name, strlen(h.name));
  else add(h.addr, 6);
  int j = 0; uint32_t now = millis();
  for (int i = 0; i < BP_LAST; i++) {
    if (bpLast[i].key == k) { if (now - bpLast[i].at < bpMinMs) return false; bpLast[i].at = now; return true; }
    if (!bpLast[i].key) { if (bpLast[j].key) j = i; }
    else if (bpLast[j].key && now - bpLast[i].at > now - bpLast[j].at) j = i;
  }
  bpLast[j].key = k; bpLast[j].at = now;
  return true;
}

void bpLoop() {
  if (bpScanOn && millis() - bpScanAt > bpScanMs) bpScanOn = false;
  BpHit h;
  for (int k = 0; k < 16 && xQueueReceive(bpQ, &h, 0) == pdTRUE; k++) {
    if (!mq.connected() || !bpDue(h)) continue;
    JsonDocument x; JsonObject d = x["data"].to<JsonObject>();
    d["r"] = h.rssi;
    if (h.kind == BP_K_ADDR) d["a"] = bbAddrStr(h.addr);
    else if (h.kind == BP_K_UUID) { d["b"] = bpHexStr(h.uuid, 16); d["M"] = h.major; d["m"] = h.minor; }
    else if (h.kind == BP_K_NAME) d["n"] = h.name;
    else {
      d["s"] = 1; d["a"] = bbAddrStr(h.addr);
      bool ok = true; for (const char* c = h.name; *c; c++) if (*c < 32 || *c > 126) ok = false;   // kein ungueltiges UTF-8
      d["n"] = ok ? (const char*)h.name : "";
      if (h.beacon) { d["b"] = bpHexStr(h.uuid, 16); d["M"] = h.major; d["m"] = h.minor; }
    }
    if (h.kind != BP_K_SCAN) bpHits++;
    bbPubEvent("script:1", 1, "anwesenheit", x.as<JsonVariantConst>());   // wie das Shelly-Script
  }
}

// ======================= Schnittstelle zum Kern =======================
void bbFullStatus(JsonObject o) {
  JsonObject b = o["blebridge"].to<JsonObject>();
  int n = 0; for (auto& d : bbd) if (d.used) n++;
  b["devices"] = n; b["seen"] = bbSeenN; b["victron"] = bbVicN;
  b["adv"] = bbAdvN; b["bthome_rx"] = bbBtN; b["victron_rx"] = bbVicRx; b["drops"] = bbDrops;
  b["sent"] = bbSent; b["events"] = bbEvents; b["active_scans"] = bbActiveN; b["scan"] = bbActive ? "aktiv" : "passiv";
  b["scan_restarts"] = bbScanRestarts; b["scan_fails"] = bbScanFails;
  b["presence"] = bpAddrN + bpUuidN + bpNameN; b["presence_hits"] = bpHits;
}

void bbMqStatus() {
  JsonDocument a; bbFullStatus(a.to<JsonObject>());
  JsonDocument b; b.set(a["blebridge"]);
  mqPub(mqPre() + "/status/blebridge", b, true);
}

void bbConfig(JsonObject o) {
  o["auto_add"] = bbAuto; o["min_rssi"] = bbMinRssi; o["victron"] = bbVicOn;
  JsonArray a = o["ignored"].to<JsonArray>();
  for (int i = 0; i < bbIgnN; i++) a.add(bbAddrStr(bbIgn[i]));
}

// Serielle Konsole: eine Zeile JSON-RPC {"method":…,"params":…} -> Antwort als eine Zeile (Einrichten per USB)
String bbLine;
int rpcCall(const String& method, JsonVariantConst p, JsonDocument& out, String& err);
void bbSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') { if (bbLine.length() < 1024) bbLine += c; continue; }
    String l = bbLine; bbLine = ""; l.trim();
    if (!l.startsWith("{")) continue;
    JsonDocument req, out, res; String err;
    if (deserializeJson(req, l)) { Serial.println("{\"error\":\"JSON ungültig\"}"); continue; }
    int code = rpcCall(jstr(req["method"], ""), req["params"], out, err);
    res["id"] = req["id"];
    if (code == 0) res["result"] = out; else { res["error"]["code"] = code; res["error"]["message"] = err; }
    serializeJson(res, Serial); Serial.println();
  }
}

void bbBegin() {
  bbQ = xQueueCreate(32, sizeof(BbAdv));
  bpMx = xSemaphoreCreateMutex(); bpQ = xQueueCreate(24, sizeof(BpHit));
  bbLoadCfg(); bpLoad();
  NimBLEDevice::init("");
  bbStartScan();
}

void bbLoop() {
  bbSerial();
  BbAdv a;
  for (int k = 0; k < 16 && xQueueReceive(bbQ, &a, 0) == pdTRUE; k++) {
    if (a.kind == 1) bbBthome(a); else if (a.kind == 2) bbVictron(a);
  }
  bpLoop();
  if (bbActive && millis() - bbActiveAt > bbActiveMs) {                          // aktive Runde vorbei: wieder passiv
    if (bbStopScan()) { bbActive = false; bbStartScan(); } else bbActiveMs += 1000;   // sonst gleich noch einmal
  }
  if (!bbActive && millis() > 20000 && (!bbActiveN || millis() - bbActiveAt > 600000UL)) {
    bool need = false;
    for (auto& d : bbd) if (d.used && !d.model.length()) need = true;
    for (int j = 0; j < bbSeenN; j++) if (!bbSeen[j].model && !bbSeen[j].name[0]) need = true;
    if (need || !bbActiveN) bbActiveScan(8); else bbActiveAt = millis();
  }
  // Suche der Cloud: aktiv in Runden. Gesuchter Name fehlt: jede Minute 4 s aktiv (kurz, damit Taster nicht warten)
  if (!bbActive && bpScanOn) bbActiveScan(5);
  else if (!bbActive && bpNameN && millis() - bbActiveAt > 60000 && bpNameMissing()) bbActiveScan(4);
  static uint32_t chk = 0;                          // Scan laeuft noch? (NimBLE kann ihn nach einem Fehler beenden)
  if (millis() - chk > 10000) {
    chk = millis();
    static uint32_t advN = 0, advAt = 0;            // Suche laeuft angeblich, aber 60 s keine Werbung: neu aufsetzen
    if (bbAdvN != advN) { advN = bbAdvN; advAt = millis(); }
    if (!NimBLEDevice::getScan()->isScanning()) { bbActive = false; bbStartScan(); }
    else if (millis() - advAt > 60000) {
      advAt = millis(); bbScanRestarts++; bbActive = false;
      if (bbStopScan()) bbStartScan();
      else {                                        // Funkteil lehnt ab (sucht gar nicht mehr): Bluetooth-Host zuruecksetzen,
        NimBLEDevice::getScan()->setActiveScan(false);   // NimBLE startet die unbefristete Suche danach selbst wieder
        ble_hs_sched_reset(BLE_HS_ETIMEOUT_HCI);
      }
    }
  }
  if (!mq.connected()) { bbAllSent = false; return; }
  if (!bbAllSent) {                                 // nach dem Verbinden alle Komponenten melden (wie ein Shelly)
    bbAllSent = true;
    for (int i = 0; i < BB_MAX; i++) {
      if (!bbd[i].used || !bbd[i].at) continue;
      bbPubDev(i);
      for (int j = 0; j < bbd[i].nv; j++) bbPubVal(i, bbd[i].val[j]);
    }
  }
}

// Komponente als Shelly.GetComponents-Eintrag
void bbCompDev(int i, JsonObject c) {
  const BbDev& d = bbd[i];
  c["key"] = "bthomedevice:" + String(bbDevId(i));
  bbDevStatus(i, c["status"].to<JsonObject>());
  JsonObject g = c["config"].to<JsonObject>();
  g["id"] = bbDevId(i); g["addr"] = bbAddrStr(d.addr);
  g["name"] = d.name.length() ? d.name.c_str() : (const char*)nullptr;
  g["key"] = (const char*)nullptr;
  JsonObject at = c["attrs"].to<JsonObject>();
  at["flags"] = 0; at["model_id"] = d.modelId;
  at["model_idname"] = d.model.length() ? d.model.c_str() : (const char*)nullptr;
}
void bbCompVal(int i, const BbVal& v, JsonObject c) {
  c["key"] = "bthomesensor:" + String(bbSensId(i, v));
  bbSensStatus(i, v, c["status"].to<JsonObject>());
  JsonObject g = c["config"].to<JsonObject>();
  g["id"] = bbSensId(i, v); g["addr"] = bbAddrStr(bbd[i].addr); g["name"] = (const char*)nullptr;
  g["obj_id"] = v.obj; g["idx"] = v.idx;
}

void bbGetComponents(JsonVariantConst p, JsonObject o) {
  int off = p["offset"] | 0; if (off < 0) off = 0;
  JsonArray a = o["components"].to<JsonArray>();
  int k = 0;
  for (int i = 0; i < BB_MAX; i++) {
    if (!bbd[i].used) continue;
    if (k++ >= off && a.size() < BB_PAGE) bbCompDev(i, a.add<JsonObject>());
    for (int j = 0; j < bbd[i].nv; j++) if (k++ >= off && a.size() < BB_PAGE) bbCompVal(i, bbd[i].val[j], a.add<JsonObject>());
  }
  o["cfg_rev"] = bbRev; o["offset"] = off; o["total"] = k;
}

void bbStatusJson(JsonObject o) {
  bbFullStatus(o);
  uint32_t now = millis();
  JsonArray D = o["devices"].to<JsonArray>();
  for (int i = 0; i < BB_MAX; i++) {
    const BbDev& d = bbd[i]; if (!d.used) continue;
    JsonObject x = D.add<JsonObject>();
    x["id"] = bbDevId(i); x["slot"] = i; x["addr"] = bbAddrStr(d.addr);
    if (d.name.length()) x["name"] = d.name;
    if (d.model.length()) x["model"] = d.model;
    if (d.modelId) x["model_id"] = d.modelId;
    if (d.fw.length()) x["fw"] = d.fw;
    if (d.adName.length()) x["ad_name"] = d.adName;
    if (d.at) { x["rssi"] = d.rssi; x["age_s"] = (now - d.at) / 1000; }
    if (d.bat >= 0) x["battery"] = d.bat;
    if (d.pid >= 0) x["packet_id"] = d.pid;
    x["encrypted"] = d.enc; x["key_set"] = d.hasKey; x["packets"] = d.pkts; x["errors"] = d.errs;
    if (d.err.length()) x["error"] = d.err;
    JsonArray V = x["values"].to<JsonArray>();
    for (int j = 0; j < d.nv; j++) {
      JsonObject y = V.add<JsonObject>();
      y["obj"] = d.val[j].obj; y["idx"] = d.val[j].idx; bbValJson(y["v"].to<JsonVariant>(), d.val[j]);
      y["age_s"] = (now - d.val[j].at) / 1000;
    }
  }
  JsonArray S = o["seen_list"].to<JsonArray>();
  for (int j = 0; j < bbSeenN; j++) {
    JsonObject x = S.add<JsonObject>();
    x["addr"] = bbAddrStr(bbSeen[j].addr); x["rssi"] = bbSeen[j].rssi; x["encrypted"] = bbSeen[j].enc;
    x["packets"] = bbSeen[j].n; x["age_s"] = (now - bbSeen[j].at) / 1000;
    if (bbSeen[j].name[0]) x["name"] = bbSeen[j].name;
    const char* m = bbModelName(bbSeen[j].model);
    if (m) x["model"] = m;
  }
  JsonArray Vc = o["victron_list"].to<JsonArray>();
  for (int j = 0; j < bbVicN; j++) {
    JsonObject x = Vc.add<JsonObject>();
    char mid[8]; snprintf(mid, sizeof mid, "0x%04X", bbVic[j].mid);
    x["addr"] = bbAddrStr(bbVic[j].addr); x["rssi"] = bbVic[j].rssi; x["model_id"] = mid; x["mode"] = bbVic[j].mode;
    x["age_s"] = (now - bbVic[j].at) / 1000; x["sent"] = bbVic[j].n;
  }
  bbConfig(o["config"].to<JsonObject>());
}

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "shelly.getcomponents") { bbGetComponents(p, o); return true; }
  if (m == "blebridge.getstatus") { bbStatusJson(o); return true; }
  if (m == "blebridge.getconfig") { bbConfig(o); return true; }
  if (m == "blebridge.scan") { bbActiveScan(constrain((int)(p["duration"] | 8), 2, 30)); return true; }   // Namen holen
  if (m == "blebridge.setpresence") {
    if (!bpApply(p, e)) return true;
    JsonDocument d;
    for (const char* k : {"addr", "uuid", "name", "min_ms"}) if (!p[k].isNull()) d[k] = p[k];
    String s; serializeJson(d, s);
    Preferences pr; pr.begin("blebr", false); bool ok = pr.putString("pres", s) == s.length(); pr.end();
    if (!ok) { e = "Speichern fehlgeschlagen"; return true; }
    o["presence"] = bpAddrN + bpUuidN + bpNameN;
    return true;
  }
  if (m == "blebridge.presencescan") {
    bpScanAt = millis(); bpScanMs = constrain((int)(p["duration"] | 60), 5, 300) * 1000UL; bpScanOn = true;
    return true;
  }
  if (m == "blebridge.setconfig") {
    JsonVariantConst c = p["config"];
    if (c["auto_add"].is<bool>()) bbAuto = c["auto_add"];
    if (c["min_rssi"].is<int>()) bbMinRssi = constrain(c["min_rssi"].as<int>(), -110, -30);
    if (c["victron"].is<bool>()) bbVicOn = c["victron"];
    bbSaveGlobal();
    o["restart_required"] = false;
    return true;
  }
  if (m == "blebridge.setdevice") {
    // {addr, add?, name?, key? ("" loescht), delete? (entfernen + ignorieren), unignore?}
    uint8_t a[6];
    if (!p["addr"].is<const char*>() || !bbParseAddr(p["addr"].as<const char*>(), a)) { e = "addr fehlt oder ungültig"; return true; }
    if (p["unignore"] == true) {
      for (int k = 0; k < bbIgnN; k++) if (!memcmp(bbIgn[k], a, 6)) { memmove(bbIgn[k], bbIgn[k + 1], (bbIgnN - k - 1) * 6); bbIgnN--; break; }
      bbSaveGlobal(); return true;
    }
    int i = bbFind(a);
    if (p["delete"] == true) {
      if (i >= 0) {
        if (mq.connected()) {                         // gespeicherte Meldungen am Broker loeschen
          mq.publish((mqPre() + "/status/bthomedevice:" + String(bbDevId(i))).c_str(), "", true);
          for (int j = 0; j < bbd[i].nv; j++)
            mq.publish((mqPre() + "/status/bthomesensor:" + String(bbSensId(i, bbd[i].val[j]))).c_str(), "", true);
        }
        bbd[i] = BbDev(); bbSaveDev(i); bbRev++;
      }
      if (p["ignore"] == true && !bbIgnored(a) && bbIgnN < BB_IGN) { memcpy(bbIgn[bbIgnN++], a, 6); bbSaveGlobal(); }
      bbDropSeen(a);
      if (i >= 0 && mq.connected()) {               // Cloud liest die Liste neu (Platz ist jetzt leer)
        JsonDocument x; bbPubEvent("bthomedevice:" + String(bbDevId(i)), bbDevId(i), "new_objects", x.as<JsonVariantConst>());
      }
      return true;
    }
    if (i < 0) {
      if (p["add"] != true) { e = "Gerät nicht in der Liste (add: true zum Übernehmen)"; return true; }
      for (int k = 0; k < bbIgnN; k++) if (!memcmp(bbIgn[k], a, 6)) { memmove(bbIgn[k], bbIgn[k + 1], (bbIgnN - k - 1) * 6); bbIgnN--; bbSaveGlobal(); break; }
      i = bbAdd(a);
      if (i < 0) { e = "Alle " + String(BB_MAX) + " Plätze belegt"; return true; }
    }
    BbDev& d = bbd[i];
    if (p["name"].is<const char*>()) d.name = String(p["name"].as<const char*>()).substring(0, 40);
    if (p["key"].is<const char*>()) {
      String k = p["key"].as<const char*>(); k.trim();
      if (!k.length()) d.hasKey = false;
      else if (!bbHex(k.c_str(), d.key, 16)) { e = "Schlüssel muss 32 Hex-Zeichen haben"; return true; }
      else { d.hasKey = true; d.ctr = 0; d.err = ""; }
    }
    bbSaveDev(i); bbRev++;
    o["id"] = bbDevId(i);
    return true;
  }
  return false;
}
