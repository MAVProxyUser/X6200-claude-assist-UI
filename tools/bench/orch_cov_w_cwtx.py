"""CW, the CW keyboard, the CW Trainer, TX, Settings > TX Cal, RADE and Winlink: the features of the coverage report's
cw, app-cw-kbd, app-cw-trainer, tx, settings-txcal, app-rade and winlink areas no test covered (2026-11-28), their orch
tests, each judging itself from the radio's own state, its message box (the remote's msg lines), its settings by
database name (cfg?), its logs and files over SSH, its web pages, the other radio's decoder over the cable, or a picture
of the screen read by OCR.

How they reach what has no remote command:
  - a keyboard (needs "bt": the Rii X1 paired and on): its keys are written into the keyboard's own input device on the
    radio (KBD_PY over SSH, as control-local-log writes the VOL knob's), so the GUI reads them as typed. The device is
    the one the GUI takes for the keyboard (the letters Q-P and Space among its keys); a radio without one is NOT RUN
    ("needs the owner's word"). Typing claims control at the radio: the test's own (o.own_local), taken back after;
  - the owner's hands ("hands": a paddle, the hand mic, a load or a supply moved): each step on both radios' banner,
    waited for in the radio's state (its decoder's text, its log, a VOL click as "done"), up to HANDS_S;
  - the screensaver: every remote client keeps it away, so cwtrainer-saver closes the bench's link to the trainer's
    radio for its minutes (a planned silence) and reads the screen over SSH, as screensaver-tx does.
Every transmission goes through the bench's gates (oc.session / H.over / bench.path_proof: the cable's word, 0.1 W,
amateur bands only, one radio at a time, the Watch); RADE sends at its own lowest power, 0.5 W, after a 0.1 W path
proof. Nothing keys outside the amateur bands: the refusals tested there are refusals, and a test that would key
outside them (the CW Trainer's sidetone at 9.5 MHz) leaves that step out. Settings and files changed are put back;
every test ends with both radios on the Sentry's page A (oa.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import ast
import contextlib
import http.client
import json
import os
import re
import socket
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa
import orch_cable as oc

H = None                        # the running orch module (orch.py: orch_cov_w_cwtx.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))

F_CW = 14040000                 # the bench's CW frequency
F_LINE = 14050000               # the main screen's CW line: inside 20 m's CW segment on every band plan
F_USB = 14200000                # 20 m phone: outside the CW segment
F_RADE = 14236000               # RADE's 20 m channel
F_OOB = 14351000                # 1 kHz over 20 m's top: outside the amateur bands
CW, USB, USB_D = 4, 2, 3
LINE_BOX = (20, 320, 790, 420)  # the main screen's CW line over the waterfall's foot (landscape px)
HANDS_S = 240                   # an owner's step waited for this long
LOG = "/tmp/x6100_log.txt"      # the GUI's log
BASE_LOG = "/mnt/base_i2c.log"  # the base's log ("open TX 0: shut" / "open TX 1: opened")
WL_DIAL = oc.WL_DIAL


def _other(n):
    return H.B if n == H.A else H.A


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _gate(e):
    """A refusal that makes the run say NOT RUN: it goes out of the test as it is"""
    return str(e).startswith("needs the owner's word")


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ---- the owner at the radio: banners, steps, control ----

def _banner(o, text):
    for r in o.r.values():
        try:
            r.send(("banner " + text)[:100])
        except OSError:
            pass


def _banner_back(o):
    """The run's own banner (the test's name) on both again"""
    with o.st.lock:
        t = o.st.tests[o.st.cur] if o.st.cur is not None else None
    text = f"BENCH {t['name'].upper()} ({t['role'].upper()})" if t else ""
    for r in o.r.values():
        try:
            r.send(f"banner {text}"[:100] if text else "banner")
        except OSError:
            pass


def _take_back(r, secs=30):
    """Control back with the bench's session once r is off the air (taking it is refused while it transmits)"""
    end = time.time() + secs
    while r.tx and time.time() < end:
        time.sleep(0.2)
    for _ in range(10):
        try:
            r.take_control(force=True)
            return
        except (Refused, OSError):
            time.sleep(1.0)


@contextlib.contextmanager
def _at_radio(o, *radios):
    """The test's own claims at the radio (its keyboard's keys, the owner's hands): the orc's guard leaves them alone
    meanwhile (o.own_local); control taken back for the bench after, once off the air"""
    o.own_local += 1
    try:
        yield
    finally:
        try:
            for r in radios:
                _take_back(r)
        finally:
            o.own_local -= 1


def _owner_step(o, text, cond, secs=HANDS_S, poll=0.3):
    """The owner's step: text on both radios' banner and the console, cond() polled every poll s until it holds
    (Refused after secs); the run's banner back after"""
    o.st.ev(f"OWNER: {text}", "radio")
    _banner(o, text)
    try:
        end = time.time() + secs
        while time.time() < end:
            try:
                if cond():
                    return True
            except (Refused, OSError, ValueError):
                pass
            time.sleep(poll)
        raise Refused(f"the owner's step not seen in {secs:.0f} s: {text}")
    finally:
        _banner_back(o)


def _owner_done(o, r, text, secs=HANDS_S):
    """A step the radio cannot see (a load, a supply, a plug): done when the owner turns r's VOL one click; VOL put
    back"""
    with _at_radio(o, r):
        v0 = int(r.state.get("vol") or 0)
        _owner_step(o, f"{text}; THEN TURN {r.name.upper()}'S VOL ONE CLICK",
                    lambda: int(r.state.get("vol") or 0) != v0, secs)
        time.sleep(0.5)
        _take_back(r)
    bench.ensure(r, {"vol": v0})


def _log_lines(r, pattern):
    """The GUI log's lines matching pattern (an extended regex), this GUI run's"""
    out = oa.ssh(r, f"grep -E '{pattern}' {LOG} 2>/dev/null; true", 20)
    return [x for x in out.splitlines() if x.strip()]


def _paddle_now(r):
    """The paddle keyer's last word in the GUI's log ("Paddle on keys: /dev/input/event5 (...)", "Paddle on
    /dev/snd/midiC1D0", "Paddle on keys: closed"), '' none"""
    lines = _log_lines(r, "Paddle on ")
    return lines[-1] if lines else ""


def _own_text(o, r, text, want, secs=180):
    """The owner keys at the radio (the step text on the banners): r's own decoder prints want (a regex over its
    letters and digits, squashed) within secs; what it printed"""
    n0 = len(r.cw)
    with _at_radio(o, r):
        _owner_step(o, text, lambda: re.search(want, oa.squash(r.cw[n0:])) is not None, secs)
    return " ".join(r.cw[n0:].split())


# ---- a keyboard on the radio: its keys written into its own input device ----

# Run on the radio (python3 -, the steps appended): the keyboards as the GUI finds them (key_input.c has_letters: the
# top letter row and Space among its keys), and a run of key events written into one (struct input_event: the time,
# set by the kernel, then type, code, value; each followed by its SYN_REPORT)
KBD_PY = r'''
import glob, os, struct, time
BITS = 8 * struct.calcsize("l")
def keybits(dev):
    try:
        words = open("/sys/class/input/%s/device/capabilities/key" % os.path.basename(dev)).read().split()
    except OSError:
        return 0
    v = 0
    for w in words:
        v = (v << BITS) | int(w, 16)
    return v
def keyboards():
    out = []
    devs = sorted(glob.glob("/dev/input/event*"), key=lambda p: int(p[16:]) if p[16:].isdigit() else 999)
    for d in devs:
        b = keybits(d)
        if all(b >> k & 1 for k in list(range(16, 26)) + [57]):
            try:
                name = open("/sys/class/input/%s/device/name" % os.path.basename(d)).read().strip()
            except OSError:
                name = "?"
            out.append((d, name))
    return out
def run(dev, steps):
    fd = os.open(dev, os.O_WRONLY)
    def key(c, v):
        os.write(fd, struct.pack("llHHi", 0, 0, 1, c, v))
        os.write(fd, struct.pack("llHHi", 0, 0, 0, 0, 0))
    try:
        for st in steps:
            if st[0] == "tap":
                key(st[1], 1)
                time.sleep(0.04)
                key(st[1], 0)
                time.sleep(st[2])
            elif st[0] == "down":
                key(st[1], 1)
            elif st[0] == "up":
                key(st[1], 0)
            elif st[0] == "wait":
                time.sleep(st[1])
    finally:
        os.close(fd)
    print("SENT %d" % len(steps))
'''

# linux/input-event-codes.h, a US keyboard (kbd_hyper.c counts the keys by their place on one)
CODES = {**{c: i + 2 for i, c in enumerate("1234567890")}, **{c: i + 16 for i, c in enumerate("qwertyuiop")},
         **{c: i + 30 for i, c in enumerate("asdfghjkl")}, **{c: i + 44 for i, c in enumerate("zxcvbnm")},
         " ": 57, "/": 53, "[": 26, "]": 27}
NAMED = {"ESC": 1, "BACKSPACE": 14, "ENTER": 28, "SPACE": 57, "CAPSLOCK": 58, "LEFTBRACE": 26, "RIGHTBRACE": 27}


def _code(name):
    return NAMED[name] if name in NAMED else CODES[name.lower()]


def k_type(text, gap=0.07):
    return [("tap", CODES[c], gap) for c in text.lower()]


def k_key(name, gap=0.15):
    return [("tap", _code(name), gap)]


def k_chord(name):
    """CapsLock held, the key pressed and let go, CapsLock let go: a chord (kbd_hyper.c), never typed"""
    return [("down", 58), ("wait", 0.08), ("tap", _code(name), 0.08), ("up", 58), ("wait", 0.25)]


def k_wait(secs):
    return [("wait", secs)]


def _kbd_dev(r):
    """(device, name) of the keyboard on r the GUI reads; none: NOT RUN (the owner's keyboard is not connected)"""
    out = bench.ssh(r.host, "python3 -", timeout=30, input=KBD_PY + "\nprint(repr(keyboards()))\n")
    lines = [x for x in out.strip().splitlines() if x.startswith("[")]
    found = ast.literal_eval(lines[-1]) if lines else []
    if not found:
        raise Refused(f"needs the owner's word: a USB or Bluetooth keyboard connected to {r.name} (the Rii X1 paired "
                      f"and switched on): none of its input devices has a keyboard's letters")
    return found[0]


def _kbd(r, dev, steps, timeout=90):
    """The key events of steps written into r's keyboard dev (call inside _at_radio: they claim control)"""
    out = bench.ssh(r.host, "python3 -", timeout=timeout, input=KBD_PY + f"\nrun({dev!r}, {steps!r})\n")
    if "SENT" not in out:
        raise Refused(f"{r.name}: the keys not written into {dev} ({out.strip()[-120:]!r})")


def _app_on(o, n, action, name, f, mode):
    """App action open on n (from the Sentry), then n and the other radio on f in mode (an app opens on the radio's
    own dial)"""
    r = o.r[n]
    o.changing += 1
    try:
        oc.open_app(r, action, name)
        bench.ensure(r, {"freq": f, "mode": mode})
        bench.ensure(o.r[_other(n)], {"freq": f, "mode": mode})
    finally:
        o.changing -= 1


def _heard(L, secs=6.0):
    """The listener's decoder print since it was emptied, settled, without spaces too"""
    t = oc.cw_settled(L, secs)
    return t, t.replace(" ", "")


# ---- cwkbd-usb-keyboard: the CW Keyboard app with a keyboard ----

def t_kbd_cwkbd(o, s, l):
    """The CW Keyboard app on s with a keyboard, 14.040 CW at 0.1 W: 'vvv tesx', Backspace, 't', Enter keys the line
    at once (s on the air); 'de q9tst' Enter typed while it goes waits in the queue and follows; l decodes TEST and
    Q9TST, never TESX; a long line Entered, Esc 1 s into it: s off the air at once and nothing after (the queue gone
    too); Esc again with nothing to stop: the app closes"""
    H.owner_gate("bt", f"the CW Keyboard app on {s} typed on from a keyboard")
    S, L = o.r[s], o.r[l]
    dev, kname = _kbd_dev(S)
    res = {"keyboard": kname}
    try:
        oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        with oa.cfg_kept(S, {"key_speed": 20, "cw_live": 0}):
            _app_on(o, s, 117, "CW Keyboard", F_CW, CW)
            with oc.session(o, f"kbd-cwkbd-app {s}", [s], F_CW) as watch, _at_radio(o, S):
                oc.role(o, s)
                with o.step(f"{s}: 'vvv tesx' Backspace 't' Enter, then 'de q9tst' Enter while it goes: {l} decodes "
                            f"TEST and Q9TST") as st:
                    L.cw = ""
                    _kbd(S, dev, k_type("vvv tesx") + k_key("BACKSPACE") + k_type("t") + k_key("ENTER"))
                    S.wait("on the air at Enter", lambda: S.tx or watch.why, 6)
                    _kbd(S, dev, k_type("de q9tst") + k_key("ENTER"))
                    oc.wait_quiet(S, quiet=2.5, limit=45, watch=watch)
                    heard, flat = _heard(L)
                    res["lines"] = heard
                    if "TEST" not in heard or "TESX" in flat:
                        raise Refused(f"{l} decoded {heard!r}: TEST (Backspace taken) wanted, never TESX")
                    if "Q9TST" not in flat:
                        raise Refused(f"{l} decoded {heard!r}: the queued line's Q9TST never came")
                    st.confirm(heard)
                with o.step(f"{s}: a long line Entered, Esc 1 s into it: off the air at once, nothing after") as st:
                    _kbd(S, dev, k_type("vvv vvv vvv vvv vvv") + k_key("ENTER"))
                    S.wait("on the air", lambda: S.tx or watch.why, 6)
                    time.sleep(1.2)
                    t_esc = time.time()
                    _kbd(S, dev, k_key("ESC"))
                    S.wait("off the air after Esc", lambda: not S.tx, 2.5)
                    res["esc_off_s"] = round(time.time() - t_esc, 2)
                    time.sleep(3.0)
                    later = oc.tx_spans(S, t_esc + 1.2)
                    if later:
                        raise Refused(f"{s} keyed again {len(later)} time(s) after Esc: the line or its queue went on")
                    st.confirm(f"off the air {res['esc_off_s']} s after Esc, nothing after")
                with o.step(f"{s}: Esc with nothing to stop closes the CW Keyboard") as st:
                    if not oa.win(S).startswith("CW Keyboard"):
                        raise Refused(f"{s}: the CW Keyboard closed already ({oa.win(S)!r}) before the second Esc")
                    _kbd(S, dev, k_key("ESC"))
                    S.wait("the CW Keyboard closed", lambda: not oa.win(S).startswith("CW Keyboard"), 5)
                    res["closed_to"] = oa.win(S) or "the main screen"
                    st.confirm(res["closed_to"])
        return True, f"{s}'s CW Keyboard from the keyboard ({kname}): {l} decoded {res['lines']!r} (Backspace, the " \
                     f"queue); Esc stopped it in {res['esc_off_s']} s, Esc again closed the app", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cw-kbd-line-main, cw-kbd-mfk-speed, tx-cw-line-band-plan: the main screen's CW line ----

def t_kbd_cw_line(o, s, l):
    """The main screen's CW line on s (the classic screen, Shortcuts on, 0.1 W): on 14.050 CW 'test' opens the line
    (picture: the MFK tag and the speed), 'knob mfk 2' turns KEY Speed 20 -> 22; Backspace x4, 'vvv test' Enter: l
    decodes TEST (not TESTVVV); all sent, the line closes and the MFK is its own again (a click each way leaves KEY
    Speed alone); a long line, Esc 1 s in: off the air at once; 'zzz' typed, the dial to 14.200 CW (out of the segment):
    'test' there keys nothing, back on 14.050 'vvv' Enter: VVV without ZZZ (the line was cleared); on 7.025 CW
    'vvv tst' keys and l decodes TST, on 7.100 CW 'tst' keys nothing"""
    H.owner_gate("bt", f"the main screen's CW line on {s} typed on from a keyboard")
    S, L = o.r[s], o.r[l]
    dev, kname = _kbd_dev(S)
    res = {"keyboard": kname}
    try:
        oc.ensure_alike(o, F_LINE, CW, agc=oc.cw_agc(s))
        oc.classic(S)
        with oa.cfg_kept(S, {"kbd_shortcuts": 1, "cw_live": 0, "key_speed": 20}):
            with oc.session(o, f"kbd-cw-line {s}", [s], F_LINE) as watch, _at_radio(o, S):
                oc.role(o, s)
                with o.step(f"{s} on 14.050 CW: 'test' opens the line; 'knob mfk 2': KEY Speed 22") as st:
                    _kbd(S, dev, k_type("test"))
                    time.sleep(0.8)
                    txt = oa.shot_text(o, S, "cw line open", box=LINE_BOX, psm=6)[1]
                    res["line"] = " ".join(txt.split())[:80]
                    if S.tx:
                        raise Refused(f"{s} keyed before Enter")
                    _take_back(S)
                    S.send("knob mfk 2")
                    res["speed"] = oa.wait_cfg(S, "KEY Speed 22 by the MFK", lambda v: str(v) == "22", "key_speed", 5)
                    st.confirm(f"the line reads {res['line']!r}; KEY Speed {res['speed']}")
                with o.step(f"{s}: Backspace x4, 'vvv test' Enter: {l} decodes TEST") as st:
                    L.cw = ""
                    _kbd(S, dev, k_key("BACKSPACE", 0.1) * 4 + k_type("vvv test") + k_key("ENTER"))
                    S.wait("on the air at Enter", lambda: S.tx or watch.why, 6)
                    oc.wait_quiet(S, quiet=2.5, limit=40, watch=watch)
                    heard, flat = _heard(L)
                    res["sent"] = heard
                    if "TEST" not in heard or "TESTVVV" in flat:
                        raise Refused(f"{l} decoded {heard!r}: VVV TEST wanted (Backspace taking 'test' away first)")
                    st.confirm(heard)
                with o.step(f"{s}: all sent, the line closed: the MFK its own again (KEY Speed left alone)") as st:
                    time.sleep(1.0)
                    _take_back(S)
                    sp0 = oa.cfg(S, "key_speed")
                    S.send("knob mfk 1")
                    time.sleep(0.6)
                    S.send("knob mfk -1")
                    time.sleep(0.8)
                    sp1 = oa.cfg(S, "key_speed")
                    if str(sp0) != str(sp1) or str(sp0) != "22":
                        raise Refused(f"{s}: with the line closed the MFK moved KEY Speed {sp0} -> {sp1}")
                    st.confirm(f"KEY Speed {sp1} through a click each way")
                with o.step(f"{s}: a long line, Esc 1 s into it: off the air at once") as st:
                    _kbd(S, dev, k_type("vvv vvv vvv vvv vvv") + k_key("ENTER"))
                    S.wait("on the air", lambda: S.tx or watch.why, 6)
                    time.sleep(1.2)
                    t_esc = time.time()
                    _kbd(S, dev, k_key("ESC"))
                    S.wait("off the air after Esc", lambda: not S.tx, 2.5)
                    time.sleep(3.0)
                    if oc.tx_spans(S, t_esc + 1.2):
                        raise Refused(f"{s} keyed on after Esc")
                    res["esc_s"] = round(time.time() - t_esc - 3.0, 2)
                    st.confirm("stopped")
                with o.step(f"{s}: 'zzz' typed, the dial to 14.200 CW (no CW segment): 'test' keys nothing; back "
                            f"on 14.050 'vvv' Enter: no ZZZ") as st:
                    _kbd(S, dev, k_type("zzz"))
                    time.sleep(0.5)
                    _take_back(S)
                    oc.ensure_alike(o, F_USB, CW, agc=oc.cw_agc(s))
                    time.sleep(1.0)
                    t1 = time.time()
                    _kbd(S, dev, k_type("test"))
                    time.sleep(3.0)
                    if oc.tx_spans(S, t1):
                        raise Refused(f"{s} keyed on 14.200 CW, outside the CW segment")
                    _take_back(S)
                    oc.ensure_alike(o, F_LINE, CW, agc=oc.cw_agc(s))
                    L.cw = ""
                    _kbd(S, dev, k_type("vvv") + k_key("ENTER"))
                    S.wait("on the air at Enter", lambda: S.tx or watch.why, 6)
                    oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                    heard, flat = _heard(L)
                    res["after_clear"] = heard
                    if "ZZZ" in flat or "VVV" not in flat:
                        raise Refused(f"{l} decoded {heard!r}: VVV alone wanted (the line cleared out of the segment)")
                    st.confirm(heard)
                with o.step(f"{s}: on 7.025 CW 'vvv tst' keys ({l} decodes TST); on 7.100 CW 'tst' keys nothing") \
                        as st:
                    _take_back(S)
                    oc.ensure_alike(o, 7025000, CW, agc=oc.cw_agc(s))
                    L.cw = ""
                    _kbd(S, dev, k_type("vvv tst") + k_key("ENTER"))
                    S.wait("on the air on 7.025", lambda: S.tx or watch.why, 6)
                    oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                    heard, flat = _heard(L)
                    res["7025"] = heard
                    if "TST" not in flat:
                        raise Refused(f"on 7.025 {l} decoded {heard!r}, not TST")
                    _take_back(S)
                    oc.ensure_alike(o, 7100000, CW, agc=oc.cw_agc(s))
                    t2 = time.time()
                    _kbd(S, dev, k_type("tst"))
                    time.sleep(3.0)
                    if oc.tx_spans(S, t2):
                        raise Refused(f"{s} keyed on 7.100 CW, outside 40 m's CW segment")
                    st.confirm(f"7.025: {heard!r}; 7.100: nothing")
        return True, f"{s}'s CW line ({kname}): the MFK turned KEY Speed while open and was its own after; {l} " \
                     f"decoded {res['sent']!r}; Esc stopped it; out of the segment it keyed nothing and was cleared " \
                     f"({res['after_clear']!r}); 7.025 keyed ({res['7025']!r}), 7.100 did not", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- input-kbd-capslock-cw-messages, cw-kbd-capslock, log-cw-line-capslock-l: CapsLock's chords in CW ----

def t_kbd_capslock(o, s, l):
    """CapsLock's chords on s's main screen in CW (14.050, Shortcuts on, 0.1 W): a CW message 'VVV KBD' added (the web
    page, taken out after), CapsLock+<its number> keys it and l decodes KBD; 'q9tst 599 599' typed, CapsLock+L: nothing
    keyed, the QSO in the day's log (taken out after); a long line on the air and 'zzz' queued behind it, CapsLock+F:
    the frequency box opens ('Freq in MHz'), the line on the air finishes, ZZZ never goes (a window drops the queue);
    Esc closes the box"""
    import suite_air_b as ab
    H.owner_gate("bt", f"CapsLock's chords on {s}'s keyboard")
    S, L = o.r[s], o.r[l]
    dev, kname = _kbd_dev(S)
    res = {"keyboard": kname}
    mid = None
    ip = ab.web_ip(S.host)
    try:
        H.test_calls(o)
        mid, idx, n = oc._cw_msg_add(S, "VVV KBD")
        if idx > 4:
            raise Refused(f"{s} has {idx} CW messages before the test's: CapsLock+1..5 reach the first five only")
        oc.ensure_alike(o, F_LINE, CW, agc=oc.cw_agc(s))
        oc.classic(S)
        with oa.cfg_kept(S, {"kbd_shortcuts": 1, "cw_live": 0, "key_speed": 20}):
            with oc.session(o, f"kbd-capslock-cw {s}", [s], F_LINE) as watch, _at_radio(o, S):
                oc.role(o, s)
                with o.step(f"{s}: CapsLock+{idx + 1} keys message {idx + 1} ('VVV KBD'): {l} decodes KBD") as st:
                    L.cw = ""
                    _kbd(S, dev, k_chord(str(idx + 1)))
                    S.wait("the message on the air", lambda: S.tx or watch.why, 6)
                    oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                    heard, flat = _heard(L)
                    res["message"] = heard
                    if "KBD" not in flat:
                        raise Refused(f"{l} decoded {heard!r}, not message {idx + 1}'s KBD")
                    st.confirm(heard)
                with o.step(f"{s}: 'q9tst 599 599' then CapsLock+L: nothing keyed, the QSO logged") as st:
                    c0 = oc._log_count(ip, "Q9TST")
                    t1 = time.time()
                    _kbd(S, dev, k_type("q9tst 599 599") + k_wait(0.3) + k_chord("l"))
                    time.sleep(3.0)
                    if oc.tx_spans(S, t1):
                        raise Refused(f"{s} keyed the line CapsLock+L was to log")
                    c1 = c0
                    for _ in range(10):
                        c1 = oc._log_count(ip, "Q9TST")
                        if c1 > c0:
                            break
                        time.sleep(0.5)
                    res["logged"] = (c0, c1)
                    if c1 != c0 + 1:
                        raise Refused(f"{s}'s log has {c1} QSOs with Q9TST after CapsLock+L ({c0} before)")
                    st.confirm(f"Q9TST logged ({c0} -> {c1}), nothing keyed")
                with o.step(f"{s}: a long line on the air, 'zzz' queued, CapsLock+F: the frequency box, the line "
                            f"finishes, ZZZ never goes") as st:
                    L.cw = ""
                    _kbd(S, dev, k_type("vvv vvv vvv") + k_key("ENTER"))
                    S.wait("on the air", lambda: S.tx or watch.why, 6)
                    _kbd(S, dev, k_type("zzz") + k_key("ENTER") + k_chord("f"))
                    time.sleep(1.0)
                    box = oa.popup_text(o, S, "capslock-f frequency box")[1]
                    oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                    heard, flat = _heard(L)
                    res["drop"] = heard
                    opened = oa.ocr_has(box, "Freq in MHz") or oa.ocr_has(box, "MHz")
                    _kbd(S, dev, k_key("ESC"))
                    if not opened:
                        raise Refused(f"{s}: no frequency box after CapsLock+F ({' '.join(box.split())[:120]!r})")
                    if "ZZZ" in flat or "VVV" not in flat:
                        raise Refused(f"{l} decoded {heard!r}: the line on the air (VVV) without the queued ZZZ wanted")
                    st.confirm(f"the box opened; {l} decoded {heard!r}")
        return True, f"{s}'s chords ({kname}): CapsLock+{idx + 1} keyed {res['message']!r}, CapsLock+L logged " \
                     f"Q9TST unsent, CapsLock+F opened the frequency box and dropped the queue ({res['drop']!r})", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            oc._log_forget(ip, "Q9TST")
        except Exception as e:  # noqa: BLE001
            o.st.ev(f"{s}: the test's QSO not taken out of the log: {e}", "bad")
        if mid is not None:
            oc._cw_msg_del(S, mid)
        oa.home_both(o)


