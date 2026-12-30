# Vor dem Bauen: Weboberflaechen aus src/webui*.h gepackt nach src/webui*_gz.h (PlatformIO extra_script)
#   webui.h -> webui_gz.h (Klima), webui_disp.h -> webui_disp_gz.h (Heizungsanzeige),
#   webui_ir.h -> webui_ir_gz.h (IR-Sender), webui_tuya.h -> webui_tuya_gz.h (Tuya-BLE-Gateway),
#   webui_ble.h -> webui_ble_gz.h (Bluetooth-Bruecke),
#   webui_bwwp.h -> webui_bwwp_gz.h (Brauchwasser-Waermepumpe), webui_gast.h -> webui_gast_gz.h (Gaesteanzeige),
#   webui_tuer.h -> webui_tuer_gz.h (Tuerspion), webui_musik.h -> webui_musik_gz.h (Musik-Fernbedienung), webui_wetter.h -> webui_wetter_gz.h (Wetterstation), webui_sprech.h -> webui_sprech_gz.h (Sprechstelle),
#   webui_sat.h -> webui_sat_gz.h (Sprach-Satellit)
import gzip, pathlib, re
Import("env")  # noqa: F821
src = pathlib.Path(env.subst("$PROJECT_DIR")) / "src"  # noqa: F821
for name in ("webui", "webui_disp", "webui_ir", "webui_tuya", "webui_ble", "webui_bwwp", "webui_gast", "webui_tuer", "webui_musik", "webui_wetter", "webui_sprech", "webui_sat"):
    f = src / f"{name}.h"
    if not f.exists():
        continue
    html = re.search(r'R"HTML\((.*)\)HTML"', f.read_text(encoding="utf-8"), re.S).group(1).encode()
    gz = gzip.compress(html, 9, mtime=0)
    rows = ",".join(f"0x{b:02x}" for b in gz)
    (src / f"{name}_gz.h").write_text(f"// automatisch erzeugt aus {name}.h – nicht bearbeiten\n#pragma once\n#include <Arduino.h>\n"
                                      f"const uint8_t INDEX_HTML_GZ[] PROGMEM = {{{rows}}};\nconst size_t INDEX_HTML_GZ_LEN = {len(gz)};\n")
