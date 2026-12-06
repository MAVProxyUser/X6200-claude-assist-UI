"""CAT, TCI, the SDR sticks, WSPR and the SWR scan: the features of features.json's cat, tci, sdr, app-wspr and
app-swrscan areas that had no test (2026-11-28), written against each feature's how_to_confirm and the code (cat.cpp,
btcat/btcat.c, tci_server.c, tools/rtlspec, dialog_wspr.c, wspr/, swrscan_window.c, radio.c).

Bluetooth CAT and TCI over Bluetooth (H.owner_gate "bt"): the other radio is the Bluetooth host. Its own BlueZ and
Python (AF_BLUETOOTH RFCOMM sockets: the radios' kernel makes no /dev/rfcomm) open the target's RFCOMM channel 1 (CI-V
through btcat) or 22 (TCI's WebSocket) through a small client copied to /tmp/bench_btcli.py (BTCLI). Unpaired first
(refused), then paired in the target's pairing window (btcat-ctl discoverable on; Just Works, bluetoothctl's own
NoInputNoOutput agent on the host), and the pairing removed from both after, /mnt/backups/bluetooth.tgz put back byte
for byte. USB CAT needs a USB host on the radio's CAT port: not here (partial).

WSPR and the SWR scan put the radio on the air by opening, so the remote never opens them: the owner does, at the
radio (H.owner_gate "hands": asked on both radios' banners, the test waiting on the radio's own state, the orc's
guard leaving that claim at the radio alone meanwhile). What they send goes out under the bench's gates (chain_gate,
radio_tx_gate, listener_gate, a Watch on both), WSPR at its own 0.1 W, the X6100's scan at its PWR 0.1 W, the
X6200's carrier at the 1 W its code holds; never the ATU's tune, never outside the amateur bands (a refusal is asked
for only just over a band's top, 14.360 or 29.710 MHz, as air qsy-out does). A WSPR beacon (111 s) and a scan (up to 45 s) are past
the Watch's 16 s: each waits on the owner's own file for it (owner_ok_wspr_tx, owner_ok_swr_scan), as orch_cable's
long key does, and the Watch then holds them to that. The Watch's stop is r.stop() (FT8, PTT, TUNE), which neither app
hears: _air closes the app at once when the Watch trips.

The SDR tests read the radios' own SDR daemon (x6x00-rtlspec: /tmp/rtlspec.log, its processes), lsusb, the remote's
state (sdr, bpre, bhz, ghz, gno, garm) and the screen. A test without the stick it needs fails saying so; a device the
owner has to plug (a HackRF, a bladeRF on the radio's HOST port) is "hands".

Every test ends with both radios on the Sentry's page A on the last frequency (oa.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import math
import os
import re
import socket
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets it)

MODE = oa.MODE                  # LSB 0, LSB-D 1, USB 2, USB-D 3, CW 4, CW-R 5, AM 6, NFM 7
F_TEST = 14200000
OUT_OF_BAND = 14360000          # just over 20 m's top (14.350): the refusals' frequency, as air qsy-out's
WSPR_NAMES = ("WSPR",)
SWR_NAMES = ("SWR Scan",)
HEAD_BOX = (0, 95, 800, 175)        # an app's head line under the frequency strip (WSPR's "Hop, RX only")
BT_SAVE = "/mnt/backups/bluetooth.tgz"      # btaudio-ctl save: the pairings kept on /mnt


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(o, n):
    return H.B if n == H.A else H.A


def _owner_file(name, what):
    """The owner's own word for one thing a test does past the bench's usual limits (orch_cable's owner_ok_* files)"""
    if not os.path.exists(os.path.join(bench.STATE, name)):
        raise Refused(f"needs the owner's word: {what} ({name} not there)")


def _banner_back(o):
    """Both radios' banners as the run has them (the test's name and role), after a test's own words there"""
    with o.st.lock:
        t = o.st.tests[o.st.cur] if o.st.cur is not None else None
    text = f"banner BENCH {t['name'].upper()} ({t['role'].upper()})"[:100] if t else "banner"
    for r in o.r.values():
        try:
            r.send(text)
        except OSError:
            pass


def _hands(o, r, text, what, cond, secs=240):
    """The owner's step at r: asked on both radios' banners and on the console, waited for until cond() holds (r's
    state, or anything it reads over SSH: polled here, outside r.lock), the orc's guard leaving the claim at the radio
    alone meanwhile (o.own_local); control the bench's again after"""
    o.st.ev(f"OWNER, at the {r.name}: {text}", "bad")
    o.own_local += 1
    try:
        for x in o.r.values():
            x.send(f"banner {('OWNER AT ' + r.name.upper() + ': ' + text).upper()}"[:100])
        end = time.time() + secs
        while not cond():
            if time.time() > end:
                raise Refused(f"{r.name}: {what} did not come within {secs:.0f} s of asking the owner")
            time.sleep(0.5)
    finally:
        o.own_local -= 1
        _banner_back(o)
        try:
            r.take_control(force=True)
        except (Refused, OSError) as e:
            o.st.ev(f"{r.name}: control not taken back after the owner's step: {e}", "bad")


def _cycle_s():
    """Seconds into WSPR's 2-minute cycle (from the even UTC minute)"""
    return time.time() % 120.0


def _wait_cycle(lo, hi, limit=130.0):
    """Until the WSPR cycle's second is within [lo, hi)"""
    end = time.time() + limit
    while not lo <= _cycle_s() < hi:
        if time.time() > end:
            raise Refused(f"the WSPR cycle never came to {lo}-{hi} s")
        time.sleep(0.2)


def _label(r, pattern):
    """The F key whose button text matches pattern now, and its text (one line)"""
    texts, _, _ = oa.fkeys(r)
    for i, t in enumerate(texts):
        if re.search(pattern, oa.flat(t), re.I):
            return f"F{i + 1}", oa.flat(t)
    return None, None


def _to_page(r, pattern, names, pages=4):
    """The app's page whose buttons include one like pattern (F1, the page key, steps them): its key and text"""
    for _ in range(pages + 1):
        k, t = _label(r, pattern)
        if k:
            return k, t
        texts, _, _ = oa.fkeys(r)
        if not texts[0].startswith("("):
            break
        oa.press(r, "F1", names, rest=0.6)
    raise Refused(f"{r.name}: no button like {pattern!r} on its pages ({[oa.flat(t) for t in oa.fkeys(r)[0]]})")


def _press_until(r, pattern, want, names, tries=10, rest=0.6):
    """The button like pattern pressed until its text matches want: the presses' texts"""
    seen = []
    for _ in range(tries):
        k, t = _to_page(r, pattern, names)
        seen.append(t)
        if re.search(want, t, re.I):
            return seen
        oa.press(r, k, names, rest=rest)
    k, t = _to_page(r, pattern, names)
    seen.append(t)
    if not re.search(want, t, re.I):
        raise Refused(f"{r.name}: {pattern!r} never read {want!r} ({seen})")
    return seen


@contextlib.contextmanager
def _air(o, label, sender, listener, gate_w, key_s=None, watch_w=None, rf_hz=None):
    """The gates for an over that an app sends (WSPR's beacon, the SWR scan, CAT's PTT from the classic screen): the
    cable's word, the sender's TX gate at its PWR (gate_w), the listener's supply, a Watch on both (watch_w: the power
    it should see; key_s: its longest key, past the usual 16 s only behind an owner's file). The Watch's stop reaches
    neither app (r.stop() is FT8, PTT, TUNE): the sender's app is closed the moment it trips. Yields the Watch"""
    S, L = o.r[sender], o.r[listener]
    _, total = bench.chain_gate(o.c, "radios")
    bench.radio_tx_gate(S, o.c, gate_w, rf_hz=rf_hz)
    bench.listener_gate(L)
    c = o.c
    if key_s:
        c = dict(o.c)
        c["limits"] = dict(o.c["limits"], max_key_s=float(key_s))
    ww = watch_w or gate_w
    watch = bench.Watch([S, L], c, expect_dbm=10 * math.log10(ww * 1000) - total, listener=L, w=ww, label=label)
    done = threading.Event()

    def closer():
        while not done.is_set():
            if watch.why:
                S.send("close")
                return
            time.sleep(0.05)
    threading.Thread(target=closer, daemon=True).start()
    o.roles = {sender: "TX", listener: "RX"}
    bench.tx_log({"who": sender, "f": int(S.state.get("freq", 0)), "w": ww, "what": f"orch: {label}"})
    try:
        yield watch
    finally:
        done.set()
        watch.close()
        if S.tx:
            S.send("close")
            try:
                S.wait("off the air", lambda: not S.tx, 5)
            except Refused as e:
                o.st.ev(f"{sender}: {e}", "bad")
        for r in (S, L):
            r.stop()
        o.roles = {H.A: "RX", H.B: "RX"}
    if watch.why:
        raise Refused(f"the watch stopped the over: {watch.why}")


def _t_frames(r, t0, t1=None):
    import orch_cable as oc
    return oc.t_frames(r, t0, t1)


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


def _keyed_since(r, t0):
    with r.lock:
        return any(on for t, on in r.tx_hist if t >= t0) or bool(r.tx)


# ==== Bluetooth: the other radio as the host ====

BTCLI = r'''
import base64, json, os, select, socket, sys, time

def out(**k):
    sys.stdout.write(json.dumps(k) + "\n")
    sys.stdout.flush()

def connect(addr, ch, tmo=20):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    s.settimeout(tmo)
    s.connect((addr, int(ch)))
    s.settimeout(None)
    return s

def probe(addr, ch):
    try:
        s = connect(addr, ch)
    except OSError as e:
        out(probe="refused", errno=e.errno, why=str(e))
        return
    r, _, _ = select.select([s], [], [], 2.0)
    if r:
        try:
            d = s.recv(64)
        except OSError as e:
            out(probe="refused", errno=e.errno, why="after connect: " + str(e))
            return
        if not d:
            out(probe="refused", errno=0, why="closed by the radio at once")
            return
    out(probe="ok")
    s.close()

def civ(addr, ch):
    s = connect(addr, ch)
    out(up=1)
    buf = b""
    while True:
        r, _, _ = select.select([s, sys.stdin], [], [], 0.5)
        if s in r:
            d = s.recv(1024)
            if not d:
                out(closed="by the radio")
                return
            buf += d
            while True:
                i = buf.find(b"\xfe\xfe")
                if i < 0:
                    buf = buf[-1:]
                    break
                j = buf.find(b"\xfd", i + 2)
                if j < 0:
                    buf = buf[i:]
                    break
                fr, buf = buf[i:j + 1], buf[j + 1:]
                while fr[2:3] == b"\xfe":
                    fr = fr[1:]
                out(rx=fr.hex())
        if sys.stdin in r:
            line = sys.stdin.readline()
            if not line:
                break
            cmd, _, arg = line.strip().partition(" ")
            if cmd == "tx":
                s.sendall(bytes.fromhex(arg))
                out(tx=arg)
            elif cmd == "close":
                break
    s.close()
    out(closed="asked")

def ws_frame(op, data):
    m = os.urandom(4)
    n = len(data)
    h = bytes([0x80 | op])
    h += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, "big")
    return h + m + bytes(b ^ m[i % 4] for i, b in enumerate(data))

def tci(addr, ch):
    s = connect(addr, ch)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET / HTTP/1.1\r\nHost: radio\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    got = b""
    while b"\r\n\r\n" not in got:
        d = s.recv(4096)
        if not d:
            out(closed="during the upgrade", head=got[:120].decode("latin1"))
            return
        got += d
    head, buf = got.split(b"\r\n\r\n", 1)
    out(up=head.split(b"\r\n", 1)[0].decode("latin1"))
    muted, nbin = False, 0
    while True:
        r, _, _ = select.select([s, sys.stdin], [], [], 0.5)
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
                elif op == 2:
                    nbin += 1
                    if nbin % 50 == 1:
                        out(binary=nbin)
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
            elif cmd == "mute":
                muted = True
                out(muted=1)
            elif cmd == "close":
                break
    s.close()
    out(closed="asked")

try:
    {"probe": probe, "civ": civ, "tci": tci}[sys.argv[1]](sys.argv[2], sys.argv[3])
except OSError as e:
    out(closed="error: " + str(e), errno=e.errno)
'''


def _bt_script(r):
    bench.ssh(r.host, "cat > /tmp/bench_btcli.py", input=BTCLI, timeout=30)


def _bt_addr(r):
    out = oa.ssh(r, "bluetoothctl list 2>/dev/null; true", 20)
    m = re.search(r"Controller\s+([0-9A-F:]{17})", out, re.I)
    if not m:
        raise Refused(f"{r.name}: no Bluetooth controller in 'bluetoothctl list' (adapter off?)")
    return m.group(1).upper()


def _bt_paired(r, addr):
    return "Paired: yes" in oa.ssh(r, f"bluetoothctl info {addr} 2>/dev/null; true", 20)


def _bt_probe(hr, addr, ch):
    out = oa.ssh(hr, f"python3 /tmp/bench_btcli.py probe {addr} {ch} 2>&1; true", 60).strip().splitlines()
    try:
        return json.loads(out[-1])
    except (IndexError, ValueError):
        return {"probe": "?", "why": " ".join(out)[-160:]}


class _BtLink:
    """An RFCOMM link from the host radio to the target, held by BTCLI in a background SSH: the lines it prints, each
    with when it came here"""

    def __init__(self, hr, mode, addr, ch, up_s=25.0):
        self.lines, self.lock = [], threading.Lock()
        self.p = subprocess.Popen(["ssh", "-4", "-T", "-o", "BatchMode=yes", f"root@{hr.host}",
                                   f"python3 -u /tmp/bench_btcli.py {mode} {addr} {ch}"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()
        if not self.wait(lambda d: "up" in d or "closed" in d, up_s):
            self.close()
            raise Refused(f"{hr.name}: the RFCOMM link to channel {ch} did not come up ({self.tail()})")
        if self.closed():
            raise Refused(f"{hr.name}: the RFCOMM link to channel {ch}: {self.tail()}")

    def _read(self):
        for line in self.p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                d = {"noise": line.strip()[:200]}
            with self.lock:
                self.lines.append((time.time(), d))

    def since(self, t0):
        with self.lock:
            return [(t, d) for t, d in self.lines if t >= t0]

    def wait(self, pred, secs, t0=0.0):
        end = time.time() + secs
        while time.time() < end:
            if any(pred(d) for _, d in self.since(t0)):
                return True
            time.sleep(0.05)
        return False

    def closed(self, t0=0.0):
        return any("closed" in d for _, d in self.since(t0))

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


@contextlib.contextmanager
def _bt_pairing(o, host, tgt, res, check_unpaired=True):
    """The host radio paired with the target in its pairing window, after the unpaired host was refused on channels 1
    and 22 (res gets what each said); the pairing removed from both after (a pairing from before the test is the
    owner's: left, and the refusal then not seen), the window closed, bluetooth.tgz put back. Yields (target's address,
    host's address)"""
    hr, tr = o.r[host], o.r[tgt]
    _bt_script(hr)
    a_t, a_h = _bt_addr(tr), _bt_addr(hr)
    was = _bt_paired(hr, a_t)
    res["paired_before"] = was
    with oa.file_kept(hr, BT_SAVE), oa.file_kept(tr, BT_SAVE):
        try:
            if not was and check_unpaired:
                for ch in (1, 22):
                    got = _bt_probe(hr, a_t, ch)
                    res[f"unpaired_ch{ch}"] = got
                    if got.get("probe") == "ok":
                        raise Refused(f"{tgt}: an unpaired {host} opened RFCOMM channel {ch}: {got}")
            if not was:
                oa.ssh(tr, "/usr/sbin/btcat-ctl discoverable on >/dev/null 2>&1; true")
                out = oa.ssh(hr, "( echo 'agent NoInputNoOutput'; echo 'scan on'; sleep 12; "
                                 f"echo 'pair {a_t}'; sleep 18; echo 'scan off'; echo quit ) | bluetoothctl 2>&1 | "
                                 "tail -25; true", 90)
                res["pair_said"] = [x for x in out.splitlines() if re.search(r"pair|fail|error", x, re.I)][-4:]
                if not _bt_paired(hr, a_t):
                    raise Refused(f"{host} did not pair with {tgt} in its window: {res['pair_said']}")
            yield a_t, a_h
        finally:
            if not was:
                for r, a in ((hr, a_t), (tr, a_h)):
                    try:
                        oa.ssh(r, f"bluetoothctl remove {a} >/dev/null 2>&1; true", 20)
                    except (Refused, OSError, subprocess.SubprocessError) as e:
                        o.st.ev(f"{r.name}: the bench's pairing not removed: {e}", "bad")
                try:
                    oa.ssh(tr, "/usr/sbin/btcat-ctl discoverable off >/dev/null 2>&1; true", 30)
                except (Refused, OSError, subprocess.SubprocessError):
                    pass


# ---- CI-V ----

CI_MODE = {0: "00", 1: "00", 2: "01", 3: "01", 4: "03", 5: "07", 6: "02", 7: "05"}     # x_mode_2_ci_mode


def _bcd_le(v, nbytes):
    """cat.cpp to_bcd: the lowest two digits first"""
    s = f"{int(v):0{nbytes * 2}d}"
    return "".join(reversed([s[i:i + 2] for i in range(0, len(s), 2)]))


def _from_bcd_le(h):
    return int("".join(reversed([h[i:i + 2] for i in range(0, len(h), 2)])))


def _bcd_be(v):
    """cat.cpp to_bcd_be of a 0-255 level: two bytes, '0128'"""
    return f"{int(v):04d}"


class _Civ:
    """CI-V over a link: each request answered (the GUI's own echo skipped: dst A4 from E0), the transceive frames
    (dst 00) kept apart"""

    def __init__(self, link):
        self.link = link

    def ask(self, body, wait=1.5):
        t0 = time.time()
        self.link.send(f"tx fefea4e0{body}fd")
        end = t0 + wait
        while time.time() < end:
            for _, d in self.link.since(t0):
                fr = d.get("rx", "")
                if fr.startswith("fefee0a4"):
                    return fr[8:-2]
            time.sleep(0.03)
        return None

    def notices(self, t0):
        return [d["rx"][8:-2] for _, d in self.link.since(t0) if d.get("rx", "").startswith("fefe00a4")]


def _civ_ok(ans, body):
    """A set answered OK: FB, or (the levels, cat.cpp C_CTL_LVL) its own frame back"""
    return ans in ("fb", body)


def _civ_suite(o, n, r, civ):
    """Every CI-V command of the manual's table and the code, on n's classic screen: each answer against n's own
    state; what each changed put back. [(what, ok, said)]"""
    rows = []

    def chk(what, ok, said):
        rows.append((what, bool(ok), said))

    def st(k):
        return r.state.get(k)

    def wait(k, v, secs=3.0):
        try:
            r.wait(f"{k} {v}", lambda: r.state.get(k) == v, secs)
            return True
        except Refused:
            return False

    # 19 00, 03, 04
    a = civ.ask("1900")
    chk("19 00 the ID A4", a == "1900a4", a)
    a = civ.ask("03")
    chk("03 the frequency", a is not None and a[:2] == "03" and _from_bcd_le(a[2:12]) == int(st("freq")),
        f"{a} / state {st('freq')}")
    a = civ.ask("04")
    chk("04 the mode", a is not None and a[2:4] == CI_MODE.get(int(st("mode")), "??"), f"{a} / state mode {st('mode')}")
    # 05, 06
    a = civ.ask("05" + _bcd_le(14074000, 5))
    chk("05 14.074.000", a == "fb" and wait("freq", 14074000), f"{a} / {st('freq')}")
    for ci, m in (("00", 0), ("01", 2), ("02", 6), ("03", 4), ("05", 7), ("07", 5), ("01", 2)):
        a = civ.ask("06" + ci)
        chk(f"06 {ci}", a == "fb" and wait("mode", m), f"{a} / mode {st('mode')}")
    # transceive: the remote's dial, mode and VFO changes told unasked
    t0 = time.time()
    r.send("set freq 14075000")
    time.sleep(1.5)
    want = "00" + _bcd_le(14075000, 5)
    got = civ.notices(t0)
    chk("transceive 00 on a dial change", want in got, got[-3:])
    t0 = time.time()
    r.send("set mode 3")
    time.sleep(1.5)
    got = civ.notices(t0)
    chk("transceive 01 on a mode change", "0101" in got, got[-3:])
    r.send("set mode 2")
    time.sleep(0.8)
    t0 = time.time()
    v0 = int(st("vfo") or 0)
    r.send("set vfo 1")
    time.sleep(1.5)
    got = civ.notices(t0)
    chk("transceive 07 on a VFO change", f"07{1 - v0:02d}" in got, got[-3:])
    r.send("set vfo 1")
    wait("vfo", v0)
    # 07: read, B, A, B=other freq, swap, A=B; 25 and 26 between
    a = civ.ask("07")
    chk("07 read", a == f"07{int(st('vfo') or 0):02d}", a)
    a = civ.ask("0701")
    chk("07 01 VFO B", a == "fb" and wait("vfo", 1), f"{a} / vfo {st('vfo')}")
    civ.ask("05" + _bcd_le(14100000, 5))
    wait("freq", 14100000)
    a = civ.ask("0700")
    chk("07 00 VFO A", a == "fb" and wait("vfo", 0), f"{a} / vfo {st('vfo')}")
    civ.ask("05" + _bcd_le(14074000, 5))
    wait("freq", 14074000)
    a = civ.ask("2500")
    chk("25 00 the selected VFO", a is not None and a[:4] == "2500" and _from_bcd_le(a[4:14]) == 14074000, a)
    a = civ.ask("2501")
    chk("25 01 the other VFO", a is not None and a[:4] == "2501" and _from_bcd_le(a[4:14]) == 14100000, a)
    a = civ.ask("2600")
    chk("26 00 mode and data", a == "2600" + CI_MODE[2] + "0001", a)
    a = civ.ask("07b0")
    chk("07 B0 swap: B's 14.100 shown", a == "fb" and wait("vfo", 1) and wait("freq", 14100000),
        f"{a} / vfo {st('vfo')} {st('freq')}")
    civ.ask("07b0")
    wait("vfo", 0)
    a = civ.ask("07a0")
    a2 = civ.ask("2501")
    chk("07 A0 A=B", a == "fb" and a2 is not None and _from_bcd_le(a2[4:14]) == int(st("freq")), f"{a} / {a2}")
    # 0F split, 10 step, 11 attenuator
    a = civ.ask("0f01")
    chk("0F 01 split on", a == "fb" and wait("split", 1), f"{a} / split {st('split')}")
    a = civ.ask("0f")
    chk("0F read", a == "0f01", a)
    a = civ.ask("0f00")
    chk("0F 00 split off", a == "fb" and wait("split", 0), f"{a} / split {st('split')}")
    step0 = st("step")
    a = civ.ask("1003")
    chk("10 03 step 1 kHz", a == "fb" and wait("step", 1000), f"{a} / step {st('step')}")
    a = civ.ask("10")
    chk("10 read", a == "1003", a)
    if step0 is not None:
        r.send(f"set step {step0}")
    a = civ.ask("1120")
    chk("11 20 the attenuator on (Icom's 20 dB)", a == "fb" and wait("att", 1), f"{a} / att {st('att')}")
    a = civ.ask("11")
    chk("11 read", a == "1120", a)
    a = civ.ask("1100")
    chk("11 00 off", a == "fb" and wait("att", 0), f"{a} / att {st('att')}")
    # 14 levels
    vol0, rfg0, sql0, kt0 = st("vol"), st("rfg"), st("sql"), st("kt")
    try:
        body = "1401" + _bcd_be(128)
        a = civ.ask(body)
        time.sleep(0.6)
        a2 = civ.ask("1401")
        chk("14 01 volume half", _civ_ok(a, body) and a2 is not None and abs(int(a2[4:8]) - 128) <= 6 and
            int(st("vol") or 0) > 0, f"{a} / read {a2} / vol {st('vol')}")
        body = "1402" + _bcd_be(128)
        a = civ.ask(body)
        chk("14 02 RF gain 50", _civ_ok(a, body) and wait("rfg", 50), f"{a} / rfg {st('rfg')}")
        body = "1403" + _bcd_be(51)
        a = civ.ask(body)
        chk("14 03 squelch 20", _civ_ok(a, body) and wait("sql", 20), f"{a} / sql {st('sql')}")
        body = "1409" + _bcd_be(128)
        a = civ.ask(body)
        a2 = civ.ask("1409")
        chk("14 09 CW pitch 600 Hz", _civ_ok(a, body) and wait("kt", 600) and a2 == "1409" + _bcd_be(127),
            f"{a} / kt {st('kt')} / read {a2}")
        a = civ.ask("1415")
        chk("14 15 monitor level read", a is not None and a[:4] == "1415" and len(a) == 8, a)
    finally:
        bench.ensure(r, {"vol": int(vol0 or 0), "rfg": int(rfg0 or 100), "sql": int(sql0 or 0)})
        if kt0:
            r.send(f"set kt {kt0}")
    # 14 0A the power: the top asked with the transmitter idle, PWR put back at once
    p0 = r.pwr()
    if r.tx:
        chk("14 0A power", False, "on the air: not asked")
    else:
        top = 8.0 if r.name == "x6200" else 10.0
        body = "140a" + _bcd_be(255)
        try:
            a = civ.ask(body)
            ok = False
            try:
                r.wait(f"pwr {top}", lambda: abs(r.pwr() - top) < 0.05, 3)
                ok = True
            except Refused:
                pass
            got_w = r.pwr()
        finally:
            bench.ensure(r, {"pwr": p0})
        chk(f"14 0A 255: PWR {top:g} W at most", _civ_ok(a, body) and ok, f"{a} / pwr {got_w}")
    # 15 meters in RX: 0 for TX's three
    a = civ.ask("1502")
    chk("15 02 S-meter", a is not None and a[:4] == "1502" and 0 < int(a[4:8]) < 255, a)
    for sub in ("11", "12", "13"):
        a = civ.ask("15" + sub)
        chk(f"15 {sub} in RX: 0", a == f"15{sub}0000", a)
    # 16 functions
    for sub, key in (("02", "pre"), ("22", "nb"), ("40", "nr")):
        v0 = st(key)
        a = civ.ask(f"16{sub}01")
        ok = a == "fb" and wait(key, 1)
        a2 = civ.ask(f"16{sub}")
        civ.ask(f"16{sub}00")
        wait(key, 0)
        chk(f"16 {sub} {key}", ok and a2 == f"16{sub}01", f"{a} / read {a2}")
        if v0:
            r.send(f"set {key} {v0}")
    for sub in ("44", "46"):
        a = civ.ask(f"16{sub}")
        a1 = civ.ask(f"16{sub}01")
        a2 = civ.ask(f"16{sub}")
        chk(f"16 {sub} always off", a == f"16{sub}00" and a1 == "fb" and a2 == f"16{sub}00", f"{a} / {a1} / {a2}")
    # 1A band, filter width, data mode
    a = civ.ask("1a0105")
    chk("1A 01 05 the 20 m band's centre", a == "fb" and wait("freq", 14200000), f"{a} / {st('freq')}")
    a = civ.ask("1a01")
    chk("1A 01 read", a == "1a010502", a)
    bw = int(st("fhi") or 0) - int(st("flo") or 0)
    idx = (bw - 25) // 50 if bw <= 500 else (bw - 50) // 100 + 5
    a = civ.ask("1a03")
    chk("1A 03 the filter's width index", a == f"1a03{idx // 10:x}{idx % 10:x}", f"{a} / width {bw} Hz: {idx}")
    a = civ.ask("1a060101")
    chk("1A 06 01 in USB: USB-D", a == "fb" and wait("mode", 3), f"{a} / mode {st('mode')}")
    a = civ.ask("1a06")
    chk("1A 06 read", a == "1a060101", a)
    civ.ask("1a060000")
    chk("1A 06 00: USB again", wait("mode", 2), f"mode {st('mode')}")
    # 21 RIT, XIT
    a = civ.ask("2100" + _bcd_le(500, 2) + "00")
    chk("21 00 RIT +500", a == "fb" and wait("rit", 500), f"{a} / rit {st('rit')}")
    a = civ.ask("2100")
    chk("21 00 read", a == "2100" + _bcd_le(500, 2) + "00", a)
    a = civ.ask("2101")
    chk("21 01 read: on", a == "210101", a)
    a = civ.ask("210100")
    chk("21 01 00 RIT off", a == "fb" and wait("rit", 0), f"{a} / rit {st('rit')}")
    a = civ.ask("2102")
    chk("21 02 read: off", a == "210200", a)
    a = civ.ask("210201")
    chk("21 02 01 XIT on: " + ("FA (no XIT in its base)" if r.name == "x6200" else "FB"),
        a == ("fa" if r.name == "x6200" else "fb"), a)
    civ.ask("210200")
    # 27 scope
    for sub, want in (("10", "271001"), ("11", "271100"), ("14", "27140000"), ("19", "271900000000")):
        a = civ.ask("27" + sub)
        chk(f"27 {sub}", a == want, a)
    z0 = st("zoom")
    a = civ.ask("271500" + _bcd_le(25000, 5))
    ok = a == "fb" and wait("zoom", 2)
    a2 = civ.ask("2715")
    chk("27 15 half span 25 kHz: zoom 2", ok and a2 is not None and _from_bcd_le(a2[6:16]) == 25000,
        f"{a} / zoom {st('zoom')} / read {a2}")
    if z0 is not None:
        r.send(f"set zoom {z0}")
    # anything else
    a = civ.ask("1e")
    chk("1E: FA", a == "fa", a)
    return rows


def t_btcat_civ(o, tgt):
    """tgt's Bluetooth CAT with the other radio as the host (H.owner_gate bt): the unpaired host refused on RFCOMM
    channels 1 and 22; tgt's SDP has the Serial Port on channel 1 (0x1101) and GoldCorpHF TCI on 22, its alias its
    model, the name the host sees; paired in its window, channel 1 answers 19 00 with A4 and /tmp/btcat.clients says 1;
    then every CI-V command against tgt's state on its classic screen; the link closed: 0 clients; unpaired after"""
    H.owner_gate("bt", f"the other radio paired with the {tgt} over Bluetooth as its CAT host, removed after")
    host = _other(o, tgt)
    R = o.r[tgt]
    res = {}
    link = None
    try:
        with o.step(f"{tgt}: its alias and SDP records") as s:
            alias = re.search(r"Alias:\s*(\S+)", oa.ssh(R, "bluetoothctl show 2>/dev/null; true", 20))
            sdp = oa.ssh(R, "sdptool browse local 2>/dev/null; true", 30)
            spp = re.search(r"Service Name: Serial Port.*?Channel: (\d+)", sdp, re.S)
            tcis = re.search(r"Service Name: GoldCorpHF TCI.*?Channel: (\d+)", sdp, re.S)
            res.update(alias=alias and alias.group(1), spp=spp and spp.group(1), tci=tcis and tcis.group(1))
            if not alias or alias.group(1).upper() != tgt.upper():
                raise Refused(f"{tgt}: its Bluetooth alias reads {res['alias']!r}, not its model")
            if not spp or spp.group(1) != "1" or "0x1101" not in sdp:
                raise Refused(f"{tgt}: no Serial Port (0x1101) on RFCOMM channel 1 in its SDP ({res['spp']})")
            if not tcis or tcis.group(1) != "22":
                raise Refused(f"{tgt}: no GoldCorpHF TCI on channel 22 in its SDP ({res['tci']})")
            s.confirm(f"alias {res['alias']}, SPP channel 1, TCI channel 22")
        with _bt_pairing(o, host, tgt, res) as (a_t, a_h):
            with o.step(f"{host} paired: the name it sees, channel 1 up, 19 00 answered A4, one client") as s:
                seen = re.search(r"Name:\s*(\S+)", oa.ssh(o.r[host], f"bluetoothctl info {a_t}; true", 20))
                res["name_seen"] = seen and seen.group(1)
                link = _BtLink(o.r[host], "civ", a_t, 1)
                civ = _Civ(link)
                a = civ.ask("1900", 2.5)
                time.sleep(0.8)
                clients = oa.ssh(R, "cat /tmp/btcat.clients 2>/dev/null; true").strip()
                res.update(id=a, clients=clients)
                if res["name_seen"] is None or res["name_seen"].upper() != tgt.upper():
                    raise Refused(f"{host} sees {tgt} named {res['name_seen']!r}, not its model")
                if a != "1900a4":
                    raise Refused(f"{tgt}: 19 00 over Bluetooth answered {a!r} (link {link.tail()})")
                if clients != "1":
                    raise Refused(f"{tgt}: /tmp/btcat.clients reads {clients!r} with one Bluetooth client")
                s.confirm(f"named {res['name_seen']}, ID A4, clients 1")
            with o.step(f"{tgt} on its classic screen: every CI-V command against its state") as s:
                import orch_cable as oc
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 f"btcat-civ {tgt}: CI-V over Bluetooth sets the {tgt} alone, the {host} its host"):
                    oc.classic(R)
                    bench.ensure(R, {"freq": 14074000, "mode": 2, "split": 0, "vfo": 0, "rit": 0})
                    rows = _civ_suite(o, tgt, R, civ)
                    oa.home_both(o)
                bad = [f"{w}: {said}" for w, ok, said in rows if not ok]
                res["civ"] = {w: said for w, _, said in rows}
                res["civ_failed"] = bad
                if bad:
                    raise Refused(f"{tgt}: {len(bad)} of {len(rows)} CI-V checks failed: " + "; ".join(bad[:8]))
                s.confirm(f"{len(rows)} CI-V checks")
            with o.step(f"the link closed: {tgt}'s clients 0") as s:
                link.close()
                link = None
                time.sleep(1.5)
                res["clients_after"] = oa.ssh(R, "cat /tmp/btcat.clients 2>/dev/null; true").strip()
                if res["clients_after"] != "0":
                    raise Refused(f"{tgt}: /tmp/btcat.clients reads {res['clients_after']!r} after the client left")
                s.confirm("0")
        return True, f"{tgt}'s Bluetooth CAT from the {host}: refused unpaired, paired, {len(res['civ'])} CI-V checks " \
                     f"passed", res
    except Refused as e:
        return False, str(e), res
    finally:
        if link is not None:
            link.close()
        oa.home_both(o)


def t_civ_ptt(o, tgt):
    """CI-V 1C 00 over Bluetooth (H.owner_gate bt, the other radio the host and the listener): refused (FA) with tgt's
    transmitter locked on the Sentry, refused on 14.360 MHz from its classic screen (outside the bands), its meters 0 in
    RX; then on 29.600 FM at 0.1 W, armed (over()): FB and on the air, 1C 00 reads 1, 15 11 power, 15 12 SWR under 1.5
    over the pads, 15 13 ALC; 1C 00 00: off the air within a second"""
    H.owner_gate("bt", f"the other radio paired with the {tgt} over Bluetooth as its CAT host, removed after")
    host = _other(o, tgt)
    R = o.r[tgt]
    res = {}
    link = None
    try:
        with _bt_pairing(o, host, tgt, res, check_unpaired=False) as (a_t, a_h):
            link = _BtLink(o.r[host], "civ", a_t, 1)
            civ = _Civ(link)
            with o.step(f"{tgt}'s transmitter locked (page G): 1C 00 01 refused, nothing keyed") as s:
                o.both_page("G")
                oa.align(o, F_TEST, 2)          # G tunes each radio to its own channel: both on one dial again
                if R.state.get("rxo") != 1:
                    raise Refused(f"{tgt}: its transmitter not locked on G (rxo {R.state.get('rxo')})")
                t0 = time.time()
                a = civ.ask("1c0001")
                time.sleep(1.5)
                civ.ask("1c0000")
                res["locked"] = a
                if a != "fa" or _keyed_since(R, t0):
                    raise Refused(f"{tgt}: 1C 00 01 with TX locked answered {a!r}, keyed {_keyed_since(R, t0)}")
                for sub in ("11", "12"):
                    a2 = civ.ask("15" + sub)
                    if a2 != f"15{sub}0000":
                        raise Refused(f"{tgt}: 15 {sub} in RX answered {a2!r}, not 0")
                s.confirm("FA, nothing keyed; 15 11 and 15 12 read 0")
            with o.step(f"{tgt} on its classic screen on {OUT_OF_BAND / 1e6:.3f} MHz: 1C 00 01 refused") as s:
                import orch_cable as oc
                if str(oa.cfg(R, "tx_outside_bands")) != "0":
                    raise Refused(f"{tgt}: TX outside the bands is on: no PTT tried there")
                o.both({"freq": OUT_OF_BAND, "mode": 2})
                oc.classic(R)
                t0 = time.time()
                a = civ.ask("1c0001")
                time.sleep(2.0)
                civ.ask("1c0000")
                a2 = civ.ask("1c00")
                res["out_of_band"] = (a, a2)
                if a != "fa" or _keyed_since(R, t0) or a2 != "1c0000":
                    raise Refused(f"{tgt}: 1C 00 01 on {OUT_OF_BAND} answered {a!r} (read {a2!r}), keyed "
                                  f"{_keyed_since(R, t0)}")
                oa.home_both(o)
                s.confirm("FA, read 00, nothing keyed")
            got = {}

            def body(watch):
                with o.step(f"{tgt} keyed by 1C 00 01: FB, on the air; its meters; 1C 00 00 off") as s:
                    t0 = time.time()
                    a = civ.ask("1c0001")
                    try:
                        R.wait("on the air", lambda: R.tx or watch.why, 3)
                        time.sleep(1.5)
                        got["read"] = civ.ask("1c00")
                        got["pwr"], got["swr"], got["alc"] = civ.ask("1511"), civ.ask("1512"), civ.ask("1513")
                    finally:
                        t1 = time.time()
                        got["off"] = civ.ask("1c0000")
                    R.wait("off the air", lambda: not R.tx, 2)
                    got["off_s"] = round(time.time() - t1, 2)
                    got["on"] = a
                    w = [x[1] for x in _t_frames(R, t0, t1)]
                    got["watts"] = _median(w)
                    if a != "1c00fb" or got["read"] != "1c0001":
                        raise Refused(f"{tgt}: 1C 00 01 answered {a!r}, read {got['read']!r}")
                    if got["off"] != "1c00fb" or got["off_s"] > 1.0:
                        raise Refused(f"{tgt}: 1C 00 00 answered {got['off']!r}, off the air {got['off_s']} s after")
                    swr = int(got["swr"][4:8]) if got["swr"] and got["swr"].startswith("1512") else None
                    pw = int(got["pwr"][4:8]) if got["pwr"] and got["pwr"].startswith("1511") else None
                    if swr is None or swr > 48:
                        raise Refused(f"{tgt}: 15 12 in TX over the pads read {got['swr']!r} (SWR over 1.5)")
                    if pw is None or (pw == 0 and (got["watts"] or 0) > 0.05):
                        raise Refused(f"{tgt}: 15 11 in TX read {got['pwr']!r} with {got['watts']} W on its meter")
                    if not got["alc"] or not got["alc"].startswith("1513"):
                        raise Refused(f"{tgt}: 15 13 in TX answered {got['alc']!r}")
                    s.confirm(f"FB, on the air; power {pw}, SWR {swr}, ALC {got['alc'][4:]}; off in {got['off_s']} s")
            H.over(o, tgt, host, 29600000, MODE["NFM"], f"civ-ptt {tgt}", body)
            res["keyed"] = got
        return True, f"{tgt}'s CI-V PTT: refused locked and out of band, keyed and unkeyed on 29.600 FM, its " \
                     f"meters read: {res['keyed']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if link is not None:
            link.send("tx fefea4e01c0000fd")
            link.close()
        o.r[tgt].send("key PTT 0")
        oa.home_both(o)


# ---- TCI over Bluetooth ----

def _tci_conf(r):
    st, conf = oa.http_json(r, "/api/tci")
    if st != 200 or not isinstance(conf, dict):
        raise Refused(f"{r.name}: GET /api/tci {st}")
    return conf


def _tci_post(r, conf, **change):
    body = {"enabled": bool(conf.get("enabled", True)), "port": int(conf.get("port", 50001)),
            "trust": conf.get("trust", "operate"), "tx_confirm": bool(conf.get("tx_confirm", True))}
    body.update(change)
    code = oa.http(r, "/api/tci", "POST", body)[0]
    time.sleep(2.6)             # the radio reads tci.conf when its time changes (a second's grain)
    if code != 200:
        raise Refused(f"{r.name}: POST /api/tci {body}: {code}")
    return body


def _tci_texts(link, t0=0.0):
    return [d["text"] for _, d in link.since(t0) if "text" in d]


def _gui_log(r, pattern):
    return oa.ssh(r, f"grep -E '{pattern}' /tmp/x6100_log.txt | tail -3; true", 20).strip()


def t_bt_tci(o, tgt):
    """TCI over Bluetooth (H.owner_gate bt, the other radio the host): channel 22 refused unpaired; paired, the HTTP
    upgrade with no Origin answered 101 and TCI's greeting (protocol:, vfo:, ready;) comes over it, the GUI log says
    'tci: Bluetooth ... connected'; TCI set to Listen only (trust view): the link's vfo set leaves the dial alone,
    Operate again: it tunes; TCI off: the link closes and a new one is refused ('refused: TCI is off'); on again"""
    H.owner_gate("bt", f"the other radio paired with the {tgt} over Bluetooth as its TCI client, removed after")
    host = _other(o, tgt)
    R = o.r[tgt]
    res = {}
    link = None
    try:
        conf = _tci_conf(R)
        if not conf.get("enabled"):
            raise Refused(f"{tgt}: TCI is off ({conf})")
        with oa.file_kept(R, "/mnt/tci.conf"), _bt_pairing(o, host, tgt, res) as (a_t, a_h):
            with o.step(f"{host} on {tgt}'s channel 22: 101, TCI's greeting, the GUI's log") as s:
                o.both({"freq": F_TEST, "mode": 2})
                link = _BtLink(o.r[host], "tci", a_t, 22)
                link.wait(lambda d: d.get("text", "").lower().startswith("ready"), 8)
                up = next((d["up"] for _, d in link.since(0) if "up" in d), "")
                texts = _tci_texts(link)
                log = _gui_log(R, "tci: Bluetooth .* connected")
                res.update(up=up, greeting=texts[:6], log=log[-120:])
                if " 101" not in up:
                    raise Refused(f"{tgt}: the upgrade over Bluetooth answered {up!r}")
                if not any(t.lower().startswith("protocol:") for t in texts) or \
                        not any(t.lower().startswith("vfo:") for t in texts) or \
                        not any(t.lower().startswith("ready") for t in texts):
                    raise Refused(f"{tgt}: TCI's greeting over Bluetooth incomplete: {texts[:8]}")
                if a_h.upper() not in log.upper():
                    raise Refused(f"{tgt}: no 'tci: Bluetooth {a_h} connected' in the GUI's log ({log[-120:]!r})")
                s.confirm(f"{up}; {len(texts)} lines; logged")
            with bench.apart({"freq": bench.STEPPED}, f"bt-tci {tgt}: a Bluetooth TCI client tunes the {tgt} alone"):
                with o.step(f"Listen only: the link's vfo:0,0,14205000 leaves {tgt}'s dial; Operate: it tunes") as s:
                    _tci_post(R, conf, trust="view")
                    link.close()
                    link = _BtLink(o.r[host], "tci", a_t, 22)
                    link.wait(lambda d: d.get("text", "").lower().startswith("ready"), 8)
                    link.send("send vfo:0,0,14205000;")
                    time.sleep(2.0)
                    view_f = int(R.state.get("freq", 0))
                    _tci_post(R, conf, trust="operate")
                    link.close()
                    link = _BtLink(o.r[host], "tci", a_t, 22)
                    link.wait(lambda d: d.get("text", "").lower().startswith("ready"), 8)
                    link.send("send vfo:0,0,14205000;")
                    R.wait("14.205 from the Bluetooth client", lambda: int(R.state.get("freq", 0)) == 14205000, 5)
                    res.update(view_freq=view_f)
                    if view_f != F_TEST:
                        raise Refused(f"{tgt}: Listen only, the Bluetooth client moved the dial to {view_f}")
                    s.confirm("Listen only kept the dial; Operate tuned it")
                oa.align(o, 14205000, 2)
            with o.step("TCI off: the link closes, a new one is refused; TCI on again") as s:
                t0 = time.time()
                _tci_post(R, conf, enabled=False)
                closed = link.wait(lambda d: "closed" in d, 6, t0)
                link.close()
                link = None
                t1 = time.time()
                again = None
                try:
                    again = _BtLink(o.r[host], "tci", a_t, 22, up_s=12)
                    again.wait(lambda d: "text" in d or "closed" in d, 4)
                    texts = _tci_texts(again)
                    again_closed = again.closed()
                except Refused:
                    texts, again_closed = [], True
                finally:
                    if again is not None:
                        again.close()
                log = _gui_log(R, "tci: Bluetooth .* refused: TCI is off")
                _tci_post(R, conf, enabled=True)
                res.update(closed_on_off=closed, again_texts=texts[:3], refused_log=log[-100:],
                           refused_after_s=round(time.time() - t1, 1))
                if not closed:
                    raise Refused(f"{tgt}: the Bluetooth TCI link stayed open with TCI off")
                if texts or not again_closed:
                    raise Refused(f"{tgt}: with TCI off a new Bluetooth link got {texts[:3]}")
                if "refused" not in log:
                    raise Refused(f"{tgt}: no 'refused: TCI is off' for Bluetooth in the GUI's log")
                s.confirm("closed; refused, logged; TCI on again")
        return True, f"{tgt}'s TCI over Bluetooth: refused unpaired, 101 and the greeting paired, Listen only held, " \
                     f"TCI off closed and refused it", res
    except Refused as e:
        return False, str(e), res
    finally:
        if link is not None:
            link.close()
        oa.home_both(o)


def t_bt_tci_tx(o, tgt):
    """A Bluetooth TCI client's transmissions (H.owner_gate bt; tgt sends at 0.1 W USB-D into the pads, armed on G by
    over()): with Ask before TX on, its first trx:0,true; is answered trx:0,false, asked on the screen ('Bluetooth ...
    wants to transmit', state ask 1), tgt off the air meanwhile; Always keeps its address in tci_allowed.conf. Then its
    keyed start ends at once when it drops the link (off within 1 s), and when it stops answering the pings (off
    within 7 s, 'silent for 5 s while transmitting'). tci.conf and tci_allowed.conf put back, the GUI restarted after
    (planned) so the Always is forgotten"""
    H.owner_gate("bt", f"the other radio paired with the {tgt} over Bluetooth as its TCI client, removed after")
    import orch_cov_ui as ou
    host = _other(o, tgt)
    R = o.r[tgt]
    res = {}
    link = None
    restart = False
    try:
        conf = _tci_conf(R)
        if not conf.get("enabled"):
            raise Refused(f"{tgt}: TCI is off ({conf})")
        with oa.file_kept(R, "/mnt/tci.conf", "/mnt/tci_allowed.conf"), \
                _bt_pairing(o, host, tgt, res, check_unpaired=False) as (a_t, a_h):
            if a_h.upper() in oa.ssh(R, "cat /mnt/tci_allowed.conf 2>/dev/null; true").upper():
                raise Refused(f"{tgt}: the {host}'s Bluetooth address is allowed always already: nothing to ask")
            _tci_post(R, conf, tx_confirm=True)

            def body(watch):
                nonlocal link, restart
                link = _BtLink(o.r[host], "tci", a_t, 22)
                link.wait(lambda d: d.get("text", "").lower().startswith("ready"), 8)
                with o.step(f"the Bluetooth client's start: answered false, asked on {tgt}'s screen, not keyed; "
                            f"Always") as s:
                    t0 = time.time()
                    link.send("send trx:0,true;")
                    R.wait("the question", lambda: R.state.get("ask") == 1, 5)
                    ans = [t for t in _tci_texts(link, t0) if t.lower().startswith("trx:0,")]
                    _, txt = oa.popup_text(o, R, "bt tci ask")
                    time.sleep(1.0)
                    keyed = _keyed_since(R, t0)
                    R.send("knob mfk -1")
                    time.sleep(0.4)
                    bench.tap(R, "MFK")
                    R.wait("the question closed", lambda: R.state.get("ask") == 0, 5)
                    restart = True
                    link.send("send trx:0,false;")
                    kept = oa.ssh(R, "cat /mnt/tci_allowed.conf 2>/dev/null; true")
                    res.update(answer=ans[:2], asked_text=" ".join(txt.split())[:160], keyed_while_asked=keyed,
                               allowed=a_h.upper() in kept.upper())
                    if not ans or "false" not in ans[0].lower():
                        raise Refused(f"{tgt}: the Bluetooth client's start answered {ans[:2]}")
                    if keyed:
                        raise Refused(f"{tgt} went on the air while it asked")
                    if not (oa.ocr_has(txt, "BLUETOOTH") and oa.ocr_has(txt, "TRANSMIT")):
                        raise Refused(f"{tgt}: the question on the screen does not name Bluetooth "
                                      f"({res['asked_text']!r})")
                    if not res["allowed"]:
                        raise Refused(f"{tgt}: Always kept no row for {a_h} in tci_allowed.conf")
                    s.confirm("trx:0,false, asked, not keyed; Always kept the address")
                with o.step("keyed, then the link dropped: off the air within 1 s") as s:
                    R.wait("off the air", lambda: not R.tx, 4)
                    link.send("send trx:0,true;")
                    R.wait("on the air (allowed)", lambda: R.tx or watch.why, 4)
                    time.sleep(1.0)
                    t1 = time.time()
                    link.close()
                    link = None
                    R.wait("off the air after the drop", lambda: not R.tx, 3)
                    res["drop_off_s"] = round(time.time() - t1, 2)
                    if res["drop_off_s"] > 1.0:
                        raise Refused(f"{tgt}: off the air {res['drop_off_s']} s after its client dropped the link")
                    s.confirm(f"off in {res['drop_off_s']} s")
                with o.step("keyed, then silent (no pongs): off within 7 s, said in the log") as s:
                    link = _BtLink(o.r[host], "tci", a_t, 22)
                    link.wait(lambda d: d.get("text", "").lower().startswith("ready"), 8)
                    link.send("send trx:0,true;")
                    R.wait("on the air", lambda: R.tx or watch.why, 4)
                    t2 = time.time()
                    link.send("mute")
                    R.wait("off the air after the silence", lambda: not R.tx, 9)
                    res["silent_off_s"] = round(time.time() - t2, 1)
                    log = _gui_log(R, "Bluetooth .* silent for")
                    res["silent_log"] = log[-120:]
                    if not 4.0 <= res["silent_off_s"] <= 7.0 or "silent" not in log:
                        raise Refused(f"{tgt}: off {res['silent_off_s']} s after its client went silent (5 s wanted), "
                                      f"log {log[-80:]!r}")
                    link.close()
                    link = None
                    s.confirm(f"off in {res['silent_off_s']} s, logged")
            H.over(o, tgt, host, F_TEST, MODE["USB-D"], f"bt-tci-tx {tgt}", body)
        if restart:
            ou._restart(o, tgt, "bt-tci-tx: its Always forgotten (tci_allowed.conf put back)", "true")
        return True, f"{tgt}'s Bluetooth TCI client asked, Always kept, its TX ended by a drop ({res['drop_off_s']} s) " \
                     f"and by silence ({res['silent_off_s']} s)", res
    except Refused as e:
        if restart:
            try:
                ou._restart(o, tgt, "bt-tci-tx: its Always forgotten (tci_allowed.conf put back)", "true")
            except (Refused, OSError) as e2:
                o.st.ev(f"{tgt}: not restarted after bt-tci-tx: {e2}", "bad")
        return False, str(e), res
    finally:
        if link is not None:
            link.send("send trx:0,false;")
            link.close()
        oa.home_both(o)


# ---- TCI from the network: the screen woken, a client forgotten, the VFO-Knob ----

def t_tci_wakes_screen(o):
    """On each radio in turn: the screensaver at 1 minute (put back after), a TCI client from this computer connected
    (no viewer), the bench's own remote link closed (a planned silence: a viewer keeps the saver away); once a dump
    shows the saver, the client's vfo:0,0,F+1000; the next dump has the GUI's still parts back. The link opened again,
    the other radio set to the new dial (declared 1 kHz apart meanwhile)"""
    import suite_cover_a as ca
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            other = o.r[_other(o, n)]
            with o.step(f"{n}: the saver, then a TCI dial change: the screen back") as s:
                o.both({"freq": F_TEST, "mode": 2})
                with oc.cfg_kept(r, {"screen_saver_min": 1, "screen_saver": 1}):
                    pre = ca.dump(None, r.host)
                    time.sleep(1.0)
                    pre2 = ca.dump(None, r.host)
                    if pre is None or pre2 is None:
                        raise Refused(f"{n}'s screen could not be dumped")
                    mask = ca.stable(pre, pre2)
                    t, _ = H.tci_open(r.host)
                    im0 = im1 = None
                    with bench.apart({"freq": 1000}, f"tci-wakes-screen {n}: its dial 1 kHz up by TCI, the other "
                                                     f"follows once the link is back"):
                        o.planned[n] = "planned: the bench's link closed for the screensaver"
                        r.r.close()
                        try:
                            time.sleep(2.0)
                            peers = ca.remote_peers(r.host)
                            if peers:
                                raise Refused(f"{peers} other remote connections to {n}: a viewer keeps the saver away")
                            t_set = time.time()
                            while time.time() - t_set < 85 and im0 is None:
                                im = ca.dump(None, r.host)
                                if im is not None and ca.kept(mask, pre, im) < 0.35:
                                    im0 = im
                                    out["saver_after_s"] = round(time.time() - t_set)
                                else:
                                    time.sleep(2.0)
                            if im0 is None:
                                raise Refused(f"no screensaver on {n} in 85 s with no remote client")
                            t.send(f"vfo:0,0,{F_TEST + 1000};")
                            time.sleep(1.5)
                            im1 = ca.dump(None, r.host)
                        finally:
                            t.close()
                            try:
                                r.reconnect()
                            finally:
                                o.planned.pop(n, None)
                        bench.ensure(other, {"freq": int(r.state.get("freq", 0))})
                out["kept_saver"] = round(ca.kept(mask, pre, im0), 2)
                out["kept_after"] = round(ca.kept(mask, pre, im1), 2) if im1 is not None else None
                out["freq_after"] = int(r.state.get("freq", 0))
                if out["freq_after"] != F_TEST + 1000:
                    raise Refused(f"{n}: the TCI client's vfo did not tune it ({out['freq_after']})")
                if out["kept_after"] is None or out["kept_after"] < 0.8:
                    raise Refused(f"{n}: 1.5 s after the TCI dial change the screen kept {out['kept_after']} of its "
                                  f"still parts (the saver {out['kept_saver']})")
                s.confirm(str(out))
        return True, f"a TCI dial change ended the screensaver on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _admin(r, tok=None):
    """An admin session of r's remote (tok, else tokens.json's 'admin': the radio's first paired browser), or Refused"""
    from remote_ws import Remote
    tok = tok or bench.load_json(os.path.join(bench.STATE, "tokens.json"), {}).get(r.name, {}).get("admin")
    if not tok:
        raise Refused(f"{r.name}: no admin session's key in tokens.json ('admin': the radio's first paired browser, "
                      f"the only admin: 'revoke tci ADDR' is the admin's)")
    a = Remote(r.host, 50002, timeout=5)
    a.send(f"auth {tok}")
    # the greeting's own 'role view 0 -' comes first (client_greet, before the auth is read): it is not the answer
    # (tci-ask-forget took it for one, 2026-12-05); the auth's is 'role admin ...' or 'err unknown session'
    end, last = time.time() + 6, None
    while time.time() < end:
        m = a.recv(timeout=0.5)
        if m and m.startswith("role admin"):
            return a
        if m and m.startswith("role "):
            last = m
        elif m and m.startswith("err unknown session"):
            a.close()
            raise Refused(f"{r.name}: the admin key is no session of its remote ({m!r})")
    a.close()
    raise Refused(f"{r.name}: the admin key got no admin's role (last {last!r})")


BENCH_ADMIN = "bench-admin-ask"


def bench_admin_line(tok):
    """The paired browsers' file line of a test admin (role 2, as sessions-admin writes it): a printf for the shell"""
    now = int(time.time())
    return f"printf '%s\\t%s\\t2\\t0\\t%s\\t%s\\t-\\t0\\n' {tok} {BENCH_ADMIN} {now} {now} >> /mnt/remote_sessions.conf"


@contextlib.contextmanager
def _bench_admin(o, n):
    """An admin's key for n's remote: tokens.json's (the owner's first paired browser) when there is one, else a test
    admin of the bench's own, its line added to the paired browsers' file in a planned GUI restart and taken out after
    by its own 'unpair' (a restart deleting the line only if it stayed). tokens.json has no admin key: tci-ask-forget
    failed for want of one (2026-12-05)"""
    import secrets
    import orch_cov_w_network as nw
    r = o.r[n]
    own = bench.load_json(os.path.join(bench.STATE, "tokens.json"), {}).get(n, {}).get("admin")
    if own:
        yield own
        return
    tok = secrets.token_hex(16)
    oa.gui_restart(o, n, "a test admin added for the admin's commands", bench_admin_line(tok))
    try:
        yield tok
    finally:
        try:
            a = _admin(r, tok)
            a.send("unpair")
            nw._closed(a, 5)
            a.close()
        except (Refused, ConnectionError, OSError):
            pass
        if oa.ssh(r, f"grep -c {BENCH_ADMIN} /mnt/remote_sessions.conf; true").strip() not in ("0", ""):
            oa.gui_restart(o, n, "the test admin taken out", f"sed -i '/{BENCH_ADMIN}/d' /mnt/remote_sessions.conf")
        # and from the copy the GUI falls back on (written beside the file at each save: it kept the line, 12-05)
        oa.ssh(r, f"grep -q {BENCH_ADMIN} /mnt/remote_sessions.conf.bak 2>/dev/null && "
                  f"sed -i '/{BENCH_ADMIN}/d' /mnt/remote_sessions.conf.bak; true")


def _sessions(a, cmd):
    a.send(cmd)
    end = time.time() + 5
    while time.time() < end:
        m = a.recv(timeout=0.5)
        if m and m.startswith("sessions "):
            return json.loads(m[9:])
    raise Refused(f"no sessions list after {cmd!r}")


def t_tci_ask_forget(o, tgt):
    """A TCI client allowed always is forgotten by the admin's 'revoke tci ADDR' and asked again on its open
    connection: tgt on its classic screen at 0.1 W (the gates and a Watch: a forget that failed would key it), Ask
    before TX on; this computer's client asked, Always (its address in the admin's sessions list as tci); revoked: gone
    from the list and tci_allowed.conf; the same connection's next start answered trx:0,false with a question (ask 1),
    nothing keyed; No. tci.conf and tci_allowed.conf put back"""
    import orch_cable as oc
    R = o.r[tgt]
    res = {}
    c = adm = None
    keep = contextlib.ExitStack()
    try:
        adm = _admin(R, keep.enter_context(_bench_admin(o, tgt)))
        conf = _tci_conf(R)
        me = oa.ssh(R, "echo ${SSH_CLIENT%% *}").strip()
        with oa.file_kept(R, "/mnt/tci.conf", "/mnt/tci_allowed.conf"):
            oc.ensure_alike(o, F_TEST, 2)
            oc.classic(R)
            _tci_post(R, conf, tx_confirm=True)
            import orch_cov_radio as ocrad
            with _air(o, f"tci-ask-forget {tgt}", tgt, _other(o, tgt), H.W) as watch:
                with o.step("this computer's TCI client asked, Always: listed for the admin") as s:
                    c = ocrad._tci_client(R, int(conf.get("port", 50001)))
                    c.send("trx:0,true;")
                    R.wait("the question", lambda: R.state.get("ask") == 1, 5)
                    # the client's start took control: the remote's keys were refused ('controlled by a TCI client:
                    # take control first', 12-05), so the bench takes it back to answer as the operator would
                    R.take_control()
                    R.send("knob mfk -1")
                    time.sleep(0.4)
                    bench.tap(R, "MFK")
                    R.wait("the question closed", lambda: R.state.get("ask") == 0, 5)
                    c.send("trx:0,false;")
                    R.wait("off the air", lambda: not R.tx or watch.why, 4)
                    lst = _sessions(adm, "sessions")
                    res["listed"] = any(x.get("tci") and x.get("ip") == me for x in lst)
                    if not res["listed"]:
                        raise Refused(f"{tgt}: Always did not list this computer as a TCI client for the admin")
                    s.confirm("listed")
                with o.step("revoke tci: gone; the open connection's next start asked, nothing keyed; No") as s:
                    lst = _sessions(adm, f"revoke tci {me}")
                    res["gone"] = not any(x.get("tci") and x.get("ip") == me for x in lst)
                    res["file_gone"] = me not in oa.ssh(R, "cat /mnt/tci_allowed.conf 2>/dev/null; true")
                    t0 = time.time()
                    c.send("trx:0,true;")
                    R.wait("the question again", lambda: R.state.get("ask") == 1 or R.tx, 5)
                    ans = ocrad._tci_answer(c)
                    keyed = _keyed_since(R, t0)
                    R.take_control()
                    bench.tap(R, "MFK")
                    R.wait("the question closed", lambda: R.state.get("ask") == 0, 5)
                    res.update(answer=ans, keyed=keyed)
                    if not res["gone"] or not res["file_gone"]:
                        raise Refused(f"{tgt}: after revoke tci the client is still allowed (list {res['gone']}, file "
                                      f"{res['file_gone']})")
                    if keyed or not ans or "false" not in ans.lower():
                        raise Refused(f"{tgt}: the forgotten client's start answered {ans!r}, keyed {keyed}")
                    s.confirm("forgotten, asked again, not keyed")
        return True, f"{tgt}: a TCI client allowed always, revoked by the admin, asked again on its open connection", res
    except Refused as e:
        return False, str(e), res
    finally:
        for x in (c, adm):
            if x is not None:
                try:
                    x.close()
                except OSError:
                    pass
        R.send("key PTT 0")
        keep.close()
        oa.home_both(o)


def t_tci_vfo_knob(o):
    """The VFO-Knob (AetherSDR's firmware) on the network, set to a radio's TCI port, worked by the owner (hands):
    turning it moves the radio's dial (the state's freq, control with TCI); the TCI card names it. Its mode, filter,
    AGC, PTT, meters, audio and mic are the owner's to look at: LOOK with what was seen"""
    H.owner_gate("hands", "the VFO-Knob on the network, set to a radio's TCI port (50001), turned at the radio")
    res = {}
    try:
        n = H.A
        r = o.r[n]
        f0 = int(r.state.get("freq", 0))
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "tci-vfo-knob: the owner's knob tunes one radio"):
            _hands(o, r, "TURN THE VFO-KNOB (TCI) A FEW CLICKS", "the dial moved by the VFO-Knob",
                   lambda: int(r.state.get("freq", 0)) != f0 and r.ctl_who == "tci", 300)
            res.update(freq_before=f0, freq_after=int(r.state.get("freq", 0)), ctl=r.ctl_who)
            oa.align(o, int(r.state.get("freq", 0)), int(r.state.get("mode", 2)))
        return None, f"the VFO-Knob tuned the {n} ({f0} -> {res['freq_after']}, control with TCI); its mode, filter, " \
                     f"AGC, PTT, meters and audio for the owner to judge", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The SDR sticks ====

USB_IDS = {"0bda:2838": "RTL-SDR", "0bda:2832": "RTL-SDR", "1d50:6089": "HackRF One", "1d50:cc15": "rad1o",
           "1d50:604b": "Jawbreaker", "2cf0:5250": "bladeRF 2.0", "2cf0:5246": "bladeRF", "1d50:6066": "bladeRF"}


def _sdr_log(r, lines=400):
    """The SDR daemon's log: its opening lines ('RTL0 of 1', 'the RTL open, R820T': a daemon up for hours has them
    past any tail, the X6100's 489 lines after 4.5 h, 12-04), then its last lines"""
    return oa.ssh(r, "grep -E 'the RTL open|RTL[0-9] of [0-9]|Found .* tuner' /tmp/rtlspec.log 2>/dev/null | tail -20; "
                     f"tail -{lines} /tmp/rtlspec.log 2>/dev/null; true", 20)


def _log_mark(r):
    """How many lines the SDR daemon's log has now"""
    out = oa.ssh(r, "wc -l < /tmp/rtlspec.log 2>/dev/null; true", 20).strip()
    return int(out) if out.isdigit() else 0


def _log_since(r, mark):
    """The SDR daemon's log after its first mark lines (all of it when it started again shorter: a new daemon)"""
    return oa.ssh(r, f"f=/tmp/rtlspec.log; n=$(wc -l < $f 2>/dev/null || echo 0); if [ \"$n\" -lt {mark} ]; then "
                     f"cat $f; else tail -n +{mark + 1} $f; fi 2>/dev/null | tail -400; true", 20)


def _usb(r):
    out = oa.ssh(r, "lsusb 2>/dev/null; true", 20).lower()
    return sorted({name for vid, name in USB_IDS.items() if vid in out})


def _b_text(o, r, label):
    """Page B's picture and its text (the title's SDR tag read alone)"""
    p = oa.shot(o, r, label)
    return p, oa.ocr(p, psm=11) + "\n" + oa.ocr(p, box=(400, 24, 744, 50), psm=7, scale=5)


TUNER_BOX = (100, 76, 190, 100)     # page B's RECEIVER box: the tuner's word after 'RTL0 '
# the SDR helpers the GUI starts (the daemon, AIRSPACE's decoder, page I's direction finder, B's digital voice) and
# rtl_test: each 'name:ok' when the loader finds all its libraries ('name:missing' / 'name:libs' else). Nothing is run:
# dump1090-fa run without --ifile opens the stick itself
SDR_HELPERS_SH = ("for f in x6x00-rtlspec dump1090-fa x6x00-df dsd-fme rtl_test; do "
                  "if [ ! -x /usr/bin/$f ]; then echo $f:missing; "
                  "elif /lib/ld-linux-armhf.so.3 --list /usr/bin/$f > /dev/null 2>&1; then echo $f:ok; "
                  "else echo $f:libs; fi; done")
TUNER_READS = ((2, False), (3, True), (2, True))


def t_sdr_rtl(o):
    """Each radio's RTL-SDR on HOST (the state's sdr 1): lsusb names it (0bda:2838), the daemon's log has it open with
    its tuner (R820T/R828D) and its place (RTL0), page B's picture names the tuner and the title the RTL; the kernel
    has the musb host's disconnect fixes (musb_h_disable over 0x200 bytes in /proc/kallsyms, the daemon's own test:
    the patched kernel of the bundles after v0.3.12.26), uname -v kept. Each SDR helper the GUI starts loads on the
    radio (the loader's list, nothing run): the hot-built dump1090-fa wanted the X6200's libncurses.so.6 and never
    started on the X6100 (12-04 to 12-06: AIRSPACE 'OPENING ITS PORT' for ever)"""
    res = {}
    try:
        oa.page_both(o, "B")
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the RTL in lsusb, the daemon's log, page B; the kernel's musb fixes") as s:
                if r.state.get("sdr") != 1:
                    raise Refused(f"{n}: no SDR on HOST (the state's sdr {r.state.get('sdr')})")
                out["usb"] = _usb(r)
                # the opening lines from the whole log: a daemon up for hours has them past any tail (the X6100's
                # 489 lines after 4.5 h of Meteor and dsd-fme lines, 12-04)
                log = oa.ssh(r, "grep -E 'the RTL open|RTL[0-9] of [0-9]' /tmp/rtlspec.log 2>/dev/null | tail -20; "
                                "true", 20)
                opened = re.findall(r"the RTL open, (R8\d\dD?T?\w*)", log)
                place = re.findall(r"(RTL\d) of \d", log)
                out.update(tuner=opened[-1] if opened else None, place=place[-1] if place else None)
                pic, txt = _b_text(o, r, "sdr rtl b")
                up = txt.upper()
                # the tuner's word in the RECEIVER box ('RTL0 R820T') read alone too: the whole picture's read missed
                # it on the X6100, the word alone read 'RB20T' (its slashed 0 and 8), 12-04
                tuner_reads = [oa.ocr(pic, box=TUNER_BOX, psm=7, scale=sc, stretch=st) for sc, st in TUNER_READS]
                out["b_names_tuner"] = bool(out["tuner"]) and (oa.ocr_has(txt, out["tuner"]) or any(
                    oa.ocr_alike(t, out["tuner"]) for t in tuner_reads))
                out["b_names_rtl"] = oa.ocr_has(txt, "RTL")
                ks = oa.ssh(r, "grep '\\[musb_hdrc\\]' /proc/kallsyms 2>/dev/null; true", 20)
                syms = sorted((int(a, 16), nm) for a, _, nm, _ in
                              (x.split(None, 3) for x in ks.splitlines() if len(x.split()) >= 4))
                at = next((a for a, nm in syms if nm == "musb_h_disable"), None)
                nxt = next((a for a, _ in syms if at is not None and a > at), None)
                out["musb_h_disable_bytes"] = hex(nxt - at) if at and nxt else None
                out["uname"] = oa.ssh(r, "uname -v").strip()
                out["helpers"] = oa.ssh(r, SDR_HELPERS_SH, 30).split()
                if "RTL-SDR" not in out["usb"]:
                    raise Refused(f"{n}: lsusb names no RTL-SDR ({out['usb']})")
                if not out["tuner"] or not out["place"]:
                    raise Refused(f"{n}: the daemon's log has no 'the RTL open, <tuner>' and 'RTLn of N'")
                if not out["b_names_tuner"] or not out["b_names_rtl"]:
                    raise Refused(f"{n}: page B does not name the tuner {out['tuner']} and the RTL ({up[:160]!r})")
                if not at or not nxt or nxt - at <= 0x200:
                    raise Refused(f"{n}: the musb host has not the disconnect fixes ({out['musb_h_disable_bytes']})")
                bad = [h for h in out["helpers"] if not h.endswith(":ok")]
                if bad or not out["helpers"]:
                    raise Refused(f"{n}: SDR helpers that do not load (missing, or a library the image lacks): {bad}")
                s.confirm(str(out))
        return True, f"both RTL-SDRs named everywhere, both kernels patched, the SDR helpers load: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_sdr_stall_bounce(o):
    """The daemon's own test of a stalled RTL (touch /tmp/rtlspec_stall, H.owner_gate hands: someone to replug a stick
    that did not come back) on each radio: 'bounced as if stalled', its hub port bounced (or 'not bounced, as ... is in
    use' behind a busy hub), the RTL open and streaming again within 15 s (the state's sdr 1); a second touch inside
    the minute bounces nothing; the daemon never writes 'authorized' (not in its binary) and the kernel logs no oops"""
    H.owner_gate("hands", "someone at the radios to replug an RTL-SDR that does not come back after its port bounce")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: touch /tmp/rtlspec_stall: bounced, back within 15 s; again inside the minute: none") as s:
                if r.state.get("sdr") != 1:
                    raise Refused(f"{n}: no SDR on HOST")
                n0 = _log_mark(r)
                oa.ssh(r, "touch /tmp/rtlspec_stall")
                t0 = time.time()
                said = ""
                while time.time() - t0 < 20:
                    said = _log_since(r, n0)
                    if re.search(r"its port bounced|not bounced|no port to bounce|waits to be pulled", said) and \
                            re.search(r"the RTL open", said):
                        break
                    time.sleep(1.0)
                out["first"] = [x for x in said.splitlines() if "rtlspec:" in x][-6:]
                r.wait("the SDR back", lambda: r.state.get("sdr") == 1, 10)
                if "bounced as if stalled" not in said:
                    raise Refused(f"{n}: the daemon did not take /tmp/rtlspec_stall ({out['first']})")
                if not re.search(r"its port bounced|not bounced, as", said):
                    raise Refused(f"{n}: the stall test bounced nothing ({out['first']})")
                if "its port bounced" in said and "the RTL open" not in said:
                    raise Refused(f"{n}: the RTL did not open again within 20 s of its bounce: replug it")
                n1 = _log_mark(r)
                time.sleep(3.0)
                oa.ssh(r, "touch /tmp/rtlspec_stall")
                time.sleep(4.0)
                said2 = _log_since(r, n1)
                out["second"] = [x for x in said2.splitlines() if "rtlspec:" in x][-4:]
                if "its port bounced" in said2:
                    raise Refused(f"{n}: a second bounce inside the minute ({out['second']})")
                pid = oa.ssh(r, "pidof x6x00-rtlspec | cut -d' ' -f1; true").strip()
                binp = oa.ssh(r, f"readlink /proc/{pid}/exe 2>/dev/null; true").strip() or "/usr/bin/x6x00-rtlspec"
                out["authorized_in_binary"] = int(oa.ssh(r, f"grep -c '/authorized' {binp} 2>/dev/null; true").strip()
                                                  or 0)
                out["oops"] = oa.ssh(r, "dmesg 2>/dev/null | grep -ci 'oops\\|BUG:' ; true").strip()
                if out["authorized_in_binary"]:
                    raise Refused(f"{n}: the daemon's binary names '/authorized'")
                if out["oops"] not in ("", "0"):
                    raise Refused(f"{n}: the kernel log has {out['oops']} oops/BUG lines")
                s.confirm(str(out))
        return True, f"the stall test bounced and brought back both RTLs, once a minute at most: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _daemon_restart(o, n, r):
    """n's SDR daemon told to end (SIGTERM): the GUI starts it again; its new pid"""
    import orch_gmrs as og
    pid0 = og._daemon_args(r.host)[0]
    oa.ssh(r, f"kill {pid0}; true")
    end = time.time() + 30
    while time.time() < end:
        try:
            pid = og._daemon_args(r.host, wait=2)[0]
            if pid != pid0:
                return pid
        except Refused:
            pass
        time.sleep(1.0)
    raise Refused(f"{n}: the SDR daemon did not start again after its end")


def t_sdr_hackrf(o):
    """A HackRF One on a radio's HOST beside its RTL (a powered hub; hands: the owner plugs it): the daemon told to end
    and started again by the GUI opens the HackRF first (HackRF, then bladeRF, then RTL), lsusb and B's RECEIVER name
    it (HACKRF-ONE), its rate at least 2 MS/s ('the HackRF at N S/s'); B's picture kept for the centre (no DC spike):
    LOOK. Unplugged after (the owner): the RTL opened again"""
    H.owner_gate("hands", "a HackRF One plugged into the X6200's HOST port beside its RTL (a powered hub), then out")
    n = H.B
    r = o.r[n]
    res = {}
    try:
        oa.page_both(o, "B")
        _hands(o, r, "PLUG THE HACKRF INTO HOST (POWERED HUB) BESIDE THE RTL", "a HackRF in lsusb",
               lambda: "HackRF One" in _usb(r), 300)
        with o.step(f"{n}: the daemon started again: the HackRF opened first, named, at 2 MS/s or more") as s:
            n0 = _log_mark(r)
            res["pid"] = _daemon_restart(o, n, r)
            time.sleep(8.0)
            log = _log_since(r, n0)
            rate = [int(x) for x in re.findall(r"the HackRF at (\d+) S/s", log)]
            res.update(log=[x for x in log.splitlines() if "rtlspec:" in x][-8:], rate=rate[-1] if rate else None)
            p, txt = _b_text(o, r, "sdr hackrf b")
            res["b_names"] = oa.ocr_has(txt, "HACKRF")
            if "RTL open" in log and "HackRF" not in log:
                raise Refused(f"{n}: the daemon opened the RTL, not the HackRF ({res['log']})")
            if not res["rate"] or res["rate"] < 2000000:
                raise Refused(f"{n}: the HackRF's rate {res['rate']} S/s (2 MS/s at least)")
            if not res["b_names"]:
                raise Refused(f"{n}: page B does not name the HackRF")
            s.confirm(f"HackRF at {res['rate']} S/s, named")
        _hands(o, r, "UNPLUG THE HACKRF NOW", "the HackRF gone", lambda: "HackRF One" not in _usb(r), 300)
        r.wait("the RTL back", lambda: r.state.get("sdr") == 1, 30)
        return None, f"{n}: the HackRF opened before the RTL at {res['rate']} S/s and named; B's picture for the " \
                     f"centre spike (none wanted)", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_sdr_bladerf(o):
    """A bladeRF 2.0 on the X6200's HOST on its own DC jack (hands): the daemon's log says its power ('open on its DC
    jack: V, A'); its FPGA image moved aside (/mnt/bladerf/hostedxA9.rbf): 'THE BLADERF NEEDS ITS FPGA IMAGE' on page
    B, put back: reopened by itself (RECEIVER BLADERF2). Its USB firmware: only the log's 'writing'/'written' lines
    read, never caused: a newer bladeRF_fw_v*.img there is moved aside for the test unless owner_ok_bladerf_fw"""
    H.owner_gate("hands", "a bladeRF 2.0 on its DC jack plugged into the X6200's HOST port, then out")
    n = H.B
    r = o.r[n]
    res = {}
    fw_aside = not os.path.exists(os.path.join(bench.STATE, "owner_ok_bladerf_fw"))
    try:
        oa.page_both(o, "B")
        imgs = oa.ssh(r, "ls /mnt/bladerf 2>/dev/null; true").split()
        res["files"] = imgs
        if "hostedxA9.rbf" not in imgs:
            raise Refused(f"{n}: no /mnt/bladerf/hostedxA9.rbf to move aside ({imgs})")
        with contextlib.ExitStack() as ex:
            if fw_aside:
                for f in [x for x in imgs if re.match(r"bladeRF_fw_v[\d.]+\.img$", x)]:
                    oa.ssh(r, f"mv /mnt/bladerf/{f} /mnt/bladerf/{f}.bench")
                    ex.callback(oa.ssh, r, f"mv /mnt/bladerf/{f}.bench /mnt/bladerf/{f}")
            oa.ssh(r, "mv /mnt/bladerf/hostedxA9.rbf /mnt/bladerf/hostedxA9.rbf.bench")
            ex.callback(oa.ssh, r, "[ -e /mnt/bladerf/hostedxA9.rbf ] || mv /mnt/bladerf/hostedxA9.rbf.bench "
                                   "/mnt/bladerf/hostedxA9.rbf; true")
            n0 = _log_mark(r)
            _hands(o, r, "PLUG THE BLADERF (ON ITS DC JACK) INTO HOST", "a bladeRF in lsusb",
                   lambda: any("bladeRF" in x for x in _usb(r)), 300)
            with o.step(f"{n}: no FPGA image: B says THE BLADERF NEEDS ITS FPGA IMAGE") as s:
                time.sleep(10.0)
                log = _log_since(r, n0)
                _, txt = _b_text(o, r, "sdr bladerf needs fpga")
                res["no_fpga_log"] = [x for x in log.splitlines() if "bladeRF" in x][-4:]
                res["needs_shown"] = oa.ocr_has(txt, "NEEDS ITS FPGA")
                if "has no FPGA image" not in log or not res["needs_shown"]:
                    raise Refused(f"{n}: without its FPGA image: log {res['no_fpga_log']}, B "
                                  f"{'says' if res['needs_shown'] else 'does not say'} it")
                s.confirm("said in the log and on B")
            with o.step(f"{n}: the image put back: the bladeRF opened by itself, its power said") as s:
                n1 = _log_mark(r)
                oa.ssh(r, "mv /mnt/bladerf/hostedxA9.rbf.bench /mnt/bladerf/hostedxA9.rbf")
                end = time.time() + 40
                log = ""
                while time.time() < end:
                    log = _log_since(r, n1)
                    if "the bladeRF open on" in log:
                        break
                    time.sleep(2.0)
                pw = re.search(r"the bladeRF open on (its DC jack|USB power \(VBUS\)|an unknown supply): "
                               r"([\d.]+) V, ([\d.]+) A", log)
                _, txt = _b_text(o, r, "sdr bladerf open")
                res.update(power=pw.groups() if pw else None, b_names=oa.ocr_has(txt, "BLADERF2"),
                           fw_lines=[x for x in log.splitlines() if "firmware" in x][-3:])
                if not pw:
                    raise Refused(f"{n}: the bladeRF not opened again with its power said within 40 s")
                if pw.group(1) != "its DC jack":
                    raise Refused(f"{n}: the bladeRF opened on {pw.group(1)}, not its DC jack")
                if not res["b_names"]:
                    raise Refused(f"{n}: page B does not name BLADERF2")
                s.confirm(f"open on {pw.group(1)}: {pw.group(2)} V, {pw.group(3)} A; B names BLADERF2")
            _hands(o, r, "UNPLUG THE BLADERF NOW", "the bladeRF gone",
                   lambda: not any("bladeRF" in x for x in _usb(r)), 300)
        return True, f"{n}'s bladeRF: no FPGA image said, reopened with it on its DC jack ({res['power']})", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _b_preset(o, n, r, name, hz):
    """B's presets stepped (BAND_UP on B) until the state's bpre is name: its bhz then"""
    for _ in range(60):
        if r.state.get("bpre") == name:
            break
        r.take_control()
        bench.tap(r, "BAND_UP")
        time.sleep(0.7)
    else:
        raise Refused(f"{n}: B's presets never reached {name!r} (at {r.state.get('bpre')!r})")
    r.wait(f"B on {hz}", lambda: int(r.state.get("bhz") or 0) == hz, 4)
    return int(r.state.get("bhz") or 0)


def t_sdr_dmr_presets(o):
    """B's DMR presets on both (an RTL-SDR each): DMR 70 CM 441.000, UHF LMR 460.000, VHF LMR 152.000 by B's preset
    key (the state's bpre and bhz; B's picture says TUNED 441.000); G's DMR channel (set gsdr 441000000): G says CALL
    441.000 and the RTL only receives (gno), A/B arms nothing. B's channel and G put back"""
    res = {}
    bhz0 = {n: int(r.state.get("bhz") or 0) for n, r in o.r.items()}
    try:
        def one_b(n, r):
            if r.state.get("sdr") != 1:
                raise Refused(f"{n}: no SDR on HOST")
            out = {}
            try:
                for name, hz in (("DMR 70 CM", 441000000), ("UHF LMR", 460000000), ("VHF LMR", 152000000)):
                    out[name] = _b_preset(o, n, r, name, hz)
                    if name == "DMR 70 CM":
                        p = oa.shot(o, r, "b dmr 70 cm")
                        out["tuned_shown"] = oa.b_tuned_shown(p, "441.000")
                        if not out["tuned_shown"]:
                            raise Refused(f"{n}: B on DMR 70 CM does not show 441.000")
            finally:
                if bhz0.get(n):
                    r.send(f"set bch {bhz0[n]}")
            return out

        def one_g(n, r):
            bench.open_page(r, "G")
            r.wait("page G", lambda: r.state.get("pg") == "G", 6)
            r.take_control()
            r.send("set gsdr 441000000")
            r.wait("G on 441.000", lambda: int(r.state.get("ghz") or 0) == 441000000, 8)
            time.sleep(1.0)
            p = oa.shot(o, r, "g dmr call")
            txt = (oa.ocr(p, upright=True) + oa.ocr(p)).upper()
            # the slashed 0 reads 4, 8 or @ ('441 .404.48 FM', 12-04): the digits by their lookalikes
            out = {"gno": r.state.get("gno"), "call": "CALL" in txt and oa.ocr_alike(txt, "441.000")}
            bench.tap(r, "AB")
            time.sleep(1.5)
            out["armed"] = (r.state.get("garm"), r.state.get("tx"), r.state.get("rxo"))
            if r.state.get("garm") or r.state.get("tx"):
                bench.tap(r, "AB")
                raise Refused(f"{n}: A/B on G's DMR channel armed something {out['armed']}")
            if not str(out["gno"] or "").endswith("ONLY RECEIVES"):
                raise Refused(f"{n}: G's DMR channel's reason {out['gno']!r}, not the RTL's receive only")
            if not out["call"]:
                raise Refused(f"{n}: G does not show CALL 441.000")
            r.send("set gsdr 0")
            return out
        with o.step("B's DMR 70 CM, UHF LMR, VHF LMR presets on both") as s:
            oa.page_both(o, "B")
            res["b"] = oa.each(o, one_b, wait=90)
            s.confirm(str(res["b"]))
        with o.step("G's DMR channel CALL 441.000 on both: receive only, A/B arms nothing") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "dmr presets: each radio's G on its own channel, then its SDR's"):
                try:
                    res["g"] = oa.each(o, one_g, wait=60)
                finally:
                    for r in o.r.values():
                        if r.state.get("pg") == "G" and int(r.state.get("ghz") or 0):
                            r.send("set gsdr 0")
                    oa.home_both(o)
            s.confirm(str(res["g"]))
        return True, f"B's DMR presets and G's DMR channel on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _dsd_count(r):
    return len(oa.ssh(r, "pidof dsd-fme; true").split())


