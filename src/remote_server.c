/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  OpenX6X00 - Browser remote. A WebSocket server (port 50002) for the web configurator's Remote
 *  page: the radio's screen goes out as JPEG frames, the page sends the front keys and the knobs
 *  back. With it a phone, a tablet or a PC works the radio as if standing in front of it; RX and
 *  TX audio travel over the TCI server next door.
 *
 *  Threads. LVGL thread: screen_rec_flush() hands every flushed area to remote_flush(), kept in a
 *  shadow of the screen while someone is watching; a timer copies the shadow into a frame (the
 *  waterfall plane composed under it) up to ten times a second. Encoder thread: JPEG, then the
 *  frame to every viewer whose socket has room; an unchanged screen is sent once a second. Socket
 *  thread: accept, handshake, the commands. The keys and knobs are written into the input devices
 *  the GUI reads (the same path as the real keys: long presses, the screen waking, all of it).
 *
 *  Frames: binary, 8 bytes header {u16 width, u16 height, u32 sequence} little endian, then JPEG.
 *  Commands (text): "key NAME 1|0" (press, release), "knob main|vol|mfk|ring N [GAP]" (detents, signed; ring: the
 *  X6200's MFK inner ring; GAP: ms between the detents, 0-100, a turn at a known pace: the spot snap's speed),
 *  "ping [N]". Answers: "hello <version> <boot>", "size W H", "pong [N]", "err <text>". <boot> is a
 *  number chosen when the GUI started: a page that sees it change knows the radio restarted and
 *  nothing it had asked for survived (R6). The pong repeats the ping's number: a pong is dropped
 *  with the rest when the client's queue is full, so the page tells by the number which ping it
 *  answers rather than by counting (audit C02).
 *
 *  Sessions and control (R3): a new connection may only watch and listen ("role view 0 -").
 *  "pair?" puts a six-digit code on the radio's screen for two minutes (a new code at most every
 *  30 s, the wait doubling after each code burned by three wrong tries, up to an hour: "err
 *  pairing paused ..."; a code asked on the radio itself starts the waits over); "pair CODE NAME" with
 *  the right code makes a session (the first one ever is admin, the others operate, with TX),
 *  answered "paired TOKEN ROLE TX"; the page keeps the token and sends "auth TOKEN" at every
 *  connection, answered "role ROLE TX NAME" (view, operate, admin). Keys, knobs, "set", "ft8"
 *  need operate and control: one holder at a time for what touches the RF side, taken with
 *  "control take" (refused while the radio is on the air), given back with "control release";
 *  "ctl WHO MINE" tells every client who has it (none, local, tci, browser NAME). The log needs
 *  operate. An admin lists the sessions ("sessions" -> "sessions [...]") and ends one ("revoke
 *  N": its sockets close, its token is gone); "unpair" forgets the caller's own. A held PTT
 *  key is a lease: "key PTT 1 HOLD" presses it, HOLD the page's number for the press, and the
 *  page repeats it every second; the radio unkeys without it for three seconds, and after three
 *  minutes whatever happens (R4). A hold that ended stays ended: only a new number keys again
 *  (audit C02). "tx 0|1" goes to every client when the radio's TX state changes. TUNE for an external
 *  tuner (ext_tune.h, #85) is a lease the same way: "tune 1 HOLD" starts it and the page repeats it every
 *  second while the tune is on, "tune 0" stops it (another's tune too, with operate and control); without a
 *  renewal for three seconds, or when the page's connection goes, the radio stops it, and its own time limit
 *  ends it in any case. It needs operate, control and a session that may transmit, and is refused where the
 *  radio would not tune ("err tune: on the air").
 *
 *  The Panel page works the radio natively instead of through a picture of its screen: a client
 *  that sends "panel 1" gets the radio's state as JSON ("state {...}": frequency, mode, filter,
 *  the switches, the levels), the S-meter ("m <dB>", ten a second), the TX meters while on the
 *  air ("t <W> <SWR> <ALC>"), the band list and the band plan ("bands [...]", "plan [...]", again on a change),
 *  the cluster spots as they change ("spots [...]") and the spectrum as binary frames: 16 bytes
 *  header {u16 0xFFFF, u16 bins, u32 centre Hz, u32 width Hz, u32 sequence}, then one int8 dB
 *  per bin (the waterfall's own FFT, up to 15 a second, a kilobyte each where a screen frame is
 *  thirty). "screen 0" stops the screen frames for a client that does not show them. "set NAME
 *  VALUE" changes the radio on the LVGL thread: freq, mode, agc, pre, att, nb, nr, sql, rfg,
 *  vol, pwr (tenths of a watt), step, zoom, band (+1/-1), vfo (toggle), filter LO HI, atu, lock;
 *  one refused ("err ...") is followed by the whole state, changed or not (audit C13). For the bench's tests: "cfg NAME
 *  VALUE" sets any stored setting by its database name through its own validator and "cfg? NAME" reads it ("cfg NAME
 *  VALUE" back; cfg_apply; one of what this radio's base lacks is refused, cfg_by_cap, as "set comp" is there), "buttons?"
 *  answers the main screen's pages ("buttons PAGE; NAME; ...|PAGE; ...", button_bar.h buttons_layout_text), and what
 *  the radio puts in its message box goes to every panel client as 'msg "TEXT"' (remote_server_note); "btn NAME [hold]"
 *  presses a main-screen button by its name (button_bar.h buttons_named). "smc start|stop" runs TX Cal >
 *  S-METER's Measure as its button, "smc put PRE,ATT,RFG" sets its three figures, "smc?" answers "smc RUN PRE ATT RFG
 *  NOTE" (the bench's front-end check: it measures, checks and puts back what it found). "his?" answers what MSG > CW's
 *  {HIS} would send now: 'his {"call":..,"chars":..,"shown":..}' (the decoder panel's text length, the panel shown).
 *  "focus?" answers what the MFK's focus is on: 'focus {"kind":..,"edit":0|1,"text":..,"row":..,"cell":..,"id":..}'
 *  (focus_follow; row: the label of the grid row it is in, a Settings row's name; cell: the selected cell of the
 *  first list under it, a window's chosen row; id: which object, to tell a move from none).
 *  "fkeys?" answers what F1-F5 show now: 'fkeys {"hid":0,"t":[TEXT x5],"m":[N x5]}' (each as the code gives it,
 *  its line break a space, "" for none; m: 1 marked, 2 greyed; hid: the buttons hidden), so a test sees an
 *  app's page before it presses a key. "ghostnet?" answers the Sentry F's GHOSTNET page as drawn ('ghostnet {"open":1,
 *  "on":0,"head":..,"tune":..,"ant":..,"sched":[..],"keys":[..]}', app_sentry_ghostnet_t; "set gnp 1|0" opens it, only
 *  on F), "tribal?" F's TRIBAL KNOWLEDGE page open ('tribal {"open":1,"page":3,"pages":9,"text":..}'). "birdie?" answers
 *  where Birdie Cal's scan is ('birdie {"scan":1,"band":"40m","hz":7012000,"found":3}'): it tunes the receiver only,
 *  so the dial never shows it; hz 0 when not tuning. "rds?" what RDS gave on the stick's channel ('rds {"hz":..,
 *  "pi":"54A8","ps":"NAME","seq":12}': ps "" until whole, seq one more at each news; hz 0 nothing yet).
 *  "type TEXT" gives the text window open (a reference, a QSO line, a callsign) TEXT and its Enter, as a keyboard,
 *  or the CW Keyboard's line (sent);
 *  "hkey VM|UP|DOWN|F1|F2|F3 1|0" presses or lets go a hand mic key, as the base reports one; "cwsend TEXT" keys the text with
 *  the radio's own keyer in CW (a session that may transmit), as a CW message is sent: no TCI client round it;
 *  "cwstop" stops a message the keyer is sending, as a paddle's break (operate alone, as "ft8 stop");
 *  "nodata 1|0" has the GUI refuse as if the base sent no data (60 s at most), for the bench's refusal tests.
 *  A panel thread reads the radio (the settings' getters are safe from any thread, as the TCI
 *  server uses them) and tells the panel clients what changed every 50 ms. The apps: the FT8
 *  list's rows go out as they come ("ft8r {...}", the last 48 to a page that opens later), the
 *  app's state when it changes ("ft8 {...}"), the CW decoder's text ("cw \"...\""); "ft8
 *  open|close|cq|stop|auto|hold|mode|hound", "ft8 txfreq HZ", "ft8 reply ID" work the app, "wefax
 *  open|close|auto|cont|save|clear|plan|unplan" the WeFax app (the state's "app" names the one open), whose state goes
 *  out as "wefax {...}" and, to a page that sent "wefax rows 1", its picture row by row (binary 0xFFFE,
 *  remote_server_wefax_row); "ft8 wf 1" asks for the FT8 app's waterfall row by row (binary 0xFFFD,
 *  remote_server_app_wf); "wide 1" asks for the X6200 base's whole spectrum, its raw packets as binary 0xFFFC
 *  (the bench's; 0xFFFE was ours till upstream's WeFax rows took it). "js8 open|close|cq|autocq|hbnow|hb|auto|hold|speed|stop", "js8 txfreq HZ", "js8 select
 *  CALL" and "js8 send TEXT" work the JS8 app (js8_window.c, through the types of remote_server.h), whose messages
 *  go out as "js8r {...}" (the last 64 to a page that opens later; one still coming in keeps its id as it grows),
 *  its state as "js8 {...}" (with "note": the answer to the last command) and, after "js8 wf 1", its waterfall as
 *  FT8's. "pos LAT
 *  LON [ACC]" gives the radio the phone's position (degrees, the accuracy in metres; Field Ops uses
 *  it when no GPS is plugged in, operate without control: it touches nothing of the RF side), "clk?
 *  MS" and "clk MS RTT" the phone's clock (clock_from_phone: the radio's set from it in the field,
 *  where neither NTP nor a GPS keeps it), "log
 *  CALL|RSTS|RSTR|NAME" writes the day's log as the CW keyboard does ("logged ok|no"). "logq ID
 *  CALL|..." is the same with a number the page chose: the answer is "logged ID ok|no", kept for
 *  the last 64, and "logq? ID CALL|..." asks for it again after a dropped connection or a reload,
 *  so a QSO sent into a gap is found ("ok", "no", "pending" while the GUI still has it) or declared
 *  "unknown", never logged twice by a retry (R6). A receipt is bound to its QSO: the same number
 *  with another QSO is answered "conflict", never with the other QSO's answer (audit C03).
 *
 *  The Origin check of ws_handshake() keeps pages from other sites out, and on the radio Pat's
 *  web mailbox (port 8080) too; like the TCI server there is no login: the radio's own network is
 *  trusted.
 *
 *  Tailscale Funnel (#58) brings the Panel and the Screen page from the internet, through
 *  tailscaled, which marks each such connection (ws_handshake's peer.funnel). One of those gets
 *  nothing, not even "hello", until its first text is "auth TOKEN" of a browser paired at home,
 *  within FUNNEL_AUTH_MS; a wrong token closes it, and the tenth within ten minutes refuses
 *  Funnel for ten (remote_server_funnel_refused, which TCI's Funnel mode calls too). Pairing is
 *  refused over Funnel. At most FUNNEL_CLIENTS of the MAX_CLIENTS come from the internet, and
 *  the browser's address (X-Forwarded-For) is shown and logged with "via Funnel". A paired
 *  browser at home gets its key for away with "away", answered "away TOKEN": a session of its
 *  own, "NAME (away)", with its role and TX, the one that browser made before replaced (sess_away).
 *
 *  Copyright (c) 2026 Joeri Van Dooren ON6URE / Guru-RF
 */

#define _GNU_SOURCE     /* accept4, pipe2 */

#include "zoom_span.h"
#include <stdio.h>       /* before jpeglib.h, which wants FILE */

#include "remote_server.h"
#include "rtty.h"
#include "remote_sessions.h"
#include "control_owner.h"
#include "clock.h"
#include "clock_sync.h"
#include "front_keys.h"
#include "ft8/utils.h"
#include "gps.h"
#include "msg_box.h"
#include "board.h"

#include "band_plan.h"
#include "cfg/cfg_api.h"
#include "cfg/settings_manager_api.h"
#include "button_bar.h"
#include "text_popup.h"    /* "type TEXT" */
#include "dialog_cw_kbd.h" /* "type TEXT" there too */
#include "mic_keys.h"      /* "hkey NAME 1|0" */
#include "cw_messages.h"
#include "cw_encoder.h"    /* "cwsend TEXT" */
#include "beacons.h"
#include "digi_qso.h"
#include "dialog_cw_trainer.h"
#include "cw_tune_view.h"     /* cfg? cw_tune_hz, cw_tune_view */
#include "rtl_spectrum.h"     /* cfg? rtl_over */
#include "text_panel.h"
#include "cluster/client.h"
#include "cluster/spots.h"
#include "dialog_field.h"
#include "dsp.h"
#include "ext_tune.h"
#include "tune_tx.h"
#include "ft8_window.h"
#include "lv_drivers/display/drm.h"
#include "main.h"
#include "params/params.h"
#include "radio.h"
#include "scheduler.h"
#include "settings_window.h"
#include "screen_light.h"
#include "screen_main.h"
#include "key_input.h"
#include "audio.h"           /* cfg? audio_held */
#include "voice_net.h"       /* cfg? vnet_path */
#include "app_sentry.h"      /* "open sentry L" */
#include "bench_banner.h"    /* "banner TEXT" */
#include "bench_player.h"    /* "play PATH", "play stop", "rxwav PATH", "rxwav stop" */
#include "smeter.h"
#include "tci_ask.h"
#include "tci_server.h"
#include "tci_ws.h"
#include "tx_meters.h"
#include "update_watch.h"   /* "cfg? upd_state" */
#include "dialog_bands.h"   /* "bandsapp?" */
#include "birdie.h"         /* "birdie?" */
#include "knob_info.h"      /* "cfg? mfk_ctrl" */
#include "js8_window.h"     /* "cfg? js8_aside" */
#include "waterfall_view.h" /* "cfg? wf_3d_peaks" */
#include "wefax_window.h"
#include "voice.h"

#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <jpeglib.h>
#include <linux/input.h>
#include <sys/ioctl.h>
#include <math.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define MAX_CLIENTS 4
#define FUNNEL_CLIENTS  2           /* from the internet at once: the LAN and the tailnet always keep two */
#define FUNNEL_AUTH_MS  5000        /* a connection over Funnel presents its token within this, or goes */
#define FUNNEL_BAD_MAX  10          /* this many wrong tokens over Funnel within FUNNEL_BAD_MS ... */
#define FUNNEL_BAD_MS   (600 * 1000)
#define FUNNEL_PAUSE_MS (600 * 1000)  /* ... and Funnel's connections are refused this long */
#define IN_SIZE     4096
#define OUT_SIZE    (384 * 1024)    /* two frames at the most */
#define TEXT_MAX    1024            /* a text message, its NUL too: "js8 send" and 500 characters fit */
#define FRAME_MS    100             /* ten frames a second at the most */
#define STILL_MS    1000            /* an unchanged screen: a frame this often */
#define IDLE_MS     30000           /* a silent client is gone (the page pings every 5 s) */
#define PING_MS     10000           /* a client silent this long is pinged: a page in a background tab has its
                                       timers throttled to a minute, the browser answers a PING by itself */
#define CONF_MS     2000
/* The picture a viewer asks for ("picture sharp|balanced|fast"): JPEG quality, and half size. A whole 800x480
 * frame is 40-80 kB with a busy waterfall, so a 1-2 Mbit/s WiFi link carries about 3 a second; half size at q60
 * is a quarter of that (issue #6) */
enum { PIC_SHARP, PIC_BALANCED, PIC_FAST, PIC_N };
static const struct { const char *name; int quality; bool half; } pics[PIC_N] = {
    {"sharp", 70, false}, {"balanced", 50, false}, {"fast", 60, true},
};
#define MAX_HELD    8
#define PANEL_MS    50              /* the state is read this often for the panel clients */
#define METER_MS    100
#define SPOTS_MS    3000            /* a busy cluster changes every second: the list goes out this often at most */
#define SPOT_MAX    80              /* the newest spots the page gets */
#define PANEL_ROOM  (16 * 1024)     /* a spectrum frame waits while this much is still on its way */
#define FT8_MS      250             /* the FT8 app's state is read this often */
#define FT8_RING    48              /* rows of the FT8 list kept for a page that opens later */
#define CW_HIST     1024            /* the CW decoder's last characters, for the same */

/* The input devices: what the GUI reads (gui_main.c inputs_open), board.h */
#define DEV_KEYPAD BOARD_DEV_KEYPAD
#define DEV_MAIN   BOARD_DEV_MAIN
#define DEV_VOL    BOARD_DEV_VOL
#define DEV_MFK    BOARD_DEV_MFK
#define DEV_POWER  BOARD_DEV_POWER

typedef struct {
    int             fd;
    bool            ws;             /* the handshake done: frames are read */
    bool            up;             /* and it is sent to: at once, or over Funnel once its token is good */
    bool            funnel;         /* from the internet through Tailscale Funnel (#58) */
    uint64_t        open_ms;        /* when the handshake was done */
    char            ip[48];         /* over Funnel the browser's address, from tailscaled's X-Forwarded-For */
    uint8_t         in[IN_SIZE];
    size_t          in_len;
    uint8_t        *out;            /* OUT_SIZE, under lock: the encoder writes here too */
    size_t          out_len;
    pthread_mutex_t lock;
    char            text[TEXT_MAX];
    size_t          text_len;
    bool            text_over;      /* the message coming in is longer than TEXT_MAX: its other frames go too */
    uint64_t        last_ms;
    uint64_t        ping_ms;        /* the last PING we sent */
    uint16_t        held[MAX_HELD]; /* keys this client holds down: released when it goes */
    int             nheld;
    bool            screen;         /* wants the screen frames (the Remote page) */
    uint8_t         pic;            /* PIC_*: the picture it asked for */
    bool            screen_stale;   /* a screen change it has not been sent yet */
    uint64_t        screen_ms;      /* its last frame */
    bool            panel;          /* wants the state, the spectrum and the spots (the Panel page) */
    bool            panel_fresh;    /* just subscribed: the whole state goes out next */
    bool            wide;           /* "wide 1": the base's whole spectrum (radio_psd_wide) and its raw frames */
    bool            fax;            /* wants the WeFax picture's rows (the WeFax page: "wefax rows 1") */
    bool            appwf;          /* wants the FT8 or JS8 app's waterfall rows ("ft8 wf 1", "js8 wf 1") */
    atomic_bool     state_due;      /* a "set" refused: the state goes out to it next, changed or not */
    int             sess;           /* the session it authenticated as, -1 none (a viewer) */
    uint8_t         role;           /* ROLE_VIEW, ROLE_OPERATE, ROLE_ADMIN */
    bool            tx_ok;          /* the session may transmit */
    uint64_t        ptt_ms;         /* the PTT key held: its last renewal, and when it began */
    uint64_t        ptt_start_ms;
    uint32_t        ptt_hold;       /* the page's number for its last PTT press: renewed while held, then over */
    bool            tune_on;        /* a TUNE this client asked for may be on the air: its lease (tune_lease) */
    uint64_t        tune_ms;        /* its last renewal */
    uint32_t        tune_hold;      /* the page's number for its last TUNE */
    atomic_uint     tune_want;      /* that number while the start waits for the LVGL thread, 0 let go (tune_apply) */
    uint32_t        ctl_told;       /* the control version last told ("ctl"), 0 never */
} client_t;

/* Sessions: a paired browser, remembered in REMOTE_SESSIONS until revoked */
enum { ROLE_VIEW = 0, ROLE_OPERATE = 1, ROLE_ADMIN = 2 };
#define SESS_MAX     16
#define TOKEN_LEN    32
#define PAIR_MS      120000   /* the code stays good this long */
#define PAIR_SHOW_MS 15000    /* and shows on the screen this long */
#define PAIR_TRIES   3
#define PAIR_WAIT_MS 30000    /* a browser gets a new code at most this often */
#define PAIR_WAIT_MAX_MS (3600 * 1000)   /* the wait doubles after each burned code, up to this */
#define PTT_LEASE_MS 3000     /* a held PTT without renewal */
#define PTT_LIMIT_MS (180 * 1000)

/* The token itself goes to the browser once, at pairing; the radio keeps its SHA-256 only: REMOTE_SESSIONS is on
 * the DATA partition, whose files the web configurator's Files page hands out, and a token copied from there was
 * the browser's access, from the internet too once Tailscale Funnel is on (#58) */
typedef struct {
    uint8_t  hash[32];        /* SHA-256 of the token (its 32 hex characters) */
    char     name[32];
    uint8_t  role;
    bool     tx;
    uint64_t created, last;   /* wall clock, seconds */
    char     ip[48];
    bool     funnel;          /* last seen from the internet through Tailscale Funnel, ip the browser's there */
    bool     away;            /* an away session (sess_away) that knows the browser it was made for: */
    uint8_t  home[32];        /* the hash of that browser's own session */
} session_t;

static session_t       sessions[SESS_MAX];
static int             nsessions;
static bool            sess_unread;     /* REMOTE_SESSIONS there but not read (sess_load): never written over */
static pthread_mutex_t sess_mux = PTHREAD_MUTEX_INITIALIZER;
static char            pair_code[8];
static uint64_t        pair_until_ms;
static atomic_uint_fast64_t pair_hide_ms;   /* until then the mirror is withheld from the unpaired (audit B02) */
static int             pair_tries;
static uint64_t        pair_next_ms;                    /* a browser may have a new code from then on */
static uint64_t        pair_wait_ms = PAIR_WAIT_MS;     /* the wait after the next code: doubled by a burned one */
static uint64_t        funnel_bad[FUNNEL_BAD_MAX];   /* when the last wrong tokens came over Funnel (sess_mux) */
static int             funnel_bad_n;
static atomic_uint_fast64_t funnel_pause_ms;        /* until then nothing over Funnel is taken */
static atomic_bool     tx_last;        /* the TX state last told to the clients */
static atomic_bool     disconnect_all_due;   /* Settings: every socket closed, the sessions kept */
static atomic_bool     forget_all_due;       /* Settings: every session revoked */

/* What the panel clients are told; read from the radio every PANEL_MS */
typedef struct {
    int32_t freq, mode, flo, fhi, kt, agc, pre, att, nb, nr, sql, rfg, vol, pwr10, step, zoom, vfo, atu, bat;
    int32_t txio, txqo, txig, txip;     /* the band's TX calibration: DC offsets, I/Q balance (Settings > TX CAL) */
    int32_t linein;                     /* the base's line-in gain (Settings > Audio, 0-36: its codec's PGA, 0.5 dB) */
    int32_t tune, tune_s;   /* TUNE for an external tuner on, its time limit */
    int32_t tpwr10;         /* TUNE's own power, tenths of a watt (Settings > TX Cal > EXTERNAL TUNER) */
    int32_t rxo;            /* the radio holds itself receive only (radio_rx_only_held: the Sentry, or a session
                             * without TX in control); an int, not a bool: no padding for memcmp to see */
    int32_t ask;            /* a TCI client's question to transmit is on the screen (tci_ask_open): the bench answers
                             * it with the knob only while it is */
    /* Where the radio sends and listens, and what reaches its speaker and processor: the bench checks each before a
     * test instead of trusting it (tools/bench, 2026-11-22: a listener's base in play mode, its receiver's audio gone,
     * went unnoticed) */
    int32_t txf;            /* the frequency it transmits on (radio_tx_freq: split, XIT, a TX shift) */
    int32_t split, rit, xit;
    int32_t ifs, comp;          /* the band's IF shift (Hz), the compressor's ratio (1 = off, 2-8 = N:1) */
    int32_t wch, wchm;          /* G's own channel (Hz, mode; 0 and -1: none yet) */
    int32_t play;           /* the base's play mode (audio_play_mode_t): 0 the receiver to the processor */
    int32_t heard;          /* the Sentry's LISTEN: 0 the receiver, 1 the SDR, 2 both, 3 nothing; -1 no Sentry */
    int32_t spk, moni;      /* the speaker's level and the TX monitor's as last sent the base (-1 none yet) */
    int32_t muted, tcim;    /* the speaker muted (any reason); a TCI client's over muting it */
    int32_t mic;            /* the mic in use (radio_mic_sel_t: 0 built-in, 1 hand, 2 auto) */
    int32_t plays;          /* the bench's file on the speaker (bench_player_busy) */
    int32_t rxw;            /* the bench's file heard in place of the receiver (bench_rxwav_busy) */
    int32_t av;             /* the open app's variant (main_screen_app_variant: Olivia's Mode, 0-10), -1 none: the bench
                             * puts two radios on one variant and sees a Mode tap that did not take (2026-11-24) */
    int32_t btx;            /* the base itself on the air (its own TX flag, radio_get_state), where tx is also the GUI's
                             * key (the modem bit): 2026-11-26 the X6100's factory base let five TCI overs in a row go by
                             * on receive, the bit set, and the bench took them for overs */
    bool    tx, lock;
    bool    ulock;          /* the user's lock alone (LOCK), not an app's hold: the page's LOCK button */
    bool    cwrise;         /* CW's tone rises with the dial, as CW-R's (the X6200): its CW passband the other side */
    char    app[16];        /* the digital app open (main_screen_digital_app), "" for none */
    char    win[24];        /* the app whose window is open (main_screen_window_name), "" for none */
    char    pg[2];          /* the Sentry's page, "A"-"G" or "S" (app_sentry_page), "" when it is not open */
    int32_t alock, aheld;   /* the Sentry's A: the frequency it is stopped on (0 none), held (app_sentry_a_state) */
    int32_t aplace;         /* A's place: where it looks and comes back to after a lock (0 none, the Sentry closed) */
    char    bicon[8];       /* the Sentry head's battery icon as drawn, in a word (app_sentry_batt_drawn), "" none */
    int32_t bcol;           /* its %'s colour, 0xRRGGBB, 0 the head's usual */
    char    fp[24];         /* this radio's fingerprint (radio_fingerprint), for the bench's calibration files */
    app_sentry_sdr_t sdr;   /* B and G on the SDR (app_sentry_sdr_state): the bench's GMRS test reads them */
} pstate_t;

/* A change asked by a panel client, for the LVGL thread */
typedef enum { P_FREQ, P_MODE, P_AGC, P_PRE, P_ATT, P_NB, P_NR, P_SQL, P_RFG, P_VOL, P_PWR, P_STEP, P_ZOOM, P_BAND,
               P_VFO, P_FILTER, P_ATU, P_LOCK,
               /* the band's TX calibration (Settings > TX CAL): its DC offsets and I/Q balance, for the bench's
                * calibration (tools/bench/txcal.py) */
               P_TXIO, P_TXQO, P_TXIG, P_TXIP,
               /* the base's line-in gain, for the bench's audio-level tests (tools/bench: the 2nd harmonic) */
               P_LINEIN,
               /* for the bench's tests, which must know where each radio listens and sends (tools/bench, its state
                * check): split, RIT and XIT, and what the speaker plays (the Sentry's LISTEN, for now) */
               P_SPLIT, P_RIT, P_XIT, P_HEARD, P_IFS, P_COMP, P_WCH,
               /* TUNE's own power (tenths), for the bench's tune tests, set and put back as found */
               P_TPWR, P_KT,
               /* B's channel and G's SDR channel (app_sentry.h), for the bench's SDR tests (GMRS, receive only) */
               P_BCH, P_GSDR, P_GMP,
               /* F's GHOSTNET page opened or closed (app_sentry.h), for the bench's test of it (receive only) */
               P_GNP } pcmd_id_t;

typedef struct {
    pcmd_id_t id;
    int32_t   a, b;
} pcmd_t;

typedef struct {
    uint16_t w, h;
    uint32_t seq;
} frame_hdr_t;

static client_t    clients[MAX_CLIENTS];
static atomic_bool enabled = true;
static atomic_int  port    = REMOTE_DEFAULT_PORT;
static atomic_int  nclients;
static atomic_int  npanel;          /* clients on the panel feed */
static atomic_bool spots_resend;    /* a new panel client: the spots go out again */
static atomic_bool state_resend;    /* a "set" dropped on the LVGL thread: the state goes out to all again */
static int         wake_fd[2] = {-1, -1};
static int         dev_keypad = -1, dev_power = -1, dev_main = -1, dev_vol = -1, dev_mfk = -1;
#ifdef BOARD_DEV_MFK_INNER
static int         dev_ring = -1, ring_axis = REL_X;   /* the X6200's MFK inner ring ("knob ring N"): its own device */
#endif

/* The screen: shadow (LVGL thread), frame (handed over), enc and prev (encoder thread). With the DRM planes the
 * waterfall plane's picture goes with frame and enc (frame_under, enc_under, has_under: this frame has one): the
 * encoder thread puts it under the GUI's see-through parts. The LVGL thread did that at every frame */
static pthread_mutex_t fmut = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t  fcond = PTHREAD_COND_INITIALIZER;
static uint8_t        *shadow, *frame, *enc, *prev;
static uint32_t       *frame_under, *enc_under;
static bool            frame_has_under, enc_has_under;
static int32_t         sw, sh;          /* the shadow's size: the display's */
static int32_t         fw, fh, ew, eh, pw, ph;
static bool            frame_ready, dirty;
static atomic_uint     seq;

/* The keys a page may press, with the codes this board's keypad reports for them (front_keys.c
 * decodes the same table the other way): the X6100's codes on the X6200 pressed MSG for APP,
 * ATU for PRE and so on (audit B14). "keys" after "size" tells a page which it has. */
static const struct {
    const char *name;
    uint16_t    code;
} keys[] = {
#ifdef BOARD_X6200
    {"POWER", KEY_POWER},
    {"GEN", BTN_TRIGGER_HAPPY1},     {"APP", BTN_TRIGGER_HAPPY2},      {"KEY", BTN_TRIGGER_HAPPY3},
    {"PTT", BTN_TRIGGER_HAPPY4},     {"BAND_DOWN", BTN_TRIGGER_HAPPY5}, {"BAND_UP", BTN_TRIGGER_HAPPY6},
    {"MSG", BTN_TRIGGER_HAPPY7},     {"DFN", BTN_TRIGGER_HAPPY8},      {"DFL", BTN_TRIGGER_HAPPY9},
    {"AM", BTN_TRIGGER_HAPPY10},     {"CW", BTN_TRIGGER_HAPPY11},      {"SSB", BTN_TRIGGER_HAPPY12},
    {"F1", BTN_TRIGGER_HAPPY13},     {"F2", BTN_TRIGGER_HAPPY14},      {"F3", BTN_TRIGGER_HAPPY15},
    {"AB", BTN_TRIGGER_HAPPY16},     {"ATU", BTN_TRIGGER_HAPPY17},     {"FST", BTN_TRIGGER_HAPPY18},
    {"F4", BTN_TRIGGER_HAPPY19},     {"F5", BTN_TRIGGER_HAPPY20},      {"VOL", BTN_TRIGGER_HAPPY21},
    {"MFK", BTN_TRIGGER_HAPPY27},
#else
    {"POWER", KEY_POWER},
    {"GEN", BTN_TRIGGER_HAPPY1},     {"KEY", BTN_TRIGGER_HAPPY2},      {"DFN", BTN_TRIGGER_HAPPY3},
    {"PTT", BTN_TRIGGER_HAPPY4},     {"BAND_DOWN", BTN_TRIGGER_HAPPY5}, {"BAND_UP", BTN_TRIGGER_HAPPY6},
    {"APP", BTN_TRIGGER_HAPPY7},     {"MSG", BTN_TRIGGER_HAPPY8},      {"DFL", BTN_TRIGGER_HAPPY9},
    {"AM", BTN_TRIGGER_HAPPY10},     {"CW", BTN_TRIGGER_HAPPY11},      {"SSB", BTN_TRIGGER_HAPPY12},
    {"F1", BTN_TRIGGER_HAPPY13},     {"F2", BTN_TRIGGER_HAPPY14},      {"F3", BTN_TRIGGER_HAPPY15},
    {"AB", BTN_TRIGGER_HAPPY16},     {"PRE", BTN_TRIGGER_HAPPY17},     {"ATU", BTN_TRIGGER_HAPPY18},
    {"F4", BTN_TRIGGER_HAPPY19},     {"F5", BTN_TRIGGER_HAPPY20},      {"VOL", BTN_TRIGGER_HAPPY21},
    {"VM", BTN_TRIGGER_HAPPY22},     {"AGC", BTN_TRIGGER_HAPPY23},     {"FST", BTN_TRIGGER_HAPPY24},
    {"LOCK", BTN_TRIGGER_HAPPY25},   {"MFK", BTN_TRIGGER_HAPPY27},
#endif
};

/* The keys[] table's "PTT": the radio's own microphone, which the "key" command leases (ptt_down) */
#define PTT_CODE    BTN_TRIGGER_HAPPY4

static uint64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000ULL + ts.tv_nsec / 1000000;
}

/* ---- Configuration (as tci_server.c: the web configurator shares the file) ---------- */

/* The file's text as last taken. The loop reads the file each CONF_MS and takes it when its text changed: not by
 * its time, which on the data partition (FAT) counts in 2 s, so the configurator's off then 'Turn it on' within one
 * left the remote off while the file said on, the browser and the bench locked out till a restart (2026-11-28) */
static char conf_text[256];
static bool conf_taken;

static void conf_read(void) {
    char  text[sizeof(conf_text)];
    FILE *f = fopen(REMOTE_CONF, "r");
    size_t k = f ? fread(text, 1, sizeof(text) - 1, f) : 0;
    bool  en = true;     /* no file: the defaults, on at its port (factory_reset.h removes it for that) */
    int   p  = REMOTE_DEFAULT_PORT;

    if (f)
        fclose(f);
    text[k] = '\0';
    if (conf_taken && strcmp(text, conf_text) == 0)
        return;
    conf_taken = true;
    strcpy(conf_text, text);
    for (char *line = text; line && *line;) {
        char *nl = strchr(line, '\n');
        if (nl)
            *nl = '\0';
        if (strncmp(line, "enabled=", 8) == 0)
            en = atoi(line + 8) != 0;
        else if (strncmp(line, "port=", 5) == 0 && atoi(line + 5) > 0 && atoi(line + 5) < 65536)
            p = atoi(line + 5);
        line = nl ? nl + 1 : NULL;
    }
    atomic_store(&enabled, en);
    atomic_store(&port, p);
}

static void conf_write(void) {
    char  tmp[64];
    FILE *f;

    snprintf(tmp, sizeof(tmp), "%s.tmp", REMOTE_CONF);
    if (!(f = fopen(tmp, "w")))
        return;
    fprintf(f, "enabled=%d\nport=%d\n", atomic_load(&enabled) ? 1 : 0, atomic_load(&port));
    fclose(f);
    rename(tmp, REMOTE_CONF);
}

/* ---- Sessions (R3) -------------------------------------------------------------------- */

static const char *role_name(uint8_t r) {
    return r == ROLE_ADMIN ? "admin" : r == ROLE_OPERATE ? "operate" : "view";
}

static uint64_t wall_s(void) {
    return (uint64_t)time(NULL);
}

/* A token's hash: SHA-256 of its 32 hex characters */
static void token_hash(const char *token, uint8_t hash[32]) {
    ws_sha256((const uint8_t *)token, strlen(token), hash);
}

/* n bytes of hex (2n characters) into bytes: false unless all are hex digits */
static bool from_hex(const char *s, uint8_t *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        int v = 0;
        for (int k = 0; k < 2; k++) {
            char ch = s[i * 2 + k];
            int  d  = ch >= '0' && ch <= '9' ? ch - '0' : ch >= 'a' && ch <= 'f' ? ch - 'a' + 10
                    : ch >= 'A' && ch <= 'F' ? ch - 'A' + 10 : -1;
            if (d < 0)
                return false;
            v = v * 16 + d;
        }
        out[i] = (uint8_t)v;
    }
    return true;
}

/* A file written whole as tmp, put in path's place so that a power cut leaves one or the other on the card. /mnt is
 * VFAT, where rename() over a file puts the new one in the old one's directory entry and writes its size and first
 * cluster there only when its inode is next written back (up to 30 s later): 2026-11-21 00:27 the X6100's battery
 * gave out with that write still to come and remote_sessions.conf came back empty, every paired browser gone. So the
 * file is synced again under its new name (its directory entry, as fsync writes the inode), then the directory */
static bool file_commit(const char *tmp, const char *path) {
    if (rename(tmp, path) != 0)
        return false;
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        fsync(fd);
        close(fd);
    }
    fd = open(BOARD_DATA, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd >= 0) {
        fsync(fd);
        close(fd);
    }
    return true;
}

