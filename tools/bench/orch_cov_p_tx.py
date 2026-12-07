"""TX, CW, Settings > TX Cal and the radio core: the features of the coverage report's tx, cw, settings-txcal and
radio-core areas that an earlier test covered only in part (2026-11-28), each confirmed whole here (doing again what the
partial test did where the whole needs it). The partial tests are left as they are.

Each test judges itself from what the radio says exactly where it can: its state line, its message box (the remote's
msg lines), its settings by database name (cfg?), the remote's err lines, its logs and files over SSH (read only but
for what a test puts back), the web configurator and its socket, rigctl and TCI, the other radio's decoder and spectrum
over the cable; a picture read by OCR or by its pixels only where nothing else shows it (the ALC bar's grey, the carrier
on the VFO line, the tuning bars' colour, "AT hh:mm").

Safety (the bench's, absolute): every transmission through the bench's gates (orch's over(), orch_cable.session /
offset_over: the cable's word, 0.1 W unless the feature is a power level, 1 W at most, amateur bands only, one radio on
the air at a time, the Watch on both); TUNE for an external tuner at its own 0.1 W; the radio's own ATU tune only in the
test gated by the owner's owner_ok_atu_tune; nothing keyed on CB, GMRS or outside the amateur bands (the refusals tried
there are refusals, with TX outside ham bands checked off first, and a radio that keys there all the same is stopped and
fails the test); the clock moved only with owner_ok_clock; the battery and the patched X6100 bases need the owner.
Every setting, file and band memory a test changes is put back as found, and every test ends with both radios on the
Sentry's page A (orch_cov_apps.home_both).

GUI hooks these tests would want (they fail saying "needs a GUI hook" until the GUI has them):
  - remote "hkey F1|F2 1|0": the hand mic's F keys (txp-tune-key: TUNE ext. tuner on a hand mic F key);
  - remote "cfg? cw_tune_view": where the CW tuning bars are drawn and the lit bar's colour (cwp-tuner-looks under
    Amber Trey, whose CWT bars on its bar graph no picture judge here can find).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import math
import os
import re
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa
import orch_cable as oc

H = None                        # the running orch module (orch.py: orch_cov_p_tx.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))

F_CW = 14040000                 # the bench's CW frequency
F_USB = 14200000                # the bench's voice frequency
F_FT8 = 14074000
F_CB = 27185000                 # CB 19: refusals only, nothing keyed there
LSB, LSB_D, USB, USB_D, CW, CWR, AM, NFM = 0, 1, 2, 3, 4, 5, 6, 7
LOG = "/tmp/x6100_log.txt"      # the GUI's log
BK = "/mnt/bench_backups"       # the radios' backups (the data partition), never /root
HEARD_DB = 15                   # a signal heard: the listener's spectrum this far over its quiet
QUIET_DB = 10                   # nothing heard: under this over its quiet
TRAIN_W = 0.05                  # KEY Train's 0 W: the meter at most this
TUNE_T = 1                      # TUNE's own power for these tests, tenths of a watt (0.1 W)
TUNE_LIMIT_S = 10               # TUNE's time limit while a tune is started by a key (no lease): under the Watch's 16 s
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError)


# ---- small helpers ----

def _other(n):
    return H.B if n == H.A else H.A


def _gate(e):
    """A refusal that makes the run say NOT RUN: it goes out of the test as it is"""
    return str(e).startswith("needs the owner's word")


def _owner_file(name, what):
    """An owner's word of its own (~/.config/x6x00-bench/owner_ok_NAME): without it the run says NOT RUN"""
    if not os.path.exists(os.path.join(bench.STATE, f"owner_ok_{name}")):
        raise Refused(f"needs the owner's word: {what} (owner_ok_{name} not there)")


def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _lvl(L, f, t0, t1, half=600):
    """L's spectrum at f (its strongest bin within half Hz) over t0..t1, dB; None with no frames"""
    v, _ = bench.spectrum_level(L, f, t0, t1, half=half)
    return v


def _quiet(L, f, half=600, secs=1.2):
    t = time.time()
    return _lvl(L, f, t - secs, t, half)


def _rise(q, v):
    return None if q is None or v is None else round(v - q, 1)


def _watts(r, t0, t1=None):
    """r's TX meter readings (W) in t0..t1 (the remote's 't' frames)"""
    return [x[1] for x in oc.t_frames(r, t0, t1)]


def _alcs(r, t0, t1=None):
    return [x[3] for x in oc.t_frames(r, t0, t1)]


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def _rig(r, cmds):
    """rigctl's answers on r (suite_more.rig: its CAT server, one line per command)"""
    from suite_more import rig
    return rig(r.host, list(cmds))


def _sock(r, req):
    """The GUI's configurator socket on r, as the web's pages use it (suite_air_a.cfg_sock): its JSON answer"""
    import suite_air_a as aa
    return aa.cfg_sock(r.host, req)


def _states(r, t0, t1=None):
    """r's state lines in t0..t1 as dicts (the remote's last 600 lines)"""
    out = []
    with r.lock:
        lines = [(at, x) for at, x in list(r.lines) if at >= t0 and (t1 is None or at <= t1) and x.startswith("state ")]
    for at, x in lines:
        try:
            out.append((at, json.loads(x[6:])))
        except ValueError:
            pass
    return out


def _seen(r, key, t0, t1=None):
    """The values r's state took for key in t0..t1, in order, repeats dropped"""
    vals = []
    for _, st in _states(r, t0, t1):
        v = st.get(key)
        if not vals or vals[-1] != v:
            vals.append(v)
    return vals


def _errs_since(r, n0, subject):
    return [e for e in r.errs[n0:] if e.startswith(subject)]


def _log_mark(r):
    """The GUI log's length now (lines): what comes after it is this test's"""
    out = oa.ssh(r, f"wc -l < {LOG} 2>/dev/null || echo 0", 20).strip()
    return int(out) if out.isdigit() else 0


def _log_since(r, mark, pattern):
    out = oa.ssh(r, f"tail -n +{mark + 1} {LOG} 2>/dev/null | grep -E '{pattern}'; true", 20)
    return [x for x in out.splitlines() if x.strip()]


def _radio_now(r):
    """(seconds since the epoch, the minute of the day) by r's own clock in the zone its GUI shows (/mnt/tz.conf, UTC
    unless chosen: clock.c clock_tz_init)"""
    out = oa.ssh(r, 'TZ="$(cat /mnt/tz.conf 2>/dev/null || echo UTC0)"; export TZ; date "+%s %H %M %S"', 20).split()
    t, hh, mm, ss = int(out[0]), int(out[1]), int(out[2]), int(out[3])
    return t, hh * 60 + mm, ss


# OCR of the GUI's pixel font: a digit read loosely (its slashed zero reads 8, 9, 4, a, @, g, O)
DIGIT_LIKE = {"0": "0O@4896AGQD", "1": "1IL7T", "2": "2Z", "3": "38", "4": "4A", "5": "56S", "6": "65G", "7": "71T",
              "8": "836B", "9": "90G"}


def _loose_re(expect):
    """A regex over squashed OCR text (orch_cov_apps.squash) for expect, its digits matched loosely"""
    out = []
    for c in expect.upper():
        if c.isdigit():
            out.append("[" + "".join(sorted({oa.squash(x) or x for x in DIGIT_LIKE.get(c, c)})) + "]")
        elif c.isalpha():
            out.append(re.escape(oa.squash(c)))
    return "".join(out)


def _ocr_like(text, expect):
    return re.search(_loose_re(expect), oa.squash(text)) is not None


# The TX panel's title (Show TX info: "CW - 14.050.000") in the GUI's 7x12 px font, read glyph by glyph: tesseract
# read its 5 as 8 or 4 (the slashed zero) and found 14.060.000 in the header's split line (14.050.000 / 14.060.000)
# beside it (12-05, txp-split-cw). Glyphs not listed read '?'
TX_PANEL_TITLE = (160, 128, 640, 166)
_PANEL_GLYPHS = {
    "0": ".#####.|#.....#|#.....#|#....##|#...#.#|#..#..#|#.#...#|##....#|#.....#|#.....#|#.....#|.#####.",
    "1": "..#..|.##..|#.#..|..#..|..#..|..#..|..#..|..#..|..#..|..#..|..#..|#####",
    "4": "......#|.....##|....#.#|...#..#|..#...#|.#....#|#.....#|#.....#|#######|......#|......#|......#",
    "5": "#######|#......|#......|#......|#......|######.|......#|......#|......#|#.....#|#.....#|.#####.",
}


def _panel_title(path, box=TX_PANEL_TITLE, light=100):
    """The TX panel's title on a picture as its glyphs read ('?' for one not in _PANEL_GLYPHS, '.' a dot, ' ' a gap
    wider than the font's own), '' without the picture"""
    if not path or not os.path.exists(path):
        return ""
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    px = im.load()
    lit = [[px[x, y] > light for x in range(im.width)] for y in range(im.height)]
    rows = [y for y in range(im.height) if any(lit[y])]
    if not rows:
        return ""
    y0, y1 = rows[0], rows[-1]
    cols = [any(lit[y][x] for y in range(y0, y1 + 1)) for x in range(im.width)] + [False]
    out, start, last = "", None, None
    for x, c in enumerate(cols):
        if c and start is None:
            if last is not None and x - last > 5:
                out += " "
            start = x
        elif not c and start is not None:
            ink = [y for y in range(y0, y1 + 1) if any(lit[y][start:x])]
            if x - start <= 2 and ink and ink[0] >= y1 - 2:
                out += "."
            else:
                top = ink[0] if ink else y0
                pic = "|".join("".join("#" if lit[y][i] else "." for i in range(start, x)) for y in range(top, top + 12))
                out += next((g for g, t in _PANEL_GLYPHS.items() if t == pic), "?")
            start, last = None, x
    return out


# ---- the screen's words and their colours (tesseract's word boxes) ----

