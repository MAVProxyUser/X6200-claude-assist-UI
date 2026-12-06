"""TX, CW, the radio core, Settings > TX Cal, the radio's inputs, the CW Keyboard, the CW Trainer and the SWR scan: the
third wave's features of those areas (2026-11-28), the ones no orc test covered (the 1:1 suite's checks ported:
cw-iambic, cw-keyboard, cw-messages, cw-trainer) and the ones the orc covered only in part, each confirmed whole here
(doing again what the partial test did, by calling it, where the whole needs it). The earlier tests are left as they
are; this module only adds.

Each test judges itself from what the radio says exactly where it can: its state line, its message box (the remote's
msg lines), its settings by database name (cfg?), the remote's err lines and fkeys?, its logs and params.db over SSH
(read only but for what a test puts back), TCI, rigctl, the configurator socket, the other radio's spectrum and
decoder over the cable; a picture read by OCR only where nothing else shows it (the CW Keyboard's head, MSG > CW's
list). What a healthy radio on this bench cannot be made to do (its base's data stopping, a WR12 not answering, a
3-minute PTT under the Watch's 16 s) is confirmed by the GUI's own host tests in tools/ beside what the radio shows;
each such step says so.

Safety (the bench's, absolute): every transmission through the bench's gates (orch's over(), orch_cable.session, the
earlier waves' tests called as they are: the cable's word, 0.1 W, amateur bands only, one radio on the air at a time,
the Watch); TUNE at its own 0.1 W; the radio's own ATU tune only behind owner_ok_atu_tune; the bench keys nothing on CB,
GMRS or outside the amateur bands, not even at 0 W: the refusals tried there are refusals (TX outside ham bands
checked off first), and the one step that keys outside them (the X6200's trainer sidetone on 9.500 MHz) is the
owner's own paddle behind the owner's own file (owner_ok_trainer_oob); the X6100's LOCK restart only behind
owner_ok_lock_restart with the radio on its supply. Every setting, file and band memory a test changes is put back as
found (params.db copied to /mnt/bench_backups first where rows are written), and every test ends with both radios on
the Sentry's page A (orch_cov_apps.home_both).

A GUI hook that would spare the owner a step (no test fails for want of it): the remote's "hkey F3 1|0", the H-22's
F3, which txcore3-handmic-f-keys could then press itself (txcore3-handmic-owner asks the owner meanwhile).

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
import orch_cable as oc

H = None                        # the running orch module (orch.py: orch_cov_x_txcore3.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "..")

F_CW = 14040000                 # the bench's CW frequency
F_USB = 14200000                # the bench's voice frequency
F_LINE = 14050000               # the main screen's CW line: inside 20 m's CW segment on every band plan
F_CB = 27185000                 # CB 19: refusals only, nothing keyed there
LSB, LSB_D, USB, USB_D, CW, CWR, AM, NFM, WFM = 0, 1, 2, 3, 4, 5, 6, 7, 9
LOG = "/tmp/x6100_log.txt"      # the GUI's log
BASE_LOG = "/mnt/base_i2c.log"  # the base's log
BK = "/mnt/bench_backups"       # the radios' backups (the data partition), never /root
TRAIN_W = 0.05                  # KEY Train's 0 W: the meter at most this
QUIET_DB = 10                   # nothing heard: the listener's spectrum under this over its quiet
HEARD_DB = 15                   # heard: this far over its quiet
HANDS_S = 240                   # an owner's step waited for this long
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError)
# cfg/encoder_bind_types.h: the binds by position (CTRL_AGC 55, then PRE, ATT, ATU, STEP)
AGC_I, PRE_I, ATT_I, ATU_I, STEP_I = 55, 56, 57, 58, 59
STEPS = (10, 100, 500, 1000, 5000, 10000, 25000, 100000)      # cfg/freq_steps.c, Tuning steps' whole list
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108    # linux/input-event-codes.h: the keyboard's arrows


# ---- the earlier waves' modules, by import (orch sets their H before this module's tests run) ----

def _wc():
    import orch_cov_w_cwtx as m
    return m


def _ws():
    import orch_cov_w_screens as m
    return m


def _bi():
    import orch_cov_w_btinput as m
    return m


def _pt():
    import orch_cov_p_tx as m
    return m


def _cs():
    import orch_cov_w_catsdr as m
    return m


# ---- small helpers ----

def _other(n):
    return H.B if n == H.A else H.A


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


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


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def _until(cond, secs, every=0.2):
    end = time.time() + secs
    while time.time() < end:
        try:
            if cond():
                return True
        except CATCH:
            pass
        time.sleep(every)
    return False


def _host(d, target="test", timeout=600):
    """The GUI's own host test in tools/d (make -s TARGET): its output's tail; Refused when it fails. One that builds
    only on Linux runs on the X6100 (radio_checks.sh) or is judged by CI's Host checks on its sources as now
    (oa.host_test)"""
    return oa.host_test(d, target, timeout=timeout)


def _host_run(d, build, run, timeout=600):
    """A host test built by make (target build) and run as given (a list, in tools/d): its output's tail (one that
    builds only on Linux: as oa.host_test judges it)"""
    return oa.host_test(d, build, run=run, timeout=timeout)


def _sql(r, q):
    """A read of r's params.db (read only)"""
    return oa.ssh(r, f"sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db \"{q}\"; true", 20).strip()


def _prow(r, name):
    """params.db's row for name: its value as text, None when there is no row"""
    out = oa.ssh(r, f"sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db \"select 'V:' || val from params where "
                    f"name='{name}'\"; true", 20).strip()
    return out[2:] if out.startswith("V:") else None


def _sqlw(q):
    """A write to params.db as one shell line (run between a GUI's stop and its start: the GUI is not writing)"""
    return f"sqlite3 -cmd '.timeout 3000' /mnt/params.db \"{q}\""


def _row_sql(name, val):
    """The params row name put as val (None: no row)"""
    if val is None:
        return _sqlw(f"delete from params where name='{name}'")
    v = val if re.fullmatch(r"-?\d+(\.\d+)?", str(val)) else f"'{val}'"
    return _sqlw(f"insert or replace into params(name, val) values('{name}', {v})")


def _backup_db(r, tag):
    oa.ssh(r, f"mkdir -p {BK} && sqlite3 -cmd '.timeout 3000' /mnt/params.db \".backup {BK}/params-{tag}.db\"", 30)


def _log_n(r, pattern, path=LOG):
    """How many lines of the GUI's log (or path) match pattern (grep -E)"""
    out = oa.ssh(r, f"grep -cE '{pattern}' {path} 2>/dev/null; true", 20).strip()
    return int(out) if out.isdigit() else 0


def _log_lines(r, pattern, path=LOG):
    out = oa.ssh(r, f"grep -E '{pattern}' {path} 2>/dev/null; true", 20)
    return [x for x in out.splitlines() if x.strip()]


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
        if key in st and (not vals or vals[-1] != st[key]):
            vals.append(st[key])
    return vals


def _st(r, k, default=None):
    v = r.state.get(k)
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _fk(r):
    """F1-F5's texts on one line each (the remote's fkeys?)"""
    return [oa.flat(t) for t in oa.fkeys(r)[0]]


def _ctap(r, key, gap=0.6):
    import suite_cover_b as cb
    r.take_control()
    cb.ctap(r, key, gap=gap)


def _press_hold(r, key, secs=1.5):
    r.take_control()
    r.send(f"key {key} 1")
    time.sleep(secs)
    r.send(f"key {key} 0")


def _key_page(r, page):
    """The classic screen's button page (KEY 1:2, KEY 2:2, MFK 2:4 ...) on r: its F keys' texts"""
    oc.classic(r)
    group = page.split()[0]
    _ws()._group_page(r, "GEN" if group in ("VOL", "MFK") else group, page)
    return _fk(r)


def _label_of(texts, pattern):
    rx = re.compile(pattern, re.I)
    return next((t for t in texts if rx.search(t)), "")


def _sock(r, req):
    """The GUI's configurator socket on r, as the web's pages use it: its JSON answer"""
    import suite_air_a as aa
    return aa.cfg_sock(r.host, req)


def _keys(r):
    return _sock(r, {"cmd": "keys_get"})


def _key_set(r, key, val):
    ans = _sock(r, {"cmd": "keys_set", "key": key, "val": val})
    if ans.get("t") != "ok":
        raise Refused(f"{r.name}: Settings > Keys' {key} not set to {val}: {ans}")


def _row_val(keys, part, rid):
    """A row of Settings > Keys (keys_get's 'page' rows: the long presses; 'mic': the hand mic's F keys): its action"""
    return next((int(x["val"]) for x in keys.get(part, []) if x.get("id") == rid), None)


def _action(keys, label_rx, which="actions"):
    """The action id whose label (Settings > Keys' list) matches label_rx"""
    rx = re.compile(label_rx, re.I)
    return next((int(a) for a, label in keys.get(which, []) if rx.search(str(label))), None)


@contextlib.contextmanager
def _keys_kept(r, *ids):
    """Settings > Keys' rows ids (page, mic or top's press_/hold_) as found after"""
    keys = _keys(r)
    was = {}
    for k in ids:
        if k.startswith(("press_", "hold_")):
            top = next((t for t in keys.get("top", []) if t.get("id") == k.split("_", 1)[1]), None)
            if top:
                was[k] = int(top["hold" if k.startswith("hold_") else "press"])
        else:
            v = _row_val(keys, "page", k)
            v = _row_val(keys, "mic", k) if v is None else v
            if v is not None:
                was[k] = v
    try:
        yield was
    finally:
        for k, v in was.items():
            try:
                _key_set(r, k, v)
            except CATCH:
                pass


def _tci_listen(r):
    """A TCI client from this computer that only listens (the radio's broadcasts: cw_keyer_speed, trx ...)"""
    from remote_ws import Remote
    c = Remote(oa._addr(r.host), 50001, timeout=5)
    _tci_texts(c, 1.2)
    return c


def _tci_texts(c, secs):
    out, end = [], time.time() + secs
    while time.time() < end:
        m = c.recv(timeout=0.2)
        if m:
            out.append(m)
    return out


def _tci_speeds(lines):
    return [int(m.group(1)) for x in lines for m in [re.match(r"cw_keyer_speed:(\d+);", x)] if m]


# Run ON the radio (python3 - CMDS...): a TCI client from 127.x (never asked on the screen) that sends each command
# once the server is ready and prints every frame it gets for SECS (argv[1])
TCI_PY = r'''
import base64, os, socket, struct, sys, time
secs = float(sys.argv[1]); cmds = sys.argv[2:]
s, t_end = None, time.time() + 20
while s is None:
    try:
        s = socket.create_connection(("127.0.0.1", 50001), timeout=3)
    except OSError:
        if time.time() > t_end:
            raise
        time.sleep(0.05)
key = base64.b64encode(os.urandom(16)).decode()
s.sendall(("GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: "
           + key + "\r\nSec-WebSocket-Version: 13\r\nUser-Agent: GoldCorpHF bench\r\n\r\n").encode())
buf = b""
while b"\r\n\r\n" not in buf:
    buf += s.recv(1024)
buf = buf.split(b"\r\n\r\n", 1)[1]
def send(t):
    d, m = t.encode(), os.urandom(4)
    head = bytes([0x81, 0x80 | len(d)]) if len(d) < 126 else bytes([0x81, 0xFE]) + struct.pack(">H", len(d))
    s.sendall(head + m + bytes(b ^ m[i % 4] for i, b in enumerate(d)))
def frames():
    global buf
    s.settimeout(0.3)
    try:
        buf += s.recv(65536)
    except socket.timeout:
        pass
    out = []
    while len(buf) >= 2:
        op, n = buf[0] & 15, buf[1] & 127
        h = 2 + (2 if n == 126 else 8 if n == 127 else 0)
        if len(buf) < h:
            break
        n = struct.unpack(">H", buf[2:4])[0] if n == 126 else struct.unpack(">Q", buf[2:10])[0] if n == 127 else n
        if len(buf) < h + n:
            break
        if op == 1:
            out.append(buf[h:h + n].decode(errors="replace"))
        buf = buf[h + n:]
    return out
t0 = time.time()
while time.time() - t0 < 5 and not any(f.startswith("ready") for f in frames()):
    pass
for c in cmds:
    send(c)
    print("SENT " + c, flush=True)
t0 = time.time()
while time.time() - t0 < secs:
    for f in frames():
        print("GOT " + f, flush=True)
s.close()
'''


def _tci_on(r, cmds, secs=2.0):
    """cmds sent by a TCI client on r itself; the frames it got after them"""
    import shlex
    out = bench.ssh(r.host, "python3 - " + " ".join(shlex.quote(x) for x in [str(secs), *cmds]), timeout=secs + 30,
                    input=TCI_PY)
    return [x[4:] for x in out.splitlines() if x.startswith("GOT ")]


def _lvl(L, f, t0, t1, half=600):
    v, _ = bench.spectrum_level(L, f, t0, t1, half=half)
    return v


def _quiet(L, f, half=600, secs=1.2):
    t = time.time()
    return _lvl(L, f, t - secs, t, half)


def _frame_tops(L, hz, t0, t1, half=60):
    """L's spectrum frames in t0..t1: each one's strongest bin within half of hz (dB), in order"""
    tops = []
    for t, cen, wid, v in list(L.r.spectra):
        if not (t0 <= t <= t1) or not v:
            continue
        per = wid / len(v)
        a, b = int((hz - half - (cen - wid / 2)) / per), int((hz + half - (cen - wid / 2)) / per)
        seg = v[max(a, 0):min(b + 1, len(v))]
        if seg and a < len(v) and b >= 0:
            tops.append(float(max(seg)))
    return tops


def _pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    return xs[min(len(xs) - 1, max(0, int(round(p / 100.0 * (len(xs) - 1)))))]


def _msg_any(r, t0, pattern):
    rx = re.compile(pattern, re.I)
    return next((m for m in oa.msgs_since(r, t0) if rx.search(m)), None)


def _knob_said(r, t0, pattern):
    """A knob's value as it is shown: on the knob line with Knob info on (cfg? mfk_ctrl, "Name: value (edit)"), on the
    message line only with the knob lines hidden (mfk_control.cpp mfk_update): the knob line read first, then the
    messages since t0. Asked for in the messages alone, 'ATU: On' with Knob info on was 'said None' (12-04)"""
    rx = re.compile(pattern, re.I)
    try:
        line = str(oa.cfg(r, "mfk_ctrl"))
        if rx.search(line):
            return line
    except Refused:
        pass
    return _msg_any(r, t0, pattern)


def _msg_after(r, t0, pattern, secs):
    try:
        return oa.wait_msg(r, t0, pattern, secs)
    except Refused:
        return None


# ==== cw-iambic-default-b: Iambic B by default, an unchanged A becomes B ====

def t_iambic_default(o):
    """KEY Iambic's default (#109): tools/iambic_default's host test (both radios' builds of src/cfg on a database from
    sql/params.sql: B with no row, an old A with no row B, a changed A kept); then each radio in turn: params.db's
    iambic_mode row, cfg? iambic_mode and KEY 2:2's Iambic button agree (B with no row); the row taken out (a radio with
    default settings, or one left on the old default A, which wrote no row) and the GUI restarted (planned): B on the
    button and in cfg?, and still no row (only a change is saved); the row as found put back by another restart (a
    copy of params.db in /mnt/bench_backups first)"""
    res = {}
    found = {}
    try:
        with o.step("tools/iambic_default's host test (src/cfg on both radios' builds)") as st:
            res["host"] = _host("iambic_default")
            st.confirm(res["host"][-80:])
        for n, r in _both(o):
            out = res.setdefault(n, {})
            row0 = _prow(r, "iambic_mode")
            with o.step(f"{n}: params.db's iambic_mode row {row0!r}, cfg? and KEY 2:2 agree") as st:
                v = str(oa.cfg(r, "iambic_mode"))
                lbl = _label_of(_key_page(r, "KEY 2:2"), r"^Iambic")
                out["found"] = {"row": row0, "cfg": v, "button": lbl}
                want = row0 if row0 is not None else "1"
                if v != want or ("B mode" if v == "1" else "A mode") not in lbl:
                    raise Refused(f"{n}: row {row0!r}, cfg? iambic_mode {v!r}, KEY 2:2 {lbl!r} (with no row: 1, "
                                  f"'Iambic: B mode')")
                st.confirm(f"row {row0!r}: {lbl!r}")
            found[n] = row0
            _backup_db(r, "iambic")
            with o.step(f"{n}: no row (default settings, or the old A unchanged), the GUI restarted: B, no row "
                        f"written") as st:
                time.sleep(bench.DB_SETTLE_S)
                oa.gui_restart(o, n, "iambic-default: KEY Iambic with no row in params.db",
                               between=_row_sql("iambic_mode", None))
                v1 = str(oa.cfg(r, "iambic_mode"))
                lbl1 = _label_of(_key_page(r, "KEY 2:2"), r"^Iambic")
                time.sleep(bench.DB_SETTLE_S)
                row1 = _prow(r, "iambic_mode")
                out["no_row"] = {"cfg": v1, "button": lbl1, "row_after": row1}
                if v1 != "1" or "B mode" not in lbl1 or row1 is not None:
                    raise Refused(f"{n}: with no row: cfg? {v1!r}, {lbl1!r}, a row {row1!r} after (1, 'Iambic: B "
                                  f"mode' and no row wanted)")
                st.confirm(f"{lbl1!r}, no row")
            with o.step(f"{n}: the row as found ({row0!r}) put back, the GUI restarted: as found") as st:
                oa.gui_restart(o, n, "iambic-default: params.db's row as found", between=_row_sql("iambic_mode", row0))
                found.pop(n, None)
                v2 = str(oa.cfg(r, "iambic_mode"))
                out["back"] = v2
                if v2 != (row0 if row0 is not None else "1"):
                    raise Refused(f"{n}: after the put-back cfg? iambic_mode {v2!r} (row {row0!r})")
                st.confirm(v2)
        return True, f"KEY Iambic B with no row on both, nothing written for it; the host test passed: " \
                     f"{ {n: res[n]['found'] for n in o.r} }", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, row0 in list(found.items()):
            try:
                if _prow(o.r[n], "iambic_mode") != row0:
                    oa.gui_restart(o, n, "iambic-default: params.db's row put back", between=_row_sql("iambic_mode",
                                                                                                      row0))
            except CATCH as e:
                o.st.ev(f"{n}: iambic_mode's row NOT put back ({row0!r}; {BK}/params-iambic.db has it): {e}", "bad")
        oa.home_both(o)


# ==== cwkbd-open, cwkbd-speed: the CW Keyboard opened, its speed ====

CWK_NAMES = ("CW Keyboard",)
CWK_HEAD = (0, 122, 800, 152)       # the window's head line 'CW KEYBOARD - 28 WPM' (landscape px, y ~128-145): a box
                                    # from 60 to 130 took the title strip and cut the line off (12-05)


SPK_VOL_MAX = {"x6100": 55, "x6200": 100}    # board.h BOARD_VOL_MAX: the X6100's speaker volume stops at 55 (12-05:
                                            # comp-ratio's 60 'not taken', it read 55)


def _cwk_head(o, r, label):
    """The CW Keyboard's head: its text as drawn (the remote's cfg? cwk_head, from 12-05: OCR read the pixel font's 3
    and 8 as 5 and 6, '31 WPM' as 51 and 351), else as read off the screen; the screen photographed either way"""
    p = oa.shot(o, r, label)
    try:
        drawn = oa.cfg(r, "cwk_head")
    except Refused:
        drawn = None
    if drawn not in (None, ""):
        return str(drawn)
    return " ".join(oa.ocr(p, box=CWK_HEAD, psm=6, scale=3).split())[:80]


def _head_shows(head, wpm):
    """The head reads wpm WPM: exactly as drawn (cfg? cwk_head), else its OCR'd digits matched loosely (the pixel
    font's slashed zero reads 8, 9, 4 ...)"""
    if re.fullmatch(r"CW KEYBOARD - \d+ WPM", head):
        return head == f"CW KEYBOARD - {wpm} WPM"
    return _pt()._ocr_like(head, f"{wpm}WPM")


def _speed_turn(o, r, c, knob_or_keys, want, label):
    """KEY Speed moved to want (by the MFK or the keyboard's arrows, the caller's knob_or_keys()): cfg?, TCI's
    broadcast and the head; their readings"""
    knob_or_keys()
    v = oa.wait_cfg(r, f"KEY Speed {want}", lambda x: str(x) == str(want), "key_speed", 5)
    told = _tci_speeds(_tci_texts(c, 1.5)) if c is not None else []
    head = _cwk_head(o, r, label)
    return {"cfg": int(v), "tci": told[-1] if told else None, "head": _head_shows(head, want), "head_text": head}


def t_cwkbd(o, arrows=False):
    """The CW Keyboard on each radio in turn, 14.200 USB (it keys nothing out of CW): 'open 117' (APP > CW Keyboard):
    the window (state win), its head 'CW KEYBOARD - N WPM' on the screen, Send/Stop/Clear/Close; the MFK 3 clicks:
    KEY Speed +3 (cfg?), TCI's cw_keyer_speed told the same, the head shows it; 3 back; from 49 three clicks stop at
    50 (KEY Speed's own top: the window's steps went to 60 before 12-06, the setting stayed 50), from 6 at 5. With arrows (the keyboard, needs "bt"): Up and Right +1 each, Down and Left -1 each, the same three
    ways. Closed; then Settings > Keys' APP long press set to 'APP CW Keyboard' (put back): APP held on the classic
    screen opens it"""
    if arrows:
        H.owner_gate("bt", "the CW Keyboard's speed by a keyboard's arrows")
    wc = _wc()
    res = {}
    try:
        oa.align(o, F_USB, USB)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            dev = wc._kbd_dev(r)[0] if arrows else None
            s0 = int(oa.cfg(r, "key_speed"))
            with oa.cfg_kept(r, {"key_speed": s0 if 8 <= s0 <= 46 else 20}):
                c = _tci_listen(r)
                try:
                    with o.step(f"{n}: 'open 117': the CW Keyboard, its head and buttons") as st:
                        o.changing += 1
                        try:
                            oc.open_app(r, 117, "CW Keyboard")
                            bench.ensure(r, {"freq": F_USB, "mode": USB})
                            bench.ensure(o.r[_other(n)], {"freq": F_USB, "mode": USB})
                        finally:
                            o.changing -= 1
                        keys = _fk(r)
                        head = _cwk_head(o, r, "cwkbd open")
                        sp = int(oa.cfg(r, "key_speed"))
                        out["open"] = {"win": oa.win(r), "keys": keys, "head": head, "speed": sp}
                        if not all(any(t.startswith(w) for t in keys) for w in ("Send", "Stop", "Clear", "Close")):
                            raise Refused(f"{n}: the CW Keyboard's buttons {keys}")
                        if not oa.ocr_has(head, "CW KEYBOARD") or not _head_shows(head, sp):
                            raise Refused(f"{n}: its head reads {head!r} (KEY Speed {sp} WPM wanted)")
                        st.confirm(f"{head!r}; {keys}")
                    with o.step(f"{n}: the MFK +3 and -3: KEY Speed, TCI and the head follow") as st:
                        up = _speed_turn(o, r, c, lambda: oa.turn(r, "mfk", 3, CWK_NAMES, rest=0.3), sp + 3,
                                         "cwkbd mfk up")
                        down = _speed_turn(o, r, c, lambda: oa.turn(r, "mfk", -3, CWK_NAMES, rest=0.3), sp,
                                           "cwkbd mfk down")
                        out["mfk"] = (up, down)
                        for got, want in ((up, sp + 3), (down, sp)):
                            if got["tci"] != want or not got["head"]:
                                raise Refused(f"{n}: KEY Speed {got['cfg']}: TCI told {got['tci']}, the head "
                                              f"{got['head_text']!r} ({want} wanted)")
                        st.confirm(f"{sp} -> {sp + 3} -> {sp}")
                    with o.step(f"{n}: 5 to 50 WPM: from 49 three up stop at 50, from 6 three down at 5") as st:
                        bench.cfg_set(r, "key_speed", 49)
                        top = _speed_turn(o, r, None, lambda: oa.turn(r, "mfk", 3, CWK_NAMES, rest=0.6), 50,
                                          "cwkbd top")
                        bench.cfg_set(r, "key_speed", 6)
                        bot = _speed_turn(o, r, None, lambda: oa.turn(r, "mfk", -3, CWK_NAMES, rest=0.6), 5,
                                          "cwkbd bottom")
                        bench.cfg_set(r, "key_speed", sp)
                        out["ends"] = (top["cfg"], bot["cfg"])
                        st.confirm(f"{top['cfg']}, {bot['cfg']}")
                    if arrows:
                        with o.step(f"{n}: the keyboard's arrows: Up, Right +1 each; Down, Left -1 each") as st:
                            seq = []
                            with wc._at_radio(o, r):
                                for code, want in ((KEY_UP, sp + 1), (KEY_RIGHT, sp + 2), (KEY_DOWN, sp + 1),
                                                   (KEY_LEFT, sp)):
                                    got = _speed_turn(o, r, c, lambda code=code: wc._kbd(r, dev, [("tap", code, 0.3)]),
                                                      want, f"cwkbd arrow {code}")
                                    seq.append(got)
                                    if got["tci"] != want or not got["head"]:
                                        raise Refused(f"{n}: arrow {code}: KEY Speed {got['cfg']}, TCI {got['tci']}, "
                                                      f"the head {got['head_text']!r} ({want} wanted)")
                            out["arrows"] = [x["cfg"] for x in seq]
                            st.confirm(str(out["arrows"]))
                finally:
                    c.close()
                    r.take_control()
                    bench.close_apps(r)
            with o.step(f"{n}: APP's long press set to APP CW Keyboard: held, it opens the CW Keyboard") as st:
                keys = _keys(r)
                act = _action(keys, r"^APP CW Keyboard$")
                if act is None:
                    raise Refused(f"{n}: no 'APP CW Keyboard' among Settings > Keys' actions")
                with _keys_kept(r, "long_app"):
                    _key_set(r, "long_app", act)
                    oc.classic(r)
                    _press_hold(r, "APP", 1.5)
                    opened = _until(lambda: oa.win(r).lower().startswith("cw keyboard"), 5)
                    out["long_press"] = oa.win(r)
                    r.take_control()
                    bench.close_apps(r)
                if not opened:
                    raise Refused(f"{n}: APP held opened {out['long_press']!r}, not the CW Keyboard")
                st.confirm(out["long_press"])
        return True, "the CW Keyboard on both: opened by APP and by APP's long press, its speed by the MFK" + \
            (" and the arrows" if arrows else "") + " (TCI and the head the same, 5-50): " + \
            str({n: res[n].get("ends") for n in o.r}), res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== cw-msg-web-edit: the web page's CW messages, as MSG > CW shows them ====

def _msg_list_text(o, r, idx, label):
    """MSG > CW opened on r with its list's row idx in focus (the MFK there): the list's text as read off the screen"""
    m = oc.MsgCw(r, idx)
    try:
        time.sleep(0.8)
        return " ".join(oa.popup_text(o, r, label, box=(0, 110, 800, 420))[1].split())
    finally:
        m.close()


