"""The third wave's system, network, Bluetooth, Settings, main screen and SDR features (2026-11-28, the writers' group
"sys3"): those no orc test covered (their earlier results came from the 1:1 suite's batches, which the orc does not
run) and those orc tests covered only in part. Each test here confirms its feature whole, doing again what the suite's
check or the partial test did where it needs to, and the rest after it.

Read from the radios' own answers wherever they give one: the remote's state, `cfg?` and `focus?`, the web API (port
80, the radio's own name as Host), the logs and files over SSH, the daemons' own words; a picture of the screen read
with tesseract only for what has no other way. A script of the radio's own whose decision cannot be provoked on the
bench (the X6200's WiFi channel rule, btcat-ctl's Bluetooth off, the restores of a newly written card) is run as it is
in a folder of its own on the radio (/tmp/bench_*), its paths and the programs it calls (bluetoothctl, iw, gdbus)
stood in for there, the real ones never touched: Bluetooth is never powered off (the X6200's WiFi stalls), no network
setting is changed, nothing is written over the radio's own pairings, keys or networks.

Nothing here reboots a radio or switches it off: what does (the GUI watch's restart, the boot sound) or needs hands
(an SDR plugged in, a paddle, the owner's voice, a PC on Bluetooth) is behind H.owner_gate. A GUI restart is planned
and one SSH command (orch_cov_apps.gui_restart). The tests whose role says TX send through the bench's gates (the
cable's word, 0.1 W, amateur bands, one radio at a time). Every setting or file a test changes is put back as found,
also when the test fails (kept first in /mnt/bench_backups on the radio where it is a file). Every test ends with both
radios on the Sentry's page A, alike.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import importlib
import json
import math
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets orch_cov_x_sys3.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(os.path.dirname(HERE))
BK = "/mnt/bench_backups"
SET = ("Settings",)
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError)
TOP_BAR = (0, 0, 800, 46)               # the classic screen's top bar: the clock, the battery, the temperature
STRIP_BOX = (0, 62, 800, 118)           # the classic screen's frequency strip
UPPER_BOX = (0, 40, 800, 210)           # the frequency strips of every theme (Black Metal's two VFOs too)


# ---- small helpers ----

def _m(name):
    """A committed module of the bench, its H the running orc's (orch.py sets it at its start; set here if not yet)"""
    mod = importlib.import_module(name)
    if hasattr(mod, "H") and getattr(mod, "H", None) is None:
        mod.H = H
    return mod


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


def _kv(text):
    """'key=value' lines into a dict"""
    out = {}
    for ln in str(text).splitlines():
        k, sep, v = ln.partition("=")
        if sep:
            out[k.strip()] = v.strip()
    return out


def _int(v, default=-1):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def _err(e):
    return str(e) if isinstance(e, Refused) else f"{type(e).__name__}: {e}"


def _until(cond, secs, every=1.0):
    """cond() polled till it holds (a radio not answering counts as not yet): True, or False after secs"""
    end = time.time() + secs
    while True:
        try:
            if cond():
                return True
        except CATCH:
            pass
        if time.time() > end:
            return False
        time.sleep(every)


def _gui_log(r, pattern):
    """The GUI log's lines (this run: /tmp/x6100_log.txt) matching pattern (grep -E)"""
    out = _ssh(r, f"grep -E {shlex.quote(pattern)} /tmp/x6100_log.txt 2>/dev/null; true", 20)
    return [x for x in out.splitlines() if x.strip()]


def _gui_pid(r):
    return (_ssh_q(r, "pidof x6100_gui; true", 12).split() or [""])[0]


def _gui_age(r):
    """Seconds since the running GUI's process started (/proc/PID/stat's start time, 100 ticks a second), None"""
    out = _ssh_q(r, "p=$(pidof x6100_gui | cut -d' ' -f1); [ -n \"$p\" ] && echo $(cut -d' ' -f22 /proc/$p/stat) "
                    "$(cut -d' ' -f1 /proc/uptime); true", 12).split()
    try:
        return float(out[1]) - int(out[0]) / 100.0
    except (IndexError, ValueError):
        return None


@contextlib.contextmanager
def _planned(o, names, why):
    """The radios' silence or link drop planned (a GUI or a server the test restarts, the owner's step)"""
    names = [names] if isinstance(names, str) else list(names)
    prev = {n: o.planned.get(n) for n in names}
    for n in names:
        o.st.ev(f"{n}: {why} (planned)", "radio")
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


def _relink(o, n, why, secs=300):
    """n's remote back (its GUI started again): connected, control taken, its dial and mode the other radio's"""
    import orch_cable as oc
    r = o.r[n]
    t0 = time.time()
    while True:
        try:
            oc._reconnect(o, n, why)
            break
        except (Refused, OSError):
            if time.time() - t0 > secs:
                raise Refused(f"{n}: its remote did not come back within {secs} s ({why})")
            time.sleep(4)
    r.take_control()
    other = o.r[_other(n)]
    try:
        bench.ensure(r, {"freq": int(other.state.get("freq", 0)), "mode": int(other.state.get("mode", 0))})
    except Refused as e:
        o.st.ev(f"{n}: not set as the other radio after {why}: {e}", "radio")


@contextlib.contextmanager
def _kept(r, path):
    """A file on r kept in /mnt/bench_backups, put back byte for byte after (one the test made where none was:
    removed); yields whether it was there"""
    b = f"{BK}/sy3_{re.sub(r'[^A-Za-z0-9]+', '_', path)}"
    had = _ssh(r, f"mkdir -p {BK}; if [ -e {shlex.quote(path)} ]; then cp -p {shlex.quote(path)} {b} && cmp -s "
                  f"{shlex.quote(path)} {b} && echo had || echo FAILED; else rm -f {b}; echo none; fi").strip()
    if had not in ("had", "none"):
        raise Refused(f"{r.name}: {path} could not be kept aside in {BK} ({had!r}): nothing changed")
    try:
        yield had == "had"
    finally:
        try:
            _ssh(r, f"cp -p {b} {shlex.quote(path)} && rm -f {b}" if had == "had" else f"rm -f {shlex.quote(path)}")
        except CATCH:
            o_say = f"{r.name}: {path} NOT put back from {b}: do it by hand"
            print(o_say, file=sys.stderr)


def _shot(o, r, label):
    return oa.shot(o, r, label)


def _owner_says(o, n, r, question, secs=240):
    """The owner's yes or no at radio n (orch_cov_w_screens' way: VOL one click up yes, down no)"""
    return _m("orch_cov_w_screens")._ask_owner(o, n, r, question, secs)


def _ask(o, n, text, cond, secs=240, every=1.0):
    """The owner's step at radio n on both banners, until cond() holds (orch_cov_w_btinput's _ask): its seconds"""
    return _m("orch_cov_w_btinput")._ask(o, n, text, cond, secs, every)


def _classic(r):
    import orch_cable as oc
    oc.classic(r)
    time.sleep(1.2)


def _sql_db(r, q, db="/mnt/params.db"):
    return _ssh(r, f"sqlite3 -readonly -cmd '.timeout 3000' {db} {shlex.quote(q)}; true", 20).strip()


def _param(r, name, db="/mnt/params.db"):
    return _sql_db(r, f"select val from params where name='{name}'", db)


# ======== The quick QSO log's comma fields (log-quick-qso-fields) ========

QSO_CASES = [
    ("Q3TST 59 57, Jean, Paris JN18du, test", "Q3TST",
     {"RST_SENT": "59", "RST_RCVD": "57", "NAME": "Jean", "QTH": "Paris", "GRIDSQUARE": "JN18du", "COMMENT": "test"}),
    ("Q4TST 55 56, , JN18", "Q4TST",          # a field left empty; a QTH of a locator alone
     {"RST_SENT": "55", "RST_RCVD": "56", "NAME": None, "QTH": None, "GRIDSQUARE": "JN18", "COMMENT": None}),
    ("Q5TST 57 58, Ann, Rome jn61FV, nice, very good", "Q5TST",     # the locator's case put right, the comment's commas
     {"NAME": "Ann", "QTH": "Rome", "GRIDSQUARE": "JN61fv", "COMMENT": "nice, very good"}),
]
QSO_LONG_HEAD = "Q6TST 59 59, Bo, Oslo JO59jx, "        # 30 characters
QSO_LONG = QSO_LONG_HEAD + "X" * 40                     # 70: the box takes 64 (docs/MANUAL.md, Quick QSO log)
QSO_BOX_MAX = 64


def t_qso_fields(o):
    """On each radio in turn (the classic screen, 14.200 USB, its day's ADIF kept and put back byte for byte): Log
    QSO's box (the remote's 'btn cw_log', 'type LINE') given the manual's line 'Q3TST 59 57, Jean, Paris JN18du,
    test': 'QSO logged: Q3TST 59 57', the record's NAME Jean, QTH Paris, GRIDSQUARE JN18du, COMMENT test; a field
    left empty and a QTH of a locator alone ('Q4TST 55 56, , JN18': GRIDSQUARE JN18, no NAME, QTH or COMMENT); the
    locator's letters put right and the comment's own commas kept ('rome jn61FV' -> JN61fv; 'nice, very good'); a
    line of 70 characters: the box takes 64, the COMMENT ends where the 64th does. Not run where the day's log goes to
    Wavelog (the test calls would be uploaded)"""
    wsy = _m("orch_cov_w_system")
    res = {}
    try:
        for n, r in _both(o):
            if "enabled=1" in _ssh(r, "cat /mnt/field/wavelog.conf 2>/dev/null; true"):
                raise Refused(f"{n}: its day's log goes to Wavelog: the test's QSOs would be uploaded, not logged")
        o.both({"freq": 14200000, "mode": 2})
        for n, r in _both(o):
            out = res[n] = {}
            day, path = wsy._day_adi(r)
            _classic(r)
            with oa.file_kept(r, path):
                with o.step(f"{n}: three lines with their comma fields logged") as s:
                    for line, call, _ in QSO_CASES:
                        out.setdefault("said", []).append(wsy._log_box(r, line, rf"QSO logged: {call} "))
                    out["said"].append(wsy._log_box(r, QSO_LONG, r"QSO logged: Q6TST 59 59"))
                    s.confirm("; ".join(repr(x) for x in out["said"]))
                with o.step(f"{n}: the day's ADIF: NAME, QTH, GRIDSQUARE, COMMENT as typed; 64 characters taken") as s:
                    recs = {x.get("CALL"): x for x in oa._adif(r, path)}
                    bad = []
                    for line, call, want in QSO_CASES:
                        q = recs.get(call)
                        if not q:
                            bad.append(f"{call} not in {path}")
                            continue
                        for k, v in want.items():
                            if (q.get(k) or None) != v:
                                bad.append(f"{call} {k} {q.get(k)!r} (want {v!r})")
                        out[call] = {k: q.get(k) for k in ("NAME", "QTH", "GRIDSQUARE", "COMMENT")}
                    q6 = recs.get("Q6TST") or {}
                    want6 = QSO_LONG[:QSO_BOX_MAX][len(QSO_LONG_HEAD):].strip()
                    out["Q6TST"] = {k: q6.get(k) for k in ("NAME", "QTH", "GRIDSQUARE", "COMMENT")}
                    if (q6.get("NAME"), q6.get("QTH"), q6.get("GRIDSQUARE")) != ("Bo", "Oslo", "JO59jx"):
                        bad.append(f"Q6TST's fields {out['Q6TST']}")
                    if q6.get("COMMENT") != want6:
                        bad.append(f"the 70-character line's COMMENT {len(q6.get('COMMENT') or '')} characters "
                                   f"(want {len(want6)}: the box takes {QSO_BOX_MAX})")
                    if bad:
                        raise Refused(f"{n}: {bad}")
                    s.confirm(str({k: v for k, v in out.items() if k != "said"}))
        return True, f"the quick log's comma fields into NAME, QTH, GRIDSQUARE and COMMENT on both, 64 characters: " \
                     f"{res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== An install pending a minute, then confirmed (system-update-pending-confirm) ========

def t_update_pending(o):
    """On each radio in turn, on the owner's word (a test version installed): its update state kept in
    /mnt/bench_backups; the test bundle (orch_cov_p_sys: one test file and the version file) installed: right after,
    `x6100-update status` says it pending (its version, the GUI under a minute old); still pending at 40-55 s of the
    new GUI's run; by 90 s confirmed (pending gone, last.result 'confirmed' with the test version). Then taken back by
    the web Update page's button (the version before running again) and the update state put back as kept"""
    H.owner_gate("hands", "a test version installed on each radio, then taken back by hand (someone at the radio)")
    ps = _m("orch_cov_p_sys")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            ps._upd_keep(r)
            try:
                # the install restarts the GUI and the web server: the radio's silence planned from it to the
                # reconnection after its first minute (an unplanned new GUI is a crash to the orc)
                with _planned(o, [n], "a test version installed, its GUI watched through its first minute"):
                    with o.step(f"{n}: the test bundle installed: pending at once") as s:
                        out["from_version"] = ps._upd_status(r).get("running")
                        v = ps._upd_install_test(o, n, r, reconnect=False)
                        st = ps._upd_status(r)
                        age = _gui_age(r)
                        out.update(version=v["version"], pending_at=round(age if age is not None else -1),
                                   pending=st.get("pending"))
                        if not st.get("pending") or age is None or age >= 40:
                            raise Refused(f"{n}: right after the install: pending {st.get('pending')!r} at the GUI's "
                                          f"{age} s")
                        s.confirm(f"{v['version']} pending at the GUI's {age:.0f} s")
                    with o.step(f"{n}: still pending under a minute of run, confirmed by 90 s") as s:
                        seen = []
                        end = time.time() + 150
                        while time.time() < end:
                            age = _gui_age(r)
                            st = ps._upd_status(r)
                            last = st.get("last") or {}
                            seen.append((round(age if age is not None else -1), bool(st.get("pending")),
                                         last.get("result")))
                            if not st.get("pending") and last.get("result") == "confirmed":
                                break
                            time.sleep(4)
                        out["seen"] = seen[-12:]
                        early = [a for a, p, _ in seen if 40 <= a <= 55]
                        still = [p for a, p, _ in seen if 40 <= a <= 55]
                        done_at = next((a for a, p, rr in seen if not p and rr == "confirmed"), None)
                        last = ps._upd_status(r).get("last") or {}
                        if not early or not all(still):
                            raise Refused(f"{n}: at 40-55 s of the GUI's run: {seen[-12:]} (still pending wanted)")
                        if done_at is None or done_at > 90 or last.get("version") != v["version"]:
                            raise Refused(f"{n}: confirmed at {done_at} s, last {last} (by 90 s, the test version "
                                          f"wanted)")
                        out["confirmed_at"] = done_at
                        s.confirm(f"pending through {max(early)} s, confirmed at {done_at} s")
                    ps._reconnect(o, n, "the test version's GUI up")
                with o.step(f"{n}: taken back by hand: the version before") as s:
                    with ps._planned(o, [n], "the test version taken back (the GUI restarts)"):
                        code, ans = ps._web(r, "/api/update/rollback", "POST", {}, timeout=40)
                        if code != 200:
                            raise Refused(f"{n}: rollback refused: {code} {str(ans)[:100]}")
                        ps._wait("the version before", lambda: ps._upd_status(r).get("running") == v["from"], 180, 3)
                        time.sleep(8)
                        ps._reconnect(o, n, "after the step back")
                    s.confirm(f"running {v['from']} again")
            finally:
                # a test version still running (a step failed before its step back): taken back by hand first
                frm = out.get("from_version")
                try:
                    run_now = ps._upd_status(r).get("running")
                    if frm and run_now and run_now != frm:
                        with ps._planned(o, [n], "the test version taken back after a failed step"):
                            ps._web(r, "/api/update/rollback", "POST", {}, timeout=40)
                            ps._wait("the version before", lambda: ps._upd_status(r).get("running") == frm, 180, 3)
                            time.sleep(8)
                            ps._reconnect(o, n, "after the step back")
                except CATCH as e:
                    o.st.ev(f"{n}: the test version not taken back: {_err(e)}", "bad")
                ps._upd_back(r)
        return True, f"pending at once, confirmed after its minute on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== x6x00-base-patch (system-x6100-base-patch) ========

BP_TMP = "/tmp/bench_src.xgf /tmp/bench_bad.xgf /tmp/bench_bad.xgf.part"


def _patch_info(text, name):
    """From 'x6x00-base-patch list': (Xiegu's file found or None, the result's file name, its sha256)"""
    m = re.search(rf"^{re.escape(name)}: .*?\n\s+needs \S+ \(sha256 [0-9a-f]+\.\.\.\): (.*?)\n\s+makes (\S+) "
                  rf"\(sha256 ([0-9a-f]{{64}})\)", text, re.M | re.S)
    if not m:
        return None, None, None
    src = m.group(1).strip()
    return (None if src == "not found here" else src), m.group(2), m.group(3)


def t_base_patch(o):
    """x6x00-base-patch on both. The X6100: 'list' finds Xiegu's V1.1.9 file; 'apply gcfix5' with nothing else given
    writes the result under its own name where the tool puts it (beside Xiegu's file, else /mnt/base_update: a file
    of that name kept aside first and put back after, the test's own removed), its SHA-256 the patch's and 'check'
    naming it the result of gcfix5; a copy of Xiegu's file with 16 bytes zeroed: 'nothing written', no file. The
    X6200: the X6100 patch listed, its source not found, 'apply' refused, /mnt/base_update unchanged. Nothing flashed"""
    res = {}
    # the files, their dates and contents: not '.', whose time moves when a file is taken out and put back (12-04)
    dir_sum = "cd /mnt/base_update 2>/dev/null && { ls -l; md5sum *; } 2>/dev/null | md5sum | cut -c1-16"
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: x6x00-base-patch list, apply, check") as s:
                lst = _ssh(r, "x6x00-base-patch list 2>&1; true")
                src, rfile, sha = _patch_info(lst, "gcfix5")
                d0 = _ssh(r, dir_sum).strip()
                out.update(listed=sha is not None, source=src, result=rfile)
                if n == H.B:
                    if sha is None or src is not None:
                        raise Refused(f"{n}: gcfix5 listed {sha is not None}, an X6100 source on the X6200 {src}")
                    ap = _ssh(r, "x6x00-base-patch apply gcfix5 2>&1; echo rc=$?").strip()
                    d1 = _ssh(r, dir_sum).strip()
                    out.update(apply=ap.splitlines()[0][:80], rc=ap.splitlines()[-1], dir_same=d0 == d1)
                    if not ap.endswith("rc=1") or "not found" not in ap or d0 != d1:
                        raise Refused(f"{n}: apply without Xiegu's file: {out}")
                    s.confirm("listed, its source not here, apply refused, /mnt/base_update unchanged")
                    continue
                if not src or not sha or not rfile:
                    raise Refused(f"{n}: gcfix5 listed {sha is not None}, Xiegu's file {src}: {lst[-200:]!r}")
                sdir = os.path.dirname(src)
                w = _ssh(r, f"[ -w {shlex.quote(sdir)} ] && echo w || echo ro").strip()
                dest = f"{sdir if w == 'w' else '/mnt/base_update'}/{rfile}"
                out["dest"] = dest
                with _kept(r, dest):
                    _ssh(r, f"rm -f {shlex.quote(dest)}")
                    good = _ssh(r, f"x6x00-base-patch apply gcfix5 2>&1; echo rc=$?; echo sha=$(sha256sum < "
                                   f"{shlex.quote(dest)} 2>/dev/null | cut -d' ' -f1); x6x00-base-patch check "
                                   f"{shlex.quote(dest)} 2>&1; true", 120).strip()
                    g = _kv(good)
                    out["made"] = "rc=0" in good.splitlines() and g.get("sha") == sha and \
                        "the result of patch gcfix5" in good
                    try:
                        bad = _ssh(r, f"cp {shlex.quote(src)} /tmp/bench_src.xgf && dd if=/dev/zero of=/tmp/bench_src.xgf "
                                      f"bs=16 count=1 seek=64 conv=notrunc 2>/dev/null; out=$(x6x00-base-patch apply "
                                      f"gcfix5 /tmp/bench_src.xgf /tmp/bench_bad.xgf 2>&1); echo rc=$?; echo \"$out\" | "
                                      f"tail -1; echo written=$(ls /tmp/bench_bad.xgf* 2>/dev/null | wc -l)", 120).strip()
                    finally:
                        _ssh(r, f"rm -f {BP_TMP}")
                b = _kv(bad)
                d1 = _ssh(r, dir_sum).strip()
                out.update(refused="nothing written" in bad and b.get("rc") not in (None, "0") and
                           b.get("written") == "0", dir_back=d0 == d1)
                if not out["made"]:
                    raise Refused(f"{n}: 'apply gcfix5' into {dest}: {good[-200:]!r} (sha256 {sha[:16]}... wanted)")
                if not out["refused"]:
                    raise Refused(f"{n}: a corrupted source: {bad[-160:]!r} (nothing written wanted)")
                if not out["dir_back"]:
                    raise Refused(f"{n}: /mnt/base_update not as found after the test")
                s.confirm(f"made {dest} with the patch's SHA-256, checked; a corrupted source refused")
        return True, f"x6x00-base-patch: gcfix5 made on the X6100 from Xiegu's file, a corrupted one refused, the " \
                     f"X6200 without its source: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The battery's first readings ignored (system-battery-startup-settle) ========

SETTLE_SH = r"""
old=$(pidof x6100_gui | cut -d' ' -f1)
/etc/init.d/S95gui stop >/dev/null 2>&1
# the old GUI's heartbeat gone: the new one's file is its screen loop's own (the watch gives a new GUI 2 minutes)
rm -f /tmp/bench_settle_*.raw /tmp/bench_settle.txt /run/x6100_gui.ui
/etc/init.d/S95gui start >/dev/null 2>&1
i=0
while [ $i -lt 80 ]; do            # the new GUI's screen loop up: its SIGUSR1 handler is set by then (unset, it ends it)
    sleep 0.5; i=$((i + 1))
    p=$(pidof x6100_gui | cut -d' ' -f1)
    [ -n "$p" ] && [ "$p" != "$old" ] && [ -e /run/x6100_gui.ui ] && break
done
p=$(pidof x6100_gui | cut -d' ' -f1)
if [ -z "$p" ] || [ "$p" = "$old" ] || [ ! -e /run/x6100_gui.ui ]; then echo "noheart"; exit 0; fi
sleep 1
st=$(cut -d' ' -f22 /proc/$p/stat)
echo "start $st" > /tmp/bench_settle.txt
k=0
while [ $k -lt 12 ]; do
    rm -f /tmp/screen.raw; kill -USR1 $p
    j=0; while [ $j -lt 20 ] && [ ! -f /tmp/screen.raw ]; do sleep 0.1; j=$((j + 1)); done
    sleep 0.2
    [ -f /tmp/screen.raw ] && mv /tmp/screen.raw /tmp/bench_settle_$k.raw && echo "shot $k $(cut -d' ' -f1 /proc/uptime)" >> /tmp/bench_settle.txt
    k=$((k + 1)); sleep 2.6
done
cat /tmp/bench_settle.txt
"""
# the voltage or % as a word of its own: the Sentry's title has the version's commit, whose "97dc2e7" OCR reads as
# "9%dc2e7" (a % in a word is no power box)
POWER_TEXT = re.compile(r"(?<![0-9A-Za-z])(?:\d{1,2}[.,]\d\s*V|\d{1,3}\s*%)(?![0-9A-Za-z])")
# The Sentry's title line, where a radio starts: '11:39 EST 61C 93% <bolt>' once read, its '%' read '2' and the bolt
# '§' ('11:39 EST 680 932 §', 12-04: the X6200's box never 'shown' in 37 s): the token after the clock, its zone and
# the temperature
SENTRY_POWER = re.compile(r"\d{1,2}:\d{2}\s+[A-Z]{2,4}\s+\S{2,4}\s+(?:\d{1,3}\s*[%2Z]|\d{1,2}[.,]\d\s*V)(?![0-9A-Za-z])")


def t_battery_settle(o):
    """On each radio in turn, its GUI restarted (planned, one SSH command: what a power-on's GUI does): screen dumps
    every 3 s from the moment its screen loop runs, taken on the radio (its own clock); the top bar's power box (the
    voltage or %) read in each: empty in the dumps before 12 s of the GUI's run, shown from about 15-20 s (by 32 s);
    the GUI's log of this run has its 'battery: start-up reading' line(s) and 'battery: readings count from N ms' with
    N 14000-30000 (about 15 s after the base's first voltage); no low-battery warning before it"""
    wsy = _m("orch_cov_w_system")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: its GUI started again, its screen dumped every 3 s from its start") as s:
                with _planned(o, [n], "its GUI started again for the battery's first readings"):
                    said = _ssh(r, SETTLE_SH, 150)
                    time.sleep(2)
                    _relink(o, n, "the GUI after its restart")
                start = next((int(x.split()[1]) / 100.0 for x in said.splitlines() if x.startswith("start ")), None)
                shots = [(int(x.split()[1]), float(x.split()[2])) for x in said.splitlines() if x.startswith("shot ")]
                if start is None or not shots:
                    raise Refused(f"{n}: no dumps of the GUI's start ({said.strip()[-160:]!r})")
                seen = []
                for k, up in shots:
                    p = wsy._raw_png(r, f"/tmp/bench_settle_{k}.raw", f"battery settle {k}")
                    txt = oa.ocr(p, box=TOP_BAR, psm=11, scale=3) if p else ""
                    seen.append((round(up - start, 1), bool(POWER_TEXT.search(txt) or SENTRY_POWER.search(txt))))
                    wsy._keep_shot(o, r, f"battery settle {round(up - start)} s", p)
                _ssh(r, "rm -f /tmp/bench_settle_*.raw /tmp/bench_settle.txt")
                out["seen"] = seen
                s.confirm(str(seen))
            with o.step(f"{n}: the box empty first, shown from about 15 s; the log's start-up lines") as s:
                early = [v for t, v in seen if t < 12]
                late = [t for t, v in seen if v]
                lines = _gui_log(r, "battery: (start-up reading|readings count)")
                count = next((int(m.group(1)) for x in lines for m in [re.search(r"readings count from (\d+) ms", x)]
                              if m), None)
                warn = _gui_log(r, "Battery [0-9]+%")
                out.update(startup_lines=len([x for x in lines if "start-up reading" in x]), counts_ms=count,
                           first_shown=late[0] if late else None, warnings=len(warn))
                if not early or any(early):
                    raise Refused(f"{n}: the power box before 12 s of run: {seen} (empty wanted)")
                if not late or not 12 <= late[0] <= 32:
                    raise Refused(f"{n}: the power box shown from {late[:1]} s of run ({seen}): about 15-20 s wanted")
                if not out["startup_lines"] or count is None or not 14000 <= count <= 30000:
                    raise Refused(f"{n}: the log's start-up lines {lines[-3:]} (counts from 14000-30000 ms wanted)")
                s.confirm(f"empty to {max(t for t, v in seen if not v)} s, shown at {late[0]} s; counted from "
                          f"{count} ms, {out['startup_lines']} start-up line(s)")
        return True, f"the battery's first readings ignored at the GUI's start on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The battery time learned (system-battery-time-model) ========

BAT_COLS = "time,vbat,batcap,vext,charging,tx,backlight,cpu_mhz,tx_s,tx_w,wifi,bt,hp"


def _bat_model(r):
    out = _ssh(r, "f=/mnt/battery_model.json; echo mtime=$(date -r $f +%s 2>/dev/null || echo 0); echo now=$(date "
                  "+%s); echo json=$(cat $f 2>/dev/null)")
    kv = _kv(out)
    try:
        j = json.loads(kv.get("json") or "{}")
    except ValueError:
        j = {}
    return _int(kv.get("mtime"), 0), _int(kv.get("now"), 0), j


def t_battery_model(o):
    """On both at once: /mnt/battery_model.json read (version 3: n learning steps of 20 min on battery, the charge
    times' counts) and written again within 21 minutes while the GUI runs (its mtime advancing: the code saves every
    5 rows, a minute each, the feature's words 20 min at most); battery_log.csv, what it learns from, has the columns
    of use (TX by seconds and watts, WiFi, Bluetooth, headphones, the backlight) and a line under 2 minutes old;
    Settings > Info's POWER box says 'Time left: learned from N h on battery, M charges' with N = n x 20 min and M the
    largest charge count, or 'starting values, learning' when both are 0"""
    ws = _m("orch_cov_w_screens")
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        m0, now0, j0 = _bat_model(r)
        if not j0:
            raise Refused(f"{n}: /mnt/battery_model.json not there or not JSON")
        end = time.time() + 21 * 60
        m1, j1 = m0, j0
        while time.time() < end:
            time.sleep(30)
            m1, _, j1 = _bat_model(r)
            if m1 > m0:
                break
        log = _ssh(r, "head -1 /mnt/battery_log.csv; tail -1 /mnt/battery_log.csv; date +%s").splitlines()
        hours = int(j1.get("n", 0)) * 1200 // 3600
        charges = max([int(x) for x in j1.get("nttf", [])] or [0])
        out.update(v=j1.get("v"), n=j1.get("n"), hours=hours, charges=charges, written_after=m1 - m0 if m1 > m0
                   else None, age_found=now0 - m0)
        if m1 <= m0:
            raise Refused(f"{n}: battery_model.json not written again in 21 min (last {now0 - m0} s before the test)")
        if j1.get("v") != 3:
            raise Refused(f"{n}: battery_model.json version {j1.get('v')!r}")
        if len(log) < 3 or log[0].strip() != BAT_COLS:
            raise Refused(f"{n}: battery_log.csv's header {log[:1]} (want {BAT_COLS})")
        last_t = _int(log[1].split(",")[0], 0)
        if not 0 <= _int(log[2], 0) - last_t <= 130:
            raise Refused(f"{n}: battery_log.csv's last line {_int(log[2], 0) - last_t} s old")
        ws._settings(o, r, "Info")
        try:
            txt = ws._info_power(o, r, "battery model info")
        finally:
            ws._settings_close(r)
        out["info"] = txt[-160:]
        sq = oa.squash(txt)
        ps = _m("orch_cov_p_sys")
        if hours or charges:
            ok = oa.squash("learned from") in sq and oa.squash("on battery") in sq and \
                ps._ocr_number(str(hours), txt) and ps._ocr_number(str(charges), txt)
        else:
            ok = oa.squash("starting values") in sq
        if not ok:
            raise Refused(f"{n}: Info's POWER box reads {txt[-140:]!r} (want "
                          f"{'learned from %d h on battery, %d charges' % (hours, charges) if hours or charges else 'starting values, learning'})")
        return out

    try:
        with o.step("both: the model written again, its log's columns, Info's Time left as the model says") as s:
            H.in_parallel(o, one, wait=23 * 60)
            s.confirm(str(res))
        return True, f"the battery time model saved and said on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== Settings > General > TEXT LOG (settings-general-text-log) ========

JTTY_TEXT = "Q1TST JTTY LOG CHECK"
TL_DEFAULT_DB = "/usr/share/x6100/params.default.db"


