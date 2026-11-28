"""The settings, system and screen features no test covered (2026-11-27, the coverage report's system, settings-*,
display, look and feel, main screen and Sentry common/B/H/pool/SCAN CFG areas, each needing nothing but the two
radios, the cable or an RTL-SDR): their orch tests, each judging itself from the radios' logs and files, the remote's
state and settings, or a picture of the screen measured against itself.

Nothing here transmits. A test that restarts a GUI says so on the console first (planned) and runs its stop and start
as one SSH command (never a stop alone). Every test ends with both radios on the Sentry's page A (home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import os
import re
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py: orch_cov_ui.H = sys.modules[__name__])


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _restart(o, n, why, between="true"):
    """n's GUI stopped, between run (its output returned), started again, all in one SSH command; said on the console
    as planned first; the bench's session connected again, the dial and mode as the other radio's"""
    import orch_cable as oc
    r = o.r[n]
    o.st.ev(f"{n}: its GUI restarts ({why}, planned)", "radio")
    o.planned[n] = f"planned: {why}"
    o.changing += 1
    try:
        out = oa.ssh(r, f"/etc/init.d/S95gui stop >/dev/null 2>&1\n{between}\n/etc/init.d/S95gui start >/dev/null 2>&1",
                     150)
        time.sleep(8)
        oc._reconnect(o, n, why)
        r.take_control()
        other = next(x for m, x in o.r.items() if m != n)
        try:
            bench.ensure(r, {"freq": int(other.state.get("freq", 0)), "mode": int(other.state.get("mode", 0))})
        except Refused as e:                # the lock on (the restart test's own): the dial as the GUI kept it
            o.st.ev(f"{n}: the dial not set as the other's after the restart: {e}", "radio")
        return out
    finally:
        o.changing -= 1
        o.planned.pop(n, None)


# ---- A GUI restart, and what it keeps and what it reads at start (perf-overlay, gpu-off-file,
#      sentry-resume-after-restart, cw-beacon-off-after-restart, sdr-daemon-persistent, network-x6100-wifi-power-held,
#      system-x6200-base-keeper, incoming-log-import, gui-restart-on-audio-loss, radio-core-freq-lock-per-band-mode,
#      sentry-b-state-kept) ----

ADIF = ("<ADIF_VER:5>3.1.4 <EOH>\n<CALL:5>Q2TST <QSO_DATE:8>20261127 <TIME_ON:6>120000 <BAND:3>20m "
        "<FREQ:9>14.074000 <MODE:3>FT8 <RST_SENT:3>-10 <RST_RCVD:3>-12 <EOR>\n")
STOP_PROBE = {
    # between the GUI's stop and its start: the X6200's base kept on by x6200-base-keeper; the X6100's WiFi up (this
    # very SSH command runs over it) and associated as long as before
    "x6200": "sleep 4; ps w | grep -q '[x]6200-base-keeper' && echo KEEPER_ON || echo KEEPER_OFF",
    "x6100": "sleep 4; cat /sys/class/net/wlan0/carrier 2>/dev/null | sed 's/^/CARRIER /'; "
             "cat /sys/class/net/wlan0/carrier_changes 2>/dev/null | sed 's/^/CHANGES /'",
}


def _connected_s(r):
    """The X6100's WiFi link changes so far (its driver tells no connected time): the same after a restart that kept
    the chip's power"""
    out = oa.ssh(r, "cat /sys/class/net/wlan0/carrier_changes 2>/dev/null")
    return int(out.split()[0]) if out.strip() else None


def _rtl_pid(r):
    import orch_gmrs as og
    try:
        return og._daemon_args(r.host, wait=2)[0]
    except Refused:
        return None