static bool sess_write(const char *path) {
    char  tmp[sizeof(REMOTE_SESSIONS) + 16];
    FILE *f;

    snprintf(tmp, sizeof(tmp), "%s.tmp", path);
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd < 0 || !(f = fdopen(fd, "w"))) {
        if (fd >= 0)
            close(fd);
        return false;
    }
    for (int i = 0; i < nsessions; i++) {
        char hex[65], home[65] = "-";
        for (int k = 0; k < 32; k++) {
            snprintf(hex + k * 2, 3, "%02x", sessions[i].hash[k]);
            if (sessions[i].away)
                snprintf(home + k * 2, 3, "%02x", sessions[i].home[k]);
        }
        fprintf(f, "%s\t%s\t%d\t%d\t%llu\t%llu\t%s\t%d\t%s\n", hex, sessions[i].name, sessions[i].role,
                sessions[i].tx ? 1 : 0, (unsigned long long)sessions[i].created, (unsigned long long)sessions[i].last,
                sessions[i].ip[0] ? sessions[i].ip : "-", sessions[i].funnel ? 1 : 0, home);
    }
    /* whole on the card before it takes the old file's place */
    bool ok = fflush(f) == 0 && fsync(fileno(f)) == 0;
    ok      = fclose(f) == 0 && ok;
    return ok && file_commit(tmp, path);
}

/* sess_mux held. The hash, never the token (session_t); an away session's last column its browser's session at home
 * (the hash of its token), "-" for the others. A copy beside it (.bak), written after, which sess_load falls back on
 * when the file itself comes back empty or unreadable: a power cut during one of the two leaves the other. Not while
 * the sessions could not be read (sess_unread): writing then would put an empty list over the paired browsers */
static void sess_save_locked(void) {
    if (sess_unread)
        return;
    if (!sess_write(REMOTE_SESSIONS))
        return;
    if (nsessions > 0)
        sess_write(REMOTE_SESSIONS ".bak");
    else
        unlink(REMOTE_SESSIONS ".bak");     /* every browser revoked: none to come back from the copy */
}

/* One sessions file read into the table: the count of its sessions, -1 when it cannot be opened (errno), and in plain
 * the count of tokens from before (kept in the clear) */
static int sess_read(const char *path, int *plain) {
    FILE *f = fopen(path, "r");
    char  line[256];

    *plain = 0;
    if (!f)
        return -1;
    nsessions = 0;
    while (nsessions < SESS_MAX && fgets(line, sizeof(line), f)) {
        session_t *x = &sessions[nsessions];
        char      *save, *tok;
        int        k  = 0;
        bool       ok = false;
        memset(x, 0, sizeof(*x));
        for (tok = strtok_r(line, "\t\r\n", &save); tok; tok = strtok_r(NULL, "\t\r\n", &save), k++) {
            switch (k) {
                case 0:
                    if (strlen(tok) == 64) {
                        ok = from_hex(tok, x->hash, 32);
                    } else if (strlen(tok) == TOKEN_LEN) {   /* a token from before: hashed */
                        ok = true;
                        token_hash(tok, x->hash);
                        (*plain)++;
                    }
                    break;
                case 1: snprintf(x->name, sizeof(x->name), "%s", tok); break;
                case 2: x->role = (uint8_t)LV_CLAMP(0, atoi(tok), 2); break;
                case 3: x->tx = atoi(tok) != 0; break;
                case 4: x->created = strtoull(tok, NULL, 10); break;
                case 5: x->last = strtoull(tok, NULL, 10); break;
                case 6: snprintf(x->ip, sizeof(x->ip), "%s", tok); break;
                case 7: x->funnel = atoi(tok) != 0; break;
                case 8: x->away = strlen(tok) == 64 && from_hex(tok, x->home, 32); break;
            }
        }
        if (ok && x->name[0])
            nsessions++;
    }
    bool bad = ferror(f);
    fclose(f);
    return bad ? -1 : nsessions;
}

/* The sessions, as sess_save_locked keeps them (a 64-hex hash first). A file from before keeps the token itself
 * (32 hex): it is hashed here and the file written anew, so the browsers paired before stay paired and the tokens
 * are off the card. The old file stays until the new one has taken its place (sess_save_locked). A file without
 * the last columns (funnel, home) is from before them: none, as then */
static void sess_load(void) {
    int plain = 0;

    pthread_mutex_lock(&sess_mux);
    errno  = 0;
    int n  = sess_read(REMOTE_SESSIONS, &plain);
    int er = errno;
    if (n <= 0) {
        /* empty, or not to be read: the copy, if it has any (the file emptied by a power cut, 2026-11-21) */
        int plain_b = 0, nb = sess_read(REMOTE_SESSIONS ".bak", &plain_b);
        if (nb > 0) {
            LV_LOG_USER("remote: %s %s: its copy's %d paired browser(s) taken", REMOTE_SESSIONS,
                        n == 0 ? "empty" : "unreadable", nb);
            plain = plain_b;
            n     = nb;
            sess_write(REMOTE_SESSIONS);
        } else {
            nsessions = 0;
            /* unreadable for another reason than not being there: nothing written over it until a restart */
            sess_unread = n < 0 && er != ENOENT;
            if (sess_unread)
                LV_LOG_USER("remote: %s unreadable (%s): the paired browsers not written until a restart",
                            REMOTE_SESSIONS, strerror(er));
            n = 0;
        }
    }
    if (plain) {
        sess_save_locked();
        LV_LOG_USER("remote: %d paired browser(s) kept as a hash of the token from now on", plain);
    } else if (n > 0 && access(REMOTE_SESSIONS ".bak", F_OK) != 0)
        sess_write(REMOTE_SESSIONS ".bak");     /* a GUI from before the copy: made now, not at the next change */
    pthread_mutex_unlock(&sess_mux);
}

static bool random_hex(char *out, size_t n) {
    uint8_t raw[32];
    int     fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);

    if (fd < 0 || n / 2 > sizeof(raw) || read(fd, raw, n / 2) != (ssize_t)(n / 2)) {
        if (fd >= 0)
            close(fd);
        return false;
    }
    close(fd);
    for (size_t i = 0; i < n / 2; i++)
        snprintf(out + i * 2, 3, "%02x", raw[i]);
    return true;
}

/* sess_mux held: a new session, its token (TOKEN_LEN hex characters) into token, for that browser alone; role -1:
 * the first browser paired is the admin, the others operate; home: an away session's browser (the hash of its own
 * session), NULL for a browser's own. -1 when the table is full */
static int sess_add_locked(const char *name, const char *ip, int role, bool tx, const uint8_t *home,
                           char token[TOKEN_LEN + 1]) {
    if (nsessions == SESS_MAX || !random_hex(token, TOKEN_LEN))
        return -1;
    session_t *x = &sessions[nsessions];
    memset(x, 0, sizeof(*x));
    token_hash(token, x->hash);
    if ((x->away = home != NULL))
        memcpy(x->home, home, sizeof(x->home));
    snprintf(x->name, sizeof(x->name), "%s", name);
    x->role    = role >= 0 ? (uint8_t)role : nsessions == 0 ? ROLE_ADMIN : ROLE_OPERATE;
    x->tx      = tx;
    x->created = x->last = wall_s();
    snprintf(x->ip, sizeof(x->ip), "%s", ip);
    nsessions++;
    sess_save_locked();
    return nsessions - 1;
}

/* A new session for a browser that typed the code, its token into token, for that browser alone; -1 when the
 * table is full */
static int sess_new(const char *name, const char *ip, char token[TOKEN_LEN + 1]) {
    pthread_mutex_lock(&sess_mux);
    int i = sess_add_locked(name, ip, -1, true, NULL, token);
    pthread_mutex_unlock(&sess_mux);
    return i;
}

/* The session of a token, -1 none. Every session is compared, each in the same time: how long the answer took
 * tells nothing of how much of a guess was right */
static int sess_find(const char *token) {
    uint8_t h[32];
    int     r = -1;

    token_hash(token, h);
    pthread_mutex_lock(&sess_mux);
    for (int i = 0; i < nsessions; i++)
        if (ws_same(sessions[i].hash, h, sizeof(h)))
            r = i;
    pthread_mutex_unlock(&sess_mux);
    return r;
}

/* The session seen now, from ip (over Funnel: the browser's address on the internet) */
static void sess_touch(int i, const char *ip, bool funnel) {
    pthread_mutex_lock(&sess_mux);
    if (i >= 0 && i < nsessions) {
        /* on the card only when it says something new: another address, or an hour on (every connection wrote it,
         * and every write to /mnt is one a power cut can catch) */
        uint64_t now  = wall_s();
        bool     news = strcmp(sessions[i].ip, ip) != 0 || sessions[i].funnel != funnel ||
                    now > sessions[i].last + 3600 || now < sessions[i].last;
        sessions[i].last = now;
        snprintf(sessions[i].ip, sizeof(sessions[i].ip), "%s", ip);
        sessions[i].funnel = funnel;
        if (news)
            sess_save_locked();
    }
    pthread_mutex_unlock(&sess_mux);
}

/* LVGL thread: Funnel paused */
static void funnel_paused_apply(void *arg) {
    (void)arg;
    msg_schedule_text_ms(PAIR_SHOW_MS, "Tailscale Funnel paused %d min: wrong keys from the internet",
                         FUNNEL_PAUSE_MS / 60000);
}

/* A wrong token over Funnel, on this socket or TCI's: the FUNNEL_BAD_MAXth within FUNNEL_BAD_MS refuses Funnel's
 * connections for FUNNEL_PAUSE_MS. A token cannot be guessed (128 bits), but whoever tries keeps the radio busy and
 * its slots for the internet taken (remote_sessions.h). Any thread */
void remote_server_funnel_refused(const char *addr) {
    uint64_t now   = now_ms();
    bool     pause = false;

    pthread_mutex_lock(&sess_mux);
    funnel_bad[funnel_bad_n++ % FUNNEL_BAD_MAX] = now;
    /* the slot written next holds the oldest of the last FUNNEL_BAD_MAX */
    if (funnel_bad_n >= FUNNEL_BAD_MAX && now - funnel_bad[funnel_bad_n % FUNNEL_BAD_MAX] < FUNNEL_BAD_MS &&
        now >= atomic_load(&funnel_pause_ms))
        pause = true;
    pthread_mutex_unlock(&sess_mux);
    LV_LOG_USER("remote: a wrong key over Tailscale Funnel from %s", addr && addr[0] ? addr : "the internet");
    if (pause) {
        atomic_store(&funnel_pause_ms, now + FUNNEL_PAUSE_MS);
        LV_LOG_USER("remote: Tailscale Funnel paused %d min after %d wrong keys", FUNNEL_PAUSE_MS / 60000, FUNNEL_BAD_MAX);
        scheduler_put_noargs(funnel_paused_apply);
    }
}

bool remote_server_funnel_paused(void) {
    return now_ms() < atomic_load(&funnel_pause_ms);
}

bool remote_server_session_check(const char *token, int *role, bool *tx, char *name, size_t n) {
    uint8_t h[32];
    int     i = -1;

    if (!token || strlen(token) != TOKEN_LEN)
        return false;
    token_hash(token, h);
    pthread_mutex_lock(&sess_mux);          /* found and read under one lock: a revoke moves the others down */
    for (int k = 0; k < nsessions; k++)
        if (ws_same(sessions[k].hash, h, sizeof(h)))
            i = k;
    if (i >= 0) {
        *role = sessions[i].role;
        *tx   = sessions[i].tx;
        if (name && n)
            snprintf(name, n, "%s", sessions[i].name);
    }
    pthread_mutex_unlock(&sess_mux);
    return i >= 0;
}

static void client_close(client_t *c);
static atomic_int banner_by = -1;  /* the session whose bench banner shows ("banner TEXT"), -1 none */
static void banner_drop(int who);
static void rx_hold_sync(void);
static void client_text(client_t *c, const char *text);
static void client_textf(client_t *c, const char *fmt, ...);

/* The session is gone: its token, and every socket that holds it (socket thread) */
static void sess_revoke(int i) {
    for (int k = 0; k < MAX_CLIENTS; k++) {
        client_t *c = &clients[k];
        if (c->fd >= 0 && c->sess == i) {
            client_text(c, "err session revoked");
            client_close(c);
        }
    }
    pthread_mutex_lock(&sess_mux);
    if (i >= 0 && i < nsessions) {
        memmove(&sessions[i], &sessions[i + 1], (nsessions - i - 1) * sizeof(sessions[0]));
        nsessions--;
        sess_save_locked();
    }
    pthread_mutex_unlock(&sess_mux);
    for (int k = 0; k < MAX_CLIENTS; k++)      /* the ones after it moved down */
        if (clients[k].fd >= 0 && clients[k].sess > i)
            clients[k].sess--;
}

/* sess_mux held: a session of this hash is still there */
static bool sess_held_locked(const uint8_t hash[32]) {
    for (int k = 0; k < nsessions; k++)
        if (!memcmp(sessions[k].hash, hash, 32))
            return true;
    return false;
}

/* The away session made before for the browser whose own session's hash is home, -1 none. Found by that browser,
 * not by its name, which is cut to fit "NAME (away)": two browsers whose names began alike replaced each other's.
 * One that does not know its browser (from a file before the home column), or whose browser was revoked since (it
 * paired again), is found by its name, as before */
static int sess_away_of(const uint8_t home[32], const char *name) {
    int r = -1;

    pthread_mutex_lock(&sess_mux);
    for (int k = 0; k < nsessions && r < 0; k++) {
        const session_t *x = &sessions[k];
        if ((x->away && !memcmp(x->home, home, 32)) ||
            ((!x->away || !sess_held_locked(x->home)) && !strcmp(x->name, name)))
            r = k;
    }
    pthread_mutex_unlock(&sess_mux);
    return r;
}

/* "away" (#58): a session of its own for this paired browser's use away from home through Tailscale Funnel, named
 * "NAME (away)", with the role and TX of the browser's session; its token into token, for that browser alone (the
 * page puts it in the link it opens, after '#'). One per browser: the one it made before is revoked, its
 * connections closed (sess_away_of). -1: no room. Socket thread */
static int sess_away(client_t *c, char token[TOKEN_LEN + 1]) {
    char    name[32];
    uint8_t home[32];
    int     role, i;
    bool    tx;

    pthread_mutex_lock(&sess_mux);
    snprintf(name, sizeof(name), "%.24s (away)", sessions[c->sess].name);
    memcpy(home, sessions[c->sess].hash, sizeof(home));
    role = sessions[c->sess].role;
    tx   = sessions[c->sess].tx;
    pthread_mutex_unlock(&sess_mux);
    while ((i = sess_away_of(home, name)) >= 0)
        sess_revoke(i);                         /* moves the sessions after it down, this client's too */
    pthread_mutex_lock(&sess_mux);
    i = sess_add_locked(name, c->ip, role, tx, home, token);
    pthread_mutex_unlock(&sess_mux);
    if (i >= 0)
        LV_LOG_USER("remote: %s made for use away from home", name);
    return i;
}

/* LVGL thread: the code on the radio's screen */
static void pair_msg_apply(void *arg) {
    (void)arg;
    pthread_mutex_lock(&sess_mux);
    char code[8];
    snprintf(code, sizeof(code), "%s", pair_code);
    pthread_mutex_unlock(&sess_mux);
    /* spoken digit by digit, twice: read as it is shown, six digits are one big number */
    char spoken[24] = "";
    for (const char *d = code; *d; d++) {
        size_t n = strlen(spoken);
        snprintf(spoken + n, sizeof(spoken) - n, "%s%c", n ? " " : "", *d);
    }
    voice_msg_hold(true);
    msg_schedule_text_ms(PAIR_SHOW_MS, "Pair code: #ffb020 %s#  (2 min)", code);
    voice_msg_hold(false);
    voice_say_text_fmt("Pair code: %s. Again: %s. Good for 2 minutes.", spoken, spoken);
}

/* LVGL thread: pairing paused, for how many minutes */
static void pair_paused_apply(void *arg) {
    msg_schedule_text_ms(PAIR_SHOW_MS, "Pairing paused %d min: three wrong codes. Settings > General > "
                                       "BROWSER REMOTE > Pair code gives one now", *(int *)arg);
}

/* A code, new unless one is still good; shown on the radio's screen. Any thread. A browser gets a new code
 * at most every 30 s, and after each code burned by three wrong tries the wait doubles, up to an hour: 3
 * guesses a round and a round a second found the code in an hour, and the first browser paired is the admin.
 * A burned code was also the owner's code gone. at_radio: asked on the radio itself (Settings, Pair code),
 * which has its code at once and starts the waits over. Returns 0 when the code shows, else the seconds a
 * browser waits */
static int pair_show(char *out, size_t n, bool at_radio) {
    uint64_t now = now_ms();

    pthread_mutex_lock(&sess_mux);
    if (at_radio) {
        pair_wait_ms = PAIR_WAIT_MS;
        pair_next_ms = 0;
    }
    if (!pair_code[0] || now > pair_until_ms) {
        if (now < pair_next_ms) {
            int left = (int)((pair_next_ms - now + 999) / 1000);
            pthread_mutex_unlock(&sess_mux);
            return left;
        }
        uint8_t raw[4] = {0};
        int     fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
        if (fd >= 0) {
            if (read(fd, raw, sizeof(raw)) < 0) {}
            close(fd);
        }
        uint32_t v = (raw[0] | raw[1] << 8 | raw[2] << 16 | (uint32_t)raw[3] << 24) % 1000000;
        snprintf(pair_code, sizeof(pair_code), "%06u", v);
        pair_tries   = 0;
        pair_next_ms = now + pair_wait_ms;
    }
    pair_until_ms = now + PAIR_MS;
    if (out)
        snprintf(out, n, "%s", pair_code);
    pthread_mutex_unlock(&sess_mux);
    /* The code is for the eyes at the radio: the screen mirror, which anyone on the network may
     * watch before pairing, holds its frames from the unpaired while the code shows (audit B02) */
    atomic_store(&pair_hide_ms, now_ms() + PAIR_SHOW_MS + 2000);
    scheduler_put_noargs(pair_msg_apply);
    return 0;
}

/* The code typed: a session and its token, or -1 (wrong, or no code; three wrong tries burn the code, and pairing
 * pauses twice as long as the last time, pair_show) */
static int pair_try(const char *code, const char *name, const char *ip, char token[TOKEN_LEN + 1]) {
    uint64_t now = now_ms();
    bool     good, ok, burned = false;
    int      paused_min = 0;

    pthread_mutex_lock(&sess_mux);
    good = pair_code[0] && now <= pair_until_ms;
    ok   = good && !strcmp(code, pair_code);
    if (good && !ok && ++pair_tries >= PAIR_TRIES) {
        burned       = true;
        pair_wait_ms = pair_wait_ms * 2 > PAIR_WAIT_MAX_MS ? PAIR_WAIT_MAX_MS : pair_wait_ms * 2;
        pair_next_ms = now + pair_wait_ms;
        paused_min   = (int)((pair_wait_ms + 59999) / 60000);
    }
    if (ok)
        pair_wait_ms = PAIR_WAIT_MS;
    if (ok || burned) {
        pair_code[0]  = 0;
        pair_until_ms = 0;
    }
    pthread_mutex_unlock(&sess_mux);
    if (burned) {
        LV_LOG_USER("remote: pairing paused %d min after three wrong codes (last from %s)", paused_min, ip);
        scheduler_put(pair_paused_apply, &paused_min, sizeof(paused_min));
    }
    return ok ? sess_new(name, ip, token) : -1;
}

static void wake(void) {
    if (wake_fd[1] >= 0 && write(wake_fd[1], "w", 1) < 0) {}
}

/* ---- Input devices ------------------------------------------------------------------ */

/* -1 for a device the board does not have (NULL in board.h) */
static int dev_open(const char *path) {
    return path ? open(path, O_WRONLY | O_NONBLOCK | O_CLOEXEC) : -1;
}

static void emit(int fd, uint16_t type, uint16_t code, int32_t value) {
    struct input_event ev[2];

    if (fd < 0)
        return;
    memset(ev, 0, sizeof(ev));
    ev[0].type  = type;
    ev[0].code  = code;
    ev[0].value = value;
    ev[1].type  = EV_SYN;
    ev[1].code  = SYN_REPORT;
    if (write(fd, ev, sizeof(ev)) < 0) {}
}

static void power_cb(void *arg) {
    keypad_power_from(*(bool *)arg, true);     /* the remote's: control stays where it is */
}

/* The POWER key where there is no device for it (the X6200), as radio.c posts the base's: told until its job is
 * in. A release dropped by a full queue left the press alone, and its hold timer (front_keys.c, KEYPAD_LONG)
 * powered the radio off: a click became a power-off. power_told: what the GUI was told; the server loop tries
 * again. A press that cannot go in and is let go before there is room is not told at all. Socket thread */
static bool power_down, power_told;

static void power_post(void) {
    if (power_down != power_told) {
        bool down = power_down;

        if (scheduler_put_urgent(power_cb, &down, sizeof(down)))
            power_told = down;
    }
}