# ---- cw-kbd-bracket-paddle: [ and ] the paddle in CW, the volume keys out of it ----

def t_kbd_paddle(o, s, l):
    """[ and ] on s's keyboard (Shortcuts on, KEY Auto-L, 18 WPM, Train off, 0.1 W on 14.040 CW): six taps of [ key
    six dits (l decodes E at least three times), five of ] five dahs (T); in USB on 14.200 they are the volume keys:
    VOL 5, [ -> 4, ] -> 5"""
    H.owner_gate("bt", f"the paddle keys [ and ] on {s}'s keyboard")
    S, L = o.r[s], o.r[l]
    dev, kname = _kbd_dev(S)
    res = {"keyboard": kname}
    try:
        oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        oc.classic(S)
        with oa.cfg_kept(S, {"kbd_shortcuts": 1, "key_mode": 1, "key_speed": 18, "key_train": 0}):
            with oc.session(o, f"kbd-paddle-keys {s}", [s], F_CW) as watch, _at_radio(o, S):
                oc.role(o, s)
                for key, want in (("[", "E"), ("]", "T")):
                    with o.step(f"{s}: {key} tapped: {l} decodes {want}s") as st:
                        L.cw = ""
                        taps = 6 if key == "[" else 5
                        _kbd(S, dev, [("tap", CODES[key], 0.4)] * taps)
                        oc.wait_quiet(S, quiet=2.0, limit=20, watch=watch)
                        heard, flat = _heard(L)
                        res[key] = heard
                        if flat.count(want) < 3:
                            raise Refused(f"{taps} taps of {key}: {l} decoded {heard!r} (three {want} at least wanted)")
                        st.confirm(heard)
                with o.step(f"{s} in USB on 14.200: [ and ] are the volume keys") as st:
                    _take_back(S)
                    oc.ensure_alike(o, F_USB, USB, agc=2)
                    bench.ensure(S, {"vol": 5})
                    _kbd(S, dev, k_key("["))
                    S.wait("VOL 4", lambda: int(S.state.get("vol") or 0) == 4, 3)
                    _kbd(S, dev, k_key("]"))
                    S.wait("VOL 5", lambda: int(S.state.get("vol") or 0) == 5, 3)
                    res["usb"] = "VOL 5 -> 4 -> 5"
                    st.confirm(res["usb"])
        return True, f"{s}'s [ and ] ({kname}): the paddle in CW ({l} decoded {res['[']!r} and {res[']']!r}), the " \
                     f"volume keys in USB ({res['usb']})", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            _take_back(S)
            bench.ensure(S, {"vol": 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- input-kbd-capslock-ptt: CapsLock+Space ----

def t_kbd_ptt(o, s, l):
    """CapsLock+Space on s's main screen (14.040 CW, 0.1 W: the carrier): on the air within 2 s, 'PTT on:
    CapsLock+Space for off' said; the bench's 'control take' refused meanwhile (the operator has it, on the air); again:
    off the air; on 14.351 (outside the amateur bands) it keys nothing ('No TX on 14.351'). Not here: the three minutes
    (past the Watch's 16 s), the keyboard gone and no data from the base"""
    H.owner_gate("bt", f"CapsLock+Space on {s}'s keyboard")
    S = o.r[s]
    dev, kname = _kbd_dev(S)
    res = {"keyboard": kname}
    try:
        oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        oc.classic(S)
        with oa.cfg_kept(S, {"kbd_shortcuts": 1}):
            with oc.session(o, f"kbd-ptt {s}", [s], F_CW) as watch, _at_radio(o, S):
                oc.role(o, s)
                with o.step(f"{s}: CapsLock+Space: on the air, its words; 'control take' refused; again: off") as st:
                    t0 = time.time()
                    _kbd(S, dev, k_chord("SPACE"))
                    S.wait("on the air", lambda: S.tx or watch.why, 3)
                    res["on_s"] = round(time.time() - t0, 2)
                    said = oa.wait_msg(S, t0, r"PTT on: CapsLock\+Space for off", 3)
                    e0 = len(S.errs)
                    S.send("control take")
                    time.sleep(1.0)
                    refusal = [e for e in S.errs[e0:] if "busy" in e or "transmitting" in e]
                    res["take"] = refusal[-1] if refusal else (S.errs[-1] if len(S.errs) > e0 else None)
                    if S.ctl_mine or not refusal:
                        raise Refused(f"{s}: the bench's 'control take' during CapsLock+Space answered "
                                      f"{res['take']!r} (control {S.ctl_who})")
                    time.sleep(0.8)
                    t1 = time.time()
                    _kbd(S, dev, k_chord("SPACE"))
                    S.wait("off the air", lambda: not S.tx, 3)
                    res["off_s"] = round(time.time() - t1, 2)
                    st.confirm(f"{said!r}; take refused ({res['take']!r}); off in {res['off_s']} s")
                with o.step(f"{s} on 14.351 (outside the bands): CapsLock+Space keys nothing, 'No TX on 14.351'") \
                        as st:
                    _take_back(S)
                    oc.ensure_alike(o, F_OOB, CW, agc=oc.cw_agc(s))
                    t2 = time.time()
                    _kbd(S, dev, k_chord("SPACE"))
                    said = oa.wait_msg(S, t2, r"No TX on 14\.351", 4)
                    time.sleep(2.0)
                    if oc.tx_spans(S, t2) or S.tx:
                        raise Refused(f"{s} KEYED on 14.351 MHz")
                    res["oob"] = said
                    st.confirm(said)
                _take_back(S)
                oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        return True, f"{s}'s CapsLock+Space ({kname}): on the air in {res['on_s']} s, the bench's take refused " \
                     f"({res['take']!r}), off in {res['off_s']} s; {res['oob']!r} outside the bands", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cwtrainer-screensaver: the trainer's activity keeps the saver away, its waiting lets it come ----

@contextlib.contextmanager
def _trainer_open(o, n, settings, f=F_CW):
    """n's CW Trainer open in CW on f (its sidetone keys the base at 0 W: n's role TX after the bench's gates, the
    other radio listening on the same dial), its settings and stats file as found after. No Watch of its own: the
    caller holds one for as long as it can see the radio"""
    r = o.r[n]
    oa.align(o, f, CW)
    settings = {"vol": oa.TRAIN_VOL, "key_vol": oa.TRAIN_KEY_VOL, **settings}
    with oa.file_kept(r, oa.CWT_FILE), oa.cfg_kept(r, settings):
        bench.chain_gate(o.c, "radios")
        bench.radio_tx_gate(r, o.c, H.W)
        for x in o.r.values():
            bench.listener_gate(x)
        bench.tx_log({"who": n, "f": f, "w": 0.0, "what": "orch: the CW Trainer's sidetone (train, 0 W)"})
        oc.role(o, n)
        o.changing += 1
        try:
            r.send("open 115")
            r.wait("the CW Trainer", lambda: oa.win(r) == "CW Trainer", 10)
            time.sleep(1.0)
            bench.ensure(r, {"freq": f, "mode": CW})
            bench.ensure(o.r[_other(n)], {"freq": f, "mode": CW})
        finally:
            o.changing -= 1
        try:
            yield r
        finally:
            for x in o.r.values():
                x.stop()
            o.roles = {H.A: "RX", H.B: "RX"}
            o.changing += 1
            try:
                bench.close_apps(r)
            finally:
                o.changing -= 1


def _to_calls(r):
    k = oa._to_label(r, r"^Mode", oa.CWT_NAMES)
    for _ in range(4):
        if "Calls" in oa._label(r, k):
            return k
        oa.press(r, k, oa.CWT_NAMES, rest=0.8)
    raise Refused(f"{r.name}: the trainer's Mode reads {oa._label(r, k)!r}, not Calls")


def _answer(r, text, wait=40):
    """text keyed back by r's own keyer through its TCI (a client on the radio: no remote viewer); waited for"""
    p = oa._tci_cw(r, text, wait)
    try:
        p.wait(timeout=wait + 15)
    except subprocess.TimeoutExpired:
        p.kill()


def t_cwt_saver(o, n):
    """The CW Trainer's Calls on n (Screensaver 1 min, 0 W sidetone): the first call answered right by TCI, then the
    bench's link to n closed (a remote viewer keeps the saver away: a planned silence, n read over SSH only); for
    150 s an answer by TCI every 10 s keeps the calls coming: no screensaver in any picture; then left waiting for an
    answer: the saver comes (within 110 s); an answer by TCI: the screen back at once"""
    import suite_cover_a as ca
    r, L = o.r[n], o.r[_other(n)]
    res = {}
    try:
        with _trainer_open(o, n, {"key_speed": 20, "cwt_tx_fixed": 1, "screen_saver": 1, "screen_saver_min": 1}):
            p, total = bench.chain_gate(o.c, "radios")
            watch = bench.Watch([r, L], o.c, listener=L, w=H.W, label=f"cwtrainer-saver {n}")
            watch.shots_on_tx = False
            try:
                with o.step(f"{n}: the trainer in Calls, its first call answered right by TCI") as st:
                    _to_calls(r)
                    k = oa._to_label(r, r"^Start", oa.CWT_NAMES)
                    oa.press(r, k, oa.CWT_NAMES, rest=0.2)
                    oa._cwt_state(r, ("listen",), 40, "the first call keyed")
                    call = str(bench.cfg_get(r, "cwt_target", timeout=3) or "")
                    if not call:
                        raise Refused(f"{n}: 'Your turn' with no call (cwt_target empty)")
                    _answer(r, call)
                    oa._cwt_state(r, ("result", "ready", "playing", "listen"), 20, "the answer taken")
                    res["first"] = call
                    st.confirm(f"call {call!r} answered")
                pre = ca.dump(None, r.host)
                time.sleep(1.0)
                pre2 = ca.dump(None, r.host)
                if pre is None or pre2 is None:
                    raise Refused(f"{n}'s screen could not be dumped")
                mask = ca.stable(pre, pre2)
            finally:
                watch.close()
            if watch.why:
                raise Refused(f"the watch stopped it: {watch.why}")
            o.planned[n] = "planned: the bench's link closed for the screensaver (a remote client is a viewer)"
            r.r.close()
            lw = bench.Watch([L], o.c, listener=L, w=H.W, label=f"cwtrainer-saver {n}: {_other(n)} alone")
            ims = {}
            try:
                time.sleep(2.0)
                res["peers"] = ca.remote_peers(r.host)
                if res["peers"]:
                    raise Refused(f"{res['peers']} other remote connections to {n}: a client keeps the saver away")
                with o.step(f"{n}: 150 s of calls answered every 10 s, the link closed: no screensaver") as st:
                    t0, kept = time.time(), []
                    while time.time() - t0 < 150:
                        th = threading.Thread(target=_answer, args=(r, "E", 20), daemon=True)
                        th.start()
                        im = ca.dump(None, r.host)
                        if im is not None:
                            kept.append(round(ca.kept(mask, pre, im), 2))
                            if kept[-1] < 0.35:
                                ims["during"] = im
                                raise Refused(f"{n}: the screensaver came {time.time() - t0:.0f} s into the worked "
                                              f"calls (the GUI's still parts {kept[-1]:.0%})")
                        th.join(30)
                        time.sleep(max(0.0, 10.0 - (time.time() - t0) % 10.0))
                    res["kept_worked"] = kept
                    st.confirm(f"the GUI's still parts kept {min(kept or [0]):.0%} at the least, {len(kept)} pictures")
                with o.step(f"{n}: left waiting for an answer: the screensaver comes") as st:
                    t1, came = time.time(), None
                    while time.time() - t1 < 110:
                        im = ca.dump(None, r.host)
                        if im is not None and ca.kept(mask, pre, im) < 0.35:
                            came, ims["saver"] = round(time.time() - t1), im
                            break
                        time.sleep(3.0)
                    if came is None:
                        raise Refused(f"{n}: no screensaver 110 s into the trainer's wait (Screensaver 1 min)")
                    res["saver_after_s"] = came
                    st.confirm(f"the saver after {came} s")
                with o.step(f"{n}: an answer by TCI brings the screen back") as st:
                    _answer(r, "E", 20)
                    time.sleep(1.5)
                    im = ca.dump(None, r.host)
                    if im is None:
                        raise Refused(f"{n}'s screen could not be dumped after the answer")
                    ims["back"] = im
                    res["kept_back"] = round(ca.kept(mask, pre, im), 2)
                    if res["kept_back"] < 0.6:
                        raise Refused(f"{n}: after the answer the GUI's still parts {res['kept_back']:.0%}: the saver "
                                      f"stayed")
                    st.confirm(f"back ({res['kept_back']:.0%})")
            finally:
                lw.close()
                for k, im in ims.items():
                    try:
                        im.save(os.path.join(oc.run_dir(o), f"cwtrainer_saver_{n}_{k}.png"))
                    except OSError:
                        pass
                try:
                    oc._reconnect(o, n, "the screensaver's minutes")
                    r.take_control()
                finally:
                    o.planned.pop(n, None)
        low = min(res["kept_worked"] or [0])
        return True, f"{n}'s trainer: no saver through 150 s of answered calls ({low:.0%} of the still parts at the " \
                     f"least), the saver {res['saver_after_s']} s into its wait, the screen back on an answer", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cwtrainer-key-modes: the owner's paddle in each KEY mode with the trainer open ----

KEY_MODES = [("MANUAL (DIT LEVER AS A STRAIGHT KEY)", {"key_mode": 0}),
             ("AUTO-L IAMBIC A", {"key_mode": 1, "iambic_mode": 0}),
             ("AUTO-L IAMBIC B", {"key_mode": 1, "iambic_mode": 1}),
             ("AUTO-R (LEVERS SWAPPED)", {"key_mode": 2, "iambic_mode": 1}),
             ("AUTO-L RATIO 4.0", {"key_mode": 1, "iambic_mode": 1, "key_ratio": 4.0})]


def t_cwt_key_modes(o):
    """The owner keys TEST on a paddle (the KEY jack, or a USB/BT one) with the CW Trainer open (train: 0 W), each
    radio in turn, in each KEY mode: Manual, Auto-L Iambic A and B, Auto-R, a 4.0 ratio; the radio's own decoder prints
    TEST each time. QSK is not measured (train keys no relay)"""
    H.owner_gate("hands", "a paddle keyed at each radio with the CW Trainer open, in each KEY mode")
    res = {}
    try:
        for n in (H.A, H.B):
            out = res[n] = {}
            with oa.trainer_on(o, n, f"cwtrainer-key-modes {n}", {"key_speed": 18}) as (r, watch):
                for name, cfgs in KEY_MODES:
                    with o.step(f"{n}: KEY {name}: the owner keys TEST, the decoder prints it") as st:
                        with oa.cfg_kept(r, cfgs):
                            got = _own_text(o, r, f"{n.upper()} KEY {name}: KEY 'TEST' ON THE PADDLE",
                                            r"TEST", 180)
                        out[name] = got[-60:]
                        st.confirm(out[name])
        return True, f"TEST decoded in every KEY mode on both: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- USB, Bluetooth and SmartCW paddles: the owner's hands ----

def _paddle_plug(o, r, text, pattern, secs=HANDS_S):
    """The owner plugs (or pairs) a paddle: done when the GUI's log says the paddle keyer took it (its last 'Paddle
    on ...' line matches pattern); that line"""
    seen = {}

    def cond():
        last = _paddle_now(r)
        if re.search(pattern, last) and "closed" not in last:
            seen["line"] = last
            return True
        return False
    with _at_radio(o, r):
        _owner_step(o, text, cond, secs, poll=3.0)
    return seen.get("line", "")


def _paddle_settings_shot(o, r, label):
    """Settings > Keys on r, the MFK walked down to the PADDLE card: its text (the picture kept); closed after"""
    names = ("Settings",)
    r.take_control()
    r.send("open 104")
    r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
    try:
        oa.press_label(r, r"^Keys", names, rest=1.2)
        txt = ""
        for k in range(8):
            q = oa.shot(o, r, f"{label} {k}")
            txt += "\n" + oa.ocr(q, box=(160, 120, 795, 420), psm=6, scale=2)
            if "PADDLE" in txt.upper() and ("CONNECTED" in txt.upper() or "SWAP" in txt.upper()):
                break
            oa.turn(r, "mfk", 3, names, rest=0.8)
        return " ".join(txt.split())
    finally:
        r.send("close")


def _msg_stop_by_touch(o, n, r, touch_text):
    """A MSG > CW message keyed at 0 W (KEY Train on, the classic screen) and the owner's touch of the paddle stops it:
    MSG > CW's TX key reads Stop while it sends and TX again within 2 s of the touch"""
    mid, idx, _ = oc._cw_msg_add(r, "VVV VVV VVV VVV VVV VVV")
    m = None
    try:
        with oa.cfg_kept(r, {"key_train": 1, "key_speed": 12}):
            m = oc.MsgCw(r, idx)
            m.tx()
            time.sleep(0.8)
            if not oa.fkey_of(r, r"^Stop"):
                raise Refused(f"{n}: MSG > CW's TX key does not read Stop: the message is not sending")
            with _at_radio(o, r):
                _owner_step(o, touch_text, lambda: not oa.fkey_of(r, r"^Stop"), 60, poll=0.5)
        return "stopped by the touch"
    finally:
        if m is not None:
            m.close()
        oc._cw_msg_del(r, mid)


def t_paddle_tinymidi(o):
    """N6ARA's TinyMIDI (Keyboard Mode) paired with each radio in turn: the paddle keyer takes it ('Paddle on keys' in
    the GUI's log); with the trainer open the owner's TEST is decoded (Train: 0 W); out of CW (USB) its dit contact is a
    volume key (VOL moves); a touch stops a MSG > CW message on the air (0 W, Train)"""
    H.owner_gate("hands", "the TinyMIDI paddle paired with each radio and keyed")
    res = {}
    try:
        for n in (H.A, H.B):
            r, out = o.r[n], res.setdefault(n, {})
            with o.step(f"{n}: the TinyMIDI paired (Keyboard Mode): 'Paddle on keys'") as st:
                out["plug"] = _paddle_plug(o, r, f"PAIR THE TINYMIDI (KEYBOARD MODE) WITH {n.upper()}: SETTINGS > "
                                                 f"BLUETOOTH", r"Paddle on keys: /dev/")
                st.confirm(out["plug"][-80:])
            with oa.trainer_on(o, n, f"paddle-tinymidi {n}", {"key_speed": 18, "key_mode": 1}) as (r, watch):
                with o.step(f"{n}: TEST on the TinyMIDI, the trainer open: decoded") as st:
                    out["text"] = _own_text(o, r, f"{n.upper()}: KEY 'TEST' ON THE TINYMIDI", r"TEST")[-60:]
                    st.confirm(out["text"])
            with o.step(f"{n} in USB: the dit contact is a volume key") as st:
                oc.ensure_alike(o, F_USB, USB, agc=2)
                oc.classic(r)
                bench.ensure(r, {"vol": 5})
                with _at_radio(o, r):
                    _owner_step(o, f"{n.upper()} IN USB: TOUCH THE TINYMIDI'S DIT CONTACT ONCE",
                                lambda: int(r.state.get("vol") or 0) != 5, 120)
                out["usb"] = f"VOL 5 -> {r.state.get('vol')}"
                bench.ensure(r, {"vol": 0})
                st.confirm(out["usb"])
            with o.step(f"{n}: a touch stops a MSG > CW message (0 W, Train)") as st:
                oc.ensure_alike(o, F_CW, CW, agc=2)
                with oc.session(o, f"paddle-tinymidi {n} message", [n], F_CW):
                    oc.role(o, n)
                    out["stop"] = _msg_stop_by_touch(o, n, r, f"{n.upper()}: TOUCH THE TINYMIDI NOW (THE MESSAGE "
                                                             f"STOPS)")
                st.confirm(out["stop"])
        return True, f"the TinyMIDI on both: taken, TEST decoded, a volume key in USB, a touch stops a message: " \
                     f"{res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                bench.ensure(r, {"vol": 0})
            except Refused:
                pass
        oa.home_both(o)


def _paddle_kind(o, kind, plug_text, pattern, extra_cfg=None, settings_shot=False, msg_stop=False):
    """One kind of USB paddle on each radio in turn: plugged by the owner (the GUI's log), TEST decoded with the
    trainer open (Train, 0 W), Settings > Keys > PADDLE pictured; a touch stopping a MSG > CW message"""
    res = {}
    for n in (H.A, H.B):
        r, out = o.r[n], res.setdefault(n, {})
        with oa.cfg_kept(r, extra_cfg or {}):
            with o.step(f"{n}: the {kind} plugged in: the paddle keyer takes it") as st:
                out["plug"] = _paddle_plug(o, r, plug_text.format(N=n.upper()), pattern)
                st.confirm(out["plug"][-80:])
            with oa.trainer_on(o, n, f"paddle {kind} {n}", {"key_speed": 18, "key_mode": 1}) as (r, watch):
                with o.step(f"{n}: TEST on the {kind}, the trainer open: decoded") as st:
                    out["text"] = _own_text(o, r, f"{n.upper()}: KEY 'TEST' ON THE {kind.upper()}", r"TEST")[-60:]
                    st.confirm(out["text"])
            if settings_shot:
                with o.step(f"{n}: Settings > Keys > PADDLE names it") as st:
                    out["settings"] = _paddle_settings_shot(o, r, f"paddle {kind} settings")[:160]
                    st.confirm(out["settings"][:100])
            if msg_stop:
                with o.step(f"{n}: a press of the {kind} stops a MSG > CW message (0 W, Train)") as st:
                    oc.ensure_alike(o, F_CW, CW, agc=2)
                    with oc.session(o, f"paddle {kind} {n} message", [n], F_CW):
                        oc.role(o, n)
                        out["stop"] = _msg_stop_by_touch(o, n, r, f"{n.upper()}: PRESS THE {kind.upper()} NOW")
                    st.confirm(out["stop"])
    return res


def t_paddle_usb_keys(o):
    """A keyboard-type USB paddle (a Vail adapter: Left Ctrl dit, Right Ctrl dah) on each radio in turn: 'Paddle on
    keys' in the GUI's log; TEST decoded with the trainer open; Settings > Keys > PADDLE pictured (it says what is
    connected); a press stops a MSG > CW message on the air (0 W, Train)"""
    H.owner_gate("hands", "a keyboard-type USB paddle (Vail adapter) plugged into each radio and keyed")
    try:
        res = _paddle_kind(o, "Vail adapter", "PLUG THE VAIL ADAPTER (KEYBOARD-TYPE PADDLE) INTO {N}'S USB",
                           r"Paddle on keys: /dev/", settings_shot=True, msg_stop=True)
        return True, f"the keyboard-type paddle on both: taken, TEST decoded, a press stops a message: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), {}
    finally:
        oa.home_both(o)


def t_paddle_usb_mouse(o):
    """A mouse-type USB paddle on each radio in turn: 'Paddle on mouse buttons' in the GUI's log, TEST decoded with the
    trainer open; then an ordinary mouse plugged in: the GUI does not take it for a paddle (no new 'Paddle on mouse
    buttons' line) and its clicks decode nothing"""
    H.owner_gate("hands", "a mouse-type USB paddle and an ordinary mouse plugged into each radio")
    res = {}
    try:
        res = _paddle_kind(o, "mouse-type paddle", "PLUG THE MOUSE-TYPE PADDLE INTO {N}'S USB",
                           r"Paddle on mouse buttons: /dev/")
        for n in (H.A, H.B):
            r = o.r[n]
            with o.step(f"{n}: an ordinary mouse is no paddle") as st:
                before = len(_log_lines(r, "Paddle on mouse buttons"))
                _owner_done(o, r, f"UNPLUG THE PADDLE FROM {n.upper()} AND PLUG AN ORDINARY MOUSE IN")
                time.sleep(5.0)
                with oa.trainer_on(o, n, f"paddle mouse plain {n}", {"key_speed": 18}) as (r, watch):
                    n0 = len(r.cw)
                    _owner_done(o, r, f"CLICK THE MOUSE'S BUTTONS ON {n.upper()} A FEW TIMES")
                    clicked = " ".join(r.cw[n0:].split())
                after = len(_log_lines(r, "Paddle on mouse buttons"))
                res[n]["plain"] = {"taken": after > before, "decoded": clicked}
                if after > before:
                    raise Refused(f"{n}: the ordinary mouse was taken for a paddle ({_paddle_now(r)!r})")
                if len(oa.squash(clicked)) >= 3:
                    raise Refused(f"{n}: the ordinary mouse's clicks decoded as {clicked!r}")
                st.confirm(f"not taken, its clicks decoded {clicked!r}")
        return True, f"the mouse-type paddle on both, an ordinary mouse refused: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_paddle_usb_midi(o):
    """A USB MIDI paddle (notes 1 dit, 2 dah) on each radio in turn: 'Paddle on /dev/snd/midi...' in the GUI's log,
    TEST decoded with the trainer open"""
    H.owner_gate("hands", "a USB MIDI paddle plugged into each radio and keyed")
    try:
        res = _paddle_kind(o, "MIDI paddle", "PLUG THE USB MIDI PADDLE INTO {N}", r"Paddle on /dev/snd/midi")
        return True, f"the MIDI paddle on both: taken, TEST decoded: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), {}
    finally:
        oa.home_both(o)


def t_paddle_usb_serial(o):
    """A USB serial paddle (CTS dit, DSR dah): Serial port off by default (as found on each radio, said), switched on
    for the test (put back): 'Paddle on /dev/ttyUSB|ttyACM' in the GUI's log, TEST decoded with the trainer open;
    Settings > Keys > PADDLE pictured"""
    H.owner_gate("hands", "a USB serial paddle plugged into each radio and keyed")
    res = {}
    try:
        found = {n: oa.cfg(r, "paddle_serial") for n, r in o.r.items()}
        res = _paddle_kind(o, "serial paddle", "PLUG THE USB SERIAL PADDLE INTO {N}", r"Paddle on /dev/tty(USB|ACM)",
                           extra_cfg={"paddle_serial": 1}, settings_shot=True)
        res["serial_port_found"] = found
        off = all(str(v) == "0" for v in found.values())
        return (True if off else None), f"the serial paddle on both: taken, TEST decoded; Serial port found " \
                                         f"{found} ({'off, the default' if off else 'NOT off: look'}): {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_paddle_usb_iambic(o):
    """A USB paddle (any kind, plugged in) squeezed in Iambic A and B with the trainer open, each radio in turn: C
    squeezed three times decoded in each; K keyed with the dit pressed during the dah and held after it is let go:
    K, not M"""
    H.owner_gate("hands", "a USB paddle squeezed in Iambic A and B at each radio")
    res = {}
    try:
        for n in (H.A, H.B):
            out = res.setdefault(n, {})
            with oa.trainer_on(o, n, f"paddle-usb-iambic {n}", {"key_speed": 16, "key_mode": 1}) as (r, watch):
                for mode, label in ((0, "A"), (1, "B")):
                    with o.step(f"{n}: Iambic {label}: C squeezed, decoded") as st:
                        with oa.cfg_kept(r, {"iambic_mode": mode}):
                            out[label] = _own_text(o, r, f"{n.upper()} IAMBIC {label}: SQUEEZE 'C' THREE TIMES ON THE "
                                                         f"USB PADDLE", r"C.*C")[-40:]
                        st.confirm(out[label])
                with o.step(f"{n}: K with the dit held past the dah: K, not M") as st:
                    out["K"] = _own_text(o, r, f"{n.upper()}: KEY 'K' THREE TIMES (DIT PRESSED IN THE DAH, HELD "
                                               f"AFTER)", r"K.*K")[-40:]
                    st.confirm(out["K"])
        return True, f"Iambic A and B squeezes and K kept K on both: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_paddle_learn_swap(o):
    """Settings > Keys > PADDLE's Learn run by the owner with a USB paddle on each radio in turn: the learned codes
    saved (a paddle_kbd/btn/midi/ser setting changes; put back as found after); pictured; Swap dit and dah on
    (paddle_swap 1): the dit lever's E decodes as T"""
    H.owner_gate("hands", "Settings > Keys > PADDLE's Learn run with a USB paddle at each radio")
    res = {}
    kinds = ("paddle_kbd", "paddle_btn", "paddle_midi", "paddle_ser")
    try:
        for n in (H.A, H.B):
            r, out = o.r[n], res.setdefault(n, {})
            with oa.cfg_kept(r, {}) as was:
                v0 = {k: oa.cfg(r, k) for k in kinds}
                was.update(v0)              # put back as found (cfg_kept's own put-back)
                with o.step(f"{n}: Learn dit and dah run by the owner: the learned codes saved") as st:
                    with _at_radio(o, r):
                        _owner_step(o, f"{n.upper()}: SETTINGS > KEYS > PADDLE > LEARN DIT AND DAH WITH THE USB PADDLE",
                                    lambda: any(oa.cfg(r, k) != v0[k] for k in kinds), HANDS_S, poll=2.0)
                    out["learned"] = {k: oa.cfg(r, k) for k in kinds if oa.cfg(r, k) != v0[k]}
                    out["settings"] = _paddle_settings_shot(o, r, "paddle learn")[:160]
                    st.confirm(str(out["learned"]))
                with oa.trainer_on(o, n, f"paddle-learn-swap {n}", {"key_speed": 18, "key_mode": 1,
                                                                     "paddle_swap": 1}) as (r, watch):
                    with o.step(f"{n}: Swap on: the dit lever keys a dah") as st:
                        out["swapped"] = _own_text(o, r, f"{n.upper()} SWAP ON: TAP THE DIT LEVER 4 TIMES (IT "
                                                         f"SENDS T)", r"TT")[-40:]
                        if "E" * 3 in oa.squash(out["swapped"]):
                            raise Refused(f"{n}: Swap on, the dit lever still decoded {out['swapped']!r}")
                        st.confirm(out["swapped"])
        return True, f"Learn saved the paddles' codes and Swap reversed dit and dah on both: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


SMARTCW_NET = "192.168.7."


def _usb_net(r):
    return oa.ssh(r, "ip -4 addr 2>/dev/null; true", 20)


def t_smartcw_plug(o):
    """SmartCW plugged into each radio in turn: its USB network up (192.168.7.x on the radio, not on the ETHERNET
    card), the default route and DNS still the radio's own; its page through the radio on port 8073 (plain HTTP, its
    HTML); the web configurator's menu names Operating > SmartCW; its serial port never a paddle (no 'Paddle on
    /dev/ttyACM' line for it); Settings > Keys > PADDLE says 'SmartCW (MIDI)'; unplugged after"""
    H.owner_gate("hands", "SmartCW plugged into each radio")
    res = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            route0 = oa.ssh(r, "ip route show default 2>/dev/null; true").strip()
            dns0 = oa.ssh(r, "grep nameserver /etc/resolv.conf 2>/dev/null; true").strip()
            ser0 = len(_log_lines(r, "Paddle on /dev/tty"))
            with o.step(f"{n}: SmartCW plugged in: its USB network up") as st:
                with _at_radio(o, r):
                    _owner_step(o, f"PLUG SMARTCW INTO {n.upper()}'S USB", lambda: SMARTCW_NET in _usb_net(r),
                                HANDS_S, poll=3.0)
                time.sleep(5.0)
                addr = [x.split()[1] for x in _usb_net(r).splitlines() if SMARTCW_NET in x]
                route = oa.ssh(r, "ip route show default 2>/dev/null; true").strip()
                dns = oa.ssh(r, "grep nameserver /etc/resolv.conf 2>/dev/null; true").strip()
                out.update(addr=addr, route_same=route == route0, dns_same=dns == dns0)
                if route != route0 or SMARTCW_NET in route:
                    raise Refused(f"{n}: the default route changed with SmartCW ({route0!r} -> {route!r})")
                if dns != dns0 or SMARTCW_NET in dns:
                    raise Refused(f"{n}: the DNS changed with SmartCW")
                st.confirm(f"{addr}; route and DNS as before")
            with o.step(f"{n}: SmartCW's page through the radio on 8073; the menu's Operating > SmartCW") as st:
                ip = oa._addr(r.host)
                con = http.client.HTTPConnection(ip, 8073, timeout=15)
                try:
                    con.request("GET", "/")
                    resp = con.getresponse()
                    page = resp.read(1 << 16).decode(errors="replace")
                    out["proxy"] = resp.status
                finally:
                    con.close()
                if out["proxy"] != 200 or "<html" not in page.lower():
                    raise Refused(f"{n}: port 8073 answered {out['proxy']} ({page[:80]!r})")
                st_, menu = oa.http(r, "/")
                out["menu"] = "SmartCW" in menu
                if not out["menu"]:
                    raise Refused(f"{n}: the web configurator's menu names no SmartCW while it is plugged in")
                st.confirm("8073 served SmartCW's page; the menu names it")
            with o.step(f"{n}: its serial port no paddle; Settings > Keys > PADDLE: SmartCW (MIDI)") as st:
                ser = _log_lines(r, "Paddle on /dev/tty")
                out["settings"] = _paddle_settings_shot(o, r, "smartcw paddle")[:160]
                if len(ser) > ser0:
                    raise Refused(f"{n}: SmartCW's serial port taken for a paddle ({ser[-1]!r})")
                if not oa.ocr_has(out["settings"], "SmartCW"):
                    raise Refused(f"{n}: Settings > Keys > PADDLE reads no SmartCW ({out['settings'][:100]!r})")
                st.confirm(out["settings"][:80])
            with o.step(f"{n}: SmartCW unplugged: its network gone") as st:
                with _at_radio(o, r):
                    _owner_step(o, f"UNPLUG SMARTCW FROM {n.upper()}", lambda: SMARTCW_NET not in _usb_net(r),
                                HANDS_S, poll=3.0)
                st.confirm("gone")
        return True, f"SmartCW on both: its own network, the radio's route and DNS kept, its page on 8073, the " \
                     f"menu's entry, no serial paddle, named on PADDLE: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_smartcw_keying(o, s, l):
    """SmartCW plugged into s in its keyed mode, the owner sends TEST from SmartCW's own page (14.040 CW on the classic
    screen, 0.1 W): l decodes TEST; in USB the same send keys nothing"""
    H.owner_gate("hands", f"SmartCW on {s} keying from its own page")
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with o.step(f"{s}: SmartCW plugged in (keyed mode)") as st:
            with _at_radio(o, S):
                _owner_step(o, f"PLUG SMARTCW INTO {s.upper()} (KEYED MODE)", lambda: SMARTCW_NET in _usb_net(S),
                            HANDS_S, poll=3.0)
            st.confirm("its network up")
        oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        oc.classic(S)
        with oc.session(o, f"smartcw-keying {s}", [s], F_CW) as watch:
            oc.role(o, s)
            with o.step(f"{s} in CW: TEST sent from SmartCW's page, {l} decodes it") as st:
                L.cw = ""
                with _at_radio(o, S):
                    _owner_step(o, f"SEND 'TEST TEST' FROM SMARTCW'S PAGE (HTTP://{s.upper()}.LOCAL:8073)",
                                lambda: "TEST" in L.cw.upper(), HANDS_S)
                oc.wait_quiet(S, quiet=2.5, limit=40, watch=watch)
                res["cw"] = " ".join(L.cw.split())
                st.confirm(res["cw"])
            with o.step(f"{s} in USB: SmartCW's send keys nothing") as st:
                oc.ensure_alike(o, F_USB, USB, agc=2)
                t0 = time.time()
                v0 = int(S.state.get("vol") or 0)
                with _at_radio(o, S):
                    _owner_step(o, f"{s.upper()} IN USB: SEND 'TEST' FROM SMARTCW'S PAGE AGAIN; THEN TURN VOL ONE "
                                   f"CLICK", lambda: int(S.state.get("vol") or 0) != v0, HANDS_S)
                bench.ensure(S, {"vol": v0})
                res["usb_keyed"] = len(oc.tx_spans(S, t0))
                if res["usb_keyed"]:
                    raise Refused(f"{s} keyed {res['usb_keyed']} time(s) from SmartCW in USB")
                st.confirm("nothing keyed")
        return True, f"SmartCW keyed {s} in CW ({l} decoded {res['cw']!r}), nothing in USB", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cw-beacon-refused, qrss3-freq, qrss3-refusals: MSG > CW's beacon and QRSS3 ----

def t_cw_beacon_refused(o, s, l):
    """MSG > CW's beacon (10 s) on s: started on 27.185 CW (no amateur band): 'No TX on 27.185', nothing keyed; then
    started on 14.040 (0.1 W, its first send on the air), the dial moved to 27.185 in its pause: its next send is
    refused and nothing more goes out. Not here: without data from the base"""
    S = o.r[s]
    res = {}
    mid = None
    m = None
    try:
        H.test_calls(o)
        if str(oa.cfg(S, "tx_outside_bands")) != "0":
            raise Refused(f"{s}: TX outside ham bands is on: nothing tried on 27.185")
        mid, idx, n = oc._cw_msg_add(S, "BCN")
        with oa.cfg_kept(S, {"cw_bcn_until": 0, "cw_bcn_start": -1}):
            with o.step(f"{s} on 27.185 CW: the beacon refused, nothing keyed") as st:
                oc.ensure_alike(o, 27185000, CW, agc=oc.cw_agc(s))
                m = oc.MsgCw(S, idx)
                m.beacon(10)
                t0 = time.time()
                m.tx()
                said = oa.wait_msg(S, t0, r"No TX on 27\.185", 5)
                time.sleep(12.0)            # a beacon's pause and more: nothing
                if oc.tx_spans(S, t0) or S.tx:
                    raise Refused(f"{s} KEYED on 27.185")
                res["cb"] = said
                m.close()
                m = None
                st.confirm(said)
            oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
            with oc.session(o, f"cw-beacon-refused {s}", [s], F_CW) as watch:
                oc.role(o, s)
                with o.step(f"{s}: the beacon on 14.040, moved to 27.185 in its pause: nothing more sent") as st:
                    m = oc.MsgCw(S, idx)
                    m.beacon(10)
                    m.tx()
                    S.wait("its first send", lambda: S.tx or watch.why, 6)
                    S.wait("its pause", lambda: not S.tx or watch.why, 20)
                    time.sleep(1.5)
                    t1 = time.time()
                    with bench.apart({"freq": bench.STEPPED}, f"cw-beacon-refused: {s}'s dial moved to 27.185 in "
                                                              f"the beacon's pause"):
                        o.changing += 1
                        try:
                            bench.ensure(S, {"freq": 27185000})
                            time.sleep(14.0)        # past the next send's time
                            later = oc.tx_spans(S, t1)
                            res["moved"] = {"sends_after": len(later), "said": oa.msgs_since(S, t1)[-2:]}
                        finally:
                            m.close()
                            m = None
                            bench.ensure(S, {"freq": F_CW})
                            o.changing -= 1
                    if res["moved"]["sends_after"]:
                        raise Refused(f"the beacon keyed {s} {res['moved']['sends_after']} time(s) after its dial "
                                      f"moved to 27.185")
                    st.confirm(str(res["moved"]))
        return True, f"the beacon refused on 27.185 ({res['cb']!r}); moved there in its pause it sent nothing more " \
                     f"({res['moved']['said']})", res
    except Refused as e:
        return False, str(e), res
    finally:
        if m is not None:
            m.close()
        if mid is not None:
            oc._cw_msg_del(S, mid)
        oa.home_both(o)


def _qrss_hz(r, band="30m"):
    out = oa.ssh(r, f"sqlite3 -readonly /mnt/params.db \"select val from params where name='cw_qrss_{band}_hz'\"; "
                    f"true").strip()
    return int(out) if out.lstrip("-").isdigit() else None


def _qfreq_label(r):
    k = oa.fkey_of(r, r"^Freq")
    return oa.flat(oa.fkeys(r)[0][int(k[1]) - 1]) if k else ""


def _qfreq_label_hz(lbl):
    """The Hz of the Freq button's 'Freq 10.140050'"""
    m = re.search(r"(\d+\.\d{6})", lbl or "")
    return int(round(float(m.group(1)) * 1e6)) if m else None


def t_qrss3_freq(o):
    """MSG > CW page 3's Freq on each radio in turn (30 m, 10.140 CW): pressed, 'knob mfk 2' moves 30 m's QRSS
    frequency 20 Hz (the button's MHz and the stored cw_qrss_30m_hz), 80 m's untouched; the GUI restarted (planned):
    kept; put back by the MFK after"""
    res = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            m = None
            oc.ensure_alike(o, 10140000, CW, agc=2)
            hz0, hz80 = _qrss_hz(r), _qrss_hz(r, "80m")
            m = oc.MsgCw(r)
            try:
                m.to(3)
                lbl0 = _qfreq_label(r)
                m.key("F4", rest=0.6)
                r.send("knob mfk 2")
                time.sleep(1.0)
                lbl1 = _qfreq_label(r)
                m.key("F4", rest=0.6)       # done: the MFK given back
            finally:
                m.close()
            try:
                with o.step(f"{n}: Freq pressed, the MFK two clicks: 30 m's QRSS frequency +20 Hz") as st:
                    time.sleep(bench.DB_SETTLE_S)
                    hz1, hz80b = _qrss_hz(r), _qrss_hz(r, "80m")
                    if hz0 is None:     # never changed: not stored, the button shows the default (10.140050)
                        hz0 = _qfreq_label_hz(lbl0)
                    out.update(before=(hz0, lbl0), after=(hz1, lbl1), m80=(hz80, hz80b))
                    if hz0 is None or hz1 is None or hz1 - hz0 != 20:
                        raise Refused(f"{n}: cw_qrss_30m_hz {hz0} -> {hz1} after two MFK clicks (+20 wanted; the "
                                      f"button {lbl0!r} -> {lbl1!r})")
                    if hz80 != hz80b:
                        raise Refused(f"{n}: 80 m's QRSS frequency moved too ({hz80} -> {hz80b})")
                    st.confirm(f"{hz0} -> {hz1} ({lbl0!r} -> {lbl1!r}); 80 m kept")
                with o.step(f"{n}: the GUI restarted: 30 m's QRSS frequency kept") as st:
                    oa.gui_restart(o, n, "qrss3-freq: the QRSS frequency kept over a restart")
                    hz2 = _qrss_hz(r)
                    oc.ensure_alike(o, 10140000, CW, agc=2)
                    m = oc.MsgCw(r)
                    try:
                        m.to(3)
                        lbl2 = _qfreq_label(r)
                    finally:
                        m.close()
                    out["restarted"] = (hz2, lbl2)
                    if hz2 != hz1:
                        raise Refused(f"{n}: after the restart cw_qrss_30m_hz {hz2}, {hz1} before")
                    st.confirm(f"{hz2} ({lbl2!r})")
            finally:
                moved = _qrss_hz(r)
                if hz0 is not None and moved is not None and moved != hz0:
                    oc.ensure_alike(o, 10140000, CW, agc=2)
                    m = oc.MsgCw(r)         # put back by the same path: as many clicks the other way
                    try:
                        m.to(3)
                        m.key("F4", rest=0.6)
                        r.send(f"knob mfk {-(moved - hz0) // 10}")
                        time.sleep(1.0)
                        m.key("F4", rest=0.6)
                    finally:
                        m.close()
                    time.sleep(bench.DB_SETTLE_S)
                    if _qrss_hz(r) != hz0:
                        o.st.ev(f"{n}: 30 m's QRSS frequency NOT put back ({_qrss_hz(r)}, {hz0} before)", "bad")
        return True, f"QRSS3's Freq moved 20 Hz by the MFK and kept over a restart on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_qrss3_refusals(o):
    """QRSS3 (MSG > CW page 2) on, a message's TX refused with its words, nothing keyed, each radio in turn: on 20 m
    ('on 30 m or 80 m only'), with LOCK on 10.1400 ('frequency locked'), in split ('split or TX shift on'), with XIT
    100 (the X6100: 'XIT is set'; the X6200's base has none: refused by the remote), in USB (MSG > CW holds the mode:
    the remote's set to USB refused, no TX pressed; 'in CW or CW-R only' if a mode ever got through).
    The Watch on both (a refusal gone missing would key 0.1 W on 30 m). Not here: out of the TX ranges, no base data"""
    res = {}
    try:
        H.test_calls(o)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            mid, idx, _ = oc._cw_msg_add(r, "E")
            try:
                oc.ensure_alike(o, 10140000, CW, agc=2)
                with oc.session(o, f"qrss3-refusals {n}", [n], 10140000) as watch:
                    oc.role(o, n)
                    cases = [("20 m", {"freq": F_CW, "mode": CW}, r"QRSS3: on 30 m or 80 m only"),
                             ("LOCK", {"freq": 10140000, "mode": CW, "lock": 1}, r"QRSS3: frequency locked"),
                             ("split", {"freq": 10140000, "mode": CW, "split": 1}, r"QRSS3: split or TX shift on"),
                             ("USB", {"freq": 10140000, "mode": CW, "then": USB}, r"QRSS3: in CW or CW-R only")]
                    if n == H.A:
                        cases.insert(3, ("XIT", {"freq": 10140000, "mode": CW, "xit": 100}, r"QRSS3: XIT is set"))
                    for name, want, words in cases:
                        with o.step(f"{n}: QRSS3's TX with {name}: refused, nothing keyed") as st:
                            o.changing += 1
                            try:
                                oc.classic(r)
                                bench.ensure(r, {k: v for k, v in want.items() if k in ("freq", "mode")})
                                bench.ensure(o.r[_other(n)], {k: v for k, v in want.items() if k in ("freq", "mode")})
                                if "lock" in want:
                                    r.send("set lock 1")
                                    r.wait("LOCK on", lambda: bool(r.state.get("ulock")), 4)
                                for k in ("split", "xit"):
                                    if k in want:
                                        bench.ensure(r, {k: want[k]})
                            finally:
                                o.changing -= 1
                            m = oc.MsgCw(r, idx)       # MSG opens MSG > CW in CW only: USB comes after it
                            try:
                                m.set_qrss(True)
                                held = None
                                if "then" in want:
                                    # MSG > CW holds the mode (main_screen_lock_mode, as every app's window): a set
                                    # from outside is refused and the state sent again, so QRSS3 never meets USB
                                    # from here (2026-12-05: 'mode 2 not taken'). The words are for a mode changed
                                    # some other way; the lock is what is judged, no TX pressed
                                    t0 = time.time()
                                    r.send(f"set mode {want['then']}")
                                    time.sleep(2.0)
                                    md = int(r.state.get("mode", -1))
                                    if md == want["then"]:
                                        o.changing += 1
                                        try:
                                            bench.ensure(o.r[_other(n)], {"mode": want["then"]})
                                        finally:
                                            o.changing -= 1
                                    else:
                                        held = f"the mode held in CW by MSG > CW (set mode {want['then']}: still {md})"
                                    time.sleep(0.8)
                                    if not oa.fkeys(r)[0][0].replace("\n", " ").startswith("(MSG") or \
                                            ":3" not in oa.fkeys(r)[0][0]:
                                        raise Refused(f"{n}: MSG > CW not open after the mode set to USB "
                                                      f"({[oa.flat(t) for t in oa.fkeys(r)[0]]}): no key pressed")
                                if held:
                                    said, keyed = held, len(oc.tx_spans(r, t0))
                                else:
                                    t0 = time.time()
                                    m.tx()
                                    said = oa.wait_msg(r, t0, words, 5)
                                    time.sleep(2.0)
                                    keyed = len(oc.tx_spans(r, t0))
                            finally:
                                m.close()
                                if "lock" in want:
                                    r.send("set lock 0")
                                for k in ("split", "xit"):
                                    if k in want:
                                        bench.ensure(r, {k: 0})
                            out[name] = said
                            if keyed or watch.why:
                                raise Refused(f"{n}: QRSS3 with {name} KEYED ({keyed} times)")
                            st.confirm(said)
                    if n == H.B:
                        e0 = len(r.errs)
                        r.send("set xit 100")
                        time.sleep(1.0)
                        out["XIT"] = next((e for e in r.errs[e0:] if "xit" in e), "no answer")
                        if int(r.state.get("xit") or 0):
                            bench.ensure(r, {"xit": 0})
                            raise Refused(f"{n}: XIT 100 taken by the X6200 ({out['XIT']!r})")
            finally:
                oc._cw_msg_del(r, mid)
        return True, f"QRSS3 refused with its words on both, nothing keyed: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.send("set lock 0")
                bench.ensure(r, {"split": 0})
            except (Refused, OSError):
                pass
        oa.home_both(o)


# ---- settings-txcal-swr-protection, ext-tune-swr-protection-window: a mismatched load (the owner's) ----

def t_swr_load(o, n):
    """A mismatched load on n's jack in place of the cable (the owner's; the cable put back after), SWR protection
    2.0: a PTT in CW at 0.1 W stops within a second ('TX stopped: SWR x.x'), the next PTT keys again (nothing locked);
    TUNE (0.1 W) goes on into the same load with its SWR high (seen in its first 0.8 s, then stopped by the test: the
    bench's Watch stops any over at SWR 2 after 1 s). Not here: Winlink's 5 minutes, an ATU tune"""
    H.owner_gate("hands", f"a mismatched load on {n}'s antenna jack in place of the cable")
    r = o.r[n]
    res = {}
    swapped = False
    try:
        oc.ensure_alike(o, F_CW, CW, agc=2)
        oc.classic(r)
        with o.step(f"{n}: the owner puts a mismatched load on its jack") as st:
            _owner_done(o, r, f"PUT A MISMATCHED LOAD (OPEN OR 3:1) ON {n.upper()}'S ANTENNA JACK")
            swapped = True
            st.confirm("done")
        with oa.cfg_kept(r, {"swr_protect": 20, "tune_pwr": H.W}):
            bench.radio_tx_gate(r, o.c, H.W)
            oc.role(o, n)
            watch = bench.Watch([r], o.c, w=H.W, label=f"swr-load {n}")
            try:
                bench.tx_log({"who": n, "f": F_CW, "w": H.W, "what": "orch: swr-load (a mismatched load)"})
                for k in (1, 2):
                    with o.step(f"{n}: PTT {k} into the load: 'TX stopped: SWR' within a second") as st:
                        t0 = time.time()
                        hold = o.hold()
                        r.send(f"key PTT 1 {hold}")
                        said = None
                        try:
                            r.wait("on the air", lambda: r.tx, 3)
                            said = oa.wait_msg(r, t0, r"TX stopped: SWR", 2.0)
                            r.wait("off the air", lambda: not r.tx, 1.5)
                        finally:
                            r.send("key PTT 0")
                        fr = oc.t_frames(r, t0)
                        res[f"ptt{k}"] = {"said": said, "swr": [round(x[2], 1) for x in fr][:8],
                                          "on_s": [round((b or time.time()) - a, 2) for a, b in oc.tx_spans(r, t0)]}
                        st.confirm(str(res[f"ptt{k}"]))
                        time.sleep(1.5)
                with o.step(f"{n}: TUNE 0.1 W into the load: on with a high SWR in its first 0.8 s") as st:
                    t1 = time.time()
                    hold = o.hold()
                    r.send(f"tune 1 {hold}")
                    try:
                        r.wait("TUNE on the air", lambda: r.tx, 3)
                        time.sleep(0.8)
                        on = bool(r.state.get("tune")) and r.tx
                    finally:
                        r.send("tune 0")
                    fr = oc.t_frames(r, t1)
                    res["tune"] = {"on_at_0_8_s": on, "swr": [round(x[2], 1) for x in fr][:8]}
                    if not on or not any(x[2] > 2.0 for x in fr):
                        raise Refused(f"{n}: TUNE into the load: on at 0.8 s {on}, SWR {res['tune']['swr']}")
                    st.confirm(str(res["tune"]))
            finally:
                watch.close()
                r.stop()
                o.roles = {H.A: "RX", H.B: "RX"}
        bad = [k for k in ("ptt1", "ptt2") if not res[k]["said"]]
        if bad:
            return False, f"{n}: no 'TX stopped: SWR' for {bad}: {res}", res
        return True, f"{n}: both PTTs stopped by the SWR protection ({res['ptt1']['said']!r}), nothing locked; TUNE " \
                     f"stood aside ({res['tune']['swr']})", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if swapped:
            try:
                _owner_done(o, r, f"PUT THE CABLE BACK ON {n.upper()}'S ANTENNA JACK")
            except Refused as e:
                o.st.ev(f"{n}: the owner's cable back not seen: {e}", "bad")
        oa.home_both(o)


# ---- settings-txcal-x6200-att-supply-battery: the X6200's attenuator figure on battery ----

def t_smeter_att_supply(o):
    """The X6200 on 14.200 USB with ATT on (its band's figures smeter_att and smeter_att_bat read), its 'm' reading
    recorded while the owner pulls the supply and puts it back: the reading's step at the pull (the attenuator deeper on
    battery) comes back within about 5 s as the battery figure is taken, and again at the plug. LOOK: the trace and the
    figures. Not here: older single values migrated"""
    H.owner_gate("hands", "the X6200's DC supply pulled and put back")
    n = H.B
    r = o.r[n]
    res = {}
    try:
        oc.ensure_alike(o, F_USB, USB, agc=2)
        with bench.apart({"att": bench.STEPPED}, "smeter-att-supply: the X6200's ATT on for its meter's figures"):
            o.changing += 1
            try:
                bench.ensure(r, {"att": 1})
            finally:
                o.changing -= 1
            res["figures"] = {"supply": oa.cfg(r, "smeter_att"), "battery": oa.cfg(r, "smeter_att_bat")}
            t0 = time.time()
            with o.step(f"{n}: the supply pulled, then put back, the 'm' reading recorded") as st:
                _owner_done(o, r, "PULL THE X6200'S DC SUPPLY, WAIT 15 S, PUT IT BACK, WAIT 15 S")
                t1 = time.time()
                vals = [(at, float(x[2:])) for at, x in list(r.lines) if t0 <= at <= t1 and x.startswith("m ")]
                res["n"] = len(vals)
                steps = []
                for i in range(5, len(vals) - 5):
                    a = sum(v for _, v in vals[i - 5:i]) / 5
                    b = sum(v for _, v in vals[i:i + 5]) / 5
                    if abs(b - a) > 5:
                        steps.append((round(vals[i][0] - t0, 1), round(b - a, 1)))
                res["steps"] = steps[:20]
                st.confirm(f"{len(vals)} readings, steps {steps[:6]}")
            o.changing += 1
            try:
                bench.ensure(r, {"att": 0})
            finally:
                o.changing -= 1
        return None, f"X6200 ATT figures {res['figures']}; the 'm' reading's steps over the pull and the plug " \
                     f"(s, dB): {res['steps']}: a step and its return within ~5 s each wanted (look)", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- tx-settings-follow-base, tx-x6100-test-base: Settings as the base has it ----

CAP = {"iq_off": 1 << 4, "band_gain": 1 << 5, "codec": 1 << 6, "cessb": 1 << 7, "comp_shape": 1 << 9,
       "tx_filter": 1 << 10, "fm_emp": 1 << 11, "test_base": 1 << 19, "iq_bal": 1 << 20}


def _base_ver(r):
    """The base's version as the GUI read it at its last start (/mnt/app_logs/start_trace.txt 'base: version ...'):
    .1 first, as the file turns over past 64 KB at any GUI line, a start's first lines in .1 then (the X6100's 08:47
    start of 12-04 began its start_trace.txt at 'services: WiFi set up')"""
    out = oa.ssh(r, "cat /mnt/app_logs/start_trace.1.txt /mnt/app_logs/start_trace.txt 2>/dev/null | "
                    "grep 'base: version' | tail -1; true").strip()
    m = re.search(r"base: version (.*)$", out)
    return m.group(1).strip() if m else ""


def _settings_tab(o, r, tab, label, walks=6):
    """Settings' tab on r, the MFK walking down its cards: their text (pictures kept)"""
    names = ("Settings",)
    oa.press_label(r, rf"^{tab}", names, rest=1.2)
    txt = ""
    for k in range(walks):
        q = oa.shot(o, r, f"{label} {k}")
        txt += "\n" + oa.ocr(q, box=(160, 120, 795, 420), psm=6, scale=2)
        oa.turn(r, "mfk", 3, names, rest=0.8)
    return " ".join(txt.split())


def t_tx_settings_base(o):
    """Settings on each radio, TX Cal, Audio and Info read off the screen (the MFK walking their cards): the rows its
    base takes are there and those it lacks are not, by its radio_caps (IQ offsets, IQ balance, codec gain, CESSB;
    the TX AUDIO card: compressor and makeup, TX filter, FM emphasis); the X6200 shows no IQ offsets and no CESSB, the
    X6100 on Xiegu's V1.1.9 IQ offsets but no codec gain and no CESSB; Info's Baseband reads the base's version as the
    GUI's start trace has it"""
    res = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            caps = int(oa.cfg(r, "radio_caps") or 0)
            ver = _base_ver(r)
            out["caps"], out["base"] = caps, ver
            r.take_control()
            r.send("open 104")
            r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
            try:
                with o.step(f"{n}: TX Cal and Audio: the rows of what its base takes, none of what it lacks") as st:
                    txcal = _settings_tab(o, r, "TX Cal", "settings txcal")
                    audio = _settings_tab(o, r, "Audio", "settings audio", walks=8)
                    want = {"IQ offsets": (txcal, caps & CAP["iq_off"]), "IQ balance": (txcal, caps & CAP["iq_bal"]),
                            "Codec gain": (txcal, caps & CAP["codec"]), "CESSB": (txcal, caps & CAP["cessb"]),
                            "TX AUDIO": (audio, caps & (CAP["comp_shape"] | CAP["tx_filter"] | CAP["fm_emp"])),
                            "Compressor, makeup": (audio, caps & CAP["comp_shape"]),
                            "FM pre/de-emphasis": (audio, caps & CAP["fm_emp"])}
                    wrong = []
                    for row, (txt, has) in want.items():
                        seen = oa.ocr_has(txt, row)
                        if bool(has) != seen:
                            wrong.append(f"{row} {'missing' if has else 'shown'}")
                    if n == H.B and (caps & (CAP["iq_off"] | CAP["cessb"])):
                        wrong.append("the X6200's caps name IQ offsets or CESSB")
                    if n == H.A and "V1.1.9" in ver and "test" not in ver.lower() and \
                            (not caps & CAP["iq_off"] or caps & (CAP["codec"] | CAP["cessb"])):
                        wrong.append("the factory X6100's caps: IQ offsets without codec gain and CESSB wanted")
                    out["rows"] = {k: oa.ocr_has(v[0], k) for k, v in want.items()}
                    if wrong:
                        raise Refused(f"{n} (caps {caps:#x}, base {ver!r}): {wrong}")
                    st.confirm(str(out["rows"]))
                with o.step(f"{n}: Info's Baseband reads {ver!r}") as st:
                    info = _settings_tab(o, r, "Info", "settings info", walks=2)
                    key = ver.split()[0] if ver else ""          # "V1.1.9", "1.0.8"
                    out["info"] = info[:160]
                    # the font's look-alikes, anchored on the row's name: the X6200's 1.0.8 read '1.4.5' (12-04)
                    if not ver or not oa.ocr_has(info, "Baseband") or not (
                            oa.ocr_has(info, key) or oa.ocr_alike(info, f"Baseband {key.lstrip('Vv')}")):
                        raise Refused(f"{n}: Info reads no Baseband {key!r} ({info[:140]!r})")
                    st.confirm(key)
            finally:
                r.send("close")
        return True, f"Settings follow each base's caps on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_tx_test_base(o):
    """The X6100's test base (V1.1.9 tx1a2-test, the owner's to write): recognised (radio_caps' test-base bit, the
    version string), Info reads 'tx1a2-test' and 'TEST ONLY'; at each start the compressor and CESSB off and the TX
    filter 300-3000 Hz (CESSB on and the filter 200-2800 set, the GUI restarted: back to off and 300-3000; the start
    trace says so). Not here: the settings resent after a base reset"""
    n = H.A
    r = o.r[n]
    caps = int(oa.cfg(r, "radio_caps") or 0)
    ver = _base_ver(r)
    if not caps & CAP["test_base"] or "test" not in ver.lower():
        raise Refused(f"needs the owner's word: the X6100 test base written to the X6100's base (it runs {ver!r})")
    res = {"base": ver}
    try:
        with o.step(f"{n}: Info: 'tx1a2-test' and 'TEST ONLY'") as st:
            r.take_control()
            r.send("open 104")
            r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
            try:
                info = _settings_tab(o, r, "Info", "test base info", walks=2)
            finally:
                r.send("close")
            res["info"] = info[:160]
            if not oa.ocr_has(info, "tx1a2-test") or not oa.ocr_has(info, "TEST ONLY"):
                raise Refused(f"{n}: Info reads {info[:140]!r}: tx1a2-test and TEST ONLY wanted")
            st.confirm("tx1a2-test, TEST ONLY")
        with o.step(f"{n}: CESSB on and the TX filter 200-2800, the GUI restarted: off and 300-3000 again") as st:
            bench.cfg_set(r, "cessb_on", 1)
            bench.cfg_set(r, "tx_filter_low", 200)
            bench.cfg_set(r, "tx_filter_high", 2800)
            time.sleep(bench.DB_SETTLE_S)
            oa.gui_restart(o, n, "the test base's settings at start")
            got = {k: oa.cfg(r, k) for k in ("comp", "cessb_on", "tx_filter_low", "tx_filter_high")}
            trace = oa.ssh(r, "grep 'TEST ONLY base' /mnt/app_logs/start_trace.txt | tail -1; true").strip()
            res.update(after=got, trace=trace[-120:])
            if str(got["cessb_on"]) != "0" or str(got["tx_filter_low"]) != "300" or \
                    str(got["tx_filter_high"]) != "3000" or not trace:
                raise Refused(f"{n}: after the restart {got}, the start trace {trace[-100:]!r}")
            st.confirm(str(got))
        return True, f"the X6100's test base recognised ({ver!r}), its start settings applied: {res['after']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- tx-wr12-inhibit: the WR12 receiving holds every TX ----

def _wr12_plugged(r):
    out = oa.ssh(r, "for d in /sys/bus/usb/devices/*; do [ \"$(cat $d/idVendor 2>/dev/null)\" = 0483 ] && "
                    "[ \"$(cat $d/idProduct 2>/dev/null)\" = 5740 ] && echo WR12; done; true")
    return "WR12" in out


def t_tx_wr12(o):
    """The X6200 with its WR12 (WR12 on HOST on) receiving on 145.000 NFM, split with VFO B on 7.100 MHz, the Sentry's
    hold on (a refusal gone missing would still send nothing): the remote's PTT refused naming the WR12, no 't' frames,
    nothing keyed; TUNE refused the same. The X6100 waits on 14.200 (declared apart). Not here: the apps, CW, the
    tuner, the 3 s unplugged"""
    n = H.B
    r = o.r[n]
    if not _wr12_plugged(r):
        raise Refused("needs the owner's word: the WR12 on the X6200's HOST port")
    res = {}
    try:
        oa.page_both(o, "A")
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "split": bench.STEPPED, "vfo": bench.STEPPED},
                         "tx-wr12-inhibit: the X6200 on 145.000 NFM through its WR12, VFO B on 7.100, the X6100 on "
                         "14.200 USB"):
            with oa.cfg_kept(r, {"wr12": 1}):
                o.changing += 1
                try:
                    bench.ensure(o.r[H.A], {"freq": F_USB, "mode": USB})
                    bench.ensure(r, {"freq": 145000000, "mode": 7})
                    r.send("set vfo")
                    time.sleep(1.0)
                    bench.ensure(r, {"freq": 7100000})
                    r.send("set vfo")
                    time.sleep(1.0)
                    bench.ensure(r, {"split": 1})
                finally:
                    o.changing -= 1
                with o.step(f"{n} receiving through the WR12, split to 7.100: PTT and TUNE refused for the WR12") as st:
                    time.sleep(3.0)
                    if r.state.get("rxo") != 1:
                        raise Refused(f"{n}: the Sentry's receive-only hold is off: nothing pressed")
                    e0, t0 = len(r.errs), time.time()
                    r.send(f"key PTT 1 {o.hold()}")
                    r.send(f"tune 1 {o.hold()}")
                    time.sleep(2.0)
                    r.send("key PTT 0")
                    r.send("tune 0")
                    errs = list(r.errs[e0:])
                    res.update(errs=errs, keyed=len(oc.tx_spans(r, t0)), frames=len(oc.t_frames(r, t0)))
                    ptt = [e for e in errs if e.startswith("ptt") and "WR12" in e]
                    tune = [e for e in errs if e.startswith("tune") and "WR12" in e]
                    if res["keyed"] or res["frames"]:
                        raise Refused(f"{n} keyed ({res['keyed']} overs, {res['frames']} 't' frames) with the WR12 "
                                      f"receiving")
                    if not ptt or not tune:
                        raise Refused(f"{n}: the refusals {errs}: the PTT's and TUNE's naming the WR12 wanted")
                    st.confirm(f"{ptt[0]!r}; {tune[0]!r}")
                o.changing += 1
                try:
                    bench.ensure(r, {"split": 0})
                    bench.ensure(r, {"freq": F_USB, "mode": USB})
                finally:
                    o.changing -= 1
        return True, f"the X6200's WR12 receiving held its PTT and TUNE: {res['errs']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            bench.ensure(r, {"split": 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- tx-sdr-transmitter-table: the SDR transmitters' own table, the daemon's and G WALKIE's ----

