// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – RiffOS / Pagurus
// Matter-Seite: Knoten, Aggregator, ein Bridged-Endpunkt je Schaltkanal oder Lampe
#include <string.h>
#include <esp_log.h>
#include <esp_matter.h>
#include <esp_matter_bridge.h>
#include <platform/CHIPDeviceLayer.h>
#include <app/server/Server.h>
#include <setup_payload/OnboardingCodesUtil.h>
#include "app.h"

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

static uint32_t devtype_of(const func_t *f)
{
    return is_light(f) ? ESP_MATTER_DIMMABLE_LIGHT_DEVICE_TYPE_ID : ESP_MATTER_ON_OFF_PLUG_IN_UNIT_DEVICE_TYPE_ID;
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
    default:
        ESP_LOGE(TAG, "Unbekannter Gerätetyp 0x%lx", (unsigned long)type);
        return ESP_ERR_INVALID_ARG;
    }
    if (err != ESP_OK) return err;
    // Name, Hersteller, Modell für Alexa/Google/Apple
    cluster_t *bi = cluster::get(ep, BridgedDeviceBasicInformation::Id);
    if (bi && f) {
        char label[33], model[33], serial[33];
        const char *vendor = f->d->riffos ? "RiffOS" : "Shelly";
        strlcpy(label, func_label(f), sizeof(label));
        strlcpy(model, f->d->app[0] ? f->d->app : "RiffOS", sizeof(model));
        size_t n = strlen(f->d->id);      // Seriennummer = MAC + Kanal (höchstens 32 Zeichen)
        snprintf(serial, sizeof(serial), "%s-%s%u", f->d->id + (n > 12 ? n - 12 : 0), f->comp, f->ch);
        cluster::bridged_device_basic_information::attribute::create_node_label(bi, label, strlen(label));
        cluster::bridged_device_basic_information::attribute::create_vendor_name(bi, (char *)vendor, strlen(vendor));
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
        func_t *f = ep_load(ids[i]);
        if (!f || f->ep) {
            ESP_LOGW(TAG, "Endpunkt %u ohne Eintrag – entfernt", ids[i]);
            esp_matter_bridge::erase_bridged_device_info(ids[i]);
            ep_erase(ids[i]);
            continue;
        }
        esp_matter_bridge::device_t *d = esp_matter_bridge::resume_device(s_node, ids[i], f);
        if (!d) {
            ESP_LOGE(TAG, "Endpunkt %u lässt sich nicht wiederherstellen", ids[i]);
            ep_erase(ids[i]);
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
    uint32_t t = devtype_of(f);
    ChipLock l;
    esp_matter_bridge::device_t *d = esp_matter_bridge::create_device(s_node, s_aggregator, t, f);
    if (!d) {
        ESP_LOGE(TAG, "%s: Endpunkt lässt sich nicht anlegen (Grenze erreicht?)", func_label(f));
        return ESP_ERR_NO_MEM;
    }
    f->dev = d;
    f->ep = endpoint::get_id(d->endpoint);
    endpoint::enable(d->endpoint);
    ESP_LOGI(TAG, "%s (%s) -> Endpunkt %u", func_label(f), f->d->id, f->ep);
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
    ep_erase(ep);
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
    rpt(s.ep, OnOff::Id, OnOff::Attributes::OnOff::Id, esp_matter_bool(s.on));
    if (is_light(&s)) {
        int lv = (s.level * 254 + 50) / 100;
        lv = lv < 1 ? 1 : lv > 254 ? 254 : lv;
        rpt(s.ep, LevelControl::Id, LevelControl::Attributes::CurrentLevel::Id, esp_matter_nullable_uint8(nullable<uint8_t>(lv)));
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
    bool r = f->d->ok;
    uint16_t ep = f->ep;
    xSemaphoreGive(g_lock);
    ChipLock l;
    rpt(ep, BridgedDeviceBasicInformation::Id, BridgedDeviceBasicInformation::Attributes::Reachable::Id, esp_matter_bool(r));
}

// Aufruf aus dem Matter-Task: Befehle von Alexa/Google/Apple an das Gerät weitergeben
esp_err_t bridge_attribute_cb(attribute::callback_type_t type, uint16_t ep, uint32_t cl, uint32_t at,
                              esp_matter_attr_val_t *val, void *priv)
{
    if (type != attribute::PRE_UPDATE) return ESP_OK;
    bool ok = true;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    func_t *f = func_by_ep(ep);
    if (f && cl == OnOff::Id && at == OnOff::Attributes::OnOff::Id) {
        bool cur = f->want_on >= 0 ? f->want_on : f->on;
        if (val->val.b != cur) ok = riff_want(f, val->val.b, -1);
    } else if (f && is_light(f) && cl == LevelControl::Id && at == LevelControl::Attributes::CurrentLevel::Id) {
        int lv = (val->val.u8 * 100 + 127) / 254;
        if (lv < 1) lv = 1;
        int cur = f->want_level >= 0 ? f->want_level : f->level;
        if (lv != cur) ok = riff_want(f, -1, lv);
    }
    xSemaphoreGive(g_lock);
    if (!ok) ESP_LOGW(TAG, "Befehlswarteschlange voll");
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
    eps_erase_all();
    esp_matter::factory_reset();    // löscht Matter-Daten und startet neu
}