static void key_emit(uint16_t code, bool down) {
    ctl_injected();
    if (code == KEY_POWER && dev_power < 0) {
        power_down = down;
        power_post();
        return;
    }
    emit(code == KEY_POWER ? dev_power : dev_keypad, EV_KEY, code, down ? 1 : 0);
}

static int key_code(const char *name) {
    for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); i++)
        if (strcasecmp(keys[i].name, name) == 0)
            return keys[i].code;
    return -1;
}

#ifdef BOARD_DEV_MFK_INNER
/* The relative axis a device reports (an event of another the kernel drops on a write), REL_X when it says none */
static int rel_axis(int fd) {
    unsigned long bits[(REL_MAX + 8 * sizeof(long)) / (8 * sizeof(long))] = {0};

    if (fd < 0 || ioctl(fd, EVIOCGBIT(EV_REL, sizeof(bits)), bits) < 0)
        return REL_X;
    for (int a = 0; a <= REL_MAX; a++)
        if ((bits[a / (8 * sizeof(long))] >> (a % (8 * sizeof(long)))) & 1)
            return a;
    return REL_X;
}
#endif

/* A knob turned n detents (signed, positive clockwise): one event per detent, as the hardware
 * reports them, back to back or gap_ms apart. The main knob counts right turns as positive, VOL
 * and MFK count left turns as positive (knob_device.c, mfk_device.c): their events go out the
 * other way round */
static bool knob_emit(const char *name, int n, int gap_ms) {
    int      fd, axis, dir;

    if (!strcasecmp(name, "main"))
        fd = dev_main, axis = REL_X, dir = 1;
    else if (!strcasecmp(name, "vol"))
        fd = dev_vol, axis = REL_Y, dir = -1;
    else if (!strcasecmp(name, "mfk"))
        fd = dev_mfk, axis = REL_Z, dir = -1;
#ifdef BOARD_DEV_MFK_INNER
    else if (!strcasecmp(name, "ring"))         /* the inner ring: what the MFK controls (knob_device.c: left +) */
        fd = dev_ring, axis = ring_axis, dir = -1;
#endif
    else
        return false;
    if (n > 50) n = 50;
    if (n < -50) n = -50;
    if (gap_ms < 0) gap_ms = 0;
    if (gap_ms > 100) gap_ms = 100;
    if (gap_ms * abs(n) > 1000) gap_ms = 1000 / abs(n);     /* the server thread waits it out: a second at most */
    ctl_injected();
    for (int i = 0; i < abs(n); i++) {
        if (i && gap_ms)
            usleep(gap_ms * 1000);
        emit(fd, EV_REL, axis, n > 0 ? dir : -dir);
    }
    return true;
}

static void client_release_keys(client_t *c) {
    for (int i = 0; i < c->nheld; i++)
        key_emit(c->held[i], false);
    c->nheld = 0;
}

/* ---- Clients ------------------------------------------------------------------------ */

static void client_flush(client_t *c) {
    if (c->fd < 0 || !c->out_len)
        return;
    ssize_t n = send(c->fd, c->out, c->out_len, MSG_NOSIGNAL | MSG_DONTWAIT);
    if (n > 0) {
        c->out_len -= n;
        memmove(c->out, c->out + n, c->out_len);
    }
}

/* A whole frame or nothing: a slow client loses frames, never gets a cut one. Any thread. */
static bool client_frame(client_t *c, uint8_t opcode, const void *p1, size_t l1, const void *p2, size_t l2) {
    uint8_t head[WS_HEAD_MAX];
    size_t  hl = ws_frame_head(head, opcode, l1 + l2);
    bool    ok = false;

    pthread_mutex_lock(&c->lock);
    if (c->fd >= 0 && c->up && c->out_len + hl + l1 + l2 <= OUT_SIZE) {
        memcpy(c->out + c->out_len, head, hl);
        c->out_len += hl;
        if (l1) {
            memcpy(c->out + c->out_len, p1, l1);
            c->out_len += l1;
        }
        if (l2) {
            memcpy(c->out + c->out_len, p2, l2);
            c->out_len += l2;
        }
        client_flush(c);
        ok = true;
    }
    bool left = c->out_len > 0;
    pthread_mutex_unlock(&c->lock);
    /* What the socket did not take now goes as soon as it can: the server thread asks for POLLOUT only when it
     * builds its poll set, and slept up to 100 ms with the end of a frame waiting */
    if (left)
        wake();
    return ok;
}

static void client_text(client_t *c, const char *s) {
    client_frame(c, WS_OP_TEXT, s, strlen(s), NULL, 0);
}

static void client_textf(client_t *c, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void client_textf(client_t *c, const char *fmt, ...) {
    char    buf[256];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n > 0 && n < (int)sizeof(buf))
        client_text(c, buf);
}

static void client_close(client_t *c) {
    banner_drop((int)(c - clients));    /* its bench banner goes with it */
    client_release_keys(c);
    atomic_store(&c->tune_want, 0);
    if (c->tune_on) {               /* its TUNE goes with it */
        c->tune_on = false;
        ext_tune_stop_owner(TUNE_BY_PANEL + (int)(c - clients), true);
    }
    ctl_release(CTL_BROWSER, (int)(c - clients));
    if (c->wide) {                  /* its wide spectrum goes with it */
        c->wide = false;
        radio_psd_wide(false);
    }
    pthread_mutex_lock(&c->lock);
    if (c->fd >= 0) {
        close(c->fd);
        c->fd = -1;
        atomic_fetch_sub(&nclients, 1);
    }
    if (c->panel)
        atomic_fetch_sub(&npanel, 1);
    c->ws      = false;
    c->up      = false;
    c->funnel  = false;
    c->panel   = false;
    c->fax     = false;
    c->appwf   = false;
    c->out_len = c->in_len = c->text_len = 0;
    pthread_mutex_unlock(&c->lock);
    rx_hold_sync();                 /* a session without TX gone from control: its hold with it */
}

/* ---- The panel: the radio's state, the spectrum, the spots ---------------------------- */

/* A mode of this radio: SAM and WFM only where the base has them (audit B15) */
static bool mode_supported(int32_t m) {
    return m >= 0 && m <= radio_mode_last && (m < radio_mode_sam || (radio_caps() & HW_CAP_SAM_WFM));
}

/* LVGL thread */
/* 'dark 0|1' on the GUI's thread (screen_light.h backlight_bench_dark) */
static void dark_apply(void *arg) {
    backlight_bench_dark(*(bool *)arg);
}

/* 'key ESC 1': ESC as a keyboard's comes (key_input.c's keypad indev): LVGL's key to what the MFK is on, then the
 * cancel event, as LVGL's keypad indev sends them on its press. The radios have no ESC key (VOL's press is ESC in a
 * window only with speech on, front_keys.c), so the remote's was the only way to the guide's ESC without a keyboard */
static void esc_apply(void *arg) {
    (void)arg;
    lv_obj_t *f = keyboard_group ? lv_group_get_focused(keyboard_group) : NULL;

    if (!f)
        return;
    lv_group_send_data(keyboard_group, LV_KEY_ESC);
    if (lv_obj_is_valid(f) && lv_group_get_focused(keyboard_group) == f)
        lv_event_send(f, LV_EVENT_CANCEL, NULL);
}

/* 'batt_fake EXT,BAT,CAP,CHG' or 'batt_fake 0' on the GUI's thread (app_sentry_batt_fake) */
typedef struct {
    bool  on, chg;
    float ext, bat;
    int   cap;
} batt_fake_t;

static void batt_fake_apply(void *arg) {
    batt_fake_t *f = (batt_fake_t *)arg;

    app_sentry_batt_fake(f->on, f->ext, f->bat, f->cap, f->chg);
}

static void panel_apply(void *arg) {
    pcmd_t *p = (pcmd_t *)arg;

    switch (p->id) {
        case P_FREQ:
            backlight_tick();
            if (!main_screen_freq_locked() && cfg_is_valid_hw_freq(p->a))
                main_screen_set_freq((uint64_t)p->a);
            else
                atomic_store(&state_resend, true);  /* locked since panel_set looked: no page keeps what it asked (C13) */
            break;
        case P_MODE:
            if (!main_screen_mode_locked() && mode_supported(p->a))
                cparam_i_set(cfg_cur_mode, p->a);
            else
                atomic_store(&state_resend, true);
            break;
        case P_AGC:    cparam_i_set(cfg_cur_agc, LV_CLAMP(0, p->a, 3)); break;
        /* CW's key tone, as KEY 1:2's Tone sets it (10 Hz a step, 400-1200): the state's kt. The bench's measure of the
         * X6200's resonance at another tone (orch cw-noise-tone) set it through the KEY page and the MFK, whose page
         * key steps through its pages: a press too many put the MFK on the keyer's ratio (2026-11-25) */
        case P_KT:     param_i_set(cfg_key_tone, LV_CLAMP(400, p->a, 1200) / 10 * 10); break;
        case P_PRE:    cparam_i_set(cfg_cur_pre, p->a != 0); break;
        case P_ATT:    cparam_i_set(cfg_cur_att, p->a != 0); break;
        case P_NB:     param_i_set(cfg_nb, p->a != 0); break;
        case P_NR:     param_i_set(cfg_nr, p->a != 0); break;
        case P_SQL:    param_i_set(cfg_squelch, LV_CLAMP(0, p->a, BOARD_SQL_MAX)); break;
        case P_RFG:    param_i_set(cfg_rfgain, LV_CLAMP(0, p->a, BOARD_RFG_MAX)); break;
        case P_VOL:    param_i_set(cfg_volume, LV_CLAMP(0, p->a, BOARD_VOL_MAX)); break;
        case P_PWR:    cfg_pwr_set(LV_CLAMP((int)(BOARD_PWR_MIN * 10), p->a, (int)(BOARD_PWR_MAX * 10)) / 10.0f); break;
        case P_STEP:   param_i_set(cfg_mode_freq_step, LV_CLAMP(1, p->a, CFG_FREQ_STEP_MAX)); break;
        case P_ZOOM:   param_i_set(cfg_mode_zoom, LV_CLAMP(ZOOM_MIN, p->a, ZOOM_MAX)); break;   /* zoom_span.h */
        case P_BAND:
            if (!main_screen_band_locked())
                cfg_band_load_next(p->a > 0);
            else
                atomic_store(&state_resend, true);
            break;
        case P_VFO:    cfg_vfo_toggle(); break;
        case P_FILTER:
            /* CW and CW-R keep a width centred on the key tone: set it whole. Edge by edge, each edge's setter took it
             * for the width about the key tone, so 0-500 at a 700 Hz tone went 0-1400 and then to 1 Hz (the 1:1
             * suite, 2026-11-23) */
            if (cparam_i_get(cfg_cur_mode) == radio_mode_cw || cparam_i_get(cfg_cur_mode) == radio_mode_cwr) {
                cparam_i_set(cfg_cur_filter_bw, p->b - p->a);
                break;
            }
            if (p->b > cparam_i_get(cfg_cur_filter_high)) {
                cparam_i_set(cfg_cur_filter_high, p->b);
                cparam_i_set(cfg_cur_filter_low, p->a);
            } else {
                cparam_i_set(cfg_cur_filter_low, p->a);
                cparam_i_set(cfg_cur_filter_high, p->b);
            }
            break;
        case P_ATU:    param_i_set(cfg_atu_enabled, p->a != 0); break;
        case P_LOCK:   main_screen_user_lock_freq(p->a != 0); break;   /* the user's: an app's hold stays */
        case P_TXIO:   param_i_set(cfg_band_tx_i_offset, LV_CLAMP(-10000, p->a, 10000)); break;
        case P_TXQO:   param_i_set(cfg_band_tx_q_offset, LV_CLAMP(-10000, p->a, 10000)); break;
        case P_TXIG:   param_i_set(cfg_band_tx_iq_gain, LV_CLAMP(-32767, p->a, 32767)); break;
        case P_TXIP:   param_i_set(cfg_band_tx_iq_phase, LV_CLAMP(-32767, p->a, 32767)); break;
        case P_LINEIN: radio_set_line_in((uint8_t)LV_CLAMP(0, p->a, 36)); break;
        case P_SPLIT:  param_i_set(cfg_band_split, p->a != 0); break;
        case P_RIT:    param_i_set(cfg_rit, LV_CLAMP(-BOARD_RIT_MAX, p->a, BOARD_RIT_MAX)); break;
        case P_XIT:    param_i_set(cfg_xit, LV_CLAMP(-BOARD_XIT_MAX, p->a, BOARD_XIT_MAX)); break;
        case P_HEARD:  app_sentry_set_heard(p->a); break;
        /* The 1:1 suite's: the band's IF shift (the X6100's base; the GUI's own range) and the compressor's ratio */
        case P_IFS:    param_i_set(cfg_band_if_shift, LV_CLAMP(-40000, p->a, 40000)); break;
        case P_COMP:   param_i_set(cfg_comp, LV_CLAMP(1, p->a, 8)); break;
        /* G's own channel, its memory only (the bench puts it back as found): 0 none, a frequency this radio tunes */
        case P_WCH:    app_sentry_g_channel_set(p->a, LV_CLAMP(-1, p->b, (int32_t)radio_mode_last)); break;
        case P_BCH:    app_sentry_b_channel_set(p->a); break;
        case P_GSDR:   app_sentry_g_sdr_set(p->a); break;
        case P_GMP:    app_sentry_gmrs_panel(p->a != 0); break;
        case P_GNP:    app_sentry_ghostnet_page(p->a != 0); break;
        case P_TPWR:   /* the Settings slider's range (tune_tx.h) */
            cfg_tune_pwr_set(LV_CLAMP((int)lroundf(TUNE_PWR_MIN_W * 10), p->a, (int)lroundf(TUNE_PWR_MAX_W * 10))
                             / 10.0f);
            break;
    }
}

static bool panel_put(pcmd_id_t id, int32_t a, int32_t b) {
    pcmd_t p = {.id = id, .a = a, .b = b};
    return scheduler_put(panel_apply, &p, sizeof(p));
}

/* A "set" refused, in words; and the state goes out to the client again, changed or not, so a page that showed
 * what it asked for shows the radio's again (audit C13) */
static void set_refused(client_t *c, const char *why) {
    client_textf(c, "err %s", why);
    atomic_store(&c->state_due, true);
}

/* "set NAME VALUE [VALUE2]", for the LVGL thread. What panel_apply would drop without a word (the frequency
 * locked, by LOCK or an app, or one this radio does not tune) is refused here first; one locked in between is
 * still dropped there, with the state to every page again (state_resend) */
static void panel_set(client_t *c, const char *name, const char *v1, const char *v2) {
    static const struct {
        const char *name;
        pcmd_id_t   id;
    } names[] = {
        {"freq", P_FREQ}, {"mode", P_MODE}, {"agc", P_AGC},   {"pre", P_PRE},   {"att", P_ATT},
        {"nb", P_NB},     {"nr", P_NR},     {"sql", P_SQL},   {"rfg", P_RFG},   {"vol", P_VOL},
        {"pwr", P_PWR},   {"step", P_STEP}, {"zoom", P_ZOOM}, {"band", P_BAND}, {"vfo", P_VFO},
        {"filter", P_FILTER}, {"atu", P_ATU}, {"lock", P_LOCK},
        {"txio", P_TXIO}, {"txqo", P_TXQO}, {"txig", P_TXIG}, {"txip", P_TXIP},
        {"linein", P_LINEIN},
        {"split", P_SPLIT}, {"rit", P_RIT}, {"xit", P_XIT}, {"heard", P_HEARD},
        {"ifs", P_IFS},   {"comp", P_COMP}, {"wch", P_WCH}, {"tpwr", P_TPWR},
        {"kt", P_KT},     {"bch", P_BCH},   {"gsdr", P_GSDR}, {"gmp", P_GMP},
        {"gnp", P_GNP},
    };
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
        if (strcasecmp(names[i].name, name))
            continue;
        int32_t a = v1 ? (int32_t)strtol(v1, NULL, 10) : 0;
        int32_t b = v2 ? (int32_t)strtol(v2, NULL, 10) : 0;
        if (names[i].id == P_FILTER) {
            a = abs(a), b = abs(b);
            if (a > b) { int32_t t = a; a = b; b = t; }
        }
        if (names[i].id == P_MODE && !mode_supported(a))
            set_refused(c, "mode: not on this radio");
        else if (names[i].id == P_FREQ && main_screen_freq_locked())
            set_refused(c, "freq: locked (LOCK, or an app holds the frequency)");
        else if (names[i].id == P_FREQ && !cfg_is_valid_hw_freq(a))
            set_refused(c, "freq: not a frequency this radio tunes");
        else if (names[i].id == P_WCH && a != 0 && !cfg_is_valid_hw_freq(a))
            set_refused(c, "wch: not a frequency this radio tunes");
        else if (names[i].id == P_BCH && app_sentry_page() != 'B')
            set_refused(c, "bch: only while the Sentry shows B");
        else if (names[i].id == P_GSDR && app_sentry_page() != 'G')
            set_refused(c, "gsdr: only while the Sentry shows G");
        else if (names[i].id == P_GMP && app_sentry_page() != 'F')
            set_refused(c, "gmp: only while the Sentry shows F");
        else if (names[i].id == P_GNP && app_sentry_page() != 'F')
            set_refused(c, "gnp: only while the Sentry shows F");
        else if (names[i].id == P_IFS && !(radio_caps() & HW_CAP_IF_SHIFT))
            set_refused(c, "ifs: this radio's base has no IF shift");   /* the X6200's: only the dial would move */
        else if (names[i].id == P_COMP && !(radio_caps() & HW_CAP_COMP))
            set_refused(c, "comp: this radio's base has no compressor");   /* Xiegu's own X6100 base (radio.c) */
        else if (names[i].id == P_XIT && a != 0 && !(radio_caps() & HW_CAP_XIT))
            set_refused(c, "xit: this radio's base has no XIT");   /* the X6200's keys the dial whatever it says */
        else if (!panel_put(names[i].id, a, b)) {
            char why[48];                       /* named as the others: a page takes "busy..." for its PTT's refusal */
            snprintf(why, sizeof(why), "%s: the radio is busy, try again", names[i].name);
            set_refused(c, why);
        }
        return;
    }
    client_textf(c, "err unknown setting %s", name);
    atomic_store(&c->state_due, true);
}

/* Any thread */
static void pstate_read(pstate_t *s) {
    memset(s, 0, sizeof(*s));           /* compared whole with memcmp: its padding too (the int64s in sdr) */
    s->freq  = cparam_i_get(cfg_fg_freq);
    s->mode  = cparam_i_get(cfg_cur_mode);
    s->flo   = cparam_i_get(cfg_cur_filter_low);
    s->fhi   = cparam_i_get(cfg_cur_filter_high);
    s->kt    = param_i_get(cfg_key_tone);       /* CW: the filter edges are tones, the band is around the dial */
    s->cwrise = radio_cw_tone_dir(radio_mode_cw) > 0;
    s->agc   = cparam_i_get(cfg_cur_agc);
    s->pre   = cparam_i_get(cfg_cur_pre);
    s->att   = cparam_i_get(cfg_cur_att);
    s->nb    = param_i_get(cfg_nb);
    s->nr    = param_i_get(cfg_nr);
    s->sql   = param_i_get(cfg_squelch);
    s->rfg   = param_i_get(cfg_rfgain);
    s->txio  = param_i_get(cfg_band_tx_i_offset);
    s->txqo  = param_i_get(cfg_band_tx_q_offset);
    s->txig  = param_i_get(cfg_band_tx_iq_gain);
    s->txip  = param_i_get(cfg_band_tx_iq_phase);
    s->linein = params.line_in;
    s->vol   = param_i_get(cfg_volume);
    s->pwr10 = (int32_t)lroundf(param_f_get(cfg_pwr) * 10.0f);
    s->step  = param_i_get(cfg_mode_freq_step);
    s->zoom  = param_i_get(cfg_mode_zoom);
    s->vfo   = param_i_get(cfg_band_current_vfo);
    s->atu   = param_i_get(cfg_atu_enabled);
    s->bat   = radio_get_battery();
    s->tx    = radio_on_air() || radio_get_modem();
    s->btx   = radio_get_state() == RADIO_TX;
    s->lock  = main_screen_freq_locked();
    s->ulock = main_screen_freq_user_locked();
    s->tune  = ext_tune_on();
    s->tune_s = ext_tune_limit_s();
    s->tpwr10 = (int32_t)lroundf(param_f_get(cfg_tune_pwr) * 10.0f);
    s->rxo   = radio_rx_only_held();
    s->ask   = tci_ask_open();
    s->txf   = radio_tx_freq();
    s->split = param_i_get(cfg_band_split);
    s->rit   = param_i_get(cfg_rit);
    s->xit   = param_i_get(cfg_xit);
    s->ifs   = param_i_get(cfg_band_if_shift);
    s->comp  = param_i_get(cfg_comp);
    app_sentry_g_channel(&s->wch, &s->wchm);
    s->play  = (int32_t)radio_play_mode();
    s->heard = app_sentry_page() ? app_sentry_heard() : -1;
    s->spk   = radio_rxvol_sent();
    s->moni  = radio_moni_sent();
    s->muted = radio_speaker_muted();
    s->tcim  = radio_tci_muted();
    s->mic   = radio_get_mic();
    s->plays = bench_player_busy();
    s->rxw   = bench_rxwav_busy();
    s->av    = main_screen_app_variant();
    const char *app = main_screen_digital_app();
    memset(s->app, 0, sizeof(s->app));      /* compared whole with memcmp */
    snprintf(s->app, sizeof(s->app), "%s", app ? app : "");
    memset(s->win, 0, sizeof(s->win));
    snprintf(s->win, sizeof(s->win), "%s", main_screen_window_name());
    memset(s->pg, 0, sizeof(s->pg));
    s->pg[0] = app_sentry_page();
    app_sentry_a_state(&s->alock, &s->aheld, &s->aplace);
    {
        const char *bi;
        uint32_t    bc;

        app_sentry_batt_drawn(&bi, &bc);
        memset(s->bicon, 0, sizeof(s->bicon));
        snprintf(s->bicon, sizeof(s->bicon), "%s", bi);
        s->bcol = (int32_t)bc;
    }
    app_sentry_sdr_state(&s->sdr);
    memset(s->fp, 0, sizeof(s->fp));
    snprintf(s->fp, sizeof(s->fp), "%s", radio_fingerprint());
}

/* The state as the GUI thread has it between its own changes: read there every PANEL_MS while a client is connected,
 * and the panel thread sends that copy. Read on the panel thread, a tune caught halfway went out: the Scanner's next
 * channel in a band (30 m) had loaded the band's mode (CW) while the dial still read the channel before (7.6452),
 * 'state {"freq":7645200,"mode":4}' for 60 ms (the bench, 12-04) */
static pthread_mutex_t pstate_mux = PTHREAD_MUTEX_INITIALIZER;
static pstate_t        pstate_gui;
static bool            pstate_have;

static void pstate_tick_cb(lv_timer_t *t) {
    pstate_t s;
    (void)t;

    if (atomic_load(&nclients) == 0) {
        pthread_mutex_lock(&pstate_mux);
        pstate_have = false;            /* nobody to send it to: none kept, so the next client gets a fresh one */
        pthread_mutex_unlock(&pstate_mux);
        return;
    }
    pstate_read(&s);
    pthread_mutex_lock(&pstate_mux);
    pstate_gui  = s;
    pstate_have = true;
    pthread_mutex_unlock(&pstate_mux);
}

/* The GUI thread's last state: false before it has read one */
static bool pstate_get(pstate_t *s) {
    pthread_mutex_lock(&pstate_mux);
    bool have = pstate_have;
    if (have)
        *s = pstate_gui;
    pthread_mutex_unlock(&pstate_mux);
    return have;
}

static void pstate_line(char *buf, size_t n, const pstate_t *s) {
    snprintf(buf, n,
             "state {\"freq\":%d,\"mode\":%d,\"flo\":%d,\"fhi\":%d,\"kt\":%d,\"agc\":%d,\"pre\":%d,\"att\":%d,"
             "\"nb\":%d,\"nr\":%d,\"sql\":%d,\"rfg\":%d,\"vol\":%d,\"pwr\":%d.%d,\"step\":%d,\"zoom\":%d,"
             "\"vfo\":%d,\"atu\":%d,\"bat\":%d,\"tx\":%d,\"lock\":%d,\"tune\":%d,\"tune_s\":%d,\"tpwr\":%d,\"ulock\":%d,"
             "\"cwrise\":%d,\"zmin\":%d,\"rxo\":%d,\"ask\":%d,\"txio\":%d,\"txqo\":%d,\"txig\":%d,\"txip\":%d,"
             "\"linein\":%d,\"txf\":%d,\"split\":%d,\"rit\":%d,\"xit\":%d,\"play\":%d,\"heard\":%d,\"spk\":%d,"
             "\"moni\":%d,\"muted\":%d,\"tcim\":%d,\"mic\":%d,\"plays\":%d,\"rxw\":%d,\"ifs\":%d,\"comp\":%d,\"wch\":%d,\"wchm\":%d,\"av\":%d,"
             "\"app\":\"%s\",\"win\":\"%s\",\"pg\":\"%s\",\"fp\":\"%s\",\"bhz\":%lld,\"bpre\":\"%s\",\"bmode\":\"%s\",\"bname\":\"%s\","
             "\"bscan\":%d,\"ghz\":%lld,\"garm\":%d,\"gno\":\"%s\",\"sdr\":%d,\"fsel\":\"%s\",\"gmp\":%d,"
             "\"gmhz\":%lld,\"gmrx\":%d,\"glamp\":\"%s\",\"btx\":%d,\"dsel\":\"%s\",\"esel\":\"%s\",\"alock\":%d,"
             "\"aheld\":%d,\"aplace\":%d,\"bicon\":\"%s\",\"bcol\":%d}",
             s->freq, s->mode, s->flo, s->fhi, s->kt, s->agc, s->pre, s->att, s->nb, s->nr, s->sql, s->rfg, s->vol,
             s->pwr10 / 10, s->pwr10 % 10, s->step, s->zoom, s->vfo, s->atu, s->bat, s->tx, s->lock, s->tune, s->tune_s,
             s->tpwr10, s->ulock, s->cwrise, ZOOM_MIN, s->rxo, s->ask, s->txio, s->txqo, s->txig, s->txip, s->linein, s->txf,
             s->split, s->rit, s->xit, s->play, s->heard, s->spk, s->moni, s->muted, s->tcim, s->mic, s->plays, s->rxw, s->ifs,
             s->comp, s->wch, s->wchm, s->av, s->app, s->win, s->pg, s->fp, (long long)s->sdr.bhz, s->sdr.bpre,
             s->sdr.bmode, s->sdr.bname, s->sdr.bscan, (long long)s->sdr.ghz, s->sdr.garm, s->sdr.gno, s->sdr.sdr,
             s->sdr.fsel, s->sdr.gmp, (long long)s->sdr.gmhz, s->sdr.gmrx, s->sdr.glamp, s->btx, s->sdr.dsel, s->sdr.esel,
             s->alock, s->aheld, s->aplace, s->bicon, s->bcol);
}

/* A string into JSON: quotes and backslashes escaped, control characters dropped */
/* The length of the well-formed UTF-8 sequence at s, 0 for none (an overlong form, a surrogate,
 * a stray continuation byte, a Latin-1 byte: a cluster comment arrives in any encoding) */
static int utf8_seq(const unsigned char *s) {
    unsigned char c = s[0], lo = 0x80, hi = 0xBF;
    int           len;

    if (c < 0x80)
        return 1;
    if (c >= 0xC2 && c <= 0xDF)
        len = 2;
    else if (c >= 0xE0 && c <= 0xEF) {
        len = 3;
        if (c == 0xE0)
            lo = 0xA0;
        else if (c == 0xED)
            hi = 0x9F;
    } else if (c >= 0xF0 && c <= 0xF4) {
        len = 4;
        if (c == 0xF0)
            lo = 0x90;
        else if (c == 0xF4)
            hi = 0x8F;
    } else
        return 0;
    if (s[1] < lo || s[1] > hi)
        return 0;
    for (int i = 2; i < len; i++)
        if ((s[i] & 0xC0) != 0x80)
            return 0;
    return len;
}

/* A JSON string, and valid UTF-8 whatever the source: a browser drops the WebSocket on a text frame
 * it can't decode. A byte outside a well-formed sequence becomes '?', a control character is left out */
/* "focus?"'s snapshot (focus_follow, below) */
static pthread_mutex_t focus_mux = PTHREAD_MUTEX_INITIALIZER;
static char            focus_txt[320], focus_kind[12];
static bool            focus_edit;
/* "cfg? mfk_ctrl"'s, taken with it: the MFK's control as its knob line says it, "Name: value", and whether a turn
 * changes the value (edit) or chooses the control. The knob line's own text is drawn dim over the frequency scale,
 * where the bench's OCR could not find "Cluster order" in 40 turns (2026-11-29) */