def t_sdr_dsdfme(o):
    """dsd-fme while B listens in NFM, on both (an RTL each): B on 146.520 (set bch): three dsd-fme processes within 15
    s (pidof: the radios have no pgrep), the daemon's log naming -fa, -fi and -fn for those pids (started now or by an
    earlier narrow FM); B on 100.1 WFM: none a minute later
    ('ended (no narrow FM for a minute)'). B's channel put back"""
    res = {}
    bhz0 = {n: int(r.state.get("bhz") or 0) for n, r in o.r.items()}
    try:
        oa.page_both(o, "B")

        def nfm(n, r):
            if r.state.get("sdr") != 1:
                raise Refused(f"{n}: no SDR on HOST")
            n0 = _log_mark(r)
            r.take_control()
            r.send("set bch 146520000")
            r.wait("B on 146.520", lambda: int(r.state.get("bhz") or 0) == 146520000, 6)
            end, k = time.time() + 15, 0
            while time.time() < end:
                k = _dsd_count(r)
                if k >= 3:
                    break
                time.sleep(1.0)
            # the running three by their pids in the whole log: they may have started before the mark, on the
            # narrow FM an earlier test left (sdr-dmr-presets' 441.000: 9503-9505 already up, the log since named
            # none, 12-04)
            pids = oa.ssh(r, "pidof dsd-fme; true").split()
            log = oa.ssh(r, "grep -E 'dsd-fme [0-9]+ -f[ain] ' /tmp/rtlspec.log 2>/dev/null | tail -60; true", 20) + \
                _log_since(r, n0)
            kinds = sorted({m.group(2) for m in re.finditer(r"dsd-fme (\d+) (-f[ain])", log) if m.group(1) in pids})
            if k != 3 or kinds != ["-fa", "-fi", "-fn"]:
                raise Refused(f"{n}: B in NFM: {k} dsd-fme processes, the log named {kinds}")
            return {"processes": k, "kinds": kinds, "mark": n0}

        def wfm(n, r):
            n0 = _log_mark(r)
            r.send("set bch 100100000")
            r.wait("B on 100.1", lambda: int(r.state.get("bhz") or 0) == 100100000, 6)
            end, k = time.time() + 80, 3
            while time.time() < end:
                k = _dsd_count(r)
                if k == 0:
                    break
                time.sleep(3.0)
            log = _log_since(r, n0)
            ended = len(re.findall(r"dsd-fme -f[ain] ended \(no narrow FM for a minute\)", log))
            if k or ended < 3:
                raise Refused(f"{n}: on WFM {k} dsd-fme still running after 80 s, {ended} ended in the log")
            return {"left": k, "ended_said": ended}
        with o.step("B on 146.520 NFM: three dsd-fme on both") as s:
            res["nfm"] = oa.each(o, nfm, wait=40)
            s.confirm(str(res["nfm"]))
        with o.step("B on 100.1 WFM: none a minute later on both") as s:
            res["wfm"] = oa.each(o, wfm, wait=100)
            s.confirm(str(res["wfm"]))
        return True, f"dsd-fme: three on narrow FM, none a minute after on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            if bhz0.get(n) and r.state.get("pg") == "B":
                r.send(f"set bch {bhz0[n]}")
        oa.home_both(o)


