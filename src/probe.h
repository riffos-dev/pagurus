// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Probezeit nach Firmware-Updates und Zurueckrollen (ab 1.35.0) – gemeinsam fuer die Shelly-Firmware (src/main.cpp)
// und die ESP32-Firmware (esp32/src/main.cpp, auch D1 mini).
//
// Jede Firmware merkt sich die zuletzt gelaufene Version ("last"). Startet eine hoehere Version, beginnt die
// Probezeit: innerhalb von 10 min muss das Geraet 2 min am Stueck WLAN und – falls eingerichtet – MQTT haben.
// Schafft es das nicht oder startet es in der Probezeit dreimal neu, rollt es auf die vorige Version zurueck:
//   ESP32:   auf den anderen App-Slot, dort liegt die vorige Version noch. Bestaetigt wird die neue Firmware erst
//            nach bestandener Probezeit (verifyRollbackLater) – stuerzt sie vorher ab, rollt der Bootloader selbst
//            zurueck.
//   ESP8266: kein zweiter Slot – die vorige Version wird aus ihrem Release-Stand geladen
//            (…/riffos-dev/pagurus/<Version>/update.json, SHA-256 geprueft), sobald WLAN da ist.
// Startet eine niedrigere Version als "last", wurde zurueckgerollt (Probezeit, Bootloader oder von Hand); die
// verworfene Version wird fuer automatische Updates gesperrt ("block"), bis eine noch neuere erscheint.
//
// Die Firmware liefert: String probeRead(), void probeWrite(const String&) (Speicher) und
// String probeInstall(const String& jsonUrl) (Version aus deren update.json laden; "" = OK, Neustart folgt).
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#ifndef ESP8266
#include <Update.h>
#include <esp_ota_ops.h>
#endif

String probeRead();
void probeWrite(const String& s);
String probeInstall(const String& jsonUrl);

// update.json eines Release-Stands: …/main/update.json -> …/<ver>/update.json (GitHub-Tag = Version)
inline String probeJsonUrl(const String& updUrl, const String& ver) {
  int i = updUrl.indexOf("/main/");
  if (i < 0 || !ver.length()) return "";
  return updUrl.substring(0, i) + "/" + ver + updUrl.substring(i + 5);
}

