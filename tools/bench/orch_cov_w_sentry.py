"""The Sentry's features no test covered (2026-11-28, the coverage report's sentry-A/B/C/E/F/G/H/I, common, pool and
SCAN CFG areas, and the Scanner, Time Signal, WeFax, NAVTEX, JTTY and PSK features beside them): their orch tests,
each judging itself from the remote's state (pg, heard, play, muted, vol, bhz, bmode, bpre, bscan, ghz, garm, glamp,
sdr, alock, aheld), its settings by database name (cfg?: sentry_a_view, rtl_view, sentry_hear_a, sentry_hear_f,
rtl_vol, rtl_sql, rtl_gain, rtl_dev), the F keys as drawn (fkeys?), the radios' files and logs over SSH
(/mnt/gui_state.conf, /mnt/sentry_log.txt, /tmp/rtlspec.log, /mnt/wx_alerts.log, /mnt/meteor, /mnt/rtl_watch, the
SDRs on USB in sysfs) and the screen's words by OCR (the Sentry's OSD is drawn only: it reaches no remote message).

What each needs beyond the two radios and their RTL-SDR sticks:
  - a second SDR or the KrakenSDR on a HOST port, a HackRF/bladeRF on a radio's HOST, a GNS 5890, an antenna, the
    stick pulled out and back: someone at the radio (H.owner_gate("hands")), the banner saying what, the test waiting
    a few minutes for the radio to show it;
  - the HackRF on this computer cabled into the X6200's RTL-SDR (H.owner_gate("hackrf")): 70 cm only (433.920, 446.000
    MHz), minimum gain, through the bench's own gates (_hackrf_send: chain_gate("hackrf"), hackrf_gate, tx_log, a
    Watch on the X6200 holding the HackRF's stop);
  - Bluetooth devices (the Rii X1's touchpad and keys, headphones) and the GPS (H.owner_gate("bt"/"gps"));
  - a recording: the Meteor-M2-2 pass (the owner's download, never in the repository) for the LRPT replay;
  - over the cable at 0.1 W, one radio at a time, through orch's over(): EMERGENCY's stop on 14.300 USB, PSK's text
    scrolled back, a skewed WeFax chart straightened, A's mouse mark on a carrier, JTTY's CapsLock macro.

Signals the radios cannot hear here are replayed into an SDR daemon of the test's own in place of the GUI's
(x6x00-rtlspec -i, as orch_gmrs does): a SAME header on WX1, the Meteor pass on 137.900. The GUI starts its own daemon
again as soon as the replay ends. Nothing here transmits on either radio but the cable tests (role says TX); a test
that changes a setting, a file or a log puts it back (C LOG by C's own F2, or byte for byte from /mnt/bench_backups
over a planned GUI restart); every test ends with both radios on the Sentry's page A (home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import collections
import json
import os
import re
import subprocess
import tempfile
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py: orch_cov_w_sentry.H = sys.modules[__name__])

HEARD_X6200, HEARD_SDR, HEARD_BOTH, HEARD_OFF = 0, 1, 2, 3     # app_sentry.c HEAR_*: the state's heard
VIEW_RTL, VIEW_SPLIT, VIEW_X6200 = 0, 1, 2                      # sentry_a_view / rtl_view
USB, AM, NFM = 2, 6, 7
BACKUPS = "/mnt/bench_backups"
DAEMON = "/usr/bin/x6x00-rtlspec"
REPLAY_RATE = 2116800           # a replay daemon's rate (-s): 48 x 44.1 kHz, its audio chain's own; "s" is ignored
                                # by a replay (rtlspec.c), so the file is made at this rate
METEOR_SATS = (137100000, 137900000)
METEOR_REC = os.environ.get("X6X00_METEOR_REC",
                            os.path.join(bench.STATE, "meteor", "gqrx_20191103_133844_137900000_144000_fc.raw"))
METEOR_REC_HZ, METEOR_REC_FS = 137900000, 144000    # the recording's centre and rate (gqrx complex float32)
WX1 = 162550000


# ---- small helpers ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _err(e, res):
    """A refusal as the test's fail; the owner's gate (NOT RUN, never a fail) goes on up to the run"""
    if str(e).startswith("needs the owner's word"):
        raise e
    return False, str(e), res


def _st(r, k, d=None):
    v = r.state.get(k, d)
    try:
        return int(v)
    except (TypeError, ValueError):
        return v


def _cfg(r, name):
    return str(oa.cfg(r, name))


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _fk(r):
    """F1-F5 as drawn now (the remote's fkeys?), each on one line"""
    return [oa.flat(t) for t in oa.fkeys(r)[0]]


OSD_BOX = (130, 150, 670, 290)              # the Sentry's pop-up (VIEW: ..., its lines) over the spectrum


def _text(p, box=None):
    """A picture's words, read twice (inverted and stretched), upper case"""
    if not p:
        return ""
    return (oa.ocr(p, box, psm=11) + "\n" + oa.ocr(p, box, psm=6, stretch=True)).upper()


def _read(o, r, label, box=None):
    p = oa.shot(o, r, label)
    return p, _text(p, box)


def _banner_back(o, r):
    """The run's banner on r again (a test's own banner asked the owner something)"""
    with o.st.lock:
        if o.st.cur is not None:
            t = o.st.tests[o.st.cur]
            r.send(f"banner BENCH {t['name'].upper()} ({t['role'].upper()})"[:100])


def _until(fn, secs, step=0.2):
    """fn() till it is truthy, or secs: its last value"""
    end = time.time() + secs
    v = fn()
    while not v and time.time() < end:
        time.sleep(step)
        v = fn()
    return v


def _hold(r, key, secs=1.6):
    r.take_control()
    r.send(f"key {key} 1")
    time.sleep(secs)
    r.send(f"key {key} 0")
    time.sleep(0.4)


def _heard(r, h, secs=5):
    """The speaker given to h (set heard), read back"""
    r.take_control()
    r.send(f"set heard {h}")
    r.wait(f"heard {h}", lambda: r.state.get("heard") == h, secs)


def _restart(o, n, why, between="true"):
    import orch_cov_ui as ou
    return ou._restart(o, n, why, between)


def _diff(a, b, box, thr=40):
    import orch_cov_ui as ou
    return ou._diff(a, b, box, thr)


# ---- the SDRs on each radio's USB (sysfs, read only) and the owner's hands for the ones that are not there ----

SDR_LIST = r"""for d in /sys/bus/usb/devices/*; do [ -f $d/idVendor ] || continue
v=$(cat $d/idVendor); p=$(cat $d/idProduct)
case "$v:$p" in 0bda:2838|0bda:2832) k=RTL;; 1d50:6089) k=HACKRF;; 2cf0:5250|2cf0:5246|1d50:6066) k=BLADERF;;
04d8:f8e8) k=GNS;; 04d8:000a) k=MICRO;; *) continue;; esac
s=$(cat $d/serial 2>/dev/null); echo "$k ${s:--} ${d##*/}"; done; true"""


def _usb(r):
    """[(kind, serial, USB location)] of the SDRs and ADS-B receivers on r's USB: RTL, HACKRF, BLADERF, GNS, MICRO"""
    return [tuple(ln.split()[:3]) for ln in oa.ssh(r, SDR_LIST, 20).splitlines() if len(ln.split()) >= 3]


def _kinds(have, *kinds):
    return [x for x in have if x[0] in kinds]


def _need(o, n, ok, what, wait_s=240):
    """n's USB as ok(list) wants it: at once, else (the owner's hands) the banner asks for it and the test waits up to
    wait_s for it to show in sysfs. The list, or Refused"""
    r = o.r[n]
    have = _usb(r)
    if ok(have):
        return have
    H.owner_gate("hands", f"{what} on the {n.upper()}'s HOST port (found {[x[0] for x in have] or 'nothing'})")
    r.send(f"banner BENCH ASKS: {what.upper()} ON THIS RADIO'S HOST PORT"[:100])
    try:
        end = time.time() + wait_s
        while time.time() < end:
            time.sleep(5.0)
            have = _usb(r)
            if ok(have):
                time.sleep(8.0)         # the pool's look each second, the daemon's open
                return have
    finally:
        _banner_back(o, r)
    raise Refused(f"{n}: {what} not on its USB after {wait_s} s (found {[x[0] for x in have]})")


def _ask(o, r, words, cond, secs, what):
    """Someone at radio r (the owner's hands, gated by the caller) asked by the banner to do words; cond() waited for
    up to secs. Refused when it does not come"""
    r.send(f"banner BENCH ASKS: {words.upper()}"[:100])
    try:
        if not _until(cond, secs, 0.3):
            raise Refused(f"{r.name}: {what} did not come within {secs} s of the banner asking for it ({words})")
    finally:
        _banner_back(o, r)


def _sdr_ones(o):
    """The radios with an SDR on HOST (the state's sdr), the X6200 first: [(name, radio)]; none: Refused"""
    got = [(n, o.r[n]) for n in (H.B, H.A) if o.r[n].state.get("sdr") == 1]
    if not got:
        raise Refused("no SDR (an RTL-SDR stick) on either radio's HOST port: the state's sdr is 0 on both")
    return got


# ---- a replay in place of the GUI's SDR daemon (x6x00-rtlspec -i, as orch_gmrs's noise) ----

def _replay_on(o, n, path):
    """n's SDR daemon replaced by one replaying path (unsigned 8-bit I/Q at REPLAY_RATE, over and over) with the GUI's
    other settings: its pid. The GUI connects to it at once (the same socket name)"""
    import orch_gmrs as og
    r = o.r[n]
    pid, args = og._daemon_args(r.host)
    keep, skip = [], False
    for a in args:                      # its stick (-d, -K), its rate and a replay of before mean nothing here
        if skip:
            skip = False
            continue
        if a in ("-d", "-K", "-s", "-i"):
            skip = True
            continue
        keep.append(a)
    o.st.ev(f"{n}: its SDR daemon (pid {pid}) replaced by a replay of {os.path.basename(path)} (planned)", "radio")
    bench.ssh(r.host, f"kill {pid} && i=0; while kill -0 {pid} 2> /dev/null && [ $i -lt 200 ]; do usleep 20000; "
                      f"i=$((i + 1)); done; {DAEMON} -i {path} -s {REPLAY_RATE} {' '.join(keep)} < /dev/null "
                      f"> /dev/null 2>> /tmp/rtlspec.log", timeout=40)
    time.sleep(1.5)
    new, nargs = og._daemon_args(r.host)
    if new == pid or "-i" not in nargs:
        raise Refused(f"{n}: the replay did not take the GUI's daemon's place (running: {new} {' '.join(nargs)})")
    return new


def _replay_off(o, n, pid, path):
    import orch_gmrs as og
    try:
        return og._replay_off(o, n, pid)
    finally:
        bench.ssh(o.r[n].host, f"rm -f {path}", timeout=20)


def _upload(o, r, local, remote, timeout=900):
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{r.host}:{remote}"], check=True,
                   timeout=timeout)


def _b_centre(r, hz, secs=8.0):
    """B on hz (set bch, read back), then B's stick's centre as the GUI keeps it (gui_state s.rtlhz): the centre a
    replay's signal is placed against"""
    import suite_cover_b as cb
    r.send(f"set bch {hz}")
    r.wait(f"B on {hz}", lambda: int(r.state.get("bhz") or 0) == hz, 8)
    g = cb.gwait(r.host, lambda g: g.get("s.lhz") == hz and g.get("s.rtlhz"), secs)
    if g.get("s.lhz") != hz or not g.get("s.rtlhz"):
        raise Refused(f"{r.name}: B's channel and centre not in gui_state ({g.get('s.lhz')}, {g.get('s.rtlhz')})")
    return int(g["s.rtlhz"])


def _u8(z, peak=100.0):
    """complex samples (numpy) as unsigned 8-bit I/Q, their 99.9th percentile at peak"""
    import numpy as np
    s = np.percentile(np.abs(z), 99.9) or 1.0
    x = np.empty(2 * len(z), dtype=np.float32)
    x[0::2], x[1::2] = z.real * (peak / s), z.imag * (peak / s)
    return np.clip(np.round(x + 127.5), 0, 255).astype(np.uint8)


# ---- the HackRF on this computer into the X6200's RTL-SDR (70 cm, minimum gain), through the bench's own gates ----

HACKRF_FS = 2000000
HACKRF_OFF = 100000             # the signal this far over the HackRF's centre: its own DC spike out of the channel
HAM_70CM = (420000000, 450000000)


def _hackrf_iq(path, secs, fm_tone_hz=0, dev_hz=2500):
    """secs of a carrier HACKRF_OFF over the centre (or narrow FM with a tone) as signed 8-bit I/Q at HACKRF_FS"""
    import numpy as np
    with open(path, "wb") as f:
        for s0 in range(0, int(secs * HACKRF_FS), HACKRF_FS):
            t = (np.arange(s0, min(s0 + HACKRF_FS, int(secs * HACKRF_FS)))) / HACKRF_FS
            ph = 2 * np.pi * HACKRF_OFF * t
            if fm_tone_hz:
                ph += dev_hz / fm_tone_hz * np.sin(2 * np.pi * fm_tone_hz * t)
            z = np.exp(1j * ph) * 90.0
            out = np.empty(2 * len(z), dtype=np.int8)
            out[0::2], out[1::2] = np.round(z.real), np.round(z.imag)
            f.write(out.tobytes())


