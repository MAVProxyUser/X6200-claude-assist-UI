"""The Sentry's features the orc did not test, or tested only in part (the third wave, 2026-11-28: the coverage
report's sentry-A/B/E/F/G/H/I and common areas and the Scanner beside them): their orch tests, each judging itself from
the remote's state (pg, win, app, freq, mode, sql, rxo, heard, play, bhz, bscan, ghz, glamp, alock, aheld), the
settings by database name (cfg?: sql, rtl_sql, rtl_gain, adsb_range, adsb_decay, wspr_tx_pct, mouse), the F keys as
drawn (fkeys?), the radios' files over SSH (/mnt/gui_state.conf, /mnt/sentry_log.txt, /mnt/app_freqs, the start trace,
the SDR daemon's command line), TCI audio, and the screen's words by OCR where nothing else shows them (the Sentry's
titles, OSD, E's rows, G's portrait screen, AIRSPACE's lists).

What each needs beyond the two radios, their RTL-SDR sticks and the 80 dB cable:
  - the cable's word for the overs (0.1 W, one radio at a time, orch's over(): A's scan stopping on a carrier,
    EMERGENCY's A stop, LISTEN ALL's two audios, the Scanner's HOLD and Skip, A's picture clicked on a carrier);
  - the HackRF on this computer cabled into the X6200's RTL-SDR (H.owner_gate("hackrf"), orch_cov_w_sentry's
    _hackrf_send: 70 cm only, minimum gain): B's squelch, EMERGENCY's B stop, G on an SDR channel;
  - the owner's hands, Bluetooth (the Rii X1's touchpad) and the GPS: the mouse's clicks and drags, an ADS-B receiver
    pulled out, the GPS's fix and course;
  - a GUI hook for the X6200's MFK ring (the remote's "knob ring N": see sentry3-pages-ring).

Nothing here transmits but through orch's over() and orch_cable's offset_over() (role says TX); arming without keying
says "nothing keyed" in its role (the cable's word asked all the same). A test that changes a setting, a file or a log
puts it back (C LOG by C's own F2, /mnt/app_freqs byte for byte from /mnt/bench_backups); A is taken by hand first (a
VFO click on A: AUTO/SEMI locks move A); every test ends with both radios on the Sentry's page A on the last frequency.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import collections
import os
import re
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa
import orch_cov_w_sentry as ws

H = None                        # the running orch module (orch.py sets it)

LSB, LSB_D, USB, USB_D, CW, CW_R, AM, NFM = 0, 1, 2, 3, 4, 5, 6, 7
HOME = 14200000                 # the bench's quiet 20 m phone frequency
BACKUPS = "/mnt/bench_backups"
HEARD_X6200, HEARD_SDR, HEARD_BOTH, HEARD_OFF = 0, 1, 2, 3
TITLE_BOX = (56, 2, 744, 28)    # the Sentry's title (build_head: title_l, pixel_20 at y 6, x 60 to SW - 60)
OSD_BOX = (40, 120, 760, 400)   # the Sentry's OSD over the middle of the landscape screen
OSD_BOX_TIGHT = (110, 160, 690, 340)

# E's types (app_sentry.c decoders[]) and the rows the tests open: (type index, row, its Hz, the dial OPEN sets
# (the station that far down: decoder_t.audio), the mode it sets, the window or app it opens)
E_OPEN = {
    "FT4": (2, 3, 14080000, 14080000, USB_D, "FT4"),
    "FT8": (1, 5, 14074000, 14074000, USB_D, "FT8"),
    "WSPR": (3, 5, 14095600, 14095600, USB_D, "WSPR"),
    "JS8": (4, 3, 14078000, 14078000, USB_D, "JS8"),
    "PSK": (5, 4, 14070000, 14070000, USB_D, "PSK"),
    "RTTY": (6, 2, 14085000, 14085000, USB_D, "RTTY"),
    "OLIVIA": (7, 4, 14071000, 14071000, USB_D, "OLIVIA|CONTESTIA"),
    "JTTY": (8, 4, 14090000, 14090000, USB_D, "JTTY"),
    "SSTV": (9, 2, 14230000, 14230000, USB, "SSTV"),
    "CW": (10, 1, 7030000, 7030000, CW, ""),
    "RADE": (11, 2, 14236000, 14236000, USB, "RADE"),
    "NAVTEX": (12, 0, 518000, 517000, USB, "NAVTEX"),
    "DSC": (13, 0, 2187500, 2186500, USB, "NAVTEX"),
    "WEFAX": (14, 2, 9110000, 9108500, USB, "WEFAX"),
    "TIME SIGNAL": (15, 2, 10000000, 10000000, AM, "TIME SIGNAL"),
    "BEACONS": (16, 0, 14100000, 14100000, CW, "PROPAGATION"),
}
# PSK, OLIVIA and JTTY's rows are their apps' built-in lists (digi_freqs.c, 20 m the fifth in every region) while the
# Digital modes page has none of the owner's own (E_APP_TYPES: checked first)
E_APP_TYPES = {"PSK": 6, "OLIVIA": 7, "JTTY": 8}    # cfg_digital_type_t of digital_modes.type
E_ROWS = {1: 11, 2: 9, 3: 11, 4: 7, 5: 10, 6: 5, 7: 10, 8: 9, 9: 5, 10: 8, 11: 5, 12: 3, 13: 6, 14: 11, 15: 6, 16: 5}
APP_FREQS = "/mnt/app_freqs"    # app_window.c: each app's dial and mode, read as it opens
SQL_TEST = 6                    # a squelch the decoder apps must open (sql_open_for) and give back

# G's channels: CB (US 40, cb_khz), its home 19; the groups after CB (app_sentry.c w_plan)
CB_HZ = [26965000, 26975000, 26985000, 27005000, 27015000, 27025000, 27035000, 27055000, 27065000, 27075000,
         27085000, 27105000, 27115000, 27125000, 27135000, 27155000, 27165000, 27175000, 27185000, 27205000,
         27215000, 27225000, 27255000, 27235000, 27245000, 27265000, 27275000, 27285000, 27295000, 27305000,
         27315000, 27325000, 27335000, 27345000, 27355000, 27365000, 27375000, 27385000, 27395000, 27405000]
CB19 = 27185000
G_AFTER_CB = [(28400000, USB), (29600000, NFM), (50125000, USB), (52525000, NFM)]    # 10 M, 10 M FM, 6 M, 6 M FM
G_SDR_HOMES = [146520000, 223500000, 446000000, 441000000, 462675000, 467675000, 927500000, 1294500000]
A_STEPS = (1000, 5000, 10000, 25000, 100000)     # SCAN CFG's STEP (s.astep): G's arrows off CB

# the Sentry's pages: the ring's order and each title (app_sentry.c ring[], titles[])
RING = "ABCDEFG"
TITLES = {"A": "MF/HF/VHF SPECTRUM", "B": "HF/VHF/UHF SPECTRUM", "C": "SIGNAL LOG", "D": "BAND INTELLIGENCE",
          "E": "DECODER SENTRY", "F": "SYSTEM CONTROL", "G": "WALKIE TALKIE"}

# the lists' scroll bars (list_sbar.c, 5 px wide), landscape px: the bar's middle column, its top and bottom
SBARS = {"D": (787, 78, 330), "C": (787, 78, 348), "EROW": (787, 80, 296), "ETYPE": (193, 80, 300),
         "AIR": (786, 98, 242)}
SHOWN = {"D": 14, "C": 15, "EROW": 12, "ETYPE": 11, "AIR": 8}

# the Scanner (dialog_scan.c)
SCANNER = 127
AIR_N = 760                     # 118.000-136.975 MHz in 25 kHz steps

# AIRSPACE (app_adsb.c): ranges by size, decays
AIR_RANGES = [0.5, 1, 5, 10, 25, 50, 100, 150, 250]
AIR_RANGE_IDX = [7, 8, 0, 1, 2, 3, 4, 5, 6]         # by_size: the setting's index of each
AIR_DECAYS = ["OFF", "1 MIN", "2 MIN", "5 MIN", "10 MIN", "30 MIN", "60 MIN", "HOLD"]
AIR_LIST_BOX = (366, 94, 794, 246)
AIR_DET_BOX = (360, 244, 796, 404)   # the right column under the list: TARGET's lines (det_l), the signal line


# ---- small helpers ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _err(e, res):
    """A refusal as the test's fail; the owner's gate (NOT RUN, never a fail) goes on up to the run"""
    if str(e).startswith("needs the owner's word"):
        raise e
    return False, str(e), res


def _i(r, k, d=0):
    try:
        return int(r.state.get(k, d))
    except (TypeError, ValueError):
        return d


def _fq(r):
    return _i(r, "freq")


def _md(r):
    return _i(r, "mode", -1)


def _par(o, fn, wait=60):
    """fn(name, radio) on both at once, one change: {name: its return}"""
    return H.in_parallel(o, fn, wait=wait)


def _tap_both(o, key, rest=1.0):
    def one(n, r):
        r.take_control()
        bench.tap(r, key)
        time.sleep(rest)
    with bench.transition():
        _par(o, one, wait=20)


def _by_hand(o):
    """A taken by hand on both (a VFO click on A: AUTO and SEMI let go of the dial), then both alike again"""
    def one(n, r):
        r.take_control()
        if r.state.get("pg") != "A":
            bench.open_page(r, "A")
        r.send("knob main 1")
        time.sleep(1.0)
    _par(o, one, wait=30)


def _gs(r):
    import suite_cover_b as cb
    return cb.gstate(r.host)


def _keep_file(r, path, tag):
    """r's file kept in /mnt/bench_backups (its absence noted): put back by _back_file"""
    b = f"{BACKUPS}/sentry3_{tag}"
    oa.ssh(r, f"mkdir -p {BACKUPS}; if [ -e {path} ]; then cp -p {path} {b}; else rm -f {b}; touch {b}.none; fi; true")
    return b


def _back_file(r, path, tag):
    b = f"{BACKUPS}/sentry3_{tag}"
    return oa.ssh(r, f"if [ -e {b}.none ]; then rm -f {path} {b}.none; echo removed; elif [ -e {b} ]; then "
                     f"cmp -s {path} {b} && echo same || {{ cp -p {b} {path}; echo restored; }}; rm -f {b}; "
                     f"else echo nothing; fi; sync; true").strip()


def _osd_text(o, r, label):
    p = oa.shot(o, r, label)
    if not p:
        return ""
    return " ".join((oa.ocr(p, OSD_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, psm=11)).upper().split())


def _title_text(o, r, label, reads=((5, False), (4, True))):
    """The Sentry's title read at each of reads' (scale, stretched), one line"""
    p = oa.shot(o, r, label)
    if not p:
        return None, ""
    t = "\n".join(oa.ocr(p, TITLE_BOX, scale=sc, psm=7, stretch=st) for sc, st in reads)
    return p, " ".join(t.upper().split())


def _portrait_text(o, r, label):
    p = oa.shot(o, r, label)
    if not p:
        return None, ""
    t = oa.ocr(p, upright=True, psm=11) + "\n" + oa.ocr(p, upright=True, psm=6, stretch=True)
    return p, " ".join(t.upper().split())


def _new_line(r, t0, prefix):
    with r.lock:
        return any(at >= t0 and x.startswith(prefix) for at, x in list(r.lines))


def _fk_safe(r):
    """F1-F5 as drawn (fkeys?), five empty words where the window gives none"""
    try:
        return ws._fk(r)
    except Refused:
        return [""] * 5


def _slow(fn, every=4.0):
    """fn as a condition read at most every so often (one over SSH or the web: an ask's wait polls fast)"""
    last = {"t": 0.0, "v": False}

    def cond():
        if time.time() - last["t"] >= every:
            last["t"] = time.time()
            try:
                last["v"] = bool(fn())
            except (Refused, OSError, ValueError, subprocess.SubprocessError):
                last["v"] = False
        return last["v"]
    return cond


def _wch_back(o, g0):
    for n, r in o.r.items():
        g = g0.get(n) or {}
        if g.get("s.wch"):
            r.send(f"set wch {g['s.wch']} {g.get('s.wchm', -1)}")


# ======== A/B on A: armed, CW and data in the band's voice mode, put back; the scans wait; other screens lock ========

ARM_CASES = [(14030000, CW, USB, "CW on 20 m: USB"), (7030000, CW, LSB, "CW on 40 m: LSB"),
             (5358500, CW, USB, "CW on 60 m: USB"), (14074000, USB_D, USB, "USB-D: USB"),
             (7074000, LSB_D, LSB, "LSB-D: LSB"), (HOME, USB, USB, "USB stays USB")]


def _arm_all(o, on):
    o.changing += 1
    try:
        for r in o.r.values():
            bench.arm(r, on)
    finally:
        o.changing -= 1


def t_ab_arm(o):
    """Both radios on the Sentry's A, nothing keyed (0.1 W, no PTT): A/B arms (rxo 0, 'TX ARMED' on the screen) and
    puts CW into the band's voice mode (USB on 20 m and 60 m, LSB on 40 m) and USB-D/LSB-D into USB/LSB ('PTT
    TRANSMITS VOICE IN ...'); A/B again locks (rxo 1) and puts the mode back. A's scan (F1) stops as A/B arms (the
    routine off, the dial still). Armed in CW, another screen (C) locks it and puts CW back; armed on A, G keeps it
    armed (rxo 0, G's lamp ARMED) and A/B there locks it. C LOG put back"""
    res, said, armed = {}, [], False
    before = {n: ws._c_kept(r) for n, r in o.r.items()}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("both on A by hand, 14.200 USB at 0.1 W, TX locked") as s:
            oa.page_both(o, "A")
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB, "pwr": H.W})
            if any(_i(r, "rxo") != 1 for r in o.r.values()):
                raise Refused(f"TX not locked before the test: rxo {[_i(r, 'rxo') for r in o.r.values()]}")
            s.confirm("rxo 1 on both")
        for f, m, want, what in ARM_CASES:
            with o.step(f"{what}: A/B arms (rxo 0, mode {want}), A/B again locks (rxo 1, mode {m})") as s:
                o.both({"freq": f, "mode": m})
                armed = True
                _arm_all(o, True)
                got = {n: (_i(r, "rxo"), _md(r)) for n, r in o.r.items()}
                said_tx = {}
                if f == ARM_CASES[0][0]:
                    for n, r in o.r.items():      # the OSD, or A's X6200 box blinking 'TX ARMED': three looks
                        t = ""
                        for k in range(3):
                            t += " " + _osd_text(o, r, f"{n} armed {what} {k + 1}")
                            if "TX ARMED" in t:
                                break
                            time.sleep(0.6)
                        said_tx[n] = ("TX ARMED" in t, bool(re.search(r"VOICE\s+IN\s+USB", t)))
                _arm_all(o, False)
                armed = False
                back = {n: (_i(r, "rxo"), _md(r)) for n, r in o.r.items()}
                res[what] = {"armed": got, "locked": back, "said": said_tx}
                if any(v != (0, want) for v in got.values()) or any(v != (1, m) for v in back.values()):
                    raise Refused(f"{what}: armed {got} (0, {want} wanted), locked {back} (1, {m} wanted)")
                if said_tx and not all(a for a, _ in said_tx.values()):
                    raise Refused(f"{what}: 'TX ARMED' not read on the screen: {said_tx}")
                s.confirm(str(res[what]))
        with o.step("A's scan (F1) on both: arming stops it, the dial still") as s:
            o.both({"freq": HOME, "mode": USB})
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "sentry3-ab-arm: A's scan moves each radio's dial at its own pace till A/B stops it"):
                _tap_both(o, "F1", 1.5)
                scanning = {n: ws._fk(r)[0] for n, r in o.r.items()}
                armed = True
                _arm_all(o, True)
                time.sleep(1.0)
                f1 = {n: _fq(r) for n, r in o.r.items()}
                lab = {n: ws._fk(r)[0] for n, r in o.r.items()}
                time.sleep(5.0)
                f2 = {n: _fq(r) for n, r in o.r.items()}
                rout = {n: _gs(r).get("s.rout") for n, r in o.r.items()}
                _arm_all(o, False)
                armed = False
                o.both({"freq": HOME, "mode": USB})
            res["scan"] = {"scanning": scanning, "armed": lab, "dial": (f1, f2), "rout": rout}
            if any(not re.search(r"SCAN\W+(ON|CHANS)", v, re.I) for v in scanning.values()):
                raise Refused(f"A's F1 did not start the scan: {scanning}")
            if any(not re.search(r"SCAN\W+OFF", v, re.I) for v in lab.values()) or f1 != f2 or \
                    any(v not in (0, None) for v in rout.values()):
                raise Refused(f"armed, A's scan did not stop: {res['scan']}")
            s.confirm(str(res["scan"]))
        with o.step("armed in CW on 14.030, page C: TX locked and CW back") as s:
            o.both({"freq": 14030000, "mode": CW})
            armed = True
            _arm_all(o, True)
            # what C does to the mode is the test: page_both's realign set the armed USB again over the CW the lock
            # gave back (the GUI's log: mode 4 at the lock, the bench's 'set mode 2' 0.8 s after, 12-06)
            oa.page_both(o, "C", realign=False)
            ok = ws._until(lambda: all(_i(r, "rxo") == 1 and _md(r) == CW for r in o.r.values()), 5)
            res["C"] = {n: (_i(r, "rxo"), _md(r)) for n, r in o.r.items()}
            armed = not ok
            if not ok:
                raise Refused(f"armed on A, page C: {res['C']} (rxo 1, CW wanted)")
            s.confirm(str(res["C"]))
        with o.step("armed on A, page G keeps it (rxo 0, lamp ARMED); A/B on G locks it") as s:
            oa.page_both(o, "A")
            o.both({"freq": HOME, "mode": USB})
            armed = True
            _arm_all(o, True)
            oa.page_both(o, "G")
            time.sleep(1.5)
            on_g = {n: (_i(r, "rxo"), r.state.get("glamp"), _fq(r)) for n, r in o.r.items()}
            _arm_all(o, False)
            armed = False
            res["G"] = on_g
            if any(v[0] != 0 or v[1] != "ARMED" or v[2] != HOME for v in on_g.values()):
                raise Refused(f"armed on A, then G: {on_g} (rxo 0, ARMED, the dial kept wanted)")
            s.confirm(str(on_g))
        return True, f"A/B on A arms in the band's voice mode and locks back, scans wait, C locks: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if armed:
            try:
                _arm_all(o, False)
            except Refused as e:
                o.st.ev(f"not locked again: {e}", "bad")
        _wch_back(o, g0)
        for n, r in o.r.items():
            ws._c_back(o, n, r, before[n], said)
        if any("NOT as found" in x for x in said):
            o.st.ev("; ".join(said), "bad")
        oa.home_both(o)


# ======== A/B on G: armed and locked there, another screen locks, A keeps it ========

def t_g_ab_arm(o):
    """Both on G (its own channel 14.200 USB at 0.1 W, nothing keyed): A/B arms (rxo 0, the lamp's word ARMED, 'TX
    ARMED: PTT TRANSMITS USB' on G's message line, read upright), A/B again locks (rxo 1, 'TX LOCKED AGAIN', the lamp
    not ARMED); armed again, page C locks it (rxo 1) and back on G it stays locked; armed on G, page A keeps it armed
    (rxo 0) and A/B there locks it. G's own channel put back"""
    res, armed = {}, False
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("both on G, its own channel 14.200 USB, 0.1 W") as s:
            oa.page_both(o, "A")
            for r in o.r.values():
                r.send(f"set wch {HOME} {USB}")
            oa.page_both(o, "G")
            o.both({"freq": HOME, "mode": USB, "pwr": H.W})
            s.confirm(str({n: r.state.get("glamp") for n, r in o.r.items()}))
        with o.step("A/B on G arms: rxo 0, ARMED, 'TX ARMED' said; A/B again: rxo 1, 'TX LOCKED AGAIN'") as s:
            armed = True
            _arm_all(o, True)
            time.sleep(1.2)
            on = {n: (_i(r, "rxo"), r.state.get("glamp")) for n, r in o.r.items()}
            t_on = {n: _portrait_text(o, r, f"{n} g armed")[1] for n, r in o.r.items()}
            _arm_all(o, False)
            armed = False
            time.sleep(1.2)
            off = {n: (_i(r, "rxo"), r.state.get("glamp")) for n, r in o.r.items()}
            t_off = {n: _portrait_text(o, r, f"{n} g locked")[1] for n, r in o.r.items()}
            res["arm"] = {"on": on, "off": off,
                          "said on": {n: "TX ARMED" in t for n, t in t_on.items()},
                          "said off": {n: bool(re.search(r"LOCKED\s+AGAIN", t)) for n, t in t_off.items()}}
            if any(v != (0, "ARMED") for v in on.values()) or any(v[0] != 1 or v[1] == "ARMED" for v in off.values()):
                raise Refused(f"A/B on G: {res['arm']}")
            if not all(res["arm"]["said on"].values()) or not all(res["arm"]["said off"].values()):
                raise Refused(f"G's message line: {res['arm']} ({t_off})")
            s.confirm(str(res["arm"]))
        with o.step("armed on G, page C: locked; back on G: still locked") as s:
            armed = True
            _arm_all(o, True)
            oa.page_both(o, "C")
            ok = ws._until(lambda: all(_i(r, "rxo") == 1 for r in o.r.values()), 5)
            armed = not ok
            oa.page_both(o, "G")
            time.sleep(1.5)
            res["C"] = {n: (_i(r, "rxo"), r.state.get("glamp")) for n, r in o.r.items()}
            if not ok or any(v[0] != 1 or v[1] == "ARMED" for v in res["C"].values()):
                raise Refused(f"armed on G, C, G again: {res['C']}")
            s.confirm(str(res["C"]))
        with o.step("armed on G, page A keeps it (rxo 0); A/B on A locks") as s:
            o.both({"freq": HOME, "mode": USB})
            armed = True
            _arm_all(o, True)
            oa.page_both(o, "A")
            time.sleep(1.0)
            res["A"] = {n: _i(r, "rxo") for n, r in o.r.items()}
            _arm_all(o, False)
            armed = False
            if any(v != 0 for v in res["A"].values()):
                raise Refused(f"armed on G, page A: rxo {res['A']} (0 wanted)")
            s.confirm(str(res["A"]))
        return True, f"A/B on G arms and locks, C locks, A keeps it: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if armed:
            try:
                _arm_all(o, False)
            except Refused as e:
                o.st.ev(f"not locked again: {e}", "bad")
        _wch_back(o, g0)
        oa.home_both(o)


# ======== E OPEN: each type's row opens its app on the row's frequency (memory set first, the squelch opened) ========

