// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
#pragma once
// Update mit Rueckweg (ab 1.36.0): Eine frisch installierte Firmware laeuft zuerst auf Probe. Ist sie innerhalb von
// 15 Minuten nicht 60 s am Stueck gesund (WLAN verbunden, MQTT verbunden falls eingerichtet) oder stuerzt sie in
// der Probezeit zweimal ab, geht das Geraet selbst auf die vorige Version zurueck. Von Hand: RPC Pagurus.Rollback.
//
// ESP32: Bootloader-Rollback von ESP-IDF (zwei App-Partitionen). Die neue App bleibt "pending verify", bis sie sich
//   bestaetigt; jeder Neustart vorher (Absturz, Watchdog, Strom) startet die vorige App.
// ESP8266 (2 MB und mehr): eboot kennt nur "kopiere Bereich X nach 0". Die neue Firmware wird deshalb gepackt (.bin.gz)
//   in den freien Bereich unter dem Dateisystem geschrieben, und zwar so, dass die Kopie der laufenden Firmware dort
//   erhalten bleibt (zwei Plaetze im Wechsel). eboot entpackt die neue Kopie nach 0; der Rueckweg ist derselbe
//   Kopierbefehl mit der alten Kopie. Wo die Kopien liegen, steht in /fwsafe (LittleFS). Vor jedem Rueckweg wird die
//   alte Kopie per SHA-256 geprueft. 1-MB-Geraete (Loader-Update) haben keinen Rueckweg.
#include <Arduino.h>
#include <ArduinoJson.h>

#ifndef FWS_TRIAL_MS
#define FWS_TRIAL_MS (15UL * 60 * 1000)   // Probezeit: so lange darf die neue Firmware brauchen, um gesund zu werden
#endif
#ifndef FWS_MIN_UP_MS
#define FWS_MIN_UP_MS (90UL * 1000)       // fruehestens nach 90 s Laufzeit bestaetigen …
#endif
#ifndef FWS_HEALTH_MS
#define FWS_HEALTH_MS (60UL * 1000)       // … und nach 60 s am Stueck gesund
#endif

namespace fws {

struct Rb {
  String from, to, why; uint32_t t = 0;
  Rb() {}
  Rb(const String& f, const String& to_, const String& w, uint32_t ts) : from(f), to(to_), why(w), t(ts) {}
  bool has() const { return from.length() > 0; }
};

inline uint32_t epochNow() { time_t t = time(nullptr); return t > 1600000000 ? (uint32_t)t : 0; }

inline void rbTo(JsonObject o, const Rb& r) {
  o["from"] = r.from; o["to"] = r.to; o["why"] = r.why;
  if (r.t) o["ts"] = r.t;
}

bool trial = false;                 // laeuft gerade auf Probe
uint32_t healthySince = 0;
bool rbRequested = false;           // Rueckweg vorbereitet, Neustart steht an
Rb last;                            // letzter Rueckweg (wird gemeldet, bis ein neues Update kommt)

void say(const char* fmt, ...) {
#ifdef FWS_LOG
  char b[160]; va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof b, fmt, ap); va_end(ap); FWS_LOG(b);
#else
  (void)fmt;
#endif
}

