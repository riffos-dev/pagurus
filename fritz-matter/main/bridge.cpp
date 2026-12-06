// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// Matter-Seite: Knoten, Aggregator, ein Bridged-Endpunkt je FRITZ!-Funktion
#include <string.h>
#include <esp_log.h>
#include <esp_matter.h>
#include <esp_matter_bridge.h>
#include <platform/CHIPDeviceLayer.h>
#include <app/server/Server.h>
#include <setup_payload/OnboardingCodesUtil.h>
#include "app.h"
#include "funcs.h"

static const char *TAG = "bridge";
using namespace esp_matter;
using namespace esp_matter::endpoint;
using namespace chip::app::Clusters;

static node_t *s_node;
static uint16_t s_aggregator;

struct ChipLock {
    ChipLock() { chip::DeviceLayer::PlatformMgr().LockChipStack(); }
    ~ChipLock() { chip::DeviceLayer::PlatformMgr().UnlockChipStack(); }
};

static uint32_t devtype_of(char kind)
{
    switch (kind) {
    case K_PLUG: return ESP_MATTER_ON_OFF_PLUG_IN_UNIT_DEVICE_TYPE_ID;
    case K_LIGHT: return ESP_MATTER_DIMMABLE_LIGHT_DEVICE_TYPE_ID;
    case K_THERMO: return ESP_MATTER_THERMOSTAT_DEVICE_TYPE_ID;
    case K_TEMP: return ESP_MATTER_TEMPERATURE_SENSOR_DEVICE_TYPE_ID;
    case K_HUM: return ESP_MATTER_HUMIDITY_SENSOR_DEVICE_TYPE_ID;
    case K_CONTACT: return ESP_MATTER_CONTACT_SENSOR_DEVICE_TYPE_ID;
    }
    return 0;
}

// Cluster je Gerätetyp anlegen (auch beim Wiederherstellen nach einem Neustart)
static esp_err_t devtype_cb(endpoint_t *ep, uint32_t type, void *priv)
{
    func_t *f = (func_t *)priv;
    esp_err_t err = ESP_ERR_INVALID_ARG;
    switch (type) {
    case ESP_MATTER_ON_OFF_PLUG_IN_UNIT_DEVICE_TYPE_ID: {
        on_off_plug_in_unit::config_t c;
        err = on_off_plug_in_unit::add(ep, &c);
        break;
    }
    case ESP_MATTER_DIMMABLE_LIGHT_DEVICE_TYPE_ID: {
        dimmable_light::config_t c;
        c.level_control.current_level = 254;
        c.level_control.min_level = 1;
        c.level_control.max_level = 254;
        err = dimmable_light::add(ep, &c);
        break;
    }
    case ESP_MATTER_THERMOSTAT_DEVICE_TYPE_ID: {
        thermostat::config_t c;
        c.thermostat.control_sequence_of_operation = 2;     // nur Heizen
        c.thermostat.system_mode = 4;                       // Heizen
        c.thermostat.feature_flags = cluster::thermostat::feature::heating::get_id();
        c.thermostat.features.heating.occupied_heating_setpoint = 2000;
        c.thermostat.local_temperature = nullable<int16_t>();
        err = thermostat::add(ep, &c);
        if (err == ESP_OK) {
            cluster_t *cl = cluster::get(ep, Thermostat::Id);
            cluster::thermostat::attribute::create_abs_min_heat_setpoint_limit(cl, 800);
            cluster::thermostat::attribute::create_abs_max_heat_setpoint_limit(cl, 2800);
            cluster::thermostat::attribute::create_min_heat_setpoint_limit(cl, 800);
            cluster::thermostat::attribute::create_max_heat_setpoint_limit(cl, 2800);
        }
        break;
    }
    case ESP_MATTER_TEMPERATURE_SENSOR_DEVICE_TYPE_ID: {
        temperature_sensor::config_t c;
        c.temperature_measurement.measured_value = nullable<int16_t>();
        c.temperature_measurement.min_measured_value = nullable<int16_t>(-2000);
        c.temperature_measurement.max_measured_value = nullable<int16_t>(6000);
        err = temperature_sensor::add(ep, &c);
        break;
    }
    case ESP_MATTER_HUMIDITY_SENSOR_DEVICE_TYPE_ID: {
        humidity_sensor::config_t c;
        c.relative_humidity_measurement.measured_value = nullable<uint16_t>();
        c.relative_humidity_measurement.min_measured_value = nullable<uint16_t>(0);
        c.relative_humidity_measurement.max_measured_value = nullable<uint16_t>(10000);
        err = humidity_sensor::add(ep, &c);
        break;
    }
    case ESP_MATTER_CONTACT_SENSOR_DEVICE_TYPE_ID: {
        contact_sensor::config_t c;
        c.boolean_state.state_value = true;
        err = contact_sensor::add(ep, &c);
        break;
    }
    default:
        ESP_LOGE(TAG, "Unbekannter Gerätetyp 0x%lx", (unsigned long)type);
        return ESP_ERR_INVALID_ARG;
    }
    if (err != ESP_OK) return err;
    // Name, Hersteller, Modell für Alexa/Google/Apple
    cluster_t *bi = cluster::get(ep, BridgedDeviceBasicInformation::Id);
    if (bi && f) {
        char label[33], model[33], serial[33];
        strlcpy(label, func_label(f), sizeof(label));
        strlcpy(model, f->model[0] ? f->model : "FRITZ!DECT", sizeof(model));
        snprintf(serial, sizeof(serial), "%s-%c", f->ain, f->kind);
        cluster::bridged_device_basic_information::attribute::create_node_label(bi, label, strlen(label));
        cluster::bridged_device_basic_information::attribute::create_vendor_name(bi, (char *)"AVM", 3);
        cluster::bridged_device_basic_information::attribute::create_product_name(bi, model, strlen(model));
        cluster::bridged_device_basic_information::attribute::create_serial_number(bi, serial, strlen(serial));
    }
    return ESP_OK;
}