def _olivia_mode_to(o, want):
    """Both radios' Olivia app open, its Mode (F4 on its first page) stepped till the app's name starts with want
    (Olivia or Contestia; from Contestia to Olivia it wraps to Olivia 8/250, the GUI's own start), closed again; the
    presses each took"""
    ab = _m("suite_air_b")
    took = {}
    o.changing += 1
    try:
        for n, r in _both(o):
            ab.open_listed(r, "olivia", "contestia")
            k = 0
            while not ab.app_name(r).lower().startswith(want.lower()):
                if k >= 12:
                    raise Refused(f"{n}: the Olivia app's Mode never reached {want} ({ab.app_name(r)!r})")
                bench.tap(r, "F4")
                time.sleep(0.8)
                k += 1
            took[n] = k
            bench.close_apps(r)
        oa.align(o)
    finally:
        o.changing -= 1
    return took


def _jtty_over(o, s, l, label):
    """s's JTTY macro (its first, the test's own text; the macros file kept and put back) sent at 0.1 W from its
    JTTY app (the macros from page 2), l's JTTY listening on its dial: (s's TX lines, l's RX lines) of the text log"""
    ab = _m("suite_air_b")
    import suite_more
    S, L = o.r[s], o.r[l]
    t0 = {n: ab.tl_sizes(r.host) for n, r in ((s, S), (l, L))}
    with oa.file_kept(S, "/mnt/jtty_macros.txt"):
        _ssh(S, f"printf 'BENCH1\\t{JTTY_TEXT}\\n' > /mnt/jtty_macros.txt")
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
            ab.Pages(S, first=1).macro(0)
            S.wait("its JTTY on the air", lambda: S.tx or bool(watch.why), 8)
            S.wait("its end", lambda: not S.tx or bool(watch.why), 40)
        try:
            H.over(o, s, l, f, m, label, body, pages=False)
        finally:
            o.changing += 1
            try:
                for r in (L, S):
                    bench.close_apps(r)
            finally:
                o.changing -= 1
    rx = [x for x in ab.tl_wait(L.host, t0[l], lambda ls: any(" RX " in x and "JTTY" in x for x in ls)) if " RX " in x]
    tx = [x for x in ab.tl_new(S.host, t0[s]) if " TX " in x]
    return tx, rx


def t_text_log(o, s, l):
    """The keyboard modes' text log whole, s sending to l at 0.1 W. TEXT LOG's settings: Keyboard modes on and Size
    limit 10 MB by default (settings_manager.h; the default database leaves them so), the limit taken from 1 to 100 MB
    and nothing outside it (cfg textlog_mb 0 and 101 refused or held in range, 1 and 100 taken); then, Keyboard modes
    on: PSK31 from s's PSK app (a macro): s's TX line and l's RX line (orch_cov_p_sys's over); RTTY played into s's
    TCI: l's RTTY RX line with the text (orch's digi_text); Olivia and Contestia (the app's Mode stepped to it on both,
    back after): l's RX line in s's variant (orch's olivia_text); JTTY from s's app (its first macro, the test's text):
    s's JTTY TX line and l's JTTY RX line; GET /api/textlog on both lists today's file and /textlog/<day> serves the
    lines; Keyboard modes off on both: a PSK31 macro sent, neither log grows. Settings, macros and the test's lines put
    back after"""
    S, L = o.r[s], o.r[l]
    ab = _m("suite_air_b")
    ps = _m("orch_cov_p_sys")
    res = {}
    day = time.strftime("%Y-%m-%d", time.gmtime())
    tl0 = {n: ab.tl_sizes(r.host) for n, r in _both(o)}
    was = {n: {k: oa.cfg(r, k) for k in ("textlog", "textlog_mb")} for n, r in _both(o)}
    contestia = False
    try:
        with o.step("TEXT LOG's defaults (Keyboard modes on, 10 MB) and the limit's range 1-100 MB") as st:
            for n, r in _both(o):
                d = {k: _param(r, k, TL_DEFAULT_DB) for k in ("textlog", "textlog_mb")}
                if d["textlog"] not in ("", "1") or d["textlog_mb"] not in ("", "10"):
                    raise Refused(f"{n}: the default database sets TEXT LOG {d} (on and 10 MB wanted)")
                got = {}
                for v in (0, 101, 100, 1):
                    _, now = bench.cfg_set(r, "textlog_mb", v)
                    got[v] = _int(now)
                bench.cfg_set(r, "textlog_mb", was[n]["textlog_mb"])
                if got[100] != 100 or got[1] != 1 or not 1 <= got[0] <= 100 or not 1 <= got[101] <= 100:
                    raise Refused(f"{n}: Size limit asked 0, 101, 100, 1: read {got} (1-100 only)")
                res.setdefault("limit", {})[n] = got
                bench.cfg_set(r, "textlog", 1)
            st.confirm(f"the default database leaves them at the code's (on, 10 MB); asked 0/101/100/1: {res['limit']}")
        with o.step(f"PSK31 from {s}'s app: {s}'s TX line, {l}'s RX line") as st:
            p0 = {n: ab.tl_sizes(r.host) for n, r in _both(o)}
            ps._psk_macro(o, s, l, "TEXT LOG PSK CHECK K", f"sy3-text-log psk {s}")
            # the RX lines' texts joined (a pause in the decode starts a new line): the macro's words in them, not
            # any RX line (12-05 both ways passed on 'Q97% g 5o eeonn', the words nowhere)
            def heard(ls):      # spaces left out: a line may break inside a word
                return re.sub(r"\s+", "", "".join(re.sub(r"^.*? RX (Q\d+% )?", "", x) for x in ls
                                                   if " RX " in x and "PSK" in x)).upper()
            rx_all = ab.tl_wait(L.host, p0[l], lambda ls: "PSKCHECK" in heard(ls))
            rx = [x for x in rx_all if " RX " in x and "PSK" in x]
            tx = [x for x in ab.tl_new(S.host, p0[s]) if " TX " in x and "PSK CHECK" in x.upper()]
            res["psk"] = {"tx": tx[-1:], "rx": rx[-4:]}
            if not tx or "PSKCHECK" not in heard(rx):
                raise Refused(f"PSK31: {s}'s TX line {tx[-1:]}, {l}'s RX lines {rx[-4:]}: 'PSK CHECK' not in them")
            st.confirm(str(res["psk"]))
        with o.step(f"RTTY into {s}'s TCI: {l}'s RTTY RX line") as st:
            ok, says, _ = H.digi_text(o, s, l, "rtty", f"sy3-text-log rtty {s}")
            res["rtty"] = says[:160]
            if not ok:
                raise Refused(f"RTTY: {says}")
            st.confirm(says[:120])
        with o.step(f"Olivia: {l}'s RX line in {s}'s variant") as st:
            took = _olivia_mode_to(o, "Olivia")
            ok, says, _ = H.olivia_text(o, s, l, f"sy3-text-log olivia {s}")
            res["olivia"] = {"mode_presses": took, "says": says[:160]}
            if not ok:
                raise Refused(f"Olivia: {says}")
            st.confirm(says[:120])
        with o.step(f"Contestia (the Mode stepped on both): {l}'s RX line in it") as st:
            contestia = True
            took = _olivia_mode_to(o, "Contestia")
            ok, says, got = H.olivia_text(o, s, l, f"sy3-text-log contestia {s}")
            # olivia_text takes its lines out of both text logs as it ends: its own read of the RX lines is the
            # judge (a read of the log after it found none, 12-05)
            res["contestia"] = {"mode_presses": took, "says": says[:160], "variant": (got or {}).get("variant"),
                                "rx": [x for x in (got or {}).get("rx") or [] if " RX " in x and "CONTESTIA" in
                                       x.upper()][-1:]}
            if not ok or not res["contestia"]["rx"]:
                raise Refused(f"Contestia: {says}; {l}'s Contestia RX lines {res['contestia']['rx']}")
            _olivia_mode_to(o, "Olivia")
            contestia = False
            st.confirm(says[:120])
        with o.step(f"JTTY from {s}'s app: {s}'s TX line, {l}'s RX line") as st:
            tx, rx = _jtty_over(o, s, l, f"sy3-text-log jtty {s}")
            res["jtty"] = {"tx": tx[-1:], "rx": rx[-1:]}
            if not any("JTTY" in x for x in tx) or not any(JTTY_TEXT.split()[1] in x.upper() for x in rx):
                raise Refused(f"JTTY: {s}'s TX lines {tx[-2:]}, {l}'s RX lines {rx[-2:]}")
            st.confirm(str(res["jtty"]))
        with o.step("GET /api/textlog lists today's file on both; /textlog/<day> serves the lines") as st:
            for n, r in _both(o):
                code, j = oa.http_json(r, "/api/textlog")
                files = [f.get("name") for f in (j.get("files", []) if isinstance(j, dict) else [])]
                code2, body = oa.http(r, f"/textlog/{day}.txt")
                want = "PSK CHECK" if n == l else "JTTY"
                res.setdefault("api", {})[n] = {"files": files[:3], "served": code2, "has": want in body.upper()}
                if code != 200 or f"{day}.txt" not in files or code2 != 200 or want not in body.upper():
                    raise Refused(f"{n}: /api/textlog {code} {files[:3]}, /textlog/{day}.txt {code2} with "
                                  f"{want!r} {want in body.upper()}")
            st.confirm(str(res["api"]))
        with o.step("Keyboard modes off on both: a PSK31 macro sent, neither log grows") as st:
            for r in o.r.values():
                bench.cfg_set(r, "textlog", 0)
            time.sleep(bench.DB_SETTLE_S)
            q0 = {n: ab.tl_sizes(r.host) for n, r in _both(o)}
            ps._psk_macro(o, s, l, "TEXT LOG OFF CHECK K", f"sy3-text-log off {s}")
            time.sleep(8.0)
            q1 = {n: ab.tl_sizes(r.host) for n, r in _both(o)}
            res["off_same"] = q0 == q1
            if q0 != q1:
                raise Refused(f"the text log grew with Keyboard modes off: {q0} -> {q1}")
            st.confirm("nothing written")
        return True, f"TEXT LOG whole, {s} to {l}: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        if contestia:
            try:
                _olivia_mode_to(o, "Olivia")
            except CATCH as e:
                o.st.ev(f"the Olivia apps' Mode not put back to Olivia: {e}", "bad")
        for n, r in _both(o):
            for k, v in was[n].items():
                try:
                    if str(oa.cfg(r, k)) != str(v):
                        bench.cfg_set(r, k, v)
                except Refused:
                    pass
            try:
                H.textlog_back(r.host, tl0[n])
            except CATCH:
                o.st.ev(f"{n}: the test's lines not taken out of its text log", "bad")
        oa.home_both(o)


# ======== backups/backup.tgz: the networks, the host keys, root's keys (network-wifi-backup, ssh-keys-backup) ========

BACKUP_READ = r"""
b=/mnt/backups/backup.tgz
echo "now=$(date +%s)"
echo "mtime=$(date -r $b +%s 2>/dev/null || echo 0)"
l=$(gunzip -c $b 2>/dev/null | tar tf - 2>/dev/null)
echo "nm_arch=$(echo "$l" | grep -c '^etc/NetworkManager/system-connections/.')"
echo "nm_card=$(ls -p /etc/NetworkManager/system-connections/ 2>/dev/null | grep -vc /)"
echo "hk_arch=$(echo "$l" | grep -c '^etc/ssh/.*_key')"
echo "hk_card=$(ls /etc/ssh/*_key* 2>/dev/null | wc -l)"
echo "rs_arch=$(echo "$l" | grep -c '^root/.ssh/.')"
echo "rs_card=$(ls -p /root/.ssh/ 2>/dev/null | grep -vc /)"
echo "ak=$(echo "$l" | grep -c '^root/.ssh/authorized_keys$')"
echo "bench=$(gunzip -c $b 2>/dev/null | tar xOf - root/.ssh/authorized_keys 2>/dev/null | grep -c bench@suite)"
"""
# S04restore_backup_config's restore() run on the radio in a folder of its own: its paths under $R (the card's
# folders, the archive), nothing outside; refused when any of its paths is left pointing at the card
RESTORE_SANDBOX = r"""
R=/tmp/bench_restore
rm -rf $R; mkdir -p $R/etc/ssh $R/etc/NetworkManager/system-connections $R/root/.ssh
cp /mnt/backups/backup.tgz $R/backup.tgz
sed -e "s#BACKUP_PATH=\"/mnt/backups/backup.tgz\"#BACKUP_PATH=\"$R/backup.tgz\"#" \
    -e "s#/etc/NetworkManager/system-connections#$R/etc/NetworkManager/system-connections#g" \
    -e "s#/etc/ssh#$R/etc/ssh#g" -e "s#/root/.ssh#$R/root/.ssh#g" \
    -e "s#\"/\$name#\"$R/\$name#g" -e "s#/tmp/backup-config#$R/backup-config#g" \
    /etc/init.d/S04restore_backup_config > $R/s04.sh
left=$(sed "s#$R/#SBX#g" $R/s04.sh | grep -nE '"/\$name|/etc/ssh|/etc/NetworkManager|/root/\.ssh|/mnt/backups|/tmp/backup-config' | grep -vE '^[0-9]+:[[:space:]]*#' | wc -l)
echo "left=$left"
if [ "$left" = 0 ]; then
    sh $R/s04.sh start > /dev/null 2>&1; echo "rc=$?"
    (cd $R && find etc root -type f) | while read -r f; do cmp -s "$R/$f" "/$f" && echo same || echo diff; done > $R/cmp
    echo "restored=$(grep -c . $R/cmp)"; echo "same=$(grep -c same $R/cmp)"
    # a card that has run before (host keys there) keeps its own: a second run with one key file changed
    k=$(ls $R/etc/ssh/ssh_host_*_key 2>/dev/null | head -1)
    if [ -n "$k" ]; then echo changed > $k; rm -f $R/root/.ssh/authorized_keys
        sh $R/s04.sh start > /dev/null 2>&1
        echo "kept_own=$(grep -c changed $k)"; echo "not_back=$([ -e $R/root/.ssh/authorized_keys ] && echo 0 || echo 1)"
    fi
fi
rm -rf $R
"""


def t_backup_tgz(o):
    """backups/backup.tgz on both (/mnt/backups/backup.tgz and root's authorized_keys kept aside first and put back byte
    for byte after). A web SSH page change (the bench's test key added through /api/ssh/keys): the archive written anew
    and holding every saved network, every SSH host key file and root's SSH files, the test key in it; removed: out of
    it again. The clean power-off's copy (S04restore_backup_config stop, what rcK runs) written anew by itself with the
    same members. The restore of a newly written card (S04restore_backup_config start) run on that archive in a folder
    of its own on the radio: every file of it back byte for byte as the card has it; run again on a 'card' that has its
    host keys, nothing taken back (a key the card changed stays, a file it deleted stays deleted)"""
    res = {}
    kf, pub = _bench_key()
    paths = ("/root/.ssh/authorized_keys", "/mnt/backups/backup.tgz")
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with contextlib.ExitStack() as ex:
                for p in paths:
                    had = ex.enter_context(_kept(r, p))
                    if p == paths[0] and not had:
                        raise Refused(f"{n}: root has no authorized_keys to keep aside: nothing tried")
                with o.step(f"{n}: a test key added on the web SSH page, then removed: backup.tgz follows") as st:
                    b0 = _kv(_ssh(r, BACKUP_READ))
                    mine = None
                    try:
                        code, j = oa.http_json(r, "/api/ssh/keys", "POST", {"key": pub})
                        keys = j.get("keys", []) if isinstance(j, dict) else []
                        mine = next((k for k in keys if k.get("comment") == "bench@suite"), None)
                        time.sleep(1.5)
                        b1 = _kv(_ssh(r, BACKUP_READ))
                        if mine:
                            code2, _ = oa.http_json(r, "/api/ssh/keys", "DELETE", {"fingerprint": mine["fingerprint"]})
                            mine = None if code2 == 200 else mine
                        time.sleep(1.5)
                        b2 = _kv(_ssh(r, BACKUP_READ))
                    finally:
                        if mine:
                            oa.http_json(r, "/api/ssh/keys", "DELETE", {"fingerprint": mine["fingerprint"]})
                    i1 = {k: _int(v, 0) for k, v in b1.items()}
                    new1 = i1.get("mtime", 0) >= _int(b0.get("now"), 0) - 2
                    whole = i1.get("nm_arch") == i1.get("nm_card") and i1.get("hk_arch") == i1.get("hk_card") > 0 and \
                        i1.get("rs_arch") == i1.get("rs_card") > 0 and i1.get("ak") == 1
                    out["web"] = {"added": code, "new": new1, "networks": (i1.get("nm_arch"), i1.get("nm_card")),
                                  "host_keys": (i1.get("hk_arch"), i1.get("hk_card")),
                                  "root_ssh": (i1.get("rs_arch"), i1.get("rs_card")), "key_in": b1.get("bench") == "1",
                                  "key_out_after": b2.get("bench") == "0"}
                    if code != 200 or not new1 or not whole or b1.get("bench") != "1" or b2.get("bench") != "0":
                        raise Refused(f"{n}: after the web page's change: {out['web']}")
                    st.confirm(str(out["web"]))
                with o.step(f"{n}: the clean power-off's copy (S04restore_backup_config stop): written anew") as st:
                    b3 = _kv(_ssh(r, "sleep 2; /etc/init.d/S04restore_backup_config stop; echo rc=$?\n" + BACKUP_READ,
                                  60))
                    i3 = {k: _int(v, 0) for k, v in b3.items()}
                    out["stop"] = {"rc": b3.get("rc"), "new": i3.get("mtime", 0) > i1.get("mtime", 0),
                                   "same_members": all(i3.get(k) == i1.get(k) for k in ("nm_arch", "hk_arch",
                                                                                          "rs_arch"))}
                    if b3.get("rc") != "0" or not out["stop"]["new"] or not out["stop"]["same_members"]:
                        raise Refused(f"{n}: the power-off's copy: {out['stop']}")
                    st.confirm(str(out["stop"]))
                with o.step(f"{n}: a new card's restore, run on the archive in a folder of its own") as st:
                    v = _kv(_ssh(r, RESTORE_SANDBOX, 120))
                    out["restore"] = {k: v.get(k) for k in ("left", "rc", "restored", "same", "kept_own", "not_back")}
                    if v.get("left") != "0":
                        raise Refused(f"{n}: the sandbox's copy of S04restore_backup_config still names the card's "
                                      f"folders ({v.get('left')} lines): not run")
                    if _int(v.get("restored"), 0) < 2 or v.get("same") != v.get("restored") or \
                            v.get("kept_own") != "1" or v.get("not_back") != "1":
                        raise Refused(f"{n}: the restore: {out['restore']}")
                    st.confirm(str(out["restore"]))
        return True, f"backup.tgz written at the web change and the power-off, restored whole on a new card only: " \
                     f"{res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The WiFi link kept awake (network-wifi-link-stays-awake) ========

AWAKE_S = 600


def _sup_net(r):
    """The supplicant's network now (wlan0): its bgscan and Enabled, over D-Bus (gdbus, as 20-wifi-steady)"""
    sh = ("SUP=fi.w1.wpa_supplicant1; i=$(gdbus call --system --dest $SUP --object-path /fi/w1/wpa_supplicant1 "
          "--method $SUP.GetInterface wlan0 2>/dev/null | sed -n \"s/.*objectpath '\\([^']*\\)'.*/\\1/p\"); "
          "n=$(gdbus call --system --dest $SUP --object-path $i --method org.freedesktop.DBus.Properties.Get "
          "$SUP.Interface CurrentNetwork 2>/dev/null | sed -n \"s/.*objectpath '\\([^']*\\)'.*/\\1/p\"); "
          "echo \"net=$n\"; p=$(gdbus call --system --dest $SUP --object-path $n --method "
          "org.freedesktop.DBus.Properties.Get $SUP.Network Properties 2>/dev/null); "
          "echo \"bgscan=$(echo \"$p\" | grep -o \"'bgscan': <'[^']*'>\")\"; "
          "echo \"enabled=$(gdbus call --system --dest $SUP --object-path $n --method org.freedesktop.DBus.Properties.Get "
          "$SUP.Network Enabled 2>/dev/null)\"")
    return _kv(_ssh(r, sh, 30))


def t_wifi_awake(o):
    """On both at once, joined: power saving off (iw get power_save); the supplicant's network with an empty bgscan
    (20-wifi-steady: no timed scans) and enabled (a lost access point still looked for), its log line said; for 10
    minutes pings from this computer every 0.2 s with no gap over 0.5 s (a Bluetooth GPS being looked for pages the
    shared chip every 5 min: its tries counted, a gap within one of them said) while 'iw event' on the radio sees no
    scan; then the WiFi window opened ('open 108'): its scan seen by 'iw event' within 20 s; closed"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        ps_ = _ssh(r, "iw dev wlan0 get power_save").strip()
        sup = _sup_net(r)
        said = _ssh(r, "cat /var/log/messages.0 /var/log/messages 2>/dev/null | grep -c 'no background scans while "
                       "connected'; true").strip()
        out.update(power_save=ps_, bgscan=sup.get("bgscan"), enabled=sup.get("enabled"), said=said)
        if ps_ != "Power save: off":
            raise Refused(f"{n}: {ps_!r}")
        # the supplicant gives a string back in its config's quotes: the empty bgscan set is <'""'> (NetworkManager's
        # own would be <'"simple:30:-70:86400"'>)
        if not re.search(r"'bgscan': <'(\"\")?'>", str(sup.get("bgscan"))) or "true" not in str(sup.get("enabled")):
            raise Refused(f"{n}: the supplicant's network: bgscan {sup.get('bgscan')!r}, enabled {sup.get('enabled')!r}")
        ip = oa._addr(r.host)
        g0 = _ssh(r, "wc -l < /tmp/btgps.log 2>/dev/null || echo 0").strip()
        side = {}

        def watch():
            side["ev"] = _ssh(r, f"iw event -t > /tmp/bench_iwev.txt 2>&1 & p=$!; sleep {AWAKE_S + 5}; kill $p; "
                                 "echo scans=$(grep -ci scan /tmp/bench_iwev.txt); echo events=$(wc -l < "
                                 "/tmp/bench_iwev.txt); rm -f /tmp/bench_iwev.txt", AWAKE_S + 60)
        th = threading.Thread(target=watch, daemon=True)
        th.start()
        time.sleep(1.5)
        sent = int(AWAKE_S / 0.2)
        p = subprocess.run(["ping", "-i", "0.2", "-c", str(sent), ip], capture_output=True, text=True,
                           timeout=AWAKE_S + 60)
        th.join(90)
        g1 = _ssh(r, "wc -l < /tmp/btgps.log 2>/dev/null || echo 0").strip()
        got = {int(m.group(1)): float(m.group(2)) for m in re.finditer(r"icmp_seq=(\d+) .*?time=([0-9.]+) ms", p.stdout)}
        run_max = cur = 0
        for k in range(sent):
            cur = cur + 1 if k not in got else 0
            run_max = max(run_max, cur)
        gap = max((run_max + 1) * 0.2 if run_max else 0.0, max(got.values(), default=0) / 1000)
        ev = _kv(side.get("ev", ""))
        out.update(answered=len(got), sent=sent, gap=round(gap, 2), scans=_int(ev.get("scans")),
                   gps_tries=_int(g1, 0) - _int(g0, 0))
        if out["scans"] != 0:
            raise Refused(f"{n}: 'iw event' saw {out['scans']} scans in {AWAKE_S} s joined")
        if gap > 0.5 and not out["gps_tries"]:
            raise Refused(f"{n}: a ping gap of {gap:.2f} s ({len(got)} of {sent} answered)")
        if len(got) < sent * 0.97 and not out["gps_tries"]:
            raise Refused(f"{n}: {len(got)} of {sent} pings answered")
        # the WiFi window's scan: asked for, seen
        th2_out = {}

        def watch2():
            th2_out["ev"] = _ssh(r, "iw event -t > /tmp/bench_iwev2.txt 2>&1 & p=$!; sleep 25; kill $p; echo "
                                    "scans=$(grep -ci scan /tmp/bench_iwev2.txt); rm -f /tmp/bench_iwev2.txt", 60)
        t2 = threading.Thread(target=watch2, daemon=True)
        t2.start()
        time.sleep(1.0)
        r.take_control()
        r.send("open 108")
        try:
            r.wait("the WiFi window", lambda: oa.win(r).lower().startswith(("wifi", "wi-fi", "wireless")), 8)
        finally:
            t2.join(40)
            bench.close_apps(r)
        out["window_scans"] = _int(_kv(th2_out.get("ev", "")).get("scans"))
        if out["window_scans"] < 1:
            raise Refused(f"{n}: the WiFi window opened: no scan seen")
        return out

    try:
        with o.step(f"both: no power saving, no timed scans, {AWAKE_S // 60} min of pings, the WiFi window's scan") as s:
            o.changing += 1
            try:
                H.in_parallel(o, one, wait=AWAKE_S + 240)
            finally:
                o.changing -= 1
            s.confirm(str(res))
        gps = {n: v.get("gps_tries") for n, v in res.items() if v.get("gps_tries") and v.get("gap", 0) > 0.5}
        if gps:
            return None, f"awake, no scans; a gap over 0.5 s while a Bluetooth GPS was tried: {gps}: {res}", res
        return True, f"the WiFi link kept awake on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The X6200's WiFi channel rule and driver notch (network-x6200-wifi-channel-avoid) ========

WCH_FAKES = r"""
W=/tmp/bench_wch
rm -rf $W; mkdir -p $W/bin $W/net/wlan0/phy80211
cat > $W/bin/iw <<'EOF'
#!/bin/sh
W=/tmp/bench_wch
case "$*" in
    *" link") cat $W/link 2>/dev/null ;;
    *"scan dump") cat $W/scan 2>/dev/null ;;
esac
EOF
cat > $W/bin/logger <<'EOF'
#!/bin/sh
shift 2; echo "$*" >> /tmp/bench_wch/said
EOF
cat > $W/bin/gdbus <<'EOF'
#!/bin/sh
W=/tmp/bench_wch
echo "$*" >> $W/calls
m=; prev=; last=
for a in "$@"; do [ "$prev" = "--method" ] && m=$a; prev=$a; last=$a; done
mk() { set -- $(grep "^$1 " $W/aps); [ -n "$1" ] && printf 'Connected to %s (on wlan0)\n\tSSID: BENCH-TEST\n\tfreq: %s\n\tsignal: %s dBm\n' "$1" "$2" "$3" > $W/link; }
case "$m" in
    *.GetInterface) echo "(objectpath '/fi/w1/wpa_supplicant1/Interfaces/7',)" ;;
    *.Properties.Get) echo "(<objectpath '/fi/w1/wpa_supplicant1/Interfaces/7/Networks/0'>,)" ;;
    *.Interface.Roam) [ -e $W/roam_ok ] && mk "$last" ;;
    *.Properties.Set) [ -e $W/move_to ] && mk "$(cat $W/move_to)" ;;
