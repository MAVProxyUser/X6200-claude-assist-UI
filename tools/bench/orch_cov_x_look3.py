"""The look group's third wave (2026-11-28): features.json's lookfeel, display and settings-display features that no
orc test covered (their results came from the 1:1 suite's core, look and cover_a batches, which the orc does not run)
or covered only in part. Each test here confirms the whole feature as its how_to_confirm, the GUI's code and
docs/MANUAL.md say it.

Judged from the radios' own state (the remote's state line, cfg?, focus?, fkeys?, its messages), the web
configurator's Display page, the GUI's configurator socket (radio_get, read with no remote client), params.db read
only, files over SSH, and pictures of the screen: each pair of pictures counted against the Sentry's gold on black
(suite.palette), compared on the GUI's still parts only (two pictures a second apart on each radio: what moves by
itself, the waterfall, the meters, the clock, is left out, and the status row with the model, the battery and the
clock is masked), and their words' heights read by tesseract compared word for word.

Every look setting a test changes (the theme, the font, Decoder text, FT8/FT4 info, the screensaver and Screen off,
a row aligned by suite.py align) is put back in a finally, even on a fail; a theme the remote cannot put back is
written while that radio's GUI is stopped (orch_cov_apps.gui_restart: stop, write, start in one SSH command). The
screensaver tests close the bench's link to the radio while the saver must come (a remote client is a viewer and
keeps it away), said on the console as planned; their keys and knob turns are written into the radio's own input
devices then (the test's own claim of control). The POWER key and the hand mic's keys under the screensaver are the
owner's hands (H.owner_gate "hands"): POWER is never written by the bench (its hold switches the radio off). Tests
that transmit do it through the orc's own helpers at 0.1 W (FT8 through TCI) or the CW Trainer's 0 W sidetone (train),
their roles say so. Every test ends with both radios on the Sentry's page A (oa.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import colorsys
import contextlib
import glob
import json
import os
import re
import shlex
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets orch_cov_x_look3.H = sys.modules[__name__])

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(os.path.dirname(HERE))
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError)

STATUS_BOX = (0, 0, 800, 38)        # the status row: the model's name, the icons, the battery, the clock
POWER_BOX = (540, 0, 800, 64)       # the clock and the power row at the top right
CLOCK_BOX = (628, 0, 800, 38)       # the clock at the top right (orch_cov_look)
BTN_BOX = (0, 428, 800, 480)        # the five buttons at the foot of the screen
WF_BOX = (0, 175, 800, 400)         # the classic screen's spectrum and waterfall (3D by default)
FT8_LIST = (20, 195, 780, 412)      # the FT8 window's list under its waterfall (orch_cov_w_screens)
LIST_BOX = (380, 118, 795, 418)     # the FT8 list's right part: the distance, the country, the SNR (orch_cov_p_look)
OWN_MASK = (STATUS_BOX, POWER_BOX)  # each radio's own on every screen: its name, battery, clock, base's power row
TEXT_BOX = (0, 38, 800, 480)        # the words compared for their heights: all but the status row

STILL_OK = 0.03                 # a pair's still parts differing over this share: to look at (LOOK)
STILL_FAIL = 0.12               # ... over this: not alike (FAIL), unless the screen shows each radio's own content
STILL_LEVEL = 24                # a pixel still on a radio: its two pictures a second apart within this (any channel)
DIFF_LEVEL = 48                 # a still pixel different between the radios: by this at least (suite.DIFF_LEVEL)
HEIGHT_PX = 1.0                 # the words read on both: their heights' median difference at most this (px)
HEIGHT_SHARE = 0.8              # ... and this share of them within 2 px
HEIGHT_MISREAD = 2              # ... but this many may be off whatever their number: a word read on both by its text
                                # is now and then two different words (a decode, a grid, a signal's label: JTTY's 4
                                # words with one 28 vs 14 px failed on a median of 0.0, 12-04)
HEIGHT_OTHER = 1.5              # a pair this far apart (the taller over the shorter) is two words, or a word read
                                # with the line under it, not one size against another: set aside, unless they are
                                # most of the pairs (JS8's 'ISB' 30 vs 12.5, its grid 14 vs 28, 12-04)
GRADIENT_WARM = 0.85            # the classic waterfall's coloured pixels in the warm gradient, this share at least

# what each radio shows of its own on a screen (its networks, its devices, its versions, its receiver's aircraft):
# a still part differing there is said to look at, never failed
OWN_CONTENT = {103: "its own GPS (the Bluetooth GPS serves one radio)", 105: "its own recordings",
               108: "its own networks and their strengths", 113: "the spots as each radio's cluster session got them",
               125: "its own birdies", 127: "the scan's channels as each radio's receiver finds them",
               130: "its own aircraft (each radio's own receivers)", 134: "its own direction finder's data",
               135: "its own mailbox",
               # each radio's own reception in the app's waterfall and its decodes: a slow waterfall's rows and a
               # list stand still across the two pictures a second apart (FT8 7.5 %, PSK31 4.8 %, 12-04)
               101: "its own waterfall and decodes", 111: "its own waterfall and decodes",
               119: "its own bands' spot counts", 121: "its own waterfall and decodes",
               122: "its own waterfall and decodes", 123: "its own waterfall and decodes",
               201: "its own place in the directory (each radio's last list)",
               "Wireless": "its own networks", "Bluetooth": "its own devices", "TX Cal": "its own calibration",
               "Info": "its own versions, base and PA bias",
               "page C": "its own log of what it heard", "page D": "its own bands' activity",
               "page E": "its own decodes", "page F": "its own system (battery, versions)",
               "page G": "its own walkie channel (G tunes each radio to its own)", "page H": "its own aircraft"}

# where those screens show their own: masked, so their frames, titles, headings and keys are judged as any screen's
# (a share over STILL_OK left is still only to look at). Measured on 12-04's and 12-05's pairs (all 23 then to look at
# fell under 1 %; the 12-04 04:01 Settings pair with icon menus on one radio still over 4 %, as it should be).
# LEGEND_BOX: the Sentry's key line over the buttons, each model's own keys (the X6100's MFK, the X6200's rings)
LEGEND_BOX = (0, 400, 800, 426)
# AIRSPACE (page H, app 130): the radar, the aircraft, the target, the rates, the receivers' line
AIR_OWN = ((8, 50, 358, 400), (366, 75, 795, 380), (60, 30, 540, 48), LEGEND_BOX)
OWN_BOXES = {
    "page C": ((8, 75, 792, 355), (8, 358, 792, 398), LEGEND_BOX),       # its log and the line on the chosen row
    "page D": ((630, 75, 795, 335), (8, 362, 792, 380), LEGEND_BOX),     # NOW and RX columns, the RX/TX line
    "page E": (LEGEND_BOX,),
    "page F": ((8, 75, 305, 312), (315, 75, 792, 208), (315, 238, 792, 312), LEGEND_BOX),  # its list's place, figures
    "page G": ((0, 50, 52, 478), (55, 55, 182, 476), (184, 55, 356, 472), (358, 55, 532, 476), (624, 55, 795, 400)),
    "page H": AIR_OWN, 130: AIR_OWN,
    101: ((11, 125, 790, 418), (690, 66, 790, 92)),         # the waterfall, the TX marks and decodes, the TX offset
    105: ((10, 386, 790, 422),),                            # the recordings' line
    111: ((11, 150, 790, 225),),                            # the waterfall and the status line
    113: ((10, 120, 795, 420),),                            # the spots
    119: ((15, 175, 792, 378), (680, 122, 792, 156)),       # the bands' bars, counts and frame, the RBN state
    121: ((11, 128, 790, 162), (640, 455, 798, 478)),       # the waterfall, the decode's quality on F5
    122: ((11, 124, 795, 168),), 123: ((11, 124, 795, 167),),
    134: (LEGEND_BOX,),
    201: ((185, 125, 560, 155), (18, 240, 785, 390)),       # the list's place in the directory
    "Wireless": ((405, 160, 595, 342),),                    # its own Tailscale login (QR)
    "TX Cal": ((160, 120, 792, 422),), "Info": ((160, 120, 792, 422),)}   # each model's own rows

# pages A and B show each radio's own receiver: the boxes' lines under their titles (its name, span, signals), the
# spectrum and 3D panes, the legend that scrolls under them and the LISTEN key's receiver; masked, so their frame,
# titles and keys are what is compared (all of it judged showed 14-17 % differing, every bit of it reception, 12-04)
RX_OWN = ((8, 74, 792, 126), (8, 130, 792, 402), (0, 402, 800, 426), (480, 452, 632, 478))
PAGE_OWN = {"page A": RX_OWN, "page B": RX_OWN}
# the classic screen's own: its S-meter's needle and reading, its spectrum and waterfall (3D) with the knob lines over
# them; the buttons put on GEN's VOL 1:2 on both first (each kept the page it was left on: MFK 1:4 against 2:4, 12-04)
CLASSIC_OWN = ((365, 0, 628, 64), (0, 145, 800, 426))
# an app's window under the classic top bar: its S-meter (each radio's own signal: PSK31's needle and level 4-5 % of
# the still parts with nothing else apart, 12-04) and the DX lamp (its own cluster's spot)
APP_OWN = ((365, 0, 628, 64), (300, 30, 362, 64))

# files an app keeps its own place in, the X6100's made like the X6200's for the picture and put back after: Field
# Ops opens on the tile and programme each radio last chose (XOTA and LOG: 72.8 % differing, 12-04)
APP_STATE = {118: "/mnt/field/state"}

# lookfeel-screen-* : the app's action, the feature (suite.py t_screens: the remote's apps list, opened by 'open N')
SCREEN_FEATURES = {
    101: "lookfeel-screen-ft8", 103: "lookfeel-screen-gps", 104: "lookfeel-screen-settings",
    105: "lookfeel-screen-recorder", 108: "lookfeel-screen-wifi", 109: "lookfeel-screen-wefax",
    110: "lookfeel-screen-navtex", 111: "lookfeel-screen-js8", 112: "lookfeel-screen-sstv",
    113: "lookfeel-screen-cluster", 114: "lookfeel-screen-modes-menu", 115: "lookfeel-screen-cw-trainer",
    117: "lookfeel-screen-cw-keyboard", 118: "lookfeel-screen-field-ops", 119: "lookfeel-screen-bands",
    120: "lookfeel-screen-snake", 121: "lookfeel-screen-psk31", 122: "lookfeel-screen-olivia",
    123: "lookfeel-screen-jtty", 124: "lookfeel-screen-channels", 125: "lookfeel-screen-birdie-cal",
    126: "lookfeel-screen-propagation", 127: "lookfeel-screen-scanner", 128: "lookfeel-screen-rade",
    130: "lookfeel-screen-airspace", 132: "lookfeel-screen-time-signal", 133: "lookfeel-screen-on-the-air",
    134: "lookfeel-screen-direction-finder", 200: "lookfeel-screen-weather", 201: "lookfeel-screen-internet-radio",
    202: "lookfeel-screen-zello", 203: "lookfeel-screen-flights", 204: "lookfeel-screen-hf-air-band",
    205: "lookfeel-screen-cb", 206: "lookfeel-screen-svxconnect"}
NEVER_OPEN = {102, 116, 131, 129}   # SWR scan and WSPR go on the air by opening; the first-start guide; the Sentry
RADE = 128                          # opens only with Bluetooth headphones or a TCI client: TCI clients held for it
PAGES = "ABCDEFGH"


# ---- small helpers ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _ws():
    import orch_cov_w_screens as ws
    return ws


def _pl():
    import orch_cov_p_look as pl
    return pl


def _oc():
    import orch_cable as oc
    return oc


def _ca():
    import suite_cover_a as ca
    return ca


def _bi():
    import orch_cov_w_btinput as bi
    return bi


def _sql(r, q):
    """A read of the radio's params.db (sqlite3 -readonly)"""
    return oa.ssh(r, "sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db " + shlex.quote(q) + "; true", 20).strip()


def _row(r, name):
    """params.db's row for name: its value, None when there is none (the setting at its default)"""
    v = _sql(r, f"select count(*) || '|' || coalesce(max(val), '') from params where name='{name}'")
    n, _, val = v.partition("|")
    return val if n.strip() == "1" else None


