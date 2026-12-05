"""The system, network and Settings (General, Wireless, Info) features that earlier tests covered only in part
(2026-11-28, the partial writers' group "sys"): each test here confirms its feature whole, doing again what the partial
test did where it needs to.

Read from the radios' own answers wherever they give one: the remote's state, `cfg?` and `focus?` (what the MFK's focus
is on: the Settings walks turn the MFK and read it instead of a picture), the web API (port 80, the radio's own name as
Host), the logs and files over SSH, and only what has no other way off a picture of the screen read with tesseract.

What changes how a radio reaches the network (WiFi, Ethernet, the name, Tailscale's login) waits on the owner's word
(H.owner_gate, or owner_ok_hostname as net-hostname has it); the updater's steps back install a bundle the test makes
on the radio (one test file and the version file), the radio's own update state kept in /mnt/bench_backups first and
put back after, on the owner's word as well. Nothing here reboots or switches a radio off; a GUI restart is planned and
one SSH command (orch_cov_apps.gui_restart). The tests whose role says TX send through the bench's gates (the cable's
word, 0.1 W first, 1 W at most, amateur bands, one radio at a time). Every setting or file a test changes is put back
as found, also when the test fails. Every test ends with both radios on the Sentry's page A, alike.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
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

H = None                        # the running orch module (orch.py sets orch_cov_p_sys.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(os.path.dirname(HERE))
SET = ("Settings",)
BK = "/mnt/bench_backups"
PAGE_BOX = (160, 118, 798, 422)         # a Settings tab's page right of the rail, above the buttons (landscape px)
REACH_BOX = (160, 395, 798, 422)        # Wireless's 'Reachable as' row at the page's foot, scrolled to NETWORK NAME
TOP_BAR = (0, 0, 800, 62)               # the top bar: the clock, the battery, the temperature (its second row's
                                        # figures reach y 55: 46 cut the X6100's '44C' in half, 12-04)
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError)


# ---- small helpers ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _ssh(r, cmd, t=40):
    return oa.ssh(r, cmd, t)


def _ssh_q(r, cmd, t=15):
    """cmd's output, '' when the radio does not answer (restarting, off the network)"""
    try:
        return bench.ssh(r.host, cmd, timeout=t)
    except CATCH:
        return ""


def _py(r, src, t=120):
    """Python source run on r (its own python3): its output"""
    return bench.ssh(r.host, "python3 - 2>&1", timeout=t, input=src)


def _result(txt):
    m = re.search(r"^RESULT (.*)$", txt, re.M)
    if not m:
        raise Refused(f"the script on the radio gave no result: {txt.strip()[-240:]!r}")
    return json.loads(m.group(1))


def _err(e):
    return str(e) if isinstance(e, Refused) else f"{type(e).__name__}: {e}"


def _nw():
    import orch_cov_w_network as nw
    return nw


def _sy():
    import orch_cov_w_system as sy
    return sy


def _oc():
    import orch_cable as oc
    return oc


def _web(r, path, method="GET", body=None, **kw):
    """(status, JSON or text) of the radio's web API (orch_cov_w_network._web)"""
    return _nw()._web(r, path, method, body, **kw)


def _web_fresh(r, path, method="GET", body=None, **kw):
    """_web with the radio's address looked up again first (it may have a new one: a cable, a tether, a rejoin)"""
    oa._ADDR.pop(r.host, None)
    try:
        return _web(r, path, method, body, **kw)
    except OSError as e:
        return None, str(e)


def _mtime(r, path):
    """path's modification time on r, 0 when not there (BusyBox: date -r, no stat)"""
    out = _ssh_q(r, f"[ -e {path} ] && date -r {path} +%s; true").strip()
    try:
        return int(out.split()[-1])
    except (ValueError, IndexError):
        return 0


def _log_mark(r):
    return _nw()._log_mark(r)


def _log_since(r, mark):
    return _nw()._log_since(r, mark)


def _wait(what, cond, secs, every=1.0):
    """Until cond() gives something true (returned); Refused at secs with the last value"""
    end, last = time.time() + secs, None
    while time.time() < end:
        try:
            last = cond()
        except CATCH:
            last = None
        if last:
            return last
        time.sleep(every)
    raise Refused(f"{what}: not within {secs:.0f} s (last {str(last)[:160]!r})")


@contextlib.contextmanager
def _planned(o, names, why):
    """The radios' silence planned (a GUI restart the test makes, the owner's step): not judged a crash"""
    prev = {n: o.planned.get(n) for n in names}         # nested: the outer one's word back after the inner
    for n in names:
        o.planned[n] = f"planned: {why}"
    o.changing += 1
    try:
        yield
    finally:
        o.changing -= 1
        for n in names:
            if prev[n] is None:
                o.planned.pop(n, None)
            else:
                o.planned[n] = prev[n]


def _reconnect(o, n, why, secs=300):
    """n's remote back (its GUI started again), the bench's session connected again, control taken, its dial and mode
    the other radio's"""
    nw = _nw()
    nw._back(o, n, why, secs)
    r, other = o.r[n], o.r[_other(n)]
    try:
        bench.ensure(r, {"freq": int(other.state.get("freq", 0)), "mode": int(other.state.get("mode", 0))})
    except Refused as e:
        o.st.ev(f"{n}: not set as the other radio after {why}: {e}", "radio")


def _upd_status(r):
    return json.loads(_ssh(r, "x6100-update status", 60).strip().splitlines()[-1])


def _model(n):
    return "x6100" if n == H.A else "x6200"


# ---- Settings walked with the MFK, read with focus? (orch_cov_apps.focus) ----

def _settings(o, r, tab):
    _sy()._settings(o, r, tab)


def _close_settings(r):
    _sy()._close_settings(r)


def _mfk(r):
    _sy()._mfk(r)


def _ftext(f):
    return " ".join(str(f.get("text", "")).split())


def _fwalk(o, r, pred, what, steps=90):
    """The MFK turned a detent at a time until focus? satisfies pred: that focus ({kind, edit, text}). Down the page
    first (the focus may be there already), then, at its end (three alike, the same object: the MFK stops there), up
    it. The object's id counts: three blank rows one after another are no end (the X6200's WR12 RECEIVER card, just
    before TCI SERVER: the walk turned back a row short of TCI's Clients, 12-04)"""
    seen, last, same, way = [], None, 0, 1
    for k in range(steps + 1):
        f = oa.focus(r)
        if pred(f):
            return f
        key = (f.get("kind"), _ftext(f), f.get("id"))
        if not seen or seen[-1] != key[1][:30]:
            seen.append(key[1][:30])
        same = same + 1 if key == last else 0
        last = key
        if same >= 2:
            if way < 0:
                break
            way, same, last = -1, 0, None
        if k < steps:
            oa.turn(r, "mfk", way, SET, rest=0.35)
    raise Refused(f"{r.name}: no focus like {what} on the page, down and up (read: {seen[-16:]})")


def _fwalk_all(o, r, steps=90):
    """Every focus on the page in order: up to its top first, then down to its end: [(kind, text)] (the end: three
    looks at the same object, its id: blank rows one after another are no end, _fwalk)"""
    last, same = None, 0
    for _ in range(steps):
        f = oa.focus(r)
        key = (f.get("kind"), _ftext(f), f.get("id"))
        same = same + 1 if key == last else 0
        last = key
        if same >= 2:
            break
        oa.turn(r, "mfk", -1, SET, rest=0.3)
    out, last, same = [], None, 0
    for _ in range(steps):
        f = oa.focus(r)
        key = (f.get("kind"), _ftext(f), f.get("id"))
        if key != last:
            out.append(key[:2])
        same = same + 1 if key == last else 0
        last = key
        if same >= 2:
            break
        oa.turn(r, "mfk", 1, SET, rest=0.3)
    return out


def _dd_options(r, turns=40):
    """The open dropdown's choices in order (turned to its top, then down to its end); the focus left on the last"""
    for _ in range(turns):
        prev = _ftext(oa.focus(r))
        oa.turn(r, "mfk", -1, SET, rest=0.25)
        if _ftext(oa.focus(r)) == prev:
            break
    opts = [_ftext(oa.focus(r))]
    for _ in range(turns):
        oa.turn(r, "mfk", 1, SET, rest=0.25)
        now = _ftext(oa.focus(r))
        if now == opts[-1]:
            break
        opts.append(now)
    return opts


def _dd_pick(r, want, turns=40):
    """The focused dropdown opened with the MFK, its choices read (_dd_options), turned to want (its text, spaces
    aside) and confirmed with a press: the choices. Refused when want is not among them (the choice it had pressed
    again first, nothing changed)"""
    f = oa.focus(r)
    if f.get("kind") != "dropdown":
        raise Refused(f"{r.name}: the focus is a {f.get('kind')}, not a dropdown ({_ftext(f)!r})")
    first = _ftext(f)
    if first == want:
        return [first]
    _mfk(r)
    opts = _dd_options(r, turns)
    target = want if want in opts else first
    back = len(opts) - 1 - (opts.index(target) if target in opts else len(opts) - 1)
    if back:
        oa.turn(r, "mfk", -back, SET, rest=0.4)
    if _ftext(oa.focus(r)) != target:
        for _ in range(turns):              # a turn of several detents may have been taken as fewer: one at a time
            now = _ftext(oa.focus(r))
            if now == target or now not in opts:
                break
            oa.turn(r, "mfk", 1 if opts.index(now) < opts.index(target) else -1, SET, rest=0.3)
    _mfk(r)
    if target != want:
        raise Refused(f"{r.name}: no choice {want!r} in the dropdown (its choices {opts})")
    return opts


def _fwalk_dropdown(o, r, options, what, steps=90, tries=5):
    """The focus on the dropdown whose choices are exactly options (a choice's text alone may be another's: 'None'):
    each candidate opened and read (_dd_options), left as it was when it is another one, the walk going on past it"""
    want = set(options)
    for _ in range(tries):
        f = _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f) in want, what, steps)
        first = _ftext(f)
        _mfk(r)
        opts = _dd_options(r)
        oa.turn(r, "mfk", -(len(opts) - 1 - (opts.index(first) if first in opts else len(opts) - 1)), SET, rest=0.4)
        _mfk(r)                             # closed on the choice it had
        if set(opts) == want:
            return f
        oa.turn(r, "mfk", 1, SET, rest=0.35)
    raise Refused(f"{r.name}: no dropdown with the choices {sorted(want)} ({what})")


def _page_text(o, r, label):
    """The Settings page's text off a picture (the page's box alone, read twice: as drawn and stretched)"""
    p = oa.shot(o, r, label)
    return oa.ocr(p, box=PAGE_BOX, psm=6, scale=2) + "\n" + oa.ocr(p, box=PAGE_BOX, psm=6, scale=2, stretch=True)


def _words(text, *phrases):
    return _sy()._words_like(text, *phrases)


def _ocr_number(want, text):
    return _nw()._ocr_number(want, text)


# ---- the remote's band list ----

def _bands(r, t0=None, secs=6.0):
    """The band list as the remote sends it ('bands [...]'): the newest at t0 or after on the bench's session, else
    a connection of its own that subscribes ('panel 1' answers with the list): [{n, a, b}]"""
    end = time.time() + secs
    while t0 is not None and time.time() < end:
        with r.lock:
            got = [x for at, x in list(r.lines) if at >= t0 and x.startswith("bands [")]
        if got:
            return json.loads(got[-1][6:])
        time.sleep(0.2)
    nw = _nw()
    c = nw._raw(r.host, nw._tok(r, "rx"))
    try:
        c.send("panel 1")
        t = nw._until(c, lambda x: x.startswith("bands ["), 6)
        if not t:
            raise Refused(f"{r.name}: no band list from a new connection")
        return json.loads(t[6:])
    finally:
        c.close()


def _plan(r, t0, secs=12.0):
    """The band plan the remote sent at t0 or after ('plan [[a, b, type], ...]'), else a new connection's"""
    end = time.time() + secs
    while time.time() < end:
        with r.lock:
            got = [x for at, x in list(r.lines) if at >= t0 and x.startswith("plan [")]
        if got:
            return json.loads(got[-1][5:])
        time.sleep(0.3)
    nw = _nw()
    c = nw._raw(r.host, nw._tok(r, "rx"))
    try:
        c.send("panel 1")
        t = nw._until(c, lambda x: x.startswith("plan ["), 6)
        return json.loads(t[5:]) if t else []
    finally:
        c.close()


def _has_band(bands, lo, hi):
    return any(int(b.get("a", 0)) <= hi and int(b.get("b", 0)) >= lo for b in bands)


# ==== alc-cw-grey: CW keyed from the classic screen, 0.1 W then 1 W, the TX panel's ALC row grey ====

ALC_CW_TEXT = "TTTTT TTTTT TTTTT"


def _med(v):
    v = sorted(x for x in v if x is not None)
    return v[len(v) // 2] if v else None


def _alc_panel(path):
    """The TX panel (Popups TX: 500 px wide, centred, framed TX red) in a picture: its ALC label's colour against its
    PWR label's (the ALC row is drawn in the theme's muted text colour in CW, tx_meters.c alc_greyed), and the ALC
    bar's lit slices' colour. {} when no panel is found"""
    from PIL import Image
    oc = _oc()
    if not path or not os.path.exists(path):
        return {}
    im = Image.open(path).convert("RGB")
    ys = [y for y in range(60, 470) if any(oc._near(im.getpixel((x, y)), oc.TX_RED, 45) for x in (150, 151))]
    if len(ys) < 60:
        return {}
    top = min(ys)

    def ink(box):
        px = [im.getpixel((x, y)) for x in range(box[0], box[2]) for y in range(box[1], box[3])]
        bg = sorted(px, key=sum)[len(px) // 4]
        lit = [p for p in px if sum(p) > sum(bg) + 90]
        if len(lit) < 8:
            return None
        return tuple(sorted(c[i] for c in lit)[len(lit) // 2] for i in range(3))
    pwr_lab = ink((166, top + 52, 220, top + 76))
    alc_lab = ink((166, top + 140, 220, top + 164))
    bar = ink((222, top + 146, 497, top + 164))
    return {"top": top, "pwr_label": pwr_lab, "alc_label": alc_lab, "alc_bar": bar}


def _grey(c, tol=30):
    return c is not None and max(c) - min(c) <= tol


def t_alc_cw(o, s, l):
    """s keys CW through its TCI from the classic screen with Popups TX on (the TX panel with its PWR, SWR and ALC
    rows): first at 0.1 W, then at 1 W (the bench's limit; the first over always 0.1 W). Its TX meters ('t W SWR ALC')
    through each over: the X6100's ALC 2-10 (the manual: about 5, its base setting the power itself) with the power
    near the setting, the X6200's about 0 (HW_CAP_TX_NO_ALC: its reading does not follow) with the power near the
    setting; the 1 W over photographed on the air: the panel's ALC label drawn in a muted grey, dimmer than its PWR
    label, and the ALC bar's lit slices (the X6100's) grey as well. Popups TX and the power put back"""
    oc = _oc()
    S = o.r[s]
    x6200 = s == H.B
    res = {}
    try:
        oc.ensure_alike(o, oc.F_CW, 4, agc=2)
        oc.classic(S)
        with oa.cfg_kept(S, {"mag_alc": 1}):
            for w in (H.W, 1.0):
                got = {}
                with o.step(f"{s} keys {ALC_CW_TEXT!r} at {w} W from the classic screen") as st:
                    bench.ensure(S, {"pwr": w})
                    try:
                        # session(), not over(): over() arms with the Sentry's A/B, the VFO key on the classic screen
                        with oc.session(o, f"alc-cw {s} {w} W", [s], oc.F_CW, w=w) as watch:
                            oc.role(o, s)
                            th = threading.Thread(target=lambda: got.update(t=oc.tci_cw(o, S, ALC_CW_TEXT, watch)))
                            th.start()
                            time.sleep(2.5)
                            if w > H.W:
                                got["pic"] = oa.shot(o, S, f"alc-cw {s}: the TX panel at 1 W in CW")
                            th.join(45)
                    finally:
                        bench.ensure(S, {"pwr": H.W})
                    if "t" not in got:
                        raise Refused(f"{s}: its TCI CW did not finish")
                    on, off = got["t"]
                    fr = oc.t_frames(S, on + 0.3, off)
                    down = [(x[1], x[3]) for x in fr if x[1] >= 0.05 or x[3] >= 0.5]
                    out = res[f"{w} W"] = {"frames": len(fr), "keyed": len(down), "w": _med([a for a, _ in down]),
                                           "alc": _med([b for _, b in down])}
                    if len(down) < 5:
                        raise Refused(f"{s}: {len(down)} key-down TX meter frames at {w} W ({len(fr)} frames)")
                    lo, hi = (0.0, 1.0) if x6200 else (2.0, 10.0)
                    if not lo <= (out["alc"] or 0) <= hi:
                        raise Refused(f"{s}: ALC {out['alc']} at {w} W ({'about 0' if x6200 else 'about 5'} wanted)")
                    if w > H.W and not 0.6 <= (out["w"] or 0) <= 1.4:
                        raise Refused(f"{s}: {out['w']} W read at a 1 W setting")
                    if w > H.W:
                        out["panel"] = _alc_panel(got.get("pic"))
                    st.confirm(f"{out}")
        p = res["1.0 W"].get("panel") or {}
        if not p:
            return None, f"{s}: readings right ({res}); the TX panel not found in the picture: the ALC row's colour " \
                         f"to look at", res
        lab, pw, bar = p.get("alc_label"), p.get("pwr_label"), p.get("alc_bar")
        dim = lab is not None and pw is not None and sum(lab) < sum(pw) - 40
        bad = []
        if not (dim or _grey(lab)):
            bad.append(f"the ALC label {lab} neither grey nor dimmer than PWR's {pw}")
        if not x6200 and bar is not None and not (_grey(bar) or (lab and all(abs(a - b) <= 40 for a, b in zip(bar, lab)))):
            bad.append(f"the ALC bar's lit slices {bar}, not grey like its label {lab}")
        if bad:
            return False, f"{s}: readings right, the ALC row in colour: {'; '.join(bad)}", res
        return True, f"{s} in CW: ALC {res[f'{H.W} W']['alc']} at 0.1 W, {res['1.0 W']['alc']} at 1 W " \
                     f"({res['1.0 W']['w']} W); the TX panel's ALC row grey (label {lab}, PWR's {pw}, bar {bar})", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oc.home(o, S)
        oa.home_both(o)


# ==== alc-digital-reading: FT8 CQs at 1 W, the level settling on the setting with the ALC about 1 ====

def t_alc_ft8(o, s, l):
    """The FT8 app's CQ (the bench's test calls) from s at 1 W, four overs (six from the X6200, whose level creeps):
    each over's TX meters past its first 3 s ('t W SWR ALC'); the GUI's 'tx_player: level A -> B dB' lines between
    them. The X6100: the last whole over within 0.6-1.4 W with ALC 3 at most (about 1), and an over that read ALC
    over 3 followed by a level step down (it comes down by itself); the X6200: the power reached by the level alone,
    its ALC not judged (it changes nothing there). l decodes the CQ (the over heard). JS8 shares the level
    (tx_level.c): not sent again here"""
    oc = _oc()
    S, L = o.r[s], o.r[l]
    x6200 = s == H.B
    n_overs = 6 if x6200 else 4
    res = {}
    overs = []
    try:
        mark = _log_mark(S)
        with oc.ft8_pair(o, f"alc-ft8 {s}", senders=[s], w=1.0) as watch:
            oc.role(o, s)
            n0 = len(L.rows)
            for i in range(n_overs):
                with o.step(f"{s}'s CQ {i + 1} of {n_overs} at 1 W: its meters") as st:
                    t0 = time.time()
                    H.ft8_send(o, S, L, watch, "ft8 cq", f"alc-ft8 {s}", oc.F_FT8)
                    spans = [x for x in oc.tx_spans(S, t0) if x[1]]
                    if not spans:
                        raise Refused(f"{s}: no over seen")
                    on, off = spans[-1]
                    fr = oc.t_frames(S, on + 3.0, off - 0.3)
                    overs.append({"w": _med([x[1] for x in fr]), "alc": _med([x[3] for x in fr]), "n": len(fr)})
                    st.confirm(str(overs[-1]))
            heard = [bench.msg(x) for x in L.rows[n0:]]
        log = _log_since(S, mark)
        steps = [(float(a), float(b)) for a, b in re.findall(r"tx_player: level (-?[\d.]+) -> (-?[\d.]+) dB", log)]
        res.update(overs=overs, steps=steps[:10], heard=heard[-3:])
        full = [x for x in overs if x["n"] >= 5]
        if not full:
            return False, f"{s}: no whole over metered ({overs})", res
        last = full[-1]
        bad = []
        if not any(H.TEST_CALLS[s] in m for m in heard):
            bad.append(f"{l} decoded none of the CQs ({heard[-3:]})")
        if last["w"] is None or not 0.6 <= last["w"] <= 1.4:
            bad.append(f"the last whole over {last['w']} W at a 1 W setting")
        if not x6200:
            if last["alc"] is None or last["alc"] > 3.0:
                bad.append(f"the last whole over's ALC {last['alc']} (about 1, 3 at most)")
            high = [i for i, x in enumerate(overs) if x["alc"] is not None and x["alc"] > 3.0]
            if high and not any(b < a for a, b in steps):
                bad.append(f"overs {high} read ALC over 3 and the level never stepped down ({steps[:6]})")
        if bad:
            return False, f"{s}: " + "; ".join(bad), res
        return True, f"{s}'s FT8 level at 1 W: the last over {last['w']} W, ALC {last['alc']}" \
                     + (" (the X6200's ALC not judged)" if x6200 else "") + f"; level steps {steps[:4]}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== log-quick-qso-decoder-call: the decoder's confirmed call in Log QSO's box, CW and RTTY, never in SSB ====

def _log_open_read(o, r, label):
    """Log QSO's box opened on the main screen (its button by name) and read off a picture: the box's line"""
    r.take_control()
    r.send("btn cw_log")
    time.sleep(1.5)
    return _sy()._box_text(o, r, label)


def _log_close(r, line, secs=8):
    """The box given line and Enter (the remote's type): its 'QSO logged' message"""
    t0 = time.time()
    r.send(f"type {line}")
    return oa.wait_msg(r, t0, r"QSO logged", secs)


def _rtty_over(o, s, l, text, label):
    """l's RTTY panel open on its dial, s set alike, text sent as RTTY made to l's own settings through s's TCI at
    0.1 W (orch.digi_text's way); the panel left open: (freq, mode)"""
    import digimodes
    import suite_more
    S, L = o.r[s], o.r[l]
    with o.step(f"{l}'s RTTY panel open, {s} on its dial and mode") as st:
        o.changing += 1
        try:
            if not suite_more.open_app(L, suite_more.DIGI_APP["rtty"]):
                raise Refused(f"{l}'s RTTY panel did not open")
            time.sleep(1.5)
            f, m = int(L.state.get("freq", 0)), int(L.state.get("mode", -1))
            o.both({"freq": f, "mode": m})
        finally:
            o.changing -= 1
        st.confirm(f"{f} mode {m}")
    rows = bench.ssh(L.host, "sqlite3 -readonly /mnt/params.db \"select name,val from params where name like 'rtty%'\"")
    cfg = {k: int(v) for k, v in (ln.split("|") for ln in rows.split() if "|" in ln and ln.split("|")[1].lstrip("-").isdigit())}
    mark_low = (m in (2, 3)) == bool(cfg.get("rtty_reverse", 1))
    x = digimodes.rtty_audio(text, center=cfg.get("rtty_center", 800), shift=cfg.get("rtty_shift", 450),
                             baud=cfg.get("rtty_rate", 5000) / 100, mark_low=mark_low)
    local = os.path.join(o.st.run_dir, f"sp_rtty_{s}.raw")
    secs = digimodes.write_raw(x, local)
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/tmp/bench_digi.raw"], check=True,
                   timeout=40)
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(HERE, "tci_tone_tx.py"),
                    f"root@{S.host}:/tmp/tci_tone_tx.py"], check=True, timeout=40)

    def body(watch):
        with o.step(f"{s} sends {text!r} ({secs:.1f} s of RTTY)"):
            bench.tci_send(S, None, max_s=secs + 4, watch=watch, file="/tmp/bench_digi.raw", amp=0.5)
            if watch.why:
                raise Refused(watch.why)
    H.over(o, s, l, f, m, label, body, pages=False)
    return f, m


def t_log_call(o, s, l):
    """The listener's decoder confirms s's call (Q1TST/Q2TST) and Log QSO (the main screen's CW 1:2 > F5, the
    remote's 'btn cw_log') opens with it in its box: in CW, after 'CQ DE <call> <call> K' keyed through s's TCI at
    0.1 W, the box's line read off a picture has the call; switched to USB the box opens without it; in RTTY, with
    the RTTY panel open after s sent 'RYRY CQ DE <call> <call> K', the box has the call again (the radio's digi_dx
    the call too). Each box closed by logging a test call; the day's ADIF put back byte for byte after"""
    oc, sy = _oc(), _sy()
    L = o.r[l]
    call = H.TEST_CALLS[s]
    res = {}
    try:
        if "enabled=1" in _ssh(L, "cat /mnt/field/wavelog.conf 2>/dev/null; true"):
            raise Refused(f"{l}: its day's log goes to Wavelog: the test's QSOs would be uploaded")
        day, path = sy._day_adi(L)
        with oa.file_kept(L, path):
            f = res["f"] = oc.spot_free(o, oc.F_CW)    # a cluster spot on the dial fills the box before the call
            text, _ = oc.cw_over(o, s, l, f"CQ DE {call} {call} K", f"log-call {s}", f=f,
                                 sender_cfg=oc.CW_DEC_SPEED)
            # 20 WPM, as the decode tests: at the radios' own speed the X6200 read nothing, the X6100 the call
            # garbled (12-05)
            res["cw_decoded"] = text[-60:]
            if call not in text:
                raise Refused(f"{l} decoded {text[-60:]!r}: no {call} confirmed")
            with o.step(f"{l}: CW on the classic screen, Log QSO: {call} in the box") as st:
                oc.classic(L)
                txt = _log_open_read(o, L, "log qso after CW")
                res["cw_box"] = sy._call_in(call, txt)
                _log_close(L, f"{call} 599 599")
                if not res["cw_box"]:
                    raise Refused(f"{l}: the box in CW reads {' '.join(txt.split())[:90]!r}, no {call}")
                st.confirm("pre-filled")
            with o.step(f"{l}: switched to USB, Log QSO: the box without {call}") as st:
                o.both({"freq": oc.F_USB, "mode": 2})
                time.sleep(1.0)
                txt = _log_open_read(o, L, "log qso in USB after CW")
                res["ssb_box"] = sy._call_in(call, txt)
                _log_close(L, "Q6TST")
                if res["ssb_box"]:
                    raise Refused(f"{l}: the box in USB after CW has {call} ({' '.join(txt.split())[:90]!r})")
                st.confirm("empty of it")
            _rtty_over(o, s, l, f"RYRY CQ DE {call} {call} K", f"log-call rtty {s}")
            with o.step(f"{l}: the RTTY panel open, Log QSO: {call} in the box") as st:
                time.sleep(2.0)
                dx = bench.cfg_get(L, "digi_dx")
                txt = _log_open_read(o, L, "log qso in RTTY")
                res.update(rtty_box=sy._call_in(call, txt), digi_dx=dx)
                _log_close(L, f"{call} 599 599")
                if not res["rtty_box"]:
                    raise Refused(f"{l}: the box with the RTTY panel reads {' '.join(txt.split())[:90]!r} (digi_dx "
                                  f"{dx!r})")
                st.confirm(f"pre-filled, digi_dx {dx}")
        return True, f"{l}'s decoder's {call} in Log QSO's box in CW and RTTY, not in USB after CW", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        try:
            bench.close_apps(L)
        except Refused:
            pass
        oa.home_both(o)


# ==== text-log-file and text-log-settings: a PSK macro's TX and RX lines, Olivia's, the size limit, Keyboard modes ====

TL_DIR = "/mnt/digi_text"
TL_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\dZ) (\d+\.\d{6}) (\S+) (RX|TX) (\S+) (.*)$")
TL_OLD = ("2001-01-01.txt", "2001-01-02.txt")       # two fake old days of 600 kB each


