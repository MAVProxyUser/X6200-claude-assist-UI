"""The screens' features no test covered (2026-11-28, the coverage report's display, look and feel, main screen, radio
core, Settings > Audio, Settings > Display and Settings > General areas): their orch tests, written against features.json's
how_to_confirm and the GUI's code, each judging itself from the radios' own state, settings (the remote's cfg?, the
web configurator's Display page, the GUI's configurator socket, params.db read only), logs, files and pictures of the
screen read with tesseract or measured against themselves.

Settings > ... rows the remote cannot reach by name (the language, the font, the speaker mode, Play/Rec gain, the
screen recording's file length, the per band S-meter cal, the charger, the first-start guide's Start) are walked to with
the MFK as a hand would: the focused control found in a picture by its own look (the Sentry's solid amber box, a frame
in the focus colour in the other themes), its row's label read beside it, then the MFK's press and turns change it.

Nothing here transmits but the look of SWR scan and WSPR (their windows opened by their keys with the transmitter
locked, the cable's word and every TX gate in force, nothing ever pressed that would key) and VOX (the owner speaks,
through the bench's over() at 0.1 W). A test that needs the owner calls H.owner_gate first. Screensaver tests close the
bench's own link to the radio while they run (a remote client keeps the saver away), said on the console as planned;
the knob turns they need then go into the knob's own input device on the radio, the test's own claim of control.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import math
import os
import re
import shlex
import subprocess
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py: orch_cov_w_screens.H = sys.modules[__name__])

SET = ("Settings", "Ajustes", "Réglages", "Instellingen", "设置")     # the Settings window's name, its translations
PAGE_BOX = (162, 120, 796, 424)     # the Settings page right of its rail, under the frequency strip (landscape px)
BTN_BOX = (0, 428, 800, 480)        # the five buttons at the foot of the screen
KNOB_BOX = (0, 368, 330, 420)       # the classic screen's two knob lines over them (VOL's, the MFK's)
METER_BOX = (365, 0, 628, 62)       # the S-meter at the top
WF_BOX = (0, 175, 800, 400)         # the waterfall under the band plan strip
STRIP_BOX = (0, 62, 800, 118)       # the frequency strip
CENTRE_BOX = (110, 130, 690, 360)   # a panel in the middle of the screen (the S-METER CALIBRATION one)
ICON_X = {"wifi": 7, "bt": 65, "note": 123, "cat": 181, "gps": 239, "dx": 297}   # the status row's cells (info_bar.c)
MAIN_DEV = "/dev/input/event1"      # the main knob on both radios (rotary0, REL_X)
WR12_USB = "0483:5740"


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _classic(r):
    import orch_cable as oc
    oc.classic(r)
    time.sleep(1.2)


def _sql(r, q):
    """A read of the radio's params.db (sqlite3 -readonly)"""
    return oa.ssh(r, "sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db " + shlex.quote(q) + "; true", 20).strip()


def _param(r, name, default=None):
    v = _sql(r, f"select val from params where name='{name}'")
    return v if v != "" else default


def _band_row(r, band, name):
    v = _sql(r, f"select val from band_params where bands_id={int(band)} and name='{name}'")
    return int(v) if re.fullmatch(r"-?\d+", v) else None


def _log(r, pattern):
    """The lines of the GUI's log matching pattern (grep -E)"""
    return [x for x in oa.ssh(r, f"grep -E {shlex.quote(pattern)} /tmp/x6100_log.txt; true", 20).splitlines()
            if x.strip()]


def _keep_banner(o):
    """The running test's banner text (oa.shot's), for putting it back after a banner of the test's own"""
    with o.st.lock:
        if o.st.cur is not None:
            t = o.st.tests[o.st.cur]
            return f"banner BENCH {t['name'].upper()} ({t['role'].upper()})"[:100]
    return "banner"


# ---- Settings walked with the MFK, as by hand ----

LABEL_X1 = 405                      # the rows' labels left of this (screen px), their controls right of it


def _accent(p):
    """The focus colour, amber 0xe5a823 in the Sentry and in RF.Guru (theme.h focus): the Sentry's focused control is
    filled with it and its row's label drawn in it (the other labels pale 0xf2d886); RF.Guru frames the control in it.
    Checked switches and sliders' bars are that colour too (accent): they are told apart below"""
    r, g, b = p
    return r >= 180 and 100 <= g <= 205 and b <= 95 and r - b >= 120


def _pale(p):
    """The Sentry's pale amber (0xf2d886): the focused control's border (sel_border), the other rows' labels"""
    r, g, b = p
    return r >= 215 and g >= 185 and 100 <= b <= 170


def _focus(path):
    """The focused control in the Settings page of a picture: {"box": the control, "label": its row's label} (screen
    px), or None. The Sentry: the label drawn in amber in the label column, the control on its rows filled with amber
    and bordered in pale amber (a checked switch's amber has no such border). Other themes: a frame of amber, a few
    rows at its top and bottom with nothing amber between (a checked switch is amber all through)"""
    if not path or not os.path.exists(path):
        return None
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(PAGE_BOX)
    w, h = im.size
    px = im.load()
    lx = LABEL_X1 - PAGE_BOX[0]
    groups = {}
    for y in range(h):
        x = 0
        while x < w:
            if _accent(px[x, y]):
                s = x
                while x < w and _accent(px[x, y]):
                    x += 1
                if 50 <= x - s <= 470:
                    key = next((k for k in groups if abs(k[0] - s) <= 6 and abs(k[1] - x) <= 6), (s, x))
                    groups.setdefault(key, set()).add(y)
            x += 1

    def scr(x0, y0, x1, y1):
        return (PAGE_BOX[0] + x0, PAGE_BOX[1] + y0, PAGE_BOX[0] + x1, PAGE_BOX[1] + y1)

    def bordered(key, ys):
        """pale amber along the rows just over and under the group: the Sentry's focus border"""
        n = 0
        for y in (min(ys) - 2, min(ys) - 3, max(ys) + 2, max(ys) + 3):
            if 0 <= y < h:
                n += sum(1 for x in range(key[0], min(key[1], w)) if _pale(px[x, y]))
        return n >= (key[1] - key[0]) // 2
    rows = [y for y in range(h) if sum(1 for x in range(4, lx) if _accent(px[x, y])) >= 3]
    if rows:
        clusters, cur = [], [rows[0]]
        for y in rows[1:]:
            if y - cur[-1] <= 3:
                cur.append(y)
            else:
                clusters.append(cur)
                cur = [y]
        clusters.append(cur)
        c = max(clusters, key=len)
        if len(c) >= 4:
            ly0, ly1 = c[0], c[-1]
            best = None
            for key, ys in groups.items():
                near = {y for y in ys if ly0 - 16 <= y <= ly1 + 16}
                if len(near) < 2:
                    continue
                score = len(near) + (100 if bordered(key, near) else 0)
                if best is None or score > best[0]:
                    best = (score, key, near)
            box = scr(best[1][0], min(best[2]), best[1][1], max(best[2])) if best else scr(lx, ly0 - 8, w - 4, ly1 + 8)
            return {"box": box, "label": scr(2, max(0, ly0 - 4), lx, min(h, ly1 + 4))}
    frames = [(key, sorted(ys)) for key, ys in groups.items() if 2 <= len(ys) <= 10 and max(ys) - min(ys) >= 20 and
              all(not (min(ys) + 4 < y < max(ys) - 4) for y in ys)]
    if not frames:
        return None
    key, ys = max(frames, key=lambda kv: kv[0][1] - kv[0][0])
    return {"box": scr(key[0], ys[0], key[1], ys[-1]),
            "label": scr(2, max(0, ys[0] - 2), max(40, min(key[0] - 4, lx)), min(h, ys[-1] + 2))}


def _label(path, f):
    """The label of the focused control's row as read"""
    return " ".join(oa.ocr(path, box=f["label"], psm=7, scale=3).split())


def _in_settings(r):
    w = oa.win(r).lower()
    return any(w.startswith(x.lower()) for x in SET)


def _settings(o, r, tab):
    """Settings open on r, on its tab (the F key with that name, the tab pages stepped by the page key)"""
    r.take_control()
    if not _in_settings(r):
        r.send("open 104")
        r.wait("Settings open", lambda: _in_settings(r), 8)
        time.sleep(0.8)
    oa.press_label(r, rf"^{re.escape(tab)}$", SET, rest=1.2)


def _settings_close(r):
    if _in_settings(r):
        r.send("close")
        try:
            r.wait("Settings closed", lambda: not _in_settings(r), 6)
        except Refused:
            pass


def _moved_px(a, b, box=PAGE_BOX):
    """How many of box's pixels differ by more than 40 grey levels between pictures a and b (a focus moved changes a
    few hundred: its frame, its label's colour; none at a page's end, where the MFK stops)"""
    from PIL import Image, ImageChops
    if not a or not b:
        return 1 << 30
    d = ImageChops.difference(Image.open(a).convert("L").crop(box), Image.open(b).convert("L").crop(box))
    return sum(d.point(lambda v: 255 if v > 40 else 0).histogram()[255:])


def _walk(o, r, words, most=60, step=1, nth=1, label=None):
    """The MFK turned a detent at a time in Settings until the focused row's label reads words (compared loosely,
    oa.squash), its nth control met in the walk's direction (a row of two: forward the 1st is its left one, the 2nd its
    right). (its label as read, the focus box, the picture). Refused at the page's end (two turns changing nothing)"""
    want = oa.squash(words)
    prev, still, hits, seen = None, 0, 0, []
    for k in range(most + 1):
        p = bench.screenshot(r, f"settings walk {k}")
        f = _focus(p)
        lab = _label(p, f) if f else ""
        if f and want in oa.squash(lab):
            hits += 1
            if hits >= nth:
                if label:
                    oa.shot(o, r, label)
                return lab, f["box"], p
        else:
            hits = 0
        seen.append(lab[:18] if f else "?")
        if prev and p and _moved_px(prev, p) < 30:
            still += 1
            if still >= 2:
                break                       # the end of the page: the MFK stops there
        else:
            still = 0
        prev = p
        oa.turn(r, "mfk", step, SET, rest=0.45)
    raise Refused(f"{r.name}: no {words!r} row reached in Settings ({len(seen)} steps; read {seen[-8:]})")


def _choose(r, steps, settle=1.2):
    """The focused dropdown opened by the MFK's press, steps options on, chosen by the press. An open list moves one
    line per read of the MFK (mfk_device.c collapses a fast turn): a detent at a time ('-2' in one turn moved Font one
    line, 12-05)"""
    oa.press(r, "MFK", SET, rest=0.8)
    for _ in range(abs(steps)):
        oa.turn(r, "mfk", 1 if steps > 0 else -1, SET, rest=0.3)
    oa.press(r, "MFK", SET, rest=settle)


def _slide(r, steps):
    """The focused slider changed steps (the MFK's press to edit it, its turns, the press again)"""
    oa.press(r, "MFK", SET, rest=0.6)
    oa.turn(r, "mfk", steps, SET, rest=0.6)
    oa.press(r, "MFK", SET, rest=0.8)


def _wait_param(r, name, pred, secs=8.0, default=None):
    end = time.time() + secs
    v = _param(r, name, default)
    while not pred(v) and time.time() < end:
        time.sleep(0.5)
        v = _param(r, name, default)
    return v


# ---- the classic screen's buttons ----

def _group_page(r, key, want):
    """The classic screen's button page whose page key reads want ('VOL 2:2', 'APP 3:6', 'MFK 1:4'): key pressed for
    its group, then F1 (the page key, its text '(...)') till that page shows"""
    import suite_cover_b as cb
    # the pages of key's group (button_bar.cpp): GEN's are VOL 1:2, 2:2 and MFK 1:4 to 4:4
    mine = {"GEN": ("(VOL", "(MFK")}.get(key, ("(" + key.upper(),))
    for _ in range(12):
        t = oa.flat(oa.fkeys(r)[0][0])
        if want.upper() in t.upper():
            return
        if t.upper().startswith(mine):
            cb.ctap(r, "F1", gap=0.6)
        else:
            cb.ctap(r, key, gap=0.6)
    raise Refused(f"{r.name}: the button page {want} not reached (F1 reads {oa.flat(oa.fkeys(r)[0][0])!r})")


def _press_key_of(r, pattern):
    import suite_cover_b as cb
    k = oa.fkey_of(r, pattern)
    if not k:
        raise Refused(f"{r.name}: no button like {pattern!r} (shows {[oa.flat(t) for t in oa.fkeys(r)[0]]})")
    cb.ctap(r, k, gap=0.8)
    return k


def _no_icon_menus(r):
    """APP's pages on the classic screen, not the icon grid: the Display page's icon_menus off for the test if on"""
    import orch_cable as oc
    import suite_cover_a as ca
    return oc.disp_kept(r, {"icon_menus": 0}) if ca.disp(r.host).get("icon_menus") else contextlib.nullcontext()


# ---- pictures measured ----

def _diff(a, b, box, thr=40):
    from orch_cov_ui import _diff as d
    return d(a, b, box, thr)


def _lit(path, box, level=100):
    """The share of box's pixels brighter than level"""
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    return sum(1 for v in im.getdata() if v > level) / float(im.width * im.height)


def _mean(path, box):
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    d = list(im.getdata())
    return sum(d) / float(len(d))


def _text_h(path, box):
    """The height (screen px) of the tallest word of three letters or more tesseract finds in box (its TSV boxes, the
    picture inverted and scaled 3x), or None: the size of the text there"""
    if not path or not os.path.exists(oa.TESSERACT):
        return None
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L").crop(box)
    big = ImageOps.invert(im.resize((im.width * 3, im.height * 3), Image.LANCZOS))
    tmp = f"{path}.texth.png"
    big.save(tmp)
    try:
        out = subprocess.run([oa.TESSERACT, tmp, "-", "--psm", "11", "tsv"], capture_output=True, text=True,
                             timeout=60).stdout
    finally:
        os.remove(tmp)
    hs = []
    for ln in out.splitlines()[1:]:
        p = ln.split("\t")
        if len(p) >= 12 and len(re.sub(r"[^A-Za-z0-9]", "", p[11])) >= 3 and p[9].isdigit():
            hs.append(int(p[9]) / 3.0)
    return max(hs) if hs else None


def _icon_level(path, which):
    """The brightest strokes (97th percentile) of a status icon's cell: the theme's 'on' colour, its grey (idle) or
    its dark (off)"""
    from PIL import Image
    x0 = ICON_X[which]
    im = Image.open(path).convert("L").crop((x0 + 4, 32, x0 + 54, 58))
    v = sorted(im.getdata())
    return v[int(len(v) * 0.97)]


def _icon_state(level):
    return "on" if level >= 150 else "idle" if level >= 55 else "off"


def _palette_pair(paths, label):
    """Both radios' pictures of one window against the Sentry's gold on black (suite.palette) and against each other
    (suite.picture_diff): (ok, LOOK, words)"""
    import suite
    pal = {n: suite.palette(p) for n, p in paths.items() if p}
    if len(pal) < 2:
        return False, False, f"{label}: a picture missing ({paths})"
    off = {n: v["off"] for n, v in pal.items()}
    d = suite.picture_diff([paths[H.A], paths[H.B]])
    bad = [n for n, v in off.items() if v >= suite.OFF_PALETTE_FLAG]
    words = f"{label}: off-palette {off} %, {0 if d is None else d:.0%} of the screen differs"
    return not bad, d is not None and d > suite.DIFF_SHARE, words


# ---- the radio alone: no remote client (the screensaver), knob turns into its own input device ----

INJECT = ("import os,struct,time,sys\n"
          "f=os.open(sys.argv[1],os.O_WRONLY)\n"
          "v=int(sys.argv[2]);g=float(sys.argv[3])\n"
          "for i in range(abs(v)):\n"
          "    os.write(f,struct.pack('<IIHHi',0,0,2,0,1 if v>0 else -1)+struct.pack('<IIHHi',0,0,0,0,0))\n"
          "    time.sleep(g)\n")


def _detents(r, n, gap=0.05):
    """n detents of the main knob (signed: + clockwise) written into its own input device on the radio, gap s apart,
    as its driver reports a turn (struct input_event on the radios' 32-bit ARM: EV_REL REL_X, then SYN_REPORT)"""
    oa.ssh(r, f"python3 -c {shlex.quote(INJECT)} {MAIN_DEV} {int(n)} {gap}", 20)


def _radio_hz(r):
    """The dial as the GUI's configurator socket says it (radio_get): read with no remote client"""
    import suite_cover_a as ca
    d = ca.cfg(r.host, {"cmd": "radio_get"})
    return int(d.get("hz") or 0)


@contextlib.contextmanager
def _alone(o, n, why):
    """n with no remote client (the bench's link closed: every client is a viewer and keeps the screensaver away),
    said on the console as planned; its control claims meanwhile the test's own; connected again and control taken
    back after"""
    import orch_cable as oc
    r = o.r[n]
    o.st.ev(f"{n}: the bench's link closed ({why}, planned)", "radio")
    o.planned[n] = f"planned: {why}"
    o.own_local += 1
    try:
        r.r.close()
        time.sleep(2.0)
        yield r
    finally:
        try:
            oc._reconnect(o, n, why)
            r.take_control()
        finally:
            o.planned.pop(n, None)
            o.own_local -= 1


def _mask(h):
    """The GUI's still parts as two screen dumps a second apart find them: (mask, the first dump)"""
    import suite_cover_a as ca
    a = ca.dump(None, h)
    time.sleep(1.0)
    b = ca.dump(None, h)
    if a is None or b is None:
        raise Refused(f"{h}: the screen could not be dumped")
    return ca.stable(a, b), a


def _rain_kept(h, mask, pre):
    """How much of the GUI's still parts a dump now keeps (under the rain: little), None without a dump"""
    import suite_cover_a as ca
    im = ca.dump(None, h)
    return None if im is None else ca.kept(mask, pre, im)


def _saver_ready(h):
    """The Display page as found, refused when its screen goes dark at the saver's minute (Screen off)"""
    import suite_cover_a as ca
    d0 = ca.disp(h)
    if d0.get("screen_saver") is None:
        raise Refused(f"{h}: the Display page has no screen_saver")
    if d0.get("screen_off_always") or d0.get("screen_off_min") == 1:
        raise Refused(f"{h}: its screen goes dark at the saver's minute as found (Screen off): left alone")
    return d0


# ---- display-brightness-vol ----

