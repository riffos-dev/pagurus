// Ersatz-IP bei DHCP-Ausfall (ESP8266 + ESP32, Pagurus OS ab 1.26.0)
//
// Im DHCP-Betrieb merkt sich das Geraet die zuletzt bezogene Adresse (IP, Maske, Gateway, DNS) – gespeichert wird
// nur, wenn sie sich aendert. Ist das Geraet mit dem Access Point verbunden, bekommt aber NF_WAIT_MS lang keine
// Adresse (DHCP-Server weg, z. B. Router-Neustart oder Lease abgelaufen), nimmt es diese Adresse statisch – oder,
// falls eingestellt, eine feste Ersatz-IP. Solange die Ersatz-IP aktiv ist, fragt es jede Minute mit einem
// DHCPDISCOVER nach, ob wieder ein DHCP-Server antwortet; dann zurueck auf DHCP. Das Nachfragen kostet keine
// Verbindungsunterbrechung, nur der eigentliche Wechsel (einmal, wenige Sekunden).
//
// Das Hauptprogramm liefert nur das Speichern: nfLoadLease()/nfSaveLease() und nimmt in startSTA() nf.addr() als
// statische Adresse, wenn nf.active gesetzt ist.
//
// Ab 1.30.0: Gibt ein AP keine Adresse, liegt es oft am AP selbst (falsches VLAN, defekt) und nicht am DHCP-Server.
// Dann wird der AP 15 min gemieden und erst ein anderer AP mit gleichem Namen probiert (bis zu NF_SWITCH_MAX),
// bevor die Ersatz-IP kommt. Mit Ersatz-IP prueft das Geraet, ob es den MQTT-Server erreicht; geht das
// NF_RECHECK_MS lang nicht, haengt es vermutlich an einem AP ohne Netz: AP meiden, neu suchen (DHCP).
// Vorher blieb es mit der Ersatz-IP fuer immer an so einem AP haengen und war nirgends mehr erreichbar.
#pragma once
#include <WiFiUdp.h>

#ifndef NF_WAIT_MS
#define NF_WAIT_MS 20000UL       // so lange ohne DHCP-Antwort warten (verbunden mit dem AP)
#endif
#define NF_PROBE_MS 60000UL      // Abstand der DHCP-Nachfragen bei aktiver Ersatz-IP
#define NF_BAN_MS 900000UL       // AP ohne Adresse bzw. ohne Netz so lange meiden
#ifndef NF_DHCP_RETRY_MS
#define NF_DHCP_RETRY_MS 1800000UL   // mit Ersatz-IP spaetestens nach 30 min einen echten DHCP-Versuch machen
#endif
#define NF_BAN_N 4               // so viele APs merken
#define NF_SWITCH_MAX 2          // so viele andere APs probieren, bevor die Ersatz-IP kommt
#ifndef NF_RECHECK_MS
#define NF_RECHECK_MS 900000UL   // Ersatz-IP und Server nicht erreichbar: nach dieser Zeit neu suchen
#endif

struct NfAddr {
  uint32_t ip = 0, mask = 0, gw = 0, dns = 0;
  bool ok() const { return ip && mask && gw; }
  bool operator==(const NfAddr& o) const { return ip == o.ip && mask == o.mask && gw == o.gw && dns == o.dns; }
};

inline String nfStr(uint32_t a) { return a ? IPAddress(a).toString() : String(""); }
inline uint32_t nfParse(const String& s) { IPAddress a; return a.fromString(s) ? (uint32_t)a : 0; }

