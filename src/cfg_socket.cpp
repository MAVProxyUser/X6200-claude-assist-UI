/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  Xiegu X6100 LVGL GUI
 *
 *  The web configurator's local socket: one JSON object per line, one request per connection.
 *    {"cmd":"disp_get"}                               -> {"t":"disp", option: value..., "theme":name, "themes":[...]}
 *    {"cmd":"disp_set","text":name,"val":v}           -> {"t":"ok"} or {"t":"err","err":"..."}; "theme":name for the theme
 *    {"cmd":"eth_get"}                                -> {"t":"eth", ...}
 *    {"cmd":"eth_set","dhcp":0|1,"ip":..,"mask":..,"gw":..,"dns":..}
 *    {"cmd":"wifi_nets"}                              -> {"t":"wifi_nets","nets":[{"uuid","name","active","dhcp","ip",..}]}
 *    {"cmd":"wifi_net_set","uuid":..,"dhcp":0|1,"ip":..,"mask":..,"gw":..,"dns":..}   a saved WiFi network's address
 *    {"cmd":"band_use","lo":hz,"hi":hz}               -> {"t":"band_use","use":0|1|2} (none, receive, transmit)
 *    {"cmd":"tx_use","hz":hz}                         -> {"t":"tx_use","tx":0|1,"no":"..."}: whether every TX path
 *                                                        would transmit on hz (cfg_tx_refusal_text: the TX ranges
 *                                                        chosen, TX outside ham bands, receive only), and why not
 *    {"cmd":"band_shift","id":band,"hz":shift}        -> {"t":"ok"}: the web Bands page wrote a band's TX shift (and
 *                                                        split) in the database: the band the radio is on takes it now
 *                                                        (tx_shift_set), another at its next switch, as before
 *    {"cmd":"digi_lists"}                             -> {"t":"digi_lists","plan":p,"region":r,"lists":{"6":[[hz,own]...],..}}
 *    {"cmd":"tx_ranges_read"}                         -> {"t":"tx_ranges", "tx_own_count":n, ...} after the own TX list
 *                                                        is read again (the web server wrote its file)
 *    {"cmd":"radio_get"}                              -> {"t":"radio","hz":..,"tx_hz":..,"mode":"USB-D",...}: what the
 *                                                        radio is on, for Wavelog's live link (wavelog_cat.h, #245)
 *    {"cmd":"tune","hz":hz,"mode":"USB-D"}            -> {"t":"ok"} or {"t":"err","err":"..."}: a click on a spot in
 *                                                        Wavelog; frequency and mode only, refused while transmitting
 *    {"cmd":"keys_get"}                               -> {"t":"keys","actions":[[v,label]..],"mic_actions":..,"page":..,
 *                                                        "mic":..,"top":..,"user":[5],"lock_per_band":0|1}: Settings >
 *                                                        Keys (key_settings.h, #111)
 *    {"cmd":"keys_set","key":name,"val":v}            -> {"t":"ok"} or {"t":"err",...}; name press_<key>, hold_<key>
 *                                                        (v -1 its own), long_gen.., mic_f1.., user_f1..5,
 *                                                        lock_per_band; "reset_top" every key its own job
 *    {"cmd":"df_get"}                                 -> {"t":"df", ...}: the direction finder (page I, x6x00-df) as the
 *                                                        web page draws it: settings, state, bearing, spectra, gpsd
 *    {"cmd":"df_set","key":k,"val":v}                 -> {"t":"ok"} or {"t":"err",...}: one of page I's settings
 *                                                        (app_df.c app_df_web_set: target, band, follow, bw, ...)
 *    {"cmd":"df_run","on":0|1}                        -> {"t":"ok"}: the web page holds the Kraken (DF runs without page
 *                                                        I open) while its df_get keep coming, or lets it go
 *    {"cmd":"pos_get"}                                -> {"t":"pos","lat":..,"lon":..,"src":"GPS"|"Phone"|"Locator"|
 *                                                        "Typed"|"Country","place":..,"cc":"BE","country":..,
 *                                                        "lang":"nl","notices":0|1,"units":0|1}: where the weather
 *                                                        is asked for (meteo_position: where the radio is, or the
 *                                                        locator or the place typed as Settings > General > STATION >
 *                                                        Weather from says, else the place of its country), "src":""
 *                                                        without any; "place" the one typed; the country, the GUI's
 *                                                        language, APP > Weather > Notices and Weather units
 *                                                        (METEO_UNITS_*). For the web Flights page (which leaves
 *                                                        "Country" aside) and the web Weather page
 *  The values are checked here and applied on the LVGL thread through the scheduler, as the
 *  Settings pages apply them.
 *
 *  Copyright (c) 2026 Joeri Van Dooren ON6URE / Guru-RF
 */

#include "cfg_socket.h"
#include "key_settings.h"

#include "cfg/settings_manager.h"
#include "cfg/settings_manager_api.h"
#include "wifi.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cmath>

extern "C" {
    /* app_df.h's web page functions (its own header brings the dialog's, C++ unfriendly here) */
    void app_df_web_run(bool on);
    int  app_df_web_set(const char *key, double val);
    int  app_df_web_json(char *out, size_t n);
    #include "band_plan.h"
    #include "cJSON.h"
    #include "countries.h"
    #include "digi_freqs.h"
    #include "i18n.h"
    #include "meteo.h"
    #include "params/params.h"
    #include "radio.h"
    #include "scheduler.h"
    #include "screen_idle.h"
    #include "screen_light.h"
    #include "screen_main.h"
    #include "theme.h"
    #include "walkie.h"
    #include "waterfall_view.h"
    #include "wavelog_cat.h"

    #include "lvgl/lvgl.h"
    #include <errno.h>
    #include <pthread.h>
    #include <sys/socket.h>
    #include <sys/stat.h>
    #include <sys/un.h>
    #include <unistd.h>
}

#define SOCK_PATH "/tmp/x6100_cfg.sock"
#define IN_SIZE   1024
#define OUT_SIZE  16384     /* keys_get: the lists of actions with their names; df_get: page I's state, ~6 KB */

/* Screen options of Settings > Display, by name: the ranges the page may set */
static const struct {
    const char         *name;
    Parameter<int32_t> *p;
    int32_t             min, max;
} disp_ints[] = {
    {"wf_mode", &cfg_sm.p_wf_mode, 0, 1},
    {"wf_3d", &cfg_sm.p_wf_3d, 0, 1},             /* live, waterfall_view.c reads them at each draw */
    {"wf_3d_colors", &cfg_sm.p_wf_3d_colors, 0, 2},
    {"wf_3d_depth", &cfg_sm.p_wf_3d_depth, 8, 64},
    {"wf_3d_tilt", &cfg_sm.p_wf_3d_tilt, 0, 10},
    {"wf_3d_floor", &cfg_sm.p_wf_3d_floor, 0, 40},
    {"wf_3d_peak", &cfg_sm.p_wf_3d_peak, 0, 1},
    {"wf_3d_glide", &cfg_sm.p_wf_3d_glide, 0, 3},
    {"wf_3d_range", &cfg_sm.p_wf_3d_range, 20, 60},
    {"wf_fixed_jump", &cfg_sm.p_wf_fixed_jump, 0, 2},  /* Fixed mode: live, waterfall_view.c reads them */
    {"wf_fixed_after", &cfg_sm.p_wf_fixed_after, 0, 2},
    {"auto_level", &cfg_sm.p_auto_level_enabled, 0, 1},
    {"wf_speed", &cfg_sm.p_waterfall_speed, 1, 5},
    {"band_plan", &cfg_sm.p_band_plan, 0, 1},
    {"cluster_spots_wf", &cfg_sm.p_cluster_spots_wf, 0, 1},
    {"channel_marks", &cfg_sm.p_channel_marks, 0, 1},
    {"cluster_column", &cfg_sm.p_cluster_column, 0, 1},
    {"cluster_order", &cfg_sm.p_cluster_order, 0, 1},
    {"cluster_all_bands", &cfg_sm.p_cluster_all_bands, 0, 1},
    {"smeter_needle", &cfg_sm.p_smeter_needle, 0, 1},
    {"smeter_color", &cfg_sm.p_smeter_color, 0, 2},
    {"wf_palette", &cfg_sm.p_wf_palette, 0, 6},
    {"filter_color", &cfg_sm.p_filter_color, 0, 8},
    {"filter_shade", &cfg_sm.p_filter_shade, 0, 4},
    {"filter_shade_where", &cfg_sm.p_filter_shade_where, 0, 1},
    {"spectrum_line_color", &cfg_sm.p_spectrum_line_color, -1, 0xffffff},
    {"spectrum_fill_color", &cfg_sm.p_spectrum_fill_color, -1, 0xffffff},
    {"spectrum_fill_gradient", &cfg_sm.p_spectrum_fill_gradient, 0, 1},
    {"spectrum_fill_level", &cfg_sm.p_spectrum_fill_level, 0, 1},
    {"smeter_bar_color", &cfg_sm.p_smeter_bar_color, -1, 0xffffff},
    {"swr_color", &cfg_sm.p_swr_color, -1, 0xffffff},
    {"smeter_lamp", &cfg_sm.p_smeter_lamp, 0, 1},
    {"spectrum_show", &cfg_sm.p_spectrum_show, 0, 1},   /* live: main_screen.c follows them */
    {"spectrum_height", &cfg_sm.p_spectrum_height, 60, 160},
    {"digi_text_compact", &cfg_sm.p_digi_text_compact, 0, 1},
    {"knob_info", &cfg_sm.p_knob_info, 0, 1},
    {"buttons_hide", &cfg_sm.p_buttons_hide, 0, 3},     /* live: screen_main.c follows it */
    {"knob_lines_stay", &cfg_sm.p_knob_lines_stay, 0, 1},   /* live: knob_info.cpp follows it */
    {"knob_press_next", &cfg_sm.p_knob_press_next, 0, 1},   /* live: screen_main.c reads it at each press */
    {"panel_stripes", &cfg_sm.p_panel_stripes, 0, 1},   /* live: panel_stripes.c follows it */
    {"walkie", &cfg_sm.p_walkie, 0, 1},                 /* live: walkie.c follows it */
    {"walkie_wf", &cfg_sm.p_walkie_wf, 0, 1},           /* live: walkie.c looks at it ten times a second (#302) */
    {"speaker_off", &cfg_sm.p_speaker_off, 0, 1},       /* live: radio.c follows it */
    {"indep_vfo", &cfg_sm.p_indep_vfo, 0, 1},           /* Station: independent VFOs */
    {"mode_from_plan", &cfg_sm.p_mode_from_plan, 0, 1}, /* Station: the mode follows the band plan */
    {"band_region", &cfg_sm.p_band_region, 0, BP_PLAN_COUNT - 1},  /* Station: the band plan; live, screen_main.c */
    {"meteo_units", &cfg_sm.p_meteo_units, 0, 1},       /* Station: Weather units, the web Weather page (#315); live,
                                                         * dialog_meteo.c draws again */
    {"birdie_marks", &cfg_sm.p_birdie_marks, 0, 2},     /* Main screen: Birdie Cal's carriers */
    {"zoom_step_per_mode", &cfg_sm.p_zoom_step_per_mode, 0, 1},   /* Main screen: live, zoom_step_scope follows it */
    {"step_per_zoom", &cfg_sm.p_step_per_zoom, 0, 1},   /* Main screen (#132): live, step_zoom follows it */
    {"freq_step_lo", &cfg_sm.p_freq_step_lo, 0, FREQ_STEPS_N - 1},  /* Main screen: Tuning steps, read at each FST */
    {"freq_step_hi", &cfg_sm.p_freq_step_hi, 0, FREQ_STEPS_N - 1},
    {"power_display", &cfg_sm.p_power_display, 0, 3},  /* Main screen: live, clock.c reads it */
    {"callsign_show", &cfg_sm.p_callsign_show, 0, 1},  /* Main screen (#292): live, main_call.c follows it */
    {"cw_tune_place", &cfg_sm.p_cw_tune_place, 0, 1},  /* Main screen (#308): live, freq_strip.c follows it */
    {"tx_outside_bands", &cfg_sm.p_tx_outside_bands, 0, 1},   /* TX Cal (#121): live, radio.c, info_bar.c and
                                                                 * freq_strip.c follow it */
    {"tx_ranges", &cfg_sm.p_tx_ranges, TX_RANGES_BANDS, TX_RANGES_OWN},  /* TX Cal (#247): the same; Own list reads
                                                                           * its file first (disp_apply) */
    {"wspr_hop", &cfg_sm.p_wspr_hop, 0, 1},             /* WSPR band hopping (#190), the web Digital modes page: */
    {"wspr_bands", &cfg_sm.p_wspr_bands, 0, WSPR_HOP_MAX},   /* live, dialog_wspr.c reads them at each cycle */
#ifdef BOARD_X6200
    {"wr12", &cfg_sm.p_wr12, 0, 1},                     /* live: screen_main.c follows it; the X6100 has no row */
#endif
};

static const struct {
    const char    *name;
    params_bool_t *b;
} disp_bools[] = {
    {"wf_center_line", &params.waterfall_center_line},
    {"wf_zoom", &params.waterfall_zoom},
    {"wf_smooth", &params.waterfall_smooth_scroll},
    {"mag_freq", &params.mag_freq},
    {"icon_menus", &params.icon_menus},
    {"mag_info", &params.mag_info},
    {"mag_alc", &params.mag_alc},
    {"clock_12h", &params.clock_12h},
    {"spectrum_filled", &params.spectrum_filled},
    {"spectrum_peak", &params.spectrum_peak},
};

typedef struct {
    char    name[24];
    char    text[40];
    int32_t val;
} disp_set_t;

static bool get_int(cJSON *req, int32_t min, int32_t max, int32_t *out) {
    cJSON *v = cJSON_GetObjectItemCaseSensitive(req, "val");

    if (!cJSON_IsNumber(v) || v->valuedouble < min || v->valuedouble > max)
        return false;
    *out = (int32_t)v->valuedouble;
    return true;
}

/* LVGL thread */
static void disp_apply(void *arg) {
    disp_set_t *d = (disp_set_t *)arg;
    bool        tx = !strcmp(d->name, "tx_ranges") || !strcmp(d->name, "tx_outside_bands");

    if (!strcmp(d->name, "tx_ranges") && d->val == TX_RANGES_OWN) {
        cfg_tx_ranges_load();       /* the file as it is now, as Settings does (#247) */
        cfg_tx_ranges_changed();
    }
    for (auto &o : disp_ints)
        if (!strcmp(d->name, o.name))
            o.p->set(d->val);
    if (tx)
        cfg_api_flush_all();        /* where the radio may transmit: saved now, kept by a radio switched off at once */
    for (auto &o : disp_bools)
        if (!strcmp(d->name, o.name))
            params_bool_set(o.b, d->val);
    if (!strcmp(d->name, "wf_center_line"))
        waterfall_view_line_apply();    /* at once, not at the waterfall layer's next draw (a dial move) */
    if (!strcmp(d->name, "auto_level_offset")) {
        cfg_sm.p_auto_level_offset.set(d->val / 10.0f);
    } else if (!strcmp(d->name, "bright_normal")) {
        backlight_set_normal(d->val);       /* as Settings: the idle level not above it */
    } else if (!strcmp(d->name, "bright_idle")) {
        params_lock();
        params.brightness_idle = d->val;
        params_unlock(&params.dirty.brightness_idle);
    } else if (!strcmp(d->name, "bright_timeout")) {
        params_lock();
        params.brightness_timeout = screen_dim_set(params.brightness_timeout, d->val);   /* 0 Off (#271) */
        params_unlock(&params.dirty.brightness_timeout);
        backlight_tick();
    } else if (!strcmp(d->name, "screen_off_min")) {
        params_lock();
        params.screen_off_min = LV_CLAMP(0, d->val, 120);
        params_unlock(&params.dirty.screen_off_min);
        backlight_settings_changed();
    } else if (!strcmp(d->name, "screen_off_always")) {
        params_lock();
        params.screen_off_always = d->val != 0;
        params_unlock(&params.dirty.screen_off_always);
        backlight_settings_changed();
    } else if (!strcmp(d->name, "screen_saver")) {
        params_uint8_set(&params.screen_saver, d->val);
        backlight_settings_changed();
    } else if (!strcmp(d->name, "screen_saver_min")) {
        params_uint16_set(&params.screen_saver_min, d->val);
        backlight_settings_changed();
    } else if (!strcmp(d->name, "screen_saver_speed")) {
        params_uint8_set(&params.screen_saver_speed, d->val);
    } else if (!strcmp(d->name, "bright_buttons")) {
        backlight_set_buttons((buttons_light_t)d->val);
    } else if (!strcmp(d->name, "theme")) {
        /* as Settings: saved and applied live */
        params_str_set(&params.theme_name, d->text);
        params_flush();
        cfg_api_flush_all();
        main_screen_set_theme(d->text);
    }
}

static const char *disp_set(cJSON *req, disp_set_t *d) {
    cJSON *t = cJSON_GetObjectItemCaseSensitive(req, "text");
    if (!cJSON_IsString(t) || strlen(t->valuestring) >= sizeof(d->name))
        return "Invalid option";
    memset(d, 0, sizeof(*d));
    strcpy(d->name, t->valuestring);
    if (!strcmp(d->name, "theme")) {
        cJSON *n = cJSON_GetObjectItemCaseSensitive(req, "theme");

        if (radio_get_state() != RADIO_RX)
            return "Radio is transmitting";     /* the open app closes */
        if (walkie_on())
            return "Not in walkie mode";        /* its screen holds the buttons */
        char names[32][32];
        int  count = theme_list(names, 32);

        for (int i = 0; cJSON_IsString(n) && i < count; i++)
            if (!strcmp(n->valuestring, names[i])) {
                snprintf(d->text, sizeof(d->text), "%s", names[i]);
                return NULL;
            }
        return "Unknown theme";
    }
    int32_t min = 0, max = 1;
    bool    known = false;
    for (auto &o : disp_ints)
        if (!strcmp(d->name, o.name)) {
            min = o.min, max = o.max, known = true;
        }
    for (auto &o : disp_bools)
        if (!strcmp(d->name, o.name))
            known = true;
    if (!strcmp(d->name, "auto_level_offset"))
        min = -150, max = 150, known = true;   /* tenths of dB */
    if (!strcmp(d->name, "bright_normal") || !strcmp(d->name, "bright_idle"))
        min = SCREEN_BRIGHT_OFF, max = SCREEN_BRIGHT_MAX, known = true;
    if (!strcmp(d->name, "bright_timeout"))
        min = SCREEN_DIM_OFF, max = SCREEN_DIM_MAX_S, known = true;
    if (!strcmp(d->name, "bright_buttons"))
        min = 0, max = 2, known = true;
    if (!strcmp(d->name, "screen_off_min"))
        min = 0, max = 120, known = true;
    if (!strcmp(d->name, "screen_off_always"))
        min = 0, max = 1, known = true;
    if (!strcmp(d->name, "screen_saver"))
        min = 0, max = SCREEN_SAVER_LAST, known = true;
    if (!strcmp(d->name, "screen_saver_min"))
        min = 1, max = SCREEN_MIN_MAX, known = true;
    if (!strcmp(d->name, "screen_saver_speed"))
        min = 0, max = SAVER_SPEED_LAST, known = true;
    if (!known)
        return "Unknown option";
    if (!get_int(req, min, max, &d->val))
        return "Invalid value";
    return NULL;
}

/* The own TX list as read last (#247), for the web page's note: ',"tx_own_count":n,...' */
static int tx_own_fields(char *buf, size_t size) {
    tx_ranges_own_t st = tx_ranges_own_state();

    return snprintf(buf, size, ",\"tx_own_count\":%d,\"tx_own_bad\":%d,\"tx_own_first_bad\":%d,\"tx_own_missing\":%d",
                    st.count, st.bad, st.first_bad, st.missing ? 1 : 0);
}

static int disp_get(char *buf, size_t size) {
    int  l = snprintf(buf, size, "{\"t\":\"disp\"");
    char names[32][32];
    int  count = theme_list(names, 32);

    for (auto &o : disp_ints)
        l += snprintf(buf + l, size - l, ",\"%s\":%d", o.name, (int)o.p->get());
    for (auto &o : disp_bools)
        l += snprintf(buf + l, size - l, ",\"%s\":%d", o.name, o.b->x ? 1 : 0);
    l += snprintf(buf + l, size - l,
                  ",\"auto_level_offset\":%d,\"bright_normal\":%d,\"bright_idle\":%d,\"bright_timeout\":%d,"
                  "\"bright_buttons\":%d,\"screen_off_min\":%d,\"screen_off_always\":%d,\"screen_saver\":%d,"
                  "\"screen_saver_min\":%d,\"screen_saver_speed\":%d,\"theme\":\"%s\",\"themes\":[",
                  (int)lroundf(cfg_sm.p_auto_level_offset.get() * 10), params.brightness_normal, params.brightness_idle,
                  params.brightness_timeout, (int)params.brightness_buttons, params.screen_off_min, params.screen_off_always ? 1 : 0,
                  params.screen_saver.x, params.screen_saver_min.x, params.screen_saver_speed.x, params.theme_name.x);
    for (int i = 0; i < count && l < (int)size - 300; i++)   /* room for the band plan and the own list after them */
        l += snprintf(buf + l, size - l, "%s\"%s\"", i ? "," : "", names[i]);
    l += snprintf(buf + l, size - l, "]");
    /* The band plan in use and what Auto finds (the locator or the callsign: letters, digits and /) */
    const char *how;
    char        at[16];
    int         region = band_plan_auto(&how, at, sizeof(at));
    l += snprintf(buf + l, size - l, ",\"band_region_now\":%d,\"band_region_auto\":%d,\"band_region_how\":\"%s\","
                  "\"band_region_at\":\"%s\"", band_plan_now(), region, how, at);
    l += tx_own_fields(buf + l, size - l);
    l += snprintf(buf + l, size - l, "}\n");
    return l;
}

/* Ethernet (wifi.cpp): the saved profile and the adapter's state, checked as Settings checks them */
static const char *eth_keys[ETH_FIELDS] = {"ip", "mask", "gw", "dns"};

static int eth_get(char *buf, size_t size) {
    eth_info_t in;

    eth_get_info(&in);
    int l = snprintf(buf, size, "{\"t\":\"eth\",\"present\":%d,\"connected\":%d,\"state\":\"%s\",\"iface\":\"%s\","
                     "\"addr\":\"%s\",\"gateway\":\"%s\",\"dhcp\":%d",
                     in.present, in.connected, in.state, in.iface, in.addr, in.gw, in.cfg.dhcp);
    for (int i = 0; i < ETH_FIELDS; i++)
        l += snprintf(buf + l, size - l, ",\"%s\":\"%s\"", eth_keys[i], in.cfg.field[i]);
    l += snprintf(buf + l, size - l, "}\n");
    return l;
}

static const char *eth_set(cJSON *req, eth_cfg_t *cfg) {
    cJSON *dhcp = cJSON_GetObjectItemCaseSensitive(req, "dhcp");

    memset(cfg, 0, sizeof(*cfg));
    if (!cJSON_IsNumber(dhcp) && !cJSON_IsBool(dhcp))
        return "Invalid mode";
    cfg->dhcp = cJSON_IsTrue(dhcp) || (cJSON_IsNumber(dhcp) && dhcp->valueint);
    for (int i = 0; i < ETH_FIELDS; i++) {
        cJSON *v = cJSON_GetObjectItemCaseSensitive(req, eth_keys[i]);

        if (v && !cJSON_IsString(v))
            return "Invalid value";
        if (v && strlen(v->valuestring) >= sizeof(cfg->field[i]))
            return "Value too long";
        if (v)
            strcpy(cfg->field[i], v->valuestring);
    }
    return eth_check(cfg);
}

static void eth_apply_cb(void *arg) {
    eth_apply((eth_cfg_t *)arg);
}

/* WiFi (#17): each saved network's address, set as Ethernet's is */
static int wifi_nets_get(char *buf, size_t size) {
    wifi_net_t nets[WIFI_NETS_MAX];
    int        k = wifi_nets(nets, WIFI_NETS_MAX), l;
    cJSON     *o = cJSON_CreateObject();
    cJSON     *a = cJSON_AddArrayToObject(o, "nets");

    cJSON_AddStringToObject(o, "t", "wifi_nets");
    for (int i = 0; i < k; i++) {
        cJSON *n = cJSON_CreateObject();

        cJSON_AddStringToObject(n, "uuid", nets[i].uuid);
        cJSON_AddStringToObject(n, "name", nets[i].name);
        cJSON_AddBoolToObject(n, "active", nets[i].active);
        cJSON_AddBoolToObject(n, "dhcp", nets[i].cfg.dhcp);
        for (int f = 0; f < ETH_FIELDS; f++)
            cJSON_AddStringToObject(n, eth_keys[f], nets[i].cfg.field[f]);
        cJSON_AddItemToArray(a, n);
    }
    char *text = cJSON_PrintUnformatted(o);

    l = text ? snprintf(buf, size, "%s\n", text) : 0;
    free(text);
    cJSON_Delete(o);
    return l;
}

typedef struct {
    char      uuid[40];
    eth_cfg_t cfg;
} wifi_net_set_t;

static const char *wifi_net_set(cJSON *req, wifi_net_set_t *w) {
    cJSON     *uuid = cJSON_GetObjectItemCaseSensitive(req, "uuid");
    wifi_net_t net;

    if (!cJSON_IsString(uuid) || strlen(uuid->valuestring) >= sizeof(w->uuid))
        return "Invalid network";
    if (!wifi_net_get(uuid->valuestring, &net))
        return "That network is not saved on the radio";
    strcpy(w->uuid, uuid->valuestring);
    return eth_set(req, &w->cfg);
}

static void wifi_net_apply_cb(void *arg) {
    wifi_net_set_t *w = (wifi_net_set_t *)arg;

    wifi_net_apply(w->uuid, &w->cfg);
}

/* What the radio can do somewhere in [lo, hi] Hz (band_use: HF, the transverters that are on, the X6200's receive
 * ranges): the web Bands page checks a TX shift with it. Read only, answered from this thread */
static const char *band_use_get(cJSON *req, char *out, size_t size, int *l) {
    cJSON *lo = cJSON_GetObjectItemCaseSensitive(req, "lo");
    cJSON *hi = cJSON_GetObjectItemCaseSensitive(req, "hi");

    if (!cJSON_IsNumber(lo) || !cJSON_IsNumber(hi) || lo->valuedouble < -2e9 || hi->valuedouble > 2e9 ||
        lo->valuedouble > hi->valuedouble)
        return "Invalid range";
    *l = snprintf(out, size, "{\"t\":\"band_use\",\"use\":%d}\n",
                  (int)cfg_sm.band_use((int32_t)lo->valuedouble, (int32_t)hi->valuedouble));
    return NULL;
}

/* Whether the radio would transmit on hz, as every TX path asks it (cfg_tx_refusal_text: the TX ranges chosen, TX
 * outside ham bands, receive only, a transverter's range at its IF), and why not. band_use above is the hardware's
 * reach (HF 0.1-55 MHz transmits there, 27.185 too): the orc's txp-tx-ranges read that for the ranges' choices and
 * found CB "transmit" under Ham bands (12-05). Read only, nothing keyed; answered from this thread, as the remote's
 * PTT asks it from its own */
static const char *tx_use_get(cJSON *req, char *out, size_t size, int *l) {
    cJSON      *hz = cJSON_GetObjectItemCaseSensitive(req, "hz");
    char        no[128];
    const char *why;

    if (!cJSON_IsNumber(hz) || hz->valuedouble < 1 || hz->valuedouble > 2e9)
        return "Invalid frequency";
    why = cfg_tx_refusal_text((int32_t)hz->valuedouble, no, sizeof(no));

    cJSON *a = cJSON_CreateObject();
    if (!a)
        return "Out of memory";
    cJSON_AddStringToObject(a, "t", "tx_use");
    cJSON_AddNumberToObject(a, "tx", why ? 0 : 1);
    cJSON_AddStringToObject(a, "no", why ? why : "");
    char *text = cJSON_PrintUnformatted(a);
    cJSON_Delete(a);
    if (!text)
        return "Out of memory";
    *l = snprintf(out, size, "%s\n", text);
    free(text);
    return NULL;
}

/* The web Bands page's TX shift for the band the radio is on: written in the database by the web server, which the
 * GUI reads at a band switch only, so up to v0.3.12.49 the shift came only once the radio left the band and came back
 * (found by the orc's txp-shift-setting, 12-04). Applied on the LVGL thread, where the band id is current */
typedef struct {
    int32_t id, hz;
} band_shift_t;

static void band_shift_apply(void *arg) {
    const band_shift_t *b = (const band_shift_t *)arg;

    if (cfg_sm.current_band_id() == b->id && cfg_sm.p_band_tx_shift.get() != b->hz)
        cfg_sm.tx_shift_set(b->hz);
}

static const char *band_shift_set(cJSON *req, band_shift_t *b) {
    cJSON *id = cJSON_GetObjectItemCaseSensitive(req, "id");
    cJSON *hz = cJSON_GetObjectItemCaseSensitive(req, "hz");

    if (!cJSON_IsNumber(id) || !cJSON_IsNumber(hz) || id->valuedouble < 0 || id->valuedouble > 1e6 ||
        fabs(hz->valuedouble) > SettingsManager::TX_SHIFT_MAX)
        return "Invalid shift";
    b->id = (int32_t)id->valuedouble;
    b->hz = (int32_t)hz->valuedouble;
    return NULL;
}

/* The lists the band keys of PSK, Olivia and JTTY step through (digi_freqs.c): the band plan in use (bp_plan_t), its
 * region, and for each of the three types every dial frequency with 1 for the user's own. The web Digital modes page
 * shows them beside the user's rows, the region and the built-in lists being the GUI's alone. Answered from this
 * thread: the table's statements have their locks, the database connection is serialized (params/db.c) */
static const cfg_digital_type_t digi_types[] = {CFG_DIG_TYPE_PSK, CFG_DIG_TYPE_OLIVIA, CFG_DIG_TYPE_JTTY};

/* Each entry at most "[2147483647,1]," */
static_assert(sizeof(digi_types) / sizeof(digi_types[0]) * (DIGI_FREQS_MAX * 15 + 8) + 96 < OUT_SIZE,
              "the digi_lists answer may not fit");

static int digi_lists_get(char *buf, size_t size) {
    int l = snprintf(buf, size, "{\"t\":\"digi_lists\",\"plan\":%d,\"region\":%d,\"lists\":{", band_plan_now(),
                     band_plan_region());

    for (size_t t = 0; t < sizeof(digi_types) / sizeof(digi_types[0]); t++) {
        digi_freq_t list[DIGI_FREQS_MAX];
        int         n = digi_freqs_get(digi_types[t], list, DIGI_FREQS_MAX);

        l += snprintf(buf + l, size - l, "%s\"%d\":[", t ? "," : "", (int)digi_types[t]);
        for (int i = 0; i < n; i++)
            l += snprintf(buf + l, size - l, "%s[%d,%d]", i ? "," : "", (int)list[i].freq, list[i].own ? 1 : 0);
        l += snprintf(buf + l, size - l, "]");
    }
    l += snprintf(buf + l, size - l, "}}\n");
    return l;
}

/* LVGL thread, the socket's thread waiting (scheduler_call): the own list read again from the file the web server
 * wrote, and what follows the TX ranges told */
static void tx_ranges_read_cb(void *arg) {
    (void)arg;
    cfg_tx_ranges_load();
    cfg_tx_ranges_changed();
}

/* Wavelog's live link (#245): a click on a spot tunes the radio on the LVGL thread, this thread waiting for whether it
 * did (wavelog_cat_tune) */
typedef struct {
    int32_t     hz;
    int         mode;
    const char *err;
} tune_req_t;

static void tune_cb(void *arg) {
    tune_req_t *t = (tune_req_t *)arg;

    t->err = wavelog_cat_tune(t->hz, t->mode);
}

/* ---- The direction finder's web page (app_df.c) ---- */

typedef struct {
    char   key[16];
    double val;
    int    rc;
} df_set_t;

static void df_set_cb(void *arg) {
    df_set_t *d = (df_set_t *)arg;
    d->rc = app_df_web_set(d->key, d->val);
}

static void df_run_on_cb(void *arg) {
    (void)arg;
    app_df_web_run(true);
}

static void df_run_off_cb(void *arg) {
    (void)arg;
    app_df_web_run(false);
}

/* A setting from the web page: the key checked here, the value by page I on the LVGL thread (scheduler_call waits) */
static const char *df_set(cJSON *req) {
    cJSON   *k = cJSON_GetObjectItem(req, "key"), *v = cJSON_GetObjectItem(req, "val");
    df_set_t d = {};

    if (!cJSON_IsString(k) || strlen(k->valuestring) >= sizeof(d.key)) return "Bad key";
    if (v && !cJSON_IsNumber(v)) return "Bad value";
    snprintf(d.key, sizeof(d.key), "%s", k->valuestring);
    d.val = v ? v->valuedouble : 0;
    d.rc  = -1;
    if (!scheduler_call(df_set_cb, &d)) return "Busy, try again";
    return d.rc ? "Not a setting, or out of range" : NULL;
}

static const char *tune(cJSON *req) {
    cJSON     *hz   = cJSON_GetObjectItemCaseSensitive(req, "hz");
    cJSON     *mode = cJSON_GetObjectItemCaseSensitive(req, "mode");
    tune_req_t t;

    if (!cJSON_IsNumber(hz) || hz->valuedouble < 0 || hz->valuedouble > 2e9 ||
        hz->valuedouble != std::floor(hz->valuedouble))
        return "Invalid frequency";
    t.hz   = (int32_t)hz->valuedouble;
    t.mode = cJSON_IsString(mode) ? wavelog_cat_mode(mode->valuestring) : -1;
    t.err  = NULL;
    if (t.mode < 0)
        return "Invalid mode";
    if (!scheduler_call(tune_cb, &t))
        return "Busy, try again";
    return t.err;
}

/* Settings > Keys for the web's Keys page (#111): the lists, what each key does */
static int keys_list(char *buf, size_t size, const char *name, const key_action_t *list, size_t n) {
    int l = snprintf(buf, size, ",\"%s\":[", name);

    for (size_t i = 0; i < n && l < (int)size - 64; i++) {
        const char *s = list[i].label;
        int         len = (int)strlen(s);

        while (*s == ' ') s++, len--;
        while (len > 0 && s[len - 1] == ' ') len--;
        l += snprintf(buf + l, size - l, "%s[%d,\"%.*s\"]", i ? "," : "", (int)list[i].action, len, s);
    }
    return l + snprintf(buf + l, size - l, "]");
}

static int keys_get(char *buf, size_t size) {
    int l = snprintf(buf, size, "{\"t\":\"keys\"");

    l += keys_list(buf + l, size - l, "actions", key_front_actions, key_front_n);
    l += keys_list(buf + l, size - l, "mic_actions", key_mic_actions, key_mic_n);
    for (int part = 0; part < 2; part++) {
        size_t from = part ? KEY_ROWS_FRONT : 0, to = part ? key_rows_n : KEY_ROWS_FRONT;

        l += snprintf(buf + l, size - l, ",\"%s\":[", part ? "mic" : "page");
        for (size_t i = from; i < to && l < (int)size - 96; i++)
            l += snprintf(buf + l, size - l, "%s{\"id\":\"%s\",\"label\":\"%s\",\"val\":%d}", i > from ? "," : "",
                          key_rows[i].id, key_rows[i].label, (int)*key_rows[i].val);
        l += snprintf(buf + l, size - l, "]");
    }
    l += snprintf(buf + l, size - l, ",\"top\":[");
    for (size_t i = 0; i < key_top_n && l < (int)size - 160; i++)
        l += snprintf(buf + l, size - l, "%s{\"id\":\"%s\",\"name\":\"%s\",\"own_press\":\"%s\",\"own_hold\":\"%s\","
                      "\"press\":%d,\"hold\":%d}", i ? "," : "", key_top[i].id, key_top[i].name, key_top[i].own_press,
                      key_top[i].own_hold, (int)key_top_get(i, false), (int)key_top_get(i, true));
    l += snprintf(buf + l, size - l, "],\"user\":[");
    for (int i = 0; i < 5; i++)
        l += snprintf(buf + l, size - l, "%s%d", i ? "," : "", (int)cfg_user_key[i]->get());
    l += snprintf(buf + l, size - l, "],\"lock_per_band\":%d}\n", (int)cfg_sm.p_lock_per_band.get());
    return l;
}

typedef struct {
    char    key[24];
    int32_t val;
} keys_set_t;

/* LVGL thread: as Settings applies it */
static void keys_apply(void *arg) {
    keys_set_t *k = (keys_set_t *)arg;

    if (!strcmp(k->key, "reset_top")) {
        key_top_reset();
    } else if (!strcmp(k->key, "lock_per_band")) {
        cfg_sm.p_lock_per_band.set(k->val);
    } else if (!strncmp(k->key, "user_f", 6)) {
        cfg_user_key[k->key[6] - '1']->set(k->val);
    } else if (!strncmp(k->key, "press_", 6) || !strncmp(k->key, "hold_", 5)) {
        bool        held = k->key[0] == 'h';
        const char *id = k->key + (held ? 5 : 6);

        for (size_t i = 0; i < key_top_n; i++)
            if (!strcmp(id, key_top[i].id)) key_top_set(i, held, k->val);
    } else {
        for (size_t i = 0; i < key_rows_n; i++)
            if (!strcmp(k->key, key_rows[i].id)) key_row_set(i, k->val);
    }
}

/* What the name and the value may be: the lists the radio's Settings offers */
static const char *keys_set(cJSON *req, keys_set_t *k) {
    cJSON *t = cJSON_GetObjectItemCaseSensitive(req, "key");

    if (!cJSON_IsString(t) || strlen(t->valuestring) >= sizeof(k->key))
        return "Invalid key";
    memset(k, 0, sizeof(*k));
    strcpy(k->key, t->valuestring);
    if (!strcmp(k->key, "reset_top"))
        return NULL;
    if (!get_int(req, -1, 255, &k->val))
        return "Invalid value";
    if (!strcmp(k->key, "lock_per_band"))
        return k->val == 0 || k->val == 1 ? NULL : "Invalid value";
    if (!strncmp(k->key, "user_f", 6)) {
        if (k->key[6] < '1' || k->key[6] > '5' || k->key[7])
            return "Invalid key";
        return key_action_ok(key_front_actions, key_front_n, k->val) ? NULL : "Not an action of the list";
    }
    if (!strncmp(k->key, "press_", 6) || !strncmp(k->key, "hold_", 5)) {
        const char *id = k->key + (k->key[0] == 'h' ? 5 : 6);

        for (size_t i = 0; i < key_top_n; i++)
            if (!strcmp(id, key_top[i].id))
                return k->val == KEY_OWN || key_action_ok(key_front_actions, key_front_n, k->val)
                           ? NULL : "Not an action of the list";
        return "Unknown key";
    }
    for (size_t i = 0; i < key_rows_n; i++)
        if (!strcmp(k->key, key_rows[i].id)) {
            size_t              n;
            const key_action_t *list = key_row_actions(i, &n);

            return key_action_ok(list, n, k->val) ? NULL : "Not an action of the list";
        }
    return "Unknown key";
}

/* The web Flights and Weather pages: where the radio is, read on the LVGL thread (the locator is a setting), this
 * thread waiting */
typedef struct {
    double      lat, lon;
    const char *src;
    bool        ok;
    char        place[METEO_PLACE_MAX];     /* the place typed for the weather, "" none */
} pos_req_t;

static void pos_cb(void *arg) {
    pos_req_t *p = (pos_req_t *)arg;

    p->ok = meteo_position(&p->lat, &p->lon, &p->src);
    snprintf(p->place, sizeof(p->place), "%s", cfg_sm.p_meteo_place.get().c_str());
}

static const char *pos_get(char *out, size_t size, int *l) {
    pos_req_t   p = {0, 0, "", false, ""};
    char        cc[3];
    cJSON      *o;
    char       *text;

    if (!scheduler_call(pos_cb, &p))
        return "Busy, try again";
    o = cJSON_CreateObject();
    cJSON_AddStringToObject(o, "t", "pos");
    if (p.ok) {
        cJSON_AddNumberToObject(o, "lat", p.lat);
        cJSON_AddNumberToObject(o, "lon", p.lon);
    }
    cJSON_AddStringToObject(o, "src", p.ok ? p.src : "");
    cJSON_AddStringToObject(o, "place", p.place);
    cJSON_AddStringToObject(o, "cc", country_code(cc));
    cJSON_AddStringToObject(o, "country", country_name(country_now()));
    cJSON_AddStringToObject(o, "lang", i18n_code()[0] ? i18n_code() : "en");
    cJSON_AddNumberToObject(o, "notices", cfg_sm.p_meteo_alerts.get());
    cJSON_AddNumberToObject(o, "units", cfg_sm.p_meteo_units.get());
    text = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    if (!text)
        return "No memory";
    *l = snprintf(out, size, "%s\n", text);
    free(text);
    return NULL;
}

/* The answer to one request line */
static int handle_line(const char *line, char *out, size_t size) {
    cJSON      *req  = cJSON_Parse(line);
    cJSON      *name = cJSON_GetObjectItemCaseSensitive(req, "cmd");
    const char *err  = NULL;
    int         l    = 0;

    if (!cJSON_IsString(name)) {
        err = "Bad request";
    } else if (!strcmp(name->valuestring, "disp_get")) {
        l = disp_get(out, size);
    } else if (!strcmp(name->valuestring, "disp_set")) {
        disp_set_t d;
        /* Answered once applied, so "ok" is the page's "Applied on the radio" and a GET after it reads the new value
         * (queued only, the X6200's wr12 read 0 just after a set to 1, 2026-12-04). The theme stays queued: its
         * screen is built again, longer than the web server waits for the answer */
        if (!(err = disp_set(req, &d)) &&
            !(strcmp(d.name, "theme") ? scheduler_call(disp_apply, &d) : scheduler_put(disp_apply, &d, sizeof(d))))
            err = "Busy, try again";    /* not "ok" for a change that will not happen (audit A21) */
    } else if (!strcmp(name->valuestring, "eth_get")) {
        l = eth_get(out, size);
    } else if (!strcmp(name->valuestring, "eth_set")) {
        eth_cfg_t cfg;
        if (!(err = eth_set(req, &cfg)) && !scheduler_put(eth_apply_cb, &cfg, sizeof(cfg)))
            err = "Busy, try again";
    } else if (!strcmp(name->valuestring, "wifi_nets")) {
        l = wifi_nets_get(out, size);
        if (!l)
            err = "Out of memory";
    } else if (!strcmp(name->valuestring, "wifi_net_set")) {
        wifi_net_set_t w;
        if (!(err = wifi_net_set(req, &w)) && !scheduler_put(wifi_net_apply_cb, &w, sizeof(w)))
            err = "Busy, try again";
    } else if (!strcmp(name->valuestring, "band_use")) {
        err = band_use_get(req, out, size, &l);
    } else if (!strcmp(name->valuestring, "tx_use")) {
        err = tx_use_get(req, out, size, &l);
    } else if (!strcmp(name->valuestring, "band_shift")) {
        band_shift_t b;
        if (!(err = band_shift_set(req, &b)) && !scheduler_call(band_shift_apply, &b))
            err = "Busy, try again";
    } else if (!strcmp(name->valuestring, "digi_lists")) {
        l = digi_lists_get(out, size);
    } else if (!strcmp(name->valuestring, "radio_get")) {
        l = wavelog_cat_state(out, size);
    } else if (!strcmp(name->valuestring, "tune")) {
        err = tune(req);
    } else if (!strcmp(name->valuestring, "df_get")) {
        l = app_df_web_json(out, size);
        if (l < 0) {
            l   = 0;
            err = "Too long";
        }
    } else if (!strcmp(name->valuestring, "df_set")) {
        err = df_set(req);
    } else if (!strcmp(name->valuestring, "df_run")) {
        cJSON *on = cJSON_GetObjectItem(req, "on");
        if (!scheduler_put_noargs(cJSON_IsTrue(on) || (cJSON_IsNumber(on) && on->valuedouble != 0) ? df_run_on_cb
                                                                                                : df_run_off_cb))
            err = "Busy, try again";
    } else if (!strcmp(name->valuestring, "keys_get")) {
        l = keys_get(out, size);
    } else if (!strcmp(name->valuestring, "keys_set")) {
        keys_set_t k;
        /* Answered once applied, as disp_set: Keys' Reset reads the lists again at its "ok" */
        if (!(err = keys_set(req, &k)) && !scheduler_call(keys_apply, &k))
            err = "Busy, try again";
    } else if (!strcmp(name->valuestring, "pos_get")) {
        err = pos_get(out, size, &l);
    } else if (!strcmp(name->valuestring, "tx_ranges_read")) {
        if (!scheduler_call(tx_ranges_read_cb, NULL)) {
            err = "Busy, try again";
        } else {
            l = snprintf(out, size, "{\"t\":\"tx_ranges\"");
            l += tx_own_fields(out + l, size - l);
            l += snprintf(out + l, size - l, "}\n");
        }
    } else {
        err = "Unknown command";
    }
    cJSON_Delete(req);
    if (err)
        return snprintf(out, size, "{\"t\":\"err\",\"err\":\"%s\"}\n", err);
    return l ? l : snprintf(out, size, "{\"t\":\"ok\"}\n");
}

/* One request per connection: a line in, a line out, the socket closes */
static void serve(int fd) {
    char   in[IN_SIZE], out[OUT_SIZE];   /* disp_get: every option, the themes' names, the band plan, the own list */
    size_t n = 0;
    struct timeval tv = {3, 0};

    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    while (n < sizeof(in) - 1) {
        ssize_t r = recv(fd, in + n, sizeof(in) - 1 - n, 0);
        if (r <= 0)
            break;
        n += r;
        if (memchr(in, '\n', n))
            break;
    }
    in[n] = 0;
    char *nl = strchr(in, '\n');
    if (nl) {
        *nl  = 0;
        int l = handle_line(in, out, sizeof(out));
        if (l > 0 && l < (int)sizeof(out))
            send(fd, out, l, MSG_NOSIGNAL);
    }
    close(fd);
}

static void *server_thread(void *arg) {
    int listen_fd = *(int *)arg;

    while (true) {
        int fd = accept4(listen_fd, NULL, NULL, SOCK_CLOEXEC);
        if (fd < 0) {
            if (errno != EINTR)
                usleep(100000);
            continue;
        }
        serve(fd);
    }
    return NULL;
}

void cfg_socket_init(void) {
    static int         fd;
    struct sockaddr_un addr = {};
    pthread_t          th;

    unlink(SOCK_PATH);
    fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    addr.sun_family = AF_UNIX;
    strncpy(addr.sun_path, SOCK_PATH, sizeof(addr.sun_path) - 1);
    if (fd < 0 || bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0 || listen(fd, 4) < 0) {
        LV_LOG_ERROR("cfg_socket: can't listen on %s", SOCK_PATH);
        if (fd >= 0)
            close(fd);
        return;
    }
    chmod(SOCK_PATH, 0666);
    pthread_create(&th, NULL, server_thread, &fd);
    pthread_detach(th);
}