def _e_pick(r, dsel, drow):
    """E on type dsel, row drow, read back from gui_state (s.dsel, s.drow)"""
    import suite_cover_b as cb
    bench.open_page(r, "E")
    time.sleep(0.6)
    cb.etype(r, r.host, dsel)
    if drow:
        cb.pick(r, r.host, "s.drow", drow, E_ROWS.get(dsel, 12))
    time.sleep(0.6)


def _shown(r):
    """What the radio shows: its window, else the app (RTTY has none), upper case"""
    return (oa.win(r) or r.state.get("app") or "").upper()


def _e_open_both(o, name):
    """E's row for name chosen on both, F2 (OPEN) on both at once: {name: (window or app, freq, mode, sql) as first
    seen once it opened}"""
    dsel, drow, hz, dial, mode, want = E_OPEN[name]

    def one(n, r):
        _e_pick(r, dsel, drow)
        if r.state.get("pg") != "E":
            raise Refused(f"{n}: not on E (page {r.state.get('pg')!r}): F2 not pressed")
        t0 = time.time()
        r.take_control()
        bench.tap(r, "F2")
        if want:
            r.wait(f"{name} open", lambda: re.search(want, _shown(r)) is not None, 12)
        else:
            r.wait("the main screen in CW", lambda: not r.state.get("pg") and _md(r) == CW, 10)
        time.sleep(0.4)
        return {"shown": _shown(r), "freq": _fq(r), "mode": _md(r), "sql": _i(r, "sql"), "pg": r.state.get("pg"),
                "t0": t0}
    with bench.transition():
        o.changing += 1
        try:
            got = _par(o, one, wait=60)
        finally:
            o.changing -= 1
    bench.dial_settled(force=True)
    return got


def _e_judge(name, got, sql_want=0):
    dsel, drow, hz, dial, mode, want = E_OPEN[name]
    bad = []
    for n, g in got.items():
        if g["freq"] != dial:
            bad.append(f"{n} on {g['freq']} (the row's {hz}: {dial} wanted)")
        if g["mode"] != mode:
            bad.append(f"{n} mode {g['mode']} ({mode} wanted)")
        if sql_want is not None and g["sql"] != sql_want:
            bad.append(f"{n} squelch {g['sql']} ({sql_want} wanted: opened for the decoder)")
    return bad


def _e_close_both(o):
    o.changing += 1
    try:
        for r in o.r.values():
            bench.close_apps(r, keep_dial=False)
    finally:
        o.changing -= 1


def _e_back_both(o, g0):
    import suite_cover_b as cb
    for n, r in o.r.items():
        try:
            cb.e_back(r, r.host, g0[n].get("s.dsel"), g0[n].get("s.drow"))
        except Refused as e:
            o.st.ev(f"{n}: E's type and row not put back: {e}", "bad")


def t_e_open_ft8(o):
    """E's FT4 and FT8 rows on both (14.080 and 14.074), each app's memory set elsewhere first (7.074 in
    /mnt/app_freqs, kept in /mnt/bench_backups) and the squelch at 6: F2 (OPEN) opens the FT8 app on the row's
    frequency in USB-D (the window FT4, then FT8: the protocol follows the row), its memory now that row's, the squelch
    opened (0), the remote's 'ft8 {...}' state arriving; closed: the squelch back at 6. /mnt/app_freqs, the FT8
    protocol and E as found"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    proto0 = {n: oa.cfg(r, "ft8_protocol") for n, r in o.r.items()}
    kept = []
    try:
        for n, r in o.r.items():
            _keep_file(r, APP_FREQS, "app_freqs")
            kept.append(n)
        for name in ("FT4", "FT8"):
            with o.step(f"{name}: memory on 7.074, squelch 6; E's row {E_OPEN[name][2]} opened by F2") as s:
                oa.page_both(o, "A")
                _by_hand(o)
                o.both({"freq": HOME, "mode": USB, "sql": SQL_TEST})
                for r in o.r.values():          # the app's memory (FT4's own, FT8's own) elsewhere first
                    oa.ssh(r, f"grep -v '^{name} ' {APP_FREQS} > {APP_FREQS}.b 2>/dev/null; echo '{name} 7074000 3' "
                              f">> {APP_FREQS}.b; mv {APP_FREQS}.b {APP_FREQS}; sync", 20)
                got = _e_open_both(o, name)
                ft8_state = {n: _new_line(r, got[n]["t0"], "ft8 {") for n, r in o.r.items()}
                mem = {n: oa.ssh(r, f"grep '^{name} ' {APP_FREQS}; true").strip() for n, r in o.r.items()}
                bad = _e_judge(name, got)
                for n, g in got.items():
                    if g["shown"] != name:
                        bad.append(f"{n} shows {g['shown']!r} ({name} wanted)")
                    if not ft8_state[n]:
                        bad.append(f"{n}: no 'ft8 {{...}}' state from the remote")
                    if not mem[n].startswith(f"{name} {E_OPEN[name][3]} "):
                        bad.append(f"{n}: the FT8 memory {mem[n]!r} (the row's wanted)")
                _e_close_both(o)
                time.sleep(1.0)
                back = {n: _i(r, "sql") for n, r in o.r.items()}
                if any(v != SQL_TEST for v in back.values()):
                    bad.append(f"the squelch after closing {back} ({SQL_TEST} wanted)")
                res[name] = {n: {k: v for k, v in g.items() if k != "t0"} for n, g in got.items()}
                res[name]["memory"], res[name]["sql back"] = mem, back
                if bad:
                    raise Refused(f"{name}: {bad}")
                s.confirm(str(res[name]))
        return True, f"E's FT4 and FT8 rows open the FT8 app on the row, memory set first, squelch opened: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _e_close_both(o)
        for n, r in o.r.items():
            if n in kept:
                _back_file(r, APP_FREQS, "app_freqs")
            if proto0.get(n) not in (None, ""):
                try:
                    bench.cfg_set(r, "ft8_protocol", proto0[n])
                except Refused:
                    pass
        try:
            o.both({"sql": 0})
        except Refused:
            pass
        _e_back_both(o, g0)
        oa.home_both(o)


def t_e_open_apps(o):
    """E's JS8, PSK, OLIVIA, JTTY, SSTV, RADE and WEFAX rows on both (20 m's, WEFAX 9.110), the squelch at 6 and a TCI
    client on each (RADE opens only with headphones, TCI or the browser): F2 opens each app (its window named: JS8,
    PSK31/PSK63, Olivia/Contestia, JTTY, SSTV, RADE, WeFax) on the row's frequency (WeFax's dial 1.5 kHz under the
    station) in its mode, the squelch opened; closed between, the squelch back. E as found"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    tci = {}
    try:
        for n, r in o.r.items():                # E's PSK/OLIVIA/JTTY rows: the apps' lists, the owner's own in them
            own = oa.ssh(r, "sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db \"select type || ':' || freq from "
                            f"digital_modes where type in ({','.join(map(str, E_APP_TYPES.values()))})\"; true", 20).split()
            if own:
                raise Refused(f"{n}: the Digital modes page has its own PSK/Olivia/JTTY rows ({own}): E's rows "
                              f"of those apps are not the built-in ones this test opens")
        tci = oa._tci_hold(o)
        for name in ("JS8", "PSK", "OLIVIA", "JTTY", "SSTV", "RADE", "WEFAX"):
            with o.step(f"{name}: E's row {E_OPEN[name][2]} opened by F2 on both") as s:
                oa.page_both(o, "A")
                _by_hand(o)
                o.both({"freq": HOME, "mode": USB, "sql": SQL_TEST})
                got = _e_open_both(o, name)
                bad = _e_judge(name, got)
                _e_close_both(o)
                time.sleep(1.0)
                back = {n: _i(r, "sql") for n, r in o.r.items()}
                if any(v != SQL_TEST for v in back.values()):
                    bad.append(f"the squelch after closing {back} ({SQL_TEST} wanted)")
                res[name] = {n: {k: v for k, v in g.items() if k != "t0"} for n, g in got.items()}
                if bad:
                    raise Refused(f"{name}: {bad}")
                s.confirm(str(res[name]))
        return True, f"E's digital rows open their apps on the row: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _e_close_both(o)
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass
        try:
            o.both({"sql": 0})
        except Refused:
            pass
        _e_back_both(o, g0)
        oa.home_both(o)


def t_e_open_wspr(o):
    """WSPR, which can transmit: its TX share 0 % and Hop off first (cfg wspr_tx_pct, wspr_hop, put back), the cable's
    word asked as for any test that may key: the remote's 'open 116' refused ('err open 116'); E's WSPR row 14.0956
    and F2 opens the WSPR app on 14.0956 USB-D on both, the squelch opened; 20 s open and neither radio on the air
    (a transmission closes it at once and fails the test); closed, the squelch back. E as found"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    keep = {}
    try:
        bench.chain_gate(o.c, "radios")         # WSPR can transmit: the cable's word as for a test that keys
        with o.step("WSPR's TX 0 % and Hop off on both") as s:
            for n, r in o.r.items():
                keep[n] = {}
                for k, v in (("wspr_tx_pct", 0), ("wspr_hop", 0)):
                    was, now = bench.cfg_set(r, k, v)
                    keep[n][k] = was
                    if str(now) != str(v):
                        raise Refused(f"{n}: {k} reads {now!r}, not {v}")
            s.confirm(str(keep))
        with o.step("the remote refuses 'open 116' (WSPR)") as s:
            oa.page_both(o, "A")
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB, "sql": SQL_TEST})
            ref = {}
            for n, r in o.r.items():
                e0 = len(r.errs)
                r.send("open 116")
                time.sleep(2.0)
                ref[n] = any("open 116" in x for x in r.errs[e0:]) and oa.win(r).upper() != "WSPR"
            res["refused"] = ref
            if not all(ref.values()):
                raise Refused(f"'open 116' not refused: {ref}")
            s.confirm(str(ref))
        with o.step("E's WSPR row opened by F2: 14.0956 USB-D, the squelch opened, nothing keyed 20 s") as s:
            got = _e_open_both(o, "WSPR")
            bad = _e_judge("WSPR", got)
            for n, g in got.items():
                if g["shown"] != "WSPR":
                    bad.append(f"{n} shows {g['shown']!r}")
            t_end, keyed = time.time() + 20, None
            while time.time() < t_end and not keyed:
                keyed = next((n for n, r in o.r.items() if r.tx), None)
                time.sleep(0.1)
            if keyed:
                for r in o.r.values():
                    r.stop()
                    r.send("close")
                bad.append(f"{keyed} WENT ON THE AIR with WSPR's TX at 0 %")
            _e_close_both(o)
            time.sleep(1.0)
            back = {n: _i(r, "sql") for n, r in o.r.items()}
            if any(v != SQL_TEST for v in back.values()):
                bad.append(f"the squelch after closing {back}")
            res["open"] = {n: {k: v for k, v in g.items() if k != "t0"} for n, g in got.items()}
            if bad:
                raise Refused(f"WSPR: {bad}")
            s.confirm(str(res["open"]))
        return True, f"E's WSPR row opens WSPR on its frequency, the remote refuses it, nothing keyed: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _e_close_both(o)
        for n, r in o.r.items():
            for k, v in (keep.get(n) or {}).items():
                try:
                    bench.cfg_set(r, k, v)
                except Refused:
                    pass
        try:
            o.both({"sql": 0})
        except Refused:
            pass
        _e_back_both(o, g0)
        oa.home_both(o)


def t_e_open_rtty_cw(o):
    """E's CW row 7.030 on both, the squelch at 6: F2 leaves the Sentry for the main screen (pg empty, no window) in
    CW on 7.030, the squelch opened (0); the Sentry opened again: the squelch back at 6. E's RTTY row 14.085: F2 opens
    the RTTY panel on the main screen (app RTTY, no window) on 14.085 USB-D, the squelch opened; closed: back. E as
    found"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("CW: E's row 7.030: the main screen in CW, squelch opened; the Sentry again: squelch back") as s:
            oa.page_both(o, "A")
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB, "sql": SQL_TEST})
            got = _e_open_both(o, "CW")
            bad = _e_judge("CW", got)
            for n, g in got.items():
                if g["pg"] or g["shown"]:
                    bad.append(f"{n}: page {g['pg']!r}, window {g['shown']!r} (the main screen wanted)")
            oa.page_both(o, "A")
            time.sleep(1.0)
            back = {n: _i(r, "sql") for n, r in o.r.items()}
            if any(v != SQL_TEST for v in back.values()):
                bad.append(f"the squelch once the Sentry opened again {back} ({SQL_TEST} wanted)")
            res["CW"] = {"open": {n: {k: v for k, v in g.items() if k != "t0"} for n, g in got.items()}, "back": back}
            if bad:
                raise Refused(f"CW: {bad}")
            s.confirm(str(res["CW"]))
        with o.step("RTTY: E's row 14.085: the RTTY panel (app RTTY, no window), squelch opened; closed: back") as s:
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB, "sql": SQL_TEST})
            got = _e_open_both(o, "RTTY")
            bad = _e_judge("RTTY", got)
            for n, g in got.items():
                if oa.win(o.r[n]) or (o.r[n].state.get("app") or "").upper() != "RTTY":
                    bad.append(f"{n}: window {oa.win(o.r[n])!r}, app {o.r[n].state.get('app')!r} (RTTY, no window)")
            _e_close_both(o)
            time.sleep(1.0)
            back = {n: _i(r, "sql") for n, r in o.r.items()}
            if any(v != SQL_TEST for v in back.values()):
                bad.append(f"the squelch after RTTY closed {back}")
            res["RTTY"] = {"open": {n: {k: v for k, v in g.items() if k != "t0"} for n, g in got.items()},
                           "back": back}
            if bad:
                raise Refused(f"RTTY: {bad}")
            s.confirm(str(res["RTTY"]))
        return True, f"E's CW row opens the main screen in CW, RTTY its panel, the squelch opened and back: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _e_close_both(o)
        try:
            o.both({"sql": 0})
        except Refused:
            pass
        _e_back_both(o, g0)
        oa.home_both(o)