SDR_DRIVE = r'''
import socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
for i in range(50):
    try:
        s.connect("\0" + sys.argv[1])
        break
    except OSError:
        time.sleep(0.2)
s.settimeout(0.2)
def read(secs):
    out, end = [], time.time() + secs
    while time.time() < end:
        try:
            m = s.recv(70000)
        except socket.timeout:
            continue
        if m.startswith(b"RTX"):
            out.append(m.decode(errors="replace"))
    return out
read(1.0)
for hz in (151000000, 146520000, 433000000, 222000000):
    s.send(b"t %d 10 0\n" % hz)
    print(hz, repr(read(3.5)))
'''


def t_sdr_tx_daemon(o):
    """On each radio the SDR daemon's own TX table with nothing on the air: a test daemon beside the radio's own, its
    transmitter a file (x6x00-rtlspec -T /tmp/bench_sdrtx.iq, tools/rtlspec/tx_check.py's way): 151.000 refused (RTX
    NO), 146.520 (2 m) keyed into the file (RTX ON, ended by itself with no audio), 433.000 (70 cm) keyed, 222.000
    (1.25 m) keyed; the test daemon stopped and its files removed after"""
    res = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            if not oa.ssh(r, "command -v x6x00-rtlspec; true").strip():
                raise Refused(f"{n}: no x6x00-rtlspec on the radio")
            with o.step(f"{n}: the test daemon's TX table: 151.000 refused, 2 m, 70 cm and 1.25 m keyed into the "
                        f"file") as st:
                pid = oa.ssh(r, "nohup x6x00-rtlspec -F -S bench-sdrtx -T /tmp/bench_sdrtx.iq >/dev/null "
                                "2>/tmp/bench_sdrtx.log & echo $!").strip()
                try:
                    said = bench.ssh(r.host, "python3 - bench-sdrtx", timeout=60, input=SDR_DRIVE)
                finally:
                    oa.ssh(r, f"kill {pid} 2>/dev/null; sleep 1; kill -9 {pid} 2>/dev/null; "
                              f"rm -f /tmp/bench_sdrtx.iq /tmp/bench_sdrtx.log; true")
                got = {}
                for line in said.splitlines():
                    hz, _, rest = line.partition(" ")
                    if hz.isdigit():
                        got[int(hz)] = rest
                out.update({str(k): v[:120] for k, v in got.items()})
                bad = []
                if "RTX NO" not in got.get(151000000, "") or "RTX ON" in got.get(151000000, ""):
                    bad.append(f"151.000: {got.get(151000000)!r}")
                for hz in (146520000, 433000000, 222000000):
                    if "RTX ON" not in got.get(hz, ""):
                        bad.append(f"{hz / 1e6:.3f}: {got.get(hz)!r}")
                if bad:
                    raise Refused(f"{n}: the daemon's table: {bad}")
                st.confirm(str({k: v[:40] for k, v in got.items()}))
        return True, f"the SDR daemon's own table on both: 151.000 refused, 2 m, 1.25 m and 70 cm keyed (into a " \
                     f"file): {res}", res
    except Refused as e:
        return False, str(e), res


