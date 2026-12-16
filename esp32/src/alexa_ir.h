// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Lokale Alexa-Steuerung fuer den IR-Sender (DEV_IR): Hue-Bridge-Emulation (API v1) auf Port 80, wie auf den Shellys.
// Als Lampen erscheinen IR-Schalter (Typ "switch") und das Licht von Deckenventilatoren (Typ "fan" mit Licht-Code).
// Name: gibt es nur ein Geraet, der Geraetename (Sys.SetConfig device.name), sonst der Eintragsname
// (Ventilatorlicht: "<Name> Licht"). Ein/Aus per Alexa.SetConfig {"mode":"hue"|"off"}.
#pragma once
#include <WiFiUdp.h>

WiFiUDP axUdp;
bool axUdpUp = false;
IPAddress axIp;
String axMode = "off";
struct { uint32_t search = 0, answered = 0, setup = 0, control = 0; String st, from, last; uint32_t lastMs = 0; } axDiag;
static void axNote(const String& what) { axDiag.last = what; axDiag.lastMs = millis(); }

void axLoadCfg() { prefs.begin("pagurus-ax", true); axMode = prefs.getString("mode", "off"); prefs.end(); }
void axSaveCfg() { prefs.begin("pagurus-ax", false); prefs.putString("mode", axMode); prefs.end(); }

// ---- Geraeteliste: Lampe key+1, key = id*2 (Schalter) bzw. id*2+1 (Ventilatorlicht) ----
struct AxDev { int key; IrEntry* e; bool fanLight; };
static std::vector<AxDev> axList() {
  std::vector<AxDev> v;
  for (auto& e : irList) {
    if (e.type == "switch") v.push_back({e.id * 2, &e, false});
    else if (e.type == "fan" && fanHasLight(e)) v.push_back({e.id * 2 + 1, &e, true});
  }
  return v;
}
static String axName(const std::vector<AxDev>& v, const AxDev& d) {
  if (v.size() == 1 && cfg.name.length()) return cfg.name;
  String n = d.e->name.length() ? d.e->name : String(d.fanLight ? "Ventilator " : "Schalter ") + d.e->id;
  return d.fanLight ? n + " Licht" : n;
}
static bool axOn(const AxDev& d) { return d.fanLight ? d.e->light != 0 : d.e->state == 1; }
// Ventilatorlicht nur mit Umschalt-Code und ohne Empfaenger: der angenommene Zustand stimmt nach Bedienung mit der
// Original-Fernbedienung nicht mehr – deshalb bei jedem Alexa-Befehl umschalten (jeder Befehl bewirkt etwas).
static String axSet(AxDev& d, bool on) {
  String e;
  if (d.fanLight && !fanLightKnown(*d.e)) {
    e = irSend(fanCode(*d.e, "light"));
    if (!e.length()) { d.e->light = on; d.e->src = "alexa"; }
  } else e = d.fanLight ? fanLight(*d.e, on ? 1 : 0, "alexa") : irSwitch(*d.e, on, "alexa");
  mqDirty = wsDirty = true;
  return e;
}

static String axMacColon() {
  String r;
  for (int i = 0; i < 12; i += 2) { if (i) r += ':'; r += mac.substring(i, i + 2); }
  r.toLowerCase(); return r;
}
static String axHueUuid() { String m = mac; m.toLowerCase(); return "f6543a06-da50-11ba-8d8f-" + m; }
static String axHueBid() { return mac.substring(0, 6) + "FFFE" + mac.substring(6); }

// ======================= Hue =======================
static void hueLight(JsonObject o, const std::vector<AxDev>& v, const AxDev& d) {
  JsonObject st = o["state"].to<JsonObject>();
  st["on"] = axOn(d); st["alert"] = "none"; st["mode"] = "homeautomation"; st["reachable"] = true;
  o["type"] = "On/Off light";
  o["name"] = axName(v, d).substring(0, 32);
  o["modelid"] = "LOM001"; o["manufacturername"] = "Philips"; o["productname"] = "Hue Smart plug";
  char u[8]; snprintf(u, sizeof u, "-%02x", (d.key + 1) & 0xFF);
  o["uniqueid"] = axMacColon() + ":00:11" + u;
  o["swversion"] = "1.46.13_r26312";
}
static void hueLights(JsonObject o, const std::vector<AxDev>& v) { for (auto& d : v) hueLight(o[String(d.key + 1)].to<JsonObject>(), v, d); }

static void hueConfig(JsonObject o) {
  o["name"] = "Pagurus"; o["bridgeid"] = axHueBid(); o["mac"] = axMacColon();
  o["ipaddress"] = WiFi.localIP().toString(); o["netmask"] = WiFi.subnetMask().toString(); o["gateway"] = WiFi.gatewayIP().toString();
  o["dhcp"] = true; o["modelid"] = "BSB002"; o["swversion"] = "1941132080"; o["apiversion"] = "1.17.0";
  o["datastoreversion"] = "98"; o["linkbutton"] = false; o["portalservices"] = false; o["zigbeechannel"] = 15;
  o["factorynew"] = false; o["replacesbridgeid"] = nullptr; o["starterkitid"] = "";
}

