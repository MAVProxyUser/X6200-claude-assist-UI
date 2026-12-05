/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  Xiegu X6100 LVGL GUI - Bands: the band overview of Field Ops as an app of its own
 */

#pragma once

#include "dialog.h"

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

extern dialog_t *dialog_bands;

/* The rows as drawn, for the bench ("bandsapp?"): {"sel":N,"best":N,"rows":[[word,level,cluster,rbn,heard,snr],..]}
 * by band (160m .. 6m), "" while the app is closed. Any thread */
void dialog_bands_shown(char *out, size_t n);

#ifdef __cplusplus
}
#endif