esac
EOF
chmod +x $W/bin/*
echo xiegu,x6200 > $W/dt
"""
WCH_CASE = r"""
W=/tmp/bench_wch
rm -f $W/said $W/roam_ok $W/move_to
: > $W/calls
printf '%s\n' {aps} > $W/aps
: > $W/scan
while read -r b f s; do printf 'BSS %s(on wlan0)\n\tfreq: %s\n\tsignal: %s.00 dBm\n\tSSID: BENCH-TEST\n' "$b" "$f" "$s" >> $W/scan; done < $W/aps
set -- $(head -1 $W/aps); printf 'Connected to %s (on wlan0)\n\tSSID: BENCH-TEST\n\tfreq: %s\n\tsignal: %s dBm\n' "$1" "$2" "$3" > $W/link
{extra}
echo {spur} > $W/spur
PATH=$W/bin:$PATH X6X00_NET=$W/net X6X00_DT={dt} X6X00_SPUR=$W/spur sh /etc/NetworkManager/dispatcher.d/30-wifi-channel wlan0 up
echo "rc=$?"
echo "said=$(cat $W/said 2>/dev/null | tr '\n' '|')"
echo "roam=$(grep -c 'Interface.Roam' $W/calls 2>/dev/null)"
echo "freqlist=$(grep -o "freq_list': <'[0-9 ]*'" $W/calls 2>/dev/null | head -1)"
echo "now=$(sed -n 's/^Connected to \([0-9a-f:]*\).*/\1/p' $W/link)"
"""
# (name, access points: the link's first, the notch file, what the dispatcher must do)
WCH_CASES = [
    ("notch, a good link kept", ["aa:00:00:00:00:01 2462 -50", "aa:00:00:00:00:02 2437 -40"], "2457600,2470614", "",
     lambda v: v["said"] == "" and v["roam"] == "0" and v["now"].endswith("01")),
    ("notch, a weak link roams 8 dB up", ["aa:00:00:00:00:01 2437 -70", "aa:00:00:00:00:02 2462 -55"],
     "2457600,2470614", "touch $W/roam_ok",
     lambda v: v["roam"] == "1" and v["now"].endswith("02") and "on channel 11 now" in v["said"]),
    ("notch, nothing 8 dB stronger", ["aa:00:00:00:00:01 2437 -70", "aa:00:00:00:00:02 2462 -66"],
     "2457600,2470614", "touch $W/roam_ok",
     lambda v: v["roam"] == "0" and "8 dB stronger, staying" in v["said"]),
    ("no notch, off channel 11", ["aa:00:00:00:00:01 2462 -50", "aa:00:00:00:00:02 2437 -60"], "",
     "echo aa:00:00:00:00:02 > $W/move_to",
     lambda v: "2452" not in v["freqlist"] and "2437" in v["freqlist"] and v["now"].endswith("02") and
     "on channel 6 now" in v["said"]),
    ("no notch, none at -65 or better", ["aa:00:00:00:00:01 2462 -50", "aa:00:00:00:00:02 2437 -70"], "", "",
     lambda v: v["roam"] == "0" and "-65 dBm or better, staying" in v["said"]),
]


def t_wifi_channel(o):
    """The X6200's WiFi: its driver's notch of its own 2457.6 and 2470.6 MHz lines loaded (rtw_8723d host_spur_khz),
    joined on its channel at its signal, the dispatcher (30-wifi-channel) there and its 'wifi:' lines in
    /var/log/messages as found; TCI's 48 kHz stream (WSJT-X's format) from this computer >= 99 % of real time for 60 s
    (tci_rate.py). The rule itself run on the X6200 in a folder of its own (its iw, gdbus and logger stood in for,
    the real ones never called, the network untouched): with the notch a good link kept, a weaker than -60 dBm link
    roamed to an access point 8 dB stronger and kept when none is; without it, off channels 9-11 to the strongest
    other one at -65 dBm or better (the network's freq_list without them), and kept when none is that strong; on an
    X6100 nothing. The X6100's own link: no notch, no 'wifi:' line"""
    res = {}
    r = o.r[H.B]
    try:
        with o.step("x6200: the notch, its link, the dispatcher and its log; TCI's stream 60 s") as s:
            v = _kv(_ssh(r, WIFI_CH))
            notch = {"2457600", "2470614"} <= set(v.get("spur", "").split(","))
            freq = _int(v.get("freq"), 0)
            res["x6200"] = {"notch": v.get("spur"), "channel": (freq - 2407) // 5 if freq else None,
                            "signal": v.get("signal"), "script": v.get("script"), "wifi_lines": v.get("logged")}
            if v.get("model") != "xiegu,x6200" or not notch or v.get("script") != "1" or not freq:
                raise Refused(f"x6200: {res['x6200']}")
            p = subprocess.run([sys.executable, os.path.join(HERE, "tci_rate.py"), r.host, "--seconds", "60",
                                "--format", "wsjtx", "--min", "99"], capture_output=True, text=True, timeout=150)
            res["x6200"]["tci_rate"] = (p.returncode, p.stdout.strip().splitlines()[-1:] if p.stdout else [])
            if p.returncode != 0:
                raise Refused(f"x6200: TCI's stream under 99 % of real time: {p.stdout.strip()[-200:]!r}")
            s.confirm(str(res["x6200"]))
        with o.step("x6200: the channel rule run in a folder of its own, five cases and an X6100's") as s:
            _ssh(r, WCH_FAKES)
            try:
                got = {}
                for name, aps, spur, extra, ok in WCH_CASES:
                    vv = _kv(_ssh(r, WCH_CASE.format(aps=" ".join(shlex.quote(a) for a in aps), extra=extra,
                                                       spur=spur or "''", dt="$W/dt"), 60))
                    vv.setdefault("said", "")
                    got[name] = {k: vv.get(k) for k in ("rc", "said", "roam", "freqlist", "now")}
                    if not ok(vv):
                        raise Refused(f"x6200: the rule '{name}': {got[name]}")
                _ssh(r, "echo xiegu,x6100 > /tmp/bench_wch/dt6100")
                vv = _kv(_ssh(r, WCH_CASE.format(aps=" ".join(shlex.quote(a) for a in WCH_CASES[3][1]),
                                                   extra="", spur="''", dt="$W/dt6100"), 60))
                got["an X6100"] = {"said": vv.get("said"), "calls": vv.get("roam")}
                if vv.get("said") or vv.get("roam") != "0":
                    raise Refused(f"x6200: the rule on an X6100's device tree acted: {got['an X6100']}")
            finally:
                _ssh_q(r, "rm -rf /tmp/bench_wch")
            res["rule"] = got
            s.confirm(str(got))
        with o.step("x6100: joined as before, no notch, no 'wifi:' line") as s:
            v = _kv(_ssh(o.r[H.A], WIFI_CH))
            res["x6100"] = {"model": v.get("model"), "spur": v.get("spur"), "wifi_lines": v.get("logged"),
                            "freq": v.get("freq")}
            if v.get("model") != "xiegu,x6100" or v.get("spur") or _int(v.get("logged"), 1) != 0 or not v.get("freq"):
                raise Refused(f"x6100: {res['x6100']}")
            s.confirm(str(res["x6100"]))
        return True, f"the X6200's notch, its stream, its channel rule's every case; the X6100 untouched: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== Bluetooth: A2DP only, WiFi at 20 MHz, the pairings' copy, btaudio-ctl ========

def t_bt_a2dp(o):
    """On both: btaudio.pa loads Bluetooth's discovery with headset=ofono and no oFono runs (so no headset backend:
    no HFP/HSP), its policy without an A2DP source or gateway (a phone's or PC's A2DP stream never looped into
    anything); PulseAudio runs it so; SDP offers no headset/handsfree audio gateway record; no module-loopback of a
    bluez source loaded, no source output reading one (a PC's stream plays nowhere and never reaches TX)"""
    res = {}
    pa = "export PULSE_SERVER=unix:/var/run/pulse/native; "
    try:
        for n, r in _both(o):
            with o.step(f"{n}: btaudio.pa, PulseAudio's modules, SDP, nothing reading a bluez source") as s:
                v = _kv(_ssh(r, BT_A2DP))
                i = {k: _int(v.get(k)) for k in ("pa_headset", "pa_policy", "run_discover", "run_discover_all",
                                                  "run_policy", "ofono", "sdp_records", "sdp_hfp_hsp")}
                mods = _ssh(r, pa + "pactl list short modules 2>/dev/null; echo ==; pactl list short sources "
                                    "2>/dev/null; echo ==; pactl list short source-outputs 2>/dev/null; true")
                parts = mods.split("==")
                loop = [x for x in parts[0].splitlines() if "module-loopback" in x and "bluez_source" in x]
                srcs = {x.split()[0] for x in parts[1].splitlines() if len(x.split()) > 1 and "bluez_source" in x}
                readers = [x for x in (parts[2] if len(parts) > 2 else "").splitlines()
                           if len(x.split()) > 1 and x.split()[1] in srcs]
                i.update(bluez_loopbacks=len(loop), bluez_readers=len(readers))
                res[n] = i
                ok = i["pa_headset"] == 1 and i["pa_policy"] == 1 and i["run_discover"] >= 1 and \
                    i["run_discover"] == i["run_discover_all"] and i["run_policy"] == 1 and i["ofono"] == 0 and \
                    i["sdp_records"] > 0 and i["sdp_hfp_hsp"] == 0 and not loop and not readers
                if not ok:
                    raise Refused(f"{n}: {i}")
                s.confirm(str(i))
        return True, f"A2DP only on both, nothing of a PC's stream read: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_wifi_20mhz(o):
    """On both: the WiFi link at 20 MHz (iw info's width, or the X6100's 8723bu rtw_bw_mode 0), its rates no wider
    (no 40 MHz, VHT, at most MCS 7's 72.2 Mbit/s), and what makes it so on the card: the driver's options (the
    modprobe file) or NetworkManager's band width setting, read"""
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the link's width and rates; the setting that holds it") as s:
                raw = _ssh(r, WIFI_W)
                v = _kv(raw)
                rates = [ln for ln in raw.splitlines() if "bitrate:" in ln]
                mbit = [float(m) for m in re.findall(r"bitrate: ([0-9.]+) MBit/s", "\n".join(rates))]
                wide = any(re.search(r"\b(40|80|160)MHz\b|VHT", ln) for ln in rates)
                width = v.get("info", "")
                twenty = width == "width: 20 MHz" or (not width and v.get("bw_mode") == "0")
                conf = _ssh(r, "grep -rhoE 'rtw_bw_mode=[0-9]+|bw_mode=[0-9]+|disable_ht40[^ ]*|ht40[^ ]*' "
                               "/etc/modprobe.d 2>/dev/null; grep -rhoE '^(channel-width|wifi.band)=.*' "
                               "/etc/NetworkManager 2>/dev/null; true").split()
                res[n] = {"width": width or None, "bw_mode": v.get("bw_mode"), "rates": rates, "wide": wide,
                          "set_by": conf[:4]}
                if not twenty or not rates or wide or any(x > 72.2 for x in mbit):
                    raise Refused(f"{n}: {res[n]}")
                s.confirm(str(res[n]))
        return True, f"20 MHz WiFi on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# S39btpairings' restore() run in a folder of its own: its archive and state under $R
BTP_SANDBOX = r"""
R=/tmp/bench_btp
rm -rf $R; mkdir -p $R/var/lib/bluetooth
cp /mnt/backups/bluetooth.tgz $R/bluetooth.tgz
sed -e "s#^ARCHIVE=.*#ARCHIVE=$R/bluetooth.tgz#" -e "s#^STATE=.*#STATE=$R/var/lib/bluetooth#" \
    -e "s#^LIST=.*#LIST=$R/list#" -e "s#\"/\${name%/\*}\"#\"$R/\${name%/*}\"#" -e "s#> \"/\$name\"#> \"$R/\$name\"#" \
    -e '/modprobe/d' /etc/init.d/S39btpairings > $R/s39.sh
left=$(sed "s#$R/#SBX#g" $R/s39.sh | grep -nE '"/\$name|"/\$\{name|/var/lib/bluetooth|/mnt/backups|/tmp/btpairings' | grep -vE '^[0-9]+:[[:space:]]*#' | wc -l)
echo "left=$left"
if [ "$left" = 0 ]; then
    sh $R/s39.sh start > /dev/null 2>&1
    (cd $R && find var -type f) | while read -r f; do cmp -s "$R/$f" "/$f" && echo same || echo diff; done > $R/cmp
    echo "restored=$(grep -c . $R/cmp)"; echo "same=$(grep -c same $R/cmp)"
    echo "devices=$(ls -d $R/var/lib/bluetooth/*/??:* 2>/dev/null | wc -l)"
    d=$(ls -d $R/var/lib/bluetooth/*/??:* 2>/dev/null | head -1)
    if [ -n "$d" ]; then echo own > $d/info; sh $R/s39.sh start > /dev/null 2>&1; echo "kept_own=$(grep -c own $d/info)"; fi
fi
rm -rf $R
"""


def t_bt_pairings(o):
    """On both: the copy of the pairings on DATA (/mnt/backups/bluetooth.tgz) lists every device 'bluetoothctl devices
    Paired' has (none and no copy on a radio without pairings), S39btpairings there; 'btaudio-ctl status' answers HP,
    RX, MUTE tab separated; 'btaudio-ctl save' writes the copy anew with them (the copy kept aside first and put back
    byte for byte after); the restore at a new image's first start (S39btpairings start) run on that copy in a folder
    of its own: every file back as the radio has it, and a 'system' with pairings of its own keeps them"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the pairings' copy as found, btaudio-ctl status and save") as s:
                b0 = _kv(_ssh(r, BT_PAIR))
                paired, missing0 = _int(b0.get("paired")), _int(b0.get("missing"))
                found_ok = (paired == 0 and b0.get("backup") == "0") or (b0.get("backup") == "1" and missing0 == 0)
                status = _ssh(r, "btaudio-ctl status")
                rows = [ln.split("\t") for ln in status.strip().splitlines()]
                status_ok = [x[0] for x in rows] == ["HP", "RX", "MUTE"] and len(rows[0]) == 3 and \
                    all(len(x) == 2 and x[1] in ("yes", "no") for x in rows[1:])
                with _kept(r, "/mnt/backups/bluetooth.tgz"):
                    rc = _ssh(r, "btaudio-ctl save; echo rc=$?").strip().splitlines()
                    b1 = _kv(_ssh(r, BT_PAIR))
                    saved = rc[-1:] == ["rc=0"] and (paired == 0 or (b1.get("backup") == "1" and
                                                                      _int(b1.get("mtime"), 0) >= _int(b0.get("now"), 0) - 2
                                                                      and _int(b1.get("missing")) == 0))
                    sb = _kv(_ssh(r, BTP_SANDBOX, 120)) if paired > 0 else {}
                out.update(paired=paired, copy=b0.get("backup"), missing=missing0, s39=b0.get("s39"),
                           status=status.strip().replace("\t", " ").replace("\n", " | "), status_tabs=status_ok,
                           saved=saved, restore={k: sb.get(k) for k in ("left", "restored", "same", "devices",
                                                                       "kept_own")})
                if not found_ok or b0.get("s39") != "1" or not status_ok or not saved:
                    raise Refused(f"{n}: {out}")
                if paired > 0 and (sb.get("left") != "0" or _int(sb.get("restored"), 0) < 1 or
                                   sb.get("same") != sb.get("restored") or _int(sb.get("devices"), 0) < paired or
                                   sb.get("kept_own") != "1"):
                    raise Refused(f"{n}: the restore of the copy: {out['restore']}")
                s.confirm(str(out))
        none = [n for n, v in res.items() if not v.get("paired")]
        if len(none) == 2:
            return None, f"neither radio has a pairing: the copy and its restore not seen: {res}", res
        return True, f"the pairings' copy whole and restored on a new image only: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ---- reads over SSH (the 1:1 suite's cover_d batch did these; its module is not imported) ----

BT_A2DP = r"""
f=/etc/pulse/system.pa.d/btaudio.pa
echo "pa_headset=$(grep -c '^load-module module-bluetooth-discover headset=ofono' $f 2>/dev/null)"
echo "pa_policy=$(grep -c '^load-module module-bluetooth-policy .*a2dp_source=false' $f 2>/dev/null)"
m=$(PULSE_SERVER=unix:/var/run/pulse/native pactl list short modules 2>/dev/null)
echo "run_discover=$(echo "$m" | grep -c 'module-blue[a-z0-9]*-discover[[:space:]]*headset=ofono')"
echo "run_discover_all=$(echo "$m" | grep -c 'module-blue[a-z0-9]*-discover')"
echo "run_policy=$(echo "$m" | grep -c 'module-bluetooth-policy.*a2dp_source=false.*ag=false')"
pidof ofonod > /dev/null && echo ofono=1 || echo ofono=0
s=$(sdptool browse local 2>/dev/null)
echo "sdp_records=$(echo "$s" | grep -c 'Service RecHandle')"
echo "sdp_hfp_hsp=$(echo "$s" | grep -ci 'headset\|handsfree\|hands-free\|0x1108\|0x1112\|0x111e\|0x111f\|0x1131')"
"""
WIFI_W = r"""
echo "info=$(iw dev wlan0 info 2>/dev/null | grep -o 'width: [0-9]* MHz' | head -1)"
echo "bw_mode=$(cat /sys/module/8723bu/parameters/rtw_bw_mode 2>/dev/null)"
iw dev wlan0 link 2>/dev/null | grep -E '^[[:space:]]*(rx|tx) bitrate:' | sed 's/^[[:space:]]*//'
"""
BT_PAIR = r"""
p=$(bluetoothctl devices Paired 2>/dev/null | awk '{print toupper($2)}' | sort -u)
b=/mnt/backups/bluetooth.tgz
if [ -f $b ]; then
  t=$(gunzip -c $b 2>/dev/null | tar tf - 2>/dev/null | sed -n 's|^var/lib/bluetooth/[^/]*/\([0-9A-Fa-f:]\{17\}\)/$|\1|p' | tr a-f A-F | sort -u)
  echo "backup=1"; echo "mtime=$(date -r $b +%s)"
else t=; echo "backup=0"; echo "mtime=0"; fi
echo "now=$(date +%s)"
echo "paired=$(echo "$p" | grep -c :)"
echo "in_backup=$(echo "$t" | grep -c :)"
echo "missing=$(for m in $p; do echo "$t" | grep -qx "$m" || echo x; done | grep -c x)"
echo "s39=$([ -x /etc/init.d/S39btpairings ] && echo 1 || echo 0)"
"""
WIFI_CH = r"""
echo "model=$(tr '\0' ' ' < /proc/device-tree/compatible | grep -o 'xiegu,x6[12]00' | head -1)"
echo "spur=$(cat /sys/module/rtw_8723d/parameters/host_spur_khz 2>/dev/null)"
echo "freq=$(iw dev wlan0 link 2>/dev/null | sed -n 's/^[[:space:]]*freq: \([0-9]*\).*/\1/p')"
echo "signal=$(iw dev wlan0 link 2>/dev/null | sed -n 's/^[[:space:]]*signal: \(-*[0-9]*\).*/\1/p')"
echo "script=$([ -x /etc/NetworkManager/dispatcher.d/30-wifi-channel ] && echo 1 || echo 0)"
echo "logged=$(cat /var/log/messages.0 /var/log/messages 2>/dev/null | grep -c ' wifi: ')"
"""
BTCAT_READ = r"""
btcat-ctl status
bluetoothctl show 2>/dev/null | grep -E 'Powered:|Discoverable:|Pairable:' | sed 's/^[[:space:]]*//'
echo "untrusted=$(for m in $(bluetoothctl devices Paired 2>/dev/null | awk '{print $2}'); do bluetoothctl info $m | grep -q 'Trusted: yes' || echo x; done | grep -c x)"
echo "files=$(ls /tmp/btcat-pairing* 2>/dev/null | wc -l)"
echo "s94=$([ -x /etc/init.d/S94btcat ] && echo 1 || echo 0)"
echo "timeout=$(bluetoothctl show 2>/dev/null | sed -n 's/^[[:space:]]*DiscoverableTimeout: 0x\([0-9a-fA-F]*\).*/\1/p')"
"""


def _bench_key():
    """The bench's own test key (build/bench_ed25519, made once as the suite's web-ssh-keys makes it): (file, line)"""
    kf = os.path.join(TOP, "build", "bench_ed25519")
    if not os.path.exists(kf):
        os.makedirs(os.path.dirname(kf), exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "bench@suite", "-f", kf], check=True)
    return kf, open(kf + ".pub").read().strip()


def _login_with(kf, host):
    p = subprocess.run(["ssh", "-4", "-n", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8",
                        "-i", kf, f"root@{host}", "echo in"], capture_output=True, text=True, timeout=30)
    return p.stdout.strip() == "in"


# ======== btcat-ctl and S94btcat (btcat-ctl) ========

def _btcat(r):
    out = _ssh(r, BTCAT_READ)
    win = re.search(r"pairing window: (closed|(-?\d+) s left)", out)
    kv = _kv(out)
    return {"bt": kv.get("BTCAT_BT"), "closed": bool(win and win.group(1) == "closed"),
            "left": int(win.group(2)) if win and win.group(2) else None, "powered": "Powered: yes" in out,
            "disc": "Discoverable: yes" in out, "pair": "Pairable: yes" in out, "untrusted": _int(kv.get("untrusted")),
            "files": _int(kv.get("files")), "s94": kv.get("s94") == "1", "timeout": _int(kv.get("timeout") or "-1")}


# btcat-ctl's own words run in a folder of its own: its configuration and window files there, bluetoothctl and
# btaudio-ctl stood in for (what it asks of them written down): its 'bt off' is seen, the adapter never powered off
BTC_SANDBOX = r"""
R=/tmp/bench_btc
rm -rf $R; mkdir -p $R/bin
cp /mnt/btcat.conf $R/btcat.conf 2>/dev/null || : > $R/btcat.conf
cat > $R/bin/bluetoothctl <<'EOF'
#!/bin/sh
echo "$*" >> /tmp/bench_btc/asked
EOF
cat > $R/bin/btaudio-ctl <<'EOF'
#!/bin/sh
echo "btaudio-ctl $*" >> /tmp/bench_btc/asked
EOF
chmod +x $R/bin/*
sed -e "s#^CONF=.*#CONF=$R/btcat.conf#" -e "s#^WIN=.*#WIN=$R/pairing#" -e "s#/usr/sbin/btaudio-ctl#btaudio-ctl#g" \
    /usr/sbin/btcat-ctl > $R/btcat-ctl
left=$(sed "s#$R/#SBX#g" $R/btcat-ctl | grep -nE '/mnt/btcat|/tmp/btcat-pairing|/usr/sbin/btaudio' | grep -vE '^[0-9]+:[[:space:]]*#' | wc -l)
echo "left=$left"
if [ "$left" = 0 ]; then
    run() { PATH=$R/bin:$PATH sh $R/btcat-ctl "$@" > $R/out 2>&1; }
    : > $R/asked; run bt off; echo "off_asked=$(tr '\n' '|' < $R/asked)"; echo "off_conf=$(grep '^BTCAT_BT=' $R/btcat.conf)"
    run status; echo "off_status=$(tr '\n' '|' < $R/out)"
    : > $R/asked; run discoverable on; echo "off_disc=$(tr '\n' '|' < $R/asked)"; echo "off_win=$([ -f $R/pairing ] && echo open || echo none)"
    : > $R/asked; run bt on; echo "on_asked=$(tr '\n' '|' < $R/asked)"; echo "on_conf=$(grep '^BTCAT_BT=' $R/btcat.conf)"
    : > $R/asked; run discoverable on; echo "on_disc=$(tr '\n' '|' < $R/asked)"; echo "on_win=$([ -f $R/pairing ] && echo open || echo none)"
    run discoverable off
fi
kill $(cat $R/pairing.pid 2>/dev/null) 2>/dev/null
rm -rf $R
"""


def t_btcat_ctl(o):
    """btcat-ctl on each radio in turn, as found with Bluetooth on and its window closed (else left alone): 'status'
    says BTCAT_BT and the window; 'discoverable on' opens it (about 180 s left, BlueZ discoverable and pairable, the
    window file); 'discoverable off' closes it (BlueZ hidden, the files gone, BlueZ's own timeout put back); 'apply'
    leaves Bluetooth on and the window closed. 'bt off' and 'bt on' run in a folder of the radio's own with bluetoothctl
    stood in for (never Bluetooth off: the X6200's WiFi stalls): off asks 'power off' and writes BTCAT_BT=no, and a
    window is then refused; on asks 'power on' and writes yes, a window opens. S94btcat restart (with the GUI stopped
    and started round it, one command, as at a start: the GUI opens the CAT pty after it): btcat running again under a
    new pid, the pty bound over /dev/ttyS2, btcat-setup done again, btgps-ctl's keeper running, Bluetooth on"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            s0 = _btcat(r)
            if s0["bt"] != "yes" or not s0["closed"] or s0["untrusted"] != 0 or s0["disc"] or not s0["powered"]:
                raise Refused(f"{n}: as found BTCAT_BT={s0['bt']}, window closed {s0['closed']}, powered "
                              f"{s0['powered']}, discoverable {s0['disc']}, {s0['untrusted']} paired untrusted: "
                              f"left alone")
            with o.step(f"{n}: status, discoverable on and off, apply") as s:
                with _kept(r, "/mnt/btcat.conf"), _kept(r, "/mnt/backups/bluetooth.tgz"):
                    try:
                        _ssh(r, "btcat-ctl discoverable on")
                        s1 = _btcat(r)
                    finally:
                        _ssh(r, "btcat-ctl discoverable off")
                        if s0["timeout"] >= 0:
                            _ssh(r, f"bluetoothctl discoverable-timeout {s0['timeout']} > /dev/null")
                    s2 = _btcat(r)
                    _ssh(r, "btcat-ctl apply")
                    s3 = _btcat(r)
                out.update(opened=s1["left"], open_disc=s1["disc"], open_pair=s1["pair"], closed=s2["closed"],
                           files_after=s2["files"], apply_powered=s3["powered"], apply_closed=s3["closed"])
                if s1["left"] is None or not 170 <= s1["left"] <= 180 or not s1["disc"] or not s1["pair"]:
                    raise Refused(f"{n}: discoverable on: {s1}")
                if not s2["closed"] or s2["disc"] or s2["pair"] or s2["files"] != 0 or s2["timeout"] != s0["timeout"]:
                    raise Refused(f"{n}: discoverable off: {s2}")
                if not s3["powered"] or not s3["closed"] or s3["bt"] != "yes":
                    raise Refused(f"{n}: apply: {s3}")
                s.confirm(str(out))
            with o.step(f"{n}: 'bt off' and 'bt on' in a folder of their own (bluetoothctl stood in for)") as s:
                v = _kv(_ssh(r, BTC_SANDBOX, 60))
                out["sandbox"] = v
                if v.get("left") != "0":
                    raise Refused(f"{n}: the sandbox's btcat-ctl still names the radio's files: not run")
                if "power off" not in v.get("off_asked", "") or v.get("off_conf") != "BTCAT_BT=no" or \
                        "BTCAT_BT=no" not in v.get("off_status", "") or "discoverable on" in v.get("off_disc", "") or \
                        v.get("off_win") != "none":
                    raise Refused(f"{n}: bt off: {v}")
                if "power on" not in v.get("on_asked", "") or v.get("on_conf") != "BTCAT_BT=yes" or \
                        "discoverable on" not in v.get("on_disc", "") or v.get("on_win") != "open":
                    raise Refused(f"{n}: bt on: {v}")
                s.confirm("bt off: power off asked, BTCAT_BT=no, no window; bt on: power on, yes, a window")
            with o.step(f"{n}: S94btcat restart inside a GUI restart: btcat, its pty, btcat-setup, the GPS keeper") as s:
                p0 = _ssh(r, "pidof btcat; true").strip()
                oa.gui_restart(o, n, "S94btcat restarted with the GUI stopped",
                               "rm -f /tmp/btcat-setup.done; /etc/init.d/S94btcat restart > /tmp/bench_s94.txt 2>&1")
                ok = _until(lambda: "YES" in _ssh(r, "[ -f /tmp/btcat-setup.done ] && echo YES; true"), 40, 2)
                v = _kv(_ssh(r, "echo pid=$(pidof btcat); echo pty=$(grep -c ' /dev/ttyS2 ' /proc/self/mountinfo); "
                               "echo keeper=$(ps | grep -c '[b]tgps-ctl run'); echo said=$(tr '\\n' ' ' < "
                               "/tmp/bench_s94.txt); rm -f /tmp/bench_s94.txt; bluetoothctl show | grep -c "
                               "'Powered: yes'"))
                out["restart"] = {"pid": (p0, v.get("pid")), "pty": v.get("pty"), "setup": ok,
                                  "keeper": v.get("keeper"), "said": v.get("said")}
                if not v.get("pid") or v.get("pid") == p0 or _int(v.get("pty"), 0) < 1 or not ok or \
                        _int(v.get("keeper"), 0) < 1 or "OK" not in str(v.get("said")):
                    raise Refused(f"{n}: after S94btcat restart: {out['restart']}")
                if not _btcat(r)["powered"]:
                    raise Refused(f"{n}: Bluetooth not on after S94btcat restart")
                s.confirm(str(out["restart"]))
        return True, f"btcat-ctl's every word and S94btcat's restart on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== GPS for gpsd Off: no tries (btgps-off-no-tries) ========

BTGPS_OFF_S = 300


def t_btgps_off(o):
    """On both at once: GPS for gpsd set Off (POST /api/btgps with no address, as the web page and Settings do; the
    radio's own choice kept in /mnt/btcat.conf aside and put back after): /tmp/btgps.state 'off' within 10 s, then for
    5 minutes no line added to /tmp/btgps.log and no btgps-bridge running (no connection tries at all); put back, a
    chosen GPS is looked for again (its state 'trying' or 'connected' within 60 s)"""
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        st, api = oa.http_json(r, "/api/btgps")
        if st != 200 or not isinstance(api, dict):
            raise Refused(f"{n}: GET /api/btgps {st}")
        out["found"] = {"state": api.get("state"), "chosen": bool(api.get("mac"))}
        with _kept(r, "/mnt/btcat.conf"):
            st2, _ = oa.http_json(r, "/api/btgps", "POST", {"mac": ""})
            if st2 != 200:
                raise Refused(f"{n}: POST /api/btgps off {st2}")
            if not _until(lambda: _ssh(r, "cat /tmp/btgps.state 2>/dev/null; true").strip() == "off", 45, 1):
                raise Refused(f"{n}: /tmp/btgps.state not 'off' 45 s after GPS Off (a try under way ends first)")
            a = _kv(_ssh(r, "echo log=$(wc -l < /tmp/btgps.log 2>/dev/null || echo 0); echo bridge=$(pidof btgps-bridge "
                           "| wc -w)"))
            seen_bridge = 0
            t0 = time.time()
            while time.time() - t0 < BTGPS_OFF_S:
                time.sleep(15)
                b = _kv(_ssh(r, "echo log=$(wc -l < /tmp/btgps.log 2>/dev/null || echo 0); echo bridge=$(pidof "
                               "btgps-bridge | wc -w); echo state=$(cat /tmp/btgps.state 2>/dev/null)"))
                seen_bridge = max(seen_bridge, _int(b.get("bridge"), 0))
                if b.get("log") != a.get("log") or b.get("state") != "off":
                    raise Refused(f"{n}: GPS Off: btgps.log {a.get('log')} -> {b.get('log')} lines, state "
                                  f"{b.get('state')} after {time.time() - t0:.0f} s")
            out.update(log_lines=a.get("log"), bridge=seen_bridge)
            if seen_bridge:
                raise Refused(f"{n}: btgps-bridge ran with GPS Off")
        if out["found"]["chosen"]:
            out["back"] = _until(lambda: _ssh(r, "cat /tmp/btgps.state; true").strip() in ("trying", "connected"), 60, 3)
            if not out["back"]:
                raise Refused(f"{n}: its GPS put back but not looked for again within 60 s")
        return out

    try:
        with o.step(f"both: GPS for gpsd Off, {BTGPS_OFF_S // 60} minutes without a try, put back") as s:
            H.in_parallel(o, one, wait=BTGPS_OFF_S + 180)
            s.confirm(str(res))
        return True, f"GPS Off: no tries for {BTGPS_OFF_S // 60} minutes on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== remote_sessions.conf and its .bak (sessions-file-bak) ========

SESS = "/mnt/remote_sessions.conf"


def _sess_restart(o, n, why, between):
    """n's GUI stopped, between run, started again (one command), its remote reconnected with the bench's token:
    True when the bench's session came back with its role (control taken), False when the radio refused it"""
    r = o.r[n]
    with _planned(o, [n], why):
        _ssh(r, f"/etc/init.d/S95gui stop >/dev/null 2>&1\n{between}\n/etc/init.d/S95gui start >/dev/null 2>&1", 120)
        time.sleep(8)
        try:
            _relink(o, n, why, secs=120)
        except Refused as e:
            o.st.ev(f"{n}: not back after {why}: {e}", "bad")
            return False
    return bool(r.ctl_mine)


def t_sessions_bak(o):
    """On each radio in turn, remote_sessions.conf and its .bak kept in /mnt/bench_backups: the .bak there beside it,
    with the same sessions (the copy written after each change, the hashes only). The file emptied and the GUI
    started again (one command): the bench's token still gives its role (the copy taken), the GUI's log says 'empty:
    its copy's N paired browser(s) taken' and the file is written whole again from it (no .tmp left). Then made
    unreadable (a folder in its place): the token still works, the log says 'unreadable'. Both files put back as kept
    with a last GUI restart, the token working"""
    res = {}
    for n, r in _both(o):
        out = res[n] = {}
        k = f"{BK}/sy3_sessions"
        kept = False
        try:
            with o.step(f"{n}: the file and its .bak kept; the .bak there with the same sessions") as s:
                v = _kv(_ssh(r, f"mkdir -p {k} && cp -p {SESS} {SESS}.bak {k}/ && echo kept=1; echo lines=$(grep -c . "
                               f"{SESS}); echo bak=$(grep -c . {SESS}.bak 2>/dev/null); echo same=$(cut -f1 {SESS} | "
                               f"sort | md5sum | cut -c1-8)/$(cut -f1 {SESS}.bak | sort | md5sum | cut -c1-8)"))
                out["found"] = v
                if v.get("kept") != "1":
                    raise Refused(f"{n}: the sessions files not kept aside: nothing changed")
                kept = True
                a, b = (v.get("same") or "/").split("/")
                if _int(v.get("lines"), 0) < 1 or v.get("lines") != v.get("bak") or a != b:
                    raise Refused(f"{n}: as found: {v} (a .bak with the same sessions wanted)")
                s.confirm(str(v))
            with o.step(f"{n}: the file emptied, the GUI started again: the token works, the copy taken") as s:
                ok = _sess_restart(o, n, "its sessions file emptied", f": > {SESS}")
                said = _gui_log(r, r"remote: .*remote_sessions.conf (empty|unreadable)")
                v = _kv(_ssh(r, f"echo lines=$(grep -c . {SESS}); echo tmp=$(ls {SESS}.tmp 2>/dev/null | wc -l)"))
                out["empty"] = {"role": ok, "said": said[-1:], "lines": v.get("lines"), "tmp": v.get("tmp")}
                if not ok or not any("empty" in x for x in said) or v.get("lines") != out["found"].get("bak") or \
                        v.get("tmp") != "0":
                    raise Refused(f"{n}: from an empty file: {out['empty']}")
                s.confirm(str(out["empty"]))
            with o.step(f"{n}: a folder in its place (unreadable): the token works, 'unreadable' said") as s:
                ok = _sess_restart(o, n, "its sessions file made unreadable", f"rm -f {SESS}; mkdir {SESS}")
                said = _gui_log(r, r"remote: .*remote_sessions.conf (empty|unreadable)")
                out["unreadable"] = {"role": ok, "said": said[-1:]}
                if not ok or not any("unreadable" in x for x in said):
                    raise Refused(f"{n}: from an unreadable file: {out['unreadable']}")
                s.confirm(str(out["unreadable"]))
        except CATCH as e:
            out["error"] = _err(e)
        finally:
            if kept:
                back = _sess_restart(o, n, "its sessions files put back as kept",
                                     f"[ -d {SESS} ] && rmdir {SESS}; cp -p {k}/remote_sessions.conf {SESS} && cp -p "
                                     f"{k}/remote_sessions.conf.bak {SESS}.bak && rm -rf {k}")
                out["put_back"] = back
                if not back:
                    o.st.ev(f"{n}: the sessions files put back but the bench's token refused: see {k}", "bad")
        if out.get("error"):
            oa.home_both(o)
            return False, f"{n}: {out['error']}", res
    oa.home_both(o)
    return True, f"the sessions file's copy taken when it came back empty or unreadable, on both: {res}", res


# ======== The radios' names by mDNS (mdns-name) ========

def t_mdns(o):
    """For each radio from this computer: its name (x6100.local, x6200.local) resolves to the radio's own addresses;
    its hostname is that name, avahi-daemon runs, configured for every interface (no allow-interfaces keeping it to
    the WiFi: an Ethernet or a tether is announced too; the interfaces it publishes on said); http://<name>/ answers
    200 and TCI on <name>:50001 greets with 'ready;'"""
    ps = _m("orch_cov_p_sys")
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: {r.host} resolved, its web page and TCI by that name; Avahi on every interface") as s:
                addrs = sorted({a[4][0] for a in socket.getaddrinfo(r.host, 80, socket.AF_INET)})
                v = _ssh(r, "hostname; pidof avahi-daemon > /dev/null && echo avahi=1 || echo avahi=0; "
                            "ip -4 -o addr show | awk '$2 != \"lo\" {print \"addr=\" $4 \" \" $2}'; "
                            "grep -E '^[[:space:]]*(allow|deny)-interfaces' /etc/avahi/avahi-daemon.conf 2>/dev/null "
                            "| sed 's/^/conf=/'; true")
                lines = v.strip().splitlines()
                own = [ln[5:].split()[0].split("/")[0] for ln in lines if ln.startswith("addr=")]
                ifs = sorted({ln.split()[-1] for ln in lines if ln.startswith("addr=")})
                conf = [ln[5:] for ln in lines if ln.startswith("conf=")]
                allow = next((c for c in conf if c.strip().startswith("allow-interfaces")), None)
                st, _ = oa.http(r, "/")
                greet = ps._tci_texts(r.host, 50001, 3.0)
                res[n] = {"addrs": len(addrs), "own": set(addrs) <= set(own), "hostname": lines[0] if lines else "",
                          "avahi": "avahi=1" in v, "interfaces": ifs, "allow": allow, "web": st,
                          "tci": any(x.lower().startswith("ready") for x in greet)}
                if not addrs or not res[n]["own"] or res[n]["hostname"] != r.host.split(".")[0] or \
                        not res[n]["avahi"] or st != 200 or not res[n]["tci"]:
                    raise Refused(f"{n}: {res[n]}")
                if allow and not re.search(r"\b(eth|usb|en)", allow):
                    raise Refused(f"{n}: avahi-daemon.conf keeps it to {allow!r}: no Ethernet announced")
                s.confirm(str(res[n]))
        return True, f"both radios found by name, their web page and TCI by it: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== /mnt/ssh/authorized_keys taken over at the first start (ssh-legacy-import) ========

def t_ssh_import(o):
    """On each radio (as found with no /mnt/ssh: else left alone), root's authorized_keys and backup.tgz kept aside
    first: the bench's test key put in /mnt/ssh/authorized_keys (v0.3.1-v0.3.5's place), the web server started
    again by its own start script (its start imports it): the key in root's file once, /mnt/ssh holding only
    authorized_keys.imported, a login with that key taken; the web server answering again; started again once more:
    root's file unchanged (nothing imported twice). /mnt/ssh removed and both files put back byte for byte"""
    res = {}
    kf, pub = _bench_key()
    try:
        for n, r in _both(o):
            out = res[n] = {}
            pre = _ssh(r, "[ -e /mnt/ssh ] && echo there || echo none; grep -l x6100_webserver /etc/init.d/* "
                          "2>/dev/null | head -1").split()
            if pre[:1] != ["none"]:
                raise Refused(f"{n}: /mnt/ssh is there as found: left alone")
            init = pre[1] if len(pre) > 1 else ""
            if not init:
                raise Refused(f"{n}: no start script of the web server in /etc/init.d")
            with o.step(f"{n}: a key in /mnt/ssh/authorized_keys, the web server's start ({init}) takes it") as s:
                with _kept(r, "/root/.ssh/authorized_keys") as had, _kept(r, "/mnt/backups/backup.tgz"):
                    if not had:
                        raise Refused(f"{n}: root has no authorized_keys to keep aside: nothing tried")
                    try:
                        _ssh(r, f"mkdir /mnt/ssh && printf '%s\\n' {shlex.quote(pub)} > /mnt/ssh/authorized_keys")
                        _ssh(r, f"{init} stop > /dev/null 2>&1; sleep 1; {init} start > /dev/null 2>&1; true", 60)
                        up = _until(lambda: oa.http(r, "/")[0] == 200, 60, 2)
                        v = _kv(_ssh(r, "echo n=$(grep -c bench@suite /root/.ssh/authorized_keys); echo ls=$(ls /mnt/ssh "
                                        "| tr '\\n' ' '); echo md5=$(md5sum < /root/.ssh/authorized_keys | cut -c1-12)"))
                        login = _login_with(kf, r.host)
                        _ssh(r, f"{init} stop > /dev/null 2>&1; sleep 1; {init} start > /dev/null 2>&1; true", 60)
                        up2 = _until(lambda: oa.http(r, "/")[0] == 200, 60, 2)
                        again = _kv(_ssh(r, "echo md5=$(md5sum < /root/.ssh/authorized_keys | cut -c1-12)")).get("md5")
                    finally:
                        _ssh_q(r, "rm -f /mnt/ssh/authorized_keys /mnt/ssh/authorized_keys.imported; rmdir /mnt/ssh "
                                  "2>/dev/null; true")
                out.update(web_up=(up, up2), in_root=v.get("n"), mnt_ssh=v.get("ls"), login=login,
                           second_same=again == v.get("md5"),
                           left=_ssh(r, "[ -e /mnt/ssh ] && echo there || echo none").strip())
                if not up or not up2 or v.get("n") != "1" or (v.get("ls") or "").strip() != "authorized_keys.imported" \
                        or not login or again != v.get("md5") or out["left"] != "none":
                    raise Refused(f"{n}: {out}")
                s.confirm(str(out))
        return True, f"the old keys' place taken over at the web server's start on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The receiver's audio never played again (audio-no-2s-replay) ========

TCI_PANEL = ("audio_samplerate:24000;audio_stream_sample_type:int16;audio_stream_channels:1;"
             "audio_stream_samples:512;audio_start:0;")
SOAK_S = 1800


def _tci_soak(host, secs):
    """TCI's RX audio for secs as the Panel takes it (24 kHz int16 mono): frames counted, each live one (16 or more
    sample values: the receiver's noise) hashed (a replay of the last 2 s brings back payloads byte for byte), the
    samples' count against the wall clock after the first 2 s: a replay of 2 s puts the audio 2 s ahead of the clock
    for good (ahead_s, drift_s), where a WiFi stall only holds it back a moment (its burst catches up)"""
    import array
    import base64
    import hashlib
    import struct
    s = socket.create_connection((host, 50001), 8)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall((f"GET / HTTP/1.1\r\nHost: {host}:50001\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        d = s.recv(4096)
        if not d:
            raise Refused(f"{host}: TCI closed during the handshake")
        buf += d
    buf = bytearray(buf.partition(b"\r\n\r\n")[2])
    s.settimeout(0.5)

    def send(op, payload):
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
        s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
    st = {"frames": 0, "samples": 0, "live": 0, "repeats": 0, "gap": 0.0, "rate": None, "closed": False,
          "drift_s": 0.0, "ahead_s": 0.0}
    seen, last, t0, base = set(), None, time.time(), None
    dev0 = None                     # the audio against the clock in its first 10 s (its most ahead: the network's)
    try:
        send(1, TCI_PANEL.encode())
        while time.time() - t0 < secs and not st["closed"]:
            try:
                d = s.recv(262144)
                if not d:
                    st["closed"] = True
                buf += d
            except socket.timeout:
                pass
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
                op, p = buf[0] & 0x0F, bytes(buf[i:i + n])
                del buf[:i + n]
                now = time.time()
                if op == 9:
                    send(0xA, p)
                elif op == 8:
                    st["closed"] = True
                elif op == 2 and len(p) > 64 and struct.unpack_from("<8I", p, 0)[6] == 1:
                    st["rate"] = struct.unpack_from("<8I", p, 0)[1]
                    pay = p[64:]
                    st["frames"] += 1
                    st["samples"] += len(pay) // 2
                    if last is not None:
                        st["gap"] = max(st["gap"], now - last)
                    last = now
                    if now - t0 >= 2.0 and st["rate"]:
                        if base is None:
                            base = (now, st["samples"])
                        dev = (st["samples"] - base[1]) / st["rate"] - (now - base[0])
                        if now - base[0] < 10.0:
                            dev0 = dev if dev0 is None else max(dev0, dev)
                        elif dev0 is not None:
                            st["ahead_s"] = max(st["ahead_s"], dev - dev0)
                            st["drift_s"] = dev - dev0
                    a = array.array("h")
                    a.frombytes(pay[:len(pay) // 2 * 2])
                    if len(set(a)) >= 16:
                        st["live"] += 1
                        h = hashlib.blake2b(pay, digest_size=12).digest()
                        if h in seen:
                            st["repeats"] += 1
                        seen.add(h)
        try:
            send(1, b"audio_stop:0;")
        except OSError:
            pass
    finally:
        s.close()
    if base and last and last > base[0]:
        st["share"] = (st["samples"] - base[1]) / st["rate"] / (last - base[0])
    else:
        st["share"] = None
    return st


def t_tci_no_replay(o):
    """Both radios on 14.200 USB (the receiver's own noise, no preamp or attenuator), TCI's RX audio taken from this
    computer for 30 minutes from each at once, as the Panel takes it: no live frame ever came twice (the DMA position
    bug played the last 2 s again: dozens of repeated payloads), the samples kept with the wall clock (99.5-100.5 % of
    real time after the first 2 s, never 0.5 s ahead of its first 10 s nor 0.5 s off at the end: a 2 s replay would
    show), no gap
    of a second, the stream never closed. A Bluetooth GPS being looked for meanwhile (its tries stall the X6200's
    WiFi) is counted and said"""
    res = {}

    def one(n, r):
        g0 = _int(_ssh(r, "wc -l < /tmp/btgps.log 2>/dev/null || echo 0").strip(), 0)
        a = _tci_soak(r.host, SOAK_S)
        g1 = _int(_ssh(r, "wc -l < /tmp/btgps.log 2>/dev/null || echo 0").strip(), 0)
        a["gps_tries"] = max(0, g1 - g0)
        a["share"] = round(a["share"], 4) if a.get("share") else None
        a["drift_s"], a["ahead_s"], a["gap"] = round(a["drift_s"], 3), round(a["ahead_s"], 3), round(a["gap"], 3)
        res[n] = a
        if a["frames"] == 0 or a["closed"]:
            raise Refused(f"{n}: TCI's audio {a}")
        if a["live"] < a["frames"] // 2:
            raise Refused(f"{n}: too little live sound to look for repeats: {a}")
        if a["repeats"]:
            raise Refused(f"{n}: {a['repeats']} frames of sound came twice: {a}")
        if a["ahead_s"] >= 0.5:
            raise Refused(f"{n}: the audio ran {a['ahead_s']} s ahead of the clock (played again?): {a}")
        if a["share"] is None or not 0.995 <= a["share"] <= 1.005 or abs(a["drift_s"]) >= 0.5:
            if not a["gps_tries"]:
                raise Refused(f"{n}: the samples against the clock: {a}")
        if a["gap"] >= 1.0 and not a["gps_tries"]:
            raise Refused(f"{n}: a gap of {a['gap']} s: {a}")
        return a

    try:
        with o.step("both on 14.200 USB, the receiver's noise") as s:
            want, checks = bench.rx_profile(14200000, 2, pre=0, att=0)
            o.both(want, checks)
            s.confirm("alike")
        with o.step(f"TCI's audio from both for {SOAK_S // 60} minutes: no repeat, with the clock") as s:
            H.in_parallel(o, one, wait=SOAK_S + 120)
            s.confirm(str(res))
        gps = {n: v["gps_tries"] for n, v in res.items() if v.get("gps_tries") and
               (v["gap"] >= 1.0 or abs(v["drift_s"]) >= 0.5 or not 0.995 <= (v["share"] or 0) <= 1.005)}
        if gps:
            return None, f"no repeats; a stall while a Bluetooth GPS was tried {gps}: {res}", res
        return True, f"{SOAK_S // 60} minutes of the receiver's audio on both: never played again, with the clock: " \
                     f"{res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== x6x00-gui-watch (system-gui-watch) ========

PTRACE_HOLD = r"""
import ctypes, os, sys, time
pid, secs = int(sys.argv[1]), float(sys.argv[2])
libc = ctypes.CDLL(None, use_errno=True)
if libc.ptrace(16, pid, 0, 0) != 0:        # PTRACE_ATTACH: a tracer on the GUI's main thread (its TracerPid)
    print("attach failed", ctypes.get_errno()); sys.exit(1)
os.waitpid(pid, 0x40000000)                 # __WALL: its stop taken
print("attached", flush=True)
time.sleep(secs)
libc.ptrace(17, pid, 0, 0)                  # PTRACE_DETACH: it runs on
print("detached")
"""


def _watch_log(r):
    return _int(_ssh(r, "grep -c 'hung' /mnt/app_logs/gui_watch.log 2>/dev/null || echo 0").strip(), 0)


def _boot(r):
    return _ssh_q(r, "cat /proc/sys/kernel/random/boot_id", 12).strip()


def t_gui_watch(o):
    """On each radio in turn, on the owner's word (its last step restarts the radio): x6x00-gui-watch running; once
    the GUI has run 2 minutes, three freezes it must leave alone, each 80 s (under the X6200 base's 3 minutes): with
    /mnt/no-gui-watch there (kill -STOP, then -CONT; the file removed after), with a debugger on it (a ptrace tracer:
    TracerPid set), and the GUI stopped by its start script (S95gui stop, 80 s, start: one command): each time the same
    boot, no line in gui_watch.log. Then the GUI frozen alone (kill -STOP): within about 75 s gui_watch.log says 'GUI
    <pid> hung ... restarting the radio (x6x00-reboot)', the radio restarts by itself (a new boot) and comes back with
    a new GUI, the watch running again"""
    H.owner_gate("hands", "each radio restarted by its GUI watch (someone at the radio in case it does not come back)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the watch running, the GUI 2 minutes up") as s:
                if _int(_ssh(r, "ps | grep -c '[x]6x00-gui-watch run'; true").strip(), 0) < 1:
                    raise Refused(f"{n}: x6x00-gui-watch not running")
                if "YES" in _ssh(r, "[ -e /mnt/no-gui-watch ] && echo YES; true"):
                    raise Refused(f"{n}: /mnt/no-gui-watch there as found (the owner's): left alone")
                age = _gui_age(r) or 0
                if age < 130:
                    time.sleep(130 - age)
                s.confirm(f"GUI up {max(age, 130):.0f} s")
            boot0, w0 = _boot(r), _watch_log(r)
            with o.step(f"{n}: frozen 80 s with /mnt/no-gui-watch: left alone") as s:
                pid = _gui_pid(r)
                with _planned(o, [n], "its GUI frozen 80 s with /mnt/no-gui-watch"):
                    try:
                        _ssh(r, f"touch /mnt/no-gui-watch && kill -STOP {pid}")
                        time.sleep(80)
                    finally:
                        _ssh_q(r, f"kill -CONT {pid}; rm -f /mnt/no-gui-watch")
                    time.sleep(6)
                    _relink(o, n, "after the freeze it was left with")
                out["no_watch"] = {"boot_same": _boot(r) == boot0, "pid_same": _gui_pid(r) == pid,
                                   "log": _watch_log(r) - w0}
                if not out["no_watch"]["boot_same"] or not out["no_watch"]["pid_same"] or out["no_watch"]["log"]:
                    raise Refused(f"{n}: with /mnt/no-gui-watch: {out['no_watch']}")
                s.confirm(str(out["no_watch"]))
            with o.step(f"{n}: a tracer on it 80 s (a debugger): left alone") as s:
                pid = _gui_pid(r)
                with _planned(o, [n], "a tracer on its GUI 80 s"):
                    try:
                        said = _ssh(r, f"python3 -c {shlex.quote(PTRACE_HOLD)} {pid} 80 2>&1; kill -CONT {pid}", 150)
                    finally:
                        _ssh_q(r, f"kill -CONT {pid}")
                    time.sleep(6)
                    _relink(o, n, "after the tracer let go")
                out["tracer"] = {"said": said.strip().splitlines()[-2:], "boot_same": _boot(r) == boot0,
                                 "pid_same": _gui_pid(r) == pid, "log": _watch_log(r) - w0}
                if "attached" not in said or not out["tracer"]["boot_same"] or not out["tracer"]["pid_same"] or \
                        out["tracer"]["log"]:
                    raise Refused(f"{n}: with a tracer: {out['tracer']}")
                s.confirm(str(out["tracer"]))
            with o.step(f"{n}: S95gui stop, 80 s, start (one command): left alone") as s:
                with _planned(o, [n], "its GUI stopped 80 s by its start script"):
                    _ssh(r, "/etc/init.d/S95gui stop >/dev/null 2>&1; sleep 80; /etc/init.d/S95gui start >/dev/null "
                            "2>&1", 150)
                    time.sleep(8)
                    _relink(o, n, "after S95gui's stop and start")
                out["s95"] = {"boot_same": _boot(r) == boot0, "log": _watch_log(r) - w0}
                if not out["s95"]["boot_same"] or out["s95"]["log"]:
                    raise Refused(f"{n}: S95gui's stop: {out['s95']}")
                s.confirm(str(out["s95"]))
            with o.step(f"{n}: the GUI frozen alone: 'hung' logged within 75 s, the radio restarted, back") as s:
                age = _gui_age(r) or 0
                if age < 130:
                    time.sleep(130 - age)
                pid = _gui_pid(r)
                with _planned(o, [n], "its GUI frozen: the watch restarts the radio"):
                    _ssh(r, f"kill -STOP {pid}")
                    t0 = time.time()
                    hung = _until(lambda: _watch_log(r) > w0 or not _boot(r), 110, 3)
                    took = time.time() - t0
                    new = _until(lambda: (lambda b: b and b != boot0)(_boot(r)), 360, 5)
                    if not new:
                        _ssh_q(r, f"kill -CONT {pid}")
                        raise Refused(f"{n}: no restart of the radio 6 minutes after its GUI froze")
                    _until(lambda: bool(_gui_pid(r)), 180, 3)
                    time.sleep(10)
                    _relink(o, n, "the radio back after its GUI watch's restart", secs=300)
                line = _ssh(r, "grep 'hung' /mnt/app_logs/gui_watch.log | tail -1").strip()
                out["hung"] = {"logged": hung, "within_s": round(took), "line": line[-120:], "new_pid": _gui_pid(r),
                               "watch": _int(_ssh(r, "ps | grep -c '[x]6x00-gui-watch run'; true").strip(), 0)}
                if not hung or took > 100 or f"GUI {pid} hung" not in line or "x6x00-reboot" not in line or \
                        out["hung"]["watch"] < 1:
                    raise Refused(f"{n}: the freeze: {out['hung']}")
                s.confirm(str(out["hung"]))
        return True, f"the GUI watch left three freezes alone and restarted a hung GUI's radio, on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _ssh_q(r, "rm -f /mnt/no-gui-watch; for p in $(pidof x6100_gui); do kill -CONT $p; done; true")
        oa.home_both(o)


# ======== Both updaters offered the same newest release (system-update-same-latest) ========

def t_update_same_latest(o):
    """On the owner's internet word, both radios: `x6100-update check` says the same 'latest', each with a bundle
    URL of its own model (-x6100- / -x6200-, '-update.tar.gz') from the same release (the same tag in the URL's
    path), none of the other's; the web's /api/update/check says the same on each"""
    H.owner_gate("internet", "both radios ask GitHub for the latest release")
    ps = _m("orch_cov_p_sys")
    res = {}
    try:
        with o.step("both: x6100-update check and the web's") as s:
            for n, r in _both(o):
                c = json.loads(_ssh(r, "x6100-update check", 90).strip().splitlines()[-1])
                code, w = ps._web(r, "/api/update/check", timeout=60)
                url = str(c.get("url") or "")
                tag = re.search(r"/download/([^/]+)/", url)
                res[n] = {"latest": c.get("latest"), "url_own": f"-{n}-" in url and url.endswith("-update.tar.gz"),
                          "url_other": f"-{_other(n)}-" in url, "tag": tag.group(1) if tag else None,
                          "web_same": isinstance(w, dict) and (w.get("latest"), w.get("url")) == (c.get("latest"), url)}
            a, b = res[H.A], res[H.B]
            if not a["latest"] or a["latest"] != b["latest"] or a["tag"] != b["tag"] or not a["url_own"] or \
                    not b["url_own"] or a["url_other"] or b["url_other"] or not a["web_same"] or not b["web_same"]:
                raise Refused(f"the two updaters: {res}")
            s.confirm(f"both v{a['latest']} ({a['tag']}), each its own model's bundle")
        return True, f"both offered v{res[H.A]['latest']}, each its own bundle: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The clock chip kept with the processor's clock (rtc-drift-correction) ========

# x6100-rtc's own rtc_read on the radio, its chip's read refused EINVAL (the PCF8563's low-voltage flag) once, then every
# time: the first read again and the time given, the second 'not reliable'
I2C_LOCK = "/run/lock/x6100-i2c.lock"   # the chip's bus and the base's link take turns (BOARD_I2C_LOCK)

RTC_PROBE = r"""
import errno, importlib.machinery, importlib.util, os
ld = importlib.machinery.SourceFileLoader("x6100_rtc", "/usr/sbin/x6100-rtc")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader("x6100_rtc", ld))
ld.exec_module(m)
import fcntl as realf
real, left = realf.ioctl, [1]
class F:
    def __getattr__(self, k):           # flock and its flags (bus_turn) as they are
        return getattr(realf, k)
    @staticmethod
    def ioctl(fd, req, arg):
        if req == m.RTC_RD_TIME and left[0] > 0:
            left[0] -= 1
            raise OSError(errno.EINVAL, "Invalid argument")
        return real(fd, req, arg)
m.fcntl = F()
fd = os.open(m.DEV, os.O_RDONLY)
try:
    try:
        once = str(m.rtc_read(fd))
    except Exception as e:
        once = "refused: %s" % e
    left[0] = 99
    try:
        always = "read %d" % m.rtc_read(fd)
    except Exception as e:
        always = str(e)
finally:
    os.close(fd)
print("once=" + once)
print("always=" + always)
# the chip's bus in its turn with the base's link: the lock held elsewhere 0.3 s, a read waits for it; held past
# bus_turn's wait, no read
import threading, time
lk = os.open(m.I2C_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
fd = os.open(m.DEV, os.O_RDONLY)
try:
    left[0] = 0
    realf.flock(lk, realf.LOCK_EX)
    threading.Timer(0.3, lambda: realf.flock(lk, realf.LOCK_UN)).start()
    t = time.monotonic()
    m.rtc_read(fd)
    waited = time.monotonic() - t
    realf.flock(lk, realf.LOCK_EX)
    try:
        with m.bus_turn(wait=0.1):
            m.rtc_read(fd)
        busy = "read"
    except RuntimeError as e:
        busy = str(e)
    realf.flock(lk, realf.LOCK_UN)
finally:
    os.close(fd)
    os.close(lk)
print("turn=waited %.2f / %s" % (waited, busy))
# a chip that stopped while running (the X6100's, 12-07: control 0xa3): the write's second not turning, save
# clears STOP and TEST1 alone and writes again, said in the log; i2c and the write faked, the chip not touched
import subprocess, time, types
left[0] = 0
said, ctl, sets, calls = [], [0xa3], [], [0]
def run(argv, **kw):
    out = types.SimpleNamespace(stdout="", returncode=0)
    if argv[0] == "i2cget":
        out.stdout = "0x%02x\n" % ctl[0]
    elif argv[0] == "i2cset":
        sets.append(argv[6])
        ctl[0] = int(argv[6], 16)
    return out
def wm(fd):
    calls[0] += 1
    if calls[0] == 1:
        raise RuntimeError("the clock chip does not count: stopped (its control register 0x%02x)" % ctl[0])
    return 0.25, time.time()
m.subprocess = types.SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
m.chip_bus = lambda: "1"
m.write_measure = wm
m.say = lambda msg, keep=False: said.append(msg)
m.rec_save = lambda r: None
try:
    m.save(True, learn=False, quiet=True)
except Exception as e:
    said.append("raised: %s" % e)
print("stopped=" + " / ".join(said) + " / set " + ",".join(sets) + " / writes %d" % calls[0])
"""


def t_rtc_drift(o):
    """On both: `x6100-rtc status`: a record with a learnt rate (ppm within 200, learnt n times) the same as
    /mnt/rtc-drift.json, written within the last 20 minutes (S02rtc's loop writes the chip again each 15: warm, it
    runs some 50 ppm slow) and still the chip's (it ran under 0.1 s since); hwclock -r -u of the chip (read in UTC)
    against date within a second once the record's phase is taken out (the chip's second falls anywhere in the
    system's: the PCF8563 keeps its own count through a write); `x6100-rtc load --dry-run` (what the next start
    does): the clock would move under 0.2 s; this boot's 'Clock chip: the system clock moved' line, kept in
    /var/log/x6100-rtc.log (or in the system log or the start trace; a start before that file and a system log
    turned over since: said, not judged). The tool's own read with its chip's read refused EINVAL (RTC_PROBE): once,
    read again and the time given (12-07: the X6100's chip read its low-voltage flag set now and then, its time good,
    and one such read ended the dry run); every time, 'not reliable' said; a chip that stopped while running (the
    X6100's the same day: control 0xa3, STOP and TEST1 set, its time standing) after a write whose second did not
    turn: those two bits alone cleared (0x03), written again, 'had stopped ... started' said (i2c and the write
    faked in RTC_PROBE). A chip misbehaving on its own (its low-voltage flag in the kernel's log since this start,
    STOP/TEST1 in its control register now, or the status refused: the X6100's on 12-07, its supply suspect) is said
    in the result; a check that then fails there is not judged and the test is a LOOK naming it (hardware for the
    owner); the tool's own handling (the faked reads) is judged on every chip. The chip's bus in its turn with the
    base's link (/run/lock/x6100-i2c.lock; 12-07: on the X6100 a chip read in the middle of a write to the base cut
    it short, and after one the base keyed itself for a second): RTC_PROBE's read waits while the lock is held
    elsewhere and gives up past its wait; the X6100's GUI is seen holding it (its register block each 3 s, polled
    8 s); and no write error on the X6100's base link (kernel log, base log) while this test reads its chip"""
    wsy = _m("orch_cov_w_system")
    res, sick, unjudged = {}, {}, {}
    naks0 = {}
    try:
        for n, r in _both(o):
            naks0[n] = _int(_ssh(r, "dmesg | grep -c 'i2c-0: sendbytes: NAK'; true").strip(), 0)
        for n, r in _both(o):
            with o.step(f"{n}: the chip's record and its age, hwclock, the next start's dry run, this boot's line") as s:
                try:                    # a chip that will not count: the status's last line its refusal
                    st = json.loads(_ssh(r, "x6100-rtc status 2>/dev/null | tail -1; true").strip() or "{}")
                except ValueError:
                    st = {}
                rec = st.get("record") or {}
                filej = _ssh(r, "cat /mnt/rtc-drift.json 2>/dev/null; true").strip()
                try:
                    fj = json.loads(filej or "{}")
                except ValueError:
                    fj = {}
                # hwclock prints the local time: TZ=UTC, as the record and date +%s are
                # read again on a refusal (the X6100's chip read its low-voltage flag now and then: one read empty)
                hw = _ssh(r, "for i in 1 2 3; do d=$(date +%s); h=$(TZ=UTC flock -w 3 " + I2C_LOCK + " hwclock -r -u "
                             "-f /dev/rtc1 2>/dev/null) && "
                             "[ -n \"$h\" ] && break; sleep 0.3; done; echo \"d=$d\"; echo \"h=$h\"; true")
                hk = _kv(hw)
                hws = None
                try:
                    import datetime
                    t = re.sub(r"\s+-?0\.\d+ seconds$", "", hk.get("h", "")).strip()
                    for fmt in ("%a %b %d %H:%M:%S %Y", "%Y-%m-%d %H:%M:%S"):
                        try:
                            hws = datetime.datetime.strptime(t, fmt).replace(tzinfo=datetime.timezone.utc).timestamp()
                            break
                        except ValueError:
                            continue
                except (ValueError, KeyError):
                    hws = None
                dry = _ssh(r, "x6100-rtc load --dry-run 2>&1 | tail -1").strip()
                probe = _kv(bench.ssh(r.host, "python3 -", timeout=30, input=RTC_PROBE))
                mv = re.search(r"would move ([+-][\d.]+) s \(the chip's second ([+-][\d.]+) s, its rate ([+-][\d.]+) "
                               r"ppm over ([\d.]+) h", dry)
                kept = _ssh(r, "cat /var/log/x6100-rtc.log 2>/dev/null; true").strip()
                boot_line = kept or _ssh(r, "cat /var/log/messages.0 /var/log/messages 2>/dev/null | grep 'Clock chip: "
                                            "the system clock moved' | tail -1; true").strip() or \
                    "\n".join(x for x in wsy._trace_text(r).splitlines() if "Clock chip" in x)[-200:]
                turned = _int(_ssh(r, "cat /var/log/messages.0 /var/log/messages 2>/dev/null | grep -c 'syslogd "
                                      "started'; true").strip(), 0) == 0
                phase = rec.get("phase")
                hw_off = (hws - _int(hk.get("d"), 0) - float(phase or 0)) if hws else None
                res[n] = {"ppm": rec.get("ppm"), "n": rec.get("n"), "trusted": rec.get("trusted"), "phase": phase,
                          "ran": st.get("ran_since_saved"), "hours": st.get("hours_since_saved"),
                          "file_same": fj == rec, "hw_off": None if hw_off is None else round(hw_off, 2),
                          "dry_move": mv.group(1) if mv else None, "refused": probe, "boot": boot_line[-140:] or
                          ("the system log turned over since the start" if turned else "")}
                health = _kv(_ssh(r, "echo \"vl=$(dmesg | grep -c 'low voltage detected')\"; for d in "
                                     "/sys/bus/i2c/devices/*-0051; do [ \"$(cat $d/name)\" = pcf8563 ] && b=${d##*/} "
                                     "&& echo \"ctl=$(flock -w 3 " + I2C_LOCK + " i2cget -f -y ${b%-0051} 0x51 0x00 b)"
                                     "\"; done; true"))
                why = []
                if _int(health.get("vl"), 0):
                    why.append(f"its low-voltage flag read {health['vl']} times since this start")
                if re.fullmatch(r"0x[0-9a-fA-F]{2}", health.get("ctl", "")) and int(health["ctl"], 16) & 0xA0:
                    why.append(f"its control register {health['ctl']} (STOP/TEST1)")
                if not rec:
                    why.append("its status refused: " + _ssh(r, "x6100-rtc status 2>&1 | tail -1; true").strip()[-90:])
                res[n]["chip"] = health
                bad = []
                if why:
                    sick[n] = why
                if not isinstance(rec.get("ppm"), (int, float)) or abs(rec["ppm"]) > 200 or _int(rec.get("n"), 0) < 1:
                    bad.append(f"no learnt rate ({rec.get('ppm')}, n {rec.get('n')})")
                if fj != rec:
                    bad.append("/mnt/rtc-drift.json differs from the status's record")
                hours = st.get("hours_since_saved")
                if not isinstance(hours, (int, float)) or hours > 0.34:
                    bad.append(f"the record written {hours} h ago (S02rtc's loop writes it each 15 min)")
                if st.get("ran_since_saved") is None or abs(float(st["ran_since_saved"])) > 0.1:
                    bad.append(f"the chip ran {st.get('ran_since_saved')} s since its record")
                if hw_off is None or abs(hw_off) > 1.0:
                    bad.append(f"hwclock -r {hk.get('h')!r} against date {hk.get('d')} (phase {phase})")
                if not mv or abs(float(mv.group(1))) >= 0.2:
                    bad.append(f"the dry run: {dry[-160:]!r}")
                if "Clock chip" not in boot_line and not turned:
                    bad.append("no 'Clock chip: the system clock moved' line of this boot")
                if not re.fullmatch(r"\d{10}", probe.get("once", "")) or \
                        abs(_int(probe.get("once"), 0) - _int(hk.get("d"), 0)) > 30:
                    bad.append(f"a read refused once not read again: {probe.get('once')!r}")
                # the tool's own handling (faked reads): judged on any chip
                handling = []
                if "not reliable" not in probe.get("always", ""):
                    handling.append(f"a read refused every time: {probe.get('always')!r}")
                stp = probe.get("stopped", "")
                if not all(x in stp for x in ("had stopped", "0xa3", "started (0x03)", "set 0x03", "writes 2")):
                    handling.append(f"a chip stopped while running not started: {stp!r}")
                tm = re.match(r"waited ([\d.]+) / (.*)", probe.get("turn", ""))
                if not tm or not 0.25 <= float(tm.group(1)) < 2.0 or "busy" not in tm.group(2):
                    handling.append(f"the chip read not in its turn with the base's link: {probe.get('turn')!r}")
                # the GUI's side: the X6100's holds the lock around each write to its base (the block each 3 s)
                held = _kv(_ssh(r, "python3 -c \"import fcntl,os,time\nf=os.open('" + I2C_LOCK + "',os.O_RDWR|"
                                   "os.O_CREAT,0o644)\nb=n=0\nend=time.monotonic()+8\nwhile time.monotonic()<end:\n"
                                   " n+=1\n try:\n  fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); fcntl.flock(f,"
                                   "fcntl.LOCK_UN)\n except BlockingIOError: b+=1\n time.sleep(0.0005)\n"
                                   "print('busy=%d' % b); print('polls=%d' % n)\"; true", t=30))
                res[n]["gui_turn"] = held
                if n == "x6100" and _int(held.get("busy"), 0) < 1:
                    handling.append(f"the GUI's writes to its base not seen holding the lock (8 s polled: {held})")
                if handling:
                    raise Refused(f"{n}: {handling + bad}")
                if bad and n in sick:       # the chip's own fault: for the owner, not judged
                    unjudged[n] = bad
                    s.confirm(f"{n}: its chip misbehaving ({'; '.join(sick[n])}), so not judged: {bad}; {res[n]}")
                    continue
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(str(res[n]))
        with o.step("x6100: no write error on its base's link while its chip was read") as s:
            r = dict(_both(o))["x6100"]
            naks = _int(_ssh(r, "dmesg | grep -c 'i2c-0: sendbytes: NAK'; true").strip(), 0) - naks0["x6100"]
            if naks:
                raise Refused(f"{naks} write errors on the X6100's base link (i2c-0 NAKs) during the chip's reads: "
                              + _ssh(r, "tail -3 /mnt/base_i2c.log; true").strip()[-300:])
            s.confirm("no i2c-0 NAK in the kernel's log over the test")
        hw = "; ".join(f"{n}'s clock chip misbehaving (hardware: {', '.join(w)})" for n, w in sick.items())
        if unjudged:
            return None, f"{hw}: not judged there: {unjudged}; the tool's handling passed: {res}", res
        return True, f"the chip's record kept fresh, its phase and rate taken out, the next start's move small on " \
                     f"both{' (' + hw + ', the tool kept its time all the same)' if hw else ''}: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The GUI's layer by the GPU (gpu-gui-layer) ========