def t_cw_msg_web(o):
    """The web configurator's CW messages (Operating: /api/cw_messages) on each radio in turn, 14.040 CW: 'BENCHMSG
    {CALL}' added (200, in params.db's msg_cw as typed), MSG > CW opened on it lists it; edited to 'BENCHMSG {CALL} KK'
    (200, the table too), MSG > CW lists the edit; a non-ASCII text refused (400); deleted (200): the list as before and
    MSG > CW no longer shows it. Nothing keyed"""
    res = {}
    mine = {}
    try:
        oa.align(o, F_CW, CW)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            st0, before = oa.http_json(r, "/api/cw_messages")
            if st0 != 200 or not isinstance(before, dict):
                raise Refused(f"{n}: GET /api/cw_messages: {st0}")
            before = before.get("messages", [])
            ids = {m["id"] for m in before}
            with o.step(f"{n}: 'BENCHMSG {{CALL}}' added on the web: in the table, MSG > CW lists it") as st:
                s1, b1 = oa.http_json(r, "/api/cw_messages", "POST", {"text": "BENCHMSG {CALL}"})
                added = [m for m in (b1.get("messages", []) if isinstance(b1, dict) else []) if m["id"] not in ids]
                if s1 != 200 or not added:
                    raise Refused(f"{n}: POST: {s1}, nothing new")
                mid = mine[n] = added[0]["id"]
                order = [m["id"] for m in b1["messages"]]
                db = _sql(r, f"select val from msg_cw where id={mid}")
                txt = _msg_list_text(o, r, order.index(mid), "cw msg added")
                out["added"] = {"status": s1, "db": db, "list": txt[:160]}
                if db != "BENCHMSG {CALL}" or not oa.ocr_has(txt, "BENCHMSG"):
                    raise Refused(f"{n}: the table {db!r}; MSG > CW reads {txt[:120]!r}")
                st.confirm(f"{db!r}; listed")
            with o.step(f"{n}: edited to 'BENCHMSG {{CALL}} KK': the table and MSG > CW show the edit") as st:
                s2, _ = oa.http_json(r, f"/api/cw_messages/{mid}", "PUT", {"text": "BENCHMSG {CALL} KK"})
                db = _sql(r, f"select val from msg_cw where id={mid}")
                txt = _msg_list_text(o, r, order.index(mid), "cw msg edited")
                out["edited"] = {"status": s2, "db": db, "list": txt[:160]}
                if s2 != 200 or db != "BENCHMSG {CALL} KK" or not oa.ocr_has(txt, "BENCHMSG", "CALL", "KK"):
                    raise Refused(f"{n}: PUT {s2}, the table {db!r}; MSG > CW reads {txt[:120]!r}")
                st.confirm(db)
            with o.step(f"{n}: a non-ASCII message refused (400)") as st:
                s3, _ = oa.http_json(r, "/api/cw_messages", "POST", {"text": "café"})
                out["non_ascii"] = s3
                if s3 != 400:
                    _, now = oa.http_json(r, "/api/cw_messages")
                    for m in now.get("messages", []) if isinstance(now, dict) else []:
                        if m["id"] not in ids and m["id"] != mid:
                            oa.http(r, f"/api/cw_messages/{m['id']}", "DELETE")
                    raise Refused(f"{n}: a non-ASCII message answered {s3} (400 wanted)")
                st.confirm("400")
            with o.step(f"{n}: deleted: the list as before, MSG > CW without it") as st:
                s4, _ = oa.http_json(r, f"/api/cw_messages/{mid}", "DELETE")
                mine.pop(n, None)
                _, after = oa.http_json(r, "/api/cw_messages")
                after = after.get("messages", []) if isinstance(after, dict) else None
                txt = _msg_list_text(o, r, max(0, len(before) - 1), "cw msg deleted")
                out["deleted"] = {"status": s4, "as_before": after == before, "list": txt[:160]}
                if s4 != 200 or after != before or oa.ocr_has(txt, "BENCHMSG"):
                    raise Refused(f"{n}: DELETE {s4}, the list as before {after == before}, MSG > CW reads "
                                  f"{txt[:120]!r}")
                st.confirm("gone")
        return True, f"the web's CW messages added, edited, refused and deleted on both, MSG > CW showing each: " \
                     f"{ {n: res[n]['edited']['db'] for n in o.r} }", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, mid in mine.items():
            try:
                oa.http(o.r[n], f"/api/cw_messages/{mid}", "DELETE")
            except CATCH:
                pass
        oa.home_both(o)


# ==== cwtrainer-open-train-mode: the receiver turned down, its RF gain kept, 0 W in every key mode ====

TRAINER_CARRIERS = (10000000, 5000000, 15000000, 2500000, 20000000)   # WWV's carriers, always on (receive only)


def _meter(r, secs=2.5, settle=1.0):
    """r's S-meter ('m') over secs after settle s: the median, dBm"""
    time.sleep(settle)
    t = time.time()
    time.sleep(secs)
    return _med(oc.meters(r, t, time.time()))


def _trainer_rx_open(o, r):
    """The CW Trainer opened on r where both radios are (receive only: no group started, nothing keyed), the other
    radio given its dial and mode (the trainer puts it in CW)"""
    o.changing += 1
    try:
        oc.open_app(r, 115, "CW Trainer")
        time.sleep(1.0)
        bench.ensure(o.r[_other(r.name)], {"freq": int(r.state.get("freq", 0)), "mode": int(r.state.get("mode", CW))})
    finally:
        o.changing -= 1


def _trainer_rx_close(o, r):
    """Closed as the operator would: the mode the trainer found is its to give back, so the dial alone is kept
    (close_apps' keep_dial put r back in the trainer's CW and the give-back read 4, 12-06); the other radio given r's
    dial and mode"""
    o.changing += 1
    try:
        r.take_control()
        f = int(r.state.get("freq") or 0)
        bench.close_apps(r, keep_dial=False)
        bench.settled(r)
        if f:
            bench.ensure(r, {"freq": f})
        bench.ensure(o.r[_other(r.name)], {"freq": int(r.state.get("freq", 0)), "mode": int(r.state.get("mode", USB))})
    finally:
        o.changing -= 1


def _lit(o, n, f, pitch, fn, label):
    """fn() read on n while the other radio sends a 0.1 W carrier at f + pitch (a TCI tone of pitch Hz over its USB
    dial f) on the cable, over orch_cable.offset_over: the signal the trainer's receiver tests need where no WWV
    carrier reads over the floor (the cable). n may hold CW and its filter meanwhile (its trainer): declared apart"""
    l = _other(n)
    L = o.r[l]
    got = {}

    def body(watch):
        th = threading.Thread(target=lambda: bench.tci_send(L, [[pitch, 6.5]], watch=watch, max_s=10), daemon=True)
        th.start()
        try:
            L.wait("on the air", lambda: L.tx or watch.why, 4)
            time.sleep(1.0)
            got["v"] = fn()
        finally:
            th.join(15)
    # the trainer's CW filter too (300-1100 Hz on n, 100-3000 on l's USB): the Watch stopped the over at the trainer's
    # first measure for it, undeclared (12-06)
    with bench.apart({"mode": bench.STEPPED, "flo": bench.STEPPED, "fhi": bench.STEPPED},
                     f"txcore3-cwtrainer-rx: {n}'s trainer holds CW and its filter, {l}'s carrier goes out in USB"):
        try:
            oc.offset_over(o, l, n, f, USB, label, body)
        finally:
            o.changing += 1                 # l in n's mode again (the trainer's CW) before the declaration ends
            try:
                bench.ensure(L, {"freq": int(o.r[n].state.get("freq", f)), "mode": int(o.r[n].state.get("mode", USB))})
            finally:
                o.changing -= 1
    return got.get("v")


def t_cwtrainer_rx(o, n):
    """The CW Trainer's receiver on n (#110), receive only first: both on a WWV carrier a CW pitch below it (the
    strongest of five, read on n's S-meter), RF gain 80 and PRE on both: n's 'm' read; the trainer opened: the meter
    drops to the floor (6 dB at least) while the RF gain setting stays 80 (state and cfg?); the RF gain turned to 70
    meanwhile applies (the meter back up); closed: the meter back within 4 dB, RF gain 80, the mode back; opened again
    and the GUI restarted with it open (a power-off, planned): the setting 80 sent at the start, the meter back. Then
    train mode on 14.040 CW (the bench's gates, n's role TX): TCI CW keyed with the trainer open in KEY Manual, Auto-L
    and Auto-R: no 't' reading over 0.05 W, the other radio's spectrum quiet. RF gain, PRE and the key mode as found"""
    r, L = o.r[n], o.r[_other(n)]
    res = {}
    pitch = int(oa.cfg(r, "key_tone") or 700)
    keep = {k: _st(r, k) for k in ("rfg", "pre", "att")}
    try:
        with o.step(f"both on the strongest WWV carrier, a {pitch} Hz pitch below it, RF gain 80, PRE on: "
                    f"{n}'s S-meter") as st:
            tried = []
            for c in TRAINER_CARRIERS:
                o.both({"freq": c - pitch, "mode": USB})
                o.both({"rfg": 80, "pre": 1, "att": 0})
                m = _meter(r, 2.0)
                tried.append((m if m is not None else -999.0, c))
                if tried[-1][0] > -100:
                    break
            carrier = max(tried)[1]
            f = carrier - pitch
            o.both({"freq": f, "mode": USB})
            before = _meter(r)
            res.update(carrier=carrier, tried=[(c, round(v, 1)) for v, c in tried], before=before)
            if before is None:
                raise Refused(f"{n}: no S-meter readings")
            st.confirm(f"{carrier / 1e6:g} MHz: {before:.1f} dBm")
        # On the cable no WWV carrier reads over the meter's floor (-121.0 dBm on both radios at every one, 12-06): the
        # other radio's 0.1 W carrier at 14.040 + the pitch is the signal then, n's own spectrum at it the measure
        # (its S-meter beside it): the spectrum reads the same in USB and in the trainer's CW, the RF gain (the X6100's
        # base attenuator) before it, where the X6100's meter rises as its RF gain drops (orc-test gotchas)
        lit = before < -115
        fc = f + pitch
        if lit:
            f = F_CW
            fc = f + pitch
            o.both({"freq": f, "mode": USB})
            o.both({"rfg": 80, "pre": 1, "att": 0})

        def measure(label):
            """n's (meter dBm, spectrum dB at the carrier): the meter alone with WWV"""
            if not lit:
                return _meter(r), None

            def fn():
                t0 = time.time() + 0.3
                m = _meter(r, 2.0, 0.3)
                sv, _ = bench.spectrum_level(r, fc, t0, time.time(), half=300)
                return m, None if sv is None else round(sv, 1)
            v = _lit(o, n, f, pitch, fn, f"cwtrainer-rx {n} {label}")
            if v is None:
                raise Refused(f"{n}: {label}: nothing read under {_other(n)}'s carrier")
            return v

        def level(v):
            """what is judged of a measure(): the spectrum's level under the carrier, else the meter's"""
            return v[1] if lit and v[1] is not None else v[0]

        what = "its spectrum at the carrier" if lit else "the meter"
        if lit:
            with o.step(f"no WWV over the floor: {_other(n)}'s 0.1 W carrier at {fc / 1e6:.4f} MHz, {n} on "
                        f"{f / 1e6:.4f} USB: its spectrum there") as st:
                b = measure("before")
                res["lit_before"] = b
                before = level(b)
                if before is None:
                    raise Refused(f"{n}: no level at {fc / 1e6:.4f} MHz under the carrier ({b})")
                st.confirm(str(b))
        with o.step(f"{n}: the trainer open: {what} down 6 dB, RF gain 80 kept") as st:
            _trainer_rx_open(o, r)
            dv = measure("trainer open")
            during = level(dv)
            rfg_in = (_st(r, "rfg"), str(oa.cfg(r, "rfgain")))
            res.update(during=dv, rfg_in=rfg_in, mode_in=_st(r, "mode"))
            if rfg_in != (80, "80"):
                raise Refused(f"{n}: the RF gain setting with the trainer open {rfg_in} (80 kept wanted)")
            if during is None or before - during < 6:
                raise Refused(f"{n}: {what} {before:.1f} -> {during} with the trainer open (6 dB down wanted; "
                              f"meter, spectrum {dv})")
            st.confirm(f"{before:.1f} -> {during} ({dv}), RF gain {rfg_in}")
        with o.step(f"{n}: RF gain 70 turned with it open: applies ({what} back up)") as st:
            o.both({"rfg": 70})
            tv = measure("RF gain 70")
            turned = level(tv)
            res["turned"] = tv
            if turned is None or during is None or turned - during < 6:
                raise Refused(f"{n}: RF gain 70 with the trainer open: {what} {during} -> {turned} (up 6 dB wanted: "
                              f"what the user sets is what they get; meter, spectrum {tv})")
            o.both({"rfg": 80})
            st.confirm(f"{during} -> {turned} ({tv})")
        with o.step(f"{n}: closed: {what} back, RF gain 80, the mode back") as st:
            _trainer_rx_close(o, r)
            res["mode_out"] = _st(r, "mode")
            o.both({"freq": f, "mode": USB})
            av = measure("closed")
            after = level(av)
            res.update(after=av, rfg_out=_st(r, "rfg"))
            if after is None or abs(after - before) > 4 or res["rfg_out"] != 80 or res["mode_out"] != USB:
                raise Refused(f"{n}: closed: {what} {after} ({before:.1f} before; {av}), RF gain {res['rfg_out']}, "
                              f"mode {res['mode_out']} ({USB} before it opened)")
            st.confirm(f"{after:.1f} ({av})")
        with o.step(f"{n}: opened again, the GUI restarted with it open (a power-off): the setting sent at the "
                    f"start") as st:
            train0 = int(oa.cfg(r, "key_train"))
            _trainer_rx_open(o, r)
            low = _meter(r, 1.5)
            oa.gui_restart(o, n, "cwtrainer: the RF gain given back after a power-off with the trainer open")
            # the GUI comes back where it was (/mnt/gui_state.conf): the trainer open again, holding CW (12-05);
            # closed here, as the operator would, before the dial is set. Closed, KEY Train and the mode are the
            # operator's again: the trainer kept Train on and CW in the settings, and back open after the restart
            # it took them for the operator's own and left Train on for good (the X6100 then sent nothing in CW,
            # txcore3-cw-keyer 12-05; dialog_cw_trainer_give_back)
            res["restart_win"] = oa.win(r)
            if res["restart_win"] == "CW Trainer":
                _trainer_rx_close(o, r)
            res["train_back"] = (train0, int(oa.cfg(r, "key_train")), _st(r, "mode"))
            if res["train_back"][1] != train0 or res["train_back"][2] != USB:
                raise Refused(f"{n}: after the restart with the trainer open and its close: KEY Train "
                              f"{res['train_back'][1]} ({train0} before it opened), mode {res['train_back'][2]} "
                              f"({USB} before)")
            o.both({"freq": f, "mode": USB})
            o.both({"rfg": 80, "pre": 1, "att": 0})
            bv = measure("after the restart")
            back = level(bv)
            res.update(open_again=low, after_restart=bv, rfg_restart=str(oa.cfg(r, "rfgain")))
            if res["rfg_restart"] != "80" or back is None or abs(back - before) > 4:
                raise Refused(f"{n}: after the restart RF gain {res['rfg_restart']}, {what} {back} ({before:.1f} "
                              f"before; {bv})")
            st.confirm(f"{low} -> {back:.1f} ({bv})")
        with o.step(f"{n}: train mode on 14.040 CW: TCI CW in KEY Manual, Auto-L, Auto-R: 0 W, nothing heard") as st:
            o.both({"rfg": keep["rfg"] if keep["rfg"] is not None else 100, "pre": keep["pre"] or 0,
                    "att": keep["att"] or 0})
            zero = {}
            with oa.trainer_on(o, n, f"cwtrainer-rx {n} train", {"key_speed": 20}) as (r, watch):
                for km in (0, 1, 2):
                    with oa.cfg_kept(r, {"key_mode": km}):
                        q = _quiet(L, F_CW)
                        t0 = time.time()
                        p = oa._tci_cw(r, "EEE", 20)
                        try:
                            p.wait(timeout=35)
                        except subprocess.TimeoutExpired:
                            p.kill()
                        time.sleep(1.0)
                        w = [x[1] for x in oc.t_frames(r, t0)]
                        lv = _lvl(L, F_CW, t0, time.time())
                        zero[km] = {"keyed": len(oc.tx_spans(r, t0)), "w_max": max(w) if w else None,
                                    "frames": len(w), "rise": None if q is None or lv is None else round(lv - q, 1)}
                        if w and max(w) > TRAIN_W:
                            raise Refused(f"{n}: KEY mode {km} with the trainer open put {max(w)} W out")
                        if zero[km]["rise"] is not None and zero[km]["rise"] > QUIET_DB:
                            raise Refused(f"{n}: KEY mode {km}: {_other(n)} heard it {zero[km]['rise']} dB up")
            res["train"] = zero
            st.confirm(str(zero))
        says = (f"{n}'s trainer: {what} {before:.1f} -> {during} open, RF gain 80 kept, 70 applied ({turned}), back "
                f"{after} closed and {back} after a restart" + (f" (under {_other(n)}'s 0.1 W carrier at "
                f"{fc / 1e6:.4f} MHz: no WWV over the meter's floor)" if lit else "") +
                f"; 0 W in every key mode {res['train']}")
        return True, says, res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            if oa.win(r).lower().startswith("cw trainer"):
                _trainer_rx_close(o, r)
            o.both({"rfg": keep["rfg"] if keep["rfg"] is not None else 100, "pre": keep["pre"] or 0,
                    "att": keep["att"] or 0})
        except CATCH as e:
            o.st.ev(f"{n}: RF gain/PRE not put back: {e}", "bad")
        oa.home_both(o)


# ==== tx-comp-ratio: Comp's ratio, the X6200's three levels, none on Xiegu's X6100 base ====

COMP_SET = (1, 2, 3, 4, 7, 8)       # the X6200's base: 2-3 -> 1:2, 4-7 -> 1:4, 8 -> 1:8 (hw_x6200.c HW_COMP_LEVEL)


def _comp_knob(o, M):
    """MFK 2:4's Comp pressed (on the MFK), the MFK stepped: [(comp, the knob's words)] up to 8:1 and back"""
    texts = _key_page(M, "MFK 2:4")
    k = next((i for i, t in enumerate(texts) if t.startswith("Comp")), None)
    if k is None:
        raise Refused(f"{M.name}: no Comp on MFK 2:4 ({texts})")
    _ctap(M, f"F{k + 1}", gap=0.8)
    seen = []
    for d in [1] * 8 + [-1] * 8:
        t0 = time.time()
        M.send(f"knob mfk {d}")
        time.sleep(0.7)
        # the knob line first ("Compressor: 4:1 (edit)" with Knob info on), the message line with it off: the
        # messages alone said None on each click (12-05)
        seen.append((_st(M, "comp"), _knob_said(M, t0, r"Compressor")))
    return seen


def t_comp_ratio(o):
    """Comp (MFK 2:4, 1:1 off to 8:1): the X6100 on Xiegu's own base has none (comp-mic's check: MFK 2:4 without it,
    'set comp 4' and 'cfg comp 4' refused, nothing sent; on a base with one it is measured as comp-mic does); the
    X6200: Comp pressed on MFK 2:4 and the MFK stepped: 1:1 (Off) to 8:1 a click each, said, stopping at 8:1 and at 1:1.
    Then over the air (0.1 W on G, 14.200 USB): the X6100's speaker plays a 1000 Hz tone taking turns loud and 20 dB
    softer every 0.15 s, the X6200 keyed by PTT hears it on its mic at Comp 1, 2, 3, 4, 7 and 8; the X6100's audio (its
    TCI, AGC off as over() sets it) read as the suite's comp does (suite_air_a.two_levels: the 1000 Hz band in 10 ms
    frames, each step's middle): the loud-to-soft spread at 4:1 at least 3 dB under 1:1's (12 dB carried at 1:1 at
    least); the base's three levels: 2 and 3 alike, 4 and 7 alike (within 2 dB), 8 no wider than 4. Not the X6100's
    spectrum: its frames come too seldom for 0.15 s steps (12-05: every Comp read 4-6 dB of the 20 there; kept as
    'spec'). Each over's audio kept in the run's folder (comp_ratio_N.wav). Before the overs the X6100 plays the
    steps at VOL 0 with nothing on the air: when its receive audio carries the file (its base in play mode hands it
    the file, not what it receives: 12-06, every Comp read 20.8 dB), NOT RUN: the over can only be read on a radio
    that is not the one playing, so the steps need another source beside the X6200's mic (the owner's word).
    Comp as found after"""
    H.owner_gate("loud", "the X6100's speaker played into the X6200's mic")
    import suite_air_a as aa
    a, b = H.A, H.B
    M, Sp = o.r[b], o.r[a]
    res = {}
    comp0 = M.state.get("comp")
    rx = None
    try:
        with o.step("the X6100: Comp as its base has it (Xiegu's: greyed and refused)") as st:
            ok, says, data = H.comp_mic_test(o, a, b, vol=60)
            res["x6100"] = says
            if not ok:
                raise Refused(f"the X6100's Comp: {says}")
            st.confirm(says[:120])
        caps = oc.caps_of(M)
        if caps is not None and not caps & oc.CAP_COMP:
            raise Refused(f"the X6200's radio_caps {caps} name no compressor")
        with o.step("the X6200: Comp on the MFK: 1:1 (Off) to 8:1, said, stopping at both ends") as st:
            oa.align(o, F_USB, USB)
            bench.ensure(M, {"comp": 1})
            seen = _comp_knob(o, M)
            res["knob"] = seen
            ups = [c for c, _ in seen[:8]]
            downs = [c for c, _ in seen[8:]]
            if ups != [2, 3, 4, 5, 6, 7, 8, 8] or downs != [7, 6, 5, 4, 3, 2, 1, 1] or \
                    not all(w for _, w in seen[:7]) or not any(w and "1:1 (Off)" in w for _, w in seen[8:]):
                raise Refused(f"the X6200's Comp on the MFK: {seen}")
            st.confirm(f"up {ups}, down {downs}; {seen[6][1]!r}")
        try:
            _ws()._group_page(M, "GEN", "MFK 1:4")
            _ws()._press_key_of(M, r"^Spectrum")
        except Refused as e:
            o.st.ev(f"x6200: the MFK not put back on Spectrum Zoom: {e}", "bad")
        wav = os.path.join(o.st.run_dir, "comp_steps.wav")
        os.makedirs(o.st.run_dir, exist_ok=True)
        play_s = H.comp_mic_wav(wav)
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", wav, f"root@{Sp.host}:{H.COMP_MIC_WAV}"],
                       check=True, timeout=60)
        from tones import TciRx
        rx = TciRx(Sp.host)
        with o.step("the X6100 plays the steps at VOL 0, nothing on the air: its receive audio is not the file") as st:
            # in play mode a base can hand its processor the file it plays in place of what it receives (the
            # X6200's does; 12-06 the X6100's did too: its TCI audio carried the steps at -19.5/-40.1 dB with the
            # X6200 unkeyed, and R15 read 20.8 dB at every Comp from 1:1 to 8:1, the file, not the over)
            bench.ensure(Sp, {"vol": 0})
            t0 = time.time()
            Sp.send(f"play {H.COMP_MIC_WAV}")
            time.sleep(play_s + 0.5)
            Sp.send("play stop")
            time.sleep(0.8)
            x, _ = rx.audio(t0 - 0.3, time.time())
            loud, soft = aa.two_levels(x)
            res["own_file"] = None if loud is None else (round(loud, 1), round(soft, 1))
            if loud is not None and loud - soft > 6:
                raise Refused("needs the owner's word: the stepped tone from a source beside the X6200's mic other "
                              f"than the X6100 (its receive audio is the file it plays: {res['own_file']} dB with "
                              "nothing on the air), so the over's Comp is not read here; the knob and the X6100's "
                              "Comp passed")
            st.confirm(f"its own file not heard ({res['own_file']})")
        spread = {}
        for comp in COMP_SET:
            got = {}

            def body(watch, comp=comp, got=got):
                bench.ensure(M, {"comp": comp})
                bench.ensure(Sp, {"vol": min(60, SPK_VOL_MAX.get(Sp.name, 60))})
                hold, on_at, t_play, t0 = o.hold(), None, None, time.time()
                while not watch.why and time.time() - t0 < play_s + 6:
                    M.send(f"key PTT 1 {hold}")
                    if on_at is None and M.tx:
                        on_at = time.time()
                    if on_at and t_play is None and time.time() - on_at > 0.8:
                        Sp.send(f"play {H.COMP_MIC_WAV}")
                        Sp.wait("the speaker playing", lambda: Sp.state.get("plays") == 1, 4)
                        t_play = time.time()
                    if t_play and Sp.state.get("plays") == 0:
                        break
                    if on_at is None and time.time() - t0 > 6:
                        raise Refused("the X6200 did not come on the air with PTT")
                    time.sleep(0.4)
                t_end = time.time()
                M.send("key PTT 0")
                Sp.send("play stop")
                if watch.why:
                    raise Refused(watch.why)
                if t_play is None:
                    raise Refused("the X6100's speaker never played the steps")
                got["span"] = (t_play + aa.COMP_SEG_S * 4, t_end - 0.6)
                got["t"] = (t_play, t_end)
                got["w"] = _med([x[1] for x in oc.t_frames(M, t_play, t_end)])
            with o.step(f"Comp {comp}:1 on the X6200: the over, the X6100's audio (AGC off) read") as st:
                try:
                    H.over(o, b, a, F_USB, USB, f"txcore3 comp {comp}:1", body)
                finally:
                    Sp.send("play stop")
                time.sleep(0.8)                 # the audio's last frames
                x, _ = rx.audio(got["t"][0] - 0.5, got["t"][1] + 0.3)
                H.save_wav(o, x, f"comp_ratio_{comp}.wav")
                loud, soft = aa.two_levels(x)
                tops = _frame_tops(Sp, F_USB + 1000, *got["span"])
                hi, lo = _pct(tops, 90), _pct(tops, 10)
                spec = round(hi - lo, 1) if hi is not None else None
                if loud is None or soft is None:
                    raise Refused(f"Comp {comp}:1: the steps not found in the X6100's audio ({len(x) / 24000:.1f} s "
                                  f"heard; its spectrum's spread {spec} dB over {len(tops)} frames)")
                spread[comp] = {"spread": round(loud - soft, 1), "loud": round(loud, 1), "spec": spec, "w": got["w"]}
                st.confirm(str(spread[comp]))
        res["spread"] = spread
        s = {k: v["spread"] for k, v in spread.items()}
        says = f"the X6100: {res['x6100'][:80]}; the X6200's Comp on the MFK 1:1-8:1; the spread over the air " \
               f"(20 dB sent) by Comp: {s}"
        bad = []
        if s[1] < 12:
            bad.append(f"1:1 carried {s[1]} dB of the 20 (12 wanted to tell)")
        if s[4] > s[1] - 3:
            bad.append(f"4:1 {s[4]} dB, not 3 dB under 1:1's {s[1]}")
        if abs(s[2] - s[3]) > 2 or abs(s[4] - s[7]) > 2:
            bad.append(f"the base's levels: 2 and 3 ({s[2]}, {s[3]}), 4 and 7 ({s[4]}, {s[7]}) not alike")
        if s[8] > s[4] + 1 or s[2] < s[4] - 1:
            bad.append(f"the levels out of order: 1:2 {s[2]}, 1:4 {s[4]}, 1:8 {s[8]}")
        if bad:
            return False, says + ": " + "; ".join(bad), res
        return True, says, res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if rx is not None:
            rx.close()
        try:
            bench.ensure(M, {"comp": int(comp0) if comp0 is not None else 1})
            bench.ensure(Sp, {"vol": 0})
        except CATCH as e:
            o.st.ev(f"the X6200's Comp or the X6100's volume not put back: {e}", "bad")
        oa.home_both(o)


# ==== tx-x6100-test-base: the X6100's test base ====

def t_test_base(o):
    """The X6100's test base (V1.1.9 tx1a2-test, the owner's to write; NOT RUN on any other base): the second wave's
    tx-test-base (recognised, Info's 'tx1a2-test' and 'TEST ONLY', at each start the compressor and CESSB off and the
    TX filter 300-3000 Hz: set otherwise and the GUI restarted), then tools/test_base's host test: the settings resent
    in their order after a failed write or a base reset (held while transmitting, sent once receiving), the identity by
    the whole version string; and the GUI log of the start: the settings sent"""
    wc = _wc()
    res = {}
    try:
        ok, says, data = wc.t_tx_test_base(o)       # NOT RUN (the owner's word) on any other base: raised as it is
        res["radio"] = data
        if not ok:
            return ok, f"the radio's part: {says}", res
        with o.step("tools/test_base's host test: the settings resent after a reset or a failed write, in order") as st:
            res["host"] = _host("test_base")
            st.confirm(res["host"][-80:])
        with o.step("x6100: the GUI's log of this start: the test base's settings") as st:
            lines = _log_lines(o.r[H.A], "TEST ONLY|test base|tx1a2")
            res["log"] = [x[-120:] for x in lines[-4:]]
            if not lines:
                raise Refused("x6100: no line of the test base in this GUI's log")
            st.confirm(res["log"][-1])
        return True, f"the X6100's test base: {says}; resent after a reset (host test); the log {res['log'][-1:]}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== radio-core-knob-agc-step-pre: AGC, PRE, ATT, ATU and Step on a knob ====