void bridge_set_node(node_t *node, uint16_t aggregator)
{
    s_node = node;
    s_aggregator = aggregator;
}

static void bridge_resume_all();
void bridge_init()
{
    bridge_resume_all();
    for (func_t *f = g_funcs; f; f = f->next) bridge_reachable(f);
}

static void bridge_resume_all()
{
    ChipLock l;
    if (esp_matter_bridge::initialize(s_node, devtype_cb) != ESP_OK) {
        ESP_LOGE(TAG, "Bridge-Ablage lässt sich nicht öffnen");
        return;
    }
    uint16_t ids[MAX_BRIDGED_DEVICE_COUNT];
    esp_matter_bridge::get_bridged_endpoint_ids(ids);
    int n = 0;
    for (size_t i = 0; i < MAX_BRIDGED_DEVICE_COUNT; i++) {
        if (ids[i] == chip::kInvalidEndpointId) continue;
        func_t tmp = {};
        if (!rec_load(ids[i], &tmp)) {
            ESP_LOGW(TAG, "Endpunkt %u ohne Eintrag – entfernt", ids[i]);
            esp_matter_bridge::erase_bridged_device_info(ids[i]);
            continue;
        }
        xSemaphoreTake(g_lock, portMAX_DELAY);
        func_t *f = func_find(tmp.ain, tmp.kind);
        if (!f) f = func_new(tmp.ain, tmp.kind);
        if (f) {
            strlcpy(f->fname, tmp.fname, sizeof(f->fname));
            strlcpy(f->name, tmp.name, sizeof(f->name));
            strlcpy(f->model, tmp.model, sizeof(f->model));
        }
        xSemaphoreGive(g_lock);
        if (!f) break;
        esp_matter_bridge::device_t *d = esp_matter_bridge::resume_device(s_node, ids[i], f);
        if (!d) {
            ESP_LOGE(TAG, "Endpunkt %u lässt sich nicht wiederherstellen", ids[i]);
            rec_erase(ids[i]);
            continue;
        }
        f->dev = d;
        f->ep = ids[i];
        endpoint::enable(d->endpoint);
        n++;
    }
    ESP_LOGI(TAG, "%d Endpunkte wiederhergestellt", n);
}

