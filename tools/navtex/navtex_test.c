/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  GoldCorpHF - host test of the NAVTEX app's receivers on audio made here as the radio hands it to them: 100 Bd FSK
 *  centred on 1000 Hz (B, the higher tone, 1085 Hz; Y 915 Hz), mono. src/navtex/sitorb.c (SITOR-B, CCIR 476 FEC) reads
 *  a NAVTEX message back whole: phasing (REP in the DX places, ALPHA in the RX ones), the text with its letters and
 *  figures shifts, each character twice, its RX copy 35 bits after the DX one, ALPHAs at the end. src/navtex/dsc.c
 *  (MF/HF DSC, ITU-R M.493), fed the same demodulator's bits as navtex_window.c feeds it, reads an all-ships safety
 *  call back: its format, category, self-ID and telecommand, the ECC good. Each clean, in noise and 15 Hz off tune;
 *  and the call as the window hears it after the Mode key: one demodulator through a NAVTEX message, then 25 s
 *  quiet, then the call, at three starts where its timing loop once lost it.
 *      make                                        the checks
 *      ./navtex_test wav navtex|dsc OUT.wav RATE   the same audio (clean) as a 16-bit WAV at RATE: the bench's
 *                                                  navtex-dsc feeds it to the radios in place of their receivers
 */

#include "../../src/navtex/dsc.h"
#include "../../src/navtex/sitorb.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RATE       11025    /* the NAVTEX window's audio (the WeFax stream) */
#define BAUD       100.0
#define TONE_B     1085.0   /* the higher tone: a CCIR 476 one, a DSC B (0) */
#define TONE_Y     915.0
#define LEVEL      0.5

/* The message sent, and what the receiver prints of it (CR dropped). No one's name or place: the bench's own */
#define NAVTEX_TEXT "ZCZC QA01\r\nBENCH TEST 1 OF THE NAVTEX RECEIVER, 12345.\r\nNNNN\r\n"
#define NAVTEX_READ "ZCZC QA01\nBENCH TEST 1 OF THE NAVTEX RECEIVER, 12345.\nNNNN"
#define DSC_FROM    "123456789"     /* MID 123: no country's */

/* ---- audio ---------------------------------------------------------------------------------------------------- */

typedef struct {
    float  *x;
    size_t  n, cap;
    double  rate, phase, offset_hz;
    long    bits;           /* bits so far; bit k ends at sample start + llround(k * rate / BAUD) */
    size_t  start;          /* the first bit's first sample */
} fsk_t;

static void put(fsk_t *s, float v) {
    if (s->n == s->cap) {
        s->cap = s->cap ? 2 * s->cap : 65536;
        s->x   = realloc(s->x, s->cap * sizeof(float));
        if (!s->x) exit(3);
    }
    s->x[s->n++] = v;
}

static void quiet(fsk_t *s, double secs) {
    for (long i = lround(secs * s->rate); i > 0; i--) put(s, 0);
    s->start = s->n;
    s->bits  = 0;
}

/* One bit of continuous-phase FSK: B (the higher tone) or Y */
static void bit(fsk_t *s, int b) {
    double f   = (b ? TONE_B : TONE_Y) + s->offset_hz;
    size_t end = s->start + (size_t)llround(++s->bits * s->rate / BAUD);

    while (s->n < end) {
        put(s, (float)(LEVEL * sin(s->phase)));
        s->phase = fmod(s->phase + 2 * M_PI * f / s->rate, 2 * M_PI);
    }
}

/* Gaussian noise of sigma over the whole signal (a fixed seed: the same every run) */
static void noise(fsk_t *s, double sigma) {
    uint64_t r = 0x9e3779b97f4a7c15ULL;

    for (size_t i = 0; i < s->n; i += 2) {
        double u[2];
        for (int k = 0; k < 2; k++) {
            r ^= r << 13, r ^= r >> 7, r ^= r << 17;
            u[k] = ((r >> 11) + 0.5) / 9007199254740992.0;
        }
        double m = sigma * sqrt(-2 * log(u[0]));
        s->x[i] += (float)(m * cos(2 * M_PI * u[1]));
        if (i + 1 < s->n) s->x[i + 1] += (float)(m * sin(2 * M_PI * u[1]));
    }
}