def t_e_open_navtex_time(o):
    """E's NAVTEX (518 kHz), DSC (2187.5 kHz), TIME SIGNAL (10 MHz) and BEACONS (14.100) rows on both: F2 opens the
    NAVTEX app (518 and 2187.5: the dial 1 kHz under, USB), Time Signal on 10.000 AM, Propagation on 14.100 CW. Closed
    between. E as found"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        for name in ("NAVTEX", "DSC", "TIME SIGNAL", "BEACONS"):
            with o.step(f"{name}: E's row {E_OPEN[name][2]} opened by F2 on both") as s:
                oa.page_both(o, "A")
                _by_hand(o)
                o.both({"freq": HOME, "mode": USB})
                got = _e_open_both(o, name)
                bad = _e_judge(name, got, sql_want=None)
                _e_close_both(o)
                res[name] = {n: {k: v for k, v in g.items() if k != "t0"} for n, g in got.items()}
                if bad:
                    raise Refused(f"{name}: {bad}")
                s.confirm(str(res[name]))
        return True, f"E's NAVTEX, DSC, TIME SIGNAL and BEACONS rows open their apps: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _e_close_both(o)
        _e_back_both(o, g0)
        oa.home_both(o)


# ======== G: the groups, the arrows and the VFO, F5's modes ========

def _g_ready(o, g0):
    """Both on G on 14.200 USB (its own channel set there first: never CB 19's as found)"""
    oa.page_both(o, "A")
    for r in o.r.values():
        r.send(f"set wch {HOME} {USB}")
    oa.page_both(o, "G")
    o.both({"freq": HOME, "mode": USB})
    time.sleep(1.2)


def _g_key(o, key, want=None, knob=None, secs=4.0):
    """key (or a knob's clicks) on G on both at once; with want (Hz, mode or None): each waited for there. Each's
    (freq, mode) after"""
    def one(n, r):
        if r.state.get("pg") != "G":
            raise Refused(f"{n}: not on G (page {r.state.get('pg')!r}): {key or knob} not sent")
        r.take_control()
        if knob:
            r.send(f"knob {knob[0]} {knob[1]}")
        else:
            bench.tap(r, key)
        if want:
            f, m = want
            try:
                r.wait(f"{f} mode {m}", lambda: _fq(r) == f and (m is None or _md(r) == m), secs)
            except Refused:
                pass
        else:
            time.sleep(1.2)
        time.sleep(0.3)
        return (_fq(r), _md(r))
    with bench.transition():
        got = _par(o, one, wait=30)
    bench.dial_settled(force=True)
    return got


def _g_expect_groups():
    """The X6200-side groups' homes after CB 19, in G's order (w_plan): 10 M, 10 M FM, 6 M, 6 M FM, then (after the
    SDR's) D's MF and HF bands each at its LISTEN frequency, back to CB 19"""
    import suite_cover_b as cb
    hf = []
    for name, lo, hi, hz, m in cb.BANDS:
        if hi >= 26965 or hz >= 60000000:
            continue
        gm = NFM if m == NFM else AM if m == AM else (LSB if (1800000 <= hz <= 2000000 or 3500000 <= hz <= 4000000
                                                             or 7000000 <= hz <= 7300000) else USB)
        hf.append((hz, gm, name))
    return [(f, m, "") for f, m in G_AFTER_CB], hf


def t_g_groups(o):
    """G on both, the MFK's push to CB 19 (27.185 AM); the MFK clockwise group to group, each at its home in its own
    mode: 10 M 28.400 USB, 10 M FM 29.600 FM, 6 M 50.125 USB, 6 M FM 52.525 FM, the SDR's groups at their calling
    channels (ghz: 146.520, 223.500, 446.000, DMR 441.000, GMRS 20, its input, 927.500, 1294.500: on a radio with an
    SDR), then D's MF and HF bands each at its LISTEN frequency (SHIP MF 518 kHz ... 12 M 24.940), back to CB 19; the
    MFK back one: 12 M. G's own channel put back"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("both on G, the MFK's push: CB 19 27.185 AM") as s:
            _g_ready(o, g0)
            got = _g_key(o, "MFK", (CB19, AM))
            if any(v != (CB19, AM) for v in got.values()):
                raise Refused(f"the MFK's push on G: {got} (27185000 AM wanted)")
            s.confirm(str(got))
        with o.step("the MFK round the groups to CB 19 again") as s:
            after_cb, hf = _g_expect_groups()
            seq = {n: [] for n in o.r}
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "sentry3-g-groups: G's MFK round its groups, the SDR's on a radio with one"):
                for k in range(len(after_cb) + len(hf) + len(G_SDR_HOMES) + 4):
                    _g_key(o, None, knob=("mfk", 1))
                    done = True
                    for n, r in o.r.items():
                        here = (_fq(r), _md(r), _i(r, "ghz"))
                        if not seq[n] or seq[n][-1] != here:
                            seq[n].append(here)
                        done = done and here[:2] == (CB19, AM) and not here[2] and k > 3
                    if done:
                        break
                bad = []
                for n, r in o.r.items():
                    x62 = [(f, m) for f, m, g in seq[n] if not g]
                    sdr = [g for f, m, g in seq[n] if g]
                    want = [(f, m) for f, m, _ in after_cb] + [(f, m) for f, m, _ in hf] + [(CB19, AM)]
                    if x62 != want:
                        bad.append(f"{n}: the radio's groups {x62[:40]} (wanted {want})")
                    if r.state.get("sdr") == 1 and [g for g in sdr if g in G_SDR_HOMES] != \
                            [g for g in G_SDR_HOMES if g in sdr] or (r.state.get("sdr") == 1 and len(sdr) < 3):
                        bad.append(f"{n}: the SDR's groups {sdr} (their calling channels in order wanted)")
                res["round"] = {n: [f for f, _, _ in v] for n, v in seq.items()}
                if bad:
                    raise Refused("; ".join(bad))
            o.both({"freq": CB19, "mode": AM})
            s.confirm(f"{len(seq[H.A])} homes on the X6100, {len(seq[H.B])} on the X6200")
        with o.step("the MFK back one from CB 19: 12 M 24.940 USB") as s:
            want = next((f, m) for f, m, nm in hf if nm == "12 M")
            got = _g_key(o, None, want, knob=("mfk", -1))
            if any(v != want for v in got.values()):
                raise Refused(f"the MFK back from CB 19: {got} ({want} wanted)")
            s.confirm(str(got))
        return True, f"G's MFK goes group to group at each home: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            if r.state.get("pg") == "G" and r.state.get("ghz"):
                r.send("set gsdr 0")
        _wch_back(o, g0)
        oa.home_both(o)


def t_g_arrows(o):
    """G on both: the MFK's push to CB 19; BAND UP: CB 20 (27.205), BAND DOWN: 19; F2/F1 the same; tuned between two
    (27.190): F2 the nearest up (CB 20), F1 the nearest down (CB 19); CB's channels by number across 23-25 (27.225 ->
    27.255 -> 27.235 -> 27.245 -> 27.265); off CB (14.203 USB): F2 to the next multiple of A's STEP (SCAN CFG's), F1
    down to one, BAND UP the same as F2; the VFO a click by the FST step (step 1 kHz set, put back); the MFK's push
    from there: CB 19 again in AM. G's own channel and the step put back"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    step0 = {n: _i(r, "step") for n, r in o.r.items()}
    try:
        with o.step("both on G, the MFK's push: CB 19") as s:
            _g_ready(o, g0)
            got = _g_key(o, "MFK", (CB19, AM))
            if any(v != (CB19, AM) for v in got.values()):
                raise Refused(f"the MFK's push: {got}")
            s.confirm(str(got))
        plan = [("BAND_UP", 27205000), ("BAND_DOWN", CB19), ("F2", 27205000), ("F1", CB19)]
        with o.step("CB: BAND UP/DOWN and F2/F1 a channel each") as s:
            seen = []
            for key, want in plan:
                got = _g_key(o, key, (want, AM))
                seen.append((key, got))
                if any(v[0] != want for v in got.values()):
                    raise Refused(f"{key} on CB: {got} ({want} wanted)")
            res["CB"] = seen
            s.confirm(str(seen))
        with o.step("between two (27.190): F2 the nearest up, F1 the nearest down") as s:
            o.both({"freq": 27190000, "mode": AM})
            time.sleep(1.5)
            up = _g_key(o, "F2", (27205000, AM))
            o.both({"freq": 27190000, "mode": AM})
            time.sleep(1.5)
            dn = _g_key(o, "F1", (CB19, AM))
            res["between"] = (up, dn)
            if any(v[0] != 27205000 for v in up.values()) or any(v[0] != CB19 for v in dn.values()):
                raise Refused(f"between 19 and 20: F2 {up}, F1 {dn}")
            s.confirm(str(res["between"]))
        with o.step("CB 22 to 26 by F2: channel order, not frequency (23 is 27.255)") as s:
            o.both({"freq": 27225000, "mode": AM})
            time.sleep(1.5)
            seen = []
            for want in (27255000, 27235000, 27245000, 27265000):
                got = _g_key(o, "F2", (want, AM))
                seen.append(got)
                if any(v[0] != want for v in got.values()):
                    raise Refused(f"CB by number: {seen} (27255000, 27235000, 27245000, 27265000 wanted)")
            res["by number"] = seen
            s.confirm(str(seen))
        with o.step("off CB (14.203 USB): F2/F1/BAND UP to A's STEP's multiples") as s:
            o.both({"freq": 14203000, "mode": USB})
            time.sleep(1.5)
            st = {n: A_STEPS[_gs(r).get("s.astep", 2)] if 0 <= _gs(r).get("s.astep", 2) < len(A_STEPS) else 10000
                  for n, r in o.r.items()}
            if len(set(st.values())) != 1:
                raise Refused(f"A's STEP differs between the radios: {st}")
            a = st[H.A]
            up = (14203000 // a + 1) * a
            dn = (up - 1) // a * a
            g_up = _g_key(o, "F2", (up, USB))
            g_dn = _g_key(o, "F1", (dn, USB))
            g_bu = _g_key(o, "BAND_UP", (up, USB))
            res["off CB"] = {"step": a, "F2": g_up, "F1": g_dn, "BAND_UP": g_bu}
            if any(v[0] != up for v in g_up.values()) or any(v[0] != dn for v in g_dn.values()) or \
                    any(v[0] != up for v in g_bu.values()):
                raise Refused(f"off CB: {res['off CB']} (F2 {up}, F1 {dn}, BAND UP {up} wanted)")
            s.confirm(str(res["off CB"]))
        with o.step("the VFO a click: the FST step (1 kHz)") as s:
            o.both({"step": 1000})
            f0 = _fq(o.r[H.A])
            got = _g_key(o, None, (f0 + 1000, USB), knob=("main", 1))
            res["VFO"] = got
            if any(v[0] != f0 + 1000 for v in got.values()):
                raise Refused(f"the VFO's click on G: {got} ({f0 + 1000} wanted)")
            s.confirm(str(got))
        with o.step("the MFK's push off CB: CB 19 in AM") as s:
            got = _g_key(o, "MFK", (CB19, AM))
            res["push"] = got
            if any(v != (CB19, AM) for v in got.values()):
                raise Refused(f"the MFK's push from 20 m: {got}")
            s.confirm(str(got))
        return True, f"G's arrows step CB by number and elsewhere by A's STEP, the VFO by FST, the push to CB 19: " \
                     f"{res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for n, r in o.r.items():
            if step0.get(n):
                r.send(f"set step {step0[n]}")
        _wch_back(o, g0)
        oa.home_both(o)


def t_g_f5_modes(o):
    """G on both: from CB 19 AM, F5 through the groups' modes: CB AM -> USB -> FM, then 10 M at its home in USB ->
    AM, then 10 M FM's FM, then 6 M USB -> AM, then 6 M FM. SSB by the band: SHIP 6 (6.3405 USB), F5: 40 M at 7.150 in
    LSB, AM, then 41 M BC's AM; 160 M 1.900 LSB, F5 AM, F5 80 M 3.850 LSB; SHIP 12, F5: 20 M 14.200 USB. G's own
    channel put back"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("both on G, CB 19 AM (the MFK's push)") as s:
            _g_ready(o, g0)
            got = _g_key(o, "MFK", (CB19, AM))
            if any(v != (CB19, AM) for v in got.values()):
                raise Refused(f"the MFK's push: {got}")
            s.confirm(str(got))
        rounds = [
            ("CB, 10 M, 6 M", None, [(CB19, USB), (CB19, NFM), (28400000, USB), (28400000, AM), (29600000, NFM),
                                     (50125000, USB), (50125000, AM), (52525000, NFM)]),
            ("40 M from SHIP 6", (6340500, USB), [(7150000, LSB), (7150000, AM), (7450000, AM)]),
            ("80 M from 160 M", (1900000, LSB), [(1900000, AM), (3850000, LSB)]),
            ("20 M from SHIP 12", (12750000, USB), [(14200000, USB)]),
        ]
        for what, start, want in rounds:
            with o.step(f"F5: {what}") as s:
                if start:
                    o.both({"freq": start[0], "mode": start[1]})
                    time.sleep(1.6)             # G's group follows the dial each second (show_walkie)
                seen = []
                for f, m in want:
                    got = _g_key(o, "F5", (f, m))
                    seen.append(got)
                    if any(v != (f, m) for v in got.values()):
                        raise Refused(f"F5 ({what}): {seen} (wanted {want})")
                res[what] = seen
                s.confirm(str(seen))
        return True, f"G's F5 goes through each group's modes, SSB by the band: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _wch_back(o, g0)
        oa.home_both(o)


VOICEPRINT_TAG_BOX = (360, 140, 392, 270)   # G's voiceprint caption, running down beside its panel (landscape px):
                                            # its word alone (the wider 355-395 x 50-300 took the panel's noise in
                                            # and read 'AEAE', 12-04)


CH_LIST_BOX = (536, 436, 618, 480)     # G's CH LIST key held up: two short lines in its box at the foot (landscape px)


def _ch_list_read(p, t):
    """CH LIST in the portrait's text, else in its key's box read alone: the whole screen's OCR lost its two short
    lines on the X6200 (12-04); alone it reads on every picture"""
    if oa.ocr_has(t, "CH LIST") or oa.ocr_has(t, "CHLIST"):
        return True
    return bool(p) and "CHLIST" in oa.squash(oa.ocr(p, box=CH_LIST_BOX, upright=True, psm=6))


def _voiceprint_read(p, t):
    """VOICEPRINT in the portrait's text, else in its caption read alone: over a busy voiceprint (CB 19 heard, 12-04)
    the whole screen's OCR lost it, and the caption alone reads its V as a Y"""
    if oa.ocr_has(t, "VOICEPRINT"):
        return True
    for stretch in (False, True):
        cap = oa.squash(oa.ocr(p, box=VOICEPRINT_TAG_BOX, upright=True, psm=11, stretch=stretch)) if p else ""
        if re.search(r"[VYW]O[ILT]CEPR[IL]NT", cap):
            return True
    return False


def t_g_portrait(o):
    """G on both, held up (portrait): the picture turned upright reads 'WALKIE TALKIE' (the L-shaped title bar), the
    channel's group and name, VOICEPRINT and the state lines; F4 'CH LIST' (CB has a list) and F5 the group and mode
    are the boxes drawn (fkeys?: F3 empty, F4 'CH LIST', F5 'CB ...'); F1/F2's words read on the screen and the
    landscape picture's title said, not judged (OCR of boxes is no proof). G's own channel put back"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("both on G, CB 19") as s:
            _g_ready(o, g0)
            _g_key(o, "MFK", (CB19, AM))
            s.confirm("CB 19")
        for n, r in _both(o):
            with o.step(f"{n}: G upright: WALKIE TALKIE, CH LIST, VOICEPRINT; the F keys as drawn") as s:
                p, t = _portrait_text(o, r, f"{n} g portrait")
                fk = ws._fk(r)
                land = oa.ocr(p, psm=11).upper() if p else ""
                out = res[n] = {"title": "WALKIE TALKIE" in t or oa.ocr_has(t, "WALKIE", "TALKIE"),
                                "ch list": _ch_list_read(p, t),
                                "voiceprint": _voiceprint_read(p, t), "cb": bool(re.search(r"\bCB\b", t)),
                                "fkeys": fk}
                # said, not judged: F1/F2's words drawn as boxes, the landscape OCR reading the title
                out["CH -/+ read"] = bool(re.search(r"CH\s*[-+]\s", t))
                out["landscape read"] = "WALKIE TALKIE" in land
                bad = [k for k in ("title", "ch list", "voiceprint", "cb") if not out[k]]
                if fk[2] or not re.search(r"CH\s*LIST", fk[3], re.I) or not re.search(r"CB", fk[4], re.I):
                    bad.append(f"fkeys {fk} (F3 empty, F4 CH LIST, F5 CB's group wanted)")
                if bad:
                    raise Refused(f"{n}: G held up: {bad} ({t[:200]!r})")
                s.confirm(str(out))
        return True, f"G held up: the portrait screen's words and boxes: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _wch_back(o, g0)
        oa.home_both(o)


# ======== The pages: the ring, the X6100's MFK held and the VFO, the titles ========

def _ring(r, d):
    """The ring a click (d +1/-1): the X6100's MFK held and the VFO turned (its stand-in), the X6200's MFK inner ring
    by the remote's 'knob ring N' (a GUI hook: the remote has main, vol and mfk only)"""
    r.take_control()
    if "6100" in r.name:
        r.send("key MFK 1")
        time.sleep(0.3)
        r.send(f"knob main {d}")
        time.sleep(0.5)
        r.send("key MFK 0")
        return
    e0 = len(r.errs)
    r.send(f"knob ring {d}")
    time.sleep(0.6)
    if any("unknown knob" in x for x in r.errs[e0:]):
        raise Refused(f"{r.name}: needs a GUI hook: the remote's 'knob ring N' (the X6200's MFK inner ring, "
                      f"BOARD_DEV_MFK_INNER's KEY_MFK_NEXT/PREV)")


def _where(r):
    """The page as the remote says it: A-G, S (SCAN CFG), H (AIRSPACE), I (the direction finder), '' none"""
    if r.state.get("pg"):
        return r.state.get("pg")
    w = oa.win(r)
    return "H" if w == "Airspace" else "I" if w.startswith("Direction") else ""


def t_pages_ring(o):
    """The ring on both (the X6100's MFK held and the VFO a click, the X6200's inner ring: a GUI hook to come, see
    _ring): from A clockwise B, C, D, E, F, G, H (AIRSPACE, win Airspace), then A again (I first with a Kraken);
    anticlockwise from A: H (or I); each page's title names it (OCR of the title bar: MF/HF/VHF SPECTRUM ... WALKIE
    TALKIE upright on G). 'open sentry A'..'H' each say their letter as well. G's own channel set to 14.200 first"""
    res = {}
    g0 = {n: _gs(r) for n, r in o.r.items()}
    try:
        with o.step("both on A, G's own channel 14.200 USB") as s:
            oa.page_both(o, "A")
            for r in o.r.values():
                r.send(f"set wch {HOME} {USB}")
            o.both({"freq": HOME, "mode": USB})
            s.confirm("A")
        with o.step("the ring clockwise from A: B .. G, H, A; each title read") as s:
            seq, titles = {n: [] for n in o.r}, {n: {} for n in o.r}
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "sentry3-pages-ring: each radio's pages bring their own dials as the ring turns"):
                for k in range(10):
                    def one(n, r):
                        _ring(r, 1)
                        ws._until(lambda: _where(r) and _where(r) != (seq[n][-1] if seq[n] else "A"), 6)
                        time.sleep(1.0)
                        pg = _where(r)
                        seq[n].append(pg)
                        if pg in TITLES:
                            if pg == "G":
                                _, t = _portrait_text(o, r, f"{n} ring {pg}")
                            else:
                                _, t = _title_text(o, r, f"{n} ring {pg}")
                            titles[n][pg] = oa.ocr_has(t, TITLES[pg])
                        return pg
                    got = _par(o, one, wait=60)
                    if all(v == "A" for v in got.values()) and k > 2:
                        break
            res["clockwise"], res["titles"] = seq, titles
            bad = []
            for n in o.r:
                w = list("BCDEFGH") + ["A"]
                if seq[n] not in (w, list("BCDEFGHI") + ["A"]):
                    bad.append(f"{n}: the ring went {seq[n]} (B..G, H, A wanted)")
                miss = [p for p, ok in titles[n].items() if not ok]
                if miss:
                    bad.append(f"{n}: titles not read on {miss}")
            if bad:
                raise Refused("; ".join(bad))
            s.confirm(str(seq))
        with o.step("anticlockwise from A: H (or I with a Kraken)") as s:
            def back(n, r):
                _ring(r, -1)
                ws._until(lambda: _where(r) in ("H", "I"), 6)
                return _where(r)
            got = _par(o, back, wait=30)
            res["anticlockwise"] = got
            if any(v not in ("H", "I") for v in got.values()):
                raise Refused(f"anticlockwise from A: {got}")
            s.confirm(str(got))
        with o.step("'open sentry A'..'H': each page says its letter") as s:
            said = {}
            for p in "ABCDEFGH":
                def opn(n, r, p=p):
                    r.send(f"open sentry {p}")
                    ws._until(lambda: _where(r) == p, 8)
                    return _where(r)
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "sentry3-pages-ring: each page brings its own dial"):
                    said[p] = _par(o, opn, wait=30)
            res["open"] = said
            wrong = {p: v for p, v in said.items() if any(x != p for x in v.values())}
            if wrong:
                raise Refused(f"'open sentry L' landed elsewhere: {wrong}")
            s.confirm("A..H")
        return True, f"the ring and the pages, each title naming it: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        _wch_back(o, g0)
        oa.home_both(o)


def t_x6100_page_turn(o):
    """The X6100: the MFK held, the main dial a click, the MFK let go: A -> B with the dial unchanged; the dial spun
    (3 clicks inside 300 ms) while held moves one page only (B -> C); from C to D the MFK's release is no push (D's
    push would LISTEN its band: the dial and D's choice unchanged); the dial turned while held never tunes. The other
    radio follows to each page"""
    n = H.A
    r = o.r[n]
    res = {}
    try:
        with o.step("both on A by hand, 14.200 USB") as s:
            oa.page_both(o, "A")
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB})
            s.confirm("A")
        with o.step(f"{n}: MFK held, the dial a click, let go: B, the dial unchanged") as s:
            f0 = _fq(r)
            r.take_control()
            r.send("key MFK 1")
            time.sleep(0.3)
            r.send("knob main 1")
            time.sleep(0.6)
            mid = _fq(r)
            r.send("key MFK 0")
            r.wait("page B", lambda: r.state.get("pg") == "B", 4)
            time.sleep(1.0)
            res["A->B"] = {"pg": r.state.get("pg"), "dial": (f0, mid, _fq(r))}
            if _fq(r) != f0 or mid != f0:
                raise Refused(f"{n}: A -> B moved the dial: {res['A->B']}")
            bench.open_page(o.r[H.B], "B")
            s.confirm(str(res["A->B"]))
        with o.step(f"{n}: the dial spun 3 clicks while held: one page only (C)") as s:
            f0 = _fq(r)
            r.send("key MFK 1")
            time.sleep(0.3)
            r.send("knob main 3")
            time.sleep(0.25)
            r.send("key MFK 0")
            time.sleep(1.5)
            res["B->C"] = {"pg": r.state.get("pg"), "dial": (f0, _fq(r))}
            if r.state.get("pg") != "C" or _fq(r) != f0:
                raise Refused(f"{n}: B with 3 clicks held: {res['B->C']} (C, the dial unchanged)")
            bench.open_page(o.r[H.B], "C")
            s.confirm(str(res["B->C"]))
        with o.step(f"{n}: C -> D: the release no push (the dial and D's choice unchanged)") as s:
            f0, b0 = _fq(r), _gs(r).get("s.bsel")
            r.send("key MFK 1")
            time.sleep(0.3)
            r.send("knob main 1")
            time.sleep(0.6)
            r.send("key MFK 0")
            r.wait("page D", lambda: r.state.get("pg") == "D", 4)
            time.sleep(2.5)
            res["C->D"] = {"pg": r.state.get("pg"), "dial": (f0, _fq(r)), "bsel": (b0, _gs(r).get("s.bsel"))}
            if _fq(r) != f0 or res["C->D"]["bsel"][1] != b0:
                raise Refused(f"{n}: the release on D acted as a push: {res['C->D']}")
            bench.open_page(o.r[H.B], "D")
            s.confirm(str(res["C->D"]))
        return True, f"the X6100's MFK held and the dial turn pages, never tune, no push: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            r.send("key MFK 0")
        except OSError:
            pass
        oa.home_both(o)


_N = r"[0-9OISBLG@AÉ]"           # a digit as the pixel font's OCR gives it (its zero slashed: 8, 9, 4, @, G, A, O, É,
                                # L: the X6100's v0.3 read 'VÉ.3' at scale 5 and 4, 'VL.3' at 6, 12-04)
_VER_RE = re.compile(rf"V\s?({_N}{{1,2}}[.,]{_N}{{1,2}}[.,]{_N}{{1,3}}[.,]{_N}{{1,3}})\s+([0-9A-F@OISBLGÉT?%]{{6,9}})")
# (the commit's É, T and ?: d08a8a7 read 'DÉSABA?'; % for 7: 97dc2e7 read '9%DE2E7+', 12-04; the X6100's
# v0.3.12.49 read V4.5.12.49 on every read, 12-04: 3 as 5; its 9 read S or O on most pages of both, 12-04)
_BASE_RE = re.compile(rf"BASE\s+V\s?({_N}{{1,2}}[.,]{_N}{{1,2}}[.,]{_N}{{1,2}})")
_LIKE = {"0": "0O@89A4GÉLB", "1": "1IL7", "3": "35", "5": "5S", "8": "8B06SGD", "6": "68", "9": "9G0SO", "4": "40AD", "7": "71T?F%",
         ".": ".,", "A": "A4@", "D": "D0O", "B": "B8", "E": "EF", "F": "FE", "C": "CG(E"}
# (8 read G or D in the commit d08a8a7: the X6100's 'D@GADA?', half its reads 'DÉSADA?'; 0e7ce16 read 'BEFCEL6' by
# every read on both: 0 as B, 7 as F, 12-04; 97dc2e7 read '9%DE2E7+' on the X6100: 7 as %, C as E, 12-04; 54bc22c
# read 'SDBC22C' by every read on both: 4 as D, 12-04)


def _gui_commit(r):
    """The commit the radio's GUI is built from, as its title shows it (GIT_COMMIT, cmake/git_commit.cmake: 7 hex
    digits, '+' when built from a tree with changes), found in the running binary: the literal that is a commit here"""
    out = oa.ssh(r, "python3 -c \"import re; b=open('/usr/sbin/x6100_gui','rb').read(); print(' '.join(sorted({m.decode() "
                    "for m in re.findall(rb'\\x00([0-9a-f]{7})\\+?\\x00', b)})))\"; true")
    for c in out.split():
        if c.isalnum() and subprocess.run(["git", "cat-file", "-e", f"{c}^{{commit}}"], capture_output=True,
                                          cwd=os.path.dirname(os.path.abspath(__file__))).returncode == 0:
            return c
    return None


def _commit_like(got, want):
    """A title's commit read against the GUI's: alike, its '+' (a build with changes) read as one more character"""
    return _like(got[:len(want)], want) and len(got or "") - len(want) in (0, 1)


TITLE_READS = ((3, False), (4, False), (5, False), (4, True))   # the title's scales (stretched or not): the X6200's
                                # 'base v1.0.8' read 1.4.6 at 5 and 1.4.5 at 4 stretched, right at 3 and 4 (12-04)


def _like(got, want):
    """An OCR'd version against the real one: the same length, each character itself or one of its lookalikes"""
    got, want = (got or "").upper(), (want or "").upper()
    return len(got) == len(want) and all(g == w or g in _LIKE.get(w, w) for g, w in zip(got, want))


def t_titles_version(o):
    """Every landscape Sentry page's title on both (A-F) reads '<NAME>: v<release> <commit> - base v<base>' the same
    way: the release the remote's greeting's ('hello ... vX.Y.Z.N'), the commit the same on both (one build), the base
    the start trace's 'base: version' first word without its V (X6100 'V1.1.9 ...', X6200 '1.0.8'), which Settings >
    Info's Baseband reads too; A's name MF/HF/VHF SPECTRUM, F's SYSTEM CONTROL"""
    import orch_cov_w_cwtx as cw
    res = {}
    try:
        info = {}
        for n, r in _both(o):
            ver = (H.hello(r) or "").split()[-1:] or [""]
            base = cw._base_ver(r)
            info[n] = {"hello": ver[0], "base": base}
        res["info"] = info
        commits = {}
        for n, r in _both(o):
            with o.step(f"{n}: the titles of A-F: name, release, commit, base") as s:
                out = res[n] = {}
                want_ver = info[n]["hello"].lstrip("vV")
                want_base = info[n]["base"].split()[0].lstrip("vV") if info[n]["base"] else ""
                for pg in "ABCDEF":
                    bench.open_page(r, pg)
                    time.sleep(1.2)
                    got = None
                    for k in range(3):
                        _, t = _title_text(o, r, f"{n} title {pg} {k + 1}", TITLE_READS)
                        t = t.replace("¥", "V")         # the X6100's 'MF/HF/VHF' read 'MF /HF/¥HF' (12-04)
                        vs, bs = list(_VER_RE.finditer(t)), [x.group(1) for x in _BASE_RE.finditer(t)]
                        if vs and bs and oa.ocr_has(t, TITLES[pg]):
                            # every read judged: one that gives the version as it is, else the first
                            v = next((x for x in vs if _like(x.group(1), want_ver)), vs[0])
                            c = collections.Counter(x.group(2) for x in vs).most_common(1)[0][0]
                            b = next((x for x in bs if _like(x, want_base)), bs[0])
                            got = (v.group(1), c, b, t)
                            if _like(got[0], want_ver) and (not want_base or _like(b, want_base)):
                                break
                        time.sleep(1.0)
                    if not got:
                        raise Refused(f"{n}: page {pg}'s title not read as '{TITLES[pg]}: v... <commit> - base v...' "
                                      f"({t[:140]!r})")
                    out[pg] = got[:3]
                    if not _like(got[0], want_ver):
                        raise Refused(f"{n}: page {pg}'s release {got[0]} (the greeting's {want_ver})")
                    if want_base and not _like(got[2], want_base):
                        raise Refused(f"{n}: page {pg}'s base v{got[2]} (the start trace's {want_base})")
                commits[n] = [v[1] for v in out.values()]
                s.confirm(str(out))
        with o.step("one commit, on the pages of both: the one in each radio's GUI (read so on most pages)") as s:
            truth = {n: _gui_commit(r) for n, r in _both(o)}
            res["gui_commit"] = truth
            if truth[H.A] and truth[H.B]:
                if truth[H.A] != truth[H.B]:
                    raise Refused(f"the radios run different builds: {truth}")
                alike = {n: sum(_commit_like(c, truth[n]) for c in v) for n, v in commits.items()}
                if any(k < len(commits[n]) / 2 for n, k in alike.items()):
                    raise Refused(f"the titles' commits {commits}, the GUI's {truth} (read alike on {alike})")
                s.confirm(f"{truth[H.B]}: alike on {alike}")
            else:       # a build not from a commit here: the reads against each other
                top = {n: collections.Counter(v).most_common(1)[0] for n, v in commits.items()}
                if any(k < len(commits[n]) / 2 for n, (_, k) in top.items()) or \
                        not _like(top[H.A][0], top[H.B][0]):
                    raise Refused(f"the titles' commits: {commits} (the GUI's commit not found: {truth})")
                s.confirm(top[H.B][0])
        with o.step("Settings > Info's Baseband reads the base the titles give") as s:
            for n, r in _both(o):
                r.take_control()
                r.send("open 104")
                r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
                try:
                    txt = cw._settings_tab(o, r, "Info", f"{n} settings info", walks=2)
                finally:
                    r.send("close")
                key = info[n]["base"].split()[0] if info[n]["base"] else ""
                # the font's slashed zero read 8, 4 or @ (12-04: 1.0.8 read 1.8.8): looked for as cwtx's Info test does
                at = txt.find("Baseband")
                if not key or not oa.ocr_has(txt, "Baseband") or not (
                        oa.ocr_has(txt, key) or oa.ocr_alike(txt, f"Baseband {key.lstrip('Vv')}")):
                    raise Refused(f"{n}: Info's Baseband not {key!r} ({txt[max(at, 0):max(at, 0) + 80]!r})")
            s.confirm("Baseband as the titles")
        return True, f"every title says the release, commit and base alike on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== AIRSPACE: its three ways in; the scope's range, decay and aircraft; its centre ========