def t_knob_atu_step(o):
    """On a knob: the third wave's whole of it. scr-knob-agc-step first (AGC on the MFK stopping at Auto and Off, PRE
    and ATT switching and back, DFL's Step stopping at Tuning steps' ends); then on each radio's classic screen at once,
    ATU and Step bound to the MFK themselves (encoder_bind, Knob info on): ATU a detent: the tuner switched (its word
    'ATU: On/Off' on the knob line, cfg? mfk_ctrl: with Knob info on the message line is not used; nothing tuned,
    nothing keyed), a detent again: back; Step (CTRL_STEP) +12 stops at the top of Tuning steps, -12 at the bottom,
    'Step: ...' on the knob line. The binds, the ATU, the step as found, the MFK on Spectrum Zoom"""
    ws = _ws()
    res = {}
    try:
        ok, says, data = ws.t_knob_agc_step(o)
        res["agc_pre_att_step"] = data
        if not ok:
            return False, f"AGC, PRE, ATT, DFL's Step: {says}", res

        def one(n, r):
            from orch_cov_look import _shown
            out = res.setdefault(n, {})
            ws._classic(r)
            _shown(r)
            b0 = oa.cfg(r, "encoder_bind")
            binds = list(b0.ljust(65, "_"))
            for i in (ATU_I, STEP_I):
                binds[i] = "M"
            atu0, step0 = _st(r, "atu", 0), _st(r, "step")
            lo, hi = int(oa.cfg(r, "freq_step_lo")), int(oa.cfg(r, "freq_step_hi"))
            t_all = time.time()
            try:
                with oa.cfg_kept(r, {"encoder_bind": "".join(binds), "knob_info": 1, "knob_press_next": 0}):
                    time.sleep(0.8)
                    ws._mfk_pick(o, r, "ATU")
                    t0 = time.time()
                    r.send("knob mfk 1")
                    time.sleep(1.0)
                    a1 = _st(r, "atu")
                    w1 = _knob_said(r, t0, r"ATU: (On|Off)")
                    r.send("knob mfk 1")
                    time.sleep(1.0)
                    a2 = _st(r, "atu")
                    out["atu"] = (atu0, a1, a2, w1)
                    if a1 == atu0 or a2 != atu0 or not w1:
                        raise Refused(f"{n}: ATU on the MFK: {atu0} -> {a1} -> {a2}, said {w1!r}")
                    ws._mfk_pick(o, r, "Step")
                    t1 = time.time()
                    r.send("knob mfk 12")
                    time.sleep(1.2)
                    s_top = _st(r, "step")
                    r.send("knob mfk -12")
                    time.sleep(1.2)
                    s_bot = _st(r, "step")
                    said = _knob_said(r, t1, r"(Freq step|Step): ")
                    out["step"] = (s_top, s_bot, STEPS[hi], STEPS[lo], said)
                    if s_top != STEPS[hi] or s_bot != STEPS[lo] or not said:
                        raise Refused(f"{n}: Step on the MFK stopped at {s_top} and {s_bot} ({STEPS[hi]} and "
                                      f"{STEPS[lo]} wanted), said {said!r}")
                if oc.tx_spans(r, t_all):
                    raise Refused(f"{n} keyed while the ATU switched")
                return out
            finally:
                bench.ensure(r, {"atu": atu0})
                if step0:
                    bench.ensure(r, {"step": step0})
                try:
                    ws._group_page(r, "GEN", "MFK 1:4")
                    ws._press_key_of(r, r"^Spectrum")
                except Refused as e:
                    o.st.ev(f"{n}: the MFK not put back on Spectrum Zoom: {e}", "bad")

        with o.step("ATU and Step bound to the MFK on both: ATU switched and back, Step stopping at its ends") as st:
            H.in_parallel(o, one, wait=240)
            st.confirm(str({n: (res[n]["atu"][:3], res[n]["step"][:2]) for n in o.r}))
        return True, f"AGC, PRE, ATT, ATU and Step on a knob on both, stopping at their ends: " \
                     f"{ {n: res[n] for n in o.r} }", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== radio-core-x6100-lock-hold-restart: LOCK held restarts the X6100's base ====

def t_lock_restart(o):
    """The X6100's LOCK held (the owner's owner_ok_lock_restart: the restart itself; the radio on its supply, read from
    its battery log, else nothing pressed: on battery it switches off): let go 2 s in: 'Keep holding LOCK to restart: 4
    s' said, then 'LOCK let go: no restart', the same GUI, its base's readings going on; held on: the countdown 4, 3, 2,
    1 s, the base reset and the GUI started again (a new process, the start trace's 'base answered', the base's
    readings again, the radio still on its supply). A planned silence"""
    _owner_file("lock_restart", "the X6100's LOCK held through its countdown: its base restarts (on battery the radio "
                                "switches off)")
    n = H.A
    r = o.r[n]
    res = {}
    try:
        dc = _pt()._dc_in(r)
        res["dc_in"] = dc
        if dc is None or dc < 10.5:
            raise Refused(f"{n}: its DC in reads {dc} V: not on its supply, LOCK not held (it would switch off)")
        oc.classic(r)
        with o.step(f"{n}: LOCK held 2 s, let go: the countdown said, then 'no restart'") as st:
            pid0 = oa.ssh(r, "pidof x6100_gui; true").strip()
            if r.stale(0.6):
                raise Refused(f"{n}: its link stalled just now: LOCK not held (a late release would restart it)")
            r.take_control()
            t0 = time.time()
            r.send("key LOCK 1")
            try:
                said = oa.wait_msg(r, t0, r"Keep holding LOCK to restart", 3.0)
            finally:
                r.send("key LOCK 0")
            let = oa.wait_msg(r, t0, r"LOCK let go: no restart", 4.0)
            t1 = time.time()
            time.sleep(3.0)
            meters = len(oc.meters(r, t1, time.time()))
            pid1 = oa.ssh(r, "pidof x6100_gui; true").strip()
            res["let_go"] = {"said": said, "let": let, "meters_3s": meters, "same_gui": pid0 == pid1}
            if pid0 != pid1 or meters < 10:
                raise Refused(f"{n}: after LOCK let go: {res['let_go']}")
            st.confirm(str(res["let_go"]))
        with o.step(f"{n}: LOCK held on: the countdown to 1 s, the base reset, the GUI started again") as st:
            pid0 = oa.ssh(r, "pidof x6100_gui; true").strip()
            n_ans = _log_n(r, "base answered", "/mnt/app_logs/start_trace.txt")
            o.st.ev(f"{n}: LOCK held to its restart (planned)", "radio")
            o.planned[n] = "planned: the X6100's LOCK restart"
            o.changing += 1
            try:
                r.take_control()
                t0 = time.time()
                r.send("key LOCK 1")
                counted = []
                try:
                    end = time.time() + 12
                    while time.time() < end:
                        for m in oa.msgs_since(r, t0):
                            mm = re.search(r"restart: (\d) s", m)
                            if mm and int(mm.group(1)) not in counted:
                                counted.append(int(mm.group(1)))
                        if r.stale(1.5) or oa.ssh(r, "pidof x6100_gui; true").strip() not in ("", pid0):
                            break
                        time.sleep(0.2)
                finally:
                    try:
                        r.send("key LOCK 0")
                    except OSError:
                        pass
                end = time.time() + 120
                pid1 = ""
                while time.time() < end:
                    pid1 = oa.ssh(r, "pidof x6100_gui; true").strip()
                    if pid1 and pid1 != pid0:
                        break
                    time.sleep(2.0)
                time.sleep(8.0)
                oc._reconnect(o, n, "the LOCK restart")
                r.take_control()
                bench.ensure(r, {"freq": int(o.r[_other(n)].state.get("freq", F_USB)),
                                 "mode": int(o.r[_other(n)].state.get("mode", USB))})
            finally:
                o.changing -= 1
                o.planned.pop(n, None)
            t2 = time.time()
            time.sleep(3.0)
            meters = len(oc.meters(r, t2, time.time()))
            answered = _log_n(r, "base answered", "/mnt/app_logs/start_trace.txt")
            res["restart"] = {"counted": counted, "new_gui": bool(pid1) and pid1 != pid0, "meters_3s": meters,
                              "base_answered": (n_ans, answered), "dc_in": _pt()._dc_in(r)}
            if counted[:4] != [4, 3, 2, 1] or not res["restart"]["new_gui"] or meters < 10:
                raise Refused(f"{n}: LOCK held on: {res['restart']}")
            st.confirm(str(res["restart"]))
        return True, f"{n}'s LOCK: let go before the end no restart; held on, the countdown " \
                     f"{res['restart']['counted']}, the base and the GUI restarted, its readings back", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== input-handmic-f-keys, input-handmic-x6100-keys: the hand mic's keys ====

def _mic_f(o, n, r, out):
    """F1 and F2 by the remote's hkey on r's classic screen: F1 as it comes (Step up, held Step down: the defaults,
    with no row in params.db), F2 given NR toggle and held NB toggle (Settings > Keys, put back after)"""
    keys = _keys(r)
    act = {k: _action(keys, rx, "mic_actions") for k, rx in (("up", r"^Step up$"), ("down", r"^Step down$"),
                                                             ("nr", r"^NR toggle$"), ("nb", r"^NB toggle$"))}
    if None in act.values():
        raise Refused(f"{n}: the hand mic's actions lack {[k for k, v in act.items() if v is None]}")
    found = {k: _row_val(keys, "mic", k) for k in ("mic_f1", "mic_f1_long", "mic_f2", "mic_f2_long")}
    rows = {k: _prow(r, k) for k in ("press_f1", "long_f1")}
    out["found"] = {"keys": found, "rows": rows}
    if rows["press_f1"] is None and found["mic_f1"] != act["up"] or \
            rows["long_f1"] is None and found["mic_f1_long"] != act["down"]:
        raise Refused(f"{n}: F1 as it comes {found['mic_f1']}/{found['mic_f1_long']} with no rows (Step up "
                      f"{act['up']}, held Step down {act['down']} wanted)")
    with _keys_kept(r, "mic_f1", "mic_f1_long", "mic_f2", "mic_f2_long"):
        _key_set(r, "mic_f1", act["up"])
        _key_set(r, "mic_f1_long", act["down"])
        _key_set(r, "mic_f2", act["nr"])
        _key_set(r, "mic_f2_long", act["nb"])
        oc.classic(r)
        # the classic screen brings back its dial and mode a moment after (and with "Zoom and step per mode" that
        # mode's step): settled first. The 'moved again after being set: step 100 (asked 1000)' of 12-04 was the
        # bench's: "step" was not in bench.SET_ORDER, so ensure() never sent it
        bench.settled(r, still=0.8, timeout=4.0, keys=("freq", "mode", "step"))
        step0 = _st(r, "step")
        bench.ensure(r, {"step": 1000})
        try:
            bi = _bi()
            bi._hkey(r, "F1")
            up = _until(lambda: _st(r, "step") == 5000, 3)
            bi._hkey(r, "F1", hold=True)
            down = _until(lambda: _st(r, "step") == 1000, 3)
            out["f1"] = {"up": up, "down": down}
            if not (up and down):
                raise Refused(f"{n}: F1: step 1000 -> {'5000' if up else 'not up'}, held: {_st(r, 'step')} (1000)")
            nr0, nb0 = _st(r, "nr", 0), _st(r, "nb", 0)
            bi._hkey(r, "F2")
            nr1 = _until(lambda: _st(r, "nr", 0) != nr0, 3)
            bi._hkey(r, "F2")
            nr2 = _until(lambda: _st(r, "nr", 0) == nr0, 3)
            bi._hkey(r, "F2", hold=True)
            nb1 = _until(lambda: _st(r, "nb", 0) != nb0, 3)
            bi._hkey(r, "F2", hold=True)
            nb2 = _until(lambda: _st(r, "nb", 0) == nb0, 3)
            out["f2"] = {"nr": (nr1, nr2), "nb": (nb1, nb2)}
            if not (nr1 and nr2 and nb1 and nb2):
                raise Refused(f"{n}: F2 (NR toggle, held NB toggle): {out['f2']}")
        finally:
            bench.ensure(r, {"nr": 0, "nb": 0})
            if step0:
                bench.ensure(r, {"step": step0})
    return out


def t_handmic_f(o):
    """The hand mic's F1 and F2 on both at once by the remote's hkey (as the base reports them), the classic screen:
    F1 as it comes steps up (1 kHz -> 5 kHz), held down; F2 given NR toggle (Settings > Keys, as the web page sets it)
    toggles NR twice, held (NB toggle) NB twice. Settings > Keys, NR, NB and the step as found. Not here: the H-22's F3
    (no hkey for it: txcore3-handmic-owner, the owner's)"""
    res = {}
    try:
        with o.step("both: F1 up and held down, F2 NR and held NB, by hkey") as st:
            res = oa.each(o, lambda n, r: _mic_f(o, n, r, {}), wait=120)
            st.confirm(str({n: (v["f1"], v["f2"]) for n, v in res.items()}))
        return True, f"the hand mic's F1 and F2 take their Settings > Keys actions on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_handmic_owner(o):
    """The hand mics' keys with the owner at the radios (each step on both banners, the radio's state read as it is
    done), everything t_handmic_f does by hkey first; then the X6200's H-22: F3 given NR toggle, held NB toggle (no
    hkey for it: the owner presses it); the X6100's own mic on the X6100: XFC (the VFO), SPCH (the lock), FIL (the
    filter page) and FIL held (DFL's page), TUNER (the tuner on and off) and TUNER held (the tune cycle: the base's own
    carrier, the owner's owner_ok_atu_tune and the pads' rating, under a Watch, ending in receive; the tuner networks
    put back), GENE on 9.580 AM (the SWL panel, again the next station), NW (a channel saved: channels.json kept and
    put back); then the X6100's mic plugged into the X6200: XFC, SPCH and FIL there too, the H-22 back after"""
    H.owner_gate("hands", "someone at both radios with their hand mics (and the X6100's mic moved to the X6200)")
    _owner_file("atu_tune", "the X6100 mic's TUNER held: the radio's tuner tunes on the base's own carrier")
    import orch_cov_w_gated as og
    bi, wc = _bi(), _wc()
    res = {}
    rows0 = None
    a, b = H.A, H.B
    A_, B_ = o.r[a], o.r[b]
    try:
        with o.step("both: F1 up and held down, F2 NR and held NB, by hkey") as st:
            res["hkey"] = oa.each(o, lambda n, r: _mic_f(o, n, r, {}), wait=120)
            st.confirm(str({n: v["f1"] for n, v in res["hkey"].items()}))
        with bi._kept(A_, "/mnt/channels.json"), bi._own(o), \
                bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "vfo": bench.STEPPED},
                            "handmic-owner: the owner's keys move each radio's dial, VFO and mode alone"):
            with o.step(f"{b}: the H-22's F3 (NR toggle) and F3 held (NB toggle)") as st:
                keys = _keys(B_)
                nr_a, nb_a = _action(keys, r"^NR toggle$", "mic_actions"), _action(keys, r"^NB toggle$", "mic_actions")
                with _keys_kept(B_, "mic_f3", "mic_f3_long"):
                    _key_set(B_, "mic_f3", nr_a)
                    _key_set(B_, "mic_f3_long", nb_a)
                    oc.classic(B_)
                    nr0, nb0 = _st(B_, "nr", 0), _st(B_, "nb", 0)
                    bi._ask(o, b, "press the H-22's F3 once (NR)", lambda: _st(B_, "nr", 0) != nr0, 120)
                    bi._ask(o, b, "press the H-22's F3 again", lambda: _st(B_, "nr", 0) == nr0, 120)
                    bi._ask(o, b, "hold the H-22's F3 for a second (NB)", lambda: _st(B_, "nb", 0) != nb0, 120)
                    bi._ask(o, b, "hold the H-22's F3 again", lambda: _st(B_, "nb", 0) == nb0, 120)
                res["h22_f3"] = "NR and NB toggled and back"
                st.confirm(res["h22_f3"])
            oc.classic(A_)
            bench.ensure(A_, {"freq": F_USB, "mode": USB})
            with o.step(f"{a}: XFC, SPCH, FIL and FIL held") as st:
                vf = _st(A_, "vfo")
                bi._ask(o, a, "press XFC once", lambda: _st(A_, "vfo") != vf, 120)
                bi._ask(o, a, "press XFC again", lambda: _st(A_, "vfo") == vf, 120)
                bi._ask(o, a, "press SPCH once (the lock)", lambda: bool(A_.state.get("ulock")), 120)
                bi._ask(o, a, "press SPCH again", lambda: not A_.state.get("ulock"), 120)
                t0 = _fk(A_)
                bi._ask(o, a, "press FIL once (the filter page)", lambda: _fk(A_) != t0, 120, every=1.0)
                fil = _fk(A_)
                bi._ask(o, a, "hold FIL for a second (DFL's page)",
                        lambda: any(t.startswith("Step") for t in _fk(A_)), 120, every=1.0)
                res["x6100_keys"] = {"fil": fil, "fil_held": _fk(A_)}
                st.confirm(str(res["x6100_keys"]))
            with o.step(f"{a}: TUNER: the tuner on and off; TUNER held: the tune cycle, ending in receive") as st:
                atu0 = _st(A_, "atu", 0)
                bi._ask(o, a, "press TUNER once (the tuner switched)", lambda: _st(A_, "atu", 0) != atu0, 120)
                bi._ask(o, a, "press TUNER again", lambda: _st(A_, "atu", 0) == atu0, 120)
                top_w = og.ATU_MAX_W.get(a, 10.0)
                pads = {x.get("at"): float(x.get("watts", 0))
                        for x in o.c.get("profiles", {}).get("radios", {}).get("pads", [])}
                if (pads.get(a) or 0) < top_w:
                    raise Refused(f"{a}'s pad is rated {pads.get(a)} W, under the {top_w} W its tuner may send: TUNER "
                                  f"not held")
                rows0 = og._atu_rows(A_)
                bench.ensure(A_, {"pwr": H.W})
                with og._session(o, "txcore3-handmic-owner tuner", a, F_USB, watch_w=top_w) as watch:
                    t1 = time.time()
                    bi._ask(o, a, "hold TUNER until the radio tunes, then let go",
                            lambda: bool(oc.tx_spans(A_, t1)) and not A_.tx, 120, every=0.2)
                    A_.wait("back in receive", lambda: not A_.tx or watch.why, 15)
                res["tuner"] = {"overs": [round((y or time.time()) - x, 1) for x, y in oc.tx_spans(A_, t1)],
                                "said": [m for m in oa.msgs_since(A_, t1) if "Tuner" in m][:2]}
                bench.ensure(A_, {"atu": atu0})
                st.confirm(str(res["tuner"]))
            with o.step(f"{a}: GENE on 9.580 AM (the SWL panel, again the next station), NW (a channel saved)") as st:
                bench.ensure(A_, {"freq": 9580000, "mode": AM})
                k0 = len(bi._log_lines(A_, "hand mic: key"))
                alone, gene = bi._picture_moved(o, A_, "handmic gene", lambda: bi._ask(
                    o, a, "press GENE once (the SWL panel)", lambda: len(bi._log_lines(A_, "hand mic: key")) > k0, 120,
                    every=1.0))
                k1 = len(bi._log_lines(A_, "hand mic: key"))
                alone2, gene2 = bi._picture_moved(o, A_, "handmic gene next", lambda: bi._ask(
                    o, a, "press GENE again (the next station)", lambda: len(bi._log_lines(A_, "hand mic: key")) > k1,
                    120, every=1.0))
                c0 = len(json.loads(oa.ssh(A_, "cat /mnt/channels.json 2>/dev/null || echo '{}'")).get("channels", []))
                bi._ask(o, a, "press NW once (the station saved as a channel)",
                        lambda: len(json.loads(oa.ssh(A_, "cat /mnt/channels.json")).get("channels", [])) > c0, 120,
                        every=1.5)
                res["gene_nw"] = {"gene": (alone, gene), "next": (alone2, gene2), "channels_before": c0}
                for x, y in ((alone, gene), (alone2, gene2)):
                    if x is not None and y < max(0.03, 2.0 * x):
                        raise Refused(f"{a}: GENE changed the screen {y:.1%} (by itself {x:.1%}): no SWL panel?")
                st.confirm(str(res["gene_nw"]))
            with o.step(f"{b}: the X6100's mic plugged in: XFC, SPCH and FIL there") as st:
                oc.classic(B_)
                bench.ensure(B_, {"freq": F_USB, "mode": USB})
                wc._owner_done(o, B_, "UNPLUG THE H-22 FROM THE X6200 AND PLUG THE X6100'S HAND MIC IN")
                vf = _st(B_, "vfo")
                bi._ask(o, b, "press the X6100 mic's XFC once", lambda: _st(B_, "vfo") != vf, 120)
                bi._ask(o, b, "press XFC again", lambda: _st(B_, "vfo") == vf, 120)
                bi._ask(o, b, "press SPCH once (the lock)", lambda: bool(B_.state.get("ulock")), 120)
                bi._ask(o, b, "press SPCH again", lambda: not B_.state.get("ulock"), 120)
                t0 = _fk(B_)
                bi._ask(o, b, "press FIL once", lambda: _fk(B_) != t0, 120, every=1.0)
                res["x6100_mic_on_x6200"] = "XFC, SPCH, FIL"
                wc._owner_done(o, B_, "PUT THE H-22 BACK ON THE X6200")
                st.confirm(res["x6100_mic_on_x6200"])
        return True, f"the hand mics' keys with the owner: F1/F2 by hkey, the H-22's F3, the X6100 mic's XFC, SPCH, " \
                     f"FIL, TUNER {res['tuner']}, GENE, NW, and on the X6200 too", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.take_control()
                r.send("set lock 0")
                bench.ensure(r, {"nr": 0, "nb": 0})
            except CATCH:
                pass
        if rows0 is not None:
            try:
                bench.ensure(A_, {"atu": 0})
                og._atu_put_back(o, A_, rows0)
            except CATCH as e:
                o.st.ev(f"{a}: its tuner networks not put back: {e}", "bad")
        oa.home_both(o)


# ==== radio-core-band-keys: every way to the next band, through the band list ====

def _bands_sorted(r):
    import orch_cov_p_sys as ps
    lst = ps._bands(r)
    return sorted(lst, key=lambda x: int(x["a"]))


def _band_of(lst, f):
    """The index of the band of lst (sorted) f lies in (its start in, its stop out), None outside them all"""
    f = int(f or 0)
    return next((i for i, b in enumerate(lst) if int(b["a"]) <= f < int(b["b"]) or f == int(b["b"]) == int(lst[-1]["b"])
                 ), None)


def _band_walk(o, label, press, bands, ups=3, downs=3, radios=None):
    """press(n, r, up) on each radio at once (radios: the names, both by default), ups times up then downs times down:
    each time its dial in the next band of its own list, from the band it was in; [(freq, band name)] per radio"""
    names = radios or [H.A, H.B]
    seen = {n: [] for n in names}
    for up in [True] * ups + [False] * downs:
        before = {n: _st(o.r[n], "freq") for n in names}

        def one(n, r, up=up):
            if n not in names:
                return None
            i = _band_of(bands[n], before[n])
            if i is None:
                raise Refused(f"{n}: {before[n]} lies in none of its bands")
            want = i + (1 if up else -1)
            if not 0 <= want < len(bands[n]):
                raise Refused(f"{n}: no band {'above' if up else 'below'} {bands[n][i]['n']}")
            press(n, r, up)
            ok = _until(lambda: _band_of(bands[n], _st(r, "freq")) == want, 5)
            return _st(r, "freq"), bands[n][want]["n"], ok
        got = H.in_parallel(o, one, wait=30)
        for n in names:
            f, name, ok = got[n]
            seen[n].append((f, name))
            if not ok:
                raise Refused(f"{n}: {label} {'up' if up else 'down'} from {before[n]}: {f} ({name} wanted)")
    return seen


def t_band_keys(o, kbd=False):
    """The next band from the frequency, through each radio's active bands in order (its band list as the remote sends
    it, 'bands [...]'), on both at once from 14.200 USB on the classic screen, each way three bands up and three down
    (each radio its own list: declared), the dial back on 14.200 after each (each band's last frequency): the BAND
    keys; the remote's 'set band +1/-1' (the browser's panel); the hand mic's UP and DOWN held (hkey); the walkie's
    Band + and Band - (WLK 1, walkie mode); with kbd (needs "bt") the keyboard's CapsLock+Up and Down too, on the radios
    with the keyboard connected"""
    if kbd:
        H.owner_gate("bt", "the band keys from a keyboard's CapsLock+Up/Down")
    bi = _bi()
    res = {}
    try:
        kb = bi._kbds(o) if kbd else {}
        bands = {n: _bands_sorted(r) for n, r in _both(o)}
        res["bands"] = {n: [b["n"] for b in v] for n, v in bands.items()}
        oa.align(o, F_USB, USB)
        for _, r in _both(o):
            oc.classic(r)

        def back(what):
            o.both({"freq": F_USB, "mode": USB})

        ways = [("BAND keys", lambda n, r, up: bench.tap(r, "BAND_UP" if up else "BAND_DOWN")),
                ("set band", lambda n, r, up: (r.take_control(), r.send(f"set band {1 if up else -1}"))),
                ("hand mic UP/DOWN held", lambda n, r, up: bi._hkey(r, "UP" if up else "DOWN", hold=True))]
        if kbd:
            ways.append(("CapsLock+Up/Down", lambda n, r, up: bi._type(r, kb[n]["dev"],
                                                                       [("capslock", "up" if up else "down")])))
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "band-keys: each radio steps through its own band list (each band's own mode)"):
            with bi._own(o):
                for name, press in ways:
                    with o.step(f"{name}: three bands up, three down, on each radio's list") as st:
                        radios = list(kb) if name.startswith("CapsLock") else None
                        got = _band_walk(o, name, press, bands, radios=radios)
                        ends = {n: _st(o.r[n], "freq") for n in got}
                        res[name] = {n: [x[1] for x in v] for n, v in got.items()}
                        if any(v != F_USB for v in ends.values()):
                            raise Refused(f"{name}: back on 20 m the dial reads {ends} ({F_USB} wanted: the band's "
                                          f"last frequency)")
                        back(name)
                        st.confirm(str(res[name]))
            with o.step("the walkie's Band + and Band - (WLK 1, walkie mode on both)") as st:
                with oa.walkie_both(o):
                    with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                     "band-keys walkie: each radio its own band list"):
                        for _, r in _both(o):
                            oa._wlk_page(r, 1)
                        got = _band_walk(o, "walkie Band +/-", lambda n, r, up: oa.wpress(r, "F3" if up else "F4"),
                                         bands, ups=2, downs=2)
                        res["walkie"] = {n: [x[1] for x in v] for n, v in got.items()}
                st.confirm(str(res["walkie"]))
        return True, f"every way to the next band went through each radio's band list in order and back: " \
                     f"{ {k: v for k, v in res.items() if k != 'bands'} }", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== radio-core-band-default-mode: a band with no mode saved (the WR12's NFM too) ====

def t_band_default_wr12(o):
    """Bands with no mode saved: scr-band-default first (60 m USB, 80 m LSB, 15 m USB, broadcast AM on both, the X6200
    alone on FM broadcast WFM and the airband AM); then the X6200 with its WR12 on HOST (WR12 on HOST on, put back): 2 m
    (band 301) with its mode row taken out (params.db copied first, the row put back after): 145.500 opens in NFM, the
    band only the WR12 receives"""
    wc, ws = _wc(), _ws()
    x = o.r[H.B]
    if not wc._wr12_plugged(x):
        raise Refused("needs the owner's word: the WR12 on the X6200's HOST port (NFM where only it receives)")
    res = {}
    v = None
    taken = False
    try:
        ok, says, data = ws.t_band_default(o)
        res["bands"] = data
        if not ok:
            return False, f"scr-band-default's part: {says}", res
        _backup_db(x, "band-default-wr12")
        with oa.cfg_kept(x, {"wr12": 1}), bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                                      "band-default: the X6200 alone on 2 m through its WR12"):
            o.changing += 1
            try:
                with o.step("x6200: 2 m with no mode saved, the WR12 on: 145.500 in NFM") as st:
                    time.sleep(4.0)
                    v = ws._band_row(x, 301, "vfoa_mode")
                    oa.ssh(x, _sqlw("delete from band_params where bands_id=301 and name='vfoa_mode'") + "; true")
                    taken = True
                    bench.ensure(x, {"freq": 145500000})
                    time.sleep(1.5)
                    got = _st(x, "mode")
                    res["2m"] = got
                    bench.ensure(x, {"freq": F_USB, "mode": USB})
                    if got != NFM:
                        raise Refused(f"x6200 on 145.500 with no mode saved: mode {got} (NFM {NFM} wanted)")
                    st.confirm(f"mode {got}")
            finally:
                bench.ensure(x, {"freq": F_USB, "mode": USB})
                o.changing -= 1
        return True, f"bands with no mode saved open in their default mode, the WR12's 2 m in NFM: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if taken:
            try:
                time.sleep(bench.DB_SETTLE_S)
                q = (f"insert or replace into band_params(bands_id,name,val) values(301,'vfoa_mode',{v})" if v is not None
                     else "delete from band_params where bands_id=301 and name='vfoa_mode'")
                oa.ssh(x, _sqlw(q) + "; true")
            except CATCH as e:
                o.st.ev(f"x6200: 2 m's mode row not put back ({v}): {e}", "bad")
        oa.home_both(o)


# ==== radio-core-band-last-frequency: a band opens where it was left; one saved outside it at its start ====

def _band_row(r, band, name):
    v = _sql(r, f"select val from band_params where bands_id={int(band)} and name='{name}'")
    return int(v) if re.fullmatch(r"-?\d+", v) else None