class _hackrf_send:
    """with _hackrf_send(o, label, hz, secs, fm_tone_hz=0): the HackRF on this computer sends a carrier (or narrow FM
    with a tone) on hz for secs into the hackrf profile's radio's RTL-SDR, minimum gain, the amplifier off. Only in the
    70 cm band, only with the owner's word on the HackRF's cable (bench.chain_gate "hackrf": 70 dB of pads at least)
    and bench.hackrf_gate; each sending in tx_log; a Watch on the profile's radio holds the HackRF's stop (bench's
    emergency stop kills it too). hackrf_transfer runs in the background while the block runs"""

    def __init__(self, o, label, hz, secs, fm_tone_hz=0, x=0):
        self.o, self.label, self.hz, self.secs, self.tone, self.x = o, label, hz, secs, fm_tone_hz, x
        self.hk = self.watch = self.path = None

    def __enter__(self):
        o = self.o
        p, total = bench.chain_gate(o.c, "hackrf")
        bench.hackrf_gate(self.x)
        if not HAM_70CM[0] <= self.hz <= HAM_70CM[1]:
            raise Refused(f"the HackRF sends only in the 70 cm band here, not on {self.hz}")
        os.makedirs(os.path.join(bench.STATE, "cache"), exist_ok=True)
        fd, self.path = tempfile.mkstemp(prefix="hackrf_", suffix=".s8", dir=os.path.join(bench.STATE, "cache"))
        os.close(fd)
        _hackrf_iq(self.path, self.secs, self.tone)
        to = o.r[p["to"]]
        bench.tx_log({"who": "hackrf", "to": p["to"], "f": self.hz, "x": self.x, "secs": self.secs,
                      "what": f"orch: {self.label}"})
        o.st.ev(f"the HackRF sends on {self.hz / 1e6:.3f} MHz, -x {self.x}, {total} dB of pads, {self.secs} s "
                f"({self.label})", "radio")
        self.hk = subprocess.Popen(["hackrf_transfer", "-t", self.path, "-f", str(self.hz - HACKRF_OFF), "-s",
                                    str(HACKRF_FS), "-a", "0", "-p", "0", "-x", str(self.x)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.watch = bench.Watch([to], o.c, hackrf=self.hk, label=self.label)
        time.sleep(0.6)
        return self

    def done(self, secs=None):
        """The HackRF's file sent to its end (or secs more), then stopped"""
        end = time.time() + (secs if secs is not None else self.secs + 5)
        while self.hk.poll() is None and time.time() < end and not self.watch.why:
            time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            if self.watch:
                self.watch.close()
            if self.hk and self.hk.poll() is None:
                self.hk.kill()
                self.hk.wait(5)
        finally:
            if self.path:
                try:
                    os.remove(self.path)
                except OSError:
                    pass
        if self.watch and self.watch.why:
            raise Refused(f"the watch stopped the HackRF: {self.watch.why}")
        return False


# ---- C LOG kept (a stopping style or a scan may log a signal): put back by C's own F2 ----

def _c_kept(r):
    import suite_cover_b as cb
    return cb.log_text(r.host)


def _c_back(o, n, r, before, said):
    import suite_air_c as ac
    import suite_cover_b as cb
    o.changing += 1
    try:
        r.send(f"set freq {cb.quiet_hz(r)}")        # no lock on A while C LOG is put back
        time.sleep(1.5)
        got = []
        ok = ac.c_log_back(r, r.host, before, got)
        said.extend(got)
        if not ok:
            said.append(f"{n}: C LOG NOT as found")
        return ok
    finally:
        o.changing -= 1


# ======== A and B: F3 VIEW (sentry-ab-f3-view) ========

def _view_one(o, n, r):
    out = {}
    with oa.cfg_kept(r, {"sentry_a_view": VIEW_X6200, "sentry_hear_a": 0}):
        bench.open_page(r, "A")
        time.sleep(1.0)
        _heard(r, HEARD_X6200)
        labels = []
        for want in (VIEW_SPLIT, VIEW_RTL):
            bench.tap(r, "F3")
            oa.wait_cfg(r, f"A's VIEW {want}", lambda v, w=want: str(v) == str(w), "sentry_a_view", 4)
            time.sleep(0.8)
            labels.append(_fk(r)[2])
            if want == VIEW_SPLIT:              # each half its own word: the X6200 HEARD, the SDR MUTED/SQUELCHED
                _, t = _read(o, r, f"{n} A split")
                words = set(re.findall(r"HEARD|MUTED|SQUELCHED", t))
                out["split"] = sorted(words)
                if "HEARD" not in words or not words & {"MUTED", "SQUELCHED"}:
                    raise Refused(f"{n}: A in SPLIT reads {sorted(words)} on its halves (HEARD and MUTED/SQUELCHED "
                                  f"wanted: {' '.join(t.split())[:140]!r})")
        out["A F3"] = labels
        if not re.search(r"SPLIT", labels[0], re.I) or not re.search(r"RTL|HACKRF|BLADERF", labels[1], re.I):
            raise Refused(f"{n}: A's F3 read {labels} (View: Split, then View: RTL<n> wanted)")
        r.take_control()
        r.send("knob main 1")                   # tuning A from the SDR's view alone: SPLIT again, said
        p = oa.shot(o, r, f"{n} A tuned in the SDR's view")
        oa.wait_cfg(r, "A's VIEW back to SPLIT", lambda v: str(v) == str(VIEW_SPLIT), "sentry_a_view", 4)
        # the pop-up's heading alone, its colon: F3's label and the pop-up's own text say 'VIEW RTL' too (12-05)
        t = _text(p, OSD_BOX)
        said = bool(re.search(r"VIEW\s?[:;]\s?SPLIT", t))
        out["A tuned"] = "VIEW: SPLIT said" if said else "no OSD read"
        if not said:
            raise Refused(f"{n}: A tuned in the SDR's view went SPLIT, no 'VIEW: SPLIT' read "
                          f"({' '.join(t.split())[:140]!r})")
    bhz0 = int(r.state.get("bhz") or 0)
    with oa.cfg_kept(r, {"rtl_view": VIEW_RTL, "sentry_hear_f": 1}):
        try:
            bench.open_page(r, "B")
            time.sleep(1.0)
            _heard(r, HEARD_SDR)
            for want in (VIEW_SPLIT, VIEW_X6200):
                bench.tap(r, "F3")
                oa.wait_cfg(r, f"B's VIEW {want}", lambda v, w=want: str(v) == str(w), "rtl_view", 4)
                time.sleep(0.6)
            out["B F3"] = _fk(r)[2]
            r.take_control()
            r.send("knob main 1")               # tuning B from the X6200's view alone: the SDR's view, said
            p = oa.shot(o, r, f"{n} B tuned in the X6200's view")
            oa.wait_cfg(r, "B's VIEW back to the SDR's", lambda v: str(v) == str(VIEW_RTL), "rtl_view", 4)
            t = _text(p, OSD_BOX)
            # the pop-up's heading alone, its colon (F3's label says 'VIEW RTL0' too); RTL0 read 'RIL' (12-05)
            if not re.search(r"VIEW\s?[:;]\s?(R[TI1][L1I]|HACKRF|BLADERF)", t):
                raise Refused(f"{n}: B tuned in the X6200's view went to the SDR's, no 'VIEW: RTL<n>' read "
                              f"({' '.join(t.split())[:140]!r})")
            out["B tuned"] = "VIEW: RTL<n> said"
        finally:
            if bhz0 and r.state.get("pg") == "B":
                r.send(f"set bch {bhz0}")
    return out


def t_view_f3(o):
    """On each radio with an SDR (both at once, the dials declared apart for the VFO's clicks): A's F3 from the
    X6200's view alone goes SPLIT (each half saying HEARD/MUTED/SQUELCHED) then the SDR's alone (sentry_a_view 2, 1, 0;
    F3 reads View: Split, View: RTL<n>); a VFO click there puts SPLIT back, its OSD 'VIEW: SPLIT'. B's F3 from the
    SDR's view to the X6200's alone (rtl_view 0, 1, 2); a VFO click there puts the SDR's back, 'VIEW: RTL<n>'. Views,
    LISTEN and B's channel put back as found"""
    res = {}
    heard0 = {n: r.state.get("heard") for n, r in o.r.items()}
    try:
        _sdr_ones(o)
        if len(_sdr_ones(o)) < 2:
            raise Refused(f"an SDR on only {[n for n, _ in _sdr_ones(o)]}: both radios' B wanted")
        with o.step("both: A's F3 SPLIT, the SDR's view, tuned: SPLIT; B's F3 to the X6200's, tuned: the SDR's") as s:
            with bench.apart({"freq": bench.STEPPED}, "view-f3: a VFO click on each radio's A and B"):
                res = oa.each(o, lambda n, r: _view_one(o, n, r), wait=90)
            s.confirm(str(res))
        return True, f"F3 VIEW and tuning back to SPLIT / the SDR's on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            for n, r in o.r.items():
                if heard0.get(n) in (0, 1, 2, 3):
                    r.send(f"set heard {heard0[n]}")
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== B: its SDR's picture (sentry-b-spectrum) ========

RATE_OF = {"RTL": 2381400, "HACKRF": 2646000, "BLADERF": 2646000}
def _span_read(p):
    """TUNED's dim second line ('2.0 MHZ / 100K'), its pixels lifted to white first: (the span read, what it may be).
    The slashed zero reads 4, 8, 9, @ or O and an 8 reads 0 ('2.0' read '2.4', '1.8' read '1.0', 12-05)"""
    from PIL import Image
    if not p:
        return None, []
    lifted = p + ".lift.png"
    Image.open(p).convert("L").crop((205, 96, 398, 124)).point(lambda v: 255 if v > 30 else 0).save(lifted)
    try:
        sp = oa.ocr(lifted, psm=6, scale=3).upper()
    finally:
        os.remove(lifted)
    m = re.search(r"\b([12])[.,]([0-9OIL@])\s*MH[Z2]", sp)
    if not m:
        return None, []
    d = m.group(2).replace("O", "0").replace("@", "0").replace("I", "1").replace("L", "1")
    ds = {d} | ({"0"} if d in "489" else set()) | ({"8"} if d == "0" else set())
    return float(f"{m.group(1)}.{d}"), [float(f"{m.group(1)}.{x}") for x in ds]


RANGE_OF = {"RTL": (24000000, 1766000000), "HACKRF": (1000000, 6000000000), "BLADERF": (70000000, 6000000000)}


def t_b_receiver(o):
    """Page B on each radio with an SDR: the title HF/VHF/UHF SPECTRUM, RECEIVER naming the model (RTL0 R820T,
    HACKRF ONE, BLADERF), TUNED's span 1.8-2.2 MHz (5/6 of the rate), /tmp/rtlspec.log's 'Exact sample rate is:' the
    device's (RTL 2381400, HackRF/bladeRF 2646000); B's channel asked past the device's range (20 MHz, 1.9 GHz for an
    RTL) stays inside it. B's channel put back"""
    res = {}
    try:
        ones = _sdr_ones(o)
        oa.page_both(o, "B")
        for n, r in ones:
            out = res[n] = {}
            with o.step(f"{n}: page B's title, RECEIVER, TUNED's span, the rate in the daemon's log") as s:
                time.sleep(1.5)
                kinds = [k for k, _, _ in _kinds(_usb(r), "HACKRF", "BLADERF", "RTL")]
                kind = "HACKRF" if "HACKRF" in kinds else "BLADERF" if "BLADERF" in kinds else "RTL"
                p, t = _read(o, r, f"{n} page B")
                miss = []
                if not oa.ocr_has(t, "HF/VHF/UHF SPECTRUM"):
                    miss.append("the title HF/VHF/UHF SPECTRUM")
                # RECEIVER's model line alone (the line under it says HEARD: RTL0 too): an RTL by its tag, RTL<n>
                # (the owner, 11-16: a single stick is RTL0; its slashed 0 read A or H) and its tuner, which reads too
                # loosely to judge (R820T as RE2ZHT); a HackRF or bladeRF by name. Up to 12-05 'RTL-SDR' was wanted
                mline = " ".join(oa.ocr(p, box=(14, 78, 194, 98), psm=7, scale=k, stretch=st).upper()
                                 for k, st in ((3, False), (4, False), (3, True)))
                model = {"RTL": r"[RP][TI1]L\s?[0-9O@AHBGUQ]", "HACKRF": r"HACKRF\s*ONE", "BLADERF": r"BLADE\s?RF"}[kind]
                if not re.search(model, mline):
                    miss.append(f"RECEIVER's {kind} model ({' '.join(mline.split())[:40]!r})")
                span, alike = _span_read(p)
                if span is None or not any(1.8 <= v <= 2.2 for v in alike):
                    miss.append(f"TUNED's span 1.8-2.2 MHz (read {span})")
                rate = RATE_OF[kind]
                said = oa.ssh(r, f"grep -c 'Exact sample rate is: {rate}' /tmp/rtlspec.log; true").strip()
                if kind == "RTL" and not (said.isdigit() and int(said) > 0):
                    miss.append(f"'Exact sample rate is: {rate}' in /tmp/rtlspec.log")
                out.update(kind=kind, span=span, rate_lines=said)
                if miss:
                    raise Refused(f"{n}: page B reads no {miss} ({' '.join(t.split())[:160]!r})")
                s.confirm(f"{kind}, span {span} MHz, rate {rate} in the log ({said} lines)")
            with o.step(f"{n}: B's channel asked outside the {kind}'s range stays inside it") as s:
                lo, hi = RANGE_OF[kind]
                bhz0 = int(r.state.get("bhz") or 0)
                got = {}
                try:
                    for ask in (lo - 4000000, hi + 140000000):
                        if ask <= 0:
                            continue
                        r.send(f"set bch {ask}")
                        time.sleep(2.5)
                        got[ask] = int(r.state.get("bhz") or 0)
                finally:
                    if bhz0:
                        r.send(f"set bch {bhz0}")
                out["range"] = got
                bad = {a: b for a, b in got.items() if b and not lo <= b <= hi}
                if bad:
                    raise Refused(f"{n}: B's channel went past the {kind}'s {lo}-{hi} Hz: {bad}")
                s.confirm(f"asked {list(got)}: B on {list(got.values())}, inside {lo}-{hi}")
        return True, f"B's picture on each SDR radio: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== VOL: the X6200's on A, the stick's on B (sentry-per-radio-volume) ========

def _vol_turn(r, d, get, others):
    """The VOL knob turned d clicks till get() changes: (before, after). A turn that moved another of VOL's functions
    (squelch, RF gain: others {name: (get, put)}) is put back and VOL pressed for the next function, three times"""
    for _ in range(4):
        b, ob = get(), {k: g() for k, (g, _) in others.items()}
        r.take_control()
        r.send(f"knob vol {d}")
        time.sleep(1.2)
        a = get()
        if a != b:
            return b, a
        for k, (g, put) in others.items():
            if g() != ob[k]:
                put(ob[k])
        bench.tap(r, "VOL")
        time.sleep(1.0)
    raise Refused(f"{r.name}: the VOL knob never moved what it should (it stayed {get()})")


def _vol_one(o, n, r):
    out = {}
    v0, rv0 = int(r.state.get("vol") or 0), _cfg(r, "rtl_vol")
    sql0, rfg0 = int(r.state.get("sql") or 0), int(r.state.get("rfg") or 0)
    rs0, rg0 = _cfg(r, "rtl_sql"), _cfg(r, "rtl_gain")
    try:
        bench.open_page(r, "A")
        time.sleep(0.8)
        a = _vol_turn(r, 2, lambda: int(r.state.get("vol") or 0),
                      {"sql": (lambda: int(r.state.get("sql") or 0), lambda v: bench.ensure(r, {"sql": v})),
                       "rfg": (lambda: int(r.state.get("rfg") or 0), lambda v: bench.ensure(r, {"rfg": v}))})
        out["A"] = f"vol {a[0]} -> {a[1]}"
        vol_a = a[1]
        bench.open_page(r, "B")
        time.sleep(0.8)
        b = _vol_turn(r, 3, lambda: _cfg(r, "rtl_vol"),
                      {"rtl_sql": (lambda: _cfg(r, "rtl_sql"), lambda v: bench.cfg_set(r, "rtl_sql", v)),
                       "rtl_gain": (lambda: _cfg(r, "rtl_gain"), lambda v: bench.cfg_set(r, "rtl_gain", v))})
        out["B"] = f"rtl_vol {b[0]} -> {b[1]}, the X6200's vol {r.state.get('vol')}"
        if int(r.state.get("vol") or 0) != vol_a:
            raise Refused(f"{n}: VOL on B moved the X6200's volume too ({vol_a} -> {r.state.get('vol')})")
        time.sleep(0.5)
        p = oa.shot(o, r, f"{n} B legend")
        who, _ = oa._vol_said(oa.ocr(p, oa.LEGEND_BOX, scale=4, psm=7, stretch=True)) if p else (None, None)
        out["B legend"] = who
        if not who or not re.match(r"RT|HACK|BLADE", str(who)):
            raise Refused(f"{n}: B's legend names {who!r} for VOL, not the stick (VOL: RTL<n> VOLUME n)")
        bench.open_page(r, "A")
        time.sleep(0.8)
        if int(r.state.get("vol") or 0) != vol_a:
            raise Refused(f"{n}: back on A the X6200's volume is {r.state.get('vol')}, left at {vol_a}")
        out["A again"] = f"vol {vol_a} as left"
    finally:
        bench.ensure(r, {"vol": v0, "sql": sql0, "rfg": rfg0})
        for k, v in (("rtl_vol", rv0), ("rtl_sql", rs0), ("rtl_gain", rg0)):
            if _cfg(r, k) != v:
                bench.cfg_set(r, k, v)
    return out


def t_vol_per_radio(o):
    """On each radio with an SDR in turn: on A two VOL clicks move the X6200's volume (vol); on B three move the
    stick's (rtl_vol) and leave the X6200's as it was, B's legend naming the stick ('VOL: RTL0 VOLUME n'); back on A
    the X6200's is as left. VOL's function found by what moves (a press steps VOLUME, SQL, RF GAIN); every level put
    back"""
    res = {}
    try:
        for n, r in _sdr_ones(o):
            with o.step(f"{n}: VOL on A the X6200's, on B the stick's") as s:
                res[n] = _vol_one(o, n, r)
                s.confirm(str(res[n]))
        return True, f"VOL is each screen's own radio's: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== B: Meteor-M LRPT through a replay of a real pass (sentry-b-meteor-lrpt) ========

def _meteor_file(local, centre, secs=75, start_s=150):
    """secs of the recording from start_s, resampled to REPLAY_RATE (147/10 of 144 kS/s) and moved to sit at 137.900
    MHz against the GUI's centre, as unsigned 8-bit I/Q. Pieces of a second, overlapped: 300 MB written"""
    import numpy as np
    from scipy.signal import resample_poly
    off = METEOR_REC_HZ - centre
    pad = 2000
    n_in = METEOR_REC_FS
    with open(local, "wb") as f:
        k = 0
        for s0 in range(start_s * n_in, (start_s + secs) * n_in, n_in):
            a = max(0, s0 - pad)
            x = np.fromfile(METEOR_REC, dtype=np.complex64, count=n_in + 2 * pad, offset=a * 8)
            if len(x) < n_in:
                break
            y = resample_poly(x, 147, 10)
            lead = (s0 - a) * 147 // 10
            y = y[lead: lead + REPLAY_RATE]
            t = (np.arange(len(y)) + k) / REPLAY_RATE
            k += len(y)
            f.write(_u8(y * np.exp(2j * np.pi * off * t)).tobytes())


def _meteor_one(o, n, r):
    out = {}
    remote = "/mnt/bench_meteor.u8"
    pngs0 = set(oa.ssh(r, "ls /mnt/meteor 2>/dev/null; true").split())
    bhz0 = int(r.state.get("bhz") or 0)
    pid = None
    with oa.cfg_kept(r, {"rtl_view": VIEW_RTL}):
        try:
            with o.step(f"{n}: B on 137.900, the pass made for its centre and put on the radio") as s:
                bench.open_page(r, "B")
                centre = _b_centre(r, 137900000)
                local = os.path.join(o.st.run_dir, f"meteor_{n}.u8")
                _meteor_file(local, centre)
                _upload(o, r, local, remote)
                os.remove(local)
                s.confirm(f"centre {centre}, {remote}")
            with o.step(f"{n}: the replay in the daemon's place: METEOR's line with LOCK and LINES") as s:
                pid = _replay_on(o, n, remote)
                t, end = "", time.time() + 90
                while time.time() < end:
                    time.sleep(6.0)
                    _, t = _read(o, r, f"{n} meteor line", (0, 220, 800, 300))
                    if re.search(r"METEOR", t) and re.search(r"LOCK", t) and re.search(r"LINES", t):
                        break
                out["line"] = " ".join(t.split())[:160]
                if not (re.search(r"METEOR", t) and re.search(r"LOCK", t) and re.search(r"LINES", t)):
                    raise Refused(f"{n}: no METEOR line with LOCK and LINES in 90 s ({out['line']!r})")
                s.confirm(out["line"])
            with o.step(f"{n}: F3 held: the next view (each channel grey), its OSD") as s:
                p0 = oa.shot(o, r, f"{n} meteor before F3")
                r.take_control()
                r.send("key F3 1")
                time.sleep(1.4)
                p1, t = _read(o, r, f"{n} meteor F3 held")
                r.send("key F3 0")
                moved = _diff(p0, p1, (10, 60, 790, 230)) if p0 and p1 else 0
                out["F3"] = {"osd": bool(re.search(r"METEOR\W+(CHANNEL|COLOUR)", t)), "moved": round(moved, 3)}
                if not out["F3"]["osd"] and moved < 0.02:
                    raise Refused(f"{n}: F3 held changed no view (no 'METEOR: CHANNEL n', the picture {moved:.1%})")
                s.confirm(str(out["F3"]))
            with o.step(f"{n}: the pass's pictures saved in /mnt/meteor (each minute while they come)") as s:
                new = _until(lambda: [f for f in oa.ssh(r, "ls /mnt/meteor 2>/dev/null; true").split()
                                      if f not in pngs0 and f.endswith("-rgb.png")], 150, 5.0)
                out["saved"] = new
                if not new:
                    raise Refused(f"{n}: no new meteor-*-rgb.png in /mnt/meteor in 150 s")
                s.confirm(str(new))
        finally:
            if pid:
                _replay_off(o, n, pid, remote)
            else:
                oa.ssh(r, f"rm -f {remote}")
            mine = [f for f in oa.ssh(r, "ls /mnt/meteor 2>/dev/null; true").split() if f not in pngs0]
            if mine:
                oa.ssh(r, "cd /mnt/meteor && rm -f " + " ".join(mine))
            if bhz0 and r.state.get("pg") == "B":
                r.send(f"set bch {bhz0}")
    return out


def t_b_meteor(o):
    """B on 137.900 on each radio with an SDR: 75 s of a real Meteor-M2-2 pass (the owner's recording METEOR_REC,
    gqrx complex float 144 kS/s, never in the repository) resampled here to the replay's rate and placed against B's
    centre, replayed into an SDR daemon of the test's own (x6x00-rtlspec -i) in the GUI's: B's METEOR line says LOCK
    and LINES, F3 held shows the next view (its OSD), the pass's -rgb.png saved in /mnt/meteor. The test's pictures,
    the replay and its file taken away, the GUI's daemon back, B's channel and view as found"""
    res = {}
    try:
        if not os.path.exists(METEOR_REC):
            # the owner's to fetch: NOT RUN till it is there, not a FAIL (orch.py: 'needs the owner's word')
            raise Refused(f"needs the owner's word: the Meteor-M2-2 pass recording at {METEOR_REC} (gqrx complex "
                          f"float32, 144 kS/s at 137.9 MHz: the owner's download, private use only, never in the "
                          f"repository; or X6X00_METEOR_REC)")
        for n, r in _sdr_ones(o):
            res[n] = _meteor_one(o, n, r)
        return True, f"Meteor LRPT from a replayed pass: {res}", res
    except (Refused, subprocess.SubprocessError, OSError) as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== B: a NOAA Weather Radio SAME header on WX1 (sentry-b-weather-alerts) ========

SAME_BAUD, SAME_MARK, SAME_SPACE = 520.8333, 2083.3333, 1562.5
SAME_DEV = 3000.0               # the tones' FM deviation, Hz


def _same_header():
    """A Required Weekly Test from a test sender, now: ZCZC-WXR-RWT-000000+0015-JJJHHMM-Q1TST/NW-"""
    return "ZCZC-WXR-RWT-000000+0015-" + time.strftime("%j%H%M", time.gmtime()) + "-Q1TST/NW-"


def _same_file(local, centre, header):
    """The header three times (16 bytes of 0xAB first, LSB first, AFSK), a second between, FM at WX1 against the
    GUI's centre, as unsigned 8-bit I/Q at REPLAY_RATE (48 x 44.1 kHz), written a second at a time"""
    import numpy as np
    fs_a = 44100
    bits = []
    for ch in bytes([0xAB] * 16) + header.encode():
        bits += [(ch >> k) & 1 for k in range(8)]
    spb = fs_a / SAME_BAUD
    idx = np.minimum((np.arange(int(len(bits) * spb)) / spb).astype(int), len(bits) - 1)
    f_inst = np.where(np.array(bits)[idx] == 1, SAME_MARK, SAME_SPACE)
    burst = np.sin(2 * np.pi * np.cumsum(f_inst) / fs_a)
    quiet = np.zeros(fs_a)
    audio = np.concatenate([quiet, burst, quiet, burst, quiet, burst, quiet, quiet, quiet])
    up = REPLAY_RATE // fs_a                                        # 48
    off = WX1 - centre
    ph0, k = 0.0, 0
    with open(local, "wb") as f:
        for a0 in range(0, len(audio), fs_a):
            a = np.repeat(audio[a0:a0 + fs_a], up)
            t = (np.arange(len(a)) + k) / REPLAY_RATE
            ph = 2 * np.pi * off * t + ph0 + 2 * np.pi * SAME_DEV * np.cumsum(a) / REPLAY_RATE
            ph0 = ph[-1] - 2 * np.pi * off * t[-1]
            k += len(a)
            z = np.exp(1j * ph) * 60.0
            out = np.empty(2 * len(z), dtype=np.uint8)
            out[0::2] = np.clip(np.round(z.real + 127.5), 0, 255)
            out[1::2] = np.clip(np.round(z.imag + 127.5), 0, 255)
            f.write(out.tobytes())


def _wx_one(o, n, r):
    out = {}
    remote = "/tmp/bench_same.u8"
    bhz0 = int(r.state.get("bhz") or 0)
    pid = None
    header = _same_header()
    with oa.file_kept(r, "/mnt/wx_alerts.log"):
        try:
            with o.step(f"{n}: B on WX1 (162.550), a SAME header made for its centre, replayed in the daemon's place"):
                bench.open_page(r, "B")
                centre = _b_centre(r, WX1)
                local = os.path.join(o.st.run_dir, f"same_{n}.u8")
                _same_file(local, centre, header)
                _upload(o, r, local, remote, 120)
                os.remove(local)
                lines0 = int(oa.ssh(r, "cat /mnt/wx_alerts.log 2>/dev/null | wc -l").strip() or 0)
                pid = _replay_on(o, n, remote)
            with o.step(f"{n}: /mnt/wx_alerts.log gains the header; every title says WX ALERT") as s:
                got = _until(lambda: [x for x in oa.ssh(r, f"tail -n +{lines0 + 1} /mnt/wx_alerts.log 2>/dev/null; "
                                                           f"true").splitlines() if "RWT" in x], 45, 2.0)
                out["log"] = got[-1][-90:] if got else None
                if not got:
                    raise Refused(f"{n}: /mnt/wx_alerts.log gained no RWT line in 45 s")
                titles = {}
                for pg in ("B", "A", "C"):
                    bench.open_page(r, pg)
                    seen = False
                    for _ in range(3):          # it blinks each second
                        p, t = _read(o, r, f"{n} title {pg}", (0, 0, 800, 54))
                        # the first line alone too, and X read as A or K ('WA ALERT' on page B, 12-05)
                        t += "\n" + oa.ocr(p, box=(60, 4, 740, 26), psm=7, scale=3).upper()
                        if re.search(r"W[XAK]\s*ALERT", t):
                            seen = True
                            break
                        time.sleep(0.6)
                    titles[pg] = seen
                out["titles"] = titles
                if not all(titles.values()):
                    raise Refused(f"{n}: WX ALERT in the titles of {titles}")
                s.confirm(f"{out['log']!r}; WX ALERT on {list(titles)}")
        finally:
            if pid:
                _replay_off(o, n, pid, remote)
            else:
                oa.ssh(r, f"rm -f {remote}")
            if bhz0:
                bench.open_page(r, "B")
                r.send(f"set bch {bhz0}")
    # the alert stays in every title 15 minutes: the GUI restarted to forget it (the log already put back)
    _restart(o, n, "sentry-b-wx-alert: the test's weekly test forgotten")
    return out


def t_b_wx_alert(o):
    """On each radio with an SDR: B on NOAA WX1, a SAME Required Weekly Test from a test sender (Q1TST/NW, area
    000000) made here as FM AFSK three times and replayed into an SDR daemon of the test's own in the GUI's place:
    /mnt/wx_alerts.log gains it and the titles of B, A and C say WX ALERT. The log put back byte for byte, the
    replay gone, B's channel as found, the GUI restarted (planned) so the 15 minutes' alert is forgotten"""
    res = {}
    try:
        for n, r in _sdr_ones(o):
            res[n] = _wx_one(o, n, r)
        return True, f"a SAME header decoded on WX1 and shown: {res}", res
    except (Refused, subprocess.SubprocessError, OSError) as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== B: two SDRs or more: the question, the numbering, F4 held turning (sentry-b-multi-sdr-choice,
#          sentry-b-f4-hold-sdr-roll) ========

def _two_sdrs(have):
    return len(_kinds(have, "RTL", "HACKRF", "BLADERF")) >= 2


def t_b_sdr_choice(o):
    """On the X6200 with two SDRs or more on HOST (the KrakenSDR's five RTLs, or two sticks: asked of the owner when
    not there): rtl_dev's chosen set forgotten (0), page B asks once '<N> SDRS HERE TUNE B'S CHANNEL ... WHICH?' with
    each RTL's 'SN <serial>, USB <location>' as sysfs has them; the push keeps the open one; B again: not asked. F4
    held, the VFO one click, F4 let go: the OSD 'B: RTL<k>' while held, then the daemon's log 'RTL<k> of <N>' (it opens
    that one) and the title's tag RTL<k>; rolled back the same way. rtl_dev put back"""
    import suite_cover_b as cb
    res = {}
    n = H.B
    r = o.r[n]
    have = _need(o, n, _two_sdrs, "a second SDR (the KrakenSDR on its own power, or two sticks)")
    try:
        with oa.cfg_kept(r, {"rtl_dev": 0}):
            with o.step(f"{n}: page B asks which SDR, each RTL by its serial and USB place") as s:
                bench.open_page(r, "A")
                time.sleep(1.0)
                bench.open_page(r, "B")
                time.sleep(3.5)
                p, t = _read(o, r, f"{n} b which sdr")
                m = re.search(r"(\d)\s*SDRS\s*HERE.*WHICH", " ".join(t.split()))
                rtls = _kinds(have, "RTL")
                seen = [sn for _, sn, loc in rtls if sn != "-" and sn in t.replace(" ", "")]
                res["box"] = {"n": m.group(1) if m else None, "serials seen": len(seen), "rtls": len(rtls)}
                if not m or (rtls and not seen):
                    raise Refused(f"{n}: B's question not read ({' '.join(t.split())[:160]!r}; serials on USB "
                                  f"{[x[1] for x in rtls]})")
                bench.tap(r, "MFK")             # the open one kept
                time.sleep(1.5)
                bench.open_page(r, "A")
                time.sleep(1.0)
                bench.open_page(r, "B")
                time.sleep(3.0)
                _, t2 = _read(o, r, f"{n} b again")
                if re.search(r"SDRS\s*HERE", t2):
                    raise Refused(f"{n}: B asked again for the same set")
                s.confirm(str(res["box"]))
            with o.step(f"{n}: F4 held and the VFO one click: 'B: RTL<k>'; let go: the daemon opens it") as s:
                log0 = int(oa.ssh(r, "wc -l < /tmp/rtlspec.log").strip() or 0)
                r.take_control()
                r.send("key F4 1")
                time.sleep(1.3)
                r.send("knob main 1")
                time.sleep(0.4)
                _, t = _read(o, r, f"{n} f4 held turned")
                r.send("key F4 0")
                m = re.search(r"B\W{0,3}(RT[L1I]\s?(\d)|HACKRF|BLADERF)", t)
                res["held"] = m.group(0) if m else None
                if not m:
                    raise Refused(f"{n}: no 'B: <SDR>' while F4 was held and turned ({' '.join(t.split())[:140]!r})")
                opened = _until(lambda: re.findall(r"RTL(\d) of (\d)", oa.ssh(
                    r, f"tail -n +{log0 + 1} /tmp/rtlspec.log; true")), 20, 1.0)
                res["opened"] = opened[-1] if opened else None
                if m.group(2) and (not opened or opened[-1][0] != m.group(2)):
                    raise Refused(f"{n}: chose RTL{m.group(2)}, the daemon's log opened {opened}")
                time.sleep(2.0)
                _, t = _read(o, r, f"{n} b after roll", (0, 0, 800, 54))
                res["title"] = " ".join(t.split())[:80]
                s.confirm(f"{res['held']}, the daemon opened {res['opened']}")
            with o.step(f"{n}: rolled back to the first") as s:
                r.send("key F4 1")
                time.sleep(1.3)
                r.send("knob main -1")
                time.sleep(0.4)
                r.send("key F4 0")
                time.sleep(4.0)
                s.confirm("F4 held, the VFO back one click")
        return True, f"B's SDR question and F4's roll: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        cb.gstate(r.host)
        oa.home_both(o)


# ======== B: watch channels (sentry-b-watch-channels) ========

def _procs(r, name):
    """How many of r's processes are name (ps: the radios have no pgrep)"""
    out = oa.ssh(r, f"ps w | grep -c '[{name[0]}]{name[1:]}'; true").strip()
    return int(out) if out.isdigit() else 0


def _watch_pids(r):
    return [ln.split()[0] for ln in oa.ssh(r, "ps w | grep '[x]6x00-rtlspec -W' ; true").splitlines() if ln.strip()]


def t_b_watch_refused(o):
    """On each radio with one SDR only (B holds it): F4 held on B (no turn) asks a watch channel: the OSD 'NO RTL FREE',
    no watch daemon (x6x00-rtlspec -W) started and /mnt/rtl_watch as found. A radio with a spare RTL is the Kraken
    test's (sentry-b-watch-kraken)"""
    res = {}
    try:
        oa.page_both(o, "B")
        for n, r in _sdr_ones(o):
            if len(_kinds(_usb(r), "RTL")) > 1:
                res[n] = "a spare RTL here: the watch itself is sentry-b-watch-kraken's"
                continue
            with o.step(f"{n}: F4 held on B with no spare RTL: NO RTL FREE, nothing started") as s:
                with oa.file_kept(r, "/mnt/rtl_watch"):
                    before = oa.ssh(r, "cat /mnt/rtl_watch 2>/dev/null; true")
                    r.take_control()
                    r.send("key F4 1")
                    time.sleep(1.6)
                    r.send("key F4 0")
                    time.sleep(0.5)
                    _, t = _read(o, r, f"{n} no rtl free")
                    time.sleep(2.0)
                    pids, after = _watch_pids(r), oa.ssh(r, "cat /mnt/rtl_watch 2>/dev/null; true")
                res[n] = {"osd": bool(re.search(r"NO\s*RTL\s*FREE", t)), "daemons": pids, "file same": after == before}
                if not res[n]["osd"] or pids or after != before:
                    raise Refused(f"{n}: F4 held with no spare RTL: {res[n]} ({' '.join(t.split())[:120]!r})")
                s.confirm(str(res[n]))
        return True, f"a watch refused with no spare RTL: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_b_watch_kraken(o):
    """On the X6200 with a spare RTL behind a powered hub (the KrakenSDR: asked of the owner when not there): B on WX1,
    F4 held without a turn: a watch daemon (x6x00-rtlspec -W, from RTL4 down) starts, /tmp/rtlspec-w0.log written,
    /mnt/rtl_watch holds 162550000, B's WATCH line and every title's 'W 162.550' tag read; F4 held again: the daemon
    gone, the channel out of the file. /mnt/rtl_watch and B's channel put back"""
    res = {}
    n = H.B
    r = o.r[n]
    _need(o, n, lambda h: len(_kinds(h, "RTL")) >= 2, "the KrakenSDR (a spare RTL behind its powered hub)")
    bhz0 = int(r.state.get("bhz") or 0)
    try:
        with oa.file_kept(r, "/mnt/rtl_watch"):
            with o.step(f"{n}: B on WX1, F4 held: a watch daemon, its log, /mnt/rtl_watch, the WATCH line, 'W 162.550'"
                        ) as s:
                bench.open_page(r, "B")
                r.send(f"set bch {WX1}")
                r.wait("B on WX1", lambda: int(r.state.get("bhz") or 0) == WX1, 8)
                _hold(r, "F4", 1.6)
                pids = _until(lambda: _watch_pids(r), 12, 1.0)
                logw = oa.ssh(r, "ls /tmp/rtlspec-w*.log 2>/dev/null; true").split()
                kept = oa.ssh(r, "cat /mnt/rtl_watch 2>/dev/null; true")
                time.sleep(2.0)
                _, t = _read(o, r, f"{n} watch on")
                res["on"] = {"daemons": pids, "logs": logw, "kept": str(WX1) in kept,
                             "watch line": bool(re.search(r"WATCH", t)), "tag": bool(re.search(r"W\s*162[.,]55", t))}
                if not pids or not logw or WX1 and str(WX1) not in kept or not res["on"]["tag"]:
                    raise Refused(f"{n}: the watch on WX1: {res['on']} ({' '.join(t.split())[:140]!r})")
                s.confirm(str(res["on"]))
            with o.step(f"{n}: F4 held again: the watch gone") as s:
                _hold(r, "F4", 1.6)
                gone = _until(lambda: not _watch_pids(r), 12, 1.0)
                kept = oa.ssh(r, "cat /mnt/rtl_watch 2>/dev/null; true")
                res["off"] = {"gone": bool(gone), "kept": str(WX1) in kept}
                if not gone or str(WX1) in kept:
                    raise Refused(f"{n}: the watch not let go: {res['off']}")
                s.confirm(str(res["off"]))
        return True, f"a watch channel on a spare RTL, then dropped: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for pid in _watch_pids(r):
            o.st.ev(f"{n}: a watch daemon {pid} left by the test: F4 held on B again", "bad")
            _hold(r, "F4", 1.6)
            break
        if bhz0:
            bench.open_page(r, "B")
            r.send(f"set bch {bhz0}")
        oa.home_both(o)


# ======== B with the HackRF's carrier: the SNR meter, the squelch opening, F1's scan stopping (sentry-b-snr-meter,
#          sentry-b-squelch-gain, sentry-b-f1-scan) ========

def _snr_read(o, r, label):
    """B's SNR meter as drawn ('+13.7 DB'), the number or None"""
    _, t = _read(o, r, label)
    m = re.search(r"([+-]\s?\d{1,2}[.,]\d)\s*DB", t)
    return float(m.group(1).replace(" ", "").replace(",", ".")) if m else None


def _style_to(r, word, secs=12):
    """SCAN CFG (from B) F1 Style stepped till it reads word: the label it had"""
    import suite_cover_b as cb
    cb.cfg_open(r, "B")
    first = _fk(r)[0]
    for _ in range(7):
        if word.upper() in _fk(r)[0].upper():
            break
        bench.tap(r, "F1")
        time.sleep(0.8)
    got = _fk(r)[0]
    cb.cfg_close(r)
    if word.upper() not in got.upper():
        raise Refused(f"{r.name}: SCAN CFG's Style never read {word} ({got!r})")
    return first.split(":", 1)[-1].strip()


def t_b_hackrf(o):
    """The X6200's B with the HackRF on this computer cabled into its RTL-SDR (the owner's word): B on 433.920 NFM,
    heard, its squelch 10 dB: SQUELCHED and the SNR meter near 0; the HackRF's carrier there at minimum gain: rtl_over
    over 10 dB, the SNR meter over +10 DB, HEARD; gone: back under, SQUELCHED. Then SCAN CFG's style SCANNER (A put on
    its quiet dial: no lock there), B on 70 CM, F1: B steps (bscan 1, its channel moving) and with the carrier on
    433.920 stops there, and C LOG gains a 433.92 row. Style, squelch, channel, A's dial and C LOG put back"""
    H.owner_gate("hackrf", "the HackRF's cable into the X6200's RTL-SDR (B's stick), 70 cm at minimum gain")
    n = H.B
    r = o.r[n]
    res, said = {}, []
    if r.state.get("sdr") != 1:
        return False, f"{n}: no SDR on its HOST port (sdr 0)", res
    bhz0, sql0, heard0 = int(r.state.get("bhz") or 0), _cfg(r, "rtl_sql"), r.state.get("heard")
    before = _c_kept(r)
    style0 = None
    f0 = int(r.state.get("freq") or 0)
    try:
        with o.step(f"{n}: B on 433.920 NFM, heard, squelch 10: SQUELCHED, the SNR near 0") as s:
            bench.open_page(r, "B")
            r.send("set bch 433920000")
            r.wait("B on 433.920 NFM", lambda: int(r.state.get("bhz") or 0) == 433920000 and
                   r.state.get("bmode") == "NFM", 8)
            _heard(r, HEARD_SDR)
            bench.cfg_set(r, "rtl_sql", 10)
            time.sleep(2.0)
            q0 = _num(_cfg(r, "rtl_over"), 0.0)
            _, t = _read(o, r, f"{n} b squelched")
            snr0 = _snr_read(o, r, f"{n} snr quiet")
            res["quiet"] = {"over": q0, "snr": snr0, "squelched": "SQUELCHED" in t}
            if q0 >= 8 or "SQUELCHED" not in t:
                raise Refused(f"{n}: 433.920 not quiet before the HackRF ({res['quiet']})")
            s.confirm(str(res["quiet"]))
        with o.step(f"{n}: the HackRF's carrier on 433.920: over 10 dB, SNR over +10 DB, HEARD; then back") as s:
            with _hackrf_send(o, "sentry-b-hackrf: B's squelch and SNR", 433920000, 10) as hk:
                time.sleep(3.0)
                q1 = _num(_cfg(r, "rtl_over"), 0.0)
                snr1 = _snr_read(o, r, f"{n} snr carrier")
                _, t = _read(o, r, f"{n} b heard")
                res["carrier"] = {"over": q1, "snr": snr1, "heard": bool(re.search(r"HEARD", t)) and
                                  "SQUELCHED" not in t}
                hk.done()
            time.sleep(2.5)
            q2 = _num(_cfg(r, "rtl_over"), 0.0)
            _, t = _read(o, r, f"{n} b after")
            res["after"] = {"over": q2, "squelched": "SQUELCHED" in t}
            if q1 < 10 or (snr1 is not None and snr1 < 10) or not res["carrier"]["heard"]:
                raise Refused(f"{n}: with the carrier {res['carrier']}")
            if q2 >= 8 or not res["after"]["squelched"]:
                raise Refused(f"{n}: after the carrier {res['after']}")
            s.confirm(f"{res['carrier']}; after {res['after']}")
        with o.step(f"{n}: SCANNER, B on 70 CM, F1: B steps; the carrier: it stops on 433.920, C LOG gains it") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             f"sentry-b-hackrf: {n}'s A on its quiet dial while the style stops on signals"):
                import suite_air_c as ac
                import suite_cover_b as cb
                o.changing += 1
                try:
                    r.send(f"set freq {cb.quiet_hz(r)}")
                    time.sleep(1.0)
                    style0 = _style_to(r, "SCANNER")
                    bench.open_page(r, "B")
                    bench.cfg_set(r, "rtl_sql", 0)
                    # no signal: B's F1 from 446.000 steps the band a picture at a time (its centre moving)
                    r.send("set bch 446000000")
                    r.wait("B on 446.000 (70 CM)", lambda: int(r.state.get("bhz") or 0) == 446000000, 8)
                    c0 = cb.gwait(r.host, lambda g: g.get("s.lhz") == 446000000, 6).get("s.rtlhz")
                    bench.tap(r, "F1")
                    r.wait("B's scan", lambda: r.state.get("bscan") == 1, 5)
                    pre = r.state.get("bpre")
                    hops = cb.gwait(r.host, lambda g: g.get("s.rtlhz") not in (None, c0), 12).get("s.rtlhz") != c0
                    bench.tap(r, "F1")
                    r.wait("B's scan off", lambda: r.state.get("bscan") == 0, 5)
                    # the carrier on 433.920: from 432.000 the scan's next picture holds it, and it stops there
                    r.send("set bch 432000000")
                    r.wait("B on 432.000", lambda: int(r.state.get("bhz") or 0) == 432000000, 8)
                    rows0 = len(ac.log_rows(r.host))
                    with _hackrf_send(o, "sentry-b-hackrf: B's F1 scan stops", 433920000, 14) as hk:
                        time.sleep(1.0)
                        bench.tap(r, "F1")
                        stop = _until(lambda: abs(int(r.state.get("bhz") or 0) - 433920000) <= 12500, 11, 0.2)
                        held = bool(stop) and not _until(
                            lambda: abs(int(r.state.get("bhz") or 0) - 433920000) > 12500, 2.5, 0.2)
                        hk.done(3)
                    logged = _until(lambda: any(abs(hz - 433920000) <= 25000 for hz, _, _ in
                                                ac.log_rows(r.host)), 75, 5.0)
                    res["scan"] = {"preset": pre, "stepped": bool(hops), "stopped on 433.920": bool(stop),
                                   "held": held, "C LOG": bool(logged), "rows before": rows0}
                finally:
                    if r.state.get("bscan"):
                        bench.open_page(r, "B")
                        bench.tap(r, "F1")
                    o.changing -= 1
            if not (hops and stop and logged):
                raise Refused(f"{n}: B's F1 scan with the carrier: {res['scan']}")
            s.confirm(str(res["scan"]))
        return True, f"B's squelch, SNR and scan with the HackRF's carrier: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            if style0:
                try:
                    _style_to(r, style0)
                except Refused as e:
                    said.append(str(e))
            bench.open_page(r, "B")
            if _cfg(r, "rtl_sql") != sql0:
                bench.cfg_set(r, "rtl_sql", sql0)
            if bhz0:
                r.send(f"set bch {bhz0}")
            if heard0 in (0, 1, 2, 3):
                r.send(f"set heard {heard0}")
            _c_back(o, n, r, before, said)
            if f0:
                bench.ensure(r, {"freq": f0})
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== B's squelch and gain with no signal: SQUELCHED, the gain's steps, kept over a restart
#          (sentry-b-squelch-gain, in part) ========

# The daemon's test hook: with this file there, the NFM channel listened to logs its power each second (dBFS of the
# stick's samples, its gain as set) in its log. B's picture levels itself to the noise after a gain step (the floor is
# looked for again, app_sentry.c), so a step shows in the stick's own level, not in the picture's (12-05)
RTL_LEVEL_FLAG, RTL_LOG = "/tmp/rtl_level", "/tmp/rtlspec.log"


def _log_size(r):
    try:
        return int((oa.ssh(r, f"wc -c < {RTL_LOG} 2>/dev/null || echo 0").strip() or "0").split()[0])
    except ValueError:
        return 0


def _stick_levels(r, since, hz):
    """The daemon's 'level' lines for the channel at hz logged after byte since of its log: [dBFS, ...]"""
    out = oa.ssh(r, f"tail -c +{since + 1} {RTL_LOG} 2>/dev/null; true")
    return [float(m.group(1)) for m in re.finditer(r"level (-?\d+(?:\.\d+)?) dBFS at (\d+\.\d+) MHz", out)
            if abs(float(m.group(2)) * 1e6 - hz) < 2000]


def _gain_figure(p, g):
    """SIGNALS' dim second line reads the gain g (tenths of dB, as rtl_gain; under 0 AUTO), its pixels lifted first"""
    from PIL import Image
    if not p:
        return False
    lifted = p + ".lift.png"
    Image.open(p).convert("L").crop((604, 98, 794, 122)).point(lambda v: 255 if v > 30 else 0).save(lifted)
    try:
        t = " ".join(oa.ocr(lifted, psm=7, scale=sc).upper() for sc in (3, 4))
    finally:
        os.remove(lifted)
    gi = int(_num(g, -1))
    return oa.ocr_alike(t, "GAIN AUTO" if gi < 0 else f"GAIN {gi / 10:.1f}")


def t_b_sql_gain(o):
    """On each radio with an SDR, receive only: B heard on a quiet channel, VOL to its squelch (a press) and turned
    to 10: rtl_sql 10, SQUELCHED in B's half; VOL to RF GAIN and turned: rtl_gain through the stick's steps, SIGNALS'
    GAIN figure and the stick's own level (the daemon's dBFS of the channel) moving with it (B's picture levels
    itself to the noise again); the GUI restarted (planned): rtl_gain as set, B's channel kept. Squelch, gain,
    LISTEN and the knob's function put back"""
    res = {}
    try:
        for n, r in _sdr_ones(o):
            out = res[n] = {}
            sql0, gain0, heard0 = _cfg(r, "rtl_sql"), _cfg(r, "rtl_gain"), r.state.get("heard")
            bhz0 = int(r.state.get("bhz") or 0)
            try:
                with o.step(f"{n}: B heard on a quiet channel, VOL's squelch to 10: SQUELCHED") as s:
                    bench.open_page(r, "B")
                    _heard(r, HEARD_SDR)    # rtl_over is "" while the stick is not listened to (12-05)
                    quiet, overs = None, {}
                    for hz in (446100000, 433500000, 151500000, 470100000, 446150000, 433700000):
                        r.send(f"set bch {hz}")
                        r.wait(f"B on {hz}", lambda hz=hz: int(r.state.get("bhz") or 0) == hz, 8)
                        time.sleep(1.5)
                        got = []            # rtl_over keeps the last channel's figure till the stick's picture
                        for _ in range(8):  # covers the new one: several reads, the last ones judged
                            got.append(_num(_cfg(r, "rtl_over"), 99))
                            time.sleep(0.5)
                        overs[hz / 1e6] = got
                        if sorted(got[-4:])[1] < 6:
                            quiet = hz
                            break
                    if not quiet:
                        raise Refused(f"{n}: no quiet channel for B (each over 6 dB: {overs})")
                    _heard(r, HEARD_SDR)
                    bench.cfg_set(r, "rtl_sql", 0)
                    _vol_turn(r, 10, lambda: _cfg(r, "rtl_sql"),
                              {"rtl_vol": (lambda: _cfg(r, "rtl_vol"), lambda v: bench.cfg_set(r, "rtl_vol", v)),
                               "rtl_gain": (lambda: _cfg(r, "rtl_gain"), lambda v: bench.cfg_set(r, "rtl_gain", v))})
                    if int(_num(_cfg(r, "rtl_sql"))) < 10:
                        bench.cfg_set(r, "rtl_sql", 10)
                    time.sleep(1.5)
                    _, t = _read(o, r, f"{n} b squelched")
                    out["squelch"] = {"rtl_sql": _cfg(r, "rtl_sql"), "SQUELCHED": "SQUELCHED" in t}
                    if "SQUELCHED" not in t:
                        raise Refused(f"{n}: squelch {out['squelch']} on a quiet channel, no SQUELCHED "
                                      f"({' '.join(t.split())[:140]!r})")
                    s.confirm(str(out["squelch"]))
                with o.step(f"{n}: VOL's RF GAIN turned: rtl_gain steps, B's GAIN figure and the stick's level "
                            f"move") as s:
                    oa.ssh(r, f"touch {RTL_LEVEL_FLAG}")
                    k0 = _log_size(r)
                    time.sleep(4.5)
                    p0 = oa.shot(o, r, f"{n} b gain before")
                    lv0 = _stick_levels(r, k0, quiet)
                    g = _vol_turn(r, -6, lambda: _cfg(r, "rtl_gain"),
                                  {"rtl_vol": (lambda: _cfg(r, "rtl_vol"), lambda v: bench.cfg_set(r, "rtl_vol", v)),
                                   "rtl_sql": (lambda: _cfg(r, "rtl_sql"), lambda v: bench.cfg_set(r, "rtl_sql", v))})
                    time.sleep(2.0)                     # the step reaches the stick
                    k1 = _log_size(r)
                    time.sleep(4.5)
                    p1 = oa.shot(o, r, f"{n} b gain after")
                    lv1 = _stick_levels(r, k1, quiet)
                    oa.ssh(r, f"rm -f {RTL_LEVEL_FLAG}")
                    m0 = round(sum(lv0) / len(lv0), 1) if lv0 else None
                    m1 = round(sum(lv1) / len(lv1), 1) if lv1 else None
                    fig = (_gain_figure(p0, g[0]), _gain_figure(p1, g[1]))
                    out["gain"] = {"rtl_gain": g, "dBFS": (m0, m1), "figure": fig}
                    if not fig[1]:
                        raise Refused(f"{n}: the gain {g[0]} -> {g[1]}, B's SIGNALS did not read "
                                      f"'GAIN {int(_num(g[1], -1)) / 10:.1f} DB' ({out['gain']})")
                    if m0 is None or m1 is None:
                        raise Refused(f"{n}: the stick's channel level not logged at {quiet} ({RTL_LEVEL_FLAG}: "
                                      f"{len(lv0)} before, {len(lv1)} after)")
                    if m0 - m1 < 1.0:
                        raise Refused(f"{n}: the gain {g[0]} -> {g[1]} left the stick's level as it was "
                                      f"({m0} -> {m1} dBFS)")
                    s.confirm(str(out["gain"]))
                with o.step(f"{n}: the GUI restarted: rtl_gain and B's channel kept") as s:
                    g1 = _cfg(r, "rtl_gain")
                    _restart(o, n, "sentry-b-sql-gain: B's gain kept over a restart")
                    bench.open_page(r, "B")
                    time.sleep(2.0)
                    out["restart"] = {"rtl_gain": (g1, _cfg(r, "rtl_gain")), "bhz": r.state.get("bhz")}
                    if _cfg(r, "rtl_gain") != g1 or int(r.state.get("bhz") or 0) != quiet:
                        raise Refused(f"{n}: over the restart {out['restart']} (B was on {quiet})")
                    s.confirm(str(out["restart"]))
            finally:
                o.changing += 1
                try:
                    oa.ssh(r, f"rm -f {RTL_LEVEL_FLAG}")
                    if r.state.get("pg") != "B":
                        bench.open_page(r, "B")
                    for k, v in (("rtl_sql", sql0), ("rtl_gain", gain0)):
                        if _cfg(r, k) != v:
                            bench.cfg_set(r, k, v)
                    if bhz0:
                        r.send(f"set bch {bhz0}")
                    if heard0 in (0, 1, 2, 3):
                        r.send(f"set heard {heard0}")
                finally:
                    o.changing -= 1
        return True, f"B's squelch shut on a quiet channel, its gain moved the figure and the stick's level and was kept: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== A stick pulled out and back (sentry-stick-hotplug) ========

def t_stick_hotplug(o):
    """The owner at the X6200 (hands): page B, the stick heard; asked by the banner to pull B's RTL-SDR out (never the
    hub's power): RECEIVER says why (NO SDR ON USB), the speaker's choice unchanged (heard 1); asked to plug it back:
    the stick there again within a minute (sdr 1, RECEIVING), heard still 1, play 1 again"""
    n = H.B
    r = o.r[n]
    res = {}
    if r.state.get("sdr") != 1:
        return False, f"{n}: no SDR on its HOST port to pull", res
    H.owner_gate("hands", f"B's RTL-SDR on the {n.upper()} pulled out and plugged back (never the hub's power)")
    heard0 = r.state.get("heard")
    try:
        with o.step(f"{n}: page B, the stick heard") as s:
            bench.open_page(r, "B")
            _heard(r, HEARD_SDR)
            r.wait("play mode", lambda: int(r.state.get("play") or 0) == 1, 5)
            s.confirm("heard 1, play 1")
        with o.step(f"{n}: pulled out: RECEIVER says why, heard unchanged") as s:
            _ask(o, r, "pull B's RTL-SDR stick out of the HOST port now (not the hub's power)",
                 lambda: r.state.get("sdr") == 0, 180, "the stick gone (sdr 0)")
            time.sleep(2.0)
            _, t = _read(o, r, f"{n} stick out")
            res["out"] = {"heard": r.state.get("heard"), "reason": bool(re.search(r"NO\s*SDR\s*ON\s*USB|NOTHING|"
                                                                                  r"WAITING|OPENING", t))}
            if r.state.get("heard") != HEARD_SDR or not res["out"]["reason"]:
                raise Refused(f"{n}: the stick out: {res['out']} ({' '.join(t.split())[:140]!r})")
            s.confirm(str(res["out"]))
        with o.step(f"{n}: plugged back: there again, heard and played") as s:
            _ask(o, r, "plug B's RTL-SDR stick back into the HOST port now", lambda: r.state.get("sdr") == 1, 180,
                 "the stick back (sdr 1)")
            r.wait("play 1 again", lambda: int(r.state.get("play") or 0) == 1, 15)
            time.sleep(2.0)
            _, t = _read(o, r, f"{n} stick back")
            res["back"] = {"heard": r.state.get("heard"), "receiving": "RECEIVING" in t or "HEARD" in t}
            if r.state.get("heard") != HEARD_SDR:
                raise Refused(f"{n}: the stick back, heard {r.state.get('heard')}")
            s.confirm(str(res["back"]))
        return True, f"the stick out and back changed nothing of what is heard: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if heard0 in (0, 1, 2, 3):
            r.send(f"set heard {heard0}")
        oa.home_both(o)


# ======== C LOG seeded: RDS names the FM entry, F4 SCAN steps the entries (c-log-fm-rds-name, c-log-f4-scan) ========

C_SEED_HZ = (14260000, 14290000, 14320000)      # 20 m USB, quiet on the cable with neither radio sending
# where the radio hears the air (the X6100's antenna), three of these that are quiet when the test starts
# (_quiet_seeds), 20 m away from the calling frequencies: 14.230 (SSTV's) measured quiet at the start on 12-05 and
# held C's scan past 150 s twice when a picture began (by design: C's scan stays while an entry talks)
C_SEED_MORE = (14130000, 14140000, 14160000, 14170000, 14190000, 14210000, 14250000, 14270000, 14280000, 14310000,
               14335000, 14345000)
RDS_FM = (107.9, 97.1, 92.3, 99.7, 106.7, 94.7, 104.9)
SEED_KEEP = f"{BACKUPS}/sentry_log.cov"


def _rds_now(r, timeout=3.0):
    """The remote's "rds?" (RDS on the stick's channel): {hz, pi, ps, seq}, {} from a GUI without it"""
    t0 = time.time()
    r.send("rds?")
    while time.time() - t0 < timeout:
        with r.lock:
            got = [x for at, x in list(r.lines) if at >= t0 - 0.05 and x.startswith("rds {")]
        if got:
            return json.loads(got[-1][4:])
        time.sleep(0.05)
    return {}


RDS_STEADY_S = 12.0      # the GUI's RDS_STEADY_MS (10 s) and the polls' second


def _call_in(t):
    """The GUI's call_in: a call sign as a word of its own in an RDS PS (K or W and two or three letters, not followed
    by a digit), "" none. Under RBDS (the Americas) one names a C entry at once"""
    i = 0
    while i < len(t):
        n = 0
        while i + n < len(t) and "A" <= t[i + n] <= "Z":
            n += 1
        if n in (3, 4) and t[i] in "KW" and not (i + n < len(t) and t[i + n].isdigit()):
            return t[i:i + n]
        i += n or 1
        while i < len(t) and t[i] in " -./":
            i += 1
    return ""


def _strongest_fm(r, out=None):
    """B on each of RDS_FM, its level over the noise (rtl_over, which is "" while the stick is not listened to: B
    heard meanwhile, the speaker put back): the strongest's Hz and level. Then the three strongest over 10 dB listened
    to up to 60 s each, the first whose RDS would name a C entry by the GUI's rule (g_rds_take: the same PS for
    RDS_STEADY_MS, or a call sign among its words) taken instead: the X6100's strongest (a weak station scrolling
    its name) gave a PS within 45 s but none that held 10 s, so C kept no name in 240 s (12-05). None: the
    strongest (out gets whether each would name)"""
    best = (None, -99.0)
    levels = []
    bench.open_page(r, "B")
    heard0 = r.state.get("heard")
    _heard(r, HEARD_SDR)
    try:
        for f in RDS_FM:
            hz = int(round(f * 1e6))
            r.send(f"set bch {hz}")
            try:
                r.wait(f"B on {f}", lambda hz=hz: int(r.state.get("bhz") or 0) == hz, 8)
            except Refused:
                continue
            time.sleep(1.5)
            got = []                # the last channel's figure kept till the picture covers this one
            for _ in range(4):
                got.append(_num(_cfg(r, "rtl_over"), -99.0))
                time.sleep(0.5)
            lv = sorted(got[-3:])[1]
            levels.append((lv, hz))
            if lv > best[1]:
                best = (hz, lv)
        said = {}
        for lv, hz in sorted(levels, reverse=True)[:3]:
            if lv <= 10:
                break
            r.send(f"set bch {hz}")
            t0, name, last, since = time.time(), "", None, 0.0
            while time.time() - t0 < 60 and not name:
                d = _rds_now(r)
                if not d:
                    break                   # a GUI without "rds?": the strongest, as before
                ps = d.get("ps", "").strip().upper() if int(d.get("hz") or 0) == hz else ""
                if ps != last:
                    last, since = ps, time.time()
                if ps and (_call_in(ps) or time.time() - since >= RDS_STEADY_S):
                    name = ps
                time.sleep(1.0)
            said[hz / 1e6] = bool(name)     # whether a name came, not the name (a station's own)
            if name:
                best = (hz, lv)
                break
        if out is not None:
            out["rds heard"] = said
    finally:
        if heard0 in (0, 1, 2, 3) and heard0 != HEARD_SDR:
            _heard(r, heard0)
    return best


def _quiet_seeds(r, want=3, most_db=4.0):
    """want frequencies of C_SEED_HZ and C_SEED_MORE (in that order) where r's own picture shows nothing within 1.6
    kHz of the dial (the spectrum feed's top bin over its +-25 kHz median, 1.5-4 s after the retune, under most_db):
    [(hz, dB)] of those taken, then the rest heard. Fewer than want quiet: the quietest"""
    import statistics
    got = []
    for f in C_SEED_HZ + C_SEED_MORE:
        r.send(f"set freq {f}")
        r.send(f"set mode {USB}")
        t = time.time()
        time.sleep(4.0)
        rows = [(cen, wid, v) for at, cen, wid, v in list(r.r.spectra) if t + 1.5 <= at and v and abs(cen - f) < 60000]
        if not rows:
            continue
        cen, wid, v0 = rows[-1]
        per, nb = wid / len(v0), len(v0)
        avg = [statistics.mean(v[i] for _, _, v in rows if len(v) == nb) for i in range(nb)]
        d, span, near = int((f - (cen - wid / 2)) / per), int(25000 / per), int(1600 / per)
        med = statistics.median(avg[max(0, d - span):d + span])
        top = max(avg[max(0, d - near):d + near + 1]) - med
        got.append((f, round(top, 1)))
        if sum(1 for _, db in got if db < most_db) >= want:
            break
    quiet = [g for g in got if g[1] < most_db]
    return (quiet + sorted([g for g in got if g[1] >= most_db], key=lambda g: g[1]))[:want]


def _seed_lines(fm_hz, seeds=C_SEED_HZ):
    now = int(time.time())
    out = "".join(f"{hz}\t{USB}\t0\t{now}\t{now}\t1\t12.0\tBENCH {k + 1}\n" for k, hz in enumerate(seeds))
    if fm_hz:
        out += f"{fm_hz}\t3\t1\t{now}\t{now}\t1\t20.0\tFM\n"
    return out


def _c_seeded_one(o, n, r, res, flag):
    import suite_air_c as ac
    import suite_cover_b as cb
    out = res.setdefault(n, {})
    h = r.host
    if oa.ssh(r, f"ls {SEED_KEEP} {SEED_KEEP}.none 2>/dev/null; true").strip():
        raise Refused(f"{n}: an earlier run's C LOG backup is still in {SEED_KEEP}: put it back first (never "
                      f"overwritten)")
    fm_hz, lv = (None, None)
    if r.state.get("sdr") == 1:
        with o.step(f"{n}: the strongest FM station on B (RDS)") as s:
            fm_hz, lv = _strongest_fm(r, out)
            s.confirm(f"{fm_hz} at {lv} dB")
    with o.step(f"{n}: three X6200 entries where it hears nothing now (20 m)") as s:
        q = _quiet_seeds(r)
        seeds = tuple(f for f, _ in q)
        out["seeds"] = {f / 1e6: db for f, db in q}
        if len(seeds) < 3:
            raise Refused(f"{n}: no spectrum frames to choose quiet entries ({q})")
        s.confirm(str(out["seeds"]))
    seed = _seed_lines(fm_hz if lv is not None and lv > 10 else None, seeds)
    with o.step(f"{n}: C LOG kept in {SEED_KEEP}, seeded with {len(seed.splitlines())} entries over a GUI restart") \
            as s:
        between = (f"mkdir -p {BACKUPS}; if [ -e /mnt/sentry_log.txt ]; then cp -p /mnt/sentry_log.txt {SEED_KEEP}; "
                   f"else echo NONE > {SEED_KEEP}.none; fi; printf '%s' '{seed}' > /mnt/sentry_log.txt")
        flag["seeded"] = True
        _restart(o, n, "c-log-seeded: C LOG seeded with the test's entries", between)
        bench.open_page(r, "C")
        time.sleep(1.5)
        rows = cb.log_rows(h)
        out["seeded"] = len(rows)
        if len(rows) != len(seed.splitlines()):
            raise Refused(f"{n}: C LOG holds {len(rows)} rows after the seed, not {len(seed.splitlines())}")
        s.confirm(f"{len(rows)} rows")
    if fm_hz and lv is not None and lv > 10:
        # The name comes after RDS is heard (10-40 s, more for a weak station), steady for 10 s (RDS_STEADY_MS; a
        # station scrolling its PS 4 s a piece is named when a piece stands 10 s or holds its call), and C LOG's file
        # is written once a minute (blink_cb's hits_save): the X6100 showed 'FM <piece>' at 150 s, not yet written
        # (12-05): four minutes
        with o.step(f"{n}: the FM entry played: RDS names it 'FM <name>' in C LOG's file within 240 s") as s:
            idx = next(i for i, x in enumerate(cb.log_rows(h)) if int(x[0]) == fm_hz)
            cb.pick(r, h, "s.gsel", idx, len(cb.log_rows(h)))
            bench.tap(r, "MFK")
            # the X6200 hears FM broadcast itself: its push asks HEAR FM ON (F1 all, F2 the X6200, F3 the RTL); RDS
            # is the stick's: F3 (12-05: the chooser waited and nothing played)
            if _until(lambda: re.search(r"HEAR\W+ON", " ".join(_fk(r)), re.I), 3, 0.3):
                out["hear on"] = "RTL"
                bench.tap(r, "F3")
            said = []                       # what RDS gave meanwhile ("rds?"): a name never kept is then the
                                            # station's (no PS standing 10 s) or the GUI's (12-05: 99.7 named in
                                            # 50 s one run, not in 240 s the next)

            def named():
                d = _rds_now(r, 1.5)
                ps = (d.get("ps") or "").strip() if int(d.get("hz") or 0) == fm_hz else ""
                if said and said[-1][0] == ps:
                    said[-1][2] = time.time()
                else:
                    said.append([ps, time.time(), time.time()])
                return next((x[7] for x in cb.log_rows(h) if int(x[0]) == fm_hz and len(x) > 7 and
                             re.match(r"FM \S", x[7])), None)

            name = _until(named, 240, 4.0)
            ac.log_saved(h, ac.radio_now(h) - 230, 5)
            out["rds"] = name
            out["rds said"] = {"names": len({x[0] for x in said if x[0]}),
                               "steadiest_s": round(max((e - b for ps, b, e in said if ps), default=0)),
                               "calls": len({_call_in(x[0].upper()) for x in said if _call_in(x[0].upper())}),
                               "none_s": round(sum(e - b for ps, b, e in said if not ps))}
            rs = out["rds said"]
            if not name and (rs["steadiest_s"] >= RDS_STEADY_S - 2 or rs["calls"]):
                oa.shot(o, r, f"{n} c fm entry unnamed")
                raise Refused(f"{n}: the FM entry at {fm_hz / 1e6:.1f} kept no RDS name in 240 s though RDS gave "
                              f"one that names it (steady 10 s, or a call): {rs}")
            bench.tap(r, "MFK")             # its play off again
            if not name:                    # RDS gave no name that would stick while C played it: the GUI's naming
                # is not judged on this radio (12-05: the X6100's stick hears FM 17-20 dB over its noise against
                # the X6200's 23-32; on B it gave 107.9's PI and no name in 45 s, though the choice step saw one)
                oa.shot(o, r, f"{n} c fm entry unnamed")
                out["rds not judged"] = (f"its RDS gave no name that would stick in 240 s at {fm_hz / 1e6:.1f} "
                                         f"({rs}): the station's signal at its stick")
                s.confirm("not judged: " + out["rds not judged"])
            else:
                s.confirm(f"'{name}'")
    with o.step(f"{n}: F4 SCAN on C: A visits each seeded entry at the dwell; F4: off, heard as before") as s:
        bench.open_page(r, "C")
        time.sleep(1.0)
        g = cb.gstate(h)
        dwell = g.get("s.dwell", 2000) / 1000
        heard0 = r.state.get("heard")
        bench.tap(r, "F4")
        on = _until(lambda: re.search(r"SCAN\W+ON", _fk(r)[3], re.I), 4, 0.3)
        seen, t0, last = [], time.time(), int(r.state.get("freq") or 0)
        # an X6200 entry holds the scan while something is heard there (14.230 at dawn: SSTV pictures, 12-05): the
        # time over two dwells on one entry is added to the walk's, up to 150 s in all
        base, t_last, over = len(seeds) * dwell * 2 + 6, t0, {}
        while True:
            now = time.time()
            extra = sum(over.values()) + max(0.0, now - t_last - 2 * dwell)
            if now - t0 >= min(base + extra, 150):
                break
            f = int(r.state.get("freq") or 0)
            if f != last:
                if now - t_last > 2 * dwell:
                    over[last] = over.get(last, 0.0) + now - t_last - 2 * dwell
                seen.append((round(now - t0, 1), f))
                last, t_last = f, now
            time.sleep(0.1)
        if over:
            out["held over"] = {f / 1e6: round(v) for f, v in over.items()}
        if len({f for _, f in seen if any(abs(f - x) <= 1500 for x in seeds)}) < len(seeds):
            # held on an entry (busy: the picture over HEARD_DB within 1.5 kHz of it): what A's picture and the
            # Sentry's state showed meanwhile, the scan still on
            oa.shot(o, r, f"{n} c scan held")
            out["held"] = {k: r.state.get(k) for k in ("freq", "mode", "heard", "alock", "aplace", "pg")}
            out["held"]["g"] = {k: v for k, v in cb.gstate(h).items() if k.startswith("s.g")}
        bench.tap(r, "F4")
        off = _until(lambda: re.search(r"SCAN\W+OFF", _fk(r)[3], re.I), 4, 0.3)
        heard1 = _until(lambda: r.state.get("heard") == heard0, 4, 0.2)
        visited = sorted({f for _, f in seen if any(abs(f - x) <= 1500 for x in seeds)})
        gaps = [round(b[0] - a[0], 1) for a, b in zip(seen, seen[1:])]
        out["scan"] = {"on": bool(on), "visited": visited, "gaps": gaps[:6], "off": bool(off),
                       "heard back": bool(heard1)}
        if not on or len(visited) < len(seeds) or not off or not heard1 or \
                (gaps and not any(abs(x - dwell) <= 1.2 for x in gaps)):
            raise Refused(f"{n}: C's F4 scan: {out['scan']} (dwell {dwell} s; held: {out.get('held')})")
        s.confirm(str(out["scan"]))
    with o.step(f"{n}: a hand pick (the MFK) stops the log's scan, A's and B's left running (F4 still On); F4: "
                f"all off") as s:
        bench.tap(r, "F4")
        _until(lambda: re.search(r"SCAN\W+ON", _fk(r)[3], re.I), 4, 0.3)
        on = _until(lambda: cb.gstate(h).get("s.gscan") == 1, 5, 0.5)     # gui_state.conf within 2 s
        r.take_control()
        r.send("knob mfk 1")
        stopped = _until(lambda: cb.gstate(h).get("s.gscan") == 0, 6, 0.5)
        f4 = _fk(r)[3]
        bench.tap(r, "F4")              # A's and B's off too
        off = _until(lambda: re.search(r"SCAN\W+OFF", _fk(r)[3], re.I), 4, 0.3)
        out["pick"] = {"log scan on": bool(on), "stopped": bool(stopped), "F4 after": f4, "F4 off": bool(off)}
        if not on or not stopped or not re.search(r"SCAN\W+ON", f4, re.I) or not off:
            raise Refused(f"{n}: the MFK's pick on C's scan: {out['pick']} (the log's own scan stops, A's and B's "
                          f"run on: F4 On; F4 then all off)")
        s.confirm(str(out["pick"]))


def _c_unseed(o, n, r):
    import suite_cover_b as cb
    if r.state.get("pg") == "C" and re.search(r"SCAN\W+ON", (_fk(r) or ["", "", "", ""])[3], re.I):
        bench.tap(r, "F4")
    # the scans' off saved before the restart (gui_state.conf follows within 2 s): F4 off 0-3 s before it came back
    # with B's scan on, and the next test's B preset scanned away from its channel (12-05)
    _until(lambda: (lambda g: g.get("s.rscan") == 0 and g.get("s.gscan") == 0)(cb.gstate(r.host)), 6, 0.5)
    between = (f"if [ -e {SEED_KEEP}.none ]; then rm -f /mnt/sentry_log.txt {SEED_KEEP}.none; "
               f"elif [ -e {SEED_KEEP} ]; then cp -p {SEED_KEEP} /mnt/sentry_log.txt && rm -f {SEED_KEEP}; fi; true")
    _restart(o, n, "c-log-seeded: C LOG as found", between)
    return not cb.ssh(r.host, f"ls {SEED_KEEP} {SEED_KEEP}.none 2>/dev/null").strip()


def t_c_seeded(o):
    """On each radio in turn (the other on 14.200 USB, declared apart): C LOG kept byte for byte in /mnt/bench_backups
    and seeded over a planned GUI restart with three X6200 entries on 20 m where it hears nothing at the time and,
    with an SDR, an entry on the strongest FM station whose RDS gives a name; that entry played (the push; the X6200
    asks which radio hears it: the RTL): RDS names it 'FM <name>' in /mnt/sentry_log.txt (a radio whose RDS gives no
    name that would stick meanwhile, by "rds?": not judged there, a LOOK if all else passed); C's F4 SCAN
    (Scan: On) has A visit each seeded entry about the dwell apart, F4 again (Scan: Off) gives back what was heard; on
    again, a turn of the MFK (a hand pick) stops it. C LOG put back over a second restart"""
    res, said, ok = {}, [], True
    for n, r in _both(o):
        other = _other(n)
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED,
                          "agc": bench.STEPPED, "zoom": bench.STEPPED,
                          "pre": bench.STEPPED, "att": bench.STEPPED, "rfg": bench.STEPPED},
                         f"c-log-seeded on {n}: its C LOG scanned, {other} waits on 14.200 USB"):
            o.changing += 1
            flag = {"seeded": False}
            try:
                bench.ensure(o.r[other], {"freq": 14200000, "mode": USB})
                _c_seeded_one(o, n, r, res, flag)
                said.append(f"{n}: {res.get(n)}")
            except Refused as e:
                if str(e).startswith("needs the owner's word"):
                    raise
                ok = False
                said.append(str(e))
            finally:
                try:
                    if flag["seeded"]:
                        back = _c_unseed(o, n, r)
                        res.setdefault(n, {})["C LOG back"] = back
                        if not back:
                            ok = False
                            said.append(f"{n}: C LOG's backup still in {SEED_KEEP}: not put back")
                    bench.ensure(r, {"freq": 14200000, "mode": USB})
                finally:
                    o.changing -= 1
    oa.home_both(o)
    unjudged = [n for n in res if isinstance(res[n], dict) and res[n].get("rds not judged")]
    if ok and unjudged:                     # the rest passed; RDS's name not judged there: LOOK, saying why
        return None, f"RDS naming not judged on {', '.join(unjudged)} (no name from RDS that would stick); " \
                     f"the rest passed: " + "; ".join(said), res
    return ok, "; ".join(said), res


