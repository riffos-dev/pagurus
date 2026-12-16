// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Variante DEV_TUYA: Tuya-BLE-Gateway (ESP32). Liest Tuya-Bluetooth-Fuehler (z. B. TH05/TH5 Temperatur/Feuchte)
// mit Original-Firmware aus: Verbindung aufbauen, mit dem Local Key aus der Tuya-Cloud anmelden, Datenpunkte
// abfragen, trennen – alle interval_s Sekunden. Werte gehen als tuyable:<id> per MQTT an die Pagurus Cloud.
//
// Protokoll nach der Beschreibung in PlusPlus-ua/ha_tuya_ble (Home-Assistant-Integration, MIT):
//   Werbung: Hersteller 0x07D0 (Flags, Protokollversion, verschluesselte UUID), Service-Daten 0xA201 (Produkt-ID)
//   GATT: Notify 0x2B10, Write 0x2B11, Pakete zu 20 Byte (Nummer, beim ersten Laenge + Version)
//   Rahmen: Flag (4 = Login-Schluessel, 5 = Sitzungsschluessel) + IV + AES-128-CBC(seq, antwort_auf, code, len,
//           daten, CRC16-Modbus), Login-Schluessel = MD5(Local Key[0..5]), Sitzung = MD5(Local Key[0..5] + srand)
#pragma once
#include <NimBLEDevice.h>
#include <MD5Builder.h>
#include <mbedtls/aes.h>
#include <esp_random.h>

#define AC_METHODS "TuyaBle.GetStatus", "TuyaBle.GetConfig", "TuyaBle.SetConfig", "TuyaBle.Scan", "TuyaBle.Poll",
#define TB_MAX 4
#define TB_SEEN_MAX 12

enum : uint16_t {
  TB_DEVICE_INFO = 0x0000, TB_PAIR = 0x0001, TB_DEVICE_STATUS = 0x0003,
  TB_RX_DP = 0x8001, TB_RX_TIME_DP = 0x8003, TB_RX_SIGN_DP = 0x8004, TB_RX_SIGN_TIME_DP = 0x8005,
  TB_RX_DP_V4 = 0x8006, TB_RX_TIME_DP_V4 = 0x8007, TB_RX_TIME1 = 0x8011, TB_RX_TIME2 = 0x8012,
};

struct TbCfg {
  String name, mac, devId, key, uuid, sec;   // sec: SecKey (neuere Tuya-BLE-Firmware, nur ueber den App-Login erhaeltlich)
  uint8_t tDp = 1, hDp = 2, bDp = 4;     // Tuya-Standard Kategorie wsdcg: 1 Temperatur, 2 Feuchte, 4 Batterie %
  float tDiv = 10, hDiv = 1;
  bool used() const { return devId.length() && key.length() >= 6; }
};
struct TbState {
  float t = NAN, h = NAN; int bat = -1, rssi = 0;
  uint32_t at = 0, ok = 0, fail = 0;      // at: millis() der letzten erfolgreichen Abfrage
  String err, dps, addr, fw, gatt, diag;
};
struct TbSeen { String addr, uuid, raw; uint8_t type = 0, proto = 0; int rssi = 0; bool bound = false; uint32_t at = 0; };

TbCfg tbc[TB_MAX];
TbState tbs[TB_MAX];
TbSeen tbSeen[TB_SEEN_MAX];
int tbSeenN = 0;
String tbNear;                          // Diagnose: alle Bluetooth-Geraete des letzten Suchlaufs (staerkste zuerst)
uint16_t tbNearN = 0;
int tbMode = -1;                        // Anmelde-Variante (Bitmaske), -1 = alle durchprobieren
volatile uint16_t tbRxN = 0;            // Diagnose: empfangene Meldungen der letzten Abfrage
char tbRxHex[160];
uint16_t tbInterval = 300;
String tbPhase = "start";
uint32_t tbLastRun = 0;
volatile bool tbPollReq = false, tbScanReq = false, tbChanged = false;
SemaphoreHandle_t tbMux;
QueueHandle_t tbQ;
#define TB_LOCK() xSemaphoreTake(tbMux, portMAX_DELAY)
#define TB_UNLOCK() xSemaphoreGive(tbMux)

// ======================= Einstellungen =======================
void tbLoadCfg() {
  Preferences p; p.begin("tuyable", true);
  tbInterval = p.getUShort("iv", 300);
  for (int i = 0; i < TB_MAX; i++) {
    String s(i); TbCfg& c = tbc[i];
    c.name = p.getString(("n" + s).c_str(), ""); c.mac = p.getString(("m" + s).c_str(), "");
    c.devId = p.getString(("d" + s).c_str(), ""); c.key = p.getString(("k" + s).c_str(), "");
    c.uuid = p.getString(("u" + s).c_str(), ""); c.sec = p.getString(("s" + s).c_str(), "");
    c.tDp = p.getUChar(("tp" + s).c_str(), 1); c.hDp = p.getUChar(("hp" + s).c_str(), 2); c.bDp = p.getUChar(("bp" + s).c_str(), 4);
    c.tDiv = p.getFloat(("tv" + s).c_str(), 10); c.hDiv = p.getFloat(("hv" + s).c_str(), 1);
  }
  p.end();
}