def t_band_last_freq(o):
    """Each band's last frequency on both at once, on the classic screen: 14.074 USB, BAND_UP (17 m), BAND_DOWN:
    14.074 again; the same by 'set band +1/-1'. Then #168, a frequency saved outside its band (as CAT left it when it
    tuned VFO A while B was in use): 40 m SSB's vfoa_freq written 14.200 on each radio while it is on 30 m (params.db
    copied first, the row put back after): BAND_DOWN from 30 m opens 40 m SSB at its start (7.040), not on 20 m; the
    next BAND_DOWN goes on from that dial (40 m CW), BAND_UP twice back to 30 m (the list from the dial, declared: each
    band's own mode)"""
    res = {}
    saved, starts = {}, {}
    try:
        oa.align(o, 14074000, USB)
        for _, r in _both(o):
            oc.classic(r)
        for name, up, down in (("BAND keys", lambda r: bench.tap(r, "BAND_UP"), lambda r: bench.tap(r, "BAND_DOWN")),
                               ("set band", lambda r: (r.take_control(), r.send("set band 1")),
                                lambda r: (r.take_control(), r.send("set band -1")))):
            with o.step(f"{name}: from 14.074 a band up and back: 14.074 again on both") as st:
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED}, "band-last-freq: each band's own "
                                                                                 "memory"):
                    o.changing += 1
                    try:
                        def one(n, r, up=up, down=down):
                            up(r)
                            if not _until(lambda: abs(_st(r, "freq", 0) - 14074000) > 400000, 5):
                                raise Refused(f"{n}: {name} up left the dial on {_st(r, 'freq')}")
                            f_up = _st(r, "freq")
                            time.sleep(1.0)
                            down(r)
                            if not _until(lambda: _st(r, "freq") == 14074000, 5):
                                raise Refused(f"{n}: {name} down came back on {_st(r, 'freq')}, not 14.074000")
                            return f_up
                        got = H.in_parallel(o, one, wait=30)
                    finally:
                        o.changing -= 1
                res[name] = got
                st.confirm(str(got))
        with o.step("both: 40 m SSB's frequency saved as 14.200 (outside it), the dial on 30 m") as st:
            oa.align(o, 10120000, CW)
            time.sleep(bench.DB_SETTLE_S)
            for n, r in _both(o):
                row = _sql(r, "select id || ' ' || start_freq from bands where id < 100 and start_freq <= 7100000 "
                              "and stop_freq > 7100000").split()
                if len(row) != 2 or not row[0].isdigit():
                    raise Refused(f"{n}: no band of 7.100 MHz in its bands table ({row!r})")
                bid = row[0]
                starts[n] = int(row[1])
                _backup_db(r, "band-last-freq")
                saved[n] = (int(bid), _band_row(r, int(bid), "vfoa_freq"))
                oa.ssh(r, _sqlw(f"insert or replace into band_params(bands_id,name,val) values({bid},'vfoa_freq',"
                                f"14200000)") + "; true")
            st.confirm(str(saved))
        with o.step("BAND_DOWN from 30 m: 40 m SSB at its start (7.040), not 20 m; the next keys go on from there") as st:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED}, "band-last-freq #168: each band's own "
                                                                             "mode"):
                o.changing += 1
                try:
                    def walk(n, r):
                        lst = _bands_sorted(r)
                        bench.tap(r, "BAND_DOWN")
                        if not _until(lambda: _st(r, "freq", 0) < 9000000, 5):
                            raise Refused(f"{n}: BAND_DOWN from 30 m: {_st(r, 'freq')}")
                        time.sleep(0.8)
                        f40 = _st(r, "freq")
                        i40 = _band_of(lst, f40)
                        if i40 is None or i40 == 0:
                            raise Refused(f"{n}: 40 m opened on {f40}, in no band with one below it in its list")
                        bench.tap(r, "BAND_DOWN")
                        _until(lambda: _band_of(lst, _st(r, "freq")) == i40 - 1, 5)
                        f_next = _st(r, "freq")
                        below = int(lst[i40 - 1]["a"]) <= (f_next or 0) <= int(lst[i40 - 1]["b"])
                        bench.tap(r, "BAND_UP")
                        _until(lambda: _band_of(lst, _st(r, "freq")) == i40, 5)
                        bench.tap(r, "BAND_UP")
                        _until(lambda: 10100000 <= _st(r, "freq", 0) <= 10150000, 5)
                        f30 = _st(r, "freq")
                        return {"40m": f40, "band": lst[i40]["n"], "next_down": f_next, "below": below,
                                "below_band": lst[i40 - 1]["n"], "back_30m": f30}
                    got = H.in_parallel(o, walk, wait=60)
                finally:
                    o.changing -= 1
            res["168"] = got
            bad = [f"{n}: {g} (its start {starts[n]} wanted)" for n, g in got.items()
                   if g["40m"] != starts[n] or not g["below"] or not 10100000 <= (g["back_30m"] or 0) <= 10150000]
            if bad:
                raise Refused("a band saved outside its edges: " + "; ".join(bad))
            st.confirm(str(got))
        return True, f"each band's last frequency on both ({res['BAND keys']}, {res['set band']}); 40 m SSB saved on " \
                     f"20 m opened at its start: {res['168']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            oa.align(o, F_USB, USB)
            time.sleep(bench.DB_SETTLE_S)
        except CATCH:
            pass
        for n, (bid, v) in saved.items():
            q = (f"insert or replace into band_params(bands_id,name,val) values({bid},'vfoa_freq',{v})" if v is not None
                 else f"delete from band_params where bands_id={bid} and name='vfoa_freq'")
            try:
                oa.ssh(o.r[n], _sqlw(q) + "; true")
            except CATCH as e:
                o.st.ev(f"{n}: 40 m SSB's frequency row not put back ({v}): {e}", "bad")
        oa.home_both(o)


# ==== input-kbd-capslock-chords: CapsLock's chords, where and how they act ====

JTTY_TEXT = "Q2TST CAPS TEST"
BL = "/sys/class/backlight/backlight"


def _dark(r):
    """r's panel dark (its backlight's bl_power not 0), read over SSH (the bench's link may be closed)"""
    return oa.ssh(r, f"cat {BL}/bl_power 2>/dev/null; true").strip() not in ("", "0")


def _jtty_over(o, s, l, dev, n_macro, label):
    """s's JTTY macro n_macro by CapsLock+N on its keyboard inside an over at 0.1 W (H.over on JTTY's own dial, both
    apps open), l's JTTY decoding; whether l's text log got the macro's text"""
    import suite_air_b as ab
    import suite_more
    wc = _wc()
    S, L = o.r[s], o.r[l]
    tl0 = ab.tl_sizes(L.host)
    try:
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

        def body(watch):
            with wc._at_radio(o, S):
                wc._kbd(S, dev, wc.k_chord(str(n_macro)))
                S.wait("its macro on the air", lambda: S.tx or watch.why, 6)
                S.wait("its end", lambda: not S.tx or watch.why, 20)
        H.over(o, s, l, f, m, label, body, pages=False)
        o.changing += 1
        try:
            bench.close_apps(L)
        finally:
            o.changing -= 1
        got = ab.tl_wait(L.host, tl0, lambda ls: any(" JTTY RX " in x and JTTY_TEXT in x.upper() for x in ls))
        return [x[-80:] for x in got if " JTTY RX " in x][-2:]
    finally:
        o.changing += 1
        try:
            for r in (S, L):
                bench.close_apps(r)
            H.textlog_back(L.host, tl0)
        finally:
            o.changing -= 1


def t_kbd_chords(o, s, l):
    """CapsLock's chords on s's keyboard (needs "bt"; its keys written into its own node, Shortcuts on), the classic
    screen: K the lock (twice), P a picture (removed after), S Settings, F the frequency box (Esc), Up a band up held 2 s:
    one band only (once a press), Down back; in an app (Bands) CapsLock+K does nothing; on 14.050 CW 'vvv' typed in the
    CW line, CapsLock+K twice, Enter: l decodes VVV, no K (the chord's key never typed; 0.1 W); the panel dark (Screen
    off 1 min, the bench's link to s closed meanwhile: a viewer keeps it lit, a planned silence): the first CapsLock+K
    only lights it (the lock as it was), the next one locks; JTTY's macros 1 and 8 by CapsLock+1 and +8 (its macros
    file the test's own, put back), each sent at 0.1 W and in l's JTTY text log"""
    H.owner_gate("bt", f"CapsLock's chords on {s}'s keyboard")
    wc, bi = _wc(), _bi()
    S, L = o.r[s], o.r[l]
    dev, kname = wc._kbd_dev(S)
    res = {"keyboard": kname}
    png0 = bi._pngs(S)
    lock0 = bool(S.state.get("ulock"))
    try:
        oa.align(o, F_USB, USB)
        oc.classic(S)
        with oa.cfg_kept(S, {"kbd_shortcuts": 1}):
            with o.step(f"{s}: K the lock twice, P a picture, S Settings, F the frequency box") as st:
                with wc._at_radio(o, S):
                    wc._kbd(S, dev, wc.k_chord("k"))
                    k1 = _until(lambda: bool(S.state.get("ulock")) != lock0, 3)
                    wc._kbd(S, dev, wc.k_chord("k"))
                    k2 = _until(lambda: bool(S.state.get("ulock")) == lock0, 3)
                    p0 = bi._pngs(S)
                    wc._kbd(S, dev, wc.k_chord("p"))
                    pic = _until(lambda: bool(bi._pngs(S) - p0), 6, 0.5)
                    wc._kbd(S, dev, wc.k_chord("s"))
                    sett = _until(lambda: oa.win(S).lower().startswith("settings"), 4)
                    bi._settings_close(S)
                    oc.classic(S)
                    wc._kbd(S, dev, wc.k_chord("f"))
                    time.sleep(1.0)
                    box = oa.popup_text(o, S, "capslock-f box")[1]
                    fbox = oa.ocr_has(box, "MHz")
                    wc._kbd(S, dev, wc.k_key("ESC"))
                res["chords"] = {"lock": (k1, k2), "picture": pic, "settings": sett, "freq_box": fbox}
                if not (k1 and k2 and pic and sett and fbox):
                    raise Refused(f"{s}: the chords {res['chords']}")
                st.confirm(str(res["chords"]))
            with o.step(f"{s}: CapsLock+Up held 2 s: one band up only; CapsLock+Down back") as st:
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 f"kbd-chords: {s}'s dial a band up alone"), wc._at_radio(o, S):
                    lst = _bands_sorted(S)
                    i0 = _band_of(lst, _st(S, "freq"))
                    wc._kbd(S, dev, [("down", 58), ("wait", 0.08), ("down", KEY_UP), ("wait", 2.0), ("up", KEY_UP),
                                     ("up", 58), ("wait", 0.5)])
                    time.sleep(1.0)
                    i1 = _band_of(lst, _st(S, "freq"))
                    wc._kbd(S, dev, [("down", 58), ("wait", 0.08), ("tap", KEY_DOWN, 0.08), ("up", 58), ("wait", 0.5)])
                    back = _until(lambda: _st(S, "freq") == F_USB, 4)
                res["held"] = {"from": lst[i0]["n"], "to": lst[i1]["n"] if i1 is not None else None, "back": back}
                if i1 != i0 + 1 or not back:
                    raise Refused(f"{s}: CapsLock+Up held 2 s: {res['held']} (one band up wanted)")
                st.confirm(str(res["held"]))
            with o.step(f"{s}: in the Bands app CapsLock+K does nothing") as st:
                o.changing += 1
                try:
                    oc.open_app(S, 119, "Bands")
                    with wc._at_radio(o, S):
                        u = bool(S.state.get("ulock"))
                        wc._kbd(S, dev, wc.k_chord("k"))
                        time.sleep(1.5)
                        res["in_app"] = bool(S.state.get("ulock")) == u and oa.win(S).lower().startswith("bands")
                    S.take_control()
                    bench.close_apps(S)
                finally:
                    o.changing -= 1
                if not res["in_app"]:
                    raise Refused(f"{s}: CapsLock+K in the Bands app changed the lock (or closed it)")
                st.confirm("nothing")
            with o.step(f"{s} on 14.050 CW: 'vvv', CapsLock+K twice, Enter: {l} decodes VVV, no K") as st:
                oc.ensure_alike(o, F_LINE, CW, agc=oc.cw_agc(s))
                oc.classic(S)
                with oa.cfg_kept(S, {"cw_live": 0, "key_speed": 20}):
                    with oc.session(o, f"kbd-chords {s} cw line", [s], F_LINE) as watch, wc._at_radio(o, S):
                        oc.role(o, s)
                        L.cw = ""
                        wc._kbd(S, dev, wc.k_type("vvv") + wc.k_chord("k") + wc.k_chord("k") + wc.k_key("ENTER"))
                        S.wait("on the air at Enter", lambda: S.tx or watch.why, 6)
                        oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                        heard, flat = wc._heard(L)
                res["cw_line"] = heard
                if "VVV" not in flat or "VVVK" in flat or "KK" in flat:
                    raise Refused(f"{l} decoded {heard!r}: VVV without the chord's K wanted")
                st.confirm(heard)
            with o.step(f"{s}'s panel dark (Screen off 1 min, the bench's link closed): the first CapsLock+K only "
                        f"lights it, the next locks") as st:
                oa.align(o, F_USB, USB)
                oc.classic(S)
                import suite_cover_a as ca
                u0 = bool(S.state.get("ulock"))
                with oc.disp_kept(S, {"screen_off_min": 1}):
                    o.planned[s] = "planned: the bench's link closed for the dark screen (a viewer keeps it lit)"
                    S.r.close()
                    lit = went_dark = None
                    try:
                        time.sleep(2.0)
                        if ca.remote_peers(S.host):
                            raise Refused(f"{s}: other remote connections keep its screen lit")
                        went_dark = _until(lambda: _dark(S), 110, 3.0)
                        if went_dark:
                            wc._kbd(S, dev, wc.k_chord("k"))
                            time.sleep(1.0)
                            lit = not _dark(S)
                    finally:
                        oc._reconnect(o, s, "the dark screen's minute")
                        S.take_control()
                        o.planned.pop(s, None)
                    _until(lambda: "ulock" in S.state, 6)
                    u1 = bool(S.state.get("ulock"))
                    with wc._at_radio(o, S):
                        wc._kbd(S, dev, wc.k_chord("k"))
                        u2 = _until(lambda: bool(S.state.get("ulock")) != u0, 3)
                        wc._kbd(S, dev, wc.k_chord("k"))
                        _until(lambda: bool(S.state.get("ulock")) == u0, 3)
                res["dark"] = {"went_dark": went_dark, "lit_by_first": lit, "lock_after_first": u1 == u0,
                               "second_locks": u2}
                if not (went_dark and lit and u1 == u0 and u2):
                    raise Refused(f"{s}: on the dark panel: {res['dark']}")
                st.confirm(str(res["dark"]))
            with o.step(f"{s} in JTTY: CapsLock+1 and CapsLock+8 send macros 1 and 8, {l} decodes them") as st:
                with oa.file_kept(S, "/mnt/jtty_macros.txt"):
                    lines = "".join(f"BENCH{i}\\t{JTTY_TEXT if i in (1, 8) else 'Q2TST ' + str(i)}\\n"
                                    for i in range(1, 9))
                    oa.ssh(S, f"printf '{lines}' > /mnt/jtty_macros.txt")
                    got = {}
                    for k in (1, 8):
                        got[k] = _jtty_over(o, s, l, dev, k, f"txcore3-kbd-chords jtty {k} {s}>{l}")
                        if not any(JTTY_TEXT in x.upper() for x in got[k]):
                            raise Refused(f"CapsLock+{k}: {l}'s text log has no JTTY RX line with {JTTY_TEXT!r} "
                                          f"({got[k]})")
                res["jtty"] = got
                st.confirm(str(got))
        return True, f"{s}'s CapsLock chords ({kname}): {res['chords']}, once a press, nothing in an app, never typed " \
                     f"({res['cw_line']!r}), the dark panel lit first, JTTY's macros 1 and 8 decoded", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            for p in bi._pngs(S) - png0:
                oa.ssh(S, f"rm -f '{p}'")
            S.take_control()
            S.send("set lock 1" if lock0 else "set lock 0")
        except CATCH:
            pass
        oa.home_both(o)


# ==== input-kbd-capslock-ptt: CapsLock+Space ====

def t_kbd_ptt(o, s, l):
    """CapsLock+Space on s (needs "bt" and the owner's hands): the second wave's kbd-ptt (on the air within 2 s, said,
    the bench's take refused, off again, refused outside the bands); then the owner switches the keyboard off while it
    keys (0.1 W, 14.040 CW): off the air at once, 'PTT off: keyboard gone'; and tools/keyboard's host test of the toggle
    (kbd_ptt_test: let go when not on the air in 2 s, when the base's data stops 3 s, after three minutes, when the
    keyboard goes; a refused key leaves it off) for what the Watch's 16 s and a healthy base do not let the bench do"""
    H.owner_gate("bt", f"CapsLock+Space on {s}'s keyboard")
    H.owner_gate("hands", f"the owner switching {s}'s keyboard off while CapsLock+Space keys it")
    wc = _wc()
    S = o.r[s]
    res = {}
    try:
        with o.step("tools/keyboard's host test of CapsLock+Space (kbd_ptt_test)") as st:
            res["host"] = _host_run("keyboard", "kbd_ptt_test", ["./kbd_ptt_test"])
            st.confirm(res["host"][-80:])
        ok, says, data = wc.t_kbd_ptt(o, s, l)
        res["kbd_ptt"] = data
        if not ok:
            return False, f"kbd-ptt's part: {says}", res
        dev, kname = wc._kbd_dev(S)
        with o.step(f"{s}: CapsLock+Space keyed, the owner switches the keyboard off: off the air, 'keyboard gone'") as st:
            oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
            oc.classic(S)
            with oa.cfg_kept(S, {"kbd_shortcuts": 1}):
                wc._owner_done(o, S, f"GET READY TO SWITCH {s.upper()}'S KEYBOARD OFF AS SOON AS IT KEYS")
                with oc.session(o, f"kbd-ptt-gone {s}", [s], F_CW) as watch, wc._at_radio(o, S):
                    oc.role(o, s)
                    t0 = time.time()
                    wc._kbd(S, dev, wc.k_chord("SPACE"))
                    S.wait("on the air", lambda: S.tx or watch.why, 3)
                    wc._banner(o, f"SWITCH {s.upper()}'S KEYBOARD OFF NOW")
                    try:
                        gone = _until(lambda: not S.tx, 12, 0.1)
                    finally:
                        wc._banner_back(o)
                        if S.tx:
                            S.stop()
                    said = _msg_any(S, t0, r"PTT off: keyboard gone")
            res["gone"] = {"off": gone, "said": said, "on_s": [round((b or time.time()) - a, 1)
                                                               for a, b in oc.tx_spans(S, t0)]}
            if not gone or not said:
                raise Refused(f"{s}: the keyboard switched off: {res['gone']}")
            wc._owner_done(o, S, f"SWITCH {s.upper()}'S KEYBOARD ON AGAIN (IT RECONNECTS)")
            st.confirm(str(res["gone"]))
        return True, f"{s}'s CapsLock+Space ({kname}): {says}; let go when the keyboard went ({res['gone']['said']!r}); " \
                     f"the host test: {res['host'][-60:]}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== input-mouse: the mouse ====

def _to_fkey_groups(k):
    """Mouse moves (the Rii's touchpad, kbd-mouse's scale: 2 screen px a unit) to the F key k's middle at the foot of
    the screen, from the top left corner"""
    bi = _bi()
    nx = int(round((40 + 80 * (k - 1)) / 11.0))
    g = [[(bi.EV_REL, bi.REL_X, -300), (bi.EV_REL, bi.REL_Y, -300)]]
    for i in range(max(nx, 20)):
        g.append(([(bi.EV_REL, bi.REL_X, 11)] if i < nx else []) + ([(bi.EV_REL, bi.REL_Y, 11)] if i < 20 else []))
    g += [[(bi.EV_REL, bi.REL_Y, 3)] for _ in range(5)]
    return [x for x in g if x]


def t_mouse(o):
    """The mouse (Settings > Keys > Mouse on, put back) on the radios with the Rii's touchpad connected (needs "bt"):
    the second wave's kbd-mouse first (opened, the wheel the MFK, right ESC, left a tap on Settings' F4); then the arrow
    drawn after a move and gone 5 s later (Settings' page pictured: a change where it was); the middle button the MFK
    pressed (Settings' focus into edit and out again); held and moved, Settings' cards scroll (the picture of its cards
    changes, the tab kept); held left a long press (DFL's Step button held: 'Added to VOL encoder' or the like,
    encoder_bind changed; put back); and a mouse-type paddle (the owner's hands) stays the paddle with Mouse on: its
    presses decoded with the trainer open (0 W), no tap, no arrow"""
    H.owner_gate("bt", "the Rii X1's touchpad on and connected to a radio")
    H.owner_gate("hands", "a mouse-type USB paddle plugged in with Mouse on")
    import orch_cov_ui as ou
    bi, wc = _bi(), _wc()
    res = {}
    try:
        ok, says, data = bi.t_kbd_mouse(o)
        res["kbd_mouse"] = data
        if not ok:
            return False, f"kbd-mouse's part: {says}", res
        mice = {n: m for n, r in _both(o) for m in [bi._bt_mouse(r)] if m}
        with bi._own(o):
            for n, m in mice.items():
                r, dev, out = o.r[n], m["dev"], res.setdefault(n, {})
                with oa.cfg_kept(r, {"mouse": 1, "knob_info": 0}):
                    with o.step(f"{n}: the arrow drawn after a move, gone 5 s later") as st:
                        bi._settings(r, "General")
                        oa.ssh(r, bi._mouse_sh(dev, [[(bi.EV_REL, bi.REL_X, 40), (bi.EV_REL, bi.REL_Y, 30)]]))
                        time.sleep(0.4)
                        a = oa.shot(o, r, "mouse arrow on")
                        time.sleep(6.5)
                        b = oa.shot(o, r, "mouse arrow gone")
                        time.sleep(0.6)
                        c = oa.shot(o, r, "mouse arrow still gone")
                        if not (a and b and c):
                            raise Refused(f"{n}: its screen not pictured")
                        d_ab, d_bc = ou._diff(a, b, (0, 0, 800, 480)), ou._diff(b, c, (0, 0, 800, 480))
                        out["arrow"] = (d_ab, d_bc)
                        if d_ab is None or d_bc is None or d_ab <= max(0.0005, 3 * d_bc):
                            raise Refused(f"{n}: the arrow's going changed the picture {d_ab} (by itself {d_bc})")
                        st.confirm(f"{d_ab:.2%} against {d_bc:.2%}")
                    with o.step(f"{n}: the middle button: Settings' focus into edit and out") as st:
                        f0 = oa.focus(r)
                        oa.ssh(r, bi._mouse_sh(dev, [[(bi.EV_KEY, bi.BTN_MIDDLE, 1)], [(bi.EV_KEY, bi.BTN_MIDDLE, 0)]]))
                        time.sleep(0.8)
                        f1 = oa.focus(r)
                        oa.ssh(r, bi._mouse_sh(dev, [[(bi.EV_KEY, bi.BTN_MIDDLE, 1)], [(bi.EV_KEY, bi.BTN_MIDDLE, 0)]]))
                        time.sleep(0.8)
                        f2 = oa.focus(r)
                        out["middle"] = (f0.get("edit"), f1.get("edit"), f2.get("edit"))
                        if f1.get("edit") == f0.get("edit") or f2.get("edit") != f0.get("edit"):
                            raise Refused(f"{n}: the middle button: the focus's edit {out['middle']}")
                        st.confirm(str(out["middle"]))
                    with o.step(f"{n}: held and moved: Settings' cards scroll, the tab kept") as st:
                        p0 = oa.shot(o, r, "mouse drag before")
                        g = [[(bi.EV_REL, bi.REL_X, -300), (bi.EV_REL, bi.REL_Y, -300)]]
                        g += [[(bi.EV_REL, bi.REL_X, 11), (bi.EV_REL, bi.REL_Y, 9)] for _ in range(20)]
                        g += [[(bi.EV_KEY, bi.BTN_LEFT, 1)]] + [[(bi.EV_REL, bi.REL_Y, -6)] for _ in range(14)]
                        g += [[(bi.EV_KEY, bi.BTN_LEFT, 0)]]
                        oa.ssh(r, bi._mouse_sh(dev, g), 30)
                        time.sleep(1.0)
                        p1 = oa.shot(o, r, "mouse drag after")
                        moved = ou._diff(p0, p1, bi.CONTENT_BOX) if p0 and p1 else None
                        tab = oa.win(r)
                        out["drag"] = (moved, tab)
                        if moved is None or moved < 0.05 or not tab.lower().startswith("settings"):
                            raise Refused(f"{n}: the drag moved the cards {moved}, the window {tab!r}")
                        st.confirm(f"{moved:.1%}")
                    bi._settings_close(r)
                    with o.step(f"{n}: held left on DFL's Step: a long press (on a knob: encoder_bind changed)") as st:
                        oc.classic(r)
                        with oa.cfg_kept(r, {"encoder_bind": oa.cfg(r, "encoder_bind")}):
                            _ctap(r, "DFL", gap=0.8)
                            k = oa.fkey_of(r, r"^Step")
                            if not k:
                                raise Refused(f"{n}: no Step on DFL's page ({_fk(r)})")
                            b0 = oa.cfg(r, "encoder_bind")
                            g = _to_fkey_groups(int(k[1]))
                            oa.ssh(r, bi._mouse_sh(dev, g), 30)
                            t0 = time.time()
                            oa.ssh(r, bi._inject_sh(dev, [[(bi.EV_KEY, bi.BTN_LEFT, 1)], [(bi.EV_KEY, bi.BTN_LEFT, 0)]],
                                                    gap_us=1500000), 30)
                            time.sleep(1.0)
                            b1 = oa.cfg(r, "encoder_bind")
                            said = _msg_any(r, t0, r"encoder")
                        out["long"] = {"bind": (b0[STEP_I:STEP_I + 1], b1[STEP_I:STEP_I + 1]), "said": said}
                        if b0 == b1 or not said:
                            raise Refused(f"{n}: held on {k} (Step): encoder_bind {out['long']} (a long press: 'Added to "
                                          f"VOL encoder' or the like, the bind changed)")
                        st.confirm(str(out["long"]))
                    with o.step(f"{n}: a mouse-type paddle with Mouse on stays the paddle") as st:
                        line = wc._paddle_plug(o, r, f"PLUG THE MOUSE-TYPE PADDLE INTO {n.upper()}'S USB",
                                               r"Paddle on mouse buttons: /dev/")
                        with oa.trainer_on(o, n, f"mouse paddle {n}", {"key_speed": 18, "key_mode": 1}) as (r, watch):
                            w0 = oa.win(r)
                            got = wc._own_text(o, r, f"{n.upper()}: KEY 'TEST' ON THE MOUSE-TYPE PADDLE", r"TEST")
                            out["paddle"] = {"line": line[-60:], "text": got[-40:], "win": (w0, oa.win(r))}
                            if oa.win(r) != w0:
                                raise Refused(f"{n}: the paddle's presses acted as clicks ({w0!r} -> {oa.win(r)!r})")
                        wc._owner_done(o, r, f"UNPLUG THE PADDLE FROM {n.upper()}")
                        st.confirm(str(out["paddle"]))
        return True, f"the mouse on {list(mice)}: {says}; the arrow, middle, drag, long press, the paddle kept", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                bi._settings_close(r)
            except CATCH:
                pass
        oa.home_both(o)


# ==== tx-cw-line-band-plan: the CW line keys in a CW segment of the plan in use ====

def _line_try(o, s, l, dev, f, keys_wanted, text, label):
    """s's CW line: text typed and Enter on f in CW (both there): l decodes it when keys_wanted, else nothing keyed (and
    the line cleared after); what l decoded"""
    wc = _wc()
    S, L = o.r[s], o.r[l]
    oc.ensure_alike(o, f, CW, agc=oc.cw_agc(s))
    oc.classic(S)
    with oc.session(o, label, [s], f) as watch, wc._at_radio(o, S):
        oc.role(o, s)
        L.cw = ""
        t0 = time.time()
        wc._kbd(S, dev, wc.k_type(text) + wc.k_key("ENTER"))
        if keys_wanted:
            S.wait("on the air at Enter", lambda: S.tx or watch.why, 6)
            oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
            return wc._heard(L)[0]
        time.sleep(3.0)
        if oc.tx_spans(S, t0) or S.tx:
            raise Refused(f"{s} KEYED its CW line on {f / 1e6:.3f} CW, outside the plan's CW segment")
        wc._kbd(S, dev, wc.k_key("ESC"))
        return ""