# ======== E: EMERGENCY's SCAN ALL (e-emergency-scan-all) ========

EMER_X = (7268000, 14300000, 14325000, 26985000, 27065000, 27185000, 39460000, 39480000, 45860000, 45880000,
          47420000, 52525000)        # app_sentry.c emer[]'s rows the radio itself takes (to 55 MHz), by frequency


def _e_open(r):
    import suite_cover_b as cb
    bench.open_page(r, "E")
    time.sleep(0.6)
    cb.etype(r, r.host, cb.DEC_EMERGENCY)


def _a_skip(r):
    """SCAN CFG's F3 SKIP for A, as the operator passes over a talker: page A, F5 (SCAN CFG), F3, F5 (BACK), E's
    EMERGENCY again; the scan runs on through it. A locks on it no more till the Sentry closes"""
    bench.open_page(r, "A")
    time.sleep(0.6)
    bench.tap(r, "F5")
    if not _until(lambda: r.state.get("pg") == "S", 4, 0.2):
        raise Refused(f"{r.name}: A's F5 did not open SCAN CFG (page {r.state.get('pg')!r})")
    bench.tap(r, "F3")
    time.sleep(0.8)
    bench.tap(r, "F5")
    _until(lambda: r.state.get("pg") == "A", 4, 0.2)
    _e_open(r)