def _word_boxes(path, words, box=None, scale=3):
    """{WORD: (x0, y0, x1, y1)} of each of words tesseract finds on the picture (its first, landscape px), read on the
    picture grey, inverted and scaled up (the GUI's light text on dark)"""
    if not path or not os.path.exists(path) or not os.path.exists(oa.TESSERACT):
        return {}
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L")
    ox, oy = (box[0], box[1]) if box else (0, 0)
    if box:
        im = im.crop(box)
    big = ImageOps.invert(im.resize((im.width * scale, im.height * scale), Image.LANCZOS))
    tmp = f"{path}.tsv.png"
    big.save(tmp)
    try:
        out = subprocess.run([oa.TESSERACT, tmp, "-", "--psm", "11", "tsv"], capture_output=True, text=True,
                             timeout=60).stdout
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    want = {w.upper(): None for w in words}
    for line in out.splitlines()[1:]:
        p = line.split("\t")
        if len(p) < 12 or not p[11].strip():
            continue
        t = re.sub(r"[^A-Z]", "", p[11].upper())
        if t in want and want[t] is None:
            x, y, w, h = (int(p[6]), int(p[7]), int(p[8]), int(p[9]))
            want[t] = (ox + x // scale, oy + y // scale, ox + (x + w) // scale + 1, oy + (y + h) // scale + 1)
    return {k: v for k, v in want.items() if v}


def _ink(path, box):
    """The colour of the text in box (light text on dark): the mean (R, G, B) of the brighter half of its stroke pixels
    (60 over the box's ground in luma), their core and not their antialiased edges. The brightest quarter of the whole
    box before read a word with less ink dimmer: USB's ALC label, the colour of PWR's on the screen, came 52-63 apart
    from it (cwp-alc-grey 12-05); the strokes' core reads both alike, and CW's grey 226 apart"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    px = sorted(im.getdata(), key=_luma)
    ground = _luma(px[len(px) // 4])
    lit = [c for c in px if _luma(c) > ground + 60]
    if len(lit) < 6:
        lit = px[-max(1, len(px) // 4):]
    lit = lit[len(lit) // 2:]
    return tuple(round(sum(c[i] for c in lit) / len(lit)) for i in range(3))


def _cdist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _luma(c):
    return c[0] * 0.299 + c[1] * 0.587 + c[2] * 0.114


# ---- on the air from the classic screen (no Sentry hold there) ----

@contextlib.contextmanager
def _classic_tx(o, s, label, f=None, w=None):
    """s on the classic radio screen, the bench's gates and the Watch on both (orch_cable.session), s's role TX; the
    Watch yielded. The classic screen is left after (the caller's home)"""
    oc.classic(o.r[s])
    with oc.session(o, label, [s], f, w=w) as watch:
        oc.role(o, s)
        yield watch


def _keyed(fn):
    """fn() in a thread: (the thread, a dict its result goes to)"""
    got = {}

    def run():
        try:
            got["r"] = fn()
        except Exception as e:  # noqa: BLE001  (said by the caller)
            got["e"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, got


def _joined(th, got, secs=40):
    th.join(secs)
    if "e" in got:
        raise got["e"] if isinstance(got["e"], Refused) else Refused(f"{got['e']}")
    return got.get("r")


def _split_set(o, S, fa, ma, fb, mb):
    """S's VFO A on fa in ma, VFO B on fb in mb, A in use, split on (each confirmed)"""
    o.changing += 1
    try:
        bench.ensure(S, {"split": 0, "vfo": 0})
        bench.ensure(S, {"vfo": 1})
        bench.ensure(S, {"freq": fb, "mode": mb})
        bench.ensure(S, {"vfo": 0})
        bench.ensure(S, {"freq": fa, "mode": ma})
        bench.ensure(S, {"split": 1})
    finally:
        o.changing -= 1


def _split_clear(o, S, fa, ma):
    """S's split off, VFO B made A's again (on fa in ma) and A in use: B's memory as an unsplit radio's"""
    o.changing += 1
    try:
        bench.ensure(S, {"split": 0, "vfo": 0})
        bench.ensure(S, {"vfo": 1})
        bench.ensure(S, {"freq": fa, "mode": ma})
        bench.ensure(S, {"vfo": 0})
        bench.ensure(S, {"freq": fa, "mode": ma})
    finally:
        o.changing -= 1


# ---- TUNE for an external tuner, at its own 0.1 W ----

def tune_over(o, s, l, f, label, during, renew=True, start=None, mode=USB, in_over=True, ignore_mode=None):
    """TUNE from s on f at its own power (TUNE_T tenths), l listening: inside orch's over() (the Sentry's G, s armed,
    the Watch) or, in_over False, from where s is (the classic screen, an app: orch_cable.session). Started by start()
    (a key) or the remote's 'tune 1 HOLD'; the lease renewed every 0.8 s while ctl['renew']; during(watch, ctl) while
    it tunes; 'tune 0' and s off the air after, whatever happens. TUNE sends as USB-D: declared. ctl: on (tune 1
    seen), hold, renew, q (l's quiet at f before it)"""
    S, L = o.r[s], o.r[l]
    ctl = {"on": None, "hold": o.hold(), "renew": renew}
    halt = threading.Event()

    def lease():
        while not halt.is_set():
            if ctl["renew"]:
                try:
                    S.send(f"tune 1 {ctl['hold']}")
                except OSError:
                    return
            halt.wait(0.8)

    def body(watch):
        with o.step(f"{s}'s TUNE power {TUNE_T / 10} W") as st:
            if int(S.state.get("tpwr", -1)) != TUNE_T:
                bench.ensure(S, {"tpwr": TUNE_T})
            st.confirm(f"tpwr {S.state.get('tpwr')}, its limit {S.state.get('tune_s')} s")
        time.sleep(1.2)
        ctl["q"] = _quiet(L, f, 3000)
        th = None
        n0 = len(S.errs)
        try:
            if start:
                start()
            else:
                S.send(f"tune 1 {ctl['hold']}")
            t_ask = time.time()
            while time.time() - t_ask < 4 and not watch.why and S.state.get("tune") != 1:
                if _errs_since(S, n0, "tune:"):
                    break
                time.sleep(0.05)
            if S.state.get("tune") != 1:
                raise Refused(f"{s}: TUNE did not start (it said {S.errs[n0:][-2:] or oc.msgs_since(S, t_ask)[-2:]})")
            ctl["on"] = time.time()
            th = threading.Thread(target=lease, daemon=True)
            th.start()
            during(watch, ctl)
        finally:
            halt.set()
            if th:
                th.join(2.0)
            S.send("tune 0")
            try:
                S.wait("TUNE off and off the air", lambda: S.state.get("tune") == 0 and not S.tx, 5)
            except Refused:
                S.stop()
        if watch.why:
            raise Refused(watch.why)

    lm = ignore_mode if ignore_mode is not None else mode if in_over else int(L.state.get("mode", mode))
    with bench.apart({"mode": [(USB_D, lm)], "filter": bench.STEPPED},
                     f"{label}: TUNE sends as USB-D (its filter), {l} in mode {lm}"):
        if in_over:
            H.over(o, s, l, f, mode, label, body)
        else:
            with oc.session(o, label, [s], f) as watch:
                oc.role(o, s)
                body(watch)
    return ctl


# ==== CW ==========================================================================================================

# ---- cwp-alc-grey: the ALC bar grey in CW, on the TX panel and in the S-meter box ----

ALC_GREY_MIN = 40               # in CW the ALC label this far (RGB) from the PWR label's colour, and dimmer
ALC_SAME_MAX = 30               # in USB the two labels alike within this


def _alc_look(o, S, label):
    """S's screen now: the colours of its PWR and ALC labels (the TX panel's or the S-meter box's), and the picture"""
    p = oa.shot(o, S, label)
    if not p:       # the GUI's screen not written in time (12-05: the X6200 keying up in USB, no picture at all): again
        time.sleep(0.5)
        p = oa.shot(o, S, label)
    boxes = _word_boxes(p, ("PWR", "ALC", "SWR"))
    if "ALC" not in boxes and "PWR" in boxes and "SWR" in boxes:
        # tesseract missed the dim grey word (the X6200's TX panel in CW, 12-05): the rows are evenly spaced, PWR, SWR,
        # ALC, so its box is SWR's moved down by SWR's step from PWR (on the saved pictures: within a pixel of the
        # word's own box on both radios, both views)
        (_, py0, _, _), (sx0, sy0, sx1, sy1) = boxes["PWR"], boxes["SWR"]
        boxes["ALC"] = (sx0, 2 * sy0 - py0, sx1, sy1 + sy0 - py0)
    if "PWR" not in boxes or "ALC" not in boxes:
        return {"pic": p and os.path.basename(p), "found": sorted(boxes)}
    pw, al = _ink(p, boxes["PWR"]), _ink(p, boxes["ALC"])
    return {"pic": os.path.basename(p), "pwr_ink": pw, "alc_ink": al, "apart": round(_cdist(pw, al), 1),
            "alc_dimmer": round(_luma(pw) - _luma(al), 1), "boxes": {k: boxes[k] for k in ("PWR", "ALC")}}


def t_alc_grey(o, s, l):
    """In CW the ALC bar and its label are grey on the TX panel (Show TX info, mag_alc 1) and in the S-meter box (mag_alc
    0, the box carries the readings), in USB lit as PWR's: s keys TCI CW on 14.040 CW and a TCI tone on 14.200 USB from
    the classic screen at 0.1 W, its screen photographed 2 s in each time; the ALC label's colour (tesseract's word box,
    its brightest pixels) against the PWR label's: in CW at least ALC_GREY_MIN apart and dimmer, in USB within
    ALC_SAME_MAX. The 't' frames carry an ALC reading each (the X6100's base: a few in CW on the pads; the X6200's reads
    about 0 in every mode, MANUAL "ALC in CW"). mag_alc put back"""
    S = o.r[s]
    res = {}
    try:
        for view, mag in (("TX panel", 1), ("S-meter box", 0)):
            with oa.cfg_kept(S, {"mag_alc": mag}):
                for mode, f, name in ((CW, F_CW, "CW"), (USB, F_USB, "USB")):
                    oc.ensure_alike(o, f, mode, agc=2)
                    got = {}
                    with o.step(f"{s} keyed in {name} from the classic screen, {view}: photographed on the air") as st:
                        with _classic_tx(o, s, f"cwp-alc-grey {view} {name}", f) as watch:
                            t0 = time.time()
                            if mode == CW:
                                th, kg = _keyed(lambda: oc.tci_cw(o, S, "TTTTT TTTTT TTTTT", watch))
                            else:
                                th, kg = _keyed(lambda: bench.tci_send(S, [[1000, 6.0]], watch=watch))
                            # on the air first: a TCI tone keys 3-5 s after it is asked for (12-05: the X6100's USB
                            # picture taken 2.2 s in showed the receive S-meter, no PWR or ALC)
                            S.wait("on the air", lambda: S.tx or watch.why or not th.is_alive(), 10)
                            time.sleep(1.5)
                            got = _alc_look(o, S, f"cwp-alc-grey {s} {view} {name}")
                            got["on_air_at_shot"] = bool(S.tx)
                            _joined(th, kg)
                            got["alc_t"] = [round(a, 1) for a in _alcs(S, t0)][:12]
                            got["tx_frames"] = len(oc.t_frames(S, t0))
                        st.confirm(str({k: got.get(k) for k in ("pwr_ink", "alc_ink", "apart", "alc_dimmer")}))
                    res[f"{view} {name}"] = got
                    oc.home(o, S)
        bad = []
        for view in ("TX panel", "S-meter box"):
            cw, usb = res[f"{view} CW"], res[f"{view} USB"]
            for name, g in (("CW", cw), ("USB", usb)):
                if "apart" not in g:
                    bad.append(f"{view} {name}: PWR/ALC not found in the picture (read {g.get('found')})")
                if not g.get("tx_frames"):
                    bad.append(f"{view} {name}: no TX meter frames ('t') while it sent")
            if "apart" in cw and (cw["apart"] < ALC_GREY_MIN or cw["alc_dimmer"] <= 0):
                bad.append(f"{view} CW: ALC {cw['alc_ink']} against PWR {cw['pwr_ink']} ({cw['apart']} apart): not grey")
            if "apart" in usb and usb["apart"] > ALC_SAME_MAX:
                bad.append(f"{view} USB: ALC {usb['alc_ink']} against PWR {usb['pwr_ink']} ({usb['apart']} apart): "
                           f"grey out of CW")
        if s == H.A and not any((a or 0) > 0 for a in res["TX panel CW"].get("alc_t", [])):
            bad.append(f"the X6100's CW 't' frames carry no ALC reading ({res['TX panel CW'].get('alc_t')})")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: in CW the ALC label grey on the TX panel ({res['TX panel CW']['apart']} from PWR's colour) "
                      f"and in the S-meter box ({res['S-meter box CW']['apart']}); in USB lit as PWR's "
                      f"({res['TX panel USB']['apart']}, {res['S-meter box USB']['apart']}); CW's ALC readings "
                      f"{res['TX panel CW'].get('alc_t', [])[:4]}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cwp-own-carrier: the own carrier on the VFO line while sending CW ----

# the classic screen's zoomed spectrum (landscape px) below the TX info pop-up (x 150-650, y 125-315) and inside the
# frame's borders (x 4 and 796): the pop-up's and the frame's edges are lines down the picture too, and the whole
# screen's box took them for the carrier (x 796, then x 150 inside the frame, 12-06: every own picture since 12-05).
# On a quiet screen nothing stands out in these rows (0.0x on two pictures, 12-06)
WF_BOX = (8, 320, 792, 404)
LINE_TOL_PX = 6                 # the own carrier's column within this of where a station on the dial is drawn
LINE_MIN_X = 3.0                # and standing this many times over the columns' median


def _carrier_col(path, box=WF_BOX):
    """(the column (x, landscape px) where the picture's spectrum and waterfall stand out most, how many times its
    excess over each row's median is the columns' median)"""
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    w, h = im.size
    px = im.load()
    cols = [0.0] * w
    for y in range(0, h, 2):
        row = [px[x, y] for x in range(w)]
        med = sorted(row)[w // 2]
        for x in range(w):
            if row[x] > med:
                cols[x] += row[x] - med
    sm = [sum(cols[max(0, x - 1):x + 2]) for x in range(w)]
    x = max(range(w), key=lambda i: sm[i])
    base = sorted(sm)[w // 2] or 1.0
    return box[0] + x, round(sm[x] / base, 1)


def t_own_carrier(o, s, l):
    """While s sends CW (and CW-R) from the classic screen its own carrier is drawn on the VFO line (#191): s's screen
    photographed 2.5 s into its own keying (after 8 s of quiet, so nothing earlier is on its waterfall), then 2.5 s
    into l's keying on the same dial (a station on the dial: where the line is, the radios a few Hz apart); the column
    where each picture's spectrum and waterfall stand out: the own carrier's within LINE_TOL_PX of the station's, both
    LINE_MIN_X over the rest"""
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        for mode, name in ((CW, "CW"), (CWR, "CW-R")):
            got = {}
            # l on the Sentry's G (held receive only) first: G tunes its own channel when it opens (52.525 FM), and
            # set the other way round l stayed there and s keyed 'not set as' l (12-05, both ways). over() does the same
            bench.open_page(L, "G")
            oc.ensure_alike(o, F_CW, mode, agc=2)
            oc.classic(S)
            time.sleep(8.0)
            with o.step(f"{s} keys {name}: its own screen photographed on the air") as st:
                with _classic_tx(o, s, f"cwp-own-carrier own {name}", F_CW) as watch:
                    th, kg = _keyed(lambda: oc.tci_cw(o, S, "TTTTTT TTTTTT", watch))
                    time.sleep(2.5)
                    p_own = oa.shot(o, S, f"cwp-own-carrier {s} own {name}")
                    _joined(th, kg)
                got["own"] = _carrier_col(p_own) if p_own else None
                st.confirm(f"its strongest column {got['own']}")
            oc.classic(S)

            def body(watch):
                th2, kg2 = _keyed(lambda: oc.tci_cw(o, L, "TTTTTT TTTTTT", watch))
                time.sleep(2.5)
                got["p_station"] = oa.shot(o, S, f"cwp-own-carrier {s} hears {l} {name}")
                _joined(th2, kg2)
            with o.step(f"{l} keys {name} on the dial: {s}'s screen photographed hearing it (the line's place)") as st:
                H.over(o, l, s, F_CW, mode, f"cwp-own-carrier station {name}", body, agc=2, pages=False)
                for r in (S, L):
                    r.take_control()
                got["station"] = _carrier_col(got["p_station"]) if got.get("p_station") else None
                st.confirm(f"the station's column {got['station']}")
            got.pop("p_station", None)
            res[name] = got
            oc.home(o, S)
        bad = []
        for name in ("CW", "CW-R"):
            g = res[name]
            if not g.get("own") or not g.get("station"):
                bad.append(f"{name}: a picture missing ({g})")
                continue
            (xo, ko), (xs, ks) = g["own"], g["station"]
            if ks < LINE_MIN_X:
                bad.append(f"{name}: {l}'s station did not stand out on {s}'s screen ({ks}x): no line to judge by")
            elif ko < LINE_MIN_X:
                bad.append(f"{name}: no carrier of its own stood out on {s}'s screen while it sent ({ko}x at x {xo})")
            elif abs(xo - xs) > LINE_TOL_PX:
                bad.append(f"{name}: its own carrier drawn at x {xo}, the line (a station on the dial) at x {xs}")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}'s own carrier on the VFO line: CW at x {res['CW']['own'][0]} (the line {res['CW']['station'][0]}),"
                      f" CW-R at x {res['CW-R']['own'][0]} (the line {res['CW-R']['station'][0]})"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cwp-dec-snr: Dec SNR 5 copies, 30 misses, the listener's attenuator on ----

DEC_RFG = {"x6100": [55], "x6200": [15, 8, 4, 1]}   # the listener's RF gain tried with its ATT on, from
                                                    # orch_cable.CW_WEAK_RFG down. The X6100's attenuator takes its own
                                                    # noise down with the signal: the decoder had the X6200's 0.1 W at
                                                    # 35-42 dB at RF gain 55, 40, 25 and 10 alike (12-05)
DEC_UNDER = 30.0                # the decoder's own SNR, its 90th percentile over the weak over, under Dec SNR's top
DEC_FLOOR = 9.0                 # and its median over this: Dec SNR 5 has a mark to copy
DEC_OVER = 33.0                 # an over the decoder had at a median over this: Dec SNR 30 must copy it
DEC_COPY = 0.7                  # a copy: the print's letters this alike to TESTTEST (difflib) or more ('TEIT TEIT',
                                # 0.75: weak overs from the X6100 lose a dit of each S at either threshold, 12-05)
DEC_NONE = 0.4                  # a refusal: this alike or less ('', 'TEI' 0.36)


def _dec_alike(text):
    """How alike the decoder's print is to TEST TEST, its letters only (0-1)"""
    import difflib
    return round(difflib.SequenceMatcher(None, re.sub(r"[^A-Z]", "", (text or "").upper()), "TESTTEST").ratio(), 2)


def t_dec_snr(o, s, l):
    """Dec SNR (CW 2:2, cw_decoder_snr_3, 5-30 dB, default 8): s keys 'TEST TEST' at 0.1 W, 20 WPM. At full gain Dec
    SNR 5 copies. Then l's attenuator on and its RF gain stepped down (declared) until Dec SNR 30 prints next to
    nothing of it (DEC_NONE): Dec SNR 5 must copy it at that same level (DEC_COPY: a weak over loses a dit here and
    there at either threshold), the threshold judged by the decoder itself. The bench's replay of each
    over (orch_cable._decoder_snr, the X6200's resonance taken out as its decoder does) is the evidence, and a fail
    where it had the over under 30 (90th percentile under DEC_UNDER, median over DEC_FLOOR) and 30 still copied it. The
    replay starts fresh, the radio's decoder does not: on the X6200 it had weak overs at 37-39 dB that Dec SNR 30
    printed nothing of (12-05), so the replay no longer picks the level. Where 30 copies TEST at every level the bench
    makes (the X6100 listening: its attenuator takes its own noise down with the signal) and the replay had it at a
    median over DEC_OVER, that copy is the threshold's other side; else it fails, saying so. ATT, RF gain and Dec SNR
    put back"""
    L = o.r[l]
    res = {}
    try:
        text, _ = oc.cw_over(o, s, l, "TEST TEST", "cwp-dec-snr 5 full", listener_cfg={"cw_decoder_snr_3": 5},
                             sender_cfg=oc.CW_DEC_SPEED)
        res["snr5_full"] = text
        if "TEST" not in text:
            return False, f"Dec SNR 5 at full gain: {l} printed {text!r}", res
        peak = oc._base_peak(L)
        att0, rfg0 = int(L.state.get("att", 0)), int(L.state.get("rfg", 100))
        tried, chosen = [], None
        try:
            with bench.apart({"att": bench.STEPPED, "rfg": bench.STEPPED},
                             f"cwp-dec-snr: {l}'s attenuator and RF gain bring the signal under Dec SNR 30"):
                for rfg in DEC_RFG.get(l, [15, 8, 4, 1]):
                    i30 = {}
                    t30, _ = oc.cw_over(o, s, l, "TEST TEST", f"cwp-dec-snr 30 att rfg {rfg}",
                                        listener_cfg={"cw_decoder_snr_3": 30}, listener_set={"att": 1, "rfg": rfg},
                                        info=i30, sender_cfg=oc.CW_DEC_SPEED)
                    d30 = oc._decoder_snr(i30.get("wav"), peak)
                    tried.append({"rfg": rfg, "heard_db": i30.get("heard"), "decoder": d30, "text": t30})
                    a30 = _dec_alike(t30)
                    tried[-1]["alike"] = a30
                    if a30 >= DEC_COPY and d30 and d30[2] < DEC_UNDER and d30[0] > DEC_FLOOR:
                        res["tried"] = tried
                        return False, (f"Dec SNR 30 copied {t30!r} from an over the replay had at {d30} dB (ATT on, "
                                       f"RF gain {rfg})"), res
                    if a30 <= DEC_NONE:
                        chosen = (rfg, t30, d30)
                        i5 = {}
                        t5, _ = oc.cw_over(o, s, l, "TEST TEST", f"cwp-dec-snr 5 att rfg {rfg}",
                                           listener_cfg={"cw_decoder_snr_3": 5}, listener_set={"att": 1, "rfg": rfg},
                                           info=i5, sender_cfg=oc.CW_DEC_SPEED)
                        res.update(snr5_weak=t5, decoder5=oc._decoder_snr(i5.get("wav"), peak))
                        break
                    if d30 and d30[0] <= DEC_FLOOR:
                        break               # weaker than Dec SNR 5 could copy: no step further
        finally:
            bench.ensure(L, {"att": att0, "rfg": rfg0})
        res["tried"] = tried
        if not chosen:
            over = [t for t in tried if t["decoder"] and t["decoder"][0] >= DEC_OVER and t["alike"] >= DEC_COPY]
            if not over:
                return False, (f"the bench could not bring {s}'s 0.1 W under Dec SNR 30 at {l} with its attenuator on: "
                               f"{[(t['rfg'], t['decoder'], t['text']) for t in tried]} (the replay's SNR: median, "
                               f"10th, 90th)"), res
            # 30 copied at every level (the X6100's attenuator scales its own noise): the threshold's other side, 30
            # lets through what is over it; its refusal of a weaker over is judged with the other radio listening
            best = max(over, key=lambda t: t["decoder"][0])
            res["over30"] = best
            return True, (f"{l}'s attenuator takes its own noise down with the signal: Dec SNR 30 copied every over "
                          f"({[(t['rfg'], t['decoder'], t['text']) for t in tried]}), the replay had them over "
                          f"{DEC_OVER:.0f} dB; at full gain Dec SNR 5 copied {text!r}. 30's refusal of a weaker over "
                          f"is judged with {s} listening"), res
        rfg, t30, d30 = chosen
        res.update(rfg=rfg, snr30_text=t30, decoder30=d30)
        res["alike5"] = _dec_alike(res["snr5_weak"])
        if res["alike5"] < DEC_COPY:
            return False, (f"Dec SNR 30 printed {t30!r} at ATT on, RF gain {rfg}, and Dec SNR 5 missed "
                           f"({res['snr5_weak']!r}) the same level (the replay's {res['decoder5']})"), res
        return True, (f"ATT on, RF gain {rfg}: Dec SNR 30 printed {t30!r}, Dec SNR 5 copied {res['snr5_weak']!r} "
                      f"(the replay had them at {d30} and {res['decoder5']} dB: median, 10th, 90th); at full gain 5 "
                      f"copied {text!r}"), res
    except Refused as e:
        return False, str(e), res


# ---- cwp-key-train: KEY Train in every key mode, the split TX VFO, TUNE and out of CW ----

def t_key_train(o, s, l):
    """KEY Train (key_train 1) on s: in CW, TCI CW 'TEST' at PWR 0.1 W in each KEY mode (key_mode 0, 1, 2): the
    sidetone only, l's decoder empty and its spectrum flat at the carrier. The X6200's base goes into TX at 0.0 W for
    it (ON AIR, 'KEY Train: sidetone only, 0 W' said); the X6100's is not keyed at all (nothing to say). In split with
    VFO B in CW and A in AM (declared), the remote's PTT refused ('KEY Train: sidetone only, no PTT'): not on the air,
    nothing heard (the bases' 0 W is not silent, train_ptt_refused), and with Train off the same PTT heard (the
    control); TUNE under Train in CW keeps its own 0.1 W (heard, no Train message); out of CW (USB) a TCI tone under
    Train goes out (heard); Train off in CW: l decodes TEST. Train, the key mode, split and VFO B put back"""
    S, L = o.r[s], o.r[l]
    res = {"modes": {}}
    try:
        km0 = str(oa.cfg(S, "key_mode"))
        with oa.cfg_kept(S, {"key_train": 1}):
            t_first = time.time()
            for km in (0, 1, 2):
                info = {}
                with oa.cfg_kept(S, {"key_mode": km}):
                    text, (on, off) = oc.cw_over(o, s, l, "TEST", f"cwp-key-train mode {km}", check_power=False,
                                                 info=info)
                w = _watts(S, on, off + 1)
                # l's spectrum at the carrier during the script against the second before it (the Watch's own
                # figure is None when the sender's meter reads 0 W)
                heard = info.get("heard")
                if heard is None:
                    heard = _rise(_lvl(L, F_CW, on - 1.5, on - 0.2), _lvl(L, F_CW, on + 0.3, off))
                res["modes"][km] = {"text": text, "w_max": max(w) if w else None, "heard_db": heard,
                                    "on_air": bool(oc.tx_spans(S, on - 1, off + 1))}
            res["said"] = [m for m in oc.msgs_since(S, t_first) if "KEY Train" in m][:2]
            # the split TX VFO: A in AM (its PTT a carrier), B in CW: the PTT held at 0 W
            res["split"] = _train_split(o, s, l, train=True)
            # TUNE keeps its own power under Train
            oc.ensure_alike(o, F_CW, CW, agc=2)
            got = {}
            t_tune = time.time()

            def tdur(watch, ctl):
                time.sleep(2.5)
                got["heard"] = _rise(ctl["q"], _lvl(L, F_CW, ctl["on"] + 0.8, time.time(), 3000))
                got["w"] = _med(_watts(S, ctl["on"] + 0.8))
            tune_over(o, s, l, F_CW, "cwp-key-train TUNE under Train", tdur, mode=CW)
            got["said"] = [m for m in oc.msgs_since(S, t_tune) if "KEY Train" in m]
            res["tune"] = got
            # out of CW: not held
            usb = {}

            def ubody(watch):
                q = _quiet(L, F_USB + 1000, 300)
                _, t0, t1 = bench.tci_send(S, [[1000, 4.0]], watch=watch)
                usb.update(heard=_rise(q, _lvl(L, F_USB + 1000, t0 + 0.8, t1 - 0.2, 300)), w=_med(_watts(S, t0 + 0.8, t1)))
            H.over(o, s, l, F_USB, USB, "cwp-key-train USB under Train", ubody)
            res["usb"] = usb
        bench.cfg_set(S, "key_mode", km0)
        res["split_off"] = _train_split(o, s, l, train=False)
        text2, _ = oc.cw_over(o, s, l, "TEST TEST", "cwp-key-train off", sender_cfg=oc.CW_DEC_SPEED)
        res["off_text"] = text2
        bad = []
        aired = [km for km, g in res["modes"].items() if g["on_air"]]
        for km, g in res["modes"].items():
            if g["w_max"] is not None and g["w_max"] > TRAIN_W:
                bad.append(f"key mode {km}: {g['w_max']} W on the air")
            if "TEST" in g["text"] or (g["heard_db"] or 0) >= QUIET_DB:
                bad.append(f"key mode {km}: {l} decoded {g['text']!r}, heard {g['heard_db']} dB")
        if aired and not res["said"]:
            bad.append(f"key modes {aired}: ON AIR under Train with no 'KEY Train: sidetone only, 0 W' said")
        sp, so = res["split"], res["split_off"]
        if not so.get("heard_any"):
            bad.append(f"split with Train off: the control PTT not heard by {l} ({so}): nothing to judge Train's by")
        if sp.get("on_air") or sp.get("heard_any") or (sp.get("w") or 0) > TRAIN_W:
            bad.append(f"split, B in CW, Train on: the PTT went out ({sp})")
        elif not any("no PTT" in m for m in sp.get("said") or []):
            bad.append(f"split, B in CW, Train on: the PTT refused without 'KEY Train: sidetone only, no PTT' ({sp})")
        tg = res["tune"]
        if (tg.get("heard") or 0) < HEARD_DB or tg.get("said"):
            bad.append(f"TUNE under Train: heard {tg.get('heard')} dB, said {tg.get('said')} (its own 0.1 W wanted)")
        if (res["usb"].get("heard") or 0) < HEARD_DB:
            bad.append(f"USB under Train: the tone heard {res['usb'].get('heard')} dB (not held out of CW wanted)")
        if "TEST" not in text2:
            bad.append(f"Train off: {l} decoded {text2!r}")
        if bad:
            return False, "; ".join(bad), res
        air = (f"ON AIR at 0 W, {res['said'][0]!r}" if aired else "the base not keyed (sidetone only)")
        return True, (f"Train on: TCI CW in key modes 0/1/2 {air}, nothing heard; split's CW TX VFO refused the PTT "
                      f"({sp['said'][0]!r}; heard {sp.get('heard_b')} dB, {so.get('heard_b')} with Train off); TUNE heard "
                      f"{tg['heard']} dB at its own power; USB heard {res['usb']['heard']} dB; Train off: {text2!r}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _train_split(o, s, l, train):
    """s in split, A 14.200 AM (in use), B 14.203 CW; l on 14.200 AM; s's PTT 3 s at 0.1 W (the remote's lease): s's
    meter, l's spectrum at A and B, and what s said. Split and B cleared after"""
    S, L = o.r[s], o.r[l]
    fa, fb = F_USB, F_USB + 3000
    got = {"train": train}
    try:
        with bench.apart({"split": (1, 0), "vfo": bench.STEPPED},
                         f"cwp-key-train: {s} in split, VFO B {fb} CW (its TX VFO), A {fa} AM; {l} on A"):
            oc.ensure_alike(o, fa, AM, agc=2)
            oc.classic(S)
            _split_set(o, S, fa, AM, fb, CW)
            with oc.cfg_kept(S, {"key_train": 1 if train else 0}):
                with oc.session(o, f"cwp-key-train split train {train}", [s], fa) as watch:
                    oc.role(o, s)
                    time.sleep(1.2)
                    qa, qb = _quiet(L, fa, 600), _quiet(L, fb, 600)
                    hold, t0 = o.hold(), time.time()
                    while time.time() - t0 < 3.0 and not watch.why:
                        S.send(f"key PTT 1 {hold}")
                        time.sleep(0.5)
                    t1 = time.time()
                    S.send("key PTT 0")
                    S.wait("off the air", lambda: not S.tx, 4)
                    got.update(on_air=bool(oc.tx_spans(S, t0)), w=_med(_watts(S, t0 + 0.8, t1)),
                               heard_a=_rise(qa, _lvl(L, fa, t0 + 0.8, t1, 600)),
                               heard_b=_rise(qb, _lvl(L, fb, t0 + 0.8, t1, 600)),
                               said=[m for m in oc.msgs_since(S, t0) if "KEY Train" in m][:2])
                    got["heard_any"] = max(got["heard_a"] or 0, got["heard_b"] or 0) >= HEARD_DB
            _split_clear(o, S, fa, AM)
    finally:
        try:
            _split_clear(o, S, fa, AM)
        except Refused:
            pass
        oc.home(o, S)
    return got


# ---- cwp-tuner-looks: the tuning bars in the themes and places, their colour ----

TUNER_OFF_HZ = oc.TUNER_OFF_HZ
TUNER_TOL_HZ = oc.TUNER_TOL_HZ
THEMES = ("VISION", "Amber Trey")
LOOK_BOX = (0, 0, 800, 260)     # the frequency strip and the spectrum's top (landscape px): where the bars are


def _tune_view(r):
    """The wanted hook: the remote's cfg? cw_tune_view ("PLACE X Y W H LIT #RRGGBB LEVEL": where the bars are drawn,
    the lit bar and its colour now); None from a GUI without it"""
    try:
        v = str(bench.cfg_get(r, "cw_tune_view", timeout=2)).split()
    except Refused:
        return None
    if len(v) < 7:
        return None
    return {"place": v[0], "box": tuple(int(x) for x in v[1:5]), "lit": int(v[5]), "colour": v[6],
            "level": int(v[7]) if len(v) > 7 else None}


def _hue_class(rgb):
    r, g, b = rgb
    if r > 150 and g > 130 and b < 120 and abs(r - g) < 90:
        return "yellow"
    if g > r + 30 and g > b:
        return "green"
    if r > g + 60 and r > b + 40:
        return "red"
    return "other"


def _lit_pixels(p_lit, p_rest, box=LOOK_BOX, thr=60):
    """The pixels in box much brighter and more saturated in the lit picture than in the faded one: (their count, mean
    colour, mean y)"""
    from PIL import Image
    a = Image.open(p_lit).convert("RGB").crop(box)
    b = Image.open(p_rest).convert("RGB").crop(box)
    pa, pb = a.load(), b.load()
    hits = []
    for y in range(a.height):
        for x in range(a.width):
            ca, cb = pa[x, y], pb[x, y]
            sat = max(ca) - min(ca)
            if sat > 80 and _cdist(ca, cb) > thr:
                hits.append((ca, y + box[1]))
    if not hits:
        return 0, None, None
    n = len(hits)
    col = tuple(round(sum(h[0][i] for h in hits) / n) for i in range(3))
    return n, col, round(sum(h[1] for h in hits) / n)


def _want_colour(hz):
    off = abs(hz)
    return "green" if off <= 10 else "yellow" if off <= 20 else "red"


def t_tuner_looks(o, s, l):
    """The CW tuning bars (CW 2:2 Tuner) on l, l TUNER_OFF_HZ above s (declared) while s keys VVV at 0.1 W: in the theme
    as found (in CW and in CW-R), VISION and Amber Trey (cfg theme_name, put back), on the spectrum (cw_tune_place 0)
    and in the frequency strip (1). Each: the bars' offset (cfg? cw_tune_hz) on the station's side within a bar of the
    tone measured in l's audio (CW positive, CW-R negative); a picture while lit and one 2 s after the over (faded: lit
    a second, fading in half). The lit bar's colour by its offset (green to 10 Hz, yellow to 20, red beyond): read from
    the wanted hook cfg? cw_tune_view where the GUI has it, else from the pixels that faded between the two pictures (a
    saturated colour there, its class the offset's; in the strip higher on the screen than on the spectrum). Under
    Amber Trey the bars are its bar graph's CWT, which only the hook can show"""
    from tones import TciRx, peak
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        theme0 = str(oa.cfg(L, "theme_name"))
        place0 = str(oa.cfg(L, "cw_tune_place"))
        tune0 = str(oa.cfg(L, "cw_tune"))
        runs = [(theme0, 0, CW), (theme0, 0, CWR), (theme0, 1, CW), ("VISION", 0, CW), ("VISION", 1, CW),
                ("Amber Trey", 0, CW)]
        try:
            bench.cfg_set(L, "cw_tune", 1)
            for theme, place, mode in runs:
                key = f"{theme} place {place} {'CW' if mode == CW else 'CW-R'}"
                with o.step(f"{l}'s bars in {key}") as st:
                    if str(oa.cfg(L, "theme_name")) != theme:
                        bench.cfg_set(L, "theme_name", theme)
                        time.sleep(2.0)
                    bench.cfg_set(L, "cw_tune_place", place)
                    oc.on_g_alike(o, F_CW, mode, agc=2)
                    got = {"bars": [], "views": []}
                    with bench.apart({"freq": TUNER_OFF_HZ}, f"cwp-tuner-looks: {l} {TUNER_OFF_HZ} Hz off {s}"):
                        bench.ensure(L, {"freq": F_CW + TUNER_OFF_HZ})
                        oc.classic(L)
                        kt = int(L.state.get("kt") or 700)
                        rec = TciRx(L.host)

                        def body(watch):
                            th, kg = _keyed(lambda: oc.tci_cw(o, S, "VVV VVV VVV", watch))
                            t0 = time.time()
                            snapped = False
                            while th.is_alive() and time.time() - t0 < 30:
                                try:
                                    got["bars"].append(oc._tune_hz(L))
                                except KeyError:
                                    got["old_gui"] = True
                                v = _tune_view(L)
                                if v:
                                    got["views"].append(v)
                                if not snapped and time.time() - t0 > 2.0 and got["bars"] and got["bars"][-1] is not None:
                                    got["p_lit"] = oa.shot(o, L, f"cwp-tuner-looks {key} lit")
                                    snapped = True
                                time.sleep(0.3)
                            _joined(th, kg)
                            got["t"] = (t0, time.time())
                        try:
                            oc.offset_over(o, s, l, F_CW, mode, f"cwp-tuner-looks {key}", body)
                            time.sleep(2.2)
                            got["p_rest"] = oa.shot(o, L, f"cwp-tuner-looks {key} faded")
                            x, _ = rec.audio(*got["t"])
                        finally:
                            rec.close()
                        f, _ = peak(x, kt, 120) if len(x) else (None, None)
                        oc.home(o, L)
                    lit = [b for b in got["bars"] if b is not None]
                    got["kt"], got["tone_hz"] = kt, round(f, 1) if f else None
                    got["bars_med"] = sorted(lit)[len(lit) // 2] if lit else None
                    if got.get("p_lit") and got.get("p_rest"):
                        n, col, y = _lit_pixels(got["p_lit"], got["p_rest"])
                        got.update(lit_px=n, lit_rgb=col, lit_y=y, lit_class=_hue_class(col) if col else None)
                    for k in ("p_lit", "p_rest"):
                        if got.get(k):
                            got[k] = os.path.basename(got[k])
                    got.pop("bars", None)
                    got["views"] = got["views"][-2:]
                    res[key] = got
                    st.confirm(str({k: got.get(k) for k in ("bars_med", "tone_hz", "lit_class", "lit_y")}))
        finally:
            for name, v in (("theme_name", theme0), ("cw_tune_place", place0), ("cw_tune", tune0)):
                try:
                    bench.cfg_set(L, name, v)
                except Refused as e:
                    o.st.ev(f"{l}: {name} not put back to {v}: {e}", "bad")
        bad, hook_needed = [], False
        for theme, place, mode in runs:
            key = f"{theme} place {place} {'CW' if mode == CW else 'CW-R'}"
            g = res[key]
            sign = 1 if mode == CW else -1
            if g.get("old_gui"):
                bad.append(f"{key}: no cfg? cw_tune_hz on {l}")
                continue
            if g["bars_med"] is None or not g["tone_hz"]:
                bad.append(f"{key}: bars {g['bars_med']}, tone {g['tone_hz']}")
                continue
            apart = abs(g["tone_hz"] - g["kt"])
            if g["bars_med"] * sign <= 0 or abs(abs(g["bars_med"]) - apart) > TUNER_TOL_HZ:
                bad.append(f"{key}: bars at {g['bars_med']:+d} Hz, the tone {apart:.0f} Hz off (sign {sign:+d})")
            want = _want_colour(g["bars_med"])
            if g.get("views"):
                v = g["views"][-1]
                col = tuple(int(v["colour"].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
                if theme != "Amber Trey" and _hue_class(col) != want:
                    bad.append(f"{key}: the lit bar {v['colour']} ({_hue_class(col)}), {want} wanted")
                if place == 1 and theme != "Amber Trey" and v["place"] != "strip":
                    bad.append(f"{key}: the bars drawn on {v['place']}, not in the frequency strip")
            elif theme == "Amber Trey":
                hook_needed = True
            elif g.get("lit_class") != want:
                bad.append(f"{key}: the faded pixels {g.get('lit_px')} of colour {g.get('lit_rgb')} ({g.get('lit_class')}"
                           f"), the lit bar {want} wanted for {g['bars_med']:+d} Hz")
        for theme in (theme0, "VISION"):
            a, b = res.get(f"{theme} place 0 CW", {}), res.get(f"{theme} place 1 CW", {})
            if not (a.get("views") or b.get("views")) and a.get("lit_y") and b.get("lit_y") and b["lit_y"] >= a["lit_y"]:
                bad.append(f"{theme}: the bars in the strip (y {b['lit_y']}) not above those on the spectrum "
                           f"(y {a['lit_y']})")
        if hook_needed:
            bad.append("Amber Trey's CWT bars: needs a GUI hook: cfg? cw_tune_view (where the bars are drawn and the lit "
                       "bar's colour)")
        said = "; ".join(f"{k}: {v.get('bars_med')} Hz {v.get('lit_class') or (v.get('views') or [{}])[-1].get('colour')}"
                         for k, v in res.items())
        if bad:
            return False, f"{l}'s tuning bars: " + "; ".join(bad) + f" ({said})", res
        return True, f"{l}'s tuning bars on the station's side, in the offset's colour, in every theme and place: {said}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- cwp-beacon-sched / cwp-beacon-clock: MSG > CW's beacon, Start and Until ----

BCN_TEXT = "BCN"


def _bcn_cfg(S, start=-1, until=0, sends=10, end=-1):
    for name, v in (("cw_bcn_start", start), ("cw_bcn_until", until), ("cw_bcn_sends", sends), ("cw_bcn_end", end)):
        bench.cfg_set(S, name, v)


def _bcn_shot(o, S, label):
    """MSG > CW's dialog photographed: its text (the state label, the hint, the info lines)"""
    return oa.shot_text(o, S, label, psm=11)


def _sends_in(S, t0, t1=None):
    return oc.tx_spans(S, t0, t1)


def _hhmm(m):
    return f"{m // 60 % 24:02d}:{m % 60:02d}"


def t_beacon_sched(o, s, l, clock=False):
    """MSG > CW's beacon on s (a message BCN added on the web page, taken away after; the schedule's settings by their
    database names, put back as found), l decoding, 0.1 W on 14.040:
    - Beacon off: TX sends once, at once, and nothing after;
    - page 3: Start pressed, the MFK one detent: the next 5-minute mark (a minute of the day divisible by 5, ahead of
      the radio's clock), another: 5 minutes on; Until pressed: Sends, the MFK one detent a send more; again: a time;
      again: Stopped;
    - Until 2 sends, pause 10 s: two sends, 'Beacon over: 2 sends', l decodes BCN;
    - Start at a time two minutes ahead (the screen clock's: /mnt/tz.conf's zone), Until 1 send: 'AT hh:mm' and the
      panel's 'From hh:mm ...' at once, nothing sent before it, the send at that minute (within 3 s), 'Beacon over: 1
      send';
    - a start gone by today: 'AT hh:mm' and 'Starts in 23:...' (tomorrow's), nothing sent; a start at the minute the
      clock shows now: sent at once;
    - Until a time a minute or two ahead (Start Now): sends every pause till then, none starting at or after it, then
      'Beacon over: hh:mm';
    - an end earlier than the start: the panel says 'tomorrow' for the end;
    clock (cwp-beacon-clock, the owner's owner_ok_clock): a start three minutes ahead, the radio's clock (NTP stopped)
    set forward past it while it waits: it starts then; and set past the end too: over without a send; the clock put
    back and NTP started again whatever happens"""
    S, L = o.r[s], o.r[l]
    if clock:
        _owner_file("clock", f"{s}'s clock set minutes forward with NTP stopped while its beacon waits")
    res = {}
    mid = None
    m = None
    names = ("cw_bcn_start", "cw_bcn_until", "cw_bcn_sends", "cw_bcn_end")
    was = {n: str(oa.cfg(S, n)) for n in names}
    clk = {"stepped": 0.0, "ntp_stopped": False}
    try:
        oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        mid, idx, _ = oc._cw_msg_add(S, BCN_TEXT)
        with oc.session(o, f"cwp-beacon {s}", [s], F_CW) as watch:
            oc.role(o, s)

            def fresh(beacon_s):
                nonlocal m
                if m is not None:
                    m.close()
                m = oc.MsgCw(S, idx)
                m.beacon(beacon_s)
                return m

            with o.step(f"{s}: Beacon off: TX sends once") as st:
                _bcn_cfg(S)
                fresh(0)
                L.cw = ""
                t0 = time.time()
                m.tx()
                S.wait("its send", lambda: S.tx or watch.why, 6)
                oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                time.sleep(12.0)
                res["off"] = {"sends": len(_sends_in(S, t0)), "heard": oc.cw_settled(L, 4)}
                if res["off"]["sends"] != 1:
                    raise Refused(f"Beacon off: {res['off']['sends']} sends, one wanted")
                st.confirm(str(res["off"]))
            if not clock:
                with o.step(f"{s}: page 3's Start in 5-minute steps, Until's three kinds") as st:
                    _bcn_cfg(S)
                    fresh(10)
                    m.to(3)
                    _, now_min, _ = _radio_now(S)
                    m.key("F2", rest=0.6)               # Start: the MFK sets it
                    S.send("knob mfk 1")
                    time.sleep(0.8)
                    v1 = int(oa.cfg(S, "cw_bcn_start"))
                    S.send("knob mfk 1")
                    time.sleep(0.8)
                    v2 = int(oa.cfg(S, "cw_bcn_start"))
                    m.key("F2", rest=0.6)               # done
                    ahead = (v1 - now_min) % 1440
                    u = []
                    for _ in range(3):
                        m.key("F3", rest=0.6)
                        u.append(int(oa.cfg(S, "cw_bcn_until")))
                        if u[-1] == 1:
                            n0 = int(oa.cfg(S, "cw_bcn_sends"))
                            S.send("knob mfk 1")
                            time.sleep(0.8)
                            u.append(("sends", n0, int(oa.cfg(S, "cw_bcn_sends"))))
                    res["steps"] = {"now": _hhmm(now_min), "start1": v1, "start2": v2, "until": u}
                    if v1 % 5 or not 0 < ahead <= 5 or (v2 - v1) % 1440 != 5:
                        raise Refused(f"Start's steps from {_hhmm(now_min)}: {v1} then {v2} (the next 5-minute mark, "
                                      f"then 5 minutes on)")
                    if [x for x in u if isinstance(x, int)] != [1, 2, 0] or u[1][2] != u[1][1] + 1:
                        raise Refused(f"Until's kinds {u} (sends, then a time, then stopped; a send more by the MFK)")
                    st.confirm(str(res["steps"]))
                with o.step(f"{s}: Until 2 sends, pause 10 s: two sends, 'Beacon over: 2 sends'") as st:
                    _bcn_cfg(S, until=1, sends=2)
                    fresh(10)
                    L.cw = ""
                    t0 = time.time()
                    m.tx()
                    over = oc.wait_msg(S, t0, r"beacon over: 2 sends", 50)
                    res["two"] = {"sends": len(_sends_in(S, t0)), "said": over, "heard": oc.cw_settled(L)}
                    if res["two"]["sends"] != 2 or BCN_TEXT not in res["two"]["heard"]:
                        raise Refused(f"Until 2 sends: {res['two']}")
                    st.confirm(str(res["two"]))
            with o.step(f"{s}: Start two minutes ahead, Until 1 send: 'AT hh:mm', sent at that minute") as st:
                t_r, now_min, ss = _radio_now(S)
                start = (now_min + (3 if ss > 45 else 2) + (1 if clock else 0)) % 1440
                start_at = t_r - ss + ((start - now_min) % 1440) * 60
                local_at = time.time() + (start_at - t_r)
                _bcn_cfg(S, start=start, until=1, sends=1)
                fresh(10)
                t0 = time.time()
                m.tx()
                time.sleep(1.5)
                p, txt = _bcn_shot(o, S, f"cwp-beacon {s} AT {_hhmm(start)}")
                got = {"start": _hhmm(start), "at_shown": _ocr_like(txt, "AT" + _hhmm(start)),
                       "from_shown": _ocr_like(txt, "FROM" + _hhmm(start)), "pic": p and os.path.basename(p)}
                if clock:
                    # the clock forward past the start while it waits: it starts then
                    oa.ssh(S, "/etc/init.d/S49ntp stop > /dev/null 2>&1; true")
                    clk["ntp_stopped"] = True
                    step = (local_at - time.time()) + 20.0
                    import orch_cov_w_gated as og
                    og._clock_set(S, step)
                    clk["stepped"] += step
                    t_step = time.time()
                    S.wait("the send after the clock went past the start", lambda: S.tx or watch.why, 8)
                    got["clock_start_s"] = round(time.time() - t_step, 1)
                else:
                    while time.time() < local_at - 2 and not watch.why:
                        if S.tx:
                            raise Refused(f"{s} sent before its start {_hhmm(start)}")
                        time.sleep(0.2)
                    S.wait("the send at its start", lambda: S.tx or watch.why, 8)
                    got["late_s"] = round(time.time() - local_at, 1)
                said = oc.wait_msg(S, t0, r"beacon over: 1 send", 30)
                got.update(sends=len(_sends_in(S, t0)), said=said)
                res["start"] = got
                if not got["at_shown"]:
                    raise Refused(f"no 'AT {_hhmm(start)}' read on {s}'s dialog ({' '.join(txt.split())[:160]!r})")
                if got["sends"] != 1 or (not clock and not -1.5 <= got["late_s"] <= 3.0):
                    raise Refused(f"the scheduled start: {got}")
                st.confirm(str(got))
            if clock:
                with o.step(f"{s}: a start 3 minutes ahead, Until a time 1 minute after it, the clock set past both: "
                            f"over without a send") as st:
                    t_r, now_min, ss = _radio_now(S)
                    start = (now_min + 3) % 1440
                    end = (start + 1) % 1440
                    _bcn_cfg(S, start=start, until=2, end=end)
                    fresh(10)
                    t0 = time.time()
                    m.tx()
                    time.sleep(2.0)
                    import orch_cov_w_gated as og
                    step = ((end - now_min) % 1440) * 60 - ss + 30.0
                    og._clock_set(S, step)
                    clk["stepped"] += step
                    time.sleep(6.0)
                    got = {"sends": len(_sends_in(S, t0)), "said": oc.msgs_since(S, t0)[-3:]}
                    res["past_end"] = got
                    if got["sends"]:
                        raise Refused(f"the clock set past the end: {got['sends']} sends")
                    st.confirm(str(got))
            else:
                with o.step(f"{s}: a start gone by today is tomorrow's; one at this minute starts at once") as st:
                    t_r, now_min, ss = _radio_now(S)
                    gone = (now_min - 3) % 1440
                    _bcn_cfg(S, start=gone, until=1, sends=1)
                    fresh(10)
                    t0 = time.time()
                    m.tx()
                    time.sleep(1.5)
                    p, txt = _bcn_shot(o, S, f"cwp-beacon {s} gone by")
                    time.sleep(6.0)
                    got = {"at_shown": _ocr_like(txt, "AT" + _hhmm(gone)), "tomorrow": _ocr_like(txt, "STARTSIN23"),
                           "sends": len(_sends_in(S, t0))}
                    fresh(10)
                    t_r, now_min, ss = _radio_now(S)
                    if ss > 50:
                        time.sleep(62 - ss)
                        t_r, now_min, ss = _radio_now(S)
                    _bcn_cfg(S, start=now_min, until=1, sends=1)
                    fresh(10)
                    t1 = time.time()
                    m.tx()
                    S.wait("the send at once", lambda: S.tx or watch.why, 5)
                    got["now_start_s"] = round(time.time() - t1, 1)
                    oc.wait_msg(S, t1, r"beacon over: 1 send", 30)
                    res["gone"] = got
                    if got["sends"] or not got["at_shown"] or not got["tomorrow"]:
                        raise Refused(f"a start gone by: {got} (AT {_hhmm(gone)}, 'Starts in 23:..', nothing sent)")
                    st.confirm(str(got))
                with o.step(f"{s}: Until a time (Start Now): sends till then, then 'Beacon over: hh:mm'") as st:
                    t_r, now_min, ss = _radio_now(S)
                    end = (now_min + (2 if ss > 30 else 1)) % 1440
                    end_at = time.time() + ((end - now_min) % 1440) * 60 - ss
                    _bcn_cfg(S, start=-1, until=2, end=end)
                    fresh(10)
                    t0 = time.time()
                    m.tx()
                    said = oc.wait_msg(S, t0, r"beacon over: " + _hhmm(end), 170)
                    spans = _sends_in(S, t0)
                    late = [a for a, _ in spans if a >= end_at + 1.5]
                    got = {"end": _hhmm(end), "sends": len(spans), "said": said, "late": len(late)}
                    res["until_time"] = got
                    if len(spans) < 2 or late:
                        raise Refused(f"Until {_hhmm(end)}: {got} (two sends at least, none starting after the end)")
                    st.confirm(str(got))
                with o.step(f"{s}: an end earlier than the start: 'tomorrow' on the panel") as st:
                    t_r, now_min, ss = _radio_now(S)
                    start, end = (now_min + 60) % 1440, (now_min + 30) % 1440
                    _bcn_cfg(S, start=start, until=2, end=end)
                    fresh(10)
                    p, txt = _bcn_shot(o, S, f"cwp-beacon {s} end before start")
                    got = {"tomorrow": "TOMORROW" in oa.squash(txt), "pic": p and os.path.basename(p)}
                    res["next_day"] = got
                    if not got["tomorrow"]:
                        raise Refused(f"no 'tomorrow' on the panel for an end before the start "
                                      f"({' '.join(txt.split())[:160]!r})")
                    st.confirm(str(got))
            if m is not None:
                m.close()
                m = None
        return True, (f"{s}'s beacon: off sends once; " + ("" if clock else
                      "Start in 5-minute steps, Until's kinds; 2 sends then 'Beacon over'; ")
                      + f"AT {res['start']['start']} and sent then; "
                      + ("the clock set forward started it, past the end nothing sent" if clock else
                         f"a start gone by tomorrow's, this minute's at once; Until {res['until_time']['end']}: "
                         f"{res['until_time']['sends']} sends, then {res['until_time']['said']!r}; an end before the "
                         f"start tomorrow's")), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if m is not None:
            try:
                m.close()
            except CATCH:
                pass
        if clock and (clk["stepped"] or clk["ntp_stopped"]):
            try:
                import orch_cov_w_gated as og
                off = oa._clock_off(S)
                if abs(off) > 0.1:
                    og._clock_set(S, -off)
                oa.ssh(S, "/etc/init.d/S49ntp start > /dev/null 2>&1; true")
                res["clock_back_off_s"] = round(oa._clock_off(S), 2)
            except CATCH as e:
                o.st.ev(f"{s}: its clock not put back: {e}", "bad")
        for n, v in was.items():
            try:
                bench.cfg_set(S, n, v)
            except Refused:
                pass
        if mid is not None:
            oc._cw_msg_del(S, mid)
        oa.home_both(o)


# ==== TX ==========================================================================================================

# ---- txp-data-mode: the apps transmit in LSB-D/USB-D and come back ----

DATA_W = 0.5                    # the power-level over (after a 0.1 W one): 't' near it, not a fraction (#224)
APP_FREQS = "/mnt/app_freqs"    # app_window.c: each app's dial and mode, read as it opens


def _app_mem(r, app, f, mode):
    """r's app memory for app set to f in mode (the file kept by the caller)"""
    oa.ssh(r, f"grep -q '^{app} ' {APP_FREQS} 2>/dev/null && sed -i 's/^{app} .*/{app} {f} {mode}/' {APP_FREQS} "
              f"|| echo '{app} {f} {mode}' >> {APP_FREQS}; sync", 20)


@contextlib.contextmanager
def _ft8_preset(r, hz, label):
    """An FT8 preset of the test's on r (type 0, USB-D), as the user adds one on Frequencies > Digital modes, taken out
    after; yields its ids (none: not added). FT8 opens on the preset nearest its memory, and the table's are the bands'
    FT8 dials (HF and 6 m): a memory of 14.080 opened on 14.074, 144.174 on 50.313 (12-05)"""
    import orch_cov_p_web as pw
    pw._call(r, "/api/digital_modes", {"label": label, "freq": hz, "mode": USB_D, "type": 0}, method="PUT", want=None)
    ids = [x["id"] for x in pw._get(r, "/api/digital_modes") if x["freq"] == hz and x["type"] == 0
           and x.get("label") == label]
    try:
        yield ids
    finally:
        for i in ids:
            try:
                pw._call(r, f"/api/digital_modes/{i}", method="DELETE", want=None)
            except CATCH as e:
                print(f"{r.name}: the test's FT8 preset {hz} not taken out: {e}", flush=True)


def _rig_mode(r):
    try:
        a = _rig(r, ["m"])
        return (a[0].split() or ["?"])[0] if a else "?"
    except OSError as e:
        return f"no answer ({e})"


def _keyed_modes(S, log0):
    """The modes the GUI's transmit player keyed in since byte log0 of its log ('tx_player: keyed ... mode M': the
    base's mode for the over, -1 the radio's as it was): radio_set_tx_mode sets the base's VFO alone, so the state and
    rigctl go on showing the mode chosen, LSB or USB, through the over (12-05)"""
    out = bench.ssh(S.host, f"tail -c +{log0 + 1} /tmp/x6100_log.txt | grep -a 'tx_player: keyed' | tail -n 4; true", 20)
    return [int(m) for m in re.findall(r"tx_player: keyed.*?, mode (-?\d+)", out)]


def _app_over(o, s, l, label, start, w, during_s=2.5, end_s=20):
    """One over the app on s starts itself (start(watch): it keys), at w: s's state mode and rigctl's on the air
    (during_s in) and 2.5 s after it ended; the modes its transmit player keyed the base in (_keyed_modes); its
    meter's median"""
    S = o.r[s]
    got = {}
    with oc.session(o, label, [s], int(S.state.get("freq", 0)), w=w) as watch:
        oc.role(o, s)
        log0 = int(bench.ssh(S.host, "wc -c < /tmp/x6100_log.txt", 15).strip() or 0)
        t0 = time.time()
        start(watch)
        S.wait("on the air", lambda: S.tx or watch.why, 35)
        on = S.tx_since or time.time()
        time.sleep(during_s)
        got["rig_tx"] = _rig_mode(S) if S.tx else "(off the air already)"
        got["mode_tx"] = _seen(S, "mode", on, time.time())
        S.wait("its end", lambda: not S.tx or watch.why, end_s)
        off = time.time()
        got["w"] = _med(_watts(S, on + 1.0, off - 0.3))
        time.sleep(2.5)
        got.update(rig_after=_rig_mode(S), mode_after=int(S.state.get("mode", -1)), t=(t0, off),
                   keyed=_keyed_modes(S, log0))
    return got


def t_data_mode(o, s, l):
    """The apps transmit in LSB-D/USB-D and come back to LSB/USB (the compressor out of the way): SSTV's CALL CQ (Robot
    8) on 7.171 LSB at 0.1 W: the transmit player keyed the base in LSB-D (its log's 'tx_player: keyed ... mode 1';
    the state and rigctl keep showing LSB through the over, as chosen: radio_set_tx_mode sets the base alone), LSB
    after; on 14.230 USB at 0.5 W: USB-D (mode 3), USB after, its meter near 0.5 W (not a fraction of it, #224); RTTY
    (opened from E, which tunes its own list: both put on 7.080 LSB) its first macro: LSB-D, LSB after; FT8's CQ on
    14.074: PKTUSB on the air, USB-D kept while the app is open. The apps' memories (/mnt/app_freqs) kept and put back
    byte for byte, both radios' apps on the same dial. WeFax's transmitter has no control on the radio yet (MANUAL
    "WeFax TX"): not tried"""
    import suite_more
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        H.test_calls(o)
        with contextlib.ExitStack() as keep:
            for r in o.r.values():
                keep.enter_context(oa.file_kept(r, APP_FREQS))
            keep.enter_context(oc.cfg_kept(S, {"sstv_tx_mode": oc.SSTV_ROBOT8}))
            for f, mode, w, name in ((7171000, LSB, H.W, "sstv-lsb"), (14230000, USB, DATA_W, "sstv-usb")):
                with o.step(f"SSTV on {f} {'LSB' if mode == LSB else 'USB'} on both: {s}'s CALL CQ at {w} W") as st:
                    for r in o.r.values():
                        _app_mem(r, "SSTV", f, mode)
                    o.changing += 1
                    try:
                        for r in (L, S):
                            if not suite_more.open_app(r, "sstv"):
                                raise Refused(f"{r.name}'s SSTV app did not open")
                            time.sleep(1.0)
                        oc._same_dial(o, S, L, "SSTV")
                    finally:
                        o.changing -= 1
                    if w != H.W:
                        bench.ensure(S, {"pwr": w})
                    res[name] = _app_over(o, s, l, f"txp-data-mode {name}",
                                          lambda watch: oc._sstv_tx_menu(S, 0, watch), w)
                    res[name].update(dial=int(S.state.get("freq", 0)))
                    st.confirm(str(res[name]))
                    oa.home_both(o)
            with o.step(f"RTTY on 7.080 LSB on both: {s}'s first macro") as st:
                for r in o.r.values():
                    _app_mem(r, "RTTY", 7080000, LSB)
                o.changing += 1
                try:
                    for r in (L, S):
                        if not suite_more.open_app(r, "rtty"):
                            raise Refused(f"{r.name}'s RTTY panel did not open")
                        time.sleep(1.0)
                    # E's RTTY opens on its own list (3.585 USB-D first), not the app memory (12-05: both there)
                    oc.ensure_alike(o, 7080000, LSB)
                    oc._same_dial(o, S, L, "RTTY")
                finally:
                    o.changing -= 1

                def rtty_go(watch):
                    for _ in range(6):
                        t = oa.fkeys(S)[0]
                        if oa.flat(t[0]).upper().startswith("(RTTY 3:5"):
                            S.take_control()
                            bench.tap(S, "F2")
                            return
                        bench.tap(S, "F1")
                        time.sleep(0.6)
                    raise Refused(f"{s}: RTTY's page 3 (its macros) not found")
                res["rtty"] = _app_over(o, s, l, "txp-data-mode rtty", rtty_go, H.W, during_s=1.5)
                st.confirm(str(res["rtty"]))
                S.send("key PTT 0")
                oa.home_both(o)
        with o.step(f"FT8 on 14.074 on both: {s}'s CQ") as st:
            got = {}
            with oc.ft8_pair(o, "txp-data-mode ft8", senders=[s]) as watch:
                oc.role(o, s)
                S.send("ft8 cq")
                S.wait("its CQ", lambda: S.tx or watch.why, 32)
                time.sleep(2.5)
                got["rig_tx"] = _rig_mode(S)
                S.wait("its end", lambda: not S.tx or watch.why, 18)
                S.send("ft8 stop")
                time.sleep(2.5)
                got.update(rig_after=_rig_mode(S), mode_after=int(S.state.get("mode", -1)))
            res["ft8"] = got
            st.confirm(str(got))
        bad = []
        for name, want_mode, back_rig, back_mode in (
                ("sstv-lsb", LSB_D, "LSB", LSB), ("sstv-usb", USB_D, "USB", USB), ("rtty", LSB_D, "LSB", LSB)):
            g = res[name]
            if want_mode not in (g.get("keyed") or []):
                bad.append(f"{name}: the transmit player keyed the base in modes {g.get('keyed')} ({want_mode} wanted; "
                           f"rigctl on the air {g['rig_tx']}, the state's {g.get('mode_tx')})")
            if g["rig_after"] != back_rig or g["mode_after"] != back_mode:
                bad.append(f"{name}: after it rigctl {g['rig_after']}, mode {g['mode_after']} ({back_rig} / "
                           f"{back_mode} wanted)")
        w = res["sstv-usb"].get("w")
        if w is None or abs(w - DATA_W) > 0.2:
            bad.append(f"sstv-usb: its meter {w} W at PWR {DATA_W} W")
        if res["ft8"]["rig_tx"] != "PKTUSB" or res["ft8"]["mode_after"] != USB_D:
            bad.append(f"ft8: on the air {res['ft8']['rig_tx']}, open after {res['ft8']['mode_after']} (PKTUSB, USB-D)")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: SSTV on 7.171 keyed in LSB-D (the base; shown {res['sstv-lsb']['rig_tx']}) back to LSB; "
                      f"on 14.230 in USB-D at {w} W back to USB; RTTY on 7.080 in LSB-D back to LSB; FT8 "
                      f"{res['ft8']['rig_tx']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
        oa.home_both(o)


# ---- txp-tune-key: TUNE ext. tuner on a front key's long press, in an app, on a hand mic F key ----

def _keys(r):
    return _sock(r, {"cmd": "keys_get"})


def _tune_action(keys, which="actions"):
    return next((a for a, label in keys.get(which, []) if re.search(r"tune\s*ext", str(label), re.I)), None)


def _key_set(r, key, val):
    ans = _sock(r, {"cmd": "keys_set", "key": key, "val": val})
    if ans.get("t") != "ok":
        raise Refused(f"{r.name}: {key} not set to {val}: {ans}")


def _fst_hold(keys):
    top = next((k for k in keys.get("top", []) if k.get("id") == "fst"), None)
    return int(top["hold"]) if top else None


def _mic_row(keys, rid):
    """A hand mic key's action as Settings > Keys has it (keys_get's mic rows), None not there"""
    return next((int(x["val"]) for x in keys.get("mic", []) if x.get("id") == rid), None)


def _press_hold(S, key, secs=1.5):
    S.take_control()
    S.send(f"key {key} 1")
    time.sleep(secs)
    S.send(f"key {key} 0")


def t_tune_key(o, s, l):
    """'TUNE ext. tuner on/off' (Settings > Keys, set through the configurator socket as the web's Keys page does, put
    back after): on FST's long press, from the classic screen at TUNE's own 0.1 W (its time limit TUNE_LIMIT_S for the
    test): held 1.5 s: tune 1, 'TUNE 0.1 W, ...' said, l's spectrum up; held again: tune 0 and 'TUNE stopped'. The same
    with the FT8 app open (TUNE's tone at its TX offset). On the hand mic's F1 (mic_f1): the remote's 'hkey F1' (a hook
    the remote does not have yet: 'needs a GUI hook')"""
    S, L = o.r[s], o.r[l]
    res = {}
    h0 = mic0 = None
    try:
        keys = _keys(S)
        act, mic_act = _tune_action(keys), _tune_action(keys, "mic_actions")
        h0 = _fst_hold(keys)
        mic0 = _mic_row(keys, "mic_f1")
        if act is None or h0 is None:
            return False, f"{s}: no 'TUNE ext. tuner' action ({act}) or no FST key ({h0}) in Settings > Keys", res
        _key_set(S, "hold_fst", act)
        with oc.cfg_kept(S, {"tune_time": TUNE_LIMIT_S, "tune_pwr": 0.1}):   # TUNE at the bench's 0.1 W
            for where in ("classic", "ft8"):
                got = {}

                def during(watch, ctl, got=got):
                    t1 = time.time()
                    time.sleep(2.5)
                    got["said_on"] = [m for m in oc.msgs_since(S, ctl["on"] - 2) if m.startswith("TUNE")][:1]
                    got["heard"] = _rise(ctl["q"], _lvl(L, int(S.state.get("freq", 0)), ctl["on"] + 0.8, time.time(),
                                                         3000))
                    t2 = time.time()
                    _press_hold(S, "FST")
                    S.wait("TUNE off by the key", lambda: S.state.get("tune") == 0, 3)
                    got["off_s"] = round(time.time() - t2 - 1.5, 2)
                    # said once the tune's thread has ended, after the fade: read 0.13 s after the key it was not
                    # there yet on the X6100 (12-05), the X6200's came in time
                    try:
                        S.wait("'TUNE stopped' said", lambda: any("TUNE stopped" in m for m in oc.msgs_since(S, t1)), 3)
                    except Refused:
                        pass
                    got["said_off"] = [m for m in oc.msgs_since(S, t1) if "TUNE stopped" in m][:1]
                with o.step(f"{s}: FST held ({where}): TUNE on, held again: off") as st:
                    if where == "classic":
                        oc.ensure_alike(o, F_USB, USB, agc=2)
                        oc.classic(S)
                        tune_over(o, s, l, F_USB, f"txp-tune-key {where}", during, renew=False,
                                  start=lambda: _press_hold(S, "FST"), in_over=False)
                    else:
                        H.ft8_both(o, F_FT8)
                        try:
                            tune_over(o, s, l, F_FT8, f"txp-tune-key {where}", during, renew=False,
                                      start=lambda: _press_hold(S, "FST"), in_over=False, ignore_mode=USB_D)
                            got["app_after"] = S.state.get("app")
                        finally:
                            for r in o.r.values():
                                r.send("ft8 close")
                            oa.home_both(o)
                    res[where] = got
                    st.confirm(str(got))
                oc.home(o, S)
        with o.step(f"{s}: the hand mic's F1 set to TUNE ext. tuner: 'hkey F1' held") as st:
            if mic_act is None:
                raise Refused(f"{s}: no 'TUNE ext. tuner' among the hand mic's actions")
            _key_set(S, "mic_f1", mic_act)
            n0 = len(S.errs)
            mic = {}

            def hkey_f1():
                S.take_control()
                S.send("hkey F1 1")
                time.sleep(0.4)
                S.send("hkey F1 0")

            def mic_during(watch, ctl, got=mic):
                # in tune_over (the Watch, l listening) and waited for: 'tune 0' 1.2 s after the press came before
                # the tune had keyed (FST's keys 1.1 s after its press) and nothing was seen (12-05, both radios)
                got["tune_seen"] = True
                time.sleep(2.0)
                got["heard"] = _rise(ctl["q"], _lvl(L, int(S.state.get("freq", 0)), ctl["on"] + 0.8, time.time(), 3000))

            oc.ensure_alike(o, F_USB, USB, agc=2)
            oc.classic(S)
            try:
                tune_over(o, s, l, F_USB, "txp-tune-key mic F1", mic_during, renew=False, start=hkey_f1,
                          in_over=False)
            except Refused as e:
                mic.setdefault("why", str(e))
            no = _errs_since(S, n0, "hkey")
            if no:
                res["mic"] = {"err": no[0]}
                st.confirm(no[0])
            else:
                res["mic"] = dict(mic, tune_seen=bool(mic.get("tune_seen")))
                st.confirm(str(res["mic"]))
        bad = []
        for where in ("classic", "ft8"):
            g = res.get(where, {})
            if (g.get("heard") or 0) < HEARD_DB or not g.get("said_on") or not g.get("said_off"):
                bad.append(f"{where}: {g}")
        if res.get("ft8") and res["ft8"].get("app_after") != "FT8":
            bad.append(f"FT8: the app {res['ft8'].get('app_after')!r} after the tune")
        if "err" in res.get("mic", {}):
            bad.append(f"needs a GUI hook: hkey F1|F2 (the hand mic's F keys; the remote said {res['mic']['err']!r})")
        elif not res.get("mic", {}).get("tune_seen"):
            bad.append(f"the hand mic's F1: no tune ({res.get('mic')})")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: FST's long press started TUNE (heard {res['classic']['heard']} dB, "
                      f"{res['classic']['said_on']}) and stopped it ({res['classic']['said_off']}); the same in FT8 "
                      f"(heard {res['ft8']['heard']} dB); the hand mic's F1 too"), res
    except Refused as e:
        return False, str(e), res
    finally:
        S.send("tune 0")
        try:
            if h0 is not None:
                _key_set(S, "hold_fst", h0)
            if mic0 is not None:
                _key_set(S, "mic_f1", mic0)
        except CATCH as e:
            o.st.ev(f"{s}: Settings > Keys not put back: {e}", "bad")
        oa.home_both(o)


# ---- txp-key-tx-actions: the key actions that transmit (the ATU's tune: the owner's) ----

def t_key_tx_actions(o, s, l):
    """Key actions that transmit (the owner's owner_ok_atu_tune: the radio's own tuner keys the base's carrier, over
    1 W): FST's long press set to the tuner's tune: held, tx 1 with the TX meter's power, l's S-meter up, off by
    itself (or by the press again); then set to TUNE ext. tuner: held, tune 1, its 0.1 W heard, held again: off. FST
    and the ATU's networks (params.db's atu table) put back; the ATU off"""
    _owner_file("atu_tune", f"{s}'s ATU tune from a key: the base's own carrier, over 1 W")
    import orch_cov_w_gated as og
    S, L = o.r[s], o.r[l]
    res = {}
    h0 = rows0 = None
    try:
        keys = _keys(S)
        h0 = _fst_hold(keys)
        atu_act = next((a for a, label in keys.get("actions", []) if re.search(r"tuner:?\s*tune", str(label), re.I)
                        and not re.search(r"ext", str(label), re.I)), None)
        tune_act = _tune_action(keys)
        rows0 = og._atu_rows(S)
        if None in (h0, atu_act, tune_act):
            return False, f"{s}: FST {h0}, the tuner's action {atu_act}, TUNE ext. {tune_act}: not all in Settings > Keys", res
        top_w = og.ATU_MAX_W.get(s, 10.0)
        pads = {x.get("at"): float(x.get("watts", 0)) for x in o.c.get("profiles", {}).get("radios", {}).get("pads", [])}
        if (pads.get(s) or 0) < top_w:
            return False, f"{s}'s pad is rated {pads.get(s)} W, under the {top_w} W its tuner may send: not keyed", res
        _key_set(S, "hold_fst", atu_act)
        oc.ensure_alike(o, F_USB, USB, agc=2)
        oc.classic(S)
        bench.ensure(S, {"atu": 0, "pwr": H.W})
        with o.step(f"{s}: FST held: the tuner's tune on the air, l's S-meter up, off by itself") as st:
            with og._session(o, "txp-key-tx-actions atu", s, F_USB, watch_w=top_w) as watch:
                q = L.meter
                qs = _quiet(L, F_USB, 3000)
                t0 = time.time()
                _press_hold(S, "FST")
                S.wait("the tuner on the air", lambda: S.tx or watch.why, og.ATU_KEY_WAIT_S)
                on = time.time()
                while S.tx and not watch.why and time.time() - on < og.ATU_TUNE_MAX_S:
                    time.sleep(0.1)
                if S.tx:
                    _press_hold(S, "FST", 0.15)
                    S.send("set atu 0")
                    S.wait("off the air", lambda: not S.tx, 4)
                    raise Refused(f"{s}: the tuner on the air {og.ATU_TUNE_MAX_S:.0f} s after the press")
                off = time.time()
                m = oc.meters(L, on + 0.3, off)
                w = _watts(S, t0, off + 0.3)
                res["atu"] = {"on_s": round(off - on, 2), "w_max": max(w) if w else None,
                              "l_meter_max": max(m) if m else None, "l_quiet": q,
                              "heard": _rise(qs, _lvl(L, F_USB, on + 0.3, off, 3000))}
            time.sleep(1.0)
            bench.ensure(S, {"atu": 0})
            st.confirm(str(res["atu"]))
        _key_set(S, "hold_fst", tune_act)
        got = {}

        def during(watch, ctl):
            time.sleep(2.5)
            got["heard"] = _rise(ctl["q"], _lvl(L, F_USB, ctl["on"] + 0.8, time.time(), 3000))
            _press_hold(S, "FST")
            S.wait("TUNE off by the key", lambda: S.state.get("tune") == 0, 3)
            got["off"] = True
        with oc.cfg_kept(S, {"tune_time": TUNE_LIMIT_S, "tune_pwr": 0.1}):   # TUNE at the bench's 0.1 W
            with o.step(f"{s}: FST held: TUNE ext. tuner on at 0.1 W, held again: off") as st:
                oc.classic(S)
                tune_over(o, s, l, F_USB, "txp-key-tx-actions tune", during, renew=False,
                          start=lambda: _press_hold(S, "FST"), in_over=False)
                res["tune"] = got
                st.confirm(str(got))
        bad = []
        a = res["atu"]
        # the S-meter or the spectrum within 3 kHz of the dial: the X6100's base tunes on a carrier at the dial, under
        # USB's 100 Hz edge, and the X6200's S-meter rose 14 dB for its 4.9 W (12-05)
        s_rise = None if a.get("l_meter_max") is None else a["l_meter_max"] - (a.get("l_quiet") or -130)
        if not a.get("w_max") or max(s_rise or 0, a.get("heard") or 0) < HEARD_DB:
            bad.append(f"the tuner's tune: {a}")
        if (got.get("heard") or 0) < HEARD_DB or not got.get("off"):
            bad.append(f"TUNE ext.: {got}")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: FST's tuner tune on the air {a['on_s']} s at up to {a['w_max']} W, {l}'s S-meter "
                      f"{a['l_meter_max']} dBm, its spectrum +{a.get('heard')} dB; TUNE ext. on the same key heard "
                      f"{got['heard']} dB and stopped by it"), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        S.send("tune 0")
        try:
            S.send("set atu 0")
            if h0 is not None:
                _key_set(S, "hold_fst", h0)
        except CATCH as e:
            o.st.ev(f"{s}: FST or the ATU not put back: {e}", "bad")
        try:
            if rows0 is not None:
                og._atu_put_back(o, S, rows0)
        except CATCH as e:
            o.st.ev(f"{s}: its tuner networks not put back: {e}", "bad")
        oa.home_both(o)


# ---- txp-tune-refused: TUNE refused while on the air (TCI, PTT), over an app's slot, in a Winlink session ----

@contextlib.contextmanager
def _winlink_one(o, n, modem="ardop"):
    """Winlink on, on n alone, with modem; its settings and APP > Mail's recent gateways put back after (the other
    radio's stays as it is: off, its modem never answers)"""
    r = o.r[n]
    recent = oc.ssh(r.host, f"cat {oc.WL_RECENT} 2>/dev/null || echo NONE", 20)
    st, conf = oc._winlink(r)
    kept = {k: conf.get(k) for k in ("enabled", "modem_choice") if k in conf}
    try:
        st, _ = oc._winlink(r, {"enabled": True, "modem_choice": modem})
        if st != 200:
            raise Refused(f"{n}: Winlink not switched on ({st})")
        time.sleep(6)
        yield
    finally:
        body = {k: (v in (True, "1", 1)) if k == "enabled" else v for k, v in kept.items() if v is not None}
        if body:
            try:
                oc._winlink(r, body)
            except Refused as e:
                o.st.ev(f"{n}: Winlink NOT put back ({e}): {body}", "bad")
        try:
            if recent.strip() == "NONE":
                oc.ssh(r.host, f"rm -f {oc.WL_RECENT}", 20)
            else:
                bench.ssh(r.host, f"cat > {oc.WL_RECENT}.t && mv {oc.WL_RECENT}.t {oc.WL_RECENT}", 20, input=recent)
        except Refused as e:
            o.st.ev(f"{n}: APP > Mail's recent gateways NOT put back ({e})", "bad")


TUNE_NO = ("tune:", "controlled by")     # the remote's refusals of a TUNE: the radio's, or control held elsewhere


def _tune_tried(o, S, secs=2.0):
    """'tune 1 HOLD' sent once (a new press: o.hold()): the err line it got (None: none), and whether TUNE came on at
    all (then stopped)"""
    n0, t0 = len(S.errs), time.time()
    S.send(f"tune 1 {o.hold()}")
    went = False
    while time.time() - t0 < secs:
        went = went or S.state.get("tune") == 1
        e = _errs_since(S, n0, TUNE_NO)
        if e:
            time.sleep(0.2)
            went = went or S.state.get("tune") == 1
            break
        time.sleep(0.05)
    if went:
        S.send("tune 0")
    e = _errs_since(S, n0, TUNE_NO)
    return (e[-1] if e else None), went


def _player_keys(r):
    """How many times r's tx_player has keyed (the GUI log's 'tx_player: keyed' lines: an app's send or a tone)"""
    return int(oa.ssh(r, "grep -c 'tx_player: keyed' /tmp/x6100_log.txt || true", 20).strip() or 0)


def t_tune_refused(o, s, l):
    """TUNE (an external tuner's) refused where the radio is on the air: s sending a TCI tone at 0.1 W: the remote's
    'tune 1' refused ('err tune: on the air', or 'controlled by a TCI client': the Panel's press needs control, which
    the TCI client holds), TUNE never on; then holding the remote's PTT: 'tune 1' answered 'err tune: on the air', and
    a press at the radio (the hand mic's F1 set to TUNE ext. tuner, 'hkey F1') says 'No tune: on the air' on the
    screen (the Panel's own press is told by its err, not on the screen), TUNE never on; FT8 open on both, s's CQ armed
    for a slot and a TUNE held from 2 s before it to 1.5 s into it: that slot not sent (the app's sending never 1 in
    it, nothing keyed after the tune, l decodes no CQ of s's in it); Winlink on s alone, Pat calling l's test call over
    ARDOP (l's Winlink off: never answered) at 0.1 W: 'tune 1' between its frames (after its first: the modem connected
    is no session, a frame or Pat's QSY is) answered 'Winlink in session' (or 'on the air' while it keys), never a
    tune"""
    import suite_air_b as ab
    S, L = o.r[s], o.r[l]
    res = {}
    mic0 = None
    try:
        keys = _keys(S)
        mic_act, mic0 = _tune_action(keys, "mic_actions"), _mic_row(keys, "mic_f1")
        if mic_act is None:
            return False, f"{s}: no 'TUNE ext. tuner' among the hand mic's actions", res
        _key_set(S, "mic_f1", mic_act)
        got = {}

        def tci_body(watch):
            th, kg = _keyed(lambda: bench.tci_send(S, [[1000, 4.0]], watch=watch))
            S.wait("on the air (TCI)", lambda: S.tx or watch.why, 4)
            time.sleep(1.0)
            t0 = time.time()
            got["tci"] = _tune_tried(o, S)
            got["tci_said"] = [m for m in oc.msgs_since(S, t0) if m.startswith("No tune")][:1]
            _joined(th, kg)
            time.sleep(1.0)
            hold, t1 = o.hold(), time.time()
            while time.time() - t1 < 5.0 and not watch.why:
                S.send(f"key PTT 1 {hold}")
                if S.tx and "ptt" not in got and time.time() - t1 > 1.0:
                    got["ptt"] = _tune_tried(o, S)
                elif S.tx and "ptt" in got and "f1" not in got:
                    t2, n0 = time.time(), len(S.errs)
                    S.send("hkey F1 1")
                    time.sleep(0.3)
                    went = S.state.get("tune") == 1
                    S.send("hkey F1 0")
                    time.sleep(0.6)
                    got["f1"] = {"said": [m for m in oc.msgs_since(S, t2) if m.startswith("No tune")][:1],
                                 "went": went or 1 in _seen(S, "tune", t2, time.time()),
                                 "err": _errs_since(S, n0, "hkey")[:1]}
                time.sleep(0.4)
            S.send("key PTT 0")
        with o.step(f"{s} on the air by TCI, then by the PTT: TUNE refused 'on the air'") as st:
            H.over(o, s, l, F_USB, USB, "txp-tune-refused on the air", tci_body)
            res["on_air"] = got
            st.confirm(str(got))
        with o.step(f"{s}'s FT8 CQ armed, a TUNE over its slot's start: the slot not sent") as st:
            slot = {}
            call = H.TEST_CALLS[s]
            with oc.ft8_pair(o, "txp-tune-refused ft8", senders=[s]) as watch:
                oc.role(o, s)
                off = ab.radio_offset(S.host) or 0.0
                nxt = math.ceil((time.time() + off + 8.0) / 15.0) * 15.0       # a slot at least 8 s ahead, S's clock
                local = nxt - off
                while time.time() < local - 5.0:
                    time.sleep(0.1)
                S.send("ft8 cq")
                while time.time() < local - 2.0:
                    time.sleep(0.05)
                n0 = len(L.rows)
                hold = o.hold()
                sending = []
                t_tune = time.time()
                while time.time() < local + 1.5 and not watch.why:
                    S.send(f"tune 1 {hold}")
                    sending.append(S.ft8.get("sending"))
                    time.sleep(0.5)
                S.send("tune 0")
                t_off = time.time()
                k1 = _player_keys(S)
                S.wait("TUNE off", lambda: S.state.get("tune") == 0 and not S.tx, 4)
                while time.time() < local + 13.0 and not watch.why:
                    sending.append(S.ft8.get("sending"))
                    time.sleep(0.2)
                S.send("ft8 stop")
                time.sleep(2.0)
                # every span from the TUNE's end on, kept (s from 'tune 0'); a keying after it is one that starts a
                # second later or lasts over 1.5 s (a late FT8 send): the TUNE's own end showed one more short
                # span in the TX history on the X6100 (12-05, nothing sent: sending 0, nothing heard, no FT8 key in
                # its log)
                after = [(round(a_ - t_off, 2), round((b_ or time.time()) - a_, 2))
                         for a_, b_ in oc.tx_spans(S, t_off, local + 13.0)]
                keys_after = _player_keys(S) - k1         # the app's sends keyed in the GUI after 'tune 0'
                slot.update(tune_seen=1 in _seen(S, "tune", t_tune, t_off), sending=sorted({x for x in sending
                                                                                           if x is not None}),
                            spans_after=after, player_keys_after=keys_after,
                            keyed_after=len([x for x in after if x[0] >= 1.0 or x[1] > 1.5]) + keys_after,
                            heard=[bench.msg(r) for r in L.rows[n0:] if call in bench.msg(r)])
            res["slot"] = slot
            st.confirm(str(slot))
        with o.step(f"Pat on {s} calling {l} over ARDOP: TUNE refused 'Winlink in session'") as st:
            wl = {"errs": [], "went": False}
            oc.ensure_alike(o, oc.WL_DIAL, USB_D)
            oc.classic(S)
            with _winlink_one(o, s, "ardop"):
                with oc.session(o, "txp-tune-refused winlink", [s], oc.WL_DIAL) as watch:
                    oc.role(o, s)
                    ps = oc.PatSession(S, f"ardop:///{H.TEST_CALLS[l]}?freq={oc.WL_DIAL // 1000}")
                    try:
                        t0, framed = time.time(), False
                        while time.time() - t0 < 30 and ps.alive() and not watch.why:
                            if S.tx:
                                framed = True       # Pat's first frame: the session under way from here
                            elif framed and not L.tx:
                                e, went = _tune_tried(o, S, 1.2)
                                if e:
                                    wl["errs"].append(e)
                                wl["went"] = wl["went"] or went
                                if went or any("Winlink" in x for x in wl["errs"]):
                                    break
                                time.sleep(0.5)
                            time.sleep(0.2)
                        wl["framed"] = framed
                    finally:
                        ps.close()
                    wl["pat"] = ps.result().get("log", [])[-3:]
            res["winlink"] = wl
            st.confirm(str({k: wl[k] for k in ("errs", "went")}))
        bad = []
        oa_ = res["on_air"]
        for k, ok in (("tci", ("on the air", "controlled by a TCI client")), ("ptt", ("on the air",))):
            e, went = oa_.get(k) or (None, None)
            if went or not e or not any(x in e for x in ok):
                bad.append(f"{k}: tune answered {e!r}" + (" and CAME ON" if went else ""))
        f1 = oa_.get("f1") or {}
        if f1.get("err"):
            bad.append(f"the hand mic's F1 under the PTT: {f1['err']}")
        elif f1.get("went") or not any("on the air" in m for m in f1.get("said", [])):
            bad.append(f"the hand mic's F1 under the PTT: said {f1.get('said')}" + (" and CAME ON" if f1.get("went")
                                                                                     else ""))
        sl = res["slot"]
        if not sl["tune_seen"]:
            bad.append("the TUNE over the slot never came on: nothing to judge")
        if 1 in sl["sending"] or sl["keyed_after"] or sl["heard"]:
            bad.append(f"the slot under the TUNE: sending {sl['sending']}, keyed after it {sl['keyed_after']} "
                       f"(spans from 'tune 0' {sl.get('spans_after')}, the app's keys {sl.get('player_keys_after')}), "
                       f"{l} heard {sl['heard']}")
        w = res["winlink"]
        if not w.get("framed"):
            bad.append(f"Winlink: Pat sent no frame ({w.get('pat')}): nothing to judge")
        elif w["went"] or not any("Winlink in session" in x for x in w["errs"]):
            bad.append(f"Winlink: tune answered {w['errs'][-3:]}" + (" and CAME ON" if w["went"] else ""))
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: TUNE refused on the air by TCI ({oa_['tci'][0]!r}) and PTT ({oa_['ptt'][0]!r}, the "
                      f"mic's F1 said {f1['said'][0]!r}), the FT8 slot under a TUNE not sent, refused in Pat's "
                      f"session ({[x for x in w['errs'] if 'Winlink' in x][0]!r})"), res
    except Refused as e:
        return False, str(e), res
    finally:
        S.send("tune 0")
        S.send("key PTT 0")
        try:
            if mic0 is not None:
                _key_set(S, "mic_f1", mic0)
        except CATCH as e:
            o.st.ev(f"{s}: Settings > Keys not put back: {e}", "bad")
        oa.home_both(o)


# ---- txp-tune-restores: after TUNE everything as before ----

def _snap_keys(r):
    return {k: r.state.get(k) for k in ("freq", "mode", "split", "vfo", "pwr", "txf", "atu", "flo", "fhi", "tpwr")}


def _db_changed(before, after):
    """The rows of the settings database a tune changed: {key: (before, after)}, the radio's learned ones left out"""
    if before is None or after is None:
        return {"(not read)": (before is None, after is None)}
    keys = set(before) | set(after)
    return {k: (before.get(k), after.get(k)) for k in sorted(keys)
            if before.get(k) != after.get(k) and not bench.DB_LEARNED.search(k)}


def t_tune_restores(o, s, l):
    """After TUNE (3 s, the remote's lease, 0.1 W) everything is as before: on the classic screen in split (A 14.200
    USB, B 14.210 USB, declared): the dial, mode, VFO, split, PWR, TX frequency, ATU, filter as before, and the
    settings database (the band memories with it) unchanged, the radio's learned rows aside (at 0.1 W not even the
    ATU-off is written: it is above 1 W only); in the FT8 app with its TX offset at 1700 Hz: the app, its offset, the
    dial and mode as before; no 'tx_player: level' line in the GUI's log from either tune (the apps' TX level
    untouched). Split and VFO B put back"""
    S, L = o.r[s], o.r[l]
    res = {}
    fa, fb = F_USB, F_USB + 10000
    try:
        bench.ensure(S, {"tpwr": TUNE_T})
        mark = _log_mark(S)
        with bench.apart({"split": (1, 0), "vfo": bench.STEPPED},
                         f"txp-tune-restores: {s} in split (B {fb}), {l} on A"):
            oc.ensure_alike(o, fa, USB, agc=2)
            oc.classic(S)
            _split_set(o, S, fa, USB, fb, USB)
            time.sleep(bench.DB_SETTLE_S + 1)
            before, db0 = _snap_keys(S), bench.db_rows(S)
            with o.step(f"{s}: TUNE 3 s in split: everything as before, its settings database too") as st:
                tune_over(o, s, l, fa, "txp-tune-restores split", lambda w, c: time.sleep(3.0), in_over=False)
                time.sleep(1.0)
                after = _snap_keys(S)
                time.sleep(bench.DB_SETTLE_S + 1)
                db1 = bench.db_rows(S)
                res["split"] = {"moved": {k: (before[k], after[k]) for k in before if before[k] != after[k]},
                                "db": _db_changed(db0, db1)}
                st.confirm(str(res["split"]))
            _split_clear(o, S, fa, USB)
        oc.home(o, S)
        with o.step(f"{s}: TUNE 3 s in the FT8 app, its TX offset 1700 Hz: the app and offset as before") as st:
            H.ft8_both(o, F_FT8)
            try:
                S.send("ft8 txfreq 1700")
                S.wait("FT8's TX offset 1700", lambda: S.ft8.get("txf") == 1700, 4)
                b2 = dict(_snap_keys(S), app=S.state.get("app"), ftxf=S.ft8.get("txf"))
                tune_over(o, s, l, F_FT8, "txp-tune-restores ft8", lambda w, c: time.sleep(3.0), in_over=False,
                          ignore_mode=USB_D)
                time.sleep(1.0)
                a2 = dict(_snap_keys(S), app=S.state.get("app"), ftxf=S.ft8.get("txf"))
                res["ft8"] = {"moved": {k: (b2[k], a2[k]) for k in b2 if b2[k] != a2[k]}}
            finally:
                for r in o.r.values():
                    r.send("ft8 close")
                oa.home_both(o)
            st.confirm(str(res["ft8"]))
        res["level_lines"] = _log_since(S, mark, "tx_player: level")[-3:]
        bad = []
        for k in ("split", "ft8"):
            if res[k]["moved"]:
                bad.append(f"{k}: MOVED {res[k]['moved']}")
        if res["split"]["db"]:
            bad.append(f"the settings database changed: {list(res['split']['db'])[:6]}")
        if res["level_lines"]:
            bad.append(f"the GUI's log: {res['level_lines'][-1][-90:]!r}")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: after TUNE in split and in FT8 (offset 1700 Hz) the dial, mode, VFOs, split, PWR, TX "
                      f"frequency, ATU, filter, the app and its offset as before; the settings database unchanged; no "
                      f"TX level line"), res
    except Refused as e:
        return False, str(e), res
    finally:
        S.send("tune 0")
        try:
            _split_clear(o, S, fa, USB)
        except Refused:
            pass
        oa.home_both(o)


# ---- txp-tune-stops: TUNE stops at once on a change, saying why ----

def t_tune_stops(o, s, l):
    """TUNE (the remote's lease, 0.1 W, from the classic screen on 14.200 USB) stops within 1.5 s of each change under
    it, saying why: the frequency 1 kHz up and the band up ('TUNE stopped: tuned away'), the mode to LSB ('mode
    changed'), the VFO and split ('VFO changed'), 20 m's TX shift set from the web Bands page ('tuned away'). Each
    change declared and put back; 20 m's shift back to as found"""
    import orch_tx_rules as tr
    S, L = o.r[s], o.r[l]
    res = {}
    band = tr._band_at(S, F_USB)
    shift0 = int((band or {}).get("params", {}).get("tx_shift") or 0)
    changes = [
        ("the frequency", lambda: S.send(f"set freq {F_USB + 1000}"), "tuned away"),
        ("the band", lambda: S.send("set band 1"), "tuned away"),
        ("the mode", lambda: S.send(f"set mode {LSB}"), "mode changed"),
        ("the VFO", lambda: S.send("set vfo 1"), "VFO changed"),
        ("split", lambda: S.send("set split 1"), "VFO changed"),
        ("the TX shift", lambda: tr._shift_post(S, band, 5000), "tuned away"),
    ]
    try:
        if not band:
            return False, f"{s}: no band at {F_USB} on the web's list", res
        if shift0:
            return False, f"{s}: 20 m has a TX shift of {shift0} Hz as found: left alone", res
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "vfo": bench.STEPPED, "split": bench.STEPPED,
                          "filter": bench.STEPPED}, f"txp-tune-stops: {s}'s dial, band, mode, VFO, split and TX shift "
                                                    f"changed under TUNE on purpose, each put back"):
            for name, change, why in changes:
                oc.ensure_alike(o, F_USB, USB, agc=2)
                oc.classic(S)
                got = {}

                def during(watch, ctl, change=change, got=got):
                    time.sleep(1.5)
                    t0 = time.time()
                    change()
                    try:
                        S.wait("TUNE stopped", lambda: S.state.get("tune") == 0, 3)
                        got["off_s"] = round(time.time() - t0, 2)
                    except Refused:
                        got["off_s"] = None
                    ctl["renew"] = False
                    time.sleep(1.0)
                    got["said"] = [m for m in oc.msgs_since(S, t0) if m.startswith("TUNE")][:2]
                with o.step(f"{s}: {name} changed under TUNE: stopped, '{why}'") as st:
                    try:
                        tune_over(o, s, l, F_USB, f"txp-tune-stops {name}", during, in_over=False)
                    finally:
                        if name == "the TX shift":
                            tr._shift_post(S, band, 0)
                        o.changing += 1
                        try:
                            bench.ensure(S, {"split": 0, "vfo": 0})
                            bench.ensure(S, {"freq": F_USB, "mode": USB})
                        finally:
                            o.changing -= 1
                    res[name] = got
                    st.confirm(str(got))
        bad = []
        for name, _, why in changes:
            g = res.get(name, {})
            if g.get("off_s") is None or g["off_s"] > 1.5:
                bad.append(f"{name}: off in {g.get('off_s')} s")
            if not any(why in m for m in g.get("said", [])):
                bad.append(f"{name}: said {g.get('said')}, not '{why}'")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, f"{s}: TUNE stopped at once on each change, saying why: " + "; ".join(
            f"{n} {res[n]['off_s']} s {res[n]['said'][:1]}" for n, _, _ in changes), res
    except Refused as e:
        return False, str(e), res
    finally:
        S.send("tune 0")
        if band:
            try:
                now = int((tr._band_at(S, F_USB) or {}).get("params", {}).get("tx_shift") or 0)
                if now != shift0:
                    tr._shift_post(S, band, shift0)
            except CATCH as e:
                o.st.ev(f"{s}: 20 m's TX shift not put back: {e}", "bad")
        oa.home_both(o)


# ---- txp-tune-settings: Settings > TX Cal > EXTERNAL TUNER's power and time limit ----

def t_tune_settings(o, s, l):
    """EXTERNAL TUNER's TUNE power and time limit (tune_pwr, tune_time; set by their database names as Settings > TX
    Cal sets them, put back after): 0.1 W and 5 s (the limit's least: params 5-30 s): the state's tpwr 1 and tune_s 5,
    'TUNE 0.1 W, 5 s at most' said; the lease renewed all along, TUNE ends by itself 5 s in, 'TUNE over: 5 s limit';
    the limit 8 s: ends 8 s in; with PWR 1 W, TUNE still at its 0.1 W (l hears it as loud as at PWR 0.1 W, within
    3 dB)"""
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oc.cfg_kept(S, {"tune_pwr": 0.1, "tune_time": 5}):
            res["read"] = {"tune_pwr": oa.cfg(S, "tune_pwr"), "tune_time": oa.cfg(S, "tune_time"),
                           "tpwr": S.state.get("tpwr"), "tune_s": S.state.get("tune_s")}
            for limit, pwr in ((5, H.W), (8, H.W), (8, 1.0)):
                bench.cfg_set(S, "tune_time", limit)
                got = {}
                with o.step(f"{s}: TUNE 0.1 W, limit {limit} s, PWR {pwr} W: ends by itself") as st:
                    H.over(o, s, l, F_USB, USB, f"txp-tune-settings {limit} s PWR {pwr}",
                           lambda watch, limit=limit, got=got, pwr=pwr: _tune_in(o, s, l, watch, got, limit, pwr))
                    res[f"{limit}s_{pwr}W"] = got
                    st.confirm(str(got))
        bad = []
        rd = res["read"]
        if str(rd["tune_pwr"]) not in ("0.1", "0.10") or str(rd["tune_time"]) != "5" or rd["tpwr"] != 1 or \
                rd["tune_s"] != 5:
            bad.append(f"read back {rd}")
        for limit, pwr in ((5, H.W), (8, H.W), (8, 1.0)):
            g = res[f"{limit}s_{pwr}W"]
            if g.get("dur") is None or not limit - 1.0 <= g["dur"] <= limit + 1.0:
                bad.append(f"limit {limit} s: off after {g.get('dur')} s")
            if (g.get("heard") or 0) < HEARD_DB:
                bad.append(f"limit {limit} s, PWR {pwr} W: heard {g.get('heard')} dB")
        g5 = res["5s_0.1W"]
        if not any(re.search(r"TUNE 0\.1 W, 5 s", m) for m in g5.get("said", [])) or \
                not any("TUNE over: 5 s limit" in m for m in g5.get("said", [])):
            bad.append(f"said {g5.get('said')}")
        a, b = res["8s_0.1W"].get("heard"), res["8s_1.0W"].get("heard")
        if a is None or b is None or abs(a - b) > 3.0:
            bad.append(f"PWR 1 W moved TUNE's level: {a} dB at PWR 0.1 W, {b} dB at 1 W")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}: TUNE power 0.1 W and limit 5 s read back and said ({g5['said'][:1]}), off after "
                      f"{g5['dur']} s ({g5['said'][-1:]}); 8 s: {res['8s_0.1W']['dur']} s; PWR 1 W left TUNE at its "
                      f"own level ({a} and {b} dB)"), res
    except Refused as e:
        return False, str(e), res
    finally:
        S.send("tune 0")
        oa.home_both(o)


def _tune_in(o, s, l, watch, got, limit, pwr):
    """In an over (orch's, s armed on G): PWR set to pwr (TUNE has its own), TUNE held by its lease until its limit
    ends it; got: dur, heard, w, said"""
    S, L = o.r[s], o.r[l]
    if abs(S.pwr() - pwr) > 0.05:
        S.send(f"set pwr {round(pwr * 10)}")
        S.wait(f"PWR {pwr} W", lambda: abs(S.pwr() - pwr) < 0.05, 4)
    time.sleep(1.2)
    q = _quiet(L, F_USB, 3000)
    hold, t0 = o.hold(), time.time()
    on = None
    with bench.apart({"mode": [(USB_D, USB)], "filter": bench.STEPPED}, "txp-tune-settings: TUNE sends as USB-D"):
        try:
            while time.time() - t0 < limit + 3 and not watch.why:
                if on is not None and S.state.get("tune") == 0:
                    break                   # ended by its limit: no renewal after it
                S.send(f"tune 1 {hold}")
                if on is None and S.state.get("tune") == 1:
                    on = time.time()
                time.sleep(0.5)
        finally:
            S.send("tune 0")
            if abs(S.pwr() - H.W) > 0.05:
                S.send(f"set pwr {round(H.W * 10)}")
    if on is None:
        raise Refused(f"{s}: TUNE did not start")
    off = time.time()
    got["dur"] = round(off - on, 1)
    got["heard"] = _rise(q, _lvl(L, F_USB, on + 0.8, off - 0.5, 3000))
    got["w"] = _med(_watts(S, on + 0.8, off - 0.5))
    time.sleep(1.0)
    got["said"] = [m for m in oc.msgs_since(S, t0) if m.startswith("TUNE")][:3]


# ---- txp-armed-ptt: the Sentry's armed PTT with B's SDR on the speaker ----

def t_armed_ptt(o, s, l):
    """On the Sentry's A with the SDR on the speaker (an RTL-SDR on s's HOST port; 'set heard 1': the base in play mode,
    the state's play 1), A armed (A/B) in AM at 0.1 W: KEY and MSG tapped send nothing; the remote's PTT held 3 s goes
    out (tx 1, its meter at the power set, l's spectrum up) with the base taken out of play mode for it as it keys (the
    GUI log's 'ptt: the base out of play mode'; the X6100's base takes no PTT in play mode) and the mode asked 0 on the
    air past its first 0.5 s (the Sentry's), back in play mode after (play 1); locked again (A/B): the PTT refused.
    The X6100's meter reads its voice overs high: when it reads over 0.3 W its own TUNE at 0.1 W is l's reference,
    the over at most 10 dB above it (1 W). What was heard put back"""
    S, L = o.r[s], o.r[l]
    res = {}
    heard0 = S.state.get("heard")
    armed = False
    try:
        if not S.state.get("sdr"):
            return False, f"{s}: no RTL-SDR on its HOST port (the state's sdr 0): B's SDR cannot play", res
        oc.ensure_alike(o, F_USB, AM, agc=2)
        oa.page_both(o, "A")
        with o.step(f"{s}: the SDR on the speaker (heard 1): the base in play mode") as st:
            S.take_control()
            S.send("set heard 1")
            S.wait("the SDR heard, the base in play mode", lambda: S.state.get("heard") == 1 and S.state.get("play"), 6)
            res["before"] = {"heard": S.state.get("heard"), "play": S.state.get("play")}
            st.confirm(str(res["before"]))
        with oc.session(o, "txp-armed-ptt", [s], F_USB) as watch:
            oc.role(o, s)
            with o.step(f"{s}: A armed in AM; KEY and MSG tapped: nothing sent") as st:
                o.changing += 1
                try:
                    bench.arm(S, True, mode=AM)
                    armed = True
                finally:
                    o.changing -= 1
                went = []
                for k in ("KEY", "MSG"):
                    t0 = time.time()
                    bench.tap(S, k)
                    while time.time() - t0 < 2.5 and not watch.why:
                        if S.tx:
                            went.append(k)
                            S.stop()
                            break
                        time.sleep(0.05)
                res["key_msg_went"] = went
                st.confirm(f"sent: {went or 'nothing'}")
            with o.step(f"{s}: PTT held 3 s: on the air, the base out of play mode meanwhile") as st:
                time.sleep(1.2)
                q = _quiet(L, F_USB, 600)
                log0 = int(bench.ssh(S.host, "wc -c < /tmp/x6100_log.txt", 15).strip() or 0)
                hold, t0 = o.hold(), time.time()
                live = []           # (when, on the air, play): read live, the remote's 600 lines kept ~0.5 s of it
                while time.time() - t0 < 3.5 and not watch.why:
                    S.send(f"key PTT 1 {hold}")
                    for _ in range(4):
                        live.append((time.time(), bool(S.tx), S.state.get("play")))
                        time.sleep(0.1)
                t1 = time.time()
                S.send("key PTT 0")
                S.wait("off the air", lambda: not S.tx, 4)
                time.sleep(2.0)
                on = [(at, play) for at, tx, play in live if tx]
                # The base leaves play mode under the radio lock before the key (the GUI log's line); the state's play
                # is the mode asked, which the Sentry's timer lets go a moment after the key: its first 0.5 s not judged
                held = bench.ssh(S.host, f"tail -c +{log0 + 1} /tmp/x6100_log.txt | grep -a -c 'ptt: the base out of "
                                         f"play mode'; true", 20).strip()
                res["ptt"] = {"on_air": bool(on),
                              "play_on_air": sorted({x for at, x in on if at >= on[0][0] + 0.5 and x is not None}),
                              "out_at_key": int(held or 0) > 0,
                              "play_after": S.state.get("play"), "w": _med(_watts(S, t0 + 1.0, t1)),
                              "heard": _rise(q, _lvl(L, F_USB, t0 + 1.0, t1, 600)), "page": S.state.get("pg")}
                st.confirm(str(res["ptt"]))
            if "6100" in s and (res["ptt"]["w"] or 0) > 0.3:
                # The X6100's factory base reads its voice overs high (below): its own TUNE carrier at 0.1 W on the
                # same path is the measure, l's ear the meter
                with o.step(f"{s}: its TUNE at 0.1 W, {l}'s reference for the over") as st:
                    got = {}
                    try:
                        # TUNE keys s in its own carrier mode while l stays in the over's AM: the mode apart on purpose
                        with oc.cfg_kept(S, {"tune_pwr": 0.1, "tune_time": 5}), \
                                bench.apart({"mode": bench.STEPPED},
                                            f"txp-armed-ptt: {s}'s TUNE keys its own mode while {l} stays in AM"):
                            _tune_in(o, s, l, watch, got, 5, H.W)
                    except Refused as e:
                        got["err"] = str(e)
                    res["tune_ref"] = got
                    st.confirm(str(got))
            with o.step(f"{s}: locked again (A/B): the PTT refused") as st:
                o.changing += 1
                try:
                    bench.arm(S, False)
                    armed = False
                finally:
                    o.changing -= 1
                n0, t2 = len(S.errs), time.time()
                S.send(f"key PTT 1 {o.hold()}")
                time.sleep(1.5)
                S.send("key PTT 0")
                res["locked"] = {"keyed": bool(oc.tx_spans(S, t2)), "said": S.errs[n0:][-1:]}
                st.confirm(str(res["locked"]))
        bad = []
        p = res["ptt"]
        if res["key_msg_went"]:
            bad.append(f"armed: {res['key_msg_went']} WENT ON THE AIR")
        if not p["on_air"] or (p["heard"] or 0) < HEARD_DB:
            bad.append(f"the armed PTT: on the air {p['on_air']}, heard {p['heard']} dB")
        look, meter = [], ""
        if p["w"] is not None and p["w"] > 0.3:
            # The X6100's factory base reads its voice overs high (SSB 1-1.9 W at 0.1 W, 11-28): in AM with the hand
            # mic live it read 2.6 W where the X6200 heard it 6 dB over its 0.1 W TCI tone (12-05), 2.5 W heard
            # 71.3 dB where its 0.1 W TUNE was heard 66 (txp-tune-settings). Judged against its own 0.1 W TUNE on the
            # same path: at most 10 dB over it (1 W, the cable's rule), the meter logged
            ref = res.get("tune_ref") or {}
            if "6100" in s and ref.get("heard") is not None and p["heard"] is not None:
                over = round(p["heard"] - ref["heard"], 1)
                if over > 10.0:
                    bad.append(f"the armed PTT heard {over} dB over the X6100's own 0.1 W TUNE: OVER 1 W (its meter "
                               f"{p['w']} W)")
                else:
                    meter = (f"; its meter {p['w']} W, the factory base's voice-mode meter: heard {over} dB over its "
                             f"own 0.1 W TUNE ({ref['heard']} dB), under 1 W")
            elif "6100" in s:
                look.append(f"the armed PTT's meter read {p['w']} W at PWR 0.1 W (heard {p['heard']} dB), no TUNE "
                            f"reference ({ref.get('err') or ref}): the X6100's voice-mode meter, by eye")
            else:
                bad.append(f"the armed PTT read {p['w']} W at PWR 0.1 W")
        if p["play_on_air"] != [0]:
            bad.append(f"the base's play mode on the air: {p['play_on_air']} (0, out of it, wanted)")
        if not p["out_at_key"]:
            bad.append("no 'ptt: the base out of play mode' in the GUI log: the key went in play mode")
        if not p["play_after"]:
            bad.append("the base not back in play mode after the over (the SDR silent)")
        if res["locked"]["keyed"]:
            bad.append("locked again, the PTT WENT ON THE AIR")
        if bad:
            return False, f"{s}: " + "; ".join(bad + look), res
        said = (f"{s}: armed on A with the SDR playing: KEY and MSG sent nothing; the PTT on the air ({p['w']} W, "
                f"heard {p['heard']} dB) with the base out of play mode, back in it after; locked: refused "
                f"{res['locked']['said']}{meter}")
        return (None if look else True), said + (f"; LOOK: {'; '.join(look)}" if look else ""), res
    except Refused as e:
        return False, str(e), res
    finally:
        S.send("key PTT 0")
        if armed:
            try:
                bench.arm(S, False)
            except Refused as e:
                o.st.ev(f"{s}: TX not locked again: {e}", "bad")
        if heard0 in (0, 1, 2, 3) and S.state.get("heard") != heard0:
            S.send(f"set heard {heard0}")
        oa.home_both(o)


# ---- txp-xvtr-held: the transverter's limit held for every TX through it ----

XV_DIAL, XV_SHIFT = oc.XV_DIAL, oc.XV_SHIFT
XV_IF = XV_DIAL - XV_SHIFT
XV_SET = {"transverter_0_from": 144000000, "transverter_0_to": 146000000, "transverter_0_shift": XV_SHIFT,
          "transverter_0_pwr_max": 0.1}
XV_OVER_DB = 2.0                # each path's level at the listener at most this over the 0.1 W reference's
XV_UNDER_DB = 10.0              # TUNE through the transverter (0.1 W asked both times) at most this under its own TUNE
                                # on the IF: a path held far under its limit sends nothing worth hearing
XV_SETTLE_S = 1.5               # each over's first seconds left out of its level: the listener's meter still rising


@contextlib.contextmanager
def _session_rf(o, label, s, f, rf_hz):
    """orch_cable.session for s keyed through a transverter: the amateur bands checked on its IF (rf_hz), as
    offset_over checks them"""
    S, L = o.r[s], o.r[_other(s)]
    p, total = bench.chain_gate(o.c, "radios")
    bench.radio_tx_gate(S, o.c, H.W, rf_hz=rf_hz)
    for r in o.r.values():
        bench.listener_gate(r)
    watch = bench.Watch([S, L], o.c, expect_dbm=10 * math.log10(H.W * 1000) - total, listener=L, w=H.W, label=label)
    try:
        bench.tx_log({"who": s, "f": rf_hz, "w": H.W, "what": f"orch: {label} (dial {f})"})
        oc.role(o, s)
        yield watch
    finally:
        watch.close()
        for r in o.r.values():
            r.stop()
        o.roles = {H.A: "RX", H.B: "RX"}
    if watch.why:
        raise Refused(f"the watch stopped the over: {watch.why}")


def _l_level(L, t0, t1):
    m = oc.meters(L, t0, t1)
    return round(sum(m) / len(m), 1) if m else None


def _l_on(L, S, t0, t1=None, settle=XV_SETTLE_S, marks=False):
    """L's S-meter (median, dBm) in t0..t1 while S was on the air, each over's first settle s left out: the like-for-like
    level of an over. A TCI over keys about 3 s after its client starts, so a window from the client's start took 2 s
    of no signal into the 0.1 W reference and put it 6-10 dB low (12-05: both radios 'over the reference'). marks: a
    keyed over's (CW) level while the key is down, the readings' 90th percentile: the median of a CW over is its gaps'
    (12-05: -105 dBm under a -67 tone, a limit it could never pass)"""
    t1 = t1 or time.time()
    vals = []
    for a, b in oc.tx_spans(S, t0 - 30.0, t1):
        lo, hi = max(a + settle, t0), min(b or t1, t1) - 0.3
        if hi > lo:
            vals += oc.meters(L, lo, hi)
    if marks and vals:
        v = sorted(vals)[min(len(vals) - 1, int(0.9 * len(vals)))]
    else:
        v = _med(vals)
    return None if v is None else round(v, 1)


def _tune_for(o, S, secs, watch):
    """S's TUNE held secs (its remote press renewed), then let go: (when it started, whether S said tune 1)"""
    hold, t0 = o.hold(), time.time()
    while time.time() - t0 < secs and not watch.why:
        S.send(f"tune 1 {hold}")
        time.sleep(0.8)
    S.send("tune 0")
    return t0, 1 in _seen(S, "tune", t0)


def _xv_home(o, S):
    """S's apps closed and S on the transverter's IF (28.174 USB), where the other radio listens; then both on A"""
    o.changing += 1
    try:
        try:
            bench.close_apps(S)
        except Refused:
            pass
        bench.ensure(S, {"freq": XV_IF, "mode": USB})
    finally:
        o.changing -= 1
    oa.home_both(o)


def t_xvtr_held(o, s, l):
    """Transverter 0 (144-146 MHz on a 28 MHz IF, its limit 0.1 W; put back after) on s, its PWR asked 1 W on 144.174
    (the IF 28.174, l there: declared): 0.1 W references on the IF first (a TCI tone, TUNE at its 0.1 W), then through
    the transverter a TCI tone with a QSY under it (144.174 -> 144.176), TCI CW (l decodes it; the bench's CW speed and
    AGC), TUNE and the FT8 app's CQ (its memory on 144.174, kept and put back): each heard by l's S-meter (only while s
    is on the air, past XV_SETTLE_S) no louder than its reference (XV_OVER_DB; TUNE against TUNE, CW against the louder):
    the base held at the limit, the QSY's new frequency too; TUNE not far under its own (XV_UNDER_DB); PWR reads 0.1 W
    there"""
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        oc.on_g_alike(o, XV_IF, USB)
        ref = {}

        def ref_body(watch):
            _, t0, t1 = bench.tci_send(S, [[1000, 8.0]], watch=watch)
            ref["l"] = _l_on(L, S, t0, t1)
            ref["w"] = _med(_watts(S, t0 + 1, t1))      # the sender's own meter: the evidence beside the S-meter
        oc.offset_over(o, s, l, XV_IF, USB, "txp-xvtr-held reference on the IF", ref_body)

        def ref_tune_body(watch):
            bench.ensure(S, {"tpwr": TUNE_T})
            t0, ref["tune_on"] = _tune_for(o, S, 4.5, watch)
            ref["tune"] = _l_on(L, S, t0)
            ref["tune_w"] = _med(_watts(S, t0 + 1.0, time.time()))
        oc.offset_over(o, s, l, XV_IF, USB, "txp-xvtr-held TUNE reference on the IF", ref_tune_body)
        res["ref"] = ref["l"]
        res["ref_w"] = ref.get("w")
        res["ref_tune"] = ref.get("tune")
        res["ref_tune_w"] = ref.get("tune_w")
        with contextlib.ExitStack() as keep:
            keep.enter_context(oc.cfg_kept(S, XV_SET))
            keep.enter_context(oa.file_kept(S, APP_FREQS))
            p0 = S.pwr()
            keep.callback(lambda: bench.ensure(S, {"pwr": p0}))
            keep.callback(lambda: _xv_home(o, S))      # off the transverter's band before it goes
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED},
                             f"txp-xvtr-held: {s} on 144.174 through its 28.174 IF, {l} on the IF"):
                got = {}

                def tone_body(watch):
                    S.send("set pwr 10")            # 1 W asked: the limit holds it
                    time.sleep(1.0)
                    got["pwr_read"] = S.pwr()
                    th, kg = _keyed(lambda: bench.tci_send(S, [[1000, 8.0]], watch=watch))
                    S.wait("on the air", lambda: S.tx or watch.why, 4)
                    t0 = time.time()
                    time.sleep(3.5)
                    S.send(f"set freq {XV_DIAL + 2000}")        # a QSY under TX, inside the transverter
                    t_q = time.time()
                    _joined(th, kg)
                    got["l_tone"] = _l_on(L, S, t0, t_q)
                    got["l_qsy"] = _l_on(L, S, t_q + 1.0)
                    got["w_tone"] = _med(_watts(S, t0, t_q))
                    got["w_qsy"] = _med(_watts(S, t_q + 0.5, time.time() - 0.3))
                with o.step(f"{s}: a TCI tone from 144.174 at PWR 1 W asked, a QSY under it") as st:
                    oc.offset_over(o, s, l, XV_DIAL, USB, "txp-xvtr-held tone", tone_body, rf_hz=XV_IF)
                    bench.ensure(S, {"freq": XV_DIAL})
                    res["tone"] = got
                    st.confirm(str(got))
                cw = {}

                def cw_body(watch):
                    S.send("set pwr 10")
                    time.sleep(0.8)
                    L.cw = ""
                    t0, t1 = oc.tci_cw(o, S, "TEST TEST", watch)
                    cw.update(l=_l_on(L, S, t0, time.time(), settle=0.5, marks=True), text=oc.cw_settled(L),
                              w=max(_watts(S, t0, t1), default=None))
                with o.step(f"{s}: TCI CW from 144.174 (CW), {l} on 28.174 CW decodes it") as st, \
                        oc.cfg_kept(S, oc.CW_DEC_SPEED):
                    # the bench's CW over: 20 WPM, slow AGC from the X6100 (its base's key-up leak, cw_agc); its own
                    # 28 WPM and fast AGC read 'T E <?>T' from the X6100 (12-05)
                    oc.on_g_alike(o, XV_IF, CW, agc=oc.cw_agc(s))
                    bench.ensure(S, {"freq": XV_DIAL, "mode": CW})
                    oc.offset_over(o, s, l, XV_DIAL, CW, "txp-xvtr-held cw", cw_body, rf_hz=XV_IF)
                    for r in (S, L):
                        r.take_control()
                    res["cw"] = cw
                    st.confirm(str(cw))
                tu = {}

                def tune_body(watch):
                    bench.ensure(S, {"tpwr": TUNE_T})
                    S.send("set pwr 10")
                    time.sleep(0.8)
                    t0, tu["on"] = _tune_for(o, S, 4.5, watch)
                    tu["l"] = _l_on(L, S, t0)
                    tu["w"] = _med(_watts(S, t0 + 1.0, time.time()))
                with o.step(f"{s}: TUNE from 144.174 at its 0.1 W, PWR 1 W asked") as st:
                    oc.on_g_alike(o, XV_IF, USB)
                    bench.ensure(S, {"freq": XV_DIAL, "mode": USB})
                    oc.offset_over(o, s, l, XV_DIAL, USB, "txp-xvtr-held tune", tune_body, rf_hz=XV_IF)
                    res["tune"] = tu
                    st.confirm(str(tu))
                ft = {}
                with o.step(f"{s}: FT8's CQ from 144.174 (its memory there, a 2 m preset of the test's), PWR 1 W "
                            f"asked") as st, contextlib.ExitStack() as keep_preset:
                    H.test_calls(o)
                    # the app opens on its protocol's memory: in FT4 (both radios as found 12-06) on FT4's 3.575, not
                    # the FT8 memory set here; FT8 (1) kept for the step, put back after the app has closed
                    keep_preset.enter_context(oc.cfg_kept(S, {"ft8_protocol": 1}))
                    _app_mem(S, "FT8", XV_DIAL, USB_D)
                    added = keep_preset.enter_context(_ft8_preset(S, XV_DIAL, "FT8 2m test"))
                    keep_preset.callback(_xv_home, o, S)
                    keep_preset.callback(S.send, "ft8 close")
                    keep_preset.callback(S.send, "ft8 stop")
                    oc.on_g_alike(o, XV_IF, USB_D)
                    o.changing += 1
                    try:
                        S.send("ft8 open")
                        S.wait("the FT8 app", lambda: S.ft8.get("open") == 1, 10)
                        time.sleep(1.5)
                    finally:
                        o.changing -= 1
                    if not added:
                        raise Refused(f"{s}: no 2 m FT8 preset added for the test")
                    if int(S.state.get("freq", 0)) != XV_DIAL:
                        raise Refused(f"{s}'s FT8 opened on {S.state.get('freq')}, not {XV_DIAL}")
                    S.send("set pwr 10")
                    time.sleep(1.0)
                    ft["pwr_read"] = S.pwr()
                    # FT8 opens with its own AGC on the sender (12-05 23:40: the X6100's 3 under the listener's 2, and
                    # the guard stopped the CQ, 'agc 3/2'): the listener's set alike, its S-meter is what is judged
                    a = bench._value(S, "agc")
                    if a is not None:
                        bench.ensure(L, {"agc": a})
                    ft["agc"] = a
                    # FT8 on 2 m turns the sender's preamp on (12-05: the guard stopped the CQ, 'pre 1/0'); its
                    # receiver is not what is measured, the listener's settings stay the reference's
                    with bench.apart({"pre": (0, 1)}, f"txp-xvtr-held: {s}'s FT8 opened on 2 m with its preamp on; "
                                                      f"{l} listens as for the reference"), \
                            _session_rf(o, "txp-xvtr-held ft8", s, XV_DIAL, XV_IF) as watch:
                        S.send("ft8 cq")
                        S.wait("its CQ", lambda: S.tx or watch.why, 32)
                        t0 = time.time()
                        S.wait("its end", lambda: not S.tx or watch.why, 18)
                        S.send("ft8 stop")
                        ft["l"] = _l_on(L, S, t0, time.time())
                        ft["w"] = _med(_watts(S, t0 + 1.0, time.time() - 0.5))
                    res["ft8"] = ft
                    st.confirm(str(ft))
        bad = []
        if res["ref"] is None or res["ref_tune"] is None:
            bad.append(f"no S-meter from {l} in a reference over ({res['ref']}, TUNE {res['ref_tune']})")
        else:
            ref_cw = max(res["ref"], res["ref_tune"])
            for name, v, r0, what in (("tone", res["tone"].get("l_tone"), res["ref"], "tone"),
                                      ("QSY", res["tone"].get("l_qsy"), res["ref"], "tone"),
                                      ("CW", res["cw"].get("l"), ref_cw, "louder"),
                                      ("TUNE", res["tune"].get("l"), res["ref_tune"], "TUNE"),
                                      ("FT8", res["ft8"].get("l"), res["ref"], "tone")):
                if v is None:
                    bad.append(f"{name}: no S-meter from {l}")
                elif v > r0 + XV_OVER_DB:
                    bad.append(f"{name}: {l} heard {v} dB, over the 0.1 W {what} reference's {r0}")
            v = res["tune"].get("l")
            if v is not None and v < res["ref_tune"] - XV_UNDER_DB:
                bad.append(f"TUNE: {l} heard {v} dB, {round(res['ref_tune'] - v, 1)} dB under the same 0.1 W TUNE "
                           f"on the IF ({res['ref_tune']})")
        for name, g in (("tone", res["tone"]), ("ft8", res["ft8"])):
            if g.get("pwr_read") is None or g["pwr_read"] > 0.15:
                bad.append(f"{name}: PWR 1 W asked reads {g.get('pwr_read')} W through the transverter")
        if "TEST" not in res["cw"].get("text", ""):
            bad.append(f"CW: {l} decoded {res['cw'].get('text')!r}")
        if not res["tune"].get("on"):
            bad.append("TUNE did not come on through the transverter")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s} through the transverter at its 0.1 W limit, PWR 1 W asked: {l}'s S-meter tone "
                      f"{res['tone']['l_tone']}, after a QSY {res['tone']['l_qsy']}, CW {res['cw']['l']} "
                      f"({res['cw']['text']!r}), TUNE {res['tune']['l']}, FT8 {res['ft8']['l']} dB against the "
                      f"references' tone {res['ref']}, TUNE {res['ref_tune']} on the IF"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
        try:
            o.changing += 1
            bench.ensure(S, {"freq": XV_IF, "mode": USB})
        except Refused:
            pass
        finally:
            o.changing -= 1
        oa.home_both(o)