def t_cw_line_plan(o, s, l):
    """The main screen's CW line by the band plan in use (s's keyboard, needs "bt"; 0.1 W): the second wave's
    kbd-cw-line first (14.050 and 7.025 keyed, 14.200 and 7.100 not, in the plan as found); then the plan set on s
    (Settings > Display's band_region, put back; params.db copied first): Region 3: 7.025 keys, 7.035 and 3.540 do not
    (its CW ends at 7.030 and 3.535); US General: 7.010 does not (NOT YOUR CLASS: Extra's), 7.030 keys"""
    H.owner_gate("bt", f"the main screen's CW line on {s} typed on from a keyboard")
    wc = _wc()
    S = o.r[s]
    res = {}
    try:
        ok, says, data = wc.t_kbd_cw_line(o, s, l)
        res["kbd_cw_line"] = data
        if not ok:
            return False, f"kbd-cw-line's part: {says}", res
        dev, kname = wc._kbd_dev(S)
        _backup_db(S, "band-region")
        with oa.cfg_kept(S, {"kbd_shortcuts": 1, "cw_live": 0, "key_speed": 20}):
            for plan, name, tries in ((3, "Region 3", ((7025000, True), (7035000, False), (3540000, False))),
                                      (6, "US General", ((7010000, False), (7030000, True)))):
                with o.step(f"{s} in {name}: {[(f / 1e6, k) for f, k in tries]}") as st:
                    with oa.cfg_kept(S, {"band_region": plan}):
                        time.sleep(1.5)
                        got = {}
                        for f, keys in tries:
                            got[f] = _line_try(o, s, l, dev, f, keys, "tst" if keys else "zzz",
                                               f"txcore3-cw-line {name} {f}")
                            if keys and "TST" not in got[f].replace(" ", ""):
                                raise Refused(f"{name}: on {f / 1e6:.3f} {l} decoded {got[f]!r}, not TST")
                    res[name] = got
                    st.confirm(str(got))
        return True, f"{s}'s CW line keyed only in the plan's CW segments: {says}; Region 3 {res['Region 3']}, US " \
                     f"General {res['US General']}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== tx-x6200-band-table-cw-trainer: the X6200's base table open for its trainer outside the bands ====

def t_trainer_table(o):
    """The X6200's CW Trainer outside the bands: the second wave's tx-trainer-table first (on 9.500 no 'shut' line in
    the base's log, on 100.000 a 'shut' line and Start refused 'No TX'); then the sidetone itself on 9.500 MHz, keyed
    by the owner's paddle (the bench keys nothing outside the amateur bands, not even at 0 W: the owner's own word,
    owner_ok_trainer_oob, and hands): the trainer open (train, 0 W), both radios on 9.500 CW, the owner keys TEST: the
    X6200's own decoder prints it (its sidetone through the open table), its TX meter 0.05 W at most, the X6100 on
    9.500 hears nothing"""
    _owner_file("trainer_oob", "the X6200's CW Trainer sidetone keyed at 0 W on 9.500 MHz (outside the bands) by the "
                               "owner's paddle")
    H.owner_gate("hands", "the owner's paddle on the X6200 with its CW Trainer open on 9.500 MHz")
    wc = _wc()
    n, a = H.B, H.A
    res = {}
    try:
        ok, says, data = wc.t_tx_trainer_table(o)
        res["table"] = data
        if not ok:
            return False, f"tx-trainer-table's part: {says}", res
        L = o.r[a]
        with oa.trainer_on(o, n, f"txcore3-trainer-table {n}", {"key_speed": 18, "key_train": 1}) as (r, watch):
            with o.step(f"{n} and {a} on 9.500 CW, the trainer open: the owner keys TEST: decoded, 0 W, unheard") as st:
                o.both({"freq": 9500000, "mode": CW})
                if oa.win(r) != "CW Trainer":
                    raise Refused(f"{n}: the trainer closed on 9.500 ({oa.win(r)!r})")
                q = _quiet(L, 9500000)
                t0 = time.time()
                got = wc._own_text(o, r, f"{n.upper()} ON 9.500 (THE TRAINER, 0 W): KEY 'TEST' ON THE PADDLE", r"TEST",
                                   180)
                w = [x[1] for x in oc.t_frames(r, t0)]
                lv = _lvl(L, 9500000, t0, time.time())
                res["9.5"] = {"text": got[-40:], "w_max": max(w) if w else None, "keyed": len(oc.tx_spans(r, t0)),
                              "heard": None if q is None or lv is None else round(lv - q, 1)}
                o.both({"freq": F_CW, "mode": CW})
                if w and max(w) > TRAIN_W:
                    raise Refused(f"{n} put {max(w)} W out on 9.500")
                if res["9.5"]["heard"] is not None and res["9.5"]["heard"] > QUIET_DB:
                    raise Refused(f"{a} heard {n} {res['9.5']['heard']} dB up on 9.500")
                st.confirm(str(res["9.5"]))
        return True, f"the X6200's table open for its trainer on 9.500 (its sidetone decoded {res['9.5']['text']!r}, 0 " \
                     f"W), shut on 100.000: {says}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== tx-no-base-data-refusal: no TX before the base's data ====

def _burst_all(r, tok, hold):
    """Right as r's GUI comes back, at the first moment its remote takes a connection: auth, control take, panel 1 (its
    message box comes), a PTT, a TUNE and 'cwsend E' at once, rigctl's T 1 and TCI's trx:0,true (a client on the radio)
    beside them: (the remote's err and msg lines, rigctl's answers, TCI's frames)"""
    from remote_ws import Remote
    ip = oa._addr(r.host)
    end = time.time() + 30
    while time.time() < end:
        try:
            socket.create_connection((ip, 50002), 0.3).close()
            time.sleep(0.1)
        except OSError:
            break
    c, end = None, time.time() + 90
    while c is None and time.time() < end:
        try:
            c = Remote(ip, 50002, timeout=2)
        except (OSError, ConnectionError):
            time.sleep(0.05)
    if c is None:
        raise Refused(f"{r.name}: its remote did not come back in 90 s")
    rig, tci = [], []

    def rigctl():
        for _ in range(40):
            try:
                s = socket.create_connection((ip, 4532), 1.0)
            except OSError:
                time.sleep(0.05)
                continue
            try:
                s.sendall(b"T 1\n")
                s.settimeout(2.0)
                rig.append(s.recv(200).decode(errors="replace").strip())
                s.sendall(b"T 0\n")
                s.recv(200)
            except OSError as e:
                rig.append(f"? {e}")
            finally:
                s.close()
            return

    def tci_try():
        try:
            tci.extend(_tci_on(r, ["trx:0,true;", "trx:0,false;"], 1.5))
        except CATCH as e:
            tci.append(f"? {e}")
    ths = [threading.Thread(target=f, daemon=True) for f in (rigctl, tci_try)]
    for th in ths:
        th.start()
    texts = []
    try:
        c.send(f"auth {tok}")
        c.send("control take")
        c.send("panel 1")
        c.send(f"key PTT 1 {hold}")
        c.send(f"tune 1 {hold + 1}")
        c.send("cwsend E")
        t0 = time.time()
        while time.time() - t0 < 4.0:
            m = c.recv(timeout=0.3)
            if m and (m.startswith("err") or m.startswith("msg ")):
                texts.append(m)
    finally:
        for cmd in ("key PTT 0", "tune 0", "control release"):
            try:
                c.send(cmd)
            except OSError:
                pass
        c.close()
        for th in ths:
            th.join(15)
    return texts, rig, tci


def t_no_base_data(o):
    """No TX before the base's first data, each radio's GUI restarted in turn (planned) on the Sentry's page A (its
    hold: 0 W whatever keys) in 14.040 CW: at the first moment its remote takes a connection, a PTT, a TUNE and the
    keyer (cwsend), beside rigctl's T 1 and a TCI client's trx:0,true: each refused 'no data from the base' and the
    message box's 'No TX: no data from the base' / 'Baseband: Settings > Info'; tools/base_guard's host test (the rule
    itself: before the first packet and 3 s after the last). LOOK when the base's data came before the first word.
    Not here: the apps', voice messages', Winlink's, the tuner's and the SWR scan's refusals (their windows cannot be
    opened in the seconds before the first packet; the tuner would key the base's own power if the window were missed)
    and the CW Trainer still sounding"""
    res = {}
    toks = json.load(open(os.path.join(bench.STATE, "tokens.json")))
    try:
        with o.step("tools/base_guard's host test") as st:
            res["host"] = _host("base_guard")
            st.confirm(res["host"][-80:])
        oa.page_both(o, "A")
        oc.ensure_alike(o, F_CW, CW, agc=2)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            bench.radio_tx_gate(r, o.c, H.W)
            oc.role(o, n)
            o.st.ev(f"{n}: its GUI restarts (no-base-data, planned)", "radio")
            o.planned[n] = "planned: no TX before the base's data"
            o.changing += 1
            try:
                th = threading.Thread(target=lambda: oa.ssh(r, "/etc/init.d/S95gui stop >/dev/null 2>&1; "
                                                               "/etc/init.d/S95gui start >/dev/null 2>&1", 150),
                                      daemon=True)
                th.start()
                texts, rig, tci = _burst_all(r, toks[n]["tx"], o.hold())
                th.join(150)
                out.update(remote=texts[:12], rigctl=rig, tci=[x for x in tci if x.startswith("trx")][:4])
                time.sleep(4.0)
                oc._reconnect(o, n, "no-base-data")
                r.take_control()
                r.stop()
                bench.ensure(r, {"freq": int(o.r[_other(n)].state.get("freq") or F_CW),
                                 "mode": int(o.r[_other(n)].state.get("mode") or CW)})
            finally:
                o.changing -= 1
                o.planned.pop(n, None)
                o.roles = {H.A: "RX", H.B: "RX"}
            joined = " | ".join(texts)
            out["caught"] = {"ptt": "ptt: no data from the base" in joined,
                             "tune": bool(re.search(r"tune[^|]*no data from the base", joined)),
                             "cw": bool(re.search(r"cwsend[^|]*no data|No TX: no data", joined)),
                             "rig": any(x.startswith("RPRT -") for x in rig),
                             "tci": any(x.startswith("trx:0,false") for x in tci) and
                             not any(x.startswith("trx:0,true") for x in tci),
                             "said": "Baseband: Settings > Info" in joined}
        caught = {n: [k for k, v in res[n]["caught"].items() if v] for n in o.r}
        if not any(caught.values()):
            return None, f"the base's data came before either remote's first word: the window not caught ({res})", res
        return True, f"refused for no data from the base right after the restart: {caught}; base_guard passed", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== cw-beacon-refused, qrss3-refusals: where MSG > CW may not key ====

def t_beacon_refused(o, s, l):
    """MSG > CW's beacon refused: the second wave's cw-beacon-refused (started on 27.185: 'No TX on 27.185', nothing
    keyed; started on 14.040 at 0.1 W and moved to 27.185 in its pause: nothing more sent); tools/beacon's host test (a
    beacon whose key the radio refuses stops at once, never keyed) and tools/base_guard's (no data: the key refused).
    Not here: a beacon started while the base sends no data (MSG > CW cannot be opened before a start's first packet)"""
    wc = _wc()
    res = {}
    try:
        with o.step("tools/beacon's and tools/base_guard's host tests") as st:
            res["host"] = {"beacon": _host("beacon")[-80:], "base_guard": _host("base_guard")[-80:]}
            st.confirm(str(res["host"]))
        ok, says, data = wc.t_cw_beacon_refused(o, s, l)
        res["radio"] = data
        return ok, f"{says}; the host tests passed", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_qrss3(o):
    """QRSS3's refusals: the second wave's qrss3-refusals (on 20 m, with LOCK, split, XIT, in USB: its words, nothing
    keyed); then out of the TX ranges, each radio in turn: TX ranges South Korea (80 m 3.500-3.550 there; put back),
    both on 3.560 CW, QRSS3 on, TX: the dial moved onto 80 m's QRSS frequency (3.5699) and refused 'No TX on 3.56..'
    with 'TX ranges: Settings > TX Cal', nothing keyed (the Watch on both); tools/base_guard's host test for the rule of
    no data. Not here: QRSS3 pressed while the base sends no data"""
    wc = _wc()
    res = {}
    try:
        ok, says, data = wc.t_qrss3_refusals(o)
        res["refusals"] = data
        if not ok:
            return False, f"qrss3-refusals' part: {says}", res
        H.test_calls(o)
        for n, r in _both(o):
            mid, idx, _ = oc._cw_msg_add(r, "E")
            try:
                oc.ensure_alike(o, 3560000, CW, agc=2)
                with oa.cfg_kept(r, {"tx_ranges": 1}), oc.session(o, f"txcore3-qrss3 {n}", [n], 3560000) as watch:
                    oc.role(o, n)
                    with o.step(f"{n}: South Korea's TX ranges, QRSS3 TX on 80 m: refused for the ranges") as st:
                        m = oc.MsgCw(r, idx)
                        # apart till MSG > CW is closed and n's dial is back on 3.560: the guard caught the seconds
                        # between the span's end and the realignment after the close (12-05)
                        with bench.apart({"freq": bench.STEPPED}, f"qrss3: {n}'s dial moved onto 80 m's QRSS "
                                                                   f"frequency alone"):
                            try:
                                m.set_qrss(True)
                                o.changing += 1
                                try:
                                    t0 = time.time()
                                    m.tx()
                                    said = oa.wait_msg(r, t0, r"No TX on 3\.5", 5)
                                    why = _msg_after(r, t0, r"TX ranges", 3)
                                    time.sleep(2.0)
                                    keyed = len(oc.tx_spans(r, t0))
                                    moved = _st(r, "freq")
                                finally:
                                    o.changing -= 1
                            finally:
                                m.close()
                                o.changing += 1
                                try:
                                    bench.ensure(r, {"freq": 3560000, "mode": CW})
                                finally:
                                    o.changing -= 1
                        res[n] = {"said": said, "why": why, "keyed": keyed, "dial": moved}
                        oc.ensure_alike(o, 3560000, CW, agc=2)
                        if keyed or watch.why:
                            raise Refused(f"{n}: QRSS3 outside the TX ranges KEYED ({keyed})")
                        if not why:
                            raise Refused(f"{n}: QRSS3 refused ({said!r}) without naming the TX ranges")
                        st.confirm(f"{said!r}, {why!r}, the dial {moved}")
            finally:
                oc._cw_msg_del(r, mid)
        with o.step("tools/base_guard's host test") as st:
            res["host"] = _host("base_guard")
            st.confirm(res["host"][-80:])
        return True, f"QRSS3 refused with its words: {says}; outside the TX ranges on both " \
                     f"{ {n: res[n]['why'] for n in o.r} }", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== settings-txcal-swr-protection, ext-tune-swr-protection-window: a mismatched load ====

def _ptt_into(o, r, hold_s):
    """r's PTT held up to hold_s (the remote's lease), let go then: (stopped by itself, its word, its 't' SWRs)"""
    t0 = time.time()
    hold = o.hold()
    r.send(f"key PTT 1 {hold}")
    said = None
    try:
        r.wait("on the air", lambda: r.tx, 3)
        end = time.time() + hold_s
        while time.time() < end and r.tx:
            time.sleep(0.05)
        stopped = not r.tx
        said = _msg_any(r, t0, r"TX stopped: SWR")
    finally:
        r.send("key PTT 0")
    r.wait("off the air", lambda: not r.tx, 2)
    return stopped, said, [round(x[2], 1) for x in oc.t_frames(r, t0)][:8]


def t_swr_protect(o, n):
    """SWR protection into a mismatched load on n's jack (the owner's, in place of the cable; put back after), 14.040
    CW at 0.1 W, the Watch on n (it stops any over at SWR 2 after 1 s: the test lets go at 0.7 s itself): 2.0 (the
    default when unset): stopped within a second, 'TX stopped: SWR x.x', the next PTT keys again (nothing locked);
    Off: on at 0.7 s, nothing said; 1.5: stopped; 5.0: stopped only when the load's SWR is over 5; TUNE (0.1 W) goes on
    into it with its SWR high (it stands aside); the X6100's meter where its base cuts the power. tools/tune's host
    test: the window (twice the TUNE power + 0.2 W, the time limit + 1 s), every other reading kept. swr_protect as
    found. Not here: Winlink's 5-minute wait (its host test is Linux-only) and the ATU's own tune into the load"""
    H.owner_gate("hands", f"a mismatched load on {n}'s antenna jack in place of the cable")
    wc = _wc()
    r = o.r[n]
    res = {}
    swapped = False
    try:
        with o.step("tools/tune's host test: the SWR protection's window during TUNE") as st:
            res["host"] = _host("tune")
            st.confirm(res["host"][-80:])
        res["default"] = (_prow(r, "swr_protect"), str(oa.cfg(r, "swr_protect")))
        oc.ensure_alike(o, F_CW, CW, agc=2)
        oc.classic(r)
        with o.step(f"{n}: the owner puts a mismatched load on its jack") as st:
            wc._owner_done(o, r, f"PUT A MISMATCHED LOAD (OPEN OR 3:1) ON {n.upper()}'S ANTENNA JACK")
            swapped = True
            st.confirm("done")
        with oa.cfg_kept(r, {"swr_protect": 20, "tune_pwr": H.W}):
            bench.radio_tx_gate(r, o.c, H.W)
            oc.role(o, n)
            watch = bench.Watch([r], o.c, w=H.W, label=f"txcore3-swr-protect {n}")
            try:
                bench.tx_log({"who": n, "f": F_CW, "w": H.W, "what": "orch: txcore3-swr-protect (a mismatched load)"})
                for name, val in (("2.0", 20), ("2.0 again", 20), ("Off", 10), ("1.5", 15), ("5.0", 50)):
                    with o.step(f"{n}: SWR protection {name}: a PTT into the load") as st:
                        bench.cfg_set(r, "swr_protect", val)
                        stopped, said, swrs = _ptt_into(o, r, 0.7)
                        res[name] = {"stopped": stopped, "said": said, "swr": swrs}
                        st.confirm(str(res[name]))
                        time.sleep(1.5)
                with o.step(f"{n}: TUNE 0.1 W into the load: on with its SWR high") as st:
                    bench.cfg_set(r, "swr_protect", 20)
                    t1 = time.time()
                    r.send(f"tune 1 {o.hold()}")
                    try:
                        r.wait("TUNE on the air", lambda: r.tx, 3)
                        time.sleep(0.8)
                        on = bool(r.state.get("tune")) and r.tx
                    finally:
                        r.send("tune 0")
                    fr = oc.t_frames(r, t1)
                    res["tune"] = {"on_at_0_8_s": on, "swr": [round(x[2], 1) for x in fr][:8],
                                   "w": [round(x[1], 2) for x in fr][:8]}
                    st.confirm(str(res["tune"]))
            finally:
                watch.close()
                r.stop()
                o.roles = {H.A: "RX", H.B: "RX"}
        load_swr = max([x for k in ("2.0", "2.0 again", "1.5") for x in res[k]["swr"]] or [0])
        bad = []
        for k in ("2.0", "2.0 again", "1.5"):
            if not res[k]["stopped"] or not res[k]["said"]:
                bad.append(f"{k}: {res[k]}")
        if res["Off"]["stopped"] or res["Off"]["said"]:
            bad.append(f"Off stopped it: {res['Off']}")
        if (load_swr > 5.2 and not res["5.0"]["stopped"]) or (load_swr < 4.5 and res["5.0"]["stopped"]):
            bad.append(f"5.0 with the load at SWR {load_swr}: {res['5.0']}")
        if not res["tune"]["on_at_0_8_s"] or not any(x > 2.0 for x in res["tune"]["swr"]):
            bad.append(f"TUNE: {res['tune']}")
        if bad:
            return False, f"{n}: " + "; ".join(bad), res
        return True, f"{n}'s SWR protection into the load (SWR {load_swr}): 2.0 and 1.5 stopped ({res['2.0']['said']!r}), " \
                     f"nothing locked, Off and 5.0 as they should, TUNE stood aside; tools/tune passed", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if swapped:
            try:
                wc._owner_done(o, r, f"PUT THE CABLE BACK ON {n.upper()}'S ANTENNA JACK")
            except Refused as e:
                o.st.ev(f"{n}: the owner's cable back not seen: {e}", "bad")
        oa.home_both(o)


# ==== settings-txcal-x6200-att-supply-battery: the X6200's two ATT figures ====

def t_smeter_att(o):
    """The X6200's attenuator figures on supply and on battery: tools/smeter_att's host test (the defaults from the
    table in docs/MANUAL.md, an older single value taken as the supply figure, the figure switched after 5 s steady);
    20 m's figures in params.db (smeter_att, smeter_att_bat, or the table's defaults); then the second wave's
    smeter-att-supply (the owner pulls the supply and puts it back, the 'm' reading with ATT on recorded), judged: a
    step at the pull and one back at the plug, each about the two figures' difference"""
    wc = _wc()
    x = o.r[H.B]
    res = {}
    try:
        H.owner_gate("hands", "the X6200's DC supply pulled and put back")
        with o.step("tools/smeter_att's host test") as st:
            res["host"] = _host("smeter_att")
            st.confirm(res["host"][-80:])
        with o.step("x6200: 20 m's two figures") as st:
            bid = _sql(x, "select id from bands where id < 100 and start_freq <= 14200000 and stop_freq > 14200000")
            rows = {k: _band_row(x, int(bid), k) if bid.isdigit() else None for k in ("smeter_att", "smeter_att_bat")}
            res["rows"] = rows
            st.confirm(str(rows))
        ok, says, data = wc.t_smeter_att_supply(o)
        res["trace"] = data
        if ok is False:
            return False, f"smeter-att-supply's part: {says}", res
        fig = data.get("figures", {})
        sup, bat = _num(fig.get("supply")), _num(fig.get("battery"))
        steps = data.get("steps", [])
        res["figures"] = (sup, bat)
        if sup is None or bat is None:
            return None, f"the figures unread ({fig}): the steps {steps} (look)", res
        diff = abs(bat - sup)
        if diff < 5:
            return None, f"the figures {sup} and {bat} are within 5 dB: no step to judge, the steps {steps} (look)", res
        near = [s for s in steps if abs(abs(s[1]) - diff) <= 4]
        downs = [s for s in near if s[1] < 0]
        ups = [s for s in near if s[1] > 0]
        if not downs or not ups:
            return False, f"the X6200's figures {sup}/{bat} dB: the steps {steps}: one down at the pull and one up at " \
                          f"the plug, each about {diff:.0f} dB, wanted", res
        return True, f"the X6200's meter took the battery figure at the pull ({downs[0]}) and the supply's at the " \
                     f"plug ({ups[-1]}); figures {sup}/{bat}; the host test passed", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== tx-sdr-transmitter-table: the SDR transmitters' own table ====

SDR_DRIVE = r'''
import socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
for i in range(50):
    try:
        s.connect("\0" + sys.argv[1])
        break
    except OSError:
        time.sleep(0.2)
s.settimeout(0.2)
def read(secs):
    out, end = [], time.time() + secs
    while time.time() < end:
        try:
            m = s.recv(70000)
        except socket.timeout:
            continue
        if m.startswith(b"RTX"):
            out.append(m.decode(errors="replace"))
    return out
read(1.0)
for hz in [int(x) for x in sys.argv[2:]]:
    s.send(b"t %d 10 0\n" % hz)
    print(hz, repr(read(3.5)))
'''
SDR_YES = (146520000, 222100000, 433000000, 903000000, 1296000000)     # 2 m, 1.25 m, 70 cm, 33 cm, 23 cm
SDR_NO = (151000000, 50100000, 28400000, 162550000)                    # MURS, 6 m, 10 m (amateur, not the SDR's), WX


def t_sdr_table(o):
    """The SDR transmitters' own table: G WALKIE on a radio with a transmitting SDR on HOST (a HackRF or bladeRF: the
    owner's), the second wave's sdr-tx-gui first (146.520 may send, 151.000 refused, South Korea refused), then on that
    radio TX outside ham bands on (put back, nothing keyed): 151.000 still refused; the own TX list (tx_ranges 2) chosen:
    146.520 refused; then the daemon's own table on both radios (a test daemon whose transmitter is a file: x6x00-rtlspec
    -T, nothing on the air): 2 m, 1.25 m, 70 cm, 33 cm and 23 cm keyed into it, 151.000, 6 m, 10 m and 162.550
    refused"""
    wc = _wc()
    res = {}
    try:
        ok, says, data = wc.t_sdr_tx_gui(o)         # NOT RUN (the owner's word) with no transmitting SDR on HOST
        res["gui"] = data
        if not ok:
            return False, f"sdr-tx-gui's part: {says}", res
        oa.page_both(o, "G")
        for n in [k for k in data if isinstance(data.get(k), dict)]:
            r, out = o.r[n], res.setdefault(n, {})
            try:
                for name, hz, cfgs, want in (("151.000, TX outside ham bands on", 151000000, {"tx_outside_bands": 1},
                                              "NOT AN AMATEUR"),
                                             ("146.520, the own TX list", 146520000, {"tx_ranges": 2}, "TX RANGES")):
                    with o.step(f"{n}: G on {name}: refused") as st:
                        with oa.cfg_kept(r, cfgs):
                            r.send(f"set gsdr {hz}")
                            r.wait(f"G on {hz}", lambda hz=hz: r.state.get("ghz") == hz, 8)
                            time.sleep(1.0)
                            gno = r.state.get("gno") or ""
                            armed = r.state.get("tx") or r.state.get("garm")
                        out[name] = gno
                        if want not in gno.upper() or armed:
                            raise Refused(f"{n}: G on {name} says {gno!r} ({want} wanted), armed {armed}")
                        st.confirm(repr(gno))
            finally:
                r.send("set gsdr 0")
        oa.page_both(o, "A")
        for n, r in _both(o):
            out = res.setdefault(n, {})
            if not oa.ssh(r, "command -v x6x00-rtlspec; true").strip():
                raise Refused(f"{n}: no x6x00-rtlspec on the radio")
            with o.step(f"{n}: the test daemon's TX table into a file: the SDR bands keyed, the others refused") as st:
                pid = oa.ssh(r, "nohup x6x00-rtlspec -F -S bench-sdrtx3 -T /tmp/bench_sdrtx3.iq >/dev/null "
                                "2>/tmp/bench_sdrtx3.log & echo $!").strip()
                try:
                    said = bench.ssh(r.host, "python3 - bench-sdrtx3 " + " ".join(str(x) for x in SDR_YES + SDR_NO),
                                     timeout=90, input=SDR_DRIVE)
                finally:
                    oa.ssh(r, f"kill {pid} 2>/dev/null; sleep 1; kill -9 {pid} 2>/dev/null; "
                              f"rm -f /tmp/bench_sdrtx3.iq /tmp/bench_sdrtx3.log; true")
                got = {}
                for line in said.splitlines():
                    hz, _, rest = line.partition(" ")
                    if hz.isdigit():
                        got[int(hz)] = rest
                out["daemon"] = {str(k): v[:60] for k, v in got.items()}
                bad = [f"{hz / 1e6:.3f}: {got.get(hz)!r}" for hz in SDR_YES if "RTX ON" not in got.get(hz, "")]
                bad += [f"{hz / 1e6:.3f}: {got.get(hz)!r}" for hz in SDR_NO
                        if "RTX NO" not in got.get(hz, "") or "RTX ON" in got.get(hz, "")]
                if bad:
                    raise Refused(f"{n}: the daemon's table: {bad}")
                st.confirm(str({k: v[:24] for k, v in got.items()}))
        return True, f"the SDR transmitters' table: {says}; 151.000 refused with TX outside ham bands on, nothing with " \
                     f"the own list; the daemon's own: the five SDR bands keyed (into a file), the rest refused", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.send("set gsdr 0")
            except OSError:
                pass
        oa.home_both(o)


# ==== tx-simplex-repeaters-ham-only: Zello's and SVXConnect's simplex repeaters ====

LINK_APPS = (("Zello", 202, "zello_to_rf", "zello_to_zello"), ("SVXConnect", 206, "svx_to_rf", "svx_to_svx"))


def _link_rf_to_net(o, s, name, action, to_rf, to_net):
    """name's link on s on 27.185 USB (CB: both radios there, nothing keys: To RF off), its RF to the network on, the
    squelch open (0): with TX outside ham bands off 'Link: amateur bands only, nothing to ...'; on (put back) 'RF>...:
    outside the amateur bands, check your licence'. The Watch on both meanwhile, both RX"""
    S = o.r[s]
    out = {}
    oc.ensure_alike(o, F_CB, USB, agc=2)
    _wc()._app_on(o, s, action, name, F_CB, USB)
    watch = bench.Watch(list(o.r.values()), o.c, w=H.W, label=f"txcore3-net-links {name} RF to the network on CB")
    watch.shots_on_tx = False
    try:
        with oa.cfg_kept(S, {to_rf: 0, to_net: 1, "sql": 0}):
            if str(oa.cfg(S, "tx_outside_bands")) != "0":
                raise Refused(f"{s}: TX outside ham bands is on as found: nothing tried on 27.185")
            t0 = time.time()
            out["off"] = _msg_after(S, t0, r"amateur bands only, nothing to", 12)
            with oa.cfg_kept(S, {"tx_outside_bands": 1}):
                t1 = time.time()
                out["on"] = _msg_after(S, t1, r"outside the amateur bands, check your licence", 12)
            if oc.tx_spans(S, t0) or S.tx:
                raise Refused(f"{s} KEYED on 27.185 with the {name} link")
    finally:
        watch.close()
        S.take_control()
        o.changing += 1
        try:
            bench.close_apps(S)
        finally:
            o.changing -= 1
    if watch.why:
        raise Refused(f"the watch stopped it: {watch.why}")
    return out