/* ---- NAVTEX: SITOR-B, CCIR 476 FEC --------------------------------------------------------------------------- */

#define C_LTRS  0x5a
#define C_FIGS  0x36
#define C_ALPHA 0x0f
#define C_REP   0x66
#define PHASING 16      /* phasing characters before the text (2.2 s) */
#define ENDING  6       /* ALPHAs after it */

static const struct {
    unsigned char code;
    char          ltr, fig;
} ccir476[] = {
    {0x17, 'J', '\''}, {0x1b, 'F', '!'}, {0x1d, 'C', ':'}, {0x1e, 'K', '('},  {0x27, 'W', '2'}, {0x2b, 'Y', '6'},
    {0x2d, 'P', '0'},  {0x2e, 'Q', '1'}, {0x35, 'G', '&'}, {0x39, 'M', '.'},  {0x3a, 'X', '/'}, {0x3c, 'V', ';'},
    {0x47, 'A', '-'},  {0x4b, 'S', 7},   {0x4d, 'I', '8'}, {0x4e, 'U', '7'},  {0x53, 'D', '$'}, {0x55, 'R', '4'},
    {0x56, 'E', '3'},  {0x59, 'N', ','}, {0x63, 'Z', '"'}, {0x65, 'L', ')'},  {0x69, 'H', '#'}, {0x71, 'O', '9'},
    {0x72, 'B', '?'},  {0x74, 'T', '5'},
};

/* The text as CCIR 476 codes with its shifts (LTRS first); its count */
static int navtex_codes(const char *text, unsigned char *out, int max) {
    int n = 0, figs = 0;

    out[n++] = C_LTRS;
    for (const char *p = text; *p && n < max - 2; p++) {
        if (*p == ' ') { out[n++] = 0x5c; continue; }
        if (*p == '\n') { out[n++] = 0x6c; continue; }
        if (*p == '\r') { out[n++] = 0x78; continue; }
        for (size_t i = 0; i < sizeof(ccir476) / sizeof(ccir476[0]); i++) {
            if (*p == ccir476[i].ltr) {
                if (figs) out[n++] = C_LTRS, figs = 0;
                out[n++] = ccir476[i].code;
                break;
            }
            if (*p == ccir476[i].fig) {
                if (!figs) out[n++] = C_FIGS, figs = 1;
                out[n++] = ccir476[i].code;
                break;
            }
        }
    }
    return n;
}

/* The emission: slot s (7 bits, bit 0 first, 1 = B) carries the DX copy of character s/2 when even, the RX copy of
 * character (s - 5) / 2 when odd; before the text REP (DX) and ALPHA (RX), after it ALPHA */
static void navtex_signal(fsk_t *s, const char *text) {
    unsigned char c[512];
    int           n = navtex_codes(text, c, sizeof(c)), slots = 2 * (PHASING + n + ENDING) + 5;

    for (int sl = 0; sl < slots; sl++) {
        int dx   = sl % 2 == 0;
        int k    = (dx ? sl : sl - 5) / 2 - PHASING;     /* sl 1, 3: negative too */
        int code = k < 0 ? (dx ? C_REP : C_ALPHA) : k < n ? c[k] : C_ALPHA;

        for (int i = 0; i < 7; i++) bit(s, code >> i & 1);
    }
}

/* ---- DSC: ITU-R M.493 ------------------------------------------------------------------------------------------ */

#define DOTS    200     /* the dot pattern's bits (HF/MF) */

/* A 10-bit symbol, Y = 1: 7 information bits LSB first, then the count of B (0) elements in them, MSB first */
static void dsc_symbol(fsk_t *s, int info) {
    int y[10], zeros = 7 - __builtin_popcount(info & 0x7f);

    for (int j = 0; j < 7; j++) y[j] = info >> j & 1;
    for (int j = 0; j < 3; j++) y[7 + j] = zeros >> (2 - j) & 1;
    for (int j = 0; j < 10; j++) bit(s, !y[j]);     /* Y is the lower tone */
}

