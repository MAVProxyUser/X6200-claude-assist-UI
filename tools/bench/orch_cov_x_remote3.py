"""The third wave, remote3: the browser Panel's protocol, TCI and Wavelog's live link and upload (2026-11-28, the coverage
report's remote, tci and wavelog rows that no orc test covered, or covered only in part), each confirmed whole from the
radio's own answers: the remote's state lines and texts (the bench's sessions, raw connections with the bench's keys,
connections marked as from Tailscale Funnel), TCI clients from this computer and on the radios themselves (a client
from 127.x is never asked), the radios' files, logs and clocks over SSH, the Panel in headless Chromium (its WebSocket
texts and frames counted), a stand-in Wavelog on this computer (its api/radio and its QSO API) and the GUI's own screen
dumps where nothing else tells (the bench banner, the screensaver).

What each test changes it puts back: settings through the remote's set and cfg, the web API or the Display page as
found (read back); files kept aside first (orch_cov_apps.file_kept, or /mnt/bench_backups for the sessions and TCI's
allowed list) and put back byte for byte, those the GUI writes as it ends put back inside one stop-write-start SSH
command (orch_cov_apps.gui_restart: never a stop alone); test QSOs (Q<digit>TST, never the radios' own test calls)
taken out of the logs; away sessions unpaired; the clock set back and NTP started again. A GUI restart is planned and
said. Nothing transmits but the tests whose role says TX, each through the bench's gates at 0.1 W into the cable (1 W
only for the TCI level's second half), the Watch on every over; the ATU's tune only behind owner_ok_atu_tune. Every test
ends with both radios on the Sentry's page A on the last frequency (home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import array
import base64
import contextlib
import json
import math
import os
import random
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
import urllib.parse

import bench
from bench import Refused
import orch_cov_apps as oa
import orch_cov_w_network as nw

H = None                        # the running orch module (orch.py: orch_cov_x_remote3.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
CATCH = (Refused, OSError, ConnectionError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError)
F_HOME = 14200000               # the bench's voice frequency, USB
F_FT8 = 14074000
F_CW = 14040000
MODE = {"LSB": 0, "LSB-D": 1, "USB": 2, "USB-D": 3, "CW": 4, "CW-R": 5, "AM": 6, "NFM": 7, "SAM": 8, "WFM": 9}
TCI_MODE = ("lsb", "digl", "usb", "digu", "cw", "cwr", "am", "nfm", "sam", "wfm")    # tci_server.c mode_names
TCI_AGC = ("off", "slow", "fast", "auto")
FT8_APPS = ("FT8", "FT4", "FT2")
APP_SSTV, APP_CLUSTER, APP_CWTRAINER, APP_PSK, APP_JTTY, APP_JS8 = 112, 113, 115, 121, 123, 111   # params.h
BANNER_BOX = (60, 0, 800, 40)   # bench_banner.c: 40 px across the top, its RX/TX box the first 56


# ---- small helpers ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _tok(r, kind="rx"):
    return nw._tok(r, kind)


def _ip(r):
    return oa._addr(r.host)


def _short(x, n=160):
    return nw._short(x, n)


def _line_after(r, t0, prefix, secs=3.0):
    """The first text from the bench's session r since t0 starting with prefix, or None"""
    end = time.time() + secs
    while True:
        with r.lock:
            hit = next((x for at, x in list(r.lines) if at >= t0 and x.startswith(prefix)), None)
        if hit or time.time() > end:
            return hit
        time.sleep(0.05)


def _lines_since(r, t0, prefix):
    with r.lock:
        return [x for at, x in list(r.lines) if at >= t0 and x.startswith(prefix)]


def _ask(r, cmd, prefix, secs=4.0):
    """cmd from the bench's session r: its first answer starting with prefix (None)"""
    t0 = time.time()
    r.send(cmd)
    return _line_after(r, t0, prefix, secs)


def _last_json(r, prefix):
    """The newest 'PREFIX {...}' text of r parsed ({} for none)"""
    with r.lock:
        rows = [x for _, x in list(r.lines) if x.startswith(prefix + " {")]
    for x in reversed(rows):
        try:
            return json.loads(x[len(prefix) + 1:])
        except ValueError:
            continue
    return {}


def _keyed_since(r, t0):
    with r.lock:
        return any(on for t, on in r.tx_hist if t >= t0) or bool(r.tx)


def _wait(r, what, pred, secs):
    """Until pred(r.state) holds (r.wait under its lock): Refused at secs"""
    r.wait(what, lambda: pred(r.state), secs)


def _st(c, secs=6.0, before=None):
    """The next 'state {...}' line of the raw client c, parsed (Refused when none); before: a list given the lines
    that came first"""
    t = nw._until(c, lambda x: (before.append(x) if before is not None else None) or x.startswith("state {"), secs)
    if not t:
        raise Refused(f"no state line in {secs:.0f} s on a panel connection")
    return json.loads(t[6:])


@contextlib.contextmanager
def _panel(r, kind="rx", headers=None):
    """A new connection to r's remote with the bench's kind session's key, 'panel 1' sent: (it, its role, its first
    state); closed after. c.pre: the lines before that state (the hello's 'bands [...]' can come first: the wait for
    the state threw it away, 12-04)"""
    c = nw._raw(r.host, _tok(r, kind) if kind else None, headers=headers)
    try:
        role = nw._role(c) if kind else None
        c.send("panel 1")
        c.pre = []
        st = _st(c, before=c.pre)
        yield c, role, st
    finally:
        c.close()


def _bin_since(c, t0):
    """The raw client's binary frames since t0 (its last 64): [(when, length, first bytes)]"""
    return [(t, n, d) for t, n, d in list(c.frames) if t >= t0]


def _spectrum(c, secs):
    """The panel client's spectrum frames over secs (its 64-frame window read every 0.3 s, each frame once): [(when,
    length, bins, centre, width, sequence)]"""
    seen, out, end = set(), [], time.time() + secs
    while time.time() < end:
        for t, n, d in list(c.frames):
            if t in seen or len(d) < 16 or d[:2] != b"\xff\xff":
                continue
            seen.add(t)
            _, bins, cen, wid, seq = struct.unpack_from("<HHIII", d, 0)
            out.append((t, n, bins, cen, wid, seq))
        time.sleep(0.3)
    return sorted(out)


def _pic(o, r, label):
    """r's screen now as it is (the banner left on it: bench.screenshot), kept with the running test; its path"""
    p = bench.screenshot(r, f"{label}_{r.name}"[:70])
    if p:
        with o.st.lock:
            if o.st.cur is not None:
                o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": label, "paths": {r.name: p}})
    return p


def _orc_banner(o):
    """The banner the orc puts on both radios for the test running (orch.py: BENCH NAME (ROLE))"""
    with o.st.lock:
        if o.st.cur is None:
            return None
        t = o.st.tests[o.st.cur]
        return f"banner BENCH {t['name'].upper()} ({t['role'].upper()})"[:100]


def _ws_bin(c, payload):
    """A binary WebSocket frame (masked, as a client sends) on the remote_ws connection c"""
    mask = os.urandom(4)
    n = len(payload)
    if n < 126:
        head = bytes([0x82, 0x80 | n])
    elif n < 65536:
        head = bytes([0x82, 0x80 | 126]) + struct.pack(">H", n)
    else:
        head = bytes([0x82, 0x80 | 127]) + struct.pack(">Q", n)
    body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    with c.wlock:
        c.s.sendall(head + mask + body)


TX_FS, TX_N = 24000, 512