def t_restart(o):
    """Each radio's GUI restarted in turn (planned, one SSH command): before it, the Sentry on page D, the frequency
    lock on (per band), /mnt/perf and /mnt/gpu.off made and an ADIF file with one QSO (Q2TST, no OPERATOR) as
    /mnt/incoming_log.adi; while it is stopped the X6200's base keeper runs and the X6100's WiFi stays up and
    associated; after it, page D again, the lock still on, the SDR's daemon the same process, B's channel kept, MSG >
    CW's beacon off, the perf overlay's and the CPU's drawing said in the GUI's log, the QSO imported under the radio's
    callsign and the file renamed .bak. Then started again without perf and gpu.off, and once more by PulseAudio
    stopped: x6100_daemon starts the audio server and the GUI again, the ended run's log in /mnt/app_logs. The QSO
    taken out of the log after, every file put back"""
    res = {}
    done = []
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/perf", "/mnt/gpu.off", "/mnt/incoming_log.adi", "/mnt/incoming_log.adi.bak"):
                with o.step(f"{n}: before: page D, the lock on, the SDR's daemon, B's channel, the beacon's settings") \
                        as s:
                    bench.open_page(r, "D")
                    r.wait("page D", lambda: r.state.get("pg") == "D", 6)
                    lock_kept = oa.cfg_kept(r, {"lock_per_band": 1})
                    lock_kept.__enter__()
                    done.append((n, lock_kept))
                    r.send("set lock 1")
                    r.wait("the lock on", lambda: bool(r.state.get("ulock")), 4)
                    time.sleep(bench.DB_SETTLE_S)   # the GUI writes what changed every 3 s: the lock's bit saved
                    pid0, bhz0 = _rtl_pid(r), int(r.state.get("bhz") or 0)
                    bcn0 = oa.cfg(r, "cw_bcn_until")
                    conn0 = _connected_s(r) if n == "x6100" else None
                    s.confirm(f"page D, lock on, rtlspec {pid0}, B {bhz0}, beacon until {bcn0}, wlan changes {conn0}")
                with o.step(f"{n}: the GUI stopped and started (perf, gpu.off, an ADIF to import): the stop's probe") \
                        as s:
                    between = ("echo > /mnt/perf; echo > /mnt/gpu.off; "
                               f"printf '%s' '{ADIF}' > /mnt/incoming_log.adi; rm -f /mnt/incoming_log.adi.bak; "
                               + STOP_PROBE[n])
                    probe = _restart(o, n, "the restart test: perf, gpu.off, an ADIF import", between)
                    out["probe"] = " ".join(probe.split())
                    if n == "x6200" and "KEEPER_ON" not in probe:
                        raise Refused("x6200: x6200-base-keeper not running while its GUI was stopped")
                    if n == "x6100":
                        m = re.search(r"CHANGES (\d+)", probe)
                        after = _connected_s(r)
                        if "CARRIER 1" not in probe or (conn0 is not None and (not m or int(m.group(1)) != conn0
                                                                               or after != conn0)):
                            raise Refused(f"x6100: its WiFi over the restart: {out['probe']!r}, link changes "
                                          f"{conn0} before, {after} after")
                    s.confirm(out["probe"])
                with o.step(f"{n}: after: page D, the lock, the daemon, B, the beacon off, perf and the CPU drawing "
                            f"said, the QSO imported") as s:
                    r.wait("page D again", lambda: r.state.get("pg") == "D", 15)
                    if not r.state.get("ulock"):
                        raise Refused(f"{n}: the frequency lock not kept over the restart")
                    pid1, bhz1 = _rtl_pid(r), int(r.state.get("bhz") or 0)
                    if pid0 and pid1 != pid0:
                        raise Refused(f"{n}: the SDR's daemon was {pid0}, now {pid1}: not the same process")
                    if bhz0 and bhz1 != bhz0:
                        raise Refused(f"{n}: B's channel was {bhz0}, now {bhz1}")
                    if str(oa.cfg(r, "msg_cw_beacon")) not in ("0", ""):
                        raise Refused(f"{n}: MSG > CW's beacon reads {oa.cfg(r, 'msg_cw_beacon')!r} after the restart")
                    if str(oa.cfg(r, "cw_bcn_until")) != str(bcn0):
                        raise Refused(f"{n}: the beacon's Until was {bcn0}, now {oa.cfg(r, 'cw_bcn_until')}")
                    time.sleep(12)          # the overlay's first 'perf:' figures (each 10 s)
                    log = oa.ssh(r, "cat /tmp/x6100_log.txt", 20)
                    for want in ("perf: overlay on", "gpu: /mnt/gpu.off: the pictures drawn by the CPU"):
                        if want not in log:
                            raise Refused(f"{n}: no {want!r} in the GUI's log")
                    if not re.search(r"^perf: (?!overlay)", log, re.M):
                        raise Refused(f"{n}: the overlay's figures never came in the GUI's log")
                    own = oa.cfg(r, "callsign")
                    files, rows = "", []
                    for _ in range(10):         # the import runs in a thread of its own at start
                        files = oa.ssh(r, "ls /mnt/incoming_log.adi* 2>/dev/null; true")
                        rows = oa.ssh(r, "sqlite3 /mnt/qso_log.db \"select local_callsign from qso_log where "
                                         "remote_callsign='Q2TST'\"; true").split()
                        if rows or ".failed" in files:
                            break
                        time.sleep(1.0)
                    said = [t for _, t in r.msgs if "mport" in t][-2:]
                    if not rows or (own and rows[0] != own):
                        raise Refused(f"{n}: the imported QSO {'not in the log' if not rows else 'not under the radio callsign'}"
                                      f" (files {files.split()}, said {said})")
                    if "incoming_log.adi.bak" not in files or re.search(r"incoming_log\.adi$", files, re.M):
                        raise Refused(f"{n}: the ADIF file after the import: {files.split()} (said {said})")
                    out["after"] = "page D, lock on, daemon kept, B kept, beacon off, perf and CPU drawing said, " \
                                   "QSO imported (.bak)"
                    s.confirm(out["after"])
                with o.step(f"{n}: the QSO out of the log, the lock off; started again without perf and gpu.off") as s:
                    oa.ssh(r, "sqlite3 /mnt/qso_log.db \"delete from qso_log where remote_callsign='Q2TST'\"; "
                              "rm -f /mnt/incoming_log.adi.failed")
                    r.send("set lock 0")
                    _restart(o, n, "the restart test: perf and gpu.off taken away", "rm -f /mnt/perf /mnt/gpu.off")
                    log = oa.ssh(r, "cat /tmp/x6100_log.txt", 20)
                    if "gpu: /mnt/gpu.off" in log:
                        raise Refused(f"{n}: the CPU's drawing still said after gpu.off went")
                    s.confirm("normal start")
            with o.step(f"{n}: PulseAudio stopped: the audio server and the GUI started again, the run's log kept") as s:
                time.sleep(5)               # the X6200's audio server starts over with its GUI: settled first
                pid_gui = oa.ssh(r, "pidof x6100_gui; true").strip()
                logs0 = int(oa.ssh(r, "ls /mnt/app_logs | wc -l").strip() or 0)
                o.st.ev(f"{n}: its GUI restarts (PulseAudio stopped on purpose, planned)", "radio")
                o.planned[n] = "planned: the audio server stopped"
                o.changing += 1
                try:
                    # the audio server may be starting over just then (after the GUI's own restart): waited for
                    got = oa.ssh(r, "for i in $(seq 1 20); do p=$(pidof pulseaudio 2>/dev/null) && break; sleep 1; "
                                    "done; if [ -n \"$p\" ]; then kill $p; echo KILLED $p; else echo NOPA; fi; true")
                    if "KILLED" not in got:
                        raise Refused(f"{n}: no PulseAudio to stop in 20 s ({got.strip()!r})")
                    end = time.time() + 40
                    new = ""
                    while time.time() < end:
                        time.sleep(2)
                        new = oa.ssh(r, "pidof x6100_gui; pidof pulseaudio >/dev/null && echo PA; true").strip()
                        if "PA" in new and new.split()[0] not in ("", pid_gui, "PA"):
                            break
                    import orch_cable as oc
                    time.sleep(6)
                    oc._reconnect(o, n, "PulseAudio stopped")
                    r.take_control()
                finally:
                    o.changing -= 1
                    o.planned.pop(n, None)
                gui = new.split()[0] if new and new.split()[0] != "PA" else ""
                logs1 = int(oa.ssh(r, "ls /mnt/app_logs | wc -l").strip() or 0)
                if not gui or gui == pid_gui or "PA" not in new:
                    raise Refused(f"{n}: after PulseAudio stopped: GUI {gui or 'none'} (was {pid_gui}), {new!r}")
                if logs1 <= logs0 and logs0 < 30:
                    raise Refused(f"{n}: no new log in /mnt/app_logs ({logs0} -> {logs1})")
                out["audio_loss"] = f"GUI {pid_gui} -> {gui}, app_logs {logs0} -> {logs1}"
                s.confirm(out["audio_loss"])
        return True, f"both GUIs restarted three ways, each kept and read what it should: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, k in done:
            try:
                o.r[n].send("set lock 0")
                k.__exit__(None, None, None)
            except Exception as e:  # noqa: BLE001
                o.st.ev(f"{n}: the lock setting not put back: {e}", "bad")
        for n, r in _both(o):
            try:
                oa.ssh(r, "sqlite3 /mnt/qso_log.db \"delete from qso_log where remote_callsign='Q2TST'\"; "
                          "rm -f /mnt/perf /mnt/gpu.off /mnt/incoming_log.adi.failed")
                log = oa.ssh(r, "cat /tmp/x6100_log.txt", 20)
                if "perf: overlay on" in log or "gpu: /mnt/gpu.off" in log:     # left on by a step that failed
                    _restart(o, n, "the restart test: a clean start after it", "true")
            except (Refused, OSError):
                pass
        oa.home_both(o)