#ifdef ESP8266
// ======================= ESP8266 =======================
}  // namespace fws
#include <LittleFS.h>
#include <flash_hal.h>
#include <eboot_command.h>
#include <user_interface.h>
#include <bearssl/bearssl_hash.h>
namespace fws {

struct Img {
  String v; uint32_t a = 0, l = 0; String s;   // Version, Flash-Adresse, Laenge, SHA-256 des Flash-Inhalts
  bool has() const { return v.length() && l > 0 && a > 0; }
};
struct State { Img cur, prev; String trial; uint8_t tc = 0; Rb last, pend; } st;
int8_t prevOk = -1;                 // Kopie der vorigen Version geprueft: -1 offen, 0 kaputt, 1 gut
static const char* FWS_FILE = "/fwsafe";

inline uint32_t up4k(uint32_t n) { return (n + 4095) & ~4095UL; }
inline uint32_t fsStart() { return FS_PHYS_ADDR; }

inline void imgTo(JsonObject o, const Img& i) { o["v"] = i.v; o["a"] = i.a; o["l"] = i.l; o["s"] = i.s; }
inline void imgFrom(JsonVariantConst o, Img& i) {
  i.v = (const char*)(o["v"] | ""); i.a = o["a"] | 0; i.l = o["l"] | 0; i.s = (const char*)(o["s"] | "");
}
inline void rbFrom(JsonVariantConst o, Rb& r) {
  r.from = (const char*)(o["from"] | ""); r.to = (const char*)(o["to"] | "");
  r.why = (const char*)(o["why"] | ""); r.t = o["ts"] | 0;
}

void load() {
  File f = LittleFS.open(FWS_FILE, "r");
  if (!f) return;
  JsonDocument d;
  DeserializationError e = deserializeJson(d, f);
  f.close();
  if (e) return;
  imgFrom(d["cur"], st.cur); imgFrom(d["prev"], st.prev);
  st.trial = (const char*)(d["trial"] | ""); st.tc = d["tc"] | 0;
  rbFrom(d["last"], st.last); rbFrom(d["pend"], st.pend);
}

void save() {
  JsonDocument d;
  if (st.cur.has()) imgTo(d["cur"].to<JsonObject>(), st.cur);
  if (st.prev.has()) imgTo(d["prev"].to<JsonObject>(), st.prev);
  if (st.trial.length()) { d["trial"] = st.trial; d["tc"] = st.tc; }
  if (st.last.has()) rbTo(d["last"].to<JsonObject>(), st.last);
  if (st.pend.has()) rbTo(d["pend"].to<JsonObject>(), st.pend);
  File f = LittleFS.open(FWS_FILE, "w");
  if (f) { serializeJson(d, f); f.close(); }
}

// SHA-256 ueber einen Flash-Bereich. fixAt/fixVal: ein Byte beim Rechnen ersetzen (geaenderter Flash-Modus im Kopf)
bool flashSha(uint32_t addr, uint32_t len, char* hex, uint32_t fixAt = UINT32_MAX, uint8_t fixVal = 0) {
  uint32_t buf[64];                 // 256 B
  br_sha256_context c; br_sha256_init(&c);
  for (uint32_t done = 0; done < len; ) {
    uint32_t n = std::min<uint32_t>(sizeof buf, len - done);
    if (!ESP.flashRead(addr + done, buf, (n + 3) & ~3UL)) return false;
    if (fixAt >= done && fixAt < done + n) ((uint8_t*)buf)[fixAt - done] = fixVal;
    br_sha256_update(&c, buf, n);
    done += n;
    if ((done & 0x7FFF) == 0) yield();
  }
  uint8_t h[32]; br_sha256_out(&c, h);
  for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", h[i]);
  return true;
}

// Laenge nach dem Entpacken (gzip: letzte 4 Bytes), sonst die Laenge selbst; 0 = nicht lesbar
uint32_t outLen(uint32_t a, uint32_t l) {
  uint32_t w[2];
  if (!ESP.flashRead(a, w, 4)) return 0;
  const uint8_t* m = (const uint8_t*)w;
  if (m[0] == 0xE9) return l;
  if (m[0] != 0x1f || m[1] != 0x8b || l < 32) return 0;
  uint32_t p = a + l - 4, q = p & ~3UL;
  if (!ESP.flashRead(q, w, 8)) return 0;
  uint32_t n; memcpy(&n, (const uint8_t*)w + (p - q), 4);
  return n;
}

// Liegt die Kopie unversehrt da und kann eboot sie nach 0 bringen, ohne sich selbst zu ueberschreiben?
bool verify(const Img& i) {
  if (!i.has() || i.s.length() != 64) return false;
  if (i.a < 0x1000) return false;
  if (i.a + up4k(i.l) > fsStart() || (i.a & 0xFFF)) return false;
  uint32_t o = outLen(i.a, i.l);
  if (!o || up4k(o) > i.a) return false;
  char h[65];
  return flashSha(i.a, i.l, h) && i.s == h;
}

// Kopie der laufenden Firmware aus einem frueheren Update ohne Rueckweg (Updater legt sie oben unter das Dateisystem)
bool discoverRunning(Img& out) {
  uint32_t sz = ESP.getSketchSize();
  if (!sz || up4k(sz) * 2 > fsStart()) return false;
  uint32_t r = fsStart() - up4k(sz);
  char h0[65], h1[65];
  if (!flashSha(0, sz, h0) || !flashSha(r, sz, h1) || strcmp(h0, h1)) return false;
  out.v = FW_VERSION; out.a = r; out.l = sz; out.s = h1;
  return true;
}

void confirm(const char* how) {
  trial = false; healthySince = 0;
  st.trial = ""; st.tc = 0;
  save();
  say("Update: %s bestaetigt (%s)", FW_VERSION, how);
}

// Rueckweg vorbereiten (eboot-Kopierbefehl setzen). Der Aufrufer startet danach neu.
bool rollbackPrepare(const char* why, String& err) {
  if (!st.prev.has()) { err = "Keine vorige Version gespeichert"; return false; }
  if (!verify(st.prev)) { prevOk = 0; err = "Kopie der vorigen Version nicht mehr vollständig"; return false; }
  st.pend.from = FW_VERSION; st.pend.to = st.prev.v; st.pend.why = why; st.pend.t = epochNow();
  save();
  eboot_command cmd; memset(&cmd, 0, sizeof cmd);
  cmd.action = ACTION_COPY_RAW;
  cmd.args[0] = st.prev.a; cmd.args[1] = 0; cmd.args[2] = st.prev.l;
  eboot_command_write(&cmd);
  rbRequested = true;
  say("Update: zurueck auf %s (%s)", st.prev.v.c_str(), why);
  return true;
}

// Frueh in setup(), LittleFS muss eingehaengt sein. Kehrt nicht zurueck, wenn ein Rueckweg nach Abstuerzen ansteht.
void boot(uint32_t reason) {
  LittleFS.begin();
  load();
  bool dirty = false;
  if (st.cur.v == "*" && st.prev.v != FW_VERSION) {   // Update ueber freie URL: Version erst jetzt bekannt
    st.cur.v = FW_VERSION; if (st.trial == "*") st.trial = FW_VERSION; dirty = true;
  }
  if (st.cur.v != FW_VERSION) {
    if (st.prev.v.length() && st.prev.v == FW_VERSION) {   // wieder auf der vorigen Version: Rueckweg (oder Kopie misslang)
      st.last = st.pend.has() ? st.pend : Rb{st.cur.v, FW_VERSION, "boot", 0};
      st.last.to = FW_VERSION;
      st.cur = st.prev; st.prev = Img(); st.trial = ""; st.tc = 0;
      dirty = true;
    } else if (st.cur.has() || st.prev.has() || st.trial.length() || st.last.has()) {
      st = State();                 // fremder Stand (Kabel, Weboberflaeche, Firmware ohne Rueckweg): alles vergessen
      dirty = true;
    }
  }
  if (st.pend.has()) { st.pend = Rb(); dirty = true; }   // vorbereiteter Rueckweg ist erledigt (oder kam nicht an)
  if (st.trial.length() && st.trial != FW_VERSION) { st.trial = ""; st.tc = 0; dirty = true; }
  if (st.trial.length()) {
    trial = true;
    if (reason == REASON_EXCEPTION_RST || reason == REASON_SOFT_WDT_RST || reason == REASON_WDT_RST) { st.tc++; dirty = true; }
  }
  last = st.last;
  if (dirty) save();
  if (trial && st.tc >= 2) {
    String e;
    if (rollbackPrepare("crash", e)) { delay(50); ESP.restart(); while (true) delay(10); }
    confirm("Abstuerze, aber kein Rueckweg moeglich");
  }
}

// In loop(): healthy = WLAN verbunden und MQTT verbunden (falls eingerichtet). true = jetzt neu starten (Rueckweg).
bool loop(bool healthy) {
  uint32_t now = millis();
  if (prevOk < 0 && !trial && st.prev.has() && now > 120000) prevOk = verify(st.prev) ? 1 : 0;
  if (!trial || rbRequested) return false;
#ifdef FWS_TEST_SICK
  healthy = false;                  // Testbau: nie gesund -> Rueckweg nach Ablauf der Probezeit
#endif
#ifdef FWS_TEST_CRASH_MS
  if (millis() > FWS_TEST_CRASH_MS) *(volatile uint32_t*)0 = 0;   // Testbau: Absturz in der Probezeit
#endif
  if (healthy) {
    if (!healthySince) healthySince = now | 1;
    if (now > FWS_MIN_UP_MS && now - healthySince >= FWS_HEALTH_MS) { confirm("gesund"); return false; }
  } else healthySince = 0;
  if (now > FWS_TRIAL_MS) {
    String e;
    if (rollbackPrepare("timeout", e)) return true;
    confirm("Probezeit abgelaufen, kein Rueckweg moeglich");
  }
  return false;
}

bool confirmNow() { if (!trial) return false; confirm("von Hand"); return true; }
void onReboot(bool) {}
bool canRollback() { return st.prev.has() && prevOk != 0; }
String prevVersion() { return st.prev.v; }
// Von dieser Version ist das Geraet zurueckgegangen: nicht wieder automatisch installieren (von Hand geht)
bool rejected(const String& v) { return v.length() && st.last.has() && st.last.from == v; }

// ---------- Schreiben eines Updates in den freien Bereich ----------
class Writer {
 public:
  String err;
  bool gz = false;
  uint32_t start = 0, len = 0;

