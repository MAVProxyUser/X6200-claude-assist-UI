#!/usr/bin/env python3
"""The orc's gates on its own tests, no radio: which tests work an RTL-SDR stick (orch.needs_stick, NOT RUN while a
radio lists none). Loaded as a run loads it: `python3 orch.py` makes the orc __main__ and each test module's
`import orch` a second copy of it. The orc's own machinery in either copy is left out of the look (12-07: orch.run's
comment "a stick missing" made 47 transmit tests NOT RUN with the sticks pulled).
SPDX-License-Identifier: LGPL-2.1-or-later"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
sys.argv = ["orch.py"]
g = runpy.run_path(os.path.join(HERE, "orch.py"), run_name="orch_run_as_main")   # not __main__: main() not run

results = []


def check(ok, what):
    results.append(ok)
    print(("ok    " if ok else "WRONG ") + what)


tests = {t.name: t for t in g["TESTS"]}
need = g["needs_stick"]


def needs(name):
    t = tests.get(name)
    return None if t is None else need(t)


# transmit tests and others with no SDR in them: the orc's run() and gates name sticks, the tests do not
for name in ("mic-gain x6100", "tx-panel x6200", "panel-ptt x6100>x6200", "cw-dec-snr x6100>x6200",
             "zello-offline", "stuck-tx-log", "walkie x6200>x6100", "transverter x6100>x6200"):
    check(needs(name) is False, f"{name}: no stick needed")
# tests that work a stick, its daemon or the SDR page
for name in ("sdr-rtl", "sentry-b-sdr", "tci-rtl-quiet x6100", "gmrs-b"):
    check(needs(name) is True, f"{name}: a stick needed")
# the AMBE stick through the daemon's port works with no RTL plugged in
check(needs("ambe-vocoder") is False, "ambe-vocoder: no RTL needed (STICK_FREE)")
k = sum(1 for t in tests.values() if need(t))
check(40 <= k <= 200, f"{k} of {len(tests)} tests need a stick (a gate that takes most of them is wrong)")

# the guard's off-air pickup (Orch._pickup): one receiver under RF_PICKUP_DBM, the other quiet on the same dial
import types  # noqa: E402


class _R:
    def __init__(self, meter, freq=14070000):
        self.meter, self.state = meter, {"freq": freq}


class _St:
    def __init__(self):
        self.said = []

    def ev(self, text, kind):
        self.said.append((kind, text))


def pickup(meters, freqs=(14070000, 14070000)):
    o = types.SimpleNamespace(r={"x6100": _R(meters[0], freqs[0]), "x6200": _R(meters[1], freqs[1])}, st=_St(),
                              snap=lambda label: None)
    loud = {n: r.meter for n, r in o.r.items() if r.meter is not None and r.meter > g["RF_ALARM_DBM"]}
    return g["Orch"]._pickup(o, loud, 1000.0)


check(pickup((-92.1, -121.0)) is True, "the X6100 at -92, the X6200 quiet, one dial: the band off the air")
check(pickup((-76.0, -121.0)) is False, "-76 at one radio (a keyed partner through the cable): the alarm")
check(pickup((-92.0, -95.0)) is False, "both radios hear it: the alarm")
check(pickup((-92.0, -121.0), (14070000, 14074000)) is False, "on two dials: the alarm")
check(pickup((-92.0, None)) is False, "the other's meter unknown: the alarm")

print(f"{sum(results)} of {len(results)} as they should be")
sys.exit(0 if all(results) else 1)