# ---- Display settings that change the classic screen where they say (settings-display-*, display-*) ----

# (feature, setting, the other value to try, its box on the classic screen (landscape px) that must change)
DISPLAY = [
    ("settings-display-band-plan-strip", "band_plan", lambda v: 0 if str(v) != "0" else 1, (0, 150, 800, 175)),
    ("settings-display-filter-shade", "filter_shade", lambda v: 0 if str(v) != "0" else 4, (0, 140, 800, 330)),
    ("settings-display-spectrum", "spectrum_show", lambda v: 1 if str(v) == "0" else 0, (0, 130, 800, 400)),
]


def _diff(a, b, box, thr=40):
    """The share of box's pixels that differ by more than thr grey levels between pictures a and b (0-1)"""
    from PIL import Image, ImageChops
    ia, ib = Image.open(a).convert("L").crop(box), Image.open(b).convert("L").crop(box)
    d = ImageChops.difference(ia, ib).point(lambda x: 255 if x > thr else 0)
    return sum(1 for p in d.getdata() if p) / float(ia.width * ia.height)


def t_display_settings(o):
    """On each radio's classic screen, each display setting set the other way (its cfg, read back): its part of the
    screen changes more than the screen moves by itself between two pictures (the waterfall's own scroll measured
    first), and set back it comes back near where it was; the settings put back as found"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the classic screen") as s:
                oc.classic(r)
                time.sleep(1.5)
                s.confirm("classic")
            for feat, name, other, box in DISPLAY:
                with o.step(f"{n}: {name} the other way: {feat}'s part of the screen changes, and back") as s:
                    v0 = oa.cfg(r, name)
                    a1 = oa.shot(o, r, f"{name} as found a")
                    time.sleep(0.6)
                    a2 = oa.shot(o, r, f"{name} as found b")
                    alone = _diff(a1, a2, box)
                    extra = {"smeter_needle": 1} if name == "smeter_lamp" else {}     # the lamp lights the needle
                    if extra:
                        needle = oa.cfg_kept(r, extra)
                        needle.__enter__()
                        time.sleep(1.0)
                        a1 = oa.shot(o, r, f"{name} as found a (needle)")
                        time.sleep(0.6)
                        a2 = oa.shot(o, r, f"{name} as found b (needle)")
                        alone = _diff(a1, a2, box)
                    with oa.cfg_kept(r, {name: other(v0)}):
                        time.sleep(1.5)
                        b = oa.shot(o, r, f"{name} {other(v0)}")
                        moved = _diff(a2, b, box)
                    time.sleep(1.5)
                    c = oa.shot(o, r, f"{name} back")
                    back = _diff(a2, c, box)
                    if extra:
                        needle.__exit__(None, None, None)
                    out[name] = (round(alone, 3), round(moved, 3), round(back, 3))
                    if moved < max(0.01, 2.5 * alone):
                        raise Refused(f"{n}: {name} {v0} -> {other(v0)} changed its part of the screen {moved:.1%}, "
                                      f"the screen by itself {alone:.1%}")
                    if back > max(0.6 * moved, 2.5 * alone + 0.01):
                        raise Refused(f"{n}: {name} back to {v0}: its part {back:.1%} off the first picture "
                                      f"(the change was {moved:.1%})")
                    s.confirm(f"by itself {alone:.1%}, set {moved:.1%}, back {back:.1%}")
        return True, f"each display setting changed its part of the classic screen and came back: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- The radios' system tools read only (system-base-fw-flash-check, system-update-integrity) ----

def t_system_readonly(o):
    """On each radio, read only: x6x00-base-flash --check takes its own base firmware file (Xiegu's, named, this radio
    said) and refuses the other radio's, by its name and renamed (identified by its contents), 'nothing was sent to
    the base'; x6100-update bundle-info refuses a bundle made for the other radio and one that would write outside its
    allowed folders (only the manifest is read: nothing staged, nothing changed)"""
    import json
    import subprocess
    import tarfile
    import tempfile
    res = {}
    own = {"x6100": "/mnt/base_update/X6100_BBFW_V1.1.9_251127001.xgf",
           "x6200": "/mnt/base_update/x6200_mcu_20260820141208.xgf"}
    tmp = tempfile.mkdtemp()
    try:
        with o.step("base firmware: each radio's own file checked, the other's refused by its name and renamed") as s:
            for n, r in _both(o):
                other_n = next(m for m in own if m != n)
                ok = oa.ssh(r, f"x6x00-base-flash --check {own[n]} 2>&1; true")
                if f"this radio is an {n.upper()}" not in ok or "refused" in ok:
                    raise Refused(f"{n}: --check of its own file said {' '.join(ok.split())[:160]!r}")
                local = os.path.join(tmp, os.path.basename(own[other_n]))
                subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes",
                                f"root@{o.r[other_n].host}:{own[other_n]}", local], check=True, timeout=60)
                for dest in (f"/tmp/{os.path.basename(own[other_n])}", "/tmp/bench_unknown_name.xgf"):
                    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{r.host}:{dest}"],
                                   check=True, timeout=60)
                    try:
                        out = oa.ssh(r, f"x6x00-base-flash --check {dest} 2>&1; echo RC=$?")
                    finally:
                        oa.ssh(r, f"rm -f {dest}")
                    if "refused" not in out or "nothing was sent to the base" not in out:
                        raise Refused(f"{n}: --check of the {other_n}'s file as {os.path.basename(dest)} said "
                                      f"{' '.join(out.split())[:160]!r}")
                res[f"{n} fw"] = "own checked, the other's refused (named and renamed)"
            s.confirm(str(res))
        with o.step("update bundles: another radio's refused, one writing outside the allowed folders refused") as s:
            for n, r in _both(o):
                other_n = next(m for m in own if m != n)
                for label, man in (("other radio", {"product": "GoldCorpHF", "model": other_n, "version": "0.0.0-test",
                                                    "files": []}),
                                   ("outside", {"product": "GoldCorpHF", "model": n, "version": "0.0.0-test",
                                                "files": [{"path": "/root/bench_test", "sha256": "0" * 64}]})):
                    mpath = os.path.join(tmp, "manifest.json")
                    with open(mpath, "w") as f:
                        json.dump(man, f)
                    bpath = os.path.join(tmp, f"bench_{label.replace(' ', '_')}.tar.gz")
                    with tarfile.open(bpath, "w:gz") as tf:
                        tf.add(mpath, arcname="manifest.json")
                    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", bpath, f"root@{r.host}:/tmp/bench_b.tgz"],
                                   check=True, timeout=60)
                    try:
                        out = oa.ssh(r, "x6100-update bundle-info /tmp/bench_b.tgz 2>&1; echo RC=$?")
                    finally:
                        oa.ssh(r, "rm -f /tmp/bench_b.tgz")
                    want = (f"the bundle is for the {other_n.upper()}" if label == "other radio"
                            else "the bundle wants to write /root/bench_test: refused")
                    if want not in out or "RC=0" in out:
                        raise Refused(f"{n}: bundle-info of a bundle {label} said {' '.join(out.split())[:160]!r}")
                    res[f"{n} {label}"] = want
            s.confirm(str(res))
        return True, f"both radios' tools refuse the other radio's firmware and bundles, read only: {res}", res
    except (Refused, subprocess.SubprocessError, OSError) as e:
        return False, str(e), res
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)



# ---- The classic screen's status line (main-screen-status-bar-state, main-screen-battery-indicator,
#      main-screen-status-wifi-icon) ----

def _green_px(path, box):
    """Pixels in box that are plainly green (the WiFi icon connected)"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    return sum(1 for (rr, g, b) in im.getdata() if g > 120 and g > rr + 40 and g > b + 40)