def _tx_frames(hz=1000, amp=0.3, secs=6.0):
    """TCI TX_AUDIO frames (tci_tone_tx.py's: 512 int16 at 24 kHz, the 64-byte header type 2, one channel) of a tone"""
    a = array.array("h", (int(amp * 32767 * math.sin(2 * math.pi * hz * i / TX_FS)) for i in range(int(secs * TX_FS))))
    pcm = a.tobytes()
    hdr = struct.pack("<8I", 0, TX_FS, 0, 0, 0, TX_N, 2, 1) + bytes(32)
    return [hdr + pcm[2 * k:2 * (k + TX_N)].ljust(2 * TX_N, b"\0") for k in range(0, len(pcm) // 2, TX_N)]


class _Feeder:
    """TX audio frames sent on a TCI connection every 21.3 ms from a thread until stopped (or the frames run out)"""

    def __init__(self, c, frames):
        self.c, self.frames, self.on, self.sent = c, frames, True, 0
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        t0 = time.time()
        for k, f in enumerate(self.frames):
            if not self.on or not self.c.alive:
                break
            try:
                _ws_bin(self.c, f)
            except OSError:
                break
            self.sent += 1
            d = t0 + (k + 1) * TX_N / TX_FS - time.time()
            if d > 0:
                time.sleep(d)

    def stop(self):
        self.on = False
        self.th.join(3)


def _tone_db(x, hz, fs=24000):
    """The level of hz in x (dBFS, tones.peak), None for too little audio"""
    import tones
    if x is None or len(x) < 2048:
        return None
    _, lvl = tones.peak(x, hz, span=40.0)
    return lvl


def _rtt(r):
    """The remote's round trip (ms) by 'clk? MS', the best of three"""
    best = None
    for _ in range(3):
        t0 = time.time()
        ms = int(t0 * 1000)
        if _ask(r, f"clk? {ms}", f"clk {ms} ", 3.0):
            d = (time.time() - t0) * 1000
            best = d if best is None or d < best else best
    if best is None:
        raise Refused(f"{r.name}: no answer to 'clk? MS'")
    return int(best)


CLK_ANS = ("clk set ", "clk ok ", "clk ntp ", "clk gps ", "clk slow ", "err clk")


def _clk(r, ms, rtt, secs=4.0):
    t0 = time.time()
    r.send(f"clk {ms} {rtt}")
    end = t0 + secs
    while time.time() < end:
        with r.lock:
            hit = next((x for at, x in list(r.lines) if at >= t0 and x.startswith(CLK_ANS)), None)
        if hit:
            return hit
        time.sleep(0.05)
    return None


# ntpd asked on the radio as the GUI asks it (clock_sync.c ntpd_ask): mode 6 READVAR to 127.0.0.1:123; 1 synced,
# 0 running but not synced, -1 no answer (stopped)
NTP_ASK = r"""python3 - << 'EOF'
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(1)
try:
    s.sendto(bytes([0x16, 2, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0]), ("127.0.0.1", 123))
    r = s.recv(512)
    ok = len(r) >= 12 and r[0] & 7 == 6 and r[1] & 0x80 and r[1] & 0x1f == 2
    print("ntpd=%d" % int((r[4] >> 6) != 3 and (r[4] & 0x3f) not in (0, 5)) if ok else "ntpd=-1")
except OSError:
    print("ntpd=-1")
EOF
"""


def _ntpd(r):
    m = re.search(r"ntpd=(-?\d)", oa.ssh(r, NTP_ASK, 20))
    return int(m.group(1)) if m else -1


# each clock chip read by its device's RTC_RD_TIME (UTC, whole seconds; an open while x6100-rtc has it gets EBUSY: tried
# again): the radios' kernels have no sysfs since_epoch (only 'dev' under /sys/class/rtc/rtcN), read there it was {}
# and 'the RTC not set with it' (12-04)
RTC_PY = ("import glob,time,fcntl,struct,calendar,os\n"
          "for p in sorted(glob.glob('/dev/rtc[0-9]*')):\n"
          " for k in range(5):\n"
          "  try:\n"
          "   fd=os.open(p,os.O_RDONLY)\n"
          "   try:\n"
          "    b=fcntl.ioctl(fd,0x80247009,bytes(36))\n"
          "   finally:\n"
          "    os.close(fd)\n"
          "   s,mi,h,d,mo,y=struct.unpack('9i',b)[:6]\n"
          "   print(p.split('/')[-1], calendar.timegm((y+1900,mo+1,d,h,mi,s))-time.time())\n"
          "   break\n"
          "  except OSError:\n"
          "   time.sleep(0.2)\n")


def _rtc_off(r):
    """{rtcN: the chip's time minus the radio's clock (s, whole seconds)} over SSH"""
    out = oa.ssh(r, f"python3 -c \"{RTC_PY}\" 2>/dev/null; true", 20)
    got = {}
    for ln in out.splitlines():
        p = ln.split()
        if len(p) == 2:
            try:
                got[p[0]] = float(p[1])
            except ValueError:
                pass
    return got


def _adif_day(r):
    """The day's ADIF log's records on r (UTC date's /mnt/field/logs/YYYYMMDD.adi): [{FIELD: value}]"""
    from suite_proto import adif_records
    text = oa.ssh(r, "cat /mnt/field/logs/$(date -u +%Y%m%d).adi 2>/dev/null; true", 30)
    return adif_records(text)


def _recs(r, call):
    return [x for x in _adif_day(r) if x.get("CALL", "").upper() == call]


# ==== The Panel's state as JSON and its spectrum frames (panel-state-subscribe, panel-spectrum-frames) ====

# remote_server.c pstate_line: the keys the Panel and the manual name (the switches, the levels, the locks, the apps)
STATE_KEYS = ("freq", "mode", "flo", "fhi", "kt", "cwrise", "agc", "pre", "att", "nb", "nr", "atu", "sql", "rfg", "vol",
              "pwr", "step", "zoom", "vfo", "split", "rit", "xit", "txf", "tx", "lock", "ulock", "tune", "tune_s", "rxo",
              "ask", "app", "win", "pg")
SPEC_MOVE = 20000               # the dial moved this far: the frames' centre with it


def t_panel_state(o):
    """On each radio, a new connection with the bench's no-TX key: 'panel 1' brings a 'state {...}' line that parses as
    JSON with every documented key (freq, mode, filter, the switches and levels, lock and ulock, kt, cwrise, rxo, app,
    win, pg...), the frequency the radio's; 'set vol N' from the bench's session brings it a new state line with vol N
    (and back); its spectrum frames over 5 s: binary, u16 0xFFFF, its bins, 16 + bins long, the centre within the
    frame's width of the dial, the sequence rising, 8-20 a second; both dials 20 kHz up: the centre follows; 'panel 0'
    stops the state lines and the frames"""
    res = {}
    try:
        oa.align(o, F_HOME, 2)
        for n, r in _both(o):
            out = res[n] = {}
            v0 = int(r.state.get("vol", 0))
            v1 = 1 if v0 != 1 else 2
            try:
                with _panel(r) as (c, role, st):
                    with o.step(f"{n}: 'panel 1': a state line, JSON with every documented key") as s:
                        missing = [k for k in STATE_KEYS if k not in st]
                        out.update(role=role, keys=len(st), missing=missing)
                        if missing:
                            raise Refused(f"{n}: the state line lacks {missing}")
                        bad = [k for k in ("freq", "mode", "flo", "fhi", "lock", "ulock", "rxo", "vol") if
                               not isinstance(st.get(k), int)]
                        if bad or not all(isinstance(st.get(k), str) for k in ("app", "win", "pg")):
                            raise Refused(f"{n}: the state's types: not whole numbers {bad}, app/win/pg "
                                          f"{[type(st.get(k)).__name__ for k in ('app', 'win', 'pg')]}")
                        if abs(int(st["freq"]) - int(r.state.get("freq", 0))) > 10:
                            raise Refused(f"{n}: the new client's state says {st['freq']}, the radio {r.state.get('freq')}")
                        s.confirm(f"{len(st)} keys, freq {st['freq']}, lock {st['lock']}/ulock {st['ulock']}, rxo "
                                  f"{st['rxo']}, pg {st['pg']!r}")
                    with o.step(f"{n}: 'set vol {v1}' from the bench's session: the client's next state says vol {v1}, "
                                f"then {v0} again") as s:
                        r.send(f"set vol {v1}")
                        up = nw._until(c, lambda t: t.startswith("state {") and json.loads(t[6:]).get("vol") == v1, 4)
                        r.send(f"set vol {v0}")
                        down = nw._until(c, lambda t: t.startswith("state {") and json.loads(t[6:]).get("vol") == v0, 4)
                        if not up or not down:
                            raise Refused(f"{n}: the panel client's state lines: vol {v1} {bool(up)}, vol {v0} "
                                          f"{bool(down)}")
                        s.confirm("both seen")
                    with o.step(f"{n}: the spectrum frames over 5 s: 0xFFFF, 16 + bins, the centre on the dial, the "
                                f"sequence rising, 8-20 a second") as s:
                        fr = _spectrum(c, 5.0)
                        f0 = int(r.state.get("freq", 0))
                        if len(fr) < 10:
                            raise Refused(f"{n}: {len(fr)} spectrum frames in 5 s")
                        rate = (len(fr) - 1) / max(0.1, fr[-1][0] - fr[0][0])
                        lens = sorted({(ln, b) for _, ln, b, _, _, _ in fr})
                        seqs = [q for *_, q in fr]
                        rising = all(((b - a) & 0xFFFFFFFF) < 0x80000000 and b != a for a, b in zip(seqs, seqs[1:]))
                        off = [abs(int(cen) - f0) for _, _, _, cen, _, _ in fr]
                        wid = fr[-1][4]
                        out["spectrum"] = {"frames": len(fr), "rate": round(rate, 1), "len_bins": lens[:3],
                                           "width": wid, "centre_off": max(off)}
                        if any(ln != 16 + b for ln, b in lens):
                            raise Refused(f"{n}: frames of length {lens[:3]} (16 + bins wanted)")
                        if not rising or not 8 <= rate <= 20:
                            raise Refused(f"{n}: the sequence rising {rising}, {rate:.1f} frames a second")
                        if not wid or max(off) > wid // 2:
                            raise Refused(f"{n}: the frames' centre up to {max(off)} Hz off the dial (width {wid})")
                        s.confirm(str(out["spectrum"]))
                    with o.step(f"{n}: both dials {SPEC_MOVE // 1000} kHz up: the frames' centre follows") as s:
                        cen0 = fr[-1][3]
                        o.both({"freq": F_HOME + SPEC_MOVE})
                        time.sleep(1.0)
                        fr2 = _spectrum(c, 1.5)
                        o.both({"freq": F_HOME})
                        moved = (fr2[-1][3] - cen0) if fr2 else None
                        out["followed"] = moved
                        if moved is None or abs(moved - SPEC_MOVE) > 1500:
                            raise Refused(f"{n}: the centre moved {moved} Hz for a {SPEC_MOVE} Hz move")
                        s.confirm(f"{moved} Hz")
                    with o.step(f"{n}: 'panel 0': no more state lines or spectrum frames") as s:
                        c.send("panel 0")
                        time.sleep(1.0)
                        nw._texts(c, 0.5)
                        b0 = c.binary
                        r.send(f"set vol {v1}")
                        later = nw._texts(c, 2.5)
                        r.send(f"set vol {v0}")
                        states = [t for t in later if t.startswith("state ")]
                        more = c.binary - b0
                        out["after_panel_0"] = {"states": len(states), "binary": more}
                        if states or more > 1:
                            raise Refused(f"{n}: after 'panel 0' {len(states)} state lines and {more} frames came")
                        s.confirm("none")
            finally:
                r.send(f"set vol {v0}")
        return True, f"the Panel's state and spectrum on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== BAND, MODE, STEP, ZOOM and FILTER from the Panel (panel-set-band, -set-mode, -set-step-zoom, -filter-ssb-dig) ====

SSB_PRESETS = ((100, 1900), (100, 2500), (100, 2800), (50, 3050), (50, 3650))   # panel.html filterPresets (1.8-3.6 kHz)
STEPS = (1000, 100)
ZOOMS = (1, 2, 4, 8)


def _hello_lists(r):
    """'bands [...]' and 'modes N' as the panel hello gives them to a new client"""
    with _panel(r) as (c, _, _):
        got = c.pre + nw._texts(c, 2.5)
    bands = next((json.loads(t[6:]) for t in got if t.startswith("bands [")), None)
    modes = next((int(t.split()[1]) for t in got if t.startswith("modes ")), None)
    if bands is None:
        raise Refused(f"{r.name}: no 'bands [...]' after 'panel 1'")
    return bands, modes


def _band_of(bands, f):
    return next((i for i, b in enumerate(bands) if int(b["a"]) <= f <= int(b["b"])), None)


def _both_raw(o, cmd, what, pred, secs=6.0):
    """cmd sent to both radios at once, pred(state) waited for on each"""
    for r in o.r.values():
        r.send(cmd)
    for n, r in o.r.items():
        _wait(r, f"{what} ({cmd})", pred, secs)


def t_panel_sets(o):
    """Both radios on the classic screen at 14.200 USB, the Panel's own commands sent to both at once and read back on
    each: 'set band +1' into the next band of each radio's own 'bands' list, 'set band -1' back into 20 m; 'set mode 0'
    to 7 each read back; 'set mode 8' and 9 refused on the X6100 ('err mode: not on this radio', its state sent
    again, its mode kept) and taken by the X6200 (SAM, WFM; 10 refused there), its 'modes' 8 against 10; 'set step 1000'
    and 100 read back and one main knob detent moving the dial by it; 'set zoom 1, 2, 4, 8' read back with the spectrum
    frames 100 kHz / zoom wide; in USB and USB-D 'set filter 100 2900', 300 2400 and the five presets 1.8-3.6 kHz read
    back edge for edge. Step and zoom put back as found"""
    import orch_cable as oc
    res = {}
    found = {n: {"step": r.state.get("step"), "zoom": r.state.get("zoom")} for n, r in o.r.items()}
    try:
        with o.step("both on the classic screen, 14.200 USB, alike") as s:
            for r in o.r.values():
                oc.classic(r)
            o.both({"freq": F_HOME, "mode": 2})
            s.confirm("")
        with o.step("BAND +1 from the Panel: each radio into the next band of its list; BAND -1: back in 20 m") as s:
            lists = {n: _hello_lists(r) for n, r in o.r.items()}
            want = {}
            for n, (bands, _) in lists.items():
                i = _band_of(bands, F_HOME)
                if i is None or i + 1 >= len(bands):
                    raise Refused(f"{n}: 14.200 MHz in no band of its list, or the last ({[b['n'] for b in bands]})")
                want[n] = (bands[i + 1], bands[i])
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "remote3-panel-sets: BAND +1/-1 from the Panel, each radio on its own memory of the band"):
                o.changing += 1
                try:
                    for r in o.r.values():
                        r.send("set band +1")
                    for n, r in o.r.items():
                        nb = want[n][0]
                        _wait(r, f"in {nb['n']}", lambda st, nb=nb: int(nb["a"]) <= int(st.get("freq", 0)) <=
                              int(nb["b"]), 6)
                    up = {n: int(r.state.get("freq", 0)) for n, r in o.r.items()}
                    time.sleep(1.0)
                    for r in o.r.values():
                        r.send("set band -1")
                    for n, r in o.r.items():
                        pb = want[n][1]
                        _wait(r, f"back in {pb['n']}", lambda st, pb=pb: int(pb["a"]) <= int(st.get("freq", 0)) <=
                              int(pb["b"]), 6)
                    down = {n: int(r.state.get("freq", 0)) for n, r in o.r.items()}
                finally:
                    o.changing -= 1
            o.both({"freq": F_HOME, "mode": 2})
            res["band"] = {n: {"next": want[n][0]["n"], "up": up[n], "down": down[n]} for n in o.r}
            s.confirm(str(res["band"]))
        with o.step("MODE 0-7 from the Panel on both, each read back alike") as s:
            seen = []
            for m in range(8):
                _both_raw(o, f"set mode {m}", f"mode {m}", lambda st, m=m: int(st.get("mode", -1)) == m, 5)
                seen.append(m)
            o.both({"mode": 2})
            s.confirm(f"modes {seen}")
        with o.step("SAM and WFM: refused by the X6100 (its state again, USB kept), taken by the X6200") as s:
            X1, X2 = o.r[H.A], o.r[H.B]
            got = {"modes": {n: lists[n][1] for n in o.r}}
            with bench.apart({"mode": [(2, 8), (2, 9)]}, "remote3-panel-sets: SAM and WFM, the X6200's alone, set on it "
                                                         "while the X6100 stays in USB"):
                o.changing += 1
                try:
                    for m in (8, 9):
                        t0 = time.time()
                        X1.send(f"set mode {m}")
                        err = _line_after(X1, t0, "err ", 3)
                        st_again = _line_after(X1, t0, "state ", 3)
                        time.sleep(0.5)
                        got[f"x6100_{m}"] = (err, bool(st_again), int(X1.state.get("mode", -1)))
                        if not err or "mode: not on this radio" not in err or not st_again or X1.state.get("mode") != 2:
                            raise Refused(f"{H.A}: 'set mode {m}': {got[f'x6100_{m}']} (refused, its state, mode 2 "
                                          f"wanted)")
                        X2.send(f"set mode {m}")
                        _wait(X2, f"mode {m}", lambda st, m=m: int(st.get("mode", -1)) == m, 5)
                        got[f"x6200_{m}"] = int(X2.state.get("mode", -1))
                    err10 = _ask(X2, "set mode 10", "err ", 3)
                    got["x6200_10"] = err10
                finally:
                    X2.send("set mode 2")
                    _wait(X2, "USB again", lambda st: int(st.get("mode", -1)) == 2, 5)
                    o.changing -= 1
            res["sam_wfm"] = got
            if not err10 or "not on this radio" not in err10:
                raise Refused(f"{H.B}: 'set mode 10' answered {err10!r}")
            if got["modes"].get(H.A) != 8 or got["modes"].get(H.B) != 10:
                raise Refused(f"the panel's 'modes': {got['modes']} (8 on the X6100, 10 on the X6200 wanted)")
            s.confirm(str(got))
        with o.step("STEP from the Panel: read back; one main knob detent moves the dial by it") as s:
            moved = {}
            for N in STEPS:
                _both_raw(o, f"set step {N}", f"step {N}", lambda st, N=N: int(st.get("step", 0)) == N, 5)
                o.both({"freq": F_HOME})
                o.changing += 1
                try:
                    for r in o.r.values():
                        r.send("knob main 1")
                    for n, r in o.r.items():
                        _wait(r, f"the dial a step up ({N} Hz)", lambda st: int(st.get("freq", 0)) != F_HOME, 3)
                    time.sleep(0.6)
                    moved[N] = {n: int(r.state.get("freq", 0)) - F_HOME for n, r in o.r.items()}
                finally:
                    o.changing -= 1
                o.both({"freq": F_HOME})
                if any(v != N for v in moved[N].values()):
                    raise Refused(f"step {N}: a detent moved the dials {moved[N]} Hz")
            res["step"] = moved
            s.confirm(str(moved))
        with o.step("ZOOM 1, 2, 4, 8 from the Panel: read back, the spectrum frames 100 kHz / zoom wide") as s:
            widths = {}
            for z in ZOOMS:
                _both_raw(o, f"set zoom {z}", f"zoom {z}", lambda st, z=z: int(st.get("zoom", 0)) == z, 5)
                t1 = time.time() + 0.8
                time.sleep(1.6)
                widths[z] = {}
                for n, r in o.r.items():
                    fr = [w for t, _, w, _ in list(r.r.spectra) if t >= t1]
                    widths[z][n] = fr[-1] if fr else None
                    if not fr or abs(fr[-1] - 100000 // z) > 100000 // z * 0.03:
                        raise Refused(f"{n}: zoom {z}: the frames {fr[-1] if fr else 'none'} Hz wide "
                                      f"({100000 // z} wanted)")
            res["zoom"] = widths
            s.confirm(str(widths))
        with o.step("FILTER in USB and USB-D: both edges by hand, then the presets 1.8-3.6 kHz, read back") as s:
            for m in (2, 3):
                o.both({"mode": m})
                for lo, hi in ((100, 2900), (300, 2400)) + SSB_PRESETS:
                    _both_raw(o, f"set filter {lo} {hi}", f"filter {lo}-{hi}",
                              lambda st, lo=lo, hi=hi: (int(st.get("flo", -1)), int(st.get("fhi", -1))) == (lo, hi), 5)
            o.both({"mode": 2})
            s.confirm("each edge read back on both, in USB and USB-D")
        return True, f"BAND, MODE, STEP, ZOOM and FILTER from the Panel on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            for k in ("step", "zoom"):
                if found[n][k] is not None:
                    try:
                        r.send(f"set {k} {int(found[n][k])}")
                    except OSError:
                        pass
        time.sleep(1.0)
        oa.home_both(o)


# ==== The FT8 tab: Open/Close, the app holding the dial, MODE and TX Hz (panel-ft8-open-close, -app-holds-freq,
#      -ft8-mode-txfreq) ====

def t_panel_ft8(o):
    """Both radios on 14.074: 'ft8 open' on both: an 'ft8 {"open":1,...}' line and the state's app FT8; the app holds
    the dial: lock 1 with ulock 0, 'set freq' refused ('freq: locked ...', the dial kept); the user's LOCK on (ulock 1)
    and off again leaves the app's hold (lock 1); 'ft8 mode' three times steps FT8, FT4, FT2 and back (the state's app
    and the app's proto with it); 'ft8 txfreq 1500' -> the app's txf 1500 (put back); 'ft8 bogus' -> 'err ft8 bogus';
    the user's LOCK on, 'ft8 close': 'ft8 {"open":0...}', app '', the user's lock still on as set (lock 1, ulock 1);
    off after"""
    res = {}
    ulock0 = {n: int(r.state.get("ulock", 0)) for n, r in o.r.items()}
    try:
        with o.step("'ft8 open' on both: the app's 'ft8 {\"open\":1...}', the state's app FT8, both on 14.074") as s:
            t0 = time.time()
            H.ft8_both(o, F_FT8)
            for n, r in o.r.items():
                opened = [x for x in _lines_since(r, t0, "ft8 {") if '"open":1' in x]
                if not opened or r.state.get("app") not in FT8_APPS:
                    raise Refused(f"{n}: after 'ft8 open': {len(opened)} 'ft8 {{\"open\":1' lines, app "
                                  f"{r.state.get('app')!r}")
            s.confirm(str({n: r.state.get("app") for n, r in o.r.items()}))

        def hold(n, r):
            st = r.state
            if int(st.get("lock", 0)) != 1 or int(st.get("ulock", 1)) != 0:
                raise Refused(f"{n}: the app open: lock {st.get('lock')}, ulock {st.get('ulock')} (1, 0 wanted)")
            f0 = int(st.get("freq", 0))
            err = _ask(r, f"set freq {f0 + 1000}", "err ", 3)
            time.sleep(0.5)
            if not err or "freq: locked" not in err or int(r.state.get("freq", 0)) != f0:
                raise Refused(f"{n}: 'set freq' with the app open: {err!r}, the dial {r.state.get('freq')}")
            r.send("set lock 1")
            _wait(r, "the user's lock on", lambda s_: int(s_.get("ulock", 0)) == 1 and int(s_.get("lock", 0)) == 1, 4)
            r.send("set lock 0")
            _wait(r, "the user's lock off", lambda s_: int(s_.get("ulock", 1)) == 0, 4)
            time.sleep(1.0)
            kept = int(r.state.get("lock", 0))
            if kept != 1:
                raise Refused(f"{n}: the user's LOCK off took the app's hold with it (lock {kept})")
            return {"refused": err, "hold_kept": kept}
        with o.step("the app holds the dial on both: lock 1 / ulock 0, 'set freq' refused; LOCK on and off leaves the "
                    "app's hold") as s:
            res["hold"] = H.in_parallel(o, hold, wait=30)
            s.confirm(str(res["hold"]))

        def modes(n, r):
            seen = [(r.ft8.get("proto"), r.state.get("app"))]
            for _ in range(3):
                p = r.ft8.get("proto")
                r.send("ft8 mode")
                r.wait("the protocol stepped", lambda p=p: r.ft8.get("proto") != p, 6)
                bench.settled(r, still=1.0, timeout=6.0)
                seen.append((r.ft8.get("proto"), r.state.get("app")))
            return seen
        with o.step("'ft8 mode' three times on both: FT8, FT4, FT2, FT8") as s:
            o.changing += 1
            try:
                res["modes"] = H.in_parallel(o, modes, wait=45)
            finally:
                o.changing -= 1
            for n, seen in res["modes"].items():
                apps = [a for _, a in seen]
                if apps != ["FT8", "FT4", "FT2", "FT8"]:
                    raise Refused(f"{n}: MODE stepped the apps {apps} (FT8, FT4, FT2, FT8 wanted)")
            oa.align(o)
            s.confirm(str({n: [a for _, a in v] for n, v in res["modes"].items()}))
        with o.step("'ft8 txfreq 1500': the app's TX Hz 1500 (put back); 'ft8 bogus' -> 'err ft8 bogus'") as s:
            tx0 = {n: r.ft8.get("txf") for n, r in o.r.items()}
            try:
                for n, r in o.r.items():
                    want = 1500 if tx0[n] != 1500 else 1600
                    r.send(f"ft8 txfreq {want}")
                    r.wait(f"TX Hz {want}", lambda r=r, w=want: r.ft8.get("txf") == w, 5)
                    err = _ask(r, "ft8 bogus", "err ", 3)
                    res.setdefault("txf", {})[n] = (tx0[n], want, err)
                    if err != "err ft8 bogus":
                        raise Refused(f"{n}: 'ft8 bogus' answered {err!r}")
            finally:
                for n, r in o.r.items():
                    if tx0[n] is not None and r.ft8.get("txf") != tx0[n]:
                        r.send(f"ft8 txfreq {tx0[n]}")
            s.confirm(str(res["txf"]))
        with o.step("the user's LOCK on, 'ft8 close' on both: 'ft8 {\"open\":0...}', app '', the user's lock kept") as s:
            for r in o.r.values():
                r.send("set lock 1")
            for r in o.r.values():
                _wait(r, "the user's lock on", lambda s_: int(s_.get("ulock", 0)) == 1, 4)
            t1 = time.time()
            o.changing += 1
            try:
                for r in o.r.values():
                    r.send("ft8 close")
                for n, r in o.r.items():
                    r.wait("FT8 closed", lambda r=r: r.ft8.get("open") == 0 and r.state.get("app") == "", 10)
            finally:
                o.changing -= 1
            for n, r in o.r.items():
                closed = [x for x in _lines_since(r, t1, "ft8 {") if '"open":0' in x]
                st = r.state
                res.setdefault("close", {})[n] = {"lines": len(closed), "lock": st.get("lock"), "ulock": st.get("ulock")}
                if not closed or int(st.get("lock", 0)) != 1 or int(st.get("ulock", 0)) != 1:
                    raise Refused(f"{n}: after 'ft8 close': {res['close'][n]} (an open 0 line, lock 1 and ulock 1 "
                                  f"as the user set wanted)")
            s.confirm(str(res["close"]))
        return True, f"the FT8 tab's Open/Close, its hold, MODE and TX Hz on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                r.send("ft8 close")
                r.send(f"set lock {ulock0[n]}")
            except OSError:
                pass
        for n, r in o.r.items():
            try:
                _wait(r, "the user's lock as found", lambda s_, n=n: int(s_.get("ulock", 0)) == ulock0[n], 5)
            except Refused as e:
                o.st.ev(f"{n}: {e}", "bad")
        try:
            o.apps_closed(F_FT8, 3)
        except Refused:
            pass
        oa.home_both(o)


# ==== The WeFax commands (panel-wefax-cmds) ====

def t_panel_wefax(o):
    """'wefax open' on both: the state's app 'WeFax' and a 'wefax {"open":1...}' line; 'wefax auto' -> its auto 1,
    'wefax cont' -> auto 0 (each without an err; Auto put back as found); 'wefax foo' -> 'err wefax foo'; 'wefax close' ->
    app ''"""
    res = {}
    auto0 = {}
    try:
        with o.step("'wefax open' on both: app WeFax, 'wefax {\"open\":1'; both alike on one dial") as s:
            o.changing += 1
            try:
                for r in o.r.values():
                    r.send("wefax open")
                for n, r in o.r.items():
                    _wait(r, "WeFax open", lambda st: st.get("app") == "WeFax", 12)
                    bench.settled(r, still=1.0, timeout=6.0)
                oa.align(o)
            finally:
                o.changing -= 1
            for n, r in o.r.items():
                r.wait("the WeFax state", lambda r=r: _last_json(r, "wefax").get("open") == 1, 5)
                auto0[n] = _last_json(r, "wefax").get("auto")
            s.confirm(f"auto as found {auto0}")
        with o.step("'wefax auto' -> auto 1, 'wefax cont' -> auto 0, no err; 'wefax foo' refused") as s:
            for n, r in o.r.items():
                t1 = time.time()
                for cmd, want in (("auto", 1), ("cont", 0), ("auto", 1)):
                    r.send(f"wefax {cmd}")
                    r.wait(f"Auto {want}", lambda r=r, w=want: _last_json(r, "wefax").get("auto") == w, 5)
                errs = [x for x in _lines_since(r, t1, "err wefax")]
                foo = _ask(r, "wefax foo", "err ", 3)
                res[n] = {"errs": errs, "foo": foo}
                if errs or foo != "err wefax foo":
                    raise Refused(f"{n}: auto/cont {errs}, 'wefax foo' {foo!r}")
            s.confirm(str(res))
        with o.step("'wefax close' on both: app ''") as s:
            for n, r in o.r.items():
                if auto0.get(n) == 0:
                    r.send("wefax cont")
            o.changing += 1
            try:
                for r in o.r.values():
                    r.send("wefax close")
                for n, r in o.r.items():
                    _wait(r, "WeFax closed", lambda st: st.get("app") != "WeFax", 10)
            finally:
                o.changing -= 1
            s.confirm(str({n: r.state.get("app") for n, r in o.r.items()}))
        return True, f"the WeFax commands on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                if r.state.get("app") == "WeFax":
                    if auto0.get(n) == 0:
                        r.send("wefax cont")
                    r.send("wefax close")
            except OSError:
                pass
        oa.home_both(o)


# ==== The Log tab: a QSO by hand, its mode, logq's receipts (panel-log-qso, -log-mode, -logq-idempotent, -logq-query) ====

LOG_RING = 64                   # remote_server.c LOG_ANSWERS: the receipts kept


def _log_both(o, line, expect=None, secs=8.0):
    """'log LINE' from the bench's session on both at once: {name: (t0, its message matching expect or None)}"""
    def one(n, r):
        t0 = nw._log_qso(r, line)
        said = oa.wait_msg(r, t0, expect, secs) if expect else None
        return t0, said
    return H.in_parallel(o, one, wait=secs + 20)


def _rec_of(r, call):
    """The newest day-log record of call on r (Refused when none)"""
    recs = _recs(r, call)
    if not recs:
        raise Refused(f"{r.name}: no {call} in the day's ADIF log")
    return recs[-1]


def _logq(r, qid, text, secs=6.0):
    """'logq ID TEXT' from the bench's session: its answer 'logged ID ...'"""
    return _ask(r, f"logq {qid} {text}", f"logged {qid} ", secs)


def _logq_ask(r, qid, text=None, secs=5.0):
    return _ask(r, f"logq? {qid}" + (f" {text}" if text else ""), f"logged {qid} ", secs)


def t_panel_log(o):
    """Both radios, Wavelog's upload and the WSJT-X UDP off (their files kept, put back), the test QSOs taken out after:
    'log Q9TST|59|57|Bench' in USB on 14.200 -> 'logged ok', the day's ADIF has Q9TST on the state's frequency (FREQ in
    MHz), its reports and name, MODE SSB; a view-only connection's 'log' -> 'err view only', nothing written. The mode
    logged: CW on 14.040 CW, CW in CW-R with SSTV open, PSK (SUBMODE PSK31) with PSK31 open, AM in AM, none in USB-D on
    14.100 with no app ('logged without a mode' said). 'logq ID Q3TST|59|59|x' -> 'logged ID ok'; the same again -> the
    same answer, one record; another QSO under that ID -> 'logged ID conflict', not written; 'logq? ID' with the same
    QSO -> ok, with another -> conflict, a number never sent -> unknown; 65 more receipts: the first unknown; a receipt,
    the GUI restarted (planned): unknown"""
    res = {n: {} for n in o.r}
    try:
        oa.close_both(o)
        with contextlib.ExitStack() as keep:
            for _, r in _both(o):
                keep.enter_context(nw._qso_quiet(r))
            with o.step("both on 14.200 USB: 'log Q9TST|59|57|Bench' -> logged ok; the ADIF record on the dial, SSB") as s:
                oa.align(o, F_HOME, 2)
                _log_both(o, "Q9TST|59|57|Bench")
                for n, r in o.r.items():
                    rec = _rec_of(r, "Q9TST")
                    f = float(rec.get("FREQ", 0) or 0) * 1e6
                    res[n]["ssb"] = {k: rec.get(k) for k in ("FREQ", "MODE", "RST_SENT", "RST_RCVD", "NAME")}
                    if abs(f - int(r.state.get("freq", 0))) > 2 or rec.get("MODE") != "SSB" or \
                            (rec.get("RST_SENT"), rec.get("RST_RCVD")) != ("59", "57") or rec.get("NAME") != "Bench":
                        raise Refused(f"{n}: the record {res[n]['ssb']} (14.200000 SSB 59 57 Bench wanted)")
                s.confirm(str({n: res[n]["ssb"] for n in o.r}))
            with o.step("a view-only connection's 'log': 'err view only', nothing written") as s:
                for n, r in o.r.items():
                    c = nw._raw(r.host)
                    try:
                        c.send("log Q8TST|59|59|View")
                        e = nw._until(c, lambda t: t.startswith("err "), 4)
                    finally:
                        c.close()
                    time.sleep(0.8)
                    res[n]["view"] = e
                    if not e or not e.startswith("err view only") or _recs(r, "Q8TST"):
                        raise Refused(f"{n}: a view-only 'log' answered {e!r}, written {bool(_recs(r, 'Q8TST'))}")
                s.confirm(str({n: res[n]["view"] for n in o.r}))
            with o.step("the mode logged: CW in CW; CW in CW-R with SSTV open; PSK/PSK31 with PSK31 open; AM in AM") as s:
                oa.align(o, F_CW, MODE["CW"])
                _log_both(o, "Q8TST|599|579|Cw")
                oa.open_both(o, APP_SSTV, "SSTV", F_HOME, 2)
                o.both({"mode": MODE["CW-R"]})
                _log_both(o, "Q7TST|599|599|Sstv")
                oa.close_both(o)
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "remote3-panel-log: each radio's PSK app on its own memory's dial (it holds it)"):
                    oa.open_both(o, APP_PSK, "PSK", same=False)
                    psk = {n: r.state.get("app") for n, r in o.r.items()}
                    if any(a not in ("PSK31", "PSK63") for a in psk.values()):
                        raise Refused(f"the PSK app open as {psk}")
                    _log_both(o, "Q6TST|599|599|Psk")
                    oa.close_both(o)
                oa.align(o, 14290000, MODE["AM"])
                _log_both(o, "Q4TST|59|59|Am")
                for n, r in o.r.items():
                    got = {c: (_rec_of(r, c).get("MODE"), _rec_of(r, c).get("SUBMODE")) for c in
                           ("Q8TST", "Q7TST", "Q6TST", "Q4TST")}
                    res[n]["modes"] = got
                    want = {"Q8TST": ("CW", None), "Q7TST": ("CW", None), "Q6TST": ("PSK", psk[n]), "Q4TST": ("AM", None)}
                    if got != want:
                        raise Refused(f"{n}: the modes logged {got} ({want} wanted)")
                s.confirm(str({n: res[n]["modes"] for n in o.r}))
            with o.step("USB-D on 14.100, no app: logged without a mode, said") as s:
                oa.align(o, 14100000, MODE["USB-D"])
                said = _log_both(o, "Q5TST|59|59|Data", r"without a mode", 12)
                for n, r in o.r.items():
                    rec = _rec_of(r, "Q5TST")
                    res[n]["no_mode"] = {"said": said[n][1][:70], "MODE": rec.get("MODE")}
                    if rec.get("MODE"):
                        raise Refused(f"{n}: logged in USB-D away from FT8/FT4 with MODE {rec.get('MODE')!r}")
                s.confirm(str({n: res[n]["no_mode"] for n in o.r}))
            oa.align(o, F_HOME, 2)
            with o.step("logq: a receipt; the same again: the same, one record; another QSO under its number: conflict, "
                        "not written; logq? ok, conflict, unknown") as s:
                def receipts(n, r):
                    qid = random.randrange(10 ** 9, 10 ** 12)
                    a1 = _logq(r, qid, "Q3TST|59|59|x")
                    a2 = _logq(r, qid, "Q3TST|59|59|x")
                    a3 = _logq(r, qid, "Q3TST|59|57|y")
                    time.sleep(1.0)
                    n_rec = len(_recs(r, "Q3TST"))
                    q1 = _logq_ask(r, qid, "Q3TST|59|59|x")
                    q2 = _logq_ask(r, qid, "Q3TST|59|57|y")
                    q3 = _logq_ask(r, qid + 7, "Q3TST|59|59|x")
                    got = {"id": qid, "answers": [a1, a2, a3], "records": n_rec, "asked": [q1, q2, q3]}
                    want = [f"logged {qid} ok", f"logged {qid} ok", f"logged {qid} conflict"]
                    if got["answers"] != want or n_rec != 1:
                        raise Refused(f"{n}: logq {got} ({want}, one record wanted)")
                    if [q1, q2, q3] != [f"logged {qid} ok", f"logged {qid} conflict", f"logged {qid + 7} unknown"]:
                        raise Refused(f"{n}: logq? answered {[q1, q2, q3]}")
                    return got
                res["receipts"] = H.in_parallel(o, receipts, wait=60)
                s.confirm(str({n: v["answers"] for n, v in res["receipts"].items()}))
            with o.step(f"{LOG_RING + 1} more receipts on each: the first then unknown (only the last {LOG_RING} kept)") as s:
                def ring(n, r):
                    qid = res["receipts"][n]["id"]
                    base = qid + 1000
                    ok = 0
                    for k in range(LOG_RING + 1):
                        if _logq(r, base + k, f"Q0TST|5{k % 10}|5{k // 10 % 10}|r{k}", 8) == f"logged {base + k} ok":
                            ok += 1
                    first = _logq_ask(r, qid, "Q3TST|59|59|x")
                    last = _logq_ask(r, base + LOG_RING, f"Q0TST|5{LOG_RING % 10}|5{LOG_RING // 10 % 10}|r{LOG_RING}")
                    if ok != LOG_RING + 1 or first != f"logged {qid} unknown" or last != f"logged {base + LOG_RING} ok":
                        raise Refused(f"{n}: {ok} of {LOG_RING + 1} logged; the first then {first!r}, the last {last!r}")
                    return {"logged": ok, "first": first, "last": last}
                res["ring"] = H.in_parallel(o, ring, wait=240)
                s.confirm(str(res["ring"]))
            with o.step("a receipt, then each GUI restarted (planned): the receipt unknown") as s:
                for n, r in o.r.items():
                    qid = random.randrange(10 ** 9, 10 ** 12)
                    a = _logq(r, qid, "Q3TST|55|55|z")
                    if a != f"logged {qid} ok":
                        raise Refused(f"{n}: logq before the restart answered {a!r}")
                    oa.gui_restart(o, n, "logq's receipts are not kept through a restart")
                    q = _logq_ask(r, qid, "Q3TST|55|55|z")
                    res[n]["restart"] = q
                    if q != f"logged {qid} unknown":
                        raise Refused(f"{n}: after the restart logq? answered {q!r}")
                s.confirm(str({n: res[n]["restart"] for n in o.r}))
        return True, f"the Log tab's QSOs, modes and receipts on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The phone's clock (panel-clock-set-from-phone) ====

def t_panel_clock(o):
    """On each radio in turn: with NTP keeping its clock a phone 5 s ahead ('clk MS RTT') is answered 'clk ntp' (or
    'clk gps') and the clock stays; a round trip over a second 'clk slow', 'clk 12 34' 'err clk MS RTT'. ntpd stopped
    and the clock set to itself (the kernel then marks it unsynced): the right time -> 'clk ok' (within 0.3 s, nothing
    set); 'clk <now + 5 s> RTT' -> 'clk set ~5000', the
    radio's clock 5 s ahead of this computer's, its clock chip (RTC) too, 'Clock set from the phone: +5.0 s' said.
    Put back: the phone's way with the right time (the clock back within 0.5 s), ntpd started again (waited for to
    keep the clock). The owner's word on the radios' clocks first, as js8-time-sync (owner_ok_clock)"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_clock")):
        raise Refused("needs the owner's word: a radio's clock and RTC set 5 s off with NTP stopped (owner_ok_clock)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {"put_back": {"off_s": None}}
            stopped = False
            try:
                with o.step(f"{n}: NTP keeping the clock: a phone 5 s ahead refused, nothing moved; 'clk slow', 'err "
                            f"clk'") as s:
                    if _ntpd(r) != 1:
                        raise Refused(f"{n}: ntpd does not keep the clock now (asked as the GUI asks): the refusal "
                                      f"cannot be shown")
                    rtt = _rtt(r)
                    off0 = oa._clock_off(r)
                    a = _clk(r, int(time.time() * 1000) + 5000, rtt)
                    slow = _clk(r, int(time.time() * 1000), 5000)
                    bad = _clk(r, 12, 34)
                    off1 = oa._clock_off(r)
                    out["kept"] = {"answer": a, "slow": slow, "bad": bad, "moved_s": round(off1 - off0, 3), "rtt": rtt}
                    if not a or not a.startswith(("clk ntp ", "clk gps ")) or abs(off1 - off0) > 0.3:
                        raise Refused(f"{n}: with NTP: {out['kept']}")
                    if not (slow or "").startswith("clk slow ") or bad != "err clk MS RTT":
                        raise Refused(f"{n}: {out['kept']}")
                    s.confirm(str(out["kept"]))
                with o.step(f"{n}: ntpd stopped, the clock unsynced: a phone 5 s ahead sets it, the RTC too, said") as s:
                    oa.ssh(r, "/etc/init.d/S49ntp stop >/dev/null 2>&1; sleep 1; "
                              "python3 -c 'import time;time.clock_settime(time.CLOCK_REALTIME, time.time())'")
                    stopped = True
                    ntp = _ntpd(r)
                    # the GUI asks ntpd at most every 10 s (clock_sync.c NTPD_ASK_S): asked again sooner it still
                    # said 'clk ntp' and set nothing (12-04); the right time, which moves nothing, asked till it is
                    # answered afresh: within 0.3 s, 'clk ok'
                    t_near = time.time()
                    while True:
                        near = _clk(r, int(time.time() * 1000), rtt)
                        if not (near or "").startswith("clk ntp ") or time.time() - t_near > 16:
                            break
                        time.sleep(2.0)
                    off0 = oa._clock_off(r)
                    rtc0 = _rtc_off(r)
                    t0 = time.time()
                    a = _clk(r, int(time.time() * 1000) + 5000, rtt)
                    if a and a.startswith("clk gps "):
                        raise Refused(f"{n}: a GPS fix keeps its clock ('{a}'): the phone's clock rightly refused, the "
                                      f"set not shown (a GPS for gpsd Off shows it)")
                    diff = int(a.split()[2]) if a and a.startswith("clk set ") else None
                    if diff is None:
                        raise Refused(f"{n}: with ntpd stopped a phone 5 s ahead answered {a!r} ('clk set ~5000' "
                                      f"wanted; the right time: {near!r})")
                    said = oa.wait_msg(r, t0, r"Clock set from the phone: \+\d+\.\d s", 8)
                    off1 = oa._clock_off(r)
                    time.sleep(2.5)                 # x6100-rtc writes the chip on its second's turn
                    rtc1 = _rtc_off(r)
                    oa.shot(o, r, "clock set from the phone")
                    # each clock chip against this computer's clock (its offset from the radio's plus the radio's
                    # own): before, on time; after, 5 s ahead with the radio's clock when it was written
                    chip = {k: round((v + off1) - (rtc0.get(k, 0.0) + off0), 1) for k, v in rtc1.items()}
                    out["set"] = {"ntpd": ntp, "near": near, "answer": a, "said": said[:60],
                                  "moved_s": round(off1 - off0, 2), "rtc_moved_s": chip}
                    if not (near or "").startswith("clk ok "):
                        raise Refused(f"{n}: with ntpd stopped the right time answered {near!r} ('clk ok' wanted)")
                    if diff is None or not 4500 <= diff <= 5600:
                        raise Refused(f"{n}: with ntpd stopped: {out['set']} ('clk set ~5000' wanted)")
                    if not 4.5 <= off1 - off0 <= 5.6:
                        raise Refused(f"{n}: its clock moved {off1 - off0:+.2f} s, not ~+5")
                    if not chip or not any(3.5 <= v <= 6.5 for v in chip.values()):
                        raise Refused(f"{n}: its clock chip moved {chip} s (the RTC not set with it)")
                    s.confirm(str(out["set"]))
            finally:
                if stopped:
                    try:
                        try:
                            back = _clk(r, int(time.time() * 1000), _rtt(r))
                        except Refused as e:
                            back = str(e)
                        off = oa._clock_off(r)
                        if abs(off) > 0.5:          # the phone's way refused or short: set straight from here
                            oa.ssh(r, f"python3 -c 'import time;time.clock_settime(time.CLOCK_REALTIME, time.time() "
                                      f"- ({off:.3f}))'; /usr/sbin/x6100-rtc save >/dev/null 2>&1 || "
                                      f"hwclock -w -u -f /dev/rtc1 2>/dev/null; true")
                            off = oa._clock_off(r)
                        out["put_back"] = {"answer": back, "off_s": round(off, 3)}
                    finally:
                        oa.ssh(r, "/etc/init.d/S49ntp start >/dev/null 2>&1; true")
                    t1 = time.time()
                    while time.time() - t1 < 120 and _ntpd(r) != 1:
                        time.sleep(5)
                    out["ntpd_back_s"] = round(time.time() - t1) if _ntpd(r) == 1 else None
                    if out["put_back"]["off_s"] is None or abs(out["put_back"]["off_s"]) > 0.5:
                        raise Refused(f"{n}: its clock NOT put back: {out['put_back']}")
        return True, f"the phone's clock refused with NTP, taken without it, put back on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                oa.ssh(r, "pidof ntpd >/dev/null || /etc/init.d/S49ntp start >/dev/null 2>&1; true")
            except (Refused, OSError, subprocess.SubprocessError):
                pass
        oa.home_both(o)


# ==== Sound: the RX audio over TCI, as the Panel takes it (panel-sound-tci) ====

PAGE_AUDIO = ("audio_samplerate:24000;audio_stream_sample_type:int16;audio_stream_channels:1;"
              "audio_stream_samples:512;audio_start:0;")      # panel.html AUDIO_START


def _tci_raw(host, port=50001, rcvbuf=None, headers=None):
    """A bare WebSocket to TCI (rcvbuf: its receive buffer set before connecting, as a slow client's)"""
    ip = socket.getaddrinfo(host, port, socket.AF_INET)[0][4][0]
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if rcvbuf:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
    s.settimeout(6)
    s.connect((ip, port))
    key = base64.b64encode(os.urandom(16)).decode()
    extra = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
    s.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{extra}\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        d = s.recv(4096)
        if not d:
            raise ConnectionError("TCI closed during the handshake")
        buf += d
    head, _, rest = buf.partition(b"\r\n\r\n")
    if b" 101" not in head.split(b"\r\n")[0]:
        raise ConnectionError(f"no TCI WebSocket: {head[:60]!r}")
    s.settimeout(0.3)
    return s, bytearray(rest)


def _ws_send(s, op, payload):
    mask = os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
    s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))


