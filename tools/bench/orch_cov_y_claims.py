"""The fourth wave (2026-12-07): the features only checks outside the orc claimed. Counted against the orc's own tests,
20 features of features.json had none: their checks were the 1:1 suite's (cover_c, which the orc does not run, and
air_c/air_a groups the orc skips for tests of its own that judge less). Each test here confirms its features whole
(COVERS), written against features.json's how_to_confirm, the code in src/ and docs/MANUAL.md; suite_cover_c.py's
checks were read and their logic ported, never imported. The rest of the 20 went into tests the orc has: rigctl's v/V
into t_rigctl (orch.py), the remote's "tx 0|1" broadcast, TCI's one over at a time, another page's "tune 0", the
app's TX Call from the browser and CQ with the page closed by running the suite's remote-busy, ext-tune and ft8-cq
as air groups (orch.AIR_SKIP).

- apps4-look-open: Flights and Weather retune nothing and close by ESC; Weather's Notices switch
- apps4-hfair: HF Air Band's rows tuned in USB by the MFK's press, Area round its five (kept, the first by the IARU
  region), ESC leaves the radio where it is
- apps4-scanner: the Scanner's Lock out and Clear, its three speeds measured
- apps4-js8-knob: JS8's main knob on the TX offset (1, 5 and 10 Hz steps), the list aside while it turns, Hold
- apps4-psk-dial: PSK's Dial: the MFK on the VFO in 1 kHz steps, 50 kHz at most, held back to the standard dial
- apps4-jtty-open: JTTY on the band's dial (14.090 USB-D) with no memory of its own
- txp-ranges-paths: South Korea's TX ranges on 7.250 for every way to the air (PTT, CW, TUNE, TCI, the remote, the
  apps, the CW Trainer), nothing keyed
- txp-oob-said: 27.185 refused with 'No TX on 27.185 MHz' then 'Out of band: Settings > TX Cal'; tx_use says so
- txp-gcfix5-low-power x6100: 0.1 W and 1 W on 40/20/10/6 m on the gcfix5 base (NOT RUN on Xiegu's own base)

orch.py imports this module and sets H to itself; tests() gives the Test rows and COVERS what each covers. Every
test keeps what it changes and puts it back, transmits nothing outside its role, and ends with every app closed and
both radios on the Sentry's page A on the last frequency.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import re
import statistics
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets it)

F_HOME = 14200000
USB, USBD, CW = 2, 3, 4
APP_FREQS = "/mnt/app_freqs"


def _mod(name):
    m = __import__(name)
    if getattr(m, "H", 0) is None:
        m.H = H
    return m


def _a3():
    return _mod("orch_cov_x_apps3")


def _st(r, k, dflt=-1):
    try:
        return int(r.state.get(k, dflt))
    except (TypeError, ValueError):
        return dflt


def _fm(r):
    return _st(r, "freq", 0), _st(r, "mode")


def _states(r, t0, t1=None):
    """r's state lines since t0 (the remote's last 600), as (when, dict)"""
    out = []
    with r.lock:
        lines = [(at, x) for at, x in list(r.lines) if at >= t0 and (t1 is None or at <= t1)
                 and x.startswith("state ")]
    for at, x in lines:
        try:
            out.append((at, json.loads(x[6:])))
        except ValueError:
            pass
    return out


def _retuned(r, t0, f0):
    """(freq, mode) pairs r's state showed since t0 other than f0"""
    return sorted({(int(s["freq"]), int(s.get("mode", f0[1]))) for _, s in _states(r, t0) if "freq" in s}
                  - {f0})


def _visits(r, t0):
    """The dial's changes since t0: [(when, Hz)], each a new frequency"""
    out = []
    for at, s in _states(r, t0):
        if "freq" in s:
            f = int(s["freq"])
            if not out or out[-1][1] != f:
                out.append((at, f))
    return out


def _home(o, f=F_HOME, mode=USB):
    oa.page_both(o, "A")
    o.both({"freq": f, "mode": mode})


def _close_esc(o, name):
    """The app closed on both by the remote's close (ESC) alone: each radio's (dial, mode) as it left them"""
    return _a3()._close_raw(o)


def _labels(r):
    return [oa.flat(t) for t in oa.fkeys(r)[0]]


# ======== Flights and Weather: nothing retuned; Weather's Notices ========

