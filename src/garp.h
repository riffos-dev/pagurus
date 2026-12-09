// Gratuitous ARP (gemeinsam: ESP8266-Firmware src/ und esp32/ inkl. D1 mini)
//
// Der ESP8266 verpasst nach einem AP-Wechsel oder Schluesselwechsel im WLAN gern Broadcasts und beantwortet dann
// keine ARP-Anfragen mehr. Ein Router, dessen ARP-Eintrag fuer das Geraet abgelaufen ist, findet es nicht mehr:
// Antworten aus anderen Netzen (z. B. vom MQTT-Broker im 4.x-Netz) gehen verloren, waehrend Verbindungen, die das
// Geraet selbst ueber einen anderen Weg aufbaut, weiter klappen. Abhilfe wie bei Tasmota: das Geraet meldet seine
// IP/MAC jede Minute selbst (und sofort, wenn der Broker nicht antwortet). Auf dem ESP32 ohne Wirkung.
#pragma once
#ifdef ESP8266
#include <user_interface.h>
#include <lwip/netif.h>
#include <lwip/etharp.h>

inline bool garpNow() {
  for (netif* n = netif_list; n; n = n->next)
    if ((n->flags & NETIF_FLAG_LINK_UP) && (n->flags & NETIF_FLAG_UP) && n->num == STATION_IF &&
        !ip4_addr_isany_val(*netif_ip4_addr(n))) {
      etharp_gratuitous(n);
      return true;
    }
  return false;
}
#else
inline bool garpNow() { return false; }
#endif

struct Garp {
  static const uint32_t EVERY_MS = 60000;
  uint32_t at = 0, sent = 0;
  void now() { at = millis(); if (garpNow()) sent++; }
  void loop(bool up) {                       // up = mit IP im WLAN
    if (up && (!at || millis() - at >= EVERY_MS)) now();
  }
};