GPU_ON = "gpu: the GUI's layer turned onto the panel by the GPU (udmabuf)"
GPU_OFF = "gpu: no /dev/udmabuf, /mnt/gpu_gui.off or no planes"


def t_gpu_layer(o):
    """On each radio in turn: this GUI's log says the GPU turns its layer onto the panel ('... by the GPU (udmabuf)')
    where the kernel has /dev/udmabuf, else that the processor does; /mnt/gpu_gui.off made and the GUI started again
    (one command): the processor's line, not the GPU's, the screen still drawn (a picture not blank, the remote's
    state coming); the file removed and the GUI started again: as first found"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            if "YES" in _ssh(r, "[ -e /mnt/gpu_gui.off ] && echo YES; true"):
                raise Refused(f"{n}: /mnt/gpu_gui.off there as found (the owner's): left alone")
            udma = "YES" in _ssh(r, "[ -e /dev/udmabuf ] && echo YES; true")
            want = GPU_ON if udma else GPU_OFF
            with o.step(f"{n}: this GUI's line ({'the GPU' if udma else 'the processor'})") as s:
                on = _gui_log(r, re.escape(GPU_ON))
                off = _gui_log(r, re.escape(GPU_OFF))
                out["found"] = {"udmabuf": udma, "gpu_line": bool(on), "cpu_line": bool(off)}
                if (udma and not on) or (not udma and not off):
                    raise Refused(f"{n}: {out['found']} ({want!r} wanted)")
                s.confirm(str(out["found"]))
            try:
                with o.step(f"{n}: /mnt/gpu_gui.off and a GUI restart: the processor's line, the screen drawn") as s:
                    oa.gui_restart(o, n, "the GPU's layer off for the test", "touch /mnt/gpu_gui.off")
                    time.sleep(3)
                    on, off = _gui_log(r, re.escape(GPU_ON)), _gui_log(r, re.escape(GPU_OFF))
                    p = _shot(o, r, "gpu off")
                    lit = _m("orch_cov_w_screens")._lit(p, (0, 0, 800, 480), 40) if p else 0
                    out["off"] = {"gpu_line": bool(on), "cpu_line": bool(off), "lit": round(lit, 3),
                                  "state": bool(r.state.get("freq"))}
                    if on or not off or lit < 0.02 or not out["off"]["state"]:
                        raise Refused(f"{n}: with /mnt/gpu_gui.off: {out['off']}")
                    s.confirm(str(out["off"]))
            finally:
                with o.step(f"{n}: the file removed, the GUI restarted: as first found") as s:
                    oa.gui_restart(o, n, "the GPU's layer as found", "rm -f /mnt/gpu_gui.off")
                    time.sleep(3)
                    on = _gui_log(r, re.escape(GPU_ON))
                    out["back"] = {"gpu_line": bool(on), "file": "YES" in _ssh(r, "[ -e /mnt/gpu_gui.off ] && echo "
                                                                                 "YES; true")}
                    if out["back"]["file"] or (udma and not on):
                        raise Refused(f"{n}: not as found: {out['back']}")
                    s.confirm(str(out["back"]))
        return True, f"the GUI's layer by the GPU where it can, the processor's with gpu_gui.off: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== The SDRs on HOST (sdr-device-support, sdr-stuck-rtl-recovery, sdr-bladerf-*, sdr-hub-brownout-kernel) ========

ADSB_IDS = {"04d8:f8e8": "GNS 5890", "04d8:000a": "microADSB"}


def _usb_names(r):
    wc = _m("orch_cov_w_catsdr")
    out = _ssh(r, "lsusb 2>/dev/null; true", 20).lower()
    return sorted(set(wc._usb(r)) | {nm for vid, nm in ADSB_IDS.items() if vid in out})


def _b_names(o, r, label, *words):
    """Page B's picture: whether its RECEIVER and the title tag name every one of words"""
    wc = _m("orch_cov_w_catsdr")
    if r.state.get("pg") != "B":
        bench.open_page(r, "B")
        time.sleep(2.0)
    _, txt = wc._b_text(o, r, label)
    return all(oa.ocr_has(txt, w) for w in words), " ".join(txt.split())[:160]