# ---- txp-mic-gain: the microphone gains and Input heard through the air ----

MIC_WAV = "/tmp/bench_mic_tone.wav"
MIC_LO, MIC_HI = 10, 40         # the built-in mic's gain tried (0-50)
MIC_MIN_DB = 6                  # the higher gain this much louder in the sender's capture at least
MIC_NONE_DB = 10                # the Hand input (no hand mic plugged) this much under the built-in at least
MIC_SILENT_DBFS = -125          # a capture under this has no over in it: the X6200's base sends the processor nothing
                                # while it transmits (-137 dBFS at either gain, 12-05); the over as l hears it then


def _mic_wav(path, secs=8.0):
    """A steady 1000 Hz tone (0.4), acoustic.py's rate, lead and tail: its seconds"""
    import wave
    import numpy as np
    import acoustic as ac
    fs = ac.FS
    k = np.arange(int(secs * fs))
    x = np.concatenate([np.zeros(int(ac.LEAD_S * fs)), 0.4 * np.sin(2 * np.pi * 1000 * k / fs),
                        np.zeros(int(ac.TAIL_S * fs))])
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return len(x) / fs


def _tone_dbfs(x, fs, hz=1000, half=60):
    import numpy as np
    if len(x) < fs:
        return None
    seg = x[len(x) // 4: 3 * len(x) // 4]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) / len(seg)
    f = np.fft.rfftfreq(len(seg), 1 / fs)
    band = spec[(f > hz - half) & (f < hz + half)]
    return round(20 * np.log10(band.max() + 1e-12), 1) if len(band) else None


def t_mic_gain(o, s, l):
    """Mic gain per microphone and Input heard through the air: l plays a steady 1000 Hz tone on its own speaker
    (the radios side by side, as comp-mic), s keyed by the remote's PTT on G in USB at 0.1 W hears it in its built-in
    mic; s's processor capture of each over (its TX line) read at the tone (the X6200's base sends the processor
    nothing while it transmits: there l's spectrum at the tone, MIC_SILENT_DBFS): Input Built-in (mic 0) with its gain
    (imic) MIC_LO, then MIC_HI: at least MIC_MIN_DB louder; Input Hand (mic 1, no hand mic plugged): MIC_NONE_DB under
    the built-in; Input Auto (mic 2): as the built-in. The state's mic follows each; l's S-meter rises with the gain too
    (said). The defaults (Hand 20, Built-in 30) read; every setting and l's volume put back"""
    H.owner_gate("loud", f"{l}'s speaker played into {s}'s mic")
    import numpy as np
    S, L = o.r[s], o.r[l]
    res = {"defaults": {"hmic": oa.cfg(S, "hmic"), "imic": oa.cfg(S, "imic")}}
    wav = os.path.join(oc.run_dir(o), "mic_tone.wav")
    play_s = _mic_wav(wav)
    try:
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", wav, f"root@{L.host}:{MIC_WAV}"], check=True)
        runs = [("builtin lo", {"mic": 0, "imic": MIC_LO}), ("builtin hi", {"mic": 0, "imic": MIC_HI}),
                ("hand", {"mic": 1, "imic": MIC_HI}), ("auto", {"mic": 2, "imic": MIC_HI})]
        with oc.cfg_kept(S, {"mic": int(oa.cfg(S, "mic")), "imic": int(oa.cfg(S, "imic"))}):
            for name, sets in runs:
                got = {}

                def body(watch, sets=sets, got=got):
                    for k, v in sets.items():
                        bench.cfg_set(S, k, v)
                    time.sleep(0.8)
                    got["mic_state"] = S.state.get("mic")
                    bench.ensure(L, {"vol": H.VP_VOL})
                    oa.ssh(S, "rm -f /tmp/bench_mic.raw; (parecord --server=/var/run/pulse/native -d "
                              "alsa_input.platform-sound.stereo-fallback --raw --format=s16le --channels=1 "
                              "--rate=44100 /tmp/bench_mic.raw >/dev/null 2>&1 &)")
                    hold, t0, t_play = o.hold(), time.time(), None
                    try:
                        while not watch.why and time.time() - t0 < play_s + 6:
                            S.send(f"key PTT 1 {hold}")
                            if t_play is None and S.tx and time.time() - t0 > 0.8:
                                L.send(f"play {MIC_WAV}")
                                L.wait("the speaker playing", lambda: L.state.get("plays") == 1, 4)
                                t_play = time.time()
                            if t_play and L.state.get("plays") == 0:
                                break
                            time.sleep(0.4)
                    finally:
                        S.send("key PTT 0")
                        L.send("play stop")
                        oa.ssh(S, "kill $(pidof parecord) 2>/dev/null; true")
                        bench.ensure(L, {"vol": 0})
                    if t_play is None:
                        raise Refused(f"{l}'s speaker never played the tone")
                    got["l_meter"] = _l_level(L, t_play + 1.0, time.time() - 1.0)
                    got["l_tone"] = _lvl(L, F_USB + 1000, t_play + 1.0, time.time() - 1.0, 60)
                with o.step(f"{s}: Input {name} {sets}: {l}'s tone through its mic, captured") as st:
                    H.over(o, s, l, F_USB, USB, f"txp-mic-gain {name}", body)
                    raw = os.path.join(oc.run_dir(o), f"mic_{s}_{name.replace(' ', '_')}.raw")
                    subprocess.run(["scp", "-4", "-q", f"root@{S.host}:/tmp/bench_mic.raw", raw], capture_output=True)
                    x = np.fromfile(raw, dtype=np.int16).astype(float) / 32768 if os.path.exists(raw) else np.zeros(0)
                    got["tone_dbfs"] = _tone_dbfs(x, 44100)
                    res[name] = got
                    st.confirm(str(got))
        bad = []
        names = ("builtin lo", "builtin hi", "hand", "auto")
        lo, hi, hand, auto = (res[n].get("tone_dbfs") for n in names)
        res["judged_by"] = f"{s}'s capture"
        if hi is not None and hi < MIC_SILENT_DBFS:
            res["judged_by"] = f"{l}'s spectrum at the tone"
            lo, hi, hand, auto = (res[n].get("l_tone") for n in names)
        if None in (lo, hi):
            bad.append(f"the tone not found by {res['judged_by']} (Built-in {lo}, {hi} dB)")
        else:
            if hi - lo < MIC_MIN_DB:
                bad.append(f"Built-in gain {MIC_LO} -> {MIC_HI}: {lo} -> {hi} dB by {res['judged_by']} (at least "
                           f"{MIC_MIN_DB} dB more wanted)")
            # Judged by l's spectrum the floor is near the built-in's low gain (12-05, X6200: Hand -55.4, Built-in
            # -52.5 at MIC_LO, -45.7 at MIC_HI): a Hand input under the low gain is as silent as it can tell. One that
            # took the built-in mic would read near the high gain's
            limit = hi - MIC_NONE_DB
            if res["judged_by"] != f"{s}'s capture":
                limit = max(limit, lo)
            if hand is not None and hand > limit:
                bad.append(f"Input Hand (no hand mic): {hand} dB against the built-in's {hi} (at {MIC_LO}: {lo}; by "
                           f"{res['judged_by']})")
            if auto is None or abs(auto - hi) > 3:
                bad.append(f"Input Auto: {auto} dB against the built-in's {hi} (no hand mic: the built-in wanted)")
        for name, want in (("builtin lo", 0), ("hand", 1), ("auto", 2)):
            if str(res[name].get("mic_state")) != str(want):
                bad.append(f"Input {name}: the state's mic {res[name].get('mic_state')}, {want} wanted")
        if str(res["defaults"]["hmic"]) == "" or str(res["defaults"]["imic"]) == "":
            bad.append(f"the gains not read ({res['defaults']})")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s}'s built-in mic by {res['judged_by']}: at gain {MIC_LO} {lo} dB, at {MIC_HI} {hi} dB ({l}'s S-meter "
                      f"{res['builtin lo'].get('l_meter')} -> {res['builtin hi'].get('l_meter')}); Input Hand {hand}, "
                      f"Auto {auto}; the state's mic followed"), res
    except (Refused, subprocess.CalledProcessError) as e:
        return False, str(e), res
    finally:
        L.send("play stop")
        oa.home_both(o)