def t_look_open(o):
    """Flights (open 203) then Weather (open 200) on both from 14.200 USB: 3 s open, the dial and mode never moved
    (every state line read), ESC closes each, the radio where it was. Weather's Notices (F5, Off by default) pressed:
    its label 'Notices: On', meteo_alerts 1, the configurator's pos_get (what the web Weather page reads) notices 1,
    the app's bottom line 'Notices on: the warnings asked every 30 minutes' (its picture); pressed again: all back
    off. Put back as found if it was on"""
    p_tx = _mod("orch_cov_p_tx")
    res = {}
    found = {}
    try:
        with o.step("both on page A, 14.200 USB") as s:
            _home(o)
            f0 = {n: _fm(r) for n, r in o.r.items()}
            found = {n: str(oa.cfg(r, "meteo_alerts")) for n, r in o.r.items()}
            s.confirm(f"{f0}; Notices as found {found}")
        for action, name in ((203, "Flights"), (200, "Weather")):
            with o.step(f"{name} open on both 3 s: nothing retuned; ESC: closed, the radio where it was") as s:
                t0 = time.time()
                oa.open_both(o, action, name, same=False)
                time.sleep(3.0)
                moved = {n: _retuned(r, t0, f0[n]) for n, r in o.r.items()}
                if any(moved.values()):
                    raise Refused(f"{name} retuned the radio: {moved}")
                if name == "Weather":
                    res["notices"] = _notices(o, p_tx, found)
                closed = _close_esc(o, name)
                if any(closed[n] != f0[n] for n in o.r) or any(oa.win(r) == name for r in o.r.values()):
                    raise Refused(f"{name} closed by ESC: {closed} (was {f0}), windows "
                                  f"{[oa.win(r) for r in o.r.values()]}")
                res[name] = {"retuned": "never", "closed": closed[H.A]}
                s.confirm(str(res[name]))
        return True, (f"Flights and Weather on both: nothing retuned in 3 s, ESC closed each with the radio where it "
                      f"was; Weather's Notices: {res['notices']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            if n in found:
                try:
                    if str(oa.cfg(r, "meteo_alerts")) != found[n]:
                        bench.cfg_set(r, "meteo_alerts", found[n])
                except Refused:
                    pass
        oa.home_both(o)


def _notices(o, p_tx, found):
    """Weather's Notices pressed on both (open): on, said in four places; pressed again: off"""
    names = ("Weather",)
    out = {}

    def one(n, r, want):
        k = oa.press_label(r, r"^Notices", names)
        oa.poll(r, f"Notices {'On' if want else 'Off'} on its button",
                lambda: _labels(r)[int(k[1]) - 1] == f"Notices: {'On' if want else 'Off'}", 4)
        db = oa.wait_cfg(r, f"meteo_alerts {int(want)}", lambda v: str(v) == str(int(want)), "meteo_alerts")
        pos = p_tx._sock(r, {"cmd": "pos_get"})
        if bool(pos.get("notices")) != want:
            raise Refused(f"{n}: pos_get (the web Weather page's) says notices {pos.get('notices')!r}")
        return {"button": f"Notices: {'On' if want else 'Off'}", "meteo_alerts": db, "web": pos.get("notices")}

    for n in o.r:
        if found.get(n) != "0":
            raise Refused(f"{n}: Weather's Notices already on (meteo_alerts {found.get(n)}): the owner's, not toggled")
    out["on"] = oa.each(o, lambda n, r: one(n, r, True))
    time.sleep(1.0)
    # the bottom line is long and scrolls round (its credits, the warnings' source, then the notices): pictures 1.5 s
    # apart until one shows 'Notices on: the warnings asked every 30 minutes', its words (OCR read 30 as 348, 12-07)
    seen, last = {}, {}
    for i in range(6):
        for n, r in o.r.items():
            if n in seen:
                continue
            t = " ".join(oa.shot_text(o, r, f"weather notices on {i}")[1].lower().split())
            last[n] = t[-200:]
            if "asked every" in t or "warnings asked" in t:
                seen[n] = i
        if len(seen) == len(o.r):
            break
        time.sleep(1.5)
    if len(seen) != len(o.r):
        raise Refused(f"Weather's bottom line never said the notices are on in 6 pictures: {last}")
    out["line"] = f"'Notices on: the warnings asked every 30 minutes' read on both (picture {seen})"
    out["off"] = oa.each(o, lambda n, r: one(n, r, False))
    return out


# ======== HF Air Band: rows tuned in USB, Area, ESC ========

AERO_EUR, AERO_AMER, AERO_ASIA = 1, 2, 3       # aero.h's areas: ALL 0, EUR 1, AMER 2, ASIA 3, LDOC 4 (stored +1)
AERO_NEXT = {1: 2, 2: 3, 3: 4, 4: 0, 0: 1}    # dialog_aero.c area_cb: EUR, AMER, ASIA, LDOC, ALL, EUR
AERO_WORD = {0: "All", 1: "Europe", 2: "Americas", 3: "Asia", 4: "LDOC"}


def _aero_tune(r, names):
    """The MFK's press on the row it is on: the message '<code> <kHz> kHz USB', the dial there in USB"""
    t0 = time.time()
    oa.press(r, "MFK", names, rest=0.8)
    said = oa.wait_msg(r, t0, r"\d+ kHz USB", 5)
    k = int(re.search(r"(\d+) kHz USB", said).group(1))
    r.wait(f"{k} kHz in USB", lambda: abs(_st(r, "freq", 0) - k * 1000) < 1000 and _st(r, "mode") == USB, 4)
    return k, said


def _db(r, name):
    """A setting as params.db keeps it ("" none: the default); the GUI writes it a few seconds after a change"""
    return oa.ssh(r, f"sqlite3 -readonly /mnt/params.db \"select val from params where name='{name}'\"").strip()


def _db_wait(r, name, want, secs=10.0):
    end = time.time() + secs
    while True:
        v = _db(r, name)
        if v == str(want) or time.time() > end:
            return v
        time.sleep(1.0)


def t_hfair(o):
    """HF Air Band (open 204) on both: the first area the stored one, else the region's (Region 2: Americas); the
    MFK's press tunes the row in USB ('<code> <kHz> kHz USB'), a turn and a press the next row; Area pressed: the next
    area (Americas > Asia and Pacific > Worldwide LDOC > All areas > Europe/Africa/Middle East), named in the head
    (its picture), kept in params.db as aero_area (its number + 1), a row tuned in it; three more presses, each tuning
    a row; the fifth back on the first area, named and kept (an area unset before is left set to the region's own:
    the same list); ESC closes, the radio on the row it was tuned to. Tuning is never while transmitting: there is no
    TX in the app (PTT refused there, the hfair test's)"""
    names = ("HF Air Band",)
    res = {}
    try:
        region = int((_a3()._lists(o.r[H.A]).get("region")) or 2)
        stored = {n: _db(r, "aero_area") for n, r in o.r.items()}
        first = {n: (int(v) - 1 if v.isdigit() and 1 <= int(v) <= 5 else
                     {2: AERO_AMER, 3: AERO_ASIA}.get(region, AERO_EUR)) for n, v in stored.items()}
        with o.step(f"both on 14.200 USB, HF Air Band open (aero_area {stored}, region {region})") as s:
            _home(o)
            oa.open_both(o, 204, "HF Air Band", same=False)
            time.sleep(1.5)
            s.confirm(f"open on both; first areas {first}")
        with o.step("the MFK's press: the row in USB; a turn and a press: the next row") as s:
            def rows(n, r):
                k1, said = _aero_tune(r, names)
                oa.turn(r, "mfk", 1, names, rest=0.6)
                k2, _ = _aero_tune(r, names)
                if k2 == k1:
                    oa.turn(r, "mfk", -2, names, rest=0.6)
                    k2, _ = _aero_tune(r, names)
                if k2 == k1:
                    raise Refused(f"{n}: a turn and a press tuned {k2} kHz again")
                return [k1, k2, said]
            res["rows"] = oa.each(o, rows)
            H.alike(o, ("freq", "mode"))
            s.confirm(str(res["rows"]))
        with o.step("Area round its five on both: the next named and kept, a row tuned in each, the fifth the "
                    "first again") as s:
            with bench.apart({"freq": bench.STEPPED}, "hfair: each radio's rows tuned area by area"):
                def area(n, r):
                    seen, a = [], first[n]
                    for i in range(5):
                        oa.press_label(r, r"^Area$", names, rest=1.0)
                        a = AERO_NEXT[a]
                        k, _ = _aero_tune(r, names)
                        step = {"area": a, "kHz": k}
                        if i in (0, 4):
                            head = " ".join(oa.shot_text(o, r, f"hfair head {i}")[1].split())
                            db = _db_wait(r, "aero_area", a + 1)
                            if AERO_WORD[a].lower() not in head.lower() or db != str(a + 1):
                                raise Refused(f"{n}: Area to {AERO_WORD[a]!r}: the head {head[:160]!r}, aero_area "
                                              f"{db!r} ({a + 1} wanted)")
                            step["kept"] = db
                        seen.append(step)
                    if a != first[n]:
                        raise Refused(f"{n}: five Area presses ended on area {a}, not {first[n]}")
                    return seen
                res["areas"] = oa.each(o, area, wait=120)
                o.both({"freq": _st(o.r[H.A], "freq", 0)})
            s.confirm(str(res["areas"][H.A]))
        with o.step("ESC: HF Air Band closed, each radio on the row it was tuned to") as s:
            tuned = {n: _fm(r) for n, r in o.r.items()}
            closed = _close_esc(o, "HF Air Band")
            if closed != tuned:
                raise Refused(f"ESC left {closed}, tuned {tuned}")
            res["closed"] = closed[H.A]
            s.confirm(str(closed))
        return True, (f"HF Air Band on both: rows tuned in USB {res['rows'][H.A][:2]} kHz; Area round its five "
                      f"{[x['area'] for x in res['areas'][H.A]]}, named and kept; ESC left the radio on "
                      f"{res['closed']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== the Scanner: Lock out, Clear, Speed ========

SCAN = ("Scanner",)
CB_LO, CB_HI = 26965000, 27405000
# the button's round. A step's time differs by radio (X6200 0.18/0.29/0.55 s, X6100 0.37/0.49/0.79 s, 12-07): judged
# by rank, Fast < Normal < Slow, on each radio's own measures
SPEEDS = ("Normal", "Slow", "Fast")
SPEED_WINDOW_S = 7.0                                          # 3 s gave too few steps over the WiFi's bursts


def _step_time(v):
    d = [b[0] - a[0] for a, b in zip(v, v[1:])]
    d = [x for x in d if x < 1.5]
    return round(statistics.median(d), 3) if len(d) >= 4 else None


def _run_label(r):
    return _labels(r)[2]


def _scanning(r):
    """The Scanner running: Start or Resume pressed where it shows (page 1's F3), nothing when it reads Pause"""
    for _ in range(3):
        labs = _labels(r)
        if "Pause" in labs:
            return
        if "Start" in labs or "Resume" in labs:
            oa.press_label(r, r"^(Start|Resume)$", SCAN, rest=0.8)
            oa.poll(r, "scanning (Pause on its button)", lambda: "Pause" in _labels(r), 4)
            return
        oa.press(r, "F1", SCAN, rest=0.6)
    raise Refused(f"{r.name}: no Start, Resume or Pause on the Scanner's pages ({_labels(r)})")


def _scanner_lock_speed(o, n, r):
    out = {}
    for _ in range(6):                  # Source to CB (40 channels)
        t0 = time.time()
        oa.press_label(r, r"^Source$", SCAN)
        said = oa.wait_msg(r, t0, r"^Source: ", 4)
        if said.startswith("Source: CB"):
            break
    else:
        raise Refused(f"{n}: Source never came to CB")
    speed0 = next((x for x in _labels(r) if x.startswith("Speed")), None) or "Speed Normal"
    oa.press(r, "MFK", SCAN, rest=1.0)                       # Start
    r.wait("scanning", lambda: _run_label(r) == "Pause", 4)
    t0 = time.time()
    time.sleep(SPEED_WINDOW_S)
    v = _visits(r, t0)
    if not v or not all(CB_LO <= f <= CB_HI for _, f in v):
        raise Refused(f"{n}: scanning off the CB channels: {[f for _, f in v][:6]}")
    dt0 = _step_time(v)
    out["start"] = f"{len(v)} channels in {SPEED_WINDOW_S:g} s, a step {dt0} s"
    # Lock out the one it pauses on, Resume: never there for two rounds
    oa.press(r, "MFK", SCAN, rest=1.0)                       # Pause
    r.wait("paused", lambda: _run_label(r) == "Resume", 4)
    fl = oa.settled(r, quiet=0.5, limit=3)
    oa.press_label(r, r"^Lock out$", SCAN, rest=0.8)
    _scanning(r)
    t1 = time.time()
    time.sleep(min(2 * 40 * (dt0 or 0.3) + 2.0, 26.0))
    seen = [f for _, f in _visits(r, t1)]
    if fl in seen or len(set(seen)) < 30:
        raise Refused(f"{n}: Lock out {fl}: {len(seen)} steps over {len(set(seen))} channels, on it "
                      f"{seen.count(fl)} times")
    out["lock"] = f"{fl / 1e6:.3f} locked out: {len(seen)} steps over {len(set(seen))} channels, never on it"
    # Speed round (page 2): each measured, the third back as found
    meds = []
    for _ in range(3):
        k = oa.press_label(r, r"^Speed", SCAN, rest=0.5)
        t = time.time()
        time.sleep(SPEED_WINDOW_S)
        meds.append((_labels(r)[int(k[1]) - 1], _step_time(_visits(r, t))))
    labs = [speed0] + [lbl for lbl, _ in meds]
    names = [x.replace("Speed ", "") for x in labs]
    if any(x not in SPEEDS for x in names) or \
            not all(SPEEDS[(SPEEDS.index(a) + 1) % 3] == b for a, b in zip(names, names[1:])):
        raise Refused(f"{n}: Speed's labels went {names}, not round Normal > Slow > Fast > Normal")
    tm = {}
    for nm, x in zip(names, [dt0] + [x for _, x in meds]):
        if x is None:
            raise Refused(f"{n}: Speed {nm}: too few steps to time ({dt0}, {meds})")
        tm.setdefault(nm, []).append(x)
    if not (max(tm["Fast"]) < min(tm["Normal"]) and max(tm["Normal"]) < min(tm["Slow"])
            and min(tm["Slow"]) >= 1.5 * max(tm["Fast"])):
        raise Refused(f"{n}: Speed's steps timed {tm} s, not Fast < Normal < Slow")
    if meds[-1][0] != speed0:
        raise Refused(f"{n}: Speed ended {meds[-1][0]!r}, found {speed0!r}")
    out["speed"] = " -> ".join(f"{lbl} {x} s" for lbl, x in [(speed0, dt0)] + meds)
    # Clear: the lockout forgotten, the locked one scanned again
    oa.press_label(r, r"^Clear$", SCAN, rest=0.8)
    t2 = time.time()
    _scanning(r)
    time.sleep(min(40 * (dt0 or 0.3) + 3.0, 16.0))
    back = fl in [f for _, f in _visits(r, t2)]
    if not back:
        raise Refused(f"{n}: Clear: {fl} not scanned again")
    out["clear"] = f"Clear: {fl / 1e6:.3f} scanned again"
    r.send("close")
    r.wait("the Scanner closed", lambda: oa.win(r) != "Scanner", 6)
    return out


def t_scanner(o):
    """The Scanner (open 127) on both, receive only, each at its own pace (declared apart): Source to CB, Start (the
    MFK's press), a step's time read from the state at Normal; paused on a channel, Lock out, resumed: two rounds of
    the 40 never on it; page 2's Speed round Slow, Fast, Normal, each measured over 7 s (250/500/120 ms a channel, the
    radios' 0.29/0.55/0.18 s with the meter's settle) and named on its button, ending as found; Clear: the locked out
    channel scanned again; closed. Both back on 14.200 USB, page A"""
    res = {}
    try:
        with o.step("both on page A, 14.200 USB; the Scanner open on both") as s:
            _home(o)
            oa.open_both(o, 127, "Scanner", same=False)
            s.confirm("open")
        with o.step("each: Source CB, Start, Lock out over two rounds, Speed's three measured, Clear") as s:
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             "scanner: each radio scans the CB channels at its own pace"):
                res["scan"] = oa.each(o, lambda n, r: _scanner_lock_speed(o, n, r), wait=150)
            s.confirm(str(res["scan"][H.A]))
        return True, f"the Scanner on both: {res['scan'][H.A]}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== JS8: the main knob on the TX offset ========

def _js8(r):
    last = next((x for at, x in reversed(list(r.lines)) if x.startswith("js8 {")), None)
    try:
        return json.loads(last[4:]) if last else {}
    except ValueError:
        return {}


HOLD_BACK = 15      # js8_window.c settings[]: Hold row 4, Close row 19 (the list opens on Close)


def _aside(r):
    return str(oa.cfg(r, "js8_aside"))


def t_js8_knob(o):
    """JS8 (js8 open) on both, AUTO, heartbeat and auto CQ off (else not opened: they could send): the main knob one
    click moves the TX offset 1 Hz, four at once 5 Hz each (20), six at once 10 Hz each (60), the dial never moving;
    the list steps aside as it turns (cfg? js8_aside 1) and is back within 2.5-4 s of the last turn; Hold
    (Settings..., row 4) flips, said, and back. The offset put back ('js8 txfreq'), JS8 closed, the dial as before"""
    names = ("JS8",)
    res = {}
    t0s = {}
    try:
        _a3()._no_js8_tx(o)
        with _a3()._kept_both(o, APP_FREQS):
            with o.step("both on page A, 14.200 USB; JS8 open") as s:
                _home(o)
                for r in o.r.values():
                    r.take_control()
                    r.send("js8 open")
                for n, r in o.r.items():
                    r.wait("JS8 open", lambda r=r: r.state.get("app") == "JS8" and _js8(r).get("open") == 1, 15)
                    oa.settled(r, quiet=1.0)
                H.alike(o, ("freq", "mode"))
                for n, r in o.r.items():
                    oa.poll(r, "JS8's TX offset", lambda r=r: _js8(r).get("txf") is not None, 5)
                    t0s[n] = int(_js8(r)["txf"])
                    if not 600 <= t0s[n] <= 2400:
                        raise Refused(f"{n}: JS8's TX offset {t0s[n]} Hz: too near an edge for the steps")
                s.confirm(f"TX offsets {t0s}")
            with o.step("the main knob: 1 click +1 Hz, 4 at once +20, 6 at once +60; the dial still; the list "
                        "aside, back 2.5 s after") as s:
                def knob(n, r):
                    f = _st(r, "freq", 0)
                    got = []
                    for clicks, step in ((1, 1), (4, 5), (6, 10)):
                        was = int(_js8(r).get("txf"))
                        oa.turn(r, "main", clicks, names, rest=0.2)
                        oa.poll(r, "the TX offset moved", lambda: int(_js8(r).get("txf", was)) != was, 4)
                        now = int(_js8(r)["txf"])
                        aside = _aside(r)
                        got.append((clicks, now - was, aside))
                        if now - was != clicks * step or aside != "1":
                            raise Refused(f"{n}: {clicks} click(s): the offset {was} -> {now} ({clicks * step:+d} "
                                          f"wanted), the list aside {aside!r}")
                    t_last = time.time()
                    oa.poll(r, "the list back", lambda: _aside(r) == "0", 6, every=0.2)
                    back = round(time.time() - t_last, 2)
                    if back < 1.8:
                        raise Refused(f"{n}: the list back {back} s after the last turn, before its 2.5 s")
                    if _st(r, "freq", 0) != f:
                        raise Refused(f"{n}: the dial moved with the TX offset: {f} -> {_st(r, 'freq', 0)}")
                    return {"steps": got, "back_s": back}
                res["knob"] = oa.each(o, knob)
                s.confirm(str(res["knob"][H.A]))
            with o.step("Hold (Settings..., its row 4): flipped and said, the list again on it, flipped back") \
                    as s:
                res["hold"] = {}
                for n, r in o.r.items():            # one at a time: each reads its own screen for the list
                    h0 = int(_js8(r).get("hold", 0))
                    t1 = time.time()
                    oa._js8_settings_row(o, r, HOLD_BACK, "Hold")     # opened, the knob to Hold, pressed
                    said1 = oa.wait_msg(r, t1, r"^Replies (stay on your|move to their) offset", 4)
                    oa.poll(r, "JS8's Hold flipped", lambda: int(_js8(r).get("hold", h0)) != h0, 4)
                    t2 = time.time()
                    oa.press(r, "MFK", names, rest=1.0)             # the list again on Hold: pressed again
                    said2 = oa.wait_msg(r, t2, r"^Replies (stay on your|move to their) offset", 4)
                    oa.poll(r, "JS8's Hold back", lambda: int(_js8(r).get("hold", -1)) == h0, 4)
                    if said1 == said2 or ("stay" in said1) != (h0 == 0):
                        raise Refused(f"{n}: Hold {h0}: said {said1!r} then {said2!r}")
                    oa.press(r, oa._to_label(r, r"^Settings", names), names, rest=0.8)    # the list closed
                    res["hold"][n] = [h0, said1, said2]
                s.confirm(str(res["hold"]))
        return True, (f"JS8's main knob on both: {res['knob'][H.A]['steps']} (clicks, Hz moved, list aside), the list "
                      f"back {res['knob'][H.A]['back_s']} s after; the dial still; Hold {res['hold'][H.A]}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            if n in t0s and _js8(r).get("open") == 1 and _js8(r).get("txf") != t0s[n]:
                r.send(f"js8 txfreq {t0s[n]}")
                time.sleep(0.5)
            r.send("js8 close")
        for r in o.r.values():
            try:
                r.wait("JS8 closed", lambda r=r: r.state.get("app") != "JS8", 20)
            except Refused:
                pass
        oa.home_both(o)


# ======== PSK: Dial ========

PSKN = ("PSK31", "PSK63")


def t_psk_dial(o):
    """PSK (open 121) on both on 14.070 USB-D (its memory, app_freqs kept): Dial pressed (page 2, 'Knob: dial, 1 kHz
    steps'), the MFK 3 clicks: the VFO 3 kHz off and the button 'Dial +3 kHz' or -3; 60 more: 50 kHz off at most;
    Dial held: 14.070 again, 'Dial standard'; closed: 14.200 USB"""
    a3 = _a3()
    res = {}
    try:
        with a3._kept_both(o, APP_FREQS):
            a3._app_mem(o, ["PSK 14070000 3"])
            with o.step("both on page A, 14.200 USB; PSK open on 14.070 USB-D") as s:
                _home(o)
                a3._open_app(o, 121, PSKN)
                got = {n: (oa.settled(r, quiet=1.0), _st(r, "mode")) for n, r in o.r.items()}
                if any(v != (14070000, USBD) for v in got.values()):
                    raise Refused(f"PSK opened on {got}")
                s.confirm(str(got))
            with o.step("Dial, the MFK 3 clicks: 3 kHz off; 60 more: 50 kHz at most; Dial held: 14.070") as s:
                def dial(n, r):
                    names = (oa.win(r),)
                    t0 = time.time()
                    k = oa.press_label(r, r"^Dial", names, rest=0.6)
                    oa.wait_msg(r, t0, r"dial, 1 kHz steps", 4)
                    oa.turn(r, "mfk", 3, names, rest=0.3)
                    f3 = a3._moved(r, 14070000)
                    lbl3 = _labels(r)[int(k[1]) - 1]
                    d = 1 if f3 > 14070000 else -1
                    if abs(f3 - 14070000) != 3000 or lbl3 != f"Dial {3 * d:+d} kHz":
                        raise Refused(f"{n}: Dial and 3 MFK clicks: {f3} ({lbl3!r})")
                    oa.turn(r, "mfk", 60 * (1 if d > 0 else -1), names, rest=0.3)
                    f50 = a3._moved(r, f3)
                    if abs(f50 - 14070000) != 50000:
                        raise Refused(f"{n}: 63 clicks of Dial: {f50}, not 50 kHz off")
                    oa.press(r, k, names, hold=True, rest=0.6)
                    fb = a3._moved(r, f50)
                    lblb = _labels(r)[int(k[1]) - 1]
                    if fb != 14070000 or lblb != "Dial standard":
                        raise Refused(f"{n}: Dial held: {fb} ({lblb!r})")
                    return {"3": (f3, lbl3), "50": f50, "held": (fb, lblb)}
                res["dial"] = a3._each(o, dial)
                s.confirm(str(res["dial"][H.A]))
            with o.step("closed: 14.200 USB again") as s:
                res["closed"] = a3._close_raw(o)
                if any(v != (F_HOME, USB) for v in res["closed"].values()):
                    raise Refused(f"PSK closed: {res['closed']}")
                s.confirm(str(res["closed"]))
        return True, f"PSK's Dial on both: {res['dial'][H.A]}; closed on 14.200 USB", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== JTTY: the band's dial ========

def t_jtty_open(o):
    """JTTY (APP > Modes > JTTY, open 123) on both from 14.200 USB with no memory of its own (its app_freqs line taken
    out, the file kept): the band's JTTY dial, 14.090 USB-D, one of the radio's own JTTY list
    (/api/digital_modes/lists "8"); closed: 14.200 USB again"""
    a3 = _a3()
    res = {}
    try:
        lst = {n: [hz for hz, _ in a3._lists(r).get("lists", {}).get("8", [])] for n, r in o.r.items()}
        if 14090000 not in lst[H.A] or lst[H.A] != lst[H.B]:
            raise Refused(f"the JTTY lists: {lst}")
        with a3._kept_both(o, APP_FREQS):
            for r in o.r.values():
                oa.ssh(r, f"[ -f {APP_FREQS} ] && sed -i '/^JTTY /d' {APP_FREQS}; true")
            with o.step("both on page A, 14.200 USB; JTTY open: 14.090 USB-D") as s:
                _home(o)
                a3._open_app(o, 123, ("JTTY",))
                got = {n: (oa.settled(r, quiet=1.0), _st(r, "mode")) for n, r in o.r.items()}
                if any(v != (14090000, USBD) for v in got.values()):
                    raise Refused(f"JTTY opened on {got}")
                res["open"] = got[H.A]
                s.confirm(str(got))
            with o.step("closed: 14.200 USB again") as s:
                res["closed"] = a3._close_raw(o)
                if any(v != (F_HOME, USB) for v in res["closed"].values()):
                    raise Refused(f"JTTY closed: {res['closed']}")
                s.confirm(str(res["closed"]))
        return True, f"JTTY on both from 14.200 USB, no memory: {res['open']}; closed on 14.200 USB", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ======== TX ranges on every path; 27.185's words ========

F_KR_OUT = 7250000          # US 40 m, outside South Korea's 7.000-7.200


def t_ranges_paths(o):
    """Settings > TX Cal > TX ranges South Korea on both (cfg tx_ranges 1, put back as found), both on 7.250 MHz (an
    amateur frequency outside Korea's ranges): on each radio in turn every way to the air the GUI has without the
    owner's hands refused as outside the TX ranges, nothing keyed: the remote's PTT in USB and CW and TUNE ('no TX on
    7.250 MHz: outside the TX ranges'), TCI CW, the remote's cwsend, MSG > CW, the CW Keyboard, MSG > Voice, FT8's
    CQ (each 'No TX on 7.250' or 'TX ranges'); then the CW Trainer's Start ('No TX on 7.250', 'TX ranges', its 0 W
    train mode). The tuners' and the SWR scan's are the owner's (txp-refuse-oob-owner)"""
    import orch_tx_rules as tr
    p_tx = _mod("orch_cov_p_tx")
    import subprocess
    import os
    res = {}
    was = {}
    try:
        for n in o.r:
            tr._outside_on(o, n)
            subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes",
                            os.path.join(os.path.dirname(os.path.abspath(__file__)), "tci_cw_tx.py"),
                            f"root@{o.r[n].host}:/tmp/tci_cw_tx.py"], check=True)
        with contextlib.ExitStack() as keep:
            for r in o.r.values():
                keep.enter_context(oa.file_kept(r, APP_FREQS))
            with o.step("TX ranges South Korea on both") as s:
                oa.page_both(o, "A")
                tr._off_air(o)
                for n, r in o.r.items():
                    was[n] = str(oa.cfg(r, "tx_ranges"))
                    old, now = bench.cfg_set(r, "tx_ranges", 1)
                    if str(now) != "1":
                        raise Refused(f"{n}: tx_ranges reads {now!r} after asking 1")
                s.confirm(f"tx_ranges as found {was}, now 1")
            for n, r in o.r.items():
                with o.step(f"{n} on 7.250 with the other: every way to the air refused as outside the TX ranges") as s:
                    t_step = time.time()
                    oa.page_both(o, "A")
                    tr._both_on(o, F_KR_OUT)
                    with bench.apart({"mode": bench.STEPPED}, f"txp-ranges-paths: {n}'s mode stepped for its refusals"):
                        got = p_tx._refusals(o, n, F_KR_OUT, tr.OFF_RANGE)
                    res[n] = got
                    if r.tx or _mod("orch_cable").tx_spans(r, t_step):
                        raise Refused(f"{n} KEYED on 7.250")
                    bad = p_tx._refusals_ok(got, tr.OFF_RANGE)
                    if bad:
                        raise Refused(f"{n}: not refused (nothing said): {'; '.join(bad)}")
                    s.confirm(str(got))
                oa.home_both(o)
        with o.step("the CW Trainer's Start on 7.250 on each: refused, nothing keyed") as s:
            res["trainer"] = _trainer_kr(o)
            s.confirm(str(res["trainer"]))
        return True, (f"South Korea's ranges on 7.250, every way refused on both, nothing keyed "
                      f"({', '.join(res[H.A])}); e.g. {res[H.A]['ptt']!r}; the CW Trainer {res['trainer'][H.A]}"), res
    except (Refused, subprocess.CalledProcessError) as e:
        if str(e).startswith("needs the owner's word"):
            raise
        return False, str(e), res
    finally:
        for n, v in was.items():
            try:
                bench.cfg_set(o.r[n], "tx_ranges", v)
            except Refused:
                pass
        for r in o.r.values():
            r.stop()
            r.send("ft8 close")
        try:
            tr._both_on(o, F_HOME)
        except Refused:
            pass
        oa.home_both(o)