void tbSaveCfg() {
  Preferences p; p.begin("tuyable", false);
  p.putUShort("iv", tbInterval);
  for (int i = 0; i < TB_MAX; i++) {
    String s(i); TbCfg& c = tbc[i];
    p.putString(("n" + s).c_str(), c.name); p.putString(("m" + s).c_str(), c.mac);
    p.putString(("d" + s).c_str(), c.devId); p.putString(("k" + s).c_str(), c.key);
    p.putString(("u" + s).c_str(), c.uuid); p.putString(("s" + s).c_str(), c.sec);
    p.putUChar(("tp" + s).c_str(), c.tDp); p.putUChar(("hp" + s).c_str(), c.hDp); p.putUChar(("bp" + s).c_str(), c.bDp);
    p.putFloat(("tv" + s).c_str(), c.tDiv); p.putFloat(("hv" + s).c_str(), c.hDiv);
  }
  p.end();
}

// ======================= Krypto =======================
void tbMd5(const uint8_t* d, size_t n, uint8_t out[16]) {
  MD5Builder m; m.begin(); m.add((uint8_t*)d, n); m.calculate(); m.getBytes(out);
}

bool tbAes(bool enc, const uint8_t key[16], const uint8_t iv0[16], const uint8_t* in, uint8_t* out, size_t n) {
  if (n % 16) return false;
  uint8_t iv[16]; memcpy(iv, iv0, 16);
  mbedtls_aes_context c; mbedtls_aes_init(&c);
  if (enc) mbedtls_aes_setkey_enc(&c, key, 128); else mbedtls_aes_setkey_dec(&c, key, 128);
  int r = mbedtls_aes_crypt_cbc(&c, enc ? MBEDTLS_AES_ENCRYPT : MBEDTLS_AES_DECRYPT, n, iv, in, out);
  mbedtls_aes_free(&c);
  return r == 0;
}

uint16_t tbCrc(const uint8_t* d, size_t n) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < n; i++) { crc ^= d[i]; for (int b = 0; b < 8; b++) crc = (crc & 1) ? (crc >> 1) ^ 0xA001 : crc >> 1; }
  return crc;
}

String tbAddrNorm(String a) { a.trim(); a.toLowerCase(); a.replace("-", ":"); return a; }

// ======================= Werbung (Scan) =======================
void tbScan(uint32_t sec) {
  TB_LOCK(); tbPhase = "scan"; TB_UNLOCK();
  NimBLEScan* sc = NimBLEDevice::getScan();
  sc->setActiveScan(true); sc->setInterval(100); sc->setWindow(90); sc->setDuplicateFilter(true);
  NimBLEScanResults r = sc->start(sec, false);
  {                                                     // Diagnose-Liste: die 15 staerksten Geraete
    String near; int n = r.getCount(); bool used[64] = {false};
    for (int k = 0; k < 15 && k < n && k < 64; k++) {
      int b = -1; for (int i = 0; i < n && i < 64; i++) if (!used[i] && (b < 0 || r.getDevice(i).getRSSI() > r.getDevice(b).getRSSI())) b = i;
      if (b < 0) break; used[b] = true;
      NimBLEAdvertisedDevice d = r.getDevice(b);
      near += String(d.getAddress().toString().c_str()) + " " + String(d.getRSSI());
      if (d.haveName()) { String nm = d.getName().c_str(); for (auto& ch : nm) if (ch < 32 || ch > 126) ch = '?'; near += " '" + nm + "'"; }
      std::string md = d.getManufacturerData();
      if (md.size()) { near += " m:"; for (size_t j = 0; j < md.size() && j < 10; j++) { char h[3]; sprintf(h, "%02x", (uint8_t)md[j]); near += h; } }
      for (int j = 0; j < d.getServiceDataCount(); j++) near += " sd:" + String(d.getServiceDataUUID(j).toString().c_str());
      for (int j = 0; j < d.getServiceUUIDCount(); j++) near += " su:" + String(d.getServiceUUID(j).toString().c_str());
      near += "\n";
    }
    TB_LOCK(); tbNear = near; tbNearN = n; TB_UNLOCK();
  }
  for (int i = 0; i < r.getCount(); i++) {
    NimBLEAdvertisedDevice d = r.getDevice(i);
    std::string md = d.getManufacturerData();
    std::string fd = d.getServiceData(NimBLEUUID((uint16_t)0xFD50));   // neuere Tuya-Geraete (z. B. TH05Y): Service 0xFD50
    bool v1 = md.size() >= 2 + 6 + 16 && (uint8_t)md[0] == 0xD0 && (uint8_t)md[1] == 0x07;
    if (!v1 && fd.empty()) continue;
    const uint8_t* p = v1 ? (const uint8_t*)md.data() + 2 : nullptr;
    TbSeen s;
    s.addr = String(d.getAddress().toString().c_str()); s.addr.toLowerCase();
    s.type = d.getAddress().getType(); s.rssi = d.getRSSI(); s.at = millis();
    if (v1) { s.bound = p[0] & 0x80; s.proto = p[1]; }
    else { s.proto = fd.size() ? (uint8_t)fd[0] >> 4 : 0; for (size_t j = 0; j < fd.size() && j < 24; j++) { char h[3]; sprintf(h, "%02x", (uint8_t)fd[j]); s.raw += h; } }
    std::string sd = d.getServiceData(NimBLEUUID((uint16_t)0xA201));
    if (v1 && sd.size() > 1 && sd[0] == 0) {                  // Produkt-ID -> UUID entschluesseln
      uint8_t k[16], out[16]; tbMd5((const uint8_t*)sd.data() + 1, sd.size() - 1, k);
      if (tbAes(false, k, k, p + 6, out, 16)) {
        bool txt = true; for (int j = 0; j < 16; j++) if (out[j] < 0x20 || out[j] > 0x7E) txt = false;
        if (txt) s.uuid = String((const char*)out).substring(0, 16);
      }
    }
    TB_LOCK();
    int j = 0; while (j < tbSeenN && tbSeen[j].addr != s.addr) j++;
    if (j == tbSeenN) {
      if (tbSeenN < TB_SEEN_MAX) tbSeenN++;
      else { j = 0; for (int k = 1; k < TB_SEEN_MAX; k++) if (tbSeen[k].at < tbSeen[j].at) j = k; }
    }
    if (!s.uuid.length() && tbSeen[j].addr == s.addr) s.uuid = tbSeen[j].uuid;
    tbSeen[j] = s;
    TB_UNLOCK();
  }
  sc->clearResults();
}

