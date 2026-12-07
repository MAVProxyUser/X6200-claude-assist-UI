"""The network apps' partly tested features made whole (2026-11-28, the coverage report's winlink, app-cluster,
settings-cluster, app-zello and app-svx features whose tests covered them only in part): their orch tests.

Each test here confirms a whole feature, doing again what the partial test did where the feature needs it, and what
that test left out: the DX cluster's alerts with bands, mode, '*/MM', the popup off and on and the beep option, and the
filters they pass; the band list's order round the VFO row, its near rows and its fresh '*'; the column's rows, its
age colours, Time order and both MFK items; the default servers, a v0.3.7 band filter, Link Off over a GUI restart,
the status line on the radio against the web, the 30-minute wait after a takeover, the Server list, the waterfall's
two rows of cyan calls and a pink alert, the VHF rows (grey, 144.300) and the X6200's WR12, the Settings > Cluster
view; Winlink's Before you connect and Connections cards read as the page draws them (headless Chromium), the password
prompt's timeout against a stand-in CMS on the radio's own 127.0.0.1, Enabled and the boot start, the logs download,
Mercury's switch, ports and load, the mismatch messages, the Station card, the refusals with their reasons in Pat's
log, the SWR hold, XARA's filter rows, CW ID and speed; Zello's and SVXConnect's link words off the bands, the
session's life, the squelch rule, the PTT held as an app opens, the relays' yields, IDs and pauses, the hand mic.

Gates: the internet apps' tests ask H.owner_gate("internet", ...) first (read-only use: the DX cluster, Pat's own
account check); an account or a certificate of the owner's, a phone message or someone at the radio asks
H.owner_gate("hands", ...) too, and the banner says each step ("OWNER: ..."). No account is logged in to by the bench
and nothing is sent to anyone but the test calls (Q1TST, Q2TST) and the owner's own test channel or talkgroup. A test
whose role transmits does it at 0.1 W into the cable through orch_cable.session (the cable's word, the TX gates, the
Watch's 16 s), one radio at a time, inside the amateur bands; the off-band checks only read refusals with nothing able
to key. Every file and setting a test changes is kept first (orch_cov_apps.file_kept, cfg_kept, the internet module's
dir_kept) and put back, and every test ends on the Sentry's page A (orch_cov_apps.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import collections
import contextlib
import itertools
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request

import bench
from bench import Refused
import orch_cov_apps as oa
import orch_cable as oc
import orch_cov_w_internet as wi

H = None                        # the running orch module (orch.py sets it)

WL_DIAL = oc.WL_DIAL            # 14.105 MHz USB-D, the bench's Winlink frequency
WL_RUN = "/run/winlink"
WL_XARA_REFUSED_CALL = "Q9TSTXARA"   # a Winlink callsign the page takes (3-12) and XARA refuses (1-7)
WL_PAT_STATE = "/var/lib/winlink/state/pat"     # Pat's state (XDG_STATE_HOME/pat): .account-confirmed_<call>.json
USB, USB_D, AM, NFM = 2, 3, 6, 7
F_OOB = 14351000                # 1 kHz over 20 m's top: outside the amateur bands
F_CB = 27185000                 # CB channel 19 (receive only here)
F_BC = 9650000                  # a broadcast frequency
F_QUIET = 8000000               # no amateur band, no broadcast: nothing to open a squelch
F_LINK = 14230000               # the links' relays (14.230 USB)
SET_NAMES = ("Settings",)
SETTINGS_ACTION = 104
CL_NAMES = wi.CL_NAMES
SVX_NAMES = ("SVXConnect",)
ZELLO_NAMES = ("Zello",)
CMS_PORT = 18772                # the stand-in CMS on the radio's own 127.0.0.1 (nothing leaves the radio)
XARA_ID_HZ = 1500               # XARA's CW ID tone, assumed at its audio centre: the listener in CW this far above


# ---- common ----

def _mods():
    """The modules whose helpers these tests use: H set (orch.py sets theirs too)"""
    for m in (oa, oc, wi):
        if getattr(m, "H", None) is None:
            m.H = H


def _net(what):
    H.owner_gate("internet", what)


def _hands(what):
    H.owner_gate("hands", what)


def _gate(e):
    """A refusal the run marks NOT RUN: it leaves the test as it is"""
    return str(e).startswith("needs the owner's word")


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def mhz(hz):
    """14105000 as '14.105.000', the radio's and the Winlink page's way"""
    hz = int(hz)
    return f"{hz // 1000000}.{hz // 1000 % 1000:03d}.{hz % 1000:03d}"


def _wait(what, fn, secs, every=1.0):
    """fn() until it gives something true; that. Refused with its last answer"""
    end, last = time.time() + secs, None
    while True:
        last = fn()
        if last:
            return last
        if time.time() > end:
            raise Refused(f"{what}: not within {secs:.0f} s")
        time.sleep(every)


def _raw(r, path, headers=None, timeout=60):
    """(status, headers, bytes) of a GET to r's web server, its own name as Host unless headers say another"""
    h = {"Host": r.host}
    h.update(headers or {})
    req = urllib.request.Request(f"http://{oa._addr(r.host)}{path}", headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read(64 << 20)
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(1 << 20)


def _set_b(r, f, mode=None):
    """VFO B on f (and mode): the VFO toggled, set, toggled back; B's frequency and mode as found"""
    r.take_control()
    r.send("set vfo")
    r.wait("VFO B", lambda: int(r.state.get("vfo") or 0) == 1, 4)
    time.sleep(0.6)
    was = (int(r.state.get("freq") or 0), int(r.state.get("mode") or 0))
    want = {"freq": int(f)}
    if mode is not None:
        want["mode"] = int(mode)
    bench.ensure(r, want)
    r.send("set vfo")
    r.wait("VFO A", lambda: int(r.state.get("vfo") or 0) == 0, 4)
    time.sleep(0.6)
    return was


def _set_wait(r, key, val, secs=5):
    """'set KEY VAL' on r, read back from its state; its refusal ('err KEY: ...') said: (True, None) or (False, why)"""
    n0 = len(r.errs)
    r.take_control()
    r.send(f"set {key} {val}")
    r.wait(f"{key} {val} or its refusal", lambda: str(r.state.get(key)) == str(val) or
           any(e.startswith(f"{key}:") for e in r.errs[n0:]), secs)
    no = [e for e in r.errs[n0:] if e.startswith(f"{key}:")]
    return (False, no[0]) if no else (True, None)


# ---- pictures: words with their places, the colour of what is drawn ----

def _by_line(im, diff=15):
    """A grey picture as black text on white, each pixel line against its own ground (its median): the bright text
    on the black, the dim calls on the near rows' faint ground and the dark text on the chosen row's amber bar all
    read; one inversion of the whole picture lost the last two (band list, 12-04)"""
    from PIL import Image
    w, h = im.size
    src, out = im.load(), Image.new("L", (w, h), 255)
    dst = out.load()
    for y in range(h):
        line = [src[x, y] for x in range(w)]
        ground = sorted(line)[w // 2]
        for x, v in enumerate(line):
            if abs(v - ground) > diff:
                dst[x, y] = 0
    return out


def _tsv_rows(path, box=None, psm=6, scale=3, by_line=False, bright=0, raw=False):
    """The lines tesseract reads in path (or its box), each {y, text, words: [(word, (x0, y0, x1, y1))], box}, in the
    picture's own coordinates, top to bottom (the picture inverted: the GUI's light text on dark; by_line: each pixel
    line against its own ground, _by_line; bright: only the pixels lighter than it, as the column's text over the
    waterfall seen through it)"""
    if not path or not os.path.exists(path) or not os.path.exists(oa.TESSERACT):
        return []
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L")
    x0, y0 = (box[0], box[1]) if box else (0, 0)
    if box:
        im = im.crop(box)
    if bright:
        big = im.point(lambda v: 0 if v > bright else 255).resize((im.width * scale, im.height * scale), Image.LANCZOS)
    elif by_line:
        big = _by_line(im).resize((im.width * scale, im.height * scale), Image.LANCZOS)
    elif raw:
        big = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
    else:
        big = ImageOps.invert(im.resize((im.width * scale, im.height * scale), Image.LANCZOS))
    tmp = f"{path}.tsv.png"
    big.save(tmp)
    try:
        out = subprocess.run([oa.TESSERACT, tmp, "-", "--psm", str(psm), "tsv"], capture_output=True, text=True,
                             timeout=60).stdout
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    lines = collections.OrderedDict()
    for row in out.splitlines()[1:]:
        p = row.split("\t")
        if len(p) < 12 or not p[11].strip():
            continue
        try:
            blk, par, ln = int(p[2]), int(p[3]), int(p[4])
            left, top, w, h = (float(v) for v in p[6:10])
        except ValueError:
            continue
        bx = (x0 + left / scale, y0 + top / scale, x0 + (left + w) / scale, y0 + (top + h) / scale)
        lines.setdefault((blk, par, ln), []).append((p[11].strip(), bx))
    rows = []
    for words in lines.values():
        top, bot = min(b[1] for _, b in words), max(b[3] for _, b in words)
        rows.append({"y": (top + bot) / 2, "text": " ".join(w for w, _ in words), "words": words,
                     "box": (min(b[0] for _, b in words), top, max(b[2] for _, b in words), bot)})
    return sorted(rows, key=lambda x: x["y"])


def _ink(path, box):
    """The colour drawn in box: the mean of its brightest fifth of pixels (text on a dark ground)"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(tuple(int(v) for v in box))
    px = sorted(im.getdata(), key=sum, reverse=True)
    top = px[:max(1, len(px) // 5)]
    return tuple(sum(c[i] for c in top) // len(top) for i in range(3))


WF_CALLS_Y = 145         # the spots' calls over the waterfall start under the spot bar (152); the kHz scale is above


def _glyph_ink(path, box):
    """The colour a small glyph is filled with ('*' after a call): the commonest of the box's brightest twentieth of
    pixels. _ink's brightest fifth of a 10 px box takes in the glyph's dim edges and the ground (12-04: the Sentry's
    '*' read (160, 141, 83), drawn (242, 216, 134))"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(tuple(int(v) for v in box))
    px = sorted(im.getdata(), key=sum, reverse=True)
    return collections.Counter(px[:max(1, len(px) // 20)]).most_common(1)[0][0]


def _px(path, xy):
    from PIL import Image
    return Image.open(path).convert("RGB").getpixel((int(xy[0]), int(xy[1])))


def _row_bg(path, row, box=oa.WINDOW_BOX):
    """A list row's ground: the median colour of a strip of it left of its first word (or right of its last)"""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    y = int(row["y"])
    x0, x1 = box[0] + 4, int(row["box"][0]) - 4
    if x1 - x0 < 4:
        x0, x1 = int(row["box"][2]) + 4, box[2] - 4
    px = sorted((im.getpixel((x, y)) for x in range(x0, max(x0 + 1, x1))), key=sum)
    return px[len(px) // 2]


def _theme_rgb(r, role):
    """TC_<role>'s colour in the radio's theme (params.db theme_name), from the GUI's own table (src/theme.c): for the
    Sentry's amber theme, where no hue tells the roles apart, the colour itself is the judge; None for other themes"""
    name = oa.ssh(r, "sqlite3 /mnt/params.db \"select val from params where name='theme_name'\" 2>/dev/null; "
                     "true").strip()
    if name != "Sentry":
        return None
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "theme.c")).read()
    table = re.search(r"sentry_colors\[\] = \{(.*?)\n\};", src, re.S)
    m = table and re.search(rf"\{{TC_{role},\s*(\w+)\}}", table.group(1))
    v = m and re.search(rf"#define\s+{m.group(1)}\s+0x([0-9a-fA-F]{{6}})", src)
    return tuple(int(v.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if v else None


def _near_rgb(c, want, slack=30):
    return want is not None and all(abs(a - b) <= slack for a, b in zip(c, want))


def _side_fill(path, box, want, slack=40):
    """The share of the pixels just left and right of a word's box (the label's 2 px pad) in want, the lesser side: an
    inverted label (its ground in want) near 1, a call drawn on the waterfall near 0 (one beside the VFO's line
    half on that side alone, 12-04)"""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    x0, y0, x1, y1 = (int(v) for v in box)
    sides = []
    for xs in ((x0 - 2, x0 - 1), (x1 + 1, x1 + 2)):
        px = [im.getpixel((x, y)) for y in range(y0, y1) for x in xs if 0 <= x < im.width and 0 <= y < im.height]
        sides.append(sum(_near_rgb(c, want, slack) for c in px) / max(1, len(px)))
    return min(sides)


def _filled_boxes(path, box, want, slack=40, min_w=24, max_w=300):
    """The boxes of labels filled in want inside box (an inverted call: dark letters on the spots' colour), each its
    letters' box (the fill's 2 px pad off): the fill's top and bottom pad rows are its long runs of want, joined when
    they span the same x within 20 rows (the spot bar's full-width run and the spots' 4 px lines left out)"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    w, h = im.size
    px = list(im.getdata())
    runs = []
    for y in range(h):
        x = 0
        while x < w:
            if _near_rgb(px[y * w + x], want, slack):
                x1 = x
                while x1 + 1 < w and _near_rgb(px[y * w + x1 + 1], want, slack):
                    x1 += 1
                if min_w <= x1 - x + 1 <= max_w:
                    runs.append((y, x, x1))
                x = x1 + 1
            else:
                x += 1
    out = []        # [first x, top, last x, bottom, the runs' latest start, earliest end]
    for y, x0, x1 in runs:
        for b in out:
            if abs(b[0] - x0) <= 3 and abs(b[2] - x1) <= 3 and 0 <= y - b[3] <= 20:
                b[3] = y
                b[4], b[5] = max(b[4], x0), min(b[5], x1)
                break
        else:
            out.append([x0, y, x1, y, x0, x1])
    # its letters' box inside the fill's inner edges (the spot's line above it joins its top rows 2 px wider, 12-04)
    return [(box[0] + b[4] + 2, box[1] + b[1] + 2, box[0] + b[5] - 2, box[1] + b[3] - 1)
            for b in out if b[3] - b[1] >= 8]


def _magenta(c):
    return c[0] > c[1] + 40 and c[2] > c[1] + 25


def _green(c):
    return c[1] > c[0] + 40 and c[1] > c[2] + 15


def _cyan(c):
    return c[2] > c[0] + 40 and c[1] > c[0] + 40


def _dark(c, lim=40):
    return max(c) < lim


def _coloured(path, box=(0, 0, 800, 480)):
    """Whether the screen's theme draws in colours at all (an amber or one-bit theme: no colour judged, LOOK)"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box).resize((200, 120))
    hues = set()
    for c in im.getdata():
        if max(c) > 90 and max(c) - min(c) > 50:
            hues.add(max(range(3), key=lambda i: c[i]) * 10 + min(range(3), key=lambda i: c[i]))
    return len(hues) >= 3


def _close_to(a, b, tol=25):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _row_of(rows, word):
    """The first OCR row holding word (compared loosely)"""
    w = oa.squash(word)
    for x in rows:
        if w and w in oa.squash(x["text"]):
            return x
    return None


def _word_box(row, word):
    w = oa.squash(word)
    for t, b in row["words"]:
        if w and (w in oa.squash(t) or oa.squash(t) in w and len(oa.squash(t)) >= 3):
            return b
    return None


# ---- a headless Chromium on the radio's pages (the cards are drawn by the page's script) ----

CARD_JS = """(sels) => { const out = {}; for (const s of sels) { const e = document.querySelector(s);
  out[s] = e ? {t: e.innerText.replace(/\\s+/g, ' ').trim(), c: getComputedStyle(e).color,
                shown: !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)} : null; } return out; }"""


_BR = threading.local()


@contextlib.contextmanager
def _browser():
    """A headless Chromium; the one already open on this thread when there is one (a second sync_playwright there is
    refused, 'Sync API inside the asyncio loop': winlink-connections read its card inside the open mailbox, 12-04)"""
    cur = getattr(_BR, "br", None)
    if cur is not None:
        yield cur
        return
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    br = pw.chromium.launch(headless=True)
    _BR.br = br
    try:
        yield br
    finally:
        _BR.br = None
        br.close()
        pw.stop()


def _page_read(r, path, sels, wait=4.5):
    """The selectors' text, colour and whether shown, on r's page (by its own name, as a person opens it)"""
    with _browser() as br:
        page = br.new_page()
        try:
            page.goto(f"http://{r.host}{path}", wait_until="domcontentloaded", timeout=30000)
            time.sleep(wait)                    # the Winlink page renders every 2 s
            return page.evaluate(CARD_JS, list(sels))
        finally:
            page.close()                        # a browser shared with an open one (the mailbox's) keeps no pages


def _red(css):
    m = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", css or "")
    if not m:
        return False
    r_, g, b = (int(v) for v in m.groups())
    return r_ > g + 60 and r_ > b + 40


def _t(card, sel):
    return (card.get(sel) or {}).get("t", "")


def _is_red(card, sel):
    return _red((card.get(sel) or {}).get("c"))


# ---- the DX cluster ----

def _ensure_open(o, action, name):
    """App action open on both: left as it is where both show it ('open N' on an open app closes it), else opened on
    both from the Sentry (orch_cov_apps.open_both)"""
    if all(oa.win(r).startswith(name) for r in o.r.values()):
        return
    for r in o.r.values():
        if oa.win(r).startswith(name):
            r.send("close")
            r.wait(f"{name} closed", lambda r=r: not oa.win(r).startswith(name), 6)
    oa.open_both(o, action, name)


def _cl_alerts_clear(r):
    """Every alert on r's web page taken away (cluster.conf is kept around the test)"""
    for _ in range(60):
        al = wi.cl_state(r).get("alerts") or []
        if not al:
            return
        wi._web(r, f"/api/cluster/alerts/{len(al) - 1}", "DELETE")


def _cl_alert(r, pattern, bands=(), mode=""):
    wi._web(r, "/api/cluster/alerts", "POST", {"pattern": pattern, "bands": list(bands), "mode": mode})
    time.sleep(2.5)                         # FAT's 2 s: the GUI takes it at its next look


def _cl_link(r, enabled, login=None):
    """The cluster link on or off from the web's Link card, the login as it was unless given"""
    if login is None:
        login = wi.cl_state(r).get("login", "")
    wi._web(r, "/api/cluster/link", "POST", {"enabled": bool(enabled), "login": login})


def _new_seen(r, pat, before, secs):
    """A new line for pat in /tmp/cluster_alerts_seen (a fresh matching spot), waited for; the line"""
    end = time.time() + secs
    while time.time() < end:
        seen = oa.ssh(r, f"cat {wi.SEEN_FILE} 2>/dev/null; true")
        mine = [x for x in seen.splitlines() if x.startswith(pat + "|")]
        if mine and mine[0] not in before:
            return mine[0]
        time.sleep(1.5)
    raise Refused(f"{r.name}: no new {pat} spot in {secs:.0f} s (the cluster's traffic)")


def _seen_now(r):
    return oa.ssh(r, f"cat {wi.SEEN_FILE} 2>/dev/null; true")


def _busy_prefix(L):
    c = collections.Counter(x["c"][0].upper() for x in L if x["c"] and x["a"] <= 10 and x["c"][0].isalpha())
    return (c.most_common(1)[0][0] if c else "K") + "*"


# ---- nets-cluster-alerts ----

def t_cl_alerts(o):
    """Alerts on each radio (classic screen, from the web page): '*/MM' marks the maritime spots (al) and no other; an
    alert for a call alone on its band but for another band leaves it plain, for its own band marks it, with the other
    mode plain again; the filters set to another mode and band, the alert's spot still listed with al (never filtered);
    the popup off: a new matching spot (/tmp/cluster_alerts_seen) shows no popup; popup and beep on (cluster.conf
    alert_popup=1, alert_beep=1, the web reads them back): the next one pops up 'CLUSTER ALERT' at once and MFK during
    it tunes its frequency; the Cluster app (All bands) draws the alert rows with 'ALERT' in magenta (on the Sentry's
    amber theme: the theme's own alert colour). cluster.conf put back"""
    _net("the DX cluster's spots, alerts set through the web page")
    _mods()
    res, look = {}, []
    try:
        with wi.kept_each(o, wi.CONF):
            with o.step("'*/MM' on each: the /MM spots marked, no other") as s:
                def mm(n, r):
                    oc.classic(r)
                    _cl_alerts_clear(r)
                    wi.cl_filters(r)
                    _cl_alert(r, "*/MM")

                    def rule(L):
                        bad = [x for x in L if bool(x.get("al")) != x["c"].upper().endswith("/MM")]
                        return f"'*/MM' marked or left out wrongly: {bad[0]}" if bad else None
                    L = wi.spots_until(r, rule, 20, "'*/MM'", every=3.0)
                    mmz = [x for x in L if x["c"].upper().endswith("/MM")]
                    _cl_alerts_clear(r)
                    return {"mm_spots": len(mmz), "of": len(L)}
                res["mm"] = oa.each(o, mm, wait=90)
                s.confirm(str(res["mm"]))
            with o.step("a call alone on its band: an alert for another band leaves it plain; its own band marks "
                        "it; the other mode leaves it plain") as s:
                def band_mode(n, r):
                    L = wi.spots(r)
                    cnt = collections.Counter(x["c"].upper() for x in L)
                    cand = [x for x in L if wi.band_of(x["f"]) in wi.HF and cnt[x["c"].upper()] == 1
                            and x["m"] in ("CW", "SSB", "DIG") and re.fullmatch(r"[A-Z0-9]{3,10}", x["c"].upper())]
                    if not cand:
                        raise Refused(f"{n}: no CW/SSB/DIG call alone in its list ({len(L)} spots)")
                    x = cand[0]
                    call, b = x["c"].upper(), wi.band_of(x["f"])
                    other = next(h for h in wi.HF if h != b)
                    other_mode = "SSB" if x["m"] != "SSB" else "CW"

                    def marked(want, secs=12.0):
                        """(al, listed) of the spot, asked again until al reads want or secs went by"""
                        end = time.time() + secs
                        while True:
                            y = wi._spot_of(wi.spots(r), call, x["f"])
                            got = (bool(y and y.get("al")), y is not None)
                            if got[0] == want or not got[1] or time.time() > end:
                                return got
                            time.sleep(2.0)
                    out = {"call": f"{call} {b} {x['m']}"}
                    _cl_alert(r, call, [wi.band_num(other)])
                    out["other_band"] = marked(False, 6.0)
                    wi._web(r, "/api/cluster/alerts/0", "PUT", {"pattern": call, "bands": [wi.band_num(b)], "mode": ""})
                    time.sleep(2.5)
                    out["own_band"] = marked(True)
                    wi._web(r, "/api/cluster/alerts/0", "PUT", {"pattern": call, "bands": [wi.band_num(b)],
                                                                 "mode": other_mode})
                    time.sleep(2.5)
                    out["other_mode"] = marked(False)
                    wi._web(r, "/api/cluster/alerts/0", "PUT", {"pattern": call, "bands": [], "mode": x["m"]})
                    time.sleep(2.5)
                    out["own_mode"] = marked(True)
                    if out["other_band"][0] or out["other_mode"][0]:
                        raise Refused(f"{n}: marked by an alert for another band or mode: {out}")
                    if not (out["own_band"][0] or not out["own_band"][1]) or not (out["own_mode"][0] or
                                                                                 not out["own_mode"][1]):
                        raise Refused(f"{n}: not marked by an alert for its own band or mode: {out}")
                    out["spot"] = x
                    return out
                res["band_mode"] = oa.each(o, band_mode, wait=120)
                s.confirm(str({n: {k: v for k, v in d.items() if k != "spot"} for n, d in res["band_mode"].items()}))
            with o.step("the filters on another mode and band: the alert's spot still listed with al") as s:
                def unfiltered(n, r):
                    x = res["band_mode"][n]["spot"]
                    m2 = "SSB" if x["m"] != "SSB" else "CW"
                    b2 = next(h for h in ("20m", "40m", "15m") if h != wi.band_of(x["f"]))
                    wi.cl_filters(r, modes=[m2], bands=[wi.band_num(b2)])

                    def check(L):
                        if not any(y["c"].upper() == x["c"].upper() and y.get("al") for y in L):
                            return f"{x['c']} not listed with al under the {m2} {b2} filter"
                        bad = [y for y in L if not y.get("al") and (y["m"] != m2 or wi.band_of(y["f"]) != b2)]
                        return f"{len(bad)} spots outside the filter, e.g. {bad[0]}" if bad else None
                    wi.spots_until(r, check, 60, "the alert past the filters")
                    wi.cl_filters(r)
                    _cl_alerts_clear(r)
                    return f"{x['c']} kept under {m2} {b2}"
                res["unfiltered"] = oa.each(o, unfiltered, wait=90)
                s.confirm(str(res["unfiltered"]))
            with o.step("the popup off: a new matching spot, no popup") as s:
                def quiet(n, r):
                    pat = _busy_prefix(wi.spots(r))
                    wi._web(r, "/api/cluster/alert-options", "POST", {"popup": False, "beep": False})
                    _cl_alert(r, pat)
                    line = _new_seen(r, pat, _seen_now(r), 240)
                    p = oa.shot(o, r, "cluster alert popup off")
                    txt = oa.ocr(p, box=wi.ALERT_BOX, psm=6) + oa.ocr(p, box=wi.ALERT_BOX, psm=11)
                    if oa.ocr_has(txt, "CLUSTER ALERT"):
                        raise Refused(f"{n}: a popup with the popup off ({line})")
                    return {"pattern": pat, "seen": line}
                res["off"] = oa.each(o, quiet, wait=300)
                s.confirm(str(res["off"]))
            with o.step("popup and beep on (cluster.conf, the web): the next matching spot pops up at once, MFK "
                        "tunes it") as s:
                def loud(n, r):
                    pat = res["off"][n]["pattern"]
                    wi._web(r, "/api/cluster/alert-options", "POST", {"popup": True, "beep": True})
                    time.sleep(2.5)
                    conf = oa.ssh(r, f"cat {wi.CONF}")
                    st = wi.cl_state(r)
                    if "alert_popup=1" not in conf or "alert_beep=1" not in conf or not (st["popup"] and st["beep"]):
                        raise Refused(f"{n}: the options not saved: popup {st['popup']} beep {st['beep']}")
                    line = _new_seen(r, pat, _seen_now(r), 300)
                    hz = int(line.split("|")[1])
                    p = oa.shot(o, r, "cluster alert popup on")
                    wi._keys(r, "MFK")              # within the popup's 10 s: the picture is read after
                    txt = oa.ocr(p, box=wi.ALERT_BOX, psm=6) + oa.ocr(p, box=wi.ALERT_BOX, psm=11)
                    if not oa.ocr_has(txt, "CLUSTER ALERT"):
                        raise Refused(f"{n}: {line!r} seen, no popup ({' '.join(txt.split())[:100]!r})")
                    r.wait(f"the dial on the alert's {hz}", lambda: int(r.state.get("freq", 0)) == hz, 4)
                    return {"seen": line, "tuned": hz}
                with wi._apart("nets-cluster-alerts: each radio tunes its own alert's spot"):
                    res["on"] = oa.each(o, loud, wait=340)
                    oa.align(o)
                s.confirm(str(res["on"]))
            with o.step("the Cluster app (All bands): the alert rows with 'ALERT' in magenta") as s:
                with wi.cfg_each(o, {"cluster_all_bands": 1}):
                    oa.open_both(o, 113, "Cluster")
                    time.sleep(1.5)
                    rows = {}
                    for n, r in o.r.items():
                        p = oa.shot(o, r, "cluster alert rows")
                        row = _row_of(_tsv_rows(p, oa.WINDOW_BOX), "ALERT")
                        if not row:
                            raise Refused(f"{n}: no ALERT row in the app")
                        c = _ink(p, _word_box(row, "ALERT") or row["box"])
                        rows[n] = {"row": row["text"][:60], "ink": c}
                        if not _coloured(p):
                            # the Sentry's amber: 'ALERT' in the theme's own alert text colour (SY_SOFT, 12-04)
                            want = _theme_rgb(r, "alert_text")
                            rows[n]["theme"] = want
                            if want is None:
                                look.append(f"{n}: a theme without colours, the ALERT's colour {c} by eye")
                            elif not _near_rgb(c, want):
                                raise Refused(f"{n}: 'ALERT' drawn in {c}, not the theme's alert text {want}")
                        elif not _magenta(c):
                            raise Refused(f"{n}: 'ALERT' drawn in {c}, not magenta")
                s.confirm(str(rows))
        said = f"alerts: bands and mode, '*/MM' {res['mm']}, never filtered, popup off and on {res['on']}, the " \
               f"app's rows magenta"
        return (None if look else True), said + (f"; LOOK: {look}" if look else ""), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-cluster-band-list ----

KHZ_RX = re.compile(r"(\d{1,3})[.,](\d{3})(?:[.,](\d))?")


def _close_digits(a, b):
    """Two runs of digits alike but for one OCR lookalike (orch_cov_w_internet._loose makes 6 and 8 a 0)"""
    a, b = wi._loose(a), wi._loose(b)
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


def _khz_like(word, f):
    """An OCR word holds f's kHz: its digits' last ones (a stray mark before them read '1' or a letter: '114842',
    'K¥14874', 12-04) alike but for one look-alike"""
    k, d = str(f // 1000), re.sub(r"[^0-9]", "", word.replace("@", "0"))
    return len(d) >= len(k) and _close_digits(d[-len(k):], k)


def _row_hz(text):
    """A list row's frequency from its first number ('14.074.0' or '144.300'), Hz, or None"""
    text = re.sub(r"[,.]+", ".", text.replace("O", "0").replace("o", "0").replace("@", "0"))
    m = KHZ_RX.search(text)
    if not m:
        return None
    return int(m.group(1)) * 1000000 + int(m.group(2)) * 1000 + int(m.group(3) or 0) * 100


# The Sentry font's look-alikes in calls, made one on top of orch_cov_w_internet's LOOSE (12-04: a 6-letter call in the
# list read with its Z a 2 and its 7 a '?', 2 of its 3 rows matched; the slashed 0 reads 4 or B, 9 reads S, 7 reads ?,
# % or T)
CALL_FOLD = str.maketrans({"Z": "2", "?": "7", "%": "7", "T": "7", "4": "0", "B": "0", "9": "5", "G": "0"})


def _cfold(s):
    """A call (or an OCR word) with its look-alikes made one, letters and digits only"""
    return wi._loose((s or "").upper().translate(CALL_FOLD))


def _unstar(word):
    """A call as read without the '*' after it (read '*x' too: 'ADYN*x', 12-04)"""
    return re.sub(r"\*[xX+]?$", "", word)


def _call_like(word, call, least=0.75):
    """An OCR word reads like call: compared with the lookalikes made one (_cfold)"""
    import difflib
    a, b = _cfold(call), _cfold(_unstar(word))
    return len(a) >= 3 and difflib.SequenceMatcher(None, a, b).ratio() >= least


APP_CALL_X = 310         # the Cluster app's call column ends here (landscape px): the spotter's call is right of it


def _match_rows(rows, spots, least=0.75, xmax=None):
    """[(row index, its spot)]: each OCR row matched to the spot whose call it reads like best (one row a spot);
    xmax: only the words starting left of it (the app's call column: 12-04, one row matched by its spotter's call,
    the call of a spot of its own 55 kHz up, and the order read wrong)"""
    import difflib
    out, used = [], set()
    for i, x in enumerate(rows):
        words = [_cfold(_unstar(w)) for w, b in x["words"] if xmax is None or b[0] < xmax]
        best, score = None, 0.0
        for k, sp in enumerate(spots):
            c = _cfold(sp["c"])
            if len(c) < 3 or k in used:
                continue
            sc = max((difflib.SequenceMatcher(None, c, w).ratio() for w in words), default=0.0)
            if sc > score:
                best, score = k, sc
        if best is not None and score >= least:
            used.add(best)
            out.append((i, spots[best]))
    return out


def _col_title_read(p, band, order):
    """The cluster column's title off a picture (wi._col_title): as read, else its bright pixels only (a spot's call
    seen through the column behind the title read 'Freq' as 'spfqeq', 12-04); the band word alike, as the screen's
    0 reads 4 (20m read 24m): (title or None, the text read)"""
    def ok(m):
        return m and m[1] == order and (band is None or oa.ocr_alike(m[0], band))
    txt = oa.ocr(p, box=wi.COLUMN_BOX, psm=6, scale=3)
    m = wi._col_title(txt)
    if not ok(m):
        t2 = "\n".join(x["text"] for x in _tsv_rows(p, wi.COLUMN_BOX, bright=140))
        m2 = wi._col_title(t2)
        if ok(m2) or not m:
            m, txt = m2, t2
    return (m if ok(m) else None), txt


def _col_lines(p, spots):
    """The cluster column's rows matched to spots, top down: as read (the dim old rows), then its bright pixels only
    for the spots not matched (the young rows over the waterfall seen through it): (lines, [(index, spot)])"""
    def below_title(rows):
        # the box takes in the frequency scale over the waterfall (with the spectrum on, 12-04: '14.044 14.046 14.047'
        # matched a spot's kHz and its last digits an age): only the rows under the column's title
        top = next((x["y"] for x in rows if re.search(r"luster|LUSTER", x["text"])), None)
        return rows if top is None else [x for x in rows if x["y"] > top + 4]

    lines = below_title(_tsv_rows(p, wi.COLUMN_BOX))
    pairs = _match_rows(lines, spots)
    seen = {id(x) for _, x in pairs}
    more = below_title(_tsv_rows(p, wi.COLUMN_BOX, bright=140))
    pairs += [(i + len(lines), x) for i, x in _match_rows(more, spots) if id(x) not in seen]
    lines = lines + more
    return lines, sorted(pairs, key=lambda t: lines[t[0]]["y"])


# the column's mode word, with the font's look-alikes for CW ('CH', 'Cl', 'Chl', 'CM', 'cu', 12-04)
COL_MODE_RX = re.compile(r"(?<![A-Z0-9])(CW|SSB|USB|LSB|DIG|FT8|FT4|AM|FM|RTTY|D|C[WHLIMUV1|]{1,2}|TW)(?![A-Z0-9])")


def _col_whole(row):
    """A column row read whole by its own words: its kHz (5 digits, the slashed 0 read '@'), a call (3 or more, a
    letter: its digits read as letters too, 'kISOEZ') and its age last ('13m'; 1m read 'im')"""
    ws = [w for w, _ in row["words"]]
    return len(ws) >= 3 and re.fullmatch(r"[0-9@]{5}", ws[0]) is not None and len(ws[1]) >= 3 and \
        re.search(r"[A-Za-z]", ws[1]) is not None and re.fullmatch(r"(\d{1,2}|[iIl|])m", ws[-1]) is not None


def _col_ages(lines):
    """The column's rows by the age they show: ([call boxes under 2 min], [(call box, its role) 10 min or more]: 10-29
    min the theme's age_old, 30 and over its text_mute, cluster_column.c age_color); a row its kHz (5 digits, the
    slashed 0 read '@'), its call (the next word: 3 or more, a letter) and its age last ('13m'; 1m read 'im')"""
    young, old = [], []
    for row in lines:
        ws = row["words"]
        if len(ws) < 3 or not re.fullmatch(r"[0-9@]{5}", ws[0][0]) or len(ws[1][0]) < 3 or \
                not re.search(r"[A-Za-z]", ws[1][0]):
            continue
        m = re.fullmatch(r"(\d{1,2}|[iIl|])m", ws[-1][0])       # a word of its own: '41m' read 'dim' was 1m
        if not m:
            continue
        age = 1 if m.group(1) in "iIl|" else int(m.group(1))
        if age < 2:
            young.append(ws[1][1])
        elif age >= 10:
            old.append((ws[1][1], "age_old" if age < 30 else "text_mute"))
    return young, sorted(old, key=lambda x: x[1] != "age_old")     # 10-29 min first


def _list_view(p):
    """The Cluster app's rows read off a picture: (rows with their Hz, the VFO row's index or None)"""
    rows = [x for x in _tsv_rows(p, oa.WINDOW_BOX, by_line=True) if x["y"] > oa.WINDOW_BOX[1] + 36]
    # VFO as a word of its own read loosely: its V read Y, its O 0 (12-07: '> 7,600.90 YFO' on the X6200; the same
    # row as before on all 32 saved band list pictures)
    vfo = next((i for i, x in enumerate(rows) if oa.ocr_has(x["text"], "VFO") or
                re.search(r"(?<![A-Z0-9])[VY]F[O0](?![A-Z0-9])", x["text"])), None)
    for x in rows:
        x["hz"] = _row_hz(x["text"])
    return rows, vfo


def t_cl_band_list(o):
    """The Cluster app (Band, Order Freq) on the busiest HF band, the web filters narrowed to it so the remote's 80
    spots are the app's: the dial on a spot S1 with a neighbour: the rows read top to bottom are in frequency order with
    the VFO row where the dial falls among them; the rows within 3 kHz of the dial on a ground of their own, the others
    on the plain one; a spot under 2 minutes old carries a green '*' after its call (the Sentry's: its own);
    Tune tunes the nearest spot (the selection follows the dial); the dial on a spot S2 far off: the VFO row and the
    near rows follow it. cluster.conf and the view put back"""
    _net("the DX cluster's spots in the Cluster app")
    _mods()
    res, look = {}, []
    try:
        with wi.kept_each(o, wi.CONF), wi.cfg_each(o, {"cluster_all_bands": 0, "cluster_order": 0}):
            with o.step("the busiest HF band alone; S1 with a neighbour within 3 kHz, S2 10 kHz off or more") as s:
                band = wi._busiest_band(wi.spots(o.r[H.A]), least=5)
                res["narrow"] = oa.each(o, lambda n, r: (_cl_alerts_clear(r), wi._whole_list(r, [band]))[1], wait=120)
                LA, LB = wi.spots(o.r[H.A]), wi.spots(o.r[H.B])
                cand = wi._common_spot(LA, LB, band)
                fs = sorted(x["f"] for x in LA if wi.band_of(x["f"]) == band)
                # the one with the most spots on its thinner side: the list shows rows both sides of the VFO row (12-04:
                # S1 the band's lowest spot left 3 rows under the VFO row, nothing over it)
                s1 = max((x for x in cand if any(0 < abs(f - x["f"]) <= 2500 for f in fs)), default=None,
                         key=lambda x: min(sum(f < x["f"] for f in fs), sum(f > x["f"] for f in fs), 3))
                if not s1:
                    raise Refused(f"no spot on {band} with a neighbour within 2.5 kHz in both lists")
                s2 = next((x for x in cand if abs(x["f"] - s1["f"]) >= 10000), None)
                if not s2:
                    raise Refused(f"no second spot 10 kHz from {s1['c']} on {band}")
                res.update(band=band, s1=f"{s1['c']} {s1['f']}", s2=f"{s2['c']} {s2['f']}")
                s.confirm(str({k: res[k] for k in ("band", "s1", "s2")}))

            def judge(n, r, dial, label):
                p = oa.shot(o, r, label)
                rows, vfo = _list_view(p)
                L = [x for x in wi.spots(r) if wi.band_of(x["f"]) == band]
                matched = _match_rows(rows, L, xmax=APP_CALL_X)     # by the call (OCR's digits: no frequency to trust)
                # each row's frequency: its spot's or the row's own as read, whichever keeps the order: the remote's
                # 80 spots lack some of the app's (61 of 108), and the call matched another spot of the same call or a
                # call alike (12-04: a row on 14.044.0 matched its call's spot on 14.048; a row on 14.047.0 matched a
                # call alike on 14.265), while OCR misreads the row's digits too ('14,.8@43,9' for 14.043.9, 14.004.0
                # for 14.044.0). The rows in the list's order with the VFO row's dial among them, each the least of
                # its two that is not under the row before it: in order if each has one
                if vfo is None or len(matched) < 3:
                    raise Refused(f"{n}: the list read: VFO row {vfo}, {len(matched)} rows matched to spots "
                                  f"({[x['text'][:30] for x in rows][:6]})")

                def cands(i, sp):
                    h = rows[i].get("hz")
                    if h is None:
                        return [sp["f"]]
                    if wi.band_of(h) == band:
                        return sorted({sp["f"], h})
                    # off the band: the slashed 0 read 4, 6 or 8 ('14,839.80' for a row's 14.039.0, whose call's
                    # spot the remote had on 14.292 alone; '14,436.86' for 14.036.0, 12-04), each such digit of its
                    # kHz a 0 in turn, where that lands on the band
                    k = str(h // 1000)
                    return sorted({sp["f"]} | {v for v in (int(k[:j] + "0" + k[j + 1:]) * 1000 + h % 1000
                                                           for j in range(len(k)) if k[j] in "468")
                                               if wi.band_of(v) == band})
                seq_c = sorted([(i, cands(i, sp), sp["c"]) for i, sp in matched] + [(vfo, [dial], "VFO")],
                               key=lambda x: x[0])
                prev, hz = 0, []
                for i, cs, c in seq_c:
                    f = next((x for x in cs if x >= prev), None)
                    if f is None:
                        raise Refused(f"{n}: the rows not in frequency order: {c} ({cs}) under {prev} "
                                      f"({[(c_, cs_) for _, cs_, c_ in seq_c]})")
                    prev = f
                    if i != vfo:
                        hz.append((i, f))
                above = [f for i, f in hz if i < vfo]
                below = [f for i, f in hz if i > vfo]
                if (above and max(above) > dial) or (below and min(below) < dial):
                    raise Refused(f"{n}: the VFO row (row {vfo}) not where {dial} falls: above {above[-2:]}, below "
                                  f"{below[:2]}")
                plain = None
                near_ok, far_ok = [], []
                for i, f in hz:
                    bg = _row_bg(p, rows[i])
                    if abs(f - dial) <= 3000:
                        near_ok.append((f, bg))
                    else:
                        far_ok.append((f, bg))
                        plain = plain or bg
                bad_near = [f for f, bg in near_ok if plain is not None and _close_to(bg, plain, 12)]
                bad_far = [f for f, bg in far_ok if not _close_to(bg, plain, 12)]
                if bad_near or bad_far:
                    raise Refused(f"{n}: the 3 kHz rule's grounds: near rows on the plain ground {bad_near}, far rows "
                                  f"on another {bad_far} (plain {plain})")
                stars, fresh_rows = [], 0
                for i, sp in matched:
                    if sp["a"] > 1:
                        continue
                    fresh_rows += 1
                    words = rows[i]["words"]
                    k = next((j for j, (t, _) in enumerate(words) if _call_like(t, sp["c"])), None)
                    nxt = words[k + 1] if k is not None and k + 1 < len(words) else None
                    # the star glyph read '*x' at the call's end too ('ADYN*x', 12-04)
                    star = words[k][1] if k is not None and re.search(r"\*[xX+]?$", words[k][0]) else \
                        nxt[1] if nxt and nxt[0] in ("*", "x", "X", "+", "*x") else None
                    if star:
                        stars.append((sp["c"], _glyph_ink(p, (star[2] - 10, star[1], star[2], star[3]))))
                if fresh_rows and not stars:
                    look.append(f"{n}: {fresh_rows} rows of spots under 2 minutes, no '*' read by OCR after their calls")
                if stars and _coloured(p) and not any(_green(c) for _, c in stars):
                    raise Refused(f"{n}: the '*' drawn in {stars[0][1]}, not green")
                if stars and not _coloured(p):
                    want = _theme_rgb(r, "new")         # the Sentry's amber: the theme's own 'new' colour
                    if want is None:
                        look.append(f"{n}: the '*' colour by eye (a theme without colours: {stars[0][1]})")
                    elif not any(_near_rgb(c, want, 40) for _, c in stars):
                        raise Refused(f"{n}: the '*' drawn in {stars[0][1]}, not the theme's new-spot colour {want}")
                return {"rows": len(hz), "vfo_row": vfo, "near": [f for f, _ in near_ok], "stars": stars[:3]}

            with o.step("the app open on both on S1: order, the VFO row, the near rows, the fresh '*'; Tune tunes "
                        "the nearest") as s:
                oa.open_both(o, 113, "Cluster", s1["f"], USB)
                time.sleep(1.5)

                def at_s1(n, r):
                    out = judge(n, r, s1["f"], "band list s1")
                    t0 = time.time()
                    oa.press_label(r, r"^Tune$", CL_NAMES)
                    x = wi._check_tuned(r, [s1], t0, "Tune on S1")
                    if (x["c"], x["f"]) != (s1["c"], s1["f"]) and wi._spot_of(wi.spots(r), s1["c"], s1["f"]):
                        raise Refused(f"{n}: the dial on {s1['c']}, Tune tuned {x['c']} {x['f']}")
                    out["tuned"] = x["c"]
                    return out
                with wi._apart("nets-cluster-band-list: each radio tunes the spot its own list selects"):
                    try:
                        res["s1"] = oa.each(o, at_s1, wait=90)
                    finally:
                        # together again when one radio's judge failed too: the other went on to its Tune (12-04:
                        # the X6200 in CW, the X6100 in USB, OUT OF SYNC over the real failure)
                        oa.align(o, s1["f"], USB)
                s.confirm(str(res["s1"]))
            with o.step("the dial on S2: the VFO row and the near rows follow") as s:
                o.both({"freq": s2["f"], "mode": USB})
                time.sleep(1.5)
                res["s2"] = oa.each(o, lambda n, r: judge(n, r, s2["f"], "band list s2"), wait=60)
                s.confirm(str(res["s2"]))
        return (None if look else True), f"the band list on {res['band']}: {res['s1']}; followed to S2 " \
                                         f"{res['s2']}" + (f"; LOOK: {look}" if look else ""), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-cluster-column ----

def _mfk_now(r):
    """The MFK's control's name off the remote's cfg? mfk_ctrl ("Name: value (edit|choose)"), or '' on a GUI without
    it"""
    try:
        return str(oa.cfg(r, "mfk_ctrl")).split(":")[0].strip()
    except Refused:
        return ""


def _mfk_items(o, r, names, turns=40):
    """The MFK's controls met turning it through them (cfg? mfk_ctrl's name, as the knob line says it; the message box
    where the GUI has no mfk_ctrl): the names among names seen, in turns at most; stops on the last one seen when
    names is a single name (12-04: the knob line's words never come to the message box, 'only []' on both)"""
    nxt = str(oa.cfg(r, "knob_press_next")) == "1"
    if not nxt:
        wi._keys(r, "MFK")                  # a press: the knob chooses the control
    seen = set()
    try:
        for _ in range(turns):
            t0 = time.time()
            if nxt:
                wi._keys(r, "MFK")
            else:
                r.send("knob mfk 1")
                time.sleep(0.6)
            said = " ".join(oa.msgs_since(r, t0)) + " | " + _mfk_now(r)
            seen |= {x for x in names if x in said}
            if seen == set(names):
                break
    finally:
        if not nxt:
            wi._keys(r, "MFK")              # back to changing its value
    return seen


def _age_pair(LA, LB, near=3):
    """(band, Hz between them) of a spot under 2 minutes and one of 10-30 minutes in both lists, at most near
    rows apart by frequency on a band of 5 spots or more: with the VFO between them the column (by frequency, the VFO
    row in the middle) shows both, to compare their colours. None if the lists have no such pair (only fresh
    spots after a GUI restart: the cluster sends its last ones anew, 12-04)"""
    kb = {(x["c"], x["f"]) for x in LB}
    for band, _ in collections.Counter(wi.band_of(x["f"]) for x in LA if wi.band_of(x["f"]) in wi.HF).most_common():
        L = sorted((x for x in LA if wi.band_of(x["f"]) == band), key=lambda x: x["f"])
        if len(L) < 5:
            break
        for i, x in enumerate(L):
            if x["a"] >= 2 or (x["c"], x["f"]) not in kb:
                continue
            for y in L[max(0, i - near):i + near + 1]:
                if 10 <= y["a"] < 30 and (y["c"], y["f"]) in kb and y["f"] != x["f"]:
                    return band, (x["f"] + y["f"]) // 2 // 100 * 100
    return None


def t_cl_column(o):
    """The cluster column (classic screen, from the web Display page) on both: right of the waterfall its title
    'Cluster <band> - Freq' and rows of kHz, call, mode and age ('3m'), the VFO row among them; the calls coloured by
    age (a spot under 2 minutes in another colour than one over 10: the Sentry's own two); Order Time: the
    title reads Time and the top row is the band's newest spot; while it is shown the MFK's controls hold 'Cluster
    order' and 'Cluster bands', turning each changes cluster_order / cluster_all_bands; the column off: neither among
    them. Every setting put back"""
    _net("the DX cluster's spots in the cluster column")
    _mods()
    res, look = {}, []
    col0 = {n: oa.cfg(r, "cluster_column") for n, r in o.r.items()}

    def disp(name, val):
        for n, r in o.r.items():
            wi._web(r, "/api/display", "POST", {"name": name, "val": val})
            oa.wait_cfg(r, name, lambda v: str(v) == str(val), name)
        time.sleep(1.5)
    try:
        with wi.kept_each(o, wi.CONF), wi.cfg_each(o, {"cluster_order": 0, "cluster_all_bands": 0}):
            with o.step("the column on: its title, rows of kHz, call, mode, age; colours by age") as s:
                for r in o.r.values():
                    oc.classic(r)
                LA, LB = wi.spots(o.r[H.A]), wi.spots(o.r[H.B])
                band = wi._busiest_band(LA, least=5)
                # the web filters narrowed to the band: the remote's list is the newest 80 of every band, and the
                # column's older rows were not in it (12-04: rows of 8m and 4m read whole, no spot to match them;
                # the 10-30 min ones of an age pair never in both lists). The band alone, no max age as the band
                # list's _whole_list sets (7 min on a busy 20m: no 10-30 min spot left to show)
                res["narrow"] = oa.each(o, lambda n, r: (wi.cl_filters(r, bands=[wi.band_num(band)]),
                                                         len(wi.spots(r)))[1], wait=60)
                LA, LB = wi.spots(o.r[H.A]), wi.spots(o.r[H.B])
                pair = _age_pair(LA, LB)
                if pair:
                    band = pair[0]
                cand = wi._common_spot(LA, LB, band)
                if not cand:
                    raise Refused(f"no spot alone on its frequency on {band}")
                o.both({"freq": pair[1] if pair else cand[0]["f"] + 200, "mode": USB_D})
                disp("cluster_column", 1)
                if not pair:
                    # the remote's newest 80 of a busy band span some 10 minutes (12-04: 20m), so no 10-30 min spot
                    # to place the dial by: the dial beside each fresh spot in turn (the column shows three rows
                    # either side) till both columns show a pair by the ages their rows show
                    fresh = sorted({x["f"] for x in LA if wi.band_of(x["f"]) == band and x["a"] < 2})
                    for f in fresh[:8]:
                        o.both({"freq": f + 200, "mode": USB_D})
                        time.sleep(2.0)
                        shown = oa.each(o, lambda n, r: all(_col_ages(_col_lines(oa.shot(o, r, "column pair?"),
                                                                                   [])[0])), wait=30)     # both lists
                        res.setdefault("tried", []).append((f + 200, shown))
                        if all(shown.values()):
                            break

                def rows(n, r):
                    p = oa.shot(o, r, "cluster column rows")
                    m, txt = _col_title_read(p, band, "FREQ")
                    if not m:
                        raise Refused(f"{n}: the title is not 'Cluster {band} - Freq' ({' '.join(txt.split())[:100]!r})")
                    L = [x for x in wi.spots(r) if wi.band_of(x["f"]) == band]
                    lines, pairs = _col_lines(p, L)
                    full = []
                    for i, x in pairs:
                        row = lines[i]
                        toks = [wi._loose(t) for t, _ in row["words"]]
                        has_khz = any(_close_digits(t, str(x["f"] // 1000)) for t in toks)
                        # the font's look-alikes: '0m' read 'am', 'Bm', '&m' (CW's: COL_MODE_RX)
                        has_age = re.search(r"(?:\d{1,3}\s*[mn]?|[0-9A-Za-z&@|]{1,2}\s*[mn])\s*$",
                                            row["text"]) is not None     # '1m' read 'im', 'dm' too
                        has_mode = COL_MODE_RX.search(row["text"].upper())
                        if has_khz and has_age:
                            full.append((x, row, bool(has_mode)))
                    if not full:
                        # rows whole by their own words where none is among the remote's spots: the older rows the
                        # dial was put among for an age pair (12-04: '14435 KA?MDM CW 44m', no spot of it sent)
                        full = [(None, row, bool(COL_MODE_RX.search(row["text"].upper())))
                                for row in lines if _col_whole(row)]
                    if not full:
                        raise Refused(f"{n}: no row with a call, its kHz and its age ({[x['text'] for x in lines][:5]})")
                    if not any(m_ for _, _, m_ in full):
                        raise Refused(f"{n}: no row shows a mode ({[r_['text'] for _, r_, _ in full][:4]})")
                    # the ages the rows show first, each row's call the word after its kHz: the remote's 80 spots
                    # are the newest, the old rows' often not among them (12-04: a 1m row beside two of 13m on the
                    # screen, none of those two in its list), and a row matched to a spot by its call took a box of
                    # the whole row (a blend of its words' colours, (139,125,81)); the matched spots' where the rows
                    # show no pair
                    young, old = _col_ages(lines)
                    if not (young and old):
                        young = young or [_word_box(r_, x["c"]) or r_["box"] for x, r_, _ in full if x and x["a"] < 2]
                        old = old or [(_word_box(r_, x["c"]) or r_["box"], "age_old" if x["a"] < 30 else "text_mute")
                                      for x, r_, _ in full if x and x["a"] >= 10]
                    colours = {}
                    if young and old:
                        cy, co = _ink(p, young[0]), _ink(p, old[0][0])
                        colours = {"young": cy, "old": co, "old_role": old[0][1]}
                        if not _coloured(p):
                            # the Sentry's amber: under 2 min the theme's 'new', 10-30 min its 'age_old', older its
                            # 'text_mute' (12-04)
                            wy, wo = _theme_rgb(r, "new"), _theme_rgb(r, old[0][1])
                            if wy is None or wo is None:
                                look.append(f"{n}: age colours by eye (a theme without colours)")
                            elif not (_near_rgb(cy, wy, 40) and _near_rgb(co, wo, 40)):
                                raise Refused(f"{n}: a spot under 2 min drawn {cy}, one over 10 min {co}: not the "
                                              f"theme's {wy} and {wo}")
                        elif _close_to(cy, co, 20):
                            raise Refused(f"{n}: a spot under 2 min and one over 10 min both drawn {cy}")
                    else:
                        look.append(f"{n}: no pair of a fresh and a 10 min or older spot shown to compare colours")
                    return {"title": m[2], "rows": len(full), "colours": colours}
                res["rows"] = oa.each(o, rows, wait=90)
                s.confirm(str(res["rows"]))
            with o.step("Order Time: 'Time' in the title, the newest spot on top") as s:
                disp("cluster_order", 1)

                def newest(n, r):
                    p = oa.shot(o, r, "cluster column time")
                    m, txt = _col_title_read(p, band, "TIME")
                    if not m:
                        raise Refused(f"{n}: Order Time: the title {' '.join(txt.split())[:60]}")
                    L = sorted([x for x in wi.spots(r) if wi.band_of(x["f"]) == band], key=lambda x: x["a"])
                    lines, matched = _col_lines(p, L)
                    if len(matched) < 2 or not L:
                        raise Refused(f"{n}: no rows read in Time order ({[x['text'][:30] for x in lines][:6]})")
                    top = matched[0][1]
                    youngest = L[0]["a"]
                    # a row its spot only where its kHz reads as the spot's too: a row's text takes in a call on the
                    # waterfall seen through the column (12-04: the top row, 0m, matched a 14 min spot); the ages the
                    # rows show read too loosely to judge ('0m' as 'am', 'Gm', '=m', '&m', '4m')
                    kept = [(i, sp) for i, sp in matched if any(_khz_like(t, sp["f"]) for t, _ in lines[i]["words"])]
                    if len(kept) >= 2:
                        top = kept[0][1]
                    ages = [sp["a"] for _, sp in (kept if len(kept) >= 2 else matched)]
                    if top["a"] > youngest + 1 or ages[:4] != sorted(ages[:4]):
                        raise Refused(f"{n}: Time order: the rows' ages top down {ages[:6]}, the newest spot is "
                                      f"{youngest} min old")
                    return {"top": f"{top['c']} {top['a']} min", "ages": ages[:6]}
                res["time"] = oa.each(o, newest, wait=60)
                disp("cluster_order", 0)
                s.confirm(str(res["time"]))
            with o.step("the MFK's controls with the column: 'Cluster order' and 'Cluster bands', each turned "
                        "changes its setting") as s:
                def items(n, r):
                    seen = _mfk_items(o, r, ("Cluster order", "Cluster bands"))
                    if seen != {"Cluster order", "Cluster bands"}:
                        raise Refused(f"{n}: among the MFK's controls only {sorted(seen)} (needs a GUI hook if the "
                                      f"knob's words never reach the message box: the MFK's control as a state key)")
                    out = {}
                    for name, setting in (("Cluster order", "cluster_order"), ("Cluster bands", "cluster_all_bands")):
                        _mfk_items(o, r, (name,))     # stops on it
                        v0 = oa.cfg(r, setting)
                        r.send("knob mfk 1")
                        v1 = oa.wait_cfg(r, f"{setting} turned", lambda v: str(v) != str(v0), setting)
                        r.send("knob mfk -1")
                        oa.wait_cfg(r, f"{setting} back", lambda v: str(v) == str(v0), setting)
                        out[setting] = f"{v0} -> {v1} -> {v0}"
                    return out
                res["mfk"] = oa.each(o, items, wait=240)
                s.confirm(str(res["mfk"]))
            with o.step("the column off: neither item among the MFK's controls") as s:
                disp("cluster_column", 0)

                def gone(n, r):
                    seen = _mfk_items(o, r, ("Cluster order", "Cluster bands"), turns=40)
                    if seen:
                        raise Refused(f"{n}: {sorted(seen)} among the MFK's controls with the column off")
                    return "neither"
                res["off"] = oa.each(o, gone, wait=150)
                s.confirm(str(res["off"]))
        return (None if look else True), f"the cluster column: {res}" + (f"; LOOK: {look}" if look else ""), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                wi._web(r, "/api/display", "POST", {"name": "cluster_column", "val": int(col0[n] or 0)})
            except (Refused, OSError, ValueError) as e:
                o.st.ev(f"{n}: cluster_column not put back: {e}", "bad")
        oa.home_both(o)


# ---- nets-cluster-default-servers ----

DEFAULT_SERVERS = ["DXFUN", "VE7CC", "W3LPL", "K1TTT", "NC7J", "W1NR", "WA9PIE", "K4ZR", "DB0SUE", "GB7DJK", "AE5E",
                   "HamQTH", "IZ7AUH", "ON0DXK", "N2WQ"]


def t_cl_default_servers(o):
    """cluster.conf with no server= and no host= lines (kept and put back; the link off in it, so nothing logs in):
    GET /api/cluster lists the fifteen public clusters, DXFUN dxfun.com:8000 the one in use; the GUI's link file names
    dxfun.com:8000; the Cluster app's page 2 Server list holds them (its head counts 15; DXFUN and the next read in its window of four)"""
    _mods()
    res = {}
    try:
        with wi.kept_each(o, wi.CONF):
            with o.step("a cluster.conf with no server lines (link off): the web's fifteen, DXFUN in use") as s:
                def bare(n, r):
                    oa.ssh(r, f"printf 'enabled=0\\nalert_popup=0\\nalert_beep=0\\n' > {wi.CONF}.t && mv {wi.CONF}.t "
                              f"{wi.CONF}")
                    time.sleep(3.0)
                    st = wi.cl_state(r)
                    names = [x["name"] for x in st["servers"]]
                    if names != DEFAULT_SERVERS or (st["host"], st["port"]) != ("dxfun.com", 8000):
                        raise Refused(f"{n}: the web lists {names} using {st['host']}:{st['port']}")
                    link = wi.cl_link_wait(r, lambda x: x["server"] == "dxfun.com:8000", 20, "the GUI on DXFUN")
                    return {"servers": len(names), "link": link}
                res["web"] = oa.each(o, bare, wait=60)
                s.confirm(str(res["web"]))
            with o.step("the Cluster app's page 2 Server: the list holds them") as s:
                oa.open_both(o, 113, "Cluster")

                def listed(n, r):
                    oa.press_label(r, r"^Server", CL_NAMES)
                    time.sleep(1.0)
                    p, txt = oa.popup_text(o, r, "cluster servers")
                    found = [x for x in DEFAULT_SERVERS if oa.ocr_alike(txt, x)]
                    count = [c for c in re.findall(r"CLUSTER\s+SERVERS\s+(\S+)", txt.upper())
                             if oa.ocr_alike(c, str(len(DEFAULT_SERVERS)))]
                    oa.press_label(r, r"^Server", CL_NAMES)      # Server again closes it
                    # four rows at a time in its window (12-04: DXFUN, VE7CC, W3LPL, K1TTT and '15' in its head)
                    top = [x for x in DEFAULT_SERVERS[:4] if x in found]
                    if "DXFUN" not in found or len(top) < 3 or not count:
                        raise Refused(f"{n}: the Server list read {found}, its count {count} "
                                      f"({' '.join(txt.split())[:120]!r})")
                    return {"read": found, "count": count[0]}
                res["list"] = oa.each(o, listed, wait=60)
                s.confirm(str(res["list"]))
        return True, f"the default servers: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        time.sleep(2.5)
        oa.home_both(o)


# ---- nets-cluster-legacy-bands ----

LEGACY_BANDS = "160,80,60,40,30,20,17,15,12,10,6"


def t_cl_legacy_bands(o):
    """A band filter as v0.3.7 saved it (filter_bands without 4, 2 and 70, written over SSH, cluster.conf kept):
    GET /api/cluster's bands lack 4, 2 and 70 (4 m, 2 m, 70 cm off); in Settings > Cluster the 2 m toggle (found by
    the MFK's focus, focus?) pressed: the GUI's own save has 2 (it was off; bands kept by number), 4 and 70 still out;
    70 cm turned on from the web: filter_bands gets 70. cluster.conf put back"""
    _mods()
    res = {}
    try:
        with wi.kept_each(o, wi.CONF):
            with o.step("a v0.3.7 filter: 4 m, 2 m, 70 cm off on the web") as s:
                def legacy(n, r):
                    conf = oa.ssh(r, f"grep -v '^filter_bands=' {wi.CONF} 2>/dev/null; true")
                    body = conf.rstrip("\n") + f"\nfilter_bands={LEGACY_BANDS}\n"
                    bench.ssh(r.host, f"cat > {wi.CONF}.t && mv {wi.CONF}.t {wi.CONF}", 20, input=body.lstrip("\n"))
                    time.sleep(3.0)
                    bands = wi.cl_state(r)["filters"]["bands"]
                    if any(b in bands for b in (4, 2, 70)) or 20 not in bands:
                        raise Refused(f"{n}: the web's bands {bands}")
                    return bands
                res["web"] = oa.each(o, legacy, wait=40)
                s.confirm(str(res["web"]))
            with o.step("Settings > Cluster: the 2 m toggle pressed: the GUI's save has 2 (it was off), not 4 or "
                        "70") as s:
                import orch_cov_w_system as sy

                def toggles(n, r):
                    sy._settings(o, r, "Cluster")
                    for _ in range(40):
                        f = oa.focus(r)
                        if f.get("kind") == "button" and (f.get("text") or "").strip() == "2":
                            break
                        oa.turn(r, "mfk", 1, SET_NAMES, rest=0.4)
                    else:
                        raise Refused(f"{n}: the 2 m toggle not met in Settings > Cluster (focus? names them)")
                    oa.press(r, "MFK", SET_NAMES, rest=1.5)
                    r.send("close")
                    time.sleep(2.5)
                    line = oa.ssh(r, f"grep '^filter_bands=' {wi.CONF}; true").strip()
                    got = line.split("=", 1)[-1].split(",")
                    if "2" not in got or "4" in got or "70" in got:
                        raise Refused(f"{n}: the 2 m toggle pressed: {line!r}")
                    return line
                res["gui"] = oa.each(o, toggles, wait=120)
                s.confirm(str(res["gui"]))
            with o.step("70 cm on from the web: filter_bands gets 70") as s:
                def turn_on(n, r):
                    out = {}
                    for add in (70,):
                        f = wi.cl_state(r)["filters"]
                        wi.cl_filters(r, modes=f["modes"], bands=sorted(set(f["bands"]) | {add}))
                        line = oa.ssh(r, f"grep '^filter_bands=' {wi.CONF}; true").strip()
                        if str(add) not in line.split("=", 1)[-1].split(","):
                            raise Refused(f"{n}: {add} on, cluster.conf {line!r}")
                        out[add] = line
                    return out
                res["on"] = oa.each(o, turn_on, wait=40)
                s.confirm(str(res["on"]))
        return True, f"a v0.3.7 band filter: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        time.sleep(2.5)
        oa.home_both(o)


# ---- nets-cluster-filters-apply ----

def t_cl_filters_apply(o):
    """Filters CW and the busiest CW band from the web on each radio: cluster.conf has them; the remote's list only
    those (alerts aside); the Cluster app's header 'Filtered' with no other band's or mode's call among its rows; the
    column and the waterfall's calls only from the filtered spots; no mode at all refused; in Settings > Cluster the
    last mode (CW) and the last band pressed stay on (cluster.conf unchanged). cluster.conf put back"""
    _net("the DX cluster's spots filtered through the web page")
    _mods()
    res = {}
    try:
        with wi.kept_each(o, wi.CONF), wi.cfg_each(o, {"cluster_column": 1, "cluster_spots_wf": 1,
                                                        "cluster_all_bands": 0}):
            with o.step("CW and the busiest CW band alone: cluster.conf, the remote's list") as s:
                LA = wi.spots(o.r[H.A])
                c = collections.Counter(wi.band_of(x["f"]) for x in LA if x["m"] == "CW" and wi.band_of(x["f"]) in wi.HF)
                if not c:
                    raise Refused("no CW spot on HF in the X6100's list")
                band = c.most_common(1)[0][0]

                def flt(n, r):
                    _cl_alerts_clear(r)
                    wi.cl_filters(r)
                    res.setdefault("before", {})[n] = wi.spots(r)       # unfiltered: the calls the filter drops
                    wi.cl_filters(r, modes=["CW"], bands=[wi.band_num(band)])
                    conf = oa.ssh(r, f"cat {wi.CONF}")
                    if "filter_modes=CW" not in conf or not re.search(rf"^filter_bands={wi.band_num(band)}$", conf,
                                                                       re.M):
                        raise Refused(f"{n}: cluster.conf: {[x for x in conf.splitlines() if 'filter' in x]}")

                    def only(L):
                        bad = [x for x in L if not x.get("al") and (x["m"] != "CW" or wi.band_of(x["f"]) != band)]
                        return f"{len(bad)} others, e.g. {bad[0]}" if bad else ("empty" if not L else None)
                    L = wi.spots_until(r, only, 45, f"only CW on {band}")
                    return {"spots": len(L)}
                res["list"] = oa.each(o, flt, wait=90)
                res["band"] = band
                s.confirm(str(res["list"]))
            with o.step("the column and the waterfall (classic screen): only filtered calls") as s:
                def screens(n, r):
                    oc.classic(r)
                    L = wi.spots(r)
                    ok_calls = {x["c"].upper() for x in L}
                    o_calls = {x["c"].upper() for x in res.setdefault("before", {}).get(n, [])}
                    f0 = sorted(x["f"] for x in L)[len(L) // 2]
                    bench.ensure(r, {"freq": f0, "mode": USB_D})
                    time.sleep(2.0)
                    p, txt = oa.shot_text(o, r, "filtered column and waterfall")
                    shown = [c for c in ok_calls if oa.ocr_has(txt, c)]
                    stray = [c for c in o_calls - ok_calls if len(c) >= 5 and oa.ocr_has(txt, c)]
                    if not shown:
                        raise Refused(f"{n}: none of the filtered calls on the screen")
                    if stray:
                        raise Refused(f"{n}: calls the filter drops on the screen: {stray[:4]}")
                    return {"shown": shown[:4]}
                with wi._apart("nets-cluster-filters-apply: each radio on its own list's middle spot", keys=("freq",)):
                    res["screens"] = oa.each(o, screens, wait=60)
                    oa.align(o)
                s.confirm(str(res["screens"]))
            with o.step("the Cluster app: 'Filtered' in its header") as s:
                oa.open_both(o, 113, "Cluster")
                time.sleep(1.5)

                def app(n, r):
                    p, txt = oa.shot_text(o, r, "filtered cluster app", box=oa.WINDOW_BOX, psm=6)
                    if not oa.ocr_has(txt, "Filtered"):
                        raise Refused(f"{n}: no 'Filtered' in the app's header ({' '.join(txt.split())[:100]!r})")
                    return "Filtered"
                res["app"] = oa.each(o, app, wait=40)
                oa.close_both(o)
                s.confirm(str(res["app"]))
            with o.step("no mode refused; Settings > Cluster: the last mode and band stay on") as s:
                import orch_cov_w_system as sy

                def last(n, r):
                    st, d = wi._web(r, "/api/cluster/filters", "POST", {"modes": []}, want=None)
                    if st != 400:
                        raise Refused(f"{n}: no mode: {st} {d}")
                    h0 = oa.ssh(r, f"md5sum {wi.CONF}").split()[0]
                    sy._settings(o, r, "Cluster")
                    pressed = []
                    for want in ("CW", str(wi.band_num(band))):
                        for _ in range(40):
                            f = oa.focus(r)
                            if f.get("kind") == "button" and (f.get("text") or "").strip() == want:
                                break
                            oa.turn(r, "mfk", 1, SET_NAMES, rest=0.4)
                        else:
                            raise Refused(f"{n}: the {want} toggle not met in Settings > Cluster")
                        oa.press(r, "MFK", SET_NAMES, rest=1.5)
                        pressed.append(want)
                    r.send("close")
                    time.sleep(2.0)
                    if oa.ssh(r, f"md5sum {wi.CONF}").split()[0] != h0:
                        raise Refused(f"{n}: cluster.conf changed: the last mode or band went off "
                                      f"({oa.ssh(r, f'grep filter {wi.CONF}; true').strip()!r})")
                    return {"refused": d.get("msg") if isinstance(d, dict) else d, "pressed": pressed}
                res["last"] = oa.each(o, last, wait=150)
                s.confirm(str(res["last"]))
        return True, f"filters applied: {res['list']}, screens {res['screens']}, app {res['app']}, last on " \
                     f"{res['last']}", {k: v for k, v in res.items() if k != "before"}
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), {k: v for k, v in res.items() if k != "before"}
    finally:
        time.sleep(2.5)
        oa.home_both(o)


# ---- nets-cluster-link-off ----

def t_cl_link_off(o):
    """Link Off from the web (POST /api/cluster/link enabled false) on each radio: GET /api/cluster/link 'off' and
    'Cluster link off'; no spot list sent in the next 60 s; each GUI restarted (planned, one at a time): still off, the
    same words; the link put back as found (on: logged in again, its login unchanged). cluster.conf put back"""
    _mods()
    res = {}
    was = {n: wi.cl_state(r).get("enabled", True) for n, r in o.r.items()}
    try:
        with wi.kept_each(o, wi.CONF):
            with o.step("Link Off from the web: 'off', 'Cluster link off'; no spot list in 60 s") as s:
                def off(n, r):
                    _cl_link(r, False)
                    st = _wait(f"{n}: the link off", lambda: (lambda x: x if x.get("state") == "off" else None)(
                        wi._web(r, "/api/cluster/link")[1]), 20)
                    if st.get("text") != "Cluster link off":
                        raise Refused(f"{n}: off, its words {st}")
                    t0 = time.time() + 3.0
                    time.sleep(63)
                    with r.lock:
                        sent = [x for at, x in list(r.lines) if at >= t0 and x.startswith("spots ")]
                    full = [x for x in sent if x.strip() not in ("spots []", "spots")]
                    if full:
                        raise Refused(f"{n}: {len(full)} spot lists sent with the link off")
                    return st["text"]
                res["off"] = oa.each(o, off, wait=100)
                s.confirm(str(res["off"]))
            with o.step("each GUI restarted (planned): the link still off") as s:
                for n, r in _both(o):
                    oa.gui_restart(o, n, "the cluster's Link Off kept over a restart")
                    st = _wait(f"{n}: the link file after the restart",
                               lambda: (lambda x: x if x.get("state") else None)(wi._web(r, "/api/cluster/link")[1]),
                               30)
                    res[n] = st
                    if st.get("state") != "off" or st.get("text") != "Cluster link off":
                        raise Refused(f"{n}: after the restart {st}")
                s.confirm(str({n: res[n] for n in o.r}))
        with o.step("the link put back as found") as s:
            def back(n, r):
                if not was[n]:
                    return "off as found"
                st = wi.cl_link_wait(r, lambda x: x["state"] == "connected" and x["text"].startswith("Logged in"),
                                     150, "logged in again")
                return st["text"]
            res["back"] = oa.each(o, back, wait=180)
            s.confirm(str(res["back"]))
        return True, f"Link Off kept over a restart on both; back: {res['back']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-cluster-status-line ----

STATUS_BOX = (10, 388, 790, 420)            # the Cluster app's status line along its foot (landscape px)


def _status_same(api_text, ocr_text):
    """The screen's status line reads like the web's (loosely: OCR's lookalikes, its digits)"""
    import difflib
    a, b = oa.squash(api_text), oa.squash(ocr_text)
    if a and a in b:
        return True
    best = max((difflib.SequenceMatcher(None, a, b[i:i + len(a)]).ratio() for i in range(max(1, len(b) - len(a) + 1))),
               default=0.0)
    return best >= 0.8


def t_cl_status_line(o):
    """The Cluster app open on each radio: its status line read off the screen says what GET /api/cluster/link says,
    through the states: the link off ('Cluster link off'); on: 'Connecting...' then 'Logged in as CALL' within a minute;
    a server that refuses (127.0.0.1:9 in cluster.conf): '<error>, retrying'; no callsign (cfg callsign empty, put
    back): 'Set your callsign: Settings > General'. Not here: 'No network' (the radio's WiFi is never cut).
    cluster.conf and the callsign put back"""
    _net("the DX cluster's login")
    _mods()
    res = {}
    try:
        with wi.kept_each(o, wi.CONF):
            oa.open_both(o, 113, "Cluster")

            def both_say(label, pred, secs):
                def one(n, r):
                    end = time.time() + secs
                    while True:
                        st = wi._web(r, "/api/cluster/link")[1]
                        if pred(st):
                            break
                        if time.time() > end:
                            raise Refused(f"{n}: {label}: the web says {st}")
                        time.sleep(1.5)
                    p = oa.shot(o, r, f"cluster status {label}")
                    txt = oa.ocr(p, box=STATUS_BOX, psm=7, stretch=True) + " " + oa.ocr(p, box=STATUS_BOX, psm=6) + \
                        " " + oa.ocr(p, box=oa.WINDOW_BOX, psm=6)
                    now = wi._web(r, "/api/cluster/link")[1]
                    if not (_status_same(st["text"], txt) or _status_same(now["text"], txt)):
                        raise Refused(f"{n}: {label}: the web says {st['text']!r}, the screen {' '.join(txt.split())!r}")
                    return st["text"]
                return oa.each(o, one, wait=secs + 40)

            with o.step("the link off: 'Cluster link off' on the web and the screen") as s:
                for r in o.r.values():
                    _cl_link(r, False)
                res["off"] = both_say("off", lambda st: st.get("state") == "off", 20)
                s.confirm(str(res["off"]))
            with o.step("on: 'Connecting...' then 'Logged in as CALL' within a minute, alike") as s:
                seen = {}

                def watch_connecting(n, r):
                    end = time.time() + 20
                    while time.time() < end:
                        st = wi._web(r, "/api/cluster/link")[1]
                        if st.get("state") in ("connecting", "connected"):
                            seen[n] = st["text"]
                            return st["text"]
                        time.sleep(0.3)
                    return None
                for r in o.r.values():
                    _cl_link(r, True)
                oa.each(o, watch_connecting, wait=40)
                res["connecting"] = seen
                res["logged_in"] = both_say("logged in", lambda st: st.get("state") == "connected" and
                                            st.get("text", "").startswith("Logged in as "), 70)
                s.confirm(f"{seen}; {res['logged_in']}")
            with o.step("a server that refuses (127.0.0.1:9): '<error>, retrying' alike") as s:
                for r in o.r.values():
                    conf = oa.ssh(r, f"grep -v -e '^host=' -e '^port=' {wi.CONF}; true")
                    body = "host=127.0.0.1\nport=9\nserver=BENCH|127.0.0.1|9\n" + conf
                    bench.ssh(r.host, f"cat > {wi.CONF}.t && mv {wi.CONF}.t {wi.CONF}", 20, input=body)
                res["refused"] = both_say("retrying", lambda st: st.get("state") == "failed" and
                                          st.get("text", "").endswith("retrying"), 60)
                s.confirm(str(res["refused"]))
        with o.step("no callsign: 'Set your callsign: Settings > General' alike; the call put back") as s:
            with contextlib.ExitStack() as st_:
                for n, r in o.r.items():
                    try:
                        st_.enter_context(oa.cfg_kept(r, {"callsign": ""}))
                    except Refused as e:
                        raise Refused(f"{n}: the callsign not emptied ({e}): needs a GUI hook: cfg callsign ''")
                _ensure_open(o, 113, "Cluster")
                res["nocall"] = both_say("no callsign", lambda st: st.get("state") == "nocall", 20)
            s.confirm(str(res["nocall"]))
        return True, f"the status line alike on the radio and the web: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        time.sleep(2.5)
        oa.home_both(o)


# ---- nets-cluster-refused-wait ----

def _telnet_login(host, port, call, hold_s):
    """A login to the cluster node from this computer with the radio's call, held hold_s, then closed (DXSpider bumps
    the older login: 'this instance is disconnected')"""
    s = socket.create_connection((host, port), timeout=20)
    try:
        s.settimeout(20)
        got, end = b"", time.time() + 20
        while time.time() < end and not re.search(rb"(login|call|callsign)\s*[:>]?\s*$", got.lower()[-60:]):
            try:
                d = s.recv(4096)
            except socket.timeout:
                break
            if not d:
                break
            got += d
        s.sendall(call.encode() + b"\r\n")
        t_end = time.time() + hold_s
        while time.time() < t_end:
            s.settimeout(max(0.5, t_end - time.time()))
            try:
                if not s.recv(4096):
                    break
            except socket.timeout:
                pass
    finally:
        try:
            s.sendall(b"bye\r\n")
        except OSError:
            pass
        s.close()


def t_cl_refused_wait(o):
    """On each radio in turn: a second login with its own call from this computer to the same node takes its session
    over: GET /api/cluster/link's words end 'retry in 30 min' and it stays off the node a minute; the Link card's
    login CALL-2 (POST /api/cluster/link): 'Logged in as CALL-2' within 2 minutes. The login and cluster.conf put back
    (logged in as before). Its own owner's word (owner_ok_cluster_takeover): it logs in to a public node under the
    owner's call from this computer and takes the radio's session over, more than the internet word's read-only use"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_cluster_takeover")):
        raise Refused("needs the owner's word: a login to a public DX cluster node under the station's own call from "
                      "the bench computer, taking the radio's session over (owner_ok_cluster_takeover not there)")
    _net("a second login to the radio's DX cluster node with its own call, from the bench computer")
    _mods()
    res = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            with wi.kept_each(o, wi.CONF):
                with o.step(f"{n}: a login from here with its call: 'retry in 30 min', off the node a minute") as s:
                    st = wi.cl_link_wait(r, lambda x: x["state"] == "connected" and x["text"].startswith("Logged in"),
                                         120, "logged in")
                    call = st["text"][len("Logged in as "):].strip()
                    host, port = st["server"].rsplit(":", 1)
                    th = threading.Thread(target=_telnet_login, args=(host, int(port), call, 40), daemon=True)
                    th.start()
                    try:
                        fail = wi.cl_link_wait(r, lambda x: x["state"] == "failed", 40, "taken over")
                        if not fail["text"].endswith("retry in 30 min"):
                            raise Refused(f"{n}: taken over, its words {fail['text']!r} (a node other than DXSpider "
                                          f"says nothing of the takeover)")
                        time.sleep(60)
                        later = wi.cl_link(r)
                        if later["state"] != "failed":
                            raise Refused(f"{n}: back on the node within a minute: {later}")
                    finally:
                        th.join(60)
                    out.update(call=call, server=st["server"], taken=fail["text"])
                    s.confirm(fail["text"])
                with o.step(f"{n}: the login {call}-2: logged in at once") as s:
                    _cl_link(r, True, f"{call}-2")
                    st2 = wi.cl_link_wait(r, lambda x: x["state"] == "connected" and
                                          x["text"] == f"Logged in as {call}-2", 120, "logged in as -2")
                    out["dash2"] = st2["text"]
                    s.confirm(st2["text"])
            with o.step(f"{n}: the login put back: logged in as before") as s:
                time.sleep(2.5)
                st3 = wi.cl_link_wait(r, lambda x: x["state"] == "connected" and x["text"].startswith("Logged in"),
                                      150, "logged in as before")
                out["back"] = st3["text"]
                s.confirm(st3["text"])
        return True, f"taken over: 'retry in 30 min', a -2 login at once: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-cluster-server-select ----

def t_cl_server_select(o):
    """The Cluster app's page 2 Server on each radio (the link off so nothing logs in elsewhere; cluster.conf kept): the
    list opens, MFK one down and its press uses that server: cluster.conf's host and port and GET /api/cluster/link's
    server follow, the list still open (its dot on the one in use); Server closes it and Server again opens it, the app
    still open (ESC: the remote has no ESC key, the X6100 none either). cluster.conf and the link put back"""
    _mods()
    res = {}
    try:
        with wi.kept_each(o, wi.CONF):
            with o.step("the link off; page 2 Server, MFK +1, press: cluster.conf and the link's server follow") as s:
                for r in o.r.values():
                    _cl_link(r, False)
                oa.open_both(o, 113, "Cluster")

                def choose(n, r):
                    st0 = wi.cl_state(r)
                    srv = [(x["host"], x["port"]) for x in st0["servers"]]
                    i0 = srv.index((st0["host"], st0["port"])) if (st0["host"], st0["port"]) in srv else 0
                    oa.press_label(r, r"^Server", CL_NAMES)
                    time.sleep(1.0)
                    oa.turn(r, "mfk", 1, CL_NAMES, rest=0.8)
                    oa.press(r, "MFK", CL_NAMES, rest=2.5)
                    st1 = _wait(f"{n}: another server in cluster.conf",
                                lambda: (lambda x: x if (x["host"], x["port"]) != (st0["host"], st0["port"]) else None)(
                                    wi.cl_state(r)), 10)
                    want = srv[(i0 + 1) % len(srv)]
                    if (st1["host"], st1["port"]) != want:
                        raise Refused(f"{n}: chose {st1['host']}:{st1['port']}, the next in the list is {want}")
                    wi.cl_link_wait(r, lambda x: x["server"] == f"{want[0]}:{want[1]}", 20, "the link's server")
                    return f"{st0['host']}:{st0['port']} -> {want[0]}:{want[1]}"
                res["chosen"] = oa.each(o, choose, wait=60)
                s.confirm(str(res["chosen"]))
            with o.step("the list still open after the press (it marks the one in use); Server closes it, Server "
                        "opens it again (the app stays)") as s:
                def again(n, r):
                    names = [x["name"] for x in wi.cl_state(r)["servers"]]

                    def shown(label):
                        p, txt = oa.popup_text(o, r, label)
                        return [x for x in names if len(x) >= 4 and oa.ocr_has(txt, x)], txt
                    # use_server (dialog_cluster.c) keeps the list: its dot moves to the server in use; Server or
                    # ESC closes it (the run of 12-04 took the first Server for an open and found it closed)
                    still, t0 = shown("cluster server list after use")
                    oa.press_label(r, r"^Server", CL_NAMES)
                    time.sleep(1.0)
                    closed, t1 = shown("cluster server list closed")
                    oa.press_label(r, r"^Server", CL_NAMES)
                    time.sleep(1.0)
                    opened, t2 = shown("cluster server list open again")
                    oa.press_label(r, r"^Server", CL_NAMES)          # left closed
                    time.sleep(1.0)
                    if len(still) < 2:
                        raise Refused(f"{n}: the list not open after the press ({' '.join(t0.split())[:100]!r})")
                    if len(closed) >= 2 or not oa.win(r).startswith("Cluster"):
                        raise Refused(f"{n}: Server: the window {oa.win(r)!r}, the list's names still read {closed}")
                    if len(opened) < 2:
                        raise Refused(f"{n}: Server again: the list did not open ({' '.join(t2.split())[:100]!r})")
                    return {"after_use": still[:4], "closed": True, "opened": opened[:4]}
                res["again"] = oa.each(o, again, wait=40)
                s.confirm(str(res["again"]))
        return True, f"Server chosen from the app: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        time.sleep(2.5)
        oa.home_both(o)


# ---- nets-cluster-wf-colours ----

WF_TOP = (0, 120, 800, 340)                 # the waterfall's top strip (its two rows of calls; landscape px)


def t_cl_wf_colours(o):
    """Cluster spots on the waterfall (classic screen, the column off, from the web Display page): the calls of the
    spots within the span read at the top of the waterfall in two rows (their heights apart), drawn cyan with a line
    down from each; an alert's call (an alert on one of them) drawn pink (the Sentry's amber: its spot colour). Every
    setting and cluster.conf put back"""
    _net("the DX cluster's spots on the waterfall")
    _mods()
    res, look = {}, []
    wf0 = {n: oa.cfg(r, "cluster_spots_wf") for n, r in o.r.items()}
    diag, where = {}, {}
    try:
        with wi.kept_each(o, wi.CONF), wi.cfg_each(o, {"cluster_column": 0}):
            with o.step("the busiest band's middle spot; the spots on the waterfall on") as s:
                for r in o.r.values():
                    oc.classic(r)
                    _cl_alerts_clear(r)
                LA = wi.spots(o.r[H.A])
                band = wi._busiest_band(LA, least=6)
                fs = sorted(x["f"] for x in LA if wi.band_of(x["f"]) == band)
                o.both({"freq": fs[len(fs) // 2], "mode": USB_D})
                for n, r in o.r.items():
                    wi._web(r, "/api/display", "POST", {"name": "cluster_spots_wf", "val": 1})
                    oa.wait_cfg(r, "the spots on", lambda v: str(v) == "1", "cluster_spots_wf")
                time.sleep(2.0)
                s.confirm(f"{band} {fs[len(fs) // 2]}")

            def calls_drawn(n, r, label, again=()):
                """[(call, its box, its ink)] read over the waterfall: as is and line by line (a call on the
                passband's shading read one call as one word and a 6-letter call as two broken ones, 12-04), a word
                and the next joined; the calls in again not read so on the whole picture read once more on their
                own, in each label filled with the theme's spot colour and at the place the last step read them (the
                Sentry's inverted alert call, dark on amber against a line: tesseract passes it over in the whole
                picture; a new spot can take its row and move it to the next, 12-04)"""
                p = oa.shot(o, r, label)
                near = {x["c"].upper(): x for x in wi.spots(r) if abs(x["f"] - int(r.state.get("freq", 0))) <= 25000}
                found, seen = [], set()
                diag[n] = {"near": sorted(near)[:12], "read": []}
                for kw in ({}, {"by_line": True}):
                    for row in _tsv_rows(p, WF_TOP, psm=11, **kw):
                        ws = row["words"]
                        diag[n]["read"] += [t for t, _ in ws if len(t) >= 3 and not t[:2].isdigit()][:8]
                        cands = list(ws) + [(ws[k][0] + ws[k + 1][0], (ws[k][1][0], min(ws[k][1][1], ws[k + 1][1][1]),
                                                                       ws[k + 1][1][2], max(ws[k][1][3], ws[k + 1][1][3])))
                                            for k in range(len(ws) - 1) if ws[k + 1][1][0] - ws[k][1][2] < 14]
                        for t, b in cands:
                            # the frequency scale over the spots' bar is no call ('14.464' folded to a spot's
                            # call, 12-04): a call has a letter, and sits under the bar
                            if b[1] < WF_CALLS_Y or not any(ch.isalpha() for ch in t):
                                continue
                            c = next((k for k in near if len(k) >= 4 and k not in seen and _call_like(t, k, 0.8)),
                                     None)
                            if c:
                                seen.add(c)
                                found.append((c, b, _ink(p, b)))
                want = _theme_rgb(r, "spot") if [c for c in again if c not in seen] else None
                fills = _filled_boxes(p, WF_TOP, want) if want else []
                for c in again:
                    boxes = [b for b in fills + [where.get(n, {}).get(c)] if b and b[1] >= WF_CALLS_Y]
                    for b in boxes:
                        if c in seen:
                            break
                        # tight: the spot's line 4 px to its left reads as a letter
                        crops = [(max(0, int(b[0]) - 2), int(b[1]) - 6, int(b[2]) + dr, int(b[3]) + 6)
                                 for dr in (8, 4)]
                        for crop, kw in ((c_, k_) for c_ in crops for k_ in ({}, {"raw": True})):
                            ws = [w for row in _tsv_rows(p, crop, psm=7, scale=4, **kw) for w in row["words"]]
                            t = "".join(w for w, _ in ws)
                            diag[n]["read"].append(t)
                            if ws and _call_like(t, c, 0.8):
                                # the label's box or the place the last step read it: tesseract's box in a crop can
                                # be the whole crop (12-04: an alert call's sides then off its label, 0.00 for 1.00
                                # at its place)
                                seen.add(c)
                                found.append((c, b, _ink(p, b)))
                                break
                return p, found

            with o.step("calls in rows, none running into another, cyan, a line under each") as s:
                def two(n, r):
                    p, found = calls_drawn(n, r, "spots on the waterfall")
                    where[n] = {c: b for c, b, _ in found}
                    if len(found) < 2:
                        raise Refused(f"{n}: {len(found)} calls read over the waterfall (the spots within 25 kHz "
                                      f"{diag[n]['near']}, the words read {diag[n]['read'][:12]})")
                    # a second row only for a call that would run into one already placed (spot_marks.c place()):
                    # calls apart all sit on the first; on one row none may overlap
                    tops = sorted(b[1] for _, b, _ in found)
                    rows_ = [[x for x in found if abs(x[1][1] - y) < 8] for y in
                             [t for i, t in enumerate(tops) if not i or t - tops[i - 1] >= 8]]
                    ys = list(range(len(rows_)))
                    for row_ in rows_:
                        xs = sorted((b[0], b[2], c) for c, b, _ in row_)
                        if any(xs[i + 1][0] < xs[i][1] for i in range(len(xs) - 1)):
                            raise Refused(f"{n}: calls run into each other on one row ({xs})")
                    lines = 0
                    for c, b, ink in found:
                        below = [_px(p, (x, b[3] + 4)) for x in range(int(b[0]), int(b[2]))]
                        if any(_close_to(px, ink, 60) and not _dark(px) for px in below):
                            lines += 1
                    if not _coloured(p):
                        want = _theme_rgb(r, "spot")    # the Sentry's amber: the theme's spot colour (12-04)
                        if want is None:
                            look.append(f"{n}: the calls' colour by eye (a theme without colours)")
                        elif not any(_near_rgb(ink, want, 40) for _, _, ink in found):
                            raise Refused(f"{n}: the calls drawn {[ink for _, _, ink in found][:3]}, none the "
                                          f"theme's spot colour {want}")
                    elif not any(_cyan(ink) for _, _, ink in found):
                        raise Refused(f"{n}: the calls drawn {[ink for _, _, ink in found][:3]}, none cyan")
                    if not lines:
                        look.append(f"{n}: no line read under the calls (by eye)")
                    return {"calls": [c for c, _, _ in found][:6], "rows": len(ys), "lines": lines}
                res["rows"] = oa.each(o, two, wait=60)
                s.confirm(str(res["rows"]))
            with o.step("an alert on one of them: its call pink") as s:
                def pink(n, r):
                    call = res["rows"][n]["calls"][0]
                    _cl_alert(r, call)
                    time.sleep(2.0)
                    p, found = calls_drawn(n, r, "alert pink on the waterfall", again=(call,))
                    mine = [ink for c, _, ink in found if c == call]
                    others = [ink for c, _, ink in found if c != call]
                    if not mine:
                        raise Refused(f"{n}: the alert's call {call} not read on the waterfall (read "
                                      f"{diag[n]['read'][-12:]}, last at {where.get(n, {}).get(call)})")
                    spot, alert = _theme_rgb(r, "spot"), _theme_rgb(r, "alert")
                    if not _coloured(p) and spot is not None and spot == alert:
                        # the Sentry's amber: no colour of its own, the alert's call inverted (on a ground of the
                        # spots' colour, 12-04); the others not
                        box = next(b for c, b, _ in found if c == call)
                        fill = _side_fill(p, box, spot)
                        rest = [_side_fill(p, b, spot) for c, b, _ in found if c != call]
                        if fill < 0.5 or any(f >= 0.5 for f in rest):
                            raise Refused(f"{n}: the alert's call {call} not inverted (its sides {fill:.2f} the "
                                          f"spots' colour, the others' {[round(f, 2) for f in rest]})")
                        return {"call": call, "inverted": round(fill, 2), "others": [round(f, 2) for f in rest]}
                    if _coloured(p) and not _magenta(mine[0]):
                        raise Refused(f"{n}: the alert's call drawn {mine[0]}, not pink")
                    if others and _close_to(mine[0], others[0], 20):
                        raise Refused(f"{n}: the alert's call drawn as the others ({mine[0]})")
                    return {"call": call, "ink": mine[0]}
                res["alert"] = oa.each(o, pink, wait=60)
                s.confirm(str(res["alert"]))
        return (None if look else True), f"spots on the waterfall: {res}" + (f"; LOOK: {look}" if look else ""), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                wi._web(r, "/api/display", "POST", {"name": "cluster_spots_wf", "val": int(wf0[n] or 0)})
            except (Refused, OSError, ValueError) as e:
                o.st.ev(f"{n}: cluster_spots_wf not put back: {e}", "bad")
        time.sleep(2.5)
        oa.home_both(o)


# ---- nets-cluster-vhf-rows ----

def _wr12_plugged(r):
    out = oa.ssh(r, "for d in /sys/bus/usb/devices/*; do [ \"$(cat $d/idVendor 2>/dev/null)\" = 0483 ] && "
                    "[ \"$(cat $d/idProduct 2>/dev/null)\" = 5740 ] && echo WR12; done; true")
    return "WR12" in out


def t_cl_vhf_rows(o):
    """A 4 m/2 m/70 cm spot in each list (the web's band filter on those for the test): the Cluster app (All bands, the
    list's end) shows it as '144.300' (no 100 Hz) with its call and frequency grey beside an HF row (no transverter);
    its press: 'No transverter: ...' (the X6200 'No transverter/WR12: ...'), the dial kept; through a receive-only test
    transverter for its band (cfg, put back): the press tunes it; on the X6200 with its WR12 plugged (the owner's;
    NOT RUN without it) a 2 m spot is tuned through the WR12 with no transverter set. cluster.conf put back"""
    _net("the DX cluster's VHF spots in the Cluster app")
    _mods()
    if not _wr12_plugged(o.r[H.B]):
        raise Refused("needs the owner's word: the WR12 plugged into the X6200 for the 2 m spot it tunes (USB 0483:5740)")
    res = {}
    try:
        with wi.kept_each(o, wi.CONF), wi.cfg_each(o, {"cluster_all_bands": 1, "cluster_order": 0}), \
                oa.cfg_kept(o.r[H.B], {"wr12": 0}):
            with o.step("the band filter 4 m/2 m/70 cm with 20 m beside: a VHF spot in each list") as s:
                def vhf(n, r):
                    wi.cl_filters(r, bands=[wi.band_num(b) for b in wi.VHF] + [20])
                    L = wi.spots_until(r, lambda L: None if any(wi.band_of(x["f"]) in wi.VHF for x in L)
                                       else "no VHF spot", 240, "a VHF spot", every=15)
                    top = max((x for x in L if wi.band_of(x["f"]) in wi.VHF), key=lambda x: x["f"])
                    two = [x for x in L if wi.band_of(x["f"]) == "2m"]
                    return {"top": top, "two": max(two, key=lambda x: x["f"]) if two else None}
                got = oa.each(o, vhf, wait=280)
                s.confirm(str({n: f"{v['top']['c']} {v['top']['f']}" for n, v in got.items()}))
            with o.step("the app's last rows: '144.300' style, grey beside an HF row; the press refused, the dial "
                        "kept") as s:
                o.both({"freq": 50150000, "mode": USB})
                oa.open_both(o, 113, "Cluster", 50150000, USB)

                def rows(n, r):
                    x = got[n]["top"]
                    above = sum(1 for y in wi.spots(r) if y["f"] > x["f"])
                    oa.turn(r, "mfk", 300, CL_NAMES, rest=1.0)
                    if above:
                        oa.turn(r, "mfk", -above, CL_NAMES, rest=1.0)
                    p = oa.shot(o, r, "cluster vhf rows")
                    lines = _tsv_rows(p, oa.WINDOW_BOX)
                    want = f"{x['f'] // 1000000}{x['f'] // 1000 % 1000:03d}"      # 144.300: its digits, no 100 Hz
                    m = _match_rows(lines, [x])
                    if not m:
                        raise Refused(f"{n}: no row with {x['c']} ({[ln['text'][:24] for ln in lines][-5:]})")
                    row = lines[m[0][0]]
                    tok = re.sub(r"[^0-9A-Z@|!$]", "", row["words"][0][0].upper())
                    if x["f"] >= 100000000 and not _close_digits(tok, want):
                        raise Refused(f"{n}: the VHF row's frequency reads {row['words'][0][0]!r}, not "
                                      f"{want[:-3]}.{want[-3:]} (no 100 Hz)")
                    hf = next((ln for ln in lines if _row_hz(ln["text"]) and _row_hz(ln["text"]) < 30000000), None)
                    out = {"row": row["text"][:40]}
                    if hf:
                        g = _ink(p, _word_box(row, x["c"]) or row["box"])
                        h = _ink(p, hf["box"])
                        if sum(g) >= sum(h) - 30 or (_coloured(p) and max(g) - min(g) >= 40):
                            raise Refused(f"{n}: the VHF row {g} not grey (dimmer than an HF row {h})")
                        out["grey"] = g
                    t0 = time.time()
                    f0 = int(r.state.get("freq", 0))
                    oa.press(r, "MFK", CL_NAMES, rest=1.5)
                    said = oa.wait_msg(r, t0, r"No transverter", 4)
                    if ("6200" in n) != ("WR12" in said) or int(r.state.get("freq", 0)) != f0:
                        raise Refused(f"{n}: said {said!r}, the dial {r.state.get('freq')} (was {f0})")
                    out["said"] = said
                    return out
                res["refused"] = oa.each(o, rows, wait=60)
                s.confirm(str(res["refused"]))
            with o.step("a test transverter for each one's band: the press tunes it") as s:
                with contextlib.ExitStack() as st:
                    for n, r in o.r.items():
                        st.enter_context(oa.cfg_kept(r, wi._xvtr_for(got[n]["top"]["f"])))

                    def tune(n, r):
                        x = got[n]["top"]
                        t0 = time.time()
                        oa.press(r, "MFK", CL_NAMES, rest=1.0)
                        said = oa.wait_msg(r, t0, re.escape(x["c"]) + r" \d+\.\d{3}", 4)
                        r.wait(f"the dial on {x['f']}", lambda: int(r.state.get("freq", 0)) == x["f"], 5)
                        return said
                    try:
                        with wi._apart("nets-cluster-vhf-rows: each radio tunes its own VHF spot (receive only)"):
                            res["tuned"] = oa.each(o, tune, wait=40)
                            o.both({"freq": 14200000, "mode": USB})
                    finally:
                        try:
                            o.both({"freq": 14200000, "mode": USB})
                        except Refused:
                            pass
                s.confirm(str(res["tuned"]))
            with o.step("the X6200's WR12: a 2 m spot tuned with no transverter") as s:
                B = o.r[H.B]
                x = got[H.B]["two"]
                if not x:
                    raise Refused("x6200: no 2 m spot listed for the WR12")
                with wi._apart("nets-cluster-vhf-rows: the X6200 on a 2 m spot through its WR12 (receive only)"), \
                        oa.cfg_kept(B, {"wr12": 1}):
                    try:
                        if not oa.win(B).startswith("Cluster"):
                            B.send("open 113")
                            B.wait("Cluster", lambda: oa.win(B).startswith("Cluster"), 10)
                        above = sum(1 for y in wi.spots(B) if y["f"] > x["f"])
                        oa.turn(B, "mfk", 300, CL_NAMES, rest=1.0)
                        if above:
                            oa.turn(B, "mfk", -above, CL_NAMES, rest=1.0)
                        t0 = time.time()
                        oa.press(B, "MFK", CL_NAMES, rest=1.0)
                        said = oa.wait_msg(B, t0, re.escape(x["c"]) + r" \d+\.\d{3}", 5)
                        B.wait(f"the dial on {x['f']}", lambda: int(B.state.get("freq", 0)) == x["f"], 5)
                        res["wr12"] = said
                    finally:
                        o.both({"freq": 14200000, "mode": USB})
                s.confirm(res["wr12"])
        return True, f"VHF rows: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-settings-cluster-view ----

def t_settings_cluster_view(o):
    """Settings > Cluster's CLUSTER VIEW on each radio: its four rows (Newest first, All bands, Spot snap hold, Spot
    snap speed) met by the MFK's focus (focus?); Newest first from the web (cluster_order 1): the app's top row the
    newest spot of the band, off: frequency order; All bands from the web: the app's header 'All'; Spot snap hold 0:
    the main knob a detent at a time crosses a spot without stopping, 2: three detents on it; Spot snap speed 5 and 1
    with the knob turned in bursts (knob main 4): the dial stops on the spot at speed 5 and goes past at 1 (LOOK when
    the bursts' timing tells the two apart neither way). Every setting put back"""
    _net("the DX cluster's spots for the view and the snap")
    _mods()
    import orch_cov_w_system as sy
    res, look = {}, []
    step0 = {n: r.state.get("step") for n, r in o.r.items()}
    wf0 = {n: oa.cfg(r, "cluster_spots_wf") for n, r in o.r.items()}
    try:
        with wi.cfg_each(o, {"cluster_order": 0, "cluster_all_bands": 0, "spot_snap_hold": 3, "spot_snap_slow": 3,
                             "cluster_column": 0}):
            with o.step("Settings > Cluster: the four CLUSTER VIEW rows met by the focus") as s:
                def rows(n, r):
                    sy._settings(o, r, "Cluster")
                    seen = []
                    for _ in range(50):
                        f = oa.focus(r)         # switches and sliders: their label is the row's, no text of their own
                        t = " | ".join(x for x in (f.get("row") or "", f.get("text") or "") if x)
                        for w in ("Newest first", "All bands", "Spot snap hold", "Spot snap speed"):
                            if w.lower() in t.lower() and w not in seen:
                                seen.append(w)
                        if len(seen) == 4:
                            break
                        oa.turn(r, "mfk", 1, SET_NAMES, rest=0.4)
                    r.send("close")
                    time.sleep(1.0)
                    if len(seen) < 4:
                        raise Refused(f"{n}: CLUSTER VIEW's rows met: {seen}")
                    return seen
                res["rows"] = oa.each(o, rows, wait=120)
                s.confirm(str(res["rows"]))
            with o.step("Newest first and All bands from the web: the app's order and header") as s:
                band = wi._busiest_band(wi.spots(o.r[H.A]), least=5)
                fs = sorted(x["f"] for x in wi.spots(o.r[H.A]) if wi.band_of(x["f"]) == band)
                o.both({"freq": fs[len(fs) // 2], "mode": USB})
                oa.open_both(o, 113, "Cluster")

                def view(n, r):
                    out = {}
                    wi._web(r, "/api/display", "POST", {"name": "cluster_order", "val": 1})
                    oa.wait_cfg(r, "newest first", lambda v: str(v) == "1", "cluster_order")
                    time.sleep(1.5)
                    p = oa.shot(o, r, "cluster newest first")
                    rows_, _ = _list_view(p)
                    L = sorted([x for x in wi.spots(r) if wi.band_of(x["f"]) == band], key=lambda x: x["a"])
                    matched = _match_rows(rows_, L, xmax=APP_CALL_X)
                    if not matched or matched[0][1]["a"] > L[0]["a"] + 1:
                        raise Refused(f"{n}: Newest first: the top rows {[(sp['c'], sp['a']) for _, sp in matched][:3]}, "
                                      f"the newest {[(x['c'], x['a']) for x in L[:3]]}")
                    out["newest"] = f"{matched[0][1]['c']} {matched[0][1]['a']} min"
                    wi._web(r, "/api/display", "POST", {"name": "cluster_order", "val": 0})
                    wi._web(r, "/api/display", "POST", {"name": "cluster_all_bands", "val": 1})
                    oa.wait_cfg(r, "all bands", lambda v: str(v) == "1", "cluster_all_bands")
                    time.sleep(1.5)
                    txt = oa.shot_text(o, r, "cluster all bands", box=oa.WINDOW_BOX, psm=6)[1]
                    if not re.search(r"\bA[lI1]{2}\b", txt):
                        raise Refused(f"{n}: All bands: no 'All' in the header ({' '.join(txt.split())[:80]!r})")
                    wi._web(r, "/api/display", "POST", {"name": "cluster_all_bands", "val": 0})
                    out["all"] = "All"
                    return out
                res["view"] = oa.each(o, view, wait=60)
                oa.close_both(o)
                s.confirm(str(res["view"]))
            with o.step("Spot snap hold 0 and 2, speed 5 and 1: the main knob across a spot (classic screen, USB-D, "
                        "100 Hz)") as s:
                for r in o.r.values():
                    oc.classic(r)
                LA, LB = wi.spots(o.r[H.A]), wi.spots(o.r[H.B])
                every = [x["f"] for x in LA + LB]
                cand = [x for x in wi._common_spot(LA, LB, band) if not any(x["f"] - 1500 <= f < x["f"] for f in every)]
                if not cand:
                    raise Refused(f"no spot on {band} alone 1.5 kHz below it")
                sp = cand[len(cand) // 2]
                for n, r in o.r.items():
                    wi._web(r, "/api/display", "POST", {"name": "cluster_spots_wf", "val": 1})

                def walk(r, burst=1, n_turns=22, gap=0):
                    """the main knob turned n_turns times burst detents, 0.4 s apart, the detents of a burst gap ms
                    apart (the remote's own pace from 12-04: sent back to back they came 1 ms apart, fast at any
                    speed); the frequency after each. The spot is crossed by a burst's 2nd or 3rd detent, never
                    its 1st (400 ms after the last: slow at any speed)"""
                    start = (sp["f"] - 1000) // 100 * 100
                    bench.ensure(r, {"freq": start, "mode": USB_D})
                    r.take_control()
                    seq = []
                    for _ in range(n_turns):
                        r.send(f"knob main {burst} {gap}" if gap else f"knob main {burst}")
                        time.sleep(0.4)
                        seq.append(int(r.state.get("freq", 0)))
                    return seq

                def snap(n, r):
                    r.send("set step 100")
                    r.wait("100 Hz steps", lambda: int(r.state.get("step") or 0) == 100, 4)
                    out = {}
                    for hold in (0, 2):
                        bench.cfg_set(r, "spot_snap_hold", hold)
                        seq = walk(r)
                        run = max((len(list(g)) for k, g in itertools.groupby(seq) if k == sp["f"]), default=0)
                        out[f"hold{hold}"] = run
                        if (hold == 0 and run > 1) or (hold == 2 and run != 3):
                            raise Refused(f"{n}: hold {hold}: on {sp['f']} for {run} detents ({seq})")
                    bench.cfg_set(r, "spot_snap_hold", 3)
                    stops = {}
                    for speed in (5, 1):
                        # 15 ms a detent: slow at 5 (15 x 5 >= 33, screen_main.c freq_shift), fast at 1
                        bench.cfg_set(r, "spot_snap_slow", speed)
                        seq = walk(r, burst=4, n_turns=8, gap=15)
                        stops[speed] = sp["f"] in seq
                    out["speed"] = stops
                    if stops[5] and not stops[1]:
                        out["speed_rule"] = "slow 5 stops, 1 goes past"
                    else:
                        raise Refused(f"{n}: snap speed: turned 15 ms a detent, stopped on the spot {stops} "
                                      f"(5 should stop, 1 go past)")
                    return out
                with wi._apart("nets-settings-cluster-view: the knob turned on each radio, the snap measured",
                               keys=("freq",)):
                    res["snap"] = oa.each(o, snap, wait=150)
                    o.both({"freq": sp["f"] + 5000, "mode": USB_D})
                s.confirm(str(res["snap"]))
        return (None if look else True), f"CLUSTER VIEW: {res}" + (f"; LOOK: {look}" if look else ""), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                wi._web(r, "/api/display", "POST", {"name": "cluster_spots_wf", "val": int(wf0[n] or 0)})
                if step0[n]:
                    r.send(f"set step {int(step0[n])}")
            except (Refused, OSError, ValueError) as e:
                o.st.ev(f"{n}: the spots' setting or the step not put back: {e}", "bad")
        oa.home_both(o)


# ---- Winlink: shared ----

def _wl(r, body=None, timeout=90):
    st, d = oc._winlink(r, body, timeout=timeout)
    if st != 200:
        raise Refused(f"{r.name}: the Winlink page answered {st} {str(d)[:120]}")
    return d


def _radio_file(r):
    """/run/winlink/radio over SSH as key: value"""
    out = oa.ssh(r, f"cat {WL_RUN}/radio 2>/dev/null; true")
    return dict(x.split("=", 1) for x in out.splitlines() if "=" in x)


def _pids(r, prog):
    return oa.ssh(r, f"pidof {prog}; true").split()


def _wl_ready(r, modem, secs=60):
    """Winlink's modem on the radio's audio: the status's modem 'ready' and the radio file written"""
    def ok():
        d = _wl(r, timeout=30)
        return d if d.get("modem") in ("ready", "behind") and (d.get("radio") or {}).get("modem") else None
    return _wait(f"{r.name}: {modem} on the radio's audio", ok, secs, every=2.0)


WL_ROWS = ("#r-freq", "#r-freq-n", "#r-mode", "#r-mode-n", "#r-filter", "#r-filter-n", "#r-pwr", "#r-pwr-n",
           "#r-app", "#r-app-n", "#r-swr", "#r-swr-n", "#r-refused", "#r-refused-n", "#radio-none")
WL_CONN = ("#c-service", "#c-modem", "#c-modem-n", "#c-session", "#c-browsers", "#c-last-head", "#c-last-text",
           "#c-last-next")


def _card(r, sels=WL_ROWS):
    return _page_read(r, "/winlink", sels)


def _no_tx_case(o, r, label, want, setup, undo, secs=20):
    """One 'why no TX' of the Before you connect card: setup(), then the Frequency row's note reads 'No TX: ' + want
    in red and /run/winlink/radio's simplex the same; undo() after, whatever happened"""
    try:
        setup()
        time.sleep(2.0)
        end = time.time() + secs
        while True:
            c = _card(r, ("#r-freq-n",))
            if _t(c, "#r-freq-n").startswith("No TX: ") and want in _t(c, "#r-freq-n"):
                break
            if time.time() > end:
                raise Refused(f"{r.name}: {label}: the Frequency row reads {_t(c, '#r-freq-n')!r}, not 'No TX: {want}'")
            time.sleep(2.0)
        simplex = _radio_file(r).get("simplex", "")
        if want not in simplex or not _is_red(c, "#r-freq-n"):
            raise Refused(f"{r.name}: {label}: red {_is_red(c, '#r-freq-n')}, the radio file's simplex {simplex!r}")
        return _t(c, "#r-freq-n")
    finally:
        undo()


# ---- nets-winlink-before-connect ----

def t_wl_before(o):
    """Winlink on (ARDOP), nothing connecting, on each radio: the Before you connect card as the page draws it
    (headless Chromium) against the radio's state and /run/winlink/radio: on the Sentry's page 'No TX: receive only';
    on the classic screen 14.105 'Transmits on the same frequency', the Mode row, the Filter row 'Covers ARDOP's
    1250-1750 Hz at 500 Hz' (by the page's bandwidth) and, narrowed to 1400-1600, 'Does not cover ...' in red; Power
    'Winlink at most 7 W' (5 W on the X6200's battery), a receive-only test transverter's limit named on 144.174;
    Apps 'None', FT8 open: 'FT8' red, LOCK: 'LOCK is on' red; SWR hold 'None'; Last no TX; and the reasons for no TX:
    split with B elsewhere ('No TX: split would send on 14.200.000, not 14.105.000'), RIT +500, XIT +100 (where the
    base has XIT), a TX shift, 14.351 outside the band; each red and in the radio file. Everything put back"""
    _mods()
    res = {}
    try:
        oc.ensure_alike(o, WL_DIAL, USB_D)
        with oc.winlink_on(o, "ardop"):
            with o.step("the Sentry's page: 'No TX: receive only'") as s:
                oa.page_both(o, "A")
                res["sentry"] = oa.each(o, lambda n, r: _t((_wl_ready(r, "ARDOP"), _card(r, ("#r-freq-n",)))[1],
                                                           "#r-freq-n"), wait=120)
                if not all(v.startswith("No TX: ") and "receive only" in v for v in res["sentry"].values()):
                    raise Refused(f"on the Sentry's page: {res['sentry']}")
                s.confirm(str(res["sentry"]))
            with o.step("the classic screen on 14.105 USB-D: Frequency, Mode, Filter, Power, Apps, SWR hold, Last no "
                        "TX") as s:
                for r in o.r.values():
                    oc.classic(r)
                oc.ensure_alike(o, WL_DIAL, USB_D)

                def base(n, r):
                    d = _wl(r)
                    rad = d.get("radio") or {}
                    c = _card(r)
                    bw = int(d.get("bandwidth") or 500)
                    lo, hi = 1500 - bw // 2, 1500 + bw // 2
                    covers = rad.get("filter_low", 9999) <= lo and rad.get("filter_high", 0) >= hi
                    cap = float(rad.get("cap") or 0)
                    want = {"#r-freq": mhz(WL_DIAL), "#r-freq-n": "Transmits on the same frequency, as Winlink must",
                            "#r-mode": "USB-D", "#r-app": "None", "#r-swr": "None"}
                    bad = {k: _t(c, k) for k, v in want.items() if _t(c, k) != v}
                    if not _t(c, "#r-filter-n").startswith(("Covers" if covers else "Does not cover") +
                                                           f" ARDOP's {lo}-{hi} Hz at {bw} Hz"):
                        bad["#r-filter-n"] = _t(c, "#r-filter-n")
                    if cap > 7.0 or (rad.get("cap_battery") and cap != 5.0):
                        bad["cap"] = cap
                    m = re.search(r"Winlink at most (\d+(?:\.\d)?) W", _t(c, "#r-pwr-n"))
                    if not m or float(m.group(1)) != cap or (rad.get("cap_battery") and "battery" not in
                                                            _t(c, "#r-pwr-n")):
                        bad["#r-pwr-n"] = _t(c, "#r-pwr-n")
                    if _t(c, "#r-refused") != "None" and not re.search(r"\d+ (s|min) ago", _t(c, "#r-refused")):
                        bad["#r-refused"] = _t(c, "#r-refused")
                    if any(_is_red(c, k) for k in ("#r-freq-n", "#r-app-n", "#r-swr-n")):
                        bad["red"] = [k for k in ("#r-freq-n", "#r-app-n", "#r-swr-n") if _is_red(c, k)]
                    if bad:
                        raise Refused(f"{n}: the card: {bad}")
                    return {"pwr": _t(c, "#r-pwr-n"), "filter": _t(c, "#r-filter-n"), "battery": rad.get("cap_battery")}
                res["base"] = oa.each(o, base, wait=90)
                s.confirm(str(res["base"]))
            with o.step("Mode USB and LSB: the Mode row's notes") as s:
                def modes(n, r):
                    out = {}
                    for m, word in ((USB, "ARDOP works in USB too"), (0, "USB-D comes with Pat's QSY")):
                        out[m] = _no_tx_free(r, m, word)
                    return out
                with bench.apart({"mode": bench.STEPPED}, "nets-winlink-before-connect: each radio's mode stepped "
                                                          "for the Mode row"):
                    res["modes"] = oa.each(o, modes, wait=90)
                    o.both({"mode": USB_D})
                s.confirm(str(res["modes"]))
            with o.step("the filter narrowed to 1400-1600: 'Does not cover', red") as s:
                def narrow(n, r):
                    flo, fhi = int(r.state.get("flo") or 0), int(r.state.get("fhi") or 0)
                    try:
                        r.send("set filter 1400 1600")
                        r.wait("the filter 1400-1600", lambda: int(r.state.get("flo") or 0) == 1400, 4)
                        time.sleep(2.0)
                        c = _wait(f"{n}: the Filter row", lambda: (lambda c: c if _t(c, "#r-filter-n").startswith(
                            "Does not cover") else None)(_card(r, ("#r-filter-n",))), 15, every=2.0)
                        if not _is_red(c, "#r-filter-n") or "widen the RX filter" not in _t(c, "#r-filter-n"):
                            raise Refused(f"{n}: narrowed: {_t(c, '#r-filter-n')!r} red {_is_red(c, '#r-filter-n')}")
                        return _t(c, "#r-filter-n")
                    finally:
                        r.send(f"set filter {flo} {fhi}")
                        r.wait("the filter back", lambda: int(r.state.get("flo") or 0) == flo, 4)
                with bench.apart({"filter": bench.STEPPED}, "nets-winlink-before-connect: the filter narrowed"):
                    res["filter"] = oa.each(o, narrow, wait=60)
                s.confirm(str(res["filter"]))
            with o.step("FT8 open on both: Apps 'FT8' red; LOCK: 'LOCK is on' red") as s:
                H.ft8_both(o, 14074000)
                try:
                    time.sleep(2.5)
                    ft8 = {n: _card(r, ("#r-app", "#r-app-n")) for n, r in o.r.items()}
                finally:
                    oa._ft8_close(o)
                    oc.ensure_alike(o, WL_DIAL, USB_D)
                bad = {n: c for n, c in ft8.items() if _t(c, "#r-app") != "FT8" or not _is_red(c, "#r-app-n")}
                if bad:
                    raise Refused(f"FT8 open: the Apps row {bad}")

                def lock(n, r):
                    ok, why = _set_wait(r, "lock", 1)
                    try:
                        time.sleep(2.5)
                        c = _card(r, ("#r-app", "#r-app-n"))
                        if not _t(c, "#r-app-n").startswith("LOCK is on") or not _is_red(c, "#r-app-n"):
                            raise Refused(f"{n}: LOCK on: {_t(c, '#r-app-n')!r}")
                        return _t(c, "#r-app-n")
                    finally:
                        _set_wait(r, "lock", 0)
                res["apps"] = {"ft8": {n: _t(c, "#r-app") for n, c in ft8.items()}, "lock": oa.each(o, lock, wait=60)}
                s.confirm(str(res["apps"]))
            with o.step("a receive-only test transverter on 144.174: Power names its limit") as s:
                xv = wi._xvtr_for(144174000)
                with contextlib.ExitStack() as st:
                    for r in o.r.values():
                        st.enter_context(oa.cfg_kept(r, xv))
                    try:
                        o.both({"freq": 144174000, "mode": USB_D})
                        time.sleep(2.5)
                        pw = {n: _t(_card(r, ("#r-pwr-n",)), "#r-pwr-n") for n, r in o.r.items()}
                    finally:
                        oc.ensure_alike(o, WL_DIAL, USB_D)
                if not all("transverter's TX power limit" in v for v in pw.values()):
                    raise Refused(f"through the transverter: {pw}")
                res["xvtr"] = pw
                s.confirm(str(pw))
            with o.step("no TX: split with B elsewhere, RIT, XIT, a TX shift, outside the band") as s:
                def reasons(n, r):
                    out = {}
                    b0 = {}

                    def split_on():
                        b0["was"] = _set_b(r, 14200000, USB_D)
                        _set_wait(r, "split", 1)

                    def split_off():
                        _set_wait(r, "split", 0)
                        if b0.get("was"):
                            _set_b(r, *b0["was"])
                    out["split"] = _no_tx_case(o, r, "split", f"split would send on {mhz(14200000)}, not "
                                               f"{mhz(WL_DIAL)}", split_on, split_off)
                    out["rit"] = _no_tx_case(o, r, "RIT", "RIT is set (+500 Hz)", lambda: _set_wait(r, "rit", 500),
                                             lambda: _set_wait(r, "rit", 0))
                    ok, why = _set_wait(r, "xit", 100)
                    _set_wait(r, "xit", 0)
                    out["xit"] = (_no_tx_case(o, r, "XIT", "XIT is set (+100 Hz)", lambda: _set_wait(r, "xit", 100),
                                              lambda: _set_wait(r, "xit", 0)) if ok else f"no XIT on this base: {why}")
                    kept = []

                    def shift_on():
                        # as the web Bands page sets it (txp-shift-winlink's way): the remote's 'cfg tx_shift' set the
                        # band's value alone and the TX frequency never followed, the card said 'Transmits on the same
                        # frequency' (12-04)
                        import orch_tx_rules as tr
                        b = tr._band_at(r, WL_DIAL)
                        if not b or int((b.get("params") or {}).get("tx_shift") or 0):
                            raise Refused(f"{n}: the band at {WL_DIAL} {b and b.get('name')} missing or shifted as found")
                        kept.append(b)
                        tr._shift_post(r, b, 600)
                        r.wait("split by the shift", lambda: r.state.get("split") == 1, 5)

                    def shift_off():
                        if kept:
                            import orch_tx_rules as tr
                            tr._shift_post(r, kept[-1], 0)
                    out["shift"] = _no_tx_case(o, r, "TX shift", "a TX shift is set on this band", shift_on, shift_off)
                    out["oob"] = _no_tx_case(o, r, "outside the band", f"{mhz(F_OOB)} MHz: ",
                                             lambda: bench.ensure(r, {"freq": F_OOB}),
                                             lambda: bench.ensure(r, {"freq": WL_DIAL}))
                    return out
                with bench.apart({"split": bench.STEPPED, "vfo": bench.STEPPED, "freq": bench.STEPPED,
                                  "rit": bench.STEPPED, "mode": bench.STEPPED},
                                 "nets-winlink-before-connect: each radio's split, VFO B, RIT, XIT, shift and dial set "
                                 "one at a time for the card's reasons, put back"):
                    res["no_tx"] = oa.each(o, reasons, wait=300)
                    oc.ensure_alike(o, WL_DIAL, USB_D)
                s.confirm(str(res["no_tx"]))
        return True, f"the Before you connect card as the radio is: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            for k in ("rit", "xit", "split", "lock"):
                try:
                    if int(r.state.get(k) or 0):
                        r.send(f"set {k} 0")
                except (ValueError, OSError):
                    pass
        oa.home_both(o)


def _no_tx_free(r, mode, word):
    """The Mode row's note with the radio in mode (a free note, not red)"""
    bench.ensure(r, {"mode": mode})
    time.sleep(2.5)
    c = _wait(f"{r.name}: the Mode row in mode {mode}", lambda: (lambda c: c if word in _t(c, "#r-mode-n") else None)(
        _card(r, ("#r-mode", "#r-mode-n"))), 15, every=2.0)
    return f"{_t(c, '#r-mode')}: {_t(c, '#r-mode-n')}"


# ---- the stand-in CMS (on the radio's own 127.0.0.1) ----

FAKE_CMS = r'''
import socket, sys, time
port, limit, mode = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
hold = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", port))
s.listen(1)
s.settimeout(limit)
print("listening", flush=True)
try:
    c, _ = s.accept()
except OSError:
    print("no caller", flush=True)
    sys.exit(0)
c.settimeout(limit)
buf = b""
def line():
    global buf
    while b"\r" not in buf and b"\n" not in buf:
        d = c.recv(512)
        if not d:
            raise EOFError
        buf += d
    i = min(x for x in (buf.find(b"\r"), buf.find(b"\n")) if x >= 0)
    l, buf = buf[:i], buf[i + 1:].lstrip(b"\n")
    return l.decode(errors="replace").strip()
def say(t):
    c.sendall(t.encode())
try:
    say("Callsign :\r")
    print("call", line()[:12], flush=True)
    say("Password :\r")
    line()
    say("[WL2K-5.0-B2FWIHJM$]\r" + (";PQ: 23753528\r" if mode == "pq" else "") + "CMS>\r")
    print("prompted", flush=True)
    while True:
        l = line()
        print("got", l.split(" ")[0][:12], flush=True)
        if mode == "done" and (l == "FF" or l.startswith("F>")):
            time.sleep(hold)
            say("FQ\r")
            print("FQ", flush=True)
            break
except (EOFError, OSError) as e:
    print("closed", type(e).__name__, flush=True)
time.sleep(1)
c.close()
'''


class FakeCms:
    """The stand-in CMS on r (python3 over SSH, 127.0.0.1:CMS_PORT): Callsign, Password, then the B2F prompt, with
    ';PQ:' (a secure login: Pat needs the account's password) or not ('done': FF answered FQ after hold s)"""

    def __init__(self, r, mode, limit=150, hold=0.0):
        self.lines = []
        self.p = subprocess.Popen(["ssh", "-4", "-o", "BatchMode=yes", f"root@{r.host}",
                                   f"python3 - {CMS_PORT} {limit} {mode} {hold}"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.p.stdin.write(FAKE_CMS)
        self.p.stdin.close()
        self.th = threading.Thread(target=self._read, daemon=True)
        self.th.start()
        end = time.time() + 15
        while time.time() < end and "listening" not in self.lines:
            time.sleep(0.2)
        if "listening" not in self.lines:
            self.close()
            raise Refused(f"{r.name}: the stand-in CMS did not start ({self.lines[-3:]})")

    def _read(self):
        for x in self.p.stdout:
            self.lines.append(x.strip())

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
        self.th.join(3)


def _wl_call(r):
    d = _wl(r, timeout=30)
    return (d.get("mycall") or d.get("radio_mycall") or "").upper()


# ---- nets-winlink-prompts ----

def t_wl_prompts(o, s, l):
    """Pat's questions in the mailbox: the busy channel (l sends a tone on 14.105 while s's Pat connects over ARDOP:
    s holds off and Pat asks to go ahead; orch_cable's winlink-busy run whole), then the password (no Winlink password
    on s: NOT RUN when the owner's is set): s's Pat over telnet to a stand-in CMS on s's own 127.0.0.1 that asks a secure
    login (';PQ:'): Pat asks the password in the mailbox, nobody answers, and a minute later the connection ends
    'context deadline exceeded' (Pat's log), the Connections card's last connection 'the password prompt timed out'
    with what to do next"""
    _mods()
    S = o.r[s]
    res = {}
    if _wl(S, timeout=30).get("password") != "none":
        raise Refused(f"needs the owner's word: no Winlink password on the {s} for the password prompt (the owner's is "
                      f"set, and the page cannot put it back once cleared)")
    try:
        H.test_calls(o)
        with o.step(f"the busy channel: {l} sends, {s}'s Pat holds off and asks (winlink-busy)") as st:
            ok, says, data = oc.t_winlink_busy(o, s, l)
            res["busy"] = says
            if ok is False:
                raise Refused(f"the busy channel: {says}")
            st.confirm(says)
        with o.step(f"the password: {s}'s Pat to the stand-in CMS asking a secure login; the prompt, a minute, "
                    f"'context deadline exceeded'") as st:
            with oc.winlink_on(o, "ardop"):
                oc.classic(S)
                _wl_ready(S, "ARDOP")
                call = _wl_call(S)
                cms = FakeCms(S, "pq", limit=150)
                t0 = time.time()
                ps = oc.PatSession(S, f"telnet://{call}:CMSTelnet@127.0.0.1:{CMS_PORT}/wl2k", loopback=True)
                try:
                    while ps.alive() and time.time() - t0 < 130:
                        time.sleep(1.0)
                    secs = round(time.time() - t0, 1)
                finally:
                    ps.close()
                    cms.close()
                log = oa.ssh(S, f"tail -n 40 {WL_RUN}/pat-own.log 2>/dev/null; true")
                d = _wl(S, timeout=30)
                res["password"] = {"prompts": ps.kinds(), "secs": secs, "cms": cms.lines[-4:],
                                   "last": d.get("last_text"), "next": d.get("last_next")}
                if not any("pass" in str(k).lower() for k in ps.kinds()):
                    raise Refused(f"{s}: no password question from Pat ({ps.result()})")
                if "context deadline exceeded" not in log and "context deadline exceeded" not in str(ps.result()):
                    raise Refused(f"{s}: Pat's log without 'context deadline exceeded' ({log.strip()[-200:]!r})")
                if not 50 <= secs <= 125:
                    raise Refused(f"{s}: the unanswered password ended after {secs} s, not a minute")
                if "password prompt timed out" not in str(d.get("last_text")):
                    raise Refused(f"{s}: the last connection says {d.get('last_text')!r}")
                st.confirm(str(res["password"]))
        return True, f"Pat's questions: busy {res['busy']}; password {res['password']}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-winlink-connections ----

@contextlib.contextmanager
def _mailbox_open(r):
    """Pat's mailbox open in a headless Chromium (the radio's address, port 8080) while the block runs"""
    with _browser() as br:
        page = br.new_page()
        page.goto(f"http://{oa._addr(r.host)}:8080/ui", wait_until="domcontentloaded", timeout=30000)
        yield page


def t_wl_connections(o):
    """The Connections card on each radio: Winlink switched on from off, the Modem row 'Waiting for the radio's
    audio' before 'Ready' (said when caught), then Service 'Running', Modem 'Ready' 'ARDOP on the radio's audio',
    Session 'Idle'; the mailbox open in a headless browser: the browsers' count up by one ('The mailbox is open in 1
    browser'), closed: down again; a telnet connection to a stand-in CMS on the radio's own 127.0.0.1 held 10 s after
    its handshake: Session 'Connected' (or 'Calling a gateway') meanwhile, then the last connection 'Done with ...:
    nothing to send or receive'. Not here: the Modem row's red 'fell behind' (no decoder made to drop audio)"""
    _mods()
    res = {}
    found = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            found[n] = _wl(r, timeout=30)
            with o.step(f"{n}: off, then on: 'Waiting for the radio's audio', then Running, Ready, Idle") as st:
                _wl(r, {"enabled": False})
                seen = []
                _wl(r, {"enabled": True, "modem_choice": "ardop"}, timeout=120)
                end = time.time() + 60
                while time.time() < end:
                    d = _wl(r, timeout=20)
                    if not seen or seen[-1] != d.get("modem"):
                        seen.append(d.get("modem"))
                    if d.get("modem") == "ready" and d.get("service") == "running":
                        break
                    time.sleep(0.5)
                oc.classic(r)
                c = _card(r, WL_CONN)
                want = {"#c-service": "Running", "#c-modem": "Ready", "#c-modem-n": "ARDOP on the radio's audio",
                        "#c-session": "Idle"}
                bad = {k: _t(c, k) for k, v in want.items() if _t(c, k) != v}
                out["modem_seen"] = seen
                if bad:
                    raise Refused(f"{n}: the card {bad} (modem went {seen})")
                st.confirm(f"modem {seen}; {want}")
            with o.step(f"{n}: the mailbox open in a browser: the count up, then down") as st:
                b0 = int(_wl(r).get("browsers") or 0)
                with _mailbox_open(r):
                    up = _wait(f"{n}: the browsers' count up", lambda: (lambda d: d if int(d.get("browsers") or 0) ==
                                                                         b0 + 1 else None)(_wl(r)), 20, every=1.5)
                    c = _card(r, ("#c-browsers",))
                    if not _t(c, "#c-browsers").startswith("The mailbox is open in"):
                        raise Refused(f"{n}: the Session row says {_t(c, '#c-browsers')!r}")
                _wait(f"{n}: the count down", lambda: int(_wl(r).get("browsers") or 0) == b0, 30, every=2.0)
                out["browsers"] = (b0, up.get("browsers"), _t(c, "#c-browsers"))
                st.confirm(str(out["browsers"]))
            with o.step(f"{n}: a telnet session to the stand-in CMS: Connected meanwhile, then 'Done with'") as st:
                call = _wl_call(r)
                cms = FakeCms(r, "done", limit=120, hold=10)
                t0 = time.time()
                ps = oc.PatSession(r, f"telnet://{call}:CMSTelnet@127.0.0.1:{CMS_PORT}/wl2k", loopback=True)
                sessions = []
                try:
                    while ps.alive() and time.time() - t0 < 100:
                        sessions.append(_wl(r, timeout=20).get("session"))
                        time.sleep(1.0)
                finally:
                    ps.close()
                    cms.close()
                time.sleep(3.0)
                d = _wl(r, timeout=30)
                c = _card(r, ("#c-last-head", "#c-last-text"))
                out["session"] = {"seen": sorted(set(x for x in sessions if x)), "last": d.get("last_result"),
                                  "text": d.get("last_text"), "card": _t(c, "#c-last-head"), "cms": cms.lines[-3:]}
                if not any(x in ("connected", "dialing") for x in sessions):
                    rr = ps.result()
                    raise Refused(f"{n}: the Session row never Connected/Calling: {out['session']} (Pat: "
                                  f"{rr['log'][-3:]}, done {rr.get('done')}, {ps.other[-2:]})")
                if d.get("last_result") not in ("done", "delivered") or not str(d.get("last_text")).startswith("Done "
                                                                                                                "with"):
                    raise Refused(f"{n}: the last connection {out['session']} (Pat: {ps.result()['log'][-3:]})")
                st.confirm(str(out["session"]))
        return True, f"the Connections card on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, d in found.items():
            try:
                _wl(o.r[n], {"enabled": bool(d.get("enabled")), "modem_choice": d.get("modem_choice") or "ardop"},
                    timeout=120)
            except Refused as e:
                o.st.ev(f"{n}: Winlink NOT put back as found ({e})", "bad")
        oa.home_both(o)


# ---- nets-winlink-enable ----

def t_wl_enable(o):
    """Enabled on each radio: off, neither Pat nor any modem runs; on (ARDOP), pat and ardopcf run within 30 s and the
    Status reads 'Running as <call>'; the supervisor stopped with the setting kept and started as at power on
    (/etc/init.d/S98winlink start): both run again; off: both gone within 30 s. Winlink put back as found"""
    _mods()
    res, found = {}, {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            found[n] = _wl(r, timeout=30)
            with o.step(f"{n}: off: nothing runs; on: pat and ardopcf, 'Running as CALL'") as st:
                _wl(r, {"enabled": False}, timeout=120)
                _wait(f"{n}: nothing running when off", lambda: not any(_pids(r, p) for p in
                                                                        ("pat", "ardopcf", "x6x00-mercury", "xara")), 30)
                t0 = time.time()
                _wl(r, {"enabled": True, "modem_choice": "ardop"}, timeout=120)
                _wait(f"{n}: pat and ardopcf", lambda: _pids(r, "pat") and _pids(r, "ardopcf"), 30)
                call = _wl_call(r)
                d = _wait(f"{n}: 'Running as {call}'", lambda: (lambda d: d if d.get("text", "").startswith(
                    f"Running as {call}") else None)(_wl(r, timeout=20)), 30, every=2.0)
                out["on"] = {"secs": round(time.time() - t0, 1), "text": d["text"]}
                st.confirm(str(out["on"]))
            with o.step(f"{n}: the supervisor stopped, started as at power on: both run again") as st:
                oa.ssh(r, "x6100-winlink stop >/dev/null 2>&1; true", 60)
                _wait(f"{n}: stopped", lambda: not _pids(r, "pat"), 40)
                if "enabled=1" not in oa.ssh(r, "cat /mnt/winlink.conf"):
                    raise Refused(f"{n}: the setting not kept by the stop")
                oa.ssh(r, "/etc/init.d/S98winlink start >/dev/null 2>&1; true", 60)
                _wait(f"{n}: pat and ardopcf after the boot start", lambda: _pids(r, "pat") and _pids(r, "ardopcf"), 40)
                out["boot"] = "running again"
                st.confirm(out["boot"])
            with o.step(f"{n}: off: both gone") as st:
                _wl(r, {"enabled": False}, timeout=120)
                _wait(f"{n}: pat and ardopcf gone", lambda: not _pids(r, "pat") and not _pids(r, "ardopcf"), 30)
                d = _wl(r, timeout=20)
                out["off"] = d.get("state")
                if d.get("state") != "off":
                    raise Refused(f"{n}: off, the status {d.get('state')} {d.get('text')}")
                st.confirm("off")
        return True, f"Enabled runs Pat and the modem, with the radio's start too: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, d in found.items():
            try:
                _wl(o.r[n], {"enabled": bool(d.get("enabled")), "modem_choice": d.get("modem_choice") or "ardop"},
                    timeout=120)
            except Refused as e:
                o.st.ev(f"{n}: Winlink NOT put back as found ({e})", "bad")
        oa.home_both(o)


# ---- nets-winlink-logs ----

LOG_SECTIONS = ("==== status:", "==== the radio (the GUI):", "==== Pat's log:", "==== Pat's output:", "==== ardopcf:",
                "==== Mercury (x6x00-mercury):", "==== XARA's settings:", "==== XARA (xara):", "==== Pat's event log:")
BENCH_PW = "BenchPw-7Q1TST"


def t_wl_logs(o):
    """Logs Download on each radio (Winlink on): GET /api/winlink/logs 200, text, an attachment named
    winlink-logs-*.txt, with its nine sections (status, the radio, Pat's log and output, ardopcf, Mercury, XARA's settings
    and log, Pat's event log); with no Winlink password a test password set for it (cleared after): nowhere in the
    download; the owner's set: no ';PR:' answer or telnet URL password unmasked; by a foreign Host name: refused (403)"""
    _mods()
    res = {}
    try:
        with oc.winlink_on(o, "ardop"):
            for n, r in _both(o):
                out = res.setdefault(n, {})
                with o.step(f"{n}: the download: its sections, no password, refused by another name") as st:
                    _wl_ready(r, "ARDOP")
                    set_here = _wl(r, timeout=30).get("password") == "none"
                    if set_here:
                        _wl(r, {"password": BENCH_PW}, timeout=120)
                    try:
                        code, hdr, body = _raw(r, "/api/winlink/logs")
                        text = body.decode(errors="replace")
                    finally:
                        if set_here:
                            _wl(r, {"clear_password": True}, timeout=120)
                    missing = [x for x in LOG_SECTIONS if x not in text]
                    leaked = BENCH_PW in text or re.search(r";PR:\s*(?!\*\*\*)\S+", text) or \
                        re.search(r"://[^\s/:@]*:(?!\*\*\*)[^\s/@]+@", text.replace("CMSTelnet@", "***@"))
                    code2, _, _ = _raw(r, "/api/winlink/logs", headers={"Host": "evil.example"})
                    out.update(code=code, type=hdr.get("content-type"), disp=hdr.get("content-disposition"),
                               bytes=len(body), missing=missing, leaked=bool(leaked), foreign=code2,
                               test_password=set_here)
                    if code != 200 or not str(hdr.get("content-type", "")).startswith("text/plain") or \
                            not re.search(r'filename="winlink-logs-\d{8}-\d{4}\.txt"', hdr.get("content-disposition", "")):
                        raise Refused(f"{n}: the download {out}")
                    if missing or leaked or code2 != 403:
                        raise Refused(f"{n}: {out}")
                    st.confirm(str(out))
        return True, f"the logs download on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-winlink-mercury ----

def _cpu(r, pid, secs):
    """pid's share of the whole processor over secs (as busybox top: of all cores), percent"""
    def snap():
        out = oa.ssh(r, f"cat /proc/{pid}/stat /proc/stat 2>/dev/null | head -2; true").splitlines()
        if len(out) < 2:
            return None
        f = out[0].rsplit(")", 1)[-1].split()
        me = int(f[11]) + int(f[12])
        tot = sum(int(v) for v in out[1].split()[1:8])
        return me, tot
    a = snap()
    time.sleep(secs)
    b = snap()
    if not a or not b or b[1] == a[1]:
        return None
    return round(100.0 * (b[0] - a[0]) / (b[1] - a[1]), 1)


def t_wl_mercury(o):
    """Mercury chosen on each radio's Winlink page (Winlink on): Pat restarts, ardopcf stops, x6x00-mercury runs with
    its settings in /run/winlink/mercury.ini, listening on 127.0.0.1 8300, 8301 and 8100 only; the Modem row 'Mercury on
    the radio's audio', Ready. Ten minutes listening: its processor share sampled (as top), the Modem row never 'fell
    behind' (and, were it so, Pat's log saying it); then ARDOP again: ardopcf back, its share for comparison (Mercury
    the more). Not here: the red row and Pat's line when a decoder drops audio (nothing made to load the radio)"""
    _mods()
    res = {}
    try:
        with oc.winlink_on(o, "ardop"):
            with o.step("Mercury chosen: Pat restarted, ardopcf gone, x6x00-mercury, its ports on 127.0.0.1 only, "
                        "the Modem row") as s:
                def choose(n, r):
                    _wl_ready(r, "ARDOP")
                    pat0 = _pids(r, "pat")
                    _wl(r, {"modem_choice": "mercury"}, timeout=120)
                    _wait(f"{n}: x6x00-mercury, no ardopcf", lambda: _pids(r, "x6x00-mercury") and
                          not _pids(r, "ardopcf"), 60, every=2.0)
                    _wl_ready(r, "Mercury", 90)
                    ports = oa.ssh(r, "netstat -ltn 2>/dev/null | awk '{print $4}'; true").split()
                    mine = [p for p in ports if p.endswith((":8300", ":8301", ":8100"))]
                    ini = oa.ssh(r, f"ls {WL_RUN}/mercury.ini 2>/dev/null; true").strip()
                    c = _card(r, ("#c-modem", "#c-modem-n"))
                    out = {"pat_restarted": _pids(r, "pat") != pat0, "ports": mine, "ini": bool(ini),
                           "row": f"{_t(c, '#c-modem')} / {_t(c, '#c-modem-n')}"}
                    if not out["pat_restarted"] or sorted(mine) != ["127.0.0.1:8100", "127.0.0.1:8300",
                                                                    "127.0.0.1:8301"] or not ini or \
                            _t(c, "#c-modem-n") != "Mercury on the radio's audio" or _t(c, "#c-modem") != "Ready":
                        raise Refused(f"{n}: Mercury: {out}")
                    return out
                res["select"] = oa.each(o, choose, wait=240)
                s.confirm(str(res["select"]))
            with o.step("ten minutes listening: Mercury's share, the Modem row never 'fell behind'") as s:
                def load(n, r):
                    pid = _pids(r, "x6x00-mercury")[0]
                    shares, rows = [], []
                    end = time.time() + 600
                    while time.time() < end:
                        v = _cpu(r, pid, 25)
                        if v is not None:
                            shares.append(v)
                        rows.append(_wl(r, timeout=20).get("modem"))
                    behind = rows.count("behind")
                    said = oa.ssh(r, f"grep -c 'could not keep up' {WL_RUN}/pat-own.log 2>/dev/null; true").strip()
                    out = {"share": round(sum(shares) / len(shares), 1) if shares else None, "max": max(shares or [0]),
                           "behind": behind, "log_said": said}
                    if behind:
                        raise Refused(f"{n}: Mercury fell behind {behind} times in 10 min (Pat's log said it {said}): "
                                      f"{out}")
                    return out
                res["load"] = oa.each(o, load, wait=700)
                s.confirm(str(res["load"]))
            with o.step("ARDOP again: ardopcf back, Mercury gone, ARDOP's share") as s:
                def back(n, r):
                    _wl(r, {"modem_choice": "ardop"}, timeout=120)
                    _wait(f"{n}: ardopcf back", lambda: _pids(r, "ardopcf") and not _pids(r, "x6x00-mercury"), 60,
                          every=2.0)
                    _wl_ready(r, "ARDOP", 60)
                    share = _cpu(r, _pids(r, "ardopcf")[0], 60)
                    m = res["load"][n]["share"]
                    if share is not None and m is not None and share > m:
                        raise Refused(f"{n}: ARDOP {share} % over Mercury's {m} %")
                    return share
                res["ardop"] = oa.each(o, back, wait=200)
                s.confirm(str(res["ardop"]))
        return True, f"Mercury: {res['select']}; its share {res['load']}, ARDOP's {res['ardop']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- nets-winlink-mismatch ----

def _pat_cli_connect(r, url, secs=60, after_port_down=None):
    """Pat's command line on r connecting url without the radio's modem switch (OPENX6X00_MODEM_SWITCH unset: Pat as
    upstream), its lines into the supervisor's own Pat log and event log so its Watch judges the outcome; ended after
    secs at most (no timeout on the radio: backgrounded and killed). after_port_down (a TCP port): started on the
    radio itself the moment nothing listens there any more (30 s at most), a modem switch's gap"""
    wait = ""
    if after_port_down:
        wait = (f"i=0; while [ $i -lt 1500 ] && netstat -ltn 2>/dev/null | grep -q ':{int(after_port_down)} '; do "
                f"usleep 20000; i=$((i+1)); done; ")
    # its first words and its last (12-05: a prompt repeated without end filled the last 12 lines, and what led to
    # it was lost)
    cmd = (f"{wait}env -u OPENX6X00_MODEM_SWITCH XDG_CONFIG_HOME=/var/lib/winlink XDG_DATA_HOME=/mnt/winlink "
           f"XDG_STATE_HOME=/var/lib/winlink/state GOMAXPROCS=2 nice -n 10 pat --log {WL_RUN}/pat-own.log "
           f"--event-log {WL_RUN}/eventlog.json connect '{url}' < /dev/null > /tmp/bench_pat_cli.txt 2>&1 & p=$!; "
           f"( sleep {secs}; kill $p 2>/dev/null ) & k=$!; wait $p; kill $k 2>/dev/null; "
           f"head -c 700 /tmp/bench_pat_cli.txt; echo ' ... '; tail -c 300 /tmp/bench_pat_cli.txt; "
           f"rm -f /tmp/bench_pat_cli.txt")
    return oa.ssh(r, cmd, secs + (60 if after_port_down else 30))     # the wait for the port: 30 s at most


def t_wl_mismatch(o, s):
    """The Connections card's last connection when the modem does not fit the call, on s (Mercury chosen; the cable's
    gates on in case one keys, 0.1 W): a VARA HF call asking a bandwidth Mercury has not (bw=1000, APP > Mail's path):
    'Mercury has no 1000 Hz', nothing keyed; Pat's command line (no modem switch) calling through ARDOP: 'Pat called
    through ARDOP, but the radio runs Mercury', nothing keyed; XARA chosen but not running (a Winlink callsign it refuses,
    WL_XARA_REFUSED_CALL) and called through VARA HF: 'XARA was not ready', nothing keyed. The callsign, Mercury and
    Winlink put back"""
    _mods()
    S = o.r[s]
    l = _other(s)
    res = {}
    try:
        H.test_calls(o)
        call = H.TEST_CALLS[l]
        oc.ensure_alike(o, WL_DIAL, USB_D)
        oc.classic(S)
        with oc.winlink_on(o, "mercury"):
            _wl_ready(S, "Mercury", 120)
            with oc.session(o, f"winlink-mismatch {s}", [s], WL_DIAL):
                oc.role(o, s)
                with o.step(f"{s}: VARA HF with bw=1000: Mercury has no 1000 Hz, nothing keyed") as st:
                    t0 = time.time()
                    ps = oc.PatSession(S, f"varahf:///{call}?freq={WL_DIAL // 1000}&bw=1000")
                    try:
                        while ps.alive() and time.time() - t0 < 60:
                            time.sleep(1.0)
                    finally:
                        ps.close()
                    time.sleep(3.0)
                    d = _wl(S, timeout=30)
                    keyed = oc.tx_spans(S, t0)
                    res["bw"] = {"last": d.get("last_text"), "keyed": len(keyed)}
                    if keyed or "has no 1000 Hz" not in str(d.get("last_text")):
                        raise Refused(f"{s}: bw=1000: {res['bw']} (Pat: {ps.result()['log'][-3:]})")
                    st.confirm(str(res["bw"]))
                with o.step(f"{s}: Pat's command line through ARDOP: 'but the radio runs Mercury', nothing keyed") as st:
                    t0 = time.time()
                    out = _pat_cli_connect(S, f"ardop:///{call}?freq={WL_DIAL // 1000}", 60)
                    time.sleep(4.0)
                    d = _wl(S, timeout=30)
                    keyed = oc.tx_spans(S, t0)
                    res["ardop"] = {"last": d.get("last_text"), "next": d.get("last_next"), "keyed": len(keyed),
                                    "pat": out.strip()[-160:]}
                    if keyed or "Pat called through ARDOP, but the radio runs Mercury" not in str(d.get("last_text")):
                        raise Refused(f"{s}: through ARDOP: {res['ardop']}")
                    st.confirm(str(res["ardop"]))
                with o.step(f"{s}: XARA chosen but not running (a Winlink callsign it refuses): Pat's VARA HF "
                            f"call: 'XARA was not ready', nothing keyed") as st:
                    # Called during a Mercury-to-XARA switch the call lost the race three runs out of three (12-05:
                    # XARA listened before Pat's own start was through, LOOK, and the call went out). The message is
                    # the same whenever the chosen modem does not listen on 8300: XARA refused a Winlink callsign of
                    # more than 7 characters (xara_refused), which the page takes (3-12), so it never starts
                    mycall = _wl(S, timeout=30).get("mycall") or ""
                    # Pat's account check, as its Connect begins: a callsign it has not seen confirmed is looked up at
                    # winlink.org, and with no account Pat waits at its 'Winlink Account activation' prompt ('Answer
                    # [c(ontinue), a(bort)]', a busy channel's words) and never reaches the modem (12-05: two FAILs, and
                    # the 'BUSY' taken for a modem before). Marked confirmed for the step, as Pat marks a known call
                    # (no lookup of a test call outside), and as found after
                    acct = f"{WL_PAT_STATE}/.account-confirmed_{WL_XARA_REFUSED_CALL}.json"
                    acct0 = oa.ssh(S, f"cat {acct} 2>/dev/null; true").strip()
                    try:
                        oa.ssh(S, f"date -u +'\"%Y-%m-%dT%H:%M:%SZ\"' > {acct}")
                        _wl(S, {"mycall": WL_XARA_REFUSED_CALL, "modem_choice": "xara"}, timeout=120)
                        d = _wait(f"{s}: XARA refusing {WL_XARA_REFUSED_CALL}, Mercury stopped",
                                  lambda: (lambda d: d if d.get("xara") != "running" and d.get("mercury") != "running"
                                           and "XARA does not take" in str(d.get("text")) else None)(_wl(S, timeout=30)),
                                  60, every=2.0)
                        res["refusal"] = d.get("text")
                        if _pids(S, "xara"):
                            raise Refused(f"{s}: XARA runs under {WL_XARA_REFUSED_CALL}: {d.get('text')}")
                        # who still answers on VARA's port: on 12-05 Pat's call met a modem there that said BUSY
                        # (Pat's busy-channel prompt, no call made) with Mercury no longer 'running' and no XARA: the
                        # call now starts the moment nothing listens on 8300 (30 s at most)
                        res["port_8300"] = " ".join(oa.ssh(S, "netstat -ltnp 2>/dev/null | grep ':8300 '; true").split())
                        t0 = time.time()
                        out = _pat_cli_connect(S, f"varahf:///{call}?freq={WL_DIAL // 1000}", 45,
                                               after_port_down=8300)
                        time.sleep(4.0)
                        d = _wl(S, timeout=30)
                        keyed = oc.tx_spans(S, t0)
                        res["ready"] = {"last": d.get("last_text"), "next": d.get("last_next"), "keyed": len(keyed),
                                        "pat": out.strip()[-160:], "port_8300_before": res["port_8300"]}
                        if keyed or "XARA was not ready" not in str(d.get("last_text")):
                            raise Refused(f"{s}: XARA not running: {res['ready']}")
                        st.confirm(str(res["ready"]))
                    finally:
                        _wl(S, {"mycall": mycall, "modem_choice": "mercury"}, timeout=120)
                        oa.ssh(S, f"printf '%s\\n' '{acct0}' > {acct}" if acct0.startswith('"') else f"rm -f {acct}")
        return True, f"the mismatch messages on {s}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oc.home(o, S)


# ---- nets-winlink-station ----

def t_wl_station(o):
    """The Station card on each radio (GET /winlink 200; Winlink off for the saves, /mnt/winlink.conf kept and put back
    byte for byte, Enabled as found): test values saved (POST /api/winlink: a test call, a locator, each modem with each
    of its bandwidths, the VARA HF licence box) land in /mnt/winlink.conf; empty callsign and locator: the radio's
    (radio_mycall without /P, radio_locator); wrong ones refused (400: a call, a locator, ARDOP 300, Mercury 1000,
    XARA 1000); the password write only: a test one (with none set) reads back 'page' / Set, never itself, nowhere in
    the file or the page's answer, Clear takes it to 'none'; with Winlink on and no password anywhere, the page's
    notice says so in red"""
    _mods()
    res, found = {}, {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            found[n] = _wl(r, timeout=30)
            with oa.file_kept(r, "/mnt/winlink.conf"):
                with o.step(f"{n}: the page; saves land in /mnt/winlink.conf; empties are the radio's; wrong ones "
                            f"refused") as st:
                    code, _, _ = _raw(r, "/winlink")
                    if code != 200:
                        raise Refused(f"{n}: GET /winlink {code}")
                    if found[n].get("enabled"):
                        _wl(r, {"enabled": False}, timeout=120)
                    call = H.TEST_CALLS.get(n, "Q1TST")
                    for body, line in (({"mycall": call, "locator": "FN20ab"}, (f"mycall={call}", "locator=FN20ab")),
                                       ({"modem_choice": "ardop", "bandwidth": 2000}, ("modem=ardop", "bandwidth=2000")),
                                       ({"bandwidth": 200}, ("bandwidth=200",)),
                                       ({"modem_choice": "mercury", "mercury_bandwidth": 500},
                                        ("modem=mercury", "mercury_bandwidth=500")),
                                       ({"mercury_bandwidth": 2750}, ("mercury_bandwidth=2750",)),
                                       ({"modem_choice": "xara", "xara_bandwidth": 500, "vara_licence": True},
                                        ("modem=xara", "xara_bandwidth=500", "vara_licence=1")),
                                       ({"xara_bandwidth": 2750, "vara_licence": False},
                                        ("xara_bandwidth=2750", "vara_licence=0"))):
                        _wl(r, body)
                        conf = oa.ssh(r, "cat /mnt/winlink.conf")
                        if not all(x in conf.splitlines() for x in line):
                            raise Refused(f"{n}: saved {body}, /mnt/winlink.conf {conf.splitlines()}")
                    d = _wl(r, {"mycall": "", "locator": ""})
                    radio_call = max((oa.cfg(r, "callsign") or "").upper().split("/"), key=len)
                    if d.get("mycall") or d.get("locator") or d.get("radio_mycall") != radio_call:
                        raise Refused(f"{n}: emptied: mycall {d.get('mycall')!r}, radio_mycall {d.get('radio_mycall')!r} "
                                      f"(the radio's {radio_call!r})")
                    wrong = {}
                    for body in ({"mycall": "Q1 TST"}, {"locator": "ZZ99"}, {"bandwidth": 300},
                                 {"mercury_bandwidth": 1000}, {"xara_bandwidth": 1000}):
                        stt, dd = oc._winlink(r, body, timeout=30)
                        wrong[list(body)[0]] = stt
                    if any(v != 400 for v in wrong.values()):
                        raise Refused(f"{n}: wrong values answered {wrong}")
                    out.update(saved="all", empty_call=d.get("radio_mycall"), wrong=wrong)
                    st.confirm(str(out))
                with o.step(f"{n}: the password write only: Set, never shown; Clear; the notice in red") as st:
                    pw0 = _wl(r, timeout=30).get("password")
                    out["password_found"] = pw0
                    if pw0 == "none":
                        stt, text = oa.http(r, "/api/winlink", "POST", {"password": BENCH_PW}, timeout=120)
                        conf = oa.ssh(r, "cat /mnt/winlink.conf")
                        d = _wl(r, timeout=30)
                        if BENCH_PW in text or BENCH_PW in conf or d.get("password") != "page" or \
                                not d.get("password_set"):
                            raise Refused(f"{n}: a password set: page {d.get('password')} set {d.get('password_set')}, "
                                          f"in the answer {BENCH_PW in text}, in the file {BENCH_PW in conf}")
                        c = _card(r, ("#pw-state",))
                        if _t(c, "#pw-state") != "Set":
                            raise Refused(f"{n}: the password row reads {_t(c, '#pw-state')!r}")
                        d = _wl(r, {"clear_password": True}, timeout=120)
                        if d.get("password") != "none":
                            raise Refused(f"{n}: Clear left {d.get('password')}")
                        with oc.winlink_on(o, "ardop"):
                            c = _card(r, ("#notice-text", "#pw-state"))
                            if "No Winlink password on the radio" not in _t(c, "#notice-text") or \
                                    _t(c, "#pw-state") != "Not set":
                                raise Refused(f"{n}: no password anywhere: notice {_t(c, '#notice-text')[:80]!r}, row "
                                              f"{_t(c, '#pw-state')!r}")
                        out["password"] = "Set, Clear, the notice"
                    else:
                        c = _card(r, ("#pw-state",))
                        want = {"page": "Set", "pat": "Set in Pat's own Settings"}[pw0]
                        if _t(c, "#pw-state") != want:
                            raise Refused(f"{n}: the owner's password ({pw0}) reads {_t(c, '#pw-state')!r}")
                        out["password"] = f"the owner's: {want} (not changed)"
                    st.confirm(out["password"])
        return True, f"the Station card on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, d in found.items():
            try:
                _wl(o.r[n], {"enabled": bool(d.get("enabled"))}, timeout=120)
            except Refused as e:
                o.st.ev(f"{n}: Winlink's Enabled NOT put back ({e})", "bad")
        oa.home_both(o)


# ---- nets-winlink-no-tx ----

def _refusal(o, S, s, call, label, url, pattern, secs=60):
    """s's Pat calls url (APP > Mail's path): the radio's message like pattern, nothing keyed, Pat's log with a
    'GoldCorpHF: ' line saying it; {said, log}"""
    t0 = time.time()
    n0 = int(oa.ssh(S, f"wc -l < {WL_RUN}/pat-own.log 2>/dev/null || echo 0").strip() or 0)
    ps = oc.PatSession(S, url)
    try:
        said = oa.wait_msg(S, t0, pattern, secs)
        time.sleep(3.0)
    finally:
        ps.close()
    keyed = oc.tx_spans(S, t0)
    if keyed:
        raise Refused(f"{s} KEYED with {label}: {keyed}")
    time.sleep(2.0)
    log = oa.ssh(S, f"tail -n +{n0 + 1} {WL_RUN}/pat-own.log 2>/dev/null | grep 'GoldCorpHF: '; true").strip()
    words = [w.strip("(),.:") for w in said.split(", ", 1)[-1].split()]
    key = max(words, key=len) if words else ""
    if not log or key not in log:
        raise Refused(f"{s}: {label}: said {said!r}, Pat's log has no GoldCorpHF line for it ({log[-160:]!r})")
    return {"said": said, "log": log.splitlines()[-1][:120]}


def t_wl_no_tx(o, s, l):
    """Pat on s calls l over ARDOP (APP > Mail's path, 0.1 W, the cable's gates on in case it keys) with what keeps
    Winlink off the air, each refused with its words on the screen and a 'GoldCorpHF: ' line in Pat's log, nothing
    keyed: FT8 open ('FT8 is open, close it'); split with B on 14.200 ('split would send on 14.200.000, not
    14.105.000'); a TX shift ('a TX shift is set on this band'); a call on 14.351 ('14.351.000 MHz: ...', outside the
    band); Pat's QSY refused with LOCK on ('the frequency is locked (LOCK)') and to 1 kHz ('not a frequency the radio
    can tune'). Not here: 'on the air', 'busy' and 'no data from the base' (none made). Everything put back"""
    _mods()
    S = o.r[s]
    res = {}
    try:
        H.test_calls(o)
        call = H.TEST_CALLS[l]
        url = f"ardop:///{call}?freq={WL_DIAL // 1000}"
        oc.ensure_alike(o, WL_DIAL, USB_D)
        oc.classic(S)
        with oc.winlink_on(o, "ardop"):
            _wl_ready(S, "ARDOP")
            with oc.session(o, f"winlink-no-tx-reasons {s}", [s], WL_DIAL):
                oc.role(o, s)
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "split": bench.STEPPED,
                                  "vfo": bench.STEPPED},
                                 f"nets-winlink-no-tx: {s}'s FT8, split, shift, dial and LOCK set to be refused"):
                    with o.step(f"{s}: FT8 open: 'FT8 is open, close it'") as st:
                        S.send("ft8 open")
                        S.wait("FT8 open", lambda: oa.win(S) == "FT8", 8)
                        try:
                            res["ft8"] = _refusal(o, S, s, call, "FT8 open", url, r"^Winlink: no (TX|QSY).*FT8 is open, "
                                                                                    r"close it")
                        finally:
                            S.send("ft8 close")
                            S.wait("FT8 closed", lambda: oa.win(S) != "FT8", 8)
                            bench.ensure(S, {"freq": WL_DIAL, "mode": USB_D})
                        st.confirm(str(res["ft8"]))
                    with o.step(f"{s}: split with B on 14.200") as st:
                        was = _set_b(S, 14200000, USB_D)
                        _set_wait(S, "split", 1)
                        try:
                            res["split"] = _refusal(o, S, s, call, "split", url, r"^Winlink: no TX, split would send on "
                                                    + re.escape(mhz(14200000)))
                        finally:
                            _set_wait(S, "split", 0)
                            _set_b(S, *was)
                        st.confirm(str(res["split"]))
                    with o.step(f"{s}: a TX shift (600 Hz, split on)") as st:
                        # A shift moves the TX frequency only in split (radio_tx_freq): alone it sends on the dial,
                        # nothing to refuse (both ways 12-05, 'it said: []')
                        was = _set_b(S, WL_DIAL + 600, USB_D)
                        try:
                            with oa.cfg_kept(S, {"tx_shift": 600}):
                                _set_wait(S, "split", 1)
                                try:
                                    res["shift"] = _refusal(o, S, s, call, "a TX shift", url,
                                                            r"^Winlink: no TX, a TX shift is set on this band")
                                finally:
                                    _set_wait(S, "split", 0)
                        finally:
                            _set_b(S, *was)
                        st.confirm(str(res["shift"]))
                    with o.step(f"{s}: a call on 14.351, outside the band") as st:
                        try:
                            res["oob"] = _refusal(o, S, s, call, "outside the band", f"ardop:///{call}?freq={F_OOB // 1000}",
                                                  r"^Winlink: no TX, " + re.escape(mhz(F_OOB)) + " MHz: ")
                        finally:
                            bench.ensure(S, {"freq": WL_DIAL, "mode": USB_D})
                        st.confirm(str(res["oob"]))
                    with o.step(f"{s}: LOCK on, Pat's QSY from 14.100: 'the frequency is locked (LOCK)'") as st:
                        bench.ensure(S, {"freq": 14100000})
                        _set_wait(S, "lock", 1)
                        try:
                            res["lock"] = _refusal(o, S, s, call, "LOCK", url, r"^Winlink: no QSY to "
                                                   + re.escape(mhz(WL_DIAL)) + r" MHz, the frequency is locked")
                        finally:
                            _set_wait(S, "lock", 0)
                            bench.ensure(S, {"freq": WL_DIAL})
                        st.confirm(str(res["lock"]))
                    with o.step(f"{s}: Pat's QSY to 1 kHz: 'not a frequency the radio can tune'") as st:
                        res["untunable"] = _refusal(o, S, s, call, "1 kHz", f"ardop:///{call}?freq=1",
                                                    r"^Winlink: no QSY to .*not a frequency the radio can tune")
                        bench.ensure(S, {"freq": WL_DIAL, "mode": USB_D})
                        st.confirm(str(res["untunable"]))
        return True, f"{s}'s Winlink refused each with its reason, Pat's log told: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for k in ("split", "lock"):
            try:
                if int(S.state.get(k) or 0):
                    S.send(f"set {k} 0")
            except (ValueError, OSError):
                pass
        oc.home(o, S)


# ---- nets-winlink-swr-hold ----

WL_DIAL40 = 7105000


def t_wl_swr_hold(o, n):
    """A real SWR trip in a Winlink transmission on n (the owner's mismatched load in place of the pad, 0.1 W): Pat
    calls over ARDOP, the SWR protection stops the key; 'Winlink: no TX on 20m for 5 minutes'; the page's SWR hold row
    'N min left on 20m' in red and counting down (two reads a minute apart), Pat's log saying until when; another call
    on 20 m: refused 'high SWR on 20m, the hold ends in N min', nothing keyed; the owner's pad back, a call on 40 m
    (7.105) keys at once (one frame, then cancelled)"""
    _hands("a mismatched load swapped in for the pad on the radio Winlink keys, then the pad back")
    _mods()
    import orch_cov_w_cwtx as cw
    R = o.r[n]
    l = _other(n)
    res = {}
    try:
        H.test_calls(o)
        call = H.TEST_CALLS[l]
        oc.ensure_alike(o, WL_DIAL, USB_D)
        oc.classic(R)
        with oc.winlink_on(o, "ardop"):
            _wl_ready(R, "ARDOP")
            with o.step(f"{n}: the owner's mismatched load in place of its pad") as st:
                cw._owner_done(o, R, f"PUT THE MISMATCHED LOAD ON THE {n.upper()}'S ANTENNA JACK IN PLACE OF ITS PAD")
                st.confirm("done (the owner's VOL click)")
            with oc.session(o, f"winlink-swr-hold {n}", [n], WL_DIAL) as watch:
                oc.role(o, n)
                with o.step(f"{n}: Pat calls; the SWR protection stops it; the hold said, on the page") as st:
                    t0 = time.time()
                    ps = oc.PatSession(R, f"ardop:///{call}?freq={WL_DIAL // 1000}")
                    try:
                        said = oa.wait_msg(R, t0, r"^Winlink: no TX on 20m for 5 minutes", 90)
                    finally:
                        ps.close()
                    time.sleep(3.0)
                    rad = (_wl(R).get("radio") or {})
                    c = _card(R, ("#r-swr", "#r-swr-n"))
                    if not rad.get("swr_hold") or rad.get("swr_hold_where") != "on 20m" or not \
                            re.match(r"\d+ min left on 20m", _t(c, "#r-swr")) or not _is_red(c, "#r-swr-n"):
                        raise Refused(f"{n}: after the trip: radio {rad.get('swr_hold')} {rad.get('swr_hold_where')}, "
                                      f"row {_t(c, '#r-swr')!r}")
                    log = oa.ssh(R, f"grep 'GoldCorpHF: ' {WL_RUN}/pat-own.log | tail -n 5; true")
                    if not re.search(r"SWR|hold", log):
                        raise Refused(f"{n}: Pat's log without the hold ({log[-200:]!r})")
                    h1 = rad["swr_hold"]
                    res["trip"] = {"said": said, "row": _t(c, "#r-swr"), "left_s": h1}
                    st.confirm(str(res["trip"]))
                with o.step(f"{n}: another call on 20 m refused for the hold, nothing keyed; the row counts down") as st:
                    t1 = time.time()
                    ps = oc.PatSession(R, f"ardop:///{call}?freq={WL_DIAL // 1000}")
                    try:
                        said = oa.wait_msg(R, t1, r"high SWR on 20m, the hold ends in \d+ min", 60)
                    finally:
                        ps.close()
                    if oc.tx_spans(R, t1):
                        raise Refused(f"{n} keyed on 20 m during the hold")
                    time.sleep(max(0.0, 60 - (time.time() - t1)))
                    h2 = (_wl(R).get("radio") or {}).get("swr_hold") or 0
                    if not 0 < h2 < res["trip"]["left_s"] - 45:
                        raise Refused(f"{n}: the hold {res['trip']['left_s']} s then {h2} s: not counting down")
                    res["held"] = {"said": said, "left_s": h2}
                    st.confirm(str(res["held"]))
            with o.step(f"{n}: the owner's pad back") as st:
                cw._owner_done(o, R, f"PUT THE {n.upper()}'S PAD BACK ON ITS ANTENNA JACK")
                st.confirm("done")
            oc.ensure_alike(o, WL_DIAL40, USB_D)
            with oc.session(o, f"winlink-swr-hold 40m {n}", [n], WL_DIAL40) as watch:
                oc.role(o, n)
                with o.step(f"{n}: a call on 40 m keys at once") as st:
                    t2 = time.time()
                    ps = oc.PatSession(R, f"ardop:///{call}?freq={WL_DIAL40 // 1000}")
                    try:
                        R.wait("keyed on 40 m", lambda: R.tx or watch.why or not ps.alive(), 60)
                    finally:
                        ps.close()
                    if not oc.tx_spans(R, t2):
                        raise Refused(f"{n}: no key on 40 m ({ps.result()['log'][-3:]})")
                    res["other_band"] = "keyed on 40 m"
                    st.confirm(res["other_band"])
        return True, f"the SWR hold on {n}: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oc.home(o, R)


# ---- XARA: the filter rows, CW ID, speed ----

XARA_SPANS = {500: "1240-1760", 2300: "350-2650", 2750: "120-2880"}


def t_wl_xara_speed(o):
    """XARA chosen on each radio (its test call, Winlink on): the VARA HF licence box off: /run/winlink/xara.conf
    without 'registered', XARA ready again, the Modem row 'Ready' (', VARA's free speed levels' once XARA has said it,
    after Pat's MYCALL, which comes with a call); ticked: 'registered' in it (', full speed (VARA HF licence
    ticked)'); a speed said must be the box's; the box put back as found"""
    _mods()
    res, found = {}, {}
    try:
        H.test_calls(o)
        with oc.winlink_on(o, "xara"):
            for n, r in _both(o):
                out = res.setdefault(n, {})
                found[n] = _wl(r, timeout=30).get("vara_licence")
                with o.step(f"{n}: the licence box off, then on: the Modem row's speed, xara.conf") as st:
                    for tick, word, speed in ((False, "VARA's free speed levels", "free"),
                                              (True, "full speed (VARA HF licence ticked)", "full")):
                        _wl(r, {"vara_licence": tick}, timeout=120)
                        # XARA says its speed (REGISTERED) only after Pat's MYCALL, which Pat sends when it dials
                        # (x6100-winlink, winlink_test: no speed before it): idle, the row is 'Ready' and xara.conf
                        # carries the box; a speed said already must be the box's (12-04: 90 s idle, none said)
                        conf_ok = (lambda: (lambda c: c if (re.search(r"^\s*registered", c, re.M | re.I) is not None)
                                            == tick else None)(oa.ssh(r, f"cat {WL_RUN}/xara.conf 2>/dev/null; true")))
                        _wait(f"{n}: xara.conf with the box {tick}", conf_ok, 60, every=2.0)
                        d = _wait(f"{n}: XARA ready again", lambda: (lambda d: d if d.get("modem") == "ready" else None)(
                            _wl(r, timeout=20)), 90, every=3.0)
                        c = _card(r, ("#c-modem",))
                        row = _t(c, "#c-modem")
                        out[speed] = {"row": row, "registered": tick, "said": d.get("speed")}
                        if row not in ("Ready", f"Ready, {word}") or d.get("speed") not in (None, speed):
                            raise Refused(f"{n}: licence {tick}: {out[speed]}")
                    st.confirm(str(out))
        return True, f"XARA's speed by the licence box on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, v in found.items():
            try:
                _wl(o.r[n], {"vara_licence": bool(v)}, timeout=120)
            except Refused as e:
                o.st.ev(f"{n}: the VARA HF licence box NOT put back ({e})", "bad")
        oa.home_both(o)


def _wav_from(path, start_s):
    """A copy of the WAV at path from start_s seconds on (beside it, '_from<ms>' in its name): its path, None if the
    file is missing or shorter"""
    import wave
    if not path or not os.path.exists(path) or start_s is None:
        return None
    dst = f"{path[:-4]}_from{int(max(0.0, start_s) * 1000)}.wav"
    with wave.open(path, "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        k = int(max(0.0, start_s) * sr)
        if k >= n:
            return None
        w.setpos(k)
        data = w.readframes(n - k)
    with wave.open(dst, "wb") as o_:
        o_.setnchannels(ch)
        o_.setsampwidth(sw)
        o_.setframerate(sr)
        o_.writeframes(data)
    return dst


def t_wl_xara_id(o, s, l):
    """XARA on both (Winlink on, test calls): s's Filter row for each XARA bandwidth names XARA's carriers ('XARA's
    1240-1760 Hz at 500 Hz', 350-2650 at 2300, 120-2880 at 2750); then s calls l over VARA HF on 14.105 (0.1 W) and
    the call is cancelled while it goes: s keys a few seconds more, its CW ID, which l (in CW 1.5 kHz above, declared)
    decodes as s's call without its SSID; l's xara.log shows the call; l never keys (it answers no call). Not here:
    the 30 s key limit (XARA's keys are seconds long, and the Watch stops any key at 16 s)"""
    _mods()
    S, L = o.r[s], o.r[l]
    res, xbw = {}, None
    t0 = t_l = None
    try:
        H.test_calls(o)
        call = H.TEST_CALLS[l]
        own = H.TEST_CALLS[s]
        # slow AGC on both from the X6100 (oc.CW_OVER_AGC): its ID's key-up came 5-15 dB under the marks at the
        # X6200's key tone under auto AGC, which lifts it between elements, and neither the live decoder nor any replay
        # band read the call (four LOOKs, 12-05 23:32: a 645-755 Hz replay 'E EIE CHT'); the X6200's ID reads at auto
        oc.ensure_alike(o, WL_DIAL, USB_D, **({"agc": oc.CW_OVER_AGC[s]} if s in oc.CW_OVER_AGC else {}))
        oc.classic(S)
        with oc.winlink_on(o, "xara"):
            xbw = _wl(S, timeout=30).get("xara_bandwidth")
            with o.step(f"{s}: the Filter row for each XARA bandwidth") as st:
                rows = {}
                for bw, span in XARA_SPANS.items():
                    _wl(S, {"xara_bandwidth": bw}, timeout=120)
                    _wl_ready(S, "XARA", 90)
                    c = _wait(f"{s}: the Filter row at {bw}", lambda: (lambda c: c if f"XARA's {span} Hz at {bw} Hz"
                                                                        in _t(c, "#r-filter-n") else None)(
                        _card(S, ("#r-filter-n",))), 20, every=2.0)
                    rows[bw] = _t(c, "#r-filter-n")
                _wl(S, {"xara_bandwidth": 2300}, timeout=120)
                _wl_ready(S, "XARA", 90)
                res["filters"] = rows
                st.confirm(str(rows))
            n0 = int(oa.ssh(L, f"wc -c < {WL_RUN}/xara.log 2>/dev/null || echo 0").strip() or 0)
            cw0 = len(L.cw)
            with bench.apart({"freq": XARA_ID_HZ, "mode": (USB_D, 4), "filter": bench.STEPPED},
                             f"nets-winlink-xara-id: {l} in CW {XARA_ID_HZ} Hz above, on XARA's CW ID tone"):
                # l moves to the ID's tone only once s's call is on the air: the X6200's XARA waited "for clear
                # channel" with the X6100 already in CW 1.5 kHz up, twice on 12-05, and called at once with it on the
                # dial (the mismatch tests)
                rec = None
                try:
                    from tones import TciRx
                    rec = TciRx(L.host)     # what l heard, for cw_replay (12-05: the live decoder read 'E I EIEEIY')
                except (Refused, OSError) as e:
                    o.st.ev(f"{l}: its audio not recorded for the ID ({e})", "info")
                try:
                    with oc.session(o, f"winlink-xara-id {s}", [s], WL_DIAL) as watch:
                        oc.role(o, s)
                        with o.step(f"{s} calls {l} over VARA HF, the call cancelled while on the air: keyed a few s "
                                    f"more, its CW ID") as st:
                            t0 = time.time()
                            ps = oc.PatSession(S, f"varahf:///{call}?freq={WL_DIAL // 1000}")
                            try:
                                try:
                                    S.wait("its call on the air", lambda: S.tx or watch.why or not ps.alive(), 60)
                                except Refused:
                                    pass
                                if not S.tx:
                                    # Pat's and XARA's own words, read while Winlink runs (its logs go when it stops):
                                    # the X6200's call never keyed once, 12-05 16:09, after five XARA restarts for the
                                    # Filter rows, with nothing asked of the GUI and nothing kept to say why
                                    logs = oa.ssh(S, f"tail -n 6 {WL_RUN}/pat.log 2>/dev/null; echo ' | xara:'; "
                                                     f"tail -n 6 {WL_RUN}/xara.log 2>/dev/null; echo ' | busy:'; "
                                                     f"grep -a -i busy {WL_RUN}/xara.log 2>/dev/null | tail -n 6; true")
                                    raise Refused(f"{s}: no call keyed in 60 s (Pat alive {ps.alive()}, its words "
                                                  f"{ps.result()['log'][-3:]}; logs: {' '.join(logs.split())[-500:]})")
                                bench.ensure(L, dict({"freq": WL_DIAL + XARA_ID_HZ, "mode": 4},
                                                     **({"agc": oc.CW_OVER_AGC[s]} if s in oc.CW_OVER_AGC else {})))
                                t_l = time.time()       # l in CW from here: its recording's CW part
                                time.sleep(0.5)
                                t_c = time.time()
                            finally:
                                ps.close()
                            time.sleep(10.0)
                            spans = oc.tx_spans(S, t0)
                            after = [(a, b) for a, b in spans if (b or time.time()) > t_c + 0.5]
                            res["cancel"] = {"spans": len(spans), "keyed_after_s": round(max(
                                ((b or time.time()) - t_c for a, b in after), default=0), 1)}
                            if not after:
                                raise Refused(f"{s}: nothing keyed after the cancel (no CW ID): {res['cancel']}")
                            st.confirm(str(res["cancel"]))
                    heard = " ".join(L.cw[cw0:].split()).upper()
                    if rec is not None:
                        x, _ = rec.audio(t0, time.time())
                        res["wav"] = os.path.basename(H.save_wav(o, x, f"cw_xara_id_{s}_to_{l}_"
                                                                       f"{time.strftime('%H%M%S')}.wav") or "")
                finally:
                    if rec is not None:
                        rec.close()
                    bench.ensure(L, {"freq": WL_DIAL, "mode": USB_D})     # within the apart, also on a failure
            n1 = int(oa.ssh(L, f"wc -c < {WL_RUN}/xara.log 2>/dev/null || echo 0").strip() or 0)
            res.update(cw=heard[-60:], l_log_grew=n1 > n0, l_keyed=len(oc.tx_spans(L, t0)))
            if res["l_keyed"]:
                return False, f"{l} KEYED for {s}'s call: {res}", res
            if not res["l_log_grew"]:
                return False, f"{l}'s xara.log did not grow with {s}'s call: {res}", res
            bare = oa.squash(own.split("-")[0])
            if bare not in oa.squash(heard):
                # the live decoder came to the ID at the bench's 20 WPM, and XARA keys ~33 in a 3 s burst after its
                # data: judged by the same decoder fresh on l's recording (12-05: live 'IIS EIE', replay 'EN Q1TST')
                # XARA's data carriers go on beside the ID: narrower bands round l's key tone, as an operator narrows
                # the filter (12-05: 300-1100 Hz read 'EII<ERR>...', 650-760 'I IE Q1TST' and 'I Q2TST')
                wav = os.path.join(o.st.run_dir, res.get("wav") or "")
                try:
                    pitch = int(bench.cfg_get(L, "key_tone", 4.0) or 700)
                except (Refused, ValueError, TypeError):
                    pitch = 700
                reads = {}
                rt, rw = None, None
                # the recording from l's retune to CW first: XARA's data before it (USB-D, 120-2880 Hz) took the
                # decoder's level and speed, and the whole recording read 'E EE AWT' where its part from the retune
                # read 'Q1TST' (12-05, cut 0.3 s either side alike; 0.7 s early not)
                srcs = [(f"cw+{d:g}", _wav_from(wav, t_l - t0 + d)) for d in (0.0, -0.3, 0.3)
                        if t_l is not None and t0 is not None] + [("whole", wav)]
                for tag, src in srcs:
                    for lo, hi in ((300, 1100), (pitch - 200, pitch + 200), (pitch - 55, pitch + 55)):
                        rt, rw = oc.replay_text(src, lo, hi)
                        reads[f"{tag} {lo}-{hi}"] = rt
                        if rt and bare in oa.squash(rt):
                            break
                    if rt and bare in oa.squash(rt):
                        break
                res.update(replay=rt, replay_wpm=rw, replays=reads)
                if not rt or bare not in oa.squash(rt):
                    return None, f"{s} keyed after the cancel, but {l}'s decoder read {heard[-60:]!r}, its recording " \
                                 f"{rt!r}, not {own} (the CW ID's tone assumed at {XARA_ID_HZ} Hz): {res}", res
                return True, (f"XARA on {s}: filter rows {res['filters']}; cancelled call, its CW ID {own} read by "
                              f"the radio's decoder from {l}'s recording ({rt!r} at {rw} WPM; the live one, at the "
                              f"bench's 20 WPM before, read {heard[-40:]!r}); {l} silent: {res}"), res
        return True, f"XARA on {s}: filter rows {res['filters']}; cancelled call, its CW ID {own} decoded by {l}, " \
                     f"{l} silent: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if xbw:
            try:
                _wl(S, {"xara_bandwidth": int(xbw)}, timeout=120)
            except (Refused, ValueError):
                pass
        oc.home(o, S)


# ---- Zello and SVXConnect ----

def _label_now(r, pattern, names):
    k = oa._to_label(r, pattern, names)
    return oa._label(r, k)


def _app_open(r, app):
    if not oa.win(r).startswith(app["win"]):
        r.take_control()
        r.send(f"open {app['action']}")
        r.wait(app["win"], lambda: oa.win(r).startswith(app["win"]), 10)
        bench.settled(r, still=1.0, timeout=5.0)


def _labels(o, app, settle=1.5):
    """Each radio's two link buttons (its app open): {name: (to RF, RF to the net)}"""
    time.sleep(settle)
    out = {}
    for n, r in o.r.items():
        names = (app["win"],)
        out[n] = (_label_now(r, app["rf_btn"], names), _label_now(r, app["net_btn"], names))
    return out


def t_links_bands(o):
    """Zello's and SVXConnect's link buttons on both radios with no session (no account or nothing connected; SQL
    10): Zello>RF / SVX>RF on 27.185 AM 'No ham band'; RF>Zello / RF>SVX on 9.650 AM 'No ham band'; TX outside ham
    bands on (put back off): RF>net 'Outside bands', the link to RF still 'No ham band' (it keys only in the bands);
    split: RX on 14.200 with TX (VFO B) on 9.650: to RF 'No ham band', RF>net 'On'; RX on 9.650 with TX on 14.200: to
    RF 'On' (the X6200 'No ham band': its base keys the dial in split), RF>net 'No ham band'. Nothing keyed throughout. Every link, the split and VFO B put back"""
    _mods()
    res = {}
    t0 = time.time()
    kept, kept_bc = {}, {}                  # VFO B as found on 20 m and on 9.650's band
    try:
        if any(str(oa.cfg(r, "tx_outside_bands")) != "0" for r in o.r.values()):
            raise Refused("TX outside ham bands is on (the owner's): the words are judged from off")
        for app in (wi.ZELLO, wi.SVX):
            run = {n: wi._procs(r, app["proc"]) for n, r in o.r.items()}
            if any(run.values()):
                raise Refused(f"a {app['net']} session runs ({run}): the band words are read with none")
        wi._links_off(o)
        o.both({"sql": 10})
        for app in (wi.ZELLO, wi.SVX):
            key = app["key"]
            out = res.setdefault(key, {})
            with o.step(f"{app['win']}: CB and broadcast words, TX outside on, split's two ways") as st:
                for r in o.r.values():
                    _app_open(r, app)
                try:
                    o.both({"freq": F_CB, "mode": AM})
                    for r in o.r.values():
                        bench.cfg_set(r, app["to_rf"], 1)
                    out["cb"] = _labels(o, app)
                    for r in o.r.values():
                        bench.cfg_set(r, app["to_rf"], 0)
                        bench.cfg_set(r, app["to_net"], 1)
                    o.both({"freq": F_BC, "mode": AM})
                    out["bc"] = _labels(o, app)
                    with contextlib.ExitStack() as es:
                        for r in o.r.values():
                            es.enter_context(oa.cfg_kept(r, {"tx_outside_bands": 1}))
                            bench.cfg_set(r, app["to_rf"], 1)
                        out["outside_on"] = _labels(o, app)
                        for r in o.r.values():
                            bench.cfg_set(r, app["to_rf"], 0)
                    with bench.apart({"split": bench.STEPPED, "vfo": bench.STEPPED, "freq": bench.STEPPED,
                                      "mode": bench.STEPPED}, f"nets-links-bands: split with VFO B elsewhere on both, "
                                                              f"{app['win']}'s words judged"):
                        for (rx, rx_m, tx, tx_m), tag in (((14200000, USB, F_BC, AM), "split_tx_out"),
                                                          ((F_BC, AM, 14200000, USB), "split_rx_out")):
                            for n, r in o.r.items():
                                # A first: VFO B is the band's own (cfg_band_vfob_freq), so A moved to 9.650 after B
                                # was set brought 9.650's band's B with it (12-04: the X6200's out of the bands)
                                if (int(r.state.get("freq", 0)), int(r.state.get("mode", 0))) != (rx, rx_m):
                                    bench.ensure(r, {"freq": rx, "mode": rx_m})
                                was = _set_b(r, tx, tx_m)
                                (kept if rx == 14200000 else kept_bc).setdefault(n, was)
                                _set_wait(r, "split", 1)
                                bench.cfg_set(r, app["to_rf"], 1)
                                bench.cfg_set(r, app["to_net"], 1)
                            out[tag] = _labels(o, app)
                            for n, r in o.r.items():
                                bench.cfg_set(r, app["to_rf"], 0)
                                _set_wait(r, "split", 0)
                                if tag == "split_tx_out":
                                    _set_b(r, 14200000, USB)
                finally:
                    wi._links_off(o)
                    for n, r in o.r.items():
                        if int(r.state.get("split") or 0):
                            _set_wait(r, "split", 0)
                    o.both({"freq": 14200000, "mode": USB})
                    oa.close_both(o)
                rf, net = app["rf_btn"].lstrip("^"), app["net_btn"].lstrip("^")
                want = {"cb": (0, "No ham band"), "bc": (1, "No ham band"), "outside_on": (1, "Outside bands"),
                        "split_tx_out": (0, "No ham band"), "split_rx_out": (1, "No ham band")}
                bad = {}
                for tag, (i, word) in want.items():
                    for n, pair in out[tag].items():
                        if word not in pair[i]:
                            bad[f"{n} {tag}"] = pair
                for n in o.r:
                    if "No ham band" not in out["outside_on"][n][0]:
                        bad[f"{n} outside_on {rf}"] = out["outside_on"][n]
                    # the link keys as a voice message (radio_set_modem): the X6200's base keys the dial in split
                    # whatever VFO B says (radio.c split_keys_dial), so on 9.650 with B on 14.200 its link to RF
                    # stays off: 'No ham band' (12-04); the X6100 sends on B: 'On'
                    to_rf = "No ham band" if n == H.B else "On"
                    if not out["split_tx_out"][n][1].endswith("On") or not out["split_rx_out"][n][0].endswith(to_rf):
                        bad[f"{n} split {rf}/{net}"] = (out["split_tx_out"][n], out["split_rx_out"][n])
                if bad:
                    raise Refused(f"{app['win']}: {bad}")
                st.confirm(str(out))
        keyed = {n: len(oc.tx_spans(r, t0)) for n, r in o.r.items()}
        if any(keyed.values()):
            return False, f"keyed during the band words: {keyed}", res
        return True, f"the links' band words on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        wi._links_off(o)
        if kept_bc:
            with bench.apart({"vfo": bench.STEPPED, "freq": bench.STEPPED, "mode": bench.STEPPED},
                             "nets-links-bands: VFO B put back on 9.650's band, one radio at a time"):
                for n, was in kept_bc.items():
                    try:
                        bench.ensure(o.r[n], {"freq": F_BC, "mode": AM})
                        _set_b(o.r[n], *was)
                        bench.ensure(o.r[n], {"freq": 14200000, "mode": USB})
                    except Refused:
                        pass
        for n, was in kept.items():
            try:
                _set_b(o.r[n], *was)
            except Refused:
                pass
        try:
            o.both({"sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- nets-ptt-held ----

def _ptt_held_open(o, n, app):
    """n (classic, 14.200 USB, 0.1 W): the PTT held with the app closed keys the radio; the app opened while it is held:
    still the radio's (on the air); let go, then the PTT with the app open keys nothing; closed: the PTT keys again"""
    r = o.r[n]
    out = {}
    o.changing += 1
    try:
        oc.classic(r)
        bench.ensure(r, {"freq": 14200000, "mode": USB})
        r.send(f"set pwr {int(round(H.W * 10))}")
    finally:
        o.changing -= 1
    with oc.session(o, f"{app['win']} PTT held {n}", [n], 14200000) as watch:
        oc.role(o, n)
        hold = o.hold()
        t0 = time.time()
        r.send(f"key PTT 1 {hold}")
        r.wait("on the air by the PTT", lambda: r.tx or watch.why, 4)
        r.send(f"open {app['action']}")
        end = time.time() + 6
        opened = False
        while time.time() < end:
            r.send(f"key PTT 1 {hold}")
            opened = opened or oa.win(r).startswith(app["win"])
            if not r.tx:
                break
            time.sleep(0.8)
        out["held_through_open"] = bool(r.tx) and opened
        r.send("key PTT 0")
        r.wait("off the air", lambda: not r.tx, 4)
        if not out["held_through_open"]:
            raise Refused(f"{n}: the PTT held as {app['win']} opened: on the air {r.tx}, the app open {opened}")
        r.wait(f"{app['win']} open", lambda: oa.win(r).startswith(app["win"]), 6)
        t1 = time.time()
        hold = o.hold()
        r.send(f"key PTT 1 {hold}")
        time.sleep(1.0)
        r.send(f"key PTT 1 {hold}")
        time.sleep(1.0)
        r.send("key PTT 0")
        time.sleep(0.8)
        out["in_app"] = len(oc.tx_spans(r, t1))
        if out["in_app"]:
            raise Refused(f"{n}: the PTT keyed the radio with {app['win']} open")
        o.changing += 1
        try:
            r.send("close")
            r.wait(f"{app['win']} closed", lambda: not oa.win(r).startswith(app["win"]), 6)
            bench.ensure(r, {"freq": 14200000, "mode": USB})
        finally:
            o.changing -= 1
        t2 = time.time()
        hold = o.hold()
        r.send(f"key PTT 1 {hold}")
        r.wait("on the air again", lambda: r.tx or watch.why, 4)
        time.sleep(0.8)
        r.send("key PTT 0")
        r.wait("off the air", lambda: not r.tx, 4)
        w = [x[1] for x in oc.t_frames(r, t2)]
        out["closed_w"] = max(w) if w else None
        out["first_s"] = round(t1 - t0, 1)
    return out


def t_ptt_held(o):
    """Zello's and SVXConnect's PTT on each radio in turn (classic screen, 14.200 USB, 0.1 W into the cable): a PTT
    held when the app opens stays the radio's (on the air through the opening); with the app open the PTT keys
    nothing; closed, it keys the radio again. SVXConnect's Talk via steps Hand mic / Bluetooth with svx_talk_bt and
    back"""
    _mods()
    res = {}
    try:
        H.test_calls(o)
        wi._links_off(o)
        oa.align(o, 14200000, USB)
        for app in (wi.ZELLO, wi.SVX):
            for n in (H.A, H.B):
                with o.step(f"{n}: {app['win']}: the held PTT stays the radio's, the app's PTT keys nothing, closed "
                            f"it keys") as st:
                    res[f"{app['key']} {n}"] = _ptt_held_open(o, n, app)
                    st.confirm(str(res[f"{app['key']} {n}"]))
                oa.home_both(o)
        with o.step("SVXConnect's Talk via: svx_talk_bt follows, back as found") as st:
            oa.open_both(o, 206, "SVXConnect")

            def via(n, r):
                k = oa._to_label(r, r"^Talk via", SVX_NAMES)
                was = (oa._label(r, k), oa.cfg(r, "svx_talk_bt"))
                oa.press(r, k, SVX_NAMES, rest=0.8)
                bt = (oa._label(r, k), oa.cfg(r, "svx_talk_bt"))
                oa.press(r, k, SVX_NAMES, rest=0.8)
                back = (oa._label(r, k), oa.cfg(r, "svx_talk_bt"))
                if str(was[1]) == str(bt[1]) or back != was:
                    raise Refused(f"{n}: Talk via {was} -> {bt} -> {back}")
                return {"was": was, "then": bt}
            res["via"] = oa.each(o, via)
            st.confirm(str(res["via"]))
        return True, f"the PTT held through the apps' opening, theirs while open, the radio's again closed: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        wi._links_off(o)
        oa.home_both(o)


# ---- nets-zello-session (the owner's account) ----

def _helper_conns(r, app):
    """The helper's established TCP connections (busybox netstat -tnp)"""
    out = oa.ssh(r, "netstat -tnp 2>/dev/null | grep ESTABLISHED; true")
    pids = [x.split()[0] for x in wi._procs(r, app["proc"])]
    return [x for x in out.splitlines() if any(f" {p}/" in x for p in pids)]


def t_zello_session(o):
    """Zello with the owner's account and test channel (asked on the banner when not saved): on a channel the helper
    holds a connection (netstat) and zello.txt says 'logged on'; ESC with no link: the connection closed, 'end: the app
    closed'; the helper killed while connected: started again at once and logged on; no secret in the log. The squelch:
    SQL 0 refuses Zello>RF; the link on (SQL 10) then SQL 0: the main screen's badge '(no SQL)'. Off the bands with a
    session: on 27.185 'Z>RF(no ham band)' and a message from the owner's phone there: 'Link: amateur bands only',
    never keyed; RF>Zello on 9.650 'RF>Z(no ham band)' and, with the receiver open there (SQL 1), 'Link: amateur bands
    only, nothing to Zello', nothing in zello.txt; TX outside ham bands on (SQL 100, nothing heard): 'RF>Zello: outside
    the amateur bands, check your licence' and 'RF>Z(outside bands)'. A refused account (a bench user name, /mnt/zello
    kept and put back): said once, not tried again. Not here: the 1, 2, 4..30 s waits (a network that fails for the
    helper alone)"""
    _net("Zello's channel API with the owner's account (and one refused login with a bench user name)")
    _hands("a Zello account and test channel saved on both radios, the owner's phone on that channel")
    _mods()
    res = {}
    Z = wi.ZELLO
    try:
        if any(str(oa.cfg(r, "tx_outside_bands")) != "0" for r in o.r.values()):
            raise Refused("TX outside ham bands is on (the owner's): the off-band checks start from off")
        wi._links_off(o)
        ch = {n: wi._zello_ready(o, n, r) for n, r in o.r.items()}
        with wi.kept_each(o, Z["log"], home=True):
            with o.step("on the channel: a connection, 'logged on'; ESC: closed, 'end: the app closed'; the helper "
                        "killed: back at once") as s:
                def life(n, r):
                    l0 = wi._lines(r, Z["log"])
                    wi._connect(o, n, r, Z)
                    conns = _wait(f"{n}: the helper's connection", lambda: _helper_conns(r, Z), 15)
                    pid0 = [x.split()[0] for x in wi._procs(r, Z["proc"])]
                    oa.ssh(r, f"kill -9 {' '.join(pid0)}; true")
                    t_k = time.time()
                    _wait(f"{n}: the helper again", lambda: [x.split()[0] for x in wi._procs(r, Z["proc"])] not in
                          ([], pid0), 15, every=0.5)
                    back_s = round(time.time() - t_k, 1)
                    _wait(f"{n}: logged on again", lambda: wi._tail(r, Z["log"], l0).count("logged on") >= 2, 30)
                    l1 = wi._lines(r, Z["log"])
                    r.send("close")
                    time.sleep(3)
                    new = wi._tail(r, Z["log"], l1)
                    if _helper_conns(r, Z) or wi._procs(r, Z["proc"]) or "end: the app closed" not in new:
                        raise Refused(f"{n}: after ESC: connections {_helper_conns(r, Z)}, log {new.strip()[-120:]!r}")
                    sec = oa.ssh(r, f"grep -cE '{wi.SECRET_RX}' {Z['log']} 2>/dev/null; true").strip()
                    if sec not in ("", "0"):
                        raise Refused(f"{n}: {sec} lines of zello.txt look like a secret")
                    return {"conns": len(conns), "back_s": back_s}
                res["life"] = oa.each(o, life, wait=150)
                s.confirm(str(res["life"]))
            with o.step("the squelch: SQL 0 refuses Zello>RF; on at SQL 10, then SQL 0: '(no SQL)' on the main "
                        "screen") as s:
                o.both({"freq": 14200000, "mode": USB, "sql": 0})

                def sql(n, r):
                    wi._connect(o, n, r, Z)
                    k = oa._to_label(r, Z["rf_btn"], ZELLO_NAMES)
                    t0 = time.time()
                    oa.press(r, k, ZELLO_NAMES, rest=0.8)
                    said = oa.wait_msg(r, t0, r"set the squelch", 4)
                    if str(oa.cfg(r, "zello_to_rf")) != "0":
                        raise Refused(f"{n}: Zello>RF on at SQL 0")
                    return said
                res["sql0"] = oa.each(o, sql, wait=60)
                o.both({"sql": 10, "freq": F_CB, "mode": AM})       # on CB the link keys nothing whatever comes
                for r in o.r.values():
                    bench.cfg_set(r, "zello_to_rf", 1)
                    r.send("close")
                o.both({"sql": 0})
                tags = {n: wi._classic_tag(o, r, "zello no sql", ["Z>RF", "no SQL"]) for n, r in o.r.items()}
                for r in o.r.values():
                    bench.cfg_set(r, "zello_to_rf", 0)
                if not all(ok for ok, _ in tags.values()):
                    raise Refused(f"no '(no SQL)' badge: { {n: ' '.join(t.split())[:80] for n, (ok, t) in tags.items()} }")
                o.both({"sql": 10, "freq": 14200000, "mode": USB})
                s.confirm(f"{res['sql0']}; badge (no SQL)")
            with o.step("27.185 AM with Zello>RF: 'Z>RF(no ham band)'; a phone message there: 'Link: amateur bands "
                        "only', never keyed") as s:
                t0 = time.time()
                o.both({"freq": F_CB, "mode": AM})
                try:
                    for n, r in o.r.items():
                        wi._connect(o, n, r, Z)
                        bench.cfg_set(r, "zello_to_rf", 1)
                        r.send("close")
                    tags = {n: wi._classic_tag(o, r, "zello cb", ["Z>RF", "no ham band"])[0] for n, r in o.r.items()}
                    text = f"SEND A ZELLO MESSAGE ON {ch[H.A].upper()} NOW (5 S)"
                    wi._banner(o, text)
                    said = oa.each(o, lambda n, r: oa.wait_msg(r, t0, r"Link: amateur bands only", 240), wait=260)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "zello_to_rf", 0)
                    keyed = {n: len(oc.tx_spans(r, t0)) for n, r in o.r.items()}
                    o.both({"freq": F_BC, "mode": AM})
                if any(keyed.values()) or not all(tags.values()):
                    raise Refused(f"on CB: badges {tags}, keyed {keyed}")
                res["cb"] = said
                s.confirm(str(said))
            with o.step("9.650 AM with RF>Zello: 'RF>Z(no ham band)', the receiver open: 'nothing to Zello'; TX "
                        "outside on: the licence warning, '(outside bands)'") as s:
                l0 = {n: wi._lines(r, Z["log"]) for n, r in o.r.items()}
                try:
                    o.both({"sql": 1})
                    t0 = time.time()
                    for n, r in o.r.items():
                        wi._connect(o, n, r, Z)
                        bench.cfg_set(r, "zello_to_zello", 1)
                        r.send("close")
                    tags = {n: wi._classic_tag(o, r, "zello bc", ["RF>Z", "no ham band"])[0] for n, r in o.r.items()}
                    nothing = oa.each(o, lambda n, r: oa.wait_msg(r, t0, r"Link: amateur bands only, nothing to Zello",
                                                                 30), wait=50)
                    o.both({"sql": 100, "freq": F_QUIET, "mode": AM})     # a quiet frequency off the bands
                    with contextlib.ExitStack() as es:
                        t1 = time.time()
                        for r in o.r.values():
                            bench.cfg_set(r, "zello_to_zello", 0)
                            es.enter_context(oa.cfg_kept(r, {"tx_outside_bands": 1}))
                            bench.cfg_set(r, "zello_to_zello", 1)
                        warn = oa.each(o, lambda n, r: oa.wait_msg(r, t1, r"RF>Zello: outside the amateur bands, check "
                                                                         r"your licence", 10), wait=30)
                        out_tags = {n: wi._classic_tag(o, r, "zello outside", ["RF>Z", "outside bands"])[0]
                                    for n, r in o.r.items()}
                        for r in o.r.values():
                            bench.cfg_set(r, "zello_to_zello", 0)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "zello_to_zello", 0)
                    o.both({"sql": 10, "freq": 14200000, "mode": USB})
                sent = {n: "talking" in wi._tail(r, Z["log"], l0[n]) for n, r in o.r.items()}
                if not all(tags.values()) or not all(out_tags.values()) or any(sent.values()):
                    raise Refused(f"off the bands: badges {tags} {out_tags}, sent {sent}")
                res["bc"] = {"nothing": nothing, "warning": warn}
                s.confirm(str(res["bc"]))
            with o.step("a refused account (a bench user name): said once, not tried again") as s:
                with wi.dir_kept(o, "/mnt/zello"):
                    def refused(n, r):
                        wi._web(r, "/api/zello", "POST", {"user": "q1tstbench", "password": "not-an-account-1"})
                        l0 = wi._lines(r, Z["log"])
                        _app_open(r, Z)
                        oa.turn(r, "mfk", -20, ZELLO_NAMES, rest=0.6)
                        oa.press(r, "MFK", ZELLO_NAMES, rest=1.0)
                        time.sleep(25)
                        new = wi._tail(r, Z["log"], l0)
                        said = re.findall(r"^.*\brefused\b.*$", new, re.M)    # 'logon refused ...', 'refused: ...'
                        starts = len(re.findall(r"\bstart, channel\b", new))
                        if wi._procs(r, Z["proc"]) or not said or len(said) > 2 or starts > 1:
                            raise Refused(f"{n}: a refused account: helper {wi._procs(r, Z['proc'])}, log "
                                          f"{new.strip()[-160:]!r}")
                        r.send("close")
                        return new.strip()[-100:]
                    res["refused"] = oa.each(o, refused, wait=90)
                s.confirm(str(res["refused"]))
        return True, f"Zello's session with the account: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        wi._links_off(o)
        try:
            o.both({"sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- nets-zello-relay / nets-svx-relay (the cable) ----

def _relay(o, s, l, app):
    """The app's Simplex repeater on s over the cable (0.1 W, 14.230 USB, the owner's network messages): the first
    relay's CW ID decoded by l (in CW 800 Hz above), a second message no sooner than the Pause after it, RF>net on
    too and nothing of s's own relay sent back (no loop); the operator's PTT unkeys a relay; with s's receiver open
    (SQL 1, its noise) a message is held, not keyed; Net>RF switched off after a relay: the ID it owes keyed at once,
    decoded; Net>RF off, s talking on the network keyed by TCI: 'message ended, the radio transmits' (Zello's log 'talk
    ended'); a message playing while s sends: its audio off and back half a second after s's RX (needs a GUI hook: cfg?
    vnet_path; the test fails saying so until it is there). Not here: the TX limit (30 s at least, the Watch stops any
    key at 16 s) and a relay tuned out of the band (a moment of carrier there)"""
    S, L = o.r[s], o.r[l]
    res = {}
    ready = wi._zello_ready if app is wi.ZELLO else wi._svx_ready
    word = "ZELLO MESSAGE" if app is wi.ZELLO else "OVER ON THE TEST TG"
    try:
        H.test_calls(o)
        wi._links_off(o)
        ready(o, s, S)
        with oa.cfg_kept(S, {app["id"]: 1, app["id_min"]: 60, app["limit"]: 30, app["pause"]: 5}), \
                wi.kept_each(o, app["log"], home=True):
            with o.step(f"{s}: settings read; both on 14.230 USB, SQL 20; {s} connected, Net>RF and RF>net on") as st:
                res["settings"] = {k: oa.cfg(S, app[k]) for k in ("id", "id_min", "limit", "pause")}
                o.both({"freq": F_LINK, "mode": USB, "sql": 20})
                wi._ensure_pwr(S)
                wi._connect(o, s, S, app)
                bench.cfg_set(S, app["to_rf"], 1)
                bench.cfg_set(S, app["to_net"], 1)
                S.send("close")
                oc.classic(S)
                st.confirm(str(res["settings"]))

            def relayed(label, banner_s, cw_listen=True):
                """One message relayed: (on, off, l's CW text after it)"""
                cw0 = len(L.cw)
                spec = {"freq": 800, "mode": (USB, 4), "filter": bench.STEPPED} if cw_listen else {"freq": 0}
                with bench.apart(spec, f"{app['key']}-relay: {l} in CW 800 Hz above for the CW ID"):
                    if cw_listen:
                        bench.ensure(L, {"freq": F_LINK + 800, "mode": 4})
                    with oc.session(o, f"{app['key']} relay {label} {s}", [s], F_LINK) as watch:
                        oc.role(o, s)
                        wi._banner(o, f"SEND A {banner_s} S {word} NOW ({s.upper()} RELAYS IT)")
                        S.wait("a relay keyed", lambda: S.tx or watch.why, 240)
                        t_on = time.time()
                        S.wait("the relay's end", lambda: not S.tx or watch.why, 15)
                        t_off = time.time()
                        time.sleep(5)
                    heard = " ".join(L.cw[cw0:].split()).upper()
                    if cw_listen:
                        bench.ensure(L, {"freq": F_LINK, "mode": USB})
                return t_on, t_off, heard

            call = (oa.cfg(S, "callsign") or "").upper()
            with o.step(f"the first relay: {l} decodes the CW ID; nothing of it sent back (RF>net on)") as st:
                l0 = wi._lines(S, app["log"])
                on1, off1, heard = relayed("first", 6)
                back = wi._tail(S, app["log"], l0)
                looped = app is wi.ZELLO and "talking" in back
                res["first"] = {"s": round(off1 - on1, 1), "cw": heard[-40:], "looped": looped}
                if call and oa.squash(call) not in oa.squash(heard):
                    raise Refused(f"{l}: the CW ID {call} not decoded ({heard[-60:]!r})")
                if looped:
                    raise Refused(f"{s}: its own relay went back to the network ({back.strip()[-120:]!r})")
                st.confirm(str(res["first"]))
            with o.step("a second message no sooner than the Pause (5 s) after the first relay") as st:
                on2, off2, _ = relayed("second", 4, cw_listen=False)
                gap = round(on2 - off1, 1)
                res["pause"] = gap
                if gap < 5.0:
                    raise Refused(f"{s}: keyed again {gap} s after the last relay (Pause 5 s)")
                st.confirm(f"{gap} s")
            with o.step(f"Net>RF off after it: the ID it owes keyed at once, decoded by {l}") as st:
                cw0 = len(L.cw)
                with bench.apart({"freq": 800, "mode": (USB, 4), "filter": bench.STEPPED},
                                 f"{app['key']}-relay: {l} in CW for the owed ID"):
                    bench.ensure(L, {"freq": F_LINK + 800, "mode": 4})
                    with oc.session(o, f"{app['key']} owed id {s}", [s], F_LINK) as watch:
                        oc.role(o, s)
                        t0 = time.time()
                        bench.cfg_set(S, app["to_rf"], 0)
                        S.wait("the owed ID keyed", lambda: S.tx or watch.why, 10)
                        S.wait("its end", lambda: not S.tx or watch.why, 12)
                        time.sleep(3)
                    heard = " ".join(L.cw[cw0:].split()).upper()
                    bench.ensure(L, {"freq": F_LINK, "mode": USB})
                res["owed"] = {"after_s": round(time.time() - t0, 1), "cw": heard[-40:]}
                if call and oa.squash(call) not in oa.squash(heard):
                    raise Refused(f"{l}: the owed ID {call} not decoded ({heard[-60:]!r})")
                bench.cfg_set(S, app["to_rf"], 1)
                st.confirm(str(res["owed"]))
            with o.step(f"the operator's PTT on {s} during a relay unkeys it") as st:
                with oc.session(o, f"{app['key']} relay yields {s}", [s], F_LINK) as watch:
                    oc.role(o, s)
                    wi._banner(o, f"SEND A 12 S {word} NOW")
                    S.wait("a relay keyed", lambda: S.tx or watch.why, 240)
                    time.sleep(2.0)
                    hold = o.hold()
                    S.send(f"key PTT 1 {hold}")
                    time.sleep(1.0)
                    S.send("key PTT 0")
                    S.wait("unkeyed after the PTT", lambda: not S.tx or watch.why, 3)
                    t_rel = time.time()
                    time.sleep(6)
                    again = oc.tx_spans(S, t_rel + 0.3)
                if again:
                    raise Refused(f"{s}: keyed again after the operator's PTT in the same message: {again}")
                res["yields"] = "unkeyed"
                st.confirm("unkeyed by the PTT, off for the rest")
            with o.step(f"{s}'s receiver open (SQL 1): a message held, not keyed") as st:
                with oc.session(o, f"{app['key']} relay held {s}", [s], F_LINK) as watch:
                    oc.role(o, s)
                    bench.ensure(S, {"sql": 1})
                    bench.ensure(L, {"sql": 1})
                    try:
                        t0 = time.time()
                        wi._banner(o, f"SEND A 6 S {word} NOW (IT MUST NOT BE RELAYED)")
                        time.sleep(40)
                        held = oc.tx_spans(S, t0)
                    finally:
                        o.both({"sql": 20})
                if held:
                    raise Refused(f"{s}: keyed with its receiver open: {held}")
                res["held"] = "not keyed"
                st.confirm("held")
            with o.step(f"Net>RF off; {s} talking on {app['net']} keyed by TCI: the message ended; a message playing: "
                        f"its audio off while {s} sends, back 0.5 s after") as st:
                bench.cfg_set(S, app["to_rf"], 0)
                bench.cfg_set(S, app["to_net"], 0)
                _app_open(S, app)
                l0 = wi._lines(S, app["log"])
                with oc.session(o, f"{app['key']} talk cut {s}", [s], F_LINK) as watch:
                    oc.role(o, s)
                    t0 = time.time()
                    oa.press_label(S, r"^Talk$", (app["win"],))
                    time.sleep(1.5)
                    bench.tci_send(S, [[1500, 2.0]], max_s=4.0, watch=watch)
                    said = oa.wait_msg(S, t0, r"message ended, the radio transmits", 5)
                new = wi._tail(S, app["log"], l0)
                if app is wi.ZELLO and "talk ended" not in new:
                    raise Refused(f"{s}: the radio's TX did not end the message in zello.txt ({new.strip()[-120:]!r})")
                res["talk_cut"] = said
                try:
                    path0 = oa.cfg(S, "vnet_path")
                except Refused:
                    raise Refused(f"the talk ended by the radio's TX ({said!r}); the incoming audio's pause needs a GUI "
                                  f"hook: cfg? vnet_path (the network audio's path: listen while a message plays, "
                                  f"radio while the radio sends and half a second after)")
                with oc.session(o, f"{app['key']} radio tx pause {s}", [s], F_LINK) as watch:
                    oc.role(o, s)
                    wi._banner(o, f"SEND A 15 S {word} NOW")
                    _wait(f"{s}: a message playing", lambda: str(oa.cfg(S, "vnet_path")).lower() == "listen", 240,
                          every=0.3)
                    th = threading.Thread(target=lambda: bench.tci_send(S, [[1500, 3.0]], max_s=5.0, watch=watch))
                    th.start()
                    time.sleep(1.5)
                    during = str(oa.cfg(S, "vnet_path")).lower()
                    th.join(10)
                    t_rx = time.time()
                    back = _wait(f"{s}: the message's audio back", lambda: str(oa.cfg(S, "vnet_path")).lower() ==
                                 "listen", 5, every=0.1)
                    back_s = round(time.time() - t_rx, 2)
                res["paused"] = {"before": path0, "during": during, "back_s": back_s}
                if during == "listen" or not 0.3 <= back_s <= 1.5 or not back:
                    raise Refused(f"{s}: the network's audio while the radio sent: {res['paused']}")
                st.confirm(f"{said!r}; {res['paused']}")
        return True, f"{app['net']} relay {s}>{l}: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        wi._links_off(o)
        for r in o.r.values():
            r.stop()
        try:
            o.both({"freq": F_LINK, "mode": USB, "sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


def t_zello_relay(o, s, l):
    _net("Zello's channel API with the owner's account, its Simplex repeater over the cable")
    _hands("the owner's phone on the test channel, sending the messages the banner asks for")
    _mods()
    return _relay(o, s, l, wi.ZELLO)


def t_svx_relay(o, s, l):
    """The SVX link's ID, Pause, owed ID, yields and the pause during the radio's TX (as Zello's, _relay), and the
    connection rules as Zello's: with SVXConnect open on s its PTT keys nothing (svx-ptt's own rule) and ESC with no
    link ends the session ('svxconnect' gone)"""
    _net("the SVXReflector with the owner's certificate, its Simplex repeater over the cable")
    _hands("the owner's word that the selected talkgroup is a test TG, overs sent on it as the banner asks")
    _mods()
    ok, says, data = _relay(o, s, l, wi.SVX)
    if ok is not True:
        return ok, says, data
    S = o.r[s]
    try:
        with o.step(f"{s}: connected, ESC with no link: svxconnect gone") as st:
            wi._links_off(o)
            wi._connect(o, s, S, wi.SVX)
            S.send("close")
            time.sleep(3)
            if wi._procs(S, wi.SVX["proc"]):
                raise Refused(f"{s}: svxconnect after ESC with no link")
            st.confirm("gone")
        return True, says + "; ESC ends the session", data
    except Refused as e:
        return False, str(e), data
    finally:
        oa.home_both(o)


# ---- nets-zello-talk / nets-svx-talk (the owner at the hand mic) ----

def t_zello_talk(o):
    """Talking on Zello with the owner: the X6100's PTT key held and the hand mic spoken into (not its own PTT):
    zello.txt 'talking' then 'talk ended', the X6200 on the channel 'Talking now'; the hand mic unplugged by the
    owner, Talk: 'No audio: talking on Zello uses the hand mic' after 3 s (the built-in mic not taken); Talk left on:
    it ends by itself at 2 minutes (zello.txt 'talking' to 'talk ended' 115-125 s; silence on the owner's test
    channel), the button back to Talk"""
    _net("Zello's channel API with the owner's account")
    _hands("the owner at the X6100's hand mic, the phone on the test channel")
    _mods()
    res = {}
    Z = wi.ZELLO
    A, B = o.r[H.A], o.r[H.B]
    try:
        wi._links_off(o)
        for n, r in o.r.items():
            wi._zello_ready(o, n, r)
        with wi.kept_each(o, Z["log"], home=True):
            with o.step("the owner talks on the X6100 (PTT key, hand mic): 'talking', the X6200 'Talking now'") as st:
                for n, r in o.r.items():
                    wi._connect(o, n, r, Z)
                l0 = wi._lines(A, Z["log"])
                text = "HOLD THE X6100'S PTT KEY AND SPEAK INTO ITS HAND MIC (NOT ITS OWN PTT) FOR 5 S"
                wi._banner(o, text)
                _wait("x6100: 'talking' in zello.txt", lambda: "talking" in wi._tail(A, Z["log"], l0), 240)
                wi._wait_text(o, B, "zello b hears a", lambda t: oa.ocr_has(t, "Talking now"), 20, every=1.5,
                              banner=text)
                _wait("x6100: 'talk ended'", lambda: "talk ended" in wi._tail(A, Z["log"], l0), 60)
                res["hand_mic"] = wi._tail(A, Z["log"], l0).strip()[-120:]
                st.confirm(res["hand_mic"])
            with o.step("the hand mic unplugged: Talk says 'No audio' after 3 s") as st:
                import orch_cov_w_cwtx as cw
                cw._owner_done(o, A, "UNPLUG THE X6100'S HAND MIC")
                t0 = time.time()
                oa.press_label(A, r"^Talk$", ZELLO_NAMES)
                said = oa.wait_msg(A, t0, r"No audio: talking on Zello uses the hand mic", 8)
                oa.press_label(A, r"^Stop", ZELLO_NAMES)
                res["no_audio"] = {"said": said, "after_s": round(time.time() - t0, 1)}
                st.confirm(str(res["no_audio"]))
            with o.step("Talk left on: ended by itself at 2 minutes, the button back to Talk") as st:
                l1 = wi._lines(A, Z["log"])
                oa.press_label(A, r"^Talk$", ZELLO_NAMES)
                time.sleep(128)
                new = wi._tail(A, Z["log"], l1)
                m = re.findall(r"(\d\d):(\d\d):(\d\d)[^\n]*\b(talking|talk ended)", new)
                secs = [int(h) * 3600 + int(mi) * 60 + int(se) for h, mi, se, _ in m]
                lbl = _label_now(A, r"^(Talk|Stop)", ZELLO_NAMES)
                res["limit"] = {"s": secs[-1] - secs[0] if len(secs) >= 2 else None, "button": lbl}
                if len(m) < 2 or m[-1][3] != "talk ended" or not 115 <= secs[-1] - secs[0] <= 125 or lbl != "Talk":
                    if lbl.startswith("Stop"):
                        oa.press_label(A, r"^Stop", ZELLO_NAMES)
                    raise Refused(f"x6100: Talk left on: {res['limit']} ({new.strip()[-160:]!r})")
                st.confirm(str(res["limit"]))
            with o.step("the hand mic back") as st:
                import orch_cov_w_cwtx as cw
                cw._owner_done(o, A, "PLUG THE X6100'S HAND MIC BACK IN")
                st.confirm("done")
        return True, f"Zello's Talk with the hand mic: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        wi._links_off(o)
        oa.home_both(o)


def t_svx_talk(o):
    """Talking on SVXConnect with the owner: the X6100's PTT key and the hand mic: the X6200 on the same TG lists the
    X6100's call in Recent; another client of the owner's talking on the TG while the X6100's Talk is pressed: 'not
    sent: <call> is talking on TG N'; tx_timeout_sec set to 10 for the test (svxconnect.conf kept): Talk ends at about
    10 s by itself; the hand mic unplugged: 'No audio: talking on SVXConnect uses the hand mic'"""
    _net("the SVXReflector with the owner's certificate")
    _hands("the owner at the X6100's hand mic and with another client on the test TG")
    _mods()
    res = {}
    A, B = o.r[H.A], o.r[H.B]
    try:
        wi._links_off(o)
        conf = {n: wi._svx_ready(o, n, r) for n, r in o.r.items()}
        with wi.kept_each(o, wi.SVX["log"], home=True):
            with o.step("Connect on both, the X6200 on the X6100's TG; the owner talks: its call in the X6200's "
                        "Recent") as st:
                oa.open_both(o, 206, "SVXConnect")
                for n, r in o.r.items():
                    wi._connect(o, n, r, wi.SVX)
                tg_a = wi._svx_tg(wi._text(o, A, "svx a tg")[1])[0]
                for _ in range(8):
                    if wi._svx_tg(wi._text(o, B, "svx b tg")[1])[0] == tg_a:
                        break
                    oa.turn(B, "mfk", 1, SVX_NAMES, rest=0.6)
                    oa.press(B, "MFK", SVX_NAMES, rest=1.5)
                text = "HOLD THE X6100'S PTT KEY AND SPEAK INTO ITS HAND MIC FOR 5 S"
                wi._banner(o, text)
                call = conf[H.A].get("callsign", "")
                wi._wait_text(o, B, "svx recent", lambda t: oa.ocr_has(t, "Recent") and oa.ocr_has(t, call), 240,
                              every=2.0, banner=text)
                res["recent"] = f"{call} on TG {tg_a}"
                st.confirm(res["recent"])
            with o.step("another client talking: Talk says 'not sent: X is talking on TG N'") as st:
                text = f"TALK ON TG {tg_a} FROM YOUR OTHER CLIENT NOW (15 S)"
                wi._banner(o, text)
                wi._wait_text(o, A, "svx other talker", lambda t: oa.ocr_has(t, "Talking now"), 240, every=1.5,
                              banner=text)
                t0 = time.time()
                oa.press_label(A, r"^Talk$", SVX_NAMES)
                said = oa.wait_msg(A, t0, r"not sent: \S+ is talking on TG \d+", 6)
                k = oa.fkey_of(A, r"^Stop")
                if k:
                    oa.press(A, k, SVX_NAMES)
                res["not_sent"] = said
                st.confirm(said)
            with o.step("tx_timeout_sec 10 (the test's): Talk ends by itself at about 10 s") as st:
                with oa.file_kept(A, f"{wi.SVX_DIR}/svxconnect.conf"):
                    f = f"{wi.SVX_DIR}/svxconnect.conf"
                    oa.ssh(A, f"if grep -q '^tx_timeout_sec' {f}; then sed -i 's/^tx_timeout_sec *=.*/tx_timeout_sec = 10/' "
                              f"{f}; else echo 'tx_timeout_sec = 10' >> {f}; fi")
                    k = oa.fkey_of(A, r"^Disconnect$")
                    if k:
                        oa.press(A, k, SVX_NAMES, rest=2.0)
                    wi._connect(o, H.A, A, wi.SVX)
                    t0 = time.time()
                    oa.press_label(A, r"^Talk$", SVX_NAMES)
                    _wait("x6100: Talk back by itself", lambda: _label_now(A, r"^(Talk|Stop)", SVX_NAMES) == "Talk",
                          25, every=0.5)
                    secs = round(time.time() - t0, 1)
                    k = oa.fkey_of(A, r"^Disconnect$")
                    if k:
                        oa.press(A, k, SVX_NAMES, rest=2.0)
                res["timeout_s"] = secs
                if not 8 <= secs <= 14:
                    raise Refused(f"x6100: Talk ended after {secs} s with tx_timeout_sec 10")
                st.confirm(f"{secs} s")
            with o.step("the hand mic unplugged: 'No audio'; plugged back") as st:
                import orch_cov_w_cwtx as cw
                wi._connect(o, H.A, A, wi.SVX)
                cw._owner_done(o, A, "UNPLUG THE X6100'S HAND MIC")
                t0 = time.time()
                oa.press_label(A, r"^Talk$", SVX_NAMES)
                said = oa.wait_msg(A, t0, r"No audio: talking on SVXConnect uses the hand mic", 8)
                oa.press_label(A, r"^Stop", SVX_NAMES)
                cw._owner_done(o, A, "PLUG THE X6100'S HAND MIC BACK IN")
                res["no_audio"] = said
                st.confirm(said)
        return True, f"SVXConnect's Talk with the hand mic: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        wi._links_off(o)
        oa.home_both(o)


# ---- nets-svx-session (the owner's certificate): the band words with a session, the licence warning ----

def t_svx_session(o):
    """SVXConnect connected on both with the owner's set-up: SVX>RF on 27.185 AM 'SVX>RF: No ham band' and the
    badge 'S>RF(no ham band)', never keyed; RF>SVX on 9.650 AM with the receiver open (SQL 1): 'Link: amateur bands
    only, nothing to SVX', nothing sent; TX outside ham bands on (SQL 100, nothing heard): 'RF>SVX: outside the amateur
    bands, check your licence', the button 'Outside bands'. Every link and setting put back"""
    _net("the SVXReflector with the owner's certificate")
    _hands("SVXConnect set up with signed certificates on both radios, a test TG selected")
    _mods()
    res = {}
    S = wi.SVX
    try:
        if any(str(oa.cfg(r, "tx_outside_bands")) != "0" for r in o.r.values()):
            raise Refused("TX outside ham bands is on (the owner's): the off-band checks start from off")
        wi._links_off(o)
        for n, r in o.r.items():
            wi._svx_ready(o, n, r)
        with wi.kept_each(o, S["log"], home=True):
            with o.step("SVX>RF on 27.185: 'No ham band', the badge, never keyed") as st:
                t0 = time.time()
                o.both({"sql": 10, "freq": F_CB, "mode": AM})
                try:
                    def cb(n, r):
                        wi._connect(o, n, r, S)
                        bench.cfg_set(r, "svx_to_rf", 1)
                        time.sleep(1.5)
                        lbl = _label_now(r, S["rf_btn"], SVX_NAMES)
                        r.send("close")
                        ok, txt = wi._classic_tag(o, r, "svx cb tag", ["S>RF", "no ham band"])
                        if "No ham band" not in lbl or not ok:
                            raise Refused(f"{n}: SVX>RF {lbl!r}, badge {' '.join(txt.split())[:80]!r}")
                        return lbl
                    res["cb"] = oa.each(o, cb, wait=90)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "svx_to_rf", 0)
                    keyed = {n: len(oc.tx_spans(r, t0)) for n, r in o.r.items()}
                    o.both({"freq": F_BC, "mode": AM})
                if any(keyed.values()):
                    raise Refused(f"keyed on CB: {keyed}")
                st.confirm(str(res["cb"]))
            with o.step("RF>SVX on 9.650, the receiver open: 'nothing to SVX'; TX outside on: the licence warning") as st:
                try:
                    o.both({"sql": 1})
                    t0 = time.time()

                    def bc(n, r):
                        wi._connect(o, n, r, S)
                        bench.cfg_set(r, "svx_to_svx", 1)
                        return oa.wait_msg(r, t0, r"Link: amateur bands only, nothing to SVX", 30)
                    res["nothing"] = oa.each(o, bc, wait=80)
                    o.both({"sql": 100, "freq": F_QUIET, "mode": AM})     # a quiet frequency off the bands
                    with contextlib.ExitStack() as es:
                        t1 = time.time()
                        for r in o.r.values():
                            bench.cfg_set(r, "svx_to_svx", 0)
                            es.enter_context(oa.cfg_kept(r, {"tx_outside_bands": 1}))
                            bench.cfg_set(r, "svx_to_svx", 1)
                        res["warning"] = oa.each(o, lambda n, r: oa.wait_msg(
                            r, t1, r"RF>SVX: outside the amateur bands, check your licence", 10), wait=30)
                        res["button"] = {n: _label_now(r, S["net_btn"], SVX_NAMES) for n, r in o.r.items()}
                        for r in o.r.values():
                            bench.cfg_set(r, "svx_to_svx", 0)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "svx_to_svx", 0)
                    o.both({"sql": 10, "freq": 14200000, "mode": USB})
                if not all("Outside bands" in v for v in res["button"].values()):
                    raise Refused(f"TX outside on: RF>SVX reads {res['button']}")
                st.confirm(str({k: res[k] for k in ("nothing", "warning", "button")}))
        return True, f"SVXConnect off the bands with a session: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        wi._links_off(o)
        try:
            o.both({"sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- nets-svx-secrets ----

SVX_KEY_MARK = "BENCHSECRETKEYLINE0001QQ"


def t_svx_secrets(o):
    """SVXConnect's key kept out of everything, on each radio (/mnt/svxconnect kept as a tar and put back): a bench
    set-up saved from the web (the test call, a reflector that resolves nowhere, no certificate) and a stand-in private
    key in pki/<call>.key (marked lines): GET /api/svxconnect holds no PEM and none of its lines; GET
    /files/svxconnect/pki/<call>.key refused and the pki folder's listing gives it no link; the backup's apps part
    (GET /api/backup/download?parts=apps) holds svxconnect/svxconnect.conf and nothing of pki/ or the key; Connect in
    the app (it fails to resolve): svxconnect.txt and the enrolment's log hold none of the key"""
    _mods()
    res = {}
    try:
        if any(wi._web(r, "/api/svxconnect", timeout=30)[1].get("saved") for r in o.r.values()):
            return None, "the owner's SVXConnect set-up is saved: its key is not replaced by a stand-in (LOOK)", {}
        wi._links_off(o)
        with wi.dir_kept(o, wi.SVX_DIR), wi.kept_each(o, wi.SVX["log"], "/mnt/app_logs/svxconnect-enroll.txt",
                                                       home=True):
            with o.step("a bench set-up and a stand-in key; the web's answer, the Files page, the backup") as st:
                def check(n, r):
                    call = H.TEST_CALLS[n]
                    wi._web(r, "/api/svxconnect", "POST", {"callsign": call, "email": "bench@example.com",
                                                           "reflector": "reflector.invalid", "port": 5300,
                                                           "switchable": "8", "monitored": "", "default_tg": 0},
                            timeout=30)
                    key = f"-----BEGIN PRIVATE KEY-----\n{SVX_KEY_MARK}\n{SVX_KEY_MARK[::-1]}\n-----END PRIVATE KEY-----\n"
                    bench.ssh(r.host, f"mkdir -p {wi.SVX_DIR}/pki && cat > {wi.SVX_DIR}/pki/{call}.key && "
                                      f"chmod 600 {wi.SVX_DIR}/pki/{call}.key", 20, input=key)
                    stt, text = oa.http(r, "/api/svxconnect")
                    c_file, _, b_file = _raw(r, f"/files/svxconnect/pki/{call}.key")
                    c_dir, _, b_dir = _raw(r, "/files/svxconnect/pki/")
                    c_bak, _, bak = _raw(r, "/api/backup/download?parts=apps", timeout=120)
                    import io
                    import tarfile
                    members = []
                    try:
                        with tarfile.open(fileobj=io.BytesIO(bak), mode="r:*") as tf:
                            members = tf.getnames()
                    except tarfile.TarError:
                        pass
                    out = {"api": stt, "api_pem": "BEGIN" in text or SVX_KEY_MARK in text, "file": c_file,
                           "file_leak": SVX_KEY_MARK.encode() in b_file,
                           "dir_link": re.search(rb'href="[^"]*' + re.escape(call.encode()) + rb'\.key"', b_dir) is not None,
                           "backup": c_bak, "members": [m for m in members if "svx" in m],
                           "backup_leak": SVX_KEY_MARK.encode() in bak}
                    if out["api_pem"] or c_file == 200 or out["file_leak"] or out["dir_link"]:
                        raise Refused(f"{n}: the key shown: {out}")
                    if c_bak != 200 or "svxconnect/svxconnect.conf" not in members or \
                            any("pki" in m for m in members) or out["backup_leak"]:
                        raise Refused(f"{n}: the backup: {out}")
                    return out
                res["kept"] = oa.each(o, check, wait=180)
                st.confirm(str(res["kept"]))
            with o.step("Connect (it fails to resolve): the logs hold none of the key") as st:
                oa.open_both(o, 206, "SVXConnect")

                def logs(n, r):
                    oa.press_label(r, r"^Connect$", SVX_NAMES)
                    time.sleep(12)
                    k = oa.fkey_of(r, r"^Disconnect$")
                    if k:
                        oa.press(r, k, SVX_NAMES)
                    hits = oa.ssh(r, f"cat {wi.SVX['log']} /mnt/app_logs/svxconnect-enroll.txt 2>/dev/null | "
                                     f"grep -c -e '{SVX_KEY_MARK}' -e 'PRIVATE KEY'; true").strip()
                    if hits not in ("", "0"):
                        raise Refused(f"{n}: {hits} log lines with the key")
                    return "none"
                res["logs"] = oa.each(o, logs, wait=60)
                oa.close_both(o)
                st.confirm(str(res["logs"]))
        return True, f"SVXConnect's key shown, served, backed up and logged nowhere: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        wi._links_off(o)
        oa.home_both(o)


# ---- what each test covers, its rows ----

COVERS = {
    "nets-cluster-alerts": (["cluster-alerts"], []),
    "nets-cluster-band-list": (["cluster-app-band-list"], []),
    "nets-cluster-column": (["cluster-column"], []),
    "nets-cluster-default-servers": (["cluster-default-servers"], []),
    "nets-cluster-legacy-bands": (["cluster-filter-legacy-bands"], []),
    "nets-cluster-filters-apply": (["cluster-filters-mode-band"], []),
    "nets-cluster-link-off": (["cluster-link-off-persists"], []),
    "nets-cluster-status-line": ([], ["cluster-login-status-line"]),        # 'No network': the WiFi is never cut
    "nets-cluster-refused-wait": (["cluster-refused-wait-30min"], []),
    "nets-cluster-server-select": (["cluster-server-select"], []),
    "nets-cluster-wf-colours": (["cluster-spots-on-waterfall"], []),
    "nets-cluster-vhf-rows": (["cluster-vhf-spots-transverter"], []),
    "nets-settings-cluster-view": (["settings-cluster-view"], []),
    "nets-winlink-before-connect": (["winlink-before-you-connect"], []),
    "nets-winlink-prompts x6100>x6200": (["winlink-busy-and-password-prompts"], []),
    "nets-winlink-prompts x6200>x6100": (["winlink-busy-and-password-prompts"], []),
    "nets-winlink-connections": ([], ["winlink-connections-card"]),         # the red 'fell behind' not provoked
    "nets-winlink-enable": (["winlink-enable-runs-pat-modem"], []),
    "nets-winlink-logs": (["winlink-logs-download"], []),
    "nets-winlink-mercury": (["winlink-mercury-select"], ["winlink-mercury-keeps-up"]),   # no decoder made to drop
    "nets-winlink-mismatch x6100": (["winlink-modem-mismatch-messages"], []),
    "nets-winlink-mismatch x6200": (["winlink-modem-mismatch-messages"], []),
    "nets-winlink-station": (["winlink-station-card"], []),
    "nets-winlink-no-tx x6100>x6200": ([], ["winlink-no-tx-reasons"]),     # on the air, busy, no base data
    "nets-winlink-no-tx x6200>x6100": ([], ["winlink-no-tx-reasons"]),
    "nets-winlink-swr-hold x6100": (["winlink-swr-hold"], []),
    "nets-winlink-swr-hold x6200": (["winlink-swr-hold"], []),
    "nets-winlink-xara-speed": (["winlink-xara-speed-licence"], []),
    "nets-winlink-xara-id x6100>x6200": ([], ["winlink-xara-call-and-id"]),     # the 30 s key limit (the Watch's 16)
    "nets-winlink-xara-id x6200>x6100": ([], ["winlink-xara-call-and-id"]),
    "nets-links-bands": ([], ["zello-link-amateur-only", "zello-link-rf-outside-bands", "svx-link-amateur-only"]),
    "nets-ptt-held": (["zello-ptt-captured"], ["svx-ptt-captured"]),
    "nets-zello-session": (["zello-link-needs-squelch", "zello-link-rf-outside-bands"],
                           ["zello-connection-lifecycle", "zello-link-amateur-only"]),   # the backoff; mid-message
    "nets-zello-relay x6100>x6200": (["zello-link-yields", "zello-pauses-during-radio-tx"],
                                     ["zello-link-id-limit-pause", "zello-link-amateur-only"]),   # TX limit; tune out
    "nets-zello-relay x6200>x6100": (["zello-link-yields", "zello-pauses-during-radio-tx"],
                                     ["zello-link-id-limit-pause", "zello-link-amateur-only"]),
    "nets-svx-relay x6100>x6200": (["svx-ptt-captured"], ["svx-link-id-limit-pause"]),   # the TX limit
    "nets-svx-relay x6200>x6100": (["svx-ptt-captured"], ["svx-link-id-limit-pause"]),
    "nets-zello-talk": (["zello-talk-hand-mic"], []),
    "nets-svx-talk": (["svx-talk-hand-mic"], []),
    "nets-svx-session": (["svx-link-amateur-only"], []),
    "nets-svx-secrets": (["svx-secrets-kept"], []),
}

# (name, fn(o), est s, role, what)
SINGLES = [
    ("nets-cluster-alerts", t_cl_alerts, 900, "both RX", "cluster alerts: '*/MM', bands and mode, past the filters, "
     "popup off and on with beep, MFK tunes, the app's magenta ALERT rows (internet)"),
    ("nets-cluster-band-list", t_cl_band_list, 300, "both RX", "the Cluster app's band list: frequency order round "
     "the VFO row, the 3 kHz rows, the green '*', Tune on the nearest, following the dial (internet)"),
    ("nets-cluster-column", t_cl_column, 420, "both RX", "the cluster column: title, rows of kHz/call/mode/age, age "
     "colours, Time order newest on top, both MFK items only while shown (internet)"),
    ("nets-cluster-default-servers", t_cl_default_servers, 120, "both RX", "no server lines: the fifteen public "
     "clusters, DXFUN in use on the web, the GUI and the app's Server list (link off)"),
    ("nets-cluster-legacy-bands", t_cl_legacy_bands, 180, "both RX", "a v0.3.7 band filter: 4 m/2 m/70 cm off on the "
     "web and in Settings, turned on by number (2, 70)"),
    ("nets-cluster-filters-apply", t_cl_filters_apply, 420, "both RX", "CW and one band from the web: the list, the "
     "column, the waterfall, the app; no mode refused; the last mode and band stay on in Settings (internet)"),
    ("nets-cluster-link-off", t_cl_link_off, 300, "both RX (each GUI restarted, planned)", "Link Off from the web "
     "kept over a GUI restart, no spot list meanwhile; put back on"),
    ("nets-cluster-status-line", t_cl_status_line, 360, "both RX", "the app's status line read against the web's Link "
     "card: off, connecting, logged in, retrying, no callsign (internet)"),
    ("nets-cluster-refused-wait", t_cl_refused_wait, 600, "both RX", "a second login with the radio's call from the "
     "bench computer: 'retry in 30 min'; a -2 login at once (internet)"),
    ("nets-cluster-server-select", t_cl_server_select, 150, "both RX", "the app's Server list: MFK and press use the "
     "next server (cluster.conf, the link's server), the list kept open, Server closes it (link off)"),
    ("nets-cluster-wf-colours", t_cl_wf_colours, 240, "both RX", "spots on the waterfall: calls in two rows, cyan, a "
     "line under each, an alert's pink (internet)"),
    ("nets-cluster-vhf-rows", t_cl_vhf_rows, 480, "both RX", "VHF spots: '144.300' grey rows, 'No transverter', tuned "
     "through a test transverter and the X6200's WR12 (internet, the WR12)"),
    ("nets-settings-cluster-view", t_settings_cluster_view, 480, "both RX", "Settings > Cluster's view rows; Newest "
     "first and All bands in the app; snap hold 0 and 2, speed 5 and 1 (internet)"),
    ("nets-winlink-before-connect", t_wl_before, 600, "both RX", "Winlink's Before you connect card drawn against "
     "the radio: every row, the filter, the transverter's cap, FT8 and LOCK, each reason for no TX"),
    ("nets-winlink-connections", t_wl_connections, 420, "both RX", "Winlink's Connections card: waiting then ready, "
     "the browsers' count, a stand-in CMS session Connected then 'Done with'"),
    ("nets-winlink-enable", t_wl_enable, 360, "both RX", "Enabled starts Pat and ARDOP ('Running as'), the boot start "
     "again, off stops both"),
    ("nets-winlink-logs", t_wl_logs, 240, "both RX", "Winlink's logs download: nine sections, no password, refused by "
     "another name"),
    ("nets-winlink-mercury", t_wl_mercury, 1200, "both RX", "Mercury chosen: Pat restarted, its ports on 127.0.0.1, the "
     "Modem row; 10 minutes listening never behind, its share against ARDOP's"),
    ("nets-winlink-station", t_wl_station, 600, "both RX", "Winlink's Station card: saves into winlink.conf, the "
     "radio's call and locator for empties, wrong values refused, the password write only, the red notice"),
    ("nets-winlink-xara-speed", t_wl_xara_speed, 360, "both RX", "XARA's speed by the VARA HF licence box: the Modem "
     "row's words and xara.conf's 'registered'"),
    ("nets-links-bands", t_links_bands, 300, "both RX", "Zello's and SVXConnect's link buttons with no session: CB and "
     "broadcast 'No ham band', TX outside on 'Outside bands', split's TX and RX rules; nothing keyed"),
    ("nets-ptt-held", t_ptt_held, 300, "each in turn TX 0.1 W (cable), the other RX", "Zello's and SVXConnect's PTT: "
     "held through the app's opening stays the radio's, the app's while open, the radio's again closed; Talk via"),
    ("nets-zello-session", t_zello_session, 900, "both RX", "Zello with the owner's account: the connection's life, "
     "the helper restarted, the squelch rule and '(no SQL)', CB and broadcast with a session, the licence warning, a "
     "refused account (internet, hands)"),
    ("nets-zello-talk", t_zello_talk, 600, "both RX", "Zello's Talk with the owner's hand mic: reached the other radio, "
     "'No audio' unplugged, 2 minutes at most (internet, hands)"),
    ("nets-svx-talk", t_svx_talk, 900, "both RX", "SVXConnect's Talk with the owner's hand mic: Recent on the other "
     "radio, 'not sent: X is talking', the TX time-out, 'No audio' (internet, hands)"),
    ("nets-svx-session", t_svx_session, 600, "both RX", "SVXConnect with the owner's certificate off the bands: "
     "'No ham band', 'nothing to SVX', the licence warning (internet, hands)"),
    ("nets-svx-secrets", t_svx_secrets, 240, "both RX", "SVXConnect's key (a stand-in) in no answer, no Files link, "
     "no backup and no log"),
]

# (name, fn(o, s, l), est s, what): each way, "name x6100>x6200" and "name x6200>x6100"
PAIRS = [
    ("nets-winlink-prompts", t_wl_prompts, 300, "Pat's questions: the busy channel over the cable, then the password "
     "prompt from a stand-in CMS on the radio timing out after a minute"),
    ("nets-winlink-no-tx", t_wl_no_tx, 420, "Pat's call refused with each reason (FT8, split, a TX shift, outside the "
     "band, LOCK, an untunable QSY), Pat's log told, nothing keyed"),
    ("nets-winlink-xara-id", t_wl_xara_id, 300, "XARA's filter rows; a cancelled VARA HF call keys its CW ID, decoded "
     "by the other radio, which never keys"),
    ("nets-zello-relay", t_zello_relay, 900, "Zello's Simplex repeater: CW ID decoded, the Pause, the owed ID, no loop "
     "back, the PTT unkeys, held with the receiver open, the message paused by a TCI key (internet, hands)"),
    ("nets-svx-relay", t_svx_relay, 900, "SVXConnect's Simplex repeater as Zello's, and ESC ends the session "
     "(internet, hands)"),
]

# (name, fn(o, n), est s, role, what): one per radio, "name x6100", "name x6200"
EACH = [
    ("nets-winlink-mismatch", t_wl_mismatch, 300, "{n} TX if a refusal fails (0.1 W, cable), {o} RX",
     "the last connection's mismatch messages: a bandwidth Mercury has not, ARDOP called with Mercury running, XARA "
     "called before it is up"),
    ("nets-winlink-swr-hold", t_wl_swr_hold, 900, "{n} TX 0.1 W into the owner's mismatched load, then the cable; "
     "{o} RX", "a real SWR trip: the 5-minute hold on 20 m said, counted down on the page, refused there, 40 m keys "
     "(hands)"),
]


def tests(Test, A, B):
    """orch's Test rows of this module"""
    out = []
    for name, fn, est, role, what in SINGLES:
        out.append(Test(name, role, what, fn, est))
    for name, fn, est, what in PAIRS:
        for s, l in ((A, B), (B, A)):
            role = (f"{l.upper()} TX (a tone, 0.1 W, cable), {s.upper()} held receive only (a key Pat asks for over "
                    f"it refused)"
                    if name == "nets-winlink-prompts" else f"{s.upper()} TX, {l.upper()} RX (0.1 W, cable)")
            out.append(Test(f"{name} {s}>{l}", role, what, lambda o, fn=fn, s=s, l=l: fn(o, s, l), est))
    for name, fn, est, role, what in EACH:
        for n in (A, B):
            other = B if n == A else A
            out.append(Test(f"{name} {n}", role.format(n=n.upper(), o=other.upper()), what,
                            lambda o, fn=fn, n=n: fn(o, n), est))
    return out