def _ws_frames(s, buf):
    """[(opcode, payload)] whole in buf after one read of s (closed: None)"""
    try:
        d = s.recv(262144)
        if not d:
            return None
        buf += d
    except socket.timeout:
        pass
    out = []
    while len(buf) >= 2:
        n, i = buf[1] & 0x7F, 2
        if n == 126:
            if len(buf) < 4:
                break
            n, i = struct.unpack_from(">H", buf, 2)[0], 4
        elif n == 127:
            if len(buf) < 10:
                break
            n, i = struct.unpack_from(">Q", buf, 2)[0], 10
        if len(buf) < i + n:
            break
        out.append((buf[0] & 0x0F, bytes(buf[i:i + n])))
        del buf[:i + n]
    return out


def _tci_stream(host, fmt, secs, pause_at=None, pause_s=0.0, rcvbuf=None):
    """TCI's RX audio in fmt ((rate, type, channels, samples a frame)) for secs from this computer, the server's PINGs
    answered: per 5 s window the share of real time, the longest gap, bytes a second; with pause_at the reading
    stopped pause_s at that second (a client that cannot keep up), then what came in the first second after it (the
    backlog, in seconds of audio) and the share after"""
    rate, typ, ch, ns = fmt
    bps = {"int16": 2, "int24": 3, "int32": 4, "float32": 4}[typ] * ch
    s, buf = _tci_raw(host, rcvbuf=rcvbuf)
    st = {"windows": [], "gap": 0.0, "closed": None, "pings": 0, "rate": None, "ch": None, "bytes": 0}
    t0 = time.time()
    try:
        _ws_send(s, 1, (f"audio_samplerate:{rate};audio_stream_sample_type:{typ};audio_stream_channels:{ch};"
                        f"audio_stream_samples:{ns};audio_start:0;").encode())
        t0 = tw = time.time()
        got_w, last, resumed, skip_until = 0.0, None, None, None
        backlog = 0.0                       # seconds of audio that came in the first second after the pause
        while time.time() - t0 < secs:
            if pause_at is not None and resumed is None and time.time() - t0 >= pause_at:
                time.sleep(pause_s)         # nothing read meanwhile: the server's queue and the kernel's fill
                resumed = time.time()
                skip_until, last = resumed + 1.0, None
            fr = _ws_frames(s, buf)
            if fr is None:
                st["closed"] = round(time.time() - t0, 1)
                break
            now = time.time()
            for op, p in fr:
                if op == 9:
                    _ws_send(s, 0xA, p)
                    st["pings"] += 1
                elif op == 8:
                    st["closed"] = round(now - t0, 1)
                elif op == 2 and len(p) > 64 and struct.unpack_from("<8I", p, 0)[6] == 1:
                    h = struct.unpack_from("<8I", p, 0)
                    st["rate"], st["ch"] = h[1], h[7]
                    a = (len(p) - 64) / bps
                    st["bytes"] += len(p) - 64
                    if skip_until is not None and now < skip_until:
                        backlog += a / rate
                    else:
                        got_w += a
                    if last is not None:
                        st["gap"] = max(st["gap"], now - last)
                    last = now
            if st["closed"] is not None:
                break
            if skip_until is not None and now >= skip_until and tw < skip_until:
                tw, got_w = now, 0.0        # the window the pause cut is dropped: a new one from here
            elif now - tw >= 5 and (skip_until is None or now >= skip_until):
                st["windows"].append(round(got_w / rate / (now - tw) * 100, 1))
                tw, got_w = now, 0.0
        if resumed is not None:
            st["backlog_s"] = round(backlog - 1.0, 2)
        try:
            _ws_send(s, 1, b"audio_stop:0;")
        except OSError:
            pass
    finally:
        try:
            s.close()
        except OSError:
            pass
    st["secs"] = round(time.time() - t0, 1)
    return st


class _Pinger:
    """ping to the radio each 0.5 s while a stream runs: the WiFi's own stalls (the X6100's: 0.4-1 s now and then
    on 12-07, idle, where the X6200's stayed under 50 ms on the same access point) told from the radio's"""

    def __init__(self, host):
        self.rtts, self.p = [], None
        try:
            self.p = subprocess.Popen(["ping", "-i", "0.5", host], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      text=True)
            threading.Thread(target=self._read, daemon=True).start()
        except OSError:
            self.p = None

    def _read(self):
        for line in self.p.stdout:
            m = re.search(r"time=([\d.]+)", line)
            if m:
                self.rtts.append(float(m.group(1)))

    def stop(self):
        if self.p:
            self.p.terminate()
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()
        return {"n": len(self.rtts), "max_ms": round(max(self.rtts)) if self.rtts else None,
                "over_300": sum(1 for x in self.rtts if x > 300)}


def _stream_judged(host, fmt, secs, ok, **kw):
    """_tci_stream with the radio pinged meanwhile; one that fails ok() while the ping stalled over 300 ms (the WiFi,
    which TCI's frames are dropped for rather than sent late, by design) measured once more, the first kept in
    "wifi_first". The result's "ping": what the ping saw"""
    pg = _Pinger(host)
    st = _tci_stream(host, fmt, secs, **kw)
    st["ping"] = pg.stop()
    if not ok(st) and (st["ping"]["max_ms"] or 0) > 300:
        first = {k: st.get(k) for k in ("windows", "gap", "closed", "ping")}
        pg = _Pinger(host)
        st = _tci_stream(host, fmt, secs, **kw)
        st["ping"] = pg.stop()
        st["wifi_first"] = first
    return st


# A page's WebSockets: their binary frames counted by URL (window.__wsbin: {url: [frames, bytes]}), the texts it
# sends kept (window.__wssent)
COUNT_JS = r"""
(() => {
  if (window.__wsbin) return;
  window.__wsbin = {}; window.__wssent = [];
  const W = window.WebSocket, send = W.prototype.send;
  W.prototype.send = function (d) { if (typeof d === 'string' && window.__wssent.length < 2000) window.__wssent.push([Date.now(), String(this.url), d]); return send.call(this, d); };
  function R(url, p) {
    const ws = p === undefined ? new W(url) : new W(url, p);
    ws.addEventListener('message', function (e) {
      if (typeof e.data === 'string') return;
      const k = String(url).split('?')[0], n = e.data.byteLength || e.data.size || 0;
      const c = window.__wsbin[k] || (window.__wsbin[k] = [0, 0]);
      c[0] += 1; c[1] += n;
    });
    return ws;
  }
  R.prototype = W.prototype; R.CONNECTING = 0; R.OPEN = 1; R.CLOSING = 2; R.CLOSED = 3;
  window.WebSocket = R;
})();
"""


def _tci_count(page):
    """The page's binary frames from its TCI socket (port 50001, or /ws/tci through https): (frames, bytes)"""
    d = page.evaluate("window.__wsbin || {}")
    hits = [v for k, v in d.items() if ":50001" in k or "/tci" in k]
    return (sum(v[0] for v in hits), sum(v[1] for v in hits)) if hits else (0, 0)


def t_panel_sound(o):
    """On each radio: TCI from this computer as the Panel asks (24 kHz int16 mono, 512 a frame, audio_start:0): RX
    audio frames for 30 s, every 5 s window 95-105 % of real time, no gap over a second, the connection kept; then the
    Panel itself in headless Chromium, Sound pressed: its TCI socket's frames flowing (about 47 a second, 1 kB each),
    the Sound chip ok, Sound pressed (aria-pressed), no error in the page"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: TCI as the Panel asks for 30 s: real time, no gap, not closed") as s:
                def good(st):
                    late = st["windows"][1:]
                    return st["closed"] is None and late and all(95 <= w <= 105 for w in late) and st["gap"] <= 1.0 \
                        and (st["rate"], st["ch"]) == (24000, 1)
                st = _stream_judged(r.host, (24000, "int16", 1, 512), 30, good)
                out["tci"] = {k: st.get(k) for k in ("windows", "gap", "closed", "rate", "ch", "pings", "ping",
                                                     "wifi_first") if k in st}
                if not good(st):
                    raise Refused(f"{n}: the Panel's TCI sound: {out['tci']}")
                s.confirm(str(out["tci"]))
            with o.step(f"{n}: the Panel in Chromium, Sound pressed: its TCI frames flow, the chip ok, no page error") as s:
                errors = []
                with nw._page(r, "/panel", kind="rx", mic=False, extra_js=(COUNT_JS,)) as (page, ctx):
                    page.on("pageerror", lambda e: errors.append(str(e)[:120]))
                    page.click("#snd")
                    chip = nw._wait_page(page, "the Sound chip ok", nw._chip_js("Sound", "ok"), 15)
                    f0, b0 = _tci_count(page)
                    time.sleep(5.0)
                    f1, b1 = _tci_count(page)
                    pressed = page.get_attribute("#snd", "aria-pressed")
                rate = (f1 - f0) / 5.0
                out["page"] = {"chip": chip, "frames_s": round(rate, 1), "bytes_s": round((b1 - b0) / 5.0),
                               "pressed": pressed, "errors": errors[:3]}
                if pressed != "true" or not 35 <= rate <= 60 or errors:
                    raise Refused(f"{n}: the Panel's Sound: {out['page']}")
                s.confirm(str(out["page"]))
        return True, f"the Panel's sound over TCI on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001  (playwright's own errors)
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


# ==== open ACTION, open sentry L, the rxo state (panel-open-app, -open-sentry, -rxo-state) ====

def _all(o, cmd, what, pred, secs=10.0):
    """cmd to both radios as one change (an app or a page moves the dial), pred(state) waited for on each, then both
    alike again where nothing holds the dial"""
    o.changing += 1
    try:
        for r in o.r.values():
            r.send(cmd)
        for n, r in o.r.items():
            _wait(r, what, pred, secs)
            bench.settled(r, still=1.0, timeout=6.0)
    finally:
        o.changing -= 1


def t_panel_open(o):
    """Both radios from the classic screen (win '', pg ''): 'open 113' -> win 'Cluster' (its picture kept, read for
    its words), 'close' -> win ''; 'open sentry A' to G -> win 'Sentry' and pg the letter on both; 'open sentry H' ->
    the Airspace window, 'open sentry I' -> the direction finder, each closed again; 'close' on the Sentry -> win '' and
    pg ''. The rxo state: 0 on the classic screen with the bench's TX session in control; a no-TX session's 'control
    take' -> rxo 1; its 'control release' -> rxo 0; 'open sentry A' -> rxo 1 (the Sentry holds the radio receive only)"""
    import orch_cable as oc
    res = {}
    look = []
    try:
        with o.step("both on the classic screen: win '', pg ''") as s:
            for r in o.r.values():
                oc.classic(r)
            o.both({"freq": F_HOME, "mode": 2})
            for n, r in o.r.items():
                if r.state.get("win") or r.state.get("pg"):
                    raise Refused(f"{n} on the classic screen: win {r.state.get('win')!r}, pg {r.state.get('pg')!r}")
            s.confirm("")
        with o.step(f"'open {APP_CLUSTER}' on both: win 'Cluster' (pictured); 'close': win ''") as s:
            _all(o, f"open {APP_CLUSTER}", "the Cluster window", lambda st: str(st.get("win", "")).startswith("Cluster"))
            words = {}
            for n, r in o.r.items():
                p = oa.shot(o, r, "open Cluster")
                words[n] = oa.ocr_has(oa.ocr(p, box=oa.WINDOW_BOX, psm=11) + oa.ocr(p, psm=11), "CLUSTER") or \
                    oa.ocr_has(oa.ocr(p, psm=11), "SPOT")
                if not words[n]:
                    look.append(f"{n}: the Cluster window's picture not read as Cluster")
            _all(o, "close", "the window closed", lambda st: st.get("win") == "")
            oa.align(o, F_HOME, 2)
            res["cluster"] = words
            s.confirm(f"read on the picture: {words}")
        with o.step("'open sentry A' to 'G' on both: win 'Sentry', pg the letter") as s:
            for L in "ABCDEFG":
                o.changing += 1
                try:
                    bench.open_page_both([o.r[H.A], o.r[H.B]], L)
                finally:
                    o.changing -= 1
                for n, r in o.r.items():
                    if r.state.get("win") != "Sentry" or r.state.get("pg") != L:
                        raise Refused(f"{n}: 'open sentry {L}': win {r.state.get('win')!r}, pg {r.state.get('pg')!r}")
            s.confirm("A-G")
        with o.step("'open sentry H': win Airspace; 'open sentry I': win Direction finder; each closed") as s:
            for L, name in (("H", "Airspace"), ("I", "Direction finder")):
                _all(o, f"open sentry {L}", f"the {name} window", lambda st, name=name: st.get("win") == name, 12)
                res[L] = {n: (r.state.get("win"), r.state.get("pg")) for n, r in o.r.items()}
                _all(o, "close", f"the {name} window closed", lambda st, name=name: st.get("win") != name, 10)
                oa.align(o, F_HOME, 2)
            s.confirm(str({k: res[k] for k in ("H", "I")}))
        with o.step("'open sentry A', then 'close' on the Sentry: win '' and pg '' on both") as s:
            o.changing += 1
            try:
                bench.open_page_both([o.r[H.A], o.r[H.B]], "A")
            finally:
                o.changing -= 1
            _all(o, "close", "the Sentry closed", lambda st: st.get("win") == "" and st.get("pg") == "", 10)
            oa.align(o, F_HOME, 2)
            s.confirm("")
        with o.step("rxo: 0 on the classic screen; a no-TX session's control: 1; released: 0; 'open sentry A': 1") as s:
            for n, r in o.r.items():
                r.take_control()
                _wait(r, "rxo 0 on the classic screen", lambda st: int(st.get("rxo", -1)) == 0, 5)
                c = nw._raw(r.host, _tok(r, "rx"))
                try:
                    role = nw._role(c)
                    if not role or role.split()[2] != "0":
                        raise Refused(f"{n}: the bench's rx session is {role!r}, not one without TX")
                    c.send("control take")
                    _wait(r, "rxo 1 (a no-TX session in control)", lambda st: int(st.get("rxo", 0)) == 1, 6)
                    c.send("control release")
                    _wait(r, "rxo 0 (released)", lambda st: int(st.get("rxo", 1)) == 0, 6)
                finally:
                    c.close()
                r.take_control()
            o.changing += 1
            try:
                bench.open_page_both([o.r[H.A], o.r[H.B]], "A")
            finally:
                o.changing -= 1
            for n, r in o.r.items():
                _wait(r, "rxo 1 on the Sentry", lambda st: int(st.get("rxo", 0)) == 1, 5)
            s.confirm("0, 1, 0, 1 on both")
        if look:
            return None, f"open, the Sentry's pages and rxo as they should on both; look: {look}: {res}", res
        return True, f"open ACTION, open sentry L and rxo on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.take_control()
            except (Refused, OSError):
                pass
        oa.home_both(o)


# ==== Control: one holder, take and release, ctl to every client (control-take-release) ====