static char            mfk_txt[96];
static bool            mfk_edit;
/* and the name of the row the focus is on: a Settings row's label (column 0 of the grid row its control is in, a
 * switch or a slider having no text of its own: the walks' OCR read 'Daily base check's switch as 'C ___ | CS AL',
 * 2026-11-29) */
static char            focus_row[96];
/* and the selected cell of the first list (a table) under the focus: a window that keeps the focus itself (MSG > CW)
 * shows its list's row there, which the whole window's text buried (2026-11-29) */
static char            focus_cell[160];
/* and which object it is (its address): a row of three switches without text read alike three detents running, and
 * the walks took it for the page's end (Display's Popups Freq/Info/TX, 2026-11-29) */
static uintptr_t       focus_id;

static size_t json_str(char *out, size_t n, const char *s) {
    size_t k = 0;
    if (n < 3)
        return 0;
    out[k++] = '"';
    while (*s && k + 3 < n) {
        unsigned char ch = (unsigned char)*s;
        if (ch == '"' || ch == '\\') {
            out[k++] = '\\';
            out[k++] = (char)ch;
            s++;
        } else if (ch < 0x20) {
            s++;
        } else if (ch < 0x80) {
            out[k++] = (char)ch;
            s++;
        } else {
            int len = utf8_seq((const unsigned char *)s);
            if (!len) {
                out[k++] = '?';
                s++;
            } else {
                if (k + len + 2 > n)    /* the sequence, the closing quote and the end: all or nothing */
                    break;
                memcpy(out + k, s, len);
                k += len;
                s += len;
            }
        }
    }
    out[k++] = '"';
    out[k]   = 0;
    return k;
}

static uint16_t utc_now_min(void) {
    time_t    now = time(NULL);
    struct tm tm;
    gmtime_r(&now, &tm);
    return (uint16_t)(tm.tm_hour * 60 + tm.tm_min);
}

static void panel_broadcast(const char *s) {
    for (int i = 0; i < MAX_CLIENTS; i++)
        if (clients[i].fd >= 0 && clients[i].up && clients[i].panel)
            client_text(&clients[i], s);
}

/* The bands and the band plan: to one client, when it subscribes */
static void panel_hello(client_t *c) {
    static int32_t start[32], stop[32];
    static char    names[32][16];
    static char    buf[4096];       /* the plan with bands of the band list added: more than 2 KB */
    size_t         k = 0;

    client_textf(c, "modes %d", radio_caps() & HW_CAP_SAM_WFM ? radio_mode_last + 1 : radio_mode_sam);
    client_textf(c, "volmax %d", BOARD_VOL_MAX);
    client_textf(c, "pwrmax %d", (int)(BOARD_PWR_MAX * 10));   /* in tenths of a watt, as set pwr */
    int n = cfg_bands_active(start, stop, names, 32);
    k += snprintf(buf + k, sizeof(buf) - k, "bands [");
    for (int i = 0; i < n && k < sizeof(buf) - 64; i++) {
        k += snprintf(buf + k, sizeof(buf) - k, "%s{\"n\":", i ? "," : "");
        k += json_str(buf + k, sizeof(buf) - k, names[i]);
        k += snprintf(buf + k, sizeof(buf) - k, ",\"a\":%d,\"b\":%d}", start[i], stop[i]);
    }
    snprintf(buf + k, sizeof(buf) - k, "]");
    client_text(c, buf);

    k = snprintf(buf, sizeof(buf), "plan [");
    int32_t a, b;
    int     type;
    for (int i = 0; band_plan_segment(i, &a, &b, &type) && k < sizeof(buf) - 48; i++)
        k += snprintf(buf + k, sizeof(buf) - k, "%s[%d,%d,%d]", i ? "," : "", a, b, type);
    snprintf(buf + k, sizeof(buf) - k, "]");
    client_text(c, buf);
}

/* The spots the radio shows (its own filters), newest last, as the page needs them */
static void panel_spots(uint32_t *gen, bool force) {
    static cluster_spot_t   spots[CLUSTER_MAX_SPOTS];
    static cluster_filter_t flt;
    static time_t           flt_mtime = -1;
    static char             buf[SPOT_MAX * 140 + 32];
    static const char *const mode_cls[] = {"", "CW", "SSB", "", "DIG", "", "", "", "AM"};

    uint32_t g = *gen;
    int      n = cluster_client_snapshot(spots, CLUSTER_MAX_SPOTS, &g);
    if (n < 0) {
        if (!force)
            return;
        g = *gen - 1;       /* not the store's generation: the copy is made */
        n = cluster_client_snapshot(spots, CLUSTER_MAX_SPOTS, &g);
        if (n < 0)
            n = 0;
    }
    *gen = g;
    time_t m = cluster_config_mtime();
    if (m != flt_mtime) {
        flt_mtime = m;
        cluster_filter_load(&flt);
    }
    uint16_t now = utc_now_min();
    size_t   k   = snprintf(buf, sizeof(buf), "spots [");
    int      sent = 0;
    for (int i = n - 1; i >= 0 && sent < SPOT_MAX; i--) {     /* newest first */
        const cluster_spot_t *s = &spots[i];
        if (!cluster_filter_pass(&flt, s, now))
            continue;
        if (k + 256 > sizeof(buf))     /* json_str doubles '"' and '\\': a spot can take ~225 bytes */
            break;
        uint8_t cls = cluster_spot_mode_class(s);
        k += snprintf(buf + k, sizeof(buf) - k, "%s{\"f\":%d,\"c\":", sent ? "," : "", s->freq_hz);
        k += json_str(buf + k, sizeof(buf) - k, s->dx);
        k += snprintf(buf + k, sizeof(buf) - k, ",\"m\":\"%s\",\"a\":%u,\"s\":", cls < 9 ? mode_cls[cls] : "",
                      cluster_age_min(s->utc_min, now));
        k += json_str(buf + k, sizeof(buf) - k, s->spotter);
        k += snprintf(buf + k, sizeof(buf) - k, ",\"k\":");
        k += json_str(buf + k, sizeof(buf) - k, s->comment);
        k += snprintf(buf + k, sizeof(buf) - k, ",\"al\":%d}", cluster_alert_match(&flt, s) >= 0);
        sent++;
    }
    if (k > sizeof(buf) - 2)            /* snprintf counts what did not fit: never past the end for the ']' */
        k = sizeof(buf) - 2;
    snprintf(buf + k, sizeof(buf) - k, "]");
    for (int i = 0; i < MAX_CLIENTS; i++) {
        client_t *c = &clients[i];
        if (c->fd >= 0 && c->up && c->panel)
            client_frame(c, WS_OP_TEXT, buf, strlen(buf), NULL, 0);
    }
}

/* ---- The apps: the FT8 list, the CW decoder, the log ----------------------------------- */

static pthread_mutex_t app_mux = PTHREAD_MUTEX_INITIALIZER;
static struct {
    uint32_t    id;
    cell_data_t cell;
} ft8_ring[FT8_RING];
static uint32_t    ft8_ids;         /* rows seen; a row's slot is id % FT8_RING */
static char        cw_new[512];     /* decoded since the last flush */
static size_t      cw_new_len;
static char        cw_hist[CW_HIST + 1];
static size_t      cw_hist_len;
static char        note_new[1024];  /* on-screen messages since the last flush, each ended by a NUL */
static size_t      note_new_len;
static uint32_t    boot_id;         /* this GUI run, told in "hello" */
#define LOG_ANSWERS 64
static struct {                     /* the last log commands' answers: id 0 is the old "log" without one */
    uint64_t who;                   /* the session that sent it: older pages count from 1 (audit B07) */
    uint64_t id;                    /* the page's number: random, 53 bits, from any tab of the browser (C03) */
    uint64_t sum;                   /* its QSO's text, hashed: the receipt is this QSO's only (audit C03) */
    uint8_t  result;                /* 0 still with the GUI thread, 1 logged, 2 refused */
    bool     told;                  /* gone out to the session's panel clients */
} log_ans[LOG_ANSWERS];
static int         log_ans_next;
static atomic_bool log_pending;     /* an answer waits to go out */

/* A row as JSON: "ft8r {...}" */
static void ft8_row_line(char *buf, size_t n, uint32_t id, const cell_data_t *cd) {
    size_t k = snprintf(buf, n, "ft8r {\"id\":%u,\"t\":%d,\"x\":", id, (int)cd->cell_type);
    k += json_str(buf + k, n - k, cd->text);
    k += snprintf(buf + k, n - k, ",\"c\":");
    k += json_str(buf + k, n - k, cd->meta.call_de);
    k += snprintf(buf + k, n - k, ",\"g\":");
    k += json_str(buf + k, n - k, cd->meta.grid);
    k += snprintf(buf + k, n - k, ",\"f\":%d,\"snr\":%d,\"me\":%d,\"w\":%d,\"d\":%d,\"p\":%d,\"odd\":%d,\"k\":",
                  (int)(cd->meta.freq_hz + 0.5f), cd->meta.local_snr, cd->meta.to_me, (int)cd->worked_type, cd->dist,
                  cd->pota, cd->odd);
    k += json_str(buf + k, n - k, cd->country);
    snprintf(buf + k, n - k, ",\"mi\":%d}", decode_list_miles());   /* d in km, shown in miles (#227) */
}

/* LVGL thread (decode_list.c): kept, and to the panel clients at once */
void remote_server_ft8_row(const void *cell) {
    const cell_data_t *cd = cell;
    char               line[512];
    uint32_t           id;

    pthread_mutex_lock(&app_mux);
    id = ++ft8_ids;
    ft8_ring[id % FT8_RING].id   = id;
    ft8_ring[id % FT8_RING].cell = *cd;
    pthread_mutex_unlock(&app_mux);
    if (!atomic_load(&npanel))
        return;
    ft8_row_line(line, sizeof(line), id, cd);
    panel_broadcast(line);
}

/* LVGL thread (wefax_window.c): a row of the WeFax picture coming in, to the pages that asked for them ("wefax rows
 * 1"), binary: {u16 0xFFFE, u16 width, u32 its number in the picture, from 1; 1 again is a new picture}, then a grey
 * byte a pixel. The Panel takes binary frames for the spectrum: only the pages that asked get these. A client with
 * no room loses the row, and the page draws the one before in its place (the number says one is missing) */
void remote_server_wefax_row(const uint8_t *row, unsigned width, uint32_t number) {
    struct {
        uint16_t mark, w;
        uint32_t n;
    } hdr = {0xFFFE, (uint16_t)width, number};

    if (!atomic_load(&npanel))
        return;
    for (int i = 0; i < MAX_CLIENTS; i++) {
        client_t *c = &clients[i];
        if (c->fd < 0 || !c->up || !c->panel || !c->fax)
            continue;
        pthread_mutex_lock(&c->lock);
        bool room = c->out_len < PANEL_ROOM;
        pthread_mutex_unlock(&c->lock);
        if (room)
            client_frame(c, WS_OP_BINARY, &hdr, sizeof(hdr), row, width);
    }
}

/* LVGL thread (ft8_window.c): a row of the FT8 app's own waterfall, to the pages that asked for them ("ft8 wf 1"),
 * binary: {u16 0xFFFD, u16 bins, u16 low Hz, u16 high Hz}, then an int8 a bin, dB over the noise floor: the audio
 * the app decodes, from its filter's low edge to its high one (the Panel's spectrum is the receiver's, wider and
 * coarser). As the WeFax rows: only to the pages that asked, and a client with no room loses the row */
void remote_server_app_wf(const float *db, unsigned n, int lo_hz, int hi_hz) {
    struct {
        uint16_t mark, n, lo, hi;
    } hdr = {0xFFFD, (uint16_t)n, (uint16_t)LV_CLAMP(0, lo_hz, 65535), (uint16_t)LV_CLAMP(0, hi_hz, 65535)};
    int8_t row[2048];

    if (!atomic_load(&npanel) || !n || n > sizeof(row))
        return;
    for (unsigned i = 0; i < n; i++)
        row[i] = (int8_t)(db[i] < -128.0f ? -128 : db[i] > 127.0f ? 127 : lroundf(db[i]));
    for (int i = 0; i < MAX_CLIENTS; i++) {
        client_t *c = &clients[i];
        if (c->fd < 0 || !c->up || !c->panel || !c->appwf)
            continue;
        pthread_mutex_lock(&c->lock);
        bool room = c->out_len < PANEL_ROOM;
        pthread_mutex_unlock(&c->lock);
        if (room)
            client_frame(c, WS_OP_BINARY, &hdr, sizeof(hdr), row, n);
    }
}

/* The WeFax app as JSON: "wefax {...}" */
static void wefax_status_line(char *buf, size_t n, const wefax_status_t *s) {
    size_t k = snprintf(buf, n, "wefax {\"open\":%d,\"auto\":%d,\"fax\":%d,\"tx\":%d,\"txp\":%d,\"gen\":%u,"
                        "\"rows\":%u,\"freq\":%d,\"saves\":%u,\"station\":", s->open, s->auto_mode, s->fax_on, s->tx,
                        s->tx_pct, s->gen, s->rows, s->freq, s->saves);
    k += json_str(buf + k, n - k, s->station);
    k += snprintf(buf + k, n - k, ",\"saved\":");
    k += json_str(buf + k, n - k, s->saved);
    k += snprintf(buf + k, n - k, ",\"plan\":%d,\"next\":", s->plan);
    k += json_str(buf + k, n - k, s->plan_next);
    snprintf(buf + k, n - k, "}");
}

/* Any thread (the CW decoder's) */
void remote_server_cw_text(const char *text) {
    size_t n = strlen(text);

    pthread_mutex_lock(&app_mux);
    if (cw_new_len + n < sizeof(cw_new)) {
        memcpy(cw_new + cw_new_len, text, n);
        cw_new_len += n;
    }
    if (n < CW_HIST) {
        if (cw_hist_len + n > CW_HIST) {        /* the oldest make room, a letter of two bytes (Å) whole */
            size_t drop = cw_hist_len + n - CW_HIST;
            while (drop < cw_hist_len && ((unsigned char)cw_hist[drop] & 0xC0) == 0x80)
                drop++;
            memmove(cw_hist, cw_hist + drop, cw_hist_len - drop);
            cw_hist_len -= drop;
        }
        memcpy(cw_hist + cw_hist_len, text, n);
        cw_hist_len += n;
    }
    pthread_mutex_unlock(&app_mux);
}

void remote_server_note(const char *text) {
    size_t n = strlen(text) + 1;

    pthread_mutex_lock(&app_mux);
    if (note_new_len + n <= sizeof(note_new)) {     /* more than a kilobyte in 50 ms: the rest dropped */
        memcpy(note_new + note_new_len, text, n);
        note_new_len += n;
    }
    pthread_mutex_unlock(&app_mux);
}

/* ---- "cfg NAME VALUE", "cfg? NAME": a setting by its database name, for the bench's tests ----------------------
 * The stored settings (cfg/settings_manager.h: "cw_parse", "key_train", "cw_decoder_snr_3", "agc_hang", "moni",
 * "transverter_0_pwr"...: the global ones, then the current band's and mode's) and the older ones of params.h below.
 * The set through the setting's own validator on the LVGL thread, as the Settings pages set it; the bench reads it back
 * with "cfg? NAME" (answered "cfg NAME VALUE", or "err cfg: no NAME") and puts back what it changed. */
typedef enum { LP_BOOL, LP_U8, LP_U16, LP_I32, LP_FLOAT, LP_STR } lp_kind_t;

/* The font or the theme set: saved and the theme applied live, as Settings > Display and the web Display page do (a
 * theme that has its own font keeps it: fonts_apply) */
static void look_after(void) {
    params_flush();
    cfg_api_flush_all();
    main_screen_set_theme(params.theme_name.x);
}

static const struct {
    void     *p;
    lp_kind_t kind;
    void    (*after)(void);   /* what the Settings page and the web configurator do after the set, if anything */
} cfg_legacy[] = {
    {&params.js8_speed, LP_U8},          {&params.js8_rx_all, LP_BOOL},     {&params.js8_alerts, LP_U8},
    {&params.js8_log_prompt, LP_BOOL},   {&params.js8_log_activation, LP_U8}, {&params.js8_auto, LP_BOOL},
    {&params.js8_ghostnet, LP_BOOL},     {&params.js8_hb, LP_BOOL},         {&params.js8_tx_freq, LP_U16},
    {&params.ft8_tx_freq, LP_U16},       {&params.ft8_cq_modifier, LP_STR}, {&params.sstv_denoise, LP_BOOL},
    {&params.sstv_reply_rx, LP_BOOL},    {&params.sstv_tx_mode, LP_U8},     {&params.mag_alc, LP_BOOL},
    /* the idle minutes re-read (cfg_socket.cpp disp_apply): a set alone left the saver's timer as it was */
    {&params.screen_saver, LP_U8, backlight_settings_changed},
    {&params.screen_saver_min, LP_U16, backlight_settings_changed},  {&params.cw_bcn_start, LP_I32},
    {&params.cw_bcn_until, LP_U8},       {&params.cw_bcn_sends, LP_U16},    {&params.cw_bcn_end, LP_I32},
    {&params.qth, LP_STR},               {&params.callsign, LP_STR},
    /* the look (the bench's tests put back what a Settings walk could not, 2026-11-28) */
    {&params.font, LP_U8, look_after},   {&params.theme_name, LP_STR, look_after},
    {&params.freq_accel, LP_U8},
};

static int cfg_legacy_find(const char *name) {
    for (size_t i = 0; i < sizeof(cfg_legacy) / sizeof(cfg_legacy[0]); i++) {
        if (!strcmp(((params_bool_t *)cfg_legacy[i].p)->name, name))     /* each type's name comes first */
            return (int)i;
    }
    return -1;
}

static bool cfg_value(const char *name, char *out, size_t n) {
    if (cfg_text_get(name, out, n))
        return true;
    if (!strcmp(name, "msg_cw_beacon")) {       /* read only: MSG > CW's switches, kept while the GUI runs */
        snprintf(out, n, "%d", dialog_msg_cw_beacon_s());
        return true;
    }
    if (!strcmp(name, "msg_cw_qrss")) {
        snprintf(out, n, "%d", dialog_msg_cw_qrss());
        return true;
    }
    if (!strcmp(name, "digi_dx")) {             /* read only: the keyboard modes' DX call (PSK's DX button; the bench) */
        snprintf(out, n, "%s", digi_qso_dx());
        return true;
    }
    if (!strcmp(name, "audio_held")) {          /* read only: the listeners a voice link holds ("station" while a
                                                 * Zello or SVX message plays over the Internet radio), "" none */
        audio_held_names(out, n);
        return true;
    }
    if (!strcmp(name, "wf_rows")) {             /* read only: rows given to the main waterfall since the start (still
                                                   while an app rests it: JS8's main_dsp) */
        snprintf(out, n, "%u", (unsigned)dsp_waterfall_rows());
        return true;
    }
    if (!strcmp(name, "wf_3d_peaks")) {         /* read only: the columns a held peak was drawn on in the last 3D
                                                   picture (Display's 3D peaks; 0 off) */
        snprintf(out, n, "%u", waterfall_3d_peak_cols());
        return true;
    }
    if (!strcmp(name, "mfk_ctrl")) {            /* read only: the MFK's control "Name: value", then " (edit)" while a
                                                   turn changes it or " (choose)" while a turn chooses the control */
        pthread_mutex_lock(&focus_mux);
        snprintf(out, n, "%s (%s)", mfk_txt[0] ? mfk_txt : "none", mfk_edit ? "edit" : "choose");
        pthread_mutex_unlock(&focus_mux);
        return true;
    }
    if (!strcmp(name, "js8_aside")) {           /* read only: JS8's list faint while the main knob moves the TX
                                                 * offset (#159), 1/0: back 2.5 s after the last turn */
        snprintf(out, n, "%d", dialog_js8_list_aside() ? 1 : 0);
        return true;
    }
    if (!strcmp(name, "rx_dsp_off")) {          /* read only: an app holds the base's NR, NB and notches off: 1/0 */
        snprintf(out, n, "%d", radio_rx_dsp_off() ? 1 : 0);
        return true;
    }
    if (!strcmp(name, "vnet_path")) {           /* read only: Zello's/SVX's audio path: radio, listen or talk */
        snprintf(out, n, "%s", vnet_path_name());
        return true;
    }
    if (!strcmp(name, "language")) {            /* read only: the GUI's language ("" English), applied at a start */
        snprintf(out, n, "%s", params.language.x);
        return true;
    }
    if (!strcmp(name, "spmode")) {              /* read only: the spectrum's mode switch (Settings > Display) */
        snprintf(out, n, "%d", params.spmode.x ? 1 : 0);
        return true;
    }
    if (!strcmp(name, "radio_caps")) {          /* read only: what the base can do (radio_types.h HW_CAP_*, a number) */
        snprintf(out, n, "%u", (unsigned)radio_caps());
        return true;
    }
    if (!strcmp(name, "cwt_target")) {          /* read only: the CW Trainer's group or call being played or keyed
                                                 * back ("" none): the bench checks the trainer against it, as the
                                                 * radio's decoder copying its own sidetone garbles it */
        snprintf(out, n, "%s", dialog_cw_trainer_target());
        return true;
    }
    if (!strcmp(name, "cwt_state")) {           /* read only: closed, due, ready, playing, listen, result */
        snprintf(out, n, "%s", dialog_cw_trainer_state());
        return true;
    }
    if (!strcmp(name, "cwt_hint")) {            /* read only: the CW Trainer's hint line as shown ("" closed) */
        dialog_cw_trainer_hint(out, n);
        return true;
    }
    if (!strcmp(name, "cwk_head")) {            /* read only: the CW Keyboard's head as drawn ("" closed) */
        dialog_cw_kbd_head(out, n);
        return true;
    }
    if (!strcmp(name, "cwt_heard")) {           /* read only: what the trainer heard of the answer ('*': not a character) */
        snprintf(out, n, "%s", dialog_cw_trainer_heard());
        return true;
    }
    if (!strcmp(name, "cw_tune_view")) {        /* read only: where the tuning bars are drawn and the lit one's colour
                                                 * (cw_tune_view_text): the bench reads the colour from here, not from
                                                 * pixels the spectrum's own trace changes too */
        cw_tune_view_text(out, n);
        return true;
    }
    if (!strcmp(name, "cw_tune_hz")) {          /* read only: the CW tuning bars' offset in Hz (cw_tune_set_freq's: in
                                                 * CW the dial minus the station as the X6100 hears it, a bar per 10
                                                 * Hz), "" when none was lit in the last second: the bench judges the
                                                 * bars against the tone it measures */
        int hz;

        if (cw_tune_recent(&hz))
            snprintf(out, n, "%d", hz);
        else
            out[0] = 0;
        return true;
    }
    if (!strcmp(name, "rtl_over")) {            /* read only: the SDR channel listened to over the noise of the
                                                 * stick's picture, dB (as the squelch takes it), "" none: the bench
                                                 * knows its station is there before it judges what the speaker
                                                 * played */
        float db = rtl_spectrum_level();

        if (db >= 0)
            snprintf(out, n, "%.1f", db);
        else
            out[0] = 0;
        return true;
    }
    if (!strcmp(name, "dark")) {                /* read only: the bench's 'dark 1' in force (screen_light.h) */
        snprintf(out, n, "%d", backlight_bench_dark_on() ? 1 : 0);
        return true;
    }
    if (!strcmp(name, "upd_state")) {           /* read only: the update question's state (update_watch.h): idle,
                                                 * fetching, asking, installing, restart */
        snprintf(out, n, "%s", update_watch_state());
        return true;
    }
    if (!strcmp(name, "a_tx_rows")) {           /* read only: A's history rows drawn on the air (app_sentry.c) */
        snprintf(out, n, "%u", (unsigned)app_sentry_tx_rows());
        return true;
    }
    if (!strncmp(name, "beacons_heard_", 14)) { /* read only: a band's beacons heard ("20m"...): "i:snr:slot,..." (the
                                                 * beacon's index, dB over the band's noise, the slot's UTC start) */
        int b = -1;
        for (int k = 0; k < BEACON_BANDS; k++)
            if (!strcmp(name + 14, beacon_band_name[k])) b = k;
        if (b < 0) return false;
        size_t o = 0;
        out[0] = 0;
        for (int i = 0; i < BEACONS_N && o + 24 < n; i++) {
            const beacon_heard_t *h = beacons_heard(i, b);
            if (h && h->heard) o += snprintf(out + o, n - o, "%s%d:%d:%lld", o ? "," : "", i, h->snr, (long long)h->when);
        }
        return true;
    }
    int i = cfg_legacy_find(name);
    if (i < 0)
        return false;
    void *p = cfg_legacy[i].p;
    switch (cfg_legacy[i].kind) {
        case LP_BOOL:  snprintf(out, n, "%d", ((params_bool_t *)p)->x); break;
        case LP_U8:    snprintf(out, n, "%u", ((params_uint8_t *)p)->x); break;
        case LP_U16:   snprintf(out, n, "%u", ((params_uint16_t *)p)->x); break;
        case LP_I32:   snprintf(out, n, "%d", (int)((params_int32_t *)p)->x); break;
        case LP_FLOAT: snprintf(out, n, "%g", ((params_float_t *)p)->x); break;
        case LP_STR:   snprintf(out, n, "%s", ((params_str_t *)p)->x); break;
    }
    return true;
}

/* The stored settings of what a base may lack (radio_caps): "cfg NAME VALUE" refuses them where it has not got it, as
 * the GUI shows them nowhere there and sends them to no base (radio.c). Reading them ("cfg? NAME") still answers */
static const struct {
    const char *name;
    uint32_t    cap;
    const char *what;
} cfg_by_cap[] = {
    {"comp", HW_CAP_COMP, "no compressor"},
    {"comp_threshold_offset", HW_CAP_COMP_SHAPE, "no compressor threshold"},
    {"comp_makeup_offset", HW_CAP_COMP_SHAPE, "no compressor makeup"},
    {"cessb_on", HW_CAP_CESSB, "no CESSB"},
    {"cessb_power_up", HW_CAP_CESSB, "no CESSB"},
    {"cw_peak_on", HW_CAP_CW_PEAK, "no CW peak filter"},
    {"cw_peak_q", HW_CAP_CW_PEAK, "no CW peak filter"},
    {"agc_knee", HW_CAP_AGC_SHAPE, "no AGC knee (it takes it and changes nothing)"},
    {"agc_slope", HW_CAP_AGC_SHAPE, "no AGC slope (it takes it and changes nothing)"},
    {"tx_filter_low", HW_CAP_TX_FILTER, "no TX filter"},
    {"tx_filter_high", HW_CAP_TX_FILTER, "no TX filter"},
    {"fm_emphasis", HW_CAP_FM_EMP, "no FM emphasis"},
    {"if_shift", HW_CAP_IF_SHIFT, "no IF shift"},
    {"dnf_auto", HW_CAP_DNF_AUTO, "no auto notch"},
};

/* What this radio's base lacks of the setting NAME, or NULL */
static const char *cfg_base_lacks(const char *name) {
    uint32_t caps = radio_caps();

    for (size_t i = 0; i < sizeof(cfg_by_cap) / sizeof(cfg_by_cap[0]); i++) {
        if (!strcmp(cfg_by_cap[i].name, name))
            return caps & cfg_by_cap[i].cap ? NULL : cfg_by_cap[i].what;
    }
    return NULL;
}

typedef struct {
    char name[48];
    char value[96];
} cfg_put_t;

static void cfg_apply(void *arg) {
    const cfg_put_t *q = arg;

    if (cfg_text_set(q->name, q->value))
        return;
    int i = cfg_legacy_find(q->name);
    if (i < 0)
        return;
    void *p = cfg_legacy[i].p;
    long  v = strtol(q->value, NULL, 10);
    switch (cfg_legacy[i].kind) {
        case LP_BOOL:  params_bool_set(p, v != 0); break;
        case LP_U8: {
            params_uint8_t *u = p;
            if (u->max > u->min)
                v = LV_CLAMP(u->min, v, u->max);
            params_uint8_set(u, (uint8_t)LV_CLAMP(0, v, 255));
            break;
        }
        case LP_U16:   params_uint16_set(p, (uint16_t)LV_CLAMP(0, v, 65535)); break;
        case LP_I32:   params_int32_set(p, (int32_t)v); break;
        case LP_FLOAT: params_float_set(p, strtof(q->value, NULL)); break;
        case LP_STR:   params_str_set(p, q->value); break;
    }
    if (cfg_legacy[i].after)
        cfg_legacy[i].after();
}

typedef struct {
    char name[32];
    bool hold;
} btn_put_t;

static void btn_apply(void *arg) {
    const btn_put_t *q = arg;
    buttons_press_named(q->name, q->hold);
}

/* "type TEXT": the text window open (a reference, a QSO, a callsign...) given TEXT and its Enter (the bench's) */
typedef struct {
    char text[96];
} type_put_t;

static void type_apply(void *arg) {
    const type_put_t *q = arg;
    if (!textarea_window_enter(q->text))
        dialog_cw_kbd_type(q->text);    /* the CW Keyboard's own line (its on-screen keyboard is the text window) */
}