def _slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(s)).strip("_")[:40]


def _keep_shot(o, label, paths):
    with o.st.lock:
        if o.st.cur is not None:
            o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": label, "paths": paths})


def _banner_text(o):
    with o.st.lock:
        if o.st.cur is not None:
            t = o.st.tests[o.st.cur]
            return f"banner BENCH {t['name'].upper()} ({t['role'].upper()})"[:100]
    return "banner"


def _banner_off(o):
    for r in o.r.values():
        try:
            r.send("banner")
        except OSError:
            pass
    time.sleep(0.4)


def _banner_on(o):
    for r in o.r.values():
        try:
            r.send(_banner_text(o))
        except OSError:
            pass


def _gui_pid(r):
    return oa.ssh(r, "pidof x6100_gui x6200_gui 2>/dev/null; true").strip()


def _src_default_str(path, name):
    """A string setting's default in the GUI's source for these radios (the first, non-GSOC '.NAME = { .x = "..."')"""
    try:
        text = open(os.path.join(TOP, path)).read()
    except OSError:
        return None
    m = re.search(r"\." + re.escape(name) + r"\s*=\s*\{\s*\.x\s*=\s*\"([^\"]*)\"", text)
    return m.group(1) if m else None


# ---- pictures: the palette, the still parts, the words' heights ----

def _px(path):
    import numpy as np
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.int16)


def _still_diff(o, label, a1, a2, b1, b2, own=()):
    """How much of the GUI's still parts differ between the two radios: the pixels still on both (each radio's two
    pictures a second apart within STILL_LEVEL) and lit on one at least, the status row and own boxes masked; the
    share of them DIFF_LEVEL apart between the radios' first pictures, and how many were compared. The differing
    pixels drawn red over the first radio's picture into the run's folder (look3_<label>_still.png)"""
    import numpy as np
    from PIL import Image
    A1, A2, B1, B2 = (_px(p) for p in (a1, a2, b1, b2))
    if not (A1.shape == A2.shape == B1.shape == B2.shape):
        return None, 0
    still = (np.abs(A1 - A2).max(axis=2) < STILL_LEVEL) & (np.abs(B1 - B2).max(axis=2) < STILL_LEVEL)
    m = still & ((A1.max(axis=2) > 60) | (B1.max(axis=2) > 60))
    for x0, y0, x1, y1 in tuple(OWN_MASK) + tuple(own):
        m[y0:y1, x0:x1] = False
    n = int(m.sum())
    if not n:
        return 0.0, 0
    d = (np.abs(A1 - B1).max(axis=2) >= DIFF_LEVEL) & m
    try:
        out = A1.copy()
        out[d] = (255, 0, 0)
        Image.fromarray(out.clip(0, 255).astype("uint8")).save(
            os.path.join(_oc().run_dir(o), f"look3_{_slug(label)}_still.png"))
    except (OSError, ValueError):
        pass
    return float(d.sum()) / n, n


def _words(path, box=TEXT_BOX, scale=2):
    """tesseract's words of 3 letters or digits at least in box: [(squashed text, height px)]"""
    if not path or not os.path.exists(oa.TESSERACT):
        return []
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L").crop(box)
    big = ImageOps.invert(im.resize((im.width * scale, im.height * scale), Image.LANCZOS))
    tmp = f"{path}.look3words.png"
    big.save(tmp)
    try:
        out = subprocess.run([oa.TESSERACT, tmp, "-", "--psm", "11", "tsv"], capture_output=True, text=True,
                             timeout=90).stdout
    except subprocess.SubprocessError:
        out = ""
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    words = []
    for ln in out.splitlines()[1:]:
        p = ln.split("\t")
        if len(p) >= 12 and p[9].isdigit():
            w = oa.squash(p[11])
            if len(w) >= 3:
                words.append((w, int(p[9]) / float(scale)))
    return words