// ======================= Verbindung =======================
struct TbPkt { uint8_t len; uint8_t d[64]; };

void tbNotify(NimBLERemoteCharacteristic*, uint8_t* data, size_t len, bool) {
  TbPkt p; p.len = min(len, sizeof p.d); memcpy(p.d, data, p.len);
  if (tbRxN < 3) { size_t o = strlen(tbRxHex); for (size_t j = 0; j < len && j < 24 && o + 3 < sizeof tbRxHex; j++, o += 2) sprintf(tbRxHex + o, "%02x", data[j]); if (o + 2 < sizeof tbRxHex) { tbRxHex[o++] = ' '; tbRxHex[o] = 0; } }
  tbRxN++;
  xQueueSend(tbQ, &p, 0);
}

struct TbSession {
  NimBLERemoteCharacteristic* wr = nullptr;
  uint8_t loginKey[16], sessKey[16], key6[6];
  String kmat;                          // Schluesselmaterial: key6 (alt) oder LocalKey+SecKey (v2)
  bool v2 = false;
  bool haveSess = false;
  uint8_t proto = 3;
  bool fd50 = false;                    // neueres Format (Dienst 0xFD50): ganzer Rahmen in einem Schreibvorgang
  size_t chunk = 20;                    // Nutzdaten je Schreibvorgang (ATT-MTU - 3)
  uint8_t mode = 0;                     // 1: 20-Byte-Pakete, 2: Kopf aus Werbung statt 0x20, 4: Geraeteinfo ohne 00 f3, 8: Schreiben mit Antwort, 16: ohne SecKey
  uint32_t seq = 1;
  // Empfang
  uint8_t buf[512]; size_t got = 0, want = 0; uint32_t nextPkt = 0;
  // Ergebnis
  float t = NAN, h = NAN; int bat = -1; String dps; bool anyDp = false;
  int idx = 0;
};

static size_t tbPutVar(uint8_t* o, uint32_t v) {
  size_t n = 0;
  do { uint8_t b = v & 0x7F; v >>= 7; if (v) b |= 0x80; o[n++] = b; } while (v);
  return n;
}
static uint32_t tbGetVar(const uint8_t* d, size_t len, size_t& pos) {
  uint32_t v = 0; int sh = 0;
  while (pos < len) { uint8_t b = d[pos++]; v |= (uint32_t)(b & 0x7F) << sh; sh += 7; if (!(b & 0x80) || sh > 28) break; }
  return v;
}

