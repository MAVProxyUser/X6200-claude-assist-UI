"""The system area and Settings > Info (2026-11-28, the coverage writers' batch "system"): the OS image, the boot, the
start trace, the updater, the base firmware, the settings file's recovery, the factory reset, the quick QSO log, the
browser remote's pairing at the radio, the low-battery warnings and the rest of the radios' own housekeeping.

What the radios can show by themselves is read over SSH (the start trace, the updater's journal and state, the files
on DATA, the daemons' answers), off the remote's state and message lines, the web pages, or a picture of the screen
read with tesseract. Nothing here transmits, flashes, updates, reboots or switches a radio off: each of those is the
owner's own step, behind H.owner_gate("hands", ...), the test showing the step on both radios' banners and watching
for its effects. The radio's own updater is exercised by importing it on the radio with every place it writes in /tmp
(sys-updater-logic): its room check and its step back, nothing installed.

A start on the default settings switches these radios' WiFi off (wifi_enabled is off in params.default.db): the
factory reset and the settings-recovery cases run as a script on the radio itself (setsid), which keeps everything
first in /mnt/bench_backups, takes its evidence (the GUI's log, the start trace, screen dumps) while the radio is off
the network, puts everything back and starts the GUI again by itself; the test reads the evidence once the radio is
back on WiFi. Those run only on the owner's word (hands), someone at the radio in case its WiFi does not come back.

Every test ends with both radios on the Sentry's page A (oa.home_both), alike.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets orch_cov_w_system.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(os.path.dirname(HERE))
SET = ("Settings",)
BK = "/mnt/bench_backups"
PAGE_BOX = (160, 118, 798, 422)          # a Settings tab's page right of the rail, above the buttons (landscape px)
RAIL_BOX = (0, 118, 158, 422)            # the tabs' rail: drawn in the theme's font
SETTINGS_ACTION = 104                    # ACTION_APP_SETTINGS (params.h)
JS8_ACTION = 111
CLUSTER_ACTION = 113
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError)


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _ssh(r, cmd, t=40):
    return oa.ssh(r, cmd, t)


def _ssh_q(host, cmd, t=15):
    """cmd's output on host, '' when it does not answer (restarting, off the network)"""
    try:
        return bench.ssh(host, cmd, timeout=t)
    except CATCH:
        return ""


def _py(r, src, t=90):
    """Python source run on r (its own python3), its output"""
    return bench.ssh(r.host, "python3 - 2>&1", timeout=t, input=src)


def _boot_id(host):
    return _ssh_q(host, "cat /proc/sys/kernel/random/boot_id", 12).strip()


def _gui_pid(host):
    return (_ssh_q(host, "pidof x6100_gui; true", 12).split() or [""])[0]


def _snap(r, label):
    """r's screen now, not kept with the test (a walk's many pictures): its path or None"""
    try:
        return bench.screenshot(r, f"{label}_{r.name}"[:70])
    except Exception:  # noqa: BLE001  (a picture never stops a test)
        return None


def _drop(path):
    try:
        if path:
            os.remove(path)
    except OSError:
        pass


def _keep_shot(o, r, label, path):
    """A picture made another way (a screen dump the radio kept while off the network) kept with the running test"""
    if not path:
        return
    with o.st.lock:
        if o.st.cur is not None:
            o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": label, "paths": {r.name: path}})
    o.st.ev(f"picture: {label}: {os.path.basename(path)}", "conf")


def _raw_png(r, remote, label):
    """A raw screen dump (the GUI's SIGUSR1 /tmp/screen.raw, as bench.screen_capture) kept on r at remote: here as a
    landscape PNG (bench.screen_fetch's way), its path or None"""
    try:
        import gzip
        from PIL import Image
        out = subprocess.run(["ssh", "-4", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"root@{r.host}",
                              f"gzip -1 -c {remote}"], capture_output=True, timeout=90)
        data = gzip.decompress(out.stdout)
    except (subprocess.SubprocessError, OSError, EOFError, ImportError):
        return None
    if len(data) != bench.PANEL_WH[0] * bench.PANEL_WH[1] * 4:
        return None
    im = Image.frombuffer("RGBA", (bench.PANEL_WH[1], bench.PANEL_WH[0]), data, "raw", "BGRA", 0, 1).convert("RGB")
    path = os.path.join(bench.SHOTS_DIR, f"{time.strftime('%Y%m%d-%H%M%S')}_{re.sub(r'[^A-Za-z0-9]+', '_', label)}_"
                                         f"{r.name}.png")
    os.makedirs(bench.SHOTS_DIR, exist_ok=True)
    im.rotate(-90, expand=True).save(path)
    return path


@contextlib.contextmanager
def _planned(o, n, why):
    """n's GUI or link going away by the test's (or the owner's) own doing: said, the guard looking away"""
    o.st.ev(f"{n}: {why} (planned)", "radio")
    o.planned[n] = f"planned: {why}"
    o.changing += 1
    try:
        yield
    finally:
        o.changing -= 1
        o.planned.pop(n, None)


def _relink(o, n, why, secs=240):
    """n's remote session connected again (its GUI back), control taken, its dial and mode the other's"""
    r = o.r[n]
    t0 = time.time()
    while True:
        try:
            r.reconnect()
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


def _restart(o, n, why, between="true"):
    """n's GUI stopped, between run, started again in one SSH command (orch_cov_ui's, planned)"""
    import orch_cov_ui as ou
    return ou._restart(o, n, why, between)


def _radio_script(r, name, body, args=""):
    """body (sh) written to r's /tmp/<name>.sh and started apart from this session (setsid): it goes on with the
    network gone"""
    bench.ssh(r.host, f"cat > /tmp/{name}.sh", timeout=20, input=body)
    bench.ssh(r.host, f"setsid sh /tmp/{name}.sh {args} > /dev/null 2>&1 < /dev/null &", timeout=20)


def _wait_file(host, path, secs, poll=5.0):
    """path on host there within secs (the radio may be off the network meanwhile): True/False"""
    end = time.time() + secs
    while time.time() < end:
        if "YES" in _ssh_q(host, f"[ -e {path} ] && echo YES", 12):
            return True
        time.sleep(poll)
    return False


def _owner(o, text, cond, secs, poll=3.0):
    """The owner's step, shown on both radios' banners and the console ("OWNER: text"); cond() polled until it holds
    (a radio not answering meanwhile counts as not yet). True, or Refused when it never came within secs"""
    msg = f"OWNER: {text}"
    o.st.ev(msg, "radio")
    for r in o.r.values():
        try:
            r.send(f"banner {msg}"[:100])
        except OSError:
            pass
    end = time.time() + secs
    while time.time() < end:
        try:
            if cond():
                return True
        except CATCH:
            pass
        time.sleep(poll)
    raise Refused(f"the owner's step was not seen within {secs / 60:.0f} min: {text}")


def _restart_watch(o, n, boot0, text, secs=1800):
    """The owner's restart of n (text on the banners): its link gone, then back with a new boot; the seconds from the
    drop to SSH answering again"""
    r = o.r[n]
    t = {}

    def gone():
        if not _boot_id(r.host):
            t.setdefault("down", time.time())
            return True
        b = _boot_id(r.host)
        if b and b != boot0:                    # back already (a quick kexec between two looks)
            t.setdefault("down", time.time())
            return True
        return False
    _owner(o, text, gone, secs, poll=1.0)

    def back():
        b = _boot_id(r.host)
        return bool(b) and b != boot0
    _owner(o, f"{n.upper()} restarting: wait for it", back, 1800, poll=2.0)
    return time.time() - t["down"]


def _trace_text(r):
    return _ssh(r, "cat /mnt/app_logs/start_trace.1.txt /mnt/app_logs/start_trace.txt 2>/dev/null; true", 40)


def _sqlite_val(r, name, db="/mnt/params.db"):
    """A setting's stored value read off params.db over SSH ('' when the row is not there: the default)"""
    return _ssh(r, f"sqlite3 -readonly {db} \"select val from params where name='{name}'\" 2>/dev/null; true").strip()


def _mtime(r, path):
    """path's modification time on r, 0 when it is not there. The radios' BusyBox has no stat and its ls no
    --time-style (2026-11-28: sys-update-on-disk read 'no dmesg_kexec.txt' with the file there): its date -r"""
    out = _ssh(r, f"[ -e {path} ] && date -r {path} +%s; true").strip()
    try:
        return int(out.split()[-1])
    except (ValueError, IndexError):
        return 0


def _btime(r):
    """r's boot time (epoch s, /proc/stat's btime)"""
    m = re.search(r"^btime\s+(\d+)", _ssh(r, "cat /proc/stat"), re.M)
    return int(m.group(1)) if m else 0


# ---- The Settings window walked with the MFK: the focus found by its corner brackets ----

def _focus_box(path, box=PAGE_BOX, arm=8):
    """The focused control's corner brackets in a Settings picture (two pixels thick, ARM long: nothing else on a
    Settings page is drawn that way, letters are one pixel): (x0, y0, x1, y1) on the screen, or None"""
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    w, h = im.size
    d = im.load()
    g = [[d[x, y] > 90 for x in range(w)] for y in range(h)]
    tl, br = [], []
    for y in range(1, h - arm - 1):
        r0, r1 = g[y], g[y + 1]
        for x in range(1, w - arm - 1):
            if not (r0[x] and r1[x] and r0[x + 1] and r1[x + 1]) or r0[x - 1] or g[y - 1][x + 2] or g[y + 4][x + 4]:
                continue
            if all(r0[x + i] and r1[x + i] for i in range(arm)) and all(g[y + i][x] and g[y + i][x + 1]
                                                                         for i in range(arm)):
                tl.append((x, y))
    for y in range(arm + 1, h - 1):
        r0, rm = g[y], g[y - 1]
        for x in range(arm + 1, w - 1):
            if not (r0[x] and rm[x] and r0[x - 1] and rm[x - 1]) or r0[x + 1] or g[y + 1][x - 2] or g[y - 4][x - 4]:
                continue
            if all(r0[x - i] and rm[x - i] for i in range(arm)) and all(g[y - i][x] and g[y - i][x - 1]
                                                                         for i in range(arm)):
                br.append((x, y))
    best = None
    for x0, y0 in tl:
        for x1, y1 in br:
            if x1 - x0 > 14 and 14 < y1 - y0 < 140:
                a = (x1 - x0) * (y1 - y0)
                if best is None or a < best[0]:
                    best = (a, x0, y0, x1, y1)
    if not best:
        return None
    _, x0, y0, x1, y1 = best
    return box[0] + x0, box[1] + y0, box[0] + x1, box[1] + y1


