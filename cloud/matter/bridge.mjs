// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
//
// Pagurus Matter-Bridge: meldet die Geraete der Pagurus Cloud als eine Matter-Bridge an (Alexa, Google Home,
// Apple Home, Home Assistant). Laeuft neben der Cloud mit Host-Netz (mDNS, IPv6) und spricht mit ihr nur ueber MQTT:
//
//   pagurus-cloud/matter/devices  (Cloud -> Bridge, retained)  {enabled, devices:[{key, type, name, room, online, ...}]}
//   pagurus-cloud/matter/cmd      (Bridge -> Cloud)            {key, on | level | pos | cover | ct | rgb | mode}
//   pagurus-cloud/matter/bridge   (Bridge -> Cloud, retained)  Zustand, QR-/Kopplungscode, verbundene Systeme
//   pagurus-cloud/matter/ctl      (Cloud -> Bridge)            {action: "pair" | "reset"}
//
// Typen: plug (Steckdose), light (Licht an/aus), dimmer (dimmbares Licht), cover (Rollladen), temp, hum (Fuehler),
// smoke (Rauchmelder, Matter „Smoke CO Alarm“ nur Rauch: {alarm, mute, test, battery}, ab Bridge 1.1.0),
// ct (Weisston-Licht: dimmer + {ct (Kelvin), kmin, kmax}) und color (Farblicht: zusaetzlich {rgb: [r,g,b]}), ab 1.2.0,
// mode (Auswahlliste, Matter „Mode Select“: {modes: [[nr, Name], …], mode}, z. B. WiZ-Effekte), ab 1.3.0.
import { Endpoint, Environment, ServerNode, VendorId } from "@matter/main";
import { BridgedDeviceBasicInformationServer } from "@matter/main/behaviors/bridged-device-basic-information";
import { OnOffServer } from "@matter/main/behaviors/on-off";
import { LevelControlServer } from "@matter/main/behaviors/level-control";
import { WindowCoveringServer } from "@matter/main/behaviors/window-covering";
import { hsvToRgb, rgbToHsv, rgbToXy, xyToRgb } from "@matter/main/behaviors/color-control";
import { OnOffPlugInUnitDevice } from "@matter/main/devices/on-off-plug-in-unit";
import { OnOffLightDevice } from "@matter/main/devices/on-off-light";
import { DimmableLightDevice } from "@matter/main/devices/dimmable-light";
import { ColorTemperatureLightDevice, ColorTemperatureLightRequirements } from "@matter/main/devices/color-temperature-light";
import { ExtendedColorLightDevice, ExtendedColorLightRequirements } from "@matter/main/devices/extended-color-light";
import { WindowCoveringDevice } from "@matter/main/devices/window-covering";
import { TemperatureSensorDevice } from "@matter/main/devices/temperature-sensor";
import { HumiditySensorDevice } from "@matter/main/devices/humidity-sensor";
import { SmokeCoAlarmDevice } from "@matter/main/devices/smoke-co-alarm";
import { SmokeCoAlarmServer } from "@matter/main/behaviors/smoke-co-alarm";
import { ModeSelectDevice } from "@matter/main/devices/mode-select";
import { ModeSelectServer } from "@matter/main/behaviors/mode-select";
import { PowerSourceServer } from "@matter/main/behaviors/power-source";
import { PowerSourceEndpoint } from "@matter/main/endpoints/power-source";
import { AggregatorEndpoint } from "@matter/main/endpoints/aggregator";
import mqtt from "mqtt";
import { randomInt } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";

const VERSION = JSON.parse(readFileSync(new URL("./package.json", import.meta.url))).version;
const DATA = process.env.DATA_DIR || "/data";
const PORT = Number(process.env.MATTER_PORT || 5540);
const T = "pagurus-cloud/matter";   // bis Cloud 1.37: hermit-cloud/matter
const log = (...a) => console.log(new Date().toISOString().slice(0, 19), ...a);

// ---------- feste Kennung, Kopplungscode ----------
mkdirSync(DATA, { recursive: true });
const CFG_FILE = `${DATA}/bridge.json`;
const BAD = new Set([0, 11111111, 22222222, 33333333, 44444444, 55555555, 66666666, 77777777, 88888888,
    99999999, 12345678, 87654321]);
