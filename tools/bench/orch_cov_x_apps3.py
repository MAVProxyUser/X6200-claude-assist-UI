"""The third wave, apps (group apps3, 2026-11-28): the apps' features no orc test covered (their earlier results came
from the 1:1 suite's cover_c batch, which the orc does not run) or covered only in part: the squelch an app opens,
FT8/FT4/FT2's dials, WSJT-X UDP, GhostNet on the web, WeFax's VOL knob and Save/Clear, RADE, PSK/Olivia/JTTY (their
dials, macros, Log QSO), the DX Cluster's Band/All and Order, Field Ops, Propagation's beacons, Birdie Cal, On the Air,
Time Signal, Channels, CB, JS8 (its opening, its queries, APRS, Translate), WSPR's TX % and TX next, NavTex, SSTV,
Winlink's files and Bluetooth CAT. Each test confirms its features whole (COVERS), written against features.json's
how_to_confirm, the code in src/ and docs/MANUAL.md; suite_cover_c.py's checks were read and their logic ported here,
never imported.

orch.py imports this module and sets H to itself (its Orch, over(), owner_gate, in_parallel, alike, A, B, W, TEST_CALLS);
tests() gives the Test rows and COVERS the features each covers (keyed by the test's name without its direction).
Every test:
  - works both radios alike through the remote (both at once where nothing is sent; keys only in a window the test has
    read, orch_cov_apps.press/fkeys), its judge the radio's own state, its message box (msg lines), its settings (cfg?,
    params.db read-only), its files over SSH and its web API; OCR of a cropped picture only where nothing else shows it;
  - keeps what it changes and puts it back: settings by cfg (as found), files byte for byte (orch_cov_apps.file_kept),
    an app's own state stepped back through the app, a GUI restart only by orch_cov_apps.gui_restart (planned);
  - transmits only where its role says TX: one radio at a time at 0.1 W (RADE's own 0.5 W where its feature is that
    power) through the bench's session/over helpers and their gates, amateur bands only; CB and GMRS receive only,
    always; never the ATU's tune; test calls Q<digit>TST;
  - waits on the owner (H.owner_gate) before anything that needs them: NOT RUN, never missing;
  - ends with every app closed and both radios on the Sentry's page A on the last frequency.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import wave

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets it)

F_TEST = 14200000               # the bench's usual 20 m phone dial
USB, USBD, LSB, CW, AM, NFM = 2, 3, 0, 4, 6, 7
MODE_NAME = {0: "LSB", 1: "LSB-D", 2: "USB", 3: "USB-D", 4: "CW", 5: "CW-R", 6: "AM", 7: "NFM", 8: "SAM", 9: "WFM"}
APP_FREQS = "/mnt/app_freqs"    # where each digital app opens again (app_window.c): "<app> <Hz> <mode>" a line
TEST_CALL = "Q9TST"             # the QSOs the tests log (taken out of the logs again)


# ======== shared ========

def _mod(name):
    """Another committed bench module, its H set to the running orc's when orch.py has not (yet) done so"""
    m = __import__(name)
    if getattr(m, "H", 0) is None:
        m.H = H
    return m


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _err(e, res):
    """A refusal as the test's fail; the owner's gate (NOT RUN, never a fail) goes on up to the run"""
    if str(e).startswith("needs the owner's word"):
        raise e
    return False, str(e), res


def _until(fn, secs, every=0.5):
    """fn()'s first true answer within secs, else its last"""
    end = time.time() + secs
    got = None
    while True:
        got = fn()
        if got or time.time() >= end:
            return got
        time.sleep(every)


def _db(r, names):
    """{name: value} of r's params.db rows among names (no row: the GUI's default), read only"""
    q = "select name||'='||val from params where name in (" + ",".join(f"'{n}'" for n in names) + ")"
    out = oa.ssh(r, f'sqlite3 -readonly -cmd ".timeout 3000" /mnt/params.db "{q}" 2>/dev/null; true')
    return dict(x.split("=", 1) for x in out.splitlines() if "=" in x)


def _rows_back(r, before, defaults):
    """After an app's own settings were stepped back through the app: each row as it was. A row the round trip wrote
    where there was none (the GUI writes a value set back to its default as a row) is taken out when it holds the
    default it stood for (defaults: {name: {values}}): the GUI reads no row as that default and never reads params.db
    while it runs. Returns what is not as found"""
    time.sleep(bench.DB_SETTLE_S + 0.5)
    now = _db(r, list(defaults))
    bad = []
    for n, vals in defaults.items():
        if n in before:
            if now.get(n) != before[n]:
                bad.append(f"{n} {now.get(n)} (was {before[n]})")
        elif n in now:
            if now[n] not in {str(v) for v in vals}:
                bad.append(f"{n} {now[n]} (no row before)")
            else:
                oa.ssh(r, f"sqlite3 -cmd '.timeout 3000' /mnt/params.db \"delete from params where name='{n}' and "
                          f"val='{now[n]}'\"; true")
    return bad


def _app_mem(o, lines):
    """The same lines ("<app> <Hz> <mode>") in both radios' /mnt/app_freqs (the caller keeps the file aside): each app
    named then opens on the same dial on both (its own memory, else its band's dial)"""
    for r in o.r.values():
        for ln in lines:
            name = ln.split()[0]
            oa.ssh(r, f"touch {APP_FREQS}; grep -v '^{name} ' {APP_FREQS} > {APP_FREQS}.bench; "
                      f"echo '{ln}' >> {APP_FREQS}.bench; mv {APP_FREQS}.bench {APP_FREQS}")


@contextlib.contextmanager
def _kept_both(o, *paths):
    """Both radios' files kept aside, put back byte for byte after (oa.file_kept on each)"""
    with contextlib.ExitStack() as ex:
        for r in o.r.values():
            ex.enter_context(oa.file_kept(r, *paths))
        yield


@contextlib.contextmanager
def _cfg_both(o, values):
    """Settings set on both through cfg (read back), put back as found after"""
    with contextlib.ExitStack() as ex:
        for r in o.r.values():
            ex.enter_context(oa.cfg_kept(r, values))
        yield


def _st(r, k, dflt=-1):
    try:
        return int(r.state.get(k, dflt))
    except (TypeError, ValueError):
        return dflt


def _fm(r):
    return _st(r, "freq", 0), _st(r, "mode")


def _changes(o):
    """A change to both radios under way (the guard looks away; the caller compares them after)"""
    @contextlib.contextmanager
    def cm():
        o.changing += 1
        try:
            yield
        finally:
            o.changing -= 1
    return cm()


def _each(o, fn, wait=90):
    """fn(name, radio) on both at once as one change, then both compared on their dial and mode"""
    with _changes(o):
        got = oa.each(o, fn, wait=wait)
    H.alike(o, ("freq", "mode"))
    return got


def _moved(r, before, key="freq", limit=5.0, quiet=0.8):
    """r's state[key] after a press or a turn that should move it: the change waited for (the X6200's state can come
    2-3 s late over its WiFi), then settled; unchanged after limit: as it is"""
    try:
        r.wait(f"{key} moved from {before}", lambda: r.state.get(key) != before, limit)
    except Refused:
        pass
    return oa.settled(r, key=key, quiet=quiet)


def _find_label(r, pattern, names, pages=7):
    """The F key whose button matches pattern, the app's pages stepped by F1 (its page key, '(...)') till it shows; the
    key, or Refused (nothing else is pressed)"""
    for _ in range(pages + 1):
        k = oa.fkey_of(r, pattern)
        if k:
            return k
        if not oa.fkeys(r)[0][0].startswith("("):
            break
        oa.press(r, "F1", names, rest=0.6)
    raise Refused(f"{r.name}: no button like {pattern!r} on its pages ({[oa.flat(t) for t in oa.fkeys(r)[0]]})")


def _label_of(r, pattern):
    """The text of the button like pattern on the page shown, '' when none"""
    for t in oa.fkeys(r)[0]:
        if re.search(pattern, oa.flat(t), re.I):
            return oa.flat(t)
    return ""


def _list_pick(o, r, names, button, steps, said):
    """An app's frequency list (freq_list.c: it opens on the dial's row) opened by its button, the MFK steps rows and
    its press tunes that row ('NAME 7171.0 kHz' said): (the message, the dial, the mode). A row not said is picked once
    more (the list opens on the dial's row again: the same steps); a row said elsewhere than the dial is waited for, up
    to 5 s: a band change can come after the message (12-07: SSTV's walk, the X6100 still on 24.975 1.3 s after the
    X6200 was on 28.680, read after a 0.8 s quiet)"""
    for k in range(2):
        f0 = r.state.get("freq")
        key = _find_label(r, button, names)
        oa.press(r, key, names, rest=1.2)
        t0 = time.time()
        if steps:
            oa.turn(r, "mfk", steps, names, rest=0.8)
        oa.press(r, "MFK", names, rest=0.6)
        try:
            msg = oa.wait_msg(r, t0, said, 5)
            break
        except Refused as e:
            if k:
                raise
            o.st.ev(f"{r.name}: {e}: the list's row picked again", "radio")
            oa.settled(r, quiet=0.8)
    m = re.search(r"(\d+(?:\.\d+)?) kHz", msg)
    if m and f0 is not None and abs(float(m.group(1)) * 1000 - int(f0)) > 1500:
        f = _moved(r, f0, limit=5.0)
    else:
        f = oa.settled(r, quiet=0.8)
    return msg, f, _st(r, "mode")


def _open_app(o, action, names, secs=12.0):
    """App ACTION opened on both (from the Sentry's A), its window one of names on each (Olivia or Contestia, PSK31 or
    PSK63), as one change"""
    def one(n, r):
        r.take_control()
        if r.state.get("pg") != "A" and (r.state.get("win") or "Sentry") == "Sentry":
            bench.open_page(r, "A")
        r.send(f"open {action}")
        r.wait(f"the window {names}", lambda: oa.win(r) in names, secs)
        bench.settled(r, still=1.0, timeout=5.0)
        return oa.win(r)
    with _changes(o):
        got = H.in_parallel(o, one, wait=secs + 15)
    H.alike(o, ("freq", "mode"))
    return got


def _me(r):
    """This computer's IPv4 address as the radio sees it (its SSH session's client)"""
    me = oa.ssh(r, "echo ${SSH_CLIENT%% *}").strip()
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", me):
        raise Refused(f"{r.name}: this computer's address as the radio sees it not known ({me!r})")
    return me


def _day_log(r):
    """(the day's ADIF path on r, existed before) by the radio's own UTC date"""
    day = oa.ssh(r, "date -u +%Y%m%d").strip()
    path = f"/mnt/field/logs/{day}.adi"
    had = oa.ssh(r, f"[ -f {path} ] && echo yes || echo no").strip() == "yes"
    return path, had


LOG_CLEAN = r"""
p={p}; [ -f "$p" ] || exit 0
python3 - "$p" {calls} <<'PY'
import re, sys
p, calls = sys.argv[1], [c.upper() for c in sys.argv[2:]]
s = open(p, encoding="utf-8", errors="replace").read()
head, sep, body = s.partition("<eoh>") if "<eoh>" in s.lower() else ("", "", s)
if not sep:
    m = re.search(r"<eoh>", s, re.I)
    if m:
        head, sep, body = s[:m.start()], s[m.start():m.end()], s[m.end():]
recs = re.split(r"(<eor>)", body, flags=re.I)
keep = "".join(a + b for a, b in zip(recs[0::2], recs[1::2] + [""])
               if not any(f"<CALL:{{len(c)}}>{{c}}" in a.upper() for c in calls))
open(p + ".bench", "w").write(head + sep + keep)
PY
mv "$p.bench" "$p"
"""


def _log_clean(r, path, had, calls=(TEST_CALL,)):
    """The test's QSOs out of r's log again (the file gone when the test made it); the calls left in it"""
    if not had:
        oa.ssh(r, f"rm -f {path}; true")
        return 0
    oa.ssh(r, LOG_CLEAN.format(p=path, calls=" ".join(calls)))
    text = oa.ssh(r, f"cat {path} 2>/dev/null; true").upper()
    return sum(text.count(f"<CALL:{len(c)}>{c.upper()}") for c in calls)


def _adif_calls(r, path, call=TEST_CALL):
    return [x for x in oa._adif(r, path) if x.get("CALL", "").upper() == call]


def _quiet_logs(r):
    """Refused when r's logged QSOs would leave the bench: Wavelog's upload on, a Field Ops activation running"""
    wl = oa.ssh(r, "grep -c '^enabled=1' /mnt/field/wavelog.conf 2>/dev/null; true").strip()
    if wl not in ("", "0"):
        raise Refused(f"{r.name}: Wavelog's upload is on: the test's QSOs would go to the owner's online log")
    if oa._fstate(r).get("active") == "1":
        raise Refused(f"{r.name}: a Field Ops activation is running: the test's QSOs would go into its log")


def _log_lines(r, pattern, since_line=0):
    """The GUI log's lines (from line since_line on) matching pattern"""
    out = oa.ssh(r, f"tail -n +{since_line + 1} /tmp/x6100_log.txt 2>/dev/null | grep -E {json.dumps(pattern)}; true")
    return [x for x in out.splitlines() if x.strip()]


def _log_n(r):
    try:
        return int(oa.ssh(r, "wc -l < /tmp/x6100_log.txt").strip() or 0)
    except ValueError:
        return 0


# ======== the squelch a decoder app opens (app-squelch-auto-open) ========

SQL_SAID = r"Squelch 4 opened for WeFax"


def _sql(r):
    return _st(r, "sql")


def t_squelch_hold(o):
    """Both on 14.200 USB, squelch 4: WeFax open on both: the squelch 0 and 'Squelch 4 opened for WeFax' said; closed:
    4 again. Open again, sql_held 4 written, each GUI restarted (planned) with WeFax open: back in WeFax with the
    squelch 0, closed: 4. Open once more, the squelch set to 2 meanwhile (the operator's change): closed, 2 stays. The
    squelch put back to the orc's 0 after"""
    res = {}
    kept = _kept_both(o, APP_FREQS)
    try:
        kept.__enter__()
        _app_mem(o, ["WeFax 14100000 2"])           # WeFax opens on the same dial on both
        with o.step("both on 14.200 USB, squelch 4") as s:
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB, "sql": 4})
            s.confirm(str({n: _sql(r) for n, r in _both(o)}))
        with o.step("WeFax open on both: the squelch 0, 'Squelch 4 opened for WeFax'; closed: 4") as s:
            t0 = time.time()
            oa.open_both(o, 109, "WeFax", same=False)

            def opened(n, r):
                r.wait("the squelch 0", lambda: _sql(r) == 0, 5)
                return oa.wait_msg(r, t0, SQL_SAID, 6)
            res["open"] = _each(o, opened)
            oa.close_both(o)
            for n, r in _both(o):
                r.wait("the squelch 4 again", lambda r=r: _sql(r) == 4, 5)
            s.confirm(f"{res['open']}; closed: {[_sql(r) for r in o.r.values()]}")
        with o.step("WeFax open, each GUI restarted with it open: back in WeFax, squelch 0; closed: 4") as s:
            oa.open_both(o, 109, "WeFax", same=False)
            _each(o, lambda n, r: r.wait("the squelch 0", lambda: _sql(r) == 0, 5))
            time.sleep(bench.DB_SETTLE_S + 1)         # sql_held and the place written before the restart
            held = {n: str(oa.cfg(r, "sql_held")) for n, r in _both(o)}
            if any(v != "4" for v in held.values()):
                raise Refused(f"sql_held reads {held} with WeFax open, not 4")
            back = {}
            for n, r in _both(o):
                oa.gui_restart(o, n, "the squelch an app holds kept through a restart")
                r.wait("WeFax again after the restart", lambda r=r: oa.win(r) == "WeFax", 20)
                r.wait("the squelch 0", lambda r=r: _sql(r) == 0, 6)
                back[n] = (oa.win(r), _sql(r))
            oa.close_both(o)
            for n, r in _both(o):
                r.wait("the squelch 4 given back", lambda r=r: _sql(r) == 4, 6)
            res["restart"] = back
            s.confirm(f"after the restarts {back}; closed: {[_sql(r) for r in o.r.values()]}")
        with o.step("WeFax open, the squelch set to 2 meanwhile: closed, 2 stays (yours, changed)") as s:
            oa.open_both(o, 109, "WeFax", same=False)
            _each(o, lambda n, r: r.wait("the squelch 0", lambda: _sql(r) == 0, 5))
            o.both({"sql": 2})
            oa.close_both(o)
            time.sleep(2.0)
            res["changed"] = {n: _sql(r) for n, r in _both(o)}
            if any(v != 2 for v in res["changed"].values()):
                raise Refused(f"the squelch changed to 2 in WeFax reads {res['changed']} after closing, not 2")
            s.confirm(str(res["changed"]))
        return True, (f"WeFax opened the squelch 4 on both ({res['open'][H.A]!r}) and gave it back; kept through a "
                      f"restart ({res['restart']}); a change meanwhile stays"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)
        try:
            o.both({"sql": 0})
        except Refused as e:
            o.st.ev(f"the squelch not put back to 0: {e}", "bad")
        kept.__exit__(None, None, None)


# ======== WeFax's VOL knob (wefax-vol-knob) ========

VOL_KEYS = ("vol", "sql", "rfg", "pwr", "flo", "fhi", "nr", "nb", "agc", "att", "pre")


def _snap(r, keys=VOL_KEYS):
    return {k: r.state.get(k) for k in keys}


def _diff(a, b):
    return {k: (a[k], b[k]) for k in a if a[k] != b[k]}


def t_wefax_vol(o):
    """WeFax open on both: the VOL knob turned changes the control it is on (one click up and back, the change in the
    remote's state); its press switches to choosing the control (a click then moves the choice: none of the values
    changes) and pressed again back to changing it: the next control's value moves with a click, not the first one;
    every value and the knob's control put back (the choice turned back, pressed again)"""
    res = {}
    names = ("WeFax",)
    kept = _kept_both(o, APP_FREQS)
    try:
        kept.__enter__()
        _app_mem(o, ["WeFax 14100000 2"])           # WeFax opens on the same dial on both
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        oa.open_both(o, 109, "WeFax", same=False)

        def one(n, r):
            out = {}
            a = _snap(r)
            oa.turn(r, "vol", 1, names, rest=1.2)
            b = _snap(r)
            first = _diff(a, b)
            if not first:                               # at its top: the other way
                oa.turn(r, "vol", -1, names, rest=1.2)
                b = _snap(r)
                first = _diff(a, b)
                sign = -1
            else:
                sign = 1
            if not first:
                raise Refused(f"{n}: WeFax open, the VOL knob a click either way moved nothing the remote reports")
            oa.turn(r, "vol", -sign, names, rest=1.2)
            if _snap(r) != a:
                raise Refused(f"{n}: the VOL knob's click back left {_diff(a, _snap(r))}")
            out["turn"] = {k: v for k, v in first.items()}
            oa.press(r, "VOL", names, rest=0.8)         # to choosing the control
            c0 = _snap(r)
            oa.turn(r, "vol", 1, names, rest=1.2)       # the next control chosen: no value moves
            chose = _diff(c0, _snap(r))
            oa.press(r, "VOL", names, rest=0.8)         # back to changing it
            d0 = _snap(r)
            oa.turn(r, "vol", 1, names, rest=1.2)
            d1 = _snap(r)
            second = _diff(d0, d1)
            if not second:
                oa.turn(r, "vol", -1, names, rest=1.2)
                second = _diff(d0, _snap(r))
                oa.turn(r, "vol", 1, names, rest=1.2)
            else:
                oa.turn(r, "vol", -1, names, rest=1.2)
            # the knob's control put back: choose, a click back, change again
            oa.press(r, "VOL", names, rest=0.8)
            oa.turn(r, "vol", -1, names, rest=1.2)
            oa.press(r, "VOL", names, rest=0.8)
            out.update(choosing_moved=chose, second=second, end=_diff(a, _snap(r)))
            if chose:
                raise Refused(f"{n}: choosing the control (VOL pressed) a click moved {chose}")
            if not second or set(second) == set(first):
                raise Refused(f"{n}: after the press the knob moves {second or 'nothing'}, the first control was "
                              f"{list(first)}")
            if out["end"]:
                raise Refused(f"{n}: not as found after the round: {out['end']}")
            return out
        with o.step("WeFax open on both: VOL turned, pressed, turned: another control") as s:
            res = _each(o, one, wait=120)
            s.confirm(str(res))
        return True, (f"WeFax's VOL knob on both: a click changes {list(res[H.A]['turn'])}, a press switches it to "
                      f"{list(res[H.A]['second'])}; put back"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)
        kept.__exit__(None, None, None)


# ======== FT8, FT4, FT2: the dials, the band keys, reopened where left (ft8-open-preset-freq, ft2-frequencies,
#          digi-app-reopen-last-freq) ========

FT2_DIALS = [1843000, 3568000, 5360000, 7062000, 10144000, 14084000, 18108000, 21144000, 24923000, 28184000, 50316000]
FTX_TYPE = {"FT8": 0, "FT4": 1, "FT2": 5}


def _presets(r):
    """/api/digital_modes: {type: [Hz sorted]} (FT8 0, FT4 1, JS8 2, GhostNet 3, WSPR 4, FT2 5)"""
    st, d = oa.http_json(r, "/api/digital_modes")
    if st != 200 or not isinstance(d, list):
        raise Refused(f"{r.name}: GET /api/digital_modes {st}")
    out = {}
    for x in d:
        out.setdefault(int(x["type"]), []).append(int(x["freq"]))
    return {k: sorted(v) for k, v in out.items()}


def _proto_to(o, want):
    """Both FT8 apps stepped by 'ft8 mode' till they are in want (FT8, FT4, FT2), each step read back"""
    def one(n, r):
        for _ in range(4):
            if r.state.get("app") == want:
                return want
            p = r.ft8.get("proto")
            r.send("ft8 mode")
            r.wait("the protocol stepped", lambda: r.ft8.get("proto") != p, 6)
            oa.settled(r, quiet=1.0)
        raise Refused(f"{n}: the FT8 app not in {want} ({r.state.get('app')})")
    return _each(o, one)


def _band_key(o, key, names):
    """KEY (BAND_UP/BAND_DOWN) on both in their app: each one's dial after it"""
    def one(n, r):
        f = _st(r, "freq", 0)
        oa.press(r, key, names, rest=0.3)
        return _moved(r, f)
    return _each(o, one)


