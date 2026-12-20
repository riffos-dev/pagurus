// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Musik-Fernbedienung: Zeit-Hilfen (gleiche Namen wie in der Gaesteanzeige, dort in gast_data.cpp)
#include "musik.h"

bool gTimeValid() { return time(nullptr) > 1735689600; }   // nach 1.1.2025
String gHHMM(time_t t) { struct tm lt; localtime_r(&t, &lt); char b[8]; strftime(b, sizeof b, "%H:%M", &lt); return b; }
String gDatumLang(time_t t) {
  static const char* WD[] = {"Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"};
  static const char* MO[] = {"Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"};
  struct tm lt; localtime_r(&t, &lt);
  return String(WD[lt.tm_wday]) + ", " + lt.tm_mday + ". " + MO[lt.tm_mon];
}