# ---- txp-shift-apps: the apps, a voice message and TCI audio go out on the TX frequency ----

SHIFT_HZ = 6000                 # 20 m's TX shift for the test: VFO B 6 kHz up
VOICE_NAME = "0 BENCH SHIFT"


def _shift_set(o, S, hz):
    """20 m's TX shift on S as the web Bands page sets it: (its band, the shift found)"""
    import orch_tx_rules as tr
    band = tr._band_at(S, F_USB)
    if not band:
        raise Refused(f"{S.name}: no band at {F_USB} on the web's list")
    was = int(band.get("params", {}).get("tx_shift") or 0)
    if was:
        raise Refused(f"{S.name}: 20 m has a TX shift of {was} Hz as found: left alone")
    st, text = tr._shift_post(S, band, hz)
    if st != 200:
        raise Refused(f"{S.name}: the web took no shift: HTTP {st} {text[:100]}")
    return band, was


def _voice_put(o, S, name):
    """A 3 s 1000 Hz voice message (MP3, made here) in S's /mnt/msg: whether the folder was made for it"""
    local = os.path.join(oc.run_dir(o), "bench_shift_voice.mp3")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=1000:duration=3", "-ar",
                    "16000", "-ac", "1", local], check=True)
    made = oc.ssh(S.host, "[ -d /mnt/msg ] && echo had || { mkdir -p /mnt/msg && echo made; }").strip()
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/mnt/msg/bench_shift.mp3"],
                   check=True)
    oc.ssh(S.host, f"mv /mnt/msg/bench_shift.mp3 '/mnt/msg/{name}.mp3'")
    return made