def t_brightness_vol(o):
    """On each radio's classic screen: VOL 2:2's Brightness pressed puts the screen's brightness on the VOL knob;
    knob vol -9: the Display page (Settings > Display > BACKLIGHT) reads 0, the dim level (3 before) lowered to 0 with
    it, the backlight lit at 0 (sysfs 10, bl_power 0); three more down: still 0 and lit, never off; +5: 5 (sysfs 5).
    VOL back on Volume (VOL 1:2's Volume), the levels put back as found"""
    import suite_cover_a as ca
    from orch_cov_more import _vol_line, _is_volume
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d0 = ca.disp(r.host)
            if d0.get("bright_normal") is None or d0.get("bright_idle") is None:
                raise Refused(f"{n}: the Display page has no backlight settings")
            if d0.get("screen_off_always"):
                raise Refused(f"{n}: Screen always off as found: the panel is dark, left alone")
            try:
                with o.step(f"{n}: the classic screen; dim level 3, brightness 5; VOL 2:2's Brightness pressed") as s:
                    _classic(r)
                    ca.disp_set(r.host, "bright_idle", 3)
                    ca.disp_set(r.host, "bright_normal", 5)
                    _group_page(r, "GEN", "VOL 2:2")
                    k = _press_key_of(r, r"^Brightness")
                    s.confirm(f"Brightness on {k}: {oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])}")
                with o.step(f"{n}: knob vol -9: 0 kept, the dim level lowered with it, lit; 3 more: still lit") as s:
                    r.send("knob vol -9")
                    time.sleep(1.5)
                    d1, l1 = ca.disp(r.host), ca.light(r.host)
                    lab1 = oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])
                    r.send("knob vol -3")
                    time.sleep(1.2)
                    d2, l2 = ca.disp(r.host), ca.light(r.host)
                    out["down"] = {"normal": d1.get("bright_normal"), "idle": d1.get("bright_idle"), "light": l1,
                                   "button": lab1, "more": (d2.get("bright_normal"), l2)}
                    if d1.get("bright_normal") != 0 or d1.get("bright_idle") != 0 or l1 != (10, 0):
                        raise Refused(f"{n}: knob vol -9: brightness {d1.get('bright_normal')}, dim level "
                                      f"{d1.get('bright_idle')} (0 and 0 wanted), backlight {l1} ((10, 0) wanted)")
                    if d2.get("bright_normal") != 0 or l2[1] != 0:
                        raise Refused(f"{n}: three more down: brightness {d2.get('bright_normal')}, backlight {l2}: "
                                      f"the light went off")
                    s.confirm(str(out["down"]))
                with o.step(f"{n}: knob vol +5: brightness 5 (sysfs 5)") as s:
                    r.send("knob vol 5")
                    time.sleep(1.5)
                    d3, l3 = ca.disp(r.host), ca.light(r.host)
                    out["up"] = {"normal": d3.get("bright_normal"), "light": l3}
                    if d3.get("bright_normal") != 5 or l3 != (5, 0):
                        raise Refused(f"{n}: knob vol +5: brightness {d3.get('bright_normal')}, backlight {l3}")
                    s.confirm(str(out["up"]))
            finally:
                try:
                    _group_page(r, "GEN", "VOL 1:2")
                    _press_key_of(r, r"^Volume")
                except Refused as e:
                    o.st.ev(f"{n}: VOL not put back on Volume: {e}", "bad")
                ca.disp_back(r.host, d0, ("bright_normal", "bright_idle"))
            with o.step(f"{n}: VOL back on Volume, the levels as found") as s:
                name = _vol_line(o, r, "vol back on volume")
                if not _is_volume(name):
                    raise Refused(f"{n}: VOL's knob line names {name!r} after the test, not VOLUME")
                s.confirm(f"VOL on {name}")
        return True, f"Brightness on VOL on both: 0 kept lit, the dim level lowered, 5 again: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- display-screensaver-wake ----

def t_saver_wake(o):
    """On each radio at once, with no remote client: Screensaver 1 min (the web Display page); under the rain three
    detents of the main knob (one turn, 0.12 s apart, written into its own input device) only wake it: the dial as it
    was, the GUI back in the dump; a detent 1 s later tunes a step, one back. Then Screen off after 1 min (no saver):
    on the dark screen a detent lights it and tunes. Put back as found, the link and control taken again"""
    import suite_cover_a as ca
    res = {}

    def one(n, r):
        h, out = r.host, res.setdefault(n, {})
        d0 = _saver_ready(h)
        _classic(r)                                 # the main knob tunes by its step there (the Sentry's A has its own)
        step = int(r.state.get("step") or 0)
        keep = {"freq": int(r.state.get("freq") or 0), "mode": int(r.state.get("mode") or 0)}
        mask, pre = _mask(h)
        try:
            ca.disp_set(h, "screen_saver_min", 1)
            ca.disp_set(h, "screen_saver", 1)
            with _alone(o, n, "the screensaver's wake: no remote client"):
                peers = ca.remote_peers(h)
                if peers:
                    raise Refused(f"{n}: {peers} other remote clients (a browser): a client keeps the saver away")
                t0, rain = time.time(), None
                while time.time() - t0 < 85 and rain is None:
                    k = _rain_kept(h, mask, pre)
                    if k is not None and k < 0.35:
                        rain = round(time.time() - t0)
                    else:
                        time.sleep(2.0)
                if rain is None:
                    raise Refused(f"{n}: no rain within 85 s of Screensaver 1 min with no client")
                f0 = _radio_hz(r)
                _detents(r, 3, 0.12)                # the turn that wakes it: all of it only wakes
                time.sleep(0.6)
                f1 = _radio_hz(r)
                woke = _rain_kept(h, mask, pre)
                time.sleep(1.0)
                _detents(r, 1)
                time.sleep(0.6)
                f2 = _radio_hz(r)
                _detents(r, -1)
                time.sleep(0.6)
                f3 = _radio_hz(r)
                out["saver"] = {"rain_s": rain, "f0": f0, "after_wake": f1, "gui_kept": woke and round(woke, 2),
                                "after_1s": f2, "back": f3, "step": step}
                if f1 != f0 or (woke or 0) < 0.6:
                    raise Refused(f"{n}: the waking turn: the dial {f0} -> {f1} (unchanged wanted), the GUI kept "
                                  f"{woke} of its still parts (back wanted)")
                # a dial off the step's grid snaps onto it: a step at most, and back within one
                if f2 == f0 or (step and abs(f2 - f0) > step) or (step and abs(f3 - f0) >= step):
                    raise Refused(f"{n}: a detent 1 s after the wake: the dial {f0} -> {f2} (a step of {step} wanted), "
                                  f"back {f3}")
                ca.disp_set(h, "screen_saver", 0)
                ca.disp_set(h, "screen_off_min", 1)
                t1, dark = time.time(), None
                while time.time() - t1 < 85 and dark is None:
                    if ca.light(h)[1] == 1:
                        dark = round(time.time() - t1)
                    else:
                        time.sleep(2.0)
                if dark is None:
                    raise Refused(f"{n}: the screen not dark 85 s after Screen off 1 min")
                g0 = _radio_hz(r)
                _detents(r, 1)
                time.sleep(0.8)
                lit, g1 = ca.light(h), _radio_hz(r)
                _detents(r, -1)
                time.sleep(0.6)
                out["dark"] = {"dark_s": dark, "lit": lit, "f": (g0, g1, _radio_hz(r))}
                if lit[1] != 0 or g1 == g0:
                    raise Refused(f"{n}: a detent on the dark screen: backlight {lit} (lit wanted), the dial {g0} -> "
                                  f"{g1} (tuned wanted)")
        finally:
            ca.disp_back(h, d0, ("screen_saver", "screen_saver_min", "screen_off_min"))
        bench.ensure(r, keep)
        return out

    try:
        o.changing += 1
        try:
            H.in_parallel(o, one, wait=420)
        finally:
            o.changing -= 1
        return True, f"the screensaver's first turn only wakes, the next tunes; a dark screen lights and tunes: {res}", \
            res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- display-screensaver-activity ----

def t_saver_activity(o):
    """On each radio at once, with no remote client: Screensaver 1 min; a TCI client's 'vfo:0,0,F;' every 30 s for 2
    min, then rigctl's 'F' every 30 s for 1 min, each a NEW frequency (100 Hz up, then back: the MANUAL's use is a new
    frequency; the dial as it is was TCI's echo, no use, and the rain came at 56 s, 12-05): no rain in those 3 min
    (looked at every 8 s); after the last set the rain within 50-95 s of it. The dial back where it was, the rest put
    back as found"""
    import suite_cover_a as ca
    from orch_cov_radio import _tci_client
    from suite_more import rig
    res = {}

    def one(n, r):
        h, out = r.host, res.setdefault(n, {})
        st, conf = oa.http_json(r, "/api/tci")
        if not isinstance(conf, dict) or not conf.get("enabled"):
            raise Refused(f"{n}: TCI off as found ({st}): its server is what this test talks to")
        d0 = _saver_ready(h)
        mask, pre = _mask(h)
        c = None
        try:
            ca.disp_set(h, "screen_saver_min", 1)
            ca.disp_set(h, "screen_saver", 1)
            with _alone(o, n, "the screensaver's activity: no remote client"):
                peers = ca.remote_peers(h)
                if peers:
                    raise Refused(f"{n}: {peers} other remote clients (a browser): a client keeps the saver away")
                c = _tci_client(r, int(conf.get("port", 50001)))
                hz = _radio_hz(r)
                t0, last, rains, sent, k = time.time(), 0.0, [], [], 0
                while time.time() - t0 < 180:
                    if time.time() - last >= 30:
                        f = hz + 100 if k % 2 == 0 else hz          # a new frequency each time, the last one hz
                        k += 1
                        if time.time() - t0 < 120:
                            c.send(f"vfo:0,0,{f};")
                            sent.append("tci")
                        else:
                            said = rig(oa._addr(h), [f"F {f}"])
                            sent.append(f"rigctl {said[0] if said else ''}".strip())
                        last = time.time()
                    kept = _rain_kept(h, mask, pre)
                    if kept is not None and kept < 0.35:
                        rains.append(round(time.time() - t0))
                    time.sleep(8.0)
                c.close()
                c = None
                if _radio_hz(r) != hz:                              # an odd count of sets: back where it was
                    rig(oa._addr(h), [f"F {hz}"])
                    last = time.time()
                rain = None
                while time.time() - last < 95 and rain is None:
                    kept = _rain_kept(h, mask, pre)
                    if kept is not None and kept < 0.35:
                        rain = round(time.time() - last)
                    else:
                        time.sleep(3.0)
                out.update({"sent": sent, "rain_while_used": rains, "rain_after_s": rain})
                if rains:
                    raise Refused(f"{n}: the rain came at {rains} s with a frequency set every 30 s ({sent})")
                if any(x.startswith("rigctl") and "RPRT 0" not in x for x in sent):
                    raise Refused(f"{n}: rigctl's sets answered {sent}")
                if rain is None or rain < 50:
                    raise Refused(f"{n}: after the last set the rain came at {rain} s (50-95 wanted)")
        finally:
            if c is not None:
                c.close()
            ca.disp_back(h, d0, ("screen_saver", "screen_saver_min"))
        return out

    try:
        o.changing += 1
        try:
            H.in_parallel(o, one, wait=420)
        finally:
            o.changing -= 1
        return True, f"TCI's and rigctl's frequency sets kept the saver away, it came a minute after: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- settings-display-language, display-language-po-override ----

PO_IMAGE = "/usr/share/x6100/i18n"
PO_USER = "/mnt/i18n"


def _langs(r):
    """The Language dropdown's codes in its order (i18n_list): English, then /mnt/i18n's files, then the image's, each
    sorted, a code once"""
    out = oa.ssh(r, f"ls {PO_USER}/*.po 2>/dev/null | sed 's#.*/##'; echo --; ls {PO_IMAGE}/*.po 2>/dev/null | "
                    f"sed 's#.*/##'; true")
    user, _, img = out.partition("--")
    codes = ["en"]
    for part in (user, img):
        for c in sorted(x[:-3] for x in part.split() if x.endswith(".po")):
            if c != "en" and c not in codes and re.fullmatch(r"[a-z]{2,3}(_[A-Z]{2})?", c):
                codes.append(c)
    return codes


def _po_str(text, msgid):
    """msgid's msgstr in a .po file's text ('' none)"""
    m = re.search(r'^msgid "' + re.escape(msgid) + r'"\nmsgstr "(.*)"$', text, re.M)
    return m.group(1) if m else ""


def _po_with(text, changes):
    """The .po text with msgid's msgstr replaced for each of changes ({msgid: new msgstr})"""
    for mid, new in changes.items():
        text = re.sub(r'^(msgid "' + re.escape(mid) + r'"\nmsgstr ")(.*)("$)', lambda m: m.group(1) + new + m.group(3),
                      text, count=1, flags=re.M)
    return text


def _english(r):
    return _param(r, "language", "") in ("", "en")


def _english_again(o, n, r):
    """r in English again: the language written while its GUI is stopped (read at its start), a planned restart"""
    if _english(r):
        return
    o.st.ev(f"{n}: its language left {_param(r, 'language')!r}: English written back", "bad")
    oa.gui_restart(o, n, "the language put back to English",
                   "sqlite3 /mnt/params.db \"update params set val='' where name='language'\"")


def _page_end(r):
    """The MFK's focus at the Settings page's end (it stops there): Display has grown past 50 controls, a turn of 50
    left the focus on Font, before Language (12-05)"""
    for _ in range(3):
        oa.turn(r, "mfk", 50, SET, rest=0.8)
    time.sleep(0.4)


def _focus_row(r, words, most=60, from_end=False):
    """The MFK's focus walked to the Settings row whose label holds words, by the remote's focus? (its row's label):
    from the page's top (from_end: its end, upwards), a detent at a time. The pixel judge (_focus) does not see every
    focus style: the General page's first row, First-start guide's Start, is marked by corner brackets alone, and on
    the X6100 the walk up to Font read the dropdowns' text, never Font's row (12-05). Its focus? answer"""
    want = oa.squash(words)
    step = -1 if from_end else 1
    for _ in range(3):
        oa.turn(r, "mfk", -50 * step, SET, rest=0.8)
    seen, ids = [], []
    for _ in range(most + 1):
        f = oa.focus(r)
        row = f.get("row") or ""
        if want in oa.squash(row):
            return f
        seen.append(row[:18])
        ids.append(f.get("id"))
        if len(ids) >= 3 and ids[-1] is not None and ids[-1] == ids[-2] == ids[-3]:
            break                       # the page's end: the same object after two detents
        oa.turn(r, "mfk", step, SET, rest=0.45)
    raise Refused(f"{r.name}: no {words!r} row reached in Settings by focus? ({len(seen)} steps; rows {seen[-8:]})")


def _to_language_row(o, r):
    _settings(o, r, "Display")
    _page_end(r)                                # INTERFACE is the page's last card: from its end
    return _walk(o, r, "Language", most=40, step=-1)   # the page grew (CW tune, Popups...): 10 fell short, 12-05


def _tab_keys(o, r, label):
    p = oa.shot(o, r, label)
    return p, " ".join(oa.ocr(p, box=BTN_BOX, psm=11, scale=2).upper().split())


def t_language(o):
    """On each radio at once: Settings > Display > Language (the MFK walked to it) set to each language the image has
    (Español, Français, Nederlands, 简体中文), at once: params.db's language names it, the GUI's log says it read that
    language's file, Settings opens again on Display in it (the tab keys read: 'Display' as the radio's own .po
    translates it; Chinese: the keys drawn otherwise than in English, its file's font found); back to English"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        if not _english(r):
            raise Refused(f"{n}: its language is {_param(r, 'language')!r}, not English: left alone")
        codes = _langs(r)
        try:
            _to_language_row(o, r)
            p_en, keys_en = _tab_keys(o, r, "language english")
            cur = 0
            for code in [c for c in ("es", "fr", "nl", "zh_CN") if c in codes]:
                idx = codes.index(code)
                n0 = len(_log(r, rf"^i18n: {code} from "))
                _choose(r, idx - cur, settle=3.0)
                cur = idx
                got = _wait_param(r, "language", lambda v, c=code: v == c, 8, "")
                r.wait("Settings again", lambda: _in_settings(r), 8)
                time.sleep(1.2)
                p, keys = _tab_keys(o, r, f"language {code}")
                lines = _log(r, rf"^i18n: {code} from ")
                po = oa.ssh(r, f"cat {PO_IMAGE}/{code}.po", 30)
                want = _po_str(po, "Display")
                if got != code or len(lines) <= n0:
                    raise Refused(f"{n}: {code} chosen: params.db language {got!r}, the log's 'i18n: {code} from' "
                                  f"lines {n0} -> {len(lines)}")
                if code == "zh_CN":
                    moved = _diff(p_en, p, BTN_BOX)
                    nofont = _log(r, rf"^i18n: {code}\.po: its font is in neither")
                    out[code] = {"keys_changed": round(moved, 3), "font_missing": bool(nofont)}
                    if moved < 0.03 or nofont:
                        raise Refused(f"{n}: Chinese: the tab keys changed {moved:.1%} of their pixels, its font "
                                      f"{'NOT found' if nofont else 'found'}")
                else:
                    out[code] = {"keys": keys[:60], "display_is": want}
                    if not want or oa.squash(want) not in oa.squash(keys):
                        raise Refused(f"{n}: {code}: the tab keys read {keys[:80]!r}, no {want!r} (Display)")
            _choose(r, -cur, settle=3.0)
            back = _wait_param(r, "language", lambda v: v in ("", "en"), 8, "")
            r.wait("Settings again", lambda: _in_settings(r), 8)
            time.sleep(1.0)
            _, keys = _tab_keys(o, r, "language english again")
            out["english"] = {"param": back, "keys": keys[:60]}
            if back not in ("", "en") or "DISPLAY" not in oa.squash(keys):
                raise Refused(f"{n}: English again: params.db language {back!r}, the tab keys {keys[:80]!r}")
            return out
        finally:
            _settings_close(r)
            _english_again(o, n, r)

    try:
        H.in_parallel(o, one, wait=400)
        return True, f"every language taken at once and English again on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_language_po(o):
    """On each radio at once: a copy of the image's es.po as /mnt/i18n/es.po with Display's text BENCHPO and
    Wireless's left empty; Español chosen in Settings > Display > Language: the GUI's log reads es from /mnt/i18n, the
    tab keys say BENCHPO and WIRELESS (a missing text in English); the copy changed to BENCHPT, English and Español
    chosen again: read again, BENCHPT. English after, the copy removed (the folder too when the test made it)"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        if not _english(r):
            raise Refused(f"{n}: its language is {_param(r, 'language')!r}, not English: left alone")
        had_dir = "yes" in oa.ssh(r, f"[ -d {PO_USER} ] && echo yes; true")
        img = oa.ssh(r, f"cat {PO_IMAGE}/es.po", 30)
        if not _po_str(img, "Display"):
            raise Refused(f"{n}: the image's es.po has no Display text")
        try:
            with oa.file_kept(r, f"{PO_USER}/es.po"):
                try:
                    bench.ssh(r.host, f"mkdir -p {PO_USER} && cat > {PO_USER}/es.po", timeout=30,
                              input=_po_with(img, {"Display": "BENCHPO", "Wireless": ""}))
                    codes = _langs(r)
                    idx = codes.index("es")
                    _to_language_row(o, r)
                    for k, marker in enumerate(("BENCHPO", "BENCHPT")):
                        if k:
                            bench.ssh(r.host, f"cat > {PO_USER}/es.po", timeout=30,
                                      input=_po_with(img, {"Display": marker, "Wireless": ""}))
                            _choose(r, -idx, settle=3.0)        # English, then Español again: read again
                            _wait_param(r, "language", lambda v: v in ("", "en"), 8, "")
                            r.wait("Settings again", lambda: _in_settings(r), 8)
                        n0 = len(_log(r, rf"^i18n: es from {PO_USER}/es\.po"))
                        _choose(r, idx, settle=3.0)
                        got = _wait_param(r, "language", lambda v: v == "es", 8, "")
                        r.wait("Settings again", lambda: _in_settings(r), 8)
                        time.sleep(1.2)
                        _, keys = _tab_keys(o, r, f"language po {marker}")
                        n1 = len(_log(r, rf"^i18n: es from {PO_USER}/es\.po"))
                        out[marker] = {"param": got, "log": (n0, n1), "keys": keys[:70]}
                        if got != "es" or n1 <= n0:
                            raise Refused(f"{n}: Español with {PO_USER}/es.po: params.db {got!r}, the log's lines "
                                          f"'i18n: es from {PO_USER}/es.po' {n0} -> {n1}")
                        if marker not in oa.squash(keys) or "WIRELESS" not in oa.squash(keys):
                            raise Refused(f"{n}: the tab keys read {keys[:90]!r}: no {marker} (Display) or WIRELESS "
                                          f"(left empty: English)")
                    _choose(r, -idx, settle=3.0)
                    _wait_param(r, "language", lambda v: v in ("", "en"), 8, "")
                finally:
                    _settings_close(r)
                    _english_again(o, n, r)
        finally:
            if not had_dir:
                oa.ssh(r, f"rmdir {PO_USER} 2>/dev/null; true")
        return out

    try:
        H.in_parallel(o, one, wait=400)
        return True, f"/mnt/i18n/es.po used before the image's and read again when chosen again, on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- theme-encoder-led ----