def t_control(o):
    """On each radio, two operator connections with the bench's keys (A: the no-TX session, B: the TX one): A's
    'control take' -> A 'ctl browser NAME 1', B 'ctl browser NAME 0' and the bench's own session told the same; B's
    'set vol 0' meanwhile -> 'err controlled by NAME: take control first'; A's 'control release' -> 'ctl none 0' to A,
    B and the bench's session; the bench takes control again"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            a = b = None
            try:
                a = nw._raw(r.host, _tok(r, "rx"))
                ra = nw._role(a)
                b = nw._raw(r.host, _tok(r, "tx"))
                rb = nw._role(b)
                if not ra or not rb or len(ra.split(" ", 3)) < 4:
                    raise Refused(f"{n}: the two sessions' roles {ra!r}, {rb!r}")
                name_a = ra.split(" ", 3)[3]
                with o.step(f"{n}: A ({name_a}) takes control: 'ctl browser {name_a} 1' to A, '... 0' to B and the "
                            f"bench") as s:
                    a.send("control take")
                    la = nw._until(a, lambda t: t == f"ctl browser {name_a} 1", 5)
                    lb = nw._until(b, lambda t: t == f"ctl browser {name_a} 0", 5)
                    r.wait("the bench's session told", lambda: r.ctl_who == f"browser {name_a}" and not r.ctl_mine, 5)
                    out["take"] = (la, lb, r.ctl_who)
                    if not la or not lb:
                        raise Refused(f"{n}: after A's take: A {la!r}, B {lb!r}")
                    s.confirm(str(out["take"]))
                with o.step(f"{n}: B's 'set vol 0' while A holds it: 'err controlled by {name_a}: take control first'") \
                        as s:
                    b.send("set vol 0")
                    e = nw._until(b, lambda t: t.startswith("err "), 4)
                    out["refused"] = e
                    if e != f"err controlled by {name_a}: take control first":
                        raise Refused(f"{n}: B's set while A holds control: {e!r}")
                    s.confirm(e)
                with o.step(f"{n}: A's 'control release': 'ctl none 0' to A, B and the bench") as s:
                    a.send("control release")
                    la = nw._until(a, lambda t: t == "ctl none 0", 5)
                    lb = nw._until(b, lambda t: t == "ctl none 0", 5)
                    r.wait("the bench's session told", lambda: r.ctl_who == "none", 5)
                    out["release"] = (la, lb, r.ctl_who)
                    if not la or not lb:
                        raise Refused(f"{n}: after A's release: A {la!r}, B {lb!r}")
                    s.confirm(str(out["release"]))
            finally:
                for c in (a, b):
                    if c is not None:
                        c.close()
                r.take_control()
        return True, f"one holder of control at a time on both, told to every client: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The bench banner (bench-banner) ====

def _banner_read(o, r, label):
    p = _pic(o, r, label)
    if not p:
        raise Refused(f"{r.name}: no picture of the screen")
    return oa.ocr(p, box=BANNER_BOX, psm=7, scale=3) + "\n" + oa.ocr(p, box=BANNER_BOX, psm=6, scale=4, stretch=True)


def t_banner(o):
    """On each radio: 'banner REMOTE3 BANNER ALPHA' from the bench's session puts the line across the top of the
    screen (its picture read); 'banner' alone takes it away; a second session's 'banner REMOTE3 BANNER BRAVO' shows,
    and goes when that session's connection closes; a view-only connection's 'banner' -> 'err view only'. The orc's own
    banner put back"""
    res = {}
    mine = _orc_banner(o)
    try:
        for n, r in _both(o):
            out = res[n] = {}
            try:
                with o.step(f"{n}: 'banner REMOTE3 BANNER ALPHA': on the screen; 'banner': gone") as s:
                    r.send("banner REMOTE3 BANNER ALPHA")
                    time.sleep(1.0)
                    t1 = _banner_read(o, r, "banner alpha")
                    r.send("banner")
                    time.sleep(1.0)
                    t2 = _banner_read(o, r, "banner cleared")
                    out["alpha"] = (oa.ocr_has(t1, "ALPHA"), oa.ocr_has(t2, "ALPHA"))
                    if out["alpha"] != (True, False):
                        raise Refused(f"{n}: ALPHA read on the screen: set {out['alpha'][0]}, after 'banner' "
                                      f"{out['alpha'][1]} ({' '.join(t1.split())[:60]!r})")
                    s.confirm("shown, then gone")
                with o.step(f"{n}: another session's banner: shown, gone when its connection closes") as s:
                    c = nw._raw(r.host, _tok(r, "rx"))
                    try:
                        nw._role(c)
                        c.send("banner REMOTE3 BANNER BRAVO")
                        time.sleep(1.0)
                        t3 = _banner_read(o, r, "banner bravo")
                    finally:
                        c.close()
                    time.sleep(2.0)
                    t4 = _banner_read(o, r, "banner its session gone")
                    out["bravo"] = (oa.ocr_has(t3, "BRAVO"), oa.ocr_has(t4, "BRAVO"))
                    if out["bravo"] != (True, False):
                        raise Refused(f"{n}: BRAVO read: set {out['bravo'][0]}, its session closed {out['bravo'][1]}")
                    s.confirm("shown, then gone with its session")
                with o.step(f"{n}: a view-only connection's 'banner': 'err view only'") as s:
                    v = nw._raw(r.host)
                    try:
                        v.send("banner REMOTE3 BANNER CHARLIE")
                        e = nw._until(v, lambda t: t.startswith("err "), 4)
                    finally:
                        v.close()
                    t5 = _banner_read(o, r, "banner view only")
                    out["view"] = (e, oa.ocr_has(t5, "CHARLIE"))
                    if not e or not e.startswith("err view only") or out["view"][1]:
                        raise Refused(f"{n}: a view-only banner: {out['view']}")
                    s.confirm(e)
            finally:
                if mine:
                    r.send(mine)
        return True, f"the bench banner set, cleared, gone with its session, refused to a viewer on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The screen streamed while dark; the screensaver waits for a page (screen-dark-panel-streams) ====

def t_screen_dark(o):
    """On each radio, Settings' Screen always off on (the Display page; put back as found, read back): the backlight
    dark (bl_power 1) and a remote connection's 'screen 1' still gets JPEG frames of the GUI (800x480); then the
    screensaver at 1 minute (put back after) with the bench's sessions connected all the while: in 80 s it never
    starts (the GUI's still parts kept in every dump)"""
    import orch_cable as oc
    import suite_cover_a as ca
    from suite_proto import jpeg_size
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            ip = _ip(r)
            d0 = ca.disp(ip)
            if d0.get("screen_off_always") is None:
                raise Refused(f"{n}: the Display page has no screen_off_always ({sorted(d0)[:6]})")
            with o.step(f"{n}: Screen always off: dark (bl_power 1), the remote still gets JPEG frames") as s:
                try:
                    if not d0.get("screen_off_always"):
                        ca.disp_set(ip, "screen_off_always", 1)
                    time.sleep(1.5)
                    dark = ca.light(r.host)
                    c = nw._raw(r.host)
                    try:
                        t0 = time.time()
                        c.send("screen 1")
                        time.sleep(3.0)
                        jp = [d for t, ln, d in _bin_since(c, t0) if len(d) > 12 and d[8:10] == b"\xff\xd8"]
                    finally:
                        c.close()
                finally:
                    not_back = ca.disp_back(ip, d0, ("screen_off_always",))
                size = jpeg_size(jp[-1][8:]) if jp else None
                out["dark"] = {"light": dark, "jpeg": len(jp), "size": size, "put_back": not not_back}
                if dark[1] != 1 or len(jp) < 3 or not_back:
                    raise Refused(f"{n}: Screen always off: {out['dark']}")
                s.confirm(str(out["dark"]))
        with o.step("the screensaver at 1 minute on both, the bench's sessions connected: never starts in 80 s") as s:
            def saver(n, r):
                with oc.disp_kept(r, {"screen_saver_min": 1, "screen_saver": 1}):
                    pre1 = ca.dump(None, r.host)
                    time.sleep(1.0)
                    pre2 = ca.dump(None, r.host)
                    if pre1 is None or pre2 is None:
                        raise Refused(f"{n}: its screen not dumped")
                    mask = ca.stable(pre1, pre2)
                    t0, worst = time.time(), 1.0
                    while time.time() - t0 < 80:
                        im = ca.dump(None, r.host)
                        if im is not None:
                            worst = min(worst, ca.kept(mask, pre1, im))
                        time.sleep(5.0)
                if worst < 0.6:
                    raise Refused(f"{n}: the screensaver came with a page open (still parts kept {worst:.0%})")
                return round(worst, 2)
            res["saver_kept"] = H.in_parallel(o, saver, wait=150)
            s.confirm(f"the still parts kept at worst {res['saver_kept']}")
        return True, f"the screen streamed while dark, the saver held off by a page, on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== TCI's greeting; questions take no control (tci-greeting, tci-queries-no-control) ====

GREET_ORDER = ("protocol:", "device:", "receive_only:", "trx_count:", "channels_count:", "vfo_limits:", "if_limits:",
               "modulations_list:", "audio_samplerate:", "audio_stream_sample_type:", "audio_stream_channels:",
               "audio_stream_samples:", "vfo:0,0,", "modulation:0,", "rx_filter_band:0,", "agc_mode:0,",
               "rit_enable:0,", "rit_offset:0,", "drive:0,", "trx:0,", "cw_macros_speed:", "cw_keyer_speed:", "start;",
               "ready;")


def _in_order(lines, prefixes):
    """The prefixes each found in lines in that order (other lines between allowed): the first missing or None"""
    i = 0
    for p in prefixes:
        while i < len(lines) and not lines[i].lower().startswith(p):
            i += 1
        if i == len(lines):
            return p
        i += 1
    return None


def t_tci_greeting(o):
    """On each radio, the bench's browser session in control: a TCI client from this computer is greeted
    'protocol:ExpertSDR3,1.9;', 'device:GoldCorpHF;', then receive_only, trx_count, channels_count, vfo_limits,
    if_limits, modulations_list (sam,wfm on the X6200 alone), the audio format, vfo (the state's frequency),
    modulation (the state's mode), the filter, agc, rit, drive, trx, the CW speeds, 'start;' and 'ready;' in that
    order; its questions 'vfo:0,0;', 'trx:0;', 'modulation:0;', 'rx_filter_band:0;', 'agc_mode:0;', 'rit_enable:0;',
    'rit_offset:0;', 'drive;' answered with the state, and control still the browser's (no 'ctl tci')"""
    res = {}
    try:
        oa.align(o, F_HOME, 2)
        for n, r in _both(o):
            out = res[n] = {}
            r.take_control()
            who0 = r.ctl_who
            t = None
            try:
                with o.step(f"{n}: the greeting, in its order") as s:
                    t, greet = H.tci_open(r.host)
                    st = dict(r.state)
                    miss = _in_order(greet, GREET_ORDER)
                    mods = next((g for g in greet if g.startswith("modulations_list:")), "")
                    vfo = next((g for g in greet if g.startswith("vfo:0,0,")), "")
                    mod = next((g for g in greet if g.startswith("modulation:0,")), "")
                    out["greeting"] = {"lines": len(greet), "first": greet[:2], "missing": miss, "mods": mods,
                                       "vfo": vfo, "mod": mod}
                    if greet[:2] != ["protocol:ExpertSDR3,1.9;", "device:GoldCorpHF;"] or miss:
                        raise Refused(f"{n}: the greeting {out['greeting']}")
                    if ("sam,wfm" in mods) != (n == H.B):
                        raise Refused(f"{n}: {mods!r} (sam,wfm on the X6200 alone)")
                    if vfo != f"vfo:0,0,{int(st.get('freq', 0))};" or mod != f"modulation:0,{TCI_MODE[int(st['mode'])]};":
                        raise Refused(f"{n}: the greeting's {vfo!r} {mod!r}, the state {st.get('freq')} mode "
                                      f"{st.get('mode')}")
                    s.confirm(f"{len(greet)} lines in order; {mods}")
                with o.step(f"{n}: the questions answered with the state, control still the browser's") as s:
                    t0 = time.time()
                    st = dict(r.state)
                    lo, hi = int(st["flo"]), int(st["fhi"])
                    want = {"vfo:0,0;": f"vfo:0,0,{int(st['freq'])};", "trx:0;": "trx:0,false;",
                            "modulation:0;": f"modulation:0,{TCI_MODE[int(st['mode'])]};",
                            "rx_filter_band:0;": f"rx_filter_band:0,{lo},{hi};",
                            "agc_mode:0;": f"agc_mode:0,{TCI_AGC[int(st['agc'])]};",
                            "rit_enable:0;": f"rit_enable:0,{'true' if int(st.get('rit', 0)) else 'false'};",
                            "rit_offset:0;": f"rit_offset:0,{int(st.get('rit', 0))};", "drive;": "drive:0,"}
                    got = {}
                    for q, w in want.items():
                        t.send(q)
                        name = q.split(":")[0].rstrip(";")
                        got[q] = H.tci_wait(t, name + ":", 3)
                    bad = {q: g for q, g in got.items() if not g or not (g == want[q] or (q == "drive;" and
                                                                                         g.startswith(want[q])))}
                    time.sleep(1.0)
                    took = _lines_since(r, t0, "ctl tci")
                    out["questions"] = {"bad": bad, "ctl_tci": took, "who": r.ctl_who, "mine": r.ctl_mine}
                    if bad or took or not r.ctl_mine or r.ctl_who != who0:
                        raise Refused(f"{n}: the questions: {out['questions']}")
                    s.confirm(f"{len(got)} answered; control {r.ctl_who}")
            finally:
                if t is not None:
                    t.close()
                r.take_control()
        return True, f"TCI's greeting and its questions on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== TCI over the radio's WiFi: real time, frames dropped rather than late (tci-wifi-throughput) ====

def t_tci_throughput(o):
    """On each radio in turn, from this computer over its WiFi: WSJT-X's format (48 kHz float32 stereo, 384 kB a
    second) for 60 s, every 5 s window after the first 95-105 % of real time (no lag growing), the PINGs answered and the
    connection kept; the Panel's (24 kHz int16 mono) for 20 s: 48 kB a second; a client that stops reading 8 s (its
    receive buffer 64 kB): the first second after it holds at most 2 s of audio (the rest dropped, not sent late) and
    the windows after are real time again"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: 48 kHz float32 stereo for 60 s: real time in every window, kept") as s:
                def good(st):
                    late = st["windows"][1:]
                    return st["closed"] is None and len(late) >= 8 and all(95 <= w <= 105 for w in late)
                st = _stream_judged(r.host, (48000, "float32", 2, 2048), 60, good)
                out["wsjtx"] = {k: st.get(k) for k in ("windows", "gap", "closed", "pings", "rate", "ch", "ping",
                                                       "wifi_first") if k in st}
                out["wsjtx"]["kB_s"] = round(st["bytes"] / max(1.0, st["secs"]) / 1000)
                if not good(st):
                    raise Refused(f"{n}: WSJT-X's format: {out['wsjtx']}")
                s.confirm(str(out["wsjtx"]))
            with o.step(f"{n}: 24 kHz int16 mono for 20 s: 48 kB a second") as s:
                st = _tci_stream(r.host, (24000, "int16", 1, 512), 20)
                bps = st["bytes"] / max(1.0, st["secs"])
                out["panel"] = {"B_s": round(bps), "windows": st["windows"], "closed": st["closed"]}
                if st["closed"] is not None or not 45000 <= bps <= 50000:
                    raise Refused(f"{n}: the Panel's format: {out['panel']}")
                s.confirm(str(out["panel"]))
            with o.step(f"{n}: a client that stops reading 8 s: at most 2 s of audio after it, real time again") as s:
                def good(st):
                    after = st["windows"][1:]
                    return st["closed"] is None and st.get("backlog_s") is not None and st["backlog_s"] <= 2.0 and \
                        after and all(95 <= w <= 105 for w in after)
                st = _stream_judged(r.host, (48000, "float32", 2, 2048), 26, good, pause_at=6.0, pause_s=8.0,
                                    rcvbuf=65536)
                out["slow"] = {"backlog_s": st.get("backlog_s"), "windows": st["windows"], "closed": st["closed"],
                               "ping": st.get("ping"), **({"wifi_first": st["wifi_first"]} if "wifi_first" in st else {})}
                if not good(st):
                    raise Refused(f"{n}: a slow client: {out['slow']} (frames queued for it, not dropped?)")
                s.confirm(str(out["slow"]))
        return True, f"TCI's audio over WiFi on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== A TCI dial change wakes the screen, but not Screen always off (tci-freq-wakes-screen) ====

DISP_KEYS = ("screen_off_always", "screen_off_min", "screen_saver", "screen_saver_min")


@contextlib.contextmanager
def _link_closed(o, n, why):
    """The bench's remote link to n closed (a planned silence: a viewer keeps the screensaver away and the screen
    lit), opened again after"""
    r = o.r[n]
    o.planned[n] = f"planned: {why}"
    r.r.close()
    try:
        time.sleep(2.0)
        yield
    finally:
        try:
            r.reconnect()
        finally:
            o.planned.pop(n, None)


def t_tci_wakes(o):
    """On each radio in turn, its Display settings as found put back after (read back), a TCI client from this computer
    connected, the bench's link closed meanwhile (planned) and no other viewer: (1) the screensaver at 1 minute: once
    a dump shows it, the client's vfo:0,0,F+1000; 1.5 s later the GUI's still parts are back; (2) the saver off, Screen
    off after 1 min: once the backlight is dark (bl_power 1), vfo F+2000: lit again (bl_power 0) within 2 s; (3) Screen
    always off: vfo F+3000 tunes the radio but the backlight stays dark 3 s. The other radio follows each dial"""
    import suite_cover_a as ca
    res = {}
    try:
        o.both({"freq": F_HOME, "mode": 2})
        for n, r in _both(o):
            out = res[n] = {}
            ip = _ip(r)
            other = o.r[_other(n)]
            d0 = ca.disp(ip)
            if any(d0.get(k) is None for k in DISP_KEYS):
                raise Refused(f"{n}: the Display page lacks {[k for k in DISP_KEYS if d0.get(k) is None]}")
            if d0.get("screen_off_always"):
                raise Refused(f"{n}: Screen always off as found: the screen cannot be woken")
            t = None
            try:
                with bench.apart({"freq": bench.STEPPED}, f"remote3-tci-wakes {n}: its dial moved by TCI, the other "
                                                          f"follows once the bench's link is back"):
                    t, _ = H.tci_open(r.host)
                    with o.step(f"{n}: the screensaver, then a TCI dial change: the GUI back within 1.5 s") as s:
                        ca.disp_set(ip, "screen_off_min", 0)
                        ca.disp_set(ip, "screen_saver_min", 1)
                        ca.disp_set(ip, "screen_saver", 1)
                        pre = ca.dump(None, r.host)
                        time.sleep(1.0)
                        pre2 = ca.dump(None, r.host)
                        if pre is None or pre2 is None:
                            raise Refused(f"{n}: its screen not dumped")
                        mask = ca.stable(pre, pre2)
                        im0 = im1 = None
                        with _link_closed(o, n, "the screensaver test (a viewer keeps it away)"):
                            peers = ca.remote_peers(r.host)
                            if peers:
                                raise Refused(f"{n}: {peers} other remote connections keep the saver away")
                            t1 = time.time()
                            while time.time() - t1 < 85 and im0 is None:
                                im = ca.dump(None, r.host)
                                if im is not None and ca.kept(mask, pre, im) < 0.35:
                                    im0 = im
                                else:
                                    time.sleep(2.0)
                            if im0 is None:
                                raise Refused(f"{n}: no screensaver in 85 s with no viewer")
                            t.send(f"vfo:0,0,{F_HOME + 1000};")
                            time.sleep(1.5)
                            im1 = ca.dump(None, r.host)
                        out["saver"] = round(ca.kept(mask, pre, im1), 2) if im1 is not None else None
                        bench.ensure(other, {"freq": int(r.state.get("freq", 0))})
                        if out["saver"] is None or out["saver"] < 0.8:
                            raise Refused(f"{n}: 1.5 s after the TCI dial change the GUI kept {out['saver']} of its "
                                          f"still parts")
                        s.confirm(f"back: {out['saver']}")
                    with o.step(f"{n}: Screen off after 1 min: dark, then a TCI dial change lights it within 2 s") as s:
                        ca.disp_set(ip, "screen_saver", 0)
                        ca.disp_set(ip, "screen_off_min", 1)
                        with _link_closed(o, n, "the screen-off test (a viewer's use keeps it lit)"):
                            t2 = time.time()
                            dark = None
                            while time.time() - t2 < 85:
                                if ca.light(r.host)[1] == 1:
                                    dark = round(time.time() - t2)
                                    break
                                time.sleep(2.0)
                            if dark is None:
                                raise Refused(f"{n}: not dark 85 s into Screen off after 1 min")
                            t.send(f"vfo:0,0,{F_HOME + 2000};")
                            t3, lit = time.time(), None
                            while time.time() - t3 < 3.0:
                                if ca.light(r.host)[1] == 0:
                                    lit = round(time.time() - t3, 1)
                                    break
                                time.sleep(0.3)
                        out["off_after"] = {"dark_s": dark, "lit_s": lit}
                        bench.ensure(other, {"freq": int(r.state.get("freq", 0))})
                        if lit is None or lit > 2.0:
                            raise Refused(f"{n}: dark after {dark} s; the TCI dial change lit it {lit}")
                        s.confirm(str(out["off_after"]))
                    with o.step(f"{n}: Screen always off: a TCI dial change tunes it, the screen stays dark") as s:
                        ca.disp_set(ip, "screen_off_min", d0.get("screen_off_min", 0))
                        ca.disp_set(ip, "screen_off_always", 1)
                        time.sleep(1.5)
                        t.send(f"vfo:0,0,{F_HOME + 3000};")
                        _wait(r, "the dial tuned by TCI", lambda st: int(st.get("freq", 0)) == F_HOME + 3000, 4)
                        reads = []
                        for _ in range(4):
                            reads.append(ca.light(r.host)[1])
                            time.sleep(0.8)
                        out["always_off"] = reads
                        bench.ensure(other, {"freq": int(r.state.get("freq", 0))})
                        if any(v != 1 for v in reads):
                            raise Refused(f"{n}: Screen always off woken by a TCI dial change (bl_power {reads})")
                        s.confirm(f"bl_power {reads}")
            finally:
                if t is not None:
                    t.close()
                not_back = ca.disp_back(ip, d0, DISP_KEYS)
                if not_back:
                    o.st.ev(f"{n}: Display settings NOT put back: {not_back}", "bad")
                r.take_control()
            o.both({"freq": F_HOME, "mode": 2})
        return True, f"a TCI dial change woke the saver and the dark screen, not Screen always off, on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== 'away' and Tailscale Funnel, simulated with its headers (funnel-away-key, -sessions-via, -pairing-refused,
#      -tci-audio-only's audio half) ====

FUNNEL = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "203.0.113.5"}     # RFC 5737's TEST-NET-3: no one's
SESS_F = "/mnt/remote_sessions.conf"
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")


def _lan_auth(r, tok):
    """A connection from home authenticated with tok: (it, its role line, its first error)"""
    c = nw._raw(r.host)
    c.send(f"auth {tok}")
    got = nw._texts(c, 1.5)
    role = next((x for x in reversed(got) if x.startswith("role ")), None)
    err = next((x for x in got if x.startswith("err ")), None)
    return c, role, err


def _drop_away(r, tok):
    """tok's session unpaired if it is still an away one (never the bench's own)"""
    if not tok or tok in (_tok(r, "rx"), _tok(r, "tx")):
        return
    try:
        c, role, _ = _lan_auth(r, tok)
    except (OSError, ConnectionError):
        return
    try:
        if role and not role.startswith("role view") and role.endswith("(away)"):
            c.send("unpair")
            nw._closed(c, 3.0)
    except OSError:
        pass
    finally:
        c.close()


def _away_rows(r, name):
    """The sessions file's lines of that name: [(address, funnel)] (no hashes)"""
    out = oa.ssh(r, f"awk -F'\\t' -v n='{name}' '$2 == n {{print $7 \" \" $8}}' {SESS_F} 2>/dev/null; true")
    return [tuple(ln.split()) for ln in out.strip().splitlines() if ln.strip()]


def _admin_sessions(r):
    """The admin's 'sessions' list (tokens.json's admin key), or None without one"""
    import orch_cov_w_catsdr as cs
    try:
        a = cs._admin(r)
    except Refused:
        return None
    try:
        return cs._sessions(a, "sessions")
    finally:
        a.close()


def _away(r, c=None):
    """'away' from the bench's session (or the connection c): its token (Refused without one)"""
    if c is None:
        a = _ask(r, "away", "away ", 4.0)
    else:
        c.send("away")
        a = nw._until(c, lambda t: t.startswith(("away ", "err ")), 4)
    tok = a.split()[1] if a and a.startswith("away ") and len(a.split()) == 2 else None
    if not tok or not TOKEN_RE.match(tok):
        raise Refused(f"{r.name}: 'away' answered {(a or '')[:40]!r}")
    return tok


@contextlib.contextmanager
def _away_kept(o, n):
    """The paired browsers' file kept in /mnt/bench_backups; after: every away session the test made unpaired, and the
    file put back by a restart (stop, write, start) only if an away line is still in it"""
    import orch_cov_p_web as pw
    r = o.r[n]
    oa.ssh(r, "set -- save\n" + pw.KEEP_MNT.format(f=SESS_F))
    made = []
    try:
        yield made
    finally:
        for tok in made:
            _drop_away(r, tok)
        left = oa.ssh(r, f"grep -c '(away)' {SESS_F} 2>/dev/null; true").strip()
        was = oa.ssh(r, f"grep -c '(away)' /mnt/bench_backups/orch_cov_p_web/{SESS_F.replace('/', '_')} 2>/dev/null; "
                        f"true").strip()
        if left and was and left != was:
            oa.gui_restart(o, n, "the away sessions' lines taken out (the paired browsers' file put back)",
                           "set -- back\n" + pw.KEEP_MNT.format(f=SESS_F))
        else:
            oa.ssh(r, f"rm -f /mnt/bench_backups/orch_cov_p_web/{SESS_F.replace('/', '_')}")


def t_funnel(o):
    """On each radio, through the bench's own session (an operator that may transmit) at home: 'away' -> 'away TOKEN',
    a session 'NAME (away)' with the same role and TX (its role line; the admin's list); that session's own 'away'
    refused ('has its away link already'); 'away' again -> a new key, the old one then view only ('err unknown
    session'); an unpaired connection's 'away' -> 'err pair this browser first'. Over Funnel (its header as tailscaled
    sends it, X-Forwarded-For 203.0.113.5): nothing before the key, then hello and the away session's role; its 'away'
    -> 'err an away link is made at home'; 'pair?' and 'pair CODE NAME' -> 'err pairing refused over the internet...';
    the admin's sessions (or the file) list it from 203.0.113.5 via Funnel. TCI over Funnel: nothing before
    'auth:KEY;', a wrong key closed, the away key greeted, a tune ignored (the dial kept), the Panel's audio flowing.
    Unpaired: its Panel and TCI closed, its key view only, its line gone from the file"""
    from remote_ws import Remote
    res = {}
    try:
        oa.align(o, F_HOME, 2)
        for n, r in _both(o):
            out = res[n] = {}
            home = r.role or ["?", "?", "?"]
            name = f"{home[2][:24]} (away)"
            want_role = f"role {home[0]} {home[1]} {name}"
            with _away_kept(o, n) as made:
                with o.step(f"{n}: 'away' at home: a key, the session '{name}' with the same rights; its own 'away' "
                            f"refused") as s:
                    tok1 = _away(r)
                    made.append(tok1)
                    c, role1, _ = _lan_auth(r, tok1)
                    try:
                        c.send("away")
                        again = nw._until(c, lambda t: t.startswith("err "), 3)
                    finally:
                        c.close()
                    lst = _admin_sessions(r)
                    listed = None if lst is None else [x for x in lst if x.get("name") == name]
                    out["first"] = {"role": role1, "again": again, "admin_list": listed}
                    if role1 != want_role or not (again or "").startswith("err this browser has its away link already"):
                        raise Refused(f"{n}: the away key: {out['first']} ({want_role!r} wanted)")
                    if listed is not None and (len(listed) != 1 or listed[0].get("role") != home[0] or
                                               str(listed[0].get("tx")) != home[1]):
                        raise Refused(f"{n}: the admin's sessions list the away session as {listed}")
                    s.confirm(f"{role1!r}; {again[:40]!r}")
                with o.step(f"{n}: 'away' again: a new key, the old one gone; an unpaired 'away' refused") as s:
                    tok2 = _away(r)
                    made.append(tok2)
                    c, role_old, err_old = _lan_auth(r, tok1)
                    c.close()
                    u = nw._raw(r.host)
                    try:
                        u.send("away")
                        unpaired = nw._until(u, lambda t: t.startswith("err "), 3)
                    finally:
                        u.close()
                    out["second"] = {"new": tok2 != tok1, "old_role": role_old, "old_err": err_old, "unpaired": unpaired}
                    if tok2 == tok1 or not (role_old or "").startswith("role view") or \
                            not (err_old or "").startswith("err unknown session") or \
                            not (unpaired or "").startswith("err pair this browser first"):
                        raise Refused(f"{n}: {out['second']}")
                    s.confirm(str(out["second"]))
                f = None
                try:
                    with o.step(f"{n}: over Funnel: nothing before the key, then hello and {name!r}; 'away' and pairing "
                                f"refused; listed from 203.0.113.5 via Funnel") as s:
                        f = Remote(r.host, 50002, timeout=6, headers=FUNNEL)
                        pre = nw._texts(f, 1.0)
                        f.send(f"auth {tok2}")
                        f.send("screen 0")
                        g = nw._texts(f, 1.5)
                        hello = any(x.startswith("hello ") for x in g)
                        frole = next((x for x in g if x.startswith("role ")), None)
                        f.send("away")
                        f_away = nw._until(f, lambda t: t.startswith("err "), 3)
                        f.send("pair?")
                        f_pairq = nw._until(f, lambda t: t.startswith(("err ", "pairing code")), 3)
                        f.send("pair 000000 Bench")
                        f_pair = nw._until(f, lambda t: t.startswith(("err ", "paired ")), 3)
                        lst = _admin_sessions(r)
                        via = None if lst is None else [(x.get("ip"), x.get("funnel")) for x in lst
                                                        if x.get("name") == name]
                        rows = _away_rows(r, name)
                        out["funnel"] = {"pre": len(pre), "hello": hello, "role": frole, "away": f_away,
                                         "pair?": f_pairq, "pair": f_pair, "admin_list": via, "file": rows}
                        refused = "err pairing refused over the internet: pair this browser at home, then Use away " \
                                  "from home"
                        if pre or not hello or frole != want_role:
                            raise Refused(f"{n}: over Funnel: {out['funnel']}")
                        if not (f_away or "").startswith("err an away link is made at home") or f_pairq != refused or \
                                f_pair != refused:
                            raise Refused(f"{n}: over Funnel: {out['funnel']}")
                        if (via is not None and via != [("203.0.113.5", 1)]) or rows != [("203.0.113.5", "1")]:
                            raise Refused(f"{n}: the away session's address and Funnel mark: list {via}, file {rows}")
                        s.confirm(f"hello, {frole!r}; refused; from 203.0.113.5 via Funnel")
                    t = bad = None
                    try:
                        with o.step(f"{n}: TCI over Funnel: nothing before the key, a wrong key closed; the away key: "
                                    f"greeted, a tune ignored, the Panel's audio") as s:
                            bad = Remote(r.host, 50001, timeout=6, headers=FUNNEL)
                            bad.send(f"auth:{secrets.token_hex(16)};")
                            bad_closed = nw._closed(bad, 5)
                            t = Remote(r.host, 50001, timeout=6, headers=FUNNEL)
                            tpre = nw._texts(t, 1.5)
                            t.send(f"auth:{tok2};")
                            greeted = "ready;" in nw._texts(t, 2.0)
                            f0 = int(r.state.get("freq", 0))
                            t.send("vfo:0,0,7100000;")
                            echo = [x for x in nw._texts(t, 1.5) if x.startswith("vfo:0,0,7100000")]
                            f1 = int(r.state.get("freq", 0))
                            b0 = t.binary
                            t.send(PAGE_AUDIO)
                            time.sleep(2.5)
                            frames = t.binary - b0
                            t.send("audio_stop:0;")
                            out["tci"] = {"pre": len(tpre), "bad_closed": bad_closed, "greeted": greeted,
                                          "tune_answered": bool(echo), "dial": (f0, f1), "audio_frames": frames}
                            if tpre or not bad_closed or not greeted or echo or f0 != f1 or frames < 60:
                                raise Refused(f"{n}: TCI over Funnel: {out['tci']}")
                            s.confirm(str(out["tci"]))
                        with o.step(f"{n}: the away session unpaired: its Panel and TCI closed, its key view only, its "
                                    f"line gone") as s:
                            f.send("unpair")
                            f_closed = nw._closed(f, 4)
                            t_closed = nw._closed(t, 7)
                            c, role_gone, _ = _lan_auth(r, tok2)
                            c.close()
                            rows_after = _away_rows(r, name)
                            out["unpaired"] = {"panel_closed": f_closed, "tci_closed": t_closed, "role": role_gone,
                                               "file": rows_after}
                            if not f_closed or not t_closed or not (role_gone or "").startswith("role view") or rows_after:
                                raise Refused(f"{n}: unpaired: {out['unpaired']}")
                            s.confirm(str(out["unpaired"]))
                    finally:
                        for x in (t, bad):
                            if x is not None:
                                x.close()
                finally:
                    if f is not None:
                        f.close()
        return True, f"the away key and Funnel's guards on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Wavelog: API v2 tokens refused (wavelog-v2-token-refused) ====

WL_CONF = "/mnt/field/wavelog.conf"