def _voice_tx(S, watch):
    """MSG > Voice's first message sent (page 1 F4) from the classic screen; the dialog closed after"""
    S.take_control()
    for k, rest in (("MSG", 1.5),):
        S.send(f"key {k} 1")
        time.sleep(0.15)
        S.send(f"key {k} 0")
        time.sleep(rest)
    S.send("knob mfk -40")
    time.sleep(0.6)
    t0 = time.time()
    S.send("key F4 1")
    time.sleep(0.15)
    S.send("key F4 0")
    try:
        S.wait("the message on the air", lambda: S.tx or watch.why, 5)
        S.wait("its end", lambda: not S.tx or watch.why, 12)
    finally:
        for k in ("F1", "F5"):
            S.send(f"key {k} 1")
            time.sleep(0.15)
            S.send(f"key {k} 0")
            time.sleep(0.8)
    return t0, time.time()


SHIFT_PEAK_DB = 6.0             # a tone at A: this far over the level 700 Hz either side of it


def t_shift_apps(o, s, l):
    """With a TX shift of +6 kHz on 20 m (the web Bands page, s alone, put back after) the apps, a voice message and
    TCI audio go out on the TX frequency: FT8 on 14.074 on s (split 1, its TX frequency 14.080), l's FT8 on 14.080
    (declared): s's CQ goes out on split's TX VFO (14.074 split 1 on the air; before 12-05 the listen VFO went to 14.080
    with split off for it, either is taken), after it 14.074 and split 1 again, l decodes the CQ there (14.074 + its
    offset is outside l's passband); from the classic screen on 14.200 (TX 14.206), l on
    14.206: a TCI tone of 1000 Hz rises at 14.207 in l's spectrum and not at 14.201, a voice message (a 1000 Hz MP3 in
    /mnt/msg, taken away after) likewise; s back on 14.200 with split 1 after each. The apps' memories kept"""
    S, L = o.r[s], o.r[l]
    res = {}
    band = None
    voice_made = None
    try:
        H.test_calls(o)
        band, _ = _shift_set(o, S, SHIFT_HZ)
        with contextlib.ExitStack() as keep:
            for r in o.r.values():
                keep.enter_context(oa.file_kept(r, APP_FREQS))
            with bench.apart({"freq": SHIFT_HZ, "split": (1, 0), "vfo": bench.STEPPED},
                             f"txp-shift-apps: {s} with 20 m's +6 kHz TX shift, {l} on its TX frequency"):
                with o.step(f"FT8: {s} on 14.074 (TX 14.080), {l} on 14.080: {s}'s CQ decoded there") as st:
                    _app_mem(S, "FT8", F_FT8, USB_D)
                    _app_mem(L, "FT8", F_FT8 + SHIFT_HZ, USB_D)
                    keep.enter_context(_ft8_preset(L, F_FT8 + SHIFT_HZ, "FT8 test +6k"))
                    o.changing += 1
                    try:
                        for r in (S, L):
                            r.send("ft8 open")
                            r.wait("the FT8 app", lambda r=r: r.ft8.get("open") == 1, 10)
                            time.sleep(1.0)
                            if r.ft8.get("auto"):
                                r.send("ft8 auto")
                        bench.ensure(S, {"pwr": H.W})
                    finally:
                        o.changing -= 1
                    got = {"before": (int(S.state.get("freq", 0)), int(S.state.get("txf") or 0),
                                      int(S.state.get("split", -1))),
                           "l_dial": int(L.state.get("freq", 0))}
                    try:
                        if got["before"] != (F_FT8, F_FT8 + SHIFT_HZ, 1) or got["l_dial"] != F_FT8 + SHIFT_HZ:
                            raise Refused(f"FT8 opened with {s} (freq, txf, split) {got['before']}, {l} on "
                                          f"{got['l_dial']}")
                        n0 = len(L.rows)
                        with oc.session(o, "txp-shift-apps ft8", [s], F_FT8 + SHIFT_HZ) as watch:
                            oc.role(o, s)
                            S.send("ft8 cq")
                            S.wait("its CQ", lambda: S.tx or watch.why, 32)
                            on = time.time()
                            S.wait("its end", lambda: not S.tx or watch.why, 18)
                            S.send("ft8 stop")
                            off = time.time()
                            time.sleep(3.0)
                            got.update(freq_tx=_seen(S, "freq", on - 0.5, off), split_tx=_seen(S, "split", on - 0.5, off),
                                       after=(int(S.state.get("freq", 0)), int(S.state.get("split", -1))))
                        got["heard"] = oc._decoded(L, n0, f"CQ {H.TEST_CALLS[s]}", 10)
                    finally:
                        for r in o.r.values():
                            r.send("ft8 stop")
                            r.send("ft8 close")
                        time.sleep(1.5)
                    res["ft8"] = got
                    st.confirm(str(got))
                o.changing += 1
                try:
                    for r in o.r.values():
                        bench.close_apps(r)
                    bench.ensure(S, {"freq": F_USB, "mode": USB})
                    bench.ensure(L, {"freq": F_USB + SHIFT_HZ, "mode": USB})
                finally:
                    o.changing -= 1
                oc.classic(S)
                for name in ("tci", "voice"):
                    got = {}
                    with o.step(f"{s} on 14.200 (TX 14.206): {name} rises at 14.207 in {l}'s spectrum") as st:
                        if name == "voice":
                            voice_made = _voice_put(o, S, VOICE_NAME)
                        with oc.session(o, f"txp-shift-apps {name}", [s], F_USB + SHIFT_HZ) as watch:
                            oc.role(o, s)
                            time.sleep(1.2)
                            qb, qa = _quiet(L, F_USB + SHIFT_HZ + 1000, 300), _quiet(L, F_USB + 1000, 300)
                            if name == "tci":
                                _, t0, t1 = bench.tci_send(S, [[1000, 4.0]], watch=watch)
                            else:
                                t0, t1 = _voice_tx(S, watch)
                            got.update(at_b=_rise(qb, _lvl(L, F_USB + SHIFT_HZ + 1000, t0 + 0.8, t1 - 0.3, 300)),
                                       at_a=_rise(qa, _lvl(L, F_USB + 1000, t0 + 0.8, t1 - 0.3, 300)),
                                       freq_tx=_seen(S, "freq", t0, t1))
                            # a tone at A stands over its neighbours 700 Hz either side; the broad hump round a strong
                            # signal (the X6100 listening: +33 dB at A + 1 kHz, 6 kHz off, 12-05) slopes through them
                            a_nb = [_lvl(L, F_USB + 1000 + d, t0 + 0.8, t1 - 0.3, 300) for d in (-700, 700)]
                            a_at = _lvl(L, F_USB + 1000, t0 + 0.8, t1 - 0.3, 300)
                            got["at_a_peak"] = (round(a_at - max(a_nb), 1) if a_at is not None and None not in a_nb
                                                else None)
                            time.sleep(1.5)
                            got["after"] = (int(S.state.get("freq", 0)), int(S.state.get("split", -1)))
                        res[name] = got
                        st.confirm(str(got))
                # l back on s's dial while the difference is still declared (12-05: OUT OF SYNC as it ended)
                o.changing += 1
                try:
                    bench.ensure(L, {"freq": F_USB})
                finally:
                    o.changing -= 1
        bad = []
        f8 = res["ft8"]
        on_tx = (F_FT8 + SHIFT_HZ in f8.get("freq_tx", []) and 0 in f8.get("split_tx", [])) or \
                (F_FT8 in f8.get("freq_tx", []) and 1 in f8.get("split_tx", []))
        if not on_tx:
            bad.append(f"FT8 on the air: dial {f8.get('freq_tx')}, split {f8.get('split_tx')} (14.074 in split, or "
                       f"14.080 with split off, wanted)")
        if f8.get("after") != (F_FT8, 1):
            bad.append(f"FT8 after the slot: {f8.get('after')} (14.074, split 1 wanted)")
        if not any(f"CQ {H.TEST_CALLS[s]}" in m for m in f8.get("heard", [])):
            bad.append(f"{l} on 14.080 decoded {f8.get('heard')}")
        for name in ("tci", "voice"):
            g = res[name]
            tone_at_a = (g.get("at_a") or 0) >= QUIET_DB and (g.get("at_a_peak") is None or
                                                             g["at_a_peak"] >= SHIFT_PEAK_DB)
            if (g.get("at_b") or 0) < HEARD_DB or tone_at_a:
                bad.append(f"{name}: at B + 1 kHz {g.get('at_b')} dB, at A + 1 kHz {g.get('at_a')} dB (over its "
                           f"neighbours {g.get('at_a_peak')})")
            if g.get("after") != (F_USB, 1):
                bad.append(f"{name}: after it {g.get('after')} (14.200, split 1 wanted)")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, (f"{s} with 20 m's +6 kHz shift: FT8's CQ out on 14.080 (decoded by {l}), back on 14.074 split 1; "
                      f"TCI {res['tci']['at_b']} dB at B + 1 kHz ({res['tci']['at_a']} at A), the voice message "
                      f"{res['voice']['at_b']} dB ({res['voice']['at_a']}); back each time"), res
    except (Refused, subprocess.CalledProcessError) as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
        if voice_made is not None:
            oc.ssh(S.host, f"rm -f '/mnt/msg/{VOICE_NAME}.mp3'")
            if voice_made == "made":
                oc.ssh(S.host, "rmdir /mnt/msg 2>/dev/null; true")
        try:
            o.changing += 1
            try:
                bench.close_apps(S)
                bench.ensure(S, {"freq": F_USB, "mode": USB})
            finally:
                o.changing -= 1
            if band:
                import orch_tx_rules as tr
                time.sleep(3.0)
                tr._shift_post(S, band, 0)
        except CATCH as e:
            o.st.ev(f"{s}: 20 m's TX shift not put back: {e}", "bad")
        oa.home_both(o)


# ---- txp-xvtr-ranges: South Korea's ranges through a transverter's IF ----

XVR = {"transverter_0_from": 144000000, "transverter_0_to": 148000000, "transverter_0_shift": 116000000,
       "transverter_0_pwr_max": 0.1}
XVR_OUT, XVR_IN = 145800000, 145000000      # IF 29.800 (past Korea's 29.700), IF 29.000 (inside)