def _slot_diff(a, b):
    """Each of the five buttons' share of pixels changed between pictures a and b"""
    return [round(_diff(a, b, (i * 160, BTN_BOX[1], (i + 1) * 160, BTN_BOX[3]), thr=30), 4) for i in range(5)]


def t_encoder_led(o):
    """On each radio's classic screen, MFK 1:4: RIT pressed (the MFK on it), then XIT: the knob mark changes on F2 and
    F3 alone (the active LED went from RIT to XIT; where the base has no XIT, the X6200's, XIT is refused and Spectrum
    Zoom on F4 is the second control); the MFK pressed (choosing) and turned a detent: its next bound control's
    button takes the LED (the one pressed changes again, and that button when on this page), pressed again
    (changing). The MFK left on Spectrum Zoom"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: classic, MFK 1:4: RIT, then XIT pressed: the LED from F2 to F3") as s:
                _classic(r)
                with oa.cfg_kept(r, {"knob_press_next": 0}):
                    _group_page(r, "GEN", "MFK 1:4")
                    texts = [oa.flat(t) for t in oa.fkeys(r)[0]]
                    if not (texts[1].upper().startswith("RIT") and texts[2].upper().startswith("XIT")):
                        raise Refused(f"{n}: MFK 1:4 reads {texts}, not RIT on F2 and XIT on F3")
                    cb.ctap(r, "F2", gap=1.0)
                    a = oa.shot(o, r, "mfk on rit")
                    t0 = time.time()
                    cb.ctap(r, "F3", gap=1.0)
                    second, cur = 2, 40         # the slot (F3) and encoder_bind's index (XIT) the LED goes to
                    if any(re.search(r"XIT: not on this radio", t, re.I) for t in oa.msgs_since(r, t0)):
                        # the X6200's base has no XIT: refused, the LED stays on RIT (base caps): Spectrum Zoom
                        # (F4) is the second control there
                        cb.ctap(r, "F4", gap=1.0)
                        second, cur = 3, 11
                        out["xit"] = "refused: not on this radio's base"
                    b = oa.shot(o, r, "mfk on xit" if second == 2 else "mfk on spectrum zoom")
                    d1 = _slot_diff(a, b)
                    out["rit_to_next"] = d1
                    rest = [d1[i] for i in range(5) if i not in (1, second)]
                    if min(d1[1], d1[second]) < 0.004 or min(d1[1], d1[second]) < 2 * max(rest) + 0.002:
                        raise Refused(f"{n}: RIT -> {'XIT' if second == 2 else 'Spectrum Zoom'} changed the buttons "
                                      f"{d1} (F2 and F{second + 1} alone wanted)")
                    s.confirm(f"buttons changed {d1}{' (XIT refused: F4 instead)' if second == 3 else ''}")
            with o.step(f"{n}: the MFK chooses the next control bound to it: the LED leaves the one pressed") as s:
                binds = oa.cfg(r, "encoder_bind")
                nxt = next((i for i in list(range(cur + 1, len(binds))) + list(range(0, cur)) if binds[i] == "M"),
                           None)
                on_page = {11: 3, 49: 4}.get(nxt)           # Spectrum Zoom F4, WF ref F5 of MFK 1:4
                with oa.cfg_kept(r, {"knob_press_next": 0}):
                    cb.ctap(r, "MFK", gap=0.6)              # choosing
                    r.send("knob mfk 1")
                    time.sleep(0.8)
                    cb.ctap(r, "MFK", gap=0.8)              # changing again
                    c = oa.shot(o, r, "mfk on its next control")
                d2 = _slot_diff(b, c)
                out["next"] = {"bound_next": nxt, "changed": d2}
                if d2[second] < 0.004 or (on_page is not None and d2[on_page] < 0.004):
                    raise Refused(f"{n}: the MFK's next control ({nxt}): the buttons changed {d2} (F{second + 1} and "
                                  f"{'F' + str(on_page + 1) if on_page is not None else 'none on this page'} wanted)")
                s.confirm(str(out["next"]))
            if nxt != 11:
                _press_key_of(r, r"^Spectrum")
        return True, f"the encoder LED follows presses and the MFK's choice on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in _both(o):
            try:
                import suite_cover_b as cb2
                if cb2.on_classic(r):
                    _group_page(r, "GEN", "MFK 1:4")
                    _press_key_of(r, r"^Spectrum")
            except Refused:
                pass
        oa.home_both(o)


# ---- display-font-select, settings-display-font ----

FONTS = ("Sony Sketch", "Roboto", "DejaVu")


def _font_row(o, r):
    _settings(o, r, "Display")
    return _focus_row(r, "Font", most=40, from_end=True)


def t_font(o):
    """On each radio in turn, from the classic screen: under the Sentry theme (its own pixel font) Settings > Display >
    Font set to the next font: params.db's font follows, 'Font: this theme has its own', the classic screen's buttons
    unchanged; the theme RF.Guru (the font setting's own): Font set back, at once the screen built again in it: the
    buttons' glyphs change. Theme and font as found"""
    import suite_cover_a as ca
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            found = ca.disp(r.host)
            th0 = found.get("theme")
            if th0 != "Sentry" or "RF.Guru" not in found.get("themes", []):
                raise Refused(f"{n}: theme {th0!r} (the Sentry wanted, RF.Guru offered: the walk reads their focus)")
            f0 = int(_param(r, "font", "2"))
            f1 = (f0 + 1) % 3
            try:
                with o.step(f"{n}: Sentry: Font {FONTS[f0]} -> {FONTS[f1]}: params.db, 'this theme has its own', the "
                            f"buttons unchanged") as s:
                    _classic(r)
                    _group_page(r, "GEN", "MFK 1:4")    # the same buttons in both pictures: Settings came back
                    s0 = oa.shot(o, r, "font sentry before")   # to MFK 2:4 once (12-05)
                    _font_row(o, r)
                    t0 = time.time()
                    _choose(r, f1 - f0, settle=1.5)
                    said = oa.wait_msg(r, t0, r"this theme has its own", 6)
                    got = _wait_param(r, "font", lambda v: str(v) == str(f1), 8, "2")
                    _settings_close(r)
                    time.sleep(1.0)
                    _group_page(r, "GEN", "MFK 1:4")
                    s1 = oa.shot(o, r, "font sentry after")
                    same = _diff(s0, s1, BTN_BOX)
                    out["sentry"] = {"font": got, "said": said, "buttons_changed": round(same, 3)}
                    if str(got) != str(f1) or same > 0.02:
                        raise Refused(f"{n}: under the Sentry font {got} ({f1} wanted), its buttons changed "
                                      f"{same:.1%}")
                    s.confirm(str(out["sentry"]))
                with o.step(f"{n}: RF.Guru: Font back to {FONTS[f0]}: built again at once, the glyphs change") as s:
                    if ca.disp_set(r.host, "theme", "RF.Guru") != 200:
                        raise Refused(f"{n}: the Display page refused theme RF.Guru")
                    time.sleep(3.5)
                    _classic(r)
                    _group_page(r, "GEN", "MFK 1:4")
                    g1 = oa.shot(o, r, f"font rf.guru {FONTS[f1]}")
                    _font_row(o, r)
                    _choose(r, f0 - f1, settle=3.5)
                    got = _wait_param(r, "font", lambda v: str(v) == str(f0), 8, "2")
                    _settings_close(r)
                    time.sleep(1.0)
                    _group_page(r, "GEN", "MFK 1:4")
                    g0 = oa.shot(o, r, f"font rf.guru {FONTS[f0]}")
                    moved = _diff(g1, g0, BTN_BOX)
                    out["rf.guru"] = {"font": got, "buttons_changed": round(moved, 3)}
                    if str(got) != str(f0) or moved < 0.03:
                        raise Refused(f"{n}: under RF.Guru Font back to {f0}: params.db {got}, the buttons changed "
                                      f"{moved:.1%}")
                    s.confirm(str(out["rf.guru"]))
            finally:
                _settings_close(r)
                if ca.disp(r.host).get("theme") != th0:
                    ca.disp_set(r.host, "theme", th0)
                    time.sleep(3.5)
                if str(_param(r, "font", "2")) != str(f0):
                    try:
                        _font_row(o, r)
                        _choose(r, f0 - int(_param(r, "font", "2")), settle=1.5)
                        _settings_close(r)
                    except Refused as e:
                        o.st.ev(f"{n}: the font not put back: {e}", "bad")
        return True, f"the font: kept by the Sentry's own, taken at once by RF.Guru, on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- lookfeel-screen-swr-scan, lookfeel-screen-wspr ----

MODES_LIST = ("RTTY", "JTTY", "PSK31", "PSK63", "FT8", "FT4", "FT2", "WSPR", "Olivia", "JS8", "SSTV", "WeFax",
              "NavTex", "RADE")       # dialog_modes.c, in its order


def _keyed_since(r, t0):
    return bool(r.tx) or any(on for t, on in list(r.tx_hist) if t >= t0)


def t_look_swr_wspr(o):
    """Each radio in turn, its transmitter locked, the cable's word, its TX gates at 0.1 W and the Watch on, the other
    listening: SWR scan by its key (APP 1:6's SWR Scan on the classic screen; never Run) and WSPR from the Modes menu
    (TX % off as it opens; nothing pressed) each opened, photographed and closed at once, nothing keyed. Each window
    on both against the Sentry's gold on black (off-palette under 1 %) and against each other"""
    res, shots = {}, {"swr": {}, "wspr": {}}
    f, m = 14200000, 2
    try:
        for n, r in _both(o):
            l = _other(n)
            L = o.r[l]
            out = res[n] = {}
            with o.step(f"both on 14.200 USB, {n} may send ({H.W} W), {l} listens") as s:
                bench.chain_gate(o.c, "radios")
                oa.align(o, f, m)
                bench.ensure(r, *bench.tx_profile(f, m, H.W))
                bench.radio_tx_gate(r, o.c, H.W)
                bench.listener_gate(L)
                s.confirm("gates passed")
            o.roles = {n: "TX", l: "RX"}
            watch = bench.Watch([r, L], o.c, listener=L, w=H.W, label=f"look swr/wspr {n}")
            try:
                with o.step(f"{n}: SWR scan by APP 1:6's key, photographed, closed at once; nothing keyed") as s:
                    o.changing += 1
                    try:
                        _classic(r)
                        with _no_icon_menus(r):
                            _group_page(r, "APP", "APP 1:6")
                            t0 = time.time()
                            _press_key_of(r, r"^SWR")
                            try:
                                r.wait("the SWR Scan window", lambda: "swr" in oa.win(r).lower(), 6)
                                time.sleep(1.2)
                                shots["swr"][n] = oa.shot(o, r, "swr scan window")
                            finally:
                                r.send("close")
                            keyed = _keyed_since(r, t0)
                    finally:
                        o.changing -= 1
                    if keyed or watch.why:
                        raise Refused(f"{n}: keyed with SWR scan open ({watch.why or 'its tx state'})")
                    out["swr"] = "opened, nothing keyed"
                    s.confirm(out["swr"])
                with o.step(f"{n}: WSPR from the Modes menu (its own band, declared), photographed, closed") as s:
                    with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                     f"look wspr: {n}'s WSPR window tunes its own band"):
                        o.changing += 1
                        try:
                            bench.open_page(r, "A")
                            r.send("open 114")
                            r.wait("the Modes menu", lambda: oa.win(r) == "Modes", 8)
                            oa.turn(r, "mfk", -len(MODES_LIST), ("Modes",), rest=0.6)
                            oa.turn(r, "mfk", MODES_LIST.index("WSPR"), ("Modes",), rest=0.6)
                            t0 = time.time()
                            oa.press(r, "MFK", ("Modes",), rest=0.8)
                            try:
                                r.wait("the WSPR window", lambda: oa.win(r) == "WSPR", 8)
                                time.sleep(1.5)
                                shots["wspr"][n] = oa.shot(o, r, "wspr window")
                            finally:
                                bench.close_apps(r, keep_dial=False)
                            keyed = _keyed_since(r, t0)
                            oa.align(o, f, m)
                        finally:
                            o.changing -= 1
                    if keyed or watch.why:
                        raise Refused(f"{n}: keyed with WSPR open ({watch.why or 'its tx state'})")
                    out["wspr"] = "opened, nothing keyed"
                    s.confirm(out["wspr"])
            finally:
                watch.close()
                if r.tx:
                    r.stop()
                o.roles = {H.A: "RX", H.B: "RX"}
        verdicts = {k: _palette_pair(v, k) for k, v in shots.items()}
        res["look"] = {k: v[2] for k, v in verdicts.items()}
        if not all(v[0] for v in verdicts.values()):
            return False, f"off the Sentry's palette: {res['look']}", res
        if any(v[1] for v in verdicts.values()):
            return None, f"in the palette, to look at (the two differ): {res['look']}", res
        return True, f"SWR scan and WSPR open alike on both, gold on black, nothing keyed: {res['look']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- lookfeel-screen-first-start, settings-general-first-start ----

def t_first_start_look(o):
    """On each radio at once: Settings > General > STATION > First-start guide: Start (the MFK walked to it, pressed):
    the guide opens (the remote's win 'First start', 'FIRST START' read), photographed and closed; both pictures
    against the Sentry's gold on black and against each other. Callsign, locator, country, first_start_done and the
    language as found"""
    res, paths = {}, {}

    def one(n, r):
        keep = {k: oa.cfg(r, k) for k in ("callsign", "qth", "country", "first_start_done")}
        try:
            _settings(o, r, "General")
            _focus_row(r, "First-start guide")      # its corner-bracket focus is beyond _focus's eye (12-05)
            oa.press(r, "MFK", SET, rest=1.5)
            r.wait("the first-start guide", lambda: oa.win(r) == "First start", 8)
            time.sleep(1.2)
            p, t = oa.popup_text(o, r, "first start from settings", box=oa.WINDOW_BOX)
            paths[n] = p
            if not oa.ocr_has(t, "FIRST START"):
                raise Refused(f"{n}: the guide's window reads {' '.join(t.split())[:100]!r}")
            res[n] = {"win": oa.win(r)}
            return res[n]
        finally:
            if oa.win(r) == "First start":
                r.send("close")
                time.sleep(1.0)
            _settings_close(r)
            for k, v in keep.items():
                if str(oa.cfg(r, k)).strip() != str(v).strip():
                    if k == "callsign" and not str(v).strip():
                        r.send("cfg callsign ")
                    else:
                        bench.cfg_set(r, k, v)
            _english_again(o, n, r)

    try:
        H.in_parallel(o, one, wait=180)
        ok, look, words = _palette_pair(paths, "the first-start guide")
        res["look"] = words
        if not ok:
            return False, words, res
        if look:
            return None, f"opened from Settings on both, in the palette, to look at: {words}", res
        return True, f"the first-start guide opened from Settings > General on both, alike, gold on black: {words}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- lookfeel-sentry-i ----

def t_look_sentry_i(o):
    """Both radios on the Sentry's page I with the test source (/mnt/df_synth: x6x00-df -T, no Kraken), the page open
    (the state's pg I or win 'Direction finder'), photographed together: each against the Sentry's gold on black and
    the two against each other. Page I closed, its settings and df_synth as found"""
    import suite_cover_b as cb
    found, res = {}, {}
    o.changing += 1
    try:
        def opn(n, r):
            ip = cb.ip_of(r)
            found[n] = (ip,) + cb.df_cfg(cb.df_get(ip))
            d = cb.df_open(r, r.host, ip)
            time.sleep(2.5)
            st = {"pg": r.state.get("pg"), "win": oa.win(r), "synth": d.get("st", {}).get("synth")}
            if st["pg"] != "I" and st["win"] != "Direction finder":
                raise Refused(f"{n}: page I not open ({st})")
            return st
        res["open"] = H.in_parallel(o, opn, wait=90)
        paths = bench.screenshots_both(list(o.r.values()), "sentry page I")
        with o.st.lock:
            if o.st.cur is not None:
                o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": "page I", "paths": paths})
        ok, look, words = _palette_pair(paths, "page I")
        res["look"] = words
        if not ok:
            return False, words, res
        if look:
            return None, f"page I in the palette on both, to look at: {words}", res
        return True, f"page I alike on both, gold on black: {words}", res
    except Refused as e:
        return False, str(e), res
    finally:
        def cls(n, r):
            cb.df_close(r, r.host)
            if n in found:
                cb.df_restore(*found[n])
        try:
            H.in_parallel(o, cls, wait=120)
        except Refused as e:
            o.st.ev(f"page I not all put back: {e}", "bad")
        o.changing -= 1
        oa.home_both(o)


# ---- the WR12 (X6200): main-screen-wr12-tag, radio-core-wr12-setup, radio-core-wr12-receive ----

def _x62(o):
    return o.r["x6200"]


def _wr12_present(o):
    out = oa.ssh(_x62(o), "lsusb 2>/dev/null; true")
    if WR12_USB not in out:
        # the owner's hands (no WR12 to test, 11-25): NOT RUN, never a fail; called before the tests' try, so the
        # refusal reaches the run as the owner's gate
        raise Refused(f"needs the owner's word: no WR12 on the X6200's HOST port (USB {WR12_USB}): the owner plugs it "
                      f"in")