def _musb_fixed(r):
    """The kernel's musb host disconnect fixes (musb_h_disable over 0x200 bytes: the patched kernel's, the daemon's own
    test) and uname -v"""
    ks = _ssh(r, "grep '\\[musb_hdrc\\]' /proc/kallsyms 2>/dev/null; true", 20)
    syms = sorted((int(a, 16), nm) for a, _, nm, _ in (x.split(None, 3) for x in ks.splitlines() if len(x.split()) >= 4))
    at = next((a for a, nm in syms if nm == "musb_h_disable"), None)
    nxt = next((a for a, _ in syms if at is not None and a > at), None)
    return bool(at and nxt and nxt - at > 0x200), _ssh(r, "uname -v").strip()


def t_sdr_devices(o):
    """The SDRs and ADS-B receivers the bench has, on the X6200's HOST through a powered hub (the owner's hands), each
    named wherever the RTL-SDR was: its RTL as found (lsusb, the daemon's log 'the RTL open, <tuner>', page B's
    RECEIVER and the title tag); a HackRF One plugged in beside it (a hub for several: the RTL kept open), the RTL
    pulled out: the HackRF opened by itself (hot-swapped: 'the HackRF at N S/s', B names HACKRF), the RTL back and the
    HackRF out: the RTL opened again; the same with a bladeRF 2.0 on its DC jack (B names BLADERF2); a GNS 5890 and a
    microADSB plugged in: lsusb names them and AIRSPACE's head names them as its receivers. The X6100's RTL named the
    same way. Not on the bench: a rad1o, a Jawbreaker, the bladeRF x40/x115 and other 2.0 micro boards, an R828D"""
    H.owner_gate("hands", "the bench's HackRF, bladeRF, GNS 5890 and microADSB plugged into the X6200's hub in turn")
    wc = _m("orch_cov_w_catsdr")
    res = {}
    n, r = H.B, o.r[H.B]
    try:
        with o.step("both: the RTL as found, named in lsusb, the daemon's log, B and the title") as s:
            oa.page_both(o, "B")
            for m, rr in _both(o):
                log = wc._sdr_log(rr)
                tuner = (re.findall(r"the RTL open, (R8\d\dD?T?\w*)", log) or [None])[-1]
                named, txt = _b_names(o, rr, "sdr devices rtl", "RTL") if tuner else (False, "")
                tuner_on_b = bool(tuner) and oa.ocr_has(txt, tuner)
                res[m] = {"usb": _usb_names(rr), "tuner": tuner, "b": named and tuner_on_b}
                if "RTL-SDR" not in res[m]["usb"] or not tuner or not res[m]["b"]:
                    raise Refused(f"{m}: the RTL not named everywhere: {res[m]} ({txt!r})")
            s.confirm(str({m: v["tuner"] for m, v in res.items()}))
        for dev, usb, word, logw in (("HackRF One", "HackRF One", "HACKRF", r"the HackRF at (\d+) S/s"),
                                     ("bladeRF 2.0 on its DC jack", "bladeRF", "BLADERF", r"the bladeRF open on")):
            with o.step(f"x6200: {dev} beside the RTL, then swapped for it and back") as s:
                out = res.setdefault(word.lower(), {})
                _ask(o, n, f"PLUG THE {dev.upper()} INTO THE HUB BESIDE THE RTL (KEEP THE RTL IN)",
                     lambda: any(usb in x for x in _usb_names(r)), 300, 3)
                time.sleep(4.0)
                out["rtl_kept"] = r.state.get("sdr") == 1 and "RTL-SDR" in _usb_names(r)
                n0 = wc._log_mark(r)
                _ask(o, n, "PULL THE RTL-SDR OUT OF THE HUB NOW", lambda: "RTL-SDR" not in _usb_names(r), 300, 3)
                opened = _until(lambda: re.search(logw, wc._log_since(r, n0)) is not None, 40, 2)
                time.sleep(3.0)
                named, txt = _b_names(o, r, f"sdr devices {word.lower()}", word)
                out.update(opened=opened, named=named)
                _ask(o, n, f"PLUG THE RTL-SDR BACK, THEN PULL THE {dev.split()[0].upper()} OUT",
                     lambda: "RTL-SDR" in _usb_names(r) and not any(usb in x for x in _usb_names(r)), 300, 3)
                out["rtl_back"] = _until(lambda: r.state.get("sdr") == 1 and "the RTL open" in wc._log_since(r, n0),
                                         40, 2)
                if not out["rtl_kept"] or not opened or not named or not out["rtl_back"]:
                    raise Refused(f"x6200: {dev}: {out} ({txt!r})")
                s.confirm(str(out))
        with o.step("x6200: a GNS 5890 and a microADSB: lsusb and AIRSPACE's head name them") as s:
            out = res.setdefault("adsb", {})
            _ask(o, n, "PLUG THE GNS 5890 AND THE MICROADSB INTO THE HUB",
                 lambda: {"GNS 5890", "microADSB"} <= set(_usb_names(r)), 300, 3)
            r.send("open sentry H")
            r.wait("AIRSPACE", lambda: r.state.get("win") == "Airspace", 15)
            time.sleep(4.0)
            p = oa.shot(o, r, "sdr devices airspace")
            head = oa.ocr(p, box=(0, 0, 800, 60), psm=11, scale=3) + oa.ocr(p, psm=11)
            out.update(usb=_usb_names(r), gns=oa.ocr_has(head, "GNS 5890"), micro=oa.ocr_has(head, "MICROADSB"))
            bench.close_apps(r)
            _ask(o, n, "PULL THE GNS 5890 AND THE MICROADSB OUT",
                 lambda: not ({"GNS 5890", "microADSB"} & set(_usb_names(r))), 300, 3)
            if not out["gns"] or not out["micro"]:
                raise Refused(f"x6200: AIRSPACE's head does not name both receivers: {out}")
            s.confirm(str(out))
        return True, f"every SDR and ADS-B receiver of the bench named and swapped in: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_stuck_rtl(o):
    """A stuck RTL's recovery whole, on the owner's word (someone to replug a stick that does not come back): the
    daemon's stall test (orch_cov_w_catsdr's sdr-stall-bounce: each radio's RTL bounced at its hub port and streaming
    again within 15 s, no second bounce inside the minute, no '/authorized' in the daemon, no oops); then on the
    X6200 another device on the RTL's own hub in use (the owner plugs the GNS 5890 into that hub: its cdc_acm bound):
    the stall test again: 'not bounced, as <it> on its hub is in use', the stick left open (STALLED, the state's sdr
    not 1), page B saying THE RTL-SDR SENDS NOTHING, nothing written to 'authorized'; pulled out and back by the
    owner: open again"""
    H.owner_gate("hands", "someone at the radios to replug an RTL-SDR and to put a second device on its hub")
    wc = _m("orch_cov_w_catsdr")
    res = {}
    try:
        with o.step("both: the daemon's stall test (sdr-stall-bounce's steps)") as s:
            ok, says, d = wc.t_sdr_stall_bounce(o)
            res["bounce"] = d
            if not ok:
                raise Refused(f"the stall test: {says}")
            s.confirm(says[:160])
        n, r = H.B, o.r[H.B]
        with o.step("x6200: a device in use on the RTL's hub: not bounced, left open, SENDS NOTHING on B") as s:
            _ask(o, n, "PLUG THE GNS 5890 INTO THE SAME HUB AS THE RTL-SDR",
                 lambda: "GNS 5890" in _usb_names(r), 300, 3)
            time.sleep(5.0)
            oa.page_both(o, "B")
            time.sleep(65)                                  # past the minute since the last bounce
            n0 = wc._log_mark(r)
            _ssh(r, "touch /tmp/rtlspec_stall")
            said = ""
            got = _until(lambda: "not bounced, as" in wc._log_since(r, n0) or "its port bounced" in
                         wc._log_since(r, n0), 20, 1)
            said = wc._log_since(r, n0)
            time.sleep(3.0)
            named, txt = _b_names(o, r, "stuck rtl sends nothing", "SENDS NOTHING")
            pid = _ssh(r, "pidof x6x00-rtlspec | cut -d' ' -f1; true").strip()
            binp = _ssh(r, f"readlink /proc/{pid}/exe 2>/dev/null; true").strip() or "/usr/bin/x6x00-rtlspec"
            auth = _int(_ssh(r, f"grep -c '/authorized' {binp} 2>/dev/null; true").strip() or 0, 0)
            res["busy"] = {"said": [x for x in said.splitlines() if "stalled" in x][-2:], "sdr": r.state.get("sdr"),
                           "b_says": named, "authorized_in_binary": auth}
            if not got or "not bounced, as" not in said or "its port bounced" in said:
                raise Refused(f"x6200: with a device in use on its hub: {res['busy']}")
            if r.state.get("sdr") == 1 or not named or auth:
                raise Refused(f"x6200: the stuck stick: {res['busy']} ({txt!r})")
            _ask(o, n, "PULL THE RTL-SDR OUT AND PLUG IT BACK (THE GNS 5890 OUT TOO)",
                 lambda: r.state.get("sdr") == 1 and "GNS 5890" not in _usb_names(r), 300, 3)
            res["busy"]["back"] = True
            s.confirm(str(res["busy"]))
        return True, f"a stuck RTL bounced once a minute at most, left open behind a busy hub: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def _owner_file(name, what):
    if not os.path.exists(os.path.join(bench.STATE, f"owner_ok_{name}")):
        raise Refused(f"needs the owner's word: {what} (owner_ok_{name} not there)")


def t_bladerf_fw(o):
    """The bladeRF's USB firmware written from the X6200, on the owner's word (owner_ok_bladerf_fw: it writes the
    board's firmware) and hands: a newer bladeRF_fw_v*.img in /mnt/bladerf (the owner's); the bladeRF plugged in on its
    DC jack: the daemon's log says it is writing the file and then 'written; the board starts it now', the board
    opened again ('the bladeRF open on'); pulled out and back: the same file not written again (tried once per
    file)"""
    H.owner_gate("hands", "a bladeRF 2.0 on its DC jack plugged into the X6200's HOST and out again")
    _owner_file("bladerf_fw", "the bladeRF's USB firmware written from the radio")
    wc = _m("orch_cov_w_catsdr")
    n, r = H.B, o.r[H.B]
    res = {}
    try:
        imgs = [x for x in _ssh(r, "ls /mnt/bladerf 2>/dev/null; true").split() if re.match(r"bladeRF_fw_v[\d.]+\.img$", x)]
        res["files"] = imgs
        if not imgs:
            raise Refused(f"{n}: no bladeRF_fw_v*.img in /mnt/bladerf (the owner's newer firmware)")
        with o.step(f"{n}: the bladeRF plugged in: its firmware written, the board open again") as s:
            n0 = wc._log_mark(r)
            _ask(o, n, "PLUG THE BLADERF (ON ITS DC JACK) INTO HOST", lambda: any("bladeRF" in x for x in _usb_names(r)),
                 300, 3)
            done = _until(lambda: "written; the board starts it now" in wc._log_since(r, n0) and
                          "the bladeRF open on" in wc._log_since(r, n0).split("written; the board starts it now")[-1],
                          240, 4)
            log = wc._log_since(r, n0)
            res["first"] = [x for x in log.splitlines() if "firmware" in x or "writing" in x][-4:]
            if not done or not re.search(r"writing", log):
                raise Refused(f"{n}: the firmware's write: {res['first']}")
            s.confirm(str(res["first"]))
        with o.step(f"{n}: pulled out and back: not written again") as s:
            _ask(o, n, "PULL THE BLADERF OUT", lambda: not any("bladeRF" in x for x in _usb_names(r)), 300, 3)
            n1 = wc._log_mark(r)
            _ask(o, n, "PLUG THE BLADERF BACK IN", lambda: any("bladeRF" in x for x in _usb_names(r)), 300, 3)
            _until(lambda: "the bladeRF open on" in wc._log_since(r, n1), 60, 3)
            log = wc._log_since(r, n1)
            res["again"] = [x for x in log.splitlines() if "firmware" in x or "writing" in x][-3:]
            if re.search(r"writing", log) or "the bladeRF open on" not in log:
                raise Refused(f"{n}: plugged in again: {res['again']}")
            _ask(o, n, "PULL THE BLADERF OUT NOW", lambda: not any("bladeRF" in x for x in _usb_names(r)), 300, 3)
            s.confirm("opened, not written again")
        return True, f"the bladeRF's firmware written once from the radio: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_bladerf_power(o):
    """The bladeRF 2.0 on the X6200 (the owner's hands): on its DC jack the daemon's log says 'the bladeRF open on its
    DC jack: <V> V, <A> A' (the source and the draw), page B names BLADERF2; on HOST power alone (its DC jack out):
    it drops off USB as it starts and page B says THE BLADERF DROPPED OFF USB AS IT STARTED; its jack back and out"""
    H.owner_gate("hands", "a bladeRF 2.0 plugged into the X6200's HOST with and without its DC jack")
    wc = _m("orch_cov_w_catsdr")
    n, r = H.B, o.r[H.B]
    res = {}
    try:
        oa.page_both(o, "B")
        with o.step(f"{n}: on its DC jack: its power said, B names BLADERF2") as s:
            n0 = wc._log_mark(r)
            _ask(o, n, "PLUG THE BLADERF ON ITS DC JACK INTO HOST", lambda: any("bladeRF" in x for x in _usb_names(r)),
                 300, 3)
            _until(lambda: "the bladeRF open on" in wc._log_since(r, n0), 60, 2)
            pw = re.search(r"the bladeRF open on (its DC jack|USB power \(VBUS\)|an unknown supply): ([\d.]+) V, "
                           r"([\d.]+) A", wc._log_since(r, n0))
            named, txt = _b_names(o, r, "bladerf dc jack", "BLADERF2")
            res["jack"] = {"power": pw.groups() if pw else None, "named": named}
            if not pw or pw.group(1) != "its DC jack" or not named:
                raise Refused(f"{n}: on its DC jack: {res['jack']} ({txt!r})")
            s.confirm(f"{pw.group(1)}: {pw.group(2)} V, {pw.group(3)} A; BLADERF2")
        with o.step(f"{n}: on HOST power alone: THE BLADERF DROPPED OFF USB AS IT STARTED") as s:
            _ask(o, n, "PULL THE BLADERF OUT, ITS DC JACK OUT, THEN PLUG IT INTO HOST WITHOUT THE JACK",
                 _m("orch_cov_w_btinput")._after(45), 240, 3)
            seen = _until(lambda: _b_names(o, r, "bladerf host power", "DROPPED OFF USB")[0], 60, 5)
            res["host_power"] = {"said": seen, "log": [x for x in wc._sdr_log(r, 60).splitlines()
                                                       if "bladeRF" in x][-3:]}
            _ask(o, n, "PULL THE BLADERF OUT NOW (ITS JACK BACK LATER)",
                 lambda: not any("bladeRF" in x for x in _usb_names(r)), 300, 3)
            if not seen:
                raise Refused(f"{n}: on HOST power alone: {res['host_power']}")
            s.confirm(str(res["host_power"]))
        return True, f"the bladeRF's power said on its jack, its drop said on HOST power: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_hub_brownout(o):
    """The kernel's hub patches on both (the musb host's disconnect fixes, uname -v: the bundles' patched kernel); then,
    on the owner's word, an unpowered hub overloaded on purpose on each radio in turn (the owner plugs more into it
    than HOST can feed: the bladeRF without its jack and the RTLs): the radio does not hang: the remote's state goes on
    (never 3 s silent), the same boot and GUI, the kernel's log of the hub's trouble (over-current, a disconnect, a
    reset) and no oops; the overload taken away: the RTL back"""
    res = {}
    try:
        with o.step("both: the musb host's fixes in the kernel") as s:
            for n, r in _both(o):
                fixed, uname = _musb_fixed(r)
                res[n] = {"musb_fixed": fixed, "uname": uname}
                if not fixed:
                    raise Refused(f"{n}: the kernel has not the musb fixes ({uname})")
            s.confirm(str(res))
        H.owner_gate("hands", "an unpowered hub overloaded on each radio's HOST in turn")
        for n, r in _both(o):
            with o.step(f"{n}: an overloaded unpowered hub: the radio goes on") as s:
                boot0, pid0 = _boot(r), _gui_pid(r)
                d0 = _int(_ssh(r, "dmesg | wc -l").strip(), 0)
                silent = []
                stop = threading.Event()

                def watch():
                    while not stop.is_set():
                        if r.stale(3):
                            silent.append(round(time.time()))
                        time.sleep(1.0)
                th = threading.Thread(target=watch, daemon=True)
                th.start()
                try:
                    _ask(o, n, "OVERLOAD AN UNPOWERED HUB ON HOST (BLADERF WITHOUT JACK + RTLS), 30 S, THEN UNPLUG IT",
                         _m("orch_cov_w_btinput")._after(60), 120, 3)
                finally:
                    stop.set()
                    th.join(5)
                d = _ssh(r, f"dmesg | tail -n +{d0 + 1} | grep -iE 'over-current|overcurrent|disconnect|reset|"
                            f"brown|vbus|oops|BUG:' | tail -8; true")
                _ask(o, n, "PLUG THE RTL-SDR BACK INTO HOST", lambda: r.state.get("sdr") == 1, 300, 3)
                res[n].update(boot_same=_boot(r) == boot0, gui_same=_gui_pid(r) == pid0, silent_s=len(silent),
                              kernel=[x[-90:] for x in d.splitlines()][-4:])
                if not res[n]["boot_same"] or not res[n]["gui_same"] or len(silent) > 2:
                    raise Refused(f"{n}: under the overload: {res[n]}")
                if re.search(r"oops|BUG:", d, re.I) or not d.strip():
                    raise Refused(f"{n}: the kernel's log of the overload: {res[n]['kernel']}")
                s.confirm(str(res[n]))
        return True, f"an overloaded hub hung neither radio: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== DMR on B and G (dmr-presets), dsd-fme's processes (dsdfme-processes) ========