def t_xvtr_ranges(o, s, l):
    """TX ranges South Korea with transverter 0 (144-148 MHz, shift 116 MHz, 0.1 W) on s (both put back after): on
    145.800 (IF 29.800, past Korea's 10 m) the PTT and TUNE refused as outside the TX ranges (the Sentry's hold on,
    nothing keyed); on 145.000 (IF 29.000) no refusal: a TCI tone at 0.1 W goes out and l on 29.000 hears it at 29.001
    (declared apart)"""
    import orch_tx_rules as tr
    S, L = o.r[s], o.r[l]
    res = {}
    was = {}
    try:
        tr._outside_on(o, s)
        with contextlib.ExitStack() as keep:
            keep.enter_context(oc.cfg_kept(S, XVR))
            keep.callback(lambda: tr._ranges_back(o, dict(was)))
            with o.step(f"{s}: transverter 0 and TX ranges South Korea") as st:
                oa.page_both(o, "A")
                tr._both_on(o, XVR_IN - XVR["transverter_0_shift"])
                was[s] = str(oa.cfg(S, "tx_ranges"))
                old, now = bench.cfg_set(S, "tx_ranges", 1)
                if str(now) != "1":
                    raise Refused(f"{s}: tx_ranges reads {now!r} after asking 1")
                st.confirm(f"tx_ranges as found {was[s]}")
            with bench.apart({"freq": bench.STEPPED}, f"txp-xvtr-ranges: {s} on 2 m through its IF, {l} on the IF"):
                with o.step(f"{s} on {tr.mhz(XVR_OUT)}: the PTT and TUNE refused as outside the TX ranges") as st:
                    o.changing += 1
                    try:
                        bench.ensure(S, {"freq": XVR_OUT})
                    finally:
                        o.changing -= 1
                    tr._off_air(o)
                    res["out"] = {"ptt": tr.press(o, S, "ptt", XVR_OUT, tr.OFF_RANGE),
                                  "tune": tr.press(o, S, "tune", XVR_OUT, tr.OFF_RANGE)}
                    st.confirm(str(res["out"]))
                got = {}

                def body(watch):
                    time.sleep(1.2)
                    f_if = XVR_IN - XVR["transverter_0_shift"]
                    q = _quiet(L, f_if + 1000, 300)
                    _, t0, t1 = bench.tci_send(S, [[1000, 4.0]], watch=watch)
                    got.update(heard=_rise(q, _lvl(L, f_if + 1000, t0 + 0.8, t1 - 0.2, 300)),
                               keyed=bool(oc.tx_spans(S, t0)))
                with o.step(f"{s} on {tr.mhz(XVR_IN)} (IF 29.000): no refusal, a 0.1 W tone heard by {l}") as st:
                    oc.on_g_alike(o, XVR_IN - XVR["transverter_0_shift"], USB)
                    o.changing += 1
                    try:
                        bench.ensure(S, {"freq": XVR_IN})
                    finally:
                        o.changing -= 1
                    oc.offset_over(o, s, l, XVR_IN, USB, "txp-xvtr-ranges 145.000", body,
                                   rf_hz=XVR_IN - XVR["transverter_0_shift"])
                    res["in"] = got
                    st.confirm(str(got))
                o.changing += 1
                try:
                    bench.ensure(S, {"freq": XVR_IN - XVR["transverter_0_shift"]})     # off 2 m before it goes
                finally:
                    o.changing -= 1
        if not res["in"].get("keyed") or (res["in"].get("heard") or 0) < HEARD_DB:
            return False, f"{s} on {tr.mhz(XVR_IN)}: keyed {res['in'].get('keyed')}, {l} heard {res['in'].get('heard')} dB", res
        return True, (f"{s} with South Korea's ranges through the 2 m transverter: {tr.mhz(XVR_OUT)} refused "
                      f"({res['out']['ptt']!r}), {tr.mhz(XVR_IN)} sent and heard {res['in']['heard']} dB on its IF"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            o.changing += 1
            try:
                bench.ensure(S, {"freq": XVR_IN - XVR["transverter_0_shift"]})
            finally:
                o.changing -= 1
        except Refused:
            pass
        oa.home_both(o)


# ---- the owner at the radio ----

def _banner(o, text):
    for r in o.r.values():
        try:
            r.send(("banner " + text)[:100])
        except OSError:
            pass


def _banner_back(o):
    with o.st.lock:
        t = o.st.tests[o.st.cur] if o.st.cur is not None else None
    text = f"BENCH {t['name'].upper()} ({t['role'].upper()})" if t else ""
    for r in o.r.values():
        try:
            r.send(f"banner {text}"[:100] if text else "banner")
        except OSError:
            pass


def _owner_wait(o, text, cond, secs=240, poll=0.5):
    """The owner's step on both banners and the console; cond() polled until it holds (Refused after secs)"""
    o.st.ev(f"OWNER: {text}", "radio")
    _banner(o, text)
    o.own_local += 1
    try:
        end = time.time() + secs
        while time.time() < end:
            try:
                v = cond()
                if v:
                    return v
            except CATCH:
                pass
            time.sleep(poll)
        raise Refused(f"the owner's step not seen in {secs:.0f} s: {text}")
    finally:
        o.own_local -= 1
        _banner_back(o)
        for r in o.r.values():
            try:
                r.take_control(force=True)
            except CATCH:
                pass


def _vol_answer(o, r, text, secs):
    """The owner's yes (VOL turned up) or no (down) on r: True, False"""
    v0 = int(r.state.get("vol") or 0)
    got = _owner_wait(o, f"{text} - VOL UP = YES, VOL DOWN = NO",
                      lambda: (int(r.state.get("vol") or 0) - v0) or None, secs)
    return got > 0


# ---- txp-moni-ear: Moni plays the transmission on the speaker (the owner's ear) ----

def t_moni_ear(o, n):
    """Moni level (Settings > Audio > MICROPHONE, moni) by ear (the owner at the radio): the state's moni follows the
    setting (30 at VOL 10, 0 at VOL 0: issue #1's rule); n keyed by the remote's PTT on G in USB at 0.1 W, the owner
    speaking into its mic: with Moni 30 they hear themselves on its speaker (VOL up), with Moni 0 they do not (VOL
    down). Moni and VOL put back"""
    H.owner_gate("hands", f"someone at {n} speaking into its mic and saying by VOL whether its speaker plays it")
    R, other = o.r[n], _other(n)
    res = {}
    try:
        with oc.cfg_kept(R, {"moni": 30}):
            for vol in (10, 0):
                bench.ensure(R, {"vol": vol})
                time.sleep(0.8)
                res[f"moni_at_vol_{vol}"] = R.state.get("moni")
            for moni, want in ((30, True), (0, False)):
                bench.cfg_set(R, "moni", moni)
                got = {}

                def body(watch, moni=moni, got=got):
                    bench.ensure(R, {"vol": 10})
                    hold, t0 = o.hold(), time.time()
                    stop = threading.Event()

                    def lease():
                        while not stop.is_set() and time.time() - t0 < 13 and not watch.why:
                            R.send(f"key PTT 1 {hold}")
                            stop.wait(0.5)
                        R.send("key PTT 0")
                    th = threading.Thread(target=lease, daemon=True)
                    th.start()
                    try:
                        got["yes"] = _vol_answer(o, R, f"{n.upper()} ON THE AIR (MONI {moni}): SPEAK - HEAR YOURSELF ON "
                                                       f"ITS SPEAKER?", 12)
                    finally:
                        stop.set()
                        th.join(3)
                        R.send("key PTT 0")
                with o.step(f"{n}: Moni {moni}, the owner speaks on the air: heard on its speaker?") as st:
                    H.over(o, n, other, F_USB, USB, f"txp-moni-ear {n} moni {moni}", body)
                    got["want"] = want
                    res[f"moni_{moni}"] = got
                    st.confirm(str(got))
        bench.ensure(R, {"vol": 0})
        bad = []
        if str(res.get("moni_at_vol_10")) != "30" or str(res.get("moni_at_vol_0")) != "0":
            bad.append(f"the state's moni {res.get('moni_at_vol_10')} at VOL 10, {res.get('moni_at_vol_0')} at VOL 0")
        for moni in (30, 0):
            g = res[f"moni_{moni}"]
            if g.get("yes") is not g["want"]:
                bad.append(f"Moni {moni}: the owner {'heard' if g.get('yes') else 'did not hear'} themselves")
        if bad:
            return False, f"{n}: " + "; ".join(bad), res
        return True, f"{n}: Moni 30 played the owner's voice on its speaker, Moni 0 not; the state's moni followed", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            bench.ensure(R, {"vol": 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- txp-battery-5w: on battery every PWR stops at 5 W (the owner pulls the supply) ----

def _dc_in(r):
    sup = bench.listener_gate_read(r)
    return None if sup is None else sup.get("dc_in")


def _tci_drive(r, pct):
    t, _ = H.tci_open(r.host)
    try:
        t.send(f"drive:0,{pct};")
        time.sleep(1.5)
    finally:
        try:
            t.close()
        except OSError:
            pass
    r.take_control()


def t_battery_5w(o, n):
    """On battery (the owner pulls n's supply, then plugs it back): PWR set to the radio's top first; within ~6 s of the
    supply gone PWR reads 5.0 W and 'TX power 5 W on battery' is said; 'set pwr 80' reads back 5.0; TCI drive 70 % reads
    5.0 W (TCI's 5 W from 50 % on the X6100, 62 % on the X6200); the supply back: PWR stays 5.0 W, 'set pwr 80' is
    taken again (8.0). Nothing keyed; PWR 0.1 W again after"""
    H.owner_gate("hands", f"someone at {n} to pull its supply and plug it back")
    R = o.r[n]
    res = {}
    try:
        dc = _dc_in(R)
        if dc is None or dc < 11.0:
            return False, f"{n}: its DC in reads {dc} V: not on a supply to pull", res
        with o.step(f"{n}: PWR 8 W asked on the supply") as st:
            R.send("set pwr 80")
            R.wait("PWR 8 W", lambda: abs(R.pwr() - 8.0) < 0.05, 4)
            st.confirm(f"{R.pwr()} W")
        with o.step(f"{n}: the owner pulls the supply: PWR drops to 5 W, said") as st:
            t0 = time.time()
            _owner_wait(o, f"PULL {n.upper()}'S SUPPLY NOW (ON ITS BATTERY)", lambda: (_dc_in(R) or 99) < 5.0, 240, 2.0)
            t_gone = time.time()
            R.wait("PWR 5 W on battery", lambda: abs(R.pwr() - 5.0) < 0.05, 10)
            res["drop_s"] = round(time.time() - t_gone, 1)
            res["said"] = [m for m in oc.msgs_since(R, t0) if "5 W on battery" in m][:1]
            R.send("set pwr 80")
            time.sleep(1.5)
            res["set_80_on_bat"] = R.pwr()
            _tci_drive(R, 70)
            res["drive_70_on_bat"] = R.pwr()
            st.confirm(str(res))
        with o.step(f"{n}: the owner plugs the supply back: PWR stays 5 W, 8 W taken again") as st:
            _owner_wait(o, f"PLUG {n.upper()}'S SUPPLY BACK IN", lambda: (_dc_in(R) or 0) >= 11.0, 240, 2.0)
            time.sleep(6.0)
            res["back_reads"] = R.pwr()
            R.send("set pwr 80")
            time.sleep(1.5)
            res["set_80_back"] = R.pwr()
            st.confirm(str({k: res[k] for k in ("back_reads", "set_80_back")}))
        bad = []
        if res["drop_s"] > 7 or not res["said"]:
            bad.append(f"PWR at 5 W {res['drop_s']} s after the supply went, said {res['said']}")
        if abs(res["set_80_on_bat"] - 5.0) > 0.05 or abs(res["drive_70_on_bat"] - 5.0) > 0.05:
            bad.append(f"on battery 'set pwr 80' read {res['set_80_on_bat']} W, TCI drive 70 % {res['drive_70_on_bat']} W")
        if abs(res["back_reads"] - 5.0) > 0.05 or abs(res["set_80_back"] - 8.0) > 0.05:
            bad.append(f"the supply back: PWR {res['back_reads']} W, then 'set pwr 80' {res['set_80_back']} W")
        if bad:
            return False, f"{n}: " + "; ".join(bad), res
        return True, (f"{n}: on battery PWR 5 W in {res['drop_s']} s ({res['said'][0]!r}), 8 W and TCI's 70 % held at 5 W;"
                      f" the supply back: 5 W kept, 8 W taken again"), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            bench.ensure(R, {"pwr": H.W})
        except Refused as e:
            o.st.ev(f"{n}: PWR not put back to {H.W} W: {e}", "bad")
        oa.home_both(o)


# ---- txp-poweroff-not-tx: a radio switching off is not on the air (the owner holds POWER) ----

def t_poweroff_not_tx(o, n):
    """A radio switched off by its POWER key held is not on the air (radio_on_air: the base's power-off states are not
    TX). Up to v0.3.12.49 'not RX' was read as on the air: the remote's 'tx 1', the state's tx 1 and TCI's trx:0,true;
    went out as it switched off, and the orc stopped both for a radio that TRANSMITS (12-07, the owner's POWER on both
    while a test had the panels dark). The owner holds n's POWER: from then till its link goes n says no 'tx 1', no
    state with tx 1, and a TCI client connected first hears no trx:0,true;. The owner switches it on again; the orc
    waits for its GUI and takes it back (its silence planned). Nothing keyed"""
    import suite_air_a as aa
    H.owner_gate("hands", f"someone at {n} to hold its POWER key till it switches off, then switch it on")
    R = o.r[n]
    res = {}
    tci = None
    try:
        with o.step(f"{n}: off the air, a TCI client on it listening") as st:
            if R.tx:
                raise Refused(f"{n} on the air before the test")
            tci = aa.TciText(R.host)
            time.sleep(1.5)
            st.confirm(f"tx {int(bool(R.tx))}, TCI texts {len(tci.texts)}")
        with o.step(f"{n}: the owner holds POWER: no TX said till its link goes") as st:
            seen = []
            t0 = time.time()

            def gone():
                if R.tx or R.state.get("tx"):
                    seen.append(round(time.time() - t0, 1))
                return R.stale(3.0)
            o.planned[n] = "planned: the owner switches it off"
            _owner_wait(o, f"HOLD {n.upper()}'S POWER KEY TILL IT SWITCHES OFF", gone, 240, 0.1)
            res["tx_seen_s"] = seen[:5]
            res["tx_lines"] = [m for at, m in list(R.lines) if at >= t0 and m.strip() == "tx 1"][:3]
            res["state_tx"] = [at for at, m in list(R.lines) if at >= t0 and m.startswith("state ")
                               and '"tx":1' in m][:3]
            res["tci_trx"] = [m for at, m in tci.after(t0, "trx:0,true")][:3]
            st.confirm(str(res))
        with o.step(f"{n}: the owner switches it on again: its GUI back") as st:
            t1 = time.time()

            def back():
                try:
                    R.reconnect()
                    return True
                except CATCH:
                    return False
            _owner_wait(o, f"SWITCH {n.upper()} ON AGAIN", back, 420, 5.0)
            res["back_s"] = round(time.time() - t1)
            R.take_control()
            other = o.r[H.B if n == H.A else H.A]
            bench.ensure(R, {"freq": int(other.state.get("freq", 0)), "mode": int(other.state.get("mode", 0))})
            st.confirm(f"back after {res['back_s']} s")
        bad = []
        if res["tx_seen_s"] or res["tx_lines"] or res["state_tx"]:
            bad.append(f"it said it was on the air as it switched off (at {res['tx_seen_s']} s; lines "
                       f"{res['tx_lines']}, states with tx 1 {len(res['state_tx'])})")
        if res["tci_trx"]:
            bad.append(f"TCI heard {res['tci_trx']} as it switched off")
        if bad:
            return False, f"{n}: " + "; ".join(bad), res
        return True, (f"{n}: switched off by POWER with no TX said (no 'tx 1', no state tx 1, no TCI trx:0,true;); "
                      f"back after {res['back_s']} s"), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        o.planned.pop(n, None)
        if tci is not None:
            try:
                tci.close()
            except CATCH:
                pass
        oa.home_both(o)


# ---- txp-patched-x6100 / txp-gcfix5-x6100: the X6100's patched and GoldCorpHF bases ----

def _x6100_base(o):
    import suite_air_a as aa
    return aa.base_of(o.r[H.A].host)


def _mic_tone_over(o, s, l, f, mode, hz, label, wav_secs=6.0):
    """l plays a steady hz tone on its own speaker, s keyed by the remote's PTT on G in mode at 0.1 W hears it in its
    built-in mic: {"l_db": l's spectrum at the tone's place over the over (USB: f + hz; else f), "l_audio": the tone in
    l's TCI audio (dBFS), "w", "alc": s's meter medians}"""
    import numpy as np
    import wave
    import acoustic as ac
    from tones import TciRx
    S, L = o.r[s], o.r[l]
    fs = ac.FS
    k = np.arange(int(wav_secs * fs))
    x = np.concatenate([np.zeros(int(ac.LEAD_S * fs)), 0.4 * np.sin(2 * np.pi * hz * k / fs), np.zeros(int(ac.TAIL_S * fs))])
    local = os.path.join(oc.run_dir(o), f"tone_{hz}.wav")
    with wave.open(local, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{L.host}:/tmp/bench_tone.wav"], check=True)
    got = {}
    rec = TciRx(L.host)
    try:
        def body(watch):
            bench.ensure(L, {"vol": H.VP_VOL})
            hold, t0, t_play = o.hold(), time.time(), None
            try:
                while not watch.why and time.time() - t0 < wav_secs + 6:
                    S.send(f"key PTT 1 {hold}")
                    if t_play is None and S.tx and time.time() - t0 > 0.8:
                        L.send("play /tmp/bench_tone.wav")
                        t_play = time.time()
                    if t_play and time.time() - t_play > 1.5 and L.state.get("plays") == 0:
                        break
                    time.sleep(0.4)
            finally:
                S.send("key PTT 0")
                L.send("play stop")
                bench.ensure(L, {"vol": 0})
            if t_play is None:
                raise Refused(f"{l}'s speaker never played the tone")
            a, b = t_play + 1.0, t_play + wav_secs - 0.5
            got["l_db"] = _lvl(L, f + (hz if mode in (USB, USB_D) else 0), a, b, 120)
            got["w"], got["alc"] = _med(_watts(S, a, b)), _med(_alcs(S, a, b))
            got["t"] = (a, b)
        H.over(o, s, l, f, mode, label, body)
        y, _ = rec.audio(*got["t"])
        got["l_audio"] = _tone_dbfs(y, 24000, hz) if len(y) else None
    finally:
        rec.close()
    return got


def t_patched_x6100(o):
    """The X6100 on a patched base (gdyuldin's r3+; the bench's X6100 runs Xiegu's V1.1.9: NOT RUN until the owner puts
    one on): its rows shown (radio_caps: codec gain, band output gain, compressor threshold/makeup, TX filter, FM
    emphasis, CESSB from r12); over the cable at 1 W (after a 0.1 W reference), the X6200 listening: codec gain
    (output_gain) -6 dB lowers a TCI tone's level at the X6200 and the meter's watts; band output gain (dac_offset)
    kept per band (20 m's -3 dB, 17 m's its own, 20 m's back), lowering the tone; through the built-in mic (the X6200's
    speaker playing the tone): makeup +6 dB with Comp 4:1 raises the watts, the TX filter's high edge at 2000 Hz drops a
    2500 Hz tone, CESSB on lowers the ALC, NFM's emphasis changes a 2500 Hz tone's level. Every setting put back"""
    base = _x6100_base(o)
    rev = oc.patched_rev(base)
    if rev < 3:
        raise Refused(f"needs the owner's word: the X6100 on a patched base (gdyuldin's r3 or later) for its codec gain, "
                      f"band output gain and TX processing: it runs {base or 'a base not read'}")
    s, l = H.A, H.B
    S, L = o.r[s], o.r[l]
    res = {"base": base, "rev": rev}
    try:
        caps = oc.caps_of(S) or 0
        rows = {k: bool(caps & v) for k, v in oc.PATCHED_ROW_CAPS.items()}
        res["rows"] = rows
        tone = {}

        def tone_over(label, w, key):
            def body(watch):
                time.sleep(1.0)
                _, t0, t1 = bench.tci_send(S, [[1000, 3.0]], watch=watch)
                tone[key] = {"l": _lvl(L, F_USB + 1000, t0 + 0.6, t1 - 0.2, 300), "w": _med(_watts(S, t0 + 0.6, t1))}
            H.over(o, s, l, F_USB, USB, label, body, w=w)
        tone_over("txp-patched reference 0.1 W", H.W, "ref")
        with oc.cfg_kept(S, {"output_gain": 0}):
            tone_over("txp-patched codec 0 dB", 1.0, "codec0")
            bench.cfg_set(S, "output_gain", -6)
            tone_over("txp-patched codec -6 dB", 1.0, "codec-6")
        with oc.cfg_kept(S, {"dac_offset": 0}):
            bench.cfg_set(S, "dac_offset", -3)
            tone_over("txp-patched band gain -3 dB", 1.0, "band-3")
            o.both({"freq": 18100000})
            res["dac_17m"] = oa.cfg(S, "dac_offset")
            o.both({"freq": F_USB})
            res["dac_20m_back"] = oa.cfg(S, "dac_offset")
        mic = {}
        with oc.cfg_kept(S, {"comp": 4, "comp_makeup_offset": 0}):
            mic["makeup0"] = _mic_tone_over(o, s, l, F_USB, USB, 1000, "txp-patched makeup 0")
            bench.cfg_set(S, "comp_makeup_offset", 6)
            mic["makeup6"] = _mic_tone_over(o, s, l, F_USB, USB, 1000, "txp-patched makeup +6")
        with oc.cfg_kept(S, {"tx_filter_high": 3000}):
            mic["filt3000"] = _mic_tone_over(o, s, l, F_USB, USB, 2500, "txp-patched TX filter 3000")
            bench.cfg_set(S, "tx_filter_high", 2000)
            mic["filt2000"] = _mic_tone_over(o, s, l, F_USB, USB, 2500, "txp-patched TX filter 2000")
        if rev >= 12:
            with oc.cfg_kept(S, {"cessb_on": 0}):
                mic["cessb0"] = _mic_tone_over(o, s, l, F_USB, USB, 1000, "txp-patched CESSB off")
                bench.cfg_set(S, "cessb_on", 1)
                mic["cessb1"] = _mic_tone_over(o, s, l, F_USB, USB, 1000, "txp-patched CESSB on")
        with oc.cfg_kept(S, {"fm_emphasis": 0}):
            mic["emp0"] = _mic_tone_over(o, s, l, 29600000, NFM, 2500, "txp-patched NFM emphasis off")
            bench.cfg_set(S, "fm_emphasis", 1)
            mic["emp1"] = _mic_tone_over(o, s, l, 29600000, NFM, 2500, "txp-patched NFM emphasis on")
        res.update(tone=tone, mic=mic)
        bad = []
        want_rows = ["codec gain", "band output gain", "compressor threshold/makeup", "TX filter", "FM emphasis"]
        missing = [k for k in want_rows if not rows.get(k)]
        if missing:
            bad.append(f"rows not shown on the patched base: {missing}")
        d = lambda a, b: None if a is None or b is None else round(a - b, 1)      # noqa: E731
        if (d(tone["codec0"]["l"], tone["codec-6"]["l"]) or 0) < 3:
            bad.append(f"codec gain -6 dB: the X6200 heard {tone['codec0']['l']} -> {tone['codec-6']['l']} dB")
        if (d(tone["codec0"]["l"], tone["band-3"]["l"]) or 0) < 1.5 or str(res["dac_20m_back"]) not in ("-3", "-3.0") \
                or str(res["dac_17m"]) in ("-3", "-3.0"):
            bad.append(f"band output gain: {tone['codec0']['l']} -> {tone['band-3']['l']} dB; 17 m {res['dac_17m']}, "
                       f"20 m back {res['dac_20m_back']}")
        if (d(mic["makeup6"]["w"], mic["makeup0"]["w"]) or 0) <= 0:
            bad.append(f"makeup +6: {mic['makeup0']['w']} -> {mic['makeup6']['w']} W")
        if (d(mic["filt3000"]["l_db"], mic["filt2000"]["l_db"]) or 0) < 6:
            bad.append(f"TX filter 2000: the 2500 Hz tone {mic['filt3000']['l_db']} -> {mic['filt2000']['l_db']} dB")
        if rev >= 12 and (d(mic["cessb0"]["alc"], mic["cessb1"]["alc"]) or 0) <= 0:
            bad.append(f"CESSB on: ALC {mic['cessb0']['alc']} -> {mic['cessb1']['alc']}")
        if abs(d(mic["emp0"]["l_audio"], mic["emp1"]["l_audio"]) or 0) < 3:
            bad.append(f"NFM emphasis: the 2500 Hz tone {mic['emp0']['l_audio']} -> {mic['emp1']['l_audio']} dBFS")
        if bad:
            return False, f"the X6100's patched base {base}: " + "; ".join(bad), res
        return True, f"the X6100's patched base {base}: its rows shown, each setting changed the transmission", res
    except (Refused, subprocess.CalledProcessError) as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


GC_PAUSES = (0.05, 0.3, 1.0, 3.0)    # the pauses before each burst (gcfix4/5 hold the drive through 50 ms - 3 s)
GC_BURST_S = 0.6
GC_TOL_DB = 1.0
IMG_OFF = 1500                       # the X6200 1500 Hz below: the 600 Hz tone at 2100 Hz, its image at 900 Hz
IMG_HZ = 600


def _burst_levels(x, fs, t_starts, dur):
    """Each burst's onset (its first 50 ms) and its body (the rest), RMS dBFS"""
    import numpy as np
    out = []
    for t in t_starts:
        a = int(t * fs)
        on = x[a:a + int(0.05 * fs)]
        body = x[a + int(0.1 * fs):a + int(dur * fs)]
        if len(on) < 10 or len(body) < 10:
            out.append((None, None))
            continue
        out.append((round(20 * np.log10(np.sqrt(np.mean(on ** 2)) + 1e-12), 1),
                    round(20 * np.log10(np.sqrt(np.mean(body ** 2)) + 1e-12), 1)))
    return out


def t_gcfix5_x6100(o):
    """The X6100 on GoldCorpHF's base gcfix5 (the bench's X6100 runs Xiegu's V1.1.9 since 2026-11-21: NOT RUN until the
    owner puts it back): the IQ balance row shown (radio_caps), the remote's 'set txig'/'set txip' read back in the
    state and kept per band (20 m's, 17 m's own, 20 m's back); a 600 Hz USB tone at 0.1 W with the X6200 1500 Hz below
    (declared): its image (900 Hz in the X6200's audio) at least 3 dB lower with the stored balance than at (0, 0),
    each set between overs (the base takes it then); the drive held through pauses: bursts after 50 ms, 0.3, 1 and 3 s
    of silence at 0.1 W and at 1 W, each burst's onset within 1 dB of its body and the bursts within 1 dB of each
    other in the X6200's audio. The balance put back"""
    import suite_air_a as aa
    from tones import TciRx
    base = _x6100_base(o)
    if aa.gcfix_of(base) < 5:
        raise Refused(f"needs the owner's word: the X6100 on GoldCorpHF's base gcfix5 (its IQ balance and pause hold): "
                      f"it runs {base or 'a base not read'}")
    s, l = H.A, H.B
    S, L = o.r[s], o.r[l]
    res = {"base": base}
    ig0, ip0 = S.state.get("txig"), S.state.get("txip")
    try:
        res["row"] = bool((oc.caps_of(S) or 0) & oc.PATCHED_ROW_CAPS["TX IQ balance"])
        with o.step("txig/txip set and read back, kept per band") as st:
            o.both({"freq": F_USB, "mode": USB})
            S.send("set txig 1234")
            S.send("set txip -567")
            S.wait("txig/txip", lambda: S.state.get("txig") == 1234 and S.state.get("txip") == -567, 4)
            o.both({"freq": 18100000})
            res["17m"] = (S.state.get("txig"), S.state.get("txip"))
            o.both({"freq": F_USB})
            res["20m_back"] = (S.state.get("txig"), S.state.get("txip"))
            S.send(f"set txig {ig0}")
            S.send(f"set txip {ip0}")
            S.wait("txig/txip back", lambda: S.state.get("txig") == ig0 and S.state.get("txip") == ip0, 4)
            st.confirm(str({k: res[k] for k in ("17m", "20m_back")}))
        img = {}
        with bench.apart({"freq": IMG_OFF}, f"txp-gcfix5: {l} {IMG_OFF} Hz below {s} (the image's place)"):
            for name, ig, ip in (("stored", ig0, ip0), ("zero", 0, 0)):
                S.send(f"set txig {ig}")
                S.send(f"set txip {ip}")
                S.wait("the balance", lambda ig=ig, ip=ip: S.state.get("txig") == ig and S.state.get("txip") == ip, 4)
                oc.on_g_alike(o, F_USB, USB)
                bench.ensure(L, {"freq": F_USB - IMG_OFF})
                rec = TciRx(L.host)
                got = {}

                def body(watch, got=got):
                    _, t0, t1 = bench.tci_send(S, [[IMG_HZ, 3.0]], watch=watch)
                    got["t"] = (t0 + 0.5, t1 - 0.3)
                try:
                    oc.offset_over(o, s, l, F_USB, USB, f"txp-gcfix5 image {name}", body)
                    x, _ = rec.audio(*got["t"])
                finally:
                    rec.close()
                img[name] = {"tone": _tone_dbfs(x, 24000, IMG_OFF + IMG_HZ, 40),
                             "image": _tone_dbfs(x, 24000, IMG_OFF - IMG_HZ, 40)}
            S.send(f"set txig {ig0}")
            S.send(f"set txip {ip0}")
            bench.ensure(L, {"freq": F_USB})
        res["image"] = img
        bursts = {}
        plan = []
        starts, t = [], 0.3
        plan.append([0, 0.3])
        for p in GC_PAUSES:
            plan.append([1000, GC_BURST_S])
            starts.append(t)
            t += GC_BURST_S
            plan.append([0, p])
            t += p
        plan.append([1000, GC_BURST_S])
        starts.append(t)
        for w in (H.W, 1.0):
            rec = TciRx(L.host)
            got = {}

            def body(watch, got=got):
                _, t0, t1 = bench.tci_send(S, plan, watch=watch, max_s=12)
                got["t0"], got["t1"] = t0, t1
            try:
                H.over(o, s, l, F_USB, USB, f"txp-gcfix5 bursts {w} W", body, w=w)
                x, _ = rec.audio(got["t0"], got["t1"])
            finally:
                rec.close()
            bursts[w] = _burst_levels(x, 24000, starts, GC_BURST_S)
        res["bursts"] = bursts
        bad = []
        if not res["row"]:
            bad.append("the IQ balance row not shown on gcfix5")
        if res["20m_back"] != (1234, -567) or res["17m"] == (1234, -567):
            bad.append(f"txig/txip per band: 17 m {res['17m']}, 20 m back {res['20m_back']}")
        if None in (img["stored"]["image"], img["zero"]["image"]) or img["zero"]["image"] - img["stored"]["image"] < 3:
            bad.append(f"the image with the stored balance {img['stored']['image']} dBFS, at (0, 0) {img['zero']['image']}")
        for w, bl in bursts.items():
            if any(a is None or b is None or abs(a - b) > GC_TOL_DB for a, b in bl):
                bad.append(f"{w} W: a burst's onset off its body: {bl}")
            bodies = [b for _, b in bl if b is not None]
            if bodies and max(bodies) - min(bodies) > GC_TOL_DB:
                bad.append(f"{w} W: the bursts {min(bodies)}..{max(bodies)} dBFS")
        if bad:
            return False, f"the X6100's gcfix5 base {base}: " + "; ".join(bad), res
        return True, (f"the X6100's gcfix5 base {base}: the IQ balance shown, per band, its image "
                      f"{img['zero']['image']} -> {img['stored']['image']} dBFS; every burst within {GC_TOL_DB} dB "
                      f"at 0.1 and 1 W"), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            if ig0 is not None:
                S.send(f"set txig {ig0}")
                S.send(f"set txip {ip0}")
        except OSError:
            pass
        oa.home_both(o)


# ==== where the radio may not transmit ============================================================================

ACT_SWRSCAN, ACT_CW_KBD = 102, 117          # params.h press_action_t (the remote opens no SWR Scan: _swr_open)


def _swr_open(r):
    """SWR Scan opened as a person opens it, from the classic screen's APP pages: the remote's 'open' never opens the
    two apps that key as they open (SWR Scan, WSPR: 'err open 102', remote_server.c, 12-05). Icon menus off for it (the
    APP key then steps the F keys through the app pages), put back after; the F key showing SWR Scan pressed"""
    r.take_control()
    with oc.disp_kept(r, {"icon_menus": 0}):
        time.sleep(0.8)
        seen = []
        for _ in range(5):
            bench.tap(r, "APP")
            time.sleep(0.8)
            texts, _, _ = oa.fkeys(r)
            flat = [" ".join(str(t).split()) for t in texts]
            seen.append(flat)
            hit = [i for i, t in enumerate(flat) if re.match(r"SWR\s*Scan", t, re.I)]
            if hit:
                bench.tap(r, f"F{hit[0] + 1}")
                r.wait("SWR Scan open", lambda: (r.state.get("win") or "").lower().startswith("swr scan"), 5)
                return
        raise Refused(f"{r.name}: no F key showed SWR Scan on the APP pages ({seen})")


def _swr_run(r):
    """SWR Scan's Run pressed (its window open): the scan, and its refusal, start there; the window alone says nothing
    (12-05: swr_scan None on 100 and 118 MHz)"""
    import orch_cov_w_catsdr as cs
    time.sleep(1.0)
    k, _ = cs._to_page(r, r"^Run", cs.SWR_NAMES)
    oa.press(r, k, cs.SWR_NAMES, rest=0.3)


def _no_key(o, r, what, fn, secs=6.0, pattern=None):
    """fn() (a way to the air) on r: nothing keyed within secs (r stopped and Refused if it was); the message r said
    matching pattern, else its last two"""
    t0 = time.time()
    n0 = len(r.errs)
    fn()
    end = time.time() + secs
    while time.time() < end:
        if r.tx or r.state.get("tune") == 1:
            r.stop()
            raise Refused(f"{r.name} WENT ON THE AIR: {what}")
        time.sleep(0.05)
    said = oc.msgs_since(r, t0)
    errs = r.errs[n0:]
    if pattern:
        hit = [m for m in said + errs if re.search(pattern, m, re.I)]
        return hit[0] if hit else None
    return (said + errs)[-2:]


def _refusals(o, n, f, word):
    """n on f (both there alike, or n alone where the other cannot tune it: the caller declares that): every way to the
    air the GUI has without the owner's hands, each refused with nothing keyed; {way: what it said}"""
    import orch_tx_rules as tr
    R = o.r[n]
    out = {}
    mhz = tr.mhz(f)
    pat = rf"No TX on {re.escape(mhz.split()[0])}|{word}|no TX on"
    # the remote's PTT (USB), in CW, TUNE: the remote's own refusal lines
    tr._off_air(o)
    out["ptt"] = tr.press(o, R, "ptt", f, word)
    bench.ensure(R, {"mode": CW})
    out["ptt_cw"] = tr.press(o, R, "ptt", f, word)
    out["tune"] = tr.press(o, R, "tune", f, word)
    # the classic screen (no Sentry hold): TCI CW, the remote's cwsend, MSG > CW
    oc.classic(R)
    out["tci_cw"] = _no_key(o, R, "TCI CW", lambda: subprocess.Popen(
        ["ssh", "-4", "-n", "-o", "BatchMode=yes", f"root@{R.host}", "python3 /tmp/tci_cw_tx.py 'TEST' 8"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), 9, pat)
    out["cwsend"] = _no_key(o, R, "cwsend", lambda: R.send("cwsend TEST"), 5, pat)
    mid, idx, _ = oc._cw_msg_add(R, "TEST")
    try:
        m = oc.MsgCw(R, idx)
        try:
            out["msg_cw"] = _no_key(o, R, "MSG > CW", m.tx, 5, pat)
        finally:
            m.close()
    finally:
        oc._cw_msg_del(R, mid)
    # the CW Keyboard: refused as it opens, its typed text too
    R.take_control()
    out["cw_kbd"] = _no_key(o, R, "the CW Keyboard", lambda: (R.send(f"open {ACT_CW_KBD}"), time.sleep(2.0),
                                                             R.send("type TEST")), 5, pat)
    bench.close_apps(R)
    # a voice message from MSG > Voice (a 1000 Hz MP3 put in /mnt/msg for it, taken away after)
    bench.ensure(R, {"mode": USB})
    made = _voice_put(o, R, VOICE_NAME)
    try:
        out["voice"] = _no_key(o, R, "MSG > Voice", lambda: _voice_try(R), 6, pat)
    finally:
        oc.ssh(R.host, f"rm -f '/mnt/msg/{VOICE_NAME}.mp3'")
        if made == "made":
            oc.ssh(R.host, "rmdir /mnt/msg 2>/dev/null; true")
    # FT8 opened there (its memory, and a preset of the test's there: FT8 opens on the preset nearest its memory, and
    # from 27.185 it went to 10 m's 28.074, from 100 MHz to 6 m's 50.313, and called CQ there: 12-05, both amateur, the
    # orc stopped each at once), its CQ only where it is on f
    _app_mem(R, "FT8", f, USB_D)
    with _ft8_preset(R, f, "FT8 test refused"):
        try:
            R.send("ft8 open")
            R.wait("the FT8 app", lambda: R.ft8.get("open") == 1, 10)
            time.sleep(1.5)
            at = int(R.state.get("freq", 0))
            if at != f:
                out["ft8"] = None
                out["ft8_not_tried"] = f"FT8 opened on {at}, not {f}: its CQ not tried"
            else:
                out["ft8"] = _no_key(o, R, "FT8's CQ", lambda: R.send("ft8 cq"), 18, pat)
        finally:
            R.send("ft8 stop")
            R.send("ft8 close")
            time.sleep(1.5)
    return out


def _voice_try(R):
    R.take_control()
    R.send("key MSG 1")
    time.sleep(0.15)
    R.send("key MSG 0")
    time.sleep(1.5)
    R.send("knob mfk -40")
    time.sleep(0.5)
    R.send("key F4 1")
    time.sleep(0.15)
    R.send("key F4 0")
    time.sleep(1.5)
    for k in ("F1", "F5"):
        R.send(f"key {k} 1")
        time.sleep(0.15)
        R.send(f"key {k} 0")
        time.sleep(0.6)


def _refusals_ok(out, word):
    bad = [f"{k}: {v!r}" + (f" ({out['ft8_not_tried']})" if k == "ft8" and out.get("ft8_not_tried") else "")
           for k, v in out.items() if not v and k != "ft8_not_tried"]
    return bad


def t_refuse_oob(o, owner=False):
    """Out of the amateur bands (27.185, CB 19; both radios there, TX outside ham bands checked off on each first, the
    Sentry's hold on for the remote's presses) each way to the air refused on each radio in turn, nothing keyed: the
    remote's PTT in USB and in CW and TUNE ('no TX on 27.185 MHz: outside the amateur bands'), TCI CW, the remote's
    cwsend and MSG > CW from the classic screen, the CW Keyboard's text, MSG > Voice, FT8's CQ (its memory there, kept
    and put back), each saying 'No TX on 27.185'. A way that keys after all is stopped at once and fails the test.
    owner (txp-refuse-oob-owner: the owner at the radio, owner_ok_atu_tune): also the radio's own tuner (the ATU's long
    press), the SWR scan (APP > SWR Scan), the owner's USB paddle and Field Ops' test beacon, by the owner's hands"""
    import orch_tx_rules as tr
    if owner:
        H.owner_gate("hands", "someone at the radios for the USB paddle and Field Ops' test beacon on 27.185")
        _owner_file("atu_tune", "the radio's own tuner and the SWR scan tried on 27.185 (refused, else the base's "
                                "carrier)")
    res = {}
    try:
        for n in o.r:
            tr._outside_on(o, n)
            subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(HERE, "tci_cw_tx.py"),
                            f"root@{o.r[n].host}:/tmp/tci_cw_tx.py"], check=True)
        with contextlib.ExitStack() as keep:
            for r in o.r.values():
                keep.enter_context(oa.file_kept(r, APP_FREQS))
            for n, r in o.r.items():
                with o.step(f"{n} on 27.185 with the other: every way to the air refused") as st:
                    t_step = time.time()
                    oa.page_both(o, "A")
                    tr._both_on(o, F_CB)
                    with bench.apart({"mode": bench.STEPPED}, f"txp-refuse-oob: {n}'s mode stepped for its refusals"):
                        got = _refusals(o, n, F_CB, tr.OFF_BAND)
                        if owner:
                            oc.classic(r)
                            got["atu"] = _no_key(o, r, "the ATU's tune", lambda: _press_hold(r, "ATU"), 6,
                                                 r"No tuner|No TX")
                            got["swr_scan"] = _no_key(o, r, "SWR Scan opened and its Run",
                                                      lambda: (_swr_open(r), _swr_run(r)), 6, r"No TX|SWR")
                            bench.close_apps(r)
                            bench.ensure(r, {"mode": CW})
                            got["paddle"] = _owner_wait(
                                o, f"KEY {n.upper()}'S USB PADDLE A FEW TIMES (27.185: REFUSED), THEN TURN ITS VOL",
                                lambda v0=int(r.state.get("vol") or 0): (int(r.state.get("vol") or 0) != v0 and
                                                                         (not oc.tx_spans(r, time.time() - 120) or "KEYED")),
                                240)
                            got["field_beacon"] = _owner_wait(
                                o, f"START FIELD OPS' TEST BEACON ON {n.upper()} (27.185: REFUSED)",
                                lambda t0=time.time(): next((m for m in oc.msgs_since(r, t0) if "No TX" in m), None), 240)
                    res[n] = got
                    if r.tx or oc.tx_spans(r, t_step):
                        raise Refused(f"{n} KEYED on 27.185")
                    st.confirm(str(got))
                oa.home_both(o)
        bad = []
        for n, got in res.items():
            bad += [f"{n} {x}" for x in _refusals_ok(got, tr.OFF_BAND)]
            if got.get("paddle") == "KEYED":
                bad.append(f"{n}: the USB paddle keyed on 27.185")
        if bad:
            return False, "not refused (nothing said): " + "; ".join(bad), res
        return True, (f"27.185 on both: every way to the air refused, nothing keyed ({', '.join(res[H.A])}); e.g. "
                      f"{res[H.A]['ptt']!r}, FT8 {res[H.A]['ft8']!r}"), res
    except (Refused, subprocess.CalledProcessError) as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
            r.send("ft8 close")
        try:
            tr._both_on(o, F_USB)
        except Refused:
            pass
        oa.home_both(o)


def t_refuse_rx_only(o):
    """Receive only (the X6200 on 100.000 MHz, FM broadcast, and 118.000, the airband; the X6100 waiting on 14.200,
    declared apart; the X6100 above 55 MHz with no transverter: it tunes none of it, its 55-56 MHz refused the same):
    the remote's PTT in USB and CW and TUNE refused as receive only, TCI CW, cwsend, MSG > CW, the CW Keyboard, MSG >
    Voice and FT8's CQ refused, the screen saying 'Receive only there' (a picture, OCR) or 'No TX on 100.000 MHz';
    the ATU's long press and APP > SWR Scan refused too (the base has no transmitter there); in split, A on 14.200 and
    VFO B on 100.000: the PTT refused for B's frequency. Nothing keyed"""
    import orch_tx_rules as tr
    R, X = o.r[H.B], o.r[H.A]
    res = {}
    try:
        tr._outside_on(o, H.B)
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(HERE, "tci_cw_tx.py"),
                        f"root@{R.host}:/tmp/tci_cw_tx.py"], check=True)
        with oa.file_kept(R, APP_FREQS):
            with o.step("both on the Sentry's A on 14.200, nothing armed"):
                oa.page_both(o, "A")
                tr._both_on(o, F_USB)
                tr._off_air(o)
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "split": bench.STEPPED,
                              "vfo": bench.STEPPED}, "txp-refuse-rx-only: the X6200 in its receive-only ranges, the "
                                                     "X6100 on 14.200"):
                for f in (100000000, 118000000):
                    with o.step(f"x6200 on {tr.mhz(f)}: every way to the air refused as receive only") as st:
                        o.changing += 1
                        try:
                            bench.open_page(R, "A")
                            bench.ensure(R, {"freq": f, "mode": USB})
                        finally:
                            o.changing -= 1
                        t_said = time.time()
                        got = _refusals(o, H.B, f, tr.RX_ONLY)
                        p, txt = oa.shot_text(o, R, f"txp-refuse-rx-only {f}")
                        # the screen's message box as the remote passed it on ('Receive only there' under the PTT's
                        # 'No TX on'), or the picture: taken after the nine refusals it had faded (12-05)
                        said = [m for m in oc.msgs_since(R, t_said) if re.search(r"Receive only there|No TX on", m)]
                        got["screen_rx_only"] = (said[:1] or _ocr_like(txt, "RECEIVEONLYTHERE") or
                                                 _ocr_like(txt, "NOTXON"))
                        oc.classic(R)
                        got["atu"] = _no_key(o, R, "the ATU's tune", lambda: _press_hold(R, "ATU"), 6,
                                             r"No tuner|No TX|Receive only")
                        got["swr_scan"] = _no_key(o, R, "SWR Scan opened and its Run",
                                                  lambda: (_swr_open(R), _swr_run(R)), 6, r"No TX|Receive only|SWR")
                        bench.close_apps(R)
                        res[f] = got
                        st.confirm(str(got))
                with o.step("x6200 in split: A 14.200, VFO B 100.000: the PTT refused for B's frequency") as st:
                    oc.home(o, R)
                    bench.open_page(R, "A")
                    _split_set(o, R, F_USB, USB, 100000000, USB)
                    try:
                        tr._off_air(o)
                        res["split"] = tr.press(o, R, "ptt", 100000000, tr.RX_ONLY)
                    finally:
                        _split_clear(o, R, F_USB, USB)
                    st.confirm(res["split"])
                with o.step("x6100 at 55.5 MHz (above 55 MHz, no transverter): refused, or not tuned at all") as st:
                    o.changing += 1
                    try:
                        X.send("set freq 55500000")
                        time.sleep(1.5)
                        fx = int(X.state.get("freq", 0))
                    finally:
                        o.changing -= 1
                    if fx == 55500000:
                        res["x6100_55"] = tr.press(o, X, "ptt", 55500000, tr.RX_ONLY)
                    else:
                        res["x6100_55"] = f"not tuned (reads {fx})"
                    bench.ensure(X, {"freq": F_USB})
                    st.confirm(str(res["x6100_55"]))
        bad = []
        for f in (100000000, 118000000):
            bad += [f"{tr.mhz(f)} {x}" for x in _refusals_ok(res[f], tr.RX_ONLY)]
        if bad:
            return False, "not refused (nothing said): " + "; ".join(bad), res
        return True, (f"the X6200's receive-only ranges refused every way to the air ({res[100000000]['ptt']!r}), in "
                      f"split too ({res['split']!r}); the X6100 above 55 MHz: {res['x6100_55']}"), res
    except (Refused, subprocess.CalledProcessError) as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
            r.send("ft8 close")
        try:
            o.changing += 1
            try:
                bench.close_apps(R)
                bench.ensure(R, {"split": 0, "vfo": 0})
                bench.ensure(R, {"freq": F_USB, "mode": USB})
                bench.ensure(X, {"freq": F_USB, "mode": USB})
            finally:
                o.changing -= 1
        except Refused:
            pass
        oa.home_both(o)