def t_wl_v2(o):
    """On each radio (Wavelog's files kept, put back byte for byte): a Wavelog API v2 token (wl2_...) given to Test
    connection, Load station profiles and Save is refused 400 by each with the page's message (v2 tokens can't be used
    yet); wavelog.conf unchanged (or still not there)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, *nw.WL_KEEP):
                with o.step(f"{n}: a wl2_ token at Test connection, Load and Save: 400 with the v2 message each, the "
                            f"file unchanged") as s:
                    before = oa.ssh(r, f"md5sum {WL_CONF} 2>/dev/null || echo none").split()[0]
                    form = {"url": "http://192.0.2.1", "key": "wl2_" + secrets.token_hex(12), "verify_tls": True}
                    got = {}
                    for what, path, body in (("Test connection", "/api/wavelog/test", form),
                                             ("Load", "/api/wavelog/stations", form),
                                             ("Save", "/api/wavelog", dict(form, enabled=False, station_id=""))):
                        st, ans = nw._web(r, path, "POST", body, timeout=40)
                        got[what] = (st, nw._msg(ans)[:90])
                    after = oa.ssh(r, f"md5sum {WL_CONF} 2>/dev/null || echo none").split()[0]
                    out.update(answers=got, unchanged=before == after)
                    bad = {k: v for k, v in got.items() if v[0] != 400 or "v2" not in v[1].lower()}
                    if bad or before != after:
                        raise Refused(f"{n}: the v2 token: {got}, the file {'unchanged' if before == after else 'CHANGED'}")
                    s.confirm(str(got))
        return True, f"Wavelog API v2 tokens refused at Test, Load and Save on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Wavelog's live link: the radio shown, the tune's guards (wavelog-live-show-radio, wavelog-cat-guard) ====

OTHER_HOST = "q9tst-evil.example.net"           # a name the radio does not have (RFC 2606)
OTHER_ORIGIN = "http://q9tst-evil.example.net"


def _cat_get(r, token, f, mode, origin=None, host=None, method="GET", extra=None):
    """<the radio>/cat/TOKEN/F/MODE as Wavelog's page fetches it (Origin, the radio's own name as Host unless host):
    (status, text, headers lower-cased)"""
    from http import client as http_client
    conn = http_client.HTTPConnection(_ip(r), 80, timeout=12)
    hd = {"Host": host or r.host}
    if origin:
        hd["Origin"] = origin
    hd.update(extra or {})
    try:
        conn.request(method, f"/cat/{urllib.parse.quote(token)}/{f}/{mode}", headers=hd)
        resp = conn.getresponse()
        return resp.status, resp.read(2000).decode(errors="replace").strip(), {k.lower(): v for k, v in
                                                                                resp.getheaders()}
    except (OSError, http_client.HTTPException) as e:
        return None, type(e).__name__, {}
    finally:
        conn.close()


def _live(r, **body):
    want = {"live": True, "cat": True, "radio_name": "", "cat_url": "", "cat_origin": ""}
    want.update(body)
    st, ans = nw._web(r, "/api/wavelog/live", "POST", want)
    if st != 200:
        raise Refused(f"{r.name}: the live link's settings {_short(body, 80)}: {st} {nw._msg(ans)}")
    return ans


def _token_of(body):
    url = str(body.get("cat_url", ""))
    m = re.search(r"/cat/([A-Za-z0-9_-]{16,64})$", url)
    if not m:
        raise Refused(f"no cat_url with a token in the post ({url[:50]!r})")
    return m.group(1)


def _token_maybe(body):
    m = re.search(r"/cat/([A-Za-z0-9_-]{16,64})$", str(body.get("cat_url", "")))
    return m.group(1) if m else None


def _post_after(mock, n, t0, pred=None, secs=15):
    """The first post of radio n's model (or of any name with pred) to the stand-in since t0 that pred takes"""
    end = time.time() + secs
    while time.time() < end:
        with mock.lock:
            got = [(t, b) for t, _, b in mock.posts if t >= t0]
        for t, b in got:
            if pred(b) if pred else str(b.get("radio", "")) == n.upper():
                return b
        time.sleep(0.3)
    raise Refused(f"{n}: no such post to the stand-in within {secs} s")


def t_wl_show(o):
    """Each radio's live link posting to a stand-in Wavelog on this computer (its Wavelog files kept, put back byte for
    byte), both on 14.074 USB-D: the post to api/radio carries the radio's model as its name, the dial in Hz, the quick
    log's mode (FT8 there), its power in W, the key and cat_url <its address>/cat/<secret>; Radio name 'Q9TST RIG' ->
    posted so, '' -> the model again; split with VFO B elsewhere: frequency is where it transmits, frequency_rx where
    it receives; PWR 8 W (put back): posted 8 (or the radio's own most), with PSK31 open at most 7. The tune's guards:
    the right Origin and Host tune (the dial moved: the operator's own claim, said); another Origin, none, another
    Host name -> 403 and the dial kept; 2 GHz -> 400; Chrome's Private Network preflight answered with
    Allow-Private-Network for Wavelog's origin alone (403 for another); New address -> a new secret, the old 404 at
    once; Tune off and on -> another, the old 404; Clear -> live and tune off, the secret 404"""
    import orch_cov_p_web as pw
    res = {}
    mock = None
    o.own_local += 1                        # the tunes are the operator's own claim (wavelog_cat.c): not theirs
    try:
        mock = pw._LiveWavelog(o.r[H.A])
        origin = mock.url.rstrip("/")
        for n, r in _both(o):
            out = res[n] = {}
            pw._reach(r, mock.url)
            with oa.file_kept(r, *nw.WL_KEEP):
                with o.step(f"{n}: the live link on at 14.074 USB-D: the post's name, Hz, mode, power, key, cat_url") as s:
                    o.both({"freq": F_FT8, "mode": MODE["USB-D"], "split": 0})
                    t0 = time.time()
                    pw._live_setup(r, mock, cat=True)
                    b = _post_after(mock, n, t0, lambda b: b.get("radio") == n.upper() and
                                    int(b.get("frequency") or 0) == F_FT8)
                    tok = _token_of(b)
                    out["post"] = {k: b.get(k) for k in ("radio", "frequency", "mode", "power")}
                    out["post"]["key"] = b.get("key") == mock.key
                    if b.get("radio") != n.upper() or b.get("mode") != "FT8" or "frequency_rx" in b or \
                            abs(float(b.get("power") or -1) - r.pwr()) > 0.05 or not out["post"]["key"]:
                        raise Refused(f"{n}: the post {out['post']} (the model, {F_FT8}, FT8, {r.pwr()} W wanted)")
                    s.confirm(str(out["post"]))
                with o.step(f"{n}: Radio name 'Q9TST RIG': posted so; '' : the model again") as s:
                    t1 = time.time()
                    _live(r, radio_name="Q9TST RIG")
                    b1 = _post_after(mock, n, t1, lambda b: b.get("radio") == "Q9TST RIG")
                    t2 = time.time()
                    _live(r, radio_name="")
                    _post_after(mock, n, t2)
                    out["name"] = b1.get("radio")
                    s.confirm("Q9TST RIG, then the model")
                with o.step(f"{n}: split, VFO B elsewhere: frequency where it transmits, frequency_rx where it "
                            f"receives") as s:
                    moved_b = False
                    try:
                        o.both({"split": 1})
                        if int(r.state.get("txf", 0)) == int(r.state.get("freq", 0)):
                            o.both({"vfo": 1, "freq": F_FT8 + 5000})
                            o.both({"vfo": 0, "freq": F_FT8})
                            moved_b = True
                        txf, rxf = int(r.state.get("txf", 0)), int(r.state.get("freq", 0))
                        t3 = time.time()
                        b3 = _post_after(mock, n, t3, lambda b: int(b.get("frequency") or 0) == txf and
                                         b.get("radio") == n.upper(), 20)
                        out["split"] = {"frequency": b3.get("frequency"), "frequency_rx": b3.get("frequency_rx"),
                                        "txf": txf, "rxf": rxf}
                        if txf == rxf or b3.get("frequency_rx") != rxf:
                            raise Refused(f"{n}: in split: {out['split']}")
                    finally:
                        o.both({"split": 0})
                        if moved_b:                 # VFO B as found: it was on VFO A's dial, 14.074
                            o.both({"vfo": 1, "freq": F_FT8})
                            o.both({"vfo": 0, "freq": F_FT8})
                    s.confirm(str(out["split"]))
                with o.step(f"{n}: PWR 8 W (TX locked, nothing keyed; put back): posted 8 or its most; with PSK31 open "
                            f"at most 7") as s:
                    try:
                        o.changing += 1
                        try:
                            # 8 W only with the owner's word (owner_ok_pwr_8w): nothing keys here, but nothing holds
                            # the radios receive only with PSK31 open either; without it the bench's 0.1 W stays and the
                            # 7 W cap is said not shown
                            if os.path.exists(os.path.join(bench.STATE, "owner_ok_pwr_8w")):
                                for x in o.r.values():
                                    x.send("set pwr 80")   # 8 W asked: a radio on its battery takes its own most
                            time.sleep(1.5)
                        finally:
                            o.changing -= 1
                        p_set = r.pwr()
                        t4 = time.time()
                        b4 = _post_after(mock, n, t4, lambda b: b.get("radio") == n.upper() and
                                         abs(float(b.get("power") or -1) - p_set) < 0.05, 20)
                        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                         "remote3-wl-show: each radio's PSK app on its own memory's dial"):
                            oa.open_both(o, APP_PSK, "PSK", same=False)
                            t5 = time.time()
                            b5 = _post_after(mock, n, t5, lambda b: b.get("radio") == n.upper() and
                                             float(b.get("power") or 99) <= 7.0 and str(b.get("mode")) in
                                             ("PSK31", "PSK63"), 20)
                            oa.close_both(o)
                        out["power"] = {"set": p_set, "posted": b4.get("power"), "with_app": b5.get("power"),
                                        "mode": b5.get("mode")}
                        if p_set > 7.0 and abs(float(b5.get("power")) - 7.0) > 0.05:
                            raise Refused(f"{n}: PWR {p_set} W with PSK31 open posted {b5.get('power')} (7 wanted)")
                    finally:
                        o.both({"pwr": H.W})
                    if p_set <= 7.0:
                        out["power"]["note"] = f"PWR {p_set} W at most here (its supply): the 7 W cap not shown"
                    s.confirm(str(out["power"]))
                with o.step(f"{n}: the tune with Wavelog's Origin and the radio's name tunes it; another Origin, none, "
                            f"another name 403; 2 GHz 400; the preflight for Wavelog's origin alone") as s:
                    oa.align(o, F_HOME, 2)
                    with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                     f"remote3-wl-show {n}: tuned by the stand-in Wavelog's page, the other follows"):
                        ok = _cat_get(r, tok, "14205000", "USB", origin)
                        _wait(r, "tuned by Wavelog", lambda st: int(st.get("freq", 0)) == 14205000, 4)
                        f_now = int(r.state.get("freq", 0))
                        guard = {"another Origin": _cat_get(r, tok, "14210000", "USB", OTHER_ORIGIN)[0],
                                 "no Origin": _cat_get(r, tok, "14210000", "USB", None)[0],
                                 "another name": _cat_get(r, tok, "14210000", "USB", origin, host=OTHER_HOST)[0],
                                 "2 GHz": _cat_get(r, tok, "2000000000", "USB", origin)[0]}
                        time.sleep(0.8)
                        held = int(r.state.get("freq", 0)) == f_now
                        pre_ok = _cat_get(r, tok, "14210000", "USB", origin, method="OPTIONS",
                                          extra={"Access-Control-Request-Method": "GET",
                                                 "Access-Control-Request-Private-Network": "true"})
                        pre_bad = _cat_get(r, tok, "14210000", "USB", OTHER_ORIGIN, method="OPTIONS",
                                           extra={"Access-Control-Request-Method": "GET",
                                                  "Access-Control-Request-Private-Network": "true"})
                        r.take_control()
                        oa.align(o, f_now, 2)
                    out["guard"] = {"tuned": ok[:2], "refused": guard, "held": held, "preflight": (
                        pre_ok[0], pre_ok[2].get("access-control-allow-private-network"), pre_bad[0],
                        pre_bad[2].get("access-control-allow-private-network"))}
                    if ok[0] != 200 or guard != {"another Origin": 403, "no Origin": 403, "another name": 403,
                                                 "2 GHz": 400} or not held:
                        raise Refused(f"{n}: the tune's guards: {out['guard']}")
                    if pre_ok[0] != 204 or pre_ok[2].get("access-control-allow-private-network") != "true" or \
                            pre_bad[0] != 403 or "access-control-allow-private-network" in pre_bad[2]:
                        raise Refused(f"{n}: the Private Network preflight: {out['guard']['preflight']}")
                    s.confirm(str(out["guard"]))
                with o.step(f"{n}: New address: a new secret, the old 404; Tune off and on: another; Clear: both off, "
                            f"the secret 404") as s:
                    t6 = time.time()
                    _live(r, new_token=True)
                    b6 = _post_after(mock, n, t6, lambda b: b.get("radio") == n.upper() and
                                     _token_maybe(b) not in (None, tok))
                    tok2 = _token_of(b6)
                    old1 = _cat_get(r, tok, "14205000", "USB", origin)[0]
                    _live(r, cat=False)
                    off_dead = _cat_get(r, tok2, "14205000", "USB", origin)[0]
                    t7 = time.time()
                    _live(r, cat=True)
                    b7 = _post_after(mock, n, t7, lambda b: b.get("radio") == n.upper() and
                                     _token_maybe(b) not in (None, tok, tok2))
                    tok3 = _token_of(b7)
                    old2 = _cat_get(r, tok2, "14205000", "USB", origin)[0]
                    st, ans = nw._web(r, "/api/wavelog", "POST", {"remove": True})
                    after = _cat_get(r, tok3, "14205000", "USB", origin)[0]
                    g = nw._web(r, "/api/wavelog")[1]
                    lv = (g.get("live") or {}) if isinstance(g, dict) else {}
                    out["secrets"] = {"new": tok2 != tok, "old_after_new": old1, "while_off": off_dead,
                                      "again": tok3 not in (tok, tok2), "old_after_on": old2, "clear": st,
                                      "after_clear": after, "live": (lv.get("on"), lv.get("cat"))}
                    if not out["secrets"]["new"] or old1 != 404 or off_dead != 404 or not out["secrets"]["again"] or \
                            old2 != 404 or st != 200 or after != 404 or lv.get("on") or lv.get("cat"):
                        raise Refused(f"{n}: the secrets: {out['secrets']}")
                    s.confirm(str(out["secrets"]))
        return True, f"the radio shown in Wavelog and the tune's guards on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        o.own_local -= 1
        if mock:
            mock.close()
        for r in o.r.values():
            try:
                r.take_control()
            except (Refused, OSError):
                pass
        try:
            o.both({"pwr": H.W, "split": 0})
        except Refused as e:
            o.st.ev(f"PWR and split not put back alike: {e}", "bad")
        oa.home_both(o)


# ==== Wavelog's queue: the next start, five minutes, Send now, the next QSO, no mode, deleted (wavelog-offline-queue) ====

def _wl_point(r, url):
    """wavelog.conf's URL alone changed (no Save: nothing sent by it)"""
    oa.ssh(r, f"sed -i 's#^url=.*#url={url}#' {WL_CONF}")


def _sent(mock, call):
    return call in mock.calls()


def t_wl_queue(o):
    """Both radios' upload pointed at a stand-in Wavelog on this computer each (their files kept, put back; the test
    QSOs out of the logs after), both on 14.200 USB: the URL a closed port: a QSO (Q3TST) 'no connection, 1 QSO
    waiting', in wavelog.queue; the URL right again in the file alone: it goes by itself about 5 minutes after the try
    that failed; another (Q4TST) waiting, the URL right, the GUI restarted (planned): it goes about a minute after the
    start; another (Q5TST) waiting: Send now sends it; another (Q6TST) waiting: it goes with the next QSO (Q7TST, '2
    QSOs uploaded'); in USB-D on 14.100 with no app (Q8TST) logged without a mode: Send now leaves it waiting, not sent;
    the Logs page gives it RTTY: Send now sends it as RTTY; one (Q0TST) deleted on the Logs page while waiting never
    goes"""
    res = {n: {} for n in o.r}
    mocks = {}
    try:
        oa.close_both(o)
        oa.align(o, F_HOME, 2)
        with contextlib.ExitStack() as keep:
            for n, r in _both(o):
                own = nw._own_call(r)
                mocks[n] = nw._Wavelog(r, profiles=[(7, own)])
                keep.callback(mocks[n].close)
                keep.enter_context(nw._wl_bench(o, r, mocks[n], "7"))
            closed = {n: f"http://{mocks[n].ip}:{nw._closed_port()}" for n in o.r}
            with o.step("unreachable: a QSO waits ('no connection, 1 QSO waiting', in the queue)") as s:
                t_fail = {}
                for n, r in o.r.items():
                    nw._wl_save(r, mocks[n], "7", url=closed[n])
                time.sleep(2.0)
                for n, r in o.r.items():
                    t0 = nw._log_qso(r, "Q3TST|59|57|Queue")
                    said = oa.wait_msg(r, t0, r"no connection, 1 QSO waiting", 30)
                    t_fail[n] = time.time()
                    res[n]["offline"] = {"said": said[:60], "queue": nw._wl_queue(r)}
                    if res[n]["offline"]["queue"] != 1:
                        raise Refused(f"{n}: unreachable: {res[n]['offline']}")
                    _wl_point(r, mocks[n].url)
                s.confirm(str({n: res[n]["offline"] for n in o.r}))
            with o.step("the URL right in the file alone: each goes by itself 5 minutes after the try that failed") as s:
                for n, r in o.r.items():
                    nw._until_true(f"{n}: Q3TST sent by the 5-minute retry", lambda n=n: _sent(mocks[n], "Q3TST"),
                                   max(1.0, t_fail[n] + 330 - time.time()), 2.0)
                    at = next(t for t, _, rec in mocks[n].created if rec.get("CALL") == "Q3TST")
                    res[n]["retry_s"] = round(at - t_fail[n])
                    if not 280 <= res[n]["retry_s"] <= 330:
                        raise Refused(f"{n}: Q3TST went {res[n]['retry_s']} s after the failed try (300 wanted)")
                s.confirm(str({n: res[n]["retry_s"] for n in o.r}))
            with o.step("another waiting, the URL right, the GUI restarted: it goes about a minute after the start") as s:
                for n, r in o.r.items():
                    _wl_point(r, closed[n])
                    t0 = nw._log_qso(r, "Q4TST|59|57|Start")
                    oa.wait_msg(r, t0, r"no connection, 1 QSO waiting", 30)
                    _wl_point(r, mocks[n].url)
                    oa.gui_restart(o, n, "Wavelog's queue sent a minute after the start")
                    t_up = time.time() - 8          # gui_restart waits 8 s after the start
                    nw._until_true(f"{n}: Q4TST sent after the start", lambda n=n: _sent(mocks[n], "Q4TST"), 110, 2.0)
                    at = next(t for t, _, rec in mocks[n].created if rec.get("CALL") == "Q4TST")
                    res[n]["start_s"] = round(at - t_up)
                    if not 45 <= res[n]["start_s"] <= 100:
                        raise Refused(f"{n}: Q4TST went {res[n]['start_s']} s after the GUI started (about 60 wanted)")
                s.confirm(str({n: res[n]["start_s"] for n in o.r}))
            with o.step("another waiting: Send now sends it; another: it goes with the next QSO ('2 QSOs uploaded')") as s:
                for n, r in o.r.items():
                    _wl_point(r, closed[n])
                    t0 = nw._log_qso(r, "Q5TST|59|57|Now")
                    oa.wait_msg(r, t0, r"no connection, 1 QSO waiting", 30)
                    _wl_point(r, mocks[n].url)
                    line = nw._wl_sync(r)
                    sent_now = _sent(mocks[n], "Q5TST")
                    _wl_point(r, closed[n])
                    t1 = nw._log_qso(r, "Q6TST|59|57|Next")
                    oa.wait_msg(r, t1, r"no connection, 1 QSO waiting", 30)
                    _wl_point(r, mocks[n].url)
                    t2 = nw._log_qso(r, "Q7TST|59|57|Next")
                    said = oa.wait_msg(r, t2, r"Wavelog: 2 QSOs uploaded", 30)
                    res[n]["send_now"] = {"line": line[:60], "sent": sent_now, "next": said[:50],
                                          "queue": nw._wl_queue(r)}
                    if not sent_now or not {"Q6TST", "Q7TST"} <= set(mocks[n].calls()) or res[n]["send_now"]["queue"]:
                        raise Refused(f"{n}: {res[n]['send_now']}")
                s.confirm(str({n: res[n]["send_now"] for n in o.r}))
            with o.step("USB-D on 14.100, no app: logged without a mode, it waits through Send now; given RTTY on the "
                        "Logs page: sent as RTTY") as s:
                oa.align(o, 14100000, MODE["USB-D"])
                for n, r in o.r.items():
                    t0 = nw._log_qso(r, "Q8TST|59|57|Nomode")
                    oa.wait_msg(r, t0, r"without a mode", 12)
                    line = nw._wl_sync(r)
                    early = "Q8TST" in mocks[n].calls(posts=True)
                    q = nw._logs_item(r, "Q8TST")
                    if not q:
                        raise Refused(f"{n}: Q8TST not on the Logs page")
                    st, ans = nw._web(r, f"/api/logs/{q[-1]['file']}/{q[-1]['n']}?id={q[-1]['id']}", "PUT",
                                      {"mode": "RTTY"})
                    line2 = nw._wl_sync(r)
                    rec = next((rec for _, _, rec in mocks[n].created if rec.get("CALL") == "Q8TST"), {})
                    res[n]["no_mode"] = {"first": line[:60], "posted_early": early, "edit": st, "then": line2[:50],
                                         "mode": rec.get("MODE")}
                    if early or st != 200 or rec.get("MODE") != "RTTY":
                        raise Refused(f"{n}: a QSO without a mode: {res[n]['no_mode']}")
                oa.align(o, F_HOME, 2)
                s.confirm(str({n: res[n]["no_mode"] for n in o.r}))
            with o.step("a QSO deleted on the Logs page while it waits never goes") as s:
                for n, r in o.r.items():
                    _wl_point(r, closed[n])
                    t0 = nw._log_qso(r, "Q0TST|59|57|Gone")
                    oa.wait_msg(r, t0, r"no connection, 1 QSO waiting", 30)
                    q = nw._logs_item(r, "Q0TST")
                    if not q:
                        raise Refused(f"{n}: Q0TST not on the Logs page")
                    st, _ = nw._web(r, "/api/logs/delete", "POST", {"qsos": [{"file": q[-1]["file"], "n": q[-1]["n"],
                                                                              "id": q[-1]["id"]}]})
                    _wl_point(r, mocks[n].url)
                    nw._wl_sync(r)
                    res[n]["deleted"] = {"delete": st, "sent": "Q0TST" in mocks[n].calls(posts=True),
                                         "queue": nw._wl_queue(r)}
                    if st != 200 or res[n]["deleted"]["sent"] or res[n]["deleted"]["queue"]:
                        raise Refused(f"{n}: a deleted QSO: {res[n]['deleted']}")
                s.confirm(str({n: res[n]["deleted"] for n in o.r}))
        return True, f"Wavelog's queue by every way it goes on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== On the air: the Panel's Mic and PTT (panel-mic-ptt) ====

# What a page's WebSockets receive as text, the last 400 (window.__got: [ms, url, text]): panel-mic's evidence when
# the radio does not key (12-06: neither radio keyed for the page's Mic and its own error said nothing of why)
GOT_JS = r"""
(() => {
  if (window.__got) return;
  window.__got = [];
  const W = window.WebSocket;
  function P(url, prot) {
    const ws = prot === undefined ? new W(url) : new W(url, prot);
    ws.addEventListener("message", e => {
      if (typeof e.data !== "string") return;
      window.__got.push([Date.now(), String(url), e.data.slice(0, 200)]);
      if (window.__got.length > 400) window.__got.splice(0, 100);
    });
    return ws;
  }
  P.prototype = W.prototype; P.CONNECTING = 0; P.OPEN = 1; P.CLOSING = 2; P.CLOSED = 3;
  window.WebSocket = P;
})();
"""


def _page_why(o, r, page, since):
    """Why r did not key for the page: its PTT button and status line, what its links sent and got since the page's
    ms clock read since (the TCI link's all, the remote link's err/ctl/tx/role), r's last errors and TCI log lines"""
    out = {}
    try:
        out["ptt"] = nw._text(page, "#pttbtn")
        out["status"] = nw._text(page, "#st")
        out["sent"] = [(round((at - since) / 1000, 2), t[:80]) for at, _, t in
                       page.evaluate("window.__sent ? window.__sent.slice() : []") if at >= since][:20]
        got = page.evaluate("window.__got ? window.__got.slice() : []")
        out["got"] = [(round((at - since) / 1000, 2), t[:100]) for at, u, t in got if at >= since and
                      not t.startswith("rx_smeter") and   # ten a second: they hid the rest (12-06)
                      (u.endswith("tci") or ":50001" in u or re.match(r"(err|ctl|tx|role) ", t))][:30]
    except Exception as e:  # noqa: BLE001  (the page gone)
        out["page"] = f"{type(e).__name__}: {e}"
    out["errs"] = list(r.errs[-3:])
    try:
        out["log"] = str(oa.ssh(r, "grep -E 'tci|ctl|control|ptt' /tmp/x6100_log.txt | tail -8")).splitlines()[-8:]
    except Exception as e:  # noqa: BLE001  (evidence only)
        out["log"] = f"{type(e).__name__}: {e}"
    return out