# ==== The SWR scan ====

def _swr_open(o, n, f, mode):
    """Both on f in mode, alike, then the owner opens SWR Scan on n (hands); both on f again after"""
    import orch_cable as oc
    r = o.r[n]
    oc.ensure_alike(o, f, mode, zoom=1)
    with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                     f"the owner opens SWR Scan on the {n}: its screen's own dial may come back with it"):
        _hands(o, r, "OPEN APP > SWR SCAN (NOTHING ELSE)", "the SWR Scan window",
               lambda: (r.state.get("win") or "").lower().startswith("swr scan"), 300)
        time.sleep(1.0)
        o.both({"freq": f, "mode": mode})


def _close_app(o, r):
    """r's app closed, r kept on the dial and mode it had there (bench.close_apps), as a guarded change"""
    o.changing += 1
    try:
        if not bench.close_apps(r):
            raise Refused(f"{r.name}: its app {r.state.get('win')!r} did not close")
    finally:
        o.changing -= 1


def _band_rows(r):
    st, rows = oa.http_json(r, "/api/bands")
    if st != 200 or not isinstance(rows, list):
        raise Refused(f"{r.name}: GET /api/bands {st}")
    return rows


def _scan_range(r, f, span, rows):
    """swrscan_window.c reset_scan for TX outside the bands off: the band list's active rows inside the amateur band
    of f (ham_band_scan_range) are the edges; the span moved inside them, a wider one taking all of it"""
    band = next(((lo, hi) for lo, hi in bench.HAM_HF if lo <= f <= hi), None)
    lo, hi = band if band else (f - span, f + span)
    inside = [(int(x["start_freq"]), int(x["stop_freq"])) for x in rows
              if int(x.get("type") or 0) == 1 and band and lo <= int(x["start_freq"]) and int(x["stop_freq"]) <= hi]
    if inside:
        lo, hi = min(a for a, _ in inside), max(b for _, b in inside)
    f_low, f_high = f - span // 2, f + span // 2
    if f_low < lo:
        f_high, f_low = min(f_high + (lo - f_low), hi), lo
    elif f_high > hi:
        f_low, f_high = max(f_low - (f_high - hi), lo), hi
    return f_low, f_high