/* "hkey NAME 1|0": a hand mic key pressed or let go, as the base reports one (the bench's: V/M, UP, DOWN, F1, F2) */
static void hkey_apply(void *arg) {
    hkey_put(*(const uint32_t *)arg);
}

/* "cwsend TEXT": the text keyed by the radio's own keyer, as a CW message or the CW keyboard sends it (the bench's: the
 * CW Trainer's answers as a paddle's would come, without a TCI client's session round them). In CW or CW-R with the
 * keyer idle; the keyer's first key down is the radio's to refuse, as for any send. LVGL thread */
static void cwsend_apply(void *arg) {
    const char *t = (const char *)arg;
    int32_t     m = cparam_i_get(cfg_cur_mode);

    if ((m == radio_mode_cw || m == radio_mode_cwr) && cw_encoder_state() == CW_ENCODER_IDLE)
        cw_encoder_send(t, false);
}

/* "cwstop": a message the keyer is sending (any: cwsend's, MSG > CW's, a beacon's) stopped. LVGL thread */
static void cwstop_apply(void *arg) {
    (void)arg;
    if (cw_encoder_state() != CW_ENCODER_IDLE)
        cw_encoder_stop();
}

/* The JS8 messages kept for a page that opens later, ours too. A message still coming in has one place, written
 * again as its frames arrive (the same msg_id), so the page grows its row */
#define JS8_RING 64
static struct {
    uint32_t         id;            /* ours, from 1; 0 unused */
    remote_js8_msg_t m;
} js8_ring[JS8_RING];
static uint32_t js8_ids;

/* A message as JSON: "js8r {...}" */
static void js8_msg_line(char *buf, size_t n, uint32_t id, const remote_js8_msg_t *m) {
    size_t k = snprintf(buf, n, "js8r {\"id\":%u,\"utc\":%d,\"snr\":%d,\"f\":%d,\"sp\":%d,\"tx\":%d,\"me\":%d,"
                        "\"cq\":%d,\"hb\":%d,\"grp\":%d,\"lc\":%d,\"part\":%d,\"chk\":%d,\"fr\":",
                        id, (int)m->utc, m->snr, m->freq_hz, m->submode, m->tx, m->to_me, m->cq, m->heartbeat,
                        m->to_group, m->low_confidence, m->partial, m->checksum);
    k += json_str(buf + k, n - k, m->from);
    k += snprintf(buf + k, n - k, ",\"to\":");
    k += json_str(buf + k, n - k, m->to);
    k += snprintf(buf + k, n - k, ",\"g\":");
    k += json_str(buf + k, n - k, m->grid);
    k += snprintf(buf + k, n - k, ",\"x\":");
    k += json_str(buf + k, n - k - 1, m->text);     /* room for the closing brace, whatever the text */
    snprintf(buf + k, n - k, "}");
}

#define JS8_LINE (REMOTE_JS8_TEXT * 2 + 512)       /* a js8r line: the text with every character escaped fits */

/* LVGL thread (js8_window.c): kept, and to the panel clients at once */
void remote_server_js8_msg(const remote_js8_msg_t *m) {
    static char line[JS8_LINE];     /* this thread's alone */
    uint32_t    id;
    int         at = -1;

    pthread_mutex_lock(&app_mux);
    if (!m->tx && m->msg_id)        /* more of a message already kept */
        for (int i = 0; i < JS8_RING && at < 0; i++)
            if (js8_ring[i].id && !js8_ring[i].m.tx && js8_ring[i].m.msg_id == m->msg_id && js8_ring[i].m.partial)
                at = i;
    if (at < 0) {
        id = ++js8_ids;
        at = id % JS8_RING;
    } else {
        id = js8_ring[at].id;
    }
    js8_ring[at].id = id;
    js8_ring[at].m  = *m;
    pthread_mutex_unlock(&app_mux);
    if (!atomic_load(&npanel))
        return;
    js8_msg_line(line, sizeof(line), id, m);
    panel_broadcast(line);
}

/* The JS8 app's commands by their word: "js8 WORD" */
static const struct {
    const char     *name;
    remote_js8_rc_t rc;
} js8_words[] = {{"cq", REMOTE_JS8_CQ},         {"autocq", REMOTE_JS8_AUTOCQ}, {"hbnow", REMOTE_JS8_HBNOW},
                 {"hb", REMOTE_JS8_HB},         {"auto", REMOTE_JS8_AUTO},     {"hold", REMOTE_JS8_HOLD},
                 {"speed", REMOTE_JS8_SPEED},   {"stop", REMOTE_JS8_STOP},     {"txfreq", REMOTE_JS8_TXFREQ},
                 {"select", REMOTE_JS8_SELECT}, {"send", REMOTE_JS8_SEND}};
#define JS8_WORDS (sizeof(js8_words) / sizeof(js8_words[0]))

static const char *js8_word(int rc) {
    for (size_t i = 0; i < JS8_WORDS; i++)
        if ((int)js8_words[i].rc == rc)
            return js8_words[i].name;
    return "";
}

/* The JS8 app as JSON: "js8 {...}"; "notefor" is the word of the command the note answers (a page that sent a
 * message waits for "send"'s) */
static void js8_status_line(char *buf, size_t n, const remote_js8_status_t *s) {
    size_t k = snprintf(buf, n, "js8 {\"open\":%d,\"busy\":%d,\"sending\":%d,\"acq\":%d,\"hb\":%d,\"auto\":%d,"
                        "\"hold\":%d,\"speed\":%d,\"frame\":%d,\"frames\":%d,\"txf\":%d,\"selhz\":%d,\"hbmin\":%d,"
                        "\"next\":%d,\"notes\":%u,\"noteerr\":%d,\"notefor\":\"%s\",\"note\":", s->open, s->busy,
                        s->sending, s->auto_cq, s->hb, s->auto_on, s->hold, s->speed, s->frame, s->frames, s->txf,
                        s->sel_hz, s->hb_min, s->next_s, s->notes, s->note_err, js8_word(s->note_cmd));
    k += json_str(buf + k, n - k, s->note);
    k += snprintf(buf + k, n - k, ",\"sel\":");
    k += json_str(buf + k, n - k, s->sel);
    k += snprintf(buf + k, n - k, ",\"where\":");
    k += json_str(buf + k, n - k, s->where);
    k += snprintf(buf + k, n - k, ",\"text\":");
    k += json_str(buf + k, n - k - 1, s->text);
    snprintf(buf + k, n - k, "}");
}

/* The rows kept and the CW text so far: to a client that just subscribed */
static void panel_app_history(client_t *c) {
    char line[CW_HIST * 2 + 16];

    pthread_mutex_lock(&app_mux);
    uint32_t first = ft8_ids > FT8_RING ? ft8_ids - FT8_RING + 1 : 1;
    for (uint32_t id = first; id <= ft8_ids; id++) {
        if (ft8_ring[id % FT8_RING].id != id)
            continue;
        ft8_row_line(line, 512, id, &ft8_ring[id % FT8_RING].cell);
        client_text(c, line);
    }
    uint32_t jfirst = js8_ids > JS8_RING ? js8_ids - JS8_RING + 1 : 1;
    for (uint32_t id = jfirst; id <= js8_ids; id++) {
        if (js8_ring[id % JS8_RING].id != id)
            continue;
        js8_msg_line(line, sizeof(line), id, &js8_ring[id % JS8_RING].m);
        client_text(c, line);
    }
    if (cw_hist_len) {
        char text[CW_HIST + 1];
        memcpy(text, cw_hist, cw_hist_len);
        text[cw_hist_len] = 0;
        size_t k = snprintf(line, sizeof(line), "cw ");
        json_str(line + k, sizeof(line) - k, text);
        client_text(c, line);
    }
    pthread_mutex_unlock(&app_mux);
}

/* New CW text to everyone, from the panel thread */
static void panel_cw_flush(void) {
    char text[512], line[1100];

    pthread_mutex_lock(&app_mux);
    size_t n = cw_new_len;
    memcpy(text, cw_new, n);
    text[n]    = 0;
    cw_new_len = 0;
    pthread_mutex_unlock(&app_mux);
    if (!n)
        return;
    size_t k = snprintf(line, sizeof(line), "cw ");
    json_str(line + k, sizeof(line) - k, text);
    panel_broadcast(line);
}

/* New on-screen messages to everyone, from the panel thread: one 'msg "TEXT"' line each */
static void panel_note_flush(void) {
    char notes[sizeof(note_new)], line[1100];

    pthread_mutex_lock(&app_mux);
    size_t n = note_new_len;
    memcpy(notes, note_new, n);
    note_new_len = 0;
    pthread_mutex_unlock(&app_mux);
    for (size_t at = 0; at < n; at += strlen(notes + at) + 1) {
        size_t k = snprintf(line, sizeof(line), "msg ");
        json_str(line + k, sizeof(line) - k, notes + at);
        panel_broadcast(line);
    }
}

static void ft8_status_line(char *buf, size_t n, const ft8_status_t *s) {
    size_t k = snprintf(buf, n, "ft8 {\"open\":%d,\"proto\":%d,\"cq\":%d,\"tx\":%d,\"auto\":%d,\"hold\":%d,\"sending\":%d,\"txf\":%d,\"next\":",
                        s->open, s->proto, s->cq, s->tx, s->auto_on, s->hold, s->sending, s->tx_freq);
    k += json_str(buf + k, n - k, s->next);
    k += snprintf(buf + k, n - k, ",\"in\":%d,\"slot\":%d,\"rep\":%d,\"qso\":%d,\"hound\":%d,\"nocall\":%d,\"logged\":",
                  s->in_ms, s->slot_ms, s->repeats, s->qso, s->hound, s->nocall);
    k += json_str(buf + k, n - k, s->logged);
    snprintf(buf + k, n - k, ",\"logged_s\":%d}", s->logged_s);
}

/* What the panel asks of the apps, on the LVGL thread */
typedef enum { A_FT8_OPEN, A_FT8_CLOSE, A_FT8, A_WEFAX_OPEN, A_WEFAX_CLOSE, A_WEFAX, A_JS8_OPEN, A_JS8_CLOSE, A_JS8,
               A_LOG, A_APP_OPEN, A_APP_CLOSE, A_SENTRY, A_BANNER } acmd_id_t;

typedef struct {
    acmd_id_t   id;
    int         what;       /* ft8_rc_t, wefax_rc_t, remote_js8_rc_t */
    int32_t     arg;
    bool        has_cell;
    cell_data_t cell;
    char        text[512];  /* A_LOG's QSO; A_JS8's message (500 characters at most) or call */
    uint64_t    log_id;     /* A_LOG: the page's number for its answer, 0 for none */
    uint64_t    who;        /* A_LOG: the session it came from */
    uint64_t    sum;        /* A_LOG: its text as sent, hashed (log_sum) */
} acmd_t;

/* The session a client logs under: its token's hash folded (FNV-1a); the one value for the unpaired */
static uint64_t sess_key(const client_t *c) {
    uint64_t h = 1469598103934665603ULL;

    pthread_mutex_lock(&sess_mux);
    if (c->sess >= 0 && c->sess < nsessions)
        for (size_t k = 0; k < sizeof(sessions[0].hash); k++)
            h = (h ^ sessions[c->sess].hash[k]) * 1099511628211ULL;
    pthread_mutex_unlock(&sess_mux);
    return h;
}

/* A QSO's text as the page sent it, hashed (FNV-1a): what a receipt is for */
static uint64_t log_sum(const char *text) {
    uint64_t h = 1469598103934665603ULL;

    for (const char *p = text; *p; p++)
        h = (h ^ (uint8_t)*p) * 1099511628211ULL;
    return h;
}

/* A log command's place in the ring: its own if it has one (queued earlier), else the next */
static int log_slot(uint64_t who, uint64_t id) {
    if (id)
        for (int i = 0; i < LOG_ANSWERS; i++)
            if (log_ans[i].id == id && log_ans[i].who == who)
                return i;
    int i = log_ans_next;
    log_ans_next = (log_ans_next + 1) % LOG_ANSWERS;
    log_ans[i].who = who;
    log_ans[i].id  = id;
    return i;
}

/* A log command queued for the GUI thread: "pending" to a query until its answer is in */
static void log_queued(uint64_t who, uint64_t id, uint64_t sum) {
    pthread_mutex_lock(&app_mux);
    int i = log_slot(who, id);
    log_ans[i].sum    = sum;
    log_ans[i].result = 0;
    log_ans[i].told   = true;
    pthread_mutex_unlock(&app_mux);
}

/* The answer to a log command, kept; the panel thread tells the session's clients */
static void log_answer(uint64_t who, uint64_t id, uint64_t sum, bool ok) {
    pthread_mutex_lock(&app_mux);
    int i = log_slot(who, id);
    log_ans[i].sum    = sum;
    log_ans[i].result = ok ? 1 : 2;
    log_ans[i].told   = false;
    pthread_mutex_unlock(&app_mux);
    atomic_store(&log_pending, true);
}

/* "logq? ID CALL|...": the answer kept for this session's ID, pending while the GUI thread has it, or
 * unknown (the radio restarted, the command never arrived, or the answer is too old to be kept:
 * the page leaves it to the operator). Kept for another QSO under that number: "conflict", that
 * QSO's answer is not this one's (audit C03). A page from before C03 asks without the QSO */
static void log_query(client_t *c, uint64_t id, const char *text) {
    const char *r   = "unknown";
    uint64_t    who = sess_key(c);

    pthread_mutex_lock(&app_mux);
    for (int i = 0; i < LOG_ANSWERS; i++)
        if (log_ans[i].id == id && id && log_ans[i].who == who)
            r = text && log_ans[i].sum != log_sum(text) ? "conflict"
              : log_ans[i].result == 1 ? "ok" : log_ans[i].result == 2 ? "no" : "pending";
    pthread_mutex_unlock(&app_mux);
    client_textf(c, "logged %llu %s", (unsigned long long)id, r);
}

/* The answers not yet told, from the panel thread: each to the panel clients of its session.
 * Older pages count their QSOs from 1, so a receipt broadcast to all confirmed another page's
 * QSO 1 (audit B07) */
static void log_flush(void) {
    struct { uint64_t who; uint64_t id; uint8_t result; } out[LOG_ANSWERS];
    int  n = 0;
    char line[64];

    if (!atomic_exchange(&log_pending, false))
        return;
    pthread_mutex_lock(&app_mux);
    for (int i = 0; i < LOG_ANSWERS; i++) {
        if (!log_ans[i].result || log_ans[i].told)
            continue;
        log_ans[i].told = true;
        out[n].who = log_ans[i].who, out[n].id = log_ans[i].id, out[n].result = log_ans[i].result;
        n++;
    }
    pthread_mutex_unlock(&app_mux);
    for (int k = 0; k < n; k++) {
        if (out[k].id)
            snprintf(line, sizeof(line), "logged %llu %s", (unsigned long long)out[k].id, out[k].result == 1 ? "ok" : "no");
        else
            snprintf(line, sizeof(line), "logged %s", out[k].result == 1 ? "ok" : "no");
        for (int i = 0; i < MAX_CLIENTS; i++)
            if (clients[i].fd >= 0 && clients[i].up && clients[i].panel && sess_key(&clients[i]) == out[k].who)
                client_text(&clients[i], line);
    }
}

static void app_apply(void *arg) {
    acmd_t *a = (acmd_t *)arg;

    switch (a->id) {
        case A_FT8_OPEN:
            if (!dialog_type_is_run(dialog_ft8)) {
                backlight_tick();
                main_screen_start_app(ACTION_APP_FT8);
            }
            break;
        case A_FT8_CLOSE:
            if (dialog_type_is_run(dialog_ft8))
                main_screen_close_app();
            break;
        case A_FT8:
            ft8_window_remote((ft8_rc_t)a->what, a->arg, a->has_cell ? &a->cell : NULL);
            break;
        case A_WEFAX_OPEN:
            if (!dialog_type_is_run(dialog_wefax)) {
                backlight_tick();
                main_screen_start_app(ACTION_APP_WEFAX);
            }
            break;
        case A_WEFAX_CLOSE:
            if (dialog_type_is_run(dialog_wefax))
                main_screen_close_app();
            break;
        case A_WEFAX:
            wefax_window_remote((wefax_rc_t)a->what);
            break;
        case A_JS8_OPEN:
            if (!js8_window_running()) {
                backlight_tick();
                main_screen_start_app(ACTION_APP_JS8);
            }
            break;
        case A_JS8_CLOSE:
            if (js8_window_running())
                main_screen_close_app();
            break;
        case A_JS8:
            js8_window_remote((remote_js8_rc_t)a->what, a->arg, a->text);
            break;
        case A_LOG:
            log_answer(a->who, a->log_id, a->sum, dialog_field_qso_log(a->text));
            break;
        case A_APP_OPEN:
            backlight_tick();
            main_screen_start_app((press_action_t)a->arg);
            break;
        case A_APP_CLOSE:
            /* a window, or RTTY: the one app that is the main screen's panel, no window (screen_main.c). The Sentry
             * itself, the home screen, closed to the main screen as its CLASSIC RADIO does: closed, the home rule
             * opened it again and the second close of close_apps() took it or not by timing (the X6200 kept the
             * Sentry, the X6100 went to the main screen: orch remote3-panel-open, 12-04) */
            if (dialog_type_is_run(dialog_sentry)) main_screen_home_pause(true);
            if (dialog_is_run() || rtty_get_state() != RTTY_OFF) main_screen_close_app();
            break;
        case A_SENTRY:
            backlight_tick();
            app_sentry_open_at((char)a->arg);
            break;
        case A_BANNER:
            bench_banner_set(a->text);
            break;
    }
}

/* Session WHO's bench banner, if it is the one showing, taken away */
static void banner_drop(int who) {
    if (atomic_compare_exchange_strong(&banner_by, &who, -1)) {
        acmd_t q = {.id = A_BANNER};

        scheduler_put(app_apply, &q, sizeof(q));
    }
}

/* "ft8 open|close|cq|stop|auto|hold|mode|txcall", "ft8 txfreq HZ", "ft8 reply ID" */
static bool app_ft8_cmd(const char *what, const char *arg) {
    static const struct {
        const char *name;
        ft8_rc_t    rc;
    } rcs[] = {{"cq", FT8_RC_CQ},     {"stop", FT8_RC_STOP},     {"auto", FT8_RC_AUTO},   {"hold", FT8_RC_HOLD},
               {"mode", FT8_RC_MODE}, {"txfreq", FT8_RC_TXFREQ}, {"reply", FT8_RC_REPLY}, {"txcall", FT8_RC_TXCALL},
               {"hound", FT8_RC_HOUND}};
    acmd_t a = {.id = A_FT8};

    if (!strcasecmp(what, "open")) {
        a.id = A_FT8_OPEN;
    } else if (!strcasecmp(what, "close")) {
        a.id = A_FT8_CLOSE;
    } else {
        size_t i = 0;
        while (i < sizeof(rcs) / sizeof(rcs[0]) && strcasecmp(rcs[i].name, what)) i++;
        if (i == sizeof(rcs) / sizeof(rcs[0]))
            return false;
        a.what = rcs[i].rc;
        a.arg  = arg ? (int32_t)strtol(arg, NULL, 10) : 0;
        if (a.what == FT8_RC_REPLY) {
            uint32_t id = (uint32_t)a.arg;
            pthread_mutex_lock(&app_mux);
            if (id && ft8_ring[id % FT8_RING].id == id) {
                a.cell     = ft8_ring[id % FT8_RING].cell;
                a.has_cell = true;
            }
            pthread_mutex_unlock(&app_mux);
            if (!a.has_cell)
                return false;
        }
    }
    scheduler_put(app_apply, &a, sizeof(a));
    return true;
}

/* "wefax open|close|auto|cont|save|clear|plan|unplan": Auto waits for the start tone and saves at the stop tone, Cont
 * takes rows at once, Save writes the rows kept to /mnt/wefax and starts over, Clear drops them, Plan and Unplan turn
 * Auto Plan on and off (the day's charts, wefax/plan.h) */
static bool app_wefax_cmd(const char *what) {
    static const struct {
        const char *name;
        wefax_rc_t  rc;
    } rcs[] = {{"auto", WEFAX_RC_AUTO},   {"cont", WEFAX_RC_CONT}, {"save", WEFAX_RC_SAVE},
               {"clear", WEFAX_RC_CLEAR}, {"plan", WEFAX_RC_PLAN}, {"unplan", WEFAX_RC_UNPLAN}};
    acmd_t a = {.id = A_WEFAX};

    if (!strcasecmp(what, "open")) {
        a.id = A_WEFAX_OPEN;
    } else if (!strcasecmp(what, "close")) {
        a.id = A_WEFAX_CLOSE;
    } else {
        size_t i = 0;
        while (i < sizeof(rcs) / sizeof(rcs[0]) && strcasecmp(rcs[i].name, what)) i++;
        if (i == sizeof(rcs) / sizeof(rcs[0]))
            return false;
        a.what = rcs[i].rc;
    }
    scheduler_put(app_apply, &a, sizeof(a));
    return true;
}

/* "js8 open|close|cq|autocq|hbnow|hb|auto|hold|speed|stop", "js8 txfreq HZ", "js8 select CALL", "js8 send TEXT":
 * the JS8 app's buttons. False for a word it does not know or an argument missing */
static bool app_js8_cmd(const char *what, const char *arg) {
    acmd_t a = {.id = A_JS8};

    if (!strcasecmp(what, "open")) {
        a.id = A_JS8_OPEN;
    } else if (!strcasecmp(what, "close")) {
        a.id = A_JS8_CLOSE;
    } else {
        size_t i = 0;
        while (i < JS8_WORDS && strcasecmp(js8_words[i].name, what)) i++;
        if (i == JS8_WORDS)
            return false;
        a.what = js8_words[i].rc;
        bool needs = a.what == REMOTE_JS8_SELECT || a.what == REMOTE_JS8_SEND || a.what == REMOTE_JS8_TXFREQ;
        if (needs && (!arg || !*arg || strlen(arg) >= sizeof(a.text)))
            return false;
        a.arg = a.what == REMOTE_JS8_TXFREQ ? (int32_t)strtol(arg, NULL, 10) : 0;
        snprintf(a.text, sizeof(a.text), "%s", needs ? arg : "");
    }
    return scheduler_put(app_apply, &a, sizeof(a));
}

/* "log CALL|RSTS|RSTR|NAME|QTH|GRID|COUNTRY" (dialog_field_qso_log's text), the day's log;
 * "logq ID CALL|..." the same, answered with the ID. A queue with no room answers "no" at once:
 * the page must not believe a QSO sent into nothing was logged (audit A21). An ID this session
 * sent before with this QSO is not written again: its answer goes out once more (audit B07). With
 * another QSO it is a "conflict", not written and not answered with the other's result: two tabs
 * of one browser share the session, and pages before C03 each counted from 1 */
static void app_log_cmd(client_t *c, uint64_t id, const char *text) {
    uint64_t who = sess_key(c);
    acmd_t   a   = {.id = A_LOG, .log_id = id, .who = who, .sum = log_sum(text)};

    snprintf(a.text, sizeof(a.text), "%s", text);
    if (id) {
        pthread_mutex_lock(&app_mux);
        for (int i = 0; i < LOG_ANSWERS; i++) {
            if (log_ans[i].id != id || log_ans[i].who != who)
                continue;
            bool same = log_ans[i].sum == a.sum;
            if (same && log_ans[i].result) {
                log_ans[i].told = false;
                atomic_store(&log_pending, true);
            }
            pthread_mutex_unlock(&app_mux);
            if (!same)
                client_textf(c, "logged %llu conflict", (unsigned long long)id);
            return;
        }
        pthread_mutex_unlock(&app_mux);
        log_queued(who, id, a.sum);
    }
    if (!scheduler_put(app_apply, &a, sizeof(a))) {
        if (id)
            log_answer(who, id, a.sum, false); /* told by the panel thread, kept for a query */
        else
            client_text(c, "logged no");
    }
}

/* Panel thread: the spectrum as it comes, the state every PANEL_MS, the meters, the spots */
static void *panel_thread(void *arg) {
    static float   db[WATERFALL_NFFT];
    static int8_t  bins[WATERFALL_NFFT];
    static float   raw[1024];               /* the base's own packet of bins, uncut ("wide 1") */
    static int8_t  rbins[1024];
    uint32_t       raw_seq = 0;
    pstate_t       last = {0};
    ft8_status_t   ft8_last = {0};
    wefax_status_t fax_last = {0};
    uint64_t       fax_ms = 0, js8_ms = 0;
    static remote_js8_status_t js8_last;
    static char    jline[1024];     /* the JS8 state's line: its texts may be escaped whole */
    bool           have_last = false;
    uint32_t       sp_seq = 0, spots_gen = 0, plan_gen = band_plan_gen();
    uint64_t       state_ms = 0, meter_ms = 0, spots_ms = 0, ft8_ms = 0, ft8_sent_ms = 0;
    char           line[1280];     /* the state line: about 950 at most (the bench's checks, B and G's SDR, G's lamp, btx, 2026-11-27;
                                    * D's and E's choice, A's lock and place, 2026-11-28) */
    (void)arg;

    while (true) {
        if (!atomic_load(&npanel)) {
            have_last = false;
            usleep(200000);
            continue;
        }
        uint64_t now = now_ms();

        /* The spectrum: a frame when the DSP has a new one */
        uint32_t center, width, seq;
        if (dsp_spectrum_snapshot(db, WATERFALL_NFFT, &center, &width, &seq) && seq != sp_seq) {
            sp_seq = seq;
            if (center == 0)    /* an old base sends no frequency with its data: the one set, as the waterfall does */
                center = cparam_i_get(cfg_fg_freq) - param_i_get(cfg_band_if_shift) + cparam_i_get(cfg_mode_lo_offset);
            for (int i = 0; i < WATERFALL_NFFT; i++) {
                float v = db[i];
                bins[i] = (int8_t)(v < -128.0f ? -128 : v > 127.0f ? 127 : lroundf(v));
            }
            struct {
                uint16_t mark, n;
                uint32_t center, width, seq;
            } hdr = {0xFFFF, WATERFALL_NFFT, center, width, seq};
            for (int i = 0; i < MAX_CLIENTS; i++) {
                client_t *c = &clients[i];
                if (c->fd < 0 || !c->up || !c->panel)
                    continue;
                pthread_mutex_lock(&c->lock);
                bool room = c->out_len < PANEL_ROOM;
                pthread_mutex_unlock(&c->lock);
                if (room)
                    client_frame(c, WS_OP_BINARY, &hdr, sizeof(hdr), bins, sizeof(bins));
            }
        }

        /* The base's raw spectrum to the clients that asked for it ("wide 1"): {u16 0xFFFC, u16 bins, u32 centre Hz,
         * u32 width Hz, u32 sequence}, then one int8 dBm per bin, the lowest first */
        uint16_t rn;
        uint32_t rspan, rseq;
        bool     rtx;
        if (dsp_psd_raw(raw, (uint16_t)(sizeof(raw) / sizeof(raw[0])), &rn, &rspan, &rtx, &rseq) && rseq != raw_seq && !rtx) {
            raw_seq = rseq;
            uint32_t rc = cparam_i_get(cfg_fg_freq) - param_i_get(cfg_band_if_shift) + cparam_i_get(cfg_mode_lo_offset);
            for (int i = 0; i < rn; i++) {
                float v = raw[i];
                rbins[i] = (int8_t)(v < -128.0f ? -128 : v > 127.0f ? 127 : lroundf(v));
            }
            struct {
                uint16_t mark, n;
                uint32_t center, width, seq;
            } rh = {0xFFFC, rn, rc, rspan, rseq};   /* 0xFFFC: upstream's WeFax rows took 0xFFFE */
            for (int i = 0; i < MAX_CLIENTS; i++) {
                client_t *c = &clients[i];
                if (c->fd < 0 || !c->up || !c->panel || !c->wide)
                    continue;
                pthread_mutex_lock(&c->lock);
                bool room = c->out_len < PANEL_ROOM;
                pthread_mutex_unlock(&c->lock);
                if (room)
                    client_frame(c, WS_OP_BINARY, &rh, sizeof(rh), rbins, rn);
            }
        }

        /* The state: what changed, to everyone; all of it to a new client */
        pstate_t s;
        if (now - state_ms >= PANEL_MS && pstate_get(&s)) {
            state_ms = now;
            bool changed = !have_last || memcmp(&s, &last, sizeof(s)) != 0;
            if (changed) {
                pstate_line(line, sizeof(line), &s);
                last      = s;
                have_last = true;
            }
            bool all_due = atomic_exchange(&state_resend, false);
            for (int i = 0; i < MAX_CLIENTS; i++) {
                client_t *c = &clients[i];
                if (c->fd < 0 || !c->up || !c->panel)
                    continue;
                bool due = atomic_exchange(&c->state_due, false) || all_due;
                if (c->panel_fresh) {
                    c->panel_fresh = false;
                    panel_hello(c);
                    if (!changed)
                        pstate_line(line, sizeof(line), &s);
                    client_text(c, line);
                    ft8_window_status(&ft8_last);
                    ft8_status_line(line, sizeof(line), &ft8_last);
                    client_text(c, line);
                    wefax_window_status(&fax_last);
                    wefax_status_line(line, sizeof(line), &fax_last);
                    client_text(c, line);
                    js8_window_status(&js8_last);
                    js8_status_line(jline, sizeof(jline), &js8_last);
                    client_text(c, jline);
                    panel_app_history(c);
                    if (changed)
                        pstate_line(line, sizeof(line), &s);     /* the line the others get */
                } else if (changed || due) {
                    if (!changed)
                        pstate_line(line, sizeof(line), &s);     /* a "set" refused: the state as it is */
                    client_text(c, line);
                }
            }
        }

        /* Another band plan (Settings > General > Band plan, Auto in another region) or band list: both again */
        uint32_t pg = band_plan_gen();
        if (pg != plan_gen) {
            plan_gen = pg;
            for (int i = 0; i < MAX_CLIENTS; i++)
                if (clients[i].fd >= 0 && clients[i].up && clients[i].panel && !clients[i].panel_fresh)
                    panel_hello(&clients[i]);
        }

        /* The meters */
        if (now - meter_ms >= METER_MS) {
            meter_ms = now;
            if (last.tx) {
                float pwr = 0, swr = 0, alc = tx_info_get_alc(NULL);   /* 0 until this TX's first reading (#53) */
                tx_info_get(&pwr, &swr);
                snprintf(line, sizeof(line), "t %.1f %.2f %.1f", (double)pwr, (double)swr, (double)alc);
            } else {
                snprintf(line, sizeof(line), "m %.1f", (double)meter_get_db());
            }
            panel_broadcast(line);
        }

        /* The spots */
        bool resend = atomic_exchange(&spots_resend, false);
        if (resend || now - spots_ms >= SPOTS_MS) {
            spots_ms = now;
            panel_spots(&spots_gen, resend);
        }

        /* The apps: the FT8 state when it changed, the CW text, a log's answer */
        if (now - ft8_ms >= FT8_MS) {
            ft8_ms = now;
            ft8_status_t fs, a, b;
            ft8_window_status(&fs);
            /* The clocks (the slot countdown, the age of the log) tick on their own: those go
             * once a second, the rest the moment it changes */
            a = fs; b = ft8_last;
            a.in_ms = b.in_ms = 0; a.logged_s = b.logged_s = 0;
            bool ticking = (fs.in_ms >= 0 || fs.logged_s >= 0) && now - ft8_sent_ms >= 1000;
            if (memcmp(&a, &b, sizeof(a)) != 0 || ticking) {
                ft8_last    = fs;
                ft8_sent_ms = now;
                ft8_status_line(line, sizeof(line), &fs);
                panel_broadcast(line);
            }
            /* WeFax: on a change, the rows kept (two a second while a chart comes in) once a second at most */
            wefax_status_t ws, wa, wb;
            wefax_window_status(&ws);
            wa = ws; wb = fax_last;
            wa.rows = wb.rows = 0;
            if (memcmp(&wa, &wb, sizeof(wa)) != 0 || (ws.rows != fax_last.rows && now - fax_ms >= 1000)) {
                fax_last = ws;
                fax_ms   = now;
                wefax_status_line(line, sizeof(line), &ws);
                panel_broadcast(line);
            }
            /* JS8: on a change, the countdown once a second at most */
            remote_js8_status_t js, ja, jb;
            js8_window_status(&js);
            ja = js; jb = js8_last;
            ja.next_s = jb.next_s = 0;
            if (memcmp(&ja, &jb, sizeof(ja)) != 0 || (js.next_s != js8_last.next_s && now - js8_ms >= 1000)) {
                js8_last = js;
                js8_ms   = now;
                js8_status_line(jline, sizeof(jline), &js);
                panel_broadcast(jline);
            }
            panel_cw_flush();
            panel_note_flush();
            log_flush();
        }
        usleep(20000);
    }
    return NULL;
}