def _lit_px(path, box):
    """Pixels in box lit bright (L over 150: an icon drawn in the theme's colour, as the Sentry's gold)"""
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    return sum(1 for v in im.getdata() if v > 150)


def t_classic_status(o):
    """Each radio's classic screen, its top lines read off the picture: VFO-A, the mode, AGC and its setting, PRE/ATT;
    the charge at the top right ('NN%'); the WiFi icon lit (green in the colour themes, the theme's colour in others:
    the radio is on its network, the bench talks to it)"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: the classic screen's status line, charge and WiFi icon") as s:
                oc.classic(r)
                time.sleep(1.5)
                p = oa.shot(o, r, "classic status")
                txt = oa.ocr(p, box=(0, 0, 800, 60), psm=6, scale=3) + "\n" + oa.ocr(p, box=(0, 0, 800, 60), psm=11)
                up = txt.upper()
                miss = [w for w, rx in (("VFO-A", r"VFO[- ]?A"), ("the mode", r"\b(USB|LSB|CW|AM|NFM)"),
                                        ("AGC", r"AGC|FAST|SLOW|AUTO|\bOFF\b"), ("the charge", r"\d{1,3}\s?%"))
                        if not re.search(rx, up)]
                green = _green_px(p, (0, 30, 70, 62)) + _lit_px(p, (10, 32, 60, 60))     # green, or the theme's
                res[n] = {"text": " ".join(up.split())[:100], "green": green}
                if miss:
                    raise Refused(f"{n}: the status line reads no {miss} ({res[n]['text']!r})")
                if green < 15:
                    raise Refused(f"{n}: the WiFi icon not lit ({green} lit pixels)")
                s.confirm(f"{res[n]['text'][:60]}; WiFi icon lit ({green} px)")
        return True, f"both classic screens show VFO-A, the mode, AGC, the charge and a green WiFi icon: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- Settings taken and kept (settings-general-freq-acceleration, text-log-settings, settings-walkie-microphone,
#      settings-audio-microphone, settings-audio-moni-level, settings-txcal-tx-ranges, tx-ranges-choice,
#      settings-general-transverters) ----

# (feature, setting, the other value): each set through its own validator (the remote's cfg), read back, put back
KEPT = [
    ("settings-general-freq-acceleration", "freq_accel_onset", lambda v: 4 if str(v) != "4" else 2),
    ("text-log-settings", "textlog_mb", lambda v: 5 if str(v) != "5" else 10),
    ("settings-walkie-microphone", "walkie_mic", lambda v: 1 if str(v) != "1" else 0),
    ("settings-audio-microphone", "hmic", lambda v: 25 if str(v) != "25" else 20),
    ("settings-audio-moni-level", "moni", lambda v: 5 if str(v) != "5" else 0),
    ("settings-txcal-tx-ranges", "tx_ranges", lambda v: 1 if str(v) != "1" else 0),
    ("settings-general-transverters", "transverter_1_shift", lambda v: 116000000 if str(v) != "116000000" else 0),
]


def t_settings_kept(o):
    """On each radio a set of settings each set the other way through its own validator (the remote's cfg), read back
    as set, read again a second later (kept), and put back as found: the frequency acceleration's onset, the text
    log's size limit, the walkie's microphone, the hand mic's gain, the Moni level, the TX ranges, a transverter's
    shift; an out-of-range value refused (the onset 9: still as it was)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: each setting set the other way, kept, put back; the onset 9 refused") as s:
                for feat, name, other in KEPT:
                    v0 = oa.cfg(r, name)
                    with oa.cfg_kept(r, {name: other(v0)}):
                        time.sleep(1.0)
                        again = oa.cfg(r, name)
                        if str(again) != str(other(v0)) and not oa._same_num(again, other(v0)):
                            raise Refused(f"{n}: {name} read {again!r} a second after it was set to {other(v0)!r}")
                    out[name] = f"{v0} -> {other(v0)} -> {oa.cfg(r, name)}"
                v0 = oa.cfg(r, "freq_accel_onset")
                bench.cfg_set(r, "freq_accel_onset", 9)
                got = oa.cfg(r, "freq_accel_onset")
                bench.cfg_set(r, "freq_accel_onset", v0)
                if not str(got).isdigit() or not 1 <= int(got) <= 5:
                    raise Refused(f"{n}: the onset 9 (outside 1-5) read back {got!r}")
                out["onset 9"] = f"held in 1-5 ({got})"
                s.confirm(str(out))
        return True, f"each setting taken, kept and put back on both; out of range refused: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- The Sentry's NOW readings (scancfg-now-box, sentry-now-sun) ----

def t_sentry_now(o):
    """Each radio's SCAN CFG (from page A) shows its NOW box naming what each radio's scan does ('A X6100/X6200 ...');
    page D's rows say NOW as OPEN, CLOSED, LOCAL, OPENING, CLOSING or 'n SIG' (from the sun at the fix, the phone's
    position or the QTH locator)"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: SCAN CFG's NOW box names the X6x00's scan") as s:
                bench.open_page(r, "A")
                cb.cfg_open(r, "A")
                time.sleep(1.2)
                p = oa.shot(o, r, "scan cfg now")
                txt = (oa.ocr(p, box=(0, 330, 800, 390), psm=6, scale=3) + "\n" + oa.ocr(p, psm=11)).upper()
                cb.cfg_close(r)
                if not re.search(r"\bA\s+[XK]\s?6\s?[12I]\s?[0O8@]\s?[0O8@]\s+[A-Z]", txt) or "LAST" not in txt:
                    raise Refused(f"{n}: SCAN CFG's NOW box names no 'A {n.upper()} <doing>' and LAST locks "
                                  f"({' '.join(txt.split())[:140]!r})")
                res[f"{n} scan cfg"] = "NOW: A " + n.upper()
                s.confirm(res[f"{n} scan cfg"])
        with o.step("both on page D: its rows' NOW from the sun or live signals") as s:
            oa.page_both(o, "D")
            time.sleep(1.5)
            for n, r in _both(o):
                p = oa.shot(o, r, "page D now")
                txt = (oa.ocr(p, psm=11) + "\n" + oa.ocr(p, psm=6, stretch=True)).upper()
                words = re.findall(r"\b(OPEN|CLOSED|LOCAL|OPENING|CLOSING|\d+\s?SIG)\b", txt)
                res[f"{n} D"] = sorted(set(words))
                if len(words) < 3:
                    raise Refused(f"{n}: page D's NOW column reads {words}")
            s.confirm(str({k: v for k, v in res.items() if k.endswith(" D")}))
        return True, f"SCAN CFG's NOW box and page D's NOW read on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)



# ---- sentry-a-place: A's place follows a dial set from outside the Sentry; a scan started lets go of A's lock ----
# The owner's two questions of 2026-11-28 (F1 off and A's lock, a remote dial set and A's place), left to the logic:
# a dial set from the remote moves A's place (before, A kept the old one: AUTO stopped only on what the old place's
# picture had, and a lock's end tuned the radio back there), lets go of a lock and stops a scan there; F1 starting a
# scan lets go of a lock, a held one too (before, the scan waited behind it for good). Receive only, in BROWSE (a lock
# only by the MFK's push: it never ends by itself), C LOG put back after. The lock needs a signal in a band (F1 scans
# the dial's band): the first of LOCK_TRY whose push locks (the X6100, 2026-11-28 12:01: its own 50.1021 MHz, 27.1981
# in CB, broadcasters at 9.595, 11.790 and 0.702 MHz; nothing at 50.3, 28.4, 15.4, 7.35 or 1.0)
PLACE_AT = (14200000, 14150000, 14250000)       # 20 m: A's place before, set, and set while scanning
LOCK_TRY = (50100000, 27185000, 9600000, 11800000, 700000)
LOCK_AWAY_HZ = 200000                           # the dial set this far off a lock (in the band still, or past it)


def _a(r):
    return {k: r.state.get(k) for k in ("freq", "alock", "aheld", "aplace")}


def _until(r, cond, secs):
    t0 = time.time()
    while time.time() - t0 < secs:
        if cond(r.state):
            return True
        time.sleep(0.1)
    return cond(r.state)


def _stays(r, hz, secs):
    """The dial on hz all of secs"""
    t0 = time.time()
    while time.time() - t0 < secs:
        if int(r.state.get("freq") or 0) != hz:
            return False
        time.sleep(0.1)
    return True


def _a_lock_on(r, f):
    """A's MFK pushed with the dial set to f (its picture given 2.5 s first): the lock's frequency, or None"""
    r.send(f"set freq {f}")
    _until(r, lambda st: int(st.get("freq") or 0) == f, 2.0)
    time.sleep(2.5)                         # the new dial's picture
    bench.tap(r, "MFK")
    return int(r.state.get("alock")) if _until(r, lambda st: int(st.get("alock") or 0) != 0, 2.0) else None


def _a_place_one(o, n, r, res):
    """sentry-a-place on radio n (the other waits on 14.200 USB, declared apart): True, False, or None when no signal
    in LOCK_TRY gave A a lock (its lock steps not run)"""
    import suite_air_c as ac
    import suite_cover_b as cb
    h = r.host
    out = res.setdefault(n, {})
    g = cb.gstate(h)
    dwell = g.get("s.dwell", 2000) / 1000
    f0, f1, f2 = PLACE_AT
    with o.step(f"{n}: a dial set moves A's place ({f0 / 1e6:.3f} -> {f1 / 1e6:.3f})") as s:
        bench.ensure(r, {"freq": f0, "mode": 2})
        _until(r, lambda st: abs(int(st.get("aplace") or 0) - f0) <= 1500, 3.0)
        p0 = _a(r)["aplace"]
        r.send(f"set freq {f1}")
        moved = _until(r, lambda st: abs(int(st.get("aplace") or 0) - f1) <= 1500, 3.0)
        stays = _stays(r, f1, 2.0)
        out["place"] = {"before": p0, "after": _a(r)["aplace"], "dial_stayed": stays}
        if not (moved and stays):
            raise Refused(f"{n}: A's place {p0} -> {_a(r)['aplace']} after the dial was set to {f1} (wanted it there), "
                          f"the dial stayed {stays}")
        s.confirm(f"A's place {p0} -> {_a(r)['aplace']}, the dial stayed")
    with o.step(f"{n}: A's F1 scans 20 m; a dial set ({f2 / 1e6:.3f}) stops the scan there") as s:
        start = int(r.state.get("freq") or 0)
        bench.tap(r, "F1")
        hopped = _until(r, lambda st: int(st.get("freq") or 0) != start, dwell + 3.0)
        on = cb.gwait(h, lambda g: g.get("s.rout") == 2, 5).get("s.rout")
        r.send(f"set freq {f2}")
        off = cb.gwait(h, lambda g: g.get("s.rout") == 0, 5).get("s.rout")
        _until(r, lambda st: int(st.get("freq") or 0) == f2, 2.0)
        stays = _stays(r, f2, 2 * dwell + 1.0)
        a = _a(r)
        out["scan"] = {"hopped": hopped, "routine_on": on, "routine_after_set": off, "dial_stayed": stays,
                       "place": a["aplace"]}
        if off != 0:
            cb.gwait(h, lambda g: g.get("s.rout") == 0, 1)
            bench.tap(r, "F1")              # the scan off again for the steps after
            cb.gwait(h, lambda g: g.get("s.rout") == 0, 5)
        if not (hopped and on == 2 and off == 0 and stays and abs(int(a["aplace"] or 0) - f2) <= 1500):
            raise Refused(f"{n}: F1 scanning {hopped} (routine {on}); the dial set to {f2}: routine {off} (0 wanted), "
                          f"the dial stayed {stays} {2 * dwell + 1:.0f} s, A's place {a['aplace']}")
        s.confirm(f"scanning (the dial moved), routine 2; set {f2}: routine 0, the dial stayed "
                  f"{2 * dwell + 1:.0f} s, A's place {a['aplace']}")
    lock_hz = at = None
    with o.step(f"{n}: a signal for A's MFK to lock on, in a band ({', '.join(f'{x / 1e6:g}' for x in LOCK_TRY)})"
                ) as s:
        old = [hz for hz, _, _ in ac.log_rows(h)]
        # a C LOG entry there would only count up (the put-back can't undo that)
        free = [f for f in LOCK_TRY if cb.tunes(r.name, f) and not any(abs(f - x) < 30000 for x in old)]
        tried = []
        for f in free:
            got = _a_lock_on(r, f)
            tried.append(f"{f / 1e6:g} {'LOCK ' + str(got) if got else 'nothing'}")
            if got:
                lock_hz, at = got, f
                break
        out["lock_tries"] = tried
        s.confirm(f"locked on {lock_hz} (the dial set to {at})" if lock_hz else
                  f"no signal there for A to lock on ({'; '.join(tried) or 'none free of C LOG entries'}): its lock "
                  f"steps not run")
    if not lock_hz:
        return None
    with o.step(f"{n}: a dial set {LOCK_AWAY_HZ // 1000} kHz off lets go of A's lock; the dial stays where set") as s:
        away = at + LOCK_AWAY_HZ
        r.send(f"set freq {away}")
        let_go = _until(r, lambda st: int(st.get("alock") or 0) == 0, 3.0)
        _until(r, lambda st: int(st.get("freq") or 0) == away, 2.0)
        stays = _stays(r, away, 4.0)        # before: the lock stayed on, and in AUTO its end tuned the radio back
        a = _a(r)
        out["set_lets_go"] = {"let_go": let_go, "dial_stayed": stays, "place": a["aplace"]}
        if not (let_go and stays and abs(int(a["aplace"] or 0) - away) <= 1500):
            raise Refused(f"{n}: the dial set to {away} with A locked on {lock_hz}: the lock let go {let_go} (alock "
                          f"{a['alock']}), the dial stayed {stays}, A's place {a['aplace']}")
        s.confirm(f"the lock let go, the dial stayed on {away}, A's place {a['aplace']}")
    with o.step(f"{n}: A locked again (on {lock_hz}, or another signal if it has gone), the VFO turned (MANUAL: the "
                f"lock held), F1: the lock let go and the band scanned") as s:
        again, relock = None, []            # a CB carrier there 13:37 was gone 3 s later (2026-11-28): the others too
        for f in [at] + [x for x in free if x != at]:
            again = _a_lock_on(r, f)
            relock.append(f"{f / 1e6:g} {'LOCK ' + str(again) if again else 'nothing'}")
            if again:
                break
        out["relock"] = relock
        if not again:
            raise Refused(f"{n}: A's MFK found no signal to lock on again ({'; '.join(relock)}; {_a(r)})")
        r.send("knob main 1")               # by hand: MANUAL, the lock held (the case the scan waited behind)
        held = _until(r, lambda st: int(st.get("aheld") or 0) == 1, 2.0)
        here = int(r.state.get("freq") or 0)
        bench.tap(r, "F1")
        let_go = _until(r, lambda st: int(st.get("alock") or 0) == 0, 3.0)
        on = cb.gwait(h, lambda g: g.get("s.rout") == 2, 5).get("s.rout")
        hopped = _until(r, lambda st: abs(int(st.get("freq") or 0) - here) > 3000, dwell + 3.0)
        bench.tap(r, "F1")
        off = cb.gwait(h, lambda g: g.get("s.rout") == 0, 5).get("s.rout")
        out["f1_lets_go"] = {"held": held, "let_go": let_go, "routine": on, "hopped": hopped, "off": off}
        if not (held and let_go and on == 2 and hopped and off == 0):
            raise Refused(f"{n}: locked on {lock_hz}, the VFO: held {held}; F1: the lock let go {let_go}, routine {on}, "
                          f"the dial moved on {hopped}; F1 again: routine {off}")
        s.confirm(f"locked on {again}; held {held}; F1: the lock let go, routine 2, the dial moved on from {here}; "
                  f"F1 again: off")
    return True


def t_sentry_a_place(o):
    """On each radio in turn (the other on 14.200 USB, declared apart), receive only, in BROWSE: a dial set from the
    remote moves A's place (the state's aplace) and stops A's scan there; A's MFK locked on a signal in a band, a dial
    set off it lets go of the lock and the dial stays where set; locked again and held by a turn of the VFO, F1 lets go
    of it and scans the band. C LOG put back after; both end on page A, alike"""
    import suite_air_c as ac
    import suite_cover_b as cb
    res, ok, ran, said = {}, True, 0, []
    for n, r in o.r.items():
        if "aplace" not in r.state:
            raise Refused(f"{n}: its GUI's state has no aplace (A's place): a GUI from before 2026-11-28")
    for n, r in _both(o):
        other = H.B if n == H.A else H.A
        h = r.host
        why = cb.a_idle(r, h)
        if why:
            said.append(f"{n}: {why}: not run there")
            continue
        before = cb.log_text(h)
        with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED, "filter": bench.STEPPED,
                          "agc": bench.STEPPED, "zoom": bench.STEPPED},
                         f"sentry-a-place on {n}: its dial set, scanned and locked by the test, {other} waits on 14.200 "
                         f"USB"):
            o.changing += 1
            try:
                bench.ensure(o.r[other], {"freq": 14200000, "mode": 2})
                bench.open_page(r, "A")
                time.sleep(1.0)
                try:
                    got = _a_place_one(o, n, r, res)
                except Refused as e:
                    got, ok = False, False
                    said.append(str(e))
                if got:
                    ran += 1
                    said.append(f"{n}: place, scan stop, lock let go by a dial set and by F1, all as wanted")
                elif got is None:
                    ran += 1
                    said.append(f"{n}: place and scan stop as wanted; no signal for a lock ({res[n].get('lock_tries')})")
                if cb.gstate(h).get("s.rout", 0) != 0:
                    bench.tap(r, "F1")
                    cb.gwait(h, lambda g: g.get("s.rout") == 0, 5)
                r.send(f"set freq {cb.quiet_hz(r)}")    # no lock while C LOG is put back
                time.sleep(1.5)
                cl = []
                back = ac.c_log_back(r, h, before, cl)
                res[n]["c_log_back"] = back
                if not back:
                    ok = False
                    said.append(f"{n}: C LOG not put back ({'; '.join(cl)})")
                # alike with the other again before the declaration ends: the X6100 left on its quiet 41.75 MHz read
                # OUT OF SYNC while the X6200's part began (2026-11-28)
                bench.ensure(r, {"freq": 14200000, "mode": 2})
            finally:
                o.changing -= 1
    oa.home_both(o)
    locked = [n for n in res if "f1_lets_go" in res[n]]
    if ok and not ran:
        return None, "; ".join(said), res
    if ok and not locked:
        return None, "; ".join(said) + " (no radio had a signal to lock on: the lock steps not run)", res
    return ok, "; ".join(said), res


# ---- Settings > Info's cards (settings-info-firmware, settings-info-power-box) ----

def t_settings_info(o):
    """Settings opened on both, its Info tab: the FIRMWARE card names the firmware's version (the remote's own) and
    the base's; the X6200's its PA bias; the POWER box says Battery, External and Time left; closed after"""
    res = {}
    names = ("Settings",)
    try:
        for n, r in _both(o):
            with o.step(f"{n}: Settings > Info: the FIRMWARE card and the POWER box") as s:
                r.take_control()
                r.send("open 104")
                r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
                oa.press_label(r, r"^Info", names, rest=1.2)
                time.sleep(1.0)
                p = oa.shot(o, r, "settings info")
                txt = oa.ocr(p, box=(160, 120, 795, 420), psm=6, scale=2).upper()
                for k in range(4):              # the POWER box under the FIRMWARE card: the MFK walks down to it
                    oa.turn(r, "mfk", 3, names, rest=0.8)
                    q = oa.shot(o, r, f"settings info down {k + 1}")
                    txt += "\n" + oa.ocr(q, box=(160, 120, 795, 420), psm=6, scale=2).upper()
                    if "TIME LEFT" in txt:
                        break
                want = ["FIRMWARE", "BATTERY", "EXTERNAL", "TIME LEFT"] + (["BIAS"] if n == "x6200" else [])
                miss = [w for w in want if not oa.ocr_has(txt, w)]
                if not re.search(r"[0O@]\.3\.1\d", txt):
                    miss.append("the firmware's version")
                res[n] = "ok" if not miss else miss
                r.send("close")
                if miss:
                    raise Refused(f"{n}: Settings > Info reads no {miss} ({' '.join(txt.split())[:140]!r})")
                s.confirm("FIRMWARE with its version, POWER box" + (", PA bias" if n == "x6200" else ""))
        return True, f"Settings > Info's FIRMWARE card and POWER box read on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)



# ---- The QTH locator on the screen; a memory channel's name on the strip (settings-general-callsign-qth,
#      main-screen-channel-name) ----

CH_BOX = (20, 78, 280, 106)     # the dial row's left: a memory channel's 'CH NAME' in its frame, else the band


def t_qth_channel(o):
    """On each radio's classic screen: the QTH locator set to AA00aa (the remote's cfg, read back) shows at the top
    right (as typed: AA00aa; the pixel font's zeros read 0, O, G, B, D, Q, 8 or @), and back as found; a memory channel BENCHCH added at 14.205 USB (the channels file kept aside,
    put back byte for byte): on its frequency the strip says 'CH BENCHCH', tuned 1 kHz off it does not"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the QTH locator AA00aa on the classic screen, and back") as s:
                oc.classic(r)
                with oa.cfg_kept(r, {"qth": "AA00aa"}):
                    time.sleep(1.5)
                    p = oa.shot(o, r, "qth aa00aa")
                    txt = oa.ocr(p, box=(600, 60, 800, 115), psm=6, scale=3).upper()
                    if not re.search(r"AA[0OGBDQ8@]{2}AA", txt.replace(" ", "")):
                        raise Refused(f"{n}: the locator AA00aa not shown at the top right ({txt.strip()!r})")
                out["qth"] = "AA00aa shown"
                s.confirm(out["qth"])
            with o.step(f"{n}: a memory channel BENCHCH at 14.205 USB: 'CH BENCHCH' on its frequency, not 1 kHz off") \
                    as s:
                with oa.file_kept(r, "/mnt/channels.json"):
                    oa._ch_add(r, "BENCHCH", 14205000, "USB")
                    o.changing += 1
                    try:
                        bench.ensure(r, {"freq": 14205000, "mode": 2})
                        time.sleep(1.5)
                        # its framed box at the dial row's left, read alone: across the whole row the frame hid it
                        # (2026-11-27)
                        on = oa.ocr(oa.shot(o, r, "channel on"), box=CH_BOX, psm=6, scale=3).upper()
                        bench.ensure(r, {"freq": 14206000})
                        time.sleep(1.5)
                        off = oa.ocr(oa.shot(o, r, "channel off"), box=CH_BOX, psm=6, scale=3).upper()
                    finally:
                        bench.ensure(r, {"freq": 14200000, "mode": 2})
                        o.changing -= 1
                    # the channel file put back as it was: the GUI reads it again (its time changes)
                if "BENCHCH" not in on.replace(" ", "") or "BENCHCH" in off.replace(" ", ""):
                    raise Refused(f"{n}: on the channel the strip read {on.strip()[:80]!r}, 1 kHz off "
                                  f"{off.strip()[:80]!r}")
                out["channel"] = "CH BENCHCH on, gone off"
                s.confirm(out["channel"])
        return True, f"the locator and a channel's name shown on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- C LOG's WHAT IT WAS, F's spectrogram (c-log-what-it-was, f-system-spectrogram) ----