def _link_to_rf(o, s, l, name, action, to_rf, label):
    """name's link on s with To RF on and the owner talking on its network from a phone: on 27.185 nothing keys ('Link:
    amateur bands only'); on 28.400 USB (0.1 W, the cable) the network's audio keys s and l hears it"""
    wc = _wc()
    S, L = o.r[s], o.r[l]
    out = {}
    oc.ensure_alike(o, F_CB, USB, agc=2)
    wc._app_on(o, s, action, name, F_CB, USB)
    try:
        with oa.cfg_kept(S, {to_rf: 1}):
            t0 = time.time()
            # nothing may key on 27.185: a Watch on both, both RX (the orc's guard stops a radio keying in an RX role)
            cb_watch = bench.Watch(list(o.r.values()), o.c, w=H.W, label=f"txcore3-net-links {name} on CB")
            cb_watch.shots_on_tx = False
            try:
                with wc._at_radio(o, S):
                    wc._owner_step(o, f"TALK ON THE {name.upper()} CHANNEL NOW (10 S)",
                                   lambda: any("amateur bands only" in m for m in oa.msgs_since(S, t0)) or S.tx,
                                   HANDS_S, poll=0.1)
                time.sleep(5.0)
            finally:
                cb_watch.close()
            if oc.tx_spans(S, t0) or S.tx or cb_watch.why:
                S.stop()
                raise Refused(f"{s} KEYED on 27.185 for {name}'s audio ({cb_watch.why or 'stopped'})")
            out["cb"] = [m for m in oa.msgs_since(S, t0) if "amateur" in m][:1]
            oc.ensure_alike(o, 28400000, USB, agc=2)
            with oc.session(o, label, [s], 28400000) as watch:
                oc.role(o, s)
                t1 = time.time()
                q = _quiet(L, 28400000, half=3000)
                with wc._at_radio(o, S):
                    wc._owner_step(o, f"TALK ON THE {name.upper()} CHANNEL AGAIN (5 S)", lambda: S.tx or bool(watch.why),
                                   HANDS_S, poll=0.1)
                oc.wait_quiet(S, quiet=3.0, limit=60, watch=watch)
                lv = _lvl(L, 28400000, t1, time.time(), half=3000)
                out["10m"] = {"keyed": len(oc.tx_spans(S, t1)), "heard": None if q is None or lv is None else
                              round(lv - q, 1)}
            if not out["10m"]["keyed"] or (out["10m"]["heard"] or 0) < HEARD_DB:
                raise Refused(f"{name}'s audio on 28.400: {out['10m']}")
    finally:
        S.take_control()
        o.changing += 1
        try:
            bench.close_apps(S)
        finally:
            o.changing -= 1
    return out


def t_net_links(o, s, l):
    """Zello's and SVXConnect's simplex repeaters on s (the owner's accounts and voice: internet, hands): the host tests
    tools/zello and tools/svx (the link's rules); for each app: its network's audio with To RF on keys nothing on
    27.185 ('Link: amateur bands only') and keys s on 28.400 USB at 0.1 W, l hearing it; RF to the network on 27.185
    (To RF off: nothing can key) goes nowhere with TX outside ham bands off ('nothing to ...') and, switched on for the
    moment (put back), goes with its warning ('check your licence'). The links' settings as found"""
    H.owner_gate("internet", f"Zello's and SVXConnect's links on {s} with the owner's accounts")
    H.owner_gate("hands", "the owner talking on the Zello channel and the SVX reflector from a phone")
    res = {}
    try:
        with o.step("the links' host tests (tools/zello, tools/svx)") as st:
            res["host"] = {d: _host(d)[-60:] for d in ("zello", "svx")}
            st.confirm(str(res["host"]))
        for name, action, to_rf, to_net in LINK_APPS:
            with o.step(f"{name}: its network's audio keys nothing on 27.185, keys {s} on 28.400") as st:
                res[name] = _link_to_rf(o, s, l, name, action, to_rf, f"txcore3-net-links {name} {s}>{l}")
                st.confirm(str(res[name]))
            with o.step(f"{name}: RF to the network on 27.185: nothing with TX outside ham bands off, with a warning "
                        f"on") as st:
                got = _link_rf_to_net(o, s, name, action, to_rf, to_net)
                res[f"{name} rf"] = got
                if not got.get("off") or not got.get("on"):
                    raise Refused(f"{name} on 27.185: off said {got.get('off')!r}, on said {got.get('on')!r}")
                st.confirm(str(got))
        return True, f"the simplex repeaters on {s} key only in the amateur bands, CB to the network only with TX " \
                     f"outside ham bands on: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== tx-base-hold-outside: the base held for what it keys itself outside the bands ====