bool tbSend(TbSession& s, uint16_t code, const uint8_t* data, size_t n, uint32_t respTo = 0, uint32_t* seqOut = nullptr) {
  uint8_t raw[160]; size_t r = 0;
  if (n > sizeof raw - 32) return false;
  uint32_t seq = s.seq++;
  raw[r++] = seq >> 24; raw[r++] = seq >> 16; raw[r++] = seq >> 8; raw[r++] = seq;
  raw[r++] = respTo >> 24; raw[r++] = respTo >> 16; raw[r++] = respTo >> 8; raw[r++] = respTo;
  raw[r++] = code >> 8; raw[r++] = code; raw[r++] = n >> 8; raw[r++] = n;
  memcpy(raw + r, data, n); r += n;
  uint16_t c = tbCrc(raw, r); raw[r++] = c >> 8; raw[r++] = c;
  while (r % 16) raw[r++] = 0;
  bool login = code == TB_DEVICE_INFO;
  uint8_t enc[1 + 16 + sizeof raw]; size_t e = 0;
  enc[e++] = (login ? 4 : 5) + (s.v2 ? 10 : 0);
  for (int i = 0; i < 16; i += 4) { uint32_t x = esp_random(); memcpy(enc + 1 + i, &x, 4); }
  if (!tbAes(true, login ? s.loginKey : s.sessKey, enc + 1, raw, enc + 17, r)) return false;
  e = 17 + r;
  // in GATT-Pakete zu 20 Byte zerlegen
  size_t pos = 0; uint32_t num = 0;
  while (pos < e) {
    uint8_t pk[260]; size_t k = tbPutVar(pk, num);
    if (num == 0) { k += tbPutVar(pk + k, e); pk[k++] = s.fd50 && !(s.mode & 2) ? 0x20 : s.proto << 4; }
    size_t part = min(e - pos, min(s.chunk, sizeof pk) - k);
    memcpy(pk + k, enc + pos, part); k += part; pos += part; num++;
    if (!s.wr->writeValue(pk, k, (s.mode & 8) || !s.wr->canWriteNoResponse())) return false;
    delay(20);
  }
  if (seqOut) *seqOut = seq;
  return true;
}

// Rahmen auswerten. Liefert true, wenn es die gesuchte Antwort war (out_* gefuellt).
void tbHandleFrame(TbSession& s, uint32_t seq, uint32_t respTo, uint16_t code, const uint8_t* d, size_t n);

bool tbDecode(TbSession& s, uint32_t& seq, uint32_t& respTo, uint16_t& code, uint8_t* data, size_t& n) {
  if (s.got < 17 + 16) return false;
  uint8_t flag = s.buf[0];
  const uint8_t* key = flag == 4 || flag == 14 ? s.loginKey : (flag == 5 || flag == 15) && s.haveSess ? s.sessKey : nullptr;
  if (!key) return false;
  size_t el = s.got - 17; el -= el % 16;
  uint8_t raw[512];
  if (!tbAes(false, key, s.buf + 1, s.buf + 17, raw, el)) return false;
  seq = (uint32_t)raw[0] << 24 | raw[1] << 16 | raw[2] << 8 | raw[3];
  respTo = (uint32_t)raw[4] << 24 | raw[5] << 16 | raw[6] << 8 | raw[7];
  code = raw[8] << 8 | raw[9];
  size_t len = raw[10] << 8 | raw[11];
  if (12 + len > el) return false;
  if (12 + len + 2 <= el) {
    uint16_t c = raw[12 + len] << 8 | raw[13 + len];
    if (c != tbCrc(raw, 12 + len)) return false;
  }
  memcpy(data, raw + 12, len); n = len;
  return true;
}

// Wartet bis zu ms auf die Antwort auf waitSeq (0 = nur Meldungen verarbeiten). Ergebnis in data/n.
bool tbWait(TbSession& s, uint32_t waitSeq, uint32_t ms, uint8_t* data = nullptr, size_t* n = nullptr) {
  uint32_t t0 = millis();
  TbPkt p;
  while (millis() - t0 < ms) {
    if (xQueueReceive(tbQ, &p, pdMS_TO_TICKS(50)) != pdTRUE) continue;
    size_t pos = 0;
    uint32_t num = tbGetVar(p.d, p.len, pos);
    if (num == 0) { s.got = 0; s.want = tbGetVar(p.d, p.len, pos); pos++; s.nextPkt = 0; }
    if (num != s.nextPkt) { s.got = 0; s.want = 0; s.nextPkt = 0; continue; }
    s.nextPkt++;
    size_t part = p.len > pos ? p.len - pos : 0;
    if (s.got + part > sizeof s.buf) { s.got = 0; s.want = 0; s.nextPkt = 0; continue; }
    memcpy(s.buf + s.got, p.d + pos, part); s.got += part;
    if (s.got < s.want) continue;
    uint8_t fd[256]; size_t fn = 0; uint32_t seq, respTo; uint16_t code;
    bool ok = s.got == s.want && tbDecode(s, seq, respTo, code, fd, fn) && fn <= sizeof fd;
    s.got = 0; s.want = 0; s.nextPkt = 0;
    if (!ok) continue;
    if (waitSeq && respTo == waitSeq) {
      if (data && n) { memcpy(data, fd, fn); *n = fn; }
      return true;
    }
    tbHandleFrame(s, seq, respTo, code, fd, fn);
  }
  return false;
}