let cfg = {};
try { cfg = JSON.parse(readFileSync(CFG_FILE, "utf8")); } catch { /* erster Start */ }
if (!cfg.passcode) {
    let p;
    do { p = randomInt(1, 99999999); } while (BAD.has(p));
    cfg = { passcode: p, discriminator: randomInt(0, 4096), serial: `pagurus-${Date.now().toString(36)}` };
    writeFileSync(CFG_FILE, JSON.stringify(cfg, null, 1));
}
Environment.default.vars.set("storage.path", `${DATA}/storage`);
if (process.env.MATTER_INTERFACE) Environment.default.vars.set("mdns.networkInterface", process.env.MATTER_INTERFACE);

// ---------- MQTT ----------
const bus = mqtt.connect(`mqtt://${process.env.MQTT_HOST || "127.0.0.1"}:${process.env.MQTT_PORT || 1883}`, {
    username: process.env.MQTT_USER || undefined,
    password: process.env.MQTT_PASS || undefined,
    clientId: `pagurus-matter-${process.pid}`,
    reconnectPeriod: 5000,
    will: { topic: `${T}/bridge`, payload: JSON.stringify({ online: false, ts: 0 }), retain: true, qos: 0 },
});

const send = (key, cmd) => {
    log("Befehl", key, JSON.stringify(cmd));
    bus.publish(`${T}/cmd`, JSON.stringify({ key, ...cmd }));
    reconcileSoon(key);
};

// ---------- Endpunkte ----------
const EP = new Map();        // key -> {ep, type, sig, last}
const KEY = new Map();       // endpoint.id -> key
const keyOf = behavior => KEY.get(behavior.endpoint.id);

class PagurusOnOff extends OnOffServer.with("Lighting") {
    on() { send(keyOf(this), { on: true }); return super.on(); }
    off() { send(keyOf(this), { on: false }); return super.off(); }
    // toggle() ruft on()/off() auf
}

const toPct = l => Math.max(1, Math.min(100, Math.round((Number(l) || 0) / 254 * 100)));
const toLevel = p => Math.max(1, Math.min(254, Math.round((Number(p) || 0) / 100 * 254)));

class PagurusLevel extends LevelControlServer.with("OnOff", "Lighting") {
    moveToLevelLogic(level, transitionTime, withOnOff, options) {
        send(keyOf(this), level <= (this.minLevel ?? 1) && withOnOff ? { on: false } : { level: toPct(level) });
        return super.moveToLevelLogic(level, 0, withOnOff, options);     // sofort, die Lampe dimmt selbst
    }
    stepLogic(stepMode, stepSize, transitionTime, withOnOff, options) {
        const cur = this.state.currentLevel ?? 1;
        const target = Math.max(1, Math.min(254, stepMode === 0 ? cur + stepSize : cur - stepSize));
        return this.moveToLevelLogic(target, 0, withOnOff, options);
    }
}