def _label_bands(path, box=(165, 118, 440, 422)):
    """The rows of the label column drawn in another colour than most labels (focus_row_label: the focused control's
    row label in the theme's text colour; a switch or a slider shows no corner brackets): [(y0, y1)] on the screen"""
    from PIL import Image
    from collections import Counter
    im = Image.open(path).convert("RGB").crop(box)
    w, h = im.size
    d = im.load()
    lit = {}
    for y in range(h):
        for x in range(w):
            c = d[x, y]
            if max(c) > 120:
                lit.setdefault(y, []).append((c[0] // 16, c[1] // 16, c[2] // 16))
    every = Counter(c for row in lit.values() for c in row)
    if not every:
        return []
    c0 = every.most_common(1)[0][0]
    far = [y for y, row in lit.items() if sum(1 for c in row if sum(abs(a - b) for a, b in zip(c, c0)) > 3) >= 15]
    bands, start, last = [], None, None
    for y in sorted(far) + [10 ** 6]:
        if start is None:
            start = last = y
        elif y - last <= 2:
            last = y
        else:
            if 8 <= last - start <= 34:
                bands.append((box[1] + start, box[1] + last))
            start = last = y
    return bands[:4]


def _focus_row(r):
    """The focused row's text from the remote's focus? ("ROW LABEL | CONTROL'S TEXT", upper case) and its kind; None
    from a GUI whose focus? has no row (before 2026-11-29), or without focus? at all: the walk reads the picture then.
    A switch or a slider has no text of its own: its row's label is what names it (the OCR read the Daily base check's
    switch row as 'C ___ | CS AL')"""
    try:
        f = oa.focus(r)
    except (Refused, OSError, ValueError):
        return None
    if "row" not in f:
        return None
    text = " | ".join(x for x in (f.get("row") or "", f.get("text") or "") if x).upper()
    # which object (focus?'s id, from 11-29): the walk's "the focus did not move" by it, a row of three switches
    # without text (Display's Popups Freq/Info/TX) reading alike three detents running
    return text, (f.get("kind"), f.get("row"), f.get("id"))


def _focus_read(path):
    """The focused row's text (its label and its control) read across the page, upper case ('' when none found), and
    the focus's box (None without corner brackets): the row inside the focus's corner brackets, else the label rows
    drawn in the focus colour (each read). The corner brackets read as 'R |' and '| L' too"""
    if not path:
        return "", None
    fb = _focus_box(path)
    rows = [(fb[1], fb[3])] if fb else _label_bands(path)
    out = []
    for y0, y1 in rows:
        strip = (PAGE_BOX[0] + 4, max(PAGE_BOX[1], y0 - 6), PAGE_BOX[2], min(PAGE_BOX[3], y1 + 6))
        out.append(" ".join(oa.ocr(path, box=strip, psm=6, scale=2).upper().split()))
    return " | ".join(out), fb


def _focus_text(path):
    return _focus_read(path)[0]


def _lev(a, b):
    """The edit distance of a and b"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _tokens(text):
    return [oa.squash(t) for t in re.findall(r"[A-Za-z0-9@$|]+", text.upper()) if oa.squash(t)]


def _word_in(word, toks):
    """word (squashed) among the tokens within one letter (two from seven letters): the pixel font reads 'Pairing'
    'PAIRINE', 'Time' 'TINE' (2026-11-27, -28)"""
    w = oa.squash(word)
    k = 1 if len(w) < 7 else 2
    return any(abs(len(t) - len(w)) <= k and _lev(t, w) <= k for t in toks)


def _words_like(text, *phrases):
    """Whether the OCR text holds one of phrases: every word of it as a token (_word_in), or the phrase's words run
    together as one token ('PAIRCODE')"""
    toks = _tokens(text)
    for ph in phrases:
        words = ph.split()
        if all(_word_in(w, toks) for w in words) or (len(words) > 1 and _word_in("".join(words), toks)):
            return True
    return False


def _row_like(*phrases, without=()):
    """A walk's wish: the focused row reads like one of phrases and like none of without"""
    def want(text):
        return _words_like(text, *phrases) and not (without and _words_like(text, *without))
    want.what = " or ".join(repr(p) for p in phrases) + (f" (not {' or '.join(without)})" if without else "")
    return want


def _settings(o, r, tab):
    """Settings open on r, on its tab (pressed by its F key)"""
    r.take_control()
    if not oa.win(r).lower().startswith("settings"):
        r.send(f"open {SETTINGS_ACTION}")
        r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
        time.sleep(1.0)
    oa.press_label(r, rf"^{tab}\b", SET, rest=1.4)


def _walk(o, r, want, steps=70, label="settings"):
    """The MFK turned a detent at a time until the focused row reads like want (_row_like's, or a regex on the upper
    case OCR): that text and its picture. Down the page first (the focus looked at before any turn: it may be there
    already), then, at the page's end (three looks alike: the MFK stops there), up it. A walk that finds nothing keeps
    its last pictures with the test and says what it read on the way (only the last five, the X6100's update walk
    stuck on Broadcast list and its font walk passing Font, were too little to tell why, 2026-11-28)"""
    if isinstance(want, str):
        rx = re.compile(want, re.I)
        what = repr(want)

        def wish(text):
            return bool(rx.search(text))
    else:
        what, wish = getattr(want, "what", "the row wanted"), want
    seen, pics, last, same, way, k = [], [], None, 0, 1, 0
    for k in range(steps + 1):
        p = _snap(r, f"{label} walk")
        fr = _focus_row(r)
        row, fb = fr if fr else _focus_read(p)
        if row and wish(row):
            for q in pics:
                _drop(q)
            return row, p
        seen.append(row[:40] or "?")
        pics.append(p)
        while len(pics) > 3:
            _drop(pics.pop(0))
        # the label's side: the values on the right may tick (a clock); with focus?'s id the object itself
        key = (fb, oa.squash(row)[:16]) if not (isinstance(fb, tuple) and len(fb) > 2 and fb[2]) else fb
        same = same + 1 if key == last else 0
        last = key
        if same >= 2:
            if way < 0:
                break
            way, same, last = -1, 0, None
        if k < steps:
            oa.turn(r, "mfk", way, SET, rest=0.45)
    for i, q in enumerate(pics[-2:]):
        _keep_shot(o, r, f"{label}: the walk's last looks ({i + 1})", q)
    trail = [x for i, x in enumerate(seen) if i == 0 or x != seen[i - 1]]
    raise Refused(f"{r.name}: no focused row like {what} in {k + 1} looks, down and up (read on the way: "
                  f"{trail[-14:]})")


def _mfk(r, names=SET, hold=0.15, rest=0.8):
    """The MFK pressed (held hold s) while one of names is the window"""
    oa.guard(r, names, "key MFK")
    r.take_control()
    r.send("key MFK 1")
    time.sleep(hold)
    r.send("key MFK 0")
    time.sleep(rest)


def _close_settings(r):
    try:
        if oa.win(r).lower().startswith("settings"):
            r.send("close")
            time.sleep(1.0)
    except OSError:
        pass


def _diff(a, b, box, thr=40):
    import orch_cov_ui as ou
    return ou._diff(a, b, box, thr)


# ---- sys-boot-trace: the newest boot's block in the start trace, the clock at boot, DATA (read only) ----

LINE_RX = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)Z, up ([\d.]+) s: (.*)$")


def _epoch(utc):
    import calendar
    return calendar.timegm(time.strptime(utc, "%Y-%m-%d %H:%M:%S"))


def _boot_block(r):
    """This boot's block of the start trace: (its lines on DATA from its 'boot:' line, the system partition's newest
    'boot:' line, a note when DATA's copy rotated out)"""
    sys_t = _ssh(r, "cat /var/lib/x6100/start_trace.txt 2>/dev/null; true")
    boots = [x for x in sys_t.splitlines() if ": boot: GoldCorpHF " in x]
    if not boots:
        raise Refused(f"{r.name}: no 'boot:' line in /var/lib/x6100/start_trace.txt")
    line = boots[-1]
    data = _trace_text(r).splitlines()
    if line not in data:
        return [], line, "this boot's block has rotated out of start_trace.txt and .1.txt (GUI starts since)"
    i = len(data) - 1 - data[::-1].index(line)
    block = [line]
    for x in data[i + 1:]:
        if ": boot: GoldCorpHF " in x:
            break
        block.append(x)
    return block, line, ""


def _block_missing(r, block):
    """The init scripts of r without both their start and their end line in block, and 'init scripts done'"""
    scripts = [x for x in _ssh(r, "ls /etc/init.d").split() if re.match(r"^S\d\d", x)]
    text = "\n".join(block)
    miss = [s for s in scripts if f": {s} start" not in text or not re.search(rf": {re.escape(s)} end(, exit \d+)?$",
                                                                            text, re.M)]
    if ": init scripts done" not in text:
        miss.append("init scripts done")
    return miss, scripts


def t_boot_trace(o):
    """Each radio read only: this boot's block in app_logs/start_trace.txt (and .1.txt): its 'boot: GoldCorpHF ...,
    card image ...' line, every /etc/init.d/Sxx script's start and end (with 'exit N' where it failed), 'init scripts
    done', the same 'boot:' line first in /var/lib/x6100/start_trace.txt (before DATA mounts), start_trace.1.txt
    there; the clock at boot (the 'boot:' line's wall time against the boot time the NTP-set clock gives now: the
    clock chip kept the time), any 'Clock chip ... was stopped' line in syslog; /mnt the DATA partition (vfat on the
    card's third partition), its check's 'exit 0' in data_fsck.log; no found_on_system left unread"""
    res, notes = {}, []
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: this boot's block of the start trace: every script's start and end, 'init scripts done'") \
                    as s:
                block, line, rotated = _boot_block(r)
                m = LINE_RX.match(line)
                out["boot"] = m.group(3) if m else line
                if not re.search(r"boot: GoldCorpHF \S+, card image x6[12]00 level \d+", line):
                    raise Refused(f"{n}: the boot line reads {line!r}")
                if not _ssh(r, "ls /mnt/app_logs/start_trace.1.txt 2>/dev/null; true").strip():
                    raise Refused(f"{n}: no start_trace.1.txt")
                if rotated:
                    # the X6100 restarts every few days and its GUI often: its system-partition copy still has the
                    # boot's first lines (before DATA mounted)
                    sys_t = _ssh(r, "cat /var/lib/x6100/start_trace.txt").splitlines()
                    tail = sys_t[sys_t.index(line):]
                    if not any(": S00adata start" in x for x in tail):
                        raise Refused(f"{n}: {rotated}, and the system partition's copy has no S00adata start")
                    out["block"] = f"rotated out; the system copy has {len(tail)} lines from the boot line"
                    notes.append(f"{n}: {rotated}: its full block waits for its next restart (sys-owner-reboot)")
                    s.confirm(out["block"])
                else:
                    miss, scripts = _block_missing(r, block)
                    out["block"] = f"{len(block)} lines, {len(scripts)} scripts"
                    if miss:
                        raise Refused(f"{n}: this boot's block lacks {miss[:8]}")
                    if n == H.A and "x6x00.kexec=1" in _ssh(r, "cat /proc/cmdline") and \
                            not any("kexec start:" in x for x in block):
                        raise Refused(f"{n}: started by kexec but its block has no 'kexec start:' line")
                    s.confirm(f"{out['boot']}; every one of {len(scripts)} scripts started and ended; init done")
            with o.step(f"{n}: the clock at boot (the clock chip's time) and DATA") as s:
                now, up = _ssh(r, "date +%s; cut -d' ' -f1 /proc/uptime").split()
                booted = int(now) - float(up)
                if m:
                    off = _epoch(m.group(1)) - (booted + float(m.group(2)))
                    out["clock_at_boot_s"] = round(off, 1)
                    if abs(off) > 60:
                        raise Refused(f"{n}: the boot line's clock was {off:+.0f} s off the real boot time: the clock "
                                      f"chip did not keep the time")
                chip = _ssh(r, "grep -h 'Clock chip' /var/log/messages 2>/dev/null | tail -2; true").strip()
                out["clock_chip_log"] = chip[-120:] or "none (running)"
                mounts = _ssh(r, "grep ' /mnt ' /proc/mounts; true")
                fsck = _ssh(r, "tail -3 /mnt/data_fsck.log 2>/dev/null; true")
                found = _ssh(r, "ls -d /mnt/found_on_system* 2>/dev/null; true").split()
                out["data"] = {"mount": " ".join(mounts.split()[:3]), "fsck": " ".join(fsck.split())[-40:],
                               "found_on_system": found}
                if not re.search(r"^/dev/mmcblk0p3 /mnt vfat ", mounts, re.M):
                    raise Refused(f"{n}: /mnt is not the card's DATA partition (vfat on mmcblk0p3): {mounts.strip()!r}")
                if "exit 0" not in fsck and "left" not in fsck:
                    raise Refused(f"{n}: data_fsck.log ends {fsck.strip()[-80:]!r}")
                s.confirm(f"boot clock {out.get('clock_at_boot_s')} s off; DATA mounted, fsck exit 0; found_on_system "
                          f"{found or 'none'}")
        return True, "the boot traced and DATA mounted on both: " + "; ".join(notes) + f" {res}", res
    except CATCH as e:
        return False, str(e), res


# ---- sys-update-on-disk: what the updater left on each radio (read only) ----

def t_update_on_disk(o):
    """Each radio read only: x6100-update's commands (install, upgrade, bundle-info, boot-rollback, status), its
    status (the running version that of /usr/share/x6100/app-version, nothing pending, the last install confirmed,
    the card image level enough), the repository it updates from (the fork, as update-repo says); the SD card's
    kernel and U-Boot as the last --kernel/--uboot install left them (its journal done or rolled back, the kernel
    release running that of the journal, /lib/modules with at most three folders and the running one among them,
    uboot-prev.bin the whole 1016 KiB area); bundle-info of the bundle kept in /mnt/update (what the question would
    offer to tick: the parts that differ from the card's); no power-on asked for in this boot; the restarts the trace
    and the logs show: the X6100 started by kexec (x6x00.kexec=1, dmesg_kexec.txt), every X6200 shutdown in the
    trace ending with the base's 's' or with 'restart (x6x00-reboot) ... no s'"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the updater: its commands, its status, the repository") as s:
                usage = _ssh(r, "x6100-update 2>&1; true")
                miss = [c for c in ("status", "install", "upgrade", "bundle-info", "boot-rollback", "boot-check")
                        if c not in usage]
                if miss:
                    raise Refused(f"{n}: x6100-update knows no {miss} ({usage.strip()[:100]!r})")
                st = json.loads(_ssh(r, "x6100-update status").strip())
                ver = _ssh(r, "cat /usr/share/x6100/app-version").strip()
                repo = _ssh(r, "cat /usr/share/x6100/update-repo 2>/dev/null; true").strip()
                out["status"] = {"running": st.get("running"), "pending": st.get("pending"),
                                 "last": (st.get("last") or {}).get("result"), "image": st.get("image")}
                if st.get("running") != ver:
                    raise Refused(f"{n}: x6100-update says {st.get('running')} runs, app-version says {ver}")
                if st.get("pending") is not None:
                    raise Refused(f"{n}: an install still pending: {st.get('pending')}")
                if (st.get("image") or {}).get("needed"):
                    raise Refused(f"{n}: the running version wants a newer card image: {st.get('image')}")
                if repo.count("/") != 1:
                    raise Refused(f"{n}: update-repo names {repo!r}")
                out["repo"] = repo
                s.confirm(f"{ver} running and confirmed, from {repo}")
            with o.step(f"{n}: the SD card's kernel and U-Boot as the last install left them") as s:
                rel = _ssh(r, "uname -r").strip()
                mods = _ssh(r, "ls /lib/modules").split()
                prev = _ssh(r, "f=/var/lib/x6100-update/uboot-prev.bin; [ -f $f ] && wc -c < $f; true").strip()
                bj = _py(r, "import json\ntry:\n j=json.load(open('/var/lib/x6100-update/boot-journal.json'))\n"
                            "except Exception: j={}\nk=j.get('kernel') or {}\n"
                            "print(json.dumps({'state':j.get('state'),'files':[[f.get('name'),f.get('prev'),f.get('done')]"
                            " for f in k.get('files',[])],'mods':len(k.get('modules',[])),'after':j.get('card_after'),"
                            "'uboot':j.get('uboot'),'pruned':j.get('pruned')}))\n")
                bj = json.loads(bj.strip().splitlines()[-1])
                out["boot"] = {"journal": bj.get("state"), "release": rel, "modules": mods, "uboot_prev": prev}
                if len(mods) > 3 or rel not in mods:
                    raise Refused(f"{n}: /lib/modules holds {mods} (at most three, {rel} among them)")
                if bj.get("state"):
                    if bj["state"] not in ("done", "rolled back"):
                        raise Refused(f"{n}: the card's last install is {bj['state']!r}")
                    if bj["state"] == "done" and bj.get("after") and bj["after"] != rel:
                        raise Refused(f"{n}: the card's kernel is {bj['after']} by the journal, {rel} runs")
                    if bj.get("files") and not all(f[2] for f in bj["files"]):
                        raise Refused(f"{n}: the journal's kernel files not all done: {bj['files']}")
                if prev and prev != str(1016 * 1024):
                    raise Refused(f"{n}: uboot-prev.bin is {prev} bytes, not the whole 1016 KiB area")
                s.confirm(f"journal {bj.get('state')}, kernel {rel}, modules {mods}, uboot-prev {prev or 'none'}")
            with o.step(f"{n}: what the question would offer for the kept bundle; no power-on pending") as s:
                info = _ssh(r, "[ -f /mnt/update/bundle.tar.gz ] && x6100-update bundle-info /mnt/update/bundle.tar.gz"
                               " 2>&1; true", 180).strip()
                out["bundle_info"] = info[:200]
                if info:
                    bi = json.loads(info)
                    if not bi.get("sd"):
                        raise Refused(f"{n}: bundle-info says the radio did not start from its SD card: {bi}")
                pon = _ssh(r, "cat /var/lib/x6100-update/poweron.json 2>/dev/null; true").strip()
                if pon and _boot_id(r.host) in pon:
                    out["poweron"] = pon
                    o.st.ev(f"{n}: a power-on is asked for in this boot: {pon}", "radio")
                s.confirm(f"bundle-info {info[:90] or '(no bundle kept)'}; power-on asked {bool(out.get('poweron'))}")
            with o.step(f"{n}: the restarts and shutdowns the trace and the logs show") as s:
                text = _trace_text(r).splitlines()
                if n == H.A:
                    # rcS keeps the new kernel's log (0, 60 and 180 s after the init scripts) in a start by kexec, rcK
                    # the old one's before it (x6x00-reboot): read by their times (BusyBox: date -r, no stat nor
                    # ls --time-style, whose refusal read as 'no dmesg_kexec.txt' with the file there, 2026-11-28)
                    cmd = _ssh(r, "cat /proc/cmdline")
                    boot = _btime(r)
                    kx = _mtime(r, "/mnt/app_logs/dmesg_kexec.txt")
                    bk = _mtime(r, "/mnt/app_logs/dmesg_before_kexec.txt")
                    out["kexec"] = {"cmdline": "x6x00.kexec=1" in cmd, "dmesg_kexec_after_boot_s": kx - boot if kx else
                                    None, "dmesg_before_kexec": bool(bk)}
                    if "x6x00.kexec=1" in cmd:
                        if not kx:
                            raise Refused(f"{n}: started by kexec, no app_logs/dmesg_kexec.txt")
                        if kx < boot - 120:
                            raise Refused(f"{n}: started by kexec, app_logs/dmesg_kexec.txt from before this boot "
                                          f"({boot - kx} s before it)")
                        if not bk:
                            raise Refused(f"{n}: started by kexec, no app_logs/dmesg_before_kexec.txt (the old "
                                          f"kernel's last words)")
                else:
                    blocks, cur = [], None
                    for x in text:
                        if ": power off: stopping the init scripts" in x:
                            cur = []
                            blocks.append(cur)
                        elif cur is not None:
                            cur.append(x)
                            if ": boot: GoldCorpHF " in x:
                                cur = None
                    ends = []
                    for b in blocks:
                        if any(": boot: GoldCorpHF " in x for x in b):
                            pre = [x for x in b if ": boot: " not in x]
                            ends.append("s" if any("the base's power off" in x and "then s to the base" in x
                                                   for x in pre)
                                        else "reboot" if any("restart (x6x00-reboot)" in x and "no s" in x for x in pre)
                                        else "?")
                    out["shutdowns"] = ends
                    if "?" in ends:
                        raise Refused(f"{n}: a shutdown in the trace ends without the base's 's' nor x6x00-reboot's "
                                      f"mark: {ends}")
                s.confirm(str(out.get("kexec") or f"shutdowns {out.get('shutdowns')}"))
        return True, f"the updater's state on disk sound on both: {res}", res
    except CATCH as e:
        return False, str(e), res


# ---- sys-updater-logic: the radio's own updater imported, every place it writes in /tmp ----

PY_UPD = r'''
import hashlib, importlib.machinery, importlib.util, json, os, shutil, tempfile
spec = importlib.util.spec_from_loader("upd", importlib.machinery.SourceFileLoader("upd", "/usr/sbin/x6100-update"))
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
T = tempfile.mkdtemp(prefix="bench_upd_", dir="/tmp")
out = {}
MB = 1024 * 1024
try:
    u.STATE = os.path.join(T, "state"); os.makedirs(u.STATE)
    for k, f in (("PREV", "prev"), ("BOOT_PREV", "boot-prev"), ("JOURNAL", "journal.json"), ("PENDING", "pending.json"),
                 ("LAST", "last.json"), ("BOOT_JOURNAL", "boot-journal.json"), ("UBOOT_PREV", "uboot-prev.bin"),
                 ("BOOT_LEVEL", "boot-level"), ("POWERON", "poweron.json"), ("LOCK", "lock")):
        setattr(u, k, os.path.join(u.STATE, f))
    u.WORK = os.path.join(T, "work"); u.PROGRESS = os.path.join(u.WORK, ".progress")
    calls = []
    u.funnel_off_quietly = lambda v: calls.append("funnel")
    u.funnel_off_before = lambda v, w: ""
    u.sd_card_check = lambda: calls.append("sd_card_check")
    u.boot_undo = lambda j: calls.append("boot_undo")
    u.restart_apps = lambda: calls.append("restart_apps")
    u.reboot_radio = lambda: calls.append("reboot_radio")
    # the room: a 3 MB file staged for a place where none is
    rel = "usr/share/x6100/bench_room_test.bin"
    st = os.path.join(u.WORK, "stage", rel); os.makedirs(os.path.dirname(st))
    open(st, "wb").write(b"\0" * 3 * MB)
    m = {"version": "0.0.0-bench", "files": [{"path": "/" + rel, "sha256": "0" * 64, "size": 3 * MB}]}
    def room(man, free):
        u.root_free = lambda: free
        try:
            u.root_room(dict(man)); return "ok"
        except u.Fail as e:
            return str(e)
    out["room_1mb"] = room(m, 1 * MB)
    out["room_9mb"] = room(m, 9 * MB)
    os.makedirs(os.path.join(u.PREV, "usr")); open(os.path.join(u.PREV, "usr", "old.bin"), "wb").write(b"\1" * 4 * MB)
    out["room_9mb_prev4"] = room(m, 9 * MB)
    shutil.rmtree(u.PREV)
    p = "/usr/sbin/x6100-update"
    h = hashlib.sha256(open(p, "rb").read()).hexdigest()
    out["room_same_9mb"] = room({"version": "0.0.0-bench", "files": [{"path": p, "sha256": h, "size": os.path.getsize(p)}]},
                                9 * MB)
    out["room_changed_1mb"] = room({"version": "0.0.0-bench", "files": [{"path": p, "sha256": "1" * 64,
                                                                         "size": os.path.getsize(p)}]}, 1 * MB)
    # a pending version that could not use the settings, past its starts: taken back, said so
    u.save(u.PENDING, {"version": "9.9.9", "from": "0.3.12.1", "starts": 0, "since": 0})
    out["fault"] = u.cmd_fault(["settings"])
    u.save(u.JOURNAL, {"version": "9.9.9", "from": "0.3.12.1", "state": "applied", "files": []})
    out["starts"] = [u.cmd_boot_check([]) for _ in range(u.MAX_STARTS + 1)]
    out["last"] = u.load(u.LAST)
    out["notice"] = u.cmd_notice([])
    out["notice_again"] = u.cmd_notice([])
    # an install cut short in its swap: the file it replaced back at the next start
    f = os.path.join(T, "app_file"); open(f, "w").write("new")
    keep = os.path.join(u.PREV, f.lstrip("/")); os.makedirs(os.path.dirname(keep)); open(keep, "w").write("old")
    u.save(u.JOURNAL, {"version": "9.9.8", "from": "0.3.12.1", "state": "applying",
                       "files": [{"path": f, "prev": True, "done": False, "replacing": True}]})
    if os.path.exists(u.PENDING): os.remove(u.PENDING)
    out["interrupted"] = u.cmd_boot_check([])
    out["interrupted_file"] = open(f).read()
    out["interrupted_last"] = (u.load(u.LAST) or {}).get("text")
    # the SD card's parts being written when the power went: undone at the next start
    u.save(u.BOOT_JOURNAL, {"version": "9.9.8", "state": "applying", "started": 0})
    calls.clear()
    out["boot_applying"] = u.cmd_boot_check([])
    out["boot_journal_after"] = (u.load(u.BOOT_JOURNAL) or {}).get("state")
    out["boot_calls"] = list(calls)
finally:
    shutil.rmtree(T, ignore_errors=True)
print("RESULT " + json.dumps(out))
'''


def t_updater_logic(o):
    """On each radio, its own /usr/sbin/x6100-update imported by python on the radio, every place it writes (its state,
    journals, staging) in a /tmp folder, its SD card, Funnel and restart steps replaced by stubs that only record:
    the room check refuses a 3 MB file with 1 MB free ('no room on the root filesystem for the update: it needs N MB,
    M MB is free') and with 9 MB (the 8 MB margin), takes it with the previous install's 4 MB of copies counted as
    freed, and counts a file already in place byte for byte as nothing; a pending version marked 'fault settings' is
    taken back after its MAX_STARTS starts, last.json saying 'settings' and its notice 'taken back ... could not use the
    settings' once; an install cut short in its swap is put back at the next start (the file as before, 'cut short'); a
    card-part install left 'applying' is undone at the next start (boot_undo called, the journal 'rolled back'). The
    /tmp folder removed after: nothing on the radio changed"""
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the updater's room check and its steps back, run on the radio in /tmp") as s:
                txt = _py(r, PY_UPD, 120)
                m = re.search(r"^RESULT (.*)$", txt, re.M)
                if not m:
                    raise Refused(f"{n}: the updater did not run: {txt.strip()[-200:]!r}")
                d = res[n] = json.loads(m.group(1))
                bad = []
                rx_room = r"no room on the root filesystem for the update: it needs \d+ MB, \d+ MB is free"
                if not re.search(rx_room, d.get("room_1mb", "")):
                    bad.append(f"3 MB into 1 MB free: {d.get('room_1mb')!r}")
                if not re.search(rx_room, d.get("room_9mb", "")):
                    bad.append(f"3 MB into 9 MB free (8 MB kept): {d.get('room_9mb')!r}")
                if d.get("room_9mb_prev4") != "ok":
                    bad.append(f"with 4 MB of older copies: {d.get('room_9mb_prev4')!r}")
                if d.get("room_same_9mb") != "ok":
                    bad.append(f"a file in place byte for byte counted: {d.get('room_same_9mb')!r}")
                if not re.search(rx_room, d.get("room_changed_1mb", "")):
                    bad.append(f"a changed file into 1 MB: {d.get('room_changed_1mb')!r}")
                starts = d.get("starts") or []
                last = d.get("last") or {}
                if not starts or not str(starts[-1]).startswith("rolled back") or \
                        any(str(x).startswith("rolled back") for x in starts[:-1]):
                    bad.append(f"the starts: {starts}")
                if last.get("reason") != "settings" or "could not use the settings file" not in str(last.get("text")):
                    bad.append(f"last.json {last}")
                if "taken back to" not in str(d.get("notice")) or "could not use the settings" not in str(d.get("notice")) \
                        or d.get("notice_again") != "ok":
                    bad.append(f"the notice {d.get('notice')!r} then {d.get('notice_again')!r}")
                if not str(d.get("interrupted")).startswith("rolled back") or d.get("interrupted_file") != "old" or \
                        "cut short" not in str(d.get("interrupted_last")):
                    bad.append(f"the interrupted install: {d.get('interrupted')!r}, file {d.get('interrupted_file')!r}, "
                               f"{d.get('interrupted_last')!r}")
                if d.get("boot_journal_after") != "rolled back" or "boot_undo" not in (d.get("boot_calls") or []):
                    bad.append(f"the card parts left applying: {d.get('boot_journal_after')!r}, {d.get('boot_calls')}")
                if bad:
                    raise Refused(f"{n}: " + "; ".join(bad))
                s.confirm(f"room refused ({d['room_1mb'][-40:]}), prev copies and same files counted right; taken back "
                          f"after {len(starts) - 1} starts for the settings; cut short and card parts undone")
        return True, f"the updater's room check and steps back as wanted on both: {res}", res
    except CATCH as e:
        return False, str(e), res


# ---- sys-base-fw: F SYSTEM > BASE FIRMWARE on both; the X6200's window and its daily check (no internet) ----

WHAT_BOX = (312, 76, 798, 205)          # the Sentry's F SYSTEM: WHAT IT DOES' text (landscape px)


def _f_select(r, item, turns=16):
    """The Sentry's F SYSTEM with item chosen (its state's fsel), turned to with the MFK"""
    bench.open_page(r, "F")
    r.take_control()
    for _ in range(turns):
        if (r.state.get("fsel") or "").upper() == item:
            return
        r.send("knob mfk 1")
        time.sleep(0.5)
    raise Refused(f"{r.name}: F SYSTEM's {item} not chosen in {turns} turns (fsel {r.state.get('fsel')!r})")


def _bw_keys(r):
    texts = oa.fkeys(r)[0]
    return [oa.flat(t) for t in texts]


def _bw_press(r, key, want):
    """A key of the base firmware window, only while its button reads like want and never Flash (F4)"""
    if key == "F4":
        raise Refused("F4 is Flash: never pressed by a test")
    keys = _bw_keys(r)
    lbl = keys[int(key[1]) - 1]
    if not re.search(want, lbl, re.I) or not any(re.search(r"^Flash", k, re.I) for k in keys):
        raise Refused(f"{r.name}: {key} reads {lbl!r} ({keys}): not the base firmware window's {want}")
    r.take_control()
    bench.tap(r, key)
    time.sleep(0.8)


def _bw_open(o, r):
    """The X6200's base firmware window open from F SYSTEM (F2 on BASE FIRMWARE), its files looked at"""
    _f_select(r, "BASE FIRMWARE")
    bench.tap(r, "F2")
    end = time.time() + 10
    while time.time() < end:
        try:
            if any(re.search(r"^Get$", k, re.I) for k in _bw_keys(r)):
                break
        except Refused:
            pass
        time.sleep(0.5)
    else:
        raise Refused(f"{r.name}: F2 on BASE FIRMWARE opened no window with Get/Check/Flash")
    time.sleep(8)                               # the scan: the files identified, Xiegu's system's copied once


def _bw_close(r):
    try:
        keys = _bw_keys(r)
        if len(keys) > 4 and re.search(r"^Close", keys[4], re.I) and any(re.search(r"^Flash", k, re.I) for k in keys):
            bench.tap(r, "F5")
            time.sleep(1.0)
    except CATCH:
        pass


BW_HEAD_LIST = (0, 0, 800, 140)         # the window's head (2 lines) and its list (6 rows): it fills the screen from the
                                        # top, its log under the list (dialog_base_update.c; the old box, 118-418, held
                                        # only the log: 'no release of xiegu.eu after Check', 2026-11-28)


def _bw_text(o, r, label):
    """The base firmware window's head and list read (not its log, whose lines name xiegu.eu and versions too)"""
    p = oa.shot(o, r, label)
    return p, (oa.ocr(p, box=BW_HEAD_LIST, psm=6, scale=2) + "\n" +
               oa.ocr(p, box=BW_HEAD_LIST, psm=6, scale=2, stretch=True)).upper()


def _digits_loose(s):
    """Text made comparable with the pixel font's slashed zero read 0, 8, 6, 9 or @ ('1.0.8' read '1.8.8'): those and
    their letter lookalikes (O, B) as one sign. Both sides of a comparison go through it"""
    return re.sub(r"[O0869B@]", "0", oa.squash(s))


def _base_here(r):
    """`x6x00-base-fetch list`: {version: 'here' | 'on xiegu.eu' | ...}"""
    out = {}
    for x in _ssh(r, "x6x00-base-fetch list 2>/dev/null; true").splitlines():
        m = re.match(r"^(\S+)\s+\S+\s+\S+\s+(here|on xiegu\.eu|on the radio's internal memory)\s*$", x)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def t_base_fw(o):
    """F SYSTEM > BASE FIRMWARE on both: the X6100's WHAT IT DOES says 'NOT SUPPORTED ON THE X6100' and F2 says 'Base
    firmware updates are not supported on the X6100'; on the X6200 F2 opens the window: 'BASE FIRMWARE this base:
    <version>', its supply, the xiegu.eu line (the daily check off: 'not checked yet ... the daily check is off', or
    the last look), the list with '<- NOW' on the running base's row and HERE on each release whose file is in
    /mnt/base_update (x6x00-base-fetch list), closed by F5. The X6200's daily check read only: base_daily_check absent
    or 0 in params.db (off by default), S99basecheck's loop running and its last word 'the daily check is off' while it
    is, `x6x00-base-fetch daily` with an empty settings file exit 3 asking nothing; /mnt/base_update.log's end (the
    last write's word). Nothing fetched, nothing written"""
    res = {}
    try:
        with o.step("x6100: F SYSTEM > BASE FIRMWARE: NOT SUPPORTED, and F2 says so") as s:
            r = o.r[H.A]
            _f_select(r, "BASE FIRMWARE")
            time.sleep(1.0)
            p = oa.shot(o, r, "f base firmware x6100")
            # WHAT IT DOES' box only (right of the list, under the title): the whole screen's read lost the box's
            # words among the rest, and the pixel font's slashed zeros read X6100 'X61@@', 'X6186' (2026-11-28)
            txt = oa.ocr(p, box=WHAT_BOX, psm=6, scale=2).upper()
            t0 = time.time()
            bench.tap(r, "F2")
            said = oa.wait_msg(r, t0, r"Base firmware updates are not supported on the X6100", 6)
            sq = _digits_loose(txt)
            what = _digits_loose("NOT SUPPORTED ON THE X6100") in sq and _digits_loose("BASE FIRMWARE UPDATER") in sq
            res["x6100"] = {"what": what, "said": said}
            if not what:
                raise Refused(f"x6100: F's BASE FIRMWARE says no NOT SUPPORTED ON THE X6100 "
                              f"({' '.join(txt.split())[:160]!r})")
            s.confirm(f"NOT SUPPORTED shown; F2: {said!r}")
        r = o.r[H.B]
        out = res["x6200"] = {}
        with o.step("x6200: its daily base check off by default and asking nothing while off") as s:
            val = _sqlite_val(r, "base_daily_check")
            loop = _ssh(r, "[ -f /var/run/basecheck.pid ] && kill -0 $(cat /var/run/basecheck.pid) 2>/dev/null && "
                           "echo LOOP; cat /tmp/basecheck.log 2>/dev/null; true")
            dry = _ssh(r, "rm -rf /tmp/bench_bc; mkdir -p /tmp/bench_bc; python3 -c \"import sqlite3; "
                          "sqlite3.connect('/tmp/bench_bc/p.db').execute('create table params(name text, val int)')\"; "
                          "x6x00-base-fetch daily --params /tmp/bench_bc/p.db --out /tmp/bench_bc 2>&1; echo RC=$?; "
                          "ls /tmp/bench_bc; rm -rf /tmp/bench_bc", 40)
            x61 = _ssh(o.r[H.A], "[ -f /var/run/basecheck.pid ] && echo LOOP; true").strip()
            out["daily"] = {"setting": val or "(default)", "loop": "LOOP" in loop, "dry": " ".join(dry.split())[-90:]}
            if val not in ("", "0", "1"):
                raise Refused(f"x6200: base_daily_check reads {val!r}")
            if "LOOP" not in loop:
                raise Refused("x6200: S99basecheck's loop not running")
            if val in ("", "0") and "xiegu.eu" in loop and "is off" not in loop:
                raise Refused(f"x6200: the daily check off, but its last look says {loop.strip()[-100:]!r}")
            if "RC=3" not in dry or "the daily check is off" not in dry or "check.json" in dry:
                raise Refused(f"x6200: x6x00-base-fetch daily with an empty settings file: {out['daily']['dry']!r}")
            if x61:
                raise Refused("x6100: S99basecheck runs a loop on the X6100")
            s.confirm(f"setting {val or 'default (off)'}; loop running; daily on an empty settings file: exit 3, "
                      f"nothing asked")
        with o.step("x6200: the base firmware window: this base, the xiegu.eu line, <- NOW, HERE") as s:
            here = _base_here(r)
            base = _ssh(r, "cat /tmp/x6x00-base-version 2>/dev/null; true").strip()
            log = _ssh(r, "tail -3 /mnt/base_update.log 2>/dev/null; true")
            out["here"], out["base"], out["log"] = here, base, " ".join(log.split())[-120:]
            _bw_open(o, r)
            p, txt = _bw_text(o, r, "base firmware window")
            sq = oa.squash(txt)
            miss = []
            if not oa.ocr_has(txt, "BASE FIRMWARE") or not re.search(r"THIS\s*BASE", txt):
                miss.append("the head 'BASE FIRMWARE this base:'")
            if base and _digits_loose(base) not in _digits_loose(txt):
                miss.append(f"this base's version {base}")
            if "XIEGU" not in txt:
                miss.append("the xiegu.eu line")
            if not re.search(r"<\s*-+\s*N[O0]W|NOW\b", txt):
                miss.append("'<- NOW'")
            nh = len(re.findall(r"\bHERE\b", txt))
            want_here = sum(1 for v in here.values() if v == "here")
            if nh < min(want_here, 6):
                miss.append(f"HERE on {want_here} rows (read {nh})")
            out["window"] = {"here_rows": nh, "now": "NOW" in txt}
            _bw_close(r)
            if miss:
                raise Refused(f"x6200: the window reads no {miss} ({' '.join(txt.split())[:160]!r})")
            s.confirm(f"this base {base}, {nh} rows HERE ({want_here} files), <- NOW; base_update.log ends "
                      f"{out['log'][-50:]!r}")
        return True, f"F's BASE FIRMWARE on both and the X6200's window and daily check as wanted: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        _bw_close(o.r[H.B])
        oa.home_both(o)


# ---- sys-base-fw-online (internet): Check, Get and the daily check turned on, on the X6200 ----

def _check_json(r):
    try:
        return json.loads(_ssh(r, "cat /mnt/base_update/check.json 2>/dev/null || echo {}"))
    except ValueError:
        return {}


def _xgf_list(r):
    return set(_ssh(r, "cd /mnt/base_update && sha256sum *.xgf 2>/dev/null; true").splitlines())


def t_base_fw_online(o):
    """The X6200's base firmware window on the owner's internet word: F3 Check reads xiegu.eu now (check.json's
    'checked' takes the current time, the window's xiegu.eu line says it, the ON XIEGU.EU rows listed); a release on
    xiegu.eu whose file is not here chosen with the MFK and F2 Get: a new .xgf in /mnt/base_update whose SHA-256 the
    list names (x6x00-base-fetch list says 'here'), /mnt not 370 MB fuller; then Settings > Info > Daily base check
    turned on (params.db 1): check.json's 'checked' changes within 11 min (S99basecheck reads it every ten), turned off
    again (0). The fetched file, check.json and the notice mark put back as found"""
    H.owner_gate("internet", "the X6200's base firmware window asks xiegu.eu (Check, Get) and its daily check runs")
    r = o.r[H.B]
    res = {}
    try:
        with oa.file_kept(r, "/mnt/base_update/check.json", "/mnt/base_update/announced"):
            with o.step("x6200: F3 Check: xiegu.eu read now, the window says when") as s:
                c0 = _check_json(r)
                _bw_open(o, r)
                _bw_press(r, "F3", r"^Check")
                end = time.time() + 90
                c1 = c0
                while time.time() < end:
                    c1 = _check_json(r)
                    if c1.get("checked") and c1.get("checked") != c0.get("checked"):
                        break
                    time.sleep(3)
                else:
                    raise Refused(f"x6200: check.json's checked still {c0.get('checked')!r} 90 s after Check")
                time.sleep(2)
                p, txt = _bw_text(o, r, "base firmware checked")
                hm = c1["checked"][11:16]
                res["check"] = {"checked": c1["checked"], "latest": c1.get("latest"), "online": c1.get("online")}
                if _digits_loose(hm) not in _digits_loose(txt) or "XIEGU" not in txt:
                    raise Refused(f"x6200: the window's xiegu.eu line does not say {c1['checked']} "
                                  f"({' '.join(txt.split())[:140]!r})")
                if c1.get("online") and "ONXIEGU" not in txt.replace(" ", "").replace(".", "") and \
                        "NEW" not in txt and "HERE" not in txt:
                    raise Refused("x6200: the list shows no release of xiegu.eu after Check")
                s.confirm(f"checked {c1['checked']}, latest {c1.get('latest')}, online {c1.get('online')}")
            with o.step("x6200: a release on xiegu.eu not here chosen, F2 Get: its file kept, nothing else") as s:
                before = _xgf_list(r)
                free0 = int(_ssh(r, "df -k /mnt | tail -1").split()[3])
                cands = [v for v, w in _base_here(r).items() if w == "on xiegu.eu"]
                started = False
                if cands:
                    # Get fetches only the row chosen, and only one on xiegu.eu whose file is not here: tried on each
                    # row in turn, the MFK going down the list (a press on another row does nothing)
                    for k in range(14):
                        _bw_press(r, "F2", r"^Get$")
                        time.sleep(3)
                        if "BUSY" in _ssh(r, "ps w | grep -q '[x]6x00-base-fetch get' && echo BUSY; true"):
                            started = True
                            break
                        r.send("knob mfk 1")
                        time.sleep(0.8)
                if not cands:
                    res["get"] = "every release on xiegu.eu is here already: nothing to get"
                    s.confirm(res["get"])
                elif not started:
                    raise Refused(f"x6200: F2 Get on every row started no fetch (on xiegu.eu, not here: {cands})")
                else:
                    end = time.time() + 900
                    new = set()
                    while time.time() < end:
                        busy = _ssh(r, "ps w | grep -q '[x]6x00-base-fetch get' && echo BUSY; true")
                        if "BUSY" not in busy:
                            break
                        time.sleep(10)
                    # the folder read once the fetch is over: read before the look at ps, a fetch ending between the
                    # two left it empty (2026-11-29: 1.0.7's file there at 16:11:52, the test said none)
                    new = _xgf_list(r) - before
                    if not new:
                        raise Refused(f"x6200: no new .xgf in /mnt/base_update after Get ({cands} on xiegu.eu)")
                    free1 = int(_ssh(r, "df -k /mnt | tail -1").split()[3])
                    here = _base_here(r)
                    res["get"] = {"new": [x.split()[-1] for x in new], "used_kb": free0 - free1, "list": here}
                    try:
                        if free0 - free1 > 50 * 1024:
                            raise Refused(f"x6200: /mnt {free0 - free1} kB fuller after Get (the zip kept?)")
                        if not any(here.get(v) == "here" for v in cands):
                            raise Refused(f"x6200: x6x00-base-fetch list names none of {cands} here after Get: {here}")
                    finally:
                        for x in new:                       # the test's own fetch, taken away: as found
                            name = x.split(None, 1)[1].strip()
                            _ssh(r, f"cd /mnt/base_update && rm -f '{name}' '{name}.json'")
                    s.confirm(f"{res['get']['new']} fetched ({free0 - free1} kB), named here by the list; removed after")
            _bw_close(r)
            oa.home_both(o)
            turned = False
            try:
                with o.step("x6200: Settings > Info > Daily base check on: xiegu.eu looked at within 11 min") as s:
                    c0 = _check_json(r)
                    _settings(o, r, "Info")
                    _walk(o, r, _row_like("DAILY BASE"), 30, "daily base check")
                    _mfk(r)
                    turned = True
                    if _sqlite_val(r, "base_daily_check") != "1":
                        time.sleep(4)
                    if _sqlite_val(r, "base_daily_check") != "1":
                        raise Refused("x6200: base_daily_check not 1 in params.db after its switch was pressed")
                    _close_settings(r)
                    end = time.time() + 660
                    c1 = c0
                    while time.time() < end:
                        c1 = _check_json(r)
                        if c1.get("checked") and c1.get("checked") != c0.get("checked"):
                            break
                        time.sleep(15)
                    else:
                        raise Refused(f"x6200: the daily check on, check.json's checked still {c0.get('checked')!r} "
                                      f"after 11 min ({_ssh(r, 'cat /tmp/basecheck.log; true').strip()[-80:]!r})")
                    res["daily"] = {"checked": c1.get("checked"), "newer": c1.get("newer")}
                    s.confirm(f"looked at {c1.get('checked')}, newer {c1.get('newer')}")
            finally:
                if turned:
                    with o.step("x6200: the daily base check off again") as s:
                        _settings(o, r, "Info")
                        _walk(o, r, _row_like("DAILY BASE"), 30, "daily base check off")
                        _mfk(r)
                        time.sleep(4)
                        v = _sqlite_val(r, "base_daily_check")
                        _close_settings(r)
                        if v not in ("", "0"):
                            raise Refused(f"x6200: base_daily_check reads {v!r} after it was turned off")
                        s.confirm("off (0)")
        return True, f"Check, Get and the daily check as wanted on the X6200: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        _bw_close(r)
        _close_settings(r)
        oa.home_both(o)


# ---- sys-base-fw-flash (owner): the X6200's base written from its own window ----

def t_base_fw_flash(o):
    """The owner writes the X6200's base from its window (F4 Flash, then FLASH NOW; 13.8 V 3 A supply, battery out);
    the test only watches: /mnt/base_update.log grows and ends with the write's success, the base switches the radio
    off minutes later, the owner switches it on: Settings > Info's Baseband (and the window's head) name the version
    written"""
    H.owner_gate("hands", "the X6200's base flashed by the owner from its window (supply, battery out, switched on after)")
    r = o.r[H.B]
    res = {}
    try:
        n0 = int(_ssh(r, "wc -l < /mnt/base_update.log 2>/dev/null || echo 0").strip() or 0)
        boot0 = _boot_id(r.host)
        with o.step("x6200: the owner's write, watched in /mnt/base_update.log") as s, \
                _planned(o, H.B, "the owner's base firmware write"):
            _owner(o, "X6200: F SYSTEM > BASE FIRMWARE, choose a release, F4 Flash, FLASH NOW",
                   lambda: int(_ssh_q(r.host, "wc -l < /mnt/base_update.log").strip() or 0) > n0 + 3, 1800, 5)
            log = ""

            def ended():
                nonlocal log
                log = _ssh_q(r.host, f"tail -n +{n0 + 1} /mnt/base_update.log") or log
                return bool(re.search(r"(written|success|done|failed|error)", log.splitlines()[-1] if log else "", re.I))
            _owner(o, "X6200: the base is being written: leave it on", ended, 600, 3)
            res["log_end"] = " ".join(log.splitlines()[-3:])[-200:]
            if re.search(r"failed|error", log.splitlines()[-1], re.I):
                raise Refused(f"x6200: the write ended {res['log_end']!r}")
            took = _restart_watch(o, H.B, boot0, "X6200: when it has switched itself off, switch it on again", 1800)
            _relink(o, H.B, "the base firmware write")
            s.confirm(f"the log ends {res['log_end'][-80:]!r}; back {took:.0f} s after it went")
        with o.step("x6200: the version written named by the base and Settings > Info") as s:
            base = _ssh(r, "cat /tmp/x6x00-base-version 2>/dev/null; true").strip()
            _settings(o, r, "Info")
            p = oa.shot(o, r, "settings info baseband")
            txt = oa.ocr(p, box=PAGE_BOX, psm=6, scale=2).upper()
            _close_settings(r)
            res["base"] = base
            if not base or oa.squash(base) not in oa.squash(txt):
                raise Refused(f"x6200: the base says {base!r}, Settings > Info reads {' '.join(txt.split())[:120]!r}")
            if base not in res["log_end"] and oa.squash(base) not in oa.squash(res["log_end"]):
                o.st.ev(f"x6200: the log's end does not name {base}: {res['log_end']!r}", "radio")
            s.confirm(f"Baseband {base}")
        return True, f"the owner's base write: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        _close_settings(r)
        oa.home_both(o)


# ---- sys-x6100-base-dry-run (owner present) and sys-x6100-base-flash (owner) ----

def _flash_sh(args, timeout=1500):
    p = subprocess.run([os.path.join(TOP, "tools", "base_update", "flash.sh")] + args, capture_output=True, text=True,
                       timeout=timeout, cwd=TOP)
    return p.returncode, (p.stdout + p.stderr)


def t_x6100_base_dry_run(o):
    """tools/base_update/flash.sh on this computer: --check of an X6200 file against the X6100 refused (nothing sent
    to the base); then, someone at the radio, --dry-run --file of the X6100's own V1.1.9 (taken from its
    /mnt/base_update): into the base's bootloader and out, exit 0, 'nothing was erased or written'; after it the GUI
    runs, the remote answers on the same frequency and the base's version is the one before"""
    H.owner_gate("hands", "the X6100's base taken into its bootloader and out (flash.sh --dry-run): nothing written")
    r = o.r[H.A]
    res = {}
    tmp = tempfile.mkdtemp(prefix="bench_x6100_base_")
    try:
        if not os.access(os.path.join(TOP, "build", "base_update", "base_flash"), os.X_OK):
            raise Refused("no build/base_update/base_flash: tools/base_update/build.sh first")
        own = os.path.join(tmp, "X6100_BBFW_V1.1.9_251127001.xgf")
        other = os.path.join(tmp, "x6200_mcu_20260820141208.xgf")
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes",
                        f"root@{r.host}:/mnt/base_update/X6100_BBFW_V1.1.9_251127001.xgf", own], check=True, timeout=60)
        subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes",
                        f"root@{o.r[H.B].host}:/mnt/base_update/x6200_mcu_20260820141208.xgf", other], check=True,
                       timeout=60)
        with o.step("x6100: flash.sh --check of an X6200 file: refused, nothing sent") as s:
            rc, out = _flash_sh([f"root@{r.host}", "--check", "--file", other], 180)
            res["check_x6200_file"] = {"rc": rc, "out": " ".join(out.split())[-160:]}
            if rc == 0 and "refused" not in out.lower():
                raise Refused(f"x6100: --check of an X6200 file passed: {res['check_x6200_file']['out']!r}")
            s.confirm(f"refused (exit {rc})")
        f0, m0 = int(r.state.get("freq") or 0), int(r.state.get("mode") or 0)
        # .1 too: the trace turns over past 64 KB at any GUI line, mid-start at times (the X6100's, 12-04)
        base0 = _ssh(r, "cat /mnt/app_logs/start_trace.1.txt /mnt/app_logs/start_trace.txt 2>/dev/null | grep 'base: version' | tail -1; true").strip()
        with o.step("x6100: flash.sh --dry-run --file V1.1.9: into the bootloader and out, nothing written") as s, \
                _planned(o, H.A, "flash.sh --dry-run: the GUI stopped meanwhile"):
            rc, out = _flash_sh([f"root@{r.host}", "--dry-run", "--yes", "--file", own], 1500)
            res["dry_run"] = {"rc": rc, "out": " ".join(out.split())[-200:]}
            if rc != 0 or "nothing was erased or written" not in out:
                raise Refused(f"x6100: --dry-run exit {rc}: {res['dry_run']['out']!r}")
            time.sleep(10)
            _relink(o, H.A, "flash.sh --dry-run")
            s.confirm(f"exit 0: {out.strip().splitlines()[-1][:80]!r}")
        with o.step("x6100: after it: the GUI runs, the same frequency, the same base") as s:
            base1 = _ssh(r, "cat /mnt/app_logs/start_trace.1.txt /mnt/app_logs/start_trace.txt 2>/dev/null | grep 'base: version' | tail -1; true").strip()
            b0, b1 = base0.split("base: version")[-1].strip(), base1.split("base: version")[-1].strip()
            res["base"] = (b0, b1)
            if not _gui_pid(r.host):
                raise Refused("x6100: no GUI after the dry run")
            if b0 and b1 != b0:
                raise Refused(f"x6100: the base was {b0!r}, now {b1!r}")
            bench.ensure(r, {"freq": f0, "mode": m0})
            s.confirm(f"GUI up, base {b1 or b0}, back on {f0}")
        return True, f"the X6100's dry run: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        oa.home_both(o)