int16_t tbTzHundredths() {                       // Zeitzone wie Python: -time.timezone/36 (z. B. +100 fuer MEZ)
  time_t now = time(nullptr); struct tm lt, gt; localtime_r(&now, &lt); gmtime_r(&now, &gt);
  long diff = (lt.tm_hour - gt.tm_hour) * 3600L + (lt.tm_min - gt.tm_min) * 60L;
  if (lt.tm_mday != gt.tm_mday) diff += (lt.tm_mday > gt.tm_mday || (gt.tm_mday > 25 && lt.tm_mday == 1)) ? 86400L : -86400L;
  return diff / 36;
}

void tbParseDps(TbSession& s, const uint8_t* d, size_t n, size_t pos) {
  const TbCfg& c = tbc[s.idx];
  while (pos + 3 <= n) {
    uint8_t id = d[pos], type = d[pos + 1], len = d[pos + 2]; pos += 3;
    if (pos + len > n) break;
    long v = 0;
    if (type == 2) { for (int i = 0; i < len; i++) v = (v << 8) | d[pos + i]; if (len == 4) v = (int32_t)v; }
    else if (type == 1 || type == 4) { for (int i = 0; i < len; i++) v = (v << 8) | d[pos + i]; }
    String txt;
    if (type == 0 || type == 3 || type == 5) {           // roh, Text, Bitmap: als Hex
      for (int i = 0; i < len && i < 16; i++) { char h[3]; sprintf(h, "%02x", d[pos + i]); txt += h; }
    } else txt = String(v);
    if (s.dps.length()) s.dps += " ";
    s.dps += String(id) + ":" + txt;
    if (type == 2 || type == 4 || type == 1) {
      if (id == c.tDp && c.tDiv) s.t = v / c.tDiv;
      if (id == c.hDp && c.hDiv) s.h = v / c.hDiv;
      if (id == c.bDp) s.bat = v;
    }
    s.anyDp = true;
    pos += len;
  }
}

size_t tbTimestamp(const uint8_t* d, size_t n, size_t pos) {    // ueberspringt den Zeitstempel einer DP-Meldung
  if (pos >= n) return pos;
  uint8_t t = d[pos++];
  return pos + (t == 0 ? 13 : 4);
}

void tbHandleFrame(TbSession& s, uint32_t seq, uint32_t, uint16_t code, const uint8_t* d, size_t n) {
  uint8_t r[16]; size_t rn = 0;
  switch (code) {
    case TB_RX_DP: tbParseDps(s, d, n, 0); break;
    case TB_RX_TIME_DP: tbParseDps(s, d, n, tbTimestamp(d, n, 0)); break;
    case TB_RX_SIGN_DP:
    case TB_RX_SIGN_TIME_DP:
      if (n < 3) return;
      tbParseDps(s, d, n, code == TB_RX_SIGN_DP ? 3 : tbTimestamp(d, n, 3));
      r[0] = d[0]; r[1] = d[1]; r[2] = d[2]; r[3] = 0; rn = 4;
      break;
    case TB_RX_TIME1: {
      char ms[16]; snprintf(ms, sizeof ms, "%llu", (unsigned long long)time(nullptr) * 1000ULL);
      rn = strlen(ms); memcpy(r, ms, rn); int16_t tz = tbTzHundredths(); r[rn++] = tz >> 8; r[rn++] = tz;
      break;
    }
    case TB_RX_TIME2: {
      time_t now = time(nullptr); struct tm lt; localtime_r(&now, &lt); int16_t tz = tbTzHundredths();
      r[0] = lt.tm_year % 100; r[1] = lt.tm_mon + 1; r[2] = lt.tm_mday; r[3] = lt.tm_hour; r[4] = lt.tm_min; r[5] = lt.tm_sec;
      r[6] = (lt.tm_wday + 6) % 7; r[7] = tz >> 8; r[8] = tz; rn = 9;
      break;
    }
    case TB_RX_DP_V4: case TB_RX_TIME_DP_V4: {        // Protokoll 4: nur zur Diagnose anzeigen
      if (s.dps.length()) s.dps += " ";
      s.dps += "v4:"; for (size_t i = 0; i < n && i < 24; i++) { char h[3]; sprintf(h, "%02x", d[i]); s.dps += h; }
      break;
    }
    default: return;                                   // Antworten ohne Wartenden: ignorieren
  }
  tbSend(s, code, r, rn, seq);
}