def t_ft8_dials(o):
    """FT8 on both (its memory 14.074 USB-D in app_freqs, kept): 14.074 USB-D; BAND_UP: the next FT8 dial of the radio's
    own list (/api/digital_modes), closed and opened: there again (the digital apps reopen where they were left), BAND_
    DOWN back; FT4 by 'ft8 mode': on its 20 m dial, a band key to the next; FT2: 14.084, then BAND_UP through every FT2
    dial to 50.316 and BAND_DOWN back to 14.084; PSK and JS8 left on another dial reopen there too. The protocol and
    app_freqs as found after"""
    res = {}
    p0 = {}
    names = ("FT8", "FT4", "FT2")
    try:
        if any(str(_db(r, ("ft8_custom_on",)).get("ft8_custom_on")) == "1" for r in o.r.values()):
            raise Refused("FT8's own typed dial is on (the owner's): its band keys would turn it off")
        pre = {n: _presets(r) for n, r in _both(o)}
        if pre[H.A].get(0) != pre[H.B].get(0) or pre[H.A].get(5) != pre[H.B].get(5):
            raise Refused(f"the two radios' FT8/FT2 lists differ: {pre}")
        lst = pre[H.A]
        if lst.get(5) != FT2_DIALS:
            raise Refused(f"FT2's list on the web {lst.get(5)}, not the manual's {FT2_DIALS}")
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["FT8 14074000 3", "FT4 14080000 3", "FT2 14084000 3", "PSK 7070000 3", "JS8 14078000 3"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("FT8 open on both: 14.074 USB-D; BAND_UP: the next FT8 dial; closed, opened: there") as s:
                with _changes(o):
                    for r in o.r.values():
                        r.send("ft8 open")
                    for n, r in _both(o):
                        r.wait("the FT8 app", lambda r=r: r.ft8.get("open") == 1 and oa.win(r) in names, 12)
                        p0[n] = r.ft8.get("proto")
                        oa.settled(r, quiet=1.0)
                res["protocol_found"] = {n: o.r[n].state.get("app") for n in p0}
                _proto_to(o, "FT8")
                f0 = _fm(o.r[H.A])
                if f0 != (14074000, USBD):
                    raise Refused(f"FT8 opened on {f0}, not 14.074 USB-D")
                nxt = lst[0][lst[0].index(14074000) + 1]
                up = _band_key(o, "BAND_UP", names)
                if any(v != nxt for v in up.values()):
                    raise Refused(f"FT8's BAND_UP: {up}, not {nxt}")
                with _changes(o):
                    for r in o.r.values():
                        r.send("ft8 close")
                    for r in o.r.values():
                        r.wait("FT8 closed", lambda r=r: not r.ft8.get("open"), 10)
                    for r in o.r.values():
                        bench.settled(r, still=1.0)
                    for r in o.r.values():
                        r.send("ft8 open")
                    for r in o.r.values():
                        r.wait("FT8 again", lambda r=r: r.ft8.get("open") == 1, 12)
                        oa.settled(r, quiet=1.0)
                again = {n: _fm(r) for n, r in _both(o)}
                if any(v != (nxt, USBD) for v in again.values()):
                    raise Refused(f"FT8 reopened on {again}, not where it was left ({nxt} USB-D)")
                down = _band_key(o, "BAND_DOWN", names)
                res["ft8"] = {"open": f0, "up": nxt, "reopened": again[H.A], "down": down[H.A]}
                s.confirm(str(res["ft8"]))
            with o.step("FT4 by 'ft8 mode': its 20 m dial, the band key to the next of its list") as s:
                _proto_to(o, "FT4")
                f4 = oa.settled(o.r[H.A])
                if f4 not in lst.get(1, []):
                    raise Refused(f"FT4 on {f4}, not a dial of its list {lst.get(1)}")
                i = lst[1].index(f4)
                key, want = ("BAND_UP", lst[1][i + 1]) if i + 1 < len(lst[1]) else ("BAND_DOWN", lst[1][i - 1])
                got = _band_key(o, key, names)
                if any(v != want for v in got.values()):
                    raise Refused(f"FT4's {key}: {got}, not {want}")
                res["ft4"] = (f4, key, want)
                s.confirm(str(res["ft4"]))
            with o.step("FT2: 14.084, BAND_UP through every FT2 dial to 50.316, BAND_DOWN back to 14.084") as s:
                _proto_to(o, "FT2")
                with _changes(o):
                    oa.each(o, lambda n, r: bench.ft8_to_band(r, 14084000), wait=90)
                seen = [14084000]
                for want in FT2_DIALS[FT2_DIALS.index(14084000) + 1:]:
                    got = _band_key(o, "BAND_UP", names)
                    seen.append(got[H.A])
                    if any(v != want for v in got.values()):
                        raise Refused(f"FT2's BAND_UP: {got}, not {want} (seen {seen})")
                for want in reversed(FT2_DIALS[FT2_DIALS.index(14084000):-1]):
                    got = _band_key(o, "BAND_DOWN", names)
                    if any(v != want for v in got.values()):
                        raise Refused(f"FT2's BAND_DOWN: {got}, not {want}")
                res["ft2"] = seen
                s.confirm(" ".join(f"{x / 1e6:g}" for x in seen))
            with o.step("the protocol back as found; PSK and JS8: left on another dial, reopened there") as s:
                _proto_to(o, res["protocol_found"][H.A] if res["protocol_found"][H.A] in names else "FT8")
                with _changes(o):
                    for r in o.r.values():
                        r.send("ft8 close")
                    for r in o.r.values():
                        r.wait("FT8 closed", lambda r=r: not r.ft8.get("open"), 10)
                if any(_db(r, ("js8_auto", "js8_hb")).get(k) == "1" for r in o.r.values() for k in ("js8_auto",
                                                                                                    "js8_hb")):
                    raise Refused("JS8's AUTO or HB is on (the owner's): opening it could send")
                for action, name, key in ((121, ("PSK31", "PSK63"), "BAND_UP"), (111, ("JS8",), "BAND_UP")):
                    oa.open_both(o, action, name[0][:3], same=False)
                    _each(o, lambda n, r: oa.settled(r, quiet=1.0))
                    left = _band_key(o, key, name)
                    oa.close_both(o)
                    oa.open_both(o, action, name[0][:3], same=False)
                    _each(o, lambda n, r: oa.settled(r, quiet=1.0))
                    back = {n: _st(r, "freq", 0) for n, r in _both(o)}
                    oa.close_both(o)
                    if back != left:
                        raise Refused(f"{name[0]} left on {left}, reopened on {back}")
                    res[name[0]] = back[H.A]
                s.confirm(f"PSK {res['PSK31']}, JS8 {res['JS8']}")
        return True, (f"FT8 14.074 USB-D, its band keys and reopened where left ({res['ft8']}); FT4 {res['ft4']}; "
                      f"FT2's eleven dials by BAND_UP; PSK and JS8 reopened where left"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            if r.ft8.get("open"):
                r.send("ft8 close")
        oa.home_both(o)


# ======== Time Signal: WWV in AM, F1's round and its hold, the dial given back (timesig-open-tunes-wwv,
#          timesig-f1-frequency) ========

WWV = [2500000, 5000000, 10000000, 15000000, 20000000, 25000000]
TS = ("Time Signal",)


def _close_raw(o, secs=8.0):
    """The app closed on both by the remote's close (ESC) alone, nothing set after it (bench.close_apps puts the app's
    dial back on): {name: (dial, mode)} as the closing left it"""
    with _changes(o):
        for r in o.r.values():
            r.take_control()
            r.send("close")
        for r in o.r.values():
            r.wait("the app closed", lambda r=r: not r.state.get("app") and (r.state.get("win") or "Sentry") ==
                   "Sentry", secs)
        for r in o.r.values():
            bench.settled(r, still=1.2, timeout=6.0)
    return {n: _fm(r) for n, r in _both(o)}


def t_timesig_wwv(o):
    """Time Signal on both from 14.200 USB: on a WWV frequency in AM (10 MHz after a start, else the last one used);
    F1 steps 2.5, 5, 10, 15, 20, 25 MHz and round (six presses, each read), F1 held steps back; closed by ESC: 14.200
    USB again"""
    res = {}
    try:
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        with o.step("Time Signal open on both: a WWV frequency in AM") as s:
            oa.open_both(o, 132, "Time Signal", same=False)
            got = _each(o, lambda n, r: (oa.settled(r, quiet=1.0), _st(r, "mode")))
            f0, m0 = got[H.A]
            if f0 not in WWV or m0 != AM:
                raise Refused(f"Time Signal opened on {f0} mode {MODE_NAME.get(m0, m0)}, not WWV in AM")
            res["open"] = (f0, m0, "10 MHz (the first since its start)" if f0 == 10000000 else "the last one used")
            s.confirm(str(res["open"]))
        with o.step("F1 six times: the next WWV frequency each, round to the first; F1 held: the one before") as s:
            seen, i = [], WWV.index(f0)
            for k in range(1, len(WWV) + 1):
                want = WWV[(i + k) % len(WWV)]

                def one(n, r):
                    f = _st(r, "freq", 0)
                    oa.press(r, "F1", TS, rest=0.3)
                    return _moved(r, f), _st(r, "mode")
                g = _each(o, one)
                seen.append(g[H.A][0])
                if any(v != (want, AM) for v in g.values()):
                    raise Refused(f"F1 press {k}: {g}, not {want} AM (seen {seen})")

            def held(n, r):
                f = _st(r, "freq", 0)
                oa.press(r, "F1", TS, hold=True, rest=0.3)
                return _moved(r, f)
            h = _each(o, held)
            back = WWV[(i - 1) % len(WWV)]
            if any(v != back for v in h.values()):
                raise Refused(f"F1 held from {f0}: {h}, not {back}")

            def fwd(n, r):
                f = _st(r, "freq", 0)
                oa.press(r, "F1", TS, rest=0.3)
                return _moved(r, f)
            _each(o, fwd)                               # on its first frequency again
            res["round"] = seen
            res["held"] = h[H.A]
            s.confirm(f"{[x / 1e6 for x in seen]}; held: {h[H.A] / 1e6} MHz")
        with o.step("closed by ESC: 14.200 USB again on both") as s:
            res["closed"] = _close_raw(o)
            if any(v != (F_TEST, USB) for v in res["closed"].values()):
                raise Refused(f"Time Signal closed: the dials {res['closed']}, not 14.200 USB")
            s.confirm(str(res["closed"]))
        return True, (f"Time Signal on {res['open'][0] / 1e6:g} MHz AM ({res['open'][2]}); F1's round "
                      f"{[x / 1e6 for x in res['round']]}, held back; closed: 14.200 USB"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== Field Ops opened and left (field-open-close) ========

def _pic(o, r, label):
    p = oa.shot(o, r, label)
    if not p:
        raise Refused(f"{r.name}: no picture of its screen ({label})")
    return p


def t_field_open(o):
    """Field Ops (open 118) on both from 14.200 USB, on its home screen: win 'Field Ops'; the main knob still tunes (a
    click up and back, both alike); the MFK chooses (the focus, or the tiles' picture, moves with a click and comes
    back with the click back); GEN leaves it (the Sentry back); opened again, its Radio button leaves it too"""
    res = {}
    names = oa.FIELD_NAMES
    try:
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        with o.step("Field Ops open on both, home: win 'Field Ops'") as s:
            res["home"] = oa._field_open(o)
            s.confirm(str({n: oa.win(r) for n, r in _both(o)}))
        with o.step("the main knob: a click up moves the dial, a click back puts it back, both alike") as s:
            f0 = _st(o.r[H.A], "freq", 0)

            def knob(n, r, d):
                f = _st(r, "freq", 0)
                oa.turn(r, "main", d, names, rest=0.3)
                return _moved(r, f)
            up = _each(o, lambda n, r: knob(n, r, 1))
            down = _each(o, lambda n, r: knob(n, r, -1))
            if any(v == f0 or abs(v - f0) > 10000 for v in up.values()) or any(v != f0 for v in down.values()):
                raise Refused(f"the main knob in Field Ops: {f0} -> {up} -> {down}")
            res["knob"] = (f0, up[H.A], down[H.A])
            s.confirm(str(res["knob"]))
        with o.step("the MFK chooses: the focus (or the tiles) moves with a click, back with the click back") as s:
            def mfk(n, r):
                a = _pic(o, r, "field home before the mfk")
                fa = _try_focus(r)
                oa.turn(r, "mfk", 1, names, rest=1.0)
                b = _pic(o, r, "field home mfk +1")
                fb = _try_focus(r)
                oa.turn(r, "mfk", -1, names, rest=1.0)
                c = _pic(o, r, "field home mfk back")
                fc = _try_focus(r)
                moved = oa._region_moves(a, b, (0, 60, 800, 420))
                back = oa._region_moves(a, c, (0, 60, 800, 420))
                by_focus = fa is not None and fb != fa and fc == fa
                if not by_focus and not (moved > 0.01 and back < moved / 3):
                    raise Refused(f"{n}: the MFK in Field Ops: focus {fa} -> {fb} -> {fc}; the picture moved "
                                  f"{moved:.3f}, back {back:.3f}")
                return {"focus": (fa, fb), "moved": round(moved, 3), "back": round(back, 3)}
            res["mfk"] = _each(o, mfk)
            s.confirm(str(res["mfk"]))
        with o.step("GEN on both: Field Ops left, the Sentry back") as s:
            def gen(n, r):
                oa.press(r, "GEN", names, rest=0.5)
                r.wait("Field Ops left", lambda: oa.win(r) == "Sentry", 6)
                return oa.win(r)
            res["gen"] = _each(o, gen)
            s.confirm(str(res["gen"]))
        with o.step("Field Ops again; its Radio button: left, the Sentry back") as s:
            oa._field_open(o)

            def radio(n, r):
                k = _find_label(r, r"^Radio$", names)
                oa.press(r, k, names, rest=0.5)
                r.wait("Field Ops left", lambda: oa.win(r) == "Sentry", 6)
                return k
            res["radio"] = _each(o, radio)
            s.confirm(str(res["radio"]))
        return True, (f"Field Ops on both: the main knob tunes {res['knob']}, the MFK chooses, GEN and Radio leave"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _try_focus(r):
    try:
        f = oa.focus(r)
        return (f.get("kind"), f.get("text"))
    except Refused:
        return None


# ======== Channels: an MFK press tunes a channel whole, LOCK on (channels-press-tunes) ========

CH_FILE = "/mnt/channels.json"
CH_TEST = [{"name": "BENCH C1", "frequency": 14210000, "mode": "USB", "agc": "FAST", "pre": False, "att": False},
           {"name": "BENCH C2", "frequency": 7150000, "mode": "LSB", "agc": "SLOW", "pre": True, "att": True},
           {"name": "BENCH C3", "frequency": 21300000, "mode": "AM", "agc": "AUTO", "pre": False, "att": True}]
AGC_NUM = {"OFF": 0, "SLOW": 1, "FAST": 2, "AUTO": 3}
MODE_NUM = {"LSB": 0, "LSB-D": 1, "USB": 2, "USB-D": 3, "CW": 4, "CW-R": 5, "CWR": 5, "AM": 6, "NFM": 7, "FM": 7}


def _ch_want(c):
    return (int(c["frequency"]), MODE_NUM[c["mode"]], AGC_NUM[c["agc"]], int(bool(c["pre"])), int(bool(c["att"])))


def _ch_now(r):
    return (_st(r, "freq", 0), _st(r, "mode"), _st(r, "agc"), _st(r, "pre"), _st(r, "att"))


def t_channels_press(o):
    """Both radios' channels the test's three (the file kept aside, put back byte for byte): LOCK on (set lock 1), the
    Channels window (open 124), the MFK a row down and its press: the radio on that channel whole (frequency, mode,
    AGC, PRE, ATT), the window closed, LOCK still on; then the next row the same; LOCK off after"""
    res = {}
    names = ("Channels",)
    try:
        with _kept_both(o, CH_FILE):
            doc = {"version": 1, "channels": CH_TEST}
            for r in o.r.values():
                oa.ssh(r, f"cat > {CH_FILE}.bench <<'EOF2'\n{json.dumps(doc, indent=1)}\nEOF2\nmv {CH_FILE}.bench "
                          f"{CH_FILE}")
            for n, r in _both(o):
                _until(lambda r=r: [c.get("name") for c in oa._ch_list(r)] == [c["name"] for c in CH_TEST], 10, 0.5)
                got = [c.get("name") for c in oa._ch_list(r)]
                if got != [c["name"] for c in CH_TEST]:
                    raise Refused(f"{n}: its channel list reads {got} after the test's file")
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            for r in o.r.values():
                r.take_control()
                r.send("set lock 1")
            for n, r in _both(o):
                r.wait("LOCK on", lambda r=r: _st(r, "ulock", 0) == 1, 5)
            want = [_ch_want(c) for c in CH_TEST]
            for k in (1, 2):
                with o.step(f"LOCK on: Channels, the MFK {k} row(s) on, its press: that channel whole, closed, LOCK "
                            f"still on") as s:
                    with _changes(o):
                        for r in o.r.values():
                            r.send("open 124")
                        for r in o.r.values():
                            r.wait("the Channels window", lambda r=r: oa.win(r) == "Channels", 8)
                        time.sleep(1.0)

                        def one(n, r):
                            oa.turn(r, "mfk", k, names, rest=0.8)
                            t0 = time.time()
                            oa.press(r, "MFK", names, rest=0.3)
                            r.wait("the window closed by the press", lambda: oa.win(r) != "Channels", 6)
                            bench.settled(r, still=1.0, timeout=6.0)
                            return {"at": _ch_now(r), "lock": _st(r, "ulock", 0), "win": oa.win(r),
                                    "said": oa.msgs_since(r, t0)[-1:]}
                        got = oa.each(o, one)
                    H.alike(o, ("freq", "mode"))
                    for n, g in got.items():
                        hit = [i for i, w in enumerate(want) if w == g["at"]]
                        if not hit or g["lock"] != 1:
                            raise Refused(f"{n}: after the press {g}, no channel of {want} whole, or LOCK off")
                        g["channel"] = CH_TEST[hit[0]]["name"]
                    if got[H.A]["channel"] != got[H.B]["channel"]:
                        raise Refused(f"the two tuned different channels: {got}")
                    res[k] = got
                    s.confirm(str({n: (g["channel"], g["at"], g["lock"]) for n, g in got.items()}))
            if res[1][H.A]["channel"] == res[2][H.A]["channel"]:
                raise Refused(f"one row and two rows on tuned the same channel {res[1][H.A]['channel']}")
        return True, (f"Channels with LOCK on: {res[1][H.A]['channel']} and {res[2][H.A]['channel']} tuned whole on "
                      f"both, the window closed, LOCK still on"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                if oa.win(r) == "Channels":
                    r.send("close")
                r.send("set lock 0")
                r.wait("LOCK off", lambda r=r: _st(r, "ulock", 1) == 0, 5)
            except Refused as e:
                o.st.ev(f"{r.name}: LOCK not off again: {e}", "bad")
        oa.home_both(o)


# ======== CB: open, channels, the main knob, Mode, Plan (cb-open, cb-tune-channel, cb-knob-channels, cb-mode,
#          cb-plans), receive only ========

CBN = ("CB",)
CB_STD = (26965, 26975, 26985, 27005, 27015, 27025, 27035, 27055, 27065, 27075, 27085, 27105, 27115, 27125, 27135,
          27155, 27165, 27175, 27185, 27205, 27215, 27225, 27255, 27235, 27245, 27265, 27275, 27285, 27295, 27305,
          27315, 27325, 27335, 27345, 27355, 27365, 27375, 27385, 27395, 27405)
# src/cb.c's plans in its order: name, channels, Hz from the 40, its modes (A AM, F FM, U USB, L LSB), its own first
CB_PLANS = (("Europe", 40, 0, "AFUL", "F"), ("Germany", 80, 0, "AFUL", "F"), ("UK 27/81", 40, 0, "F", "F"),
            ("USA", 40, 0, "AFUL", "A"), ("Australia", 40, 0, "AUL", "A"), ("Poland", 40, -5000, "AFUL", "A"),
            ("Band A", 40, -900000, "AFUL", "A"), ("Band B", 40, -450000, "AFUL", "A"),
            ("Band D", 40, 450000, "AFUL", "A"), ("Band E", 11, 900000, "AFUL", "A"))
CB_RADIO = {"A": AM, "F": NFM, "U": USB, "L": LSB}
CB_NAME = {"A": "AM", "F": "FM", "U": "USB", "L": "LSB"}


def _cb_freq(p, ch):
    if p == 2:
        return 27601250 + (ch - 1) * 10000
    if ch > 40:
        return 26565000 + (ch - 41) * 10000
    return CB_STD[ch - 1] * 1000 + CB_PLANS[p][2]


def _cb_mode(p, ch, want=None):
    """The letter a channel is tuned in: want where the channel takes it, else the plan's own"""
    m = "F" if p == 1 and ch > 40 else "A" if p == 4 and ch == 11 else "L" if p == 4 and ch == 16 else CB_PLANS[p][3]
    if want and want in m:
        return want
    return CB_PLANS[p][4] if CB_PLANS[p][4] in m else next(k for k in "AFUL" if k in m)


def _cb_at(p, hz, tol=1000):
    return next((ch for ch in range(1, CB_PLANS[p][1] + 1) if abs(hz - _cb_freq(p, ch)) <= tol), 0)


def _cb_tune(o, plan, ch, mode_letter, said=None):
    """Both CB windows: the MFK press tunes the selected row (whatever it is: the channel it gives tells which), then
    the MFK to channel ch and its press: ch's frequency in mode_letter, said (said: a pattern, else the usual words)"""
    def one(n, r):
        f = _st(r, "freq", 0)
        oa.press(r, "MFK", CBN, rest=0.3)
        g = _moved(r, f, limit=3.0)
        at = _cb_at(plan, g)
        if not at:
            raise Refused(f"{n}: the MFK press tuned {g}, no channel of {CB_PLANS[plan][0]}")
        t0 = time.time()
        if at != ch:
            oa.turn(r, "mfk", ch - at, CBN, rest=0.8)
            oa.press(r, "MFK", CBN, rest=0.3)
            g = _moved(r, g)
        m = oa.settled(r, key="mode", quiet=0.8)
        pat = said or rf"\b{ch}\b.*MHz\s+{CB_NAME[mode_letter]}"
        msg = oa.wait_msg(r, t0, pat, 5) if at != ch or said else None
        if g != _cb_freq(plan, ch) or m != CB_RADIO[mode_letter]:
            raise Refused(f"{n}: {CB_PLANS[plan][0]} channel {ch}: {g} mode {MODE_NAME.get(m, m)}, not "
                          f"{_cb_freq(plan, ch)} {CB_NAME[mode_letter]}")
        return g, m, msg
    return _each(o, one)


def _cb_plan_press(o, k=1):
    """Plan (F1) pressed k times on both (its label read first)"""
    def one(n, r):
        for _ in range(k):
            oa.press_if(r, "F1", r"^Plan$", CBN, rest=0.7)
        return True
    _each(o, one)


def _cb_plan_row(o):
    time.sleep(bench.DB_SETTLE_S + 0.5)
    return {n: int(_db(r, ("cb_plan",)).get("cb_plan") or 0) for n, r in _both(o)}


def t_cb(o):
    """CB on both (receive only), from 14.200 USB: open 205: win 'CB', the dial left as it was; Plan once (the plan in
    use learnt from the row it writes), round to Europe; the MFK press tunes a channel in the plan's mode, channel 19
    by the MFK and its press: 27.185 FM, said; from channel 22 the main knob steps 23 (27.255, between 22 and 24 in
    frequency), 24 (27.235) and back; Knob: Free tunes by the step, Channels again; with LOCK on the knob moves nothing;
    Mode steps Europe's FM, USB, LSB, AM, FM, the channel tuned in each; Germany's channel 50 FM whatever Mode says
    ('50: FM only'); Plan round the ten plans, channel 1 of each where the plan puts it (26.965 FM, 27.60125 UK, 26.960
    Poland, Band A-E), kept as cb_plan; ESC closes and the radio stays. Plan, Mode and Knob put back, the rows the
    round wrote taken out"""
    res = {}
    before = {n: _db(r, ("cb_plan", "cb_mode", "cb_knob")) for n, r in _both(o)}
    plans = {}
    knob = 0
    try:
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        with o.step("CB open on both: win 'CB', the dial as it was") as s:
            oa.open_both(o, 205, "CB", same=False)
            time.sleep(1.0)
            res["open"] = {n: (oa.win(r), _fm(r)) for n, r in _both(o)}
            if any(v != ("CB", (F_TEST, USB)) for v in res["open"].values()):
                raise Refused(f"CB opened: {res['open']}")
            s.confirm(str(res["open"]))
        with o.step("Plan once: the plan in use learnt from cb_plan; round to Europe on both") as s:
            _cb_plan_press(o)
            row = _cb_plan_row(o)
            for n in row:
                if not 1 <= row[n] <= len(CB_PLANS):
                    raise Refused(f"{n}: cb_plan reads {row[n]} after a Plan press")
                plans[n] = {"found": (row[n] - 2) % len(CB_PLANS), "now": row[n] - 1}
            with _changes(o):
                def to_europe(n, r):
                    for _ in range((len(CB_PLANS) - plans[n]["now"]) % len(CB_PLANS)):
                        oa.press_if(r, "F1", r"^Plan$", CBN, rest=0.7)
                    plans[n]["now"] = 0
                oa.each(o, to_europe)
            row = _cb_plan_row(o)
            if any(v != 1 for v in row.values()):
                raise Refused(f"cb_plan after the round to Europe: {row}")
            res["plans_found"] = {n: CB_PLANS[p["found"]][0] for n, p in plans.items()}
            s.confirm(f"found {res['plans_found']}; now Europe")
        with o.step("Europe: channel 19 by the MFK and its press: 27.185 FM, said") as s:
            res["ch19"] = _cb_tune(o, 0, 19, "F")
            s.confirm(str(res["ch19"]))
        with o.step("channel 22, the main knob: 23 (27.255), 24 (27.235), back to 23 and 22; FM kept") as s:
            _cb_tune(o, 0, 22, "F")
            seen = []
            for d, ch in ((1, 23), (1, 24), (-1, 23), (-1, 22)):
                def one(n, r, d=d):
                    f = _st(r, "freq", 0)
                    oa.turn(r, "main", d, CBN, rest=0.3)
                    return _moved(r, f), _st(r, "mode")
                g = _each(o, one)
                seen.append(g[H.A][0])
                if any(v != (_cb_freq(0, ch), NFM) for v in g.values()):
                    raise Refused(f"the main knob {d:+d}: {g}, not channel {ch} {_cb_freq(0, ch)} FM (seen {seen})")
            res["knob_channels"] = seen
            s.confirm(" ".join(f"{x / 1e6:.3f}" for x in seen))
        with o.step("Knob: Free: the main knob moves by the step (no channel), back; Channels again; LOCK: no move") as s:
            def free(n, r):
                lbl = _label_of(r, r"^Knob")
                if not re.search(r"Channels", lbl):
                    raise Refused(f"{n}: the Knob button reads {lbl!r}, not Channels")
                oa.press_if(r, "F3", r"^Knob", CBN, rest=0.7)
                lbl2 = _label_of(r, r"^Knob")
                f = _st(r, "freq", 0)
                oa.turn(r, "main", 1, CBN, rest=0.3)
                g = _moved(r, f)
                oa.turn(r, "main", -1, CBN, rest=0.3)
                h = _moved(r, g)
                oa.press_if(r, "F3", r"^Knob", CBN, rest=0.7)
                return {"label": (lbl, lbl2, _label_of(r, r"^Knob")), "free": (f, g, h), "step": r.state.get("step")}
            knob += 2
            res["free"] = _each(o, free)
            for n, g in res["free"].items():
                f, a, b = g["free"]
                # exactly on no channel: a 1 kHz step lands 1 kHz off one, which the 1 kHz tolerance took for it
                # (27.226 as channel 22, 12-05)
                if not re.search(r"Free", g["label"][1]) or not 0 < a - f <= 10000 or _cb_at(0, a, tol=0) or b != f:
                    raise Refused(f"{n}: Knob Free: {g}")
            for r in o.r.values():
                r.send("set lock 1")
            for r in o.r.values():
                r.wait("LOCK on", lambda r=r: _st(r, "ulock", 0) == 1, 5)

            def locked(n, r):
                f = _st(r, "freq", 0)
                oa.turn(r, "main", 1, CBN, rest=1.5)
                return f, _st(r, "freq", 0)
            res["lock"] = _each(o, locked)
            for r in o.r.values():
                r.send("set lock 0")
            for r in o.r.values():
                r.wait("LOCK off", lambda r=r: _st(r, "ulock", 1) == 0, 5)
            if any(a != b for a, b in res["lock"].values()):
                raise Refused(f"the main knob with LOCK on moved the dial: {res['lock']}")
            s.confirm(f"{res['free'][H.A]}; with LOCK: {res['lock'][H.A]}")
        with o.step("Mode: FM, USB, LSB, AM, FM on Europe's channel 22, the channel tuned in each, cb_mode kept") as s:
            seen = []
            for letter in "ULAF":
                def one(n, r):
                    m = _st(r, "mode")
                    oa.press_if(r, "F2", r"^Mode", CBN, rest=0.3)
                    return _moved(r, m, key="mode"), _label_of(r, r"^Mode")
                g = _each(o, one)
                seen.append((g[H.A][1], MODE_NAME.get(g[H.A][0])))
                if any(m != CB_RADIO[letter] or not lbl.endswith(CB_NAME[letter]) for m, lbl in g.values()):
                    raise Refused(f"Mode to {CB_NAME[letter]}: {g} (seen {seen})")
            res["modes"] = seen
            s.confirm(str(seen))
        with o.step("Plan: Germany; channel 50: FM; Mode (to USB): 'CB 50: FM only', still FM; Mode round back") as s:
            _cb_plan_press(o)
            res["ch50"] = _cb_tune(o, 1, 50, "F")

            def single(n, r):
                t0 = time.time()
                oa.press_if(r, "F2", r"^Mode", CBN, rest=1.0)
                said = oa.wait_msg(r, t0, r"\b50: FM only", 5)
                m = _st(r, "mode")
                lbl = _label_of(r, r"^Mode")
                for _ in range(3):
                    oa.press_if(r, "F2", r"^Mode", CBN, rest=0.8)
                return {"said": said, "mode": MODE_NAME.get(m), "label": lbl, "after": _label_of(r, r"^Mode")}
            res["single"] = _each(o, single)
            for n, g in res["single"].items():
                if g["mode"] != "NFM" or "USB" not in g["label"] or "FM" not in g["after"]:
                    raise Refused(f"{n}: Germany's channel 50 under Mode USB: {g}")
            s.confirm(str(res["single"]))
        with o.step("Plan round: channel 1 of each plan where it belongs, in its own mode; Europe again, cb_plan kept") as s:
            seen = {}
            for p in list(range(2, len(CB_PLANS))) + [0]:
                _cb_plan_press(o)
                g = _cb_tune(o, p, 1, CB_PLANS[p][4] if CB_PLANS[p][4] in CB_PLANS[p][3] else CB_PLANS[p][3][0])
                seen[CB_PLANS[p][0]] = g[H.A][0]
                if p in (2, 5, 0):
                    row = _cb_plan_row(o)
                    if any(v != p + 1 for v in row.values()):
                        raise Refused(f"{CB_PLANS[p][0]}: cb_plan reads {row}, not {p + 1}")
            res["plans"] = seen
            want = {"Europe": 26965000, "UK 27/81": 27601250, "Poland": 26960000}
            if any(seen.get(k) != v for k, v in want.items()):
                raise Refused(f"channel 1 by plan: {seen}")
            s.confirm(str({k: v / 1e6 for k, v in seen.items()}))
        with o.step("ESC: CB closed, the radio stays on its channel") as s:
            at = {n: _fm(r) for n, r in _both(o)}
            back_to = {n: plans[n]["found"] if not before[n].get("cb_plan") else int(before[n]["cb_plan"]) - 1
                       for n in plans}

            def put_back(n, r):
                for _ in range(back_to[n] % len(CB_PLANS)):
                    oa.press_if(r, "F1", r"^Plan$", CBN, rest=0.7)
            with _changes(o):
                oa.each(o, put_back)
            closed = _close_raw(o)
            res["closed"] = (at, closed)
            if any(closed[n] != at[n] for n in at):
                raise Refused(f"closing CB moved the radio: {at} -> {closed}")
            s.confirm(str(closed))
        return True, (f"CB on both: channel 19 {res['ch19'][H.A][0]}, the knob {res['knob_channels']}, Free, LOCK, "
                      f"Mode {res['modes']}, Germany 50 FM only, the ten plans {res['plans']}, closed in place"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in _both(o):
            try:
                if oa.win(r) == "CB" and knob % 2:
                    oa.press_if(r, "F3", r"^Knob", CBN, rest=0.7)
            except Refused:
                pass
        oa.home_both(o)
        for n, r in _both(o):
            dflt = {"cb_plan": {plans.get(n, {}).get("found", 0) + 1}, "cb_mode": {0}, "cb_knob": {1}}
            bad = _rows_back(r, before[n], dflt)
            if bad:
                o.st.ev(f"{n}: CB's settings not as found: {bad}", "bad")


# ======== the DX Cluster's Band/All and Order (cluster-band-all-toggle, cluster-order-freq-time) ========

CLN = ("Cluster",)


class _SpotFeed:
    """A DX cluster of the bench's own on this computer (orch_cov_w_system's way): 'login: ', then each spot as a
    'DX de' line, given its own time: the spots' ages differ by when they were sent"""

    def __init__(self):
        self.spots, self.logins, self.stop, self.clients = [], [], False, []
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", 0))
        self.srv.listen(4)
        self.srv.settimeout(1.0)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def spot(self, khz, call, note):
        line = f"DX de Q1TST:     {khz:7.1f}  {call:<12} {note:<30} {time.strftime('%H%M', time.gmtime())}Z\r\n"
        for c in list(self.clients):
            try:
                c.sendall(line.encode())
            except OSError:
                pass
        self.spots.append((time.time(), khz, call))

    def _client(self, c):
        try:
            c.settimeout(1.0)
            c.sendall(b"Welcome to the bench's cluster\r\nlogin: ")
            buf = b""
            while not self.stop:
                try:
                    d = c.recv(512)
                    if not d:
                        return
                    buf += d
                    if b"\n" in buf and c not in self.clients:
                        self.logins.append(buf.split(b"\n")[0].strip().decode(errors="replace"))
                        self.clients.append(c)
                except socket.timeout:
                    pass
        except OSError:
            pass
        finally:
            if c in self.clients:
                self.clients.remove(c)
            c.close()

    def _serve(self):
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._client, args=(c,), daemon=True).start()

    def close(self):
        self.stop = True
        try:
            self.srv.close()
        except OSError:
            pass


def _cluster_use(r, me, port):
    """r's cluster on the bench's own (the web Cluster page's API: a server added and used, the link on)"""
    st, ans = oa.http_json(r, "/api/cluster/servers", "POST", {"name": "benchtest", "host": me, "port": port})
    st2, conf = oa.http_json(r, "/api/cluster")
    idx = next((i for i, x in enumerate((conf or {}).get("servers", []) if isinstance(conf, dict) else [])
                if x.get("port") == port), None)
    if idx is None:
        raise Refused(f"{r.name}: the bench's cluster not added ({st} {str(ans)[:80]})")
    oa.http_json(r, f"/api/cluster/use/{idx}", "POST", {})
    oa.http_json(r, "/api/cluster/link", "POST", {"enabled": True, "login": ""})


def _words_y(path, box, calls):
    """{call: the y of the first word OCR reads as it} in box of the picture (tesseract's TSV, 3x, the light text
    turned dark): the rows' order on the screen"""
    tsv = _mod("orch_cov_p_apps")._b_tsv(path, box, psm=6, scale=3)
    out = {}
    for w in tsv:
        t = oa.squash(w.get("text", "")).replace("Q", "O")
        for c in calls:
            if c not in out and oa.squash(c).replace("Q", "O") in t:
                out[c] = w.get("y", 0)
    if len(out) < len(calls):
        out.update({c: y for c, y in _filled_rows_y(path, box, [c for c in calls if c not in out]).items()})
    return out


def _col_khz(path, box=(20, 165, 150, 395)):
    """The kHz of the list's rows in sight, top down (its frequency column, '14.290.0' and the VFO row's
    '14.290.00'), both polarities (the selected row is filled); the slashed 0 of the units may read 8"""
    from PIL import Image, ImageOps
    if not path or not os.path.exists(path):
        return []
    words = _mod("orch_cov_p_apps")._b_tsv(path, box, psm=6, scale=3)
    got = {}
    for w in words:
        m = re.search(r"(\d{1,2})[.,](\d{3})", w.get("text", ""))     # '14,258.': the .0 lost, the 0 read 8
        if m:
            y = w.get("y", 0) // 8
            got.setdefault(y, int(m.group(1)) * 1000 + int(m.group(2)))
    return [got[y] for y in sorted(got)]


def _filled_rows_y(path, box, calls):
    """{call: y} from the list's filled rows (the one selected, dark text on the theme's fill), each read alone: a
    whole list's read skips them (Q7TST in the selected row, 12-05)"""
    from PIL import Image, ImageOps
    if not path or not os.path.exists(path):
        return {}
    im = Image.open(path).convert("L")
    x0, y0, x1, y1 = box
    rows, top = [], None
    for y in range(y0, y1):
        line = sorted(im.getpixel((x, y)) for x in range(x0 + 20, x1 - 20, 4))
        filled = line[len(line) // 2] > 100
        if filled and top is None:
            top = y
        elif not filled and top is not None:
            if 15 <= y - top <= 50:
                rows.append((top, y))
            top = None
    out = {}
    tmp = f"{path}.row.png"
    try:
        for a, b in rows:
            c = im.crop((x0, a, x1, b))
            c = c.resize((c.width * 3, c.height * 3), Image.LANCZOS)
            for pic in (c, ImageOps.invert(c)):
                pic.save(tmp)
                t = oa.squash(oa.ocr(tmp, psm=7)).replace("Q", "O")
                for call in calls:
                    if call not in out and oa.squash(call).replace("Q", "O") in t:
                        out[call] = a
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return out


CL_LIST_BOX = (0, 60, 800, 420)


def t_cluster_toggles(o):
    """The DX Cluster (open 113) on both, each pointed at a cluster of the bench's own on this computer (cluster.conf
    kept aside): Q5TST spotted on 14.250, a minute later Q7TST on 14.330, both on 20 m; on 14.200: Band/All (page 1)
    reads 'Band / 20m', a press: 'Band / All' and cluster_all_bands 1, again 0; outside the ham bands (15.000) it
    reads 'Band / All' whatever the setting; Order (page 2): 'Order / Freq' -> 'Order / Time', cluster_order 1 (the
    same setting as Settings > Cluster's Newest first, cfg?), and back, the dial on 14.290 between the two: with Time
    the newest (Q7TST) listed above the older, with Freq the rows by frequency (Q5TST, the lower, above). Both
    settings as found after"""
    res = {}
    feeds = {}
    try:
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        with _kept_both(o, "/mnt/cluster.conf"), _cfg_both(o, {"cluster_all_bands": 0, "cluster_order": 0}):
            with o.step("each radio's cluster on the bench's own; Q5TST spotted, a minute later Q7TST") as s:
                for n, r in _both(o):
                    feeds[n] = _SpotFeed()
                    _cluster_use(r, _me(r), feeds[n].port)
                for n, f in feeds.items():
                    if not _until(lambda f=f: f.logins, 60, 1.0):
                        raise Refused(f"{n}: never logged in to the bench's cluster on {f.port}")
                for f in feeds.values():
                    f.spot(14250.0, "Q5TST", "BENCH OLDER")
                time.sleep(65)
                for f in feeds.values():
                    f.spot(14330.0, "Q7TST", "BENCH NEWER")
                time.sleep(5)
                s.confirm(str({n: f.logins[:1] for n, f in feeds.items()}))
            oa.open_both(o, 113, "Cluster", same=False)
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("Band/All: 'Band / 20m' -> 'Band / All' (cluster_all_bands 1) -> 'Band / 20m' (0)") as s:
                def band(n, r):
                    k = _find_label(r, r"^Band /", CLN)
                    seen = [oa._label(r, k)]
                    vals = []
                    for _ in range(2):
                        oa.press_if(r, k, r"^Band /", CLN, rest=0.8)
                        seen.append(oa._label(r, k))
                        vals.append(str(oa.cfg(r, "cluster_all_bands")))
                    return {"labels": seen, "all_bands": vals}
                res["band"] = _each(o, band)
                for n, g in res["band"].items():
                    if g["labels"] != ["Band / 20m", "Band / All", "Band / 20m"] or g["all_bands"] != ["1", "0"]:
                        raise Refused(f"{n}: Band/All: {g}")
                s.confirm(str(res["band"][H.A]))
            with o.step("outside the ham bands (15.000 USB): 'Band / All' with the setting 0; 14.200 again") as s:
                o.both({"freq": 15000000})
                time.sleep(1.5)
                res["out_of_band"] = {n: _label_of(r, r"^Band /") for n, r in _both(o)}
                o.both({"freq": F_TEST})
                if any(v != "Band / All" for v in res["out_of_band"].values()):
                    raise Refused(f"on 15.000 the button reads {res['out_of_band']}")
                s.confirm(str(res["out_of_band"]))
            with o.step("Order: 'Order / Freq' -> 'Order / Time' (cluster_order 1, the Newest first setting); the rows: "
                        "Time newest first, Freq by frequency") as s:
                o.both({"freq": 14290000})
                time.sleep(1.5)

                def order(n, r):
                    k = _find_label(r, r"^Order /", CLN)
                    l0 = oa._label(r, k)
                    p_freq = _pic(o, r, "cluster order freq")
                    oa.press_if(r, k, r"^Order /", CLN, rest=1.2)
                    l1, v1 = oa._label(r, k), str(oa.cfg(r, "cluster_order"))
                    p_time = _pic(o, r, "cluster order time")
                    oa.press_if(r, k, r"^Order /", CLN, rest=0.8)
                    l2, v2 = oa._label(r, k), str(oa.cfg(r, "cluster_order"))
                    yf = _words_y(p_freq, CL_LIST_BOX, ("Q5TST", "Q7TST"))
                    yt = _words_y(p_time, CL_LIST_BOX, ("Q5TST", "Q7TST"))
                    return {"labels": [l0, l1, l2], "order": [v1, v2], "freq_y": yf, "time_y": yt,
                            "freq_col": _col_khz(p_freq)}
                res["order"] = _each(o, order)
                for n, g in res["order"].items():
                    if g["labels"] != ["Order / Freq", "Order / Time", "Order / Freq"] or g["order"] != ["1", "0"]:
                        raise Refused(f"{n}: Order: {g}")
                    yt, yf = g["time_y"], g["freq_y"]
                    if len(yt) < 2 or yt["Q7TST"] >= yt["Q5TST"]:
                        raise Refused(f"{n}: by Time the rows read {yt}: Q7TST (the newest) not above Q5TST")
                    # Q7TST (14.330) below the rows in sight when other spots lie between the VFO and it (the
                    # activator spots, live: 12-05): the frequencies in sight rising and all under 14.330 say so
                    col = g["freq_col"]
                    rising = len(col) >= 3 and all(b >= a - 9 for a, b in zip(col, col[1:]))   # the units' 0 reads 8
                    below = "Q5TST" in yf and "Q7TST" not in yf and rising and max(col) < 14330
                    # the list held on the VFO (14.290): both test spots out of sight, above and below (12-05)
                    between = not yf and rising and min(col) > 14250 - 9 and max(col) < 14330
                    if not (below or between) and (len(yf) < 2 or yf["Q5TST"] >= yf["Q7TST"]):
                        raise Refused(f"{n}: by Freq the rows read {yf} (kHz in sight {col}): Q5TST (14.250) not above "
                                      f"Q7TST (14.330)")
                s.confirm(str(res["order"][H.A]))
        return True, (f"the Cluster's Band/All {res['band'][H.A]['labels']} and Order {res['order'][H.A]['labels']} on "
                      f"both, the shared settings flipped and put back, the rows ordered by time and by frequency"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for f in feeds.values():
            f.close()
        oa.home_both(o)


# ======== Birdie Cal: the scan, Stop, the list full, Clear, Marks + notch (birdie-scan, birdie-clear,
#          birdie-marks-notch) ========

BDN = ("Birdie Cal",)
BIRDIES = "/mnt/birdies.txt"
HAM = [(1800000, 2000000), (3500000, 4000000), (7000000, 7300000), (10100000, 10150000), (14000000, 14350000),
       (18068000, 18168000), (21000000, 21450000), (24890000, 24990000), (28000000, 29700000), (50000000, 54000000)]
BIRDIE_AT = 14101500            # the marks test's one birdie: 1.5 kHz above 14.100


def _birdies(r):
    out = oa.ssh(r, f"cat {BIRDIES} 2>/dev/null; true")
    vals = [x.strip() for x in out.splitlines() if x.strip()]
    return vals, [int(x) for x in vals if x.isdigit()]


def _birdie_file(o, lines):
    """Both radios' birdies.txt as lines, each GUI restarted (planned) to read it: the GUI reads it at its start"""
    body = "\n".join(str(int(x)) for x in lines)
    time.sleep(bench.DB_SETTLE_S)                   # the settings set before written first
    for n, r in _both(o):
        oa.gui_restart(o, n, "Birdie Cal's list read at the start", f"cat > {BIRDIES} <<'EOF3'\n{body}\nEOF3")


def _birdie_open(o):
    oa.open_both(o, 125, "Birdie Cal", same=False)
    _each(o, lambda n, r: oa.settled(r, quiet=1.0))


def _birdie_where(r, timeout=3.0):
    """Where Birdie Cal's scan is, the remote's "birdie?" ({scan, band, hz, found}): the scan tunes the receiver only,
    the dial (r.freqs) never shows it"""
    t0 = time.time()
    r.send("birdie?")
    while time.time() - t0 < timeout:
        with r.lock:
            got = [x for when, x in list(r.lines) if when >= t0 and x.startswith("birdie ")]
        if got:
            return json.loads(got[-1][len("birdie "):])
        time.sleep(0.05)
    raise Refused(f"{r.name}: no answer to 'birdie?' (a GUI from before it)")


def _scan(o, stop_after=None, limit=1200):
    """Start on both, then (stop_after s) Stop, or the scan's own end, followed by "birdie?" about each second:
    {name: {bands (HAM indexes it tuned in), names (the band rows it went through), secs (to its end), the status it
    ended with, the dial}}"""
    tuned = {n: set() for n, _ in _both(o)}
    names = {n: set() for n, _ in _both(o)}
    ended = {}
    t0 = time.time()

    def start(n, r):
        oa.press_if(r, "F1", r"^Start$", BDN, rest=0.8)
        if not _until(lambda: _label_of(r, r"^(Start|Stop)$") == "Stop", 5, 0.4):     # polled: fkeys? answers
            raise Refused(f"{n}: Start pressed, the button does not read Stop")                # outside r.lock
    with _changes(o):
        oa.each(o, start)
    try:
        with bench.apart({"freq": bench.STEPPED}, "Birdie Cal's scan steps each radio's receiver by itself, each its "
                         "own pace (the two compared once it ends)"):
            stopped = not stop_after
            while len(ended) < len(o.r):
                for n, r in _both(o):
                    if n in ended:
                        continue
                    w = _birdie_where(r)
                    if w.get("hz"):
                        tuned[n].add(int(w["hz"]))
                        names[n].add(w.get("band", ""))
                    if not w.get("scan"):
                        ended[n] = round(time.time() - t0)
                if not stopped and time.time() - t0 >= stop_after:
                    for n, r in _both(o):
                        oa.press_if(r, "F1", r"^Stop$", BDN, rest=0.5)
                    stopped = True
                if time.time() - t0 > limit:
                    raise Refused(f"{sorted(set(o.r) - set(ended))}: the scan did not end within {limit} s")
                time.sleep(0.7)
            for n, r in _both(o):
                if not _until(lambda r=r: _label_of(r, r"^(Start|Stop)$") == "Start", 10, 1.0):
                    raise Refused(f"{n}: the scan ended ('birdie?' says so), the button does not read Start")
            for r in o.r.values():
                bench.settled(r, still=1.5, timeout=10)
    finally:
        for n, r in _both(o):
            if _label_of(r, r"^(Start|Stop)$") == "Stop":
                oa.press(r, "F1", BDN, rest=0.5)
    out = {}
    for n, r in _both(o):
        bands = sorted({i for f in tuned[n] for i, (a, b) in enumerate(HAM) if a <= f <= b})
        p, txt = oa.shot_text(o, r, "birdie cal status", box=oa.WINDOW_BOX, psm=6)
        flat = " ".join(txt.split())
        # the status paragraph under the help text ("Done: 2 found, ... List full at 2048 ..."): a cut of the whole
        # window at 200 characters ended in the help and lost it (12-05)
        m = re.search(r"\b(Done|Stopped|Scanning|[0-9A-Za-z ]+: \d+ (found|new))\b.*", flat)
        out[n] = {"bands": bands, "names": sorted(names[n]), "secs": ended.get(n, round(time.time() - t0)),
                  "status": (m.group(0) if m else flat)[:300], "dial": _fm(r)}
    return out


def _band_rows(r):
    """The radio's band list as {name: (start, stop)} (params.db: the scan goes through its transmit rows)"""
    out = oa.ssh(r, "sqlite3 -readonly /mnt/params.db 'select name, start_freq, stop_freq from bands' 2>/dev/null; true")
    rows = {}
    for line in out.splitlines():
        parts = line.split("|")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            rows[parts[0]] = (int(parts[1]), int(parts[2]))
    return rows


def _band_list(r):
    """The radio's band list's rows inside the amateur bands (the scan's TX bands): their HAM indexes"""
    st, d = oa.http_json(r, "/api/bands")
    rows = d if isinstance(d, list) else []
    return sorted({i for b in rows for i, (a, z) in enumerate(HAM)
                   if int(b.get("start_freq", 0)) < z and int(b.get("stop_freq", 0)) > a})


def t_birdie(o):
    """Birdie Cal (open 125) on both, the birdies file and the Marks setting kept (the GUIs restarted to read the list
    back after): Clear, Start: the receiver steps through every amateur band of the band list, the dial given back,
    /mnt/birdies.txt written, one frequency a line, sorted, at most 2048, inside the band rows it went through (the
    remote's birdie? followed: the dial never shows the scan; the two lists compared);
    Start again and Stop 15 s in: ended at once, what was found kept; with 2046 birdies known (a test list) a scan that
    finds three or more says 'List full at 2048' and keeps 2048; Clear: the list and the file empty; Marks + notch with
    one test birdie at 14.1015: the DNF on it 1500 Hz into USB (14.100) and LSB (14.103), 1000 Hz in USB-D (14.1005),
    left alone in CW, off again and its centre given back when tuned away; the operator's own notch left as it is"""
    res = {}
    try:
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        with _kept_both(o, BIRDIES), _cfg_both(o, {"dnf": 0, "birdie_marks": 1}):
            with o.step("Clear, Start: every band of the list stepped, the dial back, the file written") as s:
                _birdie_open(o)
                for n, r in _both(o):
                    oa.press_if(r, "F2", r"^Clear$", BDN, rest=0.8)
                t_file = int(oa.ssh(o.r[H.A], "date +%s").strip() or 0)
                res["full"] = _scan(o)
                for n, r in _both(o):
                    g = res["full"][n]
                    want = _band_list(r)
                    vals, nums = _birdies(r)
                    mt = int(oa.ssh(r, f"date -r {BIRDIES} +%s 2>/dev/null || echo 0").strip() or 0)
                    rows = _band_rows(r)            # inside the rows it went through (CB A-D on the X6100 too)
                    went = [rows[k] for k in g["names"] if k in rows]
                    g.update(want=want, lines=len(vals), written=mt >= t_file - 2, sorted=nums == sorted(nums),
                             inside=bool(went) and all(any(a <= x <= b for a, b in went) for x in nums),
                             outside=[x for x in nums if not any(a <= x <= b for a, b in went)][:8])
                    g["list"] = nums
                    if set(want) - set(g["bands"]):
                        raise Refused(f"{n}: the scan did not reach the bands {sorted(set(want) - set(g['bands']))} "
                                      f"of its list ({g['bands']} of {want})")
                    if g["dial"] != (F_TEST, USB):
                        raise Refused(f"{n}: after the scan the dial {g['dial']}, not 14.200 USB")
                    if not g["written"] or len(nums) != len(vals) or not g["sorted"] or len(nums) > 2048 or \
                            not g["inside"]:
                        raise Refused(f"{n}: the birdies file: {({k: g[k] for k in ('lines', 'written', 'sorted', 'inside', 'outside')})} "
                                      f"(the scan went through {g['names']})")
                a, b = set(res["full"][H.A]["list"]), set(res["full"][H.B]["list"])
                res["compare"] = {"x6100": len(a), "x6200": len(b),
                                  "within 150 Hz": sum(1 for x in a if any(abs(x - y) <= 150 for y in b))}
                s.confirm(f"{ {n: (g['names'], g['lines'], g['secs']) for n, g in res['full'].items()} }; the lists "
                          f"compared {res['compare']}")
            with o.step("Start again, Stop 15 s in: ended at once, what was found kept") as s:
                n_before = {n: len(_birdies(r)[1]) for n, r in _both(o)}
                t1 = time.time()
                part = _scan(o, stop_after=15, limit=60)
                for n, r in _both(o):
                    vals, nums = _birdies(r)
                    part[n]["lines"] = len(nums)
                    if part[n]["secs"] > 40 or len(nums) < n_before[n]:
                        raise Refused(f"{n}: Stop after 15 s: ended {part[n]['secs']} s in, {len(nums)} birdies "
                                      f"(had {n_before[n]})")
                res["stop"] = {n: (g["secs"], g["lines"]) for n, g in part.items()}
                s.confirm(f"{res['stop']} ({time.time() - t1:.0f} s)")
            with o.step("2046 birdies known (a test list): a scan finding three or more says 'List full at 2048'") as s:
                found = {n: len(res["full"][n]["list"]) for n in o.r}
                fake = [51000000 + 200 * i for i in range(2046)]
                _birdie_file(o, fake)
                _birdie_open(o)
                full = _scan(o)
                said = {}
                for n, r in _both(o):
                    vals, nums = _birdies(r)
                    said[n] = {"status": full[n]["status"], "lines": len(nums), "found_first": found[n]}
                    if found[n] >= 3:
                        # the slashed zero reads 4 ('2448', 12-05): lookalikes
                        if not oa.ocr_alike(full[n]["status"], "List full at 2048") or len(nums) != 2048:
                            raise Refused(f"{n}: 2046 known, the scan (which found {found[n]} before): {said[n]}")
                    elif len(nums) > 2048:
                        raise Refused(f"{n}: {len(nums)} birdies kept, more than 2048")
                res["list_full"] = said
                if all(found[n] < 3 for n in o.r):
                    raise Refused(f"neither radio found three birdies with no antenna ({found}): 'List full at 2048' "
                                  f"not reachable this way")
                s.confirm(str(said))
            with o.step("Clear: the list forgotten, the file empty") as s:
                for n, r in _both(o):
                    oa.press_if(r, "F2", r"^Clear$", BDN, rest=1.5)
                time.sleep(1.5)
                res["clear"] = {n: len(_birdies(r)[0]) for n, r in _both(o)}
                if any(res["clear"].values()):
                    raise Refused(f"after Clear the birdies files hold {res['clear']} lines")
                s.confirm(str(res["clear"]))
            with o.step("Marks + notch, one birdie at 14.1015: the DNF on it in USB, LSB, USB-D; not in CW; off when "
                        "tuned away; the operator's own notch left alone") as s:
                _birdie_file(o, [BIRDIE_AT])
                for r in o.r.values():
                    bench.cfg_set(r, "birdie_marks", 2)
                c0 = {n: str(oa.cfg(r, "dnf_center")) for n, r in _both(o)}
                seen = {}

                def at(label, f, m, dnf, centre):
                    o.both({"freq": f, "mode": m})
                    for n, r in _both(o):
                        got = oa.wait_cfg(r, f"{label}: dnf {dnf}", lambda v: str(v) == str(dnf), "dnf", 6)
                        cen = str(oa.cfg(r, "dnf_center"))
                        seen[f"{label} {n}"] = (got, cen)
                        if centre is not None and cen != str(centre if centre != "was" else c0[n]):
                            raise Refused(f"{n}: {label}: the DNF centre {cen}, not {centre if centre != 'was' else c0[n]}")
                at("USB 14.100", 14100000, USB, 1, 1500)
                at("away 14.150", 14150000, USB, 0, "was")
                at("LSB 14.103", 14103000, LSB, 1, 1500)
                at("USB-D 14.1005", 14100500, USBD, 1, 1000)
                at("CW 14.100", 14100000, CW, 0, None)
                at("away again", 14150000, USB, 0, "was")
                for r in o.r.values():
                    bench.cfg_set(r, "dnf_center", 700)
                    bench.cfg_set(r, "dnf", 1)
                at("the operator's notch, onto the birdie", 14100000, USB, 1, 700)
                for r in o.r.values():
                    bench.cfg_set(r, "dnf", 0)
                    bench.cfg_set(r, "dnf_center", c0[r.name] if c0.get(r.name, "").isdigit() else 1000)
                res["notch"] = seen
                s.confirm(str(seen))
        return True, (f"Birdie Cal on both: the scan through {res['full'][H.A]['bands']} ({res['compare']}), Stop, the "
                      f"list full at 2048, Clear, Marks + notch in USB/LSB/USB-D, CW and the operator's notch left "
                      f"alone"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)
        time.sleep(bench.DB_SETTLE_S)                   # the settings put back written before the restarts
        try:                                            # the list as found read again (the file is back by now)
            for n, r in _both(o):
                oa.gui_restart(o, n, "Birdie Cal's own list read back as found")
        except (Refused, OSError, subprocess.SubprocessError) as e:
            o.st.ev(f"the GUIs not restarted for the birdies as found: {e}", "bad")
        oa.home_both(o)


# ======== On the Air: Show's round (onair-show-filter) ========

SWL_UTIL = ("navy", "naval", "air force", "usaf", "volmet", "coast guard", "military", "hfgcs", "meteo", "weather",
            "noaa", "marine", "maritime", "aero", "ldoc", "hfdl", "stanag", "fax", "army", "embassy", "diplomatic")
SWL_MARK = ("numbers", "spy ", "the buzzer", "squeaky wheel", "the pip")
SHOW = ("All", "Broadcast", "Utility", "Numbers")
SHOW_CAT = {"All": None, "Broadcast": "bc", "Utility": "util", "Numbers": "num"}
OAN = ("On the Air",)


def _swl_cat(station, lang):
    """dialog_swl.c's category of an entry: "num" (an ENIGMA designation, a marker), "util", else "bc\""""
    n, num = station, False
    if len(n) > 1 and n[0].isupper() and n[1].isdigit():
        k = 2
        while k < 4 and k < len(n) and n[k].isdigit():
            k += 1
        if k + 1 < len(n) and n[k].isalpha() and n[k + 1] == " ":
            k += 1
        num = k >= len(n) or n[k] == " "
    low = n.lower()
    if num or any(w in low for w in SWL_MARK):
        return "num"
    return "util" if lang.startswith("-") or any(w in low for w in SWL_UTIL) else "bc"


def _swl_mode(station, lang):
    return AM if _swl_cat(station, lang) == "bc" else CW if lang == "-CW" else USB


def _eibi_at(r, f):
    """[(station, language)] of the radio's broadcast list's entries on f"""
    out = oa.ssh(r, f"awk -F';' '$1+0=={f / 1000:g}' /mnt/broadcast.csv 2>/dev/null | head -40; true")
    hits = []
    for ln in out.splitlines():
        p = ln.split(";")
        if len(p) > 5:
            hits.append((p[4], p[5]))
    return hits


def t_onair_show(o):
    """On the Air (open 133) on both, from 9.600 AM: F1 Show steps All, Broadcast, Utility, Numbers and round, its
    label read each time; after each step, from 9.601 (no station there), Tune (F4) tunes only a station of the kind
    shown (its entry in /mnt/broadcast.csv, its mode by the kind), or nothing where none is on the air now; F1 held
    steps back. Show as found after (the round)"""
    res = {}
    presses = 0
    try:
        oa.page_both(o, "A")
        o.both({"freq": 9600000, "mode": AM})
        oa.open_both(o, 133, "On the Air", same=False)
        o.both({"freq": 9600000, "mode": AM})
        with o.step("Show's round on both, a Tune after each: the station tuned of the kind shown") as s:
            first = {n: _label_of(r, r"^Show") for n, r in _both(o)}
            if first[H.A] != first[H.B]:
                raise Refused(f"the two radios show different lists: {first}")
            start = next((k for k in SHOW if first[H.A].endswith(k)), None)
            if start is None:
                raise Refused(f"the Show button reads {first}")
            seen = []
            for k in range(1, 5):
                want = SHOW[(SHOW.index(start) + k) % 4]
                o.both({"freq": 9601000})

                def one(n, r):
                    oa.press_if(r, "F1", r"^Show", OAN, rest=0.8)
                    lbl = _label_of(r, r"^Show")
                    f = _st(r, "freq", 0)
                    oa.press_if(r, "F4", r"^Tune$", OAN, rest=0.3)
                    g = _moved(r, f, limit=3.0)
                    return lbl, g, _st(r, "mode")
                g = _each(o, one)
                presses += 1
                lbl, f, m = g[H.A]
                cats = {_swl_cat(st, lg) for st, lg in _eibi_at(o.r[H.A], f) if _swl_mode(st, lg) == m} \
                    if f != 9601000 else set()
                seen.append((lbl, f, MODE_NAME.get(m), sorted(cats)))
                if not lbl.endswith(want):
                    raise Refused(f"Show press {k}: the button reads {lbl!r}, not {want} (seen {seen})")
                if f != 9601000 and SHOW_CAT[want] and SHOW_CAT[want] not in cats:
                    raise Refused(f"Show {want}: Tune went to {f} {MODE_NAME.get(m)}, entries there {cats} (seen {seen})")
                if f != 9601000 and not cats:
                    raise Refused(f"Show {want}: Tune went to {f} {MODE_NAME.get(m)}, no entry of that mode there")
            res["round"] = seen
            s.confirm(str(seen))
        with o.step("F1 held: Show steps back") as s:
            def held(n, r):
                a = _label_of(r, r"^Show")
                oa.press_if(r, "F1", r"^Show", OAN, hold=True, rest=0.8)
                b = _label_of(r, r"^Show")
                oa.press_if(r, "F1", r"^Show", OAN, rest=0.8)
                return a, b, _label_of(r, r"^Show")
            h = _each(o, held)
            a, b, c = h[H.A]
            ia = next(i for i, k in enumerate(SHOW) if a.endswith(k))
            if not b.endswith(SHOW[(ia - 1) % 4]) or c != a:
                raise Refused(f"F1 held: {h}")
            res["held"] = h[H.A]
            s.confirm(str(h[H.A]))
        return True, f"On the Air's Show on both: {res['round']}; held back {res['held']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            if all(oa.win(r) == "On the Air" for r in o.r.values()):
                for _ in range((4 - presses % 4) % 4):
                    _each(o, lambda n, r: oa.press_if(r, "F1", r"^Show", OAN, rest=0.8))
        except Refused as e:
            o.st.ev(f"Show not put back: {e}", "bad")
        oa.home_both(o)


# ======== the apps' openings: JS8, NavTex, SSTV, PSK, Olivia (js8-open, navtex-open, sstv-open-freq, psk-open,
#          olivia-open) ========

def _lists(r):
    """/api/digital_modes/lists: {region, lists: {"6": [[Hz, own]...] PSK, "7" Olivia, "8" JTTY}}"""
    st, d = oa.http_json(r, "/api/digital_modes/lists")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/digital_modes/lists {st}")
    return d


def _no_js8_tx(o):
    for n, r in _both(o):
        on = [k for k, v in _db(r, ("js8_auto", "js8_hb")).items() if v == "1"]
        if on:
            raise Refused(f"{n}: JS8's {' and '.join(on)} on (the owner's): opening it could send")


def _rx_dsp_off(r):
    """The remote's 'cfg? rx_dsp_off' (1 while an app has the base's NR, NB and notches off, radio.c
    radio_set_rx_dsp_off): None from a GUI without it"""
    try:
        return str(oa.cfg(r, "rx_dsp_off", timeout=3.0))
    except Refused:
        return None


def t_js8_open(o):
    """JS8 (open 111) on both from 7.100 LSB, no memory of its own (app_freqs kept): the nearest JS8 dial (7.078 USB-D,
    of the radio's own list), the RX filter 200-3000 Hz; BAND_UP the next JS8 dial and back; NR and NB set on before:
    the settings untouched (the base gets them off: the remote's cfg? rx_dsp_off says it, a GUI hook); the power 8 W
    before: 'Power is limited to 7W' at the open (nothing keyed); closed: 7.100 LSB and the filter as before, NR/NB on.
    NR, NB and the power put back"""
    res = {}
    try:
        _no_js8_tx(o)
        pre = {n: _presets(r) for n, r in _both(o)}
        js8 = pre[H.A].get(2, [])
        if js8 != pre[H.B].get(2, []) or 7078000 not in js8:
            raise Refused(f"the JS8 dial lists: {pre[H.A].get(2)} / {pre[H.B].get(2)}")
        with _kept_both(o, APP_FREQS):
            for r in o.r.values():
                oa.ssh(r, f"[ -f {APP_FREQS} ] && sed -i '/^JS8 /d' {APP_FREQS}; true")
            oa.page_both(o, "A")
            o.both({"freq": 7100000, "mode": LSB})
            o.both({"nr": 1, "nb": 1, "pwr": 8.0})
            f_before = {n: (_st(r, "flo"), _st(r, "fhi")) for n, r in _both(o)}
            with o.step("JS8 open on both: 7.078 USB-D, 200-3000 Hz, 'Power is limited to 7W', NR/NB settings "
                        "untouched") as s:
                t0 = time.time()
                oa.open_both(o, 111, "JS8", same=False)

                def opened(n, r):
                    oa.settled(r, quiet=1.0)
                    said = oa.wait_msg(r, t0, r"Power is limited to 7 ?W", 6)
                    return {"dial": _fm(r), "filter": (_st(r, "flo"), _st(r, "fhi")), "nr": _st(r, "nr"),
                            "nb": _st(r, "nb"), "said": said, "dsp_off": _rx_dsp_off(r)}
                res["open"] = _each(o, opened)
                o.both({"pwr": H.W})
                for n, g in res["open"].items():
                    if g["dial"] != (7078000, USBD) or g["filter"] != (200, 3000) or (g["nr"], g["nb"]) != (1, 1):
                        raise Refused(f"{n}: JS8 opened with {g}")
                s.confirm(str(res["open"][H.A]))
            with o.step("BAND_UP: the next JS8 dial; BAND_DOWN: 7.078 again") as s:
                i = js8.index(7078000)
                up = _band_key(o, "BAND_UP", ("JS8",))
                down = _band_key(o, "BAND_DOWN", ("JS8",))
                if any(v != js8[i + 1] for v in up.values()) or any(v != 7078000 for v in down.values()):
                    raise Refused(f"JS8's band keys: up {up} (want {js8[i + 1]}), down {down}")
                res["band"] = (up[H.A], down[H.A])
                s.confirm(str(res["band"]))
            with o.step("closed: 7.100 LSB, the filter as before, NR/NB on") as s:
                closed = _close_raw(o)
                after = {n: {"dial": closed[n], "filter": (_st(r, "flo"), _st(r, "fhi")), "nr": _st(r, "nr"),
                             "nb": _st(r, "nb"), "dsp_off": _rx_dsp_off(r)} for n, r in _both(o)}
                res["closed"] = after
                for n, g in after.items():
                    if g["dial"] != (7100000, LSB) or g["filter"] != f_before[n] or (g["nr"], g["nb"]) != (1, 1):
                        raise Refused(f"{n}: JS8 closed: {g} (the filter was {f_before[n]})")
                s.confirm(str(after[H.A]))
        hook = {n: (res["open"][n]["dsp_off"], res["closed"][n]["dsp_off"]) for n in o.r}
        if any(v[0] is None for v in hook.values()):
            return False, ("needs a GUI hook: the remote's 'cfg? rx_dsp_off' (whether an app has the base's NR, NB and "
                           "notches off, radio_set_rx_dsp_off): all else passed (" +
                           f"{res['open'][H.A]['dial']}, 200-3000 Hz, the 7 W limit said, the band keys, closed as "
                           f"before)"), res
        if any(v != ("1", "0") for v in hook.values()):
            raise Refused(f"the base's NR/NB/notches in JS8 and after (rx_dsp_off): {hook}")
        return True, (f"JS8 on both: 7.078 USB-D, 200-3000 Hz, the base's DSP off ({hook}), 7 W said, its band keys; "
                      f"closed as before"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)
        try:
            o.both({"nr": 0, "nb": 0, "pwr": H.W})
        except Refused as e:
            o.st.ev(f"NR/NB/power not put back: {e}", "bad")


NTN = ("NavTex",)


def t_navtex_open(o):
    """NavTex (open 110) on both, its memory 518 kHz (app_freqs kept): listening on 518 kHz (the dial 1 kHz under,
    USB), its header SITOR-B 100 Bd, 'MFK: scroll'; Freq.: a row down 490 kHz ('NAVTEX 490.0 kHz', dial 489.0), again
    4209.5 ('NAVTEX HF'); Mode: DSC, its header 'DSC 100 Bd', Freq. (the DSC channels): 2187.5 kHz ('DSC 2187.5 kHz');
    Mode back to NAVTEX; closed: 14.200 USB again"""
    res = {}
    try:
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["NavTex 517000 2"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("NavTex open on both: 518 kHz (dial 517.0 USB), SITOR-B header, MFK: scroll") as s:
                oa.open_both(o, 110, "NavTex", same=False)

                def head(n, r):
                    oa.settled(r, quiet=1.0)
                    p, txt = oa.shot_text(o, r, "navtex header", box=oa.WINDOW_BOX, psm=6)
                    return {"dial": _fm(r), "app": r.state.get("app"), "sitor": oa.ocr_has(txt, "SITOR"),
                            "scroll": oa.ocr_has(txt, "MFK: scroll")}
                res["open"] = _each(o, head)
                for n, g in res["open"].items():
                    if g["dial"] != (517000, USB) or not g["sitor"] or not g["scroll"]:
                        raise Refused(f"{n}: NavTex opened: {g}")
                s.confirm(str(res["open"][H.A]))
            with o.step("Freq.: 490 kHz, then 4209.5 kHz (NAVTEX HF), each said, the dial 1 kHz under") as s:
                got = {}
                for steps, said, dial in ((1, r"NAVTEX 490\.0 kHz", 489000), (1, r"NAVTEX HF 4209\.5 kHz", 4208500)):
                    g = _each(o, lambda n, r: _list_pick(o, r, NTN, r"^Freq", steps, said))
                    if any(v[1:] != (dial, USB) for v in g.values()):
                        raise Refused(f"NavTex's Freq. {said}: {g}")
                    got[said] = g[H.A]
                res["freq"] = got
                s.confirm(str(got))
            with o.step("Mode: DSC (its header); Freq.: 2187.5 kHz; Mode: NAVTEX again") as s:
                def dsc(n, r):
                    oa.press(r, _find_label(r, r"^Mode", NTN), NTN, rest=1.0)
                    lbl = _label_of(r, r"^Mode")
                    oa.settled(r, quiet=1.0)
                    p, txt = oa.shot_text(o, r, "navtex dsc header", box=oa.WINDOW_BOX, psm=6)
                    dial = _st(r, "freq", 0)
                    chans = [2187500, 4207500, 6312000, 8414500, 12577000, 16804500]
                    at = min(range(len(chans)), key=lambda i: abs(chans[i] - 1000 - dial))
                    msg, f, m = _list_pick(o, r, NTN, r"^Freq", -at, r"DSC 2187\.5 kHz")
                    oa.press(r, _find_label(r, r"^Mode", NTN), NTN, rest=1.0)
                    return {"label": lbl, "dsc_header": oa.ocr_has(txt, "DSC"), "said": msg, "dial": (f, m),
                            "back": _label_of(r, r"^Mode")}
                res["dsc"] = _each(o, dsc)
                for n, g in res["dsc"].items():
                    if "DSC" not in g["label"] or not g["dsc_header"] or g["dial"] != (2186500, USB) or \
                            "DSC" in g["back"]:
                        raise Refused(f"{n}: NavTex's DSC: {g}")
                s.confirm(str(res["dsc"][H.A]))
            with o.step("closed: 14.200 USB again") as s:
                res["closed"] = _close_raw(o)
                if any(v != (F_TEST, USB) for v in res["closed"].values()):
                    raise Refused(f"NavTex closed: {res['closed']}")
                s.confirm(str(res["closed"]))
        return True, "NavTex on both: 518, 490, 4209.5 kHz, DSC 2187.5 kHz, the dial given back", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


SSN = ("SSTV",)
SSTV_LIST = [3735000, 3845000, 7165000, 7171000, 14230000, 14233000, 18160000, 21340000, 24975000, 28680000, 50510000]


def t_sstv_open(o):
    """SSTV (open 112) on both, its memory 14.230 USB (app_freqs kept): 14.230 USB; its Freq. list walked from 3.735 to
    50.510 row by row: each said and tuned, LSB on 80 and 40 m, USB above; the picture kept; closed: 14.200 USB"""
    res = {}
    try:
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["SSTV 14230000 2"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("SSTV open on both: 14.230 USB") as s:
                oa.open_both(o, 112, "SSTV", same=False)
                g = _each(o, lambda n, r: (oa.settled(r, quiet=1.0), _st(r, "mode")))
                if any(v != (14230000, USB) for v in g.values()):
                    raise Refused(f"SSTV opened on {g}")
                for r in o.r.values():
                    oa.shot(o, r, "sstv window")
                s.confirm(str(g[H.A]))
            with o.step("Freq.: every calling frequency in turn, LSB on 80/40 m, USB above, each said") as s:
                seen = []
                for i, f in enumerate(SSTV_LIST):
                    steps = -4 if i == 0 else 1
                    said = rf"SSTV \d+m {f // 1000}\.{f % 1000 // 100} kHz"
                    g = _each(o, lambda n, r: _list_pick(o, r, SSN, r"^Freq", steps, said))
                    want = (f, LSB if f < 10000000 else USB)
                    seen.append((f, MODE_NAME.get(g[H.A][2])))
                    if any(v[1:] != want for v in g.values()):
                        raise Refused(f"SSTV's Freq. to {f}: {g} (seen {seen})")
                res["walk"] = seen
                s.confirm(str(seen))
            with o.step("closed: 14.200 USB again") as s:
                res["closed"] = _close_raw(o)
                if any(v != (F_TEST, USB) for v in res["closed"].values()):
                    raise Refused(f"SSTV closed: {res['closed']}")
                s.confirm(str(res["closed"]))
        return True, "SSTV on both: 14.230 USB, its 11 calling frequencies (LSB below 10 MHz), the dial given back", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


PSKN = ("PSK31", "PSK63")


def t_psk_open(o):
    """PSK (open 121) on both, its memory 14.070 (app_freqs kept): 14.070 USB-D, a dial of the radio's own list; nothing
    sent for 30 s; BAND_UP the next dial of the list, BAND_DOWN back; closed: 14.200 USB again"""
    res = {}
    try:
        lst = {n: [hz for hz, _ in _lists(r).get("lists", {}).get("6", [])] for n, r in _both(o)}
        if lst[H.A] != lst[H.B] or 14070000 not in lst[H.A]:
            raise Refused(f"the PSK lists: {lst}")
        psk = lst[H.A]
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["PSK 14070000 3"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("PSK open on both: 14.070 USB-D; 30 s: nothing sent") as s:
                _open_app(o, 121, PSKN)
                g = _each(o, lambda n, r: (oa.settled(r, quiet=1.0), _st(r, "mode")))
                if any(v != (14070000, USBD) for v in g.values()):
                    raise Refused(f"PSK opened on {g}")
                t0 = time.time()
                time.sleep(30)
                sent = {n: [x for x in r.tx_hist if x[0] >= t0 and x[1]] for n, r in _both(o)}
                if any(sent.values()) or any(r.tx for r in o.r.values()):
                    raise Refused(f"PSK sent something with nothing asked: {sent}")
                res["open"] = g[H.A]
                s.confirm(f"{g[H.A]}, nothing sent in 30 s")
            with o.step("BAND_UP: the next PSK dial; BAND_DOWN back") as s:
                i = psk.index(14070000)
                up = _band_key(o, "BAND_UP", PSKN)
                down = _band_key(o, "BAND_DOWN", PSKN)
                if any(v != psk[i + 1] for v in up.values()) or any(v != 14070000 for v in down.values()):
                    raise Refused(f"PSK's band keys: up {up} (want {psk[i + 1]}), down {down}")
                res["band"] = (up[H.A], down[H.A])
                s.confirm(str(res["band"]))
            with o.step("closed: 14.200 USB again") as s:
                res["closed"] = _close_raw(o)
                if any(v != (F_TEST, USB) for v in res["closed"].values()):
                    raise Refused(f"PSK closed: {res['closed']}")
                s.confirm(str(res["closed"]))
        return True, f"PSK on both: 14.070 USB-D, nothing sent, its band keys {res['band']}, the dial given back", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


OLN = ("Olivia", "Contestia")


def t_olivia_open(o):
    """Olivia (open 122) on both, its memory 14.071 (app_freqs kept): 14.071 USB-D; BAND_DOWN its 30 m dial (10.1415)
    and back; its Mode button steps the variants round, Contestia among them ('CT' on the button, the window named
    Contestia), back to the first; closed: 14.200 USB again"""
    res = {}
    try:
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["Olivia 14071000 3"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("Olivia open on both: 14.071 USB-D; BAND_DOWN 10.1415 and back") as s:
                _open_app(o, 122, OLN)
                g = _each(o, lambda n, r: (oa.settled(r, quiet=1.0), _st(r, "mode")))
                if any(v != (14071000, USBD) for v in g.values()):
                    raise Refused(f"Olivia opened on {g}")
                down = _band_key(o, "BAND_DOWN", OLN)
                up = _band_key(o, "BAND_UP", OLN)
                if any(v != 10141500 for v in down.values()) or any(v != 14071000 for v in up.values()):
                    raise Refused(f"Olivia's band keys: down {down}, up {up}")
                res["open"] = (g[H.A], down[H.A])
                s.confirm(str(res["open"]))
            with o.step("Mode round: the variants, Contestia among them, back to the first") as s:
                def mode(n, r):
                    k = _find_label(r, r"^Mode", OLN)
                    first = oa._label(r, k)
                    seen, ct = [first], False
                    for _ in range(24):
                        oa.press_if(r, k, r"^Mode", OLN, rest=0.9)
                        lbl = oa._label(r, k)
                        seen.append(lbl)
                        if "CT " in lbl or lbl.startswith("Mode CT"):
                            ct = ct or oa.win(r) == "Contestia"
                        if lbl == first:
                            break
                    return {"first": first, "steps": len(seen) - 1, "contestia": ct, "back": seen[-1] == first,
                            "seen": seen}
                res["mode"] = _each(o, mode, wait=150)
                for n, g in res["mode"].items():
                    if not g["contestia"] or not g["back"] or g["steps"] < 2:
                        raise Refused(f"{n}: Olivia's Mode round: {g}")
                s.confirm(str({n: (g["steps"], g["contestia"]) for n, g in res["mode"].items()}))
            with o.step("closed: 14.200 USB again") as s:
                res["closed"] = _close_raw(o)
                if any(v != (F_TEST, USB) for v in res["closed"].values()):
                    raise Refused(f"Olivia closed: {res['closed']}")
                s.confirm(str(res["closed"]))
        return True, (f"Olivia on both: 14.071 USB-D, 10.1415 by BAND_DOWN, its {res['mode'][H.A]['steps']} variants "
                      f"with Contestia, the dial given back"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== the keyboard modes' dials: the band plan region, own frequencies from the web (digi-freq-band-plan,
#          digi-freq-own-web) ========

PSK40 = {1: 7040000, 2: 7070000, 3: 7035000}
OLI40 = {1: 7071000, 2: 7038500, 3: 7071000}
OLI160 = {1: 1837500, 2: 1825500, 3: 1837500}


def _psk_open_on(o, mem):
    """PSK open on both, its memory mem (the band it opens on): the dial it took"""
    _app_mem(o, [f"PSK {mem} 3"])
    _open_app(o, 121, PSKN)
    g = _each(o, lambda n, r: (oa.settled(r, quiet=1.0), _st(r, "mode")))
    return g


def t_digi_freqs(o):
    """The keyboard modes' built-in dials by the band plan's region (band_region 1, 2, 3 by cfg on both, put back):
    the web lists' region and 40 m dials (PSK 7.040 R1, 7.070 R2, 7.035 R3; Olivia 7.0385 R2 else 7.071; Olivia 160 m
    1.8255 R2 else 1.8375), PSK opened on 40 m on that dial; own frequencies from the web (PUT /api/digital_modes, on
    both): PSK 14.072 'BENCH' asked in USB and 5.3665 'BENCH60' on 60 m (no built-in one there): the lists show them,
    14.070 gone from 20 m, both rows in params.db; PSK on 20 m opens on 14.072 in USB-D (always USB-D), the band keys
    reach 60 m's 5.3665, its label said in PSK's message; deleted: the lists as before, PSK on 14.070 again"""
    res = {}
    mine = {}
    try:
        l0 = {n: _lists(r) for n, r in _both(o)}
        with _kept_both(o, APP_FREQS), _cfg_both(o, {"band_region": int(str(oa.cfg(o.r[H.A], "band_region")))}):
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            for reg in (1, 2, 3):
                with o.step(f"band_region {reg}: the 40 m and 160 m dials of PSK and Olivia; PSK opened on 40 m") as s:
                    for r in o.r.values():
                        bench.cfg_set(r, "band_region", reg)
                    time.sleep(1.5)
                    got = {}
                    for n, r in _both(o):
                        d = _lists(r)
                        ls = d.get("lists", {})
                        p40 = [hz for hz, own in ls.get("6", []) if 7000000 <= hz < 7300000 and not own]
                        o40 = [hz for hz, own in ls.get("7", []) if 7000000 <= hz < 7300000 and not own]
                        o160 = [hz for hz, own in ls.get("7", []) if 1800000 <= hz < 2000000 and not own]
                        got[n] = {"region": d.get("region"), "psk40": p40, "oli40": o40, "oli160": o160}
                        if d.get("region") != reg or p40 != [PSK40[reg]] or o40 != [OLI40[reg]] or \
                                o160 != [OLI160[reg]]:
                            raise Refused(f"{n}: region {reg}: {got[n]}")
                    g = _psk_open_on(o, 7050000)
                    oa.close_both(o)
                    if any(v != (PSK40[reg], USBD) for v in g.values()):
                        raise Refused(f"region {reg}: PSK on 40 m opened on {g}, not {PSK40[reg]} USB-D")
                    res[f"region {reg}"] = got[H.A]
                    s.confirm(str(got[H.A]))
        with _kept_both(o, APP_FREQS):
            with o.step("own PSK dials on the web: 14.072 'BENCH' (asked USB), 5.3665 'BENCH60': listed, in params.db, "
                        "14.070 gone") as s:
                for n, r in _both(o):
                    mine[n] = []
                    for label, f, m in (("BENCH", 14072000, USB), ("BENCH60", 5366500, USBD)):
                        st, d = oa.http_json(r, "/api/digital_modes", "PUT", {"label": label, "freq": f, "mode": m,
                                                                               "type": 6})
                        if st not in (200, 201):
                            raise Refused(f"{n}: PUT {label} {st}: {str(d)[:100]}")
                    st, d = oa.http_json(r, "/api/digital_modes")
                    mine[n] = [x["id"] for x in (d if isinstance(d, list) else [])
                               if x.get("type") == 6 and x.get("label") in ("BENCH", "BENCH60")]
                    ls = _lists(r).get("lists", {}).get("6", [])
                    rows = oa.ssh(r, "sqlite3 -readonly /mnt/params.db \"select label||'='||freq||'='||mode from "
                                     "digital_modes where type=6 and label like 'BENCH%'\"; true").split()
                    res[f"web {n}"] = {"ids": mine[n], "rows": rows}
                    if [14072000, 1] not in ls or [5366500, 1] not in ls or any(hz == 14070000 for hz, _ in ls) or \
                            len(rows) != 2 or len(mine[n]) != 2:
                        raise Refused(f"{n}: own dials: the list {ls}, params.db {rows}, ids {mine[n]}")
                s.confirm(str({k: v for k, v in res.items() if k.startswith("web")}))
            with o.step("PSK on 20 m: 14.072 USB-D; BAND_DOWN to 60 m's 5.3665, 'BENCH60' said") as s:
                g = _psk_open_on(o, 14070000)
                if any(v != (14072000, USBD) for v in g.values()):
                    raise Refused(f"PSK on 20 m with the own dial: {g}, not 14.072 USB-D")
                seen = []
                for _ in range(4):
                    t_key = time.time()
                    got = _band_key(o, "BAND_DOWN", PSKN)
                    seen.append(got[H.A])
                    if got[H.A] == 5366500:
                        break
                if seen[-1] != 5366500:
                    raise Refused(f"BAND_DOWN from 14.072 went {seen}, never 5.3665")
                said = {}            # PSK says a dial's label in its message ('PSK31 BENCH60  5.366 MHz'), the strip
                for n, r in _both(o):           # keeps the mode and band name
                    try:
                        said[n] = oa.wait_msg(r, t_key, r"BENCH60", 4)
                    except Refused:
                        said[n] = None
                    oa.shot(o, r, "psk own dial label")
                oa.close_both(o)
                res["own"] = {"open": g[H.A], "down": seen, "said": said}
                if not all(said.values()):
                    raise Refused(f"the own dial's label not said at the band key: {said} (its messages: "
                                  f"{ {n: oa.msgs_since(r, t_key)[-3:] for n, r in _both(o)} })")
                s.confirm(str(res["own"]))
            with o.step("deleted on the web: the lists as before, PSK on 14.070 again") as s:
                for n, r in _both(o):
                    for i in mine.get(n, []):
                        oa.http(r, f"/api/digital_modes/{i}", "DELETE")
                    mine[n] = []
                    if _lists(r).get("lists", {}).get("6") != l0[n].get("lists", {}).get("6"):
                        raise Refused(f"{n}: the PSK list after the deletes: {_lists(r).get('lists', {}).get('6')}")
                g = _psk_open_on(o, 14070000)
                oa.close_both(o)
                if any(v != (14070000, USBD) for v in g.values()):
                    raise Refused(f"PSK after the deletes: {g}")
                s.confirm(str(g[H.A]))
        return True, (f"the region's dials on both {[res[f'region {k}']['psk40'] for k in (1, 2, 3)]}; own dials from "
                      f"the web replaced 14.070, added 60 m, always USB-D, labelled; deleted: as before"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in _both(o):
            for i in mine.get(n, []):
                try:
                    oa.http(r, f"/api/digital_modes/{i}", "DELETE")
                except OSError:
                    pass
        oa.home_both(o)


# ======== the macros on the web (psk-macros-files-web) ========

MACRO_FILES = {"psk": "/mnt/psk_macros.txt", "olivia": "/mnt/olivia_macros.txt"}


def t_macros_web(o):
    """The web Macros page's API on both (the macro files kept aside, put back byte for byte): PSK's and Olivia's first
    macro renamed BENCHM (or one added when there is none): in /mnt/psk_macros.txt and /mnt/olivia_macros.txt as
    'BENCHM<tab>text'; the app opened again has a button BENCHM on its macro pages"""
    res = {}
    try:
        with _kept_both(o, *MACRO_FILES.values()):
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            for mode, action, names in (("psk", 121, PSKN), ("olivia", 122, OLN)):
                with o.step(f"{mode}: the first macro BENCHM on the web: in its file, a button in the app") as s:
                    for n, r in _both(o):
                        st, d = oa.http_json(r, f"/api/macros/{mode}")
                        if st != 200:
                            raise Refused(f"{n}: GET /api/macros/{mode} {st}")
                        ms = d.get("macros") or []
                        body = {"name": "BENCHM", "text": (ms[0]["text"] if ms else "Q9TST TEST")}
                        st, d = (oa.http_json(r, f"/api/macros/{mode}/0", "PUT", body) if ms else
                                 oa.http_json(r, f"/api/macros/{mode}", "POST", body))
                        line = oa.ssh(r, f"grep -c '^BENCHM\t' {MACRO_FILES[mode]} 2>/dev/null; true").strip()
                        if st != 200 or line != "1":
                            raise Refused(f"{n}: {mode}'s macro BENCHM: {st} {str(d)[:80]}, in the file {line!r}")
                    _open_app(o, action, names)
                    got = _each(o, lambda n, r: _find_label(r, r"^BENCHM$", names, pages=7))
                    oa.close_both(o)
                    res[mode] = got
                    s.confirm(f"BENCHM on {got}")
        return True, f"the web's macros reach the files and the apps' buttons on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== RADE: only with a listener (rade-open-requires-listener) ========

RDN = ("RADE",)


def t_rade_listener(o):
    """RADE (open 128) on both from 14.200 USB, no TCI client and no Bluetooth headphones on either: not opened, 'RADE
    needs headphones, TCI or the browser' said; with a TCI client taking the audio (audio_start) on each: RADE opens,
    its 'Speech to' row reads 'TCI / browser (1)'; closed, the client gone"""
    res = {}
    tci = {}
    try:
        for n, r in _both(o):
            p = oa.ssh(r, "echo tci=$(netstat -tn 2>/dev/null | grep -c ':50001 .*ESTABLISHED') "
                          "bt=$(pactl list sinks short 2>/dev/null | grep -c bluez) "
                          "rep=$(sqlite3 -readonly /mnt/params.db \"select val from params where name='rade_report'\")")
            d = dict(x.split("=", 1) for x in p.split() if "=" in x)
            if d.get("rep") == "1":
                raise Refused(f"{n}: RADE's Reporter is on: opening RADE would put the station on qso.freedv.org")
            if d.get("tci", "0") != "0" or d.get("bt", "0") != "0":
                raise Refused(f"{n}: a listener is there already (TCI {d.get('tci')}, headphones {d.get('bt')})")
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["RADE 14236000 2"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            with o.step("no listener: open 128 refused on both, 'RADE needs headphones, TCI or the browser'") as s:
                def refused(n, r):
                    t0 = time.time()
                    r.take_control()
                    r.send("open 128")
                    said = oa.wait_msg(r, t0, r"RADE needs headphones, TCI or the browser", 6)
                    time.sleep(1.0)
                    if oa.win(r) == "RADE" or r.state.get("app") == "RADE":
                        raise Refused(f"{n}: RADE opened with no listener")
                    return said
                res["refused"] = _each(o, refused)
                s.confirm(str(res["refused"]))
            with o.step("a TCI client with audio on each: RADE opens, 'Speech to: TCI / browser (1)'") as s:
                for n, r in _both(o):
                    tci[n] = H.tci_open(r.host)[0]
                    tci[n].send("audio_start:0;")
                time.sleep(1.5)
                oa.open_both(o, 128, "RADE", same=False)

                def speech(n, r):
                    oa.settled(r, quiet=1.0)
                    p, txt = oa.shot_text(o, r, "rade speech to", box=oa.WINDOW_BOX, psm=6)
                    row = [ln for ln in txt.splitlines() if re.search(r"peech\s+to", ln, re.I)]
                    return {"win": oa.win(r), "speech_tci": any(re.search(r"T\S{1,2}\s*/\S?\s*browser\s*\([1lI47]\)",
                                                                          ln, re.I) for ln in row),
                            "row": row[:1]}     # 'TCI / browser (1)' read 'TC! /# browser (1)' (12-05)
                res["open"] = _each(o, speech)
                for n, g in res["open"].items():
                    if g["win"] != "RADE" or not g["speech_tci"]:
                        raise Refused(f"{n}: RADE with a TCI client: {g}")
                s.confirm(str(res["open"]))
        return True, "RADE refused with no listener on both, open with a TCI client, its speech to TCI", res
    except Refused as e:
        return False, str(e), res
    finally:
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass
        for r in o.r.values():
            r.take_control()
        oa.home_both(o)


# ======== GhostNet on the web (ghostnet-web-page, ghostnet-own-net, ghostnet-regional-group, ghostnet-nets-override) ==

GN_FILES = ("/mnt/ghostnet.conf", "/mnt/ghostnet_nets.txt")


def _gn(r, body=None):
    st, d = oa.http_json(r, "/api/ghostnet", "POST" if body is not None else "GET", body)
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: {'POST' if body is not None else 'GET'} /api/ghostnet {st}: {str(d)[:100]}")
    return d


def _gn_popup(o, r, label):
    """JS8's GhostNet popup (Settings > Freq > GhostNet: nets, reminder, RTTY...) on r, its OCR text"""
    oa._js8_freq_popup(o, r)
    oa._fq_go(r, oa.FQ["GN_MORE"])
    p, txt = oa.popup_text(o, r, label)
    if not (oa.ocr_has(txt, "Reminder") or oa.ocr_has(txt, "Translate")):
        raise Refused(f"{r.name}: GhostNet's popup not on the screen ({' '.join(txt.split())[:140]!r})")
    return txt


def _gn_walk(r, want, most=45):
    """The open GhostNet popup's rows walked down with the MFK from its Reminder row, each one's text from focus?, till
    one holds want or the list ends (the same row three reads running): [texts]. The own net is a row of the week's
    schedule, below the first screenful (Wednesday's, read on a Saturday, 12-05)"""
    texts, last, same = [], None, 0
    for _ in range(most):
        f = oa.focus(r)
        t = f.get("text") or ""
        texts.append(t)
        if want.lower() in t.lower():
            break
        key = (f.get("id"), t)
        same = same + 1 if key == last else 0
        if same >= 2:
            break
        last = key
        oa.turn(r, "mfk", 1, oa.JS8_NAMES, rest=0.35)
    return texts


def t_ghostnet_web(o):
    """The web GhostNet page and its API on both (ghostnet.conf and ghostnet_nets.txt kept aside; the country setting
    put back): the page answers with its parts (UTC and local times, reminder, own net, groups, translation, messages,
    stations); the reminder changed to 20 min, in the file, and JS8 open on the radio (GhostNet's popup) shows it within
    seconds; an own net (Wednesday 21:00, 30 min, 7107 kHz JS8) listed once in the schedule with its local time and in
    the popup; department 01 with the country FR (a test value): the group @GNFRA01 (@GN + the alpha-3 + 01), in the
    popup's groups; a typed @GNTEST1 wins;
    neither (no country set, nothing typed): no regional group, the popup's groups @GHOSTNET @GSTFLASH alone; the
    image's schedule copied to /mnt/ghostnet_nets.txt with every net renamed BENCH TEST NET: the page and the popup list
    it, gone again when the file is"""
    res = {}
    try:
        _no_js8_tx(o)
        with _kept_both(o, *GN_FILES), _cfg_both(o, {"country": str(oa.cfg(o.r[H.A], "country")),
                                                     "js8_ghostnet": 0}):
            with o.step("the page and its API: nets, this week's schedule, its parts named") as s:
                for n, r in _both(o):
                    st, page = oa.http(r, "/ghostnet")
                    d = _gn(r)
                    words = [w for w in ("UTC", "Reminder", "Own net", "Group", "Translat", "Messages", "Stations")
                             if w.lower() not in page.lower()]
                    if st != 200 or not d.get("nets") or not d.get("schedule") or words:
                        raise Refused(f"{n}: the page {st}, nets {len(d.get('nets', []))}, schedule "
                                      f"{len(d.get('schedule', []))}, missing on it {words}")
                    res[f"page {n}"] = (len(d["nets"]), len(d["schedule"]), d.get("zone"))
                s.confirm(str({k: v for k, v in res.items() if k.startswith("page")}))
            with o.step("reminder 20 min, an own net, department 01: in the file and the API") as s:
                own = {"own_on": True, "own_name": "BENCH NET", "own_day": 3, "own_time": "21:00", "own_min": 30,
                       "own_khz": 7107, "own_mode": "JS8"}
                for r in o.r.values():          # a test country (put back after): the group needs one, and the
                    bench.cfg_set(r, "country", "FR")       # radios may have none set
                time.sleep(bench.DB_SETTLE_S + 0.5)         # the page reads params.db
                for n, r in _both(o):
                    _gn(r, {"remind_min": 20})
                    d = _gn(r, own)
                    d = _gn(r, {"dept": "01", "region": ""})
                    conf = oa.ssh(r, "cat /mnt/ghostnet.conf 2>/dev/null; true")
                    rows = [w for w in d.get("schedule", []) if w.get("net") == "OWN"]
                    gen = d.get("region", "")
                    res[f"conf {n}"] = {"remind": "remind_min=20" in conf, "own": rows[:1], "region": gen}
                    if "remind_min=20" not in conf or len(rows) != 1 or rows[0].get("name") != "BENCH NET" or \
                            rows[0].get("khz") != 7107 or gen != "@GNFRA01":
                        raise Refused(f"{n}: {res[f'conf {n}']} (region why {d.get('region_why')!r})")
                s.confirm(str({k: v for k, v in res.items() if k.startswith("conf")}))
            with o.step("JS8 open, GhostNet's popup: 20 min, BENCH NET, the regional group") as s:
                oa._js8_open(o, 7078000)

                def popup(n, r):
                    # the group from the picture (its heading is a note, no focus), lookalikes allowed; the reminder
                    # and the own net from the rows' own texts (focus?): the own net is further down the list
                    txt = _gn_popup(o, r, "ghostnet popup after the web")
                    rows = _gn_walk(r, "BENCH NET")
                    return {"20 min": any("Reminder 20 min" in t for t in rows[:1]) or oa.ocr_has(txt, "20 min"),
                            "own": any("BENCH NET" in t for t in rows),
                            "group": oa.ocr_alike(txt, res[f"conf {n}"]["region"])}
                with _changes(o):
                    res["popup"] = oa.each(o, popup, wait=120)
                for n, g in res["popup"].items():
                    if not all(g.values()):
                        raise Refused(f"{n}: GhostNet's popup after the web's changes: {g}")
                oa.close_both(o)
                s.confirm(str(res["popup"]))
            with o.step("a typed @GNTEST1 wins; neither (no country, nothing typed): no regional group") as s:
                for n, r in _both(o):
                    d = _gn(r, {"region": "@GNTEST1"})
                    if d.get("region") != "@GNTEST1" or d.get("region_why") != "typed here":
                        raise Refused(f"{n}: typed @GNTEST1: {d.get('region')!r} {d.get('region_why')!r}")
                    bench.cfg_set(r, "country", "")
                time.sleep(bench.DB_SETTLE_S + 0.5)
                for n, r in _both(o):
                    d = _gn(r, {"region": "", "dept": ""})
                    res[f"none {n}"] = (d.get("region"), d.get("region_why"))
                    if d.get("region") or "not known" not in str(d.get("region_why")):
                        raise Refused(f"{n}: with no country and nothing typed: {res[f'none {n}']}")
                oa._js8_open(o, 7078000)

                def bare(n, r):
                    txt = _gn_popup(o, r, "ghostnet popup no group")
                    note = re.search(r"groups\s*(.*)", " ".join(txt.split()), re.I)
                    return {"ghostnet": oa.ocr_has(txt, "@GHOSTNET"), "flash": oa.ocr_has(txt, "@GSTFLASH"),
                            "no @GN": "@GN" not in (note.group(1)[:40].replace("@GHOSTNET", "") if note else "@GN")}
                with _changes(o):
                    res["bare"] = oa.each(o, bare, wait=120)
                oa.close_both(o)
                if not all(all(g.values()) for g in res["bare"].values()):
                    raise Refused(f"the popup's groups with no regional group: {res['bare']}")
                s.confirm(str(res["bare"]))
            with o.step("/mnt/ghostnet_nets.txt (every net renamed BENCH TEST NET): the page and the popup list it; "
                        "the file gone: the built-in names again") as s:
                for n, r in _both(o):
                    oa.ssh(r, "sed 's/^net \\([A-Za-z0-9_]*\\) .*/net \\1 BENCH TEST NET/' "
                              "/usr/share/x6100/ghostnet_nets.txt > /mnt/ghostnet_nets.txt")
                    d = _gn(r)
                    named = [x for x in d.get("nets", []) if x.get("name") == "BENCH TEST NET"]
                    if not named or len(named) != len(d.get("nets", [])):
                        raise Refused(f"{n}: the page's nets with the file: {[x.get('name') for x in d.get('nets', [])]}")
                oa._js8_open(o, 7078000)
                with _changes(o):
                    shown = oa.each(o, lambda n, r: oa.ocr_has(_gn_popup(o, r, "ghostnet popup own schedule"),
                                                               "BENCH TEST NET"), wait=120)
                oa.close_both(o)
                for r in o.r.values():
                    oa.ssh(r, "rm -f /mnt/ghostnet_nets.txt")
                back = {n: not any(x.get("name") == "BENCH TEST NET" for x in _gn(r).get("nets", []))
                        for n, r in _both(o)}
                res["nets"] = {"popup": shown, "built-in again": back}
                if not all(shown.values()) or not all(back.values()):
                    raise Refused(f"the own schedule: {res['nets']}")
                s.confirm(str(res["nets"]))
        return True, ("GhostNet's web page on both: the reminder, an own net, the regional group (typed wins, none "
                      "without a country) reach the radio's popup; an own schedule read instead of the built-in"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== WSJT-X UDP: the QSOs logged elsewhere (wsjtx-udp-other-logs), and the app's own (wsjtx-udp-app, a pair) ===

UDP_CONF = "/mnt/ft8_udp.conf"
UDP_PORT = 2237


class _UdpTap:
    """WSJT-X's UDP port on this computer: every datagram kept with when and from where"""

    def __init__(self, port=UDP_PORT):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.s.bind(("0.0.0.0", port))
        self.s.settimeout(0.2)
        self.got, self.on = [], True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while self.on:
            try:
                d, a = self.s.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            self.got.append((time.time(), a[0], d))

    def of(self, r, t0):
        """[(type, id, dial of a Status, the datagram)] from r since t0"""
        ip = oa._addr(r.host)
        out = []
        for at, src, d in list(self.got):
            if at >= t0 and src == ip and len(d) >= 16 and d[:4] == b"\xad\xbc\xcb\xda":
                typ, n = struct.unpack(">II", d[8:16])
                n = 0 if n == 0xFFFFFFFF else n
                rest = d[16 + n:]
                dial = struct.unpack(">Q", rest[:8])[0] if typ == 1 and len(rest) >= 8 else None
                out.append((typ, d[16:16 + n].decode(errors="replace"), dial, d))
        return out

    def types_with(self, r, t0, text):
        return sorted({p[0] for p in self.of(r, t0) if text.encode() in p[3]})

    def close(self):
        self.on = False
        self.s.close()


def _udp_on(r, me, on=1):
    oa.ssh(r, f"touch {UDP_CONF}; grep -q '^enabled=' {UDP_CONF} || echo enabled=1 >> {UDP_CONF}; "
              f"grep -q '^host=' {UDP_CONF} || echo host= >> {UDP_CONF}; grep -q '^port=' {UDP_CONF} || "
              f"echo port={UDP_PORT} >> {UDP_CONF}; sed -i 's/^enabled=.*/enabled={on}/; s/^host=.*/host={me}/; "
              f"s/^port=.*/port={UDP_PORT}/' {UDP_CONF}")


def t_wsjtx_logs(o):
    """WSJT-X UDP to this computer from both (ft8_udp.conf kept aside: enabled, this computer as host, port 2237), the
    FT8 app closed: a QSO from the remote's Log (the phone's and browser's Log tab) and one from the main screen's QSO
    log (Log QSO, 'Q8TST 59 57' typed) each go out as QSO Logged (type 5) and Logged ADIF (type 12) with the call;
    enabled=0: nothing for either. The test's QSOs taken out of the day's logs after"""
    res = {}
    tap = None
    logs = {}
    try:
        for n, r in _both(o):
            _quiet_logs(r)
            logs[n] = _day_log(r)
        with _kept_both(o, UDP_CONF):
            tap = _UdpTap()
            for n, r in _both(o):
                _udp_on(r, _me(r), 1)
            oc = _mod("orch_cable")
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            for r in o.r.values():
                oc.classic(r)
            for on in (1, 0):
                with o.step(f"enabled={on}: the remote's Log Q9TST and the QSO log's Q8TST: types 5 and 12 "
                            f"{'each' if on else 'none'}") as s:
                    if not on:
                        for r in o.r.values():
                            _udp_on(r, _me(r), 0)

                    def one(n, r):
                        t1 = time.time()
                        r.send(f"log {TEST_CALL}|59|57|BENCH")
                        a = _mod("suite_proto").line_after(r, t1, "logged ", 5)
                        time.sleep(1.0)
                        t2 = time.time()
                        r.take_control()
                        r.send("btn cw_log")
                        time.sleep(1.5)
                        r.send("type Q8TST 59 57")
                        said = oa.wait_msg(r, t2, r"QSO logged: Q8TST 59 57", 8)
                        time.sleep(3.0)
                        return {"log": a, "said": said, "Q9TST": tap.types_with(r, t1, TEST_CALL),
                                "Q8TST": tap.types_with(r, t2, "Q8TST")}
                    got = oa.each(o, one, wait=60)
                    res[on] = got
                    for n, g in got.items():
                        want = [5, 12] if on else []
                        if g["log"] != "logged ok" or [x for x in g["Q9TST"] if x in (5, 12)] != want or \
                                [x for x in g["Q8TST"] if x in (5, 12)] != want:
                            raise Refused(f"{n}: enabled={on}: {g}")
                    s.confirm(str(got))
        return True, "WSJT-X UDP from both: the remote's Log and the QSO log as types 5 and 12; nothing with enabled=0", res
    except Refused as e:
        return False, str(e), res
    finally:
        if tap:
            tap.close()
        for n, r in _both(o):
            if n in logs:
                try:
                    _log_clean(r, *logs[n], calls=(TEST_CALL, "Q8TST"))
                except (Refused, OSError, subprocess.SubprocessError) as e:
                    o.st.ev(f"{n}: the test QSOs not taken out: {e}", "bad")
        oa.home_both(o)


# ======== the keyboard modes' Log QSO (psk-log-qso, jtty-log-qso) ========

WL_FILES = ("/mnt/field/wavelog.conf", "/mnt/field/wavelog.state", "/mnt/field/wavelog.queue",
            "/mnt/field/wavelog.failed.adi")
JTN = ("JTTY",)


class _WavelogSink:
    """Wavelog's api/qso on this computer (a stand-in): each post kept; 201 "created" for every QSO"""

    def __init__(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.posts, self.lock = [], threading.Lock()
        sink = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _answer(self, code, obj):
                body = json.dumps(obj).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def do_GET(self):
                self._answer(404, {"status": "failed"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                with sink.lock:
                    sink.posts.append((time.time(), self.client_address[0], self.path, body))
                if self.path.endswith("/api/qso"):
                    return self._answer(201, {"status": "created", "messages": []})
                return self._answer(404, {"status": "failed", "reason": "no such page"})

        self.srv = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def qsos(self, r, t0, call):
        ip = oa._addr(r.host)
        with self.lock:
            return [b.get("string", "") for t, src, p, b in self.posts
                    if t >= t0 and src == ip and p.endswith("/api/qso") and call in str(b.get("string", "")).upper()]

    def close(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        except OSError:
            pass


def _wl_on(r, me, port):
    now = oa.ssh(r, "date +%s").strip()
    oa.ssh(r, "mkdir -p /mnt/field; rm -f /mnt/field/wavelog.state /mnt/field/wavelog.queue; printf '%s\\n' "
              f"enabled=1 url=http://{me}:{port} key=q9tstbench station_id=1 station_name=BENCH verify_tls=0 "
              f"since={int(now) - 5} > /mnt/field/wavelog.conf")


def _dx_set(r, names, call):
    """The keyboard modes' DX call (shared): cleared by its button's hold ('QSO cleared'), then typed in its window"""
    k = _find_label(r, r"^DX call", names)
    t0 = time.time()
    oa.press(r, k, names, hold=True, rest=0.8)
    oa.wait_msg(r, t0, r"QSO cleared", 4)
    if call:
        k = _find_label(r, r"^DX call", names)
        oa.press(r, k, names, rest=1.0)
        r.send(f"type {call}")
        time.sleep(1.2)
        lbl = _label_of(r, r"^DX call")
        if call not in lbl:
            raise Refused(f"{r.name}: the DX call reads {lbl!r} after typing {call}")


def _log_press(r, names, hold=False, said=r"QSO (logged|\d+):"):
    k = _find_label(r, r"^Log QSO", names)
    t0 = time.time()
    oa.press(r, k, names, hold=hold, rest=0.8)
    return oa.wait_msg(r, t0, said, 6)


def _rst(r, names, which, presses=0, hold=False):
    """RST snt/rcvd: held (599) and/or pressed: its label after"""
    k = _find_label(r, rf"^RST {which}", names)
    if hold:
        oa.press(r, k, names, hold=True, rest=0.8)
    for _ in range(presses):
        oa.press(r, k, names, rest=0.6)
    return oa._label(r, k)


def t_digi_log(o):
    """Log QSO of PSK, Olivia/Contestia and JTTY on both (WSJT-X UDP to this computer, Wavelog pointed at a stand-in on
    this computer, both put back; the test's QSOs taken out of the logs after): PSK with no DX call: 'Nothing to log';
    DX call Q9TST typed, RST rcvd pressed steps 519, 529, held back 599, then 529; Log QSO: the day's ADIF MODE PSK
    SUBMODE PSK31, RST 599/529, WSJT-X types 5 and 12, Wavelog's api/qso given it; Log QSO again: 'logged 0 min ago:
    hold', nothing added; held: added; the remote's Log Q8TST while PSK is open: PSK/PSK31; PSK63 (its Mode): SUBMODE
    PSK63; Olivia's Log QSO held: MODE OLIVIA, Contestia's: CONTESTI; a SOTA activation running (Field Ops, the phone's
    position by a summit of the radio's list): PSK's Log QSO goes into the activation's log with MY_SOTA_REF; JTTY:
    RST snt pressed (519), Log QSO held: MODE MFSK SUBMODE JTTY, RST 519; the remote's Log Q6TST in JTTY: MFSK/JTTY"""
    res = {}
    logs = {}
    tap = sink = None
    calls = (TEST_CALL, "Q8TST", "Q6TST")
    try:
        for n, r in _both(o):
            _quiet_logs(r)
            logs[n] = _day_log(r)
        refs = oa._refs(o.r[H.A])
        pos, (s1, _s2) = oa._pair_place(refs, "S")
        with _kept_both(o, UDP_CONF, APP_FREQS, *WL_FILES):
            tap, sink = _UdpTap(), _WavelogSink()
            for n, r in _both(o):
                me = _me(r)
                _udp_on(r, me, 1)
                _wl_on(r, me, sink.port)
            _app_mem(o, ["PSK 14070000 3", "Olivia 14071000 3", "JTTY 14090000 3"])
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            _open_app(o, 121, PSKN)
            with o.step("PSK, no DX call: 'Nothing to log'; Q9TST typed; RST rcvd 519, 529, held 599, then 529") as s:
                def setup(n, r):
                    _dx_set(r, PSKN, "")
                    said = _log_press(r, PSKN, said=r"Nothing to log")
                    _dx_set(r, PSKN, TEST_CALL)
                    a = _rst(r, PSKN, "rcvd", hold=True)
                    b = _rst(r, PSKN, "rcvd", presses=1)
                    c = _rst(r, PSKN, "rcvd", presses=1)
                    d = _rst(r, PSKN, "rcvd", hold=True)
                    e = _rst(r, PSKN, "rcvd", presses=2)
                    return {"nothing": said, "rst": [a, b, c, d, e]}
                res["setup"] = _each(o, setup)
                for n, g in res["setup"].items():
                    if [x.split()[-1] for x in g["rst"]] != ["599", "519", "529", "599", "529"]:
                        raise Refused(f"{n}: RST rcvd: {g['rst']}")
                s.confirm(str(res["setup"][H.A]))
            with o.step("Log QSO: ADIF PSK/PSK31 599/529, UDP 5 and 12, Wavelog given it; again: refused; held: "
                        "added") as s:
                def log(n, r):
                    path = logs[n][0]
                    t0 = time.time()
                    said = _log_press(r, PSKN)
                    time.sleep(3.0)
                    recs = _adif_calls(r, path)
                    rec = recs[-1] if recs else {}
                    wl = _until(lambda: sink.qsos(r, t0, TEST_CALL), 40, 2.0)
                    again = _log_press(r, PSKN, said=r"logged \d+ min ago: hold Log QSO")
                    n1 = len(_adif_calls(r, path))
                    _log_press(r, PSKN, hold=True)
                    n2 = len(_adif_calls(r, path))
                    return {"said": said, "adif": {k: rec.get(k) for k in ("MODE", "SUBMODE", "RST_SENT", "RST_RCVD")},
                            "udp": tap.types_with(r, t0, TEST_CALL), "wavelog": bool(wl) and "<MODE:3>PSK" in wl[0].upper(),
                            "again": again, "count": (len(recs), n1, n2)}
                res["log"] = _each(o, log, wait=120)
                for n, g in res["log"].items():
                    if g["adif"] != {"MODE": "PSK", "SUBMODE": "PSK31", "RST_SENT": "599", "RST_RCVD": "529"} or \
                            not {5, 12} <= set(g["udp"]) or not g["wavelog"] or g["count"][1] != g["count"][0] or \
                            g["count"][2] != g["count"][0] + 1:
                        raise Refused(f"{n}: PSK's Log QSO: {g}")
                s.confirm(str(res["log"][H.A]))
            with o.step("the remote's Log Q8TST with PSK open: PSK/PSK31; PSK63: SUBMODE PSK63") as s:
                def remote(n, r):
                    path = logs[n][0]
                    r.send("log Q8TST|599|599|BENCH")
                    time.sleep(2.5)
                    q8 = (_adif_calls(r, path, "Q8TST") or [{}])[-1]
                    k = _find_label(r, r"^PSK(31|63)$|^Mode", PSKN)
                    oa.press(r, k, PSKN, rest=1.0)
                    r.wait("PSK63", lambda: oa.win(r) == "PSK63", 4)
                    _log_press(r, ("PSK63",), hold=True)
                    q9 = (_adif_calls(r, path) or [{}])[-1]
                    oa.press(r, _find_label(r, r"^PSK(31|63)$|^Mode", ("PSK63",)), ("PSK63",), rest=1.0)
                    r.wait("PSK31 again", lambda: oa.win(r) == "PSK31", 4)
                    return {"remote": (q8.get("MODE"), q8.get("SUBMODE")), "psk63": (q9.get("MODE"), q9.get("SUBMODE"))}
                res["remote"] = _each(o, remote)
                for n, g in res["remote"].items():
                    if g["remote"] != ("PSK", "PSK31") or g["psk63"] != ("PSK", "PSK63"):
                        raise Refused(f"{n}: {g}")
                oa.close_both(o)
                s.confirm(str(res["remote"][H.A]))
            with o.step("Olivia's Log QSO held: MODE OLIVIA; Contestia's: CONTESTI") as s:
                _open_app(o, 122, OLN)

                def olivia(n, r):
                    path = logs[n][0]
                    _log_press(r, OLN, hold=True)
                    q = (_adif_calls(r, path) or [{}])[-1]
                    k = _find_label(r, r"^Mode", OLN)
                    first, steps = oa._label(r, k), 0
                    while oa.win(r) != "Contestia" and steps < 24:
                        oa.press_if(r, k, r"^Mode", OLN, rest=0.9)
                        steps += 1
                    _log_press(r, OLN, hold=True)
                    c = (_adif_calls(r, path) or [{}])[-1]
                    # Log QSO's press left the app on Log QSO's page (F4 there reads 'Log QSO Q9TST'): Mode found again
                    k = _find_label(r, r"^Mode", OLN)
                    while oa._label(r, k) != first and steps < 48:
                        oa.press_if(r, k, r"^Mode", OLN, rest=0.9)
                        steps += 1
                    return {"olivia": q.get("MODE"), "contestia": c.get("MODE"), "back": oa._label(r, k) == first}
                res["olivia"] = _each(o, olivia, wait=150)
                for n, g in res["olivia"].items():
                    if g["olivia"] != "OLIVIA" or g["contestia"] != "CONTESTI" or not g["back"]:
                        raise Refused(f"{n}: {g}")
                oa.close_both(o)
                s.confirm(str(res["olivia"][H.A]))
            with o.step(f"a SOTA activation ({s1[0]}): PSK's Log QSO into its log, MY_SOTA_REF") as s:
                with oa.field_kept(o):
                    oa._pos(o, pos, 20)
                    oa._field_open(o)

                    def start(n, r):
                        oa._field_tile(o, r, "SOTA")
                        oa._fwait(r, f"{s1[0]} taken", lambda x: (x.get("ref_f") or ["", ""])[1] == s1[0], 20)
                        return oa._start(o, r, s1[0])[1]
                    act = _each(o, start, wait=90)
                    oa.close_both(o)
                    _open_app(o, 121, PSKN)

                    def in_act(n, r):
                        said = _log_press(r, PSKN, hold=True)
                        rec = (_adif_calls(r, act[n]) or [{}])[-1]
                        return {"said": said, "mode": rec.get("MODE"), "ref": rec.get("MY_SOTA_REF")}
                    res["activation"] = _each(o, in_act)
                    oa.close_both(o)
                    oa._field_open(o)

                    def end(n, r):
                        oa._field_tile(o, r, "SOTA")
                        return oa._end(o, r)
                    _each(o, end, wait=60)
                for n, g in res["activation"].items():
                    if g["mode"] != "PSK" or g["ref"] != s1[0]:
                        raise Refused(f"{n}: PSK's QSO in the activation's log: {g}")
                s.confirm(str(res["activation"]))
            with o.step("JTTY: RST snt 519, Log QSO held: MFSK/JTTY 519; the remote's Log Q6TST: MFSK/JTTY") as s:
                oa.open_both(o, 123, "JTTY", same=False)

                def jtty(n, r):
                    path = logs[n][0]
                    _dx_set(r, JTN, TEST_CALL)
                    rs = _rst(r, JTN, "snt", hold=True)
                    rs = _rst(r, JTN, "snt", presses=1)
                    _log_press(r, JTN, hold=True)
                    q = (_adif_calls(r, path) or [{}])[-1]
                    r.send("log Q6TST|599|599|BENCH")
                    time.sleep(2.5)
                    q6 = (_adif_calls(r, path, "Q6TST") or [{}])[-1]
                    return {"rst_label": rs, "log": (q.get("MODE"), q.get("SUBMODE"), q.get("RST_SENT")),
                            "remote": (q6.get("MODE"), q6.get("SUBMODE"))}
                res["jtty"] = _each(o, jtty)
                for n, g in res["jtty"].items():
                    if g["log"] != ("MFSK", "JTTY", "519") or g["remote"] != ("MFSK", "JTTY"):
                        raise Refused(f"{n}: JTTY: {g}")
                s.confirm(str(res["jtty"][H.A]))
        return True, (f"Log QSO in PSK (PSK31, PSK63), Olivia, Contestia, JTTY on both, with its refusals, RST rcvd, UDP, "
                      f"Wavelog and an activation's log: {res['log'][H.A]['adif']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for x in (tap, sink):
            if x:
                x.close()
        oa.home_both(o)
        for n, r in _both(o):
            if n in logs:
                try:
                    _log_clean(r, *logs[n], calls=calls)
                except (Refused, OSError, subprocess.SubprocessError) as e:
                    o.st.ev(f"{n}: the test QSOs not taken out: {e}", "bad")


# ======== Winlink's files and command line (winlink-storage-and-cli) ========

def t_winlink_files(o):
    """Winlink on (ARDOP, orch_cable.winlink_on) on both: x6100-winlink status prints its state; Pat runs at a higher
    nice than the GUI; /run/winlink/radio written each second; its logs in /run/winlink; /var/lib/winlink the root's
    alone (700, the password 600), not on the data card; /mnt/winlink.conf and /mnt/winlink/pat/mailbox there; Pat's
    calls home off; the Winlink page never shows the password; the web's Backup lists nothing of /var/lib/winlink and
    the Files page refuses it. Not here: a new image asking again for the password (an image written)"""
    res = {}
    cw = _mod("orch_cov_w_cwtx")
    try:
        with o.step("winlink-cli's checks on both (status, nice, the radio file, folders, the password's place)") as s:
            ok, says, data = cw.t_winlink_cli(o)
            res["cli"] = says
            if not ok:
                raise Refused(f"winlink-cli's part: {says}")
            s.confirm(says[:200])
        with o.step("the password left out of Backup and the Files page on both") as s:
            for n, r in _both(o):
                st, d = oa.http_json(r, "/api/backup")
                text = json.dumps(d) if not isinstance(d, str) else d
                st2, body = oa.http(r, "/files/var/lib/winlink/")
                st3, body3 = oa.http(r, "/files/../var/lib/winlink/password")
                on_card = oa.ssh(r, "ls /mnt | grep -ic '^winlink.pass\\|password'; true").strip()
                res[n] = {"backup": st, "in backup": "/var/lib/winlink" in text or "password" in text.lower(),
                          "files": st2, "files..": st3, "on card": on_card}
                if st != 200 or res[n]["in backup"] or st2 == 200 or st3 == 200 or on_card not in ("", "0"):
                    raise Refused(f"{n}: the password's keeping: {res[n]}")
            s.confirm(str({n: res[n] for n in o.r}))
        return True, f"Winlink's files on both: {res['cli'][:120]}; the password in neither Backup nor Files", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== over the cable, one radio sending at a time (0.1 W) ========

def _oc():
    return _mod("orch_cable")


def _slot_at(offset, period=15.0, min_wait=1.0):
    """Waits till offset s into a slot (this computer's clock; the radios' under NTP), at least min_wait from now: that
    slot's start"""
    now = time.time()
    start = (int(now // period) + 1) * period
    if start + offset - now < min_wait:
        start += period
    time.sleep(max(0.0, start + offset - time.time()))
    return start


def _hms(t):
    return time.strftime("%H:%M:%S", time.gmtime(t))


def _clock_gate(what):
    """The owner's word on the radios' clocks first (NTP stopped, a clock moved: owner_ok_clock), as js8-time-sync"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_clock")):
        raise Refused(f"needs the owner's word: {what} (owner_ok_clock not there)")


def _rows_since(L, n0, needle):
    return [r for r in L.rows[n0:] if needle in bench.msg(r)]


def _row_slot(row):
    m = re.match(r"^(\d\d:\d\d:\d\d) ", bench.norm(row.get("x")))
    return m.group(1) if m else None


def t_wsjtx_decode(o, s, l):
    """WSJT-X UDP from the listener to this computer (its ft8_udp.conf kept aside: enabled, this computer, port 2237),
    the FT8 app open on both: Heartbeat (type 0) and Status (type 1) with the listener's dial; s's CQ at 0.1 W decoded
    by the listener and sent on as a Decode (type 2) with the message; a QSO logged on the listener with the app open
    (the remote's Log) as QSO Logged (5) and Logged ADIF (12). The test's QSO taken out of the day's log"""
    S, L = o.r[s], o.r[l]
    res = {}
    tap = None
    log = None
    try:
        _quiet_logs(L)
        log = _day_log(L)
        with oa.file_kept(L, UDP_CONF):
            tap = _UdpTap()
            _udp_on(L, _me(L), 1)
            t0 = time.time()
            with _oc().ft8_pair(o, f"apps3-wsjtx-decode {s}>{l}", senders=[s]) as watch:
                with o.step(f"{l}: Heartbeat and Status with its dial within 20 s of the app's opening") as st:
                    dial = _st(L, "freq", 0)
                    ok = _until(lambda: any(p[0] == 0 for p in tap.of(L, t0)) and
                                any(p[0] == 1 and p[2] == dial for p in tap.of(L, t0)), 20, 0.5)
                    res["hello"] = sorted({(p[0], p[2]) for p in tap.of(L, t0) if p[0] in (0, 1)})
                    if not ok:
                        raise Refused(f"{l}: WSJT-X types seen {res['hello']} (the dial {dial})")
                    st.confirm(str(res["hello"]))
                with o.step(f"{s}'s CQ: {l} decodes it and sends a Decode (type 2) with it") as st:
                    _oc().role(o, s)
                    n0 = len(L.rows)
                    t1 = time.time()
                    cq = H.ft8_send(o, S, L, watch, "ft8 cq", f"apps3-wsjtx-decode {s}", _oc().F_FT8)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    L.wait("the CQ decoded", lambda: _rows_since(L, n0, H.TEST_CALLS[s]), 10)
                    got = _until(lambda: 2 in tap.types_with(L, t1, H.TEST_CALLS[s]), 10, 0.5)
                    res["decode"] = (cq, tap.types_with(L, t1, H.TEST_CALLS[s]))
                    if not got:
                        raise Refused(f"{l} decoded {cq!r} but sent no Decode with it: {res['decode']}")
                    st.confirm(str(res["decode"]))
                with o.step(f"{l}: a QSO logged with the app open: types 5 and 12") as st:
                    t2 = time.time()
                    L.send(f"log {TEST_CALL}|-10|-12|BENCH")
                    _mod("suite_proto").line_after(L, t2, "logged ", 5)
                    ok = _until(lambda: {5, 12} <= set(tap.types_with(L, t2, TEST_CALL)), 10, 0.5)
                    res["logged"] = tap.types_with(L, t2, TEST_CALL)
                    if not ok:
                        raise Refused(f"{l}: the QSO logged with FT8 open went out as {res['logged']}")
                    st.confirm(str(res["logged"]))
        return True, f"{l}'s WSJT-X UDP: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if tap:
            tap.close()
        if log:
            try:
                _log_clean(L, *log)
            except (Refused, OSError, subprocess.SubprocessError):
                pass
        oa.home_both(o)


def _tx_start(S, t0, secs):
    """When S went on the air after t0 (its own state's tx), within secs; None when it did not"""
    end = time.time() + secs
    while time.time() < end:
        on = [t for t, v in list(S.tx_hist) if v and t >= t0]
        if on:
            return on[0]
        time.sleep(0.05)
    return None


def _cq_at(o, S, L, s, watch, offset, period, label, keyed_in):
    """S's 'ft8 cq' sent offset s into a slot: the slot it went out in (keyed_in 0: that slot, 1: the next), its start
    into that slot, the listener's decode and the slot it gives; the sender's GUI log since"""
    n0, g0 = len(L.rows), _log_n(S)
    start = _slot_at(offset, period)
    S.send("ft8 cq")
    want = start + keyed_in * period
    on = _tx_start(S, start - 0.3, period * 2 + 3)     # from the slot it was sent in: one in the wrong slot shows
    S.wait("the over's end", lambda: not S.tx or watch.why, bench.MAX_KEY_S + 2)
    S.send("ft8 stop")
    if watch.why:
        raise Refused(watch.why)
    rows = _until(lambda: _rows_since(L, n0, H.TEST_CALLS[s]), 8, 0.3) or []
    lines = _log_lines(S, "ft8: TX", g0)
    return {"slot": _hms(want), "keyed": None if on is None else round(on - want, 2),
            "heard": [(_row_slot(r), bench.msg(r)) for r in rows], "log": lines[-1:]}


def t_ft8_timing(o, s, l):
    """FT8's TX timing, s sending at 0.1 W (the FT8 app on both): 'ft8 cq' 3 s before a slot: keyed about 0.5 s into
    the next (no 'into the slot' line), the listener decodes it in that slot; at 1.0 s into a slot: sent in that slot,
    its first part left out ('ft8: TX 1.x s into the slot, its first 0.x s left out'), decoded in that slot; at 3 s: not
    that slot, the next one, decoded there; FT4 at 0.7 s: that slot, at 1.3 s: the next; then s's clock jumped 3.2 s
    ahead (NTP stopped) just before its CQ's slot: 'TX not sent: too late into the slot' in its list, nothing keyed, its
    clock put back at once, the CQ (its retry unused) sent and decoded one slot of its period later; NTP started again"""
    _clock_gate("the sender's clock jumped 3.2 s ahead with NTP stopped")
    S, L = o.r[s], o.r[l]
    res = {}
    call = None
    try:
        with _oc().ft8_pair(o, f"apps3-ft8-timing {s}>{l}", senders=[s]) as watch:
            call = H.TEST_CALLS[s]
            _oc().role(o, s)
            with o.step("FT8 'ft8 cq' 3 s before a slot: keyed ~0.5 s into the next, decoded in it") as st:
                g = _cq_at(o, S, L, s, watch, 12.0, 15.0, "on time", 1)
                res["on_time"] = g
                if g["keyed"] is None or not 0.1 <= g["keyed"] <= 1.4 or any("into the slot" in x for x in g["log"]) \
                        or (g["slot"], f"CQ {call}") not in g["heard"]:
                    raise Refused(f"on time: {g}")
                st.confirm(str(g))
            with o.step("'ft8 cq' 1.0 s into a slot: sent in it, its first part left out, decoded in it") as st:
                g = _cq_at(o, S, L, s, watch, 1.0, 15.0, "late 1 s", 0)
                res["late_1"] = g
                if g["keyed"] is None or g["keyed"] > 1.5 or not any("left out" in x for x in g["log"]) or \
                        (g["slot"], f"CQ {call}") not in g["heard"]:
                    raise Refused(f"1.0 s late: {g}")
                st.confirm(str(g))
            with o.step("'ft8 cq' 3 s into a slot: not in it, in the next, decoded there") as st:
                g = _cq_at(o, S, L, s, watch, 3.0, 15.0, "late 3 s", 1)
                res["late_3"] = g
                if g["keyed"] is None or (g["slot"], f"CQ {call}") not in g["heard"]:
                    raise Refused(f"3 s late: {g}")
                st.confirm(str(g))
            with o.step("FT4: at 0.7 s into a slot sent in it, at 1.3 s in the next; FT8 again") as st:
                o.roles = {H.A: "RX", H.B: "RX"}
                _proto_to(o, "FT4")
                _oc().role(o, s)
                a = _cq_at(o, S, L, s, watch, 0.7, 7.5, "ft4 0.7 s", 0)
                b = _cq_at(o, S, L, s, watch, 1.3, 7.5, "ft4 1.3 s", 1)
                o.roles = {H.A: "RX", H.B: "RX"}
                _proto_to(o, "FT8")
                with _changes(o):
                    oa.each(o, lambda n, r: bench.ft8_to_band(r, _oc().F_FT8), wait=60)
                _oc().role(o, s)
                res["ft4"] = (a, b)
                if a["keyed"] is None or (a["slot"], f"CQ {call}") not in a["heard"] or b["keyed"] is None or \
                        (b["slot"], f"CQ {call}") not in b["heard"]:
                    raise Refused(f"FT4: {res['ft4']}")
                st.confirm(str(res["ft4"]))
            with o.step(f"{s}'s clock 3.2 s ahead just before its CQ's slot: 'TX not sent: too late into the slot', "
                        f"its retry sent a period later and decoded") as st:
                oa.ssh(S, "/etc/init.d/S49ntp stop >/dev/null 2>&1; true")
                start = _slot_at(8.0, 15.0)
                n0, m0 = len(L.rows), len(S.rows)
                S.send("ft8 cq")                    # for the next slot (8 s in: past the start limit)
                jump = ("import time\nT=%f\nwhile time.time() < T - 0.03: time.sleep(0.005)\n"
                        "time.clock_settime(time.CLOCK_REALTIME, time.time() + 3.2)\ntime.sleep(1.5)\n"
                        "time.clock_settime(time.CLOCK_REALTIME, time.time() - 3.2)\nprint('done')\n") % (start + 15.0)
                # on stdin: as `python3 -c "..."` the radio's bash left each \n a backslash and an n, a SyntaxError
                # with the clock never moved (12-06)
                out = bench.ssh(S.host, "python3 -", input=jump, timeout=30)
                if "done" not in str(out):
                    raise Refused(f"{s}: the clock's jump did not run: {str(out)[-200:]!r}")
                # bench.norm upper-cases the row: the note looked for in lower case never matched (12-06: the
                # X6100 logged "TX 3.36 s into the slot ... not sent" and its row came, the step failed on it)
                info = _until(lambda: [x for x in S.rows[m0:] if "TOO LATE INTO THE SLOT" in bench.norm(x.get("x"))],
                              6, 0.3)
                keyed_late = _tx_start(S, start + 14.5, 4.0)
                nxt = start + 45.0
                on = _tx_start(S, nxt - 1.0, 35.0)
                S.wait("the over's end", lambda: not S.tx or watch.why, bench.MAX_KEY_S + 2)
                S.send("ft8 stop")
                rows = _until(lambda: _rows_since(L, n0, call), 8, 0.3) or []
                heard = [(_row_slot(r), bench.msg(r)) for r in rows]
                res["too_late"] = {"info": bool(info), "keyed in that slot": keyed_late is not None and
                                   keyed_late < start + 20, "retry": None if on is None else round(on - nxt, 2),
                                   "heard": heard}
                if not info or (keyed_late is not None and keyed_late < start + 20) or on is None or \
                        (_hms(nxt), f"CQ {call}") not in heard:
                    raise Refused(f"the late first look: {res['too_late']}")
                st.confirm(str(res["too_late"]))
        return True, f"FT8/FT4 TX timing from {s}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            oa.ssh(S, "pidof ntpd >/dev/null || /etc/init.d/S49ntp start >/dev/null 2>&1; true")
        except (Refused, OSError, subprocess.SubprocessError):
            pass
        oa.home_both(o)


def _jt9():
    for p in (shutil.which("jt9"), "/Applications/wsjtx.app/Contents/MacOS/jt9", "/usr/local/bin/jt9",
              "/opt/homebrew/bin/jt9"):
        if p and os.path.exists(p):
            return p
    return None


def _wav12k(x, path):
    """24 kHz audio to the 12 kHz 16-bit WAV WSJT-X reads (two samples averaged: TCI's audio has nothing above 6 kHz
    that matters to FT8)"""
    import numpy as np
    n = len(x) // 2 * 2
    y = (x[:n:2] + x[1:n:2]) / 2.0
    y = y[:180000]
    if len(y) < 180000:
        y = np.concatenate([y, np.zeros(180000 - len(y))])
    pk = max(float(np.abs(y).max()), 1e-9)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(12000)
        w.writeframes((y / pk * 20000).astype("<i2").tobytes())


def t_ft8_nonstd(o, s, l):
    """s's CQ with its Q test call (non-standard by WSJT-X's chkcall: ft8lib's patch 0002) at 0.1 W: the listener's
    FT8 list shows 'CQ <call>'; the listener's TCI audio of that slot, as a 12 kHz WAV, decoded by WSJT-X's own jt9
    (-8) on this computer: 'CQ <call>' there too"""
    S, L = o.r[s], o.r[l]
    res = {}
    rec = None
    try:
        jt9 = _jt9()
        if not jt9:
            # a download is the owner's to allow: NOT RUN till WSJT-X is installed, never a fail of the radios (12-06)
            raise Refused("needs the owner's word: WSJT-X's jt9 on this computer (installing WSJT-X, "
                          "/Applications/wsjtx.app, is a download the owner allows)")
        from tones import TciRx
        with _oc().ft8_pair(o, f"apps3-ft8-nonstd {s}>{l}", senders=[s]) as watch:
            call = H.TEST_CALLS[s]
            rec = TciRx(L.host)
            with o.step(f"{s}'s CQ: {l} decodes 'CQ {call}', its slot's audio kept") as st:
                _oc().role(o, s)
                n0 = len(L.rows)
                start = _slot_at(12.0, 15.0) + 15.0
                S.send("ft8 cq")
                S.wait("on the air", lambda: S.tx or watch.why, 20)
                S.wait("the over's end", lambda: not S.tx or watch.why, bench.MAX_KEY_S + 2)
                S.send("ft8 stop")
                o.roles = {H.A: "RX", H.B: "RX"}
                time.sleep(max(0.0, start + 15.5 - time.time()))
                x, t_first = rec.audio(start - 0.2, start + 15.5)
                rows = _until(lambda: _rows_since(L, n0, call), 8, 0.3) or []
                res["radio"] = [bench.msg(r) for r in rows]
                if f"CQ {call}" not in res["radio"]:
                    raise Refused(f"{l} decoded {res['radio']}, not 'CQ {call}'")
                st.confirm(str(res["radio"]))
            with o.step("jt9 -8 on the slot's audio: 'CQ <call>'") as st:
                if t_first is None or len(x) < 24000 * 12:
                    raise Refused(f"{l}: the slot's TCI audio not recorded ({len(x)} samples)")
                import numpy as np
                pad = int(max(0.0, t_first - start) * 24000)
                x = np.concatenate([np.zeros(pad), x])
                d = os.path.join(o.st.run_dir, f"jt9_{s}_{l}")
                os.makedirs(d, exist_ok=True)
                wav = os.path.join(d, time.strftime("%y%m%d_%H%M%S", time.gmtime(start)) + ".wav")
                _wav12k(x, wav)
                out = subprocess.run([jt9, "-8", "-d", "3", "-a", d, "-t", d, wav], capture_output=True, text=True,
                                     timeout=120, cwd=d).stdout
                res["jt9"] = [ln.strip() for ln in out.splitlines() if call in ln]
                if not res["jt9"]:
                    raise Refused(f"jt9 did not decode 'CQ {call}' from {l}'s audio ({' '.join(out.split())[:160]!r})")
                st.confirm(str(res["jt9"]))
        return True, f"{s}'s non-standard CQ decoded by {l} and by WSJT-X's jt9: {res['jt9']}", res
    except Refused as e:
        if str(e).startswith("needs the owner's word"):
            raise                   # NOT RUN: caught here it was a FAIL (12-06 11:02, no jt9 on the bench computer)
        return False, str(e), res
    finally:
        if rec is not None:
            rec.close()
        for r in o.r.values():
            r.take_control()
        oa.home_both(o)


# ---- JS8's one-press queries answered by AUTO (js8-directed-queries) ----

# (label, its row in Query >, what AUTO's answer holds; None: decoded only). HW CPY? is not answered by AUTO: desktop
# leaves it to the operator and the GUI puts the SNR report on Reply (auto_answer.cpp's suggestion). HEARING? lists
# the stations heard but the asker and the listener: on the two-radio bench there are none, so nothing goes (12-06)
JS8Q = [("HW CPY?", 0, None), ("SNR?", 1, r"SNR"), ("GRID?", 3, r"GRID"), ("INFO?", 5, r"INFO"),
        ("STATUS?", 6, r"STATUS"), ("HEARING?", 7, None), ("AGN?", 8, r"."), ("RR", 9, None), ("73", 10, None)]


def _js8_state(r):
    return _mod("suite_air_b").last_json(r, "js8")


def t_js8_queries(o, s, l):
    """JS8 on both (test calls, test locators, the listener's INFO and STATUS texts set; all put back), the listener's
    AUTO on: it beacons (HB now) so s hears it; s selects it and sends each of Query >'s one-press messages (HW CPY?,
    SNR?, GRID?, INFO?, STATUS?, HEARING?, AGN?, then RR and 73), each its row in the popup pressed: the listener
    decodes each from s, and AUTO answers SNR?, GRID?, INFO?, STATUS? and AGN? as desktop JS8Call does (s's list shows
    the answer from the listener; the listener's tx went on for it); HW CPY? (the operator's to answer, Reply holds the
    SNR report), HEARING? (no third station heard on the bench), RR and 73 are only decoded. AUTO as found after"""
    oc = _oc()
    S, L = o.r[s], o.r[l]
    res = {}
    auto_on = False
    try:
        with oa.cfg_kept(S, {"qth": "JO22ab"}), oa.cfg_kept(L, {"qth": "JO33cd"}), \
                oc.js8_texts(o, L, ["INFO=BENCH INFO", "STATUS=BENCH STATUS"]), \
                oc.js8_pair(o, f"apps3-js8-queries {s}>{l}") as watch:
            cs, cl = H.TEST_CALLS[s], H.TEST_CALLS[l]
            with o.step(f"{l}: AUTO on; a heartbeat now; {s} hears it and selects {cl}") as st:
                if not _js8_state(L).get("auto"):
                    L.send("js8 auto")
                    L.wait("AUTO on", lambda: _js8_state(L).get("auto"), 5)
                    auto_on = True
                t0 = time.time()
                L.send("js8 hbnow")
                if not oc._js8_heard(S, t0, "HB", 60, fr=cl) and not oc._js8_heard(S, t0, "", 5, fr=cl):
                    raise Refused(f"{s} did not hear {l}'s heartbeat")
                S.send(f"js8 select {cl}")
                time.sleep(1.0)
                st.confirm(f"{s} heard {cl}")
            for label, row, answer in JS8Q:
                with o.step(f"{s}: Query > {label}: {l} decodes it" + ("; AUTO answers" if answer else "")) as st:
                    t1 = time.time()
                    tx0 = len(L.tx_hist)
                    oa.press_label(S, r"^Query", oa.JS8_NAMES, rest=1.0)
                    if row:
                        oa.turn(S, "mfk", row, oa.JS8_NAMES, rest=0.6)
                    oa.press(S, "MFK", oa.JS8_NAMES, rest=0.5)
                    S.wait("its JS8 over", lambda: S.tx or watch.why, 40)
                    S.wait("the over's end", lambda: not S.tx or watch.why, 60)
                    heard = oc._js8_heard(L, t1, label.split()[0].rstrip("?"), 40, fr=cs)
                    got = {"heard": (heard or {}).get("x", "")[:60]}
                    if not heard:
                        raise Refused(f"{l} did not decode {label} from {s}")
                    if answer:
                        rep = None
                        end = time.time() + 120
                        while time.time() < end and not rep:
                            with S.lock:
                                ms = [m for at, m in S.js8_hist if at >= t1]
                            rep = next((m for m in ms if str(m.get("fr", "")).upper() == cl and
                                        re.search(answer, m.get("x") or "", re.I) and
                                        cs in (str(m.get("to", "")) + " " + (m.get("x") or "")).upper()), None)
                            time.sleep(0.5)
                        got.update(answer=(rep or {}).get("x", "")[:60], l_keyed=any(v for _, v in L.tx_hist[tx0:]))
                        if not rep or not got["l_keyed"]:
                            raise Refused(f"{l}'s AUTO answer to {label}: {got}")
                        L.wait("its answer's end", lambda: not L.tx, 60)
                    res[label] = got
                    st.confirm(str(got))
        return True, f"JS8's one-press queries from {s}, answered by {l}'s AUTO: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if auto_on:
            try:
                L.send("js8 auto")
            except OSError:
                pass
        oa.home_both(o)


# ---- WeFax's Save and Clear, buttons and remote (wefax-save-clear) ----

WFN = ("WeFax",)


def _fax_mean(path):
    """The WeFax view's fax area's mean grey (orch_cable.WEFAX_AREA)"""
    from PIL import Image
    y0, y1, x0, x1 = _oc().WEFAX_AREA
    im = Image.open(path).convert("L").crop((x0, y0, x1, y1))
    px = list(im.getdata())
    return sum(px) / max(1, len(px))


def _fax_drawn(empty, path):
    """Rows drawn in path's fax area that the empty screen (the picture empty) does not have: rows above the live row
    (the newest, drawn as it comes: the empty screen's lowest lit rows) with over 100 pixels 24 greys off the empty's.
    The area's mean grey moved under 1 for the 13 s a fax may key (16 s is the bench's limit): 11 rows of it are a strip
    of 5 at the bottom (12-06, both radios), the mean's 8 wanted a whole chart"""
    from PIL import Image
    y0, y1, x0, x1 = _oc().WEFAX_AREA
    e = Image.open(empty).convert("L")
    p = Image.open(path).convert("L")
    lit = [y for y in range(y0, y1) if sum(1 for x in range(x0, x1) if e.getpixel((x, y)) > 12) > 100]
    live = y1
    if lit and y1 - lit[-1] < 12:           # the lowest block of lit rows, near the bottom (the top edge is lit too)
        live = lit.pop()
        while lit and lit[-1] == live - 1:
            live = lit.pop()
    n = 0
    for y in range(y0, live):
        if sum(1 for x in range(x0, x1) if abs(e.getpixel((x, y)) - p.getpixel((x, y))) > 24) > 100:
            n += 1
    return n


def t_wefax_save_clear(o, s, l):
    """l's WeFax open in Cont on 14.100 USB, s sends 13 s of a chart through its TCI at 0.1 W: 7 s in, l's Save button
    (page 2) writes a PNG in /mnt/wefax and the fax goes on; after it 'wefax save' (the remote) writes another; Clear
    (page 1) leaves the fax area as the app's empty screen; a second fax, 'wefax clear' (the remote) empties it too.
    The test's faxes taken off the card"""
    import suite_air_b as ab
    import digimodes
    S, L = o.r[s], o.r[l]
    res = {}
    files0 = set(oa.ssh(L, "find /mnt/wefax -type f 2>/dev/null; true").split())
    try:
        with o.step(f"{l}'s WeFax open in Cont, both on 14.100 USB; its empty screen photographed") as st:
            with _changes(o):
                o.both_page("G")
                L.send("wefax open")
                L.wait("WeFax", lambda: oa.win(L) == "WeFax", 10)
                time.sleep(1.5)
                if ab.last_json(L, "wefax").get("plan"):
                    raise Refused(f"{l}'s WeFax Auto Plan is on")
                L.send("wefax cont")
                L.wait("Cont", lambda: ab.last_json(L, "wefax").get("auto") == 0, 5)
                o.both({"freq": ab.F_FAX, "mode": USB})
            L.send("wefax clear")
            time.sleep(1.0)
            empty = _pic(o, L, "wefax empty")
            res["empty"] = round(_fax_mean(empty), 1)
            st.confirm(str(res["empty"]))
        # 13 s: 16 s of audio keyed the sender a little longer than that, over the bench's 16 s limit (MAX_KEY_S),
        # and the Watch stopped the run (12-06); 6 s still play after the Save at 7 s
        x = ab.fax_audio([("chart", 13.0)])
        local = os.path.join(o.st.run_dir, f"fax_save_{s}.raw")
        secs = digimodes.write_raw(x, local)
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/tmp/bench_fax.raw"], check=True)
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "tci_tone_tx.py"), f"root@{S.host}:/tmp/tci_tone_tx.py"], check=True)

        def over(label, mid):
            def body(watch):
                th = threading.Thread(target=lambda: bench.tci_send(S, None, max_s=secs + 4, watch=watch,
                                                                    file="/tmp/bench_fax.raw", amp=0.5), daemon=True)
                th.start()
                time.sleep(7.0)
                if mid:
                    mid()
                th.join(secs + 10)
                if watch.why:
                    raise Refused(watch.why)
            H.over(o, s, l, ab.F_FAX, USB, label, body, pages=False)

        with o.step(f"7 s into the fax: {l}'s Save (page 2): a PNG written, the fax goes on") as st:
            saves0 = ab.last_json(L, "wefax").get("saves", 0)
            n_files = len(files0)
            mid_said = {}

            def save_mid():
                k = _find_label(L, r"^Save$", WFN)
                oa.press(L, k, WFN, rest=0.5)
                mid_said["saves"] = ab.last_json(L, "wefax").get("saves", 0)
            over(f"apps3-wefax-save {s}>{l}", save_mid)
            new = set(oa.ssh(L, "find /mnt/wefax -name '*.png' 2>/dev/null; true").split()) - files0
            rows = ab.last_json(L, "wefax").get("rows", 0)
            res["mid"] = {"saves": (saves0, ab.last_json(L, "wefax").get("saves", 0)), "png": sorted(new)[-1:],
                          "rows after": rows}
            if not new or ab.last_json(L, "wefax").get("saves", 0) <= saves0 or rows < 6:
                raise Refused(f"Save mid-fax: {res['mid']} ({n_files} files before)")
            st.confirm(str(res["mid"]))
        with o.step("'wefax save' (the remote): another PNG; Clear (page 1): the fax area as the empty screen") as st:
            before = set(oa.ssh(L, "find /mnt/wefax -name '*.png' 2>/dev/null; true").split())
            inked = _fax_drawn(empty, _pic(o, L, "wefax inked"))
            s0 = ab.last_json(L, "wefax").get("saves", 0)
            L.send("wefax save")
            L.wait("the save", lambda: ab.last_json(L, "wefax").get("saves", 0) > s0, 8)
            after = set(oa.ssh(L, "find /mnt/wefax -name '*.png' 2>/dev/null; true").split())
            k = _find_label(L, r"^Clear$", WFN)
            oa.press(L, k, WFN, rest=1.0)
            cleared = _fax_drawn(empty, _pic(o, L, "wefax cleared by its button"))
            res["remote_save"] = sorted(after - before)
            res["clear_button"] = {"rows drawn": inked, "after Clear": cleared}
            # a row of noise may come in the second after (Cont draws what it hears)
            if not res["remote_save"] or inked < 3 or cleared > 1:
                raise Refused(f"the remote's save {res['remote_save']}, Clear: {res['clear_button']}")
            st.confirm(f"{res['remote_save']}; {res['clear_button']}")
        with o.step("a second fax, 'wefax clear' (the remote): the fax area empty again") as st:
            over(f"apps3-wefax-clear {s}>{l}", None)
            inked = _fax_drawn(empty, _pic(o, L, "wefax second fax"))
            L.send("wefax clear")
            time.sleep(1.0)
            cleared = _fax_drawn(empty, _pic(o, L, "wefax cleared by the remote"))
            res["clear_remote"] = {"rows drawn": inked, "after clear": cleared}
            if inked < 3 or cleared > 1:
                raise Refused(f"'wefax clear': {res['clear_remote']}")
            st.confirm(str(res["clear_remote"]))
        return True, f"WeFax's Save mid-fax, the remote's save, Clear by its button and the remote on {l}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        new = set(oa.ssh(L, "find /mnt/wefax -type f 2>/dev/null; true").split()) - files0
        if new:
            oa.ssh(L, "rm -f " + " ".join(sorted(new)))
        oa.home_both(o)


# ---- PSK's macros sent, edited, deleted (psk-macros-tx) ----

def _digi_sizes(r):
    out = oa.ssh(r, "cd /mnt/digi_text 2>/dev/null && for f in *.txt; do echo \"$f $(wc -c < $f)\"; done; true")
    return dict(ln.split() for ln in out.split("\n") if len(ln.split()) == 2)


def t_psk_macro_tx(o, s, l):
    """PSK on both (memory 14.070; psk_macros.txt kept aside, s's QTH a test locator), s's macro BENCHX
    '<CALL> <CALL> DE <MYCALL> <RST> <RSTR> <QTH>' (the web), its DX call the listener's, RST snt 579 and rcvd 569: pressed it
    goes out at 0.1 W through the apps' TX path (tx_player's 'keyed' line in s's log, its TX meters) and the listener's
    text log has it expanded ('<l's call> DE <s's call> 579 569 JO22AB'); held, its name kept and its text edited
    ('BENCH EDITED' typed): in the file; held again, its text emptied: gone from the file and its button"""
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        cs, cl = H.TEST_CALLS[s], H.TEST_CALLS[l]
        with oa.file_kept(S, MACRO_FILES["psk"]), _kept_both(o, APP_FREQS), oa.cfg_kept(S, {"qth": "JO22ab"}):
            # the call twice, as PSK macros send it: an over's first characters may be lost at the receiver while it
            # locks on (12-06: 'ST DE Q1TST 579 569 JO22ab', 'Q DE Q2TST' and 'T LOG ONE CHECK' in other tests)
            st_, d = oa.http_json(S, "/api/macros/psk", "POST", {"name": "BENCHX",
                                                                "text": "<CALL> <CALL> DE <MYCALL> <RST> <RSTR> <QTH>"})
            if st_ != 200:
                raise Refused(f"{s}: the macro not added on the web: {st_} {str(d)[:100]}")
            _app_mem(o, ["PSK 14070000 3"])
            H.test_calls(o)
            oa.page_both(o, "A")
            o.both({"freq": F_TEST, "mode": USB})
            _open_app(o, 121, PSKN)
            _each(o, lambda n, r: oa.settled(r, quiet=1.0))
            with o.step(f"{s}: DX call {cl}, RST snt 579, RST rcvd 569") as st:
                _dx_set(S, PSKN, cl)
                k = _find_label(S, r"^RST\b(?! rcvd)", PSKN)
                oa.press(S, k, PSKN, hold=True, rest=0.6)       # 599; a press: 519 (the strength wraps), 7: 579
                for _ in range(7):
                    oa.press(S, k, PSKN, rest=0.6)
                snt = oa._label(S, k)
                rcvd = _rst(S, PSKN, "rcvd", hold=True)
                rcvd = _rst(S, PSKN, "rcvd", presses=1)
                for _ in range(5):
                    rcvd = _rst(S, PSKN, "rcvd", presses=1)
                res["reports"] = (snt, rcvd)
                if not snt.endswith("579") or not rcvd.endswith("569"):
                    raise Refused(f"{s}: the reports read {res['reports']}")
                st.confirm(str(res["reports"]))
            log0 = _digi_sizes(L)
            g0 = _log_n(S)
            with o.step(f"{s} presses BENCHX at 0.1 W: {l} decodes it expanded") as st:
                with _oc().session(o, f"apps3-psk-macro {s}>{l}", [s], 14070000) as watch:
                    _oc().role(o, s)
                    k = _find_label(S, r"^BENCHX$", PSKN)
                    t0 = time.time()
                    oa.press(S, k, PSKN, rest=0.5)
                    S.wait("on the air", lambda: S.tx or watch.why, 10)
                    S.wait("the macro sent", lambda: not S.tx or watch.why, 40)
                    frames = len(_oc().t_frames(S, t0))
                    o.roles = {H.A: "RX", H.B: "RX"}
                keyed = _log_lines(S, "tx_player: keyed", g0)
                res["tx"] = {"meter frames": frames, "tx_player": bool(keyed)}
                with _changes(o):
                    bench.close_apps(L)
                    bench.ensure(L, {"freq": _st(S, "freq", 0), "mode": _st(S, "mode")})
                want = f"{cl} DE {cs} 579 569 JO22AB"
                got = ""
                for _ in range(10):
                    now = _digi_sizes(L)
                    got = "".join(oa.ssh(L, f"tail -c +{int(log0.get(f, 0)) + 1} /mnt/digi_text/{f}")
                                  for f, size in sorted(now.items()) if int(size) > int(log0.get(f, 0)))
                    if oa.squash(want) in oa.squash(got):
                        break
                    time.sleep(3.0)
                res["decoded"] = " ".join(got.split())[-120:]
                if oa.squash(want) not in oa.squash(got) or not keyed or frames < 3:
                    raise Refused(f"the macro: {res['tx']}; {l} decoded {res['decoded']!r}, not {want!r}")
                st.confirm(f"{res['tx']}; {res['decoded']!r}")
            with o.step(f"{s}: BENCHX held and edited ('BENCH EDITED'), then held and emptied: gone") as st:
                # the editor asks the name first, then the text (dialog_psk.c), each window pre-filled and 'type'
                # replacing it with Enter: one 'type' renamed the macro and left the text window open (12-06)
                k = _find_label(S, r"^BENCHX$", PSKN)
                oa.press(S, k, PSKN, hold=True, rest=1.0)
                S.send("type BENCHX")               # the name kept
                time.sleep(1.0)
                S.send("type BENCH EDITED")         # the text
                time.sleep(1.5)
                edited = oa.ssh(S, f"grep '^BENCHX' {MACRO_FILES['psk']}; true").strip()
                k = _find_label(S, r"^BENCHX$", PSKN)
                oa.press(S, k, PSKN, hold=True, rest=1.0)
                S.send("type BENCHX")
                time.sleep(1.0)
                S.send("type ")                     # an empty text deletes it
                time.sleep(1.5)
                gone = oa.ssh(S, f"grep -c '^BENCHX' {MACRO_FILES['psk']}; true").strip()
                try:
                    _find_label(S, r"^BENCHX$", PSKN)
                    button = True
                except Refused:
                    button = False
                res["edit"] = {"edited": edited, "lines left": gone, "button": button}
                if "BENCH EDITED" not in edited or gone not in ("0", "") or button:
                    raise Refused(f"{s}: the macro's edit and delete: {res['edit']}")
                st.confirm(str(res["edit"]))
        return True, f"PSK's macro from {s}: sent expanded and decoded by {l}, edited, deleted: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- the Panel's FT8 list: its order and the distance's unit (ft8-list-order) ----

def t_ft8_list_order(o, s, l):
    """The FT8 app on both, the listener's QTH a test locator and Settings > Display > FT8/FT4 info 'country + km'
    (both put back): s plays two CQs with a grid through its TCI at 0.1 W ('CQ Q8TST JO33', 'CQ Q7TST JO44': made-up
    calls no country issues); the listener's Panel (headless) lists them with their distance in km; its wide button
    flips the order ('Newest on top'), kept after a reload; FT8/FT4 info 'country + mi': a third CQ ('CQ Q6TST JO55')
    listed in mi (the row's mi 1)"""
    nw = _mod("orch_cov_w_network")
    pa = _mod("orch_cov_p_apps")
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oa.cfg_kept(L, {"qth": "JO22ab", "ft8_info": 3}):
            with _oc().ft8_pair(o, f"apps3-ft8-list-order {s}>{l}", senders=[s]) as watch:
                with o.step(f"{s} plays two CQs with grids: {l} decodes both, the distance in km") as st:
                    _oc().role(o, s)
                    n0 = len(L.rows)
                    for text in ("CQ Q8TST JO33", "CQ Q7TST JO44"):
                        pa._a_ft8_msg(o, S, text, watch)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    L.wait("both decoded", lambda: len(_rows_since(L, n0, "TST JO")) >= 2, 12)
                    rows = _rows_since(L, n0, "TST JO")
                    res["rows"] = [(bench.msg(r), r.get("d"), r.get("mi")) for r in rows]
                    if any(not r.get("d") or r.get("mi") for r in rows):
                        raise Refused(f"{l}'s rows: {res['rows']} (a distance in km wanted)")
                    st.confirm(str(res["rows"]))
                with o.step(f"{l}'s Panel: the rows in km; the order flipped by the wide button, kept after a "
                            f"reload") as st:
                    with nw._page(L, "/panel") as (page, ctx):
                        nw._wait_page(page, "two decode rows", f"{nw.ROWS_JS}.length >= 2", 15)
                        nw._ft8_tab(page)
                        rows0, t0 = page.evaluate(nw.ROWS_JS), nw._text(page, "#ft-order")
                        km = [x for x in rows0 if "TST JO" in x and re.search(r"\b\d+\s*km\b", x)]
                        page.click("#ft-order")
                        time.sleep(0.5)
                        rows1, t1 = page.evaluate(nw.ROWS_JS), nw._text(page, "#ft-order")
                        page.reload(wait_until="domcontentloaded")
                        nw._wait_page(page, "rows again", f"{nw.ROWS_JS}.length >= 2", 15)
                        nw._ft8_tab(page)
                        rows2, t2 = page.evaluate(nw.ROWS_JS), nw._text(page, "#ft-order")
                        page.click("#ft-order")             # the order as found (this browser's own)
                    res["panel"] = {"km rows": len(km), "button": (t0, t1, t2), "flipped": rows1 == rows0[::-1],
                                    "kept": rows2[:len(rows1)] == rows1[:len(rows2)]}
                    if len(km) < 2 or not res["panel"]["flipped"] or t0 == t1 or t2 != t1:
                        raise Refused(f"{l}'s Panel: {res['panel']} ({rows0[:3]})")
                    st.confirm(str(res["panel"]))
                with o.step(f"FT8/FT4 info 'country + mi' on {l}: a third CQ listed in mi") as st:
                    bench.cfg_set(L, "ft8_info", 4)
                    _oc().role(o, s)
                    n1 = len(L.rows)
                    pa._a_ft8_msg(o, S, "CQ Q6TST JO55", watch)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    L.wait("decoded", lambda: _rows_since(L, n1, "Q6TST"), 12)
                    row = _rows_since(L, n1, "Q6TST")[-1]
                    with nw._page(L, "/panel") as (page, ctx):
                        nw._wait_page(page, "the third row", f"{nw.ROWS_JS}.some(x => x.includes('Q6TST'))", 15)
                        mi = [x for x in page.evaluate(nw.ROWS_JS) if "Q6TST" in x]
                    res["mi"] = {"row mi": row.get("mi"), "panel": mi[:1]}
                    if row.get("mi") != 1 or not mi or not re.search(r"\b\d+\s*mi\b", mi[0]):
                        raise Refused(f"{l} in miles: {res['mi']}")
                    st.confirm(str(res["mi"]))
        return True, f"{l}'s Panel FT8 list: distances in km and mi as the setting, the order flipped and kept: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001  (the headless browser's own errors)
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


# ---- RADE's Send: refused during another TX and where no TX, on top of rade-over's (rade-send) ----

def t_rade_send(o, s, l):
    """rade-over's whole over (Rec, over ready, refused with no callsign, Send at RADE's own 0.5 W with PWR untouched,
    the listener's SYNC and 'last over: <call>', Send again and Stop, Discard), then on s: a new over recorded; with
    its PTT held (0.1 W) Send keys nothing more ('RADE: not sent'); on 14.355 MHz (outside the 20 m band: s's PTT
    refused there first) Send keys nothing; Discard"""
    cw = _mod("orch_cov_w_cwtx")
    S = o.r[s]
    res = {}
    tci = {}
    try:
        with o.step(f"rade-over's checks {s}>{l}") as st:
            ok, says, data = cw.t_rade_over(o, s, l)
            res["rade_over"] = says
            if not ok:
                raise Refused(f"rade-over's part: {says}")
            st.confirm(says[:200])
        tci = oa._tci_hold(o)
        with _kept_both(o, APP_FREQS), oa.cfg_kept(S, {"rade_pwr": 5}):
            _app_mem(o, ["RADE 14236000 2"])
            oa.page_both(o, "A")
            o.both({"freq": 14236000, "mode": USB})
            oa.open_both(o, 128, "RADE", same=False)
            # the session at PWR's 0.1 W, as rade-over's: RADE's own Power (rade_pwr 5: 0.5 W) leaves PWR alone, and
            # w=0.5 had the TX gate want PWR at 0.5 W (12-06); the Watch takes RADE's 0.5 W under its 0.6 W line
            with _oc().session(o, f"apps3-rade-send {s}", [s], 14236000) as watch:
                _oc().role(o, s)
                with o.step(f"{s}: Rec 4 s, Stop: over ready") as st:
                    oa.press_label(S, r"^Rec", RDN, rest=0.5)
                    S.wait("recording (play 2)", lambda: _st(S, "play", 0) == 2, 3)
                    time.sleep(4.0)
                    oa.press_label(S, r"^Stop", RDN, rest=0.5)
                    ready = _until(lambda: re.search(r"over\s*ready", " ".join(cw._rade_text(o, S, "rade ready")
                                                                              .split()), re.I), 30, 2.0)
                    if not ready:
                        raise Refused(f"{s}: no 'over ready'")
                    st.confirm("over ready")
                with o.step(f"{s}'s PTT held at 0.1 W: Send sends nothing more ('RADE: not sent')") as st:
                    # judged by the player: its 'keyed' log line (the one each transmission it plays writes) and its
                    # refusal; the meter is evidence only. The X6100's PTT over at 0.1 W read 0.6 W at once on its own
                    # meter (12-06) where RADE's whole 0.5 W over reads 0.3 median, 0.5 at most: no line between them
                    played = "grep -c 'tx_player: keyed' /tmp/x6100_log.txt; true"
                    n0 = int((str(oa.ssh(S, played)).split() or ["0"])[0])
                    hold = o.hold()
                    t0 = time.time()
                    S.send(f"key PTT 1 {hold}")
                    S.wait("on the air (PTT)", lambda: S.tx or watch.why, 4)
                    t_send = time.time()
                    oa.press_label(S, r"^Send", RDN, rest=0.3)
                    S.send(f"key PTT 1 {hold}")
                    said = oa.wait_msg(S, t0, r"RADE: not sent|another transmission|on the air already", 6)
                    fr = _oc().t_frames(S, t0)
                    S.send("key PTT 0")
                    S.wait("off the air", lambda: not S.tx, 4)
                    n1 = int((str(oa.ssh(S, played)).split() or ["0"])[0])
                    res["during_tx"] = {"said": said, "player keyed": n1 - n0, "pwr": S.state.get("pwr"),
                                        "w_max before Send": max([x[1] for x in fr if x[0] < t_send] or [0]),
                                        "w_max after": max([x[1] for x in fr if x[0] >= t_send] or [0])}
                    if not said or n1 > n0:
                        raise Refused(f"{s}: RADE's Send under the PTT's over: {res['during_tx']}")
                    st.confirm(str(res["during_tx"]))
                with o.step(f"both on 14.355 USB: {s}'s PTT refused there; Send keys nothing") as st:
                    o.roles = {H.A: "RX", H.B: "RX"}
                    o.both({"freq": 14355000, "mode": USB})
                    _oc().role(o, s)
                    e0 = len(S.errs)
                    t1 = time.time()
                    S.send(f"key PTT 1 {o.hold()}")
                    time.sleep(1.5)
                    refused = [e for e in S.errs[e0:] if "no TX on 14.355" in e or "outside" in e]
                    S.send("key PTT 0")
                    if not refused or any(v for t, v in S.tx_hist if t >= t1):
                        raise Refused(f"{s}'s PTT on 14.355 not refused ({S.errs[e0:]}): Send not tried there")
                    oa.press_label(S, r"^Send", RDN, rest=0.3)
                    said = _until(lambda: [m for m in oa.msgs_since(S, t1) if re.search(r"No TX|not sent", m)], 8, 0.3)
                    keyed = any(v for t, v in S.tx_hist if t >= t1)
                    res["no_tx"] = {"ptt": refused[0], "said": said[:1], "keyed": keyed}
                    if keyed:
                        raise Refused(f"{s} keyed RADE on 14.355: {res['no_tx']}")
                    st.confirm(str(res["no_tx"]))
                oa.press_label(S, r"^Discard", RDN, rest=0.8)
        return True, f"RADE's Send {s}>{l}: {res['rade_over'][:100]}; refused under another TX and on 14.355", res
    except Refused as e:
        return False, str(e), res
    finally:
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass
        for r in o.r.values():
            r.take_control()
        oa.home_both(o)


# ---- Propagation's beacons (prop-open-close-restore, prop-beacons-schedule), the sender keyed by its own keyer ----

PRN = ("Propagation",)
BEACON_FREQS = [14100000, 18110000, 21150000, 24930000, 28200000]


def _bband(sel, t):
    """beacons.c beacon_band_of: the band beacon sel is on at t (-1 off our five)"""
    slot = int(t % 180) // 10
    b = (slot - sel) % 18
    return b if b < 5 else -1


def _follow_sel(samples, skip=2.0):
    """The beacons (0..17) whose schedule every (t, dial) sample fits, a sample within skip s after a slot's start left
    out (the retune's moment). Off our five bands Follow keeps the band it is on (dialog_propagation.c want_band), the
    last of the five, 28.200, once one of the beacon's slots was seen: taken as anything there, beacons 2 and 14 both
    fitted and the keyed step took the wrong one (12-06)"""
    out = []
    for sel in range(18):
        ok, hops, seen_on = True, 0, False
        for t, f in samples:
            if t % 10 < skip:
                continue
            b = _bband(sel, t)
            if b < 0:
                if seen_on and f != BEACON_FREQS[-1]:
                    ok = False
                    break
                continue
            seen_on = True
            if b >= 0:
                hops += 1
                if f != BEACON_FREQS[b]:
                    ok = False
                    break
        if ok and hops:
            out.append(sel)
    return out


def _dial_changes(samples):
    """samples' dial changes: [(s into the 3-minute round, Hz)]"""
    out, last = [], None
    for t, f in samples:
        if f != last:
            out.append((round(t % 180, 1), f))
            last = f
    return out


def _follow_misses(samples, skip=2.0):
    """The beacon samples fit best (the fewest samples off its schedule, as _follow_sel judges them) and its first five
    misses: (beacon, misses, [(s into the round, Hz seen, Hz wanted)])"""
    best = None
    for sel in range(18):
        miss, seen_on = [], False
        for t, f in samples:
            if t % 10 < skip:
                continue
            b = _bband(sel, t)
            want = BEACON_FREQS[b] if b >= 0 else (BEACON_FREQS[-1] if seen_on else None)
            seen_on = seen_on or b >= 0
            if want is not None and f != want:
                miss.append((round(t % 180, 1), f, want))
        if seen_on and (best is None or len(miss) < len(best[1])):     # one never on our bands fits anything
            best = (sel, miss)
    return (best[0], len(best[1]), best[1][:5]) if best else None


def _dials(r, secs):
    """[(this computer's time, r's dial)] every 0.2 s for secs"""
    out, end = [], time.time() + secs
    while time.time() < end:
        out.append((time.time(), _st(r, "freq", 0)))
        time.sleep(0.2)
    return out


def t_prop_beacons(o, s, l):
    """Propagation (open 126) on both from 14.200 USB: Beacons: CW on the Sweep band of the clock's 3-minute round
    (14.100 18.110 21.150 24.930 28.200); the next round's start moves both to the next band; with NTP's sync dropped
    (the clock set to itself) the header reads 'clock?'; Band: stays through the slots, pressed again the next band;
    Follow and the MFK a beacon on: the dial hops with that beacon's 10 s slots; s keyed by its own keyer (cwsend, 0.1
    W) across one of its hops: no retune while on the air, the hop right after; closed: 14.200 USB again. NTP started
    again after"""
    _clock_gate("a radio's NTP stopped and its clock marked unsynced")
    S = o.r[s]
    res = {}
    follow_apart = contextlib.ExitStack()
    try:
        oa.page_both(o, "A")
        o.both({"freq": F_TEST, "mode": USB})
        with o.step("Propagation open; Beacons: CW on the Sweep band of the clock") as st:
            oa.open_both(o, 126, "Propagation", same=False)

            def beacons(n, r):
                oa.press_label(r, r"^Beacons$", PRN, rest=1.0)
                # the mode is kept from before (a run cut in Follow opened the next one in Follow, 12-06): its key
                # (Sweep -> Band -> Follow) to Sweep first
                for _ in range(3):
                    if _label_of(r, r"^(Sweep|Band|Follow)$") in ("Sweep", ""):
                        break
                    oa.press_label(r, r"^(Band|Follow)$", PRN, rest=1.0)
                return oa.settled(r, quiet=1.0), _st(r, "mode"), _label_of(r, r"^(Sweep|Band|Follow)$")
            with bench.apart({"freq": bench.STEPPED}, "Propagation's beacons: each radio tuned by its own clock"):
                g = _each(o, beacons)
            want = BEACON_FREQS[int(time.time() // 180) % 5]
            res["beacons"] = g
            if any(v[0] not in BEACON_FREQS or v[1] != CW or v[2] != "Sweep" for v in g.values()):
                raise Refused(f"Beacons: {g}")
            if g[H.A][0] != want and time.time() % 180 > 5:
                raise Refused(f"Beacons on {g[H.A][0]}, the clock's Sweep band {want}")
            st.confirm(str(g))
        with o.step("Sweep: the next 3-minute round moves both to the next band") as st:
            nxt = (int(time.time() // 180) + 1) * 180
            band_next = BEACON_FREQS[int(nxt // 180) % 5]
            with bench.apart({"freq": bench.STEPPED}, "Propagation's Sweep: each radio retunes by its own clock"):
                time.sleep(max(0.0, nxt + 4 - time.time()))
                with _changes(o):
                    got = {n: oa.settled(r, quiet=1.0) for n, r in _both(o)}
            res["sweep"] = (band_next, got)
            if any(v != band_next for v in got.values()):
                raise Refused(f"after the round's start the dials {got}, not {band_next}")
            st.confirm(str(res["sweep"]))
        with o.step("NTP's sync dropped (the clock set to itself): the header 'clock?'") as st:
            for r in o.r.values():
                oa.ssh(r, "/etc/init.d/S49ntp stop >/dev/null 2>&1; python3 -c 'import time;"
                          "time.clock_settime(time.CLOCK_REALTIME, time.time())'")
            time.sleep(2.5)
            heads = {}
            for n, r in _both(o):
                # the beacons header row (y 125-150: 'BEACONS 14.100 ... clock? Sweep 20m 2:46'); 60-130 read the
                # app's title row above it and missed it (12-06)
                p, txt = oa.shot_text(o, r, "propagation header", box=(0, 122, 800, 156), psm=6)
                heads[n] = oa.ocr_has(txt, "clock?") or oa.ocr_has(txt, "clock")
            for r in o.r.values():
                oa.ssh(r, "/etc/init.d/S49ntp start >/dev/null 2>&1; true")
            res["clock?"] = heads
            if not all(heads.values()):
                raise Refused(f"no 'clock?' in the header with the clock unsynced: {heads}")
            st.confirm(str(heads))
        with o.step("Band: the dial stays through two slots; pressed again: the next band") as st:
            def band(n, r):
                # the band key ('Band 15m'): in Band mode the mode key reads 'Band' too, and '^Band' pressed it
                # (Band -> Follow, 12-06)
                oa.press_label(r, r"^Band\s+\d", PRN, rest=1.0)
                f0, lbl = oa.settled(r, quiet=1.0), _label_of(r, r"^Band\s+\d")
                mode = _label_of(r, r"^(Sweep|Band|Follow)$")
                return f0, lbl, mode
            with bench.apart({"freq": bench.STEPPED}, "Propagation's Band: each radio stepped by its own key"):
                b = _each(o, band)
                stay = {n: _dials(r, 22) for n, r in _both(o)}
                b2 = _each(o, band)
            res["band"] = (b, b2)
            for n in o.r:
                f0 = b[n][0]
                if b[n][2] != "Band" or any(f != f0 for _, f in stay[n]):
                    raise Refused(f"{n}: Band: {b[n]}, the dial over 22 s {sorted({f for _, f in stay[n]})}")
                i = BEACON_FREQS.index(f0)
                if b2[n][0] != BEACON_FREQS[(i + 1) % 5]:
                    raise Refused(f"{n}: Band again: {b2[n]} after {f0}")
            st.confirm(str(res["band"]))
        # Follow: each radio follows the beacon its MFK chose, which may not be the other's (12-06: 14 and 16, 14 and 0),
        # so their dials part as Follow starts (24.930 against 28.200, and _each's compare refused it) and stay apart
        # through the keyed step; one declaration over both, made alike again by the close
        follow_apart.enter_context(bench.apart({"freq": bench.STEPPED}, "Propagation's Follow: each radio follows "
                                                                        "its own beacon, its dial hopping with it"))
        with o.step("Follow, the MFK a beacon on: the dials hop with one beacon's slots") as st:
            def follow(n, r):
                for _ in range(3):
                    if _label_of(r, r"^(Sweep|Band|Follow)$") == "Follow":
                        break
                    oa.press(r, oa.fkey_of(r, r"^(Sweep|Band|Follow)$"), PRN, rest=0.8)
                oa.turn(r, "mfk", 1, PRN, rest=0.8)
                return _label_of(r, r"^(Sweep|Band|Follow)$")
            with _changes(o):
                oa.each(o, follow)
            H.alike(o, ("mode",))
            samples = {}

            # a whole 3-minute round and more: a beacon is on our five bands 5 slots of 18, and in 120 s the X6200's
            # (beacon 1) never was: its dial stood on 18.110 throughout (12-06)
            def watch_one(n, r):
                samples[n] = _dials(r, 190)
            oa.each(o, watch_one, wait=220)
            hops = {n: len({f for _, f in v}) for n, v in samples.items()}
            # each radio's retune after a slot's start: the beacons fitting its dials with the first 2 s of each slot
            # left out, else 2.5 to 4 s (the X6100's dials fitted none at 2 s, the X6200's beacon 14, 12-06: its band
            # change slower); its lag said, over 4 s none
            sels, lag = {}, {}
            for n, v in samples.items():
                for skip in (2.0, 2.5, 3.0, 3.5, 4.0):
                    sels[n] = _follow_sel(v, skip)
                    if sels[n]:
                        lag[n] = skip
                        break
            res["follow"] = {"sel": sels, "dials": hops, "retune within s": lag}
            if any(not v for v in sels.values()) or any(h < 2 for h in hops.values()):
                # for the next look: each radio's dial changes (s into the 3-minute round, Hz) and the beacon its
                # dials fit best with the first samples that do not (12-06: the X6100's changes fitted beacon 14 at
                # 0.2-0.8 s into its slots, yet the fit found none)
                res["follow"]["changes"] = {n: _dial_changes(v) for n, v in samples.items()}
                res["follow"]["misses"] = {n: _follow_misses(v) for n, v in samples.items() if not sels.get(n)}
                try:                        # the samples whole, for a replay of the fit
                    with open(os.path.join(_oc().run_dir(o), f"follow_{s}_{l}.json"), "w") as fh:
                        json.dump(samples, fh)
                except (OSError, AttributeError, TypeError):
                    pass
                raise Refused(f"Follow: {res['follow']}")
            st.confirm(str(res["follow"]))
        with o.step(f"{s} keyed by its keyer across one of its beacon's hops: no retune on the air, the hop after") as st:
            sel = sels[s][0]
            t = time.time() + 9         # the slot keyed in begins after now - 1 s: its settings made alike in it (below)
            while _bband(sel, t) == _bband(sel, t + 10) or _bband(sel, t + 10) < 0 or _bband(sel, t) < 0:
                t += 10
                if t > time.time() + 200:
                    raise Refused(f"no hop of beacon {sel} within 200 s")
            hop = (int(t // 10) + 1) * 10
            want_after = BEACON_FREQS[_bband(sel, hop + 3)]
            with bench.apart({"freq": bench.STEPPED}, "Propagation's Follow: the sender keyed holds its dial"):
                # each hop brings that band's memory on each radio, ATT and all (12-06: on 10 m the X6100's ATT came on,
                # the X6200's stayed off, and the Watch stopped the over): the receivers made alike in the slot keyed in,
                # 1.5 s after the hop into it
                time.sleep(max(0.0, hop - 8.5 - time.time()))
                o.both({"pre": 0, "att": 0})
                o.pair_alike()
                if time.time() > hop - 3.0:
                    raise Refused(f"the receivers made alike {time.time() - hop + 10:.1f} s into the slot: too late to "
                                  f"key before its hop")
                with _oc().session(o, f"apps3-prop-beacons {s}>{l}", [s], _st(S, "freq", 0)) as watch:
                    time.sleep(max(0.0, hop - 2.5 - time.time()))
                    _oc().role(o, s)
                    f_before = _st(S, "freq", 0)
                    t0 = time.time()
                    S.send("cwsend VVV VVV VVV")
                    S.wait("on the air", lambda: S.tx or watch.why, 3)
                    on = _dials(S, max(0.5, hop + 1.5 - time.time()))
                    keyed_then = bool(S.tx)
                    S.wait("off the air", lambda: not S.tx or watch.why, 15)
                    if watch.why and S.tx:
                        # the Watch stopped it while the keyer's message still ran: its role TX until it is off the
                        # air (12-06: set RX at once, the orc's guard saw 'x6100 TRANSMITS but its role is RX')
                        S.stop()
                        S.wait("off the air after the Watch's stop", lambda: not S.tx, 5)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    after = _moved(S, f_before, limit=6.0)
            moved_on_air = [f for t2, f in on if f != f_before and t2 > t0]
            res["tx_hold"] = {"beacon": sel, "hop at": _hms(hop), "before": f_before, "keyed past the hop": keyed_then,
                              "moved on the air": moved_on_air[:1], "after": after, "want": want_after}
            if not keyed_then or moved_on_air or after != want_after:
                raise Refused(f"{s} keyed across the hop: {res['tx_hold']}")
            st.confirm(str(res["tx_hold"]))
        with o.step("closed: 14.200 USB again on both") as st:
            with _changes(o):
                res["closed"] = _close_raw(o)
                follow_apart.close()
            if any(v != (F_TEST, USB) for v in res["closed"].values()):
                raise Refused(f"Propagation closed: {res['closed']}")
            st.confirm(str(res["closed"]))
        return True, f"Propagation's beacons: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                oa.ssh(r, "pidof ntpd >/dev/null || /etc/init.d/S49ntp start >/dev/null 2>&1; true")
            except (Refused, OSError, subprocess.SubprocessError):
                pass
        try:
            oa.home_both(o)
        finally:
            follow_apart.close()


# ---- FT8's Auto Sync on five stations played over the cable (ft8-auto-sync) ----

AUTO_SYNC_MSGS = ["CQ Q3TST JO11", "CQ Q4TST JO12", "CQ Q5TST JO13", "CQ Q6TST JO14", "CQ Q7TST JO15",
                  "CQ Q8TST JO16"]        # test calls (Q<digit>TST, not the radios' own Q1/Q2): six stations' votes
AUTO_SYNC_HZ = [600, 900, 1200, 1500, 1800, 2100]


def _five_stations(o, S, watch, slots):
    """S plays six FT8 stations at once (each its own call and audio frequency) through its TCI, in slots slots of
    one period in a row, each lined up by S's own clock as one station's would be"""
    import numpy as np
    import digimodes
    import suite_air_b as ab
    d = _oc().run_dir(o)
    mix = None
    for text, hz in zip(AUTO_SYNC_MSGS, AUTO_SYNC_HZ):
        x = ab.gen_ft8_24k(o.c, text, hz, d)
        mix = x if mix is None else mix[:min(len(mix), len(x))] + x[:min(len(mix), len(x))]
    on = np.flatnonzero(np.abs(mix) > 1e-3 * max(np.abs(mix).max(), 1e-9))
    mix = mix[max(0, on[0] - int(ab.FT8_LEAD * ab.FAX_FS)):on[-1] + int(0.1 * ab.FAX_FS)]
    mix = 0.45 * mix / max(np.abs(mix).max(), 1e-9)
    local = os.path.join(d, f"ft8six_{S.name}.raw")
    secs = digimodes.write_raw(mix, local)
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/tmp/bench_ft8six.raw"], check=True)
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "tci_tone_tx.py"), f"root@{S.host}:/tmp/tci_tone_tx.py"], check=True)
    off = ab.radio_offset(S.host) or 0.0
    for k in range(slots):
        slot = math.ceil((time.time() + off + 3.0) / 30.0) * 30.0      # the even slots: one period, as stations do
        ab.tci_play(S, "/tmp/bench_ft8six.raw", secs + 2, watch, radio_at=slot + 0.5 - ab.FT8_LEAD - ab.FT8_KEY_LAG)
        S.wait("off the air", lambda: not S.tx, 5)
        if watch.why:
            raise Refused(watch.why)


def t_ft8_auto_sync(o, s, l):
    """FT8's Auto Sync on the listener (its GPS / Clock switch on, put back), s playing six FT8 stations at once at
    0.1 W (made-up calls) in even slots: with NTP keeping the listener's clock the GUI's log says 'ft8: Auto Time Sync:
    median DT ... of N stations ... NTP keeps the clock' (N >= 5) and the clock stays; NTP stopped and the clock put
    0.6 s ahead: 'Auto Sync: clock moved -0.6 s by the decodes of N stations', the clock within 0.25 s of this
    computer's, the clock chip with it (hwclock); 2.3 s behind: 'too far: press Time Sync', the clock left; the log lines
    a minute apart or more; NTP started again"""
    _clock_gate("the listener's clock put 0.6 s ahead and 2.3 s behind with NTP stopped")
    S, L = o.r[s], o.r[l]
    res = {}
    stop = threading.Event()
    try:
        with oa.cfg_kept(L, {"ft8_auto_sync": 1}):
            with _oc().ft8_pair(o, f"apps3-ft8-auto-sync {s}>{l}", senders=[s]) as watch:
                g0 = _log_n(L)
                seen = []

                def poll():                     # when each new Auto Time Sync line came (the log has no times)
                    k = 0
                    while not stop.is_set():
                        try:
                            n = len(_log_lines(L, "Auto Time Sync", g0))
                        except (Refused, OSError, subprocess.SubprocessError):
                            n = k
                        if n > k:
                            seen.extend([time.time()] * (n - k))
                            k = n
                        stop.wait(5.0)
                threading.Thread(target=poll, daemon=True).start()
                with o.step(f"NTP keeping {l}'s clock: 'Auto Time Sync ... NTP keeps the clock', not moved") as st:
                    _oc().role(o, s)
                    off0 = oa._clock_off(L)
                    _five_stations(o, S, watch, 3)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    lines = _until(lambda: [x for x in _log_lines(L, "Auto Time Sync", g0) if "NTP keeps" in x], 70, 5)
                    off1 = oa._clock_off(L)
                    res["ntp"] = {"line": (lines or [""])[-1][-160:], "clock": (round(off0, 3), round(off1, 3))}
                    m = re.search(r"of (\d+) stations", res["ntp"]["line"])
                    if not lines or not m or int(m.group(1)) < 5 or abs(off1 - off0) > 0.2:
                        raise Refused(f"{l} with NTP: {res['ntp']}")
                    st.confirm(str(res["ntp"]))
                with o.step(f"NTP stopped, {l}'s clock 0.6 s ahead: moved by the decodes, the chip with it") as st:
                    oa.ssh(L, "/etc/init.d/S49ntp stop >/dev/null 2>&1; python3 -c 'import time;"
                              "time.clock_settime(time.CLOCK_REALTIME, time.time() + 0.6)'")
                    t0 = time.time()
                    _oc().role(o, s)
                    _five_stations(o, S, watch, 4)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    said = _until(lambda: [m for m in oa.msgs_since(L, t0) if "Auto Sync: clock moved" in m], 70, 3)
                    off = oa._clock_off(L)
                    chip = oa.ssh(L, "a=$(date +%s); b=$(hwclock -r -u -f /dev/rtc1 2>/dev/null | head -1); "
                                     "echo $a \"$b\"; true").strip()
                    res["moved"] = {"said": said[:1], "clock": round(off, 3), "chip": chip[:60]}
                    if not said or abs(off) > 0.25:
                        raise Refused(f"{l} 0.6 s ahead: {res['moved']}")
                    st.confirm(str(res["moved"]))
                # 2.3 s BEHIND: an on-time station starts ~1.2 s into the listener's waterfall here (keyed 0.5 s in,
                # plus the chain), and ft8_lib looks for a start from -1.6 s (10 symbols) to +3.2 s (20) with the data
                # inside the slot's 93 blocks: 2.3 s ahead put them near +3.5 s, nothing decoded, no line at all
                # (12-06). Behind they start near -1.1 s (the first Costas lost, the data all in), decoded, and the
                # step +2.3 s is past FTX_SYNC_STEP_MAX_S (2 s)
                with o.step(f"{l}'s clock 2.3 s behind: 'too far: press Time Sync', not moved") as st:
                    oa.ssh(L, "python3 -c 'import time;time.clock_settime(time.CLOCK_REALTIME, time.time() - 2.3)'")
                    t1 = time.time()
                    _oc().role(o, s)
                    _five_stations(o, S, watch, 4)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    said = _until(lambda: [m for m in oa.msgs_since(L, t1) if "too far" in m], 70, 3)
                    off = oa._clock_off(L)
                    res["far"] = {"said": said[:1], "clock": round(off, 3),
                                  "log": [x[-120:] for x in _log_lines(L, "Auto Time Sync", g0)][-2:]}
                    if not said or abs(off + 2.3) > 0.4:
                        raise Refused(f"{l} 2.3 s behind: {res['far']}")
                    st.confirm(str(res["far"]))
                with o.step("the log's Auto Time Sync lines a minute apart or more (seen every 5 s)") as st:
                    stop.set()
                    gaps = [round(b - a) for a, b in zip(seen, seen[1:])]
                    res["lines"] = {"n": len(seen), "gaps": gaps[:8]}
                    if len(seen) < 2 or min(gaps) < 45:
                        raise Refused(f"the Auto Time Sync lines: {res['lines']} (a minute apart wanted)")
                    st.confirm(str(res["lines"]))
        return True, f"Auto Sync on {l} from six stations over the cable: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        stop.set()
        try:
            oa.ssh(L, "/etc/init.d/S49ntp stop >/dev/null 2>&1; /etc/init.d/S49ntp start >/dev/null 2>&1; true")
        except (Refused, OSError, subprocess.SubprocessError):
            pass
        oa.home_both(o)


# ======== the owner's: antennas, accounts, hands, Bluetooth ========

def _owner_file(name, what):
    if not os.path.exists(os.path.join(bench.STATE, name)):
        raise Refused(f"needs the owner's word: {what} ({name} not there)")


def _ask(o, rs, text, cond, secs, every=1.0):
    """The owner's step on the radios' banners till cond() (or secs): True when it came"""
    o.st.ev(f"OWNER: {text}", "radio")
    for r in rs:
        r.send(f"banner OWNER: {text}"[:100])
    try:
        return bool(_until(cond, secs, every))
    finally:
        try:
            _mod("orch_cov_w_catsdr")._banner_back(o)     # the run's own banner again
        except Exception:  # noqa: BLE001  (a banner never stops a test)
            for r in rs:
                r.send("banner")


def t_js8_aprs(o):
    """JS8's APRS > on the air through a real JS8 APRS gateway: the owner, an antenna on the radio they choose and
    their own callsign on it (their word: owner_ok_js8_aprs), sends from APRS >: a grid beacon with a message, a POTA
    or SOTA spot of their own, an SMS, an e-mail and a Winlink message (each their choice of addressee); the test
    watches the radio: each frame sent ('@APRSIS GRID', 'CMD', ... in its own list), and a gateway's answer to the
    owner's call within 3 minutes of one"""
    H.owner_gate("hands", "an HF antenna on one radio and JS8's APRS > used by the owner with their own call")
    H.owner_gate("internet", "the APRS messages go on to APRS-IS through a JS8 gateway")
    _owner_file("owner_ok_js8_aprs", "JS8 APRS frames on the air with the owner's own callsign")
    res = {}
    try:
        n = next((m for m, r in _both(o) if oa.win(r) == "JS8"), None)
        if not n:
            if not _ask(o, o.r.values(), "OPEN JS8 ON THE RADIO WITH THE ANTENNA", lambda: any(
                    oa.win(r) == "JS8" for r in o.r.values()), 600, 2.0):
                raise Refused("JS8 not opened on either radio")
            n = next(m for m, r in _both(o) if oa.win(r) == "JS8")
        r = o.r[n]
        call = str(oa.cfg(r, "callsign")).upper()
        if re.fullmatch(r"Q\dTST", call):
            raise Refused(f"{n} carries a test call: APRS-IS takes no such call")
        o.roles = {n: "TX", _other(n): "RX"}
        kinds = [("GRID", r"@APRSIS\s+GRID"), ("SPOT", r"POTA|SOTA"), ("SMS", r"SMSGTE|SMS"), ("EMAIL", r"EMAIL|@"),
                 ("WINLINK", r"WLNK|WINLINK")]
        for kind, pat in kinds:
            with o.step(f"{n}: the owner sends APRS > {kind}: the frame out, a gateway's answer") as st:
                t0 = time.time()
                sent = _ask(o, [r], f"JS8 APRS > SEND A {kind} NOW", lambda: any(
                    str(m.get("fr", "")).upper() == call and re.search(pat, m.get("x") or "", re.I)
                    for at, m in list(r.js8_hist) if at >= t0), 600, 2.0)
                ans = _until(lambda: [m for at, m in list(r.js8_hist) if at >= t0 and
                                      call in (str(m.get("to", "")) + " " + (m.get("x") or "")).upper() and
                                      str(m.get("fr", "")).upper() != call], 180, 3.0)
                res[kind] = {"sent": sent, "answer": ((ans or [{}])[-1].get("x") or "")[:60]}
                if not sent:
                    raise Refused(f"{n}: no {kind} frame sent in 10 minutes")
                st.confirm(str(res[kind]))
        answered = [k for k, v in res.items() if v["answer"]]
        if not answered:
            return None, f"every APRS frame sent from {n}, no gateway's answer heard: {res}", res
        return True, f"JS8 APRS from {n}: every kind sent, gateways answered {answered}", res
    except Refused as e:
        return _err(e, res)
    finally:
        o.roles = {H.A: "RX", H.B: "RX"}
        oa.home_both(o)


def t_js8_translate(o, s, l):
    """JS8 at 0.1 W, the listener's GUI in Dutch (restarted, planned; put back), GhostNet's Translate arriving off
    (ghostnet.conf kept): s's English text with a call, a locator and a group in it, Translate (page 7) on its row:
    its 'NL:' line, the helper's cache key with the call, locator and group masked ([1]...); MyMemory's address blocked
    in /etc/hosts (kept, put back): Translate on a new text says 'No answer from MyMemory' (in Dutch: 'Geen antwoord
    van MyMemory'); the helper's cache saying the day's amount is used up: 'MyMemory's free translations of today are
    used up' (Dutch too); a cache of 310 texts: 300 kept
    after a translation. /etc/hosts and the cache put back"""
    H.owner_gate("internet", "JS8's translations through MyMemory (the message text only)")
    bt = _mod("orch_cov_w_btinput")
    S, L = o.r[s], o.r[l]
    res = {}
    lang0 = bt._lang(L)
    u = str(int(time.time()) % 9000 + 1000)
    try:
        with oa.file_kept(L, bt.GN_CONF, "/etc/hosts", bt.TR_CACHE):
            bt._restart_with(o, l, "its GUI in Dutch for the translations", bt._lang_sh("nl"))
            bt._gn_set(L, translate_rx=0)
            with _oc().js8_pair(o, f"apps3-js8-translate {s}>{l}") as watch:
                bt._js8_view(L, "Messages")
                cl = H.TEST_CALLS[l]

                def text_and_translate(words, needle):
                    _oc().role(o, s)
                    t0 = time.time()
                    _oc().js8_send(o, S, f"{cl} {words}", watch)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    if not _oc()._js8_heard(L, t0, needle, 30):
                        raise Refused(f"{l} did not decode {needle!r}")
                    t1 = time.time()
                    oa.press_label(L, r"^Trans", oa.JS8_NAMES, rest=1.0)
                    return t1
                with o.step("an English text with Q5TST, JO22 and @GHOSTNET: Translate: 'NL:', the three masked") as st:
                    t1 = text_and_translate(f"GOOD MORNING Q5TST JO22 @GHOSTNET THE WEATHER IS SUNNY {u}", u)
                    asked = _until(lambda: bt._tr_asked(L, "en|nl", u), 30, 2.0)
                    shown = asked and _until(lambda: bt._nl_line(o, L, "js8 translated"), 20, 4.0)
                    keys = [k for k in (json.loads(oa.ssh(L, f"cat {bt.TR_CACHE} 2>/dev/null || echo '{{}}'"))
                                        .get("done") or {}) if u in k]
                    masked = bool(keys) and "[" in keys[0] and not any(w in keys[0].upper() for w in
                                                                        ("Q5TST", "JO22", "@GHOSTNET"))
                    res["translated"] = {"asked": asked, "nl": shown, "masked": masked, "key": keys[:1]}
                    if not asked or not shown or not masked:
                        raise Refused(f"{l}: {res['translated']}")
                    st.confirm(str(res["translated"]))
                with o.step("MyMemory blocked: Translate on a new text: 'No answer from MyMemory'") as st:
                    oa.ssh(L, "echo '127.0.0.1 api.mymemory.translated.net' >> /etc/hosts")
                    t1 = text_and_translate(f"PLEASE CHECK IN TONIGHT {u}B", f"{u}B")
                    # the GUI is in Dutch here: its own words (po/nl.po) or the English
                    said = oa.wait_msg(L, t1, r"No answer from MyMemory|Geen antwoord van MyMemory", 25)
                    res["no_answer"] = said
                    st.confirm(said)
                with o.step("the day's amount used up (the cache's limit): 'free translations of today are used "
                            "up'") as st:
                    oa.ssh(L, f"python3 -c \"import json,time;json.dump({{'until': int(time.time()) + 7200, "
                              f"'done': {{}}}}, open('{bt.TR_CACHE}', 'w'))\"")
                    t1 = text_and_translate(f"SEE YOU ON THE NET {u}C", f"{u}C")
                    said = oa.wait_msg(L, t1, r"free translations of today are used up|"
                                                  r"gratis vertalingen van MyMemory voor vandaag zijn op", 25)
                    res["limit"] = said
                    st.confirm(said)
                with o.step("a cache of 310 texts: 300 kept after a translation") as st:
                    oa.ssh(L, "sed -i '/api.mymemory.translated.net/d' /etc/hosts")
                    oa.ssh(L, f"python3 -c \"import json;json.dump({{'until': 0, 'done': {{'en|nl|BENCH %d' % i: "
                              f"'BENCH %d' % i for i in range(310)}}}}, open('{bt.TR_CACHE}', 'w'))\"")
                    out = oa.ssh(L, f"x6100-translate ask nl 'GOOD EVENING ALL {u}D'; true").strip()
                    n = oa.ssh(L, f"python3 -c \"import json;print(len(json.load(open('{bt.TR_CACHE}'))['done']))\"; "
                                  "true").strip()
                    res["cache"] = {"helper": out[:60], "kept": n}
                    if not out.startswith("ok") or n != "300":
                        raise Refused(f"{l}: the helper's cache: {res['cache']}")
                    st.confirm(str(res["cache"]))
        return True, f"JS8's Translate on {l}: masked, 'NL:', no answer, the day's limit, 300 cached: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            if bt._lang(L) != lang0:
                bt._restart_with(o, l, "its GUI's language as found", bt._lang_sh(lang0))
        except (Refused, OSError, subprocess.SubprocessError) as e:
            o.st.ev(f"{l}: its language not put back: {e}", "bad")
        oa.home_both(o)


# ---- WSPR's TX % and TX next (wspr-tx-percent-next): WSPR opened by the owner (the remote may not open it) ----

WSN = ("WSPR",)


def _wspr_open_by_owner(o, why):
    if all(oa.win(r) == "WSPR" for r in o.r.values()):
        return
    if not _ask(o, o.r.values(), f"OPEN WSPR (APP > MODES > WSPR) ON THIS RADIO: {why}"[:90],
                lambda: all(oa.win(r) == "WSPR" for r in o.r.values()), 600, 2.0):
        raise Refused(f"WSPR not opened on both by the owner ({why})")
    _each(o, lambda n, r: oa.settled(r, quiet=1.5))


def _wspr_close(o):
    with _changes(o):
        for r in o.r.values():
            if oa.win(r) == "WSPR":
                r.take_control()
                r.send("close")
        for r in o.r.values():
            r.wait("WSPR closed", lambda r=r: oa.win(r) != "WSPR", 8)


def _txpct(r):
    return int(re.sub(r"\D", "", _label_of(r, r"^TX\s*\d") or "-1") or -1)


def t_wspr_tx_next(o, s, l):
    """WSPR opened at both radios by the owner (each time the banner asks), the test calls on (owner_ok_wspr_tx):
    TX next pressed: armed, pressed again: cancelled, nothing keyed; TX next and TX % round to 0: TX next cancelled;
    no callsign (cfg, reopened): TX % and TX next say 'set the callsign' and stay off; no locator: 'set the QTH
    locator'; a compound call (Q1TST/P): TX next armed, at the beacon's making 'can't be sent (plain call and locator
    only)', nothing keyed; then TX % 50 on s for six cycles (each beacon 111 s at WSPR's 0.1 W, the listener
    following): some cycles keyed and some not (random); TX % 0 and closed. Callsign and QTH put back"""
    H.owner_gate("hands", "WSPR opened at both radios (APP > Modes > WSPR) when the banners ask")
    _owner_file("owner_ok_wspr_tx", "WSPR beacons, 111 s keyed at 0.1 W into the pads, from WSPR opened at the radio")
    cs = _mod("orch_cov_w_catsdr")
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        H.test_calls(o)
        calls = {n: str(oa.cfg(r, "callsign")) for n, r in _both(o)}
        with _cfg_both(o, {"qth": "JO22ab", "wspr_tx_pct": 0, "wspr_dbm": 20}):
            _wspr_open_by_owner(o, "TX NEXT AND TX %")
            with o.step("TX next twice: armed, then cancelled; TX next and TX % round to 0: cancelled") as st:
                def nxt(n, r):
                    k = _find_label(r, r"^TX next", WSN)
                    oa.press(r, k, WSN, rest=0.8)
                    a = oa._label(r, k)
                    oa.press(r, k, WSN, rest=0.8)
                    b = oa._label(r, k)
                    oa.press(r, k, WSN, rest=0.8)
                    c = oa._label(r, k)
                    kp = _find_label(r, r"^TX\s*\d", WSN)
                    seen = []
                    for _ in range(5):
                        oa.press(r, kp, WSN, rest=0.8)
                        seen.append(_txpct(r))
                        if seen[-1] == 0:
                            break
                    return {"armed": a, "again": b, "re-armed": c, "pct": seen, "after": oa._label(r, k),
                            "keyed": bool(r.tx)}
                res["next"] = _each(o, nxt)
                for n, g in res["next"].items():
                    if "armed" not in g["armed"] or "armed" in g["again"] or "armed" not in g["re-armed"] or \
                            g["pct"][-1:] != [0] or "armed" in g["after"] or g["keyed"]:
                        raise Refused(f"{n}: TX next/TX %: {g}")
                st.confirm(str(res["next"]))
            _wspr_close(o)
            for what, values, said in (("no callsign", {"callsign": ""}, r"set the callsign"),
                                       ("no locator", {"qth": ""}, r"set the QTH locator")):
                with o.step(f"{what}: TX % and TX next say it and stay off") as st:
                    with _cfg_both(o, values):
                        time.sleep(bench.DB_SETTLE_S)
                        _wspr_open_by_owner(o, what.upper())

                        def refused(n, r):
                            t0 = time.time()
                            oa.press(r, _find_label(r, r"^TX\s*\d", WSN), WSN, rest=0.8)
                            a = oa.wait_msg(r, t0, said, 4)
                            t1 = time.time()
                            k = _find_label(r, r"^TX next", WSN)
                            oa.press(r, k, WSN, rest=0.8)
                            b = oa.wait_msg(r, t1, said, 4)
                            return {"pct": _txpct(r), "next": oa._label(r, k), "said": (a, b)}
                        g = _each(o, refused)
                        _wspr_close(o)
                    res[what] = g
                    if any(v["pct"] != 0 or "armed" in v["next"] for v in g.values()):
                        raise Refused(f"{what}: {g}")
                    st.confirm(str(g))
            with o.step("a compound call (test call /P): TX next armed, 'can't be sent' at the beacon, nothing keyed") as st:
                with oa.cfg_kept(S, {"callsign": f"{calls[s]}/P"}), oa.cfg_kept(L, {"callsign": f"{calls[l]}/P"}):
                    time.sleep(bench.DB_SETTLE_S)
                    _wspr_open_by_owner(o, "A COMPOUND CALL")
                    t0 = time.time()
                    _each(o, lambda n, r: oa.press(r, _find_label(r, r"^TX next", WSN), WSN, rest=0.8))
                    said = {n: _until(lambda r=r: [m for m in oa.msgs_since(r, t0) if "can't be sent" in m], 150, 2.0)
                            for n, r in _both(o)}
                    keyed = {n: any(v for t, v in r.tx_hist if t >= t0) for n, r in _both(o)}
                    _wspr_close(o)
                res["compound"] = {"said": said, "keyed": keyed}
                if not all(said.values()) or any(keyed.values()):
                    raise Refused(f"the compound call: {res['compound']}")
                st.confirm(str(res["compound"]))
            with o.step(f"TX % 50 on {s} for six cycles: some keyed, some not; TX % 0") as st:
                _wspr_open_by_owner(o, "TX % 50 ON THE SENDER")
                keyed = []
                with cs._air(o, f"apps3-wspr-tx-next {s}>{l}", s, l, 0.1, key_s=118, watch_w=0.1) as watch:
                    kp = _find_label(S, r"^TX\s*\d", WSN)
                    for _ in range(6):
                        if _txpct(S) == 50:
                            break
                        oa.press(S, kp, WSN, rest=0.8)
                    if _txpct(S) != 50:
                        raise Refused(f"{s}: TX % reads {_txpct(S)}, not 50")
                    for c in range(6):
                        t0 = math.ceil((time.time() + 1) / 120.0) * 120.0
                        time.sleep(max(0.0, t0 + 6 - time.time()))
                        on = any(v for t, v in S.tx_hist if t >= t0 - 1)
                        keyed.append(on)
                        if on:
                            S.wait("the beacon's end", lambda: not S.tx or watch.why, 125)
                        if watch.why:
                            raise Refused(watch.why)
                    while _txpct(S) != 0:
                        oa.press(S, kp, WSN, rest=0.8)
                    o.roles = {H.A: "RX", H.B: "RX"}
                _wspr_close(o)
                res["random"] = keyed
                if all(keyed) or not any(keyed):
                    raise Refused(f"TX % 50 over six cycles keyed {keyed}: not random")
                st.confirm(str(keyed))
        return True, f"WSPR's TX % and TX next on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            _wspr_close(o)
        except Refused:
            pass
        o.roles = {H.A: "RX", H.B: "RX"}
        oa.home_both(o)


# ---- RADE's Rec from the hand mic (rade-rec): the owner speaks ----

HOOK_RADE_LEVEL = ("needs a GUI hook: the remote's 'cfg? rade_rec_peak' (the last Rec's input peak in dBFS), so a Rec "
                   "with the built-in mic only is seen to carry nothing")


def t_rade_rec(o):
    """RADE (TCI clients held) on the radio the owner chooses: Rec, the owner speaks into the hand mic 5 s, Stop: the
    state's play 2 while it records (the receiver off: the hand mic into Linux), 'encoding' then 'over ready N s' (N
    about the time spoken, at most 60); a PTT under a Rec drops it ('recording dropped'); a Rec where the owner speaks
    into the built-in mic alone: nothing of it in the over (the Rec's input level, a GUI hook)"""
    H.owner_gate("hands", "the owner speaks into the hand mic for RADE's Rec, then into the built-in mic")
    cw = _mod("orch_cov_w_cwtx")
    res = {}
    tci = {}
    try:
        tci = oa._tci_hold(o)
        with _kept_both(o, APP_FREQS):
            _app_mem(o, ["RADE 14236000 2"])
            oa.page_both(o, "A")
            o.both({"freq": 14236000, "mode": USB})
            oa.open_both(o, 128, "RADE", same=False)
            with o.step("the owner: Rec, 5 s into the hand mic, Stop: play 2 meanwhile, 'over ready N s'") as st:
                t0 = time.time()
                if not _ask(o, o.r.values(), "RADE: PRESS REC, SPEAK 5 S INTO THE HAND MIC", lambda: any(
                        _st(r, "play", 0) == 2 for r in o.r.values()), 600, 0.5):
                    raise Refused("no Rec started at either radio")
                n = next(m for m, r in _both(o) if _st(r, "play", 0) == 2)
                r = o.r[n]
                r.wait("the Rec's end", lambda: _st(r, "play", 0) != 2, 90)
                secs = time.time() - t0
                ready = _until(lambda: re.search(r"over\s*ready\s*([0-9.]+)", " ".join(cw._rade_text(
                    o, r, "rade over ready").split()), re.I), 40, 2.0)
                res["rec"] = {"radio": n, "ready": ready.group(1) if ready else None, "secs": round(secs)}
                if not ready or not 1 <= float(ready.group(1)) <= 60:
                    raise Refused(f"{n}: the owner's Rec: {res['rec']}")
                st.confirm(str(res["rec"]))
            with o.step(f"{n}: a Rec, a PTT under it: dropped") as st:
                with _oc().session(o, f"apps3-rade-rec {n}", [n], 14236000) as watch:
                    _oc().role(o, n)
                    oa.press_label(r, r"^Rec", RDN, rest=0.5)
                    r.wait("recording", lambda: _st(r, "play", 0) == 2, 3)
                    t1 = time.time()
                    r.send(f"key PTT 1 {o.hold()}")
                    try:
                        said = oa.wait_msg(r, t1, r"recording dropped", 4)
                    finally:
                        r.send("key PTT 0")
                    r.wait("off the air", lambda: not r.tx or watch.why, 3)
                res["dropped"] = said
                st.confirm(said)
            with o.step(f"{n}: the owner records with the built-in mic alone: nothing in the over") as st:
                if not _ask(o, [r], "RADE: HANG UP THE HAND MIC, PRESS REC, SPEAK INTO THE RADIO 5 S, STOP",
                            lambda: _st(r, "play", 0) == 2, 600, 0.5):
                    raise Refused(f"{n}: no second Rec")
                r.wait("its end", lambda: _st(r, "play", 0) != 2, 90)
                try:
                    peak = str(oa.cfg(r, "rade_rec_peak"))
                except Refused:
                    return False, HOOK_RADE_LEVEL + f" (all else passed: {res})", res
                res["built_in_peak"] = peak
                if float(peak) > -50:
                    raise Refused(f"{n}: the built-in mic's Rec reached {peak} dBFS: not the hand mic's alone")
                st.confirm(peak)
        return True, f"RADE's Rec from the hand mic: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass
        for r in o.r.values():
            r.take_control()
        oa.home_both(o)


# ---- FreeDV Reporter (rade-freedv-reporter) ----

def t_rade_reporter(o):
    """FreeDV Reporter on each radio in turn (a test call and locator; rade_report, the message file and /etc/hosts
    kept): on: '<call> is on qso.freedv.org' and its helper running; held: a message typed, saved in
    /mnt/freedv_reporter.txt; closed: the helper gone; offline (qso.freedv.org blocked in /etc/hosts): Reporter on says
    'not connected ..., trying again' once, RADE goes on (open, no other note for a minute), the helper still there
    retrying; the owner asks a QSY from qso.freedv.org in a browser: 'asks for a QSY' shown, the dial unchanged"""
    _owner_file("owner_ok_publish", "a test call and locator published on the public FreeDV Reporter")
    H.owner_gate("internet", "FreeDV Reporter publishing a test call and a test locator on qso.freedv.org")
    H.owner_gate("hands", "a QSY request sent from qso.freedv.org in the owner's browser")
    res = {}
    tci = {}
    try:
        H.test_calls(o)
        tci = oa._tci_hold(o)
        for n, r in _both(o):
            out = res.setdefault(n, {})
            with oa.file_kept(r, "/mnt/freedv_reporter.txt", "/etc/hosts", APP_FREQS), \
                    oa.cfg_kept(r, {"qth": "GK00aa", "rade_report": 0}):
                _app_mem(o, ["RADE 14236000 2"])
                with o.step(f"{n}: RADE, Reporter on: on qso.freedv.org; held: its message saved; closed: gone") as st:
                    oa.open_both(o, 128, "RADE", same=False)
                    t0 = time.time()
                    oa.press_label(r, r"^Report", RDN, rest=1.0)
                    out["on"] = oa.wait_msg(r, t0, r"is on qso\.freedv\.org", 30)
                    out["helper"] = oa.ssh(r, "pidof -s freedv-reporter x6100-freedv-reporter python3 >/dev/null && "
                                              "echo up; true").strip()
                    t1 = time.time()
                    oa.press_label(r, r"^Report", RDN, hold=True, rest=1.0)
                    r.send("type BENCH TEST")
                    time.sleep(1.5)
                    out["message"] = oa.ssh(r, "cat /mnt/freedv_reporter.txt 2>/dev/null; true").strip()
                    oa.close_both(o)
                    time.sleep(3.0)
                    out["after_close"] = [m for m in oa.msgs_since(r, t1)][-2:]
                    if "BENCH TEST" not in out["message"]:
                        raise Refused(f"{n}: the Reporter's message: {out}")
                    st.confirm(str(out))
                with o.step(f"{n}: offline (qso.freedv.org blocked): 'not connected ... trying again' once, RADE goes "
                            f"on") as st:
                    oa.ssh(r, "echo '127.0.0.1 qso.freedv.org' >> /etc/hosts")
                    oa.open_both(o, 128, "RADE", same=False)
                    t2 = time.time()
                    said = oa.wait_msg(r, t2, r"not connected .*trying again", 40)
                    time.sleep(60)
                    notes = [m for m in oa.msgs_since(r, t2) if "Reporter" in m]
                    out["offline"] = {"said": said, "notes": len(notes), "open": oa.win(r)}
                    if len(notes) != 1 or oa.win(r) != "RADE":
                        raise Refused(f"{n}: offline: {out['offline']}")
                    oa.ssh(r, "sed -i '/qso.freedv.org/d' /etc/hosts")
                    st.confirm(str(out["offline"]))
                with o.step(f"{n}: the owner's QSY request from qso.freedv.org: shown, the dial unchanged") as st:
                    f0 = _fm(r)
                    t3 = time.time()
                    ok = _ask(o, [r], "SEND A QSY REQUEST TO THIS STATION FROM QSO.FREEDV.ORG", lambda: any(
                        "asks for a QSY" in m for m in oa.msgs_since(r, t3)), 600, 2.0)
                    out["qsy"] = {"shown": ok, "dial": (f0, _fm(r))}
                    oa.press_label(r, r"^Report", RDN, rest=1.0)
                    oa.close_both(o)
                    if not ok or _fm(r) != f0:
                        raise Refused(f"{n}: the QSY request: {out['qsy']}")
                    st.confirm(str(out["qsy"]))
        return True, f"FreeDV Reporter on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for t in tci.values():
            try:
                t.close()
            except OSError:
                pass
        for r in o.r.values():
            r.take_control()
        oa.home_both(o)


# ---- Field Ops' Spot on the DX cluster, the cluster a sink on the radio (field-spot-dx-cluster) ----

SPOT_PROGS = [("TOTA", "T", None, USB, "SSB"), ("MOTA", "M", None, USB, "SSB"), ("LLOTA", "K", None, USB, "SSB"),
              ("WCA", "C", "DL-01156", CW, "CW"), ("LH", "L", "BEL 002", USB, "SSB")]
SPOT_DIAL = {USB: 14285000, CW: 14040000}


def _spot(o, r, said_pat=r"spot|Spot"):
    """Spot pressed in Field Ops' activation (again when it asks for a second press): its message"""
    k = oa._to_label(r, r"^Spot", oa.FIELD_NAMES)
    t0 = time.time()
    oa.press_if(r, k, r"^Spot", oa.FIELD_NAMES, rest=1.0)
    said = oa.msgs_since(r, t0)
    if any("again" in m.lower() for m in said):
        k = oa.fkey_of(r, r"^Spot") or k
        oa.press_if(r, k, r"^Spot", oa.FIELD_NAMES, rest=1.0)
    return oa.msgs_since(r, t0)[-3:]


def t_field_cluster_spot(o):
    """Field Ops' Spot on the DX cluster, each radio's cluster pointed at a sink of the test's on the radio itself
    (orch_cov_p_apps' node: nothing leaves the radio; cluster.conf and Field Ops put back): an activation of TOTA, MOTA
    and LLOTA (references of the radio's list), WCA DL-01156 in CW, LH BEL 002 and TILES (the square the phone's
    position is in), each started on 14.285 USB (WCA on 14.040 CW) and Spot pressed: the sink gets 'DX <kHz> <call>
    TOTA <ref> SSB', 'WCA DL-01156 CW', 'LH ARLHS BEL 002 SSB', 'TILES <square> SSB'... Not here: POTA, SOTA, WWFF,
    WWBOTA and HOTA, whose spots go to their sites as well (the owner's public spots)"""
    pa = _mod("orch_cov_p_apps")
    res = {}
    pids = {}
    try:
        refs = oa._refs(o.r[H.A])
        with _kept_both(o, "/mnt/cluster.conf"), oa.field_kept(o):
            with o.step("each radio's DX cluster on the test's sink (127.0.0.1)") as st:
                for n, r in _both(o):
                    pids[n] = pa._c_sink_on(r)
                    pa._c_cluster_to_sink(r)
                time.sleep(6.0)
                st.confirm(str({n: pa._c_link(r) for n, r in _both(o)}))
            progs = list(SPOT_PROGS)
            first = next((x for x in refs.get("T", []) if x[2] is not None), None)
            if first is None:
                raise Refused("no TOTA reference with a position in the radio's list (TILES' square is taken there)")
            pos = (first[2], first[3])                  # TILES' square: where that reference is (the phone's position)
            square = oa._locator(*pos)
            for tile, t, ref, mode, word in progs + [("TILES", "G", None, USB, "SSB")]:
                if ref is None and tile != "TILES":
                    ref = oa._ref_of(refs, t)[0]
                if tile == "TILES":
                    oa._pos(o, pos, 20)
                    ref = square
                want = {"LH": f"LH ARLHS {ref} {word}"}.get(tile, f"{tile} {ref} {word}")
                with o.step(f"{tile} {ref}: started, Spot: the sink gets '{want}'") as st:
                    oa.align(o, SPOT_DIAL[mode], mode)
                    oa._field_open(o)

                    def one(n, r):
                        oa._field_tile(o, r, tile)
                        if tile != "TILES":
                            oa._field_type(r, r"^Ref", ref)
                            oa._fwait(r, f"{ref} chosen", lambda x: (x.get("ref_f") or ["", ""])[1].upper() ==
                                      ref.upper(), 8)
                        else:
                            oa._fwait(r, "the square", lambda x: (x.get("ref_f") or ["", ""])[1][:4].upper() ==
                                      square[:4].upper(), 20)
                        oa._start(o, r, (oa._fstate(r).get("ref_f") or ["", ref])[1])
                        t0 = time.time()
                        said = _spot(o, r)
                        lines = _until(lambda: [x["line"] for x in pa._c_dx_since(r, t0, tile if tile != "LH" else
                                                                                  "LH")], 20, 1.0)
                        oa._end(o, r)
                        oa._field_back(o, r)
                        return {"said": said, "dx": (lines or [""])[-1]}
                    got = _each(o, one, wait=150)
                    res[tile] = got
                    for n, g in got.items():
                        if oa.squash(want) not in oa.squash(g["dx"]):
                            raise Refused(f"{n}: {tile}'s spot on the cluster {g['dx']!r}, not with {want!r} "
                                          f"(it said {g['said']})")
                    oa.close_both(o)
                    st.confirm(str({n: g["dx"] for n, g in got.items()}))
        return True, f"Field Ops' spots on the DX cluster: {({k: v[H.A]['dx'] for k, v in res.items()})}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in _both(o):
            if n in pids:
                pa._c_sink_off(r, pids[n])
        oa.home_both(o)


# ---- Time Signal: WWV decoded, the clock set by it (timesig-decode-and-set-clock) ----

def _clock_set(r, ahead):
    oa.ssh(r, f"/etc/init.d/S49ntp stop >/dev/null 2>&1; python3 -c 'import time;"
              f"time.clock_settime(time.CLOCK_REALTIME, time.time() + {float(ahead)})'")


def _feed_wwv(o, minutes, label):
    """Both radios' Time Signal fed WWV of the real UTC for minutes (the remote's rxwav, bench_player.c), else the
    owner's HF antenna (asked once)"""
    sn = _mod("orch_cov_w_sentry")
    local = os.path.join(o.st.run_dir, f"wwv_{label}.wav")
    fed = sn._rxwav_both(o, local, sn._wwv_wav(local, minutes))
    if not all(fed.values()):
        H.owner_gate("hands", "an HF antenna on both radios for WWV (a GUI refused the fed recording, rxwav)")
    return fed


def t_timesig_clock(o):
    """Time Signal on both on WWV (the recording of the real UTC fed in by rxwav, else off the air through the
    owner's antenna), the Bluetooth GPS on (gps): NTP keeping the clock: the time decoded minute by minute (UTC and
    DUT1 on the screen), 'timesig: radio clock ... kept by NTP' in the log, the clock untouched; NTP stopped and the
    clock 20 s ahead: after two good minutes 'Time Signal: clock moved -20.x s by WWV', the clock within 1 s of this
    computer's and the clock chip with it; 90 s ahead: two minutes do not move it ('1 more minute'), the third does;
    the GPS keeping it (NTP stopped, a fix): left alone, 'kept by the GPS' logged. NTP started again"""
    H.owner_gate("gps", "the Bluetooth GPS on with a fix: the GPS-kept clock left alone by Time Signal")
    res = {}
    try:
        oa.page_both(o, "A")
        oa.open_both(o, 132, "Time Signal", same=False)
        with o.step("NTP keeping the clocks: three minutes of WWV: UTC and DUT1 decoded, 'kept by NTP', untouched") as st:
            g0 = {n: _log_n(r) for n, r in _both(o)}
            off0 = {n: oa._clock_off(r) for n, r in _both(o)}
            res["feed"] = _feed_wwv(o, 3, "ntp")
            time.sleep(190)
            for n, r in _both(o):
                lines = _log_lines(r, "timesig:", g0[n])
                p, txt = oa.shot_text(o, r, "timesig decoded", box=oa.WINDOW_BOX, psm=6)
                off = oa._clock_off(r)
                res[f"ntp {n}"] = {"lines": lines[-1:], "utc": bool(re.search(r"\d\d:\d\d", txt)),
                                   "dut1": oa.ocr_has(txt, "DUT1"), "moved": round(off - off0[n], 3)}
                if not any("kept by NTP" in x for x in lines) or not res[f"ntp {n}"]["utc"] or \
                        not res[f"ntp {n}"]["dut1"] or abs(off - off0[n]) > 0.3:
                    raise Refused(f"{n}: with NTP: {res[f'ntp {n}']}")
            st.confirm(str({k: v for k, v in res.items() if k.startswith("ntp")}))
        for ahead, need in ((20, 2), (90, 3)):
            with o.step(f"NTP stopped, the clocks {ahead} s ahead: moved by WWV after {need} good minutes, the chip "
                        f"with it") as st:
                t0 = time.time()
                for r in o.r.values():
                    _clock_set(r, ahead)
                _feed_wwv(o, need + 2, f"ahead{ahead}")
                early = {}
                time.sleep(60 * (need - 1) + 20)
                for n, r in _both(o):
                    early[n] = [m for m in oa.msgs_since(r, t0) if "clock moved" in m]
                moved = {n: _until(lambda r=r: [m for m in oa.msgs_since(r, t0) if "clock moved" in m], 200, 5.0)
                         for n, r in _both(o)}
                for n, r in _both(o):
                    off = oa._clock_off(r)
                    chip = oa.ssh(r, "a=$(date +%s); b=$(hwclock -r -u -f /dev/rtc1 2>/dev/null | head -1); "
                                     "echo $a \"$b\"; true").strip()
                    res[f"{ahead} s {n}"] = {"early": early[n][:1], "said": (moved[n] or [""])[-1], "clock": round(off, 2),
                                             "chip": chip[:60]}
                    if early[n] or not moved[n] or abs(off) > 1.0:
                        raise Refused(f"{n}: {ahead} s ahead: {res[f'{ahead} s {n}']}")
                st.confirm(str({k: v for k, v in res.items() if k.startswith(f"{ahead} s")}))
        with o.step("the GPS keeping the clock (NTP stopped, the GPS's fix): WWV leaves it, 'kept by the GPS'") as st:
            g1 = {n: _log_n(r) for n, r in _both(o)}
            for r in o.r.values():
                _clock_set(r, 0.0)
            _feed_wwv(o, 2, "gps")
            time.sleep(130)
            for n, r in _both(o):
                lines = _log_lines(r, "timesig:", g1[n])
                res[f"gps {n}"] = lines[-1:]
                if not any("kept by the GPS" in x for x in lines):
                    raise Refused(f"{n}: with the GPS: {lines[-2:]}")
            st.confirm(str({k: v for k, v in res.items() if k.startswith("gps")}))
        return True, f"Time Signal on both: decoded, NTP's clock left, the clock set by WWV, the GPS's left: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            try:
                r.send("rxwav stop")
                oa.ssh(r, "/etc/init.d/S49ntp start >/dev/null 2>&1; true")
            except (Refused, OSError, subprocess.SubprocessError):
                pass
        oa.home_both(o)


# ---- Bluetooth CAT: SPP, its port's 19200 8N1, transceive (btcat-spp) ----

def t_btcat_spp(o, tgt):
    """tgt's Bluetooth CAT, the other radio its host (bt): SDP's Serial Port (0x1101) on RFCOMM channel 1 and the
    alias its model; paired in its 3-minute window (Just Works), channel 1 answers 'FE FE A4 E0 19 00 FD' with
    'FE FE E0 A4 19 00 A4 FD', one client; the USB CAT port (/dev/ttyS2, btcat's) at 19200 8N1; a dial change on tgt
    goes to the Bluetooth client as a transceive frame (to 00) with the new frequency; the link closed: no client.
    Not here: USB with up to three Bluetooth clients at once (three hosts and a USB cable to a computer)"""
    H.owner_gate("bt", f"the other radio paired with the {tgt} over Bluetooth as its CAT host, removed after")
    cs = _mod("orch_cov_w_catsdr")
    host = _other(tgt)
    R = o.r[tgt]
    res = {}
    link = None
    try:
        with o.step(f"{tgt}: SDP's Serial Port on channel 1, its alias; the USB CAT port 19200 8N1") as st:
            alias = re.search(r"Alias:\s*(\S+)", oa.ssh(R, "bluetoothctl show 2>/dev/null; true", 20))
            sdp = oa.ssh(R, "sdptool browse local 2>/dev/null; true", 30)
            spp = re.search(r"Service Name: Serial Port.*?Channel: (\d+)", sdp, re.S)
            tty = oa.ssh(R, "stty -F /dev/ttyS2 -a 2>/dev/null | head -3; true")
            res.update(alias=alias and alias.group(1), spp=spp and spp.group(1),
                       tty={"19200": "19200" in tty, "cs8": "cs8" in tty, "-parenb": "-parenb" in tty,
                            "-cstopb": "-cstopb" in tty})
            if not alias or alias.group(1).upper() != tgt.upper() or not spp or spp.group(1) != "1" or \
                    "0x1101" not in sdp or not all(res["tty"].values()):
                raise Refused(f"{tgt}: {res}")
            st.confirm(str(res))
        with cs._bt_pairing(o, host, tgt, res) as (a_t, a_h):
            with o.step(f"{host} paired: 19 00 answered A4, one client; a dial change: a transceive frame") as st:
                link = cs._BtLink(o.r[host], "civ", a_t, 1)
                civ = cs._Civ(link)
                a = civ.ask("1900", 2.5)
                clients = oa.ssh(R, "cat /tmp/btcat.clients 2>/dev/null; true").strip()
                t0 = time.time()
                with bench.apart({"freq": 1000}, f"apps3-btcat-spp {tgt}: its dial moved 1 kHz for the transceive"):
                    f0 = _st(R, "freq", 0)
                    bench.ensure(R, {"freq": f0 + 1000})
                    time.sleep(2.0)
                    notes = civ.notices(t0)
                    bench.ensure(R, {"freq": f0})
                want = cs._bcd_le(f0 + 1000, 5)
                res.update(id=a, clients=clients, notices=notes[:3])
                if a != "1900a4" or clients != "1" or not any(want in x for x in notes):
                    raise Refused(f"{tgt}: id {a!r}, clients {clients!r}, transceive {notes[:3]} (want {want})")
                st.confirm(f"A4, one client, transceive {notes[:1]}")
            with o.step(f"the link closed: {tgt}'s clients 0") as st:
                link.close()
                link = None
                time.sleep(1.5)
                res["after"] = oa.ssh(R, "cat /tmp/btcat.clients 2>/dev/null; true").strip()
                if res["after"] != "0":
                    raise Refused(f"{tgt}: clients {res['after']!r} after the link closed")
                st.confirm("0")
        return True, f"{tgt}'s Bluetooth CAT: SPP on channel 1, 19200 8N1, A4, transceive to the client", res
    except Refused as e:
        return _err(e, res)
    finally:
        if link is not None:
            link.close()
        oa.home_both(o)


# ======== what each test covers, its rows ========

COVERS = {
    "apps3-squelch-hold": (["app-squelch-auto-open"], []),
    "apps3-wefax-vol": (["wefax-vol-knob"], []),
    "apps3-ft8-dials": (["ft8-open-preset-freq", "ft2-frequencies", "digi-app-reopen-last-freq"], []),
    "apps3-timesig-wwv": (["timesig-open-tunes-wwv", "timesig-f1-frequency"], []),
    "apps3-field-open": (["field-open-close"], []),
    "apps3-channels-press": (["channels-press-tunes"], []),
    "apps3-cb": (["cb-open", "cb-plans", "cb-mode", "cb-tune-channel", "cb-knob-channels"], []),
    "apps3-cluster-toggles": (["cluster-band-all-toggle", "cluster-order-freq-time"], []),
    "apps3-birdie": (["birdie-scan", "birdie-clear", "birdie-marks-notch"], []),
    "apps3-onair-show": (["onair-show-filter"], []),
    "apps3-js8-open": (["js8-open"], []),                       # the DSP's off: the cfg? rx_dsp_off hook
    "apps3-navtex-open": (["navtex-open"], []),
    "apps3-sstv-open": (["sstv-open-freq"], []),
    "apps3-psk-open": (["psk-open"], []),
    "apps3-olivia-open": (["olivia-open"], []),
    "apps3-digi-freqs": (["digi-freq-band-plan", "digi-freq-own-web"], []),
    "apps3-macros-web": (["psk-macros-files-web"], []),
    "apps3-rade-listener": (["rade-open-requires-listener"], []),
    "apps3-ghostnet-web": (["ghostnet-regional-group", "ghostnet-own-net", "ghostnet-web-page",
                            "ghostnet-nets-override"], []),
    "apps3-wsjtx-logs": (["wsjtx-udp-other-logs"], []),
    "apps3-digi-log": (["psk-log-qso", "jtty-log-qso"], []),
    "apps3-winlink-files": ([], ["winlink-storage-and-cli"]),    # not: a new image asking again
    "apps3-js8-aprs": (["js8-aprs"], []),
    "apps3-rade-rec": (["rade-rec"], []),                       # the built-in mic: the cfg? rade_rec_peak hook
    "apps3-rade-reporter": (["rade-freedv-reporter"], []),
    "apps3-field-cluster-spot": ([], ["field-spot-dx-cluster"]),  # not: POTA/SOTA/WWFF/WWBOTA/HOTA's site spots
    "apps3-timesig-clock": (["timesig-decode-and-set-clock"], []),
    "apps3-btcat-spp": ([], ["btcat-spp"]),                     # not: USB and three Bluetooth clients at once
    "apps3-wsjtx-decode": (["wsjtx-udp-app"], []),
    "apps3-ft8-timing": (["ft8-tx-timing"], []),
    "apps3-ft8-nonstd": (["ft8-nonstandard-calls"], []),
    "apps3-js8-queries": (["js8-directed-queries"], []),
    "apps3-wefax-save-clear": (["wefax-save-clear"], []),
    "apps3-psk-macro-tx": (["psk-macros-tx"], []),
    "apps3-ft8-list-order": (["ft8-list-order"], []),
    "apps3-rade-send": (["rade-send"], []),
    "apps3-prop-beacons": (["prop-open-close-restore", "prop-beacons-schedule"], []),
    "apps3-ft8-auto-sync": (["ft8-auto-sync"], []),
    "apps3-js8-translate": (["js8-translate"], []),
    "apps3-wspr-tx-next": (["wspr-tx-percent-next"], []),
}

ROWS = [
    # (name, fn, est s, role, what)
    ("apps3-squelch-hold", t_squelch_hold, 180, "both RX", "WeFax opens a squelch of 4 and says so, gives it back on "
     "closing, kept through a GUI restart with WeFax open; a squelch changed meanwhile stays"),
    ("apps3-wefax-vol", t_wefax_vol, 90, "both RX", "WeFax's VOL knob: a click changes its control, a press switches "
     "to another control; put back"),
    ("apps3-ft8-dials", t_ft8_dials, 300, "both RX", "FT8 14.074 USB-D and its band keys, reopened where left; FT4; "
     "FT2's eleven dials; PSK and JS8 reopened where left"),
    ("apps3-timesig-wwv", t_timesig_wwv, 90, "both RX", "Time Signal on WWV in AM, F1's six frequencies round, F1 "
     "held back, the dial given back"),
    ("apps3-field-open", t_field_open, 120, "both RX", "Field Ops: the main knob tunes, the MFK chooses, GEN and "
     "Radio leave"),
    ("apps3-channels-press", t_channels_press, 90, "both RX", "Channels with LOCK on: an MFK press tunes a test "
     "channel whole (frequency, mode, AGC, PRE, ATT), closes, LOCK stays"),
    ("apps3-cb", t_cb, 420, "both RX", "CB: channel 19, the main knob 22-23-24, Free, LOCK, Mode's round, Germany's "
     "FM-only 50, the ten plans' channel 1, closed in place (receive only)"),
    ("apps3-cluster-toggles", t_cluster_toggles, 240, "both RX", "the Cluster's Band/All and Order on the labels and "
     "the shared settings; the rows by time and by frequency (a cluster of the bench's own)"),
    ("apps3-birdie", t_birdie, 1800, "both RX", "Birdie Cal: the scan through the bands, Stop, the list full at 2048, "
     "Clear, Marks + notch in USB/LSB/USB-D (test lists; GUIs restarted)"),
    ("apps3-onair-show", t_onair_show, 120, "both RX", "On the Air's Show round, each kind tuned only, held back"),
    ("apps3-js8-open", t_js8_open, 120, "both RX", "JS8 from 7.100 LSB: 7.078 USB-D, 200-3000 Hz, the 7 W limit said, "
     "the base's DSP off (a GUI hook), its band keys; closed as before"),
    ("apps3-navtex-open", t_navtex_open, 120, "both RX", "NavTex: 518, 490, 4209.5 kHz, DSC 2187.5 kHz, given back"),
    ("apps3-sstv-open", t_sstv_open, 150, "both RX", "SSTV: its eleven calling frequencies, LSB below 10 MHz"),
    ("apps3-psk-open", t_psk_open, 90, "both RX", "PSK 14.070 USB-D, nothing sent in 30 s, its band keys, given back"),
    ("apps3-olivia-open", t_olivia_open, 150, "both RX", "Olivia 14.071 USB-D, its band keys, Mode's round with "
     "Contestia, given back"),
    ("apps3-digi-freqs", t_digi_freqs, 240, "both RX", "PSK/Olivia dials of regions 1-3; own dials from the web "
     "(replacing 14.070, 60 m added, USB-D, labelled), deleted"),
    ("apps3-macros-web", t_macros_web, 90, "both RX", "the web's PSK and Olivia macros in their files and on the apps' "
     "buttons"),
    ("apps3-rade-listener", t_rade_listener, 60, "both RX", "RADE refused with no listener, opened with a TCI client "
     "('Speech to: TCI / browser (1)')"),
    ("apps3-ghostnet-web", t_ghostnet_web, 420, "both RX", "the GhostNet page: reminder, own net, regional group "
     "(typed, none), an own schedule; the JS8 popup shows them"),
    ("apps3-wsjtx-logs", t_wsjtx_logs, 90, "both RX", "WSJT-X UDP types 5 and 12 for QSOs logged with FT8 closed; "
     "none with enabled=0"),
    ("apps3-digi-log", t_digi_log, 600, "both RX", "Log QSO in PSK31/63, Olivia, Contestia, JTTY: refusals, RST, the "
     "day's ADIF, UDP, Wavelog (a stand-in), an activation's log"),
    ("apps3-winlink-files", t_winlink_files, 180, "both RX", "Winlink's files and command line; the password in "
     "neither Backup nor Files"),
    ("apps3-js8-aprs", t_js8_aprs, 3600, "TX by the owner (their own JS8 APRS frames), the other RX", "JS8 APRS > "
     "through a real gateway: grid, spot, SMS, e-mail, Winlink sent, a gateway's answer (the owner)"),
    ("apps3-rade-rec", t_rade_rec, 900, "one radio keyed briefly (PTT at 0.1 W), the other RX", "RADE's Rec from "
     "the hand mic by the owner: play 2, over ready; a PTT drops it; the built-in mic carries nothing (a GUI hook)"),
    ("apps3-rade-reporter", t_rade_reporter, 1500, "both RX", "FreeDV Reporter: on, its message, closed, offline, a "
     "QSY request shown only (the owner's internet and browser)"),
    ("apps3-field-cluster-spot", t_field_cluster_spot, 900, "both RX", "Field Ops' Spot on the DX cluster (a sink on "
     "the radio): TOTA, MOTA, LLOTA, WCA in CW, LH, TILES"),
    ("apps3-timesig-clock", t_timesig_clock, 1500, "both RX", "Time Signal on WWV: decoded, NTP's clock left, the "
     "clock set after two (three) minutes, the chip, the GPS's clock left"),
]

PAIRS = [
    # (name, fn(o, s, l), est s, what): "name x6100>x6200" and "name x6200>x6100"
    ("apps3-wsjtx-decode", t_wsjtx_decode, 150, "WSJT-X UDP from the listener: Heartbeat, Status, the CQ's Decode, a "
     "logged QSO"),
    ("apps3-ft8-timing", t_ft8_timing, 420, "FT8/FT4 TX timing: on time, 1 s late (part left out), 3 s late (next "
     "slot), FT4's 1 s, a late first look 'not sent' and its retry"),
    ("apps3-ft8-nonstd", t_ft8_nonstd, 120, "a Q test call's CQ decoded by the radio and by WSJT-X's jt9"),
    ("apps3-js8-queries", t_js8_queries, 900, "JS8's Query > one-press messages, answered by the listener's AUTO"),
    ("apps3-wefax-save-clear", t_wefax_save_clear, 240, "WeFax's Save mid-fax, the remote's save, Clear by its button "
     "and the remote"),
    ("apps3-psk-macro-tx", t_psk_macro_tx, 240, "a PSK macro's tokens expanded on the air; edited, deleted"),
    ("apps3-ft8-list-order", t_ft8_list_order, 300, "the Panel's FT8 list: distance in km and mi, the order flipped "
     "and kept"),
    ("apps3-rade-send", t_rade_send, 420, "RADE's Send whole: rade-over's, refused under another TX and on 14.355"),
    ("apps3-prop-beacons", t_prop_beacons, 700, "Propagation's beacons: Sweep, clock?, Band, Follow, no retune while "
     "the sender is keyed, the dial given back"),
    ("apps3-ft8-auto-sync", t_ft8_auto_sync, 600, "FT8's Auto Sync from six stations played over the cable: NTP's "
     "clock left, 0.6 s moved, 2.3 s too far"),
    ("apps3-js8-translate", t_js8_translate, 900, "JS8's Translate: masked, 'NL:', no answer, the day's limit, 300 "
     "cached (the owner's internet)"),
    ("apps3-wspr-tx-next", t_wspr_tx_next, 2400, "WSPR's TX next and TX %: cancelled, refused without call or "
     "locator, a compound call, random cycles (WSPR opened by the owner)"),
]


def tests(Test, A, B):
    """orch's Test rows of this module: ROWS on both radios at once (their roles as said), btcat-spp for each radio,
    PAIRS one way each (the sender at 0.1 W)"""
    out = [Test(name, role, what, oa._vfo_kept(fn), est) for name, fn, est, role, what in ROWS]
    for n in (A, B):
        out.append(Test(f"apps3-btcat-spp {n}", "both RX", f"the {n.upper()}'s Bluetooth CAT from the other radio: SPP "
                        f"on channel 1, 19200 8N1, A4, a transceive frame to the client",
                        oa._vfo_kept(lambda o, n=n: t_btcat_spp(o, n)), 300))
    for name, fn, est, what in PAIRS:
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what,
                            oa._vfo_kept(lambda o, fn=fn, s=s, l=l: fn(o, s, l)), est))
    return out