def _psk_macro(o, s, l, text, label):
    """s's PSK31 macro text (added on its web page, taken out after) sent from its PSK app, both apps open on one dial
    (orch_cable.psk-look's way): the over's (on, off)"""
    import suite_air_b as ab
    oc = _oc()
    S, L = o.r[s], o.r[l]
    ip = ab.web_ip(S.host)
    st_, b_ = ab.http(ip, "/api/macros/psk", method="POST", body={"name": "BENCH", "text": text})
    if st_ != 200:
        raise Refused(f"{s}: the PSK macro not added ({st_})")
    listed = json.loads(b_)["macros"]
    i_m = max(i for i, m in enumerate(listed) if m.get("text") == text)
    mid = listed[i_m].get("id")
    try:
        with o.step("both PSK31 apps open on one dial"):
            o.changing += 1
            try:
                o.both_page("G")
                for r in (L, S):
                    ab.open_listed(r, "psk31", "psk")
                oc._same_dial(o, S, L, "PSK31")
                bench.pair_align(S, L)
            finally:
                o.changing -= 1
        t0 = time.time()
        with oc.session(o, label, [s]) as watch:
            oc.role(o, s)
            ab.Pages(S).macro(i_m)
            S.wait("its PSK on the air", lambda: S.tx or watch.why, 8)
            S.wait("its end", lambda: not S.tx or watch.why, 40)
        time.sleep(3.0)
        for r in (L, S):                    # the listener's line ends onto the card as its app closes
            bench.close_apps(r)
        return t0, time.time()
    finally:
        if mid is not None:
            ab.http(ip, f"/api/macros/psk/{mid}", method="DELETE")


def _tl_lines(r, before):
    return H.textlog_lines(r.host, before)


def t_text_log(o, s, l):
    """The text log of the keyboard modes (/mnt/digi_text/<UTC date>.txt) on both radios and its settings on the
    listener. l's folder kept whole in /mnt/bench_backups first (the size limit deletes days: put back after); two fake
    old days of 600 kB each made there and Settings > General > TEXT LOG's Size limit set to 1 MB (cfg textlog_mb).
    s sends a PSK31 macro from its PSK app at 0.1 W: s's file has the TX line '<date> <time>Z <MHz> PSK31 TX - <text>',
    l's the RX line with 'Q<n>%', both ASCII only, the MHz where the signal is (the dial plus the audio); after that
    write l's oldest fake day is gone and today's file kept (the newest never). Keyboard modes off (cfg textlog 0): a
    second macro sent, l's folder unchanged while s's TX line comes. Then Olivia (orch.olivia_text): l's RX line in
    the sender's variant with the text (its dB). Settings, folders and macros put back"""
    S, L = o.r[s], o.r[l]
    res = {}
    text1, text2 = "TEXT LOG ONE CHECK K", "TEXT LOG TWO CHECK K"
    day = time.strftime("%Y-%m-%d", time.gmtime())
    tar = f"{BK}/digi_text_{l}.tar"
    s0 = None
    try:
        _ssh(L, f"mkdir -p {BK} {TL_DIR} && rm -f {tar} && tar cf {tar} -C /mnt digi_text && echo ok", 120)
        import suite_air_b as ab
        s0 = ab.tl_sizes(S.host)
        with oa.cfg_kept(L, {"textlog": 1, "textlog_mb": 1}):
            with o.step(f"{l}: two fake old days of 600 kB in {TL_DIR}, the size limit 1 MB") as st:
                for f in TL_OLD:
                    _ssh(L, f"head -c 600000 /dev/zero | tr '\\0' 'x' > {TL_DIR}/{f}")
                l0 = ab.tl_sizes(L.host)
                # the writer counts the folder again at a write a minute after its last count (digi_textlog.c): the
                # over's line is the first write after that minute
                time.sleep(65)
                st.confirm(f"{len(l0)} day files")
            _psk_macro(o, s, l, text1, f"text-log {s}")
            with o.step(f"{s}'s TX line, {l}'s RX line; {l}'s oldest day gone, today's kept") as st:
                rx = tx = []
                end = time.time() + 30
                while time.time() < end:
                    rx = [x for x in _tl_lines(L, l0) if "ONE CHECK" in x.upper()]
                    tx = [x for x in _tl_lines(S, s0) if "ONE CHECK" in x.upper()]
                    if rx and tx:
                        break
                    time.sleep(3.0)
                mr, mt = (TL_LINE.match(rx[-1]) if rx else None), (TL_LINE.match(tx[-1]) if tx else None)
                files = []
                for _ in range(25):                 # the writer's flush: every 15 s at most
                    files = _ssh(L, f"ls {TL_DIR}").split()
                    if TL_OLD[0] not in files:
                        break
                    time.sleep(3)
                res.update(rx=rx[-1][-100:] if rx else None, tx=tx[-1][-100:] if tx else None, files=files[-6:])
                bad = []
                if not mr or mr.group(4) != "RX" or not re.fullmatch(r"Q\d+%", mr.group(5)) or "PSK" not in mr.group(3):
                    bad.append(f"{l}'s RX line {res['rx']!r}")
                if not mt or mt.group(4) != "TX" or mt.group(5) != "-" or "PSK" not in mt.group(3):
                    bad.append(f"{s}'s TX line {res['tx']!r}")
                if any(ord(ch) > 127 for x in rx + tx for ch in x):
                    bad.append("a line not ASCII")
                if TL_OLD[0] in files:
                    bad.append(f"the oldest day {TL_OLD[0]} still there over the 1 MB limit")
                if f"{day}.txt" not in files:
                    bad.append(f"today's file {day}.txt gone")
                if bad:
                    raise Refused("; ".join(bad))
                st.confirm(f"RX {mr.group(5)}, TX '-'; {TL_OLD[0]} gone, {day}.txt kept")
            bench.cfg_set(L, "textlog", 0)
            time.sleep(bench.DB_SETTLE_S)
            l1 = ab.tl_sizes(L.host)
            s1 = ab.tl_sizes(S.host)
            _psk_macro(o, s, l, text2, f"text-log off {s}")
            with o.step(f"Keyboard modes off on {l}: its folder unchanged, {s}'s TX line written") as st:
                time.sleep(8.0)
                tx2 = [x for x in _tl_lines(S, s1) if "TWO CHECK" in x.upper()]
                l2 = ab.tl_sizes(L.host)
                res.update(off_sizes_same=l1 == l2, off_tx=bool(tx2))
                if not tx2:
                    raise Refused(f"{s}'s second macro not in its log: nothing sent?")
                if l1 != l2:
                    raise Refused(f"{l} wrote lines with Keyboard modes off ({l1} -> {l2})")
                st.confirm("nothing written with it off")
        with o.step("Olivia: the listener's RX line in the sender's variant") as st:
            ok, says, d = H.olivia_text(o, s, l, f"text-log olivia {s}")
            res["olivia"] = says[:160]
            if not ok:
                raise Refused(f"Olivia: {says}")
            st.confirm(says[:120])
        return True, f"the text log on both: PSK31 TX '-' and RX Q%, the 1 MB limit took the oldest day, Keyboard " \
                     f"modes off wrote nothing, Olivia's RX line: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        try:
            _ssh(L, f"[ -f {tar} ] && rm -rf {TL_DIR} && tar xf {tar} -C /mnt && rm -f {tar}; true", 120)
        except CATCH:
            o.st.ev(f"{l}: {TL_DIR} not put back from {tar}: do it by hand", "bad")
        if s0 is not None:
            H.textlog_back(S.host, s0)
        oa.home_both(o)


# ==== ethernet-no-adapter: no adapter, said on the web page, no ETHERNET card ====

def t_eth_none(o):
    """On each radio with no USB Ethernet adapter: GET /api/network present 0 and not connected; no Ethernet device
    in /sys/class/net (the tether's rndis_host not counted); the web Network page shows 'No Ethernet adapter
    connected.' (#none shown, headless Chromium); Settings > Wireless walked whole with the MFK (focus?): no
    ETHERNET card (no Mode dropdown DHCP/Static, no Apply), and its pictures' text has no ETHERNET"""
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: GET /api/network, the system's network devices") as st:
                code, d = _web(r, "/api/network")
                devs = _ssh(r, "for i in /sys/class/net/*; do n=$(basename $i); [ -e $i/device ] && echo \"$n "
                               "$(basename $(readlink $i/device/driver 2>/dev/null) 2>/dev/null)\"; done; true")
                eth = [x for x in devs.splitlines() if x.split()[:1] and x.split()[0].startswith(("eth", "en", "usb"))
                       and "rndis_host" not in x]
                out.update(api=d if isinstance(d, dict) else str(d)[:80], devices=devs.split("\n")[:4])
                if code != 200 or not isinstance(d, dict):
                    raise Refused(f"{n}: GET /api/network {code} {str(d)[:80]}")
                if d.get("present") or d.get("connected"):
                    raise Refused(f"{n}: an adapter is there ({d.get('iface')}, {d.get('state')}): this test wants none")
                if eth:
                    raise Refused(f"{n}: Ethernet devices in the system: {eth}")
                st.confirm(f"present {d.get('present')}, connected {d.get('connected')}")
            with o.step(f"{n}: the web Network page says 'No Ethernet adapter connected.'") as st:
                with nw._page(r, "/network", token=False) as (page, _ctx):
                    shown = nw._wait_page(page, "#none shown", "(() => { const e = document.getElementById('none'); "
                                          "return e && !e.hidden && e.offsetParent !== null ? e.innerText : ''; })()",
                                          15)
                out["web"] = shown
                if "No Ethernet adapter connected" not in shown:
                    raise Refused(f"{n}: the page shows {shown!r}")
                st.confirm(shown)
            with o.step(f"{n}: Settings > Wireless walked whole: no ETHERNET card") as st:
                try:
                    _settings(o, r, "Wireless")
                    seen = _fwalk_all(o, r)
                    txt = _page_text(o, r, "wireless page end")
                finally:
                    _close_settings(r)
                texts = [t for _, t in seen]
                out["focus"] = texts[:14]
                eth_rows = [t for k, t in seen if (k == "dropdown" and t in ("DHCP", "Static")) or t == "Apply"]
                if eth_rows or re.search(r"ETHERNET", txt.upper()):
                    raise Refused(f"{n}: an ETHERNET card on the page ({eth_rows}, OCR "
                                  f"{'ETHERNET' in txt.upper()})")
                if not any("Scan" in t for t in texts):
                    raise Refused(f"{n}: the walk did not read the WiFi card ({texts[:8]})")
                st.confirm(f"{len(seen)} focus stops, none of an ETHERNET card")
        return True, f"no adapter said on the web page and no ETHERNET card on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ==== ethernet-adapter-gateway and settings-wireless-ethernet: the owner's adapter on a router ====

def _eth(r):
    code, d = _web_fresh(r, "/api/network")
    return d if code == 200 and isinstance(d, dict) else {}


def _wifi_joined(r):
    return "Connected to" in _ssh_q(r, "iw dev wlan0 link 2>/dev/null; true")


def t_eth_adapter(o):
    """On each radio in turn the owner plugs a USB Ethernet adapter cabled to a router (DHCP, a gateway): GET
    /api/network connected with its iface and address, the same address on that iface in 'ip addr', the default route
    through it; WiFi held off ('Ethernet in use' on Settings > Wireless's WIFI card, wlan0 not joined, the GUI's log
    'Ethernet connected with a gateway: WiFi radio off'); Bluetooth still powered; the ETHERNET card on Settings >
    Wireless (its Mode dropdown on DHCP). Then Static with the address DHCP gave (POST /api/network): connected,
    nmcli's profile manual; DHCP again. The owner unplugs: WiFi joined again by itself, present 0"""
    H.owner_gate("hands", "the owner plugs a USB Ethernet adapter cabled to a router into each radio")
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            mark = _log_mark(r)
            with nw._hands(o), _planned(o, [n], "the owner's Ethernet adapter (WiFi held off)"):
                with o.step(f"{n}: the owner plugs the adapter on a router: connected with a gateway") as st:
                    d = nw._owner_wait(o, f"OWNER: {n.upper()}: plug a USB Ethernet adapter cabled to the router",
                                       lambda: (lambda e: e if e.get("present") and e.get("connected") and
                                                e.get("gateway") else None)(_eth(r)), 1200, [r], every=5.0)
                    out["eth"] = {k: d.get(k) for k in ("state", "iface", "dhcp")}
                    st.confirm(str(out["eth"]))
                _reconnect(o, n, "on the cable now (WiFi held off)", 300)
                iface, addr = d.get("iface"), d.get("addr", "").split("/")[0]
                with o.step(f"{n}: the address on {iface}, the default route through it, WiFi off, Bluetooth on") as st:
                    time.sleep(10)
                    ipa = _ssh(r, f"ip -4 addr show {iface} 2>/dev/null; ip route show default; "
                                  f"bluetoothctl show 2>/dev/null | grep -i powered; true")
                    out.update(addr_ok=bool(addr) and f"inet {addr}/" in ipa,
                               default=re.findall(r"default .* dev (\S+)", ipa),
                               wifi=_wifi_joined(r), bt="yes" in ipa.lower().split("powered:")[-1][:8])
                    log = _log_since(r, mark)
                    out["log"] = "connected with a gateway: WiFi radio off" in log
                    bad = [k for k in ("addr_ok", "bt", "log") if not out[k]]
                    if out["default"] != [iface]:
                        bad.append(f"default routes {out['default']}")
                    if out["wifi"]:
                        bad.append("wlan0 still joined")
                    if bad:
                        raise Refused(f"{n}: {bad} ({out})")
                    st.confirm(f"{iface}, default through it, WiFi off, Bluetooth on")
                with o.step(f"{n}: Settings > Wireless: 'Ethernet in use', the ETHERNET card on DHCP") as st:
                    try:
                        _settings(o, r, "Wireless")
                        seen = _fwalk_all(o, r)
                        txt = _page_text(o, r, "wireless with the cable")
                    finally:
                        _close_settings(r)
                    out["card"] = any(k == "dropdown" and t == "DHCP" for k, t in seen)
                    out["in_use"] = _words(txt, "Ethernet in use")
                    if not out["card"] or not out["in_use"]:
                        raise Refused(f"{n}: the card's Mode on DHCP {out['card']}, 'Ethernet in use' {out['in_use']}")
                    st.confirm("shown")
                with o.step(f"{n}: Static with DHCP's address, then DHCP again") as st:
                    pfx = re.search(rf"inet {re.escape(addr)}/(\d+)", ipa)
                    body = {"dhcp": False, "ip": addr, "mask": "/" + (pfx.group(1) if pfx else "24"),
                            "gw": d.get("gateway", ""), "dns": d.get("gateway", "")}
                    try:
                        code, ans = _web_fresh(r, "/api/network", "POST", body)
                        if code != 200:
                            raise Refused(f"{n}: Static refused: {code} {ans}")
                        e = _wait("Static connected", lambda: (lambda x: x if x.get("connected") and not x.get("dhcp")
                                                              else None)(_eth(r)), 90, 3)
                        meth = _ssh_q(r, f"nmcli -t -f ipv4.method con show \"$(nmcli -t -f NAME,DEVICE con show "
                                         f"--active | grep ':{iface}$' | cut -d: -f1)\" 2>/dev/null; true")
                        out["static"] = {"addr": e.get("addr"), "method": meth.strip()}
                        if "manual" not in meth:
                            raise Refused(f"{n}: nmcli's method {meth.strip()!r}, not manual")
                    finally:
                        _web_fresh(r, "/api/network", "POST", {"dhcp": True, "ip": "", "mask": "", "gw": "", "dns": ""})
                    _wait("DHCP again", lambda: (lambda x: x.get("connected") and x.get("dhcp"))(_eth(r)), 120, 3)
                    st.confirm(str(out["static"]))
                with o.step(f"{n}: the owner unplugs it: WiFi joined again by itself") as st:
                    nw._owner_wait(o, f"OWNER: {n.upper()}: unplug the Ethernet adapter",
                                   lambda: not _eth(r).get("present") and _wifi_joined(r), 900, [r], every=5.0)
                    st.confirm("WiFi back")
                _reconnect(o, n, "the cable out, WiFi back")
        return True, f"a cable with a gateway carried the network and held WiFi off, Static and DHCP, WiFi back: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== ethernet-no-gateway: the owner's cable to a PC, Static without a gateway, then DHCP with no server ====

def _icmp_in(r):
    m = re.search(r"^Icmp: (.*)\nIcmp: (.*)$", _ssh_q(r, "cat /proc/net/snmp"), re.M)
    if not m:
        return None
    return int(dict(zip(m.group(1).split(), m.group(2).split())).get("InEchos", 0))


def t_eth_no_gateway(o):
    """On each radio in turn the owner cables a USB Ethernet adapter to a PC (no router) and sets the radio's web
    Network page to Static with no gateway and no DNS: connected with that address, WiFi still joined and the default
    route WiFi's; the owner pings the radio from the PC: its ICMP echo requests counted (/proc/net/snmp InEchos) while
    the radio answers on that subnet. Then DHCP with nobody to answer: NetworkManager asks about 45 s and gives up
    (its log), asks again later, WiFi left joined all along. DHCP left set; the owner unplugs"""
    H.owner_gate("hands", "the owner cables a USB Ethernet adapter on each radio to a PC with no router")
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._hands(o):
                with o.step(f"{n}: the owner: the adapter to a PC, web Network Static, no gateway, no DNS") as st:
                    d = nw._owner_wait(o, f"OWNER: {n.upper()}: USB Ethernet to a PC; web Network: Static, no gateway",
                                       lambda: (lambda e: e if e.get("present") and e.get("connected") and
                                                not e.get("dhcp") and not e.get("gateway") else None)(_eth(r)),
                                       1200, [r], every=5.0)
                    out["eth"] = {k: d.get(k) for k in ("state", "iface", "dhcp")}
                    st.confirm(str(out["eth"]))
                iface = d.get("iface")
                with o.step(f"{n}: WiFi joined, the default route WiFi's; pinged from the PC on {iface}") as st:
                    routes = _ssh(r, "ip route show default")
                    out.update(default=re.findall(r"dev (\S+)", routes), wifi=_wifi_joined(r))
                    if not out["wifi"] or out["default"] != ["wlan0"]:
                        raise Refused(f"{n}: with the cable: default {out['default']}, WiFi joined {out['wifi']}")
                    i0 = _icmp_in(r)
                    nw._owner_wait(o, f"OWNER: from the PC ping {n.upper()}'s cable address {d.get('addr', '')}",
                                   lambda: (_icmp_in(r) or 0) - (i0 or 0) >= 3, 600, [r], every=3.0)
                    out["pinged"] = (_icmp_in(r) or 0) - (i0 or 0)
                    st.confirm(f"default via wlan0, {out['pinged']} echo requests from the PC answered")
                with o.step(f"{n}: DHCP with no server: asked about 45 s, given up, asked again; WiFi kept") as st:
                    code, ans = _web_fresh(r, "/api/network", "POST", {"dhcp": True, "ip": "", "mask": "", "gw": "",
                                                                       "dns": ""})
                    if code != 200:
                        raise Refused(f"{n}: DHCP not taken: {code} {ans}")
                    # NetworkManager's device state, polled: 'connecting (getting IP configuration)' while it asks,
                    # something else once it gave up, 'connecting' again when it asks again (it logs nowhere here)
                    asked, cur, again, wifi_lost, t_end = [], None, False, False, time.time() + 420
                    while time.time() < t_end:
                        stt = _ssh_q(r, f"nmcli -t -f GENERAL.STATE dev show {iface} 2>/dev/null; true")
                        asking = "getting IP configuration" in stt or "(ip-config)" in stt
                        now = time.time()
                        if asking and cur is None:
                            if asked:
                                again = True
                                break
                            cur = now
                        elif not asking and cur is not None:
                            asked.append(round(now - cur))
                            cur = None
                        wifi_lost = wifi_lost or not _wifi_joined(r)
                        time.sleep(2)
                    out.update(dhcp_spans_s=asked, asked_again=again, wifi_lost=wifi_lost)
                    if wifi_lost:
                        raise Refused(f"{n}: WiFi lost while DHCP got no answer")
                    if not asked or not 35 <= asked[0] <= 60 or not out["asked_again"]:
                        raise Refused(f"{n}: DHCP asked {asked} s, asked again {out['asked_again']} (about 45 s, "
                                      f"then again)")
                    st.confirm(f"asked {asked[0]} s, given up, asked again; WiFi kept")
                with o.step(f"{n}: the owner unplugs") as st:
                    nw._owner_wait(o, f"OWNER: {n.upper()}: unplug the adapter", lambda: not _eth(r).get("present"),
                                   600, [r], every=5.0)
                    st.confirm("gone")
        return True, f"a cable with no gateway reached its subnet, WiFi kept the internet, DHCP gave up and asked " \
                     f"again: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== usb-tethering: an Android phone's USB tethering, never the ETHERNET card, an iPhone none ====

TETHER = r"""
for i in /sys/class/net/*; do d=$(basename $(readlink $i/device/driver 2>/dev/null) 2>/dev/null)
[ "$d" = rndis_host ] && echo "IF $(basename $i) $(ip -4 -o addr show $(basename $i) | awk '{print $4}')"; done
ip route show default
for i in /sys/class/net/*; do n=$(basename $i); [ "$n" = lo ] || echo "NET $n $(ip -4 -o addr show $n | awk '{print $4}')"; done
"""


def _tcp_from(r, net):
    """Whether /proc/net/tcp has a connection to the radio's port 80 from an address in net ('a.b.c.d/p')"""
    import ipaddress
    nw4 = ipaddress.ip_network(net, strict=False)
    for ln in _ssh_q(r, "cat /proc/net/tcp").splitlines()[1:]:
        p = ln.split()
        if len(p) < 3:
            continue
        loc, rem = p[1], p[2]
        if int(loc.split(":")[1], 16) != 80:
            continue
        h = rem.split(":")[0]
        a = ".".join(str(int(h[i:i + 2], 16)) for i in (6, 4, 2, 0))
        if ipaddress.ip_address(a) in nw4:
            return True
    return False