static void hueSend(const JsonDocument& d) { String b; serializeJson(d, b); server.send(200, "application/json", b); }
static void hueErr(int type, const String& addr, const String& desc) {
  JsonDocument d; JsonObject e = d.add<JsonObject>()["error"].to<JsonObject>();
  e["type"] = type; e["address"] = addr; e["description"] = desc;
  hueSend(d);
}

static void hueState(AxDev& d) {
  axDiag.control++; axNote("Lampe " + String(d.key + 1) + " schalten von " + server.client().remoteIP().toString());
  JsonDocument req, res;
  String pre = "/lights/" + String(d.key + 1) + "/state";
  if (deserializeJson(req, server.arg("plain")) || !req.is<JsonObject>()) { hueErr(2, pre, "body contains invalid json"); return; }
  res.to<JsonArray>();
  if (req["on"].is<bool>()) {
    bool on = req["on"];
    String e = axSet(d, on);
    if (e.length()) axNote("IR-Fehler: " + e);
    res.add<JsonObject>()["success"][pre + "/on"] = on;
  }
  if (req["bri"].is<int>()) res.add<JsonObject>()["success"][pre + "/bri"] = req["bri"].as<int>();   // nicht dimmbar: nur bestaetigen
  hueSend(res);
}

static const char HUE_DESC[] PROGMEM =
  "<?xml version=\"1.0\"?><root xmlns=\"urn:schemas-upnp-org:device-1-0\"><specVersion><major>1</major><minor>0</minor></specVersion>"
  "<URLBase>http://%IP%:80/</URLBase><device><deviceType>urn:schemas-upnp-org:device:Basic:1</deviceType>"
  "<friendlyName>Pagurus (%IP%)</friendlyName><manufacturer>Royal Philips Electronics</manufacturer>"
  "<manufacturerURL>http://www.philips.com</manufacturerURL><modelDescription>Philips hue Personal Wireless Lighting</modelDescription>"
  "<modelName>Philips hue bridge 2012</modelName><modelNumber>929000226503</modelNumber><serialNumber>%SN%</serialNumber>"
  "<UDN>uuid:%UUID%</UDN></device></root>";

// Aus onNotFound: true = beantwortet
bool alexaHttp() {
  if (axMode != "hue") return false;
  String u = server.uri();
  if (u == "/description.xml") {
    axDiag.setup++; axNote("description.xml von " + server.client().remoteIP().toString());
    String x = FPSTR(HUE_DESC), m = mac; m.toLowerCase();
    x.replace("%IP%", WiFi.localIP().toString()); x.replace("%SN%", m); x.replace("%UUID%", axHueUuid());
    server.send(200, "text/xml", x);
    return true;
  }
  if (u != "/api" && !u.startsWith("/api/")) return false;
  while (u.endsWith("/")) u.remove(u.length() - 1);
  if (u == "/api") { JsonDocument d; d.add<JsonObject>()["success"]["username"] = mac; hueSend(d); return true; }
  String rest = u.substring(5);
  int sl = rest.indexOf('/');
  String path = sl < 0 ? "" : rest.substring(sl + 1);
  std::vector<AxDev> v = axList();
  JsonDocument d;
  if (path == "") {
    hueLights(d["lights"].to<JsonObject>(), v); d["groups"].to<JsonObject>();
    hueConfig(d["config"].to<JsonObject>());
    d["schedules"].to<JsonObject>(); d["scenes"].to<JsonObject>(); d["rules"].to<JsonObject>();
    d["sensors"].to<JsonObject>(); d["resourcelinks"].to<JsonObject>();
  } else if (path == "lights") hueLights(d.to<JsonObject>(), v);
  else if (path == "config") hueConfig(d.to<JsonObject>());
  else if (path.startsWith("lights/")) {
    String sub = path.substring(7);
    int sl2 = sub.indexOf('/');
    int key = sub.substring(0, sl2 < 0 ? sub.length() : sl2).toInt() - 1;
    AxDev* x = nullptr;
    for (auto& a : v) if (a.key == key) x = &a;
    if (!x) { hueErr(3, "/lights/" + sub, "resource, /lights/" + sub + ", not available"); return true; }
    if (sl2 >= 0 && sub.substring(sl2 + 1) == "state") {
      if (server.method() == HTTP_PUT || server.method() == HTTP_POST) { hueState(*x); return true; }
      hueErr(4, "/" + path, "method not available"); return true;
    }
    hueLight(d.to<JsonObject>(), v, *x);
  } else d.to<JsonObject>();
  hueSend(d);
  return true;
}