def _e_walk(o, n, r, secs, held=None, most=None, skip_after=None, skipped=None, keep=()):
    """E's F1 SCAN ALL on n: A's dial watched secs, E's rows read halfway: (visited [Hz], the rows' text, F1 label).
    The dial is watched on its own thread: the rows' picture and its reading take seconds, and a channel's dwell (2 s)
    went by unseen while they did (27.185 and 39.46 'skipped' with the picture showing A on 27.185, 12-05).
    held (a dict): the time A was stopped on a signal (state alock) is added to secs, up to most s in all: EMERGENCY's
    scan stays on one that talks as long as it talks, and a 40 m net at night held the X6100 on 7.268 (12-05);
    held gets {hz: seconds stopped there}. skip_after: A stopped that long on one place is passed over with SCAN
    CFG's SKIP (_a_skip), the place added to skipped: a morning net on 7.268 talked through the whole 150 s (12-05);
    never a place within 5 kHz of one in keep (the test's own carrier)"""
    seen, t0, text, stop = [], time.time(), "", threading.Event()
    locked = [0.0]

    def watch(last=int(r.state.get("freq") or 0)):
        tl = time.time()
        while not stop.is_set():
            f = int(r.state.get("freq") or 0)
            if f != last:
                seen.append(f)
                last = f
            now = time.time()
            a = int(r.state.get("alock") or 0)
            if a and held is not None:
                held[a] = held.get(a, 0.0) + (now - tl)
                locked[0] += now - tl
            tl = now
            time.sleep(0.05)
    th = threading.Thread(target=watch, daemon=True)
    th.start()
    try:
        bench.tap(r, "F1")
        label = _until(lambda: (lambda t: t if re.search(r"SCAN ALL\W+ON", t, re.I) else None)(_fk(r)[0]), 4, 0.3)
        on, on_t = 0, time.time()
        while time.time() - t0 < min(secs + locked[0], most or secs):
            if not text and time.time() - t0 > secs / 2:
                _, text = _read(o, r, f"{n} e scanning")
            a = int(r.state.get("alock") or 0)
            if a != on:
                on, on_t = a, time.time()
            elif a and skip_after and skipped is not None and a not in skipped and time.time() - on_t >= skip_after \
                    and not any(abs(a - k) <= 5000 for k in keep):
                skipped.append(a)
                _a_skip(r)
            time.sleep(0.1)
    finally:
        stop.set()
        th.join(1.0)
    return list(seen), text, label


def _e_row(f):
    """The EMER_X row a visited frequency is: the row itself, or a signal A locked on within A_CHAN_NEAR (5 kHz) of it
    (app_sentry.c: a channel scan's lock follows the signal that near: 7.2721 for 7.268, 26.982 for 26.985); None"""
    near = [x for x in EMER_X if abs(f - x) <= 5000]
    return min(near, key=lambda x: abs(f - x)) if near else None


def _e_stop_scan(r):
    if re.search(r"SCAN ALL\W+ON", _fk(r)[0], re.I):
        bench.tap(r, "F1")
        _until(lambda: re.search(r"SCAN ALL\W+OFF", _fk(r)[0], re.I), 4, 0.3)


def t_e_scan_all(o):
    """On each radio in turn (the other on 14.200 USB, declared apart), receive only: E's EMERGENCY, F1 SCAN ALL (Scan
    all: On): A walks the twelve rows the radio takes (7.268 ... 52.525 MHz) in frequency order, each one of
    EMER_X; with an SDR the line reads 'SCANNING ALL: A ..., B <channel>' (B through its own 53) and bscan 3; F1 again
    ends it. A stays on a row while it is talked on (a lock within 5 kHz is that row): the time it stays is added to the
    walk's, and one it stays on 20 s is passed over with SCAN CFG's SKIP, as an operator would (a morning net on
    7.268). E's type and row, A's LISTEN and C LOG put back"""
    import suite_cover_b as cb
    res, said, ok = {}, [], True
    for n, r in _both(o):
        other = _other(n)
        h = r.host
        g0 = cb.gstate(h)
        before = _c_kept(r)
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED, "agc": bench.STEPPED,
                          "zoom": bench.STEPPED,
                          "pre": bench.STEPPED, "att": bench.STEPPED, "rfg": bench.STEPPED},
                         f"e-scan-all on {n}: EMERGENCY's scan moves its A, {other} waits"):
            o.changing += 1
            try:
                bench.ensure(o.r[other], {"freq": 14200000, "mode": USB})
                with o.step(f"{n}: E's EMERGENCY, F1 SCAN ALL: A's twelve in order; B's with an SDR") as s:
                    _e_open(r)
                    dwell = g0.get("s.dwell", 2000) / 1000
                    held, skipped = {}, []
                    seen, text, label = _e_walk(o, n, r, 8 * max(dwell, 2.0) + 4, held=held, most=150,
                                                skip_after=20, skipped=skipped)
                    bscan = r.state.get("bscan")
                    _e_stop_scan(r)
                    rows = [_e_row(f) for f in seen]
                    order = []
                    for x in rows:                  # a lock near the row it came from is that row again
                        if x is not None and (not order or EMER_X.index(x) != order[-1]):
                            order.append(EMER_X.index(x))
                    stray = [f for f, x in zip(seen, rows) if x is None]
                    skips = [(a, b) for a, b in zip(order, order[1:]) if b != (a + 1) % len(EMER_X)]
                    b_line = re.search(r"SCANNING\s*ALL.*\bB\s+[A-Z0-9]", " ".join(text.split()))
                    out = res[n] = {"label": label, "visited": [f / 1e6 for f in seen][:12], "stray": stray,
                                    "skips": skips, "bscan": bscan, "B on the line": bool(b_line),
                                    "held": {f / 1e6: round(t) for f, t in held.items() if t >= 1},
                                    "skipped": [f / 1e6 for f in skipped]}
                    bad = not label or len(order) < 4 or stray or skips
                    if r.state.get("sdr") == 1 and (bscan != 3 or not b_line):
                        bad = True
                    if bad:
                        raise Refused(f"{n}: SCAN ALL: {out}")
                    s.confirm(str(out))
                said.append(f"{n}: {res[n]['visited']}")
            except Refused as e:
                ok = False
                said.append(str(e))
            finally:
                try:
                    _e_stop_scan(r)
                    cb.e_back(r, h, g0.get("s.dsel"), g0.get("s.drow"))
                    if not _c_back(o, n, r, before, said):
                        ok = False
                    bench.ensure(r, {"freq": 14200000, "mode": USB})
                finally:
                    o.changing -= 1
    oa.home_both(o)
    return ok, "; ".join(said), res


def t_e_scan_stop(o, s, l):
    """EMERGENCY's SCAN ALL stops on one that talks: l on E (EMERGENCY), s on page A; inside s's over (0.1 W, a 1 kHz
    tone in USB on 14.300 MHz: the Maritime Mobile net's channel, amateur) l's F1 SCAN ALL starts at 7.268 (a real net
    there passed over with SKIP) and stops
    on 14.300, held while the carrier lasts, and C LOG gains a row named 'MMSN 20 M'; l's walk and E's line read as in
    e-scan-all. l's E, its LISTEN and C LOG put back"""
    import suite_cover_b as cb
    S, L = o.r[s], o.r[l]
    h = L.host
    g0 = cb.gstate(h)
    before = _c_kept(L)
    res, said = {}, []
    try:
        with o.step(f"{s} on page A, {l} on E's EMERGENCY, both on 14.300 USB") as st:
            o.changing += 1
            try:
                bench.open_page(S, "A")
                _e_open(L)
                o.both({"freq": 14300000, "mode": USB})
            finally:
                o.changing -= 1
            st.confirm("ready")
        got = {}

        def body(watch):
            th = threading.Thread(target=lambda: got.update(out=bench.tci_send(S, [[1000, 14.0]], max_s=15.5,
                                                                                 watch=watch)))
            th.start()
            time.sleep(1.2)
            # a real net on 7.268, the scan's first row, held the X6100 there through the whole over (its antenna
            # hears 40 m, 2026-12-05): a stop elsewhere is passed over with SCAN CFG's SKIP after 2.5 s. The tone
            # keys ~3 s after F1 (TCI's lead) and must outlast the walk, inside the bench's 16 s an over: a 16 s tone
            # was stopped by the watch (12-05), so 14 s of tone and 12.5 s of walk
            skipped = got["skipped"] = []
            seen, text, label = _e_walk(o, l, L, 12.5, skip_after=2.5, skipped=skipped, keep=(14300000,))
            got.update(seen=seen, text=text, label=label, held=int(L.state.get("freq") or 0))
            th.join(20)
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED, "agc": bench.STEPPED,
                          "zoom": bench.STEPPED,
                          "pre": bench.STEPPED, "att": bench.STEPPED, "rfg": bench.STEPPED},
                         f"e-scan-stop: {l}'s EMERGENCY scan moves its dial under the over"):
            H.over(o, s, l, 14300000, USB, f"e-scan-stop {s}>{l}", body, pages=False)
            _e_stop_scan(L)
        rows = _until(lambda: [x for x in __import__("suite_cover_b").log_rows(h) if len(x) > 7 and
                               x[7].startswith("MMSN")], 75, 5.0)
        stop = 14300000 in (got.get("seen") or []) and abs((got.get("held") or 0) - 14300000) <= 5000
        res = {"visited": [f / 1e6 for f in got.get("seen", [])], "held on": got.get("held"), "C LOG": bool(rows),
               "label": got.get("label"), "skipped": [f / 1e6 for f in got.get("skipped", [])]}
        if not stop or not rows:
            return False, f"{l}: EMERGENCY's scan with {s}'s carrier on 14.300: {res}", res
        return True, f"{l} stopped on 14.300 (MMSN 20 M) while {s} talked, logged: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            _e_stop_scan(L)
            cb.e_back(L, h, g0.get("s.dsel"), g0.get("s.drow"))
            _c_back(o, l, L, before, said)
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== E: EMERGENCY's F5 LISTEN (e-emergency-f5-listen) ========

def t_e_listen(o):
    """On each radio with an SDR: E's EMERGENCY, F5 LISTEN steps AUTO, X6200, the SDR by name, ALL and AUTO again (its
    label read each time: Listen: Auto / X6200 / RTL<n> / All); heard follows (0, 1, 2) and AUTO gives back what was
    heard before; while ALL a TCI audio client of the radio receives audio. E as found"""
    import suite_cover_b as cb
    from tones import TciRx
    res = {}
    try:
        for n, r in _sdr_ones(o):
            g0 = cb.gstate(r.host)
            heard0 = r.state.get("heard")
            out = res[n] = {}
            try:
                with o.step(f"{n}: E's EMERGENCY, F5 round: labels and heard") as s:
                    _e_open(r)
                    for _ in range(4):          # from AUTO (the round's start)
                        if _fk(r)[4].upper().endswith("AUTO"):
                            break
                        bench.tap(r, "F5")
                        time.sleep(0.8)
                    h_before = r.state.get("heard")
                    seq = []
                    for _ in range(4):
                        bench.tap(r, "F5")
                        time.sleep(1.2)
                        lab = _fk(r)[4]
                        seq.append((lab.split(":", 1)[-1].strip().upper(), r.state.get("heard")))
                        if lab.upper().endswith("ALL"):
                            rx = TciRx(r.host)
                            try:
                                time.sleep(2.0)
                                out["tci audio while ALL"] = len(rx.audio()[0])
                            finally:
                                rx.close()
                    out["round"] = seq
                    got = {("X6200" if nm.startswith("X6") else "SDR" if re.match(r"RT|HACK|BLADE", nm) else nm): h
                           for nm, h in seq}
                    if [x[0][:2] for x in seq][-1:] != ["AU"] or got.get("X6200") != HEARD_X6200 or \
                            got.get("SDR") != HEARD_SDR or got.get("ALL") != HEARD_BOTH:
                        raise Refused(f"{n}: E's F5 round {seq} (X6200 0, the SDR 1, ALL 2, then AUTO wanted)")
                    if r.state.get("heard") != h_before:
                        raise Refused(f"{n}: AUTO again heard {r.state.get('heard')}, before the round {h_before}")
                    if not out.get("tci audio while ALL"):
                        raise Refused(f"{n}: no TCI audio while LISTEN ALL")
                    s.confirm(str(out))
            finally:
                for _ in range(4):
                    if _fk(r)[4].upper().endswith("AUTO"):
                        break
                    bench.tap(r, "F5")
                    time.sleep(0.8)
                cb.e_back(r, r.host, g0.get("s.dsel"), g0.get("s.drow"))
                if heard0 in (0, 1, 2, 3):
                    r.send(f"set heard {heard0}")
        return True, f"E's F5 LISTEN round on each SDR radio: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== The lists' scroll bars (sentry-scroll-bars) ========

SBAR_BOX = {"E": (784, 78, 791, 298), "D": (784, 74, 791, 400)}     # SBAR_X = SW - 15, 5 px wide (list_sbar.h),
                                                                    # left of the frame's edge at SW - 6


def _thumb_y(p, box):
    """The scroll bar's lit pixels' mean height in box (its thumb), or None"""
    from PIL import Image
    im = Image.open(p).convert("L").crop(box)
    ys = [y for y in range(im.height) for x in range(im.width) if im.getpixel((x, y)) > 110]
    return sum(ys) / len(ys) if len(ys) > 8 else None