def t_dmr_presets(o):
    """B's DMR presets by its PRESET key (F2 tapped: the next preset) on both, each with its RTL: DMR 70 CM on 441.000
    (B's picture says TUNED 441.000), UHF LMR 460.000, VHF LMR 152.000 (the state's bpre and bhz); G's DMR group
    reached by the MFK (its groups turned till G is on 441.000): G says CALL 441.000; with the RTL its reason is the
    RTL's (it only receives); then on the owner's word a HackRF on the X6200's HOST (it can transmit): G on the DMR
    channel says 'A DMR CHANNEL: RECEIVE ONLY' (the state's gno) and A/B arms nothing (never keyed); HackRF out. B's
    channel and G put back"""
    res = {}
    bhz0 = {n: int(r.state.get("bhz") or 0) for n, r in o.r.items()}

    def presets(n, r):
        if r.state.get("sdr") != 1:
            raise Refused(f"{n}: no SDR on HOST")
        out = {}
        if r.state.get("bscan"):                    # B scanning (left by a test before): a preset would scan away
            out["scan was on"] = r.state.get("bscan")   # from its channel at once (12-05): F1 on B stops it
            if r.state.get("pg") != "B":
                bench.open_page(r, "B")
                r.wait("page B", lambda: r.state.get("pg") == "B", 6)
            r.take_control()
            bench.tap(r, "F1")
            r.wait("B's scan off", lambda: not r.state.get("bscan"), 4)
        if r.state.get("bpre") == "DMR 70 CM":      # already there on another of its channels (446.500, a scan's):
            r.take_control()                        # the key's arrival is the test, so one preset on first (12-05)
            bench.tap(r, "F2")
            time.sleep(0.8)
        for name, hz in (("DMR 70 CM", 441000000), ("UHF LMR", 460000000), ("VHF LMR", 152000000)):
            for _ in range(40):
                if r.state.get("bpre") == name:
                    break
                r.take_control()
                bench.tap(r, "F2")
                time.sleep(0.8)
            else:
                raise Refused(f"{n}: B's PRESET key never reached {name!r} (at {r.state.get('bpre')!r})")
            try:
                r.wait(f"B on {hz}", lambda: int(r.state.get("bhz") or 0) == hz, 4)
            except Refused:                 # what B was on instead (12-05: the X6200 once, not again by hand)
                raise Refused(f"{n}: B at {name} is on {r.state.get('bhz')}, not {hz} (pg {r.state.get('pg')!r}, "
                              f"bscan {r.state.get('bscan')}, bpre {r.state.get('bpre')!r})")
            out[name] = int(r.state.get("bhz") or 0)
            if name == "DMR 70 CM":
                p = oa.shot(o, r, "b dmr 70 cm")
                out["tuned_shown"] = oa.b_tuned_shown(p, "441.000")
                if not out["tuned_shown"]:
                    raise Refused(f"{n}: B on DMR 70 CM does not show 441.000")
        return out

    def g_dmr(n, r, want_gno=None):
        bench.open_page(r, "G")
        r.wait("page G", lambda: r.state.get("pg") == "G", 6)
        r.take_control()
        for _ in range(40):
            if int(r.state.get("ghz") or 0) == 441000000:
                break
            r.send("knob mfk 1")
            time.sleep(0.7)
        else:
            raise Refused(f"{n}: G's groups by the MFK never reached the DMR group's 441.000 (at {r.state.get('ghz')})")
        time.sleep(1.0)
        p = oa.shot(o, r, "g dmr call")
        txt = (oa.ocr(p, upright=True) + oa.ocr(p)).upper()
        # the slashed zeros read 4, @ or 8 ('441 .404.48 FM', 12-05): the figure by look-alikes (ghz is 441.000)
        out = {"gno": r.state.get("gno"), "call": "CALL" in txt and oa.ocr_alike(txt.replace(" ", ""), "441.000")}
        if not out["call"]:
            raise Refused(f"{n}: G does not show CALL 441.000")
        if want_gno and out["gno"] != want_gno:
            raise Refused(f"{n}: G's DMR channel's reason {out['gno']!r}, not {want_gno!r}: A/B not tapped")
        if not want_gno and not str(out["gno"] or "").endswith("ONLY RECEIVES"):
            raise Refused(f"{n}: G's DMR channel with the RTL: its reason {out['gno']!r}")
        bench.tap(r, "AB")
        time.sleep(1.5)
        out["armed"] = (r.state.get("garm"), r.tx)
        if r.state.get("garm") or r.tx:
            bench.tap(r, "AB")
            raise Refused(f"{n}: A/B on G's DMR channel armed something {out['armed']}")
        r.send("set gsdr 0")
        return out

    try:
        with o.step("B's PRESET key on both: DMR 70 CM, UHF LMR, VHF LMR") as s:
            oa.page_both(o, "B")
            try:
                res["b"] = oa.each(o, presets, wait=120)
            finally:
                for n, r in o.r.items():
                    if bhz0.get(n):
                        r.send(f"set bch {bhz0[n]}")
            s.confirm(str(res["b"]))
        with o.step("G's DMR group by the MFK on both: CALL 441.000, the RTL's receive only") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "dmr presets: each radio's G on its SDR's DMR channel"):
                try:
                    res["g"] = oa.each(o, g_dmr, wait=90)
                finally:
                    for r in o.r.values():
                        if r.state.get("pg") == "G" and int(r.state.get("ghz") or 0):
                            r.send("set gsdr 0")
                    oa.home_both(o)
            s.confirm(str(res["g"]))
        try:
            H.owner_gate("hands", "a HackRF One plugged into the X6200's HOST (its RTL out) and out again")
        except Refused as g:                # the receive part judged; the HackRF part waits for the owner (its gate
            return True, (f"B's DMR presets and G's DMR group on the RTLs (receive only): {res}; the HackRF part "
                          f"not run: {g}"), res     # had turned the whole test into a FAIL, 12-05)
        n, r = H.B, o.r[H.B]
        with o.step("x6200 with a HackRF: G on the DMR channel 'A DMR CHANNEL: RECEIVE ONLY', A/B arms nothing") as s:
            _ask(o, n, "PULL THE RTL OUT, PLUG THE HACKRF ONE INTO HOST", lambda: "HackRF One" in _usb_names(r) and
                 r.state.get("sdr") == 1, 300, 3)
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "dmr presets: the X6200's G on the HackRF's DMR channel"):
                try:
                    res["hackrf"] = g_dmr(n, r, want_gno="A DMR CHANNEL: RECEIVE ONLY")
                finally:
                    if int(r.state.get("ghz") or 0):
                        r.send("set gsdr 0")
                    oa.home_both(o)
            _ask(o, n, "PULL THE HACKRF OUT, PLUG THE RTL BACK", lambda: "HackRF One" not in _usb_names(r) and
                 r.state.get("sdr") == 1, 300, 3)
            s.confirm(str(res["hackrf"]))
        return True, f"B's DMR presets, G's DMR group, never FM on a DMR channel: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_dsdfme(o):
    """dsd-fme while B listens in NFM, on both (an RTL each): B on 146.520 (set bch): three dsd-fme within 15 s (the
    daemon's log naming -fa, -fi and -fn: one for the DMR family, one for each NXDN rate); a minute on that channel's
    FM noise: no channel marked digital (no 'dsd-fme <protocol> at' line: lone syncs do not count); a YSF call and a
    D-STAR call (orch's test calls) replayed into a test SDR daemon beside B's: each said as a call (marked digital by
    three syncs in 1.2 s or the call decoded); B on 100.1 WFM: none a minute later, each 'ended (no narrow FM for a
    minute)'. B's channel put back"""
    wc = _m("orch_cov_w_catsdr")
    res = {}
    bhz0 = {n: int(r.state.get("bhz") or 0) for n, r in o.r.items()}
    try:
        oa.page_both(o, "B")

        def nfm(n, r):
            if r.state.get("sdr") != 1:
                raise Refused(f"{n}: no SDR on HOST")
            n0 = wc._log_mark(r)
            r.take_control()
            r.send("set bch 146520000")
            r.wait("B on 146.520", lambda: int(r.state.get("bhz") or 0) == 146520000, 6)
            k = 0
            end = time.time() + 15
            while time.time() < end:
                k = wc._dsd_count(r)
                if k >= 3:
                    break
                time.sleep(1.0)
            time.sleep(60)
            log = wc._log_since(r, n0)
            kinds = sorted(set(re.findall(r"dsd-fme \d+ (-f[ain])", log)))
            marked = [x for x in log.splitlines() if re.search(r"rtlspec: dsd-fme (?!no digital voice now)\S.* at "
                                                               r"[\d.]+ MHz", x)]
            if k != 3 or kinds != ["-fa", "-fi", "-fn"]:
                raise Refused(f"{n}: B in NFM: {k} dsd-fme processes, the log named {kinds}")
            if marked:
                raise Refused(f"{n}: FM noise marked digital: {marked[-2:]}")
            return {"processes": k, "kinds": kinds, "marked_on_noise": 0}

        def wfm(n, r):
            n0 = wc._log_mark(r)
            r.send("set bch 100100000")
            r.wait("B on 100.1", lambda: int(r.state.get("bhz") or 0) == 100100000, 6)
            end, k = time.time() + 80, 3
            while time.time() < end:
                k = wc._dsd_count(r)
                if k == 0:
                    break
                time.sleep(3.0)
            ended = len(re.findall(r"dsd-fme -f[ain] ended \(no narrow FM for a minute\)", wc._log_since(r, n0)))
            if k or ended < 3:
                raise Refused(f"{n}: on WFM {k} dsd-fme still running after 80 s, {ended} ended in the log")
            return {"left": k, "ended_said": ended}
        with o.step("B on 146.520 NFM: three dsd-fme on both, no digital mark on noise") as s:
            res["nfm"] = oa.each(o, nfm, wait=120)
            s.confirm(str(res["nfm"]))
        with o.step("a YSF and a D-STAR call replayed into a test daemon beside B's: each said") as s:
            work = os.path.join(o.st.run_dir or H.DV, "dv")
            os.makedirs(work, exist_ok=True)
            calls = H._DV_CALLS.get(work) or H.dv_calls(o, work)
            H._DV_CALLS[work] = calls
            got = {}
            for n, r in _both(o):
                for m in ("ysf", "dstar"):
                    said, _, _ = H.dv_replay(o, n, calls[m], os.path.join(work, f"sy3_{n}_{m}.wav"))
                    got[f"{n} {m}"] = said[:2]
                    if not said:
                        raise Refused(f"{n}: the {m.upper()} call replayed: not said (not marked digital)")
            res["calls"] = got
            s.confirm(str(got))
        with o.step("B on 100.1 WFM: none a minute later on both") as s:
            res["wfm"] = oa.each(o, wfm, wait=100)
            s.confirm(str(res["wfm"]))
        return True, f"dsd-fme: three on narrow FM, a call marked digital, none a minute after WFM: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for n, r in o.r.items():
            if bhz0.get(n) and r.state.get("pg") == "B":
                r.send(f"set bch {bhz0[n]}")
        oa.home_both(o)


# ======== The main screen: the WR12 tag, the DX icon, a screen recording in the dark ========

THEMES_WR12_UNDER = ("Black Metal", "Total Black")
THEME_AMBER = "Amber Trey"


def t_wr12_tag(o):
    """The X6200 with its WR12 (the owner plugs it into HOST): WR12 on HOST on (cfg wr12 1): 'WR12' in the
    frequency strip of the classic screen; in Black Metal and Total Black (cfg theme_name, applied live) under the
    other VFO (read in the strips' area); not anywhere in Amber Trey (its display covers the strip); the switch off:
    gone; on again and the WR12 pulled out by the owner: gone. The theme and the switch put back as found"""
    H.owner_gate("hands", "the WR12 plugged into the X6200's HOST, then pulled out")
    ws = _m("orch_cov_w_screens")
    n, r = H.B, o.r[H.B]
    res = {}
    theme0 = oa.cfg(r, "theme_name")
    try:
        _ask(o, n, "PLUG THE WR12 INTO THE X6200'S HOST PORT", lambda: ws.WR12_USB in _ssh(r, "lsusb; true"), 300, 3)
        with oa.cfg_kept(r, {"wr12": 1}):
            with o.step(f"{n}: WR12 on: the tag in the strip ({theme0}), under the other VFO in Black Metal and Total "
                        f"Black, none in Amber Trey") as s:
                _classic(r)
                time.sleep(4.0)
                res[theme0] = "WR12" in oa.ocr(oa.shot(o, r, "wr12 tag"), box=STRIP_BOX, psm=11).upper().replace(" ", "")
                for th in THEMES_WR12_UNDER + (THEME_AMBER,):
                    bench.cfg_set(r, "theme_name", th)
                    time.sleep(3.0)
                    p = oa.shot(o, r, f"wr12 tag {th}")
                    box = None if th == THEME_AMBER else UPPER_BOX
                    res[th] = "WR12" in oa.ocr(p, box=box, psm=11).upper().replace(" ", "")
                bench.cfg_set(r, "theme_name", theme0)
                time.sleep(3.0)
                if not res[theme0] or not all(res[t] for t in THEMES_WR12_UNDER) or res[THEME_AMBER]:
                    raise Refused(f"{n}: the WR12 tag by theme: {res}")
                s.confirm(str(res))
            with o.step(f"{n}: the switch off: the tag gone") as s:
                bench.cfg_set(r, "wr12", 0)
                time.sleep(3.0)
                res["off"] = "WR12" in oa.ocr(oa.shot(o, r, "wr12 off"), box=STRIP_BOX, psm=11).upper().replace(" ", "")
                if res["off"]:
                    raise Refused(f"{n}: the tag still there with WR12 on HOST off")
                s.confirm("gone")
            with o.step(f"{n}: on again, the WR12 pulled out: the tag gone") as s:
                bench.cfg_set(r, "wr12", 1)
                time.sleep(4.0)
                _ask(o, n, "PULL THE WR12 OUT OF HOST NOW (DIAL UNDER 54 MHZ)",
                     lambda: ws.WR12_USB not in _ssh(r, "lsusb; true"), 300, 3)
                time.sleep(5.0)
                res["pulled"] = "WR12" in oa.ocr(oa.shot(o, r, "wr12 pulled"), box=STRIP_BOX, psm=11).upper().replace(
                    " ", "")
                if res["pulled"]:
                    raise Refused(f"{n}: the tag still there with the WR12 pulled out")
                s.confirm("gone")
        return True, f"the WR12 tag where each theme puts it, gone off and unplugged: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        try:
            if oa.cfg(r, "theme_name") != theme0:
                bench.cfg_set(r, "theme_name", theme0)
        except Refused:
            pass
        oa.home_both(o)


def t_status_dx(o):
    """On each radio in turn, its DX cluster pointed at a cluster of the bench's own on this computer (the web Cluster
    page's API; cluster.conf kept and put back after; no internet needed): the classic screen's DX icon in the theme's
    colour (connected) and the bench's spots in the remote's 'spots [...]'; the cluster pointed at a port nothing
    listens on: the icon grey (connecting, then retrying); the link off: the icon dark (stopped)"""
    wsy = _m("orch_cov_w_system")
    ws = _m("orch_cov_w_screens")
    res = {}
    fakes = []
    try:
        for n, r in _both(o):
            out = res[n] = {}
            me = _ssh(r, "echo ${SSH_CLIENT%% *}").strip()
            if not re.match(r"^\d+\.\d+\.\d+\.\d+$", me):
                raise Refused(f"{n}: this computer's address as the radio sees it not known")
            plan = wsy._spot_plan(wsy._feed(r))
            fake = wsy._FakeCluster(plan)
            fakes.append(fake)
            dead = socket.socket()
            dead.bind(("0.0.0.0", 0))
            dead_port = dead.getsockname()[1]
            dead.close()                                    # nothing listens there now: refused
            with oa.file_kept(r, "/mnt/cluster.conf"):
                _classic(r)
                with o.step(f"{n}: on the bench's cluster: the DX icon in colour, the spots") as s:
                    # room for the bench's two: the list takes 16 (CLUSTER_MAX_SERVERS) and the defaults are 15 now;
                    # the last ones not in use taken out (cluster.conf is put back after)
                    st, conf = oa.http_json(r, "/api/cluster")
                    srv = conf.get("servers", []) if isinstance(conf, dict) else []
                    for i in range(len(srv) - 1, -1, -1):
                        if len(srv) <= 14:
                            break
                        if (srv[i].get("host"), srv[i].get("port")) != (conf.get("host"), conf.get("port")):
                            oa.http_json(r, f"/api/cluster/servers/{i}", "DELETE")
                            del srv[i]
                    added = []
                    for host, port in ((me, fake.port), (me, dead_port)):
                        added.append(oa.http_json(r, "/api/cluster/servers", "POST", {"name": f"bench{port}",
                                                                                      "host": host, "port": port}))
                    st, conf = oa.http_json(r, "/api/cluster")
                    idx = {x.get("port"): i for i, x in enumerate(conf.get("servers", []) if isinstance(conf, dict)
                                                                    else [])}
                    if fake.port not in idx or dead_port not in idx:
                        raise Refused(f"{n}: the bench's servers not added ({[a[0] for a in added]}: "
                                      f"{[str(a[1])[:80] for a in added]})")
                    oa.http_json(r, f"/api/cluster/use/{idx[fake.port]}", "POST", {})
                    oa.http_json(r, "/api/cluster/link", "POST", {"enabled": True, "login": ""})
                    t0 = time.time()
                    st_ = None
                    while time.time() - t0 < 90:
                        _, lv = ws._status_shot(o, r, "dx icon connected")
                        st_ = ws._icon_state(lv["dx"])
                        if st_ == "on" and wsy._spots_seen(r, [plan[0][1]], plan):
                            break
                        time.sleep(5)
                    out["connected"] = {"icon": st_, "login": fake.logins[:1],
                                        "spots": sorted(wsy._spots_seen(r, [x[1] for x in plan], plan))}
                    if st_ != "on" or not out["connected"]["spots"]:
                        raise Refused(f"{n}: on the bench's cluster: {out['connected']}")
                    s.confirm(str(out["connected"]))
                with o.step(f"{n}: a port nothing listens on: the DX icon grey (retrying)") as s:
                    oa.http_json(r, f"/api/cluster/use/{idx[dead_port]}", "POST", {})
                    grey = _until(lambda: ws._icon_state(ws._status_shot(o, r, "dx icon retrying")[1]["dx"]) == "idle",
                                  40, 4)
                    st, link = oa.http_json(r, "/api/cluster/link")
                    out["retrying"] = {"grey": grey, "link": link.get("state") if isinstance(link, dict) else st}
                    if not grey:
                        raise Refused(f"{n}: the cluster unreachable: {out['retrying']}")
                    s.confirm(str(out["retrying"]))
                with o.step(f"{n}: the link off: the DX icon dark") as s:
                    oa.http_json(r, "/api/cluster/link", "POST", {"enabled": False, "login": ""})
                    dark = _until(lambda: ws._icon_state(ws._status_shot(o, r, "dx icon stopped")[1]["dx"]) == "off",
                                  30, 4)
                    out["stopped"] = dark
                    if not dark:
                        raise Refused(f"{n}: the link off: the DX icon not dark")
                    s.confirm("dark")
            fake.close()
        return True, f"the DX icon green connected, grey retrying, dark stopped on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for f in fakes:
            f.close()
        oa.home_both(o)


def t_rec_saver_dark(o):
    """On each radio in turn (the owner's hands for its POWER key: the bench never presses it, a long press switches
    the radio off): Screensaver 1 min, a screen recording started (APP 3:6's Screen rec), no remote client for 3
    minutes: every dump of the screen shows the GUI, no rain; connected again, the owner presses POWER briefly: the
    panel dark (bl_power 1) for 8 s, then POWER again; the recording stopped: two of its frames from the dark seconds
    differ (the GUI drawn into the file all the while). Display settings, the recording and its file put back"""
    H.owner_gate("hands", "someone to press each radio's POWER key briefly (screen off) and again")
    ws = _m("orch_cov_w_screens")
    import suite_cover_a as ca
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            h = r.host
            d0 = ws._saver_ready(h)
            before = ws._rec_files(r)
            mask, pre = ws._mask(h)
            try:
                with o.step(f"{n}: recording with no client for 3 min: no screensaver") as s:
                    ca.disp_set(h, "screen_saver_min", 1)
                    ca.disp_set(h, "screen_saver", 1)
                    t_rec, said = ws._rec_start(o, r)
                    if "Screen rec on" not in said:
                        raise Refused(f"{n}: the recording not started: {said!r}")
                    with ws._alone(o, n, "a recording keeps the screensaver away: no remote client"):
                        kept = []
                        t0 = time.time()
                        while time.time() - t0 < 180:
                            k = ws._rain_kept(h, mask, pre)
                            if k is not None:
                                kept.append(round(k, 2))
                            time.sleep(15.0)
                    out["kept"] = kept
                    if not kept or min(kept) < 0.6:
                        raise Refused(f"{n}: with no client the screen's dumps kept {kept} of the GUI (no rain wanted)")
                    s.confirm(f"the GUI kept {min(kept)}..{max(kept)}")
                with o.step(f"{n}: POWER pressed briefly by the owner: dark, the GUI drawn into the file") as s:
                    with _planned(o, [n], "the owner's POWER press (screen off)"):
                        o.own_local += 1
                        try:
                            _ask(o, n, "PRESS POWER BRIEFLY NOW (SCREEN OFF), NOT LONG",
                                 lambda: ca.light(h)[1] == 1, 120, 0.5)
                            t_d0 = time.time()
                            time.sleep(8.0)
                            _ask(o, n, "PRESS POWER BRIEFLY AGAIN (SCREEN ON)", lambda: ca.light(h)[1] == 0, 120, 0.5)
                        finally:
                            o.own_local -= 1
                    ws._rec_stop(o, r)
                    new = sorted(ws._rec_files(r) - before)
                    if not new:
                        raise Refused(f"{n}: no recording file")
                    a, b = t_d0 - t_rec + 1.5, t_d0 - t_rec + 6.0
                    fr = _ssh(r, f"f={shlex.quote(new[-1])}; for t in {a:.1f} {b:.1f}; do ffmpeg -v error -y -ss $t -i "
                                 f"$f -frames:v 1 /tmp/bench_dark_$t.jpg; done; md5sum /tmp/bench_dark_*.jpg; ls -l "
                                 f"/tmp/bench_dark_*.jpg | awk '{{print $5}}'; rm -f /tmp/bench_dark_*.jpg; true", 120)
                    sums = re.findall(r"^([0-9a-f]{32})\s", fr, re.M)
                    sizes = [int(x) for x in re.findall(r"^(\d+)$", fr, re.M)]
                    out["frames"] = {"md5": [x[:8] for x in sums], "bytes": sizes}
                    if len(sums) < 2 or sums[0] == sums[1] or min(sizes or [0]) < 5000:
                        raise Refused(f"{n}: the frames from the dark seconds: {out['frames']}")
                    s.confirm(str(out["frames"]))
            finally:
                ca.disp_back(h, d0, ("screen_saver", "screen_saver_min", "screen_off_always"))
                ws._rec_off(o, r)
                ws._rec_clean(r, before)
        return True, f"recording: no screensaver, the GUI drawn into the file with the panel dark by POWER: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== Settings > General: Country (settings-general-country), Charger (settings-general-charger) ========

CB_PLAN_NAME = {"DE": "Germany (80 channels)", "GB": "United Kingdom 27/81", "US": "USA, Americas (FCC)"}
COUNTRY_FR = {"DE": "Allemagne"}                # countries_data.inc: the name in French (the screen's language)
CB_HEAD = (0, 95, 800, 175)                      # an app's head line under the frequency strip


def _cb_plan_sh(v):
    """The CB app's plan written while the GUI is stopped (it has no remote setting: params.c, not the configurator's)"""
    return f"sqlite3 /mnt/params.db \"insert into params values('cb_plan',{int(v or 0)})\""


def t_country(o):
    """STATION Country whole, on both: none ('-') by default (the default database has no country); Band plan Auto
    (band_region 0) with the locator blank: Country DE, JP, US each set (cfg country): the configurator socket's pos_get
    says that code and the region follows (1, 3, 2) unless a GPS fix decides it; the CB app's plan follows it while no
    plan is chosen there (cb_plan 0: DE 'Germany (80 channels)', GB 'United Kingdom 27/81', US 'USA, Americas (FCC)' on
    its head; a radio with a plan chosen there first started again with none, as a new one, and its plan put back
    with the language: a plan left chosen by the CB tests made the step a LOOK, 12-07); the screen in French (the
    language set and the GUI started again, one command, each radio): DE named 'Allemagne' (CLDR), then the language
    back. Country, locator, band plan, CB plan and language put back as found"""
    import suite_cover_a as ca
    wb = _m("orch_cov_w_btinput")
    res, look = {}, []
    keep = {n: {"country": oa.cfg(r, "country"), "qth": oa.cfg(r, "qth"), "band_region": oa.cfg(r, "band_region")}
            for n, r in _both(o)}
    lang0 = {n: wb._lang(r) for n, r in _both(o)}
    cleared = set()         # radios started again with no CB plan chosen: theirs put back with the language

    def put_back_sh(n):
        sh = wb._lang_sh(lang0[n])
        if n in cleared:
            sh += "\n" + _cb_plan_sh(res[n]["cb_plan"])
        return sh
    try:
        with o.step("both: the default country none; the locator blank, Band plan Auto") as s:
            for n, r in _both(o):
                d = _param(r, "country", TL_DEFAULT_DB)
                cbp = _param(r, "cb_plan")
                res[n] = {"default": d or "-", "cb_plan": cbp or "0"}
                if d not in ("", "-"):
                    raise Refused(f"{n}: the default database's country {d!r} (none wanted)")
                bench.cfg_set(r, "band_region", 0)
                r.send("cfg qth ")
                oa.wait_cfg(r, "the locator blank", lambda v: not v.strip(), "qth", 6)
            s.confirm(str(res))
        with o.step("both: DE, JP, US: pos_get and the region follow") as s:
            def one(n, r):
                out = {}
                for cc, region in (("DE", 1), ("JP", 3), ("US", 2)):
                    bench.cfg_set(r, "country", cc)
                    end = time.time() + 8
                    while True:
                        time.sleep(1.0)
                        pos = ca.cfg(r.host, {"cmd": "pos_get"})
                        dl = ca.cfg(r.host, {"cmd": "digi_lists"})
                        if dl.get("region") == region or pos.get("src") == "GPS" or time.time() > end:
                            break
                    out[cc] = (pos.get("cc"), dl.get("region"), pos.get("src"))
                    if pos.get("cc") != cc:
                        raise Refused(f"{n}: Country {cc}: pos_get says {pos.get('cc')!r}")
                    if pos.get("src") == "GPS":
                        look.append(f"{n}: a GPS fix decides the region")
                    elif dl.get("region") != region:
                        raise Refused(f"{n}: Country {cc}: the region {dl.get('region')} ({region} wanted)")
                return out
            res["regions"] = H.in_parallel(o, one, wait=120)
            s.confirm(str(res["regions"]))
        with o.step("both: the CB app's plan follows the country (no plan chosen in it)") as s:
            for n, r in _both(o):
                if res[n]["cb_plan"] not in ("", "0"):
                    cleared.add(n)
                    wb._restart_with(o, n, f"the CB app with no plan chosen (cb_plan {res[n]['cb_plan']} -> 0)",
                                     _cb_plan_sh(0))
                    if _param(r, "cb_plan") not in ("", "0"):
                        raise Refused(f"{n}: cb_plan {_param(r, 'cb_plan')!r} after a start with none chosen")
            plans = {}
            for cc, name in CB_PLAN_NAME.items():
                for r in o.r.values():
                    bench.cfg_set(r, "country", cc)
                time.sleep(1.0)
                oa.open_both(o, 205, "CB")
                try:
                    for n, r in _both(o):
                        p = oa.shot(o, r, f"cb plan {cc}")
                        txt = oa.ocr(p, box=CB_HEAD, psm=6, scale=2) + oa.ocr(p, box=CB_HEAD, psm=11)
                        mine = res[n]["cb_plan"] in ("", "0") or n in cleared
                        plans.setdefault(n, {})[cc] = oa.ocr_has(txt, name.split(" (")[0].split(" 27")[0])
                        if mine and not plans[n][cc]:
                            raise Refused(f"{n}: Country {cc}: the CB head reads {' '.join(txt.split())[:100]!r} "
                                          f"({name!r} wanted)")
                finally:
                    oa.close_both(o)
            res["cb"] = plans
            s.confirm(str(plans))
        with o.step("each in French (a GUI restart): DE named Allemagne, the language back") as s:
            for n, r in _both(o):
                bench.cfg_set(r, "country", "DE")
                time.sleep(bench.DB_SETTLE_S)
                wb._restart_with(o, n, "the screen in French for the country's name", wb._lang_sh("fr"))
                try:
                    pos = ca.cfg(r.host, {"cmd": "pos_get"})
                    res[n]["fr"] = pos.get("country")
                finally:
                    wb._restart_with(o, n, "the language put back" + (" and the CB plan" if n in cleared else ""),
                                     put_back_sh(n))
                    cleared.discard(n)
                if res[n]["fr"] != COUNTRY_FR["DE"]:
                    raise Refused(f"{n}: in French Germany is named {res[n]['fr']!r} ({COUNTRY_FR['DE']!r} wanted)")
            s.confirm(str({n: res[n]["fr"] for n in o.r}))
        if look:
            return None, f"Country whole; {'; '.join(look)}: {res}", res
        return True, f"Country: none by default, the region, the CB plan and the names in the language follow it: " \
                     f"{res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for n, r in _both(o):
            try:
                if wb._lang(r) != lang0[n] or n in cleared:
                    wb._restart_with(o, n, "the language and the CB plan put back", put_back_sh(n))
                    cleared.discard(n)
                bench.cfg_set(r, "country", keep[n]["country"] or "")
                bench.cfg_set(r, "band_region", keep[n]["band_region"])
                if keep[n]["qth"]:
                    bench.cfg_set(r, "qth", keep[n]["qth"])
            except CATCH as e:
                o.st.ev(f"{n}: Country, locator or language not put back: {e}", "bad")
        oa.home_both(o)


ACTION_CHARGER = 31             # params.h: Settings > General > Charger On, or Off when it is On (#276)
CHARGE_WAIT_S = 2400
CHARGE_TOP = 90         # from here up the charge's % rise is not judged (the top phase), only the base charging
CHARGE_FLAG_S = 300     # how long the charging flag is watched then


def _charger_walk(o, r, want, cur):
    ws = _m("orch_cov_w_screens")
    ws._settings(o, r, "General")
    ws._walk(o, r, "Charger", most=30)
    ws._choose(r, want - cur, settle=1.2)
    ws._settings_close(r)


def _charger_to(o, r, want, tries=3):
    """Settings' Charger walked to want and params.db seen on it, walked again from where it stopped (12-04: Shadow to
    Off by two detents stopped on On, and the key from 'Off' said 'Charger: Off')"""
    ws = _m("orch_cov_w_screens")
    cur = _int(_param(r, "charger") or "1", 1)
    for _ in range(tries):
        if cur == want:
            return cur
        _charger_walk(o, r, want, cur)
        cur = _int(ws._wait_param(r, "charger", lambda v: str(v) == str(want), 8, str(cur)), cur)
    if cur != want:
        raise Refused(f"{r.name}: Settings' Charger not on {want} in {tries} walks (params.db {cur})")
    return cur


def t_charger(o):
    """Charger whole, on both on their supplies: Settings > General > CONTROLS > Charger walked to Off, On, Shadow:
    params.db's charger follows each; Settings > Info's POWER box says 'charging' with On only (where the battery
    takes a charge); the top bar's supply symbol the bolt with On and the plug otherwise (its picture changing with
    it); the 'Charger on/off' key action (the USER page's F1 given it, cfg user_f1 31): from Off it turns On, from On
    Off ('Charger On'/'Off' said, params.db following); then On: battery_log.csv's charging flag on (most minutes)
    and, under 90 %, its % up in 40 minutes (from 90 % up the top phase moves it by about none: 5 minutes of the flag,
    LOOK). The low-battery power-off's own 'On' is the owner's battery run's (sys-owner-low-battery). Charger
    and the key put back as found"""
    ws = _m("orch_cov_w_screens")
    res = {}
    c0 = {n: _int(_param(r, "charger") or "1", 1) for n, r in _both(o)}

    def walk_states(n, r):
        out = {}
        for want, name in ((0, "Off"), (1, "On"), (2, "Shadow")):
            got = _charger_to(o, r, want)
            time.sleep(3.0)
            ws._settings(o, r, "Info")
            try:
                pw = ws._info_power(o, r, f"charger {name} info")
            finally:
                ws._settings_close(r)
            _classic(r)
            p = oa.shot(o, r, f"charger {name} top bar")
            out[name] = {"param": got, "external": "EXTERNAL" in pw, "charging": "CHARGING" in pw, "pic": p}
            if got != want:
                raise Refused(f"{n}: Charger {name}: params.db charger {got}")
        if out["On"]["external"] and out["On"]["charging"]:
            if out["Off"]["charging"] or out["Shadow"]["charging"]:
                raise Refused(f"{n}: 'charging' said with Charger Off or Shadow: {out}")
            moved = round(ws._diff(out["On"]["pic"], out["Off"]["pic"], (560, 0, 800, 46)) * 240 * 46)
            out["symbol_changed_px"] = moved
            if moved < 40:
                raise Refused(f"{n}: the top bar's supply symbol the same with On (charging) and Off ({moved} px)")
        elif n == H.B and out["On"]["external"]:
            raise Refused(f"{n}: the X6200 on a supply says no 'charging' with Charger On: {out['On']}")
        for v in out.values():
            if isinstance(v, dict):
                v.pop("pic", None)
        return out

    def key_action(n, r):
        out = {}
        with oa.cfg_kept(r, {"user_f1": ACTION_CHARGER}):
            for start in (0, 1):
                _charger_to(o, r, start)
                _classic(r)
                with ws._no_icon_menus(r):
                    ws._group_page(r, "APP", "APP 4:")          # User keys' page (button_bar.cpp), of 6 now
                    ws._press_key_of(r, r"^User")
                    t0 = time.time()
                    ws._press_key_of(r, r"^Charger")
                    said = oa.wait_msg(r, t0, r"Charger", 6)
                got = _int(ws._wait_param(r, "charger", lambda v, s=start: str(v) == str(1 - s), 8, str(start)))
                out[f"from {start}"] = {"said": said, "now": got}
                if got != 1 - start:
                    raise Refused(f"{n}: the Charger key from {start}: params.db {got}, said {said!r}")
                bench.close_apps(r)
        return out

    def charge(n, r):
        """Charger On CHARGE_WAIT_S: the base charging all along (battery_log's charging column, a row a minute: 0.8
        of the rows or more), and the battery's % up from under CHARGE_TOP. From CHARGE_TOP up a Li-ion's top phase
        moves the base's % by about none in 40 min (12-04: the X6100 99 -> 99 %, the X6200 93 -> 92 % with the
        flag on all along): the rise is not judged there, 'full' (LOOK)"""
        _charger_to(o, r, 1)
        first = _ssh(r, "tail -1 /mnt/battery_log.csv").strip().split(",")
        cap0, ext = _int(first[2] if len(first) > 2 else -1), float(first[3] if len(first) > 3 else 0)
        if ext < 3.0:
            raise Refused(f"{n}: not on a supply (battery_log's vext {ext})")
        t0 = time.time()
        time.sleep(CHARGE_WAIT_S if cap0 < CHARGE_TOP else CHARGE_FLAG_S)
        rows = [x.split(",") for x in _ssh(r, f"awk -F, 'NR>1 && $1>={int(t0) + 60}' /mnt/battery_log.csv").split()]
        rows = [x for x in rows if len(x) > 4]
        cap1 = _int(rows[-1][2] if rows else -1)
        frac = round(sum(x[4] == "1" for x in rows) / max(len(rows), 1), 2)
        got = {"cap": (cap0, cap1), "vbat": (first[1] if len(first) > 1 else None, rows[-1][1] if rows else None),
               "charging": frac, "rows": len(rows)}
        if len(rows) < 3 or frac < 0.8:
            raise Refused(f"{n}: Charger On: the base charging in {frac:.0%} of the minutes logged ({got})")
        if cap0 >= CHARGE_TOP:
            return {**got, "full": True}
        if cap1 <= cap0:
            raise Refused(f"{n}: Charger On {CHARGE_WAIT_S // 60} min: the battery {cap0} % -> {cap1} % ({got})")
        return got

    try:
        with o.step("both: Charger Off, On, Shadow: params, Info's 'charging', the supply symbol") as s:
            res["states"] = H.in_parallel(o, walk_states, wait=400)
            s.confirm(str(res["states"]))
        with o.step("both: the 'Charger on/off' key (the USER page's F1): Off to On, On to Off") as s:
            res["key"] = H.in_parallel(o, key_action, wait=300)
            s.confirm(str(res["key"]))
        with o.step(f"both: Charger On: the base charging, and under {CHARGE_TOP} % the battery's % up in "
                    f"{CHARGE_WAIT_S // 60} minutes") as s:
            res["charge"] = H.in_parallel(o, charge, wait=CHARGE_WAIT_S + 300)
            s.confirm(str(res["charge"]))
        full = [n for n, v in res["charge"].items() if v.get("full")]
        if full:
            return None, (f"Charger whole; {full} at {CHARGE_TOP} % or more, charging all along, the rise not "
                          f"judged: {res}"), res
        return True, f"Charger Off, On, Shadow, its key and the charge on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for n, r in _both(o):
            try:
                cur = _int(_param(r, "charger") or "1", 1)
                if cur != c0[n]:
                    _charger_walk(o, r, c0[n], cur)
            except CATCH as e:
                o.st.ev(f"{n}: Charger not put back: {e}", "bad")
        oa.home_both(o)