def t_usb_tether(o):
    """On each radio in turn the owner plugs an Android phone with USB tethering on into the USB-A port: an rndis_host
    interface with an address, the default route still WiFi's; GET /api/network still no adapter (the ETHERNET card
    never takes a tether) and Settings > Wireless without an ETHERNET card; the owner opens the radio's page on the
    phone at that interface's address: a connection to port 80 from the phone's network in /proc/net/tcp. Unplugged;
    then the owner plugs an iPhone with Personal Hotspot: no interface with an address comes in a minute (no iPhone
    tethering); unplugged"""
    H.owner_gate("hands", "the owner plugs an Android phone (USB tethering) and an iPhone into each radio")
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._hands(o):
                with o.step(f"{n}: the Android phone, tethering on: an address on rndis_host, never the default") as st:
                    def up():
                        got = _ssh_q(r, TETHER)
                        m = re.search(r"^IF (\S+) (\d+\.\d+\.\d+\.\d+/\d+)", got, re.M)
                        return (m.group(1), m.group(2), got) if m else None
                    iface, net, got = nw._owner_wait(o, f"OWNER: {n.upper()}: Android phone, USB tethering on, into "
                                                        f"USB-A", up, 900, [r], every=5.0)
                    default = re.findall(r"^default .* dev (\S+)", got, re.M)
                    out.update(iface=iface, default=default)
                    if iface in default:
                        raise Refused(f"{n}: the tethering became the default route ({default})")
                    st.confirm(f"{iface} with an address; default via {default}")
                with o.step(f"{n}: no adapter for the web page, no ETHERNET card") as st:
                    e = _eth(r)
                    try:
                        _settings(o, r, "Wireless")
                        seen = _fwalk_all(o, r)
                    finally:
                        _close_settings(r)
                    card = any(k == "dropdown" and t in ("DHCP", "Static") for k, t in seen)
                    out.update(api_present=e.get("present"), card=card)
                    if e.get("present") or card:
                        raise Refused(f"{n}: the tether taken as Ethernet (api present {e.get('present')}, card {card})")
                    st.confirm("not Ethernet")
                with o.step(f"{n}: the phone opens the radio's page at {iface}'s address") as st:
                    addr = net.split("/")[0]
                    nw._owner_wait(o, f"OWNER: on the phone open http://{addr}/ (the radio)",
                                   lambda: _tcp_from(r, net), 600, [r], every=3.0)
                    out["reached"] = True
                    st.confirm("a connection from the phone's network")
                with o.step(f"{n}: unplugged; an iPhone with Personal Hotspot: no address in a minute") as st:
                    nw._owner_wait(o, f"OWNER: {n.upper()}: unplug the Android phone", lambda: not up(), 600, [r], 5.0)
                    before = set(re.findall(r"^NET (\S+) \S", _ssh(r, TETHER), re.M))
                    nw._banner(o, f"OWNER: {n.upper()}: plug an iPhone, Personal Hotspot on (60 s)", [r])
                    time.sleep(75)
                    after = set(re.findall(r"^NET (\S+) \S", _ssh(r, TETHER), re.M))
                    out["iphone_new"] = sorted(after - before)
                    nw._owner_wait(o, f"OWNER: {n.upper()}: unplug the iPhone (then wait)", lambda: True, 5, [r], 1.0)
                    if after - before:
                        raise Refused(f"{n}: an interface with an address came with the iPhone: {sorted(after - before)}")
                    st.confirm("none")
        return True, f"Android USB tethering gave each radio an address, never the default nor Ethernet; no iPhone: " \
                     f"{res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== network-ntp-clock: the start's NTP, three tries 10 s apart, the chip, ntpd started again ====

NTP_SCRIPT = "/etc/NetworkManager/dispatcher.d/99-ntp-sync.sh"
NTP_SHIM = r"""
set -e
D=/tmp/bench_ntp; rm -rf $D; mkdir -p $D
cat > $D/ntpdate <<'EOF'
#!/bin/sh
n=$(cat /tmp/bench_ntp/n 2>/dev/null || echo 0); n=$((n + 1)); echo $n > /tmp/bench_ntp/n
echo "TRY $n $(date +%s) $*" >> /tmp/bench_ntp/tries
[ $n -le 4 ] && exit 1
exec /usr/bin/ntpdate "$@"
EOF
cat > $D/ntpq <<'EOF'
#!/bin/sh
exit 1
EOF
chmod +x $D/ntpdate $D/ntpq
sed -e "s#/usr/bin/ntpdate#$D/ntpdate#g" -e "s#ntpq #$D/ntpq #g" -e "s#/var/log/ntpdate.log#$D/log#" \
    -e "s#/var/run/ntp-sync.lock#$D/lock#" SCRIPT > $D/sync.sh
echo "NTPD_BEFORE $(pidof ntpd)"
sh $D/sync.sh wlan0 up
echo started
"""


def t_ntp_clock(o):
    """On each radio, on the owner's internet word: the last start's /var/log/ntpdate.log says NTP set the clock;
    the clock within 1 s of this computer's and the clock chip (/dev/rtc1) within 2 s of it. Then the network-up script
    itself (NetworkManager's 99-ntp-sync.sh) run from a copy whose ntpdate fails its first two tries (pool and NIST
    each) and whose ntpq finds no server: three tries 10 s apart (the shim's times), the third sets the clock, the chip
    written from it (/var/run/time-sync touched, the chip with the system clock), and ntpd started again ('ntpd has no
    time server yet: started again', a new ntpd pid). The copy logs in /tmp; nothing else of the script changed. The
    start itself (x6x00-reboot) is never made: the copy runs what a start runs"""
    H.owner_gate("internet", "the radios' clock set from NTP servers on the internet")
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the last start's ntpdate.log, the clock against this computer's, the chip") as st:
                log = _ssh(r, "tail -60 /var/log/ntpdate.log 2>/dev/null; true")
                ok_line = [x for x in log.splitlines() if re.search(r"ntpdate\[\d+\]: (adjust|step) time server", x)]
                t0 = time.time()
                got = bench.ssh(r.host, "python3 -", timeout=40, input=nw.RTC_READ_PY).split()
                t1 = time.time()
                if len(got) < 2 or got[0] == "ERR":
                    raise Refused(f"{n}: the clocks not read ({' '.join(got)[:100]})")
                sys_t, rtc_t = float(got[0]), int(got[1])
                off = sys_t - (t0 + t1) / 2
                out.update(start_lines=len(ok_line), offset_s=round(off, 2), chip_s=round(rtc_t - sys_t, 1))
                if not ok_line:
                    raise Refused(f"{n}: no 'adjust/step time server' line in ntpdate.log")
                if abs(off) > 1.0 + (t1 - t0) / 2 or abs(rtc_t - sys_t) > 2.0:
                    raise Refused(f"{n}: clock {off:+.2f} s, chip {rtc_t - sys_t:+.1f} s")
                st.confirm(f"{off:+.2f} s, chip {rtc_t - sys_t:+.1f} s")
            with o.step(f"{n}: the network-up script's copy: three tries 10 s apart, the chip, ntpd again") as st:
                ts0 = _mtime(r, "/var/run/time-sync")
                said = bench.ssh(r.host, "sh -s", timeout=40, input=NTP_SHIM.replace("SCRIPT", NTP_SCRIPT))
                before = re.search(r"NTPD_BEFORE (\d*)", said)

                def done():
                    lg = _ssh_q(r, "cat /tmp/bench_ntp/log 2>/dev/null; true")
                    return lg if ("started again" in lg or re.search(r"(adjust|step) time server", lg)) and \
                        _ssh_q(r, "flock -n /tmp/bench_ntp/lock true && echo FREE").strip() == "FREE" else None
                lg = _wait("the copy's run ended", done, 120, 3)
                tries = [(int(m.group(1)), int(m.group(2))) for m in
                         re.finditer(r"^TRY (\d+) (\d+)", _ssh(r, "cat /tmp/bench_ntp/tries 2>/dev/null; true"), re.M)]
                firsts = [t for k, t in tries if k % 2 == 1]          # each try's first call (pool)
                gaps = [b - a for a, b in zip(firsts, firsts[1:])]
                time.sleep(3)
                after = (_ssh_q(r, "pidof ntpd").split() or [""])[0]
                ts1 = _mtime(r, "/var/run/time-sync")
                got = bench.ssh(r.host, "python3 -", timeout=40, input=nw.RTC_READ_PY).split()
                chip = int(got[1]) - float(got[0]) if len(got) >= 2 and got[0] != "ERR" else None
                out.update(tries=len(firsts), gaps=gaps, set=bool(re.search(r"(adjust|step) time server", lg)),
                           restarted="started again" in lg, ntpd_new=bool(after) and (not before or
                                                                                    after != before.group(1)),
                           time_sync=ts1 > ts0, chip_after=round(chip, 1) if chip is not None else None)
                bad = []
                if len(firsts) != 3 or any(abs(g - 10) > 3 for g in gaps):
                    bad.append(f"tries {len(firsts)}, gaps {gaps} (three, 10 s apart)")
                if not out["set"]:
                    bad.append("the third try set no clock")
                if not out["restarted"] or not out["ntpd_new"]:
                    bad.append(f"ntpd not started again (said {out['restarted']}, new pid {out['ntpd_new']})")
                if not out["time_sync"] or chip is None or abs(chip) > 2.0:
                    bad.append(f"the chip: time-sync touched {out['time_sync']}, chip {out['chip_after']} s")
                if bad:
                    raise Refused(f"{n}: " + "; ".join(bad))
                st.confirm(f"3 tries {gaps} s apart, set, chip {out['chip_after']} s, ntpd started again")
        return True, f"NTP at the start and the network-up script's tries, chip and ntpd on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _ssh_q(r, "rm -rf /tmp/bench_ntp")


# ==== network-wifi-auto-retry: the access point off 25 minutes: the whole schedule, the chip restarted once ====

LOGT = re.compile(r"\((\d+(?:\.\d+)?), \+\d+\)")


def _times(log, rx):
    return [float(m.group(1)) for x in log.splitlines() if re.search(rx, x) for m in [LOGT.search(x)] if m]


def _gui_t0(r):
    """The wall clock (this computer's) the GUI log's times count from: its lines carry the seconds since the boot
    ('(368526.331, +18)' with /proc/uptime 370247 a while later, 2026-11-28)"""
    out = _ssh_q(r, "cut -d' ' -f1 /proc/uptime").split()
    try:
        return time.time() - float(out[0])
    except (ValueError, IndexError):
        return 0.0


def t_wifi_retry_long(o):
    """The owner turns the access point off for 25 minutes: both radios retry the best saved network 15 s, 30 s,
    1 min, 2 min, 5 min, then every 10 min after the first failed join (the GUI log's 'the saved networks tried again'
    / 'joining ... again', each gap within 40 %), and the chip is restarted when joins keep failing ('N joins failed
    in a row: the chip is restarted' or, with no network in sight, 'No WiFi network found for 3 minutes: the chip is
    restarted'), those for failed joins at most every 10 min. While still off the owner plugs a USB Ethernet cable
    into the X6100 for 5 minutes: no chip restart meanwhile. The access point on again: both rejoin untouched"""
    H.owner_gate("hands", "the owner turns the WiFi access point off for 25 minutes and plugs a cable for 5")
    nw = _nw()
    res = {}
    try:
        marks = {n: _log_mark(r) for n, r in _both(o)}
        with nw._hands(o), _planned(o, list(o.r), "the access point off (the owner)"):
            with o.step("the owner turns the access point off: both links go") as st:
                nw._banner(o, "OWNER: turn the WiFi access point OFF for 25 minutes (asked again to turn it on)")
                for n in o.r:
                    nw._gone(o, n, 900)
                t_off = time.time()
                st.confirm("both gone")
            with o.step("20 minutes off, then a cable into the X6100 for 5 minutes") as st:
                while time.time() - t_off < 20 * 60:
                    nw._banner(o, f"OWNER: access point OFF ({int((time.time() - t_off) / 60)} of 25 min)")
                    time.sleep(30)
                nw._banner(o, "OWNER: plug a USB Ethernet cable into the X6100 for 5 minutes, access point still OFF")
                t_cable = time.time()
                while time.time() - t_cable < 6 * 60:
                    time.sleep(30)
                t_cable_end = time.time()
                nw._banner(o, "OWNER: unplug the X6100's cable, then turn the access point ON")
                st.confirm("done")
            with o.step("the access point on: both back by themselves") as st:
                for n in o.r:
                    nw._back(o, n, "the access point on again", 1800)
                st.confirm("both back")
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the retries' gaps, the chip's restarts") as st:
                log = _log_since(r, marks[n])
                tries = _times(log, r"WiFi: (the saved networks tried again|joining .* again)")
                fails = _times(log, r"WiFi join failed")
                cyc_join = _times(log, r"joins failed in a row: the chip is restarted")
                cyc_none = _times(log, r"No WiFi network found for 3 minutes: the chip is restarted")
                gaps = [round(b - a) for a, b in zip(tries, tries[1:])]
                out.update(tries=len(tries), gaps=gaps[:8], cycles_join=len(cyc_join), cycles_none=len(cyc_none))
                bad = []
                want = [30, 60, 120, 300, 600, 600]
                if len(tries) < 6:
                    bad.append(f"{len(tries)} retries in 25 min")
                if fails and tries and abs((tries[0] - fails[0]) - 15) > 8:
                    bad.append(f"the first retry {tries[0] - fails[0]:.0f} s after the first failure (15)")
                bad += [f"gap {g} s for {w}" for g, w in zip(gaps, want) if abs(g - w) > 0.4 * w]
                if not cyc_join and not cyc_none:
                    bad.append("the chip never restarted")
                if any(b - a < 590 for a, b in zip(cyc_join, cyc_join[1:])):
                    bad.append(f"chip restarts for failed joins less than 10 min apart ({cyc_join})")
                if n == H.A:
                    # the GUI log's times are its own seconds: put on the wall clock by the GUI's start
                    t0g = _gui_t0(r)
                    in_cable = [t for t in cyc_join + cyc_none if t0g and t_cable + 60 <= t0g + t <= t_cable_end]
                    out["restarts_with_cable"] = len(in_cable)
                    if in_cable:
                        bad.append(f"the chip restarted with the cable in ({len(in_cable)})")
                if bad:
                    raise Refused(f"{n}: " + "; ".join(bad))
                st.confirm(f"gaps {gaps[:6]}, restarts {len(cyc_join)}+{len(cyc_none)}")
        return True, f"both retried on the whole schedule, the chip restarted, back by themselves: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== settings-wireless-wifi-join: the WiFi window's joins and refusals, with the owner's networks ====

def t_wifi_join_all(o):
    """On the X6100 then the X6200 the owner works APP > WiFi with their own networks (a phone hotspot will do), each
    step seen in the radio's own words: a WPA password of 7 characters refused ('A WPA password has 8 to 63
    characters'); a wrong password typed with the hand mic's digits: four tries ('try 1/4' .. 'try 4/4' in the GUI
    log), then the reason, /mnt/app_logs/wifi.txt written without it; an open network joined at once (no try counted,
    wlan0 joined to it); a WPA2/WPA3 network joined in WPA2 (nmcli: wpa-psk); one of WEP, Enterprise, OWE, WPA3-only
    or a hidden network refused with its message; the hotspot's security changed and joined again: its profile updated
    in place ('saved again, joining it', one profile for the network). The radio back on its own network after"""
    H.owner_gate("hands", "the owner joins their own test networks from each radio's WiFi window")
    nw = _nw()
    res = {}
    refusals = ("WEP", "WPA Enterprise", "Enhanced Open", "WPA3-only network", "A hidden network")
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._hands(o), _planned(o, [n], "the owner's WiFi joins"):
                t0 = time.time()
                with o.step(f"{n}: a 7-character WPA password refused") as st:
                    said = nw._owner_wait(o, f"OWNER: {n.upper()} APP>WiFi: a secured network, password 1234567, Done",
                                          lambda: next((m for m in oa.msgs_since(r, t0) if "8 to 63" in m), None),
                                          900, [r], every=2.0)
                    out["short"] = said
                    st.confirm(said)
                mark, m0 = _log_mark(r), _mtime(r, "/mnt/app_logs/wifi.txt")
                with o.step(f"{n}: a wrong password by the hand mic's digits: four tries, the reason, wifi.txt") as st:
                    nw._owner_wait(o, f"OWNER: {n.upper()}: same network, password 98765432 with the HAND MIC keys",
                                   lambda: _mtime(r, "/mnt/app_logs/wifi.txt") not in (0, m0), 1200, [r], every=8.0)
                    nw._back(o, n, "back on its own network", 900)
                    log = _log_since(r, mark)
                    tries = re.findall(r"try (\d)/4", log)
                    txt = _ssh(r, "cat /mnt/app_logs/wifi.txt")
                    out.update(tries=tries, pw_in_file="98765432" in txt)
                    if "4" not in tries or out["pw_in_file"]:
                        raise Refused(f"{n}: tries {tries}, password in wifi.txt {out['pw_in_file']}")
                    st.confirm(f"tries {tries}")
                with o.step(f"{n}: an open network joined at once") as st:
                    mark = _log_mark(r)
                    nw._owner_wait(o, f"OWNER: {n.upper()}: join an OPEN network (no password)",
                                   lambda: "WiFi state" in _log_since(r, mark) and _wifi_joined(r) and
                                   "try 1/4" not in _log_since(r, mark) and
                                   "psk" not in _ssh_q(r, "nmcli -t -f 802-11-wireless-security.key-mgmt con show "
                                                          "--active 2>/dev/null; true"), 900, [r], every=5.0)
                    out["open"] = True
                    st.confirm("joined, no password")
                with o.step(f"{n}: a WPA2/WPA3 network joined in WPA2") as st:
                    km = nw._owner_wait(o, f"OWNER: {n.upper()}: join a WPA2/WPA3 (mixed) network",
                                        lambda: (lambda k: k if "wpa-psk" in k else None)(
                                            _ssh_q(r, "nmcli -t -f 802-11-wireless-security.key-mgmt con show --active "
                                                      "2>/dev/null; true")), 900, [r], every=5.0)
                    out["mixed"] = km.strip()[:30]
                    st.confirm(out["mixed"])
                with o.step(f"{n}: a WEP, Enterprise, OWE, WPA3-only or hidden network refused with its message") as st:
                    t1 = time.time()
                    said = nw._owner_wait(o, f"OWNER: {n.upper()}: try a WEP/Enterprise/OWE/WPA3-only/hidden network",
                                          lambda: next((m for m in oa.msgs_since(r, t1) if any(x in m for x in
                                                                                             refusals)), None),
                                          1200, [r], every=2.0)
                    out["refused"] = said
                    st.confirm(said)
                with o.step(f"{n}: the hotspot's security changed and joined again: its profile updated") as st:
                    mark = _log_mark(r)
                    nw._owner_wait(o, f"OWNER: change your hotspot's security (open<->WPA2), join it again from "
                                      f"{n.upper()}", lambda: "saved again, joining it" in _log_since(r, mark) and
                                   _wifi_joined(r), 1800, [r], every=8.0)
                    out["updated"] = True
                    st.confirm("saved again, joined")
                with o.step(f"{n}: back on its own network") as st:
                    nw._owner_wait(o, f"OWNER: {n.upper()}: join your usual network again",
                                   lambda: (nw._back(o, n, "its own network", 30) or True), 1800, [r], every=10.0)
                    st.confirm("back")
        return True, f"the WiFi window's joins and refusals on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== settings-wireless-wifi-static: a saved network's Static address and DHCP again ====