def t_sdr_tx_gui(o):
    """G WALKIE's SDR channels on a radio with a transmitting SDR (a HackRF or bladeRF on its HOST port: the owner's),
    nothing keyed: 146.520 offered to send (gno empty), 151.000 refused as no amateur band, 146.520 with TX ranges
    South Korea refused as outside the TX ranges (put back after)"""
    res = {}
    sdr_tx = []
    try:
        oa.page_both(o, "G")
        for n, r in _both(o):
            r.send("set gsdr 146520000")
            try:
                r.wait("G on 146.520", lambda: r.state.get("ghz") == 146520000, 8)
            except Refused:
                continue
            if "ONLY RECEIVES" not in (r.state.get("gno") or "") and r.state.get("sdr"):
                sdr_tx.append(n)
            r.send("set gsdr 0")
        if not sdr_tx:
            raise Refused("needs the owner's word: a HackRF or bladeRF on a radio's HOST port (G's SDR there only "
                          "receives, or there is none)")
        for n in sdr_tx:
            r, out = o.r[n], res.setdefault(n, {})
            try:
                for name, hz, kr, want in (("146.520", 146520000, 0, ""), ("151.000", 151000000, 0, "NOT AN AMATEUR"),
                                           ("146.520 KR", 146520000, 1, "OUTSIDE THE TX RANGES")):
                    with o.step(f"{n}: G on {name}: {want or 'it may send'}") as st:
                        with oa.cfg_kept(r, {"tx_ranges": kr}):
                            r.send(f"set gsdr {hz}")
                            r.wait(f"G on {name}", lambda: r.state.get("ghz") == hz, 8)
                            time.sleep(1.0)
                            gno = r.state.get("gno") or ""
                        out[name] = gno
                        if (want and want not in gno) or (not want and gno):
                            raise Refused(f"{n}: G on {name} says {gno!r} ({want or 'nothing'} wanted)")
                        if r.state.get("tx") or r.state.get("garm"):
                            raise Refused(f"{n}: something armed or keyed on G")
                        st.confirm(repr(gno))
            finally:
                r.send("set gsdr 0")
        return True, f"G's SDR table: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- tx-simplex-repeaters-ham-only: Zello's link keys only in the amateur bands ----