  // total = Dateigroesse, rawLen = Groesse nach dem Entpacken (0 = unbekannt bzw. gleich total)
  bool begin(uint32_t total, uint32_t rawLen) {
    abort(); err = "";
    if (!total) { err = "Unbekannte Dateigröße"; return false; }
    eboot_command_clear();        // kein alter Kopierbefehl, solange der Bereich halb beschrieben ist
    const uint32_t fs = fsStart(), L = up4k(total);
    want = rawLen ? rawLen : total;
    const uint32_t low = std::max(up4k(ESP.getSketchSize()), up4k(want));
    // Rueckweg: Kopie der laufenden Firmware (in der Probezeit: der vorigen, bestaetigten) erhalten
    keep = trial ? st.prev : st.cur;
    if (keep.has() && !verify(keep)) keep = Img();
    if (!keep.has() && !trial) discoverRunning(keep);
    if (keep.has() && keep.a < low) keep = Img();
    uint32_t cands[2] = {fs > L ? fs - L : 0, keep.has() && keep.a >= L ? keep.a - L : 0};
    start = 0;
    for (uint32_t c : cands) {
      if (!c || c < low || c + L > fs) continue;
      if (keep.has() && c < keep.a + up4k(keep.l) && keep.a < c + L) continue;
      if (c > start) start = c;
    }
    if (!start) {                 // kein Platz neben der alten Kopie: ohne Rueckweg installieren
      keep = Img();
      if (fs > L && fs - L >= low) start = fs - L;
    }
    if (!start) { err = "Zu wenig Platz für das Update"; return false; }
    buf = (uint8_t*)malloc(4096);
    if (!buf) { err = "Zu wenig RAM für das Update"; return false; }
    len = total; pos = 0; bl = 0; gz = false; patched = false;
    return true;
  }