def t_wifi_static(o):
    """On each radio in turn, on the owner's word (it changes how the radio joins its network): GET /api/network/wifi
    lists the saved networks with their address mode; the one joined set Static to the address, prefix, gateway and
    DNS it has now (POST /api/network/wifi by its uuid): it rejoins within seconds at the same address, nmcli's profile
    manual, GET shows it static; then DHCP again: rejoined, nmcli auto, GET dhcp"""
    H.owner_gate("hands", "each radio's saved WiFi network set to a static address and back (someone at the radio)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            code, d = _web(r, "/api/network/wifi")
            nets = d.get("nets", []) if isinstance(d, dict) else []
            act = next((x for x in nets if x.get("active")), None)
            if code != 200 or not act:
                raise Refused(f"{n}: GET /api/network/wifi {code}: no network joined ({len(nets)} saved)")
            if not act.get("dhcp"):
                raise Refused(f"{n}: its network is Static already: left as it is")
            ipa = _ssh(r, "ip -4 addr show wlan0; ip route show default; grep nameserver /etc/resolv.conf | head -1")
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/(\d+)", ipa)
            gw = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", ipa)
            dns = re.search(r"nameserver (\d+\.\d+\.\d+\.\d+)", ipa)
            if not m or not gw:
                raise Refused(f"{n}: wlan0's address or gateway not read")
            body = {"uuid": act["uuid"], "dhcp": False, "ip": m.group(1), "mask": "/" + m.group(2),
                    "gw": gw.group(1), "dns": dns.group(1) if dns else gw.group(1)}
            out["nets"] = len(nets)
            try:
                with _planned(o, [n], "its WiFi rejoined with a static address"):
                    with o.step(f"{n}: Static at the address it has: rejoined, nmcli manual, GET static") as st:
                        code, ans = _web(r, "/api/network/wifi", "POST", body, by_ip=True, timeout=40)
                        if code != 200:
                            raise Refused(f"{n}: Static refused: {code} {ans}")
                        _reconnect(o, n, "rejoined with its static address", 240)
                        meth = _ssh(r, f"nmcli -t -f ipv4.method con show {act['uuid']}")
                        code, d2 = _web(r, "/api/network/wifi")
                        a2 = next((x for x in d2.get("nets", []) if x.get("uuid") == act["uuid"]), {}) \
                            if isinstance(d2, dict) else {}
                        out["static"] = {"method": meth.strip(), "dhcp": a2.get("dhcp"), "ip": a2.get("ip") == m.group(1)}
                        if "manual" not in meth or a2.get("dhcp") or not out["static"]["ip"]:
                            raise Refused(f"{n}: after Static: {out['static']}")
                        st.confirm(str(out["static"]))
            finally:
                with _planned(o, [n], "its WiFi rejoined with DHCP"):
                    with o.step(f"{n}: DHCP again: rejoined, nmcli auto") as st:
                        _web(r, "/api/network/wifi", "POST", {"uuid": act["uuid"], "dhcp": True, "ip": "", "mask": "",
                                                              "gw": "", "dns": ""}, by_ip=True, timeout=40)
                        _reconnect(o, n, "rejoined with DHCP", 300)
                        meth = _ssh(r, f"nmcli -t -f ipv4.method con show {act['uuid']}")
                        out["dhcp_again"] = meth.strip()
                        if "auto" not in meth:
                            raise Refused(f"{n}: nmcli's method {meth.strip()!r} after DHCP")
                        st.confirm(meth.strip())
        return True, f"a saved network Static at its address and DHCP again on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ==== settings-wireless-network-name: the name, <name>.local, its Settings card, changed and put back ====

def t_network_name(o):
    """On each radio (owner_ok_hostname: the bench reaches each radio by its name): GET /api/hostname, the running
    hostname and /mnt/hostname.conf agree (x6100 / x6200 when the file is not there); <name>.local found from this
    computer at the radio's address; Settings > Wireless > NETWORK NAME's button names it and its 'Reachable as' row
    says <name>.local. Renamed NAME-test (POST /api/hostname by address): the card says the new name, NAME-test.local
    found; the name put back and found again, /mnt/hostname.conf byte for byte"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_hostname")):
        raise Refused("needs the owner's word: each radio renamed for a minute (owner_ok_hostname not there)")
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            ip = nw._ip(r)
            with o.step(f"{n}: the name three ways, found by mDNS") as st:
                code, d = _web(r, "/api/hostname", by_ip=True)
                name0 = d.get("name") if isinstance(d, dict) else None
                host = _ssh(r, "hostname").strip()
                conf = _ssh(r, "cat /mnt/hostname.conf 2>/dev/null; true").strip()
                out.update(api=name0 == host, conf=conf or "(default)")
                if not name0 or name0 != host or (conf and conf != name0) or (not conf and name0 != _model(n)):
                    raise Refused(f"{n}: the web {name0!r}, hostname {host!r}, hostname.conf {conf!r}")
                if nw._resolves(f"{name0}.local", 20) != ip:
                    raise Refused(f"{n}: {name0}.local not found at the radio's address")
                st.confirm(f"{name0}, {name0}.local found")
            with o.step(f"{n}: Settings > Wireless > NETWORK NAME: its button and 'Reachable as'") as st:
                try:
                    _settings(o, r, "Wireless")
                    _fwalk(o, r, lambda f: f.get("kind") == "button" and _ftext(f) == name0, f"the button {name0!r}")
                    p = oa.shot(o, r, "network name card")
                    txt = oa.ocr(p, box=PAGE_BOX, psm=6, scale=2)
                    # its row read on its own too: the page's last row, left out of the page's read (12-04: 'Reachable
                    # as' and no more), the slashed 0 read 4 or 8 ('x6184. local'): the font's look-alikes
                    row = oa.ocr(p, box=REACH_BOX, psm=7, scale=3)
                finally:
                    _close_settings(r)
                out["reachable"] = oa.squash(f"{name0}.local") in oa.squash(txt) or oa.ocr_alike(row, f"{name0}.local")
                txt += " | " + row
                if not out["reachable"]:
                    raise Refused(f"{n}: 'Reachable as' not read as {name0}.local ({' '.join(txt.split())[:100]!r})")
                st.confirm("named")
            new = name0[:27] + "-test"
            with oa.file_kept(r, "/mnt/hostname.conf"):
                with _planned(o, [n], "its network name changed for a minute"):
                    try:
                        with o.step(f"{n}: renamed {new!r}: the card, {new}.local found") as st:
                            nw._name_set(r, new)
                            got = nw._resolves(f"{new}.local", 30)
                            try:
                                _settings(o, r, "Wireless")
                                _fwalk(o, r, lambda f: f.get("kind") == "button" and _ftext(f) == new, f"the button {new!r}")
                            finally:
                                _close_settings(r)
                            if got != ip:
                                raise Refused(f"{n}: {new}.local found as {got}")
                            st.confirm("taken")
                    finally:
                        with o.step(f"{n}: the name put back, found again") as st:
                            try:
                                nw._name_set(r, name0)
                            except Refused:
                                subprocess.run(["ssh", "-4", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o",
                                                "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                                                f"root@{ip}", f"x6100-hostname set {name0}"], capture_output=True,
                                               timeout=60)
                            if nw._resolves(r.host, 40) != ip:
                                raise Refused(f"{n}: {r.host} not found again")
                            st.confirm("found again")
        return True, f"the network name read, shown, changed and put back on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ==== Tailscale: Settings > Wireless's card whole, the login by the QR code and the web; the download; the name ====

def _ts(r):
    code, d = _web(r, "/api/tailscale")
    return d if code == 200 and isinstance(d, dict) else {}


def _ts_post(r, action):
    code, d = _web(r, "/api/tailscale", "POST", {"action": action}, timeout=40)
    if code != 200:
        raise Refused(f"{r.name}: Tailscale {action}: {code} {str(d)[:120]}")
    return d


def _ts_status_ssh(r):
    return dict(x.split("=", 1) for x in _ssh(r, "x6100-tailscale status").splitlines() if "=" in x)


def _qr_url(path):
    """The URL in a QR code on a picture (OpenCV's detector, else zbarimg), or None when neither reads one"""
    try:
        import cv2
        im = cv2.imread(path)
        if im is not None:
            for scale in (1, 2):
                big = cv2.resize(im, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST) if scale > 1 else im
                txt, _, _ = cv2.QRCodeDetector().detectAndDecode(big)
                if txt:
                    return txt
    except ImportError:
        pass
    import shutil
    z = shutil.which("zbarimg")
    if z and path:
        out = subprocess.run([z, "-q", "--raw", path], capture_output=True, text=True, timeout=30).stdout.strip()
        return out or None
    return None


def _ts_card_text(o, r, label):
    """Settings > Wireless with the TAILSCALE card's Funnel switch in view: the page's text"""
    _settings(o, r, "Wireless")
    try:
        _fwalk(o, r, lambda f: "Log out" in _ftext(f), "the TAILSCALE card's Log out", 60)
        return _page_text(o, r, label)
    finally:
        _close_settings(r)


def t_ts_wireless(o):
    """Settings > Wireless > TAILSCALE whole, on each radio connected to the owner's tailnet (the owner turns it on and
    logs in first when it is not): the web's state, name and 100.x address as x6100-tailscale status says them, and
    the card's Status 'Connected', the name and the address read off the page; Off: tailscaled stopped, the card Off;
    On: connected again with the same name (the login kept); Funnel on: the web's Public address
    https://<name>/panel, the card's Public row; Funnel off. Then Log out on the radio (the card's button, twice): the
    web 'Waiting for your login' with a login link, the card's QR code read off a picture names the same link; the
    owner logs in, by the QR code on the X6100 and by the web page's link on the X6200: Connected with the ts.net name
    and a 100.x address again. Funnel put back as found"""
    H.owner_gate("internet", "Tailscale on the owner's tailnet")
    H.owner_gate("hands", "the owner logs each radio in to Tailscale again (QR code on the X6100, the web link on the X6200)")
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._hands(o):
                d = nw._owner_wait(o, f"OWNER: {n.upper()}: Tailscale on and logged in (Settings > Wireless)",
                                   lambda: (lambda t: t if t.get("state") == "running" else None)(_ts(r)), 1800, [r], 5.0)
            fun0 = bool(d.get("funnel_wanted"))
            try:
                with o.step(f"{n}: the web, x6100-tailscale status and the card agree: Connected, name, address") as st:
                    sh = _ts_status_ssh(r)
                    name, ip = d.get("name", ""), d.get("ip", "")
                    out.update(name=bool(name.endswith(".ts.net")), ip=ip.startswith("100."))
                    if (sh.get("name"), sh.get("ip"), sh.get("state")) != (name, ip, "running"):
                        raise Refused(f"{n}: the web and the helper differ ({sh.get('state')})")
                    txt = _ts_card_text(o, r, "tailscale card connected")
                    short = name.split(".")[0]
                    seen = {"connected": _words(txt, "Connected"), "name": oa.squash(short) in oa.squash(txt),
                            "address": _ocr_number(ip, txt)}
                    out["card"] = seen
                    if not all(seen.values()) or not out["name"] or not out["ip"]:
                        raise Refused(f"{n}: the card read {seen}; name ts.net {out['name']}, 100.x {out['ip']}")
                    st.confirm("Connected, the name and the address on the card")
                with o.step(f"{n}: Off: tailscaled stopped, the card Off; On: the same name again") as st:
                    _ts_post(r, "off")
                    _wait("Tailscale off", lambda: _ts(r).get("state") == "off" and not _ssh_q(r, "pidof tailscaled")
                          .strip(), 60, 2)
                    txt = _ts_card_text(o, r, "tailscale card off")
                    _ts_post(r, "on")
                    d2 = _wait("connected again", lambda: (lambda t: t if t.get("state") == "running" else None)(_ts(r)),
                               180, 3)
                    out["off_on"] = {"card_off": _words(txt, "Off"), "same_name": d2.get("name") == name}
                    if not all(out["off_on"].values()):
                        raise Refused(f"{n}: off and on: {out['off_on']}")
                    st.confirm(str(out["off_on"]))
                with o.step(f"{n}: Funnel on: the Public address on the web and the card; off") as st:
                    _ts_post(r, "funnel_on")
                    t3 = nw._owner_wait(o, f"OWNER: allow Funnel for {n.upper()} on the tailnet if it asks",
                                        lambda: (lambda t: t if t.get("funnel") == "on" and t.get("public") else None)(
                                            _ts(r)), 900, [r], 5.0)
                    txt = _ts_card_text(o, r, "tailscale card funnel")
                    out["funnel"] = {"public": t3.get("public", "").startswith("https://"),
                                     "card": oa.squash(short) in oa.squash(txt) and _words(txt, "Public")}
                    _ts_post(r, "funnel_off")
                    if not all(out["funnel"].values()):
                        raise Refused(f"{n}: Funnel: {out['funnel']}")
                    st.confirm(str(out["funnel"]))
                with o.step(f"{n}: Log out on the radio: the login link, the card's QR code names it") as st:
                    _settings(o, r, "Wireless")
                    try:
                        _fwalk(o, r, lambda f: "Log out" in _ftext(f), "the Log out button", 60)
                        _mfk(r)
                        time.sleep(1.5)
                        if _ts(r).get("state") == "running":
                            _mfk(r)             # the second press confirms
                        t4 = _wait("the login asked", lambda: (lambda t: t if t.get("state") == "login" and t.get("url")
                                                               else None)(_ts(r)), 120, 3)
                        time.sleep(2)
                        p = oa.shot(o, r, "tailscale QR code")
                    finally:
                        _close_settings(r)
                    qr = _qr_url(p)
                    out["qr"] = qr == t4.get("url") if qr else None
                    if qr is not None and qr != t4.get("url"):
                        raise Refused(f"{n}: the QR code names another link than the web's")
                    st.confirm("the QR code read, the web's link" if qr else "the QR code shown (no reader on this "
                                                                             "computer: in the picture)")
                with o.step(f"{n}: the owner logs in ({'the QR code' if n == H.A else 'the web page link'}): "
                            f"Connected, ts.net name, 100.x") as st:
                    with nw._hands(o):
                        how = "scan the QR code on the radio" if n == H.A else "open the web Tailscale page's login link"
                        t5 = nw._owner_wait(o, f"OWNER: {n.upper()}: log in to Tailscale: {how}",
                                            lambda: (lambda t: t if t.get("state") == "running" else None)(_ts(r)),
                                            1800, [r], 5.0)
                    out["login"] = {"name": t5.get("name", "").endswith(".ts.net"),
                                    "ip": t5.get("ip", "").startswith("100.")}
                    if not all(out["login"].values()):
                        raise Refused(f"{n}: after the login: {out['login']}")
                    st.confirm(str(out["login"]))
            finally:
                if fun0 and _ts(r).get("state") == "running":
                    _ts_post(r, "funnel_on")
        if any(v.get("qr") is None for v in res.values()):
            return None, f"Tailscale's card whole on both, the QR codes in the pictures to look at (no QR reader " \
                         f"here): {res}", res
        return True, f"Tailscale's card, Off/On, Funnel, Log out with its QR code and the logins on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


def t_ts_download(o):
    """On each radio in turn, on the owner's internet word: Tailscale's program taken aside (/mnt/tailscale/tailscaled
    moved to /mnt/bench_backups, Tailscale off first when on) and Tailscale turned on (POST /api/tailscale on): the web
    says 'Downloading Tailscale: N %'; past 15 % the supervisor is killed (a break), the part left
    (download-<version>.part); turned on again: the download goes on from there (the part never smaller, the first
    percentage after it not below the one before), then 'Waiting for your login' (or Connected, a login kept);
    /mnt/tailscale/tailscaled's SHA-256 the helper's pinned one. Put back: Tailscale as found (on, logged in, or
    off), the program as found (the one taken aside, or none)"""
    H.owner_gate("internet", "Tailscale's 37 MB downloaded again on each radio")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d0 = _ts(r)
            was_on = bool(d0.get("enabled"))
            ver = re.search(r'^VERSION = "([\d.]+)"', _ssh(r, "grep '^VERSION = ' /usr/sbin/x6100-tailscale"), re.M)
            pin = re.search(r'^BIN_SHA256 = "([0-9a-f]{64})"', _ssh(r, "grep '^BIN_SHA256' /usr/sbin/x6100-tailscale"),
                            re.M)
            if not ver or not pin:
                raise Refused(f"{n}: the helper's version or pinned SHA-256 not read")
            part = f"/mnt/tailscale/download-{ver.group(1)}.part"
            had = "YES" in _ssh(r, "[ -f /mnt/tailscale/tailscaled ] && echo YES; true")
            try:
                with o.step(f"{n}: Tailscale off, its program aside, on: Downloading") as st:
                    if was_on:
                        _ts_post(r, "off")
                        _wait("off", lambda: _ts(r).get("state") == "off", 60, 2)
                    _ssh(r, f"mkdir -p {BK}; [ -f /mnt/tailscale/tailscaled ] && mv /mnt/tailscale/tailscaled "
                            f"{BK}/tailscaled.bench; rm -f /mnt/tailscale/*.part; true")
                    _ts_post(r, "on")
                    pct = _wait("the download past 15 %", lambda: (lambda t: int(t.get("pct", 0)) if t.get("state") ==
                                "download" and int(t.get("pct", 0)) >= 15 else None)(_ts(r)), 600, 2)
                    st.confirm(f"{pct} %")
                with o.step(f"{n}: the supervisor killed mid-download; on again: it goes on from the part") as st:
                    _ssh(r, "kill -9 $(cat /run/tailscale/lock 2>/dev/null) 2>/dev/null; true")
                    time.sleep(2)
                    size1 = int((_ssh(r, f"wc -c < {part} 2>/dev/null || echo 0").strip() or 0))
                    pct1 = size1 * 100 // 36970941
                    _ts_post(r, "on")
                    first = _wait("the download again", lambda: (lambda t: int(t.get("pct", -1)) if t.get("state") ==
                                  "download" else None)(_ts(r)), 120, 1)
                    sizes = []
                    end = time.time() + 900
                    while time.time() < end:
                        t = _ts(r)
                        sz = int((_ssh_q(r, f"wc -c < {part} 2>/dev/null || echo 0").strip() or 0))
                        if sz:
                            sizes.append(sz)
                        if t.get("state") in ("login", "running", "starting", "approval"):
                            break
                        time.sleep(3)
                    out.update(part_at_break=size1, pct_at_break=pct1, first_pct_after=first,
                               smallest_after=min(sizes) if sizes else None)
                    if size1 <= 0:
                        raise Refused(f"{n}: no part left by the break")
                    if first < pct1 - 1 or (sizes and min(sizes) < size1):
                        raise Refused(f"{n}: the download started over ({pct1} % at the break, {first} % after, the "
                                      f"part {min(sizes) if sizes else '?'} < {size1})")
                    st.confirm(f"{pct1} % at the break, {first} % after")
                with o.step(f"{n}: 'Waiting for your login' (or Connected); tailscaled's SHA-256 the pinned one") as st:
                    t = _wait("the login asked or connected", lambda: (lambda x: x if x.get("state") in ("login",
                              "running") else None)(_ts(r)), 300, 3)
                    sha = _ssh(r, "sha256sum /mnt/tailscale/tailscaled").split()[0]
                    out.update(state=t.get("state"), text=t.get("text"), sha=sha == pin.group(1))
                    if not out["sha"]:
                        raise Refused(f"{n}: tailscaled's SHA-256 not the pinned one")
                    if t.get("state") == "login" and "login" not in str(t.get("text", "")).lower():
                        raise Refused(f"{n}: the web says {t.get('text')!r}")
                    st.confirm(f"{t.get('text')}, SHA-256 the pinned one")
            finally:
                if not was_on:
                    try:
                        _ts_post(r, "off")
                        _wait("off again", lambda: _ts(r).get("state") == "off", 60, 2)
                    except CATCH:
                        pass
                if had:
                    _ssh_q(r, f"[ -f {BK}/tailscaled.bench ] && [ ! -f /mnt/tailscale/tailscaled ] && mv "
                              f"{BK}/tailscaled.bench /mnt/tailscale/tailscaled; rm -f {BK}/tailscaled.bench", 60)
                else:
                    _ssh_q(r, f"rm -f /mnt/tailscale/tailscaled /mnt/tailscale/*.part {BK}/tailscaled.bench", 60)
                if was_on:
                    try:
                        _wait("as found: on", lambda: _ts(r).get("state") in ("running", "login"), 180, 3)
                    except CATCH:
                        o.st.ev(f"{n}: Tailscale not back as found", "bad")
        return True, f"Tailscale downloaded, resumed after a break, checked against its pin on both: {res}", res
    except CATCH as e:
        return False, _err(e), res


def t_ts_name_follows(o):
    """On each radio connected to the tailnet (owner_ok_hostname: renamed a minute): POST /api/hostname NAME-test (by
    address): the web's Tailscale name becomes NAME-test.<tailnet>.ts.net within 90 s; the name put back: the ts.net
    name back too, <name>.local found again"""
    H.owner_gate("internet", "Tailscale connected on the radios")
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_hostname")):
        raise Refused("needs the owner's word: each radio renamed for a minute (owner_ok_hostname not there)")
    nw = _nw()
    _nw()._ts_gate(o)
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            ip = nw._ip(r)
            code, d = _web(r, "/api/hostname", by_ip=True)
            name0 = d.get("name") if isinstance(d, dict) else None
            ts0 = _web(r, "/api/tailscale", by_ip=True)[1].get("name", "")
            if not name0 or not ts0:
                raise Refused(f"{n}: its name or Tailscale name not read")
            new = name0[:27] + "-test"
            with oa.file_kept(r, "/mnt/hostname.conf"), _planned(o, [n], "renamed a minute"):
                try:
                    with o.step(f"{n}: renamed: the ts.net name follows") as st:
                        nw._name_set(r, new)
                        got = _wait("the ts.net name follows", lambda: (lambda t: t if t.lower().startswith(
                            new.lower() + ".") else None)(_web(r, "/api/tailscale", by_ip=True)[1].get("name", "")), 90, 3)
                        out["renamed"] = got.split(".")[0]
                        st.confirm(out["renamed"])
                finally:
                    with o.step(f"{n}: the name put back: the ts.net name back") as st:
                        nw._name_set(r, name0)
                        _wait("the ts.net name back", lambda: _web(r, "/api/tailscale", by_ip=True)[1].get("name", "")
                              .lower().startswith(name0.lower() + "."), 120, 3)
                        if nw._resolves(r.host, 40) != ip:
                            raise Refused(f"{n}: {r.host} not found again")
                        st.confirm("back")
        return True, f"the network name went to Tailscale and back on both: {res}", res
    except CATCH as e:
        return False, _err(e), res


# ==== The updater: the start loop's step back, by hand, the card image level, the check, the daily look ====

UPD_STATE = "/var/lib/x6100-update"
UPD_KEEP = f"{BK}/x6100-update-state"
TEST_FILE = "/usr/share/x6100/bench_rollback_test.txt"

MK_BUNDLE = r'''
import hashlib, io, json, os, subprocess, tarfile, time
model = "x6200" if b"xiegu,x6200" in open("/proc/device-tree/compatible", "rb").read() else "x6100"
run = open("/usr/share/x6100/app-version").read().strip()
ver = run + "-bench"
files = {"%(test)s": b"bench rollback test\n", "/usr/share/x6100/app-version": (ver + "\n").encode()}
ent = [{"path": p, "sha256": hashlib.sha256(d).hexdigest(), "size": len(d), "mode": "644"} for p, d in files.items()]
man = {"product": "GoldCorpHF", "model": model, "version": ver, "files": ent}
os.makedirs("/tmp/bench_upd", exist_ok=True)
with tarfile.open("/tmp/bench_upd/bundle.tar", "w") as t:     # no zlib in the radios' python: the system's gzip
    for name, data in [("manifest.json", json.dumps(man).encode())] + [("files" + p, d) for p, d in files.items()]:
        ti = tarfile.TarInfo(name); ti.size = len(data); ti.mode = 0o644; ti.mtime = int(time.time())
        t.addfile(ti, io.BytesIO(data))
with open("/tmp/bench_upd/bundle.tar.gz", "wb") as f:
    subprocess.run(["gzip", "-c", "/tmp/bench_upd/bundle.tar"], stdout=f, check=True)
os.remove("/tmp/bench_upd/bundle.tar")
print("RESULT " + json.dumps({"from": run, "version": ver, "model": model}))
''' % {"test": TEST_FILE}


def _upd_keep(r):
    """The radio's own update state (journal, last, pending, the previous files) kept in /mnt/bench_backups"""
    _ssh(r, f"mkdir -p {BK} && rm -rf {UPD_KEEP} && cp -a {UPD_STATE} {UPD_KEEP} && echo ok", 300)


def _upd_back(r):
    """The update state put back as kept, the test's file and bundle gone"""
    _ssh_q(r, f"[ -d {UPD_KEEP} ] && rm -rf {UPD_STATE} && cp -a {UPD_KEEP} {UPD_STATE} && rm -rf {UPD_KEEP}; "
              f"rm -f {TEST_FILE}; rm -rf /tmp/bench_upd", 300)


def _upd_install_test(o, n, r, reconnect=True):
    """The test bundle made and installed (the GUI and the web server restart: planned; reconnected unless asked not
    to: the start loop's case kills that GUI before its minute is up): its versions"""
    if _upd_status(r).get("pending"):
        raise Refused(f"{n}: an install is pending already")
    v = _result(_py(r, MK_BUNDLE))
    with _planned(o, [n], "the test bundle installed (the GUI restarts)"):
        out = _ssh(r, "x6100-update install /tmp/bench_upd/bundle.tar.gz", 300).strip()
        if not out.startswith("ok"):
            raise Refused(f"{n}: the test bundle not installed: {out[-160:]!r}")
        time.sleep(4)
        if reconnect:
            _reconnect(o, n, "the test bundle's GUI up")
    st = _upd_status(r)
    if st.get("running") != v["version"] or not st.get("pending"):
        raise Refused(f"{n}: after the install: running {st.get('running')}, pending {st.get('pending')}")
    return v


def _err_colour(page):
    return page.evaluate("(() => { const e = document.getElementById('last'); if (!e) return ['', '']; const p = "
                         "document.createElement('span'); p.style.color = 'var(--err)'; document.body.appendChild(p); "
                         "const c = getComputedStyle(p).color; p.remove(); return [getComputedStyle(e).color, c]; })()")


def _web_last(r):
    """The web Update page's last line: (its text, its colour, the theme's error colour)"""
    nw = _nw()
    with nw._page(r, "/update", token=False) as (page, _ctx):
        txt = nw._wait_page(page, "the last line", "(() => { const e = document.getElementById('last'); return e ? "
                            "e.innerText.trim() : ''; })()", 20)
        col, err = _err_colour(page)
    return txt, col, err


def t_upd_auto_rollback(o):
    """On each radio in turn, on the owner's word: its update state kept in /mnt/bench_backups; a test bundle made on
    the radio (one test file and the version file, '<version>-bench') installed: pending. The GUI killed within 60 s
    of each of three starts (the start loop starts it again each time): at the fourth start x6100-update boot-check
    puts the previous version back: `x6100-update status` running the version before, last.reason 'starts', its text
    'taken back to v<version>: it did not stay up a minute in 3 starts'; the test file gone; the GUI says it once at
    its start (last.json's shown set, the message on the screen); the web Update page's last line says it in the
    theme's error colour. The update state put back as kept"""
    H.owner_gate("hands", "a test version installed on each radio and its GUI killed three times (someone at the radio)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            _upd_keep(r)
            try:
                with _planned(o, [n], "the test version installed, its GUI killed three times (the start loop's step "
                                      "back)"):
                    with o.step(f"{n}: the test bundle installed: pending") as st:
                        v = _upd_install_test(o, n, r, reconnect=False)
                        st.confirm(f"{v['version']} pending")
                    with o.step(f"{n}: the GUI killed within 60 s of three starts; the fourth: the version before") \
                            as st:
                        pids = []
                        for k in range(3):
                            pid = _wait(f"GUI start {k + 1}", lambda: (lambda p: p if p and p not in pids else None)(
                                (_ssh_q(r, "pidof x6100_gui").split() or [""])[0]), 90, 1)
                            pids.append(pid)
                            time.sleep(10)
                            _ssh_q(r, f"kill {pid}")
                        _wait("the GUI after the step back", lambda: (lambda p: p if p and p not in pids else None)(
                            (_ssh_q(r, "pidof x6100_gui").split() or [""])[0]), 120, 1)
                        t_start = time.time()
                        _reconnect(o, n, "the version before up")
                        sts = _upd_status(r)
                        last = sts.get("last") or {}
                        out.update(running=sts.get("running"), reason=last.get("reason"), text=last.get("text"),
                                   test_file="YES" in _ssh(r, f"[ -e {TEST_FILE} ] && echo YES; true"))
                        if sts.get("running") != v["from"] or last.get("reason") != "starts" or out["test_file"]:
                            raise Refused(f"{n}: after three starts: {out}")
                        if "did not stay up a minute in 3 starts" not in str(last.get("text")):
                            raise Refused(f"{n}: last.json's sentence {last.get('text')!r}")
                        st.confirm(last.get("text"))
                with o.step(f"{n}: said once at the start; the web's last line in the error colour") as st:
                    said = _wait("last.json's shown", lambda: (_upd_status(r).get("last") or {}).get("shown"), 60, 2)
                    msgs = [m for m in oa.msgs_since(r, t_start - 30) if "taken back" in m]
                    txt, col, err = _web_last(r)
                    out.update(shown=bool(said), on_screen=msgs[:1], web=txt[:100], red=col == err)
                    if "taken back to" not in txt or col != err:
                        raise Refused(f"{n}: the web's last line {txt[:80]!r} in {col} (the error colour {err})")
                    st.confirm(f"shown {bool(said)}, screen {msgs[:1]}, web in {col}")
            finally:
                _upd_back(r)
        return True, f"the start loop took the test version back after three starts on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def _boot_zimage_sha(r):
    """The SD card's boot partition's zImage SHA-256 (the partition mounted read only where it is not mounted)"""
    return _ssh(r, "m=$(grep '^/dev/mmcblk0p1 ' /proc/mounts | cut -d' ' -f2); if [ -n \"$m\" ]; then sha256sum "
                   "$m/zImage; else mkdir -p /tmp/bench_boot && mount -o ro /dev/mmcblk0p1 /tmp/bench_boot && sha256sum "
                   "/tmp/bench_boot/zImage; umount /tmp/bench_boot; fi", 60).split()[0]


def t_upd_manual_rollback(o):
    """On each radio in turn, on the owner's word: its update state kept; the test bundle installed (pending); the
    SD card's zImage SHA-256 read; POST /api/update/rollback (the web Update page's button): the version before back
    (the GUI restarted by it), last.reason 'hand' and 'taken back ... by hand'; the test file gone; the zImage the
    same (the step back never touches the card's kernel or U-Boot). The update state put back as kept"""
    H.owner_gate("hands", "a test version installed on each radio and taken back by hand (someone at the radio)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            _upd_keep(r)
            try:
                with o.step(f"{n}: the test bundle installed; the card's zImage read") as st:
                    v = _upd_install_test(o, n, r)
                    z0 = _boot_zimage_sha(r)
                    st.confirm(f"{v['version']} pending, zImage {z0[:12]}")
                with o.step(f"{n}: POST /api/update/rollback: the version before, 'by hand', zImage the same") as st:
                    with _planned(o, [n], "taken back by hand (the GUI restarts)"):
                        code, ans = _web(r, "/api/update/rollback", "POST", {}, timeout=40)
                        if code != 200:
                            raise Refused(f"{n}: rollback refused: {code} {str(ans)[:100]}")
                        _wait("the version before", lambda: _upd_status(r).get("running") == v["from"], 180, 3)
                        time.sleep(8)
                        _reconnect(o, n, "after the step back by hand")
                    sts = _upd_status(r)
                    last = sts.get("last") or {}
                    z1 = _boot_zimage_sha(r)
                    code, web = _web(r, "/api/update")
                    out.update(reason=last.get("reason"), text=last.get("text"), zimage_same=z1 == z0,
                               test_file="YES" in _ssh(r, f"[ -e {TEST_FILE} ] && echo YES; true"),
                               web_reason=((web.get("last") or {}).get("reason") if isinstance(web, dict) else None))
                    if last.get("reason") != "hand" or "by hand" not in str(last.get("text")) or out["test_file"] or \
                            not out["zimage_same"] or out["web_reason"] != "hand":
                        raise Refused(f"{n}: {out}")
                    st.confirm(last.get("text"))
            finally:
                _upd_back(r)
        return True, f"taken back by hand on both, the card's kernel untouched: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


IMG_FAKE = r'''
import json, re
model = "x6200" if b"xiegu,x6200" in open("/proc/device-tree/compatible", "rb").read() else "x6100"
stamp = 1
for ln in open("/etc/openx6x00-image").read().splitlines() if __import__("os").path.exists("/etc/openx6x00-image") else []:
    if ln.startswith("level=") and ln[6:].strip().isdigit():
        stamp = int(ln[6:])
try:
    boot = int(open("/var/lib/x6100-update/boot-level").read().strip() or 0)
except Exception:
    boot = 0
real = open("/usr/share/x6100/image-required").read()
have = max(stamp, boot)
lines = [ln for ln in real.splitlines() if not re.match(r"^%s(-boot)?\s" % model, ln)]
open("/tmp/bench_imgreq_need", "w").write("\n".join(lines + ["%s %d bench test level" % (model, have + 1)]) + "\n")
open("/tmp/bench_imgreq_boot", "w").write("\n".join(lines + ["%s %d bench test level" % (model, have + 1),
                                                               "%s-boot %d kernel" % (model, have + 1)]) + "\n")
print("RESULT " + json.dumps({"model": model, "stamp": stamp, "boot": boot, "have": have}))
'''

IMG_ROUTE = r'''
import importlib.machinery, importlib.util, json, os, re, tempfile
spec = importlib.util.spec_from_loader("upd", importlib.machinery.SourceFileLoader("upd", "/usr/sbin/x6100-update"))
u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
T = tempfile.mkdtemp(prefix="bench_img_", dir="/tmp")
u.BOOT_LEVEL = os.path.join(T, "boot-level")
u.IMAGE_REQUIRED = "/tmp/bench_imgreq_boot"
out = {"route": u.image_state()}
# the level the fake's '-boot ... kernel' line asks for: one over the higher of the stamp and the radio's boot-level
# (12-04: the X6100's boot-level 3 over its stamp 2; the stamp's + 1 reached 3, short of the 4 asked)
u.set_boot_level(max(int(x) for x in re.findall(r"^\S+-boot (\d+) kernel", open(u.IMAGE_REQUIRED).read(), re.M)))
out["reached"] = u.image_state()
print("RESULT " + json.dumps(out))
'''


def t_upd_card_level(o):
    """On each radio: the card image levels as they are (/etc/openx6x00-image, image-required, boot-level): equal,
    `x6100-update status` and GET /api/update say no new card image, Settings > Info > Update has none. Then a copy of
    image-required wanting one level more ('bench test level') bound over it (a bind mount, undone after): status and
    the web carry needed and the note, Settings > Info > Update says 'New card image for this version: bench test
    level'; the GUI started again (planned): the notice 'New card image out: Settings > Info' (or Multi-Boot's) once,
    /mnt/.image-notice naming the version, and not at the next start. A level a '<model>-boot <level> kernel' line
    reaches: status names the kernel instead (image.boot), and once the boot-level is reached (the updater's own
    code, its boot-level in /tmp) nothing is needed. Unmounted: equal again; /mnt/.image-notice put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            lv = _result(_py(r, IMG_FAKE))
            out["levels"] = lv
            with o.step(f"{n}: equal levels: nothing said") as st:
                im = _upd_status(r).get("image") or {}
                code, web = _web(r, "/api/update")
                if im.get("needed") or (isinstance(web, dict) and (web.get("image") or {}).get("needed")):
                    raise Refused(f"{n}: a new card image wanted already ({im})")
                st.confirm(f"level {im.get('level')}, required {im.get('required')}")
            with oa.file_kept(r, "/mnt/.image-notice"):
                try:
                    with o.step(f"{n}: image-required one level more: status, the web, Settings > Info") as st:
                        _ssh(r, "mount -o bind /tmp/bench_imgreq_need /usr/share/x6100/image-required")
                        im = _upd_status(r).get("image") or {}
                        code, web = _web(r, "/api/update")
                        wim = (web.get("image") or {}) if isinstance(web, dict) else {}
                        _settings(o, r, "Info")
                        try:
                            _fwalk(o, r, lambda f: _ftext(f) == "Check", "the Update row's Check", 60)
                            txt = _page_text(o, r, "info new card image")
                        finally:
                            _close_settings(r)
                        out["need"] = {"status": im.get("needed"), "note": im.get("note"), "web": wim.get("needed"),
                                       "settings": _words(txt, "New card image")}
                        if not im.get("needed") or "bench test level" not in str(im.get("note")) or not wim.get("needed") \
                                or not out["need"]["settings"]:
                            raise Refused(f"{n}: {out['need']}")
                        st.confirm(str(out["need"]))
                    with o.step(f"{n}: the GUI started again: the notice once, not at the next start") as st:
                        _ssh(r, "rm -f /mnt/.image-notice")
                        t1 = time.time()
                        oa.gui_restart(o, n, "the card image notice at its start")
                        said = _wait("the notice", lambda: next((m for m in oa.msgs_since(r, t1) if "New card image" in m),
                                                                None), 45, 1)
                        seen = _ssh(r, "cat /mnt/.image-notice 2>/dev/null; true").strip()
                        t2 = time.time()
                        oa.gui_restart(o, n, "the card image notice not again")
                        time.sleep(30)
                        again = [m for m in oa.msgs_since(r, t2) if "New card image" in m]
                        out.update(notice=said, seen=seen, again=again)
                        if not seen or again:
                            raise Refused(f"{n}: .image-notice {seen!r}, said again {again}")
                        st.confirm(f"{said!r} once")
                    with o.step(f"{n}: a level the kernel reaches: status names it; reached: nothing needed") as st:
                        _ssh(r, "umount /usr/share/x6100/image-required; mount -o bind /tmp/bench_imgreq_boot "
                                "/usr/share/x6100/image-required")
                        im = _upd_status(r).get("image") or {}
                        d = _result(_py(r, IMG_ROUTE))
                        out["route"] = {"status_boot": im.get("boot"), "reached_needed": d["reached"].get("needed")}
                        if im.get("boot") != ["kernel"] or d["reached"].get("needed"):
                            raise Refused(f"{n}: the kernel's route {out['route']}")
                        st.confirm(str(out["route"]))
                finally:
                    _ssh_q(r, "while grep -q ' /usr/share/x6100/image-required ' /proc/mounts; do umount "
                              "/usr/share/x6100/image-required || break; done; rm -f /tmp/bench_imgreq_*")
            with o.step(f"{n}: unmounted: equal again") as st:
                im = _upd_status(r).get("image") or {}
                if im.get("needed"):
                    raise Refused(f"{n}: still needed after the unmount ({im})")
                st.confirm("nothing needed")
        return True, f"the card image level said and not said as the levels stand on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


def t_upd_check(o):
    """On each radio, on the owner's internet word: `x6100-update check` asks the fork's releases (its repo the one in
    /usr/share/x6100/update-repo): the latest version and a bundle URL naming this radio's model (-x6100- /
    -x6200-, '-update.tar.gz'), never the other's; GET /api/update/check says the same; Settings > Info > Update's
    Check pressed (check.json put back after): 'vX is available' with the latest version when newer, 'Up to date: vX
    is the latest release.' when not, read off the page"""
    H.owner_gate("internet", "the radios ask GitHub for the latest release")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: x6100-update check and the web's: the model's own bundle") as st:
                c = json.loads(_ssh(r, "x6100-update check", 90).strip().splitlines()[-1])
                code, w = _web(r, "/api/update/check", timeout=60)
                repo = _ssh(r, "cat /usr/share/x6100/update-repo 2>/dev/null; true").strip()
                other = _model(_other(n))
                url = str(c.get("url") or "")
                out.update(latest=c.get("latest"), newer=c.get("newer"), repo=c.get("repo") == repo,
                           own=f"-{_model(n)}-" in url and url.endswith("-update.tar.gz"), other=f"-{other}-" in url,
                           web_same=isinstance(w, dict) and (w.get("latest"), w.get("url")) == (c.get("latest"), c.get("url")))
                if not c.get("latest") or not out["own"] or out["other"] or not out["repo"] or not out["web_same"]:
                    raise Refused(f"{n}: {out}")
                st.confirm(f"v{c['latest']} for the {_model(n).upper()}, newer {c.get('newer')}")
            with oa.file_kept(r, "/mnt/update/check.json"):
                with o.step(f"{n}: Settings > Info > Update's Check: the latest said") as st:
                    _settings(o, r, "Info")
                    try:
                        _fwalk(o, r, lambda f: _ftext(f) == "Check", "the Update row's Check", 60)
                        _mfk(r)
                        txt = ""
                        for _ in range(12):
                            time.sleep(3)
                            txt = _page_text(o, r, "update checked")
                            if _words(txt, "is available", "Up to date", "is out", "Check failed"):
                                break
                    finally:
                        _close_settings(r)
                    want = ("is available", "is out") if c.get("newer") else ("Up to date",)
                    out["settings"] = _words(txt, *want) and _ocr_number(str(c["latest"]), txt)
                    if not out["settings"]:
                        raise Refused(f"{n}: the note reads {' '.join(txt.split())[:140]!r} (wanted {want} with "
                                      f"v{c['latest']})")
                    st.confirm(f"{want[0]} v{c['latest']}")
        return True, f"each radio looked only at its own model's bundle and said the latest: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


def t_upd_daily(o):
    """S99updatecheck's daily look on both radios at once (its loop started again: what a start runs, no restart of the
    radio), on the owner's internet word. With /mnt/update/no-check there (the run's own, kept): no check in 37 min
    (check.json untouched). Without it (and without announced, the once-only mark): check.json written 5 to 35 min after the loop's start, for the running version
    and this model's bundle. With a newer release out the GUI fetches it and asks once (cfg? upd_state 'asking', the
    question photographed), No (the MFK's press: No is chosen as it opens) installs nothing (status: the same version,
    nothing pending), and its next looks (10 min) do not ask again. Put back: no-check, check.json, announced, the
    kept bundle, and the loop started again"""
    H.owner_gate("internet", "the radios' daily update look runs (GitHub asked)")
    keep = ("/mnt/update/no-check", "/mnt/update/check.json", "/mnt/update/announced", "/mnt/update/bundle.tar.gz")
    res = {n: {} for n in o.r}
    try:
        with contextlib.ExitStack() as ex:
            for r in o.r.values():
                ex.enter_context(oa.file_kept(r, *keep))
            with o.step("no-check there, the loop started again: no check in 37 min") as st:
                for r in o.r.values():
                    _ssh(r, "mkdir -p /mnt/update && touch /mnt/update/no-check && /etc/init.d/S99updatecheck restart")
                m0 = {n: _mtime(r, "/mnt/update/check.json") for n, r in _both(o)}
                t0 = time.time()
                while time.time() - t0 < 37 * 60:
                    time.sleep(60)
                    for n, r in _both(o):
                        if _mtime(r, "/mnt/update/check.json") != m0[n]:
                            raise Refused(f"{n}: check.json written with no-check there")
                st.confirm("untouched 37 min")
            with o.step("no-check gone, the loop started again: check.json 5-35 min after") as st:
                v = {}
                for n, r in _both(o):
                    # the release already said on this radio (announced: its own once-only mark, kept) would not be
                    # asked again (12-04: both had the newest announced, the question never came): taken away here
                    _ssh(r, "rm -f /mnt/update/no-check /mnt/update/announced && /etc/init.d/S99updatecheck restart")
                    v[n] = _ssh(r, "cat /usr/share/x6100/app-version").strip()
                t1 = time.time()
                got = {}
                while time.time() - t1 < 37 * 60 and len(got) < 2:
                    time.sleep(20)
                    for n, r in _both(o):
                        if n not in got and _mtime(r, "/mnt/update/check.json") >= int(t1):
                            got[n] = round((time.time() - t1) / 60, 1)
                for n, r in _both(o):
                    c = json.loads(_ssh(r, "cat /mnt/update/check.json 2>/dev/null || echo {}"))
                    res[n].update(after_min=got.get(n), running=c.get("running") == v[n], newer=c.get("newer"),
                                  own=f"-{_model(n)}-" in str(c.get("url") or "") or not c.get("url"))
                    if n not in got or not 4.5 <= got[n] <= 36 or not res[n]["running"] or not res[n]["own"]:
                        raise Refused(f"{n}: {res[n]}")
                st.confirm(str({n: res[n]["after_min"] for n in o.r}))
            asked = {}
            for n, r in _both(o):
                if not res[n].get("newer"):
                    continue
                with o.step(f"{n}: the newer release fetched and asked once; No installs nothing") as st:
                    before = _upd_status(r)
                    _wait("the question", lambda: oa.cfg(r, "upd_state") == "asking", 15 * 60, 10)
                    oa.shot(o, r, "the update question (daily look)")
                    bench.tap(r, "MFK")
                    _wait("the question answered", lambda: oa.cfg(r, "upd_state") == "idle", 30, 1)
                    after = _upd_status(r)
                    if after.get("running") != before.get("running") or after.get("pending"):
                        raise Refused(f"{n}: something installed: {after.get('running')}, pending {after.get('pending')}")
                    asked[n] = time.time()
                    st.confirm("asked, No, nothing installed")
            if asked:
                with o.step("the next looks (10 min) ask nothing again") as st:
                    time.sleep(11 * 60)
                    again = [n for n in asked if oa.cfg(o.r[n], "upd_state") != "idle"]
                    if again:
                        raise Refused(f"asked again on {again}")
                    st.confirm("not again")
        for r in o.r.values():
            _ssh_q(r, "/etc/init.d/S99updatecheck restart")
        if not any(res[n].get("newer") for n in o.r):
            return None, f"the daily look's off switch and its 5-35 min first look on both; no newer release out: the " \
                         f"once-only question not tried: {res}", res
        return True, f"the daily look on both: off with no-check, the first look in 5-35 min, asked once: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


UPD_SANDBOX = r'''
import hashlib, importlib.machinery, importlib.util, io, json, os, shutil, subprocess, tarfile, tempfile, time
spec = importlib.util.spec_from_loader("upd", importlib.machinery.SourceFileLoader("upd", "/usr/sbin/x6100-update"))
u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
T = tempfile.mkdtemp(prefix="bench_upd_", dir="/tmp")
out = {}
calls = []
try:
    u.STATE = os.path.join(T, "state"); os.makedirs(u.STATE)
    for k, f in (("PREV", "prev"), ("BOOT_PREV", "boot-prev"), ("JOURNAL", "journal.json"), ("PENDING", "pending.json"),
                 ("LAST", "last.json"), ("BOOT_JOURNAL", "boot-journal.json"), ("UBOOT_PREV", "uboot-prev.bin"),
                 ("BOOT_LEVEL", "boot-level"), ("POWERON", "poweron.json"), ("LOCK", "lock")):
        setattr(u, k, os.path.join(u.STATE, f))
    u.WORK = os.path.join(T, "work"); u.PROGRESS = os.path.join(u.WORK, ".progress")
    vf = os.path.join(T, "app-version"); shutil.copy(u.VERSION_FILE, vf); u.VERSION_FILE = vf
    u.restart_apps = lambda: calls.append("restart_apps")
    u.reboot_radio = lambda: calls.append("reboot_radio")
    u.funnel_off_before = lambda v, w: ""
    u.funnel_off_quietly = lambda v: None
    real_sd = u.sd_card_check
    model, other = u.radio_model(), ("x6200" if u.radio_model() == "x6100" else "x6100")
    run = u.running_version()

    def bundle(name, files, model=model, corrupt=None, boot=None):
        ent = [{"path": p, "sha256": hashlib.sha256(d).hexdigest(), "size": len(d), "mode": m} for p, d, m in files]
        man = {"product": "GoldCorpHF", "model": model, "version": run, "files": ent}
        if boot:
            man["boot"] = boot
        path = os.path.join(T, name)
        plain = path + ".plain"           # the radios' python has no zlib: compressed by the system's gzip, as the
        with tarfile.open(plain, "w") as t:   # updater decompresses (12-05: 'gzip module is not available')
            for nm, data in [("manifest.json", json.dumps(man).encode())] + \
                            [("files" + p, (corrupt if p == files[-1][0] and corrupt else d)) for p, d, m in files]:
                ti = tarfile.TarInfo(nm); ti.size = len(data); ti.mode = 0o644; t.addfile(ti, io.BytesIO(data))
        with open(path, "wb") as f:
            subprocess.run(["gzip", "-c", plain], stdout=f, check=True)
        os.remove(plain)
        return path

    def install(path, *flags):
        try:
            return "ok " + str(u.cmd_install([path] + list(flags)))
        except u.Fail as e:
            return "error " + str(e)
    A, B = "/usr/share/x6100/bench_integrity_a.txt", "/usr/share/x6100/bench_integrity_b.txt"
    marker = os.path.join(T, "marker"); open(marker, "w").close(); time.sleep(1.1)
    # one byte changed in the last file: refused before anything changes, the first (good) file nowhere
    out["corrupt"] = install(bundle("corrupt.tar.gz", [(A, b"aaaa\n", "644"), (B, b"bbbb\n", "644")], corrupt=b"bbbc\n"))
    out["corrupt_left"] = [p for p in (A, B) if os.path.exists(p)]
    out["stage_left"] = os.path.exists(os.path.join(u.WORK, "stage"))
    # the other model's bundle
    out["other"] = install(bundle("other.tar.gz", [(A, b"aaaa\n", "644")], model=other))
    out["other_left"] = os.path.exists(A)
    # the same files again: left alone byte for byte, their times kept
    p = "/usr/sbin/x6100-update"
    st0 = os.stat(p)
    data = open(p, "rb").read()
    out["same"] = install(bundle("same.tar.gz", [(p, data, "%o" % (st0.st_mode & 0o777))]))
    st1 = os.stat(p)
    out["same_mtime_kept"] = st1.st_mtime == st0.st_mtime and st1.st_ino == st0.st_ino
    j = u.load(u.JOURNAL) or {}
    out["same_journal"] = [[f.get("same"), f.get("done")] for f in j.get("files", [])]
    out["calls"] = list(calls)
    newer = os.popen("find /usr -newer %s -type f 2>/dev/null | head -5" % marker).read().split()
    out["usr_newer"] = newer
    # the SD card: the real one passes, an eMMC, a start from elsewhere, a boot partition inside U-Boot's area refused
    def sd(kind, cmd, start):
        root = os.path.join(T, "sys%d" % len(os.listdir(T)))
        os.makedirs(os.path.join(root, "block", "mmcblk0", "device"))
        os.makedirs(os.path.join(root, "block", "mmcblk0", "mmcblk0p1"))
        open(os.path.join(root, "block", "mmcblk0", "device", "type"), "w").write(kind + "\n")
        open(os.path.join(root, "block", "mmcblk0", "mmcblk0p1", "start"), "w").write(str(start) + "\n")
        cl = os.path.join(root, "cmdline"); open(cl, "w").write(cmd + "\n")
        u.SYS_BLOCK, u.CMDLINE = os.path.join(root, "block"), cl
        try:
            real_sd(); return "ok"
        except u.Fail as e:
            return str(e)
        finally:
            u.SYS_BLOCK, u.CMDLINE = "/sys/block", "/proc/cmdline"
    try:
        real_sd(); out["sd_real"] = "ok"
    except u.Fail as e:
        out["sd_real"] = str(e)
    out["cmdline"] = open("/proc/cmdline").read().strip().split()
    out["sd_emmc"] = sd("MMC", "root=/dev/mmcblk0p2 rootwait", 8192)
    out["sd_elsewhere"] = sd("SD", "root=/dev/mmcblk2p2 rootwait", 8192)
    out["sd_inside_uboot"] = sd("SD", "root=/dev/mmcblk0p2 rootwait", 16)
    out["sd_ok_fake"] = sd("SD", "root=/dev/mmcblk0p2 rootwait", 8192)
    # crafted bundles: a file outside the allowed places, a module outside /lib/modules, a kernel file with a path
    out["outside"] = install(bundle("outside.tar.gz", [("/root/bench_outside.txt", b"x\n", "644")]))
    out["outside_left"] = os.path.exists("/root/bench_outside.txt")
    # the crafted kernel bundles go through the real install with --kernel and the SD check off: a refusal that failed
    # would write the SD card's boot area, so only with the owner's word (KERNEL_OK, set by the lead's gate)
    if KERNEL_OK:
        kb = {"kernel": {"files": [{"name": "zImage", "sha256": "0" * 64, "size": 1}],
                         "modules": [{"path": "/etc/bench_module.ko", "sha256": "0" * 64, "size": 1}]}}
        u.sd_card_check = lambda: None
        out["module_outside"] = install(bundle("mod.tar.gz", [(A, b"aaaa\n", "644")], boot=kb), "--kernel")
        kb2 = {"kernel": {"files": [{"name": "../zImage", "sha256": "0" * 64, "size": 1}], "modules": []}}
        out["kernel_path"] = install(bundle("kpath.tar.gz", [(A, b"aaaa\n", "644")], boot=kb2), "--kernel")
    out["mod_left"] = [x for x in (A, "/etc/bench_module.ko") if os.path.exists(x)]
finally:
    for x in ("/usr/share/x6100/bench_integrity_a.txt", "/usr/share/x6100/bench_integrity_b.txt",
              "/root/bench_outside.txt", "/etc/bench_module.ko"):
        try:
            os.remove(x)
        except OSError:
            pass
    shutil.rmtree(T, ignore_errors=True)
print("RESULT " + json.dumps(out))
'''


def _sandbox(o, n, r, kernel=False):
    """UPD_SANDBOX on r; kernel: its crafted kernel bundles too (the owner's word: owner_ok_update_kernel)"""
    return _result(_py(r, f"KERNEL_OK = {bool(kernel)}\n" + UPD_SANDBOX, 300))


def t_upd_integrity(o):
    """On each radio, its own /usr/sbin/x6100-update run by python on the radio with its state, journals, staging and
    version file in a /tmp folder (restarts recorded, never made): a bundle whose last file has one byte changed is
    refused ('... does not match its checksum') with its first, good file written nowhere and nothing staged left; the
    other model's bundle refused ('the bundle is for the X6200, this radio is a X6100'); the same file installed again
    (the updater itself, byte for byte) is left alone (its inode and time kept, the journal marking it the same); no
    file under /usr newer than the run's start. The /tmp folder removed after"""
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the updater's checks run on the radio in /tmp") as st:
                d = _sandbox(o, n, r)
                res[n] = {k: d.get(k) for k in ("corrupt", "corrupt_left", "stage_left", "other", "other_left", "same",
                                                "same_mtime_kept", "same_journal", "usr_newer")}
                bad = []
                if "does not match its checksum" not in str(d.get("corrupt")) or d.get("corrupt_left") or d.get("stage_left"):
                    bad.append(f"one byte changed: {d.get('corrupt')!r}, left {d.get('corrupt_left')}, staged "
                               f"{d.get('stage_left')}")
                if f"the bundle is for the {_model(_other(n)).upper()}" not in str(d.get("other")) or d.get("other_left"):
                    bad.append(f"the other model's: {d.get('other')!r}")
                if not str(d.get("same")).startswith("ok") or not d.get("same_mtime_kept") or \
                        [x[0] for x in d.get("same_journal") or []] != [True]:
                    bad.append(f"the same file: {d.get('same')!r}, kept {d.get('same_mtime_kept')}, journal "
                               f"{d.get('same_journal')}")
                if d.get("usr_newer"):
                    bad.append(f"files under /usr changed: {d.get('usr_newer')}")
                if bad:
                    raise Refused(f"{n}: " + "; ".join(bad))
                st.confirm("refused, refused, left alone")
        return True, f"the bundle's checksums and model checked before anything changes, the same files left alone, " \
                     f"on both: {res}", res
    except CATCH as e:
        return False, _err(e), res


def t_upd_sd_guard(o):
    """On each radio: /proc/cmdline has root=/dev/mmcblk0p2, and the updater's own SD card check passes on the real
    card (mmcblk0 an SD card, the boot partition at 1 MiB or after). Run on the radio in /tmp against made-up /sys and
    command lines: an eMMC (type MMC), a start from another device (root=/dev/mmcblk2p2) and a boot partition inside
    U-Boot's area each refused; crafted bundles refused with nothing written: a file outside the allowed places
    (/root), a kernel module outside /lib/modules, a kernel file name with a path. The owner's word first
    (owner_ok_update_kernel): the kernel bundles go through the real install with --kernel, the SD check off, so a
    refusal that failed would write the SD card's boot area"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_update_kernel")):
        raise Refused("needs the owner's word: crafted kernel bundles through the radios' real updater with --kernel "
                      "(a refusal that failed would write the SD card's boot area; owner_ok_update_kernel not there)")
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the SD card check on the real card and on made-up ones; crafted bundles") as st:
                d = _sandbox(o, n, r, kernel=True)
                res[n] = {k: d.get(k) for k in ("sd_real", "sd_emmc", "sd_elsewhere", "sd_inside_uboot", "sd_ok_fake",
                                                "outside", "module_outside", "kernel_path")}
                bad = []
                if "root=/dev/mmcblk0p2" not in (d.get("cmdline") or []):
                    bad.append(f"cmdline {d.get('cmdline')}")
                if d.get("sd_real") != "ok" or d.get("sd_ok_fake") != "ok":
                    bad.append(f"the real card refused: {d.get('sd_real')!r} / {d.get('sd_ok_fake')!r}")
                if "is not an SD card" not in str(d.get("sd_emmc")):
                    bad.append(f"an eMMC: {d.get('sd_emmc')!r}")
                if "did not start from the SD card" not in str(d.get("sd_elsewhere")):
                    bad.append(f"another root: {d.get('sd_elsewhere')!r}")
                if "inside U-Boot's area" not in str(d.get("sd_inside_uboot")):
                    bad.append(f"inside U-Boot: {d.get('sd_inside_uboot')!r}")
                for k in ("outside", "module_outside", "kernel_path"):
                    if not str(d.get(k)).startswith("error") or "refused" not in str(d.get(k)):
                        bad.append(f"{k}: {d.get(k)!r}")
                if d.get("outside_left") or d.get("mod_left"):
                    bad.append(f"files written: {d.get('outside_left')}, {d.get('mod_left')}")
                if bad:
                    raise Refused(f"{n}: " + "; ".join(bad))
                st.confirm("only the SD card it started from; crafted bundles refused")
        return True, f"the SD card guard and the bundle's places on both: {res}", res
    except CATCH as e:
        return False, _err(e), res


# ==== no-base-data-warnings: the owner's base fault ====

def t_no_base_data(o):
    """The owner stops one radio's base from sending (a fault at the bench): 30 s on, the four lines of the notice 4 s
    apart ('No data from the base', 'No spectrum, no SWR protection', 'Baseband: Settings > Info', 'Base versions: see
    the README'), base_i2c.log 'no data from the base for N ms: said on the screen'; with its transmitter locked a PTT
    from the remote answered 'err ptt: no data from the base', the state's tx 0; on the X6200 a short press of POWER by
    the owner changes nothing (the same boot and GUI). The owner lets it send again. The tuner's and the SWR scan's
    give-up and the TX state cleared need a transmission under way as the base goes silent: never made here"""
    H.owner_gate("hands", "a radio's base data stopped by the owner")
    nw = _nw()
    res = {}
    gone = ("No data from the base", "No spectrum, no SWR protection", "Baseband: Settings > Info",
            "Base versions: see the README")
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Sentry's A, the transmitter locked") as st:
                bench.open_page(r, "A")
                if r.state.get("rxo") != 1:
                    bench.arm(r, False)
                if r.state.get("rxo") != 1 or r.tx:
                    raise Refused(f"{n}: not locked")
                st.confirm("locked")
            n0 = int(_ssh(r, "wc -l < /mnt/base_i2c.log 2>/dev/null || echo 0").strip() or 0)
            t0 = time.time()
            with nw._hands(o):
                with o.step(f"{n}: the owner stops the base: the four lines 4 s apart, the base log") as st:
                    nw._owner_wait(o, f"OWNER: stop {n.upper()}'s base from sending, hold it 3 minutes",
                                   lambda: any(gone[0] in m for m in oa.msgs_since(r, t0)), 1800, [r], 2.0)
                    time.sleep(18)
                    with r.lock:
                        seen = [(at, t) for at, t in r.msgs if at >= t0 and any(g in t for g in gone)]
                    order = [next(i for i, g in enumerate(gone) if g in t) for _, t in seen]
                    gaps = [round(b[0] - a[0], 1) for a, b in zip(seen, seen[1:])]
                    log = _ssh(r, f"tail -n +{n0 + 1} /mnt/base_i2c.log | grep 'no data from the base for' | tail -1; "
                                  f"true")
                    out.update(lines=order, gaps=gaps, log="said on the screen" in log)
                    if order[:4] != [0, 1, 2, 3] or any(abs(g - 4.0) > 1.5 for g in gaps[:3]) or not out["log"]:
                        raise Refused(f"{n}: {out}")
                    st.confirm(f"lines {order}, gaps {gaps[:3]}")
                with o.step(f"{n}: a PTT refused 'no data from the base', never on the air") as st:
                    e0 = len(r.errs)
                    r.send(f"key PTT 1 {o.hold()}")
                    time.sleep(1.0)
                    r.send("key PTT 0")
                    if r.tx:
                        r.stop()
                        raise Refused(f"{n} WENT ON THE AIR with its transmitter locked")
                    err = next((e for e in r.errs[e0:] if e.startswith("ptt: no data from the base")), None)
                    out["ptt"] = err
                    if not err:
                        raise Refused(f"{n}: the PTT answered {r.errs[e0:][-2:]}")
                    st.confirm(err)
                if n == H.B:
                    with o.step("x6200: a short press of POWER changes nothing") as st:
                        boot0, pid0 = _ssh(r, "cat /proc/sys/kernel/random/boot_id").strip(), \
                            _ssh(r, "pidof x6100_gui").strip()
                        nw._owner_wait(o, "OWNER: press the X6200's POWER key briefly (once), then wait",
                                       lambda: time.sleep(25) or True, 60, [r], 1.0)
                        same = (_ssh(r, "cat /proc/sys/kernel/random/boot_id").strip(),
                                _ssh(r, "pidof x6100_gui").strip()) == (boot0, pid0)
                        out["power_ignored"] = same
                        if not same:
                            raise Refused("x6200: POWER acted with no data from the base")
                        st.confirm("ignored")
                with o.step(f"{n}: the owner lets the base send again: the S-meter moving") as st:
                    def moving():
                        a = r.meter
                        time.sleep(3.0)
                        return r.meter is not None and r.meter != a
                    nw._owner_wait(o, f"OWNER: let {n.upper()}'s base send again", moving, 900, [r], 1.0)
                    st.confirm("moving")
        return True, f"no data from the base: the notice, the log, the PTT refused, POWER ignored: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            r.send("key PTT 0")
        oa.home_both(o)


# ==== settings-general-band-plan-auto: the region from the GPS, the locator, the country, the call, the last ====

REGION3_GRID, REGION1_GRID, REGION2_GRID = "PM95", "JO20", "FN31"     # test locators (none of the bench's own)


def _disp(r):
    code, d = _web(r, "/api/display")
    if code != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/display {code}")
    return d


def _plan_top40(plan):
    """The highest end of the band plan's 40 m segments (7.2 MHz in Regions 1 and 3, 7.3 in Region 2)"""
    return max((int(b) for a, b, _ in plan if 7000000 <= int(a) < 7400000), default=None)


def _region_step(o, r, what, cfgs, want_region, want_how, at=None, secs=20):
    """cfgs set (cfg), then /api/display's Auto region and how within secs; the plan the remote sends follows"""
    t0 = time.time()
    for k, v in cfgs.items():
        bench.cfg_set(r, k, v)
    d = _wait(f"{what}: region {want_region} by {want_how}", lambda: (lambda x: x if int(x.get("band_region_auto", 0)) ==
              want_region and x.get("band_region_how") == want_how and (at is None or x.get("band_region_at") == at)
              else None)(_disp(r)), secs, 1)
    top = _plan_top40(_plan(r, t0))
    if int(d.get("band_region_now", 0)) not in (1, 2, 3):
        raise Refused(f"{r.name}: {what}: the plan in use {d.get('band_region_now')} (never a US plan)")
    if top != (7300000 if want_region == 2 else 7200000):
        raise Refused(f"{r.name}: {what}: the remote's plan has 40 m up to {top}")
    return d


def _plan_auto(o, gps):
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.cfg_kept(r, {"band_region": 0}), contextlib.ExitStack() as ex:
                qth0, cc0 = oa.cfg(r, "qth"), oa.cfg(r, "country")      # the owner's: never said, put back
                ex.callback(lambda r=r, q=qth0: bench.cfg_set(r, "qth", q))
                ex.callback(lambda r=r, c=cc0: bench.cfg_set(r, "country", c))
                with o.step(f"{n}: Auto from the locator: {REGION2_GRID} Region 2, {REGION1_GRID} 1, "
                            f"{REGION3_GRID} 3, the plan following") as st:
                    for grid, reg in ((REGION2_GRID, 2), (REGION1_GRID, 1), (REGION3_GRID, 3)):
                        _region_step(o, r, f"locator {grid}", {"qth": grid}, reg, "qth", grid)
                    st.confirm("1, 2, 3 by the locator")
                with o.step(f"{n}: the phone's position ('pos') moves nothing: only a GPS fix counts") as st:
                    r.send("pos 48.85 2.35 10")
                    time.sleep(12)
                    d = _disp(r)
                    out["pos"] = (d.get("band_region_auto"), d.get("band_region_how"))
                    if (int(d.get("band_region_auto", 0)), d.get("band_region_how")) != (3, "qth"):
                        raise Refused(f"{n}: the phone's position moved Auto to {out['pos']}")
                    st.confirm("still Region 3 by the locator")
                with o.step(f"{n}: no locator: the country (JP Region 3, DE Region 1)") as st:
                    _region_step(o, r, "country JP", {"qth": "", "country": "JP"}, 3, "country", "JP")
                    _region_step(o, r, "country DE", {"country": "DE"}, 1, "country", "DE")
                    st.confirm("by the country")
                with o.step(f"{n}: no country: the callsign's country, else the last region kept") as st:
                    bench.cfg_set(r, "country", "")
                    time.sleep(12)
                    d = _disp(r)
                    how = d.get("band_region_how")
                    call = oa.cfg(r, "callsign")
                    out["call_step"] = how
                    if how == "call":
                        if d.get("band_region_at") != call or int(d.get("band_region_auto", 0)) not in (1, 2, 3):
                            raise Refused(f"{n}: by the call: region {d.get('band_region_auto')}")
                    elif how in ("last", ""):
                        if int(d.get("band_region_auto", 0)) != 1:
                            raise Refused(f"{n}: the last region not kept ({d.get('band_region_auto')})")
                    else:
                        raise Refused(f"{n}: with neither locator nor country Auto goes by {how!r}")
                    st.confirm(f"by {how or 'last'}")
                with o.step(f"{n}: Settings > General > STATION's Band plan reads 'Auto (Region N)'") as st:
                    reg = int(_disp(r).get("band_region_auto", 0))
                    _settings(o, r, "General")
                    try:
                        f = _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f).startswith("Auto"),
                                   "the Band plan's Auto", 70)
                    finally:
                        _close_settings(r)
                    out["dropdown"] = _ftext(f)
                    if f"Region {reg}" not in _ftext(f):
                        raise Refused(f"{n}: the dropdown reads {_ftext(f)!r}, Auto is Region {reg}")
                    st.confirm(_ftext(f))
                if gps:
                    with o.step(f"{n}: a GPS fix under 10 s old comes first, over the locator") as st:
                        bench.cfg_set(r, "qth", REGION3_GRID)
                        fix = _ssh(r, "gpspipe -w -n 12 2>/dev/null | grep -c '\"mode\":3'; true").strip()
                        if not fix or fix == "0":
                            raise Refused(f"{n}: no GPS fix (gpspipe)")
                        d = _wait("Auto by the GPS", lambda: (lambda x: x if x.get("band_region_how") == "gps" else None)(
                            _disp(r)), 30, 2)
                        out["gps"] = int(d.get("band_region_auto", 0)) in (1, 2, 3)
                        if not out["gps"]:
                            raise Refused(f"{n}: by the GPS: region {d.get('band_region_auto')}")
                        st.confirm(f"by the GPS: Region {d.get('band_region_auto')}")
        if gps:
            return True, f"Auto's region from the GPS, the locator, the country, the call or the last, the plan " \
                         f"following, never US, on both: {res}", res
        return True, f"Auto's region from the locator, the country, the call or the last, the plan following, never " \
                     f"US, the phone's position not taken, on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


def t_plan_auto(o):
    """On each radio, the band plan on Auto (cfg band_region 0), its locator and country kept and put back (never
    said): locator FN31 gives Region 2, JO20 Region 1, PM95 Region 3 (GET /api/display band_region_auto, its how 'qth'
    and at), the remote's plan following each (40 m up to 7.3 MHz in Region 2, 7.2 in 1 and 3) and the plan in use
    never a US one; the remote's 'pos LAT LON ACC' (the phone's position) moves nothing (band_plan.c takes a GPS fix
    only); no locator: the country (JP Region 3, DE Region 1); no country: the callsign's country, or the last region
    kept with a call that has none (the bench's test calls); Settings > General's Band plan dropdown reads 'Auto
    (Region N)'. The GPS step is sp-plan-auto-gps's"""
    return _plan_auto(o, False)


def t_plan_auto_gps(o):
    """sp-plan-auto's steps, then on the owner's GPS word: with a GPS fix reported (gpspipe) Auto goes by it ('gps')
    over the locator PM95 (its place never said)"""
    H.owner_gate("gps", "a GPS fix on the radios (the Bluetooth GPS)")
    return _plan_auto(o, True)


# ==== settings-general-date-time-zone: the Zone dropdown, at once, summer time, the logs in UTC ====

ZONES = ["UTC", "Pacific/Honolulu (HST)", "America/Anchorage (AKST/AKDT)", "America/Los_Angeles (PST/PDT)",
         "America/Denver (MST/MDT)", "America/Chicago (CST/CDT)", "America/New_York (EST/EDT)",
         "America/Sao_Paulo (BRT)", "America/Buenos_Aires (ART)", "Europe/London (GMT/BST)",
         "Europe/Lisbon, Canary (WET/WEST)", "Europe/Rome (CET/CEST)", "Europe/Athens (EET/EEST)",
         "Africa/Johannesburg (SAST)", "Europe/Moscow (MSK)", "Asia/Kolkata (IST)", "Asia/Singapore (SGT)",
         "Asia/Shanghai (CST)", "Australia/Perth (AWST)", "Asia/Seoul (KST)", "Asia/Tokyo (JST)",
         "Australia/Brisbane (AEST)", "Australia/Sydney (AEST/AEDT)", "Pacific/Auckland (NZST/NZDT)"]
ZONE_POSIX = {"Asia/Tokyo (JST)": "JST-9", "Europe/Rome (CET/CEST)": "CET-1CEST,M3.5.0,M10.5.0/3"}


def _clock_seen(path, tzname):
    """Whether the top bar's clock (HH:MM, 24 h or 12 h) reads the time now in tzname, a minute either way"""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    txt = oa.ocr(path, box=TOP_BAR, psm=11, scale=3).upper().replace("O", "0")
    now = datetime.now(ZoneInfo(tzname))
    want = set()
    for d in (-1, 0, 1):
        t = now + timedelta(minutes=d)
        want |= {t.strftime("%H:%M"), t.strftime("%I:%M").lstrip("0")}
    found = re.findall(r"\b(\d{1,2}[:.]\d{2})", txt)

    def alike(f, w):        # the font's digits as OCR reads them (02:45 read 82:45, 11-29): oa.ALIKE_WIDE
        f = f.replace(".", ":")
        return len(f) == len(w) and all(a == b or a in oa.ALIKE_WIDE.get(b, b) for a, b in zip(f, w))
    return any(alike(f, w) for f in found for w in want), found[:4]


def t_date_zone(o):
    """On each radio, Settings > General > DATE / TIME's Zone (the GUI's own, /mnt/tz.conf: the web's set_timezone is
    the system's /etc/localtime, which the GUI's clock does not use): walked to with the MFK (focus?), opened: its
    choices the 24 zones; Asia/Tokyo (JST) chosen: tz.conf 'JST-9' and the top bar's clock at once on Tokyo's time;
    Europe/Rome chosen: tz.conf with its summer-time rule and the clock on Rome's time as the zone database has it
    today (summer time or not by itself); a QSO logged meanwhile (the remote's log) has its ADIF TIME_ON in UTC in the
    UTC day's file. Each zone chosen also links the system's zone (/etc/localtime, the web's Time page) to it; and
    the other way (2026-11-29: the web's zone did not reach the clock): Asia/Tokyo set on the web's Time page
    (POST /api/set_timezone) writes tz.conf 'JST-9', the clock on Tokyo's time within 3 s, the page's GET in step. The
    zone put back as found (the dropdown, tz.conf, the link); the day's ADIF put back. Setting the date and time by
    hand (the rows' spinboxes) is not made: it would fight NTP"""
    sy = _sy()
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            tz0 = _ssh(r, "cat /mnt/tz.conf 2>/dev/null; true").strip()
            link0 = _ssh(r, "readlink /etc/localtime; true").strip()
            day, path = sy._day_adi(r)
            label0 = None
            with oa.file_kept(r, "/mnt/tz.conf", path):
                try:
                    with o.step(f"{n}: the Zone dropdown: 24 zones") as st:
                        _settings(o, r, "General")
                        f = _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f) in ZONES, "the Zone", 70)
                        label0 = _ftext(f)
                        _mfk(r)
                        seen = _dd_options(r)
                        if label0 in seen:              # back on the zone it had, pressed: nothing changed
                            oa.turn(r, "mfk", -(len(seen) - 1 - seen.index(label0)), SET, rest=0.4)
                            for _ in range(30):
                                now = _ftext(oa.focus(r))
                                if now == label0 or now not in seen:
                                    break
                                oa.turn(r, "mfk", 1 if seen.index(now) < seen.index(label0) else -1, SET, rest=0.3)
                        _mfk(r)
                        out["zones"] = len(seen)
                        if sorted(seen) != sorted(ZONES):
                            raise Refused(f"{n}: the choices {len(seen)}: {[z for z in ZONES if z not in seen][:4]} "
                                          f"missing, {[z for z in seen if z not in ZONES][:4]} extra")
                        st.confirm("24 zones")
                    for zone, tzname in (("Asia/Tokyo (JST)", "Asia/Tokyo"), ("Europe/Rome (CET/CEST)", "Europe/Rome")):
                        with o.step(f"{n}: {zone}: tz.conf, the clock at once") as st:
                            _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f) in ZONES, "the Zone", 70)
                            _dd_pick(r, zone)
                            time.sleep(1.5)
                            tzc = _ssh(r, "cat /mnt/tz.conf").strip()
                            link = _ssh(r, "readlink -f /etc/localtime; true").strip()
                            _close_settings(r)
                            ok, found = _clock_seen(oa.shot(o, r, f"clock in {tzname}"), tzname)
                            out[tzname] = {"tz": tzc == ZONE_POSIX[zone], "clock": ok, "read": found,
                                           "link": link.endswith("/" + tzname)}
                            if tzc != ZONE_POSIX[zone] or not ok or not out[tzname]["link"]:
                                raise Refused(f"{n}: {zone}: tz.conf {tzc!r}, the clock read {found}, /etc/localtime "
                                              f"{link!r}")
                            st.confirm(f"{tzc}, the clock {found[:1]}, the system's zone {tzname}")
                            _settings(o, r, "General")
                    with o.step(f"{n}: Asia/Tokyo set on the web's Time page: tz.conf, the clock within 3 s") as st:
                        _close_settings(r)
                        code, d = nw._web(r, "/api/set_timezone", "POST", {"timezone": "Asia/Tokyo"})
                        time.sleep(3)
                        tzc = _ssh(r, "cat /mnt/tz.conf").strip()
                        ok, found = _clock_seen(oa.shot(o, r, "clock in Asia/Tokyo from the web"), "Asia/Tokyo")
                        code2, g = nw._web(r, "/api/get_timezone")
                        g = g if isinstance(g, dict) else {}
                        out["web"] = {"set": code, "tz": tzc, "clock": ok, "read": found, "get": g}
                        if code != 200 or tzc != "JST-9" or not ok or g.get("timezone") != "Asia/Tokyo" or \
                                g.get("in_step") is not True:
                            raise Refused(f"{n}: the web's zone: {out['web']}")
                        st.confirm(f"{tzc}, the clock {found[:1]}, the page in step")
                    with o.step(f"{n}: a QSO logged now: TIME_ON in UTC, the UTC day's file") as st:
                        t0 = time.time()
                        r.send("log Q3TST|59|59|")
                        _wait("logged", lambda: any(x.startswith("logged") for at, x in list(r.lines) if at >= t0), 8, 0.3)
                        recs = {x.get("CALL"): x for x in sy._adif_recs(r, path)}
                        q = recs.get("Q3TST") or {}
                        utc = time.gmtime(t0)
                        tm = str(q.get("TIME_ON", ""))[:4]
                        out["log"] = {"day": q.get("QSO_DATE") == day.replace("-", ""), "time": tm}
                        diff = (int(tm[:2]) * 60 + int(tm[2:4]) - utc.tm_hour * 60 - utc.tm_min) % 1440 \
                            if len(tm) == 4 and tm.isdigit() else 999
                        if not q or min(diff, 1440 - diff) > 1 or not out["log"]["day"]:
                            raise Refused(f"{n}: the QSO's TIME_ON {q.get('TIME_ON')} on {q.get('QSO_DATE')} against "
                                          f"UTC {time.strftime('%H%M', utc)} ({path})")
                        st.confirm(f"TIME_ON {out['log']['time']} UTC")
                finally:
                    try:
                        if label0:
                            if not oa.win(r).lower().startswith("settings"):
                                _settings(o, r, "General")
                            _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f) in ZONES, "the Zone", 70)
                            _dd_pick(r, label0)
                    except CATCH as e:
                        o.st.ev(f"{n}: the zone not put back through the dropdown ({e}): tz.conf put back, the GUI's "
                                f"clock follows it within 2 s", "bad")
                    _close_settings(r)
            if link0 and _ssh(r, "readlink /etc/localtime; true").strip() != link0:
                _ssh(r, f"ln -sfn '{link0}' /etc/localtime")
            if _ssh(r, "cat /mnt/tz.conf 2>/dev/null; true").strip() != tz0:
                o.st.ev(f"{n}: tz.conf not as found", "bad")
        return True, f"the Zone's 24 choices, at once, summer time by the rule, the logs in UTC, on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ==== settings-general-freq-acceleration: None, Lite, Strong, the onset, 10 kHz steps never grow ====