def t_c_f(o):
    """Page C on both: C LOG's rows say what each frequency was (HAM .., FT8, AM BC, WWV, CB .., NOAA ..: its known
    use); page F: WHAT IT DOES under the chosen item shows the spectrogram of A's spectrum: lit there, and moving (two
    pictures 3 s apart differ there). It is drawn dim: 1.5% of its pixels changed by more than 8 grey levels in 3 s
    and none by 40 (2026-11-27), so its own box is judged at 8, not the CPU bars beside it"""
    res = {}
    try:
        with o.step("both on page C: the rows' WHAT IT WAS") as s:
            oa.page_both(o, "C")
            time.sleep(1.5)
            for n, r in _both(o):
                p = oa.shot(o, r, "c log what")
                txt = (oa.ocr(p, psm=6, stretch=True) + oa.ocr(p, psm=11)).upper()
                words = sorted(set(re.findall(r"\b(HAM\s+\d+\s*M|FT8|FT4|AM\s+BC|WWV\w?|CB\s+\d+|NOAA|NAVTEX|SW\s+BC|"
                                              r"UNKNOWN|AIR\w*|MARINE)\b", txt)))
                res[f"{n} C"] = words
                if not words:
                    raise Refused(f"{n}: C LOG's rows say no known use ({' '.join(txt.split())[:120]!r})")
            s.confirm(str({k: v for k, v in res.items() if k.endswith(" C")}))
        with o.step("both on page F: the spectrogram under the chosen item is lit and moves") as s:
            from PIL import Image
            oa.page_both(o, "F")
            time.sleep(1.5)
            box = (320, 120, 795, 204)          # WHAT IT DOES under its two lines of text
            for n, r in _both(o):
                a = oa.shot(o, r, "f spectrogram a")
                time.sleep(3.0)
                b = oa.shot(o, r, "f spectrogram b")
                lit = sum(1 for v in Image.open(b).convert("L").crop(box).getdata() if v > 12) / \
                    float((box[2] - box[0]) * (box[3] - box[1]))
                moved = _diff(a, b, box, thr=8)
                res[f"{n} F"] = {"lit": round(lit, 3), "moved": round(moved, 4)}
                if lit < 0.02 or moved < 0.003:
                    raise Refused(f"{n}: F's spectrogram lit {lit:.1%} of its box, moved {moved:.2%} in 3 s")
            s.confirm(str({k: v for k, v in res.items() if k.endswith(" F")}))
        return True, f"C LOG's known uses and F's moving spectrogram on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


