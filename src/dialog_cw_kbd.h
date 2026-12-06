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
/* The head's text as drawn, "CW KEYBOARD - 20 WPM" ("" closed): for tests (the remote's cfg? cwk_head), where reading
 * the screen misread the pixel font. Any thread */
void dialog_cw_kbd_head(char *out, size_t n);


#ifdef __cplusplus
}
#endif