def _knob_run(r, n=20, gap=0.02):
    """n detents gap s apart on r, paced by the radio ('knob main N GAP_MS'): the dial's move (Hz) once it settles.
    Not n 'knob main 1' sent from here: the network's jitter bunched and spread them (12-04: 16 of 20 on None)"""
    oc = _oc()
    f0 = int(r.state.get("freq", 0))
    r.take_control()
    r.send(f"knob main {n} {round(gap * 1000)}")
    time.sleep(n * gap + 0.2)
    oc.settled(r, quiet=1.5, limit=8)
    return int(r.state.get("freq", 0)) - f0


def _accel_choose(o, r, choice):
    _settings(o, r, "General")
    try:
        _fwalk_dropdown(o, r, ("None", "Lite", "Strong"), "Freq acceleration", 70)
        _dd_pick(r, choice)
    finally:
        _close_settings(r)
    time.sleep(bench.DB_SETTLE_S)
    got = _sy()._sqlite_val(r, "freq_accel") or "1"        # no row: the default, Lite (params.c)
    if got != str(("None", "Lite", "Strong").index(choice)):
        raise Refused(f"{r.name}: freq_accel stored {got!r} after choosing {choice}")


def t_freq_accel(o):
    """On each radio's classic screen, the tuning step 10 Hz and the cluster snap off (cfg spot_snap_hold 0): Settings
    > General > CONTROLS > Freq acceleration chosen with the MFK (focus?, params.db freq_accel read back) and Accel.
    onset by cfg; 20 'knob main 1' sent 20 ms apart: None moves exactly 20 steps; Lite onset 5 more than 20 and at most
    x6; Strong onset 5 more than Lite's cap allows of None and at most x15, more than Strong onset 1 (sooner); the step
    10 kHz with Strong onset 5: exactly 20 steps (steps over 5 kHz never grow). The dial set apart from the other radio
    for each run (declared), the settings and the step put back, both alike after"""
    oc = _oc()
    res = {}
    try:
        o.both({"freq": 14100000, "mode": 2})
        for n, r in _both(o):
            out = res[n] = {}
            acc0 = _sy()._sqlite_val(r, "freq_accel") or "1"
            step0 = int(r.state.get("step", 100))
            oc.classic(r)
            try:
                with oa.cfg_kept(r, {"spot_snap_hold": 0, "freq_accel_onset": 5}), \
                        bench.apart({"freq": bench.STEPPED}, f"freq-accel on {n}: its knob runs, the other radio waits"):
                    bench.ensure(r, {"step": 10})
                    try:
                        for choice, onset, step in (("None", 5, 10), ("Lite", 5, 10), ("Strong", 5, 10),
                                                    ("Strong", 1, 10), ("Strong", 5, 10000)):
                            with o.step(f"{n}: {choice}, onset {onset}, step {step} Hz: 20 detents 20 ms apart") as st:
                                if out.get("_choice") != choice:
                                    _accel_choose(o, r, choice)
                                    out["_choice"] = choice
                                bench.cfg_set(r, "freq_accel_onset", onset)
                                bench.ensure(r, {"step": step, "freq": 14100000})
                                moved = _knob_run(r) // step
                                out[f"{choice} {onset} {step}"] = moved
                                st.confirm(f"{moved} steps")
                    finally:
                        # its dial back while still declared apart: put back after, the guard saw them apart (12-04)
                        bench.ensure(r, {"step": 10, "freq": 14100000})
                    a = out
                    bad = []
                    if a["None 5 10"] != 20:
                        bad.append(f"None moved {a['None 5 10']} steps, not 20")
                    if not 20 < a["Lite 5 10"] <= 120:
                        bad.append(f"Lite onset 5: {a['Lite 5 10']} (more than 20, at most x6)")
                    if not 20 < a["Strong 5 10"] <= 300:
                        bad.append(f"Strong onset 5: {a['Strong 5 10']} (more than 20, at most x15)")
                    if a["Strong 5 10"] <= a["Strong 1 10"]:
                        bad.append(f"Strong onset 5 {a['Strong 5 10']} not more than onset 1's {a['Strong 1 10']}")
                    if a["Strong 5 10000"] != 20:
                        bad.append(f"10 kHz steps on Strong: {a['Strong 5 10000']}, not 20")
                    if bad:
                        raise Refused(f"{n}: " + "; ".join(bad))
            finally:
                try:
                    _accel_choose(o, r, ("None", "Lite", "Strong")[int(acc0)])
                except CATCH as e:
                    o.st.ev(f"{n}: Freq acceleration not put back ({e})", "bad")
                bench.ensure(r, {"step": step0})
                o.both({"freq": 14100000, "mode": 2})
            out.pop("_choice", None)
        return True, f"the knob's acceleration as chosen on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ==== settings-general-independent-vfos ====