String tbPoll(int i, int& rssi) {
  const TbCfg& c = tbc[i];
  // Geraet unter den gefundenen suchen: nach Adresse, sonst nach UUID
  TbSeen sn; bool found = false;
  TB_LOCK();
  String want = tbAddrNorm(c.mac);
  for (int j = 0; j < tbSeenN && !found; j++)
    if ((want.length() && tbSeen[j].addr == want) || (!want.length() && c.uuid.length() && tbSeen[j].uuid == c.uuid)) { sn = tbSeen[j]; found = true; }
  TB_UNLOCK();
  if (!found) return want.length() || c.uuid.length() ? "nicht in Reichweite (keine Werbung empfangen)" : "Adresse oder UUID fehlt";
  rssi = sn.rssi;
  String uuid = c.uuid.length() ? c.uuid : sn.uuid;
  if (!uuid.length()) return "UUID fehlt (aus der Tuya-Cloud eintragen)";
  TB_LOCK(); tbs[i].addr = sn.addr; TB_UNLOCK();

  static const uint8_t autoModes[] = {5, 1, 7, 3, 21, 17};   // 16: SecKey nicht verwenden (alte Ableitung)
  int na = tbMode >= 0 ? 1 : sizeof autoModes;
  String err, diag;
  TbSession s;
  for (int a = 0; a < na; a++) {
  err = "";
  s = TbSession(); s.mode = tbMode >= 0 ? tbMode : autoModes[a];
  s.idx = i; s.proto = sn.proto ? sn.proto : 3; s.fd50 = sn.raw.length() > 0;
  memcpy(s.key6, c.key.c_str(), 6);
  s.v2 = c.sec.length() == 16 && !(s.mode & 16);
  s.kmat = s.v2 ? c.key + c.sec : c.key.substring(0, 6);
  tbMd5((const uint8_t*)s.kmat.c_str(), s.kmat.length(), s.loginKey);
  xQueueReset(tbQ);

  NimBLEClient* cl = NimBLEDevice::getClientListSize() ? NimBLEDevice::getClientList()->front() : NimBLEDevice::createClient();
  cl->setConnectTimeout(10);
  tbRxN = 0; tbRxHex[0] = 0;
  if (!cl->connect(NimBLEAddress(std::string(sn.addr.c_str()), sn.type), true)) { err = "Verbindung fehlgeschlagen"; diag += "m" + String(s.mode) + ":noconn "; delay(500); continue; }
  uint16_t mtu = cl->getMTU();
  if (s.fd50 && !(s.mode & 1)) s.chunk = mtu > 23 ? min<size_t>(mtu - 3, 255) : 20;
  NimBLERemoteCharacteristic *nt = nullptr;
  String gatt;                                       // Diagnose: Dienste und Merkmale
  for (auto* sv : *cl->getServices(true)) {
    gatt += String(sv->getUUID().toString().c_str()) + "[";
    for (auto* ch : *sv->getCharacteristics(true)) {
      gatt += String(ch->getUUID().toString().c_str()) + (ch->canNotify() ? "n" : "") + (ch->canWrite() || ch->canWriteNoResponse() ? "w" : "") + (ch->canRead() ? "r" : "") + " ";
    }
    gatt += "] ";
    if (!nt) nt = sv->getCharacteristic(NimBLEUUID((uint16_t)0x2B10));
    if (!s.wr) s.wr = sv->getCharacteristic(NimBLEUUID((uint16_t)0x2B11));
    // neuere Tuya-Geraete: Merkmale 00000001-/00000002-0000-1001-8001-00805f9b07d0 (Schreiben/Melden)
    if (!s.wr) s.wr = sv->getCharacteristic(NimBLEUUID("00000001-0000-1001-8001-00805f9b07d0"));
    if (!nt) nt = sv->getCharacteristic(NimBLEUUID("00000002-0000-1001-8001-00805f9b07d0"));
  }
  TB_LOCK(); tbs[i].gatt = gatt; TB_UNLOCK();
  uint8_t d[256]; size_t n = 0; uint32_t q = 0;
  if (!nt || !s.wr) err = "kein Tuya-BLE-Dienst";
  else if (!nt->subscribe(true, tbNotify, true)) err = "Meldungen nicht abonnierbar";
  else if (!tbSend(s, TB_DEVICE_INFO, s.fd50 ? (const uint8_t*)"\x00\xf3" : nullptr, s.fd50 ? 2 : 0, 0, &q) || !tbWait(s, q, 5000, d, &n)) err = "keine Antwort auf Geraeteinfo (Local Key falsch?)";
  else if (n < 46) err = "Geraeteinfo zu kurz";
  else {
    s.proto = d[2];
    char fw[24]; snprintf(fw, sizeof fw, "%d.%d / Prot. %d.%d", d[0], d[1], d[2], d[3]);
    TB_LOCK(); tbs[i].fw = fw; TB_UNLOCK();
    uint8_t m[48]; size_t ml = s.kmat.length(); memcpy(m, s.kmat.c_str(), ml); memcpy(m + ml, d + 6, 6);
    tbMd5(m, ml + 6, s.sessKey); s.haveSess = true;
    uint8_t pr[44] = {0}; size_t pn = 0;
    auto add = [&](const String& x) { size_t k = min(x.length(), sizeof pr - pn); memcpy(pr + pn, x.c_str(), k); pn += k; };
    add(uuid); memcpy(pr + pn, s.key6, min((size_t)6, sizeof pr - pn)); pn += 6; add(c.devId);
    if (!tbSend(s, TB_PAIR, pr, sizeof pr, 0, &q) || !tbWait(s, q, 5000, d, &n)) err = "keine Antwort auf Anmeldung";
    else if (n < 1 || (d[0] != 0 && d[0] != 2)) err = "Anmeldung abgelehnt (" + String(n ? d[0] : -1) + ") – Device-ID/UUID pruefen";
    else {
      if (!tbSend(s, TB_DEVICE_STATUS, nullptr, 0, 0, &q)) err = "Abfrage fehlgeschlagen";
      else {
        tbWait(s, q, 3000);                          // Antwort; die Werte kommen als eigene Meldungen
        uint32_t t0 = millis();
        while (millis() - t0 < 6000 && (isnan(s.t) || isnan(s.h))) tbWait(s, 0, 300);
        tbWait(s, 0, 500);
        if (!s.anyDp) err = "keine Messwerte erhalten";
      }
    }
  }
  if (nt) nt->unsubscribe();
  cl->disconnect();
  { uint32_t t0 = millis(); while (cl->isConnected() && millis() - t0 < 3000) delay(50); }
  diag += "m" + String(s.mode) + ":mtu" + String(mtu) + ",rx" + String(tbRxN) + (tbRxN ? "[" + String(tbRxHex) + "]" : "") + (err.length() ? ",fail " : ",ok ");
  if (!err.length()) { if (tbMode < 0) tbMode = s.mode; break; }
  if (!err.startsWith("keine Antwort auf Geraeteinfo")) break;
  delay(300);
  }
  TB_LOCK(); tbs[i].diag = diag; TB_UNLOCK();
  if (!err.length()) {
    TB_LOCK();
    TbState& st = tbs[i];
    if (!isnan(s.t)) st.t = s.t;
    if (!isnan(s.h)) st.h = s.h;
    if (s.bat >= 0) st.bat = s.bat;
    st.dps = s.dps; st.at = millis();
    TB_UNLOCK();
  }
  return err;
}