/* An all-ships call (format 116), safety (108), from DSC_FROM, test call (118), no second telecommand, no frequency:
 * the dot pattern, phasing (DX 125 at 0, 2..10; RX 111..104 at 1, 3..15), then from position 12 each character's DX
 * copy and its RX copy 5 positions later: the format twice, the message, EOS 127, the ECC, EOS twice more */
static void dsc_signal(fsk_t *s) {
    int msg[] = {108, 12, 34, 56, 78, 90, 118, 126, 126, 126, 126};
    int c[32], n = 0, ecc;

    c[n++] = 116;
    c[n++] = 116;
    ecc    = 116;
    for (size_t i = 0; i < sizeof(msg) / sizeof(msg[0]); i++) {
        c[n++] = msg[i];
        ecc ^= msg[i];
    }
    c[n++] = 127;
    ecc ^= 127;
    c[n++] = ecc;
    c[n++] = 127;
    c[n++] = 127;

    for (int i = 0; i < DOTS; i++) bit(s, i & 1);
    for (int p = 0; p <= 12 + 2 * (n - 1) + 5; p++) {
        int v;
        if (p % 2 == 0)
            v = p <= 10 ? 125 : (p - 12) / 2 < n ? c[(p - 12) / 2] : 127;
        else
            v = p <= 15 ? 111 - p / 2 : c[(p - 17) / 2];
        dsc_symbol(s, v);
    }
}

/* ---- the receivers ------------------------------------------------------------------------------------------- */

static char        text[4096];
static size_t      ntext;
static dsc_rx_t    dsc;
static dsc_call_t  got;
static int         calls;

static void char_cb(int c, void *ud) {
    (void)ud;
    if (ntext < sizeof(text) - 1) text[ntext++] = (char)c, text[ntext] = 0;
}

static void call_cb(const dsc_call_t *c, void *ud) {
    (void)ud;
    got = *c;
    calls++;
}

static void bit_cb(int mark, void *ud) {
    (void)ud;
    dsc_rx_bit(&dsc, !mark);    /* as navtex_window.c: the higher tone is B (0) */
}

/* The signal through the NAVTEX decoder (and its bits through the DSC one), in blocks as the audio comes */
static void receive(const fsk_t *s) {
    navtex_decoder_t *d = navtex_decoder_create(0);

    ntext = 0, text[0] = 0, calls = 0;
    memset(&got, 0, sizeof(got));
    dsc_rx_init(&dsc, call_cb, NULL);
    navtex_decoder_set_char_callback(d, char_cb, NULL);
    navtex_decoder_set_bit_callback(d, bit_cb, NULL);
    for (size_t i = 0; i < s->n; i += 441) navtex_decoder_process(d, s->x + i, s->n - i < 441 ? s->n - i : 441);
    navtex_decoder_destroy(d);
}

static void make(fsk_t *s, int dsc_call, double rate, double offset_hz, double sigma) {
    memset(s, 0, sizeof(*s));
    s->rate      = rate;
    s->offset_hz = offset_hz;
    quiet(s, 1.0);
    if (dsc_call) dsc_signal(s); else navtex_signal(s, NAVTEX_TEXT);
    for (long i = lround(rate); i > 0; i--) put(s, 0);
    if (sigma > 0) noise(s, sigma);
}

static int fails;

static void check_navtex(const char *what, double offset_hz, double sigma) {
    fsk_t s;

    make(&s, 0, RATE, offset_hz, sigma);
    receive(&s);
    int ok = strstr(text, NAVTEX_READ) != NULL;
    printf("%s NAVTEX %s: %zu characters read%s%.80s\n", ok ? "ok  " : "FAIL", what, ntext, ok ? "" : ": ", ok ? "" : text);
    fails += !ok;
    free(s.x);
}

static void check_dsc(const char *what, double offset_hz, double sigma) {
    fsk_t s;

    make(&s, 1, RATE, offset_hz, sigma);
    receive(&s);
    int ok = calls == 1 && got.fmt == 116 && got.cat == 108 && !strcmp(got.from, DSC_FROM) && got.tc1 == 118 &&
             got.eos == 127 && got.ecc_ok && !got.freq[0];
    printf("%s DSC %s: %d call%s, format %d, category %d, from %s, telecommand %d, EOS %d, ECC %s\n", ok ? "ok  " : "FAIL",
           what, calls, calls == 1 ? "" : "s", got.fmt, got.cat, got.from, got.tc1, got.eos, got.ecc_ok ? "good" : "bad");
    fails += !ok;
    free(s.x);
}