COVERS = {
    "ui-restart": (["perf-overlay", "gpu-off-file", "sentry-resume-after-restart", "cw-beacon-off-after-restart",
                    "sdr-daemon-persistent", "network-x6100-wifi-power-held", "system-x6200-base-keeper",
                    "incoming-log-import", "gui-restart-on-audio-loss"],
                   ["radio-core-freq-lock-per-band-mode", "sentry-b-state-kept"]),
    "ui-display-settings": ([f for f, _, _, _ in DISPLAY], []),
    "ui-classic-status": (["main-screen-status-bar-state", "main-screen-battery-indicator",
                           "main-screen-status-wifi-icon"], []),
    "ui-settings-kept": ([], [f for f, _, _ in KEPT] + ["tx-ranges-choice"]),
    "ui-sentry-now": (["scancfg-now-box", "sentry-now-sun"], []),
    "sentry-a-place": (["sentry-a-place-follows-dial", "sentry-a-scan-lets-go-of-lock"], ["sentry-vfo-manual"]),
    "ui-settings-info": (["settings-info-firmware", "settings-info-power-box"], []),
    "ui-qth-channel": (["settings-general-callsign-qth", "main-screen-channel-name"], []),
    "ui-c-f": (["c-log-what-it-was", "f-system-spectrogram"], []),
    "ui-system-readonly": (["system-base-fw-flash-check"], ["system-update-integrity", "system-update-sd-card-guard"]),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    return [
        Test("ui-restart", "both, one at a time", "each GUI restarted (planned): page, lock, SDR daemon, B, beacon "
             "kept or off; perf, gpu.off and an ADIF import read at start; the X6200's base keeper and the X6100's "
             "WiFi while stopped; again by PulseAudio stopped", t_restart, 300),
        Test("ui-display-settings", "both", "on the classic screen each display setting (band plan, filter shade, "
             "spectrum) changes its part of the screen and comes back", t_display_settings, 90),
        Test("ui-classic-status", "both", "the classic screen's status line (VFO-A, mode, AGC), the charge and a green "
             "WiFi icon", t_classic_status, 30),
        Test("ui-settings-kept", "both", "seven settings set through their validators, kept, put back; an onset "
             "outside 1-5 refused", t_settings_kept, 40),
        Test("ui-sentry-now", "both", "SCAN CFG's NOW box names A's radio; page D's rows say NOW (OPEN, CLOSED, ... or "
             "n SIG)", t_sentry_now, 40),
        Test("sentry-a-place", "both, one at a time", "receive only, BROWSE: a dial set from the remote moves A's place "
             "and stops its scan there; A locked on a signal by the MFK lets go at a dial set, the dial staying put; "
             "held by the VFO, F1 lets go of it and scans; C LOG put back", t_sentry_a_place, 600),
        Test("ui-settings-info", "both", "Settings > Info: the FIRMWARE card with the version (the X6200's PA bias), "
             "the POWER box", t_settings_info, 40),
        Test("ui-qth-channel", "both", "the QTH locator AA00aa shown at the top right; a memory channel's 'CH NAME' on "
             "the strip on its frequency, gone 1 kHz off", t_qth_channel, 60),
        Test("ui-c-f", "both", "page C's rows say what each frequency was; page F's spectrogram moves", t_c_f, 40),
        Test("ui-system-readonly", "both", "read only: base-flash --check takes the radio's own firmware and refuses "
             "the other's (named and renamed); bundle-info refuses another radio's bundle and one writing outside",
             t_system_readonly, 60),
    ]