void tbTask(void*) {
  NimBLEDevice::init("");
  NimBLEDevice::setMTU(247);                         // FD50-Geraete wollen den Rahmen am Stueck
  NimBLEDevice::setPower(ESP_PWR_LVL_P9);
  uint32_t next = millis() + 8000;                  // erst WLAN in Ruhe verbinden lassen
  for (;;) {
    bool due = (int32_t)(millis() - next) >= 0;
    if (tbScanReq || tbPollReq || due) {
      bool poll = tbPollReq || due; tbScanReq = false; tbPollReq = false;
      tbScan(6);
      if (poll) {
        for (int i = 0; i < TB_MAX; i++) {
          if (!tbc[i].used()) continue;
          TB_LOCK(); tbPhase = "poll " + String(i); TB_UNLOCK();
          int rssi = 0;
          String e = tbPoll(i, rssi);
          TB_LOCK();
          TbState& st = tbs[i];
          if (rssi) st.rssi = rssi;
          st.err = e; if (e.length()) st.fail++; else st.ok++;
          TB_UNLOCK();
          tbChanged = true;
        }
        next = millis() + (uint32_t)max<uint16_t>(tbInterval, 30) * 1000;
        TB_LOCK(); tbLastRun = millis(); TB_UNLOCK();
      }
      TB_LOCK(); tbPhase = "idle"; TB_UNLOCK();
      tbChanged = true;
    }
    vTaskDelay(pdMS_TO_TICKS(200));
  }
}

// ======================= Schnittstelle zum Kern =======================
void tbDevStatus(int i, JsonObject o) {
  const TbCfg& c = tbc[i]; const TbState& s = tbs[i];
  o["id"] = i;
  o["name"] = c.name.length() ? c.name : (const char*)nullptr;
  String a = s.addr.length() ? s.addr : tbAddrNorm(c.mac);
  o["addr"] = a.length() ? a : (const char*)nullptr;
  if (s.at) {
    if (!isnan(s.t)) o["temperature"]["tC"] = roundf(s.t * 10) / 10;
    if (!isnan(s.h)) o["humidity"]["rh"] = roundf(s.h * 10) / 10;
    if (s.bat >= 0) o["battery"] = s.bat;
    o["age_s"] = (millis() - s.at) / 1000;
  }
  if (s.rssi) o["rssi"] = s.rssi;
  o["reads_ok"] = s.ok; o["reads_failed"] = s.fail;
  if (s.err.length()) o["error"] = s.err;
  if (s.dps.length()) o["dps"] = s.dps;
  if (s.fw.length()) o["fw"] = s.fw;
  if (s.gatt.length()) o["gatt"] = s.gatt;
  if (s.diag.length()) o["diag"] = s.diag;
  o["mode"] = tbMode;
}

void tbFullStatus(JsonObject o) {
  TB_LOCK();
  for (int i = 0; i < TB_MAX; i++) if (tbc[i].used()) tbDevStatus(i, o["tuyable:" + String(i)].to<JsonObject>());
  TB_UNLOCK();
}

void tbMqStatus() {
  for (int i = 0; i < TB_MAX; i++) {
    if (!tbc[i].used()) continue;
    JsonDocument a;
    TB_LOCK(); tbDevStatus(i, a.to<JsonObject>()); TB_UNLOCK();
    mqPub(mqPre() + "/status/tuyable:" + String(i), a, true);
  }
}