  bool write(const uint8_t* d, size_t n) {
    if (!buf) return false;
    while (n) {
      size_t k = std::min<size_t>(n, 4096 - bl);
      memcpy(buf + bl, d, k); bl += k; d += k; n -= k;
      if (bl == 4096 && !flush()) return false;
    }
    return true;
  }

  // ver = neue Version ("*" = unbekannt), sha = SHA-256 der heruntergeladenen Datei ("" = nicht pruefen)
  bool end(const String& ver, const String& sha) {
    if (!buf) return false;
    if (bl && !flush()) return false;
    free(buf); buf = nullptr;
    if (pos != len) return fail("Download unvollständig");
    uint32_t o = outLen(start, len);
    if (!o) return fail("Keine gültige Firmware-Datei");
    if (rawWant() && o != want) return fail("Größe nach dem Entpacken passt nicht");
    if (up4k(o) > start) return fail("Firmware zu groß");
    if (keep.has() && up4k(o) > keep.a) keep = Img();
    char hFix[65], hFlash[65];
    if (!flashSha(start, len, hFix, patched ? 2 : UINT32_MAX, origMode) || !flashSha(start, len, hFlash))
      return fail("Flash nicht lesbar");
    if (sha.length() && sha != hFix) return fail("SHA-256 stimmt nicht – Update verworfen");
    st.prev = keep;
    st.cur.v = ver; st.cur.a = start; st.cur.l = len; st.cur.s = hFlash;
    st.trial = ver; st.tc = 0; st.last = Rb(); st.pend = Rb();
    save();
    last = Rb();
    eboot_command cmd; memset(&cmd, 0, sizeof cmd);
    cmd.action = ACTION_COPY_RAW;
    cmd.args[0] = start; cmd.args[1] = 0; cmd.args[2] = len;
    eboot_command_write(&cmd);
    say("Update: %u B %s an 0x%06x, Rueckweg %s", len, gz ? "gz" : "roh", start, keep.has() ? keep.v.c_str() : "keiner");
    return true;
  }