/* "key NAME 1|0", "knob main|vol|mfk N", "ping", "screen 0|1", "panel 0|1", "wide 0|1", "set NAME VALUE",
 * "ft8 WHAT [ARG]", "log TEXT", "apps", "open ACTION|sentry L", "close", "banner [TEXT]" */
/* "ctl WHO MINE": who controls the radio, and whether it is this client */
static void ctl_tell(client_t *c) {
    ctl_info_t o;
    char       who[64];

    ctl_get(&o);
    if (o.kind == CTL_LOCAL)
        snprintf(who, sizeof(who), "local");
    else if (o.kind == CTL_TCI)
        snprintf(who, sizeof(who), "tci");
    else if (o.kind == CTL_BROWSER)
        snprintf(who, sizeof(who), "browser %s", o.name);
    else
        snprintf(who, sizeof(who), "none");
    client_textf(c, "ctl %s %d", who, o.kind == CTL_BROWSER && o.id == (int)(c - clients) ? 1 : 0);
    c->ctl_told = ctl_version() + 1;
}

static void role_tell(client_t *c) {
    client_textf(c, "role %s %d %s", role_name(c->role), c->tx_ok ? 1 : 0, c->sess >= 0 ? sessions[c->sess].name : "-");
}

/* The client may do this: the role, and control of the radio for what touches the RF side
 * (taken when free, else the holder is named and the page offers Take control) */
/* A session that may not transmit, in control: the whole radio receive only (radio_rx_only: the base at 0 W, and the
 * GUI's every way to the air refused: PTT, the CW key, the apps' modem, the ATU's tune), not only this server's own
 * TX commands. Its keys and knobs reach the GUI as the radio's own, and up to v0.3.12.28 they could send: a long ATU
 * press tunes, MSG plays a message, an app's keys call (2026-11-18). Held from before its first command in control
 * till control is elsewhere (taken back at the radio, by TCI, released, the session gone); socket thread */
static bool rx_hold;

static void rx_hold_sync(void) {
    ctl_info_t o;
    bool       want;

    ctl_get(&o);
    want = o.kind == CTL_BROWSER && o.id >= 0 && o.id < MAX_CLIENTS && clients[o.id].fd >= 0 && !clients[o.id].tx_ok;
    if (want == rx_hold)
        return;
    rx_hold = want;
    radio_rx_only(want);
    LV_LOG_USER("remote: %s", want ? "a session without TX in control: the radio receive only" :
                                     "control away from the session without TX: receive only off");
}

/* "smc": TX Cal > S-METER's Measure from the remote, on the LVGL thread */
typedef struct {
    int     op;         /* 1 start, 2 stop, 3 put */
    int     fig[3];     /* put: PRE, ATT, RF gain (hundredths of a dB a step) */
} smc_cmd_t;

static void smc_apply(void *arg) {
    smc_cmd_t *q = (smc_cmd_t *)arg;

    if (q->op == 3)
        settings_smeter_put(q->fig[0], q->fig[1], q->fig[2]);
    else
        settings_smeter_measure(q->op == 1);
}

/* "smc RUN PRE ATT RFG NOTE": Measure running (1/0), the figures in use, its last note as a JSON string */
static void smc_answer(client_t *c) {
    int32_t fig[3];
    char    note[192], out[320];
    bool    run = settings_smeter_status(fig, note, sizeof(note));
    size_t  k   = (size_t)snprintf(out, sizeof(out), "smc %d %d %d %d ", run, (int)fig[0], (int)fig[1], (int)fig[2]);

    json_str(out + k, sizeof(out) - k, note);
    client_text(c, out);
}

static bool allowed(client_t *c, uint8_t role, bool control) {
    if (c->role < role) {
        client_text(c, role == ROLE_ADMIN ? "err admin only" : "err view only: pair this browser to operate");
        return false;
    }
    if (control && !ctl_claim(CTL_BROWSER, (int)(c - clients), c->sess >= 0 ? sessions[c->sess].name : c->ip, false)) {
        ctl_info_t o;
        ctl_get(&o);
        client_textf(c, "err controlled by %s: take control first",
                     o.kind == CTL_LOCAL ? "the radio's operator" : o.kind == CTL_TCI ? "a TCI client" : o.name);
        ctl_tell(c);
        return false;
    }
    if (control)
        rx_hold_sync();             /* before what it asks reaches the radio */
    return true;
}

/* "clk MS RTT": the phone's clock, step 2 (operate, no control: it touches nothing of the RF side). MS the phone's
 * time as it sent this, RTT the round trip it measured with "clk?": the radio's clock is set to MS + RTT / 2 when it
 * is more than CLK_STEP_MS off, and only while nothing else keeps it, neither ntpd (the network, or the GPS through
 * it) nor a GPS fix of the last seconds, clock_sync.h's rule for a move by hand: in the field, with no internet. A
 * round trip over CLK_RTT_MAX_MS is no measure. A clock set goes into the RTC too, the GPS / Clock page names it
 * ("phone") and the radio says so. Answered "clk
 * set|ok|ntp|gps|slow DIFF" (the difference found, in ms) or "err clk ...". Socket thread */
#define CLK_STEP_MS    300
#define CLK_RTT_MAX_MS 1000

static void clock_from_phone(client_t *c, const char *ms_s, const char *rtt_s) {
    char           *e1, *e2;
    long long       ms = strtoll(ms_s, &e1, 10), rtt = strtoll(rtt_s, &e2, 10);
    struct timespec now;

    if (!allowed(c, ROLE_OPERATE, false))
        return;
    if (*e1 || *e2 || ms < 1700000000000LL || rtt < 0) {     /* 1700000000000: November 2023, no phone's clock */
        client_text(c, "err clk MS RTT");
        return;
    }
    clock_gettime(CLOCK_REALTIME, &now);
    long long ours = (long long)now.tv_sec * 1000 + now.tv_nsec / 1000000, theirs = ms + rtt / 2, diff = theirs - ours;
    if (rtt > CLK_RTT_MAX_MS) {
        client_textf(c, "clk slow %lld", diff);
        return;
    }
    switch (clock_sync_keeper(NULL)) {
        case CLOCK_BY_NTP:
            client_textf(c, "clk ntp %lld", diff);
            return;
        case CLOCK_BY_GPS:
            client_textf(c, "clk gps %lld", diff);
            return;
        default:
            break;
    }
    if (llabs(diff) <= CLK_STEP_MS) {
        client_textf(c, "clk ok %lld", diff);
        return;
    }
    if (!clock_sync_step(diff / 1000.0, CLOCK_BY_HAND, N_("phone"))) {
        client_textf(c, "err clk: %s", strerror(errno));
        return;
    }
    LV_LOG_USER("Clock set from the phone: %+lld ms (round trip %lld ms)", diff, rtt);
    msg_schedule_text_fmt("Clock set from the phone: %+.1f s", diff / 1000.0);
    client_textf(c, "clk set %lld", diff);
}

/* "key PTT 1 HOLD": the radio's own microphone keyed, HOLD the page's number for this press; the page sends the
 * same every second to renew the lease (ptt_lease). Only the hold that keyed is renewed: one that ended (the lease
 * ran out, three minutes, a release) or was refused stays ended, so the renewals a stalled link delivers late key
 * nothing, and a press on purpose comes with a new number (audit C02). A page without the numbers, open since
 * before an update, renewed with the press itself: it is told to reload. A press where the radio may not transmit is
 * told why and not passed on, as TUNE's (#121), and one while the base sends no data (#152): the page's operator does
 * not see the radio's screen. Socket thread */
static void ptt_down(client_t *c, const char *hold_text) {
    uint32_t hold = hold_text ? (uint32_t)strtoul(hold_text, NULL, 10) : 0;
    int      k    = 0;
    char     no[96];
    int32_t  f;

    while (k < c->nheld && c->held[k] != PTT_CODE) k++;
    if (!hold) {
        client_text(c, "err this session may not transmit from a page older than the radio: reload the page");
        return;
    }
    if (hold < c->ptt_hold || (hold == c->ptt_hold && k == c->nheld))
        return;                                 /* an ended hold's renewal: the page was told when it ended */
    c->ptt_hold = hold;                         /* a press counts once, taken or refused */
    if (!allowed(c, ROLE_OPERATE, true))
        return;
    if (!c->tx_ok) {
        client_text(c, "err this session may not transmit");
        return;
    }
    c->ptt_ms = now_ms();
    if (k < c->nheld)
        return;                                 /* down already: the lease renewed, the three minutes count on */
    if (radio_ptt_refused(&f) && cfg_tx_refusal_text(f, no, sizeof(no))) {    /* where the PTT would go out (#121) */
        client_textf(c, "err ptt: no TX on %s", no);
        return;
    }
    if (radio_no_data()) {      /* none from the base (#152) */
        client_text(c, "err ptt: no data from the base");
        return;
    }
    if (c->nheld == MAX_HELD) {
        client_text(c, "err too many keys held");
        return;
    }
    c->ptt_start_ms = c->ptt_ms;
    c->held[c->nheld++] = PTT_CODE;
    key_emit(PTT_CODE, true);
}

/* A held PTT is a lease (R4): renewed every second by the page, or let go here; three minutes at most. Its hold
 * stays ended (ptt_down). Server thread */
static void ptt_lease(client_t *c, uint64_t now) {
    int k = 0;

    while (k < c->nheld && c->held[k] != PTT_CODE) k++;
    if (k < c->nheld && (now - c->ptt_ms > PTT_LEASE_MS || now - c->ptt_start_ms > PTT_LIMIT_MS)) {
        c->held[k] = c->held[--c->nheld];
        key_emit(PTT_CODE, false);
        client_text(c, now - c->ptt_start_ms > PTT_LIMIT_MS ? "err ptt released: three minutes on the air"
                                                            : "err ptt released: no renewal from the page");
    }
}

/* A TUNE asked by a page, for the LVGL thread: the client, and the page's number for it */
typedef struct {
    int      ci;
    uint32_t hold;
} tcmd_t;

/* LVGL thread. Not when the page let go while it waited (tune_want), nor where the radio would not tune: that
 * page is told why, as the radio's screen is */
static void tune_apply(void *arg) {
    const tcmd_t *t = (const tcmd_t *)arg;
    client_t     *c = &clients[t->ci];
    const char   *no;

    if (atomic_load(&c->tune_want) != t->hold)
        return;
    if ((no = ext_tune_start(TUNE_BY_PANEL + t->ci)))
        client_textf(c, "err tune: %s", no);
}

/* "tune 1 HOLD": TUNE for an external tuner, HOLD the page's number for it, renewed every second while the tune is
 * on, as a held PTT (ptt_down); a renewal of one that ended starts nothing, a new press comes with a new number.
 * "tune 0": its own stopped; one the radio or another page started too, with operate and control. Socket thread */
static void tune_cmd(client_t *c, bool on, const char *hold_text) {
    uint32_t    hold = hold_text ? (uint32_t)strtoul(hold_text, NULL, 10) : 0;
    tcmd_t      t    = {.ci = (int)(c - clients), .hold = hold};
    const char *no;

    if (!on) {
        bool own = c->tune_on;

        c->tune_on = false;
        atomic_store(&c->tune_want, 0);
        /* Its own at any time, as asked (not "browser gone" on the radio's screen); another's (the radio's, another
         * page's) as anything else that touches the RF side */
        if (!(own && ext_tune_stop_owner(TUNE_BY_PANEL + t.ci, false)) && allowed(c, ROLE_OPERATE, true))
            ext_tune_stop();
        return;
    }
    if (!hold) {
        client_text(c, "err tune 1 HOLD: reload the page");
        return;
    }
    if (hold < c->tune_hold || (hold == c->tune_hold && !c->tune_on))
        return;                                 /* an ended tune's renewal */
    if (hold == c->tune_hold) {
        c->tune_ms = now_ms();                  /* renewed */
        return;
    }
    c->tune_hold = hold;                        /* a press counts once, taken or refused */
    if (!allowed(c, ROLE_OPERATE, true))
        return;
    if (!c->tx_ok) {
        client_text(c, "err this session may not transmit");
        return;
    }
    if ((no = ext_tune_refusal())) {
        client_textf(c, "err tune: %s", no);
        return;
    }
    atomic_store(&c->tune_want, hold);
    if (!scheduler_put(tune_apply, &t, sizeof(t))) {
        atomic_store(&c->tune_want, 0);
        client_text(c, "err tune: the radio is busy, try again");
        return;
    }
    c->tune_on = true;
    c->tune_ms = now_ms();
}

/* A page's TUNE is a lease: without a renewal for PTT_LEASE_MS the radio stops it, and says so if it was still on.
 * Server thread */
static void tune_lease(client_t *c, uint64_t now) {
    if (!c->tune_on || now - c->tune_ms <= PTT_LEASE_MS)
        return;
    c->tune_on = false;
    atomic_store(&c->tune_want, 0);
    if (ext_tune_stop_owner(TUNE_BY_PANEL + (int)(c - clients), true))
        client_text(c, "err tune stopped: no renewal from the page");
}

/* The paired browsers, then the TCI clients allowed to transmit always ("tci":1, by their address: "revoke tci
 * ADDR" forgets one), one list for the admin to look after (tci_server.h) */
static void sessions_tell(client_t *c) {
    char line[8192];          /* 16 sessions and 16 TCI clients of up to 220 characters */
    int  n = snprintf(line, sizeof(line), "sessions [");
    int  shown = 0;

    pthread_mutex_lock(&sess_mux);
    for (int i = 0; i < nsessions && n < (int)sizeof(line) - 240; i++, shown++) {
        bool online = false;
        for (int k = 0; k < MAX_CLIENTS; k++)
            if (clients[k].fd >= 0 && clients[k].up && clients[k].sess == i)
                online = true;
        n += snprintf(line + n, sizeof(line) - n, "%s{\"n\":%d,\"name\":\"%s\",\"role\":\"%s\",\"tx\":%d,\"last\":%llu,\"ip\":\"%s\",\"funnel\":%d,\"online\":%d,\"me\":%d}",
                      i ? "," : "", i, sessions[i].name, role_name(sessions[i].role), sessions[i].tx ? 1 : 0,
                      (unsigned long long)sessions[i].last, sessions[i].ip, sessions[i].funnel ? 1 : 0, online ? 1 : 0,
                      c->sess == i ? 1 : 0);
    }
    pthread_mutex_unlock(&sess_mux);
    char     addr[48], name[32];
    uint64_t last;
    bool     online;
    for (int i = 0; n < (int)sizeof(line) - 240 && tci_server_allowed_get(i, addr, sizeof(addr), name, sizeof(name),
                                                                            &last, &online); i++, shown++)
        n += snprintf(line + n, sizeof(line) - n, "%s{\"tci\":1,\"name\":\"%s\",\"ip\":\"%s\",\"last\":%llu,\"online\":%d}",
                      shown ? "," : "", name, addr, (unsigned long long)last, online ? 1 : 0);
    snprintf(line + n, sizeof(line) - n, "]");
    client_text(c, line);
}

/* A name as typed: letters, digits, space, a few marks, up to 24 */
static void name_clean(char *dst, size_t n, const char *src) {
    size_t k = 0;
    for (; *src && k + 1 < n; src++)
        if (isalnum((unsigned char)*src) || strchr(" -_./'", *src))
            dst[k++] = *src;
    while (k && dst[k - 1] == ' ') k--;
    dst[k] = 0;
    if (!k)
        snprintf(dst, n, "browser");
}