def t_panel_mic(o, s, l):
    """s's Panel over https in headless Chromium with a fake microphone (a WAV of a 1 kHz tone), the bench's TX session
    in control, s on its classic screen at 0.1 W into the cable, l listening (both 14.200 USB, its TCI audio recorded),
    the Watch on both: Mic on (its chip ready), PTT held 4 s: s keyed through TCI with the page's key ('trx:0,true,tci'
    sent, no 'key PTT'), l hears the tone 15 dB over the quiet before; Mic off, PTT held 3 s: s keyed by the remote's
    'key PTT 1 N' (its own microphone), no TCI start"""
    import orch_cable as oc
    from tones import TciRx
    S, L = o.r[s], o.r[l]
    res = {}
    rx = None
    try:
        wav = os.path.join(oc.run_dir(o), f"remote3_mic_{s}.wav")
        nw._wav(wav, [("tone", 40.0)])
        oc.ensure_alike(o, oc.F_USB, 2, agc=2)
        oc.classic(S)
        bench.ensure(S, {"pwr": H.W})
        rx = TciRx(L.host)
        with oc.session(o, f"remote3-panel-mic {s}", [s], oc.F_USB) as watch:
            oc.role(o, s)
            with nw._page(S, "/panel", kind="tx", https=True, wav=wav, extra_js=(GOT_JS,)) as (page, ctx):
                nw._in_control(page)
                btn = page.locator("#pttbtn")

                def hold(secs):
                    ms = nw._now(page)
                    # the button found as it is pressed: the Mic's status line ("Microphone ready: ...") wraps the
                    # bar above and moves the panel down, and a press at the place measured before it hit nothing
                    # (12-06: no 'trx' sent, the page's status still the Mic's, both radios). hover() waits until
                    # the button is where it is drawn and is what a press there reaches
                    btn.scroll_into_view_if_needed()
                    btn.hover(timeout=5000)
                    page.mouse.down()
                    try:
                        try:
                            S.wait("on the air", lambda: S.tx or watch.why, 6)
                        except Refused as e:
                            res["why"] = _page_why(o, S, page, ms)
                            raise Refused(f"{e}; {res['why']}") from None
                        t_on = time.time()
                        end = t_on + secs
                        while time.time() < end and not watch.why:
                            time.sleep(0.1)
                        return t_on, time.time()
                    finally:
                        page.mouse.up()
                        S.wait("off the air", lambda: not S.tx, 5)
                with o.step(f"{s}: Mic on, PTT held 4 s: keyed through TCI with the page's key; {l} hears the tone") as st:
                    page.click("#mic")
                    nw._wait_page(page, "the Mic chip ready", nw._chip_js("Mic", "ok"), 20)
                    q0 = time.time()
                    time.sleep(2.0)
                    q1 = time.time()
                    ms0 = nw._now(page)
                    t_on, t_off = hold(4.0)
                    if watch.why:
                        raise Refused(watch.why)
                    sent = nw._sent(page, ms0)
                    quiet = _tone_db(rx.audio(q0, q1)[0], 1000)
                    heard = _tone_db(rx.audio(t_on + 1.0, t_off - 0.2)[0], 1000)
                    res["mic"] = {"tci_start": [x for x in sent if x.startswith("trx:0,true")][:2],
                                  "ptt": [x for x in sent if x.startswith("key PTT 1")][:2], "quiet_db": quiet,
                                  "heard_db": heard, "secs": round(t_off - t_on, 1)}
                    if not res["mic"]["tci_start"] or res["mic"]["ptt"]:
                        raise Refused(f"{s}: Mic on, the page sent {res['mic']} (a TCI start, no 'key PTT' wanted)")
                    if quiet is None or heard is None or heard - quiet < 15:
                        raise Refused(f"{l} did not hear the browser's tone: {quiet} -> {heard} dBFS")
                    st.confirm(str(res["mic"]))
                with o.step(f"{s}: Mic off, PTT held 3 s: its own microphone by 'key PTT 1 N', no TCI start") as st:
                    page.click("#mic")
                    time.sleep(1.0)
                    pressed = page.get_attribute("#mic", "aria-pressed")
                    ms1 = nw._now(page)
                    t_on, t_off = hold(3.0)
                    if watch.why:
                        raise Refused(watch.why)
                    sent = nw._sent(page, ms1)
                    res["own_mic"] = {"mic": pressed, "ptt": [x for x in sent if x.startswith("key PTT 1")][:2],
                                      "tci_start": [x for x in sent if x.startswith("trx:0,true")][:2],
                                      "secs": round(t_off - t_on, 1)}
                    if pressed != "false" or not res["own_mic"]["ptt"] or res["own_mic"]["tci_start"]:
                        raise Refused(f"{s}: Mic off: {res['own_mic']}")
                    st.confirm(str(res["own_mic"]))
        return True, f"the Panel's Mic over TCI and its PTT on the radio's own mic, {s} to {l}: {res}", res
    except CATCH as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001  (playwright's own errors)
        return False, f"{type(e).__name__}: {e}", res
    finally:
        if rx is not None:
            rx.close()
        try:
            S.take_control()
        except (Refused, OSError):
            pass
        oa.home_both(o)


# ==== TUNE for an external tuner from the page, and the TX meters (panel-ext-tune, panel-tx-meters) ====

TUNE_W = 0.5        # the X6100's meter reads 0.0 W at 0.1 W in many overs (ORC.md): its meters need more to be seen


def _first_at(r, t0, prefix):
    with r.lock:
        return next((at for at, x in list(r.lines) if at >= t0 and x.startswith(prefix)), None)


def t_ext_tune(o, s, l):
    """s's TUNE at 0.5 W (TUNE's power and PWR both, into the cable, l listening, the Watch on both): no 't' lines in
    RX; 'tune 1 N' renewed every 0.8 s for 3 s: the state's tune 1, tune_s over 0, tx 1, and 't <W> <SWR> <ALC>' lines
    with W over 0 and SWR 1.0-1.5; the renewals stopped: 'err tune stopped: no renewal from the page' 2.5-5 s after the
    last, off the air; a new press 'tune 1 M', then 'tune 0': off within 1.5 s; no 't' lines in RX after"""
    import orch_cable as oc
    S = o.r[s]
    res = {}
    try:
        with o.step(f"TUNE's power {TUNE_W} W on both"):
            o.both({"tpwr": int(round(TUNE_W * 10))})

        def body(watch):
            with o.step(f"{s} in RX: no 't' lines") as st:
                t0 = time.time()
                time.sleep(2.5)
                n_rx = len(oc.t_frames(S, t0))
                res["rx_before"] = n_rx
                if n_rx:
                    raise Refused(f"{s}: {n_rx} 't' lines in RX")
                st.confirm("none")
            hold = int(time.time()) % 1000000 + 1
            with o.step(f"{s}: 'tune 1 {hold}' renewed for 3 s: tune 1, tune_s > 0, tx 1, 't W SWR ALC' with W > 0, SWR "
                        f"1.0-1.5") as st:
                t1 = time.time()
                last, seen = None, []
                while time.time() - t1 < 3.0 and not watch.why:
                    S.send(f"tune 1 {hold}")
                    last = time.time()
                    time.sleep(0.8)
                    seen.append((S.state.get("tune"), S.state.get("tune_s"), S.state.get("tx")))
                if watch.why:
                    raise Refused(watch.why)
                fr = oc.t_frames(S, t1 + 1.0, last)
                w = [x[1] for x in fr]
                swr = [x[2] for x in fr if len(x) > 2]
                alc = [x[3] for x in fr if len(x) > 3]
                res["on"] = {"state": seen[-1] if seen else None, "frames": len(fr), "w_max": max(w, default=None),
                             "swr": (min(swr, default=None), max(swr, default=None)), "alc": len(alc)}
                on = seen[-1] if seen else (0, 0, 0)
                if not on or int(on[0] or 0) != 1 or int(on[1] or 0) <= 0 or int(on[2] or 0) != 1:
                    raise Refused(f"{s}: with TUNE renewed: tune, tune_s, tx {on}")
                if len(fr) < 5 or max(w) <= 0 or not swr or not 1.0 <= max(swr) <= 1.5 or len(alc) < len(fr):
                    raise Refused(f"{s}: the TX meters: {res['on']}")
                st.confirm(str(res["on"]))
            with o.step(f"{s}: the renewals stopped: 'err tune stopped: no renewal from the page' 2.5-5 s on, off") as st:
                said = _line_after(S, last, "err tune stopped: no renewal from the page", 7)
                at = _first_at(S, last, "err tune stopped")
                S.wait("off the air", lambda: not S.tx, 4)
                res["lapse"] = {"said": said, "after_s": round(at - last, 1) if at else None}
                if not said or not 2.5 <= at - last <= 5.0:
                    raise Refused(f"{s}: the lease's end: {res['lapse']}")
                st.confirm(str(res["lapse"]))
            with o.step(f"{s}: a new press, then 'tune 0': off within 1.5 s") as st:
                S.send(f"tune 1 {hold + 1}")
                S.wait("on the air again", lambda: (S.tx and S.state.get("tune")) or watch.why, 4)
                time.sleep(0.8)
                S.send(f"tune 1 {hold + 1}")
                t2 = time.time()
                S.send("tune 0")
                S.wait("off the air", lambda: not S.tx and not S.state.get("tune"), 3)
                res["tune0_s"] = round(time.time() - t2, 2)
                if res["tune0_s"] > 1.5:
                    raise Refused(f"{s}: off {res['tune0_s']} s after 'tune 0'")
                st.confirm(f"off in {res['tune0_s']} s")
            with o.step(f"{s} in RX again: no 't' lines") as st:
                t3 = time.time() + 0.5
                time.sleep(3.0)
                res["rx_after"] = len(oc.t_frames(S, t3))
                if res["rx_after"]:
                    raise Refused(f"{s}: {res['rx_after']} 't' lines in RX after the tune")
                st.confirm("none")
        H.over(o, s, l, F_HOME, 2, f"remote3-ext-tune {s}", body, w=TUNE_W)
        return True, f"{s}'s TUNE from the page and its TX meters: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            S.send("tune 0")
            o.both({"tpwr": 1})
        except (Refused, OSError) as e:
            o.st.ev(f"TUNE's power not put back to 0.1 W: {e}", "bad")
        oa.home_both(o)


# ==== 'cwstop': the keyer's message stopped, alone and in the bench's stop (cw-stop-remote) ====

CWSTOP_TEXT = "TEST TEST TEST TEST TEST TEST"   # about 13 s at the 28 WPM the over sets: far past each stop


def t_cwstop(o, s, l):
    """s's keyer sending a long text ('cwsend', 0.1 W into the cable, l listening, the Watch on both, CW on 14.040):
    'cwstop' 1.5 s into it takes s off the air within 1 s and nothing more is keyed for 3 s; then the bench's own stop
    (bench.Radio.stop: 'ft8 stop', 'cwstop', 'key PTT 0', 'tune 0') does the same. Up to 12-06 that stop left out the
    keyer, and a cwsend message kept the X6100 keyed 5 s past it"""
    import orch_cable as oc
    S = o.r[s]
    res = {}
    try:
        def body(watch):
            for key, stop in (("cwstop", lambda: S.send("cwstop")), ("the bench's stop", S.stop)):
                with o.step(f"{s}: its keyer's long text, '{key}' 1.5 s in: off within 1 s, nothing more") as st:
                    with oc.cfg_kept(S, {"key_speed": oc.CW_WPM_FAST}):
                        time.sleep(1.5)
                        S.send(f"cwsend {CWSTOP_TEXT}")
                        S.wait("the keyer on the air", lambda: S.tx or watch.why, 4)
                        time.sleep(1.5)
                        if watch.why:
                            raise Refused(watch.why)
                        t0 = time.time()
                        stop()
                        S.wait(f"off the air after '{key}'", lambda: not S.tx, 5)
                        off_s = round(time.time() - t0, 2)
                        t1 = time.time()
                        time.sleep(3.0)
                        again = _keyed_since(S, t1)
                    res[key] = {"off_s": off_s, "keyed again": again}
                    if off_s > 1.0 or again:
                        raise Refused(f"{s}: '{key}' mid-message: {res[key]}")
                    st.confirm(str(res[key]))
        H.over(o, s, l, oc.F_CW, 4, f"remote3-cwstop {s}", body)
        return True, f"{s}'s keyer stopped mid-message: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            S.send("cwstop")
        except OSError:
            pass
        oa.home_both(o)


# ==== FT8 decodes to the page, the last rows to a later page (panel-ft8-decodes) ====

FT8R_KEYS = ("id", "t", "x", "c", "g", "f", "snr", "me", "w", "d", "k")


def t_ft8_decodes(o, s, l):
    """Both FT8 apps open on 14.074 (test calls, 0.1 W, the Watch): s calls CQ; l's 'ft8r' row of it carries the id,
    type, text (exactly the CQ sent), the caller (s's test call), grid, audio Hz (200-3000), SNR, to me, worked,
    distance and country fields; a second connection to l opened afterwards ('panel 1') gets the last rows, that one
    among them (same id and text)"""
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oc.ft8_pair(o, f"remote3-ft8-decodes {s}", senders=[s]) as watch:
            oc.role(o, s)
            with o.step(f"{s} calls CQ: {l}'s ft8r row with every field") as st:
                n0 = len(L.rows)
                cq = H.ft8_send(o, S, L, watch, "ft8 cq", f"remote3-ft8-decodes {s}", F_FT8)
                L.wait("the CQ decoded", lambda: any(bench.msg(x) == cq for x in L.rows[n0:]), 10)
                row = next(x for x in L.rows[n0:] if bench.msg(x) == cq)
                missing = [k for k in FT8R_KEYS if k not in row]
                res["row"] = {k: row.get(k) for k in FT8R_KEYS}
                if missing or row.get("c") != H.TEST_CALLS[s] or not 200 <= int(row.get("f") or 0) <= 3000 or \
                        not isinstance(row.get("snr"), int):
                    raise Refused(f"{l}: the row {res['row']} (missing {missing}; the caller {H.TEST_CALLS[s]})")
                st.confirm(str(res["row"]))
            with o.step(f"a second connection to {l} opened now gets the last rows, the CQ among them") as st:
                with _panel(L) as (c, _, _):
                    got = nw._texts(c, 3.0)
                rows = []
                for x in got:
                    if x.startswith("ft8r {"):
                        try:
                            rows.append(json.loads(x[5:]))
                        except ValueError:
                            pass
                hit = [x for x in rows if x.get("id") == row["id"] and x.get("x") == row["x"]]
                res["later"] = {"rows": len(rows), "found": bool(hit)}
                if not hit:
                    raise Refused(f"{l}: a later page got {len(rows)} rows, not the CQ's ({row['id']})")
                st.confirm(str(res["later"]))
        return True, f"FT8 decodes to the page and kept for a later one, {s} to {l}: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        o.roles = {H.A: "RX", H.B: "RX"}
        oa.home_both(o)


# ==== A session without TX in control: the radio receive only (panel-rx-only-hold) ====

ATU_OWNER = "owner_ok_atu_tune"


def t_rx_hold(o, s, atu=False):
    """s on its classic screen at 0.1 W into the cable, the Watch on both: the bench's no-TX session takes control:
    rxo 1; from it a PTT press -> 'err this session may not transmit'; MSG pressed short and long; in CW 'cwsend' and
    nothing keyed; 'ft8 open' then 'ft8 cq' -> 'err this session may not transmit'; the bench's own TX session's PTT
    meanwhile -> 'err controlled by NAME'; (atu: its ATU key held 2 s, the tuner's own carrier never keyed); s never on
    the air throughout; released: rxo 0"""
    import orch_cable as oc
    S, L = o.r[s], o.r[_other(s)]
    res = {}
    c = None
    try:
        oc.ensure_alike(o, F_HOME, 2)
        oc.classic(S)
        bench.ensure(S, {"pwr": H.W, "atu": 0})
        with oc.session(o, f"remote3-rx-hold {s}", [s], F_HOME) as watch:
            oc.role(o, s)
            t_all = time.time()
            c = nw._raw(S.host, _tok(S, "rx"))
            role = nw._role(c)
            if not role or role.split()[2] != "0":
                raise Refused(f"{s}: the bench's rx session is {role!r}, not one without TX")
            name = role.split(" ", 3)[3]
            with o.step(f"{s}: the no-TX session ({name}) takes control: rxo 1") as st:
                c.send("control take")
                _wait(S, "rxo 1", lambda x: int(x.get("rxo", 0)) == 1, 6)
                st.confirm("rxo 1")
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             f"remote3-rx-hold {s}: the no-TX session in control moves its mode and an app's dial; the "
                             f"other follows after"):
                with o.step(f"{s}: its PTT refused, nothing keyed") as st:
                    t0 = time.time()
                    c.send(f"key PTT 1 {int(time.time()) % 1000000 + 1}")
                    e = nw._until(c, lambda t: t.startswith("err "), 3)
                    time.sleep(2.0)
                    c.send("key PTT 0")
                    res["ptt"] = (e, _keyed_since(S, t0))
                    if e != "err this session may not transmit" or res["ptt"][1]:
                        raise Refused(f"{s}: the no-TX session's PTT: {res['ptt']}")
                    st.confirm(e)
                with o.step(f"{s}: MSG pressed short and long: nothing keyed") as st:
                    t0 = time.time()
                    for down in (0.3, 1.6):
                        c.send("key MSG 1")
                        time.sleep(down)
                        c.send("key MSG 0")
                        time.sleep(1.5)
                    time.sleep(2.0)
                    res["msg"] = {"keyed": _keyed_since(S, t0), "win": S.state.get("win")}
                    if S.state.get("win"):
                        c.send("close")
                        time.sleep(1.0)
                    if res["msg"]["keyed"]:
                        raise Refused(f"{s} KEYED by MSG from the no-TX session")
                    st.confirm(str(res["msg"]))
                with o.step(f"{s}: in CW its 'cwsend' refused, nothing keyed") as st:
                    c.send("set mode 4")
                    _wait(S, "CW", lambda x: int(x.get("mode", -1)) == 4, 5)
                    t0 = time.time()
                    c.send("cwsend TEST")
                    e = nw._until(c, lambda t: t.startswith("err "), 3)
                    time.sleep(3.0)
                    res["cw"] = (e, _keyed_since(S, t0))
                    c.send("set mode 2")
                    _wait(S, "USB", lambda x: int(x.get("mode", -1)) == 2, 5)
                    if res["cw"][1] or not e:
                        raise Refused(f"{s}: the no-TX session's cwsend: {res['cw']}")
                    st.confirm(str(res["cw"]))
                with o.step(f"{s}: an app's call: 'ft8 open', 'ft8 cq' refused, nothing keyed; closed") as st:
                    c.send("ft8 open")
                    S.wait("the FT8 app", lambda: S.ft8.get("open") == 1, 10)
                    t0 = time.time()
                    c.send("ft8 cq")
                    e = nw._until(c, lambda t: t.startswith("err "), 3)
                    time.sleep(3.0)
                    res["ft8"] = (e, _keyed_since(S, t0))
                    c.send("ft8 close")
                    S.wait("FT8 closed", lambda: S.ft8.get("open") == 0, 10)
                    if e != "err this session may not transmit" or res["ft8"][1]:
                        raise Refused(f"{s}: the no-TX session's FT8 call: {res['ft8']}")
                    st.confirm(e)
                with o.step(f"{s}: the bench's own TX session's PTT meanwhile: 'err controlled by {name}', nothing "
                            f"keyed") as st:
                    t0 = time.time()
                    e = _ask(S, f"key PTT 1 {int(time.time()) % 1000000 + 7}", "err ", 3)
                    time.sleep(1.5)
                    S.send("key PTT 0")
                    res["bench_ptt"] = (e, _keyed_since(S, t0))
                    if not e or not e.startswith(f"err controlled by {name}") or res["bench_ptt"][1]:
                        raise Refused(f"{s}: the TX session's PTT under the no-TX session's control: {res['bench_ptt']}")
                    st.confirm(e)
                if atu:
                    with o.step(f"{s}: its ATU key held 2 s: the tuner's carrier never keyed") as st:
                        t0 = time.time()
                        c.send("key ATU 1")
                        time.sleep(2.0)
                        c.send("key ATU 0")
                        time.sleep(4.0)
                        res["atu"] = {"keyed": _keyed_since(S, t0), "atu": S.state.get("atu")}
                        if res["atu"]["keyed"]:
                            raise Refused(f"{s} KEYED by its ATU key from the no-TX session")
                        st.confirm(str(res["atu"]))
                bench.ensure(L, {"freq": int(S.state.get("freq", 0)), "mode": int(S.state.get("mode", 2))})
            with o.step(f"{s}: control released: rxo 0") as st:
                c.send("control release")
                _wait(S, "rxo 0", lambda x: int(x.get("rxo", 1)) == 0, 6)
                st.confirm("rxo 0")
            if _keyed_since(S, t_all):
                raise Refused(f"{s} went on the air during the hold")
            if watch.why:
                raise Refused(f"the watch stopped it: {watch.why}")
        return True, f"{s} receive only while the no-TX session held control: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if c is not None:
            try:
                c.send("control release")
            except OSError:
                pass
            c.close()
        try:
            S.take_control()
            bench.ensure(S, {"atu": 0})
        except (Refused, OSError):
            pass
        oa.home_both(o)


def t_rx_hold_atu(o, s):
    if not os.path.exists(os.path.join(bench.STATE, ATU_OWNER)):
        raise Refused(f"needs the owner's word: a hold that failed would let the ATU's tune key the base's own carrier, "
                      f"over 1 W ({ATU_OWNER})")
    return t_rx_hold(o, s, atu=True)


# ==== The speaker and TX monitor quiet while a TCI client transmits (tci-speaker-quiet-during-client-tx) ====

def t_tci_quiet(o, s, l):
    """s's TX monitor at 10 % and both volumes at 1 (put back after), s armed at 0.1 W into the cable (l listening, the
    Watch): the state's spk, moni, tcim and muted as found; a TCI client's tone over (tci_tone_tx on s, trx:0,true,tci
    keyed for 4 s): tcim 1 with spk and moni 0 all through the over; 2 s after the unkey: spk, moni and tcim as before"""
    S = o.r[s]
    res = {}
    keys = ("spk", "moni", "tcim", "muted")
    try:
        with oa.cfg_kept(S, {"moni": 10}):
            o.both({"vol": 1})

            def body(watch):
                with o.step(f"{s}: a TCI client's over: tcim 1, the speaker and monitor quiet; after: as before") as st:
                    time.sleep(1.0)
                    before = {k: S.state.get(k) for k in keys}
                    samples, out = [], {}
                    th = threading.Thread(target=lambda: out.__setitem__(
                        "tci", bench.tci_send(S, [[1000, 4.0]], watch=watch, max_s=8.0)), daemon=True)
                    th.start()
                    S.wait("on the air (the TCI client)", lambda: S.tx or watch.why, 8)
                    t_on = time.time()
                    while (S.tx or time.time() - t_on < 0.5) and not watch.why and time.time() - t_on < 9:
                        samples.append({k: S.state.get(k) for k in keys})
                        time.sleep(0.2)
                    th.join(20)
                    if watch.why:
                        raise Refused(watch.why)
                    time.sleep(2.0)
                    after = {k: S.state.get(k) for k in keys}
                    during = samples[2:-1] or samples
                    res.update(before=before, after=after, during=during[:3] + during[-2:], n=len(samples))
                    if not during or any(int(x.get("tcim") or 0) != 1 for x in during):
                        raise Refused(f"{s}: tcim during the TCI over {[x.get('tcim') for x in during]}")
                    if any(int(x.get("spk") or 0) != 0 or int(x.get("moni") or 0) != 0 for x in during):
                        raise Refused(f"{s}: the speaker or monitor not quiet during the TCI over: {during[:3]}")
                    if {k: after[k] for k in ("spk", "moni", "tcim")} != {k: before[k] for k in ("spk", "moni", "tcim")}:
                        raise Refused(f"{s}: after the over {after}, before {before}")
                    st.confirm(f"before {before}, during {during[len(during) // 2]}, after {after}")
            H.over(o, s, l, F_HOME, 2, f"remote3-tci-quiet {s}", body)
        return True, f"{s}'s speaker and monitor quiet under a TCI client's over, back after: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            o.both({"vol": 0})
        except Refused as e:
            o.st.ev(f"the volumes not put back to 0: {e}", "bad")
        oa.home_both(o)


# ==== TCI's Allowed list: Forget all, the admin's Forget for one, asked again (tci-ask-forget) ====

def _forget_all(o, r):
    """Settings > General walked with the MFK (focus? at each detent) to TCI SERVER's Allowed row and its Forget all
    pressed. TCI SERVER comes before BROWSER REMOTE, whose own Forget all would unpair every browser: pressed only
    after the Clients choice (Operate / Listen only) was passed, and never once Pair code has been seen"""
    import orch_cov_w_system as osys
    osys._settings(o, r, "General")
    seen = []
    try:
        for _ in range(90):
            f = oa.focus(r)
            txt = " ".join(str(f.get("text") or "").split())
            seen.append((str(f.get("kind")), txt[:40]))
            if re.search(r"Pair code", txt, re.I):
                raise Refused(f"{r.name}: the walk reached BROWSER REMOTE's Pair code first: nothing pressed ({seen[-6:]})")
            if txt.lower() == "forget all":
                before = " ".join(t for _, t in seen[-5:-1])
                if not re.search(r"Operate|Listen only", before, re.I):
                    raise Refused(f"{r.name}: a Forget all not after TCI SERVER's Clients choice: not pressed "
                                  f"({seen[-6:]})")
                bench.tap(r, "MFK")
                time.sleep(1.2)
                return seen[-6:]
            oa.turn(r, "mfk", 1, osys.SET, rest=0.35)
        raise Refused(f"{r.name}: no Forget all in Settings > General in 90 detents ({seen[-6:]})")
    finally:
        osys._close_settings(r)


def t_tci_ask_forget(o, tgt):
    """tgt with TCI's Ask before TX on (tci.conf, tci_allowed.conf and the paired browsers kept in /mnt/bench_backups,
    put back after with its GUI stopped): three clients allowed always written in while its GUI is stopped (this
    computer and two documentation addresses; planned): the admin's sessions list all three; the admin's 'revoke tci'
    of one: it goes, the others stay; this computer's client connected, Settings > General > TCI SERVER > Allowed >
    Forget all pressed: none left (the list, the file); then at 0.1 W into the cable (the other listening, the Watch):
    that open connection's next start answered trx:0,false and asked on the screen (ask 1), nothing keyed, No; a new
    connection's start asked too, No"""
    import orch_cov_p_web as pw
    import orch_cov_w_catsdr as cs
    R = o.r[tgt]
    res = {}
    c = c2 = adm = None
    try:
        conf = cs._tci_conf(R)
        if not conf.get("enabled"):
            raise Refused(f"{tgt}: TCI is off ({conf})")
        port = int(conf.get("port", 50001))
        me = oa.ssh(R, "echo ${SSH_CLIENT%% *}").strip()
        docs = ("192.0.2.31", "192.0.2.32")
        now = int(time.time())
        lines = "".join(f"{a}\\t{nm}\\t{now}\\t{now}\\n" for a, nm in ((me, pw.TCI_UA), (docs[0], "Q9TST-doc-1"),
                                                                      (docs[1], "Q9TST-doc-2")))
        with pw._saved(R, *pw.TCI_FILES):
            try:
                with o.step(f"{tgt}: Ask before TX on; three clients allowed always (a restart): all listed") as s:
                    cs._tci_post(R, conf, tx_confirm=True)
                    time.sleep(2.6)
                    # an admin of the test's own in the same restart (tokens.json has none, 2026-12-05): the paired
                    # browsers' file is put back after with TCI's
                    tok = secrets.token_hex(16)
                    oa.gui_restart(o, tgt, "three TCI clients allowed always, a test admin",
                                   f"printf '{lines}' > {pw.TCI_ALLOWED}; {cs.bench_admin_line(tok)}; sync")
                    adm = cs._admin(R, tok)
                    listed = [x.get("ip") for x in cs._sessions(adm, "sessions") if x.get("tci")]
                    res["listed"] = listed
                    if not {me, *docs} <= set(listed):
                        raise Refused(f"{tgt}: the admin's list of TCI clients {listed}")
                    s.confirm(str(listed))
                with o.step(f"{tgt}: the admin's Forget for {docs[0]}: gone, the others stay") as s:
                    listed = [x.get("ip") for x in cs._sessions(adm, f"revoke tci {docs[0]}") if x.get("tci")]
                    in_file = oa.ssh(R, f"cat {pw.TCI_ALLOWED} 2>/dev/null; true")
                    res["one"] = listed
                    if docs[0] in listed or docs[0] in in_file or not {me, docs[1]} <= set(listed):
                        raise Refused(f"{tgt}: after the Forget for one: {listed}, the file {in_file.split()}")
                    s.confirm(str(listed))
                with o.step(f"{tgt}: this computer's client connected; Settings' Forget all: none left") as s:
                    c = pw._tci(R, port)
                    walk = _forget_all(o, R)
                    listed = [x.get("ip") for x in cs._sessions(adm, "sessions") if x.get("tci")]
                    left = [x for x in oa.ssh(R, f"cat {pw.TCI_ALLOWED} 2>/dev/null; true").splitlines() if x.strip()]
                    res["forget_all"] = {"walk": walk[-3:], "listed": listed, "file": len(left)}
                    if listed or left:
                        raise Refused(f"{tgt}: after Forget all: {res['forget_all']}")
                    s.confirm(str(res["forget_all"]))

                def body(watch):
                    nonlocal c2
                    for label, conn in (("the open connection", "c"), ("a new connection", "c2")):
                        with o.step(f"{tgt}: {label}'s start: trx:0,false, asked, nothing keyed; No") as s:
                            if conn == "c2":
                                c2 = pw._tci(R, port)
                            cc = c if conn == "c" else c2
                            t0 = time.time()
                            cc.send("trx:0,true;")
                            R.wait("the question", lambda: R.state.get("ask") == 1 or R.tx or watch.why, 5)
                            ans = pw._trx(cc)
                            keyed = _keyed_since(R, t0)
                            R.take_control()                    # the client's start took it (tci-ask-forget 12-05)
                            bench.tap(R, "MFK")                 # No: the question's own focus
                            R.wait("the question closed", lambda: R.state.get("ask") == 0, 6)
                            res[conn] = {"answer": ans, "keyed": keyed}
                            if keyed:
                                R.stop()
                                raise Refused(f"{tgt} KEYED for a forgotten client")
                            if not ans or "false" not in ans.lower():
                                raise Refused(f"{tgt}: {label}'s start answered {ans!r}")
                            s.confirm(f"{ans!r}, asked, not keyed")
                H.over(o, tgt, _other(tgt), F_HOME, 2, f"remote3-tci-ask-forget {tgt}", body)
            finally:
                for x in (c, c2, adm):
                    if x is not None:
                        try:
                            x.close()
                        except OSError:
                            pass
                oa.gui_restart(o, tgt, "TCI's files and the paired browsers put back",
                               "\n".join("set -- back\n" + pw.KEEP_MNT.format(f=f) for f in pw.TCI_FILES))
        return True, f"{tgt}: Forget all and Forget for one, the forgotten asked again: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The X6100's TCI transmit level (tx-tci-transmit-level) ====