esp_err_t bridge_add(func_t *f)
{
    uint32_t t = devtype_of(f->kind);
    if (!t) return ESP_ERR_INVALID_ARG;
    ChipLock l;
    esp_matter_bridge::device_t *d = esp_matter_bridge::create_device(s_node, s_aggregator, t, f);
    if (!d) {
        ESP_LOGE(TAG, "%s: Endpunkt lässt sich nicht anlegen (Grenze erreicht?)", func_label(f));
        return ESP_ERR_NO_MEM;
    }
    f->dev = d;
    f->ep = endpoint::get_id(d->endpoint);
    endpoint::enable(d->endpoint);
    ESP_LOGI(TAG, "%s (%s, %c) -> Endpunkt %u", func_label(f), f->ain, f->kind, f->ep);
    return ESP_OK;
}

void bridge_remove(func_t *f)
{
    if (!f->dev) return;
    uint16_t ep = f->ep;
    {
        ChipLock l;
        esp_matter_bridge::remove_device((esp_matter_bridge::device_t *)f->dev);
    }
    xSemaphoreTake(g_lock, portMAX_DELAY);
    f->dev = nullptr;
    f->ep = 0;
    xSemaphoreGive(g_lock);
    rec_erase(ep);
}

static void rpt(uint16_t ep, uint32_t cl, uint32_t at, esp_matter_attr_val_t v)
{
    attribute::report(ep, cl, at, &v);
}

void bridge_report(func_t *f)
{
    if (!f->ep) return;
    // Werte unter g_lock kopieren, dann ohne g_lock an Matter geben (Reihenfolge Chip -> g_lock vermeiden)
    xSemaphoreTake(g_lock, portMAX_DELAY);
    func_t s = *f;
    xSemaphoreGive(g_lock);
    ChipLock l;
    switch (s.kind) {
    case K_PLUG:
        rpt(s.ep, OnOff::Id, OnOff::Attributes::OnOff::Id, esp_matter_bool(s.on));
        break;
    case K_LIGHT: {
        rpt(s.ep, OnOff::Id, OnOff::Attributes::OnOff::Id, esp_matter_bool(s.on));
        int lv = (s.level * 254 + 50) / 100;
        if (lv < 1) lv = 1;
        if (lv > 254) lv = 254;
        rpt(s.ep, LevelControl::Id, LevelControl::Attributes::CurrentLevel::Id, esp_matter_nullable_uint8(nullable<uint8_t>(lv)));
        break;
    }
    case K_THERMO:
        rpt(s.ep, Thermostat::Id, Thermostat::Attributes::LocalTemperature::Id,
            esp_matter_nullable_int16(s.temp == INT16_MIN ? nullable<int16_t>() : nullable<int16_t>(s.temp)));
        rpt(s.ep, Thermostat::Id, Thermostat::Attributes::SystemMode::Id, esp_matter_enum8(s.tsoll == 0 ? 0 : 4));
        if (s.tsoll > 0) rpt(s.ep, Thermostat::Id, Thermostat::Attributes::OccupiedHeatingSetpoint::Id, esp_matter_int16(s.tsoll));
        else if (s.tsoll == -1) rpt(s.ep, Thermostat::Id, Thermostat::Attributes::OccupiedHeatingSetpoint::Id, esp_matter_int16(2800));
        rpt(s.ep, Thermostat::Id, Thermostat::Attributes::ThermostatRunningState::Id, esp_matter_bitmap16(s.tsoll != 0 && s.temp != INT16_MIN && (s.tsoll == -1 || s.temp < s.tsoll) ? 1 : 0));
        break;
    case K_TEMP:
        rpt(s.ep, TemperatureMeasurement::Id, TemperatureMeasurement::Attributes::MeasuredValue::Id,
            esp_matter_nullable_int16(s.temp == INT16_MIN ? nullable<int16_t>() : nullable<int16_t>(s.temp)));
        break;
    case K_HUM:
        rpt(s.ep, RelativeHumidityMeasurement::Id, RelativeHumidityMeasurement::Attributes::MeasuredValue::Id,
            esp_matter_nullable_uint16(s.hum < 0 ? nullable<uint16_t>() : nullable<uint16_t>(s.hum)));
        break;
    case K_CONTACT:
        // Matter: true = Kontakt geschlossen; FRITZ alert 1 = offen/Alarm
        rpt(s.ep, BooleanState::Id, BooleanState::Attributes::StateValue::Id, esp_matter_bool(!s.contact));
        break;
    }
}