static void handle_text(client_t *c, char *text) {
    char *a[4] = {0};
    int   n    = 0;

    /* No pairing from the internet: a browser is paired at home and then used from anywhere with its token (#58).
     * The code is neither shown, nor burned, nor waited for from there */
    if (c->funnel && !strncmp(text, "pair", 4) && (text[4] == ' ' || text[4] == '?')) {
        client_text(c, "err pairing refused over the internet: pair this browser at home, then Use away from home");
        return;
    }
    if (!strncmp(text, "banner", 6) && (text[6] == ' ' || !text[6])) {
        /* "banner TEXT": the bench suite's line across the screen (the test, which radio sends, which listens), the
         * text as it is; "banner" alone takes it away, and so does the session that set it going (bench_banner.c) */
        if (!allowed(c, ROLE_OPERATE, false))
            return;
        acmd_t q = {.id = A_BANNER};

        snprintf(q.text, sizeof(q.text), "%s", text[6] ? text + 7 : "");
        atomic_store(&banner_by, q.text[0] ? (int)(c - clients) : -1);
        scheduler_put(app_apply, &q, sizeof(q));
        return;
    }
    if (!strncmp(text, "btn ", 4)) {        /* "btn NAME [hold]": a main-screen button by its name (the bench's) */
        btn_put_t   q = {0};
        const char *sp = strchr(text + 4, ' ');
        size_t      len = sp ? (size_t)(sp - (text + 4)) : strlen(text + 4);
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (len >= sizeof(q.name)) {
            client_text(c, "err btn: no such button");
            return;
        }
        memcpy(q.name, text + 4, len);
        q.hold = sp && !strcmp(sp + 1, "hold");
        if (!buttons_named(q.name)) {
            client_textf(c, "err btn: no %s", q.name);
            return;
        }
        scheduler_put(btn_apply, &q, sizeof(q));
        return;
    }
    if (!strcmp(text, "nifog?")) {          /* F's NIFOG as the screen has it (the bench's): reading touches nothing */
        app_sentry_nifog_t s;
        char               out[1400];
        size_t             k;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        app_sentry_nifog_state(&s);
        k = (size_t)snprintf(out, sizeof(out), "nifog {\"open\":%d,\"page\":%d,\"y\":%d,\"maxy\":%d,\"cap\":", s.open,
                             s.page, s.y, s.maxy);
        k += json_str(out + k, sizeof(out) - k, s.cap);
        k += (size_t)snprintf(out + k, sizeof(out) - k, ",\"where\":");
        k += json_str(out + k, sizeof(out) - k, s.where);
        k += (size_t)snprintf(out + k, sizeof(out) - k, ",\"legend\":");
        k += json_str(out + k, sizeof(out) - k, s.legend);
        k += (size_t)snprintf(out + k, sizeof(out) - k, ",\"keys\":[");
        for (int i = 0; i < 5 && k < sizeof(out) - 80; i++) {
            k += (size_t)snprintf(out + k, sizeof(out) - k, "%s", i ? "," : "");
            k += json_str(out + k, sizeof(out) - k, s.keys[i]);
        }
        snprintf(out + k, sizeof(out) - k, "]}");
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "birdie?")) {         /* where Birdie Cal's scan is (the bench's): reading touches nothing */
        char    band[16], out[128], name[40];
        int32_t hz;
        int     found;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        birdie_scan_where(band, sizeof(band), &hz, &found);
        json_str(name, sizeof(name), band);
        snprintf(out, sizeof(out), "birdie {\"scan\":%d,\"band\":%s,\"hz\":%d,\"found\":%d}", birdie_scanning() ? 1 : 0,
                 name, (int)hz, found);
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "rds?")) {            /* RDS on the stick's channel (the bench's): reading touches nothing */
        rtl_rds_t d;
        char      out[160], ps[40];
        bool      got;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        got = rtl_spectrum_rds(&d);
        json_str(ps, sizeof(ps), got ? d.ps : "");
        snprintf(out, sizeof(out), "rds {\"hz\":%lld,\"pi\":\"%04X\",\"ps\":%s,\"seq\":%u}", got ? (long long)d.hz : 0LL,
                 got ? d.pi : 0, ps, got ? (unsigned)d.seq : 0u);
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "ghostnet?")) {       /* F's GHOSTNET page as the screen has it (the bench's): reading touches
                                             * nothing */
        app_sentry_ghostnet_t s;
        char                  out[2600];
        size_t                k;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        app_sentry_ghostnet_state(&s);
        for (char *q = s.foot; *q; q++)     /* its two lines one: json_str leaves control characters out */
            if (*q == '\n') *q = ' ';
        const struct {
            const char *name, *text;
        } f[] = {{"head", s.head}, {"tune", s.tune}, {"how", s.how},           {"ant", s.ant},
                 {"band", s.band}, {"sched_head", s.sched_head}, {"watch", s.watch}, {"foot", s.foot},
                 {"legend", s.legend}};

        k = (size_t)snprintf(out, sizeof(out), "ghostnet {\"open\":%d,\"on\":%d", s.open, s.on);
        for (size_t i = 0; i < sizeof(f) / sizeof(f[0]) && k < sizeof(out) - 420; i++) {
            k += (size_t)snprintf(out + k, sizeof(out) - k, ",\"%s\":", f[i].name);
            k += json_str(out + k, sizeof(out) - k, f[i].text);
        }
        k += (size_t)snprintf(out + k, sizeof(out) - k, ",\"sched\":[");
        for (int i = 0; i < 5 && k < sizeof(out) - 220; i++) {
            k += (size_t)snprintf(out + k, sizeof(out) - k, "%s", i ? "," : "");
            k += json_str(out + k, sizeof(out) - k, s.sched[i]);
        }
        k += (size_t)snprintf(out + k, sizeof(out) - k, "],\"keys\":[");
        for (int i = 0; i < 5 && k < sizeof(out) - 80; i++) {
            k += (size_t)snprintf(out + k, sizeof(out) - k, "%s", i ? "," : "");
            k += json_str(out + k, sizeof(out) - k, s.keys[i]);
        }
        snprintf(out + k, sizeof(out) - k, "]}");
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "tribal?")) {         /* F's TRIBAL KNOWLEDGE as WHAT IT DOES has it (the bench's) */
        static app_sentry_tribal_t s;       /* the server thread's alone: 2 KB off its stack */
        static char                out[sizeof(s.text) * 2 + 96];
        size_t                     k;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        app_sentry_tribal_state(&s);
        for (char *q = s.text; *q; q++)     /* its line ends as spaces: json_str leaves control characters out */
            if (*q == '\n') *q = ' ';
        k = (size_t)snprintf(out, sizeof(out), "tribal {\"open\":%d,\"page\":%d,\"pages\":%d,\"text\":", s.open,
                             s.page, s.pages);
        k += json_str(out + k, sizeof(out) - k - 2, s.text);
        snprintf(out + k, sizeof(out) - k, "}");
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "fkeys?")) {         /* what F1-F5 show now (the bench's): reading touches nothing */
        char   t[BUTTONS][64], out[1024];
        bool   mark[BUTTONS], off[BUTTONS], hid;
        size_t k;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        buttons_shown(t, mark, off, &hid);
        k = (size_t)snprintf(out, sizeof(out), "fkeys {\"hid\":%d,\"t\":[", hid);
        for (int i = 0; i < BUTTONS && k + 140 < sizeof(out); i++) {
            k += json_str(out + k, sizeof(out) - k, t[i]);
            out[k++] = i + 1 < BUTTONS ? ',' : ']';
        }
        for (int i = 0; i < BUTTONS && k + 8 < sizeof(out); i++)
            k += (size_t)snprintf(out + k, sizeof(out) - k, "%s%d", i ? "," : ",\"m\":[", mark[i] | off[i] << 1);
        snprintf(out + k, sizeof(out) - k, "]}");
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "focus?")) {          /* what the MFK's focus is on (the bench's): reading touches nothing */
        char out[sizeof(focus_txt) * 6 + sizeof(focus_row) * 6 + sizeof(focus_cell) * 6 + 96],
            tj[sizeof(focus_txt) * 6 + 8], rj[sizeof(focus_row) * 6 + 8], cj[sizeof(focus_cell) * 6 + 8];

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        pthread_mutex_lock(&focus_mux);
        json_str(tj, sizeof(tj), focus_txt);
        json_str(rj, sizeof(rj), focus_row);
        json_str(cj, sizeof(cj), focus_cell);
        snprintf(out, sizeof(out),
                 "focus {\"kind\":\"%s\",\"edit\":%d,\"text\":%s,\"row\":%s,\"cell\":%s,\"id\":\"%lx\"}",
                 focus_kind, focus_edit, tj, rj, cj, (unsigned long)focus_id);
        pthread_mutex_unlock(&focus_mux);
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "his?")) {            /* what MSG > CW's {HIS} sends now, from the decoder's panel (the bench's) */
        char out[320], call[16], tail[PANEL_TAIL + 1], tj[PANEL_TAIL * 6 + 8];
        int  chars;
        bool shown;

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        panel_last_call_copy(call, sizeof(call), &chars, &shown, tail, sizeof(tail));
        json_str(tj, sizeof(tj), tail);
        snprintf(out, sizeof(out), "his {\"call\":\"%s\",\"chars\":%d,\"shown\":%d,\"tail\":%s}", call, chars, shown, tj);
        client_text(c, out);
        return;
    }
    if (!strncmp(text, "cfg? ", 5)) {       /* a setting by its name (the bench's): reading it touches nothing */
        char value[96];
        if (!allowed(c, ROLE_OPERATE, false))
            return;
        if (cfg_value(text + 5, value, sizeof(value)))
            client_textf(c, "cfg %s %s", text + 5, value);
        else
            client_textf(c, "err cfg: no %s", text + 5);
        return;
    }
    if (!strncmp(text, "cfg ", 4)) {        /* "cfg NAME VALUE": the value as it is (a string may have spaces) */
        cfg_put_t   q = {0};
        const char *sp = strchr(text + 4, ' ');
        char        value[96];
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (!sp || sp - (text + 4) >= (long)sizeof(q.name)) {
            client_text(c, "err cfg: cfg NAME VALUE");
            return;
        }
        memcpy(q.name, text + 4, sp - (text + 4));
        snprintf(q.value, sizeof(q.value), "%s", sp + 1);
        if (!cfg_value(q.name, value, sizeof(value))) {
            client_textf(c, "err cfg: no %s", q.name);
            return;
        }
        const char *lacks = cfg_base_lacks(q.name);
        if (lacks) {
            client_textf(c, "err cfg: %s: this radio's base has %s", q.name, lacks);
            return;
        }
        scheduler_put(cfg_apply, &q, sizeof(q));
        return;
    }
    if (!strcmp(text, "bandsapp?")) {      /* the Bands app's rows as drawn (the bench's): reading touches nothing */
        char rows[700], out[720];

        if (!allowed(c, ROLE_OPERATE, false))
            return;
        dialog_bands_shown(rows, sizeof(rows));
        snprintf(out, sizeof(out), "bandsapp %s", rows[0] ? rows : "{}");
        client_text(c, out);
        return;
    }
    if (!strcmp(text, "buttons?")) {        /* the main screen's pages (the bench's): reading touches nothing */
        char out[1600];
        if (!allowed(c, ROLE_OPERATE, false))
            return;
        memcpy(out, "buttons ", 8);
        buttons_layout_text(out + 8, sizeof(out) - 8);
        client_text(c, out);
        return;
    }
    if (!strncmp(text, "type ", 5)) {       /* the text window's text, or the CW Keyboard's line (the bench's): as it
                                             * is, spaces too, and its Enter */
        type_put_t q = {0};

        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (!textarea_window_is_open() && !dialog_type_is_run(dialog_cw_kbd)) {
            client_text(c, "err type: no text window or CW Keyboard open");
            return;
        }
        snprintf(q.text, sizeof(q.text), "%s", text + 5);
        scheduler_put(type_apply, &q, sizeof(q));
        return;
    }
    if (!strncmp(text, "cwsend ", 7)) {     /* the radio's keyer sends a text (the bench's): "cwsend TEXT" */
        char t[128];

        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (!c->tx_ok) {
            client_text(c, "err this session may not transmit");
            return;
        }
        snprintf(t, sizeof(t), "%s", text + 7);
        if (!t[0]) {
            client_text(c, "err cwsend: no text");
            return;
        }
        scheduler_put(cwsend_apply, t, strlen(t) + 1);
        return;
    }
    if (!strcmp(text, "cwstop")) {          /* the keyer's message stopped, as a paddle's break (the bench's stop) */
        /* Operate alone, without control or TX, as "ft8 stop": stopping puts nothing on the air. The bench's stop sent
         * "key PTT 0", "tune 0" and "ft8 stop", and a "cwsend" message kept the X6100 keyed 5 s after it (12-06) */
        if (!allowed(c, ROLE_OPERATE, false))
            return;
        scheduler_put(cwstop_apply, NULL, 0);
        return;
    }
    if (!strncmp(text, "hkey ", 5)) {       /* a hand mic key (the bench's): "hkey VM|UP|DOWN|F1|F2|F3 1|0" */
        static const struct {
            const char *name;
            uint32_t    code;
        } hk[] = {{"VM", RADIO_HKEY_VM}, {"UP", RADIO_HKEY_UP}, {"DOWN", RADIO_HKEY_DOWN},
                  {"F1", RADIO_HKEY_F1}, {"F2", RADIO_HKEY_F2},      /* F1/F2: their key actions (Settings > Keys) */
                  {"F3", RADIO_HKEY_H22_F3}};                         /* the X6200's H-22 mic's F3 */
        char     name[8] = "";
        int      down = -1;
        uint32_t code = 0;

        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (sscanf(text + 5, "%7s %d", name, &down) == 2 && (down == 0 || down == 1)) {
            for (size_t i = 0; i < sizeof(hk) / sizeof(hk[0]); i++)
                if (!strcmp(hk[i].name, name))
                    code = hk[i].code;
        }
        if (!code) {
            client_text(c, "err hkey: VM, UP, DOWN, F1, F2 or F3, then 1 or 0");
            return;
        }
        code = down ? code : 0;
        scheduler_put(hkey_apply, &code, sizeof(code));
        return;
    }
    if (!strncmp(text, "js8 send ", 9)) {   /* the message as it is: it has spaces */
        if (allowed(c, ROLE_OPERATE, true) && !app_js8_cmd("send", text + 9))
            client_text(c, "err js8 send: an empty message, one too long, or the radio is busy");
        return;
    }
    if (!strncmp(text, "log ", 4)) {        /* the text as it is: names have spaces */
        if (allowed(c, ROLE_OPERATE, false))
            app_log_cmd(c, 0, text + 4);
        return;
    }
    /* The numbers are 53 bits: strtoull, as strtoul stops at 32 bits on the radio */
    if (!strncmp(text, "logq? ", 6)) {      /* "logq? ID TEXT", "logq? ID" from a page before C03 */
        char    *end;
        uint64_t id = strtoull(text + 6, &end, 10);
        log_query(c, id, *end == ' ' ? end + 1 : NULL);
        return;
    }
    if (!strncmp(text, "logq ", 5)) {       /* "logq ID TEXT" */
        char    *end;
        uint64_t id = strtoull(text + 5, &end, 10);
        if (!allowed(c, ROLE_OPERATE, false))
            return;
        if (id && *end == ' ')
            app_log_cmd(c, id, end + 1);
        else
            client_text(c, "err logq ID TEXT");
        return;
    }
    if (!strncmp(text, "pair ", 5)) {       /* "pair CODE NAME..." */
        char *sp   = strchr(text + 5, ' ');
        char  name[32];
        if (!sp) {
            client_text(c, "err pair CODE NAME");
            return;
        }
        *sp = 0;
        name_clean(name, sizeof(name), sp + 1);
        char token[TOKEN_LEN + 1];
        int  i = pair_try(text + 5, name, c->ip, token);
        if (i < 0) {
            client_text(c, "err pairing refused: wrong or expired code (press Pair for a new one)");
            return;
        }
        c->sess  = i;
        c->role  = sessions[i].role;
        c->tx_ok = sessions[i].tx;
        client_textf(c, "paired %s %s %d", token, role_name(c->role), c->tx_ok ? 1 : 0);
        role_tell(c);
        ctl_tell(c);
        LV_LOG_USER("remote: paired %s (%s) as %s", name, c->ip, role_name(c->role));
        return;
    }
    for (char *t = strtok(text, " \t\r\n"); t && n < 4; t = strtok(NULL, " \t\r\n"))
        a[n++] = t;
    if (n == 0)
        return;
    if (!strcmp(a[0], "ping")) {
        if (n >= 2)
            client_textf(c, "pong %llu", strtoull(a[1], NULL, 10));
        else
            client_text(c, "pong");
    } else if (!strcmp(a[0], "auth") && n >= 2) {
        int i = strlen(a[1]) == TOKEN_LEN ? sess_find(a[1]) : -1;
        if (i < 0 && c->funnel) {               /* over Funnel there is no watching unpaired: it goes */
            remote_server_funnel_refused(c->ip);
            client_text(c, "err unknown session: make a new link at home (Use away from home)");
            client_close(c);
            return;
        }
        if (i < 0) {
            c->sess = -1; c->role = ROLE_VIEW; c->tx_ok = false;
            client_text(c, "err unknown session: pair this browser again");
        } else {
            c->sess  = i;
            c->role  = sessions[i].role;
            c->tx_ok = sessions[i].tx;
            sess_touch(i, c->ip, c->funnel);
        }
        role_tell(c);
        ctl_tell(c);
    } else if (!strcmp(a[0], "pair?")) {
        int wait = pair_show(NULL, 0, false);
        if (!wait)
            client_text(c, "pairing code shown on the radio for 2 min");
        else if (wait < 120)
            client_textf(c, "err pairing paused: a new code in %d s, or Settings > General > BROWSER REMOTE > Pair code "
                            "on the radio", wait);
        else
            client_textf(c, "err pairing paused: a new code in %d min after wrong codes, or Settings > General > "
                            "BROWSER REMOTE > Pair code on the radio", (wait + 59) / 60);
    } else if (!strcmp(a[0], "unpair")) {
        if (c->sess >= 0)
            sess_revoke(c->sess);     /* closes this socket too */
        else
            client_text(c, "err not paired");
    } else if (!strcmp(a[0], "away")) {    /* "away" -> "away TOKEN" (sess_away); never on the radio's screen */
        char token[TOKEN_LEN + 1];
        size_t nl = c->sess >= 0 ? strlen(sessions[c->sess].name) : 0;
        if (c->funnel)
            client_text(c, "err an away link is made at home: on the Panel at home, Use away from home");
        else if (c->sess < 0 || c->role < ROLE_OPERATE)
            client_text(c, "err pair this browser first: an away link is for a paired browser");
        else if (nl > 7 && !strcmp(sessions[c->sess].name + nl - 7, " (away)"))
            client_text(c, "err this browser has its away link already");
        else if (sess_away(c, token) < 0)
            client_text(c, "err no room for another browser: revoke one in Sessions");
        else
            client_textf(c, "away %s", token);
    } else if (!strcmp(a[0], "control") && n >= 2) {
        if (!strcmp(a[1], "take")) {
            if (!allowed(c, ROLE_OPERATE, false))
                return;
            if (!ctl_claim(CTL_BROWSER, (int)(c - clients), c->sess >= 0 ? sessions[c->sess].name : c->ip, true))
                client_text(c, "err busy: the radio is transmitting, control stays where it is");
        } else if (!strcmp(a[1], "release")) {
            ctl_release(CTL_BROWSER, (int)(c - clients));
        }
        rx_hold_sync();
        ctl_tell(c);
    } else if (!strcmp(a[0], "sessions")) {
        if (allowed(c, ROLE_ADMIN, false))
            sessions_tell(c);
    } else if (!strcmp(a[0], "revoke") && n >= 3 && !strcmp(a[1], "tci")) {   /* "revoke tci ADDR" */
        if (!allowed(c, ROLE_ADMIN, false))
            return;
        if (!tci_server_forget(a[2]))
            client_text(c, "err no such TCI client");
        sessions_tell(c);
    } else if (!strcmp(a[0], "revoke") && n >= 2) {
        if (!allowed(c, ROLE_ADMIN, false))
            return;
        int i = atoi(a[1]);
        if (i < 0 || i >= nsessions)
            client_text(c, "err no such session");
        else {
            sess_revoke(i);
            if (c->fd >= 0)
                sessions_tell(c);
        }
    } else if (!strcmp(a[0], "screen") && n >= 2) {
        c->screen = atoi(a[1]) != 0;
        c->screen_stale = true;
    } else if (!strcmp(a[0], "picture") && n >= 2) {
        for (int k = 0; k < PIC_N; k++)
            if (!strcmp(a[1], pics[k].name)) {
                c->pic          = (uint8_t)k;
                c->screen_stale = true;
            }
    } else if (!strcmp(a[0], "wide") && n >= 2) {
        /* The base's whole spectrum (384 kHz on the X6200) in frames of its own: the main screen's waterfall gets
         * coarser meanwhile, so a paired session's, not a viewer's; no control needed (nothing is tuned) */
        bool on = atoi(a[1]) != 0;
        if (on != c->wide && allowed(c, ROLE_OPERATE, false)) {
            if (!on || radio_psd_wide(true)) {
                if (!on)
                    radio_psd_wide(false);
                c->wide = on;
            } else {
                client_text(c, "err wide: this radio's base has no spectrum of its own");
            }
        }
    } else if (!strcmp(a[0], "panel") && n >= 2) {
        bool on = atoi(a[1]) != 0;
        if (on != c->panel) {
            c->panel = on;
            atomic_fetch_add(&npanel, on ? 1 : -1);
            if (on) {
                c->panel_fresh = true;
                atomic_store(&spots_resend, true);
            }
        }
    } else if (!strcmp(a[0], "set") && n >= 2) {
        if (!allowed(c, ROLE_OPERATE, true)) {
            atomic_store(&c->state_due, true);     /* as set_refused: the state again (audit C13) */
            return;
        }
        panel_set(c, a[1], n >= 3 ? a[2] : NULL, n >= 4 ? a[3] : NULL);
    } else if (!strcmp(a[0], "tune") && n >= 2) {
        tune_cmd(c, atoi(a[1]) != 0, n >= 3 ? a[2] : NULL);
    } else if ((!strcmp(a[0], "ft8") || !strcmp(a[0], "js8")) && n >= 3 && !strcmp(a[1], "wf")) {
        c->appwf = atoi(a[2]) != 0;         /* only watching: no role needed */
    } else if (!strcmp(a[0], "ft8") && n >= 2) {
        /* "stop" with operate alone, without control: stopping puts nothing on the air, as a PTT's release and the
         * page's own TUNE stop. Under control's rule an app's over went on after the radio gave control away and its
         * "ft8 stop" was refused (2026-11-23) */
        if (!allowed(c, ROLE_OPERATE, strcasecmp(a[1], "stop") != 0))
            return;
        /* The ones that send (a CQ, Auto answering, a reply, calling the station chosen) need a session that may
         * transmit, as PTT and TUNE do: up to v0.3.12.28 a session without TX could start them (2026-11-18) */
        if (!c->tx_ok && (!strcasecmp(a[1], "cq") || !strcasecmp(a[1], "auto") || !strcasecmp(a[1], "reply") ||
                          !strcasecmp(a[1], "txcall"))) {
            client_text(c, "err this session may not transmit");
            return;
        }
        if (!app_ft8_cmd(a[1], n >= 3 ? a[2] : NULL))
            client_textf(c, "err ft8 %s", a[1]);
    } else if (!strcmp(a[0], "wefax") && n >= 3 && !strcmp(a[1], "rows")) {
        c->fax = atoi(a[2]) != 0;           /* only watching: no role needed */
    } else if (!strcmp(a[0], "wefax") && n >= 2) {
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (!app_wefax_cmd(a[1]))
            client_textf(c, "err wefax %s", a[1]);
    } else if (!strcmp(a[0], "smc?")) {
        smc_answer(c);
    } else if (!strcmp(a[0], "smc") && n >= 2) {
        /* "smc start|stop": TX Cal > S-METER's Measure, as its button; "smc put PRE,ATT,RFG": its three figures (the
         * 1:1 suite's front-end check puts back what it found). Operate and control: it steps PRE, ATT and RF gain */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        smc_cmd_t q = {.op = !strcmp(a[1], "start") ? 1 : !strcmp(a[1], "stop") ? 2 : !strcmp(a[1], "put") ? 3 : 0};

        /* put's three in one word: a command is four words at most */
        if (!q.op || (q.op == 3 && (n < 3 || sscanf(a[2], "%d,%d,%d", &q.fig[0], &q.fig[1], &q.fig[2]) != 3))) {
            client_textf(c, "err smc %s", a[1]);
            return;
        }
        scheduler_put(smc_apply, &q, sizeof(q));
    } else if (!strcmp(a[0], "apps")) {
        /* "apps": the apps this radio has, "apps [[ACTION,"Name"],...]" (the end-to-end suite, tools/bench/suite.py) */
        press_action_t ids[96];
        const char    *names[96];
        size_t         k = main_screen_apps(ids, names, 96), at;
        char           out[4096];

        at = (size_t)snprintf(out, sizeof(out), "apps [");
        for (size_t i = 0; i < k && at < sizeof(out) - 48; i++) {
            at += (size_t)snprintf(out + at, sizeof(out) - at, "%s[%d,", i ? "," : "", (int)ids[i]);
            at += json_str(out + at, sizeof(out) - at, names[i] ? names[i] : "");
            at += (size_t)snprintf(out + at, sizeof(out) - at, "]");
        }
        snprintf(out + at, sizeof(out) - at, "]");
        client_text(c, out);
    } else if (!strcmp(a[0], "open") && n >= 2) {
        /* "open ACTION": an app of "apps"; "open sentry L": the Sentry on its page L (A-G; H AIRSPACE, I the direction
         * finder). Never the two that put the radio on the air by opening (SWR scan, WSPR) nor the first-start guide */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        acmd_t q = {.id = A_APP_OPEN};

        if (!strcasecmp(a[1], "sentry") && n >= 3 && strlen(a[2]) == 1 && toupper((unsigned char)a[2][0]) >= 'A' &&
            toupper((unsigned char)a[2][0]) <= 'I') {
            q.id  = A_SENTRY;
            q.arg = toupper((unsigned char)a[2][0]);
        } else {
            char *end;
            long  v = strtol(a[1], &end, 10);

            if (*end || !main_screen_app_known((press_action_t)v) || v == ACTION_APP_SWRSCAN || v == ACTION_APP_WSPR ||
                v == ACTION_APP_FIRST_START) {
                client_textf(c, "err open %s", a[1]);
                return;
            }
            q.arg = (int32_t)v;
        }
        scheduler_put(app_apply, &q, sizeof(q));
    } else if (!strcmp(a[0], "play") && n >= 2) {
        /* "play /tmp/bench_NAME.wav": the bench's file on this radio's own speaker (bench_player.c, the acoustic test
         * of a mic on G, tools/bench/acoustic.py); "play stop" ends it. The state's "plays" says it is playing */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (!strcmp(a[1], "stop"))
            bench_player_stop();
        else if (!bench_player_start(a[1]))
            client_textf(c, "err play %s: a /tmp/bench_*.wav, one at a time, not while the radio transmits", a[1]);
    } else if (!strcmp(a[0], "rxwav") && n >= 2) {
        /* "rxwav /tmp/bench_NAME.wav": the bench's file heard by every app in place of the receiver (bench_player.c:
         * the decoders' tests without an antenna, tools/bench timesig-decode's WWV); "rxwav stop" gives the receiver
         * back (without control, as at a test's end). The state's "rxw" says it is fed */
        if (!allowed(c, ROLE_OPERATE, strcmp(a[1], "stop") != 0))
            return;
        if (!strcmp(a[1], "stop"))
            bench_rxwav_stop();
        else if (!bench_rxwav_start(a[1]))
            client_textf(c, "err rxwav %s: a /tmp/bench_*.wav, mono at %d Hz", a[1], AUDIO_CAPTURE_RATE);
    } else if (!strcmp(a[0], "close")) {
        /* "close": the app open closed (the X6200's and X6100's Sentry, their home screen, comes back) */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        acmd_t q = {.id = A_APP_CLOSE};

        scheduler_put(app_apply, &q, sizeof(q));
    } else if (!strcmp(a[0], "js8") && n >= 2) {
        if (!allowed(c, ROLE_OPERATE, strcasecmp(a[1], "stop") != 0))    /* stop: without control, as FT8's */
            return;
        if (!app_js8_cmd(a[1], n >= 3 ? a[2] : NULL))
            client_textf(c, "err js8 %s", a[1]);
    } else if (!strcmp(a[0], "clk?") && n >= 2) {
        /* the phone's clock, step 1: its time sent back with ours, so the page knows the round trip */
        struct timespec ts;

        clock_gettime(CLOCK_REALTIME, &ts);
        client_textf(c, "clk %s %lld", a[1], (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
    } else if (!strcmp(a[0], "clk") && n >= 3) {
        clock_from_phone(c, a[1], a[2]);
    } else if (!strcmp(a[0], "pos") && n >= 3) {
        char   *e1, *e2;
        double  lat = strtod(a[1], &e1), lon = strtod(a[2], &e2);
        double  acc = n >= 4 ? strtod(a[3], NULL) : 0;
        if (!allowed(c, ROLE_OPERATE, false))
            return;
        if (*e1 || *e2 || !isfinite(lat) || !isfinite(lon) || fabs(lat) > 90 || fabs(lon) > 180 || !isfinite(acc)
            || acc < 0) {
            client_text(c, "err pos LAT LON [ACC]");
            return;
        }
        gps_phone_set(lat, lon, acc > 100000 ? 100000 : (int)lround(acc));
    } else if (!strcmp(a[0], "key") && n >= 3 && !strcasecmp(a[1], "ESC")) {
        /* a keyboard's ESC (esc_apply): on its press, nothing held */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (atoi(a[2]) != 0) {
            ctl_injected();
            scheduler_put(esc_apply, NULL, 0);
        }
    } else if (!strcmp(a[0], "key") && n >= 3) {
        int  code = key_code(a[1]);
        bool down = atoi(a[2]) != 0;
        if (code < 0) {
            client_textf(c, "err unknown key %s", a[1]);
            return;
        }
        if (code == PTT_CODE && down) {  /* PTT: the radio's own microphone, a lease */
            ptt_down(c, n >= 4 ? a[3] : NULL);
            return;
        }
        int i = 0;
        while (i < c->nheld && c->held[i] != code) i++;
        if (down) {
            if (!allowed(c, ROLE_OPERATE, true))
                return;
            if (i < c->nheld)
                return;                             /* already down: the hardware saw it */
            if (c->nheld == MAX_HELD) {
                client_text(c, "err too many keys held");
                return;
            }
            c->held[c->nheld++] = (uint16_t)code;
        } else if (i < c->nheld) {
            c->held[i] = c->held[--c->nheld];
        } else {
            return;                                 /* not held by this client: nothing to release */
        }
        key_emit((uint16_t)code, down);
    } else if (!strcmp(a[0], "knob") && n >= 3) {
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        if (!knob_emit(a[1], atoi(a[2]), n >= 4 ? atoi(a[3]) : 0))
            client_textf(c, "err unknown knob %s", a[1]);
    } else if (!strcmp(a[0], "dark") && n >= 2) {   /* the bench's: the panel dark, its viewers not counted */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        bool on = atoi(a[1]) != 0;

        scheduler_put(dark_apply, &on, sizeof(on));
    } else if (!strcmp(a[0], "nodata") && n >= 2) {
        /* the bench's: the GUI refuses as if the base sent no data (radio_test_no_data), 60 s at most; the base's
         * own packets and flow untouched */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        radio_test_no_data(atoi(a[1]) != 0);
    } else if (!strcmp(a[0], "batt_fake") && n >= 2) {
        /* the bench's: the Sentry head's battery drawn from these, not the base's (its icons and colour bands walked;
         * nothing else reads them): four in one word, a command being four words at most; '0' the base's again */
        if (!allowed(c, ROLE_OPERATE, true))
            return;
        batt_fake_t f = {0};
        int         chg = 0;

        if (strcmp(a[1], "0")) {
            if (sscanf(a[1], "%f,%f,%d,%d", &f.ext, &f.bat, &f.cap, &chg) != 4) {
                client_textf(c, "err batt_fake %s (EXT,BAT,CAP,CHG or 0)", a[1]);
                return;
            }
            f.on  = true;
            f.chg = chg != 0;
        }
        scheduler_put(batt_fake_apply, &f, sizeof(f));
    } else {
        client_textf(c, "err unknown command %s", a[0]);
    }
}

/* What a client is told once it is up: the radio's version and boot, the screen's size, the keys it has, the
 * role and who controls the radio */
static void client_greet(client_t *c) {
    char   line[320] = "keys";
    size_t k = 4;

    client_textf(c, "hello %s %u", VERSION, boot_id);
    pthread_mutex_lock(&fmut);
    int32_t w = sw, h = sh;
    pthread_mutex_unlock(&fmut);
    client_textf(c, "size %d %d", w ? w : BOARD_DISP_W, h ? h : BOARD_DISP_H);
    for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]) && k < sizeof(line) - 1; i++)
        k += snprintf(line + k, sizeof(line) - k, " %s", keys[i].name);
    client_text(c, line);
    role_tell(c);
    ctl_tell(c);
}

/* A connection over Tailscale Funnel, its handshake done (#58): taken while Funnel is not paused after wrong
 * keys, and while fewer than FUNNEL_CLIENTS come from the internet; to make room, one of those that has not
 * presented its token yet goes, never one at work. Nothing is sent to it until its token is good (funnel_auth) */
static bool funnel_take(client_t *c) {
    client_t *wait = NULL;
    int       n    = 0;

    if (remote_server_funnel_paused())
        return false;
    for (int i = 0; i < MAX_CLIENTS; i++) {
        client_t *o = &clients[i];
        if (o == c || o->fd < 0 || !o->ws || !o->funnel)
            continue;
        n++;
        if (!o->up && (!wait || o->open_ms < wait->open_ms))
            wait = o;
    }
    if (n < FUNNEL_CLIENTS)
        return true;
    if (!wait)
        return false;
    client_close(wait);
    return true;
}

/* The first text of a connection over Funnel: "auth TOKEN" of a browser paired at home, or it goes. With a good
 * one it is up as a LAN client authenticated so; a wrong one counts towards Funnel's pause. What it sent before its
 * token, and a text that is no auth, closes it */
static void funnel_auth(client_t *c, const char *text) {
    bool tried = !strncmp(text, "auth ", 5);
    int  i     = tried && strlen(text + 5) == TOKEN_LEN ? sess_find(text + 5) : -1;

    if (i < 0) {
        if (tried) {
            remote_server_funnel_refused(c->ip);
            pthread_mutex_lock(&c->lock);
            c->up = true;           /* the one line it gets: neither screen nor panel is on, nothing else goes */
            pthread_mutex_unlock(&c->lock);
            client_text(c, "err unknown session: make a new link at home (Use away from home)");
        }
        client_close(c);
        return;
    }
    c->sess   = i;
    c->role   = sessions[i].role;
    c->tx_ok  = sessions[i].tx;
    c->screen = true;               /* the Screen page's default; the Panel turns it off */
    pthread_mutex_lock(&c->lock);
    c->up = true;
    pthread_mutex_unlock(&c->lock);
    sess_touch(i, c->ip, true);
    client_greet(c);
    LV_LOG_USER("remote: %s over Tailscale Funnel from %s", sessions[i].name, c->ip);
}

static void client_read(client_t *c) {
    ssize_t n = recv(c->fd, c->in + c->in_len, IN_SIZE - c->in_len, MSG_DONTWAIT);

    if (n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
        client_close(c);
        return;
    }
    if (n < 0)
        return;
    c->in_len += n;
    c->last_ms = now_ms();

    if (!c->ws) {
        char      resp[256];
        ws_peer_t peer;
        int       r = ws_handshake((const char *)c->in, c->in_len, resp, sizeof(resp), &peer);
        if (r == 0) {
            if (c->in_len == IN_SIZE)
                client_close(c);
            return;
        }
        if (r > 0 && peer.funnel && !funnel_take(c)) {
            LV_LOG_USER("remote: refused %s over Tailscale Funnel (%s)", peer.addr[0] ? peer.addr : "a browser",
                        remote_server_funnel_paused() ? "paused after wrong keys" : "two from the internet already");
            client_close(c);
            return;
        }
        if (r < 0 || send(c->fd, resp, strlen(resp), MSG_NOSIGNAL) < 0) {
            client_close(c);
            return;
        }
        c->in_len  = 0;
        c->ws      = true;
        c->open_ms = now_ms();
        if (peer.funnel) {
            /* From the internet through Tailscale Funnel: no screen, spectrum, state or spots, not even the
             * greeting, before the token of a browser paired at home (funnel_auth, FUNNEL_AUTH_MS) (#58) */
            c->funnel = true;
            c->screen = false;
            snprintf(c->ip, sizeof(c->ip), "%s", peer.addr[0] ? peer.addr : "-");
            return;
        }
        pthread_mutex_lock(&c->lock);
        c->up = true;
        pthread_mutex_unlock(&c->lock);
        client_greet(c);
        LV_LOG_USER("remote: viewer %s", c->ip);
        return;
    }

    size_t pos = 0;
    while (c->fd >= 0) {
        ws_frame_t f;
        int        used = ws_frame_parse(c->in + pos, c->in_len - pos, IN_SIZE - 16, &f);
        if (used == 0)
            break;
        if (used < 0) {
            client_close(c);
            return;
        }
        pos += used;
        switch (f.opcode) {
            case WS_OP_TEXT:
            case WS_OP_CONT:
                if (f.opcode == WS_OP_TEXT) {
                    c->text_len  = 0;
                    c->text_over = false;
                }
                if (!c->text_over && c->text_len + f.len < TEXT_MAX) {
                    memcpy(c->text + c->text_len, f.payload, f.len);
                    c->text_len += f.len;
                } else {
                    /* Said, not dropped without a word: a page's long JS8 message was lost so. The rest of the
                     * message is not taken for one of its own */
                    if (!c->text_over && c->up)
                        client_text(c, "err message too long for the radio");
                    c->text_over = !f.fin;
                    c->text_len  = 0;
                    break;
                }
                if (f.fin) {
                    c->text[c->text_len] = 0;
                    c->text_len = 0;
                    if (c->up)
                        handle_text(c, c->text);
                    else
                        funnel_auth(c, c->text);    /* over Funnel, before its token */
                }
                break;
            case WS_OP_PING:
                client_frame(c, WS_OP_PONG, f.payload, f.len, NULL, 0);
                break;
            case WS_OP_CLOSE:
                client_frame(c, WS_OP_CLOSE, f.payload, f.len > 2 ? 2 : f.len, NULL, 0);
                client_close(c);
                return;
            default:
                break;
        }
    }
    if (c->fd < 0)      /* what it asked closed it: "unpair", its own session revoked, a token refused */
        return;
    if (pos) {
        c->in_len -= pos;
        memmove(c->in, c->in + pos, c->in_len);
    }
    if (c->in_len == IN_SIZE)
        client_close(c);
}