# ======== Settings > Audio: Play / Rec gain, Boot sound, VOX ========

def _mixer_db(r, elem, capture):
    out = _ssh(r, f"amixer sget {shlex.quote(elem)} 2>/dev/null; true")
    vals = re.findall(r"\[(-?[\d.]+)dB\]", out)
    return float(vals[0]) if vals else None


def t_play_rec_gain(o):
    """Play and Rec gain whole, on both at once (14.200 USB, the receiver's noise): a Recorder take; Settings > Audio's
    Rec gain +6 (the MFK on the row's right slider): params.db rec_gain_db_f follows, the codec's capture level (ALSA
    'ADC') moved by it, a second take's level changed by that much within 2 dB; Play gain +3 (the left slider):
    play_gain_db_f follows and the codec's playback level ('AIF1 DA0', what the radio's own playback goes through)
    moves by it. Both sliders put back, the levels as found"""
    ws = _m("orch_cov_w_screens")
    res = {}

    def one(n, r):
        out = res.setdefault(n, {})
        p0 = float(ws._param(r, "play_gain_db_f", "0") or 0)
        g0 = float(ws._param(r, "rec_gain_db_f", "0") or 0)
        m0 = (_mixer_db(r, "AIF1 DA0", False), _mixer_db(r, "ADC", True))
        moved = {}
        try:
            a = ws._recorder_take(o, r)
            ws._settings(o, r, "Audio")
            ws._walk(o, r, "Play", most=8, nth=2)
            ws._slide(r, ws.REC_GAIN_DB)
            moved["rec"] = ws.REC_GAIN_DB
            g1 = float(ws._wait_param(r, "rec_gain_db_f", lambda v: v is not None and abs(float(v) - g0) > 0.05, 8,
                                      str(g0)) or 0)
            ws._walk(o, r, "Play", most=3, step=-1, nth=2)
            ws._slide(r, 3)
            moved["play"] = 3
            p1 = float(ws._wait_param(r, "play_gain_db_f", lambda v: v is not None and abs(float(v) - p0) > 0.05, 8,
                                      str(p0)) or 0)
            ws._settings_close(r)
            m1 = (_mixer_db(r, "AIF1 DA0", False), _mixer_db(r, "ADC", True))
            b = ws._recorder_take(o, r)
            ratio = 20 * math.log10(max(b, 1e-6) / max(a, 1e-6))
            out.update(rec=(g0, g1), play=(p0, p1), mixer=(m0, m1), rms_db=round(ratio, 1))
            if None in m0 + m1:
                raise Refused(f"{n}: the codec's levels not read (amixer): {m0} {m1}")
            if abs((m1[1] - m0[1]) - (g1 - g0)) > 1.0:
                raise Refused(f"{n}: Rec gain {g0} -> {g1}: the codec's ADC {m0[1]} -> {m1[1]} dB")
            if abs(p1 - p0) < 0.5 or abs((m1[0] - m0[0]) - (p1 - p0)) > 1.0:
                raise Refused(f"{n}: Play gain {p0} -> {p1}: the codec's AIF1 DA0 {m0[0]} -> {m1[0]} dB")
            if abs(ratio - (g1 - g0)) > 2.0:
                raise Refused(f"{n}: Rec gain {g0} -> {g1} dB: the recording's level changed {ratio:.1f} dB")
            return out
        finally:
            try:
                if moved:
                    ws._settings(o, r, "Audio")
                    ws._walk(o, r, "Play", most=8, nth=1)
                    if "play" in moved:
                        ws._slide(r, -moved["play"])
                    if "rec" in moved:
                        ws._walk(o, r, "Play", most=3, nth=2)
                        ws._slide(r, -moved["rec"])
            except Refused as e:
                o.st.ev(f"{n}: Play/Rec gain not put back: {e}", "bad")
            ws._settings_close(r)

    try:
        oa.align(o, 14200000, 2)
        H.in_parallel(o, one, wait=360)
        return True, f"Play and Rec gain move the codec's levels, the recording follows: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def _owner_restart(o, n, why):
    """The owner restarts radio n (x6x00-reboot, theirs to do, on the banner): its link silent, then back"""
    r = o.r[n]
    boot0 = _boot(r)
    with _planned(o, [n], why):
        r.send(f"banner OWNER: restart this {n.upper()} (x6x00-reboot) and listen"[:100])
        if not _until(lambda: (lambda b: b and b != boot0)(_boot(r)), 420, 5):
            raise Refused(f"{n}: not restarted within 7 min")
        _until(lambda: bool(_gui_pid(r)), 180, 3)
        time.sleep(8)
        _relink(o, n, "after the owner's restart", secs=300)


def t_boot_sound(o):
    """Boot sound whole, each radio in turn with the owner listening: Off by default (the default database has no
    boot_sound); CQ CQ (cfg boot_sound 1, the speaker on) with the volume under 28 (the bench's 0): the owner restarts
    the radio and hears CQ CQ in CW with the boot logo, quiet but clear (played at 28); then with Speaker always off
    (speaker_off 1): restarted again, nothing heard. Boot sound and the speaker put back"""
    H.owner_gate("hands", "the owner restarts each radio twice and listens for the boot sound")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d = _param(r, "boot_sound", TL_DEFAULT_DB)
            out["default"] = d or "0"
            if d not in ("", "0"):
                raise Refused(f"{n}: the default database's boot_sound {d!r} (Off wanted)")
            with oa.cfg_kept(r, {"boot_sound": 1, "speaker_off": 0}):
                with o.step(f"{n}: CQ CQ, the volume under 28: heard at the restart") as s:
                    out["vol"] = r.state.get("vol")
                    time.sleep(bench.DB_SETTLE_S)
                    if _param(r, "boot_sound") != "1":
                        raise Refused(f"{n}: params.db boot_sound not 1")
                    _owner_restart(o, n, "the owner restarts it for its boot sound")
                    out["heard"] = _owner_says(o, n, r, "did CQ CQ in CW play with the boot logo, quiet but clear?")
                    if not out["heard"]:
                        raise Refused(f"{n}: the owner heard no boot sound")
                    s.confirm("heard")
                with o.step(f"{n}: Speaker always off: nothing at the restart") as s:
                    bench.cfg_set(r, "speaker_off", 1)
                    time.sleep(bench.DB_SETTLE_S)
                    _owner_restart(o, n, "the owner restarts it with the speaker always off")
                    out["heard_off"] = _owner_says(o, n, r, "did any boot sound play this time?")
                    if out["heard_off"]:
                        raise Refused(f"{n}: a boot sound with Speaker always off")
                    s.confirm("silent")
        return True, f"the boot sound: off by default, CQ CQ at 28, none with the speaker off: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def _vox(sender, listener):
    def fn(o):
        """VOX whole on the sender (the owner's voice at its microphone) at 0.1 W through the pads: On, Gain 50,
        Anti-VOX 0: a spoken word keys it and it lets go after its Delay (1 s, then 2 s: longer); Gain 0: the same word
        keys nothing in 15 s; the receiver's noise loud on its speaker (VOL 40) with the microphone held at it: keyed
        by it with Anti-VOX 0, nothing in 15 s with Anti-VOX 100. VOX and the volume put back"""
        H.owner_gate("hands", f"someone speaking into the {sender.upper()}'s microphone, holding it at its speaker")
        S = o.r[sender]
        res = {}
        ws = _m("orch_cov_w_screens")

        def keyed_by(text, watch, secs):
            S.send(f"banner OWNER: {text}"[:100])
            t0 = time.time()
            got = _until(lambda: S.tx or bool(watch.why), secs, 0.1)
            if watch.why:
                raise Refused(watch.why)
            return (time.time() - t0) if got else None

        def body(watch):
            for delay in (1000, 2000):
                with oa.cfg_kept(S, {"vox_en": 1, "vox_gain": 50, "vox_ag": 0, "vox_delay": delay}):
                    took = keyed_by(f"say TEST once into the {sender.upper()} microphone now", watch, 120)
                    if took is None:
                        raise Refused(f"VOX at Gain 50 not keyed by the voice ({delay} ms)")
                    on = time.time()
                    S.wait("VOX let go after its Delay", lambda: not S.tx or bool(watch.why), 30)
                    res[delay] = {"keyed_after_s": round(took, 1), "over_s": round(time.time() - on, 1)}
                    time.sleep(2.0)
            with oa.cfg_kept(S, {"vox_en": 1, "vox_gain": 0, "vox_ag": 0, "vox_delay": 500}):
                took = keyed_by(f"say TEST into the {sender.upper()} microphone again (Gain 0)", watch, 15)
                res["gain0"] = took
                if took is not None:
                    S.wait("let go", lambda: not S.tx or bool(watch.why), 10)
                    raise Refused("VOX at Gain 0 keyed by the voice")
            v0 = int(S.state.get("vol") or 0)
            o.own_local += 1
            try:
                bench.ensure(S, {"vol": 40})
                with oa.cfg_kept(S, {"vox_en": 1, "vox_gain": 60, "vox_ag": 0, "vox_delay": 500}):
                    took = keyed_by(f"hold the {sender.upper()} microphone at its speaker, say nothing", watch, 60)
                    res["noise_ag0"] = took
                    if took is None:
                        raise Refused("the speaker's noise at the microphone did not key VOX with Anti-VOX 0")
                    S.wait("let go", lambda: not S.tx or bool(watch.why), 10)
                    bench.cfg_set(S, "vox_ag", 100)
                    time.sleep(2.0)
                    took = keyed_by(f"keep the {sender.upper()} microphone at its speaker (Anti-VOX 100)", watch, 15)
                    res["noise_ag100"] = took
                    if took is not None:
                        S.wait("let go", lambda: not S.tx or bool(watch.why), 10)
                        raise Refused("Anti-VOX 100 let the speaker's noise key VOX")
            finally:
                bench.ensure(S, {"vol": v0})
                o.own_local -= 1
            S.send(ws._keep_banner(o))
        try:
            H.over(o, sender, listener, 14200000, 2, f"sy3-vox {sender}>{listener}", body)
            a, b = res.get(1000), res.get(2000)
            if not a or not b or a["over_s"] < 0.9 or b["over_s"] < 1.9 or b["over_s"] < a["over_s"] + 0.5:
                return False, f"VOX's Delay not followed: {res}", res
            return True, f"VOX: keyed by the voice, its Delay, Gain and Anti-VOX followed: {res}", res
        except CATCH as e:
            return False, _err(e), res
        finally:
            S.send(ws._keep_banner(o))
            oa.home_both(o)
    return fn


# ======== Settings > Bluetooth: the pairing window, CAT, the GPS ========

PAIR_SH = ("( echo 'agent NoInputNoOutput'; echo 'default-agent'; echo 'scan on'; sleep 12; echo 'pair {a}'; sleep 15; "
           "echo 'scan off'; echo quit ) | bluetoothctl 2>&1 | grep -iE 'pair|fail|error|not available' | tail -4; true")


def t_bt_pairing_window(o):
    """The pairing window whole, each radio in turn as the target and the other as a would-be device (the Bluetooth
    gate: pairings made and removed on both): as found hidden and not paired with each other; a pairing asked from the
    other radio: refused (not paired); Settings > Bluetooth's Pairing (3 min) pressed by the MFK (focus?): BlueZ
    discoverable and pairable, the page counting down ('Pairing 2:5x', 'visible and pairable'); the other radio's
    pairing taken inside it (Just Works), then removed on both; after its 3 minutes, by itself: BlueZ hidden and not
    pairable, the window file gone, the page 'Pairing (3 min)' and 'hidden'; a pairing asked again: refused. The
    pairings' copy kept and put back, BlueZ's own timeout as found"""
    H.owner_gate("bt", "the radios' Bluetooth used for a pairing between them, removed after")
    wb = _m("orch_cov_w_btinput")
    wc = _m("orch_cov_w_catsdr")
    res = {}
    try:
        for tgt, T in _both(o):
            host = _other(tgt)
            Hr = o.r[host]
            out = res[tgt] = {}
            why = wb._window_ready(T)
            if why:
                raise Refused(f"{tgt}: {why}")
            a_t, a_h = wc._bt_addr(T), wc._bt_addr(Hr)
            if wc._bt_paired(Hr, a_t):
                raise Refused(f"{tgt}: the {host} is paired with it as found (the owner's): left alone")
            dto = wb._bt_show(T).get("DiscoverableTimeout")
            with _kept(T, "/mnt/backups/bluetooth.tgz"), _kept(Hr, "/mnt/backups/bluetooth.tgz"):
                try:
                    with o.step(f"{tgt}: hidden: the {host}'s pairing refused") as s:
                        said = _ssh(Hr, PAIR_SH.format(a=a_t), 60)
                        out["before"] = {"paired": wc._bt_paired(Hr, a_t), "said": said.strip().splitlines()[-2:]}
                        if out["before"]["paired"]:
                            raise Refused(f"{tgt}: paired outside its window: {out['before']}")
                        s.confirm(str(out["before"]))
                    with o.step(f"{tgt}: Pairing pressed by the MFK: open, counted down, the {host} pairs") as s:
                        wb._settings(T, "Bluetooth")
                        wb._focus(T)
                        wb._press_on(T, r"^Pairing", SET)
                        t_open = time.time()
                        if not _until(lambda: wb._bt_show(T).get("Pairable") == "yes" and
                                      wb._bt_show(T).get("Discoverable") == "yes", 8, 0.5):
                            raise Refused(f"{tgt}: the Pairing switch pressed: BlueZ {wb._bt_show(T)}")
                        time.sleep(3.5)
                        _, txt = wb._page_text(o, T, "pairing window open")
                        out["open"] = {"label": bool(wb.PAIR_LABEL.search(txt)),
                                       "status": "VISIBLE AND PAIRABLE" in " ".join(txt.split())}
                        said = _ssh(Hr, PAIR_SH.format(a=a_t), 60)
                        out["open"]["paired"] = wc._bt_paired(Hr, a_t)
                        out["open"]["said"] = said.strip().splitlines()[-2:]
                        if not out["open"]["label"] or not out["open"]["status"] or not out["open"]["paired"]:
                            raise Refused(f"{tgt}: in the window: {out['open']}")
                        s.confirm(str(out["open"]))
                    for rr, a in ((Hr, a_t), (T, a_h)):
                        _ssh_q(rr, f"bluetoothctl remove {a} >/dev/null 2>&1; true", 20)
                    with o.step(f"{tgt}: its 3 minutes over: hidden by itself, the page says so, refused again") as s:
                        left = 186 - (time.time() - t_open)
                        if left > 0:
                            time.sleep(left)
                        kv = wb._bt_show(T)
                        gone = _ssh(T, "[ -f /tmp/btcat-pairing ] && echo open || echo gone").strip()
                        _, txt = wb._page_text(o, T, "pairing window closed")
                        flat = " ".join(txt.split())
                        said = _ssh(Hr, PAIR_SH.format(a=a_t), 60)
                        out["closed"] = {"Discoverable": kv.get("Discoverable"), "Pairable": kv.get("Pairable"),
                                         "file": gone, "label": bool(re.search(r"PAIRING\s*\(\s*3\s*MIN", flat)),
                                         "hidden": "HIDDEN" in flat, "paired_after": wc._bt_paired(Hr, a_t)}
                        if kv.get("Discoverable") != "no" or kv.get("Pairable") != "no" or gone != "gone" or \
                                not out["closed"]["label"] or not out["closed"]["hidden"] or out["closed"]["paired_after"]:
                            raise Refused(f"{tgt}: after the window: {out['closed']}")
                        s.confirm(str(out["closed"]))
                finally:
                    for rr, a in ((Hr, a_t), (T, a_h)):
                        _ssh_q(rr, f"bluetoothctl remove {a} >/dev/null 2>&1; true", 20)
                    wb._window_close(T, dto)
                    wb._settings_close(T)
        return True, f"the pairing window: refused outside, taken inside, closed by itself after 3 minutes: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_bt_cat(o):
    """BLUETOOTH CAT whole, each radio in turn with the other as its client (orch_cov_w_catsdr's pairing: the
    unpaired client refused, paired in the window, removed after): on RFCOMM channel 1 the client asks the frequency
    (CI-V 03: the radio's CAT is CI-V, address A4; the feature's 'FA;' is Kenwood's, not this port's) and the answer is
    the radio's dial; btcat counts it (/tmp/btcat.clients 1); Settings > Bluetooth's BLUETOOTH CAT card reads
    '1 connected' and 'SPP, channel 1'; the classic screen's Keyboard icon in colour; the link closed: 0 clients, the
    icon grey (the bridge ready)"""
    H.owner_gate("bt", "the other radio paired with each over Bluetooth as its CAT client, removed after")
    wb = _m("orch_cov_w_btinput")
    wc = _m("orch_cov_w_catsdr")
    ws = _m("orch_cov_w_screens")
    res = {}
    link = None
    try:
        for tgt, T in _both(o):
            host = _other(tgt)
            out = res[tgt] = {}
            with wc._bt_pairing(o, host, tgt, out) as (a_t, a_h):
                with o.step(f"{tgt}: the {host} on channel 1 asks the frequency; one client") as s:
                    link = wc._BtLink(o.r[host], "civ", a_t, 1)
                    civ = wc._Civ(link)
                    a = civ.ask("03", 2.5)
                    f = wc._from_bcd_le(a[2:]) if a and a.startswith("03") else None
                    clients = _ssh(T, "cat /tmp/btcat.clients 2>/dev/null; true").strip()
                    out.update(freq=f, dial=int(T.state.get("freq") or 0), clients=clients)
                    if f != out["dial"] or clients != "1":
                        raise Refused(f"{tgt}: over Bluetooth CAT: {out}")
                    s.confirm(f"{f} Hz, the dial's; one client")
                with o.step(f"{tgt}: the card '1 connected', 'SPP, channel 1'; the Keyboard icon in colour") as s:
                    wb._settings(T, "Bluetooth")
                    try:
                        _, txt = wb._page_text(o, T, "bt cat card", down=10)
                    finally:
                        wb._settings_close(T)
                    flat = " ".join(txt.split())
                    _, lv = ws._status_shot(o, T, "bt cat icon")
                    out.update(card=bool(re.search(r"\b1\s*CONNECTED", flat)), port="SPP" in flat and "CHANNEL 1" in flat,
                               icon=ws._icon_state(lv["cat"]))
                    if not out["card"] or not out["port"] or out["icon"] != "on":
                        raise Refused(f"{tgt}: {out} ({flat[-140:]!r})")
                    s.confirm(f"card 1 connected, SPP channel 1, icon {out['icon']}")
                with o.step(f"{tgt}: the link closed: 0 clients, the icon grey") as s:
                    link.close()
                    link = None
                    time.sleep(2.0)
                    out["after"] = _ssh(T, "cat /tmp/btcat.clients 2>/dev/null; true").strip()
                    _, lv = ws._status_shot(o, T, "bt cat icon after")
                    out["icon_after"] = ws._icon_state(lv["cat"])
                    if out["after"] != "0" or out["icon_after"] != "idle":
                        raise Refused(f"{tgt}: after the client left: clients {out['after']!r}, icon {out['icon_after']}")
                    s.confirm("0, grey")
        return True, f"Bluetooth CAT's clients and port on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        if link is not None:
            link.close()
        oa.home_both(o)