def t_scroll_bars(o):
    """On both: E's EMERGENCY (65 rows, 12 shown) and D's bands (more than shown): the thumb of the list's bar at its
    right moves down as the MFK goes 40 rows (E) and 20 (D) down, and back up with it. The press and drag on the bar
    need a mouse (sentry-mouse). E's and D's choices put back"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            h = r.host
            g0 = cb.gstate(h)
            out = res[n] = {}
            try:
                for page, k in (("E", 40), ("D", 20)):
                    with o.step(f"{n}: {page}'s scroll bar thumb down with the MFK {k}, back up") as s:
                        if page == "E":
                            _e_open(r)
                            cb.pick(r, h, "s.drow", 0, cb.EMER_N)
                        else:
                            bench.open_page(r, "D")
                            cb.pick(r, h, "s.bsel", 0, cb.BANDS_N)
                        time.sleep(0.8)
                        y0 = _thumb_y(oa.shot(o, r, f"{n} {page} bar top"), SBAR_BOX[page])
                        cb.clicks(r, "mfk", k, 0.08)
                        time.sleep(1.0)
                        y1 = _thumb_y(oa.shot(o, r, f"{n} {page} bar down"), SBAR_BOX[page])
                        cb.clicks(r, "mfk", -k, 0.08)
                        time.sleep(1.0)
                        y2 = _thumb_y(oa.shot(o, r, f"{n} {page} bar up"), SBAR_BOX[page])
                        out[page] = (y0, y1, y2)
                        if None in (y0, y1, y2) or y1 - y0 < 20 or abs(y2 - y0) > 8:
                            raise Refused(f"{n}: {page}'s thumb at {out[page]} (down 20 px or more, back within 8)")
                        s.confirm(f"thumb {y0:.0f} -> {y1:.0f} -> {y2:.0f}")
            finally:
                cb.e_back(r, h, g0.get("s.dsel"), g0.get("s.drow"))
                cb.d_back(r, h, g0.get("s.bsel"))
        return True, f"the scroll bars' thumbs follow the MFK on E and D: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== F SYSTEM's GPS panel with no GPS; AIRSPACE's centre (gps-panel-no-gps, airspace-centre) ========

TEST_POS = (10.123456, 20.654321)       # a place nobody lives near, for the phone's position


def _gpsd(r, secs):
    """What gpsd says in secs (gpspipe -w, ended after secs: the radios' BusyBox has no timeout), read only"""
    return oa.ssh(r, f"gpspipe -w -n 20 > /tmp/bench_gps.txt 2> /dev/null & p=$!; sleep {secs}; kill $p 2> /dev/null; "
                     f"cat /tmp/bench_gps.txt; rm -f /tmp/bench_gps.txt; true", secs + 20)


def _gps_reports(r):
    """gpsd answering with a device on r (read only): True/False"""
    return '"class":"TPV"' in _gpsd(r, 3)


def t_gps_no_gps(o):
    """On each radio with no GPS reporting (the X6100 by default): F SYSTEM > GPS: 'LINK NONE' (or, a paired Bluetooth
    GPS off or away, 'LINK BLUETOOTH, TRYING') and USES naming the locator (or nothing); the phone's position given (pos, a test place): USES names the phone's position; then
    forgotten (a position the radio ignores). F's choice as found"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            if _gps_reports(r):
                res[n] = "a GPS reports here: the gps-fix test's"
                continue
            i0 = cb.gstate(r.host).get("s.sys")
            out = res[n] = {}
            try:
                with o.step(f"{n}: F > GPS: LINK NONE, USES the locator; the phone's position: USES it") as s:
                    cb.sys_open(r, r.host, "GPS")
                    time.sleep(2.0)
                    _, t = _read(o, r, f"{n} gps panel")
                    # no GPS set up: LINK NONE; a paired Bluetooth GPS off or away: LINK BLUETOOTH, TRYING (the
                    # X6200's GLO 2 is paired, 12-05): either way no fix and the locator used
                    out["link none or trying"] = bool(re.search(r"LINK\s+(NONE|BLUETOOTH\W+TRYING)",
                                                                " ".join(t.split())))
                    out["uses before"] = bool(re.search(r"USES\s+NONE\s+YET.*(LOCATOR|NOTHING)", " ".join(t.split())))
                    r.send(f"pos {TEST_POS[0]:.6f} {TEST_POS[1]:.6f} 20")
                    time.sleep(2.5)
                    _, t2 = _read(o, r, f"{n} gps panel phone")
                    out["uses phone"] = bool(re.search(r"PHONE", t2))
                    bench.tap(r, "F5")
                    if not all(out.values()):
                        raise Refused(f"{n}: the GPS panel {out} ({' '.join(t2.split())[:160]!r})")
                    s.confirm(str(out))
            finally:
                r.send("pos 0 0 100000")
                cb.sys_back(r, r.host, i0)
        return True, f"the GPS panel with no GPS: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_airspace_centre(o):
    """AIRSPACE on both: with no GPS fix and no phone position its head says 'QTH <locator>' (the radio's own, compared
    with cfg? qth, never said); the phone's position given (pos, a test place): 'PHONE 10.1235 20.6543'; forgotten
    again: the locator's. (The GPS's own fix first: gps-fix)"""
    res = {}
    try:
        for n, r in _both(o):
            if _gps_reports(r):
                res[n] = "a GPS reports here: its centre is the gps-fix test's"
                continue
            out = res[n] = {}
            with o.step(f"{n}: AIRSPACE's head: QTH, then PHONE at the test place, then QTH again") as s:
                qth = _cfg(r, "qth").upper()
                r.send("open sentry H")
                r.wait("AIRSPACE", lambda: r.state.get("win") == "Airspace", 10)
                time.sleep(2.5)
                _, t0 = _read(o, r, f"{n} airspace head qth", (0, 0, 800, 50))
                r.send(f"pos {TEST_POS[0]:.6f} {TEST_POS[1]:.6f} 20")
                time.sleep(3.0)
                _, t1 = _read(o, r, f"{n} airspace head phone", (0, 0, 800, 50))
                r.send("pos 0 0 100000")
                time.sleep(3.0)
                _, t2 = _read(o, r, f"{n} airspace head qth again", (0, 0, 800, 50))
                sq = oa.squash
                out["qth"] = bool(qth) and sq(qth[:4]) in sq(t0)
                # the head's figures in the pixel font: the slashed zero reads 4/6/8, a 3 reads 5 ('PHONE 10.1235
                # 20.6543' read 'PHONE 16.1255 26.6545', 12-05): matched with the look-alikes
                out["phone"] = oa.ocr_alike(t1, f"PHONE {TEST_POS[0]:.4f} {TEST_POS[1]:.4f}")
                out["qth again"] = bool(qth) and sq(qth[:4]) in sq(t2)
                bench.close_apps(r)
                if not all(out.values()):
                    raise Refused(f"{n}: AIRSPACE's centre {out}")
                s.confirm(str(out))
        return True, f"AIRSPACE centres on the phone's position, else the locator: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            r.send("pos 0 0 100000")
        oa.home_both(o)


# ======== The GPS reporting (gps-panel, gps-title-tag; airspace-centre's and df-gpsd-heading's GPS parts) ========

def t_gps_fix(o):
    """The X6200 with its Bluetooth GPS (the GLO 2, the owner's word that it is on and has a fix): F SYSTEM > GPS:
    LINK BLUETOOTH CONNECTED, FIX 3D (HDOP word), GPSD's device and rate, AT's grid the one gpsd's fix gives (compared,
    never said), USES AIRSPACE...; every title's tag GPS (not GPS NO FIX); AIRSPACE's head 'GPS <lat> <lon>' near the
    fix; page I's HEADING row says where its heading comes from (IN USE ...: GPS course only when moving)"""
    import suite_cover_b as cb
    H.owner_gate("gps", "the Bluetooth GPS (GLO 2) on and with a fix for the X6200")
    n = H.B
    r = o.r[n]
    res = {}
    i0 = cb.gstate(r.host).get("s.sys")
    try:
        with o.step(f"{n}: gpsd has a 3D fix") as s:
            tpv = ([x for x in _gpsd(r, 5).splitlines() if '"class":"TPV"' in x] or [""])[-1]
            m = re.search(r'"mode":(\d)', tpv)
            la, lo = re.search(r'"lat":(-?[\d.]+)', tpv), re.search(r'"lon":(-?[\d.]+)', tpv)
            if not m or int(m.group(1)) < 3 or not la or not lo:
                raise Refused(f"{n}: gpsd has no 3D fix (mode {m.group(1) if m else None})")
            lat, lon = float(la.group(1)), float(lo.group(1))
            s.confirm("3D fix")
        with o.step(f"{n}: F > GPS: LINK BLUETOOTH CONNECTED, FIX 3D, AT the fix's grid, USES") as s:
            cb.sys_open(r, r.host, "GPS")
            time.sleep(2.5)
            _, t = _read(o, r, f"{n} gps panel")
            sq = oa.squash(t)
            grid = _grid(lat, lon)
            res["panel"] = {"link": "LINKBLUETOOTHCONNECTED" in sq, "fix": bool(re.search(r"FIX\s+3D", t)),
                            "grid": oa.squash(grid) in sq, "uses": "USESAIRSPACE" in sq, "gpsd": "GPSD" in sq}
            bench.tap(r, "F5")
            if not all(res["panel"].values()):
                raise Refused(f"{n}: the GPS panel {res['panel']}")
            s.confirm(str(res["panel"]))
        with o.step(f"{n}: every title's tag says GPS, not GPS NO FIX") as s:
            tags = {}
            for pg in ("A", "B", "C"):
                bench.open_page(r, pg)
                _, t = _read(o, r, f"{n} title {pg}", (0, 0, 800, 54))
                tags[pg] = bool(re.search(r"\bGPS\b", t)) and "NO FIX" not in t
            res["tags"] = tags
            if not all(tags.values()):
                raise Refused(f"{n}: the titles' GPS tags {tags}")
            s.confirm(str(tags))
        with o.step(f"{n}: AIRSPACE centred on the GPS's fix") as s:
            r.send("open sentry H")
            r.wait("AIRSPACE", lambda: r.state.get("win") == "Airspace", 10)
            time.sleep(3.0)
            _, t = _read(o, r, f"{n} airspace gps", (0, 0, 800, 50))
            m = re.search(r"GPS\s+(-?\d+[.,]\d+)\s+(-?\d+[.,]\d+)", t)
            near = bool(m) and abs(float(m.group(1).replace(",", ".")) - lat) < 0.01 and \
                abs(float(m.group(2).replace(",", ".")) - lon) < 0.01
            res["airspace"] = near
            bench.close_apps(r)
            if not near:
                raise Refused(f"{n}: AIRSPACE's head not centred on the fix ('GPS <lat> <lon>' near it)")
            s.confirm("GPS centre near the fix")
        with o.step(f"{n}: page I's HEADING row: where the heading comes from") as s:
            r.send("open sentry I")
            r.wait("page I", lambda: r.state.get("win") == "Direction finder", 10)
            time.sleep(3.0)
            _, t = _read(o, r, f"{n} df heading")
            res["heading"] = bool(re.search(r"HEADING.*IN\s+USE", " ".join(t.split())))
            bench.close_apps(r)
            if not res["heading"]:
                raise Refused(f"{n}: page I's HEADING row says no IN USE")
            s.confirm("HEADING ... IN USE")
        return True, f"the GPS's fix on the panel, the titles, AIRSPACE and page I: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        cb.sys_back(r, r.host, i0)
        oa.home_both(o)