static int listen_open(int p) {
    int                fd  = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    struct sockaddr_in a   = {.sin_family = AF_INET, .sin_port = htons((uint16_t)p), .sin_addr.s_addr = htonl(INADDR_ANY)};
    int                one = 1;

    if (fd < 0)
        return -1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    if (bind(fd, (struct sockaddr *)&a, sizeof(a)) < 0 || listen(fd, 4) < 0) {
        LV_LOG_ERROR("remote: can't listen on port %d", p);
        close(fd);
        return -1;
    }
    LV_LOG_USER("remote: listening on port %d", p);
    return fd;
}

static void accept_client(int listen_fd) {
    struct sockaddr_in peer;
    socklen_t          pl  = sizeof(peer);
    int                fd  = accept4(listen_fd, (struct sockaddr *)&peer, &pl, SOCK_NONBLOCK | SOCK_CLOEXEC);
    int                one = 1;

    if (fd < 0)
        return;
    for (int i = 0; i < MAX_CLIENTS; i++) {
        client_t *c = &clients[i];
        if (c->fd >= 0)
            continue;
        setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
#ifdef TCP_NOTSENT_LOWAT
        /* Little left unsent in the kernel: a link slower than the frames drops frames here instead of queueing
         * seconds of them, and the picture stays current */
        int lowat = 32 * 1024;
        setsockopt(fd, IPPROTO_TCP, TCP_NOTSENT_LOWAT, &lowat, sizeof(lowat));
#endif
        pthread_mutex_lock(&c->lock);
        c->fd      = fd;
        c->ws      = false;
        c->up      = false;
        c->funnel  = false;
        c->in_len = c->out_len = c->text_len = 0;
        c->nheld   = 0;
        c->screen  = true;
        c->pic     = PIC_SHARP;
        c->screen_stale = true;
        c->screen_ms    = 0;
        c->panel   = c->panel_fresh = c->fax = c->appwf = false;
        atomic_store(&c->state_due, false);
        c->sess    = -1;
        c->role    = ROLE_VIEW;
        c->tx_ok   = false;
        c->ptt_ms  = c->ptt_start_ms = 0;
        c->ptt_hold = 0;
        c->tune_on  = false;
        c->tune_ms  = 0;
        c->tune_hold = 0;
        atomic_store(&c->tune_want, 0);
        c->ctl_told = 0;
        c->last_ms = c->ping_ms = now_ms();
        inet_ntop(AF_INET, &peer.sin_addr, c->ip, sizeof(c->ip));
        pthread_mutex_unlock(&c->lock);
        atomic_fetch_add(&nclients, 1);
        return;
    }
    close(fd);
}

static void *server_thread(void *arg) {
    int      listen_fd = -1, listen_port = 0;
    uint64_t conf_ms = 0, idle_ms = 0;
    (void)arg;

    while (true) {
        bool en = atomic_load(&enabled);
        int  p  = atomic_load(&port);

        if ((!en || p != listen_port) && listen_fd >= 0) {
            close(listen_fd);
            listen_fd = -1;
            for (int i = 0; i < MAX_CLIENTS; i++)
                if (clients[i].fd >= 0)
                    client_close(&clients[i]);
        }
        if (en && listen_fd < 0) {
            listen_fd   = listen_open(p);
            listen_port = p;
        }

        struct pollfd pfd[2 + MAX_CLIENTS];
        int           slot[2 + MAX_CLIENTS];
        int           n = 0;
        pfd[n++] = (struct pollfd){.fd = wake_fd[0], .events = POLLIN};
        pfd[n++] = (struct pollfd){.fd = listen_fd, .events = listen_fd >= 0 ? POLLIN : 0};
        for (int i = 0; i < MAX_CLIENTS; i++) {
            client_t *c = &clients[i];
            if (c->fd < 0)
                continue;
            pthread_mutex_lock(&c->lock);
            short ev = POLLIN | (c->out_len ? POLLOUT : 0);
            pthread_mutex_unlock(&c->lock);
            slot[n]  = i;
            pfd[n++] = (struct pollfd){.fd = c->fd, .events = ev};
        }
        /* A POWER key not told yet (power_post): tried again about as often as the base's packets */
        if (poll(pfd, n, power_down != power_told ? 30 : n > 2 ? 100 : listen_fd >= 0 ? 500 : 1000) < 0 && errno != EINTR) {
            usleep(100000);
            continue;
        }
        power_post();
        rx_hold_sync();             /* control taken back at the radio or by TCI: the hold off within a poll */
        if (pfd[0].revents & POLLIN) {
            char buf[64];
            while (read(wake_fd[0], buf, sizeof(buf)) > 0) {}
        }
        if (atomic_exchange(&forget_all_due, false))
            while (nsessions > 0)
                sess_revoke(nsessions - 1);
        if (atomic_exchange(&disconnect_all_due, false))
            for (int i = 0; i < MAX_CLIENTS; i++)
                if (clients[i].fd >= 0) {
                    client_text(&clients[i], "err disconnected from the radio");
                    client_close(&clients[i]);
                }
        if (listen_fd >= 0 && (pfd[1].revents & POLLIN))
            accept_client(listen_fd);
        for (int k = 2; k < n; k++) {
            client_t *c = &clients[slot[k]];
            if (c->fd < 0)
                continue;
            if (pfd[k].revents & POLLOUT) {
                pthread_mutex_lock(&c->lock);
                client_flush(c);
                pthread_mutex_unlock(&c->lock);
            }
            if (c->fd >= 0 && (pfd[k].revents & POLLIN))
                client_read(c);
            else if (c->fd >= 0 && (pfd[k].revents & (POLLERR | POLLHUP | POLLNVAL)))
                client_close(c);
        }

        uint64_t now = now_ms();
        if (now - idle_ms >= 1000) {
            idle_ms = now;
            for (int i = 0; i < MAX_CLIENTS; i++) {
                client_t *c = &clients[i];
                if (c->fd < 0)
                    continue;
                if (now - c->last_ms > IDLE_MS) {
                    client_close(c);
                } else if (c->funnel && !c->up && now - c->open_ms > FUNNEL_AUTH_MS) {
                    LV_LOG_USER("remote: %s over Tailscale Funnel gave no key in time", c->ip);
                    client_close(c);
                } else if (c->up && now - c->last_ms > PING_MS && now - c->ping_ms > PING_MS) {
                    c->ping_ms = now;
                    client_frame(c, WS_OP_PING, NULL, 0, NULL, 0);
                }
            }
        }
        /* The PTT and TUNE leases (ptt_lease, tune_lease). Who controls the radio, and its TX state, to everyone. */
        {
            bool tx = ctl_transmitting();
            bool tx_changed = tx != atomic_exchange(&tx_last, tx);
            uint32_t ver = ctl_version() + 1;      /* +1: 0 means never told */
            for (int i = 0; i < MAX_CLIENTS; i++) {
                client_t *c = &clients[i];
                if (c->fd < 0 || !c->up)
                    continue;
                ptt_lease(c, now);
                tune_lease(c, now);
                if (tx_changed)
                    client_textf(c, "tx %d", tx ? 1 : 0);
                if (c->ctl_told != ver)
                    ctl_tell(c);
            }
        }
        if (now - conf_ms >= CONF_MS) {
            conf_ms = now;
            conf_read();    /* taken when its text changed (the web configurator wrote it) */
        }
    }
    return NULL;
}

/* ---- The screen ---------------------------------------------------------------------- */

static void jpeg_fail(j_common_ptr c) {
    longjmp(*(jmp_buf *)c->client_data, 1);
}

/* The JPEG into a buffer libjpeg allocates, the caller frees. Its own buffer is never handed
 * back in: jpeg_mem_dest() reads *size as the buffer's capacity but writes the JPEG's length
 * into it, so a buffer reused that way "grew" on every frame bigger than the one before, each
 * time leaving the old one behind: 200 kB a second with a viewer watching the waterfall, an
 * out-of-memory kill after an hour. */
static bool encode(const uint8_t *px, int32_t w, int32_t h, int quality, uint8_t **out, unsigned long *size) {
    struct jpeg_compress_struct c;
    struct jpeg_error_mgr       jerr;
    jmp_buf                     jb;

    *out  = NULL;
    *size = 0;
    c.err           = jpeg_std_error(&jerr);
    jerr.error_exit = jpeg_fail;
    jpeg_create_compress(&c);
    c.client_data = &jb;
    if (setjmp(jb)) {
        jpeg_destroy_compress(&c);
        *out = NULL;    /* libjpeg's buffer, lost: it may already have freed what *out points to */
        return false;
    }
    jpeg_mem_dest(&c, out, size);
    c.image_width      = w;
    c.image_height     = h;
    c.input_components = 4;
    c.in_color_space   = JCS_EXT_BGRX;
    jpeg_set_defaults(&c);
    jpeg_set_quality(&c, quality, TRUE);
    c.dct_method = JDCT_IFAST;
    jpeg_start_compress(&c, TRUE);
    while (c.next_scanline < (JDIMENSION)h) {
        JSAMPROW row = (JSAMPROW)(px + c.next_scanline * w * 4);
        jpeg_write_scanlines(&c, &row, 1);
    }
    jpeg_finish_compress(&c);
    jpeg_destroy_compress(&c);
    return true;
}

/* Whether a client wants the screen's pictures ("screen 1", the Screen page's default). A connection that does not
 * (the Panel, the bench's sessions: "screen 0") cost the GUI thread a quarter of a core all the same: the shadow and
 * a whole frame and the waterfall plane copied every FRAME_MS for an encoder with no one to send to (the X6200 on the
 * Sentry's A, 2026-11-23: 9 % of a core with no client, 33 % with one Panel or one bare connection). Any thread */
static atomic_bool screen_want;

static bool screen_wanted(void) {
    for (int i = 0; i < MAX_CLIENTS; i++)
        if (clients[i].fd >= 0 && clients[i].up && clients[i].screen)
            return true;
    return false;
}

/* LVGL thread, from screen_rec_flush(): the area into the shadow while someone watches the screen */
void remote_flush(const lv_area_t *area, const lv_color_t *color_p) {
    if (!atomic_load(&screen_want))
        return;
    int32_t w = lv_disp_get_hor_res(NULL), h = lv_disp_get_ver_res(NULL);

    pthread_mutex_lock(&fmut);
    if (!shadow || w != sw || h != sh) {
        free(shadow);
        shadow = calloc((size_t)w * h, 4);
        sw = w, sh = h;
        if (!shadow) {
            pthread_mutex_unlock(&fmut);
            return;
        }
    }
    int32_t x1 = area->x1 < 0 ? 0 : area->x1;
    int32_t x2 = area->x2 >= w ? w - 1 : area->x2;
    int32_t aw = area->x2 - area->x1 + 1;
    for (int32_t y = area->y1 < 0 ? 0 : area->y1; y <= area->y2 && y < h; y++)
        memcpy(shadow + ((size_t)y * w + x1) * 4, (const uint8_t *)color_p + ((size_t)(y - area->y1) * aw + x1 - area->x1) * 4,
               (x2 - x1 + 1) * 4);
    dirty = true;
    pthread_mutex_unlock(&fmut);
}

/* LVGL thread, every FRAME_MS: the viewers' coming and going, the shadow into a frame */
/* "focus?" (the bench's): what the MFK's focus is on, its text as shown: a label's, a dropdown's choice, a text
 * field's, a table's selected cell, else its labels' (to three levels down) joined by " | ". Kept by the frame timer
 * (the LVGL thread) while a client is there, read by the socket thread: the bench's Settings walks judged a picture of
 * the focus box by OCR, whose pixel font read 'Pairing' as 'PAIRINE' (2026-11-28) */
/* (the snapshot's own: focus_mux, focus_txt, focus_kind, focus_edit, above json_str) */

static size_t obj_texts(lv_obj_t *o, char *out, size_t n, size_t k, int depth, const char **kind) {
    const char *t = NULL;
    char        sel[96];

    if (!o || k + 4 >= n || depth > 3 || lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN))
        return k;
    if (lv_obj_check_type(o, &lv_label_class)) {
        t = lv_label_get_text(o);
        if (!*kind) *kind = "label";
    } else if (lv_obj_check_type(o, &lv_dropdown_class)) {
        /* open, the option the knob has lit (sel_opt_id): get_selected_str gives the one chosen before it opened
         * (sel_opt_id_orig), and a test reading the list turn by turn saw one option (2026-11-29) */
        if (lv_dropdown_is_open(o)) {
            const char *opts = lv_dropdown_get_options(o);
            uint16_t    want = ((lv_dropdown_t *)o)->sel_opt_id, line = 0;
            size_t      j = 0;

            while (opts && *opts && line < want) {
                if (*opts++ == '\n')
                    line++;
            }
            while (opts && *opts && *opts != '\n' && j + 1 < sizeof(sel))
                sel[j++] = *opts++;
            sel[j] = 0;
        } else {
            lv_dropdown_get_selected_str(o, sel, sizeof(sel));
        }
        t = sel;
        if (!*kind) *kind = "dropdown";
    } else if (lv_obj_check_type(o, &lv_textarea_class)) {
        t = lv_textarea_get_text(o);
        if (!*kind) *kind = "textarea";
    } else if (lv_obj_check_type(o, &lv_table_class)) {
        uint16_t r, c;

        lv_table_get_selected_cell(o, &r, &c);
        t = r != LV_TABLE_CELL_NONE ? lv_table_get_cell_value(o, r, c) : "";
        if (!*kind) *kind = "table";
    }
    if (t) {
        if (*t) {
            int w = snprintf(out + k, n - k, "%s%s", k ? " | " : "", t);
            k = w < 0 ? k : (size_t)w >= n - k ? n - 1 : k + (size_t)w;
        }
        return k;
    }
    if (!*kind) *kind = lv_obj_check_type(o, &lv_btn_class) ? "button" : "object";
    for (uint32_t i = 0; i < lv_obj_get_child_cnt(o) && k + 4 < n; i++)
        k = obj_texts(lv_obj_get_child(o, i), out, n, k, depth + 1, kind);
    return k;
}

/* The label in column 0 of the grid row that f (or the cell holding it, three levels up at most) is in, "" when f is
 * in no grid */
static void row_label(lv_obj_t *f, char *out, size_t n) {
    out[0] = 0;
    for (int up = 0; f && up < 3; up++, f = lv_obj_get_parent(f)) {
        lv_obj_t *p = lv_obj_get_parent(f);

        if (!p || lv_obj_get_style_layout(p, 0) != LV_LAYOUT_GRID)
            continue;
        lv_coord_t row = lv_obj_get_style_grid_cell_row_pos(f, 0);

        for (uint32_t i = 0; i < lv_obj_get_child_cnt(p); i++) {
            lv_obj_t *c = lv_obj_get_child(p, i);

            if (c != f && lv_obj_check_type(c, &lv_label_class) && lv_obj_get_style_grid_cell_row_pos(c, 0) == row &&
                lv_obj_get_style_grid_cell_column_pos(c, 0) == 0) {
                snprintf(out, n, "%s", lv_label_get_text(c));
                return;
            }
        }
        return;
    }
}

/* The selected cell of the first table at or under o (three levels down), "" when none or nothing selected; or the
 * child chosen in a grid that is one focus, marked LV_STATE_USER_1 (APP's tiles: apps_menu.c), its labels */
static void table_cell(lv_obj_t *o, char *out, size_t n, int depth) {
    if (!o || depth > 3 || out[0])
        return;
    if (depth && lv_obj_has_state(o, LV_STATE_USER_1)) {
        const char *kind = NULL;

        obj_texts(o, out, n, 0, 0, &kind);
        return;
    }
    if (lv_obj_check_type(o, &lv_table_class)) {
        uint16_t r, c;

        lv_table_get_selected_cell(o, &r, &c);
        if (r != LV_TABLE_CELL_NONE) {
            const char *v = lv_table_get_cell_value(o, r, c);

            snprintf(out, n, "%s", v ? v : "");
        }
        return;
    }
    for (uint32_t i = 0; i < lv_obj_get_child_cnt(o) && !out[0]; i++)
        table_cell(lv_obj_get_child(o, i), out, n, depth + 1);
}

static void focus_follow(void) {
    char        txt[sizeof(focus_txt)] = "";
    const char *kind = NULL;
    lv_obj_t   *f = keyboard_group ? lv_group_get_focused(keyboard_group) : NULL;
    bool        edit = keyboard_group && lv_group_get_editing(keyboard_group);

    const char *kname = NULL;
    char        kval[48] = "";
    float       klevel;
    bool        kedit = false, kok;

    char        rowtxt[sizeof(focus_row)] = "", cell[sizeof(focus_cell)] = "";

    if (f) {
        obj_texts(f, txt, sizeof(txt), 0, 0, &kind);
        row_label(f, rowtxt, sizeof(rowtxt));
        table_cell(f, cell, sizeof(cell), 0);
    }
    kok = knobs_info(false, &kname, kval, sizeof(kval), &klevel, &kedit) && kname;  /* the knob's value() runs here,
                                                                                       on the GUI's thread */
    pthread_mutex_lock(&focus_mux);
    snprintf(focus_txt, sizeof(focus_txt), "%s", txt);
    snprintf(focus_kind, sizeof(focus_kind), "%s", f ? kind : "none");
    focus_edit = edit;
    snprintf(focus_row, sizeof(focus_row), "%s", rowtxt);
    snprintf(focus_cell, sizeof(focus_cell), "%s", cell);
    focus_id = (uintptr_t)f;
    if (kok)
        snprintf(mfk_txt, sizeof(mfk_txt), "%s: %s", kname, kval);
    else
        mfk_txt[0] = 0;
    mfk_edit = kedit;
    pthread_mutex_unlock(&focus_mux);
}

static void tick_cb(lv_timer_t *t) {
    static bool had_viewers, had_screen;
    bool        any = atomic_load(&nclients) > 0;
    bool        pics = any && screen_wanted();
    (void)t;

    if (any)
        focus_follow();

    if (any != had_viewers) {
        had_viewers = any;
        backlight_viewers(any);     /* drawn while dark for them */
        if (!any)
            backlight_bench_dark(false);    /* the bench gone: never left dark by its 'dark 1' */
    }
    if (pics != had_screen) {
        had_screen = pics;
        atomic_store(&screen_want, pics);
        if (pics) {
            /* the shadow was not kept meanwhile: everything drawn once */
            lv_obj_invalidate(lv_scr_act());
            lv_obj_invalidate(lv_layer_top());
            lv_obj_invalidate(lv_layer_sys());
        }
    }
    if (!pics)
        return;
    pthread_mutex_lock(&fmut);
    if (shadow && !frame_ready) {
        size_t bytes = (size_t)sw * sh * 4;
        if (!frame || fw != sw || fh != sh) {
            free(frame);
            frame = malloc(bytes);
            fw = sw, fh = sh;
        }
        if (frame) {
            memcpy(frame, shadow, bytes);
            frame_has_under = false;
#if USE_DRM
            if (sw == BOARD_DISP_W && sh == BOARD_DISP_H) {
                /* + the waterfall plane: its picture copied here, put under the GUI by the encoder thread. Without
                 * memory for the copy, here as before */
                if (!frame_under)
                    frame_under = malloc(bytes);
                if (frame_under)
                    frame_has_under = drm_under_copy(frame_under);
                else
                    drm_compose_landscape((uint32_t *)frame);
            }
#endif
            frame_ready = true;
            dirty       = false;
            pthread_cond_signal(&fcond);
        }
    }
    pthread_mutex_unlock(&fmut);
}

/* Half size: each 2x2 block averaged (BGRX), into a buffer that is kept */
static const uint8_t *half_size(const uint8_t *px, int32_t w, int32_t h) {
    static uint8_t *out;
    static size_t   cap;
    int32_t         hw = w / 2, hh = h / 2;
    size_t          need = (size_t)hw * hh * 4;

    if (need > cap) {
        free(out);
        out = malloc(need);
        cap = out ? need : 0;
        if (!out)
            return NULL;
    }
    for (int32_t y = 0; y < hh; y++) {
        const uint8_t *r0 = px + (size_t)(2 * y) * w * 4, *r1 = r0 + (size_t)w * 4;
        uint8_t       *o  = out + (size_t)y * hw * 4;
        for (int32_t x = 0; x < hw; x++, r0 += 8, r1 += 8, o += 4)
            for (int k = 0; k < 4; k++)
                o[k] = (uint8_t)((r0[k] + r0[k + 4] + r1[k] + r1[k + 4] + 2) >> 2);
    }
    return out;
}

/* Encoder thread: a frame to JPEG for the viewers that can take one now (nothing still on its way to them), once
 * per picture kind they asked for. A viewer that could not take a changed frame gets the next one even if the
 * screen stopped changing (it waited for the once-a-second repeat), and nothing is encoded for nobody (at 3 frames
 * a second, seven encodes in ten went nowhere) */
static void *encoder_thread(void *arg) {
    uint8_t      *jpg     = NULL;
    unsigned long jpg_len = 0;
    (void)arg;

    while (true) {
        pthread_mutex_lock(&fmut);
        while (!frame_ready)
            pthread_cond_wait(&fcond, &fmut);
        /* the buffers change places, each with its size: LVGL fills the old enc next */
        uint8_t  *tmp = enc;
        uint32_t *tmp_under = enc_under;
        int32_t   tw = ew, th = eh;
        enc = frame, ew = fw, eh = fh, enc_under = frame_under, enc_has_under = frame_has_under;
        frame = tmp, fw = tw, fh = th, frame_under = tmp_under;
        int32_t w = ew, h = eh;
        frame_ready = false;
        pthread_mutex_unlock(&fmut);

        if (!atomic_load(&nclients))
            continue;
#if USE_DRM
        if (enc_has_under)          /* (only a frame of the display's landscape size has one) */
            drm_compose_landscape_from((uint32_t *)enc, enc_under);
#endif
        uint64_t now   = now_ms();
        size_t   bytes = (size_t)w * h * 4;
        bool     same  = prev && pw == w && ph == h && memcmp(prev, enc, bytes) == 0;
        bool     hide  = now < atomic_load(&pair_hide_ms);   /* a pairing code is on the screen */
        bool     want[MAX_CLIENTS] = {false};
        bool     any = false;

        for (int i = 0; i < MAX_CLIENTS; i++) {
            client_t *c = &clients[i];
            if (c->fd < 0 || !c->up || !c->screen || (hide && c->sess < 0))
                continue;
            pthread_mutex_lock(&c->lock);
            bool room = c->out_len == 0;      /* the last frame still on its way: none now */
            pthread_mutex_unlock(&c->lock);
            if (!same)
                c->screen_stale = true;
            want[i] = room && (c->screen_stale || now - c->screen_ms >= STILL_MS);
            any |= want[i];
        }
        if (!same) {
            /* the frame to compare the next one with */
            if (!prev || pw != w || ph != h) {
                free(prev);
                prev = malloc(bytes);
                pw = w, ph = h;
            }
            if (prev)
                memcpy(prev, enc, bytes);
        }
        if (!any) {
            usleep(FRAME_MS * 1000 / 2);
            continue;
        }
        frame_hdr_t hdr = {.w = (uint16_t)w, .h = (uint16_t)h, .seq = atomic_fetch_add(&seq, 1)};
        for (int k = 0; k < PIC_N; k++) {
            bool needed = false;
            for (int i = 0; i < MAX_CLIENTS; i++)
                needed |= want[i] && clients[i].pic == k;
            if (!needed)
                continue;
            /* The header keeps the screen's size: the page draws a half-size picture over the whole canvas */
            const uint8_t *src = pics[k].half ? half_size(enc, w, h) : enc;
            if (!src || !encode(src, pics[k].half ? w / 2 : w, pics[k].half ? h / 2 : h, pics[k].quality, &jpg, &jpg_len))
                continue;
            for (int i = 0; i < MAX_CLIENTS; i++) {
                client_t *c = &clients[i];
                if (want[i] && c->pic == k && client_frame(c, WS_OP_BINARY, &hdr, sizeof(hdr), jpg, jpg_len)) {
                    c->screen_stale = false;
                    c->screen_ms    = now;
                }
            }
            free(jpg);
            jpg     = NULL;
            jpg_len = 0;
        }
        /* hold the pace: the LVGL side fills the next frame meanwhile */
        uint64_t spent = now_ms() - now;
        if (spent < FRAME_MS)
            usleep((FRAME_MS - spent) * 1000);
    }
    return NULL;
}

/* ---- Public ------------------------------------------------------------------------- */

void remote_server_init(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    boot_id = (uint32_t)ts.tv_sec ^ (uint32_t)ts.tv_nsec ^ (uint32_t)getpid();
    if (!boot_id)
        boot_id = 1;
    pthread_t th;

    for (int i = 0; i < MAX_CLIENTS; i++) {
        clients[i].fd  = -1;
        clients[i].out = malloc(OUT_SIZE);
        pthread_mutex_init(&clients[i].lock, NULL);
    }
    dev_keypad = dev_open(DEV_KEYPAD);
    dev_power  = dev_open(DEV_POWER);
    dev_main   = dev_open(DEV_MAIN);
    dev_vol    = dev_open(DEV_VOL);
    dev_mfk    = dev_open(DEV_MFK);
#ifdef BOARD_DEV_MFK_INNER
    dev_ring   = dev_open(BOARD_DEV_MFK_INNER);
    ring_axis  = rel_axis(dev_ring);
#endif
    conf_read();
    sess_load();
    if (pipe2(wake_fd, O_NONBLOCK | O_CLOEXEC) < 0) {
        LV_LOG_ERROR("remote: no wake pipe");
        return;
    }
    lv_timer_create(tick_cb, FRAME_MS, NULL);
    lv_timer_create(pstate_tick_cb, PANEL_MS, NULL);
    pthread_create(&th, NULL, encoder_thread, NULL);
    pthread_detach(th);
    pthread_create(&th, NULL, panel_thread, NULL);
    pthread_detach(th);
    pthread_create(&th, NULL, server_thread, NULL);
    pthread_detach(th);
}

bool remote_server_get_enabled(void) {
    return atomic_load(&enabled);
}

void remote_server_set_enabled(bool on) {
    atomic_store(&enabled, on);
    conf_write();
    wake();
}

int remote_server_port(void) {
    return atomic_load(&port);
}

/* Those that are up: one over Funnel that has not given its token yet sees nothing */
int remote_server_viewers(void) {
    int n = 0;

    for (int i = 0; i < MAX_CLIENTS; i++)
        n += clients[i].fd >= 0 && clients[i].up;
    return n;
}

const char *remote_server_viewer(void) {
    static char buf[64];

    for (int i = 0; i < MAX_CLIENTS; i++)
        if (clients[i].fd >= 0 && clients[i].up) {
            snprintf(buf, sizeof(buf), "%s%s", clients[i].ip, clients[i].funnel ? " via Funnel" : "");
            return buf;
        }
    return NULL;
}

/* Asked on the radio itself: a code at once, the waits a browser has after wrong codes start over */
void remote_server_pair_code(char *buf, size_t n) {
    pair_show(buf, n, true);
}

int remote_server_sessions(char *buf, size_t n) {
    int k = 0;

    pthread_mutex_lock(&sess_mux);
    int count = nsessions;
    if (buf && n) {
        buf[0] = 0;
        for (int i = 0; i < nsessions && k < (int)n - 1; i++) {
            bool online = false;
            for (int j = 0; j < MAX_CLIENTS; j++)
                if (clients[j].fd >= 0 && clients[j].up && clients[j].sess == i)
                    online = true;
            k += snprintf(buf + k, n - k, "%s%s%s%s", i ? ", " : "", sessions[i].name,
                          sessions[i].role == ROLE_ADMIN ? " (admin)" : "", online ? " *" : "");
        }
    }
    pthread_mutex_unlock(&sess_mux);
    return count;
}

/* From the GUI thread: the sockets are the server thread's, so the forgetting is handed to it */
void remote_server_forget_all(void) {
    atomic_store(&forget_all_due, true);
    wake();
}

void remote_server_disconnect_all(void) {
    atomic_store(&disconnect_all_due, true);
    wake();
}