def t_bt_gps_setting(o):
    """GPS for gpsd on a paired Bluetooth device, on each radio with one chosen (the GPS gate: the GLO 2 on, fixed):
    /api/btgps names it among the paired devices; btgps-ctl connected; gpsd's TPV from its pty with a 3D fix; the
    classic screen's GPS arrow in colour; Band plan Auto (band_region 0) takes the GPS: pos_get's source 'GPS' and the
    region its; Settings > Bluetooth lists the device tagged GPS. Band plan put back"""
    H.owner_gate("gps", "the GLO 2 on, with a fix")
    import suite_cover_a as ca
    wb = _m("orch_cov_w_btinput")
    ws = _m("orch_cov_w_screens")
    res = {}
    try:
        chosen = {n: d for n, r in _both(o) for d in [wb._btgps(r)] if d.get("BTGPS_MAC")}
        if not chosen:
            return False, "no Bluetooth GPS chosen on either radio (btgps-ctl status)", res
        for n, d in chosen.items():
            r, out = o.r[n], res.setdefault(n, {})
            with o.step(f"{n}: the GPS chosen and connected, gpsd's 3D fix, the arrow, Band plan Auto's source") as s:
                st, api = oa.http_json(r, "/api/btgps")
                out["api"] = isinstance(api, dict) and api.get("mac") == d["BTGPS_MAC"] and \
                    any(x.get("mac") == d["BTGPS_MAC"] for x in api.get("paired", []))
                if not _until(lambda: wb._btgps(r).get("STATE") == "connected", 330, 5):
                    raise Refused(f"{n}: btgps-ctl {wb._btgps(r).get('STATE')} after 5.5 min")
                pts = _ssh(r, "readlink /var/run/btgps.tty 2>/dev/null; true").strip()
                modes, rate = [], 0
                end = time.time() + 120
                while time.time() < end:
                    modes, rate = wb._tpv(r, pts)
                    if modes and max(modes) >= 3:
                        break
                    time.sleep(5)
                _, lv = ws._status_shot(o, r, "gps arrow")
                b0 = oa.cfg(r, "band_region")
                try:
                    bench.cfg_set(r, "band_region", 0)
                    time.sleep(3.0)
                    pos = ca.cfg(r.host, {"cmd": "pos_get"})
                finally:
                    bench.cfg_set(r, "band_region", b0)
                wb._settings(r, "Bluetooth")
                try:
                    time.sleep(2.5)
                    _, txt = wb._page_text(o, r, "bt gps tag", down=3)
                finally:
                    wb._settings_close(r)
                out.update(modes=sorted(set(modes)), arrow=ws._icon_state(lv["gps"]), src=pos.get("src"),
                           tag=bool(re.search(r"\bGPS\b", txt)))
                if not out["api"] or not modes or max(modes) < 3 or out["arrow"] != "on" or out["src"] != "GPS" or \
                        not out["tag"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(str(out))
        return True, f"the Bluetooth GPS for gpsd: the fix, the arrow, the band plan's source: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== Settings > Keys > PADDLE (settings-keys-paddle) ========

def t_paddle(o):
    """The PADDLE card whole, each radio in turn with the owner's USB paddle (in USB: nothing keys): plugged in, the
    log says 'Paddle on ...' and Connected names it; each kind's row (Keys, Mouse buttons, MIDI notes, Serial lines)
    shows its dit and dah; Learn dit and dah (the MFK on it by focus?) and a dit then a dah keyed: learned (the codes
    changed or the card's word); Swap dit and dah on (cfg paddle_swap 1): the rows' dit and dah change places, off
    again; the Serial port switch (paddle_serial 1) with the owner's serial paddle on ttyUSB/ttyACM (the AMBE stick
    unplugged first: its port is one too): Connected names the tty, off again. The paddle settings put back"""
    H.owner_gate("hands", "a USB paddle and a serial paddle plugged into each radio in turn as the banner asks")
    wb = _m("orch_cov_w_btinput")
    res = {}
    keep = ("paddle_kbd", "paddle_btn", "paddle_midi", "paddle_ser", "paddle_swap", "paddle_serial")
    try:
        with wb._own(o):
            for n, r in _both(o):
                out = res[n] = {}
                was = {k: oa.cfg(r, k) for k in keep}
                try:
                    bench.ensure(r, {"mode": 2})
                    with o.step(f"{n}: the paddle plugged in: the log, Connected, each kind's dit and dah") as s:
                        k0 = len(wb._log_lines(r, "Paddle on "))
                        _ask(o, n, "plug the USB paddle into this radio (USB mode: nothing keys)",
                             lambda: len(wb._log_lines(r, "Paddle on ")) > k0, 240, 1.5)
                        wb._settings(r, "Keys")
                        _, txt = wb._page_text(o, r, "keys paddle", down=8)
                        flat = " ".join(txt.split())
                        rows = re.findall(r"DIT\s+([^,]{1,24}),\s*DAH\s+(\S[^D]{0,22})", flat)
                        out.update(log=wb._log_lines(r, "Paddle on ")[-1][-80:],
                                   connected=bool(re.search(r"CONNECTED\s+(?!NOTHING)\S", flat)), rows=len(rows))
                        if not out["connected"] or len(rows) < 4:
                            raise Refused(f"{n}: the PADDLE card: Connected {out['connected']}, {len(rows)} rows of dit/dah "
                                          f"({flat[:160]!r})")
                        s.confirm(str(out))
                    with o.step(f"{n}: Learn dit and dah: a dit, then a dah keyed: learned") as s:
                        p0 = tuple(oa.cfg(r, k) for k in ("paddle_kbd", "paddle_btn", "paddle_midi"))
                        t0 = time.time()
                        wb._press_on(r, r"^Learn", SET)
                        _ask(o, n, "key ONE dit, then ONE dah on the paddle",
                             lambda: tuple(oa.cfg(r, k) for k in ("paddle_kbd", "paddle_btn", "paddle_midi")) != p0 or
                             any(re.search(r"\bdah\b", t, re.I) for t in oa.msgs_since(r, t0)), 120, 1.0)
                        out["learned"] = True
                        s.confirm("learned")
                    with o.step(f"{n}: Swap on: dit and dah change places on the card; off") as s:
                        _, t1 = wb._page_text(o, r, "paddle swap off")
                        bench.cfg_set(r, "paddle_swap", 1 - _int(was["paddle_swap"], 0))
                        time.sleep(2.5)
                        _, t2 = wb._page_text(o, r, "paddle swap on")
                        bench.cfg_set(r, "paddle_swap", was["paddle_swap"])
                        r1 = re.findall(r"DIT\s+([^,]{1,24}),\s*DAH\s+(\S[^D]{0,22})", " ".join(t1.split()))
                        r2 = re.findall(r"DIT\s+([^,]{1,24}),\s*DAH\s+(\S[^D]{0,22})", " ".join(t2.split()))
                        swapped = bool(r1) and bool(r2) and any(oa.squash(a1) == oa.squash(b2[1]) and
                                                                oa.squash(b1) == oa.squash(b2[0])
                                                                for (a1, b1), b2 in zip(r1, r2))
                        out["swap"] = swapped
                        if not swapped:
                            raise Refused(f"{n}: Swap: the rows {r1[:2]} then {r2[:2]}")
                        s.confirm("swapped and back")
                    wb._settings_close(r)
                    with o.step(f"{n}: the Serial port switch with a serial paddle: Connected names its tty") as s:
                        _ask(o, n, "unplug the USB paddle and the AMBE stick, plug the SERIAL paddle (ttyUSB/ttyACM)",
                             lambda: len(_ssh(r, "ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null; true").split()) == 1, 300, 3)
                        tty = _ssh(r, "ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null; true").split()[0]
                        bench.cfg_set(r, "paddle_serial", 1)
                        time.sleep(3.0)
                        wb._settings(r, "Keys")
                        try:
                            _, txt = wb._page_text(o, r, "paddle serial", down=8)
                        finally:
                            wb._settings_close(r)
                        bench.cfg_set(r, "paddle_serial", was["paddle_serial"])
                        out["serial"] = {"tty": tty, "named": os.path.basename(tty).upper() in txt.replace(" ", "")}
                        _ask(o, n, "unplug the serial paddle, plug the AMBE stick back", _m("orch_cov_w_btinput")._after(30),
                             60, 3)
                        if not out["serial"]["named"]:
                            raise Refused(f"{n}: with Serial port on, Connected does not name {tty}")
                        s.confirm(str(out["serial"]))
                finally:
                    wb._settings_close(r)
                    for k, v in was.items():
                        try:
                            if str(oa.cfg(r, k)) != str(v):
                                bench.cfg_set(r, k, v)
                        except Refused:
                            pass
        return True, f"the PADDLE card whole on both: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


# ======== A PC on Bluetooth (bt-pc-speaker-dropped, bt-pc-no-input) ========

PC_TONE = 1000
OUR_TONE = 600


def _bt_pc(sender, listener):
    def fn(o):
        """A PC the owner pairs with the sender (its window opened as the switch does) and plays a steady 1 kHz tone
        to: the radio is its A2DP speaker and drops it: no loopback of the PC's bluez source, nothing reading it, no
        sink to the PC (no input, no RX audio to it); the owner says the PC shows the radio as an output and no
        microphone. Then an over at 0.1 W through the pads with the PC still playing: the sender's TCI sends 600 Hz
        alone, the listener's spectrum has it and nothing at 1 kHz over its quiet (the PC's audio not in TX). The PC
        forgotten after"""
        H.owner_gate("bt", "a PC with Bluetooth for the test")
        H.owner_gate("hands", f"someone to pair the PC with the {sender.upper()} and play a 1 kHz tone to it")
        wb = _m("orch_cov_w_btinput")
        S, L = o.r[sender], o.r[listener]
        res = {}
        pc = {}
        dto = None
        try:
            with wb._own(o):
                known = {d["mac"] for d in wb._bt_devs(S) if d["paired"]}
                why = wb._window_ready(S)
                if why:
                    raise Refused(f"{sender}: no pairing window may be opened: {why}")
                dto = wb._bt_show(S).get("DiscoverableTimeout")
                _ssh(S, "/usr/sbin/btcat-ctl discoverable on >/dev/null 2>&1; true")
                with o.step(f"{sender}: the owner pairs the PC and plays a 1 kHz tone to the radio") as s:
                    def playing():
                        new = [d for d in wb._bt_devs(S) if d["mac"] not in known and d["paired"] and d["connected"]]
                        src = [ln.split()[1] for ln in wb._pa(S, "sources").splitlines()
                               if len(ln.split()) > 1 and ln.split()[1].startswith("bluez_source.")]
                        if new and src:
                            pc.update(mac=new[0]["mac"], source=src[0])
                        return bool(pc)
                    _ask(o, sender, "pair the PC with this radio, play a steady 1 kHz tone to it (speaker)", playing,
                         300, 3.0)
                    s.confirm("the PC's stream there")
                with o.step(f"{sender}: nothing reads the PC's source, no sink to it; the PC shows an output only") as s:
                    mods = [ln for ln in wb._pa(S, "modules").splitlines() if "module-loopback" in ln and
                            f"source={pc['source']}" in ln]
                    idx = next((ln.split()[0] for ln in wb._pa(S, "sources").splitlines() if pc["source"] in ln), "")
                    readers = [ln for ln in wb._pa(S, "source-outputs").splitlines()
                               if len(ln.split()) > 1 and ln.split()[1] == idx]
                    sinks = [ln for ln in wb._pa(S, "sinks").splitlines()
                             if pc["mac"].replace(":", "_") in ln.upper().replace(":", "_")]
                    out_only = _owner_says(o, sender, S, "does the PC show this radio as a speaker only, no microphone?")
                    res.update(loopbacks=len(mods), readers=len(readers), sinks_to_pc=len(sinks), output_only=out_only)
                    if mods or readers or sinks or not out_only:
                        raise Refused(f"{sender}: the PC's audio: {res}")
                    s.confirm(str(res))
            quiet = {}

            def body(watch):
                t0 = time.time()
                time.sleep(2.0)
                quiet["pc"] = bench.spectrum_level(L, f + PC_TONE, t0, time.time(), half=40)[0]
                _, a, b = bench.tci_send(S, [[OUR_TONE, 6.0]], amp=0.3, max_s=10.0, watch=watch, listener=L,
                                         label=f"sy3-bt-pc {sender}")
                quiet["ours"] = bench.spectrum_level(L, f + OUR_TONE, a + 1.0, b - 0.5, half=40)[0]
                quiet["pc_during"] = bench.spectrum_level(L, f + PC_TONE, a + 1.0, b - 0.5, half=40)[0]
            f = 14200000
            H.over(o, sender, listener, f, 3, f"sy3-bt-pc {sender}>{listener}", body)
            res["spectrum"] = {k: (round(v, 1) if v is not None else None) for k, v in quiet.items()}
            if None in quiet.values():
                return False, f"the listener's spectrum not read: {res}", res
            if quiet["ours"] < quiet["pc"] + 20:
                return False, f"the sender's own 600 Hz not heard over the quiet: {res}", res
            if quiet["pc_during"] > quiet["pc"] + 6:
                return False, f"1 kHz (the PC's tone) in the over: {res}", res
            return True, f"the PC's audio dropped, an output only, never in TX: {res}", res
        except CATCH as e:
            return False, _err(e), res
        finally:
            if pc.get("mac"):
                _ssh_q(S, f"bluetoothctl remove {pc['mac']} >/dev/null 2>&1; true")
            if dto is not None:
                wb._window_close(S, dto)
            oa.home_both(o)
    return fn


# ======== The Bluetooth GPS through btgps-bridge (btgps-gpsd-bridge, btgps-reconnect-backoff) ========

def t_btgps_bridge(o):
    """On each radio with a Bluetooth GPS chosen (the GPS gate): connected, /var/run/btgps.tty a link to a pty that
    gpsd has among its devices; gpspipe's TPV from that pty with a 3D fix at about 10 a second; page I (the DF
    daemon, x6x00-df, reads gpsd): /api/df's 'gp' with gpsd up and a fix; today's bearing log's rows written since
    carry the position (when it wrote any: else said)"""
    H.owner_gate("gps", "the GLO 2 on, with a fix")
    wb = _m("orch_cov_w_btinput")
    res, look = {}, []
    try:
        chosen = {n: d for n, r in _both(o) for d in [wb._btgps(r)] if d.get("BTGPS_MAC")}
        if not chosen:
            return False, "no Bluetooth GPS chosen on either radio (btgps-ctl status)", res
        for n in chosen:
            r, out = o.r[n], res.setdefault(n, {})
            with o.step(f"{n}: the pty, gpsd's devices, its TPV at 10 Hz") as s:
                if not _until(lambda: wb._btgps(r).get("STATE") == "connected", 330, 5):
                    raise Refused(f"{n}: btgps-ctl not connected in 5.5 min")
                pts = _ssh(r, "readlink /var/run/btgps.tty 2>/dev/null; true").strip()
                devs = _ssh(r, "gpspipe -w -n 6 > /tmp/bench_gpsd.json 2>/dev/null & p=$!; sleep 4; kill $p 2>/dev/null; "
                               "grep -o '\"class\":\"DEVICES\".*' /tmp/bench_gpsd.json | head -1; rm -f /tmp/bench_gpsd.json",
                            20)
                modes, rate = [], 0
                end = time.time() + 120
                while time.time() < end:
                    modes, rate = wb._tpv(r, pts)
                    if modes and max(modes) >= 3:
                        break
                    time.sleep(5)
                out.update(pty=pts, in_gpsd=pts in devs, modes=sorted(set(modes)), rate=rate)
                if not re.fullmatch(r"/dev/pts/\d+", pts) or not out["in_gpsd"] or not modes or max(modes) < 3 or \
                        rate < 7:
                    raise Refused(f"{n}: {out}")
                s.confirm(str(out))
            with o.step(f"{n}: page I's DF daemon reads gpsd; the bearing log's position") as s:
                day = time.strftime("%Y%m%d", time.gmtime())
                rows0 = _int(_ssh(r, f"cat /mnt/df_log/*{day}*.csv 2>/dev/null | wc -l").strip(), 0)
                bench.open_page(r, "I")
                gp = None
                end = time.time() + 30
                while time.time() < end:
                    st, j = oa.http_json(r, "/api/df")
                    gp = j.get("gp") if isinstance(j, dict) else None
                    if gp and gp.get("mode", 0) >= 2:
                        break
                    time.sleep(3)
                time.sleep(10)
                new = _ssh(r, f"cat /mnt/df_log/*{day}*.csv 2>/dev/null | tail -n +{rows0 + 1} | tail -3; true").strip()
                out.update(df_gp={k: gp.get(k) for k in ("gpsd", "mode")} if gp else None, log_rows=new.count("\n") +
                           (1 if new else 0))
                if not gp or not gp.get("gpsd") or gp.get("mode", 0) < 2:
                    raise Refused(f"{n}: page I's DF daemon has no fix from gpsd: {gp}")
                if new:
                    if not re.search(r"-?\d{1,3}\.\d{3,}", new):
                        raise Refused(f"{n}: the bearing log's new rows carry no position")
                else:
                    look.append(f"{n}: no bearing written meanwhile (no signal): the log's position not seen")
                s.confirm(str(out))
        if look:
            return None, f"the GPS through its pty to gpsd and page I; {'; '.join(look)}: {res}", res
        return True, f"the Bluetooth GPS through its pty to gpsd, page I and the bearing log: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        oa.home_both(o)


def t_btgps_backoff(o):
    """btgps-ctl's reconnects whole, on the radio with the GLO 2 chosen (the GPS gate and hands): connected; the GLO 2
    switched off by the owner: 'trying', the bridge's failed tries spaced about 15, 25, 45, 85, 165 s (each wait twice
    the last, the tries' own seconds on top) and then held at about 5 minutes (two gaps 280-340 s); a new choice (Off
    and the same GPS chosen again: the radio's /mnt/btcat.conf kept and put back) tries at once and waits 10 s again;
    switched on: connected within the wait it is in (a monitor on the radio writes when each line came)"""
    H.owner_gate("gps", "the GLO 2 for the test")
    H.owner_gate("hands", "someone to switch the GLO 2 off for 20 minutes and on again")
    wb = _m("orch_cov_w_btinput")
    res = {}
    n = r = None
    try:
        n = next((x for x, rr in _both(o) if wb._btgps(rr).get("BTGPS_MAC")), None)
        if not n:
            return False, "no Bluetooth GPS chosen on either radio (btgps-ctl status)", res
        r = o.r[n]
        d = wb._btgps(r)
        mac, ch = d["BTGPS_MAC"], d.get("BTGPS_CH") or "1"
        with _kept(r, "/mnt/btcat.conf"):
            with o.step(f"{n}: connected first") as s:
                if not _until(lambda: wb._btgps(r).get("STATE") == "connected", 330, 5):
                    raise Refused(f"{n}: not connected to the GLO 2 in 5.5 min")
                s.confirm("connected")
            _ssh(r, f"rm -f {wb.MON_FILE}; cat > {wb.MON_SCRIPT} <<'EOF'\n{wb.MON_SH.format(secs=1800).strip()}\nEOF\n"
                    f"nohup sh {wb.MON_SCRIPT} > {wb.MON_FILE} 2>&1 < /dev/null &")
            with wb._own(o):
                with o.step(f"{n}: the GLO 2 off: tries further apart, held at 5 minutes") as s:
                    _ask(o, n, "switch the GLO 2 OFF now (for 20 minutes)", lambda: wb._btgps(r).get("STATE") == "trying",
                         120, 3.0)
                    fails, gaps = [], []
                    end = time.time() + 1500
                    while time.time() < end:
                        time.sleep(15)
                        fails = [u for u, k, t in wb._mon(r) if k == "LOG" and "btgps-bridge:" in t]
                        gaps = [round(b - a, 1) for a, b in zip(fails, fails[1:])]
                        if len([g for g in gaps if 280 <= g <= 340]) >= 2:
                            break
                    res["gaps"] = gaps
                    grow = [g for g in gaps if g < 280]
                    if len(grow) < 4 or not 12 <= grow[0] <= 40 or any(b < 1.5 * a for a, b in zip(grow, grow[1:])):
                        raise Refused(f"{n}: the gaps {gaps} (doubling from about 15 s wanted)")
                    if len([g for g in gaps if 280 <= g <= 340]) < 2 or max(gaps) > 340:
                        raise Refused(f"{n}: the gaps {gaps} (held at about 5 minutes wanted)")
                    s.confirm(f"gaps {gaps}")
                with o.step(f"{n}: a new choice: tried at once, the wait 10 s again") as s:
                    _ssh(r, "/usr/sbin/btgps-ctl off")
                    time.sleep(8)
                    t_set = float(_ssh(r, f"/usr/sbin/btgps-ctl set {mac} {ch} > /dev/null; cut -d' ' -f1 "
                                          f"/proc/uptime").strip())
                    _until(lambda: len([u for u, k, t in wb._mon(r) if k == "LOG" and "btgps-bridge:" in t and
                                        u > t_set]) >= 2, 120, 5)
                    after = [u for u, k, t in wb._mon(r) if k == "LOG" and "btgps-bridge:" in t and u > t_set]
                    res["new_choice"] = {"first_s": round(after[0] - t_set, 1) if after else None,
                                         "gap": round(after[1] - after[0], 1) if len(after) > 1 else None}
                    if not after or after[0] - t_set > 45 or len(after) < 2 or not 10 <= after[1] - after[0] <= 40:
                        raise Refused(f"{n}: after a new choice: {res['new_choice']}")
                    s.confirm(str(res["new_choice"]))
                with o.step(f"{n}: the GLO 2 on: connected within the wait") as s:
                    took = _ask(o, n, "switch the GLO 2 ON now", lambda: wb._btgps(r).get("STATE") == "connected", 120,
                                3.0)
                    res["reconnected_s"] = took
                    s.confirm(f"connected after {took} s")
        return True, f"{n}: the GLO 2's tries spaced {res['gaps']} s, a new choice at once, connected again: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        if r is not None:
            _ssh_q(r, oa.ps_kill(_m('orch_cov_w_btinput').MON_SCRIPT) + "; rm -f "
                      f"{_m('orch_cov_w_btinput').MON_FILE} {_m('orch_cov_w_btinput').MON_SCRIPT}; true")
        oa.home_both(o)


def _waits_judged(ws, gone):
    """btgps-ctl waits' list for a GPS gone `gone` s (each try taken as 5 s): None when right, else what is wrong.
    Right: from 10 s each wait twice the last at most, never shorter; none over 5 minutes before the hour; over
    the hour they grow to 30 minutes, never beyond"""
    if not ws or ws[0] != 10:
        return f"starts at {ws[:1]} (10 s wanted)"
    t = 0
    for a, b in zip(ws, ws[1:]):
        t += a + 5
        if b < a or b > 2 * a:
            return f"{a} s then {b} s (each wait at most twice the last, never shorter)"
        if b > 300 and t < 3600:
            return f"{b} s after {t} s gone (5 minutes at most before the hour)"
        if b > 1800:
            return f"{b} s (30 minutes at most)"
    if gone >= 7200 and ws[-1] != 1800:
        return f"the last wait {ws[-1]} s two hours gone (30 minutes wanted)"
    return None


def t_btgps_long_wait(o):
    """btgps-ctl's waits at a Bluetooth GPS not there (December 2026: each 5-minute try cost the X6200 about 4 s of
    WiFi): on each radio 'btgps-ctl waits' doubles from 10 s to 5 minutes and holds there for the first hour, then
    grows to 30 minutes (two hours gone) and no further. On a radio with a GPS chosen and not there (status says
    NEXT_TRY_S): 'btgps-ctl now' tries it within 10 s ('a try now, as asked', the bridge's failure after it) and
    waits again; F SYSTEM > GPS, opening, does the same, and its LINK line says NOT FOUND, AGAIN IN ... once the
    try is over. A radio whose GPS is connected or none chosen: 'now' does nothing (no /tmp/btgps.now). Read only
    but for the tries: each pages the GPS about 5 s"""
    wb = _m("orch_cov_w_btinput")
    ws = _m("orch_cov_w_sentry")
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: btgps-ctl waits: twice the last to 5 min; gone an hour, to 30 min") as s:
                w2 = [int(x) for x in _ssh(r, "/usr/sbin/btgps-ctl waits 7200").split()]
                w1 = [int(x) for x in _ssh(r, "/usr/sbin/btgps-ctl waits 3000").split()]
                bad = _waits_judged(w2, 7200) or _waits_judged(w1, 3000)
                res[n] = {"waits_2h": w2}
                if bad:
                    raise Refused(f"{n}: btgps-ctl waits: {bad} ({w2})")
                if max(w1) != 300:
                    raise Refused(f"{n}: the waits in the first 50 min {w1} (held at 300 s wanted)")
                s.confirm(f"{w2}")
        for n, r in _both(o):
            d = wb._btgps(r)
            out = res[n]
            out["chosen"] = bool(d.get("BTGPS_MAC"))
            out["state"] = d.get("STATE")
            if "NEXT_TRY_S" not in d:
                with o.step(f"{n}: not waiting ({d.get('STATE')}): 'now' does nothing") as s:
                    left = _ssh(r, "/usr/sbin/btgps-ctl now > /dev/null; ls /tmp/btgps.now 2> /dev/null; true").strip()
                    if left:
                        raise Refused(f"{n}: 'btgps-ctl now' left /tmp/btgps.now while {d.get('STATE')}")
                    s.confirm(f"state {d.get('STATE')}, nothing asked")
                continue
            with o.step(f"{n}: waiting {d['NEXT_TRY_S']} s: 'now' tries within 10 s and waits again") as s:
                nxt = _int(d["NEXT_TRY_S"])
                if not 0 <= nxt <= 1800:
                    raise Refused(f"{n}: NEXT_TRY_S {nxt} (0-1800 wanted)")
                n0 = _int(_ssh(r, "wc -l < /tmp/btgps.log").strip(), 0)
                t0 = time.time()
                _ssh(r, "/usr/sbin/btgps-ctl now")
                tried = _until(lambda: "a try now, as asked" in _ssh(r, f"tail -n +{n0 + 1} /tmp/btgps.log"), 15, 1.0)
                took = round(time.time() - t0, 1)
                if not tried:
                    raise Refused(f"{n}: no 'a try now, as asked' in btgps.log 15 s after 'btgps-ctl now'")
                again = _until(lambda: "NEXT_TRY_S" in wb._btgps(r) or wb._btgps(r).get("STATE") == "connected",
                               60, 2.0)
                d2 = wb._btgps(r)
                out["now"] = {"tried_s": took, "after": d2.get("STATE"), "next_s": d2.get("NEXT_TRY_S")}
                if not again:
                    raise Refused(f"{n}: 60 s after the try, neither waiting nor connected ({d2})")
                s.confirm(str(out["now"]))
            if d2.get("STATE") == "connected":
                continue
            i0 = cb.gstate(r.host).get("s.sys")
            try:
                with o.step(f"{n}: F > GPS opening tries at once; LINK says NOT FOUND, AGAIN IN once it is over") as s:
                    n0 = _int(_ssh(r, "wc -l < /tmp/btgps.log").strip(), 0)
                    cb.sys_open(r, r.host, "GPS")
                    tried = _until(lambda: "a try now, as asked" in _ssh(r, f"tail -n +{n0 + 1} /tmp/btgps.log"), 15,
                                   1.0)
                    if not tried:
                        raise Refused(f"{n}: the GPS panel opened, no try asked in 15 s (btgps.log)")
                    _until(lambda: "NEXT_TRY_S" in wb._btgps(r), 60, 2.0)
                    time.sleep(1.5)
                    _, t = ws._read(o, r, f"{n} gps panel waiting")
                    line = " ".join(t.split())
                    m = re.search(r"NOT\s*F[O0]UND,?\s*AGAIN\s*IN\s*(\d+)\s*(MIN|S)", line)
                    out["panel"] = m.group(0) if m else line[:120]
                    bench.tap(r, "F5")
                    if not m:
                        raise Refused(f"{n}: the GPS panel's LINK line {line[:160]!r} (NOT FOUND, AGAIN IN wanted)")
                    s.confirm(out["panel"])
            finally:
                cb.sys_back(r, r.host, i0)
        return True, f"btgps-ctl's waits grow to 30 min after an hour; a try at once when asked: {res}", res
    except CATCH as e:
        return False, _err(e), res
    finally:
        for r in o.r.values():
            _ssh_q(r, "rm -f /tmp/btgps.now; true")
        oa.home_both(o)


# ======== What each test covers, its rows ========

COVERS = {
    "sy3-quick-qso-fields": (["log-quick-qso-fields"], []),
    "sy3-update-pending": (["system-update-pending-confirm"], []),
    "sy3-base-patch": (["system-x6100-base-patch"], []),
    "sy3-battery-settle": (["system-battery-startup-settle"], []),
    "sy3-battery-model": (["system-battery-time-model"], []),
    "sy3-text-log x6100>x6200": (["settings-general-text-log"], []),
    "sy3-text-log x6200>x6100": (["settings-general-text-log"], []),
    "sy3-backup-tgz": (["network-wifi-backup", "ssh-keys-backup"], []),
    "sy3-wifi-awake": (["network-wifi-link-stays-awake"], []),
    "sy3-wifi-channel": (["network-x6200-wifi-channel-avoid"], []),
    "sy3-bt-a2dp": (["bt-a2dp-only"], []),
    "sy3-wifi-20mhz": (["bt-wifi-20mhz"], []),
    "sy3-bt-pairings": (["bt-pairings-backup", "btaudio-ctl-status"], []),
    "sy3-btcat-ctl": (["btcat-ctl"], []),
    "sy3-btgps-off": (["btgps-off-no-tries"], []),
    "sy3-sessions-bak": (["sessions-file-bak"], []),
    "sy3-mdns": (["mdns-name"], []),
    "sy3-ssh-import": (["ssh-legacy-import"], []),
    "sy3-tci-no-replay": (["audio-no-2s-replay"], []),
    "sy3-gui-watch": (["system-gui-watch"], []),
    "sy3-update-same-latest": (["system-update-same-latest"], []),
    "sy3-rtc-drift": (["rtc-drift-correction"], []),
    "sy3-gpu-layer": (["gpu-gui-layer"], []),
    # not on the bench: a rad1o, a Jawbreaker, the bladeRF x40/x115 and the other 2.0 micro boards, an R828D tuner
    "sy3-sdr-devices": ([], ["sdr-device-support"]),
    "sy3-stuck-rtl": (["sdr-stuck-rtl-recovery"], []),
    "sy3-bladerf-fw": (["sdr-bladerf-fw-update"], []),
    "sy3-bladerf-power": (["sdr-bladerf-power"], []),
    "sy3-hub-brownout": (["sdr-hub-brownout-kernel"], []),
    "sy3-dmr-presets": (["dmr-presets"], []),
    "sy3-dsdfme": (["dsdfme-processes"], []),
    "sy3-wr12-tag": (["main-screen-wr12-tag"], []),
    "sy3-status-dx": (["main-screen-status-dx-icon"], []),
    "sy3-rec-saver-dark": (["main-screen-screen-rec-saver-dark"], []),
    "sy3-country": (["settings-general-country"], []),
    # not: the low-battery power-off's own 'On' (a battery run down: sys-owner-low-battery's 4 h run checks it)
    "sy3-charger": ([], ["settings-general-charger"]),
    "sy3-play-rec-gain": (["settings-audio-play-rec-gain"], []),
    "sy3-boot-sound": (["settings-audio-boot-sound"], []),
    "sy3-vox x6100>x6200": (["settings-audio-vox"], []),
    "sy3-vox x6200>x6100": (["settings-audio-vox"], []),
    "sy3-bt-pairing-window": (["settings-bluetooth-pairing-window"], []),
    "sy3-bt-cat": (["settings-bluetooth-cat"], []),
    "sy3-bt-gps-setting": (["settings-bluetooth-gps"], []),
    "sy3-paddle": (["settings-keys-paddle"], []),
    "sy3-bt-pc x6100>x6200": (["bt-pc-speaker-dropped", "bt-pc-no-input"], []),
    "sy3-bt-pc x6200>x6100": (["bt-pc-speaker-dropped", "bt-pc-no-input"], []),
    "sy3-btgps-bridge": (["btgps-gpsd-bridge"], []),
    "sy3-btgps-backoff": (["btgps-reconnect-backoff"], []),
    "sy3-btgps-long-wait": (["btgps-long-wait"], []),
}

ROWS = [
    # (name, role, fn, est s, what)
    ("sy3-quick-qso-fields", "both RX", t_qso_fields, 120, "Log QSO's comma fields: NAME, QTH, GRIDSQUARE, COMMENT, "
     "an empty field, the locator's case, the comment's commas, 64 characters; the day's ADIF put back"),
    ("sy3-update-pending", "both, one at a time", t_update_pending, 1200, "a test version pending at once, still at "
     "40-55 s, confirmed by 90 s; taken back by hand, the update state put back (owner)"),
    ("sy3-base-patch", "both RX", t_base_patch, 120, "x6x00-base-patch: gcfix5 made where it belongs with the patch's "
     "SHA-256, a corrupted source refused; the X6200 without its source"),
    ("sy3-battery-settle", "both, one at a time", t_battery_settle, 300, "the GUI started again: the power box empty, "
     "then shown from about 15 s; 'battery: start-up reading' and 'readings count from' in the log"),
    ("sy3-battery-model", "both RX", t_battery_model, 1400, "battery_model.json written again within 21 min, the log's "
     "columns, Info's Time left as the model says"),
    ("sy3-backup-tgz", "both RX", t_backup_tgz, 240, "backup.tgz at a web SSH key change and the power-off's stop, "
     "networks, host keys, root's keys; a new card's restore run aside, a card that ran keeps its own"),
    ("sy3-wifi-awake", "both RX", t_wifi_awake, 900, "power saving off, no timed scans, 10 min of pings every 0.2 s, "
     "the WiFi window's scan"),
    ("sy3-wifi-channel", "both RX", t_wifi_channel, 300, "the X6200's notch, TCI's stream 60 s at 99 %, its channel "
     "rule's five cases run aside; the X6100 untouched"),
    ("sy3-bt-a2dp", "both RX", t_bt_a2dp, 60, "A2DP only: no headset backend, no HFP/HSP, nothing reading a bluez "
     "source"),
    ("sy3-wifi-20mhz", "both RX", t_wifi_20mhz, 40, "the WiFi link at 20 MHz, its rates, the setting that holds it"),
    ("sy3-bt-pairings", "both RX", t_bt_pairings, 180, "the pairings' copy, btaudio-ctl status and save, the restore "
     "of a new image run aside"),
    ("sy3-btcat-ctl", "both, one at a time", t_btcat_ctl, 400, "btcat-ctl status, the window, apply; bt off/on run "
     "aside; S94btcat restart inside a GUI restart"),
    ("sy3-btgps-off", "both RX", t_btgps_off, 480, "GPS for gpsd Off: no tries for 5 minutes; put back"),
    ("sy3-sessions-bak", "both, one at a time", t_sessions_bak, 900, "remote_sessions.conf emptied, then unreadable: "
     "the .bak taken, the token works; put back"),
    ("sy3-mdns", "both RX", t_mdns, 60, "x6100.local / x6200.local resolved, the web page and TCI by name, Avahi on "
     "every interface"),
    ("sy3-ssh-import", "both RX", t_ssh_import, 240, "/mnt/ssh/authorized_keys taken over at the web server's start, "
     "renamed .imported, once"),
    ("sy3-tci-no-replay", "both RX", t_tci_no_replay, 2000, "30 minutes of TCI audio from both: no frame twice, the "
     "samples with the clock"),
    ("sy3-gui-watch", "both, one at a time", t_gui_watch, 1800, "the GUI watch leaves no-gui-watch, a tracer and "
     "S95gui's stop alone; a frozen GUI restarts the radio (owner)"),
    ("sy3-update-same-latest", "both RX", t_update_same_latest, 200, "both updaters offered the same release, each its "
     "own model's bundle (internet)"),
    ("sy3-rtc-drift", "both RX", t_rtc_drift, 90, "x6100-rtc: the learnt rate, the record written again each 15 min, "
     "hwclock less the chip's phase, the next start's dry run, this boot's correction"),
    ("sy3-gpu-layer", "both, one at a time", t_gpu_layer, 400, "the GUI's layer by the GPU where udmabuf is, the "
     "processor's with /mnt/gpu_gui.off; put back"),
    ("sy3-sdr-devices", "both RX", t_sdr_devices, 2400, "the bench's HackRF, bladeRF, GNS 5890 and microADSB on the "
     "X6200's hub, named and hot-swapped (owner)"),
    ("sy3-stuck-rtl", "both RX", t_stuck_rtl, 1200, "the stall bounce once a minute; behind a busy hub left open, "
     "SENDS NOTHING, replugged (owner)"),
    ("sy3-bladerf-fw", "X6200", t_bladerf_fw, 1200, "the bladeRF's newer firmware written from the radio once "
     "(owner_ok_bladerf_fw, owner)"),
    ("sy3-bladerf-power", "X6200", t_bladerf_power, 900, "the bladeRF on its DC jack: its power said; on HOST power: "
     "dropped off said (owner)"),
    ("sy3-hub-brownout", "both RX", t_hub_brownout, 1200, "the kernel's hub patches; an overloaded unpowered hub "
     "hangs neither radio (owner)"),
    ("sy3-dmr-presets", "both RX", t_dmr_presets, 900, "B's PRESET key to the DMR presets, G's DMR group by the MFK, "
     "a HackRF's DMR channel receive only (owner)"),
    ("sy3-dsdfme", "both RX", t_dsdfme, 900, "three dsd-fme on NFM, no mark on noise, a YSF and a D-STAR call "
     "marked, none after WFM"),
    ("sy3-wr12-tag", "X6200", t_wr12_tag, 600, "the WR12 tag by theme (Black Metal, Total Black, Amber Trey), off, "
     "unplugged (owner)"),
    ("sy3-status-dx", "both RX", t_status_dx, 600, "the DX icon green on the bench's cluster, grey retrying, dark "
     "off"),
    ("sy3-rec-saver-dark", "both, one at a time", t_rec_saver_dark, 1200, "recording: no screensaver with no client, "
     "the GUI drawn into the file with POWER's dark panel (owner)"),
    ("sy3-country", "both RX", t_country, 900, "Country: none by default, the region, the CB app's plan, the names "
     "in French; put back"),
    ("sy3-charger", "both RX", t_charger, 3200, "Charger Off/On/Shadow: params, 'charging', the symbol, its key "
     "action, 40 minutes of charge"),
    ("sy3-play-rec-gain", "both RX", t_play_rec_gain, 400, "Play and Rec gain: params, the codec's levels, the "
     "recording's level"),
    ("sy3-boot-sound", "both, one at a time", t_boot_sound, 2400, "Boot sound off by default, CQ CQ at 28, none "
     "with the speaker off (owner restarts)"),
    ("sy3-bt-pairing-window", "both, one at a time", t_bt_pairing_window, 900, "pairing refused outside the window, "
     "taken inside it, closed by itself after 3 min (bt)"),
    ("sy3-bt-cat", "both, one at a time", t_bt_cat, 900, "Bluetooth CAT from the other radio: the frequency, one "
     "client on the card and the icon, none after (bt)"),
    ("sy3-bt-gps-setting", "both RX", t_bt_gps_setting, 600, "the Bluetooth GPS for gpsd: its fix, the arrow, Band "
     "plan Auto's source (gps)"),
    ("sy3-paddle", "both RX", t_paddle, 1200, "the PADDLE card: Connected, each kind's dit/dah, Learn, Swap, the "
     "Serial port (owner)"),
    ("sy3-btgps-bridge", "both RX", t_btgps_bridge, 600, "btgps-bridge's pty in gpsd, TPV at 10 Hz, page I's DF "
     "daemon and the bearing log (gps)"),
    ("sy3-btgps-backoff", "both RX", t_btgps_backoff, 2100, "the GLO 2 off: tries doubling to 5 minutes, a new "
     "choice at once, on: connected (gps, owner)"),
    ("sy3-btgps-long-wait", "both RX", t_btgps_long_wait, 150, "btgps-ctl's waits at a GPS not there: to 5 min, "
     "then 30 min once gone an hour; 'now' and the GPS panel's opening try at once; the panel says when next"),
]

PAIRS = [
    # (name, fn(s, l) -> test fn, est s, what): "name x6100>x6200" and "name x6200>x6100", the sender at 0.1 W
    ("sy3-text-log", lambda s, l: (lambda o: t_text_log(o, s, l)), 1500, "TEXT LOG whole: defaults, the range, PSK31 "
     "TX/RX, RTTY, Olivia, Contestia, JTTY TX/RX, /api/textlog, off writes nothing"),
    ("sy3-vox", _vox, 900, "VOX: the voice keys it, its Delay, Gain 0 keys nothing, Anti-VOX against the speaker "
     "(owner)"),
    ("sy3-bt-pc", _bt_pc, 900, "a PC paired and playing 1 kHz: dropped, an output only, not in an over (bt, owner)"),
]


def tests(Test, A, B):
    """orch's Test rows of this module (ROWS as they say; PAIRS one way each, the sender at 0.1 W)"""
    out = [Test(name, role, what, fn, est) for name, role, fn, est, what in ROWS]
    for name, mk, est, what in PAIRS:
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what, mk(s, l), est))
    return out