def _airspace_open_by(o, r, how):
    import suite_cover_b as cb
    r.take_control()
    if how == "ring" and "6100" in r.name:      # the X6100's MFK held and the VFO a click on from G
        bench.open_page(r, "G")
        _ring(r, 1)
    elif how == "ring":                         # the X6200's ring has no remote yet (sentry3-pages-ring's hook):
        r.send("open sentry H")                 # the ring's H, as the remote names it
    elif how == "F SYSTEM":
        cb.sys_open(r, r.host, "AIRSPACE")
    elif how == "APP":
        bench.open_page(r, "A")
        r.send("open 130")
    else:
        r.send("open sentry H")
    r.wait(f"AIRSPACE by {how}", lambda: oa.win(r) == "Airspace", 10)
    time.sleep(1.0)


def _airspace_routes(o, res):
    import suite_cover_b as cb
    g0 = {n: _gs(r) for n, r in o.r.items()}
    for r in o.r.values():
        r.send(f"set wch {HOME} {USB}")
    for how in ("open sentry H", "F SYSTEM", "APP", "ring"):
        with o.step(f"AIRSPACE opened by {how} on both") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "sentry3-airspace: the pages on the way bring their own dials"):
                got = _par(o, lambda n, r, how=how: (_airspace_open_by(o, r, how), oa.win(r))[1], wait=60)
                res[how] = got
                for r in o.r.values():
                    bench.close_apps(r, keep_dial=False)
                oa.page_both(o, "A")
            s.confirm(str(got))
    for n, r in o.r.items():
        cb.sys_back(r, r.host, g0[n].get("s.sys"))
    _wch_back(o, g0)


def t_airspace_routes(o):
    """AIRSPACE (win Airspace) on both by each way in: the remote's 'open sentry H' (the ring's H), F SYSTEM >
    AIRSPACE (F2), APP > Airspace ('open 130'), the ring a click on from G (the X6100's MFK held and the VFO; the
    X6200's ring, a GUI hook). F's choice and G's own channel put back"""
    res = {}
    try:
        oa.page_both(o, "A")
        _airspace_routes(o, res)
        return True, f"AIRSPACE opens by every way in: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_airspace_no_receiver(o):
    """The owner at the X6200 (hands): AIRSPACE by every way in (as sentry3-airspace-routes), then every ADS-B receiver
    pulled out of its HOST port (the RTL-SDR, a GNS 5890 or microADSB: never the hub's power): AIRSPACE's scope asks
    for one ('NO ADS-B RECEIVER', 'PLUG AN RTL-SDR ...'); plugged back: the receiver there again (sdr 1)"""
    H.owner_gate("hands", "someone at the X6200 to pull its ADS-B receivers out of the HOST port and plug them back")
    n = H.B
    r = o.r[n]
    res = {}
    try:
        oa.page_both(o, "A")
        _airspace_routes(o, res)
        have0 = ws._usb(r)
        rx_kinds = ("RTL", "HACKRF", "BLADERF", "GNS", "MICRO")
        with o.step(f"{n}: every ADS-B receiver out: AIRSPACE asks for one") as s:
            r.send("open sentry H")
            r.wait("AIRSPACE", lambda: oa.win(r) == "Airspace", 10)
            ws._ask(o, r, "pull every sdr and ads-b stick out of the host port (not the hub's power)",
                    _slow(lambda: not ws._kinds(ws._usb(r), *rx_kinds)), 240, "no ADS-B receiver on its USB")
            time.sleep(4.0)
            p, t = ws._read(o, r, f"{n} airspace no receiver")
            res["asks"] = {"no receiver": oa.ocr_has(t, "NO ADS-B RECEIVER") or oa.ocr_has(t, "NOADSBRECEIVER"),
                           "plug": oa.ocr_has(t, "PLUG AN RTL")}
            if not all(res["asks"].values()):
                raise Refused(f"{n}: AIRSPACE with no receiver: {res['asks']} ({' '.join(t.split())[:160]!r})")
            s.confirm(str(res["asks"]))
        with o.step(f"{n}: plugged back: the receivers there again") as s:
            want = {k for k, _, _ in ws._kinds(have0, *rx_kinds)}
            ws._ask(o, r, "plug the sdr and ads-b sticks back into the host port",
                    _slow(lambda: want <= {k for k, _, _ in ws._usb(r)}), 240, "the receivers back")
            ws._until(lambda: r.state.get("sdr") == 1 or "RTL" not in want, 30, 1.0)
            res["back"] = [k for k, _, _ in ws._usb(r)]
            s.confirm(str(res["back"]))
        return True, f"AIRSPACE by every way, its request for a receiver with none: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def _air_icaos(t):
    return {m for m in re.findall(r"\b([0-9A-F@OIS]{6})\b", t.upper().translate(str.maketrans({"@": "0"})))
            if re.search(r"\d", m)}


# AIRSPACE's dump1090s' raw ports (--net-ro-port, from their command lines; SBS and the rest are off: 0), each read
# by socat for a while, the frames gathered. Neither radio has an nc: the SBS read before this never ran
D1090_RAW_SH = ("f=/tmp/bench_raw.txt; rm -f $f; ns=; "
                "for p in $(pidof dump1090-fa); do "
                "P=$(tr '\\0' '\\n' < /proc/$p/cmdline | grep -A1 -x -e --net-ro-port | tail -1); "
                "[ -n \"$P\" ] && { socat -u TCP:127.0.0.1:$P STDOUT >> $f 2>/dev/null & ns=\"$ns $!\"; }; done; "
                "sleep {secs}; [ -n \"$ns\" ] && kill $ns 2>/dev/null; cat $f 2>/dev/null; rm -f $f; true")


def _d1090_icaos(r, secs=10):
    """The ICAOs AIRSPACE's dump1090 decodes in secs, from its raw frames ('*', hex digits, ';'): the address is in
    the clear in DF11 (56 bits) and DF17/18 (112 bits), the 6 hex digits after the first byte. Not its SBS port
    (30003): AIRSPACE starts dump1090 with it off, and it was read by an nc neither radio has (nothing in every run
    till 12-06)"""
    out = oa.ssh(r, D1090_RAW_SH.replace("{secs}", str(int(secs))), secs + 25)
    got = set()
    for fr in re.findall(r"\*([0-9A-Fa-f]{14}|[0-9A-Fa-f]{28});", out):
        df = int(fr[:2], 16) >> 3
        if (len(fr) == 14 and df == 11) or (len(fr) == 28 and df in (17, 18)):
            got.add(fr[2:8].upper())
    return got


def t_airspace_scope(o):
    """AIRSPACE on each radio with an SDR (its 1090 MHz antenna), its list forgotten first (F5 held): aircraft in the
    list (LIVE in the head, rows with an ICAO, a height and a track), the same ICAOs as dump1090's raw frames carry
    (one at least, compared loosely); F1 steps the range by size (0.5, 1, 5 ... 250 NM, round: adsb_range and F1's
    'RANGE <x> NM'), the VFO 3 clicks one step out and 3 back; the MFK chooses another aircraft (the TARGET lines
    change, with two or more); F2 steps DECAY (OFF, 1, 2, 5 MIN ... HOLD: adsb_decay, the label), 5 MIN its default
    (the setting's). Range and decay put back"""
    res = {}
    try:
        for n, r in ws._sdr_ones(o):
            out = res[n] = {}
            rng0, dec0 = oa.cfg(r, "adsb_range"), oa.cfg(r, "adsb_decay")
            try:
                with o.step(f"{n}: AIRSPACE: aircraft listed, dump1090's ICAOs among them") as s:
                    r.send("open sentry H")
                    r.wait("AIRSPACE", lambda: oa.win(r) == "Airspace", 10)
                    # the list forgotten first: an earlier run's aircraft, still chosen, kept the list scrolled to
                    # it, 10 minutes old, and the one live aircraft above out of sight (12-06 15:09: 1 live, 9 old)
                    ws._hold(r, "F5", 1.6)
                    time.sleep(0.6)
                    c = ws._until(lambda: (lambda c: c if c and c[0] > 0 else None)(
                        ws._airspace_counts(o, r, f"{n} airspace counts")), 150, 6.0)
                    if not c:
                        # dump1090 itself asked: nothing there either is the antenna (the owner's: the X6200's stick
                        # heard none in two runs on 12-04 while the X6100's listed aircraft), else the screen's fault
                        sbs = _d1090_icaos(r, 15)
                        if not sbs:
                            raise Refused(f"needs the owner's word: a 1090 MHz antenna on {n}'s SDR stick (AIRSPACE "
                                          f"and dump1090's frames had no aircraft in 150 s)")
                        raise Refused(f"{n}: AIRSPACE listed no aircraft in 150 s, dump1090 has {sorted(sbs)[:6]}")
                    # dump1090's ICAOs 10 s at a time, the list read again each time, for up to a minute till one is
                    # on it: an aircraft far off is heard now and then. Read loosely: the font's slashed 0 read B and
                    # its 5 S (12-06)
                    sbs, common, t = set(), [], ""
                    for k in range(6):
                        sbs |= _d1090_icaos(r)
                        p = oa.shot(o, r, f"{n} airspace list")
                        t = oa.ocr(p, AIR_LIST_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, AIR_LIST_BOX, psm=11)
                        common = sorted(b for b in sbs if oa.ocr_alike(t, b))
                        if common:
                            break
                    seen = _air_icaos(t)
                    # a row: an ICAO and a height (FL400 or 12000 ft)
                    rows = [ln for ln in t.upper().splitlines() if _air_icaos(ln) and
                            re.search(r"FL\s?\d{3}\b|\b\d{3,5}\b", ln)]
                    out["list"] = {"counts": c, "icaos": sorted(seen)[:8], "sbs": len(sbs), "common": common,
                                   "rows": len(rows)}
                    if not rows or not common:
                        raise Refused(f"{n}: AIRSPACE's list {out['list']} (rows with an ICAO and a height, one "
                                      f"ICAO of dump1090's wanted)")
                    s.confirm(str(out["list"]))
                with o.step(f"{n}: F1 the range by size, round; the VFO 3 clicks a step") as s:
                    bench.cfg_set(r, "adsb_range", AIR_RANGE_IDX[0])
                    seen = []
                    for k in range(len(AIR_RANGES)):
                        bench.tap(r, "F1")
                        time.sleep(0.8)
                        seen.append(int(oa.cfg(r, "adsb_range")))
                    want = AIR_RANGE_IDX[1:] + AIR_RANGE_IDX[:1]
                    lab = _fk_safe(r)[0]
                    f_vfo = _fq(r)
                    with bench.apart({"freq": bench.STEPPED}, f"sentry3-airspace-scope: {n}'s VFO in AIRSPACE (the "
                                                              f"range: it must not tune, judged)"):
                        r.send("knob main 3")
                        time.sleep(1.0)
                        v_out = int(oa.cfg(r, "adsb_range"))
                        r.send("knob main -3")
                        time.sleep(1.0)
                        v_in = int(oa.cfg(r, "adsb_range"))
                        tuned = _fq(r) != f_vfo
                        if tuned:
                            bench.ensure(r, {"freq": f_vfo})
                    out["range"] = {"F1": seen, "label": lab, "VFO": (v_out, v_in), "the dial tuned": tuned}
                    if seen != want or v_out != AIR_RANGE_IDX[1] or v_in != AIR_RANGE_IDX[0] or tuned:
                        raise Refused(f"{n}: the range {out['range']} (F1 {want}, the VFO 1 NM out and 0.5 back, the "
                                      f"dial untouched)")
                    if re.search(r"RANGE", lab, re.I) and not re.search(r"RANGE\s+0?[.,]5\s*NM", lab, re.I):
                        raise Refused(f"{n}: F1 reads {lab!r} at 0.5 NM")
                    s.confirm(str(out["range"]))
                with o.step(f"{n}: the MFK chooses another aircraft") as s:
                    bench.cfg_set(r, "adsb_range", AIR_RANGE_IDX[-1])
                    time.sleep(1.5)
                    c = ws._airspace_counts(o, r, f"{n} airspace counts 2") or (0, 0)
                    p0 = oa.shot(o, r, f"{n} target before")
                    r.send("knob mfk 1")
                    time.sleep(1.2)
                    p1 = oa.shot(o, r, f"{n} target after")
                    t0 = " ".join(oa.ocr(p0, AIR_DET_BOX, psm=6, stretch=True).split()) if p0 else ""
                    t1 = " ".join(oa.ocr(p1, AIR_DET_BOX, psm=6, stretch=True).split()) if p1 else ""
                    out["target"] = {"aircraft": c, "before": t0[:60], "after": t1[:60]}
                    if sum(c) >= 2 and not (t0 or t1):
                        raise Refused(f"{n}: AIRSPACE's TARGET lines not read ({AIR_DET_BOX})")
                    if sum(c) >= 2 and t0 == t1:
                        raise Refused(f"{n}: the MFK left the TARGET as it was: {out['target']}")
                    s.confirm(str(out["target"]))
                with o.step(f"{n}: F2 DECAY round, 5 MIN its default") as s:
                    bench.cfg_set(r, "adsb_decay", 0)
                    seen, labs = [], []
                    for k in range(len(AIR_DECAYS)):
                        bench.tap(r, "F2")
                        time.sleep(0.8)
                        seen.append(int(oa.cfg(r, "adsb_decay")))
                        labs.append(_fk_safe(r)[1])
                    out["decay"] = {"seen": seen, "labels": labs}
                    if seen != list(range(1, len(AIR_DECAYS))) + [0]:
                        raise Refused(f"{n}: F2's DECAY steps {seen}")
                    if re.search(r"DECAY", labs[2], re.I) and not re.search(r"DECAY\s+5\s*MIN", labs[2], re.I):
                        raise Refused(f"{n}: F2 at decay 3 reads {labs[2]!r} (DECAY 5 MIN)")
                    s.confirm(str(out["decay"]))
            finally:
                for k, v in (("adsb_range", rng0), ("adsb_decay", dec0)):
                    try:
                        bench.cfg_set(r, k, v)
                    except Refused:
                        pass
                bench.close_apps(r, keep_dial=False)
        with o.step("the decay's default is 5 MIN (the setting's own, in the GUI's source)") as s:
            src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "cfg",
                               "settings_manager.h")
            m = re.search(r'p_adsb_decay\{"adsb_decay",\s*(\d+)', open(src).read()) if os.path.exists(src) else None
            if not m or AIR_DECAYS[int(m.group(1))] != "5 MIN":
                raise Refused(f"adsb_decay's default {m.group(1) if m else None} (3, 5 MIN wanted)")
            s.confirm("5 MIN")
        return True, f"AIRSPACE's aircraft, range, choice and decay: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def _air_head(o, r, label):
    _, t = ws._read(o, r, label, (0, 0, 800, 50))
    return " ".join(t.split())


def t_airspace_centre(o):
    """AIRSPACE's centre: on the X6200 with its Bluetooth GPS's fix (the owner's word) 'GPS <lat> <lon>' near gpsd's
    fix; on the X6100 (no GPS): the QTH locator's ('QTH <loc>', compared with cfg? qth, never said); the phone's
    position (pos, a test place): 'PHONE 10.1235 20.6543'; given no more, after 10 minutes the locator's again; the
    locator made invalid for a moment (cfg qth '-', put back at once): 'NO GPS OR QTH: CENTRED ON TRAFFIC'"""
    H.owner_gate("gps", "the Bluetooth GPS (GLO 2) on and with a fix for the X6200")
    res = {}
    a, b = o.r[H.A], o.r[H.B]
    qth0 = None
    try:
        with o.step(f"{H.B}: AIRSPACE centred on its GPS's fix") as s:
            tpv = ([x for x in ws._gpsd(b, 5).splitlines() if '"class":"TPV"' in x] or [""])[-1]
            la, lo = re.search(r'"lat":(-?[\d.]+)', tpv), re.search(r'"lon":(-?[\d.]+)', tpv)
            if not la or not lo:
                raise Refused(f"{H.B}: gpsd has no fix")
            lat, lon = float(la.group(1)), float(lo.group(1))
            b.send("open sentry H")
            b.wait("AIRSPACE", lambda: oa.win(b) == "Airspace", 10)
            time.sleep(3.0)
            t = _air_head(o, b, f"{H.B} airspace gps")
            m = re.search(r"GPS\s+(-?\d+[.,]\d+)\s+(-?\d+[.,]\d+)", t)
            near = bool(m) and abs(float(m.group(1).replace(",", ".")) - lat) < 0.01 and \
                abs(float(m.group(2).replace(",", ".")) - lon) < 0.01
            res["gps"] = near
            bench.close_apps(b, keep_dial=False)
            if not near:
                raise Refused(f"{H.B}: AIRSPACE not centred on the GPS's fix")
            s.confirm("GPS")
        if ws._gps_reports(a):
            raise Refused(f"{H.A}: a GPS reports there: the locator, phone and traffic steps need the radio without one")
        with o.step(f"{H.A}: QTH, the phone's position, 10 minutes on: QTH again") as s:
            qth = str(oa.cfg(a, "qth")).upper()
            sq = oa.squash
            a.send("open sentry H")
            a.wait("AIRSPACE", lambda: oa.win(a) == "Airspace", 10)
            time.sleep(2.5)
            t0 = _air_head(o, a, f"{H.A} airspace qth")
            a.send(f"pos {ws.TEST_POS[0]:.6f} {ws.TEST_POS[1]:.6f} 20")
            time.sleep(3.0)
            t1 = _air_head(o, a, f"{H.A} airspace phone")
            o.st.ev(f"{H.A}: the phone's position left to age 10 minutes (AIRSPACE's centre then the locator's)", "conf")
            time.sleep(610)
            t2 = _air_head(o, a, f"{H.A} airspace phone aged")
            res["centre"] = {"qth": bool(qth) and sq(qth[:4]) in sq(t0),
                             "phone": "PHONE" in t1 and bool(re.search(r"10[.,]1[0-9]{2}", t1)),
                             "aged": bool(qth) and sq(qth[:4]) in sq(t2) and "PHONE" not in t2}
            if not all(res["centre"].values()):
                raise Refused(f"{H.A}: AIRSPACE's centre {res['centre']}")
            s.confirm(str(res["centre"]))
        with o.step(f"{H.A}: no locator (cfg qth '-' a moment): centred on the traffic") as s:
            qth0 = str(oa.cfg(a, "qth"))
            a.take_control()
            a.send("cfg qth -")
            time.sleep(3.0)
            t3 = _air_head(o, a, f"{H.A} airspace traffic")
            a.send(f"cfg qth {qth0}")
            if ws._until(lambda: str(oa.cfg(a, "qth")) == qth0, 8, 0.5):    # its value never said
                qth0 = None
            res["traffic"] = bool(re.search(r"CENTRED\s+ON\s+TRAFFIC", t3))
            if not res["traffic"]:          # the head as read, its locator left out (never said)
                shown = re.sub(r"QTH\s+\S+", "QTH <locator>", t3)[:100]
                raise Refused(f"{H.A}: no locator: the head reads {shown!r}")
            s.confirm("CENTRED ON TRAFFIC")
        return True, f"AIRSPACE's centre: the GPS, the phone's, the locator, the traffic: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if qth0 is not None:
            try:
                a.send(f"cfg qth {qth0}")
            except OSError:
                pass
        a.send("pos 0 0 100000")
        oa.home_both(o)


# ======== The heading from gpsd: the GPS's course while moving (df-gpsd-heading, but the USB compass) ========

def t_df_heading(o):
    """The X6200 with its Bluetooth GPS (the owner's word) and page I (its test source when no Kraken): standing
    still, /api/df's gp src 0 and the HEADING row the hand heading ('ANT 0'S COMPASS BEARING'); the owner asked to
    move the radio over 2 m/s (a car): gp src 1 and the row 'IN USE: GPS COURSE <deg> (GPSD)', N UP GPS; stopped: the
    course held 2 minutes (src 1 still at 90 s), the hand heading after. (A USB compass: none on the bench)"""
    H.owner_gate("gps", "the Bluetooth GPS (GLO 2) on and with a fix for the X6200")
    H.owner_gate("hands", "the X6200 taken for a drive (over 2 m/s) and stopped, as the banner asks")
    n = H.B
    r = o.r[n]
    res, opened = {}, False

    def gp():
        """/api/df's gpsd part without the position (never said: the owner's place)"""
        st, d = oa.http_json(r, "/api/df")
        g = (d.get("gp") or {}) if isinstance(d, dict) else {}
        return {k: g.get(k) for k in ("gpsd", "mode", "src", "heading", "speed")}
    try:
        with o.step(f"{n}: page I standing still: the hand heading") as s:
            import suite_cover_b as cb
            cb.df_open(r, r.host, cb.ip_of(r))
            opened = True
            time.sleep(3.0)
            g = gp()
            _, t = ws._read(o, r, f"{n} df still")
            res["still"] = {"gp": g, "row": bool(re.search(r"HEADING.*(COMPASS\s+BEARING|IN\s+USE)", t))}
            if int(g.get("src") or -1) == 1:
                raise Refused(f"{n}: standing, the heading is the GPS's course: {g}")
            s.confirm(str(res["still"]))
        with o.step(f"{n}: moving over 2 m/s: GPS COURSE in use") as s:
            ws._ask(o, r, "drive the x6200 over 2 m/s (7 km/h) for a minute",
                    _slow(lambda: int(gp().get("src") or -1) == 1), 600, "the GPS's course in use")
            g = gp()
            _, t = ws._read(o, r, f"{n} df moving")
            t1 = " ".join(t.split())
            res["moving"] = {"gp": g, "row": bool(re.search(r"IN\s+USE:\s*GPS\s+COURSE\s+\d+\s*\(GPSD\)", t1)),
                             "n up": bool(re.search(r"N\s+UP\s+GPS", t1))}
            if not res["moving"]["row"] or float(g.get("speed") or 0) <= 2.0:
                raise Refused(f"{n}: moving: {res['moving']} ({t1[:160]!r})")
            s.confirm(str(res["moving"]))
        with o.step(f"{n}: stopped: the course held 2 minutes, then the hand heading") as s:
            ws._ask(o, r, "stop the car and stay still", _slow(lambda: 0 <= float(gp().get("speed") or 9) < 0.5),
                    600, "standing still")
            t_stop = time.time()
            time.sleep(90)
            held = int(gp().get("src") or -1) == 1
            ws._until(lambda: int(gp().get("src") or -1) != 1, 60, 3.0)
            after = time.time() - t_stop
            res["stopped"] = {"held at 90 s": held, "let go after s": round(after)}
            if not held or int(gp().get("src") or -1) == 1:
                raise Refused(f"{n}: stopped: {res['stopped']} (held 2 minutes, then let go)")
            s.confirm(str(res["stopped"]))
        return True, f"page I's heading from the GPS's course while moving: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if opened:
            import suite_cover_b as cb
            cb.df_close(r, r.host)
        oa.home_both(o)