void bridge_label(func_t *f)
{
    if (!f->ep) return;
    char label[33];
    xSemaphoreTake(g_lock, portMAX_DELAY);
    strlcpy(label, func_label(f), sizeof(label));
    uint16_t ep = f->ep;
    xSemaphoreGive(g_lock);
    ChipLock l;
    rpt(ep, BridgedDeviceBasicInformation::Id, BridgedDeviceBasicInformation::Attributes::NodeLabel::Id,
        esp_matter_char_str(label, strlen(label)));
}

void bridge_reachable(func_t *f)
{
    if (!f->ep) return;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    bool r = f->present;
    uint16_t ep = f->ep;
    xSemaphoreGive(g_lock);
    ChipLock l;
    rpt(ep, BridgedDeviceBasicInformation::Id, BridgedDeviceBasicInformation::Attributes::Reachable::Id, esp_matter_bool(r));
}

// Aufruf aus dem Matter-Task: Befehle von Alexa/Google/Apple an die Box weitergeben
esp_err_t bridge_attribute_cb(attribute::callback_type_t type, uint16_t ep, uint32_t cl, uint32_t at,
                              esp_matter_attr_val_t *val, void *priv)
{
    if (type != attribute::PRE_UPDATE) return ESP_OK;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    func_t *f = func_by_ep(ep);
    cmd_t c = {};
    bool send = false;
    if (f) {
        strlcpy(c.ain, f->ain, sizeof(c.ain));
        c.kind = f->kind;
        if (cl == OnOff::Id && at == OnOff::Attributes::OnOff::Id && (f->kind == K_PLUG || f->kind == K_LIGHT)) {
            c.type = C_SWITCH;
            c.value = val->val.b;
            send = val->val.b != f->on;
        } else if (cl == LevelControl::Id && at == LevelControl::Attributes::CurrentLevel::Id && f->kind == K_LIGHT) {
            c.type = C_LEVEL;
            c.value = (val->val.u8 * 100 + 127) / 254;
            if (c.value < 1) c.value = 1;
            send = c.value != f->level;
        } else if (cl == Thermostat::Id && at == Thermostat::Attributes::OccupiedHeatingSetpoint::Id && f->kind == K_THERMO) {
            c.type = C_TSOLL;
            c.value = val->val.i16;
            send = c.value != f->tsoll;
        } else if (cl == Thermostat::Id && at == Thermostat::Attributes::SystemMode::Id && f->kind == K_THERMO) {
            c.type = C_SWITCH;
            c.value = val->val.u8 != 0;
            send = (c.value != 0) != (f->tsoll != 0);
        }
    }
    xSemaphoreGive(g_lock);
    if (send && !fritz_post(c)) ESP_LOGW(TAG, "Befehlswarteschlange voll");
    return ESP_OK;
}

// ---------- Info für die Weboberfläche ----------
void matter_info(matter_info_t *mi)
{
    memset(mi, 0, sizeof(*mi));
    ChipLock l;
    chip::RendezvousInformationFlags flags(chip::RendezvousInformationFlag::kBLE, chip::RendezvousInformationFlag::kOnNetwork);
    chip::MutableCharSpan qr(mi->qr, sizeof(mi->qr) - 1);
    if (GetQRCode(qr, flags) == CHIP_NO_ERROR) mi->qr[qr.size()] = 0;
    chip::MutableCharSpan mc(mi->manual, sizeof(mi->manual) - 1);
    if (GetManualPairingCode(mc, flags) == CHIP_NO_ERROR) mi->manual[mc.size()] = 0;
    mi->fabrics = chip::Server::GetInstance().GetFabricTable().FabricCount();
    mi->window_open = chip::Server::GetInstance().GetCommissioningWindowManager().IsCommissioningWindowOpen();
}

esp_err_t matter_open_window()
{
    ChipLock l;
    auto &m = chip::Server::GetInstance().GetCommissioningWindowManager();
    if (m.IsCommissioningWindowOpen()) return ESP_OK;
    CHIP_ERROR e = m.OpenBasicCommissioningWindow(chip::System::Clock::Seconds32(600),
                                                  chip::CommissioningWindowAdvertisement::kDnssdOnly);
    return e == CHIP_NO_ERROR ? ESP_OK : ESP_FAIL;
}

void matter_factory_reset()
{
    {
        ChipLock l;
        esp_matter_bridge::factory_reset();
    }
    recs_erase_all();
    esp_matter::factory_reset();    // löscht Matter-Daten und startet neu
}