// Farbe und Weisston: sofort uebernehmen (die Lampe blendet selbst) und als {ct} bzw. {rgb} an die Cloud schicken.
// Alexa nutzt MoveToHueAndSaturation und MoveToColorTemperature, Google/Apple auch MoveToColor (xy).
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const rgb255 = c => {                                  // 0..1 -> 0..255, auf volle Helligkeit (die regelt LevelControl)
    const m = Math.max(...c, 1e-6);
    return c.map(v => Math.round(clamp(v / m, 0, 1) * 255));
};
const ColorLogic = Base => class extends Base {
    #mireds(m) {
        return clamp(Math.round(m), this.state.colorTempPhysicalMinMireds ?? 153, this.state.colorTempPhysicalMaxMireds ?? 500);
    }
    moveToColorTemperatureLogic(targetMireds) {
        const m = this.#mireds(targetMireds);
        send(keyOf(this), { ct: Math.round(1e6 / m) });
        this.state.colorTemperatureMireds = m;
    }
    stepColorTemperatureLogic(stepMode, stepSize, transitionTime, minMireds, maxMireds) {
        const lo = Math.max(minMireds || 0, this.state.colorTempPhysicalMinMireds ?? 153);
        const hi = Math.min(maxMireds || 65279, this.state.colorTempPhysicalMaxMireds ?? 500);
        const cur = this.state.colorTemperatureMireds ?? lo;
        return this.moveToColorTemperatureLogic(clamp(stepMode === 1 ? cur + stepSize : cur - stepSize, lo, hi));
    }
    #hs(hue, sat) {
        send(keyOf(this), { rgb: rgb255(hsvToRgb(hue / 254 * 360, sat / 254)) });
        this.state.currentHue = hue;
        this.state.currentSaturation = sat;
    }
    moveToHueAndSaturationLogic(targetHue, targetSaturation) { this.#hs(targetHue, targetSaturation); }
    moveToHueLogic(targetHue) { this.#hs(targetHue, this.state.currentSaturation ?? 254); }
    moveToSaturationLogic(targetSaturation) { this.#hs(this.state.currentHue ?? 0, targetSaturation); }
    moveToColorLogic(targetX, targetY) {
        send(keyOf(this), { rgb: rgb255(xyToRgb(targetX / 65536, targetY / 65536)) });
        this.state.currentX = targetX;
        this.state.currentY = targetY;
    }
};
class PagurusCt extends ColorLogic(ColorTemperatureLightRequirements.ColorControlServer) {}
class PagurusColor extends ColorLogic(ExtendedColorLightRequirements.ColorControlServer.with("HueSaturation", "Xy", "ColorTemperature")) {}

// Auswahlliste (z. B. Effekt einer WiZ-Lampe): ChangeToMode prueft die Nummer und meldet sie der Cloud
class PagurusMode extends ModeSelectServer {
    changeToMode(request) {
        const r = super.changeToMode(request);
        send(keyOf(this), { mode: request.newMode });
        return r;
    }
}

class PagurusCover extends WindowCoveringServer.with("Lift", "PositionAwareLift") {
    // Matter: 0 % = offen, 100 % = zu. Pagurus/Shelly: pos 100 = offen.
    handleMovement(type, reversed, direction, target) {
        const key = keyOf(this);
        if (target !== undefined && target !== null && target > 0 && target < 10000) {
            send(key, { pos: 100 - Math.round(target / 100) });
        } else {
            send(key, { cover: direction === 0 ? "open" : "close" });
        }
    }
    handleStopMovement() {
        send(keyOf(this), { cover: "stop" });
        return super.handleStopMovement();
    }
}

// Rauchmelder: Zustand kommt nur von der Cloud. Bei Wechsel die Matter-Ereignisse senden (Apple/Google melden damit).
class PagurusSmoke extends SmokeCoAlarmServer.with("SmokeAlarm") {
    async initialize() {
        await super.initialize?.();
        this.reactTo(this.events.smokeState$Changed, this.smokeChanged);
        this.reactTo(this.events.deviceMuted$Changed, this.muteChanged);
    }
    smokeChanged(now, before) {
        try {
            if (now > 0) this.events.smokeAlarm?.emit({ alarmSeverityLevel: now }, this.context);
            else if (before > 0) this.events.allClear?.emit(undefined, this.context);
        } catch (e) { log("Rauch-Ereignis:", e?.message || e); }
    }
    muteChanged(now) {
        try {
            if (now === 1) this.events.alarmMuted?.emit(undefined, this.context);
            else this.events.muteEnded?.emit(undefined, this.context);
        } catch (e) { log("Stumm-Ereignis:", e?.message || e); }
    }
}

const TYPES = {
    plug: OnOffPlugInUnitDevice.with(BridgedDeviceBasicInformationServer, PagurusOnOff),
    light: OnOffLightDevice.with(BridgedDeviceBasicInformationServer, PagurusOnOff),
    dimmer: DimmableLightDevice.with(BridgedDeviceBasicInformationServer, PagurusOnOff, PagurusLevel),
    ct: ColorTemperatureLightDevice.with(BridgedDeviceBasicInformationServer, PagurusOnOff, PagurusLevel, PagurusCt),
    color: ExtendedColorLightDevice.with(BridgedDeviceBasicInformationServer, PagurusOnOff, PagurusLevel, PagurusColor),
    cover: WindowCoveringDevice.with(BridgedDeviceBasicInformationServer, PagurusCover),
    temp: TemperatureSensorDevice.with(BridgedDeviceBasicInformationServer),
    hum: HumiditySensorDevice.with(BridgedDeviceBasicInformationServer),
    smoke: SmokeCoAlarmDevice.with(BridgedDeviceBasicInformationServer, PagurusSmoke),
    mode: ModeSelectDevice.with(BridgedDeviceBasicInformationServer, PagurusMode),
};
// Smoke CO Alarm verlangt eine Stromquelle in der Zusammensetzung: Batterie als Unter-Endpunkt (Prozent, Wechsel noetig)
const BATTERY = PowerSourceEndpoint.with(PowerSourceServer.with("Battery", "Replaceable"));
const BAT = new Map();                                 // Endpunkt-ID des Melders -> Batterie-Endpunkt
function batState(d) {
    const b = typeof d.battery === "number" ? Math.max(0, Math.min(100, d.battery)) : null;
    const lvl = b === null ? 0 : b <= 10 ? 2 : b <= 20 ? 1 : 0;
    return { powerSource: {
        status: 1, order: 0, description: "Batterie", batChargeLevel: lvl, batReplacementNeeded: lvl > 0,
        batReplaceability: 2, batPercentRemaining: b === null ? null : Math.round(b * 2),
        batReplacementDescription: "CR123A", batQuantity: 1,
    } };
}

const label = s => {                                   // Matter: hoechstens 32 Zeichen
    const b = Buffer.from(String(s || "Pagurus"));
    return b.length <= 32 ? String(s || "Pagurus") : b.subarray(0, 32).toString().replace(/�+$/, "");
};
const epId = (key, type) => `${key.replace(/[^A-Za-z0-9_-]/g, "_")}_${type}`;

function stateOf(d) {
    switch (d.type) {
        case "plug":
        case "light":
            return { onOff: { onOff: !!d.on } };
        case "dimmer":
        case "ct":
        case "color": {
            const s = { onOff: { onOff: !!d.on } };
            if (d.level !== null && d.level !== undefined) s.levelControl = { currentLevel: toLevel(d.level) };
            if (d.type !== "dimmer") s.colorControl = colorState(d);
            return s;
        }
        case "cover": {
            if (d.pos === null || d.pos === undefined) return {};
            const p = Math.max(0, Math.min(100, 100 - Number(d.pos))) * 100;
            const mv = d.moving === "opening" ? 1 : d.moving === "closing" ? 2 : 0;
            const s = { operationalStatus: { global: mv, lift: mv, tilt: 0 }, currentPositionLiftPercent100ths: p };
            if (!mv) s.targetPositionLiftPercent100ths = p;
            return { windowCovering: s };
        }
        case "temp":
            return { temperatureMeasurement: { measuredValue: d.value === null ? null : Math.round(d.value * 100) } };
        case "hum":
            return { relativeHumidityMeasurement: { measuredValue: d.value === null ? null : Math.round(d.value * 100) } };
        case "mode":
            return { modeSelect: modeState(d) };
        case "smoke": {
            // ExpressedState: 0 normal, 1 Rauch, 3 Batterie, 4 Test; AlarmState: 0 normal, 2 kritisch
            const b = typeof d.battery === "number" ? d.battery : null;
            const bat = b === null ? 0 : b <= 10 ? 2 : b <= 20 ? 1 : 0;
            return { smokeCoAlarm: {
                smokeState: d.alarm ? 2 : 0, batteryAlert: bat, deviceMuted: d.mute ? 1 : 0, testInProgress: !!d.test,
                expressedState: d.alarm ? 1 : d.test ? 4 : bat ? 3 : 0,
            } };
        }
    }
    return {};
}

// Weisston-Bereich der Lampe (Kelvin) -> Mireds; Zustand: Weisston (ct) oder Farbe (rgb), in einer Szene keins von beiden
function ctRange(d) {
    const kmin = clamp(Number(d.kmin) || 2700, 1000, 10000), kmax = clamp(Number(d.kmax) || 6500, kmin, 10000);
    return { colorTempPhysicalMinMireds: Math.round(1e6 / kmax), colorTempPhysicalMaxMireds: Math.round(1e6 / kmin) };
}
function colorState(d) {
    const r = ctRange(d);
    const s = { ...r, coupleColorTempToLevelMinMireds: r.colorTempPhysicalMinMireds };
    if (d.ct) {
        s.colorTemperatureMireds = clamp(Math.round(1e6 / d.ct), r.colorTempPhysicalMinMireds, r.colorTempPhysicalMaxMireds);
        s.colorMode = s.enhancedColorMode = 2;                            // ColorTemperatureMireds
    } else if (d.type === "color" && Array.isArray(d.rgb) && d.rgb.length === 3 && d.rgb.some(v => v > 0)) {
        const c = d.rgb.map(v => clamp(Number(v) || 0, 0, 255) / 255);
        const [h, sat] = rgbToHsv(...c);
        const [x, y] = rgbToXy(...c);
        Object.assign(s, {
            currentHue: clamp(Math.round(h / 360 * 254), 0, 254), currentSaturation: clamp(Math.round(sat * 254), 0, 254),
            currentX: clamp(Math.round(x * 65536), 0, 65279), currentY: clamp(Math.round(y * 65536), 0, 65279),
            colorMode: 0, enhancedColorMode: 0,                               // CurrentHueAndCurrentSaturation
        });
    }
    return s;
}

// Auswahlliste: Matter-Namen hoechstens 64 Byte, aktuelle Nummer muss in der Liste stehen (sonst die erste)
function modeState(d) {
    const supportedModes = (Array.isArray(d.modes) ? d.modes : [])
        .filter(m => Array.isArray(m) && Number.isInteger(m[0]) && m[0] >= 0 && m[0] <= 254)
        .map(([mode, name]) => ({ label: label64(name), mode, semanticTags: [] }));
    if (!supportedModes.length) supportedModes.push({ label: "–", mode: 0, semanticTags: [] });
    const cur = supportedModes.some(m => m.mode === d.mode) ? d.mode : supportedModes[0].mode;
    return { supportedModes, currentMode: cur };
}
const label64 = s => {
    const b = Buffer.from(String(s || "?"));
    return b.length <= 64 ? String(s || "?") : b.subarray(0, 64).toString().replace(/�+$/, "");
};

let server, aggregator;
const SERIAL = cfg.serial;

function battery(id, d) {
    const b = new Endpoint(BATTERY, { id: `${id}_bat`, ...batState(d) });
    BAT.set(id, b);
    return b;
}

async function addEndpoint(d) {
    const id = epId(d.key, d.type);
    KEY.set(id, d.key);
    const ep = new Endpoint(TYPES[d.type], {
        id,
        bridgedDeviceBasicInformation: {
            nodeLabel: label(d.name), productName: label(d.model || "Pagurus"), productLabel: label(d.name),
            vendorName: "Pagurus", serialNumber: label(`${SERIAL}-${id}`).slice(0, 32), uniqueId: label(id),
            reachable: d.online !== false,
        },
        ...(d.type === "cover" ? { windowCovering: { type: 0 } } : {}),
        ...stateOf(d),
        ...(d.type === "ct" || d.type === "color" ? { colorControl: {         // Farbbefehle auch bei ausgeschalteter
            colorMode: 2, enhancedColorMode: 2, options: { executeIfOff: true },   // Lampe (schaltet sie ein)
            ...colorState(d),
        } } : {}),
        ...(d.type === "smoke" ? { parts: [battery(id, d)] } : {}),
        ...(d.type === "mode" ? { modeSelect: { description: label64(d.label || "Modus"), standardNamespace: null,
            ...modeState(d) } } : {}),
    });
    await aggregator.add(ep);
    return ep;
}

async function apply(list) {
    const seen = new Set();
    for (const d of list) {
        if (!TYPES[d.type]) continue;
        seen.add(d.key);
        let cur = EP.get(d.key);
        try {
            if (cur && cur.type !== d.type) {                // Typ geaendert: neu anlegen
                await cur.ep.delete();
                BAT.delete(epId(d.key, cur.type));
                EP.delete(d.key);
                cur = undefined;
            }
            const sig = JSON.stringify(d);
            if (!cur) {
                const ep = await addEndpoint(d);
                EP.set(d.key, { ep, type: d.type, sig, last: d });
                log("Neu:", d.type, d.name);
                continue;
            }
            cur.last = d;
            if (cur.sig === sig) continue;
            cur.sig = sig;
            await cur.ep.set({
                bridgedDeviceBasicInformation: { nodeLabel: label(d.name), reachable: d.online !== false },
                ...stateOf(d),
            });
            const bat = BAT.get(epId(d.key, d.type));
            if (bat) await bat.set(batState(d));
        } catch (e) {
            log("Fehler bei", d.key, e?.message || e);
        }
    }
    for (const [key, cur] of EP) {
        if (seen.has(key)) continue;
        try { await cur.ep.delete(); } catch (e) { log("Entfernen", key, e?.message || e); }
        BAT.delete(epId(key, cur.type));
        EP.delete(key);
        log("Entfernt:", key);
    }
    status();
}

// Nach einem Befehl: kam von der Cloud kein neuer Zustand (Befehl abgelehnt, Geraet offline), den letzten
// bekannten Stand wieder herstellen – sonst zeigt Alexa „an“, obwohl das Licht aus ist.
const timers = new Map();
function reconcileSoon(key) {
    clearTimeout(timers.get(key));
    timers.set(key, setTimeout(async () => {
        timers.delete(key);
        const cur = EP.get(key);
        if (!cur?.last) return;
        try { await cur.ep.set(stateOf(cur.last)); } catch { /* egal */ }
    }, 6000));
}

// ---------- Zustand an die Cloud ----------
let lastErr = "";
function status() {
    if (!server || !bus.connected) return;
    const c = server.state.commissioning;
    const fabrics = Object.values(c.fabrics || {}).map(f => ({
        label: f.label || "", vendor: Number(f.rootVendorId), index: Number(f.fabricIndex),
    }));
    bus.publish(`${T}/bridge`, JSON.stringify({
        online: true, ts: Math.floor(Date.now() / 1000), version: VERSION, port: PORT,
        commissioned: !!c.commissioned, qr: c.pairingCodes?.qrPairingCode || "",
        manual: c.pairingCodes?.manualPairingCode || "", fabrics, endpoints: EP.size, err: lastErr,
    }), { retain: true });
}

// ---------- Start ----------
let pending = null, busy = false;
async function pump() {
    if (busy || !pending || !aggregator) return;
    busy = true;
    const msg = pending;
    pending = null;
    try {
        await apply(msg.enabled === false ? [] : (msg.devices || []));
    } catch (e) {
        lastErr = String(e?.message || e);
        log("Fehler:", lastErr);
    }
    busy = false;
    if (pending) pump();
}

bus.on("connect", () => {
    log("MQTT verbunden");
    bus.subscribe([`${T}/devices`, `${T}/ctl`]);
    status();
});
bus.on("error", e => log("MQTT:", e.message));
bus.on("message", async (topic, payload) => {
    let msg;
    try { msg = JSON.parse(payload.toString() || "{}"); } catch { return; }
    if (topic === `${T}/devices`) {
        pending = msg;
        pump();
    } else if (topic === `${T}/ctl`) {
        try {
            if (msg.action === "pair") {                   // Kopplungsfenster fuer ein weiteres System (15 min)
                await server.act(agent => agent.commissioning.enterCommissionableMode());
                log("Kopplung offen");
            } else if (msg.action === "invoke" && process.env.MATTER_DEBUG) {   // nur zum Testen
                const ep = EP.get(msg.key)?.ep;
                await ep.act(agent => agent[msg.cluster][msg.cmd](msg.args));
                log("Test", msg.key, msg.cluster, msg.cmd, JSON.stringify(ep.state[msg.cluster]));
            } else if (msg.action === "reset") {           // alle Verbindungen loeschen, neu koppeln
                log("Zuruecksetzen");
                await server.erase();
                process.exit(0);                           // Docker startet neu
            }
        } catch (e) {
            lastErr = String(e?.message || e);
            log("Steuerung:", lastErr);
        }
        status();
    }
});

server = await ServerNode.create({
    id: "pagurus-bridge",
    network: { port: PORT },
    commissioning: { passcode: cfg.passcode, discriminator: cfg.discriminator },
    productDescription: { name: process.env.MATTER_NAME || "Pagurus Bridge", deviceType: AggregatorEndpoint.deviceType },
    basicInformation: {
        vendorName: "Pagurus", vendorId: VendorId(0xfff1), productName: "Pagurus Bridge", productId: 0x8000,
        nodeLabel: label(process.env.MATTER_NAME || "Pagurus Bridge"), productLabel: "Pagurus Bridge",
        serialNumber: SERIAL, uniqueId: SERIAL, hardwareVersion: 1, softwareVersion: 1,
        softwareVersionString: VERSION,
    },
});
aggregator = new Endpoint(AggregatorEndpoint, { id: "pagurus" });
await server.add(aggregator);
server.lifecycle.commissioned.on(() => { log("Gekoppelt"); status(); });
server.lifecycle.decommissioned.on(() => { log("Entkoppelt"); status(); });
server.events.commissioning.fabricsChanged.on(() => status());
await server.start();
log(`Matter-Bridge ${VERSION} laeuft auf Port ${PORT}`);
const pc = server.state.commissioning.pairingCodes;
log(`Kopplungscode ${pc.manualPairingCode}  QR ${pc.qrPairingCode}`);
status();
pump();
setInterval(status, 60_000);
