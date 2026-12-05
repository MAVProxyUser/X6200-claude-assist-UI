/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 */

#pragma once

#include "dialog.h"

#ifdef __cplusplus
extern "C" {
#endif

extern dialog_t *dialog_cw_kbd;

/* The remote's "type TEXT": typed into the open CW Keyboard and sent, as a keyboard's; false with it shut */
bool dialog_cw_kbd_type(const char *text);


#ifdef __cplusplus
}
#endif