def t_wr12_tag(o):
    """The X6200 with its WR12 on HOST: WR12 on HOST on (cfg wr12 1): on the classic screen 'WR12' read in the
    frequency strip; off: not there. As found after"""
    res = {}
    r = _x62(o)
    _wr12_present(o)
    try:
        with o.step("x6200: the classic screen; WR12 on HOST on: 'WR12' in the strip; off: gone") as s:
            _classic(r)
            with oa.cfg_kept(r, {"wr12": 1}):
                time.sleep(4.0)
                on = oa.ocr(oa.shot(o, r, "wr12 on"), box=STRIP_BOX, psm=11, scale=3).upper()
            with oa.cfg_kept(r, {"wr12": 0}):
                time.sleep(2.0)
                off = oa.ocr(oa.shot(o, r, "wr12 off"), box=STRIP_BOX, psm=11, scale=3).upper()
            res = {"on": "WR12" in on.replace(" ", ""), "off": "WR12" in off.replace(" ", "")}
            if not res["on"] or res["off"]:
                raise Refused(f"x6200: 'WR12' in the strip with it on {res['on']} ({' '.join(on.split())[:80]!r}), "
                              f"off {res['off']}")
            s.confirm(str(res))
        return True, f"the WR12 tag in the strip with it on, gone off: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_wr12_setup(o):
    """The X6200 with its WR12 on HOST: WR12 on HOST switched off and on: 'WR12 found on HOST' said, the GUI's log
    has 'wr12: found on' and 'wr12: AT+BYPASS=1: OK' (set up, in its bypass); gpsd's devices leave /dev/ttyACM*
    alone; this GUI's log from its start says 'USB on HOST' (usb_devices.cpp)"""
    res = {}
    r = _x62(o)
    _wr12_present(o)
    try:
        with o.step("x6200: WR12 on HOST off, then on: found, set up, in its bypass") as s:
            with oa.cfg_kept(r, {"wr12": 0}):
                time.sleep(3.0)
                n0 = len(_log(r, r"wr12: AT\+BYPASS=1: OK"))
                t0 = time.time()
                bench.cfg_set(r, "wr12", 1)
                said = oa.wait_msg(r, t0, r"WR12 found on HOST", 35)
                end = time.time() + 15
                while time.time() < end and len(_log(r, r"wr12: AT\+BYPASS=1: OK")) <= n0:
                    time.sleep(1.0)
                found = _log(r, r"wr12: found on")
                n1 = len(_log(r, r"wr12: AT\+BYPASS=1: OK"))
            res["setup"] = {"said": said, "found_lines": len(found), "bypass_ok": (n0, n1)}
            if not found or n1 <= n0:
                raise Refused(f"x6200: the log after WR12 on: 'wr12: found on' {len(found)}, 'AT+BYPASS=1: OK' "
                              f"{n0} -> {n1}")
            s.confirm(str(res["setup"]))
        with o.step("x6200: gpsd leaves the WR12's port alone; the start's 'USB on HOST' line") as s:
            g = oa.ssh(r, "gpspipe -w -n 6 -x 8 2>/dev/null | grep -o '\"path\":\"[^\"]*\"'; true", 20)
            usb = "\n".join(_log(r, "USB on HOST"))
            res["gpsd"], res["usb_on_host"] = g.split(), usb.strip()[:120]
            if "ttyACM" in g:
                raise Refused(f"x6200: gpsd holds a ttyACM port: {g.split()}")
            if "USB on HOST" not in usb:
                raise Refused("x6200: no 'USB on HOST' line in this GUI's log")
            s.confirm(f"gpsd {res['gpsd']}, {res['usb_on_host'][:60]}")
        return True, f"the WR12 found, set up and in its bypass; gpsd away from it: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_wr12_receive(o):
    """The X6200 with its WR12 on (the X6100 waits on 14.200 USB, declared apart): 145.500 MHz set: the log's
    'AT+FREQ=145500000' and 'AT+BYPASS=0: OK', rigctl's f says 145500000 (CAT keeps the dial), RIT 500 taken; back on
    14.200: 'AT+BYPASS=1: OK' (its bypass again)"""
    from suite_more import rig
    res = {}
    r = _x62(o)
    _wr12_present(o)
    try:
        with oa.cfg_kept(r, {"wr12": 1}), bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                                      "wr12-receive: the X6200 on 2 m through its WR12"):
            o.changing += 1
            try:
                with o.step("x6200 on 145.500 MHz: tuned, out of its bypass, rigctl keeps the dial, RIT taken") as s:
                    n0 = len(_log(r, r"wr12: AT\+BYPASS=0: OK"))
                    bench.ensure(r, {"freq": 145500000})
                    time.sleep(4.0)
                    tuned = _log(r, r"wr12: AT\+FREQ=1455")
                    n1 = len(_log(r, r"wr12: AT\+BYPASS=0: OK"))
                    f = rig(oa._addr(r.host), ["f"])[0]
                    bench.ensure(r, {"rit": 500})
                    bench.ensure(r, {"rit": 0})
                    res["vhf"] = {"freq_lines": len(tuned), "out_of_bypass": (n0, n1), "rigctl_f": f}
                    if not tuned or n1 <= n0 or f.split()[:1] != ["145500000"]:
                        raise Refused(f"x6200 on 145.5 MHz: {res['vhf']}")
                    s.confirm(str(res["vhf"]))
                with o.step("x6200 back on 14.200: its bypass again") as s:
                    n0 = len(_log(r, r"wr12: AT\+BYPASS=1: OK"))
                    bench.ensure(r, {"freq": 14200000, "mode": 2})
                    time.sleep(4.0)
                    n1 = len(_log(r, r"wr12: AT\+BYPASS=1: OK"))
                    res["hf"] = (n0, n1)
                    if n1 <= n0:
                        raise Refused(f"x6200 back on HF: 'AT+BYPASS=1: OK' {n0} -> {n1}")
                    s.confirm(f"bypass lines {n0} -> {n1}")
            finally:
                bench.ensure(r, {"freq": 14200000, "mode": 2})
                o.changing -= 1
        return True, f"the WR12 tuned on 2 m and back in its bypass on HF: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _tone_iq(path, offset, fs=2000000, secs=6.0, amp=60):
    """An int8 I/Q file of a tone offset Hz above the HackRF's centre (hackrf_transfer -t)"""
    import numpy as np
    t = np.arange(int(fs * secs)) / fs
    iq = np.empty(2 * len(t), dtype=np.int8)
    iq[0::2] = np.round(amp * np.cos(2 * np.pi * offset * t)).astype(np.int8)
    iq[1::2] = np.round(amp * np.sin(2 * np.pi * offset * t)).astype(np.int8)
    iq.tofile(path)