def _quarters(f_low, f_high):
    w = f_high - f_low
    return [f_low + int(w / 4) * q for q in (1, 2, 3)]


def _plot_ok(got, want):
    """The plot's three frequencies all read, and none of the sweep's other possible quarters (a span's neighbour)"""
    return set(want) <= set(got)


def _plot_freqs(o, r, label):
    """The frequencies n.nnn.nnn read off the screen under the strip: the plot's three at its top (the dial's own may
    be read with them: the plot's are judged as all there, _plot_ok)"""
    p = oa.shot(o, r, label)
    txt = oa.ocr(p, box=oa.WINDOW_BOX, psm=11) + "\n" + oa.ocr(p, box=(0, 95, 800, 175), psm=11)
    got = sorted({int(a) * 1000000 + int(b) * 1000 + int(c)
                  for a, b, c in re.findall(r"\b(\d{1,2})[.,](\d{3})[.,](\d{3})\b", txt)})
    return got


SPANS = [50000, 100000, 200000, 500000, 1000000, 1500000, 2000000, 2500000]


def t_swrscan_axis(o):
    """SWR Scan opened by the owner on each radio in turn (hands), nothing sent: Span steps 50-2500 kHz round (F3, its
    label and swrscan_span), the plot's three frequencies each time those of the span around 14.300 inside 20 m's
    rows of the band list; Scale Log/Linear (F2, swrscan_linear) and back; on 7.100 at 2500 kHz the sweep is the band
    list's 40 m rows whole, on 7.010 at 200 kHz it moves inside the band's bottom, on 10.120 at 2500 kHz 30 m whole
    (50 kHz). The X6200's Sweep (F4) Carrier/Quick and back. Settings put back, closed"""
    H.owner_gate("hands", "SWR Scan opened at each radio (APP 1:6), nothing pressed in it")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            rows = _band_rows(r)
            with oa.cfg_kept(r, {"swrscan_span": oa.cfg(r, "swrscan_span"),
                                 "swrscan_linear": oa.cfg(r, "swrscan_linear"),
                                 **({"swrscan_quick": oa.cfg(r, "swrscan_quick")} if n == "x6200" else {})}):
                _swr_open(o, n, 14300000, MODE["USB"])
                with o.step(f"{n}: every span: its label, its setting, the plot's frequencies") as s:
                    bad = []
                    for _ in range(len(SPANS)):
                        k, lbl = _to_page(r, r"^Span", SWR_NAMES)
                        m_span = re.search(r"(\d+)\s*kHz", lbl)
                        if not m_span:
                            raise Refused(f"{n}: the Span button reads {lbl!r}")
                        span = int(m_span.group(1)) * 1000
                        setting = int(oa.cfg(r, "swrscan_span"))
                        lo, hi = _scan_range(r, 14300000, span, rows)
                        want = _quarters(lo, hi)
                        got = _plot_freqs(o, r, f"swr span {span // 1000}")
                        out[span] = {"setting": setting, "plot": got, "want": want}
                        if setting != span or not _plot_ok(got, want):
                            bad.append(f"{span // 1000} kHz: setting {setting}, plot {got} (want {want})")
                        oa.press(r, k, SWR_NAMES, rest=0.8)
                    if sorted(int(x) for x in out if isinstance(x, int)) != SPANS:
                        bad.append(f"the spans seen {sorted(x for x in out if isinstance(x, int))}")
                    if bad:
                        raise Refused(f"{n}: " + "; ".join(bad[:4]))
                    s.confirm("eight spans, each drawn where it should be")
                with o.step(f"{n}: Scale Log/Linear and back") as s:
                    k, l0 = _to_page(r, r"^Scale", SWR_NAMES)
                    v0 = oa.cfg(r, "swrscan_linear")
                    oa.press(r, k, SWR_NAMES, rest=0.8)
                    _, l1 = _to_page(r, r"^Scale", SWR_NAMES)
                    v1 = oa.cfg(r, "swrscan_linear")
                    oa.press(r, k, SWR_NAMES, rest=0.8)
                    _, l2 = _to_page(r, r"^Scale", SWR_NAMES)
                    out["scale"] = [l0, l1, l2, v0, v1]
                    if l0 == l1 or l2 != l0 or str(v0) == str(v1) or not re.search(r"Log|Linear", l1):
                        raise Refused(f"{n}: Scale pressed twice read {out['scale']}")
                    s.confirm(f"{l0} -> {l1} -> {l2}")
                if n == "x6200":
                    with o.step(f"{n}: Sweep Carrier/Quick and back") as s:
                        k, w0 = _to_page(r, r"^Sweep", SWR_NAMES)
                        oa.press(r, k, SWR_NAMES, rest=0.8)
                        _, w1 = _to_page(r, r"^Sweep", SWR_NAMES)
                        oa.press(r, k, SWR_NAMES, rest=0.8)
                        _, w2 = _to_page(r, r"^Sweep", SWR_NAMES)
                        out["sweep"] = [w0, w1, w2]
                        if {w0, w1} != {"Sweep: Carrier", "Sweep: Quick"} or w2 != w0:
                            raise Refused(f"{n}: Sweep pressed twice read {out['sweep']}")
                        s.confirm(f"{w0} -> {w1} -> {w2}")
                with o.step(f"{n}: 40 m and 30 m: the sweep inside the band list's band") as s:
                    bad = []
                    for f, span, mode in ((7100000, 2500000, 0), (7010000, 200000, 0), (10120000, 2500000, 2)):
                        o.both({"freq": f, "mode": mode})
                        _press_until(r, r"^Span", rf"Span: {span // 1000} kHz", SWR_NAMES, tries=9)
                        time.sleep(0.8)
                        lo, hi = _scan_range(r, f, span, rows)
                        got = _plot_freqs(o, r, f"swr {f // 1000} {span // 1000}")
                        out[f"{f}/{span}"] = {"plot": got, "want": _quarters(lo, hi), "range": (lo, hi)}
                        if not _plot_ok(got, _quarters(lo, hi)):
                            bad.append(f"{f / 1e6:.3f} at {span // 1000} kHz: plot {got}, want {_quarters(lo, hi)} "
                                       f"({lo}-{hi})")
                    if bad:
                        raise Refused(f"{n}: " + "; ".join(bad))
                    s.confirm(str({k: v["range"] for k, v in out.items() if isinstance(k, str) and "/" in k}))
                _close_app(o, r)
                oa.align(o)
        return True, "SWR Scan's spans, scale, the X6200's sweep and the band edges on both", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _carrier_track(L, f, t0, t1, half=30000):
    """The listener's strongest bin within half of f in each spectrum frame between t0 and t1: [(when, Hz, dB)]"""
    out = []
    for t, cen, wid, v in list(L.r.spectra):
        if not (t0 <= t <= t1) or not v:
            continue
        per = wid / len(v)
        a = max(int((f - half - (cen - wid / 2)) / per), 0)
        b = min(int((f + half - (cen - wid / 2)) / per), len(v) - 1)
        if b <= a:
            continue
        seg = v[a:b + 1]
        k = max(range(len(seg)), key=lambda i: seg[i])
        floor = sorted(seg)[len(seg) // 2]
        if seg[k] - floor >= 15:
            out.append((t, cen - wid / 2 + (a + k + 0.5) * per, seg[k]))
    return out


def _clusters(freqs, gap):
    """The places among freqs: sorted, those within gap Hz of the last one of a run counted as one (a carrier read a
    bin either side from frame to frame): each run's middle"""
    out, run = [], []
    for hz in sorted(freqs):
        if run and hz - run[-1] > gap:
            out.append(run[len(run) // 2])
            run = []
        run.append(hz)
    if run:
        out.append(run[len(run) // 2])
    return out


def _scan(o, n, L, f, secs, watch, pwr_mid=None):
    """One sweep run by Run (F1) and ended by Stop: on the air, its 't' frames, the carrier's places in the listener's
    spectrum (taken each second: the frames are kept ~20 s), off the air after Stop on the dial and mode as before"""
    r = o.r[n]
    f0, m0 = int(r.state.get("freq", 0)), int(r.state.get("mode", -1))
    k, lbl = _to_page(r, r"^Run|^Stop", SWR_NAMES)
    if lbl != "Run":
        raise Refused(f"{n}: SWR Scan's F1 reads {lbl!r} before Run")
    t0 = time.time()
    oa.press(r, k, SWR_NAMES, rest=0.2)
    r.wait("on the air (the scan)", lambda: r.tx or watch.why, 5)
    track, tk = [], t0
    mid_at = None
    while time.time() - t0 < secs and not watch.why:
        time.sleep(1.0)
        track += _carrier_track(L, f, tk, time.time())
        tk = time.time()
        if pwr_mid is not None and mid_at is None and time.time() - t0 > secs / 2:
            r.send(f"set pwr {int(round(pwr_mid * 10))}")
            mid_at = time.time()
    k, lbl = _to_page(r, r"^Run|^Stop", SWR_NAMES)
    t1 = time.time()
    oa.press(r, k, SWR_NAMES, rest=0.2)
    r.wait("off the air after Stop", lambda: not r.tx, 3)
    off_s = time.time() - t1
    time.sleep(1.0)
    frames = _t_frames(r, t0, t1)
    places = _clusters([hz for _, hz, _ in track], 400)
    out = {"label_while": lbl, "off_s": round(off_s, 2), "frames": len(frames),
           "w": _median([x[1] for x in frames]), "swr_max": max((x[2] for x in frames), default=None),
           "places": len(places), "spread_khz": round((places[-1] - places[0]) / 1000, 1) if places else 0,
           "back": (int(r.state.get("freq", 0)), int(r.state.get("mode", -1))) == (f0, m0)}
    if mid_at:
        out["w_before_mid"] = _median([x[1] for x in frames if x[0] < mid_at])
        out["w_after_mid"] = _median([x[1] for x in frames if x[0] > mid_at + 1.0])
    return out


def t_swrscan(o, n):
    """The SWR scan's carrier on the air from n, opened by the owner (hands; owner_ok_swr_scan: up to 45 s keyed),
    under the gates and a Watch: Run refused just over the band's top ('No TX on ...'), nothing keyed; a 50 kHz sweep
    (the X6100 in AM round 14.300 at its PWR 0.1 W; the X6200 in FM round 28.400 at its 1 W from PWR 0.1, held at 1 W
    when PWR goes to 0.5 mid-sweep): on the air, 'Stop' while it runs, the carrier stepping in the other radio's spectrum (50 places, the
    X6200's Carrier 25), Stop: off within 2 s on the dial and mode as before. The X6200 then Quick (the base's AM, 50
    places) and its Sweep kept over a GUI restart. Run while a TCI over keys n: 'SWR scan: not while transmitting or
    tuning'. The dial set out of the band mid-sweep: stopped ('Scan stopped'), off the air, the dial back. Put back"""
    H.owner_gate("hands", f"SWR Scan opened at the {n} (APP 1:6)")
    _owner_file("owner_ok_swr_scan", "the SWR scan's carrier stepping 50 kHz round 14.300 for up to 45 s into the "
                                     "pads (the X6100 at 0.1 W, the X6200 at its 1 W)")
    import orch_cov_ui as ou
    listener = _other(o, n)
    R, L = o.r[n], o.r[listener]
    f, out_f = (28400000, 29710000) if n == "x6200" else (14300000, OUT_OF_BAND)    # the band's top + 10 kHz
    m = MODE["NFM"] if n == "x6200" else MODE["AM"]
    no_tx = re.escape(f"No TX on {out_f / 1e6:.2f}")
    res = {}
    keep = {"swrscan_span": oa.cfg(R, "swrscan_span")}
    if n == "x6200":
        keep["swrscan_quick"] = oa.cfg(R, "swrscan_quick")
    try:
        with oa.cfg_kept(R, keep):
            if n == "x6200":
                with o.step(f"{n}: the session's first over at 0.1 W (the path proof)") as s:
                    _, total = bench.chain_gate(o.c, "radios")
                    pp = bench.path_proof(o.c, total, R, L, f, label=f"swrscan {n} path proof")
                    s.confirm(f"{pp['rise_db']} dB")
            bench.ensure(R, {"pwr": H.W})
            o.both({"pwr": H.W})
            _swr_open(o, n, f, m)
            with o.step(f"{n}: span 50 kHz{', Sweep Carrier' if n == 'x6200' else ''}") as s:
                _press_until(R, r"^Span", r"Span: 50 kHz", SWR_NAMES, tries=9)
                if n == "x6200":
                    _press_until(R, r"^Sweep", r"Sweep: Carrier", SWR_NAMES, tries=3)
                s.confirm("set")
            with o.step(f"{n} on {out_f / 1e6:.3f}: Run refused ('No TX on ...'), nothing keyed") as s:
                if str(oa.cfg(R, "tx_outside_bands")) != "0":
                    raise Refused(f"{n}: TX outside the bands is on: Run not pressed out of the band")
                o.both({"freq": out_f})
                t0 = time.time()
                k, lbl = _to_page(R, r"^Run", SWR_NAMES)
                oa.press(R, k, SWR_NAMES, rest=0.3)
                said = oa.wait_msg(R, t0, no_tx, 4)
                time.sleep(1.0)
                _, lbl2 = _to_page(R, r"^Run|^Stop", SWR_NAMES)
                if _keyed_since(R, t0) or lbl2 != "Run":
                    R.send("close")
                    raise Refused(f"{n}: Run on {out_f} keyed {_keyed_since(R, t0)}, F1 reads {lbl2!r}")
                res["refused"] = said
                o.both({"freq": f})
                s.confirm(said)
            with bench.apart({"mode": bench.STEPPED, "filter": bench.STEPPED},
                             f"swrscan {n}: the scan keys in its own mode (AM or FM), the listener as it was"):
                with _air(o, f"swrscan {n}", n, listener, H.W, key_s=45,
                          watch_w=1.0 if n == "x6200" else H.W) as watch:
                    with o.step(f"{n}: a 50 kHz sweep: on the air, the carrier stepping, Stop") as s:
                        sw = _scan(o, n, L, f, 32 if n == "x6200" else 20, watch,
                                   pwr_mid=0.5 if n == "x6200" else None)
                        res["sweep"] = sw
                        bad = []
                        if sw["label_while"] != "Stop":
                            bad.append(f"F1 read {sw['label_while']!r} while it ran")
                        if sw["off_s"] > 2.0 or not sw["back"]:
                            bad.append(f"Stop: off in {sw['off_s']} s, dial and mode back {sw['back']}")
                        want_places = 25 if n == "x6200" else 50
                        if sw["places"] < want_places * 0.6 or sw["places"] > want_places * 1.3 or \
                                sw["spread_khz"] < 30:
                            bad.append(f"{sw['places']} carrier places over {sw['spread_khz']} kHz in "
                                       f"{listener}'s spectrum ({want_places} wanted over ~50)")
                        if n == "x6200":
                            if sw["w"] is None or not 0.7 <= sw["w"] <= 1.4:
                                bad.append(f"the carrier {sw['w']} W at PWR 0.1 W (1 W wanted)")
                            if sw.get("w_after_mid") is None or not 0.7 <= sw["w_after_mid"] <= 1.4:
                                bad.append(f"PWR 0.5 W mid-sweep: the carrier {sw.get('w_after_mid')} W (held at 1 W)")
                        elif sw["w"] is not None and sw["w"] > 0.5:
                            bad.append(f"the carrier {sw['w']} W at PWR 0.1 W (the X6100's follows a lower PWR)")
                        if sw["swr_max"] is None or sw["swr_max"] > 1.5:
                            bad.append(f"its SWR read {sw['swr_max']} over the pads")
                        if bad:
                            raise Refused(f"{n}: " + "; ".join(bad))
                        s.confirm(str(sw))
                    if n == "x6200":
                        R.send("set pwr 1")
                        R.wait("PWR 0.1 again", lambda: abs(R.pwr() - H.W) < 0.05, 4)
                        with o.step(f"{n}: Sweep Quick: the base's AM sweep, 50 places") as s:
                            _press_until(R, r"^Sweep", r"Sweep: Quick", SWR_NAMES, tries=3)
                            q = _scan(o, n, L, f, 12, watch)
                            res["quick"] = q
                            if q["places"] < 30 or q["spread_khz"] < 30 or not q["back"]:
                                raise Refused(f"{n}: Quick: {q['places']} places over {q['spread_khz']} kHz, back "
                                              f"{q['back']}")
                            s.confirm(str(q))
                    with o.step(f"{n}: the dial set out of the band mid-sweep: stopped, said, the dial back") as s:
                        k, lbl = _to_page(R, r"^Run", SWR_NAMES)
                        t0 = time.time()
                        oa.press(R, k, SWR_NAMES, rest=0.2)
                        R.wait("on the air", lambda: R.tx or watch.why, 5)
                        time.sleep(4.0)
                        with bench.apart({"freq": bench.STEPPED}, f"swrscan {n}: its dial set out of the band alone"):
                            t1 = time.time()
                            R.send(f"set freq {out_f}")
                            R.wait("off the air", lambda: not R.tx, 3)
                            off_s = time.time() - t1
                            said = oa.wait_msg(R, t1, r"Scan stopped", 4)
                            time.sleep(1.0)
                            back = (int(R.state.get("freq", 0)), int(R.state.get("mode", -1)))
                            o.both({"freq": f, "mode": m})
                        res["out_mid"] = {"off_s": round(off_s, 2), "said": said, "back": back}
                        if off_s > 1.0 or back != (f, m):
                            raise Refused(f"{n}: the dial out of the band mid-sweep: off {off_s:.2f} s, dial and mode "
                                          f"{back} (wanted {(f, m)})")
                        s.confirm(str(res["out_mid"]))
            with o.step(f"{n} keyed by a TCI over: Run refused ('not while transmitting or tuning')") as s:
                o.both({"mode": MODE["USB-D"]})
                o.pair_alike()
                with _air(o, f"swrscan {n} tci", n, listener, H.W) as watch:
                    th = threading.Thread(target=lambda: bench.tci_send(R, [[1000, 4.0]], watch=watch), daemon=True)
                    th.start()
                    R.wait("on the air (TCI)", lambda: R.tx or watch.why, 6)
                    t0 = time.time()
                    k, lbl = _to_page(R, r"^Run", SWR_NAMES)
                    oa.press(R, k, SWR_NAMES, rest=0.3)
                    said = oa.wait_msg(R, t0, r"not while transmitting or tuning", 3)
                    _, lbl2 = _to_page(R, r"^Run|^Stop", SWR_NAMES)
                    th.join(20)
                    R.wait("off the air", lambda: not R.tx, 5)
                res["during_tx"] = said
                if lbl2 != "Run":
                    raise Refused(f"{n}: Run during TX left F1 reading {lbl2!r}")
                s.confirm(said)
            _close_app(o, R)
            if n == "x6200":
                with o.step(f"{n}: Sweep Quick kept over a GUI restart (planned)") as s:
                    q0 = oa.cfg(R, "swrscan_quick")
                    ou._restart(o, n, "swrscan: the Sweep's choice kept over a restart", "true")
                    q1 = oa.cfg(R, "swrscan_quick")
                    res["quick_kept"] = (q0, q1)
                    if str(q0) != "1" or str(q1) != "1":
                        raise Refused(f"{n}: Sweep Quick before the restart {q0}, after {q1}")
                    s.confirm("kept")
        return True, f"{n}'s SWR scan: refused out of the band and while keyed, swept and stopped, stopped by the " \
                     f"dial going out: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if (R.state.get("win") or "").lower().startswith("swr"):
            _close_app(o, R)
        oa.home_both(o)


# ==== WSPR ====

WSPR_DIAL = {160: 1836600, 80: 3568600, 60: 5287200, 40: 7038600, 30: 10138700, 20: 14095600, 17: 18104600,
             15: 21094600, 12: 24924600, 10: 28124600, 6: 50293000}
HOP_BANDS = [160, 80, 60, 40, 30, 20, 17, 15, 12, 10, 6]     # wspr/wspr_hop.c bands_tab, in slot order


def _hop_pick(bands, cycle):
    """wspr/wspr_hop.c wspr_hop_pick: the band index of the cycle that starts at cycle (UTC s)"""
    def use(i):
        return (bands >> (2 * i)) & 3 if 0 <= i < 11 else 0
    minute = (cycle % 3600) // 60
    slot = (minute % 20) // 2
    if use(slot) in (1, 2):
        return slot
    on = [i for i in range(11) if use(i) in (1, 2)]
    if not on:
        return -1
    offs = sum(1 for s in range(10) if use(s) not in (1, 2))
    before = sum(1 for s in range(10) if use(s) not in (1, 2) and s < slot)
    block = cycle // 1200
    return on[(block * offs + before) % len(on)]


def _wspr_open(o, n, dial=None):
    """The owner opens WSPR on n (hands), in the first 100 s of a cycle (nothing can be due before the next one); its
    state then: the WSPR window, USB-D. dial: where it was before (WSPR tunes the nearest of its list)"""
    r = o.r[n]
    if dial:
        bench.ensure(r, {"freq": dial})
    if _cycle_s() > 95:
        _wait_cycle(2, 60)
    _hands(o, r, "OPEN APP > MODES > WSPR (NOTHING ELSE)", "the WSPR window",
           lambda: (r.state.get("win") or "") == "WSPR", 300)
    r.wait("WSPR's dial", lambda: int(r.state.get("mode", -1)) == MODE["USB-D"], 6)
    bench.settled(r, still=1.0, timeout=5.0)


def _wspr_close(o):
    """WSPR closed on each radio it is open on, each kept on the dial and mode it was on there (bench.close_apps), as
    one guarded change"""
    o.changing += 1
    try:
        for r in o.r.values():
            if (r.state.get("win") or "") == "WSPR":
                try:
                    if not bench.close_apps(r):
                        o.st.ev(f"{r.name}: WSPR did not close", "bad")
                except Refused as e:
                    o.st.ev(f"{r.name}: {e}", "bad")
    finally:
        o.changing -= 1


def t_wspr_rx(o):
    """WSPR opened by the owner on both (hands), nothing sent (TX % 0 all along, nothing armed): each on 14.0956 USB-D
    from 14.200, TX % 0; BAND_UP and BAND_DOWN on both: 18.1046, back; the knob moves the TX offset, clamped at 1590 and
    1410 ('WSPR TX at 1590 Hz'); page 3's band table (frequency, use, slots, ATU) read, F2 Band to 40 m, F5 Go to: both
    on 7.0386; Hop on with every band RX (160 m and 60 m Off, 6 m RX): 'Hop, RX only', and at each of three cycle
    ends both radios hop to wspr_hop_pick's band (an Off slot shared in turn among them), never mid-cycle; Hop off.
    Settings put back, WSPR closed"""
    H.owner_gate("hands", "WSPR opened at each radio (APP > Modes > WSPR)")
    res = {}
    keep = {"wspr_tx_freq": None, "wspr_hop": None, "wspr_bands": None, "wspr_tx_pct": None}
    kept = {n: {k: oa.cfg(r, k) for k in keep} for n, r in o.r.items()}
    try:
        o.both({"freq": F_TEST, "mode": 2})
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "wspr-rx: the owner opens WSPR on one radio, then the other"):
            for n, r in _both(o):
                _wspr_open(o, n)
        with o.step("both in WSPR on 14.0956 USB-D, TX % 0") as s:
            for n, r in _both(o):
                pct = oa.cfg(r, "wspr_tx_pct")
                _, lbl = _to_page(r, r"^TX\s*\d+%", WSPR_NAMES)
                res[f"{n} open"] = (int(r.state.get("freq", 0)), int(r.state.get("mode", -1)), pct, lbl)
                if res[f"{n} open"][:2] != (14095600, 3) or str(pct) != "0" or lbl != "TX 0%":
                    raise Refused(f"{n}: WSPR opened on {res[f'{n} open']}")
            s.confirm(str({k: v for k, v in res.items() if k.endswith("open")}))
        with o.step("BAND_UP on both: 18.1046; BAND_DOWN: 14.0956") as s:
            def band(n, r, key, want):
                r.take_control()
                bench.tap(r, key)
                r.wait(f"{want}", lambda: int(r.state.get("freq", 0)) == want, 5)
                return want
            H.in_parallel(o, lambda n, r: band(n, r, "BAND_UP", 18104600))
            H.in_parallel(o, lambda n, r: band(n, r, "BAND_DOWN", 14095600))
            s.confirm("stepped and back")
        with o.step("the knob: the TX offset to 1590, 1410 at most") as s:
            def knob(n, r):
                t0 = time.time()
                for _ in range(4):
                    oa.turn(r, "main", 50, WSPR_NAMES, rest=0.3)
                hi = oa.wait_cfg(r, "1590 Hz", lambda v: str(v) == "1590", "wspr_tx_freq", 4)
                said = oa.wait_msg(r, t0, r"WSPR TX at 1590 Hz", 3)
                for _ in range(8):
                    oa.turn(r, "main", -50, WSPR_NAMES, rest=0.3)
                lo = oa.wait_cfg(r, "1410 Hz", lambda v: str(v) == "1410", "wspr_tx_freq", 4)
                bench.cfg_set(r, "wspr_tx_freq", kept[n]["wspr_tx_freq"])
                return {"hi": hi, "lo": lo, "said": said}
            res["knob"] = oa.each(o, knob)
            s.confirm(str(res["knob"]))
        with o.step("page 3's band table; Band 40 m, Go to: both on 7.0386; Go to 20 m back") as s:
            def page3(n, r, m):
                _to_page(r, r"^Go to", WSPR_NAMES)
                if m == 40:
                    p = oa.shot(o, r, "wspr page 3")
                    txt = oa.ocr(p, box=oa.WINDOW_BOX, psm=6, stretch=True)
                    if not (re.search(r"14[.,]0956", txt) and re.search(r"\bRX\b", txt) and
                            re.search(r"Stored|None", txt, re.I)):
                        raise Refused(f"{n}: page 3's table does not read frequency, use and ATU "
                                      f"({' '.join(txt.split())[:140]!r})")
                _press_until(r, r"^Band", rf"Band {m}m", WSPR_NAMES, tries=12)
                k, lbl = _to_page(r, r"^Go to", WSPR_NAMES)
                if lbl != f"Go to {m}m":
                    raise Refused(f"{n}: page 3's F5 reads {lbl!r}")
                oa.press(r, k, WSPR_NAMES, rest=0.5)
                r.wait(f"WSPR {m} m", lambda: int(r.state.get("freq", 0)) == WSPR_DIAL[m], 5)
                return int(r.state.get("freq", 0))
            res["goto40"] = H.in_parallel(o, lambda n, r: page3(n, r, 40), 60)
            res["goto20"] = H.in_parallel(o, lambda n, r: page3(n, r, 20), 60)
            s.confirm(str(res["goto40"]))
        with o.step("Hop on, every band RX (160 m, 60 m Off, 6 m RX): the slots' bands at three cycle ends") as s:
            bands = 0
            for i, m in enumerate(HOP_BANDS):
                bands |= (0 if m in (160, 60) else 1) << (2 * i)
            for n, r in o.r.items():
                bench.cfg_set(r, "wspr_bands", bands)
            _wait_cycle(10, 90)

            def hop_on(n, r):
                k, lbl = _to_page(r, r"^Hop", WSPR_NAMES)
                t0 = time.time()
                if lbl != "Hop On":
                    oa.press(r, k, WSPR_NAMES, rest=0.6)
                return oa.wait_msg(r, t0, r"Hop on: the band follows", 4)
            res["hop_said"] = H.in_parallel(o, hop_on)
            p = oa.shot(o, o.r[H.A], "wspr hop head")
            res["hop_head"] = " ".join(oa.ocr(p, box=HEAD_BOX, psm=6).split())[:80]
            samples = []            # (when, {radio: dial}) every half second over three cycle ends
            first = (int(time.time()) // 120 + 1) * 120
            with bench.apart({"freq": bench.STEPPED},
                             "wspr-rx: each radio's Hop moves its dial by its own clock at each cycle's end"):
                while time.time() < first + 2 * 120 + 15:
                    samples.append((time.time(), {n: int(r.state.get("freq", 0)) for n, r in o.r.items()}))
                    time.sleep(0.5)
            # a hop is asked once a cycle is over (WSPR_HOP_FROM_S 114.5 s): any change elsewhere in a cycle is wrong
            changes = []
            for n in o.r:
                last = None
                for t, fs in samples:
                    if last is not None and fs[n] != last:
                        changes.append({"radio": n, "cycle_s": round(t % 120, 1), "to": fs[n]})
                    last = fs[n]
            seen = []
            for cyc in (first, first + 120, first + 240):
                got = next((fs for t, fs in samples if t >= cyc + 10), None)
                want = WSPR_DIAL[HOP_BANDS[_hop_pick(bands, cyc)]]
                seen.append({"cycle": time.strftime("%H:%M", time.gmtime(cyc)), "want": want, "got": got})
            res.update(hops=seen, changes=changes)
            bad = [x for x in seen if x["got"] is None or set(x["got"].values()) != {x["want"]}]
            bad += [c for c in changes if not (c["cycle_s"] >= 113 or c["cycle_s"] < 4)]
            if not re.search(r"Hop.{0,3}RX only", res["hop_head"], re.I):
                bad.append({"head": res["hop_head"]})
            if bad:
                raise Refused(f"the hops: {bad}")
            s.confirm(str(seen))
        return True, f"WSPR on both: opened on 14.0956 at TX 0%, band keys, knob clamps, page 3's Go to, three hops " \
                     f"as the schedule: {res['hops']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _wspr_close(o)
        for n, r in o.r.items():
            for k, v in kept[n].items():
                try:
                    bench.cfg_set(r, k, v)
                except Refused:
                    pass
        oa.home_both(o)


@contextlib.contextmanager
def _wsprnet_catcher(o, r):
    """WSPRnet's uploads from r caught on this computer: r's /etc/hosts points wsprnet.org here (put back after), a
    listener on port 80 answers 200 and keeps each request line"""
    me = oa.ssh(r, "echo ${SSH_CLIENT%% *}").strip()
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", me):
        raise Refused(f"{r.name}: this computer's address as it sees it: {me!r}")
    got = []
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("0.0.0.0", 80))
    except OSError as e:
        srv.close()
        raise Refused(f"this computer cannot listen on port 80 for WSPRnet's catcher: {e}")
    srv.listen(4)
    srv.settimeout(0.5)
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                c, _ = srv.accept()
            except OSError:
                continue
            try:
                c.settimeout(3)
                data = c.recv(2048).decode(errors="replace")
                got.append((time.time(), data.split("\r\n", 1)[0]))
                body = "OK" * 40
                c.sendall(f"HTTP/1.0 200 OK\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n\r\n"
                          f"{body}".encode())
            except OSError:
                pass
            finally:
                c.close()
    threading.Thread(target=serve, daemon=True).start()
    with oa.file_kept(r, "/etc/hosts"):
        oa.ssh(r, f"echo '{me} wsprnet.org' >> /etc/hosts")
        try:
            yield got
        finally:
            stop.set()
            srv.close()


def _wspr_table(o, r, label):
    p = oa.shot(o, r, label)
    return oa.ocr(p, box=oa.WINDOW_BOX, psm=6) + "\n" + oa.ocr(p, box=oa.WINDOW_BOX, psm=11)


def _beacon(o, S, watch, secs=128):
    """S's TX next pressed and its beacon waited for: (on, off) of the beacon (off None: still on)"""
    k, lbl = _to_page(S, r"^TX next|^Stop TX", WSPR_NAMES)
    if lbl != "TX next":
        raise Refused(f"{S.name}: WSPR's TX next reads {lbl!r} before the press")
    oa.press(S, k, WSPR_NAMES, rest=0.5)
    _, lbl = _to_page(S, r"^TX next|^Stop TX", WSPR_NAMES)
    if lbl != "TX next (armed)":
        raise Refused(f"{S.name}: TX next pressed reads {lbl!r}")
    S.wait("the beacon on the air", lambda: S.tx or watch.why, secs)
    if watch.why:
        raise Refused(watch.why)
    return time.time()


def t_wspr_beacon(o, s, l):
    """WSPR's beacon from s to l, both opened by the owner (hands; owner_ok_wspr_tx: 111 s keyed at 0.1 W), the test
    calls on both, under the gates and a Watch: s's TX % left at 20 before it opens comes up 0; WSPR's Power steps 0.1
    .. 5 W round (s's PWR 0.5 W untouched) and stays at 0.1 W; TX % steps 10/20/33/50/0; TX next: armed, on the air at
    the next even minute, 'Stop TX' while on, at WSPR's 0.1 W (its meters) with PWR still 0.5, ~111 s, then TX next off
    and TX % 0; l's spectrum rises at the beacon's 1500 Hz, l decodes it at 1:54 ('WSPR: N spot'), its table s's call,
    grid and 20 dBm; l uploads it (caught here: rcall l's, tcall s's, rqrg 14.095600; 'Uploaded 1'); then Stop TX 8 s
    into a second beacon: off at once, 'TX stopped, TX % off'; and closing WSPR 8 s into a third: off at once, TX % 0"""
    H.owner_gate("hands", "WSPR opened at both radios (APP > Modes > WSPR) when the banners ask")
    _owner_file("owner_ok_wspr_tx", "WSPR beacons, 111 s keyed at 0.1 W into the pads, from WSPR opened at the radio")
    S, L = o.r[s], o.r[l]
    res = {}
    kept = {n: {k: oa.cfg(r, k) for k in ("wspr_tx_pct", "wspr_dbm", "wspr_tx_freq", "wspr_hop", "wspr_upload")}
            for n, r in o.r.items()}
    p0 = S.pwr()
    try:
        H.test_calls(o)
        call_s, call_l = oa.cfg(S, "callsign"), oa.cfg(L, "callsign")
        grid_s = (oa.cfg(S, "qth") or "")[:4].upper()
        o.both({"freq": F_TEST, "mode": 2, "pwr": 0.5})
        o.pair_alike()
        for r in (S, L):
            bench.cfg_set(r, "wspr_hop", 0)
            bench.cfg_set(r, "wspr_tx_freq", 1500)
        bench.cfg_set(S, "wspr_dbm", 20)
        bench.cfg_set(L, "wspr_upload", 1)
        with _wsprnet_catcher(o, L) as caught, \
                _air(o, f"wspr-beacon {s}>{l}", s, l, 0.5, key_s=118, watch_w=0.5) as watch:
            with o.step(f"{s}: TX % left at 20, then WSPR opened by the owner: TX % 0; {l} opened too") as s1:
                bench.cfg_set(S, "wspr_tx_pct", 20)
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 f"wspr-beacon: the owner opens WSPR on the {s}, then the {l}"):
                    _wspr_open(o, s)
                    pct = oa.wait_cfg(S, "TX % 0 at the open", lambda v: str(v) == "0", "wspr_tx_pct", 2)
                    _wspr_open(o, l)
                if (int(S.state.get("freq", 0)), int(L.state.get("freq", 0))) != (14095600, 14095600):
                    raise Refused(f"WSPR opened on {S.state.get('freq')} / {L.state.get('freq')}, not 14.0956")
                o.pair_alike()
                res["opened_pct"] = pct
                s1.confirm(f"TX % {pct}")
            with o.step(f"{s}: Power 0.1 to 5 W round, PWR untouched; back at 0.1 W") as s2:
                seen = []
                for _ in range(6):
                    k, lbl = _to_page(S, r"^Power", WSPR_NAMES)
                    seen.append(lbl)
                    oa.press(S, k, WSPR_NAMES, rest=0.5)
                _, lbl = _to_page(S, r"^Power", WSPR_NAMES)
                seen.append(lbl)
                res["power_labels"] = seen
                want = ["Power 0.1 W", "Power 0.2 W", "Power 0.5 W", "Power 1 W", "Power 2 W", "Power 5 W",
                        "Power 0.1 W"]
                if seen != want or str(oa.cfg(S, "wspr_dbm")) != "20" or abs(S.pwr() - 0.5) > 0.05:
                    raise Refused(f"{s}: WSPR's Power read {seen}, dBm {oa.cfg(S, 'wspr_dbm')}, PWR {S.pwr()}")
                s2.confirm(" -> ".join(seen))
            with o.step(f"{s}: TX % 10, 20, 33, 50, 0 (inside a cycle's first 90 s)") as s3:
                _wait_cycle(5, 80)
                seen = []
                for _ in range(5):
                    k, lbl = _to_page(S, r"^TX\s*\d+%", WSPR_NAMES)
                    oa.press(S, k, WSPR_NAMES, rest=0.4)
                    _, lbl = _to_page(S, r"^TX\s*\d+%", WSPR_NAMES)
                    seen.append((lbl, oa.cfg(S, "wspr_tx_pct")))
                res["pct_steps"] = seen
                if [x[0] for x in seen] != ["TX 10%", "TX 20%", "TX 33%", "TX 50%", "TX 0%"] or \
                        [str(x[1]) for x in seen] != ["10", "20", "33", "50", "0"]:
                    raise Refused(f"{s}: TX % stepped {seen}")
                s3.confirm(str(seen))
            with o.step(f"{s}: TX next: the beacon at the next even minute; {l} hears, decodes and uploads it") as s4:
                n_up0 = len(caught)
                t_on = _beacon(o, S, watch)
                res["on_at_cycle_s"] = round(t_on % 120, 1)
                time.sleep(3.0)
                _, lbl = _to_page(S, r"^TX next|^Stop TX", WSPR_NAMES)
                res["label_on_air"] = lbl
                S.wait("the beacon's end", lambda: not S.tx or watch.why, 118)
                t_off = time.time()
                res["beacon_s"] = round(t_off - t_on, 1)
                fr = [x[1] for x in _t_frames(S, t_on + 2, t_off - 1)]
                res["beacon_w"] = _median(fr)
                # WSPR turns its radio's spectrum off (dialog_wspr.c construct_cb): l's S-meter is the ear
                import orch_cable as oc
                quiet, loud = _median(oc.meters(L, t_on - 8, t_on - 1)), _median(oc.meters(L, t_on + 5, t_off - 5))
                res["l_rise_db"] = None if quiet is None or loud is None else round(loud - quiet, 1)
                res["pwr_after"] = S.pwr()
                _, lbl2 = _to_page(S, r"^TX next|^Stop TX", WSPR_NAMES)
                res.update(label_after=lbl2, pct_after=oa.cfg(S, "wspr_tx_pct"))
                said = oa.wait_msg(L, t_off, r"WSPR: [1-9]\d* spot", 12)
                res["decoded"] = said
                time.sleep(1.0)
                txt = _wspr_table(o, L, "wspr decode")
                line = next((x for x in txt.splitlines() if oa.squash(call_s) in oa.squash(x)), "")
                res["row"] = " ".join(line.split())[:100]
                t_up = time.time()
                while time.time() - t_up < 15 and not any("function=wspr&" in q for _, q in caught[n_up0:]):
                    time.sleep(0.5)
                ups = [q for _, q in caught[n_up0:] if "function=wspr&" in q]
                res["upload"] = ups[:2]
                stat = " ".join(oa.ocr(oa.shot(o, L, "wspr status"), box=(0, 330, 800, 430), psm=6).split())
                res["status_line"] = stat[:100]
                bad = []
                if not 0.5 <= res["on_at_cycle_s"] <= 3.5:
                    bad.append(f"on the air {res['on_at_cycle_s']} s into its cycle (1 s wanted)")
                if lbl != "Stop TX":
                    bad.append(f"TX next read {lbl!r} on the air")
                if not 105 <= res["beacon_s"] <= 115:
                    bad.append(f"the beacon {res['beacon_s']} s long")
                if res["beacon_w"] is not None and res["beacon_w"] > (0.35 if s == "x6200" else 0.5):
                    bad.append(f"the beacon {res['beacon_w']} W (WSPR's 0.1 W, PWR 0.5)")
                if abs(res["pwr_after"] - 0.5) > 0.05:
                    bad.append(f"PWR {res['pwr_after']} after the beacon (0.5 before)")
                if lbl2 != "TX next" or str(res["pct_after"]) != "0":
                    bad.append(f"after it TX next {lbl2!r}, TX % {res['pct_after']}")
                if res["l_rise_db"] is None or res["l_rise_db"] < 15:
                    bad.append(f"{l}'s S-meter rose {res['l_rise_db']} dB in the beacon")
                if not line or not re.search(r"\b20\b", line) or (grid_s and oa.squash(grid_s) not in oa.squash(line)):
                    bad.append(f"{l}'s table has no row of {call_s} with its grid and 20 dBm ({res['row']!r})")
                if not ups or f"tcall={call_s}" not in ups[0] or f"rcall={call_l}" not in ups[0] or \
                        "rqrg=14.095600" not in ups[0]:
                    bad.append(f"the upload caught: {ups[:1]}")
                if not re.search(r"Uploaded\s*[1-9]", stat):
                    bad.append(f"{l}'s status line {stat[:60]!r}")
                if bad:
                    raise Refused("; ".join(bad))
                s4.confirm(f"on {res['on_at_cycle_s']} s in, {res['beacon_s']} s, {res['beacon_w']} W; {said}; "
                           f"uploaded")
            with o.step(f"{s}: Stop TX 8 s into a second beacon: off at once, TX % off") as s5:
                _beacon(o, S, watch)
                time.sleep(8.0)
                k, lbl = _to_page(S, r"^Stop TX", WSPR_NAMES)
                t0 = time.time()
                oa.press(S, k, WSPR_NAMES, rest=0.1)
                S.wait("off the air (Stop TX)", lambda: not S.tx, 2)
                off_s = time.time() - t0
                said = oa.wait_msg(S, t0, r"TX stopped, TX % off", 3)
                _, lbl2 = _to_page(S, r"^TX next|^Stop TX", WSPR_NAMES)
                res["stop_tx"] = {"off_s": round(off_s, 2), "said": said, "label": lbl2,
                                  "pct": oa.cfg(S, "wspr_tx_pct")}
                if off_s > 1.0 or lbl2 != "TX next" or str(res["stop_tx"]["pct"]) != "0":
                    raise Refused(f"{s}: Stop TX: {res['stop_tx']}")
                s5.confirm(str(res["stop_tx"]))
            with o.step(f"{s}: WSPR closed 8 s into a third beacon: off at once, TX % 0") as s6:
                _beacon(o, S, watch)
                time.sleep(8.0)
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 f"wspr-beacon: the {s}'s WSPR closed by itself mid-beacon (its Sentry's dial back)"):
                    t0 = time.time()
                    S.send("close")
                    S.wait("off the air (closed)", lambda: not S.tx, 2)
                    off_s = time.time() - t0
                    res["close"] = {"off_s": round(off_s, 2), "pct": oa.cfg(S, "wspr_tx_pct")}
                    _wspr_close(o)
                    oa.align(o, 14095600, MODE["USB-D"])
                if off_s > 1.0 or str(res["close"]["pct"]) != "0":
                    raise Refused(f"{s}: closing WSPR mid-beacon: {res['close']}")
                s6.confirm(str(res["close"]))
        return True, f"WSPR {s}>{l}: opened at TX 0%, Power and TX % stepped, a beacon at 0.1 W decoded and " \
                     f"uploaded, Stop TX and closing ended the next at once", res
    except Refused as e:
        return False, str(e), res
    finally:
        _wspr_close(o)
        for n, r in o.r.items():
            for k, v in kept[n].items():
                try:
                    bench.cfg_set(r, k, v)
                except Refused:
                    pass
        try:
            bench.ensure(S, {"pwr": p0})
        except Refused:
            pass
        oa.home_both(o)


XV_WSPR = 144124600             # a 2 m WSPR dial whose IF (shift 116 MHz) is 10 m's WSPR dial, 28.1246
XV_SHIFT = 116000000


def t_wspr_xvtr(o, s, l):
    """WSPR on a transverter band at its limit (hands; owner_ok_wspr_tx): s's list given a 2 m WSPR dial (144.1246,
    PUT /api/digital_modes, deleted after) and transverter 0 144-146 MHz on a 116 MHz shift with a 0.1 W limit; WSPR
    opened there by the owner, its Power 1 W (30 dBm); l's WSPR on 10 m's 28.1246, where s's IF lands. TX next: s's
    beacon goes out at the limit (its meters 0.1 W and under, PWR held at 0.1 W) and l decodes it as 30 dBm: the
    beacon reports WSPR's own Power. Settings and the list put back"""
    H.owner_gate("hands", "WSPR opened at both radios (APP > Modes > WSPR) when the banners ask")
    _owner_file("owner_ok_wspr_tx", "WSPR beacons, 111 s keyed at 0.1 W into the pads, from WSPR opened at the radio")
    S, L = o.r[s], o.r[l]
    res = {}
    kept = {n: {k: oa.cfg(r, k) for k in ("wspr_tx_pct", "wspr_dbm", "wspr_hop", "wspr_upload")}
            for n, r in o.r.items()}
    added = None
    p0 = S.pwr()
    try:
        H.test_calls(o)
        call_s = oa.cfg(S, "callsign")
        st, a = oa.http_json(S, "/api/digital_modes", "PUT", {"label": "WSPR 2m bench", "freq": XV_WSPR, "mode": 3,
                                                              "type": 4})
        if st not in (200, 201):
            raise Refused(f"{s}: PUT /api/digital_modes {st} {str(a)[:80]}")
        st, lst = oa.http_json(S, "/api/digital_modes")
        added = next((x["id"] for x in (lst if isinstance(lst, list) else [])
                      if int(x.get("freq") or 0) == XV_WSPR and int(x.get("type") or -1) == 4), None)
        if added is None:
            raise Refused(f"{s}: the 2 m WSPR dial not in the list after its PUT")
        for r in (S, L):
            bench.cfg_set(r, "wspr_hop", 0)
            bench.cfg_set(r, "wspr_upload", 0)
        with oa.cfg_kept(S, {"transverter_0_from": 144000000, "transverter_0_to": 146000000,
                             "transverter_0_shift": XV_SHIFT, "transverter_0_pwr_max": 0.1, "wspr_dbm": 30}):
            o.both({"freq": 28124000, "mode": 2})
            o.pair_alike()
            with bench.apart({"freq": [(144124000, 28124000), (XV_WSPR, XV_WSPR - XV_SHIFT)]},
                             f"wspr-xvtr: the {s} on 2 m through its 10 m IF, the {l} on the IF"):
                bench.ensure(S, {"freq": 144124000, "mode": 2})
                S.wait("PWR held at the limit", lambda: abs(S.pwr() - 0.1) < 0.05, 6)
                try:
                    _xvtr_air(o, s, l, S, L, res, call_s)
                finally:                # off the transverter band before its range goes: both on the IF, alike
                    _wspr_close(o)
                    bench.ensure(S, {"freq": XV_WSPR - XV_SHIFT, "mode": int(L.state.get("mode", 3))})
        return True, f"WSPR {s}>{l} on a transverter band: the beacon at the 0.1 W limit ({res['w_median']} W), " \
                     f"reported as 30 dBm", res
    except Refused as e:
        return False, str(e), res
    finally:
        _wspr_close(o)
        if added is not None:
            oa.http_json(S, f"/api/digital_modes/{added}", "DELETE")
        for n, r in o.r.items():
            for k, v in kept[n].items():
                try:
                    bench.cfg_set(r, k, v)
                except Refused:
                    pass
        try:
            bench.ensure(S, {"pwr": p0})
        except Refused:
            pass
        oa.home_both(o)


def _xvtr_air(o, s, l, S, L, res, call_s):
    """wspr-xvtr's opening and beacon, under the gates (s on 2 m through its IF, l on the IF)"""
    with _air(o, f"wspr-xvtr {s}>{l}", s, l, 0.1, key_s=118, rf_hz=XV_WSPR - XV_SHIFT) as watch:
        with o.step(f"WSPR opened by the owner: {s} on 144.1246, {l} on 28.1246") as s1:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "wspr-xvtr: the owner opens WSPR on each radio"):
                _wspr_open(o, s)
                _wspr_open(o, l)
            got = (int(S.state.get("freq", 0)), int(L.state.get("freq", 0)))
            res["dials"] = got
            if got != (XV_WSPR, XV_WSPR - XV_SHIFT):
                raise Refused(f"WSPR opened on {got}, not ({XV_WSPR}, {XV_WSPR - XV_SHIFT})")
            # the receivers alike but for the dial (the Watch compares them as s keys)
            bench.ensure(S, {k: bench._value(L, k) for k in bench.PAIR_SET
                             if k not in ("freq", "mode") and bench._value(L, k) is not None})
            _, lbl = _to_page(S, r"^Power", WSPR_NAMES)
            if lbl != "Power 1 W":
                raise Refused(f"{s}: WSPR's Power reads {lbl!r}, not 1 W")
            s1.confirm(f"{got}, Power 1 W, PWR {S.pwr()}")
        with o.step(f"{s}'s beacon at the 0.1 W limit; {l} decodes 30 dBm") as s2:
            t_on = _beacon(o, S, watch)
            S.wait("the beacon's end", lambda: not S.tx or watch.why, 118)
            t_off = time.time()
            fr = [x[1] for x in _t_frames(S, t_on + 2, t_off - 1)]
            res.update(beacon_s=round(t_off - t_on, 1), w_median=_median(fr), w_max=max(fr, default=None),
                       pwr=S.pwr())
            said = oa.wait_msg(L, t_off, r"WSPR: [1-9]\d* spot", 12)
            time.sleep(1.0)
            txt = _wspr_table(o, L, "wspr xvtr decode")
            line = next((x for x in txt.splitlines() if oa.squash(call_s) in oa.squash(x)), "")
            res.update(decoded=said, row=" ".join(line.split())[:100])
            bad = []
            if res["w_median"] is not None and res["w_median"] > (0.2 if s == "x6200" else 0.5):
                bad.append(f"the beacon {res['w_median']} W through the 0.1 W limit (WSPR asked 1 W)")
            if abs(res["pwr"] - 0.1) > 0.05:
                bad.append(f"PWR {res['pwr']} on the limited band")
            if not line or not re.search(r"\b30\b", line):
                bad.append(f"{l}'s table has no row of {call_s} at 30 dBm ({res['row']!r})")
            if bad:
                raise Refused("; ".join(bad))
            s2.confirm(f"{res['w_median']} W, decoded {res['row']!r}")


def _atu_rule_steps(o, n, R, res, watch):
    """wspr-atu-rule's steps under its gates and declaration: WSPR opened, 40 m's ATU column, the ATU on, TX next
    armed, Hop on; the hop to 40 m said RX only, nothing keyed for two cycles"""
    _wspr_open(o, n)
    with o.step(f"{n}: page 3: no ATU match at 40 m; the ATU on; TX next armed; Hop on") as s:
        _press_until(R, r"^Band", r"Band 40m", WSPR_NAMES, tries=12)
        R.send("set atu 1")
        R.wait("the ATU on", lambda: R.state.get("atu") == 1, 4)
        time.sleep(1.5)
        txt = oa.ocr(oa.shot(o, R, "wspr atu column"), box=oa.WINDOW_BOX, psm=6, stretch=True)
        row = next((x for x in txt.splitlines() if re.search(r"\b40\s*m", x)), "")
        res["row40"] = " ".join(row.split())
        if re.search(r"Stored", row, re.I) or not re.search(r"None", row, re.I):
            raise Refused(f"{n}: page 3's 40 m row reads {res['row40']!r}: a match stored (or unread), "
                          f"the rule cannot be shown here")
        _wait_cycle(10, 90)
        _beacon_arm(R)
        t0 = time.time()
        k, lbl = _to_page(R, r"^Hop", WSPR_NAMES)
        if lbl != "Hop On":
            oa.press(R, k, WSPR_NAMES, rest=0.6)
        s.confirm(f"40 m: {res['row40']!r}")
    with o.step(f"{n}: the hop to 40 m says RX only, nothing keyed for two cycles, TX next armed") as s:
        said = oa.wait_msg(R, t0, r"40m: no ATU match stored, RX only", 130)
        R.wait("on 40 m", lambda: int(R.state.get("freq", 0)) == WSPR_DIAL[40], 20)
        head = " ".join(oa.ocr(oa.shot(o, R, "wspr atu head"), box=HEAD_BOX, psm=6).split())
        t1 = time.time()
        while time.time() - t1 < 250:
            if R.tx or watch.why:
                R.send("close")
                raise Refused(f"{n} WENT ON THE AIR on 40 m with the ATU on and no match stored")
            time.sleep(0.5)
        _, lbl = _to_page(R, r"^TX next|^Stop TX", WSPR_NAMES)
        res.update(said=said, head=head[:80], label=lbl)
        if not re.search(r"Hop.{0,3}RX only", head, re.I):
            raise Refused(f"{n}: the head reads {head[:60]!r}, not 'Hop, RX only'")
        if lbl != "TX next (armed)":
            raise Refused(f"{n}: TX next reads {lbl!r} after two cycles on 40 m (armed wanted)")
        s.confirm(str(res))


def t_wspr_atu_rule(o, n):
    """WSPR's Hop with the ATU on (hands; owner_ok_wspr_tx, as it would key were the rule broken): only 40 m in use,
    RX+TX, with no ATU match stored for 7.0386 (page 3 says None), the ATU switched on (its setting only, never a
    tune), TX next armed, Hop on: the hop goes to 40 m saying '40m: no ATU match stored, RX only', the head says 'Hop,
    RX only', and n stays off the air for two cycles with TX next still armed. ATU off, settings put back"""
    H.owner_gate("hands", f"WSPR opened at the {n} (APP > Modes > WSPR) when the banner asks")
    _owner_file("owner_ok_wspr_tx", "WSPR beacons, 111 s keyed at 0.1 W into the pads, from WSPR opened at the radio")
    listener = _other(o, n)
    R = o.r[n]
    res = {}
    kept = {k: oa.cfg(R, k) for k in ("wspr_tx_pct", "wspr_dbm", "wspr_hop", "wspr_bands", "wspr_upload")}
    atu0 = R.state.get("atu")
    try:
        o.both({"freq": F_TEST, "mode": 2, "pwr": H.W, "atu": 0})
        o.pair_alike()
        bench.cfg_set(R, "wspr_dbm", 20)
        bench.cfg_set(R, "wspr_hop", 0)
        bench.cfg_set(R, "wspr_upload", 0)
        bands = 2 << (2 * HOP_BANDS.index(40))
        bench.cfg_set(R, "wspr_bands", bands)
        with _air(o, f"wspr-atu-rule {n}", n, listener, H.W, key_s=118) as watch:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             f"wspr-atu-rule: WSPR's Hop moves the {n} alone, its ATU on"):
                try:
                    _atu_rule_steps(o, n, R, res, watch)
                finally:              # inside the declaration: the ATU off, WSPR closed, both on one dial
                    R.send("set atu 0")
                    _wspr_close(o)
                    o.both({"freq": F_TEST, "mode": 2})
        return True, f"{n}: Hop on 40 m with the ATU on and no match received only: {res.get('said')!r}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _wspr_close(o)
        try:
            bench.ensure(R, {"atu": int(atu0 or 0)})
        except Refused as e:
            o.st.ev(f"{n}: the ATU not put back: {e}", "bad")
        for k, v in kept.items():
            try:
                bench.cfg_set(R, k, v)
            except Refused:
                pass
        oa.home_both(o)