struct NetFallback {
  String mode = "last";          // last = letzte DHCP-Adresse | static = feste Ersatz-IP | off
  NfAddr fixed;                  // feste Ersatz-IP (mode static)
  NfAddr lease; String leaseSsid;// zuletzt per DHCP bezogen
  bool active = false;           // Ersatz-IP gerade in Benutzung
  volatile bool assoc = false;   // mit dem AP verbunden (unabhaengig von der IP)
  volatile uint32_t assocMs = 0;
  uint32_t probeMs = 0, xid = 0, activeSince = 0, uses = 0, retries = 0;
  bool udpOpen = false;
  WiFiUDP udp;
  volatile uint8_t curBssid[6] = {0}; // AP der laufenden Verbindung (aus dem Verbunden-Ereignis)
  volatile bool curBssidOk = false;
  uint8_t banBssid[NF_BAN_N][6] = {{0}};
  uint32_t banAt[NF_BAN_N] = {0};
  uint8_t switches = 0;          // andere APs probiert seit der letzten Adresse
  uint32_t apSwitches = 0;       // Zaehler fuer den Status
  uint32_t linkMs = 0;           // zuletzt Server erreichbar (bei aktiver Ersatz-IP)
  bool switchAp = false;         // Aufrufer: gezielt einen anderen AP waehlen (pickAp)

  // ---- APs meiden, die keine Adresse geben bzw. kein Netz haben ----
  bool banned(const uint8_t* b) const {
    for (int i = 0; i < NF_BAN_N; i++)
      if (banAt[i] && millis() - banAt[i] < NF_BAN_MS && memcmp(banBssid[i], b, 6) == 0) return true;
    return false;
  }
  bool hasBan() const {
    for (int i = 0; i < NF_BAN_N; i++) if (banAt[i] && millis() - banAt[i] < NF_BAN_MS) return true;
    return false;
  }
  void banCurrent() {
    if (!curBssidOk) return;
    uint8_t b[6]; for (int i = 0; i < 6; i++) b[i] = curBssid[i];
    uint32_t now = millis();
    int slot = -1;
    for (int i = 0; i < NF_BAN_N && slot < 0; i++) if (banAt[i] && memcmp(banBssid[i], b, 6) == 0) slot = i;  // Zeit erneuern
    for (int i = 0; i < NF_BAN_N && slot < 0; i++) if (!banAt[i] || now - banAt[i] >= NF_BAN_MS) slot = i;     // frei
    if (slot < 0) { slot = 0; for (int i = 1; i < NF_BAN_N; i++) if (now - banAt[i] > now - banAt[slot]) slot = i; }  // aeltester
    memcpy(banBssid[slot], b, 6); banAt[slot] = now | 1;           // 0 = frei
  }
  // Staerksten AP mit diesem Namen suchen, gemiedene auslassen (blockiert ca. 2 s). false = keiner gefunden.
  bool pickAp(const String& ssid, uint8_t* bssid, int32_t& chan) {
    int n = WiFi.scanNetworks(false, false);
    if (n < 0) { delay(200); n = WiFi.scanNetworks(false, false); }   // ESP32: direkt nach disconnect() evtl. noch belegt
    int best = -1; int32_t br = -1000;
    for (int i = 0; i < n; i++)
      if (WiFi.SSID(i) == ssid && !banned(WiFi.BSSID(i)) && WiFi.RSSI(i) > br) { best = i; br = WiFi.RSSI(i); }
    if (best >= 0) { memcpy(bssid, WiFi.BSSID(best), 6); chan = WiFi.channel(best); }
    WiFi.scanDelete();
    return best >= 0;
  }
  // Aufrufer fragt nach dem Neuverbinden-Signal von loop(), ob gezielt gewaehlt werden soll
  bool takeSwitch() { bool s = switchAp || hasBan(); switchAp = false; return s; }

  // Adresse, die als Ersatz genommen wird (ungueltig = keine Ersatz-IP moeglich)
  NfAddr addr(const String& ssid) const {
    if (mode == "static" && fixed.ok()) return fixed;
    if (mode == "last" && lease.ok() && leaseSsid == ssid) return lease;
    return NfAddr();
  }