def _heights_alike(pa, pb, box=TEXT_BOX):
    """The words read on both pictures, matched by their text, their heights compared: (alike: True/False, None when
    fewer than three words were read on both; what was found)"""
    wa, wb = _words(pa, box), _words(pb, box)
    left = {}
    for w, h in wb:
        left.setdefault(w, []).append(h)
    pairs = []
    for w, h in wa:
        if left.get(w):
            pairs.append((w, h, left[w].pop(0)))
    if len(pairs) < 3:
        return None, {"matched": len(pairs), "read": (len(wa), len(wb))}
    other = [x for x in pairs if max(x[1], x[2]) >= HEIGHT_OTHER * max(min(x[1], x[2]), 1.0)]
    if len(other) * 2 > len(pairs):
        return False, {"matched": len(pairs), "far_apart": [(w, round(a, 1), round(b, 1)) for w, a, b in other[:4]]}
    aside = [(w, round(a, 1), round(b, 1)) for w, a, b in other]
    pairs = [x for x in pairs if x not in other]
    ds = sorted(abs(a - b) for _, a, b in pairs)
    med = ds[len(ds) // 2]
    far = sum(1 for d in ds if d > 2.0)
    near = 1.0 - far / float(len(ds))
    info = {"matched": len(pairs), "median_px": round(med, 2), "within_2px": round(near, 2),
            "worst": [(w, round(a, 1), round(b, 1)) for w, a, b in sorted(pairs, key=lambda x: -abs(x[1] - x[2]))[:3]]}
    if aside:
        info["set_aside"] = aside[:4]
    return med <= HEIGHT_PX and (near >= HEIGHT_SHARE or far <= HEIGHT_MISREAD), info


def _hues(path, box):
    """Of box's coloured pixels (saturation 0.25 and value 0.25 at least: the 3D view's near-black blue-grey tint,
    22,27,35, is no colour): the share in the Sentry's warm gradient (hues 0-65 and 345-360 degrees, suite.palette's
    warm) and the share of cyan, blue or purple; and how many there were"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box).resize(((box[2] - box[0]) // 2, (box[3] - box[1]) // 2))
    col = warm = off = 0
    for r, g, b in im.getdata():
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < 0.25 or v < 0.25:
            continue
        col += 1
        deg = h * 360
        if deg <= 65 or deg >= 345:
            warm += 1
        elif not 90 <= deg <= 150:
            off += 1
    return (warm / float(col) if col else None), (off / float(col) if col else None), col


def _pictures_both(o, label):
    """Both radios' screens now, twice a second apart, the bench's banner off meanwhile: ({name: first}, {name:
    second})"""
    rs = list(o.r.values())
    _banner_off(o)
    try:
        p1 = bench.screenshots_both(rs, f"look3 {label} 1")
        time.sleep(1.0)
        p2 = bench.screenshots_both(rs, f"look3 {label} 2")
    finally:
        _banner_on(o)
    if not all(p1.get(n) and p2.get(n) for n in o.r):
        raise Refused(f"{label}: a picture missing ({p1}, {p2})")
    return p1, p2


def _app_state_like(o, path):
    """The X6100's app state file made like the X6200's for the picture (the app closed on both): what it had (its
    text, None when it had none) for _app_state_back"""
    src, dst = o.r[H.B], o.r[H.A]
    q = shlex.quote(path)
    was = bench.ssh(dst.host, f"[ -f {q} ] && cat {q} || echo __none__", timeout=15)
    now = bench.ssh(src.host, f"[ -f {q} ] && cat {q} || echo __none__", timeout=15)
    if now.strip() != "__none__" and now != was:
        bench.ssh(dst.host, f"mkdir -p $(dirname {q}) && cat > {q}.look3 && mv {q}.look3 {q}", timeout=15,
                  input=now)
        o.st.ev(f"{H.A}: {path} made like {H.B}'s for the picture ({' '.join(now.split())})", "conf")
    return None if was.strip() == "__none__" else was


def _app_state_back(o, path, was):
    """The X6100's own app state file back (the app closed: it writes the file as it closes)"""
    dst = o.r[H.A]
    q = shlex.quote(path)
    try:
        bench.ssh(dst.host, f"cat > {q}.look3 && mv {q}.look3 {q}", timeout=15, input=was)
    except CATCH as e:
        o.st.ev(f"{H.A}: its own {path} NOT put back: {e} (it had: {' '.join(was.split())})", "bad")


def _judge_pair(o, label, own=(), own_why=None, heights=True):
    """Both radios' pictures of the screen now judged: the Sentry's palette on each (cyan, blue, purple under
    OFF_PALETTE_FLAG %), the still parts alike (STILL_OK, STILL_FAIL; a screen of each radio's own content: over
    STILL_OK only to look at), the words' heights alike. (bad [words], look [words], info)"""
    import suite
    p1, p2 = _pictures_both(o, label)
    _keep_shot(o, label, p1)
    pal = {n: suite.palette(p1[n]) for n in o.r}
    off = {n: v["off"] for n, v in pal.items()}
    still, npx = _still_diff(o, label, p1[H.A], p2[H.A], p1[H.B], p2[H.B], own)
    whole = suite.picture_diff([p1[H.A], p1[H.B]])
    info = {"off_pct": off, "warm_dark_pct": {n: round(v["warm"] + v["dark"], 1) for n, v in pal.items()},
            "still_differs": None if still is None else round(still, 4), "still_px": npx,
            "whole_differs": None if whole is None else round(whole, 3),
            "pictures": {n: os.path.basename(p) for n, p in p1.items()}}
    bad, look = [], []
    old = [n for n, v in off.items() if v >= suite.OFF_PALETTE_FLAG]
    if old:
        bad.append(f"{label}: {old} cyan/blue/purple {off} %")
    if still is None:
        bad.append(f"{label}: the pictures' sizes differ")
    elif still > STILL_FAIL and not own_why:
        bad.append(f"{label}: {still:.1%} of the still GUI differs between the radios")
    elif still > STILL_OK:
        look.append(f"{label}: {still:.1%} of the still GUI differs" + (f" ({own_why})" if own_why else ""))
    if heights:
        same, hinfo = _heights_alike(p1[H.A], p1[H.B])
        info["heights"] = hinfo
        if same is False:
            bad.append(f"{label}: the text sizes differ ({hinfo})")
    return bad, look, info


# ---- the radio alone (no remote client: the screensaver) and its own input devices ----

KEYPAD_DEV = "/dev/input/event0"    # the front keys on both radios (board.h BOARD_DEV_KEYPAD)
KEY_GEN = 0x2c0                     # BTN_TRIGGER_HAPPY1: GEN on both (front_keys.c)
KEY_MODE_CW = 0x2ca                 # BTN_TRIGGER_HAPPY11: the top side's CW mode key on both
EV_KEY = 1


def _tap(r, code, dev=KEYPAD_DEV, gap_us=80000):
    """A front key pressed and let go (gap_us apart), written into the keypad's own device as its driver reports
    it. Never KEY_POWER (its hold switches the radio off): that is the owner's"""
    if code == 116:
        raise ValueError("POWER is never written by the bench")
    oa.ssh(r, _bi()._inject_sh(dev, [[(EV_KEY, code, 1)], [(EV_KEY, code, 0)]], gap_us), 20)


def _radio(r):
    """What the radio is on, from the GUI's configurator socket (radio_get, no remote client needed): {hz, mode}"""
    d = _ca().cfg(r.host, {"cmd": "radio_get"})
    return {"hz": int(d.get("hz") or 0), "mode": str(d.get("mode") or "")}


def _rained(h, mask, pre):
    k = _ws()._rain_kept(h, mask, pre)
    return k is not None and k < 0.35


def _woke(h, mask, pre):
    k = _ws()._rain_kept(h, mask, pre)
    return k is not None and k >= 0.6


def _wait_for(cond, secs, every=2.0):
    """Seconds until cond() held, None when it did not within secs"""
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            if cond():
                return round(time.time() - t0)
        except CATCH:
            pass
        time.sleep(every)
    return None


def _dark(h):
    return _ca().light(h)[1] == 1


# =====================================================================================================================
# look3-settings-alike: lookfeel-settings-alike
# =====================================================================================================================

ALIGN_PROBE = "knob_info"           # a look row the test sets apart on the X6100 for align to copy (cfg, at once)


def _settings_diff(o):
    """The two radios' look-and-behaviour rows (params outside suite.OWN, each mode's filter edges) that differ:
    [(name, X6100's, X6200's)]"""
    import suite
    hs = _pl()._Hosts(o)
    pa, pb = suite.params(hs, H.A), suite.params(hs, H.B)
    d = [(k, pa.get(k, "(default)"), pb.get(k, "(default)")) for k in sorted(set(pa) | set(pb))
         if pa.get(k) != pb.get(k) and not suite.OWN.search(k)]
    ma, mb = suite.mode_params(hs, H.A), suite.mode_params(hs, H.B)
    d += [(k, ma.get(k, "(default)"), mb.get(k, "(default)")) for k in sorted(set(ma) | set(mb))
          if ma.get(k) != mb.get(k)]
    return d


@contextlib.contextmanager
def _planned_gui(o, n, why):
    """n's GUI restarted by a tool of the bench's own (suite.py align): the silence planned, its session connected
    again after, on the other's dial; a GUI left stopped by it started"""
    r = o.r[n]
    o.st.ev(f"{n}: its GUI restarts ({why}, planned)", "radio")
    o.planned[n] = f"planned: {why}"
    o.changing += 1
    try:
        yield
        time.sleep(8)
    finally:
        try:
            if not _gui_pid(r):
                oa.ssh(r, "/etc/init.d/S95gui start >/dev/null 2>&1; true", 60)
                time.sleep(8)
            _oc()._reconnect(o, n, why)
            r.take_control()
            other = o.r[_other(n)]
            bench.ensure(r, {"freq": int(other.state.get("freq", 0)), "mode": int(other.state.get("mode", 0))})
        finally:
            o.changing -= 1
            o.planned.pop(n, None)


def _align(o, src, dst, undo=None):
    """suite.py align src dst (its own code: dst's rows written while its GUI is stopped), the undo file it wrote"""
    import suite
    t0 = time.time()
    with _planned_gui(o, dst, f"suite.py align {src} {dst}" + (" --undo" if undo else "")):
        suite.align([H.A, H.B], src, dst, undo=undo)
    if undo:
        return undo
    got = [p for p in glob.glob(os.path.join(bench.STATE, "runs", "*align*", f"align_{dst}_undo.json"))
           if os.path.getmtime(p) >= t0 - 2]
    if not got:
        raise Refused(f"suite.py align {src} {dst} left no undo file")
    return max(got, key=os.path.getmtime)


def t_settings_alike(o):
    """The two radios' look-and-behaviour settings as suite.py's core same-settings reads them: every params row
    outside suite.OWN (what is each radio's own: its dial, levels, calibration, identity) and each mode's filter edges
    (mode_params) the same on both (the list into the run's folder, look3_settings_diff.json: empty). Then suite.py
    align itself: the X6100's Knob info set the other way (cfg), the diff names it; align X6200 X6100 (the X6100's
    GUI stopped, its rows written, started: a planned restart) makes the two alike and writes its undo file, which
    holds the row; align --undo puts the X6100's value of before the align back (the diff names it again); the Knob
    info put back by cfg, the diff as at the start. The X6100's time zone file as found (align copies it, its undo
    does not)"""
    res = {}
    A_ = o.r[H.A]
    tz0 = oa.ssh(A_, "cat /mnt/tz.conf 2>/dev/null; true").strip()
    v0, row0 = None, _row(A_, ALIGN_PROBE)
    bad = []
    aligned = None                      # align's undo file while its undo has not run
    try:
        with o.step("both radios' look-and-behaviour rows and the filter edges: the same") as s:
            d0 = _settings_diff(o)
            res["diff"] = [{"name": k, H.A: a, H.B: b} for k, a, b in d0]
            with open(os.path.join(_oc().run_dir(o), "look3_settings_diff.json"), "w") as f:
                json.dump(res["diff"], f, indent=1)
            # recorded, not judged: each radio keeps its owner's own choices until an align (the X6100's icon menus,
            # its ADS-B range: 16 differed on 12-04, and the test called it a fault); align and its undo are judged
            # against this list below
            s.confirm(f"{len(d0)} differ (look3_settings_diff.json): " +
                      ", ".join(f"{k}={a}/{b}" for k, a, b in d0[:8]))
        with o.step(f"{H.A}: {ALIGN_PROBE} set the other way: the diff names it") as s:
            v0 = str(oa.cfg(A_, ALIGN_PROBE))
            v1 = "0" if v0 == "1" else "1"
            bench.cfg_set(A_, ALIGN_PROBE, v1)
            time.sleep(bench.DB_SETTLE_S)
            d1 = {k for k, _, _ in _settings_diff(o)}
            if ALIGN_PROBE not in d1:
                raise Refused(f"{H.A}: {ALIGN_PROBE} {v1} written, the diff does not name it ({sorted(d1)[:8]})")
            s.confirm(f"{ALIGN_PROBE} {v0} -> {v1}: in the diff")
        with o.step(f"suite.py align {H.B} {H.A}: the two alike, its undo file holds {ALIGN_PROBE}") as s:
            undo = _align(o, H.B, H.A)
            aligned = undo
            rows = json.load(open(undo))
            res["undo"] = {"file": undo, "rows": len(rows)}
            mine = [x for x in rows if x.get("name") == ALIGN_PROBE]
            d2 = _settings_diff(o)
            res["after_align"] = [k for k, _, _ in d2]
            if d2:
                raise Refused(f"after align {len(d2)} still differ: {[k for k, _, _ in d2][:8]}")
            if not mine or str(mine[0].get("to")) != v1:
                raise Refused(f"the undo file's {ALIGN_PROBE}: {mine} ({v1} to put back wanted)")
            if str(oa.cfg(A_, ALIGN_PROBE)) != str(oa.cfg(o.r[H.B], ALIGN_PROBE)):
                raise Refused(f"{ALIGN_PROBE} reads {oa.cfg(A_, ALIGN_PROBE)} / {oa.cfg(o.r[H.B], ALIGN_PROBE)} after "
                              f"align")
            s.confirm(f"alike; undo {os.path.basename(undo)} with {len(rows)} rows")
        with o.step(f"suite.py align --undo: {H.A}'s {ALIGN_PROBE} {v1} back, the diff names it again") as s:
            _align(o, H.B, H.A, undo=undo)
            aligned = None
            got = str(oa.cfg(A_, ALIGN_PROBE))
            d3 = {k for k, _, _ in _settings_diff(o)}
            res["after_undo"] = sorted(d3)
            if got != v1 or ALIGN_PROBE not in d3:
                raise Refused(f"after the undo {ALIGN_PROBE} reads {got} ({v1} wanted), the diff {sorted(d3)[:8]}")
            # the X6100's own settings all back: the differences of the start, and the probe's
            want = {k for k, _, _ in d0} | {ALIGN_PROBE}
            if d3 != want:
                raise Refused(f"after the undo the differences are not those of the start: "
                              f"{sorted(d3 - want)[:8]} new, {sorted(want - d3)[:8]} gone")
            s.confirm(f"{ALIGN_PROBE} {got}, in the diff again")
    except CATCH as e:
        bad.append(str(e))
    finally:
        if aligned:                     # aligned and not undone (a step failed between): the X6100's own settings back
            try:
                _align(o, H.B, H.A, undo=aligned)
            except CATCH as e:
                bad.append(f"{H.A}: align's undo not run after a failed step ({aligned}): {e}")
        try:
            if v0 is not None and str(oa.cfg(A_, ALIGN_PROBE)) != v0:
                bench.cfg_set(A_, ALIGN_PROBE, v0)
                time.sleep(bench.DB_SETTLE_S)
            if v0 is not None and row0 is None and _row(A_, ALIGN_PROBE) is not None:
                # no row as found (the default's): the one cfg wrote taken away again, live (the GUI writes only what
                # changes: bench.db_put_back's way)
                oa.ssh(A_, f"sqlite3 -cmd '.timeout 3000' /mnt/params.db \"delete from params where "
                           f"name='{ALIGN_PROBE}'\"")
        except CATCH as e:
            bad.append(f"{H.A}: {ALIGN_PROBE} not put back to {v0}: {e}")
        try:
            tz1 = oa.ssh(A_, "cat /mnt/tz.conf 2>/dev/null; true").strip()
            if tz1 != tz0:
                q = tz0.replace("'", "")
                oa.gui_restart(o, H.A, "its time zone file put back after align",
                               f"printf '%s\\n' '{q}' > /mnt/tz.conf" if q else "rm -f /mnt/tz.conf")
        except CATCH as e:
            bad.append(f"{H.A}: its tz.conf not put back: {e}")
        try:
            res["at_end"] = [k for k, _, _ in _settings_diff(o)]
            start = {x["name"] for x in res.get("diff", [])}
            if set(res["at_end"]) != start:
                bad.append(f"the diff at the end {res['at_end'][:8]} is not the one found {sorted(start)[:8]}")
        except CATCH as e:
            bad.append(f"the diff not read at the end: {e}")
        oa.home_both(o)
    if bad:
        return False, "; ".join(bad), res
    return True, (f"the same look-and-behaviour settings on both; suite.py align made a difference alike and its "
                  f"undo file put it back: {res.get('undo')}"), res


# =====================================================================================================================
# look3-tz-alike: lookfeel-time-zone-alike
# =====================================================================================================================

TZ_SH = ("[ -s /mnt/tz.conf ] && echo have=1; echo sum=$(head -1 /mnt/tz.conf 2>/dev/null | md5sum | cut -c1-12); "
         "TZ=\"$(head -1 /mnt/tz.conf 2>/dev/null || echo UTC0)\" date '+local=%s %z %H %M'")


def _tz(r):
    t0 = time.time()
    out = oa.ssh(r, TZ_SH)
    t = (t0 + time.time()) / 2
    kv = dict(x.split("=", 1) for x in out.split() if "=" in x)
    tail = out.split("local=", 1)[1].split()
    return {"have": kv.get("have") == "1", "sum": kv.get("sum"), "skew": int(tail[0]) - t, "off": tail[1],
            "hh": int(tail[2]), "mm": int(tail[3])}


def _clock_read(path):
    """The top right clock as read (both of oa.ocr's passes): (hours, minutes or None), None when no hour was read.
    The pixel font's minute digits misread ('13:50' beside '13:58', 2026-11-27): minutes only when every reading of
    them agrees"""
    t = oa.ocr(path, box=CLOCK_BOX, psm=7, scale=4).upper()
    found = re.findall(r"\b(\d{1,2})\s?[:.]\s?(\d{2})?", t)
    if not found:
        return None, t
    hours = [int(h) for h, _ in found]
    hh = max(set(hours), key=hours.count)
    if re.search(r"\bP\s?M\b", t) and hh < 12:
        hh += 12
    elif re.search(r"\bA\s?M\b", t) and hh == 12:
        hh = 0
    mins = {int(m) for _, m in found if m}
    return (hh, mins.pop() if len(mins) == 1 else None), t


def t_tz_alike(o):
    """Both radios' local time the same: /mnt/tz.conf on both, the same (its first line's sum; suite.py align copies
    it), the same UTC offset now, the local clocks within 60 s of each other; on the classic screen both title clocks
    read at the same moment: the same hour (and minute where both read it, within one), each its own radio's local
    hour (TZ from tz.conf); back on A"""
    res = {}
    try:
        with o.step("tz.conf, the UTC offset and the local clocks of both") as s:
            g = {n: _tz(r) for n, r in _both(o)}
            res["tz"] = {n: {k: (round(v) if k == "skew" else v) for k, v in x.items()} for n, x in g.items()}
            a, b = g[H.A], g[H.B]
            if not a["have"] or not b["have"]:
                raise Refused(f"/mnt/tz.conf missing on {[n for n, x in g.items() if not x['have']]}: the clock in UTC")
            if a["sum"] != b["sum"] or a["off"] != b["off"]:
                raise Refused(f"the time zones differ: tz.conf {a['sum']}/{b['sum']}, offset {a['off']}/{b['off']}")
            skew = abs(a["skew"] - b["skew"])
            if skew > 60:
                raise Refused(f"the local clocks {skew:.0f} s apart (60 at most)")
            s.confirm(f"tz.conf the same ({a['sum']}), offset {a['off']}, the clocks {skew:.0f} s apart")
        with o.step("the classic screen on both: the title clocks read together: the same, each its own local") as s:
            _pl()._classic_both(o)
            _banner_off(o)
            try:
                paths = bench.screenshots_both(list(o.r.values()), "look3 tz clocks")
                now = {n: _tz(r) for n, r in _both(o)}
            finally:
                _banner_on(o)
            _keep_shot(o, "title clocks", paths)
            read = {n: _clock_read(paths.get(n)) for n in o.r}
            res["clocks"] = {n: {"read": v[0], "text": " ".join(v[1].split())[:24], "local": (now[n]["hh"],
                                                                                              now[n]["mm"])}
                             for n, v in read.items()}
            for n, (hm, txt) in read.items():
                if hm is None:
                    raise Refused(f"{n}: no clock read at the top right ({' '.join(txt.split())[:30]!r})")
                loc = now[n]
                if hm[0] != loc["hh"] and not (loc["mm"] == 0 and hm[0] == (loc["hh"] - 1) % 24):
                    raise Refused(f"{n}: the clock reads {hm[0]} h, its local time is {loc['hh']}:{loc['mm']:02d}")
            ha, hb = read[H.A][0], read[H.B][0]
            if ha[0] != hb[0] and abs((ha[0] * 60 + (ha[1] or 0)) - (hb[0] * 60 + (hb[1] or 0))) > 1:
                raise Refused(f"the two title clocks read {ha} and {hb}")
            if ha[1] is not None and hb[1] is not None and abs((ha[0] * 60 + ha[1]) - (hb[0] * 60 + hb[1])) > 1:
                raise Refused(f"the two title clocks read {ha} and {hb}: over a minute apart")
            s.confirm(str(res["clocks"]))
        return True, f"the same time zone and local time on both, the title clocks alike: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# look3-every-screen: every Sentry page and every app on both (lookfeel-palette-every-screen, lookfeel-pair-pixel-diff,
# lookfeel-fonts-alike, theme-sentry-default, lookfeel-screen-*)
# =====================================================================================================================

def _apps_both(o):
    """The remote's apps list on each radio: {name: {action: window name}}"""
    lists = {}
    for n, r in _both(o):
        r.take_control()
        r.apps = None
        r.send("apps")
        r.wait("its apps list", lambda r=r: r.apps is not None, 8)
        lists[n] = {int(i): str(name or "") for i, name in r.apps}
    return lists


def _open_app_both(o, action, name, secs=25.0):
    """App action opened on both at once ('open N'), seen within secs (its window's name, or for one without a name
    the Sentry gone); the radios where it did not open"""
    def opened(r):
        w = oa.win(r)
        return w == name if name else w not in ("", "Sentry")
    for r in o.r.values():
        r.take_control()
        r.send(f"open {action}")
    shut = []
    for n, r in o.r.items():
        try:
            r.wait(f"app {action} ({name or 'no name'})", lambda r=r: opened(r), secs)
        except Refused:
            shut.append(n)
    return shut


def _close_both(o):
    for r in o.r.values():
        try:
            bench.close_apps(r)
        except Refused as e:
            o.st.ev(f"{r.name}: {e}", "bad")
    try:
        oa.align(o)
    except Refused as e:
        o.st.ev(f"not alike after closing: {e}", "bad")


def _look_rows(r):
    """The look's own settings as the radio has them: the theme (cfg? theme_name), the font (cfg? font) and their
    params.db rows (None: the default's)"""
    return {"theme_name": str(oa.cfg(r, "theme_name")), "font": str(oa.cfg(r, "font")),
            "rows": {k: _row(r, k) for k in ("theme_name", "font", "theme")}}


def _theme_default_kept(o, n, r, out):
    """n's theme on a card that never chose one (its theme_name row taken away while its GUI is stopped): the
    source's default (params.c, Sentry), drawn gold on black; on a card that chose another (RF.Guru written the same
    way): that one kept; its row as found after"""
    import suite
    row0 = _row(r, "theme_name")
    want = _src_default_str("src/params/params.c", "theme_name")
    out["source_default"] = want
    out["row_found"] = row0
    db = "sqlite3 -cmd '.timeout 3000' /mnt/params.db "
    try:
        oa.gui_restart(o, n, "a card that chose another theme (RF.Guru in params.db)",
                       db + "\"insert or replace into params(name,val) values('theme_name','RF.Guru')\"")
        time.sleep(3.0)
        out["chosen_kept"] = str(oa.cfg(r, "theme_name"))
        if out["chosen_kept"] != "RF.Guru":
            raise Refused(f"{n}: a card with RF.Guru started on {out['chosen_kept']!r} (kept wanted)")
        oa.gui_restart(o, n, "a card that never chose a theme (no theme_name row)",
                       db + "\"delete from params where name='theme_name'\"")
        time.sleep(4.0)
        out["default"] = str(oa.cfg(r, "theme_name"))
        p = oa.shot(o, r, "default card's theme")
        pal = suite.palette(p) if p else {}
        out["default_palette"] = pal
        if out["default"] != (want or "Sentry"):
            raise Refused(f"{n}: a card with no theme row started on {out['default']!r} ({want!r} the source's)")
        if not pal or pal["off"] >= suite.OFF_PALETTE_FLAG or pal["warm"] + pal["dark"] < 80:
            raise Refused(f"{n}: the default card's screen not amber on black ({pal})")
    finally:
        now = _row(r, "theme_name")
        if now != row0:
            q = (row0 or "").replace("'", "''")
            oa.gui_restart(o, n, f"its theme row put back ({row0 or 'none'})",
                           db + (f"\"insert or replace into params(name,val) values('theme_name','{q}')\"" if row0
                                 is not None else "\"delete from params where name='theme_name'\""))
            time.sleep(3.0)
        out["row_back"] = _row(r, "theme_name")
        if out["row_back"] != row0:
            raise Refused(f"{n}: its theme row reads {out['row_back']!r} after, {row0!r} found")


def t_every_screen(o):
    """Every screen of both radios as the 1:1 suite's core photographed them (its pages and screens), each pair
    judged here: both on the Sentry (cfg? theme_name; the font and theme rows the same on both); the Sentry's pages A
    to H, then every app of the remote's list (but SWR scan, WSPR and the first-start guide, which go on the air or
    start a guide by opening; RADE with a TCI client on each, as it wants) opened on both at once and seen within
    25 s (its window's name; the Modes menu: the Sentry gone), each pair against the Sentry's gold on black (cyan,
    blue, purple under 1 %), its still parts alike (the status row with the model, battery and clock masked; a pair
    over 12 % fails, over 3 % to look at; where a screen shows each radio's own, its lists, readings, aircraft and
    each model's key line are masked, OWN_BOXES, the rest only to look at over 3 %; pages A and B with each radio's own
    receiver masked, RX_OWN; Field Ops with the X6100's start tile made like the X6200's, APP_STATE, and put back),
    its words' text heights alike (the same font and size: a median within 1 px, 80 % of them within 2 px or no more
    than two off, HEIGHT_MISREAD); the classic screen's spectrum and waterfall in the Sentry's warm gradient; then on each
    radio a card that chose another theme keeps it and a card that chose none starts on the Sentry (params.db's row
    written while its GUI was stopped), the row as found after. Back on A"""
    res = {"screens": {}, "look": {}}
    bad, look = [], []
    tci = {}
    kept = None                         # _app_state_like's: the X6100's own app state file, put back after the app
    holder = {}                         # _photo_sync's keep: the X6100's own settings, put back in the cleanup
    o.changing += 1
    try:
        with o.step("both on the Sentry, the same font and theme rows") as s:
            rows = {n: _look_rows(r) for n, r in _both(o)}
            res["look"] = rows
            off = [n for n, v in rows.items() if v["theme_name"] != "Sentry"]
            if off:
                bad.append(f"not on the Sentry: {[(n, rows[n]['theme_name']) for n in off]}")
            if rows[H.A]["font"] != rows[H.B]["font"] or rows[H.A]["rows"] != rows[H.B]["rows"]:
                bad.append(f"the font and theme rows differ: {rows}")
            s.confirm(str(rows))
        # the X6100 made like the X6200 for the comparison, as plook-sentry-pages does (suite.photo_sync's rule: all
        # but its own hardware and identity), its own settings back in the cleanup: compared as found, the owner's
        # own choices on each (icon menus, ADS-B range...) showed as 58 % of page A differing (12-04)
        with o.step(f"{H.A} made like {H.B} for the comparison (its GUI restarted with the rows written)") as s:
            keep = _pl()._photo_sync(o, H.B, H.A, holder)
            s.confirm(f"{len(keep['rows'])} rows, the GUI state")
        for p in PAGES:
            try:
                with o.step(f"the Sentry's page {p} on both, photographed together: gold on black, alike") as s:
                    if p == "H":
                        for r in o.r.values():
                            r.take_control()
                            r.send("open sentry H")
                        for r in o.r.values():
                            r.wait("AIRSPACE (page H)", lambda r=r: oa.win(r) == "Airspace", 25)
                    else:
                        th = [threading.Thread(target=bench.open_page, args=(r, p)) for r in o.r.values()]
                        [t.start() for t in th]
                        [t.join(25) for t in th]
                        off = {n: r.state.get("pg") for n, r in o.r.items() if r.state.get("pg") != p}
                        if off:
                            raise Refused(f"page {p}: not on it within 25 s: {off}")
                    time.sleep(1.5)
                    b, lk, info = _judge_pair(o, f"page {p}", own=PAGE_OWN.get(f"page {p}", ()) +
                                              OWN_BOXES.get(f"page {p}", ()), own_why=OWN_CONTENT.get(f"page {p}"))
                    res["screens"][f"page {p}"] = info
                    look += lk
                    if b:
                        raise Refused("; ".join(b))
                    s.confirm(f"off {info['off_pct']} %, still differs {info['still_differs']}")
            except CATCH as e:
                bad.append(str(e) if str(e).startswith("page ") else f"page {p}: {e}")
        _close_both(o)                          # page H is the Airspace window
        try:
            # the buttons on GEN's VOL 1:2 on both before the apps: a window over the main screen (the Modes menu)
            # shows the classic screen's button page, each radio's as it was left (MFK 4:4 against VOL 1:2: the
            # menu's 6.1 %, 12-04), then back on A
            _pl()._classic_both(o)
            for r in o.r.values():
                _ws()._group_page(r, "GEN", "VOL 1:2")
            o.both_page("A")
        except CATCH as e:
            bad.append(f"not back on A: {e}")
        lists = _apps_both(o)
        res["apps"] = {n: len(v) for n, v in lists.items()}
        for i in sorted(SCREEN_FEATURES):
            if not all(i in v for v in lists.values()):
                bad.append(f"app {i} ({SCREEN_FEATURES[i]}) not in the apps list of "
                           f"{[n for n, v in lists.items() if i not in v]}")
        both_ids = sorted(set(lists[H.A]) & set(lists[H.B]))
        for i in both_ids:
            if i in NEVER_OPEN:
                continue
            name = lists[H.A][i] or lists[H.B][i]
            label = f"app {i} {name or 'menu'}"
            try:
                with o.step(f"{label} on both within 25 s: gold on black, alike, the same text size") as s:
                    try:
                        if i == RADE:
                            tci = {n: H.tci_open(r.host)[0] for n, r in o.r.items()}
                        if i in APP_STATE:
                            kept = _app_state_like(o, APP_STATE[i])
                        shut = _open_app_both(o, i, name)
                        if shut:
                            raise Refused(f"{label}: did not open on {shut} within 25 s (the window reads "
                                          f"{[oa.win(o.r[n]) for n in shut]})")
                        time.sleep(1.5)
                        b, lk, info = _judge_pair(o, label, own=APP_OWN + OWN_BOXES.get(i, ()),
                                                  own_why=OWN_CONTENT.get(i))
                        res["screens"][label] = info
                        look += lk
                        if b:
                            raise Refused("; ".join(b))
                        s.confirm(f"off {info['off_pct']} %, still differs {info['still_differs']}, heights "
                                  f"{(info.get('heights') or {}).get('median_px')}")
                    finally:
                        _close_both(o)
                        if kept is not None:
                            _app_state_back(o, APP_STATE[i], kept)
                            kept = None
                        for t in tci.values():
                            try:
                                t.close()
                            except OSError:
                                pass
                        tci = {}
                        time.sleep(0.8)
            except CATCH as e:
                bad.append(str(e) if str(e).startswith(label) else f"{label}: {e}")
        try:
            with o.step("the classic screen on both: the spectrum and the waterfall in the Sentry's warm gradient") \
                    as s:
                _pl()._classic_both(o)
                for r in o.r.values():
                    _ws()._group_page(r, "GEN", "VOL 1:2")
                time.sleep(2.0)
                b, lk, info = _judge_pair(o, "classic screen", own=CLASSIC_OWN, heights=False)
                look += lk
                grad = {}
                _banner_off(o)
                try:
                    paths = bench.screenshots_both(list(o.r.values()), "look3 classic gradient")
                finally:
                    _banner_on(o)
                for n, path in paths.items():
                    warm, cool, col = _hues(path, WF_BOX) if path else (None, None, 0)
                    grad[n] = {"warm": None if warm is None else round(warm, 3),
                               "cool": None if cool is None else round(cool, 3), "coloured_px": col}
                    if not col or warm < GRADIENT_WARM or cool > 0.01:
                        b.append(f"{n}: the spectrum and waterfall not in the warm gradient ({grad[n]})")
                info["gradient"] = grad
                res["screens"]["classic"] = info
                if b:
                    raise Refused("; ".join(b))
                s.confirm(str(grad))
        except CATCH as e:
            bad.append(f"the classic screen: {e}")
        oa.home_both(o)
        for n, r in _both(o):
            out = res.setdefault("theme_default", {}).setdefault(n, {})
            try:
                with o.step(f"{n}: a card that chose RF.Guru keeps it; one that chose none starts on the Sentry") \
                        as s:
                    _theme_default_kept(o, n, r, out)
                    s.confirm(str(out))
            except CATCH as e:
                bad.append(f"{n}'s theme default: {e}")
    except CATCH as e:
        bad.append(str(e))
    finally:
        o.changing -= 1
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass
        if holder.get("keep"):
            try:
                left = _pl()._photo_undo(o, H.A, holder["keep"])
                if left:
                    bad.append(f"{H.A}: rows not back after the comparison: {left[:12]}")
            except CATCH as e:
                bad.append(f"{H.A}: its own settings not put back: {e}")
        oa.home_both(o)
    n_screens = len(res["screens"])
    if bad:
        return False, f"{len(bad)} faults over {n_screens} screens: " + "; ".join(bad[:20]), res
    if look:
        return None, f"{n_screens} screens on both in the Sentry's look, the same text size; to look at: " + \
            "; ".join(look[:20]), res
    return True, (f"{n_screens} screens (pages A-H, every app, the classic screen) on both: gold on black, the still "
                  f"GUI alike, the same text size; the Sentry the default, another theme kept"), res


# =====================================================================================================================
# look3-settings-tabs: lookfeel-settings-each-tab
# =====================================================================================================================

TABS = ("General", "Display", "Audio", "Wireless", "Bluetooth", "Keys", "Cluster", "TX Cal", "Info", "Walkie", "Voice")


def t_settings_tabs(o):
    """Settings (open 104) on both, every tab in turn (its F key by its name, the tab pages stepped): its page at the
    top and at its end (the MFK 100 detents on), each photographed on both together: gold on black, the still parts
    alike (the S-meter and DX lamp masked; a tab of each radio's own, Wireless, Bluetooth, TX Cal, Info, with its own
    parts masked, OWN_BOXES, the rest only to look at over 3 %), the same text size.
    Wireless scans for networks as it opens (the bench's own link may stall a moment: planned). Settings closed, back
    on A"""
    ws = _ws()
    res = {}
    bad, look = [], []
    holder = {}
    o.changing += 1
    try:
        # the X6100 made like the X6200 first (its own settings back after): the rows' values are each owner's own
        # choices, and as found they made every tab 4-5 % apart (12-04, LOOK)
        with o.step(f"{H.A} made like {H.B} for the comparison (its GUI restarted with the rows written)") as s:
            keep = _pl()._photo_sync(o, H.B, H.A, holder)
            s.confirm(f"{len(keep['rows'])} rows, the GUI state")
        for tab in TABS:
            if tab == "Wireless":
                for n in o.r:
                    o.planned[n] = "planned: Settings > Wireless scans for networks"
            try:
                with o.step(f"Settings > {tab} on both: its top and its end photographed together") as s:
                    H.in_parallel(o, lambda n, r, tab=tab: ws._settings(o, r, tab), wait=40)
                    time.sleep(1.5)
                    b, lk, info_top = _judge_pair(o, f"settings {tab} top", own=APP_OWN + OWN_BOXES.get(tab, ()),
                                                  own_why=OWN_CONTENT.get(tab))

                    def down(n, r):
                        oa.turn(r, "mfk", 50, ws.SET, rest=0.8)
                        oa.turn(r, "mfk", 50, ws.SET, rest=1.2)
                    H.in_parallel(o, down, wait=30)
                    b2, lk2, info_end = _judge_pair(o, f"settings {tab} end", own=APP_OWN + OWN_BOXES.get(tab, ()),
                                                    own_why=OWN_CONTENT.get(tab))
                    res[tab] = {"top": info_top, "end": info_end}
                    look += lk + lk2
                    if b + b2:
                        raise Refused("; ".join(b + b2))
                    s.confirm(f"top still {info_top['still_differs']}, end still {info_end['still_differs']}")
            except CATCH as e:
                bad.append(str(e) if str(e).startswith("settings ") else f"Settings > {tab}: {e}")
            finally:
                if tab == "Wireless":
                    time.sleep(3.0)
                    for n in o.r:
                        o.planned.pop(n, None)
    finally:
        for r in o.r.values():
            try:
                ws._settings_close(r)
            except CATCH:
                pass
        o.changing -= 1
        if holder.get("keep"):
            try:
                left = _pl()._photo_undo(o, H.A, holder["keep"])
                if left:
                    bad.append(f"{H.A}: rows not back after the comparison: {left[:12]}")
            except CATCH as e:
                bad.append(f"{H.A}: its own settings not put back: {e}")
        oa.home_both(o)
    if bad:
        return False, f"{len(bad)} faults over {len(res)} tabs: " + "; ".join(bad[:16]), res
    if look:
        return None, f"{len(res)} Settings tabs alike on both in the Sentry's look; to look at: " + \
            "; ".join(look[:16]), res
    return True, f"every Settings tab ({', '.join(TABS)}), its top and end, alike on both, gold on black", res


# =====================================================================================================================
# look3-saver-wake, look3-saver-wake-hands: display-screensaver-wake
# =====================================================================================================================

def _wake_cycles(o, n, r, out):
    """On n with no remote client, Screensaver 1 min (the classic screen): under the rain the CW key (written into
    the keypad's device) only wakes it, the mode as it was; a second later it acts (the mode changes). Under the rain
    again three detents of the main knob 0.12 s apart (one turn): only wake, the dial as it was; a detent a second
    later tunes a step, one back. Then Screen off 1 min, no saver: on the dark screen the CW key only lights it (the
    mode kept); dark again, a detent lights it and tunes. The Display page and the dial as found after"""
    ws, ca = _ws(), _ca()
    h = r.host
    d0 = ws._saver_ready(h)
    ws._classic(r)
    keep = {"freq": int(r.state.get("freq") or 0), "mode": int(r.state.get("mode") or 0)}
    step = int(r.state.get("step") or 0)
    mask, pre = ws._mask(h)
    try:
        ca.disp_set(h, "screen_saver_min", 1)
        ca.disp_set(h, "screen_saver", 1)
        with ws._alone(o, n, "the screensaver's wake: no remote client"):
            peers = ca.remote_peers(h)
            if peers:
                raise Refused(f"{n}: {peers} other remote clients (a browser): a client keeps the saver away")
            # the front key
            rain = _wait_for(lambda: _rained(h, mask, pre), 90)
            if rain is None:
                raise Refused(f"{n}: no rain within 90 s of Screensaver 1 min with no client")
            m0 = _radio(r)["mode"]
            _tap(r, KEY_MODE_CW)
            time.sleep(0.8)
            m1, woke = _radio(r)["mode"], ws._rain_kept(h, mask, pre)
            time.sleep(1.0)
            _tap(r, KEY_MODE_CW)
            time.sleep(0.8)
            m2 = _radio(r)["mode"]
            out["key"] = {"rain_s": rain, "mode": [m0, m1, m2], "gui_kept": woke and round(woke, 2)}
            if m1 != m0 or (woke or 0) < 0.6:
                raise Refused(f"{n}: the CW key on the rain: the mode {m0} -> {m1} (kept wanted), the GUI kept {woke}")
            if m2 == m1:
                raise Refused(f"{n}: the CW key a second after the wake: the mode stayed {m2} (it acts then)")
            # the main knob
            rain = _wait_for(lambda: _rained(h, mask, pre), 90)
            if rain is None:
                raise Refused(f"{n}: no rain again within 90 s")
            f0 = _radio(r)["hz"]
            ws._detents(r, 3, 0.12)
            time.sleep(0.6)
            f1, woke = _radio(r)["hz"], ws._rain_kept(h, mask, pre)
            time.sleep(1.0)
            ws._detents(r, 1)
            time.sleep(0.6)
            f2 = _radio(r)["hz"]
            ws._detents(r, -1)
            time.sleep(0.6)
            out["knob"] = {"rain_s": rain, "f": [f0, f1, f2, _radio(r)["hz"]], "gui_kept": woke and round(woke, 2),
                           "step": step}
            if f1 != f0 or (woke or 0) < 0.6:
                raise Refused(f"{n}: the waking turn: the dial {f0} -> {f1} (unchanged wanted), the GUI kept {woke}")
            if f2 == f0:
                raise Refused(f"{n}: a detent a second after the wake did not tune ({f0})")
            # the dark screen: a key only lights it, a knob lights and turns
            ca.disp_set(h, "screen_saver", 0)
            ca.disp_set(h, "screen_off_min", 1)
            dark = _wait_for(lambda: _dark(h), 90)
            if dark is None:
                raise Refused(f"{n}: the screen not dark 90 s after Screen off 1 min")
            m0 = _radio(r)["mode"]
            _tap(r, KEY_MODE_CW)
            time.sleep(0.8)
            lit, m1 = ca.light(h), _radio(r)["mode"]
            out["dark_key"] = {"dark_s": dark, "lit": lit, "mode": [m0, m1]}
            if lit[1] != 0 or m1 != m0:
                raise Refused(f"{n}: the CW key on the dark screen: backlight {lit} (lit wanted), the mode {m0} -> "
                              f"{m1} (kept wanted)")
            dark = _wait_for(lambda: _dark(h), 90)
            if dark is None:
                raise Refused(f"{n}: the screen not dark again 90 s after the key")
            g0 = _radio(r)["hz"]
            ws._detents(r, 1)
            time.sleep(0.8)
            lit, g1 = ca.light(h), _radio(r)["hz"]
            ws._detents(r, -1)
            time.sleep(0.6)
            out["dark_knob"] = {"dark_s": dark, "lit": lit, "f": [g0, g1]}
            if lit[1] != 0 or g1 == g0:
                raise Refused(f"{n}: a detent on the dark screen: backlight {lit} (lit wanted), the dial {g0} -> {g1} "
                              f"(tuned wanted)")
    finally:
        ca.disp_back(h, d0, ("screen_saver", "screen_saver_min", "screen_off_min"))
        _keep_dial(o, r, keep)
    return out


def _keep_dial(o, r, keep):
    """r back on the dial and mode it was on (the session connected again by then)"""
    try:
        r.take_control()
        bench.ensure(r, keep)
    except CATCH as e:
        o.st.ev(f"{r.name}: its dial not put back: {e}", "bad")


def t_saver_wake(o):
    """On each radio at once, with no remote client (_wake_cycles): the first front key and the first knob turn on
    the screensaver only wake it, the next acts; on the dark screen a key only lights it, a knob lights and turns.
    The hand mic's key and POWER on the screensaver are look3-saver-wake-hands' (the owner's hands)"""
    res = {}
    try:
        o.changing += 1
        try:
            H.in_parallel(o, lambda n, r: _wake_cycles(o, n, r, res.setdefault(n, {})), wait=600)
        finally:
            o.changing -= 1
        return True, f"the screensaver's first key and turn only wake, the next act; a dark screen: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


MIC_LOG = "hand mic: key"           # mic_keys.c's line for every key the base reports


def _owner_wake(o, n, r, out):
    """The owner at n under its screensaver (no remote client; the steps on the other radio's banner and the
    console): the hand mic's UP once only wakes it (the dial as it was, the GUI back, the key in the log), UP again
    a few seconds later acts (the dial moves: a step or a band, as Settings > Keys has UP/DOWN); under the rain
    again POWER once only wakes it: the rain gone, the panel lit and staying lit"""
    ws, ca = _ws(), _ca()
    h, other = r.host, o.r[_other(n)]
    d0 = ws._saver_ready(h)
    ws._classic(r)
    keep = {"freq": int(r.state.get("freq") or 0), "mode": int(r.state.get("mode") or 0)}
    mask, pre = ws._mask(h)

    def mic_lines():
        try:
            return int(oa.ssh(r, f"grep -c {shlex.quote(MIC_LOG)} /tmp/x6100_log.txt; true").strip() or 0)
        except ValueError:
            return 0
    try:
        ca.disp_set(h, "screen_saver_min", 1)
        ca.disp_set(h, "screen_saver", 1)
        ask = f"OWNER AT {n.upper()}: AT ITS RAIN: HAND MIC UP ONCE, 5 S, UP AGAIN; NEXT RAIN: POWER ONCE"
        other.send(f"banner {ask}"[:100])
        o.st.ev(f"{n}: the owner asked: {ask}", "radio")
        with ws._alone(o, n, "the screensaver woken by the owner's keys: no remote client"):
            if ca.remote_peers(h):
                raise Refused(f"{n}: other remote clients keep the saver away")
            rain = _wait_for(lambda: _rained(h, mask, pre), 90)
            if rain is None:
                raise Refused(f"{n}: no rain within 90 s of Screensaver 1 min with no client")
            f0, k0 = _radio(r)["hz"], mic_lines()
            gone = _wait_for(lambda: _woke(h, mask, pre), 240, every=1.0)
            if gone is None:
                raise Refused(f"{n}: the rain stayed 240 s: the owner's hand mic UP not seen")
            time.sleep(0.5)
            f1 = _radio(r)["hz"]
            _wait_for(lambda: mic_lines() > k0, 10, every=1.0)      # the log's line of the key that woke it
            k1 = mic_lines()
            moved = _wait_for(lambda: _radio(r)["hz"] != f1, 60, every=0.5)
            f2, k2 = _radio(r)["hz"], mic_lines()
            out["mic"] = {"rain_s": rain, "f": [f0, f1, f2], "log_keys": [k0, k1, k2], "second_after_s": moved}
            if f1 != f0:
                raise Refused(f"{n}: the hand mic key that woke the rain moved the dial {f0} -> {f1}")
            if k1 <= k0:
                raise Refused(f"{n}: the rain went with no hand mic key in the log ({k0} -> {k1})")
            if moved is None:
                raise Refused(f"{n}: the hand mic's second UP did not move the dial ({f1})")
            rain = _wait_for(lambda: _rained(h, mask, pre), 90)
            if rain is None:
                raise Refused(f"{n}: no rain again within 90 s")
            gone = _wait_for(lambda: _woke(h, mask, pre), 240, every=1.0)
            if gone is None:
                raise Refused(f"{n}: the rain stayed 240 s: the owner's POWER not seen")
            lit = []
            for _ in range(3):
                time.sleep(1.0)
                lit.append(ca.light(h)[1])
            out["power"] = {"rain_s": rain, "bl_power": lit, "mic_keys_meanwhile": mic_lines() - k2}
            if any(v != 0 for v in lit):
                raise Refused(f"{n}: POWER on the rain turned the panel dark ({lit}): it only wakes it")
    finally:
        _banner_on(o)
        ca.disp_back(h, d0, ("screen_saver", "screen_saver_min"))
        _keep_dial(o, r, keep)
    return out


def t_saver_wake_hands(o):
    """The whole of the screensaver's wake: on each radio at once the bench's own keys (_wake_cycles: the front key,
    the knob, the dark screen), then the owner at each radio in turn (_owner_wake): the hand mic's first key only
    wakes, the next acts; POWER only wakes"""
    H.owner_gate("hands", "someone at each radio, in turn, to press the hand mic's UP twice and POWER once under its "
                          "screensaver, as the other radio's banner says")
    res = {}
    try:
        o.changing += 1
        try:
            H.in_parallel(o, lambda n, r: _wake_cycles(o, n, r, res.setdefault(n, {})), wait=600)
            for n, r in _both(o):
                with o.step(f"{n}: the owner's hand mic UP and POWER on its screensaver: only wake") as s:
                    _owner_wake(o, n, r, res.setdefault(n, {}))
                    s.confirm(str({k: res[n].get(k) for k in ("mic", "power")}))
        finally:
            o.changing -= 1
        return True, f"the first key, turn, hand mic key and POWER on the screensaver only wake; the next act: {res}", \
            res
    except CATCH as e:
        return False, str(e), res
    finally:
        _banner_on(o)
        oa.home_both(o)


# =====================================================================================================================
# look3-saver-activity, look3-saver-activity-whole: display-screensaver-activity
# =====================================================================================================================

SPACING = 45.0          # one use every 45 s: a use that does not count lets the screen idle 15 s into the next gap
PAT_PY = ("import socket,sys\n"
          "s=socket.create_connection(('127.0.0.1',4532),5)\n"
          "s.sendall(('F %s\\n' % sys.argv[1]).encode());s.settimeout(3)\n"
          "print(s.recv(64).decode(errors='replace').strip());s.sendall(b'q\\n');s.close()\n")


def _rotation(o, n, uses, idle, what):
    """uses [(name, fn)] one after the other, SPACING s apart, the first SPACING s after the minutes began (now);
    idle() polled meanwhile (the rain, the dark screen): seen in the gap after a use, that use did not count. After
    the last the screen must idle 50-95 s later. ({name: s into its gap}, s after the last, [names used])"""
    t0 = time.time()
    failed, done = {}, []
    for k, (name, fn) in enumerate(uses):
        t_use = t0 + SPACING * (k + 1)
        while time.time() < t_use - 0.5:
            try:
                if idle() and k:
                    failed.setdefault(uses[k - 1][0], round(time.time() - (t0 + SPACING * k)))
            except CATCH:
                pass
            time.sleep(max(0.0, min(4.0, t_use - 0.5 - time.time())))
        while time.time() < t_use:
            time.sleep(0.1)
        fn()
        done.append(name)
        o.st.ev(f"{n}: {what}: {name} used", "conf")
    t1 = time.time()
    came = None
    while time.time() - t1 < 95:
        try:
            if idle():
                came = round(time.time() - t1)
                break
        except CATCH:
            pass
        time.sleep(3.0)
    if came is not None and came < 50 and uses:
        failed.setdefault(uses[-1][0], came)
    return failed, came, done


def _uses_alone(o, n, r, hz, tci_port, kbd=None):
    """The uses that need no remote client: a front key (GEN, written into the keypad's device), a main knob detent
    and back (its device), a TCI client's frequency, Pat's (the radio's own rigctld from 127.0.0.1: winlink.c's
    path), a network rigctl's; a Bluetooth keyboard's Shift (written into its node) when kbd"""
    from orch_cov_radio import _tci_client
    from suite_more import rig
    ws = _ws()
    holder = {}

    def tci():
        # a new frequency each time, 100 Hz off then back: the radio's own frequency again is no change, so no use
        # (tci_server.c answers it at once, the manual's "a new frequency from a TCI client"; 12-04 it was sent the
        # dial it was on, and the rain came)
        if "c" not in holder:
            holder["c"] = _tci_client(r, tci_port)
        holder["tci_k"] = holder.get("tci_k", 0) + 1
        holder["c"].send(f"vfo:0,0,{hz + (100 if holder['tci_k'] % 2 else 0)};")

    def pat():
        said = oa.ssh(r, f"python3 -c {shlex.quote(PAT_PY)} {int(hz)}", 20).strip()
        holder["pat"] = said

    def rigctl():
        # a new frequency, 200 Hz off the dial Pat's left: rigctld.c counts only a new one as use, as TCI does (12-07:
        # sent the dial it was on, the rain came 17 s on)
        holder["rig_k"] = holder.get("rig_k", 0) + 1
        rig(oa._addr(r.host), [f"F {hz + (200 if holder['rig_k'] % 2 else 0)}"])

    uses = [("front key", lambda: _tap(r, KEY_GEN)),
            ("main knob", lambda: (ws._detents(r, 1), time.sleep(0.4), ws._detents(r, -1))),
            ("TCI frequency", tci),
            ("Pat's frequency", pat),
            ("rigctl frequency", rigctl)]
    if kbd:
        uses.append(("keyboard", lambda: _bi()._type(r, kbd, ["lshift"])))
    return uses, holder


def _uses_remote(r, hz):
    """The uses through the bench's remote session: a screen key (GEN), a knob turn and back, the Panel's tuning
    (set freq, the dial as it is), the hand mic's UP then DOWN (hkey, as the base reports one)"""
    def key():
        r.take_control()
        r.send("key GEN 1")
        time.sleep(0.15)
        r.send("key GEN 0")

    def knob():
        r.take_control()
        r.send("knob main 1")
        time.sleep(0.4)
        r.send("knob main -1")

    def panel():
        r.take_control()
        r.send(f"set freq {hz}")

    def mic():
        r.take_control()
        for k in ("UP", "DOWN"):
            r.send(f"hkey {k} 1")
            time.sleep(0.15)
            r.send(f"hkey {k} 0")
            time.sleep(0.6)
    return [("remote screen key", key), ("remote knob", knob), ("browser panel tuning", panel), ("hand mic", mic)]


def _activity_one(o, n, r, out, kbd=None):
    """n's uses each keep its screen from idling (_rotation): with no remote client the screensaver's minutes (1 min:
    the rain, from the dumps); with the bench's session the Screen off's minutes (1 min, no saver: the panel dark,
    sysfs), as a remote client keeps any screensaver away. The Display page, the dial and the mode as found"""
    ws, ca = _ws(), _ca()
    h = r.host
    st, conf = oa.http_json(r, "/api/tci")
    if not isinstance(conf, dict) or not conf.get("enabled"):
        raise Refused(f"{n}: TCI off as found ({st}): its server is one of the uses")
    d0 = ws._saver_ready(h)
    ws._classic(r)
    keep = {"freq": int(r.state.get("freq") or 0), "mode": int(r.state.get("mode") or 0)}
    bench.ensure(r, {"mode": 2})            # Pat's frequency keeps USB (another mode it makes USB-D)
    hz = int(r.state.get("freq") or 0)
    mask, pre = ws._mask(h)
    holder = {}
    try:
        uses, holder = _uses_alone(o, n, r, hz, int(conf.get("port", 50001)), kbd)
        with ws._alone(o, n, "the screensaver's minutes against each use: no remote client"):
            peers = ca.remote_peers(h)
            if peers:
                raise Refused(f"{n}: {peers} other remote clients (a browser): a client keeps the saver away")
            from orch_cov_radio import _tci_client
            holder["c"] = _tci_client(r, int(conf.get("port", 50001)))     # connected first: a TCI client is no viewer
            ca.disp_set(h, "screen_saver_min", 1)
            ca.disp_set(h, "screen_saver", 1)
            failed, came, done = _rotation(o, n, uses, lambda: _rained(h, mask, pre), "the screensaver")
            out["alone"] = {"used": done, "rain_in_gap_after": failed, "rain_after_last_s": came,
                            "pat": holder.get("pat")}
            if holder.get("c") is not None:
                holder.pop("c").close()
        if failed:
            raise Refused(f"{n}: the rain came after {failed} (s into the gap): those uses did not count")
        if came is None or came < 50:
            raise Refused(f"{n}: after the last use the rain came at {came} s (50-95 wanted)")
        r.take_control()
        bench.ensure(r, {"freq": hz, "mode": 2})
        ca.disp_set(h, "screen_saver", 0)
        ca.disp_set(h, "screen_off_min", 1)
        failed, came, done = _rotation(o, n, _uses_remote(r, hz), lambda: _dark(h), "Screen off")
        out["remote"] = {"used": done, "dark_in_gap_after": failed, "dark_after_last_s": came}
        if failed:
            raise Refused(f"{n}: the screen went dark after {failed} (s into the gap): those uses did not count")
        if came is None or came < 50:
            raise Refused(f"{n}: after the last remote use the screen went dark at {came} s (50-95 wanted)")
    finally:
        if holder.get("c") is not None:
            try:
                holder["c"].close()
            except OSError:
                pass
        ca.disp_back(h, d0, ("screen_saver", "screen_saver_min", "screen_off_min"))
        try:
            r.take_control()
            if ca.light(h)[1] == 1:
                r.send("knob main 1")       # a dark panel lit again (it also tunes: put back below)
                time.sleep(0.8)
        except CATCH:
            pass
        _keep_dial(o, r, keep)
    return out


def t_saver_activity(o):
    """On each radio at once (_activity_one): the front key, the main knob, a TCI client's, Pat's and rigctl's
    frequency each restart the screensaver's minute with no remote client; the remote screen's key, its knob, the
    Panel's tuning and the hand mic's keys (hkey) each restart Screen off's minute. Each use 45 s after the one
    before: one that did not count lets the screen idle in its gap, which names it; after the last the screen idles
    50-95 s later. The keyboard (the owner's Bluetooth keyboard) and the CW Trainer's groups and keying (its 0 W
    sidetone) are look3-saver-activity-whole's"""
    res = {}
    try:
        o.changing += 1
        try:
            H.in_parallel(o, lambda n, r: _activity_one(o, n, r, res.setdefault(n, {})), wait=900)
        finally:
            o.changing -= 1
        return True, f"every use restarted the minutes, the screen idled a minute after the last: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_saver_activity_whole(o, n):
    """The whole of what restarts the minutes, on n: _activity_one with the Bluetooth keyboard's Shift among the
    uses (the owner's Rii X1 connected to n), then the CW Trainer's calls and the answers keyed back
    (orch_cov_w_cwtx.t_cwt_saver: no saver through 150 s of calls answered every 10 s, the saver once it is left
    waiting, the screen back on an answer; its 0 W sidetone keys n in train)"""
    H.owner_gate("bt", f"the Rii X1 keyboard on and connected to {n}")
    r = o.r[n]
    kbd = _bi()._bt_kbd(r)
    if not kbd:
        raise Refused(f"needs the owner's word: the Rii X1 keyboard connected to {n} (no Bluetooth keyboard node "
                      f"there now)")
    res = {}
    try:
        o.changing += 1
        try:
            with o.step(f"{n}: every use but the trainer's, the keyboard's Shift among them, restarts the minutes") \
                    as s:
                _activity_one(o, n, r, res.setdefault("uses", {}), kbd=kbd["dev"] if isinstance(kbd, dict) else kbd)
                s.confirm(str(res["uses"]))
        finally:
            o.changing -= 1
        import orch_cov_w_cwtx as cwtx
        with o.step(f"{n}: the CW Trainer's calls and the answers keyed back keep the saver away") as s:
            ok, says, data = cwtx.t_cwt_saver(o, n)
            res["trainer"] = {"ok": ok, "says": says, "data": data}
            if ok is not True:
                raise Refused(f"the CW Trainer's part: {says}")
            s.confirm(says[:200])
        return True, f"{n}: every use restarted the minutes (keys, knobs, keyboard, remote, Panel, hand mic, TCI, " \
                     f"Pat, rigctl, the CW Trainer): {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _activity_whole(n):
    return lambda o: t_saver_activity_whole(o, n)


# =====================================================================================================================
# look3-font: settings-display-font
# =====================================================================================================================

FONTS = ("Sony Sketch", "Roboto", "DejaVu")     # settings_window.cpp make_font, in the dropdown's order (params font)


def _display_row(o, r, options, most=12):
    """Settings open on Display, the MFK to the page's end, then up a detent at a time until focus? is on the
    dropdown that shows one of options: its index"""
    ws = _ws()
    ws._settings(o, r, "Display")
    oa.turn(r, "mfk", 50, ws.SET, rest=0.8)
    oa.turn(r, "mfk", 50, ws.SET, rest=1.0)
    seen = []
    for _ in range(most):
        f = oa.focus(r)
        t = str(f.get("text") or "").strip()
        seen.append(t[:16])
        if f.get("kind") == "dropdown" and t in options:
            return options.index(t)
        oa.turn(r, "mfk", -1, ws.SET, rest=0.5)
    raise Refused(f"{r.name}: no dropdown of {options} met walking up Settings > Display (saw {seen})")


def _dd_pick(r, now, want, settle=1.5, options=None):
    """The focused dropdown (showing option now) opened by the MFK's press, turned to want, chosen by the press. With
    options: a detent at a time until focus? names the lit one (an open dropdown's lit option, from 11-29), then the
    press: a turn of two in one went one on 12-04 (Sony Sketch wanted, Roboto chosen)"""
    ws = _ws()
    oa.press(r, "MFK", ws.SET, rest=0.8)
    if want != now and options:
        step = 1 if want > now else -1
        for _ in range(2 * len(options)):
            lit = str(oa.focus(r).get("text") or "").strip()
            if lit == options[want]:
                break
            oa.turn(r, "mfk", step if lit not in options else (1 if options.index(lit) < want else -1), ws.SET,
                    rest=0.5)
    elif want != now:
        oa.turn(r, "mfk", want - now, ws.SET, rest=0.6)
    oa.press(r, "MFK", ws.SET, rest=settle)


def _font_by_settings(o, r, want):
    """Settings > Display > Font chosen as want (its index) by the MFK, as a hand would; Settings closed: the
    message box's words since the choice"""
    ws = _ws()
    now = _display_row(o, r, FONTS)
    t0 = time.time()
    _dd_pick(r, now, want, settle=2.5, options=FONTS)
    said = oa.msgs_since(r, t0)
    ws._settings_close(r)
    time.sleep(1.0)
    return said


def _buttons_shot(o, r, label):
    """The classic screen's picture (its buttons judged), Settings opened and closed before it as the font's choice
    does: what Settings' closing does to the buttons is in both pictures compared. The buttons on GEN's VOL 1:2 page
    for each picture: compared on MFK 3:4 and VOL 1:2, Classic's own font read as 'the buttons changed 14.7 %'
    (12-04)"""
    ws = _ws()
    ws._classic(r)
    if not ws._in_settings(r):
        ws._settings(o, r, "Display")
    ws._settings_close(r)
    time.sleep(1.0)
    ws._classic(r)
    ws._group_page(r, "GEN", "VOL 1:2")
    time.sleep(0.6)
    return oa.shot(o, r, label)


def t_font(o):
    """On each radio at once, from the classic screen. RF.Guru (a theme that takes the font setting): Settings >
    Display > Font set by the MFK to each of the other two fonts and back to its own: each time cfg? font and
    params.db's row follow, the classic screen's buttons are drawn again at once in it (their picture changes), the
    same GUI process (no restart). Classic and the Sentry (themes with their own font): Font set to another: 'Font:
    this theme has its own', params.db follows, the buttons unchanged; Font back. Theme and font as found"""
    ws, pl = _ws(), _pl()
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        theme0 = pl._theme_now(r)
        f0 = int(oa.cfg(r, "font"))
        pid0 = _gui_pid(r)
        try:
            pl._theme_set(r, "RF.Guru")
            last = _buttons_shot(o, r, f"font rf.guru {FONTS[f0]}")
            order = [(f0 + 1) % 3, (f0 + 2) % 3, f0]
            out["rf.guru"] = []
            for f in order:
                _font_by_settings(o, r, f)
                got = str(oa.cfg(r, "font"))
                row = _settled_param(r, "font")
                p = _buttons_shot(o, r, f"font rf.guru {FONTS[f]}")
                moved = ws._diff(last, p, BTN_BOX)
                out["rf.guru"].append({"font": FONTS[f], "cfg": got, "row": row, "buttons_changed": round(moved, 3)})
                if got != str(f) or (row or "2") != str(f):
                    raise Refused(f"{n}: Font {FONTS[f]} chosen: cfg? font {got}, params.db {row} ({f} wanted)")
                if moved < 0.03:
                    raise Refused(f"{n}: under RF.Guru Font {FONTS[f]}: the buttons changed {moved:.1%} (drawn again "
                                  f"in it at once wanted)")
                last = p
            for th in ("Classic", "Sentry"):
                pl._theme_set(r, th)
                b0 = _buttons_shot(o, r, f"font {th} {FONTS[f0]}")
                f1 = (f0 + 1) % 3
                said = _font_by_settings(o, r, f1)
                row = _settled_param(r, "font")
                b1 = _buttons_shot(o, r, f"font {th} {FONTS[f1]}")
                moved = ws._diff(b0, b1, BTN_BOX)
                own = any(re.search(r"this theme has its own", t, re.I) for t in said)
                _font_by_settings(o, r, f0)
                out[th] = {"said_own": own, "row": row, "buttons_changed": round(moved, 3)}
                if not own or (row or "2") != str(f1) or moved > 0.02:
                    raise Refused(f"{n}: under {th} Font {FONTS[f1]}: 'this theme has its own' {own}, params.db {row}, "
                                  f"the buttons changed {moved:.1%} (kept wanted)")
            out["pid"] = (pid0, _gui_pid(r))
            if out["pid"][0] != out["pid"][1]:
                raise Refused(f"{n}: the GUI restarted ({out['pid']}): a font applies without one")
            return out
        finally:
            ws._settings_close(r)
            try:
                if str(oa.cfg(r, "font")) != str(f0):
                    bench.cfg_set(r, "font", f0)
            except CATCH as e:
                o.st.ev(f"{n}: the font not put back by cfg: {e}", "bad")
            pl._theme_back(o, n, r, theme0)
            if str(_settled_param(r, "font") or "2") != str(f0):
                try:
                    oa.gui_restart(o, n, f"the font put back to {f0}",
                                   "sqlite3 -cmd '.timeout 3000' /mnt/params.db \"insert or replace into "
                                   f"params(name,val) values('font','{int(f0)}')\"")
                except CATCH as e:
                    o.st.ev(f"{n}: the font {f0} not put back: {e}", "bad")

    try:
        o.changing += 1
        try:
            H.in_parallel(o, one, wait=600)
        finally:
            o.changing -= 1
        return True, f"the three fonts taken at once under RF.Guru, kept by Classic's and the Sentry's own: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _settled_param(r, name):
    time.sleep(bench.DB_SETTLE_S)
    return _row(r, name)


# =====================================================================================================================
# look3-decoder-text: settings-display-decoder-text-ft8-info
# =====================================================================================================================

TEXT_SIZES = ("Large", "Compact")
INFOS = ("km", "mi", "Country", "Country + km", "Country + mi")
INFO_UNIT = {0: "km", 1: "mi", 2: None, 3: "km", 4: "mi"}     # a Q test call has no country (cty.dat): none shown
# the distance's last digit before its unit, or what OCR makes of the list's font: the X6100's row read
# 'd@24d mi 15 dB' for its mi (look3-decoder-text, 12-06: the slashed 0 as @ or d)
UNIT_DIGIT = r"[\dOoDdQ@SsBZIl|]"


def _l_settings(o, l, L, compact, info):
    """l's Settings > Display: Decoder text and FT8/FT4 info chosen by the MFK (focus? on each dropdown), read back by
    cfg? and params.db; Settings closed"""
    ws = _ws()
    now = _display_row(o, L, TEXT_SIZES)
    _dd_pick(L, now, compact, options=TEXT_SIZES)
    got_c = str(oa.cfg(L, "digi_text_compact"))
    now = _display_row(o, L, INFOS)
    _dd_pick(L, now, info, options=INFOS)       # a line at a time: a turn of -2 from Country left it there (12-05)
    got_i = str(oa.cfg(L, "ft8_info"))
    ws._settings_close(L)
    rows = {"digi_text_compact": _settled_param(L, "digi_text_compact"), "ft8_info": _row(L, "ft8_info")}
    if got_c != str(compact) or got_i != str(info):
        raise Refused(f"{l}: Settings > Display chose Decoder text {TEXT_SIZES[compact]} and FT8/FT4 info "
                      f"{INFOS[info]}: cfg? reads {got_c}, {got_i}")
    return {"cfg": (got_c, got_i), "rows": rows}


def _row_heights(path, call):
    """The FT8 list's words in the picture: the heights of those reading call, else of all (px)"""
    ws_ = _words(path, FT8_LIST, scale=3)
    mine = [h for w, h in ws_ if w == oa.squash(call)]
    use = mine or [h for _, h in ws_]
    use.sort()
    return (use[len(use) // 2] if use else None), len(mine)


LIST_TEXT_BOX = (20, 200, 780, 372)  # the FT8 list's rows, above the line under them and its own message's bar


def _list_text_px(path, box=LIST_TEXT_BOX):
    """The FT8 list's lines of text by their lit pixels (the list's orange, R > 170, G > 110, B < 140; the TX marker's
    column left out): (the lines' median height px, [(top y, height)]). OCR found the row's call on one try in two,
    and with the bar under the list in its box read that bar's call, which Compact leaves as it is (12-05: 15.7 px in
    both on the X6100, where the list's lines went from 13 to 10 px)"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    w, h = im.size
    px = im.load()
    lit = [sum(1 for x in range(w) if not 420 <= x + box[0] <= 460 and px[x, y][0] > 170 and px[x, y][1] > 110
               and px[x, y][2] < 140) for y in range(h)]
    lines, top = [], None
    for y, n in enumerate(lit + [0]):
        if n >= 3 and top is None:
            top = y
        elif n < 3 and top is not None:
            lines.append((top + box[1], y - top))
            top = None
    hs = sorted(x[1] for x in lines)
    return (hs[len(hs) // 2] if hs else None), lines


def _to_l(o, s, l, S, L, watch, label):
    """s's FT8 message to l with a test locator (through s's TCI at 0.1 W): l's row of it (ft8r), its distance over
    0"""
    oc = _oc()
    msg = f"{H.TEST_CALLS[l]} {H.TEST_CALLS[s]} {oc.TEST_GRID}"
    n0 = len(L.rows)
    oc.ft8_tci_msg(o, S, msg, watch)
    end = time.time() + 20
    row = None
    while time.time() < end and row is None:
        row = next((x for x in L.rows[n0:] if bench.msg(x) == msg), None)
        time.sleep(0.3)
    if not row or not row.get("d") or row["d"] <= 0:
        raise Refused(f"{l}: {label}: the message to it not decoded with a distance ({row})")
    time.sleep(1.5)
    return row


def t_decoder_text(o, s, l):
    """l's Settings > Display > INTERFACE: Decoder text Large and FT8/FT4 info km chosen by the MFK (focus? read,
    cfg? and params.db follow); both FT8 apps open, s's message to l with a locator (TCI, 0.1 W) decoded with its
    distance: l's list photographed; FT8/FT4 info mi, Country, Country + km, Country + mi, km in turn: the row shows
    mi, none, km, mi, km beside its SNR, the list's picture changing at each. The apps closed, Decoder text Compact
    chosen in Settings, the apps opened again and the message sent again: its row's text smaller than in Large.
    Decoder text and FT8/FT4 info put back on l. Q test calls have no country (cty.dat), so Country shows nothing
    for them: the choice is seen by its distance going and coming back"""
    oc = _oc()
    S, L = o.r[s], o.r[l]
    res = {"info": {}}
    keep = {k: str(oa.cfg(L, k)) for k in ("digi_text_compact", "ft8_info")}
    call = H.TEST_CALLS[s]
    try:
        with o.step(f"{l}: Settings > Display: Decoder text Large, FT8/FT4 info km by the MFK") as st:
            res["settings_large"] = _l_settings(o, l, L, 0, 0)
            st.confirm(str(res["settings_large"]))
        with oc.ft8_pair(o, "look3-decoder-text large", senders=[s]) as watch:
            oc.role(o, s)
            with o.step(f"{s}'s message to {l} decoded with its distance: the row in Large, km") as st:
                row = _to_l(o, s, l, S, L, watch, "Large")
                p = oa.shot(o, L, "decoder text large")
                res["large"] = {"row": {k: row.get(k) for k in ("snr", "d", "mi")}, "h": _row_heights(p, call),
                                "px": _list_text_px(p)}
                t = " ".join(oa.ocr(p, box=LIST_BOX, psm=6, scale=2).split())
                if not re.search(UNIT_DIGIT + r"\s*km\b", t, re.I):
                    raise Refused(f"{l}: FT8/FT4 info km: the list reads {t[:80]!r}")
                st.confirm(str(res["large"]))
            with o.step(f"{l}: each FT8/FT4 info in turn: its unit beside the row, the list's picture changing") as st:
                last = p
                for info in (1, 2, 3, 4, 0):
                    bench.cfg_set(L, "ft8_info", info)
                    time.sleep(1.5)
                    q = oa.shot(o, L, f"ft8 info {INFOS[info]}")
                    t = " ".join(oa.ocr(q, box=LIST_BOX, psm=6, scale=2).split())
                    km, mi = (bool(re.search(UNIT_DIGIT + r"\s*" + u + r"\b", t, re.I)) for u in ("km", "mi"))
                    moved = _ws()._diff(last, q, LIST_BOX)
                    unit = INFO_UNIT[info]
                    res["info"][INFOS[info]] = {"km": km, "mi": mi, "changed": round(moved, 4)}
                    if (unit == "km" and (not km or mi)) or (unit == "mi" and (not mi or km)) or \
                            (unit is None and (km or mi)):
                        raise Refused(f"{l}: FT8/FT4 info {INFOS[info]}: the list reads km {km} mi {mi} ({t[:80]!r})")
                    if moved < 0.002:
                        raise Refused(f"{l}: FT8/FT4 info {INFOS[info]}: the list's picture did not change")
                    last = q
                st.confirm(str(res["info"]))
        with o.step(f"{l}: Settings > Display: Decoder text Compact by the MFK") as st:
            res["settings_compact"] = _l_settings(o, l, L, 1, 0)
            st.confirm(str(res["settings_compact"]))
        with oc.ft8_pair(o, "look3-decoder-text compact", senders=[s]) as watch:
            oc.role(o, s)
            with o.step(f"{s}'s message again: {l}'s row in Compact, smaller than in Large") as st:
                _to_l(o, s, l, S, L, watch, "Compact")
                p = oa.shot(o, L, "decoder text compact")
                res["compact"] = {"h": _row_heights(p, call), "px": _list_text_px(p)}
                hl, hc = res["large"]["px"][0], res["compact"]["px"][0]
                if not hl or not hc or hc > 0.9 * hl:
                    raise Refused(f"{l}: the FT8 list's lines {hl} px high in Large, {hc} px in Compact (smaller "
                                  f"wanted; {res['large']['px'][1]} -> {res['compact']['px'][1]})")
                st.confirm(f"{hl} px -> {hc} px")
        return True, f"{l}'s Decoder text and FT8/FT4 info set in Settings, each seen in its FT8 list: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for k, v in keep.items():
            try:
                bench.cfg_set(L, k, v)
            except CATCH:
                pass
        oa.home_both(o)


def _decoder_text(s, l):
    return lambda o: t_decoder_text(o, s, l)


# =====================================================================================================================

SCREENS = sorted(SCREEN_FEATURES.values())

COVERS = {
    "look3-settings-alike": (["lookfeel-settings-alike"], []),
    "look3-tz-alike": (["lookfeel-time-zone-alike"], []),
    "look3-every-screen": (["lookfeel-palette-every-screen", "lookfeel-pair-pixel-diff", "lookfeel-fonts-alike",
                            "theme-sentry-default"] + SCREENS, []),
    "look3-settings-tabs": (["lookfeel-settings-each-tab"], []),
    # the hand mic's key and POWER on the screensaver are the owner's hands (look3-saver-wake-hands)
    "look3-saver-wake": ([], ["display-screensaver-wake"]),
    "look3-saver-wake-hands": (["display-screensaver-wake"], []),
    # the keyboard (the owner's Bluetooth keyboard) and the CW Trainer (0 W sidetone) are the whole test's
    "look3-saver-activity": ([], ["display-screensaver-activity"]),
    "look3-saver-activity-whole x6100": (["display-screensaver-activity"], []),
    "look3-saver-activity-whole x6200": (["display-screensaver-activity"], []),
    "look3-font": (["settings-display-font"], []),
    "look3-decoder-text x6100>x6200": (["settings-display-decoder-text-ft8-info"], []),
    "look3-decoder-text x6200>x6100": (["settings-display-decoder-text-ft8-info"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    return [
        Test("look3-settings-alike", "both RX", "the look-and-behaviour rows and filter edges the same on both; "
             "suite.py align makes a difference alike, its undo file puts it back (the X6100's GUI restarted twice)",
             t_settings_alike, 150),
        Test("look3-tz-alike", "both RX", "tz.conf, the UTC offset and the local clocks the same; the classic screens' "
             "title clocks read alike, each its own local time", t_tz_alike, 60),
        Test("look3-every-screen", "both RX", "pages A-H and every app on both within 25 s: gold on black, the still "
             "GUI alike (masked), the same text size; the classic waterfall's gradient; the Sentry a default card's "
             "theme, another kept (GUIs restarted)", t_every_screen, 1300),
        Test("look3-settings-tabs", "both RX", "every Settings tab's top and end on both: gold on black, the still "
             "parts alike, the same text size", t_settings_tabs, 300),
        Test("look3-saver-wake", "both RX", "no remote client: the screensaver's first front key and knob turn only "
             "wake, the next act; a dark screen: a key only lights, a knob lights and turns", t_saver_wake, 480),
        Test("look3-saver-wake-hands", "both RX (the owner's hands)", "the bench's keys and knob as look3-saver-wake, "
             "then the owner's hand mic UP (only wakes, the next acts) and POWER (only wakes) on each screensaver",
             t_saver_wake_hands, 1500),
        Test("look3-saver-activity", "both RX", "a use every 45 s keeps the screen from idling: front key, knob, TCI, "
             "Pat, rigctl (the screensaver, no client); remote key, knob, Panel tuning, hand mic (Screen off)",
             t_saver_activity, 720),
        Test("look3-saver-activity-whole x6100", "X6100 keyed at 0 W (train), X6200 RX (the owner's keyboard)",
             "every use on the X6100, the Bluetooth keyboard among them, then the CW Trainer's calls and answers keep "
             "its screen from idling", _activity_whole(A), 1300),
        Test("look3-saver-activity-whole x6200", "X6200 keyed at 0 W (train), X6100 RX (the owner's keyboard)",
             "every use on the X6200, the Bluetooth keyboard among them, then the CW Trainer's calls and answers keep "
             "its screen from idling", _activity_whole(B), 1300),
        Test("look3-font", "both RX", "Font by the MFK: each of the three under RF.Guru at once (params, the buttons "
             "drawn again, no restart); Classic and the Sentry keep their own; as found", t_font, 420),
        Test("look3-decoder-text x6100>x6200", "X6100 TX, X6200 RX", "the X6200's Decoder text and FT8/FT4 info "
             "chosen in Settings: the X6100's message's row in km, mi, none; Compact smaller", _decoder_text(A, B),
             300),
        Test("look3-decoder-text x6200>x6100", "X6200 TX, X6100 RX", "the X6100's Decoder text and FT8/FT4 info "
             "chosen in Settings: the X6200's message's row in km, mi, none; Compact smaller", _decoder_text(B, A),
             300),
    ]