def t_tx_net_links(o, s, l):
    """Zello's link on s (the owner's account and channel, To RF on: put back after) and the owner talking on the
    channel from a phone: on 27.185 nothing keys ('Link: amateur bands only'); on 28.400 USB (0.1 W, the cable) the
    channel's audio keys s and l hears it. The host tests tools/zello and tools/svx (the link's rules) pass too. Not
    here: RF to the network outside the bands"""
    H.owner_gate("internet", f"Zello's link on {s} with the owner's account")
    H.owner_gate("hands", "the owner talking on the Zello channel from a phone")
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with o.step("the link's host tests (tools/zello, tools/svx)") as st:
            for d in ("zello", "svx"):
                try:
                    res[f"host_{d}"] = oa.host_test(d, timeout=300)[-120:]
                finally:
                    subprocess.run(["make", "-s", "-C", os.path.join(HERE, "..", d), "clean"], capture_output=True,
                                   timeout=60)
            st.confirm("both passed")
        oc.ensure_alike(o, 27185000, USB, agc=2)
        _app_on(o, s, 202, "Zello", 27185000, USB)
        with oa.cfg_kept(S, {"zello_to_rf": 1}):
            with o.step(f"{s} on 27.185 with To RF on: the channel's audio keys nothing") as st:
                t0 = time.time()
                with _at_radio(o, S):
                    _owner_step(o, "TALK ON THE ZELLO CHANNEL NOW (10 S)",
                                lambda: any("amateur bands only" in m for m in oa.msgs_since(S, t0)), HANDS_S)
                time.sleep(5.0)
                if oc.tx_spans(S, t0):
                    raise Refused(f"{s} KEYED on 27.185 for the network's audio")
                res["cb"] = [m for m in oa.msgs_since(S, t0) if "amateur" in m][:1]
                st.confirm(str(res["cb"]))
            oc.ensure_alike(o, 28400000, USB, agc=2)       # both alike as the Watch compares them, PWR 0.1 W
            with oc.session(o, f"tx-net-links {s}", [s], 28400000) as watch:
                oc.role(o, s)
                with o.step(f"{s} on 28.400: the channel's audio keys it, {l} hears it") as st:
                    t1 = time.time()
                    with _at_radio(o, S):
                        _owner_step(o, "TALK ON THE ZELLO CHANNEL AGAIN (5 S)", lambda: S.tx or bool(watch.why),
                                    HANDS_S, poll=0.1)
                    oc.wait_quiet(S, quiet=3.0, limit=60, watch=watch)
                    m = oc.meters(L, t1, time.time())
                    res["10m"] = {"keyed": len(oc.tx_spans(S, t1)), "l_meter_max": max(m) if m else None}
                    st.confirm(str(res["10m"]))
        return True, f"Zello's link keyed {s} on 28.400 ({res['10m']}), nothing on 27.185 ({res['cb']})", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- tx-base-hold-outside: the base held at 0 W for what it keys itself outside the bands ----

def t_tx_base_hold(o, n):
    """n on 27.185 USB (outside the amateur bands) on the classic screen, the other radio listening there; the owner
    keys n's hand mic PTT: n says '0 W on 27.185', its TX meters read 0.0 W and the listener's S-meter stays at its
    quiet; VOX and KEY Train read as before in Settings; back on 14.200 the hold goes (the PWR there as set)"""
    # beyond the kind's word (the lead, 2026-11-28): this test's own risk needs the owner's own file
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_cb_hold")):
        raise Refused("needs the owner's word: a radio's hand mic keyed on 27.185 MHz (CB), outside the amateur bands, trusting the GUI's 0 W hold (owner_ok_cb_hold not there)")
    H.owner_gate("hands", f"{n}'s hand mic PTT pressed on 27.185 MHz (the 0 W hold)")
    r, L = o.r[n], o.r[_other(n)]
    res = {}
    try:
        oc.ensure_alike(o, 27185000, USB, agc=2)
        oc.classic(r)
        v0 = {k: oa.cfg(r, k) for k in ("vox_en", "key_train")}
        quiet = oc.meters(L, time.time() - 3, time.time())
        oc.role(o, n)
        # the bench keys nothing here (27.185 is no amateur band): the owner's PTT is the base's own; a Watch on both
        # all the same, its stops and readings logged
        watch = bench.Watch([r, L], o.c, listener=L, w=H.W, label=f"tx-base-hold {n} (the owner's PTT on 27.185)")
        watch.shots_on_tx = False
        try:
            with o.step(f"{n} on 27.185: the owner keys the hand mic PTT: '0 W on 27.185', 0.0 W") as st:
                t0 = time.time()
                with _at_radio(o, r):
                    _owner_step(o, f"{n.upper()} ON 27.185: PRESS THE HAND MIC PTT FOR 2 S, THEN LET GO",
                                lambda: bool(oc.tx_spans(r, t0)) and not r.tx, HANDS_S, poll=0.2)
                time.sleep(1.0)
                fr = oc.t_frames(r, t0)
                m = oc.meters(L, t0, time.time())
                said = [x for x in oa.msgs_since(r, t0) if "0 W" in x]
                res.update(said=said[:2], w=[round(x[1], 2) for x in fr][:10], l_quiet=max(quiet or [-200]),
                           l_max=max(m or [-200]))
                if any(x[1] > 0.05 for x in fr):
                    raise Refused(f"{n} put {max(x[1] for x in fr)} W out on 27.185")
                if res["l_max"] > max(res["l_quiet"], -125) + 10:
                    raise Refused(f"{_other(n)} heard {res['l_max']} dBm on 27.185 (quiet {res['l_quiet']})")
                if not said:
                    raise Refused(f"{n} said no '0 W on 27.185' ({oa.msgs_since(r, t0)[-3:]})")
                st.confirm(str(res))
        finally:
            watch.close()
            o.roles = {H.A: "RX", H.B: "RX"}
        if watch.why:
            raise Refused(f"the watch stopped it: {watch.why}")
        with o.step(f"{n}: VOX and KEY Train as before; on 14.200 the PWR as set") as st:
            v1 = {k: oa.cfg(r, k) for k in ("vox_en", "key_train")}
            oc.ensure_alike(o, F_USB, USB, agc=2)
            res.update(settings=(v0, v1), pwr=r.pwr())
            if v0 != v1:
                raise Refused(f"{n}: the settings moved with the hold: {v0} -> {v1}")
            st.confirm(f"{v1}, PWR {r.pwr()} W")
        return True, f"{n}'s hand mic on 27.185: {res['said']}, {max(res['w'] or [0])} W, the listener quiet; the " \
                     f"settings kept", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- tx-x6200-band-table-cw-trainer: the X6200's table open for the trainer outside the bands ----

F_OUT = 8000000     # tx-trainer-table: outside the amateur and the broadcast bands
F_RX_ONLY = 112000000   # and receive only, between the FM band's and the airband's entries (100 MHz: the FM
                        # band's, WFM)


def _mode_there(o, r, hz, mode=None):
    """r's dial to hz: the mode its band memory gave there; mode set there when given (the memory keeps it)"""
    o.changing += 1
    try:
        r.send(f"set freq {hz}")
        r.wait(f"{hz / 1e6:.3f} MHz", lambda: int(r.state.get("freq") or 0) == hz, 6)
        time.sleep(1.0)
        was = int(r.state.get("mode", -1))
        if mode is not None and was != mode:
            bench.ensure(r, {"mode": mode})
        return was
    finally:
        o.changing -= 1


def t_tx_trainer_table(o):
    """The X6200's CW Trainer open (14.040 first, the bench's gates): the dial to 8.000 MHz (outside the bands, a
    frequency it can transmit on): no new 'shut' line in /mnt/base_i2c.log (the table stays open for the sidetone); to
    112.000 MHz (receive only): a 'shut' line, and Start refused ('No TX'), nothing keyed. A dial moved to another band
    brings that band's own mode from its memory, and the trainer ends when the mode leaves CW (9.500 brought AM, 8.000
    USB, 2026-12-05): CW set at both first, without the trainer, each memory's mode put back after. Not here: the
    trainer's sidetone keyed at 8 MHz (the bench keys nothing outside the amateur bands, not even at 0 W)"""
    n = H.B
    res = {}
    was = {}
    r = o.r[n]
    try:
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "tx-trainer-table: the X6200's band memories at 8.000 and 112.000 set to CW"):
            with o.step(f"{n}: CW in the band memory at 8.000 and 112.000 MHz (their modes kept)") as st:
                for hz in (F_OUT, F_RX_ONLY):
                    was[hz] = _mode_there(o, r, hz, CW)
                    if int(r.state.get("mode", -1)) != CW:
                        raise Refused(f"{n}: CW not taken at {hz / 1e6:.3f} MHz (mode {r.state.get('mode')})")
                res["modes_before"] = {f"{k / 1e6:.3f}": v for k, v in was.items()}
                o.changing += 1
                try:
                    bench.ensure(r, {"freq": F_CW, "mode": CW})
                finally:
                    o.changing -= 1
                st.confirm(str(res["modes_before"]))
        with oa.trainer_on(o, n, f"tx-trainer-table {n}", {}) as (r, watch):
            n0 = int(oa.ssh(r, f"wc -l < {BASE_LOG} 2>/dev/null || echo 0").strip() or 0)
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "tx-trainer-table: the X6200's dial outside the bands under its trainer, the X6100 on "
                             "14.040"):
                with o.step(f"{n} on 8.000 MHz with the trainer open: no 'shut' line") as st:
                    o.changing += 1
                    try:
                        r.send(f"set freq {F_OUT}")
                        r.wait("8.000 MHz", lambda: int(r.state.get("freq") or 0) == F_OUT, 6)
                    finally:
                        o.changing -= 1
                    time.sleep(4.0)
                    new = oa.ssh(r, f"tail -n +{n0 + 1} {BASE_LOG} 2>/dev/null; true")
                    res["8.0"] = [x for x in new.splitlines() if "open TX" in x][-3:]
                    if oa.win(r) != "CW Trainer":
                        raise Refused(f"{n}: the trainer closed on 8.000 ({oa.win(r)!r}, mode {r.state.get('mode')})")
                    if any("shut" in x for x in res["8.0"]):
                        raise Refused(f"{n}: the base's table shut on 8.000 with the trainer open: {res['8.0']}")
                    st.confirm(str(res["8.0"]) or "no 'open TX' line")
                with o.step(f"{n} on 112.000 MHz: a 'shut' line; Start refused, nothing keyed") as st:
                    n1 = int(oa.ssh(r, f"wc -l < {BASE_LOG} 2>/dev/null || echo 0").strip() or 0)
                    o.changing += 1
                    try:
                        r.send(f"set freq {F_RX_ONLY}")
                        r.wait("112.000 MHz", lambda: int(r.state.get("freq") or 0) == F_RX_ONLY, 6)
                    finally:
                        o.changing -= 1
                    time.sleep(4.0)
                    if oa.win(r) != "CW Trainer":
                        raise Refused(f"{n}: on 112.000 MHz the trainer gave way to {oa.win(r) or 'the Sentry'!r}")
                    new = oa.ssh(r, f"tail -n +{n1 + 1} {BASE_LOG} 2>/dev/null; true")
                    res["100"] = [x for x in new.splitlines() if "open TX" in x][-3:]
                    t0 = time.time()
                    k = oa._to_label(r, r"^Start", oa.CWT_NAMES)
                    oa.press(r, k, oa.CWT_NAMES, rest=0.3)
                    said = oa.wait_msg(r, t0, r"No TX", 6)
                    time.sleep(2.0)
                    keyed = len(oc.tx_spans(r, t0))
                    res["start"] = said
                    if keyed:
                        raise Refused(f"{n} KEYED on 112.000 MHz")
                    if not any("shut" in x for x in res["100"]):
                        raise Refused(f"{n}: no 'shut' line on 112.000 MHz ({res['100']})")
                    st.confirm(f"{res['100'][-1:]}; {said!r}")
                o.changing += 1
                try:
                    bench.ensure(r, {"freq": F_CW, "mode": CW})
                finally:
                    o.changing -= 1
        return True, f"the X6200's table open under its trainer on 8.000, shut on 112.000 where Start said " \
                     f"{res['start']!r}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if was:
            try:
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "tx-trainer-table: the X6200's band memories put back"):
                    for hz, m in was.items():
                        _mode_there(o, r, hz, m)
            except Refused as e:
                o.st.ev(f"{n}: a band memory's mode not put back: {e}", "bad")
        oa.home_both(o)


# ---- tx-birdie-cal-hold: Birdie Cal holds the base for its run ----

BIRDIE_FILE = "/mnt/birdies.txt"


def _vfo_b(r):
    """VFO B's frequency: the VFO toggled, read, toggled back (inside a declared difference)"""
    r.send("set vfo")
    r.wait("VFO B", lambda: int(r.state.get("vfo") or 0) == 1, 4)
    time.sleep(0.6)
    f = int(r.state.get("freq") or 0)
    r.send("set vfo")
    r.wait("VFO A", lambda: int(r.state.get("vfo") or 0) == 0, 4)
    time.sleep(0.6)
    return f


def t_birdie_hold(o):
    """Birdie Cal's scan on both at once (their dials declared apart while it steps the bands): no 't' frame and
    nothing keyed through it; the X6200's base log shuts its TX table as it starts and opens it as it ends; both VFOs
    of each radio back where they were. At a zoom over x1 (the bench's x8) the scan looks at x1, the spectrum's frames
    wider through it, the zoom's width again after: some 3 minutes, not 20 (12-07: x8 scanned past 900 s, x1 155 s on
    12-04). The birdie list put back after (its file, the GUI restarted to read it)"""
    res = {}
    keep = {}

    def width(r, since):
        w = [x[2] for x in list(r.r.spectra) if x[0] >= since and x[3]]
        return max(w) if w else None
    try:
        with o.step("both on 14.200 USB: their VFOs and base logs read, the birdie lists kept") as st:
            oc.ensure_alike(o, F_USB, USB, agc=2)
            with bench.apart({"freq": bench.STEPPED, "vfo": bench.STEPPED}, "birdie-cal-hold: VFO B read"):
                o.changing += 1
                try:
                    for n, r in _both(o):
                        keep[n] = {"a": (int(r.state.get("freq") or 0), int(r.state.get("mode") or 0)),
                                   "b": _vfo_b(r),
                                   "md5": oa.ssh(r, f"md5sum {BIRDIE_FILE} 2>/dev/null; true").split()[:1],
                                   "log": int(oa.ssh(r, f"wc -l < {BASE_LOG} 2>/dev/null || echo 0").strip() or 0),
                                   "zoom": int(r.state.get("zoom") or 1)}
                        oa.ssh(r, "set -- save\n" + oa.KEEP.format(f=BIRDIE_FILE))
                finally:
                    o.changing -= 1
            st.confirm(str({n: (k["a"], k["b"]) for n, k in keep.items()}))
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED, "zoom": bench.STEPPED},
                         "birdie-cal-hold: each radio's Birdie Cal steps its own receiver across the bands"):
            o.changing += 1
            try:
                oa.open_both(o, 125, "Birdie Cal", same=False)
                time.sleep(2.5)
                for n, r in _both(o):           # the app's own view at the zoom set (the Sentry holds A wide itself)
                    keep[n]["wid"] = width(r, time.time() - 2)
                t0 = time.time()
                for n, r in _both(o):
                    oa.press_label(r, r"^Start", ("Birdie Cal",), rest=1.0)
                with o.step("Birdie Cal's scan on both: to its end, nothing keyed") as st:
                    for n, r in _both(o):
                        oa.poll(r, f"{n}'s scan under way", lambda r=r: oa.fkey_of(r, r"^Stop") is not None, 6)
                    end = time.time() + 900
                    during = {n: set() for n in o.r}    # widths seen while each one's scan runs (a scan that ends
                    while time.time() < end:            # first has only the zoom's frames left by the other's end)
                        busy = [n for n, r in _both(o) if oa.fkey_of(r, r"^Stop")]
                        if not busy:
                            break
                        for n in busy:
                            w = width(o.r[n], time.time() - 2)
                            if w:
                                during[n].add(w)
                        time.sleep(5.0)
                    t1 = time.time()
                    for n, r in _both(o):
                        res[n] = {"scan_s": round(t1 - t0), "keyed": len(oc.tx_spans(r, t0)),
                                  "frames": len(oc.t_frames(r, t0)), "zoom": keep[n]["zoom"],
                                  "wid": (keep[n]["wid"], max(during[n]) if during[n] else None)}
                    if any(oa.fkey_of(r, r"^Stop") for r in o.r.values()):
                        raise Refused(f"Birdie Cal still scanning after 900 s ({res})")
                    if any(res[n]["keyed"] or res[n]["frames"] for n in o.r):
                        raise Refused(f"something keyed under Birdie Cal: {res}")
                    narrow = [n for n in o.r if keep[n]["zoom"] > 1 and keep[n]["wid"] and
                              not (res[n]["wid"][1] or 0) > keep[n]["wid"] * 1.5]
                    if narrow:
                        raise Refused(f"{narrow}: the scan at the zoom set, not x1 (the spectrum's width before, in it: "
                                      f"{({n: res[n]['wid'] for n in o.r})})")
                    st.confirm(str(res))
                time.sleep(3.0)
                for n, r in _both(o):           # done, the app still open: the zoom's width again
                    res[n]["wid_after"] = width(r, time.time() - 1.5)
                for r in o.r.values():
                    bench.close_apps(r)
                back = [n for n in o.r if keep[n]["wid"] and res[n]["wid_after"] and
                        abs(res[n]["wid_after"] - keep[n]["wid"]) > keep[n]["wid"] * 0.1]
                if back:
                    raise Refused(f"{back}: the zoom's width not back after the scan: "
                                  f"{({n: (keep[n]['wid'], res[n]['wid_after']) for n in o.r})}")
            finally:
                o.changing -= 1
        with o.step("both VFOs back where they were; the X6200's table shut and opened around the scan") as st:
            time.sleep(2.0)
            with bench.apart({"freq": bench.STEPPED, "vfo": bench.STEPPED}, "birdie-cal-hold: VFO B read"):
                o.changing += 1
                try:
                    for n, r in _both(o):
                        res[n]["a"] = (int(r.state.get("freq") or 0), int(r.state.get("mode") or 0))
                        res[n]["b"] = _vfo_b(r)
                finally:
                    o.changing -= 1
            new = oa.ssh(o.r[H.B], f"tail -n +{keep[H.B]['log'] + 1} {BASE_LOG} 2>/dev/null; true")
            lines = [x for x in new.splitlines() if "open TX" in x]
            res["x6200_log"] = lines[-6:]
            wrong = [n for n in o.r if res[n]["a"] != keep[n]["a"] or res[n]["b"] != keep[n]["b"]]
            if wrong:
                raise Refused(f"VFOs not back on {wrong}: {({n: (keep[n]['a'], keep[n]['b']) for n in o.r})} before, "
                              f"{({n: (res[n]['a'], res[n]['b']) for n in o.r})} after")
            shut = [i for i, x in enumerate(lines) if "shut" in x]
            opened = [i for i, x in enumerate(lines) if "opened" in x]
            if not shut or not opened or opened[-1] < shut[0]:
                raise Refused(f"the X6200's base log around the scan: {lines[-6:]} (a 'shut' then an 'opened' wanted)")
            st.confirm(str(res["x6200_log"][-2:]))
        return True, f"Birdie Cal held both bases ({res[H.A]['scan_s']} s, nothing keyed), VFOs back, the X6200's " \
                     f"table shut and opened around it", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            if n not in keep:
                continue
            try:
                now = oa.ssh(r, f"md5sum {BIRDIE_FILE} 2>/dev/null; true").split()[:1]
                if now != keep[n]["md5"]:
                    oa.gui_restart(o, n, "the birdie list put back", "set -- back\n" + oa.KEEP.format(f=BIRDIE_FILE))
                else:
                    oa.ssh(r, "set -- back\n" + oa.KEEP.format(f=BIRDIE_FILE))
            except (Refused, OSError) as e:
                o.st.ev(f"{n}: the birdie list not put back: {e}", "bad")
        oa.home_both(o)


# ---- tx-no-base-data-refusal, tx-no-base-data-midrun: no TX without data from the base ----

def _burst(r, tok, hold):
    """Right as r's GUI comes back: a connection at the first moment its remote takes one (the old one gone first),
    'auth', 'control take', a PTT and a TUNE at once, and rigctl's T 1: (the remote's answers, rigctl's)"""
    from remote_ws import Remote
    ip = oa._addr(r.host)
    end = time.time() + 30
    while time.time() < end:            # the old GUI's port closed
        try:
            socket.create_connection((ip, 50002), 0.3).close()
            time.sleep(0.1)
        except OSError:
            break
    c, end = None, time.time() + 90
    while c is None and time.time() < end:
        try:
            c = Remote(ip, 50002, timeout=2)
        except (OSError, ConnectionError):
            time.sleep(0.05)
    if c is None:
        raise Refused(f"{r.name}: its remote did not come back in 90 s")
    rig = []

    def rigctl():
        for _ in range(40):
            try:
                s = socket.create_connection((ip, 4532), 1.0)
            except OSError:
                time.sleep(0.05)
                continue
            try:
                s.sendall(b"T 1\n")
                s.settimeout(2.0)
                rig.append(s.recv(200).decode(errors="replace").strip())
                s.sendall(b"T 0\n")
                s.recv(200)
            except OSError as e:
                rig.append(f"? {e}")
            finally:
                s.close()
            return
    th = threading.Thread(target=rigctl, daemon=True)
    th.start()
    texts = []
    try:
        c.send(f"auth {tok}")
        c.send("control take")
        c.send(f"key PTT 1 {hold}")
        c.send(f"tune 1 {hold + 1}")
        t0 = time.time()
        while time.time() - t0 < 3.0:
            m = c.recv(timeout=0.3)
            if m and m.startswith("err"):
                texts.append(m)
    finally:
        for cmd in ("key PTT 0", "tune 0", "control release"):
            try:
                c.send(cmd)
            except OSError:
                pass
        c.close()
        th.join(10)
    return texts, rig


def t_tx_no_base_data(o):
    """Each radio's GUI restarted (planned) on the Sentry's page A (its hold: 0 W, whatever keys): at the first moment
    its remote takes a connection, a PTT, a TUNE and rigctl's T 1 sent at once: refused 'no data from the base' while
    the base has sent nothing yet. LOOK when the base's data came before the remote's first word (the window missed:
    nothing to judge)"""
    res = {}
    toks = json.load(open(os.path.join(bench.STATE, "tokens.json")))
    try:
        oa.page_both(o, "A")
        oc.ensure_alike(o, F_USB, USB, agc=2)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            bench.radio_tx_gate(r, o.c, H.W)
            oc.role(o, n)
            o.st.ev(f"{n}: its GUI restarts (tx-no-base-data, planned)", "radio")
            o.planned[n] = "planned: no TX before the base's data"
            o.changing += 1
            try:
                th = threading.Thread(target=lambda: oa.ssh(r, "/etc/init.d/S95gui stop >/dev/null 2>&1; "
                                                               "/etc/init.d/S95gui start >/dev/null 2>&1", 150),
                                      daemon=True)
                th.start()
                texts, rig = _burst(r, toks[n]["tx"], o.hold())
                th.join(150)
                out.update(remote=texts, rigctl=rig)
                time.sleep(4.0)
                oc._reconnect(o, n, "tx-no-base-data")
                r.take_control()
                r.stop()
                bench.ensure(r, {"freq": int(o.r[_other(n)].state.get("freq") or F_USB),
                                 "mode": int(o.r[_other(n)].state.get("mode") or USB)})
            finally:
                o.changing -= 1
                o.planned.pop(n, None)
                o.roles = {H.A: "RX", H.B: "RX"}
            out["ptt"] = any("ptt: no data from the base" in t for t in texts)
            out["tune"] = any("no data from the base" in t and "tune" in t for t in texts)
            out["rig"] = any(x.startswith("RPRT -") for x in rig)
        caught = {n: [k for k in ("ptt", "tune", "rig") if res[n][k]] for n in res}
        if not any(caught.values()):
            return None, f"the base's data came before either remote's first word: the window not caught ({res})", res
        return True, f"refused for no data from the base right after the restart: {caught} ({res})", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_tx_no_base_data_midrun(o):
    """The base's data stopping mid-run, not provokable on a healthy radio: the host test tools/base_guard (CW stopped
    at its next element after 3 s, a tune or SWR scan given up, PTT unkeyed once let go) passes on this computer; each
    radio's base log read for the radio's own 'no data from the base' lines (counted, said)"""
    res = {}
    try:
        with o.step("tools/base_guard's host test") as st:
            try:
                res["host"] = oa.host_test("base_guard", timeout=300)
            finally:
                subprocess.run(["make", "-s", "-C", os.path.join(HERE, "..", "base_guard"), "clean"],
                               capture_output=True, timeout=60)
            st.confirm(res["host"][-80:])
        with o.step("each radio's base log: its 'no data from the base' lines") as st:
            for n, r in _both(o):
                out = oa.ssh(r, f"grep -h 'no data from the base' {BASE_LOG} {BASE_LOG}.1 2>/dev/null | tail -3; true")
                res[n] = [x[-120:] for x in out.splitlines()]
            st.confirm(str({n: len(res[n]) for n in o.r}))
        return True, f"tools/base_guard passed; the radios' base logs: {({n: res[n] for n in o.r})}", res
    except Refused as e:
        return False, str(e), res