  void begin() {
#ifdef ESP8266
    static WiFiEventHandler h1, h2;
    h1 = WiFi.onStationModeConnected([this](const WiFiEventStationModeConnected& e) {
      for (int i = 0; i < 6; i++) curBssid[i] = e.bssid[i];
      curBssidOk = true; assoc = true; assocMs = millis();
    });
    h2 = WiFi.onStationModeDisconnected([this](const WiFiEventStationModeDisconnected&) { assoc = false; });
#else
    WiFi.onEvent([this](WiFiEvent_t, WiFiEventInfo_t info) {
      for (int i = 0; i < 6; i++) curBssid[i] = info.wifi_sta_connected.bssid[i];
      curBssidOk = true; assoc = true; assocMs = millis();
    }, ARDUINO_EVENT_WIFI_STA_CONNECTED);
    WiFi.onEvent([this](WiFiEvent_t, WiFiEventInfo_t) { assoc = false; }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
#endif
  }

  void closeUdp() { if (udpOpen) { udp.stop(); udpOpen = false; } }

  // Per DHCP verbunden: Adresse merken. true = geaendert, Aufrufer speichert.
  bool noteLease(const String& ssid) {
    NfAddr a;
    a.ip = (uint32_t)WiFi.localIP(); a.mask = (uint32_t)WiFi.subnetMask(); a.gw = (uint32_t)WiFi.gatewayIP();
    a.dns = (uint32_t)WiFi.dnsIP(0);
    if (!a.ok() || (a == lease && leaseSsid == ssid)) return false;
    lease = a; leaseSsid = ssid;
    return true;
  }

  void sendDiscover() {
    if (!udpOpen) { udpOpen = udp.begin(68); if (!udpOpen) return; }
    uint8_t m[6]; WiFi.macAddress(m);
    xid = (uint32_t)m[3] << 24 ^ (uint32_t)m[4] << 16 ^ (uint32_t)m[5] << 8 ^ millis();
    uint8_t p[260]; memset(p, 0, sizeof(p));
    p[0] = 1; p[1] = 1; p[2] = 6;                              // BOOTREQUEST, Ethernet, 6 Byte MAC
    p[4] = xid >> 24; p[5] = xid >> 16; p[6] = xid >> 8; p[7] = xid;
    p[10] = 0x80;                                              // Broadcast-Flag: Antwort als Broadcast
    memcpy(p + 28, m, 6);
    p[236] = 99; p[237] = 130; p[238] = 83; p[239] = 99;       // Magic Cookie
    uint8_t* o = p + 240;
    *o++ = 53; *o++ = 1; *o++ = 1;                             // DHCPDISCOVER
    *o++ = 61; *o++ = 7; *o++ = 1; memcpy(o, m, 6); o += 6;    // Client-ID = MAC
    *o++ = 55; *o++ = 3; *o++ = 1; *o++ = 3; *o++ = 6;         // Maske, Router, DNS
    *o++ = 255;
    udp.beginPacket(IPAddress(255, 255, 255, 255), 67);
    udp.write(p, o - p);
    udp.endPacket();
  }

  // Antwort eines DHCP-Servers auf unsere Nachfrage?
  bool gotReply() {
    if (!udpOpen) return false;
    bool hit = false;
    int n;
    while ((n = udp.parsePacket()) > 0) {
      uint8_t p[16];
      if (n >= 240 && udp.read(p, 8) == 8 && p[0] == 2 &&
          (((uint32_t)p[4] << 24) | ((uint32_t)p[5] << 16) | ((uint32_t)p[6] << 8) | p[7]) == xid) hit = true;
    }
    return hit;
  }

  // Im loop() aufrufen. dhcp = Geraet ist auf DHCP eingestellt, up = hat eine IP, link = Server (MQTT)
  // erreichbar bzw. nicht eingerichtet.
  // true = neu verbinden (startSTA() beachtet active; takeSwitch() sagt, ob gezielt ein anderer AP gewaehlt wird).
  bool loop(bool dhcp, bool up, const String& ssid, bool link = true) {
    uint32_t now = millis();
    if (!dhcp) { if (active) { active = false; closeUdp(); } return false; }
    if (!active) {
      if (up || (switches && !hasBan())) switches = 0;   // Adresse da bzw. Sperren abgelaufen: wieder von vorn
      if (up) return false;
      if (assoc && now - assocMs > NF_WAIT_MS) {
        // Verbunden, aber keine Adresse: erst andere APs mit gleichem Namen probieren (der hier hat evtl. kein Netz)
        if (switches < NF_SWITCH_MAX && curBssidOk) {
          banCurrent(); switches++; apSwitches++; switchAp = true; assocMs = now;
          return true;
        }
        if (mode != "off" && addr(ssid).ok()) {
          active = true; activeSince = linkMs = now; uses++; switches = 0; probeMs = now - NF_PROBE_MS + 15000UL;
          return true;
        }
      }
      return false;
    }
    if (mode == "off" || !addr(ssid).ok()) { active = false; closeUdp(); return true; }
    if (!up) return false;
    if (gotReply()) { active = false; closeUdp(); return true; }   // DHCP wieder da
    if (link) linkMs = now;
    else if (now - linkMs > NF_RECHECK_MS) {
      // Ersatz-IP, aber nicht einmal der Server antwortet: haengt vermutlich an einem AP ohne Netz. Meiden, neu suchen.
      banCurrent(); apSwitches++; switchAp = true;
      active = false; closeUdp();
      return true;
    }
    if (now - probeMs > NF_PROBE_MS) { probeMs = now; sendDiscover(); }
    // Sicherheitsnetz: Kommt die Antwort auf die Nachfrage nie an (so beim Display Bad: 52 h Ersatz-IP, waehrend der
    // DHCP-Server dieselbe Adresse laengst an ein anderes Geraet vergeben hatte), spaetestens nach 30 min echt neu per
    // DHCP verbinden. Klappt das nicht, kommt die Ersatz-IP nach 20 s wieder.
    if (now - activeSince > NF_DHCP_RETRY_MS) { active = false; closeUdp(); retries++; return true; }
    return false;
  }

  void toJson(JsonObject f, bool withLast) const {
    f["mode"] = mode;
    f["ip"] = nfStr(fixed.ip); f["netmask"] = nfStr(fixed.mask); f["gw"] = nfStr(fixed.gw); f["nameserver"] = nfStr(fixed.dns);
    if (withLast && lease.ok()) {
      JsonObject l = f["last"].to<JsonObject>();
      l["ip"] = nfStr(lease.ip); l["netmask"] = nfStr(lease.mask); l["gw"] = nfStr(lease.gw); l["nameserver"] = nfStr(lease.dns);
      l["ssid"] = leaseSsid;
    }
  }

  // config.sta.fallback aus WiFi.SetConfig uebernehmen; Fehlertext oder "" bei Erfolg
  String fromJson(JsonVariantConst f) {
    if (!f.is<JsonObjectConst>()) return "";
    String m = f["mode"].is<const char*>() ? String(f["mode"].as<const char*>()) : mode;
    if (m != "last" && m != "static" && m != "off") return "fallback.mode: last, static oder off";
    NfAddr x = fixed;
    if (f["ip"].is<const char*>()) x.ip = nfParse(f["ip"].as<const char*>());
    if (f["netmask"].is<const char*>()) x.mask = nfParse(f["netmask"].as<const char*>());
    if (f["gw"].is<const char*>()) x.gw = nfParse(f["gw"].as<const char*>());
    if (f["nameserver"].is<const char*>()) x.dns = nfParse(f["nameserver"].as<const char*>());
    if (m == "static" && !x.ok()) return "Ersatz-IP: ip, netmask und gw nötig";
    mode = m; fixed = x;
    return "";
  }

  void status(JsonObject o) const {
    o["fallback"] = active;
    if (active) o["fallback_s"] = (millis() - activeSince) / 1000;
    o["fallback_uses"] = uses;
    o["fallback_retries"] = retries;            // echte DHCP-Versuche aus der Ersatz-IP heraus
    o["ap_switches"] = apSwitches;
  }
};