void tbConfig(JsonObject o) {
  o["interval_s"] = tbInterval;
  JsonArray a = o["devices"].to<JsonArray>();
  for (int i = 0; i < TB_MAX; i++) {
    const TbCfg& c = tbc[i]; JsonObject x = a.add<JsonObject>();
    x["id"] = i; x["name"] = c.name; x["mac"] = c.mac; x["device_id"] = c.devId; x["uuid"] = c.uuid;
    x["key_set"] = c.key.length() >= 6;
    x["sec_key_set"] = c.sec.length() == 16;
    x["temp_dp"] = c.tDp; x["temp_div"] = c.tDiv; x["hum_dp"] = c.hDp; x["hum_div"] = c.hDiv; x["bat_dp"] = c.bDp;
  }
}

void tbBegin() {
  tbMux = xSemaphoreCreateMutex();
  tbQ = xQueueCreate(24, sizeof(TbPkt));
  tbLoadCfg();
  xTaskCreatePinnedToCore(tbTask, "tuyable", 12288, nullptr, 1, nullptr, 0);
}

void tbLoop() {
  if (tbChanged) { tbChanged = false; mqDirty = wsDirty = true; }
}

bool acRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "tuyable.getstatus") {
    TB_LOCK();
    o["phase"] = tbPhase; o["interval_s"] = tbInterval;
    if (tbLastRun) o["last_run_s"] = (millis() - tbLastRun) / 1000;
    JsonArray d = o["devices"].to<JsonArray>();
    for (int i = 0; i < TB_MAX; i++) if (tbc[i].used()) tbDevStatus(i, d.add<JsonObject>());
    o["nearby_count"] = tbNearN;
    if (p["nearby"] == true) o["nearby"] = tbNear;
    JsonArray s = o["seen"].to<JsonArray>();
    for (int j = 0; j < tbSeenN; j++) {
      JsonObject x = s.add<JsonObject>();
      x["addr"] = tbSeen[j].addr; x["rssi"] = tbSeen[j].rssi; x["bound"] = tbSeen[j].bound; x["proto"] = tbSeen[j].proto;
      if (tbSeen[j].uuid.length()) x["uuid"] = tbSeen[j].uuid;
      if (tbSeen[j].raw.length()) x["fd50"] = tbSeen[j].raw;
      x["ago_s"] = (millis() - tbSeen[j].at) / 1000;
    }
    TB_UNLOCK();
    return true;
  }
  if (m == "tuyable.getconfig") { tbConfig(o); return true; }
  if (m == "tuyable.scan") { tbScanReq = true; return true; }
  if (m == "tuyable.poll") { if (p["mode"].is<int>()) tbMode = p["mode"]; tbPollReq = true; return true; }
  if (m == "tuyable.setconfig") {
    JsonVariantConst c = p["config"];
    TB_LOCK();
    if (c["interval_s"].is<int>()) tbInterval = constrain(c["interval_s"].as<int>(), 30, 65535);
    if (p["id"].is<int>()) {
      int i = p["id"];
      if (i < 0 || i >= TB_MAX) { TB_UNLOCK(); e = "id 0–" + String(TB_MAX - 1); return true; }
      TbCfg& x = tbc[i];
      if (c["name"].is<const char*>()) x.name = c["name"].as<const char*>();
      if (c["mac"].is<const char*>()) x.mac = tbAddrNorm(c["mac"].as<const char*>());
      if (c["device_id"].is<const char*>()) x.devId = c["device_id"].as<const char*>();
      if (c["local_key"].is<const char*>() && strlen(c["local_key"].as<const char*>())) x.key = c["local_key"].as<const char*>();
      if (c["uuid"].is<const char*>()) x.uuid = c["uuid"].as<const char*>();
      if (c["sec_key"].is<const char*>()) x.sec = c["sec_key"].as<const char*>();   // "" loescht
      if (c["temp_dp"].is<int>()) x.tDp = c["temp_dp"];
      if (c["temp_div"].is<float>()) x.tDiv = c["temp_div"];
      if (c["hum_dp"].is<int>()) x.hDp = c["hum_dp"];
      if (c["hum_div"].is<float>()) x.hDiv = c["hum_div"];
      if (c["bat_dp"].is<int>()) x.bDp = c["bat_dp"];
      if (c["delete"] == true) { x = TbCfg(); tbs[i] = TbState(); }
      else if (x.key.length() && x.key.length() < 6) { TB_UNLOCK(); e = "Local Key zu kurz"; return true; }
      else if (x.sec.length() && x.sec.length() != 16) { x.sec = ""; TB_UNLOCK(); e = "SecKey muss 16 Zeichen haben"; return true; }
    }
    tbSaveCfg();
    TB_UNLOCK();
    tbPollReq = true;
    o["restart_required"] = false;
    return true;
  }
  return false;
}