def t_x6100_base_flash(o):
    """The owner writes the X6100's base (tools/base_update/flash.sh root@<radio> --flash --file <a known file>,
    'FLASH' typed, Xiegu's supply conditions): the test watches the GUI stop and come back by itself (no switch-off:
    the same boot), /mnt/base_update.log ending with the write; then the base's version as the GUI reads it and
    Settings > Info's Baseband name the file's version"""
    H.owner_gate("hands", "the X6100's base written by the owner with flash.sh --flash")
    r = o.r[H.A]
    res = {}
    try:
        boot0, pid0 = _boot_id(r.host), _gui_pid(r.host)
        n0 = int(_ssh(r, "wc -l < /mnt/base_update.log 2>/dev/null || echo 0").strip() or 0)
        with o.step("x6100: the owner's flash.sh --flash: the GUI stopped and back, the same boot") as s, \
                _planned(o, H.A, "the owner's base write"):
            _owner(o, "X6100: run tools/base_update/flash.sh root@<the X6100> --flash --file <its file>",
                   lambda: _gui_pid(r.host) not in ("", pid0) and
                   int(_ssh_q(r.host, "wc -l < /mnt/base_update.log").strip() or 0) > n0, 3600, 5)
            if _boot_id(r.host) != boot0:
                raise Refused("x6100: the radio restarted (or switched off) over the write")
            log = _ssh(r, f"tail -n +{n0 + 1} /mnt/base_update.log; true")
            res["log_end"] = " ".join(log.splitlines()[-3:])[-200:]
            time.sleep(10)
            _relink(o, H.A, "the base write")
            s.confirm(f"GUI back in the same boot; log ends {res['log_end'][-80:]!r}")
        with o.step("x6100: the base's version and Settings > Info's Baseband") as s:
            base = _ssh(r, "cat /mnt/app_logs/start_trace.1.txt /mnt/app_logs/start_trace.txt 2>/dev/null | grep 'base: version' | tail -1; true").split(
                "base: version")[-1].strip()
            _settings(o, r, "Info")
            p = oa.shot(o, r, "settings info baseband x6100")
            txt = oa.ocr(p, box=PAGE_BOX, psm=6, scale=2).upper()
            _close_settings(r)
            res["base"] = base
            ver = (re.search(r"V\d\.\d\.\d+", base) or re.search(r"\S+", base or "?")).group(0)
            if oa.squash(ver) not in oa.squash(txt):
                raise Refused(f"x6100: the base says {base!r}, Settings > Info reads {' '.join(txt.split())[:120]!r}")
            s.confirm(f"Baseband {base}")
        return True, f"the owner's X6100 base write: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        _close_settings(r)
        oa.home_both(o)


# ---- sys-quick-qso: Log QSO (CW 1:2's F5, the remote's 'btn cw_log') into the day's log ----

def _day_adi(r):
    day = _ssh(r, "date -u +%Y%m%d").strip()
    return day, f"/mnt/field/logs/{day}.adi"


def _adif_recs(r, path):
    return oa._adif(r, path)


def _log_box(r, text, expect, secs=8):
    """Log QSO's box opened (the main screen's CW 1:2 > F5 button by its remote name) and given text and Enter"""
    r.take_control()
    t0 = time.time()
    r.send("btn cw_log")
    time.sleep(1.2)
    r.send(f"type {text}")
    return oa.wait_msg(r, t0, expect, secs)


def t_quick_qso(o):
    """On each radio, Log QSO (CW 1:2 > F5: the remote's 'btn cw_log' opens its box 'Call [sent [rcvd]]:') given
    'Q3TST 57 58' and Enter: 'QSO logged: Q3TST 57 58 ...', the day's /mnt/field/logs/<UTC day>.adi holds it with the
    radio's frequency, its mode, the time and both reports, the web's /field/logs/<day>.adi serves it; 'Q4TST' alone
    in USB logged 59 59, 'Q5TST' alone in CW 599 599. Not run when the day's log goes to Wavelog. The day's file put
    back byte for byte after (the test's QSOs gone)"""
    res = {}
    try:
        for n, r in _both(o):
            if "enabled=1" in _ssh(r, "cat /mnt/field/wavelog.conf 2>/dev/null; true"):
                raise Refused(f"{n}: its day's log goes to Wavelog: the test's QSOs would be uploaded, not logged")
        import orch_cable as oc
        o.both({"freq": 14200000, "mode": 2})
        for n, r in _both(o):
            out = res[n] = {}
            day, path = _day_adi(r)
            oc.classic(r)
            with oa.file_kept(r, path):
                with o.step(f"{n}: Log QSO 'Q3TST 57 58', then 'Q4TST' alone (USB: 59 59)") as s:
                    said = _log_box(r, "Q3TST 57 58", r"QSO logged: Q3TST 57 58")
                    said2 = _log_box(r, "Q4TST", r"QSO logged: Q4TST 59 59")
                    out["said"] = [said, said2]
                    s.confirm(f"{said!r}; {said2!r}")
                with o.step(f"{n}: the day's ADIF and the web's copy hold them, the frequency and mode the radio's") as s:
                    recs = {x.get("CALL"): x for x in _adif_recs(r, path)}
                    q3, q4 = recs.get("Q3TST"), recs.get("Q4TST")
                    if not q3 or not q4:
                        raise Refused(f"{n}: {path} holds {sorted(recs)[:8]}, not Q3TST and Q4TST")
                    f = float(q3.get("FREQ") or 0)
                    bad = []
                    if abs(f * 1e6 - 14200000) > 50:
                        bad.append(f"FREQ {q3.get('FREQ')}")
                    if (q3.get("RST_SENT"), q3.get("RST_RCVD")) != ("57", "58"):
                        bad.append(f"RST {q3.get('RST_SENT')}/{q3.get('RST_RCVD')}")
                    if (q4.get("RST_SENT"), q4.get("RST_RCVD")) != ("59", "59"):
                        bad.append(f"Q4TST's RST {q4.get('RST_SENT')}/{q4.get('RST_RCVD')}")
                    if not re.search(r"SSB|USB", f"{q3.get('MODE')} {q3.get('SUBMODE')}"):
                        bad.append(f"MODE {q3.get('MODE')}/{q3.get('SUBMODE')}")
                    if not q3.get("TIME_ON") or q3.get("QSO_DATE") != day:
                        bad.append(f"date/time {q3.get('QSO_DATE')} {q3.get('TIME_ON')}")
                    st, body = oa.http(r, f"/field/logs/{day}.adi")
                    if st != 200 or "Q3TST" not in body:
                        bad.append(f"the web's /field/logs/{day}.adi: {st}")
                    st, logs = oa.http_json(r, "/api/logs")
                    if st != 200 or not any(str(q.get("call", "")).upper() == "Q3TST"
                                            for q in (logs.get("qsos", []) if isinstance(logs, dict) else [])):
                        bad.append(f"the web Logs page (/api/logs {st}) lists no Q3TST")
                    if bad:
                        raise Refused(f"{n}: {bad}")
                    out["adif"] = {k: q3.get(k) for k in ("FREQ", "MODE", "RST_SENT", "RST_RCVD", "TIME_ON")}
                    s.confirm(str(out["adif"]))
                with o.step(f"{n}: in CW 'Q5TST' alone: 599 599") as s:
                    with bench.apart({"mode": bench.STEPPED}, f"quick QSO on {n}: its CW default report, the other "
                                                              f"radio waits in USB"):
                        bench.ensure(r, {"mode": 4})
                        try:
                            said = _log_box(r, "Q5TST", r"QSO logged: Q5TST 599 599")
                        finally:
                            bench.ensure(r, {"mode": 2})
                    out["cw"] = said
                    s.confirm(said)
        return True, f"the quick QSO log on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-quick-qso-spot: the call pre-filled from a DX cluster spot (a cluster of the bench's own, on the LAN) ----

class _FakeCluster:
    """A DX cluster on this computer for one radio: 'login: ', then its spots every 10 s as 'DX de' lines"""

    def __init__(self, spots):
        self.spots, self.logins, self.stop = spots, [], False
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", 0))
        self.srv.listen(4)
        self.srv.settimeout(1.0)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def lines(self):
        hhmm = time.strftime("%H%M", time.gmtime())
        return "".join(f"DX de Q1TST:     {khz:7.1f}  {call:<12} {note:<30} {hhmm}Z\r\n"
                       for khz, call, note in self.spots).encode()

    def _client(self, c):
        try:
            c.settimeout(1.0)
            c.sendall(b"Welcome to the bench's cluster\r\nlogin: ")
            buf, last = b"", 0.0
            while not self.stop:
                try:
                    d = c.recv(512)
                    if not d:
                        return
                    buf += d
                    if b"\n" in buf and not self.logins:
                        self.logins.append(buf.split(b"\n")[0].strip().decode(errors="replace"))
                except socket.timeout:
                    pass
                if self.logins and time.time() - last > 10:
                    c.sendall(self.lines())
                    last = time.time()
        except OSError:
            pass
        finally:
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


TEST_SPOT_CALLS = ("Q7TST", "Q5TST", "Q8TST", "Q9TST")


def _feed(r):
    """The radio's spot feed as the remote last sent it ('spots [...]': each {"f": Hz, "c": call, ...}, newest first,
    at most 80, its filters applied)"""
    with r.lock:
        lines = [t for _, t in list(r.lines) if t.startswith("spots [")]
    try:
        return json.loads(lines[-1][6:]) if lines else []
    except ValueError:
        return []


def _spot_plan(spots):
    """The bench cluster's spots placed where the radio's feed has no other call within 3 kHz, on 20 m's phone band,
    8 kHz apart: Q7TST (POTA), Q5TST (SOTA), Q8TST and Q9TST 400 Hz apart. The radio keeps the spots of the cluster
    it was on before (2026-11-28: on 14.285, a busy QRP calling frequency, the box opened empty: two calls within
    1 kHz, as the manual says it should)"""
    taken = [x.get("f", 0) / 1000.0 for x in spots if x.get("c") not in TEST_SPOT_CALLS]
    out, k = [], 14345.0
    while k >= 14150.0 and len(out) < 3:
        if all(abs(k - t) > 3.0 and abs(k + 0.4 - t) > 3.0 for t in taken) and all(abs(k - x) >= 8.0 for x in out):
            out.append(k)
        k -= 1.0
    if len(out) < 3:
        raise Refused(f"no three places on 14.150-14.345 without a spot within 3 kHz ({len(taken)} spots in the feed)")
    a, b, c = out
    return [(a, "Q7TST", "POTA US-0001"), (b, "Q5TST", "SOTA G/LD-001"), (c, "Q8TST", "CQ"), (c + 0.4, "Q9TST", "CQ")]


def _crowd(spots, khz, window=1.2):
    """The other calls of the feed within window kHz of khz"""
    return sorted({x.get("c") for x in spots if x.get("c") not in TEST_SPOT_CALLS and
                   abs(x.get("f", 0) / 1000.0 - khz) <= window})


def _spots_seen(r, calls, plan=None):
    """calls in the feed (at their planned place, when plan given)"""
    where = {c: k for k, c, _ in plan} if plan else {}
    got = set()
    for x in _feed(r):
        c = x.get("c")
        if c in calls and (c not in where or abs(x.get("f", 0) / 1000.0 - where[c]) < 0.05):
            got.add(c)
    return got


LOG_BOX = (104, 90, 696, 204)   # the Log QSO box's line (textarea_window near the top), above the waterfall's spot
                                # names, which the old read took in (a call on the waterfall read as the box's)


def _box_text(o, r, label):
    """The Log QSO box's text ('Call [sent [rcvd]]: ...'), read off a picture: the box alone"""
    p = oa.shot(o, r, label)
    return (oa.ocr(p, box=LOG_BOX, psm=6, scale=2) + "\n" + oa.ocr(p, box=LOG_BOX, psm=6, scale=2, stretch=True)).upper()


def _call_in(call, text):
    """call in the OCR text (squashed both: 5 read S, 0 read O; a Q read O)"""
    return oa.squash(call).replace("Q", "O") in oa.squash(text).replace("Q", "O")


def t_quick_qso_spot(o):
    """On each radio in turn, its DX cluster pointed at a cluster of the bench's own on this computer (the web
    Cluster page's API: a server added and used, the link on; cluster.conf put back after) that spots Q7TST with
    'POTA US-0001', Q5TST with 'SOTA G/LD-001' and Q8TST/Q9TST 400 Hz apart, each where the radio's feed has no
    other call within 3 kHz (_spot_plan: it keeps the spots of its own cluster), checked again once they are in the
    feed: on Q7TST's place in USB Log QSO's box opens with 'Q7TST' in it (the box's line read alone, not the waterfall's
    spot names), and logged as 'Q7TST 57 58' the day's ADIF has SIG POTA, SIG_INFO and POTA_REF US-0001; on Q5TST's
    'Q5TST' logged with SOTA_REF G/LD-001; 200 Hz above Q8TST (two calls within 1 kHz) the box opens empty. The day's
    log put back after (test calls only)"""
    res = {}
    me = None
    try:
        for n, r in _both(o):
            if "enabled=1" in _ssh(r, "cat /mnt/field/wavelog.conf 2>/dev/null; true"):
                raise Refused(f"{n}: its day's log goes to Wavelog: the test's QSOs would be uploaded, not logged")
        for n, r in _both(o):
            out = res[n] = {}
            me = _ssh(r, "echo ${SSH_CLIENT%% *}").strip()
            if not re.match(r"^\d+\.\d+\.\d+\.\d+$", me):
                raise Refused(f"{n}: this computer's address as the radio sees it not known")
            plan = _spot_plan(_feed(r))
            fake = _FakeCluster(plan)
            k_alone, k_sota, k_pair = plan[0][0], plan[1][0], plan[2][0]
            day, path = _day_adi(r)
            import orch_cable as oc
            oc.classic(r)
            try:
                with oa.file_kept(r, "/mnt/cluster.conf", path):
                    with o.step(f"{n}: its cluster on the bench's own (this computer, port {fake.port}): the spots in "
                                f"its feed") as s:
                        st, conf = oa.http_json(r, "/api/cluster")
                        if st != 200:
                            raise Refused(f"{n}: GET /api/cluster {st}")
                        st, ans = oa.http_json(r, "/api/cluster/servers", "POST",
                                               {"name": "benchtest", "host": me, "port": fake.port})
                        st2, conf = oa.http_json(r, "/api/cluster")
                        idx = next((i for i, x in enumerate(conf.get("servers", [])) if x.get("port") == fake.port),
                                   None)
                        if idx is None:
                            raise Refused(f"{n}: the bench's cluster not added ({st} {str(ans)[:80]})")
                        oa.http_json(r, f"/api/cluster/use/{idx}", "POST", {})
                        oa.http_json(r, "/api/cluster/link", "POST", {"enabled": True, "login": ""})
                        calls = list(TEST_SPOT_CALLS)
                        for attempt in range(2):
                            end = time.time() + 90
                            while time.time() < end and len(_spots_seen(r, calls, plan)) < len(calls):
                                time.sleep(2)
                            seen = _spots_seen(r, calls, plan)
                            out["login"], out["seen"] = fake.logins[:1], sorted(seen)
                            if not fake.logins:
                                raise Refused(f"{n}: the radio never logged in to the bench's cluster on {fake.port}")
                            if len(seen) < len(calls):
                                raise Refused(f"{n}: its spot feed shows {sorted(seen)} of {calls} at "
                                              f"{[x[0] for x in plan]} kHz (its filters?)")
                            crowd = {k: _crowd(_feed(r), k) for k in (k_alone, k_sota, k_pair)}
                            if not any(crowd.values()):
                                break
                            # another call there after all (a spot older than the feed's newest 80): placed again
                            o.st.ev(f"{n}: other spots by the bench's: {crowd}: placed again", "radio")
                            plan[:] = _spot_plan(_feed(r) + [{"f": int(x[0] * 1000), "c": "?"} for x in plan])
                            k_alone, k_sota, k_pair = plan[0][0], plan[1][0], plan[2][0]
                        else:
                            raise Refused(f"{n}: other calls within 1.2 kHz of the bench's spots twice: {crowd}")
                        out["places"] = [x[0] for x in plan]
                        s.confirm(f"logged in as {fake.logins[0]!r}; spots {sorted(seen)} at {out['places']} kHz, "
                                  f"no other call within 1.2 kHz")
                    with o.step(f"{n}: on Q7TST's spot the box says Q7TST; logged: POTA US-0001") as s:
                        o.both({"freq": int(round(k_alone * 1000)), "mode": 2})
                        time.sleep(1.5)
                        r.take_control()
                        r.send("btn cw_log")
                        time.sleep(1.5)
                        txt = _box_text(o, r, "log qso on a spot")
                        t0 = time.time()
                        r.send("type Q7TST 57 58")
                        said = oa.wait_msg(r, t0, r"QSO logged: Q7TST 57 58", 8)
                        recs = {x.get("CALL"): x for x in _adif_recs(r, path)}
                        q = recs.get("Q7TST") or {}
                        out["pota"] = {"box": _call_in("Q7TST", txt), "said": said,
                                       "adif": {k: q.get(k) for k in ("SIG", "SIG_INFO", "POTA_REF")}}
                        if not _call_in("Q7TST", txt):
                            raise Refused(f"{n}: the box on Q7TST's spot ({k_alone} kHz; other calls within 1.2 kHz: "
                                          f"{_crowd(_feed(r), k_alone)}) reads {' '.join(txt.split())[:100]!r}")
                        if (q.get("SIG"), q.get("SIG_INFO"), q.get("POTA_REF")) != ("POTA", "US-0001", "US-0001"):
                            raise Refused(f"{n}: Q7TST logged with {out['pota']['adif']}")
                        s.confirm(f"pre-filled; {said!r}; {out['pota']['adif']}")
                    with o.step(f"{n}: on Q5TST's spot: SOTA_REF G/LD-001") as s:
                        o.both({"freq": int(round(k_sota * 1000)), "mode": 2})
                        time.sleep(1.5)
                        t0 = time.time()
                        r.send("btn cw_log")
                        time.sleep(1.5)
                        txt = _box_text(o, r, "log qso on a summit")
                        r.send("type Q5TST")
                        oa.wait_msg(r, t0, r"QSO logged: Q5TST", 8)
                        q = {x.get("CALL"): x for x in _adif_recs(r, path)}.get("Q5TST") or {}
                        out["sota"] = {"box": _call_in("Q5TST", txt), "SOTA_REF": q.get("SOTA_REF")}
                        if not out["sota"]["box"] or q.get("SOTA_REF") != "G/LD-001":
                            raise Refused(f"{n}: on Q5TST's spot: box {out['sota']['box']}, SOTA_REF {q.get('SOTA_REF')}")
                        s.confirm(str(out["sota"]))
                    with o.step(f"{n}: between Q8TST and Q9TST (400 Hz apart): the box opens empty") as s:
                        o.both({"freq": int(round(k_pair * 1000)) + 200, "mode": 2})
                        time.sleep(1.5)
                        r.send("btn cw_log")
                        time.sleep(1.5)
                        txt = _box_text(o, r, "log qso on two spots")
                        t0 = time.time()
                        r.send("type Q6TST")
                        oa.wait_msg(r, t0, r"QSO logged: Q6TST", 8)
                        out["pair"] = {"Q8TST": _call_in("Q8TST", txt), "Q9TST": _call_in("Q9TST", txt)}
                        if out["pair"]["Q8TST"] or out["pair"]["Q9TST"]:
                            raise Refused(f"{n}: between two spots the box was pre-filled ({out['pair']})")
                        s.confirm("no call pre-filled")
            finally:
                fake.close()
                o.both({"freq": 14200000, "mode": 2})
        return True, f"spots pre-fill Log QSO and their references go into the ADIF on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-g90-build: the GSOC/G90 build on this computer ----