def _grid(lat, lon):
    """The Maidenhead locator (6 characters) of lat, lon"""
    lon += 180
    lat += 90
    a = chr(ord("A") + int(lon // 20)) + chr(ord("A") + int(lat // 10))
    b = str(int(lon % 20 // 2)) + str(int(lat % 10))
    c = chr(ord("a") + int((lon % 2) * 12)) + chr(ord("a") + int((lat % 1) * 24))
    return a + b + c


# ======== G on an SDR channel (g-sdr-channel-rx) ========

def _g_sdr(r, hz):
    r.send(f"set gsdr {hz}")
    r.wait(f"G on {hz}", lambda: int(r.state.get("ghz") or 0) == hz, 8)


def t_g_sdr_rx(o):
    """G on each radio with an SDR, receive only: G on 70 CM's calling channel through the SDR (set gsdr 446000000):
    the speaker the SDR's (heard 1, play 1) at B's volume and squelch, its lamp's word (glamp); a VFO click 5 kHz
    (446.005); the GUI restarted (planned): G back on the SDR's channel; page A: the X6200 heard again (heard 0). G back
    on the radio's own channel after"""
    res = {}
    try:
        ones = _sdr_ones(o)
        oa.page_both(o, "G")
        for n, r in ones:
            out = res[n] = {}
            try:
                with o.step(f"{n}: G on 446.000 through the SDR: the SDR heard, a VFO click 5 kHz") as s:
                    bench.open_page(r, "G")
                    _g_sdr(r, 446000000)
                    time.sleep(1.5)
                    out["on"] = {"heard": r.state.get("heard"), "play": r.state.get("play"),
                                 "glamp": r.state.get("glamp")}
                    r.take_control()
                    r.send("knob main 1")
                    r.wait("446.005", lambda: int(r.state.get("ghz") or 0) == 446005000, 4)
                    if r.state.get("heard") != HEARD_SDR or int(r.state.get("play") or 0) != 1:
                        raise Refused(f"{n}: G on an SDR channel: {out['on']}")
                    s.confirm(str(out["on"]))
                with o.step(f"{n}: the GUI restarted: G on the SDR's channel again") as s:
                    # the GUI keeps its place in memory and writes it every 2 s (gui_state.c): the click in the file
                    # first, or a restart within those 2 s finds 446.000 (12-05)
                    import suite_cover_b as cb
                    cb.gwait(r.host, lambda g: g.get("s.gsdr") == 446005, 8)
                    _restart(o, n, "g-sdr-rx: G's SDR channel kept over a restart")
                    bench.open_page(r, "G")
                    time.sleep(2.0)
                    out["restart"] = int(r.state.get("ghz") or 0)
                    if abs(out["restart"] - 446005000) > 1000:
                        raise Refused(f"{n}: after the restart G's SDR channel is {out['restart']}")
                    s.confirm(f"ghz {out['restart']}")
                with o.step(f"{n}: page A: the X6200 heard again") as s:
                    bench.open_page(r, "A")
                    r.wait("heard 0", lambda: r.state.get("heard") == HEARD_X6200, 5)
                    s.confirm("heard 0")
            finally:
                o.changing += 1
                try:
                    bench.open_page(r, "G")
                    if r.state.get("ghz"):
                        r.send("set gsdr 0")
                        _until(lambda: not r.state.get("ghz"), 8)
                finally:
                    o.changing -= 1
        return True, f"G on an SDR channel: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_g_sdr_signal(o):
    """The X6200's G on 446.000 through its RTL-SDR with the HackRF cabled into it (the owner's word): the HackRF's
    narrow FM with a 1 kHz tone there at minimum gain: G's SNR meter rises over +10 DB, its lamp says SIGNAL (glamp),
    its picture changes (the voiceprint's line), and falls back after; G back on the radio's own channel"""
    H.owner_gate("hackrf", "the HackRF's cable into the X6200's RTL-SDR, 446.000 MHz at minimum gain")
    n = H.B
    r = o.r[n]
    res = {}
    if r.state.get("sdr") != 1:
        return False, f"{n}: no SDR on its HOST port", res
    try:
        oa.page_both(o, "G")
        with o.step(f"{n}: G on 446.000 through the SDR, quiet first") as s:
            _g_sdr(r, 446000000)
            time.sleep(2.0)
            q0 = _num(_cfg(r, "rtl_over"), 0.0)
            p0 = oa.shot(o, r, f"{n} g quiet")
            res["quiet"] = {"over": q0, "glamp": r.state.get("glamp")}
            if q0 >= 8:
                raise Refused(f"{n}: 446.000 not quiet ({res['quiet']})")
            s.confirm(str(res["quiet"]))
        with o.step(f"{n}: the HackRF's FM tone: SNR over 10 dB, SIGNAL, the picture moves") as s:
            with _hackrf_send(o, "g-sdr-signal", 446000000, 10, fm_tone_hz=1000) as hk:
                time.sleep(3.0)
                q1 = _num(_cfg(r, "rtl_over"), 0.0)
                lamp = r.state.get("glamp")
                p1, t = _read(o, r, f"{n} g signal")
                hk.done()
            moved = _diff(p0, p1, (0, 0, 800, 480), 30) if p0 and p1 else 0
            res["signal"] = {"over": q1, "glamp": lamp, "moved": round(moved, 3), "snr": bool(re.search(r"SNR", t))}
            if q1 < 10 or lamp != "SIGNAL" or moved < 0.01:
                raise Refused(f"{n}: with the HackRF's tone {res['signal']}")
            time.sleep(2.5)
            res["after"] = {"over": _num(_cfg(r, "rtl_over"), 0.0), "glamp": r.state.get("glamp")}
            if res["after"]["over"] >= 8:
                raise Refused(f"{n}: after the tone {res['after']}")
            s.confirm(f"{res['signal']}; after {res['after']}")
        return True, f"G heard the HackRF's tone through the SDR: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        if r.state.get("pg") == "G" and r.state.get("ghz"):
            r.send("set gsdr 0")
            _until(lambda: not r.state.get("ghz"), 8)
        oa.home_both(o)


# ======== G's SDR transmitter: armed, its gain, never keyed (g-sdr-tx-arm-gain) ========

def t_g_sdr_arm(o):
    """The X6200 with a HackRF (or bladeRF) on its HOST port (the owner's hands when not there): G on 446.000 through
    it; A/B arms it (garm 1), its OSD 'HACKRF ARMED: PTT TRANSMITS (TX n DB)' read upright, the X6200 held receive only
    (rxo 1); F3 steps the TX gain (TX 15 DB ... TX 47 DB, + AMP on a HackRF), each OSD read; the GUI restarted
    (planned): the gain kept (gui_state s.sdrg), no AMP; A/B again locks it (garm 0) and leaving G locks it. PTT is
    never pressed. The gain put back by stepping round"""
    import suite_cover_b as cb
    n = H.B
    r = o.r[n]
    res = {}
    _need(o, n, lambda h: bool(_kinds(h, "HACKRF", "BLADERF")), "a HackRF or a bladeRF (G's SDR transmitter)")
    g0 = cb.gstate(r.host).get("s.sdrg")
    try:
        oa.page_both(o, "G")
        with o.step(f"{n}: G on 446.000 through the SDR, A/B: armed, the X6200 receive only") as s:
            _g_sdr(r, 446000000)
            time.sleep(1.5)
            if r.state.get("gno"):
                raise Refused(f"{n}: G's SDR may not send on 446.000: {r.state.get('gno')!r}")
            bench.tap(r, "AB")
            r.wait("G's SDR armed", lambda: r.state.get("garm") == 1, 5)
            p = oa.shot(o, r, f"{n} g armed")
            t = (oa.ocr(p, psm=11, upright=True) + oa.ocr(p, psm=6, upright=True, stretch=True)).upper() if p else ""
            res["armed"] = {"garm": r.state.get("garm"), "rxo": r.state.get("rxo"), "tx": r.state.get("tx"),
                            "said": bool(re.search(r"ARMED", t))}
            if r.state.get("rxo") != 1 or r.state.get("tx"):
                raise Refused(f"{n}: arming G's SDR let the X6200 go: {res['armed']}")
            s.confirm(str(res["armed"]))
        with o.step(f"{n}: F3 steps the TX gain: TX n DB each step") as s:
            seen = []
            for _ in range(9):
                bench.tap(r, "F3")
                time.sleep(0.6)
                p = oa.shot(o, r, f"{n} g gain step")
                t = (oa.ocr(p, psm=11, upright=True) + oa.ocr(p, psm=6, upright=True, stretch=True)).upper() \
                    if p else ""
                m = re.search(r"TX\s+(\d{1,2})\s*DB(\s*\+\s*AMP)?", t)
                seen.append((int(m.group(1)), bool(m.group(2))) if m else None)
            res["steps"] = seen
            vals = [x[0] for x in seen if x]
            if len(set(vals)) < 4 or (47 not in vals):
                raise Refused(f"{n}: F3's TX gain steps read {seen}")
            s.confirm(str(seen))
        with o.step(f"{n}: A/B again: locked") as s:
            bench.tap(r, "AB")
            r.wait("G's SDR locked", lambda: r.state.get("garm") == 0, 5)
            s.confirm("garm 0")
        with o.step(f"{n}: the GUI restarted: the gain kept, no AMP; armed again, leaving G locks it") as s:
            g1 = cb.gstate(r.host).get("s.sdrg")
            _restart(o, n, "g-sdr-arm: G's TX gain kept, its amplifier off")
            bench.open_page(r, "G")
            time.sleep(2.0)
            g2 = cb.gstate(r.host).get("s.sdrg")
            if not r.state.get("ghz"):
                _g_sdr(r, 446000000)
            bench.tap(r, "AB")
            r.wait("armed again", lambda: r.state.get("garm") == 1, 5)
            p = oa.shot(o, r, f"{n} g armed after restart")
            t = (oa.ocr(p, psm=11, upright=True)).upper() if p else ""
            bench.open_page(r, "A")
            left = _until(lambda: r.state.get("garm") == 0 or r.state.get("pg") != "G", 5)
            res["restart"] = {"sdrg": (g1, g2), "amp": "AMP" in t, "locked leaving G": bool(left)}
            if g1 != g2 or "AMP" in t:
                raise Refused(f"{n}: over the restart {res['restart']}")
            s.confirm(str(res["restart"]))
        return True, f"G's SDR armed and its gain stepped, never keyed: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            if r.state.get("garm"):
                bench.open_page(r, "G")
                bench.tap(r, "AB")
            bench.open_page(r, "G")
            if not r.state.get("ghz") and r.state.get("sdr") == 1:
                _g_sdr(r, 446000000)    # F3 steps the SDR's gain only on its channel
            for _ in range(10):         # the gain round to where it was (an AMP step included)
                g = cb.gstate(r.host).get("s.sdrg")
                if g == g0 or g0 is None:
                    break
                bench.tap(r, "F3")
                time.sleep(2.5)
            if r.state.get("ghz"):
                r.send("set gsdr 0")
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== The SDR transmitter's FM, checked into the daemon's test device (g-sdr-tx-fm, in part) ========

def t_g_sdr_tx_file(o):
    """On the X6200, nothing on the air: an SDR daemon of the test's own with its test device (x6x00-rtlspec -F -S
    rtlspec-test -T /tmp/bench_tx.iq) beside the GUI's; tools/rtlspec/tx_check.py drive asks it for transmissions off
    the amateur bands (each refused: RTX NO), one with no voice (it ends by itself: IDLE, the 2 s rule) and one of 3 s
    of 1 kHz then 3 s of 2.5 kHz (ended by t 0); the file fetched and analysed here: the peak deviation under 5 kHz,
    the two tones where sent, a ramp at each end, little power beyond 12.5 kHz. The test daemon and its files gone
    after"""
    n = H.B
    r = o.r[n]
    res = {}
    here = os.path.dirname(os.path.abspath(__file__))
    chk = os.path.join(here, "..", "rtlspec", "tx_check.py")
    try:
        with o.step(f"{n}: the test daemon with its file device beside the GUI's; tx_check.py drive") as s:
            _upload(o, r, chk, "/tmp/bench_tx_check.py", 60)
            oa.ssh(r, f"rm -f /tmp/bench_tx.iq; {DAEMON} -F -S rtlspec-test -T /tmp/bench_tx.iq < /dev/null "
                      f"> /dev/null 2> /tmp/bench_tx_test.log & echo $! > /tmp/bench_tx_test.pid; sleep 2; true")
            out = oa.ssh(r, "python3 /tmp/bench_tx_check.py drive rtlspec-test 2>&1; true", 60)
            res["drive"] = [x for x in out.splitlines() if "RTX" in x][:14]
            no = sum(1 for x in out.splitlines() if "RTX NO" in x)
            idle = any("IDLE" in x for x in out.splitlines())
            if no < 6 or not idle:
                raise Refused(f"{n}: the test device's refusals {no} (8 asked), IDLE end {idle}: {res['drive']}")
            s.confirm(f"{no} refused, IDLE end")
        with o.step("the transmission analysed: deviation, tones, ramps, bandwidth") as s:
            local = os.path.join(o.st.run_dir, "g_sdr_tx.iq")
            subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", f"root@{r.host}:/tmp/bench_tx.iq", local],
                           check=True, timeout=120)
            a = subprocess.run(["python3", chk, "analyse", local], capture_output=True, text=True, timeout=300).stdout
            res["analyse"] = a.strip().splitlines()
            dev = re.search(r"deviation: peak (\d+) Hz", a)
            tones = [int(x) for x in re.findall(r"the tone at (\d+) Hz", a)]
            ramp = re.search(r"ramp up ([\d.-]+) ms, ramp down ([\d.-]+) ms", a)
            beyond = re.search(r"beyond \+- 12\.5 kHz: (-?[\d.]+) dB", a)
            bad = []
            if not dev or int(dev.group(1)) >= 5000:
                bad.append(f"peak deviation {dev.group(1) if dev else None} Hz (under 5000)")
            if len(tones) < 2 or abs(tones[0] - 1000) > 50 or abs(tones[1] - 2500) > 80:
                bad.append(f"tones {tones} (1000, 2500)")
            if not ramp or not 1 <= float(ramp.group(1)) <= 20 or not 1 <= float(ramp.group(2)) <= 20:
                bad.append(f"ramps {ramp.groups() if ramp else None} ms (5 ms each)")
            if not beyond or float(beyond.group(1)) > -20:
                bad.append(f"power beyond 12.5 kHz {beyond.group(1) if beyond else None} dB (under -20)")
            if bad:
                raise Refused(f"the transmission's FM: {bad}")
            s.confirm(f"deviation {dev.group(1)} Hz, tones {tones}, ramps {ramp.groups()}, beyond {beyond.group(1)} dB")
        return True, f"the SDR transmitter's FM into its test device: {res.get('analyse')}", res
    except (Refused, subprocess.SubprocessError, OSError) as e:
        return _err(e, res)
    finally:
        oa.ssh(r, "kill $(cat /tmp/bench_tx_test.pid) 2>/dev/null; rm -f /tmp/bench_tx.iq /tmp/bench_tx_test.pid "
                  "/tmp/bench_tx_check.py; true")


# ======== LISTEN BOTH: on the speaker, and on Bluetooth headphones (sentry-both-mix-headphones) ========

def t_both_speaker(o):
    """On each radio with an SDR, no headphones: A's LISTEN BOTH (sentry_hear_a 2, heard 2): on the speaker the stick
    alone with the base in play mode (play 1); LISTEN the X6200 again: play 0. LISTEN put back"""
    res = {}
    try:
        for n, r in _sdr_ones(o):
            with o.step(f"{n}: LISTEN BOTH on the speaker: play mode; the X6200: none") as s:
                with oa.cfg_kept(r, {"sentry_hear_a": HEARD_BOTH}):
                    bench.open_page(r, "A")
                    _heard(r, HEARD_BOTH)
                    r.wait("play 1", lambda: int(r.state.get("play") or 0) == 1, 5)
                    res[n] = {"both": (r.state.get("heard"), r.state.get("play"))}
                    _heard(r, HEARD_X6200)
                    r.wait("play 0", lambda: int(r.state.get("play") or 0) == 0, 5)
                    res[n]["x6200"] = (r.state.get("heard"), r.state.get("play"))
                s.confirm(str(res[n]))
        return True, f"BOTH on the speaker is the stick in play mode: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_both_headphones(o):
    """The X6200 with Bluetooth headphones connected (the owner's word): A's LISTEN BOTH: the legend 'VOLUME nn (RTL
    nn)', each its own level; the base not in play mode (play 0: the mix is on the headphones); the headphones
    disconnected: play 1 (the stick alone on the speaker). LISTEN put back"""
    H.owner_gate("bt", "Bluetooth headphones connected to the X6200")
    n = H.B
    r = o.r[n]
    res = {}
    try:
        with oa.cfg_kept(r, {"sentry_hear_a": HEARD_BOTH}):
            with o.step(f"{n}: LISTEN BOTH with the headphones: the legend's two levels, play 0") as s:
                bench.open_page(r, "A")
                _heard(r, HEARD_BOTH)
                time.sleep(1.5)
                p = oa.shot(o, r, f"{n} both legend")
                t = oa.ocr(p, oa.LEGEND_BOX, scale=4, psm=7, stretch=True).upper() if p else ""
                res["legend"] = " ".join(t.split())[:100]
                res["play"] = int(r.state.get("play") or 0)
                if not re.search(r"VOLUME\s*[0-9O@]+\s*\(\s*RT[L1I]\s*[0-9O@]+\s*\)", t) or res["play"] != 0:
                    raise Refused(f"{n}: BOTH with headphones: legend {res['legend']!r}, play {res['play']}")
                s.confirm(f"{res['legend']!r}, play 0")
            H.owner_gate("hands", "the X6200's Bluetooth headphones switched off for a moment")
            with o.step(f"{n}: the headphones off: the speaker's BOTH, play 1") as s:
                _ask(o, r, "switch the bluetooth headphones off for a moment", lambda: int(r.state.get("play") or 0)
                     == 1, 120, "play 1 (the speaker's BOTH)")
                res["speaker"] = int(r.state.get("play") or 0)
                s.confirm("play 1")
        return True, f"BOTH mixed on the headphones, the stick alone on the speaker: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== The SDR pool's panel (pool-panel-keys) and the speaker's player (pool-speaker-player) ========

def _pool_open(r):
    import suite_cover_b as cb
    cb.sys_open(r, r.host, "POOL")
    time.sleep(1.5)


def t_pool_one(o):
    """On each radio with one SDR: F SYSTEM > SDR POOL: its row names B's user ('B <MHz> <mode> HEARD/MUTED'); F2 on
    B's own refused (OSD 'B'S SDR', nothing stopped: /mnt/sdr_pool as found); F3 hears or mutes it (heard follows, back
    again); F4 asks a watch: NO RTL FREE with no spare. F's choice, LISTEN and the pool's file as found"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _sdr_ones(o):
            if len(_kinds(_usb(r), "RTL", "HACKRF", "BLADERF")) > 1:
                res[n] = "more than one SDR: pool-panel-kraken's"
                continue
            i0 = cb.gstate(r.host).get("s.sys")
            heard0 = r.state.get("heard")
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/sdr_pool"):
                try:
                    with o.step(f"{n}: the SDR POOL panel: B's row, F2 refused, F3 hear/mute, F4 NO RTL FREE") as s:
                        p0 = oa.ssh(r, "cat /mnt/sdr_pool 2>/dev/null; true")
                        _pool_open(r)
                        _, t = _read(o, r, f"{n} pool")
                        out["row B"] = bool(re.search(r"SDR\s*POOL", t)) and bool(re.search(r"\bB\s+\d", t))
                        labels = _fk(r)
                        bench.tap(r, "F2")
                        time.sleep(0.4)
                        _, t2 = _read(o, r, f"{n} pool f2")
                        out["F2 refused"] = bool(re.search(r"B.S\s*SDR|KEEPS\s*ONE", t2)) and \
                            oa.ssh(r, "cat /mnt/sdr_pool 2>/dev/null; true") == p0
                        h1 = r.state.get("heard")
                        bench.tap(r, "F3")
                        flip = _until(lambda: r.state.get("heard") != h1, 4)
                        bench.tap(r, "F3")
                        back = _until(lambda: r.state.get("heard") == h1, 4)
                        out["F3"] = bool(flip) and bool(back)
                        bench.tap(r, "F4")
                        time.sleep(0.4)
                        _, t4 = _read(o, r, f"{n} pool f4")
                        out["F4"] = bool(re.search(r"NO\s*RTL\s*FREE", t4))
                        out["labels"] = labels
                        bench.tap(r, "F5")
                        if not all(v for k, v in out.items() if k != "labels"):
                            raise Refused(f"{n}: the pool panel {out}")
                        s.confirm(str(out))
                finally:
                    cb.sys_back(r, r.host, i0)
                    if heard0 in (0, 1, 2, 3):
                        r.send(f"set heard {heard0}")
        return True, f"the SDR pool panel's keys with one SDR: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_pool_speaker(o):
    """On each radio with an SDR: A's LISTEN the SDR, heard (play 1); SCAN CFG's F4 Rec starts the RX recorder (another
    play-mode user) and F4 again stops it: play is 1 again within a second of the stop. The recording taken away,
    LISTEN put back"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _sdr_ones(o):
            before = set(oa.ssh(r, "ls /mnt/rec 2>/dev/null; true").split())
            new = []
            with oa.cfg_kept(r, {"sentry_hear_a": HEARD_SDR}):
                try:
                    with o.step(f"{n}: the SDR heard on A, the recorder started and stopped: play 1 again in 1 s") as s:
                        bench.open_page(r, "A")
                        _heard(r, HEARD_SDR)
                        r.wait("play 1", lambda: int(r.state.get("play") or 0) == 1, 5)
                        cb.cfg_open(r, "A")
                        bench.tap(r, "F4")
                        time.sleep(3.0)
                        during = int(r.state.get("play") or 0)
                        bench.tap(r, "F4")
                        t0 = time.time()
                        back = _until(lambda: int(r.state.get("play") or 0) == 1, 3, 0.05)
                        took = round(time.time() - t0, 2)
                        cb.cfg_close(r)
                        new = [f for f in oa.ssh(r, "ls /mnt/rec 2>/dev/null; true").split() if f not in before]
                        res[n] = {"during": during, "back": bool(back), "took s": took, "recordings": len(new)}
                        if not back or took > 1.0 or not new:
                            raise Refused(f"{n}: the recorder over B's player: {res[n]}")
                        s.confirm(str(res[n]))
                finally:
                    for f in new:
                        if f.startswith("REC_") and "/" not in f:
                            oa.ssh(r, f"rm -f /mnt/rec/{f}")
        return True, f"the recorder's end gives the speaker back to B's player: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_pool_hub_poll(o):
    """The X6200's kernel patch for many RTL streams (9104): /sys/module/musb_hdrc/parameters/hub_poll_ms 1000 and
    nothing in dmesg of 'bulk-in queues share ep1'. The five streams themselves: airspace-kraken"""
    res = {}
    r = o.r[H.B]
    try:
        v = oa.ssh(r, "cat /sys/module/musb_hdrc/parameters/hub_poll_ms 2>/dev/null; true").strip()
        share = oa.ssh(r, "dmesg | grep -c 'bulk-in queues share ep1'; true").strip()
        res = {"hub_poll_ms": v, "share lines": share}
        if v != "1000" or (share.isdigit() and int(share) > 0):
            return False, f"{H.B}: {res}", res
        return True, f"{H.B}: hub polled each 1000 ms, no shared bulk-in queue: {res}", res
    except Refused as e:
        return _err(e, res)


# ======== The KrakenSDR: the pool's users, AIRSPACE's spares, page I, five streams (pool-priorities,
#          airspace-kraken-spares, df-kraken-streams, pool-five-streams, pool-panel-keys) ========

def _kraken(have):
    return len(_kinds(have, "RTL")) >= 5


def _pool_rows(o, r, label):
    _pool_open(r)
    _, t = _read(o, r, label)
    bench.tap(r, "F5")
    return t


def t_airspace_kraken(o):
    """The X6200 with the KrakenSDR on HOST (its five RTLs; the owner's hands when not there): the SDR POOL panel names
    each RTL's user (B on one); AIRSPACE open: every free RTL listens (as many dump1090-fa as free RTLs, at most
    seven), B stays B, the pool's rows say AIRSPACE ADS-B 1090, five streams at once with no 'bulk-in queues share ep1'
    in dmesg; AIRSPACE closed: one dump1090 left (the first spare). Page I: every Kraken row PAGE I DIRECTION FINDER,
    the antenna rows CH0-CH3 streaming and CH4 GONE while B has its stick, /tmp/x6x00-df.log's streams. Its pool's
    panel keys: F2 stops a spare (STOPPED, /mnt/sdr_pool lists it), F2 starts it, F4 watches B's channel on a free one
    (a -W daemon), F1 uses another on B. Everything put back"""
    import suite_cover_b as cb
    n = H.B
    r = o.r[n]
    res = {}
    _need(o, n, _kraken, "the KrakenSDR (five RTLs, on its own power)")
    i0 = cb.gstate(r.host).get("s.sys")
    try:
        with oa.file_kept(r, "/mnt/sdr_pool", "/mnt/rtl_watch"):
            with o.step(f"{n}: the pool's rows: each RTL and its user") as s:
                t = _pool_rows(o, r, f"{n} pool kraken")
                res["rows"] = len(re.findall(r"RT[L1I]\s?\d", t))
                if res["rows"] < 5 or not re.search(r"\bB\s+\d", t):
                    raise Refused(f"{n}: the pool panel lists {res['rows']} RTLs ({' '.join(t.split())[:160]!r})")
                s.confirm(f"{res['rows']} RTL rows, B's among them")
            with o.step(f"{n}: AIRSPACE open: a dump1090 on each free RTL, five streams; closed: one left") as s:
                r.send("open sentry H")
                r.wait("AIRSPACE", lambda: r.state.get("win") == "Airspace", 10)
                time.sleep(12.0)
                dumps = _procs(r, "dump1090-fa")
                share = oa.ssh(r, "dmesg | grep -c 'bulk-in queues share ep1'; true").strip()
                bench.close_apps(r)
                bench.open_page(r, "A")
                left = _until(lambda: _procs(r, "dump1090-fa") <= 1, 30, 2.0)
                res["airspace"] = {"dump1090 open": dumps, "share lines": share, "one left closed": bool(left)}
                if dumps < 3 or (share.isdigit() and int(share)) or not left:
                    raise Refused(f"{n}: AIRSPACE's spares {res['airspace']} (4 free RTLs: 4 dump1090 wanted)")
                s.confirm(str(res["airspace"]))
            with o.step(f"{n}: page I: the Kraken's rows PAGE I, CH0-CH3 streaming, CH4 GONE with B on it") as s:
                r.send("open sentry I")
                r.wait("page I", lambda: r.state.get("win") == "Direction finder", 10)
                time.sleep(10.0)
                _, t = _read(o, r, f"{n} df kraken")
                log = oa.ssh(r, "tail -20 /tmp/x6x00-df.log 2>/dev/null; true")
                res["df"] = {"CH4 GONE": bool(re.search(r"GONE", t)), "CH rows": len(re.findall(r"CH\s?[0-4]", t)),
                             "log": " ".join(log.split())[-120:]}
                bench.close_apps(r)
                if res["df"]["CH rows"] < 4 or not res["df"]["CH4 GONE"]:
                    raise Refused(f"{n}: page I with the Kraken {res['df']}")
                s.confirm(str(res["df"]))
            with o.step(f"{n}: the pool's keys on a spare: F2 stop and start, F4 a watch") as s:
                bench.open_page(r, "A")
                _pool_open(r)
                r.take_control()
                r.send("knob mfk 3")
                time.sleep(0.6)
                bench.tap(r, "F2")
                time.sleep(1.0)
                stopped = oa.ssh(r, "cat /mnt/sdr_pool 2>/dev/null; true").strip()
                bench.tap(r, "F2")
                time.sleep(1.0)
                started = oa.ssh(r, "cat /mnt/sdr_pool 2>/dev/null; true").strip()
                bench.tap(r, "F4")
                w = _until(lambda: _watch_pids(r), 12, 1.0)
                bench.tap(r, "F4")
                time.sleep(1.0)
                bench.tap(r, "F5")
                res["keys"] = {"stopped listed": bool(stopped), "started again": stopped != started,
                               "watch daemon": bool(w)}
                if not all(res["keys"].values()):
                    raise Refused(f"{n}: the pool's keys {res['keys']}")
                s.confirm(str(res["keys"]))
        return True, f"the Kraken in the pool, AIRSPACE and page I: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for _ in _watch_pids(r):
            bench.open_page(r, "B")
            _hold(r, "F4", 1.6)
            break
        cb.sys_back(r, r.host, i0)
        oa.home_both(o)


# ======== AIRSPACE: forgetting the list; ACARS (airspace-f5-held-forget, acars-view) ========

AS_ZERO = str.maketrans("@OoDQ", "00000")


def _airspace_head(t):
    """AIRSPACE's head (LIVE, HISTORY) from its OCR passes, the most common pair, None unread. The pixel font's
    slashed zero reads '@', 'O' or 'D' (12-05: '1 LIVE @ HISTORY' just after F5 held, one pass '981 LIVE')"""
    got = [(int(a.translate(AS_ZERO)), int(b.translate(AS_ZERO)))
           for a, b in re.findall(r"(?<![\w@])([\d@OoDQ]{1,3})\s*LIVE\s+([\d@OoDQ]{1,3})\s*HISTORY", t)]
    return collections.Counter(got).most_common(1)[0][0] if got else None


def _airspace_counts(o, r, label):
    return _airspace_head(_read(o, r, label, (0, 0, 800, 50))[1])


def t_airspace_forget(o):
    """AIRSPACE on each radio with an SDR, both listening at once: aircraft listed (LIVE and HISTORY in the head, up to
    4 minutes); F5 held: the list forgotten (0 HISTORY at once), filling again (LIVE again within 2 minutes). A radio
    that hears no aircraft in those 4 minutes has nothing to forget: LOOK, saying whether the other heard any (12-05
    05:08: the X6200 heard none, 0.0 MSG/S, the internet's feed had one aircraft within 100 km an hour before: the sky,
    not the receiver, is judged by running it again by day)"""
    res = {}
    try:
        ones = _sdr_ones(o)
        for n, r in ones:
            r.send("open sentry H")
        for n, r in ones:
            r.wait("AIRSPACE", lambda r=r: r.state.get("win") == "Airspace", 10)
        heard, end = {}, time.time() + 240
        with o.step(f"{'/'.join(n for n, _ in ones)}: AIRSPACE: aircraft listed within 4 minutes") as s:
            while time.time() < end and len(heard) < len(ones):
                for n, r in ones:
                    if n not in heard:
                        c = _airspace_counts(o, r, f"{n} airspace counts")
                        if c and sum(c) > 0:
                            heard[n] = c
                if len(heard) < len(ones):
                    time.sleep(10.0)
            s.confirm(f"heard {heard}" if heard else "none heard")
        quiet = [n for n, _ in ones if n not in heard]
        for n, r in ones:
            if n not in heard:
                res[n] = {"heard": None}
                continue
            with o.step(f"{n}: AIRSPACE: F5 held: forgotten, filling again") as s:
                _hold(r, "F5", 1.6)
                time.sleep(0.6)
                c1 = _airspace_counts(o, r, f"{n} airspace forgot")
                c2 = _until(lambda: (lambda c: c if c and c[0] > 0 else None)(
                    _airspace_counts(o, r, f"{n} airspace again")), 120, 6.0)
                res[n] = {"before": heard[n], "forgot": c1, "again": c2}
                if not c1 or c1[1] != 0 or not c2:
                    raise Refused(f"{n}: F5 held: {res[n]}")
                s.confirm(str(res[n]))
        for _, r in ones:
            bench.close_apps(r)
        if quiet:
            others = [n for n in heard]
            return None, (f"{', '.join(quiet)}: no aircraft heard in 4 minutes at {time.strftime('%H:%M')} "
                          f"({'the other heard some: ' + ', '.join(others) if others else 'neither radio heard one'}"
                          f"): nothing to forget; run again by day. {res}"), res
        return True, f"AIRSPACE's list forgotten and filled again: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_acars(o):
    """AIRSPACE on each radio with an SDR: F5 VIEW: ACARS (the list 'ACARS: NEWEST FIRST', the line 'ACARS 130.0-131.7
    MHZ n MESSAGES'), messages within 5 minutes (an airband antenna, after ~06:00 local), the daemon's log naming no
    trouble; F5 again: the ADS-B scope (1090 MHZ ... MSG/S)"""
    res = {}
    try:
        for n, r in _sdr_ones(o):
            with o.step(f"{n}: AIRSPACE F5: ACARS, messages within 5 minutes, F5: ADS-B again") as s:
                r.send("open sentry H")
                r.wait("AIRSPACE", lambda: r.state.get("win") == "Airspace", 10)
                time.sleep(2.0)
                bench.tap(r, "F5")
                time.sleep(2.5)
                _, t = _read(o, r, f"{n} acars")
                head = bool(re.search(r"ACARS", t)) and bool(re.search(r"NEWEST\s*FIRST|130[.,]0", t))
                msgs = _until(lambda: (lambda m: int(m.group(1)) if m and int(m.group(1)) > 0 else None)(
                    re.search(r"(\d+)\s*MESSAGES", _read(o, r, f"{n} acars count")[1])), 300, 15.0)
                bench.tap(r, "F5")
                time.sleep(2.0)
                _, t2 = _read(o, r, f"{n} adsb again")
                # the scope's figures in the pixel font: '1090 MHZ' read '1898 MHZ' and 'I090 MH2' (12-05)
                back = oa.ocr_alike(t2, "1090 MHZ")
                res[n] = {"ACARS view": head, "messages": msgs, "ADS-B again": back}
                bench.close_apps(r)
                if not head or not msgs or not back:
                    raise Refused(f"{n}: ACARS {res[n]}")
                s.confirm(str(res[n]))
        return True, f"ACARS decoded and the view back to ADS-B: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== AIRSPACE with a GNS 5890 (airspace-auto-open; airspace-multi-receivers, airspace-receiver-choice,
#          airspace-closed-serial-continues) ========

def t_airspace_auto_open(o):
    """The X6200 with only a GNS 5890 for ADS-B (its RTL-SDR off the HOST port: the owner's hands): the GUI restarted
    (planned): AIRSPACE opens by itself within seconds; page A asked: it does not open again by itself"""
    n = H.B
    r = o.r[n]
    res = {}
    _need(o, n, lambda h: bool(_kinds(h, "GNS", "MICRO")) and not _kinds(h, "RTL", "HACKRF", "BLADERF"),
          "only the GNS 5890 (the RTL-SDR stick out)", 300)
    try:
        with o.step(f"{n}: the GUI restarted with only the GNS 5890: AIRSPACE opens by itself") as s:
            _restart(o, n, "airspace-auto-open: the GNS 5890 alone at the start")
            opened = _until(lambda: r.state.get("win") == "Airspace", 20, 0.5)
            res["opened"] = bool(opened)
            if not opened:
                raise Refused(f"{n}: AIRSPACE did not open by itself (win {r.state.get('win')!r})")
            s.confirm("AIRSPACE open")
        with o.step(f"{n}: page A: AIRSPACE stays away") as s:
            r.send("open sentry A")
            r.wait("page A", lambda: r.state.get("pg") == "A", 8)
            again = _until(lambda: r.state.get("win") == "Airspace", 15, 0.5)
            res["reopened"] = bool(again)
            if again:
                raise Refused(f"{n}: AIRSPACE opened again by itself after page A")
            s.confirm("stayed on A")
        return True, f"AIRSPACE opened for the GNS 5890 alone, not again: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_airspace_gns_rtl(o):
    """The X6200 with a GNS 5890 and its RTL-SDR (the owner's hands for the GNS): adsb_rx's choice forgotten, AIRSPACE
    asks '2 RECEIVERS HERE CAN HEAR 1090 MHZ. WHICH?'; chosen (the push), reopened: not asked; F4 LISTEN steps the
    choice (GNS 5890, RTL-SDR, BOTH) and dump1090 follows (running only with the RTL's in it); BOTH: the head names
    'GNS 5890 + RTL-SDR' and the TARGET box both; closed 2 minutes with BOTH: the GNS 5890 kept listening (HISTORY
    over the time away). adsb_rx put back"""
    n = H.B
    r = o.r[n]
    res = {}
    _need(o, n, lambda h: bool(_kinds(h, "GNS", "MICRO")) and bool(_kinds(h, "RTL")), "the GNS 5890 beside the RTL-SDR")
    try:
        with oa.cfg_kept(r, {"adsb_rx": 0}):
            with o.step(f"{n}: AIRSPACE asks which receiver; chosen; not asked again") as s:
                r.send("open sentry H")
                r.wait("AIRSPACE", lambda: r.state.get("win") == "Airspace", 10)
                time.sleep(4.0)
                _, t = _read(o, r, f"{n} airspace which")
                res["asked"] = bool(re.search(r"RECEIVERS\s*HERE.*WHICH", " ".join(t.split())))
                bench.tap(r, "MFK")
                time.sleep(1.5)
                bench.close_apps(r)
                r.send("open sentry H")
                r.wait("AIRSPACE again", lambda: r.state.get("win") == "Airspace", 10)
                time.sleep(4.0)
                _, t2 = _read(o, r, f"{n} airspace again")
                res["asked again"] = bool(re.search(r"RECEIVERS\s*HERE", t2))
                if not res["asked"] or res["asked again"]:
                    raise Refused(f"{n}: AIRSPACE's question {res}")
                s.confirm(str(res))
            with o.step(f"{n}: F4 LISTEN steps the choice, dump1090 follows; BOTH names both") as s:
                seen = []
                for _ in range(4):
                    bench.tap(r, "F4")
                    time.sleep(6.0)
                    _, t = _read(o, r, f"{n} airspace listen")
                    d = _procs(r, "dump1090-fa")
                    seen.append(("BOTH" if re.search(r"GNS\s*5890\s*\+\s*RT", t) else "GNS" if "GNS" in t else
                                 "RTL" if re.search(r"RT[L1I].?SDR", t) else "?", d))
                res["listen"] = seen
                if not any(x[0] == "BOTH" for x in seen) or not any(x[0] == "GNS" and x[1] == 0 for x in seen):
                    raise Refused(f"{n}: F4 LISTEN's steps {seen}")
                for _ in range(4):
                    _, t = _read(o, r, f"{n} airspace to both")
                    if re.search(r"GNS\s*5890\s*\+\s*RT", t):
                        break
                    bench.tap(r, "F4")
                    time.sleep(6.0)
                s.confirm(str(seen))
            with o.step(f"{n}: BOTH, closed 2 minutes: the GNS 5890 went on listening") as s:
                c0 = _airspace_counts(o, r, f"{n} airspace before away")
                bench.close_apps(r)
                bench.open_page(r, "A")
                time.sleep(120)
                r.send("open sentry H")
                r.wait("AIRSPACE back", lambda: r.state.get("win") == "Airspace", 10)
                time.sleep(2.0)
                c1 = _airspace_counts(o, r, f"{n} airspace after away")
                res["away"] = (c0, c1)
                if not c1 or sum(c1) == 0:
                    raise Refused(f"{n}: after 2 minutes away AIRSPACE lists {c1} (before {c0})")
                s.confirm(f"{c0} -> {c1}")
        return True, f"AIRSPACE's receivers chosen, stepped, both, kept listening: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== Page I: F4 CAL on the test source; the antenna side (df-f4-cal, df-antenna-calibration) ========

def t_df_cal(o):
    """Page I on both with its test source (/mnt/df_synth: x6x00-df -T, no sticks): F4 calibrates now (CALIBRATING, the
    daemon's calibrations up one, their age back near 0); F4 held steps how often (cfg cal to the next of off, 30 s,
    1, 2, 5, 10 min; F4's label CAL NOW <n>S); put back through /api/df, page I closed, its daemon gone"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            ip = cb.ip_of(r)
            c0, t0 = cb.df_cfg(cb.df_get(ip))
            cal0 = cb.df_get(ip)["cfg"].get("cal")
            out = res[n] = {}
            try:
                with o.step(f"{n}: page I's test source, F4: calibrated now; F4 held: the interval steps") as s:
                    d = cb.df_open(r, r.host, ip)
                    if not d.get("connected"):
                        raise Refused(f"{n}: page I's daemon not connected")
                    st0 = cb.df_get(ip).get("st", {})
                    bench.tap(r, "F4")
                    seen = set()
                    end, st1 = time.time() + 15, st0
                    while time.time() < end:
                        st1 = cb.df_get(ip).get("st", {})
                        seen.add(st1.get("state"))
                        if st1.get("cals", 0) > st0.get("cals", 0):
                            break
                        time.sleep(0.5)
                    out["cal"] = {"cals": (st0.get("cals"), st1.get("cals")), "age": (st0.get("cal_age"),
                                  st1.get("cal_age")), "states": sorted(x for x in seen if x)}
                    age = st1.get("cal_age")            # 0 just calibrated ('or 99' took it for none, 12-05)
                    if st1.get("cals", 0) <= st0.get("cals", 0) or (99 if age is None else age) > 10:
                        raise Refused(f"{n}: F4 on page I: {out['cal']}")
                    _hold(r, "F4", 1.6)
                    cal1 = cb.df_get(ip)["cfg"].get("cal")
                    lab = _fk(r)[3]
                    out["interval"] = {"cal": (cal0, cal1), "F4": lab}
                    if cal1 == cal0:
                        raise Refused(f"{n}: F4 held left the interval at {cal0} (F4 {lab!r})")
                    s.confirm(str(out))
            finally:
                try:
                    cb.df_set(ip, "cal", cal0)
                except Refused:
                    pass
                cb.df_close(r, r.host)
                cb.df_restore(ip, c0, t0)
        return True, f"page I's F4 calibrates and steps its interval: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def _antcal_lines(r):
    """The antenna side's entries in /mnt/df_antcal.txt: its lines but the '#' header the daemon writes with them (a
    whole count went 0 -> 4 -> 3 for one taken and forgotten, and the forgetting read as not done, 12-05)"""
    return int((oa.ssh(r, "grep -v '^#' /mnt/df_antcal.txt 2>/dev/null | grep -c .; true").strip() or "0").split()[0])


def t_df_antcal_source(o):
    """Page I on both with its test source: the antenna side taken on it (/api/df/set acal at its bearing now): the
    daemon's state TAKING then IN USE, /mnt/df_antcal.txt gains a line; Forget (acal_forget): the line gone. The file
    kept and put back byte for byte, page I closed. (A real array and a source at a known bearing: df-antcal-hackrf)"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            ip = cb.ip_of(r)
            c0, t0 = cb.df_cfg(cb.df_get(ip))
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/df_antcal.txt"):
                try:
                    with o.step(f"{n}: the antenna side taken on the test source, kept, forgotten") as s:
                        d = cb.df_open(r, r.host, ip)
                        if not d.get("connected"):
                            raise Refused(f"{n}: page I's daemon not connected")
                        _until(lambda: cb.df_get(ip).get("do", {}).get("bearing") is not None, 10, 0.5)
                        brg = cb.df_get(ip).get("do", {}).get("bearing")
                        n0 = _antcal_lines(r)
                        cb.df_set(ip, "acal", round(float(brg or 0), 1))
                        took = _until(lambda: _antcal_lines(r) > n0, 20, 1.0)
                        cb.df_set(ip, "acal_forget", 1)
                        gone = _until(lambda: _antcal_lines(r) <= n0, 10, 1.0)
                        out.update(bearing=brg, kept=bool(took), forgotten=bool(gone))
                        if not took or not gone:
                            raise Refused(f"{n}: the antenna side on the test source {out}")
                        s.confirm(str(out))
                finally:
                    cb.df_close(r, r.host)
                    cb.df_restore(ip, c0, t0)
        return True, f"the antenna side kept in /mnt/df_antcal.txt and forgotten: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_df_antcal_hackrf(o):
    """The X6200 with the KrakenSDR (the owner's hands) and the HackRF on 433.920 at minimum gain at a known bearing
    (the owner's word on the HackRF): page I on the carrier, F2 ARRAY's ANT CAL at that bearing: 'ANTENNA SIDE TAKEN
    AND IN USE: FIT ... % -> ... %' (the fit better after), /mnt/df_antcal.txt gains a line, used (IN USE) within 2 %
    of its frequency; Forget removes it. The file put back byte for byte"""
    import suite_cover_b as cb
    H.owner_gate("hackrf", "the HackRF at a known bearing from the Kraken's array, 433.920 at minimum gain")
    n = H.B
    r = o.r[n]
    res = {}
    _need(o, n, _kraken, "the KrakenSDR (five RTLs, on its own power) with its array")
    brg = int(os.environ.get("X6X00_DF_SOURCE_DEG", "0"))
    ip = cb.ip_of(r)
    c0, t0 = cb.df_cfg(cb.df_get(ip))
    try:
        with oa.file_kept(r, "/mnt/df_antcal.txt"):
            with o.step(f"{n}: page I on 433.920 with the HackRF's carrier, ANT CAL at {brg} deg") as s:
                r.send("open sentry I")
                r.wait("page I", lambda: r.state.get("win") == "Direction finder", 10)
                cb.df_set(ip, "target", 433920000)
                time.sleep(8.0)
                n0 = _antcal_lines(r)
                with _hackrf_send(o, "df-antcal-hackrf", 433920000, 20) as hk:
                    time.sleep(4.0)
                    cb.df_set(ip, "acal", brg)
                    took = _until(lambda: _antcal_lines(r) > n0, 14, 1.0)
                    _, t = _read(o, r, f"{n} antcal")
                    hk.done(2)
                m = re.search(r"FIT\D+(\d+)\s*%\s*->\s*(\d+)\s*%", t)
                res["taken"] = {"line": bool(took), "fit": m.groups() if m else None}
                cb.df_set(ip, "acal_forget", 1)
                gone = _until(lambda: _antcal_lines(r) <= n0, 10, 1.0)
                res["forgotten"] = bool(gone)
                if not took or not gone or (m and int(m.group(2)) < int(m.group(1))):
                    raise Refused(f"{n}: ANT CAL on the HackRF's carrier {res}")
                s.confirm(str(res))
        return True, f"the antenna side taken on a known source and forgotten: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        cb.df_close(r, r.host)
        cb.df_restore(ip, c0, t0)
        oa.home_both(o)


# ======== Two SDRs held by serial; a stick gone for good replaced (pool-serial-hold-reassign) ========

def t_pool_reassign(o):
    """The X6200 with two SDRs (the owner's hands): B's stick pulled out for good: within about 3 s B is on the other
    (the daemon's log opens it by serial); plugged back quickly instead: the same stick kept"""
    n = H.B
    r = o.r[n]
    res = {}
    _need(o, n, _two_sdrs, "a second SDR beside B's")
    try:
        bench.open_page(r, "B")
        with o.step(f"{n}: B's stick out a moment and back: kept") as s:
            log0 = int(oa.ssh(r, "wc -l < /tmp/rtlspec.log").strip() or 0)
            _ask(o, r, "pull B's SDR out and plug it straight back (within a second)",
                 lambda: "of" in oa.ssh(r, f"tail -n +{log0 + 1} /tmp/rtlspec.log | grep -c 'RTL.* of'; true"), 120,
                 "the stick back")
            time.sleep(6.0)
            lines = oa.ssh(r, f"tail -n +{log0 + 1} /tmp/rtlspec.log; true")
            res["moment"] = re.findall(r"RTL(\d) of (\d) \(serial (\S+)", lines)[-2:]
            s.confirm(str(res["moment"]))
        with o.step(f"{n}: B's stick out for good: B on the other within seconds") as s:
            log0 = int(oa.ssh(r, "wc -l < /tmp/rtlspec.log").strip() or 0)
            _ask(o, r, "pull B's SDR out and leave it out", lambda: len(_kinds(_usb(r), "RTL", "HACKRF",
                                                                                "BLADERF")) == 1, 120,
                 "one SDR left")
            other = _until(lambda: re.findall(r"RTL(\d) of (\d) \(serial (\S+)", oa.ssh(
                r, f"tail -n +{log0 + 1} /tmp/rtlspec.log; true")), 15, 1.0)
            res["replaced"] = other[-1] if other else None
            _ask(o, r, "plug B's first SDR back in", lambda: _two_sdrs(_usb(r)), 120, "both SDRs again")
            if not other or r.state.get("sdr") != 1:
                raise Refused(f"{n}: B not on the other SDR after its own went: {res}")
            s.confirm(str(res["replaced"]))
        return True, f"B's stick held by serial, replaced when gone for good: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== A mouse on the Sentry (sentry-touch-mouse-tap, f-nifog-tap, sentry-scroll-bars' press) ========

def t_sentry_mouse(o):
    """The X6200 with the Rii X1's touchpad (Bluetooth, the owner's word) and someone at it: Mouse on; on C a click on
    a row plays it (C's choice moves to it); on E a click on the rows' scroll bar chooses the row at that height (E's
    row moves far); on F's NIFOG a click on the page's lower half scrolls a window down (nfy up), on its upper half up.
    Each step asked on the banner and waited for in the radio's state"""
    import suite_cover_b as cb
    H.owner_gate("bt", "the Rii X1 keyboard's touchpad paired with the X6200, Mouse on")
    H.owner_gate("hands", "someone at the X6200 to click as the banner asks")
    n = H.B
    r = o.r[n]
    res = {}
    h = r.host
    g0 = cb.gstate(h)
    try:
        with o.step(f"{n}: C: a click on another row chooses it") as s:
            bench.open_page(r, "C")
            sel0 = cb.gstate(h).get("s.gsel")
            _ask(o, r, "click a C LOG row other than the one marked", lambda: cb.gstate(h).get("s.gsel") != sel0, 120,
                 "C's choice moved")
            res["C"] = (sel0, cb.gstate(h).get("s.gsel"))
            s.confirm(str(res["C"]))
        if r.state.get("sdr") == 1:
            with o.step(f"{n}: B: a click on another channel in its picture takes it") as s:
                bench.open_page(r, "B")
                b0 = int(r.state.get("bhz") or 0)
                _ask(o, r, "click a place in b's picture away from its bracket",
                     lambda: abs(int(r.state.get("bhz") or 0) - b0) >= 12500, 120, "B's channel moved")
                res["B"] = (b0, int(r.state.get("bhz") or 0))
                r.send(f"set bch {b0}")
                s.confirm(str(res["B"]))
        with o.step(f"{n}: E: a click low on the rows' scroll bar chooses a row far down") as s:
            _e_open(r)
            cb.pick(r, h, "s.drow", 0, cb.EMER_N)
            _ask(o, r, "click the bottom of the thin bar right of the list", lambda: (cb.gstate(h).get("s.drow") or 0)
                 > 30, 120, "E's row far down")
            res["E"] = cb.gstate(h).get("s.drow")
            s.confirm(f"row {res['E']}")
        with o.step(f"{n}: NIFOG: a click low scrolls down, high scrolls up") as s:
            cb.sys_open(r, h, "NIFOG")
            time.sleep(2.0)
            y0 = cb.gstate(h).get("s.nfy", 0)
            _ask(o, r, "click the lower half of the nifog page", lambda: cb.gstate(h).get("s.nfy", 0) > y0, 120,
                 "NIFOG scrolled down")
            y1 = cb.gstate(h).get("s.nfy", 0)
            _ask(o, r, "click the upper half of the nifog page", lambda: cb.gstate(h).get("s.nfy", 0) < y1, 120,
                 "NIFOG scrolled up")
            res["NIFOG"] = (y0, y1, cb.gstate(h).get("s.nfy", 0))
            bench.tap(r, "F2")
            s.confirm(str(res["NIFOG"]))
        return True, f"the mouse's clicks on C, E's bar and NIFOG: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        cb.e_back(r, h, g0.get("s.dsel"), g0.get("s.drow"))
        cb.sys_back(r, h, g0.get("s.sys"))
        oa.home_both(o)


def t_scancfg_tap_mark(o, s, l):
    """A mouse's marks on A's picture (the X6200 listening, the Rii X1's touchpad, someone at it): s sends a 1 kHz tone
    in USB on 14.200 at 0.1 W; l's A clicked once on the carrier: marked (A stops nowhere else 10 s), clicked again:
    stopped there and held (alock on it, aheld 1). C LOG put back, A let go"""
    H.owner_gate("bt", "the Rii X1 keyboard's touchpad paired with the X6200, Mouse on")
    H.owner_gate("hands", "someone at the X6200 to click A's picture twice on the carrier")
    L = o.r[l]
    res, said = {}, []
    before = _c_kept(L)
    try:
        with o.step(f"both on 14.200 USB, {l} on page A") as st:
            o.changing += 1
            try:
                bench.open_page(L, "A")
                bench.open_page(o.r[s], "A")
                o.both({"freq": 14200000, "mode": USB})
            finally:
                o.changing -= 1
            st.confirm("ready")

        def body(watch):
            th = threading.Thread(target=lambda: bench.tci_send(o.r[s], [[1000, 13.0]], max_s=14.0, watch=watch))
            th.start()
            try:
                _ask(o, L, "click the carrier in a's picture twice now", lambda: int(L.state.get("aheld") or 0) == 1 and
                     abs(int(L.state.get("alock") or 0) - 14201000) <= 1500, 12, "A held on the carrier")
                res["lock"] = {"alock": L.state.get("alock"), "aheld": L.state.get("aheld")}
            finally:
                th.join(20)
        with bench.apart({"freq": bench.STEPPED}, f"scancfg-tap-mark: {l}'s A stops on the carrier the mouse marks"):
            H.over(o, s, l, 14200000, USB, f"scancfg-tap-mark {s}>{l}", body, pages=False)
        return True, f"{l}'s A marked and held on {s}'s carrier by two clicks: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            _c_back(o, l, L, before, said)
            bench.ensure(L, {"freq": 14200000, "mode": USB})
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== The Scanner's speaker while it looks (scanner-quiet-while-looking) ========

def _scanner_quiet_one(o, n, r):
    import orch_cov_gaps as gp
    names = ("Scanner",)
    out = {}
    for _ in range(6):
        t0 = time.time()
        oa.press_label(r, r"^Source$", names)
        said = oa.wait_msg(r, t0, r"^Source: ", 4)
        if said.startswith("Source: CB"):
            break
    oa.press(r, "MFK", names, rest=0.3)         # Start
    r.wait("scanning", lambda: gp._run_label(r) == "Pause", 4)
    steps, muted, t0, last = 0, [], time.time(), int(r.state.get("freq") or 0)
    while time.time() - t0 < 6.0:
        f = int(r.state.get("freq") or 0)
        if f != last:
            steps += 1
            last = f
        muted.append(int(r.state.get("muted") or 0))
        time.sleep(0.05)
    oa.press(r, "MFK", names, rest=1.0)         # Pause: stopped, the speaker back
    paused = int(r.state.get("muted") or 0)
    r.send("close")
    r.wait("the Scanner closed", lambda: oa.win(r) != "Scanner", 6)
    time.sleep(0.8)
    out.update(steps=steps, muted_share=round(sum(muted) / max(1, len(muted)), 2), paused=paused,
               closed=int(r.state.get("muted") or 0))
    if steps < 2 or out["muted_share"] < 0.95 or paused or out["closed"]:
        raise Refused(f"{n}: the Scanner's speaker while it looks {out} (muted all the while, not once paused or "
                      f"closed)")
    return out


def t_scanner_quiet(o):
    """The Scanner on both, receive only, Source CB: while it looks (steps going on) the speaker is muted (the state's
    muted 1 every 50 ms sample: the scan's mute, no burst at each step); paused and closed it is not (muted 0). Both
    back on 14.200 USB"""
    res = {}
    try:
        with o.step("both by hand on page A, 14.200 USB, the Scanner open") as s:
            oa.page_both(o, "A")
            H.in_parallel(o, lambda n, r: (r.send("knob main 1"), time.sleep(1.0)))
            o.both({"freq": 14200000, "mode": USB})
            oa.open_both(o, 127, "Scanner", same=False)
            s.confirm("open")
        with o.step("each: the speaker muted while it looks, not paused or closed") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "scanner-quiet: each radio scans CB at its own pace"):
                res = oa.each(o, lambda n, r: _scanner_quiet_one(o, n, r), wait=90)
            s.confirm(str(res))
        return True, f"the Scanner's speaker quiet while it looks: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ======== PSK's Text scrolled back (psk-text-scrollback) ========

PSK_LINES = ["Q1TST LINE 1", "Q1TST LINE 2", "Q1TST LINE 3", "Q1TST LINE 4", "Q1TST LINE 5"]


def _psk_over(o, s, l, f, m, text, label):
    import digimodes
    S = o.r[s]
    x = digimodes.psk31_audio(text)
    local = os.path.join(o.st.run_dir, f"psk_scroll_{s}.raw")
    secs = digimodes.write_raw(x, local)
    if secs > 14:
        raise Refused(f"the PSK text {secs:.1f} s: longer than an over")
    subprocess.run(["scp", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/tmp/bench_digi.raw"], check=True)

    def body(watch):
        bench.tci_send(S, None, max_s=secs + 2, watch=watch, file="/tmp/bench_digi.raw", amp=0.5)
        if watch.why:
            raise Refused(watch.why)
    H.over(o, s, l, f, m, label, body, pages=False)


def t_psk_scrollback(o, s, l):
    """l's PSK31 app with lines received from s over the cable (two overs of short lines, 0.1 W): Text (its F key, on
    whichever page it is) takes the MFK ('Knob: the text, back and forth'); the MFK 3 back: 'Text 3 back'; another
    over meanwhile keeps the view (the count grows with the new lines, never 'newest'); Text held: 'Text newest';
    8 s untouched the knob goes back to tuning ('Knob: fine tuning'). l's text log cut back after"""
    import suite_air_b as ab
    import suite_more
    L = o.r[l]
    res = {}
    tl0 = ab.tl_sizes(L.host)
    names = ("PSK",)
    try:
        with o.step(f"{l}'s PSK31 app open, {s} on its dial") as st:
            o.changing += 1
            try:
                if not suite_more.open_app(L, "psk"):
                    raise Refused(f"{l}: the PSK31 app did not open")
                time.sleep(1.0)
                names = (oa.win(L) or "PSK",)
                f, m = int(L.state.get("freq", 0)), int(L.state.get("mode", -1))
                o.both({"freq": f, "mode": m})
            finally:
                o.changing -= 1
            st.confirm(f"{f} mode {m} on both")
        with o.step(f"{s} sends lines 1-3"):
            _psk_over(o, s, l, f, m, "\n" + "\n".join(PSK_LINES[:3]) + "\n", f"psk-scrollback {s}>{l} a")
        with o.step(f"{l}: Text takes the MFK, 3 back: 'Text 3 back'") as st:
            t0 = time.time()
            oa.press_label(L, r"^Text", names, pages=7)
            oa.wait_msg(L, t0, r"Knob: the text", 4)
            oa.turn(L, "mfk", -3, names, rest=0.8)
            lab = next((x for x in _fk(L) if x.startswith("Text")), "")
            res["back"] = lab
            if not re.search(r"Text\s+3\s+back", lab):
                raise Refused(f"{l}: after the MFK 3 back the Text key reads {lab!r}")
            st.confirm(lab)
        with o.step(f"{s} sends lines 4-5: {l}'s view kept (still back, more so)") as st:
            _psk_over(o, s, l, f, m, "\n".join(PSK_LINES[3:]) + "\n", f"psk-scrollback {s}>{l} b")
            time.sleep(1.5)
            lab = next((x for x in _fk(L) if x.startswith("Text")), "")
            mm = re.search(r"Text\s+(\d+)\s+back", lab)
            res["kept"] = lab
            if not mm or int(mm.group(1)) < 3:
                raise Refused(f"{l}: new lines moved the view: the Text key reads {lab!r}")
            st.confirm(lab)
        with o.step(f"{l}: Text held: newest; 8 s untouched: the knob back to tuning") as st:
            t0 = time.time()
            oa.press_label(L, r"^Text", names, hold=True, pages=7)
            lab = next((x for x in _fk(L) if x.startswith("Text")), "")
            res["held"] = lab
            if "newest" not in lab:
                raise Refused(f"{l}: Text held reads {lab!r}, not newest")
            t1 = time.time()
            oa.press_label(L, r"^Text", names, pages=7)
            said = oa.wait_msg(L, t1, r"Knob: fine tuning", 12)
            res["release"] = f"{said!r} after {time.time() - t1:.0f} s"
            st.confirm(f"{lab}; {res['release']}")
        return True, f"{l}'s PSK text scrolled back, kept, newest, the knob back: {res}", res
    except (Refused, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            bench.close_apps(L)
            H.textlog_back(L.host, tl0)
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== WeFax's Tilt and Align on a skewed chart (wefax-align-tilt) ========

FAX_SKEW = 0.12 / 1809          # the chart's line period this much long: 0.12 px a row at the fax's 1809 px; Tilt's
                                # +-400 straighten 0.166 px a row at most (wefax/thumb.c: tilt * 750 / 1000 / 1809)
FAX_TILT_PX = 750 / 1000 / 1809 # px a row of the saved chart for each step of Tilt


def _skewed_fax(secs, t0):
    """A chart (each line white for its first half) whose line period is FAX_SKEW long, its phase from t0 (seconds
    since the first over began): the same lines over several overs"""
    import numpy as np
    import suite_air_b as ab
    fs, line = ab.FAX_FS, ab.FAX_LINE_S * (1 + FAX_SKEW)
    t = np.arange(int(secs * fs)) / fs + t0
    grey = ((t % line) < line / 2).astype(float)
    x = 0.5 * np.sin(2 * np.pi * np.cumsum(1075.0 + 850.0 * grey) / fs)
    r = int(0.01 * fs)
    x[:r] *= np.linspace(0, 1, r)
    x[-r:] *= np.linspace(1, 0, r)
    return x


def _edge_slope(png):
    """The white-to-black edge's column on each chart row of a saved fax, fitted over each over's own rows (a run of
    clean rows: one edge or two, the noise between overs has hundreds) and averaged by their rows: px a row (None
    without an over of 8 rows). Fitted across the overs it was the noise's and the gaps': -2.11 and -29.8 px a row
    for charts leaning 0.59 and 0.63 (wefax-tilt 2026-12-05)"""
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(png).convert("L"), float)
    w = a.shape[1]
    pts = []
    for y in range(a.shape[0]):
        row = a[y]
        if row.max() - row.min() < 80:
            continue
        lit = row > (row.max() + row.min()) / 2
        if np.count_nonzero(np.diff(lit.astype(int))) > 6:
            continue
        d = np.nonzero(lit[:-1] & ~lit[1:])[0]
        if len(d):
            pts.append((y, float(d[0])))
    runs, cur = [], []
    for y, x in pts:
        if cur and y - cur[-1][0] > 2:
            runs.append(cur)
            cur = []
        cur.append((y, x))
    if cur:
        runs.append(cur)
    ks, ns = [], []
    for run in runs:
        if len(run) < 8:
            continue
        ys = np.array([q[0] for q in run], float)
        xs = np.unwrap(np.array([q[1] for q in run]) * 2 * np.pi / w) * w / (2 * np.pi)
        ks.append(float(np.polyfit(ys, xs, 1)[0]))
        ns.append(len(run))
    return float(np.average(ks, weights=ns)) if ks else None


def t_wefax_tilt(o, s, l):
    """l's WeFax in Cont on 14.100 USB; s sends a chart whose line period is a little long (0.12 px a row of its 1809:
    it leans), three overs of 12 s at 0.1 W. Saved at Tilt 0: its edge leans (0.06 px a row or more). Page 3's Tilt
    (FAX 3:4) and the MFK turned (50 steps a turn, the remote's most) to the lean's opposite in Tilt's steps (750/1000
    of a px a row over the chart's 1809), s sends the chart again (Save starts a new picture), saved: straight (under a
    third of the lean); the other way tried with a third chart only if not. Align turned 50: wefax_align follows. Tilt
    and Align put back, the test's faxes taken off"""
    import digimodes
    import suite_air_b as ab
    L = o.r[l]
    S = o.r[s]
    names = ("WeFax",)
    res = {}
    files0 = set(bench.ssh(L.host, "find /mnt/wefax -type f 2>/dev/null").split())
    try:
        with oa.cfg_kept(L, {"wefax_tilt": 0, "wefax_align": 0}):
            with o.step(f"{l}'s WeFax in Cont, both on 14.100 USB") as st:
                o.changing += 1
                try:
                    o.both_page("G")
                    L.send("wefax open")
                    L.wait("WeFax open", lambda: L.state.get("app") == "WeFax", 10)
                    time.sleep(1.5)
                    if ab.last_json(L, "wefax").get("plan"):
                        raise Refused(f"{l}'s WeFax Auto Plan is on")
                    L.send("wefax cont")
                    L.wait("Cont", lambda: ab.last_json(L, "wefax").get("auto") == 0, 5)
                    o.both({"freq": ab.F_FAX, "mode": USB})
                finally:
                    o.changing -= 1
                L.send("wefax clear")
                st.confirm("Cont")

            def chart(tag, overs):
                L.send("wefax clear")
                time.sleep(1.0)
                t_start = time.time()
                for k in range(overs):
                    x = _skewed_fax(12.0, time.time() - t_start)
                    local = os.path.join(o.st.run_dir, f"fax_skew_{s}_{tag}_{k}.raw")
                    secs = digimodes.write_raw(x, local)
                    subprocess.run(["scp", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/tmp/bench_fax.raw"],
                                   check=True)

                    def body(watch, secs=secs):
                        bench.tci_send(S, None, max_s=secs + 2, watch=watch, file="/tmp/bench_fax.raw", amp=0.5)
                        if watch.why:
                            raise Refused(watch.why)
                    with o.step(f"{s} sends the leaning chart ({tag}), over {k + 1} of {overs}"):
                        H.over(o, s, l, ab.F_FAX, USB, f"wefax-tilt {s}>{l} {tag} {k + 1}", body, pages=False)

            def save(label):
                n0 = ab.last_json(L, "wefax").get("saves", 0)
                L.send("wefax save")
                L.wait("the save", lambda: ab.last_json(L, "wefax").get("saves", 0) > n0, 8)
                name = os.path.basename(ab.last_json(L, "wefax").get("saved", ""))
                pic = os.path.join(o.st.run_dir, f"wefax_tilt_{l}_{label}_{name}")
                subprocess.run(["scp", "-q", "-o", "BatchMode=yes", f"root@{L.host}:/mnt/wefax/{name}", pic],
                               capture_output=True, timeout=60)
                return pic if os.path.exists(pic) else None

            def set_tilt(want):
                oa.press_label(L, r"^Tilt", names)
                for _ in range(12):
                    cur = int(_num(_cfg(L, "wefax_tilt")))
                    if cur == want:
                        break
                    oa.turn(L, "mfk", max(-50, min(50, want - cur)), names, rest=0.6)
                return int(_num(_cfg(L, "wefax_tilt")))

            chart("tilt 0", 3)
            with o.step(f"{l}: saved at Tilt 0: the chart leans") as st:
                p0 = save("tilt0")
                k0 = _edge_slope(p0) if p0 else None
                res["lean"] = None if k0 is None else round(k0, 3)
                if k0 is None or abs(k0) < 0.06:
                    raise Refused(f"{l}: the chart at Tilt 0 leans {k0} px a row (0.06 or more wanted)")
                st.confirm(f"{k0:.3f} px a row")
            want = max(-400, min(400, int(round(-k0 / FAX_TILT_PX))))
            tries = res["tilted"] = []
            for tv in (want, -want):
                with o.step(f"{l}: page 3's Tilt with the MFK to {tv:+d}") as st:
                    got = set_tilt(tv)
                    if got != tv:
                        raise Refused(f"{l}: Tilt reads {got} after the MFK's turns to {tv}")
                    st.confirm(f"Tilt {got:+d}")
                chart(f"tilt {tv:+d}", 2)
                with o.step(f"{l}: saved at Tilt {tv:+d}: straight") as st:
                    pic = save(f"tilt{tv}")
                    k1 = _edge_slope(pic) if pic else None
                    tries.append((tv, None if k1 is None else round(k1, 3)))
                    if k1 is not None and abs(k1) < abs(k0) / 3:
                        st.confirm(f"{k1:.3f} px a row (from {k0:.3f})")
                        break
            if not tries or tries[-1][1] is None or abs(tries[-1][1]) >= abs(k0) / 3:
                raise Refused(f"{l}: Tilt never straightened it: {tries} against {k0:.3f} px a row")
            if tries[0][1] is None or abs(tries[0][1]) >= abs(k0) / 3:
                raise Refused(f"{l}: Tilt straightened it the other way: {tries} against {k0:.3f} px a row")
            with o.step(f"{l}: Align with the MFK: wefax_align follows") as st:
                oa.press_label(L, r"^Align", names)
                a0 = int(_num(_cfg(L, "wefax_align")))
                oa.turn(L, "mfk", 50, names, rest=1.0)
                a1 = int(_num(_cfg(L, "wefax_align")))
                res["align"] = (a0, a1)
                if a1 == a0:
                    raise Refused(f"{l}: Align's MFK left wefax_align at {a0}")
                st.confirm(f"{a0} -> {a1}")
        return True, f"{l}'s WeFax Tilt straightened a leaning chart, Align moved it: {res}", res
    except (Refused, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        new = set(bench.ssh(L.host, "find /mnt/wefax -type f 2>/dev/null").split()) - files0
        if new:
            bench.ssh(L.host, "rm -f " + " ".join(sorted(new)))
        o.changing += 1
        try:
            L.send("wefax close")
            time.sleep(1.5)
            bench.close_apps(L)
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== JTTY's macros from a keyboard's CapsLock (jtty-capslock-macros) ========

JTTY_TEXT = "Q2TST CAPS TEST"


def t_jtty_capslock(o, s, l):
    """s (the X6200, the Rii X1 paired with it) in JTTY with its first macro the test's own (BENCH1 'Q2TST CAPS
    TEST', the macros file kept and put back byte for byte), l's JTTY listening, both on its dial: someone at s presses
    CapsLock+1 on the keyboard (asked on the banner) inside s's over at 0.1 W: s on the air (tx 1), l's text log a
    'JTTY RX' line with the text"""
    import suite_air_b as ab
    import suite_more
    H.owner_gate("bt", f"the Rii X1 keyboard paired with the {s.upper()} and on")
    H.owner_gate("hands", f"someone at the {s.upper()} to press CapsLock+1 on the keyboard")
    S, L = o.r[s], o.r[l]
    res = {}
    tl0 = ab.tl_sizes(L.host)
    try:
        with oa.file_kept(S, "/mnt/jtty_macros.txt"):
            oa.ssh(S, f"printf 'BENCH1\\t{JTTY_TEXT}\\n' > /mnt/jtty_macros.txt")
            with o.step("both JTTY apps open on one dial") as st:
                o.changing += 1
                try:
                    for r in (L, S):
                        if not suite_more.open_app(r, "jtty"):
                            raise Refused(f"{r.name}: JTTY did not open")
                    time.sleep(1.0)
                    f, m = int(L.state.get("freq", 0)), int(L.state.get("mode", -1))
                    o.both({"freq": f, "mode": m})
                finally:
                    o.changing -= 1
                st.confirm(f"{f} mode {m}")

            def body(watch):
                _ask(o, S, "press capslock+1 on the keyboard now", lambda: S.tx or watch.why, 60, f"{s} on the air")
                S.wait("its end", lambda: not S.tx or watch.why, 20)
            H.over(o, s, l, f, m, f"jtty-capslock {s}>{l}", body, pages=False)
            bench.close_apps(L)
            got = ab.tl_wait(L.host, tl0, lambda ls: any(" JTTY RX " in x and JTTY_TEXT in x.upper() for x in ls))
            rx = [x for x in got if " JTTY RX " in x]
            res["rx"] = [x[-80:] for x in rx[-2:]]
            if not any(JTTY_TEXT in x.upper() for x in rx):
                return False, f"{l}'s text log has no JTTY RX line with {JTTY_TEXT!r}: {res['rx']}", res
        return True, f"CapsLock+1 sent {s}'s first JTTY macro, {l} decoded it: {res}", res
    except (Refused, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        o.changing += 1
        try:
            for r in (S, L):
                bench.close_apps(r)
            H.textlog_back(L.host, tl0)
        finally:
            o.changing -= 1
        oa.home_both(o)


# ======== Off-air decoders: Time Signal, NAVTEX and DSC (timesig-decode-and-set-clock, navtex-decode, dsc-rx) ========

RXWAV = "/tmp/bench_rxwav.wav"


WWV_LEAD_S = 12.3                   # make_wwv.py synth: the file's first minute starts this far in (the lock first)
WWV_FED_S = 0.5                     # the fed recording's decoded time against the NTP-kept clock, at most (s)


def _rxwav_both(o, local, at=None):
    """The WAV local (mono, 44.1 kHz) heard by both radios' apps in place of their receivers (the remote's 'rxwav
    PATH', bench_player.c), copied to both first, then started on both at this computer's time at (its first sample
    then; None: at once). {name: True when the radio took it, False when it does not know the command or refused the
    file}"""
    for n, r in _both(o):
        _upload(o, r, local, RXWAV, 120)
        r.take_control()
    if at is not None:
        late = time.time() - at
        if late > 0.3:
            o.st.ev(f"the recording started {late:.1f} s late: the time it tells is that far behind", "bad")
        time.sleep(max(0.0, at - time.time()))
    n0 = {n: len(r.errs) for n, r in _both(o)}
    for n, r in _both(o):
        r.send(f"rxwav {RXWAV}")
    time.sleep(1.5)
    return {n: not any("rxwav" in e.split(":")[0] for e in r.errs[n0[n]:])    # "unknown command rxwav", "rxwav ...: ..."
            for n, r in _both(o)}


def _rxwav_known(o):
    """Both radios' GUIs take the remote's rxwav (an 'rxwav stop' not refused as an unknown command)"""
    n0 = {n: len(r.errs) for n, r in _both(o)}
    for n, r in _both(o):
        r.send("rxwav stop")
    time.sleep(1.0)
    return all(not any("unknown command rxwav" in e for e in r.errs[n0[n]:]) for n, r in _both(o))


def _wwv_wav(local, minutes=3, ready_s=45.0):
    """WWV made by tools/wwv/make_wwv.py (the ticks, the 100 Hz code) for the first whole minute at least ready_s
    (making and copying it to both) and its lead-in from now, as a 16-bit WAV at the capture's 44.1 kHz (made at
    11025 Hz, four times up). The time (this computer's clock, NTP's) its first sample is to be heard for the minutes
    to be the real UTC's"""
    import wave
    import numpy as np
    here = os.path.dirname(os.path.abspath(__file__))
    raw = local + ".f32"
    first = (int(time.time() + ready_s + WWV_LEAD_S) // 60 + 1) * 60
    t = time.gmtime(first)
    subprocess.run(["python3", os.path.join(here, "..", "wwv", "make_wwv.py"), "synth", raw, str(t.tm_year),
                    str(t.tm_yday), f"{t.tm_hour:02d}:{t.tm_min:02d}", str(minutes)], check=True, timeout=120)
    from scipy.signal import resample_poly
    x = resample_poly(np.fromfile(raw, dtype=np.float32), 4, 1)
    os.remove(raw)
    with wave.open(local, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes((np.clip(x, -1, 1) * 32000).astype("<i2").tobytes())
    return first - WWV_LEAD_S


def t_timesig_decode(o):
    """Time Signal on both: WWV made at the real UTC (tools/wwv/make_wwv.py, three minutes) fed into the app as its
    receiver audio (the remote's rxwav, bench_player.c), else heard off the air through an HF antenna (the owner's
    hands): the decoded date and UTC on the screen, minute by minute; the GUI's log 'timesig:' with the offset, the
    fed recording's within WWV_FED_S of the real UTC (it starts on the second its minutes need); with NTP keeping the
    clock it is left alone (the radio's clock unchanged, within 1 s of this computer's)"""
    res = {}
    try:
        oa.page_both(o, "A")
        oa.open_both(o, 132, "Time Signal")
        local = os.path.join(o.st.run_dir, "wwv_synth.wav")
        fed = _rxwav_both(o, local, _wwv_wav(local))
        if not all(fed.values()):
            H.owner_gate("hands", "an HF antenna on both radios for WWV (a GUI refused the fed recording, rxwav)")
            for n, r in _both(o):
                r.send("banner BENCH ASKS: AN HF ANTENNA ON THIS RADIO FOR WWV (10 OR 15 MHZ), A MINUTE")
            time.sleep(60)
            for n, r in _both(o):
                _banner_back(o, r)
        with o.step("both: three minutes of WWV: the time decoded, 'timesig:' in the GUI's log, the fed one's at "
                    "the real UTC") as s:
            log0 = {n: int(oa.ssh(r, "wc -l < /tmp/x6100_log.txt").strip() or 0) for n, r in _both(o)}
            time.sleep(200)
            for n, r in _both(o):
                lines = [x for x in oa.ssh(r, f"tail -n +{log0[n] + 1} /tmp/x6100_log.txt; true").splitlines()
                         if "timesig:" in x]
                _, t = _read(o, r, f"{n} timesig decoded")
                skew = abs(int(oa.ssh(r, "date +%s").strip() or 0) - int(time.time()))
                offs = [float(m.group(1)) for m in (re.search(r"radio clock ([+-]?\d+\.\d+) s", x) for x in lines) if m]
                res[n] = {"timesig lines": lines[-2:], "utc on screen": bool(re.search(r"\d\d:\d\d(:\d\d)?\s*UTC", t)),
                          "clock skew s": skew, "offsets s": offs[-3:]}
                if not lines or not res[n]["utc on screen"] or skew > 2:
                    raise Refused(f"{n}: Time Signal {res[n]}")
                if all(fed.values()) and (not offs or abs(offs[-1]) > WWV_FED_S):
                    raise Refused(f"{n}: the fed WWV read {offs[-1:]} s from the radio's clock (within {WWV_FED_S} s "
                                  f"wanted: its minutes at the real UTC): {res[n]}")
            s.confirm(str(res))
        return True, f"WWV decoded on both, the NTP-kept clocks left alone: {res}", res
    except (Refused, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            r.send("rxwav stop")
            oa.ssh(r, f"rm -f {RXWAV}")
        oa.home_both(o)


NAVTEX_DIAL, DSC_DIAL = 517000, 2186500     # USB dials: 518 kHz and 2187.5 kHz heard at 1000 Hz (the window's centre)
NAVTEX_WORDS = ("ZCZC", "QA01", "BENCH", "TEST", "NAVTEX", "RECEIVER", "12345", "NNNN")   # tools/navtex's message
DSC_MMSI = "123456789"                       # tools/navtex's DSC call: all ships, safety, test call, MID 123 (none's)


def _navtex_wav(local, what):
    """tools/navtex's audio (navtex_test wav, built first): 'navtex', the bench's own NAVTEX message (NAVTEX_WORDS), or
    'dsc', an all-ships safety call from DSC_MMSI, as a receiver hands them to the NAVTEX window (100 Bd FSK centred
    on 1000 Hz), at the capture's 44.1 kHz"""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "navtex")
    subprocess.run(["make", "-s", "-C", d, "navtex_test"], check=True, timeout=120, capture_output=True)
    subprocess.run([os.path.join(d, "navtex_test"), "wav", what, local, "44100"], check=True, timeout=60,
                   capture_output=True)


def _navtex_open(o, r):
    """r's NAVTEX window opened from the apps list (where it was last used: _navtex_mode sets its mode)"""
    r.send("apps")
    r.wait("the apps list", lambda: r.apps is not None, 5)
    app = next((a for a in r.apps if a[1].lower().startswith("navtex")), None)
    if not app:
        raise Refused(f"{r.name}: no NAVTEX app in the remote's list")
    r.take_control()
    r.send(f"open {app[0]}")
    r.wait("NAVTEX", lambda: oa.win(r).lower().startswith("navtex"), 10)


def _navtex_mode(o, r, dsc):
    """r's NAVTEX window in DSC (dsc) or NAVTEX: its Mode key ('Mode: DSC') pressed once when it reads the other. The
    window takes its mode from the dial as it opens, and an app opens where it was last used (dialog_app_memory: the
    X6100's last NAVTEX was DSC on 2186.5, 12-06), so a dial set before the open does not choose it"""
    def cur():
        for t in oa.fkeys(r)[0]:
            m = re.match(r"mode:?\s*(dsc|navtex)\b", oa.flat(t), re.I)
            if m:
                return m.group(1).upper()
        return ""
    want = "DSC" if dsc else "NAVTEX"
    now = cur()
    if not now:
        raise Refused(f"{r.name}: no Mode key on the NAVTEX window's page")
    if now != want:
        oa.press_label(r, r"^Mode", (oa.win(r),))
        if not _until(lambda: cur() == want, 5, 0.5):
            raise Refused(f"{r.name}: the NAVTEX window's Mode key still {cur()!r} after a press ({want} wanted)")


def _navtex_save(o, r, res):
    """Save on r's NAVTEX window (page 2): 'Saved dsc-...' and the web's Files page lists it under navtex/. Its name"""
    t0 = time.time()
    oa.press_label(r, r"^Save", (oa.win(r),))
    said = oa.wait_msg(r, t0, r"^Saved (dsc|navtex)-", 6)
    saved = said.split()[-1]
    st, body = oa.http(r, "/files/navtex/")
    res["files"] = st == 200 and saved in body
    if not res["files"]:
        raise Refused(f"{r.name}: the web Files page's navtex/ lists no {saved} ({st})")
    return saved


def _navtex_fed(o, res):
    """Both radios, fed tools/navtex's audio in place of their receivers (rxwav): NAVTEX on 518 kHz reads the bench's
    message (four of its words on the screen at least), DSC on 2187.5 kHz the call (DSC_MMSI on the screen); Save on
    the X6200. The saved file's name"""
    loc = {w: os.path.join(o.st.run_dir, f"navtex_{w}.wav") for w in ("navtex", "dsc")}
    for w, p in loc.items():
        _navtex_wav(p, w)
    with o.step("both: NAVTEX on 518 kHz fed the bench's message (rxwav): its words on the screen") as s:
        # each window opens where its app was last used and its Mode key retunes it: the dials apart till both set
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "navtex-dsc: each NAVTEX window opened and put in NAVTEX"):
            for n, r in _both(o):
                _navtex_open(o, r)
                _navtex_mode(o, r, False)
        o.both({"freq": NAVTEX_DIAL, "mode": USB})
        took = _rxwav_both(o, loc["navtex"])
        if not all(took.values()):
            raise Refused(f"a radio refused the NAVTEX recording (rxwav): {took}")
        time.sleep(16)                      # the message's 15 s

        def words(n, r):
            t = _read(o, r, f"{n} navtex fed")[1]
            hit = [w for w in NAVTEX_WORDS if w in t]
            return hit if len(hit) >= 4 else None
        for n, r in _both(o):
            res[f"navtex {n}"] = _until(lambda n=n, r=r: words(n, r), 30, 4.0)
            if not res[f"navtex {n}"]:
                raise Refused(f"{n}: the fed NAVTEX message not read on the screen (four of {NAVTEX_WORDS} wanted)")
        s.confirm(str({k: v for k, v in res.items() if k.startswith("navtex")}))
    with o.step("both: DSC on 2187.5 kHz fed the bench's call (rxwav): its MMSI on the screen; Save on the X6200: "
                "'Saved dsc-...', the web's Files list it") as s:
        with bench.apart({"freq": bench.STEPPED}, "navtex-dsc: each window's Mode key to DSC (it tunes 8414.5 kHz)"):
            for n, r in _both(o):
                _navtex_mode(o, r, True)
        o.both({"freq": DSC_DIAL, "mode": USB})
        took = _rxwav_both(o, loc["dsc"])
        if not all(took.values()):
            raise Refused(f"a radio refused the DSC recording (rxwav): {took}")
        time.sleep(10)                      # the call's 9 s
        mmsi = re.compile(DSC_MMSI[:7] + r"\d{2}|\d{2}" + DSC_MMSI[2:])
        for n, r in _both(o):
            got = _until(lambda n=n, r=r: mmsi.search(_read(o, r, f"{n} dsc fed")[1]), 30, 4.0)
            res[f"dsc {n}"] = got.group(0) if got else None
            if not got:
                raise Refused(f"{n}: the fed DSC call's MMSI ({DSC_MMSI}) not on the screen")
        saved = _navtex_save(o, o.r[H.B], res)
        s.confirm(str({k: v for k, v in res.items() if k.startswith("dsc") or k == "files"}))
    return saved


def t_navtex_dsc(o):
    """NAVTEX and DSC (not amateur frequencies: nothing sent here) on both radios fed tools/navtex's audio in place of
    their receivers (the remote's rxwav: a NAVTEX message of the bench's own, a DSC all-ships safety call from a MID no
    country has): the NAVTEX window in NAVTEX on 518 kHz reads the message (its words on the screen), switched to DSC
    (its Mode key) on 2187.5 kHz the call (its MMSI); Save (page 2) on the X6200: 'Saved dsc-...' and the web's Files page lists it under
    navtex/. Without rxwav, off the air on the X6200 with the owner's MF/HF antenna: text within 20 minutes, DSC
    (the owner switches, asked on the banner) a call within 20 minutes, Save. The test's saved file taken away"""
    n = H.B
    r = o.r[n]
    fed = _rxwav_known(o)
    if not fed:
        H.owner_gate("hands", "an MF/HF antenna on the X6200 for NAVTEX and DSC (a GUI without rxwav)")
    res = {"fed": fed}
    saved = None
    try:
        if fed:
            saved = _navtex_fed(o, res)
            return True, f"NAVTEX and DSC on both, fed the bench's message and call: {res}", res
        with o.step(f"{n}: NAVTEX on 518 kHz: text within 20 minutes") as s:
            _navtex_open(o, r)
            _navtex_mode(o, r, False)
            _ask(o, r, "antenna on, navtex on 518 khz", lambda: abs(int(r.state.get("freq") or 0) - 518000) <= 3000,
                 180, "the dial on NAVTEX's 518 kHz")
            got = _until(lambda: (lambda t: t if re.search(r"ZCZC|NNNN|[A-Z]{4,}\s+[A-Z]{4,}\s+[A-Z]{4,}", t)
                                  else None)(_read(o, r, f"{n} navtex")[1]), 1200, 60.0)
            res["navtex"] = " ".join((got or "").split())[:120]
            if not got:
                raise Refused(f"{n}: NAVTEX decoded nothing in 20 minutes")
            s.confirm(res["navtex"])
        with o.step(f"{n}: DSC on 2187.5 kHz: a call within 20 minutes; Save: the web's Files list it") as s:
            _navtex_mode(o, r, True)
            _ask(o, r, "the dial on dsc 2187.5 khz",
                 lambda: abs(int(r.state.get("freq") or 0) - 2187500) <= 3000, 180, "the dial on DSC's 2187.5 kHz")
            got = _until(lambda: (lambda t: t if re.search(r"MMSI|\b\d{9}\b", t) else None)(
                _read(o, r, f"{n} dsc")[1]), 1200, 60.0)
            res["dsc"] = bool(got)
            if not got:
                raise Refused(f"{n}: DSC received no call in 20 minutes")
            saved = _navtex_save(o, r, res)
            s.confirm(str(res))
        return True, f"NAVTEX and DSC off the air: {res}", res
    except (Refused, subprocess.SubprocessError) as e:
        return _err(e, res)
    finally:
        if fed:
            for x in o.r.values():
                try:
                    x.send("rxwav stop")
                    oa.ssh(x, f"rm -f {RXWAV}")
                except (Refused, OSError, subprocess.SubprocessError):
                    pass
        if saved and "/" not in saved:
            oa.ssh(r, f"rm -f /mnt/navtex/{saved}")
        oa.home_both(o)


# ======== the map and the rows ========

COVERS = {
    "sentry-view-f3": (["sentry-ab-f3-view"], []),
    "sentry-b-receiver": (["sentry-b-spectrum"], []),
    "sentry-vol-per-radio": (["sentry-per-radio-volume"], []),
    "sentry-b-meteor": (["sentry-b-meteor-lrpt"], []),
    "sentry-b-wx-alert": (["sentry-b-weather-alerts"], []),
    "sentry-b-sdr-choice": (["sentry-b-multi-sdr-choice", "sentry-b-f4-hold-sdr-roll"], []),
    "sentry-b-watch-refused": ([], ["sentry-b-watch-channels"]),
    "sentry-b-watch-kraken": (["sentry-b-watch-channels"], []),
    "sentry-b-hackrf": (["sentry-b-snr-meter", "sentry-b-f1-scan"], ["sentry-b-squelch-gain"]),
    "sentry-b-sql-gain": ([], ["sentry-b-squelch-gain"]),
    "sentry-stick-hotplug": (["sentry-stick-hotplug"], []),
    "c-log-seeded": (["c-log-f4-scan", "c-log-fm-rds-name"], []),
    "e-scan-all": ([], ["e-emergency-scan-all"]),
    "e-scan-stop x6100>x6200": ([], ["e-emergency-scan-all"]),
    "e-scan-stop x6200>x6100": ([], ["e-emergency-scan-all"]),
    "e-listen-f5": ([], ["e-emergency-f5-listen"]),
    "sentry-scroll-bars": ([], ["sentry-scroll-bars"]),
    "gps-no-gps": (["gps-panel-no-gps"], []),
    "airspace-centre": ([], ["airspace-centre"]),
    "gps-fix": (["gps-panel", "gps-title-tag"], ["airspace-centre", "df-gpsd-heading"]),
    "g-sdr-rx": ([], ["g-sdr-channel-rx"]),
    "g-sdr-signal": ([], ["g-sdr-channel-rx"]),
    "g-sdr-arm": (["g-sdr-tx-arm-gain"], []),
    "g-sdr-tx-file": ([], ["g-sdr-tx-fm"]),
    "sentry-both-speaker": ([], ["sentry-both-mix-headphones"]),
    "sentry-both-headphones": (["sentry-both-mix-headphones"], []),
    "pool-panel-one": ([], ["pool-panel-keys"]),
    "pool-speaker-player": (["pool-speaker-player"], []),
    "pool-hub-poll": ([], ["pool-five-streams"]),
    "airspace-kraken": (["airspace-kraken-spares", "pool-priorities", "df-kraken-streams", "pool-five-streams",
                         "pool-panel-keys"], []),
    "airspace-forget": (["airspace-f5-held-forget"], []),
    "acars-view": (["acars-view"], []),
    "airspace-auto-open": (["airspace-auto-open"], []),
    "airspace-gns-rtl": (["airspace-multi-receivers", "airspace-receiver-choice", "airspace-closed-serial-continues"],
                         []),
    "df-cal": (["df-f4-cal"], []),
    "df-antcal-source": ([], ["df-antenna-calibration"]),
    "df-antcal-hackrf": (["df-antenna-calibration"], []),
    "pool-reassign": (["pool-serial-hold-reassign"], []),
    "sentry-mouse": (["f-nifog-tap"], ["sentry-touch-mouse-tap", "sentry-scroll-bars"]),
    "scancfg-tap-mark x6100>x6200": (["scancfg-a-tap-mark"], ["sentry-touch-mouse-tap"]),
    "scanner-quiet": (["scanner-quiet-while-looking"], []),
    "psk-scrollback x6100>x6200": (["psk-text-scrollback"], []),
    "psk-scrollback x6200>x6100": (["psk-text-scrollback"], []),
    "wefax-tilt x6100>x6200": (["wefax-align-tilt"], []),
    "wefax-tilt x6200>x6100": (["wefax-align-tilt"], []),
    "jtty-capslock x6200>x6100": (["jtty-capslock-macros"], []),
    "timesig-decode": ([], ["timesig-decode-and-set-clock"]),
    "navtex-dsc": (["navtex-decode", "dsc-rx"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    def pair(fn, s, l):
        return lambda o: fn(o, s, l)
    out = [
        Test("sentry-view-f3", "both RX", "A's F3 SPLIT then the SDR's view, tuned back to SPLIT; B's F3 to the "
             "X6200's, tuned back to the SDR's; each half HEARD/MUTED", t_view_f3, 90),
        Test("sentry-b-receiver", "both RX", "page B: the title, RECEIVER's model, TUNED's 2 MHz span, the device's "
             "rate in rtlspec.log; B's channel kept inside the device's range", t_b_receiver, 60),
        Test("sentry-vol-per-radio", "both RX", "VOL on A the X6200's volume, on B the stick's (rtl_vol, the legend "
             "naming it), each kept", t_vol_per_radio, 90),
        Test("sentry-b-meteor", "both RX", "a real Meteor-M2-2 pass replayed into B's daemon: LOCK and LINES, F3 "
             "held's views, the pictures saved in /mnt/meteor", t_b_meteor, 900),
        Test("sentry-b-wx-alert", "both RX", "a SAME weekly test replayed on WX1: /mnt/wx_alerts.log and WX ALERT in "
             "the titles; the GUI restarted after (planned)", t_b_wx_alert, 300),
        Test("sentry-b-sdr-choice", "X6200 RX", "two SDRs or more (the owner plugs them): B's question with serials "
             "and USB places, asked once; F4 held turned opens another", t_b_sdr_choice, 300),
        Test("sentry-b-watch-refused", "both RX", "F4 held on B with no spare RTL: NO RTL FREE, nothing started",
             t_b_watch_refused, 40),
        Test("sentry-b-watch-kraken", "X6200 RX", "the Kraken's spare RTL: F4 held on B watches WX1 (a -W daemon, its "
             "log, /mnt/rtl_watch, 'W 162.550'); again: dropped", t_b_watch_kraken, 300),
        Test("sentry-b-hackrf", "X6200 RX (HackRF 70 cm)", "the HackRF's carrier into B's RTL on 433.920: SNR over 10, "
             "the squelch opening and shutting; B's F1 scan in SCANNER stopping there, C LOG gaining it",
             t_b_hackrf, 240),
        Test("sentry-b-sql-gain", "both RX", "B's squelch SQUELCHED on a quiet channel, the gain's steps moving the "
             "GAIN figure and the stick's level, the gain kept over a restart (planned)", t_b_sql_gain, 240),
        Test("sentry-stick-hotplug", "X6200 RX", "the owner pulls B's stick and plugs it back: RECEIVER says why, "
             "what is heard unchanged, heard again", t_stick_hotplug, 420),
        Test("c-log-seeded", "both, one at a time", "C LOG seeded over a restart (planned): RDS names the FM entry; "
             "F4 SCAN visits the entries at the dwell, off gives back LISTEN, a pick stops it; put back over a "
             "restart", t_c_seeded, 1100),
        Test("e-scan-all", "both, one at a time", "E's EMERGENCY SCAN ALL: A's twelve in order, B's on the line with "
             "an SDR; C LOG put back", t_e_scan_all, 400),
        Test("e-listen-f5", "both RX", "E's F5 LISTEN round: Auto, X6200, the SDR, All (TCI audio) and Auto giving "
             "back what was heard", t_e_listen, 60),
        Test("sentry-scroll-bars", "both RX", "E's and D's scroll bars: the thumb down with the MFK and back",
             t_scroll_bars, 60),
        Test("gps-no-gps", "both RX", "F > GPS with no GPS: LINK NONE, USES the locator; the phone's position: USES "
             "it", t_gps_no_gps, 40),
        Test("airspace-centre", "both RX", "AIRSPACE's head: QTH, the phone's position at a test place, QTH again",
             t_airspace_centre, 60),
        Test("gps-fix", "X6200 RX", "the Bluetooth GPS's fix: the GPS panel, the titles' GPS tag, AIRSPACE's centre, "
             "page I's heading row", t_gps_fix, 90),
        Test("g-sdr-rx", "both RX", "G on 446.000 through the SDR: the SDR heard, 5 kHz a click, kept over a restart "
             "(planned); page A: the X6200 heard", t_g_sdr_rx, 180),
        Test("g-sdr-signal", "X6200 RX (HackRF 70 cm)", "G on 446.000 with the HackRF's FM tone: SNR over 10, "
             "SIGNAL, the picture moving", t_g_sdr_signal, 90),
        Test("g-sdr-arm", "X6200 RX (SDR armed, never keyed)", "a HackRF/bladeRF on HOST: A/B arms it (the X6200 "
             "receive only), F3's TX gain steps, kept over a restart without AMP, locked again", t_g_sdr_arm, 300),
        Test("g-sdr-tx-file", "X6200 RX (nothing on the air)", "the daemon's test device: refusals, the 2 s idle end, "
             "FM deviation, tones, ramps and bandwidth analysed", t_g_sdr_tx_file, 120),
        Test("sentry-both-speaker", "both RX", "LISTEN BOTH on the speaker: play mode; the X6200: none",
             t_both_speaker, 40),
        Test("sentry-both-headphones", "X6200 RX", "BOTH on Bluetooth headphones: the legend's two levels, play 0; "
             "headphones off: play 1", t_both_headphones, 180),
        Test("pool-panel-one", "both RX", "the SDR POOL panel with one SDR: B's row, F2 refused on B's own, F3 hear "
             "and mute, F4 NO RTL FREE", t_pool_one, 60),
        Test("pool-speaker-player", "both RX", "the RX recorder over B's player: play 1 again within a second of its "
             "stop", t_pool_speaker, 60),
        Test("pool-hub-poll", "X6200 RX", "hub_poll_ms 1000, no shared bulk-in queue in dmesg", t_pool_hub_poll, 10),
        Test("airspace-kraken", "X6200 RX", "the Kraken: the pool's rows, AIRSPACE's spares (five streams), one left "
             "closed, page I's rows, the pool panel's keys", t_airspace_kraken, 400),
        Test("airspace-forget", "both RX", "AIRSPACE: F5 held forgets the list, it fills again", t_airspace_forget,
             480),
        Test("acars-view", "both RX", "AIRSPACE F5: ACARS with messages, F5: ADS-B again", t_acars, 700),
        Test("airspace-auto-open", "X6200 RX", "the GNS 5890 alone (the owner): AIRSPACE opens at the start, not "
             "again after page A", t_airspace_auto_open, 400),
        Test("airspace-gns-rtl", "X6200 RX", "the GNS 5890 and the RTL: asked once which, F4 LISTEN's steps, BOTH, "
             "the GNS listening while closed", t_airspace_gns_rtl, 400),
        Test("df-cal", "both RX", "page I's test source: F4 calibrates (cals up, age reset), F4 held steps the "
             "interval", t_df_cal, 120),
        Test("df-antcal-source", "both RX", "the antenna side taken on the test source: /mnt/df_antcal.txt gains a "
             "line, Forget removes it", t_df_antcal_source, 120),
        Test("df-antcal-hackrf", "X6200 RX (HackRF 70 cm)", "the Kraken and the HackRF at a known bearing: ANT CAL's "
             "fit before and after, kept, forgotten", t_df_antcal_hackrf, 300),
        Test("pool-reassign", "X6200 RX", "two SDRs (the owner): B's stick out a moment kept, out for good replaced "
             "by the other", t_pool_reassign, 420),
        Test("sentry-mouse", "X6200 RX", "the Rii X1's touchpad (the owner): a C LOG row clicked, E's bar clicked, "
             "NIFOG scrolled by clicks", t_sentry_mouse, 480),
        Test("scanner-quiet", "both RX", "the Scanner on CB: muted all the while it looks, not paused or closed",
             t_scanner_quiet, 90),
        Test("timesig-decode", "both RX", "WWV at the real UTC fed in (rxwav hook) or off the air: the time decoded, "
             "'timesig:' logged, the NTP clock left alone", t_timesig_decode, 320),
        Test("navtex-dsc", "both RX", "NAVTEX on 518 kHz and DSC on 2187.5 fed tools/navtex's message and call (rxwav), "
             "else off the air on the X6200 (the owner's antenna): text, a call, Save in the web's Files", t_navtex_dsc,
             2500),
    ]
    for name, fn, est, what in (
            ("e-scan-stop", t_e_scan_stop, 120, "EMERGENCY's SCAN ALL stops on 14.300 while the other talks, logs "
                                                "MMSN 20 M"),
            ("psk-scrollback", t_psk_scrollback, 150, "PSK's Text: 3 back, kept as lines come, newest held, the knob "
                                                      "back to tuning after 8 s"),
            ("wefax-tilt", t_wefax_tilt, 330, "a leaning chart over three overs: saved leaning; Tilt set against it, "
                                              "the chart again: saved straight; Align follows")):
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what, pair(fn, s, l), est))
    # the Rii X1 is paired with the X6200: its A is the one clicked, the X6100 sends
    out.append(Test(f"scancfg-tap-mark {A}>{B}", f"{A.upper()} TX, {B.upper()} RX", "the mouse's two clicks on the "
                    "carrier in the X6200's A: marked, then held there", pair(t_scancfg_tap_mark, A, B), 240))
    out.append(Test(f"jtty-capslock {B}>{A}", f"{B.upper()} TX, {A.upper()} RX", "CapsLock+1 on the Rii X1 sends "
                    "JTTY's first macro, the other decodes it", pair(t_jtty_capslock, B, A), 240))
    return out