def _both_do(o, fn):
    """fn(r) on both radios as one change, then their dial and mode compared"""
    o.changing += 1
    try:
        for r in o.r.values():
            fn(r)
        time.sleep(1.2)
    finally:
        o.changing -= 1
    a, b = o.r[H.A].state, o.r[H.B].state
    if (a.get("freq"), a.get("mode"), a.get("vfo")) != (b.get("freq"), b.get("mode"), b.get("vfo")):
        raise Refused(f"the radios apart: {a.get('freq')}/{a.get('mode')}/{a.get('vfo')} and "
                      f"{b.get('freq')}/{b.get('mode')}/{b.get('vfo')}")
    return int(a.get("freq", 0)), int(a.get("mode", -1)), int(a.get("vfo", -1))


def _vfo_to(r, v):
    if int(r.state.get("vfo", 0)) != v:
        r.send("set vfo 1")
        r.wait(f"VFO {'AB'[v]}", lambda: int(r.state.get("vfo", -1)) == v, 4)


def t_indep_vfo(o):
    """Both radios alike on their classic screens, Independent VFOs on through the web (POST /api/display indep_vfo 1,
    read back by GET and cfg?): VFO B set to 7.100 LSB, VFO A to 14.200 USB; on A a band key (BAND UP) moves A only:
    the VFO key brings B back on its own band, frequency and mode; both GUIs restarted (planned): B still as it was;
    A=B (AB held on A, 'Clone VFO A->B'): B then reads A's frequency and mode; VFO B taken to a band by its band key
    starts where A has that band. Each step done on both radios, compared. The setting, VFO A's and VFO B's places put
    back"""
    cb = __import__("suite_cover_b")
    oc = _oc()
    res = {}
    keep = {}
    try:
        for n, r in _both(o):
            keep[n] = {"indep": _disp(r).get("indep_vfo")}
        for n, r in _both(o):
            oc.classic(r)
        _both_do(o, lambda r: _vfo_to(r, 0))
        o.both({"freq": 14200000, "mode": 2})
        _both_do(o, lambda r: _vfo_to(r, 1))
        keep["b"] = (int(o.r[H.A].state.get("freq", 0)), int(o.r[H.A].state.get("mode", 2)))
        _both_do(o, lambda r: _vfo_to(r, 0))
        with o.step("Independent VFOs on (the web), read back") as st:
            for n, r in _both(o):
                code, ans = _web(r, "/api/display", "POST", {"name": "indep_vfo", "val": 1})
                if code != 200 or str(_disp(r).get("indep_vfo")) != "1" or oa.cfg(r, "indep_vfo") != "1":
                    raise Refused(f"{n}: indep_vfo not taken ({code} {ans})")
            st.confirm("on")
        with o.step("B 7.100 LSB, A 14.200 USB; a band key on A moves A only, B back as it was") as st:
            _both_do(o, lambda r: _vfo_to(r, 1))
            o.both({"freq": 7100000, "mode": 0})
            _both_do(o, lambda r: _vfo_to(r, 0))
            o.both({"freq": 14200000, "mode": 2})
            fa = _both_do(o, lambda r: cb.ctap(r, "BAND_UP"))
            fb = _both_do(o, lambda r: _vfo_to(r, 1))
            res["band_key"] = {"a_after": fa, "b": fb}
            if fa[0] < 18000000 or fb[:2] != (7100000, 0):
                raise Refused(f"A after BAND UP {fa}, B {fb} (7.100 LSB wanted)")
            _both_do(o, lambda r: _vfo_to(r, 0))
            st.confirm(f"A {fa[0]}, B 7.100 LSB")
        with o.step("both GUIs restarted: B still 7.100 LSB") as st:
            for n in (H.A, H.B):
                oa.gui_restart(o, n, "independent VFOs after a restart")
            for n, r in _both(o):
                oc.classic(r)
            fb2 = _both_do(o, lambda r: _vfo_to(r, 1))
            res["after_restart"] = fb2
            if fb2[:2] != (7100000, 0):
                raise Refused(f"after the restart B reads {fb2}")
            _both_do(o, lambda r: _vfo_to(r, 0))
            st.confirm("kept")
        with o.step("A=B (AB held on A): B reads A's frequency and mode") as st:
            fa = _both_do(o, lambda r: None)
            t0 = time.time()
            _both_do(o, lambda r: cb.chold(r, "AB"))
            said = [m for m in oa.msgs_since(o.r[H.A], t0) if "Clone VFO" in m]
            fb = _both_do(o, lambda r: _vfo_to(r, 1))
            res["a_eq_b"] = {"said": said[:1], "a": fa[:2], "b": fb[:2]}
            if fb[:2] != fa[:2]:
                raise Refused(f"after A=B: A {fa[:2]}, B {fb[:2]} ({said[:1]})")
            st.confirm(f"{said[:1]}, B {fb[:2]}")
        with o.step("VFO B to a band it has no place on: it starts where A has it") as st:
            _both_do(o, lambda r: _vfo_to(r, 0))
            o.both({"freq": 24940000, "mode": 2})
            _both_do(o, lambda r: _vfo_to(r, 1))
            o.both({"freq": 21300000, "mode": 2})
            fb = _both_do(o, lambda r: cb.ctap(r, "BAND_UP"))
            res["b_new_band"] = fb[:2]
            if not 24890000 <= fb[0] <= 24990000:
                raise Refused(f"B on BAND UP from 15 m lands at {fb[0]}")
            if fb[0] != 24940000:
                return None, f"B landed on 12 m at {fb[0]}, not A's 24.940 (it may have had a place there before): " \
                             f"{res}", res
            st.confirm("A's place")
        return True, f"independent VFOs on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        try:
            for n, r in _both(o):
                if keep.get(n):
                    _web(r, "/api/display", "POST", {"name": "indep_vfo", "val": int(keep[n].get("indep") or 0)})
            if keep.get("b"):
                _both_do(o, lambda r: _vfo_to(r, 1))
                o.both({"freq": keep["b"][0], "mode": keep["b"][1]})
            _both_do(o, lambda r: _vfo_to(r, 0))
            o.both({"freq": 14200000, "mode": 2})
        except CATCH as e:
            o.st.ev(f"independent VFOs: not all put back ({e})", "bad")
        oa.home_both(o)


