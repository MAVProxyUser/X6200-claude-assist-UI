/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  GoldCorpHF - the bench's file player: a /tmp/bench_*.wav on this radio's speaker, or heard by the apps in place of
 *  the receiver (bench_player.c)
 */

#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Played on the speaker through the base's play mode, on a thread of its own: false for any other path, a file not
 * yet ended, or the radio transmitting. Any thread */
bool bench_player_start(const char *path);
/* Ended at once (the queued audio dropped) */
void bench_player_stop(void);
/* A file is playing */
bool bench_player_busy(void);

/* The receiver feed: a /tmp/bench_*.wav, mono at AUDIO_CAPTURE_RATE, heard by every app in place of the receiver's
 * audio from the next capture block (false for any other path or file). A file fed before is dropped. Any thread */
bool bench_rxwav_start(const char *path);
/* The receiver again at once */
void bench_rxwav_stop(void);
/* A file is fed */
bool bench_rxwav_busy(void);
/* The capture's thread: n samples of the file into out (zeros past its end, which ends the feed); false when none
 * came (nothing fed, or it had ended) and out is left for the receiver's own */
bool bench_rxwav_fill(int16_t *out, size_t n);