# ==== TX shift and split ==========================================================================================

F_10M, SHIFT_10M = 29620000, -100000     # 10 m FM, a repeater's -100 kHz


def _band_param(r, band_id, name):
    out = oa.ssh(r, f"sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db \"select val from band_params where "
                    f"bands_id={int(band_id)} and name='{name}'\"; true", 20).strip()
    return out or None


def _txf_now(o, what, secs=3.0, want=None):
    """Both radios' (freq, txf, split) once they hold still (and are want(name, tuple) where given)"""
    end = time.time() + secs
    while True:
        got = {n: (int(r.state.get("freq", 0)), int(r.state.get("txf") or 0), int(r.state.get("split", -1)))
               for n, r in o.r.items()}
        if want is None or all(want(n, v) for n, v in got.items()):
            return got
        if time.time() > end:
            raise Refused(f"{what}: (freq, TX freq, split) {got}")
        time.sleep(0.1)


def t_shift_setting(o):
    """TX shift per band (the web Bands page, both radios, 10 m -100 kHz; put back to 0 after, out of the band first):
    on 29.620 NFM split comes on, VFO B 29.520 in A's mode (B's mode in the band's memory: FM; with A in USB, USB), the
    status bar's '-100k' (the classic screen, OCR); the shift owns VFO B: A tuned by the VFO knob (10 detents), by
    rigctl's F, by TCI's vfo, by the band keys (up and back) moves B with it; rigctl's V VFOB, F 29.000 (B the VFO in
    use: REV) moves A with B, to 29.100; A=B (AB held) goes back to A + shift; split off pauses the shift (TX on the dial, the band's shift kept),
    on again brings it back; the shift 0 turns split off"""
    import orch_tx_rules as tr
    res = {}
    band = {}
    try:
        with o.step("both on 14.200 USB, 10 m's band with no shift as found; -100 kHz from the web on both") as st:
            oa.page_both(o, "A")
            tr._both_on(o, F_USB)
            for n, r in o.r.items():
                b = tr._band_at(r, F_10M)
                if not b:
                    raise Refused(f"{n}: no band at {F_10M}")
                if (b.get("params") or {}).get("tx_shift") or (b.get("params") or {}).get("split"):
                    raise Refused(f"{n}: {b['name']} has a shift or split as found: left alone")
                band[n] = b
            for n, r in o.r.items():
                st_, text = tr._shift_post(r, band[n], SHIFT_10M)
                if st_ != 200:
                    raise Refused(f"{n}: the web took no shift: HTTP {st_} {text[:100]}")
            st.confirm(", ".join(f"{n} {b['name']}" for n, b in band.items()))
        with o.step("29.620 NFM: split on, VFO B 29.520 in A's mode; the status bar '-100k'") as st:
            tr._both_on(o, F_10M, NFM)
            res["on"] = tr._txf_is(o, F_10M, F_10M + SHIFT_10M, 1, "the shift's band tuned")
            time.sleep(bench.DB_SETTLE_S)
            res["b_mode_nfm"] = {n: _band_param(r, band[n]["id"], "vfob_mode") for n, r in o.r.items()}
            o.both({"mode": USB})
            time.sleep(bench.DB_SETTLE_S)
            res["b_mode_usb"] = {n: _band_param(r, band[n]["id"], "vfob_mode") for n, r in o.r.items()}
            o.both({"mode": NFM})
            for r in o.r.values():
                oc.classic(r)
            res["bar"] = {}
            for n, r in o.r.items():
                p, txt = oa.shot_text(o, r, "txp-shift-setting status bar", box=(0, 0, 800, 120), psm=11)
                res["bar"][n] = _ocr_like(txt, "100K")
            st.confirm(str({k: res[k] for k in ("b_mode_nfm", "b_mode_usb", "bar")}))
        with bench.apart({"freq": bench.STEPPED}, "txp-shift-setting: each radio's A tuned its own way, then alike"):
            with o.step("the VFO knob 10 detents: B follows A") as st:
                o.changing += 1
                try:
                    for r in o.r.values():
                        r.take_control()
                        r.send("knob main 10")
                    time.sleep(1.5)
                finally:
                    o.changing -= 1
                res["knob"] = _txf_now(o, "the knob", want=lambda n, v: v[1] == v[0] + SHIFT_10M and v[0] != F_10M)
                tr._both_on(o, F_10M, NFM)
                st.confirm(str(res["knob"]))
            with o.step("rigctl F 29.610 on A: B follows; rigctl V VFOB, F 29.000, V VFOA: A followed B (REV)") as st:
                for r in o.r.values():
                    _rig(r, ["F 29610000"])
                res["cat_a"] = _txf_now(o, "rigctl's F on A", want=lambda n, v: v == (29610000, 29510000, 1))
                # rigctl reaches B only as the VFO in use (V VFOB: REV, rigctld.c), where A follows B (A = B - the
                # shift), back on A the shift as before: 29.100 listening, 29.000 sending (12-04: the test wanted B put
                # back to A + shift, the rule for a B written while A is in use, which this CAT cannot do)
                for r in o.r.values():
                    _rig(r, ["V VFOB", "F 29000000", "V VFOA"])
                time.sleep(1.0)
                res["cat_b"] = _txf_now(o, "rigctl's F on B (REV)", want=lambda n, v: v == (29100000, 29000000, 1))
                st.confirm(str(res["cat_b"]))
            with o.step("TCI's vfo:0,0 on A: B follows") as st:
                for r in o.r.values():
                    t, _ = H.tci_open(r.host)
                    try:
                        t.send("vfo:0,0,29600000;")
                        time.sleep(1.0)
                    finally:
                        t.close()
                    r.take_control()
                res["tci"] = _txf_now(o, "TCI's vfo", want=lambda n, v: v == (29600000, 29500000, 1))
                st.confirm(str(res["tci"]))
            with o.step("A=B (AB held on the classic screen): B back to A + shift") as st:
                t0 = time.time()
                for r in o.r.values():
                    _press_hold(r, "AB")
                time.sleep(1.0)
                res["a_eq_b"] = _txf_now(o, "A=B", want=lambda n, v: v == (29600000, 29500000, 1))
                res["a_eq_b_said"] = {n: [m for m in oc.msgs_since(r, t0) if "Clone" in m][:1] for n, r in o.r.items()}
                st.confirm(str(res["a_eq_b"]))
            with o.step("the band keys: up, then back: B follows A on 10 m") as st:
                o.changing += 1
                try:
                    for r in o.r.values():
                        r.send("set band 1")
                    time.sleep(2.0)
                    for r in o.r.values():
                        r.send("set band -1")
                    time.sleep(2.0)
                finally:
                    o.changing -= 1
                res["band"] = _txf_now(o, "the band keys", want=lambda n, v: 28000000 <= v[0] <= 29700000 and
                                       v[1] == v[0] + SHIFT_10M and v[2] == 1)
                tr._both_on(o, F_10M, NFM)
                st.confirm(str(res["band"]))
        with o.step("split off: the shift paused; on: back; the shift 0: split off") as st:
            o.both({"split": 0})
            res["paused"] = tr._txf_is(o, F_10M, F_10M, 0, "split off")
            res["kept"] = {n: int(((tr._band_at(r, F_10M) or {}).get("params") or {}).get("tx_shift") or 0)
                           for n, r in o.r.items()}
            o.both({"split": 1})
            res["again"] = tr._txf_is(o, F_10M, F_10M + SHIFT_10M, 1, "split on again")
            for n, r in o.r.items():
                tr._shift_post(r, band[n], 0)
            res["zero"] = _txf_now(o, "the shift 0", 4.0, want=lambda n, v: v[2] == 0)
            st.confirm(str({k: res[k] for k in ("kept", "zero")}))
        bad = []
        for n in o.r:
            if str(res["b_mode_nfm"].get(n)) != str(NFM) or str(res["b_mode_usb"].get(n)) != str(USB):
                bad.append(f"{n}: VFO B's mode {res['b_mode_nfm'].get(n)} in NFM, {res['b_mode_usb'].get(n)} in USB "
                           f"(A's mode wanted)")
            if not res["bar"].get(n):
                bad.append(f"{n}: no '-100k' read on the status bar")
            if res["kept"].get(n) != SHIFT_10M:
                bad.append(f"{n}: split off took the band's shift away ({res['kept'].get(n)})")
        if bad:
            return False, "; ".join(bad), res
        return True, ("10 m -100 kHz on both: split on with B in A's mode, '-100k' shown; B followed the knob, CAT, TCI and "
                      "the band keys, went back to A + shift after CAT on B and A=B; split off paused it, the shift 0 "
                      "turned split off"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            tr._both_on(o, F_USB)
            time.sleep(3.0)
            for n, b in band.items():
                tr._shift_post(o.r[n], b, 0)
            if band:
                o.both({"split": 0})
        except CATCH as e:
            o.st.ev(f"the TX shift not put back: {e}", "bad")
        oa.home_both(o)


def t_shift_winlink(o, s, l):
    """Winlink is simplex: Pat on s (Winlink on s alone; l's off: nothing answers) calling l's test call over ARDOP on
    14.105 is refused, nothing keyed, the web Winlink page's radio state carrying the reason: with 20 m's TX shift +5
    kHz ('a TX shift is set on this band'), in plain split with VFO B on 14.115 ('split would send on ...'), RIT +500 Hz
    ('RIT is set'), XIT +100 Hz ('XIT is set'; where the base has XIT). Each put back"""
    import orch_tx_rules as tr
    S = o.r[s]
    res = {}
    band = tr._band_at(S, oc.WL_DIAL)
    try:
        if not band or int((band.get("params") or {}).get("tx_shift") or 0):
            return False, f"{s}: 20 m's band {band and band.get('name')} missing or with a shift as found", res
        oc.ensure_alike(o, oc.WL_DIAL, USB_D)
        oc.classic(S)
        cases = [("shift", "a TX shift is set on this band"), ("split", "split would send on"),
                 ("rit", "RIT is set"), ("xit", "XIT is set")]
        with _winlink_one(o, s, "ardop"):
            with oc.session(o, "txp-shift-winlink", [s], oc.WL_DIAL):
                oc.role(o, s)
                for case, word in cases:
                    with o.step(f"{s} with {case}: Pat's call refused, nothing keyed, the page says why") as st:
                        with bench.apart({"split": bench.STEPPED, "vfo": bench.STEPPED, "rit": bench.STEPPED,
                                          "xit": bench.STEPPED}, f"txp-shift-winlink: {s}'s {case} set to be refused"):
                            try:
                                if case == "shift":
                                    tr._shift_post(S, band, 5000)
                                    S.wait("split by the shift", lambda: S.state.get("split") == 1, 5)
                                elif case == "split":
                                    _split_set(o, S, oc.WL_DIAL, USB_D, oc.WL_DIAL + 10000, USB_D)
                                else:
                                    v = 500 if case == "rit" else 100
                                    n0 = len(S.errs)
                                    S.send(f"set {case} {v}")
                                    S.wait(f"{case} {v} or its refusal", lambda: int(S.state.get(case) or 0) == v or
                                           any(e.startswith(f"{case}:") for e in S.errs[n0:]), 5)
                                    no = [e for e in S.errs[n0:] if e.startswith(f"{case}:")]
                                    if no:
                                        res[case] = {"skipped": no[0]}
                                        st.confirm(f"skipped: {no[0]}")
                                        continue
                                t0 = time.time()
                                ps = oc.PatSession(S, f"ardop:///{H.TEST_CALLS[l]}?freq={oc.WL_DIAL // 1000}")
                                try:
                                    said = oa.wait_msg(S, t0, r"^Winlink: no TX, ", 60)
                                    time.sleep(2.0)
                                    st_, page = oc._winlink(S)
                                finally:
                                    ps.close()
                                res[case] = {"said": said, "keyed": len(oc.tx_spans(S, t0)),
                                             "page": word in json.dumps(page)}
                            finally:
                                if case == "shift":
                                    tr._shift_post(S, band, 0)
                                elif case == "split":
                                    _split_clear(o, S, oc.WL_DIAL, USB_D)
                                elif case in ("rit", "xit"):
                                    S.send(f"set {case} 0")
                                    S.wait(f"{case} 0", lambda: int(S.state.get(case) or 0) == 0, 5)
                                bench.ensure(S, {"split": 0})
                        st.confirm(str(res[case]))
        bad = []
        for case, word in cases:
            g = res.get(case, {})
            if "skipped" in g:
                continue
            if g.get("keyed") or word not in (g.get("said") or "") or not g.get("page"):
                bad.append(f"{case}: {g}")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, f"{s}'s Winlink refused, nothing keyed, the page saying why: " + "; ".join(
            f"{c} {res[c].get('said', res[c].get('skipped'))!r}" for c, _ in cases), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            if band:
                tr._shift_post(S, band, 0)
        except CATCH:
            pass
        oa.home_both(o)


def _tci_vfo_b(r, hz):
    """VFO B's frequency set through TCI (vfo:0,1,HZ;) from this computer; control back for the bench"""
    t, _ = H.tci_open(r.host)
    try:
        t.send(f"vfo:0,1,{int(hz)};")
        time.sleep(0.6)
    finally:
        t.close()


SPLIT_A_UNDER_DB = 40          # txp-split-ptt: nothing on A is at least this under the over's level on B
GUI_LOG = "/tmp/x6100_log.txt"  # the GUI's log on either radio


def _gui_lines(r):
    """How many lines r's GUI log has now"""
    try:
        return int(oa.ssh(r, f"wc -l < {GUI_LOG}").strip() or 0)
    except (Refused, ValueError):
        return 0


def _gui_since(r, n0, pattern, most=40):
    """r's GUI log lines after line n0 matching pattern (egrep), the last most, each cut to 160 characters"""
    try:
        out = oa.ssh(r, f"tail -n +{n0 + 1} {GUI_LOG} | grep -E '{pattern}' | tail -n {most} || true")
    except Refused as e:
        return [f"not read: {e}"]
    return [" ".join(x.split())[:160] for x in out.splitlines() if x.strip()]


def t_split_ptt(o):
    """The X6200's PTT in split goes out on the TX frequency in the listen VFO's mode and the VFO comes back: A 14.100
    USB, B 14.150 USB, split on (the classic screen), the X6100 on 14.150 (declared): a TCI tone of 1000 Hz rises at
    14.151; the radio's own knob turned 5 detents under it (written into its input device: it takes control from the
    client, whose over goes on; the remote may not take it while the radio transmits) moves the dial (A) but the tone
    stays at 14.151; after the over the X6200 listens on A again (vfo 0, split 1,
    A as the knob left it). (B moved under it is not tried: the TCI server sets no channel 1, vfo:0,1 is answered with
    A's frequency, 12-05.) The X6100 on 14.100: a TCI tone rises nothing at 14.101 (its level at 14.151 kept too). A
    in AM, B 14.150 USB: the remote's PTT puts AM's carrier on 14.150 (the listen VFO's mode). Split and B put back"""
    s, l = H.B, H.A
    S, L = o.r[s], o.r[l]
    fa, fb = 14100000, 14150000
    res = {}
    try:
        with bench.apart({"freq": bench.STEPPED, "split": (1, 0), "vfo": bench.STEPPED, "mode": bench.STEPPED},
                         "txp-split-ptt: the X6200 in split (A 14.100, B 14.150), the X6100 on B or A"):
            oc.ensure_alike(o, fb, USB, agc=2)
            oc.classic(S)
            _split_set(o, S, fa, USB, fb, USB)
            got = {}
            with o.step("TCI tone: on B + 1 kHz; the knob under it moves A, not the TX") as st:
                with oc.session(o, "txp-split-ptt tone", [s], fb) as watch:
                    oc.role(o, s)
                    time.sleep(1.2)
                    q1 = _quiet(L, fb + 1000, 200)
                    n_log = _gui_lines(S)
                    # 13 s: control from the TCI client took 6 s on the X6200 (12-06 01:15), and the knob's second
                    # was read after the 9 s over had ended (0.9 dB, where the tone stood at 85 dB all through)
                    th, kg = _keyed(lambda: bench.tci_send(S, [[1000, 13.0]], watch=watch, max_s=15))
                    S.wait("on the air", lambda: S.tx or watch.why, 4)
                    t0 = time.time()
                    time.sleep(2.0)
                    got["b1"] = _rise(q1, _lvl(L, fb + 1000, t0 + 0.5, time.time(), 200))
                    f_before = int(S.state.get("freq", 0))
                    t_ctl = time.time()
                    # the TCI client holds control: the remote's knob was refused ('controlled by a TCI client',
                    # 12-05), and so is the remote's claim while the radio transmits ('busy: the radio is
                    # transmitting', ctl_claim, 12-06). The radio's own knob takes it under the over and the
                    # client's over goes on (tci_server.c C01): five detents written into its input device
                    import orch_cov_w_screens as ws
                    o.own_local += 1                # the knob's claim at the radio is the test's own: not rerun for it
                    try:
                        ws._detents(S, 5)
                        t_knob = time.time()
                        got["ctl_s"] = round(t_knob - t_ctl, 1)
                        try:
                            S.wait("the dial moved", lambda: int(S.state.get("freq", 0)) != f_before, 3)
                        except Refused:
                            pass
                        t1 = time.time() + 0.5      # the second after the dial moved, the tone judged there
                        time.sleep(2.0)
                        got["knob_freq"] = (f_before, int(S.state.get("freq", 0)))
                        _joined(th, kg)
                        # read once the over is through: the listener's spectrum frames come late, and the second up to
                        # 'now' had none yet (12-05 00:02: 0.5 dB read there, where the same second read 84 dB after)
                        got["b1_after_knob"] = _rise(q1, _lvl(L, fb + 1000, t1, t1 + 1.0, 200))
                        if not any(a <= t1 and (b is None or b >= t1 + 1.0) for a, b in oc.tx_spans(S, t0 - 5.0)):
                            raise Refused(f"{s}'s over ended before the second after the knob (control took "
                                          f"{got['ctl_s']} s): not judged")
                    finally:
                        try:
                            S.take_control(force=True)      # the bench's again, the over through
                        finally:
                            o.own_local -= 1
                    time.sleep(1.5)
                    got["after"] = (int(S.state.get("freq", 0)), int(S.state.get("vfo", -1)), int(S.state.get("split", -1)))
                    # the evidence when the tone leaves B (12-05: three runs, the GUI resent A's dial at the knob): B's
                    # level each 0.5 s from the key, the over's own on/off, and the GUI's VFO and TCI lines meanwhile
                    got["b1_steps"] = [(round(a - t_knob, 1), _rise(q1, _lvl(L, fb + 1000, a, a + 0.5, 200)))
                                       for a in [t0 + 0.5 * i for i in range(int((time.time() - t0) / 0.5))]]
                    got["spans"] = [(round(a - t_knob, 2), None if b is None else round(b - t_knob, 2))
                                    for a, b in oc.tx_spans(S, t0 - 5.0)]
                    got["gui"] = _gui_since(S, n_log, r"Radio set vfo|tci:|modem|split|control")
                res["tone"] = got
                st.confirm(str(got))
            _split_set(o, S, fa, USB, fb, USB)
            with o.step("the X6100 on A: the TCI tone rises nothing at A + 1 kHz") as st:
                o.changing += 1
                try:
                    bench.ensure(L, {"freq": fa})
                finally:
                    o.changing -= 1
                with oc.session(o, "txp-split-ptt nothing on A", [s], fb) as watch:
                    oc.role(o, s)
                    time.sleep(1.2)
                    qa = _quiet(L, fa + 1000, 200)
                    qb = _quiet(L, fb + 1000, 200)
                    _, t0, t1 = bench.tci_send(S, [[1000, 4.0]], watch=watch)
                    res["on_a"] = _rise(qa, _lvl(L, fa + 1000, t0 + 0.8, t1 - 0.2, 200))
                    res["on_a_at_b"] = _rise(qb, _lvl(L, fb + 1000, t0 + 0.8, t1 - 0.2, 200))   # what it saw at B
                S.take_control()
                st.confirm(f"{res['on_a']} dB at A + 1 kHz")
            with o.step("A in AM, B 14.150 USB: the PTT puts AM's carrier on 14.150") as st:
                _split_set(o, S, fa, AM, fb, USB)
                o.changing += 1
                try:
                    bench.ensure(L, {"freq": fb, "mode": AM})
                finally:
                    o.changing -= 1
                with oc.session(o, "txp-split-ptt AM", [s], fb) as watch:
                    oc.role(o, s)
                    time.sleep(1.2)
                    q = _quiet(L, fb, 300)
                    hold, t0 = o.hold(), time.time()
                    while time.time() - t0 < 3.0 and not watch.why:
                        S.send(f"key PTT 1 {hold}")
                        time.sleep(0.4)
                    t1 = time.time()
                    S.send("key PTT 0")
                    S.wait("off the air", lambda: not S.tx, 4)
                    res["am"] = {"at_b": _rise(q, _lvl(L, fb, t0 + 0.8, t1, 300)),
                                 "after": (int(S.state.get("freq", 0)), int(S.state.get("vfo", -1)))}
                st.confirm(str(res["am"]))
            _split_clear(o, S, fb, USB)
        g = res["tone"]
        bad = []
        if (g.get("b1") or 0) < HEARD_DB:
            bad.append(f"the tone at B + 1 kHz {g.get('b1')} dB")
        if g["knob_freq"][0] == g["knob_freq"][1] or (g.get("b1_after_knob") or 0) < HEARD_DB:
            bad.append(f"the knob under PTT: dial {g['knob_freq']}, the tone at B + 1 kHz after {g.get('b1_after_knob')}")
        if g["after"] != (g["knob_freq"][1], 0, 1):
            bad.append(f"after the over (freq, vfo, split) {g['after']}")
        # the over on A would rise there as on B (84 dB, 12-05); the X6100's receiver shows 18-19 dB at A + 1 kHz for a
        # carrier 50 kHz off (its spurs, x6100-spectrum-artifacts), so a rise is judged against the over's own on B
        if (res["on_a"] or 0) >= max(QUIET_DB, (g.get("b1") or 0) - SPLIT_A_UNDER_DB):
            bad.append(f"something at A + 1 kHz: {res['on_a']} dB (the over on B {g.get('b1')})")
        if (res["am"].get("at_b") or 0) < HEARD_DB or res["am"]["after"] != (fa, 0):
            bad.append(f"AM in split: {res['am']}")
        if bad:
            return False, "x6200 in split: " + "; ".join(bad), res
        return True, (f"x6200 in split: TCI out on B ({g['b1']} dB), the knob moved A not the TX "
                      f"({g['b1_after_knob']} dB still at B), back on A after; nothing on A; the PTT in AM on B "
                      f"({res['am']['at_b']} dB)"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
        try:
            _split_clear(o, S, fb, USB)
        except Refused:
            pass
        oa.home_both(o)


def t_split_cw(o, hands=False):
    """The X6200 in split (A 14.050 CW, B 14.060 CW; the X6100 on A decoding): the GUI's CW key stays on the listen VFO
    A: TCI CW, the remote's cwsend (the radio's own keyer), MSG > CW and the CW Keyboard's typed text each decoded by
    the X6100 on 14.050; the TX panel (Show TX info) says 14.050.000 while it sends, not 14.060 (a picture, its title
    read glyph by glyph: _panel_title).
    hands (txp-split-cw-hands: the owner at the X6200, owner_ok_atu_tune): also what the base keys itself, the owner's
    paddle in the KEY jack (decoded on A) and the hand mic's PTT with A in AM (A's carrier heard, not B), and the radio's
    tuner's carrier (the ATU's long press: heard on A). Split and B put back"""
    if hands:
        H.owner_gate("hands", "someone at the X6200 for its paddle and hand mic in split")
        _owner_file("atu_tune", "the X6200's own tuner keyed in split (the base's carrier)")
    s, l = H.B, H.A
    S, L = o.r[s], o.r[l]
    fa, fb = 14050000, 14060000
    res = {}
    mid = None
    try:
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(HERE, "tci_cw_tx.py"),
                        f"root@{S.host}:/tmp/tci_cw_tx.py"], check=True)
        mid, idx, _ = oc._cw_msg_add(S, "TEST TEST")
        with oc.cfg_kept(S, {"mag_alc": 1, "key_speed": 20}), \
                bench.apart({"freq": bench.STEPPED, "split": (1, 0), "vfo": bench.STEPPED, "mode": bench.STEPPED},
                            "txp-split-cw: the X6200 in split (A 14.050, B 14.060), keyed on its listen VFO A"):
            oc.ensure_alike(o, fa, CW, agc=2)
            oc.classic(S)
            _split_set(o, S, fa, CW, fb, CW)
            ways = [("tci", lambda w: oc.tci_cw(o, S, "TEST TEST", w)),
                    ("cwsend", lambda w: (S.send("cwsend TEST TEST"), S.wait("on the air", lambda: S.tx or w.why, 5),
                                          oc.wait_quiet(S, 2.5, 30, w))),
                    ("msg_cw", lambda w: _msg_cw_send(S, idx, w)),
                    ("cw_kbd", lambda w: _cw_kbd_send(S, "TEST TEST", w))]
            if hands:
                ways.append(("paddle", lambda w: _owner_wait(o, "KEY 'TEST TEST' ON THE X6200'S PADDLE (KEY JACK)",
                                                             lambda: "TEST" in oc.cw_settled(L, 1.0), 240)))
            for name, way in ways:
                got = {}
                with o.step(f"x6200 in split, {name}: decoded on A") as st:
                    with oc.session(o, f"txp-split-cw {name}", [s], fa) as watch:
                        oc.role(o, s)
                        L.cw = ""
                        th, kg = _keyed(lambda: way(watch))
                        try:
                            S.wait("on the air", lambda: S.tx or watch.why or not th.is_alive(), 250 if hands else 8)
                            time.sleep(1.2)
                            if name == "tci":
                                p = oa.shot(o, S, f"txp-split-cw TX panel {name}")
                                title = _panel_title(p).replace(" ", "")
                                got.update(panel=title, panel_a="14.050.000" in title,
                                           panel_b=re.search(r"14\.0[^5]0\.000", title) is not None)
                        finally:
                            _joined(th, kg, 260 if hands else 45)
                        time.sleep(1.5)
                        got["heard"] = oc.cw_settled(L)
                        S.take_control()
                    res[name] = got
                    st.confirm(str(got))
                _split_set(o, S, fa, CW, fb, CW)
            if hands:
                with o.step("x6200 in split, A in AM: the hand mic's PTT: A's carrier heard, not B's") as st:
                    _split_set(o, S, fa, AM, fb, AM)
                    o.changing += 1
                    try:
                        bench.ensure(L, {"mode": AM})
                    finally:
                        o.changing -= 1
                    with oc.session(o, "txp-split-cw hand mic", [s], fa):
                        oc.role(o, s)
                        q = _quiet(L, fa, 300)
                        t0 = time.time()
                        _owner_wait(o, "PRESS THE X6200'S HAND MIC PTT FOR 3 SECONDS",
                                    lambda: bool(oc.tx_spans(S, t0)) and not S.tx, 240)
                        sp = oc.tx_spans(S, t0)
                        res["hand_mic"] = {"at_a": _rise(q, _lvl(L, fa, sp[0][0] + 0.5, sp[0][1] or time.time(), 300))}
                    st.confirm(str(res["hand_mic"]))
                with o.step("x6200 in split: the ATU's tune on A (its carrier heard there)") as st:
                    import orch_cov_w_gated as og
                    rows0 = og._atu_rows(S)
                    try:
                        with og._session(o, "txp-split-cw atu", s, fa, watch_w=og.ATU_MAX_W.get(s, 8.0)) as watch:
                            q = L.meter
                            t0 = time.time()
                            _press_hold(S, "ATU")
                            S.wait("the tuner on the air", lambda: S.tx or watch.why, og.ATU_KEY_WAIT_S)
                            while S.tx and time.time() - t0 < og.ATU_TUNE_MAX_S:
                                time.sleep(0.1)
                            if S.tx:
                                _press_hold(S, "ATU", 0.15)
                                S.send("set atu 0")
                            m = oc.meters(L, t0, time.time())
                            res["atu"] = {"l_meter_max": max(m) if m else None, "l_quiet": q}
                        bench.ensure(S, {"atu": 0})
                    finally:
                        og._atu_put_back(o, S, rows0)
                    st.confirm(str(res["atu"]))
            _split_clear(o, S, fa, CW)
        bad = []
        for name in [w[0] for w in ways]:
            if "TEST" not in res.get(name, {}).get("heard", ""):
                bad.append(f"{name}: the X6100 on A decoded {res.get(name, {}).get('heard')!r}")
        if not res["tci"].get("panel_a") or res["tci"].get("panel_b"):
            bad.append(f"the TX panel: 14.050 read {res['tci'].get('panel_a')}, 14.060 read {res['tci'].get('panel_b')}")
        if hands:
            if (res["hand_mic"].get("at_a") or 0) < HEARD_DB:
                bad.append(f"the hand mic in split: {res['hand_mic']}")
            a = res["atu"]
            if a.get("l_meter_max") is None or a["l_meter_max"] - (a.get("l_quiet") or -130) < HEARD_DB:
                bad.append(f"the ATU's tune in split: {a}")
        if bad:
            return False, "x6200 in split: " + "; ".join(bad), res
        return True, ("x6200 in split: " + ", ".join(f"{n} decoded on A" for n in [w[0] for w in ways])
                      + "; the TX panel said 14.050" + ("; the hand mic and the tuner on A too" if hands else "")), res
    except (Refused, subprocess.CalledProcessError) as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
        try:
            _split_clear(o, S, fa, CW)
        except Refused:
            pass
        if mid is not None:
            oc._cw_msg_del(S, mid)
        oa.home_both(o)


