/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  Xiegu X6100 LVGL GUI
 *
 *  CW receiver: Morse to text.
 */

#include "morse_text.h"

#include <cstdio>
#include <ctime>

#include "morse_code.h"

namespace cw {

void MorseText::emit(const char *text, bool own) {
    if (out_)
        out_(text, own);
}

void MorseText::flush() {
    if (len_ > 0) {
        code_[len_] = '\0';
        const char *t = too_long_ ? nullptr : morse_to_text(code_);
        if (!t) {
            /* the elements it was, for a misread: the trainer's six-element '.' and ',' came out <?> at the start of
             * an answer on both radios (12-05, 12-06) and read right later in a group. Once a second at most: noise
             * makes them all the time */
            static time_t said;
            time_t        now = time(nullptr);

            if (now != said) {
                said = now;
                fprintf(stderr, "cw decoder: no character for '%s'%s%s\n", code_, too_long_ ? " (too long)" : "",
                        own_code_ ? " (own keying)" : "");
            }
        }
        emit(t ? t : "<?>", own_code_);
        space_ = false;
    }
    len_      = 0;
    too_long_ = false;
    own_code_ = false;
}

void MorseText::put(Sym s) {
    switch (s) {
        case SYM_DIT:
        case SYM_DAH:
            if (len_ < MAX_CODE)
                code_[len_++] = s == SYM_DIT ? '.' : '-';
            else
                too_long_ = true;
            if (own_left_ > 0) {
                own_ended_ = --own_left_ == 0;
                own_run_   = true;
                own_code_  = true;
            }
            break;

        case SYM_CHAR_GAP:
            flush();
            break;

        case SYM_WORD_GAP:
            flush();
            if (own_run_)
                own(0);
            if (!space_) {
                emit(" ", false);
                space_ = true;
            }
            break;

        default:
            break;
    }
}

} // namespace cw
