"""The apps' features that a test covered only in part (2026-11-28, the coverage report's partly-tested app, Sentry
and SCAN CFG features: Field Ops, Weather, Channels, the first-start guide, FT8, Internet radio, the CW Trainer,
Flights, SSTV, the Sentry's pages and SCAN CFG, Bands, CB and single features of other apps): a test for each that
confirms the WHOLE feature (doing again what the partial test does where that is part of it), written against
features.json's how_to_confirm, the code in src/ and docs/MANUAL.md.

orch.py imports this module and sets H to itself (its Orch, over(), owner_gate, in_parallel, alike, A, B, W); tests()
gives the Test rows and COVERS the features each covers in full (orch's coverage map, keyed by the test's name
without its direction). Every test:
  - drives both radios alike through the remote (keys only in a window the test has seen, cfg NAME VALUE for
    settings, read back with cfg?), judging itself from the radio's own state, its message box, its files over SSH,
    its web API and, where nothing else shows it, OCR of a cropped box of its screenshot;
  - keeps every setting, file and log it changes and puts it back (files byte for byte, directories as a tar in
    /mnt/bench_backups), a GUI restart only by orch_cov_apps.gui_restart (stop, write, start in one command), declared;
  - transmits only where its role says TX: one radio at a time at 0.1 W (0.5 W at most where the feature's own
    check asks for it) through the bench's own over/session helpers and their gates, amateur bands only, never CB or
    GMRS (those are receive only, always), never the ATU's tune;
  - waits on the owner (H.owner_gate: internet, hands, bt, gps, hackrf) before anything that needs them: NOT RUN, never
    missing, the whole test written after the gate;
  - ends with every app closed and both radios on the Sentry's page A, on the last frequency (orch_cov_apps.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import datetime
import json
import math
import os
import queue
import re
import shlex
import statistics
import subprocess
import threading
import time
import zoneinfo

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets it)


# ---- shared by every part ----

def _mod(name):
    """Another bench module, its H set to the running orc's when orch.py has not (yet) done so"""
    m = __import__(name)
    if getattr(m, "H", 0) is None:
        m.H = H
    return m


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(o, n):
    return H.B if n == H.A else H.A


def _net(what):
    H.owner_gate("internet", what)


def _hands(what):
    H.owner_gate("hands", what)


def _banner(o, text, rs=None):
    """The owner's step on the radios' banner (and the console's events)"""
    o.st.ev(f"OWNER: {text}", "radio")
    for r in (rs or o.r.values()):
        r.send(f"banner OWNER: {text}"[:100])


def _mtime(r, path):
    """path's modification time on r (busybox date -r: the radios have no stat), 0 when it is not there; on /mnt (FAT)
    it counts in 2 s"""
    try:
        return int(oa.ssh(r, f"date -r {path} +%s 2>/dev/null || echo 0").strip() or 0)
    except (Refused, ValueError):
        return 0


def _json(r, path):
    """A JSON file on r, {} when it is not there or not JSON"""
    out = oa.ssh(r, f"cat {path} 2>/dev/null; true").strip()
    try:
        return json.loads(out) if out else {}
    except ValueError:
        return {}


def _err(e, res):
    """A refusal as the test's fail; the owner's gate (NOT RUN, never a fail) goes on up to the run"""
    if str(e).startswith("needs the owner's word"):
        raise e
    return False, str(e), res


# ======== Part a: the cable's features (one radio sending at 0.1 W, the other listening; each way a Test) ========
# CW Keyboard's on-screen keyboard, Field Ops' voice CQ, FT8's grid, CQ modifier, Hound and row colours, PSK's DX call
# and RST, SSTV's CALL CQ, TX Mode and Reply/Replay, SCAN CFG's STAY / GO ON AFTER and its styles on a signal

import subprocess as _a_sp

_A_LOG = "/tmp/x6100_log.txt"       # the GUI's stderr: SSTV's "TX: keying, <mode>", "VIS <mode>" lines
_A_FOX = "Q9TST"                    # the Fox the FT8 tests play through a radio's TCI (a test call: clean_log takes it)
_A_GRID = "JO22"                    # orch_cable.TEST_GRID: a test locator, not the station's
# The two radios' signals apart on purpose in the SCAN CFG tests: the listener's A moves its own dial, mode, filter,
# AGC, zoom and attenuator as it locks and looks; the sender keys _A_TONE_HZ under the carrier
_A_KEEP = ("freq", "mode", "filter", "flo", "fhi", "att", "pre", "agc", "zoom", "rfg")


def _a_oc():
    return _mod("orch_cable")


def _a_ft8_standard(c):
    """WSJT-X's standard call (its chkcall, as ft8lib patch 0002 packs one): 3 to 6 characters, one of the first two a
    letter, not starting with Q, a digit second or third, then one to three letters"""
    c = c.upper()
    if not 3 <= len(c) <= 6 or not (c[0].isalpha() or c[1].isalpha()) or c[0] == "Q":
        return False
    i1 = 2 if c[2].isdigit() else 1 if c[1].isdigit() else -1
    tail = c[i1 + 1:] if i1 > 0 else ""
    return i1 > 0 and 1 <= len(tail) <= 3 and tail.isalpha()


_A_OWN = "<own call>"               # how the owner's call is shown in says, steps and data


def _a_own_gate(s, what):
    """The owner's word for putting their own call on s for the test (the bench's Q calls are non-standard on purpose:
    WSJT-X's chkcall takes no call starting with Q, and a non-standard call's CQ carries no grid and no modifier, 'no
    QTH or modifier with this call'). A made-up standard call cannot stand in: left on a radio by a run cut off (its
    params written every 3 s), the next run's test call (bench.py testcall) would keep it in calls.json as the owner's
    own and lose theirs. Their own one left behind is kept as their own, as it should be. Raised outside the test's
    try: NOT RUN until ~/.config/x6x00-bench/owner_ok_own_call"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_own_call")):
        raise Refused(f"needs the owner's word: their own callsign on {s} for {what}, sent at 0.1 W into the cable, "
                      f"PSK Reporter off on both (owner_ok_own_call not there)")


def _a_own_call(o, n):
    """Radio n's own call as bench.py testcall kept it (calls.json), a standard FT8 one; both radios' PSK Reporter off
    (the test calls' rule: nothing heard here is spotted on the internet)"""
    call = str(bench.load_json(os.path.join(bench.STATE, "calls.json"), {}).get(n) or "").upper()
    if not call:
        raise Refused(f"{n}: no own call kept by bench.py testcall (calls.json)")
    if not _a_ft8_standard(call):
        raise Refused(f"{n}: the owner's own call is not a standard FT8 call: it carries no grid or modifier either")
    for m, r in o.r.items():
        if str(oa.cfg(r, "pskreporter")) not in ("0", "False", "false"):
            raise Refused(f"{m}: PSK Reporter on ({oa.cfg(r, 'pskreporter')!r}): the owner's call would be spotted")
    return call


def _a_hide(x, call):
    """x (a text, or data as JSON) with the owner's call shown as <own call>"""
    if isinstance(x, str):
        return x.replace(call, _A_OWN) if call else x
    try:
        return json.loads(json.dumps(x, default=str).replace(call, _A_OWN)) if call else x
    except (TypeError, ValueError):
        return x


def _a_log_n(r):
    try:
        return int(oa.ssh(r, f"grep -c '' {_A_LOG} 2>/dev/null || echo 0").strip().split()[0])
    except (Refused, ValueError, IndexError):
        return 0


def _a_log_since(r, n0, pattern):
    """The GUI log's lines matching pattern (grep -E) written since it had n0 lines (the whole log when it is shorter
    now: a GUI restart begins it again)"""
    n = _a_log_n(r)
    start = n0 + 1 if n >= n0 else 1
    out = oa.ssh(r, f"tail -n +{start} {_A_LOG} 2>/dev/null | grep -E '{pattern}'; true")
    return [x for x in out.splitlines() if x.strip()]


def _a_focus(r, timeout=3.0):
    """What the MFK's focus is on (the remote's "focus?", orch_cov_apps.focus): {kind, edit, text}"""
    return oa.focus(r, timeout)


def _a_keep_pic(o, label, paths):
    """Pictures fetched by the test (a received SSTV picture) kept with it, as the console's To look at"""
    with o.st.lock:
        if o.st.cur is not None:
            o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": label, "paths": paths})


def _a_fetch(o, r, path, label):
    """A file of r fetched into the run's folder: its local path"""
    oc = _a_oc()
    local = os.path.join(oc.run_dir(o), f"{label}_{r.name}_{os.path.basename(path)}")
    _a_sp.run(["scp", "-4", "-q", "-o", "BatchMode=yes", f"root@{r.host}:{path}", local], capture_output=True,
              timeout=60)
    if not os.path.exists(local):
        raise Refused(f"{r.name}: {path} not fetched")
    return local


class _ATxRec:
    """r's transmissions as they go, recorded by a thread every 0.1 s: [{on, off, next, txf}] (the FT8 app's message and
    TX offset at each key-down), while the test waits on other things (a Fox's message through the other radio)"""
    def __init__(self, r):
        self.r, self.ev, self.on = r, [], True
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        cur = None
        while self.on:
            tx = bool(self.r.tx)
            if tx and cur is None:
                cur = {"on": time.time(), "off": None, "next": bench.norm(self.r.ft8.get("next") or ""),
                       "txf": int(self.r.ft8.get("txf") or 0)}
                self.ev.append(cur)
            elif tx and cur is not None:
                cur["txf"] = int(self.r.ft8.get("txf") or cur["txf"])
            elif not tx and cur is not None:
                cur["off"] = time.time()
                cur = None
            time.sleep(0.1)

    def since(self, t0):
        return [e for e in list(self.ev) if e["on"] >= t0]

    def stop(self):
        self.on = False
        self.th.join(2)


# ---- CW Keyboard: the on-screen keyboard (cwkbd-onscreen-keyboard) ----

# LVGL's upper-case keyboard (lvgl lv_keyboard.c default_kb_map_uc), what text_popup.c's window shows with no keyboard
_A_KBD = ["1#", "Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", "BKSP",
          "abc", "A", "S", "D", "F", "G", "H", "J", "K", "L", "ENTER",
          "_", "-", "Z", "X", "C", "V", "B", "N", "M", ".", ",", ":",
          "KBD", "LEFT", " ", "RIGHT", "OK"]
_A_KBD_TEXT = "TEST TEST"
_A_CWK = ("CW Keyboard",)


def _a_osk_open(r, secs=3.0):
    """r's on-screen keyboard open: the MFK's focus on its keys (a button matrix: kind object, no text, in edit), not
    on the CW Keyboard's own panel (its labels' text) or a text box (a keyboard plugged in: no keys on the screen)"""
    end = time.time() + secs
    f = {}
    while time.time() < end:
        f = _a_focus(r)
        if f.get("kind") == "object" and not (f.get("text") or "").strip():
            return True, f
        time.sleep(0.3)
    return False, f


def _a_osk_go(r, at, key):
    """The keyboard's selection from index at to key by the MFK (the shorter way round its 40 keys); the new index"""
    want = _A_KBD.index(key)
    d = (want - at) % len(_A_KBD)
    if d > len(_A_KBD) // 2:
        d -= len(_A_KBD)
    if d:
        _a_oc().turn(r, "mfk", d, _A_CWK, rest=0.4)
    return want


def t_a_cwkbd_osk(o, s, l):
    """The CW Keyboard with no keyboard, Live off, at 0.1 W in CW on 14.040: an MFK press with the line empty opens the
    on-screen keyboard (the MFK's focus on its keys); a letter picked, then its keyboard key: closed, nothing keyed and
    nothing left on the line (Send with the line empty opens the keyboard again, sending nothing); 'TEST TEST' picked
    key by key with the MFK and its press, nothing keyed before OK; OK keys the line and the listener's decoder prints
    TEST. The first turn goes left: from no key chosen or from the first, it lands on OK (the last), so every walk after
    it is exact"""
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        oc.ensure_alike(o, oc.F_CW, 4, agc=oc.cw_agc(s))
        with oc.cfg_kept(S, {"cw_live": 0, "key_speed": 20}):
            o.changing += 1
            try:
                oc.open_app(S, 117, "CW Keyboard")
                bench.ensure(S, {"freq": oc.F_CW, "mode": 4})
            finally:
                o.changing -= 1
            H.alike(o, ("freq", "mode"))
            with oc.session(o, f"cwkbd-whole-osk {s}>{l}", [s], oc.F_CW) as watch:
                oc.role(o, s)
                with o.step(f"{s}: an MFK press with the line empty opens the on-screen keyboard") as st:
                    oc.press(S, "MFK", _A_CWK, rest=1.0)
                    ok, f = _a_osk_open(S)
                    oc.snap(o, f"cwkbd-whole-osk {s}: the on-screen keyboard (MFK press)")
                    if not ok:
                        if f.get("kind") == "textarea":
                            raise Refused(f"{s}: the MFK press opened a text box with no keys on the screen: a USB or "
                                          f"Bluetooth keyboard is connected (the on-screen keyboard is for none): {f}")
                        raise Refused(f"{s}: no on-screen keyboard after the MFK press (focus {f})")
                    res["mfk"] = f
                    st.confirm(f"focus on the keys ({f})")
                with o.step(f"{s}: 'E' picked, then the keyboard key: closed, nothing keyed, the line empty") as st:
                    t0 = time.time()
                    oc.turn(S, "mfk", -1, _A_CWK, rest=0.4)         # OK, whichever key was chosen
                    at = _a_osk_go(S, len(_A_KBD) - 1, "E")
                    oc.press(S, "MFK", _A_CWK, rest=0.5)
                    at = _a_osk_go(S, at, "KBD")
                    oc.press(S, "MFK", _A_CWK, rest=1.0)
                    still, f = _a_osk_open(S, 1.0)
                    time.sleep(2.0)
                    if still:
                        raise Refused(f"{s}: the keyboard key left the on-screen keyboard open ({f})")
                    if oc.tx_spans(S, t0):
                        raise Refused(f"{s} keyed after the keyboard key (it closes without sending)")
                    t1 = time.time()
                    k = oa.fkey_of(S, r"^Send$")
                    if not k:
                        raise Refused(f"{s}: no Send button ({[oa.flat(x) for x in oa.fkeys(S)[0]]})")
                    oc.press(S, k, _A_CWK, rest=1.0)
                    ok, f = _a_osk_open(S)
                    time.sleep(1.5)
                    if oc.tx_spans(S, t1):
                        raise Refused(f"{s}: Send keyed something: the 'E' was left on the line by the keyboard key")
                    if not ok:
                        raise Refused(f"{s}: Send with the line empty did not open the on-screen keyboard ({f})")
                    res["send"] = f
                    st.confirm("closed with nothing keyed; Send with the empty line opened the keys again")
                with o.step(f"{s}: {_A_KBD_TEXT!r} picked key by key: nothing keyed before OK") as st:
                    t2 = time.time()
                    oc.turn(S, "mfk", -1, _A_CWK, rest=0.4)         # a new keyboard: OK first again
                    at = len(_A_KBD) - 1
                    for ch in _A_KBD_TEXT:
                        at = _a_osk_go(S, at, ch)
                        oc.press(S, "MFK", _A_CWK, rest=0.4)
                    time.sleep(1.0)
                    if oc.tx_spans(S, t2):
                        raise Refused(f"{s} keyed while the line was typed (Live off: nothing before OK)")
                    oc.snap(o, f"cwkbd-whole-osk {s}: the line typed, before OK")
                    st.confirm("typed, nothing keyed")
                with o.step(f"{s}: OK keys the line; {l}'s decoder prints TEST") as st:
                    L.cw = ""
                    rec = None
                    try:        # the listener's audio of the over (its TCI: what its decoder heard), for a replay
                        from tones import TciRx
                        rec = TciRx(L.host)
                    except (Refused, OSError) as e:
                        o.st.ev(f"{l}: its audio not recorded for the over ({e})", "info")
                    t3 = time.time()
                    try:
                        _a_osk_go(S, at, "OK")
                        oc.press(S, "MFK", _A_CWK, rest=0.2)
                        S.wait("the line on the air", lambda: S.tx or watch.why, 5)
                        oc.wait_quiet(S, quiet=2.5, limit=30, watch=watch)
                        text = oc.cw_settled(L)
                        if rec is not None:
                            x, _ = rec.audio(t3, time.time())
                            res["wav"] = H.save_wav(o, x, f"cwkbd_osk_{s}_to_{l}_{time.strftime('%H%M%S')}.wav") \
                                if len(x) else None
                    finally:
                        if rec is not None:
                            rec.close()
                    res.update(decoded=text, keyed=len(oc.tx_spans(S, t3)),
                               heard=(watch.heard_db.get(s) or [None])[-1])
                    if "TEST" not in text:
                        # a fresh decoder on the same audio (tools/cw_replay): the signal's fault, or the radio's
                        # decoder's state before the over (12-05: the X6100 printed nothing of a 3.5 s over)
                        res["replay"], res["replay_wpm"] = oc.replay_text(res.get("wav"))
                        raise Refused(f"{l} decoded {text!r} (wanted TEST from {_A_KBD_TEXT!r}; heard "
                                      f"{res['heard']} dB; a fresh decoder on its audio: {res['replay']!r} at "
                                      f"{res['replay_wpm']} WPM)")
                    st.confirm(f"{l} decoded {text!r}")
        return True, (f"{s}'s on-screen keyboard: opened by the MFK press and by Send on an empty line, the KBD key "
                      f"closed it with nothing sent, {_A_KBD_TEXT!r} picked by the MFK keyed only at OK: {l} decoded "
                      f"{res['decoded']!r}"), res
    except Refused as e:
        return _err(e, res)
    finally:
        oc.home(o, S)


# ---- Field Ops: the voice CQ in SSB (field-cq-ssb-voice) ----

_A_VOICE = "/mnt/msg/CQ SOTA.mp3"           # Rec CQ's file for SOTA (dialog_field.c cq_cb: "CQ <programme>")
_A_VOICE_KEEP = "/mnt/bench_backups/field_cq_sota.mp3"


def _a_steps_mp3(o, label):
    """orch's stepped tones (step_plan: 600, 1000, 1500, 2100, 2400 Hz, 0.5 s each, the lead and tail silent) as a
    16 kHz MP3 made here (ffmpeg): the voice CQ the listener must be shown to hear in order"""
    import wave
    import numpy as np
    oc = _a_oc()
    fs = 16000
    parts = []
    for hz, sec in H.step_plan():
        n = int(sec * fs)
        x = np.zeros(n) if not hz else 0.5 * np.sin(2 * np.pi * hz * np.arange(n) / fs)
        if hz:
            k = int(0.02 * fs)
            x[:k] *= np.linspace(0, 1, k)
            x[-k:] *= np.linspace(1, 0, k)
        parts.append(x)
    x = np.concatenate(parts + [np.zeros(int(0.5 * fs))])
    wav = os.path.join(oc.run_dir(o), f"{label}.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    mp3 = wav[:-4] + ".mp3"
    _a_sp.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-ar", "16000", "-ac", "1", mp3], check=True)
    if not os.path.getsize(mp3):
        raise Refused("the test's MP3 came out empty (ffmpeg)")
    return mp3, len(x) / fs


def t_a_field_voice_cq(o, s, l):
    """Field Ops in a SOTA activation (staged, as field-cq does), USB on 14.200 at 0.1 W, the voice CQ 'CQ SOTA' a
    stepped-tone MP3 put in /mnt/msg for the test (the owner's own kept aside, put back): CQ says 'CQ: sending "CQ
    SOTA"' and keys s for the file's length, its TX meters coming ('t' lines); the listener's S-meter rises over its
    quiet and its own audio (TCI) has every step in order (orch's find_steps). CQ again while it plays stops it"""
    from tones import TciRx
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    res = {}
    names = ("Field",)
    made = None
    try:
        mp3, secs = _a_steps_mp3(o, f"field_voice_cq_{s}")
        made = oa.ssh(S, "[ -d /mnt/msg ] && echo had || { mkdir -p /mnt/msg && echo made; }").strip()
        oa.ssh(S, f"mkdir -p /mnt/bench_backups; rm -f {_A_VOICE_KEEP}; [ -f '{_A_VOICE}' ] && cp -p '{_A_VOICE}' "
                  f"{_A_VOICE_KEEP}; true")
        _a_sp.run(["scp", "-4", "-q", "-o", "BatchMode=yes", mp3, f"root@{S.host}:/tmp/bench_cq_sota.mp3"], check=True)
        oa.ssh(S, f"mv /tmp/bench_cq_sota.mp3 '{_A_VOICE}'")
        res["voice"] = f"{secs:.1f} s"
        oc.ensure_alike(o, oc.F_USB, 2)
        with oc.field_staged(o, s, oc.field_sota(time.time()), "a bench SOTA activation, its voice CQ"), \
                oc.session(o, f"field-whole-cq-voice {s}>{l}", [s], oc.F_USB) as watch:
            oc.role(o, s)
            oc.ensure_alike(o, oc.F_USB, 2)
            o.changing += 1
            try:
                oc.open_app(S, 118, "Field")
                bench.ensure(S, {"freq": oc.F_USB, "mode": 2})
            finally:
                o.changing -= 1
            H.alike(o, ("freq", "mode"))
            k = oa.fkey_of(S, r"^CQ$")
            if not k:
                raise Refused(f"{s}: no CQ button on the activation's page ({[oa.flat(x) for x in oa.fkeys(S)[0]]})")
            with o.step(f"{s}'s CQ in USB: the voice CQ on the air, {l} hears every step") as st:
                rx = TciRx(L.host)
                try:
                    t0 = time.time()
                    m0 = oc.meters(L, t0 - 3, t0)
                    oc.press(S, k, names, rest=0.2)
                    said = oc.wait_msg(S, t0, r'CQ: sending "CQ SOTA"', 4)
                    S.wait("the voice CQ on the air", lambda: S.tx or watch.why, 5)
                    on = time.time()
                    S.wait("its end", lambda: not S.tx or watch.why, secs + 8)
                    off = time.time()
                    time.sleep(1.0)
                    x, _ = rx.audio(t0, time.time())
                finally:
                    rx.close()
                if watch.why:
                    raise Refused(watch.why)
                m1 = oc.meters(L, on + 0.3, off)
                tl = oc.t_frames(S, on, off)
                found, off_a, steps, seen = H.find_steps(x) if len(x) > H.FS else (False, 0, [], [])
                wav = H.save_wav(o, x, f"field_voice_cq_{s}_to_{l}.wav") if len(x) else None
                q = sorted(m0)[len(m0) // 2] if m0 else None
                res.update(said=said, on_s=round(off - on, 1), t_lines=len(tl), meter_quiet=q,
                           meter_max=max(m1) if m1 else None, steps=steps, wav=wav)
                if not tl:
                    raise Refused(f"{s}: no TX meter lines ('t') while it played the voice CQ")
                if not m1 or (q is not None and max(m1) < q + 10):
                    raise Refused(f"{l}'s S-meter did not rise during the voice CQ (quiet {q}, at most "
                                  f"{max(m1) if m1 else None})")
                if not found:
                    raise Refused(f"{l}'s audio has not every step of the voice CQ in order: {steps or seen[:6]}")
                if abs((off - on) - secs) > 3.0:
                    raise Refused(f"{s} on the air {off - on:.1f} s for a {secs:.1f} s voice CQ")
                st.confirm(f"{said!r}; on {off - on:.1f} s, {len(tl)} 't' lines; {l}'s S-meter {q} -> {max(m1)}; "
                           f"every step heard, offset {off_a:+d} Hz")
            with o.step(f"{s}: CQ again while it plays stops it") as st:
                t1 = time.time()
                oc.press(S, k, names, rest=0.2)
                S.wait("the voice CQ on the air again", lambda: S.tx or watch.why, 5)
                time.sleep(1.0)
                t_p = time.time()
                oc.press(S, k, names, rest=0.1)
                S.wait("stopped by the second press", lambda: not S.tx, 3)
                res["stop_s"] = round(time.time() - t_p, 1)
                res["second_on_s"] = round(t_p - t1, 1)
                st.confirm(f"stopped {res['stop_s']} s after the press")
        return True, (f"Field Ops' voice CQ in USB: {res['said']!r}, {res['on_s']} s on the air ({res['t_lines']} TX "
                      f"meter lines), {l}'s S-meter {res['meter_quiet']} -> {res['meter_max']} and every step in its "
                      f"audio; CQ again stopped it in {res['stop_s']} s"), res
    except (Refused, _a_sp.CalledProcessError) as e:
        return _err(e, res)
    finally:
        try:
            oa.ssh(S, f"rm -f '{_A_VOICE}' /tmp/bench_cq_sota.mp3; [ -f {_A_VOICE_KEEP} ] && "
                      f"mv {_A_VOICE_KEEP} '{_A_VOICE}'; true")
            if made == "made":
                oa.ssh(S, "rmdir /mnt/msg 2>/dev/null; true")
        except (Refused, OSError) as e:
            o.st.ev(f"{s}: the voice CQ file not put back: {e}", "bad")
        oc.home(o, S)


# ---- FT8: messages through a radio's TCI in a chosen period ----

def _a_ft8_msg(o, S, text, watch, hz=1500, even=None):
    """An FT8 message (gen_ft8's, at hz) keyed through S's TCI in its next slot (orch_cable.ft8_tci_msg's way), in the
    first period of the half minute (even: :00, :30, the Fox's) or the second (odd: :15, :45) when asked: (on, off)"""
    import numpy as np
    import digimodes
    import suite_air_b as ab
    oc = _a_oc()
    x = ab.gen_ft8_24k(o.c, text, hz, oc.run_dir(o))
    on = np.flatnonzero(np.abs(x) > 1e-3 * max(np.abs(x).max(), 1e-9))
    x = x[max(0, on[0] - int(ab.FT8_LEAD * ab.FAX_FS)):on[-1] + int(0.1 * ab.FAX_FS)]
    x = 0.45 * x / max(np.abs(x).max(), 1e-9)
    local = os.path.join(oc.run_dir(o), f"ft8msg_{S.name}.raw")
    secs = digimodes.write_raw(x, local)
    _a_sp.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{S.host}:/tmp/bench_ft8msg.raw"], check=True)
    _a_sp.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(oc.HERE, "tci_tone_tx.py"),
               f"root@{S.host}:/tmp/tci_tone_tx.py"], check=True)
    off = ab.radio_offset(S.host) or 0.0
    slot = math.ceil((time.time() + off + 3.0) / 15.0) * 15.0
    if even is not None and (int(round(slot)) // 15) % 2 != (0 if even else 1):
        slot += 15.0
    _, t0, t1 = ab.tci_play(S, "/tmp/bench_ft8msg.raw", secs + 2, watch,
                            radio_at=slot + 0.5 - ab.FT8_LEAD - ab.FT8_KEY_LAG)
    S.wait("off the air (the TCI tail)", lambda: not S.tx, 5)
    return t0, time.time()


def _a_rows(L, n0, pred, secs=12.0):
    """L's FT8 rows since n0 that pred(row) takes, waited for up to secs"""
    end = time.time() + secs
    while True:
        got = [r for r in L.rows[n0:] if pred(r)]
        if got or time.time() > end:
            return got
        time.sleep(0.3)


def _a_row_said(L, n0, needle, secs=10.0):
    """An info row of L's FT8 list since n0 with needle in it (add_info's: 'Hound: QSO with ... logged'), in any case:
    bench.msg gives the row in capitals (12-05: 'no answer from' never matched, both Hound tests failed on it)"""
    want = bench.norm(needle)
    got = _a_rows(L, n0, lambda r: want in bench.msg(r), secs)
    return bench.msg(got[-1]) if got else None


def _a_odd(t):
    """A transmission that began at t (epoch) in the second period of its half minute (:15, :45)"""
    return 14.0 <= t % 30 < 29.5


# ---- FT8: the grid (ft8-grid-4char) ----

def t_a_ft8_grid(o, s, l):
    """FT8 with a standard call on s (the owner's own, by their word: a non-standard one carries no grid at all), its
    QTH 'jo22ab' (a test square): its CQ decoded by l as 'CQ <call> JO22' (the square, in capitals); its answer to a CQ
    l plays through its TCI ('CQ Q8TST JO33': a test call) as 'Q8TST <call> JO22'; with Hound on
    its call to a Fox l plays ('CQ Q9TST JO33', first period) as 'Q9TST <call> JO22'; the QTH 'JO' (2 characters):
    'CQ <call>' with no grid. Callsign, QTH and Hound as found after (the test calls set first: the run's own)"""
    _a_own_gate(s, "FT8's grid in a CQ, an answer and a Hound call")
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    third, fox = "Q8TST", "Q9TST"
    res = {}
    call = ""
    try:
        H.test_calls(o)                 # the test calls first: the run's own, kept in calls.json by bench.py testcall
        call = _a_own_call(o, s)
        cv = _A_OWN

        def heard(n0, label):
            got = [bench.msg(r) for r in _a_rows(L, n0, lambda r: call in bench.msg(r))]
            res[label] = [_a_hide(x, call) for x in got]
            return got
        with contextlib.ExitStack() as ex:
            ex.enter_context(oc.cfg_kept(S, {"callsign": call}))
            qth = "jo22ab"              # a lower-case QTH goes as JO22 (MANUAL); a validator that refuses it: capitals
            try:
                ex.enter_context(oc.cfg_kept(S, {"qth": qth}))
            except Refused:
                qth = "JO22AB"
                ex.enter_context(oc.cfg_kept(S, {"qth": qth}))
            with oc.ft8_pair(o, f"ft8-whole-cq-grid {s}>{l}") as watch:
                with o.step(f"{s}'s CQ (QTH {qth}): {l} decodes 'CQ {cv} JO22'") as st:
                    oc.role(o, s)
                    n0 = len(L.rows)
                    H.ft8_send(o, S, L, watch, "ft8 cq", "ft8-whole-cq-grid CQ", oc.F_FT8)
                    if f"CQ {call} JO22" not in heard(n0, "cq"):
                        raise Refused(f"{l} decoded {res['cq']}, not 'CQ {cv} JO22'")
                    st.confirm(str(res["cq"]))
                with o.step(f"{s} answers {l}'s 'CQ {third} JO33': '{third} {cv} JO22'") as st:
                    oc.role(o, l)
                    n1 = len(S.rows)
                    _a_ft8_msg(o, L, f"CQ {third} JO33", watch)
                    rows = _a_rows(S, n1, lambda r: bench.msg(r).startswith(f"CQ {third}"))
                    if not rows:
                        raise Refused(f"{s} did not decode 'CQ {third} JO33'")
                    oc.role(o, s)
                    n0 = len(L.rows)
                    H.ft8_send(o, S, L, watch, f"ft8 reply {rows[-1]['id']}", "ft8-whole-cq-grid answer", oc.F_FT8)
                    if f"{third} {call} JO22" not in heard(n0, "answer"):
                        raise Refused(f"{l} decoded {res['answer']}, not '{third} {cv} JO22'")
                    st.confirm(str(res["answer"]))
                with o.step(f"{s} in Hound mode calls {l}'s Fox '{fox}': '{fox} {cv} JO22'") as st:
                    S.send("ft8 hound")
                    S.wait("Hound on", lambda: S.ft8.get("hound"), 4)
                    oc.role(o, l)
                    n1 = len(S.rows)
                    _a_ft8_msg(o, L, f"CQ {fox} JO33", watch, hz=700, even=True)
                    rows = _a_rows(S, n1, lambda r: bench.msg(r).startswith(f"CQ {fox}"))
                    if not rows:
                        raise Refused(f"{s} did not decode the Fox's 'CQ {fox} JO33'")
                    oc.role(o, s)
                    n0 = len(L.rows)
                    H.ft8_send(o, S, L, watch, f"ft8 reply {rows[-1]['id']}", "ft8-whole-cq-grid hound", oc.F_FT8)
                    got = heard(n0, "hound")
                    S.send("ft8 hound")
                    S.wait("Hound off", lambda: not S.ft8.get("hound"), 4)
                    if f"{fox} {call} JO22" not in got:
                        raise Refused(f"{l} decoded {res['hound']}, not '{fox} {cv} JO22'")
                    st.confirm(str(res["hound"]))
                with o.step(f"{s}'s QTH 'JO': its CQ 'CQ {cv}', no grid") as st:
                    bench.cfg_set(S, "qth", "JO")
                    if str(oa.cfg(S, "qth")).upper() != "JO":
                        raise Refused(f"{s}: the QTH reads {oa.cfg(S, 'qth')!r} after 'JO'")
                    oc.role(o, s)
                    n0 = len(L.rows)
                    H.ft8_send(o, S, L, watch, "ft8 cq", "ft8-whole-cq-grid CQ JO", oc.F_FT8)
                    if f"CQ {call}" not in heard(n0, "two"):
                        raise Refused(f"{l} decoded {res['two']}, not 'CQ {cv}' alone")
                    st.confirm(str(res["two"]))
        return True, (f"{s}'s grid in FT8 (QTH {qth}): CQ {res['cq'][-1]!r}, answer {res['answer'][-1]!r}, Hound call "
                      f"{res['hound'][-1]!r}; QTH JO: {res['two'][-1]!r}"), _a_hide(res, call)
    except Refused as e:
        return False, _a_hide(str(e), call), _a_hide(res, call)
    finally:
        try:
            if S.ft8.get("hound"):
                S.send("ft8 hound")
        except Exception:  # noqa: BLE001
            pass


# ---- FT8: CQ Modifier (ft8-cq-modifier) ----

def _a_cq_mod(S, text):
    """FT8's CQ Modifier button (page 4) pressed, text typed into its window (the remote's type: the text and Enter)"""
    oa.press(S, oa._to_label(S, r"^CQ Modifier", ("FT8",)), ("FT8",), rest=1.0)
    S.send(f"type {text}")
    time.sleep(1.2)


def t_a_ft8_cq_modifier(o, s, l):
    """FT8 with a standard call on s (the owner's own, by their word), QTH JO22 (a test square): the CQ Modifier button
    and its window set POTA (read back by cfg? ft8_cq_modifier): s's CQ decoded by l as 'CQ POTA <call> JO22', a CQ
    with the POTA tag; DX: 'CQ DX <call> JO22'; a modifier FT8 cannot carry (9 letters) refused, 'Unsupported CQ
    modifier', the setting kept; none: the plain 'CQ <call> JO22'. Callsign, QTH and modifier as found after"""
    _a_own_gate(s, "FT8's CQ modifier")
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    res = {}
    call = ""
    try:
        H.test_calls(o)
        call = _a_own_call(o, s)
        cv = _A_OWN
        found = str(oa.cfg(S, "ft8_cq_modifier") or "")
        with oc.cfg_kept(S, {"callsign": call, "qth": _A_GRID}), oc.cfg_kept(S, {"ft8_cq_modifier": found}):
            with oc.ft8_pair(o, f"ft8-whole-cq-modifier {s}>{l}", senders=[s]) as watch:
                oc.role(o, s)
                for mod, tag in (("POTA", 1), ("DX", 0)):
                    want = f"CQ {mod} {call} {_A_GRID}"
                    with o.step(f"CQ Modifier {mod} by its button; {l} decodes 'CQ {mod} {cv} {_A_GRID}'") as st:
                        _a_cq_mod(S, mod)
                        oa.wait_cfg(S, f"the modifier {mod}", lambda v, m=mod: str(v) == m, "ft8_cq_modifier")
                        n0 = len(L.rows)
                        H.ft8_send(o, S, L, watch, "ft8 cq", f"ft8-whole-cq-modifier {mod}", oc.F_FT8)
                        rows = _a_rows(L, n0, lambda r: call in bench.msg(r))
                        got = [(bench.msg(r), r.get("t"), r.get("p")) for r in rows]
                        res[mod] = _a_hide(got, call)
                        hit = [g for g in got if g[0] == want]
                        if not hit:
                            raise Refused(f"{l} decoded {res[mod]}, not 'CQ {mod} {cv} {_A_GRID}'")
                        if hit[-1][1] != 3 or int(hit[-1][2] or 0) != tag:
                            raise Refused(f"'CQ {mod} {cv}': row kind {hit[-1][1]} (3, a CQ, wanted), POTA tag "
                                          f"{hit[-1][2]} ({tag} wanted)")
                        st.confirm(str(res[mod][-1]))
                with o.step("a 9-letter modifier refused, the setting kept") as st:
                    t0 = time.time()
                    _a_cq_mod(S, "TOOLONGXX")
                    said = oc.wait_msg(S, t0, r"Unsupported CQ modifier", 4)
                    S.send("type DX")               # the window stays open after the refusal: closed by a good one
                    time.sleep(1.0)
                    if str(oa.cfg(S, "ft8_cq_modifier")) != "DX":
                        raise Refused(f"the modifier reads {oa.cfg(S, 'ft8_cq_modifier')!r} after the refusal")
                    res["refused"] = said
                    st.confirm(said)
                with o.step(f"no modifier: {l} decodes 'CQ {cv} {_A_GRID}'") as st:
                    bench.cfg_set(S, "ft8_cq_modifier", "")
                    n0 = len(L.rows)
                    H.ft8_send(o, S, L, watch, "ft8 cq", "ft8-whole-cq-modifier none", oc.F_FT8)
                    got = [bench.msg(r) for r in _a_rows(L, n0, lambda r: call in bench.msg(r))]
                    res["none"] = _a_hide(got, call)
                    if f"CQ {call} {_A_GRID}" not in got:
                        raise Refused(f"{l} decoded {res['none']}, not the plain CQ")
                    st.confirm(str(res["none"]))
        return True, (f"CQ Modifier on {s}: POTA {res['POTA'][-1]}, DX {res['DX'][-1]}, a 9-letter one refused "
                      f"({res['refused']!r}), none {res['none'][-1]!r}"), res
    except Refused as e:
        return False, _a_hide(str(e), call), _a_hide(res, call)


# ---- FT8: Hound (ft8-hound-mode) ----

def _a_hound_call(o, S, L, watch, fox_hz, label):
    """S plays the Fox's CQ (first period, at fox_hz); L, Hound on, presses it: (when it was pressed, the CQ's row). The
    two radios' roles both TX the while: L calls by itself in the second periods, S keys in the first"""
    n0 = len(L.rows)
    _a_ft8_msg(o, S, f"CQ {_A_FOX} {_A_GRID}", watch, hz=fox_hz, even=True)
    rows = _a_rows(L, n0, lambda r: bench.msg(r).startswith(f"CQ {_A_FOX}"))
    if not rows:
        raise Refused(f"{L.name} did not decode the Fox's CQ ({label})")
    t0 = time.time()
    L.send(f"ft8 reply {rows[-1]['id']}")
    return t0, rows[-1]


def _a_wait_tx(rec, t0, n, secs, watch=None):
    """Until rec has n transmissions begun since t0 (each ended), up to secs: the list"""
    end = time.time() + secs
    while time.time() < end:
        got = [e for e in rec.since(t0) if e["off"]]
        if len(got) >= n or (watch is not None and watch.why):
            return got
        time.sleep(0.3)
    return [e for e in rec.since(t0) if e["off"]]


def t_a_ft8_hound(o, s, l):
    """FT8's Hound mode on l, s playing the Fox through its TCI ('CQ Q9TST JO22' in the first period at 500 Hz; its
    reports and RR73 in the plain forms 'Q?TST Q9TST -12', 'Q?TST Q9TST RR73': this computer has no encoder for the
    multi-stream message), at 0.1 W, the two taking turns by period:
      - Hound off as the app opens; on: TX CQ refused ('No CQ in Hound mode'), Hold on and the offset 600 Hz;
      - the Fox's CQ pressed: l calls in the second period (:15/:45) at 1000-3000 Hz (Hold changing nothing), its call
        reaching the Fox only as a hash (l's test call is non-standard: '<...>' in the Fox's row), and stops after
        2 minutes with no answer ('Hound: no answer from Q9TST, TX stopped'), nothing more sent;
      - called again, the Fox's report: l answers 'Q9TST <l> R-xx' on the Fox's own offset, then 300 Hz from it, and
        stops after 11 periods (165 s) with no RR73;
      - called again, report, R-report, the Fox's RR73: 'Hound: QSO with Q9TST logged', its ft_log.adi record, TX
        stopped;
      - the app closed and opened again: Hound off.
    Hold and the offset as found after; the test's QSOs out of both logs (bench.clean_log)"""
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    me = H.TEST_CALLS[l]
    res = {}
    rec = None
    fox_hz = 500
    try:
        H.test_calls(o)
        found = {"ft8_hold_freq": oa.cfg(L, "ft8_hold_freq"), "ft8_tx_freq": oa.cfg(L, "ft8_tx_freq")}
        with oc.cfg_kept(L, found):
            with oc.ft8_pair(o, f"ft8-whole-hound {s}>{l}") as watch:
                o.roles = {s: "TX", l: "TX"}            # they take turns by period: the RF guard leaves them be
                rec = _ATxRec(L)
                with o.step(f"{l}: Hound off as the app opens; on: TX CQ refused; Hold on, offset 600 Hz") as st:
                    if L.ft8.get("hound"):
                        raise Refused(f"{l}: Hound on as the FT8 app opened ({L.ft8})")
                    L.send("ft8 hound")
                    L.wait("Hound on", lambda: L.ft8.get("hound"), 4)
                    t0 = time.time()
                    L.send("ft8 cq")
                    said = oc.wait_msg(L, t0, r"No CQ in Hound mode", 4)
                    if not L.ft8.get("hold"):
                        L.send("ft8 hold")
                        L.wait("Hold on", lambda: L.ft8.get("hold"), 4)
                    L.send("ft8 txfreq 600")
                    L.wait("the offset 600 Hz", lambda: int(L.ft8.get("txf") or 0) == 600, 4)
                    time.sleep(16)
                    if rec.since(t0) or L.ft8.get("cq"):
                        raise Refused(f"{l}: TX CQ in Hound mode sent or started ({rec.since(t0)}, cq "
                                      f"{L.ft8.get('cq')})")
                    res["cq"] = said
                    st.confirm(f"{said!r}, nothing sent; Hold {L.ft8.get('hold')}, offset {L.ft8.get('txf')}")
                with o.step(f"the Fox's CQ pressed: {l} calls in the second period at 1000-3000 Hz, as a hash; stops "
                            f"after 2 min") as st:
                    n1, n_l = len(S.rows), len(L.rows)
                    t_c, _ = _a_hound_call(o, S, L, watch, fox_hz, "the first call")
                    calls = _a_wait_tx(rec, t_c, 1, 40, watch)
                    if not calls:
                        raise Refused(f"{l} did not call the Fox within 40 s of the press")
                    c = calls[0]
                    if not _a_odd(c["on"]) or not 1000 <= c["txf"] <= 3000:
                        raise Refused(f"{l}'s call at :{c['on'] % 60:04.1f} (the second period wanted), {c['txf']} Hz "
                                      f"(1000-3000 wanted, Hold on and 600 Hz before)")
                    if not c["next"].startswith(f"{_A_FOX} {me}"):
                        raise Refused(f"{l} sent {H.mask(c['next'])!r}, not '{_A_FOX} {me} <grid>'")
                    fox_rows = _a_rows(S, n1, lambda r: r.get("t") != 5 and int(r.get("odd") or 0) == 1 and
                                       abs(int(r.get("f") or 0) - c["txf"]) <= 30, 10)
                    if not fox_rows:
                        raise Refused(f"the Fox ({s}) did not decode {l}'s call at {c['txf']} Hz")
                    seen = bench.msg(fox_rows[-1])
                    if "<" not in seen or re.search(rf"(?<!<){me}(?!>)", seen):
                        raise Refused(f"the Fox read {l}'s call as {H.mask(seen)!r}: in full, not as a hash")
                    said = _a_row_said(L, n_l, f"no answer from {_A_FOX}", max(5.0, 160 - (time.time() - t_c)))
                    t_stop = time.time()
                    later = _a_wait_tx(rec, t_stop + 1, 1, 35, watch)
                    calls = rec.since(t_c)
                    if not said:
                        # what stopped it, if anything did (12-05: 4 calls, then neither a 5th nor the row): the
                        # app's state and its rows since the press
                        res["after"] = {"ft8": {k: L.ft8.get(k) for k in ("tx", "hound", "next", "sending", "cq")},
                                        "rows": [H.mask(bench.msg(r)) for r in L.rows[n_l:]][-12:],
                                        "calls_at": [round(e["on"] - t_c) for e in calls]}
                        raise Refused(f"{l} still calling 160 s after the press ({len(calls)} calls; "
                                      f"{res['after']})")
                    if later:
                        raise Refused(f"{l} sent again after 'no answer': {[H.mask(e['next']) for e in later]}")
                    if not 85 <= (calls[-1]["on"] - t_c) <= 125:     # every 30 s, the last one inside the 2 min
                        raise Refused(f"{l}'s last call {calls[-1]['on'] - t_c:.0f} s after the press (the 2 minutes' "
                                      f"last period wanted)")
                    res["calling"] = {"calls": len(calls), "txf": c["txf"], "fox_read": H.mask(seen), "said": said}
                    st.confirm(str(res["calling"]))
                with o.step(f"called again, the Fox's report: {l}'s R-report on the Fox's offset, then 300 Hz away; "
                            f"stops after 11 periods") as st:
                    t_c, _ = _a_hound_call(o, S, L, watch, fox_hz, "the second call")
                    if not _a_wait_tx(rec, t_c, 1, 40, watch):
                        raise Refused(f"{l} did not call again")
                    n0 = len(L.rows)
                    _a_ft8_msg(o, S, f"{me} {_A_FOX} -12", watch, hz=fox_hz, even=True)
                    rep = _a_rows(L, n0, lambda r: bench.msg(r).startswith(f"{me} {_A_FOX} -12"), 8)
                    if not rep:
                        raise Refused(f"{l} did not decode the Fox's report")
                    t_r = time.time()
                    f_fox = int(rep[-1].get("f") or fox_hz)
                    rr = _a_wait_tx(rec, t_r, 2, 70, watch)
                    if len(rr) < 2:
                        raise Refused(f"{l} sent {len(rr)} R-report(s) in 70 s after the report")
                    if not re.match(rf"^{_A_FOX} {me} R[-+]\d\d$", rr[0]["next"]):
                        raise Refused(f"{l}'s answer to the report {rr[0]['next']!r}, not '{_A_FOX} {me} R-xx'")
                    if abs(rr[0]["txf"] - f_fox) > 25 or abs(rr[1]["txf"] - (f_fox + 300)) > 25:
                        raise Refused(f"{l}'s R-reports at {rr[0]['txf']} then {rr[1]['txf']} Hz (the Fox's {f_fox}, "
                                      f"then {f_fox + 300} wanted)")
                    said = _a_row_said(L, n0, f"no answer from {_A_FOX}", max(5.0, 200 - (time.time() - t_r)))
                    t_stop = time.time()
                    later = _a_wait_tx(rec, t_stop + 1, 1, 35, watch)
                    rr = rec.since(t_r)
                    if not said or later:
                        raise Refused(f"{l}'s R-reports did not stop by themselves ({len(rr)} sent, said {said!r}, "
                                      f"{len(later)} more after)")
                    span = (rr[-1]["on"] - t_r) if rr else 0
                    if not 130 <= span <= 168:         # every 30 s, the last one inside the 165 s
                        raise Refused(f"{l}'s last R-report {span:.0f} s after the report (11 periods: about 165 s)")
                    res["report"] = {"r_tx": len(rr), "txf": [e["txf"] for e in rr[:3]], "fox_hz": f_fox,
                                     "said": said}
                    st.confirm(str(res["report"]))
                with o.step(f"called again, report, R-report, the Fox's RR73: {l} logs Q9TST and stops") as st:
                    t_q = time.time()
                    t_c, _ = _a_hound_call(o, S, L, watch, fox_hz, "the third call")
                    if not _a_wait_tx(rec, t_c, 1, 40, watch):
                        raise Refused(f"{l} did not call a third time")
                    n0 = len(L.rows)
                    _a_ft8_msg(o, S, f"{me} {_A_FOX} -10", watch, hz=fox_hz, even=True)
                    t_r = time.time()
                    if not _a_wait_tx(rec, t_r, 1, 35, watch):
                        raise Refused(f"{l} did not answer the report")
                    _a_ft8_msg(o, S, f"{me} {_A_FOX} RR73", watch, hz=fox_hz, even=True)
                    said = _a_row_said(L, n0, f"QSO with {_A_FOX} logged", 10)
                    t_l = time.time()
                    later = _a_wait_tx(rec, t_l, 1, 35, watch)
                    import suite_air_b as ab
                    n_adif, last = ab.ft8_logged(L.host, _A_FOX, t_q - 10)
                    res["logged"] = {"said": said, "state": L.ft8.get("logged"), "adif": n_adif, "after": len(later)}
                    if not said or L.ft8.get("logged") != _A_FOX:
                        raise Refused(f"{l} did not log the Fox's QSO on its RR73 ({res['logged']})")
                    if n_adif != 1:
                        raise Refused(f"{l}'s ft_log.adi has {n_adif} records of {_A_FOX} since the call (one wanted)")
                    if later:
                        raise Refused(f"{l} sent again after the RR73: {[H.mask(e['next']) for e in later]}")
                    st.confirm(str(res["logged"]))
                with o.step(f"{l}'s app closed and opened again: Hound off") as st:
                    L.send("ft8 close")
                    L.wait("the FT8 app closed", lambda: not L.ft8.get("open"), 8)
                    L.send("ft8 open")
                    L.wait("the FT8 app open", lambda: L.ft8.get("open") == 1, 10)
                    time.sleep(1.5)
                    if L.ft8.get("hound"):
                        raise Refused(f"{l}: Hound on again as the app opened")
                    st.confirm("off")
        return True, (f"Hound on {l}: TX CQ refused ({res['cq']!r}); calls {res['calling']}; R-reports "
                      f"{res['report']}; RR73 logged {res['logged']}; off at the next open"), res
    except Refused as e:
        return _err(e, res)
    finally:
        if rec is not None:
            rec.stop()
        try:
            if L.ft8.get("hound"):
                L.send("ft8 hound")
        except Exception:  # noqa: BLE001
            pass
        for r in (S, L):
            try:
                bench.clean_log(r.host)
            except (Refused, OSError) as e:
                o.st.ev(f"{r.name}: the test's QSO not taken out of its log: {e}", "bad")


# ---- FT8: the list's row colours (ft8-row-colours) ----

_A_CQ, _A_TO_ME, _A_TX = 3, 4, 5        # decode_list.h ft8_cell_type_t
_A_W_NO, _A_W_OTHER, _A_W_HERE = 0, 1, 2    # qso_log.h: not worked, worked on another band or mode, worked here


def t_a_ft8_row_colours(o, s, l):
    """FT8's row colours on l, from the kind and the worked mark each row carries (the remote's ft8r t and w: the list
    draws them by these, decode_list.c draw_part_cb: a CQ green-edged with its CQ tag, worked on another band or mode
    dimmed with 'worked', worked here struck through, to you red, your own TX blue): a whole QSO by the apps on 20 m
    (Auto on both, s calls CQ, l answers): s's messages to l rows to you (t 4), l's own transmissions rows of its TX
    (t 5); s's next CQ on 20 m: worked here (w 2, struck through); both on 15 m: s's CQ worked on another band (w 1); a
    CQ from a call never worked (Q8TST, through s's TCI): a plain CQ (w 0). Pictures of l's list at each. The test's
    QSOs out of both logs after"""
    import suite_air_b as ab
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    cs, cl = H.TEST_CALLS[s], H.TEST_CALLS[l]
    res = {}
    try:
        with oc.ft8_pair(o, f"ft8-whole-row-colours {s}>{l}") as watch:
            with o.step(f"a QSO by the apps on 20 m: {s} calls CQ, {l} answers, both log it") as st:
                for r in (S, L):
                    if not r.ft8.get("auto"):
                        r.send("ft8 auto")
                        r.wait("Auto on", lambda r=r: r.ft8.get("auto"), 5)
                o.roles = {s: "TX", l: "TX"}        # they take turns
                n_l = len(L.rows)
                t0 = time.time()
                S.send("ft8 cq")
                L.wait(f"{s}'s CQ", lambda: watch.why or any(ab.calls_are(r, "CQ", cs) for r in L.rows[n_l:]), 70)
                if watch.why:
                    raise Refused(watch.why)
                cq = next(r for r in L.rows[n_l:] if ab.calls_are(r, "CQ", cs))
                L.send(f"ft8 reply {cq['id']}")

                def logged(r, call):
                    age = r.ft8.get("logged_s")
                    return r.ft8.get("logged") == call and age is not None and 0 <= age <= time.time() - t0
                L.wait("both logged", lambda: watch.why or (logged(S, cl) and logged(L, cs)), 170)
                if watch.why:
                    raise Refused(watch.why)
                for r in (S, L):
                    r.send("ft8 stop")
                t1 = time.time()
                while time.time() - t1 < 20 and (S.tx or L.tx):
                    time.sleep(0.2)
                for r in (S, L):
                    if r.ft8.get("auto"):
                        r.send("ft8 auto")
                rows = L.rows[n_l:]
                to_me = [bench.msg(r) for r in rows if r.get("t") == _A_TO_ME]
                own = [bench.msg(r) for r in rows if r.get("t") == _A_TX]
                res["qso"] = {"to_me": [H.mask(x) for x in to_me], "own": [H.mask(x) for x in own]}
                oa.shot(o, L, "ft8 row colours: the QSO (to you red, your TX blue)")
                if not to_me or not all(cl in x for x in to_me):
                    raise Refused(f"{l}'s rows of {s}'s messages to it: {res['qso']['to_me']} (kind to you, 4)")
                if not own or not all(cs in x for x in own):
                    raise Refused(f"{l}'s own TX rows: {res['qso']['own']} (kind TX, 5)")
                st.confirm(str(res["qso"]))
            for label, dial, w_want in (("20 m: worked here", oc.F_FT8, _A_W_HERE),
                                        ("15 m: worked on another band", 21074000, _A_W_OTHER)):
                with o.step(f"{s}'s CQ on {label}: {l}'s row w {w_want}") as st:
                    if dial != oc.F_FT8:
                        o.changing += 1
                        try:
                            th = [threading.Thread(target=bench.ft8_to_band, args=(r, dial)) for r in (S, L)]
                            [t.start() for t in th]
                            [t.join(40) for t in th]
                        finally:
                            o.changing -= 1
                        H.alike(o, ("freq", "mode"))
                        if int(L.state.get("freq", 0)) != dial:
                            raise Refused(f"both not on {dial}: {L.state.get('freq')}")
                    oc.role(o, s)
                    n0 = len(L.rows)
                    H.ft8_send(o, S, L, watch, "ft8 cq", f"ft8-whole-row-colours {label}", dial)
                    got = _a_rows(L, n0, lambda r: bench.msg(r).startswith(f"CQ {cs}"))
                    if not got:
                        raise Refused(f"{l} did not decode {s}'s CQ on {label}")
                    k = (got[-1].get("t"), got[-1].get("w"))
                    res[label] = k
                    oa.shot(o, L, f"ft8 row colours: {label}")
                    if k != (_A_CQ, w_want):
                        raise Refused(f"{s}'s CQ on {label}: row kind {k[0]}, worked {k[1]} (3, {w_want} wanted)")
                    st.confirm(f"t {k[0]}, w {k[1]}")
            with o.step(f"a CQ from a call never worked (Q8TST): {l}'s row a plain CQ (w 0)") as st:
                oc.role(o, s)
                n0 = len(L.rows)
                oc.ft8_tci_msg(o, S, f"CQ Q8TST {_A_GRID}", watch)
                got = _a_rows(L, n0, lambda r: bench.msg(r).startswith("CQ Q8TST"))
                if not got:
                    raise Refused(f"{l} did not decode 'CQ Q8TST {_A_GRID}'")
                k = (got[-1].get("t"), got[-1].get("w"))
                res["new"] = k
                oa.shot(o, L, "ft8 row colours: a new CQ (green)")
                if k != (_A_CQ, _A_W_NO):
                    raise Refused(f"the new CQ: row kind {k[0]}, worked {k[1]} (3, 0 wanted)")
                st.confirm(f"t {k[0]}, w {k[1]}")
        return True, (f"{l}'s FT8 rows: to you and own TX in the QSO {res['qso']}; {s}'s CQ worked here "
                      f"{res['20 m: worked here']}, on 15 m worked elsewhere {res['15 m: worked on another band']}, "
                      f"a new "
                      f"CQ {res['new']} (kind, worked; the list's colours follow them)"), res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in (S, L):
            try:
                bench.clean_log(r.host)
            except (Refused, OSError) as e:
                o.st.ev(f"{r.name}: the test's QSO not taken out of its log: {e}", "bad")


# ---- PSK31: the DX call and RST snt (psk-dx-call-rst) ----

_A_PSK = ("PSK",)


def _a_lbl(r, pattern):
    """The text of the button like pattern on the app's pages (its page stepped to), on one line"""
    k = oa._to_label(r, pattern, _A_PSK)
    return k, oa._label(r, k)


def t_a_psk_dx_rst(o, s, l):
    """PSK31 at 0.1 W: s's macro 'CQ CQ DE <call> <call> K' (added on its web page, taken out after): l's DX call takes
    the call from 'DE <call>' (the remote's digi_dx and the button's text, page 2); its hold clears it ('QSO cleared',
    '---', the reports back to 599); its press opens 'DX call:' and the call typed (Q8TST) is taken; RST snt steps the
    strength digit (599 -> 519 -> 529, wrapping 9 to 1) and its hold puts back 599. l's QSO state as found after"""
    import suite_air_b as ab
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    call = H.TEST_CALLS[s]
    text = f"CQ CQ DE {call} {call} K"
    res = {}
    ip = ab.web_ip(S.host)
    mid = None
    tl0 = ab.tl_sizes(L.host)
    dx0 = None
    try:
        st_, b_ = ab.http(ip, "/api/macros/psk", method="POST", body={"name": "BENCH", "text": text})
        if st_ != 200:
            raise Refused(f"{s}: the PSK macro not added ({st_})")
        listed = json.loads(b_)["macros"]
        i_m = max(i for i, m in enumerate(listed) if m.get("text") == text)
        mid = listed[i_m].get("id")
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
        dx0 = str(bench.cfg_get(L, "digi_dx") or "")
        with oc.session(o, f"psk-whole-dx-rst {s}>{l}", [s]) as watch:
            oc.role(o, s)
            ab.Pages(S).macro(i_m)
            S.wait("its PSK on the air", lambda: S.tx or watch.why, 8)
            S.wait("its end", lambda: not S.tx or watch.why, 30)
        time.sleep(2)
        with o.step(f"{l}'s DX call from 'DE {call}': digi_dx and the button") as st:
            dx = str(bench.cfg_get(L, "digi_dx") or "")
            k_dx, lbl = _a_lbl(L, r"^DX call")
            res["from_de"] = (dx, lbl)
            if dx.upper() != call or call not in lbl.upper():
                raise Refused(f"{l}'s DX call {dx!r}, its button {lbl!r} (wanted {call} from 'DE {call}')")
            st.confirm(f"{dx}, button {lbl!r}")
        with o.step("RST snt: a press steps 599 -> 519 -> 529, its hold back to 599") as st:
            k_r, r0 = _a_lbl(L, r"^RST snt")
            seen = [r0]
            for _ in range(2):
                oa.press(L, k_r, _A_PSK, rest=0.6)
                seen.append(oa._label(L, k_r))
            oa.press(L, k_r, _A_PSK, hold=True, rest=0.8)
            seen.append(oa._label(L, k_r))
            res["rst"] = seen
            want = ["599", "519", "529", "599"]
            if [re.sub(r"\D", "", x)[-3:] for x in seen] != want:
                raise Refused(f"RST snt read {seen} (wanted {want})")
            st.confirm(str(seen))
        with o.step(f"{l}: the DX call's hold clears it; its press and a typed call set it") as st:
            k_dx = oa._to_label(L, r"^DX call", _A_PSK)
            oa.press(L, k_r, _A_PSK, rest=0.6)               # a report off 599 first: the clear puts it back
            t0 = time.time()
            oa.press(L, k_dx, _A_PSK, hold=True, rest=0.8)
            said = oc.wait_msg(L, t0, r"QSO cleared", 4)
            dx1, lbl1 = str(bench.cfg_get(L, "digi_dx") or ""), oa._label(L, k_dx)
            rst1 = oa._label(L, k_r)
            if dx1 or "---" not in lbl1 or not rst1.endswith("599"):
                raise Refused(f"after the hold: digi_dx {dx1!r}, the button {lbl1!r}, RST snt {rst1!r} (empty, '---', "
                              f"599 wanted)")
            oa.press(L, k_dx, _A_PSK, rest=1.0)
            L.send("type Q8TST")
            time.sleep(1.0)
            dx2, lbl2 = str(bench.cfg_get(L, "digi_dx") or ""), oa._label(L, k_dx)
            res["typed"] = (said, dx2, lbl2)
            if dx2.upper() != "Q8TST" or "Q8TST" not in lbl2.upper():
                raise Refused(f"the typed call: digi_dx {dx2!r}, the button {lbl2!r}")
            st.confirm(f"{said!r}; typed: {dx2}, {lbl2!r}")
        return True, (f"{l}'s PSK QSO fields: DX call {res['from_de'][0]} from 'DE <call>' (button "
                      f"{res['from_de'][1]!r}); RST snt {res['rst']}; hold cleared, typed {res['typed'][1]}"), res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            k = oa.fkey_of(L, r"^DX call")
            if k:
                oa.press(L, k, _A_PSK, hold=True, rest=0.8)      # cleared
                if dx0:
                    oa.press(L, k, _A_PSK, rest=1.0)
                    L.send(f"type {dx0}")
                    time.sleep(1.0)
        except Refused:
            pass
        H.textlog_back(L.host, tl0)
        if mid is not None:
            ab.http(ip, f"/api/macros/psk/{mid}", method="DELETE")
        for r in (S, L):
            oc.home(o, r)


# ---- SSTV: CALL CQ, TX Mode, Reply and Replay ----

_A_SSTV = ("SSTV",)
_A_R8, _A_SCOTTIE1 = 1, 6               # src/sstv/sstv_mode.h
_A_MODE_NAME = {1: "Robot 8", 2: "Robot 36", 3: "Robot 72", 4: "Martin M1", 5: "Martin M2", 6: "Scottie S1",
                7: "Scottie S2"}


@contextlib.contextmanager
def _a_sstv_both(o, S, L, label, senders):
    """Both SSTV apps open on one dial (the listener's), the gates for the senders (each sends in turn); after: the
    test's pictures taken off both cards, apps closed, both on A"""
    import suite_more
    oc = _a_oc()
    before = {r.name: oc._sstv_pics(r) for r in (S, L)}
    try:
        with o.step("both SSTV apps open, one dial"):
            o.changing += 1
            try:
                for r in (L, S):
                    if not suite_more.open_app(r, "sstv"):
                        raise Refused(f"{r.name}'s SSTV app did not open")
                    time.sleep(1.0)
                oc._same_dial(o, S, L, "SSTV")
            finally:
                o.changing -= 1
        with oc.session(o, label, senders) as watch:
            yield watch, before
    finally:
        for r in (S, L):
            try:
                new = oc._sstv_pics(r) - before[r.name]
                if new:
                    oa.ssh(r, "rm -f " + " ".join(new) + " " + " ".join(x.replace(".png", "_dn.png") for x in new))
            except (Refused, OSError) as e:
                o.st.ev(f"{r.name}: the test's pictures not taken off: {e}", "bad")
        oa.home_both(o)


def _a_sstv_menu(S, row, watch, check=None, picks=6):
    """S's TX menu (F5) on row (0 CALL CQ, 1 REPLY TO, 2 REPLAY TO), the TX Mode button's text read first; check(S):
    a look at the menu's row chosen before its press (focus? on the menu's table); then MFK presses through the steps
    (picture, colours, text) until S is on the air: (when it keyed, the TX Mode's text, check's answer)"""
    oa.press(S, "F5", _A_SSTV, rest=1.0)
    k = oa.fkey_of(S, r"^TX Mode")
    mode_lbl = oa._label(S, k) if k else None
    S.send("knob mfk -10")
    time.sleep(0.5)
    if row:
        S.send(f"knob mfk {row}")
        time.sleep(0.5)
    seen = check(S) if check else None
    for _ in range(picks):
        S.send("key MFK 1")
        time.sleep(0.15)
        S.send("key MFK 0")
        try:
            S.wait("its picture on the air", lambda: S.tx or watch.why, 3)
            return time.time(), mode_lbl, seen
        except Refused:
            continue
    raise Refused(f"{S.name}'s SSTV TX did not start after {picks} presses through its menu")


def _a_pic_fill(path, box, dark, scale=4):
    """The letters of a box of a received picture as black on white for OCR: SSTV's CQ draws them light in a thick black
    outline, and through 0.1 W and Robot 8 they come out as grey as the picture behind (12-05: OCR read 'CRice SoTy'
    of 'CQ CQ SSTV'). What the outline (darker than dark) encloses, unreached from the box's edge, is a letter"""
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.open(path).convert("L").crop(box)
    im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS).filter(ImageFilter.MedianFilter(3))
    b = im.point(lambda v: 0 if v < dark else 255)
    w, h = b.size
    edge = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
    for xy in edge:
        if b.getpixel(xy) == 255:
            ImageDraw.floodfill(b, xy, 128)
    out = b.point(lambda v: 0 if v == 255 else 255)
    tmp = f"{path}.fill{dark}.png"
    out.save(tmp)
    return tmp


_A_CALL_CHARS = "QTS0123456789"    # a test call's letters (Q<digit>TST)


def _a_specks_off(path, min_px=80):
    """A fill (black letters on white) without its specks (black blots under min_px pixels: the picture's noise left
    inside the outline), cut to what is left with a white margin of 30 px, written over path: False when nothing is
    left"""
    import numpy as np
    from PIL import Image, ImageOps
    from scipy import ndimage
    a = np.array(Image.open(path).convert("L")) < 128
    lab, n = ndimage.label(a)
    if not n:
        return False
    sizes = ndimage.sum(a, lab, range(1, n + 1))
    keep = np.isin(lab, [i + 1 for i, v in enumerate(sizes) if v >= min_px])
    ys, xs = np.where(keep)
    if not len(xs):
        return False
    keep = keep[max(ys.min() - 4, 0):ys.max() + 5, max(xs.min() - 4, 0):xs.max() + 5]
    ImageOps.expand(Image.fromarray(np.where(keep, 0, 255).astype("uint8")), 30, fill=255).save(path)
    return True


def _a_pic_text(path, box, call=False):
    """OCR of a box of a received picture (160x120 Robot 8), four times up; and of its outlined letters alone
    (_a_pic_fill) at three darknesses. call: a box holding a test call: each fill read once more in a white margin
    with only a call's letters allowed (12-06: the X6200's Reply top 'Q2TST' filled whole at darkness 45 was read
    'G2TSi' and 'B2T' without them; on every saved picture these reads named the right call and never the other)"""
    out = [oa.ocr(path, box=box, scale=4, psm=7), oa.ocr(path, box=box, scale=4, psm=11)]
    if not os.path.exists(oa.TESSERACT):
        return "\n".join(out)
    for dark in (30, 45, 60):
        f = _a_pic_fill(path, box, dark)
        try:
            for psm in (7, 11):
                out.append(_a_sp.run([oa.TESSERACT, f, "-", "--psm", str(psm)], capture_output=True, text=True,
                                     timeout=60).stdout)
            if call and _a_specks_off(f):
                for psm in (7, 8):
                    out.append(_a_sp.run([oa.TESSERACT, f, "-", "--psm", str(psm), "-c",
                                          f"tessedit_char_whitelist={_A_CALL_CHARS}"], capture_output=True,
                                         text=True, timeout=60).stdout)
                out.append(_a_sp.run([oa.TESSERACT, f, "-", "--psm", "7"], capture_output=True, text=True,
                                     timeout=60).stdout)
        finally:
            try:
                os.remove(f)
            except OSError:
                pass
    return "\n".join(out)


_A_Q_ALIKE = "Q0O@8BRAE2D"     # the CQ's blocky Q in a 160x120 picture, read (12-05: 'Ce ce.ssTy', 'Ca c@ ssTu', 'CR')


def _a_cq_read(txt):
    """'CQ CQ SSTV' in a picture's OCR, in order: C and a look-alike of its Q twice (up to two stray marks between),
    then S and its T within two marks (its T read i, its second S o: 'SSiy', 'SoTy', 'Ssoiy' on the X6200's noisy
    copy of 12-06 20:10, whole to a look; its V read U, Y or lost). OCR read the blocky Q as e, a, 8, B, R or @ on
    every picture of 12-05 that a look shows whole; 'SST' alone was too loose (a Replay's 'Q1TST' read 'QiISsT' and
    'THANKS' 'co os' passed it). Tried on every saved picture 12-06 20:40 (28): the 10 CQs that passed before and
    that one pass, no Reply, Replay or older picture does"""
    t = re.sub(r"[^A-Z0-9@]", "", txt.upper())
    return re.search(rf"C[{_A_Q_ALIKE}].{{0,2}}C[{_A_Q_ALIKE}].{{0,3}}S.{{0,2}}[TI1L]", t) is not None


def _a_pic_call(txt, call):
    """call in a picture's OCR: its digit's look-alikes (_call_read) and the Q's (read @, O, 0, D in a 160x120 picture;
    B and G as well, 12-06: the X6200's Reply 'Q2TST' read 'B2TST', 'G2T')"""
    if oa._call_read(txt, call):
        return True
    return call.startswith("Q") and any(oa._call_read(txt.replace(c, "Q"), call) for c in "@O0DBG")


def t_a_sstv_cq(o, s, l):
    """SSTV's TX > CALL CQ on s in Robot 8 at 0.1 W (state tx for the picture's length), l on Auto RX saves the
    picture; fetched here: 'CQ CQ SSTV' at its top left and s's callsign at its bottom right (OCR of those boxes, the
    call's digit look-alikes taken). TX Mode as found after, the pictures taken off. Words not read: LOOK, the picture
    kept"""
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    call = H.TEST_CALLS[s]
    res = {}
    try:
        with oc.cfg_kept(S, {"sstv_tx_mode": _A_R8}), _a_sstv_both(o, S, L, f"sstv-whole-cq {s}>{l}", [s]) \
                as (watch, b0):
            oa._sstv_auto_rx(L)
            with o.step(f"{s}'s CALL CQ in Robot 8: on the air, {l} saves the picture") as st:
                oc.role(o, s)
                n0 = oc._sstv_pics(L)
                t0, lbl, _ = _a_sstv_menu(S, 0, watch)
                S.wait("its end", lambda: not S.tx or watch.why, 20)
                secs = round(time.time() - t0, 1)
                new = sorted(x for x in oa._sstv_wait_pics(L, n0) if not x.endswith("_dn.png"))
                if not new:
                    raise Refused(f"{l} saved no picture of {s}'s CQ ({secs} s on the air)")
                res.update(secs=secs, mode=lbl, saved=os.path.basename(new[-1]))
                st.confirm(f"{secs} s, {lbl}, {res['saved']}")
            with o.step("the picture: 'CQ CQ SSTV' at its top, the call at its bottom") as st:
                pic = _a_fetch(o, L, new[-1], "sstv_cq")
                _a_keep_pic(o, f"sstv-whole-cq: {l}'s picture of {s}'s CQ", {l: pic})
                top = _a_pic_text(pic, (0, 0, 160, 28))
                bot = _a_pic_text(pic, (0, 92, 160, 120), call=True)
                res.update(top=" ".join(top.split())[:80], bottom=" ".join(bot.split())[:80])
                ok_top = _a_cq_read(top)
                ok_bot = _a_pic_call(bot, call)
                st.confirm(f"top {res['top']!r} ({ok_top}), bottom {res['bottom']!r} ({ok_bot})")
        if not (ok_top and ok_bot):
            return None, (f"{s}'s CQ received by {l} ({res['secs']} s, {res['mode']}), its words not read whole "
                          f"(top {res['top']!r}, bottom {res['bottom']!r}): look at the picture"), res
        return True, (f"CALL CQ: {s} on the air {res['secs']} s ({res['mode']}); {l}'s picture reads 'CQ CQ SSTV' and "
                      f"{call}"), res
    except Refused as e:
        return _err(e, res)


def t_a_sstv_tx_mode(o, s, l):
    """SSTV's TX Mode on s: in the TX setup the button steps to Scottie S1 (its text and cfg? sstv_tx_mode 6), kept
    over a GUI restart (planned: the settings' write waited for); CALL CQ goes out in Scottie S1 (s's log 'SSTV TX:
    keying, Scottie S1', l's 'SSTV: VIS Scottie S1'), halted 6 s in; then l sends a Robot 8 CQ that s receives and
    saves: s's TX Mode still Scottie S1 (the setting, the button) and its next CQ again in Scottie S1 (halted). TX
    Modes as found after, the pictures taken off"""
    import suite_more
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    res = {}
    found = None
    try:
        found = int(oa.cfg(S, "sstv_tx_mode") or 0)
        with o.step(f"{s}'s TX setup: TX Mode stepped to Scottie S1, stored") as st:
            o.changing += 1
            try:
                for r in (L, S):                # both, on one dial: an app opens where its memory says
                    if not suite_more.open_app(r, "sstv"):
                        raise Refused(f"{r.name}'s SSTV app did not open")
                    time.sleep(1.0)
                oc._same_dial(o, S, L, "SSTV")
            finally:
                o.changing -= 1
            oa.press(S, "F5", _A_SSTV, rest=1.0)
            k = oa.fkey_of(S, r"^TX Mode")
            if not k:
                raise Refused(f"{s}: no TX Mode button in the TX setup ({[oa.flat(x) for x in oa.fkeys(S)[0]]})")
            seen = [oa._label(S, k)]
            for _ in range(10):
                if seen[-1].endswith("Scottie S1"):
                    break
                oa.press(S, k, _A_SSTV, rest=0.7)
                seen.append(oa._label(S, k))
            if not seen[-1].endswith("Scottie S1"):
                raise Refused(f"{s}: TX Mode went {seen}, never Scottie S1")
            oa.wait_cfg(S, "TX Mode stored", lambda v: str(v) == str(_A_SCOTTIE1), "sstv_tx_mode")
            oa.press(S, "F5", _A_SSTV, rest=1.0)             # Cancel TX: back out of the setup
            res["steps"] = seen
            st.confirm(f"{seen}")
        with o.step(f"{s}'s GUI restarted: TX Mode still Scottie S1") as st:
            oa.close_both(o)
            time.sleep(bench.DB_SETTLE_S)
            oa.gui_restart(o, s, "SSTV's TX Mode kept over a restart")
            v = oa.cfg(S, "sstv_tx_mode")
            if str(v) != str(_A_SCOTTIE1):
                raise Refused(f"{s}: TX Mode {v!r} after the restart (6, Scottie S1, wanted)")
            st.confirm(f"sstv_tx_mode {v}")
        with oc.cfg_kept(L, {"sstv_tx_mode": _A_R8}), \
                _a_sstv_both(o, S, L, f"sstv-whole-tx-mode {s}>{l}", [s, l]) as (watch, b0):
            oa._sstv_auto_rx(L)
            with o.step(f"{s}'s CALL CQ: out in Scottie S1 (both logs), halted 6 s in") as st:
                oc.role(o, s)
                n_s, n_l = _a_log_n(S), _a_log_n(L)
                t0, lbl, _ = _a_sstv_menu(S, 0, watch)
                time.sleep(max(0.0, 6.0 - (time.time() - t0)))
                oa.press_label(S, r"^Halt", _A_SSTV, rest=0.2)
                S.wait("off the air", lambda: not S.tx, 3)
                time.sleep(2.0)
                ks = _a_log_since(S, n_s, "SSTV TX: keying")
                kl = _a_log_since(L, n_l, "SSTV: VIS|SSTV: recording")
                res["first"] = {"button": lbl, "sent": ks[-1:], "heard": kl[-1:]}
                if not lbl or not lbl.endswith("Scottie S1") or not ks or "Scottie S1" not in ks[-1]:
                    raise Refused(f"{s}'s CQ: TX Mode {lbl!r}, its log {ks[-2:]} (Scottie S1 wanted)")
                if not kl or "Scottie S1" not in " ".join(kl):
                    raise Refused(f"{l}'s decoder: {kl[-3:]} (VIS Scottie S1 wanted)")
                st.confirm(str(res["first"]))
            with o.step(f"{l}'s Robot 8 CQ, saved by {s}: {s}'s TX Mode still Scottie S1, its next CQ in it") as st:
                time.sleep(4.0)
                oa._sstv_auto_rx(S)
                oc.role(o, l)
                n0 = oc._sstv_pics(S)
                _a_sstv_menu(L, 0, watch)
                L.wait("its end", lambda: not L.tx or watch.why, 20)
                got = [x for x in oa._sstv_wait_pics(S, n0) if not x.endswith("_dn.png")]
                if not got:
                    raise Refused(f"{s} saved no picture of {l}'s Robot 8 CQ")
                v = oa.cfg(S, "sstv_tx_mode")
                time.sleep(4.0)
                oc.role(o, s)
                n_s = _a_log_n(S)
                t1, lbl2, _ = _a_sstv_menu(S, 0, watch)
                time.sleep(max(0.0, 3.0 - (time.time() - t1)))
                oa.press_label(S, r"^Halt", _A_SSTV, rest=0.2)
                S.wait("off the air", lambda: not S.tx, 3)
                time.sleep(1.0)
                ks = _a_log_since(S, n_s, "SSTV TX: keying")
                res["after_rx"] = {"setting": v, "button": lbl2, "sent": ks[-1:]}
                if str(v) != str(_A_SCOTTIE1) or not lbl2 or not lbl2.endswith("Scottie S1") or not ks or \
                        "Scottie S1" not in ks[-1]:
                    raise Refused(f"after receiving Robot 8: {s}'s TX Mode {v!r}, button {lbl2!r}, sent {ks[-1:]} "
                                  f"(Scottie S1 kept wanted)")
                st.confirm(str(res["after_rx"]))
        return True, (f"{s}'s TX Mode: {res['steps'][-1]!r} kept over a restart; CQ {res['first']}; a received Robot 8 "
                      f"picture left it: {res['after_rx']}"), res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            if found is not None and str(oa.cfg(S, "sstv_tx_mode")) != str(found):
                bench.cfg_set(S, "sstv_tx_mode", found)
        except Refused as e:
            o.st.ev(f"{s}: TX Mode not put back to {found}: {e}", "bad")
        oa.home_both(o)


def _a_grey(path):
    import numpy as np
    from PIL import Image
    return np.asarray(Image.open(path).convert("L"), float)


# Replay's miniature in a 160x120 picture (app_sstv_tx.c write_thumbnail): 48 x 36 at (7, 57), a 3-px black frame
_A_THUMB = (7, 57, 48, 36)


def _a_thumb(rep, rx, search=4):
    """The miniature in the Replay picture rep: (its frame's mean grey, the same ring's in nothing; the correlation of
    its inside with the picture it copies, rx), the best over shifts of up to search px (a received picture leans a
    few px)"""
    import numpy as np
    from PIL import Image
    a = _a_grey(rep)
    x0, y0, tw, th = _A_THUMB
    small = np.asarray(Image.open(rx).convert("L").resize((tw, th)), float)
    best = None
    for dy in range(-search, search + 1):
        for dx in range(-search, search + 1):
            X, Y = x0 + dx, y0 + dy
            if X - 3 < 0 or Y - 3 < 0 or X + tw + 3 > a.shape[1] or Y + th + 3 > a.shape[0]:
                continue
            outer = a[Y - 3:Y + th + 3, X - 3:X + tw + 3].copy()
            inner = a[Y:Y + th, X:X + tw]
            ring = (outer.sum() - inner.sum()) / (outer.size - inner.size)
            c = np.corrcoef(inner.ravel(), small.ravel())[0, 1] if inner.std() > 1 and small.std() > 1 else 0.0
            if best is None or (ring - 100 * c) < (best[0] - 100 * best[1]):
                best = (round(float(ring), 1), round(float(c), 2), dx, dy)
    return best


_A_SENT = "/mnt/sstv-tx.png"     # the picture the GUI sends, as it sends it (app_sstv_tx.c on_air_start)
_A_LIKE_MIN = 0.72              # a received box's likeness to the sent one's: the words came through (12-06, R13's
                                # pictures: 0.78-0.92 against their own sent picture, 0.34-0.41 top and 0.65-0.67
                                # bottom against another one's)


def _a_box_like(rx, sent, box, search=4):
    """The correlation of a box of the picture sent (its middle, search px in from each side) with the received
    picture rx, the best over shifts of up to search px (a received picture leans a few px); None unread"""
    import numpy as np
    from PIL import Image
    a = _a_grey(rx)
    b = np.asarray(Image.open(sent).convert("L").resize((a.shape[1], a.shape[0])), float)
    x0, y0, x1, y1 = box
    m = search
    ref = b[y0 + m:y1 - m, x0 + m:x1 - m]
    if ref.size == 0 or ref.std() <= 1:
        return None
    best = None
    for dy in range(-m, m + 1):
        for dx in range(-m, m + 1):
            Y, X = y0 + m + dy, x0 + m + dx
            if Y < 0 or X < 0 or Y + ref.shape[0] > a.shape[0] or X + ref.shape[1] > a.shape[1]:
                continue
            win = a[Y:Y + ref.shape[0], X:X + ref.shape[1]]
            c = float(np.corrcoef(win.ravel(), ref.ravel())[0, 1]) if win.std() > 1 else 0.0
            best = c if best is None else max(best, c)
    return None if best is None else round(best, 2)


def t_a_sstv_reply_replay(o, s, l):
    """SSTV over the cable at 0.1 W, Robot 8: s's CQ received by l; l's SET TARGET CALLSIGN s's call: its TX menu's
    rows read 'REPLY TO <call>' and 'REPLAY TO <call>' (focus? on the menu); REPLY TO and REPLAY TO (AS RECEIVED: Robot
    8) received and saved by s, fetched: the Reply's top left reads the target call and its bottom l's call (OCR); the
    Replay's miniature is there (its 3-px frame dark) and shows the picture l received (its inside correlated with l's
    saved CQ picture), where the Reply has none. The calls not read in the received Reply: the picture l sent (its
    /mnt/sstv-tx.png, fetched after each over) read instead, clean, and the received one's call boxes alike to the
    sent one's (_A_LIKE_MIN): the words the GUI drew came through (12-06: the X6200's Reply 'Q2TST' was plain to the eye
    and read 'B2TSh' at best). Settings as found, the pictures taken off. Words read neither way but the miniature
    found: LOOK, the pictures kept"""
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    cs, cl = H.TEST_CALLS[s], H.TEST_CALLS[l]
    res = {}
    try:
        with oc.cfg_kept(S, {"sstv_tx_mode": _A_R8}), oc.cfg_kept(L, {"sstv_tx_mode": _A_R8, "sstv_reply_rx": 1}), \
                _a_sstv_both(o, S, L, f"sstv-whole-reply-replay {s}>{l}", [s, l]) as (watch, b0):
            for r in (L, S):
                oa._sstv_auto_rx(r)
            with o.step(f"{s}'s CQ in Robot 8: {l} saves it") as st:
                oc.role(o, s)
                n0 = oc._sstv_pics(L)
                _a_sstv_menu(S, 0, watch)
                S.wait("its end", lambda: not S.tx or watch.why, 20)
                got = sorted(x for x in oa._sstv_wait_pics(L, n0) if not x.endswith("_dn.png"))
                if not got:
                    raise Refused(f"{l} saved no picture of {s}'s CQ")
                rx_cq = _a_fetch(o, L, got[-1], "sstv_rx_cq")
                st.confirm(os.path.basename(got[-1]))
                time.sleep(5.0)
            oa._sstv_set_target(L, cs)
            pics, sent = {}, {}
            for row, what in ((1, "REPLY TO"), (2, "REPLAY TO")):
                with o.step(f"{l}'s menu row {what} {cs}; sent, {s} saves it") as st:
                    oc.role(o, l)
                    n0 = oc._sstv_pics(S)
                    t0, lbl, row_txt = _a_sstv_menu(L, row, watch,
                                                    check=lambda r: (_a_focus(r).get("text") or "").strip())
                    L.wait("its end", lambda: not L.tx or watch.why, 20)
                    got = sorted(x for x in oa._sstv_wait_pics(S, n0) if not x.endswith("_dn.png"))
                    if row_txt != f"{what} {cs}":
                        raise Refused(f"{l}'s menu row {row} reads {row_txt!r}, not '{what} {cs}'")
                    if not got:
                        raise Refused(f"{s} saved no picture of {l}'s {what}")
                    pics[what] = _a_fetch(o, S, got[-1], f"sstv_{what.split()[0].lower()}")
                    sent[what] = _a_fetch(o, L, _A_SENT, f"sstv_{what.split()[0].lower()}_sent")
                    _a_keep_pic(o, f"sstv-whole-reply-replay: {s}'s picture of {l}'s {what}", {s: pics[what]})
                    st.confirm(f"{row_txt!r}, {os.path.basename(got[-1])}")
                    time.sleep(5.0)
            with o.step("the Reply's calls; the Replay's miniature of the picture received") as st:
                top = _a_pic_text(pics["REPLY TO"], (0, 0, 160, 28), call=True)
                bot = _a_pic_text(pics["REPLY TO"], (0, 92, 160, 120), call=True)
                words = _a_pic_call(top, cs) and _a_pic_call(bot, cl)    # outlined letters, Q look-alikes
                if not words:
                    st_top = _a_pic_text(sent["REPLY TO"], (0, 0, 160, 28), call=True)
                    st_bot = _a_pic_text(sent["REPLY TO"], (0, 92, 160, 120), call=True)
                    drawn = _a_pic_call(st_top, cs) and _a_pic_call(st_bot, cl)
                    like = (_a_box_like(pics["REPLY TO"], sent["REPLY TO"], (0, 0, 80, 20)),
                            _a_box_like(pics["REPLY TO"], sent["REPLY TO"], (60, 100, 160, 120)))
                    res.update(sent_top=" ".join(st_top.split())[:60], sent_bottom=" ".join(st_bot.split())[:60],
                               drawn=drawn, like=like)
                    words = drawn and None not in like and min(like) >= _A_LIKE_MIN
                thumb = _a_thumb(pics["REPLAY TO"], rx_cq)
                plain = _a_thumb(pics["REPLY TO"], rx_cq)
                res.update(top=" ".join(top.split())[:60], bottom=" ".join(bot.split())[:60], replay=thumb, reply=plain)
                if not thumb or thumb[0] > 70 or thumb[1] < 0.4:
                    raise Refused(f"the Replay's miniature not found: frame grey {thumb and thumb[0]} (dark wanted), "
                                  f"likeness to the received picture {thumb and thumb[1]} (0.4 wanted)")
                if plain and plain[0] <= 70 and plain[1] >= 0.4:
                    raise Refused(f"the Reply has a miniature as well ({plain}): not told apart")
                st.confirm(f"Reply top {res['top']!r}, bottom {res['bottom']!r} ({words}); Replay miniature: frame "
                           f"{thumb[0]}, likeness {thumb[1]} (shift {thumb[2]},{thumb[3]}); the Reply's ring {plain}")
        if not words:
            return None, (f"Reply and Replay to {cs} sent and saved; the Replay's miniature found {res['replay']}; the "
                          f"Reply's calls not read (top {res['top']!r}, bottom {res['bottom']!r}); the picture sent "
                          f"reads them {res.get('drawn')} (top {res.get('sent_top')!r}, bottom "
                          f"{res.get('sent_bottom')!r}), the received boxes alike to it {res.get('like')} "
                          f"({_A_LIKE_MIN} wanted): look at it"), res
        how = (f"the Reply reads {cs} and {cl}" if "like" not in res else
               f"the Reply sent reads {cs} and {cl}, the received one's call boxes alike to it {res['like']}")
        return True, (f"{l}'s REPLY TO / REPLAY TO {cs} (rows named): {how}; the Replay's miniature of what {l} "
                      f"received (frame {res['replay'][0]}, likeness {res['replay'][1]})"), res
    except Refused as e:
        return _err(e, res)


# ---- SCAN CFG: STAY ON A SIGNAL, GO ON AFTER and the styles, on a carrier ----

_A_STAY_WORD = ["DOESN'T STOP", "2 S", "15 S", "1 MIN", "WHILE IT TALKS", "UNTIL YOU MOVE ON"]
_A_STAY_S = [0, 2, 15, 60, 300, None]
_A_QUIET_S = [1, 3, 5, 10]
# carriers in 20 m's CW end, quiet on the cable, 3 kHz apart (A takes a signal within 2.5 kHz of one it locked for the
# same one, and comes back to it only after 2 min: REVISIT_MS), A's place 3 kHz under each: the X6100's 50 kHz view
# round it (and the band's first view, its scan's first hop) then holds none of its own birdies (14.0513, 14.074: air
# sentry-lock), the X6200's 360 kHz all 20 m. Each locked one used once a test
_A_CARRIERS = (14004000, 14007000, 14010000, 14013000, 14016000, 14019000, 14022000, 14025000, 14028000, 14031000,
               14034000, 14037000, 14040000, 14043000, 14046000, 14049000)
               # past the nine a test takes: spares for those near a birdie of the listener's or its C LOG (_a_free),
               # a lock before a carrier or something steady of its own at one (_a_carrier). 14.034 the last up to
               # 12-06, and the X6100's 14.019 and 14.021 left WHILE IT TALKS 3 s none


def _a_birdies(L):
    """L's own steady carriers, Birdie Cal's list (/mnt/birdies.txt; none there, none): the Sentry never stops on a
    signal within two bins of one (app_sentry.c is_birdie), so a carrier there is never locked. The X6100's 14.018945
    kept its A off the carrier at 14.019 (scancfg-whole-stay WHILE IT TALKS 'never locked', 12-06)"""
    try:
        out = oa.ssh(L, "cat /mnt/birdies.txt 2>/dev/null; true")
    except (Refused, OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.split() if x.isdigit()]


def _a_unsure():
    """suite_cover_b's Unsure: SCAN CFG as found keeps its row from being found and put back"""
    import suite_cover_b as cb
    return cb.Unsure


def _a_near(v, hz, within=1500):
    return v is not None and abs(int(v) - hz) <= within


def _a_free(old, n, sc=None, birdies=()):
    """n carriers 3 kHz or more from C LOG's entries as found (a lock adds one; the put-back tells them apart) and 2 kHz
    or more from the listener's birdies (_a_birdies: never locked there). With C LOG's file set aside (sc.c_log_kept)
    any of those: a lock within 2 kHz of an entry of its own adds to that one (app_sentry.c hit_add), so the file then
    goes back whole by a restart (sc.c_log_touched, _a_scan_back). 14.003-14.050 holds 16 at most, and two of the
    X6100's own entries took 3 (12-05: 'C LOG has entries near ... 6 of 9 free')"""
    clear = [f for f in _A_CARRIERS if all(abs(f - b) > 2000 for b in birdies)]
    got = [f for f in clear if all(abs(f - x) > 3000 for x in old)]
    if len(got) < n and sc is not None and getattr(sc, "c_log_kept", False) and len(clear) >= n:
        sc.c_log_touched = True
        sc.spare = clear[n:]
        return clear[:n]
    if len(got) < n:
        raise Refused(f"C LOG has entries near the carriers this test needs ({len(got)} of {n} free)")
    if sc is not None:
        sc.spare = got[n:]          # for a carrier a lock before it spoils (_a_carrier)
    return got[:n]


class _AScan:
    """SCAN CFG worked on the listener's A: its row found once (suite_cover_b.cfg_find), then followed here; STAY,
    GO ON AFTER and STEP TIME stepped by pushes on their rows, the style by F1, each read back from gui_state; A's dial
    on the quiet frequency (the attenuator in) while it changes, as cfg_find does"""
    def __init__(self, o, L):
        import suite_cover_b as cb
        self.o, self.L, self.h, self.cb, self.row, self.row0 = o, L, L.host, cb, None, None
        self.spare, self.f = [], None     # _a_free's carriers left over; the one _a_carrier last used

    def look(self):
        a = self.cb.cfg_look(self.h)
        return a["dwell"], a["stay"], a["quiet"]

    def _quiet(self):
        bench.ensure(self.L, {"freq": self.cb.quiet_hz(self.L), "att": 1})

    def find(self):
        cb = self.cb
        cb.cfg_open(self.L, "A")
        try:
            self.row, self.row0 = cb.cfg_find(self.L, self.h)
        finally:
            cb.cfg_close(self.L)

    def _push_to(self, row, key, want, most):
        cb = self.cb
        cb.cfg_goto(self.L, self.row, row)
        self.row = row
        for _ in range(most):
            a = cb.cfg_look(self.h)
            if a[key] == want:
                return
            cb.cfg_push(self.L)
            cb.cfg_wait(self.h, lambda x, b=a[key]: x[key] != b, 4)
        if cb.cfg_look(self.h)[key] != want:
            raise Refused(f"{self.L.name}: SCAN CFG's {key} reads {cb.cfg_look(self.h)[key]}, not {want}")

    def set(self, dwell=None, stay=None, quiet=None):
        """The three settings to these (None: left); GO ON AFTER only with a stay that uses it (2 S to WHILE IT
        TALKS), so a stay of those first. Returns them as read back"""
        cb = self.cb
        if self.row is None:
            self.find()
        self._quiet()
        cb.cfg_open(self.L, "A")
        try:
            if quiet is not None:
                cur = cb.cfg_look(self.h)["stay"]
                if cur in (0, 5):
                    self._push_to(cb.CR["STAY"], "stay", stay if stay in (1, 2, 3, 4) else 1, 6)
                self._push_to(cb.CR["QUIET"], "quiet", quiet, 4)
            if stay is not None:
                self._push_to(cb.CR["STAY"], "stay", stay, 6)
            if dwell is not None:
                self._push_to(cb.CR["STEP"], "dwell", dwell, 4)
        finally:
            cb.cfg_close(self.L)
        return self.look()

    def style(self, k):
        """SCAN CFG's style k (cb.STYLE_NAMES) by its F1, each step read back"""
        cb = self.cb
        self._quiet()
        cb.cfg_open(self.L, "A")
        try:
            for _ in range(7):
                d, st, q = self.look()
                cur = cb.style_of(d, st, q)
                if cur == k:
                    return cur
                bench.tap(self.L, "F1")
                cb.cfg_wait(self.h, lambda a, c=cur: cb.style_of(a["dwell"], a["stay"], a["quiet"]) != c, 5)
            raise Refused(f"{self.L.name}: SCAN CFG's style never {cb.STYLE_NAMES[k]} by F1 ({self.look()})")
        finally:
            cb.cfg_close(self.L)

    def row_back(self):
        """SCAN CFG's chosen row as cfg_find found it (the GUI keeps it while it runs)"""
        if self.row is None or self.row0 is None or self.row == self.row0:
            return
        self.cb.cfg_open(self.L, "A")
        try:
            self.cb.cfg_goto(self.L, self.row, self.row0)
            self.row = self.row0
        finally:
            self.cb.cfg_close(self.L)

    def let_go(self):
        """A's lock let go (SCAN CFG's F2: GO ON for a held one, HOLD then GO ON for one not held), till alock 0"""
        if not int(self.L.state.get("alock") or 0):
            return
        self.cb.cfg_open(self.L, "A")
        try:
            for _ in range(3):
                bench.tap(self.L, "F2")
                time.sleep(0.8)
                if not int(self.L.state.get("alock") or 0):
                    break
        finally:
            self.cb.cfg_close(self.L)

    def let_go_off(self, f):
        """let_go for a lock away from f only, as the carrier at f keys: no tap once A is on f (or free), so the
        carrier's own lock is never the one let go"""
        def away():
            lk = int(self.L.state.get("alock") or 0)
            return lk and not _a_near(lk, f)
        if not away():
            return
        self.cb.cfg_open(self.L, "A")
        try:
            for _ in range(3):
                if not away():
                    break
                bench.tap(self.L, "F2")
                time.sleep(0.8)
        finally:
            self.cb.cfg_close(self.L)

    def scan(self, on):
        """A's F1 scan of the band on or off (gui_state's s.rout), on page A"""
        cb = self.cb
        if (cb.gstate(self.h).get("s.rout", 0) != 0) != on:
            bench.open_page(self.L, "A")
            bench.tap(self.L, "F1")
            cb.gwait(self.h, lambda g: (g.get("s.rout", 0) != 0) == on, 6)


_A_VISIT_HZ = 3000     # a lock let go keeps A off 2.5 kHz round it (app_sentry.c was_visited), and a lock's place
                       # sits up to 0.5 kHz off its signal
_A_TONE_HZ = 2800      # _a_carrier's tone, its dial this far under the carrier: the X6100 idle is heard at its dial,
                       # and A keeps off anything within 2.5 kHz of a lock it began for 2 min (app_sentry.c visit at
                       # track_start, was_visited): a lock on the dial 1 kHz under, let go, kept A off the carrier
                       # itself (scancfg-whole-stay 'never locked on 14.007', 12-05)


def _a_chain(S, tones, watch, out):
    """S's _A_TONE_HZ tone through its own TCI in stretches (secs each, under the Watch's 16 s), back to back with the
    gap of a new TCI client between them (about a second, under GO ON AFTER's 3 s): one shell loop on S, its pid kept
    so the Watch's stop ends it. out gets [(start, end)] as the radio said them"""
    oc = _a_oc()
    _a_sp.run(["scp", "-4", "-q", "-o", "BatchMode=yes", os.path.join(oc.HERE, "tci_tone_tx.py"),
               f"root@{S.host}:/tmp/tci_tone_tx.py"], check=True)
    body = "\n".join(f"python3 /tmp/tci_tone_tx.py '[[{_A_TONE_HZ}, {sec:.1f}]]' 0.3 {sec + 1.0:.1f} 50001 0.05"
                     for sec in tones)
    script = f"echo $$ > /tmp/bench_chain.pid\n{body}\nrm -f /tmp/bench_chain.pid\n"
    proc = _a_sp.Popen(["ssh", "-4", "-o", "BatchMode=yes", f"root@{S.host}", "cat > /tmp/bench_chain.sh && "
                        "sh /tmp/bench_chain.sh; rm -f /tmp/bench_chain.sh"], stdin=_a_sp.PIPE,
                       stdout=_a_sp.PIPE, stderr=_a_sp.STDOUT, text=True)
    proc.stdin.write(script)
    proc.stdin.close()
    while proc.poll() is None:
        if watch is not None and watch.why:
            _a_sp.run(["ssh", "-4", "-n", "-o", "BatchMode=yes", f"root@{S.host}",
                       "kill $(cat /tmp/bench_chain.pid) $(cat /tmp/tci_tone_tx.pid) 2>/dev/null; true"],
                      capture_output=True, timeout=20)
            proc.kill()
            break
        time.sleep(0.05)
    txt = proc.stdout.read() if proc.stdout else ""
    starts = [float(x) for x in re.findall(r"^start (\d+\.\d+)", txt, re.M)]
    ends = [float(x) for x in re.findall(r"^end (\d+\.\d+)", txt, re.M)]
    out.extend(zip(starts, ends))


def _a_busy(L, f, t0, t1, half=1500, over_db=6.0):
    """L's frames between t0 and t1 (one view), each bin averaged over them: the highest within half of f over its
    neighbours (the median bin of 1 kHz each side), when that is over_db (the Sentry's HEARD_DB: a lock there is still
    heard), else None. Averaged first, so noise alone stays a dB or two over them. Over its neighbours, not the view's
    median: the X6200's own passband lifts its spectrum 9-12 dB from 1 kHz under its dial to 2 kHz over it (measured
    12-06, the X6100's flat), and f is 3 kHz over L's dial: that lift read 8.5-9.7 dB 'busy' at every carrier tried
    (scancfg-whole-stay/-style x6100>x6200, 12-06). A steady line (the X6100's 14.0209) stands over its neighbours"""
    sums, n, view = None, 0, None
    for t, cen, wid, v in list(L.r.spectra):
        if not (t0 <= t <= t1) or not v:
            continue
        if view is None:
            view = (cen, wid, len(v))
        if (cen, wid, len(v)) != view:
            continue                        # the dial moved: one view's frames only
        lin = [10 ** (x / 10.0) for x in v]
        sums = lin if sums is None else [a + b for a, b in zip(sums, lin)]
        n += 1
    if n < 5:
        return None
    avg = [10 * math.log10(x / n + 1e-30) for x in sums]
    cen, wid, nb = view
    per = wid / nb
    a, b = int((f - half - (cen - wid / 2)) / per), int((f + half - (cen - wid / 2)) / per)
    if a >= nb or b < 0 or max(a, 0) > min(b, nb - 1):
        return None
    k = max(3, int(1000 / per))

    def local(i):
        nbr = sorted(avg[max(i - k, 0):i + k + 1])
        return nbr[len(nbr) // 2]
    over = max(avg[i] - local(i) for i in range(max(a, 0), min(b + 1, nb)))
    return round(over, 1) if over >= over_db else None


def _a_carrier(o, s, l, f, tones, label, sc, after_s=0.0, during=None, scan=False):
    """s's carrier at f (USB dial _A_TONE_HZ under it, a tone of that) in stretches tones, l's A watched every 0.1 s from
    before it to after_s s after it: [(t, alock, aheld, freq)], s's spans on the air (its tx history). A's place set
    3 kHz under f first (the remote's dial moves it) and A idle there before the carrier (a lock on something else in
    its view let go by SCAN CFG's F2, said: A comes back to it only after 2 min; one within 3 kHz of f, where A would
    then never take the carrier: f moved to one of sc.spare, sc.f the carrier used); scan: A's F1 scan (sc's) on 1.5 s
    into the carrier and off after; during(track): called each sample while the carrier is on. Over
    orch_cable.offset_over (the gates, the Watch, s armed and locked again); s's dial on 14.4 MHz after it (receive
    only, past 20 m), so nothing of s's stays on f nor in A's scans"""
    oc = _a_oc()
    S, L = o.r[s], o.r[l]
    # s on its over's dial first: idle there it is heard _A_TONE_HZ under the carrier (the X6200's A locked on the
    # X6100's dial, 14.0059, 3 s before the carrier and held it through SCANNER's 10 s after; 12-05 20:47): a lock on it
    # is let go below, before the carrier, and A keeps off it for 2 min
    for attempt in range(4):
        o.changing += 1
        try:
            bench.ensure(S, {"freq": f - _A_TONE_HZ, "mode": 2})
        finally:
            o.changing -= 1
        bench.ensure(L, {"freq": f - 3000, "mode": 2, "att": 0})
        time.sleep(2.5)
        near = None
        for _ in range(3):
            other = int(L.state.get("alock") or 0)
            if not other:
                break
            o.st.ev(f"{l}'s A locked on {other} before the carrier at {f / 1e6:.3f} (something in its view): let go",
                    "radio")
            # s's own idle dial (f - _A_TONE_HZ) is the lock let go on purpose: heard there, 2.8 kHz from the
            # carrier, past the 2.5 kHz A keeps off. Counted near (the place's 0.5 kHz margin), the carrier moved,
            # s's dial with it, and A locked on it again: no spare left (scancfg-whole-* x6100>x6200, 12-06 21:40)
            if abs(other - f) <= _A_VISIT_HZ and abs(other - (f - _A_TONE_HZ)) > 300:
                near = other
            sc.let_go()
            time.sleep(2.0)
        if int(L.state.get("alock") or 0):
            raise Refused(f"{l}'s A kept locking on {L.state.get('alock')} before the carrier at {f / 1e6:.3f} "
                          f"(something else in its view)")
        # something steady of l's own within A's 1.5 kHz of f (not in its Birdie Cal list): a lock on the carrier is
        # then still 'heard' after it, and never goes on (12-06: the X6100's 14.0209, 10 dB over its floor before and
        # after the carrier at 14.022, held WHILE IT TALKS past GO ON AFTER 3 s with the sender 50 kHz away)
        busy = _a_busy(L, f, time.time() - 2.0, time.time())
        if near is None and busy is None:
            break
        if near is not None:
            # a lock let go keeps A off 2.5 kHz round it for 2 min (app_sentry.c was_visited): the carrier there would
            # never be taken. The X6100's A locked on 14.0209 with its place at 14.019, and never took the carrier at
            # 14.022 (WHILE IT TALKS 3 s, 12-06): a spare carrier away from it
            spare = [x for x in sc.spare if abs(x - near) > _A_VISIT_HZ]
            why = f"{l}'s A let go of {near}, {abs(near - f)} Hz from the carrier at {f / 1e6:.3f}"
        else:
            spare = list(sc.spare)
            why = f"{l}'s spectrum {busy} dB over its floor within 1.5 kHz of the carrier at {f / 1e6:.3f} already"
        if not spare or attempt == 3:
            raise Refused(f"{why}, and no spare carrier ({sc.spare}, {attempt} moved already)")
        o.st.ev(f"{why}: the carrier moved to {spare[0] / 1e6:.3f}", "radio")
        sc.spare = [x for x in sc.spare if x != spare[0]]
        f = spare[0]
    sc.f = f
    track, spans = [], []

    def sample():
        track.append((time.time(), int(L.state.get("alock") or 0), int(L.state.get("aheld") or 0),
                      int(L.state.get("freq") or 0)))

    def body(watch):
        # and again as the carrier is about to key: a lock that came after the check above holds A away from it (12-06
        # 00:04: A locked on 14.057 8 s after its place was set, held it STAY 15 S's 15 s, took the carrier 20 s in
        # and held it past the carrier's end, the step's 'held None')
        for _ in range(3):
            other = int(L.state.get("alock") or 0)
            if not other or _a_near(other, f):
                break
            o.st.ev(f"{l}'s A locked on {other} as the carrier at {f / 1e6:.3f} keys (something in its view): let go",
                    "radio")
            sc.let_go()
            time.sleep(2.0)
        th = threading.Thread(target=_a_chain, args=(S, tones, watch, spans), daemon=True)
        th.start()
        t0 = time.time()
        scanned = False
        stray, strays = None, 0
        while th.is_alive():
            sample()
            # a ghost of the carrier itself takes A as it keys: the X6100's A locked 19.6 kHz under the X6200's
            # carrier four times on 12-06 (WHILE IT TALKS 3 s 'never locked'), the X6200's 47 kHz over the X6100's
            # (STAY 15 S 'held None'). Let go as an operator would (SCAN CFG's GO ON), a ghost then kept off 2 min;
            # never once A is on the carrier (let_go_off)
            lk = int(L.state.get("alock") or 0)
            if S.tx and lk and not _a_near(lk, f) and strays < 2 and not (stray and stray.is_alive()):
                strays += 1
                o.st.ev(f"{l}'s A locked on {lk} while the carrier at {f / 1e6:.3f} keys (a ghost of it): let go",
                        "radio")
                stray = threading.Thread(target=sc.let_go_off, args=(f,), daemon=True)
                stray.start()
            if scan and not scanned and S.tx and time.time() - t0 > 1.5:
                threading.Thread(target=sc.scan, args=(True,), daemon=True).start()      # the sampling goes on
                scanned = True
            if during is not None:
                during(track)
            time.sleep(0.1)
        th.join(5)
    t_start = time.time()
    oc.offset_over(o, s, l, f - _A_TONE_HZ, 2, label, body, pair_ignore=_A_KEEP)
    # s's dial off at once, receive only: the X6100 left on its over's dial kept something on f after it (its key-up
    # leak, or its idle dial's 2.8 kHz under: the X6200's A held 14.016 9 s past the carrier at GO ON AFTER 1 s, and
    # let go 0.9 s after s's dial moved, scancfg-whole-stay 12-06). A station far off leaves nothing: the lock's end
    # is judged on the carrier's alone. Past 20 m's top (14.4 MHz), where A's scans of the band take nothing: an idle
    # X6100 dial draws A's locks, 14.30 so in sentry3-a-scan-stop (12-06)
    o.changing += 1
    try:
        bench.ensure(S, {"freq": 14400000})
    finally:
        o.changing -= 1
    end = time.time() + after_s
    while time.time() < end:
        sample()
        if during is not None:
            during(track)
        time.sleep(0.1)
    if scan:
        sc.scan(False)
    on_air = oc.tx_spans(S, t_start)
    return track, on_air


def _a_changes(track, t_ref):
    """The track's changes of A's lock and dial: [(s from t_ref, alock, dial)]"""
    out, last = [], None
    for t, lk, _, fq in track:
        if (lk, fq) != last:
            out.append((round(t - (t_ref or t), 1), lk, fq))
            last = (lk, fq)
    return out[-12:]


def _a_after(L, f, on, secs):
    """What l's own spectrum showed after s's carrier at f: the level at f (A's lock bins, 1.5 kHz) and at s's dial
    under it (_A_TONE_HZ, 300 Hz) over the 2 s before the carrier ({"before"}) and each second after it ({"after":
    [(s, at f, at the dial)]}), dB as l's frames read them: the evidence when a lock outlives GO ON AFTER (12-06: the
    X6200 held 14.022 16 s past the carrier at GO ON AFTER 5 s; 12-05: 9.8 s for 3)"""
    if not on or not on[0][0] or not on[-1][1]:
        return {}
    t_on, end = on[0][0], on[-1][1]

    def at(hz, a, b, half):
        v, _ = bench.spectrum_level(L, hz, a, b, half=half)
        return None if v is None else round(v, 1)
    return {"before": (at(f, t_on - 2.5, t_on - 0.5, 1500), at(f - _A_TONE_HZ, t_on - 2.5, t_on - 0.5, 300)),
            "after": [(k, at(f, end + k, end + k + 1, 1500), at(f - _A_TONE_HZ, end + k, end + k + 1, 300))
                      for k in range(int(secs))]}


def _a_sender_away(o, s, l, f, away=50000, secs=6.0):
    """l's A still locked near f well after s's carrier: s's dial moved away (receive only) and how soon the lock then
    ends: None, it was not locked; the seconds, it ended (s still sent something on f after its over: a leak of s's);
    'held', it did not (l's own: something at its own dial). Said either way (12-06: the X6200 held the X6100's tone
    36 s past its over, 'last heard 0.0 s before', its frames' floor a fast median)"""
    S, L = o.r[s], o.r[l]
    if not _a_near(L.state.get("alock"), f):
        return None
    f0 = int(S.state.get("freq", 0))
    o.changing += 1
    try:
        bench.ensure(S, {"freq": f0 + away})
    finally:
        o.changing -= 1
    t0 = time.time()
    while time.time() - t0 < secs:
        if not _a_near(L.state.get("alock"), f):
            return round(time.time() - t0, 1)
        time.sleep(0.1)
    return "held"


def _a_lock(track, f, after=0.0):
    """The first lock on f in the track (at or after after): (its start, its end or None, held seen)"""
    t_on = t_off = None
    held = False
    for t, lk, hd, _ in track:
        if t < after:
            continue
        if t_on is None and _a_near(lk, f):
            t_on = t
        elif t_on is not None:
            if _a_near(lk, f):
                held = held or bool(hd)
            else:
                t_off = t
                break
    return t_on, t_off, held


_A_C_LOG_FILE = "/mnt/sentry_log.txt"      # C LOG (app_sentry.c HITS_FILE, BOARD_DATA)
_A_C_LOG_MAX = 64                           # app_sentry.c HITS
_A_C_LOG_ROOM = 12                          # the most entries a scan test adds


def _a_scan_ready(o, s, l, label):
    """Both on A, 14.200 USB at 0.1 W; l's A not scanning, no PRIORITY, its style one of the five (put back to it
    after); C LOG as found kept: (the _AScan, the style found, C LOG's text, its entries' frequencies)"""
    import suite_air_c as ac
    # l's A is the style's AUTO under test: landing on 14.200 it may stop on what it hears there before the carriers
    # (12-06: the X6100 on 14.2135, both runs, heard by it alone), its dial and mode moved; declared for the set-up
    with o.step(f"both on A, 14.200 USB; {s}'s A by hand, {l}'s A idle, SCAN CFG as found") as st, \
            bench.apart({k: bench.STEPPED for k in _A_KEEP},
                        f"{label}: {l}'s A (its SCAN CFG style's AUTO) may stop on what it hears at 14.200 before the "
                        f"test's carriers"):
        o.both_page("A")
        # s's A by hand (a VFO step: MAN-OVERRIDE, kept till a scan of its own starts): its SCAN CFG style's AUTO lock
        # otherwise moves the sender's dial and mode onto what it hears (12-06: the X6100 to 14.2135 a second after
        # the set, OUT OF SYNC; to 14.0167 in CW between the test's own sets)
        S = o.r[s]
        S.take_control()
        o.changing += 1
        try:
            S.send("knob main 1")
            time.sleep(1.0)
        finally:
            o.changing -= 1
        o.both({"freq": 14200000, "mode": 2, "pwr": H.W})
        sc = _AScan(o, o.r[l])
        g = sc.cb.gstate(sc.h)
        if g.get("s.rout", 0) or g.get("s.prio", 0):
            raise Refused(f"{l}'s A as found: routine {g.get('s.rout')}, priority {g.get('s.prio')}: left alone")
        d, stay, q = sc.look()
        k0 = sc.cb.style_of(d, stay, q)
        if k0 == 5:
            raise Refused(f"{l}'s SCAN CFG as found is CUSTOM ({d} ms, stay {stay}, quiet {q}): no row could be found "
                          f"and put back")
        before = sc.cb.log_text(sc.h)
        old = [hz for hz, _, _ in ac.log_rows(sc.h)]
        sc.c_log_old = old
        # 64 at most (app_sentry.c HITS): the test's locks (a dozen at most) push the radio's oldest out of a full
        # one (12-05: the X6100's 57, the test refused). Its file kept aside then, put back after by a planned GUI
        # restart if any went (the list is the GUI's own, read at its start)
        sc.c_log_kept = len(old) + _A_C_LOG_ROOM > _A_C_LOG_MAX
        if sc.c_log_kept:
            oa.ssh(sc.L, "set -- save\n" + oa.KEEP.format(f=_A_C_LOG_FILE))
        st.confirm(f"style {sc.cb.STYLE_NAMES[k0]}, C LOG {len(old)} entries" +
                   (" (its file kept aside: the oldest may go)" if sc.c_log_kept else ""))
    return sc, k0, before, old


def _a_scan_back(o, l, sc, k0, before, said):
    """A's scan off, its lock let go, SCAN CFG's style as found (F1), C LOG as found (its entries taken out by C's
    own F2): what did not go back said"""
    import suite_air_c as ac
    try:
        sc.scan(False)
        sc.let_go()
        sc.style(k0)
        sc.row_back()
    except (Refused, OSError) as e:
        said.append(f"SCAN CFG not put back: {e}")
    kept = getattr(sc, "c_log_kept", False)
    back = []
    try:
        if not ac.c_log_back(sc.L, sc.h, before, back):
            back.append("C LOG not as found")
    except (Refused, OSError) as e:
        back.append(f"C LOG not put back: {e}")
    if kept:
        try:
            now = {hz for hz, _, _ in ac.log_rows(sc.h)}
            lost = [hz for hz in sc.c_log_old if hz not in now]
            if lost or getattr(sc, "c_log_touched", False):
                oa.gui_restart(o, l, f"C LOG's file put back ({len(lost)} of its oldest entries gone, carriers near "
                                     f"its own: {getattr(sc, 'c_log_touched', False)})",
                               between="set -- back\n" + oa.KEEP.format(f=_A_C_LOG_FILE))
                now = {hz for hz, _, _ in ac.log_rows(sc.h)}
                back = [x for x in back if not x.startswith("C LOG")] if all(hz in now for hz in sc.c_log_old) \
                    else back + [f"C LOG: {len([hz for hz in sc.c_log_old if hz not in now])} of its own entries "
                                 f"not back after the restart"]
            else:
                oa.ssh(sc.L, "rm -f /tmp/bench_cov_" + _A_C_LOG_FILE.replace("/", "_"))
        except (Refused, OSError, subprocess.SubprocessError) as e:
            back.append(f"C LOG's file not put back: {e}")
    said.extend(back)
    for x in said:
        o.st.ev(f"{l}: {x}", "bad")


def t_a_scancfg_stay(o, s, l):
    """SCAN CFG's STAY ON A SIGNAL and GO ON AFTER on l's A (its AUTO lock: state alock, the frequency it stopped on),
    s's carrier at 0.1 W, each on its own frequency (A comes back to one it locked only after 2 min):
      DOESN'T STOP: no lock in 10 s of carrier; 2 S, 15 S, 1 MIN: the lock ends that long after it began while the
      carrier still talks; WHILE IT TALKS: held for the whole carrier, ended GO ON AFTER (1, 3, 5, 10 s, each) after
      it stops, the four in order; WHILE IT TALKS's cap: a carrier that never stops left after 5 minutes; UNTIL YOU MOVE
      ON: still held 12 s after the carrier, SCAN CFG's F2 (GO ON) ends it. The carrier's long stretches are 13 s
      tones back to back (each under the Watch's 16 s). SCAN CFG and C LOG as found after"""
    res, said = {}, []
    sc = None
    try:
        sc, k0, before, old = _a_scan_ready(o, s, l, "scancfg-whole-stay")
        fl = _a_free(old, 9, sc, _a_birdies(o.r[l]))
        fs = iter(fl[1:])               # fl[0]: DOESN'T STOP's, never locked, so the cap's carrier too
        tol = 4.5 if "6100" in l else 4.0
        with bench.apart({k: bench.STEPPED for k in _A_KEEP},
                         f"scancfg-whole-stay: {l}'s A locks on {s}'s carriers and moves its own dial, mode, filter; "
                         f"{s} keys {_A_TONE_HZ} Hz under each"):
            with o.step("DOESN'T STOP: no lock in 10 s of carrier") as st:
                f = fl[0]
                sc.set(stay=0)
                track, on = _a_carrier(o, s, l, f, [10.0], f"scancfg-whole-stay none {s}>{l}", sc, after_s=2)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, _, _ = _a_lock(track, f)
                res["none"] = {"f": f, "locked": t_on is not None}
                if t_on is not None:
                    raise Refused(f"DOESN'T STOP: A locked on {f / 1e6:.3f}")
                st.confirm(str(res["none"]))
            for stay, tones in ((1, [10.0]), (2, [13.0, 13.0]), (3, [13.0] * 6)):
                with o.step(f"STAY {_A_STAY_WORD[stay]}: the lock ends {_A_STAY_S[stay]} s in, the carrier still on") \
                        as st:
                    f = next(fs)
                    got = sc.set(stay=stay, quiet=3)
                    n_log = _a_log_n(o.r[l])
                    track, on = _a_carrier(o, s, l, f, tones, f"scancfg-whole-stay {_A_STAY_WORD[stay]} {s}>{l}", sc)
                    f = sc.f                    # a spare when a lock before it spoiled the one asked
                    t_on, t_off, _ = _a_lock(track, f)
                    end = on[-1][1] if on and on[-1][1] else None
                    held = (t_off - t_on) if t_on and t_off else None
                    res[_A_STAY_WORD[stay]] = {"f": f, "held_s": held and round(held, 1),
                                               "before_end_s": t_off and end and round(end - t_off, 1), "set": got}
                    if t_on is None:
                        raise Refused(f"STAY {_A_STAY_WORD[stay]}: A never locked on {f / 1e6:.3f}")
                    if held is None or not _A_STAY_S[stay] - 0.5 <= held <= _A_STAY_S[stay] + tol:
                        # what ended it (12-05: 2 S held 1.06 s, as GO ON AFTER's 1 s would): SCAN CFG as read back
                        # and the listener's own Sentry lines from the step
                        res[_A_STAY_WORD[stay]]["sentry"] = [x[:160] for x in _a_log_since(o.r[l], n_log, "sentry")][-8:]
                        raise Refused(f"STAY {_A_STAY_WORD[stay]}: held {held} s ({_A_STAY_S[stay]} wanted; SCAN CFG "
                                      f"{got}; {res[_A_STAY_WORD[stay]]['sentry']})")
                    if end is not None and t_off > end - 0.5:
                        raise Refused(f"STAY {_A_STAY_WORD[stay]}: left only as the carrier ended")
                    st.confirm(str(res[_A_STAY_WORD[stay]]))
            gone = {}
            for q in (0, 1, 2, 3):
                with o.step(f"WHILE IT TALKS, GO ON AFTER {_A_QUIET_S[q]} s: held while it talks, left "
                            f"{_A_QUIET_S[q]} s after") as st:
                    f = next(fs)
                    sc.set(stay=4, quiet=q)
                    n_log = _a_log_n(o.r[l])
                    track, on = _a_carrier(o, s, l, f, [8.0], f"scancfg-whole-stay talks {_A_QUIET_S[q]} {s}>{l}", sc,
                                           after_s=_A_QUIET_S[q] + 8)
                    f = sc.f                    # a spare when a lock before it spoiled the one asked
                    t_on, t_off, _ = _a_lock(track, f)
                    end = on[-1][1] if on and on[-1][1] else None
                    g = (t_off - end) if t_off and end else None
                    gone[q] = g
                    res[f"talks {_A_QUIET_S[q]} s"] = {"f": f, "gone_s": g and round(g, 1)}
                    if g is None or not _A_QUIET_S[q] - 0.5 <= g <= _A_QUIET_S[q] + tol:
                        res[f"talks {_A_QUIET_S[q]} s"]["spectrum"] = _a_after(o.r[l], f, on, _A_QUIET_S[q] + 8)
                        res[f"talks {_A_QUIET_S[q]} s"]["sender_away"] = _a_sender_away(o, s, l, f)
                        res[f"talks {_A_QUIET_S[q]} s"]["sentry"] = [
                            x[:160] for x in _a_log_since(o.r[l], n_log, "sentry")][-8:]
                    if t_on is None or end is None:
                        k = res[f"talks {_A_QUIET_S[q]} s"]
                        raise Refused(f"WHILE IT TALKS: A never locked on {f / 1e6:.3f} (or the carrier's end unseen; "
                                      f"A's locks {_a_changes(track, on[0][0] if on else time.time())}; "
                                      f"{k.get('sentry')})")
                    if t_off is not None and t_off < end - 0.3:
                        raise Refused(f"WHILE IT TALKS: left {end - t_off:.1f} s before the carrier ended")
                    if g is None or not _A_QUIET_S[q] - 0.5 <= g <= _A_QUIET_S[q] + tol:
                        k = res[f"talks {_A_QUIET_S[q]} s"]
                        raise Refused(f"GO ON AFTER {_A_QUIET_S[q]} s: left {g} s after the carrier ({l}'s spectrum at "
                                      f"the lock, at {s}'s dial: {k.get('spectrum')}; {k.get('sentry')})")
                    st.confirm(str(res[f"talks {_A_QUIET_S[q]} s"]))
            if not gone[0] < gone[1] < gone[2] < gone[3]:
                raise Refused(f"GO ON AFTER 1, 3, 5, 10 s left after {[round(gone[q], 1) for q in range(4)]} s: not in "
                              f"order")
            with o.step("WHILE IT TALKS's cap: a carrier of over 5 min left after 5 min") as st:
                f = fl[0]
                sc.set(stay=4, quiet=3)
                track, on = _a_carrier(o, s, l, f, [13.0] * 25, f"scancfg-whole-stay cap {s}>{l}", sc)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, t_off, _ = _a_lock(track, f)
                end = on[-1][1] if on and on[-1][1] else None
                held = (t_off - t_on) if t_on and t_off else None
                res["cap"] = {"f": f, "held_s": held and round(held, 1)}
                if t_on is None or held is None or not 299.5 <= held <= 300 + tol or (end and t_off > end - 0.5):
                    raise Refused(f"WHILE IT TALKS's cap: held {held} s on a carrier of {len(on)} stretches (300 s, "
                                  f"before its end, wanted)")
                st.confirm(str(res["cap"]))
            with o.step("UNTIL YOU MOVE ON: still held 12 s after the carrier; SCAN CFG's F2 ends it") as st:
                f = next(fs)
                sc.set(stay=5)
                track, on = _a_carrier(o, s, l, f, [8.0], f"scancfg-whole-stay hold {s}>{l}", sc, after_s=12)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, t_off, held = _a_lock(track, f)
                if t_on is None or t_off is not None or not _a_near(o.r[l].state.get("alock"), f):
                    raise Refused(f"UNTIL YOU MOVE ON: locked {t_on is not None}, still there 12 s after "
                                  f"{t_off is None}")
                sc.cb.cfg_open(o.r[l], "A")
                try:
                    t_g = time.time()
                    bench.tap(o.r[l], "F2")
                    moved = None
                    while time.time() - t_g < 4:
                        if not _a_near(o.r[l].state.get("alock"), f):
                            moved = round(time.time() - t_g, 1)
                            break
                        time.sleep(0.1)
                finally:
                    sc.cb.cfg_close(o.r[l])
                res["hold"] = {"f": f, "held_flag": held, "go_on_s": moved}
                if moved is None:
                    raise Refused("UNTIL YOU MOVE ON: SCAN CFG's F2 (GO ON) did not end the lock within 4 s")
                st.confirm(str(res["hold"]))
        return True, f"SCAN CFG's STAY and GO ON AFTER on {l}'s A: {res}", res
    except (Refused, _a_unsure()) as e:
        return _err(e, res)
    finally:
        if sc is not None:
            o.changing += 1
            try:
                with bench.apart({k: bench.STEPPED for k in _A_KEEP},
                                 "scancfg-whole-stay: SCAN CFG and C LOG put back"):
                    _a_scan_back(o, l, sc, k0, before, said)
            finally:
                o.changing -= 1
        oa.home_both(o)


def t_a_scancfg_style(o, s, l):
    """SCAN CFG's styles on a signal, l's A scanning 20 m (its F1) as s's carrier talks at 0.1 W, each style on its own
    frequency, A's lock read from the state (alock): BROWSE never stops (no lock, the scan goes on); SCANNER holds it
    while it talks and goes on 3 s after; SAMPLER leaves after 15 s while it still talks; STOP & STAY (A's own lock, no
    scan started: a scan lets a held lock go) holds it 12 s after it ends till SCAN CFG's F2 (GO ON); SURVEY leaves after 2 s and writes it into C LOG. The style set by SCAN
    CFG's F1, read back from gui_state; SCAN CFG and C LOG as found after"""
    import suite_air_c as ac
    res, said = {}, []
    sc = None
    try:
        sc, k0, before, old = _a_scan_ready(o, s, l, "scancfg-whole-style")
        fs = iter(_a_free(old, 5, sc, _a_birdies(o.r[l])))
        tol = 4.5 if "6100" in l else 4.0
        L = o.r[l]
        with bench.apart({k: bench.STEPPED for k in _A_KEEP},
                         f"scancfg-whole-style: {l}'s A scans 20 m and locks on {s}'s carriers; {s} keys {_A_TONE_HZ} Hz "
                         f"under each"):
            with o.step("BROWSE: no lock on the carrier, the scan goes on") as st:
                f = next(fs)
                sc.style(0)
                track, on = _a_carrier(o, s, l, f, [10.0], f"scancfg-whole-style BROWSE {s}>{l}", sc, after_s=2,
                                       scan=True)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, _, _ = _a_lock(track, f)
                oa.shot(o, L, "scancfg-whole-style BROWSE: the carrier marked")
                dials = sorted({x[3] for x in track})
                res["BROWSE"] = {"f": f, "locked": t_on is not None, "dials": len(dials)}
                if t_on is not None:
                    raise Refused(f"BROWSE locked on {f / 1e6:.3f}")
                st.confirm(str(res["BROWSE"]))
            with o.step("SCANNER: held while it talks, on 3 s after") as st:
                f = next(fs)
                sc.style(1)
                n_log = _a_log_n(o.r[l])
                track, on = _a_carrier(o, s, l, f, [10.0], f"scancfg-whole-style SCANNER {s}>{l}", sc, after_s=10,
                                       scan=True)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, t_off, _ = _a_lock(track, f)
                end = on[-1][1] if on and on[-1][1] else None
                g = (t_off - end) if t_off and end else None
                res["SCANNER"] = {"f": f, "gone_s": g and round(g, 1),
                                  # A's lock and dial as they changed, s from the carrier's end (12-06: held 9.8 s
                                  # after it for GO ON AFTER's 3), and the GUI's own word on the lock's end
                                  "track": _a_changes(track, end),
                                  "sentry": [x[:200] for x in _a_log_since(o.r[l], n_log, "sentry")][-6:]}
                if t_on is None or end is None or (t_off is not None and t_off < end - 0.3):
                    raise Refused(f"SCANNER: locked {t_on is not None}, left before the carrier ended "
                                  f"{t_off is not None and end is not None and t_off < end - 0.3}")
                if g is None or not 2.5 <= g <= 3 + tol:
                    raise Refused(f"SCANNER: went on {g} s after the carrier (3 wanted)")
                st.confirm(str(res["SCANNER"]))
            with o.step("SAMPLER: left 15 s in, the carrier still on") as st:
                f = next(fs)
                sc.style(2)
                track, on = _a_carrier(o, s, l, f, [13.0, 13.0], f"scancfg-whole-style SAMPLER {s}>{l}", sc,
                                       scan=True)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, t_off, _ = _a_lock(track, f)
                end = on[-1][1] if on and on[-1][1] else None
                held = (t_off - t_on) if t_on and t_off else None
                res["SAMPLER"] = {"f": f, "held_s": held and round(held, 1)}
                if held is None or not 14.5 <= held <= 15 + tol or (end and t_off > end - 0.5):
                    raise Refused(f"SAMPLER: held {held} s (15, the carrier still on, wanted)")
                st.confirm(str(res["SAMPLER"]))
            with o.step("STOP & STAY: held 12 s after the carrier; SCAN CFG's F2 goes on") as st:
                f = next(fs)
                sc.style(3)
                # no F1 scan under it: a scan started lets a held lock go (app_sentry.c set_routine: STOP & STAY's is
                # held), and the lock's visit then keeps A off the carrier still talking (12-05: 'locked True, left
                # True'). A's own AUTO lock in this style is what holds
                track, on = _a_carrier(o, s, l, f, [8.0], f"scancfg-whole-style STAY {s}>{l}", sc, after_s=12)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, t_off, held = _a_lock(track, f)
                if t_on is None or t_off is not None:
                    raise Refused(f"STOP & STAY: locked {t_on is not None}, left {t_off is not None}")
                sc.cb.cfg_open(L, "A")
                try:
                    t_g = time.time()
                    bench.tap(L, "F2")
                    moved = None
                    while time.time() - t_g < 4:
                        if not _a_near(L.state.get("alock"), f):
                            moved = round(time.time() - t_g, 1)
                            break
                        time.sleep(0.1)
                finally:
                    sc.cb.cfg_close(L)
                res["STOP & STAY"] = {"f": f, "held_flag": held, "go_on_s": moved}
                if moved is None:
                    raise Refused("STOP & STAY: SCAN CFG's F2 did not move A on within 4 s")
                st.confirm(str(res["STOP & STAY"]))
            with o.step("SURVEY: left 2 s in, the carrier still on; written into C LOG") as st:
                f = next(fs)
                sc.style(4)
                t_s = ac.radio_now(sc.h)
                track, on = _a_carrier(o, s, l, f, [10.0], f"scancfg-whole-style SURVEY {s}>{l}", sc, scan=True)
                f = sc.f                    # a spare when a lock before it spoiled the one asked
                t_on, t_off, _ = _a_lock(track, f)
                end = on[-1][1] if on and on[-1][1] else None
                held = (t_off - t_on) if t_on and t_off else None
                ac.log_saved(sc.h, t_s, 75.0)
                rows = [hz for hz, _, _ in ac.log_rows(sc.h)]
                logged = any(abs(hz - f) <= 2000 for hz in rows)
                res["SURVEY"] = {"f": f, "held_s": held and round(held, 1), "c_log": logged}
                if held is None or not 1.5 <= held <= 2 + tol or (end and t_off > end - 0.5):
                    raise Refused(f"SURVEY: held {held} s (2, the carrier still on, wanted)")
                if not logged:
                    raise Refused(f"SURVEY: no C LOG entry near {f / 1e6:.3f} ({rows[:6]})")
                st.confirm(str(res["SURVEY"]))
        return True, f"SCAN CFG's styles on {l}'s A, scanning 20 m: {res}", res
    except (Refused, _a_unsure()) as e:
        return _err(e, res)
    finally:
        if sc is not None:
            o.changing += 1
            try:
                with bench.apart({k: bench.STEPPED for k in _A_KEEP},
                                 "scancfg-whole-style: SCAN CFG and C LOG put back"):
                    _a_scan_back(o, l, sc, k0, before, said)
            finally:
                o.changing -= 1
        oa.home_both(o)


# ---- part a: the coverage map and the Test rows ----

COVERS_A = {
    "cwkbd-whole-osk": (["cwkbd-onscreen-keyboard"], []),
    "field-whole-cq-voice": (["field-cq-ssb-voice"], []),
    "ft8-whole-cq-grid": (["ft8-grid-4char"], []),
    "ft8-whole-cq-modifier": (["ft8-cq-modifier"], []),
    "ft8-whole-hound": (["ft8-hound-mode"], []),
    "ft8-whole-row-colours": (["ft8-row-colours"], []),
    "psk-whole-dx-rst": (["psk-dx-call-rst"], []),
    "sstv-whole-cq": (["sstv-tx-cq"], []),
    "sstv-whole-tx-mode": (["sstv-tx-mode"], []),
    "sstv-whole-reply-replay": (["sstv-tx-reply-replay"], []),
    "scancfg-whole-stay": (["scancfg-stay-goon"], []),
    "scancfg-whole-style": (["scancfg-style-behaviour"], []),
}

# (name, fn(o, s, l), est s, role ({S} the sender, {L} the listener), what)
_A_PAIRS = [
    ("cwkbd-whole-osk", t_a_cwkbd_osk, 120, "{S} TX, {L} RX (0.1 W, cable)",
     "CW Keyboard with no keyboard: MFK press and Send on an empty line open the on-screen keyboard, its keyboard key "
     "closes it sending nothing, 'TEST TEST' picked by the MFK keyed only at OK and decoded"),
    ("field-whole-cq-voice", t_a_field_voice_cq, 150, "{S} TX, {L} RX (0.1 W, cable)",
     "Field Ops' CQ in USB plays the voice CQ ('CQ SOTA' in /mnt/msg: stepped tones): on the air, the listener's "
     "S-meter up and every step in its audio; CQ again stops it"),
    ("ft8-whole-cq-grid", t_a_ft8_grid, 300, "{S} TX, {L} RX; {L} TX (TCI) between, one at a time (0.1 W, cable)",
     "FT8 with a standard call: the QTH's square in capitals in a CQ, an answer and a Hound call; a 2-character QTH "
     "sends none"),
    ("ft8-whole-cq-modifier", t_a_ft8_cq_modifier, 200, "{S} TX, {L} RX (0.1 W, cable)",
     "FT8's CQ Modifier button: POTA and DX decoded as 'CQ POTA/DX <call> JO22', one unsupported refused, none plain"),
    ("ft8-whole-hound", t_a_ft8_hound, 720, "{S} TX (the Fox, TCI), {L} TX (the Hound) in turn (0.1 W, cable)",
     "Hound: off at open, TX CQ refused, the call in the second period at 1000-3000 Hz as a hash, stopped after 2 min; "
     "R-report on the Fox's offset then 300 Hz away, stopped after 11 periods; RR73 logs and stops"),
    ("ft8-whole-row-colours", t_a_ft8_row_colours, 330, "{S} TX, {L} TX in turn (a QSO, 0.1 W, cable)",
     "FT8's row kinds and worked marks the colours follow: to you, own TX, worked here (struck), worked on another "
     "band, a new CQ"),
    ("psk-whole-dx-rst", t_a_psk_dx_rst, 120, "{S} TX, {L} RX (0.1 W, cable)",
     "PSK31: the DX call from 'DE <call>', cleared by its hold, typed; RST snt stepped and put back by its hold"),
    ("sstv-whole-cq", t_a_sstv_cq, 90, "{S} TX, {L} RX (0.1 W, cable)",
     "SSTV's CALL CQ in Robot 8: the listener's picture reads 'CQ CQ SSTV' and the call"),
    ("sstv-whole-tx-mode", t_a_sstv_tx_mode, 300, "{S} TX, {L} RX; {L} TX back in turn (0.1 W, cable)",
     "SSTV's TX Mode Scottie S1 by its button, kept over a GUI restart, a CQ in it (both logs); a received Robot 8 "
     "picture does not change it"),
    ("sstv-whole-reply-replay", t_a_sstv_reply_replay, 200, "{S} TX, {L} RX; {L} TX back in turn (0.1 W, cable)",
     "SSTV's SET TARGET CALLSIGN, REPLY TO and REPLAY TO: the rows named, the reply's calls, the replay's miniature of "
     "the picture received"),
    ("scancfg-whole-stay", t_a_scancfg_stay, 1200, "{S} TX (carriers), {L} RX (0.1 W, cable)",
     "SCAN CFG's STAY ON A SIGNAL (DOESN'T STOP, 2 S, 15 S, 1 MIN, WHILE IT TALKS and its 5-minute cap, UNTIL YOU MOVE "
     "ON) and GO ON AFTER 1/3/5/10 s, timed on the listener's A lock"),
    ("scancfg-whole-style", t_a_scancfg_style, 420, "{S} TX (carriers), {L} RX (0.1 W, cable)",
     "SCAN CFG's styles on a carrier, A scanning 20 m: BROWSE no lock, SCANNER while it talks + 3 s, SAMPLER 15 s, "
     "STOP & STAY till F2, SURVEY 2 s and its C LOG entry"),
]


def tests_a(Test, A, B):
    """Part a's rows: each test both ways, 'name x6100>x6200' and 'name x6200>x6100', its sender named in the role"""
    out = []
    for name, fn, est, how, what in _A_PAIRS:      # how: the role
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", how.format(S=s.upper(), L=l.upper()), what,
                            lambda o, fn=fn, s=s, l=l: fn(o, s, l), est))
    return out


# ==== part b: Bands, Flights, Weather, Propagation, Internet radio ====
#
# What each test adds over the partial one is said in its docstring. Shared here: the helpers' runs watched on the
# radio (a ps loop in the background: when each one started and ended, its arguments), the word boxes of a picture
# (tesseract's tsv), the plot's geometry, a test station on the radio itself (a small HTTP server on 127.0.0.1 that
# plays silent MP3, a tone as WAV or Ogg, playlists, HLS and a station that drops, and logs every request with its
# User-Agent), a fake Nominatim, and the helpers run with a recording urlopen (every request they would make, none
# made). The remote command "dark 0|1" (the GUI's from 12-04, screen_light.c backlight_bench_dark): the screen dark
# with the bench's own connection not counted as a viewer (screen_light.c watched(): a remote viewer counts as
# seeing the screen, so "only while lit" cannot be seen while the bench is connected).

_B_HEAD_BOX = (10, 120, 790, 166)           # an app's header line (app_frame head_left / head_right)
_B_TEST_POS = (10.123456, 20.654321)        # the phone's position for the tests: a place nobody lives near
_B_TEST_GRID = "KK00mb"                     # a test locator near it, not the station's (put back after)
_B_TEST_CC = ("JP", "Japan", 35.65, 139.74)  # a test country: its code, name and place (src/countries_data.inc)
_B_COL_W = 375                              # Bands' column: (APP_FRAME_W - 18) / 2
_B_BANDS = ["160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m"]
_B_DIG = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "@": "0", "I": "1", "l": "1", "|": "1", "i": "1",
                        "!": "1", "S": "5", "s": "5", "$": "5", "B": "8", "Z": "2", "z": "2", "G": "6", "b": "6",
                        "g": "9", "q": "9", "A": "4"})
_B_DIGC = "0-9OoDQ@Il|i!Ss$BZzGbgqA"         # the characters OCR gives for digits (a regex class's inside)
_B_DARK_HOOK = ("needs a GUI hook: a remote command 'dark 1' / 'dark 0' (the panel dark, as screen_off_always, and "
                "the bench's own connection not counted as a viewer by backlight_viewers) so the dark screen's rule "
                "can be seen with the bench connected")


def _b_wi():
    return _mod("orch_cov_w_internet")


def _b_digits_rx(text):
    """text (a time "06:45") as a regex for OCR: each digit or its lookalikes, ':' or '.' for ':'"""
    look = _b_wi().OCR_DIGITS
    return "".join("[" + re.escape(look.get(c, c)) + "]" if c.isdigit() else "[:.]" if c == ":" else re.escape(c)
                   for c in text)


def _b_n(s):
    """An OCR'd number: its lookalike letters as digits; None when it is not one"""
    t = re.sub(r"[^0-9+-]", "", str(s).translate(_B_DIG))
    try:
        return int(t)
    except ValueError:
        return None


def _b_rx(v, dec=0):
    return _b_wi()._num_rx(v, dec)


def _b_lang(r):
    try:
        return (oa.cfg(r, "language") or "").strip() or "en"
    except Refused:
        return "en"


def _b_version(r):
    return oa.ssh(r, "cat /usr/share/x6100/app-version 2>/dev/null; true").strip()


def _b_gui_version(r):
    """The running GUI's own version (its hello: 'GoldCorpHF - v0.3.12.49'), what the helpers' User-Agent carries
    (X6100_FW): a hot-installed GUI is newer than the image's app-version (11-29: 0.3.12.49 against 0.3.12.48)"""
    m = re.search(r"v?(\d+\.\d+(?:\.\d+)+)", str(H.hello(r) or ""))
    return m.group(1) if m else ""


def _b_call(r):
    try:
        return (oa.cfg(r, "callsign") or "").strip().upper()
    except Refused:
        return ""


def _b_loc_centre(loc):
    """The centre of a locator of 4, 6 or 8 characters (src/qth/qth.c qth_str_to_pos, its middle)"""
    g = loc.strip()
    lon, lat = -180 + (ord(g[0].upper()) - 65) * 20.0, -90 + (ord(g[1].upper()) - 65) * 10.0
    ls, as_ = 20.0, 10.0
    if len(g) >= 4:
        lon, lat, ls, as_ = lon + int(g[2]) * 2.0, lat + int(g[3]), 2.0, 1.0
    if len(g) >= 6:
        lon += (ord(g[4].upper()) - 65) * 5 / 60
        lat += (ord(g[5].upper()) - 65) * 2.5 / 60
        ls, as_ = 5 / 60, 2.5 / 60
    if len(g) >= 8:
        lon += int(g[6]) * 5 / 600
        lat += int(g[7]) * 2.5 / 600
        ls, as_ = 5 / 600, 2.5 / 600
    return lat + as_ / 2, lon + ls / 2


# ---- the helpers' runs, watched on the radio ----

_B_PW = r"""f={f}; : > $f
( end=$(( $(date +%s) + {secs} )); while [ $(date +%s) -lt $end ]; do t=$(date +%s)
  ps w | grep -E '{pat}' | grep -v grep | sed "s/^/$t /" >> $f; usleep 250000; done ) </dev/null >/dev/null 2>&1 &
echo $! > $f.pid; true"""


def _b_pw_start(r, tag, pattern, secs):
    """A loop on r in the background noting every 0.25 s the processes like pattern (ps w, each line with the time);
    its file. pattern: an extended regex in single quotes, [x] keeping grep from finding itself"""
    f = f"/tmp/bench_pw_{tag}.txt"
    oa.ssh(r, _B_PW.format(f=f, secs=int(secs), pat=pattern))
    return f


def _b_pw_stop(r, f):
    try:
        oa.ssh(r, f"kill $(cat {f}.pid) 2>/dev/null; rm -f {f}.pid; true")
    except (Refused, OSError):
        pass


def _b_runs(r, f, sub=None):
    """The runs the loop saw: [{pid, t0, t1, cmd}] by their start (t1: last seen), those whose command has sub. The
    shell the GUI's system() starts ('sh -c HELPER ... 2>/dev/null') is not a run of its own: its child is (each run
    was counted twice, the shell and the python under it: Flights' gaps [-1, 46, -1, 61], 12-04)"""
    out = {}
    for line in oa.ssh(r, f"cat {f} 2>/dev/null; true").splitlines():
        p = line.split(None, 3)             # the time, ps w's PID and USER, then the whole command
        if len(p) < 4 or not p[0].isdigit():
            continue
        t, pid, cmd = int(p[0]), p[1], p[3].strip()
        if re.match(r"(/bin/)?sh -c ", cmd):
            continue
        if sub and sub not in cmd:
            continue
        x = out.setdefault(pid, {"pid": pid, "t0": t, "t1": t, "cmd": cmd})
        x["t1"] = max(x["t1"], t)
    return sorted(out.values(), key=lambda x: x["t0"])


def _b_run_after(r, f, sub, t, secs, what):
    """The first run (sub in its command) that started at t - 1 or later, waited for up to secs; Refused when none"""
    end = time.time() + secs
    while True:
        got = [x for x in _b_runs(r, f, sub) if x["t0"] >= int(t) - 1]
        if got:
            return got[0]
        if time.time() > end:
            raise Refused(f"{r.name}: {what}: no {sub!r} run within {secs:.0f} s")
        time.sleep(1.0)


def _b_idle(r, f, sub, secs=40):
    """Until no run like sub is going (its last line older than 1 s)"""
    end = time.time() + secs
    while time.time() < end:
        live = [x for x in _b_runs(r, f, sub) if time.time() - x["t1"] < 1.5]
        if not live:
            return
        time.sleep(1.0)


# ---- pictures: word boxes, crops ----

def _b_tsv(path, box, psm=11, scale=3):
    """The words tesseract finds in box of a screenshot, in screen pixels: [{text, x, y, w, h}], from the picture
    inverted (the GUI's light text) and as it is (dark text on a filled row)"""
    import subprocess as sp
    if not path or not os.path.exists(path) or not os.path.exists(oa.TESSERACT):
        return []
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L").crop(box)
    big = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
    out = []
    for k, pic in enumerate((ImageOps.invert(big), big)):
        tmp = f"{path}.tsv{k}.png"
        pic.save(tmp)
        try:
            txt = sp.run([oa.TESSERACT, tmp, "-", "--psm", str(psm), "tsv"], capture_output=True, text=True,
                         timeout=60).stdout
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        for line in txt.splitlines()[1:]:
            c = line.split("\t")
            if len(c) >= 12 and c[11].strip():
                out.append({"text": c[11].strip(), "x": box[0] + int(c[6]) // scale, "y": box[1] + int(c[7]) // scale,
                            "w": int(c[8]) // scale, "h": int(c[9]) // scale})
    return out


def _b_word_at(words, pattern):
    """The first word box like pattern (a regex, any case)"""
    rx = re.compile(pattern, re.I)
    return next((w for w in words if rx.fullmatch(re.sub(r"[^\w/+-]", "", w["text"]))), None)


def _b_rgb(path):
    from PIL import Image
    import numpy as np
    return np.asarray(Image.open(path).convert("RGB")).astype(int)


def _b_lum(a):
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def _b_text(o, r, label, box=None, psm=6):
    """(picture, its text: the whole screen and box stretched)"""
    p = oa.shot(o, r, label)
    t = oa.ocr(p, psm=11)
    if box:
        t += "\n" + oa.ocr(p, box=box, psm=psm, stretch=True)
    return p, t


def _b_head(o, r, label):
    """(picture, the app's header line read)"""
    p = oa.shot(o, r, label)
    return p, oa.ocr(p, box=_B_HEAD_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, box=_B_HEAD_BOX, psm=11)


# ---- the screen dark (the remote's dark 1|0) ----

def _b_hook(r, cmd, word):
    """cmd sent; False when the remote does not know it ('err unknown command WORD')"""
    n0 = len(r.errs)
    r.take_control()
    r.send(cmd)
    time.sleep(1.5)
    return not any(f"unknown command {word}" in e for e in list(r.errs)[n0:])


@contextlib.contextmanager
def _b_dark(o, rs):
    """The radios' panels dark with the bench not counted as a viewer (the remote's 'dark 1'), lit again after ('dark
    0'). Refused with what the GUI needs when it has no such command (a GUI before 12-04)"""
    done = []
    try:
        for r in rs:
            if not _b_hook(r, "dark 1", "dark"):
                raise Refused(f"{r.name}: {_B_DARK_HOOK}")
            done.append(r)
        o.st.ev("the panels dark, the bench not a viewer (dark 1)", "radio")
        time.sleep(2)
        yield
    finally:
        for r in done:
            try:
                r.send("dark 0")
            except (Refused, OSError):
                pass
        time.sleep(1.5)


# ---- Bands: each band's row, the best band framed, the bars, who heard you ----

def _b_word(lv):
    return "HIGH" if lv >= 5 else "GOOD" if lv >= 4 else "FAIR" if lv >= 2 else "POOR" if lv else "-"


def _b_levels(spots, rbn):
    """src/field/bands.c field_bands: a cluster spot weighs 5 skimmer spots, the busiest band 6"""
    act = [s * 5 + b for s, b in zip(spots, rbn)]
    mx = max([1] + act)
    return [a * 5 // mx + (1 if a else 0) for a in act]


def _b_best(spots, rbn, heard):
    """The best band (field_bands: who hears you counts most), None when every score is 0"""
    best, score = None, 0
    for i in range(len(spots)):
        sc = heard[i] * 1000 + spots[i] * 10 + rbn[i]
        if sc > score:
            best, score = i, sc
    return best


def _b_band_grid(words):
    """(x, y) of the Bands window's first cell from the band names read (dialog_bands.c: two columns of six cells,
    COL_W x 30 at 32 px, the name 8 px in, centred): the median of what each name read gives; None with fewer than 2"""
    xs, ys = [], []
    for w in words:
        t = re.sub(r"[^0-9A-Za-z]", "", w["text"])
        m = re.fullmatch(rf"([{_B_DIGC}]{{1,3}})[mM]", t)
        if not m:
            continue
        name = m.group(1).translate(_B_DIG) + "m"
        if name not in _B_BANDS:
            continue
        b = _B_BANDS.index(name)
        xs.append(w["x"] - 8 - (b // 6) * (_B_COL_W + 6))
        ys.append(w["y"] + w["h"] / 2 - 15 - (b % 6) * 32)
    if len(xs) < 2:
        return None
    return int(statistics.median(xs)), int(statistics.median(ys))


def _b_cell(grid, b):
    x, y = grid[0] + (b // 6) * (_B_COL_W + 6), grid[1] + (b % 6) * 32
    return (x, y, x + _B_COL_W, y + 30)


def _b_parse_band(txt):
    """(word, (cluster, rbn), (heard, best snr)) of a Bands row's text; None where not read"""
    word = counts = heard = None
    for line in txt.splitlines():
        t = " ".join(line.split())
        m = re.search(rf"([{_B_DIGC}]{{1,3}})\s*/\s*([{_B_DIGC}]{{1,3}})", t)
        if m and counts is None and _b_n(m.group(1)) is not None and _b_n(m.group(2)) is not None:
            counts = (_b_n(m.group(1)), _b_n(m.group(2)))
            rest = t[m.end():]
            h = re.search(rf"([{_B_DIGC}]{{1,2}})\s+([+-]\s?[{_B_DIGC}]{{1,2}})\s*d\s*B", rest)
            if h and _b_n(h.group(1)) is not None and _b_n(h.group(2)) is not None:
                heard = (_b_n(h.group(1)), _b_n(h.group(2)))
        w = re.search(r"\b(HIGH|GOOD|FAIR|POOR)\b", t.upper())
        if w and word is None:
            word = w.group(1)
    return word, counts, heard


def _b_bands_app(r, timeout=3.0):
    """The Bands app's rows as drawn, by the remote's 'bandsapp?' (the bench's read-only hook, 12-04): {sel, best,
    rows: [[word, level, cluster, rbn, heard, snr]] by band}, {} while the app is closed. The pixel font's slashed 0
    reads as 4, 8, H or @, so the counts on the screen are judged against these, look-alikes allowed"""
    for _ in range(2):
        t0 = time.time()
        r.send("bandsapp?")
        end = t0 + timeout
        while time.time() < end:
            with r.lock:
                got = [x for at, x in list(r.lines) if at >= t0 - 0.05 and x.startswith("bandsapp ")]
            if got:
                return json.loads(got[-1][9:])
            time.sleep(0.05)
    raise Refused(f"{r.name}: no answer to bandsapp? (a GUI from before v0.3.12.50, or a link stalled)")


def _b_bands_read(o, r, label):
    """Every band's row of the Bands window as read: {picture, grid, rows: [{word, counts, heard}] by band, sel (the
    filled row), framed (the cell framed, None none), bars ({band: lit px}), status (the status line's words)}"""
    app = _b_bands_app(r)
    p = oa.shot(o, r, label)
    grid = _b_band_grid(_b_tsv(p, oa.WINDOW_BOX))
    if not grid:
        raise Refused(f"{r.name}: {label}: the band names not read on the window ({os.path.basename(p or '')})")
    a = _b_rgb(p)
    lum = _b_lum(a)
    rows, bars, lit_edges = [], {}, {}
    sel = None
    for b in range(len(_B_BANDS)):
        x0, y0, x1, y1 = _b_cell(grid, b)
        txt = oa.ocr(p, box=(x0, y0, x1, y1), psm=7, stretch=True)
        rows.append(dict(zip(("word", "counts", "heard"), _b_parse_band(txt)), text=txt,
                         ctext=oa.ocr(p, box=(x0 + 230, y0 + 2, x0 + 372, y1 - 2), psm=7, scale=4)))
        # the filled cell: lit over most of its inside (0.96 against 0.09 at most, 12-04). Not oa._bars: it takes
        # each pixel row's middle value across the window, and a cell is half its width (two columns): never found
        if (lum[y0 + 4:y1 - 4, x0 + 4:x1 - 4] > 110).mean() > 0.6:
            sel = b
        # the frame: the cell's top and bottom edges lit along most of their length (a 1 px border)
        edge = lambda y: max(float((lum[yy, x0 + 6:x1 - 6] > 110).mean()) for yy in range(y - 3, y + 4)
                             if 0 <= yy < lum.shape[0])
        lit_edges[b] = (edge(y0), edge(y1 - 1), float((lum[y0 + 10, x0 + 6:x1 - 6] > 110).mean()))
        # the bar: the first lit run at the cell's middle row past the name (a level 0 bar is the track's colour)
        row = list(lum[y0 + 15, x0 + 66:x0 + int(_B_COL_W * 0.6)] > 80) + [False]
        start, run, i = None, 0, 0
        while i < len(row) - 1:             # the first lit run of 5 px or more: a glyph's stroke is thinner
            if row[i]:
                k = i
                while row[k]:
                    k += 1
                if k - i >= 5:
                    start, run = i, k - i
                    break
                i = k
            i += 1
        # its start from the cell's left edge: the two columns' bars start 382 px apart, one median of absolute
        # starts set the right column's to 0 px (17 m to 10 m at level 1, 12-04)
        bars[b] = (66 + start if start is not None else None, run)
    framed = [b for b, (t, bt, mid) in lit_edges.items() if b != sel and t > 0.8 and bt > 0.8 and mid < 0.6]
    status = oa.ocr(p, box=oa.WINDOW_BOX, psm=6, stretch=True)
    return {"picture": p, "grid": grid, "rows": rows, "sel": sel, "framed": framed, "bars": bars, "status": status,
            "app": app}


def _b_bands_judge(n, got, fresh):
    """The rows read against the code's rules: each word from the counts' levels, the bars' lengths by level, the
    framed band the best one (when it is not the filled row), the cluster counts at least the fresh spots of the
    remote's list (its newest 80 of the app's 300), who heard you as the status line says. Returns what it found"""
    rows = got["rows"]
    app = (got.get("app") or {}).get("rows") or []
    if len(app) != len(_B_BANDS):
        raise Refused(f"{n}: bandsapp? gave {len(app)} rows, not {len(_B_BANDS)} ({got.get('app')})")
    # the counts as the app drew them (bandsapp?), each seen on its row, look-alikes allowed (the pixel font's
    # slashed 0 reads as 4, 8, H or @: 'the counts of 160m, 80m, 60m, 6m not read', 12-04)
    for b, x in enumerate(rows):
        x["counts"] = (app[b][2], app[b][3])
        x["heard"] = (app[b][4], app[b][5]) if app[b][4] else None
    unseen = [f"{_B_BANDS[b]} {app[b][2]} / {app[b][3]}" for b, x in enumerate(rows)
              if not any(oa.ocr_alike(t.replace("H", "0").replace("a", "0"), f"{app[b][2]}{app[b][3]}")
                         for t in (x["ctext"], x["text"]))]
    if len(unseen) > 1:
        raise Refused(f"{n}: the counts {unseen} (bandsapp?) not seen on their rows "
                      f"({[' '.join(rows[_B_BANDS.index(u.split()[0])]['ctext'].split()) for u in unseen]})")
    spots = [x["counts"][0] for x in rows]
    rbn = [x["counts"][1] for x in rows]
    heard = [x["heard"][0] if x["heard"] else 0 for x in rows]
    lv = _b_levels(spots, rbn)
    bad = [f"{_B_BANDS[b]} {spots[b]}/{rbn[b]} reads {x['word'] or '-'}, level {lv[b]} is {_b_word(lv[b])}"
           for b, x in enumerate(rows) if x["counts"] and (x["word"] or "-") != _b_word(lv[b])]
    if bad:
        raise Refused(f"{n}: activity words against the counts: {bad}")
    low = [f"{band} {spots[_B_BANDS.index(band)]} < {k}" for band, k in fresh.items()
           if band in _B_BANDS and spots[_B_BANDS.index(band)] < k - 1]
    if low:
        raise Refused(f"{n}: cluster counts under the remote's fresh spots: {low}")
    # the bars: the busiest band's the whole track; each other 6 + level x (track - 6) / 6 px; level 0 unlit
    starts = [s for b, (s, w) in got["bars"].items() if s is not None and w >= 10 and b != got["sel"]]
    x0 = statistics.median(starts) if starts else None
    width = {b: (w if s is not None and x0 is not None and abs(s - x0) <= 4 else 0) for b, (s, w) in got["bars"].items()}
    busiest = [width[b] for b in range(len(lv)) if lv[b] == max(lv) and b != got["sel"]]
    if max(lv) > 0 and busiest:            # (the busiest band the filled row: no track length to scale by)
        bw = max(busiest)
        # not the filled row: lit across, its bar is not told from the fill by brightness (20 m's read 28 px, 12-04)
        off = [f"{_B_BANDS[b]} {width[b]} px (level {lv[b]}: {6 + lv[b] * (bw - 6) / 6:.0f})" for b in range(len(lv))
               if b != got["sel"] and rows[b]["counts"]
               and (abs(width[b] - (6 + lv[b] * (bw - 6) / 6)) > 5 if lv[b] else width[b] > 7)]
        if off:
            raise Refused(f"{n}: the bars' lengths against their levels: {off}")
    best = _b_best(spots, rbn, heard)
    framed = got["framed"]
    if best is None and framed:
        raise Refused(f"{n}: no band has a score, {[_B_BANDS[b] for b in framed]} framed")
    if best is not None and best != got["sel"] and framed != [best]:
        raise Refused(f"{n}: the best band is {_B_BANDS[best]}, framed: {[_B_BANDS[b] for b in framed]}")
    st = oa.squash(got["status"])
    nobody, heard_by = oa.squash("Nobody heard you") in st, oa.squash("Heard by") in st
    if not nobody and not heard_by:
        raise Refused(f"{n}: the status line says neither 'Nobody heard you' nor 'Heard by'")
    if nobody and any(heard):
        raise Refused(f"{n}: 'Nobody heard you' with heard counts on {[_B_BANDS[b] for b in range(11) if heard[b]]}")
    if heard_by and not any(heard):
        raise Refused(f"{n}: 'Heard by' on the status line, no band shows who heard")
    snr = [x["heard"][1] if x["heard"] else None for x in rows]
    return {"spots": spots, "rbn": rbn, "heard": heard, "snr": snr, "levels": lv,
            "best": _B_BANDS[best] if best is not None else
            None, "framed": [_B_BANDS[b] for b in framed], "sel": _B_BANDS[got["sel"]] if got["sel"] is not None else
            None, "heard_by": heard_by}


def _b_bands_check(o, label):
    """Bands open on both a minute: the rows judged (the filled row moved off the best band first, so its frame
    shows); the filled row starts on the dial's band and MFK 1 moves it to the next band. {radio: what it found}"""
    wi = _b_wi()
    names = ("Bands",)
    # the dial on 20 m first: Bands fills the row of the dial's band as it opens (a dial on no band, 5.9 MHz left by
    # the test before, filled 160m, 12-04), and open_both moves the dial only after
    o.both({"freq": 14200000, "mode": 2})
    oa.open_both(o, 119, "Bands", 14200000, 2)
    time.sleep(60)

    def one(n, r):
        fresh = {}
        for x in wi.spots(r):
            band = wi.band_of(x["f"])
            if x.get("a", 99) <= 25 and band:
                fresh[band] = fresh.get(band, 0) + 1
        got = _b_bands_read(o, r, f"{label} rows")
        if got["sel"] != _B_BANDS.index("20m"):
            raise Refused(f"{n}: opened on 14.200 the filled row is "
                          f"{_B_BANDS[got['sel']] if got['sel'] is not None else 'none'}, not 20m")
        oa.turn(r, "mfk", 1, names, rest=1.5)
        got2 = _b_bands_read(o, r, f"{label} mfk 1")
        if got2["sel"] != _B_BANDS.index("17m"):
            raise Refused(f"{n}: MFK 1 from 20m filled "
                          f"{_B_BANDS[got2['sel']] if got2['sel'] is not None else 'none'}, not 17m")
        out = _b_bands_judge(n, got2, fresh)
        if out["best"] == "17m":            # its frame under the filled row: one more row, and judged again
            oa.turn(r, "mfk", 1, names, rest=1.5)
            out = _b_bands_judge(n, _b_bands_read(o, r, f"{label} mfk 2"), fresh)
        out["fresh"] = fresh
        return out
    return oa.each(o, one, wait=150)


def t_b_bands_rows(o):
    """Bands (119) on both, a minute open on 14.200: every band's cell read on its own (located from the band names'
    word boxes): its word follows the levels the code works out from its 'cluster / RBN' counts (a cluster spot as 5
    skimmer spots, the busiest band 6), its bar 6 + level x (track - 6) / 6 px long (level 0 unlit), the cluster count
    at least the remote's spots of the last 25 minutes on that band; the best band (who heard you x 1000 + cluster x
    10 + RBN) framed; 'Nobody heard you' with no heard cell, or 'Heard by' with them; the filled row on 20 m, MFK 1
    moves it to 17 m. Adds over inet-bands-activity: per-band reading, the words against the counts, the bars, the
    frame, the status line and heard cells, where the filled row starts and goes. Who heard you with real hits:
    bands-whole-heard"""
    _net("the DX cluster's and RBN's spots in Bands")
    res = {}
    try:
        with o.step("Bands on both a minute; each row judged; the filled row 20 m, MFK 1: 17 m") as s:
            res = _b_bands_check(o, "bands")
            s.confirm(str({n: {k: v[k] for k in ("best", "framed", "levels", "heard_by")} for n, v in res.items()}))
        return True, f"Bands' rows on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_b_bands_heard(o):
    """Bands with someone hearing the station: the owner gets the station's call spotted by a skimmer (a CQ in CW
    from a radio on an antenna, the bench's radios being on the cable), the test waits up to 15 minutes for 'Heard
    by' on both radios' status line; then the whole row check (bands-whole-rows' rules) with real hits: the heard
    band's cell 'N  +X dB', the best SNR on the status line among the cells' bests, the heard band framed as best
    (who heard you counts 1000 times a spot)"""
    _net("the RBN's spots of the station's own call in Bands")
    _hands("the owner calling CQ in CW with the station's call from a radio on an antenna, for a skimmer to hear")
    res = {}
    try:
        with o.step("Bands open on both; the owner calls CQ in CW on the air: 'Heard by' within 15 min") as s:
            oa.open_both(o, 119, "Bands", 14200000, 2)
            _banner(o, "CALL CQ IN CW WITH THIS STATION'S CALL FROM A RADIO ON AN ANTENNA (A SKIMMER MUST HEAR IT)")

            def wait_heard(n, r):
                end = time.time() + 900
                while True:
                    p, t = _b_text(o, r, "bands waiting for heard", box=oa.WINDOW_BOX)
                    if oa.ocr_has(t, "Heard by"):
                        snrs = [_b_n(x) for x in re.findall(rf"\s([+-][{_B_DIGC}]{{1,2}})\b", t)]
                        return [x for x in snrs if x is not None]
                    if time.time() > end:
                        raise Refused(f"{n}: nobody heard the call within 15 min")
                    time.sleep(20)
            res["snrs"] = oa.each(o, wait_heard, wait=960)
            s.confirm(str(res["snrs"]))
        with o.step("the rows with the hits: the heard cell, the best SNR, the heard band framed as best") as s:
            oa.close_both(o)
            got = _b_bands_check(o, "bands heard")
            for n, v in got.items():
                hb = [b for b in range(11) if v["heard"][b]]
                if not hb:
                    raise Refused(f"{n}: 'Heard by' said, no band's cell shows who heard")
                top = max(v["heard"][b] for b in hb)
                if v["best"] not in [_B_BANDS[b] for b in hb if v["heard"][b] == top]:
                    raise Refused(f"{n}: best {v['best']}, not the band heard most ({[_B_BANDS[b] for b in hb]})")
                cell = max((v["snr"][b] for b in hb if v["snr"][b] is not None), default=None)
                said = max(res["snrs"].get(n) or [-99])
                if cell is None or cell < said:
                    raise Refused(f"{n}: the cells' best SNR {cell} under the status line's {said:+d} dB")
            res["rows"] = got
            s.confirm(str({n: (v["heard"], v["best"], v["framed"]) for n, v in got.items()}))
        return True, f"Bands with the call heard: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- Flights: the plot and the list, the polling ----

_B_FLIGHTS_JSON = "/tmp/x6100-flights.json"
_B_FLIGHTS_CACHE = "/tmp/x6100-flights-cache.json"
_B_FL = ("Flights",)
_B_COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def _b_compass(b):
    return _B_COMPASS[int((b + 22.5) / 45) % 8]


def _b_ident(a):
    return a.get("call") or a.get("reg") or a.get("hex") or ""


def _b_flights_answer(r, since, secs=40):
    end = time.time() + secs
    j = {}
    while time.time() < end:
        j = _json(r, _B_FLIGHTS_JSON)
        if (j.get("t") or 0) >= since - 1:
            return j
        time.sleep(2)
    raise Refused(f"{r.name}: {_B_FLIGHTS_JSON} not written within {secs} s ({j.get('t')})")


def _b_list_head(words):
    """(left x, top y) of the Flights list's heads (Flight, Type, Altitude, Speed, Distance), from their word boxes"""
    heads = {k: _b_word_at(words, k) for k in ("Flight", "Type", "Altitude", "Speed", "Distance")}
    found = {k: v for k, v in heads.items() if v}
    if not heads["Flight"] or len(found) < 3:
        return None
    return heads["Flight"]["x"], int(statistics.median(v["y"] for v in found.values()))


def _b_row_text(a):
    """What the list's row of an aircraft shows (dialog_flights.c show_rows): ident, type, altitude, speed, distance"""
    alt = "ground" if a.get("ground") else f"{int(a['alt_m'])} m" if a.get("alt_m") is not None else "-"
    sp = f"{int(a['kmh'])} km/h" if a.get("kmh") is not None else "-"
    d, b = float(a.get("dist_km") or 0), int(a.get("brg") or 0)
    dist = (f"{d:.1f}" if d < 10 else f"{d:.0f}") + f" km {_b_compass(b)} {b}"
    return _b_ident(a), a.get("type") or "", alt, sp, dist


def _b_head_has(text, word):
    """word in an app's header as read: loosely (ocr_has), its digits as look-alikes (ocr_alike), or each digit any one
    mark, its letters as they are: the header's slashed zeros read '#f' ('Locator KK00mb' as 'Locator KK#fmb', 12-04)"""
    if oa.ocr_has(text, word) or oa.ocr_alike(text, word):
        return True
    if not re.search(r"\d", word):
        return False
    pat = r"\s*".join(r"\S" if c.isdigit() else re.escape(c) for c in word.upper() if not c.isspace())
    return re.search(pat, " ".join(text.upper().split())) is not None


def _b_row_match(txt, a):
    """How many of the row's five cells the text has (loosely), and which not"""
    cells = _b_row_text(a)
    # each digit standing for its look-alikes too: the list's slashed zero read 8, 9 or 4 ('AAL306' as 'AAL386',
    # '10058 m' as '19858 m', 12-04)
    # and the pixel font's 7 read as '?' (a flight's 75 as '?S', 12-04)
    txt = txt.replace("?", "7")
    miss = [c for c in cells if c and not (oa.ocr_has(txt, c.replace(" ", "")) or oa.ocr_alike(txt, c))]
    return 5 - len(miss), miss


def _b_plot_geom(path, x0, y0, x1, y1):
    """(cx, cy, r) of the Flights plot in box: its cross lines are the row and the column with the most pixels unlike
    the panel; the row's ends are the centre -+ the radius (dialog_flights.c plot_draw_cb)"""
    import numpy as np
    a = _b_rgb(path)[y0:y1, x0:x1]
    bg = np.median(a.reshape(-1, 3), axis=0)
    lit = np.abs(a - bg).sum(axis=2) > 30
    # not the panel's frame: its lines run the box's whole width or height unbroken, the cross lines end at the
    # circle and the dots and names break them (12-04: the frame's row y 174 taken for the cross's, 217 px of 222)
    rs, cs = lit.sum(axis=1), lit.sum(axis=0)
    frame_c = cs >= 0.95 * lit.shape[0]
    rs[rs >= 0.95 * lit.shape[1]] = 0
    cs[frame_c] = 0
    yr, xc = int(np.argmax(rs)), int(np.argmax(cs))
    xs = np.nonzero(lit[yr] & ~frame_c)[0]
    if len(xs) < 40:
        return None
    cx, rad = (xs.min() + xs.max()) / 2, (xs.max() - xs.min()) / 2
    if abs(cx - xc) > 4:
        return None
    return x0 + cx, y0 + yr, rad, bg


def _b_plot_judge(n, p, ac, km, sel, geom):
    """The dots where the aircraft are: north up, the radio in the middle, distance to scale; an emergency red; on
    the ground unlike the airborne; the chosen one larger. Returns what it found"""
    import numpy as np
    cx, cy, rad, bg = geom
    a = _b_rgb(p)
    found, cols = 0, {"air": [], "ground": [], "emerg": []}
    pts = []
    for i, x in enumerate(ac):
        d, b = float(x.get("dist_km") or 0), float(x.get("brg") or 0)
        if d > km:
            continue
        px = int(round(cx + rad * d / km * math.sin(math.radians(b))))
        py = int(round(cy - rad * d / km * math.cos(math.radians(b))))
        patch = a[py - 1:py + 2, px - 1:px + 2].reshape(-1, 3)
        if not len(patch):
            continue
        c = patch.mean(axis=0)
        pts.append(i)
        if np.abs(c - bg).sum() > 60:
            found += 1
            kind = "emerg" if x.get("emerg") else "ground" if x.get("ground") else "air" if i != sel else None
            if kind:
                cols[kind].append(c)
    if not pts:
        raise Refused(f"{n}: no aircraft within the plot's {km} km")
    if found < 0.7 * len(pts):
        raise Refused(f"{n}: dots at {found} of the {len(pts)} aircraft's places (north up, the radio in the middle)")
    for c in cols["emerg"]:
        if not (c[0] > 150 and c[0] > 1.6 * c[1] and c[0] > 1.6 * c[2]):
            raise Refused(f"{n}: an emergency's dot not red ({c.astype(int).tolist()})")
    if cols["air"] and cols["ground"]:
        ma, mg = np.mean(cols["air"], axis=0), np.mean(cols["ground"], axis=0)
        if np.abs(ma - mg).sum() < 40:
            raise Refused(f"{n}: the ground's dots coloured as the airborne ({mg.astype(int).tolist()})")
    return {"dots": f"{found}/{len(pts)}", "ground": len(cols["ground"]), "emerg": len(cols["emerg"])}


def _b_label_reads(p, x, y, right):
    """The name beside a plot dot at (x, y), read alone (dialog_flights.c draws it in sony_14 from x+6, y-8; the
    plot's right edge clips it): its lit pixels black on white and the grey inverted, each at scales 4 and 6, psm 7
    and 8, capitals and digits only, from x+3 and x+6. The plot's names are the smallest text on the screen: the
    whole plot's read got a six-letter name only by its first four, from the list beside it (12-05)"""
    from PIL import Image, ImageOps
    if not p or not os.path.exists(oa.TESSERACT):
        return []
    whole, out = Image.open(p).convert("L"), []
    for dx in (3, 6):
        box = (int(round(x)) + dx, int(round(y)) - 9, int(min(x + 97, right)), int(round(y)) + 9)
        if box[2] - box[0] < 8:
            continue
        im = whole.crop(box)
        top = max(im.getdata())
        if top < 60:
            continue
        bw = im.point(lambda v, t=top // 2: 0 if v > t else 255)
        inv = ImageOps.invert(ImageOps.autocontrast(im))
        for pic, sc, how in ((bw, 4, Image.NEAREST), (bw, 6, Image.NEAREST), (inv, 4, Image.LANCZOS),
                             (inv, 6, Image.LANCZOS)):
            tmp = f"{p}.label.png"
            ImageOps.expand(pic.resize((pic.width * sc, pic.height * sc), how), border=20, fill=255).save(tmp)
            try:
                for psm in (7, 8):
                    out.append(subprocess.run([oa.TESSERACT, tmp, "-", "--psm", str(psm), "-c",
                                               "tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"],
                                              capture_output=True, text=True, timeout=30).stdout.strip())
            finally:
                with contextlib.suppress(OSError):
                    os.remove(tmp)
    return out


def _b_label_named(p, a, km, geom, right):
    """a's name read beside its dot: a read alike to 0.8 (difflib) or more (one read with a 6 before it, the dot's edge,
    still alike)"""
    import difflib
    ident = _b_ident(a)
    d, b = float(a.get("dist_km") or 0), float(a.get("brg") or 0)
    if not ident or d > km:
        return False
    cx, cy, rad, _ = geom
    x, y = cx + rad * d / km * math.sin(math.radians(b)), cy - rad * d / km * math.cos(math.radians(b))
    # a dot near the plot's right edge has its name clipped there (drawn rightwards, the plot clips it): what fits
    # judged, sony_14 about 6.5 px a letter (four letters of six shown, 12-05)
    w = oa.squash(ident)[:max(3, int((right - x - 6) / 6.5))]
    return any(difflib.SequenceMatcher(None, oa.squash(t)[:len(w) + 2], w).ratio() >= 0.8
               for t in _b_label_reads(p, x, y, right))


def t_b_flights_plot(o):
    """Flights (203) on both, the answer in /tmp/x6100-flights.json: the list nearest first (the answer's order, its
    distances rising) and its six rows as the code writes them (flight/registration/hex, type, 'N m'/ground,
    'N km/h', 'D km DIR B'), each row read on its own under the heads' word boxes; the plot: its cross lines' centre
    and radius, 'N' on top, the rings' km (a third, two thirds, the range), a dot at every aircraft's place (north
    up, distance to scale), an emergency red, the ground unlike the airborne; names on the plot with 15 aircraft or
    fewer, else only the chosen one's; MFK 1: the filled row from the first to the second and the two detail lines
    the second aircraft's (ident, registration, type; altitude, speed, track). Adds over inet-flights: the columns
    and their units, the order, the whole plot, the names rule, the detail lines"""
    _net("the Flights services (airplanes.live, adsb.lol)")
    res = {}
    try:
        with o.step("Flights open on both: the answer, the list's rows, the plot") as s:
            t0 = time.time()
            oa.open_both(o, 203, "Flights")

            def one(n, r):
                j = _b_flights_answer(r, t0)
                ac, km = j.get("ac") or [], int(j.get("km") or 100)
                if not ac:
                    raise Refused(f"{n}: no aircraft within {km} km now ({j.get('src')})")
                dist = [float(x.get("dist_km") or 0) for x in ac]
                if dist != sorted(dist):
                    raise Refused(f"{n}: the answer not nearest first ({dist[:8]})")
                time.sleep(2.0)
                p = oa.shot(o, r, "flights list and plot")
                words = _b_tsv(p, oa.WINDOW_BOX)
                head = _b_list_head(words)
                if not head:
                    raise Refused(f"{n}: the list's heads not read")
                lx, hy = head
                rows = []
                for k, a in enumerate(ac[:6]):
                    # read three ways, stretched and at scales 4 and 2: the chosen row (dark on the amber bar) read
                    # 5.3 as 3.3 stretched alone; 'A35K .. 70 km N' read 'AS5K .. 76 km WN' but at scale 2 (12-04)
                    box = (lx - 8, hy - 4 + 22 * (k + 1), 790, hy + 20 + 22 * (k + 1))
                    txt = "\n".join(oa.ocr(p, box=box, psm=7, **kw)
                                     for kw in (dict(stretch=True), dict(scale=4), dict(scale=2)))
                    got, miss = _b_row_match(txt, a)
                    rows.append(got)
                    if got < 4:
                        raise Refused(f"{n}: row {k + 1} ({_b_ident(a)}) without {miss} "
                                      f"({' '.join(txt.split())[:100]!r})")
                side = lx - 33                      # the plot's side: the list's heads at body + PLOT + 18
                geom = _b_plot_geom(p, 12, 170, lx - 14, min(oa.WINDOW_BOX[3], 176 + side))
                if not geom:
                    raise Refused(f"{n}: the plot's cross lines not found left of the list")
                cx, cy, rad, _ = geom
                # the plot alone, the list's first letters kept out: its first four letters passed for the plot's
                # name (12-05)
                plot_box = (int(cx - rad - 4), max(0, int(cy - rad - 22)), min(int(cx + rad + 48), lx - 14),
                            int(cy + rad + 4))
                pt = oa.ocr(p, box=plot_box, psm=11, stretch=True)
                # the N over the circle, alone: one letter in the whole plot's read went missing (12-05)
                pt += "\n" + oa.ocr(p, box=(int(cx - 12), max(0, int(cy - rad - 22)), int(cx + 12), int(cy - rad - 1)),
                                    psm=10, scale=4)
                # each ring's km read alone where dialog_flights.c draws it (c.x + 3, the ring's top + 1): with one
                # bright dot the stretched whole plot read none of them (12-05)
                for k in (1, 2, 3):
                    rb = (int(cx + 1), int(cy - rad * k / 3 - 1), int(cx + 46), int(cy - rad * k / 3 + 19))
                    pt += "\n" + oa.ocr(p, box=rb, psm=7, scale=4) + "\n" + oa.ocr(p, box=rb, psm=7, scale=3,
                                                                                   stretch=True)
                rings = [km * k // 3 for k in (1, 2, 3)]
                read = [v for v in rings if re.search(_b_rx(v), " ".join(pt.split()))]
                if len(read) < 2 or not re.search(r"(?<![A-Za-z])N(?![A-Za-z])", pt):
                    raise Refused(f"{n}: the rings' {rings} km read {read}, 'N' {'read' if 'N' in pt else 'not read'}")
                dots = _b_plot_judge(n, p, ac, km, 0, geom)
                # each name read in the whole plot or alone beside its dot; a few looked at past what the rule needs
                named, need = [], max(1, len(ac) // 3) if len(ac) <= 15 else len(ac)
                for a in ac[:15] if len(ac) <= 15 else ac[1:9]:
                    if len(named) >= need:
                        break
                    if _b_ident(a) and (oa.ocr_has(pt, _b_ident(a)) or _b_label_named(p, a, km, geom, lx - 14)):
                        named.append(_b_ident(a))
                if len(ac) > 15 and oa.ocr_has(pt, _b_ident(ac[0]) or "-"):
                    named.insert(0, _b_ident(ac[0]))
                if len(ac) <= 15 and len(named) < max(1, len(ac) // 3):
                    raise Refused(f"{n}: {len(ac)} aircraft, {len(named)} named on the plot ({named})")
                if len(ac) > 15 and len([x for x in named if x != _b_ident(ac[0])]) > 1:
                    raise Refused(f"{n}: {len(ac)} aircraft (over 15), others named on the plot: {named}")
                return {"n": len(ac), "km": km, "rows": rows, "geom": (round(cx), round(cy), round(rad)),
                        "dots": dots, "named": len(named), "ac": ac[:2], "head": head}
            got = oa.each(o, one, wait=120)
            res["first"] = {n: {k: v for k, v in x.items() if k != "ac"} for n, x in got.items()}
            s.confirm(str(res["first"]))
        with o.step("MFK 1: the filled row the second, the detail lines the second aircraft's") as s:
            def mfk(n, r):
                ac = got[n]["ac"]
                if len(ac) < 2:
                    return "one aircraft: nothing to move to"
                oa.turn(r, "mfk", 1, _B_FL, rest=1.2)
                p = oa.shot(o, r, "flights mfk 1")
                lx, hy = got[n]["head"]
                bars = oa._bars(p, (lx - 10, hy + 16, 790, hy + 22 * 7 + 4))
                if not bars or not (hy + 22 * 2 - 6 <= bars[0][1] <= hy + 22 * 2 + 8):
                    raise Refused(f"{n}: MFK 1: the filled row at {bars[:1]}, not the second (y {hy + 44})")
                a = ac[1]
                # read four ways: stretched alone read a flight and its registration with a ¥, an i and a K in them
                # (12-05), each scale gets another part right
                dbox = (lx, hy + 22 * 7, 790, min(oa.WINDOW_BOX[3], hy + 22 * 7 + 50))
                det = "\n".join(oa.ocr(p, box=dbox, psm=6, **kw)
                                for kw in (dict(stretch=True), dict(scale=4), dict(scale=3), dict(scale=2)))
                want = [x for x in (_b_ident(a), a.get("reg"), a.get("type")) if x]
                alt = "ground" if a.get("ground") else f"{int(a['alt_m'])} m" if a.get("alt_m") is not None else None
                if alt:
                    want.append(alt)
                if a.get("trk") is not None:
                    want.append(f"track {_b_compass(a['trk'])} {int(a['trk'])}")
                miss = [w for w in want if not oa.ocr_has(det, w.replace(" ", ""))]
                if len(miss) > 1:
                    raise Refused(f"{n}: the detail lines without {miss} ({' '.join(det.split())[:120]!r})")
                return {"detail": [w for w in want if w not in miss]}
            res["mfk"] = oa.each(o, mfk, wait=60)
            s.confirm(str(res["mfk"]))
        return True, f"Flights' list and plot on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_b_flights_polling(o):
    """Flights' asking, watched on each radio as the helper's runs (a ps loop: when each began and ended): one run as
    the app opens; then each 'next' seconds of the answer after the last ended (20, 60 from adsb.lol); the MFK's press
    and Update each start a run at once; the web page's ask within 10 s of a poll served from the same answer (the
    cache's time kept); closed: no run for 1.5 polls; the panel dark (with the bench no viewer): no run past the one
    at the open, and runs again once lit. Adds over inet-flights: the MFK press, the runs themselves (not only the
    file), the dark screen's rule (the remote's 'dark 1')"""
    _net("the Flights services (airplanes.live, adsb.lol)")
    res = {}
    pws = {}
    pat = "[x]6100-flights update"
    try:
        for n, r in o.r.items():
            pws[n] = _b_pw_start(r, f"fl_{n}", pat, 900)
        with o.step("open on both: a run at the open, then one each 'next' s after the last ended") as s:
            t0 = time.time()
            oa.open_both(o, 203, "Flights")

            def polls(n, r):
                first = _b_run_after(r, pws[n], "x6100-flights", t0, 8, "the open")
                if first["t0"] > t0 + 5:
                    raise Refused(f"{n}: the first run {first['t0'] - t0:.0f} s after the open")
                # each answer's 'next' as it is written (its own t): the wait after a run is what that run said,
                # 46 s while adsb.lol's minute runs out (the last answer served), then its 60 (12-04: [46, 61]
                # judged against the first answer's 46 alone)
                ans = _b_flights_answer(r, t0)
                nxt = int(ans.get("next") or 20)
                said = {int(ans.get("t") or 0): nxt}
                end = time.time() + 2.6 * max(nxt, 20) + 6
                while time.time() < end:
                    j = _json(r, _B_FLIGHTS_JSON)
                    if j.get("t") and j.get("next") and int(j["t"]) not in said:
                        said[int(j["t"])] = int(j["next"])
                        # watched till the run after the second answer: its own 'next' from now (12-04: 29 then 60,
                        # the window's 2.6 x 29 s closed before the third run, one gap seen)
                        if len(said) <= 2:
                            end = max(end, time.time() + int(j["next"]) + 12)
                    time.sleep(1.0)
                runs = [x for x in _b_runs(r, pws[n], "x6100-flights") if x["t0"] >= int(t0) - 1]
                gaps, wants = [], []
                for a, b in zip(runs, runs[1:]):
                    w = [v for t, v in said.items() if a["t0"] - 1 <= t <= a["t1"] + 1]
                    gaps.append(b["t0"] - a["t1"])
                    wants.append(w[-1] if w else None)
                if len(gaps) < 2 or any(w is None or abs(g - w) > 3 for g, w in zip(gaps, wants)):
                    raise Refused(f"{n}: runs' gaps (end to start) {gaps}, their answers' next {wants} "
                                  f"(answers {sorted(said.items())})")
                # the spacing now: the last answer's next; the waits below take the longest one said
                return {"next": wants, "gaps": gaps, "now": wants[-1], "most": max(wants)}
            res["polls"] = oa.each(o, polls, wait=240)
            s.confirm(str(res["polls"]))
        with o.step("the MFK's press and Update: a run at once each; the web's ask within 10 s: the same answer") as s:
            def asks(n, r):
                nxt = res["polls"][n]["now"]
                out = {}
                for what in ("MFK", "Update"):
                    for _ in range(3):              # a press well away from the next poll, nothing running
                        _b_idle(r, pws[n], "x6100-flights")
                        last = _b_runs(r, pws[n], "x6100-flights")[-1]
                        if last["t1"] + nxt - time.time() > 7:
                            break
                        time.sleep(max(1, last["t1"] + nxt + 4 - time.time()))
                    t1 = time.time()
                    if what == "MFK":
                        oa.press(r, "MFK", _B_FL, rest=0.2)
                    else:
                        oa.press_label(r, r"^Update$", _B_FL, rest=0.2)
                    run = _b_run_after(r, pws[n], "x6100-flights", t1, 5, f"the {what} press")
                    out[what] = round(run["t0"] - t1, 1)
                # the web page's ask right after a run: the cache's time kept (one answer for 10 s)
                time.sleep(1.5)
                c0 = _json(r, _B_FLIGHTS_CACHE).get("t")
                # the answer's range as the web's choices are (the helper writes it as a float: 100.0, refused)
                _b_wi()._web(r, f"/api/flights?km={int(float(_b_flights_answer(r, 0).get('km') or 100))}", timeout=50)
                c1 = _json(r, _B_FLIGHTS_CACHE).get("t")
                if c0 != c1:
                    raise Refused(f"{n}: the web page's ask fetched again ({c0} -> {c1}) within 10 s of the app's")
                out["web"] = "the same answer"
                return out
            res["asks"] = oa.each(o, asks, wait=200)
            s.confirm(str(res["asks"]))
        with o.step("closed: no run for 1.5 polls") as s:
            oa.close_both(o)
            tc = time.time()
            time.sleep(max(45, 1.5 * max(v["most"] for v in res["polls"].values())) + 2)
            late = {n: [x["t0"] - tc for x in _b_runs(r, pws[n], "x6100-flights") if x["t0"] > tc + 2]
                    for n, r in o.r.items()}
            if any(late.values()):
                raise Refused(f"runs with the app closed (s after): {late}")
            s.confirm("none")
        with o.step("the panel dark, the bench no viewer: no run past the open's; lit again: runs") as s:
            with _b_dark(o, list(o.r.values())):
                td = time.time()
                oa.open_both(o, 203, "Flights")
                wait = 2 * max(v["most"] for v in res["polls"].values()) + 6
                time.sleep(wait)
                dark = {n: len([x for x in _b_runs(r, pws[n], "x6100-flights") if x["t0"] >= int(td) - 1])
                        for n, r in o.r.items()}
                if any(v > 1 for v in dark.values()):
                    raise Refused(f"runs while the panel was dark: {dark} (the open's alone allowed)")
            tl = time.time()

            def lit(n, r):
                _b_run_after(r, pws[n], "x6100-flights", tl, res["polls"][n]["most"] + 6, "lit again")
                return "ran"
            res["dark"] = {"dark": dark, "lit": oa.each(o, lit, wait=90)}
            s.confirm(str(res["dark"]))
        return True, f"Flights' polling on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for n, r in o.r.items():
            if n in pws:
                _b_pw_stop(r, pws[n])
        oa.home_both(o)


# ---- where Flights and Weather are: GPS, the phone, the locator, the country, typed, none ----

def _b_pos(o, pos, acc, rs=None):
    for r in (rs or o.r.values()):
        r.send(f"pos {pos[0]:.6f} {pos[1]:.6f} {acc}")


def _b_args(cmd, app):
    """The position (and for x6100-meteo its CC SRC LANG) of a helper's command line"""
    p = cmd.split()
    try:
        i = next(k for k, x in enumerate(p) if x == "update" or x == "alerts")
    except StopIteration:
        return None
    rest = [x for x in p[i + 1:] if x != "--asked"]
    try:
        out = {"lat": float(rest[0]), "lon": float(rest[1]), "asked": "--asked" in p}
    except (IndexError, ValueError):
        return None
    if app == "meteo" and len(rest) >= 5:
        out.update(cc=rest[2], src=rest[3], lang=rest[4])
    return out


def _b_near(a, pos, tol=0.02):
    return a and abs(a["lat"] - pos[0]) <= tol and abs(a["lon"] - pos[1]) <= tol


def _b_open_app(o, r, action, name, pw, sub):
    """App action opened on r alone (closed first): (its header's text, its first helper run's arguments or None
    within 8 s)"""
    bench.close_apps(r)
    if (r.state.get("win") or "Sentry") == "Sentry" and r.state.get("pg") != "A":
        bench.open_page(r, "A")
    t0 = time.time()
    r.take_control()
    r.send(f"open {action}")
    r.wait(name, lambda: oa.win(r).startswith(name), 12)
    time.sleep(2.5)
    run = None
    try:
        run = _b_run_after(r, pw, sub, t0, 6, f"{name} opened")
    except Refused:
        pass
    head = _b_head(o, r, f"{name.lower()} header")[1]
    body = oa.ocr(oa.shot(o, r, f"{name.lower()} body"), box=oa.WINDOW_BOX, psm=6, stretch=True)
    return head, body, (_b_args(run["cmd"], "meteo" if name == "Weather" else "flights") if run else None)


def _b_cfg_back(r, name, value):
    try:
        bench.cfg_set(r, name, value)
    except Refused:
        pass


def _b_status_seen(o, r, label, words, span=75):
    """The status line at the window's foot read again and again for up to span seconds, till any of words is read
    (a long one scrolls round: Weather's 'No position: plug in a GPS, or set the QTH locator or the country in
    Settings > General' beside its last answer, with the data's credits and the warnings' note, about a minute a
    round; four reads 1.5 s apart saw only its tail, 'eneral', 12-04): whether one was read"""
    end, k = time.time() + span, 0
    while time.time() < end:
        k += 1
        t = oa.ocr(oa.shot(o, r, f"{label} status {k}"), box=(18, 386, 790, 412), psm=7, stretch=True)
        if any(oa.ocr_has(t, w.replace(" ", "")) for w in words):
            return True
        time.sleep(1.0)
    return False


def _b_source_walk(o, rs, pws, out, gps=None):
    """Flights and Weather on each radio of rs through every source of a position, each read in the header and in the
    helper's arguments (pws: each radio's ps loop on both helpers): [gps: the GPS's fix,] the phone (20 m), the phone
    coarser than 1 km (the locator), the phone over 10 minutes old (the locator), the locator cleared: Flights none
    ('No position', no run), Weather the country's place, the country cleared too: Weather none ('No position', no
    run); Weather from Locator (the locator over the phone) and Typed (a locator typed: 'Place'). The settings are
    the test's (kept and put back by the caller)"""
    names = {"Flights": (203, "x6100-flights"), "Weather": (200, "x6100-meteo")}
    grid_c = _b_loc_centre(_B_TEST_GRID)

    def check(n, r, label, want_f, want_w, phone_off=False):
        got = {}
        for app, (action, sub) in names.items():
            head, body, args = _b_open_app(o, r, action, app, pws[n], sub)
            want = want_f if app == "Flights" else want_w
            if want is None:
                continue
            word, pos = want
            if word == "none":
                # in the body, or (Weather keeps its last answer shown) in the scrolling status line
                said = oa.ocr_has(body + head, "No position") or _b_status_seen(
                    o, r, f"{app.lower()} no position", ("No position", "plug in a GPS", "locator or the country"))
                if not said or args:
                    raise Refused(f"{n}: {label}: {app} with no position: 'No position' "
                                  f"{'said' if said else 'not said'}, a run {'made' if args else 'not made'}")
                got[app] = "none"
                continue
            if not _b_head_has(head, word):
                raise Refused(f"{n}: {label}: {app}'s header without {word!r} ({' '.join(head.split())[:100]!r})")
            if pos and not _b_near(args, pos, 0.05):
                raise Refused(f"{n}: {label}: {app} asked for {args} not {pos}")
            if app == "Weather" and args and args.get("src") not in (word.split()[0], "Typed" if word == "Place"
                                                                     else None):
                raise Refused(f"{n}: {label}: Weather's helper told the source {args.get('src')!r}, not {word!r}")
            got[app] = word
        bench.close_apps(r)
        return got

    def one(n, r):
        res = {}
        if gps:
            res["gps"] = check(n, r, "GPS fix", ("GPS", gps), ("GPS", gps))
            return res
        _b_pos(o, _B_TEST_POS, 20, [r])
        res["phone"] = check(n, r, "phone 20 m", ("Phone", _B_TEST_POS), ("Phone", _B_TEST_POS))
        _b_pos(o, _B_TEST_POS, 1500, [r])
        res["coarse"] = check(n, r, "phone 1.5 km", ("Locator " + _B_TEST_GRID, grid_c),
                              ("Locator " + _B_TEST_GRID, grid_c))
        bench.cfg_set(r, "meteo_from", 1)
        _b_pos(o, _B_TEST_POS, 20, [r])
        res["from_locator"] = check(n, r, "Weather from Locator", None, ("Locator " + _B_TEST_GRID, grid_c))
        bench.cfg_set(r, "meteo_place", "JO20ft")     # cfg sets the place alone (the Settings page sets Typed with it)
        bench.cfg_set(r, "meteo_from", 2)
        res["typed"] = check(n, r, "Weather place JO20ft", None, ("Place", _b_loc_centre("JO20ft")))
        r.send("cfg meteo_place ")
        oa.wait_cfg(r, "Weather place cleared", lambda v: not v.strip(), "meteo_place", 6)
        bench.cfg_set(r, "meteo_from", 0)
        return res

    def aged(n, r):
        res = {"aged": check(n, r, "phone 10 min old", ("Locator " + _B_TEST_GRID, grid_c),
                             ("Locator " + _B_TEST_GRID, grid_c))}
        r.send("cfg qth ")
        oa.wait_cfg(r, "the locator cleared", lambda v: not v.strip(), "qth", 6)
        cc, name, lat, lon = _B_TEST_CC
        bench.cfg_set(r, "country", cc)
        res["country"] = check(n, r, "no locator, country " + cc, ("none", None), (f"Country {name}", (lat, lon)))
        r.send("cfg country ")
        oa.wait_cfg(r, "the country cleared", lambda v: not v.strip(), "country", 6)
        res["none"] = check(n, r, "nothing", ("none", None), ("none", None))
        return res

    got = H.in_parallel(o, lambda n, r: one(n, r) if r in rs else {}, wait=400)
    for n, v in got.items():
        out.setdefault(n, {}).update(v)
    if gps:
        return out
    t_fix = time.time()
    _b_pos(o, _B_TEST_POS, 20, rs)          # a fresh fix, then left to age past 10 minutes with the apps closed
    o.st.ev("the phone's position left to age 10 minutes (POS_MAX_AGE_S 600)", "conf")
    time.sleep(max(0, t_fix + 615 - time.time()))
    got = H.in_parallel(o, lambda n, r: aged(n, r) if r in rs else {}, wait=400)
    for n, v in got.items():
        out.setdefault(n, {}).update(v)
    return out


@contextlib.contextmanager
def _b_source_kept(o, rs):
    """The settings of where (qth, country, Weather from and place) kept, the test grid set, the phone's position
    made one the radio ignores after; every app closed before they are put back"""
    with contextlib.ExitStack() as st:
        for r in rs:
            st.enter_context(oa.cfg_kept(r, {"meteo_from": 0, "qth": _B_TEST_GRID}))
            keep = {k: oa.cfg(r, k) for k in ("country", "meteo_place")}
            st.callback(lambda r=r, keep=keep: [_b_cfg_back(r, k, v) for k, v in keep.items()])
        try:
            yield
        finally:
            for r in rs:
                r.send("pos 0 0 100000")
                try:
                    bench.close_apps(r)
                except Refused:
                    pass
                # the answers for the test's places taken away: the next test's Weather read the test grid's (27.7 C,
                # clear) while its own screen showed the radio's place (12-04); the next open asks for its own
                try:
                    bench.ssh(r.host, "rm -f /tmp/x6100-meteo.json /tmp/x6100-meteo-alerts.json /tmp/x6100-flights.json "
                                      "/tmp/x6100-flights-cache.json", timeout=15)
                except (Refused, OSError, subprocess.SubprocessError):
                    pass


def t_b_sources(o):
    """Where Flights and Weather are, on each radio, judged in each app's header and in the position its helper is
    asked for (the runs watched): the phone's position at 20 m: Phone; at 1.5 km (coarser than 1 km): the locator
    (a test grid, 'Locator <grid>'); 10 minutes old: the locator; Weather from Locator: the locator though the phone
    is fresh; Weather place typed (JO20ft): 'Place', the helper told Typed; the locator cleared: Flights 'No position'
    and no run, Weather the test country's place ('Country Japan'); the country cleared too: Weather 'No position'
    and no run. Settings and the phone's position put back. Adds over flights/weather: the coarse and old phone, the
    country, none, Locator and Typed, and the positions asked for. The GPS: flights-weather-whole-gps"""
    res = {}
    pws = {}
    pat = "[x]6100-flights update|[x]6100-meteo update"
    rs = list(o.r.values())
    try:
        for n, r in o.r.items():
            pws[n] = _b_pw_start(r, f"src_{n}", pat, 1500)
        with _b_source_kept(o, rs):
            with o.step("each radio through the sources (the phone's 10 minutes waited)") as s:
                _b_source_walk(o, rs, pws, res)
                s.confirm(str(res))
        return True, f"Flights' and Weather's sources on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for n, r in o.r.items():
            if n in pws:
                _b_pw_stop(r, pws[n])
        oa.home_both(o)


def t_b_sources_gps(o):
    """The X6200 with its Bluetooth GPS on and a fix (the owner's word): Flights and Weather say GPS and ask for the
    fix's position (compared, never said); the owner switches the GPS off; once its fix is over 10 minutes old the
    rest of the walk (flights-weather-whole-source's: the phone, the locator, the country, Locator, Typed, none) on
    the X6200 as well. Settings put back"""
    H.owner_gate("gps", "the Bluetooth GPS (GLO 2) on with a fix for the X6200")
    _hands("the owner switching the GPS off when the banner asks")
    sw = _mod("orch_cov_w_sentry")
    n, r = H.B, o.r[H.B]
    res = {}
    pws = {}
    try:
        pws[n] = _b_pw_start(r, f"gps_{n}", "[x]6100-flights update|[x]6100-meteo update", 2400)
        tpv = ([x for x in sw._gpsd(r, 5).splitlines() if '"class":"TPV"' in x] or [""])[-1]
        la, lo = re.search(r'"lat":(-?[\d.]+)', tpv), re.search(r'"lon":(-?[\d.]+)', tpv)
        if not la or not lo:
            raise Refused(f"{n}: gpsd has no fix")
        fix = (float(la.group(1)), float(lo.group(1)))
        with _b_source_kept(o, [r]):
            with o.step(f"{n}: Flights and Weather: GPS, the fix's position asked for") as s:
                _b_source_walk(o, [r], pws, res, gps=fix)
                s.confirm("GPS in both headers, the fix asked for")
            with o.step(f"{n}: the owner switches the GPS off; 10 minutes on, the rest of the walk") as s:
                _banner(o, "SWITCH THE GLO 2 GPS OFF NOW (THE TEST GOES ON WITHOUT IT)", [r])
                end = time.time() + 300
                while time.time() < end and sw._gps_reports(r):
                    time.sleep(10)
                if sw._gps_reports(r):
                    raise Refused(f"{n}: gpsd still reports a device after 5 min")
                time.sleep(615)
                _b_source_walk(o, [r], pws, res)
                s.confirm(str({k: v for k, v in res.get(n, {}).items() if k != "gps"}))
        return True, f"{n}: Flights' and Weather's sources with the GPS, then without: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if n in pws:
            _b_pw_stop(r, pws[n])
        oa.home_both(o)


# ---- Weather: Now, the asking, what leaves the radio, the notices ----

_B_METEO_JSON = "/tmp/x6100-meteo.json"
_B_METEO_ALERTS = "/tmp/x6100-meteo-alerts.json"
_B_PLACES = "/mnt/meteo/places.json"
_B_NOMINATIM = "/mnt/meteo/nominatim.url"
_B_GATE = "/tmp/x6100-meteo-nominatim"      # x6100-meteo's time of its last request to Nominatim
_B_SEEN = "/mnt/meteo/seen"
_B_W = ("Weather",)
_B_UV = ((3, "low"), (6, "moderate"), (8, "high"), (11, "very high"), (1e9, "extreme"))
_B_LEVEL_RGB = {2: (0xff, 0xd8, 0x00), 3: (0xff, 0x8c, 0x00), 4: (0xe0, 0x00, 0x00)}    # meteo_level_color


def _b_worth(a, now=None):
    """meteo.c meteo_alert_worth: the place's own, an id, from the service yellow and up or worked out orange and up,
    not over"""
    now = now or time.time()
    if not a.get("mine") or not a.get("id"):
        return False
    if int(a.get("level") or 0) < (3 if a.get("kind") == "computed" else 2):
        return False
    end = a.get("end") or 0
    return (end if end > 0 else now + 3 * 86400) > now


def _b_weather_body(words):
    """(x, y) of Weather's body from the word 'Wind' (its first tile at 250, 0 of the body)"""
    w = _b_word_at(words, "Wind")
    return (w["x"] - 250, w["y"] - 2) if w else None


def _b_now_want(j):
    """What Now shows of the answer j in metric units (dialog_meteo.c view_now): [(label, value regex, as said)]"""
    c, d0, sun = j.get("now") or {}, (j.get("days") or [{}])[0], j.get("sun") or {}
    out = []

    def num(label, v, dec, unit=""):
        if v is not None:
            out.append((label, _b_rx(round(float(v), dec), dec), f"{float(v):.{dec}f}{unit}"))
    num("temp", c.get("temp"), 1, " C")
    num("Feels like", c.get("feels"), 0)
    num("Low", d0.get("tmin"), 0)
    num("high", d0.get("tmax"), 0)
    if sun.get("rise"):
        out.append(("Sun", _b_digits_rx(sun["rise"]) + r".{0,6}" + _b_digits_rx(sun.get("set", "")),
                    f"{sun['rise']} to {sun.get('set')}"))
    num("Wind", c.get("wind_kmh"), 0, " km/h")
    num("Gusts", c.get("gust_kmh"), 0, " km/h")
    num("Humidity", c.get("hum"), 0, " %")
    num("Pressure", c.get("press"), 0, " hPa")
    num("Rain today", d0.get("prob"), 0, " %")
    num("rain mm", d0.get("rain_mm"), 1, " mm")
    num("Clouds", c.get("cloud"), 0, " %")
    num("Dew point", c.get("dew"), 1, " C")
    num("Visibility", c.get("vis_km"), 0, " km")
    if c.get("uv") is not None:
        uv = float(c["uv"])
        out.append(("UV index", _b_rx(round(uv), 0) + r"\s*,\s*" + next(w for lim, w in _B_UV if uv < lim),
                    f"{round(uv)}, {next(w for lim, w in _B_UV if uv < lim)}"))
    if c.get("wind_dir") is not None and c.get("wind_kmh") is not None:
        out.append(("wind from", r"\b" + _b_compass(float(c["wind_dir"])) + r"\b", _b_compass(float(c["wind_dir"]))))
    return out


def _b_wide_rx(said):
    """A value as Now's text says it ('07:38 to 17:06', '94 %', '14.0 C') as a regex whose digits take every look-alike
    of the pixel font (oa.ALIKE_WIDE and OCR_DIGITS together: its slashed 0 read 4, its 8 read 6; '1013 hPa' as
    '1413 hPa', 'Sun 07:38' as '47:36', 12-04)"""
    look, out = _b_wi().OCR_DIGITS, []
    for ch in said:
        if ch.isdigit():
            out.append("[" + re.escape("".join(sorted(set(oa.ALIKE_WIDE.get(ch, ch)) | set(look.get(ch, ch))))) + "]")
        elif ch in ".,":
            out.append("[.,]")
        elif ch == ":":
            out.append("[:.]")
        elif ch == " ":
            out.append(r"\s*")
        elif ch == "%":
            out.append("[%&]")
        elif ch == "C":
            out.append(r"°?\s*C")
        else:
            out.append(re.escape(ch))
    return r"(?<![\w@])" + "".join(out)


def t_b_weather_now(o):
    """Weather (200) on both in metric units (Weather units put back as found): Now read box by box (the body found
    from its 'Wind' tile): the temperature, the sky's words, Feels like, Low and high, Sun rise to set, the wind's
    direction and speed, gusts, humidity, pressure, today's rain chance and amount, clouds, dew point, visibility, UV
    index and its word, every label there, the units km/h and hPa; under them the place's own highest warning on its
    colour (yellow, orange, red), or that none is in force; the header the answer's time with the zone's
    abbreviation. Adds over inet-weather: every value of Now, the units, the warning strip, the header's time"""
    _net("the Weather services (Open-Meteo, the warning services)")
    res = {}
    try:
        with contextlib.ExitStack() as st:
            for r in o.r.values():
                st.enter_context(oa.cfg_kept(r, {"meteo_units": 0}))
            with o.step("Weather open on both, Now: every value of the answer in its box") as s:
                t0 = time.time()
                oa.open_both(o, 200, "Weather")

                def one(n, r):
                    j = _b_wi()._meteo_wait(r, t0 - 130)
                    if not j.get("now"):
                        raise Refused(f"{n}: the answer has no weather now ({j.get('errors')})")
                    oa.press_label(r, r"^Now$", _B_W)
                    time.sleep(1.5)
                    p = oa.shot(o, r, "weather now")
                    body = _b_weather_body(_b_tsv(p, oa.WINDOW_BOX))
                    if not body:
                        raise Refused(f"{n}: the Wind tile not read")
                    bx, by = body
                    # each box read four ways (stretched; scale 4 as a block and sparse; scale 2): the pixel font's
                    # digits come out differently each time (12-04)
                    lbox = (max(0, bx + 8), by, bx + 246, by + 150)
                    tbox = (bx + 246, max(0, by - 2), min(799, bx + 250 + 3 * 172), by + 134)
                    ways = (dict(psm=6, stretch=True), dict(psm=6, scale=4), dict(psm=11, scale=4), dict(psm=6, scale=2))
                    left = "\n".join(oa.ocr(p, box=lbox, **kw) for kw in ways)
                    tiles = "\n".join(oa.ocr(p, box=tbox, **kw) for kw in ways)
                    flat = " ".join((left + " " + tiles).split())
                    labels = ["Feels like", "Low", "Wind", "Gusts", "Humidity", "Pressure", "Rain today", "Clouds",
                              "Dew point", "Visibility", "UV index"]
                    nolab = [x for x in labels if not oa.ocr_has(flat, x)]
                    want = _b_now_want(j)
                    miss = [said for lab, rx, said in want if not (re.search(rx, flat, re.I) or
                                                                   re.search(_b_wide_rx(said), flat, re.I))]
                    sky = (j["now"].get("text") or "").split()
                    if sky and not oa.ocr_has(left, sky[0]):
                        miss.append(f"sky {' '.join(sky)}")
                    if nolab or len(miss) > max(1, len(want) // 8):
                        raise Refused(f"{n}: Now without the labels {nolab}, the values {miss} ({flat[:200]!r})")
                    if not oa.ocr_has(tiles, "km/h") or not oa.ocr_has(tiles, "hPa"):
                        raise Refused(f"{n}: Now not in km/h and hPa")
                    # the strip: the place's own highest warning on its colour, or none in force
                    mine = [a for a in j.get("alerts") or [] if a.get("mine")]
                    worst = max(mine, key=lambda a: int(a.get("level") or 0), default=None)
                    strip_box = (bx + 4, by + 136, min(799, bx + 770), min(oa.WINDOW_BOX[3] + 4, by + 215))
                    stext = oa.ocr(p, box=strip_box, psm=6, stretch=True)
                    lv = int(worst.get("level") or 0) if worst else 0
                    if worst and lv >= 2:
                        import numpy as np
                        a = _b_rgb(p)[strip_box[1]:strip_box[3], strip_box[0]:strip_box[2]]
                        share = float((np.abs(a - np.array(_B_LEVEL_RGB[lv])).sum(axis=2) < 70).mean())
                        if share < 0.15:
                            raise Refused(f"{n}: the place's {worst.get('color')} warning: its colour on "
                                          f"{share:.0%} of the strip")
                    elif worst:
                        if not oa.ocr_has(stext, " ".join((worst.get("event") or "").split()[:1])):
                            raise Refused(f"{n}: the place's warning {worst.get('event')!r} not under Now")
                    elif not re.search(r"No warnings in force|None worked out|did not answer", stext, re.I):
                        raise Refused(f"{n}: no warning of the place's, the strip says {' '.join(stext.split())[:100]!r}")
                    head = oa.ocr(p, box=_B_HEAD_BOX, psm=6, stretch=True)
                    tz, upd = j.get("tz_abbr") or "", (j.get("updated") or "")[:5]
                    # the time's digits with the wide look-alikes too: '00:17' read '46:17' (12-04)
                    if (tz and not _b_head_has(head, tz)) or (upd and not re.search(_b_digits_rx(upd), head)
                                                              and not re.search(_b_wide_rx(upd), head)):
                        raise Refused(f"{n}: the header without the time {upd!r} and zone {tz!r} "
                                      f"({' '.join(head.split())[:100]!r})")
                    return {"values": len(want) - len(miss), "of": len(want), "missed": miss, "warning": lv,
                            "zone": tz}
                res = oa.each(o, one, wait=150)
                s.confirm(str(res))
        return True, f"Weather's Now on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_b_weather_polling(o):
    """Weather's asking, watched as x6100-meteo's runs on each radio (Notices off for it): a run with --asked as the
    app opens; the web page's ask within 2 minutes served from that answer; Update and the MFK's press each a run with
    --asked at once (past the 2 minutes the answer fetched again); 15 minutes after the last run ended, a run of its
    own (no --asked) and a new answer; closed: no run for 16 minutes; the panel dark (with the bench no viewer): no
    run of its own, a run once lit. Adds over inet-weather: the runs themselves and --asked, the MFK press, the 15
    minutes while open, the 16 minutes closed, the dark screen's rule (the remote's dark 1)"""
    _net("the Weather services (Open-Meteo, the warning services)")
    res = {}
    pws = {}
    sub = "x6100-meteo update"
    try:
        with contextlib.ExitStack() as st:
            for r in o.r.values():
                st.enter_context(oa.cfg_kept(r, {"meteo_alerts": 0}))
            for n, r in o.r.items():
                pws[n] = _b_pw_start(r, f"wx_{n}", "[x]6100-meteo update", 3600)
            with o.step("open: a run with --asked; the web within 2 min: the same answer; Update past 2 min: fetched; "
                        "the MFK's press: a run with --asked") as s:
                t0 = time.time()
                oa.open_both(o, 200, "Weather")

                def asks(n, r):
                    run = _b_run_after(r, pws[n], sub, t0, 8, "the open")
                    if "--asked" not in run["cmd"]:
                        raise Refused(f"{n}: the open's run without --asked")
                    j = _b_wi()._meteo_wait(r, t0 - 130)
                    f0 = j.get("fetched") or 0
                    if time.time() - f0 < 110:
                        _b_wi()._web(r, "/api/meteo", timeout=170)
                        if (_json(r, _B_METEO_JSON).get("fetched") or 0) != f0:
                            raise Refused(f"{n}: the web page's ask fetched again within 2 min of the app's")
                    time.sleep(max(0, f0 + 125 - time.time()))
                    _b_idle(r, pws[n], sub)
                    t1 = time.time()
                    oa.press_label(r, r"^Update$", _B_W, rest=0.2)
                    run = _b_run_after(r, pws[n], sub, t1, 5, "Update")
                    if "--asked" not in run["cmd"]:
                        raise Refused(f"{n}: Update's run without --asked")
                    j = _b_wi()._meteo_wait(r, t1 - 1, 90)
                    _b_idle(r, pws[n], sub, 90)
                    t2 = time.time()
                    oa.press(r, "MFK", _B_W, rest=0.2)
                    run = _b_run_after(r, pws[n], sub, t2, 5, "the MFK's press")
                    if "--asked" not in run["cmd"]:
                        raise Refused(f"{n}: the MFK press's run without --asked")
                    _b_idle(r, pws[n], sub, 90)
                    return {"update_fetched": j.get("fetched"), "mfk_s": round(run["t0"] - t2, 1)}
                res["asks"] = oa.each(o, asks, wait=330)
                s.confirm(str(res["asks"]))
            with o.step("15 min after the last run ended: a run of its own (no --asked), a new answer") as s:
                def own(n, r):
                    last = _b_runs(r, pws[n], sub)[-1]
                    f0 = _json(r, _B_METEO_JSON).get("fetched") or 0
                    time.sleep(max(0, last["t1"] + 900 + 15 - time.time()))
                    runs = [x for x in _b_runs(r, pws[n], sub) if x["t0"] > last["t1"] + 5]
                    if not runs:
                        raise Refused(f"{n}: no run within 15 min of the last")
                    gap = runs[0]["t0"] - last["t1"]
                    if abs(gap - 900) > 8 or "--asked" in runs[0]["cmd"]:
                        raise Refused(f"{n}: its own run {gap:.0f} s after the last ({runs[0]['cmd'][-80:]!r})")
                    f1 = _b_wi()._meteo_wait(r, f0 + 1, 60).get("fetched")
                    return {"gap_s": gap, "fetched": f1}
                res["own"] = oa.each(o, own, wait=1000)
                s.confirm(str(res["own"]))
            with o.step("closed: no run for 16 minutes") as s:
                oa.close_both(o)
                tc = time.time()
                time.sleep(960)
                late = {n: [x["t0"] - tc for x in _b_runs(r, pws[n], sub) if x["t0"] > tc + 2] for n, r in o.r.items()}
                if any(late.values()):
                    raise Refused(f"runs with the app closed (s after): {late}")
                s.confirm("none")
            with o.step("the panel dark, the bench no viewer: no run of its own; lit: a run") as s:
                _b_dark_due = {}
                oa.open_both(o, 200, "Weather")
                time.sleep(20)
                with _b_dark(o, list(o.r.values())):
                    # the open's answer is a few seconds old: its next run due in 15 min. Made due at once: Update
                    # then 125 s, the next own run 15 min on; dark from now, none may come while dark
                    for n, r in o.r.items():
                        _b_idle(r, pws[n], sub, 60)
                        _b_dark_due[n] = _b_runs(r, pws[n], sub)[-1]["t1"] + 900
                    end = max(_b_dark_due.values()) + 20
                    time.sleep(max(0, end - time.time()))
                    dark = {n: [x["t0"] for x in _b_runs(r, pws[n], sub) if x["t0"] > _b_dark_due[n] - 10]
                            for n, r in o.r.items()}
                    if any(dark.values()):
                        raise Refused(f"runs of its own while the panel was dark: {dark}")
                tl = time.time()
                res["dark"] = oa.each(o, lambda n, r: _b_run_after(r, pws[n], sub, tl, 8, "lit again")["t0"] - tl,
                                      wait=30)
                s.confirm(str(res["dark"]))
        return True, f"Weather's asking on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for n, r in o.r.items():
            if n in pws:
                _b_pw_stop(r, pws[n])
        oa.home_both(o)


# x6100-meteo run on the radio with a recording urlopen: every request it would make kept (none made), in folders of
# the test's own (X6100_METEO_DIR / X6100_METEO_TMP): its argv cases, then a JSON of what each asked
_B_METEO_REC = r'''
import importlib.machinery, importlib.util, io, json, os, sys, time, urllib.error
D, T, LAT, LON, CC, LANG = sys.argv[1:7]
os.makedirs(D, exist_ok=True); os.makedirs(T, exist_ok=True)
os.environ["X6100_METEO_DIR"], os.environ["X6100_METEO_TMP"] = D, T
spec = importlib.util.spec_from_loader("xm", importlib.machinery.SourceFileLoader("xm", "/usr/sbin/x6100-meteo"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
calls = []
class R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): self.close()
def fake(req, timeout=None, context=None):
    calls.append({"t": time.time(), "url": req.full_url, "h": {k.lower(): v for k, v in req.header_items()}})
    if "/reverse?" in req.full_url:
        return R(json.dumps({"address": {"city": "Benchtown", "state": "Benchstate", "country": "Benchland",
                                         "country_code": "xx"}}).encode())
    raise urllib.error.HTTPError(req.full_url, 503, "bench", {}, None)
m.urlopen = fake
out = {}
def run(name, *argv):
    calls.clear()
    so, sys.stdout = sys.stdout, io.StringIO()
    try:
        m.main(["x6100-meteo"] + list(argv))
        said = sys.stdout.getvalue().strip()
    finally:
        sys.stdout = so
    out[name] = {"argv": list(argv), "said": said, "calls": list(calls)}
lat, lon = float(LAT), float(LON)
P = lambda dl: ("%.6f" % (lat + dl), "%.6f" % (lon + dl))
o1 = os.path.join(T, "out.json")
run("asked", "update", "--asked", *P(0), CC, "Locator", LANG, o1)
run("cached", "update", "--asked", *P(0), CC, "Locator", LANG, o1)
run("timer", "update", *P(0.5), CC, "Locator", LANG, o1)
with open(m.GATE, "w") as f:
    f.write("%.3f\n" % time.time())
out["gate_written"] = time.time()
run("gate", "update", "--asked", *P(1.0), CC, "Locator", LANG, o1)
run("alerts", "alerts", *P(0), CC, "Locator", LANG, os.path.join(T, "alerts.json"))
with open(m.NOMINATIM_CONF, "w") as f:
    f.write("off\n")
run("off", "update", "--asked", *P(1.5), CC, "Locator", LANG, o1)
with open(m.NOMINATIM_CONF, "w") as f:
    f.write("http://127.0.0.1:9\n")
run("other", "update", "--asked", *P(2.0), CC, "Locator", LANG, o1)
os.remove(m.NOMINATIM_CONF)
with open(m.PLACES, "w") as f:
    json.dump({"k%d" % i: {"city": "x", "cc": "XX"} for i in range(100)}, f)
run("full", "update", "--asked", *P(2.5), CC, "Locator", LANG, o1)
keys = list(json.load(open(m.PLACES)))
out["places"] = {"n": len(keys), "first": keys[0], "last": keys[-1]}
print(json.dumps(out))
'''

# A Nominatim of the test's own on the radio (127.0.0.1:PORT): every request logged (its query and headers, a line of
# JSON each in LOG), a place "Benchtown" answered
_B_NOM_SRV = r'''
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
PORT, LOG = int(sys.argv[1]), sys.argv[2]
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        with open(LOG, "a") as f:
            f.write(json.dumps({"t": time.time(), "path": self.path, "h": {k.lower(): v for k, v in self.headers.items()}})
                    + "\n")
        body = json.dumps({"address": {"city": "Benchtown", "state": "Benchstate", "country": "Benchland",
                                       "country_code": "xx"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
srv = HTTPServer(("127.0.0.1", PORT), H)
print("ready", flush=True)
srv.serve_forever()
'''


def _b_server_start(r, name, src, args, secs=90):
    """A small Python server of the test's own started on r in the background (its source sent over SSH), waited for
    until it says it listens; Refused with what it said when it does not"""
    oa.ssh(r, oa.ps_kill(f"/tmp/bench_{name}.py") + "; true")
    bench.ssh(r.host, f"cat > /tmp/bench_{name}.py", input=src)
    oa.ssh(r, f"(python3 /tmp/bench_{name}.py {args} </dev/null >/tmp/bench_{name}.out 2>&1 &) ; true")
    end = time.time() + secs
    while True:
        out = oa.ssh(r, f"cat /tmp/bench_{name}.out 2>/dev/null; {oa.ps_alive(f'/tmp/bench_{name}.py')} || "
                        f"echo GONE; true")
        if "ready" in out:
            return name
        if "GONE" in out or time.time() > end:
            raise Refused(f"{r.name}: the test's {name} server did not start ({' '.join(out.split())[-160:]!r})")
        time.sleep(1.5)


def _b_server_stop(r, name):
    try:
        oa.ssh(r, oa.ps_kill(f"/tmp/bench_{name}.py") + f"; rm -f /tmp/bench_{name}.py /tmp/bench_{name}.out; true")
    except (Refused, OSError):
        pass


def _b_log(r, path):
    out = []
    for line in oa.ssh(r, f"cat {path} 2>/dev/null; true").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _b_one_decimal(url, keys):
    """The url's values of keys (lat, lon, latitude, longitude, point): each with one decimal; the bad ones"""
    import urllib.parse as up
    q = up.parse_qs(up.urlsplit(url).query)
    bad = []
    for k in keys:
        for v in q.get(k, []):
            if not all(re.fullmatch(r"-?\d+\.\d", x) for x in v.split(",")):
                bad.append(f"{k}={v}")
    return bad


def _b_meteo_rec_judge(n, d, lang, call):
    """The recorded requests against x6100-meteo's rules: Nominatim only when asked and the square unknown, at most
    once a second, from places.json after, not with 'off', another server's when nominatim.url names one, the last
    100 squares kept; every position to 0.1 degree, the language asked for, the program and its version named,
    never the callsign"""
    def nom(case):
        return [c for c in d[case]["calls"] if "/reverse?" in c["url"]]
    want = {"asked": 1, "cached": 0, "timer": 0, "gate": 1, "alerts": 0, "off": 0, "other": 1, "full": 1}
    bad = [f"{k}: {len(nom(k))} Nominatim requests, not {v}" for k, v in want.items() if len(nom(k)) != v]
    if bad:
        raise Refused(f"{n}: {bad}")
    if not nom("other")[0]["url"].startswith("http://127.0.0.1:9/reverse?"):
        raise Refused(f"{n}: nominatim.url's server not asked ({nom('other')[0]['url'][:60]})")
    gap = nom("gate")[0]["t"] - d["gate_written"]
    if gap < 0.98:
        raise Refused(f"{n}: Nominatim asked {gap:.2f} s after the last request (one a second at most)")
    pl = d["places"]
    if pl["n"] != 100 or pl["first"] == "k0" or pl["last"].startswith("k"):
        raise Refused(f"{n}: places.json after a 101st square: {pl} (the last 100 kept, the oldest gone)")
    al = "en" if lang == "en" else f"{lang},en"
    for case, x in d.items():
        if not isinstance(x, dict) or "calls" not in x:
            continue
        for c in x["calls"]:
            b = _b_one_decimal(c["url"], ("lat", "lon", "latitude", "longitude", "point"))
            ua = c["h"].get("user-agent", "")
            if b:
                raise Refused(f"{n}: {case}: a position not to 0.1 degree: {b}")
            if not re.match(r"GoldCorpHF/\d+\.\d+", ua) or (call and call in (ua + c["url"]).upper()):
                raise Refused(f"{n}: {case}: the program named {ua!r} (its version, never the callsign)")
            if "/reverse?" in c["url"] and f"accept-language={al.replace(',', '%2C')}" not in c["url"]:
                raise Refused(f"{n}: {case}: Nominatim asked without the language {al!r} ({c['url'][-60:]})")
    if not any("forecast_days=2" in c["url"] for c in d["alerts"]["calls"]):
        raise Refused(f"{n}: the notices' check did not ask Open-Meteo")
    return {k: len(v["calls"]) for k, v in d.items() if isinstance(v, dict) and "calls" in v}


def t_b_weather_privacy(o):
    """What Weather sends, on both radios. x6100-meteo run on each radio with a recording urlopen (no request made;
    folders of the test's own): Nominatim asked only for a person's ask (--asked) of a square not known yet, from
    places.json the next time, never by the timer or the notices' check, not with nominatim.url 'off', the server
    nominatim.url names when it names one, at most once a second (its gate), the last 100 squares kept; every
    position to 0.1 degree, the GUI's language asked for, the program named GoldCorpHF/<version>, never the callsign.
    Then the app itself with a Nominatim of the test's own on the radio (nominatim.url pointing at it, places.json
    kept aside): open asks it once (the position to 0.1 degree, the language, the program), the header names its
    place; Update 2 minutes on asks it no more (the square kept); nominatim.url 'off', no place kept: the header the
    locator. Files put back. Adds over inet-weather: Nominatim's rules one by one, the language, another server, the
    gate, the 100 kept. The program says GoldCorpHF/<version>, not OpenX6X00/<version> as the feature has it"""
    _net("the Weather services (Open-Meteo), Nominatim replaced by the test's own")
    res = {}
    try:
        with o.step("x6100-meteo with a recording urlopen on both: what it would ask, case by case") as s:
            def rec(n, r):
                lang, call = _b_lang(r), _b_call(r)
                cc = (oa.cfg(r, "country") or "").strip() or "-"
                try:
                    txt = bench.ssh(r.host, f"rm -rf /tmp/bench_meteo_d /tmp/bench_meteo_t; python3 - /tmp/bench_meteo_d "
                                            f"/tmp/bench_meteo_t {_B_TEST_POS[0]} {_B_TEST_POS[1]} {cc} {lang}",
                                    timeout=120, input=_B_METEO_REC)
                finally:
                    oa.ssh(r, "rm -rf /tmp/bench_meteo_d /tmp/bench_meteo_t; true")
                try:
                    d = json.loads(txt.strip().splitlines()[-1])
                except (ValueError, IndexError):
                    raise Refused(f"{n}: the recording run said {txt.strip()[-200:]!r}")
                return _b_meteo_rec_judge(n, d, lang, call)
            res["rec"] = oa.each(o, rec, wait=200)
            s.confirm(str(res["rec"]))
        wi = _b_wi()
        with wi.kept_each(o, _B_PLACES, _B_NOMINATIM, _B_METEO_JSON):
            with o.step("the app with the test's own Nominatim: open asks it once, the header its place; Update 2 min "
                        "on: not again") as s:
                for r in o.r.values():
                    _b_server_start(r, "nom", _B_NOM_SRV, "8782 /tmp/bench_nom.log")
                    oa.ssh(r, f"rm -f /tmp/bench_nom.log {_B_PLACES} {_B_METEO_JSON}; mkdir -p /mnt/meteo; "
                              f"echo http://127.0.0.1:8782 > {_B_NOMINATIM}")
                t0 = time.time()
                oa.open_both(o, 200, "Weather")

                def own(n, r):
                    lang, call = _b_lang(r), _b_call(r)
                    _b_wi()._meteo_wait(r, t0 - 1, 120)
                    log = _b_log(r, "/tmp/bench_nom.log")
                    if len(log) != 1:
                        raise Refused(f"{n}: the test's Nominatim asked {len(log)} times on the open, not once")
                    q, ua = log[0]["path"], log[0]["h"].get("user-agent", "")
                    b = _b_one_decimal("http://x" + q, ("lat", "lon"))
                    al = "en" if lang == "en" else f"{lang},en"
                    if b or f"accept-language={al.replace(',', '%2C')}" not in q:
                        raise Refused(f"{n}: Nominatim asked {q[:100]!r}")
                    if not ua.startswith("GoldCorpHF/") or "unknown" in ua or (call and call in (ua + q).upper()):
                        raise Refused(f"{n}: Nominatim asked by {ua!r}")
                    head = _b_head(o, r, "weather place from the test's nominatim")[1]
                    if not oa.ocr_has(head, "Benchtown"):
                        raise Refused(f"{n}: the header without the test's place ({' '.join(head.split())[:100]!r})")
                    f0 = _json(r, _B_METEO_JSON).get("fetched") or 0
                    time.sleep(max(0, f0 + 125 - time.time()))
                    t1 = time.time()
                    oa.press_label(r, r"^Update$", _B_W)
                    _b_wi()._meteo_wait(r, t1 - 1, 90)
                    if len(_b_log(r, "/tmp/bench_nom.log")) != 1:
                        raise Refused(f"{n}: Nominatim asked again for a square kept in places.json")
                    return {"asked": q.split("?")[0], "ua": ua.split()[0]}
                res["own"] = oa.each(o, own, wait=330)
                s.confirm(str(res["own"]))
            with o.step("nominatim.url 'off', no place kept: Update: the header the locator, nothing asked") as s:
                def off(n, r):
                    oa.ssh(r, f"echo off > {_B_NOMINATIM}; rm -f {_B_PLACES} /tmp/bench_nom.log; true")
                    time.sleep(max(0, (_json(r, _B_METEO_JSON).get("fetched") or 0) + 125 - time.time()))
                    t1 = time.time()
                    oa.press_label(r, r"^Update$", _B_W)
                    j = _b_wi()._meteo_wait(r, t1 - 1, 90)
                    loc = (j.get("pos") or {}).get("loc", "")
                    head = _b_head(o, r, "weather nominatim off")[1]
                    if not loc or not _b_head_has(head, loc[:6]):     # its digits misread (12-04)
                        raise Refused(f"{n}: the header without the locator ({' '.join(head.split())[:100]!r})")
                    if _b_log(r, "/tmp/bench_nom.log"):
                        raise Refused(f"{n}: a Nominatim asked with nominatim.url off")
                    return "the locator"
                res["off"] = oa.each(o, off, wait=240)
                s.confirm(str(res["off"]))
        return True, f"What Weather sends, on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            _b_server_stop(r, "nom")
            try:
                oa.ssh(r, "rm -f /tmp/bench_nom.log; true")
            except (Refused, OSError):
                pass
        oa.home_both(o)


# ---- Weather's notices ----

_B_WARN_GRIDS = ["JN58", "JO62", "JN47", "JN45", "IN80", "JN18", "JO22", "KN09", "JN66", "JO40", "KO02", "JN89",
                 "IO91", "JO65", "EM12", "EM95", "FN31", "DM79", "CN87", "EN52", "EL29", "DN70", "FF55", "GG66"]


def _b_warned_place(o, rs):
    """A locator square with a warning worth a notice in force now (the web Weather page's Place box, asked on the
    first radio; the place then asked on the others too, so each knows the square's country): (grid, its warnings
    worth a notice)"""
    wi = _b_wi()
    first = rs[0]
    for g in _B_WARN_GRIDS:
        st, d = wi._web(first, f"/api/meteo?grid={g}&asked=1", want=None, timeout=170)
        if st != 200 or not isinstance(d, dict):
            continue
        worth = [a for a in d.get("alerts") or [] if _b_worth(a)]
        if worth:
            for r in rs[1:]:
                wi._web(r, f"/api/meteo?grid={g}&asked=1", want=None, timeout=170)
            o.st.ev(f"a warning worth a notice in force at {g}: {[a.get('event') for a in worth][:3]}", "conf")
            return g, worth
    raise Refused(f"no warning worth a notice in force at any of the {len(_B_WARN_GRIDS)} places tried now")


@contextlib.contextmanager
def _b_notices_kept(o, rs):
    """Notices, Weather from and Weather place, /mnt/meteo/seen and places.json kept and put back"""
    with contextlib.ExitStack() as st:
        for r in rs:
            st.enter_context(oa.file_kept(r, _B_SEEN, _B_PLACES))
            st.enter_context(oa.cfg_kept(r, {"meteo_alerts": 0, "meteo_from": 0}))
            keep = oa.cfg(r, "meteo_place")
            st.callback(lambda r=r, keep=keep: _b_cfg_back(r, "meteo_place", keep))
        yield


_B_MSG_BOX = (40, 250, 760, 330)           # the message box (msg_box.c: top middle, 270 down, landscape)


def _b_msg_text(o, r, label):
    p = oa.shot(o, r, label)
    return oa.ocr(p, psm=11) + "\n" + oa.ocr(p, box=_B_MSG_BOX, psm=6, stretch=True)


def _b_notice(r, t0, secs):
    """The first 'Weather warning.' message since t0 within secs, else None"""
    try:
        return oa.wait_msg(r, t0, r"Weather warning", secs)
    except Refused:
        return None


def t_b_weather_notices(o):
    """Weather's notices on both, for a place with a warning in force (a typed place found through the web page):
    Weather open (on the radio's own place) and Notices turned on: no check for 2.5 minutes while it stays open;
    closed: the check (x6100-meteo alerts, no --asked, the typed place, Nominatim's gate untouched) within 10 s; each
    warning worth a notice (service yellow and up, worked out orange and up) shown once in the message box ('Weather
    warning.', up about 10 s, gone after) and kept in /mnt/meteo/seen, the others neither; Notices off and on: the next
    check 2 minutes on shows none again; the check after it 30 minutes later; off: no check; with the panel dark (the
    bench no viewer: the remote's dark 1) a new warning waits and shows once lit. Settings and files put back. Adds over
    inet-weather-notices: a warning made to be in force, none while the app is open, never Nominatim, once each, the
    10 s, every 30 minutes, the dark screen's rule. The notice held during TX: weather-whole-notice-tx"""
    _net("the Weather warnings of a place with one in force (Open-Meteo, the services)")
    res = {}
    pws = {}
    rs = list(o.r.values())
    sub = "x6100-meteo alerts"
    try:
        with _b_notices_kept(o, rs):
            with o.step("a place with a warning in force; each GUI restarted with seen emptied (no warning shown "
                        "before); Weather open; Notices on: no check for 2.5 min") as s:
                grid, worth = _b_warned_place(o, rs)
                res["place"] = {"grid": grid, "worth": len(worth)}
                time.sleep(bench.DB_SETTLE_S)
                for n in o.r:
                    oa.gui_restart(o, n, "Weather notices: none shown before (seen emptied)", between=f": > {_B_SEEN}")
                for n, r in o.r.items():
                    pws[n] = _b_pw_start(r, f"al_{n}", "[x]6100-meteo alerts", 3300)
                oa.open_both(o, 200, "Weather")
                for r in rs:                # the app shows the radio's own place: the typed one set under it
                    bench.cfg_set(r, "meteo_place", grid)
                    bench.cfg_set(r, "meteo_from", 2)
                    bench.cfg_set(r, "meteo_alerts", 1)
                gate0 = {n: _mtime(r, _B_GATE) for n, r in o.r.items()}
                ton = time.time()
                time.sleep(150)
                early = {n: len([x for x in _b_runs(r, pws[n], sub) if x["t0"] >= ton - 1]) for n, r in o.r.items()}
                if any(early.values()):
                    raise Refused(f"checks while Weather was open: {early}")
                s.confirm(f"{grid}: no check while open")
            with o.step("closed: the check within 10 s (typed place, no --asked, no Nominatim); each warning worth it "
                        "shown once, 10 s, kept in seen") as s:
                tc = time.time()
                oa.close_both(o)
                gc = _b_loc_centre(grid)

                def first(n, r):
                    run = _b_run_after(r, pws[n], sub, tc, 15, "the check after the app closed")
                    a = _b_args(run["cmd"], "meteo")
                    if "--asked" in run["cmd"] or not a or a.get("src") != "Typed" or not _b_near(a, gc, 0.05):
                        raise Refused(f"{n}: the check ran as {run['cmd'][-90:]!r}")
                    said = _b_notice(r, tc, 45)
                    if not said:
                        raise Refused(f"{n}: no 'Weather warning' within 45 s of the check")
                    t_said = time.time()
                    up = oa.ocr_has(_b_msg_text(o, r, "weather notice up"), "Weather warning")
                    # one notice each 5 s tick, each up 10 s after the one before (msg_box.c queues them)
                    k, quiet = 1, time.time()
                    while time.time() - quiet < 12:
                        now_k = len([t for at, t in list(r.msgs) if at >= tc and re.search("Weather warning", t, re.I)])
                        if now_k > k:
                            k, quiet = now_k, time.time()
                        time.sleep(0.5)
                    time.sleep(max(0, t_said + 10 * k + 3 - time.time()))
                    gone = not oa.ocr_has(_b_msg_text(o, r, "weather notice gone"), "Weather warning")
                    if not up or not gone:
                        raise Refused(f"{n}: the notice {'up' if up else 'not seen'} 1 s on, {'gone' if gone else 'still up'}"
                                      f" {10 * k + 3} s on ({k} notice(s), 10 s each)")
                    seen = oa.ssh(r, f"cat {_B_SEEN} 2>/dev/null; true")
                    al = _json(r, _B_METEO_ALERTS).get("alerts") or []
                    want = [x["id"] for x in al if _b_worth(x)][:4]         # WAIT_MAX: four a check
                    other = [x["id"] for x in al if x.get("id") and not _b_worth(x)]
                    if not want or k != len(want) or any(i not in seen for i in want) or any(i in seen for i in other):
                        raise Refused(f"{n}: seen holds {len([i for i in want if i in seen])} of {len(want)} worth a "
                                      f"notice and {len([i for i in other if i in seen])} of {len(other)} not")
                    if _mtime(r, _B_GATE) != gate0[n]:
                        raise Refused(f"{n}: Nominatim asked during the notices' check")
                    return {"said": said[:80], "worth": len(want), "others": len(other), "start": run["t0"],
                            "texts": [t for at, t in list(r.msgs) if at >= tc and re.search("Weather warning", t, re.I)]}
                res["first"] = oa.each(o, first, wait=180)
                s.confirm(str({n: {k: v for k, v in x.items() if k != "texts"} for n, x in res["first"].items()}))
            with o.step("Notices off and on: the check 2 min on, no notice again (once each)") as s:
                for r in rs:
                    bench.cfg_set(r, "meteo_alerts", 0)
                time.sleep(7)
                t2 = time.time()
                for r in rs:
                    bench.cfg_set(r, "meteo_alerts", 1)

                def again(n, r):
                    run = _b_run_after(r, pws[n], sub, t2, 140, "the check after Notices on again")
                    _b_idle(r, pws[n], sub, 60)
                    time.sleep(25)
                    twice = [t for at, t in list(r.msgs) if at >= t2 and t in res["first"][n]["texts"]]
                    if twice:
                        raise Refused(f"{n}: shown again: {twice[0][:80]!r}")
                    return run["t0"]
                res["again"] = oa.each(o, again, wait=240)
                s.confirm(str({n: round(v - t2) for n, v in res["again"].items()}))
            with o.step("the next check 30 minutes after that one") as s:
                def thirty(n, r):
                    t_last = res["again"][n]
                    time.sleep(max(0, t_last + 1800 + 15 - time.time()))
                    runs = [x for x in _b_runs(r, pws[n], sub) if x["t0"] > t_last + 5]
                    if not runs or abs(runs[0]["t0"] - t_last - 1800) > 10:
                        raise Refused(f"{n}: the next check {[x['t0'] - t_last for x in runs][:2]} s on, not 1800")
                    return runs[0]["t0"] - t_last
                res["thirty"] = oa.each(o, thirty, wait=1900)
                s.confirm(str(res["thirty"]))
            with o.step("Notices off: no check for 2.5 min") as s:
                for r in rs:
                    bench.cfg_set(r, "meteo_alerts", 0)
                t3 = time.time()
                time.sleep(150)
                late = {n: len([x for x in _b_runs(r, pws[n], sub) if x["t0"] > t3 + 6]) for n, r in o.r.items()}
                if any(late.values()):
                    raise Refused(f"checks with Notices off: {late}")
                s.confirm("none")
            with o.step("the panel dark (the bench no viewer): a new warning waits, shown once lit") as s:
                for n, r in o.r.items():
                    bench.cfg_set(r, "meteo_alerts", 1)
                    time.sleep(bench.DB_SETTLE_S)
                    oa.gui_restart(o, n, "Weather notices: the warning shown before forgotten (seen emptied)",
                                   between=f": > {_B_SEEN}")
                with _b_dark(o, rs):
                    t4 = time.time()
                    for n, r in o.r.items():
                        _b_run_after(r, pws[n], sub, t4 - 30, 160, "the check after the restart")
                        _b_idle(r, pws[n], sub, 60)
                    time.sleep(12)
                    shown = {n: bool(_b_notice(r, t4 - 30, 0.5)) for n, r in o.r.items()}
                    if any(shown.values()):
                        raise Refused(f"a notice while the panel was dark: {shown}")
                tl = time.time()

                def lit(n, r):
                    said = _b_notice(r, tl, 10)
                    if not said:
                        raise Refused(f"{n}: no notice within 10 s of the panel lit")
                    return said[:60]
                res["dark"] = oa.each(o, lit, wait=30)
                s.confirm(str(res["dark"]))
        return True, f"Weather's notices on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for n, r in o.r.items():
            if n in pws:
                _b_pw_stop(r, pws[n])
        oa.home_both(o)


_B_DRY = "/tmp/bench_meteo_dry"     # a check of the test's own, timed: its own folder (lock, caches), the GUI's untouched


def _b_grid_ll(grid):
    """A 4-character locator's centre: (lat, lon)"""
    g = grid.upper()
    return ((ord(g[1]) - 65) * 10 - 90 + int(g[3]) + 0.5, (ord(g[0]) - 65) * 20 - 180 + int(g[2]) * 2 + 1.0)


def t_b_weather_notice_tx(o, s, l):
    """A notice held while the radio transmits: sender s with Notices on for a place with a warning in force (its GUI
    restarted with /mnt/meteo/seen emptied: the warning new to it), the over set up and armed first; the place's check
    timed first (x6100-meteo alerts run by the test into a folder of its own: ~30 s for a MeteoAlarm country on the
    X6100, 12-05, longer than an over may be); the GUI's check seen starting, s keys a 1 kHz tone at 0.1 W into the
    cable for 13 s timed to take in its answer, l listening: the check's answer in during the over, no 'Weather
    warning' while s is on the air, one within 6 s after it unkeys (radio RX again). Settings and files put back"""
    _net("the Weather warnings of a place with one in force")
    S = o.r[s]
    res = {}
    pw = None
    sub = "x6100-meteo alerts"
    try:
        with _b_notices_kept(o, [S]):
            with o.step(f"a place with a warning in force; {s}'s GUI restarted, seen emptied; Notices on") as st:
                grid, worth = _b_warned_place(o, [S])
                lat, lon = _b_grid_ll(grid)
                t = time.time()
                oa.ssh(S, f"rm -rf {_B_DRY}; mkdir -p {_B_DRY}; X6100_METEO_TMP={_B_DRY} /usr/sbin/x6100-meteo alerts "
                          f"{lat:.5f} {lon:.5f} - Typed en {_B_DRY}/alerts.json >/dev/null 2>&1; rm -rf {_B_DRY}; true",
                       timeout=120)
                res["dry_s"] = dry = round(time.time() - t, 1)
                bench.cfg_set(S, "meteo_place", grid)
                bench.cfg_set(S, "meteo_from", 2)
                bench.cfg_set(S, "meteo_alerts", 1)
                time.sleep(bench.DB_SETTLE_S)
                oa.gui_restart(o, s, "Weather notices: a warning new to it", between=f": > {_B_SEEN}")
                t_on = time.time()
                pw = _b_pw_start(S, f"ntx_{s}", "[x]6100-meteo alerts", 400)
                st.confirm(grid)
            got = {}

            def body(watch):
                end = t_on + 200
                while time.time() < end and not _b_runs(S, pw, sub):
                    time.sleep(0.4)
                runs = _b_runs(S, pw, sub)
                if not runs:
                    raise Refused(f"{s}: no check within 200 s of the restart")
                got["start"] = runs[0]["t0"]
                # TCI keys ~3 s after the send: the 13 s over from dry - 7 to dry + 6 s into the check
                time.sleep(max(0.0, runs[0]["t0"] + dry - 10 - time.time()))
                out, t1, t2 = bench.tci_send(S, [[1000, 13]], max_s=15, watch=watch)
                last = S.tx_last if S.tx_last and S.tx_last[0] >= t1 - 2 else None     # this over's, not one before
                got["on"], got["off"] = last if last else (t1, t2)
                if watch.why:
                    raise Refused(watch.why)
            with o.step(f"{s} keys 13 s as its check starts; no notice on the air, one within 6 s after") as st:
                H.over(o, s, l, 14100000, 2, f"weather-whole-notice-tx {s}>{l}", body)
                said = _b_notice(S, got["off"] - 0.5, 8)
                early = [t for a, t in list(S.msgs) if got["on"] <= a <= got["off"] and re.search("Weather warning", t, re.I)]
                answered = _mtime(S, _B_METEO_ALERTS)
                if not (got["on"] - 1 <= answered <= got["off"]):
                    raise Refused(f"{s}: the check's answer came {answered - got['on']:+.0f} s from the key, outside "
                                  f"the over ({got['off'] - got['on']:.0f} s; the check {answered - got['start']:.0f} s, "
                                  f"the timed one {dry} s): nothing to judge, run again")
                if early or not said:
                    raise Refused(f"{s}: {'a notice on the air' if early else 'no notice within 6 s after the over'}")
                res.update(answered_s=round(answered - got["on"], 1), said_after_s="<6", notice=said[:80])
                st.confirm(str(res))
        return True, f"{s}: the notice held while on the air, shown after: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if pw:
            _b_pw_stop(S, pw)
        oa.home_both(o)


# ---- Propagation: the conditions fetched on opening, hourly while open, Refresh after 5 minutes, never closed ----

_B_COND = "/mnt/conditions.txt"


def _b_cond_aged(age):
    """A shell line for between a GUI's stop and start: /mnt/conditions.txt's 'fetched|' made age seconds old (the GUI
    reads it once a run), the rest kept (a file of one SFI when there was none)"""
    return (f"python3 -c \"import time,os;p='{_B_COND}';t=int(time.time())-{int(age)};"
            f"L=open(p).read().splitlines() if os.path.exists(p) else ['sfi|100'];"
            f"L=[x for x in L if not x.startswith('fetched|')];"
            f"open(p,'w').write(chr(10).join(['fetched|%d' % t]+L)+chr(10))\"")


def t_b_prop_fetch(o):
    """Propagation's conditions (N0NBH's hamqsl.com) on both, their time steered through /mnt/conditions.txt (the GUI
    reads it once a run: each GUI restarted, planned, with its 'fetched|' aged): over an hour old with the app closed:
    nothing fetched for 90 s; opened: fetched within 40 s and kept in the file; Refresh at once (under 5 minutes):
    nothing; 2.5 minutes short of an hour at the open: not fetched on opening, then fetched while open once the hour
    is up (its minute's check); Refresh 5 minutes after that: fetched. The file put back. Adds over inet-prop-fetch:
    never while closed, the hourly fetch while open, no Refresh under 5 minutes"""
    _net("the solar data of hamqsl.com (N0NBH) in Propagation")
    wi = _b_wi()
    res = {}
    try:
        with wi._apart("prop-whole-fetch: Propagation's beacon follow retunes each radio on its own clock while the "
                       "test waits on its fetches"), wi.kept_each(o, _B_COND):
            with o.step("each GUI restarted with the conditions 61 min old; closed 90 s: nothing fetched") as s:
                for n in o.r:
                    oa.gui_restart(o, n, "Propagation: its conditions' time read again", between=_b_cond_aged(3660))
                f0 = {n: wi._fetched(r) for n, r in o.r.items()}
                time.sleep(90)
                f1 = {n: wi._fetched(r) for n, r in o.r.items()}
                if f0 != f1:
                    raise Refused(f"fetched with Propagation closed: {f0} -> {f1}")
                s.confirm(str({n: round(time.time() - v) for n, v in f1.items()}))
            with o.step("opened: fetched within 40 s; Refresh at once: nothing for 30 s") as s:
                t0 = time.time()
                oa.open_both(o, 126, "Propagation")

                def opened(n, r):
                    end = time.time() + 40
                    while time.time() < end and wi._fetched(r) < t0 - 2:
                        time.sleep(2)
                    f = wi._fetched(r)
                    if f < t0 - 2:
                        raise Refused(f"{n}: an hour old, not fetched on opening")
                    oa.press_label(r, r"^Refresh$", ("Propagation",))
                    time.sleep(30)
                    if wi._fetched(r) != f:
                        raise Refused(f"{n}: Refresh fetched again {time.time() - f:.0f} s after the last (5 min)")
                    return f
                res["open"] = oa.each(o, opened, wait=100)
                s.confirm(str({n: round(v - t0) for n, v in res["open"].items()}))
            with o.step("closed; each GUI restarted 2.5 min short of an hour: not on opening, then while open") as s:
                oa.close_both(o)
                for n in o.r:
                    oa.gui_restart(o, n, "Propagation: its conditions' time read again", between=_b_cond_aged(3450))
                oa.open_both(o, 126, "Propagation")

                def hourly(n, r):
                    w = wi._fetched(r)
                    time.sleep(20)
                    if wi._fetched(r) != w:
                        raise Refused(f"{n}: fetched on opening though {time.time() - w:.0f} s old")
                    end = w + 3600 + 75
                    while time.time() < end and wi._fetched(r) == w:
                        time.sleep(3)
                    f = wi._fetched(r)
                    if f == w or f - w < 3598:
                        raise Refused(f"{n}: not fetched while open once an hour old ({f - w} s)")
                    return {"after_s": f - w}
                res["hourly"] = oa.each(o, hourly, wait=330)
                s.confirm(str(res["hourly"]))
            with o.step("Refresh 5 min after the last fetch: fetched") as s:
                def refresh(n, r):
                    last = wi._fetched(r)
                    time.sleep(max(0, last + 305 - time.time()))
                    t2 = time.time()
                    oa.press_label(r, r"^Refresh$", ("Propagation",))
                    end = time.time() + 40
                    while time.time() < end and wi._fetched(r) < t2 - 1:
                        time.sleep(2)
                    if wi._fetched(r) < t2 - 1:
                        raise Refused(f"{n}: Refresh 5 min on did not fetch within 40 s")
                    return wi._fetched(r) - last
                res["refresh"] = oa.each(o, refresh, wait=400)
                s.confirm(str(res["refresh"]))
            oa.close_both(o)
        return True, f"Propagation's fetches on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- Internet radio: formats, playlists, HLS, the drop, the MP3-only image, the network's rules, the speaker ----

_B_IR = ("Internet radio",)
_B_IR_PORT = 8781
_B_DAEMON_ENV = "/etc/default/x6100_daemon"     # sourced by S95gui: an export there reaches the GUI and its helpers

# The test station on the radio (127.0.0.1:PORT): silent MP3 frames at their own pace, a 1 kHz tone as WAV and Ogg (and
# the Ogg served as audio/aac), playlists of each kind (two entries: only the first may be asked for), HLS of MP3
# segments, a station that plays 62 s and then 1 s at each try; every request and its end logged (JSON lines)
_B_IR_SRV = r'''
import json, math, os, struct, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
PORT, LOG, DIR = int(sys.argv[1]), sys.argv[2], sys.argv[3]
os.makedirs(DIR, exist_ok=True)
U = "http://127.0.0.1:%d" % PORT
FRAME = b"\xff\xfb\x90\xc4" + bytes(413)          # MPEG-1 layer III, 128 kbps, 44.1 kHz, mono: silence
FRAME_S = 1152 / 44100.0
def wav(secs, rate=44100):
    ten = b"".join(struct.pack("<h", int(16000 * math.sin(2 * math.pi * 1000 * i / rate))) for i in range(441))
    pcm = ten * int(secs * rate / 441)          # 441 samples: ten periods of 1 kHz exactly
    return b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate,
                                                                                    rate * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)) + pcm
WAV = wav(40)
open(os.path.join(DIR, "tone.wav"), "wb").write(WAV)
OGG = b""
if os.access("/usr/bin/ffmpeg", os.X_OK):
    subprocess.run(["/usr/bin/ffmpeg", "-y", "-loglevel", "quiet", "-i", os.path.join(DIR, "tone.wav"), "-c:a",
                    "libvorbis", "-q:a", "3", os.path.join(DIR, "tone.ogg")])
    try:
        OGG = open(os.path.join(DIR, "tone.ogg"), "rb").read()
    except OSError:
        pass
PL = {
    "/list.pls": ("audio/x-scpls", "[playlist]\nNumberOfEntries=2\nFile1=%s/bench.mp3?first\nFile2=%s/bench.mp3?second\n"),
    "/list.m3u": ("audio/x-mpegurl", "#EXTM3U\n#EXTINF:-1,BENCH\n%s/bench.mp3?first\n%s/bench.mp3?second\n"),
    "/list.asx": ("video/x-ms-asf", '<asx version="3.0">\n<entry><ref href="%s/bench.mp3?first"/></entry>\n'
                                    '<entry><ref href="%s/bench.mp3?second"/></entry>\n</asx>\n'),
    "/list.xspf": ("application/xspf+xml", '<?xml version="1.0"?>\n<playlist version="1"><trackList>\n'
                                           '<track><location>%s/bench.mp3?first</location></track>\n'
                                           '<track><location>%s/bench.mp3?second</location></track>\n'
                                           '</trackList></playlist>\n'),
}
HLS = ("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXT-X-MEDIA-SEQUENCE:0\n"
       + "".join("#EXTINF:10.0,\n%s/seg%d.mp3\n" % (U, k) for k in range(4)) + "#EXT-X-ENDLIST\n")
drops = [0]
lock = threading.Lock()
def log(**k):
    with lock, open(LOG, "a") as f:
        f.write(json.dumps(dict(k, t=time.time())) + "\n")
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def head(self, ctype, extra=()):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
    def frames(self, secs):
        t0, k = time.time(), 0
        while secs is None or k * FRAME_S < secs:
            self.wfile.write(FRAME)
            k += 1
            d = t0 + k * FRAME_S - time.time()
            if d > 0:
                time.sleep(d)
    def do_GET(self):
        p = self.path
        log(ev="get", path=p, ua=self.headers.get("User-Agent", ""), icy=self.headers.get("Icy-MetaData", ""))
        try:
            if p.startswith("/bench.mp3"):
                self.head("audio/mpeg", [("icy-name", "BENCH MP3"), ("icy-br", "128")])
                self.frames(None)
            elif p.startswith("/drop.mp3"):
                with lock:
                    k = drops[0]
                    drops[0] += 1
                self.head("audio/mpeg")
                self.frames(62 if k == 0 else 1)
            elif p == "/tone.wav":
                self.head("audio/wav")
                self.wfile.write(WAV)
            elif p in ("/tone.ogg", "/tone.aac"):
                self.head("audio/ogg" if p.endswith("ogg") else "audio/aac")
                self.wfile.write(OGG)
            elif p in PL:
                ctype, text = PL[p]
                self.head(ctype)
                self.wfile.write((text % (U, U)).encode())
            elif p == "/hls.m3u8":
                self.head("application/vnd.apple.mpegurl")
                self.wfile.write(HLS.encode())
            elif p.startswith("/seg"):
                self.head("audio/mpeg")
                self.wfile.write(FRAME * int(10 / FRAME_S))
            else:
                self.send_response(404)
                self.end_headers()
            log(ev="end", path=p)
        except (BrokenPipeError, ConnectionResetError):
            log(ev="closed", path=p)
    def log_message(self, *a):
        pass
srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
print("ready", flush=True)
srv.serve_forever()
'''

# (name, path, codec as the favourites have it, what the helper's state says while it plays, ffmpeg's?)
_B_IR_ST = [("BENCH MP3", "/bench.mp3", "MP3", "MP3", False), ("BENCH WAV", "/tone.wav", "WAV", "WAV", True),
            ("BENCH OGG", "/tone.ogg", "OGG", "Ogg", True), ("BENCH AAC", "/tone.aac", "AAC", "AAC", True),
            ("BENCH PLS", "/list.pls", "", "MP3", False), ("BENCH M3U", "/list.m3u", "", "MP3", False),
            ("BENCH ASX", "/list.asx", "", "MP3", False), ("BENCH XSPF", "/list.xspf", "", "MP3", False),
            ("BENCH HLS", "/hls.m3u8", "HLS", "HLS", True), ("BENCH DROP", "/drop.mp3", "MP3", "MP3", False),
            ("BENCH FAKE MP3", "/tone.aac", "MP3", "AAC", True)]


def _b_ir_favs(r, rows=_B_IR_ST):
    lines = "".join(f"{nm}\thttp://127.0.0.1:{_B_IR_PORT}{p}\t{c}\t\t\t\n" for nm, p, c, _, _ in rows)
    bench.ssh(r.host, f"mkdir -p /mnt/iradio; cat > {_b_wi().FAV}", input=lines)


def _b_ir_server(r):
    _b_server_start(r, "irsrv", _B_IR_SRV, f"{_B_IR_PORT} /tmp/bench_ir.log /tmp/bench_ir_dir")
    oa.ssh(r, ": > /tmp/bench_ir.log; true")


def _b_ir_server_stop(r):
    _b_server_stop(r, "irsrv")
    try:
        oa.ssh(r, "rm -rf /tmp/bench_ir_dir /tmp/bench_ir.log; true")
    except (Refused, OSError):
        pass


def _b_ir_row(r, i, fresh=False):
    """The list's row i chosen. The list goes round (the MFK past its end comes back at its top: move_sel), so no
    turn finds its top (12-04: 'the MFK to the top' by -200 left the favourites on row 0 or anywhere, BENCH WAV
    played BENCH MP3 again): the favourites' window opened again (nothing playing, it opens on row 0), or with fresh
    a list just shown (a search's, on row 0), then i detents down 40 ms apart, ten at a time (detents back to back
    overflow the knob's input buffer: some are lost)"""
    if not fresh:
        r.take_control()
        if not bench.close_apps(r):
            raise Refused(f"{r.name}: Internet radio did not close (its row {i} to be chosen from the top)")
        if (r.state.get("pg") or "A") != "A":
            bench.open_page(r, "A")
        r.send("open 201")
        r.wait("the Internet radio window", lambda: oa.win(r).startswith("Internet radio"), 12)
        bench.settled(r, still=1.0, timeout=5.0)
    left = i
    while left > 0:
        k = min(left, 10)
        oa.turn(r, "mfk", f"{k} 40", _B_IR, rest=k * 0.04 + 0.3)
        left -= k
    time.sleep(0.4)


def _b_ir_play(o, r, i, secs=25):
    """Row i played: (the helper's state when it plays or errs, the players running, the log's requests since)"""
    wi = _b_wi()
    n0 = len(_b_log(r, "/tmp/bench_ir.log"))
    _b_ir_row(r, i)
    oa.press_label(r, r"^Play$", _B_IR, rest=0.5)
    st = wi._ir_wait(r, r"^(playing|error)", secs, f"row {i} played")
    time.sleep(1.5)
    full = oa.ssh(r, f"cat {wi.IR_STATUS} 2>/dev/null; true")
    return full, wi._procs(r, wi.PLAYER), _b_log(r, "/tmp/bench_ir.log")[n0:], st


def _b_ir_stop(r):
    wi = _b_wi()
    try:
        oa.press_label(r, r"^Stop$", _B_IR, rest=2.0)
    except Refused:
        pass
    end = time.time() + 6
    while time.time() < end and wi._procs(r, wi.PLAYER):
        time.sleep(0.5)


def t_b_iradio_formats(o):
    """Internet radio's formats on both radios, with a test station of its own on each radio (127.0.0.1) as the
    favourites: GET /api/iradio's 'every' as the image has ffmpeg; MP3 played by mpg123; WAV, Ogg and AAC by ffmpeg
    (the state 'playing <format>', the header Playing); a .pls, .m3u, .asx and .xspf each play their first stream
    (the second never asked for); HLS by ffmpeg (it fetches the playlist and its pieces with the program's name); a
    station that drops after a minute tried again three times (the server's log), then 'error the station stopped
    sending'; a directory AAC station played (ffmpeg). The GUI restarted with X6100_IRADIO_FFMPEG pointing nowhere
    (an image without ffmpeg, planned, put back): non-MP3 favourites marked 'not playable' and refused before any
    helper runs ('AAC: not on this card image (MP3 only)'), MP3 still played, a station saying MP3 but sending AAC
    refused by the helper with its format named, HLS refused, a search listed MP3 alone (its '-mp3' list). Files put
    back. Adds over inet-iradio and the web check: every format, the playlists, HLS, the retries, the MP3-only image"""
    _net("the Internet radio directory (a search, an AAC station)")
    wi = _b_wi()
    res = {}
    restarted = []
    try:
        with wi.kept_each(o, wi.FAV, wi.CC_FILE, wi.IR_STATUS), contextlib.ExitStack() as st:
            for r in o.r.values():
                st.enter_context(oa.file_kept(r, _B_DAEMON_ENV))
            with o.step("the test station on both; GET /api/iradio's 'every' as the image has ffmpeg") as s:
                def setup(n, r):
                    _b_ir_server(r)
                    _b_ir_favs(r)
                    has = oa.ssh(r, "[ -x /usr/bin/ffmpeg ] && echo yes || echo no").strip() == "yes"
                    every = wi._web(r, "/api/iradio")[1].get("every")
                    if bool(every) != has:
                        raise Refused(f"{n}: /api/iradio every={every}, the image's ffmpeg {'there' if has else 'not'}")
                    return has
                res["ffmpeg"] = oa.each(o, setup, wait=90)
                s.confirm(str(res["ffmpeg"]))
            with o.step("each test station played: its decoder, its state; the playlists' first stream; HLS") as s:
                oa.open_both(o, 201, "Internet radio")

                def formats(n, r):
                    out = {}
                    for i, (nm, path, codec, fmt, ff) in enumerate(_B_IR_ST):
                        if nm in ("BENCH DROP", "BENCH FAKE MP3"):
                            continue
                        if ff and not res["ffmpeg"][n]:
                            continue
                        t_play = time.time()
                        full, procs, log, st0 = _b_ir_play(o, r, i)
                        lines = full.splitlines() + ["", ""]
                        dec = "ffmpeg" if any("ffmpeg" in x for x in procs) else "mpg123" if any(
                            "mpg123" in x for x in procs) else None
                        if lines[0] != "playing" or not lines[1].startswith(fmt) or dec != ("ffmpeg" if ff else "mpg123"):
                            # what the radio said: why its window ended the play (12-07: the X6200's HLS helper gone
                            # 1.5 s after 'playing HLS', its state file left saying so, nothing kept to say why)
                            # and its window's own word: why the GUI ended the play (the speaker took no audio,
                            # could not be played, the station stopped sending)
                            try:
                                win = " ".join(_b_text(o, r, f"iradio {nm} ended", box=oa.WINDOW_BOX)[1].split())[-160:]
                            except (Refused, OSError) as e:
                                win = f"(not read: {e})"
                            raise Refused(f"{n}: {nm}: the state {lines[:2]}, the decoder {dec} ({procs}); it said "
                                          f"{oa.msgs_since(r, t_play)[-4:]}; its window: {win!r}")
                        gets = [x["path"] for x in log if x.get("ev") == "get"]
                        if path.startswith("/list") and (gets[:2] != [path, "/bench.mp3?first"] or
                                                         "/bench.mp3?second" in gets):
                            raise Refused(f"{n}: {nm}: asked for {gets[:4]}, not the playlist then its first stream")
                        if nm == "BENCH HLS" and not any(g.startswith("/seg") for g in gets):
                            raise Refused(f"{n}: HLS: its pieces not fetched ({gets[:4]})")
                        if nm == "BENCH AAC":
                            head = _b_head(o, r, "iradio playing aac")[1]
                            if not oa.ocr_has(head, "Playing"):
                                raise Refused(f"{n}: AAC playing, the header {' '.join(head.split())[:80]!r}")
                        uas = {x.get("ua", "") for x in log if x.get("ev") == "get"}
                        if not uas or not all(u.startswith("GoldCorpHF/") for u in uas):
                            raise Refused(f"{n}: {nm}: asked by {uas}")
                        out[nm] = f"{lines[1]} by {dec}"
                        _b_ir_stop(r)
                    return out
                res["formats"] = oa.each(o, formats, wait=420)
                s.confirm(str(res["formats"]))
            with o.step("a station that drops after a minute: tried again three times, then its error") as s:
                def drop(n, r):
                    i = [x[0] for x in _B_IR_ST].index("BENCH DROP")
                    n0 = len(_b_log(r, "/tmp/bench_ir.log"))
                    _b_ir_row(r, i)
                    oa.press_label(r, r"^Play$", _B_IR, rest=0.5)
                    st_ = wi._ir_wait(r, r"^error", 110, "the drop's end")
                    gets = [x for x in _b_log(r, "/tmp/bench_ir.log")[n0:] if x.get("ev") == "get"
                            and x["path"].startswith("/drop")]
                    if len(gets) != 4 or "stopped sending" not in st_:
                        raise Refused(f"{n}: the drop asked {len(gets)} times (1 + 3 wanted), the state {st_!r}")
                    head = _b_head(o, r, "iradio drop error")[1]
                    if not oa.ocr_has(head, "Error"):
                        raise Refused(f"{n}: the header without Error ({' '.join(head.split())[:80]!r})")
                    return {"tries": len(gets), "gaps": [round(b["t"] - a["t"]) for a, b in zip(gets, gets[1:])]}
                res["drop"] = oa.each(o, drop, wait=150)
                s.confirm(str(res["drop"]))
            with o.step("a directory AAC station (a search) played by ffmpeg") as s:
                def aac(n, r):
                    if not res["ffmpeg"][n]:
                        return "no ffmpeg: not this image's"
                    for word in ("jazz", "news", "rock"):
                        oa.press_label(r, r"^Search$", _B_IR)
                        time.sleep(1.0)
                        r.send(f"type {word}")
                        wi._wait_text(o, r, f"iradio search {word}", lambda t, w=word: oa.ocr_has(t, f"Search: {w}")
                                      and not oa.ocr_has(t, "Loading"), 30)
                        rows = wi._cache_rows(r, f"search-{word}")[2]
                        i = next((k for k, x in enumerate(rows) if x[2].upper() == "AAC"), None)
                        if i is not None:
                            break
                    else:
                        raise Refused(f"{n}: no AAC station found by three searches")
                    _b_ir_row(r, i, fresh=True)
                    oa.press_label(r, r"^Play$", _B_IR, rest=0.5)
                    st_ = wi._ir_wait(r, r"^playing", 30, f"{rows[i][0]} played")
                    procs = wi._procs(r, wi.PLAYER)
                    _b_ir_stop(r)
                    if not any("ffmpeg" in x for x in procs):
                        raise Refused(f"{n}: {rows[i][0]} (AAC) playing without ffmpeg ({procs})")
                    return {"station": rows[i][0], "state": st_}
                res["aac"] = oa.each(o, aac, wait=200)
                s.confirm(str(res["aac"]))
            with o.step("each GUI restarted as on an image without ffmpeg: not playable, refused, MP3 played, the "
                        "helper's refusals, a search MP3 alone") as s:
                oa.close_both(o)
                for n in o.r:
                    restarted.append(n)
                    oa.gui_restart(o, n, "Internet radio as on an image without ffmpeg (X6100_IRADIO_FFMPEG)",
                                   between=f"echo 'export X6100_IRADIO_FFMPEG=/tmp/bench-no-ffmpeg' > {_B_DAEMON_ENV}")
                oa.open_both(o, 201, "Internet radio")

                def mp3only(n, r):
                    names = [x[0] for x in _B_IR_ST]
                    txt = _b_text(o, r, "iradio mp3 only", box=oa.WINDOW_BOX)[1]
                    if not oa.ocr_has(txt, "not playable"):
                        raise Refused(f"{n}: no favourite marked 'not playable'")
                    t0 = time.time()
                    _b_ir_row(r, names.index("BENCH AAC"))
                    oa.ssh(r, f"rm -f {wi.IR_STATUS}")
                    oa.press_label(r, r"^Play$", _B_IR, rest=1.5)
                    said = oa.wait_msg(r, t0, r"AAC: not on this card image \(MP3 only\)", 5)
                    if oa.ssh(r, f"[ -e {wi.IR_STATUS} ] && echo yes; true").strip() or wi._procs(r, wi.PLAYER):
                        raise Refused(f"{n}: the AAC favourite refused ({said!r}) yet a helper ran")
                    full, procs, _, _ = _b_ir_play(o, r, names.index("BENCH MP3"))
                    if not full.startswith("playing") or not any("mpg123" in x for x in procs):
                        raise Refused(f"{n}: MP3 on an MP3-only image: {full.splitlines()[:2]} {procs}")
                    _b_ir_stop(r)
                    out = {"refused": said[:60]}
                    full, procs, _, st_ = _b_ir_play(o, r, names.index("BENCH FAKE MP3"))
                    why = "AAC stream: not playable on this card image"
                    if why not in st_:
                        raise Refused(f"{n}: a station saying MP3, sending AAC: the helper's state {st_!r}")
                    out["fake mp3"] = st_[6:60]
                    _b_ir_stop(r)
                    # HLS (its codec in the favourites): refused by the GUI before any helper, said
                    t1 = time.time()
                    _b_ir_row(r, names.index("BENCH HLS"))
                    oa.ssh(r, f"rm -f {wi.IR_STATUS}")
                    oa.press_label(r, r"^Play$", _B_IR, rest=1.5)
                    out["hls"] = oa.wait_msg(r, t1, r"HLS: not on this card image", 5)[:60]
                    if oa.ssh(r, f"[ -e {wi.IR_STATUS} ] && echo yes; true").strip():
                        raise Refused(f"{n}: HLS refused, yet a helper ran")
                    oa.press_label(r, r"^Search$", _B_IR)
                    time.sleep(1.0)
                    r.send("type jazz")
                    wi._wait_text(o, r, "iradio search mp3 only", lambda t: oa.ocr_has(t, "Search: jazz")
                                  and not oa.ocr_has(t, "Loading"), 30)
                    f, mt, rows = wi._cache_rows(r, "search-jazz")
                    if not f or not f.endswith("-mp3.tsv") or not rows or any(x[2].upper() != "MP3" for x in rows):
                        raise Refused(f"{n}: the MP3-only search's list {f}: codecs {sorted({x[2] for x in rows})}")
                    out["search"] = f"{len(rows)} MP3 stations in {f}"
                    return out
                res["mp3only"] = oa.each(o, mp3only, wait=300)
                s.confirm(str(res["mp3only"]))
        return True, f"Internet radio's formats on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            oa.close_both(o)
        except Refused:
            pass
        for n in restarted:
            try:
                oa.gui_restart(o, n, "Internet radio: the image's own ffmpeg again (its env file already put back)")
            except (Refused, OSError) as e:
                o.st.ev(f"{n}: not restarted without the test's ffmpeg override: {e}", "bad")
        for r in o.r.values():
            _b_ir_server_stop(r)
        oa.home_both(o)


# x6100-iradio run on the radio with its network replaced (nothing goes out): the servers' order over twelve asks, a
# station's click, a request tried on three servers
_B_IR_REC = r'''
import importlib.machinery, importlib.util, json, os, sys, urllib.request
C = sys.argv[1]
os.makedirs(C, exist_ok=True)
os.environ["X6100_IRADIO_CACHE"] = C
open(os.path.join(C, "servers"), "w").write("de1.api.radio-browser.info\nnl1.api.radio-browser.info\n"
                                            "at1.api.radio-browser.info\nfi1.api.radio-browser.info\n")
spec = importlib.util.spec_from_loader("xi", importlib.machinery.SourceFileLoader("xi", "/usr/sbin/x6100-iradio"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
calls = []
def fake(req, timeout=None):
    calls.append({"url": req.full_url, "ua": req.get_header("User-agent", "")})
    raise OSError("bench: no network")
urllib.request.urlopen = fake
firsts = [m.servers()[0] for _ in range(12)]
calls.clear()
m.count_click("01234567-89ab-cdef-0123-456789abcdef")
click = list(calls)
calls.clear()
try:
    m.api("/json/stations/topclick", {"limit": "1"})
    err = ""
except m.Fail as e:
    err = str(e)
print(json.dumps({"firsts": firsts, "click": click, "tries": list(calls), "err": err}))
'''


def t_b_iradio_network(o):
    """Internet radio's use of the network on both: a list kept an hour (the country's list 58 minutes old not asked
    again, 62 minutes old asked again), the countries a day (23 h kept, 25 h asked again), each when it is shown;
    the test station (127.0.0.1) asked for nothing until Play, asked by GoldCorpHF/<the GUI's version>, its connection
    closed at Stop; a directory station played with its uuid given to the helper (its click counted); the helper with
    its network replaced (nothing sent): the servers in a random order (twelve asks, more than one first), a click as
    /json/url/<uuid> on one of them, a request tried on three servers; closed: no helper, no player, the cache and the
    test station untouched for 2 minutes. The cache, favourites and country put back. Adds over inet-iradio: the
    hour and the day by the files' ages, the program's name, the stream only while playing, the click, the random
    servers. The program says GoldCorpHF/<version>, not OpenX6X00/<version> as the feature has it"""
    _net("the Internet radio directory (radio-browser.info)")
    wi = _b_wi()
    res = {}

    def age(r, path, secs):
        oa.ssh(r, f"python3 -c \"import os,time;t=time.time()-{int(secs)};os.utime('{path}',(t,t))\"")
    try:
        with wi.kept_each(o, wi.FAV, wi.CC_FILE, wi.IR_STATUS), wi.dir_kept(o, wi.IR_CACHE):
            with o.step("the country's list: 58 min old kept, 62 min old asked again, as the app opens") as s:
                for r in o.r.values():
                    # 'Name<TAB>CC' as the GUI writes it: a bare 'DE' is no country to it (iradio_load_country)
                    oa.ssh(r, f"mkdir -p /mnt/iradio; : > {wi.FAV}; printf 'Germany\\tDE\\n' > {wi.CC_FILE}")
                oa.open_both(o, 201, "Internet radio")

                def lists(n, r):
                    key = "country-DE"
                    end = time.time() + 30
                    f = None
                    while time.time() < end and not f:
                        f = wi._cache_rows(r, key)[0]
                        time.sleep(1)
                    if not f:
                        raise Refused(f"{n}: the country's list not in the cache after the open")
                    path = f"{wi.IR_CACHE}/{f}"
                    out = {}
                    for secs, again in ((3480, False), (3720, True)):
                        bench.close_apps(r)
                        age(r, path, secs)
                        m0 = _mtime(r, path)
                        r.take_control()
                        r.send("open 201")
                        r.wait("Internet radio", lambda: oa.win(r).startswith("Internet radio"), 10)
                        time.sleep(8)
                        m1 = _mtime(r, path)
                        if (m1 != m0) != again:
                            raise Refused(f"{n}: the list {secs // 60} min old {'asked again' if m1 != m0 else 'kept'}")
                        out[f"{secs // 60} min"] = "asked again" if again else "kept"
                    return out
                res["list"] = oa.each(o, lists, wait=120)
                s.confirm(str(res["list"]))
            with o.step("the countries: Country shows them; the helper keeps them 23 h, asks again at 25 h") as s:
                # The day is the helper's rule (x6100-iradio countries, DAY_S): the GUI asks it once a run and keeps
                # the list in memory, so a Country press after aging the file never reached the rule (11-29: '25 h
                # old kept' on both). The helper run as the GUI runs it, on the file aged
                def countries(n, r):
                    path = f"{wi.IR_CACHE}/countries.tsv"
                    out = {}
                    oa.press_label(r, r"^Country$", _B_IR)
                    wi._wait_text(o, r, "iradio countries", lambda t: oa.ocr_has(t, "Countries"), 30)
                    end = time.time() + 30
                    while time.time() < end and not oa.ssh(r, f"[ -e {path} ] && echo y; true").strip():
                        time.sleep(1)
                    for secs, again in ((23 * 3600, False), (25 * 3600, True)):
                        age(r, path, secs)
                        m0 = _mtime(r, path)
                        got = oa.ssh(r, "x6100-iradio countries 2>&1 | wc -l", 60).strip()
                        m1 = _mtime(r, path)
                        if (m1 != m0) != again:
                            raise Refused(f"{n}: the countries {secs // 3600} h old "
                                          f"{'asked again' if m1 != m0 else 'kept'} ({got} lines)")
                        out[f"{secs // 3600} h"] = ("asked again" if again else "kept") + f", {got} countries"
                    return out
                res["countries"] = oa.each(o, countries, wait=150)
                s.confirm(str(res["countries"]))
            with o.step("the test station: nothing asked until Play, the program's name, closed at Stop") as s:
                oa.close_both(o)

                def station(n, r):
                    _b_ir_server(r)
                    _b_ir_favs(r, _B_IR_ST[:1])
                    r.take_control()
                    r.send("open 201")
                    r.wait("Internet radio", lambda: oa.win(r).startswith("Internet radio"), 10)
                    time.sleep(5)
                    if _b_log(r, "/tmp/bench_ir.log"):
                        raise Refused(f"{n}: the station asked for before Play")
                    full, procs, log, _ = _b_ir_play(o, r, 0)
                    vers = [v for v in (_b_version(r), _b_gui_version(r)) if v]
                    ua = (log[0] if log else {}).get("ua", "")
                    if not full.startswith("playing") or not ua.startswith("GoldCorpHF/") or \
                            (vers and not any(v in ua for v in vers)):
                        raise Refused(f"{n}: the station played {full.splitlines()[:1]}, asked by {ua!r}")
                    call = _b_call(r)
                    if call and call in ua.upper():
                        raise Refused(f"{n}: the callsign in the program's name")
                    t1 = time.time()
                    _b_ir_stop(r)
                    ends = [x for x in _b_log(r, "/tmp/bench_ir.log") if x.get("ev") in ("closed", "end")
                            and x["t"] >= t1 - 1]
                    if not ends or ends[0]["t"] - t1 > 4:
                        raise Refused(f"{n}: the station's connection not closed within 4 s of Stop")
                    return {"ua": ua.split()[0], "closed_s": round(ends[0]["t"] - t1, 1)}
                res["station"] = oa.each(o, station, wait=120)
                s.confirm(str(res["station"]))
            with o.step("a directory station played: its uuid given to the helper (the click)") as s:
                def click(n, r):
                    oa.press_label(r, r"^Search$", _B_IR)
                    time.sleep(1.0)
                    r.send("type jazz")
                    wi._wait_text(o, r, "iradio search for the click", lambda t: oa.ocr_has(t, "Search: jazz")
                                  and not oa.ocr_has(t, "Loading"), 30)
                    f = wi._cache_rows(r, "search-jazz")[0]
                    raw = oa.ssh(r, f"head -n 100 {wi.IR_CACHE}/{f}; true").splitlines()
                    rows = [x.split("\t") for x in raw if x.count("\t") >= 5]
                    i = next((k for k, x in enumerate(rows) if x[2].upper() == "MP3" and len(x[5]) == 36), None)
                    if i is None:
                        raise Refused(f"{n}: no MP3 station with a uuid in the search")
                    _b_ir_row(r, i, fresh=True)
                    oa.press_label(r, r"^Play$", _B_IR, rest=1.0)
                    procs = wi._procs(r, r"[x]6100-iradio play")
                    _b_ir_stop(r)
                    # the station played may be a neighbour of the row meant (the window's order is not the cache
                    # file's line for line, 12-04): what counts is that the helper got the played station's own
                    # uuid, the one the search lists beside its address
                    by_url = {x[1]: x[5] for x in rows}
                    m = next((re.search(r"play\s+(\S+)\s+([0-9a-f-]{36})\b", x) for x in procs
                              if re.search(r"play\s+\S+\s+[0-9a-f-]{36}", x)), None)
                    if not m or by_url.get(m.group(1)) != m.group(2):
                        raise Refused(f"{n}: the helper played without the station's own uuid ({procs})")
                    return next((x[0] for x in rows if x[1] == m.group(1)), m.group(1))
                res["click"] = oa.each(o, click, wait=120)
                s.confirm(str(res["click"]))
            with o.step("the helper with its network replaced: random servers, the click's request, three tries") as s:
                def rec(n, r):
                    try:
                        txt = bench.ssh(r.host, "rm -rf /tmp/bench_ir_c; python3 - /tmp/bench_ir_c", timeout=60,
                                        input=_B_IR_REC)
                    finally:
                        oa.ssh(r, "rm -rf /tmp/bench_ir_c; true")
                    try:
                        d = json.loads(txt.strip().splitlines()[-1])
                    except (ValueError, IndexError):
                        raise Refused(f"{n}: the recording run said {txt.strip()[-200:]!r}")
                    names = {"de1", "nl1", "at1", "fi1"}
                    hosts = lambda calls: [c["url"].split("/")[2].split(".")[0] for c in calls]
                    if len(set(d["firsts"])) < 2:
                        raise Refused(f"{n}: twelve asks all began with {d['firsts'][0]}: no random order")
                    if len(d["click"]) != 1 or "/json/url/01234567-89ab" not in d["click"][0]["url"] or \
                            not set(hosts(d["click"])) <= names:
                        raise Refused(f"{n}: the click asked {[c['url'] for c in d['click']]}")
                    if len(d["tries"]) != 3 or len(set(hosts(d["tries"]))) != 3:
                        raise Refused(f"{n}: a request tried on {hosts(d['tries'])}, not three servers")
                    return {"firsts": len(set(d["firsts"])), "tries": hosts(d["tries"])}
                res["rec"] = oa.each(o, rec, wait=90)
                s.confirm(str(res["rec"]))
            with o.step("closed: no helper, no player, the cache and the station untouched for 2 min") as s:
                oa.close_both(o)
                snap = lambda r: (oa.ssh(r, f"ls -le {wi.IR_CACHE} 2>/dev/null || ls -l {wi.IR_CACHE}; true"),
                                  len(_b_log(r, "/tmp/bench_ir.log")))
                m0 = {n: snap(r) for n, r in o.r.items()}
                time.sleep(120)
                m1 = {n: snap(r) for n, r in o.r.items()}
                procs = {n: wi._procs(r, wi.PLAYER) for n, r in o.r.items()}
                if m0 != m1 or any(procs.values()):
                    raise Refused(f"the app closed, yet the cache or the station changed, or {procs}")
                s.confirm("nothing")
        return True, f"Internet radio's network rules on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            _b_ir_server_stop(r)
        oa.home_both(o)


def _b_tone_db(rx, t0, t1, hz=1000):
    """The 1 kHz tone's level in a radio's TCI audio between t0 and t1, over the audio's own level around it (dB)"""
    import numpy as np
    from tones import peak
    x, _ = rx.audio(t0, t1)
    if len(x) < 4800:
        return None
    _, at = peak(x, hz, 30)
    _, beside = peak(x, hz + 400, 150)
    return None if at is None or beside is None else round(at - beside, 1) if np.isfinite(at) else None


def t_b_iradio_ear(o):
    """A station on the speaker in place of the receiver, on both: the test station's 1 kHz tone (WAV, 127.0.0.1)
    played: the base in play mode (state 'play' 1), the X6200's processor hearing the base's copy of what is played
    (its TCI audio: the tone 20 dB over the rest; the X6100's measured and said), the owner listening at the radios
    (the tone, not the receiver); Stop: play 0, the tone gone from the X6200's audio, the owner hearing the receiver
    again. LOOK: the owner's ear judges the speakers (the console's It passes / It fails). Adds over inet-iradio-ear:
    a known tone, the X6200's measured copy, the receiver measured back"""
    _hands("the owner listening at both radios: a 1 kHz tone, then the receiver after Stop")
    from tones import TciRx
    wi = _b_wi()
    res = {}
    rxs = {}
    try:
        with wi.kept_each(o, wi.FAV, wi.IR_STATUS):
            with o.step("the test tone played on both: play 1, the tone in the X6200's audio") as s:
                o.both({"vol": 20})
                for r in o.r.values():
                    _b_ir_server(r)
                    _b_ir_favs(r, [x for x in _B_IR_ST if x[0] == "BENCH WAV"])
                for n, r in o.r.items():
                    rxs[n] = TciRx(r.host)
                oa.open_both(o, 201, "Internet radio")

                def play(n, r):
                    full, procs, _, _ = _b_ir_play(o, r, 0)
                    if not full.startswith("playing"):
                        raise Refused(f"{n}: the tone not played ({full.splitlines()[:1]})")
                    r.wait("the base in play mode", lambda: r.state.get("play") == 1, 6)
                    t0 = time.time()
                    time.sleep(6)
                    return _b_tone_db(rxs[n], t0, time.time())
                res["playing_db"] = oa.each(o, play, wait=90)
                if (res["playing_db"].get(H.B) or 0) < 20:
                    raise Refused(f"{H.B}: the played tone {res['playing_db'].get(H.B)} dB in its audio (20 wanted)")
                _banner(o, "LISTEN: A 1 KHZ TONE ON THE SPEAKER NOW, NOT THE RECEIVER (15 S)")
                time.sleep(15)
                s.confirm(str(res["playing_db"]))
            with o.step("Stop on both: play 0, the tone gone; the owner hears the receiver again") as s:
                def stop(n, r):
                    _b_ir_stop(r)
                    r.wait("play mode off", lambda: r.state.get("play") == 0, 6)
                    t0 = time.time()
                    time.sleep(6)
                    return _b_tone_db(rxs[n], t0, time.time())
                res["stopped_db"] = oa.each(o, stop, wait=60)
                if (res["stopped_db"].get(H.B) or 0) > 6:
                    raise Refused(f"{H.B}: the tone still {res['stopped_db'].get(H.B)} dB in its audio after Stop")
                _banner(o, "LISTEN: THE RECEIVER'S NOISE AGAIN AFTER STOP (15 S)")
                time.sleep(15)
                s.confirm(str(res["stopped_db"]))
        return None, ("the station's tone on both speakers (play 1, the X6200's copy measured), then the receiver "
                      f"after Stop (play 0): the owner judges what they heard ({res})"), res
    except Refused as e:
        return _err(e, res)
    finally:
        for rx in rxs.values():
            rx.close()
        try:
            o.both({"vol": 0})
        except Refused:
            pass
        for r in o.r.values():
            _b_ir_server_stop(r)
        oa.home_both(o)


def _b_held(r):
    """Which listeners a voice link holds now (the remote's 'cfg? audio_held', a GUI hook to come); Refused saying so
    when the GUI has none"""
    try:
        return oa.cfg(r, "audio_held", timeout=3)
    except Refused:
        if any("no audio_held" in e for e in list(r.errs)[-5:]):
            raise Refused(f"{r.name}: needs a GUI hook: 'cfg? audio_held' (read only: the listeners a voice link "
                          f"holds, 'station' while the Internet radio's audio is dropped for a Zello or SVX message)")
        raise


def _b_ducks(o, app, phones=False):
    """The test tone playing on each radio while app's channel (Zello or SVX, connected, kept on by its RF> link with
    the squelch up) carries an owner's message: held ('station' in audio_held) during it, not after; on the speaker
    the X6200's TCI copy loses the tone during it and has it back after"""
    from tones import TciRx
    wi = _b_wi()
    A = wi.ZELLO if app == "zello" else wi.SVX
    out = {}
    rxs = {}
    try:
        for n, r in o.r.items():
            (wi._zello_ready if app == "zello" else wi._svx_ready)(o, n, r)
            wi._connect(o, n, r, A)
        o.both({"freq": 14200000, "mode": 2, "sql": 60, "vol": 20})
        for r in o.r.values():
            bench.cfg_set(r, A["to_net"], 1)        # RF>net: the session kept with the window closed; no TX
            _b_ir_server(r)
            _b_ir_favs(r, [x for x in _B_IR_ST if x[0] == "BENCH WAV"])
            bench.close_apps(r)
        if not phones:
            rxs[H.B] = TciRx(o.r[H.B].host)
        oa.open_both(o, 201, "Internet radio", same=False)
        for n, r in o.r.items():
            full = _b_ir_play(o, r, 0)[0]
            if not full.startswith("playing"):
                raise Refused(f"{n}: the tone not played ({full.splitlines()[:1]})")
            if "station" in (_b_held(r) or ""):
                raise Refused(f"{n}: the station held before any message")
        what = "A 10 S ZELLO MESSAGE ON THE TEST CHANNEL" if app == "zello" else "A 10 S OVER ON THE TEST TALKGROUP"
        _banner(o, f"SEND {what} NOW (THE STATIONS DROP OUT, THEN COME BACK)")
        held, t_on, t_off = {n: [] for n in o.r}, {}, {}
        end = time.time() + 240
        while time.time() < end and (len(t_off) < len(o.r)):
            for n, r in o.r.items():
                h = "station" in (_b_held(r) or "")
                held[n].append((time.time(), h))
                if h and n not in t_on:
                    t_on[n] = time.time()
                if not h and n in t_on and n not in t_off:
                    t_off[n] = time.time()
            time.sleep(0.5)
        if len(t_off) < len(o.r):
            raise Refused(f"the stations not held and let go within 4 min: on {sorted(t_on)}, off {sorted(t_off)}")
        time.sleep(4)
        for n, r in o.r.items():
            if not wi._ir_status(r).startswith("playing"):
                raise Refused(f"{n}: the station not playing after the message ({wi._ir_status(r)!r})")
            out[n] = {"held_s": round(t_off[n] - t_on[n], 1)}
        if H.B in rxs:
            n = H.B
            during = _b_tone_db(rxs[n], t_on[n] + 0.5, t_off[n] - 0.5)
            after = _b_tone_db(rxs[n], t_off[n] + 1, t_off[n] + 4)
            if during is None or after is None or after - during < 15:
                raise Refused(f"{n}: the tone in its audio {during} dB during the message, {after} dB after")
            out[n].update(during_db=during, after_db=after)
        return out
    finally:
        for rx in rxs.values():
            rx.close()
        for r in o.r.values():
            try:
                bench.cfg_set(r, A["to_net"], 0)
            except Refused:
                pass


def t_b_iradio_ducks(o):
    """The station dropped out for a voice link's message and back after, on the speaker, on both radios: the test
    tone (WAV, 127.0.0.1) playing with Zello connected (RF>Zello keeping it on, squelch 60, nothing keyed), the owner
    sends a message from the phone: each radio's Internet radio held for it ('cfg? audio_held', a GUI hook to come),
    let go after, still playing; the X6200's TCI copy of the speaker losing the tone during the message and having it
    after; then the same with SVXConnect's Simplex repeater session (RF>SVX) and an over on the talkgroup. Links off,
    squelch and volume put back. Adds over zello-messages: a known tone, the hold judged, SVXConnect too"""
    _net("Zello's and SVXConnect's servers with the owner's accounts")
    _hands("the owner sending a Zello message from the phone, then an over on the SVX talkgroup")
    wi = _b_wi()
    res = {}
    try:
        with wi.kept_each(o, wi.FAV, wi.IR_STATUS, home=True):
            with o.step("Zello: a message from the owner's phone: the station held during it, back after") as s:
                res["zello"] = _b_ducks(o, "zello")
                s.confirm(str(res["zello"]))
            oa.home_both(o)
            with o.step("SVXConnect: an over on the talkgroup: the station held during it, back after") as s:
                res["svx"] = _b_ducks(o, "svx")
                s.confirm(str(res["svx"]))
        return True, f"the station under a voice link's message, on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        wi._links_off(o)
        try:
            o.both({"vol": 0, "sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        for r in o.r.values():
            _b_ir_server_stop(r)
        oa.home_both(o)


def t_b_iradio_ducks_phones(o):
    """The station dropped out for a Zello message and back after, on the Bluetooth headphones: the owner's
    headphones connected to each radio in turn (a bluez sink in PulseAudio), the test tone playing on them, a message
    from the owner's phone: the station held ('cfg? audio_held', a GUI hook to come) and let go after, still playing.
    Links off, squelch and volume put back"""
    _net("Zello's server with the owner's account")
    H.owner_gate("bt", "the owner's Bluetooth headphones paired with the radios")
    _hands("the owner connecting the headphones to each radio and sending a Zello message from the phone")
    wi = _b_wi()
    res = {}
    try:
        with wi.kept_each(o, wi.FAV, wi.IR_STATUS, home=True):
            with o.step("the headphones connected (a bluez sink) on both") as s:
                def phones(n, r):
                    end = time.time() + 300
                    asked = False
                    while True:
                        sinks = oa.ssh(r, "pactl list short sinks 2>/dev/null | grep -i bluez; true").strip()
                        if sinks:
                            return sinks.split()[1] if len(sinks.split()) > 1 else sinks
                        if time.time() > end:
                            raise Refused(f"{n}: no Bluetooth headphones' sink within 5 min")
                        if not asked:
                            _banner(o, f"CONNECT THE BLUETOOTH HEADPHONES TO THE {n.upper()}", [r])
                            asked = True
                        time.sleep(10)
                res["sinks"] = oa.each(o, phones, wait=330)
                s.confirm(str(res["sinks"]))
            with o.step("Zello: a message: the station on the headphones held during it, back after") as s:
                res["zello"] = _b_ducks(o, "zello", phones=True)
                s.confirm(str(res["zello"]))
        return True, f"the station on the headphones under a Zello message: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        wi._links_off(o)
        try:
            o.both({"vol": 0, "sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        for r in o.r.values():
            _b_ir_server_stop(r)
        oa.home_both(o)


# ---- part b's coverage map and rows ----

COVERS_B = {
    "bands-whole-rows": ([], ["bands-activity-rows"]),                 # who heard you with real hits: bands-whole-heard
    "bands-whole-heard": (["bands-activity-rows"], []),
    "flights-whole-plot": (["flights-plot-list"], []),
    "flights-whole-polling": (["flights-update-polling"], []),
    "flights-weather-whole-source": ([], ["flights-position-source", "weather-location-source"]),     # not: the GPS
    "flights-weather-whole-gps": (["flights-position-source", "weather-location-source"], []),
    "weather-whole-now": (["weather-now-view"], []),
    "weather-whole-polling": (["weather-update-polling"], []),
    "weather-whole-privacy": (["weather-privacy-place-name"], []),
    "weather-whole-notices": ([], ["weather-notices-background"]),     # held while transmitting: the tx rows
    "weather-whole-notice-tx": (["weather-notices-background"], []),
    "prop-whole-fetch": (["prop-conditions-fetch"], []),
    "iradio-whole-formats": (["iradio-formats"], []),
    "iradio-whole-network": (["iradio-network-policy"], []),
    "iradio-whole-ear": (["iradio-replaces-receiver"], []),
    "iradio-whole-ducks": ([], ["iradio-ducks-for-zello-svx"]),        # the headphones: iradio-whole-ducks-phones
    "iradio-whole-ducks-phones": (["iradio-ducks-for-zello-svx"], []),
}


def tests_b(Test, A, B):
    rows = [
        Test("bands-whole-rows", "both RX", "Bands' cells one by one: words from the counts, bars by level, the best "
             "band framed, the status line and heard cells, the filled row on 20 m and MFK 1 to 17 m (internet)",
             t_b_bands_rows, 180),
        Test("bands-whole-heard", "both RX", "Bands with the station's call heard by a skimmer (the owner's CQ on an "
             "antenna): the heard cell, the best SNR, the heard band framed, the whole row check (internet, hands)",
             t_b_bands_heard, 1200),
        Test("flights-whole-plot", "both RX", "Flights' list nearest first with its five columns, the plot (centre, "
             "rings, N, dots by place, emergency red, ground apart, the names rule), MFK 1's row and detail lines "
             "(internet)", t_b_flights_plot, 150),
        Test("flights-whole-polling", "both RX", "Flights' runs: at the open, each 'next' s, at the MFK's press and "
             "Update, the web's shared answer, none closed, none while the panel is dark (internet; a GUI hook)",
             t_b_flights_polling, 420),
        Test("flights-weather-whole-source", "both RX", "Flights' and Weather's position: Phone, the phone coarse or "
             "10 min old (the locator), Weather from Locator, Typed, the country, none, each in the header and the "
             "helper's arguments", t_b_sources, 1200),
        Test("flights-weather-whole-gps", "both RX", "the X6200's GPS fix in Flights and Weather (GPS), then off "
             "and the rest of the walk (GPS, hands)", t_b_sources_gps, 2400),
        Test("weather-whole-now", "both RX", "Weather's Now: every value in metric units, the labels, the place's "
             "warning on its colour or none, the header's time and zone (internet)", t_b_weather_now, 150),
        Test("weather-whole-polling", "both RX", "Weather's runs: --asked at the open, Update and the MFK's press, "
             "the web's shared 2 min, its own run 15 min on, none closed 16 min, none while dark (internet; a GUI "
             "hook)", t_b_weather_polling, 3300),
        Test("weather-whole-privacy", "both RX", "Weather's requests recorded (Nominatim's rules, 0.1 degree, the "
             "language, the program, no callsign, the gate, the 100 kept) and the app with a Nominatim of the test's "
             "own; 'off' shows the locator (internet)", t_b_weather_privacy, 600),
        Test("weather-whole-notices", "both RX", "Weather's notices for a place with a warning in force: none while "
             "the app is open, the check without Nominatim, once each, 10 s, seen, every 30 min, off, held while dark "
             "(internet; a GUI hook)", t_b_weather_notices, 2900),
        Test("prop-whole-fetch", "both RX", "Propagation's fetches steered by the file's time: never closed, on "
             "opening, no Refresh under 5 min, hourly while open, Refresh after 5 min (internet)", t_b_prop_fetch, 900),
        Test("iradio-whole-formats", "both RX", "Internet radio's formats with a test station on the radio: MP3, WAV, "
             "Ogg, AAC, the four playlists, HLS, the retries, a directory AAC station, the MP3-only image (internet)",
             t_b_iradio_formats, 900),
        Test("iradio-whole-network", "both RX", "Internet radio's network rules: a list an hour, the countries a day, "
             "the stream only while playing, the program's name, the click, random servers, nothing closed "
             "(internet)", t_b_iradio_network, 600),
        Test("iradio-whole-ear", "both RX", "the test tone on the speaker in place of the receiver: play 1, the "
             "X6200's copy measured, the owner's ear; Stop: play 0, the receiver back (hands)", t_b_iradio_ear, 150),
        Test("iradio-whole-ducks", "both RX", "the test tone held for an owner's Zello message and an SVX over, back "
             "after, the X6200's copy measured (internet, hands; a GUI hook)", t_b_iradio_ducks, 900),
        Test("iradio-whole-ducks-phones", "both RX", "the test tone on Bluetooth headphones held for an owner's Zello "
             "message, back after (internet, bt, hands; a GUI hook)", t_b_iradio_ducks_phones, 900),
    ]
    for s, l in ((A, B), (B, A)):
        rows.append(Test(f"weather-whole-notice-tx {s}>{l}", f"{s.upper()} TX, {l.upper()} RX (0.1 W, cable)",
                         f"a Weather notice on the {s} held while it keys 13 s at its check, shown after it unkeys "
                         f"(internet)", lambda o, s=s, l=l: t_b_weather_notice_tx(o, s, l), 400))
    return rows


# ==== part c: Field Ops (NOTA, QRZ profiles, the spot sites, Test beacon's refusals) and the first-start guide ====
#
# The spot sites are judged without a public post: each GUI is restarted (planned) with the helper's own addresses
# (x6100-field's X6100_WWBOTA_API, X6100_HOTA_API, X6100_WWFF_API, X6100_POTA_API) pointing at a sink on the radio
# itself (127.0.0.1, a small Python server the test starts and stops), and its DX cluster at the same sink's telnet
# port: what wwbota.org, cqhota.app, the WWFF Spotline and the DX cluster would have been sent is read from the sink's
# log. The GUI is restarted once more without them, its cluster.conf, hota.conf and wwff.conf put back while it is
# stopped (a spot queued for the cluster dies with that process: none can reach a real node later).


_C_BK = "/mnt/bench_backups"
_C_KEEP = r"""
f={f}; b={bk}/cov_p_$(echo {f} | tr / _)
mkdir -p {bk}
if [ "$1" = save ]; then rm -f $b $b.absent; if [ -e $f ]; then cp -p $f $b && echo saved; else touch $b.absent; echo none; fi
elif [ -e $b ]; then cmp -s $f $b 2>/dev/null && echo same || {{ cp -p $b $f && echo restored; }}; rm -f $b
elif [ -e $b.absent ]; then rm -f $f $b.absent; echo removed
else echo unknown; fi
"""


def _c_keep_sh(path, op):
    """The shell that keeps path aside in /mnt/bench_backups (op save) or puts it back byte for byte (op back: a file
    that was not there removed); a second back finds nothing kept and leaves the file alone"""
    return f"set -- {op}\n" + _C_KEEP.format(f=path, bk=_C_BK)


@contextlib.contextmanager
def _c_kept(r, *paths):
    for p in paths:
        oa.ssh(r, _c_keep_sh(p, "save"))
    try:
        yield
    finally:
        for p in paths:
            try:
                oa.ssh(r, _c_keep_sh(p, "back"))
            except (Refused, OSError, subprocess.SubprocessError):
                pass


def _c_until(fn, secs, what, every=0.5):
    """fn() until it gives something true, within secs; Refused naming what with its last answer"""
    end = time.time() + secs
    last = None
    while True:
        last = fn()
        if last:
            return last
        if time.time() > end:
            raise Refused(f"{what}: not within {secs:.0f} s (last {str(last)[:160]})")
        time.sleep(every)


def _c_focus(r, timeout=3.0):
    """What the MFK's focus is on (the remote's "focus?", orch_cov_apps.focus): {kind, edit, text}"""
    return oa.focus(r, timeout)


def _c_focus_until(r, pred, secs, what):
    return _c_until(lambda: (lambda d: d if pred(d) else None)(_c_focus(r)), secs, f"{r.name}: {what}", every=0.4)


def _c_flat_keys(r):
    return [oa.flat(t) for t in oa.fkeys(r)[0]]


# ---- Field Ops: QRZ profiles ----

_C_QRZ = "/mnt/field/qrz.conf"
_C_QRZ_CALLS = ("Q1TST", "Q2TST", "Q3TST")


def _c_log_tile(o, r):
    """r's Field Ops on its LOG tile (the logbook, screen 3), from wherever it is in the app: its page read anew"""
    if oa._fstate(r).get("screen") != "0":
        oa._field_back(o, r)
    oa._field_tile(o, r, "LOG")


def _c_qrz_key(r):
    k = oa.fkey_of(r, r"^QRZ:")
    if not k:
        raise Refused(f"{r.name}: no 'QRZ: ...' button on the logbook's page ({_c_flat_keys(r)})")
    return k, oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])


def _c_qrz_web(r, body=None):
    """GET (or POST body to) the web Field Ops page's QRZ profiles: (its qrz part, the whole answer's text)"""
    if body is None:
        st, text = oa.http(r, "/api/field")
    else:
        st, text = oa.http(r, "/api/field/qrz", "POST", body)
    if st != 200:
        raise Refused(f"{r.name}: {'POST /api/field/qrz ' + json.dumps(body) if body else 'GET /api/field'}: {st} "
                      f"{text[:160]}")
    return json.loads(text)["qrz"], text


def _c_qrz_active(r):
    m = re.search(r"^active=(\d+)", oa.ssh(r, f"cat {_C_QRZ} 2>/dev/null; true"), re.M)
    return int(m.group(1)) if m else None


def t_c_qrz(o):
    """Field Ops' logbook page on both (qrz.conf kept aside, put back byte for byte): with no profile its button reads
    'QRZ: none' and a press says 'No QRZ profile: add it on the web page, Field Ops'; one profile set on the web page
    (POST /api/field/qrz: a test call and a dummy key, never uploaded): GET /api/field lists it Set (the key never sent
    back), the button 'QRZ: Q1TST', a press 'Only one QRZ profile'; three profiles: each press goes to the next ('QRZ
    profile: Q2TST', Q3TST, Q1TST), the button, qrz.conf's active= (what the upload's helper reads) and the web's active
    alike each time; the web page sets the active one (3); a profile removed on the web is skipped by the key. Upload
    is never pressed"""
    res = {}
    names = oa.FIELD_NAMES
    try:
        with oa.field_kept(o), contextlib.ExitStack() as st:
            for r in o.r.values():
                st.enter_context(_c_kept(r, _C_QRZ))
            oa._field_open(o)

            def none(n, r):
                oa.ssh(r, f"rm -f {_C_QRZ}")
                _c_log_tile(o, r)
                k, lbl = _c_qrz_key(r)
                if lbl != "QRZ: none":
                    raise Refused(f"{n}: with no qrz.conf the button reads {lbl!r}, not 'QRZ: none'")
                t0 = time.time()
                oa.press(r, k, names, rest=0.8)
                said = oa.wait_msg(r, t0, r"No QRZ profile: add it on the web page, Field Ops", 4)
                q, _ = _c_qrz_web(r)
                if any(p.get("key") for p in q.get("profiles", [])):
                    raise Refused(f"{n}: the web page lists a profile Set with no qrz.conf: {q}")
                return said
            with o.step("no QRZ profile on both: 'QRZ: none', its press 'No QRZ profile: add it on the web page'") as s:
                res["none"] = oa.each(o, none, wait=60)
                s.confirm(str(res["none"]))

            def one_profile(n, r):
                q, text = _c_qrz_web(r, {"active": 1, "profiles": [{"call": "Q1TST", "key": "BENCHQRZKEY1"}]})
                p = q.get("profiles") or []
                if not p or p[0] != {"call": "Q1TST", "key": True} or any(x.get("key") for x in p[1:]):
                    raise Refused(f"{n}: after setting one profile the web lists {p}")
                if "BENCHQRZKEY" in text or "BENCHQRZKEY" in oa.http(r, "/api/field")[1]:
                    raise Refused(f"{n}: the web page sent the key back")
                if _c_qrz_active(r) != 1:
                    raise Refused(f"{n}: qrz.conf's active= reads {_c_qrz_active(r)} after one profile")
                _c_log_tile(o, r)                   # the page loaded again: its button's text as the file has it
                k, lbl = _c_qrz_key(r)
                if lbl != "QRZ: Q1TST":
                    raise Refused(f"{n}: one profile Q1TST, the button reads {lbl!r}")
                t0 = time.time()
                oa.press(r, k, names, rest=0.8)
                return oa.wait_msg(r, t0, r"Only one QRZ profile", 4)
            with o.step("one profile set on the web page: listed Set (no key back), 'QRZ: Q1TST', 'Only one QRZ "
                        "profile'") as s:
                res["one"] = oa.each(o, one_profile, wait=60)
                s.confirm(str(res["one"]))

            def press_to(n, r, want, idx):
                k, _ = _c_qrz_key(r)
                t0 = time.time()
                oa.press(r, k, names, rest=0.8)
                said = oa.wait_msg(r, t0, rf"QRZ profile: {want}\b", 4)
                lbl = _c_qrz_key(r)[1]
                web = _c_qrz_web(r)[0].get("active")
                if lbl != f"QRZ: {want}" or _c_qrz_active(r) != idx or web != idx:
                    raise Refused(f"{n}: after the press: said {said!r}, the button {lbl!r}, qrz.conf active="
                                  f"{_c_qrz_active(r)}, the web's active {web} (wanted {want}, {idx})")
                return want

            def three(n, r):
                q, text = _c_qrz_web(r, {"active": 1, "profiles": [{"call": c, "key": f"BENCHQRZKEY{i + 1}"}
                                                                   for i, c in enumerate(_C_QRZ_CALLS)]})
                if [p.get("call") for p in q["profiles"]] != list(_C_QRZ_CALLS) or not all(p["key"] for p in q["profiles"]):
                    raise Refused(f"{n}: three profiles set, the web lists {q}")
                _c_log_tile(o, r)
                if _c_qrz_key(r)[1] != "QRZ: Q1TST":
                    raise Refused(f"{n}: three profiles, active 1: the button reads {_c_qrz_key(r)[1]!r}")
                seq = [press_to(n, r, w, i) for w, i in (("Q2TST", 2), ("Q3TST", 3), ("Q1TST", 1))]
                # the web page chooses the active one
                q, _ = _c_qrz_web(r, {"active": 3})
                if q.get("active") != 3 or _c_qrz_active(r) != 3:
                    raise Refused(f"{n}: the web set active 3: it reads {q.get('active')}, qrz.conf {_c_qrz_active(r)}")
                _c_log_tile(o, r)
                if _c_qrz_key(r)[1] != "QRZ: Q3TST":
                    raise Refused(f"{n}: active 3 from the web, the button reads {_c_qrz_key(r)[1]!r}")
                # profile 2 removed on the web: the key goes 3 -> 1 -> 3
                q, _ = _c_qrz_web(r, {"remove": 2})
                if q["profiles"][1].get("key"):
                    raise Refused(f"{n}: profile 2 removed, the web still lists it Set: {q}")
                seq += [press_to(n, r, w, i) for w, i in (("Q1TST", 1), ("Q3TST", 3))]
                helper = oa.ssh(r, "grep -c 'def read_qrz_active' /usr/sbin/x6100-field; true").strip()
                if helper in ("", "0"):
                    raise Refused(f"{n}: the image's x6100-field has no read_qrz_active: the upload would not go to "
                                  f"the active profile")
                return seq
            with o.step("three profiles: the key cycles Q2TST, Q3TST, Q1TST (button, qrz.conf, web alike); the web "
                        "sets active 3; profile 2 removed is skipped") as s:
                res["cycle"] = oa.each(o, three, wait=120)
                s.confirm(str(res["cycle"]))
            oa.each(o, lambda n, r: oa._field_back(o, r))
        return True, (f"QRZ profiles on both: none {res['none'][H.A]!r}; one {res['one'][H.A]!r}; cycled "
                      f"{res['cycle'][H.A]}; qrz.conf put back"), res
    except Refused as e:
        return False, str(e), res


# ---- Field Ops: NOTA ----

_C_PROG_NAME = {"S": "SOTA", "P": "POTA", "B": "WWBOTA", "H": "HOTA", "F": "WWFF", "T": "TOTA", "C": "WCA",
                "M": "MOTA", "L": "LH", "K": "LLOTA", "X": "XOTA"}
_C_LIST_BOX = (396, 100, 792, 418)          # a programme's list: the right side of Field Ops' reference screen
_C_NAME_COL = (625, 95, 792, 385)           # its NAME column: the programme first in each row
_C_HEAD_ROW = (400, 52, 792, 80)            # the list's headings over it: REF (AREA for WWFF), KM, NAME


def _c_select_row(r, k, names=None):
    """The list's row k (0 the first) under the MFK: the list's top first (list_select stops at 0), then k down"""
    names = names or oa.FIELD_NAMES
    oa.turn(r, "mfk", -40, names, rest=0.6)
    if k:
        oa.turn(r, "mfk", k, names, rest=0.8)


def t_c_nota(o):
    """Field Ops' NOTA on both (a CB call set for the test, so no programme's site nor a DX cluster could be spotted
    whatever row it took; Field Ops, xota.tsv and the station's locator put back): with no position (the phone's
    forgotten, no locator, no GPS) Start says 'NOTA: no reference near yet (a position is needed)', nothing started;
    at a place with a summit 50 m away and an own XOTA place 20 m away (xota.tsv), its rows are the nearest places of
    every list merged by distance, each with its programme (worked out here from the radio's refs.tsv: the first rows'
    programmes read on the screen); Spot posts nothing ('NOTA: press the row to open it in its programme first', no
    helper run); the XOTA row's press opens it in XOTA; the summit's row and Start (on NOTA itself) activate it in
    SOTA (state prog S, the summit's reference, its log), a QSO's MY_SOTA_REF, ended"""
    res = {}
    names = oa.FIELD_NAMES
    try:
        refs = oa._refs(o.r[H.A])
        pos, pair = oa._pair_place(refs, "S")
        summit = pair[0]
        xpos = (pos[0] + 0.00018, pos[1])               # 20 m north of the place
        xline = f"X\tXOTA-BENCH2\tBunker: bench nota\t{xpos[0]:.5f}\t{xpos[1]:.5f}"
        rows = [(oa._km(pos, (x[2], x[3])), t, x[0], x[1]) for t, L in refs.items() for x in L
                if x[2] is not None and abs(x[2] - pos[0]) < 1 and abs(x[3] - pos[1]) < 1.5]
        rows.append((oa._km(pos, xpos), "X", "XOTA-BENCH2", "Bunker: bench nota"))
        rows.sort()
        rows = rows[:30]                                 # MAX_NEAR
        k_x = next(i for i, x in enumerate(rows) if x[2] == "XOTA-BENCH2")
        k_s = next(i for i, x in enumerate(rows) if x[2] == summit[0])
        close = [i for i in range(1, max(k_x, k_s) + 2) if i < len(rows) and rows[i][0] - rows[i - 1][0] < 0.003]
        if close:
            o.st.ev(f"NOTA's rows {close} are within 3 m of the one before: their order may differ on the radio "
                    f"(the state file judges)", "radio")
        res["rows"] = [(t, ref, round(km, 3)) for km, t, ref, _ in rows[:6]]
        H.test_calls(o)
        with oa.field_kept(o), oa.cfg_kept(o.r[H.A], {"callsign": oa.CB_TEST_CALL}), \
                oa.cfg_kept(o.r[H.B], {"callsign": oa.CB_TEST_CALL}):
            oa._pos(o, pos, 20)
            oa._field_open(o)
            with o.step("SOTA's tile on both at the place (its nearest taken), back home") as s:
                def sota(n, r):
                    oa._field_tile(o, r, "SOTA")
                    oa._fwait(r, "SOTA's nearest", lambda x: (x.get("ref_f") or [""])[0] == "S", 25)
                    oa._field_back(o, r)
                    return oa._fstate(r).get("ref_f", ["", ""])[1]
                res["sota"] = oa.each(o, sota, wait=60)
                s.confirm(str(res["sota"]))
            with o.step("no position on both (the phone's forgotten, the locator blank): NOTA's Start 'no reference "
                        "near yet', nothing started; the locator back") as s:
                qth0 = {n: oa.cfg(r, "qth") for n, r in o.r.items()}

                def nopos(n, r):
                    r.send("pos 0 0 100000")                # the phone's forgotten (oa._pos_forget, this radio)
                    r.send("cfg qth ")
                    try:
                        oa.wait_cfg(r, "the locator blank", lambda v: not v.strip(), "qth", 6)
                        oa._field_tile(o, r, "NOTA")
                        time.sleep(1.5)
                        head = oa.ocr(oa.shot(o, r, "field nota no position"), box=(560, 40, 800, 120), psm=6)
                        t0 = time.time()
                        k = oa._to_label(r, r"^Start$", names)
                        oa.press_if(r, k, r"^Start$", names, rest=1.0)
                        said = oa.wait_msg(r, t0, r"NOTA: no reference near yet \(a position is needed\)|Activation "
                                                  r"started", 4)
                        if "started" in said:
                            raise Refused(f"{n}: NOTA with no position started an activation ({said!r}; the header "
                                          f"reads {' '.join(head.split())[:40]!r}: a GPS fix?)")
                        if oa._fstate(r).get("active") != "0":
                            raise Refused(f"{n}: an activation running after the refusal")
                        return {"said": said, "head_no_pos": oa.ocr_has(head, "NO POS")}
                    finally:
                        bench.cfg_set(r, "qth", qth0[n])
                        oa._pos(o, pos, 20)
                try:
                    res["nopos"] = oa.each(o, nopos, wait=60)
                finally:
                    for n, r in o.r.items():
                        if oa.cfg(r, "qth") != qth0[n]:
                            bench.cfg_set(r, "qth", qth0[n])
                oa.each(o, lambda n, r: oa._field_back(o, r))
                s.confirm(str(res["nopos"]))
            with o.step(f"xota.tsv near the place; NOTA's rows: every list's nearest with its programme ({res['rows'][:4]})") as s:
                def nota_rows(n, r):
                    oa.ssh(r, f"printf '%s\\n' '{xline}' > /mnt/field/xota.tsv")
                    oa._pos(o, pos, 20)
                    oa._field_tile(o, r, "NOTA")
                    def rows_shot():
                        p = oa.shot(o, r, "field nota rows")
                        return p if oa.ocr_has(oa.ocr(p, box=_C_LIST_BOX, psm=6, stretch=True), "BENCH2") else None
                    shot = _c_until(rows_shot, 25, f"{n}: NOTA's rows with the own place BENCH2")
                    # the NAME column on its own, read three ways: the whole list in one read garbled its two-line
                    # names (12-05), and XOTA reads as SOTA but at 2x
                    txt = "\n".join(oa.ocr(shot, box=_C_NAME_COL, psm=6, **kw)
                                    for kw in (dict(stretch=True), dict(scale=3), dict(scale=2)))
                    want = sorted({_C_PROG_NAME[t] for _, t, _, _ in rows[:5]})
                    seen = [w for w in want if oa.ocr_has(txt, w)]
                    if len(seen) < len(want):
                        raise Refused(f"{n}: the first rows' programmes {want}: read {seen} "
                                      f"({' '.join(txt.split())[:160]!r})")
                    return {"programmes": seen}
                res["rows_seen"] = oa.each(o, nota_rows, wait=90)
                s.confirm(str(res["rows_seen"]))
            with o.step("NOTA's Spot on both posts nothing: 'press the row to open it in its programme first'") as s:
                def spot(n, r):
                    t0 = time.time()
                    k = oa._to_label(r, r"^Spot", names)
                    oa.press_if(r, k, r"^Spot$", names, rest=0.8)
                    said = oa.wait_msg(r, t0, r"NOTA: press the row|Press Spot again", 4)
                    if "again" in said:
                        t0 = time.time()
                        oa.press_if(r, k, r"^Spot", names, rest=0.8)
                        said = oa.wait_msg(r, t0, r"NOTA: press the row to open it in its programme first", 4)
                    job = oa.ssh(r, "ps w | grep '[x]6100-field' ; true").strip()
                    if job:
                        raise Refused(f"{n}: a helper ran after NOTA's Spot: {job[:120]}")
                    return said
                res["spot"] = oa.each(o, spot, wait=40)
                s.confirm(str(res["spot"]))
            with o.step(f"the own place's row ({k_x}) pressed on both: XOTA-BENCH2 in XOTA") as s:
                def xrow(n, r):
                    _c_select_row(r, k_x)
                    oa.press(r, "MFK", names, rest=1.5)
                    st = oa._fwait(r, "XOTA-BENCH2 in XOTA", lambda x: x.get("prog") == "X" and
                                   (x.get("ref_f") or ["", ""])[1] == "XOTA-BENCH2", 6)
                    oa._field_back(o, r)
                    return st.get("prog")
                res["xota"] = oa.each(o, xrow, wait=60)
                s.confirm(str(res["xota"]))
            with o.step(f"NOTA again, the summit's row ({k_s}, {summit[0]}) and Start on both: activated in SOTA, a "
                        f"QSO's MY_SOTA_REF, ended") as s:
                def start(n, r):
                    oa._field_tile(o, r, "NOTA")
                    _c_until(lambda: oa.ocr_has(oa.ocr(oa.shot(o, r, "field nota again"), box=_C_LIST_BOX, psm=6,
                                                       stretch=True), "BENCH2"), 25, f"{n}: NOTA's rows")
                    _c_select_row(r, k_s)
                    said, log = oa._start(o, r, summit[0])
                    st = oa._fstate(r)
                    if st.get("prog") != "S" or (st.get("ref_f") or ["", ""])[1] != summit[0]:
                        raise Refused(f"{n}: Start on NOTA's row {k_s} activated {st.get('prog')} "
                                      f"{(st.get('ref_f') or ['', ''])[1]}, not SOTA {summit[0]}")
                    if summit[0].replace("/", "_") not in log:
                        raise Refused(f"{n}: the activation's log {log} not named after {summit[0]}")
                    oa._log_qso(o, r, "Q9TST")
                    rec = [x for x in oa._adif(r, log) if x.get("CALL") == "Q9TST"]
                    if not rec or rec[-1].get("MY_SOTA_REF") != summit[0]:
                        raise Refused(f"{n}: the QSO's record {rec[-1] if rec else None}: no MY_SOTA_REF {summit[0]}")
                    oa._end(o, r)
                    oa._field_back(o, r)
                    return {"said": said, "log": os.path.basename(log)}
                res["start"] = oa.each(o, start, wait=120)
                s.confirm(str(res["start"]))
        return True, (f"NOTA on both: no position {res['nopos'][H.A]['said']!r}; rows {res['rows'][:3]} with their "
                      f"programmes; Spot {res['spot'][H.A]!r}; the own place opened in XOTA; Start on the summit's row "
                      f"activated SOTA {summit[0]}"), res
    except Refused as e:
        return False, str(e), res


# ---- Field Ops: WWBOTA, HOTA and WWFF spots, into a sink on the radio ----

_C_SINK_HTTP, _C_SINK_TELNET = 18731, 18732
_C_SINK_LOG = "/tmp/bench_field_sink.log"
_C_SINK_FILE = "/tmp/bench_field_sink.py"
_C_SINK_PY = r'''
import http.server, json, socket, socketserver, sys, threading, time
HP, TP, LOG = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
lock = threading.Lock()
def log(d):
    d["t"] = time.time()
    with lock, open(LOG, "a") as f:
        f.write(json.dumps(d) + "\n")
class Web(http.server.BaseHTTPRequestHandler):
    def _any(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        log({"kind": "http", "method": self.command, "path": self.path,
             "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        out = json.dumps({"id": "beef0001"}).encode()
        self.send_response(201 if self.command == "POST" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _any
    def log_message(self, *a):
        pass
class Node(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request
        s.settimeout(1.0)
        s.sendall(b"BENCH SINK node\r\nlogin: ")
        buf, last = b"", time.time()
        while True:
            try:
                d = s.recv(1024)
                if not d:
                    return
                buf += d
            except socket.timeout:
                pass
            except OSError:
                return
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                t = line.decode("utf-8", "replace").strip()
                if t:
                    log({"kind": "dx", "line": t})
                    s.sendall(b"BENCH de SINK >\r\n")
            if time.time() - last > 20:
                s.sendall(b"\r\n")
                last = time.time()
class WS(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
class TS(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
n = TS(("127.0.0.1", TP), Node)
threading.Thread(target=n.serve_forever, daemon=True).start()
WS(("127.0.0.1", HP), Web).serve_forever()
'''
_C_SITE_ENV = " ".join(f"X6100_{k}_API=http://127.0.0.1:{_C_SINK_HTTP}/{k.lower()}"
                       for k in ("WWBOTA", "HOTA", "WWFF", "POTA"))
_C_SITE_FILES = ("/mnt/cluster.conf", "/mnt/field/hota.conf", "/mnt/field/wwff.conf")
_C_SITE_DEFAULT = {"WWBOTA": "api.wwbota.org", "HOTA": "cqhota.app", "WWFF": "spots.wwff.co"}


def _c_sink_on(r):
    bench.ssh(r.host, f"cat > {_C_SINK_FILE}", input=_C_SINK_PY)
    pid = oa.ssh(r, f"rm -f {_C_SINK_LOG}; nohup python3 {_C_SINK_FILE} {_C_SINK_HTTP} {_C_SINK_TELNET} {_C_SINK_LOG} "
                    f"</dev/null >/dev/null 2>&1 & echo $!").strip()
    time.sleep(2.0)
    if not pid.isdigit() or oa.ssh(r, f"kill -0 {pid} 2>/dev/null && echo up; true").strip() != "up":
        raise Refused(f"{r.name}: the test's sink did not start (pid {pid!r})")
    return pid


def _c_sink_off(r, pid):
    oa.ssh(r, f"kill {pid} 2>/dev/null; rm -f {_C_SINK_FILE} {_C_SINK_LOG}; true")


def _c_sink_log(r):
    out = []
    for line in oa.ssh(r, f"cat {_C_SINK_LOG} 2>/dev/null; true").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _c_http_since(r, t0, path, method=None):
    return [x for x in _c_sink_log(r) if x.get("kind") == "http" and x["t"] >= t0 - 1 and x["path"].startswith(path)
            and (method is None or x["method"] == method)]


def _c_dx_since(r, t0, word):
    return [x for x in _c_sink_log(r) if x.get("kind") == "dx" and x["t"] >= t0 - 1 and x["line"].startswith("DX ")
            and f" {word} " in x["line"]]


def _c_gui_env(r):
    return oa.ssh(r, "p=$(pidof x6100_gui | cut -d' ' -f1); [ -n \"$p\" ] && tr '\\000' '\\n' < /proc/$p/environ | "
                     "grep '^X6100_' ; true")


def _c_cluster_to_sink(r):
    st, d = oa.http_json(r, "/api/cluster/servers", "POST", {"name": "BENCH SINK", "host": "127.0.0.1",
                                                            "port": _C_SINK_TELNET})
    if st not in (200, 400):
        raise Refused(f"{r.name}: the sink not added as a cluster server: {st} {str(d)[:120]}")
    st, d = oa.http_json(r, "/api/cluster")
    i = next((k for k, x in enumerate(d.get("servers") or []) if x.get("host") == "127.0.0.1"
              and int(x.get("port", 0)) == _C_SINK_TELNET), None)
    if i is None:
        raise Refused(f"{r.name}: the sink not among the cluster servers ({d.get('servers')})")
    for path, body in ((f"/api/cluster/use/{i}", None), ("/api/cluster/link", {"enabled": True, "login": ""})):
        st, a = oa.http_json(r, path, "POST", body if body is not None else {})
        if st != 200:
            raise Refused(f"{r.name}: POST {path}: {st} {str(a)[:120]}")


def _c_link(r):
    out = oa.ssh(r, "cat /tmp/cluster_link 2>/dev/null; true").strip()
    st, srv, text = (out.split("|", 2) + ["", ""])[:3]
    return {"state": st, "server": srv, "text": text}


def _c_site_round(o, n, r, tile, a, b, sig, key_name, path, check_body):
    """One programme with a site on r: a typed, started (the sink's POST or the no-key message, the DX cluster's spot),
    a QSO with b logged (MY_SIG/SIG), ended (its QRT); with key_name: no key first, then the key set on the web and
    started again. What each round found"""
    out = {}
    call = H.TEST_CALLS[n]
    names = oa.FIELD_NAMES
    oa._field_tile(o, r, tile)
    if tile == "WWFF":
        # the heading row over the list (REF there for the other programmes), above _C_LIST_BOX: read on its own
        txt = oa.ocr(oa.shot(o, r, "field wwff list"), box=_C_HEAD_ROW, psm=7, stretch=True)
        if not oa.ocr_has(txt, "AREA"):
            raise Refused(f"{n}: WWFF's list without its AREA heading ({' '.join(txt.split())[:120]!r})")
        out["heading"] = "AREA"
    oa._field_type(r, r"^Ref", a)
    oa._fwait(r, f"{a} chosen", lambda x: (x.get("ref_f") or ["", ""])[1] == a, 6)

    def started(label, keyed):
        t0 = time.time()
        said, log = oa._start(o, r, a)
        khz = int(r.state.get("freq", 0)) / 1000
        if keyed:
            ok = oa.wait_msg(r, t0, rf"{tile} spot: ok", 40)
            post = _c_until(lambda: _c_http_since(r, t0, path, "POST"), 20, f"{n}: {tile}'s POST in the sink")[0]
            body = json.loads(post["body"] or "{}")
            check_body(body, post["headers"], call, a, khz)
            if "goldcorphf/" not in post["headers"].get("user-agent", "").lower():
                raise Refused(f"{n}: {tile}'s spot sent as {post['headers'].get('user-agent')!r}")
            out[f"{label}_site"] = {"said": ok, "path": post["path"], "body": body}
        else:
            ok = oa.wait_msg(r, t0, rf"{tile} spot on the DX clusters only: no {tile} key \(web page, Field Ops\)", 8)
            out[f"{label}_said"] = ok
        dx = _c_until(lambda: _c_dx_since(r, t0, tile), 30, f"{n}: {tile}'s DX cluster spot in the sink")[0]
        if a not in dx["line"] or call not in dx["line"]:
            raise Refused(f"{n}: the cluster got {dx['line']!r}: not {call} and {a}")
        out[f"{label}_cluster"] = dx["line"]
        if not keyed:
            time.sleep(3)
            if _c_http_since(r, t0, path):
                raise Refused(f"{n}: {tile} posted to its site with no key")
        return log

    log = started("start", key_name is None)
    if key_name is not None:
        # the no-key message on a Spot press too (Spot asks twice: the second press posts, the cluster only here)
        t0 = time.time()
        k = oa._to_label(r, r"^Spot", names)
        oa.press_if(r, k, r"^Spot$", names, rest=0.8)
        oa.wait_msg(r, t0, r"Press Spot again", 4)
        t0 = time.time()
        oa.press_if(r, k, r"^Spot", names, rest=0.8)
        out["spot_said"] = oa.wait_msg(r, t0, rf"{tile} spot on the DX clusters only: no {tile} key", 6)
        _c_until(lambda: _c_dx_since(r, t0, tile), 30, f"{n}: the Spot press's cluster spot")
    oa._log_qso(o, r, f"Q9TST 59 59 {b}")
    rec = [x for x in oa._adif(r, log) if x.get("CALL") == "Q9TST"]
    got = rec[-1] if rec else {}
    want = {"MY_SIG": sig, "MY_SIG_INFO": a, "SIG": sig, "SIG_INFO": b}
    if any(got.get(k_) != v for k_, v in want.items()):
        raise Refused(f"{n}: the {tile} QSO's record {({k_: got.get(k_) for k_ in want})}, wanted {want}")
    out["record"] = want
    t1 = time.time()
    oa._end(o, r)
    if key_name is None:
        put = _c_until(lambda: [x for x in _c_http_since(r, t1, path) if "QRT" in (x.get("body") or "")], 30,
                       f"{n}: {tile}'s QRT in the sink")[0]
        out["qrt"] = f"{put['method']} {put['path']}"
        return out
    if _c_http_since(r, t1, path):
        raise Refused(f"{n}: a QRT posted to {tile}'s site with no key (nothing spotted there)")
    # the key from the web page: the site's own spot at the next Start
    keyval = f"BENCHKEY{tile}1"
    st, text = oa.http(r, f"/api/field/{key_name}", "POST", {"key": keyval})
    if st != 200 or not json.loads(text).get(f"{key_name}_key") or keyval in text or keyval in oa.http(r, "/api/field")[1]:
        raise Refused(f"{n}: the {tile} key set on the web: {st} {text[:120]} (Set, never sent back)")
    log2 = started("keyed", True)
    t2 = time.time()
    oa._end(o, r)
    qrt = _c_until(lambda: [x for x in _c_http_since(r, t2, path, "POST") if "QRT" in (x.get("body") or "")], 30,
                   f"{n}: {tile}'s QRT spot in the sink")[0]
    out["keyed_qrt"] = qrt["path"]
    out["log2"] = os.path.basename(log2)
    return out


def t_c_spot_sites(o):
    """WWBOTA, HOTA and WWFF on both, every spot into a sink on the radio (see the part's head; nothing public): the
    lists there (the web's counts, the helper's own default sites api.wwbota.org, cqhota.app, spots.wwff.co); WWBOTA's
    Start posts to its site with no account (call, reference, frequency, mode, Live; the DX clusters too), its End a
    QRT to the same spot (PUT); HOTA and WWFF with no key on the web page: the DX clusters only, said on Start and on a
    Spot press, no site posted; with the key set on the web page (Set, never sent back): Start posts to cqhota.app with
    X-Integration-Key / to the Spotline with X-API-Key, End its QRT; each QSO's MY_SIG/MY_SIG_INFO ours, SIG/SIG_INFO the
    other reference (park-to-park in WWFF); WWFF's list headed AREA. cluster.conf, hota.conf and wwff.conf put back,
    each GUI restarted without the test's addresses"""
    res = {}
    pids, restarted = {}, set()
    try:
        H.test_calls(o)
        refs = oa._refs(o.r[H.A])
        picks = {}
        for tile, t, pat in (("WWBOTA", "B", r"B/[A-Z0-9]{1,4}-\d{4}"), ("HOTA", "H", r"[A-Z0-9]{1,3}-H\d{4,5}"),
                             ("WWFF", "F", r"[A-Z0-9]{1,4}FF-\d{4,5}")):
            a, b = oa._ref_of(refs, t, pat)[0], oa._ref_of(refs, t, pat, skip=1)[0]
            if t == "B" and re.match(r"B/(S5|Z3)-", a):
                a, b = oa._ref_of(refs, t, pat, skip=2)[0], oa._ref_of(refs, t, pat, skip=3)[0]
            picks[tile] = (a, b)
        res["refs"] = picks
        with o.step("the lists on both (the web's counts) and the helper's own sites") as s:
            def lists(n, r):
                st, d = oa.http_json(r, "/api/field")
                c = (d or {}).get("refs") or {}
                key = {"B": "bunkers", "H": "hota", "F": "wwff"}      # the web names its counts
                if st != 200 or not all(int(c.get(key[k], 0) or 0) > 0 for k in key):
                    raise Refused(f"{n}: the web's reference counts {c} (Update list first)")
                srcs = oa.ssh(r, "grep -E '^(WWBOTA|HOTA|WWFF)_API' /usr/sbin/x6100-field; true")
                bad = [k for k, host in _C_SITE_DEFAULT.items() if host not in srcs]
                if bad:
                    raise Refused(f"{n}: the helper's sites {srcs!r}: not {[_C_SITE_DEFAULT[k] for k in bad]}")
                return {k: c.get(key[k]) for k in key}
            res["lists"] = oa.each(o, lists)
            s.confirm(str(res["lists"]))
        with o.step("a sink on each radio; its cluster at the sink; each GUI restarted with the helper's sites at the "
                    "sink (planned)") as s:
            for n, r in o.r.items():
                for p in _C_SITE_FILES:
                    oa.ssh(r, _c_keep_sh(p, "save"))
                pids[n] = _c_sink_on(r)
                _c_cluster_to_sink(r)
                oa.ssh(r, "rm -f /mnt/field/hota.conf /mnt/field/wwff.conf")
                restarted.add(n)
                oa.gui_restart(o, n, "Field Ops' spot sites at the test's sink", f"export {_C_SITE_ENV}")
                env = _c_gui_env(r)
                if f"X6100_WWBOTA_API=http://127.0.0.1:{_C_SINK_HTTP}" not in env or "X6100_HOTA_API" not in env \
                        or "X6100_WWFF_API" not in env:
                    raise Refused(f"{n}: the GUI runs without the sink's addresses ({env.strip()[:160]!r}): nothing "
                                  f"is started")
            for n, r in o.r.items():
                _c_until(lambda: (lambda x: x if x["server"] == f"127.0.0.1:{_C_SINK_TELNET}" and
                                       x["state"] == "connected" and "logged in" in x["text"].lower() else None)(_c_link(r)),
                              60, f"{n}: its cluster logged in at the sink")
                login = [x["line"] for x in _c_sink_log(r) if x.get("kind") == "dx"][:1]
                if login != [H.TEST_CALLS[n]]:
                    raise Refused(f"{n}: the sink's first line {login}, not the test call's login")
            s.confirm(f"sinks {pids}; clusters at the sink, logged in as the test calls")
        with oa.field_kept(o):
            oa._pos_forget(o)
            oa.align(o, 14285000, 2)
            oa._field_open(o)

            def body_wwbota(bd, hd, call, a, khz):
                if bd.get("call") != call or bd.get("spotter") != call or bd.get("comment") != a or \
                        bd.get("type") != "Live" or abs(float(bd.get("freq", 0)) * 1000 - khz) > 1:
                    raise Refused(f"WWBOTA's spot {bd}: not {call} {a} on {khz:.1f} kHz, Live")

            def body_hota(bd, hd, call, a, khz):
                if bd.get("activators") != [call] or bd.get("references") != [a] or \
                        abs(float(bd.get("freq_khz", 0)) - khz) > 1 or hd.get("x-integration-key") != "BENCHKEYHOTA1":
                    raise Refused(f"HOTA's spot {bd} (key {hd.get('x-integration-key')!r}): not {call} {a} {khz:.1f}")

            def body_wwff(bd, hd, call, a, khz):
                if bd.get("activator") != call or bd.get("reference") != a or \
                        abs(float(bd.get("frequency_khz", 0)) - khz) > 1 or hd.get("x-api-key") != "BENCHKEYWWFF1":
                    raise Refused(f"WWFF's spot {bd} (key {hd.get('x-api-key')!r}): not {call} {a} {khz:.1f}")
            for tile, sig, key_name, path, check in (("WWBOTA", "WWBOTA", None, "/wwbota/spots", body_wwbota),
                                                     ("HOTA", "HOTA", "hota", "/hota/spots", body_hota),
                                                     ("WWFF", "WWFF", "wwff", "/wwff/spots", body_wwff)):
                a, b = picks[tile]
                with o.step(f"{tile} on both: {a} started (its spots in the sink), a QSO with {b}, ended"
                            + ("" if key_name is None else "; again with the key set on the web")) as s:
                    def one(n, r, tile=tile, a=a, b=b, sig=sig, key_name=key_name, path=path, check=check):
                        out = _c_site_round(o, n, r, tile, a, b, sig, key_name, path, check)
                        oa._field_back(o, r)
                        return out
                    res[tile] = oa.each(o, one, wait=300)
                    s.confirm(str({n: {k: v for k, v in x.items() if k != "record"} for n, x in res[tile].items()}))
        return True, (f"WWBOTA posted to its site (no account) and the clusters, its QRT by PUT; HOTA and WWFF: the "
                      f"clusters only with no key (said), their sites with the web's key; MY_SIG/SIG in the records; "
                      f"AREA; all into the radios' own sinks: {res['refs']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n in sorted(restarted):
            r = o.r[n]
            try:
                oa.gui_restart(o, n, "Field Ops' spot sites back to their own (the files put back while stopped)",
                               "\n".join(_c_keep_sh(p, "back") for p in _C_SITE_FILES))
                if "X6100_WWBOTA_API" in _c_gui_env(r):
                    o.st.ev(f"{n}: its GUI still has the sink's addresses after the restart", "bad")
            except (Refused, OSError, subprocess.SubprocessError) as e:
                o.st.ev(f"{n}: not restarted without the sink's addresses: {e}", "bad")
        for n, r in o.r.items():
            try:
                for p in _C_SITE_FILES:
                    oa.ssh(r, _c_keep_sh(p, "back"))       # kept but not restarted (a refusal before): put back
                if n in pids:
                    _c_sink_off(r, pids[n])
            except (Refused, OSError, subprocess.SubprocessError) as e:
                o.st.ev(f"{n}: the sink or the files not all cleared: {e}", "bad")
        oa.home_both(o)


# ---- Field Ops: Test beacon's refusals ----

_C_BAND_ROW = {"160m": 0, "80m": 1, "60m": 2, "40m": 3, "30m": 4, "20m": 5, "17m": 6, "15m": 7, "12m": 8, "10m": 9,
               "6m": 10}


def _c_tb(o, r, band, pattern, f_want, secs=4.0):
    """BANDS' row band under the MFK, Test beacon pressed once: the refusal like pattern said, the dial on f_want, r not
    keyed by it. A press that listened instead (no refusal) waits for its 'not sent' before it is said: a second
    press then would send"""
    oc = _mod("orch_cable")
    _c_select_row(r, _C_BAND_ROW[band])
    t0 = time.time()
    k = oa._to_label(r, r"^Test\s*beacon", oa.FIELD_NAMES)
    oa.press(r, k, oa.FIELD_NAMES, rest=0.3)
    try:
        said = oa.wait_msg(r, t0, pattern, secs)
    except Refused as e:
        if any("Listen first" in m for m in oa.msgs_since(r, t0)):
            oa.wait_msg(r, t0, r"not sent", 16)
        raise Refused(f"{r.name}: {e}")
    time.sleep(0.8)
    if int(r.state.get("freq", 0)) != int(f_want):
        raise Refused(f"{r.name}: after {said!r} the dial reads {r.state.get('freq')}, not {f_want}")
    if oc.tx_spans(r, t0):
        raise Refused(f"{r.name} SENT after a refused Test beacon ({said!r})")
    return said


def t_c_beacon(o, s, l):
    """Field Ops' BANDS on both, one press of Test beacon each time (nothing sent: the press either refuses or only
    listens, and a listening press is waited out): in USB 'switch to CW first'; in CW with the dial locked, another
    band's row 'the frequency is locked'; split with VFO B on 40 m, 20 m's row 'it sends on 7.030 MHz (split or TX
    shift)'; a 10 m TX shift of -100 kHz from the web, 10 m's row 'it sends on 27.960 MHz'; South Korea's TX ranges,
    60 m's row and 7.250 on 40 m 'no TX on ...'; no data from the base (the remote's nodata hook); then on the sender
    alone at 0.1 W into the cable: while its keyer sends (the remote's cwsend) 'a CW message or beacon is on (MSG >
    CW)', while its PTT is down 'the radio is transmitting'. The dial back where it was after each, split, VFO B, the
    shift and the TX ranges put back as found"""
    S = o.r[s]
    oc = _mod("orch_cable")
    otr = _mod("orch_tx_rules")
    res = {}
    names = oa.FIELD_NAMES
    vfo_b0, ranges0, shift_bands = {}, {}, {}
    hook = None

    def both(fn, wait=60):
        o.changing += 1
        try:
            return oa.each(o, fn, wait=wait)
        finally:
            o.changing -= 1
    try:
        with oa.field_kept(o):
            oc.ensure_alike(o, 14200000, 2)
            oa._field_open(o)
            both(lambda n, r: oa._field_tile(o, r, "BANDS"))
            with o.step("USB 14.200 on both: 20 m's row 'switch to CW first'") as st:
                res["usb"] = both(lambda n, r: _c_tb(o, r, "20m", r"Test beacon: switch to CW first", 14200000))
                st.confirm(str(res["usb"]))
            oc.ensure_alike(o, 14040000, 4)
            with o.step("CW 14.040, the dial locked on both: 40 m's row 'the frequency is locked'") as st:
                def locked(n, r):
                    r.send("set lock 1")
                    r.wait("locked", lambda: r.state.get("ulock") == 1 or r.state.get("lock") == 1, 4)
                    try:
                        return _c_tb(o, r, "40m", r"Test beacon on 40m: the frequency is locked", 14040000)
                    finally:
                        r.send("set lock 0")
                        r.wait("unlocked", lambda: not r.state.get("ulock"), 4)
                res["locked"] = both(locked)
                st.confirm(str(res["locked"]))
            with o.step("split on both with VFO B on 7.030 CW: 20 m's row 'it sends on 7.030 MHz (split or TX "
                        "shift)'") as st:
                o.both({"vfo": 1})
                vfo_b0 = {n: (int(r.state.get("freq", 0)), int(r.state.get("mode", 2))) for n, r in o.r.items()}
                o.both({"freq": 7030000, "mode": 4})
                o.both({"vfo": 0})
                o.both({"split": 1})
                bad = {n: (r.state.get("freq"), r.state.get("txf")) for n, r in o.r.items()
                       if int(r.state.get("txf") or 0) != 7030000 or int(r.state.get("freq", 0)) != 14040000}
                if bad:
                    raise Refused(f"split not as set (freq, TX freq): {bad}")
                res["split"] = both(lambda n, r: _c_tb(o, r, "20m", r"Test beacon on 20m: it sends on 7\.030 MHz "
                                                                    r"\(split or TX shift\)", 14040000))
                o.both({"split": 0})
                st.confirm(str(res["split"]))
            with o.step("10 m's TX shift -100 kHz from the web on both, CW 28.060: 10 m's row 'it sends on 27.960 "
                        "MHz'") as st:
                for n, r in o.r.items():
                    b = otr._band_at(r, 28060000)
                    if not b or (b.get("params") or {}).get("tx_shift") or (b.get("params") or {}).get("split"):
                        raise Refused(f"{n}: 10 m's band {b and b.get('name')} has a TX shift or split as found: left "
                                      f"alone")
                    stc, text = otr._shift_post(r, b, -100000)
                    if stc != 200:
                        raise Refused(f"{n}: the web took no shift: HTTP {stc} {text[:120]}")
                    shift_bands[n] = b
                oc.ensure_alike(o, 28060000, 4)
                _c_until(lambda: all(int(r.state.get("txf") or 0) == 27960000 for r in o.r.values()), 4,
                         "the shift's TX frequency 27.960 on both")
                res["shift"] = both(lambda n, r: _c_tb(o, r, "10m", r"Test beacon on 10m: it sends on 27\.960 MHz "
                                                                    r"\(split or TX shift\)", 28060000))
                # out of the band first (its settings written as the radio leaves it), then the shift 0 from the web
                oc.ensure_alike(o, 14040000, 4)
                time.sleep(3.0)
                for n in list(shift_bands):
                    stc, text = otr._shift_post(o.r[n], shift_bands[n], 0)
                    if stc != 200:
                        raise Refused(f"{n}: the shift not put back to 0: HTTP {stc} {text[:120]}")
                    shift_bands.pop(n)
                st.confirm(str(res["shift"]))
            with o.step("South Korea's TX ranges on both: 60 m's row from 14.040 and 40 m's on 7.250: 'no TX on'") as st:
                oc.ensure_alike(o, 14040000, 4)
                for n, r in o.r.items():
                    ranges0[n] = str(oa.cfg(r, "tx_ranges"))
                    old, now = bench.cfg_set(r, "tx_ranges", 1)
                    if str(now) != "1":
                        raise Refused(f"{n}: tx_ranges reads {now!r} after asking 1")
                res["kr60"] = both(lambda n, r: _c_tb(o, r, "60m", r"Test beacon on 60m: no TX on", 14040000))
                oc.ensure_alike(o, 7250000, 4)
                res["kr40"] = both(lambda n, r: _c_tb(o, r, "40m", r"Test beacon on 40m: no TX on 7\.250", 7250000))
                otr._ranges_back(o, ranges0)
                ranges0 = {}
                st.confirm(f"{res['kr60']} {res['kr40']}")
            oc.ensure_alike(o, 14040000, 4)
            with o.step("no data from the base on both (the remote's 'nodata 1', then 0): 20 m's row 'no data from "
                        "the base'") as st:
                def nodata(n, r):
                    r.send("nodata 1")
                    try:
                        return _c_tb(o, r, "20m", r"Test beacon on 20m: no data from the base", 14040000, secs=3)
                    except Refused as e:
                        return f"none ({e})"
                    finally:
                        r.send("nodata 0")
                got = both(nodata)
                if any(str(v).startswith("none") for v in got.values()):
                    hook = (f"needs a GUI hook: the remote's 'nodata 1|0' (radio_no_data() true while it is set), "
                            f"the base's silence otherwise unmade: {got}")
                    o.st.ev(hook, "bad")
                res["nodata"] = got
                st.confirm(str(got))
            with o.step(f"{s} keyed at 0.1 W into the cable ({l} listening): its keyer sending, then its PTT down: "
                        f"'a CW message or beacon is on', 'the radio is transmitting'") as st:
                with oc.cfg_kept(S, {"key_speed": oc.CW_WPM_FAST}), \
                        oc.session(o, "field-whole-beacon-refusals", [s], 14040000) as watch:
                    oc.role(o, s)
                    _c_select_row(S, _C_BAND_ROW["20m"])
                    k = oa._to_label(S, r"^Test\s*beacon", names)
                    t0 = time.time()
                    S.send("cwsend TEST TEST TEST")
                    S.wait("the keyer on the air", lambda: S.tx or watch.why, 4)
                    oa.press(S, k, names, rest=0.2)
                    res["keyer"] = oa.wait_msg(S, t0, r"Test beacon: a CW message or beacon is on \(MSG > CW\)", 3)
                    S.wait("the keyer's send over", lambda: not S.tx or watch.why, 15)
                    time.sleep(1.5)
                    hold = int(time.time())
                    S.send(f"key PTT 1 {hold}")
                    S.wait("the PTT on the air", lambda: S.tx or watch.why, 4)
                    t1 = time.time()
                    try:
                        oa.press(S, k, names, rest=0.2)
                        res["ptt"] = oa.wait_msg(S, t1, r"Test beacon: the radio is transmitting", 3)
                    finally:
                        S.send("key PTT 0")
                    S.wait("off the air", lambda: not S.tx, 4)
                    if int(S.state.get("freq", 0)) != 14040000:
                        raise Refused(f"{s}: the dial moved to {S.state.get('freq')}")
                st.confirm(f"{res['keyer']!r}; {res['ptt']!r}")
            both(lambda n, r: oa._field_back(o, r))
        if hook:
            return False, f"every other refusal said and nothing sent ({res}); {hook}", res
        return True, (f"Test beacon refused with its reason on both, nothing sent: {res['usb'][H.A]!r}, "
                      f"{res['locked'][H.A]!r}, {res['split'][H.A]!r}, {res['shift'][H.A]!r}, {res['kr60'][H.A]!r}, "
                      f"{res['kr40'][H.A]!r}, {res['nodata'][H.A]!r}; on {s}: {res['keyer']!r}, {res['ptt']!r}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            o.both({"split": 0})
            if vfo_b0:
                o.both({"vfo": 1})
                f, m = vfo_b0[H.A]
                o.both({"freq": f, "mode": m})
                o.both({"vfo": 0})
        except Refused as e:
            o.st.ev(f"split / VFO B not put back: {e}", "bad")
        if shift_bands:
            try:
                oc.ensure_alike(o, 14040000, 4)
                time.sleep(3.0)
                for n, b in shift_bands.items():
                    otr._shift_post(o.r[n], b, 0)
            except Refused as e:
                o.st.ev(f"10 m's TX shift not put back: {e}", "bad")
        if ranges0:
            otr._ranges_back(o, ranges0)
        oa.home_both(o)


# ---- the first-start guide ----

_C_FS = ("First start",)
_C_FS_F2 = {"Language": 1, "Networks": 3, "Callsign": 4, "Country": 5, "Time zone": 6}
_C_TZ = "/mnt/tz.conf"
_C_FRANCE_TZ = "CET-1CEST,M3.5.0,M10.5.0/3"     # countries_data.inc's FR; clock.c's "Europe/Rome (CET/CEST)"
_C_TIME_SYNC = "/var/run/time-sync"
_C_ADJ_FILE = "/tmp/bench_adjtimex.py"
# The kernel clock's status read, its STA_UNSYNC bit set ("unsync") or a status written back ("set N"), the time
# itself never touched; prints the status as it was (struct timex on 32-bit ARM: status at offset 20, ADJ_STATUS 0x10)
_C_ADJ_PY = '''import ctypes, struct, sys
libc = ctypes.CDLL(None)
b = ctypes.create_string_buffer(256)
libc.adjtimex(b)
s0 = struct.unpack_from("<i", b.raw, 20)[0]
if sys.argv[1] in ("unsync", "set"):
    new = s0 | 0x40 if sys.argv[1] == "unsync" else int(sys.argv[2])
    c = ctypes.create_string_buffer(256)
    struct.pack_into("<I", c, 0, 0x10)
    struct.pack_into("<i", c, 20, new)
    libc.adjtimex(c)
print(s0)
'''

# LVGL's keyboard (lv_keyboard.c's default maps): the on-screen keys the MFK walks, in their order
_C_UC = (["1#"] + list("QWERTYUIOP") + ["BS", "abc"] + list("ASDFGHJKL") + ["NL", "_", "-"] + list("ZXCVBNM")
         + [".", ",", ":", "KB", "LEFT", " ", "RIGHT", "OK"])
_C_LC = (["1#"] + list("qwertyuiop") + ["BS", "ABC"] + list("asdfghjkl") + ["NL", "_", "-"] + list("zxcvbnm")
         + [".", ",", ":", "KB", "LEFT", " ", "RIGHT", "OK"])
_C_SP = (list("1234567890") + ["BS", "abc"] + list("+&/*=%!?#<>")
         + ["\\", "@", "$", "(", ")", "{", "}", "[", "]", ";", "\"", "'"] + ["KB", "LEFT", " ", "RIGHT", "OK"])
_C_MAPS = {"UC": _C_UC, "LC": _C_LC, "SP": _C_SP}
_C_SWITCH = {("UC", "1#"): "SP", ("UC", "abc"): "LC", ("LC", "1#"): "SP", ("LC", "ABC"): "UC", ("SP", "abc"): "LC"}
_C_TOWARD = {"UC": {"SP": "1#", "LC": "abc"}, "LC": {"SP": "1#", "UC": "ABC"}, "SP": {"LC": "abc", "UC": "abc"}}


def _c_kbd_plan(text, fold=False, bs=0):
    """The MFK's turns and presses that type text on the on-screen keyboard and press its OK: [("turn", n) |
    ("press", key)]. It opens with no key chosen or the first one: one step left lands on the last (OK) either way
    (lv_btnmatrix.c), the walk counts from there; a key pressed stays chosen, across a map's change too. fold: a letter
    in either case (the callsign's entry takes lowercase as capitals); bs: backspaces first"""
    n = len(_C_UC)
    plan, cur, sel = [("turn", -1)], "UC", n - 1

    def press(key, times=1):
        nonlocal cur, sel
        idx = _C_MAPS[cur].index(key)
        d = (idx - sel) % n
        d = d - n if d > n // 2 else d
        if d:
            plan.append(("turn", d))
        sel = idx
        plan.extend([("press", key)] * times)
        cur = _C_SWITCH.get((cur, key), cur)
    if bs:
        press("BS", bs)
    for ch in text:
        cands = [ch] + ([ch.swapcase()] if fold and ch.isalpha() else [])
        for _ in range(3):
            hit = next((c for c in cands if c in _C_MAPS[cur]), None)
            if hit:
                press(hit)
                break
            want = "SP" if not ch.isalpha() else "LC" if (ch.islower() or (fold and cur == "SP")) else "UC"
            press(_C_TOWARD[cur][want])
        else:
            raise Refused(f"no on-screen key for {ch!r}")
    press("OK")
    return plan


def _c_kbd_type(r, text, fold=False, bs=0):
    """text typed on the open text window by the MFK walking the on-screen keys (a press each), OK pressed; with a
    keyboard plugged in (no on-screen keys: the text box has the focus) the remote's type instead. How it was typed"""
    f = _c_focus(r)
    if f.get("kind") == "textarea":
        r.send(f"type {text}")
        time.sleep(1.0)
        return "a keyboard plugged in: the remote's type"
    for op, v in _c_kbd_plan(text, fold, bs):
        if op == "turn":
            oa.turn(r, "mfk", v, _C_FS, rest=0.3)
        else:
            oa.press(r, "MFK", _C_FS, rest=0.4)
    time.sleep(0.8)
    return "the on-screen keys"


def _c_fs_step(r):
    """The guide's step by its buttons: 1-6, 7 the summary, None not the guide"""
    t = _c_flat_keys(r)
    if t[4] == "Done":
        return 7
    if t[1] in _C_FS_F2:
        return _C_FS_F2[t[1]]
    if t[0] == "Back" and t[4] == "Next":
        return 2
    return None


def _c_fs_go(r, label, want):
    oa.press_label(r, rf"^{label}$", _C_FS, rest=1.0)
    return _c_until(lambda: _c_fs_step(r) == want, 4, f"{r.name}: {label} to step {want} ({_c_flat_keys(r)})")


def _c_fs_open(o, n, r, why, home=False):
    """The guide on n's screen: the callsign blank, first_start_done 0, written to params.db, the GUI restarted
    (planned) from the classic screen, or home: from the Sentry (the home screen, its place kept for the start: the
    start that never showed the guide up to 12-05), the guide up by itself, no Sentry under it"""
    oc = _mod("orch_cable")
    r.send("cfg callsign ")
    oa.wait_cfg(r, "the callsign blank", lambda v: not v.strip(), "callsign", 6)
    bench.cfg_set(r, "first_start_done", 0)
    o.changing += 1
    try:
        if home:
            bench.open_page(r, "A")
        else:
            oc.classic(r)
    finally:
        o.changing -= 1
    time.sleep(bench.DB_SETTLE_S)
    # the place the GUI keeps for its next start (gui_state.c, written 2 s after a change): the main screen, or the
    # Sentry not paused (its place written before the restart: a restart back to the main screen keeps the main
    # screen, the Sentry not over it after the guide either)
    def kept():
        t = oa.ssh(r, "grep -E '^(place|paused)=' /mnt/gui_state.conf 2>/dev/null; true")
        return ("place=1" in t and "paused=1" not in t) if home else ("place=" not in t or "place=3" in t)
    _c_until(kept, 8, f"{n}: the GUI's kept place {'the Sentry' if home else 'the main screen'} "
                      f"(/mnt/gui_state.conf)")
    oa.gui_restart(o, n, why)
    try:
        r.wait("the guide", lambda: oa.win(r) == "First start", 15)
    except Refused as e:
        said = oa.ssh(r, "grep -E 'First start|gui state' /tmp/x6100_log.txt 2>/dev/null | tail -4; true")
        raise Refused(f"{e} (the GUI's log: {' | '.join(x.strip()[-110:] for x in said.splitlines())})")
    _c_until(lambda: _c_fs_step(r) == 1, 5, f"{n}: the guide on its step 1")
    if r.state.get("pg"):
        # the start opens no Sentry under the guide (up to 12-05 it did, and the guide never came by itself)
        raise Refused(f"{n}: the Sentry open under the guide (page {r.state.get('pg')!r})")


def _c_zones():
    """clock.c's clock_zones: [(label, posix)] in their order (the guide's Time zone list)"""
    src = open(os.path.join(os.path.dirname(oa.HERE), os.pardir, "src", "clock.c")).read()
    body = src.split("clock_zones[] = {", 1)[1].split("};", 1)[0]
    return re.findall(r'\{\s*"([^"]+)",\s*"([^"]+)"\s*\}', body)


def _c_hm_rx(hm):
    """'HH:MM' as a regex for the guide's OCR text, each digit or what the pixel font is read as (its slashed zero as 8
    or 9 too: '09:01 UTC' read '89:81 UTC' on both radios, 12-05)"""
    out = []
    for ch in hm:
        alike = oa.LOOKALIKE.get(ch, ch) + ("89" if ch == "0" else "")
        out.append(f"[{re.escape(alike)}]" if ch.isdigit() else r"\s?[:.;,]\s?")
    return "".join(out)


def _c_clock_ok(txt, zone, at):
    """The Clock step's two lines read: its UTC line 'HH:MM UTC' and its clock 'HH:MM:SS' in zone (an IANA name, or
    UTC), each within a minute of at (this computer's clock when the picture was taken). (ok, what was looked for)"""
    flat = " ".join(txt.split())
    tz = datetime.timezone.utc if zone == "UTC" else zoneinfo.ZoneInfo(zone)
    utc_ok = loc_ok = False
    looked = []
    for dm in (-1, 0, 1):
        t = datetime.datetime.fromtimestamp(at, datetime.timezone.utc) + datetime.timedelta(minutes=dm)
        u = t.strftime("%H:%M")
        lt = t.astimezone(tz)
        loc = [lt.strftime("%H:%M"), f"{(lt.hour % 12) or 12}:{lt.minute:02d}"]
        looked.append((u, loc[0]))
        utc_ok |= bool(re.search(_c_hm_rx(u) + r"\s*U\s?T\s?C", flat, re.I))
        loc_ok |= any(re.search(r"(?<![\w@])" + _c_hm_rx(x) + r"\s?[:.;,]\s?\S\S", flat) for x in loc)
    return utc_ok and loc_ok, looked


def _c_tz(r):
    return oa.ssh(r, f"cat {_C_TZ} 2>/dev/null; true").strip()


def _c_list_walk(r, want, order=None, secs=60):
    """The open list (F2: the MFK in it) moved to its line want, order its lines (None: up to the top): steps 90 ms
    apart, ten a turn, the highlighted line (focus?) read after each turn. An open list moves one line a read of the
    MFK (mfk_device.c: the detents of a fast turn read together would jump down it), so one 'knob mfk -40' moved it a
    single line: tz.conf stayed Rome's after choosing UTC (12-05)"""
    end, last, still = time.time() + secs, None, 0
    while time.time() < end:
        d = _c_focus(r)
        txt = d.get("text")
        if d.get("kind") != "dropdown" or (order and txt not in order):
            raise Refused(f"{r.name}: the MFK on {d.get('kind')!r} reading {txt!r}, not the open list's line")
        if txt == want:
            return d
        still = still + 1 if txt == last else 0
        if still >= 2:
            raise Refused(f"{r.name}: the list stays on {txt!r} under the MFK, not reaching {want!r}")
        last = txt
        n = max(-10, min(10, order.index(want) - order.index(txt))) if order else -10
        oa.guard(r, _C_FS, f"knob mfk {n} 90")
        r.take_control()
        r.send(f"knob mfk {n} 90")
        time.sleep(0.4)
    raise Refused(f"{r.name}: the list not on {want!r} within {secs} s (last {last!r})")


def _c_zone_pick(r, zones, label):
    """The Clock step's Time zone (F2: its list open, the MFK in it) set to label: tz.conf and the list's own text"""
    idx, posix = next((i, z[1]) for i, z in enumerate(zones) if z[0] == label)
    oa.press_label(r, r"^Time zone$", _C_FS, rest=1.0)
    _c_list_walk(r, label, [z[0] for z in zones])
    oa.press(r, "MFK", _C_FS, rest=1.2)
    _c_until(lambda: _c_tz(r) == posix, 5, f"{r.name}: tz.conf {posix!r} after choosing {label}")
    _c_focus_until(r, lambda d: d.get("text") == label, 4, f"the zone list reading {label!r}")
    return posix


def _c_shot_text(o, r, label):
    """The guide's picture and its text: the window, its controls' side stretched, and the rows' names alone (drawn
    dim, text_dim: 'From the callsign' was not read in the window nor beside the controls, 12-04)"""
    p, txt = oa.popup_text(o, r, label, box=oa.WINDOW_BOX)
    return p, (txt + "\n" + oa.ocr(p, box=(200, 110, 795, 420), psm=6, stretch=True) + "\n" +
               oa.ocr(p, box=(0, 110, 215, 420), psm=6, stretch=True))


def _c_utc_log(o, r):
    """A QSO into the day's log by the remote's log (as the CW keyboard logs one) while the zone is not UTC: its file
    and QSO_DATE/TIME_ON in UTC (within 2 minutes of this computer's UTC). The day's log put back byte for byte"""
    if oa._fstate(r).get("active") == "1":
        raise Refused(f"{r.name}: a Field Ops activation is running: the day's log left alone")
    now = datetime.datetime.now(datetime.timezone.utc)
    path = f"/mnt/field/logs/{now.strftime('%Y%m%d')}.adi"
    with _c_kept(r, path):
        r.send("log Q9TST|599|599|BENCH UTC")
        rec = _c_until(lambda: [x for x in oa._adif(r, path) if x.get("CALL") == "Q9TST"], 6,
                       f"{r.name}: the QSO in {path}")[-1]
    when = datetime.datetime.strptime(rec.get("QSO_DATE", "") + rec.get("TIME_ON", "")[:4], "%Y%m%d%H%M").replace(
        tzinfo=datetime.timezone.utc)
    if abs((when - now).total_seconds()) > 150:
        raise Refused(f"{r.name}: the QSO logged {rec.get('QSO_DATE')} {rec.get('TIME_ON')} in {path}, UTC is "
                      f"{now:%Y%m%d %H%M}: the log is not in UTC")
    return f"{os.path.basename(path)} {rec.get('TIME_ON')}"


def _c_manual_fields(o, r):
    """Nothing keeps the clock for a moment (the kernel's STA_UNSYNC set, /var/run/time-sync aside, no GPS): the step
    says 'Not set by NTP or a GPS' and shows its Date, time fields; the status and the file put back: 'Set by NTP'"""
    bench.ssh(r.host, f"cat > {_C_ADJ_FILE}", input=_C_ADJ_PY)
    s0 = None
    try:
        s0 = int(oa.ssh(r, f"python3 {_C_ADJ_FILE} unsync").strip())
        oa.ssh(r, f"[ -e {_C_TIME_SYNC} ] && mv {_C_TIME_SYNC} {_C_TIME_SYNC}.bench; true")
        txt = _c_until(lambda: (lambda t: t if oa.ocr_has(t, "Not set by NTP") and oa.ocr_has(t, "Date") else None)(
            _c_shot_text(o, r, "first start clock not set")[1]), 8, f"{r.name}: the step's manual date and time")
        return " ".join(txt.split())[:100]
    finally:
        if s0 is not None:
            oa.ssh(r, f"python3 {_C_ADJ_FILE} set {s0}")
        oa.ssh(r, f"[ -e {_C_TIME_SYNC}.bench ] && mv {_C_TIME_SYNC}.bench {_C_TIME_SYNC}; rm -f {_C_ADJ_FILE}; true")


def _c_fs_keep(o):
    keep = {}
    lang_q = "sqlite3 -readonly /mnt/params.db \"select val from params where name='language'\" || true"
    for n, r in o.r.items():
        lang = oa.ssh(r, lang_q).strip()
        if lang not in ("", "en"):
            raise Refused(f"{n}: its language is {lang!r}, not English: the guide's words would differ, left alone")
        keep[n] = {k: oa.cfg(r, k) for k in ("callsign", "qth", "country", "first_start_done")}
    return keep


def _c_fs_put_back(o, keep):
    for n, r in o.r.items():
        if n not in keep:
            continue
        try:
            if oa.win(r) == "First start":
                r.send("close")
                time.sleep(1.0)
            for k in ("callsign", "qth", "country"):
                if str(oa.cfg(r, k)).strip() != str(keep[n][k]).strip():
                    if not str(keep[n][k]).strip():
                        r.send(f"cfg {k} ")
                    else:
                        bench.cfg_set(r, k, keep[n][k])
            bench.cfg_set(r, "first_start_done", keep[n]["first_start_done"] or 1)
            _c_fs_saved(r, keep[n])
        except (Refused, OSError, subprocess.SubprocessError) as e:
            o.st.ev(f"{n}: the first-start settings not all put back: {e}", "bad")


def _c_fs_saved(r, kept, wait=15.0):
    """params.db holding the callsign, locator and country put back. The GUI saves params 3 s after a change
    (params/common.c PARAMS_SAVE_TIMEOUT): the time zone's restart 2 s after the put-back dropped them, and the
    walk's F/Q1TST stayed the X6100's call, seen by the next run as the one to keep (2026-12-05)"""
    q = ("sqlite3 -readonly /mnt/params.db \"select name||'='||val from params where name in "
         "('callsign','qth','country')\" || true")
    t0 = time.time()
    while True:
        rows = dict(x.split("=", 1) for x in oa.ssh(r, q).splitlines() if "=" in x)
        off = [k for k in ("callsign", "qth", "country") if rows.get(k, "").strip() != str(kept[k] or "").strip()]
        if not off:
            return
        if time.time() - t0 > wait:
            raise Refused(f"params.db not saved within {wait:.0f} s: {', '.join(off)}")
        time.sleep(1.0)


def t_c_first_start(o):
    """The first-start guide on both, its six steps and its ways out (each GUI restarted, planned, with the callsign
    blank, from the classic screen, the walk's from the Sentry, the home screen; the guide opened by itself each time,
    no Sentry under it):
      - walk: step 1 of 6 (its counter), Next and Back (F1 Back on step 2, none on 1), the keyboard step Skipped; on
        Callsign and locator the MFK moves between the two (focus?); the callsign typed by the MFK on the on-screen
        keys (a test call with France's prefix, F/Q1TST, read back by cfg?), the locator typed twice (another
        subsquare, then the radio's own); Country: 'From the callsign' offers France (cty.dat), its band plan line;
        taken: the country FR, the list in English ('France') and, no zone chosen (tz.conf away), the zone France's
        (tz.conf, Europe/Rome on the Clock step, 'From the country'); the Clock step: 'Set by NTP', its UTC line and
        clock against this computer's; a zone chosen by hand (UTC) is kept when the country is chosen again; New York:
        its clock 5 h behind UTC, a QSO logged meanwhile still in UTC; nothing keeping the clock (STA_UNSYNC a moment):
        'Not set by NTP or a GPS' and the date and time fields; the summary: Skipped, the station, France and its
        region, Set by NTP, New_York, the web address; Done: first_start_done 1, no 'runs it again' note, then the
        Sentry when it is the home screen (none under the guide at the start: up to 12-05 it was, and the guide never
        came by itself);
      - GEN leaves it (first_start_done 1, 'Settings > General > STATION runs the guide again'), and a restart with
        the callsign still blank does not bring it back; another app (Bands) leaves it the same way;
      - ESC asks 'Skip the guide?', a second ESC after 4 s asks again, one within 4 s skips (done, the note): the
        radios have no ESC key, VOL's press is ESC in a window only with speech on (front_keys.c), so a radio whose
        image has no speech engine gets a keyboard's ESC (the remote's 'key ESC', as a USB or Bluetooth keyboard's).
    The callsign, locator, country, first_start_done, speech and the zone (tz.conf, read again at the next start) put
    back as found"""
    res = {}
    keep = {}
    tz_kept = False
    links = {}
    try:
        # the cluster link off while the test call is the station's: no login to a public node under F/Q1TST
        wi = _b_wi()
        for n, r in o.r.items():
            links[n] = wi.cl_state(r) or {}
            wi._web(r, "/api/cluster/link", "POST", {"enabled": False, "login": links[n].get("login", "")})
        keep = _c_fs_keep(o)
        zones = _c_zones()
        for r in o.r.values():
            oa.ssh(r, _c_keep_sh(_C_TZ, "save"))
        tz_kept = True
        with o.step("the guide opened on both: callsign and country blank, no zone chosen (tz.conf aside)") as s:
            for n, r in o.r.items():
                r.send("cfg country ")
                oa.wait_cfg(r, "the country blank", lambda v: not v.strip(), "country", 6)
                oa.ssh(r, f"rm -f {_C_TZ}")
                _c_fs_open(o, n, r, "the first-start guide: its walk", home=True)
            s.confirm("the guide on step 1 on both")

        def walk(n, r):
            out = {}
            qth = str(keep[n]["qth"]).strip()
            call = "F/" + H.TEST_CALLS[n]
            txt = _c_shot_text(o, r, "first start step 1")[1]
            out["counter"] = bool(re.search(r"[1Il|]\s*/\s*[6Gb]", txt))
            if not out["counter"] or not oa.ocr_has(txt, "FIRST START"):
                raise Refused(f"{n}: step 1 without 'FIRST START 1 / 6' ({' '.join(txt.split())[:120]!r})")
            if _c_flat_keys(r)[0]:
                raise Refused(f"{n}: step 1 has a Back ({_c_flat_keys(r)})")
            _c_fs_go(r, "Next", 2)
            if _c_flat_keys(r)[0] != "Back":
                raise Refused(f"{n}: step 2 without Back ({_c_flat_keys(r)})")
            _c_fs_go(r, "Back", 1)
            _c_fs_go(r, "Next", 2)
            _c_fs_go(r, "Skip", 3)
            _c_fs_go(r, "Next", 4)
            # the MFK between the step's controls
            _c_focus_until(r, lambda d: d.get("kind") == "button" and d.get("text") == "-", 4, "Callsign's '-'")
            oa.turn(r, "mfk", 1, _C_FS, rest=0.6)
            _c_focus_until(r, lambda d: d.get("text") == qth, 4, f"Locator's {qth!r}")
            oa.turn(r, "mfk", -1, _C_FS, rest=0.6)
            _c_focus_until(r, lambda d: d.get("text") == "-", 4, "Callsign's '-' again")
            out["mfk"] = "Callsign <-> Locator"
            # the callsign by the on-screen keys
            oa.press_label(r, r"^Callsign$", _C_FS, rest=1.2)
            out["typed_by"] = _c_kbd_type(r, call, fold=True)
            oa.wait_cfg(r, f"the callsign {call}", lambda v: v.strip() == call, "callsign", 6)
            _c_focus_until(r, lambda d: d.get("text") == call, 4, f"the Callsign row reading {call}")
            # the locator twice: another subsquare, then the radio's own
            other = qth[:4] + ("aa" if qth[4:6].lower() != "aa" else "bb")
            for loc in (other, qth):
                oa.press_label(r, r"^Locator$", _C_FS, rest=1.2)
                _c_kbd_type(r, loc, bs=8)
                oa.wait_cfg(r, f"the locator {loc}", lambda v, loc=loc: v.strip() == loc, "qth", 6)
            out["locator"] = f"{other} then {qth}"
            time.sleep(bench.DB_SETTLE_S)
            db = oa.ssh(r, "sqlite3 -readonly /mnt/params.db \"select name, val from params where name in "
                           "('callsign', 'qth')\"")
            if f"callsign|{call}" not in db or f"qth|{qth}" not in db:
                raise Refused(f"{n}: params.db reads {db!r}, not {call} and {qth}")
            # Country: from the callsign
            _c_fs_go(r, "Next", 5)
            d = _c_focus_until(r, lambda d: d.get("kind") == "button" and str(d.get("text", "")).startswith("Use "),
                               10, "'From the callsign: Use ...'")
            out["suggest"] = d["text"]
            txt = _c_shot_text(o, r, "first start country")[1]
            # the button's own words on the screen too: up to v0.3.12.49 the focused button's label stayed amber on
            # the amber focus, unseen (focus? read 'Use France' all the same, 12-04)
            if d["text"] != "Use France" or not oa.ocr_has(txt, "From the callsign") or not oa.ocr_has(txt, "Use France"):
                raise Refused(f"{n}: the callsign {call}'s offer {d['text']!r}, the screen "
                              f"{'with' if oa.ocr_has(txt, 'From the callsign') else 'without'} 'From the callsign', "
                              f"{'with' if oa.ocr_has(txt, 'Use France') else 'without'} 'Use France' "
                              f"({' '.join(txt.split())[:120]!r})")
            region = str(oa.cfg(r, "band_region"))
            if not re.search(r"Band\s*plan", txt, re.I) or not re.search(r"Region\s*[1-3]", txt) or \
                    (region == "0" and not (oa.ocr_has(txt, "Auto") and oa.ocr_has(txt, "locator", qth[:4]))):
                raise Refused(f"{n}: the band plan line (band_region {region}) reads {' '.join(txt.split())[:160]!r}")
            oa.press(r, "MFK", _C_FS, rest=1.5)
            oa.wait_cfg(r, "the country France", lambda v: v.strip().upper() == "FR", "country", 5)
            _c_focus_until(r, lambda d: d.get("kind") == "dropdown" and d.get("text") == "France", 4,
                           "the country list reading 'France'")
            if _c_tz(r) != _C_FRANCE_TZ:
                raise Refused(f"{n}: France taken with no zone chosen: tz.conf reads {_c_tz(r)!r}, not France's")
            # Clock: France's zone, by NTP, its two lines
            _c_fs_go(r, "Next", 6)
            _c_focus_until(r, lambda d: d.get("text") == "Europe/Rome (CET/CEST)", 4, "the zone from the country")
            t_at = time.time()
            txt = _c_shot_text(o, r, "first start clock rome")[1]
            ok, looked = _c_clock_ok(txt, "Europe/Rome", t_at)
            if not oa.ocr_has(txt, "From the country") or not oa.ocr_has(txt, "Set by NTP") or not ok:
                raise Refused(f"{n}: the Clock step (Rome, by NTP, {looked}) reads {' '.join(txt.split())[:200]!r}")
            # a zone chosen by hand stays when the country is chosen again
            _c_zone_pick(r, zones, "UTC")
            t_at = time.time()
            ok, looked = _c_clock_ok(_c_shot_text(o, r, "first start clock utc")[1], "UTC", t_at)
            if not ok:
                raise Refused(f"{n}: UTC chosen, the clock not read as UTC ({looked})")
            _c_fs_go(r, "Back", 5)
            oa.press_label(r, r"^Country$", _C_FS, rest=1.0)
            _c_list_walk(r, "-")
            oa.press(r, "MFK", _C_FS, rest=1.5)
            oa.wait_cfg(r, "the country none", lambda v: not v.strip(), "country", 5)
            _c_focus_until(r, lambda d: d.get("text") == "Use France", 6, "'Use France' again")
            oa.press(r, "MFK", _C_FS, rest=1.5)
            oa.wait_cfg(r, "France again", lambda v: v.strip().upper() == "FR", "country", 5)
            if _c_tz(r) != "UTC0":
                raise Refused(f"{n}: a zone chosen by hand (UTC), then France: tz.conf reads {_c_tz(r)!r}")
            out["zone_kept"] = "UTC0"
            # New York: the clock follows it, the logs stay UTC
            _c_fs_go(r, "Next", 6)
            _c_zone_pick(r, zones, "America/New_York (EST/EDT)")
            t_at = time.time()
            ok, looked = _c_clock_ok(_c_shot_text(o, r, "first start clock new york")[1], "America/New_York", t_at)
            if not ok:
                raise Refused(f"{n}: New York chosen, the clock not read 5 h (EST) behind UTC ({looked})")
            out["utc_log"] = _c_utc_log(o, r)
            out["manual"] = _c_manual_fields(o, r)
            _c_until(lambda: oa.ocr_has(_c_shot_text(o, r, "first start clock ntp again")[1], "Set by NTP"), 8,
                     f"{n}: 'Set by NTP' again")
            # the summary
            _c_fs_go(r, "Next", 7)
            p, txt = _c_shot_text(o, r, "first start summary")
            want = ["France", "Region", "Set by NTP", "New_York", "locator"]
            missing = [w for w in want if not oa.ocr_has(txt, w)]
            if not oa._call_read(txt, H.TEST_CALLS[n]):
                missing.append(call)
            if not (oa.ocr_has(txt, "Skipped") or oa.ocr_has(txt, "Bluetooth")):
                missing.append("Skipped (Keyboard)")
            if not re.search(r"x6\w{3}\s*\.\s*local", txt, re.I):
                missing.append("http://x6..00.local")
            if missing:
                raise Refused(f"{n}: the summary without {missing} ({' '.join(txt.split())[:200]!r})")
            t0 = time.time()
            oa.press_label(r, r"^Done$", _C_FS, rest=1.0)
            r.wait("the guide closed", lambda: oa.win(r) != "First start", 6)
            oa.wait_cfg(r, "first_start_done 1", lambda v: str(v) == "1", "first_start_done", 5)
            oa.no_msg(r, t0, r"runs the guide again", 3)
            if str(oa.cfg(r, "sentry_home")) == "1":
                # the home screen once the guide closed: not opened under it at the start, it follows Done (12-05)
                r.wait("the Sentry, the home screen, after Done", lambda: bool(r.state.get("pg")), 8)
                out["home"] = "the Sentry after Done"
            return out
        with o.step("the walk on both: counter, Next/Back/Skip, the MFK, the on-screen keys, Country from the "
                    "callsign and its zone, the Clock's lines and zones, UTC logs, the manual fields, the summary, "
                    "Done") as s:
            res["walk"] = oa.each(o, walk, wait=600)
            s.confirm(str(res["walk"]))
        with o.step("the zone put back as found (tz.conf, read at the next start)") as s:
            for n, r in o.r.items():
                oa.ssh(r, _c_keep_sh(_C_TZ, "back"))
                oa.ssh(r, _c_keep_sh(_C_TZ, "save"))    # kept again: the next restarts read it
            s.confirm("tz.conf as found on both")

        def leave(n, r, how):
            t0 = time.time()
            if how == "GEN":
                bench.tap(r, "GEN")
            else:
                r.take_control()
                r.send(how)
            r.wait("the guide left", lambda: oa.win(r) != "First start", 8)
            oa.wait_cfg(r, "first_start_done 1", lambda v: str(v) == "1", "first_start_done", 5)
            said = oa.wait_msg(r, t0, r"runs the guide again", 6)
            return f"{oa.win(r) or 'no window'}: {said!r}"
        for way, how in (("GEN", "GEN"), ("another app", "open 119")):
            with o.step(f"the guide again on both; {way} leaves it: first_start_done 1, the note") as s:
                for n, r in o.r.items():
                    _c_fs_open(o, n, r, f"the first-start guide: {way}")
                res[way] = oa.each(o, lambda n, r, how=how: leave(n, r, how), wait=60)
                oa.close_both(o)
                s.confirm(str(res[way]))
            if way == "GEN":
                with o.step("each GUI restarted with the callsign still blank, the guide left: it does not come "
                            "back") as s:
                    oc = _mod("orch_cable")
                    for n, r in o.r.items():
                        if str(oa.cfg(r, "callsign")).strip():
                            raise Refused(f"{n}: the callsign is {oa.cfg(r, 'callsign')!r}, not blank")
                        o.changing += 1
                        try:
                            oc.classic(r)
                        finally:
                            o.changing -= 1
                        time.sleep(bench.DB_SETTLE_S)
                        oa.gui_restart(o, n, "the first-start guide left: never again by itself")
                        t0 = time.time()
                        while time.time() - t0 < 10:
                            if oa.win(r) == "First start":
                                raise Refused(f"{n}: the guide came back by itself after it was left")
                            time.sleep(0.3)
                    s.confirm("not on either")
        # ESC: the radios have no ESC key; VOL's press is ESC in a window only with speech on (front_keys.c), which
        # needs the image's speech engine
        speech = {n: bool(oa.ssh(r, "find / -xdev -name 'libRHVoice.so*' 2>/dev/null | head -1; true").strip())
                  for n, r in o.r.items()}
        hook = [n for n, v in speech.items() if not v]

        def esc(n, r):
            # VOL's press with speech on; a keyboard's ESC (the remote's 'key ESC') on a radio with no speech engine
            out = {"by": "ESC (a keyboard's)" if n in hook else "VOL (speech on)"}
            key = "ESC" if n in hook else "VOL"
            _c_fs_go(r, "Next", 2)
            with (contextlib.nullcontext() if n in hook else oa.cfg_kept(r, {"voice_mode": 2})):
                t0 = time.time()
                oa.press(r, key, _C_FS, rest=0.5)
                out["first"] = oa.wait_msg(r, t0, r"Skip the guide", 4)
                if oa.win(r) != "First start":
                    raise Refused(f"{n}: one ESC closed the guide")
                time.sleep(4.8)
                t1 = time.time()
                oa.press(r, key, _C_FS, rest=0.3)
                out["late"] = oa.wait_msg(r, t1, r"Skip the guide", 4)
                if oa.win(r) != "First start":
                    raise Refused(f"{n}: a second ESC 4.8 s after the first closed the guide")
                t2 = time.time()
                oa.press(r, key, _C_FS, rest=0.3)
                r.wait("the guide skipped", lambda: oa.win(r) != "First start", 4)
            oa.wait_cfg(r, "first_start_done 1", lambda v: str(v) == "1", "first_start_done", 5)
            out["skipped"] = oa.wait_msg(r, t2, r"runs the guide again", 6)
            return out
        res["esc"] = {}
        with o.step(f"ESC (VOL's press with speech on; a keyboard's ESC on {hook or 'none'}, no speech engine): asks, "
                    f"asks again after 4 s, skips within 4 s (done, the note)") as s:
            for n, r in o.r.items():
                _c_fs_open(o, n, r, "the first-start guide: ESC")
            for n, r in o.r.items():
                res["esc"][n] = esc(n, r)
            s.confirm(str(res["esc"]))
        return True, (f"the guide on both: walked ({res['walk'][H.A]}), GEN {res['GEN'][H.A]}, another app "
                      f"{res['another app'][H.A]}, not again by itself, ESC {res['esc']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        _c_fs_put_back(o, keep)
        for n, r in o.r.items():           # the cluster link as found, once the station's call is back
            if links.get(n, {}).get("enabled"):
                try:
                    _b_wi()._web(r, "/api/cluster/link", "POST", {"enabled": True, "login": links[n].get("login", "")})
                except (Refused, OSError) as e:
                    o.st.ev(f"{n}: the cluster link not on again: {e}", "bad")
        if tz_kept:
            for n, r in o.r.items():
                try:
                    if oa.ssh(r, _c_keep_sh(_C_TZ, "back")).strip() in ("restored", "removed"):
                        # the GUI holds the zone it was given: started again it reads the file as found
                        oa.gui_restart(o, n, "the time zone put back as found")
                except (Refused, OSError, subprocess.SubprocessError) as e:
                    o.st.ev(f"{n}: the time zone not put back: {e}", "bad")
        oa.home_both(o)


def t_c_first_start_gps(o):
    """The guide's Callsign and locator step whole, with the GPS's fix (the owner's Bluetooth GPS on): the callsign
    typed by the MFK on the on-screen keys (read back); a radio with a fix shows 'GPS fix: Use <locator>' (its
    6-character square), whose press takes it ('Locator ... from the GPS'), and with no locator saved the Locator's
    keyboard starts from the fix (OK alone saves it); a radio with no fix says 'With a GPS that has a fix...'. One radio
    at least must have the fix. Callsign, locator, first_start_done put back"""
    H.owner_gate("gps", "the first-start guide's 'Use <locator>' from a GPS fix")
    res = {}
    keep = {}
    try:
        keep = _c_fs_keep(o)
        with o.step("the guide opened on both (callsign blank, restarted)") as s:
            for n, r in o.r.items():
                _c_fs_open(o, n, r, "the first-start guide: the GPS's locator")
            s.confirm("step 1 on both")

        def station(n, r):
            out = {}
            _c_fs_go(r, "Next", 2)
            _c_fs_go(r, "Skip", 3)
            _c_fs_go(r, "Next", 4)
            oa.press_label(r, r"^Callsign$", _C_FS, rest=1.2)
            out["typed_by"] = _c_kbd_type(r, H.TEST_CALLS[n], fold=True)
            oa.wait_cfg(r, "the callsign", lambda v: v.strip() == H.TEST_CALLS[n], "callsign", 6)
            oa.turn(r, "mfk", 2, _C_FS, rest=0.8)
            d = _c_focus(r)
            if not str(d.get("text", "")).startswith("Use "):
                txt = _c_shot_text(o, r, "first start no gps")[1]
                if not oa.ocr_has(txt, "With a GPS that has a fix"):
                    raise Refused(f"{n}: no GPS row and no 'With a GPS that has a fix' ({' '.join(txt.split())[:120]!r})")
                out["gps"] = None
                return out
            grid = d["text"][4:].strip()
            if not re.fullmatch(r"[A-R]{2}\d{2}[A-Xa-x]{2}", grid):
                raise Refused(f"{n}: the GPS row offers {grid!r}, not a 6-character locator")
            t0 = time.time()
            oa.press(r, "MFK", _C_FS, rest=1.2)
            said = oa.wait_msg(r, t0, rf"Locator {re.escape(grid)} from the GPS", 4)
            oa.wait_cfg(r, f"the locator {grid}", lambda v: v.strip() == grid, "qth", 5)
            r.send("cfg qth ")
            oa.wait_cfg(r, "the locator blank", lambda v: not v.strip(), "qth", 5)
            oa.press_label(r, r"^Locator$", _C_FS, rest=1.2)
            _c_kbd_type(r, "")                          # OK alone: the fix's square is in the box already
            oa.wait_cfg(r, "the locator from the fix", lambda v: v.strip()[:4].upper() == grid[:4].upper(), "qth", 5)
            out["gps"] = {"grid": grid, "said": said, "keyboard": oa.cfg(r, "qth")}
            r.send("close")
            return out
        with o.step("Callsign and locator on both: the on-screen keys, the GPS row and the keyboard from the fix") as s:
            res = oa.each(o, station, wait=240)
            s.confirm(str(res))
        if not any(v.get("gps") for v in res.values()):
            return False, f"no radio offered a GPS locator (the GPS on, with a fix?): {res}", res
        return True, f"Callsign and locator with the GPS: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _c_fs_put_back(o, keep)
        oa.home_both(o)


# ---- part c's coverage and rows ----

COVERS_C = {
    "field-whole-qrz-profile": (["field-qrz-profile"], []),
    "field-whole-nota": (["field-nota"], []),
    "field-whole-spot-sites": (["field-wwbota-hota", "field-wwff"], []),
    "field-whole-beacon-refusals": (["field-test-beacon-refusals"], []),
    "first-start-whole-steps": (["first-start-country-tz", "first-start-clock-tz", "first-start-done-skip"],
                                ["first-start-callsign-locator"]),
    "first-start-whole-gps": (["first-start-callsign-locator"], []),
}


def tests_c(Test, A, B):
    rows = [
        Test("field-whole-qrz-profile", "both RX", "Field Ops' QRZ profiles: none, one, three set on the web page; the "
             "key cycles them (button, qrz.conf, web alike), the web's active, a removed one skipped; never uploaded",
             t_c_qrz, 180),
        Test("field-whole-nota", "both RX", "NOTA with a CB call: no position refused; every list's nearest with its "
             "programme; Spot posts nothing; a row opens in XOTA; Start on the summit's row activates SOTA",
             t_c_nota, 300),
        Test("field-whole-spot-sites", "both RX", "WWBOTA, HOTA and WWFF spots into a sink on each radio (GUIs "
             "restarted, planned): WWBOTA's site with no account and its QRT; HOTA and WWFF the clusters only with no "
             "key, their sites with the web's key; MY_SIG/SIG; AREA", t_c_spot_sites, 900),
        Test("first-start-whole-steps", "both RX", "the first-start guide walked whole (counter, Back, Skip, the MFK, "
             "on-screen keys, Country from the callsign and its zone, the Clock's lines, zones and manual fields, UTC "
             "logs, summary, Done), ESC twice, not again, GEN and another app leave (GUIs restarted, planned)",
             t_c_first_start, 1500),
        Test("first-start-whole-gps", "both RX", "the guide's Callsign and locator with the GPS's fix: the on-screen "
             "keys, 'Use <locator>' and the keyboard starting from the fix (gps)", t_c_first_start_gps, 300),
    ]
    for s, l in ((A, B), (B, A)):
        rows.append(Test(f"field-whole-beacon-refusals {s}>{l}", f"{s.upper()} TX, {l.upper()} RX (0.1 W, cable)",
                         "Test beacon's refusals on both, nothing sent: CW first, the lock, split and a TX shift off "
                         "the band, no TX there (South Korea), no data from the base; on the sender at 0.1 W its "
                         "keyer sending and its PTT down", lambda o, s=s, l=l: t_c_beacon(o, s, l), 360))
    return rows


# ==== part d: Channels, CB / HF Air Band / On the Air into Channels, the CW Trainer, GhostNet's reminder ====

_d_CH = "/mnt/channels.json"
_d_CH_NAMES = ("Channels",)
_d_MODE_NAME = {0: "LSB", 1: "LSB-D", 2: "USB", 3: "USB-D", 4: "CW", 5: "CWR", 6: "AM", 7: "NFM"}  # channel_list.c
_d_AGC_NAME = {0: "OFF", 1: "SLOW", 2: "FAST", 3: "AUTO"}                                      # radio_agc_t
# channel_list.c presets[]: what a radio with no channels file starts with (name, Hz, mode, AGC)
_d_PRESETS = [
    ("NAVTEX MF", 517000, "USB-D", "SLOW"), ("NAVTEX HF", 4208500, "USB-D", "SLOW"),
    ("SHANNON VOLMET", 3413000, "USB", "FAST"), ("SHANNON VOLMET", 5505000, "USB", "FAST"),
    ("SHANNON VOLMET", 8957000, "USB", "FAST"), ("SHANNON VOLMET", 13264000, "USB", "FAST"),
    ("RTTY DWD DDK2", 4582200, "USB-D", "FAST"), ("RTTY DWD DDH7", 7645200, "USB-D", "FAST"),
    ("RTTY DWD DDK9", 10100000, "USB-D", "FAST"), ("RTTY DWD DDH9", 11038200, "USB-D", "FAST"),
    ("RTTY DWD DDH8", 14466500, "USB-D", "FAST"), ("WEFAX DWD DDH3", 3853500, "USB-D", "SLOW"),
    ("WEFAX DWD DDK3", 7878470, "USB-D", "SLOW"), ("WEFAX DWD DDK6", 13881000, "USB-D", "SLOW"),
    ("WEFAX GYA", 11085000, "USB-D", "SLOW"), ("WEFAX GYA", 8038500, "USB-D", "SLOW"),
    ("WEFAX GYA", 4608500, "USB-D", "SLOW"), ("WEFAX GYA", 2617000, "USB-D", "SLOW"),
]
_d_TABLE_BOX = (40, 70, 760, 395)       # the CHANNELS window: 700 x 270 table at y 115 in a 795 x 350 panel, centred
_d_OVERLAY_BOX = (50, 70, 750, 150)     # screen_main.c channel_overlay_show: 700 x 70 at y 75, 1 s after the last call
_d_TEXT_BOX = (60, 60, 740, 230)        # text_popup.c: the keyboard window's text row, y 80
# the apps over which the hand mic's V/M opens nothing (screen_main.c HKEY_VM: they have the screen)
_d_VM_NOT = [(109, ("WeFax",)), (110, ("NavTex",)), (112, ("SSTV",)), (111, ("JS8",)), (121, ("PSK31", "PSK63")),
             (122, ("Olivia", "Contestia")), (123, ("JTTY",)), (128, ("RADE",))]


def _d_ch_doc(rows):
    return {"version": 1, "channels": [{"name": nm, "frequency": f, "mode": m, "agc": agc, "pre": False, "att": False}
                                       for nm, f, m, agc in rows]}


def _d_ch_write(r, doc):
    """The channels file as doc, put in place by a rename (a new file: the GUI's poll sees it changed)"""
    oa.ssh(r, f"cat > {_d_CH}.bench <<'EOF'\n{json.dumps(doc, indent=1)}\nEOF\nmv {_d_CH}.bench {_d_CH}")


def _d_ch_wait(r, pred, what, secs=5.0):
    """The web's channel list (GET /api/channels: the file as the GUI reads it) once pred(list) holds"""
    end, got = time.time() + secs, None
    while True:
        got = oa._ch_list(r)
        if pred(got):
            return got
        if time.time() > end:
            raise Refused(f"{r.name}: {what}: the list reads {[(c.get('name'), c.get('frequency')) for c in got][-6:]}")
        time.sleep(0.4)


def _d_mhz(f):
    """dialog_channels.c draw_row_cb's frequency: 14.210.000"""
    return f"{f // 1000000}.{f // 1000 % 1000:03d}.{f % 1000:03d}"


def _d_num(want, text):
    return _mod("orch_cov_w_network")._ocr_number(want, text)


def _d_rows_read(o, r, chans, label, upto=7):
    """The CHANNELS window's rows on r's screen (OCR of the table's box) against chans: each row's name (or
    'CHANNEL n' for one with none, as docs/MANUAL.md says), frequency and mode. {name: (name, freq, mode) read}"""
    p = oa.shot(o, r, label)
    txt = oa.ocr(p, box=_d_TABLE_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, box=_d_TABLE_BOX, psm=11)
    out, bad = {}, []
    for i, c in enumerate(chans[:upto]):
        shown = c.get("name") or f"CHANNEL {i + 1}"
        got = (oa.ocr_has(txt, shown), _d_num(_d_mhz(int(c["frequency"])), txt), oa.ocr_has(txt, c.get("mode", "")))
        out[shown] = got
        if not all(got):
            bad.append(f"{shown} {_d_mhz(int(c['frequency']))} {c.get('mode')}: read {got}")
    if bad:
        raise Refused(f"{r.name}: the window's rows against the list: {bad} (read {' '.join(txt.split())[:220]!r})"
                      + ("; a channel without a name draws as 'CHANNEL n' from the GUI of 2026-11-29 (blank before)"
                         if any(not c.get("name") for c in chans[:upto]) else ""))
    return out


def _d_in_win(r, names=_d_CH_NAMES):
    return any(oa.win(r).lower().startswith(x.lower()) for x in names)


def _d_close_win(r, names=_d_CH_NAMES, secs=5):
    """The Channels window closed when it is up (by the state's window, or its own Add button: one the hand mic opened
    may not be named in the state)"""
    if _d_in_win(r, names) or _d_has_add(r):
        r.send("close")
        end = time.time() + secs
        while _d_in_win(r, names) or _d_has_add(r):
            if time.time() > end:
                raise Refused(f"{r.name}: the Channels window not closed ({oa.win(r)!r})")
            time.sleep(0.3)


def _d_raw(r, cmd, rest=0.5):
    """A knob or key to the Channels window seen by its buttons (oa.turn/press guard by the state's window name)"""
    if not _d_has_add(r):
        raise Refused(f"{r.name}: {cmd} not sent: no Channels window ({oa.win(r)!r})")
    r.take_control()
    if cmd.startswith("key "):
        r.send(f"{cmd} 1")
        time.sleep(0.15)
        r.send(f"{cmd} 0")
    else:
        r.send(cmd)
    time.sleep(rest)


def _d_hkey(r, name, hold=False):
    """A hand mic key (the remote's hkey, as the base reports one)"""
    r.take_control()
    r.send(f"hkey {name} 1")
    time.sleep(1.4 if hold else 0.2)
    r.send(f"hkey {name} 0")


def _d_has_add(r):
    return any(oa.flat(t).startswith("Add") for t in oa.fkeys(r)[0])


def _d_wait_win(r, secs=5.0):
    """Until the CHANNELS window is up (its name, or Add among the F keys), polled here: never in r.wait, whose
    condition runs under r.lock, which the reader needs to hand over fkeys?'s answer (2026-11-29: V/M's step waited out
    fkeys? on both radios, 'no answer to fkeys?')"""
    end = time.time() + secs
    while True:
        if oa.win(r).lower().startswith("channels") or _d_in_win(r) or _d_has_add(r):
            return True
        if time.time() > end:
            raise Refused(f"{r.name}: the Channels window not up in {secs:.0f} s ({oa.win(r)!r})")
        time.sleep(0.3)


def _d_by_hand(o):
    """Both radios' A taken by hand (a VFO click on page A: the Sentry's AUTO/SEMI lock moves A otherwise)"""
    def one(n, r):
        r.take_control()
        r.send("knob main 1")
        time.sleep(1.0)
    o.changing += 1
    try:
        H.in_parallel(o, one)
    finally:
        o.changing -= 1


@contextlib.contextmanager
def _d_ch_kept(o):
    with contextlib.ExitStack() as st:
        for r in o.r.values():
            st.enter_context(oa.file_kept(r, _d_CH))
        yield


# ---- channels-whole-open: the window by its three ways, its rows as the list ----

_d_OPEN_ROWS = [("BENCH ONE", 14210000, "USB", "AUTO"), ("", 7150000, "LSB", "AUTO"),
                ("BENCH THREE", 10000000, "AM", "SLOW")]


def t_d_channels_open(o):
    """The CHANNELS window on both radios (a channels file of three, one with no name, kept aside and put back byte for
    byte): opened by 'open 124' (the action APP Channels that a long press runs), by APP page 2:6's Channels on the
    classic screen and by the hand mic's V/M (the remote's hkey): the window each time (its name, its buttons Close, Add,
    Delete, Edit, Drag); its rows read on the screen as GET /api/channels lists them: the name on the left ('CHANNEL 2'
    for the one with none, docs/MANUAL.md), the frequency (14.210.000) and the mode on the right"""
    res = {}
    ws = _mod("orch_cov_w_screens")
    doc = _d_ch_doc(_d_OPEN_ROWS)
    try:
        with _d_ch_kept(o):
            for r in o.r.values():
                _d_ch_write(r, doc)
            with o.step("open 124 on both: the CHANNELS window, its buttons, its rows as the web's list") as s:
                oa.page_both(o, "A")
                res["open"] = oa.open_both(o, 124, "Channels")

                def rows(n, r):
                    web = _d_ch_wait(r, lambda L: [c.get("name") for c in L] == [x[0] for x in _d_OPEN_ROWS],
                                     "the test's three channels")
                    texts = [oa.flat(t) for t in oa.fkeys(r)[0]]
                    if texts[:4] != ["Close", "Add", "Delete", "Edit"] or texts[4] not in ("Drag", "Drop"):
                        raise Refused(f"{n}: the window's buttons {texts}")
                    try:                    # the rows judged at the end: the other two ways are tried all the same
                        return {"buttons": texts, "rows": _d_rows_read(o, r, web, "channels open 124")}
                    except Refused as e:
                        return {"buttons": texts, "rows_bad": str(e)}
                res["rows"] = oa.each(o, rows, wait=90)
                oa.close_both(o)
                s.confirm(str(res["rows"]))
            with o.step("the classic screen of both, APP page 2:6's Channels: the window") as s:
                def app_page(n, r):
                    ws._classic(r)
                    with ws._no_icon_menus(r):
                        ws._group_page(r, "APP", "APP 2:6")
                        ws._press_key_of(r, r"^Channels$")
                    _d_wait_win(r)
                    if not _d_has_add(r):
                        raise Refused(f"{n}: {oa.win(r)!r} without the window's Add")
                    got = oa.win(r)
                    _d_close_win(r)
                    return got
                o.changing += 1
                try:
                    res["app_page"] = oa.each(o, app_page, wait=120)
                finally:
                    o.changing -= 1
                s.confirm(str(res["app_page"]))
            with o.step("the hand mic's V/M on the classic screen of both: the window") as s:
                def vm(n, r):
                    _d_hkey(r, "VM")
                    _d_wait_win(r)
                    got = (oa.win(r), [oa.flat(t) for t in oa.fkeys(r)[0]])
                    _d_close_win(r)
                    return got
                res["vm"] = oa.each(o, vm, wait=60)
                s.confirm(str(res["vm"]))
        bad = [v["rows_bad"] for v in res["rows"].values() if "rows_bad" in v]
        if bad:
            return False, "the window opens by all three ways; its rows: " + "; ".join(bad), res
        return True, (f"the CHANNELS window by open 124, APP 2:6 and V/M on both; its rows as the list: "
                      f"{res['rows'][H.A]['rows']}"), res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- channels-whole-defaults: a radio with no channels file starts with the presets ----

def t_d_channels_defaults(o):
    """The first channel list on both radios: what the card has now noted (its first entries the presets, or edited);
    then the channels file taken away (kept, put back byte for byte after) and the CHANNELS window opened: the GUI
    writes its presets, and GET /api/channels lists exactly them in their order: NAVTEX MF and HF, SHANNON VOLMET's
    four, the DWD RTTY stations DDK2 DDH7 DDK9 DDH9 DDH8, the DWD WeFax DDH3 DDK3 DDK6 and GYA's four, each with its
    frequency, mode and AGC (channel_list.c presets)"""
    res = {}
    want = [(nm, f, m, agc) for nm, f, m, agc in _d_PRESETS]
    try:
        with o.step("the list each card has now: the presets first, or edited (noted)") as s:
            def now(n, r):
                L = oa._ch_list(r)
                first = [(c.get("name"), c.get("frequency")) for c in L[:len(want)]]
                return "the presets first" if first == [(x[0], x[1]) for x in want] else \
                    f"edited ({len(L)} channels, first {first[:2]})"
            res["card"] = oa.each(o, now)
            s.confirm(str(res["card"]))
        with _d_ch_kept(o):
            with o.step("no channels file on both, the CHANNELS window opened: the presets written and listed") as s:
                oa.page_both(o, "A")
                for r in o.r.values():
                    oa.ssh(r, f"rm -f {_d_CH}")
                oa.open_both(o, 124, "Channels")

                def made(n, r):
                    end = time.time() + 6
                    while oa.ssh(r, f"[ -f {_d_CH} ] && echo y || echo n").strip() != "y":
                        if time.time() > end:
                            raise Refused(f"{n}: the window opened, no {_d_CH} written")
                        time.sleep(0.5)
                    L = oa._ch_list(r)
                    got = [(c.get("name"), c.get("frequency"), c.get("mode"), c.get("agc")) for c in L]
                    if got != want:
                        raise Refused(f"{n}: the first list {got[:4]}... ({len(got)}), not the {len(want)} presets "
                                      f"{want[:2]}...")
                    if any(c.get("pre") or c.get("att") for c in L):
                        raise Refused(f"{n}: a preset with PRE or ATT on")
                    return len(got)
                res["presets"] = oa.each(o, made, wait=60)
                oa.close_both(o)
                s.confirm(str(res["presets"]))
        return True, f"the first channel list on both: the {len(want)} presets in order ({res['card']})", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- channels-whole-edit: Add, Edit, Drag/Drop, Delete in the window ----

_d_EDIT_ROWS = [("BENCH A", 14210000, "USB", "AUTO"), ("BENCH B", 14230000, "USB", "AUTO"),
                ("BENCH C", 14250000, "USB", "AUTO")]


def t_d_channels_edit(o):
    """The CHANNELS window on both (a file of three, BENCH A B C, kept aside and put back byte for byte): with the VFO
    on 14.180 LSB, AGC Fast and PRE on (where both have it), Add puts that VFO at the end (GET /api/channels: no name,
    14180000, LSB, FAST, the PRE); Edit on it opens the keyboard with 'Channel name' (OCR) and the typed name is saved;
    Drag (F5 becomes Drop), MFK -1, Drop: it moves up one in the file's order; MFK -1 and Delete: the channel under the
    cursor (BENCH B) is gone, the rest kept; Close closes the window"""
    res = {}
    pre = 1 if H.common("pre", 1) else 0
    names = _d_CH_NAMES
    doc = _d_ch_doc(_d_EDIT_ROWS)
    keep = {n: {k: r.state.get(k) for k in ("agc", "pre")} for n, r in o.r.items()}
    try:
        with _d_ch_kept(o):
            for r in o.r.values():
                _d_ch_write(r, doc)
            with o.step(f"the window open on both; the VFO 14.180 LSB, AGC Fast, PRE {pre}") as s:
                oa.page_both(o, "A")
                oa.open_both(o, 124, "Channels")
                o.both({"freq": 14180000, "mode": 0, "agc": 2, "pre": pre})
                s.confirm(f"{oa.win(o.r[H.A])}, {o.r[H.A].state.get('freq')} mode {o.r[H.A].state.get('mode')}")

            def run(n, r):
                out = {}
                _d_ch_wait(r, lambda L: [c.get("name") for c in L] == ["BENCH A", "BENCH B", "BENCH C"], "three")
                oa.press_label(r, r"^Add$", names, rest=1.0)
                L = _d_ch_wait(r, lambda L: len(L) == 4, "Add: a fourth channel")
                last = L[-1]
                wantc = {"name": "", "frequency": 14180000, "mode": "LSB", "agc": "FAST", "pre": bool(pre),
                         "att": bool(r.state.get("att"))}
                if {k: last.get(k) for k in wantc} != wantc:
                    raise Refused(f"{n}: Add stored {last}, not the VFO {wantc}")
                out["add"] = last
                oa.press_label(r, r"^Edit$", names, rest=1.0)
                p = oa.shot(o, r, "channels edit keyboard")
                txt = oa.ocr(p, box=_d_TEXT_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, psm=11)
                # the text cursor's block sits on its first letter: 'Bhannel name' (12-05); the rest is the word
                out["placeholder"] = oa.ocr_has(txt, "Channel name") or bool(re.search(r"\whannel\s+name", txt, re.I))
                if not out["placeholder"]:
                    raise Refused(f"{n}: Edit: no 'Channel name' keyboard on the screen ({' '.join(txt.split())[:140]!r})")
                n0 = len(r.errs)
                r.take_control()
                r.send("type BENCH NEW")
                time.sleep(1.0)
                if any(e.startswith("type") for e in r.errs[n0:]):
                    raise Refused(f"{n}: the name not typed: {r.errs[n0:]}")
                L = _d_ch_wait(r, lambda L: len(L) == 4 and L[3].get("name") == "BENCH NEW", "Edit: the name saved")
                out["edit"] = L[3].get("name")
                oa.press_label(r, r"^Drag$", names, rest=0.8)
                if oa.flat(oa.fkeys(r)[0][4]) != "Drop":
                    raise Refused(f"{n}: Drag: F5 reads {oa.flat(oa.fkeys(r)[0][4])!r}, not Drop")
                oa.turn(r, "mfk", -1, names, rest=0.8)
                oa.press_label(r, r"^Drop$", names, rest=1.0)
                order = ["BENCH A", "BENCH B", "BENCH NEW", "BENCH C"]
                L = _d_ch_wait(r, lambda L: [c.get("name") for c in L] == order, "Drag, MFK -1, Drop: moved up one")
                if oa.flat(oa.fkeys(r)[0][4]) != "Drag":
                    raise Refused(f"{n}: after Drop F5 reads {oa.flat(oa.fkeys(r)[0][4])!r}, not Drag")
                out["drop"] = [c.get("name") for c in L]
                oa.turn(r, "mfk", -1, names, rest=0.8)
                oa.press_label(r, r"^Delete$", names, rest=1.0)
                left = ["BENCH A", "BENCH NEW", "BENCH C"]
                L = _d_ch_wait(r, lambda L: [c.get("name") for c in L] == left, "MFK -1, Delete: BENCH B gone")
                if [c.get("frequency") for c in L] != [14210000, 14180000, 14250000]:
                    raise Refused(f"{n}: after Delete the frequencies {[c.get('frequency') for c in L]}")
                out["delete"] = [c.get("name") for c in L]
                oa.press_label(r, r"^Close$", names, rest=1.0)
                r.wait("the window closed", lambda: not oa.win(r).lower().startswith("channels"), 4)
                return out
            with o.step("on both: Add, Edit 'BENCH NEW', Drag up one and Drop, Delete BENCH B, Close") as s:
                res = oa.each(o, run, wait=150)
                s.confirm(str({n: (v["drop"], v["delete"]) for n, v in res.items()}))
        return True, (f"Add stored the VFO ({res[H.A]['add']}), Edit renamed it, Drag/Drop moved it "
                      f"({res[H.A]['drop']}), Delete took BENCH B ({res[H.A]['delete']}) on both"), res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            for r in o.r.values():
                _d_close_win(r)
            o.changing += 1
            try:
                for n, r in o.r.items():
                    bench.ensure(r, {k: v for k, v in keep[n].items() if v is not None})
            finally:
                o.changing -= 1
        except Refused as e:
            o.st.ev(f"AGC/PRE not put back: {e}", "bad")
        oa.home_both(o)


# ---- channels-whole-handmic: V/M, UP and DOWN by the remote's hkey ----

_d_HM_ROWS = [("BENCH H1", 14210000, "USB", "AUTO"), ("", 14230000, "USB", "AUTO"),
              ("BENCH H3", 14250000, "LSB", "AUTO")]
_d_HM_AT = {14210000: ("BENCH H1", 2), 14230000: ("CHANNEL 2", 2), 14250000: ("BENCH H3", 0)}


def _d_hm_step(o, r, key, want_f, label):
    """key (UP or DOWN) on r: the channel want_f tuned (its mode), its name shown for a moment (OCR of the overlay
    within its second): (freq, mode, name read)"""
    f0 = oa._st(r, "freq")
    _d_hkey(r, key)
    time.sleep(0.1)         # the overlay's second runs from the key: the picture at once, the dial read after it
    p = oa.shot(o, r, label)    # (a named channel's name stays on the strip, 'CH <name>'; an unnamed one's 'CHANNEL
    r.wait(f"{key}: {want_f}", lambda: oa._st(r, "freq") == want_f, 4)     # N' is the overlay alone, 12-05)
    txt = oa.ocr(p, box=_d_OVERLAY_BOX, psm=7) + "\n" + oa.ocr(p, box=_d_OVERLAY_BOX, psm=6, stretch=True)
    name, mode = _d_HM_AT[want_f]
    r.wait(f"mode {mode}", lambda: oa._st(r, "mode") == mode, 3)
    if not oa.ocr_has(txt, name):
        raise Refused(f"{r.name}: {key} from {f0} tuned {want_f}, its name {name!r} not shown "
                      f"({' '.join(txt.split())[:100]!r})")
    return want_f, oa._st(r, "mode"), name


def t_d_channels_handmic(o):
    """The hand mic's keys on both through the remote's hkey (as the base reports them; Hand mic UP/DOWN on Channels,
    a file of three, the middle one with no name, kept and put back): V/M opens the CHANNELS window on the classic
    screen, its third row tuned by the MFK; DOWN then tunes the channel after the last one tuned (the first, round
    the end), UP the one before (the third, round the start), UP again the second: each its frequency and mode, its
    name shown for a moment ('CHANNEL 2' for the one with none); with LOCK on UP still tunes (the first); over FT8 (it
    holds the frequency) UP
    tunes nothing, 'Channel not tuned: the app holds the frequency', and V/M opens the window there; over WeFax,
    NavTex, SSTV, JS8, PSK, Olivia, JTTY and RADE V/M opens nothing (RADE with a TCI client taking its audio: it
    opens only with a listener, and never with its Reporter on)"""
    import orch_cable as oc
    res = {}
    listeners = {}
    doc = _d_ch_doc(_d_HM_ROWS)
    try:
        with _d_ch_kept(o), contextlib.ExitStack() as st:
            for r in o.r.values():
                _d_ch_write(r, doc)
                st.enter_context(oa.cfg_kept(r, {"mic_updown": 0}))
            with o.step("the classic screen of both on 14.200 USB; V/M: the window; MFK to row 3, its press: "
                        "14.250 LSB, the window closed") as s:
                def first(n, r):
                    oc.classic(r)
                    bench.ensure(r, {"freq": 14200000, "mode": 2})
                    _d_hkey(r, "VM")
                    _d_wait_win(r)
                    _d_raw(r, "knob mfk -5", rest=0.5)
                    _d_raw(r, "knob mfk 2", rest=0.6)
                    _d_raw(r, "key MFK", rest=0.8)
                    r.wait("BENCH H3 tuned", lambda: oa._st(r, "freq") == 14250000 and oa._st(r, "mode") == 0, 4)
                    end = time.time() + 4
                    while _d_has_add(r):
                        if time.time() > end:
                            raise Refused(f"{n}: the window still up after its row was tuned")
                        time.sleep(0.3)
                    return oa._st(r, "freq")
                o.changing += 1
                try:
                    res["window"] = oa.each(o, first, wait=90)
                finally:
                    o.changing -= 1
                s.confirm(str(res["window"]))
            with o.step("DOWN: the first (after the last tuned, round the end); UP: the third (round the start); UP: "
                        "the second, 'CHANNEL 2'; LOCK on, UP: the first") as s:
                def updown(n, r):
                    # UP goes up the list (the channel before), DOWN down it, round the ends (mic_updown.h; the
                    # test had them the other way round till 12-05)
                    seen = [_d_hm_step(o, r, "DOWN", 14210000, "handmic down 1"),
                            _d_hm_step(o, r, "UP", 14250000, "handmic up 3"),
                            _d_hm_step(o, r, "UP", 14230000, "handmic up 2")]
                    r.send("set lock 1")
                    r.wait("LOCK on", lambda: bool(r.state.get("ulock")), 4)
                    try:
                        seen.append(_d_hm_step(o, r, "UP", 14210000, "handmic up with lock"))
                    finally:
                        r.send("set lock 0")
                        r.wait("LOCK off", lambda: not r.state.get("ulock"), 4)
                    return seen
                o.changing += 1
                try:
                    res["updown"] = oa.each(o, updown, wait=90)
                finally:
                    o.changing -= 1
                s.confirm(str(res["updown"]))
            with o.step("FT8 open on both (it holds the frequency): UP tunes nothing, said; V/M opens the window") as s:
                oa._ft8_open(o)

                def held(n, r):
                    f0 = oa._st(r, "freq")
                    t0 = time.time()
                    _d_hkey(r, "UP")
                    said = oa.wait_msg(r, t0, r"Channel not tuned: the app holds the frequency", 4)
                    time.sleep(1.0)
                    if oa._st(r, "freq") != f0:
                        raise Refused(f"{n}: UP over FT8 moved the dial {f0} -> {oa._st(r, 'freq')}")
                    _d_hkey(r, "VM")
                    oa.poll(r, "the Channels window over FT8", lambda: _d_has_add(r), 5)
                    if oa.fkey_of(r, r"^Close$") == "F1":
                        r.take_control()
                        bench.tap(r, "F1")
                        time.sleep(1.0)
                    return said
                res["ft8"] = oa.each(o, held, wait=60)
                oa._ft8_close(o)
                oa.home_both(o)
                oa.align(o, 14200000, 2)
                s.confirm(str(res["ft8"]))
            with o.step("V/M over WeFax, NavTex, SSTV, JS8, PSK, Olivia, JTTY, RADE on both: nothing opens") as s:
                H.test_calls(o)
                res["not_over"] = {}
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "channels-whole-handmic: each decoder app opened on both tunes its own dial"):
                    for act, wins in _d_VM_NOT:
                        def opened(n, r, act=act, wins=wins):
                            r.take_control()
                            if (r.state.get("win") or "Sentry") == "Sentry" and r.state.get("pg") != "A":
                                bench.open_page(r, "A")
                            if act == 128:      # RADE opens only with a listener (12-05): a TCI client's audio
                                rep = oa.ssh(r, "sqlite3 -readonly /mnt/params.db \"select val from params where "
                                                "name='rade_report'\"").strip()
                                if rep == "1":
                                    raise Refused(f"{n}: RADE's Reporter is on: opening RADE would put the station "
                                                  f"on qso.freedv.org")
                                listeners[n] = H.tci_open(r.host)[0]
                                listeners[n].send("audio_start:0;")
                                time.sleep(1.5)
                            r.send(f"open {act}")
                            r.wait(f"the {wins[0]} window", lambda: _d_in_win(r, wins), 12)
                            bench.settled(r, still=1.0, timeout=5.0)
                        o.changing += 1
                        try:
                            oa.each(o, opened, wait=40)
                        finally:
                            o.changing -= 1

                        def vm(n, r, wins=wins):
                            _d_hkey(r, "VM")
                            time.sleep(1.5)
                            if _d_has_add(r) or not _d_in_win(r, wins):
                                raise Refused(f"{n}: V/M over {wins[0]}: the window {oa.win(r)!r}, buttons "
                                              f"{[oa.flat(t) for t in oa.fkeys(r)[0]]}")
                            return oa.win(r)
                        res["not_over"][wins[0]] = oa.each(o, vm, wait=40)
                        o.changing += 1
                        try:
                            for r in o.r.values():
                                bench.close_apps(r)
                        finally:
                            o.changing -= 1
                            _d_listeners_close(listeners)
                oa.align(o, 14200000, 2)
                s.confirm(str(res["not_over"]))
        return True, (f"the hand mic on both: V/M opens Channels; UP/DOWN after/before the last tuned with its name "
                      f"({res['updown'][H.A]}); LOCK lets them through; over FT8 {res['ft8'][H.A]!r}; V/M not over "
                      f"{', '.join(res['not_over'])}"), res
    except Refused as e:
        return _err(e, res)
    finally:
        _d_listeners_close(listeners)
        for r in o.r.values():
            try:
                r.send("set lock 0")
            except Exception:  # noqa: BLE001
                pass
        oa._ft8_close(o)
        oa.home_both(o)


def _d_listeners_close(listeners):
    for t in list(listeners.values()):
        try:
            t.close()
        except Exception:  # noqa: BLE001
            pass
    listeners.clear()


# ---- CB, HF Air Band, On the Air: their channel into Channels; Scan into the Scanner ----

def _d_saved(o, n, r, t0, pattern, f):
    """The app's 'saved' message since t0 and the channel it made: the list's last, its name the message's, on f in
    the radio's mode now. Returns (name, entry)"""
    said = oa.wait_msg(r, t0, pattern, 5)
    m = re.search(pattern + r"(.*)$", said)
    name = (m.group(m.lastindex) if m and m.lastindex else said).strip()
    L = _d_ch_wait(r, lambda L: bool(L) and L[-1].get("name") == name, f"the saved channel {name!r} last")
    e = L[-1]
    mode = _d_MODE_NAME.get(oa._st(r, "mode"))
    if int(e.get("frequency", 0)) != f or e.get("mode") != mode:
        raise Refused(f"{n}: saved {e}, not {f} in {mode} (the radio's)")
    return name, e


def _d_scanner_started(o, r, label):
    """The Scanner on r (opened by an app's Scan): its head read (OCR, kept), the MFK's press starts it (F3 Pause): the
    frequency it tunes and its mode, then Skip's next one of its list (the start may be the dial's own channel).
    Closed after, the dial back. ([(freq, mode), (freq, mode)], head)"""
    r.wait("the Scanner", lambda: oa.win(r) == "Scanner", 6)
    time.sleep(0.8)
    head = " ".join(oa.ocr(oa.shot(o, r, label), box=(0, 110, 800, 160), psm=7).split())[:100]
    oa.press(r, "MFK", ("Scanner",), rest=1.0)
    oa.poll(r, "Pause on F3 (scanning)", lambda: oa.flat(oa.fkeys(r)[0][2]) == "Pause", 4)
    seen = [(oa._st(r, "freq"), oa._st(r, "mode"))]
    oa.press_label(r, r"^Skip$", ("Scanner",), rest=0.3)
    r.wait("Skip: the next one", lambda: oa._st(r, "freq") != seen[0][0], 4)
    time.sleep(0.4)
    seen.append((oa._st(r, "freq"), oa._st(r, "mode")))
    r.send("close")
    r.wait("the Scanner closed", lambda: oa.win(r) != "Scanner", 6)
    return seen, head


def t_d_cb_save_scan(o):
    """CB on both, receive only (nothing keyed), the channels file kept and put back: on 27.185 MHz (CB 19 of the
    40-channel plans) Save channel says 'Saved channel CB 19' and GET /api/channels gains 'CB 19' last, on 27185000
    in the radio's mode; Scan opens the Scanner on the plan: its MFK press starts it on the plan's channels
    (26.965-27.405 MHz), its head 'SCANNER CB' (OCR, kept)"""
    res = {}
    try:
        with _d_ch_kept(o):
            with o.step("both on 27.185 MHz AM (CB 19), CB open (open 205)") as s:
                oa.page_both(o, "A")
                _d_by_hand(o)
                o.both({"freq": 27185000, "mode": 6})
                res["open"] = oa.open_both(o, 205, "CB")
                s.confirm(str(res["open"]))
            with o.step("Save channel on both: 'Saved channel CB 19', the list's last") as s:
                def save(n, r):
                    t0 = time.time()
                    oa.press_label(r, r"^Save channel", ("CB",), rest=0.8)
                    name, e = _d_saved(o, n, r, t0, r"Saved channel ", 27185000)
                    if name != "CB 19":
                        raise Refused(f"{n}: saved {name!r} on 27.185 MHz, not 'CB 19' (the plan: cfg cb_plan "
                                      f"{oa.cfg(r, 'cb_plan')})")
                    return e
                res["save"] = oa.each(o, save)
                s.confirm(str(res["save"]))
            with o.step("Scan on both: the Scanner on CB's channels") as s:
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "cb-whole-save-scan: each Scanner steps CB's channels at its own pace"):
                    def scan(n, r):
                        oa.press_label(r, r"^Scan$", ("CB",), rest=0.5)
                        seen, head = _d_scanner_started(o, r, "cb scanner")
                        if not all(26965000 <= f <= 27405000 and f % 5000 == 0 for f, m in seen):
                            raise Refused(f"{n}: the Scanner from CB tuned {seen}: not the plan's channels ({head!r})")
                        return {"tuned": seen, "head": head, "head_cb": oa.ocr_has(head, "SCANNER", "CB")}
                    res["scan"] = oa.each(o, scan, wait=60)
                s.confirm(str(res["scan"]))
        return True, f"CB on both: {res['save'][H.A]}; Scan: {res['scan'][H.A]}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_d_hfair_save_scan(o):
    """HF Air Band on both, receive only, the channels file kept and put back: the MFK's press tunes a row in USB;
    Save channel says 'Saved channel <name>' and GET /api/channels gains it last on that frequency in USB, named after
    the station the broadcast list has there ('Shannon VOLMET') or the row ('NAT 8891': its route code and kHz); Scan
    opens the Scanner on this list: its MFK press starts it on an aeronautical HF frequency in USB, its head 'SCANNER
    HF Air' (OCR, kept)"""
    gp = _mod("orch_cov_gaps")
    res = {}
    names = ("HF Air Band",)
    try:
        with _d_ch_kept(o):
            with o.step("both on 14.200 USB, HF Air Band open (open 204); the MFK's press tunes its row") as s:
                oa.page_both(o, "A")
                _d_by_hand(o)
                o.both({"freq": 14200000, "mode": 2})
                oa.open_both(o, 204, "HF Air Band", 14200000, 2)

                def tune(n, r):
                    t0 = time.time()
                    oa.press(r, "MFK", names, rest=0.8)
                    said = oa.wait_msg(r, t0, r"\d+ kHz USB", 5)
                    k = int(re.search(r"(\d+) kHz USB", said).group(1))
                    r.wait(f"{k} kHz USB", lambda: oa._st(r, "freq") == k * 1000 and oa._st(r, "mode") == 2, 4)
                    return k
                res["tune"] = oa.each(o, tune)
                H.alike(o, ("freq", "mode"))
                s.confirm(str(res["tune"]))
            with o.step("Save channel on both: named after the station or the row, the list's last") as s:
                def save(n, r):
                    f = oa._st(r, "freq")
                    t0 = time.time()
                    oa.press_label(r, r"^Save channel", names, rest=0.8)
                    name, e = _d_saved(o, n, r, t0, r"Saved channel ", f)
                    stations = [x[0] for x in gp._entries_at(r, f)]
                    # the row's family code and kHz (dialog_aero.c save_cb): VOLMET's codes have a space in them
                    # ('VOLMET CAR 2950', 12-05), the routes' not ('NAT 8891')
                    m = re.fullmatch(r"([A-Z0-9]{2,6}(?: [A-Z0-9]{2,6})?) (\d{3,5})", name)
                    if not (name in stations or (m and int(m.group(2)) == f // 1000)):
                        raise Refused(f"{n}: saved {name!r} on {f}: neither a station of the list there ({stations[:4]}) "
                                      f"nor '<route> {f // 1000}'")
                    return {"name": name, "f": f, "by": "station" if name in stations else "row"}
                res["save"] = oa.each(o, save)
                s.confirm(str(res["save"]))
            with o.step("Scan on both: the Scanner on the HF Air list") as s:
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "hfair-whole-save-scan: each Scanner steps the HF Air list at its own pace"):
                    def scan(n, r):
                        oa.press_label(r, r"^Scan$", names, rest=0.5)
                        seen, head = _d_scanner_started(o, r, "hfair scanner")
                        if not all(m == 2 and not f % 1000 and 2850000 <= f <= 23350000 for f, m in seen):
                            raise Refused(f"{n}: the Scanner from HF Air Band tuned {seen}: not aeronautical HF "
                                          f"frequencies in USB ({head!r})")
                        return {"tuned": seen, "head": head, "head_hfair": oa.ocr_has(head, "SCANNER", "HF Air")}
                    res["scan"] = oa.each(o, scan, wait=60)
                s.confirm(str(res["scan"]))
        return True, f"HF Air Band on both: saved {res['save'][H.A]}; Scan: {res['scan'][H.A]}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_d_onair_save(o):
    """On the Air on both (9.600 MHz AM, the channels file kept and put back): F4 tunes the row nearest the dial; the
    MFK moved past the rows on that frequency tunes nothing (Tune as you go off); F5 Save as channel then tunes the row
    it is on (the dial moves there) and keeps it as a channel: 'Saved as a channel: <station>', GET /api/channels
    gains it last on that frequency in its mode, named after a station the broadcast list has there"""
    gp = _mod("orch_cov_gaps")
    res = {}
    names = (gp.ONAIR_NAME,)
    try:
        with _d_ch_kept(o):
            with o.step("both by hand on page A, then 9.600 MHz AM; On the Air open (open 133)") as s:
                oa.page_both(o, "A")
                _d_by_hand(o)
                o.both({"freq": gp.ONAIR_START, "mode": gp.AM})
                res["open"] = oa.open_both(o, gp.ONAIR, gp.ONAIR_NAME, f=gp.ONAIR_START, mode=gp.AM)
                s.confirm(str(res["open"]))
            with o.step("each: F4, the MFK past its rows, F5 Save as channel: tuned there and kept, named") as s:
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "onair-whole-save-channel: each radio tunes the rows of its own list"):
                    def one(n, r):
                        if gp._fk(r)[2].endswith("On"):
                            oa.press(r, "F3", names)
                        oa.press(r, "F4", names)
                        f0, m0, match0, rows0 = gp._tuned(r, "F4 Tune")
                        oa.turn(r, "mfk", min(len(rows0) + 1, 60), names, rest=1.0)
                        if gp._settled(r, quiet=0.6, limit=2.0) != f0:
                            raise Refused(f"{n}: the MFK alone moved the dial from {f0} (Tune as you go off)")
                        t0 = time.time()
                        oa.press_label(r, r"^Save as channel", names, rest=0.5)
                        said = oa.wait_msg(r, t0, r"Saved as a channel: |Not saved", 5)
                        if not said.startswith("Saved as a channel: "):
                            raise Refused(f"{n}: F5 said {said!r}")
                        name = said.split(": ", 1)[1].strip()
                        f1, m1, match1, rows1 = gp._tuned(r, "F5 Save as channel")
                        if f1 == f0:
                            raise Refused(f"{n}: F5 left the dial on {f0}: the row it was on not tuned")
                        L = _d_ch_wait(r, lambda L: bool(L) and L[-1].get("name") == name, f"{name!r} saved last")
                        e = L[-1]
                        if int(e.get("frequency", 0)) != f1 or e.get("mode") != _d_MODE_NAME.get(m1):
                            raise Refused(f"{n}: the channel {e}, not {f1} in {_d_MODE_NAME.get(m1)}")
                        if name not in [x[0] for x in rows1]:
                            raise Refused(f"{n}: named {name!r}, no station of the list on {f1} ({rows1[:3]})")
                        return {"from": f0, "saved": e}
                    res["save"] = oa.each(o, one, wait=120)
                    # each left on the row it saved (9.660 and 9.670 on 12-05: OUT OF SYNC once the step ended):
                    # both on the first's again while the difference is still declared
                    o.both({"freq": int(res["save"][H.A]["saved"]["frequency"]), "mode": gp.AM})
                s.confirm(str(res["save"]))
        return True, f"On the Air's F5 on both: {res['save'][H.A]}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- the CW Trainer: answer timing, Learn's weighting, where it may sound ----

_d_KOCH = "KMRSUAPTLOWI.NJEF0Y,VG5/Q9ZH38B?427C1D6X"     # dialog_cw_trainer.c koch[], in order
_d_FULL20 = (1 << 20) - 1
_d_TRAINER_HINT_PLAY = "The radio keys the group (sidetone only)"
_d_TRAINER_HINT_STATS = "Last 20 tries per character. Weak ones (red, yellow) come up more often in Learn."
_d_GO = "/tmp/bench_cw_go.py"
# On the radio: text keyed by its own keyer through its TCI, a line of stdin at a time ("sent" when given, "done"
# at cw_macros_empty): one connection made beforehand, so an answer starts within tens of ms of the bench's word
_d_GO_PY = r'''
import base64, os, select, socket, struct, sys, time
s = socket.create_connection(("127.0.0.1", 50001), timeout=3)
key = base64.b64encode(os.urandom(16)).decode()
s.sendall(("GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: "
           "%s\r\nSec-WebSocket-Version: 13\r\nUser-Agent: GoldCorpHF bench cw go\r\n\r\n" % key).encode())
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
    try:
        got = s.recv(65536)
    except (BlockingIOError, socket.timeout):
        got = b""
    if not got and not buf:
        return []
    buf += got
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


s.settimeout(0.3)
t0 = time.time()
while time.time() - t0 < 5 and not any(f.startswith("ready") for f in frames()):
    pass
s.setblocking(False)
print("ready", flush=True)
busy = None
tx = None


def heard():
    global busy, tx
    for f in frames():
        if f.startswith("trx:0,"):
            tx = f[6:].startswith("true")
            print("trx %s %.3f" % ("true" if tx else "false", time.time()), flush=True)
        if f.startswith("cw_macros_empty") and busy is not None:
            print("done %.3f" % time.time(), flush=True)
            busy = None


while True:
    rd, _, _ = select.select([sys.stdin, s], [], [], 0.5)
    if sys.stdin in rd:
        line = sys.stdin.readline()
        if not line or line.strip() == "quit":
            break
        line = line.rstrip("\n")
        if line.startswith("|rx|"):         # the radio's own TX over first (trx:0,false): a first text waits for it
            line, t1 = line[4:], time.time() + 1.5
            while tx and time.time() < t1:
                select.select([s], [], [], 0.02)
                heard()
        send("cw_macros:0,%s;" % line)
        print("sent %.3f" % time.time(), flush=True)
        busy = time.time()
    if s in rd:
        heard()
    if busy is not None and time.time() - busy > 90:
        print("late", flush=True)
        busy = None
s.close()
'''


class _d_TciCw:
    """_d_GO_PY on a radio, its TCI connection held: send(text) -> this computer's time of its 'sent', done() -> of
    its 'done'"""
    def __init__(self, r):
        self.r = r
        oa.ssh(r, f"cat > {_d_GO} <<'EOF'\n{_d_GO_PY}\nEOF")
        self.q = queue.Queue()
        self.p = subprocess.Popen(["ssh", "-4", "-o", "BatchMode=yes", f"root@{r.host}", f"python3 -u {_d_GO}"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                  bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()
        self.expect("ready", 12)

    def _read(self):
        for line in self.p.stdout:
            self.q.put((time.time(), line.strip()))
        self.q.put((time.time(), "eof"))

    def expect(self, word, secs):
        end = time.time() + secs
        seen = []
        while True:
            left = end - time.time()
            if left <= 0:
                raise Refused(f"{self.r.name}: the TCI CW program: no '{word}' within {secs:.0f} s (the radio's TX "
                              f"meanwhile: {seen[-6:]})")
            try:
                at, line = self.q.get(timeout=left)
            except queue.Empty:
                continue
            if line == "eof":
                raise Refused(f"{self.r.name}: the TCI CW program on the radio ended ('{word}' awaited)")
            if line.split()[:1] == [word]:
                return at
            if line.startswith("trx "):
                seen.append(line[4:])

    def send(self, text, after_rx=False):
        """text keyed (a comma as TCI's stand-in ~, tci_server.c cw_char): this computer's time it went. after_rx: once
        the radio's own TX is over (TCI refuses a client's first text while the radio transmits, tci_server.c
        cw_apply: the X6200's base keys the trainer's group at 0 W and holds TX the break-in time after it)"""
        while not self.q.empty():
            self.q.get_nowait()
        self.p.stdin.write(("|rx|" if after_rx else "") + text.replace(",", "~") + "\n")
        self.p.stdin.flush()
        return self.expect("sent", 5)

    def done(self, secs=60):
        return self.expect("done", secs)

    def close(self):
        try:
            self.p.stdin.write("quit\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()


def _d_state_until(r, want, limit, what):
    """Until the trainer's round (cfg? cwt_state) is one of want, read as fast as the remote answers: (state, this
    computer's time it was first read so)"""
    end = time.time() + limit
    last = None
    while True:
        try:
            last = str(bench.cfg_get(r, "cwt_state", timeout=3))
        except Refused as e:
            last = f"? ({e})"
        if last in want:
            return last, time.time()
        if time.time() > end:
            raise Refused(f"{r.name}: {what}: the trainer's round {last!r} after {limit:.0f} s")


def _d_stats_doc(level, chars):
    """A CW Trainer stats file (dialog_cw_trainer.c set_load): chars {character: (tries kept, mask of the right
    ones)}"""
    return {"date": 0, "best_score": 0, "best_wpm": 0, "tries": 0, "right": 0, "sec": 0,
            "chars": {c: [n, m] for c, (n, m) in chars.items()}, "copy": {"tries": 0, "right": 0, "sec": 0, "chars": {}}}


def _d_learn(r):
    """The trainer in Learn (its Mode key read, pressed round to it: the mode a GUI keeps from the last use)"""
    k = oa._to_label(r, r"^Mode", oa.CWT_NAMES)
    for _ in range(4):
        if "Learn" in oa._label(r, k):
            return
        oa.press(r, k, oa.CWT_NAMES, rest=0.8)
    raise Refused(f"{r.name}: the trainer's Mode reads {oa._label(r, k)!r}, never Learn")


def _d_trainer_reopen(o, n, r, doc, f=14040000):
    """The trainer closed, its stats file written as doc, opened again (it reads the file as it opens) in Learn, both
    radios on f CW again"""
    o.changing += 1
    try:
        bench.close_apps(r)
        oa.ssh(r, f"cat > {oa.CWT_FILE} <<'EOF'\n{json.dumps(doc)}\nEOF")
        r.send("open 115")
        r.wait("the CW Trainer", lambda: oa.win(r) == "CW Trainer", 10)
        time.sleep(1.0)
        bench.ensure(r, {"freq": f, "mode": 4})
        bench.ensure(o.r[_other(o, n)], {"freq": f, "mode": 4})
    finally:
        o.changing -= 1
    _d_learn(r)


def _d_round(o, r, go, answer, what):
    """One group: Start then Pause (oa._cwt_start: the group a second later, nothing after its result), the group
    from cwt_target once it has been keyed, answer(group) keyed by the held TCI program; the trainer's result: (group,
    answer, heard, right by its own count, seconds from the answer's end to the result, stats before, after)"""
    st0 = oa._cwt_stats(r)
    oa._cwt_start(r)
    oa._cwt_state(r, ("listen",), 40, f"{what}: the group keyed")
    g = str(bench.cfg_get(r, "cwt_target", timeout=3) or "")
    time.sleep(1.0)
    a = answer(g)
    go.send(a)
    t_done = go.done(60)
    _, t_res = _d_state_until(r, ("result", "ready"), 25, f"{what}: the answer {a!r} to {g!r}")
    h = oa._cwt_heard(r)
    st = oa._cwt_stats(r)
    if st.get("tries", 0) == st0.get("tries", 0):
        time.sleep(1.5)
        st = oa._cwt_stats(r)
    right = oa._cwt_judged(r.name, g, a, h, st0, st)
    o.st.ev(f"{r.name}: {what}: group {g!r}, keyed back {a!r}, heard {h!r} ({'right' if right else 'wrong'}), the "
            f"result {t_res - t_done:.2f} s after the answer's end", "conf")
    return g, a, h, right, round(t_res - t_done, 2)


def _d_timing_one(o, n, out):
    """One radio's answer timing (its trainer open in its TX session): see t_d_cwtrainer_timing"""
    r = o.r[n]
    CW = oa.CWT_NAMES
    # level 37 (. 0 , 9 1 in it), those five weak (0 of their last 20 right): they come up most
    lvl = 37
    doc = _d_stats_doc(lvl, {c: (20, 0 if c in ".0,91" else _d_FULL20) for c in _d_KOCH[:lvl]})
    _d_trainer_reopen(o, n, r, doc)
    go = _d_TciCw(r)
    try:
        # Start: 'due' a second, the hint the playing one; an E keyed meanwhile not taken; Replay: a second too
        k = oa._to_label(r, r"^Start", CW)
        oa.press(r, k, CW, rest=0.0)
        t_press = time.time()
        t_e = go.send("E")
        time.sleep(max(0.0, t_press + 0.45 - time.time()))
        if not oa._label(r, k).startswith("Pause"):
            raise Refused(f"{n}: after Start the key reads {oa._label(r, k)!r}")
        oa.press(r, k, CW, rest=0.0)                    # Pause: the group still comes, nothing after its result
        st, t_play = _d_state_until(r, ("playing", "listen", "result", "ready"), 4, "Start's group")
        hint = oa._cwt_hint(r)
        out["start_s"] = round(t_play - t_press, 2)
        out["e_sent_s"] = round(t_e - t_press, 2)
        if st != "playing" or not 0.7 <= out["start_s"] <= 1.6:
            raise Refused(f"{n}: Start: {st!r} {out['start_s']} s after the press, not 'playing' about 1 s on")
        if hint != _d_TRAINER_HINT_PLAY:
            raise Refused(f"{n}: while the group is due or plays the hint reads {hint!r}")
        oa._cwt_state(r, ("listen",), 30, "Start's group keyed")
        time.sleep(1.5)
        st, h = str(bench.cfg_get(r, "cwt_state", timeout=3)), oa._cwt_heard(r)
        if st != "listen" or h:
            raise Refused(f"{n}: the E keyed {out['e_sent_s']} s after Start (in the second before the group) was "
                          f"taken: the round {st!r}, heard {h!r}")
        if not oa._label(r, k).startswith("Replay"):
            raise Refused(f"{n}: waiting for the answer the key reads {oa._label(r, k)!r}, not Replay")
        oa.press(r, k, CW, rest=0.0)
        t_rp = time.time()
        # 'listen' is the round before the press: read 0.05 s after it on the X6100 (12-06), the press not yet taken
        st, t_play = _d_state_until(r, ("playing", "result"), 4, "Replay's group")
        out["replay_s"] = round(t_play - t_rp, 2)
        if st != "playing" or not 0.7 <= out["replay_s"] <= 1.6:
            raise Refused(f"{n}: Replay: {st!r} {out['replay_s']} s after the press, not 'playing' about 1 s on")
        oa._cwt_state(r, ("listen",), 30, "Replay's group keyed")
        g = str(bench.cfg_get(r, "cwt_target", timeout=3) or "")
        time.sleep(1.0)
        go.send(g)
        go.done(60)
        _d_state_until(r, ("result", "ready"), 25, "the answer after Replay")
        # whole answers at 10 WPM: the result at the last character (the decoder's ~8.5 dots), not after the silence;
        # a group ending in . 0 , 9 or 1 counted right
        rounds = []
        for _ in range(8):
            g, a, h, right, dt = _d_round(o, r, go, lambda x: x, "a whole answer")
            rounds.append((g, h, right, dt))
            if right and dt > 3.0:
                raise Refused(f"{n}: {g!r} keyed back whole: the result {dt} s after it, not at its last character")
            if len(rounds) >= 2 and any(x[2] and x[0][-1:] in ".0,91" for x in rounds):
                break
        out["whole"] = rounds
        if not any(x[2] and x[0][-1:] in ".0,91" for x in rounds):
            raise Refused(f"{n}: no group ending in . 0 , 9 or 1 counted right in {len(rounds)} rounds ({rounds})")
        # a short answer in Learn: ended by the decoder's word space after its last character (the decoder closes
        # every text with one, about 8 dots on), wrong; the silence (cwt_answer_ms) is for Calls, where a space does
        # not end the answer (MANUAL 'at a word space (Learn only), or when no new character comes'; 12-05: the test
        # had waited 30 dots here, the answers ended 0.8 s after)
        short = {}
        for label, ratio, wpm in (("10 WPM, Ratio 3", 3.0, 10), ("10 WPM, Ratio 4.5", 4.5, 10), ("20 WPM", 3.0, 20)):
            bench.cfg_set(r, "key_ratio", ratio)
            bench.cfg_set(r, "key_speed", wpm)
            time.sleep(0.5)
            g, a, h, right, dt = _d_round(o, r, go, lambda x: x[:-1], f"a short answer, {label}")
            short[label] = (g, h, dt)
            if right or len(h) >= len(g):
                raise Refused(f"{n}: {label}: {a!r} to {g!r} heard {h!r}, counted {'right' if right else 'wrong'}")
            if dt > 2.5:
                raise Refused(f"{n}: {label}: the short answer ended {dt} s after it, not at its word space ({short})")
        out["short"] = short
        bench.cfg_set(r, "key_ratio", 3.0)
        # a word space ends a Learn answer: its first character alone heard, wrong. Four rounds, each kept: 12-05 the
        # one round had '.' heard as no character before the space on both radios ('*', '*E'), where the host test's
        # decoder (tools/cw_trainer, the same keying) reads '.' and ',' alone; which characters, and how often, tell
        # the keying from the decoder
        spaces = []
        for _ in range(4):
            g, a, h, right, dt = _d_round(o, r, go, lambda x: x[0] + " " + x[1:], "a word space, 20 WPM")
            spaces.append((g, a, h, right, dt))
        out["space"] = spaces
        # what is judged: the space ended the answer at one character (none right, one heard). Which character the
        # decoder made of it is the decoder's: a six-element first character ('.' ',') came out '*' (no character)
        # at the start of the answer on both radios, 12-05 and 12-06, where it reads right later in a group; said,
        # with the GUI's 'no character for' line (morse_text.cpp), not failed here
        bad = [x for x in spaces if x[3] or len(x[2]) != 1]
        for x in spaces:
            if not x[3] and len(x[2]) == 1 and x[2] != x[0][:1]:
                o.st.ev(f"{n}: a word space: {x[0][:1]!r} heard as {x[2]!r} (the answer ended there): "
                        f"{_a_log_since(r, 0, 'cw decoder: no character')[-3:]}", "conf")
        # the X6100's answers are its factory base's sidetone (TCI CW under Train): 20 WPM edges 30-50 ms late, a dot
        # 86 ms with the gap after it bridged (txcore3-cw-keyer, d737ec7f). 12-06 its first round's '. 0' came out
        # 'H3' (the dahs short, the word space short of the decoder's 5 dots), the other three right; 12-05 '. 9' '*E'.
        # One round of four may go so on the X6100, none on the X6200
        if n == "x6100" and len(bad) == 1:
            o.st.ev(f"{n}: a word space: one round of four misread, the factory base's keying ({bad[0]})", "conf")
            bad = []
        if bad:
            raise Refused(f"{n}: a word space after the first character: {len(bad)} of {len(spaces)} rounds did not "
                          f"end the answer at that character alone (group, keyed, heard, right, s): {spaces}")
        # a group of one at 5 WPM answered at once: taken (a character begun within two dots of the group's end goes
        # with it instead, 'Your turn' staying: the decoder's run-in, out of the bench's reach, below)
        bench.cfg_set(r, "cwt_group", 1)
        bench.cfg_set(r, "key_speed", 5)
        time.sleep(0.5)
        oa._cwt_start(r)
        _d_state_until(r, ("playing",), 5, "the group of one")
        g = str(bench.cfg_get(r, "cwt_target", timeout=3) or "")
        _, t_listen = _d_state_until(r, ("listen",), 30, "the group of one keyed")
        # the X6200 still in TX the break-in time after the group (its base keys it at 0 W), where TCI refuses a
        # client's first text: 12-06 this answer was refused and never 'done'. A paddle keys at once; TCI's text the
        # moment the radio is back in RX, inside the two dots (0.48 s)
        t_sent = go.send(g, after_rx=True)
        go.done(60)
        wait_s = 30 * 1200 / 5 / 1000 + 0.5 + 2.5         # cwt_answer_ms at 5 WPM, and more
        time.sleep(wait_s)
        st, h = str(bench.cfg_get(r, "cwt_state", timeout=3)), oa._cwt_heard(r)
        out["two_dots"] = {"group": g, "begun_s": round(t_sent - t_listen, 2), "then": (st, h)}
        # what is judged: the answer keyed at once is not lost. TCI keys only once the radio is back in RX (the
        # X6200's break-in after the group) and 'listen' is read by polling, so the bench's answer begins later than
        # two dots (0.48 s) after the group's last element and is a character of its own: 12-06 the X6100's 'J' heard
        # right, the X6200's '.' as '*' (the start-of-answer misread said above), both taken. The run-in within two
        # dots is the decoder's (tools/cw_trainer: 'our M run into the user's K'), as a paddle keys it
        if st == "listen" and not h:
            # inside the two dots after all: run into the group, 'Your turn' stays (MANUAL); keyed again it counts
            go.send(g)
            go.done(60)
            _d_state_until(r, ("result", "ready"), 25, "the group of one keyed again")
            out["two_dots"]["again"] = oa._cwt_heard(r)
            if not out["two_dots"]["again"]:
                raise Refused(f"{n}: {g!r} keyed again after the run-in: nothing heard ({out['two_dots']})")
        elif st == "listen" or not h:
            raise Refused(f"{n}: {g!r} keyed {t_sent - t_listen:.2f} s after the group of one ended: {st!r}, heard "
                          f"{h!r} {wait_s:.0f} s on (the answer taken, or run into the group, wanted)")
        # the silence ends a short answer in Calls, where a space does not: Mode to Calls, a call keyed back a
        # character short: the result cwt_answer_ms (30 dots + 0.5 s, 3 s at least) after the decoder's last
        # character (8.5 dots after it ends), at the KEY Speed the call went at; Mode back to Learn after
        bench.cfg_set(r, "key_speed", oa.CWT_CALLS_WPM.get(n, 20))
        bench.cfg_set(r, "key_ratio", 3.0)
        time.sleep(0.5)
        km = oa._to_label(r, r"^Mode", CW)
        for _ in range(4):
            if "Calls" in oa._label(r, km):
                break
            oa.press(r, km, CW, rest=0.8)
        if "Calls" not in oa._label(r, km):
            raise Refused(f"{n}: Mode reads {oa._label(r, km)!r}, not Calls")
        try:
            oa._cwt_start(r)
            oa._cwt_state(r, ("listen",), 40, "Calls: the call keyed")
            g = str(bench.cfg_get(r, "cwt_target", timeout=3) or "")
            wpm = int(str(bench.cfg_get(r, "key_speed", timeout=3) or 20))
            time.sleep(1.0)
            go.send(g[:-1])
            t_done = go.done(60)
            _, t_res = _d_state_until(r, ("result", "ready"), 25, f"Calls: the answer {g[:-1]!r} to {g!r}")
            h, dt = oa._cwt_heard(r), round(t_res - t_done, 2)
            wait, dot = max(3.0, 30 * 1.2 / wpm + 0.5), 1.2 / wpm
            out["calls_short"] = {"call": g, "heard": h, "wpm": wpm, "ended_s": dt, "silence_s": round(wait, 2)}
            o.st.ev(f"{n}: Calls: {g!r} keyed back {g[:-1]!r}, heard {h!r}, the result {dt} s after the answer's end "
                    f"(the silence {wait:.2f} s at {wpm} WPM)", "conf")
            if h == g or not wait - 0.3 <= dt <= wait + 8.5 * dot + 1.8:
                raise Refused(f"{n}: Calls: a call a character short ended {dt} s after it, not the silence's "
                              f"{wait:.1f} s and the decoder's last character ({out['calls_short']})")
        finally:
            for _ in range(4):
                if "Learn" in oa._label(r, km):
                    break
                oa.press(r, km, CW, rest=0.8)
        # 'Listen...' on the screen right after Start
        bench.cfg_set(r, "key_speed", 20)
        time.sleep(1.0)
        k = oa._to_label(r, r"^Start", CW)
        oa.press(r, k, CW, rest=0.1)
        out["listen_seen"] = oa.ocr_has(oa.shot_text(o, r, "cw trainer listen")[1], "Listen")
        if oa._label(r, k).startswith("Pause"):
            oa.press(r, k, CW, rest=0.1)
        if not out["listen_seen"]:
            raise Refused(f"{n}: no 'Listen...' on the screen right after Start")
        _d_state_until(r, ("listen", "ready", "result"), 30, "the last group played")
    finally:
        go.close()


def t_d_cwtrainer_timing(o):
    """The CW Trainer's Learn answers on each radio in turn (its sidetone at 0 W, the other listening; its stats file
    and settings put back): Start and Replay play the group a second after the press ('due', then 'playing', the hint
    'The radio keys the group'), 'Listen...' on the screen; an E keyed in that second is not taken; a whole answer at
    10 WPM ends at its last character (the result within 3 s of it), a group ending in . 0 , 9 or 1 counted right; an
    answer a character short ends at the decoder's word space after it (within 2.5 s at 10 WPM, Ratio 3 and 4.5, and
    20 WPM), wrong; in Calls (where a space does not end it) a call a character short ends after the silence, 30 dots
    and half a second, 3 s at least; a word space ends a Learn answer at its first character (wrong); a group of one
    at 5 WPM answered as soon as TCI may key: taken, not lost after the group (begun within two dots it would run into
    the group, 'Your turn' staying, keyed again counting: the decoder's run-in, tools/cw_trainer)"""
    res = {}
    errs = {}
    try:
        for n in (H.A, H.B):
            out = res.setdefault(n, {})
            try:
                with o.step(f"{n}: Start and Replay a second on, the E in it not taken, the answers' ends, the word "
                            f"space, two dots, Listen...") as s:
                    with oa.trainer_on(o, n, f"cwtrainer-whole-timing {n}",
                                       {"cwt_level": 37, "cwt_group": 2, "key_speed": 10, "key_ratio": 3.0}):
                        _d_timing_one(o, n, out)
                    s.confirm(str(out))
            except Refused as e:
                errs[n] = str(e)
        if errs:
            return False, "; ".join(errs.values()), res
        return True, f"the trainer's answer timing on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# Learn's weighting, each case a stats file (level 5: K M R S U, U the newest): what it gives, and the share it must
# give (dialog_cw_trainer.c newest_extra: (20 - n) / 60 of the places while the newest is under 20 tries; char_weight:
# untried 60, else 10 + 2 x (100 - % right) + (20 - tries))
_d_KOCH_CASES = [
    ("the newest untried", {c: (20, _d_FULL20) for c in "KMRS"}, "U", 0.55, None),            # 0.73 expected
    ("the newest past its 20 tries, all alike", {c: (20, _d_FULL20) for c in "KMRSU"}, None, None, (0.10, 0.32)),
    ("K weak (10 of its last 20)", dict({c: (20, _d_FULL20) for c in "MRSU"}, K=(20, 0x55555)), "K", 0.55, None),
    ("M little tried (5 tries)", dict({c: (20, _d_FULL20) for c in "KRSU"}, M=(5, 0x1F)), "M", 0.28, None),
]
_d_KOCH_GROUPS = 40


def _d_sample(o, r, groups):
    """groups groups of the trainer's Learn chosen by Skip (each played at KEY Speed, its end awaited: no keying run
    on): the characters, counted"""
    CW = oa.CWT_NAMES
    k = oa._to_label(r, r"^Skip$", CW)
    seen = []
    for _ in range(groups):
        oa.press(r, k, CW, rest=0.0)
        _d_state_until(r, ("playing",), 3, "a Skip's group keyed")
        g = str(bench.cfg_get(r, "cwt_target", timeout=3) or "")
        seen.append(g)
        _d_state_until(r, ("listen", "ready", "result"), 8, "a Skip's group played")
    return seen


def t_d_cwtrainer_koch(o):
    """The CW Trainer's Learn (Koch) on each radio in turn (its sidetone at 0 W, the other listening; its stats file
    and settings put back), level 5 (K M R S U), groups of 5 chosen by Skip at 50 WPM, 200 characters a case from a
    stats file of its own: every group of the level's characters; the newest untried comes up in most places (55 % or
    more; it is about 73 %), past its 20 tries as often as the rest (10-32 % each); a weak one (K at 50 %) in most
    places; a little-tried one (M, 5 tries) more than any other (28 % or more). Stats shows the last 20 tries (its hint;
    the K tile's 50 % read, kept); a group keyed back by TCI CW is checked by the decoder (right, the file's arrays 20
    tries at most)"""
    res = {}
    errs = {}
    try:
        for n in (H.A, H.B):
            out = res.setdefault(n, {})
            try:
                with oa.trainer_on(o, n, f"cwtrainer-whole-koch {n}", {"cwt_level": 5, "cwt_group": 5,
                                                                      "key_speed": 50}) as (r, watch):
                    for label, chars, who, least, band in _d_KOCH_CASES:
                        with o.step(f"{n}: {label}: {_d_KOCH_GROUPS} groups by Skip") as s:
                            _d_trainer_reopen(o, n, r, _d_stats_doc(5, chars))
                            groups = _d_sample(o, r, _d_KOCH_GROUPS)
                            text = "".join(groups)
                            if any(len(g) != 5 for g in groups) or set(text) - set("KMRSU"):
                                raise Refused(f"{n}: {label}: groups {groups[:6]}...: not 5 of K M R S U each")
                            share = {c: round(text.count(c) / len(text), 3) for c in "KMRSU"}
                            out[label] = share
                            if who and share[who] < least:
                                raise Refused(f"{n}: {label}: {who} in {share[who]:.0%} of the places, not {least:.0%} or "
                                              f"more ({share})")
                            if who == "M" and any(share["M"] <= share[c] for c in "KRSU"):
                                raise Refused(f"{n}: {label}: M not the most frequent ({share})")
                            if band and not all(band[0] <= v <= band[1] for v in share.values()):
                                raise Refused(f"{n}: {label}: not alike ({share}, each {band} wanted)")
                            s.confirm(str(share))
                    with o.step(f"{n}: Stats: the last 20 tries (the hint, K's tile 50 %); Back") as s:
                        oa.press_label(r, r"^Stats$", oa.CWT_NAMES, rest=1.0)
                        hint = oa._cwt_hint(r)
                        txt = oa.shot_text(o, r, "cw trainer stats", box=oa.WINDOW_BOX, psm=6)[1]
                        out["stats"] = {"hint": hint, "k_50": bool(re.search(r"5[0O@]\s?%", txt))}
                        oa.press_label(r, r"^Back$", oa.CWT_NAMES, rest=1.0)
                        if hint != _d_TRAINER_HINT_STATS:
                            raise Refused(f"{n}: Stats' hint reads {hint!r}")
                        s.confirm(str(out["stats"]))
                    with o.step(f"{n}: a group at 20 WPM keyed back by TCI CW: the decoder checks it, right") as s:
                        bench.cfg_set(r, "key_speed", 20)
                        bench.cfg_set(r, "cwt_group", 3)
                        time.sleep(0.5)
                        rounds = []
                        for _ in range(oa.CWT_TRIES):
                            st0 = oa._cwt_stats(r)
                            g, a, st = oa._cwt_round(o, r, start=True)
                            if set(g) - set("KMRSU"):
                                raise Refused(f"{n}: level 5's group {g!r}")
                            h = oa._cwt_heard(r)
                            rounds.append((g, h))
                            if oa._cwt_judged(n, g, a, h, st0, st):
                                break
                        else:
                            raise Refused(f"{n}: none of {oa.CWT_TRIES} answers heard right ({rounds})")
                        lens = {c: v[0] for c, v in (st.get("chars") or {}).items() if isinstance(v, list)}
                        if any(x > 20 for x in lens.values()):
                            raise Refused(f"{n}: a character keeps more than its last 20 tries: {lens}")
                        out["decoder"] = rounds
                        s.confirm(str(rounds))
            except Refused as e:
                errs[n] = str(e)
        if errs:
            return False, "; ".join(errs.values()), res
        return True, f"Learn's groups and weighting on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


_d_OWN_RANGES = "/mnt/tx_ranges.conf"
_d_OWN_LIST = "7.000-7.100\n14.000-14.100\n"


def _d_owner_ok(name, what):
    """A risk of the test's own, refused till the owner makes ~/.config/x6x00-bench/owner_ok_NAME (NOT RUN)"""
    if not os.path.exists(os.path.join(bench.STATE, f"owner_ok_{name}")):
        raise Refused(f"needs the owner's word: {what} (owner_ok_{name} not there)")


_d_GUI_LOG = "/tmp/x6100_log.txt"


def _d_sends(r):
    """How many sends r's CW keyer has made (the GUI log's 'cw_encoder: N key edges' lines, one at each send's end):
    the X6100 sounds the trainer's sidetone without going into TX (only the X6200's base keys at 0 W for it, #127), so
    its TX history shows none of it (12-05: 'the group keyed nothing' while its log had 8 key edges)"""
    return int(oa.ssh(r, f"grep -c 'cw_encoder: [0-9]* key edges' {_d_GUI_LOG} || true").strip() or 0)


def _d_keyed(r, t0, e0, wait=0.0):
    """r's group keyed since t0: a new send in the keyer's log (e0 before), and on the X6200 an over as well; wait s
    for the send's line (written at its end)"""
    import orch_cable as oc
    end = time.time() + wait
    while True:
        sends = _d_sends(r) - e0
        if sends > 0 or time.time() >= end:
            break
        time.sleep(0.5)
    over = bool(oc.tx_spans(r, t0))
    return {"sends": sends, "over": over, "keyed": sends > 0 and (over or r.name != H.B)}


def _d_band_modes(o, hz, modes):
    """Both radios' dials to hz, the mode there set (modes: {name: mode}; their band memories keep it): {name: the mode
    found there}. A dial moved into another band memory brings that memory's mode, and the trainer ends when the mode
    leaves CW: 14.250 is '20m SSB' (USB), 14.040 '20m CW' (sql/params.sql)"""
    o.changing += 1
    try:
        for x in o.r.values():
            bench.ensure(x, {"freq": hz})
        time.sleep(1.0)
        was = {m: int(x.state.get("mode", -1)) for m, x in o.r.items()}
        for m, x in o.r.items():
            if modes.get(m) is not None:
                bench.ensure(x, {"mode": modes[m]})
    finally:
        o.changing -= 1
    return was


def _d_refused(o, r, t0, mhz, why):
    """The trainer's Start refused where it may not key: 'No TX on <mhz> MHz' and why (msg lines), nothing keyed (no
    over, no send in the keyer's log)"""
    import orch_cable as oc
    e0 = _d_sends(r)
    oa._cwt_start(r)
    said = oa.wait_msg(r, t0, rf"No TX on {re.escape(mhz)} MHz", 8)
    reason = oa.wait_msg(r, t0, why, 4)
    time.sleep(2.0)
    if oc.tx_spans(r, t0) or r.state.get("tx"):
        raise Refused(f"{r.name}: {said!r}, yet it keyed")
    sends = _d_sends(r) - e0
    if sends:
        raise Refused(f"{r.name}: {said!r}, yet its keyer sent {sends} time(s) (its sidetone)")
    return said, reason


def _d_refusals_one(o, n, out):
    """One radio's trainer refused where it may not key: South Korea's ranges, the own list, the X6200's receive only"""
    import orch_cable as oc
    import suite_air_a as aa
    r = o.r[n]
    with o.step(f"{n}: TX ranges South Korea, 7.250 MHz CW: Start refused, nothing keyed") as s:
        with oa.cfg_kept(r, {"tx_ranges": 1}):
            with oa.trainer_on(o, n, f"cwtrainer-whole kr {n}", {"cwt_level": 2, "cwt_group": 2}, f=7250000):
                out["kr"] = _d_refused(o, r, time.time(), "7.250", r"TX ranges: Settings > TX Cal")
        s.confirm(str(out["kr"]))
    with o.step(f"{n}: the own list 7.000-7.100 and 14.000-14.100: a group sounds on 14.040, Start refused on "
                f"14.250") as s:
        was = {n: str(oa.cfg(r, "tx_ranges"))}
        modes = None
        try:
            # CW in 14.250's band memory ('20m SSB', USB) on both first: the dial moved there with the trainer open
            # brought USB and closed it (12-05); the memories' own modes put back after
            modes = _d_band_modes(o, 14250000, {m: 4 for m in o.r})
            out["modes_14250"] = modes
            with oa.file_kept(r, _d_OWN_RANGES):
                oa.ssh(r, f"printf '%s' '{_d_OWN_LIST}' > {_d_OWN_RANGES} && sync")
                ans = aa.cfg_sock(r.host, {"cmd": "disp_set", "text": "tx_ranges", "val": 2})
                if ans.get("t") != "ok" or str(oa.cfg(r, "tx_ranges")) != "2":
                    raise Refused(f"{n}: Own list not chosen: {ans}")
                with oa.trainer_on(o, n, f"cwtrainer-whole own {n}", {"cwt_level": 2, "cwt_group": 2}):
                    t0 = time.time()
                    e0 = _d_sends(r)
                    oa._cwt_start(r)
                    oa._cwt_state(r, ("listen",), 30, "a group inside the own list")
                    out["inside"] = _d_keyed(r, t0, e0, wait=5.0)
                    if not out["inside"]["keyed"]:
                        raise Refused(f"{n}: inside the own list (14.040) the group keyed nothing ({out['inside']})")
                    # an answer: the round ends, its key reads Start again. The trainer takes it from its decoder:
                    # a lone E (one dit, no speed to go by) went unheard on the X6200 (round 'listen' 20 s after,
                    # 12-06 22:00), so a word, keyed once more if the round goes on
                    for k in range(2):
                        p = oa._tci_cw(r, "TEST", 20)
                        try:
                            p.wait(timeout=30)
                        except subprocess.TimeoutExpired:
                            p.kill()
                        try:
                            oa._cwt_state(r, ("result", "ready"), 10 if k == 0 else 20,
                                          "the answer inside the own list")
                            break
                        except Refused:
                            if k:
                                raise
                            o.st.ev(f"{n}: the trainer's round still 'listen' 10 s after the answer: keyed again",
                                    "radio")
                    o.changing += 1
                    try:
                        for x in o.r.values():
                            bench.ensure(x, {"freq": 14250000, "mode": 4})
                    finally:
                        o.changing -= 1
                    if oa.win(r) != "CW Trainer":
                        raise Refused(f"{n}: on 14.250 the trainer is gone ({oa.win(r)!r})")
                    out["own"] = _d_refused(o, r, time.time(), "14.250", r"TX ranges: Settings > TX Cal")
        finally:
            _mod("orch_tx_rules")._ranges_back(o, was)
            if modes:
                _d_band_modes(o, 14250000, modes)
        s.confirm(str({k: out[k] for k in ("inside", "own", "modes_14250")}))
    if n != "x6200":
        return
    with o.step(f"{n}: receive only (100.000 MHz, FM broadcast): Start refused 'Receive only there', nothing keyed") as s:
        # CW in 100 MHz's band memory first (its own mode, WFM, came with the dial and closed the trainer, 12-05), as
        # for 14.250; the memory's mode put back after, the trainer closed
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                         "cwtrainer-whole: the X6200 alone on 100 MHz (the X6100 tunes none of it)"):
            mode100 = None
            o.changing += 1
            try:
                bench.ensure(r, {"freq": 100000000})
                time.sleep(1.0)
                mode100 = int(r.state.get("mode", -1))
                bench.ensure(r, {"mode": 4})
                bench.ensure(r, {"freq": 14040000, "mode": 4})
            finally:
                o.changing -= 1
            out["mode_100"] = mode100
            try:
                with oa.trainer_on(o, n, f"cwtrainer-whole rx-only {n}", {"cwt_level": 2, "cwt_group": 2}):
                    o.changing += 1
                    try:
                        bench.ensure(r, {"freq": 100000000, "mode": 4})
                    finally:
                        o.changing -= 1
                    try:
                        if oa.win(r) != "CW Trainer":
                            raise Refused(f"{n}: on 100 MHz CW the trainer is gone ({oa.win(r)!r}, mode "
                                          f"{r.state.get('mode')}, the memory's {mode100})")
                        out["rx_only"] = _d_refused(o, r, time.time(), "100.000", r"Receive only there")
                    finally:
                        o.changing += 1
                        try:
                            bench.ensure(r, {"freq": 14040000, "mode": 4})
                        finally:
                            o.changing -= 1
            finally:
                if mode100 is not None and mode100 not in (-1, 4):
                    o.changing += 1
                    try:
                        bench.ensure(r, {"freq": 100000000})
                        time.sleep(1.0)
                        bench.ensure(r, {"mode": mode100})
                        bench.ensure(r, {"freq": 14040000, "mode": 4})
                    finally:
                        o.changing -= 1
        s.confirm(str(out["rx_only"]))


def t_d_cwtrainer_refusals(o):
    """The CW Trainer where its key is refused, each radio in turn (nothing keyed there; inside, its sidetone at 0 W):
    TX ranges South Korea on 7.250 MHz: 'No TX on 7.250 MHz', 'TX ranges: Settings > TX Cal'; the own list
    (7.000-7.100, 14.000-14.100, kept and put back): a group sounds on 14.040, refused on 14.250 the same way; the
    X6200 on 100.000 MHz (receive only): 'No TX on 100.000 MHz', 'Receive only there'. Not here: sounding outside the
    amateur bands (cwtrainer-whole-off-band, the owner's word)"""
    res = {}
    errs = {}
    try:
        for n in (H.A, H.B):
            out = res.setdefault(n, {})
            try:
                _d_refusals_one(o, n, out)
            except Refused as e:
                errs[n] = str(e)
        if errs:
            return False, "; ".join(errs.values()), res
        return True, f"the trainer refused where it may not key, on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)
        try:
            oa.align(o, 14040000, 4)
        except Refused:
            pass


def t_d_cwtrainer_off_band(o):
    """The whole of 'where the trainer sounds', each radio in turn: its refusals (t_d_cwtrainer_refusals), then outside
    the amateur bands where the radio transmits (9.500 MHz CW, both radios there): the trainer keeps sounding, its
    group keyed (the sidetone at 0 W: the X6200's base goes into TX at 0 W for it, #127) and a TCI answer decoded and
    judged; the PTT pressed there keys nothing. Needs the owner's word (owner_ok_trainer_off_band): the bench keys
    nothing outside the amateur bands, not even at 0 W, without it"""
    _d_owner_ok("trainer_off_band", "the CW Trainer's 0 W sidetone keyed on 9.500 MHz, outside the amateur bands")
    import orch_cable as oc
    res = {}
    errs = {}
    try:
        for n in (H.A, H.B):
            out = res.setdefault(n, {})
            try:
                _d_refusals_one(o, n, out)
                with o.step(f"{n}: 9.500 MHz CW: a group sounds and an answer is judged; the PTT keys nothing") as s:
                    with oa.trainer_on(o, n, f"cwtrainer-whole off-band {n}", {"cwt_level": 2, "cwt_group": 2}) as (r, w):
                        o.changing += 1
                        try:
                            for x in o.r.values():
                                bench.ensure(x, {"freq": 9500000, "mode": 4})
                        finally:
                            o.changing -= 1
                        if oa.win(r) != "CW Trainer":
                            raise Refused(f"{n}: on 9.500 MHz the trainer is gone ({oa.win(r)!r})")
                        t0 = time.time()
                        e0 = _d_sends(r)
                        st0 = oa._cwt_stats(r)
                        g, a, st = oa._cwt_round(o, r, start=True)
                        h = oa._cwt_heard(r)
                        oa._cwt_judged(n, g, a, h, st0, st)
                        if not _d_keyed(r, t0, e0)["keyed"]:
                            raise Refused(f"{n}: the group on 9.500 MHz keyed nothing (no sidetone)")
                        time.sleep(1.0)
                        t1 = time.time()
                        n0 = len(r.errs)
                        r.send(f"key PTT 1 {o.hold()}")
                        time.sleep(2.0)
                        r.send("key PTT 0")
                        time.sleep(0.5)
                        if oc.tx_spans(r, t1):
                            raise Refused(f"{n}: the PTT on 9.500 MHz keyed it")
                        out["off_band"] = {"group": g, "heard": h, "ptt": r.errs[n0:][-1:]}
                        o.changing += 1
                        try:
                            for x in o.r.values():
                                bench.ensure(x, {"freq": 14040000, "mode": 4})
                        finally:
                            o.changing -= 1
                    s.confirm(str(out["off_band"]))
            except Refused as e:
                errs[n] = str(e)
        if errs:
            return False, "; ".join(errs.values()), res
        return True, f"the trainer outside the bands and where it may not key, on both: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        for r in o.r.values():
            try:
                r.send("key PTT 0")
            except Exception:  # noqa: BLE001
                pass
        oa.home_both(o)
        try:
            oa.align(o, 14040000, 4)
        except Refused:
            pass


# ---- ghostnet-whole-reminder: the first press, N minutes before, any screen, never during TX ----

_d_GN = "/mnt/ghostnet.conf"
_d_GN_LOOK_S = 20.0                     # ghostnet_gui.c LOOK_MS: the reminder looks at the clock every 20 s
_d_GN_REGION_NET = {1: "EU", 2: "NA", 3: "AU"}      # ghostnet.c ghostnet_region_net
_d_GN_AT_PY = ("import math,time\nnow=time.time()\nM=math.ceil((now+{ahead})/60)*60\nt=time.localtime(M)\n"
               "print(int(M),(t.tm_wday+1)%7,t.tm_hour,t.tm_min)")


def _d_gn_write(r, text):
    """ghostnet.conf as text, put in place by a rename (a new file: the GUI reads it again, as after the web page)"""
    oa.ssh(r, f"cat > {_d_GN}.bench <<'EOF'\n{text}EOF\nmv {_d_GN}.bench {_d_GN}")


def _d_gn_own(name, dow, hh, mm, remind_min=None):
    lines = ["remind=1"] + ([f"remind_min={remind_min}"] if remind_min is not None else []) + [
        "nets=OWN", "own_on=1", f"own_name={name}", f"own_day={dow}", f"own_time={hh:02d}:{mm:02d}", "own_min=30",
        "own_khz=7107", "own_mode=JS8"]
    return "\n".join(lines) + "\n"


def _d_gn_at(r, ahead):
    """The first minute boundary at least ahead s on r's clock: (its epoch, weekday 0 = Sunday, hour, minute in the
    radio's own zone, /mnt/tz.conf as the GUI takes it)"""
    out = oa.ssh(r, 'TZ="$(cat /mnt/tz.conf 2>/dev/null || echo UTC0)" python3 -c '
                 + shlex.quote(_d_GN_AT_PY.format(ahead=ahead)))
    m, dow, hh, mm = (int(x) for x in out.split())
    return m, dow, hh, mm


def _d_gn_said(r, t0, name):
    """[(this computer's time, text)] of r's GhostNet reminders of name since t0"""
    rx = re.compile(rf"GhostNet {re.escape(name)} in (\d+) min")
    with r.lock:
        return [(at, t) for at, t in r.msgs if at >= t0 and rx.search(t)]


def _d_gn_wait(r, t0, name, until):
    while time.time() < until:
        got = _d_gn_said(r, t0, name)
        if got:
            return got[0]
        time.sleep(0.2)
    return None


def _d_gn_first_press(o, n):
    """n's JS8 > Freq > GhostNet popup with no net chosen and the reminder off: the first press of its Reminder row
    turns it on and chooses the IARU region's weekly net (ghostnet.conf)"""
    import orch_cable as oc
    import suite_cover_a as ca
    r, other = oa._js8_alone(o, n)
    _d_gn_write(r, "remind=0\nnets=\n")
    region = ca.cfg(r.host, {"cmd": "digi_lists"}).get("region")
    want = _d_GN_REGION_NET.get(region)
    with oc.session(o, f"ghostnet-whole {n}", [n], int(r.state.get("freq", 0))):
        oc.role(o, n)
        oa._js8_freq_popup(o, r)
        oa._fq_go(r, oa.FQ["GN_MORE"])
        p, txt = oa.popup_text(o, r, "ghostnet popup, no net chosen")
        if not (oa.ocr_has(txt, "Reminder") or oa.ocr_has(txt, "Translate")) or not oa.ocr_has(txt, "RTTY"):
            raise Refused(f"{n}: GhostNet's popup not on the screen ({' '.join(txt.split())[:140]!r})")
        oa.press(r, "MFK", oa.JS8_NAMES, rest=1.2)      # the popup opens with its Reminder row in focus
        conf = oa.ssh(r, f"cat {_d_GN}")
        remind = re.search(r"^remind=(\d)", conf, re.M)
        nets = re.search(r"^nets=(.*)$", conf, re.M)
        got = (remind.group(1) if remind else None, nets.group(1).strip() if nets else None)
        if got[0] != "1" or not got[1] or (want and got[1] != want):
            raise Refused(f"{n}: the first Reminder press left remind {got[0]}, nets {got[1]!r} (region {region}: "
                          f"{want!r} wanted)")
    o.changing += 1
    try:
        bench.close_apps(r)
        bench.ensure(other, {"freq": int(r.state.get("freq", 0)), "mode": int(r.state.get("mode", 2))})
    finally:
        o.changing -= 1
    return {"region": region, "nets": got[1]}


def _d_gn_quiet(r, secs=13.0, limit=60.0):
    """Until r's message box has said nothing for secs (a reminder stays 12 s; one said after it waits its turn, and
    its arrival would no longer give the look's time)"""
    end = time.time() + limit
    while time.time() < end:
        with r.lock:
            last = max([at for at, _ in r.msgs] or [0])
        if time.time() - last >= secs:
            return
        time.sleep(0.5)


def _d_gn_log_tick(r, name, secs=40.0):
    """The GUI's log line of name's reminder (ghostnet_gui.c: 'GhostNet reminder: NAME (OWN) at ...'): its LVGL tick
    (s), None when it is not there within secs"""
    end = time.time() + secs
    while True:
        out = oa.ssh(r, f"grep 'GhostNet reminder: {name} ' /tmp/x6100_log.txt | tail -n 1; true")
        m = re.search(r"\((\d+\.\d+),", out)
        if m:
            return float(m.group(1))
        if time.time() > end:
            return None
        time.sleep(3)


def _d_gn_tx_hold(o, n, l, out):
    """n's reminder due while n transmits (0.1 W into the cable at USB 14.200, l listening): held back, said after.
    The looks' phase first, from a net due at once (its message, and its line in the GUI's log for the log's clock);
    then a net reminded 2 min before, its first look while due inside the over. Judged by the message's arrival and by
    the reminder's own time in the GUI's log, so a message the box held back is not taken for the reminder's"""
    import orch_cable as oc
    r = o.r[n]
    _d_gn_write(o.r[l], "remind=0\nnets=\n")
    _d_gn_quiet(r)
    off = oa._clock_off(r)
    m1, dow, hh, mm = _d_gn_at(r, 75)
    t_w = time.time()
    _d_gn_write(r, _d_gn_own("BENCHP", dow, hh, mm, remind_min=5))
    got = _d_gn_wait(r, t_w, "BENCHP", t_w + _d_GN_LOOK_S + 6)
    if not got:
        raise Refused(f"{n}: a net due at once (start {m1 - off - time.time():.0f} s on, reminded 5 min before) not "
                      f"said within {_d_GN_LOOK_S + 6:.0f} s")
    tick0 = got[0] - 0.05
    m2, dow, hh, mm = _d_gn_at(r, 120 + 100)
    e = m2 - 120 - off                                  # due from here (this computer's clock)
    _d_gn_write(r, _d_gn_own("BENCHT", dow, hh, mm, remind_min=2))
    tick = tick0 + _d_GN_LOOK_S * math.ceil((e - 0.5 - tick0) / _d_GN_LOOK_S)    # its first look while it is due
    ks = tick - 6.0
    out["plan"] = {"due_in_s": round(e - time.time()), "look_in_s": round(tick - time.time()), "key_s": 12}
    if ks - time.time() < 60:
        raise Refused(f"{n}: the look at {tick - time.time():.0f} s on leaves no time for the over's set-up")
    time.sleep(max(0.0, ks - 60 - time.time()))
    keyed = {}

    def body(watch):
        left = ks - time.time()
        if left < -0.5:
            raise Refused(f"the over's set-up ran {-left:.1f} s past its key time")
        time.sleep(max(0.0, left))
        keyed["on"] = time.time()
        bench.tci_send(r, [[1000, 12.0]], max_s=14.0, watch=watch)
        keyed["off"] = time.time()
    H.over(o, n, l, 14200000, 2, f"ghostnet-whole {n} on the air at the reminder's look", body)
    spans = oc.tx_spans(r, ks - 2)
    if not any(a <= tick - 1.5 and (b or 1e18) >= tick + 1.5 for a, b in spans):
        raise Refused(f"{n}: not on the air over the look at {tick:.1f} "
                      f"({[(round(a, 1), b and round(b, 1)) for a, b in spans]})")
    tx_end = max((b or time.time()) for a, b in spans)
    early = [t for at, t in _d_gn_said(r, t_w, "BENCHT") if at <= tx_end + 0.3]
    if early:
        raise Refused(f"{n}: said while it transmitted: {early}")
    after = _d_gn_wait(r, t_w, "BENCHT", tick + _d_GN_LOOK_S + 15)
    if not after:
        raise Refused(f"{n}: the reminder held back by the over never came after it "
                      f"({tick + _d_GN_LOOK_S + 15 - tx_end:.0f} s waited)")
    out["held"] = {"said": after[1], "after_tx_s": round(after[0] - tx_end, 1)}
    # the reminder's own time: its log line's tick, on this computer's clock by BENCHP's (its line and its message)
    tp, tt = _d_gn_log_tick(r, "BENCHP"), _d_gn_log_tick(r, "BENCHT")
    if tp is None or tt is None:
        raise Refused(f"{n}: the GUI's log has no 'GhostNet reminder:' line for BENCHP ({tp}) or BENCHT ({tt})")
    fired = tt + (got[0] - tp)
    out["held"]["fired_after_tx_s"] = round(fired - tx_end, 1)
    if fired < tx_end - 0.5:
        raise Refused(f"{n}: by the GUI's log the reminder was made {tx_end - fired:.1f} s before the over ended (the "
                      f"box showed it after): not held back")


def t_d_ghostnet(o):
    """GhostNet's reminder on both (ghostnet.conf and JS8's switches kept and put back): the popup's Reminder row
    pressed with no net chosen turns it on and chooses the IARU region's weekly net (NA in Region 2); an own net with no
    reminder time set (10 min, the default) is said 'GhostNet BENCHD in 10 min, JS8 7.107' within a look (20 s) of ten
    minutes before it and never earlier, on the X6100 on the Sentry's A and the X6200 with Bands open (any screen); each
    radio in turn transmitting (0.1 W into the cable, the other listening) when a reminder falls due: none while on the
    air, said at the next look after"""
    res = {}
    try:
        with oa.js8_kept(o, files=(_d_GN,)):
            for n in (H.A, H.B):
                with o.step(f"{n}: GhostNet's popup, no net chosen: the first Reminder press chooses the region's") as s:
                    res[f"first {n}"] = _d_gn_first_press(o, n)
                    s.confirm(str(res[f"first {n}"]))
            with o.step("an own net 10 min (the default) and ~1 min ahead on both, the X6100 on A, the X6200 in "
                        "Bands: said at ten minutes before, not earlier") as s:
                oa.home_both(o)
                xb = o.r[H.B]
                o.changing += 1
                try:
                    xb.send("open 119")
                    xb.wait("Bands", lambda: oa.win(xb) == "Bands", 10)
                    bench.ensure(xb, {"freq": int(o.r[H.A].state.get("freq", 0)),
                                      "mode": int(o.r[H.A].state.get("mode", 2))})
                finally:
                    o.changing -= 1
                due, t_w = {}, {}
                for n, r in o.r.items():
                    off = oa._clock_off(r)
                    m, dow, hh, mm = _d_gn_at(r, 600 + 45)
                    due[n] = m - 600 - off
                    t_w[n] = time.time()
                    _d_gn_write(r, _d_gn_own("BENCHD", dow, hh, mm))
                got = {}
                for n, r in o.r.items():
                    x = _d_gn_wait(r, t_w[n], "BENCHD", due[n] + _d_GN_LOOK_S + 6)
                    if not x:
                        raise Refused(f"{n}: no reminder within {_d_GN_LOOK_S + 6:.0f} s of ten minutes before the net")
                    if x[0] < due[n] - 1.5:
                        raise Refused(f"{n}: said {due[n] - x[0]:.0f} s before ten minutes before the net: {x[1]!r}")
                    if not re.search(r"in 10 min, JS8 7\.107", x[1]):
                        raise Refused(f"{n}: said {x[1]!r}")
                    got[n] = {"said": x[1], "after_due_s": round(x[0] - due[n], 1), "screen": oa.win(r) or "Sentry"}
                if not got[H.B]["screen"].startswith("Bands"):
                    raise Refused(f"the X6200 left Bands meanwhile ({got[H.B]['screen']!r})")
                res["default"] = got
                s.confirm(str(got))
            oa.home_both(o)
            for n in (H.A, H.B):
                l = _other(o, n)
                out = res.setdefault(f"tx {n}", {})
                with o.step(f"{n} on the air (0.1 W, {l} listening) when its reminder falls due: held, said after") as s:
                    _d_gn_tx_hold(o, n, l, out)
                    s.confirm(str(out))
        return True, (f"GhostNet's reminder: the first press {res[f'first {H.A}']}; 10 min before on any screen "
                      f"{res['default']}; held through an over {res[f'tx {H.A}']}, {res[f'tx {H.B}']}"), res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


COVERS_D = {
    "channels-whole-open": (["channels-open"], []),
    "channels-whole-defaults": (["channels-default-list"], []),
    "channels-whole-edit": (["channels-add-delete-edit-drag"], []),
    "channels-whole-handmic": (["channels-hand-mic-keys"], []),
    "cb-whole-save-scan": (["cb-save-scan"], []),
    "hfair-whole-save-scan": (["hfair-save-scan"], []),
    "onair-whole-save-channel": (["onair-save-channel"], []),
    "cwtrainer-whole-timing": (["cwtrainer-answer-timing"], []),
    "cwtrainer-whole-koch": (["cwtrainer-learn-koch"], []),
    "cwtrainer-whole-refusals": ([], ["cwtrainer-out-of-band"]),
    "cwtrainer-whole-off-band": (["cwtrainer-out-of-band"], []),
    "ghostnet-whole-reminder": (["ghostnet-reminder"], []),
}


def tests_d(Test, A, B):
    vk = oa._vfo_kept
    return [
        Test("channels-whole-open", "both RX", "the CHANNELS window by open 124, APP 2:6 and the hand mic's V/M; its "
             "rows (name or CHANNEL n, frequency, mode) as GET /api/channels (OCR)", vk(t_d_channels_open), 150),
        Test("channels-whole-defaults", "both RX", "no channels file: the window writes the presets (NAVTEX, SHANNON "
             "VOLMET, DWD RTTY, DWD and GYA WeFax) and the web lists exactly them; the file put back",
             vk(t_d_channels_defaults), 60),
        Test("channels-whole-edit", "both RX", "the window's Add (the VFO's freq, mode, AGC, PRE, ATT at the end), Edit "
             "('Channel name', typed), Drag/MFK/Drop (moved up one), Delete under the cursor, Close",
             vk(t_d_channels_edit), 120),
        Test("channels-whole-handmic", "both RX", "hkey V/M opens Channels, UP/DOWN before/after the last tuned with "
             "its name (CHANNEL 2 for none), LOCK lets them through, FT8 holds them, V/M not over the decoders",
             vk(t_d_channels_handmic), 300),
        Test("cb-whole-save-scan", "both RX (CB receive only)", "CB on 27.185: Save channel 'CB 19' last in the list; "
             "Scan: the Scanner on CB's channels", vk(t_d_cb_save_scan), 90),
        Test("hfair-whole-save-scan", "both RX", "HF Air Band: Save channel named after the station or 'NAT 8891', "
             "last in the list; Scan: the Scanner on the HF Air list", vk(t_d_hfair_save_scan), 90),
        Test("onair-whole-save-channel", "both RX", "On the Air's F5: the row tuned and kept as a channel under its "
             "station's name", vk(t_d_onair_save), 120),
        Test("cwtrainer-whole-timing", "each in turn keyed at 0 W (train), the other RX", "the trainer's Start and "
             "Replay a second on (Listen...), an answer in that second not taken, whole and short answers' ends at 10 "
             "and 20 WPM and Ratio 4.5, the word space, two dots", vk(t_d_cwtrainer_timing), 900),
        Test("cwtrainer-whole-koch", "each in turn keyed at 0 W (train), the other RX", "Learn's groups by Skip from "
             "four stats files: the newest, the weak and the little tried come up more; Stats' last 20 tries; a group "
             "checked by the decoder", vk(t_d_cwtrainer_koch), 1100),
        Test("cwtrainer-whole-refusals", "each in turn keyed at 0 W (train), the other RX", "the trainer refused "
             "outside South Korea's ranges and the own list, the X6200's receive only; sounding inside the own list",
             vk(t_d_cwtrainer_refusals), 400),
        Test("cwtrainer-whole-off-band", "each in turn keyed at 0 W (train) outside the bands, the other RX",
             "the refusals, then the trainer sounding on 9.500 MHz (an answer judged), its PTT keying nothing (the "
             "owner's word)", vk(t_d_cwtrainer_off_band), 600),
        Test("ghostnet-whole-reminder", "each TX in turn (0.1 W), the other RX", "GhostNet's first Reminder press "
             "chooses the region's net; an own net said 10 min before (the default) on any screen, never earlier; "
             "held through an over and said after", vk(t_d_ghostnet), 900),
    ]


# ======== Part E: the Sentry's pages: I's daemon, G's SDR refusals, the armed knobs, B's presets and what B keeps,
# the title's battery, the VOL line ========



def _e_ws():
    return _mod("orch_cov_w_sentry")


def _e_og():
    return _mod("orch_gmrs")


def _e_cb():
    return _mod("suite_cover_b")


def _e_until(fn, secs, step=0.5):
    """fn() till it is truthy, or secs: its last value"""
    end = time.time() + secs
    v = fn()
    while not v and time.time() < end:
        time.sleep(step)
        v = fn()
    return v


def _e_sdr_radios(o):
    """The radios with an SDR on HOST (the state's sdr 1): [(name, radio)]; none: Refused (a fail that says so)"""
    got = [(n, r) for n, r in _both(o) if r.state.get("sdr") == 1]
    if not got:
        raise Refused("no SDR (an RTL-SDR stick) on either radio's HOST port: the state's sdr is 0 on both")
    return got


# ---- I: x6x00-df runs only while page I or the web page holds it; the Kraken's other users let go and come back ----

E_DF_SYNTH = "/mnt/df_synth"


def _e_df_pid(r):
    return oa.ssh(r, "pidof x6x00-df; true").strip()


def _e_df_get(r):
    st, d = oa.http_json(r, "/api/df")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/df {st}: {str(d)[:120]}")
    return d


def _e_df_run(r, on):
    st, d = oa.http_json(r, "/api/df/run", "POST", {"on": 1 if on else 0})
    if st != 200:
        raise Refused(f"{r.name}: POST /api/df/run on {int(on)}: {st} {str(d)[:120]}")


def _e_df_gone(r, secs):
    """x6x00-df gone within secs (ps over SSH, nothing asked of the web page meanwhile): seconds it took, or None"""
    t0 = time.time()
    while time.time() - t0 < secs:
        if not _e_df_pid(r):
            return round(time.time() - t0, 1)
        time.sleep(1.0)
    return None


def _e_b_daemon(r):
    """B's SDR daemon (pid, args) or (None, []) with no SDR or none running"""
    if r.state.get("sdr") != 1:
        return None, []
    try:
        return _e_og()._daemon_args(r.host, wait=4)
    except Refused:
        return None, []


def t_e_df_daemon(o):
    """Page I's daemon on each radio with its test source (/mnt/df_synth: x6x00-df -T, no sticks; kept and put back):
    none on page A; page I open: x6x00-df runs and /api/df says run, page (not web), connected, B not lent (B's own
    SDR daemon the same pid: the test source takes no stick); back on A: gone within 26 s. The web page alone (page I
    closed): POST /api/df/run on: x6x00-df runs while /api/df is read every 3 s (run, web, not page); the reads
    stopped: still running 12 s after the last, gone between 20 s (WEB_IDLE_MS) and 34 s; on again, then
    /api/df/run off: gone within 10 s. Receive only, nothing tuned on the radios"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, E_DF_SYNTH):
                try:
                    with o.step(f"{n}: page A: no x6x00-df; the test source on") as s:
                        oa.page_both(o, "A")
                        if _e_df_pid(r) and _e_df_gone(r, 30) is None:
                            raise Refused(f"{n}: x6x00-df running with page I closed and no web reads for 30 s "
                                          f"({_e_df_pid(r)})")
                        oa.ssh(r, f"touch {E_DF_SYNTH}")
                        out["b0"] = _e_b_daemon(r)[0]
                        s.confirm(f"none running; B's daemon {out['b0']}")
                    with o.step(f"{n}: page I open: x6x00-df runs, /api/df run 1 page 1 web 0, B not lent") as s:
                        r.take_control()
                        r.send("open sentry I")
                        r.wait("page I (the direction finder)", lambda: oa.win(r).lower().startswith("direction"), 10)
                        pid = _e_until(lambda: _e_df_pid(r), 12, 1.0)
                        if not pid:
                            raise Refused(f"{n}: page I open 12 s, no x6x00-df")
                        d = _e_until(lambda: (lambda x: x if x.get("connected") else None)(_e_df_get(r)), 12, 1.0) \
                            or _e_df_get(r)
                        out["page"] = {k: d.get(k) for k in ("run", "page", "web", "connected", "lent")}
                        if (d.get("run"), d.get("page"), d.get("web"), d.get("connected"), d.get("lent")) != \
                                (1, 1, 0, 1, 0):
                            raise Refused(f"{n}: page I's /api/df {out['page']} (run 1, page 1, web 0, connected 1, "
                                          f"lent 0 wanted)")
                        # the process itself: page I is a window of its own, the Sentry's state (its sdr flag,
                        # _e_b_daemon's gate) reads 0 while it shows (12-04: '17579 -> None', 17579 running on)
                        try:
                            b1 = _e_og()._daemon_args(r.host, wait=4)[0] if out["b0"] else None
                        except Refused:
                            b1 = None
                        if out["b0"] and b1 != out["b0"]:
                            raise Refused(f"{n}: B's SDR daemon {out['b0']} -> {b1} with the test source (no stick "
                                          f"of its taken)")
                        s.confirm(f"x6x00-df {pid}; {out['page']}")
                    with o.step(f"{n}: back on A: x6x00-df gone within 26 s") as s:
                        bench.open_page(r, "A")
                        took = _e_df_gone(r, 26)
                        out["page_closed_s"] = took
                        if took is None:
                            raise Refused(f"{n}: x6x00-df still running 26 s after page I closed ({_e_df_pid(r)})")
                        s.confirm(f"gone after {took} s")
                    with o.step(f"{n}: the web page alone: run on, read every 3 s for 30 s: x6x00-df runs (web 1, "
                                f"page 0)") as s:
                        _e_df_run(r, True)
                        seen, last = [], 0.0
                        t0 = time.time()
                        while time.time() - t0 < 30:
                            d = _e_df_get(r)
                            last = time.time()
                            seen.append((d.get("run"), d.get("web"), d.get("page"), bool(_e_df_pid(r))))
                            time.sleep(3.0)
                        out["web"] = seen[-3:]
                        bad = [x for x in seen[2:] if x != (1, 1, 0, True)]
                        if bad or not seen:
                            raise Refused(f"{n}: the web page holding it: (run, web, page, daemon) read {seen}")
                        s.confirm(f"{len(seen)} reads, all {seen[-1]}")
                    with o.step(f"{n}: the reads stopped: running 12 s on, gone 20-34 s after the last") as s:
                        time.sleep(max(0.0, last + 12 - time.time()))
                        still = bool(_e_df_pid(r))
                        gone_at = None
                        while time.time() - last < 34:
                            if not _e_df_pid(r):
                                gone_at = round(time.time() - last, 1)
                                break
                            time.sleep(1.0)
                        out["idle"] = {"running at 12 s": still, "gone at": gone_at}
                        if not still or gone_at is None or gone_at < 19:
                            raise Refused(f"{n}: the web page's idle let-go: {out['idle']} (running at 12 s, gone "
                                          f"20-34 s after the last read wanted)")
                        s.confirm(str(out["idle"]))
                    with o.step(f"{n}: run on, then run off: gone within 10 s") as s:
                        _e_df_run(r, True)
                        _e_df_get(r)
                        if not _e_until(lambda: _e_df_pid(r), 12, 1.0):
                            raise Refused(f"{n}: run on: no x6x00-df within 12 s")
                        _e_df_run(r, False)
                        took = _e_df_gone(r, 10)
                        out["run_off_s"] = took
                        if took is None:
                            raise Refused(f"{n}: /api/df/run off: x6x00-df still running 10 s after")
                        d = _e_df_get(r)
                        if d.get("run") or d.get("web"):
                            raise Refused(f"{n}: after run off /api/df says run {d.get('run')} web {d.get('web')}")
                        s.confirm(f"gone after {took} s")
                finally:
                    try:
                        _e_df_run(r, False)
                    except (Refused, OSError):
                        pass
                    if oa.win(r).lower().startswith("direction"):
                        bench.open_page(r, "A")
                    _e_df_gone(r, 26)
        return True, f"x6x00-df only while page I or the web page holds it, on both: {res}", res
    except (Refused, OSError) as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def _e_ps(r):
    return oa.ssh(r, "ps w; true")


def _e_kraken_users(r, serials):
    """Who runs on the Kraken's sticks now: (dump1090 lines naming one of serials or any dump1090 when none name a
    serial, the -W watch daemons, B's daemon args)"""
    ps = [x for x in _e_ps(r).splitlines() if x.strip()]
    dumps = [x for x in ps if "dump1090" in x and "grep" not in x]
    watches = [x for x in ps if "x6x00-rtlspec" in x and " -W" in x]
    return dumps, watches, _e_b_daemon(r)[1]


def t_e_df_kraken(o):
    """The X6200 with the KrakenSDR on HOST (its five RTLs, serials 1000-1004; the owner's hands when not there): with
    a watch channel asked on a spare (SDR POOL's F4) and AIRSPACE's spare listening, page I open: within 20 s
    AIRSPACE's spare dump1090 and the watch daemons on Kraken sticks let go, and B on a Kraken stick moved to another
    SDR (/api/df lent 1, B's daemon on another stick) or lent (lent 2, B's daemon ended: BUSY); page I closed: within
    40 s the spare, the watch and B's stick back as they were, the pool's rows naming no PAGE I. (The pool's PAGE I
    rows are drawn only on F, which page I's window covers: read before and after, the let-go judged by the
    processes.) The pool's files kept and put back; the watch ended"""
    ws = _e_ws()
    n = H.B
    r = o.r[n]
    res = {}
    ws._need(o, n, ws._kraken, "the KrakenSDR (five RTLs, on its own power)")
    i0 = _e_cb().gstate(r.host).get("s.sys")
    watch_made = False
    try:
        with oa.file_kept(r, "/mnt/sdr_pool", "/mnt/rtl_watch"):
            with o.step(f"{n}: before page I: a watch channel on a spare (POOL F4), AIRSPACE's spare, B's stick") as s:
                oa.page_both(o, "A")
                ws._pool_open(r)
                if not ws._watch_pids(r):
                    r.take_control()
                    r.send("knob mfk 3")
                    time.sleep(0.6)
                    bench.tap(r, "F4")
                    watch_made = bool(_e_until(lambda: ws._watch_pids(r), 12, 1.0))
                p, t = ws._read(o, r, f"{n} pool before I")
                bench.tap(r, "F5")
                dumps, watches, bargs = _e_kraken_users(r, None)
                res["before"] = {"dump1090": len(dumps), "watches": len(watches), "B": " ".join(bargs),
                                 "PAGE I row": bool(re.search(r"PAGE\s*I\b", t))}
                if not watches:
                    raise Refused(f"{n}: no watch channel to let go (POOL F4 started none): {res['before']}")
                if not dumps:
                    o.st.ev(f"{n}: no AIRSPACE spare dump1090 running before page I (a spare is one with AIRSPACE "
                            f"closed): its let-go not judged", "radio")
                s.confirm(str(res["before"]))
            with o.step(f"{n}: page I open: the spare and the watch let go, B moved or lent") as s:
                r.take_control()
                r.send("open sentry I")
                r.wait("page I", lambda: oa.win(r).lower().startswith("direction"), 10)
                time.sleep(20.0)
                dumps, watches, bargs = _e_kraken_users(r, None)
                d = _e_df_get(r)
                res["open"] = {"dump1090": len(dumps), "watches": len(watches), "B": " ".join(bargs),
                               "lent": d.get("lent"), "present": d.get("present")}
                bad = []
                if watches:
                    bad.append(f"{len(watches)} watch daemon(s) still on")
                if res["before"]["dump1090"] and len(dumps) >= res["before"]["dump1090"]:
                    bad.append(f"AIRSPACE's spare kept ({len(dumps)} dump1090)")
                if d.get("lent") == 1 and (not bargs or bargs == res["before"]["B"].split()):
                    bad.append(f"lent 1 (moved) but B's daemon {bargs}")
                if d.get("lent") == 2 and bargs:
                    bad.append(f"lent 2 (lent to I) but B's daemon still runs {bargs}")
                if bad:
                    raise Refused(f"{n}: page I open: {bad} ({res['open']})")
                s.confirm(str(res["open"]))
            with o.step(f"{n}: page I closed: the spare, the watch and B's stick back within 40 s") as s:
                bench.open_page(r, "A")
                end, back = time.time() + 40, None
                while time.time() < end:
                    dumps, watches, bargs = _e_kraken_users(r, None)
                    back = {"dump1090": len(dumps), "watches": len(watches), "B": " ".join(bargs)}
                    if len(watches) >= res["before"]["watches"] and len(dumps) >= res["before"]["dump1090"] and \
                            back["B"] == res["before"]["B"]:
                        break
                    time.sleep(2.0)
                res["after"] = back
                if back != {k: res["before"][k] for k in ("dump1090", "watches", "B")}:  # PAGE I row: below
                    raise Refused(f"{n}: 40 s after page I closed {back}, before it {res['before']}")
                ws._pool_open(r)
                p, t = ws._read(o, r, f"{n} pool after I")
                bench.tap(r, "F5")
                if re.search(r"PAGE\s*I\b", t):
                    raise Refused(f"{n}: the pool still names PAGE I after it closed")
                s.confirm(str(back))
        return True, f"the Kraken's other users let go for page I and back after: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if watch_made:
            for _ in ws._watch_pids(r):
                bench.open_page(r, "B")
                ws._hold(r, "F4", 1.6)
                break
        _e_cb().sys_back(r, r.host, i0)
        oa.home_both(o)


# ---- G's SDR transmitter: what the daemon refuses (its test device) and what G refuses (gno) ----

E_TX_BANDS = [(144000000, 148000000), (220000000, 225000000), (420000000, 450000000), (902000000, 928000000),
              (1240000000, 1300000000)]     # x6x00-rtlspec's tx_band[] (rtlspec.c), the edges inside
E_TX_SERVICES = [(156800000, "marine 16"), (121500000, "the airband's guard"), (162550000, "NOAA WX1"),
                 (1090000000, "ADS-B"), (1575420000, "GPS L1"), (462562500, "FRS/GMRS 1"),
                 (14200000, "20 m: HF, under 2 m"), (52525000, "6 m: under 2 m")]

# Run on the radio beside its own daemon (plain Python 3): each request's RTX words, one JSON line a request
E_DRIVE = r'''
import json, os, socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
s.connect("\0" + sys.argv[1])
s.settimeout(0.1)
plan = json.loads(sys.argv[2])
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
for step in plan:
    if step[0] == "feed":
        fd = os.open("/dev/null", os.O_WRONLY)
        socket.send_fds(s, [b"a\n"], [fd])
        os.close(fd)
        said = read(0.8)
    elif step[0] == "unfeed":
        s.send(b"a\n")
        said = read(0.8)
    else:
        hz = step[1]
        s.send(b"t %d 10 0\n" % hz)
        said = read(0.8)
        if any(x.startswith("RTX ON") for x in said):
            s.send(b"t 0\n")
            said += read(1.2)
    print(json.dumps({"step": step, "said": said}), flush=True)
'''


def _e_drive_plan():
    plan = []
    for lo, hi in E_TX_BANDS:
        plan += [["out", lo - 1], ["in", lo], ["in", (lo + hi) // 2], ["in", hi], ["out", hi + 1]]
    plan += [["out", hz] for hz, _ in E_TX_SERVICES]
    plan += [["feed"], ["airspace", 146520000], ["unfeed"], ["in", 146520000]]
    return plan


def _e_judge_drive(lines):
    """(bad, counts): every request's words against what tx_ask must say"""
    bad, counts = [], {"NOT-AMATEUR": 0, "ON": 0, "AIRSPACE": 0}
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        step, said = d["step"], " | ".join(d["said"])
        if step[0] == "out":
            if "RTX NO" not in said or "NOT-AMATEUR" not in said or "RTX ON" in said:
                bad.append(f"{step[1]} Hz: {said or 'nothing said'} (RTX NO NOT-AMATEUR wanted)")
            else:
                counts["NOT-AMATEUR"] += 1
        elif step[0] == "in":
            if "RTX ON" not in said or "RTX END" not in said:
                bad.append(f"{step[1]} Hz: {said or 'nothing said'} (RTX ON, then END at t 0, wanted: into the file)")
            else:
                counts["ON"] += 1
        elif step[0] == "airspace":
            if "RTX NO" not in said or "AIRSPACE" not in said or "RTX ON" in said:
                bad.append(f"{step[1]} Hz with AIRSPACE's feed on: {said or 'nothing said'} (RTX NO AIRSPACE wanted)")
            else:
                counts["AIRSPACE"] += 1
    return bad, counts


def t_e_g_sdr_daemon(o):
    """The SDR daemon's own TX refusals on each radio, nothing on the air: a daemon of the test's own with its test
    device (x6x00-rtlspec -F -S rtlspec-gtest -T FILE: it 'transmits' into a file and hears nothing) beside the GUI's;
    a drive script asks it for each amateur band of 2 m and up at its edges and middle (144-148, 220-225, 420-450,
    902-928, 1240-1300 MHz: RTX ON, ended by t 0), 1 Hz outside each edge and the services' channels (marine 16,
    121.5, NOAA WX1, ADS-B, GPS L1, FRS 1, 20 m and 6 m under 2 m: RTX NO NOT-AMATEUR), and with AIRSPACE's samples
    fed out (an 'a' with a descriptor) 146.520: RTX NO AIRSPACE, then fed no more: ON. G on the GUI's own SDR (an
    RTL-SDR, receive only) on 446.000: its refusal 'THE ... ONLY RECEIVES' in the state's gno. The test daemon, its
    file and script gone after"""
    res = {}
    plan = _e_drive_plan()
    try:
        for n, r in _both(o):
            out = res[n] = {}
            try:
                with o.step(f"{n}: the test daemon (test device) beside the GUI's; each band's edges, the services, "
                            f"AIRSPACE's feed") as s:
                    bench.ssh(r.host, "cat > /tmp/bench_gtx_drive.py", timeout=30, input=E_DRIVE)
                    oa.ssh(r, f"rm -f /tmp/bench_gtx.iq; {_e_ws().DAEMON} -F -S rtlspec-gtest -T /tmp/bench_gtx.iq "
                              f"< /dev/null > /dev/null 2> /tmp/bench_gtx.log & echo $! > /tmp/bench_gtx.pid; sleep 2; "
                              f"true")
                    got = oa.ssh(r, "python3 /tmp/bench_gtx_drive.py rtlspec-gtest "
                                    f"{shlex_quote(json.dumps(plan))} 2>&1; true", 120)
                    lines = [x for x in got.splitlines() if x.startswith("{")]
                    if len(lines) < len(plan):
                        raise Refused(f"{n}: the drive answered {len(lines)} of {len(plan)} requests "
                                      f"({' '.join(got.split())[-200:]!r})")
                    bad, counts = _e_judge_drive(lines)
                    out["daemon"] = counts
                    if bad:
                        raise Refused(f"{n}: the daemon's TX checks: {bad[:4]}{' ...' if len(bad) > 4 else ''} "
                                      f"({counts})")
                    s.confirm(str(counts))
            finally:
                oa.ssh(r, "kill $(cat /tmp/bench_gtx.pid) 2>/dev/null; rm -f /tmp/bench_gtx.iq /tmp/bench_gtx.pid "
                          "/tmp/bench_gtx_drive.py /tmp/bench_gtx.log; true")
        with o.step("G on each radio's own SDR (receive only) on 446.000: gno says it only receives") as s:
            sdrs = [(n, r) for n, r in _both(o) if r.state.get("sdr") == 1]
            if not sdrs:
                raise Refused("no SDR on either radio's HOST port: G's refusal for a receive-only SDR not judged")
            oa.page_both(o, "G")
            for n, r in sdrs:
                r.take_control()
                r.send("set gsdr 446000000")
                r.wait("G on 446.000 through the SDR", lambda: int(r.state.get("ghz") or 0) == 446000000, 8)
                no = _e_until(lambda: r.state.get("gno"), 4, 0.3) or ""
                res[n]["gno"] = no
                if not re.search(r"ONLY RECEIVES", no):
                    raise Refused(f"{n}: G on its SDR's 446.000: gno {no!r} (its receive-only SDR's refusal wanted)")
                r.send("set gsdr 0")
                _e_until(lambda: not r.state.get("ghz"), 6, 0.3)
            s.confirm(str({n: res[n].get("gno") for n, _ in sdrs}))
        return True, f"the SDR transmitter's refusals, nothing on the air: {res}", res
    except (Refused, OSError) as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def shlex_quote(s):
    import shlex
    return shlex.quote(s)


E_KR = 1                        # tx_ranges: South Korea (tx_ranges.c TX_RANGES_KR): nothing over 54 MHz


def _e_gsdr(r, hz, secs=8):
    r.take_control()
    r.send(f"set gsdr {hz}")
    r.wait(f"G on {hz} through the SDR", lambda: int(r.state.get("ghz") or 0) == hz, secs)
    time.sleep(0.8)
    return r.state.get("gno") or ""


def t_e_g_sdr_refusals(o):
    """The X6200 with a HackRF or bladeRF on HOST (an SDR that transmits; the owner's hands when not there), on G, PTT
    never pressed: each SDR channel's refusal as G gives it (the state's gno, the same words PTT says after 'NO TX: '):
    2 m CALL 146.520 none; DMR CALL 441.000 'A DMR CHANNEL: RECEIVE ONLY'; 33 cm CALL 927.500 none, the VFO 101 clicks
    up (5 kHz each) to 928.005 'NOT AN AMATEUR BAND', back; GMRS 1 (462.5625, gmrs.c's channel in G's plan) the GMRS
    rule's; TX ranges South Korea (cfg tx_ranges 1, put back): 146.520 'OUTSIDE THE TX RANGES'; with the WR12 on HOST
    (asked for) and G's own channel through it (2 m NFM, the X6200's receiver out of its bypass): 'THE WR12 HOLDS TX'.
    G's own channel, tx_ranges and the WR12's setting put back"""
    ws = _e_ws()
    n = H.B
    r = o.r[n]
    res = {}
    ws._need(o, n, lambda h: bool(ws._kinds(h, "HACKRF", "BLADERF")), "a HackRF or a bladeRF (G's SDR transmitter)")
    g0 = _e_cb().gstate(r.host)
    try:
        oa.page_both(o, "G")
        with o.step(f"{n}: G's SDR channels: 2 m none, DMR receive only, 928.005 not amateur, GMRS's rule") as s:
            want = [(146520000, None), (441000000, r"A DMR CHANNEL: RECEIVE ONLY"), (927500000, None)]
            for hz, rx in want:
                no = _e_gsdr(r, hz)
                res[hz] = no
                if (rx is None and no) or (rx and not re.search(rx, no)):
                    raise Refused(f"{n}: G on {hz / 1e6:.4f}: gno {no!r} ({rx or 'none'} wanted)")
            r.send("knob main 101")
            r.wait("928.005 MHz", lambda: int(r.state.get("ghz") or 0) == 928005000, 6)
            time.sleep(0.8)
            res[928005000] = r.state.get("gno") or ""
            if not re.search(r"NOT AN AMATEUR BAND", res[928005000]):
                raise Refused(f"{n}: G's SDR on 928.005: gno {res[928005000]!r} ('NOT AN AMATEUR BAND' wanted)")
            r.send("knob main -101")
            r.wait("927.500 again", lambda: int(r.state.get("ghz") or 0) == 927500000, 6)
            try:
                no = _e_gsdr(r, 462562500)
                res[462562500] = no
                if "GMRS" not in no:
                    raise Refused(f"{n}: G on GMRS 1: gno {no!r} (the GMRS rule's words wanted)")
            except Refused as e:
                if "through the SDR" not in str(e):
                    raise
                res[462562500] = "not in G's plan on this radio"
            s.confirm(str(res))
        with o.step(f"{n}: TX ranges South Korea: 146.520 outside the TX ranges") as s:
            with oa.cfg_kept(r, {"tx_ranges": E_KR}):
                no = _e_gsdr(r, 146520000)
                res["kr"] = no
                if not re.search(r"OUTSIDE THE TX RANGES", no):
                    raise Refused(f"{n}: under South Korea's ranges G's 146.520: gno {no!r}")
            s.confirm(no)
        with o.step(f"{n}: the WR12 on HOST, G's own channel through it: 'THE WR12 HOLDS TX'") as s:
            found_rx = "grep -c 'wr12: found on' /tmp/x6100_log.txt 2>/dev/null; true"
            with oa.cfg_kept(r, {"wr12": 1}):
                n0 = int(oa.ssh(r, found_rx).strip() or 0)
                r.send("banner BENCH ASKS: THE WR12 ON THIS RADIO'S HOST PORT (ITS OWN 12 V)")
                try:
                    def there():
                        if int(oa.ssh(r, found_rx).strip() or 0) > n0:
                            return True
                        _, t = _e_head_read(o, r, f"{n} head wr12 tag")
                        return "WR12" in t.upper()
                    found = _e_until(there, 240, 5.0)
                finally:
                    ws._banner_back(o, r)
                if not found:
                    raise Refused(f"{n}: no WR12 found (the GUI's log, the head's tag) within 4 min of asking: its "
                                  f"hold not judged")
                with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                                 "g-whole-sdr-refusals: the X6200's own channel through the WR12 (2 m), which the "
                                 "X6100 does not tune"):
                    r.send("set gsdr 0")
                    r.send("set wch 146520000 7")
                    bench.open_page(r, "A")
                    bench.open_page(r, "G")
                    r.wait("G's own channel on 146.520", lambda: int(r.state.get("freq") or 0) == 146520000, 10)
                    time.sleep(3.0)                     # the WR12 out of its bypass (wr12.c: its port's answer)
                    no = _e_gsdr(r, 446000000)
                    res["wr12"] = no
                    r.send("set gsdr 0")
                    if g0.get("s.wch"):
                        r.send(f"set wch {g0['s.wch']} {g0.get('s.wchm', -1)}")
                    bench.open_page(r, "A")
                    oa.align(o)
                if not re.search(r"WR12 HOLDS TX", no):
                    raise Refused(f"{n}: G's SDR with the X6200 through the WR12: gno {no!r}")
            s.confirm(no)
        return True, f"G's SDR refusals on the {n}, PTT never pressed: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        try:
            if r.state.get("ghz"):
                r.send("set gsdr 0")
            if g0.get("s.wch"):
                r.send(f"set wch {g0['s.wch']} {g0.get('s.wchm', -1)}")
        except Refused:
            pass
        oa.home_both(o)


# ---- The armed knobs: on A and G the VFO and the MFK leave the dial while TX is armed or on the air ----

E_HOME = 14200000
E_USB = 2
# G's message line wraps the words in portrait: OCR read DIAL as WOCKED/lolAL, (A/B) as (CA/B), and the next
# column's "SSB]" landed between TO and TUNE (12-05); "LOCKED: LOCK TX" is in nothing else on the pages
E_DIAL_LOCKED = r"DIAL\s*LOCKED|LOCK\s*TX\s*\(?A\s*/?\s*B\)?\s*TO\s*TUNE|LOCKED\W*LOCK\s*TX"
E_OSD_BOX = (40, 120, 760, 400)         # the Sentry's OSD over the middle of the landscape screen


def _e_dial_said(o, r, label, portrait=False):
    """The 'DIAL LOCKED: LOCK TX (A/B) TO TUNE' words read right after a knob turn (the OSD, or G's message line read
    upright); (picture, whether read)"""
    p = oa.shot(o, r, label)
    if not p:
        return None, False
    t = (oa.ocr(p, upright=True, psm=11) + "\n" + oa.ocr(p, upright=True, psm=6, stretch=True)) if portrait else \
        (oa.ocr(p, E_OSD_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, psm=11))
    return p, bool(re.search(E_DIAL_LOCKED, " ".join(t.upper().split())))


def _e_knobs_held(o, rs, label, portrait=False):
    """On each of rs (armed): the VFO 5 and the MFK 2 leave the dial, each said DIAL LOCKED (read once at least)"""
    out = {}
    for n, r in rs:
        f0 = int(r.state.get("freq") or 0)
        said = []
        for knob, k in (("main", 5), ("mfk", 2)):
            r.take_control()
            r.send(f"knob {knob} {k}")
            time.sleep(0.4)
            _, ok = _e_dial_said(o, r, f"{label} {knob}", portrait)
            said.append(ok)
            time.sleep(1.0)
            if int(r.state.get("freq") or 0) != f0:
                raise Refused(f"{n}: armed on {label}, the {knob} knob moved the dial {f0} -> {r.state.get('freq')}")
            if r.tx:
                raise Refused(f"{n}: WENT ON THE AIR on a knob turn")
        out[n] = {"dial": f0, "said": said}
        if not any(said):
            raise Refused(f"{n}: armed on {label}: the dial held, but 'DIAL LOCKED: LOCK TX (A/B) TO TUNE' not read "
                          f"after either knob")
    return out


def _e_arm_all(o, on):
    o.changing += 1
    try:
        for r in o.r.values():
            bench.arm(r, on)
    finally:
        o.changing -= 1


def t_e_armed_knobs(o):
    """Both radios, nothing keyed (0.1 W, no PTT): on the Sentry's A, TX armed (A/B): the VFO 5 clicks and the MFK 2
    leave the dial, 'DIAL LOCKED: LOCK TX (A/B) TO TUNE' on the OSD; another screen (C) locks TX (rxo 1); on G (its
    own channel set to 14.200 USB first, never CB 19's) armed again: the VFO and the MFK (its group, which would tune
    the X6200) leave the dial, the words on G's message line (portrait, read upright); locked: the VFO tunes again
    (declared apart while it moves), 14.200 again. G's own channel put back"""
    res = {}
    g0 = {n: _e_cb().gstate(r.host) for n, r in o.r.items()}
    armed = False
    try:
        with o.step("both on the Sentry's A, 14.200 USB at 0.1 W, nothing armed") as s:
            oa.page_both(o, "A")
            o.both({"freq": E_HOME, "mode": E_USB, "pwr": H.W})
            s.confirm("rxo " + str({n: r.state.get("rxo") for n, r in o.r.items()}))
        with o.step("A: armed on both, the VFO and the MFK leave the dial, DIAL LOCKED said") as s:
            armed = True
            _e_arm_all(o, True)
            res["A"] = _e_knobs_held(o, _both(o), "A armed")
            s.confirm(str(res["A"]))
        with o.step("another screen (C) locks TX on both: rxo 1") as s:
            oa.page_both(o, "C")
            left = {n: _e_until(lambda r=r: r.state.get("rxo") == 1, 5, 0.2) for n, r in o.r.items()}
            armed = not all(left.values())
            if armed:
                raise Refused(f"armed on A, page C: TX still unlocked on {[n for n, v in left.items() if not v]}")
            res["C locks"] = True
            s.confirm("rxo 1 on both")
        with o.step("G (its own channel 14.200 USB): armed on both, the VFO and the MFK leave the dial") as s:
            for r in o.r.values():
                r.send(f"set wch {E_HOME} {E_USB}")
            oa.page_both(o, "G")
            o.both({"freq": E_HOME, "mode": E_USB, "pwr": H.W})
            armed = True
            _e_arm_all(o, True)
            res["G"] = _e_knobs_held(o, _both(o), "G armed", portrait=True)
            s.confirm(str(res["G"]))
        with o.step("locked on both: the VFO tunes again (declared), then 14.200") as s:
            _e_arm_all(o, False)
            armed = False
            with bench.apart({"freq": bench.STEPPED}, "sentry-whole-armed-knobs: the VFO turned on both once locked, "
                                                      "each radio's own step"):
                o.changing += 1
                try:
                    for r in o.r.values():
                        r.send("knob main 5")
                    time.sleep(1.5)
                    res["locked"] = {n: int(r.state.get("freq") or 0) for n, r in o.r.items()}
                finally:
                    o.changing -= 1
                oa.align(o, E_HOME, E_USB)
            if any(f == E_HOME for f in res["locked"].values()):
                raise Refused(f"locked on G, the VFO did not tune: {res['locked']}")
            s.confirm(str(res["locked"]))
        return True, f"armed, the knobs leave the dial on A and G, said so; another screen locks TX: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        if armed:
            try:
                _e_arm_all(o, False)
            except Refused as e:
                o.st.ev(f"not locked again: {e}", "bad")
        for n, r in o.r.items():
            if g0[n].get("s.wch"):
                r.send(f"set wch {g0[n]['s.wch']} {g0[n].get('s.wchm', -1)}")
        oa.home_both(o)


def t_e_armed_knobs_air(o, s, l):
    """The sender on the air at 0.1 W (its leased PTT, 4 s, the listener on the same dial): on the Sentry's A, then on
    G, the VFO 5 clicks and the MFK 2 turned while it transmits leave its dial, its TX staying on; off the air and
    locked after each over (orch's over: the cable's word, the gates, the Watch)"""
    S = o.r[s]
    res = {}

    def body(page):
        def run(watch):
            with o.step(f"{s} on the air on {page}: the VFO and the MFK leave its dial") as st:
                f0 = int(S.state.get("freq") or 0)
                n = int(time.time())
                t0, turned, seen = time.time(), False, []
                while not watch.why and time.time() - t0 < 4.0:
                    S.send(f"key PTT 1 {n}")
                    if S.tx and not turned:
                        S.send("knob main 5")
                        S.send("knob mfk 2")
                        turned = True
                    if turned:
                        seen.append((bool(S.tx), int(S.state.get("freq") or 0)))
                    time.sleep(0.5)
                S.send("key PTT 0")
                S.wait("off the air", lambda: not S.tx, 5)
                time.sleep(0.8)
                after = int(S.state.get("freq") or 0)
                res[page] = {"dial": f0, "during": seen[-3:], "after": after, "why": watch.why}
                if watch.why:
                    raise Refused(f"{s}: the Watch stopped the over: {watch.why}")
                if not turned:
                    raise Refused(f"{s}: never on the air within 4 s of its PTT")
                if any(f != f0 for _, f in seen) or after != f0:
                    raise Refused(f"{s}: on the air on {page}, the knobs moved its dial: {res[page]}")
                st.confirm(str(res[page]))
        return run
    try:
        with o.step("both on the Sentry's A, 14.200 USB") as st:
            oa.page_both(o, "A")
            o.both({"freq": E_HOME, "mode": E_USB})
            st.confirm("A")
        H.over(o, s, l, E_HOME, E_USB, f"sentry-whole-armed-knobs-air {s}>{l} A", body("A"), pages=False)
        H.over(o, s, l, E_HOME, E_USB, f"sentry-whole-armed-knobs-air {s}>{l} G", body("G"))
        return True, f"{s} on the air on A and G: the knobs left its dial: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- B's F2 PRESET: the presets the stick tunes, in order; F2 held + the VFO rolls them ----

# app_sentry.c rtl_presets[] in order: (bpre name, Hz, lo, hi)
E_PRESETS = [("NOAA WX", 162475000, 162400000, 162550000), ("2 M", 145000000, 144000000, 148000000),
             ("2 M RPT", 147000000, 146000000, 148000000), ("AIRBAND", 121000000, 118000000, 137000000),
             ("FM BC", 98000000, 88000000, 108000000), ("MARINE", 156800000, 156000000, 162025000),
             ("WX SAT", 137500000, 137000000, 138000000), ("SONDES", 403000000, 400000000, 406000000),
             ("70 CM", 446000000, 420000000, 450000000), ("DMR 70 CM", 441000000, 440000000, 450000000),
             ("UHF LMR", 460000000, 450000000, 470000000), ("VHF LMR", 152000000, 150000000, 174000000),
             ("ISM 433", 433920000, 433050000, 434790000), ("GMRS", 462600000, 462550000, 467725000),
             ("ISM 915", 915000000, 902000000, 928000000), ("UAT 978", 978000000, 977000000, 979000000),
             ("ADS-B", 1090000000, 1089000000, 1091000000), ("6 M", 52525000, 50000000, 54000000),
             ("1.25 M", 223500000, 222000000, 225000000), ("23 CM", 1294500000, 1240000000, 1300000000),
             ("GPS L1", 1575420000, 1574420000, 1576420000), ("WIFI 2.4", 2437000000, 2400000000, 2483500000),
             ("13 CM", 2304000000, 2300000000, 2450000000), ("5.8 GHZ", 5800000000, 5650000000, 5925000000),
             ("HF 20 M", 14200000, 14000000, 14350000), ("HF 10 M", 28400000, 28000000, 29700000)]
E_RANGE = {"RTL": (24000000, 1766000000), "HACKRF": (1000000, 6000000000), "BLADERF": (70000000, 6000000000)}


def _e_offered(kind):
    lo, hi = E_RANGE[kind]
    return [p[0] for p in E_PRESETS if p[2] >= lo and p[3] <= hi]


def _e_b_kind(r):
    """B's SDR kind: the only kind of SDR on r's USB (sysfs), else None (more than one kind: not told here)"""
    kinds = {k for k, _, _ in _e_ws()._usb(r) if k in E_RANGE}
    return kinds.pop() if len(kinds) == 1 else None


def _e_bpre_after(r, before, secs=4.0):
    return _e_until(lambda: (r.state.get("bpre") or "") != before and r.state.get("bpre"), secs, 0.2) or \
        r.state.get("bpre") or ""


def _e_preset_walk(o, n, r, kind):
    """F2 tapped round the presets once on r's B: [(bpre, bhz)] as each came; judged against kind's presets"""
    offered = _e_offered(kind)
    seq = [(r.state.get("bpre") or "", int(r.state.get("bhz") or 0))]
    for _ in range(len(offered)):
        before = seq[-1][0]
        if r.state.get("pg") != "B":
            raise Refused(f"{n}: F2 not pressed: the Sentry shows {r.state.get('pg')!r}, not B")
        bench.tap(r, "F2")
        now = _e_bpre_after(r, before)
        time.sleep(1.0)
        seq.append((now, int(r.state.get("bhz") or 0)))
    names = [x[0] for x in seq]
    if names[0] not in offered:         # C's band, or a preset of before the list: the walk from its first
        start = 1
    else:
        start = 0
    i0 = offered.index(names[start]) if names[start] in offered else None
    if i0 is None:
        raise Refused(f"{n}: B's F2 gave {names[start]!r}, none of the presets {kind} tunes")
    want = [offered[(i0 + k) % len(offered)] for k in range(len(names) - start)]
    if names[start:] != want:
        raise Refused(f"{n}: B's F2 walked {names[start:]}, the presets {kind} tunes in order are {want}")
    far = [(nm, hz) for nm, hz in seq[start:] for p in E_PRESETS if p[0] == nm and not (p[2] <= hz <= p[3])]
    if far:
        raise Refused(f"{n}: B's channel outside its preset's band after F2: {far}")
    return names[start:]


def t_e_b_presets(o):
    """B on each radio with an SDR (an RTL-SDR here): F2 tapped round: every preset the stick tunes comes once, in the
    code's order (NOAA WX ... GPS L1, the DMR and LMR ones among them), the ones past it (Wi-Fi 2.4, 13 cm, 5.8 GHz,
    HF 20 m and 10 m for an RTL-SDR) never; B's channel inside each preset's band (the state's bpre and bhz); F2 held
    with the VFO 3 clicks: three presets on, F2 let go adds none; 3 clicks back: where it was. The preset as found put
    back by walking round"""
    res = {}
    try:
        rs = _e_sdr_radios(o)
        oa.page_both(o, "B")
        for n, r in rs:
            out = res[n] = {}
            kind = _e_b_kind(r) or "RTL"
            p0 = r.state.get("bpre") or ""
            with o.step(f"{n}: F2 round B's presets ({kind}): each once, in order, none past what it tunes") as s:
                r.take_control()
                out["walk"] = _e_preset_walk(o, n, r, kind)
                s.confirm(" > ".join(out["walk"]))
            with o.step(f"{n}: F2 held, the VFO 3 clicks: three presets on, none more at F2's release; back 3") as s:
                offered = _e_offered(kind)
                a = r.state.get("bpre") or ""
                r.send("key F2 1")
                time.sleep(0.4)
                r.send("knob main 3")
                time.sleep(1.2)
                r.send("key F2 0")
                time.sleep(1.5)
                b = r.state.get("bpre") or ""
                want = offered[(offered.index(a) + 3) % len(offered)] if a in offered else None
                out["roll"] = (a, b)
                if b != want:
                    raise Refused(f"{n}: F2 held + VFO 3 from {a!r}: {b!r} ({want!r} wanted, no step at the release)")
                r.send("key F2 1")
                time.sleep(0.4)
                r.send("knob main -3")
                time.sleep(1.2)
                r.send("key F2 0")
                time.sleep(1.5)
                c = r.state.get("bpre") or ""
                out["roll back"] = c
                if c != a:
                    raise Refused(f"{n}: F2 held + VFO -3: {c!r}, not back on {a!r}")
                s.confirm(f"{a} -> {b} -> {c}")
            if p0 in _e_offered(kind) and (r.state.get("bpre") or "") != p0:
                for _ in range(len(_e_offered(kind))):
                    bench.tap(r, "F2")
                    _e_bpre_after(r, r.state.get("bpre") or "")
                    if (r.state.get("bpre") or "") == p0:
                        break
        return True, f"B's presets on {[n for n, _ in rs]}: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


def t_e_b_presets_hackrf(o):
    """The X6200 with a HackRF or a bladeRF on HOST (the owner's hands when not there) as B's SDR: F2 round B's presets
    gives the extras too (Wi-Fi 2.4, 13 cm, 5.8 GHz; with a HackRF HF 20 m and 10 m), in order; D's LISTEN on 20 m
    then puts the band on B (bpre the band's name, bhz inside 14.000-14.350, the X6200's dial left), as MANUAL says
    ('With a HackRF or bladeRF, F2 also takes D's bands it tunes from 1 MHz up')"""
    ws = _e_ws()
    n = H.B
    r = o.r[n]
    res = {}
    have = ws._need(o, n, lambda h: bool(ws._kinds(h, "HACKRF", "BLADERF")), "a HackRF or a bladeRF as B's SDR")
    kind = "HACKRF" if ws._kinds(have, "HACKRF") else "BLADERF"
    try:
        oa.page_both(o, "B")
        with o.step(f"{n}: B's presets round with the {kind}: the extras in order") as s:
            r.take_control()
            res["walk"] = _e_preset_walk(o, n, r, kind)
            extras = {"WIFI 2.4", "13 CM", "5.8 GHZ"} | ({"HF 20 M", "HF 10 M"} if kind == "HACKRF" else set())
            if not extras <= set(res["walk"]):
                raise Refused(f"{n}: the {kind}'s presets {res['walk']} without {sorted(extras - set(res['walk']))}")
            s.confirm(" > ".join(res["walk"]))
        with o.step(f"{n}: D's LISTEN on 20 m: on B with the {kind}, the X6200's dial left") as s:
            f0 = int(r.state.get("freq") or 0)
            bench.open_page(r, "D")
            for _ in range(40):
                if re.search(r"\b20\s*M\b", r.state.get("dsel") or "", re.I):
                    break
                r.send("knob mfk 1")
                time.sleep(0.4)
            else:
                raise Refused(f"{n}: D's rows never on 20 m (dsel {r.state.get('dsel')!r})")
            bench.tap(r, "F2")
            time.sleep(2.0)
            res["d"] = {"bpre": r.state.get("bpre"), "bhz": r.state.get("bhz"), "freq": r.state.get("freq")}
            if not (14000000 <= int(r.state.get("bhz") or 0) <= 14350000) or int(r.state.get("freq") or 0) != f0:
                raise Refused(f"{n}: D's LISTEN on 20 m with the {kind}: {res['d']} (B on 20 m, the X6200's dial "
                              f"{f0} left, wanted)")
            s.confirm(str(res["d"]))
        return True, f"B's presets and D's HF band with the {kind}: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- B keeps its band, tuning, channel and scan on other screens; its settings over a GUI restart ----

E_B_CH = 162400000              # NOAA WX's lowest channel (the how_to_confirm's)
E_B_SET = {"rtl_gain": 372, "rtl_sql": 10, "rtl_view": 1, "sentry_hear_a": 1, "sentry_hear_f": 2}


def _e_b_look(r):
    return {"bhz": int(r.state.get("bhz") or 0), "bpre": r.state.get("bpre") or "", "bscan": r.state.get("bscan")}


def t_e_b_kept(o):
    """Each radio with an SDR in turn: B on 162.400 (set bch, NOAA WX), gain 37.2 dB (rtl_gain 372), squelch 10, view
    SPLIT, A's LISTEN the SDR and F's BOTH (cfg, read back): A, C, D, E, F and G shown and B again: its preset, channel
    and scan as left (bpre, bhz, bscan); its scan on (F1), A shown 10 s, B again: still scanning; off. The settings'
    write waited for, the GUI restarted (planned): B again on 162.400, its preset, and every setting as set (cfg?),
    /mnt/gui_state.conf's s.lhz/s.lk and s.preset as B shows. Every setting put back as found (cfg), the channel to
    where it was"""
    res = {}
    try:
        rs = _e_sdr_radios(o)
        for n, r in rs:
            out = res[n] = {}
            b0 = None
            with oa.cfg_kept(r, E_B_SET):
                try:
                    with o.step(f"{n}: B on 162.400, gain 37.2 dB, squelch 10, SPLIT, LISTENs RTL and BOTH") as s:
                        oa.page_both(o, "A")
                        bench.open_page(r, "B")
                        b0 = _e_b_look(r)
                        r.take_control()
                        r.send(f"set bch {E_B_CH}")
                        r.wait("B on 162.400", lambda: int(r.state.get("bhz") or 0) == E_B_CH, 8)
                        out["set"] = _e_b_look(r)
                        s.confirm(str(out["set"]))
                    with o.step(f"{n}: A, C, D, E, F, G shown, B again: the same preset, channel, scan") as s:
                        for pg in "ACDEFG":
                            bench.open_page(r, pg)
                            time.sleep(1.0)
                        bench.open_page(r, "B")
                        time.sleep(1.0)
                        back = _e_b_look(r)
                        if back != out["set"]:
                            raise Refused(f"{n}: B after the other screens {back}, before them {out['set']}")
                        s.confirm(str(back))
                    with o.step(f"{n}: B's scan on (F1), A 10 s, B again: still scanning; off") as s:
                        bench.tap(r, "F1")
                        if not _e_until(lambda: r.state.get("bscan"), 4, 0.2):
                            raise Refused(f"{n}: B's F1: bscan {r.state.get('bscan')}")
                        bench.open_page(r, "A")
                        time.sleep(10.0)
                        bench.open_page(r, "B")
                        time.sleep(1.0)
                        out["scan kept"] = r.state.get("bscan")
                        bench.tap(r, "F1")
                        _e_until(lambda: not r.state.get("bscan"), 4, 0.2)
                        if not out["scan kept"]:
                            raise Refused(f"{n}: B's scan off after A was shown 10 s")
                        r.send(f"set bch {E_B_CH}")
                        r.wait("B on 162.400 again", lambda: int(r.state.get("bhz") or 0) == E_B_CH, 8)
                        s.confirm(f"bscan {out['scan kept']} kept; off, 162.400 again")
                    with o.step(f"{n}: the GUI restarted: B on 162.400, its preset, every setting as set, "
                                f"gui_state.conf as B shows") as s:
                        pre = r.state.get("bpre")
                        time.sleep(bench.DB_SETTLE_S + 2)      # the settings' write and the state's (each 0.5 s)
                        oa.gui_restart(o, n, "sentry-whole-b-kept: B's channel and settings over a restart")
                        bench.open_page(r, "B")
                        r.wait("B's channel", lambda: int(r.state.get("bhz") or 0) > 0, 15)
                        time.sleep(2.0)
                        got = {k: str(oa.cfg(r, k)) for k in E_B_SET}
                        gs = _e_cb().gstate(r.host)
                        out["after"] = {"bhz": int(r.state.get("bhz") or 0), "bpre": r.state.get("bpre"), "cfg": got,
                                        "s.lk": gs.get("s.lk"), "s.lhz": gs.get("s.lhz"), "s.preset": gs.get("s.preset")}
                        bad = []
                        if out["after"]["bhz"] != E_B_CH:
                            bad.append(f"bhz {out['after']['bhz']}")
                        if out["after"]["bpre"] != pre:
                            bad.append(f"preset {out['after']['bpre']!r} (was {pre!r})")
                        bad += [f"{k} {got[k]} (set {v})" for k, v in E_B_SET.items() if got[k] != str(v)]
                        if gs.get("s.lk") != E_B_CH // 1000 and gs.get("s.lhz") != E_B_CH:
                            bad.append(f"gui_state s.lk {gs.get('s.lk')} s.lhz {gs.get('s.lhz')}")
                        if bad:
                            raise Refused(f"{n}: after the restart: {bad}")
                        oa.shot(o, r, f"{n} B after the restart")
                        s.confirm(str(out["after"]))
                finally:
                    if b0 and b0["bhz"] and r.state.get("sdr") == 1:
                        try:
                            bench.open_page(r, "B")
                            r.send(f"set bch {b0['bhz']}")
                            r.wait("B's channel as found", lambda: int(r.state.get("bhz") or 0) == b0["bhz"], 8)
                        except Refused as e:
                            o.st.ev(f"{n}: B's channel not put back to {b0['bhz']}: {e}", "bad")
            time.sleep(bench.DB_SETTLE_S)               # the settings put back written before the next test
        return True, f"B kept its channel, preset and scan on other screens, and its settings over a restart: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- The title's processor temperature and battery on every screen; its icon and colour ----

E_HEAD_BOX = oa.HEAD_BOX


def _e_battery(r):
    """The radio's last battery log row: {vbat, cap, vext, chg}, or None"""
    try:
        rows = [x.split(",") for x in oa.ssh(r, "tail -2 /mnt/battery_log.csv").split()]
        rows = [x for x in rows if len(x) > 4 and x[0].isdigit()]
        if not rows or time.time() - int(rows[-1][0]) > 300:
            return None
        x = rows[-1]
        return {"vbat": float(x[1]), "cap": int(float(x[2])), "vext": float(x[3]), "chg": x[4] == "1"}
    except (Refused, ValueError):
        return None


def _e_icon_want(b):
    """app_sentry.c batt_sym: the bolt charging under 100 %, the plug on a supply, else the level"""
    if b["chg"] and b["cap"] < 100:
        return "CHARGE"
    if b["vext"] >= 3:
        return "PLUG"
    c = b["cap"]
    return "FULL" if c > 80 else "3" if c > 55 else "2" if c > 30 else "1" if c > 10 else "EMPTY"


def _e_colour_want(cap):
    """app_sentry.c batt_rgb's band: the usual over 30 %, yellow 30-21, orange 20-16, red-orange 15, red under"""
    return "usual" if cap > 30 else "yellow" if cap > 20 else "orange" if cap > 15 else "red-orange" if cap == 15 \
        else "red"


def _e_head_read(o, r, label):
    """(picture, the head's text read twice: its right part large and the whole box)"""
    p = oa.shot(o, r, label)
    if not p:
        return None, ""
    return p, oa.ocr(p, box=(400, 24, 744, 50), psm=7, scale=5) + "\n" + oa.ocr(p, E_HEAD_BOX, scale=4, psm=7)


def _e_pct_c(t):
    """(%, C) from the head's text as the partial test reads them (the pixel font's lookalikes)"""
    u = " ".join(t.upper().split())
    # the figure right after NNC first, its % or the % read as 2 ('45C 992', '57C' read 'S70'); then any 'N%' (the
    # charging bolt after '91%' was read '9%' on the X6200, 12-05)
    m = re.search(r"\b[0-9OIS?]{2,3}\s?[C0O€]\s+(100|\d{1,2})(?:\s?%|[2Z](?=\s|$|%))", u) or \
        re.search(r"(\d{1,3})\s*%", u)
    pct = int(m.group(1)) if m else None
    if pct is not None and pct > 100 and str(pct).endswith("2"):
        pct = int(str(pct)[:-1])    # the % read as 2% ('91%' and the bolt after it read '912%' on the X6200, 12-05)
    m = re.search(r"\d{1,2}:\d{2}\s*[A-Z]{2,4}\s+([0-9OIS]{2})\s?[C0O]?(?=\s|$)", u) or \
        re.search(r"\b([0-9OI]{2,3})\s?C\b", u)
    c = int(m.group(1).replace("O", "0").replace("I", "1").replace("S", "5")) if m else None
    return pct, c


def _e_cs(t):
    """Every NNC the head's text was read as (its reads joined): one read of '59C' was 55 (the X6200, 12-05)"""
    u = " ".join(t.upper().split())
    got = re.findall(r"\d{1,2}:\d{2}\s*[A-Z]{2,4}\s+([0-9OIS]{2})\s?[C0O]?(?=\s|$)", u) + \
        re.findall(r"\b([0-9OI]{2,3})\s?C\b", u)
    return [int(x.replace("O", "0").replace("I", "1").replace("S", "5")) for x in got]


def _e_near(v, want, slack=3):
    # the slashed zero read 8, 6 or 9 too ('60C' read '66C' on the X6200, 12-05)
    may = {"0": "08", "8": "803", "3": "38", "6": "680", "9": "90", "1": "17", "7": "71", "5": "5S"}
    if v is None or want is None:
        return False
    s = f"{v:02d}"
    return any(abs(int(a + b) - want) <= slack for a in may.get(s[-2], s[-2]) for b in may.get(s[-1], s[-1])
               if (a + b).isdigit())


def _e_word_boxes(p, box, scale=4):
    """tesseract's words in box of picture p with their boxes in the picture's px: [(text, (x0, y0, x1, y1))]"""
    import subprocess as sp
    from PIL import Image, ImageOps
    if not p or not os.path.exists(oa.TESSERACT):
        return []
    im = Image.open(p).convert("L").crop(box)
    big = ImageOps.invert(im.resize((im.width * scale, im.height * scale), Image.LANCZOS))
    tmp = f"{p}.wb.png"
    big.save(tmp)
    try:
        out = sp.run([oa.TESSERACT, tmp, "-", "--psm", "7", "tsv"], capture_output=True, text=True, timeout=60).stdout
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    words = []
    for ln in out.splitlines()[1:]:
        f = ln.split("\t")
        if len(f) >= 12 and f[11].strip():
            x, y, w, h = (int(v) for v in f[6:10])
            words.append((f[11].strip(), (box[0] + x // scale, box[1] + y // scale, box[0] + (x + w) // scale,
                                          box[1] + (y + h) // scale)))
    return words


def _e_rgb(p, box):
    """The lit pixels' mean colour in box of picture p (its text), or None"""
    from PIL import Image
    im = Image.open(p).convert("RGB").crop(box)
    px = [c for c in im.getdata() if max(c) > 110]
    if len(px) < 6:
        return None
    return tuple(round(sum(c[i] for c in px) / len(px)) for i in range(3))


def _e_hue(c):
    import colorsys
    h, s, v = colorsys.rgb_to_hsv(*[x / 255 for x in c])
    return round(h * 360), round(s, 2)


def t_e_title_battery(o):
    """The title on every landscape screen of each radio (A-F): the processor's temperature (NNC) within 3 of
    thermal_zone0 and the battery's % within 3 of its battery log's (and the remote's bat on battery); the % in its
    colour band (over 30 %: the head's usual colour, the same hue as the time; else yellow/orange/red-orange/red by
    batt_rgb) judged by the digits' pixels; the icon after it (the bolt charging under 100 %, the plug on a supply, the
    level on the battery) and every colour band: asked of the remote's state keys 'bicon' and 'bcol' (a GUI hook: the
    icon and colour as the head draws them), with a power state the bench can set to walk the bands ('batt_fake
    EXT,BAT,CAP,CHG', 'batt_fake 0' the base's again)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            b = _e_battery(r)
            if not b:
                raise Refused(f"{n}: no battery log row in the last 5 minutes (/mnt/battery_log.csv)")
            try:
                zone = round(int(oa.ssh(r, "cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null; true").strip())
                             / 1000)
            except ValueError:
                zone = None
            out["log"], out["zone"] = b, zone
            with o.step(f"{n}: the title on A-F: NNC and the battery's %, its colour band") as s:
                seen = {}
                for pg in "ABCDEF":
                    bench.open_page(r, pg)
                    time.sleep(1.2)
                    got = None
                    for k in range(3):
                        p, t = _e_head_read(o, r, f"{n} title {pg} {k + 1}")
                        pct, c = _e_pct_c(t)
                        if pct is not None and c is not None:
                            got = (p, pct, c)
                            break
                        time.sleep(1.0)
                    if not got:
                        raise Refused(f"{n}: page {pg}'s title without a % and a temperature ({' '.join(t.split())[:120]!r})")
                    p, pct, c = got
                    if abs(pct - b["cap"]) > 3:
                        raise Refused(f"{n}: page {pg}'s title {pct} %, the battery log {b['cap']} %")
                    if zone is not None and not any(_e_near(x, zone) for x in _e_cs(t) + [c]):
                        raise Refused(f"{n}: page {pg}'s title {c}C, the processor's zone {zone}C")
                    seen[pg] = (pct, c)
                    if pg == "A":
                        # the %'s digits and the time's: the right part of the head, its % and its time read by box
                        words = _e_word_boxes(p, E_HEAD_BOX)
                        # the % sign read as another mark too ('99%' as '992' on the X6100, 12-05): the % read
                        # above, one mark after it
                        wp = next((b for w, b in words if "%" in w), None) or next(
                            (b for w, b in words if re.fullmatch(rf"{pct}[^\dC]", w) or w == f"{pct}2"), None)
                        wt = next((b for w, b in words if re.search(r"\d:\d\d", w)), None)
                        pr, tr = (_e_rgb(p, wp) if wp else None), (_e_rgb(p, wt) if wt else None)
                        out["rgb"] = {"pct": pr, "time": tr, "boxes": (wp, wt)}
                        if not wp:
                            raise Refused(f"{n}: the head's % not found by its word box ({[w for w, _ in words]})")
                        band = _e_colour_want(pct)
                        if pr and tr and band == "usual":
                            hp, ht = _e_hue(pr), _e_hue(tr)
                            if abs(hp[0] - ht[0]) > 25 and min(hp[1], ht[1]) > 0.25:
                                raise Refused(f"{n}: {pct} % over 30 in another colour than the time's ({pr} vs {tr})")
                        elif pr and band != "usual":
                            h = _e_hue(pr)[0]
                            ok = {"yellow": 40 <= h <= 70, "orange": 18 <= h <= 45, "red-orange": 5 <= h <= 30,
                                  "red": h <= 15 or h >= 340}[band]
                            if not ok:
                                raise Refused(f"{n}: {pct} %: the digits' hue {h} is not {band}")
                out["pages"] = seen
                s.confirm(str(seen))
            with o.step(f"{n}: the icon and the colour bands as drawn (state bicon, bcol; batt_fake)") as s:
                bench.open_page(r, "A")
                time.sleep(1.0)
                icon, col = r.state.get("bicon"), r.state.get("bcol")
                if icon is None or col is None:
                    raise Refused(f"needs a GUI hook: the remote's state keys 'bicon' (the head's battery icon: "
                                  f"CHARGE, PLUG, FULL, 3, 2, 1, EMPTY) and 'bcol' (the %'s colour, 0 the usual), and "
                                  f"'batt_fake EXT,BAT,CAP,CHG' to walk the bands (the icon now should be "
                                  f"{_e_icon_want(b)}, the colour {_e_colour_want(b['cap'])})")
                if str(icon) != _e_icon_want(b):
                    raise Refused(f"{n}: the icon {icon!r}, the battery log says {_e_icon_want(b)} ({b})")
                walk = {}
                try:
                    for cap, chg, ext in ((100, 0, 13.8), (98, 1, 13.8), (60, 0, 0.0), (30, 0, 0.0), (20, 0, 0.0),
                                          (15, 0, 0.0), (9, 0, 0.0)):
                        r.send(f"batt_fake {ext},8.0,{cap},{chg}")       # one word: a command is 4 at most
                        time.sleep(1.5)
                        bb = {"vbat": 8.0, "cap": cap, "vext": ext, "chg": bool(chg)}
                        walk[cap] = (r.state.get("bicon"), r.state.get("bcol"))
                        if str(walk[cap][0]) != _e_icon_want(bb):
                            raise Refused(f"{n}: faked {bb}: the icon {walk[cap][0]!r}, {_e_icon_want(bb)} wanted")
                        if (str(walk[cap][1]) in ("0", "")) != (_e_colour_want(cap) == "usual"):
                            raise Refused(f"{n}: faked {cap} %: the colour {walk[cap][1]!r} ({_e_colour_want(cap)})")
                finally:
                    r.send("batt_fake 0")
                out["walk"] = walk
                s.confirm(str(walk))
        return True, f"the title's temperature and battery on every screen, its icon and colours: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


# ---- The VOL line at the foot of every screen names the radio VOL sets; C-F follow the radio heard last ----

def _e_legend(o, r, label):
    p = oa.shot(o, r, label)
    txt = oa.ocr(p, oa.LEGEND_BOX, scale=4, psm=7, stretch=True) if p else ""
    return p, txt, oa._vol_said(txt)


def _e_names(n, rtl_tag, stick):
    """The radio VOL should name: the SDR's tag (RTLn ...) when it is the screen's, else the X6x00"""
    return "RTL" if stick else n.upper()


def _e_g_said(text):
    """(radio named, VOL) on page G: G has no legend at its foot (its layout fills the screen) but names the radio
    it listens through on its VIA line ('VIA X6100', 'VIA RTL0' with the SDR tuning it) and the X6x00's VOL on its
    knob line ('SQL 0  VOL 0'); the pixel font's lookalikes as _vol_said's ('VIA K61@A', 'SQL @ VOL @', 12-04)"""
    u = " ".join(text.upper().split())
    who = None
    for m in re.finditer(r"VIA\s*(RTL\S*|\S{0,2}6\s?[12I]\S{0,3})", u):
        name = m.group(1)
        who = name if name.startswith("RTL") else "X6200" if "62" in name.replace(" ", "") else \
            "X6100" if re.search(r"6\s?[1I]", name) else name
        if who in ("X6100", "X6200") or who.startswith("RTL"):
            break
    v = re.search(r"SQL\s*[0-9OIL@]+\s*V[O0]L\s*([0-9OIL@]+)", u)
    return who, (int(v.group(1).replace("O", "0").replace("@", "0").replace("I", "1").replace("L", "1")) if v else
                 None)


def _e_named_ok(said, want):
    who = said[0] or ""
    return who.startswith("RTL") if want == "RTL" else who == want


def t_e_vol_line(o):
    """Each radio with an SDR (else its own pages only), the legend at the foot read on every landscape screen: A
    names the X6x00 ('VOL: X6200 VOLUME n'), G (read upright; no legend: its VIA and knob lines) 'VIA X6200' and
    'SQL n  VOL n'; B names the SDR ('VOL: RTL0 VOLUME n'); C, D, E and F
    the radio heard last: the X6x00 with the X6x00 heard (set heard 0), the SDR with it heard (set heard 1). On A, VOL
    1 changes the remote's vol and the legend's pixels, back at 0; on B, VOL 1 changes rtl_vol (cfg) and the legend,
    put back. The speaker's choice and rtl_vol as found"""
    import orch_cov_ui as ou
    res = {}
    try:
        oa.page_both(o, "A")
        for n, r in _both(o):
            out = res[n] = {}
            sdr = r.state.get("sdr") == 1
            h0 = r.state.get("heard")
            with oa.cfg_kept(r, {"rtl_vol": int(oa.cfg(r, "rtl_vol") or 0)}):
                try:
                    with o.step(f"{n}: A and G name the {n.upper()}; B the SDR" + ("" if sdr else " (no SDR: B not "
                                                                                    "judged)")) as s:
                        for pg, stick in (("A", False), ("G", False)) + ((("B", True),) if sdr else ()):
                            bench.open_page(r, pg)
                            time.sleep(1.2)
                            if pg == "G":
                                p = oa.shot(o, r, f"{n} legend G")
                                t = oa.ocr(p, upright=True, psm=11) + "\n" + oa.ocr(p, upright=True, psm=6,
                                                                                     stretch=True) if p else ""
                                said = _e_g_said(t)
                            else:
                                _, t, said = _e_legend(o, r, f"{n} legend {pg}")
                            out[pg] = said
                            want = _e_names(n, None, stick)
                            if not _e_named_ok(said, want):
                                raise Refused(f"{n}: page {pg}'s legend names {said[0]!r} ({want} wanted): "
                                              f"{' '.join(t.split())[:120]!r}")
                        s.confirm(str({k: v for k, v in out.items()}))
                    for h, stick in ((0, False), (1, True)) if sdr else ((0, False),):
                        with o.step(f"{n}: heard {'the SDR' if stick else 'the ' + n.upper()}: C, D, E, F name it") \
                                as s:
                            bench.open_page(r, "A")
                            r.take_control()
                            r.send(f"set heard {h}")
                            r.wait(f"heard {h}", lambda: r.state.get("heard") == h, 5)
                            for pg in "CDEF":
                                bench.open_page(r, pg)
                                time.sleep(1.2)
                                _, t, said = _e_legend(o, r, f"{n} legend {pg} heard {h}")
                                out[f"{pg} heard {h}"] = said
                                want = _e_names(n, None, stick)
                                if not _e_named_ok(said, want):
                                    raise Refused(f"{n}: heard {h}, page {pg}'s legend names {said[0]!r} ({want} "
                                                  f"wanted): {' '.join(t.split())[:120]!r}")
                            s.confirm(str({k: v for k, v in out.items() if k.endswith(f"heard {h}")}))
                    with o.step(f"{n}: VOL 1 on A: vol and the legend change, back at 0") as s:
                        bench.open_page(r, "A")
                        time.sleep(1.0)
                        v0 = int(r.state.get("vol") or 0)
                        p0 = _e_legend(o, r, f"{n} legend A vol {v0}")[0]
                        r.send("knob vol 1")
                        r.wait("vol up one", lambda: int(r.state.get("vol") or 0) == v0 + 1, 4)
                        time.sleep(0.8)
                        p1 = _e_legend(o, r, f"{n} legend A vol {v0 + 1}")[0]
                        bench.ensure(r, {"vol": v0})
                        time.sleep(0.8)
                        p2 = _e_legend(o, r, f"{n} legend A vol {v0} again")[0]
                        moved, back = ou._diff(p0, p1, oa.LEGEND_BOX), ou._diff(p0, p2, oa.LEGEND_BOX)
                        out["A vol"] = (round(moved, 4), round(back, 4))
                        if moved < 3 * back + 0.0006:
                            raise Refused(f"{n}: VOL 1 on A: the legend changed {moved:.2%}, {back:.2%} back")
                        s.confirm(str(out["A vol"]))
                    if sdr:
                        with o.step(f"{n}: VOL 1 on B: rtl_vol and the legend change; back") as s:
                            bench.open_page(r, "B")
                            time.sleep(1.0)
                            rv0 = int(oa.cfg(r, "rtl_vol") or 0)
                            p0 = _e_legend(o, r, f"{n} legend B rtl_vol {rv0}")[0]
                            r.send("knob vol 1")
                            rv1 = oa.wait_cfg(r, "rtl_vol up one", lambda v: int(v or 0) == rv0 + 1, "rtl_vol", 4)
                            time.sleep(0.8)
                            p1 = _e_legend(o, r, f"{n} legend B rtl_vol {rv1}")[0]
                            bench.cfg_set(r, "rtl_vol", rv0)
                            time.sleep(0.8)
                            p2 = _e_legend(o, r, f"{n} legend B rtl_vol {rv0} again")[0]
                            moved, back = ou._diff(p0, p1, oa.LEGEND_BOX), ou._diff(p0, p2, oa.LEGEND_BOX)
                            out["B vol"] = (rv0, rv1, round(moved, 4), round(back, 4))
                            if int(r.state.get("vol") or 0) != v0:
                                raise Refused(f"{n}: VOL on B moved the X6x00's volume too ({r.state.get('vol')})")
                            if moved < 3 * back + 0.0006:
                                raise Refused(f"{n}: VOL 1 on B: the legend changed {moved:.2%}, {back:.2%} back")
                            s.confirm(str(out["B vol"]))
                finally:
                    if h0 in (0, 1, 2, 3):
                        r.send(f"set heard {h0}")
        return True, f"the VOL line names the radio VOL sets on every screen: {res}", res
    except Refused as e:
        return _err(e, res)
    finally:
        oa.home_both(o)


COVERS_E = {
    "df-whole-daemon": ([], ["df-daemon-lifecycle"]),
    "df-whole-kraken": (["df-daemon-lifecycle"], []),
    "g-whole-sdr-daemon": ([], ["g-sdr-tx-refusals"]),
    "g-whole-sdr-refusals": (["g-sdr-tx-refusals"], []),
    "sentry-whole-armed-knobs": ([], ["sentry-armed-knob-lock"]),
    "sentry-whole-armed-knobs-air": (["sentry-armed-knob-lock"], []),
    "sentry-whole-b-presets": ([], ["sentry-b-f2-preset"]),
    "sentry-whole-b-presets-hackrf": (["sentry-b-f2-preset"], []),
    "sentry-whole-b-kept": (["sentry-b-state-kept"], []),
    "sentry-whole-title-battery": (["sentry-title-battery"], []),
    "sentry-whole-vol-line": (["sentry-vol-line"], []),
}


def tests_e(Test, A, B):
    rows = [
        Test("df-whole-daemon", "both RX", "x6x00-df only while page I (its test source) or the web page holds it: "
             "page I, the web's reads and their 20 s let-go, run off", t_e_df_daemon, 260),
        Test("df-whole-kraken", "both RX", "the X6200 with the KrakenSDR (hands): page I lets AIRSPACE's spare, a "
             "watch channel and B's stick go, back after", t_e_df_kraken, 240),
        Test("g-whole-sdr-daemon", "both RX (a test device, nothing on the air)", "the SDR daemon's TX refusals into "
             "its test device: every band's edges, the services, AIRSPACE's feed; G on a receive-only SDR",
             t_e_g_sdr_daemon, 150),
        Test("g-whole-sdr-refusals", "both RX (G armed never, PTT never)", "the X6200 with a HackRF/bladeRF (hands): "
             "G's refusals by channel: DMR, not amateur, GMRS, South Korea's ranges, the WR12", t_e_g_sdr_refusals,
             420),
        Test("sentry-whole-armed-knobs", "both RX (armed, nothing keyed)", "armed on A and on G: the VFO and the MFK "
             "leave the dial, DIAL LOCKED said; another screen locks TX", t_e_armed_knobs, 150),
        Test("sentry-whole-b-presets", "both RX", "B's F2 round the presets the stick tunes, in order; F2 held with "
             "the VFO rolls three, none more at the release", t_e_b_presets, 180),
        Test("sentry-whole-b-presets-hackrf", "both RX", "the X6200 with a HackRF/bladeRF (hands): B's extra presets, "
             "D's 20 m on B", t_e_b_presets_hackrf, 180),
        Test("sentry-whole-b-kept", "both, one at a time (GUI restarts, planned)", "B's channel, preset and scan kept "
             "on other screens; channel, gain, squelch, view and both LISTENs over a restart", t_e_b_kept, 300),
        Test("sentry-whole-title-battery", "both RX", "the title's NNC and battery % on A-F against the kernel and "
             "the battery log, the %'s colour band; the icon and every band (a GUI hook)", t_e_title_battery, 150),
        Test("sentry-whole-vol-line", "both RX", "the VOL line names the X6x00 on A and G, the SDR on B, the radio "
             "heard on C-F; VOL 1 on A and on B", t_e_vol_line, 200),
    ]
    for s, l in ((A, B), (B, A)):
        rows.append(Test(f"sentry-whole-armed-knobs-air {s}>{l}", f"{s.upper()} TX, {l.upper()} RX (0.1 W, cable)",
                         f"the {s} on the air on A and on G: its VFO and MFK leave the dial",
                         lambda o, s=s, l=l: t_e_armed_knobs_air(o, s, l), 120))
    return rows


# ---- the coverage map and the Test rows ----

COVERS = {}
for _c in (COVERS_A, COVERS_B, COVERS_C, COVERS_D, COVERS_E,):
    COVERS.update(_c)


def tests(Test, A, B):
    """orch's Test rows of this module"""
    return tests_a(Test, A, B) + tests_b(Test, A, B) + tests_c(Test, A, B) + tests_d(Test, A, B) + tests_e(Test, A, B)