def _msg_cw_send(S, idx, watch):
    m = oc.MsgCw(S, idx)
    try:
        m.tx()
        S.wait("on the air", lambda: S.tx or watch.why, 6)
        oc.wait_quiet(S, 2.5, 30, watch)
    finally:
        m.close()


def _cw_kbd_send(S, text, watch):
    """The CW Keyboard app (open 117): text typed into it with its Enter (the remote's type), sent; closed after"""
    S.take_control()
    S.send(f"open {ACT_CW_KBD}")
    S.wait("the CW Keyboard", lambda: oa.win(S).lower().startswith("cw keyboard"), 8)
    time.sleep(1.0)
    try:
        S.send(f"type {text}")
        S.wait("on the air", lambda: S.tx or watch.why, 6)
        oc.wait_quiet(S, 2.5, 30, watch)
    finally:
        bench.close_apps(S)


# ==== Settings > TX Cal's TX PROTECTION ===========================================================================

TX_RANGES_FILE = "/mnt/tx_ranges.conf"
OWN = "# the bench's own list (txp-tx-ranges), put back after\n7.000-7.100\n14.000-14.100\n"
BAND_USE = {                    # (choice, TX outside ham bands): [(Hz, the configurator's tx_use: 2 TX, 1 not)]
    (0, 0): [(7100000, 2), (7250000, 2), (3560000, 2), (27185000, 1)],
    (1, 0): [(7100000, 2), (7250000, 1), (3560000, 1), (3540000, 2), (27185000, 1)],
    (2, 0): [(7050000, 2), (7150000, 1), (14050000, 2), (14200000, 1)],
    (0, 1): [(27185000, 2), (7100000, 2)],
    (1, 1): [(27185000, 1), (7250000, 1)],
}
RANGE_NAMES = {0: "Ham bands", 1: "South Korea", 2: "Own list"}
TX_RANGES_ROW = r"TX ranges|^\s*(" + "|".join(RANGE_NAMES.values()) + r")\s*$"   # TX Cal's row: label or value


def _choose(r, v):
    ans = _sock(r, {"cmd": "disp_set", "text": "tx_ranges", "val": int(v)})
    if ans.get("t") != "ok":
        raise Refused(f"{r.name}: TX ranges {v} not chosen as the web chooses it: {ans}")


def _use(r, hz):
    """2 where every TX path would transmit on hz, 1 where not: the configurator's tx_use (cfg_tx_refusal_text, what
    the TX paths ask). Its band_use is the hardware's reach (27.185 'transmit' under Ham bands: HF 0.1-55 MHz), not the
    TX ranges (12-05); None with no answer"""
    ans = _sock(r, {"cmd": "tx_use", "hz": int(hz)})
    return None if "tx" not in ans else 2 if ans.get("tx") else 1


def _settings_row(o, r, tab, row_rx, label):
    """Settings open on tab, the MFK walked to the row whose focus (the remote's focus?) reads like row_rx: its text;
    by its picture (orch_cov_w_system's walk) where the GUI has no focus?"""
    import orch_cov_w_system as sy
    sy._settings(o, r, tab)
    try:
        try:
            oa.focus(r)
            have = True
        except Refused:
            have = False
        if have:
            rx = re.compile(row_rx, re.I)
            seen = []
            for way in (1, -1):
                last, same = None, 0
                for _ in range(60):
                    fo = oa.focus(r)
                    t = str(fo.get("text") or "")
                    if rx.search(t):
                        return t
                    seen.append(t[:30])
                    same = same + 1 if t == last else 0
                    last = t
                    if same >= 2:
                        break
                    oa.turn(r, "mfk", way, sy.SET, rest=0.35)
            if any(seen):
                raise Refused(f"{r.name}: no row like {row_rx!r} on {tab} (focus read {seen[-8:]})")
            # the focus read nothing at every turn (12-05: the X6100 just after a GUI restart): its picture, as for a
            # GUI with no focus?
            o.st.ev(f"{r.name}: focus? read nothing on {tab}: the rows read by their picture", "info")
        text, p = sy._walk(o, r, row_rx, label=label)
        return text
    finally:
        sy._close_settings(r)


def t_tx_ranges(o):
    """TX PROTECTION on both radios (nothing keyed): the own list read and written through the web (GET and POST
    /api/tx_ranges: the radio reads it again and answers its two ranges; the file kept and put back byte for byte); the
    configurator's tx_use (what every TX path asks) for each choice, as the web Display page's Transmitter card chooses
    it: Ham bands (7.100 and
    7.250 TX, CB receive only), South Korea (7.250 and 3.560 not, 3.540 yes), Own list (7.050 and 14.050 only), TX outside
    ham bands on with Ham bands (CB TX) and with South Korea (the narrower wins: CB not); the file edited by hand and
    Read again (tx_ranges_read: three ranges, 21.050 TX); South Korea kept over a GUI restart (cfg?, the web's disp_get
    and Settings > TX Cal's row); a settings file holding a value the radio cannot read (tx_ranges 7, written with the
    GUI stopped, params.db backed up in /mnt/bench_backups first) brings Ham bands back. Every choice and the switch put
    back as found"""
    import orch_tx_rules as tr
    res = {}
    was = {}
    out0 = {}
    try:
        for n, r in o.r.items():
            was[n] = str(oa.cfg(r, "tx_ranges"))
            out0[n] = str(oa.cfg(r, "tx_outside_bands"))
            if out0[n] != "0":
                return False, f"{n}: TX outside ham bands is on as found: left alone", res
        with contextlib.ExitStack() as keep:
            for r in o.r.values():
                keep.enter_context(oa.file_kept(r, TX_RANGES_FILE))
            keep.callback(lambda: tr._ranges_back(o, dict(was)))
            with o.step("the own list through the web: GET, POST (read again by the radio)") as st:
                for n, r in o.r.items():
                    st_, g = oa.http_json(r, "/api/tx_ranges")
                    st2, p = oa.http_json(r, "/api/tx_ranges", "POST", {"text": OWN})
                    st3, g2 = oa.http_json(r, "/api/tx_ranges")
                    res[f"web_{n}"] = {"get": st_, "post": st2, "answer": p if isinstance(p, dict) else str(p)[:80],
                                       "back": isinstance(g2, dict) and g2.get("text") == OWN}
                    if st_ != 200 or st2 != 200 or not isinstance(p, dict) or p.get("tx_own_count") != 2 or \
                            not res[f"web_{n}"]["back"]:
                        raise Refused(f"{n}: /api/tx_ranges: {res[f'web_{n}']}")
                st.confirm(str(res[f"web_{H.A}"]))
            for (choice, outside), cases in BAND_USE.items():
                with o.step(f"{RANGE_NAMES[choice]}, TX outside ham bands {outside}: tx_use") as st:
                    got = {}
                    for n, r in o.r.items():
                        _choose(r, choice)
                        bench.cfg_set(r, "tx_outside_bands", outside)
                        time.sleep(0.5)
                        got[n] = [(hz, _use(r, hz)) for hz, _ in cases]
                    for n in o.r:
                        bench.cfg_set(o.r[n], "tx_outside_bands", 0)
                    res[f"use_{choice}_{outside}"] = got
                    wrong = {n: [(hz, u, w) for (hz, u), (_, w) in zip(v, cases) if u != w] for n, v in got.items()}
                    if any(wrong.values()):
                        raise Refused(f"tx_use with {RANGE_NAMES[choice]} (outside {outside}): (Hz, got, wanted) "
                                      f"{wrong}")
                    st.confirm(str(got[H.A]))
            with o.step("the file edited by hand, Read again: three ranges, 21.050 TX") as st:
                for n, r in o.r.items():
                    oa.ssh(r, f"printf '21.000-21.100\\n' >> {TX_RANGES_FILE} && sync")
                    _choose(r, 2)
                    ans = _sock(r, {"cmd": "tx_ranges_read"})
                    res[f"read_{n}"] = {"count": ans.get("tx_own_count"), "use_21050": _use(r, 21050000)}
                    if res[f"read_{n}"] != {"count": 3, "use_21050": 2}:
                        raise Refused(f"{n}: Read again: {res[f'read_{n}']}")
                st.confirm(str(res[f"read_{H.A}"]))
            with o.step("South Korea chosen, kept over a GUI restart (cfg?, the web, Settings > TX Cal)") as st:
                for r in o.r.values():
                    _choose(r, 1)
                time.sleep(bench.DB_SETTLE_S + 1)
                for n in o.r:
                    oa.gui_restart(o, n, "txp-tx-ranges: the choice kept over a restart")
                got = {}
                for n, r in o.r.items():
                    d = _sock(r, {"cmd": "disp_get"})
                    got[n] = {"cfg": str(oa.cfg(r, "tx_ranges")), "web": d.get("tx_ranges"),
                              # the row's focus reads its value, not its label (12-05: the X6200's 'South Korea')
                              "settings": _settings_row(o, r, "TX Cal", TX_RANGES_ROW, "txp-tx-ranges")}
                res["restart"] = got
                bad = {n: g for n, g in got.items() if g["cfg"] != "1" or str(g["web"]) != "1" or
                       "KOREA" not in oa.squash(g["settings"])}
                if bad:
                    raise Refused(f"South Korea after the restart: {bad}")
                st.confirm(str(got))
            with o.step("a settings file the radio cannot read (tx_ranges 7): Ham bands back") as st:
                got = {}
                for n, r in o.r.items():
                    oa.ssh(r, f"mkdir -p {BK} && cp -p /mnt/params.db {BK}/params.db.txp-tx-ranges && sync")
                    oa.gui_restart(o, n, "txp-tx-ranges: a value it cannot read in its settings",
                                   between="sqlite3 -cmd '.timeout 3000' /mnt/params.db \"update params set val='7' "
                                           "where name='tx_ranges'\"; sync")
                    got[n] = str(oa.cfg(r, "tx_ranges"))
                res["bad_file"] = got
                if any(v != "0" for v in got.values()):
                    raise Refused(f"tx_ranges after a value of 7 in the settings: {got} (Ham bands, 0, wanted)")
                st.confirm(str(got))
        return True, ("the own list through the web and Read again; tx_use right for Ham bands, South Korea, the own "
                      "list and TX outside ham bands (the narrower winning); South Korea kept over a restart (cfg?, "
                      "the web, Settings); a value the radio cannot read: Ham bands"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                if out0.get(n) is not None:
                    bench.cfg_set(r, "tx_outside_bands", out0[n])
            except Refused as e:
                o.st.ev(f"{n}: TX outside ham bands not put back: {e}", "bad")
        try:
            tr._ranges_back(o, was)
        except CATCH as e:
            o.st.ev(f"TX ranges not put back: {e}", "bad")
        oa.home_both(o)


# ==== the radio core ==============================================================================================

CB_C = ("CB C", 26965000, 27405000)


def _band_row(r, name):
    out = oa.ssh(r, f"sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db \"select id from bands where name='{name}' "
                    f"and type=1 limit 1\"; true", 20).strip()
    return int(out) if out.isdigit() else None


def t_cb_c(o):
    """CB C covers channels 1-40 (26.965-27.405 MHz) with its own AM and preamp settings, on both: the web's
    /api/bands has CB C from 26965000 up to 27405000; from 14.200 USB 'set freq 27405000' (channel 40) and 26965000
    (channel 1): the state's mode and PRE take CB C's saved ones (band_params vfoa_mode, vfoa_pre: AM); PRE turned in CB
    C, out to 14.200 and back to 27.205: CB C's PRE is the turned one (its own memory), put back after. Receive only"""
    res = {}
    pre0 = {}
    try:
        with o.step("the web's band list: CB C 26.965-27.405") as st:
            for n, r in o.r.items():
                st_, bands = oa.http_json(r, "/api/bands")
                b = next((x for x in bands if x.get("name") == CB_C[0]), None) if isinstance(bands, list) else None
                res[f"band_{n}"] = b and (b.get("start_freq"), b.get("stop_freq"), b.get("type"))
                if not b or (b["start_freq"], b["stop_freq"]) != CB_C[1:]:
                    raise Refused(f"{n}: CB C on the web reads {res[f'band_{n}']}")
            st.confirm(str(res[f"band_{H.A}"]))
        saved = {}
        for n, r in o.r.items():
            bid = _band_row(r, CB_C[0])
            saved[n] = {"mode": _band_param(r, bid, "vfoa_mode"), "pre": _band_param(r, bid, "vfoa_pre"), "id": bid}
        res["saved"] = saved
        with bench.apart({"mode": bench.STEPPED, "pre": bench.STEPPED},
                         "txp-cb-c: each radio takes its own CB C memory's mode and PRE"):
            for f in (CB_C[2], CB_C[1]):
                with o.step(f"from 14.200 USB to {f}: CB C's saved mode and PRE") as st:
                    oa.page_both(o, "A")
                    o.both({"freq": F_USB, "mode": USB})
                    o.changing += 1
                    try:
                        for r in o.r.values():
                            r.send(f"set freq {f}")
                        time.sleep(2.0)
                    finally:
                        o.changing -= 1
                    got = {n: {"freq": int(r.state.get("freq", 0)), "mode": r.state.get("mode"), "pre": r.state.get("pre")}
                           for n, r in o.r.items()}
                    res[f"at_{f}"] = got
                    bad = {n: g for n, g in got.items() if g["freq"] != f or str(g["mode"]) != str(saved[n]["mode"] or AM) or
                           (saved[n]["pre"] is not None and str(g["pre"]) != str(saved[n]["pre"]))}
                    if bad:
                        raise Refused(f"on {f}: {bad} (CB C's saved {saved})")
                    st.confirm(str(got))
            with o.step("PRE turned in CB C, out to 14.200 and back: CB C's own PRE kept") as st:
                o.changing += 1
                try:
                    for n, r in o.r.items():
                        r.send("set freq 27205000")
                    time.sleep(1.5)
                    for n, r in o.r.items():
                        pre0[n] = int(r.state.get("pre", 0))
                        bench.ensure(r, {"pre": 0 if pre0[n] else 1})
                    time.sleep(bench.DB_SETTLE_S)
                    for r in o.r.values():
                        r.send(f"set freq {F_USB}")
                    time.sleep(2.0)
                    for r in o.r.values():
                        r.send("set freq 27205000")
                    time.sleep(2.0)
                    got = {n: int(r.state.get("pre", -1)) for n, r in o.r.items()}
                finally:
                    o.changing -= 1
                res["pre_kept"] = got
                if any(got[n] != (0 if pre0[n] else 1) for n in got):
                    raise Refused(f"CB C's PRE after leaving and coming back: {got} (turned from {pre0})")
                st.confirm(str(got))
        return True, (f"CB C 26.965-27.405 on the web; 27.405 and 26.965 took CB C's saved mode and PRE "
                      f"({ {n: (g['mode'], g['pre']) for n, g in res[f'at_{CB_C[2]}'].items()} }); its PRE kept on its "
                      f"own"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            o.changing += 1
            try:
                for n, r in o.r.items():
                    if n in pre0:
                        bench.ensure(r, {"freq": 27205000})
                        bench.ensure(r, {"pre": pre0[n]})
                time.sleep(bench.DB_SETTLE_S)
            finally:
                o.changing -= 1
            o.both({"freq": F_USB, "mode": USB})
        except CATCH as e:
            o.st.ev(f"CB C's PRE not put back: {e}", "bad")
        oa.home_both(o)


def _keys_post(r, key, val):
    st, text = oa.http(r, "/api/keys", "POST", {"key": key, "val": val})
    if st != 200:
        raise Refused(f"{r.name}: /api/keys {key} {val}: HTTP {st} {text[:80]}")


def t_lock_band_mode(o):
    """Settings > Keys > FREQUENCY LOCK > Per band and mode, on both (set on the web Keys page, put back after): on 20 m
    USB the dial locked (set lock 1: ulock 1); CW: unlocked ('Dial unlocked (this band and mode)'); USB again: locked
    ('Dial locked (this band and mode)'); each GUI restarted (planned, after the settings were written): 20 m USB still
    locked. Unlocked and the option put back after"""
    res = {}
    lp0 = {}
    try:
        for n, r in o.r.items():
            k = _sock(r, {"cmd": "keys_get"})
            lp0[n] = k.get("lock_per_band")
            if lp0[n] is None:
                return False, f"{n}: Settings > Keys has no lock_per_band", res
            if int(r.state.get("ulock", 0)):
                return False, f"{n}: the dial locked as found: left alone", res
        with o.step("Per band and mode on (the web Keys page), 20 m USB, the dial locked") as st:
            oa.page_both(o, "A")
            o.both({"freq": F_USB, "mode": USB})
            for r in o.r.values():
                _keys_post(r, "lock_per_band", 1)
            time.sleep(0.5)
            for r in o.r.values():
                r.send("set lock 1")
            for r in o.r.values():
                r.wait("the dial locked", lambda r=r: int(r.state.get("ulock", 0)) == 1, 4)
            st.confirm("ulock 1 on both")
        with o.step("CW: unlocked; USB again: locked, said") as st:
            t0 = time.time()
            o.both({"mode": CW})
            res["cw"] = {n: int(r.state.get("ulock", -1)) for n, r in o.r.items()}
            t1 = time.time()
            o.both({"mode": USB})
            time.sleep(0.8)
            res["usb"] = {n: int(r.state.get("ulock", -1)) for n, r in o.r.items()}
            res["said"] = {n: ([m for m in oc.msgs_since(r, t0) if "unlocked (this band and mode)" in m][:1],
                               [m for m in oc.msgs_since(r, t1) if "Dial locked (this band and mode)" in m][:1])
                           for n, r in o.r.items()}
            if any(v != 0 for v in res["cw"].values()) or any(v != 1 for v in res["usb"].values()):
                raise Refused(f"the lock in CW {res['cw']}, in USB again {res['usb']}")
            if not all(a and b for a, b in res["said"].values()):
                raise Refused(f"not said: {res['said']}")
            st.confirm(str(res["said"]))
        with o.step("each GUI restarted: 20 m USB still locked") as st:
            time.sleep(bench.DB_SETTLE_S + 1)
            for n in o.r:
                oa.gui_restart(o, n, "txp-lock-band-mode: the lock kept over a restart")
            time.sleep(2.0)
            res["restart"] = {n: (int(r.state.get("freq", 0)), int(r.state.get("mode", -1)), int(r.state.get("ulock", -1)))
                              for n, r in o.r.items()}
            if any(v[2] != 1 or v[1] != USB for v in res["restart"].values()):
                raise Refused(f"after the restart (freq, mode, ulock): {res['restart']}")
            st.confirm(str(res["restart"]))
        return True, "the lock per band and mode on both: off in CW, back in USB, said; kept over a restart", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                r.take_control()
                o.changing += 1
                try:
                    bench.ensure(r, {"mode": USB})
                finally:
                    o.changing -= 1
                r.send("set lock 0")
                r.wait("unlocked", lambda r=r: int(r.state.get("ulock", 0)) == 0, 4)
                time.sleep(bench.DB_SETTLE_S)
                if lp0.get(n) is not None:
                    _keys_post(r, "lock_per_band", int(lp0[n]))
            except CATCH as e:
                o.st.ev(f"{n}: the lock or Per band and mode not put back: {e}", "bad")
        oa.home_both(o)


# ==== the orc's rows ==============================================================================================

COVERS = {
    "cwp-alc-grey": (["cw-alc-grey"], []),
    "cwp-own-carrier": (["cw-own-carrier-on-vfo-line"], []),
    "cwp-dec-snr": (["cw-decoder-dec-snr"], []),
    "cwp-key-train": (["cw-key-train"], []),
    "cwp-tuner-looks": (["cw-tuning-indicator"], []),       # Amber Trey's CWT: the hook cfg? cw_tune_view
    "cwp-beacon-sched": ([], ["cw-beacon-start-until"]),    # the clock set forward: cwp-beacon-clock
    "cwp-beacon-clock": (["cw-beacon-start-until"], []),
    "txp-data-mode": (["digi-tx-data-mode"], []),           # WeFax TX has no control on the radio (MANUAL)
    "txp-tune-key": (["ext-tune-key-action"], []),          # the hand mic's F1: the hook hkey F1|F2
    "txp-key-tx-actions": (["radio-core-key-tx-actions"], []),
    "txp-tune-refused": (["ext-tune-refused-on-air"], []),
    "txp-tune-restores": (["ext-tune-restores-state"], []),
    "txp-tune-stops": (["ext-tune-stops-on-change"], []),
    "txp-tune-settings": (["settings-txcal-external-tuner"], []),
    "txp-armed-ptt": (["sentry-armed-ptt"], []),
    "txp-xvtr-held": (["transverter-limit-held-in-tx"], []),
    "txp-mic-gain": (["tx-mic-gain-input"], []),
    "txp-shift-apps": (["tx-shift-apps-on-txfreq"], []),
    "txp-xvtr-ranges": (["tx-ranges-transverter-if"], []),
    "txp-shift-winlink": (["tx-shift-winlink-refused"], []),
    "txp-moni-ear": (["tx-moni-level"], []),
    "txp-battery-5w": (["tx-power-battery-5w"], []),
    "txp-poweroff-not-tx": (["poweroff-not-on-air"], []),
    "txp-patched": (["settings-txcal-output-codec-gain", "tx-patched-base-levels", "tx-patched-base-processing"], []),
    "txp-gcfix5": (["settings-txcal-iq-balance", "tx-iq-balance", "tx-x6100-gcfix5-pause-hold"], []),
    "txp-tx-ranges": (["settings-txcal-tx-ranges", "tx-ranges-choice"], []),
    "txp-refuse-oob": ([], ["tx-refuse-apps-cw-tuners"]),   # the radio's tuner, the SWR scan, the USB paddle and
    "txp-refuse-oob-owner": (["tx-refuse-apps-cw-tuners"], []),   # Field Ops' beacon: the owner's (this one)
    "txp-refuse-rx-only": (["tx-refuse-receive-only"], []),
    "txp-shift-setting": (["tx-shift-setting", "tx-shift-vfo-b-rules"], []),
    "txp-split-ptt": (["tx-x6200-ptt-split-txfreq"], []),
    "txp-split-cw": ([], ["tx-x6200-split-cw-on-listen-vfo"]),     # the base's own keying and the tuner: the owner's
    "txp-split-cw-hands": (["tx-x6200-split-cw-on-listen-vfo"], []),
    "corep-cb-c": (["radio-core-band-cb-c"], []),
    "corep-lock-band-mode": (["radio-core-freq-lock-per-band-mode"], []),
}

# (name, fn(o, s, l), est s, what): each way, "name x6100>x6200" and "name x6200>x6100"
PAIRS = [
    ("cwp-alc-grey", t_alc_grey, 120, "CW and USB from the classic screen at 0.1 W, the TX panel and the S-meter box: "
     "the ALC label grey in CW only (its colour against PWR's), 't' carries ALC"),
    ("cwp-own-carrier", t_own_carrier, 120, "the sender's own CW/CW-R carrier on its VFO line (its screen's column "
     "against a station on the dial)"),
    ("cwp-dec-snr", t_dec_snr, 240, "Dec SNR 5 copies, 30 misses an over the decoder has under 30 (the listener's ATT "
     "on, its RF gain stepped down)"),
    ("cwp-key-train", t_key_train, 300, "KEY Train in key modes 0/1/2 (sidetone only, nothing heard), the split TX VFO's CW "
     "(PTT refused), TUNE's own power, not held in USB; off: decoded"),
    ("cwp-tuner-looks", t_tuner_looks, 420, "the tuning bars 30 Hz off in the found theme (CW, CW-R), VISION and Amber "
     "Trey, on the spectrum and in the strip: the side and the offset's colour"),
    ("cwp-beacon-sched", t_beacon_sched, 600, "MSG > CW's beacon: off sends once, Start's 5-minute steps, Until's "
     "kinds, 2 sends, a start time (AT hh:mm), one gone by, Until a time, an end before the start"),
    ("cwp-beacon-clock", lambda o, s, l: t_beacon_sched(o, s, l, clock=True), 400, "the beacon's start and end with the "
     "clock set forward while it waits (the owner's owner_ok_clock)"),
    ("txp-data-mode", t_data_mode, 300, "SSTV on 7.171 LSB and 14.230 USB (0.5 W), RTTY's macro on 7.080 LSB, FT8's "
     "CQ: on the air in LSB-D/USB-D, back after; the meter near 0.5 W"),
    ("txp-tune-key", t_tune_key, 180, "TUNE ext. tuner on FST's long press (classic screen, FT8 open) and the hand "
     "mic's F1: on, said, heard; again: off"),
    ("txp-key-tx-actions", t_key_tx_actions, 200, "FST's long press as the tuner's tune (the owner's owner_ok_atu_tune) "
     "and as TUNE ext. tuner: on the air, heard, off"),
    ("txp-tune-refused", t_tune_refused, 240, "TUNE refused on the air (TCI, PTT), an FT8 slot under a TUNE not sent, "
     "refused in Pat's ARDOP session"),
    ("txp-tune-restores", t_tune_restores, 150, "after TUNE in split and in FT8: everything, the settings database and "
     "the app's offset as before; no TX level line"),
    ("txp-tune-stops", t_tune_stops, 200, "TUNE stopped by a frequency, band, mode, VFO, split or TX shift change, "
     "saying why"),
    ("txp-tune-settings", t_tune_settings, 150, "TUNE power 0.1 W and its limit 5 s and 8 s read back, said, kept; PWR "
     "1 W does not move TUNE's level"),
    ("txp-armed-ptt", t_armed_ptt, 100, "the Sentry's A armed with the SDR on the speaker: KEY and MSG nothing, PTT on "
     "the air with the base out of play mode, back after (the X6100's over against its own 0.1 W TUNE)"),
    ("txp-xvtr-held", t_xvtr_held, 300, "a 0.1 W transverter limit at PWR 1 W: a TCI tone with a QSY, TCI CW, TUNE and "
     "FT8's CQ no louder than 0.1 W on the IF"),
    ("txp-mic-gain", t_mic_gain, 200, "the built-in mic at gain 10 and 40 (the other radio's speaker into it), Input "
     "Hand and Auto: the capture's level follows"),
    ("txp-shift-apps", t_shift_apps, 240, "20 m's +6 kHz TX shift: FT8's CQ, a TCI tone and a voice message out on the "
     "TX frequency, the dial back after each"),
    ("txp-xvtr-ranges", t_xvtr_ranges, 120, "South Korea through a 2 m transverter: 145.800 refused (PTT, TUNE), 145.000 "
     "sent at 0.1 W and heard on its IF"),
    ("txp-shift-winlink", t_shift_winlink, 300, "Pat's ARDOP call refused with a TX shift, split, RIT and XIT: nothing "
     "keyed, the Winlink page saying why"),
]

# (name, fn(o, n), est s, role ({n} the radio, {o} the other), what): one test per radio, "name x6100", "name x6200"
EACH = [
    ("txp-moni-ear", t_moni_ear, 300, "{n} TX 0.1 W (the owner speaking), {o} RX", "Moni 30 plays the owner's voice on "
     "the speaker, Moni 0 not (the owner's ear); the state's moni follows"),
    ("txp-battery-5w", t_battery_5w, 600, "{n} RX (nothing keyed; the owner pulls its supply)", "on battery PWR stops at "
     "5 W (set, TCI drive), said; the supply back: 5 W kept, 8 W taken"),
    ("txp-poweroff-not-tx", t_poweroff_not_tx, 600, "{n} RX (nothing keyed; the owner switches it off and on)",
     "POWER held switches it off with no TX said on the way: no 'tx 1', no state tx 1, no TCI trx:0,true;"),
]

# (name, fn(o), est s, role, what)
SINGLES = [
    ("txp-patched x6100", t_patched_x6100, 600, "X6100 TX (0.1 W, then 1 W), X6200 RX", "the patched base's codec and "
     "band output gain, makeup, TX filter, CESSB, FM emphasis over the cable (needs that base)"),
    ("txp-gcfix5 x6100", t_gcfix5_x6100, 300, "X6100 TX (0.1 W and 1 W), X6200 RX", "gcfix5's IQ balance per band and "
     "its image, the drive held through pauses (needs that base)"),
    ("txp-tx-ranges", t_tx_ranges, 300, "both RX (nothing keyed; each GUI restarted twice, planned)", "TX PROTECTION: the "
     "own list through the web, tx_use for every choice and the switch, Read again, kept over a restart, a bad value "
     "gives Ham bands"),
    ("txp-refuse-oob", lambda o: t_refuse_oob(o), 300, "both RX (every way refused on 27.185, nothing keyed)", "27.185: "
     "PTT, CW, TUNE, TCI CW, cwsend, MSG > CW, the CW Keyboard, MSG > Voice, FT8 refused on each radio"),
    ("txp-refuse-oob-owner", lambda o: t_refuse_oob(o, owner=True), 900, "both RX (every way refused on 27.185; the "
     "owner's paddle and Field Ops)", "27.185 with the owner: also the tuner's tune, the SWR scan, the USB paddle and "
     "Field Ops' test beacon refused"),
    ("txp-refuse-rx-only", t_refuse_rx_only, 300, "both RX (every way refused, nothing keyed)", "the X6200 on 100 and "
     "118 MHz, in split with B there, the X6100 over 55 MHz: every way to the air refused as receive only"),
    ("txp-shift-setting", t_shift_setting, 240, "both RX", "10 m's -100 kHz shift from the web: split, B in A's mode, "
     "'-100k'; B follows the knob, CAT, TCI, band keys; CAT on B (REV) moves A; A=B goes back; split off pauses; 0 "
     "ends it"),
    ("txp-split-ptt x6200", t_split_ptt, 150, "X6200 TX, X6100 RX", "the X6200's split TX on B in A's mode, the knob "
     "under it moving A, B moved under it moving the TX, back on A; nothing on A"),
    ("txp-split-cw x6200", lambda o: t_split_cw(o), 240, "X6200 TX, X6100 RX", "the X6200 in split: TCI CW, cwsend, "
     "MSG > CW and the CW Keyboard keyed on A (decoded there); the TX panel says A"),
    ("txp-split-cw-hands x6200", lambda o: t_split_cw(o, hands=True), 900, "X6200 TX (the owner's paddle, hand mic, "
     "its tuner), X6100 RX", "the X6200 in split with the owner: the paddle, the hand mic and the tuner on A too"),
    ("corep-cb-c", t_cb_c, 90, "both RX", "CB C 26.965-27.405 on the web; its channels 40 and 1 take its saved AM and "
     "PRE; its PRE kept on its own"),
    ("corep-lock-band-mode", t_lock_band_mode, 150, "both RX (each GUI restarted, planned)", "the lock per band and mode: "
     "off in CW, back in USB, said; kept over a restart"),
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
