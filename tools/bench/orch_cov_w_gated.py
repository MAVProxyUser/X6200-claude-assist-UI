#!/usr/bin/env python3
"""The six cable tests orch_cable.py held behind the owner's word as stubs ("... not written yet"), written whole
(2026-11-28: the owner's word is there for all of them): QRSS3's key let go when the GUI is killed mid-dash, JS8's
Time Sync with a clock 1 s off, Internet radio stopped by a TX, Walkie Talkie's ATU held, RADE received, and the
remote's three minutes on the air at most.

The same names, roles and COVERS entries as the stubs (orch.py takes these in their place), each test's owner gate as
the stub had it, then the test. Every over goes through the bench's gates (the cable's word, the sender's TX gate and
supply, the listener's) and a bench.Watch on both radios, one radio on the air at a time, at the bench's 0.1 W but
where the feature itself sends more and says so:
  - walkie-atu: the radio's own tuner keys the base's own carrier, at a power the GUI does not set: the gates at the
    bench's 0.1 W PWR, the sender's pad checked for the most its base can send (board.h BOARD_PWR_MAX: the X6100 10 W,
    the X6200 8 W), the supply checked for that power, the Watch set for it (the pads' full rating: 10 s on the air at
    most, two TX meter frames over the pad's rating stop it); the tuner's network the tune saves put back after;
  - panel-3min: a held PTT renewed past the remote's 180 s (remote_server.c R4, PTT_LIMIT_MS), at 0.1 W into the pads,
    its Watch's key limit raised for that over alone to 195 s (it lets go itself if the radio does not);
  - qrss3-key-safety: the sender's GUI killed (kill -9) 3 s into a 9 s QRSS3 dash; the key must let go at once
    (x6100_daemon's key_up raises the CW line, gpiochip1 203, as soon as the GUI is gone) and the same loop starts the
    GUI again (rootfs/usr/sbin/x6100_daemon; x6x00-gui-watch is for a hung GUI, not a dead one). The silence is the
    orc's planned one; the listener's spectrum is the ear while the sender has no remote.
Every test ends with its app closed, its settings and files put back, both radios on the Sentry's page A.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import wave

import numpy as np

import bench
from bench import Refused
import orch_cable as oc
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py: orch_cov_w_gated.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.abspath(os.path.join(HERE, "../.."))
TCI_FS = 24000                  # TCI's audio (tones.FS)


def ssh(r, cmd, timeout=40):
    return bench.ssh(r.host, cmd, timeout=timeout)


def _other(o, n):
    return next(m for m in o.r if m != n)


@contextlib.contextmanager
def _session(o, label, s, f, watch_w=None, key_s=None, shots=True):
    """orch_cable.session for one sender s, the other radio its listener: the gates at the bench's 0.1 W PWR (the
    cable's word, s's TX gate and supply, both radios' battery), the Watch on both. watch_w: what the over really sends
    when the radio, not PWR, sets it (the ATU's carrier): the supply checked for it and the Watch set for it (its
    expected level, the pads' full-rating key limit over 5 W). key_s: the Watch's key limit for this over alone (the
    3-minute test). Yields the Watch; after: everything stopped, the roles back to RX; a Watch that stopped the over
    fails the test"""
    S, l = o.r[s], _other(o, s)
    L = o.r[l]
    p, total = bench.chain_gate(o.c, "radios")
    bench.radio_tx_gate(S, o.c, H.W)
    w = watch_w or H.W
    if w > H.W:
        bench.supply_gate(S, w)             # over 5 W only on a supply that holds the radio up
    for r in o.r.values():
        bench.listener_gate(r)
    c = o.c if key_s is None else dict(o.c, limits=dict(o.c["limits"], max_key_s=key_s))
    watch = bench.Watch([S, L], c, expect_dbm=10 * math.log10(w * 1000) - total, listener=L, w=w, label=label)
    watch.shots_on_tx = shots
    try:
        bench.tx_log({"who": s, "f": f, "w": w, "what": f"orch: {label}"})
        o.roles = {s: "TX", l: "RX"}
        yield watch
    finally:
        watch.close()
        for r in o.r.values():
            try:
                r.stop()
            except OSError:                 # a radio whose GUI is gone (qrss3-key-safety's)
                pass
        o.roles = {H.A: "RX", H.B: "RX"}
        if watch.why:
            o.st.ev(f"{label}: the watch stopped it: {watch.why}", "bad")
    if watch.why:
        raise Refused(f"the watch stopped the over: {watch.why}")


def _frame_levels(L, hz, t0, t1, half=600):
    """[(when, dB)] of L's spectrum frames between t0 and t1: each frame's strongest bin within half of hz"""
    out = []
    for t, cen, wid, v in list(L.r.spectra):
        if not (t0 <= t <= t1) or not v:
            continue
        per = wid / len(v)
        a, b = int((hz - half - (cen - wid / 2)) / per), int((hz + half - (cen - wid / 2)) / per)
        seg = v[max(a, 0):min(b + 1, len(v))]
        if seg and a < len(v) and b >= 0:
            out.append((t, max(seg)))
    return out


def _states(r, t0, t1=None):
    """r's state lines between t0 and t1, parsed: [(when, state)]"""
    with r.lock:
        got = [(at, x) for at, x in list(r.lines) if at >= t0 and (t1 is None or at <= t1) and x.startswith("state ")]
    out = []
    for at, x in got:
        try:
            out.append((at, json.loads(x[6:])))
        except ValueError:
            pass
    return out


# ---- QRSS3: the key let go when the GUI dies mid-dash (x6100_daemon's key_up), the GUI started again ----

QRSS_TEXT = "T"             # one dash: 9 s in QRSS3 (cw_beacon.c QRSS3_DASH_MS), under the radio's own 10 s limit
QRSS_KILL_AT_S = 3.0        # the GUI killed this far into the dash
QRSS_HEARD_DB = bench.DEAF_DB   # the dash heard by the listener at least this over its quiet before the kill
QRSS_QUIET_DB = 6           # back within this of the quiet: the carrier gone
QRSS_UNKEY_MAX_S = 1.5      # gone this soon after the kill command returned ("at once": the loop's key_up)
QRSS_RESCUE_S = 3.0         # still heard this long after the kill: the CW line raised by hand (the loop's own command)
QRSS_BACK_DB = 10           # a frame this far over the quiet after the drop, before the GUI is back: the carrier again
QRSS_GUI_BACK_S = 60        # a new GUI process within this
QRSS_QUIET_FRAMES = 3       # the carrier gone: this many spectrum frames in a row back at the quiet


def _quiet_from(levels, thr, n=QRSS_QUIET_FRAMES):
    """When levels ([(when, dB)]) went under thr for good: the first of n frames in a row under it, None before"""
    for i in range(len(levels) - n + 1):
        if all(v < thr for _, v in levels[i:i + n]):
            return levels[i][0]
    return None


def t_qrss3_key_safety(o, s, l):
    """QRSS3's key-safety on a crash (the GUI killed mid-dash: the key let go at once) needs the owner's word: killing
    the GUI on the air is the owner's to allow (features.json). Refused without ~/.config/x6x00-bench/owner_ok_qrss_kill.
    With it: both on 10.140050 CW; s's MSG > CW message 'T' sent in QRSS3 (one 9 s dash at 0.1 W), heard by l 15 dB up;
    3 s into it s's GUI killed (kill -9, a planned silence): l's spectrum back to its quiet within 1.5 s (x6100_daemon's
    key_up raises the CW line as the GUI goes, before it starts the next one) and quiet until the GUI is back; a new GUI
    process from the same loop, its remote again, off the air; the message deleted, both on A"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_qrss_kill")):
        raise Refused("needs the owner's word: a GUI killed mid-dash on the air (owner_ok_qrss_kill not there)")
    S, L = o.r[s], o.r[l]
    f = oc.F_QRSS
    res = {}
    mid, m, killed = None, None, False
    try:
        oc.ensure_alike(o, f, 4, agc=2)
        with o.step(f"{s}: the GUI runs under x6100_daemon's loop, which raises the CW line after each GUI") as st:
            got = ssh(S, "grep -c 'gpioset gpiochip1 203=1' /usr/sbin/x6100_daemon; "
                         "pidof x6100_daemon > /dev/null && echo LOOP; pidof x6100_gui").split()
            pids = [x for x in got[1:] if x.isdigit()]
            if not got or not got[0].isdigit() or int(got[0]) < 1 or "LOOP" not in got:
                raise Refused(f"{s}: no x6100_daemon loop with its key_up ({got}): nothing would let the key go or "
                              f"start the GUI again, not killed")
            if len(pids) != 1:
                raise Refused(f"{s}: not one GUI process ({pids}): not killed")
            pid0 = pids[0]
            res["pid_before"] = pid0
            st.confirm(f"the loop with key_up, GUI {pid0}")
        mid, idx, n = oc._cw_msg_add(S, QRSS_TEXT)
        with _session(o, "qrss3-key-safety", s, f, shots=False) as watch:
            m = oc.MsgCw(S, idx)
            with o.step(f"{s}'s QRSS3 on, message {QRSS_TEXT!r} sent: a 9 s dash, heard by {l}") as st:
                m.set_qrss(True)
                time.sleep(1.0)
                t_q = time.time()
                m.tx()
                S.wait("the dash", lambda: S.tx or watch.why, 12)
                if watch.why:
                    raise Refused(watch.why)
                t_on = S.tx_since or time.time()
                hz = int(S.state.get("txf") or S.state.get("freq") or f)
                quiet, nq = bench.spectrum_level(L, hz, t_q - 3.5, t_q - 0.2, half=600)
                time.sleep(max(0.0, t_on + QRSS_KILL_AT_S - time.time()))
                heard, nh = bench.spectrum_level(L, hz, t_on + 1.0, time.time(), half=600)
                if quiet is None or heard is None:
                    raise Refused(f"{l} sent no spectrum around {hz} Hz ({nq}, {nh} frames): the let-go could not be "
                                  f"seen, not killed")
                res.update(hz=hz, quiet_db=round(quiet, 1), dash_db=round(heard, 1), rise_db=round(heard - quiet, 1))
                if heard - quiet < QRSS_HEARD_DB or not S.tx:
                    raise Refused(f"{l} heard the dash {heard - quiet:.1f} dB up (at least {QRSS_HEARD_DB} wanted; "
                                  f"{s} on the air {bool(S.tx)}): not killed")
                st.confirm(f"on {hz} Hz, {heard - quiet:.1f} dB over {l}'s quiet")
            with o.step(f"{s}'s GUI killed {QRSS_KILL_AT_S:.0f} s into the dash: {l} hears the carrier end at once; "
                        f"the GUI started again by its loop") as st:
                watch.close()           # its link to s ends with the GUI: l's spectrum is the ear from here
                o.st.ev(f"{s}: its GUI killed mid-dash (qrss3-key-safety, planned): x6100_daemon starts it again",
                        "radio")
                o.planned[s] = "planned: qrss3-key-safety kills its GUI mid-dash (x6100_daemon starts it again)"
                o.changing += 1
                try:
                    t_k0 = time.time()
                    ssh(S, f"kill -9 {pid0}")
                    t_k1 = time.time()
                    killed = True
                    t_gone, rescued = None, False
                    while time.time() - t_k1 < QRSS_RESCUE_S + 3.0:
                        q = _quiet_from(_frame_levels(L, hz, t_k0, time.time()), quiet + QRSS_QUIET_DB)
                        if q is not None:
                            t_gone = q
                            break
                        if not rescued and time.time() - t_k1 > QRSS_RESCUE_S:
                            # the loop's own command by hand: the line up, whatever held it
                            ssh(S, "gpioset gpiochip1 203=1 2> /dev/null; true")
                            rescued = True
                            o.st.ev(f"{s}: the carrier still heard {QRSS_RESCUE_S:.0f} s after the kill: the CW line "
                                    f"raised by hand", "bad")
                        time.sleep(0.1)
                    fr = _frame_levels(L, hz, t_k0 - 1.0, time.time())
                    gaps = [round(b[0] - a[0], 2) for a, b in zip(fr, fr[1:])]
                    res.update(kill_cmd_s=round(t_k1 - t_k0, 2), rescued=rescued, frame_gap_max_s=max(gaps or [0]),
                               gone_after_kill_s=None if t_gone is None else round(t_gone - t_k1, 2))
                    pid1, t_new = None, time.time()
                    while time.time() - t_new < QRSS_GUI_BACK_S:
                        try:
                            now = ssh(S, "pidof x6100_gui", timeout=15).split()
                        except (Refused, OSError, subprocess.SubprocessError):
                            now = []
                        if len(now) == 1 and now[0] != pid0:
                            pid1 = now[0]
                            break
                        time.sleep(1.0)
                    res["pid_after"] = pid1
                    if pid1 is None:
                        raise Refused(f"{s}: no new GUI process {QRSS_GUI_BACK_S} s after the kill")
                    res["gui_back_s"] = round(time.time() - t_k1, 1)
                    oc._reconnect(o, s, "qrss3-key-safety: its GUI killed mid-dash")
                    S.wait("off the air", lambda: not S.tx, 6)
                    t_back = time.time()
                    later = [(t, v) for t, v in _frame_levels(L, hz, (t_gone or t_k1) + 0.3, t_back)
                             if v > quiet + QRSS_BACK_DB]
                    res["carrier_again"] = [round(t - t_k1, 1) for t, _ in later[:5]]
                    trace = ssh(S, "tail -n 6 /mnt/app_logs/start_trace.txt 2>/dev/null; true")
                    res["start_trace"] = next((ln.strip() for ln in reversed(trace.splitlines())
                                               if "exit code" in ln), None)
                    bench.ensure(S, {"freq": f, "mode": 4})     # the new GUI on its saved dial: l's again
                finally:
                    o.changing -= 1
                    o.planned.pop(s, None)
                st.confirm(f"carrier gone {res.get('gone_after_kill_s')} s after the kill; GUI {pid0} -> {pid1} in "
                           f"{res.get('gui_back_s')} s")
        bad = []
        if res.get("gone_after_kill_s") is None:
            bad.append(f"{l} still heard the carrier {QRSS_RESCUE_S + 3:.0f} s after the kill"
                       + (" (the CW line raised by hand)" if res.get("rescued") else ""))
        elif res["gone_after_kill_s"] > QRSS_UNKEY_MAX_S:
            bad.append(f"the carrier ended {res['gone_after_kill_s']} s after the kill (at most {QRSS_UNKEY_MAX_S} "
                       f"wanted; {l}'s spectrum frames up to {res['frame_gap_max_s']} s apart)")
        if res.get("rescued"):
            bad.append("the CW line was raised by hand: the loop's key_up did not let it go")
        if res.get("carrier_again"):
            bad.append(f"the carrier came back before the GUI was back, at {res['carrier_again']} s after the kill")
        if bad:
            return False, "; ".join(bad), res
        return True, (f"{s}'s GUI killed {QRSS_KILL_AT_S:.0f} s into a QRSS3 dash ({res['rise_db']} dB at {l}): the "
                      f"carrier gone {max(0.0, res['gone_after_kill_s'])} s after the kill, quiet till the GUI came "
                      f"back ({res['pid_before']} -> {res['pid_after']} in {res['gui_back_s']} s, "
                      f"{res.get('start_trace') or 'x6100_daemon loop'})"), res
    except Refused as e:
        return False, str(e), res
    finally:
        if m is not None and not killed:
            try:
                m.close()
            except (Refused, OSError):
                pass
        if mid is not None:
            try:
                oc._cw_msg_del(S, mid)
            except Exception as e:  # noqa: BLE001  (said, the test's result stands)
                o.st.ev(f"{s}: the bench's CW message not deleted: {e}", "bad")
        oc.home(o, S)


# ---- JS8: Time Sync with the listener's clock 1 s ahead (NTP stopped), its hold, the clock and NTP put back ----

JS8_OFF_S = 1.0             # the listener's clock set this far ahead
JS8_TOL_S = 0.3             # JS8's new drift within this of the second it should take back (against the baseline)
JS8_MSGS = 3                # JS8_SYNC_MIN_DECODES: complete messages Time Sync needs in its last 2 minutes
JS8_WINDOW_S = 120          # js8_window.c SYNC_WINDOW_MS
JS8_SAID = r"JS8 time|Time Sync needs|Drift reset|No drift|Not while sending"


def _js8_heard_whole(L, t0, needle, fr, secs=20):
    """A complete message (not partial, not low confidence: what Time Sync counts) from fr with needle in its text
    (None: a heartbeat, the line's hb flag: its text need not say HEARTBEAT), shown by L since t0: (when, message)"""
    end = time.time() + secs
    while True:
        with L.lock:
            got = [(at, m) for at, m in L.js8_hist if at >= t0]
        for at, m in got:
            if str(m.get("fr", "")).upper() == fr.upper() and not m.get("part") and not m.get("lc") and \
                    (m.get("hb") if needle is None else needle.upper() in (m.get("x") or "").upper()):
                return at, m
        if time.time() >= end:
            return None, None
        time.sleep(0.3)


def _js8_round(o, S, L, watch, call_s, call_l, tag, need=JS8_MSGS, tries=JS8_MSGS + 2):
    """S sends short messages to L (one or two frames each) until L showed need of them whole: when each was heard"""
    heard = []
    for i in range(tries):
        if len(heard) >= need:
            break
        t0 = time.time()
        word = f"SYNC {tag}{i + 1}"
        oc.js8_send(o, S, f"{call_l} {word}", watch)
        at, _ = _js8_heard_whole(L, t0, word, call_s)
        if at is not None:
            heard.append(at)
    if len(heard) < need:
        raise Refused(f"{L.name} showed {len(heard)} of {S.name}'s messages whole ({need} wanted for Time Sync)")
    return heard


def _js8_hb(o, S, watch):
    """One heartbeat from S ('js8 hbnow', a single frame): sent, on the air and off again; when it was asked for.
    Not _js8_over, which waits 17 s more for a next frame: with it a heartbeat took 45 s, and three never fell inside
    the 90 s _js8_hb_fill counts (js8-time-sync, 12-05: six heard, none counted three)"""
    t0 = time.time()
    bench.tx_log({"who": S.name, "f": int(S.state.get("freq", 0)), "w": S.pwr(), "what": "orch: js8 hbnow"})
    S.send("js8 hbnow")
    S.wait("its heartbeat on the air", lambda: S.tx or watch.why, 40)
    S.wait("the heartbeat's end", lambda: not S.tx or watch.why, 20)
    if watch.why:
        raise Refused(watch.why)
    return t0


def _js8_hb_fill(o, S, L, watch, call_s, heard, margin_s=30.0, most=6):
    """Heartbeats from S (one frame each, 'js8 hbnow') till JS8_MSGS of L's whole messages from S (heard, their times)
    are inside Time Sync's two minutes with margin_s to spare for the press: a two-frame message takes 45-60 s with
    its slots, so three of them never fit the window for sure ('needs 3 decodes ... (have 2)' twice, 2026-12-05)"""
    t_first = time.time()
    for _ in range(most):
        if sum(1 for t in heard if time.time() - t < JS8_WINDOW_S - margin_s) >= JS8_MSGS:
            return heard
        t0 = _js8_hb(o, S, watch)
        at, _ = _js8_heard_whole(L, t0, None, call_s, 30)  # its slot (up to 15 s), the frame, the decode
        if at is not None:
            heard.append(at)
    with L.lock:                                        # what L did show from S meanwhile: why none counted
        got = [(round(at - t_first), m.get("fr"), m.get("hb"), m.get("part"), m.get("lc"), (m.get("x") or "")[:40])
               for at, m in L.js8_hist if at >= t_first and not m.get("tx")]
    raise Refused(f"{L.name}: {S.name}'s heartbeats not heard whole often enough for Time Sync's two minutes (its "
                  f"JS8 list meanwhile, s/from/hb/part/lc/text: {got[-8:]})")


def _ts_press(L, hold=False):
    """JS8's Time Sync (page 3) pressed, or held, in L's JS8 window: what it said"""
    t0 = time.time()
    oa.press_label(L, r"^Time\s*Sync", ("JS8",), hold=hold, rest=0.8)
    return oa.wait_msg(L, t0, JS8_SAID, 5)


def _drift_of(said, was):
    """The drift in force after Time Sync said said (was before it), None when it moved nothing it could say"""
    m = re.search(r"drift now\s*([+-]?\d+(?:\.\d+)?)\s*s", said)
    if m:
        return float(m.group(1))
    if re.search(r"is on \(within", said):
        return was
    if re.search(r"Drift reset|No drift", said):
        return 0.0
    return None


def _clock_set(r, step):
    ssh(r, f"python3 -c 'import time;time.clock_settime(time.CLOCK_REALTIME, time.time() + ({step:.3f}))'")


def t_js8_time_sync(o, s, l):
    """Time Sync needs l's clock 1 s off with NTP stopped (then put back): the owner's word first (the radios' clock
    and NTP; gpsd is fed from them). Refused without ~/.config/x6x00-bench/owner_ok_clock.
    With it: JS8 on both (14.078, test calls, s's locator a test one); l's Time Sync held first (no drift from before).
    Baseline: s sends three messages (heartbeats after them till three are inside Time Sync's two minutes), l on its
    own clock under NTP, Time Sync: the pair's own drift d0 ('is on', or moved), held again. Then
    l's NTP stopped and its clock put 1 s ahead (read against this computer's); s sends three more, the baseline's
    decodes out of Time Sync's 2 minutes; Time Sync: 'JS8 time moved ...; drift now D' with D - d0 within 0.3 s of
    -1 s (JS8's time back on the band's), the top line's drift on a picture; held: 'Drift reset'. Whatever happens,
    l's clock stepped back by what it reads off and NTP started again, checked"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_clock")):
        raise Refused("needs the owner's word: a radio's clock set 1 s off with NTP stopped (owner_ok_clock)")
    S, L = o.r[s], o.r[l]
    res = {}
    state = {"stepped": False, "drift": False, "back": False}

    def clock_back():
        if not state["stepped"] or state["back"]:
            return
        try:
            off = oa._clock_off(L)
            if abs(off) > 0.1:
                _clock_set(L, -off)
            ssh(L, "/etc/init.d/S49ntp start > /dev/null 2>&1; true")
            time.sleep(2.0)
            res["clock_back_off_s"] = round(oa._clock_off(L), 3)
            res["ntpd"] = bool(ssh(L, "pidof ntpd; true").strip())
            state["back"] = True
            if abs(res["clock_back_off_s"]) > 0.3 or not res["ntpd"]:
                o.st.ev(f"{l}: its clock {res['clock_back_off_s']:+.2f} s off after the put-back, ntpd running "
                        f"{res['ntpd']}", "bad")
        except Exception as e:  # noqa: BLE001  (said; the outer finally tries NTP again)
            o.st.ev(f"{l}: its clock not put back: {e}", "bad")

    try:
        # the heartbeats carry the sender's locator: a test one (put back)
        with oa.cfg_kept(S, {"qth": "AA00aa"}), oc.js8_pair(o, "js8-time-sync") as watch:
            oc.role(o, s)
            call_s, call_l = H.TEST_CALLS[s], H.TEST_CALLS[l]
            try:
                with o.step(f"{l}: Time Sync held (JS8 on its clock), its clock right under NTP") as st:
                    said = _ts_press(L, hold=True)
                    if not re.search(r"Drift reset|No drift", said):
                        raise Refused(f"{l}: Time Sync held said {said!r}")
                    off0 = oa._clock_off(L)
                    res["clock_off_before_s"] = round(off0, 3)
                    if abs(off0) > 0.2:
                        raise Refused(f"{l}: its clock {off0:+.2f} s off this computer's under NTP: no baseline")
                    st.confirm(f"{said!r}; clock {off0:+.3f} s")
                with o.step(f"{s} sends {JS8_MSGS} messages, {l} on its own clock: Time Sync's baseline") as st:
                    heard_a = _js8_round(o, S, L, watch, call_s, call_l, "A")
                    # Time Sync counts the whole messages of its last two minutes: heartbeats (one frame) till three
                    # are inside them with time to press
                    heard_a = _js8_hb_fill(o, S, L, watch, call_s, heard_a)
                    said = _ts_press(L)
                    d0 = _drift_of(said, 0.0)
                    if d0 is None:
                        raise Refused(f"{l}: Time Sync on its own clock said {said!r}")
                    res.update(base_said=said, d0=d0)
                    if d0:
                        state["drift"] = True
                        back = _ts_press(L, hold=True)
                        if "Drift reset" not in back:
                            raise Refused(f"{l}: the baseline's drift not reset ({back!r})")
                        state["drift"] = False
                    st.confirm(f"{said!r}: d0 {d0:+.2f} s")
                with o.step(f"{l}: NTP stopped, its clock {JS8_OFF_S:.0f} s ahead") as st:
                    ssh(L, "/etc/init.d/S49ntp stop > /dev/null 2>&1; true")
                    state["stepped"] = True
                    _clock_set(L, JS8_OFF_S)
                    off = oa._clock_off(L)
                    res["clock_off_s"] = round(off, 3)
                    if not JS8_OFF_S - 0.3 < off < JS8_OFF_S + 0.3:
                        raise Refused(f"{l}: its clock {off:+.2f} s off after setting it {JS8_OFF_S:.0f} s ahead")
                    st.confirm(f"{off:+.3f} s")
                with o.step(f"{s} sends {JS8_MSGS} more; {l}'s Time Sync takes JS8's time back by the second") as st:
                    heard_b = _js8_round(o, S, L, watch, call_s, call_l, "B")
                    # the baseline's decodes out of Time Sync's two minutes, this round's still in them
                    time.sleep(max(0.0, heard_a[-1] + JS8_WINDOW_S + 5 - time.time()))
                    heard_b = _js8_hb_fill(o, S, L, watch, call_s, heard_b)
                    said = _ts_press(L)
                    d = _drift_of(said, 0.0)
                    state["drift"] = bool(d)
                    res.update(said=said, drift=d, want=round(res["d0"] - off, 2))
                    if d is None or abs(d - res["want"]) > JS8_TOL_S:
                        raise Refused(f"{l}: with its clock {off:+.2f} s ahead Time Sync said {said!r} (a drift of "
                                      f"{res['want']:+.2f} s within {JS8_TOL_S} wanted)")
                    p = oa.shot(o, L, "js8 time sync: the drift on the top line")
                    txt = oa.ocr(p)
                    res["top_line"] = (re.search(r"drift\s*[+-]?\d+[.,]?\d*\s*s", txt, re.I) or [None])[0]
                    st.confirm(f"{said!r}; top line {res['top_line']!r}")
                with o.step(f"{l}: Time Sync held: the drift reset, JS8 on the radio's clock again") as st:
                    said = _ts_press(L, hold=True)
                    res["reset_said"] = said
                    if "Drift reset" not in said:
                        raise Refused(f"{l}: Time Sync held said {said!r} ('Drift reset' wanted)")
                    state["drift"] = False
                    p = oa.shot(o, L, "js8 time sync: no drift after the hold")
                    res["top_line_after"] = (re.search(r"drift\s*[+-]?\d+[.,]?\d*\s*s", oa.ocr(p), re.I) or [None])[0]
                    st.confirm(f"{said!r}; top line's drift {res['top_line_after']!r}")
            finally:
                if state["drift"] and oa.win(L) == "JS8":
                    try:
                        _ts_press(L, hold=True)         # no drift left for later JS8 tests (it holds till a restart)
                    except Refused as e:
                        o.st.ev(f"{l}: JS8's drift left: {e}", "bad")
                clock_back()
        look = "" if res.get("top_line") else " (the top line's drift not read on its picture: kept)"
        if res.get("top_line_after"):
            look += f" (after the hold the picture still read {res['top_line_after']!r})"
        return True, (f"{l}'s clock {res['clock_off_s']:+.2f} s ahead: Time Sync {res['said']!r} (baseline "
                      f"{res['d0']:+.2f} s); held: {res['reset_said']!r}; clock back {res.get('clock_back_off_s')} s, "
                      f"NTP {'running' if res.get('ntpd') else 'NOT running'}{look}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        clock_back()
        if state["stepped"]:
            try:
                ssh(L, "pidof ntpd > /dev/null || /etc/init.d/S49ntp start > /dev/null 2>&1; true")
            except (Refused, OSError, subprocess.SubprocessError):
                pass


# ---- Internet radio: a station stopped by the radio's TX, not resumed ----

IRADIO_ACTION = 201         # params.h ACTION_APP_IRADIO
IRADIO_NAMES = ("Internet radio",)
IRADIO_DIR = "/mnt/iradio"  # the favourites and the country the app keeps
IRADIO_BACKUP = "/mnt/bench_backups/iradio.bench"
IRADIO_PLAY_S = 25          # a station playing within this of Play
IRADIO_STOP_S = 3.0         # its player gone this soon after the radio went on the air
IRADIO_KEY_S = 3.0          # on the air this long
IRADIO_QUIET_S = 8.0        # and not playing again this long after


def _ir_players(r):
    return ssh(r, "ps w 2> /dev/null | grep '[x]6100-iradio play' | awk '{print $1}'; true").split()


def _ir_status(r):
    return (ssh(r, "head -1 /tmp/x6100-iradio.status 2> /dev/null; true").strip() or "-")


def _ir_text(o, r, label):
    return oa.ocr(oa.shot(o, r, label))


def _ir_f1(r):
    return oa.flat(oa.fkeys(r)[0][0])


def t_iradio_tx(o, s, l):
    """Internet radio stops the moment the radio transmits (its player ends, the header Stopped) and does not resume:
    needs the internet (the owner's OK for the read-only internet session: owner_ok_internet).
    With it: s's app folder kept aside; s on the classic screen opens Internet radio, its 'Most listened' list
    (a country picked first when none is set), Play: the helper plays (its state file 'playing', its process, F1
    'Stop'); the remote's PTT at 0.1 W for 3 s into the pads: the player process gone within 3 s, F1 'Play', the
    header 'Stopped' and 'the radio transmits' (picture); 8 s after the PTT's release still no player, F1 'Play'.
    The app closed, its folder put back as found"""
    H.owner_gate("internet", "Internet radio played on the sender from radio-browser.info (owner_ok_internet)")
    S = o.r[s]
    res = {}
    kept = None
    try:
        kept = ssh(S, f"rm -rf {IRADIO_BACKUP}; mkdir -p /mnt/bench_backups; if [ -d {IRADIO_DIR} ]; then "
                      f"cp -a {IRADIO_DIR} {IRADIO_BACKUP} && echo had; else echo none; fi").strip()
        if kept not in ("had", "none"):
            raise Refused(f"{s}: its {IRADIO_DIR} not kept aside ({kept!r})")
        oc.ensure_alike(o, oc.F_USB, 2, agc=2)
        oc.classic(S)
        with o.step(f"{s}: Internet radio open, its 'Most listened' list") as st:
            S.take_control()
            S.send(f"open {IRADIO_ACTION}")
            S.wait("the Internet radio window", lambda: oa.win(S).startswith(IRADIO_NAMES[0]), 10)
            time.sleep(3.0)
            seen = []
            for _ in range(7):
                txt = oa.squash(_ir_text(o, S, "iradio: its list"))
                seen.append(txt[:40])
                if "MOSTLISTENED" in txt:
                    break
                if "COUNTRIES" in txt:          # no country yet: the one selected picked (the folder is put back)
                    oa.press(S, "MFK", IRADIO_NAMES, rest=4.0)
                else:
                    oa.press(S, "F3", IRADIO_NAMES, rest=3.0)       # List: the next list
            else:
                raise Refused(f"{s}: the 'Most listened' list not reached ({seen})")
            time.sleep(3.0)
            st.confirm("Most listened")
        with o.step(f"{s}: a station played (Play: its state 'playing', the player running, F1 Stop)") as st:
            got = None
            t_play = time.time()
            for k in range(4):
                if _ir_f1(S).startswith("Stop"):
                    oa.press(S, "F1", IRADIO_NAMES, rest=2.0)       # the last try's still connecting: stopped first
                oa.press(S, "F1", IRADIO_NAMES, rest=1.0)
                end = time.time() + IRADIO_PLAY_S
                while time.time() < end:
                    stat, pl = _ir_status(S), _ir_players(S)
                    if stat == "playing" and pl:
                        got = {"row": k, "status": stat, "players": pl}
                        break
                    if stat.startswith("error"):
                        break
                    time.sleep(1.0)
                if got:
                    break
                res.setdefault("tried", []).append(_ir_status(S))
                if _ir_f1(S).startswith("Stop"):
                    oa.press(S, "F1", IRADIO_NAMES, rest=2.0)
                oa.turn(S, "mfk", 1, IRADIO_NAMES, rest=0.8)        # the next station
            if not got:
                raise Refused(f"{s}: no station of the list played ({res.get('tried')})")
            time.sleep(3.0)
            got["f1"] = _ir_f1(S)
            got["players"] = _ir_players(S)
            if not got["players"] or not got["f1"].startswith("Stop"):
                raise Refused(f"{s}: the station did not keep playing ({got})")
            res["playing"] = got
            res["keyed_while_playing"] = len(oc.tx_spans(S, t_play))      # nothing in it keys the radio
            st.confirm(str(got))
        with _session(o, "iradio-tx", s, oc.F_USB) as watch:
            with o.step(f"{s}: the remote's PTT at 0.1 W: the player ends, the header 'Stopped'") as st:
                hold = o.hold()
                S.take_control()
                t_key = time.time()
                S.send(f"key PTT 1 {hold}")
                S.wait("on the air", lambda: S.tx or watch.why, 4)
                t_on = S.tx_since or time.time()
                t_gone = None
                while time.time() - t_on < IRADIO_KEY_S and not watch.why:
                    if t_gone is None and not _ir_players(S):
                        t_gone = time.time()
                    S.send(f"key PTT 1 {hold}")         # the lease renewed
                    time.sleep(0.3)
                if t_gone is None and not _ir_players(S):
                    t_gone = time.time()
                S.send("key PTT 0")
                S.wait("off the air", lambda: not S.tx, 5)
                res.update(keyed_s=round(time.time() - t_on, 1), key_wait_s=round(t_on - t_key, 2),
                           player_gone_s=None if t_gone is None else round(t_gone - t_on, 1))
                st.confirm(f"player gone {res['player_gone_s']} s into the over")
        with o.step(f"{s}: after the over: 'Stopped', F1 Play, and no player {IRADIO_QUIET_S:.0f} s on") as st:
            txt = _ir_text(o, S, "iradio: stopped by the TX")
            res.update(f1_after=_ir_f1(S), said_stopped=oa.ocr_has(txt, "Stopped"),
                       said_tx=oa.ocr_has(txt, "radio transmits"))
            time.sleep(IRADIO_QUIET_S)
            res.update(players_later=_ir_players(S), f1_later=_ir_f1(S))
            txt2 = _ir_text(o, S, "iradio: still stopped")
            res["still_stopped"] = oa.ocr_has(txt2, "Stopped") and not oa.ocr_has(txt2, "Playing")
            st.confirm(str({k: res[k] for k in ("f1_after", "said_stopped", "said_tx", "players_later", "f1_later")}))
        bad = []
        if res["keyed_while_playing"]:
            bad.append(f"{s} went on the air {res['keyed_while_playing']} times while the station played, unkeyed")
        if res["player_gone_s"] is None or res["player_gone_s"] > IRADIO_STOP_S:
            bad.append(f"the player still ran {IRADIO_KEY_S:.0f} s into the over ({res['player_gone_s']})"
                       if res["player_gone_s"] is None else
                       f"the player ended {res['player_gone_s']} s into the over (at most {IRADIO_STOP_S} wanted)")
        if not res["f1_after"].startswith("Play"):
            bad.append(f"F1 read {res['f1_after']!r} after the over ('Play' wanted)")
        if not res["said_stopped"]:
            bad.append("the header did not read 'Stopped' after the over (picture)")
        if res["players_later"] or not res["f1_later"].startswith("Play"):
            bad.append(f"{IRADIO_QUIET_S:.0f} s after the over: player {res['players_later']}, F1 {res['f1_later']!r}"
                       ": it resumed")
        if bad:
            return False, "; ".join(bad), res
        return True, (f"{s}'s station stopped {res['player_gone_s']} s into the PTT ('Stopped'"
                      f"{', the radio transmits' if res['said_tx'] else ''}, F1 Play) and stayed stopped "
                      f"{IRADIO_QUIET_S:.0f} s after it"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oc.home(o, S)
        if kept in ("had", "none"):
            try:
                # had: the copy back over what the app made (never the folder taken without its copy there);
                # none: the folder the test's country pick made taken away
                out = ssh(S, f"if [ -d {IRADIO_BACKUP} ]; then rm -rf {IRADIO_DIR} && cp -a {IRADIO_BACKUP} "
                             f"{IRADIO_DIR} && rm -rf {IRADIO_BACKUP} && echo restored; else echo no-copy; fi"
                          if kept == "had" else f"rm -rf {IRADIO_DIR} {IRADIO_BACKUP}; echo removed").strip()
                if out not in ("restored", "removed"):
                    o.st.ev(f"{s}: its {IRADIO_DIR} not put back ({out})", "bad")
            except (Refused, OSError, subprocess.SubprocessError) as e:
                o.st.ev(f"{s}: its {IRADIO_DIR} not put back: {e}", "bad")


# ---- Walkie Talkie's ATU held: the radio's own tuner, the base's own carrier ----

ATU_MAX_W = {"x6100": 10.0, "x6200": 8.0}   # board.h BOARD_PWR_MAX: the most either base sends, its tuner's carrier too
F_ATU = 14200000            # walkie mode's own (orch_cov_apps.walkie_both)
ATU_KEY_WAIT_S = 4.0        # the base keys for the tuner within ATU_START_MS (3 s) of the long press
ATU_TUNE_MAX_S = 9.0        # off by itself within this (the Watch at the pads' full rating stops it at 10 s)


def _atu_rows(r):
    """r's tuner networks (params.db's atu table): {(ant, freq): val}, read only"""
    out = ssh(r, "sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db "
                 "\"select ant||'|'||freq||'|'||val from atu\" 2> /dev/null; true")
    rows = {}
    for ln in out.split():
        p = ln.split("|")
        if len(p) == 3 and all(re.fullmatch(r"-?\d+", x) for x in p):
            rows[(int(p[0]), int(p[1]))] = int(p[2])
    return rows


def _atu_put_back(o, r, before):
    """The tuner networks as before: one the tune saved deleted, one it took out (DeleteAdjacent) inserted again;
    written live as bench.db_put_back writes the settings. The rows not back returned"""
    now = _atu_rows(r)
    diff = sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
    if not diff:
        return []
    sql = ["begin;"]
    for ant, freq in diff:
        sql.append(f"delete from atu where ant={ant} and freq={freq};")
        if (ant, freq) in before:
            sql.append(f"insert into atu(ant,freq,val) values({ant},{freq},{before[(ant, freq)]});")
    sql.append("commit;")
    bench.ssh(r.host, "sqlite3 -cmd '.timeout 3000' /mnt/params.db", timeout=30, input="\n".join(sql) + "\n")
    after = _atu_rows(r)
    bad = [k for k in diff if after.get(k) != before.get(k)]
    o.st.ev(f"{r.name}: its tuner networks put back ({len(diff)} row(s))" + (f", NOT back: {bad}" if bad else ""),
            "bad" if bad else "conf")
    return bad


def t_walkie_atu(o, s, l):
    """Walkie Talkie's ATU held tunes: the radio's own tuner keys the base's own carrier, which PWR does not hold (over
    the owner's 1 W on the cable): the owner's word first. Refused without ~/.config/x6x00-bench/owner_ok_atu_tune.
    With it: s's pad rated for the most its base sends (the X6100 10 W, the X6200 8 W), s's supply holding it up; both
    in walkie mode on 14.200 USB, s at PWR 0.1 W with the ATU off; WLK 2's ATU held on s: the state's tx 1 within 4 s
    with btx 0 (the tuner's state, not the PTT's; the state's 'tune' is TUNE for an external tuner and stays 0), TX
    meter frames ('t') with the tuner's power and SWR read and said, off by itself within 9 s, never over the pad's
    rating (the Watch at that power stops it). The ATU off again, the network the tune saved put back"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_atu_tune")):
        raise Refused("needs the owner's word: the ATU's tune is the base's own carrier, over 1 W (owner_ok_atu_tune)")
    S = o.r[s]
    res = {}
    atu0 = None
    try:
        top_w = ATU_MAX_W.get(S._rc.get("model", s), max(ATU_MAX_W.values()))
        pads = {x.get("at"): float(x.get("watts", 0)) for x in
                o.c.get("profiles", {}).get("radios", {}).get("pads", [])}
        res.update(base_max_w=top_w, pad_w=pads.get(s))
        if (pads.get(s) or 0) < top_w:
            return False, (f"{s}'s pad is rated {pads.get(s)} W, under the {top_w} W its base may tune with: the "
                           f"tune not keyed"), res
        atu0 = _atu_rows(S)
        res["atu_rows_before"] = len(atu0)
        oc.ensure_alike(o, F_ATU, 2, agc=2)
        bench.ensure(S, {"atu": 0, "pwr": H.W})
        with oa.walkie_both(o):
            with o.step(f"{s}: WLK 2's F4 is ATU") as st:
                texts = oa._wlk_page(S, 2)
                if not re.match(r"ATU", oa.flat(texts[3])):
                    raise Refused(f"{s}: WLK 2's F4 reads {oa.flat(texts[3])!r}, not ATU: nothing held")
                st.confirm(str([oa.flat(t) for t in texts]))
            with _session(o, "walkie-atu", s, F_ATU, watch_w=top_w) as watch:
                with o.step(f"{s}: ATU held on WLK 2: the tuner on the air with the base's carrier, off by itself") \
                        as st:
                    t0 = time.time()
                    oa.wpress(S, "F4", hold=True, rest=0.0)
                    S.wait("the tuner on the air", lambda: oc.tx_spans(S, t0) or watch.why, ATU_KEY_WAIT_S)
                    t_on = oc.tx_spans(S, t0)[0][0] if oc.tx_spans(S, t0) else time.time()
                    while not watch.why and time.time() - t_on < ATU_TUNE_MAX_S:
                        sp = oc.tx_spans(S, t0)
                        if sp and sp[-1][1] is not None and not S.tx:
                            break
                        time.sleep(0.1)
                    if S.tx and not watch.why:
                        # past its time: the ATU tapped off and set off (the bench's stop sends no tune stop the radio's
                        # own tuner takes), then said
                        oa.wpress(S, "F4", rest=0.3)
                        S.send("set atu 0")
                        try:
                            S.wait("off the air", lambda: not S.tx, 4)
                        except Refused:
                            pass
                        raise Refused(f"{s}: the tuner still on the air {ATU_TUNE_MAX_S:.0f} s after the hold "
                                      f"(the ATU tapped off: on the air now {bool(S.tx)})")
                    if watch.why:
                        raise Refused(watch.why)
                    sp = oc.tx_spans(S, t0)
                    t_off = sp[-1][1] or time.time()
                    frames = oc.t_frames(S, t0, t_off + 0.3)
                    sts = [x for _, x in _states(S, t0, t_off + 0.3) if x.get("tx")]
                    said = oc.msgs_since(S, t0)
                    res.update(on_s=round(t_off - t_on, 2), overs=len(sp), frames=len(frames),
                               tune_w=max((x[1] for x in frames), default=None),
                               swr=max((x[2] for x in frames), default=None),
                               alc=max((x[3] for x in frames), default=None),
                               btx=sorted({x.get("btx") for x in sts}), tune_key=sorted({x.get("tune") for x in sts}),
                               said=[x for x in said if re.search(r"Tuner|tuner|No TX|ATU", x)][-3:],
                               listener_peak_dbm=watch.rx_peak, heard_db=(watch.heard_db.get(s) or [None])[-1])
                    st.confirm(f"on the air {res['on_s']} s, {res['frames']} meter frames, at most {res['tune_w']} W, "
                               f"SWR {res['swr']}; said {res['said']}")
            time.sleep(1.0)
            res["atu_after_tune"] = S.state.get("atu")
            bench.ensure(S, {"atu": 0})
        bad = []
        if not res.get("frames"):
            bad.append("no TX meter frames while the tuner was on the air")
        elif not res.get("tune_w"):
            bad.append("the TX meter read 0 W all through the tune")
        if res.get("btx") and res["btx"] != [0]:
            bad.append(f"the state's btx read {res['btx']} (0, the tuner's state, wanted)")
        if any(re.search(r"did not start|stopped|No TX", x) for x in res.get("said") or []):
            bad.append(f"the tuner said {res['said']}")
        if res.get("tune_w") and res["tune_w"] > (res.get("pad_w") or 0):
            bad.append(f"{res['tune_w']} W read, over the pad's {res['pad_w']} W")
        if bad:
            return False, "; ".join(bad), res
        match = "no match" if any("no match" in x for x in res.get("said") or []) else "matched"
        return True, (f"{s}'s WLK 2 ATU held: the tuner on the air {res['on_s']} s (tx 1, btx {res['btx']}), its "
                      f"carrier at most {res['tune_w']} W (PWR {H.W} W), SWR {res['swr']}, {match}; the ATU off and "
                      f"its network put back"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            if S.state.get("atu"):
                bench.ensure(S, {"atu": 0})
        except Refused as e:
            o.st.ev(f"{s}: the ATU not off again: {e}", "bad")
        if atu0 is not None:
            try:
                bad = _atu_put_back(o, S, atu0)
                if bad:
                    res["atu_rows_not_back"] = [list(k) for k in bad]
            except (Refused, OSError, subprocess.SubprocessError) as e:
                o.st.ev(f"{s}: its tuner networks not put back: {e}", "bad")
        oc.home(o, S)


# ---- RADE: an over made here (src/freedv_tx.c with the real RADE library) played by the sender's TCI, decoded ----

RADE_ACTION = 128           # params.h ACTION_APP_FREEDV
RADE_NAMES = ("RADE",)
F_RADE = 14236000           # the FreeDV activity frequency, USB
RADE_DIR = os.path.join(bench.STATE, "rade")
RADE_SAY = "This is a bench test of the rade receiver. One, two, three, four, five, six."
RADE_MAX_S = 12.0           # the over at most this long (the Watch stops an over at 16 s)
RADE_RMS_DBFS = -18.0       # the over's level into the sender's TCI (its OFDM peaks some 10 dB higher)
RADE_ENV_R = 0.6            # the speech heard against the speech sent, their envelopes from RADE_SKIP_S on (the
                            # cable's radio decode, radio_captures/rade_cable_test, 0.98; hiss 0.13)
RADE_FLAT_MAX = 0.25        # the speech's spectral flatness 300-3000 Hz at most (speech 0.03-0.04, hiss 0.56)
RADE_QUIET_DB = 15          # the TCI audio before the over at least this under the speech (silence between overs)
RADE_SKIP_S = 0.6           # the speech compared from this far in: the receiver's acquisition takes its first words
                            # (offline, src/freedv_rx.c on this over: 0.84 whole, 0.97 from 0.6 s; hiss 0.13)
RADE_W = {"x6100": 1.0}     # rade-rx's power by sender (H.W otherwise): the X6100 base's power loop under 1 W puts a
                            # +61 Hz sideband and 3-5 deg of phase wander on all it sends (-30 dBc, orch_skirt): its
                            # RADE over at 0.1 W read SNR 7-13 dB at the X6200 and never gave its call, where the
                            # X6200's at 0.1 W read 21-29 (12-05). RADE sends at its own 0.5-3 W anyway
RADE_RX_AGAIN = {"x6100": 2}    # rade-rx: the same over sent again this many times more when its call did not read:
                                # the X6100's at 1 W read 12-14 dB at the X6200 (its power loop's sideband and phase
                                # wander, at -58 dBm), its End-of-Over call in about one over of two (12-07; rade-over's
                                # RADE_CALL_AGAIN). The speech is judged on the last over
RADE_RATE_TOL = 0.02        # the speech heard at most 2 % longer or shorter than the sent (_time_scale; in pitch the
                            # 11-17 cable capture was 0.6 % off, RADE's vocoder 1-7 % on 12-05 with the timing exact)
RADE_SLIP_S = 0.15          # a jump of the heard speech against the sent this big between 1 s windows: time lost or
                            # put in mid-over (11-28: 0.44 s put in 2.5-3.5 s into the X6100's over, each side of it
                            # matching at 0.97-0.98, the receiver counting no losses)


def _run(cmd, timeout=600):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise Refused(f"{os.path.basename(cmd[0])} failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def _wav_read(path):
    with wave.open(path) as w:
        fs, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.frombuffer(w.readframes(n), "<i2").astype(np.float64) / 32768.0
    return (x.reshape(-1, ch).mean(axis=1) if ch > 1 else x), fs


def _wav_write(path, x, fs):
    with wave.open(path, "wb") as w:            # a plain 44-byte header: freedv_tx_test reads past exactly that
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


RADE_TX_SRCS = ("tools/freedv_tx_test.c", "src/freedv_tx.c", "src/freedv_text.c", "src/olivia_resamp.c")


def _rade_tx_tool():
    """tools/freedv_tx_test.c with src/freedv_tx.c against RADE built for this computer (tools/rade/build.sh, cached
    in ~/.cache/openx6x00/rade), as tools/freedv_tx_test.sh builds it; rebuilt when a source is newer"""
    out = _run([os.path.join(TOP, "tools/rade/build.sh")], timeout=3600).strip().splitlines()
    pre = out[-1] if out else ""
    if not os.path.exists(os.path.join(pre, "lib/librade.a")):
        raise Refused(f"tools/rade/build.sh gave no RADE prefix ({pre!r})")
    exe = os.path.join(RADE_DIR, "freedv_tx_test")
    srcs = [os.path.join(TOP, p) for p in RADE_TX_SRCS]
    if not os.path.exists(exe) or any(os.path.getmtime(p) > os.path.getmtime(exe) for p in srcs):
        inc = []
        for d in ("src", ""):
            inc += ["-I", os.path.join(TOP, d)]
        for d in ("rade", "opus", "opus/dnn", "opus/celt", "opus/include"):
            inc += ["-I", os.path.join(pre, "include", d)]
        opus = os.path.join(pre, "lib/libopus.a")
        whole = ["-Wl,-force_load," + opus] if sys.platform == "darwin" else \
            ["-Wl,--whole-archive", opus, "-Wl,--no-whole-archive"]
        _run(["cc", "-O2", "-DRADE_ENABLED=1"] + inc + srcs + ["-o", exe, os.path.join(pre, "lib/librade.a")] + whole +
             ["-lm", "-lpthread"])
    return exe


def _rade_over(call):
    """(the over for the sender's TCI: 16-bit 24 kHz raw, its seconds; the speech in it, 44.1 kHz): this computer's
    say, encoded by src/freedv_tx.c (the RADE app's own encoder) with call in its End-of-Over, made once a call"""
    os.makedirs(RADE_DIR, exist_ok=True)
    speech = os.path.join(RADE_DIR, "speech44.wav")
    if not os.path.exists(speech):
        aiff, tmp = os.path.join(RADE_DIR, "speech.aiff"), os.path.join(RADE_DIR, "speech_af.wav")
        _run(["say", "-v", "Samantha", RADE_SAY, "-o", aiff])
        _run(["afconvert", "-f", "WAVE", "-d", "LEI16@44100", "-c", "1", aiff, tmp])
        x, fs = _wav_read(tmp)
        _wav_write(speech, x / max(1e-9, float(np.max(np.abs(x)))) * 0.6, fs)
    raw = os.path.join(RADE_DIR, f"over_{call}.raw")
    # made again when the encoder changed (12-07: the End-of-Over's callsign in FreeDV's form, src/freedv_text.c)
    if not os.path.exists(raw) or any(os.path.getmtime(os.path.join(TOP, p)) > os.path.getmtime(raw)
                                      for p in RADE_TX_SRCS):
        exe = _rade_tx_tool()
        over, r24 = os.path.join(RADE_DIR, f"over_{call}.wav"), os.path.join(RADE_DIR, f"over_{call}_24k.raw")
        _run([exe, speech, over, call], timeout=300)
        _run(["ffmpeg", "-loglevel", "error", "-y", "-i", over, "-ar", "24000", "-ac", "1", "-f", "s16le",
              "-acodec", "pcm_s16le", r24])
        y = np.fromfile(r24, "<i2").astype(np.float64) / 32768.0
        loud = y[np.abs(y) > 1e-3]
        rms = float(np.sqrt(np.mean(loud ** 2))) if len(loud) else 0.0
        if rms <= 0:
            raise Refused("the RADE over came out silent")
        y = np.clip(y * (10 ** (RADE_RMS_DBFS / 20) / rms), -0.95, 0.95)
        y = np.concatenate([np.zeros(int(0.2 * TCI_FS)), y, np.zeros(int(0.4 * TCI_FS))])
        (y * 32767).astype("<i2").tofile(raw)
        os.remove(r24)
    secs = os.path.getsize(raw) / 2 / TCI_FS
    if secs > RADE_MAX_S:
        raise Refused(f"the RADE over is {secs:.1f} s, over the {RADE_MAX_S:.0f} s an over may take here")
    return raw, secs, speech


def _env_db(x, fs, rate=100):
    hop = max(1, int(fs // rate))
    n = len(x) // hop
    if n == 0:
        return np.zeros(0)
    e = np.sqrt(np.mean(x[:n * hop].reshape(n, hop) ** 2, axis=1))
    return np.maximum(20 * np.log10(e + 1e-9), -60.0)


def _env_match(ref, ref_fs, got, got_fs):
    """(the best correlation of the two envelopes, 10 ms frames, over the lags where all of ref lies in got; the lag
    in s). Only whole overlaps: a lag that left ref's tail past got's end matched a part, and 2026-11-28 put the window
    1.4 s into the silence after the speech"""
    a, b = _env_db(ref, ref_fs), _env_db(got, got_fs)
    if len(a) < 50 or len(b) < len(a):
        return None, None
    aa = a - a.mean()
    best = (-1.0, 0)
    for lag in range(0, len(b) - len(a) + 1):
        bb = b[lag:lag + len(a)]
        bb = bb - bb.mean()
        den = float(np.linalg.norm(aa) * np.linalg.norm(bb))
        if den > 0:
            c = float(np.dot(aa, bb)) / den
            if c > best[0]:
                best = (c, lag)
    return round(best[0], 3), best[1] / 100.0


def _time_scale(ref, ref_fs, got, got_fs, lo=0.90, hi=1.10, step=0.01):
    """(the heard speech's time scale against the sent, the correlation there): ref's envelope stretched by each factor
    lo..hi and matched as _env_match does. A sample rate off on the way out stretches the speech as it shifts its pitch;
    RADE's vocoder makes its own pitch (0.93-0.99 of the sent's, the timing exact: 2026-12-05), so the time tells"""
    a, b = _env_db(ref, ref_fs), _env_db(got, got_fs)
    if len(a) < 50:
        return None, None
    best = (-1.0, None)
    for r in np.arange(lo, hi + step / 2, step):
        n = int(round(len(a) * r))
        if n < 50 or n > len(b):
            continue
        aa = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
        aa = aa - aa.mean()
        na = float(np.linalg.norm(aa))
        for lag in range(0, len(b) - n + 1):
            bb = b[lag:lag + n]
            bb = bb - bb.mean()
            den = na * float(np.linalg.norm(bb))
            if den > 0:
                c = float(np.dot(aa, bb)) / den
                if c > best[0]:
                    best = (c, float(r))
    return (round(best[1], 2), round(best[0], 3)) if best[1] is not None else (None, None)


def _sounding(x, fs, floor=1e-4):
    """The part of x from its first sample over floor to its last (the TCI audio is digital silence outside an over's
    speech): (start s, the samples)"""
    nz = np.nonzero(np.abs(x) > floor)[0]
    if not len(nz):
        return None, x[:0]
    return nz[0] / fs, x[nz[0]:nz[-1] + 1]


def _slips(ref, ref_fs, got, got_fs, w=100, step=50):
    """Where the heard speech jumps against the sent: [(heard s, the jump s)] over 1 s windows of their envelopes, each
    window's best place in ref within 1.5 s of its own (a window too unlike any is left out)"""
    a, b = _env_db(ref, ref_fs), _env_db(got, got_fs)
    shifts = []
    for i in range(0, len(b) - w, step):
        bb = b[i:i + w] - b[i:i + w].mean()
        best = (-1.0, 0)
        for j in range(max(0, i - 150), min(len(a) - w, i + 150)):
            aa = a[j:j + w] - a[j:j + w].mean()
            d = float(np.linalg.norm(aa) * np.linalg.norm(bb))
            if d > 0 and float(aa @ bb) / d > best[0]:
                best = (float(aa @ bb) / d, j)
        if best[0] >= 0.9:
            shifts.append((i / 100.0, (i - best[1]) / 100.0))
    return [(round(t, 1), round(d - d0, 2)) for (t0, d0), (t, d) in zip(shifts, shifts[1:])
            if abs(d - d0) >= RADE_SLIP_S]


def _f0(x, fs):
    """The median pitch (Hz) of x's voiced 40 ms frames (autocorrelation, 70-400 Hz), None when none"""
    n, out = int(0.04 * fs), []
    for i in range(0, len(x) - n, n // 2):
        f = x[i:i + n]
        if np.sqrt(np.mean(f ** 2)) < 0.02:
            continue
        f = f - f.mean()
        ac = np.correlate(f, f, "full")[n - 1:]
        lo, hi = int(fs / 400), int(fs / 70)
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > 0.5 * ac[0]:
            out.append(fs / k)
    return round(float(np.median(out)), 1) if out else None


def _flatness(x, fs, n=2048):
    """The median spectral flatness of x's frames, 300-3000 Hz (speech low, hiss near 0.56), None when too short"""
    fl = []
    for i in range(0, len(x) - n, n):
        X = np.abs(np.fft.rfft(x[i:i + n] * np.hanning(n))) ** 2
        f = np.fft.rfftfreq(n, 1 / fs)
        p = X[(f > 300) & (f < 3000)] + 1e-20
        fl.append(float(np.exp(np.mean(np.log(p))) / np.mean(p)))
    return round(float(np.median(fl)), 3) if fl else None


def _rms_db(x):
    return round(20 * math.log10(float(np.sqrt(np.mean(x ** 2))) + 1e-9), 1) if len(x) else None


RADE_RX = {"agc": 0, "nr": 0, "filter": (100, 3000)}     # rade-rx: the listener as RADE's line says (wide, AGC, NR off)


def _gui_log_lines(r, pattern):
    """r's GUI log lines matching pattern (grep's basic regex), None when unread"""
    try:
        out = oa.ssh(r, f"grep -a '{pattern}' /tmp/x6100_log.txt; true", 15)
    except (Refused, OSError):
        return None
    return [x.strip() for x in str(out).splitlines() if x.strip()]


def t_rade_rx(o, s, l):
    """RADE V1 received: an over made here with the RADE app's own encoder (src/freedv_tx.c and the real RADE library,
    tools/freedv_tx_test.c as tools/freedv_tx_test.sh builds it) from this computer's speech, a test call in its
    End-of-Over, played into s's transmitter through its TCI at 0.1 W (the X6100 at 1 W, RADE_W, l's ATT on for it;
    no hand mic needed: the app's Rec keeps its over in memory only, the stub's file never existed). l's RADE open (a TCI client on it, as RADE wants) on 14.236 USB,
    s following its dial and receiver: mid-over its screen reads SYNC with an SNR in dB, the lost and CPU rows (OCR);
    after it 'last over: <the call>' (a call not shown before the over); l's TCI audio is speech, not hiss: silent
    before the over, the speech's envelope matching what was said, its spectrum not flat, its timing the sent's (the
    envelope's best stretch within 2 %: RADE's vocoder makes its own pitch). No call decoded: the over again with l's
    ATT on, as its operator would on a strong signal (the X6100 read 97 %, SNR 2.6 dB and no call where the X6200
    read 23 % and 8.5 dB of a like signal, 2026-12-05); its ATT put back. The X6100's over sent again up to
    RADE_RX_AGAIN times more when its call did not read, the speech judged on the last. The listener's TCI speech
    running dry (its log) and the sender's longest wait between TCI frames are told with any jump in the speech"""
    S, L = o.r[s], o.r[l]
    res = {}
    rec = None
    try:
        from tones import TciRx
        with o.step("the RADE over made on this computer (say, src/freedv_tx.c, the RADE library)") as st:
            _rade_over(H.TEST_CALLS[s])                 # built and cached before anything is opened
            st.confirm(RADE_DIR)
        rec = TciRx(L.host)                             # RADE opens only with headphones, TCI or the browser there
        time.sleep(1.5)                                 # its audio started before the app looks for a client
        with o.step(f"{l}: RADE open, {s} on its dial and receiver") as st:
            o.changing += 1
            try:
                L.take_control()
                if L.state.get("pg") != "A" and (L.state.get("win") or "Sentry") == "Sentry":
                    bench.open_page(L, "A")
                t_open = time.time()
                L.send(f"open {RADE_ACTION}")
                try:
                    L.wait("the RADE window", lambda: oa.win(L).startswith("RADE"), 10)
                except Refused:
                    raise Refused(f"{l}: RADE did not open (it said {oc.msgs_since(L, t_open)[-3:]})")
                bench.settled(L, still=1.0, timeout=5.0)
                try:
                    bench.ensure(L, {"freq": F_RADE, "mode": 2})
                except Refused as e:                    # an app holding its dial: its own, an amateur one
                    o.st.ev(f"{l}: RADE kept its own dial ({e})", "radio")
                f, md = int(L.state.get("freq", 0)), int(L.state.get("mode", -1))
                bench.ensure(S, {"freq": f, "mode": md})
                # the receiver as the app's own line tells its operator: "Filter wide, AGC and NR off". The test left
                # what the test before it had: the X6100 on fast AGC read SNR 4.7 dB, no call, of a signal 79 dB up
                # (12-07)
                bench.ensure(L, RADE_RX)
            finally:
                o.changing -= 1
            o.pair_alike(ref=l)                         # s set as RADE left l's receiver
            res.update(freq=f, mode=md)
            st.confirm(f"{f / 1e6:.4f} MHz mode {md}")
        with o.step(f"{l}: its RADE screen before the over (the last over's call shown, if any)") as st:
            before = oa.ocr(oa.shot(o, L, "rade before the over"))
            if re.search(r"not built", before, re.I):
                raise Refused(f"{l}: RADE is not built into its image")
            digits = [H.TEST_CALLS[s][1]] + [d for d in "1234567890" if d != H.TEST_CALLS[s][1]]
            call = next((f"Q{d}TST" for d in digits if not (oa.ocr_has(before, "last over", f"Q{d}TST") or
                                                             oa.ocr_alike(before, f"last over Q{d}TST"))),
                        H.TEST_CALLS[s])
            res["call"] = call
            st.confirm(f"the over's call {call}")
        raw, secs, speech = _rade_over(call)
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", raw, f"root@{S.host}:/tmp/bench_rade.raw"],
                       check=True, timeout=60)
        got = {}
        att0 = L.state.get("att")
        dry0 = _gui_log_lines(L, "tci: RADE speech ran dry")

        def body(watch):
            with o.step(f"{s} plays the RADE over through its TCI ({secs:.1f} s, its call {call})") as st:
                def mid():
                    time.sleep(min(secs * 0.6, secs - 1.5))
                    got["mid"] = oa.shot(o, L, "rade mid-over")
                th = threading.Thread(target=mid, daemon=True)
                th.start()
                _, t0, t1 = bench.tci_send(S, None, max_s=secs + 3, watch=watch, file="/tmp/bench_rade.raw")
                th.join(30)
                got["t"] = (t0, t1)
                if watch.why:
                    raise Refused(watch.why)
                st.confirm(f"keyed {t1 - t0:.1f} s")
        w = RADE_W.get(s, H.W)
        res["w"] = w

        def one_over(label):
            with contextlib.ExitStack() as hot:
                if w >= 0.5 and not int(att0 or 0):     # 10 dB more than the 0.1 W that read 87 %: ATT on from the start
                    hot.enter_context(bench.apart({"att": (0, 1)}, f"rade-rx: {l}'s ATT on for {s}'s {w:g} W"))
                    hot.callback(lambda: bench.ensure(L, {"att": 0}))
                    bench.ensure(L, {"att": 1})
                H.over(o, s, l, f, md, label, body, w=w, pages=False)
        def call_seen(text):        # as the judge reads it: the OCR made Q1TST 'Q47ST' (12-07)
            return oa.ocr_has(text, "last over", call) or oa.ocr_alike(text, f"last over {call}")
        one_over("rade-rx")
        time.sleep(2.5)
        after = oa.ocr(oa.shot(o, L, "rade after the over"))
        # the X6100's End-of-Over call reads in about one over of two (RADE_RX_AGAIN): the same over again
        for i in range(RADE_RX_AGAIN.get(s, 0)):
            if call_seen(after):
                break
            res.setdefault("again_after", []).append(" ".join(after.split())[:80])
            one_over(f"rade-rx again {i + 1}")
            time.sleep(2.5)
            after = oa.ocr(oa.shot(o, L, f"rade after the over again {i + 1}"))
        lv = re.search(r"level\s*(\d+)\s*%", oa.ocr(got.get("mid")), re.I)
        res["level_pct"] = int(lv.group(1)) if lv else None
        # no call after the over: again with l's ATT on, as its operator would on a strong signal. The level's digits
        # read badly ('B 4' for 84, 12-05), so any miss tries it; the sender's own faults (time put in mid-over) stay
        if not call_seen(after) and not int(att0 or 0) and w < 0.5:
            res["first_after"] = " ".join(after.split())[:120]
            with bench.apart({"att": (int(att0 or 0), 1)}, f"rade-rx: {l}'s ATT on for the over again, no call "
                                                           f"decoded (its RADE input {res['level_pct']} %)"):
                try:
                    with o.step(f"no call decoded (input {res['level_pct']} %): {l}'s ATT on, the over again") as st:
                        bench.ensure(L, {"att": 1})
                        st.confirm("ATT on")
                    H.over(o, s, l, f, md, "rade-rx att", body, w=w, pages=False)
                    time.sleep(2.5)
                    after = oa.ocr(oa.shot(o, L, "rade after the over att"))
                    lv = re.search(r"level\s*(\d+)\s*%", oa.ocr(got.get("mid")), re.I)
                    res["level_pct_att"] = int(lv.group(1)) if lv else None
                finally:
                    bench.ensure(L, {"att": int(att0 or 0)})
        t0, t1 = got["t"]
        x, _ = rec.audio(t0 - 3.0, t1 + 4.0)
        pre, _ = rec.audio(t0 - 2.8, t0 - 0.3)
        res["wav"] = H.save_wav(o, x, f"rade_{s}_to_{l}_{time.strftime('%H%M%S')}.wav") if len(x) else None
        ref, ref_fs = _wav_read(speech)
        ref = ref[int(RADE_SKIP_S * ref_fs):]
        r_env, lag = _env_match(ref, ref_fs, x, TCI_FS)
        t_on, seg = _sounding(x, TCI_FS)                # the speech heard (digital silence round it)
        f0_sent, f0_heard = _f0(ref, ref_fs), _f0(seg, TCI_FS)
        rate = round(f0_heard / f0_sent, 3) if f0_sent and f0_heard else None
        scale, scale_r = _time_scale(ref, ref_fs, x, TCI_FS)
        last = re.search(r"last\s*over:?\s*([A-Z0-9/]{3,10})", after)
        slips = _slips(ref, ref_fs, seg, TCI_FS)
        # the sender's own count of the over's TCI audio (its longest wait between frames), the listener's TCI speech
        # running dry (silence put in while its decoder was late)
        sent = _gui_log_lines(S, "tci: over of .* ended")
        sent_log = sent[-1].split("tci: ")[-1][:200] if sent else None
        dry = _gui_log_lines(L, "tci: RADE speech ran dry")
        dry = [x.split("tci: ")[-1] for x in dry[len(dry0):]] if dry is not None and dry0 is not None else None
        mid_txt = oa.ocr(got.get("mid"))
        snr = re.search(r"(-?\d+[.,]\d)\s*d[B8]", mid_txt)
        res.update(env_r=r_env, lag_s=lag, flat=_flatness(seg, TCI_FS), speech_dbfs=_rms_db(seg),
                   speech_on_s=round(t_on, 2) if t_on is not None else None,
                   speech_s=round(len(seg) / TCI_FS, 2), sent_s=round(len(ref) / ref_fs + RADE_SKIP_S, 2),
                   f0_sent=f0_sent, f0_heard=f0_heard, pitch_ratio=rate, time_scale=scale, time_scale_r=scale_r,
                   last_read=last.group(1) if last else None,
                   slips=slips, sender_tci=sent_log, listener_dry=dry,
                   before_dbfs=_rms_db(pre), mid_sync=bool(re.search(r"\bSYNC\b", mid_txt)),
                   mid_searching=bool(re.search(r"searching", mid_txt, re.I)),
                   snr=snr.group(1) if snr else None,
                   rows=[w for w in ("input", "speech", "gaps", "decode", "synth") if oa.ocr_has(mid_txt, w)],
                   last_over=call_seen(after))
        bad = []
        if not res["mid_sync"] or res["mid_searching"]:
            bad.append(f"mid-over {l}'s RADE did not read SYNC (picture: {' '.join(mid_txt.split())[:100]!r})")
        if not res["snr"]:
            bad.append("mid-over no SNR in dB read")
        if not res["last_over"]:
            bad.append(f"after the over 'last over: {res['last_read']}', not {call}" if res["last_read"] else
                       f"after the over no 'last over: {call}' ({' '.join(after.split())[:100]!r})")
        if scale is None or abs(scale - 1) > RADE_RATE_TOL:
            bad.append(f"the speech heard x{scale} as long as the sent (its envelope's best fit, r {scale_r}; pitch "
                       f"{f0_heard} Hz against {f0_sent}): a sample rate off on its way out")
        if slips:
            bad.append(f"the speech heard jumps against the sent mid-over: {', '.join(f'{d:+.2f} s at {t} s' for t, d in slips)}"
                       f" into the speech (time {'put in' if slips[0][1] > 0 else 'lost'}; {l}'s TCI speech: "
                       f"{'; '.join(dry) if dry else 'never ran dry' if dry is not None else 'its log unread'}; "
                       f"{s}'s TCI: {sent_log})")
        elif r_env is None or r_env < RADE_ENV_R:
            bad.append(f"{l}'s TCI audio against the speech sent: {r_env} (at least {RADE_ENV_R} wanted)")
        if res["flat"] is None or res["flat"] > RADE_FLAT_MAX:
            bad.append(f"its spectrum's flatness {res['flat']} (speech under {RADE_FLAT_MAX}; hiss about 0.56)")
        if res["speech_dbfs"] is None or res["before_dbfs"] is None or \
                res["speech_dbfs"] - res["before_dbfs"] < RADE_QUIET_DB:
            bad.append(f"the TCI audio before the over {res['before_dbfs']} dBFS against the speech's "
                       f"{res['speech_dbfs']} (silence between overs wanted)")
        if bad:
            return False, "; ".join(bad), res
        return True, (f"{l} decoded {s}'s RADE over: SYNC, SNR {res['snr']} dB, 'last over: {call}'; its TCI audio "
                      f"speech ({res['speech_dbfs']} dBFS, silent before at {res['before_dbfs']}), the envelope "
                      f"{res['env_r']} of what was said, flatness {res['flat']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        if rec is not None:
            rec.close()
        try:
            ssh(S, "rm -f /tmp/bench_rade.raw")
        except (Refused, OSError, subprocess.SubprocessError):
            pass
        oa.home_both(o)


# ---- the remote's PTT: three minutes on the air at most (remote_server.c R4) ----

PANEL_LIMIT_S = 180.0       # remote_server.c PTT_LIMIT_MS
PANEL_WINDOW_S = (178.0, 184.0)     # the over's length the limit gives, the lease checked about each 100 ms
PANEL_KEY_MAX_S = 195.0     # the Watch's own key limit for this over: past it the bench lets go itself
PANEL_AFTER_S = 4           # the ended hold renewed this many times more: nothing keys again


def t_panel_3min(o, s, l):
    """Three minutes on the air at most whatever happens: a 3-minute key-down at 0.1 W is past the Watch's 16 s, the
    owner's word first (owner_ok_3min).
    With it: both on 14.200 USB, s on the classic screen at 0.1 W; the remote's PTT lease ('key PTT 1 HOLD') renewed
    every second: off the air at 180 s (178-184) with 'err ptt released: three minutes on the air', its TX meter frames
    ending there; the same hold renewed 4 s more keys nothing (an ended hold stays ended). The Watch lets go at 195 s
    if the radio does not"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_3min")):
        raise Refused("needs the owner's word: a 3-minute key-down at 0.1 W into the pads (owner_ok_3min)")
    S = o.r[s]
    res = {}
    try:
        oc.ensure_alike(o, oc.F_USB, 2, agc=2)
        oc.classic(S)
        with _session(o, "panel-3min", s, oc.F_USB, key_s=PANEL_KEY_MAX_S) as watch:
            with o.step(f"{s}: the PTT lease renewed each second at 0.1 W: off at {PANEL_LIMIT_S:.0f} s by the "
                        f"remote") as st:
                hold = o.hold()
                S.take_control()
                n0 = len(S.errs)
                t0 = time.time()
                S.send(f"key PTT 1 {hold}")
                S.wait("on the air", lambda: S.tx or watch.why, 4)
                t_on = S.tx_since or time.time()
                said_at = 0
                while S.tx and not watch.why and time.time() - t_on < PANEL_KEY_MAX_S:
                    S.send(f"key PTT 1 {hold}")
                    time.sleep(1.0)
                    if time.time() - t_on - said_at >= 30:
                        said_at = int(time.time() - t_on) // 30 * 30
                        o.st.ev(f"{s}: on the air {said_at} s of the remote's {PANEL_LIMIT_S:.0f}", "conf")
                if S.tx and not watch.why:
                    S.send("key PTT 0")
                    S.wait("off the air", lambda: not S.tx, 5)
                    raise Refused(f"{s} still on the air {PANEL_KEY_MAX_S:.0f} s into the over: the remote's "
                                  f"three minutes did not end it (the bench let go)")
                if watch.why:
                    raise Refused(watch.why)
                sp = oc.tx_spans(S, t0)
                t_off = sp[0][1] if sp and sp[0][1] else time.time()
                res["on_s"] = round(t_off - t_on, 1)
                res["errs"] = [e for e in S.errs[n0:] if "ptt" in e][-3:]
                time.sleep(1.5)
                res["meter_frames_after"] = len(oc.t_frames(S, t_off + 1.0, time.time()))
                t_r = time.time()
                for _ in range(PANEL_AFTER_S):          # the ended hold's renewals: nothing keys again
                    S.send(f"key PTT 1 {hold}")
                    time.sleep(1.0)
                res["rekeyed"] = len(oc.tx_spans(S, t_r))
                S.send("key PTT 0")
                res["errs"] = [e for e in S.errs[n0:] if "ptt" in e][-3:]
                st.confirm(f"on the air {res['on_s']} s; {res['errs']}")
        bad = []
        if not PANEL_WINDOW_S[0] <= res["on_s"] <= PANEL_WINDOW_S[1]:
            bad.append(f"on the air {res['on_s']} s ({PANEL_WINDOW_S[0]:.0f}-{PANEL_WINDOW_S[1]:.0f} wanted)")
        if not any("three minutes" in e for e in res["errs"]):
            bad.append(f"the remote said {res['errs']} ('ptt released: three minutes on the air' wanted)")
        if res["meter_frames_after"]:
            bad.append(f"{res['meter_frames_after']} TX meter frames after the over's end")
        if res["rekeyed"]:
            bad.append(f"the ended hold's renewals keyed it again ({res['rekeyed']} overs)")
        if bad:
            return False, "; ".join(bad), res
        return True, (f"{s} held by the remote's PTT lease: off after {res['on_s']} s with "
                      f"{next(e for e in res['errs'] if 'three minutes' in e)!r}; the ended hold keyed nothing"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            S.send("key PTT 0")
        except OSError:
            pass
        oc.home(o, S)


COVERS = {
    "qrss3-key-safety": (["qrss3-key-safety"], []),
    "js8-time-sync": (["js8-time-sync"], []),
    "rade-rx": (["rade-rx-decode"], []),
    "walkie-atu": (["app-walkie-atu-tune"], []),
    "iradio-tx": (["iradio-stops-on-tx"], []),
    "panel-3min": (["panel-ptt-3min"], []),
}

# (name, fn, est s, (sender, listener) by role names, "what"): the stubs' rows, their names and roles kept
SINGLES = [
    ("qrss3-key-safety", t_qrss3_key_safety, 150, ("B", "A"), "QRSS3's key let go on a crash: the GUI killed 3 s "
     "into a 9 s dash, the listener hears the carrier end at once, x6100_daemon starts the GUI again (the owner's "
     "word)"),
    ("js8-time-sync", t_js8_time_sync, 480, ("A", "B"), "JS8's Time Sync with the listener's clock 1 s ahead (NTP "
     "stopped): the drift takes the second back against a baseline, held: reset; clock and NTP put back (the owner's "
     "word)"),
    ("iradio-tx", t_iradio_tx, 150, ("A", "B"), "Internet radio stops on TX: the player ends within 3 s of the "
     "remote's PTT, 'Stopped', not resumed (the owner's OK for the internet)"),
    ("walkie-atu", t_walkie_atu, 120, ("A", "B"), "Walkie Talkie's ATU held tunes: the base's own carrier, its power "
     "read, within the pad's rating; the ATU and its network put back (the owner's word)"),
    ("rade-rx x6100>x6200", t_rade_rx, 150, ("A", "B"), "RADE: an over made with the app's own encoder played by "
     "TCI at 0.1 W, decoded: SYNC, SNR, 'last over', speech on the TCI audio"),
    # the X6100 listening too: rade-over x6200>x6100 found it in SYNC at 3.8 dB with its input 'too loud' and no
    # call (2026-12-05), the X6200 at 11 dB at 19 %: whether the X6100 decodes at all
    ("rade-rx x6200>x6100", t_rade_rx, 150, ("B", "A"), "RADE: an over made with the app's own encoder played by "
     "TCI at 0.1 W, decoded on the X6100: SYNC, SNR, 'last over', speech on the TCI audio"),
    ("panel-3min", t_panel_3min, 240, ("A", "B"), "three minutes on the air at most: the remote's held PTT off at "
     "180 s with its reason, the ended hold keys nothing (the owner's word)"),
]


def tests(Test, A, B):
    """orch's Test rows of this module (each on the test calls first, as orch_cable's)"""
    def on_calls(fn, s, l):
        def run(o):
            H.test_calls(o)
            return fn(o, s, l)
        return run
    out = []
    for name, fn, est, (sr, lr), what in SINGLES:
        s, l = (A if sr == "A" else B), (A if lr == "A" else B)
        out.append(Test(name, f"{s.upper()} TX, {l.upper()} RX", what, on_calls(fn, s, l), est))
    return out