def _band_db(x, lo, hi, fs=24000):
    import numpy as np
    if x is None or len(x) < 512:
        return None
    X = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / fs)
    return float(10 * np.log10(X[(f >= lo) & (f <= hi)].sum() + 1e-20))


def t_tci_level(o):
    """The X6100 sends an FT8 message (made here, 1500 Hz) through its TCI (a client on the radio) at 0.1 W, then at
    1 W, twice each, into the cable, both FT8 apps open, the X6200 listening (its TCI audio recorded, the Watch): the
    X6200 decodes all four; at 1 W the X6100's 't' meter after the first second within 0.6-1.4 W and never over
    1.5 (levelled, no climb past it), at 0.1 W never over 0.3; each over starts no hotter than it goes on: its first
    0.3 s at the X6200 (the window from 0.25 s on) no more than 1 dB over its level 2-3 s in. The GUI fades TCI's audio
    in from 6 dB under over 1.5 s (tx_hold.h) so that Xiegu's loop, whose gain climbed in the pause, follows it down:
    the RF holds the setting through the fade, so the receiver hears a level start, not the fade (1.3 dB under,
    12-06); before the fade the start went out 10-20 dB hot (0.9-1.0 W at 0.1 W)"""
    import orch_cable as oc
    from tones import TciRx
    s, l = H.A, H.B
    S, L = o.r[s], o.r[l]
    res = {"overs": []}
    text = f"CQ {H.TEST_CALLS[s]} {oc.TEST_GRID}"
    rx = None
    try:
        rx = TciRx(L.host)
        for w in (H.W, 1.0):
            with oc.ft8_pair(o, f"remote3-tci-level {s} {w} W", senders=[s], w=w) as watch:
                oc.role(o, s)
                for k in range(2):
                    with o.step(f"{s} at {w} W, its TCI's FT8 message {k + 1} of 2: decoded by {l}; the meter levelled; "
                                f"faded in") as st:
                        n0 = len(L.rows)
                        t_start = time.time()
                        oc.ft8_tci_msg(o, S, text, watch)
                        if watch.why:
                            raise Refused(watch.why)
                        decoded = text in oc._decoded(L, n0, text, 10)
                        spans = oc.tx_spans(S, t_start)
                        if not spans or spans[-1][1] is None:
                            raise Refused(f"{s}: no whole over seen ({spans})")
                        on, off = spans[-1]
                        watts = [x[1] for x in oc.t_frames(S, on + 1.0, off - 0.2)]
                        x, x0 = rx.audio(on - 1.0, off + 1.0)
                        env = []
                        if x0 is not None and len(x):
                            for j in range(0, len(x) - 6000, 3000):
                                env.append((x0 + j / 24000, _band_db(x[j:j + 6000], 1400, 1650)))
                        floor = min((v for _, v in env if v is not None), default=None)
                        onset = next((t for t, v in env if v is not None and floor is not None and v > floor + 10), None)
                        # the window wholly inside the over 0.25 s on (one straddling the onset reads low anyway)
                        first = next((v for t, v in env if onset is not None and t >= onset + 0.25), None)
                        later = [v for t, v in env if onset is not None and onset + 2.0 <= t <= onset + 3.0 and
                                 v is not None]
                        fade = (max(later) - first) if later and first is not None else None
                        row = {"w": w, "decoded": decoded, "meter": (min(watts, default=None), max(watts, default=None),
                                                                     sorted(watts)[len(watts) // 2] if watts else None),
                               "fade_db": None if fade is None else round(fade, 1)}
                        res["overs"].append(row)
                        if not decoded:
                            raise Refused(f"{l} did not decode {text!r} at {w} W")
                        if w >= 1.0 and (not watts or not 0.6 <= row["meter"][2] <= 1.4 or max(watts) > 1.5):
                            raise Refused(f"{s} at 1 W: the meter after the first second {row['meter']}")
                        if w < 1.0 and watts and max(watts) > 0.3:
                            raise Refused(f"{s} at 0.1 W: the meter up to {max(watts)} W")
                        if fade is None or fade < -1.0:
                            raise Refused(f"{s}'s over started hot at {l}: its first 0.3 s "
                                          f"{None if fade is None else round(-fade, 1)} dB over its level 2-3 s in")
                        st.confirm(str(row))
        return True, f"the X6100's TCI transmit level at 0.1 and 1 W, four of four decoded: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if rx is not None:
            rx.close()
        o.roles = {H.A: "RX", H.B: "RX"}
        oa.home_both(o)


# ==== A Bluetooth TCI client's TX watchdog (bt-tci-ptt-watchdog) ====

# The RFCOMM TCI client run on the other radio (the host): orch_cov_w_catsdr's BTCLI's tci() with TX audio of its own:
# "audio" sends a 1 kHz tone's TX_AUDIO frames every 21.3 ms until "noaudio"; "mute" stops answering the server's pings
BTCLI3 = r'''
import array, base64, json, math, os, select, socket, struct, sys, time

def out(**k):
    sys.stdout.write(json.dumps(k) + "\n")
    sys.stdout.flush()

def ws_frame(op, data):
    m = os.urandom(4)
    n = len(data)
    h = bytes([0x80 | op])
    h += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, "big")
    return h + m + bytes(b ^ m[i % 4] for i, b in enumerate(data))

def main(addr, ch):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    s.settimeout(20)
    s.connect((addr, int(ch)))
    s.settimeout(None)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET / HTTP/1.1\r\nHost: radio\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    got = b""
    while b"\r\n\r\n" not in got:
        d = s.recv(4096)
        if not d:
            out(closed="during the upgrade")
            return
        got += d
    head, buf = got.split(b"\r\n\r\n", 1)
    out(up=head.split(b"\r\n", 1)[0].decode("latin1"))
    tone = array.array("h", (int(9800 * math.sin(2 * math.pi * 1000 * i / 24000)) for i in range(24000))).tobytes()
    hdr = struct.pack("<8I", 0, 24000, 0, 0, 0, 512, 2, 1) + bytes(32)
    audio, muted, k, nxt, sent = False, False, 0, 0.0, 0
    while True:
        tmo = max(0.0, nxt - time.time()) if audio else 0.5
        r, _, _ = select.select([s, sys.stdin], [], [], tmo)
        if audio and time.time() >= nxt:
            a = (k * 1024) % (len(tone) - 1024)
            s.sendall(ws_frame(2, hdr + tone[a:a + 1024]))
            k, sent = k + 1, sent + 1
            nxt += 512 / 24000.0
            if sent % 100 == 1:
                out(audio_frames=sent)
        if s in r:
            try:
                d = s.recv(65536)
            except OSError as e:
                out(closed="error " + str(e))
                return
            if not d:
                out(closed="by the radio")
                return
            buf += d
            while len(buf) >= 2:
                op, n, at = buf[0] & 15, buf[1] & 127, 2
                if n == 126:
                    if len(buf) < 4:
                        break
                    n, at = int.from_bytes(buf[2:4], "big"), 4
                elif n == 127:
                    if len(buf) < 10:
                        break
                    n, at = int.from_bytes(buf[2:10], "big"), 10
                if len(buf) < at + n:
                    break
                p, buf = buf[at:at + n], buf[at + n:]
                if op == 1:
                    out(text=p.decode("utf-8", "replace"))
                elif op == 8:
                    out(closed="websocket close")
                    return
                elif op == 9:
                    out(ping=1, muted=muted)
                    if not muted:
                        s.sendall(ws_frame(10, p))
        if sys.stdin in r:
            line = sys.stdin.readline()
            if not line:
                break
            cmd, _, arg = line.rstrip("\n").partition(" ")
            if cmd == "send" and not muted:
                s.sendall(ws_frame(1, arg.encode()))
                out(sent=arg)
            elif cmd == "audio" and not muted:
                audio, nxt = True, time.time()
                out(audio=1)
            elif cmd == "noaudio":
                audio = False
                out(audio=0, frames=sent)
            elif cmd == "mute":
                muted, audio = True, False
                out(muted=1)
            elif cmd == "close":
                break
    s.close()
    out(closed="asked")

try:
    main(sys.argv[1], sys.argv[2])
except OSError as e:
    out(closed="error: " + str(e), errno=e.errno)
'''


class _BtLink3:
    """The RFCOMM TCI client on the host radio (BTCLI3 in a background SSH): its lines, each with when it came"""

    def __init__(self, hr, addr, ch=22, up_s=25.0):
        self.lines, self.lock = [], threading.Lock()
        self.p = subprocess.Popen(["ssh", "-4", "-T", "-o", "BatchMode=yes", f"root@{hr.host}",
                                   f"python3 -u /tmp/bench_btcli3.py {addr} {ch}"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()
        if not self.wait(lambda d: "up" in d or "closed" in d, up_s) or self.closed():
            tail = self.tail()
            self.close()
            raise Refused(f"{hr.name}: the RFCOMM TCI link to channel {ch} did not come up ({tail})")

    def _read(self):
        for line in self.p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                d = {"noise": line.strip()[:200]}
            with self.lock:
                self.lines.append((time.time(), d))

    def wait(self, pred, secs, t0=0.0):
        end = time.time() + secs
        while time.time() < end:
            with self.lock:
                if any(pred(d) for t, d in self.lines if t >= t0):
                    return True
            time.sleep(0.05)
        return False

    def closed(self):
        with self.lock:
            return any("closed" in d for _, d in self.lines)

    def tail(self, n=4):
        with self.lock:
            return [d for _, d in self.lines[-n:]]

    def send(self, line):
        try:
            self.p.stdin.write(line + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        self.send("close")
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            self.p.kill()


def t_bt_watchdog(o, tgt):
    """tgt's Bluetooth TCI client (the other radio paired with it over Bluetooth, H.owner_gate bt; Ask before TX off for
    it, tci.conf kept, the pairing removed after), tgt sending at 0.1 W USB-D into the cable (armed by over(), the
    Watch): keyed with its TX audio (trx:0,true,tci and the frames), the audio stopped: off the air within 1.2 s (0.5 s
    without audio); keyed (trx:0,true;), the RFCOMM link dropped: off within 1 s; keyed, its pings no longer answered:
    off 4-7 s on. The 3-minute limit for every client is past the Watch's 16 s key limit: not tried"""
    H.owner_gate("bt", f"the other radio paired with the {tgt} over Bluetooth as its TCI client, removed after")
    import orch_cov_w_catsdr as cs
    host = _other(tgt)
    R, HR = o.r[tgt], o.r[host]
    res = {}
    link = None
    try:
        conf = cs._tci_conf(R)
        if not conf.get("enabled"):
            raise Refused(f"{tgt}: TCI is off ({conf})")
        with oa.file_kept(R, "/mnt/tci.conf"), cs._bt_pairing(o, host, tgt, res, check_unpaired=False) as (a_t, a_h):
            bench.ssh(HR.host, "cat > /tmp/bench_btcli3.py", input=BTCLI3, timeout=30)
            cs._tci_post(R, conf, tx_confirm=False)
            time.sleep(2.6)

            def body(watch):
                nonlocal link
                with o.step(f"{tgt}: keyed with the client's TX audio; the audio stopped: off within 1.2 s") as s:
                    link = _BtLink3(HR, a_t)
                    link.wait(lambda d: str(d.get("text", "")).lower().startswith("ready"), 8)
                    link.send("send trx:0,true,tci;")
                    link.send("audio")
                    R.wait("on the air (its TX audio)", lambda: R.tx or watch.why, 5)
                    time.sleep(1.5)
                    t1 = time.time()
                    link.send("noaudio")
                    R.wait("off the air after the audio stopped", lambda: not R.tx, 4)
                    res["audio_off_s"] = round(time.time() - t1, 2)
                    link.send("send trx:0,false;")
                    if res["audio_off_s"] > 1.2:
                        raise Refused(f"{tgt}: off {res['audio_off_s']} s after its client's audio stopped")
                    s.confirm(f"off in {res['audio_off_s']} s")
                with o.step(f"{tgt}: keyed, the link dropped: off within 1 s") as s:
                    time.sleep(1.0)
                    link.send("send trx:0,true;")
                    R.wait("on the air", lambda: R.tx or watch.why, 4)
                    time.sleep(1.0)
                    t2 = time.time()
                    link.close()
                    link = None
                    R.wait("off the air after the drop", lambda: not R.tx, 3)
                    res["drop_off_s"] = round(time.time() - t2, 2)
                    if res["drop_off_s"] > 1.0:
                        raise Refused(f"{tgt}: off {res['drop_off_s']} s after the link dropped")
                    s.confirm(f"off in {res['drop_off_s']} s")
                with o.step(f"{tgt}: keyed, its pings unanswered: off 4-7 s on") as s:
                    link = _BtLink3(HR, a_t)
                    link.wait(lambda d: str(d.get("text", "")).lower().startswith("ready"), 8)
                    link.send("send trx:0,true;")
                    R.wait("on the air", lambda: R.tx or watch.why, 4)
                    t3 = time.time()
                    link.send("mute")
                    R.wait("off the air after the silence", lambda: not R.tx, 9)
                    res["silent_off_s"] = round(time.time() - t3, 1)
                    link.close()
                    link = None
                    if not 4.0 <= res["silent_off_s"] <= 7.0:
                        raise Refused(f"{tgt}: off {res['silent_off_s']} s after its client went silent (5 wanted)")
                    s.confirm(f"off in {res['silent_off_s']} s")
            H.over(o, tgt, host, 14100000, MODE["USB-D"], f"remote3-bt-watchdog {tgt}", body)
        return True, f"{tgt}'s Bluetooth TCI client's TX ended by no audio, a drop and silence: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if link is not None:
            link.send("send trx:0,false;")
            link.close()
        oa.home_both(o)


# ==== Tune from Wavelog (wavelog-tune-from-wavelog) ====

CAT_MAP = (("LSB", 0), ("USB", 2), ("CW", 4), ("AM", 6), ("FM", 7), ("RTTY", 3), ("PKT", 3), ("DIG", 3), ("PKTUSB", 3),
           ("PKTLSB", 1), ("PKTFM", 7))        # wavelog_live.py CAT_MODES, as the radio's modes
CAT_NAMES = ("LSB", "LSB-D", "USB", "USB-D", "CW", "CWR", "AM", "NFM", "SAM", "WFM")   # wavelog_cat.c mode_names


def t_wl_tune(o, s, l):
    """s's live link and Tune from Wavelog on, pointed at a stand-in on this computer (its Wavelog files kept, put back):
    <cat_url>/7074000/PKTUSB with Wavelog's Origin -> 200 'OK 7074000 USB-D', s on 7.074 USB-D, 'Wavelog: 7.074.0
    USB-D' said; every Wavelog mode to the radio's (LSB, USB, CW, AM, FM->NFM, RTTY/PKT/DIG/PKTUSB->USB-D,
    PKTLSB->LSB-D, PKTFM->NFM); 7074000.6 Hz -> 7074001, .4 -> 7074000; LOCK on -> 409, the dial kept; 2 GHz and mode
    XYZ -> 400; the CW Trainer open (it holds the mode alone): the frequency tuned, the mode kept, said with it; the FT8
    app open (it holds the dial) -> 409; s on the air at 0.1 W (a TCI tone over into the cable, l listening, the Watch)
    -> 409 'The radio is transmitting', the dial kept. Never keyed by a tune. The other radio follows the dial after"""
    import orch_cov_p_web as pw
    S = o.r[s]
    res = {}
    mock = None
    o.own_local += 1                    # the tunes are the operator's own claim (wavelog_cat.c)
    try:
        mock = pw._LiveWavelog(S)
        origin = mock.url.rstrip("/")
        pw._reach(S, mock.url)
        with oa.file_kept(S, *nw.WL_KEEP):
            o.both({"freq": F_HOME, "mode": 2})
            t0 = time.time()
            pw._live_setup(S, mock, cat=True)
            tok = _token_of(_post_after(mock, s, t0, lambda b: b.get("radio") == s.upper() and b.get("cat_url")))
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             f"remote3-wl-tune {s}: tuned by the stand-in Wavelog's page, the other follows after"):
                with o.step(f"{s}: 7074000/PKTUSB: 200, 7.074 USB-D, said") as st:
                    t1 = time.time()
                    a = _cat_get(S, tok, "7074000", "PKTUSB", origin)
                    _wait(S, "7.074 USB-D", lambda x: int(x.get("freq", 0)) == 7074000 and int(x.get("mode", -1)) == 3, 4)
                    said = oa.wait_msg(S, t1, r"Wavelog: 7\.074\.0 USB-D", 5)
                    res["first"] = (a[0], a[1], said)
                    if a[0] != 200 or a[1] != "OK 7074000 USB-D":
                        raise Refused(f"{s}: the tune answered {a[:2]}")
                    st.confirm(str(res["first"]))
                with o.step(f"{s}: every Wavelog mode to the radio's") as st:
                    got = {}
                    for name, m in CAT_MAP:
                        a = _cat_get(S, tok, "7074000", name, origin)
                        _wait(S, f"{name} as mode {m}", lambda x, m=m: int(x.get("mode", -1)) == m, 4)
                        got[name] = (a[0], a[1])
                        if a[0] != 200 or a[1] != f"OK 7074000 {CAT_NAMES[m]}":
                            raise Refused(f"{s}: {name} answered {a[:2]} (mode {CAT_NAMES[m]})")
                    S.take_control()
                    res["modes"] = got
                    st.confirm(f"{len(got)} modes")
                with o.step(f"{s}: fractional Hz rounded: .6 up, .4 down") as st:
                    a1 = _cat_get(S, tok, "7074000.6", "USB", origin)
                    _wait(S, "7074001", lambda x: int(x.get("freq", 0)) == 7074001, 4)
                    a2 = _cat_get(S, tok, "7074000.4", "USB", origin)
                    _wait(S, "7074000", lambda x: int(x.get("freq", 0)) == 7074000, 4)
                    res["round"] = (a1[1], a2[1])
                    st.confirm(str(res["round"]))
                with o.step(f"{s}: LOCK on -> 409, the dial kept; 2 GHz and mode XYZ -> 400") as st:
                    S.take_control()
                    S.send("set lock 1")
                    try:
                        _wait(S, "LOCK on", lambda x: int(x.get("ulock", 0)) == 1, 4)
                        lk = _cat_get(S, tok, "7100000", "USB", origin)
                        time.sleep(0.8)
                        kept = int(S.state.get("freq", 0)) == 7074000
                    finally:
                        S.take_control()
                        S.send("set lock 0")
                        _wait(S, "LOCK off", lambda x: int(x.get("ulock", 1)) == 0, 4)
                    far = _cat_get(S, tok, "2000000000", "USB", origin)[0]
                    xyz = _cat_get(S, tok, "7100000", "XYZ", origin)[0]
                    res["refused"] = {"lock": lk[:2], "kept": kept, "2 GHz": far, "XYZ": xyz}
                    if lk[0] != 409 or not kept or far != 400 or xyz != 400:
                        raise Refused(f"{s}: the refusals {res['refused']}")
                    st.confirm(str(res["refused"]))
                with o.step(f"{s}: the CW Trainer open (holds the mode): the dial tuned, CW kept, said; the FT8 app open "
                            f"(holds the dial): 409") as st:
                    S.take_control()
                    o.changing += 1
                    try:
                        S.send(f"open {APP_CWTRAINER}")
                        S.wait("the CW Trainer", lambda: str(S.state.get("win", "")).startswith("CW Trainer"), 10)
                        bench.settled(S, still=1.0, timeout=6.0)
                    finally:
                        o.changing -= 1
                    m0 = int(S.state.get("mode", -1))
                    t2 = time.time()
                    a = _cat_get(S, tok, "7030000", "USB", origin)
                    _wait(S, "7.030", lambda x: int(x.get("freq", 0)) == 7030000, 4)
                    m1 = int(S.state.get("mode", -1))
                    said = oa.wait_msg(S, t2, r"Wavelog: 7\.030\.0 ", 5)
                    S.take_control()
                    bench.close_apps(S)
                    S.send("ft8 open")
                    S.wait("the FT8 app", lambda: S.ft8.get("open") == 1 and int(S.state.get("lock", 0)) == 1, 10)
                    f_ft8 = int(S.state.get("freq", 0))
                    held = _cat_get(S, tok, "7100000", "USB", origin)
                    time.sleep(0.8)
                    kept = int(S.state.get("freq", 0)) == f_ft8
                    S.send("ft8 close")
                    S.wait("FT8 closed", lambda: S.ft8.get("open") == 0, 10)
                    res["apps"] = {"trainer": (a[0], m0, m1, said[:40]), "ft8": (held[:2], kept)}
                    if a[0] != 200 or m1 != m0 or CAT_NAMES[m0] not in said:
                        raise Refused(f"{s}: with the CW Trainer open: {res['apps']['trainer']} (the mode kept)")
                    if held[0] != 409 or not kept:
                        raise Refused(f"{s}: with the FT8 app open: {res['apps']['ft8']}")
                    st.confirm(str(res["apps"]))
                S.take_control()
                bench.ensure(o.r[l], {"freq": int(S.state.get("freq", 0)), "mode": int(S.state.get("mode", 2))})

            def body(watch):
                with o.step(f"{s} on the air (a TCI tone over): the tune -> 409 'The radio is transmitting', the dial "
                            f"kept") as st:
                    out = {}
                    th = threading.Thread(target=lambda: out.__setitem__(
                        "tci", bench.tci_send(S, [[1000, 4.0]], watch=watch, max_s=8.0)), daemon=True)
                    th.start()
                    S.wait("on the air", lambda: S.tx or watch.why, 8)
                    time.sleep(0.8)
                    f0 = int(S.state.get("freq", 0))
                    a = _cat_get(S, tok, "14230000", "USB", origin)
                    time.sleep(0.5)
                    kept = int(S.state.get("freq", 0)) == f0
                    th.join(20)
                    if watch.why:
                        raise Refused(watch.why)
                    res["on_air"] = (a[0], a[1], kept)
                    if a[0] != 409 or "transmitting" not in a[1].lower() or not kept:
                        raise Refused(f"{s}: a tune while on the air: {res['on_air']}")
                    st.confirm(str(res["on_air"]))
            H.over(o, s, l, F_HOME, 2, f"remote3-wl-tune {s}", body)
        return True, f"Tune from Wavelog on {s}: modes, rounding, the refusals, an app's hold, on the air: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        o.own_local -= 1
        if mock:
            mock.close()
        try:
            S.take_control()
            S.send("set lock 0")
        except (Refused, OSError):
            pass
        oa.home_both(o)


# ==== Every QSO the radio logs goes to Wavelog (wavelog-upload-qsos) ====

def _uploaded(o, n, r, mock, t0, call, secs=25):
    said = oa.wait_msg(r, t0, rf"Wavelog: {call} uploaded|Wavelog: \d+ QSOs uploaded", secs)
    recs = [rec for _, _, rec in mock.created if rec.get("CALL", "").upper() == call]
    if not recs:
        raise Refused(f"{n}: {call} not at the stand-in ({said!r})")
    return said, recs[-1]


def t_wl_upload(o):
    """Both radios on their test calls, each one's upload on to a stand-in Wavelog of its own on this computer (profile
    7, its call; the files kept, put back; the test QSOs out of the logs after): a QSO by hand in USB (Q9TST) 'Wavelog:
    Q9TST uploaded' within 25 s, once, with its call, its time to the second, its band, SSB and the radio's call; again:
    'was already there', nothing more created. Each mode as ADIF 3.1.8 has it, logged with each app open: CW; PSK31 as
    PSK/PSK31; FT8; FT4, FT2, JS8 and JTTY as MFSK with their submode. An activation log (Field Ops' kind of log file,
    planted with a QSO of now): Send now sends it. Then an FT8 QSO made by the apps themselves (orch's ft8-qso: Auto,
    0.1 W into the cable, the two taking turns): each radio uploads its record of the other's test call, FT8"""
    res = {n: {} for n in o.r}
    mocks = {}
    try:
        H.test_calls(o)                     # the calls the QSOs carry, set before the stand-ins are made
        oa.close_both(o)
        oa.align(o, F_HOME, 2)
        with contextlib.ExitStack() as keep:
            for n, r in _both(o):
                own = nw._own_call(r)
                res[n]["own"] = own
                mocks[n] = nw._Wavelog(r, profiles=[(7, own)])
                keep.callback(mocks[n].close)
                keep.enter_context(nw._wl_bench(o, r, mocks[n], "7"))
            with o.step("a QSO by hand in USB: uploaded once with its fields; again: 'was already there'") as s:
                for n, r in o.r.items():
                    t0 = nw._log_qso(r, "Q9TST|59|57|Up")
                    said, rec = _uploaded(o, n, r, mocks[n], t0, "Q9TST")
                    ok = nw._rec_ok(rec, "Q9TST", res[n]["own"]) and rec.get("MODE") == "SSB" and \
                        rec.get("BAND", "").lower() == "20m"
                    t1 = nw._log_qso(r, "Q9TST|59|57|Up")
                    again = oa.wait_msg(r, t1, r"Wavelog: Q9TST was already there", 25)
                    n_created = sum(1 for _, _, x in mocks[n].created if x.get("CALL") == "Q9TST")
                    res[n]["ssb"] = {"said": said[:40], "fields": ok, "again": again[:50], "created": n_created}
                    if not ok or n_created != 1:
                        raise Refused(f"{n}: the hand QSO: {res[n]['ssb']} ({rec})")
                s.confirm(str({n: res[n]["ssb"] for n in o.r}))
            with o.step("each app's mode as ADIF 3.1.8: CW; PSK/PSK31; FT8; MFSK/FT4, MFSK/FT2, MFSK/JS8, MFSK/JTTY") as s:
                want = {}

                def log_now(call, what):
                    t0s = {n: nw._log_qso(r, f"{call}|59|59|{what}") for n, r in o.r.items()}
                    for n, r in o.r.items():
                        _, rec = _uploaded(o, n, r, mocks[n], t0s[n], call)
                        res[n].setdefault("modes", {})[call] = (rec.get("MODE"), rec.get("SUBMODE"))
                oa.align(o, F_CW, MODE["CW"])
                want["Q8TST"] = ("CW", None)
                log_now("Q8TST", "Cw")
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "remote3-wl-upload: each radio's apps on their own memory's dial (they hold it)"):
                    oa.open_both(o, APP_PSK, "PSK", same=False)
                    psk = {n: r.state.get("app") for n, r in o.r.items()}
                    log_now("Q7TST", "Psk")
                    oa.close_both(o)
                    H.ft8_both(o, F_FT8)
                    log_now("Q6TST", "Ft8")
                    for call, proto in (("Q5TST", "FT4"), ("Q4TST", "FT2")):
                        o.changing += 1
                        try:
                            for r in o.r.values():
                                p = r.ft8.get("proto")
                                r.send("ft8 mode")
                                r.wait("the protocol stepped", lambda r=r, p=p: r.ft8.get("proto") != p, 6)
                            for r in o.r.values():
                                bench.settled(r, still=1.0, timeout=6.0)
                        finally:
                            o.changing -= 1
                        if any(r.state.get("app") != proto for r in o.r.values()):
                            raise Refused(f"the FT8 apps not in {proto}: {[r.state.get('app') for r in o.r.values()]}")
                        log_now(call, proto)
                    for r in o.r.values():
                        r.send("ft8 mode")          # FT2 -> FT8 again: the app as found
                    time.sleep(2.0)
                    for r in o.r.values():
                        r.send("ft8 close")
                    o.apps_closed(F_HOME, 2)
                    oa.open_both(o, APP_JS8, "JS8", same=False)
                    log_now("Q3TST", "Js8")
                    oa.close_both(o)
                    oa.open_both(o, APP_JTTY, "JTTY", same=False)
                    log_now("Q0TST", "Jtty")
                    oa.close_both(o)
                oa.align(o, F_HOME, 2)
                for n in o.r:
                    w = dict(want, Q7TST=("PSK", psk[n]), Q6TST=("FT8", None), Q5TST=("MFSK", "FT4"),
                             Q4TST=("MFSK", "FT2"), Q3TST=("MFSK", "JS8"), Q0TST=("MFSK", "JTTY"))
                    if res[n]["modes"] != w:
                        raise Refused(f"{n}: the modes uploaded {res[n]['modes']} ({w} wanted)")
                s.confirm(str({n: res[n]["modes"] for n in o.r}))
            with o.step("an activation log planted with a QSO of now (Q9TST on 40 m LSB): Send now sends it") as s:
                for n, r in o.r.items():
                    when = time.gmtime()
                    rec = {"CALL": "Q9TST", "QSO_DATE": time.strftime("%Y%m%d", when),
                           "TIME_ON": time.strftime("%H%M%S", when), "BAND": "40m", "FREQ": "7.180000", "MODE": "SSB",
                           "RST_SENT": "59", "RST_RCVD": "59", "STATION_CALLSIGN": res[n]["own"]}
                    adif = "<ADIF_VER:5>3.1.8 <PROGCALL:10>GoldCorpHF <EOH>\n" + "".join(
                        f"<{k}:{len(v)}>{v} " for k, v in rec.items()) + "<EOR>\n"
                    path = f"/mnt/field/logs/Q9TST-BENCH-{rec['QSO_DATE']}.adi"
                    oa.ssh(r, f"echo {base64.b64encode(adif.encode()).decode()} | base64 -d > {path}")
                    line = nw._wl_sync(r)
                    got = [x for _, _, x in mocks[n].created if x.get("CALL") == "Q9TST" and
                           x.get("BAND", "").lower() == "40m"]
                    res[n]["activation"] = {"line": line[:60], "sent": bool(got)}
                    if not got:
                        raise Refused(f"{n}: the activation log's QSO not sent ({line!r})")
                s.confirm(str({n: res[n]["activation"] for n in o.r}))
            with o.step("an FT8 QSO by the apps (0.1 W into the cable, taking turns): both upload it, FT8") as s:
                ok, says, data = H.ft8_qso(o, H.A, H.B, "remote3-wl-upload ft8-qso")
                if not ok:
                    raise Refused(f"the FT8 QSO: {says}")
                for n, r in o.r.items():
                    other = H.TEST_CALLS[_other(n)]
                    nw._until_true(f"{n}: the FT8 QSO with {other} at the stand-in",
                                   lambda n=n, other=other: any(x.get("CALL") == other for _, _, x in mocks[n].created),
                                   30, 1.0)
                    rec = next(x for _, _, x in mocks[n].created if x.get("CALL") == other)
                    res[n]["ft8_qso"] = (rec.get("MODE"), rec.get("STATION_CALLSIGN"))
                    if rec.get("MODE") != "FT8" or rec.get("STATION_CALLSIGN", "").upper() != res[n]["own"]:
                        raise Refused(f"{n}: the FT8 QSO uploaded as {rec}")
                s.confirm(str({n: res[n]["ft8_qso"] for n in o.r}))
        return True, f"every kind of QSO uploaded to Wavelog on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.send("ft8 close")
            except OSError:
                pass
        o.roles = {H.A: "RX", H.B: "RX"}
        oa.home_both(o)


# ==== Funnel's TCI: the Panel's key for a session that may transmit (funnel-tci-audio-only, whole) ====

def t_funnel_key(o, s, l):
    """s's away keys made at home (the bench's TX session's and its no-TX session's; unpaired after, the paired
    browsers' file put back by a restart only if a line stayed), s armed at 0.1 W into the cable (l listening, its TCI
    audio recorded, the Watch): over Funnel (its header, X-Forwarded-For 203.0.113.5) TCI with the no-TX away key:
    greeted, its 'trx:0,true,tci;' answered trx:0,false and nothing keyed while it sends audio; with the TX away key:
    'trx:0,true,tci;' and its TX audio (a 1 kHz tone sent from here) key s, l hears the tone 15 dB over the quiet,
    trx:0,false unkeys it"""
    from remote_ws import Remote
    from tones import TciRx
    S, L = o.r[s], o.r[l]
    res = {}
    rx = None
    try:
        with _away_kept(o, s) as made:
            tok_tx = _away(S)
            made.append(tok_tx)
            c = nw._raw(S.host, _tok(S, "rx"))
            try:
                nw._role(c)
                tok_rx = _away(S, c)
            finally:
                c.close()
            made.append(tok_rx)
            rx = TciRx(L.host)

            def funnel_tci(tok):
                t = Remote(S.host, 50001, timeout=6, headers=FUNNEL)
                t.send(f"auth:{tok};")
                if "ready;" not in nw._texts(t, 2.5):
                    t.close()
                    raise Refused(f"{s}: TCI over Funnel not greeted after the away key")
                return t

            def body(watch):
                with o.step(f"{s}: over Funnel, the no-TX away key's start: trx:0,false, nothing keyed") as st:
                    t = funnel_tci(tok_rx)
                    try:
                        t0 = time.time()
                        t.send("trx:0,true,tci;")
                        feed = _Feeder(t, _tx_frames(1000, 0.3, 2.5))
                        ans = H.tci_wait(t, "trx:0,", 3)
                        time.sleep(2.5)
                        feed.stop()
                        t.send("trx:0,false;")
                        keyed = _keyed_since(S, t0)
                    finally:
                        t.close()
                    res["no_tx"] = {"answer": ans, "keyed": keyed}
                    if keyed:
                        S.stop()
                        raise Refused(f"{s} KEYED over Funnel for a session without TX")
                    if ans != "trx:0,false;":
                        raise Refused(f"{s}: the no-TX away key's start answered {ans!r}")
                    st.confirm(str(res["no_tx"]))
                with o.step(f"{s}: over Funnel, the TX away key's start and audio key it; {l} hears the tone; unkeyed") \
                        as st:
                    t = funnel_tci(tok_tx)
                    try:
                        q0 = time.time()
                        time.sleep(1.5)
                        q1 = time.time()
                        t.send("trx:0,true,tci;")
                        feed = _Feeder(t, _tx_frames(1000, 0.3, 5.0))
                        S.wait("on the air (over Funnel)", lambda: S.tx or watch.why, 5)
                        t_on = time.time()
                        time.sleep(3.0)
                        t_off = time.time()
                        feed.stop()
                        t.send("trx:0,false;")
                        S.wait("off the air", lambda: not S.tx, 4)
                    finally:
                        t.close()
                    if watch.why:
                        raise Refused(watch.why)
                    quiet = _tone_db(rx.audio(q0, q1)[0], 1000)
                    heard = _tone_db(rx.audio(t_on + 0.5, t_off)[0], 1000)
                    res["tx"] = {"quiet_db": quiet, "heard_db": heard, "secs": round(t_off - t_on, 1)}
                    if quiet is None or heard is None or heard - quiet < 15:
                        raise Refused(f"{l} did not hear the Funnel client's tone: {res['tx']}")
                    st.confirm(str(res["tx"]))
            H.over(o, s, l, F_HOME, 2, f"remote3-funnel-key {s}", body)
        return True, f"over Funnel TCI keys {s} with the Panel's audio for a TX session alone: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if rx is not None:
            rx.close()
        oa.home_both(o)


# ==== The VFO-Knob over TCI, the owner at the radio (tci-vfo-knob) ====

def t_tci_knob(o):
    """The VFO-Knob (AetherSDR's firmware) on the network set to the X6100's TCI (port 50001), worked by the owner at
    the radio, each step asked on both banners and waited for in the X6100's state: turning it moves the dial (control
    with TCI); its mode key changes the mode; its filter the filter's edges; its AGC the AGC; then the X6100 armed at
    0.1 W into the cable (the X6200 listening, its TCI audio recorded, the Watch): the knob's PTT held while the owner
    speaks keys the X6100 (Allow on the radio if it asks) and the X6200 hears it (300-2700 Hz 10 dB over the quiet).
    The knob's RX audio and meters are on the knob alone: LOOK, for the owner to judge"""
    H.owner_gate("hands", "the VFO-Knob on the network set to the X6100's TCI (50001), worked at the radio")
    from tones import TciRx
    n, other = H.A, H.B
    r = o.r[n]
    res = {}
    rx = None
    try:
        oa.align(o, F_HOME, 2)
        with nw._hands(o):
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED,
                              "agc": bench.STEPPED}, "remote3-tci-knob: the owner's VFO-Knob works the X6100"):
                with o.step(f"OWNER: the knob turned: {n}'s dial moved, control with TCI") as s:
                    f0 = int(r.state.get("freq", 0))
                    nw._owner_wait(o, "OWNER: TURN THE VFO-KNOB (TCI ON THE X6100) A FEW CLICKS",
                                   lambda: int(r.state.get("freq", 0)) != f0 and r.ctl_who == "tci", 900, [r])
                    res["tune"] = (f0, int(r.state.get("freq", 0)), r.ctl_who)
                    s.confirm(str(res["tune"]))
                for key, word, read in (("mode", "THE MODE", lambda: int(r.state.get("mode", -1))),
                                        ("filter", "THE FILTER", lambda: (r.state.get("flo"), r.state.get("fhi"))),
                                        ("agc", "THE AGC", lambda: int(r.state.get("agc", -1)))):
                    with o.step(f"OWNER: {word.lower()} changed on the knob: {n}'s {key} follows") as s:
                        v0 = read()
                        nw._owner_wait(o, f"OWNER: CHANGE {word} ON THE VFO-KNOB", lambda: read() != v0, 300, [r])
                        res[key] = (v0, read())
                        s.confirm(str(res[key]))
            r.take_control()
            oa.align(o, F_HOME, 2)
            rx = TciRx(o.r[other].host)

            def body(watch):
                with o.step(f"OWNER: the knob's PTT held while speaking: {n} keyed, {other} hears it") as s:
                    q0 = time.time()
                    time.sleep(1.5)
                    q1 = time.time()
                    nw._owner_wait(o, "OWNER: HOLD THE KNOB'S PTT AND SPEAK 3 S (ALLOW ON THE RADIO IF ASKED)",
                                   lambda: r.tx or watch.why, 600, [r], every=0.2)
                    t_on = time.time()
                    nw._owner_wait(o, "OWNER: LET GO OF THE PTT", lambda: (not r.tx) or watch.why, 30, [r], every=0.2)
                    t_off = time.time()
                    if watch.why:
                        raise Refused(watch.why)
                    quiet = _band_db(rx.audio(q0, q1)[0], 300, 2700)
                    heard = _band_db(rx.audio(t_on + 0.3, t_off)[0], 300, 2700)
                    res["ptt"] = {"secs": round(t_off - t_on, 1), "quiet_db": quiet, "heard_db": heard}
                    if quiet is None or heard is None or heard - quiet < 10:
                        raise Refused(f"{other} did not hear the knob's microphone: {res['ptt']}")
                    s.confirm(str(res["ptt"]))
            with nw._hands(o):
                H.over(o, n, other, F_HOME, 2, "remote3-tci-knob", body)
        return None, (f"the VFO-Knob tuned, set the mode, filter and AGC and keyed the {n} with its mic: {res}; its RX "
                      f"audio and meters on the knob are the owner's to judge"), res
    except CATCH as e:
        return False, str(e), res
    finally:
        if rx is not None:
            rx.close()
        oa.home_both(o)


# ==== The tests ====

COVERS = {
    "remote3-panel-state": (["panel-state-subscribe", "panel-spectrum-frames"], []),
    "remote3-panel-sets": (["panel-set-band", "panel-set-mode", "panel-set-step-zoom", "panel-filter-ssb-dig"], []),
    "remote3-panel-ft8": (["panel-app-holds-freq", "panel-ft8-mode-txfreq", "panel-ft8-open-close"], []),
    "remote3-panel-wefax": (["panel-wefax-cmds"], []),
    "remote3-panel-log": (["panel-log-qso", "panel-log-mode", "panel-logq-idempotent", "panel-logq-query"], []),
    "remote3-panel-clock": (["panel-clock-set-from-phone"], []),
    "remote3-panel-sound": (["panel-sound-tci"], []),
    "remote3-panel-open": (["panel-open-app", "panel-open-sentry", "panel-rxo-state"], []),
    "remote3-control": (["control-take-release"], []),
    "remote3-banner": (["bench-banner"], []),
    "remote3-screen-dark": (["screen-dark-panel-streams"], []),
    "remote3-tci-greeting": (["tci-greeting", "tci-queries-no-control"], []),
    "remote3-tci-throughput": (["tci-wifi-throughput"], []),
    "remote3-tci-wakes": (["tci-freq-wakes-screen"], []),
    "remote3-funnel": (["funnel-pairing-refused", "funnel-away-key", "funnel-sessions-via"], ["funnel-tci-audio-only"]),
    "remote3-wl-v2": (["wavelog-v2-token-refused"], []),
    "remote3-wl-show": (["wavelog-live-show-radio", "wavelog-cat-guard"], ["wavelog-tune-from-wavelog"]),
    "remote3-wl-queue": (["wavelog-offline-queue"], []),
    "remote3-wl-upload": (["wavelog-upload-qsos"], []),
    "remote3-tci-knob": (["tci-vfo-knob"], []),
    "remote3-tci-level x6100>x6200": (["tx-tci-transmit-level"], []),
}
for _s, _l in (("x6100", "x6200"), ("x6200", "x6100")):
    COVERS.update({
        f"remote3-panel-mic {_s}>{_l}": (["panel-mic-ptt"], []),
        f"remote3-ext-tune {_s}>{_l}": (["panel-ext-tune", "panel-tx-meters"], []),
        f"remote3-cwstop {_s}>{_l}": (["cw-stop-remote"], []),
        f"remote3-ft8-decodes {_s}>{_l}": (["panel-ft8-decodes"], []),
        f"remote3-tci-quiet {_s}>{_l}": (["tci-speaker-quiet-during-client-tx"], []),
        f"remote3-wl-tune {_s}>{_l}": (["wavelog-tune-from-wavelog"], []),
        f"remote3-funnel-key {_s}>{_l}": (["funnel-tci-audio-only"], []),
        f"remote3-rx-hold {_s}": ([], ["panel-rx-only-hold"]),
        f"remote3-rx-hold-atu {_s}": (["panel-rx-only-hold"], []),
        f"remote3-tci-ask-forget {_s}": (["tci-ask-forget"], []),
        f"remote3-bt-watchdog {_s}": ([], ["bt-tci-ptt-watchdog"]),
    })


def tests(Test, A, B):
    """orch's Test rows of this module"""
    def both_ways(name, what, fn, est):
        return [Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what, lambda o, s=s, l=l: fn(o, s, l), est)
                for s, l in ((A, B), (B, A))]

    def each(name, role_fmt, what, fn, est):
        return [Test(f"{name} {n}", role_fmt.format(N=n.upper(), O=(B if n == A else A).upper()), what,
                     lambda o, n=n: fn(o, n), est) for n in (A, B)]
    return [
        Test("remote3-panel-state", "both RX", "'panel 1': the state as JSON with every documented key, a new line on "
             "'set vol', the spectrum frames (0xFFFF, 16 + bins, centre on the dial, sequence, ~15/s, following the "
             "dial); 'panel 0' stops both", t_panel_state, 90),
        Test("remote3-panel-sets", "both RX", "BAND +1/-1 by each radio's band list, MODE 0-7 (SAM/WFM the X6200's "
             "alone), STEP with a knob detent, ZOOM with the frames' width, FILTER edges and presets in USB and USB-D, "
             "from the Panel on the classic screen", t_panel_sets, 240),
        Test("remote3-panel-ft8", "both RX", "'ft8 open' and close, the app's hold (lock 1/ulock 0, set freq refused, "
             "the user's LOCK kept as set), MODE FT8-FT4-FT2, TX Hz, 'ft8 bogus' refused", t_panel_ft8, 180),
        Test("remote3-panel-wefax", "both RX", "'wefax open', auto, cont, 'wefax foo' refused, close", t_panel_wefax, 60),
        Test("remote3-panel-log", "both RX", "'log' to the day's ADIF on the dial, view-only refused, the mode logged "
             "(CW, CW-R with SSTV, PSK31's, AM, none in USB-D away from FT8), logq's receipts, conflicts, logq? and "
             "the last 64, unknown after a restart (planned)", t_panel_log, 420),
        Test("remote3-panel-clock", "both RX", "the phone's clock refused while NTP keeps it, 'clk slow', 'err clk'; "
             "with ntpd stopped and the clock unsynced a phone 5 s ahead sets it and the RTC, said; put back, ntpd "
             "again", t_panel_clock, 360),
        Test("remote3-panel-sound", "both RX", "TCI as the Panel asks for 30 s in real time; the Panel's Sound in "
             "headless Chromium: its TCI frames flowing, the chip ok, no page error", t_panel_sound, 120),
        Test("remote3-panel-open", "both RX", "'open 113' (Cluster) and close; 'open sentry A-G', H (Airspace), I (the "
             "direction finder); close on the Sentry; rxo 0/1/0/1 with a no-TX session's control and the Sentry",
             t_panel_open, 240),
        Test("remote3-control", "both RX", "two operator sessions: control take and release, 'ctl' to every client, "
             "the other's set refused meanwhile", t_control, 60),
        Test("remote3-banner", "both RX", "'banner TEXT' across the screen (read on its picture), 'banner' clears, gone "
             "with its session, refused to a viewer", t_banner, 90),
        Test("remote3-screen-dark", "both RX", "Screen always off: dark, the remote still gets JPEG frames; the "
             "screensaver at 1 min never starts with the bench's sessions connected", t_screen_dark, 180),
        Test("remote3-tci-greeting", "both RX", "TCI's greeting in its order (sam,wfm the X6200's alone, vfo and "
             "modulation the state's); its questions answered with the state, control still the browser's",
             t_tci_greeting, 60),
        Test("remote3-tci-throughput", "both RX", "TCI over WiFi: 48 kHz float32 stereo 60 s in real time, 24 kHz "
             "int16 48 kB/s, a client that stops reading 8 s gets at most 2 s after it (dropped, not late)",
             t_tci_throughput, 300),
        Test("remote3-tci-wakes", "both RX", "a TCI dial change ends the screensaver, lights a screen dark after 1 min, "
             "and leaves Screen always off dark (the bench's link closed meanwhile, planned)", t_tci_wakes, 600),
        Test("remote3-funnel", "both RX", "'away' keys at home, replaced, refused from itself and unpaired; over Funnel "
             "(its header): nothing before the key, pairing refused, the address and 'via Funnel' listed; TCI over "
             "Funnel: the key first, a wrong key closed, a tune ignored, the Panel's audio; unpaired: all closed",
             t_funnel, 120),
        Test("remote3-wl-v2", "both RX", "a Wavelog API v2 token refused at Test connection, Load and Save, the file "
             "unchanged", t_wl_v2, 40),
        Test("remote3-wl-show", "both RX", "the live link's post (name, Hz, mode, W, key, cat_url), Radio name, split's "
             "frequency_rx, the 7 W cap with an app (PWR 8 W, nothing keyed); the tune's guards: Origin, Host, range, "
             "the preflight, New address, Tune off/on, Clear", t_wl_show, 300),
        Test("remote3-wl-queue", "both RX", "Wavelog's queue: unreachable then sent 5 min after, a minute after a start "
             "(planned restart), by Send now, with the next QSO; a QSO without a mode waits for the Logs page; a "
             "deleted one never goes", t_wl_queue, 900),
        Test("remote3-wl-upload", "both TX, one at a time", "every kind of QSO to Wavelog: by hand (uploaded once, "
             "'was already there'), CW, PSK/PSK31, FT8, MFSK/FT4, FT2, JS8, JTTY by their apps, an activation log, and "
             "an FT8 QSO by the apps at 0.1 W", t_wl_upload, 720),
        Test("remote3-tci-knob", "X6100 TX (the owner's VFO-Knob), X6200 RX", "the VFO-Knob over TCI worked by the "
             "owner: tune, mode, filter, AGC, its PTT and mic at 0.1 W (owner)", t_tci_knob, 1800),
        Test(f"remote3-tci-level {A}>{B}", f"{A.upper()} TX, {B.upper()} RX", "the X6100's TCI FT8 audio at 0.1 W and 1 "
             "W: four of four decoded, the meter levelled at 1 W, no hot start", t_tci_level, 300),
        *both_ways("remote3-panel-mic", "the Panel's Mic (a fake microphone) keys over TCI with the page's key and is "
                   "heard; Mic off, PTT keys the radio's own mic", t_panel_mic, 120),
        *both_ways("remote3-cwstop", "the keyer's long text at 0.1 W stopped 1.5 s in by 'cwstop' and by the "
                   "bench's stop: off within 1 s, nothing more keyed", t_cwstop, 90),
        *both_ways("remote3-ext-tune", "TUNE from the page at 0.5 W: tune/tune_s/tx, 't W SWR ALC' (none in RX), the "
                   "lease's end said, 'tune 0' at once", t_ext_tune, 90),
        *both_ways("remote3-ft8-decodes", "an FT8 CQ decoded to the page as 'ft8r' with every field, the last rows to "
                   "a page opened later", t_ft8_decodes, 120),
        *both_ways("remote3-tci-quiet", "a TCI client's over: tcim 1, the speaker and TX monitor quiet, back as before "
                   "after", t_tci_quiet, 90),
        *both_ways("remote3-wl-tune", "Tune from Wavelog: every mode, rounding, LOCK, range, mode XYZ, the CW Trainer's "
                   "mode hold, FT8's dial hold, refused while on the air", t_wl_tune, 240),
        *both_ways("remote3-funnel-key", "TCI over Funnel: the TX away key's audio keys and is heard, the no-TX away "
                   "key's start refused", t_funnel_key, 120),
        *each("remote3-rx-hold", "{N} TX (refused), {O} RX", "a no-TX session in control: rxo 1, its PTT, MSG, cwsend "
              "and FT8 call refused, the TX session's PTT refused, nothing keyed; released rxo 0",
              lambda o, n: t_rx_hold(o, n), 150),
        *each("remote3-rx-hold-atu", "{N} TX (refused), {O} RX", "the same with its ATU key held 2 s never keying the "
              "tuner's carrier (owner_ok_atu_tune)", t_rx_hold_atu, 170),
        *each("remote3-tci-ask-forget", "{N} TX (refused), {O} RX", "TCI's Allowed list: the admin's Forget for one, "
              "Settings' Forget all; the forgotten client asked again on its open connection and a new one, nothing "
              "keyed (restarts planned)", t_tci_ask_forget, 300),
        *each("remote3-bt-watchdog", "{N} TX, {O} RX", "a Bluetooth TCI client's TX ended 0.5 s after its audio, at "
              "once on a drop, 5 s after its pings went unanswered (bt)", t_bt_watchdog, 240),
    ]