def _beacon_arm(r):
    k, lbl = _to_page(r, r"^TX next|^Stop TX", WSPR_NAMES)
    if lbl == "TX next":
        oa.press(r, k, WSPR_NAMES, rest=0.5)
    _, lbl = _to_page(r, r"^TX next|^Stop TX", WSPR_NAMES)
    if lbl != "TX next (armed)":
        raise Refused(f"{r.name}: TX next reads {lbl!r} after the press")


# ==== the coverage map and the rows ====

_CIV_FULL = ["btcat-paired-only", "btcat-ci-v-over-rfcomm", "civ-read-freq-mode", "civ-set-freq-mode",
             "civ-transceive", "civ-vfo", "civ-split-step-att", "civ-levels", "civ-funcs", "civ-id",
             "civ-band-filter-data", "civ-sel-vfo", "civ-scope-stubs", "civ-rit", "civ-unknown-ng"]

COVERS = {
    # the rest of btcat-spp: USB CAT at 19200 needs a USB host on the CAT port, three Bluetooth clients three devices
    "btcat-civ x6100": (_CIV_FULL, ["btcat-spp"]),
    "btcat-civ x6200": (_CIV_FULL, ["btcat-spp"]),
    "civ-ptt x6100": (["civ-ptt", "civ-meters"], []),
    "civ-ptt x6200": (["civ-ptt", "civ-meters"], []),
    "bt-tci x6100": (["bt-tci-websocket", "bt-tci-follows-tci-switch"], []),
    "bt-tci x6200": (["bt-tci-websocket", "bt-tci-follows-tci-switch"], []),
    # the watchdog's 0.5 s without TX audio and its 3 minutes: not here (a client sending TCI audio over RFCOMM)
    "bt-tci-tx x6100": (["bt-tci-ask-before-tx"], ["bt-tci-ptt-watchdog"]),
    "bt-tci-tx x6200": (["bt-tci-ask-before-tx"], ["bt-tci-ptt-watchdog"]),
    # 'not with Screen always off' not tried
    "tci-wakes-screen": ([], ["tci-freq-wakes-screen"]),
    # Settings' Forget all not pressed (the admin's revoke is)
    "tci-ask-forget x6100": ([], ["tci-ask-forget"]),
    "tci-ask-forget x6200": ([], ["tci-ask-forget"]),
    "tci-vfo-knob": ([], ["tci-vfo-knob"]),
    # the RTL only: a HackRF, bladeRF, GNS 5890, microADSB need the owner's plugging (sdr-hackrf, sdr-bladerf); the
    # brown-out itself needs an overloaded hub (the owner): the patched kernel checked
    "sdr-rtl": ([], ["sdr-device-support", "sdr-hub-brownout-kernel"]),
    # 'THE RTL-SDR SENDS NOTHING' and a busy hub mate cannot be made on demand
    "sdr-stall-bounce": ([], ["sdr-stuck-rtl-recovery"]),
    "sdr-hackrf": (["sdr-open-priority", "sdr-hackrf-rx"], ["sdr-device-support"]),
    # the firmware write is the owner's (only its log read); the dropped-off message needs the board on HOST power
    "sdr-bladerf": (["sdr-bladerf-fpga"], ["sdr-bladerf-power", "sdr-bladerf-fw-update", "sdr-device-support"]),
    # 'A DMR CHANNEL: RECEIVE ONLY' needs a TX-capable SDR (HackRF, bladeRF) on HOST
    "sdr-dmr-presets": ([], ["dmr-presets"]),
    # the digital mark (three syncs in 1.2 s) needs a digital signal: dv-dmr's replays
    "sdr-dsdfme": ([], ["dsdfme-processes"]),
    # the readings' count (25/50/100) is the TX tests', 100 from 1000 kHz wider than a listener's spectrum
    "swrscan-axis": (["swrscan-band-limited"], ["swrscan-span-scale", "swrscan-x6200-sweep-mode"]),
    # without base data and data stopping mid-scan cannot be made on demand
    "swrscan x6100": (["swrscan-run-stop"], ["swrscan-span-scale", "swrscan-refusals"]),
    "swrscan x6200": (["swrscan-run-stop", "swrscan-x6200-sweep-mode"], ["swrscan-span-scale", "swrscan-refusals"]),
    "wspr-rx": (["wspr-knob-offset", "wspr-hop", "wspr-hop-bands-page3"], ["wspr-open"]),
    # 'without callsign or locator it says which' and compound calls need WSPR opened again on other settings
    "wspr-beacon x6100>x6200": (["wspr-open", "wspr-rx-decode", "wspr-power", "wspr-stop-tx", "wspr-upload"],
                                ["wspr-tx-percent-next"]),
    "wspr-beacon x6200>x6100": (["wspr-open", "wspr-rx-decode", "wspr-power", "wspr-stop-tx", "wspr-upload"],
                                ["wspr-tx-percent-next"]),
    "wspr-xvtr x6100>x6200": (["transverter-wspr-at-limit"], []),
    "wspr-xvtr x6200>x6100": (["transverter-wspr-at-limit"], []),
    "wspr-atu-rule x6100": (["wspr-hop-atu-rule"], []),
    "wspr-atu-rule x6200": (["wspr-hop-atu-rule"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    rows = []
    for n in (A, B):
        o_ = B if n == A else A
        N, O = n.upper(), o_.upper()
        rows += [
            Test(f"btcat-civ {n}", "both RX", f"the {N}'s Bluetooth CAT with the {O} as its host: unpaired refused, "
                 f"SDP, alias, paired in its window, every CI-V command against its state, the clients file; "
                 f"unpaired after", lambda o, n=n: t_btcat_civ(o, n), 240),
            Test(f"civ-ptt {n}", f"{N} TX, {O} RX", "CI-V 1C over Bluetooth: refused locked and on 14.360, keyed "
                 "and unkeyed at 0.1 W on 29.600 FM, its TX meters", lambda o, n=n: t_civ_ptt(o, n), 180),
            Test(f"bt-tci {n}", "both RX", f"TCI over Bluetooth to the {N}: refused unpaired, 101 and the greeting "
                 f"paired, logged; Listen only held; TCI off closes and refuses it", lambda o, n=n: t_bt_tci(o, n),
                 200),
            Test(f"bt-tci-tx {n}", f"{N} TX, {O} RX", f"a Bluetooth TCI client of the {N}: asked, Always kept; its TX "
                 f"ended by a dropped link and by silence; the GUI restarted after (planned)",
                 lambda o, n=n: t_bt_tci_tx(o, n), 260),
            Test(f"tci-ask-forget {n}", f"{N} TX, {O} RX", f"a TCI client allowed always on the {N}, revoked by the "
                 f"admin: asked again on its open connection, nothing keyed", lambda o, n=n: t_tci_ask_forget(o, n),
                 90),
            Test(f"swrscan {n}", f"{N} TX, {O} RX", f"the {N}'s SWR scan opened by the owner: refused out of the band "
                 f"and while keyed, a 50 kHz sweep stepping in the {O}'s spectrum, Stop, the dial out mid-sweep",
                 lambda o, n=n: t_swrscan(o, n), 600 if n == B else 420),
            Test(f"wspr-atu-rule {n}", f"{N} TX, {O} RX", f"WSPR's Hop on 40 m with the ATU on and no match stored on "
                 f"the {N}: RX only, nothing keyed, TX next armed", lambda o, n=n: t_wspr_atu_rule(o, n), 600),
        ]
    for s, l in ((A, B), (B, A)):
        S, L = s.upper(), l.upper()
        rows += [
            Test(f"wspr-beacon {s}>{l}", f"{S} TX, {L} RX", "WSPR opened by the owner: TX % 0 at the open, Power and "
                 "TX % stepped, a 0.1 W beacon decoded and uploaded (caught here), Stop TX and closing end the next",
                 lambda o, s=s, l=l: t_wspr_beacon(o, s, l), 1000),
            Test(f"wspr-xvtr {s}>{l}", f"{S} TX, {L} RX", "WSPR on a 2 m transverter band with a 0.1 W limit: the "
                 "beacon at the limit, decoded as WSPR's 30 dBm", lambda o, s=s, l=l: t_wspr_xvtr(o, s, l), 600),
        ]
    rows += [
        Test("tci-wakes-screen", "both, one at a time", "the screensaver on each radio ended by a TCI client's dial "
             "change (the bench's link closed meanwhile, planned)", t_tci_wakes_screen, 260),
        Test("tci-vfo-knob", "both RX", "the VFO-Knob on the network turned by the owner: the dial follows over TCI",
             t_tci_vfo_knob, 320),
        Test("sdr-rtl", "both RX", "each RTL-SDR named in lsusb, the daemon's log and page B; the kernel's musb fixes; "
             "the SDR helpers load", t_sdr_rtl, 40),
        Test("sdr-stall-bounce", "both RX", "the daemon's stall test: the RTL's port bounced and back, once a minute at "
             "most, never 'authorized'", t_sdr_stall_bounce, 120),
        Test("sdr-hackrf", "both RX", "a HackRF plugged beside the X6200's RTL by the owner: opened first, named, at "
             "2 MS/s; B's picture", t_sdr_hackrf, 600),
        Test("sdr-bladerf", "both RX", "a bladeRF on the X6200's HOST: its FPGA image missing said, put back: opened on "
             "its DC jack", t_sdr_bladerf, 600),
        Test("sdr-dmr-presets", "both RX", "B's DMR 70 CM, UHF LMR, VHF LMR presets; G's DMR CALL 441.000 receive only",
             t_sdr_dmr_presets, 150),
        Test("sdr-dsdfme", "both RX", "three dsd-fme while B listens in NFM, none a minute after WFM",
             t_sdr_dsdfme, 150),
        Test("swrscan-axis", "both, one at a time", "SWR Scan opened by the owner, nothing sent: spans, scale, sweep, "
             "the plot inside the band list's band", t_swrscan_axis, 600),
        Test("wspr-rx", "both RX", "WSPR opened by the owner on both: 14.0956 at TX 0%, band keys, the knob's clamps, "
             "page 3's Go to, three hops by the schedule", t_wspr_rx, 1100),
    ]
    return rows
