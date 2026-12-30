// Bad, rechter Taster (Reserve) am Shelly 2PM Gen3 "Licht Spiegel", Eingang input:1 (Taster, Ausgang detached)
//   lang  -> Zirkulation ein (aus schaltet die Logik auf dem Zirkulations-Shelly bzw. das Tablet)
//   kurz  -> brennt "Licht Bad" im Nachtmodus: auf BRI % stellen, bis das Licht ausgeht (Bewegungsmelder).
//            Sonst passiert nichts.
// Weg: Nacht-Helligkeit am Dimmer (RiffOS) kurz auf BRI, Licht aus/ein (faellt wegen der Ueberblendung nicht auf),
// nach dem Ausgehen wieder der alte Wert. Die Tageshelligkeit bleibt dabei unberuehrt. Der alte Wert liegt im KVS,
// damit er auch nach einem Stromausfall zurueckgestellt wird.
let INPUT = 1, BRI = 70, POLL_MS = 5000;
let DIMMER = "192.168.3.238", ZIRK = "192.168.3.34", KEY = "bad_nacht";
let old = null, busy = false;

function rpc(ip, method, params, cb) {
  Shelly.call("HTTP.POST", {
    url: "http://" + ip + "/rpc", timeout: 5, content_type: "application/json",
    body: JSON.stringify({ id: 1, src: "bad-taster", method: method, params: params })
  }, function (r, ec) {
    let d = null;
    if (ec === 0 && r && r.code === 200) { try { d = JSON.parse(r.body); } catch (e) { d = null; } }
    let ok = d !== null && !d.error;
    if (!ok) print(ip, method, "fehlgeschlagen");
    if (cb) cb(ok, ok ? d.result : null);
  });
}

function lightOn(n) {
  rpc(DIMMER, "Light.Set", { id: 0, on: true }, function (ok) {
    if (!ok && n > 0) lightOn(n - 1);
  });
}

// Nachtmodus-Zeitfenster des Dimmers (der Status des Dimmers meldet den Nachtmodus nicht)
function isNight(n) {
  let t = Shelly.getComponentStatus("sys").time;
  if (!t || !n.enable) return false;
  let a = n.active_between[0], b = n.active_between[1];
  return a <= b ? (t >= a && t < b) : (t >= a || t < b);
}

function boost() {
  if (busy || old !== null) return;
  busy = true;
  rpc(DIMMER, "Light.GetStatus", { id: 0 }, function (ok, s) {
    if (!ok || !s || !s.output || s.brightness >= BRI) { busy = false; return; }
    rpc(DIMMER, "Light.GetConfig", { id: 0 }, function (ok, c) {
      let b = ok && c && c.night_mode ? c.night_mode.brightness : 0;
      if (!b || b >= BRI || !isNight(c.night_mode)) { busy = false; return; }
      Shelly.call("KVS.Set", { key: KEY, value: b }, function (r, ec) {
        if (ec !== 0) { busy = false; return; }
        old = b;
        rpc(DIMMER, "Light.SetConfig", { id: 0, config: { night_mode: { brightness: BRI } } }, function (ok) {
          if (!ok) { busy = false; return; }          // zurueckstellen uebernimmt poll()
          rpc(DIMMER, "Light.Set", { id: 0, on: false }, function () {
            lightOn(3);
            Timer.set(3000, false, function () { busy = false; });
          });
        });
      });
    });
  });
}

function poll() {
  if (old === null || busy) return;
  busy = true;
  rpc(DIMMER, "Light.GetStatus", { id: 0 }, function (ok, s) {
    if (!ok || !s || s.output) { busy = false; return; }
    rpc(DIMMER, "Light.SetConfig", { id: 0, config: { night_mode: { brightness: old } } }, function (ok) {
      if (ok) { old = null; Shelly.call("KVS.Delete", { key: KEY }); }
      busy = false;
    });
  });
}

Shelly.addEventHandler(function (e) {
  if (e.component !== "input:" + INPUT || !e.info) return;
  if (e.info.event === "long_push") rpc(ZIRK, "Switch.Set", { id: 0, on: true });
  else if (e.info.event === "single_push") boost();
});
Shelly.call("KVS.Get", { key: KEY }, function (r, ec) { if (ec === 0 && r) old = r.value; });
Timer.set(POLL_MS, true, poll);