def _trainer_kr(o):
    """The CW Trainer (KEY Train, 0 W) on each radio in turn on 7.250 CW with South Korea's ranges: Start refused"""
    oc = _mod("orch_cable")
    out = {}
    for n in (H.A, H.B):
        with oa.cfg_kept(o.r[n], {"tx_ranges": 1}):
            with oa.trainer_on(o, n, f"txp-ranges-paths {n} 7.250 KR", {"cwt_level": 2, "cwt_group": 2},
                               f=F_KR_OUT) as (r, watch):
                t0 = time.time()
                oa._cwt_start(r)
                said = oa.wait_msg(r, t0, r"No TX on 7\.250", 6)
                why = oa.wait_msg(r, t0, r"TX ranges", 4)
                time.sleep(2.0)
                if oc.tx_spans(r, t0) or r.state.get("tx"):
                    raise Refused(f"{n}: the trainer refused, yet it keyed")
                out[n] = (said, why)
    return out


F_CB19 = 27185000


def t_oob_said(o):
    """27.185 MHz (CB 19, outside the amateur bands; TX outside ham bands off on both, checked), both there alike, the
    Sentry's hold on: on each radio in turn the remote's PTT refused ('no TX on 27.185 MHz: outside the amateur
    bands'), then the remote's cwsend from the classic screen: the screen says 'No TX on 27.185 MHz', then 'Out of
    band: Settings > TX Cal', nothing keyed; the configurator's tx_use (what every TX path asks) says no TX on 27.185
    and TX on 14.200"""
    import orch_tx_rules as tr
    p_tx = _mod("orch_cov_p_tx")
    oc = _mod("orch_cable")
    res = {}
    try:
        for n in o.r:
            tr._outside_on(o, n)
        for n, r in o.r.items():
            with o.step(f"{n} on 27.185 with the other: PTT refused; cwsend: 'No TX on 27.185 MHz', 'Out of band: "
                        f"Settings > TX Cal'; tx_use") as s:
                t_step = time.time()
                oa.page_both(o, "A")
                tr._both_on(o, F_CB19)
                tr._off_air(o)
                out = {"ptt": tr.press(o, r, "ptt", F_CB19, tr.OFF_BAND)}
                o.both({"mode": CW})                # both in CW, alike (12-07: one alone tripped the sync guard)
                oc.classic(r)
                time.sleep(6.0)                     # the GUI says a refusal once in 5 s (radio.c tx_refused_at)
                t0 = time.time()
                p_tx._no_key(o, r, "cwsend", lambda: r.send("cwsend TEST"), 5)
                out["said"] = oa.wait_msg(r, t0, r"No TX on 27\.185 MHz", 2)
                out["why"] = oa.wait_msg(r, t0, r"^Out of band: Settings > TX Cal$", 6)
                out["tx_use"] = {"27.185": p_tx._use(r, F_CB19), "14.200": p_tx._use(r, F_HOME)}
                if out["tx_use"] != {"27.185": 1, "14.200": 2}:
                    raise Refused(f"{n}: tx_use {out['tx_use']} (1 no TX, 2 TX wanted: 27.185 1, 14.200 2)")
                if r.tx or oc.tx_spans(r, t_step):
                    raise Refused(f"{n} KEYED on 27.185")
                res[n] = out
                s.confirm(str(out))
            oa.home_both(o)
        return True, (f"27.185 on both: {res[H.A]['ptt']!r}; the screen {res[H.A]['said']!r} then "
                      f"{res[H.A]['why']!r}; tx_use {res[H.A]['tx_use']}; nothing keyed"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            r.stop()
        try:
            tr._both_on(o, F_HOME)
        except Refused:
            pass
        oa.home_both(o)


# ======== gcfix5's low power ========

def t_gcfix5_low_power(o):
    """The X6100 on GoldCorpHF's base gcfix5 (NOT RUN on any other: the bench's X6100 runs Xiegu's V1.1.9 since
    2026-11-21): FM 0.1 W then 1 W on 40, 20, 10 and 6 m into the cable, the X6200 listening: its meter 0.2 W at most
    and 0.8-1.2 W, the X6200's level 8-12 dB apart (the 1:1 suite's power-steps, run whole through the orc)"""
    import suite_air_a as aa
    p_tx = _mod("orch_cov_p_tx")
    base = p_tx._x6100_base(o)
    if aa.gcfix_of(base) < 5:
        raise Refused(f"needs the owner's word: the X6100 on GoldCorpHF's base gcfix5 (its low power): it runs "
                      f"{base or 'a base not read'}")
    return H.suite_group(o, "suite_air_a", "t_power_steps", "power-steps")


COVERS = {
    "apps4-look-open": (["flights-open-no-retune", "weather-open-no-retune", "weather-notices-toggle"], []),
    "apps4-hfair": (["hfair-open", "hfair-area", "hfair-tune-usb"], []),
    "apps4-scanner": (["scanner-lock-out-clear", "scanner-speed"], []),
    "apps4-js8-knob": (["js8-knob-offset"], []),
    "apps4-psk-dial": (["psk-dial-button"], []),
    "apps4-jtty-open": (["jtty-open"], []),
    "txp-ranges-paths": (["tx-ranges-all-paths"], []),
    "txp-oob-said": (["tx-refuse-out-of-amateur-hf"], []),
    "txp-gcfix5-low-power": (["tx-x6100-gcfix5-low-power"], []),
}

ROWS = [
    ("apps4-look-open", t_look_open, 60, "both RX", "Flights and Weather retune nothing, ESC closes each; Weather's "
     "Notices on (button, setting, web, bottom line) and off"),
    ("apps4-hfair", t_hfair, 120, "both RX", "HF Air Band: rows tuned in USB by the MFK, Area round its five from the "
     "region's (kept, named), ESC leaves the radio on the row"),
    ("apps4-scanner", t_scanner, 150, "both RX", "the Scanner on CB: Lock out over two rounds, Speed Normal/Slow/Fast "
     "measured, Clear brings the channel back"),
    ("apps4-js8-knob", t_js8_knob, 90, "both RX", "JS8's main knob: TX offset 1, 5, 10 Hz steps, the dial still, the "
     "list aside and back after 2.5 s; Hold flips"),
    ("apps4-psk-dial", t_psk_dial, 90, "both RX", "PSK's Dial: the MFK on the VFO in 1 kHz steps, 50 kHz at most, "
     "held back to 14.070"),
    ("apps4-jtty-open", t_jtty_open, 60, "both RX", "JTTY with no memory: 14.090 USB-D, closed back on 14.200 USB"),
    ("txp-ranges-paths", t_ranges_paths, 420, "both RX (every way refused on 7.250 under South Korea's ranges, "
     "nothing keyed; the trainer at 0 W)", "South Korea's TX ranges on 7.250: PTT, CW, TUNE, TCI CW, cwsend, MSG > CW, "
     "the CW Keyboard, MSG > Voice, FT8, the CW Trainer refused"),
    ("txp-oob-said", t_oob_said, 90, "both RX (refused on 27.185, nothing keyed)", "27.185: PTT refused, 'No TX on "
     "27.185 MHz' then 'Out of band: Settings > TX Cal', tx_use"),
]


def tests(Test, A, B):
    """orch's Test rows of this module"""
    out = [Test(name, role, what, fn, est) for name, fn, est, role, what in ROWS]
    out.append(Test(f"txp-gcfix5-low-power {A}", f"{A.upper()} TX, {B.upper()} RX", "gcfix5's low power: FM 0.1 W and "
                    "1 W on 40/20/10/6 m, 8-12 dB apart at the X6200 (needs that base)", t_gcfix5_low_power, 300))
    return out
