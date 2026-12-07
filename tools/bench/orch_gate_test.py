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

print(f"{sum(results)} of {len(results)} as they should be")
sys.exit(0 if all(results) else 1)