def t_base_hold(o, n):
    """Outside the bands the base is held for what it keys itself (the owner's own risk: owner_ok_cb_hold; hands), n
    on 27.185, the other radio listening there, a Watch on both: the second wave's tx-base-hold first (the hand mic's
    PTT: '0 W on 27.185', 0.0 W, the listener quiet, VOX and KEY Train as they were); then VOX on (put back): the owner
    speaks into the mic: nothing keyed (the base's VOX held off); the owner's paddle in the KEY jack in CW: 0 W, the
    listener quiet; then the owner holds the mic's PTT on 27.185 while the test moves the dial by CAT to 28.400 (0.1 W,
    the cable): the hold goes before the QSY, the PTT goes out at PWR there and the listener (moved with it) hears it"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_cb_hold")):
        raise Refused("needs the owner's word: a radio's hand mic keyed on 27.185 MHz (CB), outside the amateur bands, "
                      "trusting the GUI's 0 W hold (owner_ok_cb_hold not there)")
    H.owner_gate("hands", f"{n}'s hand mic, VOX and KEY jack on 27.185 MHz (the 0 W hold)")
    wc = _wc()
    r, L = o.r[n], o.r[_other(n)]
    res = {}
    try:
        ok, says, data = wc.t_tx_base_hold(o, n)
        res["ptt"] = data
        if not ok:
            return False, f"tx-base-hold's part: {says}", res
        for what, mode, cfgs, ask in (
                ("VOX", USB, {"vox_en": 1}, f"{n.upper()} ON 27.185, VOX ON: SPEAK INTO THE HAND MIC FOR 3 S"),
                ("KEY jack", CW, {"key_mode": 0}, f"{n.upper()} ON 27.185 CW: KEY A FEW DASHES ON THE KEY-JACK "
                                                  f"PADDLE")):
            with o.step(f"{n} on 27.185: {what}: held at 0 W, the listener quiet") as st:
                oc.ensure_alike(o, F_CB, mode, agc=2)
                oc.classic(r)
                with oa.cfg_kept(r, cfgs):
                    quiet = oc.meters(L, time.time() - 3, time.time())
                    oc.role(o, n)
                    watch = bench.Watch([r, L], o.c, listener=L, w=H.W, label=f"txcore3-base-hold {n} {what}")
                    watch.shots_on_tx = False
                    try:
                        t0 = time.time()
                        wc._owner_done(o, r, ask)
                        fr = oc.t_frames(r, t0)
                        m = oc.meters(L, t0, time.time())
                    finally:
                        watch.close()
                        o.roles = {H.A: "RX", H.B: "RX"}
                    res[what] = {"keyed": len(oc.tx_spans(r, t0)), "w_max": max([x[1] for x in fr] or [0]),
                                 "said": [x for x in oa.msgs_since(r, t0) if "0 W" in x][:1],
                                 "l_quiet": max(quiet or [-200]), "l_max": max(m or [-200])}
                if res[what]["w_max"] > TRAIN_W:
                    raise Refused(f"{n}: {what} put {res[what]['w_max']} W out on 27.185")
                if res[what]["l_max"] > max(res[what]["l_quiet"], -125) + 10:
                    raise Refused(f"{_other(n)} heard {res[what]['l_max']} dBm on 27.185 for {what}")
                if what == "VOX" and res[what]["keyed"]:
                    raise Refused(f"{n}: the base's VOX keyed on 27.185 ({res[what]})")
                st.confirm(str(res[what]))
        with o.step(f"{n}: the mic's PTT held on 27.185, CAT moves it to 28.400: the hold goes, sent at 0.1 W, "
                    f"heard") as st:
            oc.ensure_alike(o, F_CB, USB, agc=2)
            oc.classic(r)
            with oc.session(o, f"txcore3-base-hold {n} qsy", [n], 28400000) as watch, wc._at_radio(o, r):
                oc.role(o, n)
                wc._owner_step(o, f"{n.upper()} ON 27.185: PRESS AND HOLD THE HAND MIC PTT (THE TEST MOVES THE DIAL)",
                               lambda: r.tx or bool(watch.why), HANDS_S, poll=0.1)
                with bench.apart({"freq": bench.STEPPED}, f"base-hold: {n} moved by CAT under its held PTT, the "
                                                          f"listener after it"):
                    t1 = time.time()
                    q = _quiet(L, 28400000, half=3000)
                    _pt()._rig(r, ["F 28400000"])
                    bench.ensure(L, {"freq": 28400000})
                    time.sleep(2.0)
                    lv = _lvl(L, 28400000, t1 + 0.8, time.time(), half=3000)
                    w = [x[1] for x in oc.t_frames(r, t1 + 0.8)]
                wc._banner(o, f"LET GO OF {n.upper()}'S PTT NOW")
                r.wait("the PTT let go", lambda: not r.tx, 20)
                wc._banner_back(o)
            res["qsy"] = {"dial": _st(r, "freq"), "w": _med(w), "heard": None if q is None or lv is None else
                          round(lv - q, 1)}
            if res["qsy"]["dial"] != 28400000 or (res["qsy"]["heard"] or 0) < HEARD_DB:
                raise Refused(f"{n}: after the QSY under the held PTT: {res['qsy']}")
            st.confirm(str(res["qsy"]))
        return True, f"{n}'s base held outside the bands for its PTT, VOX and KEY jack ({says}); the hold gone with " \
                     f"the QSY: {res['qsy']}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== digi-tx-level-x6200-power: the X6200's apps' level by the power ====

def t_digi_level(o):
    """The X6200's FT8 app at 0.5 W (the session's first over a 0.1 W path proof), six CQs in a row, the X6100
    listening on 14.074: each over's power ('t' W over its second half) comes to 0.5 W and stays (the last three within
    0.35-0.65 W); the learned level (params.db's ft8_output_gain_offset_v4 on the X6200, read after each over) never
    creeps up from one over to the next by more than 1 dB and stays under 0 dB (no clipping); tools/txlevel's host test
    (the level for the power, the waits, the steps that bring no power going back, the once-only restart from 0 dB).
    PWR as found"""
    import suite_air_b as ab
    s, l = H.B, H.A
    S, L = o.r[s], o.r[l]
    w = 0.5
    res = {"overs": []}
    steps = None
    try:
        with o.step("tools/txlevel's host test") as st:
            res["host"] = _host("txlevel")
            st.confirm(res["host"][-80:])
        p, total = bench.chain_gate(o.c, "radios")
        with o.step(f"both on 14.074 USB-D, {s}'s FT8 app open, Auto off; the path proof at 0.1 W") as st:
            H.test_calls(o)
            want, checks = bench.rx_profile(ab.FT_DIAL["FT8"], USB_D, pre=0, att=0, rfg=100, agc=3, sql=0,
                                            filt=(100, 3000))
            o.both(dict(want, pwr=H.W, atu=0, xit=0, rit=0, split=0), checks)
            o.roles = {s: "TX", l: "RX"}        # the proof's tone is s's over: without the role the orc's guard
            try:                                # stopped both as an X6200 'on the air as RX' (12-05)
                pp = bench.path_proof(o.c, total, S, L, ab.FT_DIAL["FT8"], label="txcore3-digi-level path proof")
            finally:
                o.roles = {H.A: "RX", H.B: "RX"}
            o.both({"pwr": w})
            o.changing += 1
            try:
                steps = ab.ft8_open(S, "FT8")
            finally:
                o.changing -= 1
            ab.ft8_set(S, "auto", False)
            bench.pair_align(L, S)
            st.confirm(f"proof {pp.get('rise_db')} dB; {S.state.get('app')} on {S.state.get('freq')}")
        bench.radio_tx_gate(S, o.c, w)
        bench.listener_gate(L)
        for k in range(6):
            with o.step(f"{s}'s CQ {k + 1} of 6 at 0.5 W: its power, the level learned") as st:
                o.roles = {s: "TX", l: "RX"}
                watch = bench.Watch([S, L], o.c, expect_dbm=10 * math.log10(w * 1000) - total,
                                    listener=L, w=w, label=f"txcore3-digi-level CQ {k + 1}")
                try:
                    bench.tx_log({"who": s, "f": ab.FT_DIAL["FT8"], "w": S.pwr(), "what": "orch: txcore3-digi-level"})
                    S.send("ft8 cq")
                    S.wait("its CQ on the air", lambda: S.tx or watch.why, 40)
                    t0 = time.time()
                    S.wait("its CQ over", lambda: not S.tx or watch.why, bench.MAX_KEY_S + 2)
                    t1 = time.time()
                    S.send("ft8 stop")
                finally:
                    watch.close()
                    o.roles = {H.A: "RX", H.B: "RX"}
                if watch.why:
                    raise Refused(f"the watch stopped CQ {k + 1}: {watch.why}")
                fr = [x[1] for x in oc.t_frames(S, t0 + (t1 - t0) / 2, t1)]
                time.sleep(bench.DB_SETTLE_S)
                # the X6200's own row since 657ef10f (params.c: every X6200 learns once more, against the power):
                # the X6100's name has no row there and read None on each CQ (12-05)
                lvl = _num(_prow(S, "ft8_output_gain_offset_v4" if s == "x6200" else "ft8_output_gain_offset"))
                row = {"w": _med(fr), "w_max": max(fr) if fr else None, "level_db": lvl}
                res["overs"].append(row)
                st.confirm(str(row))
        ws_ = [x["w"] for x in res["overs"]]
        lv = [x["level_db"] for x in res["overs"]]
        bad = []
        if any(v is None or not 0.35 <= v <= 0.65 for v in ws_[-3:]):
            bad.append(f"the power over the last three CQs {ws_[-3:]} (0.5 W wanted)")
        if None in lv:
            bad.append(f"the learned level unread {lv}")
        else:
            if any(b_ - a_ > 1.0 for a_, b_ in zip(lv, lv[1:])):
                bad.append(f"the level crept up between CQs {lv}")
            if max(lv) > 0.0:
                bad.append(f"the level over 0 dB {lv}")
        says = f"the X6200's FT8 at 0.5 W: powers {ws_}, learned levels {lv} dB; tools/txlevel passed"
        return (False, says + ": " + "; ".join(bad), res) if bad else (True, says, res)
    except Refused as e:
        return False, str(e), res
    finally:
        if steps is not None:
            o.changing += 1
            try:
                with bench.transition():
                    ab.ft8_close(S, steps)
                    bench.close_apps(S)
                    bench.sync_pair([L, S], {"freq": int(L.state.get("freq") or ab.FT_DIAL["FT8"]),
                                             "mode": int(L.state.get("mode", USB_D))})
            except Refused as e:
                o.st.ev(f"{s}'s FT8 app not closed as found: {e}", "bad")
            finally:
                o.changing -= 1
        try:
            o.both({"pwr": H.W})
        except CATCH:
            pass
        oa.home_both(o)


# ==== digi-tx-monitor-muted: no TX monitor of the digital tones on a muted speaker ====

def _bt_sink(r):
    out = oa.ssh(r, "PULSE_SERVER=/var/run/pulse/native pactl list short sinks 2>/dev/null | grep -c bluez; true").strip()
    return out.isdigit() and int(out) > 0


def t_digi_moni_muted(o, s, l):
    """The TX monitor muted for the digital tones (the owner's ear; LOOK), s's FT8 CQs at 0.1 W (Moni 10): the second
    wave's digi-moni-muted (VOL 0 silent, VOL 4 heard, the state's spk/moni/muted said); then at VOL 4 with the Mute
    action (a page key's long press set to Mute, put back): muted 1, silent; a TCI client transmitting a tone (tcim
    1): silent; and with the owner's Bluetooth headphones connected (needs "bt"), Mute speaker on: the state's vol and
    moni 0 over the FT8 CQ, the speaker silent. Each over's state readings said; the owner's ear judges"""
    H.owner_gate("hands", f"the owner listening at {s}'s speaker during its overs")
    H.owner_gate("bt", f"Bluetooth headphones connected to {s} with Mute speaker on")
    wc = _wc()
    S = o.r[s]
    res = {}
    try:
        if not _bt_sink(S):
            raise Refused(f"needs the owner's word: Bluetooth headphones connected to {s} (no bluez sink)")
        ok, says, data = wc.t_digi_moni_muted(o, s, l)
        res["vol"] = data
        if ok is False:
            return False, f"digi-moni-muted's part: {says}", res

        def sampled(fn, label):
            seen, stop = [], threading.Event()

            def sample():
                while not stop.is_set():
                    if S.tx:
                        seen.append((S.state.get("vol"), S.state.get("moni"), S.state.get("muted"),
                                     S.state.get("tcim")))
                    time.sleep(0.2)
            th = threading.Thread(target=sample, daemon=True)
            th.start()
            try:
                out = fn()
            finally:
                stop.set()
                th.join(2)
            return out, sorted(set(seen))[:6]
        with oa.cfg_kept(S, {"moni": 10}):
            keys = _keys(S)
            mute = _action(keys, r"^Mute$")
            with o.step(f"{s} at VOL 4, the Mute action (GEN held): an FT8 CQ, muted, silent") as st:
                if mute is None:
                    raise Refused(f"{s}: no Mute among Settings > Keys' actions")
                with _keys_kept(S, "long_gen"):
                    _key_set(S, "long_gen", mute)
                    oc.classic(S)
                    bench.ensure(S, {"vol": 4})
                    _press_hold(S, "GEN", 1.5)
                    if not _until(lambda: _st(S, "muted") == 1, 3):
                        raise Refused(f"{s}: GEN held (Mute) left muted {S.state.get('muted')}")
                    wc._banner(o, f"LISTEN AT {s.upper()}'S SPEAKER: ITS FT8 TONES MUST BE SILENT (MUTED)")
                    try:
                        (ok1, says1, _), seen = sampled(lambda: H.ft8_cq(o, s, l, f"txcore3 moni muted {s}"), "mute")
                    finally:
                        wc._banner_back(o)
                    oc.classic(S)
                    _press_hold(S, "GEN", 1.5)
                    _until(lambda: _st(S, "muted") == 0, 3)
                res["mute"] = {"over": says1[:80], "vol_moni_muted_tcim": seen}
                if not ok1:
                    raise Refused(f"the muted FT8 over: {says1}")
                st.confirm(str(res["mute"]))
            with o.step(f"{s} at VOL 4: a TCI client transmitting a tone: tcim, silent") as st:
                bench.ensure(S, {"vol": 4})
                oc.ensure_alike(o, F_USB, USB_D, agc=2)

                def tci_over():
                    def body(watch):
                        bench.tci_send(S, [[1000, 4.0]], watch=watch)
                    wc._banner(o, f"LISTEN AT {s.upper()}'S SPEAKER: THE TCI TONE MUST BE SILENT")
                    try:
                        H.over(o, s, l, F_USB, USB_D, f"txcore3 moni tci {s}", body)
                    finally:
                        wc._banner_back(o)
                    return True
                _, seen = sampled(tci_over, "tci")
                res["tci"] = seen
                if not any(x[3] == 1 for x in seen):
                    raise Refused(f"{s}: a TCI client transmitting: tcim never 1 ({seen})")
                st.confirm(str(seen))
            with o.step(f"{s}: the BT headphones connected, Mute speaker on: an FT8 CQ, vol and moni 0, silent") as st:
                oa.ssh(S, "/usr/sbin/btaudio-ctl mute on >/dev/null 2>&1; true")
                try:
                    wc._banner(o, f"LISTEN AT {s.upper()}'S SPEAKER: THE FT8 TONES MUST BE SILENT (HEADPHONES)")
                    try:
                        (ok3, says3, _), seen = sampled(lambda: H.ft8_cq(o, s, l, f"txcore3 moni bt {s}"), "bt")
                    finally:
                        wc._banner_back(o)
                finally:
                    oa.ssh(S, "/usr/sbin/btaudio-ctl mute off >/dev/null 2>&1; true")
                res["bt"] = {"over": says3[:80], "vol_moni_muted_tcim": seen}
                if not ok3 or any(int(x[1] or 0) for x in seen):
                    raise Refused(f"{s}: with the headphones' Mute speaker: {res['bt']}")
                st.confirm(str(res["bt"]))
        return None, f"{s}'s TX monitor over the FT8/TCI overs (look: the owner's ear): VOL 0/4 {says}; the Mute " \
                     f"action {res['mute']['vol_moni_muted_tcim']}, TCI {res['tci']}, BT headphones " \
                     f"{res['bt']['vol_moni_muted_tcim']}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            if _st(S, "muted") == 1 and _st(S, "tcim") != 1:
                mute = _action(_keys(S), r"^Mute$")
                with _keys_kept(S, "long_gen"):
                    _key_set(S, "long_gen", mute)
                    oc.classic(S)
                    _press_hold(S, "GEN", 1.5)
            bench.ensure(S, {"vol": 0})
        except CATCH as e:
            o.st.ev(f"{s}: its speaker not unmuted: {e}", "bad")
        oa.home_both(o)


# ==== cw-keyer-settings: KEY 1:2 and 2:2 ====

KEY_NAMES = ("key_speed", "key_vol", "key_train", "key_tone", "key_mode", "iambic_mode", "qsk_time", "key_ratio")
KEY_VOL_MAX = {"x6100": 32, "x6200": 63}


def _key_btn(r, page, pattern):
    """KEY page's button like pattern pressed (a knob's: on the MFK now; a switch's: toggled): its text before"""
    texts = _key_page(r, page)
    k = next((i for i, t in enumerate(texts) if re.search(pattern, t, re.I)), None)
    if k is None:
        raise Refused(f"{r.name}: no {pattern!r} on {page} ({texts})")
    _ctap(r, f"F{k + 1}", gap=0.8)
    return texts[k]


def _mfk(r, n):
    r.take_control()
    r.send(f"knob mfk {n}")
    time.sleep(0.8)



CW_PARIS2_EDGES = 56        # 'PARIS PARIS': 14 elements a word, a key-down and a key-up each
_GUI_LOG = "/tmp/x6100_log.txt"
_KEYER_LINE = "cw_encoder: [0-9]* key edges"


def _keyer_sends(r):
    """How many sends r's CW keyer has reported in the GUI log ('cw_encoder: N key edges, M more than 15 ms late on
    their time', one line at each send's end)"""
    return int(oa.ssh(r, f"grep -c '{_KEYER_LINE}' {_GUI_LOG} || true", 20).strip() or 0)


def _keyer_report(r, n0, wait=3.0):
    """r's keyer reports since n0 sends: (key edges, edges more than 15 ms late), summed; (None, None) for none"""
    end = time.time() + wait
    while True:
        out = oa.ssh(r, f"grep '{_KEYER_LINE}' {_GUI_LOG} | tail -n +{n0 + 1}; true", 20)
        got = re.findall(r"cw_encoder: (\d+) key edges, (\d+) more than", out)
        if got or time.time() >= end:
            break
        time.sleep(0.5)
    if not got:
        return None, None
    return sum(int(a) for a, _ in got), sum(int(b) for _, b in got)


def _lev(a, b):
    """The edit distance between a and b (characters put in, taken out or changed)"""
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def t_cw_keyer(o):
    """KEY 1:2 and 2:2 on each radio in turn (the classic screen, its buttons read by fkeys?, every setting put back):
    TCI's cw_keyer_speed:25 (a client on the radio) told back by TCI, KEY Speed 25 in cfg? and 'Speed: 25 wpm' on KEY
    1:2; the state's kt = KEY Tone, and Tone on the MFK a click: kt follows; Volume on the MFK to its top: 32 on the
    X6100, 63 on the X6200 (the button and cfg?); Train pressed: on, again off; KEY 2:2: Mode on the MFK: Manual, Auto-L,
    Auto-R in turn; Iambic pressed: the other, again back; QSK time and Ratio a click each: changed, the button
    following. Then a CW over each way at the 25 WPM TCI set (0.1 W): the sender's keyer sent the 56 edges of 'PARIS
    PARIS' on time (its GUI log), the other decodes PARIS (from the X6100's factory base, whose edges come late, each
    word one character off at most), the over about its 25 WPM length. The MFK back on Spectrum Zoom"""
    res = {}
    try:
        for n, r in _both(o):
            out = res.setdefault(n, {})
            oa.align(o, F_CW, CW)
            with oa.cfg_kept(r, {k: oa.cfg(r, k) for k in KEY_NAMES}):
                with o.step(f"{n}: TCI cw_keyer_speed:25: told back, KEY Speed 25, KEY 1:2 shows it") as st:
                    s0 = int(oa.cfg(r, "key_speed"))
                    want = 25 if s0 != 25 else 26
                    frames = _tci_on(r, [f"cw_keyer_speed:{want};"], 2.0)
                    told = _tci_speeds(frames)
                    v = oa.wait_cfg(r, f"KEY Speed {want}", lambda x: str(x) == str(want), "key_speed", 5)
                    lbl = _label_of(_key_page(r, "KEY 1:2"), r"^Speed")
                    out["speed"] = {"tci": told[-1] if told else None, "cfg": v, "button": lbl}
                    if want not in told or f"{want} wpm" not in lbl:
                        raise Refused(f"{n}: TCI told {told}, the button {lbl!r} ({want} wanted)")
                    st.confirm(str(out["speed"]))
                with o.step(f"{n}: kt = KEY Tone; Tone a click on the MFK: kt follows") as st:
                    t0 = int(oa.cfg(r, "key_tone"))
                    kt0 = _st(r, "kt")
                    _key_btn(r, "KEY 1:2", r"^Tone")
                    _mfk(r, 1)
                    t1 = int(oa.cfg(r, "key_tone"))
                    kt1 = _until(lambda: _st(r, "kt") == t1, 3)
                    out["tone"] = (t0, kt0, t1, _st(r, "kt"))
                    if kt0 != t0 or t1 == t0 or not kt1:
                        raise Refused(f"{n}: KEY Tone {t0} (kt {kt0}), a click: {t1} (kt {_st(r, 'kt')})")
                    st.confirm(str(out["tone"]))
                with o.step(f"{n}: Volume on the MFK to its top ({KEY_VOL_MAX[n]})") as st:
                    _key_btn(r, "KEY 1:2", r"^Volume")
                    # ten detents at a time until it stops: one turn of 80 lost detents on the way (60 of 63, 12-04;
                    # a knob turned by hand sends them one by one)
                    top, still = int(oa.cfg(r, "key_vol")), 0
                    for _ in range(12):
                        _mfk(r, 10)
                        now = int(oa.cfg(r, "key_vol"))
                        still = still + 1 if now == top else 0
                        top = now
                        if top >= KEY_VOL_MAX[n] or still >= 2:
                            break
                    lbl = _label_of(_fk(r), r"^Volume")
                    out["volume"] = (top, lbl)
                    if top != KEY_VOL_MAX[n] or str(top) not in lbl:
                        raise Refused(f"{n}: Volume's top {top} ({lbl!r}), {KEY_VOL_MAX[n]} wanted")
                    st.confirm(str(out["volume"]))
                with o.step(f"{n}: Train pressed: on, again: off") as st:
                    tr0 = int(oa.cfg(r, "key_train"))
                    _key_btn(r, "KEY 1:2", r"^Train")
                    tr1 = int(oa.cfg(r, "key_train"))
                    _key_btn(r, "KEY 1:2", r"^Train")
                    tr2 = int(oa.cfg(r, "key_train"))
                    out["train"] = (tr0, tr1, tr2)
                    if tr1 == tr0 or tr2 != tr0:
                        raise Refused(f"{n}: Train {tr0} -> {tr1} -> {tr2}")
                    st.confirm(str(out["train"]))
                with o.step(f"{n}: KEY 2:2: Mode Manual, Auto-L, Auto-R; Iambic both ways; QSK time and Ratio") as st:
                    bench.cfg_set(r, "key_mode", 0)
                    _key_btn(r, "KEY 2:2", r"^Mode")
                    modes = [(int(oa.cfg(r, "key_mode")), _label_of(_fk(r), r"^Mode"))]
                    for _ in range(2):
                        _mfk(r, 1)
                        modes.append((int(oa.cfg(r, "key_mode")), _label_of(_fk(r), r"^Mode")))
                    ia0 = int(oa.cfg(r, "iambic_mode"))
                    _key_btn(r, "KEY 2:2", r"^Iambic")
                    ia1 = (int(oa.cfg(r, "iambic_mode")), _label_of(_fk(r), r"^Iambic"))
                    _key_btn(r, "KEY 2:2", r"^Iambic")
                    ia2 = int(oa.cfg(r, "iambic_mode"))
                    q0 = int(oa.cfg(r, "qsk_time"))
                    _key_btn(r, "KEY 2:2", r"^QSK")
                    _mfk(r, 1)
                    q1 = (int(oa.cfg(r, "qsk_time")), _label_of(_fk(r), r"^QSK"))
                    ra0 = float(oa.cfg(r, "key_ratio"))
                    _key_btn(r, "KEY 2:2", r"^Ratio")
                    _mfk(r, 1)
                    ra1 = (float(oa.cfg(r, "key_ratio")), _label_of(_fk(r), r"^Ratio"))
                    out["key2"] = {"modes": modes, "iambic": (ia0, ia1, ia2), "qsk": (q0, q1), "ratio": (ra0, ra1)}
                    words = [m[1] for m in modes]
                    if [m[0] for m in modes] != [0, 1, 2] or not all(any(w in t for t in words)
                                                                       for w in ("Manual", "Auto-L", "Auto-R")):
                        raise Refused(f"{n}: Mode on the MFK: {modes}")
                    if ia1[0] == ia0 or ia2 != ia0 or ("B" if ia1[0] else "A") + " mode" not in ia1[1]:
                        raise Refused(f"{n}: Iambic {ia0} -> {ia1} -> {ia2}")
                    if q1[0] == q0 or f"{q1[0]} ms" not in q1[1] or abs(ra1[0] - ra0) < 0.05 or \
                            f"{ra1[0]:.1f}" not in ra1[1]:
                        raise Refused(f"{n}: QSK {q0} -> {q1}, Ratio {ra0} -> {ra1}")
                    st.confirm(str(out["key2"]))
                try:
                    _ws()._group_page(r, "GEN", "MFK 1:4")
                    _ws()._press_key_of(r, r"^Spectrum")
                except Refused as e:
                    o.st.ev(f"{n}: the MFK not put back on Spectrum Zoom: {e}", "bad")
        for s, l in ((H.A, H.B), (H.B, H.A)):
            S = o.r[s]
            with o.step(f"{s} at 25 WPM (set through TCI): PARIS PARIS decoded by {l}, about 4.8 s keyed") as st:
                # KEY Train off for the over, as found after: the X6100 under Train sounds its sidetone and keys no
                # base (12-05: Train found on, left by a trainer's restart, 'the meter showed no power')
                with oa.cfg_kept(S, {"key_speed": 20, "key_train": 0}):
                    _tci_on(S, ["cw_keyer_speed:25;"], 1.0)
                    oa.wait_cfg(S, "KEY Speed 25", lambda x: str(x) == "25", "key_speed", 5)
                    n0 = _keyer_sends(S)
                    text, (t0, t1) = oc.cw_over(o, s, l, "PARIS PARIS", f"txcore3-cw-keyer {s}>{l}")
                    spans = oc.tx_spans(S, t0, t1)
                    keyed = (spans[-1][1] or t1) - spans[0][0] if spans else None
                    edges, late = _keyer_report(S, n0)
                res[f"{s}>{l}"] = {"text": text, "keyed_s": round(keyed, 2) if keyed else None, "edges": edges,
                                   "late": late}
                exact = "PARIS" in text.replace(" ", "")
                # the X6100's factory base keys edges 30-50 ms late on its own: on 12-05 one dot came out 86 ms long
                # (its gap bridged: I as T) and the last dot cut to 12 ms, while the GUI's keyer had sent all 56
                # edges on time ('PARTS PARII'): from it a word may be one character off; the keyer must be exact
                near = sum(1 for w in text.split() if _lev(w, "PARIS") <= 1) >= 2 and s == H.A
                if edges != CW_PARIS2_EDGES or late:
                    raise Refused(f"{s} at 25 WPM: its keyer sent {edges} edges, {late} late ({CW_PARIS2_EDGES}, "
                                  f"none late wanted)")
                if not (exact or near) or keyed is None or not 3.4 <= keyed <= 6.2:
                    raise Refused(f"{s} at 25 WPM: {l} decoded {text!r}, keyed {keyed} s (4.8 s wanted, the two words)")
                st.confirm(str(res[f"{s}>{l}"]))
        return True, f"KEY 1:2 and 2:2 on both, each set and read back (TCI's speed, kt, Volume's top " \
                     f"{ {n: res[n]['volume'][0] for n in o.r} }), the keyer at 25 WPM decoded both ways", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== tinymidi-paddle, usb-paddle-midi, usb-paddle-serial: the owner's paddles ====

def _paddle_modes(o, n, kind):
    """The owner keys TEST on kind with the trainer open (0 W) in each of the second wave's KEY modes (Manual, Auto-L
    Iambic A and B, Auto-R, a 4.0 ratio): decoded each time"""
    wc = _wc()
    got = {}
    with oa.trainer_on(o, n, f"txcore3 paddle {kind} {n}", {"key_speed": 18}) as (r, watch):
        for name, cfgs in wc.KEY_MODES:
            with oa.cfg_kept(r, cfgs):
                got[name] = wc._own_text(o, r, f"{n.upper()} KEY {name}: KEY 'TEST' ON THE {kind.upper()}", r"TEST",
                                         180)[-40:]
    return got


def _paddle_train(o, n, kind):
    """kind keyed by the owner from the classic screen in CW at 0.1 W (14.040): Train off, the other radio decodes TEST;
    Train on, nothing heard and 0 W"""
    wc = _wc()
    r, L = o.r[n], o.r[_other(n)]
    out = {}
    oc.ensure_alike(o, F_CW, CW, agc=2)
    oc.classic(r)
    with oa.cfg_kept(r, {"key_train": 0, "key_mode": 1, "key_speed": 18}):
        with oc.session(o, f"txcore3 paddle {kind} {n} on air", [n], F_CW) as watch:
            oc.role(o, n)
            L.cw = ""
            with wc._at_radio(o, r):
                wc._owner_step(o, f"{n.upper()} (TRAIN OFF, 0.1 W): KEY 'TEST' ON THE {kind.upper()}",
                               lambda: "TEST" in L.cw.upper().replace(" ", ""), HANDS_S)
            oc.wait_quiet(r, quiet=2.5, limit=30, watch=watch)
            out["train_off"] = " ".join(L.cw.split())[-40:]
        bench.cfg_set(r, "key_train", 1)
        with oc.session(o, f"txcore3 paddle {kind} {n} train", [n], F_CW) as watch:
            oc.role(o, n)
            bench.ensure(r, {"vol": oa.TRAIN_VOL})      # the X6200's own decoder hears its sidetone only at a volume
            q = _quiet(L, F_CW)
            t0 = time.time()
            L.cw = ""
            try:
                wc._own_text(o, r, f"{n.upper()} (TRAIN ON, 0 W): KEY 'TEST' ON THE {kind.upper()}", r"TEST", 180)
            finally:
                bench.ensure(r, {"vol": 0})
            w = [x[1] for x in oc.t_frames(r, t0)]
            lv = _lvl(L, F_CW, t0, time.time())
            out["train_on"] = {"w_max": max(w) if w else None, "heard": None if q is None or lv is None else
                               round(lv - q, 1), "l_decoded": " ".join(L.cw.split())[-30:]}
        if out["train_on"]["w_max"] and out["train_on"]["w_max"] > TRAIN_W:
            raise Refused(f"{n}: Train on, the {kind} put {out['train_on']['w_max']} W out")
        if (out["train_on"]["heard"] or 0) > QUIET_DB:
            raise Refused(f"{n}: Train on, {_other(n)} heard the {kind} {out['train_on']['heard']} dB up")
    return out


def t_tinymidi(o):
    """N6ARA's TinyMIDI (Keyboard Mode, BLE) with the owner: the second wave's paddle-tinymidi (paired: 'Paddle on
    keys', TEST decoded with the trainer open, a volume key in USB, a touch stops a MSG > CW message); then on each
    radio TEST in every KEY mode (Manual, Iambic A and B, Auto-R, Ratio 4.0) with the trainer open, and from the
    classic screen Train off at 0.1 W (the other radio decodes TEST) and Train on (0 W, nothing heard)"""
    H.owner_gate("hands", "the TinyMIDI paddle paired with each radio and keyed")
    wc = _wc()
    res = {}
    try:
        ok, says, data = wc.t_paddle_tinymidi(o)
        res["paired"] = data
        if not ok:
            return False, f"paddle-tinymidi's part: {says}", res
        for n in (H.A, H.B):
            with o.step(f"{n}: the TinyMIDI in every KEY mode, the trainer open") as st:
                res[n] = {"modes": _paddle_modes(o, n, "TinyMIDI")}
                st.confirm(str(res[n]["modes"]))
            with o.step(f"{n}: the TinyMIDI with Train off (on the air, decoded) and on (0 W)") as st:
                res[n]["train"] = _paddle_train(o, n, "TinyMIDI")
                st.confirm(str(res[n]["train"]))
        return True, f"the TinyMIDI on both: {says}; every KEY mode and Train followed: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_usb_midi(o):
    """A USB MIDI paddle (notes 1 dit, 2 dah) with the owner: the second wave's paddle-usb-midi (taken: 'Paddle on
    /dev/snd/midi...', TEST decoded with the trainer open); then one MIDI device, the first plugged: a second MIDI device
    plugged beside it changes nothing (the paddle keyer's last word still the first's device) and the first paddle still
    keys TEST; the second unplugged after"""
    H.owner_gate("hands", "a USB MIDI paddle and a second MIDI device plugged into each radio")
    wc = _wc()
    res = {}
    try:
        ok, says, data = wc.t_paddle_usb_midi(o)
        res["paddle"] = data
        if not ok:
            return False, f"paddle-usb-midi's part: {says}", res
        for n in (H.A, H.B):
            r = o.r[n]
            with o.step(f"{n}: a second MIDI device beside the paddle: the paddle keyer keeps the first") as st:
                first = wc._paddle_now(r)
                wc._owner_done(o, r, f"PLUG THE MIDI PADDLE INTO {n.upper()} AGAIN IF IT IS OUT, AND A SECOND MIDI "
                                     f"DEVICE BESIDE IT")
                time.sleep(5.0)
                after = wc._paddle_now(r)
                with oa.trainer_on(o, n, f"txcore3 usb midi second {n}", {"key_speed": 18, "key_mode": 1}) as (r, w):
                    text = wc._own_text(o, r, f"{n.upper()}: KEY 'TEST' ON THE FIRST MIDI PADDLE", r"TEST")[-40:]
                wc._owner_done(o, r, f"UNPLUG BOTH MIDI DEVICES FROM {n.upper()}")
                res[n] = {"first": first[-60:], "after": after[-60:], "text": text}
                dev0 = re.search(r"/dev/snd/midi\S+", first)
                if not dev0 or dev0.group(0) not in after:
                    raise Refused(f"{n}: with a second MIDI device the paddle keyer says {after!r} (it had {first!r})")
                st.confirm(str(res[n]))
        return True, f"the USB MIDI paddle on both: {says}; the first device kept beside a second: {res}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_usb_serial(o):
    """A USB serial paddle (CTS dit, DSR dah) with the owner: first, nothing plugged, Serial port switched on (put back):
    the paddle keyer takes none of the radio's own serial ports (no 'Paddle on /dev/ttyS' or ttyGS) and, on the X6200
    with its WR12 on HOST, not the WR12's ttyACM; then the second wave's paddle-usb-serial (off by default as found,
    taken with Serial port on: 'Paddle on /dev/ttyUSB|ttyACM', TEST decoded, Settings > Keys > PADDLE pictured)"""
    H.owner_gate("hands", "a USB serial paddle plugged into each radio and keyed")
    wc = _wc()
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: Serial port on with no paddle: none of its own ports taken (nor the WR12)") as st:
                wr12 = wc._wr12_plugged(r) if n == H.B else False
                k0 = len(wc._log_lines(r, "Paddle on /dev/tty"))
                with oa.cfg_kept(r, {"paddle_serial": 1}):
                    t0 = time.time()
                    time.sleep(6.0)
                    lines = wc._log_lines(r, "Paddle on /dev/tty")[k0:]
                    acm = oa.ssh(r, "ls /dev/ttyACM* 2>/dev/null; true").split() if wr12 else []
                res[n] = {"wr12": wr12, "wr12_ports": acm, "paddle_lines": [x[-60:] for x in lines[-3:]],
                          "secs": round(time.time() - t0, 1)}
                own = [x for x in lines if re.search(r"/dev/tty(S|GS|AMA|mxc)\d", x)]
                wr = [x for x in lines if any(p in x for p in acm)]
                if own or wr:
                    raise Refused(f"{n}: the paddle keyer took {own or wr}")
                st.confirm(str(res[n]))
        ok, says, data = wc.t_paddle_usb_serial(o)
        res["paddle"] = data
        if ok is False:
            return False, f"paddle-usb-serial's part: {says}", res
        return ok, f"the USB serial paddle: {says}; with none plugged no port of the radio's own (nor the WR12) " \
                   f"taken", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== smartcw-midi-keying: SmartCW's MIDI ====

def t_smartcw(o, s, l):
    """SmartCW on s with the owner (14.040 CW, 0.1 W): tools/smartcw's host test (its notes: 65 keyer, 64 straight key,
    67/68 the radio's paddles, 66 nothing; one keyer at a time; let go on a mode change and unplug); the second wave's
    smartcw-keying (keyed mode from its page decoded, nothing in USB); then its paddles mode keyed by the owner (the
    radio's keyer: decoded); its PTT (note 66): nothing keyed; a long send from its page with the mode moved to USB
    mid-way: off the air at once; the bench's cwsend during its send: refused or waiting (one keyer at a time); its
    practice mode keyed: nothing on the air"""
    H.owner_gate("hands", f"SmartCW on {s} keyed from its page and its paddles")
    wc = _wc()
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with o.step("tools/smartcw's host test") as st:
            res["host"] = _host("smartcw")
            st.confirm(res["host"][-80:])
        ok, says, data = wc.t_smartcw_keying(o, s, l)
        res["keyed"] = data
        if not ok:
            return False, f"smartcw-keying's part: {says}", res
        oc.ensure_alike(o, F_CW, CW, agc=oc.cw_agc(s))
        oc.classic(S)
        with oc.session(o, f"txcore3-smartcw {s}", [s], F_CW) as watch, wc._at_radio(o, S):
            oc.role(o, s)
            with o.step(f"{s}: SmartCW's paddles mode: the radio's keyer, {l} decodes TEST") as st:
                L.cw = ""
                wc._owner_step(o, "SET SMARTCW TO PADDLES MODE AND KEY 'TEST' ON ITS PADDLES",
                               lambda: "TEST" in L.cw.upper().replace(" ", ""), HANDS_S)
                oc.wait_quiet(S, quiet=2.5, limit=40, watch=watch)
                res["paddles"] = " ".join(L.cw.split())[-40:]
                st.confirm(res["paddles"])
            with o.step(f"{s}: SmartCW's PTT (note 66): nothing keyed") as st:
                t0 = time.time()
                v0 = _st(S, "vol", 0)
                wc._owner_step(o, f"PRESS SMARTCW'S PTT FOR 2 S, THEN TURN {s.upper()}'S VOL ONE CLICK",
                               lambda: _st(S, "vol", 0) != v0, HANDS_S)
                bench.ensure(S, {"vol": v0})
                res["ptt"] = len(oc.tx_spans(S, t0))
                if res["ptt"]:
                    raise Refused(f"{s} keyed {res['ptt']} time(s) for SmartCW's PTT")
                st.confirm("nothing")
            with o.step(f"{s}: a long send from SmartCW, the bench's cwsend refused meanwhile, the mode to USB: off "
                        f"at once") as st:
                wc._owner_step(o, "SEND 'VVV VVV VVV VVV VVV VVV' FROM SMARTCW'S PAGE (KEYED MODE)",
                               lambda: S.tx or bool(watch.why), HANDS_S, poll=0.1)
                time.sleep(1.0)
                e0, n0 = len(S.errs), len(oc.tx_spans(S, time.time() - 60))
                S.send("cwsend E")
                time.sleep(0.8)
                busy = [e for e in S.errs[e0:] if "cwsend" in e]
                t1 = time.time()
                with bench.apart({"mode": bench.STEPPED}, f"smartcw: {s} to USB mid-send alone"):
                    o.changing += 1
                    try:
                        bench.ensure(S, {"mode": USB})
                        off = _until(lambda: not S.tx, 1.0, 0.05)
                        off_s = round(time.time() - t1, 2)
                        time.sleep(2.0)
                        bench.ensure(S, {"mode": CW})
                    finally:
                        o.changing -= 1
                res["mode_change"] = {"off": off, "off_s": off_s, "cwsend": busy[:1], "overs_before": n0}
                if not off:
                    raise Refused(f"{s}: SmartCW's send went on after the mode went to USB ({res['mode_change']})")
                st.confirm(str(res["mode_change"]))
            with o.step(f"{s}: SmartCW's practice mode: nothing on the air") as st:
                t2 = time.time()
                v0 = _st(S, "vol", 0)
                wc._owner_step(o, f"SET SMARTCW TO PRACTICE MODE, KEY A FEW LETTERS, THEN TURN {s.upper()}'S VOL ONE "
                                  f"CLICK", lambda: _st(S, "vol", 0) != v0, HANDS_S)
                bench.ensure(S, {"vol": v0})
                res["practice"] = len(oc.tx_spans(S, t2))
                if res["practice"]:
                    raise Refused(f"{s} keyed {res['practice']} time(s) from SmartCW's practice mode")
                st.confirm("nothing")
        return True, f"SmartCW on {s}: {says}; paddles mode decoded {res['paddles']!r}, its PTT and practice mode " \
                     f"nothing, let go on a mode change {res['mode_change']}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== cwtrainer-key-modes: the trainer's key modes, the sideswiper, QSK ====

def t_cwtrainer_modes(o):
    """The CW Trainer's KEY modes with the owner: the second wave's cwtrainer-key-modes (TEST decoded in Manual,
    Iambic A and B, Auto-R and Ratio 4.0 on each radio); then the X6200's KEY-jack paddle in Manual worked as a
    sideswiper (either lever keys: TEST decoded); a USB or BT paddle in Manual keys from its dit contact only (its dah
    lever alone: nothing); QSK time: one dit with QSK 800 ms holds the trainer's key about 0.7 s longer than with 100
    ms (its tx state's tail)"""
    H.owner_gate("hands", "a paddle keyed at each radio with the CW Trainer open, in each KEY mode")
    wc = _wc()
    res = {}
    try:
        ok, says, data = wc.t_cwt_key_modes(o)
        res["modes"] = data
        if not ok:
            return False, f"cwtrainer-key-modes' part: {says}", res
        b = H.B
        with oa.trainer_on(o, b, f"txcore3-cwtrainer-modes {b}", {"key_speed": 18, "key_mode": 0}) as (r, watch):
            with o.step(f"{b}: Manual, the KEY-jack paddle as a sideswiper: TEST decoded") as st:
                res["sideswiper"] = wc._own_text(o, r, f"{b.upper()} MANUAL: KEY 'TEST' ON THE KEY-JACK PADDLE AS A "
                                                       f"SIDESWIPER (BOTH LEVERS, IN TURN)", r"TEST", 180)[-40:]
                st.confirm(res["sideswiper"])
        for n in (H.A, H.B):
            with oa.trainer_on(o, n, f"txcore3-cwtrainer-modes {n} usb", {"key_speed": 18, "key_mode": 0}) as (r, watch):
                with o.step(f"{n}: Manual with a USB or BT paddle: the dah lever alone keys nothing, the dit keys") as st:
                    t0 = time.time()
                    n0 = len(r.cw)
                    v0 = _st(r, "vol", 0)
                    with wc._at_radio(o, r):
                        wc._owner_step(o, f"{n.upper()} MANUAL: PRESS THE USB/BT PADDLE'S DAH LEVER A FEW TIMES, THEN "
                                          f"TURN VOL ONE CLICK", lambda: _st(r, "vol", 0) != v0, HANDS_S)
                    bench.ensure(r, {"vol": v0})
                    dah = {"overs": len(oc.tx_spans(r, t0)), "decoded": " ".join(r.cw[n0:].split())}
                    dit = wc._own_text(o, r, f"{n.upper()} MANUAL: NOW KEY 'EEE' ON THE DIT LEVER", r"EE", 120)[-30:]
                    res[f"{n} usb manual"] = {"dah": dah, "dit": dit}
                    if dah["overs"] or len(oa.squash(dah["decoded"])) >= 2:
                        raise Refused(f"{n}: in Manual the USB/BT paddle's dah lever keyed {dah}")
                    st.confirm(str(res[f"{n} usb manual"]))
                with o.step(f"{n}: QSK 100 ms against 800 ms: the key's tail after one dit") as st:
                    tails = {}
                    for q in (100, 800):
                        with oa.cfg_kept(r, {"qsk_time": q, "key_mode": 1}):
                            t0 = time.time()
                            with wc._at_radio(o, r):
                                wc._owner_step(o, f"{n.upper()} (QSK {q} MS): ONE DIT ON THE PADDLE, THEN WAIT",
                                               lambda t0=t0: bool(oc.tx_spans(r, t0)) and not r.tx, 120, poll=0.05)
                            sp = oc.tx_spans(r, t0)
                            tails[q] = round(((sp[-1][1] or time.time()) - sp[0][0]), 2) if sp else None
                    res[f"{n} qsk"] = tails
                    if None in tails.values() or not 0.4 <= tails[800] - tails[100] <= 1.0:
                        raise Refused(f"{n}: the key's length for one dit at QSK 100 and 800 ms: {tails} (0.7 s apart "
                                      f"wanted)")
                    st.confirm(str(tails))
        return True, f"the trainer's KEY modes with the owner: {says}; the X6200's sideswiper, Manual's dit only, QSK " \
                     f"{ {n: res[f'{n} qsk'] for n in (H.A, H.B)} }", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== radio-core-wr12-setup, radio-core-wr12-receive, tx-wr12-inhibit: the X6200's WR12 ====

def _wr12_need(o):
    if not _wc()._wr12_plugged(o.r[H.B]):
        raise Refused("needs the owner's word: the WR12 on the X6200's HOST port")
    return o.r[H.B]


def t_wr12_setup(o):
    """The X6200's WR12 on HOST set up: scr-wr12-setup first (WR12 on HOST off and on: 'WR12 found on HOST', 'wr12:
    found on' and 'AT+BYPASS=1: OK' in the log, gpsd away from its port, 'USB on HOST' at the start); tools/wr12's host
    test (a stand-in WR12 on a pty: AT+INIT, its gains and AGC, the bypass; 'not answering' and 'ERROR to AT+...' said
    once each, the retries 2-30 s, gpsd told to leave it); then the owner unplugs it: 'WR12 unplugged' said once; plugs
    it back: found again and set up again (the bypass line once more)"""
    H.owner_gate("hands", "the WR12 unplugged from the X6200's HOST port and plugged back")
    wc, ws = _wc(), _ws()
    res = {}
    try:
        x = _wr12_need(o)
        ok, says, data = ws.t_wr12_setup(o)
        res["setup"] = data
        if not ok:
            return False, f"scr-wr12-setup's part: {says}", res
        with o.step("tools/wr12's host test") as st:
            res["host"] = _host("wr12")
            st.confirm(res["host"][-80:])
        with oa.cfg_kept(x, {"wr12": 1}):
            with o.step("x6200: the WR12 unplugged: 'WR12 unplugged' once; back: found and set up again") as st:
                n0 = _log_n(x, r"wr12: AT\+BYPASS=1: OK")
                t0 = time.time()
                wc._owner_done(o, x, "UNPLUG THE WR12 FROM THE X6200'S HOST PORT, WAIT 5 S")
                gone = [m for m in oa.msgs_since(x, t0) if "WR12 unplugged" in m]
                t1 = time.time()
                wc._owner_done(o, x, "PLUG THE WR12 BACK INTO THE X6200'S HOST PORT")
                found = _msg_after(x, t1, r"WR12 found on HOST", 35)
                _until(lambda: _log_n(x, r"wr12: AT\+BYPASS=1: OK") > n0, 20, 1.0)
                n1 = _log_n(x, r"wr12: AT\+BYPASS=1: OK")
                res["replug"] = {"unplugged_said": len(gone), "found": found, "bypass_lines": (n0, n1)}
                if len(gone) != 1 or not found or n1 <= n0:
                    raise Refused(f"x6200: the WR12 unplugged and back: {res['replug']}")
                st.confirm(str(res["replug"]))
        return True, f"the WR12 found, set up, its words once each: {says}; the host test passed; unplugged and back " \
                     f"{res['replug']}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


def _pitch(x, lo=200, hi=2500, fs=24000):
    """The strongest audio pitch in lo..hi Hz of x (TCI's 24 kHz audio), Hz; None for too little"""
    import numpy as np
    if len(x) < fs // 2:
        return None
    X = np.abs(np.fft.rfft(np.asarray(x, float) * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1.0 / fs)
    band = (f >= lo) & (f <= hi)
    return float(f[band][int(np.argmax(X[band]))])


def t_wr12_receive(o):
    """The X6200 receiving through its WR12 (the WR12 on HOST, the HackRF cabled to it, the owner's hands): scr-wr12-
    receive (2 m tuned, out of its bypass, rigctl keeps the dial, RIT taken, back in the bypass on HF) and scr-wr12-tone
    (the HackRF's tone at 145.501 rises at +1 kHz) first; then on 145.500 USB: TCI keeps the dial (vfo:0,0,145500000),
    the strip shows 145.500, the S-meter's band settings 2 m's; the tone (HackRF at minimum gain, RX only) heard at 1000
    Hz in the X6200's audio and at 500 Hz with RIT +500 (the HF way); the WR12 follows the VFO in use (VFO B on 14.200:
    its bypass; A again: out of it); switched off on 2 m: its bypass; unplugged on 2 m (the owner): its bypass"""
    H.owner_gate("hackrf", "a HackRF tone at 145.501 MHz into the X6200's WR12")
    H.owner_gate("hands", "the WR12 unplugged from the X6200 while it receives 2 m, and plugged back")
    from tones import TciRx
    wc, ws = _wc(), _ws()
    res = {}
    hk = None
    path = os.path.join(bench.STATE, "cache", "txcore3_wr12_tone.i8")
    try:
        x = _wr12_need(o)
        for nm, fn in (("receive", ws.t_wr12_receive), ("tone", ws.t_wr12_tone)):
            ok, says, data = fn(o)
            res[nm] = data
            if not ok:
                return False, f"scr-wr12-{nm}'s part: {says}", res
        with oa.cfg_kept(x, {"wr12": 1}), bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED,
                                                       "vfo": bench.STEPPED, "rit": bench.STEPPED},
                                                      "wr12-receive: the X6200 on 2 m through its WR12, the X6100 "
                                                      "waiting on 14.200"):
            o.changing += 1
            try:
                bench.ensure(o.r[H.A], {"freq": F_USB, "mode": USB})
                with o.step("x6200 on 145.500 USB: TCI's dial, the strip, the S-meter's band settings") as st:
                    bench.ensure(x, {"freq": 145500000, "mode": USB})
                    time.sleep(3.0)
                    frames = _tci_on(x, ["vfo:0,0;"], 1.5)
                    strip = oa.ocr(oa.shot(o, x, "wr12 strip"), box=ws.STRIP_BOX, psm=11, scale=3)
                    att, att2m = oa.cfg(x, "smeter_att"), _band_row(x, 301, "smeter_att")
                    res["dial"] = {"tci": [f for f in frames if f.startswith("vfo:0,0")][:2], "strip": strip[:60],
                                   "smeter_att": (att, att2m)}
                    if not any("145500000" in f for f in frames) or not re.search(r"145[.,]?5", strip):
                        raise Refused(f"x6200 on 145.500: {res['dial']}")
                    if att2m is not None and str(att) != str(att2m):
                        raise Refused(f"x6200 on 145.500: the S-meter's figure {att}, 2 m's {att2m}")
                    st.confirm(str(res["dial"]))
                with o.step("x6200: the HackRF's tone at 145.501: 1000 Hz in its audio, 500 Hz with RIT +500") as st:
                    bench.chain_gate(o.c, "hackrf")
                    bench.hackrf_gate(0)
                    bench.rx_only_gate(x)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    ws._tone_iq(path, 300000, secs=12.0)
                    rec = TciRx(x.host)
                    try:
                        hk = subprocess.Popen(["hackrf_transfer", "-t", path, "-f", str(145501000 - 300000), "-s",
                                               "2000000", "-a", "0", "-p", "0", "-x", "0"],
                                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                        bench.tx_log({"who": "hackrf", "to": "x6200", "f": 145501000, "x": 0,
                                      "what": "orch: txcore3-wr12-receive"})
                        watch = bench.Watch([x], o.c, hackrf=hk)
                        try:
                            time.sleep(2.0)
                            t0 = time.time()
                            time.sleep(2.5)
                            p0 = _pitch(rec.audio(t0, time.time())[0])
                            bench.ensure(x, {"rit": 500})
                            time.sleep(1.5)
                            t1 = time.time()
                            time.sleep(2.5)
                            p1 = _pitch(rec.audio(t1, time.time())[0])
                            bench.ensure(x, {"rit": 0})
                        finally:
                            watch.close()
                    finally:
                        if hk and hk.poll() is None:
                            hk.kill()
                        rec.close()
                    res["rit"] = {"pitch_0": p0, "pitch_rit_500": p1}
                    if p0 is None or p1 is None or abs(p0 - 1000) > 60 or abs(p1 - 500) > 60:
                        raise Refused(f"x6200: the tone's pitch {res['rit']} (1000 Hz, then 500 with RIT +500: the HF "
                                      f"way)")
                    st.confirm(str(res["rit"]))
                with o.step("x6200: VFO B on 14.200, A on 145.500: the WR12 follows the VFO in use") as st:
                    n0 = _log_n(x, r"wr12: AT\+BYPASS=1: OK")
                    x.take_control()
                    x.send("set vfo")
                    time.sleep(1.0)
                    bench.ensure(x, {"freq": F_USB, "mode": USB})
                    time.sleep(3.0)
                    n1 = _log_n(x, r"wr12: AT\+BYPASS=1: OK")
                    m0 = _log_n(x, r"wr12: AT\+BYPASS=0: OK")
                    x.send("set vfo")
                    time.sleep(3.0)
                    m1 = _log_n(x, r"wr12: AT\+BYPASS=0: OK")
                    res["vfo"] = {"b_bypass": (n0, n1), "a_out": (m0, m1), "freq": _st(x, "freq")}
                    if n1 <= n0 or m1 <= m0 or _st(x, "freq") != 145500000:
                        raise Refused(f"x6200: the WR12 and the VFO in use: {res['vfo']}")
                    st.confirm(str(res["vfo"]))
                with o.step("x6200 on 2 m: WR12 on HOST switched off: its bypass; on again, unplugged: its bypass") as st:
                    n0 = _log_n(x, r"wr12: AT\+BYPASS=1: OK")
                    bench.cfg_set(x, "wr12", 0)
                    time.sleep(3.0)
                    n1 = _log_n(x, r"wr12: AT\+BYPASS=1: OK")
                    bench.cfg_set(x, "wr12", 1)
                    bench.ensure(x, {"freq": 145500000, "mode": USB})
                    time.sleep(4.0)
                    t0 = time.time()
                    wc._owner_done(o, x, "UNPLUG THE WR12 FROM THE X6200 NOW (IT RECEIVES 2 M), WAIT 5 S")
                    said = [m for m in oa.msgs_since(x, t0) if "WR12 unplugged" in m]
                    wc._owner_done(o, x, "PLUG THE WR12 BACK INTO THE X6200")
                    res["off"] = {"switched_off_bypass": (n0, n1), "unplugged": said[:1]}
                    if n1 <= n0 or not said:
                        raise Refused(f"x6200: off and unplugged on 2 m: {res['off']}")
                    st.confirm(str(res["off"]))
            finally:
                try:
                    bench.ensure(x, {"rit": 0})
                    bench.ensure(x, {"freq": F_USB, "mode": USB})
                except CATCH:
                    pass
                o.changing -= 1
        return True, f"the X6200 through its WR12: {res['dial']}, RIT the HF way {res['rit']}, the VFO followed, off and " \
                     f"unplugged its bypass", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        if hk and hk.poll() is None:
            hk.kill()
        try:
            os.remove(path)
        except OSError:
            pass
        oa.home_both(o)


def t_wr12_inhibit(o):
    """Nothing transmits while the WR12 receives: the second wave's tx-wr12-inhibit (on 145.000 NFM, split with B on
    7.100: PTT and TUNE refused naming the WR12, nothing keyed); then on 145.000 CW (the Sentry's hold on): the keyer
    (cwsend) and a TCI client's trx refused, no 't' frames, 'WR12 receiving: no TX' in the message box, the base's log
    'shut' while it receives; tools/radio_wr12's host test (every TX path behind radio.c's one gate, the base told to
    key nothing outside its table until the WR12 confirms its bypass +50 ms or 3 s unplugged)"""
    wc = _wc()
    res = {}
    try:
        x = _wr12_need(o)
        ok, says, data = wc.t_tx_wr12(o)
        res["ptt_tune"] = data
        if not ok:
            return False, f"tx-wr12-inhibit's part: {says}", res
        with o.step("tools/radio_wr12's host test") as st:
            res["host"] = _host("radio_wr12")
            st.confirm(res["host"][-80:])
        oa.page_both(o, "A")
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "wr12-inhibit: the X6200 on 145.000 CW through its WR12, the X6100 on 14.200"):
            with oa.cfg_kept(x, {"wr12": 1}):
                o.changing += 1
                try:
                    bench.ensure(o.r[H.A], {"freq": F_USB, "mode": USB})
                    n0 = int(oa.ssh(x, f"wc -l < {BASE_LOG} 2>/dev/null || echo 0").strip() or 0)
                    bench.ensure(x, {"freq": 145000000, "mode": CW})
                    with o.step("x6200 receiving 2 m in CW: cwsend and TCI's trx refused, nothing keyed, said, the "
                                "base's table shut") as st:
                        time.sleep(3.0)
                        e0, t0 = len(x.errs), time.time()
                        x.take_control()
                        x.send("cwsend E")
                        frames = _tci_on(x, ["trx:0,true;", "trx:0,false;"], 2.0)
                        time.sleep(1.5)
                        log = oa.ssh(x, f"tail -n +{n0 + 1} {BASE_LOG} 2>/dev/null | grep 'open TX'; true")
                        res["cw_tci"] = {"errs": list(x.errs[e0:])[:3], "tci": [f for f in frames if f.startswith("trx")],
                                         "keyed": len(oc.tx_spans(x, t0)), "frames": len(oc.t_frames(x, t0)),
                                         "said": _msg_any(x, t0, r"WR12 receiving: no TX"),
                                         "shut": [y[-60:] for y in log.splitlines() if "shut" in y][-1:]}
                        if res["cw_tci"]["keyed"] or res["cw_tci"]["frames"]:
                            raise Refused(f"x6200 KEYED with its WR12 receiving: {res['cw_tci']}")
                        if not res["cw_tci"]["said"] or not res["cw_tci"]["shut"]:
                            raise Refused(f"x6200 with its WR12 receiving: {res['cw_tci']}")
                        st.confirm(str(res["cw_tci"]))
                finally:
                    bench.ensure(x, {"freq": F_USB, "mode": USB})
                    o.changing -= 1
        return True, f"the WR12 receiving held every way to the air: {says}; {res['cw_tci']}; the host test passed", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== swrscan-span-scale, swrscan-refusals: the SWR scan with the owner ====