inline int probeVerCmp(const String& a, const String& b) {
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

// Testbuilds: -DPROBE_MAX_MS=… (kuerzer), -DPROBE_TEST_SICK (nie gesund), -DPROBE_TEST_HEALTHY (immer gesund),
// -DPROBE_TEST_CRASH (Absturz in der Probezeit)
#ifndef PROBE_MAX_MS
#define PROBE_MAX_MS 600000
#endif
#ifndef PROBE_LOG                 // Ausgabe auf der seriellen Schnittstelle, falls die Firmware eine hat
#define PROBE_LOG(...) do {} while (0)
#endif

struct Probe {
  static const uint32_t OK_MS = 120000;       // so lange am Stueck gesund -> bestanden
  static const uint32_t MAX_MS = PROBE_MAX_MS; // spaetestens dann zurueckrollen
  static const uint32_t RETRY_MS = 300000;    // ESP8266: Laden der vorigen Version erneut versuchen
  static const uint8_t MAX_BOOTS = 3;         // so viele Neustarts in der Probezeit -> zurueckrollen

  // Gespeicherter Stand
  String last;      // zuletzt gelaufene Version
  String st;        // "" | probe | ok | rollback (Zurueckrollen laeuft) | rolled_back | failed
  String from, to;  // probe/ok: vorige -> diese Version; rolled_back: verworfene -> jetzige (ESP32: from = anderer Slot)
  String url;       // update.json der vorigen Version (Laden beim Zurueckrollen)
  String why;       // Grund des Zurueckrollens
  String block;     // fuer automatische Updates gesperrte Version
  uint8_t boots = 0;
  bool man = false; // von Hand zurueckgerollt

  // Laufzeit
  bool active = false;       // Probezeit laeuft
  bool want = false;         // zurueckrollen, sobald moeglich
  bool crashes = false;      // mehrere Abstuerze in Folge (ESP8266: abgesicherter Start)
  uint32_t healthySince = 0, retryAt = 0;
  String err;                // letzter Fehler beim Zurueckrollen
  String updUrl;             // aktuelle Update-URL (Release-Stand anderer Versionen ableiten)

  void load() {
    JsonDocument d;
    if (deserializeJson(d, probeRead())) return;
    last = d["last"] | ""; st = d["st"] | ""; from = d["from"] | ""; to = d["to"] | "";
    url = d["url"] | ""; why = d["why"] | ""; block = d["block"] | "";
    boots = d["boots"] | 0; man = d["man"] | false;
  }
  void save() {
    JsonDocument d;
    d["last"] = last; d["st"] = st; d["from"] = from; d["to"] = to; d["url"] = url;
    d["why"] = why; d["block"] = block; d["boots"] = boots; d["man"] = man;
    String s; serializeJson(d, s);
    probeWrite(s);
  }

#ifndef ESP8266
  static esp_ota_img_states_t slotState() {
    esp_ota_img_states_t s = ESP_OTA_IMG_UNDEFINED;
    const esp_partition_t* run = esp_ota_get_running_partition();
    if (!run || esp_ota_get_state_partition(run, &s) != ESP_OK) return ESP_OTA_IMG_UNDEFINED;
    return s;
  }
  static void confirm() { esp_ota_mark_app_valid_cancel_rollback(); }
#else
  static void confirm() {}
#endif

  // Frueh in setup(), nach dem Laden der Einstellungen. crashLoop = abgesicherter Start (ESP8266, Abstuerze in Folge)
  void begin(const char* cur, const String& uUrl, bool crashLoop = false) {
    updUrl = uUrl;
    load();
    String ver = cur;
    bool otaNew = false;
#ifndef ESP8266
    esp_ota_img_states_t s = slotState();
    otaNew = s == ESP_OTA_IMG_PENDING_VERIFY || s == ESP_OTA_IMG_NEW;
#endif
    if (st == "rolled_back" && last.length() && last == ver) {
      // nach eigenem Zurueckrollen angekommen (Stand schon hinterlegt)
      if (!to.length()) { to = ver; save(); }
    } else if (!last.length()) {
      // Erster Start mit Probezeit: vorige Version unbekannt. ESP32 nach OTA trotzdem pruefen (anderer Slot).
      last = ver;
      if (otaNew) { st = "probe"; from = ""; to = ver; url = ""; why = ""; boots = 0; man = false; }
      save();
    } else if (probeVerCmp(ver, last) > 0) {
      // Neue Version: Probezeit beginnt
      from = last; to = ver; url = probeJsonUrl(updUrl, last); st = "probe"; why = ""; boots = 0; man = false;
      last = ver;
      save();
    } else if (probeVerCmp(ver, last) < 0) {
      // Aeltere Version laeuft, ohne dass sie hinterlegt war: Bootloader nach Absturz in der Probezeit
      // oder aeltere Firmware von Hand aufgespielt
      why = st == "probe" ? "Neustart in der Probezeit (Bootloader)" : "Ältere Version aufgespielt";
      man = st != "probe";
      from = last; to = ver; st = "rolled_back"; block = last; last = ver; boots = 0;
      save();
    }
    PROBE_LOG("Probezeit: %s %s -> %s %s (letzte %s)\n", st.c_str(), from.c_str(), to.c_str(), why.c_str(), last.c_str());
    if (st == "probe" && to == ver) {
      active = true;
      boots++;
      save();
      if (boots > MAX_BOOTS) fail("Neustarts in der Probezeit");
      if (crashLoop) { crashes = true; fail("Abstürze in Folge"); }
    } else if (st == "rollback" && last == ver) {
      want = true;       // Zurueckrollen war angefangen (Neustart dazwischen) – weiter versuchen
      crashes = crashLoop;
    }
#ifndef ESP8266
    if (!active && otaNew) confirm();   // z. B. nach eigenem Zurueckrollen: sonst wechselt der Bootloader wieder
#endif
  }

  void fail(const char* reason) {
    if (!active || want) return;
    why = reason; want = true;
    PROBE_LOG("Probezeit nicht bestanden: %s – zurueckrollen\n", reason);
  }

  // In loop(): staUp = WLAN mit IP, mqOk = MQTT verbunden oder nicht eingerichtet
  void loop(bool staUp, bool mqOk) {
    if (manPending) {
      manPending = false;
      String e = manual(manVer, manUrl, staUp);
      if (e.length()) err = e;
    }
#ifdef PROBE_TEST_SICK
    mqOk = false;
#endif
#ifdef PROBE_TEST_HEALTHY
    staUp = mqOk = true;
#endif
#ifdef PROBE_TEST_CRASH
    if (active && !want && millis() > 8000) { volatile uint32_t* z = nullptr; *z = 1; }
#endif
    if (active && !want) {
      if (staUp && mqOk) {
        if (!healthySince) healthySince = millis() | 1;
        if (millis() - healthySince >= OK_MS) pass();
      } else healthySince = 0;
      if (active && millis() > MAX_MS) fail(!staUp ? "kein WLAN" : "kein MQTT");
    }
    if (!want || (retryAt && (int32_t)(millis() - retryAt) < 0)) return;
#ifdef ESP8266
    if (!staUp) return;                   // Laden braucht WLAN
#endif
    retryAt = millis() + RETRY_MS;
    if (st != "rollback") { st = "rollback"; save(); }   // ueberlebt Neustarts
    String e = rollbackTo("", "", staUp);
    if (e.length()) {
      err = e;
      if (e.startsWith("Release-Stand")) giveUp();
    }
  }

  void pass() {
    if (!active) return;
    active = false;
    st = "ok"; boots = 0;
    if (block == to) block = "";
    save();
    confirm();
    PROBE_LOG("Probezeit bestanden (%s)\n", to.c_str());
  }

  // Absichtlicher Neustart in der Probezeit (Einstellungen, Reboot-Befehl): mit WLAN gilt die Firmware als gut,
  // sonst wuerde der ESP32-Bootloader beim Neustart zurueckrollen.
  void beforeRestart(bool staUp) { if (active && !want && staUp) pass(); }

  // Automatische Updates: diese Version nicht installieren
  bool blocked(const String& ver) const { return ver.length() && ver == block; }

  // Zurueckrollen. ver leer = auf die vorige Version (from); jsonUrl = update.json dieser Version (sonst abgeleitet).
  // ESP32 wechselt fuer die vorige Version in den anderen Slot, sonst wird geladen. Gibt Fehlertext zurueck;
  // bei Erfolg startet das Geraet neu (ESP32 sofort, ESP8266 nach dem Laden).
  String rollbackTo(const String& ver, const String& jsonUrl, bool staUp) {
    String target = ver.length() ? ver : from;
    bool prev = !ver.length() || ver == from;
    String src = jsonUrl;
    if (!src.length()) src = prev ? url : probeJsonUrl(updUrl, ver);
    if (!src.length() && target.length()) src = probeJsonUrl(updUrl, target);
    PROBE_LOG("Zurueckrollen auf %s (%s)\n", target.length() ? target.c_str() : "?", src.length() ? src.c_str() : "Slot");
#ifndef ESP8266
    if (prev && Update.canRollBack()) {
      mark(target);
      if (slotState() == ESP_OTA_IMG_PENDING_VERIFY) esp_ota_mark_app_invalid_rollback_and_reboot();  // nur bei Fehler zurueck
      if (Update.rollBack()) { delay(200); ESP.restart(); }
      load();                              // Wechsel fehlgeschlagen: Stand wiederherstellen
      if (!src.length()) return "Slot-Wechsel fehlgeschlagen";
    }
#endif
    if (!src.length()) return "Release-Stand der Version unbekannt";
    if (!staUp) return "kein WLAN";
    String e = probeInstall(src);
    if (e.length()) return e;
    mark(target);
    return "";
  }

  // Von Hand (Pagurus.Rollback / Cloud): pruefen und vormerken, ausgefuehrt in loop() (Laden dauert). ver leer = vorige Version
  bool manPending = false;
  String manVer, manUrl;
  String request(const String& ver, const String& jsonUrl) {
    if (want || manPending) return "Zurückrollen läuft schon";
    if (!ver.length() && st == "rolled_back") return "Schon zurückgerollt – Version angeben";
#ifdef ESP8266
    if (!ver.length() && !from.length()) return "Vorige Version unbekannt – Version angeben";
#endif
    if (ver.length() && probeVerCmp(ver, last) == 0) return "Diese Version läuft schon";
    manVer = ver; manUrl = jsonUrl; manPending = true; err = "";
    return "";
  }
  String manual(const String& ver, const String& jsonUrl, bool staUp) {
    String w = why; bool m = man;
    why = "von Hand"; man = true;
    String e = rollbackTo(ver, jsonUrl, staUp);
    if (e.length()) { why = w; man = m; }
    return e;
  }

  // Vor dem Wechsel: Stand fuer die aeltere Firmware hinterlegen (Versionen ohne Probezeit lesen ihn nicht)
  void mark(const String& target) {
    block = last; from = last; to = target; st = "rolled_back"; last = target; boots = 0; active = false; want = false;
    if (!why.length()) why = "Probezeit";
    save();
  }

  // Zurueckrollen unmoeglich: Firmware behalten. ESP32: bestaetigen – ohne startbaren anderen Slot haette der
  // Bootloader nichts, wohin er wechseln koennte.
  void giveUp() {
    want = false; active = false; st = "failed"; save();
    confirm();
  }

  void status(JsonObject o) const {
    o["state"] = st.length() ? st : "none";
    if (from.length()) o["from"] = from;
    if (to.length()) o["to"] = to;
    if (why.length()) o["reason"] = why;
    if (block.length()) o["blocked"] = block;
    if (man) o["manual"] = true;
    if (active) {
      o["boots"] = boots;
      o["left_s"] = millis() < MAX_MS ? (MAX_MS - millis()) / 1000 : 0;
    }
    if (want) o["rolling_back"] = true;
    if (err.length()) o["error"] = err;
#ifndef ESP8266
    o["slot_ok"] = Update.canRollBack();
#endif
  }
};

#ifndef ESP8266
// Arduino-Kern: die neue Firmware nicht schon beim Start bestaetigen (das macht Probe::pass())
extern "C" bool verifyRollbackLater() { return true; }
#endif