# ======== A's scan locks on a signal in SCANNER and logs it to C LOG (over the cable) ========

A_STOP_HZ = 14250000            # both dials; the sender's 2.5 kHz tone puts its carrier on 14.2525 MHz, clear of the
A_STOP_HZ_X6100 = 14030000      # the X6100 listening: its scan's views are some 50 kHz, the first round 14.025, and it
                                # never reached 14.2525 in the over (12-06: it stopped on 14.0499, 14.074 and 14.1399 on
                                # the way); 14.0325 is in its first view, its top edge's lift (14.0499) clear
A_STOP_TONE = 2500              # listener's place (its A comes back there, or goes on, as the lock ends)
A_NEAR = 1500                   # a lock puts A's dial this near the signal (suite_air_c's sentry-lock)
A_AWAY_HZ = 14400000            # the sender's dial once its carrier ends (receive only): past 20 m's top, where A's scan
                                # of the band takes nothing. Left on its dial the X6100 kept the lock heard 8 s past its
                                # carrier, and idle 50 kHz up (14.30) or 100 Hz under the place its dial drew A's locks
                                # (12-06 03:54: the X6200's dial moved to 14.2499, the radios out of sync)
APART_RX = {"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED, "agc": bench.STEPPED,
            "zoom": bench.STEPPED, "pre": bench.STEPPED, "att": bench.STEPPED, "rfg": bench.STEPPED}


def _what_rows(h, word):
    """C LOG's entries whose WHAT starts with word: {hz: the whole line}"""
    import suite_cover_b as cb
    return {x[0]: "\t".join(x) for x in cb.log_rows(h) if len(x) > 7 and x[7].startswith(word)}


def _log_gained(h, word, before, secs=75.0):
    """C LOG gained an entry named word, or the one it had changed (counted up, heard later): their Hz, or [] once
    secs went by (the GUI writes its list within a minute)"""
    return ws._until(lambda: [k for k, v in _what_rows(h, word).items() if before.get(k) != v], secs, 5.0) or []


def _near_rows(h, car):
    import suite_cover_b as cb
    return {x[0]: "\t".join(x) for x in cb.log_rows(h) if x and x[0].lstrip("-").isdigit() and
            abs(int(x[0]) - car) <= 3000}


def t_a_scan_stop(o, s, l):
    """l's SCAN CFG style SCANNER (its A on its quiet dial while the style changes; put back after); inside s's over
    (0.1 W, a 2.5 kHz tone in USB on 14.250: the carrier on 14.2525, clear of l's place; 14.030, the carrier 14.0325, for
    the X6100's narrow view, A_STOP_HZ_X6100) l's A scans 20 m (F1): it locks
    within 1.5 kHz of the carrier within 8 s, stays there while s talks, goes on 1.5-7.5 s after s stops (GO ON AFTER
    3 s; the X6100's slower frames; s's dial off 20 m, A_AWAY_HZ, as its carrier ends: its idle dial draws A's locks);
    F1 again ends the scan, the style put back before the radios are alike again; C LOG gains an entry near 14.2525, or the one there is
    counted up (put back by C's own F2)"""
    import suite_cover_b as cb
    S, L = o.r[s], o.r[l]
    res, said, style0 = {}, [], None
    before = ws._c_kept(L)
    fd = A_STOP_HZ_X6100 if "6100" in l else A_STOP_HZ
    car = fd + A_STOP_TONE
    rows0 = _near_rows(L.host, car)
    try:
        with o.step(f"{l}: SCAN CFG's style SCANNER (its A on its quiet dial meanwhile)") as st:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             f"sentry3-a-scan-stop: {l}'s A on its quiet dial while SCAN CFG's style changes"):
                o.changing += 1
                try:
                    bench.open_page(L, "A")
                    L.send(f"set freq {cb.quiet_hz(L)}")
                    time.sleep(1.0)
                    style0 = ws._style_to(L, "SCANNER")
                    bench.open_page(L, "A")
                    L.take_control()
                    L.send("knob main 1")               # A by hand: the style's AUTO round its place let go
                    time.sleep(1.0)
                finally:
                    o.changing -= 1
                o.both({"freq": fd, "mode": USB})
            st.confirm(f"SCANNER (was {style0})")
        got = {}

        def away():
            o.changing += 1
            try:
                bench.ensure(S, {"freq": A_AWAY_HZ})
            except Refused as e:
                got["away_err"] = str(e)
            finally:
                o.changing -= 1

        def body(watch):
            th = threading.Thread(target=lambda: got.update(out=bench.tci_send(S, [[A_STOP_TONE, 12.5]], max_s=14.0,
                                                                                 watch=watch)))
            th.start()
            try:
                L.wait(f"{s} on the air", lambda: S.tx or bool(watch.why), 6)
                time.sleep(1.0)
                t_s = time.time()
                L.take_control()
                bench.tap(L, "F1")
                track, t_lock, t_off = [], None, None
                while time.time() - t_s < 22:
                    f = _fq(L)
                    track.append((round(time.time() - t_s, 1), f, bool(S.tx)))
                    if t_lock is None and abs(f - car) <= A_NEAR:
                        t_lock = time.time() - t_s
                    if t_off is None and t_lock is not None and not S.tx:
                        t_off = time.time() - t_s
                        threading.Thread(target=away, daemon=True).start()     # s's dial off 20 m at once
                    if t_off is not None and abs(f - car) > A_NEAR:
                        break
                    time.sleep(0.1)
                got.update(track=track, t_lock=t_lock, t_off=t_off, t_go=time.time() - t_s, t_s=t_s)
            finally:
                th.join(20)
        with bench.apart(APART_RX, f"sentry3-a-scan-stop: {l}'s A scans 20 m under {s}'s over"):
            H.over(o, s, l, fd, USB, f"sentry3-a-scan-stop {s}>{l}", body, pages=False)
            # still on the carrier after the watch (12-06: the X6200 held 14.2525 36 s past the X6100's over, 'last
            # heard 0.0 s before'): l's spectrum there each second after the over, then s's dial 50 kHz away (receive
            # only) and whether the lock then ends: s's leak, or l's own
            track = got.get("track") or []
            if track and got.get("t_off") is not None and abs(track[-1][1] - car) <= A_NEAR:
                t_end = got["t_s"] + got["t_off"]
                got["after"] = [(k, (lambda v: v and round(v, 1))(bench.spectrum_level(L, car, t_end + k, t_end + k + 1,
                                                                                         half=300)[0]))
                                for k in range(-2, min(20, int(time.time() - t_end)))]
                away()                      # done at the carrier's end already: then nothing more of s's
                t0 = time.time()
                got["sender_away"] = "held"
                while time.time() - t0 < 6.0:
                    if abs(_fq(L) - car) > A_NEAR:
                        got["sender_away"] = round(time.time() - t0, 1)
                        break
                    time.sleep(0.1)
            if re.search(r"SCAN\W+(ON|CHANS)", ws._fk(L)[0], re.I):
                bench.tap(L, "F1")
            time.sleep(1.0)
            # SCAN CFG's style as found before the declaration ends: SCANNER's AUTO, the scan off, still locks round
            # A's place (12-06: on the sender's idle dial 100 Hz under, l's dial moved, the radios out of sync)
            if style0:
                try:
                    ws._style_to(L, style0)
                    style0 = None
                except Refused as e:
                    said.append(str(e))
            o.both({"freq": fd, "mode": USB})   # alike again before the declaration ends (a lock let go)
        track = got.get("track") or []
        t_lock, t_off = got.get("t_lock"), got.get("t_off")
        during = [f for t, f, tx in track if t_lock is not None and t > t_lock + 1.0 and tx]
        stayed = bool(during) and all(abs(f - car) <= A_NEAR for f in during)
        gone = (got.get("t_go") - t_off) if t_off is not None and got.get("t_go") else None
        go_max = 7.5 if "6100" in l else 6.5
        rows = ws._until(lambda: (lambda now: [k for k, v in now.items() if rows0.get(k) != v])(
            _near_rows(L.host, car)), 75, 5.0)
        res = {"locked after s": t_lock and round(t_lock, 1), "stayed": stayed,
               "went on after s": gone and round(gone, 1), "C LOG new or counted up": rows or [],
               "track": track[-8:]}
        if "sender_away" in got:
            res.update(after_spectrum=got.get("after"), sender_away=got["sender_away"],
                       sentry=[x[:160] for x in oa.ssh(L, "grep 'sentry: A' /tmp/x6100_log.txt | tail -6; true")
                               .splitlines()])
        if t_lock is None or t_lock > 8 or not stayed or gone is None or not 1.5 <= gone <= go_max or not rows:
            return False, f"{l}'s A in SCANNER with {s}'s carrier on {car / 1e6:.4f}: {res}", res
        return True, f"{l}'s A locked on {s}'s carrier, held, went on after it, logged: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            if style0:
                try:
                    ws._style_to(L, style0)
                except Refused as e:
                    said.append(str(e))
            ws._c_back(o, l, L, before, said)
            bench.open_page(L, "A")
            bench.ensure(L, {"freq": fd, "mode": USB})
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== E: EMERGENCY's SCAN ALL whole: A's twelve, B's 53, a stop on each, the rows' marks, C LOG, F1 ends it ====

EMER_70CM = 446000000           # 70CM CALL: one of B's, where the HackRF sends
EMER_70CM_ROW = 20              # its row in emer[] (E's list order)
EMER_MMSN = 14300000            # MMSN 20 M: one of A's, where the other radio's over goes


def _e_rows_text(o, r, label):
    p = oa.shot(o, r, label)
    if not p:
        return ""
    t = oa.ocr(p, (200, 76, 790, 300), psm=6, stretch=True) + "\n" + oa.ocr(p, (0, 300, 800, 410), psm=6,
                                                                               stretch=True)
    return " ".join(t.upper().split())


def t_e_emergency_all(o, s, l):
    """The X6200 (l, its RTL-SDR fed by the HackRF on this computer: the owner's word) on E's EMERGENCY, row 70CM CALL
    chosen (its neighbours in sight): F1 SCAN ALL ('Scan all: On'): A walks its twelve in frequency order, B (bscan 3)
    walks its 53 (above 55 MHz, ascending), the rows marked A and B, the line 'SCANNING ALL: A ..., B ...'. The HackRF's
    FM tone on 446.000 at minimum gain: B stops there and holds (bhz 446.000, '*B' on its row, B ... (STOPPED)), C LOG
    gains '70CM CALL'; F1 off. Then s's over (0.1 W, 1 kHz in USB on 14.300) with F1 again: A stops on 14.300 and holds,
    C LOG gains 'MMSN 20 M'; F1 ends it ('Scan all: Off', bscan 0). E's type and row and C LOG put back"""
    H.owner_gate("hackrf", "the HackRF's cable into the X6200's RTL-SDR, 446.000 MHz at minimum gain")
    import suite_cover_b as cb
    S, L = o.r[s], o.r[l]
    h = L.host
    g0 = _gs(L)
    before = ws._c_kept(L)
    res, said = {}, []
    if L.state.get("sdr") != 1:
        return False, f"{l}: no SDR on its HOST port (sdr 0)", res
    named0 = {w: _what_rows(h, w) for w in ("70CM", "MMSN")}
    try:
        with o.step(f"{l}: E's EMERGENCY, row 70CM CALL; {s} on page A; both 14.300 USB") as st:
            o.changing += 1
            try:
                bench.open_page(S, "A")
                ws._e_open(L)
                cb.pick(L, h, "s.drow", EMER_70CM_ROW, cb.EMER_N)
                o.both({"freq": EMER_MMSN, "mode": USB})
            finally:
                o.changing -= 1
            st.confirm("ready")
        with bench.apart(APART_RX, f"sentry3-e-emergency-all: {l}'s EMERGENCY scan moves its dial and B"):
            with o.step(f"{l}: F1 SCAN ALL: A's twelve in order, B's above 55 MHz ascending, the rows' marks") as st:
                L.take_control()
                bench.tap(L, "F1")
                lab = ws._until(lambda: (lambda t: t if re.search(r"SCAN ALL\W+ON", t, re.I) else None)(ws._fk(L)[0]),
                                4, 0.3)
                a_seen, b_seen, text, t0 = [], [], "", time.time()
                while time.time() - t0 < 40:
                    f, b = _fq(L), _i(L, "bhz")
                    if not a_seen or a_seen[-1] != f:
                        a_seen.append(f)
                    if b and (not b_seen or b_seen[-1] != b):
                        b_seen.append(b)
                    if not text and time.time() - t0 > 12:
                        text = _e_rows_text(o, L, f"{l} e scanning")
                    time.sleep(0.1)
                order = [ws.EMER_X.index(x) for x in a_seen if x in ws.EMER_X]
                skips = [(a, b) for a, b in zip(order, order[1:]) if b != (a + 1) % len(ws.EMER_X)]
                b_low = [x for x in b_seen if x < 55000000]
                b_walk = b_seen[1:]                 # its first: B's own channel before the scan
                b_down = [(a, b) for a, b in zip(b_walk, b_walk[1:]) if b < a]
                b_down = b_down[1:] if b_down and b_down[0][0] >= 400000000 and b_down[0][1] <= 130000000 else b_down
                res["walk"] = {"label": lab, "A": [x / 1e6 for x in a_seen][:12], "A skips": skips,
                               "B": len(b_seen), "B under 55 MHz": b_low, "B backwards": b_down[:3],
                               "bscan": L.state.get("bscan"),
                               "line": bool(re.search(r"SCANNING\s*ALL:\s*A\b.*\bB\b", text))}
                if not lab or len(order) < 4 or skips or len(b_seen) < 4 or b_low or b_down or \
                        L.state.get("bscan") != 3 or not res["walk"]["line"]:
                    raise Refused(f"{l}: SCAN ALL's walk: {res['walk']}")
                st.confirm(str(res["walk"]))
            with o.step(f"{l}: the HackRF on 446.000: B stops there and holds, '*B', C LOG '70CM CALL'") as st:
                if not ws._until(lambda: 223500000 <= _i(L, "bhz") < EMER_70CM, 200, 0.2):
                    raise Refused(f"{l}: B's scan never came near 446.000 within 200 s (bhz {L.state.get('bhz')})")
                with ws._hackrf_send(o, "sentry3-e-emergency-all: B stops on 70CM CALL", EMER_70CM, 22,
                                     fm_tone_hz=1000) as hk:
                    stop = ws._until(lambda: _i(L, "bhz") == EMER_70CM, 16, 0.2)
                    held = bool(stop) and not ws._until(lambda: _i(L, "bhz") != EMER_70CM, 5, 0.2)
                    text = _e_rows_text(o, L, f"{l} e b stopped")
                    hk.done(3)
                rows = _log_gained(h, "70CM", named0["70CM"])
                res["B stop"] = {"stopped": bool(stop), "held": held,
                                 "*B": bool(re.search(r"446[.,]0+\s*\*\s*B", text)),
                                 "line": bool(re.search(r"\bB\b.*446[.,]0+.*\(STOPPED\)", text)), "C LOG": bool(rows)}
                if not all(res["B stop"].values()):
                    raise Refused(f"{l}: B with the HackRF on 446.000: {res['B stop']}")
                ws._e_stop_scan(L)
                st.confirm(str(res["B stop"]))
            got = {}

            def body(watch):
                th = threading.Thread(target=lambda: got.update(out=bench.tci_send(S, [[1000, 12.0]], max_s=14.0,
                                                                                     watch=watch)))
                th.start()
                try:
                    time.sleep(1.2)
                    L.take_control()
                    bench.tap(L, "F1")
                    end, seen = time.time() + 11.0, []
                    while time.time() < end:
                        f = _fq(L)
                        if not seen or seen[-1] != f:
                            seen.append(f)
                        if abs(f - EMER_MMSN) <= 3000 and "text" not in got and time.time() > end - 4:
                            got["text"] = _e_rows_text(o, L, f"{l} e a stopped")
                        time.sleep(0.1)
                    got.update(seen=seen, held=_fq(L))
                finally:
                    th.join(20)
            with o.step(f"{s}'s over on 14.300: {l}'s A stops there and holds, C LOG 'MMSN 20 M'") as st:
                H.over(o, s, l, EMER_MMSN, USB, f"sentry3-e-emergency-all {s}>{l}", body, pages=False)
                rows = _log_gained(h, "MMSN", named0["MMSN"])
                t = got.get("text") or ""
                res["A stop"] = {"stopped": EMER_MMSN in (got.get("seen") or []),
                                 "held": abs((got.get("held") or 0) - EMER_MMSN) <= 3000,
                                 "row A": bool(re.search(r"14[.,]30+\s*A\b", t)),
                                 "line": bool(re.search(r"\bA\b.*MMSN.*\(STOPPED\)", t)), "C LOG": bool(rows)}
                if not all(res["A stop"].values()):
                    raise Refused(f"{l}: A with {s}'s carrier on 14.300: {res['A stop']}")
                st.confirm(str(res["A stop"]))
            with o.step(f"{l}: F1 ends it: 'Scan all: Off', bscan 0, A's routine off") as st:
                ws._e_stop_scan(L)
                time.sleep(2.5)
                res["end"] = {"label": ws._fk(L)[0], "bscan": L.state.get("bscan"), "rout": _gs(L).get("s.rout")}
                if not re.search(r"SCAN ALL\W+OFF", res["end"]["label"], re.I) or res["end"]["bscan"] or \
                        res["end"]["rout"] not in (0, None):
                    raise Refused(f"{l}: F1 again: {res['end']}")
                st.confirm(str(res["end"]))
        return True, f"EMERGENCY's SCAN ALL on {l}: both walks, B's and A's stops, logged, ended by F1: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            ws._e_stop_scan(L)
            cb.e_back(L, h, g0.get("s.dsel"), g0.get("s.drow"))
            ws._c_back(o, l, L, before, said)
            bench.ensure(L, {"freq": EMER_MMSN, "mode": USB})
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== E: EMERGENCY's F5 LISTEN whole: each choice's audio on TCI, ALL both radios', the speaker the SDR's ========

def _levels(x):
    """(the 1 kHz tone's level, the 1.5-2.8 kHz band's level without it), dBFS, of TCI audio x (24 kHz)"""
    import numpy as np
    import tones
    if len(x) < 4800:
        return None, None
    _, tone = tones.peak(x, 1000, 60)
    X = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    fr = np.fft.rfftfreq(len(x), 1 / 24000)
    band = X[(fr > 1500) & (fr < 2800)]
    hiss = 10 * np.log10(band.mean() / (np.sum(np.hanning(len(x))) ** 2) + 1e-20) if len(band) else None
    return tone, hiss