def t_g90_build(o):
    """tools/cross_x6200/check_g90.sh on this computer: the GUI with HW_BACKEND=g90 and BOARD_GSOC=ON compiled and
    linked with the X6200's sysroot, exit 0 ('GSOC/G90: built'); no radio touched (a real GSOC with a G90 is the
    owner's hardware)"""
    res = {}
    try:
        with o.step("check_g90.sh: the G90 backend and the GSOC's landscape paths build") as s:
            sh = os.path.join(TOP, "tools", "cross_x6200", "check_g90.sh")
            p = subprocess.run([sh], capture_output=True, text=True, timeout=3600, cwd=TOP)
            tail = (p.stdout + p.stderr).strip().splitlines()[-6:]
            res = {"rc": p.returncode, "tail": tail}
            if p.returncode != 0 or not any("GSOC/G90: built" in x for x in tail):
                raise Refused(f"check_g90.sh exit {p.returncode}: {' | '.join(tail)[-300:]}")
            s.confirm(tail[-1][:100])
        return True, f"the GSOC/G90 build passes: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return False, str(e), res


# ---- sys-update-ask-no (internet): Settings > Info > Update: Check, Install, the question answered No ----

def _upd_state(r):
    try:
        return oa.cfg(r, "upd_state")
    except Refused:
        return ""


def _answer_no(o, r):
    """The update question a test leaves up answered No (nothing applied): the MFK turned toward No, the last choice,
    where a turn stops (update_watch.c key_cb), then pressed. 2026-11-29: sys-update-ask-no failed in its judge step
    and left the X6200's question up, holding the keys through the next tests, Yes one turn away from a walk's MFK"""
    if _upd_state(r) != "asking":
        return
    try:
        r.take_control()
        r.send("knob mfk 3")
        time.sleep(0.8)
        r.send("key MFK 1")
        time.sleep(0.15)
        r.send("key MFK 0")
        end = time.time() + 8
        while time.time() < end and _upd_state(r) == "asking":
            time.sleep(0.5)
        o.st.ev(f"{r.name}: the update question left up by the test, answered No: upd_state {_upd_state(r)}",
                "bad" if _upd_state(r) == "asking" else "conf")
    except CATCH as e:
        o.st.ev(f"{r.name}: the update question left up, not answered No: {e}", "bad")


# update_watch.c's question box (landscape px): read on its own as well, the wide read mixing in the dimmed Settings
# page behind it (2026-11-29: the X6200's 'MD5' row not read in the wide box, read in this one)
QUESTION_BOX = (85, 100, 715, 380)


def _box_ocr(o, r, label):
    p = oa.shot(o, r, label)
    return p, (oa.ocr(p, box=(40, 20, 760, 470), psm=6, scale=2) + "\n" +
               oa.ocr(p, box=(40, 20, 760, 470), psm=6, scale=2, stretch=True) + "\n" +
               oa.ocr(p, box=QUESTION_BOX, psm=6, scale=3)).upper()


# Info's Update row (its button Check, Install once Check found a newer release), not Broadcast list's Update button
# nor the X6200's Daily base check
UPDATE_ROW = _row_like("UPDATE CHECK", "UPDATE INSTALL", without=("BROADCAST", "DAILY"))
INSTALL_ROW = _row_like("UPDATE INSTALL", without=("BROADCAST", "DAILY"))


def _ask_question(o, r, n):
    """Settings > Info > Update: Check, then (a newer release out) Install: the question box up. Its version, or None
    when there is no newer release. Check's answer waited for by check.json written again (the GUI's mv; its mtime by
    date -r: the radios have no stat, and the wait ran its whole minute, 2026-11-28); Install then pressed on the row
    whose button reads Install, the focus looked at first (it stays on the button: Check only relabels it)"""
    _settings(o, r, "Info")
    row, _ = _walk(o, r, UPDATE_ROW, 30, f"{n} update")
    if not INSTALL_ROW(row):
        c0 = _mtime(r, "/mnt/update/check.json")
        _mfk(r)
        end = time.time() + 60
        while time.time() < end and _mtime(r, "/mnt/update/check.json") == c0:
            time.sleep(2)
        if _mtime(r, "/mnt/update/check.json") == c0:
            p = oa.shot(o, r, f"{n} update check unanswered")
            raise Refused(f"{n}: Check pressed, check.json not written in 60 s (the page reads "
                          f"{' '.join(oa.ocr(p, box=PAGE_BOX, psm=6, scale=2).split())[:160]!r})")
        time.sleep(2)
        chk = json.loads(_ssh(r, "cat /mnt/update/check.json 2>/dev/null || echo {}") or "{}")
        if not chk.get("newer"):
            return None
        row, _ = _walk(o, r, INSTALL_ROW, 12, f"{n} install")
    ver = json.loads(_ssh(r, "cat /mnt/update/check.json")).get("latest")
    _mfk(r)
    end = time.time() + 600
    while time.time() < end:
        st = _upd_state(r)
        if st == "asking":
            return ver
        time.sleep(3)
    raise Refused(f"{n}: Install pressed, the question not up in 10 min (upd_state {_upd_state(r)!r})")


def t_update_ask_no(o):
    """On each radio, on the owner's internet word: Settings > Info > Update's Check (a newer release out), then
    Install: the bundle downloaded (~26-37 MB) and the question up (upd_state asking): 'UPDATE FROM GITHUB', 'Apply
    GoldCorpHF X?', its version, commit, MD5 (the bundle's own md5sum) and repository, 'Restart the radio when done'
    (ticked where the radio comes back by itself), the kernel and U-Boot tick boxes there exactly when bundle-info says
    the bundle's differ from the card's, unticked; the Sentry's page A opened under it and the MFK turned: the box keeps
    the keys (the dial does not move, the box the same, No still chosen); the MFK pressed with nothing chosen: No ('...
    not applied'), upd_state idle, the running version unchanged, the version marked asked (/mnt/update/announced) so
    the daily look does not ask again. /mnt/update's check, mark, progress and bundle put back after"""
    H.owner_gate("internet", "Settings > Info > Update asks GitHub and downloads the release's bundle (nothing applied)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _kept_mnt(r, ["/mnt/update/announced", "/mnt/update/check.json", "/mnt/update/.progress",
                               "/mnt/update/bundle.tar.gz"], "update_ask", move=("/mnt/update/bundle.tar.gz",)):
                run0 = json.loads(_ssh(r, "x6100-update status")).get("running")
                with o.step(f"{n}: Settings > Info > Update: Check, Install: the question up") as s:
                    ver = _ask_question(o, r, n)
                    if ver is None:
                        out["skipped"] = "no newer release than the one running: no question to ask"
                        s.confirm(out["skipped"])
                        _close_settings(r)
                        continue
                    out["version"] = ver
                    s.confirm(f"asking about {ver}")
                with o.step(f"{n}: the question: version, commit, MD5, repository, the tick boxes") as s:
                    p, txt = _box_ocr(o, r, "update question")
                    md5 = _ssh(r, "md5sum /mnt/update/bundle.tar.gz").split()[0]
                    bi = json.loads(_ssh(r, "x6100-update bundle-info /mnt/update/bundle.tar.gz").strip())
                    repo = _ssh(r, "cat /usr/share/x6100/update-repo").strip()
                    sq = oa.squash(txt)
                    miss = [w for w in ("UPDATE FROM GITHUB", f"APPLY GOLDCORPHF {ver}", "COMMIT", "MD5",
                                        "RESTART THE RADIO WHEN DONE", "YES, APPLY IT") if not oa.ocr_has(txt, w)]
                    if not any(oa.squash(md5[i:i + 8]) in sq for i in range(0, 25, 4)):
                        miss.append(f"the bundle's MD5 {md5[:12]}...")
                    if oa.squash(repo.split("/")[-1])[:12] not in sq:
                        miss.append(f"the repository {repo}")
                    kern, ub = oa.ocr_has(txt, "UPDATE THE KERNEL"), oa.ocr_has(txt, "BOOTLOADER")
                    out["box"] = {"kernel_box": kern, "uboot_box": ub, "bundle_info": {k: bi.get(k) for k in
                                                                                       ("kernel", "uboot")}}
                    if kern != bool(bi.get("kernel")) or ub != bool(bi.get("uboot")):
                        miss.append(f"tick boxes kernel {kern}/uboot {ub} against bundle-info {bi.get('kernel')}/"
                                    f"{bi.get('uboot')}")
                    if miss:
                        raise Refused(f"{n}: the question lacks {miss} ({' '.join(txt.split())[:200]!r})")
                    s.confirm(f"{ver}, MD5 {md5[:8]}, kernel box {kern}, U-Boot box {ub}")
                with o.step(f"{n}: page A opened under it, the MFK turned: the box keeps the keys") as s:
                    r.send("open sentry A")
                    time.sleep(2.5)
                    f0 = int(r.state.get("freq") or 0)
                    r.send("knob mfk 1")                # No is the last choice: a turn on the box moves nothing; on
                    time.sleep(1.5)                     # page A it would have moved the dial
                    oa.shot(o, r, "question over page A after a turn")
                    st = _upd_state(r)
                    out["keys"] = {"state": st, "dial_moved": int(r.state.get("freq") or 0) - f0}
                    if st != "asking" or int(r.state.get("freq") or 0) != f0:
                        raise Refused(f"{n}: after page A and an MFK turn: {out['keys']} (the box lost the keys)")
                    s.confirm(str(out["keys"]))
                with o.step(f"{n}: the MFK pressed: No; nothing applied, the version marked asked") as s:
                    t0 = time.time()
                    r.take_control()
                    r.send("key MFK 1")
                    time.sleep(0.15)
                    r.send("key MFK 0")
                    said = oa.wait_msg(r, t0, rf"GoldCorpHF {re.escape(ver)} not applied", 10)
                    st = _upd_state(r)
                    run1 = json.loads(_ssh(r, "x6100-update status")).get("running")
                    ann = _ssh(r, "cat /mnt/update/announced 2>/dev/null; true").strip()
                    out["no"] = {"said": said, "state": st, "running": run1, "announced": ann}
                    if st != "idle" or run1 != run0 or ann != ver:
                        raise Refused(f"{n}: after No: {out['no']}")
                    s.confirm(f"{said!r}; still {run1}; announced {ann}")
                _close_settings(r)
        return True, f"the update question asked and answered No on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _answer_no(o, r)
            _close_settings(r)
        oa.home_both(o)


@contextlib.contextmanager
def _kept_mnt(r, paths, tag, move=()):
    """r's files kept in /mnt/bench_backups/<tag>_<time> (copied, or moved for those in move: a big download), each put
    back after, or removed when it was not there before"""
    d = f"{BK}/{tag}_{time.strftime('%Y%m%d-%H%M%S')}"
    cmd = [f"mkdir -p {d}; : > {d}/had"]
    for i, p in enumerate(paths):
        op = "mv -f" if p in move else "cp -p"
        cmd.append(f"if [ -e '{p}' ]; then {op} '{p}' {d}/f{i} && echo {i} >> {d}/had; fi")
    _ssh(r, "\n".join(cmd), 120)
    try:
        yield d
    finally:
        back = [f"if grep -qx {i} {d}/had; then rm -f '{p}'; mv -f {d}/f{i} '{p}'; else rm -f '{p}'; fi"
                for i, p in enumerate(paths)]
        try:
            _ssh(r, "\n".join(back), 120)
        except CATCH:
            pass


# ---- sys-update-owner-yes (owner): the same question answered Yes by the owner ----

def t_update_owner_yes(o):
    """On each radio in turn the question brought up as sys-update-ask-no does (Settings > Info > Update > Install), the
    tick boxes left as offered (the kernel's and U-Boot's unticked, the restart ticked where the radio comes back by
    itself); the owner answers Yes at the radio: upd_state installing, the step-by-step box, then the radio restarts
    and comes back by itself (90 s X6200, 60 s X6100, 'restart (x6x00-reboot)' in the trace), x6100-update status
    running the new version, nothing written to the SD card (its boot journal as before), the settings as before"""
    H.owner_gate("hands", "an update applied by the owner's Yes in the update question (Settings > Info > Update)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            keys = ("callsign", "qth")
            vals0 = {k: oa.cfg(r, k) for k in keys}
            bj0 = _ssh(r, "md5sum /var/lib/x6100-update/boot-journal.json 2>/dev/null; true").split()[:1]
            boot0 = _boot_id(r.host)
            with o.step(f"{n}: the question up (Check, Install)") as s:
                ver = _ask_question(o, r, n)
                if ver is None:
                    out["skipped"] = "no newer release: nothing to apply"
                    s.confirm(out["skipped"])
                    _close_settings(r)
                    continue
                p, txt = _box_ocr(o, r, "update question for yes")
                out["restart_ticked"] = bool(re.search(r"\[\s*[XV]\s*\]\s*RESTART", txt))
                s.confirm(f"asking about {ver}; restart ticked {out['restart_ticked']}")
            with o.step(f"{n}: the owner's Yes: installed, the radio restarts and comes back by itself") as s, \
                    _planned(o, n, "the owner's update"):
                _owner(o, f"{n.upper()}: turn the MFK to 'Yes, apply it' and press it", lambda: _upd_state(r) ==
                       "installing" or not _gui_pid(r.host), 1800, 2)
                limit = 90 if n == H.B else 60
                t = {}

                def gone():
                    if not _boot_id(r.host) or (_boot_id(r.host) not in ("", boot0)):
                        t.setdefault("down", time.time())
                        return True
                    return False
                _owner(o, f"{n.upper()} installing: leave it on", gone, 600, 1)

                def back():
                    b = _boot_id(r.host)
                    return bool(b) and b != boot0
                _owner(o, f"{n.upper()} restarting", back, 600, 2)
                took = time.time() - t["down"]
                time.sleep(15)
                _relink(o, n, "the update's restart")
                st = json.loads(_ssh(r, "x6100-update status"))
                trace = _trace_text(r)
                bj1 = _ssh(r, "md5sum /var/lib/x6100-update/boot-journal.json 2>/dev/null; true").split()[:1]
                vals1 = {k: oa.cfg(r, k) for k in keys}
                out.update({"took_s": round(took), "running": st.get("running"), "card_untouched": bj0 == bj1,
                            "settings_same": vals0 == vals1})
                bad = []
                if st.get("running") != ver:
                    bad.append(f"running {st.get('running')}, not {ver}")
                if took > limit + 15:
                    bad.append(f"back {took:.0f} s after it went (within {limit} s wanted)")
                if "restart (x6x00-reboot)" not in trace:
                    bad.append("no 'restart (x6x00-reboot)' in the trace")
                if bj0 != bj1:
                    bad.append("the SD card's boot journal changed with its tick boxes unticked")
                if vals0 != vals1:
                    bad.append("the settings changed")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(f"{ver} running, back in {took:.0f} s, card untouched, settings kept")
        return True, f"the owner's Yes applied the update on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _answer_no(o, r)            # a question still up when the test ends (unanswered, timed out): No
            _close_settings(r)
        oa.home_both(o)


# ---- sys-owner-card-install (owner): install --kernel --uboot by SSH, the power-on box, its restart ----

PY_BOOT_LS = r'''
import importlib.machinery, importlib.util, os
spec = importlib.util.spec_from_loader("upd", importlib.machinery.SourceFileLoader("upd", "/usr/sbin/x6100-update"))
u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
d = u.boot_mount(ro=True)
try:
    print("BOOT " + " ".join(sorted(os.listdir(d))))
finally:
    u.boot_umount()
'''


def _card_state(r):
    """The SD card's kernel and U-Boot as the radio sees them now (read only)"""
    j = _py(r, "import json\ntry:\n j=json.load(open('/var/lib/x6100-update/boot-journal.json'))\nexcept Exception: "
               "j={}\nprint('J '+json.dumps({'state':j.get('state'),'started':j.get('started'),'uboot':j.get('uboot'),"
               "'after':j.get('card_after'),'kernel':bool(j.get('kernel'))}))\n")
    jj = json.loads(re.search(r"^J (.*)$", j, re.M).group(1))
    return {"journal": jj, "uname": _ssh(r, "uname -v").strip(), "release": _ssh(r, "uname -r").strip(),
            "uboot_sha": _ssh(r, "dd if=/dev/mmcblk0 bs=1k skip=8 count=1016 2>/dev/null | sha256sum").split()[0],
            "prev_sha": (_ssh(r, "sha256sum /var/lib/x6100-update/uboot-prev.bin 2>/dev/null; true").split() or [""])[0],
            "modules": _ssh(r, "ls /lib/modules").split(),
            "poweron": _ssh(r, "cat /var/lib/x6100-update/poweron.json 2>/dev/null; true").strip()}


def t_owner_card_install(o):
    """On each radio in turn the owner installs by SSH, without --reboot: `x6100-update install <this version's
    bundle> --kernel --uboot --force` (--force: the card's parts written even where the card has them). The test then
    sees: the boot journal a new 'done' install, its kernel files each done with the old kept (zImage.prev and the
    others beside them on the boot partition, read mounted read-only), /lib/modules at most three folders with the
    running one; U-Boot 'written' (the card's area reads as the journal's new SHA-256, uboot-prev.bin as its prev) or
    'same' when the bundle's is the card's; poweron.json with this boot; the GUI's restart box ('UPDATE: RESTART
    NEEDED', upd_state restart; the bench's no-check kept aside meanwhile); DFN closes it and the next GUI start asks
    again; the owner's MFK press restarts the radio, back by itself, poweron.json gone. Then the owner runs it once
    more without --force: 'the kernel on the SD card is the bundle's already', the boot journal unchanged"""
    H.owner_gate("hands", "x6100-update install --kernel --uboot --force by SSH, then its restart, by the owner")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            c0 = _card_state(r)
            boot0 = _boot_id(r.host)
            with o.step(f"{n}: the owner's install --kernel --uboot --force: the card's parts written") as s, \
                    _planned(o, n, "the owner's install"):
                _owner(o, f"{n.upper()}: ssh: x6100-update install <this version's bundle> --kernel --uboot --force",
                       lambda: (lambda c: c["journal"].get("started") != c0["journal"].get("started") and
                                c["journal"].get("state") == "done")(_card_state(r)), 3600, 10)
                time.sleep(10)
                _relink(o, n, "the install's GUI restart")
                c1 = _card_state(r)
                bootls = re.search(r"^BOOT (.*)$", _py(r, PY_BOOT_LS), re.M)
                files = (bootls.group(1) if bootls else "").split()
                ub = c1["journal"].get("uboot") or {}
                out["install"] = {"uboot": ub.get("state"), "boot_files": files, "modules": c1["modules"],
                                  "poweron": bool(c1["poweron"])}
                bad = []
                if not {"zImage.prev", "boot.scr.prev"} <= set(files) or not any(f.endswith(".dtb.prev") for f in files):
                    bad.append(f"the boot partition holds {files} (the old set kept as .prev wanted)")
                if len(c1["modules"]) > 3 or c1["release"] not in c1["modules"]:
                    bad.append(f"/lib/modules {c1['modules']}")
                if ub.get("state") == "written":
                    if c1["uboot_sha"] != ub.get("new_sha") or c1["prev_sha"] != ub.get("prev_sha"):
                        bad.append("U-Boot written, but the card's area or uboot-prev.bin is not the journal's")
                elif ub.get("state") != "same":
                    bad.append(f"U-Boot {ub.get('state')!r}")
                if boot0 not in c1["poweron"]:
                    bad.append(f"poweron.json {c1['poweron'][:80]!r}")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(str(out["install"]))
            with _kept_mnt(r, ["/mnt/update/no-check"], "no_check_aside", move=("/mnt/update/no-check",)):
                with o.step(f"{n}: the restart box at the GUI's start; DFN closes it; asked again at the next start") \
                        as s:
                    _restart(o, n, "the power-on box: a GUI start", "true")
                    end = time.time() + 25
                    while time.time() < end and _upd_state(r) != "restart":
                        time.sleep(1)
                    p, txt = _box_ocr(o, r, "restart box")
                    if _upd_state(r) != "restart" or not oa.ocr_has(txt, "RESTART NEEDED"):
                        raise Refused(f"{n}: no restart box (upd_state {_upd_state(r)!r}, {' '.join(txt.split())[:100]!r})")
                    bench.tap(r, "DFN")
                    time.sleep(1.5)
                    if _upd_state(r) == "restart":
                        raise Refused(f"{n}: DFN did not close the restart box")
                    _restart(o, n, "the power-on box: asked again", "true")
                    end = time.time() + 25
                    while time.time() < end and _upd_state(r) != "restart":
                        time.sleep(1)
                    if _upd_state(r) != "restart":
                        raise Refused(f"{n}: the restart box not asked again at the next start")
                    s.confirm("shown, closed by DFN, back at the next start")
                with o.step(f"{n}: the owner's MFK press: the radio restarts and comes back by itself") as s, \
                        _planned(o, n, "the owner's restart from the box"):
                    took = _restart_watch(o, n, boot0, f"{n.upper()}: press the MFK on the restart box", 1800)
                    limit = 90 if n == H.B else 60
                    time.sleep(10)
                    _relink(o, n, "the restart box's restart")
                    c2 = _card_state(r)
                    out["restart"] = {"took_s": round(took), "poweron": c2["poweron"][:60], "release": c2["release"]}
                    if took > limit + 15 or c2["poweron"] or "restart (x6x00-reboot)" not in _trace_text(r):
                        raise Refused(f"{n}: after the box's restart: {out['restart']}")
                    s.confirm(str(out["restart"]))
            with o.step(f"{n}: the owner's same install without --force: 'is the bundle's already', the card left") as s:
                j0 = _card_state(r)["journal"]
                pid0 = _gui_pid(r.host)
                with _planned(o, n, "the owner's second install"):
                    _owner(o, f"{n.upper()}: ssh: the same x6100-update install ... --kernel (no --force)",
                           lambda: _gui_pid(r.host) not in ("", pid0), 1800, 5)
                    time.sleep(10)
                    _relink(o, n, "the second install")
                j1 = _card_state(r)["journal"]
                out["second"] = {"journal_same": j0 == j1}
                if j0 != j1:
                    raise Refused(f"{n}: the second install changed the boot journal ({j0} -> {j1})")
                s.confirm("the card's parts left as they were")
        return True, f"the card's kernel and U-Boot install, its box and restart on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-owner-boot-rollback (owner) ----

def t_owner_boot_rollback(o):
    """On each radio in turn the owner puts the previous kernel and U-Boot back (the web Update page's 'Put the
    previous kernel and U-Boot back', or `x6100-update boot-rollback`) and restarts the radio (x6x00-reboot, or the
    restart box's MFK): the boot journal 'rolled back', poweron.json named it until the restart; after it the kernel
    running is the journal's card_before and the card's U-Boot area reads as uboot-prev.bin did"""
    H.owner_gate("hands", "the previous kernel and U-Boot put back on the SD card by the owner, then a restart")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            j = json.loads(re.search(r"^J (.*)$", _py(r, "import json\ntry:\n j=json.load(open("
                                                         "'/var/lib/x6100-update/boot-journal.json'))\nexcept "
                                                         "Exception: j={}\nprint('J '+json.dumps(j.get('state') and "
                                                         "{'state':j['state'],'before':j.get('card_before'),"
                                                         "'uboot':(j.get('uboot') or {}).get('state')} or {}))\n"),
                                     re.M).group(1))
            if j.get("state") != "done":
                raise Refused(f"{n}: no kernel or U-Boot install to go back from (journal {j})")
            prev = (_ssh(r, "sha256sum /var/lib/x6100-update/uboot-prev.bin 2>/dev/null; true").split() or [""])[0]
            if j.get("uboot") != "written":
                prev = ""                       # U-Boot left as it was by that install: nothing of it to put back
            boot0 = _boot_id(r.host)
            with o.step(f"{n}: the owner's boot-rollback and restart") as s, _planned(o, n, "the owner's boot-rollback"):
                _owner(o, f"{n.upper()}: web Update > Put the previous kernel and U-Boot back (or ssh: "
                          f"x6100-update boot-rollback)",
                       lambda: "rolled back" in _ssh_q(r.host, "cat /var/lib/x6100-update/boot-journal.json"), 1800, 5)
                pon = _ssh(r, "cat /var/lib/x6100-update/poweron.json 2>/dev/null; true")
                took = _restart_watch(o, n, boot0, f"{n.upper()}: now restart it (x6x00-reboot, or the box's MFK)", 1800)
                time.sleep(10)
                _relink(o, n, "the boot-rollback's restart")
                rel = _ssh(r, "uname -r").strip()
                ub = _ssh(r, "dd if=/dev/mmcblk0 bs=1k skip=8 count=1016 2>/dev/null | sha256sum").split()[0]
                out.update({"poweron_said": "from before" in pon, "release": rel, "before": j.get("before"),
                            "uboot_is_prev": bool(prev) and ub == prev, "took_s": round(took)})
                if "from before" not in pon or (j.get("before") and rel != j["before"]) or (prev and ub != prev):
                    raise Refused(f"{n}: after the boot-rollback: {out}")
                s.confirm(str(out))
        return True, f"the previous kernel and U-Boot back on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-owner-power-cut (owner): the card's parts written when the power went ----

def t_owner_power_cut(o):
    """On one radio (the owner's choice: the first whose boot journal changes) the owner runs `x6100-update install
    <bundle> --kernel --uboot --force` and cuts the power while it says it writes the kernel (its .progress 'kernel'),
    then switches the radio on: the next start's boot-check put everything back: the boot journal 'rolled back', the
    kernel running the one before, the card's U-Boot area as before"""
    H.owner_gate("hands", "the power cut by the owner while the SD card's kernel is written")
    res = {}
    try:
        c0 = {n: _card_state(r) for n, r in _both(o)}
        boots = {n: _boot_id(r.host) for n, r in _both(o)}
        which = {}

        def cut():
            for n, r in _both(o):
                if "kernel" in _ssh_q(r.host, "cat /mnt/update/.progress", 8):
                    which.setdefault("n", n)
            return bool(which) and not _boot_id(o.r[which["n"]].host)
        with o.step("the owner's install and power cut, then the radio switched on") as s:
            for n in o.r:
                o.planned[n] = "planned: the owner's power cut"
            o.changing += 1
            try:
                _owner(o, "ssh: x6100-update install <bundle> --kernel --uboot --force, cut the power while it writes "
                          "the kernel", cut, 3600, 0.5)
                n = which["n"]
                r = o.r[n]
                _owner(o, f"{n.upper()}: switch it on again", lambda: _boot_id(r.host) not in ("", boots[n]), 3600, 5)
                time.sleep(20)
                _relink(o, n, "the power cut")
            finally:
                o.changing -= 1
                for x in o.r:
                    o.planned.pop(x, None)
            c1 = _card_state(r)
            res[n] = {"journal": c1["journal"].get("state"), "uname_same": c1["uname"] == c0[n]["uname"],
                      "uboot_same": c1["uboot_sha"] == c0[n]["uboot_sha"]}
            if c1["journal"].get("state") != "rolled back" or c1["uname"] != c0[n]["uname"] or \
                    c1["uboot_sha"] != c0[n]["uboot_sha"]:
                raise Refused(f"{n}: after the power cut: {res[n]}")
            s.confirm(str(res[n]))
        return True, f"the cut install undone at the next start: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-owner-reboot (owner): x6x00-reboot ----

def t_owner_reboot(o):
    """On each radio in turn the owner types `x6x00-reboot` over SSH: the radio restarts without switching off, SSH
    answers again within 90 s (X6200) / 60 s (X6100), a new GUI, WiFi back; the trace's last lines before the new boot
    say 'restart (x6x00-reboot): ... the base kept on, no s' (X6200) or '... kexec into the SD card's kernel' (X6100,
    with app_logs/dmesg_before_kexec.txt and a new dmesg_kexec.txt); and the new boot's block complete (every init
    script's start and end, 'init scripts done')"""
    H.owner_gate("hands", "x6x00-reboot typed by the owner on each radio")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            boot0, pid0 = _boot_id(r.host), _gui_pid(r.host)
            with o.step(f"{n}: the owner's x6x00-reboot: back by itself") as s, _planned(o, n, "the owner's x6x00-reboot"):
                took = _restart_watch(o, n, boot0, f"{n.upper()}: ssh: x6x00-reboot", 1800)
                limit = 90 if n == H.B else 60
                time.sleep(15)
                _relink(o, n, "x6x00-reboot")
                out["took_s"] = round(took)
                if took > limit + 10:
                    raise Refused(f"{n}: SSH answered {took:.0f} s after it went (within {limit} s wanted)")
                s.confirm(f"back in {took:.0f} s")
            with o.step(f"{n}: the trace's restart lines, the new boot's block") as s:
                text = _trace_text(r).splitlines()
                block, line, rotated = _boot_block(r)
                i = text.index(line) if line in text else len(text)
                before = "\n".join(text[max(0, i - 60):i])
                want = "the base kept on, no s" if n == H.B else "kexec into the SD card's kernel"
                bad = []
                if "restart (x6x00-reboot)" not in before or want not in before:
                    bad.append(f"no 'restart (x6x00-reboot) ... {want}' before the new boot")
                if rotated:
                    bad.append(rotated)
                else:
                    miss, _ = _block_missing(r, block)
                    if miss:
                        bad.append(f"the new boot's block lacks {miss[:6]}")
                if n == H.A:
                    kx = _mtime(r, "/mnt/app_logs/dmesg_kexec.txt")      # BusyBox: no stat
                    if not kx or kx < _btime(r) - 5:
                        bad.append("no new app_logs/dmesg_kexec.txt")
                if _gui_pid(r.host) in ("", pid0):
                    bad.append("no new GUI")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(f"'{want}' traced; the new boot complete")
        return True, f"x6x00-reboot brought both back by themselves: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-owner-poweroff (owner): the X6200's shutdown ends with 's' ----

def t_owner_poweroff(o):
    """The owner types `poweroff` on the X6200 over SSH: it goes and stays off (no answer for two minutes: its base
    cut the power) until the owner presses POWER; the trace then says 'the base's power off: DATA unmounted, the
    system read-only, then s to the base' before the new boot"""
    H.owner_gate("hands", "the X6200 switched off by the owner's poweroff, then on by its POWER key")
    r = o.r[H.B]
    res = {}
    try:
        boot0 = _boot_id(r.host)
        with o.step("x6200: poweroff: off and staying off, then on by POWER") as s, _planned(o, H.B, "the owner's poweroff"):
            _owner(o, "X6200: ssh: poweroff (then wait)", lambda: not _boot_id(r.host), 1800, 1)
            t0 = time.time()
            while time.time() - t0 < 120:
                if _boot_id(r.host):
                    raise Refused("x6200: it answered again within two minutes of the poweroff: not off")
                time.sleep(5)
            _owner(o, "X6200: press its POWER key", lambda: _boot_id(r.host) not in ("", boot0), 3600, 5)
            time.sleep(15)
            _relink(o, H.B, "the poweroff")
            text = _trace_text(r).splitlines()
            _, line, _ = _boot_block(r)
            i = text.index(line) if line in text else len(text)
            before = "\n".join(text[max(0, i - 60):i])
            res["traced"] = "the base's power off" in before and "then s to the base" in before
            if not res["traced"]:
                raise Refused("x6200: no 'the base's power off ... then s to the base' before the new boot")
            s.confirm("off two minutes and more; 'the base's power off ... s to the base' traced")
        return True, f"the X6200's poweroff ended with s: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-wr12-bypass: the WR12 put back in bypass when the GUI ends ----

def t_wr12_bypass(o):
    """The X6200 with a WR12 on its HOST port (STM 0483:5740): WR12 on and the dial in its range (145.500 NFM, declared
    apart: the X6100 stays on 14.200), /tmp/wr12-out marks it out of bypass; the GUI killed (kill -9, planned): the
    start loop's log says 'x6100-wr12-bypass: ttyACMn: AT+BYPASS=1 sent'; the same mark again, `S95gui restart`: its
    syslog line says the bypass too. Without a WR12 on the HOST port it is NOT RUN (the bench has none: the owner's
    to plug one in), never a fail: the refusal raised before anything is touched"""
    r = o.r[H.B]
    res = {}
    tty = _ssh(r, "for t in /sys/class/tty/ttyACM*; do u=$t/device/..; [ \"$(cat $u/idVendor 2>/dev/null):"
                  "$(cat $u/idProduct 2>/dev/null)\" = 0483:5740 ] && echo ${t##*/}; done; true").split()
    if not tty:
        raise Refused("needs the owner's word: a WR12 on the X6200's HOST port (USB 0483:5740: none plugged in)")
    try:
        w0 = oa.cfg(r, "wr12")
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED}, "wr12-bypass: the X6200 on 145.500 through its "
                                                                         "WR12, the X6100 waits on 14.200"):
            try:
                with o.step(f"x6200: WR12 on ({tty[0]}), 145.500 NFM: out of bypass") as s:
                    bench.cfg_set(r, "wr12", 1)
                    o.changing += 1
                    try:
                        bench.ensure(r, {"freq": 145500000, "mode": 7})
                    finally:
                        o.changing -= 1
                    end = time.time() + 15
                    while time.time() < end and "OUT" not in _ssh(r, "[ -e /tmp/wr12-out ] && echo OUT; true"):
                        time.sleep(1)
                    if "OUT" not in _ssh(r, "[ -e /tmp/wr12-out ] && echo OUT; true"):
                        raise Refused("x6200: the WR12 never marked out of bypass (/tmp/wr12-out)")
                    s.confirm("/tmp/wr12-out made")
                with o.step("x6200: the GUI killed: the start loop puts the WR12 back in bypass") as s, \
                        _planned(o, H.B, "the GUI killed on purpose (WR12 bypass)"):
                    n0 = int(_ssh(r, "wc -l < /tmp/x6100_log.txt").strip() or 0)
                    _ssh(r, "kill -9 $(pidof x6100_gui)")
                    time.sleep(12)
                    _relink(o, H.B, "the GUI killed")
                    log = _ssh(r, "cat /tmp/x6100_log.txt; ls -t /mnt/app_logs/x6100_log_* | head -1 | xargs tail -5")
                    res["kill"] = re.findall(r"x6100-wr12-bypass: ttyACM\d+: [^\n]*", log)[-1:]
                    if not any("AT+BYPASS=1 sent" in x for x in res["kill"]):
                        raise Refused(f"x6200: after the kill no 'AT+BYPASS=1 sent' in the logs ({res['kill']}, {n0})")
                    s.confirm(res["kill"][0])
                with o.step("x6200: out of bypass again, S95gui restart: its syslog says the bypass") as s:
                    bench.ensure(r, {"freq": 145500000, "mode": 7})
                    time.sleep(3)
                    _restart(o, H.B, "S95gui restart with the WR12 out", "true")
                    msgs = _ssh(r, "grep 'S95gui' /var/log/messages | grep wr12-bypass | tail -2; true")
                    res["restart"] = msgs.strip()[-160:]
                    if "AT+BYPASS=1" not in msgs:
                        raise Refused(f"x6200: S95gui's restart logged no bypass ({res['restart']!r})")
                    s.confirm(res["restart"][-80:])
            finally:
                o.changing += 1
                try:
                    bench.ensure(r, {"freq": 14200000, "mode": 2})
                    bench.cfg_set(r, "wr12", w0)
                finally:
                    o.changing -= 1
        return True, f"the WR12 put back in bypass after a kill and a restart: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-js8-wf-still: the main screen's waterfall stands still while JS8 is open ----