# ==== TCI: Ask before TX with its Allowed list; the server's switch, port and status ====

def _tci_texts(host, port, secs=4.0):
    from remote_ws import Remote
    c = Remote(host, port, timeout=5)
    out, end = [], time.time() + secs
    try:
        while time.time() < end:
            t = c.recv(timeout=0.3)
            if t:
                out.append(t)
                if t.lower().startswith("ready"):
                    break
    finally:
        c.close()
    return out


def _port_open(host, port):
    try:
        socket.create_connection((oa._addr(host), port), 3).close()
        return True
    except OSError:
        return False


def _tci_forget_focus(o, r):
    """The focus on TCI SERVER's Forget all, reached from its Clients dropdown (Operate / Listen only) two detents on,
    past Ask before TX: BROWSER REMOTE's Forget all (after Pair code) would end every browser session, the bench's"""
    _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f) in ("Operate", "Listen only"), "TCI's Clients", 90)
    oa.turn(r, "mfk", 1, SET, rest=0.4)
    mid = oa.focus(r)
    oa.turn(r, "mfk", 1, SET, rest=0.4)
    f = oa.focus(r)
    if _ftext(f) != "Forget all" or f.get("kind") != "button" or "Pair" in _ftext(mid):
        raise Refused(f"{r.name}: two detents past TCI's Clients the focus is {_ftext(f)!r} (after {_ftext(mid)!r}), "
                      f"not TCI's Forget all: not pressed")
    return f


def t_tci_ask(o):
    """On each radio's classic screen with TCI's Ask before TX on (on by default: tci.conf without tx_confirm=0): a new
    TCI client's 'trx:0,true;' is answered not keyed (trx:0,false), the remote's state 'ask' set and the question on
    the screen ('<address> wants to transmit', Allow once, Always, No: read off a picture), the state's tx 0 all along;
    No (the MFK's press) refused, the question gone. A second client answered Always: this computer's address in
    /mnt/tci_allowed.conf and in Settings > General > TCI SERVER's Allowed row; Forget all pressed there: the file and
    the row empty. Nothing keyed (the allowed client never asks to transmit again); tci.conf and the allowed list put
    back (the GUI restarted to read an owner's list again)"""
    import orch_cov_radio as cr
    oc = _oc()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            code, conf = oa.http_json(r, "/api/tci")
            if code != 200 or not isinstance(conf, dict) or not conf.get("enabled"):
                raise Refused(f"{n}: TCI not on ({code})")
            port = int(conf.get("port", 50001))
            me = _ssh(r, "echo ${SSH_CLIENT%% *}").strip()
            allowed0 = _ssh(r, "cat /mnt/tci_allowed.conf 2>/dev/null; true")
            if me in allowed0:
                raise Refused(f"{n}: this computer is allowed already: nothing to ask")
            out["default_on"] = "tx_confirm=0" not in _ssh(r, "cat /mnt/tci.conf 2>/dev/null; true")
            try:
                with oa.file_kept(r, "/mnt/tci.conf", "/mnt/tci_allowed.conf"):
                    c = None
                    try:
                        oc.classic(r)
                        oa.http(r, "/api/tci", "POST", {"enabled": True, "port": port, "trust": conf.get("trust", "operate"),
                                                        "tx_confirm": True})
                        time.sleep(2.6)
                        with o.step(f"{n}: a client's start: not keyed, asked on the screen, No") as st:
                            t0 = time.time()
                            c = cr._tci_client(r, port)
                            c.send("trx:0,true;")
                            ans = cr._tci_answer(c)
                            r.wait("the question", lambda: r.state.get("ask") == 1, 4)
                            p, txt = oa.popup_text(o, r, "tci ask question")
                            bench.tap(r, "MFK")
                            r.wait("the question closed", lambda: r.state.get("ask") == 0, 4)
                            keyed = any(on for t, on in r.tx_hist if t >= t0)
                            out["no"] = {"answer": ans, "text": oa.ocr_has(txt, "wants to transmit"),
                                         "choices": all(_words(txt, w) for w in ("Allow once", "Always")), "keyed": keyed}
                            if not ans or "false" not in ans.lower() or keyed or not out["no"]["text"]:
                                raise Refused(f"{n}: {out['no']}")
                            st.confirm(str(out["no"]))
                        c.close()
                        c = None
                        with o.step(f"{n}: Always: in tci_allowed.conf and Settings' Allowed row; Forget all empties both") \
                                as st:
                            c = cr._tci_client(r, port)
                            c.send("trx:0,true;")
                            cr._tci_answer(c)
                            r.wait("the question again", lambda: r.state.get("ask") == 1, 4)
                            r.send("knob mfk -1")
                            time.sleep(0.4)
                            bench.tap(r, "MFK")
                            r.wait("the question closed", lambda: r.state.get("ask") == 0, 4)
                            c.close()
                            c = None
                            time.sleep(1.0)
                            file1 = _ssh(r, "cat /mnt/tci_allowed.conf 2>/dev/null; true")
                            _settings(o, r, "General")
                            try:
                                _tci_forget_focus(o, r)
                                txt1 = _page_text(o, r, "tci allowed row")
                                _mfk(r)
                                time.sleep(1.5)
                                txt2 = _page_text(o, r, "tci allowed forgotten")
                            finally:
                                _close_settings(r)
                            file2 = _ssh(r, "cat /mnt/tci_allowed.conf 2>/dev/null; true")
                            nw = _nw()
                            out["always"] = {"file": me in file1, "row": nw._addr_seen(me, txt1),
                                             "forgotten_file": me not in file2, "forgotten_row": not nw._addr_seen(me, txt2)}
                            if not all(out["always"].values()):
                                raise Refused(f"{n}: {out['always']}")
                            st.confirm(str(out["always"]))
                    finally:
                        if c is not None:
                            c.close()
            finally:
                # the GUI reads the list only at its start: its emptied list would be written over the one put
                # back at its next save, so read again whatever happened above
                if allowed0.strip():
                    oa.gui_restart(o, n, "the owner's TCI allowed list read again")
        return True, f"TCI's Ask before TX, Always and Forget all on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


def t_tci_server(o):
    """On each radio: GET /api/tci on, its port; a WebSocket client there gets 'protocol:' and 'ready;'; while it is
    connected Settings > General > TCI SERVER's 'Connected from' names this computer's address (read off the page);
    turned off (POST /api/tci enabled false) the port refuses; on again at port 50011: 50011 answers 'ready;', the old
    port refuses. tci.conf put back as found (POST with its values) and the old port answering again"""
    nw = _nw()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            code, conf = oa.http_json(r, "/api/tci")
            if code != 200 or not isinstance(conf, dict) or not conf.get("enabled"):
                raise Refused(f"{n}: TCI not on ({code})")
            port = int(conf.get("port", 50001))
            me = _ssh(r, "echo ${SSH_CLIENT%% *}").strip()
            body0 = {"enabled": True, "port": port, "trust": conf.get("trust", "operate"),
                     "tx_confirm": bool(conf.get("tx_confirm", True))}
            try:
                with o.step(f"{n}: port {port}: protocol and ready; 'Connected from' names this computer") as st:
                    texts = _tci_texts(r.host, port)
                    from remote_ws import Remote
                    c = Remote(r.host, port, timeout=5)
                    try:
                        time.sleep(1.5)
                        _settings(o, r, "General")
                        try:
                            _fwalk(o, r, lambda f: f.get("kind") == "dropdown" and _ftext(f) in ("Operate", "Listen only"),
                                   "TCI's Clients", 90)
                            txt = _page_text(o, r, "tci connected from")
                        finally:
                            _close_settings(r)
                    finally:
                        c.close()
                    out.update(protocol=any(t.lower().startswith("protocol:") for t in texts),
                               ready=any(t.lower().startswith("ready") for t in texts), client=nw._addr_seen(me, txt))
                    if not all((out["protocol"], out["ready"], out["client"])):
                        raise Refused(f"{n}: {out} (texts {texts[:3]})")
                    st.confirm("protocol, ready, the client named")
                with o.step(f"{n}: off: the port refuses; on at 50011: it answers, {port} refuses") as st:
                    oa.http(r, "/api/tci", "POST", dict(body0, enabled=False))
                    off = _wait("the port closed", lambda: not _port_open(r.host, port), 15, 1)
                    oa.http(r, "/api/tci", "POST", dict(body0, port=50011))
                    texts = _wait("50011 ready", lambda: (lambda t: t if any(x.lower().startswith("ready") for x in t)
                                                          else None)(_tci_texts(r.host, 50011)), 15, 1)
                    out.update(off=bool(off), new_port=bool(texts), old_closed=not _port_open(r.host, port))
                    if not out["old_closed"]:
                        raise Refused(f"{n}: {port} still open on 50011")
                    st.confirm("refused off, 50011 on")
            finally:
                oa.http(r, "/api/tci", "POST", body0)
                try:
                    _wait("the old port back", lambda: _port_open(r.host, port), 15, 1)
                except Refused:
                    o.st.ev(f"{n}: TCI's port {port} not answering after the put-back", "bad")
        return True, f"TCI's switch, port, ready and status on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ==== settings-general-transverters and settings-general-wr12-switch ====

def t_transverters(o):
    """Both radios alike: the transverters' shifts 0 (off) by default (cfg?, no 2 m or 70 cm in the band list without
    them; the X6200 with its WR12 off); transverter 0 set 144-146 MHz with a 116 MHz shift on both (cfg): the band list
    gains it, 'set freq 145500000' taken on both and rigctl's 'f' says 145500000 (the base on its 29.5 MHz IF);
    transverter 1 set 432-438 MHz with 404 MHz: 432.100 taken likewise; on the X6200 with the WR12 on, the transverter
    wins on 2 m (the GUI log asks the WR12 nothing there). Shift 0 again: 2 m gone from the band list. Both back on
    14.200 before the settings are put back"""
    import suite_more
    res = {}
    names = ["transverter_0_from", "transverter_0_to", "transverter_0_shift", "transverter_1_from",
             "transverter_1_to", "transverter_1_shift"]
    try:
        with o.step("the shifts 0 by default; no 2 m or 70 cm in the band list") as st:
            for n, r in _both(o):
                sh = [oa.cfg(r, x) for x in ("transverter_0_shift", "transverter_1_shift")]
                bands = _bands(r)
                wr = n == H.B and str(_disp(r).get("wr12")) == "1"
                res[n] = {"shifts": sh, "2m_listed": _has_band(bands, 144000000, 146000000), "wr12": wr}
                if sh != ["0", "0"]:
                    o.st.ev(f"{n}: a transverter set by the owner ({sh}): its default not judged", "radio")
                elif res[n]["2m_listed"] and not wr:
                    raise Refused(f"{n}: 2 m in the band list with no transverter")
            st.confirm(str(res))
        with contextlib.ExitStack() as ex:
            for r in o.r.values():
                ex.enter_context(oa.cfg_kept(r, {k: oa.cfg(r, k) for k in names}))
            with o.step("transverter 0: 144-146 MHz, shift 116 MHz on both: listed, 145.500 taken, rigctl") as st:
                t0 = time.time()
                for r in o.r.values():
                    bench.cfg_set(r, "transverter_0_from", 144000000)
                    bench.cfg_set(r, "transverter_0_to", 146000000)
                    bench.cfg_set(r, "transverter_0_shift", 116000000)
                for n, r in _both(o):
                    if not _has_band(_bands(r, t0), 144000000, 146000000):
                        raise Refused(f"{n}: 2 m not in the band list with the transverter")
                marks = {n: _log_mark(r) for n, r in _both(o)}
                o.both({"freq": 145500000, "mode": 2})
                for n, r in _both(o):
                    f = suite_more.rig(r.host, ["f"])[0].split()[:1]
                    res[n]["rig_2m"] = f
                    if f != ["145500000"]:
                        raise Refused(f"{n}: rigctl f {f} on 145.500")
                    if n == H.B and res[n]["wr12"] and re.search(r"wr12: .*(freq|tune|F\d)", _log_since(r, marks[n])):
                        raise Refused("x6200: the WR12 asked on 2 m with a transverter there")
                st.confirm("listed, taken, rigctl 145500000")
            with o.step("transverter 1: 432-438 MHz, shift 404 MHz: 432.100 taken") as st:
                for r in o.r.values():
                    bench.cfg_set(r, "transverter_1_from", 432000000)
                    bench.cfg_set(r, "transverter_1_to", 438000000)
                    bench.cfg_set(r, "transverter_1_shift", 404000000)
                o.both({"freq": 432100000, "mode": 2})
                for n, r in _both(o):
                    f = suite_more.rig(r.host, ["f"])[0].split()[:1]
                    res[n]["rig_70cm"] = f
                    if f != ["432100000"]:
                        raise Refused(f"{n}: rigctl f {f} on 432.100")
                st.confirm("taken")
            with o.step("shift 0 again: 2 m gone from the band list") as st:
                o.both({"freq": 14200000, "mode": 2})
                t1 = time.time()
                for r in o.r.values():
                    bench.cfg_set(r, "transverter_0_shift", 0)
                    bench.cfg_set(r, "transverter_1_shift", 0)
                for n, r in _both(o):
                    if _has_band(_bands(r, t1), 144000000, 146000000) and not res[n]["wr12"]:
                        raise Refused(f"{n}: 2 m still listed with the shift 0")
                st.confirm("gone")
        return True, f"the transverters off by default, on with a shift, off again, on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        try:
            o.both({"freq": 14200000, "mode": 2})
        except Refused:
            pass
        oa.home_both(o)


def t_wr12_switch(o):
    """The X6200's WR12 RECEIVER > WR12 on HOST (web Display: POST /api/display wr12): off by default (params.db has no
    row, or 0, unless the owner turned it on: said); on: the band list gains 4 m, 2 m and 70 cm (54 MHz-1 GHz) and
    'set freq 145500000' is taken in 2 m's own mode: the one saved there, else NFM (the state's mode 7) its first
    time; switched off while on 2 m: the dial goes to the band
    below (under 144 MHz). The X6200 set apart from the X6100 for it (declared), the setting put back, both alike"""
    r = o.r[H.B]
    res = {}
    v0 = None
    try:
        with o.step("x6200: WR12 on HOST as found, its default") as st:
            v0 = int(_disp(r).get("wr12", 0))
            row = _sy()._sqlite_val(r, "wr12")
            res.update(found=v0, row=row or "(none: the default)")
            if v0 and row != "1":
                raise Refused(f"x6200: the web says on, params.db {row!r}")
            st.confirm(f"{'on (the owner turned it on)' if v0 else 'off'}; params.db {res['row']}")
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED}, "wr12-switch: the X6200 on VHF, the X6100 "
                                                                         "waits on HF"):
            with o.step("x6200: on: 4 m, 2 m, 70 cm listed; 145.500 taken in 2 m's mode") as st:
                t0 = time.time()
                code, ans = _web(r, "/api/display", "POST", {"name": "wr12", "val": 1})
                if code != 200:
                    raise Refused(f"x6200: wr12 on refused: {code} {ans}")
                bands = _bands(r, t0)
                res["listed"] = {b: _has_band(bands, lo, hi) for b, lo, hi in (("4m", 70000000, 70500000),
                                                                               ("2m", 144000000, 146000000),
                                                                               ("70cm", 430000000, 440000000))}
                if not res["listed"]["2m"] or not res["listed"]["70cm"]:
                    raise Refused(f"x6200: the band list with the WR12: {res['listed']}")
                # the mode 2 m keeps (VFO A's, saved when it was last there), else NFM, its first time (12-04: the
                # X6200's 2 m had USB saved from an earlier visit, and came back in it, as every band does)
                saved = _ssh(r, "sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db \"select p.val from band_params p "
                                "join bands b on b.id = p.bands_id where p.name = 'vfoa_mode' and 145500000 between "
                                "b.start_freq and b.stop_freq\"; true").strip()
                want = int(saved) if saved.isdigit() else 7
                res["mode_2m_saved"] = saved or "(none: NFM, its first time)"
                with bench.transition():
                    r.send("set freq 145500000")
                    r.wait("145.500", lambda: int(r.state.get("freq", 0)) == 145500000, 6)
                time.sleep(1.0)
                res["mode_2m"] = int(r.state.get("mode", -1))
                if res["mode_2m"] != want:
                    raise Refused(f"x6200: on 2 m in mode {res['mode_2m']}, not {want} ({res['mode_2m_saved']})")
                st.confirm(f"{res['listed']}, mode {want} ({res['mode_2m_saved']})")
            with o.step("x6200: off while on 2 m: the band below") as st:
                with bench.transition():
                    _web(r, "/api/display", "POST", {"name": "wr12", "val": 0})
                    f = _wait("off 2 m", lambda: (lambda x: x if x and x < 144000000 else None)(
                        int(r.state.get("freq", 0))), 8, 0.3)
                res["after_off"] = f
                st.confirm(f"{f} Hz")
        return True, f"the X6200's WR12 switch: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        if v0 is not None:
            _web(r, "/api/display", "POST", {"name": "wr12", "val": v0})
        try:
            bench.sync_pair([o.r[H.A], r], {"freq": int(o.r[H.A].state.get("freq", 14200000)),
                                            "mode": int(o.r[H.A].state.get("mode", 2))})
        except Refused:
            pass
        oa.home_both(o)


# ==== settings-info-broadcast-list: Update whole, offline, the list kept, its names in use ====

BC_FILES = ["/mnt/broadcast.csv", "/mnt/broadcast.csv.bak", "/mnt/broadcast.info"]
BC_TOOL = "/usr/sbin/x6100-broadcast-update"
BC_OFFLINE = "#!/bin/sh\nX6100_EIBI_URL='http://bench-offline.invalid/{}' exec python3 /tmp/bench_bc_real \"$@\"\n"

BC_ONAIR = r'''
import csv, datetime, json
now = datetime.datetime.utcnow(); hm = now.hour * 100 + now.minute
ham = [(1800, 2000), (3500, 4000), (5330, 5410), (7000, 7300), (10100, 10150), (14000, 14350), (18068, 18168),
       (21000, 21450), (24890, 24990), (28000, 29700)]
best = None
for row in csv.reader(open("/mnt/broadcast.csv", encoding="utf-8", errors="replace"), delimiter=";"):
    try:
        khz = float(row[0]); a, b = row[1].split("-"); a, b = int(a), int(b)
    except (ValueError, IndexError):
        continue
    name = row[4].strip()
    on = a <= hm < b if a < b else (hm >= a or hm < b)
    if on and 5900 <= khz <= 15800 and not any(lo <= khz <= hi for lo, hi in ham) and len(name.split()[0]) >= 4:
        best = (khz, name); break
print("RESULT " + json.dumps(best))
'''


def t_broadcast_list(o):
    """On each radio, on the owner's internet word, the broadcast files kept: Settings > Info > Broadcast list's
    Update pressed (the MFK on its button): the download's progress file seen, then 'Broadcast list updated: N
    stations, season X.' on the page, broadcast.info and broadcast.csv new (the old one kept as .bak); 'In use:
    season X, ... N stations' when Info opens again; a station on the air now in the new list tuned on both (AM, the
    classic screen): its name in the frequency strip (the names from the new list at once). Then Update with the
    helper pointed at a name that does not resolve (a wrapper bound over it, undone after): 'No internet connection'
    on the page and the list in use unchanged. The files put back and the GUI restarted (planned) to read them"""
    H.owner_gate("internet", "the EiBi broadcast list downloaded on both radios")
    oc = _oc()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _sy()._kept_mnt(r, BC_FILES, "broadcast"):
                try:
                    with o.step(f"{n}: Update: progress, 'updated: N stations, season', the files new") as st:
                        i0 = _ssh(r, "cat /mnt/broadcast.info 2>/dev/null; true").split()
                        _settings(o, r, "Info")
                        _fwalk(o, r, lambda f: _ftext(f) == "Update" and f.get("kind") == "button",
                               "the Broadcast list's Update", 60)
                        _mfk(r)
                        prog = None
                        end = time.time() + 300
                        i1 = i0
                        while time.time() < end:
                            pr = _ssh_q(r, "cat /mnt/.broadcast.progress 2>/dev/null; true").split()
                            if pr and prog is None:
                                prog = pr
                            i1 = _ssh_q(r, "cat /mnt/broadcast.info 2>/dev/null; true").split()
                            if i1 != i0 and len(i1) >= 3:
                                break
                            time.sleep(1.0)
                        time.sleep(2)
                        txt = _page_text(o, r, "broadcast updated")
                        bak = "YES" in _ssh(r, "[ -f /mnt/broadcast.csv.bak ] && echo YES; true")
                        out.update(progress=bool(prog), info=i1[:3], bak=bak,
                                   said=bool(re.search(r"BROADCAST\s*LIST\s*UPDATED", txt.upper())))
                        if i1 == i0 or not out["said"] or not bak:
                            raise Refused(f"{n}: {out} ({' '.join(txt.split())[:120]!r})")
                        if not prog:
                            o.st.ev(f"{n}: the progress file not caught (a fast download)", "radio")
                        st.confirm(f"season {i1[0]}, {i1[2]} stations")
                    with o.step(f"{n}: Info opened again: 'In use: season ..., N stations'") as st:
                        _close_settings(r)
                        _settings(o, r, "Info")
                        _fwalk(o, r, lambda f: _ftext(f) == "Update" and f.get("kind") == "button",
                               "the Broadcast list's Update", 60)
                        txt = _page_text(o, r, "broadcast in use")
                        n_txt = f"{int(i1[2]):,}" if i1[2].isdigit() else i1[2]
                        out["in_use"] = _words(txt, "In use") and oa.squash(n_txt) in oa.squash(txt)
                        if not out["in_use"]:
                            raise Refused(f"{n}: Info reads {' '.join(txt.split())[:140]!r}")
                        st.confirm("in use")
                    _close_settings(r)
                    with o.step(f"{n}: a station on the air now from the new list: its name in the strip") as st:
                        st_ = _result(_py(r, BC_ONAIR))
                        if not st_:
                            out["strip"] = None
                            st.confirm("no station on the air in 5.9-15.8 MHz now: not judged")
                        else:
                            khz, name = st_
                            o.both({"freq": int(khz * 1000), "mode": 6})
                            oc.classic(r)
                            time.sleep(2)
                            p = oa.shot(o, r, "broadcast name in the strip")
                            # the strip's row as one line too: its framed name tag was not read sparse ('BC Radio
                            # Casa AM (P)' on both, 12-04: the frame's lines around it)
                            txt = oa.ocr(p, box=(0, 40, 800, 120), psm=11, scale=3) + "\n" + \
                                oa.ocr(p, box=(0, 70, 800, 112), psm=7, scale=3)
                            # accents folded: the strip's font has none ('Rádio Casa AM' shows as 'Radio Casa
                            # AM', 12-04)
                            import unicodedata
                            fold = "".join(c for c in unicodedata.normalize("NFKD", name.split()[0])
                                           if not unicodedata.combining(c))
                            out["strip"] = oa.squash(fold) in oa.squash(txt)
                            st.confirm(f"{khz} kHz: {'named' if out['strip'] else 'name not read'}")
                    with o.step(f"{n}: Update offline: 'No internet connection', the list unchanged") as st:
                        i2 = _ssh(r, "cat /mnt/broadcast.info; md5sum /mnt/broadcast.csv").split()
                        bench.ssh(r.host, f"cp {BC_TOOL} /tmp/bench_bc_real && cat > /tmp/bench_bc_wrap && chmod +x "
                                          f"/tmp/bench_bc_wrap && mount -o bind /tmp/bench_bc_wrap {BC_TOOL}",
                                  timeout=30, input=BC_OFFLINE)
                        try:
                            _settings(o, r, "Info")
                            _fwalk(o, r, lambda f: _ftext(f) == "Update" and f.get("kind") == "button",
                                   "the Broadcast list's Update", 60)
                            _mfk(r)
                            txt = ""
                            for _ in range(10):
                                time.sleep(2)
                                txt = _page_text(o, r, "broadcast offline")
                                if _words(txt, "No internet connection"):
                                    break
                        finally:
                            _close_settings(r)
                            _ssh_q(r, f"umount {BC_TOOL}; rm -f /tmp/bench_bc_wrap /tmp/bench_bc_real")
                        i3 = _ssh(r, "cat /mnt/broadcast.info; md5sum /mnt/broadcast.csv").split()
                        out.update(offline=_words(txt, "No internet connection"), kept=i2 == i3)
                        if not out["offline"] or not out["kept"]:
                            raise Refused(f"{n}: offline said {out['offline']}, the list kept {out['kept']}")
                        st.confirm("said, kept")
                finally:
                    _close_settings(r)
                    _ssh_q(r, f"grep -q ' {BC_TOOL} ' /proc/mounts && umount {BC_TOOL}; true")
            oa.gui_restart(o, n, "the broadcast list put back: read again")
        if any(v.get("strip") is False for v in res.values()):
            return None, f"the broadcast list updated, in use, offline said; a station's name not read in the strip " \
                         f"(the pictures): {res}", res
        return True, f"the broadcast list's Update whole on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ==== block-trx: the TX register alone after a register block that did not get through ====