def t_wr12_tone(o):
    """The HackRF (the owner's hackrf profile: cabled to the X6200, its pads; RX only, -a 0 -p 0 -x 0) sends a tone at
    145.501 MHz into the X6200 tuned to 145.500 USB through its WR12: its spectrum rises at +1 kHz, not at -1 kHz (the
    WR12's IF taken with I and Q swapped the right way)"""
    H.owner_gate("hackrf", "a HackRF tone at 145.501 MHz into the X6200's WR12")
    res = {}
    r = _x62(o)
    path = os.path.join(bench.STATE, "cache", "wr12_tone_145501.i8")
    hk = None
    _wr12_present(o)
    try:
        bench.chain_gate(o.c, "hackrf")
        bench.hackrf_gate(0)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _tone_iq(path, 300000)
        with oa.cfg_kept(r, {"wr12": 1}), bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                                      "wr12-tone: the X6200 on 2 m, the HackRF's tone"):
            o.changing += 1
            try:
                with o.step("x6200 on 145.500 USB, RX only; the HackRF's tone at 145.501: +1 kHz rises") as s:
                    bench.ensure(r, {"freq": 145500000, "mode": 2})
                    bench.rx_only_gate(r)
                    time.sleep(3.0)
                    q0 = time.time()
                    time.sleep(2.0)
                    quiet = bench.spectrum_level(r, 145501000, q0, time.time(), half=300)[0]
                    hk = subprocess.Popen(["hackrf_transfer", "-t", path, "-f", str(145501000 - 300000), "-s",
                                           "2000000", "-a", "0", "-p", "0", "-x", "0"],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                    bench.tx_log({"who": "hackrf", "to": "x6200", "f": 145501000, "x": 0, "what": "orch: scr-wr12-tone"})
                    watch = bench.Watch([r], o.c, hackrf=hk)
                    try:
                        time.sleep(2.0)
                        t1 = time.time()
                        time.sleep(2.0)
                        up = bench.spectrum_level(r, 145501000, t1, time.time(), half=300)[0]
                        mirror = bench.spectrum_level(r, 145499000, t1, time.time(), half=300)[0]
                    finally:
                        watch.close()
                    res = {"quiet": quiet, "at_plus_1k": up, "at_minus_1k": mirror}
                    if None in (quiet, up, mirror) or up < quiet + 10 or up < mirror + 10:
                        raise Refused(f"x6200: the tone at 145.501: {res} (+1 kHz 10 dB over its quiet and the "
                                      f"mirror wanted)")
                    s.confirm(str(res))
            finally:
                if hk and hk.poll() is None:
                    hk.kill()
                bench.ensure(r, {"freq": 14200000, "mode": 2})
                o.changing -= 1
        return True, f"the WR12's 2 m tone where it belongs: {res}", res
    except (Refused, ImportError, OSError) as e:
        return False, str(e), res
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
        oa.home_both(o)


# ---- the status row: main-screen-status-bt-icons, main-screen-status-gps-icon, main-screen-status-dx-icon ----

def _status_shot(o, r, label):
    _classic(r)
    p = oa.shot(o, r, label)
    lv = {k: _icon_level(p, k) for k in ICON_X}
    if _icon_state(lv["wifi"]) != "on":
        raise Refused(f"{r.name}: the WiFi icon (the radio is on its network) reads {lv['wifi']}: the status row not "
                      f"where looked for")
    return p, lv


def t_status_bt(o):
    """The Bluetooth devices on and paired (the owner's word): on each radio's classic screen the Bluetooth icon in
    the theme's colour with a device connected, grey with Bluetooth on and none, dark off; the Note in colour with
    headphones (a bluez sink), the Keyboard in colour with a Bluetooth CAT client, grey with the CAT bridge ready
    (/tmp/btcat.clients), as each radio says it over SSH (read only)"""
    H.owner_gate("bt", "the Bluetooth keyboard (and headphones if any) on and paired")
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the status row's Bluetooth, Note and Keyboard against the radio's Bluetooth") as s:
                bt = oa.ssh(r, "bluetoothctl show 2>/dev/null | grep -i 'Powered:'; echo --; bluetoothctl devices "
                               "Connected 2>/dev/null; echo --; pactl list short sinks 2>/dev/null | grep -c bluez; "
                               "echo --; cat /tmp/btcat.clients 2>/dev/null | grep -c .; pidof btcat >/dev/null && "
                               "echo BRIDGE; true", 20)
                parts = bt.split("--")
                powered = "yes" in parts[0].lower()
                connected = len([x for x in parts[1].splitlines() if x.startswith("Device")]) if len(parts) > 1 else 0
                sinks = int((parts[2].split() or ["0"])[0]) if len(parts) > 2 else 0
                tail = parts[3].split() if len(parts) > 3 else []
                cat_clients = int(tail[0]) if tail and tail[0].isdigit() else 0
                bridge = "BRIDGE" in tail
                _, lv = _status_shot(o, r, "status bluetooth")
                want = {"bt": "on" if connected else "idle" if powered else "off",
                        "note": "on" if sinks else None, "cat": "on" if cat_clients else "idle" if bridge else None}
                got = {k: _icon_state(lv[k]) for k in ("bt", "note", "cat")}
                res[n] = {"powered": powered, "connected": connected, "sinks": sinks, "cat": cat_clients,
                          "bridge": bridge, "icons": got, "levels": {k: lv[k] for k in ("bt", "note", "cat")}}
                bad = {k: (got[k], w) for k, w in want.items()
                       if (w is not None and got[k] != w) or (w is None and got[k] == "on")}
                if bad:
                    raise Refused(f"{n}: the icons (read, wanted) {bad}: {res[n]}")
                s.confirm(str(res[n]))
        return True, f"the Bluetooth, Note and Keyboard icons follow each radio's Bluetooth: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_status_gps(o):
    """A GPS fix (the X6200's Bluetooth GPS feeding gpsd, the owner's word): on each radio's classic screen the arrow
    in colour with a fix in gpsd's last reports (gpspipe: a TPV of mode 2 or 3), not with none; the X6200 must have
    the fix"""
    H.owner_gate("gps", "the Bluetooth GPS on and fixed, feeding the X6200's gpsd")
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: gpsd's fix and the status row's arrow") as s:
                g = oa.ssh(r, "gpspipe -w -n 12 -x 10 2>/dev/null | grep -o '\"class\":\"TPV\"[^}]*\"mode\":[0-9]'"
                              " | tail -3; true", 25)
                fix = bool(re.search(r'"mode":[23]', g))
                _, lv = _status_shot(o, r, "status gps")
                st = _icon_state(lv["gps"])
                res[n] = {"fix": fix, "arrow": st, "level": lv["gps"]}
                if n == "x6200" and not fix:
                    raise Refused(f"x6200: no fix in gpsd's reports ({g.strip()[:80]!r}): the GPS not feeding it")
                if (st == "on") != fix:
                    raise Refused(f"{n}: the arrow reads {st} with {'a' if fix else 'no'} fix")
                s.confirm(str(res[n]))
        return True, f"the arrow follows gpsd's fix: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _cluster_link(r):
    """The radio's cluster link line (/tmp/cluster_link 'state|host:port|text'), host and port left out: why a link
    is down (a node said 'invalid callsign' to a call a test left, F/Q1TST, 12-05)"""
    link = oa.ssh(r, "cat /tmp/cluster_link 2>/dev/null; true").strip().split("|")
    return f"the link: {link[0]}: {link[-1][:80] if len(link) > 2 else ''}"


def t_status_dx(o):
    """The internet (the owner's word): on each radio's classic screen the Cluster app opened (113) starts the DX
    cluster's link under the radio's own callsign: within 90 s the DX icon in colour (connected) and 'spots [...]'
    from the remote; closed, the link stays (the app keeps it), the icon too"""
    H.owner_gate("internet", "the DX cluster's link over the internet (read only)")
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the Cluster app opened: the DX icon in colour, spots on the remote") as s:
                _classic(r)
                t0 = time.time()
                r.send("open 113")
                r.wait("the Cluster window", lambda: oa.win(r).lower().startswith("cluster"), 8)
                st, spots = None, 0
                while time.time() - t0 < 90:
                    p = oa.shot(o, r, "status dx")
                    st = _icon_state(_icon_level(p, "dx"))
                    with r.lock:
                        spots = sum(1 for at, x in list(r.lines) if at >= t0 and x.startswith("spots [")
                                    and x != "spots []")
                    if st == "on" and spots:
                        break
                    time.sleep(5.0)
                bench.close_apps(r)
                time.sleep(2.0)
                _, lv = _status_shot(o, r, "status dx after")
                res[n] = {"dx": st, "spots_lines": spots, "after_close": _icon_state(lv["dx"])}
                if st != "on" or not spots:
                    raise Refused(f"{n}: the cluster: DX icon {st}, spots lines {spots}; {_cluster_link(r)}")
                s.confirm(str(res[n]))
        return True, f"the DX icon in colour with the cluster connected: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- screen recording: main-screen-screen-rec-monitor, -sd-space, -saver-dark, settings-audio-screen-rec-file-length

REC_DIR = "/mnt/screenrec"


def _rec_files(r):
    return set(oa.ssh(r, f"ls {REC_DIR}/*.avi 2>/dev/null; true").split())


def _rec_press(o, r, pattern):
    """APP 3:6's Screen rec (or Stop rec) pressed on the classic screen; the time just before"""
    _classic(r)
    with _no_icon_menus(r):
        _group_page(r, "APP", "APP 3:6")
        t0 = time.time()
        _press_key_of(r, pattern)
    return t0


def _rec_start(o, r):
    t0 = _rec_press(o, r, r"^Screen rec")
    said = oa.wait_msg(r, t0, r"Screen rec on|SD card full|no SD card|Saving previous|Screen rec error", 8)
    return t0, said


def _rec_stop(o, r):
    return _rec_stop_t(o, r)[1]


def _rec_stop_t(o, r):
    """Stop rec pressed: (the time of the press, what the radio said). Getting back to APP 3:6 first can take a while
    (the classic screen looked for): a recording's length is from its start press to this one"""
    t0 = _rec_press(o, r, r"^Stop rec")
    return t0, oa.wait_msg(r, t0, r"^Saved|SD card full|error", 15)


def _rec_off(o, r):
    """A recording the test left going stopped (APP 3:6's button reads Stop rec while one goes)"""
    try:
        _classic(r)
        with _no_icon_menus(r):
            _group_page(r, "APP", "APP 3:6")
            if oa.fkey_of(r, r"^Stop rec"):
                t0 = time.time()
                _press_key_of(r, r"^Stop rec")
                oa.wait_msg(r, t0, r"^Saved|SD card|error", 15)
    except Refused as e:
        o.st.ev(f"{r.name}: a recording not stopped: {e}", "bad")


def _avi_closed(r, path):
    """'' when the recording at path was closed (avi_writer.c avi_close), else what is wrong. The radios' ffmpeg has
    no 'null' output and no MJPEG decoder (2026-12-05), so the file's frame is read instead: RIFF's size the file's
    less 8, the frame count in avih, the movi list, and idx1 right after it reaching the file's end, its last entry
    inside movi. A recording cut short has none of these patched (zeros) and no idx1"""
    q = shlex.quote(path)

    def hexread(cmd):
        return bytes.fromhex("".join(oa.ssh(r, f"{cmd} 2>/dev/null | od -An -tx1 -v; true", 30).split()))

    size = int((oa.ssh(r, f"wc -c < {q} 2>/dev/null; true").strip() or "0"))      # no stat on the radios
    head = hexread(f"head -c 512 {q}")
    le = lambda b, i: int.from_bytes(b[i:i + 4], "little")
    if len(head) < 64 or head[:4] != b"RIFF" or head[8:12] != b"AVI ":
        return f"no RIFF AVI header ({len(head)} bytes read of {size})"
    if le(head, 4) != size - 8:
        return f"RIFF size {le(head, 4)}, the file {size} (not patched: not closed)"
    a = head.find(b"avih")
    if a < 0 or le(head, a + 8 + 16) == 0:
        return "avih's frame count 0 (not patched)"
    m = head.find(b"LIST", head.find(b"hdrl"))
    while m >= 0 and head[m + 8:m + 12] != b"movi":
        m = head.find(b"LIST", m + 4)
    if m < 0:
        return "no movi list in the header"
    movi_size = le(head, m + 4)
    idx = m + 8 + movi_size
    ih = hexread(f"dd if={q} bs=4096 skip={idx // 4096} count=1 2>/dev/null | head -c {idx % 4096 + 8} | tail -c 8")
    if ih[:4] != b"idx1":
        return f"no idx1 after movi (at {idx}: {ih[:4]!r})"
    n = le(ih, 4)
    if idx + 8 + n != size or n == 0 or n % 16:
        return f"idx1 of {n} bytes at {idx}, the file {size}"
    last = hexread(f"tail -c 16 {q}")
    if le(last, 8) + le(last, 12) > movi_size:
        return f"idx1's last entry {le(last, 8)}+{le(last, 12)} past movi ({movi_size})"
    return ""


def _avi_frame_sums(r, path, times):
    """The video frames at times (s from the file's start) of a closed recording, read from its idx1 (each '00dc'
    chunk is one JPEG, avi_writer.c): [(md5, bytes, starts with a JPEG SOI), ...]. The radios' ffmpeg cannot decode
    MJPEG nor write a picture (2026-12-05)"""
    q = shlex.quote(path)

    def hexread(cmd):
        return bytes.fromhex("".join(oa.ssh(r, f"{cmd} 2>/dev/null | od -An -tx1 -v; true", 60).split()))

    le = lambda b, i: int.from_bytes(b[i:i + 4], "little")
    head = hexread(f"head -c 512 {q}")
    a = head.find(b"avih")
    us = le(head, a + 8) if a >= 0 else 0
    m = head.find(b"LIST", head.find(b"hdrl"))
    while m >= 0 and head[m + 8:m + 12] != b"movi":
        m = head.find(b"LIST", m + 4)
    if us <= 0 or m < 0:
        return []
    movi = m + 8                                    # the 'movi' fourcc: idx1's offsets count from it
    size = int((oa.ssh(r, f"wc -c < {q} 2>/dev/null; true").strip() or "0"))
    idx_at = m + 8 + le(head, m + 4)              # idx1 right after the movi list
    n = size - idx_at - 8
    ix = hexread(f"tail -c {n} {q}") if n > 0 else b""
    vids = [(le(ix, i + 8), le(ix, i + 12)) for i in range(0, len(ix) - 15, 16) if ix[i:i + 4] == b"00dc"]
    out = []
    for t in times:
        k = min(max(0, round(t * 1e6 / us)), len(vids) - 1) if vids else -1
        if k < 0:
            out.append(("", 0, False))
            continue
        off, ln = movi + vids[k][0] + 8, vids[k][1]
        cut = f"dd if={q} bs=4096 skip={off // 4096} count={(off % 4096 + ln) // 4096 + 1} 2>/dev/null | " \
              f"tail -c +{off % 4096 + 1} | head -c {ln}"
        got = oa.ssh(r, f"{cut} | md5sum; {cut} | head -c 2 | od -An -tx1; true", 60)
        md5 = (re.findall(r"^([0-9a-f]{32})\s", got, re.M) or [""])[0]
        out.append((md5, ln, "ff d8" in got))
    return out


def _rec_clean(r, before):
    new = sorted(_rec_files(r) - before)
    if new:
        oa.ssh(r, "rm -f " + " ".join(shlex.quote(x) for x in new))
    return new


def t_rec_monitor(o):
    """On each radio at once, a screen recording started and stopped (APP 3:6's Screen rec on the classic screen): the
    remote's moni (what the radio sends as its monitor) on the X6100 30 or more while recording and back after; on the
    X6200 its own Moni level all along. The recording removed after"""
    res = {}

    def one(n, r):
        before = _rec_files(r)
        m0 = int(r.state.get("moni") or 0)
        try:
            _, said = _rec_start(o, r)
            if "Screen rec on" not in said:
                raise Refused(f"{n}: the recording not started: {said!r}")
            time.sleep(3.0)
            m1 = int(r.state.get("moni") or 0)
            _rec_stop(o, r)
            time.sleep(2.0)
            m2 = int(r.state.get("moni") or 0)
        finally:
            _rec_off(o, r)
            new = _rec_clean(r, before)
        res[n] = {"moni": (m0, m1, m2), "files": len(new)}
        if n == "x6100" and (m1 < 30 or m2 != m0):
            raise Refused(f"x6100: moni {m0} before, {m1} recording (30 or more wanted), {m2} after ({m0} wanted)")
        if n == "x6200" and not (m0 == m1 == m2):
            raise Refused(f"x6200: moni {m0} before, {m1} recording, {m2} after (its own level all along wanted)")
        return res[n]

    try:
        H.in_parallel(o, one, wait=120)
        return True, f"the monitor while recording: the X6100's raised to 30 and back, the X6200's its own: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


FILLER = "/mnt/bench_filler"
# The card is FAT (/mnt vfat): files of 3.5 GB at most (its limit is 4 GB), their clusters allocated without writing
# them (FALLOC_FL_KEEP_SIZE: busybox's fallocate would write zeros, 29 GB of them). Held open while the test runs (FAT
# frees what lies past a file's size when its inode goes), removed by the holder itself when its time is up, so a run
# that dies leaves the card full 15 min at most
FILL_PY = ("import ctypes,os,sys,time\n"
           "n=int(sys.argv[1]);base=sys.argv[2]\n"
           "c=ctypes.CDLL(None,use_errno=True)\n"
           "fa=getattr(c,'fallocate64',None) or c.fallocate\n"
           "fa.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_longlong,ctypes.c_longlong]\n"
           "fds,names,k,bad=[],[],0,0\n"
           "while n>0 and not bad:\n"
           "    m=min(n,3500*1024*1024);p='%s.%d'%(base,k);names.append(p)\n"
           "    f=os.open(p,os.O_RDWR|os.O_CREAT,0o600);fds.append(f)\n"
           "    if fa(f,1,0,m)!=0: bad=ctypes.get_errno()\n"
           "    n-=m;k+=1\n"
           "print('ALLOCATED' if not bad else 'FAILED %d'%bad,flush=True)\n"
           "try:\n"
           "    time.sleep(int(sys.argv[3]))\n"
           "finally:\n"
           "    [os.remove(p) for p in names if os.path.exists(p)]\n")


def _free_mb(r):
    out = oa.ssh(r, "df -m /mnt | tail -1 | awk '{print $4}'").strip()
    return int(out) if out.isdigit() else -1


def _filler(r, leave_mb, hold_s=900):
    """A filler on the SD card taking all but leave_mb (allocated, not written: FALLOC_FL_KEEP_SIZE, held open by a
    process of its own); the space left after"""
    _filler_off(r)
    free = _free_mb(r)
    if free < 0:
        raise Refused(f"{r.name}: the SD card's free space not read")
    take = max(0, free - leave_mb) * 1024 * 1024
    oa.ssh(r, f"nohup python3 -c {shlex.quote(FILL_PY)} {take} {FILLER} {hold_s} < /dev/null > /tmp/bench_filler.log 2>&1 & "
              f"echo $! > /tmp/bench_filler.pid", 20)
    end = time.time() + 240
    while time.time() < end:
        log = oa.ssh(r, "cat /tmp/bench_filler.log 2>/dev/null; true")
        if "ALLOCATED" in log or "FAILED" in log:
            break
        time.sleep(2.0)
    if "ALLOCATED" not in log:
        _filler_off(r)
        raise Refused(f"{r.name}: the filler not allocated on the SD card ({log.strip()[:80]!r})")
    left = _free_mb(r)
    if left > leave_mb + 40:
        _filler_off(r)
        raise Refused(f"{r.name}: {left} MB left with the filler ({leave_mb} wanted): the card did not take it")
    return left


def _filler_off(r):
    oa.ssh(r, f"p=$(cat /tmp/bench_filler.pid 2>/dev/null); [ -n \"$p\" ] && kill $p 2>/dev/null; sleep 1; "
              f"rm -f {FILLER}.* /tmp/bench_filler.pid /tmp/bench_filler.log; true", 60)


def t_rec_sd_space(o):
    """On each radio at once: Screen rec with /mnt/screenrec on a RAM folder (mounted over it for the test): 'Screen
    rec: no SD card', nothing recorded; a filler on the SD card leaving 30 MB: 'SD card full', nothing recorded;
    leaving ~150 MB: it records, says 'SD card: about N min left' as N comes down, stops by itself at 50 MB ('SD card
    full, recording saved') with the file closed (_avi_closed: its sizes patched, its index whole). The filler, the folder's
    mount and the recording taken away"""
    # beyond the kind's word (the lead, 2026-11-28): this test's own risk needs the owner's own file
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_sd_fill")):
        raise Refused("needs the owner's word: each radio's SD card filled to 30 MB free for a few minutes (owner_ok_sd_fill not there)")
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        before = _rec_files(r)
        mounted = False
        try:
            oa.ssh(r, f"mkdir -p {REC_DIR}; mount -t tmpfs -o size=8m bench_rec {REC_DIR} && echo MOUNTED; true")
            mounted = "bench_rec" in oa.ssh(r, f"grep ' {REC_DIR} ' /proc/mounts; true")
            if not mounted:
                raise Refused(f"{n}: the RAM folder not mounted over {REC_DIR}")
            _, said = _rec_start(o, r)
            out["ram"] = said
            if "no SD card" not in said:
                raise Refused(f"{n}: on a RAM folder Screen rec said {said!r}, not 'Screen rec: no SD card'")
            oa.ssh(r, f"umount {REC_DIR}; true")
            mounted = False
            left = _filler(r, 30)
            _, said = _rec_start(o, r)
            out["full"] = {"left_mb": left, "said": said}
            if "SD card full" not in said:
                raise Refused(f"{n}: {left} MB left: Screen rec said {said!r}, not 'SD card full'")
            left = _filler(r, 150)
            t0, said = _rec_start(o, r)
            if "Screen rec on" not in said:
                raise Refused(f"{n}: {left} MB left: the recording not started ({said!r})")
            stop = oa.wait_msg(r, t0, r"SD card full, recording saved", 720)     # 100 MB at 15-45 MB a minute
            lows = [m for m in oa.msgs_since(r, t0) if re.search(r"about \d+ min left", m)]
            mins = [int(re.search(r"about (\d+) min", m).group(1)) for m in lows]
            new = sorted(_rec_files(r) - before)
            check = _avi_closed(r, new[-1]) if new else "no file"
            out["low"] = {"left_mb": left, "warnings": mins, "stop": stop, "file": len(new), "closed": check or "yes"}
            if not mins or mins != sorted(mins, reverse=True) or len(set(mins)) < 2:
                raise Refused(f"{n}: the low-space notices {mins} (N coming down, each minute, wanted)")
            if not new or check:
                raise Refused(f"{n}: the auto-stopped recording: files {new}, not closed: {check[:120]}")
            return out
        finally:
            if mounted:
                oa.ssh(r, f"umount {REC_DIR}; true")
            _rec_off(o, r)
            _filler_off(r)
            _rec_clean(r, before)

    try:
        H.in_parallel(o, one, wait=1300)
        return True, f"Screen rec's SD card checks, notices and auto-stop on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_rec_saver_dark(o):
    """On each radio at once: Screensaver 1 min, a screen recording started, then no remote client for 3 min (the
    bench's link closed): every dump of the screen shows the GUI, no rain; then Screen off (the web Display page's
    screen_off_always, the panel dark: bl_power 1) for 6 s, still with no client; the recording stopped: two of its
    frames from the dark seconds differ (the GUI was drawn into the file). Settings, recording put back"""
    import suite_cover_a as ca
    res = {}

    def one(n, r):
        h, out = r.host, res.setdefault(n, {})
        d0 = _saver_ready(h)
        before = _rec_files(r)
        try:
            ca.disp_set(h, "screen_saver_min", 1)
            ca.disp_set(h, "screen_saver", 1)
            t_rec, said = _rec_start(o, r)
            if "Screen rec on" not in said:
                raise Refused(f"{n}: the recording not started: {said!r}")
            # the GUI's still parts on the screen the recording runs on (APP 3:6 on the classic screen), its pop-up
            # gone: taken before the start (the Sentry) every dump differed, 0.03 kept from the first (12-05)
            time.sleep(4.0)
            mask, pre = _mask(h)
            with _alone(o, n, "a recording keeps the screensaver away: no remote client"):
                kept = []
                t0 = time.time()
                while time.time() - t0 < 180:
                    k = _rain_kept(h, mask, pre)
                    if k is not None:
                        kept.append(round(k, 2))
                    time.sleep(15.0)
                ca.disp_set(h, "screen_off_always", 1)
                time.sleep(1.5)
                dark = ca.light(h)
                t_d0 = time.time()
                time.sleep(6.0)
                ca.disp_set(h, "screen_off_always", 0)
                time.sleep(1.5)
            _rec_stop(o, r)
            new = sorted(_rec_files(r) - before)
            if not new:
                raise Refused(f"{n}: no recording file")
            a, b = t_d0 - t_rec + 1.0, t_d0 - t_rec + 4.5
            fr = [x for x in _avi_frame_sums(r, new[-1], (a, b)) if x[0] and x[2]]     # JPEGs from its index
            sums = [x[0] for x in fr]
            sizes = [x[1] for x in fr]
            out.update({"kept": kept, "dark": dark, "frames": {"md5": [x[:8] for x in sums], "bytes": sizes}})
            if not kept or min(kept) < 0.6:
                raise Refused(f"{n}: recording with no client the screen's dumps kept {kept} of the GUI (no rain "
                              f"wanted)")
            if dark[1] != 1:
                raise Refused(f"{n}: Screen off: the backlight {dark} (dark wanted)")
            if len(sums) < 2 or sums[0] == sums[1] or min(sizes or [0]) < 5000:
                raise Refused(f"{n}: the frames from the dark seconds: {out['frames']} (two different pictures of the "
                              f"GUI wanted)")
            return out
        finally:
            ca.disp_back(h, d0, ("screen_saver", "screen_saver_min", "screen_off_always"))
            _rec_off(o, r)
            _rec_clean(r, before)

    try:
        o.changing += 1
        try:
            H.in_parallel(o, one, wait=420)
        finally:
            o.changing -= 1
        return True, f"recording: no screensaver, the GUI drawn into the file while dark: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _split_row(o, r):
    _settings(o, r, "Audio")
    return _walk(o, r, "File length", most=20)


def t_rec_split(o):
    """On each radio at once: Settings > Audio > SCREEN REC > File length set to 5 min (the MFK walked to it, params.db
    screen_rec_split 4); a recording of 11 min: three files 5 min apart by their names, Stop says 'Saved 3 files'.
    File length as found, the files removed"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        s0 = int(_param(r, "screen_rec_split", "0"))
        before = _rec_files(r)
        try:
            _split_row(o, r)
            _choose(r, 4 - s0, settle=1.2)
            _settings_close(r)
            got = _wait_param(r, "screen_rec_split", lambda v: str(v) == "4", 8, "0")
            if str(got) != "4":
                raise Refused(f"{n}: File length 5 min: params.db screen_rec_split {got}")
            _, said = _rec_start(o, r)
            if "Screen rec on" not in said:
                raise Refused(f"{n}: the recording not started: {said!r}")
            time.sleep(660)
            stop = _rec_stop(o, r)
            new = sorted(_rec_files(r) - before)
            when = []
            for f in new:
                m = re.search(r"(\d{8})-(\d{6})\.avi$", f)
                if m:
                    when.append(time.mktime(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")))
            gaps = [round(b - a) for a, b in zip(when, when[1:])]
            out.update({"files": len(new), "gaps_s": gaps, "stop": stop})
            if len(new) != 3 or any(abs(g - 300) > 8 for g in gaps) or not re.search(r"Saved 3 files", stop):
                raise Refused(f"{n}: 11 min at 5 min a file: {len(new)} files, {gaps} s apart, Stop said {stop!r}")
            return out
        finally:
            _rec_off(o, r)
            _rec_clean(r, before)
            now = int(_param(r, "screen_rec_split", "0"))
            if now != s0:
                try:
                    _split_row(o, r)
                    _choose(r, s0 - now, settle=1.2)
                except Refused as e:
                    o.st.ev(f"{n}: File length not put back: {e}", "bad")
            _settings_close(r)

    try:
        H.in_parallel(o, one, wait=900)
        return True, f"a new file every 5 min, Stop counts them, on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- radio-core-knob-agc-step-pre ----

AGC_I, PRE_I, ATT_I = 55, 56, 57    # cfg/encoder_bind_types.h: CTRL_AGC, CTRL_PRE, CTRL_ATT (the binds by position)


def _knob_lines(o, r, label):
    p = oa.shot(o, r, label)
    return oa.squash(oa.ocr(p, box=KNOB_BOX, psm=6, scale=3, stretch=True) + " " + oa.ocr(p, box=KNOB_BOX, psm=11))


def _mfk_pick(o, r, word):
    """The MFK on the control word (bound to it): pressed to choose, turned till its knob line names it, pressed again
    to change it"""
    import suite_cover_b as cb
    cb.ctap(r, "MFK", gap=0.6)
    try:
        seen = []
        for k in range(24):
            # the remote's cfg? mfk_ctrl ("Name: value (edit|choose)", from 11-29); the knob line's OCR on a GUI
            # without it (the line is drawn dim over the scale: 'never named AGC' on both, 12-04)
            try:
                now = str(oa.cfg(r, "mfk_ctrl"))
                seen.append(now.split(":")[0])
                if now.split(":")[0].strip().lower() == word.lower():
                    return k
            except Refused:
                if oa.squash(word) in _knob_lines(o, r, f"mfk choosing {word} {k}"):
                    return k
            r.send("knob mfk 1")
            time.sleep(0.6)
        raise Refused(f"{r.name}: the MFK's controls never named {word} (saw {list(dict.fromkeys(seen))})")
    finally:
        cb.ctap(r, "MFK", gap=0.8)


def t_knob_agc_step(o):
    """On each radio's classic screen at once, AGC, PRE and ATT bound to the MFK (encoder_bind), Knob info on: AGC on
    the MFK: +6 detents stop at Auto, -8 at Off; PRE and ATT on it switch with a detent and back; DFL's Step on the
    MFK: up to the top of Tuning steps (100 kHz as the radio comes), down to the bottom (10 Hz). AGC, PRE, ATT, the
    step and the binds as found, the MFK on Spectrum Zoom"""
    from orch_cov_look import _shown
    res = {}

    def one(n, r):
        import suite_cover_b as cb
        out = res.setdefault(n, {})
        _classic(r)
        _shown(r)
        b0 = oa.cfg(r, "encoder_bind")
        binds = list(b0.ljust(65, "_"))
        for i in (AGC_I, PRE_I, ATT_I):
            binds[i] = "M"
        keep = {k: int(r.state.get(k) or 0) for k in ("agc", "pre", "att", "step")}
        lo, hi = int(oa.cfg(r, "freq_step_lo")), int(oa.cfg(r, "freq_step_hi"))
        steps = (10, 100, 500, 1000, 5000, 10000, 25000, 100000)    # cfg/freq_steps.c
        try:
            with oa.cfg_kept(r, {"encoder_bind": "".join(binds), "knob_info": 1, "knob_press_next": 0}):
                time.sleep(0.8)
                _mfk_pick(o, r, "AGC")
                r.send("knob mfk 6")
                time.sleep(1.0)
                top = int(r.state.get("agc", -1))
                r.send("knob mfk -8")
                time.sleep(1.0)
                bottom = int(r.state.get("agc", -1))
                out["agc"] = (top, bottom)
                if top != 3 or bottom != 0:
                    raise Refused(f"{n}: AGC on the MFK: +6 stopped at {top} (Auto 3 wanted), -8 at {bottom} (Off 0)")
                for word, key in (("PRE", "pre"), ("ATT", "att")):
                    _mfk_pick(o, r, word)
                    v0 = int(r.state.get(key) or 0)
                    r.send("knob mfk 1")
                    time.sleep(1.0)
                    v1 = int(r.state.get(key) or 0)
                    r.send("knob mfk 1")
                    time.sleep(1.0)
                    v2 = int(r.state.get(key) or 0)
                    out[key] = (v0, v1, v2)
                    if v1 == v0 or v2 != v0:
                        raise Refused(f"{n}: {word} on the MFK: {v0} -> {v1} -> {v2} (switched and back wanted)")
                cb.ctap(r, "DFL", gap=0.8)          # DFL's one page: Filter low, high, BW, Step
                _press_key_of(r, r"^Step")
                r.send("knob mfk 12")
                time.sleep(1.2)
                s_top = int(r.state.get("step") or 0)
                r.send("knob mfk -12")
                time.sleep(1.2)
                s_bot = int(r.state.get("step") or 0)
                out["step"] = (s_top, s_bot, steps[hi], steps[lo])
                if s_top != steps[hi] or s_bot != steps[lo]:
                    raise Refused(f"{n}: Step on the MFK stopped at {s_top} and {s_bot} ({steps[hi]} and {steps[lo]} "
                                  f"wanted)")
            return out
        finally:
            bench.ensure(r, {k: keep[k] for k in ("agc", "pre", "att")})
            bench.ensure(r, {"step": keep["step"]})
            try:
                if cb.on_classic(r):
                    _group_page(r, "GEN", "MFK 1:4")
                    _press_key_of(r, r"^Spectrum")
            except Refused as e:
                o.st.ev(f"{n}: the MFK not put back on Spectrum Zoom: {e}", "bad")

    try:
        H.in_parallel(o, one, wait=240)
        return True, f"AGC, PRE, ATT and Step on the MFK, stopping at their ends: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- radio-core-x6100-lock-hold-restart ----

def t_lock_hold(o):
    """The X6100's LOCK held (its link fresh first): the countdown 'Keep holding LOCK to restart' said; let go at once:
    'LOCK let go: no restart', no restart (the GUI the same process, the base's meter readings going on), the dial
    lock as it was. The full restart (on battery it powers the radio off) is not done"""
    # beyond the kind's word (the lead, 2026-11-28): this test's own risk needs the owner's own file
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_lock_hold")):
        raise Refused("needs the owner's word: the X6100's LOCK held to its restart countdown (a lost release restarts the base, off on battery) (owner_ok_lock_hold not there)")
    res = {}
    r = o.r["x6100"]
    try:
        with o.step("x6100: LOCK held to the countdown, let go: no restart") as s:
            _classic(r)
            pid0 = oa.ssh(r, "pidof x6100_gui; true").strip()
            ul0 = int(r.state.get("ulock") or 0)
            if r.stale(0.6):
                raise Refused("x6100: its link stalled just now: LOCK not held (a late release would restart it)")
            r.take_control()
            t0 = time.time()
            r.send("key LOCK 1")
            try:
                said = oa.wait_msg(r, t0, r"Keep holding LOCK to restart", 3.0)
            finally:
                r.send("key LOCK 0")
            held = round(time.time() - t0, 2)
            let = oa.wait_msg(r, t0, r"LOCK let go: no restart", 4.0)
            t1 = time.time()
            time.sleep(3.0)
            with r.lock:
                meters = sum(1 for at, x in list(r.lines) if at >= t1 and x.startswith("m "))
            pid1 = oa.ssh(r, "pidof x6100_gui; true").strip()
            res = {"said": said, "held_s": held, "let_go": let, "meters_3s": meters, "same_gui": pid0 == pid1,
                   "dial_lock": (ul0, int(r.state.get("ulock") or 0))}
            if pid0 != pid1 or meters < 10 or res["dial_lock"][0] != res["dial_lock"][1]:
                raise Refused(f"x6100: after LOCK let go: {res}")
            s.confirm(str(res))
        return True, f"LOCK's countdown said, let go before its end: no restart: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- radio-core-band-default-mode ----

# (band id, a frequency in it, the mode the GUI gives it with none saved: settings_manager.cpp default_mode and
# resolve_default_mode): 60 m USB though under 10 MHz, 80 m LSB, 15 m USB, a broadcast band AM
HAM_DEFAULTS = [(13, 5357000, 2), (2, 3700000, 0), (9, 21200000, 2), (105, 11800000, 6)]
X6200_DEFAULTS = [(112, 100000000, 9), (113, 125000000, 6)]      # FM broadcast WFM, the airband AM


def t_band_default(o):
    """Bands with no mode saved (VFO A's row taken out of params.db while the radio is elsewhere, put back after;
    Mode from the band plan off): both radios entering 60 m (5.357) open in USB, 80 m LSB, 15 m USB, 25 m broadcast AM;
    the X6200 alone (the X6100 waiting, declared apart) 100 MHz in WFM and 125 MHz in AM. Rows and settings as found"""
    res, saved = {}, []

    def take_out(r, band):
        v = _band_row(r, band, "vfoa_mode")
        saved.append((r, band, v))
        oa.ssh(r, f"sqlite3 -cmd '.timeout 3000' /mnt/params.db \"delete from band_params where bands_id={band} and "
                  f"name='vfoa_mode'\"; true")

    def put_back():
        time.sleep(bench.DB_SETTLE_S)
        for r, band, v in saved:
            q = (f"insert or replace into band_params(bands_id,name,val) values({band},'vfoa_mode',{v})" if v is not None
                 else f"delete from band_params where bands_id={band} and name='vfoa_mode'")
            oa.ssh(r, f"sqlite3 -cmd '.timeout 3000' /mnt/params.db \"{q}\"; true")
        saved.clear()

    try:
        for _, r in _both(o):                       # a copy first, though every row taken out is put back
            oa.ssh(r, "mkdir -p /mnt/bench_backups && sqlite3 -cmd '.timeout 3000' /mnt/params.db "
                      "\".backup /mnt/bench_backups/params-band-default.db\"", 30)
        with contextlib.ExitStack() as stack:
            for _, r in _both(o):
                stack.enter_context(oa.cfg_kept(r, {"mode_from_plan": 0}))
            with o.step("both on 14.200 USB (away from the bands to try)"):
                oa.align(o, 14200000, 2)
            for band, f, want in HAM_DEFAULTS:
                with o.step(f"band {band}: no mode saved, both to {f / 1e6:g} MHz: mode {want} on both") as s:
                    for _, r in _both(o):
                        take_out(r, band)
                    o.both({"freq": f})
                    time.sleep(1.5)
                    got = {n: int(r.state.get("mode", -1)) for n, r in _both(o)}
                    res[f"{f / 1e6:g}"] = got
                    oa.align(o, 14200000, 2)
                    put_back()
                    if any(v != want for v in got.values()):
                        raise Refused(f"{f / 1e6:g} MHz with no mode saved: {got} ({want} wanted)")
                    s.confirm(str(got))
            x = _x62(o)
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "band-default: the X6200 alone on FM broadcast and the airband (the X6100 cannot tune)"):
                o.changing += 1
                try:
                    for band, f, want in X6200_DEFAULTS:
                        with o.step(f"x6200: band {band}, no mode saved, {f / 1e6:g} MHz: mode {want}") as s:
                            take_out(x, band)
                            bench.ensure(x, {"freq": f})
                            time.sleep(1.5)
                            got = int(x.state.get("mode", -1))
                            res[f"x6200 {f / 1e6:g}"] = got
                            bench.ensure(x, {"freq": 14200000, "mode": 2})
                            put_back()
                            if got != want:
                                raise Refused(f"x6200 at {f / 1e6:g} MHz with no mode saved: mode {got} ({want} wanted)")
                            s.confirm(f"mode {got}")
                finally:
                    bench.ensure(x, {"freq": 14200000, "mode": 2})
                    o.changing -= 1
        return True, f"bands with no mode saved open in their default mode: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            oa.align(o, 14200000, 2)
        except Refused:
            pass
        put_back()
        oa.home_both(o)


# ---- settings-audio-speaker-mode, settings-audio-play-rec-gain ----

def t_speaker_mode(o):
    """On each radio at once: Settings > Audio > RX AUDIO > Speaker mode (the MFK walked to its switch) pressed:
    params.db's spmode changes; pressed again: as found. The remote's spk (the RX volume the radio sends) said beside
    it"""
    res = {}

    def one(n, r):
        sp0 = str(_param(r, "spmode", "0"))
        spk0 = r.state.get("spk")
        try:
            _settings(o, r, "Audio")
            _walk(o, r, "Speaker mode", most=30, label="speaker mode row")
            oa.press(r, "MFK", SET, rest=1.0)
            sp1 = str(_wait_param(r, "spmode", lambda v: str(v) != sp0, 8, "0"))
            spk1 = r.state.get("spk")
            oa.press(r, "MFK", SET, rest=1.0)
            sp2 = str(_wait_param(r, "spmode", lambda v: str(v) == sp0, 8, "0"))
        finally:
            _settings_close(r)
        res[n] = {"spmode": (sp0, sp1, sp2), "spk": (spk0, spk1)}
        if sp1 == sp0 or sp2 != sp0:
            raise Refused(f"{n}: Speaker mode pressed twice: params.db spmode {sp0} -> {sp1} -> {sp2}")
        return res[n]

    try:
        H.in_parallel(o, one, wait=180)
        return True, f"Speaker mode switched and back on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


REC_GAIN_DB = 6
RMS_PY = ("import wave,array,math,sys\n"
          "w=wave.open(sys.argv[1]);a=array.array('h',w.readframes(w.getnframes()))\n"
          "print(math.sqrt(sum(x*x for x in a)/max(1,len(a))))\n")


REC_LS = "ls /mnt/rec/*.mp3 /mnt/rec/*.wav 2>/dev/null; true"     # the Recorder's takes: REC_<date>_<time>.mp3


def _recorder_take(o, r, secs=5.0):
    """A Recorder (105) recording of secs of the receiver's audio: its RMS (16-bit; an MP3, as recorder.c makes them,
    decoded by the radio's mpg123 first), the file removed"""
    names = ("Recorder",)
    before = set(oa.ssh(r, REC_LS).split())
    r.send("open 105")
    r.wait("the Recorder window", lambda: oa.win(r).lower().startswith("recorder"), 8)
    try:
        oa.press_label(r, r"^Rec$", names, rest=secs)
        oa.press_label(r, r"^Rec Stop", names, rest=1.5)
    finally:
        bench.close_apps(r)
    new = sorted(set(oa.ssh(r, REC_LS).split()) - before)
    if not new:
        raise Refused(f"{r.name}: the Recorder made no file")
    f, wav = shlex.quote(new[-1]), "/tmp/bench_rec_take.wav"
    try:
        dec = f"mpg123 -q -w {wav} {f} && " if new[-1].endswith(".mp3") else f"cp {f} {wav} && "
        out = oa.ssh(r, f"{dec}python3 -c {shlex.quote(RMS_PY)} {wav}; rm -f {wav}", 60).strip()
    finally:
        oa.ssh(r, "rm -f " + " ".join(shlex.quote(x) for x in new))
    try:
        return float(out.split()[-1])
    except (ValueError, IndexError):
        raise Refused(f"{r.name}: the recording's RMS not read ({out[:80]!r})")


def t_play_rec_gain(o):
    """On each radio at once (both on 14.200 USB, the receiver's own noise): a Recorder take; Settings > Audio's Rec
    gain +6 (the MFK walked to the row's right slider): params.db rec_gain_db_f follows what the codec took; a second
    take's RMS scaled by that change, within 2 dB (the X6100's board names no capture mixer, BOARD_MIXER_REC NULL: its
    setting is saved as asked, and this says whether its recording follows); Play gain +3 (the left slider):
    play_gain_db_f follows. Both sliders back, as found"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        p0 = float(_param(r, "play_gain_db_f", "0") or 0)
        g0 = float(_param(r, "rec_gain_db_f", "0") or 0)
        moved = {}
        try:
            a = _recorder_take(o, r)
            _settings(o, r, "Audio")
            _walk(o, r, "Play", most=8, nth=2)          # the row's right slider: Rec
            _slide(r, REC_GAIN_DB)
            moved["rec"] = REC_GAIN_DB
            g1 = float(_wait_param(r, "rec_gain_db_f", lambda v: v is not None and abs(float(v) - g0) > 0.05, 8,
                                   str(g0)) or 0)
            _walk(o, r, "Play", most=3, step=-1, nth=2)     # back from Rec: Play
            _slide(r, 3)
            moved["play"] = 3
            p1 = float(_wait_param(r, "play_gain_db_f", lambda v: v is not None and abs(float(v) - p0) > 0.05, 8,
                                   str(p0)) or 0)
            _settings_close(r)
            b = _recorder_take(o, r)
            ratio = 20 * math.log10(max(b, 1e-6) / max(a, 1e-6))
            out.update({"rec_gain": (g0, g1), "play_gain": (p0, p1), "rms": (round(a, 1), round(b, 1)),
                        "rms_db": round(ratio, 1)})
            if abs(p1 - p0) < 0.5:
                raise Refused(f"{n}: Play gain +3: play_gain_db_f {p0} -> {p1}")
            if abs(ratio - (g1 - g0)) > 2.0:
                raise Refused(f"{n}: Rec gain {g0} -> {g1} dB: the recording's level changed {ratio:.1f} dB")
            return out
        finally:
            try:
                if moved:
                    _settings(o, r, "Audio")
                    _walk(o, r, "Play", most=8, nth=1)
                    if "play" in moved:
                        _slide(r, -moved["play"])
                    if "rec" in moved:
                        _walk(o, r, "Play", most=3, nth=2)
                        _slide(r, -moved["rec"])
            except Refused as e:
                o.st.ev(f"{n}: Play/Rec gain not put back: {e}", "bad")
            _settings_close(r)

    try:
        oa.align(o, 14200000, 2)
        H.in_parallel(o, one, wait=300)
        return True, f"Play and Rec gain set, the recording's level following Rec gain: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- the owner's eyes and ears: settings-audio-boot-sound, settings-display-buttons-brightness, settings-audio-vox ----

def _ask_owner(o, n, r, question, secs=240):
    """The owner's yes or no at the radio: the banner asks it, VOL one click up is yes, one down no (the volume at 3
    first, put back after; the click the owner's own claim, not taken back meanwhile)"""
    v0 = int(r.state.get("vol") or 0)
    bench.ensure(r, {"vol": 3})
    o.own_local += 1
    try:
        r.send(f"banner OWNER: {question} VOL up=YES down=NO"[:100])
        end = time.time() + secs
        while time.time() < end:
            v = int(r.state.get("vol", 3))
            if v != 3:
                return v > 3
            time.sleep(0.3)
        raise Refused(f"{n}: no answer from the owner in {secs} s ({question})")
    finally:
        o.own_local -= 1
        r.send(_keep_banner(o))
        r.take_control()
        bench.ensure(r, {"vol": v0})


def t_boot_sound(o):
    """The owner at the radio: Boot sound CQ CQ (cfg boot_sound 1, the speaker on): params.db's row says it; the owner
    asked to restart the radio (x6x00-reboot, theirs to do) and to listen: back up, asked whether CQ CQ in CW came with
    the boot logo. Each radio in turn; Boot sound as found"""
    H.owner_gate("hands", "the owner restarts each radio and listens for the boot sound")
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            with oa.cfg_kept(r, {"boot_sound": 1, "speaker_off": 0}):
                with o.step(f"{n}: Boot sound CQ CQ saved; the owner restarts it and listens") as s:
                    time.sleep(bench.DB_SETTLE_S)
                    row = _param(r, "boot_sound")
                    if str(row) != "1":
                        raise Refused(f"{n}: params.db boot_sound reads {row!r} (1 wanted)")
                    r.send(f"banner OWNER: restart this {n.upper()} (x6x00-reboot), listen for CQ CQ in CW"[:100])
                    pid0 = oa.ssh(r, "pidof x6100_gui; true").strip()
                    o.planned[n] = "planned: the owner restarts the radio for its boot sound"
                    try:
                        end = time.time() + 300
                        while time.time() < end and not r.stale(5):
                            time.sleep(1.0)
                        if not r.stale(5):
                            raise Refused(f"{n}: not restarted within 5 min")
                        t0 = time.time()
                        while True:
                            try:
                                oc._reconnect(o, n, "after the owner's restart")
                                break
                            except Refused:
                                if time.time() - t0 > 360:
                                    raise
                    finally:
                        o.planned.pop(n, None)
                    pid1 = oa.ssh(r, "pidof x6100_gui; true").strip()
                    heard = _ask_owner(o, n, r, "did CQ CQ in CW play with the boot logo?")
                    res[n] = {"row": row, "restarted": pid0 != pid1, "heard": heard}
                    if not heard:
                        raise Refused(f"{n}: the owner heard no boot sound ({res[n]})")
                    s.confirm(str(res[n]))
        return True, f"the boot sound heard at each radio's start: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_buttons_light(o):
    """The owner looking at the radio: Buttons brightness (the web Display page's bright_buttons) Always Off, Always
    On, Temporarily On each set and read back (params.db brightness_buttons), the owner asked whether the key lights
    are so. Each radio in turn; as found"""
    H.owner_gate("hands", "the owner looks at the radios' key lights")
    import suite_cover_a as ca
    res = {}
    try:
        for n, r in _both(o):
            d0 = ca.disp(r.host)
            out = res[n] = {}
            try:
                for v, what in ((0, "key lights OFF?"), (1, "key lights ON?"),
                                (2, "key lights ON now and OFF when the screen dims?")):
                    with o.step(f"{n}: Buttons brightness {v}: the owner sees the {what}") as s:
                        if ca.disp_set(r.host, "bright_buttons", v) != 200:
                            raise Refused(f"{n}: the Display page refused bright_buttons {v}")
                        time.sleep(bench.DB_SETTLE_S)
                        row = _sql(r, "select val from params where name='brightness_buttons'")
                        yes = _ask_owner(o, n, r, what)
                        out[v] = {"row": row, "owner": yes}
                        if str(row) != str(v) or not yes:
                            raise Refused(f"{n}: Buttons brightness {v}: params.db {row!r}, the owner said "
                                          f"{'yes' if yes else 'no'}")
                        s.confirm(str(out[v]))
            finally:
                ca.disp_back(r.host, d0, ("bright_buttons",))
        return True, f"the key lights as each choice says, the owner's eyes: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _vox(sender, listener):
    def fn(o):
        H.owner_gate("hands", f"someone speaking into the {sender.upper()}'s microphone (VOX)")
        S = o.r[sender]
        res = {}

        def body(watch):
            for delay in (1000, 2000):
                with oa.cfg_kept(S, {"vox_en": 1, "vox_gain": 50, "vox_ag": 0, "vox_delay": delay}):
                    S.send(f"banner OWNER: say TEST once into the {sender.upper()} microphone now"[:100])
                    t0 = time.time()
                    S.wait("VOX keyed by the voice", lambda: S.tx or bool(watch.why), 120)
                    if watch.why:
                        raise Refused(watch.why)
                    on = time.time()
                    S.wait("VOX let go after its Delay", lambda: not S.tx or bool(watch.why), 30)
                    res[delay] = {"keyed_after_s": round(on - t0, 1), "over_s": round(time.time() - on, 1)}
                S.send(_keep_banner(o))
                time.sleep(2.0)
        try:
            H.over(o, sender, listener, 14200000, 2, f"scr-vox {sender}>{listener}", body)
            a, b = res.get(1000), res.get(2000)
            if not a or not b:
                return False, f"VOX overs: {res}", res
            if a["over_s"] < 0.9 or b["over_s"] < 1.9 or b["over_s"] < a["over_s"] + 0.5:
                return False, f"VOX's Delay not followed: over {a['over_s']} s at 1 s, {b['over_s']} s at 2 s", res
            return True, f"VOX keyed by the voice and let go after its Delay: {res}", res
        except Refused as e:
            return False, str(e), res
        finally:
            S.send(_keep_banner(o))
            oa.home_both(o)
    return fn


# ---- Settings > Display: needle lamp, waterfall levels, decoder text, broadcast names, birdies, cluster overlay ----

def t_needle_lamp(o):
    """On each radio's classic screen with the needle (S-meter type Needle), in the Classic theme (set live by cfg
    theme_name): Needle lamp on (the web Display page's smeter_lamp) lights the dial behind the needle, off leaves it
    dark: the S-meter's lit share and colours change more than they do by themselves. In the Sentry theme the lamp
    leaves the dial as it is (smeter.c: the Sentry keeps its own amber dial; the bench's radios run it, and the lamp
    was judged there till 12-05). Theme and settings as found"""
    import orch_cable as oc
    import orch_cov_p_look as pl
    import suite_cover_a as ca
    from orch_cov_look import _rgb_diff
    res = {}

    def lamp_pair(n, r, tag):
        with oc.disp_kept(r, {"smeter_needle": 1, "smeter_lamp": 1}):
            time.sleep(1.5)
            a1 = oa.shot(o, r, f"needle lamp on {tag}")
            time.sleep(0.6)
            a2 = oa.shot(o, r, f"needle lamp on b {tag}")
            ca.disp_set(r.host, "smeter_lamp", 0)
            time.sleep(1.5)
            b = oa.shot(o, r, f"needle lamp off {tag}")
        alone, moved = _rgb_diff(a1, a2, METER_BOX), _rgb_diff(a2, b, METER_BOX)
        return {"lit_on": round(_lit(a2, METER_BOX, 80), 3), "lit_off": round(_lit(b, METER_BOX, 80), 3),
                "changed": round(moved, 3), "alone": round(alone, 3)}

    try:
        for n, r in _both(o):
            out = res[n] = {}
            _classic(r)
            theme0 = pl._theme_now(r)
            try:
                with o.step(f"{n}: Classic theme: the needle, its lamp on then off") as s:
                    pl._theme_set(r, "Classic")
                    _classic(r)
                    c = out["classic"] = lamp_pair(n, r, "classic")
                    if c["lit_on"] < c["lit_off"] + 0.05 or c["changed"] < max(0.03, 3 * c["alone"]):
                        raise Refused(f"{n}: Classic theme: Needle lamp on/off: {c}")
                    s.confirm(str(c))
                with o.step(f"{n}: Sentry theme: the lamp leaves its dial as it is") as s:
                    pl._theme_set(r, "Sentry")
                    _classic(r)
                    t = out["sentry"] = lamp_pair(n, r, "sentry")
                    if abs(t["lit_on"] - t["lit_off"]) > 0.02 or t["changed"] > max(0.02, 3 * t["alone"]):
                        raise Refused(f"{n}: Sentry theme: the lamp changed its dial: {t}")
                    s.confirm(str(t))
            finally:
                pl._theme_back(o, n, r, theme0)
        return True, f"the needle lamp lights the dial in Classic, the Sentry's dial its own, on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _spec_floor(r, secs=3.0):
    """The median of r's spectrum bins over its frames of the last secs (dB, the waterfall's own scale); None with none"""
    t0 = time.time() - secs
    vals = sorted(x for at, _, _, v in list(r.r.spectra) if at >= t0 and v for x in v)
    return vals[len(vals) // 2] if vals else None


def t_wf_levels(o):
    """On each radio's classic screen (the flat waterfall at speed 5): Auto level with offset -10 dB, then +10 dB (the
    web Display page): the waterfall brighter at +10; manual levels (auto off, the band's grid_min/grid_max through the
    remote's cfg) set by the floor its spectrum frames show: Min 12 dB under it, Max 36 over (lit) brighter than Min 30
    over it, Max 82 over (dark). Fixed levels (-127/-79 against -85/-33) fit a floor near -115 (12-05: PRE on, zoom x1);
    the X6100 with PRE off at zoom x8 shows its floor under -127, and both were dark (12-07). All as found"""
    import orch_cable as oc
    import suite_cover_a as ca
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: Auto level's offset -10 then +10 dB; manual Min/Max low then high") as s:
                _classic(r)
                with oc.disp_kept(r, {"auto_level": 1, "auto_level_offset": -100, "wf_speed": 5, "wf_3d": 0}):
                    time.sleep(10.0)
                    lo = _mean(oa.shot(o, r, "wf auto -10"), WF_BOX)
                    ca.disp_set(r.host, "auto_level_offset", 100)
                    time.sleep(10.0)
                    hi = _mean(oa.shot(o, r, "wf auto +10"), WF_BOX)
                    ca.disp_set(r.host, "auto_level", 0)
                    fl = _spec_floor(r)
                    if fl is None:
                        raise Refused(f"{n}: no spectrum frames to set the manual levels by")
                    lit, dim = (fl - 12, fl + 36), (fl + 30, fl + 82)
                    with oa.cfg_kept(r, {"grid_min": lit[0], "grid_max": lit[1]}):
                        time.sleep(10.0)
                        bright = _mean(oa.shot(o, r, f"wf manual {lit[0]} {lit[1]}"), WF_BOX)
                    with oa.cfg_kept(r, {"grid_min": dim[0], "grid_max": dim[1]}):
                        time.sleep(10.0)
                        dark = _mean(oa.shot(o, r, f"wf manual {dim[0]} {dim[1]}"), WF_BOX)
                out.update({"auto_-10": round(lo, 1), "auto_+10": round(hi, 1), "floor": fl, "manual_low": round(bright, 1),
                            "manual_high": round(dark, 1)})
                if hi < lo + 6 or bright < dark + 6:
                    raise Refused(f"{n}: the waterfall's mean grey: {out}")
                s.confirm(str(out))
        return True, f"the waterfall follows Auto's offset and the manual levels on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


FT8_LIST = (20, 195, 780, 412)      # the FT8 window's list under its waterfall


def t_decoder_text(o):
    """Both radios: Decoder text Large, then Compact (cfg digi_text_compact), the FT8 window opened each time (its list
    takes the font as it opens): its first row ('Wait sync', or the slot's 'RX FT8 ...') smaller in Compact. FT8/FT4
    info's five choices each taken and read back (cfg ft8_info). As found"""
    res = {}
    try:
        with contextlib.ExitStack() as stack:
            for _, r in _both(o):
                stack.enter_context(oa.cfg_kept(r, {"digi_text_compact": 0, "ft8_protocol": 0}))     # the app as FT8
            hs = {}
            for compact in (0, 1):
                with o.step(f"both: Decoder text {'Compact' if compact else 'Large'}, the FT8 window: its list's text") as s:
                    for _, r in _both(o):
                        bench.cfg_set(r, "digi_text_compact", compact)
                    # 'ft8 open' and the remote's ft8 state, as the FT8 tests that pass (apps3-ft8-dials): 'open 101'
                    # brought no window on either radio (12-05)
                    o.changing += 1
                    try:
                        for _, r in _both(o):
                            r.take_control()
                            r.send("ft8 open")
                        for _, r in _both(o):
                            r.wait("the FT8 app", lambda r=r: r.ft8.get("open") == 1 and
                                   oa.win(r) in ("FT8", "FT4", "FT2"), 12)
                            bench.settled(r, still=1.0, timeout=5.0)
                        time.sleep(2.0)
                        for n, r in _both(o):
                            p = oa.shot(o, r, f"ft8 decoder text {compact}")
                            # the list's first row: 'Wait sync' before the first slot, then 'RX FT8 20m hh:mm'
                            hs.setdefault(n, {})[compact] = _text_h(p, FT8_LIST)
                        for _, r in _both(o):
                            r.send("ft8 close")
                        for _, r in _both(o):
                            r.wait("FT8 closed", lambda r=r: not r.ft8.get("open"), 10)
                            bench.settled(r, still=1.0, timeout=5.0)
                    finally:
                        o.changing -= 1
                    s.confirm(str({n: v.get(compact) for n, v in hs.items()}))
            res["wait_h"] = hs
            bad = {n: v for n, v in hs.items() if not v.get(0) or not v.get(1) or v[1] > 0.9 * v[0]}
            if bad:
                raise Refused(f"the FT8 list's text not smaller in Compact: {bad} (px high, Large/Compact)")
        with o.step("both: FT8/FT4 info's five choices taken and read back") as s:
            for n, r in _both(o):
                v0 = oa.cfg(r, "ft8_info")
                got = []
                with oa.cfg_kept(r, {"ft8_info": v0}):
                    for v in range(5):
                        bench.cfg_set(r, "ft8_info", v)
                        got.append(oa.cfg(r, "ft8_info"))
                res[f"{n} ft8_info"] = got
                if got != [str(v) for v in range(5)]:
                    raise Refused(f"{n}: ft8_info read {got}")
            s.confirm("0-4 on both")
        return True, f"Compact makes the decoder text smaller; FT8/FT4 info's choices taken: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _wdays(s):
    """broadcast_db.c wdays_of: the weekdays (bit 0 Sunday) of an EiBi Days field"""
    names = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]
    if not s or s in ("irr", "Test"):
        return 0x7F
    if re.fullmatch(r"[0-9,]+", s):
        return sum(1 << (d % 7) for d in range(1, 8) if str(d) in s)
    mask, i = 0, 0
    while i < len(s):
        a = names.index(s[i:i + 2]) if s[i:i + 2] in names else -1
        if a < 0:
            i += 1
            continue
        i += 2
        b = names.index(s[i + 1:i + 3]) if i < len(s) and s[i] == "-" and s[i + 1:i + 3] in names else -1
        if b < 0:
            if i < len(s) and s[i] == "-":
                i += 1
            mask |= 1 << a
            continue
        d = a
        while True:
            mask |= 1 << d
            if d == b:
                break
            d = (d + 1) % 7
        i += 3
    return mask


def _on_air(row, now):
    """broadcast_db.c on_air for a row (kHz;time;days;itu;station;lang;target;remarks;p;start;stop) at UTC now"""
    t = row[1]
    if len(t) < 9 or t[4] != "-":
        return False
    fr, to = int(t[:2]) * 60 + int(t[2:4]), int(t[5:7]) * 60 + int(t[7:9])
    m = now.tm_hour * 60 + now.tm_min
    wday = (now.tm_wday + 1) % 7                    # Python: Monday 0; C: Sunday 0
    if fr < to and (m < fr or m >= to):
        return False
    if fr > to:
        if fr > m >= to:
            return False
        if m < to:
            wday = (wday + 6) % 7
    if not _wdays(row[2]) & (1 << wday):
        return False
    md = now.tm_mon * 100 + now.tm_mday

    def mday(x):
        return int(x[2:4]) * 100 + int(x[:2]) if re.fullmatch(r"\d{4}", x or "") else -1
    a, b = mday(row[9] if len(row) > 9 else ""), mday(row[10] if len(row) > 10 else "")
    if a >= 0 and b >= 0:
        return a <= md <= b if a <= b else md >= a or md <= b
    return (a < 0 or md >= a) and (b < 0 or md <= b)


def _bc_pick(r):
    """A broadcaster on the air now on a frequency it has to itself (within 2 kHz, from the radio's EiBi list): (kHz,
    a word of its name)"""
    out = oa.ssh(r, "awk -F';' 'NR>1 && $1+0>=5900 && $1+0<=15800' /mnt/broadcast.csv", 30)
    rows = [x.split(";") for x in out.splitlines() if x.count(";") >= 5]
    now = time.gmtime()
    live = [x for x in rows if _on_air(x, now)]
    for x in live:
        k = float(x[0])
        near = [y for y in live if abs(float(y[0]) - k) <= 2.0]
        words = [w for w in re.findall(r"[A-Za-z]{4,}", x[4]) if w.isascii()]
        if len(near) == 1 and words:
            return k, max(words, key=len)
    raise Refused(f"{r.name}: no broadcaster on the air now alone on its frequency in its list ({len(live)} live)")


def t_broadcast_names(o):
    """Both radios on the classic screen, on a broadcaster on the air now alone on its frequency (the radio's own EiBi
    list, its hours and days as the GUI reads them), AM: 'BC' and its name in the frequency strip; Broadcast names off
    (cfg broadcast_name): neither. As found"""
    res = {}
    try:
        k, word = _bc_pick(o.r[H.A])
        res["station"] = {"khz": k, "word": word}
        with o.step(f"both on the classic screen, {k:g} kHz AM: 'BC {word}...' in the strip; off: gone") as s:
            o.changing += 1
            try:
                for _, r in _both(o):
                    _classic(r)
                o.both({"freq": int(round(k * 1000)), "mode": 6})
            finally:
                o.changing -= 1
            for n, r in _both(o):
                time.sleep(2.0)
                p = oa.shot(o, r, "broadcast name on")
                on = oa.ocr(p, box=STRIP_BOX, psm=11, scale=3) + " " + oa.ocr(p, box=STRIP_BOX, psm=6, scale=3)
                with oa.cfg_kept(r, {"broadcast_name": 0}):
                    time.sleep(2.0)
                    q = oa.shot(o, r, "broadcast name off")
                    off = oa.ocr(q, box=STRIP_BOX, psm=11, scale=3) + " " + oa.ocr(q, box=STRIP_BOX, psm=6, scale=3)
                got_on = bool(re.search(r"\bBC\b", on.upper())) and oa.squash(word) in oa.squash(on)
                got_off = oa.squash(word) in oa.squash(off)
                res[n] = {"on": got_on, "off": got_off, "read": " ".join(on.split())[:80]}
                if not got_on or got_off:
                    raise Refused(f"{n}: on {k:g} kHz: 'BC {word}' read {got_on} ({res[n]['read']!r}), still with "
                                  f"the names off {got_off}")
            s.confirm(str({n: res[n]["on"] for n, _ in _both(o)}))
        return True, f"the broadcaster's name in the strip, gone with the names off, on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_birdie_marks_web(o):
    """The web Display page's Birdies (POST /api/display birdie_marks) taken and read back on both (the page, cfg?),
    each choice; then the marks themselves on the main screen as orch_cov_apps's birdie-marks checks them (a test list
    of five, the GUIs restarted to read it, red ticks with Marks on, none off). As found"""
    import suite_cover_a as ca
    res = {}
    try:
        with o.step("both: Birdies 0, 1, 2 through the web Display page, read back by the page and cfg?") as s:
            for n, r in _both(o):
                d0 = ca.disp(r.host)
                got = []
                try:
                    for v in (0, 1, 2):
                        st = ca.disp_set(r.host, "birdie_marks", v)
                        got.append((st, ca.disp(r.host).get("birdie_marks"), oa.cfg(r, "birdie_marks")))
                finally:
                    ca.disp_back(r.host, d0, ("birdie_marks",))
                res[n] = got
                if [(g[0], g[1], str(g[2])) for g in got] != [(200, v, str(v)) for v in (0, 1, 2)]:
                    raise Refused(f"{n}: birdie_marks through the web: {got}")
            s.confirm(str(res))
        ok, says, data = oa.t_birdie_marks(o)
        res["marks"] = data
        return ok, f"the web path taken on both; the marks: {says}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _col_read(path, box):
    """The column's text as read, and read again with its dim grey lifted to white (> 40): older spots are drawn dim
    and a plain read gave the one bright call of six (the X6100, 12-05)"""
    from PIL import Image
    if not path:
        return ""
    lift = f"{path}.lift.png"
    Image.open(path).convert("L").point(lambda v: 255 if v > 40 else 0).convert("RGB").save(lift)
    try:
        return (oa.ocr(path, box=box, psm=6, scale=2) + "\n" + oa.ocr(lift, box=box, psm=6, scale=2)).upper()
    finally:
        os.remove(lift)


def t_cluster_overlay(o):
    """The internet (the owner's word): both on 14.200 USB (the column lists the band in view); the Cluster app opened
    and closed (its link kept), spots on the remote ('spots [...]'); Cluster spots and the Cluster column on (the web
    Display page) on each radio's classic screen: the column at the right reads three or more callsigns; the column
    off: none there. As found"""
    H.owner_gate("internet", "the DX cluster's spots over the internet (read only)")
    import orch_cable as oc
    res = {}
    call = re.compile(r"\b[A-Z0-9]{1,3}[0-9][A-Z]{1,4}\b")
    col_box = (560, 120, 800, 420)
    try:
        oa.page_both(o, "A")
        o.both({"freq": 14200000, "mode": 2})   # 20 m USB: the column lists the band in view, and a radio left on
        for n, r in _both(o):                   # 27.185 (CB, no band: 'Cluster --') listed none (12-05)
            with o.step(f"{n}: the cluster's spots, the column on then off") as s:
                _classic(r)
                t0 = time.time()
                r.send("open 113")
                r.wait("the Cluster window", lambda: oa.win(r).lower().startswith("cluster"), 8)
                spots = []
                while time.time() - t0 < 90 and not spots:
                    time.sleep(3.0)
                    with r.lock:
                        spots = [x for at, x in list(r.lines) if at >= t0 and x.startswith("spots [") and
                                 x != "spots []"]
                bench.close_apps(r)
                if not spots:
                    raise Refused(f"{n}: no spots from the cluster in 90 s")
                _classic(r)
                with oc.disp_kept(r, {"cluster_spots_wf": 1, "cluster_column": 1}):
                    time.sleep(3.0)
                    on = _col_read(oa.shot(o, r, "cluster column on"), col_box)
                with oc.disp_kept(r, {"cluster_column": 0}):
                    time.sleep(2.0)
                    off = _col_read(oa.shot(o, r, "cluster column off"), col_box)
                c_on, c_off = set(call.findall(on)), set(call.findall(off))
                res[n] = {"spots_lines": len(spots), "column_calls": sorted(c_on)[:8], "off_calls": sorted(c_off)[:8]}
                if len(c_on) < 3 or len(c_off) >= len(c_on):
                    raise Refused(f"{n}: the Cluster column: {res[n]}; {_cluster_link(r)}")
                s.confirm(str(res[n]))
        return True, f"the cluster's spots on the column, gone when off: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- Settings > General: S-meter cal, navigation, country, charger ----

def _meter_mean(r, secs=3.0):
    v = []
    end = time.time() + secs
    while time.time() < end:
        if r.meter is not None:
            v.append(r.meter)
        time.sleep(0.1)
    return sum(v) / len(v) if v else None


def _cal_row(o, r):
    _settings(o, r, "General")
    return _walk(o, r, "meter cal", most=30)


def t_smeter_cal(o):
    """Both on 7.150 LSB (40 m SSB): on each radio at once Settings > General > CONTROLS > Per band S-meter cal (the
    MFK walked to it) edited: the 'S-METER CALIBRATION' panel names 40m CW and 40m SSB; +24 dB, then +4 dB more:
    params.db's smeter_cal rows of 40m CW and 40m SSB both +24 then +28, Broadcast 41m's untouched, the no-signal
    reading 4 dB up between the two. The reading stops at S1 (-121 dBm, smeter.c): a quiet band reads under it, and
    +4 alone left -121.0 as it was (12-05); +24 puts the noise over it first (+20 left the X6200's 40 m noise at
    -120.1, 0.9 dB over the clip, its +4 then 4.1 dB up, 12-07). Put back"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        start = _band_row(r, 4, "smeter_cal")
        if start is None:
            start = _band_row(r, 3, "smeter_cal")
        if start is None:
            start = int(oa.cfg(r, "smeter_cal"))        # the start value of a band never calibrated
        b41 = _band_row(r, 103, "smeter_cal")
        m0 = _meter_mean(r)
        edited = False
        txt = ""
        try:
            if start + 28 > 40:
                raise Refused(f"{n}: 40 m's S-meter cal is {start:+d} dB as found: +28 would pass the panel's +40")
            meters, rowsets = [], []
            for k, (up, total) in enumerate(((24, 24), (4, 28))):
                _cal_row(o, r)
                oa.press(r, "MFK", SET, rest=0.8)           # editing: the panel
                edited = True
                if k == 0:
                    p = oa.shot(o, r, "smeter cal panel")
                    txt = oa.ocr(p, box=CENTRE_BOX, psm=6, scale=2) + " " + oa.ocr(p, box=CENTRE_BOX, psm=11, scale=2)
                for _ in range(up // 4):
                    oa.turn(r, "mfk", 4, SET, rest=0.6)
                oa.press(r, "MFK", SET, rest=0.8)
                edited = False
                _settings_close(r)
                time.sleep(bench.DB_SETTLE_S + 1)
                rows = (_band_row(r, 3, "smeter_cal"), _band_row(r, 4, "smeter_cal"), _band_row(r, 103, "smeter_cal"))
                rowsets.append(rows)
                meters.append(_meter_mean(r))
                if rows[0] != start + total or rows[1] != start + total or rows[2] != b41:
                    raise Refused(f"{n}: after +{total} dB: 40m CW, 40m SSB, Broadcast 41m rows {rows} "
                                  f"({start + total}, {start + total}, {b41} wanted)")
            m1, m2 = meters
            out.update({"start": start, "rows_40cw_40ssb_41bc": rowsets,
                        "meter": [x and round(x, 1) for x in (m0, m1, m2)]})
            if not oa.ocr_has(txt, "S-METER CALIBRATION") or not oa.ocr_has(txt, "40m CW") or \
                    not oa.ocr_has(txt, "40m SSB"):
                raise Refused(f"{n}: the panel read {' '.join(txt.split())[:120]!r}")
            if m1 is None or m2 is None or m1 < -121 + 1.0:
                raise Refused(f"{n}: at +24 dB the no-signal reading {m1}: still at S1 (-121), the band's noise under "
                              f"-145 dBm?")
            if abs((m2 - m1) - 4) > 1.5:
                raise Refused(f"{n}: the no-signal reading {m1} -> {m2} with 4 dB more (4 dB up wanted)")
            return out
        finally:
            try:
                if edited:
                    oa.press(r, "MFK", SET, rest=0.8)
                for _ in range(3):                      # read again after each try: 24 back in one turn
                    now = _band_row(r, 4, "smeter_cal")
                    if now is None or now == start:
                        break
                    _cal_row(o, r)
                    _slide(r, start - now)
                    _settings_close(r)
                    time.sleep(bench.DB_SETTLE_S + 1)
            except Refused as e:
                o.st.ev(f"{n}: S-meter cal not put back: {e}", "bad")
            _settings_close(r)

    try:
        oa.align(o, 7150000, 0)
        H.in_parallel(o, one, wait=240)
        return True, f"the per band S-meter cal on 40 m's two parts, the panel and the reading: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


TAB_PAGES = [("General", "Display", "Audio", "Wireless"), ("Bluetooth", "Keys", "Cluster", "TX Cal"),
             ("Info", "Walkie", "Voice")]


def t_settings_nav(o):
    """On each radio at once: Settings (open 104): the page button (F1) turns its tab pages (APP leaves Settings for
    the apps' grid, screen_main.c; it was judged as the page turn till 12-05) (the F keys' texts, General... then
    Bluetooth... then Info..., then General again; their names read on the screen); General: the MFK 50 on reaches its
    last control (TEXT LOG's Size limit) and stops there, 100 back its first (First-start guide); Audio walked down:
    the TX AUDIO card there only where the base has its settings (radio_caps), never on the X6200"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        try:
            r.take_control()
            r.send("open 104")
            r.wait("Settings open", lambda: _in_settings(r), 8)
            time.sleep(1.0)
            for _ in range(3):                      # its first tab page (it opens on the last tab's)
                if any(oa.flat(t) == "General" for t in oa.fkeys(r)[0]):
                    break
                oa.press(r, "F1", SET, rest=0.8)
            pages = []
            for k in range(4):
                texts = [oa.flat(t) for t in oa.fkeys(r)[0]]
                shot = oa.shot(o, r, f"settings tabs page {k}")
                # each key's own cell read alone: the whole row (psm 11) dropped CLUSTER and TX CAL (12-05)
                read = " ".join(oa.ocr(shot, box=(160 * i + 4, BTN_BOX[1], 160 * i + 156, BTN_BOX[3]), psm=7,
                                       scale=3) for i in range(1, 5))
                want = TAB_PAGES[k % 3]
                if not all(any(w.lower() == t.lower() for t in texts) for w in want):
                    raise Refused(f"{n}: tab page {k % 3 + 1}: the F keys {texts}, {want} wanted")
                if not all(oa.squash(w) in oa.squash(read) for w in want):
                    raise Refused(f"{n}: tab page {k % 3 + 1}: read {' '.join(read.split())[:80]!r}")
                pages.append(texts[1])
                oa.press(r, "F1", SET, rest=0.8)
            out["pages"] = pages
            # the page button pressed four times from page 1: on page 2 now; General is pressed by its key wherever
            oa.press_label(r, r"^General$", SET, rest=1.2)
            oa.turn(r, "mfk", 50, SET, rest=0.8)
            oa.turn(r, "mfk", 50, SET, rest=1.0)
            p1 = bench.screenshot(r, "settings general end")
            f1 = _focus(p1)
            lab1 = _label(p1, f1) if f1 else ""
            oa.turn(r, "mfk", 5, SET, rest=1.0)
            p2 = bench.screenshot(r, "settings general end again")
            oa.turn(r, "mfk", -50, SET, rest=0.8)
            oa.turn(r, "mfk", -50, SET, rest=1.0)
            p3 = bench.screenshot(r, "settings general start")
            f3 = _focus(p3)
            lab3 = _label(p3, f3) if f3 else ""
            f2 = _focus(p2)
            lab2 = _label(p2, f2) if f2 else ""
            # unchanged, or the same row focused in the same place (a card's live status line may change meanwhile)
            stopped = _moved_px(p1, p2) < 30 or bool(f1 and f2 and f1["box"] == f2["box"] and
                                                     oa.squash(lab1) == oa.squash(lab2))
            out["general"] = {"last": lab1, "stopped": stopped, "first": lab3}
            if "SIZELIMIT" not in oa.squash(lab1) or not stopped or "FIRSTSTART" not in oa.squash(lab3):
                raise Refused(f"{n}: General's ends: {out['general']}")
            caps = int(oa.cfg(r, "radio_caps") or 0)
            want_tx = bool(caps & (1 << 9 | 1 << 10 | 1 << 11)) and n != "x6200"
            oa.press_label(r, r"^Audio$", SET, rest=1.2)
            seen, last = "", None
            for k in range(12):
                p = bench.screenshot(r, f"settings audio {k}")
                seen += " " + oa.ocr(p, box=PAGE_BOX, psm=6, scale=2)
                if last and _moved_px(last, p) < 30:
                    break                           # its end
                last = p
                oa.turn(r, "mfk", 3, SET, rest=0.6)
            has = "TXAUDIO" in oa.squash(seen)
            out["tx_audio"] = {"read": has, "wanted": want_tx, "caps": caps}
            if has != want_tx:
                raise Refused(f"{n}: the TX AUDIO card {'read' if has else 'not read'} on the Audio page "
                              f"({'wanted' if want_tx else 'not wanted'}: caps {caps:#x})")
            return out
        finally:
            _settings_close(r)

    try:
        H.in_parallel(o, one, wait=240)
        return True, f"Settings' tab pages, the MFK's ends, the base's cards on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_country(o):
    """On each radio at once, Band plan Auto (cfg band_region 0), the QTH locator blank for the test (what Auto would
    take first): Country (cfg country) DE, JP, US: the configurator socket's pos_get says that code (and Germany's name
    in English), the band plan's region (digi_lists) 1, 3, 2 unless a GPS fix decides it (said, a LOOK). Country,
    locator and band plan as found"""
    import suite_cover_a as ca
    res, look = {}, []

    def one(n, r):
        out = res.setdefault(n, {})
        keep = {"country": oa.cfg(r, "country"), "qth": oa.cfg(r, "qth"), "band_region": oa.cfg(r, "band_region")}
        try:
            bench.cfg_set(r, "band_region", 0)
            r.send("cfg qth ")
            oa.wait_cfg(r, "the locator blank", lambda v: not v.strip(), "qth", 6)
            for cc, region in (("DE", 1), ("JP", 3), ("US", 2)):
                bench.cfg_set(r, "country", cc)
                end = time.time() + 8                       # Auto finds the region again on its own time
                while True:
                    time.sleep(1.0)
                    pos = ca.cfg(r.host, {"cmd": "pos_get"})
                    dl = ca.cfg(r.host, {"cmd": "digi_lists"})
                    if dl.get("region") == region or pos.get("src") == "GPS" or time.time() > end:
                        break
                out[cc] = {"cc": pos.get("cc"), "src": pos.get("src"), "name": pos.get("country"),
                           "region": dl.get("region")}
                if pos.get("cc") != cc:
                    raise Refused(f"{n}: Country {cc}: pos_get says {pos.get('cc')!r}")
                if cc == "DE" and "German" not in str(pos.get("country")):
                    raise Refused(f"{n}: Country DE named {pos.get('country')!r} in English")
                if pos.get("src") == "GPS":
                    look.append(f"{n}: a GPS fix decides the region")
                elif dl.get("region") != region:
                    raise Refused(f"{n}: Country {cc}, Band plan Auto: region {dl.get('region')} ({region} wanted)")
            return {k: (v["cc"], v["region"]) for k, v in out.items()}
        finally:
            bench.cfg_set(r, "country", keep["country"] or "")
            bench.cfg_set(r, "band_region", keep["band_region"])
            if keep["qth"]:
                bench.cfg_set(r, "qth", keep["qth"])

    try:
        got = H.in_parallel(o, one, wait=120)
        if look:
            return None, f"Country taken, pos_get follows; {'; '.join(look)}: {got}", res
        return True, f"Country taken, pos_get and Band plan Auto's region follow it on both: {got}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _info_power(o, r, label):
    """Settings > Info's POWER box as read (the MFK walking down to it)"""
    oa.press_label(r, r"^Info$", SET, rest=1.2)
    txt = ""
    for k in range(5):
        p = oa.shot(o, r, f"{label} {k}")
        txt += " " + oa.ocr(p, box=(160, 120, 795, 420), psm=6, scale=2).upper()
        if "TIME LEFT" in txt:
            break
        oa.turn(r, "mfk", 3, SET, rest=0.8)
    return " ".join(txt.split())


def t_charger(o):
    """On each radio at once on its supply: Settings > General > CONTROLS > Charger (the MFK walked to it) set Off, On,
    Shadow: params.db's charger follows each; on the X6200 Settings > Info's POWER box says 'charging' with On only.
    As found"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        c0 = int(_param(r, "charger", "1"))
        cur = c0
        try:
            for want, name in ((0, "Off"), (1, "On"), (2, "Shadow")):
                _settings(o, r, "General")
                _walk(o, r, "Charger", most=30)
                _choose(r, want - cur, settle=1.2)
                cur = want
                got = int(_wait_param(r, "charger", lambda v, w=want: str(v) == str(w), 8, str(c0)))
                time.sleep(3.0)
                pw = _info_power(o, r, f"charger {name} info")
                out[name] = {"param": got, "external": "EXTERNAL" in pw, "charging": "CHARGING" in pw}
                if got != want:
                    raise Refused(f"{n}: Charger {name}: params.db charger {got}")
                if n == "x6200" and out[name]["external"] and out[name]["charging"] != (want == 1):
                    raise Refused(f"{n}: Charger {name}: Info's POWER box {'says' if out[name]['charging'] else 'no'} "
                                  f"'charging' ({pw[:100]!r})")
            return out
        finally:
            try:
                if int(_param(r, "charger", "1")) != c0:
                    _settings(o, r, "General")
                    _walk(o, r, "Charger", most=30)
                    _choose(r, c0 - int(_param(r, "charger", "1")), settle=1.2)
            except Refused as e:
                o.st.ev(f"{n}: Charger not put back: {e}", "bad")
            _settings_close(r)

    try:
        H.in_parallel(o, one, wait=300)
        return True, f"Charger Off, On, Shadow taken; the X6200 says charging with On alone: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


COVERS = {
    "scr-brightness-vol": (["display-brightness-vol"], []),
    # not: a hand mic key (the remote's hkey needs a client, which ends the saver) nor POWER (its long press powers the
    # radio off: never pressed by the bench)
    "scr-saver-wake": ([], ["display-screensaver-wake"]),
    # TCI's and rigctl's frequency sets; not the keyboard, the browser panel, the remote's keys (a client keeps the
    # saver away anyway), Pat, the CW Trainer
    "scr-saver-activity": ([], ["display-screensaver-activity"]),
    "scr-language": (["settings-display-language"], []),
    "scr-language-po": (["display-language-po-override"], []),
    "scr-encoder-led": (["theme-encoder-led"], []),
    # the Sentry keeps its own font by the rule Classic follows (theme_shape.font); Classic itself not switched to
    "scr-font": (["display-font-select"], ["settings-display-font"]),
    "scr-look-swr-wspr": (["lookfeel-screen-swr-scan", "lookfeel-screen-wspr"], []),
    "scr-first-start": (["lookfeel-screen-first-start", "settings-general-first-start"], []),
    "scr-look-sentry-i": (["lookfeel-sentry-i"], []),
    # the tag's place in Black Metal, Total Black and Amber Trey not looked at; unplugged stood in for by the switch
    "scr-wr12-tag": ([], ["main-screen-wr12-tag"]),
    # 'WR12 unplugged', 'not answering', 'ERROR to AT+...' and the retries need the owner's hands on its plug
    "scr-wr12-setup": ([], ["radio-core-wr12-setup"]),
    # the dial, the bypass, CAT and RIT taken; the tone and its side in scr-wr12-tone; RIT's direction by ear, the S-meter
    # band settings, TCI and VFO B not
    "scr-wr12-receive": ([], ["radio-core-wr12-receive"]),
    "scr-wr12-tone": ([], ["radio-core-wr12-receive"]),
    "scr-status-bt": (["main-screen-status-bt-icons"], []),
    "scr-status-gps": (["main-screen-status-gps-icon"], []),
    # connected (colour) only: grey while connecting and dark when stopped not forced
    "scr-status-dx": ([], ["main-screen-status-dx-icon"]),
    "scr-rec-monitor": (["main-screen-screen-rec-monitor"], []),
    "scr-rec-sd-space": (["main-screen-screen-rec-sd-space"], []),
    # Screen off darkens the panel; POWER is never pressed by the bench (its long press powers the radio off)
    "scr-rec-saver-dark": ([], ["main-screen-screen-rec-saver-dark"]),
    "scr-rec-split": (["settings-audio-screen-rec-file-length"], []),
    # ATU never switched by the bench (the tuner)
    "scr-knob-agc-step": ([], ["radio-core-knob-agc-step-pre"]),
    # the full restart is the owner's (on battery it powers the radio off)
    "scr-lock-hold": ([], ["radio-core-x6100-lock-hold-restart"]),
    # NFM where only the WR12 receives needs the WR12
    "scr-band-default": ([], ["radio-core-band-default-mode"]),
    "scr-speaker-mode": (["settings-audio-speaker-mode"], []),
    # Play gain's effect on what the speaker plays is not heard by the bench
    "scr-play-rec-gain": ([], ["settings-audio-play-rec-gain"]),
    # VOL 28 when lower and none with Speaker always off not asked
    "scr-boot-sound": ([], ["settings-audio-boot-sound"]),
    # Anti-VOX needs the speaker's audio while the owner speaks (play mode mutes the mics); Gain not judged
    "scr-vox x6100>x6200": ([], ["settings-audio-vox"]),
    "scr-vox x6200>x6100": ([], ["settings-audio-vox"]),
    "scr-needle-lamp": (["settings-display-needle-lamp"], []),
    "scr-wf-levels": (["settings-display-waterfall-levels"], []),
    "scr-cluster-overlay": (["settings-display-cluster-overlay"], []),
    "scr-buttons-light": (["settings-display-buttons-brightness"], []),
    # FT8/FT4 info shows only on decoded rows (a cable over's): its choices taken, not seen
    "scr-decoder-text": ([], ["settings-display-decoder-text-ft8-info"]),
    "scr-broadcast-names": (["settings-display-broadcast-names"], []),
    "scr-birdie-marks": (["settings-display-birdie-marks"], []),
    "scr-smeter-cal": (["settings-general-smeter-cal"], []),
    "scr-settings-nav": (["settings-navigation"], []),
    # the CB app's plan and the names in the other languages not looked at
    "scr-country": ([], ["settings-general-country"]),
    # the charge rising over 40 min, the lightning/plug at the top right and the 'Charger on/off' key action not
    "scr-charger": ([], ["settings-general-charger"]),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    return [
        Test("scr-brightness-vol", "both RX", "VOL 2:2's Brightness on the VOL knob: 0 kept lit, the dim level lowered "
             "with it, never off; +5", t_brightness_vol, 60),
        Test("scr-saver-wake", "both RX", "no remote client: the screensaver's first knob turn only wakes, the next "
             "tunes; a dark screen lights and tunes at the first", t_saver_wake, 260),
        Test("scr-saver-activity", "both RX", "no remote client: TCI's and rigctl's frequency every 30 s keep the "
             "screensaver away 3 min; it comes a minute after", t_saver_activity, 320),
        Test("scr-language", "both RX", "Settings > Display > Language: Español, Français, Nederlands, 简体中文 at once "
             "(params, log, the tab keys), English again", t_language, 240),
        Test("scr-language-po", "both RX", "/mnt/i18n/es.po used before the image's (its marker on the keys, a "
             "missing text in English), read again when chosen again", t_language_po, 240),
        Test("scr-encoder-led", "both RX", "the knob mark's LED goes from RIT to XIT, and with the MFK's choice",
             t_encoder_led, 60),
        Test("scr-font", "both, one at a time", "Font kept by the Sentry's own ('this theme has its own'), taken at "
             "once under RF.Guru", t_font, 200),
        Test("scr-look-swr-wspr", "X6100 TX, X6200 RX, then X6200 TX, X6100 RX (TX locked, nothing keyed)",
             "SWR scan and WSPR opened by their keys at 0.1 W gates, photographed, closed; gold on black, alike",
             t_look_swr_wspr, 150),
        Test("scr-first-start", "both RX", "the first-start guide started from Settings > General: win 'First start'; "
             "gold on black, alike", t_first_start_look, 120),
        Test("scr-look-sentry-i", "both RX", "page I with the test source on both: gold on black, alike",
             t_look_sentry_i, 90),
        Test("scr-wr12-tag", "both RX", "X6200: 'WR12' in the strip with its WR12 on, gone off (needs the WR12 on HOST)",
             t_wr12_tag, 40),
        Test("scr-wr12-setup", "both RX", "X6200: the WR12 found, set up, in its bypass; gpsd away from its port "
             "(needs the WR12)", t_wr12_setup, 80),
        Test("scr-wr12-receive", "both RX", "X6200 on 145.500 through its WR12: tuned, out of its bypass, rigctl keeps "
             "the dial, RIT taken; HF: bypass again (needs the WR12)", t_wr12_receive, 60),
        Test("scr-wr12-tone", "both RX (the HackRF sends into the X6200)", "the HackRF's tone at 145.501 rises at +1 "
             "kHz through the WR12 (the owner's hackrf profile)", t_wr12_tone, 60),
        Test("scr-status-bt", "both RX", "the Bluetooth, Note and Keyboard icons follow each radio's Bluetooth (the "
             "owner's devices)", t_status_bt, 40),
        Test("scr-status-gps", "both RX", "the arrow follows gpsd's fix (the owner's GPS)", t_status_gps, 40),
        Test("scr-status-dx", "both RX", "the DX icon in colour with the cluster connected, spots on the remote (the "
             "owner's internet)", t_status_dx, 200),
        Test("scr-rec-monitor", "both RX", "a screen recording: the X6100's monitor raised to 30 and back, the X6200's "
             "kept", t_rec_monitor, 60),
        Test("scr-rec-sd-space", "both RX", "Screen rec: 'no SD card' on a RAM folder, 'SD card full' at 30 MB, the "
             "low-space notices and the auto-stop at 50 MB with the file closed", t_rec_sd_space, 900),
        Test("scr-rec-saver-dark", "both RX", "recording with no client: no screensaver; Screen off: the GUI still drawn "
             "into the file", t_rec_saver_dark, 300),
        Test("scr-rec-split", "both RX", "File length 5 min: an 11 min recording in three files 5 min apart, 'Saved 3 "
             "files'", t_rec_split, 760),
        Test("scr-knob-agc-step", "both RX", "AGC, PRE, ATT and Step on the MFK: AGC stops at Auto and Off, Step at the "
             "Tuning steps' ends, PRE and ATT switch", t_knob_agc_step, 120),
        Test("scr-lock-hold", "both RX", "X6100: LOCK held to its countdown, let go: 'no restart', none", t_lock_hold,
             30),
        Test("scr-band-default", "both RX", "bands with no mode saved: 60 m USB, 80 m LSB, 15 m USB, broadcast AM; "
             "X6200 100 MHz WFM, 125 MHz AM", t_band_default, 120),
        Test("scr-speaker-mode", "both RX", "Settings > Audio's Speaker mode switched and back (params spmode)",
             t_speaker_mode, 90),
        Test("scr-play-rec-gain", "both RX", "Settings > Audio's Play and Rec gain: params follow, a Recorder take's "
             "level follows Rec gain", t_play_rec_gain, 180),
        Test("scr-boot-sound", "both, one at a time", "Boot sound CQ CQ saved; the owner restarts each radio and says "
             "whether it played", t_boot_sound, 900),
        Test("scr-vox x6100>x6200", "X6100 TX, X6200 RX", "VOX keyed by the owner's voice at 0.1 W, let go after "
             "Delay 1 s and 2 s", _vox(A, B), 300),
        Test("scr-vox x6200>x6100", "X6200 TX, X6100 RX", "VOX keyed by the owner's voice at 0.1 W, let go after "
             "Delay 1 s and 2 s", _vox(B, A), 300),
        Test("scr-needle-lamp", "both RX", "the needle's lamp lights its dial in Classic, off leaves it dark; the "
             "Sentry theme keeps its own dial", t_needle_lamp, 110),
        Test("scr-wf-levels", "both RX", "the waterfall brighter with Auto's offset up and with low manual levels",
             t_wf_levels, 120),
        Test("scr-cluster-overlay", "both RX", "the cluster's spots on the Cluster column, gone when off (the owner's "
             "internet)", t_cluster_overlay, 240),
        Test("scr-buttons-light", "both, one at a time", "Buttons brightness Off, On, Temporarily On: params follow, "
             "the owner sees the key lights so", t_buttons_light, 600),
        Test("scr-decoder-text", "both RX", "Decoder text Compact: the FT8 list's text smaller; FT8/FT4 info's "
             "choices taken", t_decoder_text, 90),
        Test("scr-broadcast-names", "both RX", "a broadcaster on the air now: 'BC' and its name in the strip; off: gone",
             t_broadcast_names, 60),
        Test("scr-birdie-marks", "both, one at a time", "Birdies through the web Display page read back; the marks on "
             "the main screen (GUIs restarted for a test list)", t_birdie_marks_web, 200),
        Test("scr-smeter-cal", "both RX", "Per band S-meter cal: its panel names 40m CW and SSB, both rows +24 then "
             "+28, 41 m broadcast untouched, the reading 4 dB up over S1", t_smeter_cal, 260),
        Test("scr-settings-nav", "both RX", "Settings' tab pages by APP, the MFK's ends on General, TX AUDIO only "
             "where the base has it", t_settings_nav, 150),
        Test("scr-country", "both RX", "Country DE, JP, US: pos_get and Band plan Auto's region follow (no locator)",
             t_country, 60),
        Test("scr-charger", "both RX", "Charger Off, On, Shadow: params follow; the X6200 says charging with On alone",
             t_charger, 240),
    ]