def t_swrscan(o):
    """The SWR scan with the owner (hands; owner_ok_swr_scan), each radio in turn: the second wave's swrscan (refused
    out of the band, a 50 kHz sweep stepping 50 places (the X6200's Carrier 25), Stop, the dial out of the band mid-sweep
    stopping it, refused while a TCI over keys) and, once, swrscan-axis (each span's axis, Scale Log/Linear, the sweep
    inside the band); then on each Run while TUNE (0.1 W) is on: refused 'SWR scan: not while transmitting or tuning',
    TUNE stopped by the test. Not here: the readings' count from 1000 kHz (100, wider than either listener's spectrum),
    the refusal without base data and the data stopping mid-scan (not to be made on a healthy radio)"""
    H.owner_gate("hands", "SWR Scan opened at each radio in turn")
    cs = _cs()
    res = {}
    try:
        for n in (H.A, H.B):
            ok, says, data = cs.t_swrscan(o, n)
            res[f"swrscan {n}"] = data
            if not ok:
                return False, f"swrscan {n}'s part: {says}", res
        ok2, says2, data2 = cs.t_swrscan_axis(o)
        res["axis"] = data2
        if not ok2:
            return False, f"swrscan-axis' part: {says2}", res
        for n in (H.A, H.B):
            R, listener = o.r[n], _other(n)
            f = 28400000 if n == H.B else 14300000
            m = NFM if n == H.B else AM
            cs._swr_open(o, n, f, m)
            try:
                with o.step(f"{n}: TUNE on (0.1 W), then Run: refused 'not while transmitting or tuning'") as st:
                    o.both({"mode": USB_D})
                    o.pair_alike()
                    with oa.cfg_kept(R, {"tune_pwr": H.W}), \
                            cs._air(o, f"txcore3-swrscan {n} tune", n, listener, H.W) as watch:
                        hold = o.hold()
                        R.send(f"tune 1 {hold}")
                        R.wait("TUNE on", lambda: bool(R.state.get("tune")) or watch.why, 4)
                        t0 = time.time()
                        k, lbl = cs._to_page(R, r"^Run", cs.SWR_NAMES)
                        oa.press(R, k, cs.SWR_NAMES, rest=0.3)
                        R.send(f"tune 1 {hold}")
                        said = _msg_after(R, t0, r"not while transmitting or tuning", 3)
                        _, lbl2 = cs._to_page(R, r"^Run|^Stop", cs.SWR_NAMES)
                        R.send("tune 0")
                        R.wait("TUNE off", lambda: not R.state.get("tune") and not R.tx, 4)
                    res[f"{n} while tuning"] = {"said": said, "f1": lbl2}
                    if not said or lbl2 != "Run":
                        raise Refused(f"{n}: Run during TUNE: {res[f'{n} while tuning']}")
                    st.confirm(str(res[f"{n} while tuning"]))
            finally:
                cs._close_app(o, R)
        return True, f"the SWR scan on both: refused out of the band, while keyed and while tuning, swept, stopped; " \
                     f"the axis: {says2[:80]}", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== atu-tune-giveup: the radio's tuner ends in receive ====

def t_atu_giveup(o, n):
    """The radio's tuner with the owner's hands: the second wave's atu-giveup (the owner holds ATU into a dummy load:
    the tune ends in receive, its words and base log, the bench's TUNE after it); then, the owner's mismatched load on
    the jack (an open or 3:1, the tuner's own carrier), ATU held again: 'Tuner: no match' about 1 s after the base is
    back in receive (when it finds none), back in receive, CAT (rigctl t) and TCI (trx) saying receive after it; the
    cable back. Not here: 'Tuner did not start' (the base not keying in 3 s) and the refusal without base data"""
    H.owner_gate("hands", f"{n}'s ATU key held into a dummy load and a mismatched load")
    wc = _wc()
    r = o.r[n]
    res = {}
    swapped = False
    atu0 = _st(r, "atu", 0)
    try:
        ok, says, data = wc.t_atu_giveup(o, n)
        res["dummy"] = data
        if not ok:
            return False, f"atu-giveup's part: {says}", res
        oc.ensure_alike(o, F_USB, USB, agc=2)
        oc.classic(r)
        with o.step(f"{n}: a mismatched load on its jack") as st:
            wc._owner_done(o, r, f"PUT A MISMATCHED LOAD (OPEN OR 3:1) ON {n.upper()}'S ANTENNA JACK")
            swapped = True
            st.confirm("done")
        oc.role(o, n)
        try:
            with o.step(f"{n}: ATU held into it: back in receive, its word, CAT and TCI say receive") as st:
                n0 = int(oa.ssh(r, f"wc -l < {BASE_LOG} 2>/dev/null || echo 0").strip() or 0)
                t0 = time.time()
                with wc._at_radio(o, r):
                    wc._owner_step(o, f"HOLD {n.upper()}'S ATU KEY UNTIL IT TUNES (OR GIVES UP), THEN LET GO",
                                   lambda: bool(oc.tx_spans(r, t0)) and not r.tx, HANDS_S, poll=0.3)
                    r.wait("back in receive", lambda: not r.tx, 30)
                time.sleep(2.0)
                said = [m for m in oa.msgs_since(r, t0) if "Tuner" in m][:3]
                lines = oa.ssh(r, f"tail -n +{n0 + 1} {BASE_LOG} 2>/dev/null | grep 'ATU: Tuner'; true")
                rig = _pt()._rig(r, ["t"])
                frames = _tci_on(r, [], 1.5)
                res["mismatch"] = {"said": said, "base_log": [x[-80:] for x in lines.splitlines()][-3:], "rigctl_t": rig,
                                   "tci_trx": [f for f in frames if f.startswith("trx:0")][:2]}
                if r.tx or (rig and rig[0].strip() not in ("0",)):
                    raise Refused(f"{n} after the tune into the load: {res['mismatch']}")
                if any(f.startswith("trx:0,true") for f in res["mismatch"]["tci_trx"]):
                    raise Refused(f"{n}: TCI still says TX after the tune ({res['mismatch']['tci_trx']})")
                st.confirm(str(res["mismatch"]))
        finally:
            o.roles = {H.A: "RX", H.B: "RX"}
        return True, f"{n}'s tuner: {says}; into the mismatched load {res['mismatch']['said']}, back in receive, CAT and " \
                     f"TCI saying so", res
    except Refused as e:
        if _gate(e):
            raise
        return False, str(e), res
    finally:
        try:
            bench.ensure(r, {"atu": atu0})
        except CATCH:
            pass
        if swapped:
            try:
                wc._owner_done(o, r, f"PUT THE CABLE BACK ON {n.upper()}'S ANTENNA JACK")
            except Refused as e:
                o.st.ev(f"{n}: the cable back not seen: {e}", "bad")
        oa.home_both(o)


# ==== what each test covers (the orc's coverage report), and the tests ====

COVERS = {
    "txcore3-iambic-default": (["cw-iambic-default-b"], []),
    # the arrows are a keyboard's (txcore3-cwkbd-arrows)
    "txcore3-cwkbd-open": (["cwkbd-open"], ["cwkbd-speed"]),
    "txcore3-cwkbd-arrows": (["cwkbd-open", "cwkbd-speed"], []),
    "txcore3-cw-msg-web": (["cw-msg-web-edit"], []),
    "txcore3-cwtrainer-rx": (["cwtrainer-open-train-mode"], []),
    "txcore3-comp-ratio": (["tx-comp-ratio"], []),
    "txcore3-test-base": (["tx-x6100-test-base"], []),
    "txcore3-knob-atu-step": (["radio-core-knob-agc-step-pre"], []),
    "txcore3-lock-restart": (["radio-core-x6100-lock-hold-restart"], []),
    # the H-22's F3 has no hkey: txcore3-handmic-owner
    "txcore3-handmic-f-keys": ([], ["input-handmic-f-keys"]),
    "txcore3-handmic-owner": (["input-handmic-f-keys", "input-handmic-x6100-keys"], []),
    # CapsLock+Up/Down is a keyboard's: txcore3-band-keys-kbd
    "txcore3-band-keys": ([], ["radio-core-band-keys"]),
    "txcore3-band-keys-kbd": (["radio-core-band-keys"], []),
    "txcore3-band-default-wr12": (["radio-core-band-default-mode"], []),
    "txcore3-band-last-freq": (["radio-core-band-last-frequency"], []),
    "txcore3-kbd-chords": (["input-kbd-capslock-chords"], []),
    "txcore3-kbd-ptt": (["input-kbd-capslock-ptt"], []),
    "txcore3-mouse": (["input-mouse"], []),
    "txcore3-cw-line-plan": (["tx-cw-line-band-plan"], []),
    "txcore3-trainer-table": (["tx-x6200-band-table-cw-trainer"], []),
    # the apps', voice messages', Winlink's, the tuner's and the SWR scan's refusals and the trainer still sounding:
    # their windows cannot be opened before a start's first packet (host test base_guard for the rule)
    "txcore3-no-base-data": ([], ["tx-no-base-data-refusal"]),
    # a beacon or QRSS3 started while the base sends no data: MSG > CW cannot be opened before a start's first packet
    "txcore3-beacon-refused": ([], ["cw-beacon-refused"]),
    "txcore3-qrss3": ([], ["qrss3-refusals"]),
    # Winlink's 5-minute wait after an SWR stop (its host test is Linux-only), the ATU's own tune into the load
    "txcore3-swr-protect": (["ext-tune-swr-protection-window"], ["settings-txcal-swr-protection"]),
    "txcore3-smeter-att": (["settings-txcal-x6200-att-supply-battery"], []),
    "txcore3-sdr-table": (["tx-sdr-transmitter-table"], []),
    "txcore3-net-links": (["tx-simplex-repeaters-ham-only"], []),
    "txcore3-base-hold": (["tx-base-hold-outside"], []),
    "txcore3-digi-level": (["digi-tx-level-x6200-power"], []),
    "txcore3-digi-moni-muted": (["digi-tx-monitor-muted"], []),
    "txcore3-cw-keyer": (["cw-keyer-settings"], []),
    "txcore3-tinymidi": (["tinymidi-paddle"], []),
    "txcore3-usb-midi": (["usb-paddle-midi"], []),
    "txcore3-usb-serial": (["usb-paddle-serial"], []),
    "txcore3-smartcw": (["smartcw-midi-keying"], []),
    "txcore3-cwtrainer-modes": (["cwtrainer-key-modes"], []),
    "txcore3-wr12-setup": (["radio-core-wr12-setup"], []),
    "txcore3-wr12-receive": (["radio-core-wr12-receive"], []),
    "txcore3-wr12-inhibit": (["tx-wr12-inhibit"], []),
    # the readings' count from 1000 kHz (wider than either listener's spectrum); no base data, data stopping mid-scan
    "txcore3-swrscan": ([], ["swrscan-span-scale", "swrscan-refusals"]),
    # 'Tuner did not start' (the base not keying in 3 s) and the refusal without base data
    "txcore3-atu-giveup": ([], ["atu-tune-giveup"]),
}

# (name, fn(o, s, l), est s, what): each way, "name x6100>x6200" and "name x6200>x6100"
PAIRS = [
    ("txcore3-kbd-chords", t_kbd_chords, 600, "CapsLock's chords: K, P, S, F, Up held once, nothing in an app, never "
     "typed in the CW line, the dark panel lit first, JTTY's macros 1 and 8 sent (needs the keyboard)"),
    ("txcore3-kbd-ptt", t_kbd_ptt, 300, "CapsLock+Space: kbd-ptt, let go when the owner switches the keyboard off, "
     "tools/keyboard's host test (the keyboard and the owner)"),
    ("txcore3-cw-line-plan", t_cw_line_plan, 400, "the CW line by the band plan: kbd-cw-line, then Region 3 (7.025 "
     "keys, 7.035 and 3.540 not) and US General (7.010 not, 7.030 keys) (needs the keyboard)"),
    ("txcore3-beacon-refused", t_beacon_refused, 150, "MSG > CW's beacon refused on 27.185 and stopped when moved there; "
     "tools/beacon's and tools/base_guard's host tests"),
    ("txcore3-net-links", t_net_links, 900, "Zello's and SVXConnect's links: keyed on 28.400 only, CB to the network "
     "only with TX outside ham bands on (the owner's accounts and voice)"),
    ("txcore3-digi-moni-muted", t_digi_moni_muted, 600, "the TX monitor silent at VOL 0, with the Mute action, under a "
     "TCI client's over, with the BT headphones' Mute speaker (the owner's ear: LOOK)"),
    ("txcore3-smartcw", t_smartcw, 900, "SmartCW: keyed and paddles modes decoded, its PTT and practice mode nothing, "
     "let go on a mode change, one keyer at a time; tools/smartcw (the owner's)"),
]

# (name, fn(o, n), est s, role ({n} the radio, {o} the other), what): one test per radio
EACH = [
    ("txcore3-cwtrainer-rx", t_cwtrainer_rx, 420, "{n} keyed at 0 W (train), {o} RX (its 0.1 W carrier on the cable "
     "when no WWV reads)", "the CW Trainer's receiver: the meter (or the spectrum under the other radio's carrier) down "
     "with RF gain 80 kept, 70 applied, back closed and after a restart; 0 W in every key mode"),
    ("txcore3-swr-protect", t_swr_protect, 400, "{n} TX 0.1 W into the owner's mismatched load, {o} RX", "SWR protection "
     "2.0, Off, 1.5, 5.0 into a mismatched load, nothing locked, TUNE stands aside; tools/tune"),
    ("txcore3-base-hold", t_base_hold, 600, "{n} keyed by the owner at 0 W on 27.185 (the hold), then TX 0.1 W on "
     "28.400, {o} RX", "the base held on 27.185 for the mic's PTT, VOX and the KEY jack; the hold gone with a CAT QSY"),
    ("txcore3-atu-giveup", t_atu_giveup, 600, "{n} TX (the owner's ATU tunes into a dummy load and a mismatched one), "
     "{o} RX", "the tuner ends in receive into both loads, its words, CAT and TCI say receive"),
]

# (name, fn(o), est s, role, what)
SINGLES = [
    ("txcore3-iambic-default", t_iambic_default, 300, "both RX (each GUI restarted twice, planned)", "KEY Iambic B with "
     "no row in params.db, nothing written for it; tools/iambic_default"),
    ("txcore3-cwkbd-open", lambda o: t_cwkbd(o), 240, "both RX (nothing keyed: USB)", "the CW Keyboard by APP and APP's "
     "long press, its speed by the MFK (TCI and its head the same, 5-50)"),
    ("txcore3-cwkbd-arrows", lambda o: t_cwkbd(o, arrows=True), 300, "both RX (nothing keyed: USB)", "the CW Keyboard "
     "with the keyboard's arrows setting the speed too (needs the keyboard)"),
    ("txcore3-cw-msg-web", t_cw_msg_web, 240, "both RX", "the web's CW messages added, edited, refused, deleted; MSG > CW "
     "showing each"),
    ("txcore3-comp-ratio", t_comp_ratio, 400, "X6200 TX (its mic, 0.1 W), X6100 RX (its speaker plays; the X6100 "
     "keyed only on a base with a compressor)", "Comp: none on Xiegu's X6100 base; the X6200's 1:1-8:1 on the MFK and "
     "its three levels over the air"),
    ("txcore3-test-base x6100", t_test_base, 200, "X6100 RX (its GUI restarted, planned)", "the X6100's test base "
     "recognised, its start settings, resent after a reset (tools/test_base; needs that base)"),
    ("txcore3-knob-atu-step", t_knob_atu_step, 400, "both RX (the ATU switched, never tuned)", "AGC, PRE, ATT, ATU and "
     "Step on a knob, stopping at their ends"),
    ("txcore3-lock-restart x6100", t_lock_restart, 240, "both RX (the X6100's base and GUI restarted, planned)",
     "LOCK held: let go no restart; held on the countdown and the restart (owner_ok_lock_restart, on its supply)"),
    ("txcore3-handmic-f-keys", t_handmic_f, 120, "both RX", "the hand mic's F1 (step up, held down) and F2 (NR, held "
     "NB) by hkey"),
    ("txcore3-handmic-owner", t_handmic_owner, 1200, "both RX; the X6100's tuner tunes once (the owner's TUNER held, "
     "owner_ok_atu_tune)", "the hand mics' keys with the owner: F1-F3, XFC, SPCH, FIL, TUNER, GENE, NW, the X6100 "
     "mic on the X6200"),
    ("txcore3-band-keys", lambda o: t_band_keys(o), 300, "both RX (each radio its own band list, declared)", "BAND keys, "
     "set band, the hand mic's UP/DOWN held, the walkie's Band +/-: through the band list"),
    ("txcore3-band-keys-kbd", lambda o: t_band_keys(o, kbd=True), 360, "both RX (each radio its own band list, "
     "declared)", "the same with the keyboard's CapsLock+Up/Down (needs the keyboard)"),
    ("txcore3-band-default-wr12", t_band_default_wr12, 300, "both RX", "bands with no mode saved, the WR12's 2 m in NFM "
     "(needs the WR12)"),
    ("txcore3-band-last-freq", t_band_last_freq, 240, "both RX (declared: each band's memory)", "each band's last "
     "frequency; one saved outside its band opens at its start, the keys go on from there (#168)"),
    ("txcore3-mouse", t_mouse, 900, "both RX; the owner's paddle keyed at 0 W (train)", "the mouse: kbd-mouse, the "
     "arrow, middle, drag, long press; a mouse-type paddle stays the paddle (the keyboard and the owner)"),
    ("txcore3-trainer-table x6200", t_trainer_table, 400, "X6200 keyed at 0 W (train) by the owner's paddle, X6100 RX",
     "the X6200's table open for its trainer on 9.500 (its sidetone decoded), shut on 100.000 (owner_ok_trainer_oob)"),
    ("txcore3-no-base-data", t_no_base_data, 300, "each in turn, keyed at 0 W if not refused (the Sentry's hold)",
     "right after a GUI restart: PTT, TUNE, cwsend, rigctl, TCI refused for no data from the base; tools/base_guard"),
    ("txcore3-qrss3", t_qrss3, 400, "both, one at a time (TX 0.1 W only if a refusal went missing)", "QRSS3 refused "
     "with its words, also outside the TX ranges (South Korea on 80 m)"),
    ("txcore3-smeter-att x6200", t_smeter_att, 400, "X6200 RX (the owner pulls its supply)", "the X6200's two ATT "
     "figures: tools/smeter_att, 20 m's rows, the meter's step at the pull and back at the plug"),
    ("txcore3-sdr-table", t_sdr_table, 300, "both RX (a test daemon's transmitter is a file)", "the SDR transmitters' "
     "table: G WALKIE (TX outside ham bands on, the own list), the daemon's five bands (needs a HackRF or bladeRF)"),
    ("txcore3-digi-level x6200", t_digi_level, 400, "X6200 TX 0.5 W (a 0.1 W path proof first), X6100 RX", "the X6200's "
     "FT8 level by the power over six CQs at 0.5 W, never creeping up; tools/txlevel"),
    ("txcore3-cw-keyer", t_cw_keyer, 400, "both TX, one at a time (0.1 W)", "KEY 1:2 and 2:2 set and read back (TCI's "
     "speed, kt, Volume's top), the keyer at 25 WPM decoded both ways"),
    ("txcore3-tinymidi", t_tinymidi, 1200, "each in turn keyed by the owner at 0 W (train) and 0.1 W, the other RX",
     "the TinyMIDI: paddle-tinymidi, every KEY mode, Train off and on (the owner's)"),
    ("txcore3-usb-midi", t_usb_midi, 900, "each in turn keyed at 0 W (train) by the owner, the other RX", "a USB MIDI "
     "paddle: taken, decoded; the first device kept beside a second (the owner's)"),
    ("txcore3-usb-serial", t_usb_serial, 900, "each in turn keyed at 0 W (train) by the owner, the other RX", "a USB "
     "serial paddle: none of the radio's own ports (nor the WR12) taken; off by default, taken, decoded (the owner's)"),
    ("txcore3-cwtrainer-modes", t_cwtrainer_modes, 1200, "each in turn keyed at 0 W (train) by the owner, the other RX",
     "the trainer's KEY modes, the X6200's sideswiper, Manual's dit only, QSK's tail (the owner's)"),
    ("txcore3-wr12-setup x6200", t_wr12_setup, 300, "both RX", "the WR12 found and set up, unplugged and back; "
     "tools/wr12 (needs the WR12 and the owner)"),
    ("txcore3-wr12-receive x6200", t_wr12_receive, 400, "both RX (the HackRF sends into the X6200)", "2 m through the "
     "WR12: the dial everywhere, RIT the HF way, the VFO in use, off and unplugged (the WR12, the HackRF, the owner)"),
    ("txcore3-wr12-inhibit x6200", t_wr12_inhibit, 200, "X6200 RX (every way refused, the Sentry's hold on)", "the WR12 "
     "receiving: PTT, TUNE, cwsend, TCI refused, said, the base's table shut; tools/radio_wr12 (needs the WR12)"),
    ("txcore3-swrscan", t_swrscan, 1500, "each in turn TX (the owner's SWR scan, TUNE 0.1 W), the other RX", "the SWR "
     "scan: swrscan on both, swrscan-axis, Run refused while tuning (the owner's)"),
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