def t_e_listen_all(o, s, l):
    """l (with an SDR) on E's EMERGENCY, B on a quiet FM channel (446.100, its squelch open: its hiss), a TCI audio
    client on l; inside s's over (0.1 W, 1 kHz in USB on 14.300: the X6200's receiver's tone) F5 LISTEN from AUTO:
    X6200 (heard 0: the tone, no hiss), the SDR by name (heard 1: the hiss, no tone), ALL (heard 2; without Bluetooth
    headphones the speaker plays the SDR alone, play 1, and TCI hears what the base sends the processor then: the SDR
    alone too, its hiss and none of the X6200's tone; both together are only on headphones), AUTO again (heard as
    before the round). E, B and the squelch put back"""
    import suite_cover_b as cb
    from tones import TciRx
    S, L = o.r[s], o.r[l]
    res = {}
    if L.state.get("sdr") != 1:
        return False, f"{l}: no SDR on its HOST port (sdr 0)", res
    g0 = _gs(L)
    bhz0, sql0 = _i(L, "bhz"), oa.cfg(L, "rtl_sql")
    rx = None
    try:
        with o.step(f"{l}: B on 446.100 with its squelch open, E's EMERGENCY, LISTEN AUTO; both 14.300 USB") as st:
            o.changing += 1
            try:
                bench.open_page(S, "A")
                bench.open_page(L, "B")
                L.send("set bch 446100000")
                L.wait("B on 446.100", lambda: _i(L, "bhz") == 446100000, 8)
                bench.cfg_set(L, "rtl_sql", 0)
                ws._e_open(L)
                for _ in range(4):
                    if ws._fk(L)[4].upper().endswith("AUTO"):
                        break
                    bench.tap(L, "F5")
                    time.sleep(0.8)
                o.both({"freq": EMER_MMSN, "mode": USB})
            finally:
                o.changing -= 1
            h_before = L.state.get("heard")
            rx = TciRx(L.host)
            time.sleep(1.0)
            st.confirm(f"heard {h_before}, F5 {ws._fk(L)[4]!r}")
        got = {}

        def body(watch):
            th = threading.Thread(target=lambda: bench.tci_send(S, [[1000, 14.0]], max_s=15.0, watch=watch))
            th.start()
            try:
                L.wait(f"{s} on the air", lambda: S.tx or bool(watch.why), 6)
                time.sleep(0.8)
                for _ in range(3):
                    L.take_control()
                    bench.tap(L, "F5")
                    time.sleep(1.2)
                    t0 = time.time()
                    time.sleep(2.4)
                    x, _ = rx.audio(t0, time.time())
                    lab = ws._fk(L)[4].split(":", 1)[-1].strip().upper()
                    got[lab] = {"heard": L.state.get("heard"), "play": _i(L, "play"), "levels": _levels(x)}
            finally:
                th.join(20)
        with o.step(f"{s}'s over: {l}'s F5 X6200, the SDR, ALL, each heard on TCI") as st:
            H.over(o, s, l, EMER_MMSN, USB, f"sentry3-e-listen-all {s}>{l}", body, pages=False)
            res["round"] = got
            x62 = next((v for k, v in got.items() if k.startswith("X6")), None)
            sdr = next((v for k, v in got.items() if re.match(r"RTL|HACK|BLADE", k)), None)
            al = got.get("ALL")
            bad = []
            if not (x62 and sdr and al):
                bad.append(f"the round's choices {list(got)} (X6200, the SDR, ALL wanted)")
            else:
                (tx, hx), (ts, hs), (ta, ha) = x62["levels"], sdr["levels"], al["levels"]
                if None in (tx, hx, ts, hs, ta, ha):
                    bad.append("no TCI audio for a choice")
                else:
                    if (x62["heard"], sdr["heard"], al["heard"]) != (HEARD_X6200, HEARD_SDR, HEARD_BOTH):
                        bad.append(f"heard {x62['heard']}, {sdr['heard']}, {al['heard']} (0, 1, 2 wanted)")
                    if tx - ts < 15:
                        bad.append(f"the tone {tx:.1f} dBFS on the X6200, {ts:.1f} on the SDR (15 dB apart wanted)")
                    if hs - hx < 6:
                        bad.append(f"the SDR's hiss {hs:.1f} dBFS, the X6200's {hx:.1f} (6 dB more wanted)")
                    # ALL on the speaker: the base in play mode sends the processor none of the X6200's receiver,
                    # so TCI hears the SDR alone (hear_how, rtl_spectrum.c's player); the mix is the headphones' only
                    if abs(ha - hs) > 6 or ta > ts + 6:
                        bad.append(f"ALL: the tone {ta:.1f} (SDR alone {ts:.1f}, X6200 {tx:.1f}), the hiss {ha:.1f} "
                                   f"(SDR {hs:.1f}): the SDR alone on TCI wanted")
                    if al["play"] != 1:
                        bad.append(f"ALL on the speaker: play {al['play']} (1: the SDR alone there)")
            if bad:
                raise Refused(f"{l}: LISTEN's choices: {bad}")
            st.confirm(str({k: v["levels"] for k, v in got.items()}))
        with o.step(f"{l}: F5 to AUTO: heard as before the round") as st:
            L.take_control()
            bench.tap(L, "F5")
            time.sleep(1.5)
            res["auto"] = {"label": ws._fk(L)[4], "heard": L.state.get("heard"), "before": h_before}
            if not res["auto"]["label"].upper().endswith("AUTO") or L.state.get("heard") != h_before:
                raise Refused(f"{l}: AUTO again: {res['auto']}")
            st.confirm(str(res["auto"]))
        return True, f"E's F5 LISTEN on {l}: each choice heard on TCI, ALL both, AUTO back: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if rx:
            rx.close()
        o.changing += 1
        try:
            for _ in range(4):
                if L.state.get("pg") != "E" or ws._fk(L)[4].upper().endswith("AUTO"):
                    break
                bench.tap(L, "F5")
                time.sleep(0.8)
            cb.e_back(L, L.host, g0.get("s.dsel"), g0.get("s.drow"))
            bench.open_page(L, "B")
            if sql0 not in (None, "") and oa.cfg(L, "rtl_sql") != sql0:
                bench.cfg_set(L, "rtl_sql", sql0)
            if bhz0:
                L.send(f"set bch {bhz0}")
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== B's squelch and RF gain with the HackRF's carrier (sentry-b-squelch-gain, but other SDRs' own ranges) ====

R820T = [0, 9, 14, 27, 37, 77, 87, 125, 144, 157, 166, 197, 207, 229, 254, 280, 297, 328, 338, 364, 372, 386, 402, 421,
         434, 439, 445, 480, 496]


def t_b_squelch_gain(o):
    """The X6200's B (its RTL-SDR fed by the HackRF on this computer: the owner's word) on 433.920 NFM, heard: VOL to
    its squelch and turned: rtl_sql 1 a click, 40 its top, 0 OFF; at 10 on the quiet channel SQUELCHED; the HackRF's
    carrier at minimum gain opens it (not SQUELCHED, rtl_over over 10) and its end shuts it within 1.5 s; VOL to RF
    GAIN, a click at a time: rtl_gain walks the R820T's steps (tenths: 0, 9, 14 ... 496), the picture's level moving;
    the GUI restarted (planned): rtl_gain as set and the SDR daemon opened with it (-g <tenths>). Squelch, gain, B's
    channel and LISTEN put back"""
    H.owner_gate("hackrf", "the HackRF's cable into the X6200's RTL-SDR (B's stick), 433.920 at minimum gain")
    import orch_gmrs as og
    n = H.B
    r = o.r[n]
    res = {}
    if r.state.get("sdr") != 1:
        return False, f"{n}: no SDR on its HOST port (sdr 0)", res
    sql0, gain0, heard0, bhz0 = oa.cfg(r, "rtl_sql"), oa.cfg(r, "rtl_gain"), r.state.get("heard"), _i(r, "bhz")
    others = {"rtl_vol": (lambda: oa.cfg(r, "rtl_vol"), lambda v: bench.cfg_set(r, "rtl_vol", v)),
              "rtl_gain": (lambda: oa.cfg(r, "rtl_gain"), lambda v: bench.cfg_set(r, "rtl_gain", v))}
    try:
        with o.step(f"{n}: B on 433.920, heard; VOL's squelch a click 1, to 40 at most, 0 OFF, then 10") as s:
            bench.open_page(r, "B")
            r.send("set bch 433920000")
            r.wait("B on 433.920 NFM", lambda: _i(r, "bhz") == 433920000 and r.state.get("bmode") == "NFM", 8)
            ws._heard(r, HEARD_SDR)
            bench.cfg_set(r, "rtl_sql", 0)
            one = ws._vol_turn(r, 1, lambda: oa.cfg(r, "rtl_sql"), others)
            r.send("knob vol 50")
            time.sleep(1.2)
            top = oa.cfg(r, "rtl_sql")
            r.send("knob vol -50")
            time.sleep(1.2)
            off = oa.cfg(r, "rtl_sql")
            _, t_off = ws._read(o, r, f"{n} b sql off")
            bench.cfg_set(r, "rtl_sql", 10)         # VOL's function may have gone back to the volume (5 s) by now
            time.sleep(1.5)
            ten = oa.cfg(r, "rtl_sql")
            time.sleep(1.0)
            _, t = ws._read(o, r, f"{n} b squelched")
            res["squelch"] = {"a click": one, "top": top, "off": off, "ten": ten, "SQUELCHED": "SQUELCHED" in t,
                              "OFF said": bool(re.search(r"SQUELCH\W+OFF|\bOFF\b", t_off))}
            if one != ("0", "1") or str(top) != "40" or str(off) != "0" or str(ten) != "10" or "SQUELCHED" not in t:
                raise Refused(f"{n}: B's squelch: {res['squelch']}")
            s.confirm(str(res["squelch"]))
        with o.step(f"{n}: the HackRF's carrier opens the squelch; its end shuts it within 1.5 s") as s:
            with ws._hackrf_send(o, "sentry3-b-squelch-gain: B's squelch", 433920000, 8) as hk:
                time.sleep(3.0)
                over = ws._num(oa.cfg(r, "rtl_over"), 0.0)
                _, t1 = ws._read(o, r, f"{n} b open")
                hk.done()
            t_end = time.time()
            shut = ws._until(lambda: ws._num(oa.cfg(r, "rtl_over"), 99.0) < 5, 4, 0.2)
            dt = time.time() - t_end
            _, t2 = ws._read(o, r, f"{n} b shut")
            res["carrier"] = {"over": over, "open": "SQUELCHED" not in t1, "shut after s": round(dt, 1),
                              "SQUELCHED again": "SQUELCHED" in t2}
            if over < 10 or "SQUELCHED" in t1 or not shut or dt > 1.5 + 0.8 or "SQUELCHED" not in t2:
                raise Refused(f"{n}: B's squelch with the carrier: {res['carrier']}")
            s.confirm(str(res["carrier"]))
        with o.step(f"{n}: VOL's RF GAIN a click at a time: the R820T's steps, the picture moving") as s:
            bench.cfg_set(r, "rtl_sql", 0)
            bench.cfg_set(r, "rtl_gain", 280)
            p0 = oa.shot(o, r, f"{n} b gain 28.0")
            ws._vol_turn(r, 1, lambda: oa.cfg(r, "rtl_gain"),
                         {"rtl_vol": others["rtl_vol"],
                          "rtl_sql": (lambda: oa.cfg(r, "rtl_sql"), lambda v: bench.cfg_set(r, "rtl_sql", v))})
            seen = [int(oa.cfg(r, "rtl_gain"))]
            for d in (1, 1, -1, -1, -1, -1, -1, -1, -1, -1):
                r.send(f"knob vol {d}")
                time.sleep(0.9)
                seen.append(int(oa.cfg(r, "rtl_gain")))
            time.sleep(2.5)
            p1 = oa.shot(o, r, f"{n} b gain low")
            lv = (round(ws._picture_level(p0), 1), round(ws._picture_level(p1), 1)) if p0 and p1 else None
            steps = [(a, b) for a, b in zip(seen, seen[1:])]
            off_list = [g for g in seen if g not in R820T]
            not_one = [(a, b) for a, b in steps if abs(R820T.index(b) - R820T.index(a)) != 1] if not off_list else []
            res["gain"] = {"seen": seen, "level": lv}
            if off_list or not_one or (lv and abs(lv[1] - lv[0]) < 1.0):
                raise Refused(f"{n}: B's RF gain: {res['gain']} (the R820T's steps one a click, the picture moving)")
            s.confirm(str(res["gain"]))
        with o.step(f"{n}: the GUI restarted: rtl_gain kept, the daemon opened the stick with it") as s:
            g1 = oa.cfg(r, "rtl_gain")
            ws._restart(o, n, "sentry3-b-squelch-gain: B's gain kept and applied from the stick's open")
            bench.open_page(r, "B")
            time.sleep(3.0)
            pid, args = og._daemon_args(r.host)
            g_arg = args[args.index("-g") + 1] if "-g" in args[:-1] else None
            res["restart"] = {"rtl_gain": (g1, oa.cfg(r, "rtl_gain")), "-g": g_arg}
            if oa.cfg(r, "rtl_gain") != g1 or str(g_arg) != str(g1):
                raise Refused(f"{n}: over the restart {res['restart']}")
            s.confirm(str(res["restart"]))
        return True, f"B's squelch and RF gain with the HackRF's carrier: {res}", res
    except (Refused, OSError, subprocess.SubprocessError, ValueError) as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            if r.state.get("pg") != "B":
                bench.open_page(r, "B")
            for k, v in (("rtl_sql", sql0), ("rtl_gain", gain0)):
                if v not in (None, "") and oa.cfg(r, k) != v:
                    bench.cfg_set(r, k, v)
            if bhz0:
                r.send(f"set bch {bhz0}")
            if heard0 in (0, 1, 2, 3):
                r.send(f"set heard {heard0}")
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== G on an SDR channel, whole: the HackRF's FM there, B's volume and squelch, the arrows, kept, given back ====

G70 = [446000000, 446500000, 445950000, 446050000, 446100000]       # 70 CM FM: CALL, S2..S5 (w_sdr_plan)


def t_g_sdr_rx_hackrf(o):
    """The X6200's G on 70 CM FM's CALL (446.000) through its RTL-SDR, the HackRF on this computer cabled into it (the
    owner's word): quiet first (QUIET, rtl_over low); B's squelch 10: no sound (muted or SQUELCHED); the HackRF's FM
    with a 1 kHz tone at minimum gain: SIGNAL, rtl_over over 10, the SNR meter up, VOICEPRINT from the SDR (its tag),
    heard (heard 1); B's volume moves G's (rtl_vol, the VOL line); the VFO a click 5 kHz (446.005); F2/F1 the group's
    channels round (446.500, back); the GUI restarted (planned): G back on its SDR channel; page A: the X6200 heard. G
    on the radio's own channel and B's settings put back"""
    H.owner_gate("hackrf", "the HackRF's cable into the X6200's RTL-SDR, 446.000 MHz at minimum gain")
    n = H.B
    r = o.r[n]
    res = {}
    if r.state.get("sdr") != 1:
        return False, f"{n}: no SDR on its HOST port (sdr 0)", res
    sql0, vol0 = oa.cfg(r, "rtl_sql"), oa.cfg(r, "rtl_vol")
    g0 = {m: _gs(x) for m, x in o.r.items()}
    try:
        with o.step(f"{n}: G on 446.000 through the SDR: QUIET, heard 1; squelch 10") as s:
            oa.page_both(o, "A")
            for x in o.r.values():
                x.send(f"set wch {HOME} {USB}")
            oa.page_both(o, "G")
            ws._g_sdr(r, G70[0])
            time.sleep(2.0)
            q0 = ws._num(oa.cfg(r, "rtl_over"), 0.0)
            res["quiet"] = {"over": q0, "glamp": r.state.get("glamp"), "heard": r.state.get("heard"),
                            "play": r.state.get("play")}
            if q0 >= 8 or r.state.get("heard") != HEARD_SDR or r.state.get("glamp") not in ("QUIET", "SIGNAL"):
                raise Refused(f"{n}: G on 446.000 before the HackRF: {res['quiet']}")
            bench.cfg_set(r, "rtl_sql", 0)
            s.confirm(str(res["quiet"]))
        with o.step(f"{n}: the HackRF's FM tone: SIGNAL, over 10 dB, SNR, VOICEPRINT of the SDR; heard at B's "
                    f"squelch and volume (TCI)") as s:
            from tones import TciRx
            p0 = oa.shot(o, r, f"{n} g quiet")
            rx = TciRx(r.host)
            lv = {}
            try:
                with ws._hackrf_send(o, "sentry3-g-sdr-rx-hackrf", G70[0], 16, fm_tone_hz=1000) as hk:
                    time.sleep(3.0)
                    q1 = ws._num(oa.cfg(r, "rtl_over"), 0.0)
                    lamp = r.state.get("glamp")
                    p1, t = _portrait_text(o, r, f"{n} g signal")
                    t0 = time.time()
                    time.sleep(2.0)
                    lv["open"] = _levels(rx.audio(t0, time.time())[0])[0]
                    bench.cfg_set(r, "rtl_sql", 40)         # B's squelch: over what the HackRF's tone stands
                    time.sleep(1.5)
                    t0 = time.time()
                    time.sleep(2.0)
                    lv["sql 40"] = _levels(rx.audio(t0, time.time())[0])[0]
                    bench.cfg_set(r, "rtl_sql", 0)
                    v = int(ws._num(vol0, 20))
                    bench.cfg_set(r, "rtl_vol", max(0, v - 10))   # B's volume ten lower
                    time.sleep(1.5)
                    t0 = time.time()
                    time.sleep(2.0)
                    lv["vol -10"] = _levels(rx.audio(t0, time.time())[0])[0]
                    bench.cfg_set(r, "rtl_vol", vol0)
                    hk.done()
            finally:
                rx.close()
            moved = ws._diff(p0, p1, (0, 0, 800, 480), 30) if p0 and p1 else 0
            res["signal"] = {"over": q1, "glamp": lamp, "snr": bool(re.search(r"SNR", t)),
                             "voiceprint": bool(re.search(r"VOICEPRINT\s+(RTL|HACK|BLADE)", t)), "moved": round(moved, 3),
                             "tci tone dBFS": lv}
            bad = []
            if q1 < 10 or lamp != "SIGNAL" or moved < 0.01 or not res["signal"]["voiceprint"]:
                bad.append("the signal not shown")
            if None in lv.values() or lv["open"] < -50:
                bad.append("the tone not heard on TCI")
            elif q1 < 38 and lv["sql 40"] > lv["open"] - 20:
                bad.append("B's squelch at 40 left it heard")
            elif lv["vol -10"] > lv["open"] - 3:
                bad.append("B's volume ten lower left it as loud")
            if bad:
                raise Refused(f"{n}: G with the HackRF's tone: {bad}: {res['signal']}")
            s.confirm(str(res["signal"]))
        with o.step(f"{n}: the VFO a click 5 kHz; F2/F1 the group's channels round") as s:
            r.take_control()
            r.send("knob main 1")
            r.wait("446.005", lambda: _i(r, "ghz") == G70[0] + 5000, 4)
            ws._g_sdr(r, G70[0])
            bench.tap(r, "F2")
            r.wait("S2 446.500", lambda: _i(r, "ghz") == G70[1], 4)
            bench.tap(r, "F1")
            r.wait("CALL 446.000", lambda: _i(r, "ghz") == G70[0], 4)
            bench.tap(r, "F1")
            r.wait("S5 446.100 (round)", lambda: _i(r, "ghz") == G70[4], 4)
            ws._g_sdr(r, G70[0])
            res["steps"] = "446.005, 446.500, 446.000, 446.100"
            s.confirm(res["steps"])
        with o.step(f"{n}: the GUI restarted: G on its SDR channel again; page A: the X6200 heard") as s:
            ws._restart(o, n, "sentry3-g-sdr-rx-hackrf: G's SDR channel kept over a restart")
            bench.open_page(r, "G")
            ws._until(lambda: _i(r, "ghz") == G70[0], 25, 0.5)
            res["restart"] = _i(r, "ghz")
            bench.open_page(r, "A")
            r.wait("heard 0", lambda: r.state.get("heard") == HEARD_X6200, 6)
            if res["restart"] != G70[0]:
                raise Refused(f"{n}: after the restart G's SDR channel is {res['restart']}")
            s.confirm(f"ghz {res['restart']}, heard 0 on A")
        return True, f"G on the SDR's channel with the HackRF's signal, its keys, kept, given back: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            bench.open_page(r, "G")
            if r.state.get("ghz"):
                r.send("set gsdr 0")
                ws._until(lambda: not r.state.get("ghz"), 8)
            for k, v in (("rtl_sql", sql0), ("rtl_vol", vol0)):
                if v not in (None, "") and oa.cfg(r, k) != v:
                    bench.cfg_set(r, k, v)
        finally:
            o.changing -= 1
        _wch_back(o, g0)
        oa.home_both(o)


# ======== G's SDR transmitter into the daemon's test device: the band-pass, pre-emphasis, clip, client gone, 3 min ===

TX_DRIVE = r'''
import math, socket, struct, sys, time
name, mode = sys.argv[1], sys.argv[2]
s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
s.connect('\0' + name)
s.settimeout(0.2)
t0 = time.time()
def read(secs):
    end = time.time() + secs
    while time.time() < end:
        try:
            m = s.recv(70000)
        except socket.timeout:
            continue
        if m.startswith(b'RTX'):
            print('%.2f %s' % (time.time() - t0, m.decode()), flush=True)
def packets(hz, amp):
    ph, out = 0.0, []
    for _ in range(20):
        v = []
        for i in range(2205):
            v.append(int(amp * math.sin(ph)))
            ph += 2 * math.pi * hz / 44100
        out.append(b'TAUD' + struct.pack('<I', 2205) + struct.pack('<2205h', *v))
    return out
def send(pk, secs):
    start, sent = time.time(), 0
    while sent < secs * 44100:
        s.send(pk[(sent // 2205) % len(pk)])
        sent += 2205
        ahead = sent / 44100 - (time.time() - start)
        if ahead > 0.1:
            read(ahead - 0.05)
# every tone made before the key: made between the segments (0.4 s each in Python on the radio) they left gaps of
# carrier alone, the transmission 7.8 s for 5.3 s of audio and the judge's 1 s windows off the tones (12-04)
segs = [(hz, amp, packets(hz, amp)) for hz, amp in ((100, 3000), (1000, 3000), (2000, 3000), (5000, 3000),
                                                    (2500, 32000))] if mode == 'shape' else []
pk = packets(1000, 3000)
read(1.0)
s.send(b't 146520000 10 0\n')
read(0.3)
if mode == 'shape':
    for hz, amp, tone in segs:
        print('seg %.2f %d %d' % (time.time() - t0, hz, amp), flush=True)
        send(tone, 1.0)
    print('gone %.2f' % (time.time() - t0), flush=True)
    s.close()
else:
    send(pk, 190)
    s.send(b't 0\n')
    read(1.0)
print('done', flush=True)
'''
TX_RATE = 2116800


TX_SEGS = ((100, 3000), (1000, 3000), (2000, 3000), (5000, 3000), (2500, 32000))     # the drive's, 1 s each


def _tx_shape(path):
    """The test device's file: {"<Hz> Hz": the deviation's level at each -21 dBFS tone (Hz)}, the full-scale 2.5 kHz's
    peak deviation (the leveller takes every tone to half scale; the pre-emphasis lifts 2.5 kHz past the clipper), the
    highest peak of all, the carrier's length (s)"""
    import numpy as np
    raw = np.fromfile(path, dtype=np.int8).astype(np.float32)
    iq = raw[0::2] + 1j * raw[1::2]
    mag = np.abs(iq)
    top = np.percentile(mag, 99)
    on = np.nonzero(mag > top * 0.5)[0]
    if not len(on):
        return None
    carrier_s = (on[-1] - on[0]) / TX_RATE
    d = np.angle(iq[1:] * np.conj(iq[:-1])) * TX_RATE / (2 * np.pi)
    d = d[on[0]:on[-1]]
    f = d[: len(d) // 48 * 48].reshape(-1, 48).mean(axis=1)        # 44.1 kHz
    out, fs, peaks = {}, 44100, []
    # 0.3 s of silence after the start, then five 1 s segments
    for k, (hz, amp) in enumerate(TX_SEGS):
        a, b = int(fs * (0.3 + k + 0.2)), int(fs * (0.3 + k + 0.8))
        seg = f[a:b]
        if len(seg) < 4096:
            continue
        sp = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) / (np.sum(np.hanning(len(seg))) / 2)
        fr = np.fft.rfftfreq(len(seg), 1 / fs)
        sel = (fr > hz - 30) & (fr < hz + 30)
        peaks.append(float(np.percentile(np.abs(seg), 99.9)))
        if amp > 10000:
            out["clip peak"] = round(peaks[-1])
        else:
            out[f"{hz} Hz"] = round(float(sp[sel].max()) if sel.any() else 0.0)
    out["highest peak"] = round(max(peaks)) if peaks else None
    out["carrier s"] = round(float(carrier_s), 2)
    return out


def t_g_sdr_tx_shape(o):
    """On the X6200, nothing on the air: SDR daemons of the test's own with the test device (x6x00-rtlspec -F -S
    rtlspec-test -T FILE) beside the GUI's, driven as G's PTT drives them (the GUI's microphone audio): 1 s each of
    100 Hz, 1 kHz, 2 kHz and 5 kHz at -21 dBFS and 2.5 kHz at full scale, then the client gone with no 't 0': the
    300 Hz edge (100 Hz far under 1 kHz), the pre-emphasis (2 kHz over 1 kHz), the 3 kHz edge (5 kHz under 1 kHz), the
    clip (2.5 kHz lifted past it: its peak deviation 3-5 kHz, none ever 5), the transmission ended with its client (the
    carrier no longer than
    the audio and 0.8 s); then one of 190 s into /dev/null: ended at 3 minutes (RTX END ... TIMEOUT). The daemons and
    their files gone after. (The GUI's 'TX: NO MIC AUDIO' and the air: the owner's)"""
    n = H.B
    r = o.r[n]
    res = {}
    daemon = ws.DAEMON
    try:
        with o.step(f"{n}: the test daemon into a file, the shaped tones, then its client gone") as s:
            local_py = os.path.join(o.st.run_dir or bench.STATE, "tx_shape_drive.py")
            with open(local_py, "w") as f:
                f.write(TX_DRIVE)
            ws._upload(o, r, local_py, "/tmp/bench_tx_shape.py", 60)
            oa.ssh(r, f"rm -f /tmp/bench_txs.iq; {daemon} -F -S rtlspec-test -T /tmp/bench_txs.iq < /dev/null "
                      f"> /dev/null 2> /tmp/bench_txs.log & echo $! > /tmp/bench_txs.pid; sleep 2; true")
            out = oa.ssh(r, "python3 /tmp/bench_tx_shape.py rtlspec-test shape 2>&1; sleep 2; "
                            "a=$(wc -c < /tmp/bench_txs.iq); sleep 1; b=$(wc -c < /tmp/bench_txs.iq); "
                            "echo size $a $b; true", 90)
            sizes = re.search(r"size (\d+) (\d+)", out)
            res["drive"] = [x for x in out.splitlines() if x.startswith(("seg", "gone", "size")) or "RTX" in x][:12]
            if not sizes or sizes.group(1) != sizes.group(2):
                raise Refused(f"{n}: the file still grew after its client went: {res['drive']}")
            local = os.path.join(o.st.run_dir or bench.STATE, "g_sdr_tx_shape.iq")
            subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", f"root@{r.host}:/tmp/bench_txs.iq", local],
                           check=True, timeout=180)
            sh = _tx_shape(local)
            res["shape"] = sh
            if not sh:
                raise Refused(f"{n}: no transmission in the test device's file")
            lo, k1, k2, hi = sh.get("100 Hz", 0), sh.get("1000 Hz", 0), sh.get("2000 Hz", 0), sh.get("5000 Hz", 0)
            bad = []
            if not k1:
                bad.append("no 1 kHz")
            else:
                if lo > 0.3 * k1:
                    bad.append(f"100 Hz {lo:.0f} Hz of deviation against 1 kHz's {k1:.0f} (the 300 Hz edge)")
                if k2 < 1.4 * k1:
                    bad.append(f"2 kHz {k2:.0f} against 1 kHz's {k1:.0f} (pre-emphasis: 6 dB an octave)")
                if hi > k1:
                    bad.append(f"5 kHz {hi:.0f} against 1 kHz's {k1:.0f} (the 3 kHz edge)")
            cp = sh.get("clip peak") or 0
            if not 3000 <= cp < 5000:
                bad.append(f"the full-scale 2.5 kHz's peak deviation {cp:.0f} Hz (clipped to 4 kHz: 3-5 kHz)")
            if (sh.get("highest peak") or 0) >= 5000:
                bad.append(f"a peak deviation of {sh['highest peak']} Hz (under 5 kHz always)")
            if sh["carrier s"] > 5.3 + 0.8:
                bad.append(f"the carrier {sh['carrier s']} s for 5.3 s of audio (its client gone: ended at once)")
            if bad:
                raise Refused(f"{n}: the SDR's FM: {bad}")
            s.confirm(str(sh))
        with o.step(f"{n}: 190 s of voice into /dev/null: ended at 3 minutes (TIMEOUT)") as s:
            oa.ssh(r, "kill $(cat /tmp/bench_txs.pid) 2>/dev/null; rm -f /tmp/bench_txs.iq; sleep 1; "
                      f"{daemon} -F -S rtlspec-test -T /dev/null < /dev/null > /dev/null 2> /tmp/bench_txs.log & "
                      "echo $! > /tmp/bench_txs.pid; sleep 2; true")
            out = oa.ssh(r, "python3 /tmp/bench_tx_shape.py rtlspec-test long 2>&1; true", 260)
            on = re.search(r"^([\d.]+) RTX ON", out, re.M)
            end = re.search(r"^([\d.]+) RTX END\b.*TIMEOUT", out, re.M)
            res["timeout"] = [x for x in out.splitlines() if "RTX" in x][:6]
            if not on or not end or not 178 <= float(end.group(1)) - float(on.group(1)) <= 183:
                raise Refused(f"{n}: the 3 minute limit: {res['timeout']}")
            s.confirm(f"ended {float(end.group(1)) - float(on.group(1)):.1f} s after it began")
        return True, f"the SDR transmitter's shaping, its end with its client and at 3 minutes: {res}", res
    except (Refused, subprocess.SubprocessError, OSError) as e:
        return _err(e, res)
    finally:
        oa.ssh(r, "kill $(cat /tmp/bench_txs.pid) 2>/dev/null; rm -f /tmp/bench_txs.iq /tmp/bench_txs.pid "
                  "/tmp/bench_tx_shape.py /tmp/bench_txs.log; true")


