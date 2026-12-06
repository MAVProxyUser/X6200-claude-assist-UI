#pragma once

#include "dialog.h"

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

extern dialog_t *dialog_cw_trainer;

/* Learn mode: the group being played or keyed back ("" when none). For tests. */
const char *dialog_cw_trainer_target(void);
/* Where the round is: "closed" (not open), "due" (Start or Replay pressed, the group a moment away), "ready",
 * "playing" (the group or call keyed), "listen" (your turn), "result". For tests (the remote's cfg? cwt_state) */
const char *dialog_cw_trainer_state(void);
/* The hint line's text as shown ("" when closed), and what the trainer heard of the answer ('*' a sign that is not a
 * character): for tests (the remote's cfg? cwt_hint, cwt_heard), where reading the screen misread the pixel font */
void        dialog_cw_trainer_hint(char *out, size_t n);
const char *dialog_cw_trainer_heard(void);
/* At the start, before the GUI goes back where it was: KEY Train and the mode the trainer found, given back if the GUI
 * went down with it open (its Train and CW are kept in the settings) */
void        dialog_cw_trainer_give_back(void);

#ifdef __cplusplus
}
#endif