/* As the window runs it: one demodulator through a NAVTEX message, the DSC receiver started anew (the Mode key), the
 * radio quiet for gap_s and a few samples (where the call's first bit falls), then the call. The timing loop's step
 * once ran to ten seconds there and the call was lost (these three starts did, 2026-12-06) */
static void check_dsc_after_quiet(double gap_s, int extra) {
    fsk_t a, b;
    navtex_decoder_t *d = navtex_decoder_create(0);
    size_t gn = (size_t)(gap_s * RATE) + (size_t)extra;
    float *gap = calloc(gn, sizeof(float));

    if (!gap) exit(3);
    make(&a, 0, RATE, 0, 0);
    make(&b, 1, RATE, 0, 0);
    navtex_decoder_set_char_callback(d, char_cb, NULL);
    navtex_decoder_set_bit_callback(d, bit_cb, NULL);
    for (size_t i = 0; i < a.n; i += 441) navtex_decoder_process(d, a.x + i, a.n - i < 441 ? a.n - i : 441);
    calls = 0;
    memset(&got, 0, sizeof(got));
    dsc_rx_init(&dsc, call_cb, NULL);
    for (size_t i = 0; i < gn; i += 441) navtex_decoder_process(d, gap + i, gn - i < 441 ? gn - i : 441);
    for (size_t i = 0; i < b.n; i += 441) navtex_decoder_process(d, b.x + i, b.n - i < 441 ? b.n - i : 441);
    int ok = calls == 1 && !strcmp(got.from, DSC_FROM) && got.ecc_ok;
    printf("%s DSC after NAVTEX and %.0f s quiet (+%d samples): %d call%s, from %s\n", ok ? "ok  " : "FAIL", gap_s,
           extra, calls, calls == 1 ? "" : "s", got.from);
    fails += !ok;
    navtex_decoder_destroy(d);
    free(a.x), free(b.x), free(gap);
}

/* ---- the bench's WAV --------------------------------------------------------------------------------------------- */

static void le(FILE *f, uint32_t v, int bytes) {
    for (int i = 0; i < bytes; i++) fputc(v >> (8 * i) & 0xff, f);
}

static int write_wav(const char *what, const char *path, int rate) {
    fsk_t s;
    FILE *f;

    if (strcmp(what, "navtex") && strcmp(what, "dsc")) return 2;
    if (rate < 8000 || rate > 192000 || !(f = fopen(path, "wb"))) return 2;
    make(&s, !strcmp(what, "dsc"), rate, 0, 0);
    fwrite("RIFF", 1, 4, f), le(f, 36 + 2 * s.n, 4), fwrite("WAVEfmt ", 1, 8, f);
    le(f, 16, 4), le(f, 1, 2), le(f, 1, 2), le(f, rate, 4), le(f, 2 * rate, 4), le(f, 2, 2), le(f, 16, 2);
    fwrite("data", 1, 4, f), le(f, 2 * s.n, 4);
    for (size_t i = 0; i < s.n; i++) le(f, (uint16_t)(int16_t)lrintf(s.x[i] * 0.6f * 32767), 2);
    fclose(f);
    printf("%s: %s, %.1f s at %d Hz\n", path, what, (double)s.n / rate, rate);
    free(s.x);
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 5 && !strcmp(argv[1], "wav")) return write_wav(argv[2], argv[3], atoi(argv[4]));

    check_navtex("clean", 0, 0);
    check_navtex("in noise (sigma 0.5)", 0, 0.5);
    check_navtex("15 Hz off tune", 15, 0.2);
    check_dsc("clean", 0, 0);
    check_dsc("in noise (sigma 0.5)", 0, 0.5);
    check_dsc("15 Hz off tune", 15, 0.2);
    check_dsc_after_quiet(25, 53 * 37);
    check_dsc_after_quiet(25, 196 * 37);
    check_dsc_after_quiet(25, 197 * 37);
    printf(fails ? "FAIL: %d of 9\n" : "all 9 ok\n", fails);
    return fails ? 1 : 0;
}