def _spectrum_frames(r, secs):
    """The panel's spectrum frames (binary 0xFFFF) seen in secs: (their count, distinct payloads)"""
    seqs, bodies = set(), set()
    end = time.time() + secs
    while time.time() < end:
        b = r.r.binary_last
        if len(b) > 16 and b[:2] == b"\xff\xff":
            seqs.add(b[12:16])
            bodies.add(hash(b[16:]))
        time.sleep(0.03)
    return len(seqs), len(bodies)


WF_BOX = (140, 240, 790, 404)   # the classic screen's waterfall (landscape px; under the spectrum, or from 153 with it
                                # off): its top's spot names, the knob lines' corner and the 3D floor's labels left out


def _wf_rows(path):
    import numpy as np
    from PIL import Image
    return np.asarray(Image.open(path).convert("L").crop(WF_BOX), dtype=np.float32)


def _wf_shift(a, b):
    """How far picture b's waterfall rows have moved from picture a's (+: down, the newest row on top): (rows, how
    well they match there: the difference there over the typical one, a match under 0.6)"""
    import numpy as np
    h = a.shape[0]
    most = h - 24
    ds = []
    for sh in range(-most, most + 1):
        d = np.abs(b[sh:] - a[:h - sh]).mean() if sh >= 0 else np.abs(b[:h + sh] - a[-sh:]).mean()
        ds.append((float(d), sh))
    best = min(ds)
    typical = float(np.median([d for d, _ in ds]))
    return best[1], (best[0] / typical if typical > 0 else 1.0)


class _Look(Exception):
    """What the pictures cannot settle: the test a LOOK, its pictures kept"""


def _shot_at(o, r, label):
    """A picture and the moment it shows (the middle of its taking)"""
    t0 = time.time()
    p = oa.shot(o, r, label)
    return p, (t0 + time.time()) / 2


def _wf_count(r):
    """The rows the GUI has given its main waterfall (the remote's cfg? wf_rows, from 2026-11-29); None from an older
    GUI: the test judges pictures then"""
    try:
        return int(oa.cfg(r, "wf_rows"))
    except (Refused, ValueError, TypeError):
        return None


def _js8_wf_by_count(o, r, n, out):
    """The judge by the GUI's own count of the main waterfall's rows (the pictures could not settle it on a quiet band:
    the X6200's near-empty waterfall matched itself as well 80 rows on as anywhere, 2026-11-29): rows while JS8 is
    closed; none from a second after JS8 opens (main_dsp rests it) until it closes, 12 s; rows again after"""
    with o.step(f"{n}: the main waterfall's rows counted, JS8 closed") as s:
        c0 = _wf_count(r)
        time.sleep(2.0)
        c1 = _wf_count(r)
        out["closed_rows_2s"] = c1 - c0
        if c1 - c0 < 2:
            raise Refused(f"{n}: the main waterfall got {c1 - c0} rows in 2 s with JS8 closed")
        s.confirm(f"{c1 - c0} rows in 2 s")
    with o.step(f"{n}: JS8 open: its own waterfall moves, the main one gets no rows; closed: rows again") as s:
        r.take_control()
        r.send(f"open {JS8_ACTION}")
        r.wait("the JS8 window", lambda: oa.win(r).upper().startswith("JS8"), 12)
        a = oa.shot(o, r, "js8 waterfall a")
        time.sleep(1.0)
        k0 = _wf_count(r)
        time.sleep(1.0)
        b = oa.shot(o, r, "js8 waterfall b")
        own = _diff(a, b, (12, 150, 790, 200), thr=20) if a and b else 0
        time.sleep(10.0)
        k1 = _wf_count(r)
        r.send("close")
        r.wait("JS8 closed", lambda: not oa.win(r).upper().startswith("JS8"), 8)
        # rows again once the base sends frames: closing puts the band and mode back, and the base retuning pauses
        # its spectrum a few seconds (11-29: none in the first 2.5 s on the X6100)
        t_close, k2 = time.time(), k1
        while time.time() - t_close < 10 and k2 - k1 < 2:
            time.sleep(0.5)
            k2 = _wf_count(r)
        out["js8"] = {"js8_moves": round(own, 3), "rows_open_11s": k1 - k0, "rows_after": k2 - k1,
                      "after_s": round(time.time() - t_close, 1)}
        if own < 0.01:
            raise Refused(f"{n}: JS8's own waterfall did not move ({own:.1%})")
        if k1 - k0 > 1:
            raise Refused(f"{n}: the main waterfall got {k1 - k0} rows in 11 s under JS8")
        if k2 - k1 < 2:
            raise Refused(f"{n}: the main waterfall got {k2 - k1} rows in the 10 s after JS8 closed")
        s.confirm(str(out["js8"]))


def t_js8_wf_still(o):
    """Each radio on its classic screen (its waterfall in 2D for the test, wf_3d put back after), both on 14.078 USB-D:
    the waterfall's own scroll measured (two pictures: how many rows it moved, rows a second); a picture, JS8 opened
    over it (APP 111), kept open long enough for a running waterfall to scroll its whole height 2.5 times over (12-45
    s), JS8's own waterfall moving meanwhile; JS8 closed and a picture at once: its rows are the first picture's moved
    only by what the seconds outside JS8 scroll (the waterfall stood still under JS8: js8_window.c main_dsp), not
    gone. The remote's spectrum frames are the browser's copy, which goes on by design under JS8 (dsp.cpp frame_out
    copies it before the waterfall's switch): counted, not judged (2026-11-28: the first version judged them)"""
    import orch_cable as oc
    import suite_cover_b as cb
    res = {}
    kept = contextlib.ExitStack()
    try:
        H.test_calls(o)
        o.both({"freq": 14078000, "mode": 3})
        with o.step("both: the classic screen, its waterfall in 2D, on 14.078 USB-D") as s:
            for n, r in _both(o):
                oc.classic(r)
                kept.enter_context(oa.cfg_kept(r, {"wf_3d": 0}))
            o.both({"freq": 14078000, "mode": 3})
            o.both({"pwr": H.W})
            time.sleep(3.0)
            s.confirm("classic, 2D, 14.078 USB-D")
        for n, r in _both(o):
            out = res[n] = {}
            if _wf_count(r) is not None:
                _js8_wf_by_count(o, r, n, out)
                continue
            with o.step(f"{n}: the main waterfall's own scroll, JS8 closed") as s:
                pa, ta = _shot_at(o, r, "main waterfall a")
                pb, tb = _shot_at(o, r, "main waterfall b")
                if not pa or not pb:
                    raise Refused(f"{n}: no pictures")
                wa = _wf_rows(pa)
                sh, q = _wf_shift(wa, _wf_rows(pb))
                rate = abs(sh) / max(0.2, tb - ta)
                out["scroll"] = {"rows": sh, "match": round(q, 2), "rows_s": round(rate, 1),
                                 "texture": round(float(wa.std()), 1)}
                if q > 0.6 or sh == 0 or wa.std() < 2.0:
                    raise _Look(f"{n}: the main waterfall's scroll not measurable (moved {sh} rows in {tb - ta:.1f} s, "
                                f"match {q:.2f}, texture {wa.std():.1f}): look at the pictures")
                way = 1 if sh > 0 else -1
                s.confirm(f"{rate:.1f} rows/s ({sh} rows in {tb - ta:.1f} s, match {q:.2f})")
            with o.step(f"{n}: JS8 open: its own waterfall moves; closed: the main one's rows as before it opened") as s:
                height = WF_BOX[3] - WF_BOX[1]
                hold = min(45.0, max(12.0, 2.5 * height / rate))
                p0, t0 = _shot_at(o, r, "main waterfall before JS8")
                r.take_control()
                r.send(f"open {JS8_ACTION}")
                r.wait("the JS8 window", lambda: oa.win(r).upper().startswith("JS8"), 12)
                t_open = time.time()
                a = oa.shot(o, r, "js8 waterfall a")
                time.sleep(2.0)
                b = oa.shot(o, r, "js8 waterfall b")
                own = _diff(a, b, (12, 150, 790, 200), thr=20) if a and b else 0
                frames = _spectrum_frames(r, 2.0)
                while time.time() < t0 + hold:
                    time.sleep(0.5)
                t_close = time.time()
                r.send("close")
                r.wait("JS8 closed", lambda: not oa.win(r).upper().startswith("JS8"), 8)
                try:
                    r.wait("the classic screen again", lambda: cb.on_classic(r), 3)
                except Refused:
                    oc.classic(r)               # back on the Sentry instead: its time counts as the waterfall's
                p1, t1 = _shot_at(o, r, "main waterfall after JS8")
                ran = (t_open - t0) + (t1 - t_close) + 1.0          # the most the waterfall may have run
                sh1, q1 = _wf_shift(_wf_rows(p0), _wf_rows(p1))
                w1 = _wf_rows(p1)
                out["js8"] = {"js8_moves": round(own, 3), "browser_frames": frames, "open_s": round(t_close - t_open, 1),
                              "rows": sh1, "match": round(q1, 2), "still_rows_max": round(rate * ran),
                              "run_on_rows": round(rate * (t1 - t0))}
                if own < 0.01:
                    raise Refused(f"{n}: JS8's own waterfall did not move ({own:.1%})")
                if q1 <= 0.6 and -5 <= way * sh1 <= rate * ran * 1.3 + 12:
                    s.confirm(f"moved {sh1} rows over {t1 - t0:.0f} s (at most {rate * ran:.0f} outside JS8; "
                              f"{rate * (t1 - t0):.0f} had it run on); JS8's own moved {own:.0%}")
                    continue
                if w1.std() < 0.5 * float(wa.std()):
                    raise _Look(f"{n}: the main waterfall looks cleared after JS8 (texture {w1.std():.1f} against "
                                f"{wa.std():.1f}): look at the pictures")
                raise Refused(f"{n}: the main waterfall ran on under JS8: after {t1 - t0:.0f} s its rows match the "
                              f"picture before JS8 nowhere near the {rate * ran:.0f} rows the time outside JS8 "
                              f"scrolls (best {sh1} rows, match {q1:.2f})")
        return True, f"the main waterfall stands still under JS8 on both: {res}", res
    except _Look as e:
        return None, str(e), res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                bench.close_apps(r)
            except CATCH:
                pass
        kept.close()
        oa.home_both(o)


# ---- sys-cluster-status (internet): the Cluster app's status line and the web page's Link card ----

def t_cluster_status(o):
    """On the owner's internet word, both radios: the Cluster app open, its status line (bottom right) read off the
    screen says what the web Cluster page's Link card says (GET /api/cluster/link: its text, not 'stale'), and the
    link is connected ('Logged in as ...' or '... logging in')"""
    H.owner_gate("internet", "both radios' DX cluster links logged in to the internet cluster")
    res = {}
    try:
        with o.step("both: the Cluster app's status line and the web Link card") as s:
            oa.open_both(o, CLUSTER_ACTION, "Cluster", same=True)
            time.sleep(3.0)
            for n, r in _both(o):
                st, link = oa.http_json(r, "/api/cluster/link")
                p = oa.shot(o, r, "cluster status")
                txt = (oa.ocr(p, box=(300, 360, 795, 425), psm=6, scale=3) + " " +
                       oa.ocr(p, box=(300, 360, 795, 425), psm=6, scale=3, stretch=True)).upper()
                res[n] = {"link": link if isinstance(link, dict) else str(link)[:80], "line": " ".join(txt.split())[:80]}
                if st != 200 or not isinstance(link, dict):
                    raise Refused(f"{n}: GET /api/cluster/link {st}")
                if link.get("stale") or link.get("state") != "connected":
                    raise Refused(f"{n}: the link is {link.get('state')!r} ({link.get('text')!r}, stale "
                                  f"{link.get('stale')})")
                if oa.squash(link.get("text", ""))[:14] not in oa.squash(txt):
                    raise Refused(f"{n}: the status line reads {res[n]['line']!r}, the Link card {link.get('text')!r}")
            s.confirm(str({n: v["link"].get("text") for n, v in res.items()}))
        return True, f"the Cluster status line and the Link card agree on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-theme-font: a theme with its own font keeps it whatever font is chosen ----

# the themes that set their own font (theme.c's .font >= 0, and Amber Trey's file): Sentry's is the pixel font,
# missing here until 2026-11-29 (the test called its unchanged rail a fault)
OWN_FONT = ("Amber Trey", "Classic", "Black Metal", "Total Black", "1bit", "Sentry")


FONT_ROW = _row_like("FONT")


def _on_display(r):
    """Settings open on its Display tab (the tab's F key marked)"""
    if not oa.win(r).lower().startswith("settings"):
        return False
    try:
        texts, marks, _ = oa.fkeys(r)
    except Refused:
        return False
    return any(m == 1 and oa.flat(t).upper().startswith("DISPLAY") for t, m in zip(texts, marks))


def _settings_back(r, secs=10.0):
    """Settings open again after a font chosen (theme_apply builds the screen again and opens Settings on Display,
    the focus on Font: settings_window.cpp)"""
    try:
        r.wait("Settings open again", lambda: oa.win(r).lower().startswith("settings"), secs)
    except Refused:
        pass
    time.sleep(1.0)


def _font_step(o, r, turn):
    """Settings > Display's Font list opened, turned by turn, chosen: the stored font after (params.db). The focus
    stays on Font after a choice (theme_apply opens Settings again on Display, Font focused; under a theme with its
    own font the list just closes): the walk's first look finds it there, Display's tab is not pressed again (that
    built the page again, the focus at its top, and the walk down it in the new font found no Font, 2026-11-28)"""
    was = _sqlite_val(r, "font") or "2"
    if not _on_display(r):
        _settings(o, r, "Display")
    _walk(o, r, FONT_ROW, 120, "display font")
    _mfk(r, rest=0.8)
    oa.turn(r, "mfk", turn, SET, rest=0.6)
    _mfk(r, rest=1.0)
    end = time.time() + 8                       # the settings written every few seconds
    now = was
    while time.time() < end:
        now = _sqlite_val(r, "font") or "2"
        if now != was:
            break
        time.sleep(1.0)
    return now


def t_theme_font(o):
    """On each radio: under a theme without a font of its own (its own theme, else the first such, RF.Guru, set
    through the web Display page) a font chosen in Settings > Display changes the tabs' rail (their text in the new
    font); with a theme that sets its own font (Amber Trey, else Classic, Black Metal, Total Black, 1bit or Sentry)
    the font chosen is stored but the rail stays as it was and the radio says 'Font: this theme has its own'. The
    font and the theme put back after"""
    import suite_cover_a as ca
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            found = ca.disp(r.host)
            if not found:
                raise Refused(f"{n}: the web Display page did not answer")
            theme0, themes = found.get("theme"), found.get("themes", [])
            own = next((t for t in OWN_FONT if t in themes), None)
            if not own:
                raise Refused(f"{n}: no theme with its own font among {themes}")
            f0 = _sqlite_val(r, "font") or "2"
            turn = -1 if f0 == "2" else 1
            try:
                plain = theme0 if theme0 not in OWN_FONT else next((t for t in themes if t not in OWN_FONT), None)
                if plain:
                    with o.step(f"{n}: a theme without a font of its own ({plain!r}): another font changes the rail") \
                            as s:
                        if plain != theme0:             # put back in the finally, as found
                            _close_settings(r)
                            if ca.disp_set(r.host, "theme", plain) != 200:
                                raise Refused(f"{n}: the Display page refused the theme {plain!r}")
                            time.sleep(4.0)
                        _settings(o, r, "Display")
                        a = _snap(r, "rail before")
                        f1 = _font_step(o, r, turn)
                        time.sleep(2.0)
                        _settings_back(r)
                        b = _snap(r, "rail after")
                        moved = _diff(a, b, RAIL_BOX) if a and b else 0
                        _font_step(o, r, -turn)
                        _drop(a)
                        _drop(b)
                        out["control"] = {"theme": plain, "font": f"{f0} -> {f1}", "rail": round(moved, 3)}
                        if f1 == f0 or moved < 0.02:
                            raise Refused(f"{n}: with {plain!r} the font {f0} -> {f1} changed the rail {moved:.1%}")
                        s.confirm(str(out["control"]))
                with o.step(f"{n}: {own!r}: another font stored, the rail the same, 'this theme has its own'") as s:
                    _close_settings(r)
                    if ca.disp_set(r.host, "theme", own) != 200:
                        raise Refused(f"{n}: the Display page refused the theme {own!r}")
                    time.sleep(4.0)
                    _settings(o, r, "Display")
                    a = _snap(r, "own font rail before")
                    t0 = time.time()
                    f1 = _font_step(o, r, turn)
                    said = [t for t in oa.msgs_since(r, t0) if "own" in t.lower()]
                    time.sleep(2.0)
                    _settings_back(r)
                    b = _snap(r, "own font rail after")
                    moved = _diff(a, b, RAIL_BOX) if a and b else 1.0
                    _drop(a)
                    _drop(b)
                    out["own"] = {"theme": own, "font": f"{f0} -> {f1}", "rail": round(moved, 3), "said": said[:1]}
                    if f1 == f0:
                        raise Refused(f"{n}: the font choice not stored under {own!r} ({f0} -> {f1})")
                    if moved > 0.01 or not any("this theme has its own" in t for t in said):
                        raise Refused(f"{n}: under {own!r}: {out['own']}")
                    s.confirm(str(out["own"]))
            finally:
                try:
                    if (_sqlite_val(r, "font") or "2") != f0:
                        _font_step(o, r, -turn)
                except CATCH as e:
                    o.st.ev(f"{n}: the font not put back by the walk: {e}", "bad")
                _close_settings(r)
                time.sleep(bench.DB_SETTLE_S)       # the GUI writes its settings each few s
                if (_sqlite_val(r, "font") or "2") != f0 and re.fullmatch(r"\d+", f0):
                    # the walk lost (11-28 it left the X6100 on Roboto): written while its GUI is stopped
                    oa.gui_restart(o, n, f"the font put back to {f0} (the walk did not)",
                                   f"sqlite3 -cmd '.timeout 3000' /mnt/params.db "
                                   f"\"update params set val={f0} where name='font'\"")
                if ca.disp(r.host).get("theme") != theme0:
                    ca.disp_set(r.host, "theme", theme0)
                    time.sleep(3.0)
        return True, f"themes with their own font keep it on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ---- sys-pair-code-at-radio: Settings > General > BROWSER REMOTE > Pair code starts the waits over ----