# ======== The lists' scroll bars, whole: each list's thumb (share and place), a press and a drag on them ========

def _thumb(p, key):
    """The thumb of a list's bar in picture p: (its top, its length) in px, None when no lit run (the bar hidden)"""
    from PIL import Image
    x, y0, y1 = SBARS[key]
    im = Image.open(p).convert("L")
    lit = [im.getpixel((x, y)) > 110 for y in range(y0 - 2, y1 + 3)]
    best, run = (None, 0), None
    for i, v in enumerate(lit + [False]):
        if v and run is None:
            run = i
        elif not v and run is not None:
            if i - run > best[1]:
                best = (y0 - 2 + run, i - run)
            run = None
    return best if best[0] is not None and best[1] >= 6 else None


def _thumb_judge(key, total, top, bottom):
    """The thumb as the list holds it: its length the share shown (a quarter either way), at the top for the first
    item and at the bottom for the last; hidden when all fit"""
    x, y0, y1 = SBARS[key]
    h = y1 - y0
    if total <= SHOWN[key]:
        return top is None and bottom is None, "hidden (all fit)"
    if not top or not bottom:
        return False, f"no thumb ({top}, {bottom})"
    want = max(10, h * SHOWN[key] / total)
    ok = abs(top[1] - want) <= max(6, want / 4) and abs(top[0] - y0) <= 6 and abs(bottom[0] + bottom[1] - y1) <= 6
    return ok, f"length {top[1]} (share {want:.0f}), top at {top[0]} (bar {y0}), bottom end {bottom[0] + bottom[1]} " \
               f"(bar {y1})"


def t_scroll_bars(o):
    """The X6200 with the Rii X1's touchpad (Bluetooth, the owner's word) and someone at it, Mouse on: the thumbs of
    D's bands, C LOG, E's TYPE list and EMERGENCY's rows and AIRSPACE's list as long as the share shown and at the top
    for the first item, at the bottom for the last (hidden where all fit); then a click low on D's bar chooses a band
    near the end, a drag of its thumb to the top one near the start, a click low on E's TYPE bar a type near the end, on
    EMERGENCY's rows' bar a row near the end. Each step asked on the banner, waited for in gui_state. The choices put
    back"""
    import suite_cover_b as cb
    H.owner_gate("bt", "the Rii X1 keyboard's touchpad paired with the X6200, Mouse on")
    H.owner_gate("hands", "someone at the X6200 to click and drag the lists' scroll bars as the banner asks")
    n = H.B
    r = o.r[n]
    h = r.host
    res = {}
    g0 = _gs(r)
    try:
        with o.step(f"{n}: the thumbs of D, E's TYPE and rows, C and AIRSPACE: share and place") as s:
            def two(key, page, pick_first, pick_last, total):
                bench.open_page(r, page) if page != "E" else ws._e_open(r)
                pick_first()
                time.sleep(0.8)
                a = _thumb(oa.shot(o, r, f"{n} {key} bar first"), key)
                pick_last()
                time.sleep(0.8)
                b = _thumb(oa.shot(o, r, f"{n} {key} bar last"), key)
                return _thumb_judge(key, total, a, b)
            out = res["thumbs"] = {}
            out["D"] = two("D", "D", lambda: cb.pick(r, h, "s.bsel", 0, cb.BANDS_N),
                           lambda: cb.pick(r, h, "s.bsel", cb.BANDS_N - 1, cb.BANDS_N), cb.BANDS_N)
            out["EROW"] = two("EROW", "E", lambda: cb.pick(r, h, "s.drow", 0, cb.EMER_N),
                              lambda: cb.pick(r, h, "s.drow", cb.EMER_N - 1, cb.EMER_N), cb.EMER_N)
            out["ETYPE"] = two("ETYPE", "E", lambda: cb.etype(r, h, 0), lambda: cb.etype(r, h, cb.DEC_N - 1),
                               cb.DEC_N)
            cb.etype(r, h, 0)
            nlog = len(cb.log_rows(h))
            out["C"] = two("C", "C", lambda: cb.pick(r, h, "s.gsel", 0, max(1, nlog)),
                           lambda: cb.pick(r, h, "s.gsel", max(0, nlog - 1), max(1, nlog)), nlog) if nlog > 1 else \
                (True, f"C LOG has {nlog} entries: no bar")
            r.send("open sentry H")
            r.wait("AIRSPACE", lambda: oa.win(r) == "Airspace", 10)
            time.sleep(3.0)
            c = ws._airspace_counts(o, r, f"{n} air counts") or (0, 0)
            r.send("knob mfk -40")
            time.sleep(1.0)
            a = _thumb(oa.shot(o, r, f"{n} AIR bar first"), "AIR")
            r.send("knob mfk 80")
            time.sleep(1.0)
            b = _thumb(oa.shot(o, r, f"{n} AIR bar last"), "AIR")
            if sum(c) > SHOWN["AIR"]:           # its choice goes round: the thumb's length judged, not its place
                want = max(10, (SBARS["AIR"][2] - SBARS["AIR"][1]) * SHOWN["AIR"] / sum(c))
                out["AIR"] = (bool(a) and abs(a[1] - want) <= max(6, want / 4), f"{sum(c)} aircraft: length "
                              f"{a and a[1]} (share {want:.0f})")
            else:
                out["AIR"] = ((a is None and b is None), f"{sum(c)} aircraft: hidden")
            bench.close_apps(r, keep_dial=False)
            bad = {k: v[1] for k, v in out.items() if not v[0]}
            if bad:
                raise Refused(f"{n}: the thumbs: {bad}")
            s.confirm(str(out))
        with oa.cfg_kept(r, {"mouse": 1}), bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                                        "sentry3-scroll-bars: the owner's clicks on the X6200's lists"):
            with o.step(f"{n}: the mouse on D's bar: a click low, a drag to the top") as s:
                bench.open_page(r, "D")
                cb.pick(r, h, "s.bsel", 0, cb.BANDS_N)
                ws._ask(o, r, "click the bottom of the thin bar at the right of d's list",
                        _slow(lambda: (_gs(r).get("s.bsel") or 0) >= cb.BANDS_N - 8, 2.0), 180, "D's band near the end")
                ws._ask(o, r, "drag the bright part of that bar up to its top",
                        _slow(lambda: (lambda v: 99 if v is None else v)(_gs(r).get("s.bsel")) <= 7, 2.0), 180, "D's band near the start")
                res["D"] = _gs(r).get("s.bsel")
                s.confirm(f"s.bsel {res['D']}")
            with o.step(f"{n}: the mouse on E's TYPE bar and EMERGENCY's rows' bar: a click low each") as s:
                ws._e_open(r)
                ws._ask(o, r, "click the bottom of the thin bar right of e's type list",
                        _slow(lambda: (_gs(r).get("s.dsel") or 0) >= cb.DEC_N - 6, 2.0), 180, "E's type near the end")
                cb.etype(r, h, 0)
                cb.pick(r, h, "s.drow", 0, cb.EMER_N)
                ws._ask(o, r, "click the bottom of the thin bar at the right of e's rows",
                        _slow(lambda: (_gs(r).get("s.drow") or 0) >= cb.EMER_N - 10, 2.0), 180, "E's row near the end")
                res["E"] = (_gs(r).get("s.dsel"), _gs(r).get("s.drow"))
                s.confirm(str(res["E"]))
        return True, f"the lists' scroll bars: thumbs, a click and a drag: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        cb.e_back(r, h, g0.get("s.dsel"), g0.get("s.drow"))
        cb.d_back(r, h, g0.get("s.bsel"))
        if g0.get("s.gsel") is not None:
            try:
                bench.open_page(r, "C")
                cb.pick(r, h, "s.gsel", g0["s.gsel"], max(1, len(cb.log_rows(h))))
            except Refused:
                pass
        oa.home_both(o)


# ======== A tap or a click picks the option, the row, the signal (the mouse and a finger, whole) ========

def t_touch_mouse(o, s, l):
    """l (the X6200: the Rii X1's touchpad, the owner's word, someone at it), Mouse on: F SYSTEM, a click on GPS's row
    chooses it, a finger's tap on TRIBAL KNOWLEDGE's chooses that; E, a click on FT8 in the TYPE list, then on its 14.074
    row; D, a click on 20 M; C, a click on another row plays it (C's choice moves, its row marked '>'); B, a click away
    from its bracket takes that channel; A, inside s's over (0.1 W, 1 kHz in USB on 14.200), two clicks on the carrier
    lock and hold A there (alock near 14.201, aheld 1). Each asked on the banner and waited for in the radio's state.
    The choices, B's channel and C LOG put back, A let go"""
    import suite_cover_b as cb
    H.owner_gate("bt", "the Rii X1 keyboard's touchpad paired with the X6200, Mouse on")
    H.owner_gate("hands", "someone at the X6200 to click and tap as the banner asks")
    S, L = o.r[s], o.r[l]
    h = L.host
    res, said = {}, []
    g0 = _gs(L)
    before = ws._c_kept(L)
    bhz0 = _i(L, "bhz")
    try:
        with oa.cfg_kept(L, {"mouse": 1}), \
                bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                            f"sentry3-touch-mouse: the owner's clicks on {l}'s lists (a second click opens a row)"):
            with o.step(f"{l}: F SYSTEM: a click on GPS's row, a finger's tap on TRIBAL KNOWLEDGE's") as st:
                bench.open_page(L, "F")
                cb.pick(L, h, "s.sys", cb.SYS["SETTINGS"], cb.SYS_N)
                ws._ask(o, L, "click the gps row in f system's list once", _slow(
                    lambda: _gs(L).get("s.sys") == cb.SYS["GPS"], 2.0), 180, "F's GPS chosen")
                ws._ask(o, L, "tap the tribal knowledge row with a finger once", _slow(
                    lambda: _gs(L).get("s.sys") == cb.SYS["TRIBAL"], 2.0), 180, "F's TRIBAL KNOWLEDGE chosen")
                res["F"] = _gs(L).get("s.sys")
                st.confirm(f"s.sys {res['F']}")
            with o.step(f"{l}: E: a click on FT8 in the TYPE list, then on its 14.074 row") as st:
                ws._e_open(L)
                ws._ask(o, L, "click ft8 in e's type list", _slow(lambda: _gs(L).get("s.dsel") == 1, 2.0), 180,
                        "E's FT8 chosen")
                ws._ask(o, L, "click the 14.0740 row in e's list once", _slow(lambda: _gs(L).get("s.drow") == 5, 2.0),
                        180, "FT8's 14.074 row chosen")
                res["E"] = (_gs(L).get("s.dsel"), _gs(L).get("s.drow"))
                if oa.win(L).upper().startswith("FT"):
                    bench.close_apps(L, keep_dial=False)
                st.confirm(str(res["E"]))
            with o.step(f"{l}: D: a click on 20 M") as st:
                bench.open_page(L, "D")
                ws._ask(o, L, "click the 20 m row in d's list once", _slow(
                    lambda: _gs(L).get("s.bsel") == cb.B["20 M"], 2.0), 180, "D's 20 M chosen")
                res["D"] = _gs(L).get("s.bsel")
                st.confirm(f"s.bsel {res['D']}")
            with o.step(f"{l}: C: a click on another row plays it") as st:
                bench.open_page(L, "C")
                sel0 = _gs(L).get("s.gsel")
                ws._ask(o, L, "click a c log row other than the marked one", _slow(
                    lambda: _gs(L).get("s.gsel") != sel0, 2.0), 180, "C's choice moved")
                time.sleep(1.5)
                _, t = ws._read(o, L, f"{l} c clicked", (0, 76, 800, 360))
                res["C"] = {"gsel": (sel0, _gs(L).get("s.gsel")), "playing": ">" in t}
                if not res["C"]["playing"]:
                    raise Refused(f"{l}: the clicked C LOG row not marked playing: {res['C']}")
                st.confirm(str(res["C"]))
            if L.state.get("sdr") == 1:
                with o.step(f"{l}: B: a click away from its bracket takes that channel") as st:
                    bench.open_page(L, "B")
                    b0 = _i(L, "bhz")
                    ws._ask(o, L, "click a place in b's picture away from its bracket",
                            lambda: abs(_i(L, "bhz") - b0) >= 12500, 180, "B's channel moved")
                    res["B"] = (b0, _i(L, "bhz"))
                    st.confirm(str(res["B"]))
            with o.step(f"both on 14.200 USB, {l} on page A") as st:
                o.changing += 1
                try:
                    bench.open_page(L, "A")
                    bench.open_page(S, "A")
                    o.both({"freq": HOME, "mode": USB})
                finally:
                    o.changing -= 1
                st.confirm("ready")

            def body(watch):
                th = threading.Thread(target=lambda: bench.tci_send(S, [[1000, 13.0]], max_s=14.0, watch=watch))
                th.start()
                try:
                    ws._ask(o, L, "click the carrier in a's picture twice now",
                            lambda: _i(L, "aheld") == 1 and abs(_i(L, "alock") - (HOME + 1000)) <= 1500, 12,
                            "A held on the carrier")
                    res["A"] = {"alock": L.state.get("alock"), "aheld": L.state.get("aheld")}
                finally:
                    th.join(20)
            with bench.apart({"freq": bench.STEPPED}, f"sentry3-touch-mouse: {l}'s A locks where the mouse clicks"):
                H.over(o, s, l, HOME, USB, f"sentry3-touch-mouse {s}>{l}", body, pages=False)
        return True, f"taps and clicks pick F's row, E's type and row, D's band, C's row, B's channel, A's signal: " \
                     f"{res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            if bhz0:
                L.send(f"set bch {bhz0}")
            cb.e_back(L, h, g0.get("s.dsel"), g0.get("s.drow"))
            cb.d_back(L, h, g0.get("s.bsel"))
            cb.sys_back(L, h, g0.get("s.sys"))
            ws._c_back(o, l, L, before, said)
            bench.open_page(L, "A")
            L.take_control()
            L.send("knob main 1")                   # A let go by hand
            time.sleep(1.0)
            bench.ensure(L, {"freq": HOME, "mode": USB})
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== The Scanner: its sources, and Start / Pause / Resume / Skip, the knobs, a stop on a signal ========

def _src_to(r, word, before=None, presses=6):
    """The Scanner's Source pressed till the message box says 'Source: <word>, N to scan' (before() run before each
    press: the dial a Segment needs): N, or None when it never came"""
    names = ("Scanner",)
    for _ in range(presses):
        if before:
            before()
        t0 = time.time()
        oa.press_label(r, r"^Source$", names)
        try:
            said = oa.wait_msg(r, t0, r"^Source: ", 4)
        except Refused:
            continue
        m = re.match(r"Source: (.+?), (\d+) to scan", said)
        if m and m.group(1) == word:
            return int(m.group(2))
    return None


def _run_label(r):
    return ws._fk(r)[2]                 # F3: Start / Pause / Resume (dialog_scan.c labels_refresh)


def _scan_sample(o, r, secs):
    """The MFK's press (Start), secs of the dial's visits (freq, mode), its press again (Pause)"""
    import orch_cable as oc
    names = ("Scanner",)
    t0 = time.time()
    oa.press(r, "MFK", names, rest=0.2)
    r.wait("scanning", lambda: _run_label(r) == "Pause", 4)
    time.sleep(secs)
    oa.press(r, "MFK", names, rest=0.8)
    vis = [(f, m) for _, f, m in oc._visits(r, t0 + 0.2)]
    return vis


def _steps_ok(fs, step):
    """Consecutive visits a step up (a wrap at the list's end allowed once)"""
    d = [b - a for a, b in zip(fs, fs[1:])]
    return len(fs) >= 3 and sum(1 for x in d if x != step) <= 1