_BLOCK_FAIL = "register block not sent"
_TRX_LINE = "the TX register alone"


def _log_utc(line):
    """The UTC seconds of a base_i2c.log line ('2026-12-04 23:57:12 UTC ...') or a start_trace line ('2026-12-04
    19:11:21Z, up ...'); None for another"""
    import calendar
    m = re.match(r"(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)(?: UTC|Z)", line)
    return calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)) if m else None


def t_block_trx(o):
    """On each radio, read from its own logs, nothing sent to its base: the running GUI has the rule (its binary says
    'the TX register alone'); every 'register block not sent' in /mnt/base_i2c.log since this GUI started says the TX
    register was sent alone right after it (radio.c, hw_resend_trx: a block the base took only part of keyed the
    X6100's base by itself for 1.2 s, 2026-12-04), and when it got through, no 'base still in TX ... nothing keying it
    from the GUI' within 3 s after. None since the start: the rule is there, nothing to judge yet (said so)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the GUI has the rule; each failed block since its start sent the TX register alone") as st:
                has = _ssh(r, f"grep -c '{_TRX_LINE}' /usr/sbin/x6100_gui 2>/dev/null; true").strip()
                if not has.isdigit() or int(has) == 0:
                    raise Refused(f"{n}: the running GUI has no '{_TRX_LINE}' (a GUI from before the rule)")
                start = _ssh(r, "grep 'GUI start,' /mnt/app_logs/start_trace.txt 2>/dev/null | tail -1; true").strip()
                t0 = _log_utc(start)
                if t0 is None:
                    raise Refused(f"{n}: the GUI's start not read in start_trace.txt ({start[:60]!r})")
                lines = [(t, ln) for ln in _ssh(r, "cat /mnt/base_i2c.log.1 /mnt/base_i2c.log 2>/dev/null; true")
                         .splitlines() for t in [_log_utc(ln)] if t is not None and t >= t0]
                fails = [(t, ln) for t, ln in lines if _BLOCK_FAIL in ln]
                bare = [ln for t, ln in fails if _TRX_LINE not in ln]
                if bare:
                    raise Refused(f"{n}: a failed block without the TX register sent alone: {bare[-1]!r}")
                stuck = [ln for t, ln in fails if f"{_TRX_LINE} sent" in ln
                         for t2, l2 in lines if "nothing keying it from the GUI" in l2 and 0 <= t2 - t <= 3]
                if stuck:
                    raise Refused(f"{n}: the base still in TX after the TX register went alone: {stuck[-1]!r}")
                out.update(since=start[:20], failed=len(fails),
                           alone_sent=len([1 for t, ln in fails if f"{_TRX_LINE} sent" in ln]))
                st.confirm(f"{len(fails)} failed blocks since the start, each with the TX register sent alone")
        quiet = [n for n, v in res.items() if not v.get("failed")]
        return True, (f"the TX register alone after a failed block on both: {res}" +
                      (f" ({', '.join(quiet)}: no failed block since its start, the rule in its GUI)" if quiet else "")), res
    except CATCH as e:
        return False, _err(e), res


# ==== temp-on-screen: the temperature on the main screen, the Sentry's titles, Ops Room, Amber Trey ====

def _temp_c(r):
    """The temperature the GUI shows: the processor's thermal zone, else the power chip's (as clock.c reads them)"""
    t = _ssh(r, "cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null; true").strip()
    if t.lstrip("-").isdigit() and int(t) > -100000:
        return (int(t) + 500) // 1000, "cpu"
    # the power chip's, as clock.c's pmic_temp: the axp IIO device's (raw + offset) * scale, in m°C (the X6100's)
    p = _ssh(r, "for d in /sys/bus/iio/devices/iio:device*; do case $(readlink -f $d) in *axp*) [ -r $d/in_temp_raw ] "
                "&& { cat $d/in_temp_raw; cat $d/in_temp_offset 2>/dev/null || echo 0; cat $d/in_temp_scale; break; };; "
                "esac; done; true").split()
    try:
        raw, off, scale = int(p[0]), int(p[1]), float(p[2])
    except (IndexError, ValueError):
        return None, "pmu"
    return (round((raw + off) * scale) + 500) // 1000, "pmu"


OPS_TEMP_BOX = (660, 4, 760, 20)            # Ops Room's clock frame: EXTERNAL, the temperature, the battery's %


def _temps_read(text):
    """The 'NNC' figures in an OCR text (the slashed zero as 8/9/O read too)"""
    t = text.upper().replace("O", "0")
    return [int(x) for x in re.findall(r"(?<![\d.])(\d{2})\s?[C°](?![A-Z])", t)]


_TEMP_LETTERS = str.maketrans("SBEAO", "58880")     # the pixel font's digits read as letters in 'NNC'


def _temp_alike(v):
    """v and what it is when a digit read 8 or 9 was the pixel font's slashed zero ('60C' read 68, 12-05)"""
    s = f"{v:02d}"
    out = {v}
    for i, ch in enumerate(s):
        if ch in "89":
            out.add(int(s[:i] + "0" + s[i + 1:]))
    return out


def _temp_ok(vals, want, tol=3):
    return want is None and bool(vals) or any(abs(a - want) <= tol for v in vals for a in _temp_alike(v))


def t_temp(o):
    """On each radio, the temperature (the processor's thermal zone, read every 5 s by the GUI) in whole degrees: on
    the classic screen's top bar ('NNC'), in the Sentry's page A title, on page G (the X6200's alternating 'CPU nnC'
    and 'PMU nnC' every 4 s: pictures timed to the clock's blocks, both seen), in the Ops Room theme (its folder
    copied from the source's themes/ to /mnt/themes when not there, removed after) and in Amber Trey's status line
    (cfg theme_name, live). Each within 3 degrees of the zone's reading; the theme and the font put back as found"""
    oc = _oc()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            want, src = _temp_c(r)
            out["zone"] = want
            with o.step(f"{n}: the classic screen's top bar") as st:
                oc.classic(r)
                time.sleep(6)
                # read several ways, and the figure after the battery's % with its C read as 0 or U ('§99% 420',
                # '99% 42U', 'g2C': the X6100's 42C, 12-04)
                p = oa.shot(o, r, "top bar temperature")
                t = " ".join([oa.ocr(p, box=TOP_BAR, psm=11, scale=k) for k in (3, 2)] +
                             [oa.ocr(p, box=(628, 34, 800, 62), psm=m, scale=3) for m in (7, 11)])
                vals = _temps_read(t) + [int(x) for x in re.findall(r"\d%\s*(\d{2})[C0OU°]?(?=\s|$)",
                                                                    " ".join(t.upper().split()))]
                # the X6200's '91% 1h21 58C' (the battery's time between): '58C' read 'Sec', 'Sac' (12-05)
                vals += [int(a.translate(_TEMP_LETTERS) + b.translate(_TEMP_LETTERS)) for a, b in
                         re.findall(r"(?:\d%|\dH\d{2})\s+([0-9SB])([0-9OSBEA])\s?[CUO0°](?=\s|\||$)",
                                    " ".join(t.upper().split()))]
                out["classic"] = vals
                if not _temp_ok(vals, want):
                    raise Refused(f"{n}: the top bar reads {vals}, the zone {want} C")
                st.confirm(f"{vals}")
            with o.step(f"{n}: the Sentry's page A title") as st:
                bench.open_page(r, "A")
                time.sleep(2)
                # both title lines (the temperature is on the second, y 24-38: the box stopped at 30, 12-04), and
                # the figure after the clock's zone with its C read as 0 ('22:06 EST 440 99%')
                # the second line alone too, at scale 4 and stretched, and S for 5 ('59C' read 'S9C' in the whole
                # title, the X6200, 12-05)
                p = oa.shot(o, r, "sentry title temperature")
                t = "\n".join([oa.ocr(p, box=(0, 0, 800, 44), psm=11, scale=3),
                               oa.ocr(p, box=(0, 24, 800, 44), psm=7, scale=4),
                               oa.ocr(p, box=(0, 24, 800, 44), psm=7, scale=3, stretch=True)])
                after = r"\d{1,2}:\d{2}\s*[A-Z]{2,5}\s+([0-9SB])([0-9OSBEA])[C°0O]?(?=\s|$)"
                vals = _temps_read(t) + [int(a.translate(_TEMP_LETTERS) + b.translate(_TEMP_LETTERS))
                                         for a, b in re.findall(after, " ".join(t.upper().split()))]
                out["sentry_a"] = vals
                if not _temp_ok(vals, want):
                    raise Refused(f"{n}: page A's title reads {vals}")
                st.confirm(f"{vals}")
            with o.step(f"{n}: page G: 'CPU nnC'" + (" and 'PMU nnC' in turn" if n == H.B else "")) as st:
                oa.page_both(o, "G")
                seen = {}
                for k in range(4):
                    # CPU in the clock's even 4 s blocks, PMU in the odd ones (app_sentry.c, the X6200): each picture
                    # taken early in a block, CPU's and PMU's in turn (three 7.5 s apart all fell in CPU's, 12-05)
                    half = k % 2
                    end = time.time() + 9
                    while time.time() < end and not (half * 4 + 0.4 <= time.time() % 8 < half * 4 + 1.4):
                        time.sleep(0.1)
                    p = oa.shot(o, r, f"page G temperature {k + 1}")
                    txt = (oa.ocr(p, psm=11, scale=2, upright=True) + "\n" + oa.ocr(p, psm=11, scale=2)).upper()
                    for tag in ("CPU", "PMU"):
                        # its C read as 0 or a euro sign too ('PMU 440', 'PMU 44€': the X6100's PMU 44C, 12-04)
                        # and S for 5 ('CPU S9C', 12-05)
                        m = re.search(tag + r"\s*([0-9SB]\d)\s?[C0€]?(?!\d)", txt.replace("O", "0"))
                        if m:
                            seen[tag] = int(m.group(1).translate(_TEMP_LETTERS))
                    if len(seen) == 2 or (seen and n != H.B):
                        break
                out["g"] = seen
                if not seen or (n == H.B and len(seen) < 2):
                    raise Refused(f"{n}: page G showed {seen}")
                st.confirm(str(seen))
                oa.page_both(o, "A")
            theme0, font0 = oa.cfg(r, "theme_name"), oa.cfg(r, "font")
            added = False
            try:
                with o.step(f"{n}: the Ops Room theme: the temperature in its frames") as st:
                    if "YES" not in _ssh(r, "[ -d '/mnt/themes/Ops Room' ] && echo YES; true"):
                        _ssh(r, "mkdir -p /mnt/themes")
                        subprocess.run(["scp", "-4", "-q", "-r", "-o", "BatchMode=yes", os.path.join(TOP, "themes",
                                        "Ops Room"), f"root@{r.host}:/mnt/themes/"], check=True, timeout=120)
                        added = True
                    oc.classic(r)
                    bench.cfg_set(r, "theme_name", "Ops Room")
                    time.sleep(6)
                    pic = oa.shot(o, r, "ops room temperature")
                    vals = _temps_read(oa.ocr(pic, psm=11, scale=2))
                    # its small figure in the top right corner, before the battery's % (the whole screen's read
                    # missed it on the X6100, 12-05): read alone, its C as 0 too
                    for kw in (dict(scale=4), dict(scale=3), dict(stretch=True)):
                        vals += [int(x) for x in re.findall(r"(?<![\d.])(\d{2})\s?[C0°](?![\dA-Z%])",
                                                            oa.ocr(pic, box=OPS_TEMP_BOX, psm=7, **kw).upper())]
                    out["ops_room"] = vals
                    if not _temp_ok(vals, want):
                        raise Refused(f"{n}: Ops Room reads {vals}")
                    st.confirm(f"{vals}")
                with o.step(f"{n}: Amber Trey's status line") as st:
                    bench.cfg_set(r, "theme_name", "Amber Trey")
                    time.sleep(6)
                    vals = _temps_read(oa.ocr(oa.shot(o, r, "amber trey temperature"), psm=11, scale=2))
                    out["amber"] = vals
                    if not _temp_ok(vals, want):
                        raise Refused(f"{n}: Amber Trey reads {vals}")
                    st.confirm(f"{vals}")
            finally:
                try:
                    bench.cfg_set(r, "theme_name", theme0)
                    bench.cfg_set(r, "font", font0)
                except CATCH as e:
                    o.st.ev(f"{n}: the theme not put back by cfg ({e}): put back by a restart", "bad")
                    oa.gui_restart(o, n, "the theme put back")
                if added:
                    _ssh_q(r, "rm -rf '/mnt/themes/Ops Room'")
        return True, f"the temperature on every screen that shows it, on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ---- the coverage map and the rows ----

COVERS = {
    "sp-alc-cw x6100>x6200": (["alc-cw-grey"], []),
    "sp-alc-cw x6200>x6100": (["alc-cw-grey"], []),
    "sp-alc-ft8 x6100>x6200": (["alc-digital-reading"], []),
    "sp-alc-ft8 x6200>x6100": (["alc-digital-reading"], []),
    "sp-log-call x6100>x6200": (["log-quick-qso-decoder-call"], []),
    "sp-log-call x6200>x6100": (["log-quick-qso-decoder-call"], []),
    "sp-text-log x6100>x6200": (["text-log-file", "text-log-settings"], []),
    "sp-text-log x6200>x6100": (["text-log-file", "text-log-settings"], []),
    "sp-eth-none": (["ethernet-no-adapter"], []),
    "sp-eth-adapter": (["ethernet-adapter-gateway", "settings-wireless-ethernet"], []),
    "sp-eth-no-gateway": (["ethernet-no-gateway"], []),
    "sp-usb-tether": (["usb-tethering"], []),
    "sp-ntp-clock": (["network-ntp-clock"], []),
    "sp-wifi-retry-long": (["network-wifi-auto-retry"], []),
    "sp-wifi-join-all": (["settings-wireless-wifi-join"], []),
    "sp-wifi-static": (["settings-wireless-wifi-static"], []),
    "sp-network-name": (["settings-wireless-network-name"], []),
    "sp-ts-wireless": (["settings-wireless-tailscale", "tailscale-login"], []),
    "sp-ts-download": (["tailscale-enable-download"], []),
    "sp-ts-name-follows": (["tailscale-name-follows"], []),
    "sp-upd-auto-rollback": (["system-update-auto-rollback"], []),
    "sp-upd-manual-rollback": (["system-update-manual-rollback"], []),
    "sp-upd-card-level": (["system-update-card-image-level"], []),
    "sp-upd-check": (["system-update-check"], []),
    "sp-upd-daily": (["system-update-daily-check"], []),
    "sp-upd-integrity": (["system-update-integrity"], []),
    "sp-upd-sd-guard": (["system-update-sd-card-guard"], []),
    "sp-no-base-data": ([], ["no-base-data-warnings"]),
    "sp-plan-auto": ([], ["settings-general-band-plan-auto"]),
    "sp-plan-auto-gps": (["settings-general-band-plan-auto"], []),
    "sp-date-zone": ([], ["settings-general-date-time-zone"]),
    "sp-freq-accel": (["settings-general-freq-acceleration"], []),
    "sp-indep-vfo": (["settings-general-independent-vfos"], []),
    "sp-tci-ask": (["settings-general-tci-ask-before-tx"], []),
    "sp-tci-server": (["settings-general-tci-server"], []),
    "sp-transverters": (["settings-general-transverters"], []),
    "sp-wr12-switch": (["settings-general-wr12-switch"], []),
    "sp-broadcast-list": (["settings-info-broadcast-list"], []),
    "sp-temp": (["temp-on-screen"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    def both_ways(name, what, fn, est):
        return [Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what,
                     lambda o, s=s, l=l: fn(o, s, l), est) for s, l in ((A, B), (B, A))]
    return [
        *both_ways("sp-alc-cw", "CW from the classic screen at 0.1 W then 1 W: ALC about 5 (X6100) / 0 (X6200), the TX "
                   "panel's ALC row grey", t_alc_cw, 180),
        *both_ways("sp-alc-ft8", "FT8 CQs at 1 W: the level on the setting, ALC 3 at most and stepping down over it "
                   "(X6100), the X6200's power alone", t_alc_ft8, 300),
        *both_ways("sp-log-call", "the decoder's confirmed call in Log QSO's box in CW and RTTY, not in USB after CW",
                   t_log_call, 300),
        *both_ways("sp-text-log", "PSK31's TX and RX lines, the 1 MB limit takes the oldest day, Keyboard modes off "
                   "writes nothing, Olivia's line", t_text_log, 600),
        Test("sp-eth-none", "both RX", "no adapter: the API, the web page's 'No Ethernet adapter connected.', no "
             "ETHERNET card on Settings > Wireless", t_eth_none, 120),
        Test("sp-eth-adapter", "both RX (the owner's cable)", "a USB Ethernet adapter on a router: connected, WiFi "
             "held off, Bluetooth on, the card, Static and DHCP, WiFi back unplugged (owner)", t_eth_adapter, 3600),
        Test("sp-eth-no-gateway", "both RX (the owner's cable)", "a cable to a PC: Static without a gateway reaches "
             "its subnet, WiFi keeps the internet, DHCP with no server gives up after ~45 s (owner)", t_eth_no_gateway,
             3600),
        Test("sp-usb-tether", "both RX (the owner's phones)", "Android USB tethering: an address, never the default "
             "nor the ETHERNET card, the phone reaches the radio; an iPhone none (owner)", t_usb_tether, 2400),
        Test("sp-ntp-clock", "both RX", "the start's NTP, the network-up script's three tries 10 s apart, the chip "
             "written, ntpd started again (internet)", t_ntp_clock, 300),
        Test("sp-wifi-retry-long", "both RX (the owner's access point off)", "25 minutes off: 15 s .. 10 min retries, "
             "the chip restarted at most every 10 min, not with a cable, back by themselves (owner)", t_wifi_retry_long,
             3000),
        Test("sp-wifi-join-all", "both RX (the owner's networks)", "the WiFi window: 8-63 characters, the hand mic's "
             "digits, four tries, open, WPA2/WPA3, the refusals, a changed profile (owner)", t_wifi_join_all, 7200),
        Test("sp-wifi-static", "both RX (the owner there)", "a saved network Static at its own address and DHCP again: "
             "rejoined, nmcli manual and auto (owner)", t_wifi_static, 900),
        Test("sp-network-name", "both RX", "the name three ways, <name>.local, Settings' NETWORK NAME card, renamed and "
             "put back (owner_ok_hostname)", t_network_name, 300),
        Test("sp-ts-wireless", "both RX (the owner logs in)", "Settings > Wireless > TAILSCALE whole: status, name, "
             "address, Off/On, Funnel's Public, Log out, the QR code, the logins (internet, owner)", t_ts_wireless, 3600),
        Test("sp-ts-download", "both RX", "Tailscale's download from nothing, broken and resumed, its SHA-256 the pinned "
             "one; put back (internet)", t_ts_download, 2400),
        Test("sp-ts-name-follows", "both RX", "a new network name goes to Tailscale and back (internet, "
             "owner_ok_hostname)", t_ts_name_follows, 400),
        Test("sp-upd-auto-rollback", "both, one at a time", "a test version whose GUI dies three times taken back by "
             "the start loop: status, the notice once, the web in red; state put back (owner)", t_upd_auto_rollback,
             1200),
        Test("sp-upd-manual-rollback", "both, one at a time", "a test version taken back by the web Update page's "
             "button: 'by hand', the card's zImage untouched; state put back (owner)", t_upd_manual_rollback, 900),
        Test("sp-upd-card-level", "both, one at a time", "the card image level: equal says nothing; one more (bound "
             "over image-required) said by status, the web, Settings and once at the start; the kernel's route",
             t_upd_card_level, 600),
        Test("sp-upd-check", "both RX", "x6100-update check and the web's: this model's bundle only; Settings' Check "
             "says the latest (internet)", t_upd_check, 300),
        Test("sp-upd-daily", "both RX", "the daily look: none with no-check in 37 min, the first 5-35 min after its "
             "start, a newer release asked once, No installs nothing (internet)", t_upd_daily, 6600),
        Test("sp-upd-integrity", "both RX", "the updater on the radio in /tmp: a changed byte and the other model's "
             "bundle refused before anything changes, the same files left alone", t_upd_integrity, 120),
        Test("sp-upd-sd-guard", "both RX", "the SD card check on the real card and made-up eMMC/elsewhere/inside "
             "U-Boot ones; bundles outside BOOT and /lib/modules refused", t_upd_sd_guard, 120),
        Test("sp-no-base-data", "both (the owner's base fault)", "no data from the base: the notice's four lines 4 s "
             "apart, the log, the PTT refused, the X6200's POWER ignored (owner)", t_no_base_data, 3600),
        Test("sp-plan-auto", "both RX", "the band plan's Auto: locator R1/R2/R3, the plan following, never US, "
             "country, call or last, the dropdown; the phone's position not taken", t_plan_auto, 300),
        Test("sp-plan-auto-gps", "both RX", "sp-plan-auto's steps and a GPS fix first over the locator (gps)",
             t_plan_auto_gps, 360),
        Test("sp-date-zone", "both RX", "Settings' Zone: 24 zones, Tokyo and Rome at once on the clock, summer time "
             "by the rule, the system's zone linked, the web's zone on the clock too, the log in UTC; put back",
             t_date_zone, 430),
        Test("sp-freq-accel", "both RX", "Freq acceleration None/Lite/Strong and the onset on 20 fast detents; 10 kHz "
             "steps never grow; put back", t_freq_accel, 500),
        Test("sp-indep-vfo", "both RX", "Independent VFOs: a band key moves A only, B kept through a restart, A=B, B "
             "new to a band at A's place", t_indep_vfo, 300),
        Test("sp-tci-ask", "both, one at a time", "TCI's Ask before TX: the question, No refused, Always listed on "
             "Settings, Forget all empties it; nothing keyed", t_tci_ask, 300),
        Test("sp-tci-server", "both RX", "TCI SERVER: protocol and ready, the client named on Settings, off refuses, "
             "another port; put back", t_tci_server, 240),
        Test("sp-transverters", "both RX", "transverters off by default, 2 m and 70 cm with their shifts taken and "
             "listed, rigctl, off again", t_transverters, 200),
        Test("sp-wr12-switch", "X6200", "WR12 on HOST: off by default, on lists 4 m/2 m/70 cm and takes 145.500 in "
             "2 m's mode (NFM its first time), off goes to the band below", t_wr12_switch, 120),
        Test("sp-broadcast-list", "both, one at a time", "the broadcast list's Update whole: progress, updated, in "
             "use, a station's name, offline said and the list kept (internet)", t_broadcast_list, 1200),
        Test("sp-temp", "both RX", "the temperature on the classic screen, page A, page G (CPU/PMU), Ops Room and "
             "Amber Trey", t_temp, 300),
        Test("sp-block-trx", "both RX", "a register block that did not get through: the TX register sent alone at "
             "once, the base not left keyed (the base's logs since the GUI's start)", t_block_trx, 30),
    ]