def t_pair_code(o):
    """On each radio: Settings > General walked to BROWSER REMOTE's Pair code; a new browser (the remote's port, no
    token) asks 'pair?' (a code on the screen), at once again: the same code shown again (a new code at most every
    30 s: a code still good is shown, not paused); three wrong codes burn it ('err pairing refused'), and 'pair?' is
    paused ('a new code in N s', the wait doubled to a minute); Pair code pressed at the radio: a code at once (the
    radio's message 'Pair code: NNNNNN (2 min)') and the browser's 'pair?' answered with a code again, not paused.
    No browser paired. (Until 2026-11-29 the test wanted the second 'pair?' paused, which the GUI and the manual never
    did: the pause is for a new code)"""
    from remote_ws import Remote
    import orch_cov_radio as ocr_
    res = {}
    c = None
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: Settings > General: Pair code in focus") as s:
                _settings(o, r, "General")
                row, _ = _walk(o, r, _row_like("PAIRING", "PAIR CODE"), 120, "pair code")
                s.confirm(row[:60])
            with o.step(f"{n}: a new browser's 'pair?' twice: the code shown twice; three wrong codes: paused") as s:
                c = Remote(r.host, 50002, timeout=8)
                answer = ("pairing code shown", "err pairing")
                c.send("pair?")
                a1 = ocr_._until(c, lambda t: t.startswith(answer), 5)
                c.send("pair?")
                a2 = ocr_._until(c, lambda t: t.startswith(answer), 5)
                wrong = []
                for _ in range(3):              # a code six digits long: 000000 is the radio's one in a million
                    c.send("pair 000000 bench-wrong-code")
                    wrong.append(ocr_._until(c, lambda t: t.startswith(("err pair", "paired")), 5))
                if any((w or "").startswith("paired") for w in wrong):
                    c.send("unpair")            # the one in a million: the session taken away at once
                    raise Refused(f"{n}: 000000 was the code: unpaired again, the test to run again")
                c.send("pair?")
                a3 = ocr_._until(c, lambda t: t.startswith(answer), 5)
                out["browser"] = [a1, a2, wrong[-1], a3]
                if not all((a or "").startswith("pairing code shown") for a in (a1, a2)) or \
                        not all("refused" in (w or "") for w in wrong) or "paused" not in (a3 or ""):
                    raise Refused(f"{n}: 'pair?' twice, three wrong codes, 'pair?': {out['browser']}")
                s.confirm(f"{a1!r} twice; wrong codes {wrong[-1]!r}; then {a3!r}")
            with o.step(f"{n}: Pair code at the radio: a code at once, the waits over") as s:
                t0 = time.time()
                time.sleep(1.0)
                _mfk(r)
                said = oa.wait_msg(r, t0, r"Pair code: .*\d{6}", 5)
                time.sleep(0.5)
                c.send("pair?")
                a3 = ocr_._until(c, lambda t: t.startswith(("pairing code shown", "err pairing")), 5)
                out["radio"] = {"said": said, "browser_after": a3}
                if not (a3 or "").startswith("pairing code shown"):
                    raise Refused(f"{n}: after Pair code at the radio the browser's 'pair?' answered {a3!r}")
                s.confirm(f"{said!r}; then {a3!r}")
            c.close()
            c = None
            _close_settings(r)
        return True, f"Pair code at the radio starts the pairing waits over on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if c is not None:
            c.close()
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ---- sys-forget-all (owner present): Settings > General > BROWSER REMOTE > Forget all ----

def _pair_code_read(o, r):
    """The six-digit pairing code read off r's screen (orch_cov_radio's boxes), the same in two pictures running;
    the pictures over SSH (the session that would take the banner off is gone)"""
    import orch_cov_radio as ocr_
    reads = []
    for k in range(6):
        p = _snap(r, f"pairing code {k}")
        _keep_shot(o, r, f"pairing code {k}", p)
        got = set()
        for box, psm, scale, up in (((100, 265, 700, 350), 6, 2, False), ((180, 280, 620, 335), 7, 4, False),
                                    ((360, 20, 440, 460), 7, 3, True)):
            txt = oa.ocr(p, box=box, psm=psm, scale=scale, upright=up)
            for m in re.finditer(r"code\W*([0-9OoDQIl|SBZG]{6})\b", txt, re.I):
                got.add(m.group(1).translate(ocr_.DIGITS))
        reads.append(next(iter(got)) if len(got) == 1 and next(iter(got)).isdigit() else None)
        if len(reads) >= 2 and reads[-1] and reads[-1] == reads[-2]:
            return reads[-1]
        time.sleep(0.6)
    return None