# ---- atu-tune-giveup, ext-tune-atu-off-above-1w: the radio's tuner and TUNE with the ATU (the owner's load) ----

def t_atu_giveup(o, n):
    """The owner holds n's ATU key into a dummy load (the base's own carrier: not the pads); the test watches: the
    tune ends back in receive (state tx 0), its words ('Tuner did not start' / 'Tuner: no match' or none) and the
    base log's 'ATU: Tuner:' lines; then the bench's TUNE (0.1 W, ATU off) keys and stops as asked. The cable back
    after"""
    H.owner_gate("hands", f"{n}'s ATU key held into a dummy load")
    r = o.r[n]
    res = {}
    swapped = False
    atu0 = int(r.state.get("atu") or 0)
    try:
        oc.ensure_alike(o, F_USB, USB, agc=2)
        oc.classic(r)
        with o.step(f"{n}: a dummy load on its jack") as st:
            _owner_done(o, r, f"PUT A DUMMY LOAD (10 W) ON {n.upper()}'S ANTENNA JACK IN PLACE OF THE CABLE")
            swapped = True
            st.confirm("done")
        oc.role(o, n)
        try:
            with o.step(f"{n}: the owner holds ATU: the tune ends in receive") as st:
                n0 = int(oa.ssh(r, f"wc -l < {BASE_LOG} 2>/dev/null || echo 0").strip() or 0)
                t0 = time.time()
                with _at_radio(o, r):
                    _owner_step(o, f"HOLD {n.upper()}'S ATU KEY UNTIL IT TUNES (OR GIVES UP), THEN LET GO",
                                lambda: bool(oc.tx_spans(r, t0)) and not r.tx, HANDS_S, poll=0.3)
                    r.wait("back in receive", lambda: not r.tx, 30)
                time.sleep(2.0)
                lines = oa.ssh(r, f"tail -n +{n0 + 1} {BASE_LOG} 2>/dev/null | grep 'ATU: Tuner'; true")
                res.update(said=[x for x in oa.msgs_since(r, t0) if "Tuner" in x][:3],
                           base_log=[x[-100:] for x in lines.splitlines()][-3:],
                           tx_spans=[round((b or time.time()) - a, 1) for a, b in oc.tx_spans(r, t0)])
                if r.tx:
                    raise Refused(f"{n} still on the air after the tune")
                st.confirm(str(res))
        finally:
            o.roles = {H.A: "RX", H.B: "RX"}
        with o.step(f"{n}: the bench's TUNE after it (0.1 W, ATU off): on, then off as asked") as st:
            with oa.cfg_kept(r, {"tune_pwr": H.W}):
                bench.ensure(r, {"atu": 0})
                with oc.session(o, f"atu-giveup {n} tune", [n], F_USB):
                    oc.role(o, n)
                    hold = o.hold()
                    r.send(f"tune 1 {hold}")
                    r.wait("TUNE on", lambda: bool(r.state.get("tune")), 4)
                    time.sleep(1.0)
                    r.send(f"tune 1 {hold}")
                    time.sleep(0.5)
                    r.send("tune 0")
                    r.wait("TUNE off", lambda: not r.state.get("tune") and not r.tx, 4)
            res["tune_after"] = "on and off"
            st.confirm(res["tune_after"])
        return True, f"{n}'s ATU tune ended in receive ({res['said']}, {res['base_log']}); TUNE worked after", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            bench.ensure(r, {"atu": atu0})
        except Refused:
            pass
        if swapped:
            try:
                _owner_done(o, r, f"PUT THE CABLE BACK ON {n.upper()}'S ANTENNA JACK")
            except Refused as e:
                o.st.ev(f"{n}: the cable back not seen: {e}", "bad")
        oa.home_both(o)


def t_ext_tune_atu(o, n):
    """TUNE over 1 W into a dummy load (the owner's; the bench's limit at 2 W or more): the ATU on, TUNE 2.0 W: 'TUNE
    2.0 W, .. s, ATU off', the ATU off at its start and staying off; the ATU switched on mid-tune stops it ('TUNE
    stopped: ATU on'); TUNE 1.0 W with the ATU on: the ATU left on. The ATU and TUNE's power as found after"""
    H.owner_gate("hands", f"a dummy load on {n}'s jack for a 2 W TUNE")
    if float(o.c.get("limits", {}).get("radio_w", 1)) < 2.0:
        raise Refused("needs the owner's word: the bench's power limit at 2 W or more (bench.json limits.radio_w) for "
                      "a TUNE over 1 W into a dummy load")
    r = o.r[n]
    res = {}
    swapped = False
    atu0 = int(r.state.get("atu") or 0)
    try:
        oc.ensure_alike(o, F_USB, USB, agc=2)
        oc.classic(r)
        with o.step(f"{n}: a dummy load on its jack") as st:
            _owner_done(o, r, f"PUT A DUMMY LOAD (10 W) ON {n.upper()}'S ANTENNA JACK IN PLACE OF THE CABLE")
            swapped = True
            st.confirm("done")
        bench.ensure(r, {"atu": 0})
        bench.radio_tx_gate(r, o.c, H.W)
        oc.role(o, n)
        watch = bench.Watch([r], o.c, w=2.0, label=f"ext-tune-atu {n}")
        try:
            with oa.cfg_kept(r, {"tune_pwr": 2.0}):
                bench.tx_log({"who": n, "f": F_USB, "w": 2.0, "what": "orch: ext-tune-atu (a dummy load)"})
                with o.step(f"{n}: ATU on, TUNE 2.0 W: the ATU off at its start, staying off") as st:
                    bench.ensure(r, {"atu": 1})
                    t0 = time.time()
                    hold = o.hold()
                    r.send(f"tune 1 {hold}")
                    said = oa.wait_msg(r, t0, r"TUNE 2\.0 W, \d+ s, ATU off", 4)
                    r.wait("the ATU off", lambda: not r.state.get("atu"), 3)
                    for _ in range(3):
                        time.sleep(0.8)
                        r.send(f"tune 1 {hold}")
                        if r.state.get("atu"):
                            raise Refused(f"{n}: the ATU came back on during the 2 W TUNE")
                    res["2w"] = said
                    st.confirm(said)
                with o.step(f"{n}: the ATU on mid-tune: 'TUNE stopped: ATU on'") as st:
                    t1 = time.time()
                    r.send("set atu 1")
                    said = oa.wait_msg(r, t1, r"TUNE stopped.*ATU", 4)
                    r.wait("TUNE off", lambda: not r.state.get("tune"), 3)
                    res["atu_on"] = said
                    st.confirm(said)
            with oa.cfg_kept(r, {"tune_pwr": 1.0}):
                with o.step(f"{n}: TUNE 1.0 W with the ATU on: the ATU left on") as st:
                    bench.ensure(r, {"atu": 1})
                    hold = o.hold()
                    r.send(f"tune 1 {hold}")
                    r.wait("TUNE on", lambda: bool(r.state.get("tune")), 4)
                    for _ in range(2):
                        time.sleep(0.8)
                        r.send(f"tune 1 {hold}")
                    on = int(r.state.get("atu") or 0)
                    r.send("tune 0")
                    r.wait("TUNE off", lambda: not r.state.get("tune") and not r.tx, 4)
                    res["1w_atu"] = on
                    if not on:
                        raise Refused(f"{n}: TUNE 1.0 W switched the ATU off")
                    st.confirm("ATU on all through")
        finally:
            watch.close()
            r.stop()
            o.roles = {H.A: "RX", H.B: "RX"}
        if watch.why:
            return False, f"the watch stopped it: {watch.why}", res
        return True, f"{n}: {res['2w']!r}, then {res['atu_on']!r}; at 1.0 W the ATU left on", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            r.send("tune 0")
            bench.ensure(r, {"atu": atu0})
        except Refused:
            pass
        if swapped:
            try:
                _owner_done(o, r, f"PUT THE CABLE BACK ON {n.upper()}'S ANTENNA JACK")
            except Refused as e:
                o.st.ev(f"{n}: the cable back not seen: {e}", "bad")
        oa.home_both(o)


# ---- ext-tune-session-rules: who may start TUNE from the Panel ----

def t_ext_tune_sessions(o):
    """TUNE asked by sessions that may not start it, on each radio (the Sentry's hold on, TUNE's power 0.1 W: a refusal
    gone missing would send nothing): an unpaired connection 'err view only: pair this browser to operate'; the bench's
    receive-only session 'err this session may not transmit'; the bench's own while a TCI client holds control 'err
    controlled by a TCI client'; nothing keyed"""
    from remote_ws import Remote
    res = {}
    try:
        oa.page_both(o, "A")
        oc.ensure_alike(o, F_USB, USB, agc=2)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            with oa.cfg_kept(r, {"tune_pwr": H.W}):
                if r.state.get("rxo") != 1:
                    raise Refused(f"{n}: the Sentry's receive-only hold is off: no TUNE asked")
                t0 = time.time()
                with o.step(f"{n}: an unpaired connection's TUNE refused, view only") as st:
                    c = Remote(oa._addr(r.host), 50002, timeout=5)
                    try:
                        time.sleep(1.0)
                        c.send("tune 1 1")
                        got = None
                        end = time.time() + 3
                        while time.time() < end and not got:
                            m = c.recv(timeout=0.3)
                            if m and m.startswith("err"):
                                got = m
                    finally:
                        c.close()
                    out["unpaired"] = got
                    if not got or "view only" not in got:
                        raise Refused(f"{n}: the unpaired connection's TUNE answered {got!r}")
                    st.confirm(got)
                with o.step(f"{n}: the receive-only session's TUNE refused") as st:
                    rx = bench.Radio(n, o.c["radios"][n], False)
                    try:
                        r.send("control release")
                        r.wait("control let go", lambda: not r.ctl_mine, 5)
                        rx.take_control()
                        e0 = len(rx.errs)
                        rx.send(f"tune 1 {o.hold()}")
                        time.sleep(1.5)
                        said = list(rx.errs[e0:])
                    finally:
                        rx.send("tune 0")
                        rx.send("control release")
                        rx.close()
                        r.take_control()
                    out["rx_session"] = said
                    if not any("may not transmit" in x for x in said):
                        raise Refused(f"{n}: the receive-only session's TUNE answered {said}")
                    st.confirm(said[0])
                with o.step(f"{n}: control with a TCI client: the bench's TUNE refused") as st:
                    f0 = int(r.state.get("freq") or F_USB)
                    # a TCI set takes control (t_tci_takes_control): the dial 10 Hz off, declared, and back
                    with bench.apart({"freq": bench.STEPPED}, f"ext-tune-sessions: a TCI client's set on {n} (10 Hz)"):
                        o.changing += 1
                        try:
                            tci = Remote(r.host, 50001, timeout=5)
                            try:
                                time.sleep(1.0)
                                tci.send(f"vfo:0,0,{f0 + 10};")
                                r.wait("control with TCI", lambda: (r.ctl_who or "").startswith("tci"), 5)
                                e0 = len(r.errs)
                                r.send(f"tune 1 {o.hold()}")
                                time.sleep(1.5)
                                said = list(r.errs[e0:])
                            finally:
                                tci.close()
                            r.wait("control free again", lambda: r.ctl_who in ("none", None) or r.ctl_mine, 8)
                            r.take_control()
                            bench.ensure(r, {"freq": f0})
                        finally:
                            o.changing -= 1
                    out["tci"] = said
                    if not any("controlled by" in x for x in said):
                        raise Refused(f"{n}: the bench's TUNE under TCI's control answered {said}")
                    st.confirm(said[0])
                if oc.tx_spans(r, t0):
                    raise Refused(f"{n} KEYED for a refused TUNE")
        return True, f"TUNE refused to the sessions that may not start it on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.send("tune 0")
                r.take_control()
            except (Refused, OSError):
                pass
        oa.home_both(o)


# ---- digi-tx-monitor-muted: no TX monitor of the digital tones at VOL 0 (the owner listens) ----

def t_digi_moni_muted(o, s, l):
    """An FT8 CQ from s at 0.1 W (Moni 10) twice: at VOL 0 (the owner hears nothing from s's speaker; the state's spk
    and moni 0), then at VOL 4 (the tones heard). LOOK: the owner judges the speaker; the state's readings during
    each over are said. Not here: BT headphones' Mute speaker, a TCI client transmitting"""
    H.owner_gate("hands", f"the owner listening at {s}'s speaker during its FT8 overs")
    S = o.r[s]
    res = {}
    try:
        with oa.cfg_kept(S, {"moni": 10}):
            for vol in (0, 4):
                with o.step(f"{s}: an FT8 CQ at VOL {vol}: {'silent' if vol == 0 else 'heard'} at its speaker") as st:
                    seen, stop = [], threading.Event()

                    def sample():
                        while not stop.is_set():
                            if S.tx:
                                seen.append((S.state.get("spk"), S.state.get("moni"), S.state.get("muted")))
                            time.sleep(0.2)
                    _banner(o, f"LISTEN AT {s.upper()}'S SPEAKER: ITS FT8 TONES "
                               f"{'MUST BE SILENT (VOL 0)' if vol == 0 else 'HEARD (VOL 4)'}")
                    bench.ensure(S, {"vol": vol})
                    th = threading.Thread(target=sample, daemon=True)
                    th.start()
                    try:
                        ok, says, data = H.ft8_cq(o, s, l, f"digi-moni-muted {s} vol {vol}")
                    finally:
                        stop.set()
                        th.join(2)
                        bench.ensure(S, {"vol": 0})
                        _banner_back(o)
                    res[f"vol{vol}"] = {"over": says[:100], "spk_moni_muted": sorted(set(seen))[:6]}
                    if not ok:
                        raise Refused(f"the FT8 over at VOL {vol}: {says}")
                    if vol == 0 and any(int(x[1] or 0) for x in seen):
                        raise Refused(f"{s} at VOL 0 sent the base Moni {sorted(set(seen))}")
                    st.confirm(str(res[f"vol{vol}"]["spk_moni_muted"]))
        return None, f"{s}'s FT8 overs at VOL 0 and 4 (look: the owner's ear; the state during them {res})", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            bench.ensure(S, {"vol": 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- voice-msg-record-hand-mic: MSG > Voice records from the hand mic ----

def _msg_files(r):
    return set(x for x in oa.ssh(r, "ls -1 /mnt/msg 2>/dev/null; true").splitlines() if x.endswith(".mp3"))


def _fkey_press(r, k, rest=0.6):
    r.take_control()
    r.send(f"key {k} 1")
    time.sleep(0.15)
    r.send(f"key {k} 0")
    time.sleep(rest)


def _band_db(path):
    """Of a recording (any format ffmpeg reads): its power under 200 Hz and over 3.5 kHz against 400-2500 Hz, dB"""
    import numpy as np
    wav = path + ".wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "16000", wav], check=True,
                   timeout=60)
    import wave
    with wave.open(wav) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64)
    sp = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    fr = np.fft.rfftfreq(len(x), 1 / 16000)

    def band(lo, hi):
        sel = (fr >= lo) & (fr < hi)
        return float(sp[sel].mean()) if sel.any() else 1e-30
    mid = band(400, 2500)
    return {"low_db": round(10 * np.log10(band(40, 200) / mid + 1e-30), 1),
            "high_db": round(10 * np.log10(band(3500, 7500) / mid + 1e-30), 1),
            "peak": int(np.abs(x).max()) if len(x) else 0}


def t_voice_rec(o, n):
    """MSG > Voice's Rec on n (the classic screen, 14.200 USB) with the owner speaking into the hand mic: the state's
    play reads 2 (the hand mic into the recording) while it records, a new /mnt/msg message, its audio inside 250-3000
    Hz (under 200 Hz and over 3.5 kHz 15 dB down at least); the hand mic unplugged by the owner: Rec says 'No audio:
    recording uses the hand mic' after 3 s; the mic plugged back; the test's recordings removed"""
    H.owner_gate("hands", f"the owner speaking into {n}'s hand mic, then unplugging it")
    r = o.r[n]
    res = {}
    before = _msg_files(r)
    dialog = False
    unplugged = False
    try:
        oc.ensure_alike(o, F_USB, USB, agc=2)
        oc.classic(r)
        _fkey_press(r, "MSG", rest=1.5)
        dialog = True
        if not oa.fkey_of(r, r"^Rec"):
            raise Refused(f"{n}: MSG in USB shows no Rec ({[oa.flat(t) for t in oa.fkeys(r)[0]]})")
        with o.step(f"{n}: Rec, the owner speaks 6 s: play 2 while it records, a new message") as st:
            _owner_done(o, r, f"{n.upper()}: HOLD THE HAND MIC READY TO SPEAK")
            k = oa.fkey_of(r, r"^Rec")
            _banner(o, f"SPEAK INTO {n.upper()}'S HAND MIC NOW, 6 S")
            _fkey_press(r, k, rest=0.2)
            r.wait("recording (play 2)", lambda: int(r.state.get("play") or 0) == 2, 3)
            time.sleep(6.0)
            _fkey_press(r, oa.fkey_of(r, r"^Stop") or k, rest=1.0)
            _banner_back(o)
            r.wait("the recording stopped", lambda: int(r.state.get("play") or 0) != 2, 3)
            new = sorted(_msg_files(r) - before)
            if not new:
                raise Refused(f"{n}: no new message in /mnt/msg after Rec")
            local = os.path.join(oc.run_dir(o), f"voice_rec_{n}.mp3")
            subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", f"root@{r.host}:/mnt/msg/{new[-1]}", local],
                           check=True, timeout=60)
            res["bands"] = _band_db(local)
            res["file"] = new[-1]
            if res["bands"]["peak"] < 330:
                raise Refused(f"{n}: the recording is silent (peak {res['bands']['peak']}): nobody spoke, or no mic")
            if res["bands"]["low_db"] > -15 or res["bands"]["high_db"] > -15:
                raise Refused(f"{n}: the recording's audio outside 250-3000 Hz: {res['bands']}")
            st.confirm(str(res["bands"]))
        with o.step(f"{n}: the hand mic unplugged: Rec says 'No audio: recording uses the hand mic'") as st:
            _owner_done(o, r, f"UNPLUG {n.upper()}'S HAND MIC")
            unplugged = True
            t0 = time.time()
            k = oa.fkey_of(r, r"^Rec")
            _fkey_press(r, k, rest=0.2)
            said = oa.wait_msg(r, t0, r"No audio: recording uses the hand mic", 7)
            _fkey_press(r, oa.fkey_of(r, r"^Stop") or k, rest=1.0)
            res["no_mic"] = said
            st.confirm(said)
        return True, f"{n}'s voice message from the hand mic ({res['bands']}); unplugged: {res['no_mic']!r}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if unplugged:
            try:
                _owner_done(o, r, f"PLUG {n.upper()}'S HAND MIC BACK IN")
            except Refused as e:
                o.st.ev(f"{n}: the hand mic back not seen: {e}", "bad")
        try:
            for f in sorted(_msg_files(r) - before):
                oa.ssh(r, f"rm -f '/mnt/msg/{f}'")
        except (Refused, OSError):
            pass
        if dialog:
            for k in ("F1", "F5"):          # page 2's Close
                try:
                    _fkey_press(r, k, rest=0.8)
                except OSError:
                    pass
        oa.home_both(o)


# ---- RADE: Rec, Send, Discard, its refusals; FreeDV Reporter ----

RADE = ("RADE",)


def _rade_text(o, r, label):
    return oa.ocr(oa.shot(o, r, label), box=oa.WINDOW_BOX, psm=6, scale=2)


# The over's power as the listener hears it: its S-meter (dBm) over the over against over the path proof's 0.1 W tone,
# both at the listener's same ATT, PRE, RF gain and AGC. The X6100's TX meter reads under at these levels (0.0 W at a
# 0.1 W setting, bench.path_proof), and over RADE's 0.5 W it read 0.3 W on 12-05 and 0.1 W on 12-07, when the X6200
# heard the over 2.8 dB weaker than on 12-05 (SNR 15.9 -> 13.1) and the path's tone 2.6 dB weaker (52.5 -> 49.9 dB):
# the same over against the tone, read by a meter in 0.1 W steps. (Spectrum sums are no measure here: the X6100's
# spectrum showed the same 0.1 W tone 20 dB under the X6200's and a wide signal 16 dB over it, 12-07)
RADE_CALL_AGAIN = {"x6100": 2}  # rade-over: the same over sent again this many times more when its call did not read.
                                # The X6100 factory base's power loop (a +61 Hz sideband, phase wander) leaves its RADE
                                # 10-14 dB SNR at the X6200 at -58 dBm, 60 dB over the noise: its End-of-Over found, its
                                # carriers' phases off by 40 deg (the frame's soft bits, 12-07), the call read in about
                                # one over of two (rade-over failed, apps3-rade-send passed, minutes apart). An operator
                                # sees the call on the next over; the X6200's overs read 22-24 dB and get no second
RADE_OVER_TONE_DB = 2.0         # the over at least this over the 0.1 W tone: louder than PWR's 0.1 W
RADE_RX_KEYS = ("att", "pre", "rfg", "agc")


def _call_seen(text, call):
    """'last over: <call>' in text, a lookalike digit allowed (the OCR read Q1TST as 'Q47ST', 12-07)"""
    return oa.ocr_has(text, "last over") and (oa.ocr_has(text, call) or oa.ocr_alike(text, f"last over {call}"))