// ======================= SSDP =======================
static void axSend(const String& r) {
  axUdp.beginPacket(axUdp.remoteIP(), axUdp.remotePort());
  axUdp.write((const uint8_t*)r.c_str(), r.length());
  axUdp.endPacket();
}

static void hueAnswer() {
  String head = F("HTTP/1.1 200 OK\r\nHOST: 239.255.255.250:1900\r\nCACHE-CONTROL: max-age=100\r\nEXT:\r\nLOCATION: http://");
  head += WiFi.localIP().toString();
  head += F(":80/description.xml\r\nSERVER: Linux/3.14.0 UPnP/1.0 IpBridge/1.24.0\r\nhue-bridgeid: ");
  head += axHueBid(); head += "\r\n";
  String uu = axHueUuid();
  axSend(head + "ST: upnp:rootdevice\r\nUSN: uuid:" + uu + "::upnp:rootdevice\r\n\r\n");
  axSend(head + "ST: uuid:" + uu + "\r\nUSN: uuid:" + uu + "\r\n\r\n");
  axSend(head + "ST: urn:schemas-upnp-org:device:basic:1\r\nUSN: uuid:" + uu + "\r\n\r\n");
}

static void axSsdp() {
  int len = axUdp.parsePacket();
  if (len <= 0) return;
  char b[512];
  int n = axUdp.read(b, sizeof b - 1);
  if (n <= 0) return;
  b[n] = 0;
  String p(b); p.toLowerCase();
  if (p.indexOf("m-search") < 0) return;
  axDiag.search++;
  int k = p.indexOf("st:");
  while (k > 0 && p[k - 1] != '\n') k = p.indexOf("st:", k + 1);   // Kopfzeile "ST:", nicht "HOST:"
  int e = k < 0 ? -1 : p.indexOf('\r', k);
  String st = k < 0 ? "" : p.substring(k + 3, e < 0 ? p.length() : e); st.trim();
  axDiag.st = st; axDiag.from = axUdp.remoteIP().toString() + ":" + String(axUdp.remotePort());
  bool any = st.indexOf("rootdevice") >= 0 || st.indexOf("ssdp:all") >= 0 || st.indexOf("ssdpsearch:all") >= 0;
  if (any || st.indexOf(":device:basic:1") >= 0) {
    delay(random(5, 40)); hueAnswer();
    axDiag.answered++; axNote("Suche beantwortet: " + st + " an " + axDiag.from);
  }
}

void alexaLoop() {
  bool want = axMode == "hue" && WiFi.status() == WL_CONNECTED && !apActive && !axList().empty();
  if (!want || axIp != WiFi.localIP()) {
    if (axUdpUp) { axUdp.stop(); axUdpUp = false; }
    if (!want) return;
  }
  if (!axUdpUp) {
    axIp = WiFi.localIP();
#ifdef ESP8266
    axUdpUp = axUdp.beginMulticast(axIp, IPAddress(239, 255, 255, 250), 1900);
#else
    axUdpUp = axUdp.beginMulticast(IPAddress(239, 255, 255, 250), 1900);
#endif
    if (!axUdpUp) return;
  }
  axSsdp();
}

// ======================= RPC =======================
void alexaStatus(JsonObject o) {
  o["mode"] = axMode; o["active"] = axUdpUp;
  JsonArray md = o["modes"].to<JsonArray>(); md.add("off"); md.add("hue");
  std::vector<AxDev> v = axList();
  JsonArray a = o["devices"].to<JsonArray>();
  for (auto& d : v) { JsonObject x = a.add<JsonObject>(); x["name"] = axName(v, d); x["light"] = d.key + 1; x["output"] = axOn(d); }
  if (axUdpUp) o["ip"] = axIp.toString();
  JsonObject g = o["diag"].to<JsonObject>();
  g["searches"] = axDiag.search; g["answered"] = axDiag.answered; g["setup_fetched"] = axDiag.setup; g["controls"] = axDiag.control;
  if (axDiag.st.length()) { g["last_st"] = axDiag.st; g["last_from"] = axDiag.from; }
  if (axDiag.last.length()) { g["last"] = axDiag.last; g["last_ago"] = (millis() - axDiag.lastMs) / 1000; }
}

bool alexaRpc(const String& m, JsonVariantConst p, JsonObject o, String& e) {
  if (m == "alexa.getstatus") { alexaStatus(o); return true; }
  if (m == "alexa.getconfig") { o["mode"] = axMode; return true; }
  if (m == "alexa.setconfig") {
    String md = jstr(p["config"]["mode"], "");
    if (md != "off" && md != "hue") { e = "mode: off oder hue"; return true; }
    axMode = md; axSaveCfg();
    o["restart_required"] = false; return true;
  }
  return false;
}