def t_forget_all(o):
    """On each radio in turn (someone at the radio: the bench's own sessions go too): remote_sessions.conf and its
    .bak kept in /mnt/bench_backups; Settings > General's Forget all pressed: the files empty or gone, the bench's
    tokens answered as no session (role view), and a browser paired next is the admin ('paired TOKEN admin 1');
    then the GUI stopped, both files put back as they were, started (planned): the bench's sessions back"""
    from remote_ws import Remote
    import orch_cov_radio as ocr_
    H.owner_gate("hands", "Forget all revokes the bench's own browser sessions (put back after by a GUI restart)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d = f"{BK}/forget_all_{n}_{time.strftime('%Y%m%d-%H%M%S')}"
            kept = _ssh(r, f"mkdir -p {d}; cp -p /mnt/remote_sessions.conf {d}/ 2>/dev/null; "
                           f"cp -p /mnt/remote_sessions.conf.bak {d}/ 2>/dev/null; ls {d}")
            if "remote_sessions.conf" not in kept.split():
                raise Refused(f"{n}: remote_sessions.conf not kept in {d}: Forget all not pressed")
            toks = bench.load_json(os.path.join(bench.STATE, "tokens.json"), {}).get(n, {})
            tok = toks.get("rx") or toks.get("tx")
            forgot = False
            try:
                with o.step(f"{n}: Forget all: the sessions' files emptied, the bench's token no session") as s, \
                        _planned(o, n, "Forget all: the bench's own session revoked"):
                    _settings(o, r, "General")
                    _walk(o, r, _row_like("FORGET ALL", "SESSIONS"), 120, "forget all")
                    _mfk(r, rest=2.0)
                    forgot = True
                    files = _ssh(r, "for f in /mnt/remote_sessions.conf /mnt/remote_sessions.conf.bak; do "
                                    "k=$(grep -v '^#' $f 2>/dev/null | grep -c .); [ \"$k\" -gt 0 ] 2>/dev/null && "
                                    "echo \"$f $k\"; done; true").strip()
                    c = Remote(r.host, 50002, timeout=8)
                    c.send(f"auth {tok}")
                    ans = ocr_._until(c, lambda t: t.startswith(("role ", "err ")) and not t.startswith("role view 0 -")
                                      or t.startswith("err unknown session"), 5) or "role view 0 -"
                    out["forget"] = {"files": files, "auth": ans}
                    if files or not (ans.startswith("err unknown session") or ans.startswith("role view")):
                        raise Refused(f"{n}: after Forget all: files {files!r}, the bench's token {ans!r}")
                    s.confirm(f"files empty; the token: {ans!r}")
                    with o.step(f"{n}: the next browser paired is the admin") as s2:
                        c.send("pair?")
                        a = ocr_._until(c, lambda t: t.startswith(("pairing code shown", "err pairing")), 5)
                        if not (a or "").startswith("pairing code shown"):
                            raise Refused(f"{n}: 'pair?' answered {a!r}")
                        code = _pair_code_read(o, r)
                        if not code:
                            raise Refused(f"{n}: no code read on the screen")
                        c.send(f"pair {code} bench-forget-test")
                        p = ocr_._until(c, lambda t: t.startswith(("paired ", "err pair")), 5)
                        out["paired"] = " ".join((p or "").split()[2:])
                        c.close()
                        if not re.match(r"paired \S+ admin 1", p or ""):
                            raise Refused(f"{n}: the first browser after Forget all paired as {p!r}")
                        s2.confirm(f"paired {out['paired']}")
            finally:
                if forgot:
                    with o.step(f"{n}: the sessions' files put back, the GUI restarted: the bench's session back") as s:
                        _restart(o, n, "Forget all undone: the sessions' files put back",
                                 f"cp -p {d}/remote_sessions.conf /mnt/remote_sessions.conf 2>/dev/null; "
                                 f"cp -p {d}/remote_sessions.conf.bak /mnt/remote_sessions.conf.bak 2>/dev/null; true")
                        s.confirm(f"role {r.role}")
        return True, f"Forget all and the admin after it on both, put back: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ---- sys-broadcast-update (internet): Settings > Info > Broadcast list > Update ----

def t_broadcast_update(o):
    """On each radio, on the owner's internet word: Settings > Info's Broadcast list Update pressed: its note says
    'Connecting...' then 'Broadcast list updated: N stations, season X.' (read off the screen), /mnt/broadcast.info and
    broadcast.csv new (the old list kept beside as .bak), Info's line reopened 'In use: season X, updated <day>, N
    stations.'; the GUI's broadcast names from the new list at once (its log). broadcast.csv, .bak and .info put back
    after, the GUI restarted (planned) to read them again"""
    H.owner_gate("internet", "the EiBi broadcast list downloaded on both radios (Settings > Info > Update)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _kept_mnt(r, ["/mnt/broadcast.csv", "/mnt/broadcast.csv.bak", "/mnt/broadcast.info"], "broadcast"):
                try:
                    with o.step(f"{n}: Broadcast list > Update: updated, N stations, season") as s:
                        i0 = _ssh(r, "cat /mnt/broadcast.info 2>/dev/null; date -r /mnt/broadcast.csv +%s 2>/dev/null; "
                                     "true").split()
                        _settings(o, r, "Info")
                        _walk(o, r, _row_like("BROADCAST LIST"), 30, "broadcast list")
                        _mfk(r)
                        end = time.time() + 300
                        i1 = i0
                        while time.time() < end:
                            i1 = _ssh(r, "cat /mnt/broadcast.info 2>/dev/null; date -r /mnt/broadcast.csv "
                                         "+%s 2>/dev/null; true").split()
                            if i1 != i0 and len(i1) >= 3:
                                break
                            time.sleep(5)
                        else:
                            raise Refused(f"{n}: broadcast.info unchanged 5 min after Update ({i0})")
                        time.sleep(2)
                        p = oa.shot(o, r, "broadcast updated")
                        txt = oa.ocr(p, box=PAGE_BOX, psm=6, scale=2).upper()
                        season, stations = i1[0], i1[2]
                        out["info"] = i1[:3]
                        if not re.search(r"BROADCAST\s*LIST\s*UPDATED", txt) or season.upper() not in txt:
                            raise Refused(f"{n}: the note reads {' '.join(txt.split())[:140]!r}")
                        s.confirm(f"season {season}, {stations} stations")
                    with o.step(f"{n}: Info reopened: 'In use: season ..., N stations'") as s:
                        _close_settings(r)
                        _settings(o, r, "Info")
                        _walk(o, r, _row_like("BROADCAST LIST"), 30, "broadcast list again")
                        p = oa.shot(o, r, "broadcast in use")
                        txt = oa.ocr(p, box=PAGE_BOX, psm=6, scale=2).upper()
                        n_txt = f"{int(stations):,}" if stations.isdigit() else stations
                        if not re.search(r"IN\s*USE", txt) or oa.squash(n_txt) not in oa.squash(txt):
                            raise Refused(f"{n}: Info's line reads {' '.join(txt.split())[:140]!r}")
                        out["in_use"] = True
                        s.confirm(f"In use: season {season}, {n_txt} stations")
                finally:
                    _close_settings(r)
            _restart(o, n, "the broadcast list put back: read again", "true")
        return True, f"the broadcast list updated and shown on both, put back: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ---- sys-gps-reconnect (GPS): gpsd killed, the GUI connects again and starts it again ----

def t_gps_reconnect(o):
    """On each radio with a GPS reporting a fix (gpspipe), on the owner's GPS word: gpsd killed: the GUI's log says
    gpsd closed the connection or is not there, then after a minute with no report 'gpsd started again' (S50gpsd by the
    GUI), 'gpsd there again' and 'reports again'; the classic screen's GPS arrow green (a fix in the last 10 s). gpsd
    started by the test if it is not running at the end"""
    H.owner_gate("gps", "gpsd killed on purpose on the radios with a GPS fix; the GUI starts it again")
    import orch_cable as oc
    import orch_cov_ui as ou
    res = {}
    try:
        ran = 0
        for n, r in _both(o):
            out = res[n] = {}
            # the radios have no timeout(1): gpspipe stopped after 8 s by hand
            fix = _ssh(r, "gpspipe -w -n 12 > /tmp/bench_gpspipe.txt 2>/dev/null & p=$!; sleep 8; kill $p 2>/dev/null; "
                          "grep -c '\"class\":\"TPV\".*\"mode\":[23]' /tmp/bench_gpspipe.txt; "
                          "rm -f /tmp/bench_gpspipe.txt; true")
            if not fix.strip() or fix.strip() == "0":
                out["skipped"] = "no GPS fix here"
                continue
            ran += 1
            try:
                with o.step(f"{n}: gpsd killed: connecting again, started again by the GUI, reporting again") as s:
                    n0 = int(_ssh(r, "wc -l < /tmp/x6100_log.txt").strip() or 0)
                    _ssh(r, "killall gpsd; true")
                    end = time.time() + 240
                    log = ""
                    while time.time() < end:
                        log = _ssh(r, f"tail -n +{n0 + 1} /tmp/x6100_log.txt | grep 'gps:'; true")
                        if "reports again" in log:
                            break
                        time.sleep(5)
                    out["log"] = [x.split("gps:", 1)[1].strip()[:70] for x in log.splitlines()][-5:]
                    if "gpsd started again" not in log or "reports again" not in log:
                        raise Refused(f"{n}: the GUI's gps lines after the kill: {out['log']}")
                    s.confirm("; ".join(out["log"])[:160])
                with o.step(f"{n}: the classic screen's GPS arrow green") as s:
                    oc.classic(r)
                    time.sleep(2.0)
                    p = oa.shot(o, r, "gps arrow")
                    green = ou._green_px(p, (240, 30, 290, 62))
                    out["green_px"] = green
                    if green < 10:
                        raise Refused(f"{n}: the GPS arrow not green ({green} px)")
                    s.confirm(f"{green} green px")
            finally:
                _ssh(r, "pidof gpsd >/dev/null || /etc/init.d/S50gpsd start >/dev/null 2>&1; true")
        if not ran:
            return False, "neither radio has a GPS reporting a fix (gpspipe): needs the owner's GPS on", res
        return True, f"the GUI brought gpsd back: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- sys-settings-defaults (owner present): no, unusable and unreadable params.db (run by the radio itself) ----

SETTINGS_SH = r'''
T=$1
CASE=$2
mkdir -p $T
say() { echo "$(date -u +%H:%M:%S) $*" >> $T/run.log; }
shot() { rm -f /tmp/screen.raw; kill -USR1 $(pidof x6100_gui) 2>/dev/null; i=0
         while [ ! -f /tmp/screen.raw ] && [ $i -lt 30 ]; do sleep 0.1; i=$((i+1)); done
         sleep 0.3; mv /tmp/screen.raw $T/$1.raw 2>/dev/null; }
vals() { sqlite3 -readonly $1 "select name||'='||val from params where name in ('callsign','qth','wifi_enabled')" 2>&1; }
say "start $CASE"
/etc/init.d/S95gui stop > /dev/null 2>&1
sleep 1
for s in "" -wal -shm -journal; do [ -e /mnt/params.db$s ] && cp -p /mnt/params.db$s $T/params.db$s; done
[ -e /var/lib/x6100/params-good.db ] && cp -p /var/lib/x6100/params-good.db $T/params-good.db
ls /mnt/ | grep '^params-unusable-' > $T/aside.before
( cd $T && vals params.db ) > $T/vals.before
sqlite3 -readonly $T/params.db .dump 2>/dev/null | md5sum | cut -c1-32 > $T/dump.before
HOLD=
case $CASE in
    missing)
        rm -f /mnt/params.db /mnt/params.db-wal /mnt/params.db-shm /mnt/params.db-journal ;;
    unusable)
        rm -f /var/lib/x6100/params-good.db /mnt/params.db-journal
        head -c 16384 /dev/urandom > /mnt/params.db
        echo bench > /mnt/params.db-wal
        echo bench > /mnt/params.db-shm ;;
    unreadable)
        ( printf 'PRAGMA locking_mode=EXCLUSIVE;\nBEGIN EXCLUSIVE;\nSELECT count(*) FROM params;\n'
          printf "UPDATE params SET val=val WHERE name='callsign';\n"; sleep 55
          printf 'ROLLBACK;\n' ) | sqlite3 /mnt/params.db > $T/holder.log 2>&1 &
        HOLD=$!
        sleep 2
        if sqlite3 /mnt/params.db "select count(*) from params" 2>&1 | grep -qi locked; then say held; else say "NOT HELD"; fi ;;
esac
date +%s > $T/start.t
/etc/init.d/S95gui start > /dev/null 2>&1
sleep 6
shot shot1
sleep 3
shot shot2
sleep 4
shot shot3
sleep 8
cp /tmp/x6100_log.txt $T/gui_log.txt
tail -n 60 /mnt/app_logs/start_trace.txt > $T/trace.txt 2> /dev/null
ls /mnt/ | grep '^params' > $T/files.after
cat /sys/class/net/wlan0/operstate > $T/wlan.txt 2>&1
DB=/mnt/params.db
[ "$CASE" = unreadable ] && DB=/tmp/x6100-params.db
vals $DB > $T/vals.after
say evidence
/etc/init.d/S95gui stop > /dev/null 2>&1
sleep 1
if [ -n "$HOLD" ]; then kill $HOLD 2> /dev/null; sleep 2; fi
[ "$CASE" = unreadable ] && sqlite3 -readonly /mnt/params.db .dump 2>/dev/null | md5sum | cut -c1-32 > $T/dump.after
for s in "" -wal -shm -journal; do rm -f /mnt/params.db$s; [ -e $T/params.db$s ] && cp -p $T/params.db$s /mnt/params.db$s; done
[ -e $T/params-good.db ] && cp -p $T/params-good.db /var/lib/x6100/params-good.db
for f in $(ls /mnt/ | grep '^params-unusable-'); do grep -qx "$f" $T/aside.before || mv /mnt/$f $T/; done
sync
/etc/init.d/S95gui start > /dev/null 2>&1
say "put back"
touch $T/done
'''

SETTINGS_CASES = {
    # case: (what is said in the start trace or the GUI's log, what the screen says, a regex)
    "missing": ("no params.db: the defaults (S95gui's copy), never the last good copy", None),
    "unusable": ("params.db random bytes, no good copy: put aside with -wal/-shm, the defaults",
                 r"SETTINGS\s*FILE\s*UNUSABLE"),
    "unreadable": ("params.db held by another's exclusive lock: the defaults in /tmp, not saved, the file as it was",
                   r"SETTINGS\s*NOT\s*READABLE"),
}


def _settings_case(o, n, r, case):
    """One case run by the radio itself (SETTINGS_SH): its evidence read back once it is on the network again"""
    T = f"{BK}/settings_{case}_{n}_{time.strftime('%Y%m%d-%H%M%S')}"
    with _planned(o, n, f"params.db {case}: a start on the defaults (WiFi off), put back by the radio itself"):
        _radio_script(r, "bench_settings", SETTINGS_SH, f"{T} {case}")
        time.sleep(20)
        if not _wait_file(r.host, f"{T}/done", 360):
            raise Refused(f"{n}: the radio not back with {T}/done within 6 min (the evidence and backups are in {T})")
        time.sleep(8)
        _relink(o, n, f"params.db {case}")
    ev = {}
    for f in ("run.log", "vals.before", "vals.after", "trace.txt", "files.after", "wlan.txt", "dump.before",
              "dump.after"):
        ev[f] = _ssh(r, f"cat {T}/{f} 2>/dev/null; true")
    ev["log"] = _ssh(r, f"grep -h 'params.db\\|Settings' {T}/gui_log.txt 2>/dev/null | tail -8; true")
    ev["aside"] = _ssh(r, f"ls {T} | grep '^params-unusable-'; true").split()
    txt = ""
    for k in ("shot1", "shot2", "shot3"):
        p = _raw_png(r, f"{T}/{k}.raw", f"settings {case} {k}")
        _keep_shot(o, r, f"settings {case} {k}", p)
        if p:
            txt += "\n" + oa.ocr(p, psm=6, scale=2).upper() + "\n" + oa.ocr(p, psm=11).upper()
    ev["screen"] = txt
    ev["T"] = T
    return ev


def _vals(text):
    return dict(x.split("=", 1) for x in text.splitlines() if "=" in x)


def t_settings_defaults(o):
    """On each radio, one at a time, three starts on the default settings, each run by a script on the radio itself
    (the defaults switch WiFi off): its GUI stopped, params.db, its journals and the last good copy kept in
    /mnt/bench_backups, then: (missing) params.db removed: the GUI starts on the defaults (callsign and WiFi as the
    default database has them, not the good copy's), nothing said of a restore; (unusable) params.db random bytes with a
    -wal and -shm, the good copy gone: params-unusable-<time>Z.db put aside with its -wal and -shm, the defaults, 'Settings
    file unusable: put aside, defaults loaded' (the start trace, the screen); (unreadable) params.db held under an
    exclusive lock by another process: 'Settings not readable: defaults, not saved', the start on /tmp's copy, the file
    the same (its dump before and after). After each the GUI stopped, every file put back, started: the radio back on
    WiFi, its settings as before"""
    H.owner_gate("hands", "three GUI starts on the default settings per radio, whose WiFi is off; each radio puts its "
                          "own settings back by itself, someone at the radio in case its WiFi does not come back")
    res, bad = {}, []
    try:
        for n, r in _both(o):
            out = res[n] = {}
            vals0 = {k: oa.cfg(r, k) for k in ("callsign", "qth")}
            for case, (what, screen_rx) in SETTINGS_CASES.items():
                with o.step(f"{n}: {what}") as s:
                    try:
                        ev = _settings_case(o, n, r, case)
                    except Refused as e:
                        bad.append(str(e))
                        raise
                    before, after = _vals(ev["vals.before"]), _vals(ev["vals.after"])
                    trace = ev["trace.txt"].rsplit("x6100_daemon: GUI start", 1)[-1]   # this start's lines
                    got = {"after": after, "aside": ev["aside"], "wlan": ev["wlan.txt"].strip(),
                           "screen": bool(screen_rx and re.search(screen_rx, ev["screen"]))}
                    out[case] = got
                    why = []
                    if after.get("wifi_enabled", "0") != "0" and before.get("wifi_enabled") == "1":
                        why.append(f"wifi_enabled {after.get('wifi_enabled')} on the defaults")
                    if before.get("callsign") and after.get("callsign") == before.get("callsign"):
                        why.append("the callsign kept: not the defaults")
                    if case == "missing":
                        if "restored" in ev["log"].lower() or "settings:" in trace:
                            why.append(f"a restore or a settings note said: {ev['log'][-120:]!r}")
                    elif case == "unusable":
                        if "put aside as params-unusable-" not in trace or "the defaults loaded" not in trace:
                            why.append("no 'put aside ... the defaults loaded' in the start trace")
                        stem = next((a for a in ev["aside"] if a.endswith("Z.db")), "")
                        if not stem or f"{stem}-wal" not in ev["aside"] or f"{stem}-shm" not in ev["aside"]:
                            why.append(f"put aside: {ev['aside']}")
                    else:
                        if "held" not in ev["run.log"] or "NOT HELD" in ev["run.log"]:
                            why.append("the lock was not held: nothing tried")
                        if "this start runs on the defaults, nothing saved" not in trace:
                            why.append("no 'this start runs on the defaults, nothing saved' in the start trace")
                        if not ev["dump.before"].strip() or ev["dump.before"].strip() != ev["dump.after"].strip():
                            why.append("params.db's content changed")
                    if screen_rx and not got["screen"]:
                        why.append(f"the screen never said {screen_rx}")
                    vals1 = {k: oa.cfg(r, k) for k in ("callsign", "qth")}
                    if vals1 != vals0:
                        why.append(f"after the put-back the settings read {vals1}, before {vals0}")
                    if why:
                        bad.append(f"{n} {case}: {why} ({ev['T']})")
                        raise Refused(f"{n} {case}: {why}")
                    s.confirm(f"defaults {after}; {ev['aside'] or ''}; put back")
        return True, f"the settings file's three cases on both: {res}", res
    except CATCH as e:
        return False, "; ".join(bad) or str(e), res
    finally:
        oa.home_both(o)


# ---- sys-factory-reset (owner present): Settings > Info > Reset..., run to its end and put back by the radio ----

FR_LIST = ("app_freqs cluster.conf btcat.conf btaudio.hpvol btaudio.afvol ft8_udp.conf psk.conf tci.conf "
           "tci_allowed.conf remote.conf tz.conf ft8lib_min_score.txt")

FR_SH = r'''
T=$1
P0=$2
mkdir -p $T
LIST="@LIST@"
say() { echo "$(date -u +%H:%M:%S) $*" >> $T/run.log; }
shot() { rm -f /tmp/screen.raw; kill -USR1 $(pidof x6100_gui) 2>/dev/null; i=0
         while [ ! -f /tmp/screen.raw ] && [ $i -lt 30 ]; do sleep 0.1; i=$((i+1)); done
         sleep 0.3; mv /tmp/screen.raw $T/$1.raw 2>/dev/null; }
sums() { for f in params.db $LIST; do [ -e /mnt/$f ] && echo "$f $(md5sum < /mnt/$f | cut -c1-32) $(date -r /mnt/$f +%s)"; done; }
kept() { md5sum /mnt/qso_log.db /mnt/channels.json /etc/ssh/ssh_host_ed25519_key.pub 2>/dev/null | cut -c1-32
         grep -c . /mnt/remote_sessions.conf 2>/dev/null; ls /mnt/field/logs 2>/dev/null | md5sum | cut -c1-32
         ls /etc/NetworkManager/system-connections 2>/dev/null | md5sum | cut -c1-32; cat /etc/hostname 2>/dev/null; }
sqlite3 /mnt/params.db ".backup $T/params.db" || { say "params.db not kept"; touch $T/failed $T/done; exit 1; }
: > $T/had
for f in $LIST; do [ -e /mnt/$f ] && cp -p /mnt/$f $T/$f && echo $f >> $T/had; done
[ -e /var/lib/x6100/params-good.db ] && cp -p /var/lib/x6100/params-good.db $T/params-good.db
NM=/tmp/bench_fr_nm                     # the WiFi profiles (their keys) kept off DATA: root's tmpfs only
rm -rf $NM; mkdir -p $NM; chmod 700 $NM; cp -p /etc/NetworkManager/system-connections/* $NM/ 2>/dev/null
cp -p /mnt/backups/backup.tgz $NM/backup.tgz 2>/dev/null
sums > $T/before.files
kept > $T/kept.before
touch $T/ready
say "ready, GUI $P0"
n=0
while :; do
    [ -e $T/abort ] && { say aborted; rm -rf $NM; touch $T/done; exit 0; }
    p=$(pidof x6100_gui)
    [ -n "$p" ] && [ "$p" != "$P0" ] && break
    n=$((n+1))
    [ $n -ge 900 ] && { say "no reset in 15 min"; rm -rf $NM; touch $T/noreset $T/done; exit 0; }
    sleep 1
done
say "reset: GUI $p"
sleep 3
sums > $T/after.files
sleep 8
shot shot1
sleep 6
shot shot2
kept > $T/kept.after
sqlite3 -readonly /mnt/params.db "select name||'='||val from params where name in ('callsign','qth','wifi_enabled')" > $T/vals.after 2>&1
cat /sys/class/net/wlan0/operstate > $T/wlan.txt 2>&1
cp /tmp/x6100_log.txt $T/gui_log.txt 2>/dev/null
/etc/init.d/S95gui stop > /dev/null 2>&1
sleep 1
rm -f /mnt/params.db /mnt/params.db-wal /mnt/params.db-shm /mnt/params.db-journal
cp -p $T/params.db /mnt/params.db
for f in $LIST; do rm -f /mnt/$f; grep -qx "$f" $T/had && cp -p $T/$f /mnt/$f; done
[ -e $T/params-good.db ] && cp -p $T/params-good.db /var/lib/x6100/params-good.db
if [ "$(ls /etc/NetworkManager/system-connections 2>/dev/null | md5sum)" != "$(ls $NM | grep -v '^backup.tgz$' | md5sum)" ]; then
    for f in $NM/*; do [ "${f##*/}" = backup.tgz ] || cp -p "$f" /etc/NetworkManager/system-connections/; done
    [ -e $NM/backup.tgz ] && cp -p $NM/backup.tgz /mnt/backups/backup.tgz
    nmcli connection reload 2>/dev/null
    say "WiFi networks put back"
fi
rm -rf $NM
sync
/etc/init.d/S95gui start > /dev/null 2>&1
say "put back"
touch $T/done
'''.replace("@LIST@", FR_LIST)


def _fr_text(o, r, label):
    p = oa.shot(o, r, label)
    return (oa.ocr(p, box=(20, 30, 780, 460), psm=6, scale=2) + "\n" +
            oa.ocr(p, box=(20, 30, 780, 460), psm=6, scale=2, stretch=True)).upper()


def t_factory_reset(o):
    """On each radio, one at a time (someone at the radio: the defaults switch its WiFi off): a script on the radio keeps
    every file the reset deletes, the last good copy, the WiFi networks and the sums of what it keeps; Settings > Info >
    Reset... opens the panel ('Factory reset', 'Hold MFK down 3 s to reset - ESC: cancel', the WiFi line, what goes
    back to defaults and what is kept); the MFK right: 'WiFi networks: deleted too', left: 'kept' again; the MFK held
    1 s: 'Released: reset cancelled', nothing reset; held 3.6 s: the GUI restarts (a new pid) on the defaults: every
    file of the reset's list gone or new, params.db the defaults' (callsign, WiFi off), the QSO log, the channels, the
    paired browsers, the SSH host key, the field logs, the WiFi networks and the name the same. The radio puts every
    file back and starts its GUI by itself; back on WiFi, the settings as before"""
    H.owner_gate("hands", "a factory reset on each radio, whose defaults switch WiFi off; each radio puts its own "
                          "settings back by itself, someone at the radio in case its WiFi does not come back")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            T = f"{BK}/factory_reset_{n}_{time.strftime('%Y%m%d-%H%M%S')}"
            pid0 = _gui_pid(r.host)
            vals0 = {k: oa.cfg(r, k) for k in ("callsign", "qth")}
            with o.step(f"{n}: the radio's own keeper of what the reset deletes, in {T}") as s:
                _radio_script(r, "bench_factory_reset", FR_SH, f"{T} {pid0}")
                if not _wait_file(r.host, f"{T}/ready", 60, 2):
                    raise Refused(f"{n}: the keeper not ready ({_ssh(r, f'cat {T}/run.log; true').strip()!r})")
                s.confirm(_ssh(r, f"wc -l < {T}/had").strip() + " files kept, params.db, the good copy, WiFi")
            reset = False
            try:
                with o.step(f"{n}: Settings > Info > Reset...: the panel") as s:
                    _settings(o, r, "Info")
                    _walk(o, r, _row_like("FACTORY RESET"), 30, "factory reset")
                    _mfk(r, rest=1.5)
                    txt = _fr_text(o, r, "factory reset panel")
                    miss = [w for w in ("FACTORY RESET", "HOLD MFK DOWN", "WIFI NETWORKS", "KEPT", "BACK TO DEFAULTS",
                                        "MEMORY CHANNELS") if not oa.ocr_has(txt, w)]
                    if miss or "DELETED TOO" in txt:
                        raise Refused(f"{n}: the panel lacks {miss} ({' '.join(txt.split())[:160]!r})")
                    s.confirm("what goes and what stays shown; WiFi kept")
                with o.step(f"{n}: the MFK right then left: 'deleted too', then 'kept'") as s:
                    oa.turn(r, "mfk", 1, SET, rest=1.0)
                    t1 = _fr_text(o, r, "factory reset wifi deleted")
                    oa.turn(r, "mfk", -1, SET, rest=1.0)
                    t2 = _fr_text(o, r, "factory reset wifi kept")
                    out["wifi"] = {"right": "DELETED TOO" in t1, "left_kept": "DELETED TOO" not in t2}
                    if "DELETED TOO" in t2 or not re.search(r"WIFI\s*NETWORKS\W*KEPT", t2):
                        raise Refused(f"{n}: the WiFi choice not back to 'kept' ({' '.join(t2.split())[:120]!r}): "
                                      f"the reset not held")
                    if "DELETED TOO" not in t1:
                        raise Refused(f"{n}: the MFK right did not say 'deleted too'")
                    s.confirm("deleted too, then kept")
                with o.step(f"{n}: the MFK held 1 s: 'Released: reset cancelled'") as s:
                    r.send("key MFK 1")
                    time.sleep(1.1)
                    r.send("key MFK 0")
                    time.sleep(0.5)
                    txt = _fr_text(o, r, "factory reset cancelled")
                    if not re.search(r"RESET\s*CANCELLED", txt) or _gui_pid(r.host) != pid0:
                        raise Refused(f"{n}: an early release: {' '.join(txt.split())[:120]!r}, GUI {_gui_pid(r.host)}")
                    s.confirm("cancelled, the same GUI")
                with o.step(f"{n}: the MFK held 3.6 s: reset; the radio puts everything back by itself") as s, \
                        _planned(o, n, "the factory reset: its defaults (WiFi off), put back by the radio itself"):
                    r.send("key MFK 1")
                    time.sleep(3.6)
                    try:
                        r.send("key MFK 0")
                    except OSError:
                        pass
                    reset = True
                    time.sleep(20)
                    if not _wait_file(r.host, f"{T}/done", 420):
                        raise Refused(f"{n}: not back on the network with {T}/done within 7 min")
                    time.sleep(8)
                    _relink(o, n, "the factory reset")
                    s.confirm("reset, put back, on WiFi again")
                with o.step(f"{n}: what went, what stayed, and the settings as before") as s:
                    ev = {f: _ssh(r, f"cat {T}/{f} 2>/dev/null; true") for f in
                          ("run.log", "before.files", "after.files", "kept.before", "kept.after", "vals.after",
                           "noreset", "wlan.txt")}
                    for k in ("shot1", "shot2"):
                        _keep_shot(o, r, f"factory reset {k}", _raw_png(r, f"{T}/{k}.raw", f"factory reset {k}"))
                    if "reset:" not in ev["run.log"]:
                        raise Refused(f"{n}: the keeper saw no reset ({ev['run.log'].strip()[-120:]!r})")
                    b = {x.split()[0]: x.split()[1:] for x in ev["before.files"].splitlines() if len(x.split()) == 3}
                    a = {x.split()[0]: x.split()[1:] for x in ev["after.files"].splitlines() if len(x.split()) == 3}
                    stayed = [f for f in b if a.get(f) == b[f]]         # the same bytes and the same time: untouched
                    after = _vals(ev["vals.after"])
                    vals1 = {k: oa.cfg(r, k) for k in ("callsign", "qth")}
                    out.update({"went": sorted(set(b) - set(stayed)), "stayed_wrongly": stayed, "defaults": after,
                                "kept_same": ev["kept.before"] == ev["kept.after"], "settings_back": vals1 == vals0})
                    why = []
                    if stayed:
                        why.append(f"unchanged by the reset: {stayed}")
                    if after.get("wifi_enabled", "0") != "0" or (vals0.get("callsign") and
                                                                 after.get("callsign") == vals0["callsign"]):
                        why.append(f"params.db after the reset {after}: not the defaults")
                    if ev["kept.before"] != ev["kept.after"]:
                        why.append("what it keeps changed (QSO log, channels, sessions, host key, field logs, WiFi or "
                                   "name)")
                    if vals1 != vals0:
                        why.append(f"after the put-back {vals1}, before {vals0}")
                    if why:
                        raise Refused(f"{n}: {why} ({T})")
                    s.confirm(f"{len(out['went'])} files reset, the kept ones the same, the settings back")
            finally:
                if not reset:
                    _ssh_q(r.host, f"touch {T}/abort")
                _close_settings(r)
        return True, f"the factory reset on both, put back: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


# ---- sys-ssh-keys-backup: what a new card would get back (read only) ----

def t_ssh_keys_backup(o):
    """Each radio read only: /mnt/backups/backup.tgz holds the radio's SSH host keys and root's authorized_keys as they
    are now (their SHA-256 compared on the radio, never shown) and its WiFi profiles: what S04restore_backup_config puts
    back at the first start of a new card; sshd takes FIDO2 keys (sk-ssh-ed25519@openssh.com, sk-ecdsa-sha2-nistp256@
    openssh.com among its accepted algorithms, the internal security key provider) and refuses passwords"""
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: backup.tgz holds the keys as they are; sshd takes security keys") as s:
                out = _ssh(r, "B=/mnt/backups/backup.tgz; u() { gzip -t $B 2>/dev/null && gunzip -c $B || cat $B; }; "
                              "for f in etc/ssh/ssh_host_ed25519_key.pub root/.ssh/authorized_keys; do "
                              "a=$(u | tar xOf - $f 2>/dev/null | sha256sum | cut -c1-64); "
                              "b=$(sha256sum /$f 2>/dev/null | cut -c1-64); "
                              "[ \"$a\" = \"$b\" ] && echo \"SAME $f\" || echo \"DIFF $f\"; done; "
                              "u | tar tf - 2>/dev/null | grep -c system-connections; "
                              "/usr/sbin/sshd -T 2>/dev/null | grep -i -E '^(pubkeyacceptedalgorithms|passwordauthentication"
                              "|securitykeyprovider) '", 60)
                sk = re.search(r"^pubkeyacceptedalgorithms (\S+)", out, re.M)
                algs = sk.group(1).split(",") if sk else []
                res[n] = {"same": re.findall(r"^SAME (\S+)", out, re.M), "diff": re.findall(r"^DIFF (\S+)", out, re.M),
                          "sk": [a for a in algs if a.startswith("sk-")][:4],
                          "password": "passwordauthentication no" in out}
                bad = []
                # the archive is written again at each shutdown and each change on the web SSH page: a key added
                # by hand since shows here as a difference to say, the host key never changes
                if "etc/ssh/ssh_host_ed25519_key.pub" in res[n]["diff"]:
                    bad.append("backup.tgz holds another SSH host key than the live one")
                if "root/.ssh/authorized_keys" in res[n]["diff"]:
                    o.st.ev(f"{n}: backup.tgz's authorized_keys is older than the live one (rewritten at the next "
                            f"shutdown)", "radio")
                if "sk-ssh-ed25519@openssh.com" not in algs or "sk-ecdsa-sha2-nistp256@openssh.com" not in algs:
                    bad.append(f"sshd accepts no FIDO2 keys ({res[n]['sk']})")
                if not res[n]["password"]:
                    bad.append("sshd takes passwords")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(f"{res[n]['same']} as live; sk keys accepted; no passwords")
        return True, f"the keys' backup current and FIDO2 keys taken on both: {res}", res
    except CATCH as e:
        return False, str(e), res


# ---- The owner's: a new card, a security key, the clock chip, the DATA partition, an old card image, a version that
#      cannot use the settings ----

def _host_key_sha(r):
    return _ssh(r, "sha256sum /etc/ssh/ssh_host_ed25519_key.pub | cut -c1-64").strip()


def t_owner_new_card(o):
    """On each radio in turn the owner writes a new card image onto its SD card keeping DATA, and switches it on: this
    computer logs in with the same key and finds the same host key (BatchMode: a changed host key would refuse the
    login), the host key's SHA-256 the one before"""
    H.owner_gate("hands", "a new card image written by the owner (DATA kept), then switched on")
    res = {}
    try:
        for n, r in _both(o):
            key0, boot0 = _host_key_sha(r), _boot_id(r.host)
            img0 = _ssh(r, "cat /etc/openx6x00-image").strip()
            with o.step(f"{n}: the new card's first start: the same keys") as s, _planned(o, n, "the owner's new card"):
                _restart_watch(o, n, boot0, f"{n.upper()}: write a new card image (keep DATA), switch it on", 7200)
                time.sleep(20)
                key1 = _host_key_sha(r)
                img1 = _ssh(r, "cat /etc/openx6x00-image").strip()
                res[n] = {"host_key_same": key1 == key0, "image": (img0.split()[-1:], img1.split()[-1:])}
                _relink(o, n, "the new card")
                if key1 != key0:
                    raise Refused(f"{n}: the host key changed with the new card")
                s.confirm(f"logged in with the same key, host key the same; image {img1.split()[-1:]}")
        return True, f"a new card kept the keys: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_fido(o):
    """On each radio in turn the owner adds a FIDO2 security key's sk-... line to root's authorized_keys and logs in
    with it (touch, and the PIN where verify-required): sshd's log says 'Accepted publickey for root ... ED25519-SK' (or
    ECDSA-SK)"""
    H.owner_gate("hands", "a login with the owner's FIDO2 security key")
    res = {}
    try:
        for n, r in _both(o):
            n0 = int(_ssh(r, "grep -c 'Accepted publickey' /var/log/messages 2>/dev/null; true").strip() or 0)
            with o.step(f"{n}: a login with a security key") as s:
                got = {}

                def seen():
                    t = _ssh_q(r.host, f"grep 'Accepted publickey' /var/log/messages | tail -n +{n0 + 1} | "
                                       "grep -E -- '-SK|SK-' | tail -1")
                    got["line"] = t.strip()
                    return bool(t.strip())
                _owner(o, f"{n.upper()}: add your security key (sk-...) to authorized_keys, ssh in with it", seen, 1800,
                       5)
                res[n] = re.sub(r"from \S+", "from (address)", got["line"])[-100:]
                s.confirm(res[n])
        return True, f"security-key logins on both: {res}", res
    except CATCH as e:
        return False, str(e), res


def t_owner_clock(o):
    """On each radio in turn the owner switches it off two minutes or more and on again: the 'boot:' line's wall time
    (the clock chip's, before NTP) within 30 s of the real boot time (now from the NTP-set clock less the uptime); a
    clock chip found stopped is said in syslog ('Clock chip (i2c-N): was stopped ..., started')"""
    H.owner_gate("hands", "each radio switched off two minutes and on again by the owner")
    res = {}
    try:
        for n, r in _both(o):
            boot0 = _boot_id(r.host)
            with o.step(f"{n}: off two minutes, on: the clock at boot") as s, _planned(o, n, "the owner's power cycle"):
                t = {}

                def off():
                    if not _boot_id(r.host):
                        t.setdefault("off", time.time())
                        return time.time() - t["off"] > 120
                    t.pop("off", None)
                    return False
                _owner(o, f"{n.upper()}: hold POWER till it is off; leave it off two minutes", off, 3600, 5)
                _owner(o, f"{n.upper()}: switch it on", lambda: _boot_id(r.host) not in ("", boot0), 3600, 5)
                time.sleep(60)                   # NTP set by then
                _relink(o, n, "the power cycle")
                _, line, _ = _boot_block(r)
                m = LINE_RX.match(line)
                now, up = _ssh(r, "date +%s; cut -d' ' -f1 /proc/uptime").split()
                off_s = _epoch(m.group(1)) - (int(now) - float(up) + float(m.group(2)))
                chip = _ssh(r, "grep -h 'Clock chip' /var/log/messages 2>/dev/null | tail -1; true").strip()
                res[n] = {"boot_clock_off_s": round(off_s, 1), "chip": chip[-100:]}
                if abs(off_s) > 30:
                    raise Refused(f"{n}: the clock at boot {off_s:+.0f} s off: the chip did not keep the time")
                s.confirm(str(res[n]))
        return True, f"the clock chips kept the time through power-off: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_data_card(o):
    """The owner prepares a radio's card on a PC: its DATA partition wiped or unformatted (a spare card), or files
    written into the system /mnt by a start without DATA; then switches it on: the start trace says 'formatted as DATA
    and mounted' (and 'files found ... moved'), or for exFAT/NTFS/FAT16/a damaged FAT32 boot sector 'not touched (...)'
    with the reason also in data_fsck.log; files written while DATA was not mounted are in /mnt/found_on_system (.2, .3
    ...), nothing overwritten"""
    H.owner_gate("hands", "a radio's card prepared on a PC by the owner (DATA wiped, another filesystem, or a start "
                          "without DATA), then switched on")
    res = {}
    try:
        boots = {n: _boot_id(r.host) for n, r in _both(o)}
        which = {}

        def back():
            for n, r in _both(o):
                b = _boot_id(r.host)
                if b and b != boots[n]:
                    which["n"] = n
                    return True
            return False
        with o.step("the owner's card, then its first start") as s:
            for n in o.r:
                o.planned[n] = "planned: the owner's card work"
            o.changing += 1
            try:
                _owner(o, "prepare a card's DATA on a PC (wiped / other filesystem / start without DATA), switch it on",
                       back, 7200, 10)
                n = which["n"]
                r = o.r[n]
                time.sleep(30)
                _relink(o, n, "the owner's card")
            finally:
                o.changing -= 1
                for x in o.r:
                    o.planned.pop(x, None)
            block, line, _ = _boot_block(r)
            text = "\n".join(block) + "\n" + _ssh(r, "cat /var/lib/x6100/start_trace.txt | tail -40; true")
            fsck = _ssh(r, "tail -5 /mnt/data_fsck.log 2>/dev/null; true")
            found = _ssh(r, "ls -d /mnt/found_on_system* 2>/dev/null; for d in /mnt/found_on_system*; do "
                            "find $d -type f | head -5; done; true").split()
            res[n] = {"formatted": "formatted as DATA and mounted" in text,
                      "not_touched": re.findall(r"not touched \([^)]*\)", text)[:2],
                      "moved": re.findall(r"files found[^\n]*", text)[:1], "found_on_system": found[:6],
                      "fsck": " ".join(fsck.split())[-80:]}
            if not (res[n]["formatted"] or res[n]["not_touched"] or found):
                raise Refused(f"{n}: its first start traced no format, no 'not touched', no found_on_system: {res[n]}")
            if res[n]["not_touched"] and "not touched" not in fsck and not re.search(r"not (FAT32|touched)", fsck):
                raise Refused(f"{n}: 'not touched' in the trace but not in data_fsck.log")
            s.confirm(str(res[n]))
        return True, f"the DATA partition handled as wanted: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_old_image(o):
    """On a radio the owner writes an old card image (RF.Guru's updater), `touch /mnt/update/allow-unsigned` and
    uploads this fork's bundle on the web Update page: afterwards the radio runs the fork's version,
    /usr/share/x6100/update-repo names the fork, and its updater asks the fork's releases (its REPO and API, read off
    the updater itself: no network)"""
    H.owner_gate("hands", "an old card image written by the owner, then this fork's bundle uploaded once")
    res = {}
    try:
        vers = {n: _ssh(r, "cat /usr/share/x6100/app-version").strip() for n, r in _both(o)}
        which = {}

        def changed():
            for n, r in _both(o):
                v = _ssh_q(r.host, "cat /usr/share/x6100/app-version").strip()
                repo = _ssh_q(r.host, "cat /usr/share/x6100/update-repo 2>/dev/null").strip()
                if v and repo and (v != vers[n] or which.get("seen_old", {}).get(n)):
                    which["n"] = n
                    return True
                if v and not repo:
                    which.setdefault("seen_old", {})[n] = True      # the old image running: no update-repo
            return False
        with o.step("the old image, allow-unsigned, the fork's bundle uploaded") as s:
            for n in o.r:
                o.planned[n] = "planned: the owner's old card image"
            o.changing += 1
            try:
                _owner(o, "write an old card image, touch /mnt/update/allow-unsigned, upload this fork's bundle "
                          "(web Update)", changed, 7200, 15)
                n = which["n"]
                r = o.r[n]
                time.sleep(20)
                _relink(o, n, "the old card image")
            finally:
                o.changing -= 1
                for x in o.r:
                    o.planned.pop(x, None)
            out = _py(r, "import importlib.machinery, importlib.util\nspec = importlib.util.spec_from_loader('u', "
                         "importlib.machinery.SourceFileLoader('u', '/usr/sbin/x6100-update'))\nu = "
                         "importlib.util.module_from_spec(spec); spec.loader.exec_module(u)\nprint('R', u.REPO, u.API)\n")
            repo = _ssh(r, "cat /usr/share/x6100/update-repo").strip()
            m = re.search(r"^R (\S+) (\S+)", out, re.M)
            res[n] = {"version": _ssh(r, "cat /usr/share/x6100/app-version").strip(), "repo": repo,
                      "updater_repo": m.group(1) if m else None}
            if not m or m.group(1) != repo or repo not in m.group(2) or "GoldCorpHF" not in \
                    _ssh(r, "x6100-update status; true") + _ssh(r, "grep -c GoldCorpHF /usr/sbin/x6100-update; true"):
                raise Refused(f"{n}: after the old image's update: {res[n]}")
            s.confirm(str(res[n]))
        return True, f"an old image took the fork's bundle and updates from the fork: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_version_rollback(o):
    """The owner installs, on a radio, a version that cannot use its settings file (params.db newer than it knows):
    it starts on the defaults saying 'Settings not usable by this version: defaults, not saved', and after three such
    starts the version before comes back by itself: x6100-update status's last says 'rolled back' for the settings
    ('... taken back to ...: it could not use the settings file'), the version running the one before"""
    H.owner_gate("hands", "a version that cannot use the settings installed by the owner, taken back by itself")
    res = {}
    try:
        st0 = {n: json.loads(_ssh(r, "x6100-update status")) for n, r in _both(o)}
        which = {}

        def rolled():
            for n, r in _both(o):
                try:
                    st = json.loads(_ssh_q(r.host, "x6100-update status") or "{}")
                except ValueError:
                    continue
                last = st.get("last") or {}
                if last.get("result") == "rolled back" and last != (st0[n].get("last") or {}):
                    which["n"], which["st"] = n, st
                    return True
            return False
        with o.step("the owner's install of a version that cannot use the settings; its step back") as s:
            for n in o.r:
                o.planned[n] = "planned: the owner's version that cannot use the settings"
            o.changing += 1
            try:
                _owner(o, "install a version that cannot use these settings; let it start three times", rolled, 7200,
                       15)
                n = which["n"]
                time.sleep(20)
                _relink(o, n, "the version taken back")
            finally:
                o.changing -= 1
                for x in o.r:
                    o.planned.pop(x, None)
            st = which["st"]
            last = st.get("last") or {}
            res[n] = {"running": st.get("running"), "last": last.get("text"), "reason": last.get("reason")}
            if last.get("reason") != "settings" or "could not use the settings file" not in str(last.get("text")) or \
                    st.get("running") != st0[n].get("running"):
                raise Refused(f"{n}: the step back: {res[n]} (running before {st0[n].get('running')})")
            s.confirm(str(res[n]))
        return True, f"a version that could not use the settings was taken back: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- The owner's: the boot picture and the boot video, watched ----

def _make_video(secs, tmp):
    """A test pattern of secs seconds, made here with ffmpeg and fitted by tools/bootvideo/prepare.sh --portrait:
    (landscape, portrait) paths"""
    src = os.path.join(tmp, "src.mp4")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=duration={secs}:size=800x480:rate=30", "-pix_fmt", "yuv420p", src], check=True,
                   timeout=120)
    out = os.path.join(tmp, "bench.mp4")
    subprocess.run([os.path.join(TOP, "tools", "bootvideo", "prepare.sh"), "--portrait", src, out], check=True,
                   timeout=300, capture_output=True)
    return out, out[:-4] + "-portrait.mp4"


def _video_span(r):
    """This boot's video: from S00bootanim's end (the early start) to S94bootvideo's end, seconds; /tmp/bootvideo.log"""
    block, _, rotated = _boot_block(r)
    if rotated:
        raise Refused(f"{r.name}: {rotated}")
    t = {}
    for x in block:
        m = LINE_RX.match(x)
        if m and m.group(3) in ("S00bootanim end", "S94bootvideo start", "S94bootvideo end"):
            t[m.group(3)] = float(m.group(2))
    log = _ssh(r, "cat /tmp/bootvideo.log 2>/dev/null || echo NOLOG")
    return t, log


def t_owner_boot_look(o):
    """On each radio in turn, the owner restarting it twice and watching: (1) a 6 s test pattern of the bench's as
    /mnt/bootvideo.mp4 (and its portrait twin): the screen dark before it (no kernel logo, no U-Boot picture), the
    pattern, then the radio; the start trace's video span (S00bootanim's end to S94bootvideo's end) about 6 s, and the
    player's log there; (2) /mnt/bootvideo.off and an unreadable /mnt/bootlogo.png: no player ran (no /tmp/bootvideo.log,
    S94bootvideo at once), the built-in logo fades in from its corner's colour over ~3 s, 'CQ CQ' with the boot sound
    on. The owner's own video, picture and .off files kept in /mnt/bench_backups and put back after. LOOK: what the
    owner saw is theirs to pass"""
    H.owner_gate("hands", "each radio restarted twice by the owner, who watches its boot video and boot picture")
    res, tmp = {}, tempfile.mkdtemp(prefix="bench_bootvideo_")
    try:
        land, port = _make_video(6, tmp)
        for n, r in _both(o):
            out = res[n] = {}
            with _kept_mnt(r, ["/mnt/bootvideo.mp4", "/mnt/bootvideo-portrait.mp4", "/mnt/bootvideo.off",
                               "/mnt/bootlogo.png"], "bootlook"):
                for src, dst in ((land, "/mnt/bootvideo.mp4"), (port, "/mnt/bootvideo-portrait.mp4")):
                    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", src, f"root@{r.host}:{dst}"], check=True,
                                   timeout=120)
                with o.step(f"{n}: restart 1: the bench's 6 s video, the screen dark before it") as s, \
                        _planned(o, n, "the owner's restart: the boot video"):
                    _restart_watch(o, n, _boot_id(r.host), f"{n.upper()}: restart it (x6x00-reboot) and watch: dark, "
                                                           f"a 6 s test pattern, the radio", 1800)
                    time.sleep(15)
                    t, log = _video_span(r)
                    span = t.get("S94bootvideo end", 0) - t.get("S00bootanim end", 0)
                    out["video"] = {"span_s": round(span, 1), "log": "NOLOG" not in log}
                    _relink(o, n, "the boot video")
                    if "NOLOG" in log or not 4.0 <= span <= 12.0:
                        raise Refused(f"{n}: the video's span {span:.1f} s, the player's log {'none' if 'NOLOG' in log else 'there'}")
                    s.confirm(str(out["video"]))
                with o.step(f"{n}: restart 2: bootvideo.off, an unreadable bootlogo.png: no video, the built-in logo") \
                        as s, _planned(o, n, "the owner's restart: the boot picture"):
                    _ssh(r, "rm -f /mnt/bootvideo.mp4 /mnt/bootvideo-portrait.mp4; : > /mnt/bootvideo.off; "
                            "head -c 2048 /dev/urandom > /mnt/bootlogo.png")
                    _restart_watch(o, n, _boot_id(r.host), f"{n.upper()}: restart it and watch: the built-in logo fades "
                                                           f"in over ~3 s (CQ CQ with the boot sound)", 1800)
                    time.sleep(15)
                    t, log = _video_span(r)
                    span = t.get("S94bootvideo end", 0) - t.get("S94bootvideo start", 0)
                    out["off"] = {"player_log": "NOLOG" not in log, "S94bootvideo_s": round(span, 2)}
                    _relink(o, n, "the boot picture")
                    if "NOLOG" not in log or span > 1.0:
                        raise Refused(f"{n}: with bootvideo.off: {out['off']}")
                    s.confirm(str(out["off"]))
        return None, ("LOOK: the owner watched each radio start dark, play the bench's 6 s pattern, then fade the "
                      f"built-in logo in with bootvideo.off: the traced parts as wanted {res}"), res
    except (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError) as e:
        return False, str(e), res
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        oa.home_both(o)