def _scan_sources_one(o, n, r):
    out = {}
    MODE = {"LSB": LSB, "USB": USB, "CW": CW, "AM": AM, "FM": NFM, "NFM": NFM, "LSB-D": LSB_D, "USB-D": USB_D}

    def dial(f, m):
        return lambda: bench.ensure(r, {"freq": f, "mode": m})
    # Channels: each visit one of the channel list's, in its mode
    chans = {int(c.get("frequency") or 0): MODE.get(str(c.get("mode") or "").upper(), -1) for c in oa._ch_list(r)}
    k = _src_to(r, "Channels")
    if chans and k:
        vis = _scan_sample(o, r, 6.0)
        wrong = [(f, m) for f, m in vis if f not in chans or (chans[f] >= 0 and chans[f] != m)]
        out["Channels"] = {"n": k, "visits": len(vis), "wrong": wrong[:4]}
        if wrong or len({f for f, _ in vis}) < min(2, k):
            raise Refused(f"{n}: Source Channels: {out['Channels']}")
    else:
        out["Channels"] = {"n": k, "list": len(chans)}
    # Airband: the X6200's alone, 118.000-136.975 in 25 kHz steps, AM
    k = _src_to(r, "Airband", presses=5)
    if "6100" in n:
        out["Airband"] = "not offered" if k is None else f"OFFERED ({k})"
        if k is not None:
            raise Refused(f"{n}: the X6100 offered the Airband ({k} to scan)")
    else:
        vis = _scan_sample(o, r, 6.0) if k else []
        fs = [f for f, _ in vis]
        out["Airband"] = {"n": k, "first": fs[:4], "modes": sorted({m for _, m in vis})}
        if k != AIR_N or not _steps_ok(fs, 25000) or any(not 118000000 <= f <= 136975000 or (f - 118000000) % 25000
                                                         for f in fs) or {m for _, m in vis} != {AM}:
            raise Refused(f"{n}: Source Airband: {out['Airband']}")
    # HF Air: USB, kHz, in the HF Air Band app's area
    k = _src_to(r, "HF Air")
    vis = _scan_sample(o, r, 6.0) if k else []
    out["HF Air"] = {"n": k, "first": [f for f, _ in vis][:4], "modes": sorted({m for _, m in vis})}
    if not k or len(vis) < 2 or any(f % 1000 or not 2800000 <= f <= 23000000 for f, _ in vis) or \
            {m for _, m in vis} != {USB}:
        raise Refused(f"{n}: Source HF Air: {out['HF Air']}")
    # CB: the CB app's plan (US 40) in channel order, one mode (the CB app's)
    k = _src_to(r, "CB")
    vis = _scan_sample(o, r, 6.0) if k else []
    idx = [CB_HZ.index(f) for f, _ in vis if f in CB_HZ]
    out["CB"] = {"n": k, "first": [f for f, _ in vis][:4], "modes": sorted({m for _, m in vis})}
    if k != 40 or len(idx) != len(vis) or len(idx) < 3 or \
            sum(1 for a, b in zip(idx, idx[1:]) if b != (a + 1) % 40) > 0 or len({m for _, m in vis}) != 1:
        raise Refused(f"{n}: Source CB: {out['CB']}")
    # Segment: the band plan's segment the dial is in, 3 kHz in SSB, 500 Hz in CW, 5 kHz in AM
    for f0, m0, step in ((HOME, USB, 3000), (14030000, CW, 500), (14300000, AM, 5000)):
        k = _src_to(r, "Segment", before=dial(f0, m0))
        vis = _scan_sample(o, r, 6.0) if k else []
        fs = [f for f, _ in vis]
        key = f"Segment {f0 / 1e6:.3f} mode {m0}"
        out[key] = {"n": k, "first": fs[:4], "modes": sorted({m for _, m in vis})}
        if not k or not _steps_ok(fs, step) or any(f % step or not 14000000 <= f < 14350000 for f in fs) or \
                {m for _, m in vis} != {m0}:
            raise Refused(f"{n}: Source {key}: {out[key]}")
        bench.ensure(r, {"freq": HOME, "mode": USB})
    r.send("close")
    r.wait("the Scanner closed", lambda: oa.win(r) != "Scanner", 6)
    return out


def t_scanner_sources(o):
    """The Scanner on both, each at its own pace (declared apart), receive only: each Source started (the MFK's
    press) and its visits sampled from the state: Channels each one of the channel list's in its mode; Airband (the
    X6200 only: 760, 118.000 upward by 25 kHz, AM; the X6100 never offers it); HF Air USB on kHz in HF; CB the 40 of
    US 40 in channel order, one mode; Segment of 20 m from 14.200 USB by 3 kHz, from 14.030 CW by 500 Hz, from 14.300
    AM by 5 kHz. Closed: the dial back. Both end on page A on 14.200 USB"""
    res = {}
    try:
        with o.step("both by hand on page A, 14.200 USB, the Scanner open") as s:
            oa.page_both(o, "A")
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB})
            oa.open_both(o, SCANNER, "Scanner", same=False)
            s.confirm("open")
        with o.step("each: every Source started and its visits judged") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "sentry3-scanner-sources: each radio's Scanner through its sources at its own pace"):
                res = oa.each(o, lambda n, r: _scan_sources_one(o, n, r), wait=300)
            s.confirm(str(res))
        return True, f"the Scanner's sources step through their lists: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def _scan_keys_one(o, n, r):
    """Start from the dial's channel, Pause, Resume, Skip from a pause, the main knob pauses, the MFK steps by hand;
    then reopened off the channels: Start from the top"""
    names = ("Scanner",)
    out = {}
    k = _src_to(r, "CB")
    if k != 40:
        raise Refused(f"{n}: Source CB said {k} to scan (40 wanted)")
    bench.ensure(r, {"freq": CB19, "mode": AM})
    t0 = time.time()
    oa.press(r, "MFK", names, rest=0.2)
    r.wait("scanning", lambda: _run_label(r) == "Pause", 4)
    time.sleep(2.5)
    import orch_cable as oc
    vis = [f for _, f, _ in oc._visits(r, t0)]
    out["start"] = vis[:4]
    if not vis or vis[0] != CB19 or (len(vis) > 1 and vis[1] != CB_HZ[CB_HZ.index(CB19) + 1]):
        raise Refused(f"{n}: Start on CB 19's dial went {vis[:4]} (27185000 then 27205000 wanted)")
    oa.press(r, "MFK", names, rest=1.0)                 # Pause
    r.wait("Resume on F3", lambda: _run_label(r) == "Resume", 4)
    fp = _fq(r)
    time.sleep(2.5)
    out["pause"] = (fp, _fq(r))
    if _fq(r) != fp:
        raise Refused(f"{n}: paused on {fp}, the dial went on to {_fq(r)}")
    oa.press(r, "MFK", names, rest=0.2)                 # Resume: the next one
    r.wait("Pause on F3 (scanning again)", lambda: _run_label(r) == "Pause", 4)
    r.wait("the next channel", lambda: _fq(r) != fp, 4)
    out["resume"] = (fp, _fq(r))
    oa.press(r, "MFK", names, rest=0.8)                 # Pause, then Skip: the next one, scanning
    r.wait("paused", lambda: _run_label(r) == "Resume", 4)
    fp = _fq(r)
    t_sk = time.time()
    oa.press_label(r, r"^Skip$", names)
    r.wait("Skip: the next channel", lambda: _fq(r) != fp, 4)
    # Skip goes on scanning, 250 ms a quiet channel: the first channel visited after the press is Skip's, the dial
    # read after the wait may be one on (27.325 -> 27.345 and 27.245 -> 27.275 read so, 12-06)
    fs = next((f for _, f, _ in oc._visits(r, t_sk) if f != fp), _fq(r))
    out["skip"] = (fp, fs, _run_label(r))
    if fs not in CB_HZ or CB_HZ.index(fs) != (CB_HZ.index(fp) + 1) % 40 or _run_label(r) != "Pause":
        raise Refused(f"{n}: Skip from a pause: {out['skip']} (the next channel, scanning wanted)")
    r.take_control()
    r.send("knob main 1")                               # a hand on the dial: paused where it is
    r.wait("paused by the knob", lambda: _run_label(r) == "Resume", 4)
    fk = _fq(r)
    time.sleep(2.5)
    out["knob"] = (fk, _fq(r))
    if _fq(r) != fk:
        raise Refused(f"{n}: the main knob: {out['knob']} (paused where it tuned)")
    oa.press(r, "MFK", names, rest=0.8)                 # Resume, then Pause on a channel for the MFK
    r.wait("paused on a channel", lambda: _fq(r) in CB_HZ, 4)
    oa.press(r, "MFK", names, rest=0.8)
    r.wait("paused", lambda: _run_label(r) == "Resume", 4)
    fc = _fq(r)
    oa.turn(r, "mfk", 1, names, rest=1.0)
    f1 = _fq(r)
    oa.turn(r, "mfk", -1, names, rest=1.0)
    f2 = _fq(r)
    out["mfk"] = (fc, f1, f2, _run_label(r))
    if fc not in CB_HZ or f1 != CB_HZ[(CB_HZ.index(fc) + 1) % 40] or f2 != fc or _run_label(r) != "Resume":
        raise Refused(f"{n}: the MFK while paused: {out['mfk']} (the next channel and back, still paused)")
    r.send("close")
    r.wait("the Scanner closed", lambda: oa.win(r) != "Scanner", 6)
    bench.ensure(r, {"freq": 27190000, "mode": AM})     # on no channel: Start from the top
    r.take_control()
    r.send(f"open {SCANNER}")
    r.wait("the Scanner", lambda: oa.win(r) == "Scanner", 8)
    time.sleep(1.0)
    bench.ensure(r, {"freq": 27190000, "mode": AM})
    t0 = time.time()
    oa.press(r, "MFK", names, rest=0.2)
    r.wait("scanning", lambda: _run_label(r) == "Pause", 4)
    time.sleep(1.0)
    vis = [f for _, f, _ in oc._visits(r, t0) if f != 27190000]     # the dial before the start left out
    out["top"] = vis[:3]
    oa.press(r, "MFK", names, rest=0.5)
    if not vis or vis[0] != CB_HZ[0]:
        raise Refused(f"{n}: Start off the channels went {vis[:3]} (CB 1 26965000 first wanted)")
    r.send("close")
    r.wait("the Scanner closed", lambda: oa.win(r) != "Scanner", 6)
    return out


def t_scanner_run(o, s, l):
    """l's Scanner, receive only first: Source CB, the dial on CB 19: Start (the MFK) from 19 then 20; Pause holds the
    dial; Resume goes on to the next; Skip from a pause the next one, scanning; the main knob pauses it where tuned; the
    MFK while paused the next channel and back, still paused; reopened with the dial off the channels: Start from the
    top (CB 1). Then three bench channels (7.200, 14.230, 21.300 USB, added on l's web page, taken out after), Source
    Channels, scanning: s's tone on 14.230 (0.1 W): l stops there and holds; Skip while s still talks: l leaves 14.230
    at once"""
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res, ip = {}, None
    names = ("Scanner",)
    try:
        with o.step(f"both by hand on page A, 14.200 USB; {l}'s Scanner open") as st:
            oa.page_both(o, "A")
            _by_hand(o)
            o.both({"freq": HOME, "mode": USB})
            oc.open_app(L, SCANNER, "Scanner")
            st.confirm("open")
        with bench.apart({k: bench.STEPPED for k in ("freq", "mode", "flo", "fhi", "att", "pre", "agc", "zoom", "rfg")},
                         f"sentry3-scanner-run: {l}'s Scanner steps its lists in their modes"):
            with o.step(f"{l}: Start from the dial's channel, Pause, Resume, Skip, the knobs, Start from the top") as st:
                o.changing += 1
                try:
                    res["keys"] = _scan_keys_one(o, l, L)
                finally:
                    o.changing -= 1
                st.confirm(str(res["keys"]))
            with o.step(f"{l}: the bench channels, Source Channels, scanning") as st:
                o.changing += 1
                try:
                    bench.ensure(L, {"freq": oc.SCAN_CH[1], "mode": USB})
                finally:
                    o.changing -= 1
                oc.ensure_alike(o, oc.SCAN_CH[1], USB)
                ip = oc._channels_add(L, oc.SCAN_CH)
                oc.open_app(L, SCANNER, "Scanner")
                if not _src_to(L, "Channels"):
                    raise Refused(f"{l}'s Scanner: Source never said Channels")
                oa.press(L, "MFK", names, rest=2.0)
                L.wait("scanning", lambda: _run_label(L) == "Pause", 4)
                st.confirm("scanning")
            got = {}

            def body(watch):
                L.wait(f"the scan off {oc.SCAN_CH[1]}", lambda: _fq(L) != oc.SCAN_CH[1] or bool(watch.why), 20)
                th = threading.Thread(target=lambda: bench.tci_send(S, [[1000, 15.0]], max_s=15.5, watch=watch))
                th.start()
                try:
                    L.wait(f"{s} on the air", lambda: S.tx or bool(watch.why), 6)
                    t1 = time.time()
                    on = ws._until(lambda: _fq(L) == oc.SCAN_CH[1], 12, 0.05)
                    if not on:
                        got["why"] = f"never came to {oc.SCAN_CH[1]} in 12 s of the carrier"
                        return
                    t_on = time.time()
                    held = not ws._until(lambda: _fq(L) != oc.SCAN_CH[1], 1.6, 0.05)
                    got["held"] = held
                    if held and S.tx:
                        t_skip = time.time()
                        L.take_control()
                        oa.press_label(L, r"^Skip$", names, rest=0.0)
                        left = ws._until(lambda: _fq(L) != oc.SCAN_CH[1], 1.5, 0.05)
                        got.update(skipped=bool(left), skip_s=round(time.time() - t_skip, 2), tx_then=bool(S.tx),
                                   came_after_s=round(t_on - t1, 1))
                finally:
                    th.join(25)
            with o.step(f"{s}'s tone on 14.230: {l} stops and holds; Skip leaves it while {s} talks") as st:
                oc.offset_over(o, s, l, oc.SCAN_CH[1], USB, f"sentry3-scanner-run {s}>{l}", body,
                               pair_ignore=("mode", "flo", "fhi", "att", "pre", "agc", "zoom", "rfg"))
                res["hold"] = got
                if got.get("why") or not got.get("held") or not got.get("skipped") or not got.get("tx_then"):
                    raise Refused(f"{l}: the stop on {s}'s carrier and Skip: {got}")
                st.confirm(str(got))
        return True, f"{l}'s Scanner: Start, Pause, Resume, Skip from a pause and a stop, the knobs: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oc.home(o, L)
        if ip:
            oc._channels_drop(ip)
        oa.home_both(o)


# ======== The coverage map and the Test rows ========

COVERS = {
    "sentry3-ab-arm": (["sentry-ab-arm"], []),
    "sentry3-g-ab-arm": (["g-ab-arm"], []),
    "sentry3-e-open-ft8": (["e-open-ft8"], []),
    "sentry3-e-open-apps": (["e-open-digital-apps"], []),
    "sentry3-e-open-wspr": (["e-open-wspr"], []),
    "sentry3-e-open-rtty-cw": (["e-open-rtty-cw"], []),
    "sentry3-e-open-navtex-time": (["e-open-navtex-time-beacons"], []),
    "sentry3-g-groups": (["g-groups-channels"], []),
    "sentry3-g-arrows": (["g-vfo-arrows"], []),
    "sentry3-g-f5-modes": (["g-f5-modes"], []),
    "sentry3-g-portrait": (["g-portrait-layout"], []),
    "sentry3-pages-ring": (["sentry-open-pages"], []),
    "sentry3-x6100-page-turn": (["sentry-x6100-page-turn"], []),
    "sentry3-titles-version": (["f-system-title-version"], []),
    "sentry3-airspace-routes": ([], ["airspace-open"]),
    "sentry3-airspace-no-receiver": (["airspace-open"], []),
    "sentry3-airspace-scope": (["airspace-scope-range"], []),
    "sentry3-airspace-centre": (["airspace-centre"], []),
    "sentry3-df-heading": ([], ["df-gpsd-heading"]),
    "sentry3-a-scan-stop x6100>x6200": (["sentry-a-scan-stops-on-signal"], []),
    "sentry3-a-scan-stop x6200>x6100": (["sentry-a-scan-stops-on-signal"], []),
    "sentry3-e-emergency-all x6100>x6200": (["e-emergency-scan-all"], []),
    "sentry3-e-listen-all x6100>x6200": (["e-emergency-f5-listen"], []),
    "sentry3-e-listen-all x6200>x6100": (["e-emergency-f5-listen"], []),
    "sentry3-b-squelch-gain": ([], ["sentry-b-squelch-gain"]),
    "sentry3-g-sdr-rx-hackrf": (["g-sdr-channel-rx"], []),
    "sentry3-g-sdr-tx-shape": ([], ["g-sdr-tx-fm"]),
    "sentry3-scroll-bars": (["sentry-scroll-bars"], []),
    "sentry3-touch-mouse x6100>x6200": (["sentry-touch-mouse-tap"], []),
    "sentry3-scanner-sources": (["scanner-sources"], []),
    "sentry3-scanner-run x6100>x6200": (["scanner-start-pause-skip"], []),
    "sentry3-scanner-run x6200>x6100": (["scanner-start-pause-skip"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    def pair(fn, s, l):
        return lambda o: fn(o, s, l)
    out = [
        Test("sentry3-ab-arm", "both RX (armed on A, nothing keyed)", "A/B on A: armed in the band's voice mode (CW "
             "USB/LSB by the band, data to voice), locked with the mode back; A's scan stops; C locks, G keeps it",
             t_ab_arm, 300),
        Test("sentry3-g-ab-arm", "both RX (armed on G, nothing keyed)", "A/B on G arms (ARMED, TX ARMED said) and "
             "locks (TX LOCKED AGAIN); C locks it, A keeps it", t_g_ab_arm, 90),
        Test("sentry3-e-open-ft8", "both RX", "E's FT4 and FT8 rows open the FT8 app on the row, the memory set "
             "first, the squelch opened and given back", t_e_open_ft8, 120),
        Test("sentry3-e-open-apps", "both RX", "E's JS8, PSK, OLIVIA, JTTY, SSTV, RADE, WEFAX rows open their apps on "
             "the row, the squelch opened and back", t_e_open_apps, 300),
        Test("sentry3-e-open-wspr", "both RX (WSPR open at TX 0 %, never keyed)", "the remote refuses 'open 116'; "
             "E's WSPR row opens WSPR on 14.0956, nothing keyed 20 s", t_e_open_wspr, 90),
        Test("sentry3-e-open-rtty-cw", "both RX", "E's CW row: the main screen in CW, the squelch back as the "
             "Sentry opens; RTTY's row: the RTTY panel", t_e_open_rtty_cw, 90),
        Test("sentry3-e-open-navtex-time", "both RX", "E's NAVTEX, DSC, TIME SIGNAL and BEACONS rows open NAVTEX, "
             "Time Signal and Propagation on the row", t_e_open_navtex_time, 150),
        Test("sentry3-g-groups", "both RX", "G's MFK group to group at each home, the SDR's groups, back to CB 19",
             t_g_groups, 150),
        Test("sentry3-g-arrows", "both RX", "G's arrows on CB by number (nearest between two), elsewhere by A's STEP; "
             "the VFO by FST; the MFK's push CB 19", t_g_arrows, 120),
        Test("sentry3-g-f5-modes", "both RX", "G's F5 through each group's modes, SSB LSB on 160/80/40 m",
             t_g_f5_modes, 120),
        Test("sentry3-g-portrait", "both RX", "G held up: WALKIE TALKIE upright, CH LIST and F5's boxes, VOICEPRINT",
             t_g_portrait, 60),
        Test("sentry3-pages-ring", "both RX", "the ring A..G, H, A (the X6100's MFK held + VFO; the X6200's ring: a "
             "GUI hook), each title; 'open sentry A'..'H'", t_pages_ring, 150),
        Test("sentry3-x6100-page-turn", "X6100 RX", "the MFK held and the dial: a page a turn, never tuning, no push "
             "at the release", t_x6100_page_turn, 60),
        Test("sentry3-titles-version", "both RX", "every title's release, commit and base, alike on both, as the "
             "greeting, the start trace and Info say", t_titles_version, 180),
        Test("sentry3-airspace-routes", "both RX", "AIRSPACE by 'open sentry H', F SYSTEM, APP and the ring",
             t_airspace_routes, 120),
        Test("sentry3-airspace-no-receiver", "X6200 RX", "the owner pulls the ADS-B receivers: AIRSPACE asks for "
             "one; plugged back", t_airspace_no_receiver, 600),
        Test("sentry3-airspace-scope", "both RX", "AIRSPACE's aircraft (dump1090's ICAOs), F1/VFO range, the MFK's "
             "choice, F2 DECAY", t_airspace_scope, 400),
        Test("sentry3-airspace-centre", "both RX", "AIRSPACE's centre: the GPS's fix, the phone's (aged out after 10 "
             "minutes), the locator, the traffic", t_airspace_centre, 800),
        Test("sentry3-df-heading", "X6200 RX", "page I's heading: the GPS's course over 2 m/s (the owner drives), "
             "held 2 minutes after", t_df_heading, 1500),
        Test("sentry3-b-squelch-gain", "X6200 RX (HackRF 70 cm)", "B's squelch's range and the HackRF's carrier "
             "opening and shutting it; RF gain by the R820T's steps; kept and applied over a restart (planned)",
             t_b_squelch_gain, 240),
        Test("sentry3-g-sdr-rx-hackrf", "X6200 RX (HackRF 70 cm)", "G on 446.000 through the SDR: the HackRF's FM "
             "heard at B's squelch and volume, SIGNAL, the keys, kept over a restart (planned), given back",
             t_g_sdr_rx_hackrf, 240),
        Test("sentry3-g-sdr-tx-shape", "X6200 RX (nothing on the air)", "the SDR's FM into its test device: the "
             "band edges, pre-emphasis, clip, the end with its client and at 3 minutes", t_g_sdr_tx_shape, 330),
        Test("sentry3-scroll-bars", "X6200 RX", "the lists' thumbs (share, place); the mouse's click and drag on the "
             "bars (the owner)", t_scroll_bars, 600),
        Test("sentry3-scanner-sources", "both RX", "the Scanner's Channels, Airband (X6200), HF Air, CB, Segment "
             "(3 kHz, 500 Hz, 5 kHz)", t_scanner_sources, 240),
    ]
    for name, fn, est, what in (
            ("sentry3-a-scan-stop", t_a_scan_stop, 300, "A's scan in SCANNER locks on the carrier, holds, goes on "
                                                        "after, logs it"),
            ("sentry3-e-listen-all", t_e_listen_all, 120, "E's F5 LISTEN X6200, the SDR, ALL each heard on TCI (ALL "
                                                          "the SDR alone off headphones), AUTO back"),
            ("sentry3-scanner-run", t_scanner_run, 240, "the Scanner's Start, Pause, Resume, Skip, the knobs; a stop "
                                                        "on the carrier skipped")):
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what, pair(fn, s, l), est))
    # the HackRF feeds the X6200's RTL-SDR and the Rii X1 is paired with it: the X6100 sends
    out.append(Test(f"sentry3-e-emergency-all {A}>{B}", f"{A.upper()} TX, {B.upper()} RX (HackRF 70 cm)",
                    "EMERGENCY's SCAN ALL: both walks, B's stop on the HackRF, A's on the carrier, the marks, C LOG, "
                    "F1 ends it", pair(t_e_emergency_all, A, B), 600))
    out.append(Test(f"sentry3-touch-mouse {A}>{B}", f"{A.upper()} TX, {B.upper()} RX", "the mouse's and a finger's "
                    "picks on F, E, D, C, B and A's carrier", pair(t_touch_mouse, A, B), 900))
    return out