def _smeter_dbm(r, t0, t1):
    """The median of r's S-meter readings between t0 and t1 (dBm), None without them"""
    v = sorted(oc.meters(r, t0, t1))
    return v[len(v) // 2] if v else None


def t_rade_over(o, s, l):
    """RADE on both (TCI clients held, 14.236 USB), after a 0.1 W path proof: s's Rec records from the hand mic (the
    state's play 2: the mic into Linux, the receiver off; what the room gives, no speech needed), a PTT under it drops
    it ('RADE: the radio keyed, recording dropped'); Rec 6 s, Stop: 'encoding' then 'over ready N s'; with no callsign
    Send is refused; Power 0.5 W, Send: s on the air at about 0.5 W (PWR untouched: its meter, or l hearing the over
    2+ dB over the 0.1 W path tone), l's RADE in SYNC and 'last over: <s's call>' (l's input too loud with no call:
    its ATT on and the over sent again, as its operator would; still none: its AGC off too, as RADE's screen says, and
    again; the X6100's over sent again up to RADE_CALL_AGAIN times more, its call read from any); Send again, Stop (Rec)
    1 s in: 'RADE: not sent'; Discard: Send says 'Rec first'. Not here: the built-in
    mic, where no TX"""
    S, L = o.r[s], o.r[l]
    res = {}
    tci = {}
    call = None
    try:
        H.test_calls(o)
        call = H.TEST_CALLS[s]
        with o.step(f"the path at 0.1 W first ({s} to {l}, 14.236)") as st:
            p, total = bench.chain_gate(o.c, "radios")
            o.changing += 1
            try:
                proof = bench.path_proof(o.c, total, S, L, F_RADE, label=f"rade-over {s} path proof")
            finally:
                o.changing -= 1
            res["tone"] = {"dbm": _smeter_dbm(L, proof["t_on"] + 0.8, proof["t_off"] - 0.2),
                           "rx": {k: L.state.get(k) for k in RADE_RX_KEYS}}
            st.confirm(f"{proof.get('rise_db')} dB")
        tci = oa._tci_hold(o)
        oc.ensure_alike(o, F_RADE, USB, agc=2)
        with o.step("RADE open on both, 14.236 USB") as st:
            res["open"] = oa.open_both(o, 128, "RADE", F_RADE, USB)
            st.confirm(str(res["open"]))
        with oa.cfg_kept(S, {"rade_pwr": 5}):
            with oc.session(o, f"rade-over {s}", [s], F_RADE) as watch:
                oc.role(o, s)
                with o.step(f"{s}: Rec, a PTT under it: dropped") as st:
                    oa.press_label(S, r"^Rec", RADE, rest=0.5)
                    S.wait("recording (play 2)", lambda: int(S.state.get("play") or 0) == 2, 3)
                    t0 = time.time()
                    hold = o.hold()
                    S.send(f"key PTT 1 {hold}")
                    try:
                        said = oa.wait_msg(S, t0, r"RADE: the radio keyed, recording dropped", 4)
                    finally:
                        S.send("key PTT 0")
                    S.wait("off the air", lambda: not S.tx, 3)
                    res["dropped"] = said
                    st.confirm(said)
                with o.step(f"{s}: Rec 6 s, Stop: 'over ready'") as st:
                    time.sleep(1.0)
                    oa.press_label(S, r"^Rec", RADE, rest=0.5)
                    S.wait("recording (play 2)", lambda: int(S.state.get("play") or 0) == 2, 3)
                    time.sleep(6.0)
                    oa.press_label(S, r"^Stop", RADE, rest=0.5)
                    S.wait("the hand mic let go", lambda: int(S.state.get("play") or 0) != 2, 3)
                    ready, seen = None, []
                    for _ in range(15):
                        t = " ".join(_rade_text(o, S, "rade encoding").split())
                        seen.append(t[:60])
                        m = re.search(r"over\s*ready\s*([0-9.]+)", t, re.I)
                        if m:
                            ready = m.group(1)
                            break
                        time.sleep(2.0)
                    res["ready"] = ready
                    if not ready:
                        raise Refused(f"{s}: no 'over ready' in 30 s ({seen[-2:]})")
                    st.confirm(f"over ready {ready} s")
                with o.step(f"{s}: no callsign: Send refused") as st:
                    t1 = time.time()
                    S.send("cfg callsign ")
                    oa.wait_cfg(S, "no callsign", lambda v: not str(v).strip(), "callsign", 5)
                    try:
                        oa.press_label(S, r"^Send", RADE, rest=0.5)
                        said = oa.wait_msg(S, t1, r"RADE: set your callsign first", 4)
                    finally:
                        bench.cfg_set(S, "callsign", call)
                    if S.tx:
                        raise Refused(f"{s} keyed with no callsign")
                    res["no_call"] = said
                    st.confirm(said)
                with o.step(f"{s}: Power 0.5 W, Send: on the air near 0.5 W, {l} in SYNC, 'last over' its call") as st:
                    L.cw = ""
                    t2 = time.time()
                    oa.press_label(S, r"^Send", RADE, rest=0.2)
                    S.wait("the over on the air", lambda: S.tx or watch.why, 5)
                    t_on = time.time()
                    time.sleep(3.0)
                    sync = _rade_text(o, L, "rade listener sync")
                    S.wait("its end", lambda: not S.tx or watch.why, 40)
                    over_dbm = _smeter_dbm(L, t_on + 1.0, time.time() - 0.3)
                    time.sleep(3.0)
                    after = _rade_text(o, L, "rade listener last over")
                    fr = [x[1] for x in oc.t_frames(S, t2)]
                    lit = sorted(x for x in fr if x > 0.05)
                    one = " ".join(sync.split())
                    lv = re.search(r"level\s*(\d+)\s*%", one, re.I)
                    snr = re.search(r"offset\s*(-?[0-9.]+)\s*dB", one, re.I)
                    res["send"] = {"w_median": lit[len(lit) // 2] if lit else None, "w_max": max(fr or [0]),
                                   "pwr": S.pwr(), "sync": oa.ocr_has(sync, "SYNC"),
                                   "level_pct": int(lv.group(1)) if lv else None,     # the listener's input, mid-over
                                   "snr_db": float(snr.group(1)) if snr else None,
                                   "too_loud": bool(re.search(r"too\s*loud", one, re.I)),
                                   "last_over": _call_seen(after, call)}
                    tone = res.get("tone") or {}
                    same = tone.get("rx") == {k: L.state.get(k) for k in RADE_RX_KEYS}
                    res["send"]["over_vs_tone_db"] = round(over_dbm - tone["dbm"], 1) \
                        if same and None not in (over_dbm, tone.get("dbm")) else None
                    res["send"]["smeter_dbm"] = {"tone": tone.get("dbm"), "over": over_dbm,
                                                 "alike": same}
                    loud = res["send"]["too_loud"] or (res["send"]["level_pct"] or 0) >= 90 or \
                        (res["send"]["snr_db"] is not None and res["send"]["snr_db"] < 5)
                    # l's input clipped (the X6100's: 97 %, SNR 2.9 dB, no call, 2026-12-05): its ATT on, as its
                    # operator would, and the same over sent again; still no call, RADE's own hint on its screen
                    # ("Filter wide, AGC and NR off"): AGC off too (12-06: the X6100 read SNR 2.6 dB, then 3.5 with its
                    # ATT, at FAST AGC from the X6200, where the same over read 22.7 dB on 12-05)
                    agc0 = int(L.state.get("agc") or 0)
                    att0 = int(L.state.get("att") or 0)
                    tries = [("att", {"att": 1}, "ATT on, its RADE input too loud")] if loud else []
                    if agc0:
                        tries.append(("agc_off", {"att": 1, "agc": 0}, "ATT on and AGC off, as RADE's screen says"))
                    tries += [(f"again{i + 1}", {}, "the same over again, its call not read")
                              for i in range(RADE_CALL_AGAIN.get(s, 0))]
                    for key, setting, why in tries:
                        if not res["send"]["sync"] or res["send"]["last_over"]:
                            break
                        was = {"att": att0, "agc": agc0}
                        with (bench.apart({k: (was[k], v) for k, v in setting.items()}, f"rade-over: {l}'s {why}")
                              if setting else contextlib.nullcontext()):
                            try:
                                bench.ensure(L, setting)
                                time.sleep(2.0)
                                t2b = time.time()
                                oa.press_label(S, r"^Send", RADE, rest=0.2)
                                S.wait("the over on the air again", lambda: S.tx or watch.why, 5)
                                time.sleep(3.0)
                                sync = _rade_text(o, L, f"rade listener sync {key}")
                                S.wait("its end", lambda: not S.tx or watch.why, 40)
                                time.sleep(3.0)
                                after = _rade_text(o, L, f"rade listener last over {key}")
                                fr += [x[1] for x in oc.t_frames(S, t2b)]
                                one = " ".join(sync.split())
                                lv = re.search(r"level\s*(\d+)\s*%", one, re.I)
                                snr = re.search(r"offset\s*(-?[0-9.]+)\s*dB", one, re.I)
                                res[f"send_{key}"] = {"level_pct": int(lv.group(1)) if lv else None,
                                                      "snr_db": float(snr.group(1)) if snr else None}
                                res["send"].update(sync=oa.ocr_has(sync, "SYNC"),
                                                   last_over=_call_seen(after, call))
                            finally:
                                if setting:
                                    bench.ensure(L, was)
                    res["send"]["w_max"] = max(fr or [0])
                    if res["send"]["w_max"] > 1.0:
                        raise Refused(f"{s} read {res['send']['w_max']} W sending RADE: over the chain's 1 W")
                    up = res["send"]["over_vs_tone_db"]
                    heard_ok = up is not None and up >= RADE_OVER_TONE_DB
                    if (not lit or not 0.2 <= res["send"]["w_median"] <= 0.9) and not heard_ok:
                        raise Refused(f"{s}'s TX meter over the RADE over {lit[:10]}: not near 0.5 W, and {l} heard "
                                      f"it {up} dB over the path's 0.1 W tone (at least {RADE_OVER_TONE_DB}; S-meter "
                                      f"{res['send']['smeter_dbm']})")
                    if abs(S.pwr() - H.W) > 0.05:
                        raise Refused(f"{s}'s PWR read {S.pwr()} W after RADE's send ({H.W} before)")
                    if not res["send"]["sync"] or not res["send"]["last_over"]:
                        try:        # the listener's over ends (freedv_rx.c): no End-of-Over, or one unread
                            res["send"]["rx_log"] = str(oa.ssh(L, "grep 'rade: ' /tmp/x6100_log.txt | tail -4")
                                                        ).splitlines()
                        except (Refused, OSError):
                            pass
                        raise Refused(f"{l}'s RADE: SYNC {res['send']['sync']} (mid-over SNR {res['send']['snr_db']} "
                                      f"dB, input {res['send']['level_pct']} %, too loud {res['send']['too_loud']}), "
                                      f"'last over: {call}' {res['send']['last_over']} "
                                      f"({' '.join(after.split())[:120]!r}; its log {res['send'].get('rx_log')})")
                    st.confirm(str(res["send"]))
                with o.step(f"{s}: Send again, Stop 1 s in: 'RADE: not sent'") as st:
                    time.sleep(2.0)
                    t3 = time.time()
                    oa.press_label(S, r"^Send", RADE, rest=0.2)
                    S.wait("on the air again", lambda: S.tx or watch.why, 5)
                    time.sleep(1.0)
                    oa.press_label(S, r"^Stop", RADE, rest=0.2)
                    S.wait("off the air at Stop", lambda: not S.tx, 3)
                    said = oa.wait_msg(S, t3, r"RADE: not sent", 4)
                    res["stopped"] = said
                    st.confirm(said)
                with o.step(f"{s}: Discard, then Send: 'RADE: Rec first'") as st:
                    oa.press_label(S, r"^Discard", RADE, rest=0.8)
                    t4 = time.time()
                    oa.press_label(S, r"^Send", RADE, rest=0.5)
                    said = oa.wait_msg(S, t4, r"RADE: Rec first", 4)
                    if S.tx:
                        raise Refused(f"{s} keyed after Discard")
                    res["discarded"] = said
                    st.confirm(said)
        return True, f"RADE {s}->{l}: dropped under a PTT, over ready {res['ready']} s, refused with no call, sent " \
                     f"at {res['send']['w_median']} W (PWR {res['send']['pwr']}; {l} heard it " \
                     f"{res['send']['over_vs_tone_db']} dB over the 0.1 W tone), {l} in SYNC with 'last over: " \
                     f"{call}'; Stop: {res['stopped']!r}; Discard: {res['discarded']!r}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if call:
            try:
                if oa.cfg(S, "callsign").strip() != call:
                    bench.cfg_set(S, "callsign", call)
            except Refused:
                pass
        oa.home_both(o)
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass


def _reporter_pids(r):
    """x6100-freedv-reporter's processes: a Python script (#!/usr/bin/env python3), which BusyBox's pidof never names,
    so ps's lines (the radios have no pgrep)"""
    out = oa.ssh(r, "ps w | grep '[x]6100-freedv-reporter'; true")
    return " ".join(ln.split()[0] for ln in out.splitlines() if ln.split())


def t_rade_reporter(o):
    """FreeDV Reporter (RADE page 2, off by default: put back as found) on each radio in turn, its locator the test's
    GK00aa while it runs (the radio's own put back; refused while the Bluetooth GPS runs, its fix would be published):
    on, 'FreeDV Reporter: <call> is on qso.freedv.org' and the helper running; Reporter held: the message box, 'BENCH
    TEST' typed, saved in /mnt/freedv_reporter.txt (put back after); off: 'FreeDV Reporter off'; RADE closed: the
    helper gone. Not here: the public list itself, a QSY request, its retries"""
    # beyond the kind's word (the lead, 2026-11-28): this test's own risk needs the owner's own file
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_publish")):
        raise Refused("needs the owner's word: a test call and locator published on the public FreeDV Reporter (owner_ok_publish not there)")
    H.owner_gate("internet", "FreeDV Reporter publishing a test call and a test locator on qso.freedv.org")
    res = {}
    tci = {}
    try:
        H.test_calls(o)
        for n, r in _both(o):
            if oa.ssh(r, "pidof btgps-bridge gpsd-bt 2>/dev/null; true").strip():
                raise Refused(f"{n}: its Bluetooth GPS runs: the Reporter would publish its fix, not the test locator")
        tci = oa._tci_hold(o)
        # both on RADE's 20 m channel first: RADE takes the radio it opens on there, and the other sat where the test
        # before left it (OUT OF SYNC: the X6100 on 14.236 USB, the X6200 on 10.140 CW, 12-04)
        bench.sync_pair([o.r[H.A], o.r[H.B]], {"freq": F_RADE, "mode": 2})
        for n, r in _both(o):
            out = res.setdefault(n, {})
            with oa.file_kept(r, "/mnt/freedv_reporter.txt"), oa.cfg_kept(r, {"qth": "GK00aa", "rade_report": 0}):
                with o.step(f"{n}: RADE open, Reporter on: on qso.freedv.org, the helper running") as st:
                    oc.open_app(r, 128, "RADE")
                    t0 = time.time()
                    oa.press_label(r, r"^Reporter", RADE, rest=1.0)
                    out["on"] = oa.wait_msg(r, t0, rf"FreeDV Reporter: {H.TEST_CALLS[n]} is on qso\.freedv\.org", 30)
                    out["helper"] = _reporter_pids(r)
                    if not out["helper"]:
                        raise Refused(f"{n}: no x6100-freedv-reporter running with the Reporter on")
                    st.confirm(out["on"])
                with o.step(f"{n}: Reporter held: the message 'BENCH TEST' saved") as st:
                    k = oa.fkey_of(r, r"^Reporter")
                    oa.press(r, k, RADE, hold=True, rest=1.0)
                    r.send("type BENCH TEST")
                    time.sleep(1.5)
                    saved = oa.ssh(r, "cat /mnt/freedv_reporter.txt 2>/dev/null; true").strip()
                    out["message"] = saved
                    if saved != "BENCH TEST":
                        raise Refused(f"{n}: /mnt/freedv_reporter.txt reads {saved!r}")
                    st.confirm(saved)
                with o.step(f"{n}: Reporter off, RADE closed: the helper gone") as st:
                    t1 = time.time()
                    oa.press_label(r, r"^Reporter", RADE, rest=1.0)
                    out["off"] = oa.wait_msg(r, t1, r"FreeDV Reporter off", 4)
                    bench.close_apps(r)
                    time.sleep(3.0)
                    left = _reporter_pids(r)
                    if left:
                        raise Refused(f"{n}: x6100-freedv-reporter still runs with RADE closed ({left})")
                    st.confirm(out["off"])
        return True, f"FreeDV Reporter on both: published, its message saved, gone with RADE: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass


# ---- Winlink: the mailbox's guard, Telnet, VOACAP, its files and CLI, XARA's callsign, ARDOP's DISC ----

def _h8080(r, path, method="GET", headers=None, body=None):
    """(status, headers, body) of a request to Pat's mailbox on r (port 8080), the headers given as they are"""
    con = http.client.HTTPConnection(oa._addr(r.host), 8080, timeout=20)
    try:
        h = dict(headers or {})
        con.request(method, path, body=body, headers=h)
        resp = con.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read(1 << 16).decode(errors="replace")
    finally:
        con.close()


def _pat_up(r, secs=60):
    end = time.time() + secs
    while time.time() < end:
        try:
            st, _, _ = _h8080(r, "/ui", headers={"Host": f"{oa._addr(r.host)}:8080"})
            if st in (200, 301, 302, 403):
                return st
        except OSError:
            pass
        time.sleep(2.0)
    raise Refused(f"{r.name}: Pat's mailbox did not answer on 8080 in {secs} s")


XSS_MID = "BENCHXSS0001"
XSS_SUBJ = '<img src=x onerror="window.__bench_pwned=1">BENCHXSS'


def _b2f():
    body = "Bench test message.\r\n"
    hdr = (f"Mid: {XSS_MID}\r\nBody: {len(body)}\r\nContent-Transfer-Encoding: 8bit\r\n"
           f"Content-Type: text/plain; charset=ISO-8859-1\r\nDate: 2026/11/28 12:00\r\nFrom: Q9TST\r\nMbo: Q9TST\r\n"
           f"Subject: {XSS_SUBJ}\r\nTo: Q8TST\r\nType: Private\r\n\r\n")
    return hdr + body


def t_winlink_guard(o):
    """Pat's mailbox (Winlink on, ARDOP) on each radio: 'Host: evil.example' refused (403); a POST with a foreign
    Origin refused; a request marked as Tailscale Funnel's refused; Pat's page sent with a Content-Security-Policy
    whose scripts are its own; the TCI and Panel sockets refuse a page from port 8080 and take one from the radio's
    own page; a crafted message (its subject markup) shown as text in headless Chromium, its script never run (the
    message removed after)"""
    from remote_ws import Remote
    res = {}
    try:
        with oc.winlink_on(o, "ardop"):
            for n, r in _both(o):
                out = res.setdefault(n, {})
                ip = oa._addr(r.host)
                with o.step(f"{n}: Pat's mailbox: Host, Origin, Funnel refused; its CSP") as st:
                    _pat_up(r)
                    own = {"Host": f"{ip}:8080"}
                    out["evil_host"] = _h8080(r, "/ui", headers={"Host": "evil.example"})[0]
                    out["foreign_origin"] = _h8080(r, "/api/disconnect", "POST",
                                                   headers={**own, "Origin": "http://evil.example"}, body="")[0]
                    out["funnel"] = _h8080(r, "/ui", headers={**own, "Tailscale-Funnel-Request": "?1"})[0]
                    stt, hdrs, page = _h8080(r, "/ui", headers=own)
                    csp = hdrs.get("content-security-policy", "")
                    out.update(own=stt, csp=csp[:120])
                    bad = [k for k in ("evil_host", "foreign_origin", "funnel") if out[k] != 403]
                    if bad or stt != 200 or "script-src 'self'" not in csp:
                        raise Refused(f"{n}: Pat's guard: {out}")
                    st.confirm(f"403 x3, 200 with CSP {csp[:60]!r}")
                with o.step(f"{n}: the TCI and Panel sockets refuse a page from 8080, take the radio's own") as st:
                    for port in (50001, 50002):
                        try:
                            c = Remote(r.host, port, timeout=5, headers={"Host": r.host,
                                                                         "Origin": f"http://{r.host}:8080"})
                            c.close()
                            out[f"ws{port}_8080"] = "taken"
                        except (OSError, ConnectionError):
                            out[f"ws{port}_8080"] = "refused"
                        try:
                            c = Remote(r.host, port, timeout=5, headers={"Host": r.host,
                                                                         "Origin": f"http://{r.host}"})
                            c.close()
                            out[f"ws{port}_own"] = "taken"
                        except (OSError, ConnectionError):
                            out[f"ws{port}_own"] = "refused"
                    if any(out[f"ws{p}_8080"] != "refused" or out[f"ws{p}_own"] != "taken" for p in (50001, 50002)):
                        raise Refused(f"{n}: the sockets' Origin check: {out}")
                    for x in o.r.values():
                        x.take_control()
                    st.confirm("refused from 8080, taken from the radio's page")
                with o.step(f"{n}: a crafted message's subject shown as text, its script not run") as st:
                    dirs = bench.ssh(r.host, f"cat > /tmp/bench_msg.b2f && for d in /mnt/winlink/pat/mailbox/*/in; do "
                                             f"[ -d \"$d\" ] && cp /tmp/bench_msg.b2f \"$d/{XSS_MID}.b2f\" && echo "
                                             f"\"$d\"; done; rm -f /tmp/bench_msg.b2f", 30, input=_b2f())
                    try:
                        if not dirs.strip():
                            raise Refused(f"{n}: no mailbox in/ folder to put the message in")
                        from playwright.sync_api import sync_playwright
                        pw = sync_playwright().start()
                        br = pw.chromium.launch(headless=True)
                        try:
                            page = br.new_page()
                            page.goto(f"http://{ip}:8080/ui", wait_until="domcontentloaded", timeout=20000)
                            time.sleep(5.0)
                            text = page.inner_text("body")
                            pwned = page.evaluate("window.__bench_pwned || 0")
                            imgs = page.locator('img[src="x"]').count()
                        finally:
                            br.close()
                            pw.stop()
                        out["xss"] = {"shown": "BENCHXSS" in text, "markup_as_text": "<img" in text, "ran": pwned,
                                      "img": imgs}
                        if pwned or imgs:
                            raise Refused(f"{n}: the message's markup became a page element: {out['xss']}")
                        if "BENCHXSS" not in text:
                            raise Refused(f"{n}: the crafted message not in the mailbox's list ({text[:120]!r})")
                    finally:
                        oa.ssh(r, f"rm -f /mnt/winlink/pat/mailbox/*/in/{XSS_MID}.b2f; true")
                    st.confirm(str(out["xss"]))
        return True, f"Pat's mailbox guarded on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _pat_cli(cmd):
    """Pat's command line on the radio with its supervisor's folders (x6100-winlink start_pat), behind the GUI, ended
    after 110 s. The radios have no timeout (busybox): it ran 'timeout: not found' until 2026-11-29. The watcher's
    output goes nowhere, so the SSH session ends with Pat, not 110 s later"""
    return (f"{{ env XDG_CONFIG_HOME=/var/lib/winlink XDG_DATA_HOME=/mnt/winlink XDG_STATE_HOME=/var/lib/winlink/state "
            f"GOMAXPROCS=2 nice -n 10 pat {cmd} & p=$!; (sleep 110; kill $p) </dev/null >/dev/null 2>&1 & w=$!; "
            f"wait $p; kill $w 2>/dev/null; }} 2>&1 | head -60")


def _rmslist_cached(r):
    return bool(oa.ssh(r, "ls /mnt/winlink/pat/rmslist*.json 2>/dev/null; true").strip())


def t_winlink_voacap(o):
    """Over SSH on each radio, Winlink on: 'pat rmslist -m ardop -b 40m -q' prints 40 m's ARDOP gateways with a
    quality column (VOACAP on the radio, /usr/bin/voacapl, no internet) within 110 s. The gateway list cached on the
    card is used; with none there, its first download is the internet's (the owner's word)"""
    res = {}
    if not all(_rmslist_cached(r) for r in o.r.values()):
        H.owner_gate("internet", "Pat's gateway list downloaded from winlink.org the first time")
    try:
        with oc.winlink_on(o, "ardop"):
            for n, r in _both(o):
                with o.step(f"{n}: pat rmslist -q: the gateways with their quality") as st:
                    _pat_up(r)
                    t0 = time.time()
                    out = oa.ssh(r, _pat_cli("rmslist -m ardop -b 40m -q"), 150)
                    secs = round(time.time() - t0, 1)
                    rows = [x for x in out.splitlines() if re.search(r"\b\d{1,3}\s?%", x)]
                    res[n] = {"secs": secs, "rows": len(rows), "first": rows[:2]}
                    if len(rows) < 3:
                        raise Refused(f"{n}: pat rmslist -q printed {len(rows)} rows with a quality in {secs} s "
                                      f"({out.strip()[-200:]!r})")
                    st.confirm(f"{len(rows)} rows in {secs} s")
        return True, f"VOACAP's quality column on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_winlink_telnet(o):
    """With the owner's Winlink callsign and password saved (the Winlink page), Pat's Telnet transport on each radio
    (Winlink on, no radio keyed): the session ends Done/Delivered (the supervisor's last result); the gateway list
    downloaded and kept on the card (/mnt/winlink/pat/rmslist.json)"""
    H.owner_gate("internet", "Pat's Telnet transport with the owner's Winlink account")
    res = {}
    for n, r in o.r.items():
        st_, conf = oc._winlink(r, timeout=20)
        if conf.get("password") not in ("page", "pat") or not str(conf.get("mycall") or "").strip():
            raise Refused(f"needs the owner's word: their Winlink callsign and password saved on {n}'s Winlink page")
    try:
        with oc.winlink_on(o, "ardop"):
            for n, r in _both(o):
                out = res.setdefault(n, {})
                with o.step(f"{n}: Pat's Telnet session: Done") as st:
                    _pat_up(r)
                    t0 = time.time()
                    ps = oc.PatSession(r, "telnet")
                    try:
                        while ps.alive() and time.time() - t0 < 180:
                            time.sleep(1.0)
                        if oc.tx_spans(r, t0):
                            raise Refused(f"{n} keyed during a Telnet session")
                    finally:
                        ps.close()
                    stt, conf = oc._winlink(r, timeout=20)
                    out.update(done=str(ps.done)[:120], last=str(conf.get("last_result") or "")[:60])
                    if not re.search(r"done|deliver", out["last"] + " " + out["done"], re.I):
                        raise Refused(f"{n}: the Telnet session ended {out} ({ps.result()['log'][-3:]})")
                    st.confirm(f"{out['last']!r}")
                with o.step(f"{n}: the gateway list downloaded and kept on the card") as st:
                    oa.ssh(r, _pat_cli("rmslist -d -m ardop -b 40m"), 150)
                    out["cached"] = _rmslist_cached(r)
                    if not out["cached"]:
                        raise Refused(f"{n}: no gateway list on the card after 'pat rmslist -d'")
                    st.confirm("kept")
        return True, f"Pat's Telnet on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


NICE = "for p in $(pidof pat) $(pidof x6100_gui); do echo $p $(cut -d' ' -f19 /proc/$p/stat) $(cat /proc/$p/comm); done"
PAT_HOME_OFF = ("python3 -c \"import json;print(json.load(open('/var/lib/winlink/pat/config.json'))"
                ".get('version_reporting_disabled'))\" 2>/dev/null; true")
# the mode in octal and the owner of each, as `stat -c '%a %U'` would say (the radios have no stat: busybox ls -ld)
PERM_OWNER = ("for f in /var/lib/winlink /var/lib/winlink/password; do [ -e $f ] && ls -ld $f | awk '{p=0; "
              "s=substr($1,2,9); for(i=1;i<=9;i++) p=p*2+(substr(s,i,1)!=\"-\"); printf \"%o %s\\n\", p, $3}'; done")
MTIME = "python3 -c \"import os;print(os.path.getmtime('/run/winlink/radio'))\" 2>/dev/null || echo 0"


def t_winlink_cli(o):
    """Winlink's files and command line over SSH on each radio, Winlink on: 'x6100-winlink status' prints state= and
    pat= lines; Pat runs at a higher nice than the GUI; /run/winlink/radio is written each second it changed and every
    5 s (RADIO_KEEP_MS: its mtime moves within 6 s);
    /var/lib/winlink is the root's alone (700, the password 600 if there), off the data card; /mnt/winlink.conf and
    /mnt/winlink/pat/mailbox there; Pat's calls home off; its logs in /run/winlink; the Winlink page never shows the
    password (page, pat or none). Not here: a new image asking again, Backup and Files leaving it out"""
    res = {}
    try:
        with oc.winlink_on(o, "ardop"):
            for n, r in _both(o):
                out = res.setdefault(n, {})
                with o.step(f"{n}: status, nice, the radio file, the folders, the password's place") as st:
                    _pat_up(r)
                    status = oa.ssh(r, "x6100-winlink status 2>&1; true")
                    nice = {}
                    for line in oa.ssh(r, NICE + "; true").splitlines():
                        p = line.split()
                        if len(p) >= 3:
                            nice[p[2]] = int(p[1])
                    m1 = _num(oa.ssh(r, MTIME).strip())
                    time.sleep(6.0)                 # an idle radio's file: rewritten every 5 s (RADIO_KEEP_MS)
                    m2 = _num(oa.ssh(r, MTIME).strip())
                    perm = oa.ssh(r, PERM_OWNER + "; true").split("\n")
                    files = oa.ssh(r, "ls -d /mnt/winlink.conf /mnt/winlink/pat/mailbox /run/winlink/pat.log "
                                      "2>/dev/null; true").split()
                    home_off = oa.ssh(r, PAT_HOME_OFF).strip()
                    stt, conf = oc._winlink(r, timeout=20)
                    out.update(status=[x for x in status.splitlines() if x.startswith(("state=", "pat="))],
                               nice=nice, radio_file_moved=round(m2 - m1, 1), perm=[x for x in perm if x.strip()],
                               files=files, home_off=home_off, page_password=conf.get("password"))
                    wrong = []
                    if len(out["status"]) < 2:
                        wrong.append("status")
                    if "pat" not in nice or "x6100_gui" not in nice or nice["pat"] <= nice["x6100_gui"]:
                        wrong.append(f"nice {nice}")
                    if out["radio_file_moved"] <= 0:
                        wrong.append(f"/run/winlink/radio not rewritten in 6 s (moved {out['radio_file_moved']} s)")
                    if not out["perm"] or not out["perm"][0].startswith("700 root") or \
                            (len(out["perm"]) > 1 and not out["perm"][1].startswith("600 root")):
                        wrong.append(f"permissions {out['perm']}")
                    if len(files) < 3:
                        wrong.append(f"files {files}")
                    if home_off != "True":
                        wrong.append(f"version reporting {home_off!r}")
                    if out["page_password"] not in ("page", "pat", "none"):
                        wrong.append("the page's password field")
                    if wrong:
                        raise Refused(f"{n}: {wrong}")
                    st.confirm(str({k: out[k] for k in ("status", "nice", "radio_file_moved")}))
        return True, f"Winlink's files and command line as said on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _xara_words(c):
    """The supervisor's words on XARA: its status field and the page's text"""
    return str(c.get("xara") or "") + " " + str(c.get("text") or "")


def _xara_wait(r, cond, secs=45):
    end, last = time.time() + secs, {}
    while time.time() < end:
        st_, last = oc._winlink(r, timeout=30)
        running = bool(oa.ssh(r, "pidof xara; true").strip())
        if cond(last, running):
            return last, running
        time.sleep(2.0)
    return last, bool(oa.ssh(r, "pidof xara; true").strip())


def t_winlink_xara(o):
    """XARA chosen on each radio's Winlink page: with the callsign N0CALL, and with Q1TST-20 (an SSID past -19), its
    status names the callsign and no xara runs; with the radio's own (a test call) xara runs, listening on
    127.0.0.1:8300 and :8301, its settings in /run/winlink/xara.conf; the page's choices put back as found"""
    res = {}
    found = {}
    try:
        H.test_calls(o)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            st_, conf = oc._winlink(r, timeout=30)
            found[n] = {"enabled": conf.get("enabled") in (True, "1", 1), "modem_choice": conf.get("modem_choice"),
                        "mycall": conf.get("mycall") or ""}
            for bad_call in ("N0CALL", f"{H.TEST_CALLS[n]}-20"):
                with o.step(f"{n}: XARA with {bad_call}: refused, named, no xara") as st:
                    oc._winlink(r, {"enabled": True, "modem_choice": "xara", "mycall": bad_call}, timeout=90)
                    last, running = _xara_wait(r, lambda c, run: "call" in _xara_words(c).lower() and not run)
                    words = _xara_words(last)
                    out[bad_call] = {"said": words[:100], "running": running}
                    if running or "call" not in words.lower():
                        raise Refused(f"{n}: XARA with {bad_call}: xara running {running}, status {words[:120]!r}")
                    st.confirm(words[:80])
            with o.step(f"{n}: XARA with the radio's own call: running, 8300 and 8301 listening") as st:
                oc._winlink(r, {"enabled": True, "modem_choice": "xara", "mycall": ""}, timeout=90)
                last, running = _xara_wait(r, lambda c, run: run)
                time.sleep(3.0)
                ports = oa.ssh(r, "netstat -ltn 2>/dev/null | grep -E '127.0.0.1:830[01] '; true")
                conf_file = oa.ssh(r, "ls /run/winlink/xara.conf 2>/dev/null; true").strip()
                out["own"] = {"running": running, "ports": len(ports.splitlines()), "conf": bool(conf_file)}
                if not running or len(ports.splitlines()) < 2 or not conf_file:
                    raise Refused(f"{n}: XARA with its own call: {out['own']} ({ports.strip()!r})")
                st.confirm(str(out["own"]))
        return True, f"XARA's callsign rule and ports on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, body in found.items():
            try:
                oc._winlink(o.r[n], body, timeout=90)
            except Refused as e:
                o.st.ev(f"{n}: the Winlink page NOT put back ({e}): set it by hand", "bad")
        oa.home_both(o)


def t_winlink_disc(o, s, l):
    """ARDOP's DISC from another station leaves an idle radio quiet: s's Pat calls l over ARDOP on 14.105 USB-D (0.1
    W; l's Winlink on, nothing connected, not listening), then s's clean disconnect sends DISC frames: l's ardopcf hears
    them (its log) and l never keys"""
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        H.test_calls(o)
        oc.ensure_alike(o, WL_DIAL, USB_D)
        oc.classic(S)
        with oc.winlink_on(o, "ardop"):
            with oc.session(o, f"winlink-disc {s}", [s], WL_DIAL) as watch:
                oc.role(o, s)
                n0 = int(oa.ssh(L, "wc -c < /run/winlink/ardopcf.log 2>/dev/null || echo 0").strip() or 0)
                t0 = time.time()
                ps = oc.PatSession(S, f"ardop:///{H.TEST_CALLS[l]}?freq={WL_DIAL // 1000}")
                try:
                    with o.step(f"{s}'s Pat calls {l}: its first frame") as st:
                        S.wait("its first frame", lambda: S.tx or watch.why or not ps.alive(), 60)
                        if not S.tx and not ps.alive():
                            raise Refused(f"Pat ended the call without keying: {ps.done or ps.other}")
                        S.wait("the frame's end", lambda: not S.tx or watch.why, 15)
                        st.confirm(f"{time.time() - t0:.1f} s")
                    with o.step(f"{s} disconnects cleanly (DISC): {l} stays quiet 20 s") as st:
                        t_d = time.time()
                        code, body = oc._pat(S, "/api/disconnect")
                        time.sleep(20.0)
                        res.update(disconnect=(code, body[:60]), s_after=len(oc.tx_spans(S, t_d)),
                                   l_keyed=len(oc.tx_spans(L, t0)))
                        if res["l_keyed"]:
                            raise Refused(f"{l} KEYED {res['l_keyed']} time(s) for {s}'s DISC")
                        st.confirm(str(res))
                finally:
                    ps.close()
                time.sleep(3.0)
                log = oa.ssh(L, f"tail -c +{n0 + 1} /run/winlink/ardopcf.log 2>/dev/null; true")
                res["l_heard_disc"] = sum(1 for ln in log.splitlines() if "DISC" in ln)
                res["l_decoded"] = sum(1 for ln in log.splitlines() if "Decode PASS" in ln)
        if not res["s_after"]:
            return None, f"{s} sent nothing after its disconnect (no DISC on the air): {l} quiet, nothing to judge", res
        if res["l_heard_disc"]:
            return True, f"{s}'s DISC heard by {l}'s ARDOP ({res['l_heard_disc']} lines), {l} never keyed", res
        # Pat's DISC of a call never answered carries that call's session ID, which an idle ARDOP does not decode (no
        # line at all; the 0xFF DISC the patch is for was proven on ardopcf's objects, f013c953): heard is shown by l
        # decoding s's own call frame in this test, at the same level and frequency (2026-12-05: the X6200 logged the
        # ConReq, no DISC line, and stayed quiet: it was a LOOK)
        if not res["l_decoded"]:
            return None, f"{l} stayed quiet, but its ardopcf.log shows none of {s}'s frames decoded ({res})", res
        return True, f"{l}'s ARDOP decoded {s}'s call ({res['l_decoded']} frame(s)) and never keyed for its " \
                     f"{res['s_after']} DISC frame(s) (a call's session ID: no line in an idle ARDOP)", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- what each test covers, its rows ----

COVERS = {
    "kbd-cwkbd-app": (["cwkbd-usb-keyboard"], []),
    "kbd-cw-line": (["cw-kbd-line-main", "cw-kbd-mfk-speed"], ["tx-cw-line-band-plan"]),   # licence classes, Region 3
    "kbd-capslock-cw": (["input-kbd-capslock-cw-messages", "cw-kbd-capslock", "log-cw-line-capslock-l"], []),
    "kbd-paddle-keys": (["cw-kbd-bracket-paddle"], []),
    "kbd-ptt": ([], ["input-kbd-capslock-ptt"]),            # the three minutes, keyboard gone, no base data
    "cwtrainer-saver": (["cwtrainer-screensaver"], []),
    "cwtrainer-key-modes": ([], ["cwtrainer-key-modes"]),   # QSK not measured (train keys no relay)
    "paddle-tinymidi": ([], ["tinymidi-paddle"]),           # Iambic and ratio not each tried
    "paddle-usb-keys": (["usb-paddle-keyboard-type"], []),
    "paddle-usb-mouse": (["usb-paddle-mouse-type"], []),
    "paddle-usb-midi": ([], ["usb-paddle-midi"]),           # one MIDI device, the first plugged
    "paddle-usb-serial": ([], ["usb-paddle-serial"]),       # never the radio's own ports or the WR12
    "paddle-usb-iambic": (["usb-paddle-iambic"], []),
    "paddle-learn-swap": (["usb-paddle-learn-swap"], []),
    "smartcw-plug": (["smartcw-usb-network", "smartcw-web-proxy"], []),
    "smartcw-keying": ([], ["smartcw-midi-keying"]),        # paddles mode, practice mode, one keyer at a time
    "cw-beacon-refused": ([], ["cw-beacon-refused"]),       # without base data
    "qrss3-freq": (["qrss3-freq"], []),
    "qrss3-refusals": ([], ["qrss3-refusals"]),             # out of the TX ranges, no base data
    "swr-load": ([], ["settings-txcal-swr-protection", "ext-tune-swr-protection-window"]),
    "smeter-att-supply": ([], ["settings-txcal-x6200-att-supply-battery"]),
    "tx-settings-base": (["tx-settings-follow-base"], []),
    "tx-test-base": ([], ["tx-x6100-test-base"]),           # resent after a base reset
    "tx-wr12-inhibit": ([], ["tx-wr12-inhibit"]),
    "sdr-tx-daemon": ([], ["tx-sdr-transmitter-table"]),
    "sdr-tx-gui": ([], ["tx-sdr-transmitter-table"]),
    "tx-net-links": ([], ["tx-simplex-repeaters-ham-only"]),
    "tx-base-hold": ([], ["tx-base-hold-outside"]),
    "tx-trainer-table": ([], ["tx-x6200-band-table-cw-trainer"]),
    "birdie-cal-hold": (["tx-birdie-cal-hold"], []),
    "tx-no-base-data": ([], ["tx-no-base-data-refusal"]),
    "tx-no-base-data-midrun": (["tx-no-base-data-midrun"], []),
    "atu-giveup": ([], ["atu-tune-giveup"]),
    "ext-tune-atu": (["ext-tune-atu-off-above-1w"], []),
    "ext-tune-sessions": (["ext-tune-session-rules"], []),
    "digi-moni-muted": ([], ["digi-tx-monitor-muted"]),
    "voice-rec-hand-mic": (["voice-msg-record-hand-mic"], []),
    "rade-over": ([], ["rade-rec", "rade-send"]),
    "rade-reporter": ([], ["rade-freedv-reporter"]),
    "winlink-guard": (["winlink-mailbox-guard"], []),
    "winlink-telnet": (["winlink-telnet-and-gateway-list"], []),
    "winlink-voacap": (["winlink-voacap-quality"], []),
    "winlink-cli": ([], ["winlink-storage-and-cli"]),
    "winlink-xara-call": (["winlink-xara-select"], []),
    "winlink-disc": ([], ["winlink-ardop-disc-own-only"]),     # Pat's DISC: its call's session ID, not 0xFF's
}

# (name, fn(o, s, l), est s, "what"): run each way, "name x6100>x6200" and "name x6200>x6100"
PAIRS = [
    ("kbd-cwkbd-app", t_kbd_cwkbd, 90, "the CW Keyboard app typed on a keyboard: a line, Backspace, the queue "
     "decoded; Esc stops, Esc again closes (needs the keyboard)"),
    ("kbd-cw-line", t_kbd_cw_line, 180, "the main screen's CW line: the MFK's speed while open, keyed on 14.050 and "
     "7.025, nothing on 14.200 or 7.100, cleared out of the segment, Esc (needs the keyboard)"),
    ("kbd-capslock-cw", t_kbd_capslock, 120, "CapsLock+N keys a CW message, CapsLock+L logs the line, CapsLock+F's box "
     "drops the queue (needs the keyboard)"),
    ("kbd-paddle-keys", t_kbd_paddle, 60, "[ and ] the paddle in CW (decoded), the volume keys in USB (needs the "
     "keyboard)"),
    ("kbd-ptt", t_kbd_ptt, 60, "CapsLock+Space on and off, the bench's take refused meanwhile, refused outside the "
     "bands (needs the keyboard)"),
    ("smartcw-keying", t_smartcw_keying, 300, "SmartCW keying from its page in CW (decoded), nothing in USB (the "
     "owner's)"),
    ("cw-beacon-refused", t_cw_beacon_refused, 90, "MSG > CW's beacon refused on 27.185; one moved there in its pause "
     "sends nothing more"),
    ("tx-net-links", t_tx_net_links, 300, "Zello's link keys on 28.400, never on 27.185 (the owner's account and "
     "voice)"),
    ("digi-moni-muted", t_digi_moni_muted, 120, "FT8 overs at VOL 0 and 4: the TX monitor silent at 0 (the owner "
     "listens: LOOK)"),
    ("rade-over", t_rade_over, 180, "RADE: Rec dropped under a PTT, over ready, refused with no call, sent at 0.5 W "
     "and decoded with the call, Stop, Discard"),
    ("winlink-disc", t_winlink_disc, 120, "Pat's ARDOP call then a clean disconnect's DISC: the other radio's ARDOP "
     "hears it and never keys"),
]

# (name, fn(o, n), est s, role ({n} the radio, {o} the other), "what"): one test per radio, "name x6100", "name x6200"
EACH = [
    ("cwtrainer-saver", t_cwt_saver, 420, "{n} keyed at 0 W (train), {o} RX", "the CW Trainer's Calls answered by TCI "
     "keep the screensaver away (the bench's link closed), its wait lets it come, an answer ends it"),
    ("swr-load", t_swr_load, 300, "{n} TX 0.1 W into the owner's mismatched load, {o} RX", "a mismatched load (the "
     "owner's): the SWR protection stops each PTT, nothing locked; TUNE stands aside"),
    ("tx-base-hold", t_tx_base_hold, 300, "{n} keyed by the owner's hand mic at 0 W (the hold), {o} RX", "the owner's "
     "hand mic PTT on 27.185: 0 W, its words, the listener quiet, the settings kept"),
    ("atu-giveup", t_atu_giveup, 400, "{n} TX (the owner's ATU tune into a dummy load, then TUNE 0.1 W), {o} RX",
     "the owner's ATU tune into a dummy load ends in receive, its words and base log; TUNE after it"),
    ("ext-tune-atu", t_ext_tune_atu, 400, "{n} TX (TUNE 2 W into the owner's dummy load), {o} RX", "TUNE 2 W switches "
     "the ATU off and the ATU on stops it; at 1 W the ATU left on (the owner's dummy load)"),
    ("voice-rec-hand-mic", t_voice_rec, 400, "{n} RX (MSG > Voice records its hand mic), {o} RX", "MSG > Voice records "
     "the hand mic (250-3000 Hz); unplugged: 'No audio' (the owner's)"),
]

# (name, fn(o), est s, role, "what")
SINGLES = [
    ("cwtrainer-key-modes", t_cwt_key_modes, 900, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "the owner's paddle in each KEY mode with the CW Trainer open: TEST decoded"),
    ("paddle-tinymidi", t_paddle_tinymidi, 900, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "the TinyMIDI paired: TEST decoded, a volume key in USB, a touch stops a message"),
    ("paddle-usb-keys", t_paddle_usb_keys, 900, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "a Vail adapter: taken, TEST decoded, named on PADDLE, a press stops a message"),
    ("paddle-usb-mouse", t_paddle_usb_mouse, 900, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "a mouse-type paddle taken and decoded; an ordinary mouse not"),
    ("paddle-usb-midi", t_paddle_usb_midi, 600, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "a USB MIDI paddle: taken, TEST decoded"),
    ("paddle-usb-serial", t_paddle_usb_serial, 600, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "a USB serial paddle with Serial port on: taken, TEST decoded; off by default"),
    ("paddle-usb-iambic", t_paddle_usb_iambic, 900, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "Iambic A and B squeezes and K kept K, decoded"),
    ("paddle-learn-swap", t_paddle_learn_swap, 900, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "PADDLE's Learn saves the codes; Swap reverses dit and dah"),
    ("smartcw-plug", t_smartcw_plug, 600, "both RX", "SmartCW plugged: its own network (route and DNS kept), its page "
     "on 8073, the menu, no serial paddle, named on PADDLE"),
    ("qrss3-freq", t_qrss3_freq, 240, "both, one at a time, receive only (the GUI restarted, planned)",
     "QRSS3's Freq moved 20 Hz by the MFK, 80 m's untouched, kept over a restart"),
    ("qrss3-refusals", t_qrss3_refusals, 240, "both, one at a time (TX 0.1 W only if a refusal went missing)",
     "QRSS3 refused on 20 m, with LOCK, split, XIT, in USB: its words, nothing keyed"),
    ("smeter-att-supply x6200", t_smeter_att_supply, 300, "X6200 RX", "the X6200's ATT figure on battery: the "
     "meter's step and return over the owner's supply pull and plug (LOOK)"),
    ("tx-settings-base", t_tx_settings_base, 150, "both RX", "Settings' TX Cal, Audio and Info follow each base's "
     "caps; Baseband the base's version"),
    ("tx-test-base x6100", t_tx_test_base, 120, "X6100 RX", "the X6100's test base recognised, its start settings "
     "(the owner's base)"),
    ("tx-wr12-inhibit x6200", t_tx_wr12, 60, "X6200 RX (PTT and TUNE refused, the Sentry's hold on)", "the WR12 "
     "receiving: PTT and TUNE refused naming it, nothing keyed (needs the WR12)"),
    ("sdr-tx-daemon", t_sdr_tx_daemon, 60, "both RX (a test daemon's transmitter is a file)", "the SDR daemon's own "
     "TX table: 151.000 refused, 2 m, 1.25 m, 70 cm keyed into a file"),
    ("sdr-tx-gui", t_sdr_tx_gui, 60, "both RX", "G's SDR channels: 146.520 may send, 151.000 and South Korea's ranges "
     "refused (needs a HackRF or bladeRF on HOST)"),
    ("tx-trainer-table x6200", t_tx_trainer_table, 90, "X6200 keyed at 0 W (train), X6100 RX", "the X6200's base table "
     "open for its trainer on 9.500, shut on 100.000 where Start is refused"),
    ("birdie-cal-hold", t_birdie_hold, 900, "both RX (receivers stepped, declared)", "Birdie Cal holds both bases: "
     "nothing keyed, VFOs back, the X6200's table shut and opened; the scan at x1 whatever the zoom, its width back "
     "after"),
    ("tx-no-base-data", t_tx_no_base_data, 240, "each in turn, keyed at 0 W if not refused (the Sentry's hold)",
     "right after a GUI restart: PTT, TUNE, rigctl T 1 refused for no data from the base (LOOK if the window is "
     "missed)"),
    ("tx-no-base-data-midrun", t_tx_no_base_data_midrun, 120, "both RX", "tools/base_guard's host test; the radios' "
     "base logs' no-data lines"),
    ("ext-tune-sessions", t_ext_tune_sessions, 90, "both RX (TUNE refused, the Sentry's hold on)", "TUNE refused to "
     "an unpaired connection, a receive-only session and under a TCI client's control"),
    ("rade-reporter", t_rade_reporter, 240, "both RX", "FreeDV Reporter on qso.freedv.org (a test locator), its "
     "message saved, gone with RADE (the owner's internet)"),
    ("winlink-guard", t_winlink_guard, 180, "both RX", "Pat's mailbox: Host, Origin, Funnel refused, its CSP, the "
     "sockets' Origin check, a crafted message shown as text"),
    ("winlink-telnet", t_winlink_telnet, 420, "both RX", "Pat's Telnet session Done with the owner's account; the "
     "gateway list kept on the card"),
    ("winlink-voacap", t_winlink_voacap, 300, "both RX", "pat rmslist -q: 40 m's gateways with VOACAP's quality"),
    ("winlink-cli", t_winlink_cli, 120, "both RX", "x6100-winlink status, Pat's nice, the radio file, the password's "
     "place, calls home off"),
    ("winlink-xara-call", t_winlink_xara, 300, "both RX", "XARA refused with N0CALL and an SSID past -19, running "
     "with the radio's call (8300/8301)"),
]


def tests(Test, A, B):
    """orch's Test rows of this module"""
    out = []

    def pair(fn, s, l):
        return lambda o: fn(o, s, l)

    def each(fn, n):
        return lambda o: fn(o, n)
    for name, fn, est, what in PAIRS:
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what, pair(fn, s, l), est))
    for name, fn, est, role, what in EACH:
        for n in (A, B):
            other = B if n == A else A
            out.append(Test(f"{name} {n}", role.format(n=n.upper(), o=other.upper()), what, each(fn, n), est))
    for name, fn, est, role, what in SINGLES:
        out.append(Test(name, role, what, fn, est))
    return out