  void abort() { if (buf) { free(buf); buf = nullptr; } eboot_command_clear(); }
  ~Writer() { if (buf) free(buf); }
  bool rollbackKept() const { return keep.has(); }

 private:
  uint8_t* buf = nullptr;
  uint32_t pos = 0, bl = 0, want = 0;
  bool patched = false; uint8_t origMode = 0;
  Img keep;

  bool rawWant() const { return gz && want && want != len; }
  bool fail(const char* e) { err = e; abort(); return false; }

  bool flush() {
    if (pos + bl > len) return fail("Mehr Daten als angekündigt");
    if (pos == 0) {
      if (bl >= 2 && buf[0] == 0x1f && buf[1] == 0x8b) gz = true;
      else if (bl >= 4 && buf[0] == 0xE9) {
        gz = false;
        if (ESP.magicFlashChipSize((buf[3] & 0xf0) >> 4) > ESP.getFlashChipRealSize()) return fail("Firmware für größeren Flash");
        FlashMode_t fm = ESP.getFlashChipMode();          // wie der Updater: Flash-Modus des Geraets uebernehmen
        if (ESP.magicFlashChipMode(buf[2]) != fm) { origMode = buf[2]; buf[2] = (uint8_t)fm; patched = true; }
      } else return fail("Keine Firmware-Datei");
    }
    uint32_t a = start + pos, n4 = (bl + 3) & ~3UL;
    if (a < up4k(ESP.getSketchSize()) || a + 4096 > fsStart()) return fail("Interner Fehler: Bereich");
    for (uint32_t i = bl; i < n4; i++) buf[i] = 0xff;
    if (!ESP.flashEraseSector(a / 4096)) return fail("Flash löschen fehlgeschlagen");
    if (!ESP.flashWrite(a, (uint32_t*)buf, n4)) return fail("Flash schreiben fehlgeschlagen");
    pos += bl; bl = 0;
    yield();
    return true;
  }
};

void status(JsonObject o) {
  o["trial"] = trial;
  if (trial) o["trial_left"] = millis() < FWS_TRIAL_MS ? (FWS_TRIAL_MS - millis()) / 1000 : 0;
  if (st.prev.has()) o["prev"] = st.prev.v; else o["prev"] = nullptr;
  o["possible"] = canRollback();
  if (last.has()) rbTo(o["last"].to<JsonObject>(), last);
}

// Nur rechnen, nichts schreiben: wohin kaeme ein Update dieser Groesse, bliebe der Rueckweg? (Pagurus.FwSafe {plan})
void plan(JsonObject o, uint32_t total, uint32_t raw) {
  Writer w;
  if (!w.begin(total, raw)) { o["error"] = w.err; return; }
  o["start"] = w.start; o["end"] = w.start + up4k(total); o["keeps_rollback"] = w.rollbackKept();
  w.abort();
}

void details(JsonObject o) {
  status(o);
  o["fs_start"] = fsStart(); o["sketch"] = ESP.getSketchSize();
  if (st.cur.has()) imgTo(o["cur"].to<JsonObject>(), st.cur);
  if (st.prev.has()) { JsonObject p = o["prev_img"].to<JsonObject>(); imgTo(p, st.prev); p["ok"] = prevOk; }
  o["tc"] = st.tc;
}

#else
// ======================= ESP32 =======================
}  // namespace fws
#include <esp_ota_ops.h>
#include <Update.h>
#include <Preferences.h>
// Arduino bestaetigt eine neue App sonst gleich beim Start (initArduino). Pagurus bestaetigt erst nach der Probezeit.
extern "C" bool verifyRollbackLater() { return true; }
namespace fws {

String prevVer;

void prefsPut(const char* k, const String& v) { Preferences p; p.begin("fwsafe", false); p.putString(k, v); p.end(); }

void boot(uint32_t) {
  Preferences p; p.begin("fwsafe", false);
  String tryV = p.getString("try", ""), pendF = p.getString("pF", "");
  prevVer = p.getString("prev", "");
  last.from = p.getString("lF", ""); last.to = p.getString("lT", ""); last.why = p.getString("lW", ""); last.t = p.getUInt("lS", 0);
  Rb nw;
  if (pendF.length() && pendF != FW_VERSION) nw = Rb{pendF, FW_VERSION, p.getString("pW", "manual"), p.getUInt("pS", 0)};
  else if (tryV.length() && tryV != FW_VERSION) nw = Rb{tryV, FW_VERSION, "boot", 0};   // Bootloader hat zurueckgeschaltet
  if (nw.has()) {                   // wir sind die vorige Version und laufen schon: gleich als gut markieren
    last = nw; prevVer = "";
    esp_ota_mark_app_valid_cancel_rollback();
    p.putString("lF", last.from); p.putString("lT", last.to); p.putString("lW", last.why); p.putUInt("lS", last.t);
    p.putString("prev", ""); p.putString("try", "");
  }
  if (pendF.length()) { p.remove("pF"); p.remove("pW"); p.remove("pS"); }
  p.end();
  const esp_partition_t* run = esp_ota_get_running_partition();
  esp_ota_img_states_t s;
  trial = !nw.has() && run && esp_ota_get_state_partition(run, &s) == ESP_OK && s == ESP_OTA_IMG_PENDING_VERIFY;
  if (trial && !prevVer.length()) prevVer = "?";
}

void confirm(const char* how) {
  esp_ota_mark_app_valid_cancel_rollback();
  trial = false; healthySince = 0;
  prefsPut("try", "");
  say("Update: %s bestaetigt (%s)", FW_VERSION, how);
}

bool canRollback() { return prevVer.length() && Update.canRollBack(); }
String prevVersion() { return prevVer; }
bool rejected(const String& v) { return v.length() && last.has() && last.from == v; }

bool rollbackPrepare(const char* why, String& err) {
  if (!canRollback()) { err = "Keine vorige Version vorhanden"; return false; }
  Preferences p; p.begin("fwsafe", false);
  p.putString("pF", FW_VERSION); p.putString("pW", why); p.putUInt("pS", epochNow()); p.end();
  if (!Update.rollBack()) {
    Preferences q; q.begin("fwsafe", false); q.remove("pF"); q.remove("pW"); q.remove("pS"); q.end();
    err = "Umschalten auf die vorige Partition fehlgeschlagen"; return false;
  }
  rbRequested = true;
  say("Update: zurueck auf %s (%s)", prevVer.c_str(), why);
  return true;
}

bool loop(bool healthy) {
  if (!trial || rbRequested) return false;
  uint32_t now = millis();
#ifdef FWS_TEST_SICK
  healthy = false;
#endif
#ifdef FWS_TEST_CRASH_MS
  if (now > FWS_TEST_CRASH_MS) *(volatile uint32_t*)0 = 0;
#endif
  if (healthy) {
    if (!healthySince) healthySince = now | 1;
    if (now > FWS_MIN_UP_MS && now - healthySince >= FWS_HEALTH_MS) { confirm("gesund"); return false; }
  } else healthySince = 0;
  if (now > FWS_TRIAL_MS) {
    String e;
    if (rollbackPrepare("timeout", e)) return true;
    confirm("Probezeit abgelaufen, kein Rueckweg moeglich");
  }
  return false;
}

bool confirmNow() { if (!trial) return false; confirm("von Hand"); return true; }

// Gewollter Neustart in der Probezeit (Einstellungen, Neustart-Knopf): sonst schaltet der Bootloader zurueck.
// Nur bestaetigen, wenn das Geraet gerade gesund ist – ein Neustart wegen Stoerung soll zurueckfuehren.
void onReboot(bool healthy) { if (trial && !rbRequested && healthy) confirm("Neustart"); }

// Nach Update.end(true), vor dem Neustart
void installed(const String& newVer) {
  Preferences p; p.begin("fwsafe", false);
  p.putString("prev", FW_VERSION); p.putString("try", newVer);
  p.remove("lF"); p.remove("lT"); p.remove("lW"); p.remove("lS");
  p.end();
  last = Rb();
}

void status(JsonObject o) {
  o["trial"] = trial;
  if (trial) o["trial_left"] = millis() < FWS_TRIAL_MS ? (FWS_TRIAL_MS - millis()) / 1000 : 0;
  if (prevVer.length()) o["prev"] = prevVer; else o["prev"] = nullptr;
  o["possible"] = canRollback();
  if (last.has()) rbTo(o["last"].to<JsonObject>(), last);
}

void details(JsonObject o) {
  status(o);
  const esp_partition_t* run = esp_ota_get_running_partition();
  if (run) o["running"] = run->label;
  const esp_partition_t* nx = esp_ota_get_next_update_partition(nullptr);
  if (nx) o["other"] = nx->label;
}
#endif

}  // namespace fws