# ---- The owner's: the battery, the base's warnings, no data from the base, the hand mic ----

def t_owner_low_battery(o):
    """The owner runs a radio on its battery alone (the supply off) down: at 10 % and under 'Battery N%: about M min
    left' (again within 70 s), from 5 % 'Battery N%: connect power' (screen pictures, battery_log.csv rows on battery);
    at its cut voltage (6.0 V, the X6200's 7.0 V) 'Low battery! Turning off in 30s', then it switches off; switched on
    again on the supply: DATA clean (data_fsck.log exit 0), the settings kept, the charger On (Settings > Info's
    External 'charging')"""
    H.owner_gate("hands", "a radio's battery run down off its supply by the owner, till it switches itself off")
    res = {}
    try:
        which = {}

        def low():
            for n, r in _both(o):
                b = int(r.state.get("bat", -1) if r.state.get("bat") is not None else -1)
                if 0 <= b <= 10:
                    which["n"] = n
                    return True
            return False
        with o.step("a radio on its battery alone at 10 %: its warnings") as s:
            _owner(o, "run a radio on its battery alone (supply off) till it is at 10 %", low, 6 * 3600, 30)
            n = which["n"]
            r = o.r[n]
            vals0 = {k: oa.cfg(r, k) for k in ("callsign", "qth")}
            t0 = time.time() - 5
            said = oa.wait_msg(r, t0, r"Battery \d+%: about \d+ min left|Battery \d+%: connect power", 130)
            p = oa.shot(o, r, "battery warning")
            rows = _ssh(r, "tail -3 /mnt/battery_log.csv").splitlines()
            res[n] = {"said": said, "log": rows[-1:], "on_screen": "BATTERY" in oa.ocr(p, psm=6, scale=2).upper()}
            if not rows or float(rows[-1].split(",")[3]) > 3.0:
                raise Refused(f"{n}: battery_log.csv's last row shows a supply: {rows[-1:]}")
            s.confirm(said)
        with o.step(f"{n}: at 5 % 'connect power'; at the cut 'Low battery! Turning off in 30s', then off") as s, \
                _planned(o, n, "the low-battery power-off"):
            t0 = time.time()
            said = oa.wait_msg(r, t0, r"Battery \d+%: connect power", 3 * 3600)
            off = oa.wait_msg(r, t0, r"Low battery! Turning off in 30s", 3 * 3600)
            oa.shot(o, r, "low battery off")
            boot0 = _boot_id(r.host)
            _owner(o, f"{n.upper()}: it switches itself off; then plug the supply and switch it on",
                   lambda: _boot_id(r.host) not in ("", boot0), 3 * 3600, 10)
            time.sleep(20)
            _relink(o, n, "the low-battery power-off")
            res[n].update({"connect": said, "off": off})
            s.confirm(f"{said!r}; {off!r}")
        with o.step(f"{n}: switched on again: DATA clean, the settings kept, the charger on") as s:
            fsck = _ssh(r, "tail -2 /mnt/data_fsck.log; true")
            vals1 = {k: oa.cfg(r, k) for k in ("callsign", "qth")}
            _settings(o, r, "Info")
            time.sleep(1)
            txt = ""
            for _ in range(4):
                txt += oa.ocr(oa.shot(o, r, "info external"), box=PAGE_BOX, psm=6, scale=2).upper()
                if "EXTERNAL" in txt:
                    break
                oa.turn(r, "mfk", 3, SET, rest=0.8)
            _close_settings(r)
            res[n].update({"fsck": " ".join(fsck.split())[-40:], "settings_kept": vals1 == vals0,
                           "charging": "CHARGING" in txt})
            if "exit 0" not in fsck or vals1 != vals0 or "CHARGING" not in txt:
                raise Refused(f"{n}: after the low-battery power-off: {res[n]}")
            s.confirm(str(res[n]))
        return True, f"the low-battery warnings and power-off: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _close_settings(r)
        oa.home_both(o)


def t_owner_dcin(o):
    """The owner sets the X6200's bench supply to 11.7 V with its battery low: the radio says 'Low battery, DC IN under
    12 V! Turning off in 30s.' (the supply under 12.0 V does not hold off the low-battery power-off), read off the
    screen too"""
    H.owner_gate("hands", "the X6200 on an 11.7 V supply with a low battery, set by the owner")
    r = o.r[H.B]
    res = {}
    try:
        with o.step("x6200: 11.7 V and a low battery: the warning") as s, _planned(o, H.B, "the DC IN power-off"):
            t0 = time.time()
            _owner(o, "X6200: supply 11.7 V, battery low (7.0 V): wait for its warning",
                   lambda: any("DC IN under" in t for t in oa.msgs_since(r, t0)), 4 * 3600, 5)
            said = next(t for t in oa.msgs_since(r, t0) if "DC IN under" in t)
            oa.shot(o, r, "dc in under 12 v")
            res["said"] = said
            if not re.search(r"Low battery, DC IN under 12 V! Turning off in 30s", said):
                raise Refused(f"x6200: said {said!r}")
            s.confirm(said)
        return True, f"the DC IN warning: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_base_warnings(o):
    """The owner brings on one of the X6200 base's conditions (a supply sagging under TX, heat, cold): its warning
    ('BATTERY HIGH TEMP!', 'BATTERY LOW TEMP!', 'PA HIGH TEMP!' or 'DCIN TOO LOW!') said when it comes on and again
    30 s later while it lasts"""
    H.owner_gate("hands", "an X6200 base warning brought on by the owner")
    r = o.r[H.B]
    res = {}
    rx = r"BATTERY HIGH TEMP!|BATTERY LOW TEMP!|PA HIGH TEMP!|DCIN TOO LOW!"
    try:
        with o.step("x6200: a base warning, and again 30 s later") as s:
            t0 = time.time()
            _owner(o, "X6200: bring on a base condition (sagging supply, heat) and hold it a minute",
                   lambda: any(re.search(rx, t) for t in oa.msgs_since(r, t0)), 4 * 3600, 3)
            first = [(at, t) for at, t in list(r.msgs) if at >= t0 and re.search(rx, t)][0]
            oa.shot(o, r, "base warning")
            again = oa.wait_msg(r, first[0] + 20, rx, 45)
            res = {"first": first[1], "again": again}
            s.confirm(str(res))
        return True, f"the base's warning said and repeated: {res}", res
    except CATCH as e:
        return False, str(e), res


def t_owner_battery_percent(o):
    """The owner brings a battery whose base lost count (charged with the radio off) into a radio: the % shown (the
    classic screen's top right, the remote's bat) is the voltage's where the base's is more than 25 points from it
    (from 7.3 V up on battery, 8.2 V up on a supply), compared with battery_log.csv's base % and voltage"""
    H.owner_gate("hands", "a battery whose base lost count, brought by the owner")
    import orch_cable as oc
    res = {}
    try:
        which = {}

        def ready():
            for n, r in _both(o):
                rows = _ssh_q(r.host, "tail -1 /mnt/battery_log.csv").split(",")
                if len(rows) > 3:
                    which[n] = rows
            return bool(which)
        _owner(o, "fit a battery whose base lost count (charged with the radio off), then wait a minute", ready, 3600,
               20)
        time.sleep(60)
        for n, r in _both(o):
            with o.step(f"{n}: the % shown against the base's and the voltage's") as s:
                rows = _ssh(r, "tail -1 /mnt/battery_log.csv").split(",")
                vbat, base_pct, vext = float(rows[1]), int(float(rows[2])), float(rows[3])
                oc.classic(r)
                time.sleep(1.5)
                p = oa.shot(o, r, "battery percent")
                m = re.search(r"(\d{1,3})\s?%", oa.ocr(p, box=(630, 30, 800, 62), psm=7, scale=3))
                shown = int(m.group(1)) if m else None
                res[n] = {"vbat": vbat, "vext": vext, "base_pct": base_pct, "shown": shown,
                          "state_bat": r.state.get("bat")}
                if shown is None:
                    raise Refused(f"{n}: no % read at the top right")
                on_supply = vext >= 3.0
                floor = 8.2 if on_supply else 7.3
                if abs(shown - base_pct) > 25 and vbat < floor:
                    raise Refused(f"{n}: shown {shown} % far from the base's {base_pct} % under {floor} V: {res[n]}")
                s.confirm(str(res[n]))
        return True, f"the battery % against the voltage: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_no_base_data(o):
    """The owner stops a radio's base sending (a fault brought on at the bench): after 30 s in RX (60 s after a start)
    four messages 'no data from the base' 4 s apart, base_i2c.log 'no data from the base for N ms'; the radio's TX
    refused meanwhile is not tried here (nothing keyed)"""
    H.owner_gate("hands", "a radio's base data stopped by the owner")
    res = {}
    try:
        n0 = {n: int(_ssh(r, "wc -l < /mnt/base_i2c.log 2>/dev/null || echo 0").strip() or 0) for n, r in _both(o)}
        t0 = time.time()
        which = {}

        def said():
            for n, r in _both(o):
                if sum(1 for t in oa.msgs_since(r, t0) if "no data from the base" in t.lower()) >= 1:
                    which["n"] = n
                    return True
            return False
        with o.step("a radio's base silent: its messages and its log") as s:
            _owner(o, "stop a radio's base from sending (the fault), hold it two minutes", said, 4 * 3600, 3)
            n = which["n"]
            r = o.r[n]
            time.sleep(25)
            msgs = [t for t in oa.msgs_since(r, t0) if "no data from the base" in t.lower()]
            log = _ssh(r, f"tail -n +{n0[n] + 1} /mnt/base_i2c.log | grep 'no data from the base for' | tail -1; true")
            oa.shot(o, r, "no base data")
            res[n] = {"messages": len(msgs), "first": msgs[:1], "log": log.strip()[-100:]}
            if len(msgs) < 2 or "no data from the base for" not in log:
                raise Refused(f"{n}: {res[n]}")
            s.confirm(str(res[n]))
        return True, f"no data from the base said: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_owner_hand_mic(o):
    """On each radio in turn, the owner records a voice message (MSG > Voice > Rec, Stop): with the hand mic plugged in
    a new file in /mnt/msg with sound in it (its peak over -40 dBFS); with the hand mic out the radio says 'No audio:
    recording uses the hand mic' and the file is silent. The test's two recordings removed after"""
    H.owner_gate("hands", "voice messages recorded by the owner with and without the hand mic")
    res = {}
    peak_py = ("import sys, wave, struct\nw = wave.open(sys.argv[1])\nd = w.readframes(w.getnframes())\n"
               "s = struct.unpack('<%dh' % (len(d) // 2), d[:len(d) // 2 * 2])\nprint('PEAK', max(abs(x) for x in s) if s "
               "else 0)\n")
    try:
        for n, r in _both(o):
            out = res[n] = {}
            have = set(_ssh(r, "ls /mnt/msg 2>/dev/null; true").split())
            new = []
            try:
                for label, plugged in (("with", True), ("without", False)):
                    with o.step(f"{n}: a voice message {label} the hand mic") as s:
                        t0 = time.time()
                        got = {}

                        def recorded():
                            now = set(_ssh_q(r.host, "ls /mnt/msg").split()) - have - set(new)
                            if now:
                                got["f"] = sorted(now)[-1]
                                return True
                            return False
                        _owner(o, f"{n.upper()}: {'plug in' if plugged else 'unplug'} the hand mic, MSG > Voice: Rec, "
                                  f"speak 5 s, Stop", recorded, 1800, 5)
                        time.sleep(3)
                        f = got["f"]
                        new.append(f)
                        bench.ssh(r.host, "cat > /tmp/bench_peak.py", timeout=10, input=peak_py)
                        pk = re.search(r"PEAK (\d+)", _ssh(r, f"python3 /tmp/bench_peak.py '/mnt/msg/{f}' 2>&1; true"))
                        peak = int(pk.group(1)) if pk else -1
                        quiet = [t for t in oa.msgs_since(r, t0) if "recording uses the hand mic" in t]
                        out[label] = {"file": f, "peak": peak, "said": quiet[:1]}
                        if plugged and peak < 330:
                            raise Refused(f"{n}: with the hand mic the recording is silent (peak {peak})")
                        if not plugged and (peak >= 330 or not quiet):
                            raise Refused(f"{n}: without the hand mic: peak {peak}, said {quiet[:1]}")
                        s.confirm(str(out[label]))
            finally:
                for f in new:
                    _ssh_q(r.host, f"rm -f '/mnt/msg/{f}'")
        return True, f"voice messages record from the hand mic only: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


COVERS = {
    "sys-boot-trace": (["start-trace-boot"], ["clock-chip-start", "data-partition-format", "found-on-system"]),
    "sys-update-on-disk": ([], ["system-update-ssh-install", "system-update-kernel-install",
                                "system-update-uboot-install", "system-update-boot-journal",
                                "system-update-restart-when-done", "system-update-restart-prompt",
                                "system-x6x00-reboot", "system-x6200-shutdown-poweroff", "system-update-boot-rollback",
                                "system-update-allow-unsigned-old-image", "system-update-kernel-uboot-tickboxes"]),
    "sys-updater-logic": (["system-update-room-check"], ["settings-version-rollback", "system-update-boot-journal"]),
    "sys-base-fw": (["system-x6200-base-fw-window"], ["f-system-base-firmware", "system-x6200-daily-base-check",
                                                      "system-x6200-base-fw-flash"]),
    "sys-base-fw-online": (["system-x6200-base-fw-get", "system-x6200-base-fw-check", "system-x6200-daily-base-check",
                            "f-system-base-firmware"], []),
    "sys-base-fw-flash": (["system-x6200-base-fw-flash"], []),
    "sys-x6100-base-dry-run": (["system-x6100-base-dry-run"], ["system-x6100-base-flash"]),
    "sys-x6100-base-flash": (["system-x6100-base-flash"], []),
    "sys-quick-qso": (["log-quick-qso"], []),
    "sys-quick-qso-spot": (["log-quick-qso-spot-call"], []),
    "sys-g90-build": (["gsoc-g90-build"], []),
    "sys-update-ask-no": (["system-update-apply-prompt"], ["system-update-install-settings",
                                                            "system-update-kernel-uboot-tickboxes"]),
    "sys-update-owner-yes": (["system-update-install-settings", "system-update-kernel-uboot-tickboxes"],
                             ["system-update-restart-when-done"]),
    "sys-owner-card-install": (["system-update-ssh-install", "system-update-kernel-install",
                                "system-update-uboot-install", "system-update-restart-prompt",
                                "system-update-restart-when-done"], []),
    "sys-owner-boot-rollback": (["system-update-boot-rollback"], []),
    "sys-owner-power-cut": (["system-update-boot-journal"], []),
    "sys-owner-reboot": (["system-x6x00-reboot"], ["start-trace-boot"]),
    "sys-owner-poweroff": (["system-x6200-shutdown-poweroff"], []),
    "sys-wr12-bypass": (["system-wr12-bypass-on-exit"], []),
    "sys-js8-wf-still": (["js8-waterfall-still"], []),
    "sys-cluster-status": (["cluster-status-line"], []),
    "sys-theme-font": (["theme-font-kept"], []),
    "sys-pair-code": (["pair-code-at-radio"], []),
    "sys-forget-all": (["sessions-forget-all"], []),
    "sys-broadcast-update": ([], ["settings-info-broadcast-list"]),
    "sys-gps-reconnect": (["gps-reconnect"], []),
    "sys-settings-defaults": (["settings-missing-defaults", "settings-unusable-defaults", "settings-not-readable"], []),
    "sys-factory-reset": (["settings-info-factory-reset"], []),
    "sys-ssh-keys-backup": ([], ["ssh-keys-restore-new-card", "ssh-fido-login"]),
    "sys-owner-new-card": (["ssh-keys-restore-new-card"], []),
    "sys-owner-fido": (["ssh-fido-login"], []),
    "sys-owner-clock": (["clock-chip-start"], []),
    "sys-owner-data-card": (["data-partition-format", "found-on-system"], []),
    "sys-owner-old-image": (["system-update-allow-unsigned-old-image"], []),
    "sys-owner-version-rollback": (["settings-version-rollback"], []),
    "sys-owner-boot-look": (["boot-video-own", "boot-video-off", "boot-picture-at-start", "boot-dark-before-video"], []),
    "sys-owner-low-battery": (["system-low-battery-warnings", "system-low-battery-poweroff"], []),
    "sys-owner-dcin": (["system-x6200-dcin-under-12v"], []),
    "sys-owner-base-warnings": (["system-x6200-base-warnings"], []),
    "sys-owner-battery-percent": (["system-battery-percent-from-voltage"], []),
    "sys-owner-no-base-data": ([], ["no-base-data-warnings"]),
    "sys-owner-hand-mic": (["voice-msg-hand-mic-only"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    return [
        Test("sys-boot-trace", "both RX", "read only: this boot's start-trace block (every init script, 'init scripts "
             "done'), the clock at boot, DATA mounted and checked", t_boot_trace, 30),
        Test("sys-update-on-disk", "both RX", "read only: the updater's commands, status, repository, the SD card's "
             "kernel and U-Boot as the journal says, bundle-info, the restarts and shutdowns traced", t_update_on_disk,
             60),
        Test("sys-updater-logic", "both RX", "the radio's own updater run in /tmp: the room check, the step back after "
             "three starts for the settings, an interrupted install and card write undone", t_updater_logic, 40),
        Test("sys-base-fw", "both RX", "F SYSTEM > BASE FIRMWARE: NOT SUPPORTED on the X6100; the X6200's window (this "
             "base, <- NOW, HERE) and its daily check off and silent", t_base_fw, 90),
        Test("sys-base-fw-online", "X6200", "internet: the base window's Check and Get, the daily check on (a look within "
             "11 min) and off again", t_base_fw_online, 1500),
        Test("sys-base-fw-flash", "X6200", "the owner flashes the X6200's base from its window; log, switch-on, "
             "Baseband", t_base_fw_flash, 2400),
        Test("sys-x6100-base-dry-run", "X6100", "flash.sh: an X6200 file refused; --dry-run into the X6100 base's "
             "bootloader and out, nothing written", t_x6100_base_dry_run, 300),
        Test("sys-x6100-base-flash", "X6100", "the owner's flash.sh --flash on the X6100: the GUI back in the same boot, "
             "Baseband names the file", t_x6100_base_flash, 3600),
        Test("sys-quick-qso", "both RX", "Log QSO (CW 1:2 > F5): 'QSO logged', the day's ADIF with freq, mode, time and "
             "reports, defaults 59/599; the day's file put back", t_quick_qso, 90),
        Test("sys-quick-qso-spot", "both RX", "a bench cluster's spots pre-fill Log QSO (1 kHz, none when two are "
             "close); POTA/SOTA references in the ADIF", t_quick_qso_spot, 240),
        Test("sys-g90-build", "this computer", "check_g90.sh: the GSOC/G90 build compiles and links", t_g90_build, 900),
        Test("sys-update-ask-no", "both, one at a time", "internet: Settings > Info > Update's question (version, commit, "
             "MD5, tick boxes), keys kept under page A, No applies nothing", t_update_ask_no, 900),
        Test("sys-update-owner-yes", "both, one at a time", "the owner's Yes: installed, back by itself, the card "
             "untouched unticked, settings kept", t_update_owner_yes, 2400),
        Test("sys-owner-card-install", "both, one at a time", "the owner's install --kernel --uboot --force: .prev kept, "
             "U-Boot read back, the restart box, its MFK restart, 'the bundle's already'", t_owner_card_install, 3600),
        Test("sys-owner-boot-rollback", "both, one at a time", "the owner's boot-rollback and restart: the kernel and "
             "U-Boot before", t_owner_boot_rollback, 2400),
        Test("sys-owner-power-cut", "both, one at a time", "the owner cuts the power mid kernel write: undone at the next "
             "start", t_owner_power_cut, 3600),
        Test("sys-owner-reboot", "both, one at a time", "the owner's x6x00-reboot: back by itself within 90/60 s, traced, "
             "the new boot complete", t_owner_reboot, 600),
        Test("sys-owner-poweroff", "X6200", "the owner's poweroff: off till POWER, 'the base's power off ... s' traced",
             t_owner_poweroff, 1200),
        Test("sys-wr12-bypass", "X6200", "the WR12 put back in bypass after a GUI kill and an S95gui restart",
             t_wr12_bypass, 90),
        Test("sys-js8-wf-still", "both RX", "the classic screen's waterfall stands still while JS8 is open (the GUI's "
             "count of its rows: none while open, some before and after; pictures on an older GUI), JS8's own moves",
             t_js8_wf_still, 240),
        Test("sys-cluster-status", "both RX", "internet: the Cluster app's status line says what the web Link card says, "
             "connected", t_cluster_status, 60),
        Test("sys-theme-font", "both", "a theme with its own font keeps it whatever font is chosen ('this theme has its "
             "own')", t_theme_font, 400),
        Test("sys-pair-code", "both", "Settings > General > Pair code: a code at once, a browser's paused pairing "
             "starts over", t_pair_code, 400),
        Test("sys-forget-all", "both, one at a time", "Forget all: every session gone, the next browser admin; put back "
             "by a GUI restart", t_forget_all, 600),
        Test("sys-broadcast-update", "both, one at a time", "internet: the broadcast list Update: 'updated: N stations, "
             "season', 'In use: ...'; put back", t_broadcast_update, 900),
        Test("sys-gps-reconnect", "both RX", "GPS: gpsd killed: the GUI connects again, starts gpsd, the arrow green",
             t_gps_reconnect, 600),
        Test("sys-settings-defaults", "both, one at a time", "params.db missing, unusable, unreadable: defaults and the "
             "right note, run and put back by the radio itself", t_settings_defaults, 1500),
        Test("sys-factory-reset", "both, one at a time", "Settings > Info > Reset...: the panel, the WiFi choice, an "
             "early release cancels, held 3 s resets; put back by the radio itself", t_factory_reset, 1200),
        Test("sys-ssh-keys-backup", "both RX", "read only: backup.tgz holds the live host key and authorized_keys; sshd "
             "takes FIDO2 keys, no passwords", t_ssh_keys_backup, 30),
        Test("sys-owner-new-card", "both, one at a time", "the owner's new card image: the same keys log in, the host key "
             "the same", t_owner_new_card, 7200),
        Test("sys-owner-fido", "both, one at a time", "the owner logs in with a FIDO2 security key", t_owner_fido, 1800),
        Test("sys-owner-clock", "both, one at a time", "off two minutes and on: the clock chip kept the time",
             t_owner_clock, 3600),
        Test("sys-owner-data-card", "both", "the owner's card work: DATA formatted or not touched, found_on_system",
             t_owner_data_card, 7200),
        Test("sys-owner-old-image", "both", "an old card image takes the fork's bundle once, then updates from the fork",
             t_owner_old_image, 7200),
        Test("sys-owner-version-rollback", "both", "a version that cannot use the settings taken back after three "
             "starts", t_owner_version_rollback, 7200),
        Test("sys-owner-boot-look", "both, one at a time", "the owner watches: the bench's boot video, bootvideo.off, the "
             "built-in logo (LOOK)", t_owner_boot_look, 2400),
        Test("sys-owner-low-battery", "both", "the owner runs a battery down: the warnings, the power-off, DATA clean "
             "and the charger on after", t_owner_low_battery, 14400),
        Test("sys-owner-dcin", "X6200", "the owner's 11.7 V supply with a low battery: 'DC IN under 12 V!'",
             t_owner_dcin, 3600),
        Test("sys-owner-base-warnings", "X6200", "the owner's base condition: its warning, again 30 s later",
             t_owner_base_warnings, 3600),
        Test("sys-owner-battery-percent", "both", "a battery whose base lost count: the % shown is the voltage's",
             t_owner_battery_percent, 1800),
        Test("sys-owner-no-base-data", "both", "the owner's base fault: 'no data from the base' messages and log",
             t_owner_no_base_data, 3600),
        Test("sys-owner-hand-mic", "both, one at a time", "the owner records voice messages: sound with the hand mic, "
             "'No audio' without", t_owner_hand_mic, 1800),
    ]
