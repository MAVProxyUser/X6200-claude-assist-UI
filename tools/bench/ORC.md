# The orc: the two-radio orchestrator (orch.py) and its console

The orc (`tools/bench/orch.py`; called the orc since 2026-11-28, the owner's name for it) is the one way the two test radios (an X6100 and an X6200, joined by a cable through 80 dB of
pads) are tested. It holds both radios, runs every test on them as a pair, and shows the run live on a console at
**http://127.0.0.1:8765/**. The rules it enforces are the owner's (2026-11-23/24):

- **Both radios always on the same frequency and mode.** The only thing that changes from test to test is the role:
  both listen, or one sends and the other listens. A sync guard samples both every 0.2 s (`GUARD_POLL_S`); outside a
  transition, a difference lasting 0.6 s (`GUARD_S`) that no test declared fails the test it happened in ("OUT OF
  SYNC") and is photographed (see "The one sync framework").
- **Every step is confirmed.** A setting is sent to both and the test goes on only once each radio's own state says
  it (`bench.ensure`), then the two are compared (`Orch.both`): never after a fixed wait. Each step is shown on the
  console as running, confirmed or failed, with what it found.
- **Solid pass/fail criteria.** Audio over the air is proved by a stepped tone sequence (600, 1000, 1500, 2100,
  2400 Hz, 0.5 s each, `STEP_HZ`) that the listener must be shown to hear in order, by its spectrum and its TCI audio
  both; data by what was sent against what was decoded (CW, FT8, JS8, RTTY, PSK31, Olivia, WeFax, SSTV, the CW
  Keyboard, digital voice).
- **Nothing passed is run again** unless asked (`--all`, `--soak`); new tests are added and run alone
  (`--only NAME`). A failure is fixed, or worked around in the radio (and the test reshaped to check the radio's real
  behaviour), never left standing: `KNOWN` in orch.py is empty and stays so. Findings are in
  [ORCH_FINDINGS.md](ORCH_FINDINGS.md).
- **Every change gets a test here** (the owner: "ensure that your changes have tests, that in turn get run through
  http://127.0.0.1:8765").

## Running it

    python3 orch.py console --lan        # the console alone, up until stopped (keep it running)
    python3 orch.py list                 # every test, its last result and tally
    python3 orch.py list --md            # the table below
    python3 orch.py run                  # the tests not passed yet (new and failed): the usual run
    python3 orch.py run --only "dv-dmr,tci-ask x6100" [--lan] [--linger 0]
    python3 orch.py run --all            # every test, the passed ones too (only on the owner's word)
    python3 orch.py run --soak 3         # every test three times, each one's tally kept (only on the owner's word)
    python3 orch.py spec RUN/…_spectrum.json   # replay the spectrum judge on an over's saved frames
    python3 orch.py coverage             # features.json against every test's latest result, orch's and the suite's
    python3 facilitate.py                # FACILITATE.md: what still waits on the owner, in sessions

One run at a time, whichever session starts it: `run` takes `~/.config/x6x00-bench/orch_run.lock` (created with
O_EXCL, its pid in it) and waits while another live run holds it; it also waits while a GUI install holds
`gui_install.lock` or a `tools/cross_x6200/install.sh` runs (another session's install replaced both GUIs mid-run,
2026-11-25). An install takes `gui_install.lock` (its pid) after no run is going and drops it after both radios.

`run` options: `--port 8765`, `--lan` (the console on the network as well), `--linger S` (how long a run's own console
stays up after it; 0 with the standing console), `--sql N` (the squelch held, default 0), `--squelch-cal`.

`AIR_B_WAYS="x6100>x6200" python3 orch.py run --only "air wefax-auto,..."`: the air groups (suite_air_a, b and c) run
only those directions, and only their senders are held to the battery gate (an X6200 too low to send can still
listen). Such a group is recorded LOOK, never PASS, its words beginning "only x6100>x6200 ran": the next run picks it
again for the other direction.

**The standing console** is its own process (`orch.py console --lan`): every run writes its state to
`orch_status.json` each second and, finding port 8765 taken, leaves the serving to it. Between runs it shows the last
run. It must stay up: stop runs with `pkill -f 'orch.py run'`, never the console. After its page changes in orch.py
it is restarted (kill it, `nohup python3 -B orch.py console --lan &`).

### Before a run

- **The bench's configuration** in `~/.config/x6x00-bench/bench.json` (the radios' addresses, the pads of the
  "radios" profile, the limits; [bench.example.json](bench.example.json)) and the remote's tokens there (never in the
  repository).
- **The owner's word on the cable** within the last 3 days: `python3 bench.py chain-ok radios "their words"`. Every
  over checks it (`bench.chain_gate`); over 5 W also `power-ok`. Orch transmits at 0.1 W (`W`), 1 W at most.
- SSH keys on both radios (root), numpy on this computer, and for the AMBE tests the cross compiler and sysroot
  (`tools/cross_x6200/setup.sh`), dsd-fme's sources (`tools/dsdfme/build.sh`), and macOS's `say`/`afconvert`.
- Both radios powered and on the network; the X6200 on a supply or over 35 % of battery. Someone at a radio while
  a run goes **loses control to the orc**: a run takes control from whoever has it (`bench.TAKE_FROM_OPERATOR`, set
  only for the orc's runs: the owner, 2026-11-28, "any time you think you need to take control from the operator ...
  just take it"). A claim during a run (a touch, a knob, a key at the radio, or another browser) is taken back at
  once by the sync guard (`Orch._take_back`, "OPERATOR: ..." in the events, with what made it from the GUI's log), and
  the test it happened in runs again from the start, whatever it found, once control has been quiet 10 s
  (`settle_operator`), up to `OPERATOR_RERUNS` (3) times; each touched try is said with the result. Only
  `control-local-log`, which makes a claim at the radio itself, is exempt (`o.own_local`). Outside a run (bench.py,
  scripts) the operator keeps control, as before.
- **Tests that need the owner** call `owner_gate(kind, what)` (orch.py: internet, bt, gps, hands, hackrf) or check an
  owner_ok file of their own (a risk of the test's own: owner_ok_cb_hold, owner_ok_publish, owner_ok_sd_fill,
  owner_ok_lock_hold, owner_ok_hostname, ...): without the owner's ~/.config/x6x00-bench/owner_ok_NAME the run marks
  them NOT RUN, their last real result kept, never a fail. The 411 features that had no test got theirs on 2026-11-28
  (orch_cov_w_*.py, by area); `orch.py coverage` says how many not covered yet have a test written that has not run.

## What a run does

1. Takes control of both radios through their remotes (`bench.Radio`), logs every command it sends, and turns both
   radios' update check off for the run (`/mnt/update/no-check`, marked as the run's, taken away at its end; an
   owner's own file is left). While that file is there the GUI keeps the update question and the power-on box away:
   not opened, and one already open put away unanswered within a quarter second (an X6200 question fetched 6 minutes
   before a run stayed over its tests 3 h, 2026-11-26). `update-check-off` checks both, with `cfg? upd_state`.
2. Before every test (`Orch.ready`): neither keyed, both transmitters locked (the Sentry's A/B), the two on one
   frequency and mode, the squelch at 0 and the volume at 0 on both; anything else is put right first, or the run stops.
   The run starts (and a put-right ends) with both on the Sentry's page A on one dial: page G keeps a dial of its own,
   and an app opened from G puts a radio back on A's, so radios left on G part as each opens its app (2026-12-04).
3. Runs the test: its steps, each confirmed; an over goes through `over()`: both set alike (page G, the receiver
   profile, the power), the bench's gates (`chain_gate`, `radio_tx_gate`, `listener_gate`), the sender armed, the
   Watch (`bench.Watch`: too long keyed, too much power over the pad's rating, a listener hearing nothing), then
   locked again. The air suites' path proof (`bench.path_proof`, 0.1 W at f + 1000 Hz) needs the listener's spectrum
   to rise 20 dB; the sender's meter under 0.03 W refuses it only when the listener did not hear it either (the
   X6100's meter reads 0.0 W at 0.1 W in many overs: ft8-hold's proof was refused for that, 2026-11-26). A test whose
   role transmits (TX, both ways, keyed) is not started while the owner's word on the
   radios cable has lapsed (`sends_gate`: `chain_gate`'s 3 days): it is NOT RUN, with the reason, its last real result
   kept, never a FAIL (2026-11-26: rit-xit's first two "failures" and most of power-steps' were that refusal). Nor
   while a sender is an X6200 on a supply under 12.0 V with its battery under 7.3 V at rest (`bench.battery_tx_gate`):
   the over would sag it to 7.0 V and its GUI would switch the radio off 30 s later, as it did mid js8-groups
   2026-11-26 on the bench's 11.8 V supply (the radio stays off till its POWER key); an X6200 listener on such a
   supply at 7.1 V or under is refused too (`listener_gate`: receive alone drains it to the cut). A test that
   waits on an `owner_ok_*` file the owner has not made ("needs the owner's word") is NOT RUN as well. A test
   that fails while a radio's link stalled under it (its GUI the same process: the X6100's WiFi drops itself for
   ~10 s) runs once more, after both radios answer again; the first try's words are kept with the result (`RETRY` in
   the events). A GUI that restarted is a crash: no retry.
   Every test ends in `bench._finish`: each radio put back as its snapshot found it, read back, then its settings
   database. A radio not put back is recorded (`left_wrong.json`) and every test refuses it till `bench.py restore`.
   The database's read is tried three times 8 s apart (`DB_RETRY_S`), and a radio recorded only because it could
   not be read (its live settings were already back) is let go by the next test that finds it reading as that
   snapshot (`left_wrong_gate`): one stalled link at the end of air olivia refused the 44 tests after it, 2026-11-26.
   A radio's link gone between tests stops the run with that said (`run stopped`), not a traceback.
4. Records the result in `orch_results.json` (kept across runs), the run's events in `runs/<time>-orch/events.jsonl`
   and its results in `results.json`.
5. Ends with both radios on the Sentry's page A, transmitters locked, on the last test's frequency, alike; the END
   line says when it could not.

Guards running all the while: the sync guard; a radio that transmits while its role is RX (both stopped,
photographed); a signal over -100 dBm on a receiver with neither radio saying it sends (`RF_ALARM_DBM`: both stopped);
a radio silent for 3 s (`STALE_S`: its GUI's process checked, a crash fails the test, a WiFi stall is said). A
Watch stops an over at 6 s of silence (`bench.STALE_S`), but a radio that cannot go on the air unseen, off the air at
its last word with its TX locked or the over's listener in an app that keys only when told to (WeFax, NavTex, Time
Signal, Airspace), goes 15 s (`bench.stale_limit`, `STALE_HELD_S`): its stall is said and the over goes on (the
X6200's WiFi held its link 4 s in WeFax's Auto, 2026-11-24).

### The one sync framework: no deviation that is not declared

The owner, 2026-11-24: "EVERY test should use the same unified framework to sync the radios or make exceptions for
tests so that there is NO deviation". Every test, orch's own and the earlier suite's run through orch, goes through
one framework in `bench.py`:

- **One way to set the two alike: `bench.sync_pair(radios, want)`**: both radios set at once (each read back by
  `ensure`), then compared; a difference that is not declared is refused. orch's `both()` and `ready()`, the suite's
  `sync_both`/`unsync_both` (both radios taken, page A on both, the set-up and the put-back together) and
  `pair_align` (the sender given the listener's set-up) all call it.
- **One registry of declared differences: `with bench.apart(spec, reason):`**. A test that sets the radios apart on
  purpose says what and why, and only that passes. A rule is an exact distance (`{"freq": 15000}`: the two exactly
  15 kHz apart, either way), an exact pair of values (`{"split": (1, 0)}`), a list of pairs, one for each phase of
  the test (`{"mode": [(6, 2), (6, 8)]}`), or `bench.STEPPED`, a setting the test sets or steps itself as what it
  measures (its reason says how; `"filter"` covers the filter's edges). Every declaration in force is shown on the
  console's sync line.
- **One reader of it**: `bench.Watch` (as a radio keys, every receiver setting of the other compared: a difference
  not declared stops the over, and a setting a test keeps apart without declaring it is named) and orch's sync guard
  (the dial and the mode, every 0.2 s, never paused) both call `bench.declared()`.
- **Children too**: a bench program a test runs as a child (`suite.run_child`: tones.py --bursts for power-loop,
  bench.py radios-walkie for the paths) publishes its transitions, follow window and declarations to
  `bench.SYNC_DIR/<pid>.json`; the parent's `changing()`, `declared()` and `declarations()` read them, so orch's guard
  sees a child's set-ups as its own. Every bench process owns the directory for its own children.
- **The follow window closes only after the guard saw the two apart in it**: an app asked to open has not tuned yet
  when the two still read alike, and closing the window then let its tune a moment later count as a violation;
  `sync_pair` closes it outright.
- **Teardown is one transition**: a test's own cleanups (apps closed, files put back) and `finish()` run as one
  transition, which ends with the pair alike. `bench.close_apps()` keeps a radio on the dial and mode its app was on
  (closing an app puts it on the Sentry page's own dial, G's channel). air_b's `listen_at()` sets both radios' dial and
  mode together with the listener's receiver, and tests set the receiver they need (the CW tests an 800 Hz filter on
  the key tone): tests leave the receiver as they end, so a probe's wide filter is not inherited. Before each
  radio's receiver is set a radio at a time (`rx_profile`: PRE, ATT, AGC, filter, read back, several seconds), both
  dials go at once (air_b's `both_at()`, air_c's proof): a radio moved first and set up alone sat 9 s on another dial.
- **An app's own state the two must share is read back**: the Olivia app's variant (the remote's `av`) is set alike
  on both before its overs and every Mode step is read back, a tap that did not take tapped again.
- **A test ends with the two alike**: tests leave the dial where they ended (the owner, 11-23), so `finish()` ends a
  two-radio test with the idle radio following: the second set to the first's dial and mode by `sync_pair`.
- **Transitions are not differences**: `ensure()`, `open_page()`, `arm()` and `finish()` (the put-back of both radios
  at a test's end) are transitions while they run, and a dial set on one radio leaves the other `DIAL_FOLLOW_S` (8 s,
  one test step) to follow; once the two are alike the window closes. A command sent through `Radio.send` that may
  move a dial outside `ensure()` (`bench.DIAL_CMDS`: an app opening on its own memory, an app closing, a raw
  `set freq`) opens the same window; keys do not. `bench.open_page_both()` opens a page on both radios as one
  transition and sets them alike again (G tunes each radio to its own last channel). A test that tunes one radio
  alone for longer (text-log: the listener's PSK app opened to see where it listens) holds a `bench.transition()`,
  waits for its dial to settle (`bench.settled`) and sets both with `sync_pair`. orch's own changes to both (`both()`, `in_parallel`: the same steps on both radios at once) count the
  same.

The declarations in the tests today (each with its reason in the code):

| test | declared |
|---|---|
| image x6100/x6200 | `freq` 1500: the listener 1500 Hz below, the image's place in its USB audio |
| air split | `freq` 15000, `split` (1, 0), `vfo` (1, 0), `mode` [(6, 3)], `filter` STEPPED: TX on B, the listener between |
| air split-cw | `freq` 10000, `split` (1, 0), `vfo` (1, 0): keyed on the listen VFO A |
| air qsy-out | `freq` 20000: the listener midway between 14.320 and the 14.360 the Panel tunes to under PTT |
| air smeter-am | `freq` 1000, `mode` [(6, 2), (6, 8)], `filter` STEPPED: the carrier read in USB, then AM and SAM |
| air codec-clock | `freq` exactly the tone's place across the listener's span |
| air TUNE (every tune over) | `mode` [(3, the listener's)], `filter` STEPPED: TUNE sends as USB-D |
| air smeter-front-end | `pre`, `att`, `rfg` STEPPED: the listener's own Measure steps them, then the test does |
| air keys-with-ptt | `nr`, `nb` STEPPED: DFN turns them under PTT |
| air sentry-lock | `freq`, `mode`, `filter`, `agc`, `zoom` STEPPED: A's scan moves the listener (the subject) |
| air paths if-shift | `ifs` STEPPED: the listener's IF shift stepped through +-2000 Hz, what it measures |

sim_test.py checks the framework itself (every rule, the Watch reading the registry, transitions, sync_pair).

## The console (http://127.0.0.1:8765/)

Read only, but for its Re-run all button and the verdicts by hand. **Radios**: both live (frequency, mode, on the air or not, power, page, app, link), the sync state.
**Now**: the test and its steps as they go, the progress. **This run**: the tests run now, their results and what
each found (pictures of both screens for a failed one). **Not rerun**: the earlier results, the latest first, with
their tallies and GUI versions. **Where the radios differ**: the caps test's map. **Events**: everything the
orchestrator does, the newest first; `/log` the whole run's events, `/status` the state as JSON, `/shot/<file>` a
screen picture.

A test's tally ("3/3 passed") counts from the last change to its own code (`test_code`: its function's source), the
lifetime totals beside it: a test fixed over several runs no longer reads 1/7 for ever. **Between runs** the standing
console watches the radios itself (`idle_watch`): their frequency and mode over receive-only sessions every 2 s,
nothing set and control never taken; a difference over 3 s shows OUT OF SYNC in the sync state and the events, and
goes to `~/.config/x6x00-bench/idle_sync.jsonl` (a dial bumped at the radio between runs, 2026-11-25). The next run's
own check puts the two alike, its guard watching from then on.

**Tally** (the owner, 2026-11-26): this batch (the run going, or the last) beside all time: the results (pass, fail,
LOOK, each with its share), the sync violations (in runs; between runs from `idle_sync.jsonl`) and the tests that came
good, passing after a FAIL. Counted from every run's `events.jsonl` (`tally`; `/tally` as JSON), each read again only
as it grows. A test came good after a change when a commit landed between the FAIL and the PASS, or its own code
(`results.json`'s `code`) or either radio's GUI binary (`meta.json`'s md5) differed; on a retest alone when none did;
"unclear" for runs before 2026-11-26, which kept neither (a fix installed on the radio before its commit). Under it:
every test by its latest result (`orch_results.json`), the tests that fail most often, all time, and the latest to come
good. LOOK means the test ran but cannot judge by itself: what it found (a picture, a reading) is for a person to look
at. **Re-run all** starts `orch.py run --all` from the standing console when no run goes, none holds the radios
(`orch_run.lock`) and no GUI install is under way. Only from this computer (a POST from 127.0.0.1 with the page's own
token) and after a confirmation; its output goes to `runs/<time>-console-rerun.log`. A run's own console has no working
button: the standing one must be up.

**To look at** (the owner, 2026-11-26: "none of the look items have artifacts for me to look at, nor an approval method
to say they pass manually"): every test whose latest result is LOOK, the latest first. Each one's **show** (on any
LOOK or FAIL row, in this run's table and the kept one too) opens what a person needs to judge it (`/detail?name=`):
what passes, what the test said, its pictures, the run's files written while it ran (pictures shown, audio played in
the page, a `.raw` as 24 kHz audio: `/runfile/<run>/<file>`), its steps and the numbers it returned. **It passes** /
**It fails** (an optional note) record a verdict by hand on that result, **Undo** takes it back: only from this computer,
as Re-run all. The verdict stands in `orch_results.json` (`judged`: who, when, the note, what the test said) until the
test runs again; a LOOK again keeps it beside the new result as `judged_before`. `python3 orch.py judge <test>
PASS|FAIL|UNDO [note] [--by who]` does the same from a shell. Every verdict is kept in `orch_judged.jsonl`, and the
tally counts them.

## Files

| where | what |
|---|---|
| `~/.config/x6x00-bench/orch_results.json` | each test's last result, passes and runs (what is not rerun) |
| `~/.config/x6x00-bench/orch_status.json` | the run's state for the console, each second |
| `~/.config/x6x00-bench/orch_judged.jsonl` | every verdict by hand (the console's It passes / It fails / Undo, `orch.py judge`) |
| `~/.config/x6x00-bench/orch_caps.json` | what each radio takes (the caps test), the tests' guide to their differences |
| `~/.config/x6x00-bench/runs/<time>-orch/` | a run: `events.jsonl`, `results.json` (each test's code fingerprint with its result), `meta.json` (the md5 of each radio's GUI binary at its start), each over's WAV and spectrum frames, the AMBE and digital voice files; the CW tests' listener audio (cw-text's `cw_text_*.wav`, cw-quiet's `cw_quiet_<lo>_<hi>_<radio>.wav` from before the first switch; cw-copy, cw-carrier and tci-cw's `*.raw`, 24 kHz int16; every `cw_over`'s `cw_<label>_<sender>_to_<listener>_<time>.wav`: cw-dec-snr, cw-key-train, cw-his and the rest) for `tools/cw_replay` |
| `~/.config/x6x00-bench/dv/` | the AMBE tests' speech (this computer's voice) and their built tools |
| `~/.config/x6x00-bench/shots/` | the screen pictures (never committed: they show the operator's locator) |
| `~/.config/x6x00-bench/tx_log.jsonl` | every transmission: who, frequency, power, why |
| on the radios, `/mnt/bench_backups/` | a binary replaced by a hot install, at most one each (never in /root: the root file system has ~90 MB free) |

## The scripts it uses

| file | for |
|---|---|
| [orch.py](orch.py) | the orchestrator, its tests and its console |
| [bench.py](bench.py) | the radios through their remotes (`Radio`), `ensure`, `arm`, the gates, the `Watch`, `tci_send`, `tx_log` |
| [tones.py](tones.py) | `TciRx`: each radio's TCI receiver audio |
| [remote_ws.py](remote_ws.py) | the WebSocket client (the remote's and TCI's) |
| [tci_tone_tx.py](tci_tone_tx.py), [tci_cw_tx.py](tci_cw_tx.py) | run on a radio: tones or CW text into its own TCI (a local client, not asked) |
| [digimodes.py](digimodes.py), [sstv_enc.c](sstv_enc.c), [acoustic.py](acoustic.py) | PSK31/RTTY/Olivia signals, the SSTV picture, G's voiceprint |
| [image.py](image.py) | the image test's analysis (the tone's onset, the audio's floor, the bands); also its own run, the listener 1500 Hz below (declared) |
| [suite.py](suite.py), [suite_more.py](suite_more.py), [suite_proto.py](suite_proto.py), [suite_cover.py](suite_cover.py), [suite_air_b.py](suite_air_b.py) | helpers from the earlier 1:1 suite: pictures compared, rigctl, HTTP, text logs, macros kept and put back |
| [ambe_port.py](ambe_port.py) | run on a radio: its AMBE chip through the SDR daemon's port 127.0.0.1:2460 (`id`, `parity`, `enc`, `dec`) |
| [dv_replay.py](dv_replay.py) | a digital voice call (I/Q) replayed into a test SDR daemon on a radio: the calls it shows, its audio (`--env`, `--log`, `--rate`) |
| [../dsdfme/](../dsdfme) | the calls' generators: `dstar_gen.py`, `p25_gen.cpp` + `p25_mod.py`, `ysf/ysf_gen.py` + `ysf/dmr_to_ambed.c`, `nxdn/nxdn_gen.py`; `mbe_dvsi/mbe_dvsi_test.c` (libmbe-dvsi on the radio: DMR, `p25`) |
| [../rtlspec/dmr_test.c](../rtlspec/dmr_test.c) | `dmr_test gen FRAMES OUT`: the DMR call |

On a radio, the SDR daemon traces its digital voice with `RTLSPEC_DSD_TRACE` in its environment (every dsd-fme line,
the speech it sends to `/tmp/dsd_speech.raw`, the audio path B's listener gets): `dv_replay.py --env
RTLSPEC_DSD_TRACE=1 --log FILE`.

## Adding a test

A test is `Test(name, role, what, fn, est_s)` in `TESTS`; `fn(o)` returns `(ok, says, data)`. Inside, `with
o.step("what is confirmed") as s: ...; s.confirm("what was found")`, `o.both({...})` for settings on both,
`over(o, sender, listener, f, mode, label, body)` for a transmission, `in_parallel(o, fn, wait)` for the same work on
both radios at once, `pair(...)` for a test both ways. A probe that changes a radio's setting puts it back. Run it
alone (`run --only NAME`), then fix what it finds; add a line to ORCH_FINDINGS.md for anything found.

**The earlier 1:1 suite's checks** run through orch without being copied: `suite_checks(module, t_name)` calls the
batch's `t_*` with its `per_radio`/`by_radio` pointed at a collector, so each check (`fn(radio)` or `fn(name, host,
ip)`) is gathered without running; `suite_pair(o, module, t_name, test)` then runs one on both radios at once
(`in_parallel`), takes the bench's control back if a TCI client of the check's had it, and puts both back alike.
`SUITE_PORTED` lists the ones taken from suite_proto (TCI, panel, control, screen, core and web checks) and
`SUITE_PORTED_COVER_A` those from suite_cover_a (Bluetooth, the backlight and screen, the screensaver, themes, zoom and
step, the band plan, own bands, mode from the plan, the lock per band, channel snap, speaker, line in, transverters,
TX shift, TX outside the bands). A check that needs no remote client on the radios (the screensaver: a client keeps
it away) runs with `alone=True`: orch closes its own sessions for it, their silence planned, then connects again.
The rest of the old batches stay outside until each is worth bringing in.

**What a radio's base lacks** (`radio_caps`) is greyed in its place, never dropped, so both radios' pages stay alike
(the owner, 2026-11-26: "we want 1:1 unity"): `buttons?` marks such a button `~NAME`, its press only says it is not on
this radio's base, and its `set`/`cfg` is refused. `lacks_check(r, res, cfgs=, sets=, buttons=, cmds=)` wants each
button greyed (not live, not missing) and each setting refused with nothing changed.

**What each test needs of the owner:** `python3 interaction.py` writes INTERACTION.md: every test sorted by the most it needs (nothing; the cable word; an approval of its own; hardware or a setup; hands at the radio, sorted by the kind of step; Bluetooth; GPS; the HackRF; the internet session), read from its own code, with the owner files there now.

**Remote hooks for the tests** besides `set`/`cfg`: read-only `cfg?` names (`radio_caps`, `cwt_target`,
`cwt_state`, `cwt_hint` and `cwt_heard` for the CW Trainer, `cwk_head` for the CW Keyboard's head (OCR read its 3 and 8 as 5 and 6), `cw_tune_hz` for the tuning bars, `rtl_over` for the SDR channel's strength, `upd_state` for the update question, `a_tx_rows`,
`beacons_heard_<band>`, `language`, `spmode`; `font`, `theme_name` and `freq_accel` settable, the look applied live; `audio_held`, `vnet_path` for the voice links, `rx_dsp_off` for the apps that hold the base's NR/NB/notches off, `mfk_ctrl` the MFK's control as its knob line says it, "Name: value (edit|choose)", `wf_rows` the rows given to the main waterfall (the DSP's frames: ~15 a second at any speed up to 3), `wf_3d_peaks` the columns a held peak was drawn on in the last 3D picture, `js8_aside` 1 while JS8's list steps aside for a turn of the main knob (back 2.5 s after the last)), `focus?` (what the MFK's focus is on: kind, edit, its text as shown (an open dropdown's lit option), the row it is on (a Settings row's label, which names a switch or a slider) the chosen row of a list under it (`cell`) and which object it is (`id`, so a walk tells a move from none), for the Settings walks instead of OCR), and `cwsend TEXT` (operate, a session that may transmit): the radio's own keyer sends
TEXT in CW/CW-R when it is idle, as TCI's CW macros do, without a TCI client (the CW Trainer's answers); `cwstop` (operate alone, as `ft8 stop`) stops a message the keyer is sending. The Watch's stop (bench.Radio.stop) sends `ft8 stop`, `cwstop`, `key PTT 0` and `tune 0`: before 12-06 it left the keyer out, and a cwsend message kept the X6100 keyed 5 s past a stop (`remote3-cwstop`).

## Over-the-air coverage (every transmission test, 0.1 W over the 80 dB cable unless said)

orch's own tests and the earlier suite's over-the-air groups, run whole through orch (`air ...`: `suite_group` runs a
batch's `t_*` with a `suite.Run` of its own, its sync_both and put-back through the one framework, a `bench.Watch` on
every over; orch's sync guard stays on, every deviation in them declared; orch takes control back and puts both alike
after; the group passes with no row failed). Every test runs both ways unless it says otherwise.

| area | orch's own | the suite's, run whole (`air ...`) |
|---|---|---|
| voice and tones | usb/lsb/am/fm-steps (the stepped tones heard in order), g-voiceprint (G's mic) | air paths walkie (AM/FM on 20 and 10 m) |
| every band | sync-bands, bands-all (receive) | air paths bands (an over on each band 160-6 m) |
| power | power-steps (20 m), power-6m, power-6m-fm, power-6m-am (the X6100's base floor checked with the GUI's note), power-cap (receive), comp-mic x6100 (Comp through its mic: the X6200's speaker into it, its monitor read) | air tune-power, air power-loop (bursts after pauses), air cw-alc, air comp |
| TUNE | tune-carrier, ext-tune | air tune, air tune-app, air tune-key, air qsy-out |
| PTT and its refusals | ptt-lease, ptt-locked, ptt-out-of-band, rx-session-refused, remote-security, remote-busy | air keys-with-ptt, air armed-ptt-a, air sentry-lock |
| split and TX shift | (image x6100/x6200: the listener 1500 Hz below, declared) | air split, air split-cw |
| CW | cw-text, cw-kbd, cw-timing x6100/x6200/x6100 1w (every mark and gap on the air against the keyer's schedule; its own log tells the keyer's fault from the base's); receive only: cw-quiet and cw-quiet wide (the decoders print nothing in the cable's quiet after USB-D to CW, through 300-1100 and 100-1300 Hz), cw-noise-shape (the noise's shape the decoder judges against, both radios, five CW filters and CW-R), cw-noise-tone (the X6200's resonance at a 600 Hz key tone) | air cw-copy (extended letters, the VFO line), air cw-carrier, air cw-kbd (stop) |
| FT8/FT4/FT2 | ft8-cq, ft8-reply, ft8-qso, ft8-stop, ft8-copies x6200/x6100/x6200 1w/x6200 tci/x6200 tci app (an app's overs, and the same message through TCI, also with the app open: the power 156 Hz either side) | air ft8-tx (level, ALC), air ft8-qso (FT8/FT4/FT2), air ft8-multistream, air ft8-hold, air ft8-late |
| JS8 | js8-text, js8-close-to-g | air js8 (CQ, directed, heartbeat, inbox, stop) |
| PSK, RTTY, Olivia, JTTY | psk31-text, rtty-text, olivia-text | air psk (macros, stop), air rtty, air olivia (Olivia and Contestia modes), air jtty |
| WeFax, SSTV | wefax-chart, sstv-picture | air wefax-cont, air wefax-auto |
| TCI | tci-out-of-band, tci-ask, tci-cw-usb, tci-key-cw (refusals), tci-drive, tci-tail x6200/x6100 (an over's last audio: unkeyed at once, all of it on the air), tci-row x6100/x6200 (overs in a row, each by the base's own TX flag; then with the base in play mode) | air tci-mic, air tci-audio, air tci-cw, air tci-level, air tci-ask (asked, then on the air) |
| receivers while one sends | (every over's listener judged) | air smeter-front-end, air smeter-am, air readings-zero, air band-edges, air g-moni, air codec-clock, air text-log |
| IF shift, images, spurs | image x6100, image x6200, spurs x6200/x6100 (a clean tone: its sidebands and skirt, AGC on and off, 0.3 and 0.9 of full scale), skirt x6200 levels and skirt x6100 levels (8 alike overs each: each over's skirt, its 0.25 s bursts, the tone's phase and amplitude wander in them and out of them, its phase slips, and the sender's supply with each over. The saved overs of 11-25/26: the bursts are phase wander of 1-4 degrees against 0.2 outside them, an oscillator modulated, never a sample dropped; both ways had them, so these two side by side say whose) | air paths if-shift (the X6100's) |

Not over the air in orch yet: nothing of the suite's over-the-air batches is left out except what orch has already
(power-steps, ft8-stop) and the paths parts it repeats (tones, mic-on-g, rtty, psk31); the paths' CW each way is
`air paths cw`. remote-busy, ext-tune and ft8-cq run as `air ...` groups beside orch's own since 2026-12-07: they
alone judge the "tx 0|1" every client gets, TCI's one over at a time, another page's "tune 0" with control, the FT8
app's TX Call from the browser and its CQ going on with the page closed; power-steps runs on the X6100's gcfix5 base
alone (`txp-gcfix5-low-power x6100`).

**Coverage.** `orch.py coverage` writes `runs/<time>-coverage/coverage.md`: each of features.json's 1397 features
pass, fail, look, partial or not covered, by area. Orch's tests name the features they cover (`ORCH_COVERS` for the
native ones; the suite's own rows for the 1:1 ports and the air groups); the suite's older runs count where orch has
not run a check again, and each feature goes by its latest result (2026-11-25: 492 pass, 4 fail, 24 look, 137 in
part, 740 not covered). `facilitate.py` turns what is left and needs internet services, Bluetooth, GPS or the owner's
hands into sessions in [FACILITATE.md](FACILITATE.md), and counts what the bench can still write and run alone.

**The cable's own tests (orch_cable.py, 2026-11-25).** The 112 features FACILITATE.md left to the bench over the cable
got 113 tests at once (the owner: "write ALL the tests first, then we can debug them via the runs"): CW (Dec SNR,
Parse, ZAP, the tuning bars, CW peak, Train, Log QSO, MSG > CW with {CALL}/{HIS}, the beacon, QRSS3, the CW Keyboard's
Live), the test beacon (Bands, Field Ops), Field Ops' CQ, Propagation, the Scanner, FT8 (the grid, the modifier,
Retries, Auto off, compound calls, Hound, the list), JS8 and GhostNet, SSTV's own TX (Robot 8), WeFax's look and tilt,
PSK31, the transverter's limit, the 0 W warning, AGC, CESSB, Moni, the mic, the TX panel, the screensaver, the walkie,
G's lamp, SCAN CFG's priority, MSG > Voice, Winlink (ARDOP, Mercury, XARA), the Panel's PTT in headless Chromium,
PSK Reporter caught on the radio itself, the X6100's TX Cal. Each says what it covers (orch_cable.COVERS). Four wait
on the owner's word (a file in ~/.config/x6x00-bench: owner_ok_qrss_kill, owner_ok_clock, owner_ok_3min,
owner_ok_internet) and RADE on a recording from the hand-mic session; they say so and change nothing. A feature only a
picture shows is LOOK, never PASS.

Three remote commands for the bench's tests came with them (remote_server.c): `cfg NAME VALUE` / `cfg? NAME` set and
read any stored setting by its database name through its own validator (bench.cfg_set / cfg_get: Dec SNR, Parse,
Train, the transverters, Moni, the FT8 and JS8 settings...), `btn NAME [hold]` presses a main-screen button by name
(the CW pages' ZAP, Log QSO...), and every message the radio puts in its message box goes to the panel clients as
`msg "TEXT"` (bench.Radio.msgs): the tests read "QRSS3 stopped: tuned away" or "TX 0 W: level ..." instead of a
picture.

**GMRS (orch_gmrs.py, 2026-11-25).** The owner's GMRS licence: B and G listen to GMRS's 22 channels and the repeater
inputs, and nothing sends there (47 CFR 95E: certified GMRS radios only). Five tests, all receive only, through the
remote's `set bch` / `set gsdr` and its state's `bhz`, `bpre`, `bmode`, `bname`, `bscan`, `ghz`, `garm`, `gno`, `sdr`:
`gmrs-b` (B on GMRS 20, GMRS 8 and GMRS 20 IN on both: the GMRS preset, NFM, the names; A's dial untouched; `set bch`
refused off B), `gmrs-scan` (B's F1 on GMRS: bscan 4, the channels in frequency order, each named; on each radio with an
SDR in turn, else the X6200's daemon replaced by one replaying noise, `x6x00-rtlspec -i`, for the test and its own
started again after) and `gmrs-g` (G on GMRS 20 and its input through each radio's SDR in turn: `gno` GMRS's reason, A/B
arms nothing, 446.000 no GMRS reason, G back on the radio; needs a real SDR on a HOST port) and `gmrs-f` (F SYSTEM's
GMRS panel on both, by its keys: chosen by `fsel`, open `gmp`, its channel `gmhz`, its receiver `gmrx`; F1 tunes on B's
SDR, with no receiver nothing), `gmrs-xvtr` (the radio's own receiver: a transverter taking 462.5-467.8 MHz in on both
radios, the WR12's stand-in, put back after: F's panel says A hears it and tunes A in NFM on both; a radio with an SDR
hears GMRS on B's SDR first, its panel says so, A's dial is tuned straight and G's GMRS group is the SDR's; A/B arms
nothing, the remote's PTT is refused with GMRS's words and nothing keys, A's F1 scans the 22 on each radio, declared
apart while the dials step, G's GMRS group (the radio's, or the SDR's) steps with CH +). Host checks: `tools/gmrs` (the
table, the scan's next place, F's panel rows, the tones' rows; gmrs_tx_x6100/x6200 on the real settings: out of reach as
the radio comes, received through the WR12 and a transverter, refused as GMRS through it whatever the switch and the TX
ranges), `tools/ham_bands` and `tools/tx_ranges` (GMRS's spans written out).

**NIFOG (orch_nifog.py, 2026-11-25).** CISA's guide on F SYSTEM and on the web page, receive only, one test per
feature (features.json's f-nifog-* and web-nifog-*), on both radios at once, each ending with NIFOG closed on page A.
The reader's words come through the remote's `nifog?` (`open`, `page`, `y`, `maxy`, `cap`, `where`, `legend`, `keys`,
as the screen has them), its page and scroll also as the GUI's state's `s.nf` and `s.nfy`; a page's print is counted in
a picture of its window (taken again while a message box covers it). `nifog` walks it all; `nifog-list`,
`nifog-open-close` (F2, the push, page A), `nifog-drawn` (pages 30 and 68 after G: centred, across, the theme's
colours, the GUI log's line), `nifog-caption` (pages 1, 4, 38, 68 against tools/nifog/nifog.idx), `nifog-mfk` (1 and
192 the ends), `nifog-vfo` (24 px a click, over a page's ends, no tuning), `nifog-sections` (F1/F3 from page 40),
`nifog-contents` (F4), `nifog-chapter` (F5, from the last to the cover), `nifog-legend-keys`, `nifog-url` (the radio's
hostname and address), `nifog-reopen`, `nifog-sentry-closed` (AIRSPACE opened over it and closed: F's list again),
`nifog-files` (/usr/share/x6100/nifog: CISA's PDF, the contents, 192 PNGs), `web-nifog-pdf`, `web-nifog-pages` (all
192 as the radio's files; the address looked up once, a .local lookup took 5 s), `web-nifog-viewer` (headless
Chromium) and `web-nifog-menu`. The tap on the page has none: neither radio has a touch device. Host checks:
`tools/nifog` (src/nifog.c's index and nifog_load, render.py, the committed index against the PDF where poppler is,
the packaging, the web routes).

**The apps (orch_cov_apps.py, 2026-11-26).** The apps' features of features.json that no test covered and that
need only the two radios (or the cable, at 0.1 W, one radio sending at a time), one test per app or group of
features, on both radios at once where nothing is sent: Bands, Time Signal, the Memories page's API, WSPR's web
settings, CB and HF Air Band (PTT and a program's TCI audio refused off the bands), Zello and SVXConnect with no
account (Talk via, the links' squelch rule, one link at a time, the PTT held while open), Walkie Talkie mode (no
app inside, VOL, the WLK pages, its channels, its bandscope), FT8 (Time Sync with NTP stopped and the clock 3 s
ahead, the Log Map, a typed dial), PSK31's squelch, RADE's list and Power, WeFax (its stations and WEFAX channels,
View, the browser, Power), SSTV (the RX Pics Browser, Delete, the Gallery, the TX folders), JS8 and GhostNet
(Freq, GhostNet mode, its nets, reminder and RTTY entry, AUTO off at the open, no callsign, INFO, the map), Field
Ops (its tiles, a SOTA activation end to end, the Test beacon's rules, TOTA/WCA/MOTA/LH/LLOTA, Tiles, XOTA and
NOTA, the map from test tiles, WWFF/WWBOTA/HOTA with a CB call so nothing is spotted, a restart mid-activation),
Channels over FT8 (the hand mic's V/M), birdie marks, the CW Keyboard's refusals, Propagation, Flights, Weather,
the CW Trainer (Learn and Calls answered by TCI CW at 0 W, receive-only ranges) and the first-start guide. They
read the GUI through three read-only bench hooks of the remote: `fkeys?` (the five F-key labels as drawn, so a
key is pressed only on a page the test has read), `type TEXT` (the open text window's text and its Enter, or the CW Keyboard's line, sent) and
`hkey VM|UP|DOWN|F1|F2|F3 1|0` (a hand mic key; F3 the H-22's), `key ESC 1` (a keyboard's ESC, to what the MFK is on: the radios have no ESC key and VOL's press is ESC only with speech on, so the first-start guide's ESC was out of reach), `knob ring N` (the X6200's MFK inner ring: what the MFK controls), `knob NAME N GAP` (the detents GAP ms apart, 0-100, a second at most: a turn at a known pace, the spot snap's speed), `dark 1|0` (the panel dark as with Screen off always and the bench's own connection not counted as a viewer, so what runs only while the screen is seen, Flights' and Weather's polls, can be judged; lit again by `dark 0`, the last remote client leaving or after 30 minutes; `cfg? dark` reads it), `bandsapp?` (Bands' window as it is drawn: the chosen row, the best row, and per row its band, its level, the spots, the RBN count, whether it was heard and the best SNR, so the judge counts what the rows say, then checks the screen shows those numbers; `{}` with the window closed), `batt_fake EXT,BAT,CAP,CHG` (the Sentry head's battery drawn from these, not the base's, so its icons and colour bands can be walked; `batt_fake 0` the base's again; the state's `bicon`, the icon as drawn in a word, CHARGE, PLUG, FULL, 3, 2, 1, EMPTY, and `bcol`, the %'s colour, 0 the usual), `nodata 1|0` (the GUI refuses as if the base sent no data, 60 s at most: PTT, the modem, the tuner, the test beacon say 'no data from the base'; the base's own packets, its notice and its flow untouched; field-whole-beacon-refusals); the screen's own words by tesseract's OCR of a screenshot. References and
positions come from the radio's own lists at run time (refs.tsv), never written in the test.

**The receivers measured (orch_rx.py, 2026-11-26).** What each radio's receiver does to a known signal, in its
own TCI audio, S-meter and spectrum, not its settings read back; each test both ways, the other radio sending a file
of tones at 0.1 W, every over's received audio kept in the run's folder (`rx_*.raw`). A tone's level is taken against
a pilot sent with it all through (the listener's AGC moves both alike), the narrow runs against a wide one (the
sender's own response out), and a file's steps are found by the pilot's start and end in the audio (its rate is not
exactly 24 kHz). A step the sender's audio makes is no clean step on the air (a 30 dB step moved the X6100's RF
8-10 dB, its power loop holding the power; the X6200's first 10 dB moved nothing, saturated): the AGC's step is the
listener's own ATT, NR's noise is sent with its tone, the S-meter's steps start under the X6200's knee.
`rx-filter` (100-3000 against 500-2300 and 1250-1750: flat within 3 dB inside, 15 dB or more down 300 Hz out, the
-6 dB points within 150 Hz of the edges; judged inside the wide filter's flat 300-2800 where the wide run was 25 dB
clear), `rit-xit` (the listener's RIT and the sender's XIT +-200 Hz move the heard pitch 200 Hz the right way),
`rx-pre-att` (two overs: the spectrum moves 6 dB or more each way, the S-meter reads alike by its figures),
`rx-agc` (the listener's ATT put in mid-over, AGC Slow and Fast: 6 dB at most left, Fast within 1.5 s, Slow 1.5
times as long), `rx-dnf` (where the tone lands heard first, the notch centred there: 20 dB against a tone 700 Hz
off; the X6200's auto notch, the X6100's refused), `rx-nr` (a tone over noise sent with it: 3 dB or more further
over it with NR) and `rx-smeter` (the S-meter's steps within 3 dB or 30 % of the spectrum's). No NB test: clicks
through an SSB transmitter are its audio's width, and neither base's blanker took them (-0.6 and -1.1 dB,
2026-11-26); a wideband impulse source (the HackRF) is what it needs. The listener's own changes are declared apart
and put back to the sender's before the declaration ends.

**Where the radios may not transmit (orch_tx_rules.py, 2026-11-27).** The refusals the TX features promise, on both
radios with nothing armed: the remote checks the frequency before anything else and answers a press with its reason
(`err ptt: no TX on 7.301 MHz: outside the amateur bands (Settings > TX Cal)`), which is the judge; the Sentry's
receive-only hold stays on, so a refusal gone missing still sends nothing and is found by its missing line. `tx-edges`
(1 kHz outside each of the table's 30 edges, 2200 m to 6 m with the Alaska channel, 60 m and 8 m; TUNE at three),
`tx-rx-only x6200` (FM broadcast and 118 MHz, the X6100 on 14.200, declared apart), `tx-ranges-kr` (South Korea's
ranges: 1.830, 3.560, 3.700, 5.357, 7.250), `tx-ranges-xvtr` (Korea's ranges through a 2 m transverter on a 28 MHz IF:
145.800, its IF past 29.700, refused), `tx-ranges-own` (the own list's file with two ranges and a decimal comma's
line, chosen as the web chooses it, its count and bad line read back; then empty, 14.074 refused for no ranges; the
file kept and put back byte for byte), `tx-split-out` (VFO B on 27.185 in split: refused for B's frequency),
`tx-old-page` (a PTT or TUNE press without the page's number: told to reload) and `tx-shift-rules` (a -100 kHz shift
on 10 m from the web: split, REV, B following A, split off pausing it, the band's scope; +1000 kHz puts B on 30.500,
refused there; the web takes any shift the hardware sends on, so only one past 55 MHz, +2000 kHz on 6 m, is its own
refusal). `armed-knob-lock` (the Sentry's A armed on both: the VFO knob and the MFK leave the dial, judged by the dial
alone: its 'DIAL LOCKED' is on the OSD, which the remote does not carry; locked, the knob tunes).

**The features only the suite claimed (orch_cov_y_claims.py, 2026-12-07).** Counted against the orc's own tests,
20 features had none: the suite's cover_c checks (which the orc does not run) and three air groups it skipped claimed
them. `apps4-look-open` (Flights and Weather retune nothing, ESC closes them, Weather's Notices on its button, the
setting, the web page's pos_get and the bottom line), `apps4-hfair` (rows tuned in USB, Area round its five, named
and kept, ESC leaves the radio on the row), `apps4-scanner` (Lock out over two rounds, Speed's three measured, Clear),
`apps4-js8-knob` (1, 5 and 10 Hz steps of the TX offset, `cfg? js8_aside`, Hold), `apps4-psk-dial`, `apps4-jtty-open`,
`txp-ranges-paths` (South Korea's ranges on 7.250 for every way to the air the GUI has without hands, the CW Trainer
too), `txp-oob-said` (27.185's two messages and tx_use), `txp-gcfix5-low-power x6100` (NOT RUN on Xiegu's own base);
rigctl's v/V went into `rigctl`; the five remote and TCI features into `air remote-busy`, `air ext-tune` and
`air ft8-cq`. Their first run's six failures were all the tests': the Scanner's speeds are judged by rank on each
radio (Fast/Normal/Slow: the X6100 0.37/0.49/0.76 s a step, the X6200 0.18/0.24/0.52 s), HF Air's areas count from
All (aero.h: ALL 0, EUR 1 ... LDOC 4, stored +1), JS8's Hold is a row of Settings... (row 4), Weather's bottom line scrolls (pictures until one
reads "asked every"), CW for the out-of-band cwsend is set on both alike, and ft8-cq queues its CQ 4-9 s into a slot
so no slot takes it before TX Call goes off.

**The rest of the coverage report (orch_cov_radio.py, orch_cov_ui.py, orch_cov_look.py, orch_cov_more.py,
2026-11-27).** The features no test covered in the TX, CW, TCI, remote, web, SDR and Sentry areas (orch_cov_radio),
the settings, system and screens (orch_cov_ui), the classic screen's look settings (orch_cov_look) and more
(orch_cov_more: the web Network page's checks, VOL's press, page I's panels, the themes live), each needing nothing
but the two radios, the cable or an RTL-SDR; nothing keyed. Each judges itself: the radios' logs and files, the
remote's state and settings, or a picture of the screen measured against itself (a change against what the screen
moves by itself between two pictures, dim text lifted before tesseract reads it, the pixel font's lookalike digits
taken). TCI's Ask before TX on the classic screen (a No holds for its connection, so each step asks on a new one),
pairing, the control rules, a transverter's limit, B's SDR by band and RDS on the strongest FM station, the GEN
pages, the Sentry's pages read, the TCI SERVER card; a GUI restart (planned) with what it keeps; the display
settings, Hide buttons and Keep knob lines, Knob info, the waterfall's modes, speed, Fixed-mode jumps, 3D look and
VFO line, the S-meter's colours, the 12-hour clock, the pop-ups and the icon menus.

## The tests (1466)

Generated by `python3 orch.py list --md`; regenerate it when a test is added.

| # | test | role | about | what passes |
|---|---|---|---|---|
| 1 | `identity` | both | 10 s | the same GUI and apps on both, neither's A running a routine of its own |
| 2 | `services` | both | 15 s | the ports and pages that must answer, and the two that must not |
| 3 | `web-secrets` | both | 5 s | the HTTPS key, the backups and the remote's sessions refused (403) by the Files page |
| 4 | `caps` | both RX | 120 s | every option probed on both at once (frequencies, modes, filters, IF shift, zoom, steps, AGC, NB, NR): what each takes, the differences mapped for the tests |
| 5 | `bands-all` | both RX | 60 s | every band both radios share (same edges), entered on both at once: same frequency and mode |
| 6 | `sync-bands` | both RX | 40 s | both radios through 10 bands/modes together, each confirmed on both |
| 7 | `usb-steps x6100>x6200` | X6100 TX, X6200 RX | 30 s | USB 14.200: a stepped tone sequence from the X6100 heard in order in the X6200's audio |
| 8 | `usb-steps x6200>x6100` | X6200 TX, X6100 RX | 30 s | USB 14.200: a stepped tone sequence from the X6200 heard in order in the X6100's audio |
| 9 | `lsb-steps x6100>x6200` | X6100 TX, X6200 RX | 30 s | LSB 7.200: the stepped sequence heard |
| 10 | `lsb-steps x6200>x6100` | X6200 TX, X6100 RX | 30 s | LSB 7.200: the stepped sequence heard |
| 11 | `am-steps x6100>x6200` | X6100 TX, X6200 RX | 30 s | AM 29.000: the stepped sequence heard |
| 12 | `am-steps x6200>x6100` | X6200 TX, X6100 RX | 30 s | AM 29.000: the stepped sequence heard |
| 13 | `fm-steps x6100>x6200` | X6100 TX, X6200 RX | 30 s | FM 29.600: the stepped sequence heard |
| 14 | `fm-steps x6200>x6100` | X6200 TX, X6100 RX | 30 s | FM 29.600: the stepped sequence heard |
| 15 | `cw-text x6100>x6200` | X6100 TX, X6200 RX | 30 s | CW 14.040: 'VVV TEST DE Q1TST' keyed at 20 WPM, the other's decoder must print TEST DE Q1TST |
| 16 | `cw-text x6200>x6100` | X6200 TX, X6100 RX | 30 s | CW 14.040: 'VVV TEST DE Q1TST' keyed at 20 WPM, the other's decoder must print TEST DE Q1TST |
| 17 | `cw-quiet` | both RX | 120 s | CW 14.040, nothing sent: both from USB-D to CW three times and a stay in CW, 12 s of the cable's quiet each: neither decoder prints a character (their audio kept for tools/cw_replay) |
| 18 | `cw-noise-tone` | both RX | 90 s | the X6200's CW resonance at another key tone (600 Hz, the remote's kt, put back after): the noise peaks there, as the decoder's colour takes it |
| 19 | `classic-wf3d` | both RX | 90 s | the classic screen's waterfall in 3D (upstream's drawing thread) and 2D on both: lit and moving in each, the GUI's CPU said, the GUI still the same process; the screen and keys put back |
| 20 | `cw-quiet wide` | both RX | 120 s | cw-quiet through a wide CW filter, 100-1300 Hz (the X6200's resonance taken out down to 150 Hz, the X6100's noise rising under 300 Hz): neither decoder prints a character |
| 21 | `cw-noise-shape` | both RX | 70 s | CW 14.040, nothing sent: the receive noise's shape through five CW filters and CW-R on both (over the band's 25th percentile, the decoder's floor): measured, said |
| 22 | `power-steps x6100>x6200` | X6100 TX, X6200 RX | 45 s | USB 14.200: a tone at 0.2, 0.5, 1.0 W; the other's level must rise 4.0 and 3.0 dB (2 dB) |
| 23 | `power-steps x6200>x6100` | X6200 TX, X6100 RX | 45 s | USB 14.200: a tone at 0.2, 0.5, 1.0 W; the other's level must rise 4.0 and 3.0 dB (2 dB) |
| 24 | `power-6m x6100>x6200` | X6100 TX, X6200 RX | 45 s | USB 50.200: a tone at 0.1, 0.3, 1.0 W; the other's level must rise 4.8 and 5.2 dB (2 dB): no floor under 1 W (the factory X6100's 0.8 W at 0.1 W) |
| 25 | `power-6m x6200>x6100` | X6200 TX, X6100 RX | 45 s | USB 50.200: a tone at 0.1, 0.3, 1.0 W; the other's level must rise 4.8 and 5.2 dB (2 dB): no floor under 1 W (the factory X6100's 0.8 W at 0.1 W) |
| 26 | `power-6m-fm x6100>x6200` | X6100 TX, X6200 RX | 45 s | FM 52.525 with no audio: the carrier at 0.1, 0.3, 1.0 W; the other's level must rise 4.8 and 5.2 dB (2 dB), or, from the X6100 (its base's ~1 W floor there, FLOOR_6M), stay alike with the GUI's note of it in the log |
| 27 | `power-6m-fm x6200>x6100` | X6200 TX, X6100 RX | 45 s | FM 52.525 with no audio: the carrier at 0.1, 0.3, 1.0 W; the other's level must rise 4.8 and 5.2 dB (2 dB), or, from the X6100 (its base's ~1 W floor there, FLOOR_6M), stay alike with the GUI's note of it in the log |
| 28 | `power-6m-am x6100>x6200` | X6100 TX, X6200 RX | 45 s | AM 50.400 with no audio: the carrier at 0.1, 0.3, 1.0 W; as power-6m-fm |
| 29 | `power-6m-am x6200>x6100` | X6200 TX, X6100 RX | 45 s | AM 50.400 with no audio: the carrier at 0.1, 0.3, 1.0 W; as power-6m-fm |
| 30 | `ft8-cq x6100>x6200` | X6100 TX, X6200 RX | 40 s | FT8 14.074: a CQ in the next slot, the other must decode exactly the message sent |
| 31 | `ft8-cq x6200>x6100` | X6200 TX, X6100 RX | 40 s | FT8 14.074: a CQ in the next slot, the other must decode exactly the message sent |
| 32 | `psk31-text x6100>x6200` | X6100 TX, X6200 RX | 45 s | PSK31 on the listener's app dial: 'CQ CQ DE Q1TST Q1TST K' sent, decoded with at most 5 % of the characters wrong |
| 33 | `psk31-text x6200>x6100` | X6200 TX, X6100 RX | 45 s | PSK31 on the listener's app dial: 'CQ CQ DE Q1TST Q1TST K' sent, decoded with at most 5 % of the characters wrong |
| 34 | `rtty-text x6100>x6200` | X6100 TX, X6200 RX | 120 s | RTTY made to the listener's own settings: 'RYRY CQ DE Q1TST Q1TST K' sent, decoded with at most 5 % of the characters wrong |
| 35 | `rtty-text x6200>x6100` | X6200 TX, X6100 RX | 120 s | RTTY made to the listener's own settings: 'RYRY CQ DE Q1TST Q1TST K' sent, decoded with at most 5 % of the characters wrong |
| 36 | `wefax-chart x6100>x6200` | X6100 TX, X6200 RX | 60 s | WeFax: 12 s of a half-white, half-black chart; the other's saved fax must show the two halves at least 80 grey levels apart |
| 37 | `wefax-chart x6200>x6100` | X6200 TX, X6100 RX | 60 s | WeFax: 12 s of a half-white, half-black chart; the other's saved fax must show the two halves at least 80 grey levels apart |
| 38 | `tune-carrier x6100>x6200` | X6100 TX, X6200 RX | 25 s | TUNE at 0.1 W: on the air, heard 15 dB up, off by itself 2.5-5 s after the lease's last renewal |
| 39 | `tune-carrier x6200>x6100` | X6200 TX, X6100 RX | 25 s | TUNE at 0.1 W: on the air, heard 15 dB up, off by itself 2.5-5 s after the lease's last renewal |
| 40 | `ft8-qso x6100>x6200` | X6100 TX, X6200 RX | 180 s | FT8: a whole QSO by the apps (Auto), logged on both, one ADIF record each (taken out after) |
| 41 | `ft8-qso x6200>x6100` | X6200 TX, X6100 RX | 180 s | FT8: a whole QSO by the apps (Auto), logged on both, one ADIF record each (taken out after) |
| 42 | `ft8-stop x6100>x6200` | X6100 TX, X6200 RX | 35 s | FT8: ft8 stop 2 s into a CQ takes the sender off the air within 1.5 s (its state's word), not again |
| 43 | `ft8-stop x6200>x6100` | X6200 TX, X6100 RX | 35 s | FT8: ft8 stop 2 s into a CQ takes the sender off the air within 1.5 s (its state's word), not again |
| 44 | `tci-control` | both RX | 20 s | TCI vfo and modulation on both radios' own TCI: each confirmed by its own state, the two alike |
| 45 | `rigctl` | both RX | 25 s | rigctl F/f M/m on both: confirmed by each radio's state, alike; its PTT refused; v/V: VFO A, B, A again |
| 46 | `dial-lock` | both RX | 15 s | the dial lock on both: a set refused with the dial kept; off, the set taken |
| 47 | `remote-security` | both | 15 s | a stranger's token: watch only, its set/PTT/knob/control/TUNE/FT8 each refused |
| 48 | `rx-session-refused` | both | 15 s | the receive-only session's PTT, TUNE and FT8 CQ refused, nothing keyed |
| 49 | `apps-alike` | both RX | 60 s | JS8, Olivia, SSTV, WeFax, NavTex, PSK each opened on both at once: the same dial |
| 50 | `ft8-reply x6100>x6200` | X6100 TX, X6200 RX | 60 s | FT8: a CQ, the other decodes it and replies; the first must decode exactly the reply |
| 51 | `ft8-reply x6200>x6100` | X6200 TX, X6100 RX | 60 s | FT8: a CQ, the other decodes it and replies; the first must decode exactly the reply |
| 52 | `remote-busy x6100` | X6100 TX, X6200 RX | 20 s | while the X6100 is on the air another session cannot take control, the X6200 never keyed |
| 53 | `remote-busy x6200` | X6200 TX, X6100 RX | 20 s | while the X6200 is on the air another session cannot take control, the X6100 never keyed |
| 54 | `band-memory` | both RX | 20 s | each band its own ATT: 20 m on, 15 m off, each back from its memory on both |
| 55 | `cb-channel` | both RX | 15 s | CB 19 as G's channel, then a channel up: 27.205 AM on both |
| 56 | `js8-text x6100>x6200` | X6100 TX, X6200 RX | 90 s | JS8: a directed text, the other's list must show it from the sender with the text exact |
| 57 | `js8-text x6200>x6100` | X6200 TX, X6100 RX | 90 s | JS8: a directed text, the other's list must show it from the sender with the text exact |
| 58 | `sstv-picture x6100>x6200` | X6100 TX, X6200 RX | 60 s | SSTV: a Robot 8 picture (two white quarters, two black) made by the GUI's own encoder; the other's saved picture must show the white quarters 80 grey levels over the black |
| 59 | `sstv-picture x6200>x6100` | X6200 TX, X6100 RX | 60 s | SSTV: a Robot 8 picture (two white quarters, two black) made by the GUI's own encoder; the other's saved picture must show the white quarters 80 grey levels over the black |
| 60 | `olivia-text x6100>x6200` | X6100 TX, X6200 RX | 75 s | Olivia: the sender's app sends a macro 'TEST'; the other's text log must show it in the variant sent |
| 61 | `olivia-text x6200>x6100` | X6200 TX, X6100 RX | 75 s | Olivia: the sender's app sends a macro 'TEST'; the other's text log must show it in the variant sent |
| 62 | `cw-kbd x6100>x6200` | X6100 TX, X6200 RX | 45 s | CW Keyboard 14.040: a stored message 'VVV VVV Q1TST' keyed by the app at 20 WPM; the other's decoder must print Q1TST |
| 63 | `cw-kbd x6200>x6100` | X6200 TX, X6100 RX | 45 s | CW Keyboard 14.040: a stored message 'VVV VVV Q1TST' keyed by the app at 20 WPM; the other's decoder must print Q1TST |
| 64 | `pages-look` | both RX | 90 s | the Sentry's pages A-H on both, photographed together: the Sentry's colours on each, the two alike |
| 65 | `comp-mic x6100` | X6100 TX (its mic), X6200 RX (its speaker plays) | 90 s | Comp through the X6100's mic: the X6200's speaker (at 60) plays loud and soft steps 20 dB apart every 0.15 s, the X6100 keyed with PTT on G at Comp 1:1 and 4:1, its capture of each over (its monitor) read: 4:1 at least 3 dB narrower. On a base without a compressor (Xiegu's factory one: 11-25 none, 16.7 against 16.0 dB): MFK 2:4 without Comp, 'set comp 4' and 'cfg comp 4' refused. The X6200's capture holds no monitor of its over: its Comp is not measured this way |
| 66 | `g-voiceprint x6100>x6200` | X6100 TX (its mic), X6200 RX (its speaker plays) | 45 s | G's voiceprint on the air: the X6200 plays stepped tones on its speaker, the X6100 keyed on G at 0.1 W picks them up on its mic; its voiceprint (two pictures), its own capture and the X6200's receiver must show them |
| 67 | `ext-tune x6100>x6200` | X6100 TX, X6200 RX | 60 s | TUNE for an external tuner from the FT8 app's Ext tune at 0.1 W: a tone at its TX offset in the other's audio, off on the second press, the app and dial kept, off by its time limit |
| 68 | `ext-tune x6200>x6100` | X6200 TX, X6100 RX | 60 s | TUNE for an external tuner from the FT8 app's Ext tune at 0.1 W: a tone at its TX offset in the other's audio, off on the second press, the app and dial kept, off by its time limit |
| 69 | `js8-close-to-g` | both RX | 90 s | JS8 closed back to G on CB 20 AM, five times on both: no GUI dies (the X6200's SIGSEGV of 20:36) |
| 70 | `system-health` | both | 10 s | battery log fresh, clock within 1.5 s, the data partition read-write, on both |
| 71 | `rx-vfo-split` | both RX | 30 s | VFO B and back, split, RIT and XIT at +200/-200/0: each set on both, read back alike |
| 72 | `tci-receiver` | both RX | 30 s | TCI's filter, AGC, RIT, a VFO in capitals and an unknown command on both radios' TCI: each confirmed by the radio's state, the two alike |
| 73 | `rigctl-more` | both RX | 20 s | rigctl's levels, split (its setting refused) and state dump on both, nothing keyed |
| 74 | `remote-apps` | both RX | 20 s | the remote's apps list the same on both (more than ten); WSPR's opening refused on both |
| 75 | `power-cap` | both RX | 15 s | 20 W asked of both: each reads its own top (X6100 10 W, X6200 8 W, 5 W on a battery), nothing keyed, 0.1 W after |
| 76 | `smc-remote` | both RX | 30 s | TX Cal's S-meter Measure from the remote on both: its figures read, a Measure on the noise refused with nothing changed, PRE put a dB off and back, each read back |
| 77 | `web-pages` | both | 120 s | every page and GET API of the web configurator: answered alike on both, none with a server error |
| 78 | `tci-out-of-band x6100` | both RX | 15 s | a TCI audio key from a program on the X6100 on 15.000 MHz, armed: refused, off the air |
| 79 | `tci-out-of-band x6200` | both RX | 15 s | a TCI audio key from a program on the X6200 on 15.000 MHz, armed: refused, off the air |
| 80 | `tci-ask x6100` | both RX | 15 s | a network TCI client's trx on the X6100, armed: asked on its screen, not keyed; the question gone ~20 s after the client leaves |
| 81 | `tci-ask x6200` | both RX | 15 s | a network TCI client's trx on the X6200, armed: asked on its screen, not keyed; the question gone ~20 s after the client leaves |
| 82 | `tci-cw-usb x6100` | both RX | 15 s | CW text through the X6100's TCI in USB, armed: refused, off the air, nobody asked |
| 83 | `tci-cw-usb x6200` | both RX | 15 s | CW text through the X6200's TCI in USB, armed: refused, off the air, nobody asked |
| 84 | `tci-key-cw x6100` | both RX | 15 s | a TCI audio key on the X6100 in CW, armed: refused, off the air |
| 85 | `tci-key-cw x6200` | both RX | 15 s | a TCI audio key on the X6200 in CW, armed: refused, off the air |
| 86 | `tci-answers` | both | 30 s | the 1:1 suite's tci-answers (tci proto) on both radios at once: dds, start/stop and TCI's fixed answers as the code has them, the unsupported CW commands left unanswered |
| 87 | `tci-cw-speed` | both | 30 s | the 1:1 suite's tci-cw-speed (tci proto) on both radios at once: the KEY speed asked (control kept), set (both names echoed, control to TCI), 99 clamped to the radio's top, put back |
| 88 | `tci-rx-sensors` | both | 30 s | the 1:1 suite's tci-rx-sensors (tci proto) on both radios at once: rx_smeter ten a second always, rx_channel_sensors only while enabled |
| 89 | `tci-audio` | both | 30 s | the 1:1 suite's tci-audio (tci proto) on both radios at once: the greeting's audio defaults, 24k int16 mono 512 set and streamed, none after stop |
| 90 | `tci-drive` | both | 30 s | the 1:1 suite's tci-drive (tci drive) on both radios at once: drive read and set lower: the power follows, nothing keyed |
| 91 | `tci-four` | both | 30 s | the 1:1 suite's tci-four (tci guards) on both radios at once: four TCI clients at most, the fifth refused |
| 92 | `tci-origin` | both | 30 s | the 1:1 suite's tci-origin (tci guards) on both radios at once: a page from another site, a rebound name and Pat's mailbox refused; the radio's own page and a program without Origin taken |
| 93 | `panel-greeting` | both | 30 s | the 1:1 suite's panel-greeting (panel) on both radios at once: the remote's hello, keys list and token |
| 94 | `panel-bands-plan` | both | 30 s | the 1:1 suite's panel-bands-plan (panel) on both radios at once: the bands plan as the remote sends it |
| 95 | `panel-view-only` | both | 30 s | the 1:1 suite's panel-view-only (panel) on both radios at once: a view-only session sends nothing |
| 96 | `panel-ping-clock` | both | 30 s | the 1:1 suite's panel-ping-clock (panel) on both radios at once: the link's ping and the clock's answer |
| 97 | `panel-meter` | both | 30 s | the 1:1 suite's panel-meter (panel) on both radios at once: the S-meter and the battery in the remote's state |
| 98 | `panel-kt-cwrise` | both | 30 s | the 1:1 suite's panel-kt-cwrise (panel) on both radios at once: the CW rise time read |
| 99 | `panel-filter-am` | both | 30 s | the 1:1 suite's panel-filter-am (panel) on both radios at once: AM/FM filters as the panel sets them |
| 100 | `panel-refused-set` | both | 30 s | the 1:1 suite's panel-refused-set (panel) on both radios at once: a refused setting reverted on the panel |
| 101 | `panel-play-guard` | both | 30 s | the 1:1 suite's panel-play-guard (panel) on both radios at once: a file play refused where it must be |
| 102 | `panel-wide` | both | 30 s | the 1:1 suite's panel-wide (panel) on both radios at once: the wide spectrum as the remote sends it |
| 103 | `control-needed` | both | 30 s | the 1:1 suite's control-needed (control owner) on both radios at once: a setting without control refused |
| 104 | `control-lost-free` | both | 30 s | the 1:1 suite's control-lost-free (control owner) on both radios at once: control free again when its holder leaves |
| 105 | `screen-stream` | both | 30 s | the 1:1 suite's screen-stream (screen) on both radios at once: the screen's JPEG stream and its quality |
| 106 | `screen-viewers` | both | 30 s | the 1:1 suite's screen-viewers (screen) on both radios at once: the most screen viewers at once |
| 107 | `remote-origin` | both | 30 s | the 1:1 suite's remote-origin (screen) on both radios at once: the remote's WebSocket refuses other sites, takes its own names |
| 108 | `band-cycle` | both | 30 s | the 1:1 suite's band-cycle (core) on both radios at once: the band keys through every band, 60 m included, the untunable skipped |
| 109 | `broadcast-am` | both | 30 s | the 1:1 suite's broadcast-am (core) on both radios at once: the broadcast bands in AM |
| 110 | `tci-refused-answer` | both | 30 s | the 1:1 suite's tci-refused-answer (core) on both radios at once: a TCI tune the radio refuses (an app's hold) answered with what it kept |
| 111 | `knobs` | both | 30 s | the 1:1 suite's knobs (core) on both radios at once: the knobs through the remote tune the radio |
| 112 | `wide-zoom` | both | 30 s | the 1:1 suite's wide-zoom (core) on both radios at once: the X6200's wide zooms |
| 113 | `web-tci` | both | 30 s | the 1:1 suite's web-tci (web guards) on both radios at once: the web TCI page |
| 114 | `web-guards` | both | 30 s | the 1:1 suite's web-guards (web guards) on both radios at once: the web's guarded pages refuse what they must |
| 115 | `funnel-sim` | both | 30 s | the 1:1 suite's funnel-sim (web guards) on both radios at once: a Funnel (internet) connection's limits |
| 116 | `web-https` | both | 30 s | the 1:1 suite's web-https (web more) on both radios at once: HTTPS served with its own certificate |
| 117 | `wss-proxy` | both | 30 s | the 1:1 suite's wss-proxy (web more) on both radios at once: the WebSocket proxy over HTTPS |
| 118 | `ssh-key-checks` | both | 30 s | the 1:1 suite's ssh-key-checks (web more) on both radios at once: the SSH keys page refuses bad keys |
| 119 | `backup-parts` | both | 30 s | the 1:1 suite's backup-parts (web more) on both radios at once: the backup's parts listed |
| 120 | `textlog-page` | both | 30 s | the 1:1 suite's textlog-page (web more) on both radios at once: the text log page |
| 121 | `btcat-bridge` | both RX | 45 s | the 1:1 suite's cover_a btcat-bridge on both radios at once (it puts back what it changes): the Bluetooth CAT bridge on its serial port, its RFCOMM listening |
| 122 | `btcat-power` | both RX | 45 s | the 1:1 suite's cover_a btcat-power on both radios at once (it puts back what it changes): the Bluetooth adapter's power as set |
| 123 | `bt-pairing` | both RX | 45 s | the 1:1 suite's cover_a bt-pairing on both radios at once (it puts back what it changes): the pairing window opened and closed by itself |
| 124 | `backlight` | both RX | 45 s | the 1:1 suite's cover_a backlight on both radios at once (it puts back what it changes): the backlight setting changes the screen's brightness, put back |
| 125 | `screen-off` | both RX | 45 s | the 1:1 suite's cover_a screen-off on both radios at once (it puts back what it changes): the screen off and on again |
| 126 | `screensaver` | both RX | 150 s | the 1:1 suite's cover_a screensaver on both radios at once (it puts back what it changes): the screensaver after its minute, gone at a touch |
| 127 | `themes` | both RX | 45 s | the 1:1 suite's cover_a themes on both radios at once (it puts back what it changes): each theme taken live, 1bit included, put back |
| 128 | `themes-alike` | both RX | 45 s | the 1:1 suite's cover_a themes-alike on both radios at once (it puts back what it changes): the built-in themes drawn alike on the two radios |
| 129 | `zoom-step` | both RX | 45 s | the 1:1 suite's cover_a zoom-step on both radios at once (it puts back what it changes): the zoom kept per mode |
| 130 | `step-zoom` | both RX | 45 s | the 1:1 suite's cover_a step-zoom on both radios at once (it puts back what it changes): the tuning step kept per zoom |
| 131 | `band-plan` | both RX | 45 s | the 1:1 suite's cover_a band-plan on both radios at once (it puts back what it changes): the band plan's segments as set |
| 132 | `own-band` | both RX | 45 s | the 1:1 suite's cover_a own-band on both radios at once (it puts back what it changes): a band of the operator's own on the main screen's plan |
| 133 | `mode-from-plan` | both RX | 45 s | the 1:1 suite's cover_a mode-from-plan on both radios at once (it puts back what it changes): the mode taken from the band plan as the dial moves |
| 134 | `lock-per-band` | both RX | 45 s | the 1:1 suite's cover_a lock-per-band on both radios at once (it puts back what it changes): the dial lock kept per band |
| 135 | `channel-snap` | both RX | 45 s | the 1:1 suite's cover_a channel-snap on both radios at once (it puts back what it changes): a channel band's dial snapped to its channels |
| 136 | `speaker-off` | both RX | 45 s | the 1:1 suite's cover_a speaker-off on both radios at once (it puts back what it changes): the speaker off keeps the audio elsewhere |
| 137 | `line-in` | both RX | 45 s | the 1:1 suite's cover_a line-in on both radios at once (it puts back what it changes): the line in as the audio source |
| 138 | `transverters` | both RX | 45 s | the 1:1 suite's cover_a transverters on both radios at once (it puts back what it changes): a transverter's offsets and its power limit |
| 139 | `tx-shift` | both RX | 45 s | the 1:1 suite's cover_a tx-shift on both radios at once (it puts back what it changes): a TX shift's frequency, and a shift below 0 Hz refused |
| 140 | `tx-outside` | both RX | 45 s | the 1:1 suite's cover_a tx-outside on both radios at once (it puts back what it changes): transmitting outside the ham bands: the switch refuses it while off |
| 141 | `bootvideo` | both RX | 45 s | the 1:1 suite's cover bootvideo on both radios at once: bootvideo |
| 142 | `channels-web` | both RX | 45 s | the 1:1 suite's cover channels-web on both radios at once: channels web |
| 143 | `config-files` | both RX | 45 s | the 1:1 suite's cover config-files on both radios at once: config files |
| 144 | `filter-cw` | both RX | 45 s | the 1:1 suite's cover filter-cw on both radios at once: filters |
| 145 | `filter-wfm` | both RX | 45 s | the 1:1 suite's cover filter-wfm on both radios at once: filters |
| 146 | `ft8-modes-knob` | both RX | 45 s | the 1:1 suite's cover ft8-modes-knob on both radios at once: ft8 more |
| 147 | `gui-cpu` | both RX | 45 s | the 1:1 suite's cover gui-cpu on both radios at once: The GUI's main thread on the Sentry's A against the manual's table, and a Panel connection (no pictures) costing it nothing: up to v0.3.12.47 any connection had the screen copied for the picture encod |
| 148 | `refusals` | both RX | 45 s | the 1:1 suite's cover refusals on both radios at once: refusals |
| 149 | `rigctl-local` | both RX | 45 s | the 1:1 suite's cover rigctl-local on both radios at once: rigctl local |
| 150 | `sessions-mtime` | both RX | 45 s | the 1:1 suite's cover sessions-mtime on both radios at once: sessions mtime |
| 151 | `smartcw-guard` | both RX | 45 s | the 1:1 suite's cover smartcw-guard on both radios at once: smartcw guard |
| 152 | `tci-switches` | both RX | 45 s | the 1:1 suite's cover tci-switches on both radios at once: tci switches |
| 153 | `bt-tci-service` | both RX | 45 s | the 1:1 suite's cover bt-tci-service on both radios at once: tci switches |
| 154 | `walkie-upright` | both RX | 45 s | the 1:1 suite's cover walkie-upright on both radios at once: walkie upright |
| 155 | `web-macros` | both RX | 45 s | the 1:1 suite's cover web-macros on both radios at once: web writes |
| 156 | `web-ssh-keys` | both RX | 45 s | the 1:1 suite's cover web-ssh-keys on both radios at once: web writes |
| 157 | `web-own-name` | both RX | 45 s | the 1:1 suite's cover web-own-name on both radios at once: web writes |
| 158 | `winlink-pat` | both RX | 45 s | the 1:1 suite's cover winlink-pat on both radios at once: winlink pat |
| 159 | `a-band` | both RX | 45 s | the 1:1 suite's cover_b a-band on both radios at once: a band |
| 160 | `a-scan` | both RX | 45 s | the 1:1 suite's cover_b a-scan on both radios at once: a scan |
| 161 | `a-span` | both RX | 45 s | the 1:1 suite's cover_b a-span on both radios at once: a span |
| 162 | `agc-split` | both RX | 45 s | the 1:1 suite's cover_b agc-split on both radios at once: agc split |
| 163 | `band-across` | both RX | 45 s | the 1:1 suite's cover_b band-across on both radios at once: band across |
| 164 | `c-dwell` | both RX | 45 s | the 1:1 suite's cover_b c-dwell on both radios at once: c dwell |
| 165 | `c-empty` | both RX | 45 s | the 1:1 suite's cover_b c-empty on both radios at once: c empty |
| 166 | `c-listen` | both RX | 45 s | the 1:1 suite's cover_b c-listen on both radios at once: c listen |
| 167 | `close-rtty` | both RX | 45 s | the 1:1 suite's cover_b close-rtty on both radios at once: The remote's close closes the RTTY panel (the one app with no window): opened (E's types, as open_app does), the state's app RTTY, then "close": none within 3 s |
| 168 | `d-e-rule` | both RX | 45 s | the 1:1 suite's cover_b d-e-rule on both radios at once: d e rule |
| 169 | `d-scan-listen` | both RX | 45 s | the 1:1 suite's cover_b d-scan-listen on both radios at once: d scan listen |
| 170 | `d-sweep-mark` | both RX | 45 s | the 1:1 suite's cover_b d-sweep-mark on both radios at once: d sweep mark |
| 171 | `df-keys` | both RX | 45 s | the 1:1 suite's cover_b df-keys on both radios at once: df keys |
| 172 | `df-source` | both RX | 45 s | the 1:1 suite's cover_b df-source on both radios at once: df source |
| 173 | `df-targets` | both RX | 45 s | the 1:1 suite's cover_b df-targets on both radios at once: df targets |
| 174 | `df-tune` | both RX | 45 s | the 1:1 suite's cover_b df-tune on both radios at once: df tune |
| 175 | `e-emergency` | both RX | 45 s | the 1:1 suite's cover_b e-emergency on both radios at once: e emergency |
| 176 | `e-scan-sel` | both RX | 45 s | the 1:1 suite's cover_b e-scan-sel on both radios at once: e scan sel |
| 177 | `f-classic` | both RX | 45 s | the 1:1 suite's cover_b f-classic on both radios at once: f classic |
| 178 | `f-go` | both RX | 45 s | the 1:1 suite's cover_b f-go on both radios at once: f go |
| 179 | `f-open` | both RX | 45 s | the 1:1 suite's cover_b f-open on both radios at once: f open |
| 180 | `f-shell` | both RX | 45 s | the 1:1 suite's cover_b f-shell on both radios at once: f shell |
| 181 | `f-tribal` | both RX | 45 s | the 1:1 suite's cover_b f-tribal on both radios at once: f tribal |
| 182 | `fst` | both RX | 45 s | the 1:1 suite's cover_b fst on both radios at once: fst |
| 183 | `g-3d` | both RX | 45 s | the 1:1 suite's cover_b g-3d on both radios at once: g 3d |
| 184 | `g-list` | both RX | 45 s | the 1:1 suite's cover_b g-list on both radios at once: G's F4 CH LIST on CB: the MFK two down the list and its push tune CB 21 from CB 19 and close the list (the dial moves no more with the MFK: off the list it goes group to group, so a third click would  |
| 185 | `g-own` | both RX | 45 s | the 1:1 suite's cover_b g-own on both radios at once: G opens on its own channel and gives A's dial back as it is left; a channel tuned on G is G's own, a band's dial is not; the remote's wch says it and "set wch" sets the memory alone (a frequency the r |
| 186 | `gen-help` | both RX | 45 s | the 1:1 suite's cover_b gen-help on both radios at once: gen help |
| 187 | `home` | both RX | 45 s | the 1:1 suite's cover_b home on both radios at once: home |
| 188 | `key-actions` | both RX | 45 s | the 1:1 suite's cover_b key-actions on both radios at once: key actions |
| 189 | `keys` | both RX | 45 s | the 1:1 suite's cover_b keys on both radios at once: keys |
| 190 | `knob-bind` | both RX | 45 s | the 1:1 suite's cover_b knob-bind on both radios at once: knob bind |
| 191 | `listen` | both RX | 45 s | the 1:1 suite's cover_b listen on both radios at once: listen |
| 192 | `manual` | both RX | 45 s | the 1:1 suite's cover_b manual on both radios at once: manual |
| 193 | `page-key-hold` | both RX | 45 s | the 1:1 suite's cover_b page-key-hold on both radios at once: page key hold |
| 194 | `pool` | both RX | 45 s | the 1:1 suite's cover_b pool on both radios at once: pool |
| 195 | `scancfg-astep` | both RX | 45 s | the 1:1 suite's cover_b scancfg-astep on both radios at once: scancfg astep |
| 196 | `scancfg-chans` | both RX | 45 s | the 1:1 suite's cover_b scancfg-chans on both radios at once: scancfg chans |
| 197 | `scancfg-open` | both RX | 45 s | the 1:1 suite's cover_b scancfg-open on both radios at once: scancfg open |
| 198 | `scancfg-rec` | both RX | 45 s | the 1:1 suite's cover_b scancfg-rec on both radios at once: scancfg rec |
| 199 | `scancfg-step` | both RX | 45 s | the 1:1 suite's cover_b scancfg-step on both radios at once: scancfg step |
| 200 | `scancfg-style` | both RX | 45 s | the 1:1 suite's cover_b scancfg-style on both radios at once: scancfg style |
| 201 | `scancfg-sweep` | both RX | 45 s | the 1:1 suite's cover_b scancfg-sweep on both radios at once: scancfg sweep |
| 202 | `tune-power-remote` | both RX | 45 s | the 1:1 suite's cover_b tune-power-remote on both radios at once: The remote's tpwr: TUNE's own power read and set, saved in the settings database as Settings does (tenths: 0.2 W is "2"), "set tpwr 0" clamped to 0.1 W; nothing keyed |
| 203 | `user-page` | both RX | 45 s | the 1:1 suite's cover_b user-page on both radios at once: user page |
| 204 | `value-buttons` | both RX | 45 s | the 1:1 suite's cover_b value-buttons on both radios at once: value buttons |
| 205 | `vol-knob` | both RX | 45 s | the 1:1 suite's cover_b vol-knob on both radios at once: vol knob |
| 206 | `walk` | both RX | 45 s | the 1:1 suite's cover_b walk on both radios at once: walk |
| 207 | `x6100-keys` | both RX | 45 s | the 1:1 suite's cover_b x6100-keys on both radios at once: x6100 keys |
| 208 | `air smeter-front-end` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a smeter-front-end over the air, run whole: smeter-front-end |
| 209 | `air readings-zero` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a readings-zero over the air, run whole: readings-zero |
| 210 | `air band-edges` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a band-edges over the air, run whole: band-edges |
| 211 | `air keys-with-ptt` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a keys-with-ptt over the air, run whole: keys-with-ptt |
| 212 | `air armed-ptt-a` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a armed-ptt-a over the air, run whole: armed-ptt-a |
| 213 | `air smeter-am` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a smeter-am over the air, run whole: smeter-am |
| 214 | `air comp` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a comp over the air, run whole: comp |
| 215 | `air split` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a split over the air, run whole: split |
| 216 | `air split-cw` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a split-cw over the air, run whole: split-cw |
| 217 | `air cw-alc` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a cw-alc over the air, run whole: cw-alc |
| 218 | `air qsy-out` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a qsy-out over the air, run whole: qsy-out |
| 219 | `air tune` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a tune over the air, run whole: tune |
| 220 | `air tune-power` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a tune-power over the air, run whole: tune-power |
| 221 | `air tune-app` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a tune-app over the air, run whole: tune-app |
| 222 | `air tune-key` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a tune-key over the air, run whole: tune-key |
| 223 | `air text-log` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a text-log over the air, run whole: text-log |
| 224 | `air codec-clock` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a codec-clock over the air, run whole: codec-clock |
| 225 | `air power-loop` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a power-loop over the air, run whole: path-tx-power-loop-bursts (tx-x6100-gcfix5-pause-hold from an X6100 on gcfix4/5, at 0.1 and 1 W): tones.py --bursts as a child, each way: every burst after its pause within 1 dB of its steady level (overshoot and dip); o |
| 226 | `air ft8-tx` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_a ft8-tx over the air, run whole: ft8-tx |
| 227 | `air cw-copy` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b cw-copy over the air, run whole: cw-copy |
| 228 | `air cw-carrier` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b cw-carrier over the air, run whole: cw-carrier |
| 229 | `air cw-kbd` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b cw-kbd over the air, run whole: cw-kbd |
| 230 | `air rtty` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b rtty over the air, run whole: rtty |
| 231 | `air psk` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b psk over the air, run whole: psk |
| 232 | `air jtty` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b jtty over the air, run whole: jtty |
| 233 | `air olivia` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b olivia over the air, run whole: olivia |
| 234 | `air wefax-cont` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b wefax-cont over the air, run whole: wefax-cont |
| 235 | `air wefax-auto` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b wefax-auto over the air, run whole: wefax-auto |
| 236 | `air ft8-multistream` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b ft8-multistream over the air, run whole: ft8-multistream |
| 237 | `air ft8-qso` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b ft8-qso over the air, run whole: ft8-qso |
| 238 | `air ft8-hold` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b ft8-hold over the air, run whole: ft8-hold |
| 239 | `air ft8-late` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b ft8-late over the air, run whole: ft8-late |
| 240 | `air js8` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_b js8 over the air, run whole: js8 |
| 241 | `air tci-mic` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c tci-mic over the air, run whole: tci-mic |
| 242 | `air tci-audio` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c tci-audio over the air, run whole: tci-audio |
| 243 | `air remote-busy` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c remote-busy over the air, run whole: remote-busy |
| 244 | `air tci-cw` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c tci-cw over the air, run whole: tci-cw |
| 245 | `air tci-level` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c tci-level over the air, run whole: tci-level |
| 246 | `air tci-ask` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c tci-ask over the air, run whole: tci-ask |
| 247 | `air ext-tune` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c ext-tune over the air, run whole: ext-tune |
| 248 | `air ft8-cq` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c ft8-cq over the air, run whole: ft8-cq |
| 249 | `air sentry-lock` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c sentry-lock over the air, run whole: sentry-lock |
| 250 | `air g-moni` | both ways (each direction: one sends 0.1 W, the other listens) | 120 s | the 1:1 suite's air_c g-moni over the air, run whole: g-moni |
| 251 | `air paths bands` | both ways | 600 s | an over on every band both radios share, 160 to 6 m, each way: heard, the receiver's level per band (suite_more band_proofs) |
| 252 | `air paths walkie` | both ways | 400 s | the walkie in AM and FM on 20 m and 10 m FM, each way (bench.py radios-walkie) |
| 253 | `air paths cw` | both ways | 180 s | CW text through TCI each way ('VVV TEST DE <test call>'): the listener's decoder copies the words (suite_more cw_over) |
| 254 | `air paths if-shift` | X6200 TX, X6100 RX | 160 s | the X6100's IF shift at +-2000 Hz in USB, then in USB-D: the tone's pitch kept, the base 2.1 kHz the other way (ifshift.py) |
| 255 | `system-checks` | both | 60 s | each radio read over SSH, nothing changed: battery log and model, data partition, settings' good copy, password logins refused, Tailscale, logs, start trace, services and ports, CPU, temperature, GPU, sessions file, update state, ADIF header, libft8, clock; the same version on both |
| 256 | `image x6100` | X6100 TX, X6200 RX (1500 Hz below, declared) | 120 s | the X6100's opposite-sideband image and carrier leak on 20, 17, 15, 12 and 10 m at 0.1 W: each image -35 dBc or lower (its 15 m shifts, 11-22); the carrier leak said |
| 257 | `image x6200` | X6200 TX, X6100 RX (1500 Hz below, declared) | 120 s | the X6200's image and carrier leak, as image x6100 |
| 258 | `spurs x6200` | X6200 TX, X6100 RX | 90 s | what comes with the X6200's clean 1500 Hz tone in the X6100's audio (USB-D, the FT8 dial), the X6100's AGC on and off, the tone at 0.3 and 0.9 of full scale: nothing 156.25 Hz either side over -30 dBc (the X6100's FT8 app decoded the X6200's answers 156 Hz off, 11-23 to 11-25) |
| 259 | `skirt x6200 levels` | X6200 TX, X6100 RX | 200 s | the X6200's skirt at 0.1 W over SKIRT_OVERS alike TCI overs (a tone at 0.3 of full scale; the levels' sweep could not reach the base, its TCI holding the drive): each over's power 100-155 Hz off the tone per 55 Hz at most SKIRT_MAX_DBC, or within the base's own phase-wander bursts (BASE_SKIRT: now and then an over -31 to -46 dBc, the rest -55, 11-25 to 12-05) |
| 260 | `skirt x6100 levels` | X6100 TX, X6200 RX | 200 s | the same the other way: the X6100's tone in the X6200's audio over SKIRT_OVERS alike overs, each over's skirt and its bursts at most SKIRT_MAX_DBC or the X6100 base's own (BASE_SKIRT: its power loop's +61 Hz sideband under 1 W, -34 to -36 dBc) |
| 261 | `spurs x6100` | X6100 TX, X6200 RX | 90 s | the same the other way: the X6100's tone in the X6200's audio |
| 262 | `tci-tail x6200` | X6200 TX, X6100 RX | 90 s | a TCI over's end on the air: the X6200's TCI plays 2 s of 1000 Hz and unkeys at once (WSJT-X's way), the X6100 must hear all of it; then with 1.5 s of silence after it (the owner's ask, 11-24: the X6200 dropped 1.2-1.4 s, the X6100 0.3-0.5 s, and the bench pads 0.8 s) |
| 263 | `tci-tail x6100` | X6100 TX, X6200 RX | 90 s | the same the other way: the X6100's TCI over in the X6200's audio |
| 264 | `tci-row x6100` | X6100 TX, X6200 RX | 330 s | six TCI overs in a row from the X6100, 10 s of 1000 Hz 8 s apart, each judged by its base's own TX flag (the remote's btx) and the X6200's audio; then two with its base in play mode (the bench's silent file on its speaker, as the Sentry's stick there). 11-26 wefax-auto: its base went on the air for the first over and stayed on receive for five, the modem bit set (its TCI now ends such a start in 1.5 s and logs why) |
| 265 | `tci-row x6200` | X6200 TX, X6100 RX | 330 s | the same from the X6200 into the X6100 |
| 266 | `tci-rtl-quiet x6200` | X6200 TX, X6100 RX | 160 s | TCI tone overs from the X6200 with its own receiver on the speaker, with the bench's silent file there (play mode alone), and with the Sentry playing B's SDR (an FM station) there: all on the air, the X6100 hearing nothing more off the tone in the last than in play mode alone (the codec's audio is the transmitter's in a modem over); each over's audio kept |
| 267 | `tci-rtl-quiet x6100` | X6100 TX, X6200 RX | 160 s | the same from the X6100 into the X6200 (its base dropped modem overs in play mode, tci-row 11-27) |
| 268 | `ft8-copies x6200` | X6200 TX, X6100 RX | 210 s | the X6200's FT8 app's CQs from TX Hz 1325 (no VFO move), 1500 and 2000 at 0.1 W in the X6100's audio, then the same message through its TCI: the power 156.25 Hz either side -40 dBc at most and no more than 6 dB over TCI's (till 11-26 -25 to -31 dBc, TCI -55: the app played one level at any power and the base took it down to its setting) |
| 269 | `ft8-copies x6200 1w` | X6200 TX at 1 W, X6100 RX | 150 s | the X6200's FT8 CQ from 1500 Hz at 1 W, then through its TCI: as ft8-copies x6200 (-44 dBc on 11-25) |
| 270 | `ft8-copies x6200 tci` | X6200 TX, X6100 RX | 90 s | the same FT8 message through the X6200's TCI (made here): whether its skirt is the FT8 waveform through its base or the app's way out (said) |
| 271 | `ft8-copies x6200 tci app` | X6200 TX, X6100 RX | 120 s | ft8-copies x6200 tci with its FT8 app open meanwhile: whether the app's waterfall, decoder and capture are what disturb its audio (said) |
| 272 | `ft8-copies x6100` | X6100 TX at 1 W, X6200 RX | 210 s | the same the other way at 1 W: the X6100's FT8 app's CQs, then through its TCI, in the X6200's audio (at 0.1 W the X6200's floor, -33 dBc through the cable, hides -40: LOOK 11-26) |
| 273 | `cw-timing x6100` | X6100 TX, X6200 RX | 90 s | the X6100's CW keyer as it reaches the air: PARIS x4 at 20 WPM through its TCI, read element by element in the X6200's audio: none merged or lost, each mark and gap within 25 ms of its kind (11-25: its gaps cut short by a signal, its base's key-up late) |
| 274 | `cw-timing x6200` | X6200 TX, X6100 RX | 90 s | the same the other way: the X6200's keyer in the X6100's audio |
| 275 | `cw-timing x6100 1w` | X6100 TX at 1 W, X6200 RX | 90 s | the X6100's keyer at 1 W: whether its base's late key-ups at 0.1 W are its power loop that low |
| 276 | `ambe-vocoder` | both RX | 150 s | each radio's AMBE chip through its SDR daemon: the parity field asked for, the speech through each chip at DMR's and D-STAR's rates and the other's frames, libmbe-dvsi alike with the parity field off, P25 full rate only on a chip with the P25 option |
| 277 | `dv-dmr` | both RX | 70 s | a DMR call of the test speech replayed into each radio's SDR daemon: TG 3100 from 3112345 shown, its voice through the radio's own AMBE chip like the speech (r >= 0.9) |
| 278 | `dv-dmr-noparity` | both RX | 60 s | the DMR call again with both chips' parity field off: the test daemon reads the chip's answers whole through B's daemon's port; the field on again after |
| 279 | `dv-dstar` | both RX | 60 s | a D-STAR call of the test speech: CQCQCQ from N0CALL shown, its voice heard (r >= 0.4) |
| 280 | `dv-ysf` | both RX | 60 s | a YSF call of the test speech: CQCQCQ from N0CALL shown, its voice heard (r >= 0.7) |
| 281 | `dv-nxdn` | both RX | 60 s | an NXDN48 call of the test speech: TG 100 from 1234 shown, its voice heard (r >= 0.85) |
| 282 | `dv-p25` | both RX | 60 s | a P25 phase 1 call (1 kHz IMBE frames): TG 4321 from 1234567 shown; the tone heard where the chip has DVSI's P25 option, silence where it has not |
| 283 | `tci-audio-rate` | both RX | 15 s | each radio's TCI receiver audio at 97-103 % of real time |
| 284 | `tci-takes-control` | both RX | 20 s | a TCI client's set takes control (ctl tci) on both; gone, control back |
| 285 | `rx-settings` | both RX | 40 s | PRE, ATT, AGC, NB, NR, squelch, RF gain: each set on both, read back alike |
| 286 | `ptt-lease x6100` | X6100 TX, X6200 RX | 20 s | one PTT never renewed: off the air by itself within 4 s |
| 287 | `ptt-lease x6200` | X6200 TX, X6100 RX | 20 s | one PTT never renewed: off the air by itself within 4 s |
| 288 | `ptt-locked x6100` | both RX | 12 s | the X6100's PTT with its transmitter locked: stays off the air |
| 289 | `ptt-locked x6200` | both RX | 12 s | the X6200's PTT with its transmitter locked: stays off the air |
| 290 | `ptt-out-of-band x6100` | both RX | 12 s | the X6100 armed on 15.000 MHz (WWV, no amateur band): PTT refused |
| 291 | `ptt-out-of-band x6200` | both RX | 12 s | the X6200 armed on 15.000 MHz (WWV, no amateur band): PTT refused |
| 292 | `nifog` | both RX | 90 s | F > NIFOG on both: F2 opens it, the MFK, F3 and the VFO move through its pages, F2 closes; /nifog, CISA's PDF and a page's PNG served |
| 293 | `nifog-list` | both RX | 30 s | F's list: NIFOG its row 11 (s.sys, fsel) |
| 294 | `nifog-open-close` | both RX | 60 s | F2 and the push open and close NIFOG, page A closes it |
| 295 | `nifog-drawn` | both RX | 120 s | pages 30 and 68 drawn after G: centred, across, the theme's colours; the log |
| 296 | `nifog-caption` | both RX | 120 s | the caption on pages 1, 4, 38, 68 as the contents say |
| 297 | `nifog-mfk` | both RX | 120 s | the MFK a page on and back, between 1 and 192 |
| 298 | `nifog-vfo` | both RX | 120 s | the VFO 24 px a click, over the page's ends; no tuning |
| 299 | `nifog-sections` | both RX | 90 s | F1 and F3 by section from page 40 |
| 300 | `nifog-contents` | both RX | 90 s | F4 the contents from page 68 |
| 301 | `nifog-chapter` | both RX | 150 s | F5 by chapter, from the last to the cover |
| 302 | `nifog-legend-keys` | both RX | 40 s | NIFOG's legend and F keys while open |
| 303 | `nifog-url` | both RX | 40 s | the line under the page: the radio's name and address |
| 304 | `nifog-reopen` | both RX | 90 s | opened again on the page and scroll left, drawn |
| 305 | `nifog-sentry-closed` | both RX | 60 s | the Sentry closed under NIFOG: F's list again, NIFOG draws |
| 306 | `nifog-files` | both RX | 60 s | /usr/share/x6100/nifog: the PDF, the contents, 192 PNGs |
| 307 | `web-nifog-pdf` | both RX | 120 s | /nifog.pdf inline, saved, a Range |
| 308 | `web-nifog-pages` | both RX | 300 s | every page's PNG as the radio's file; 404 past the ends |
| 309 | `web-nifog-viewer` | both RX | 90 s | the /nifog viewer in headless Chromium |
| 310 | `web-nifog-menu` | both RX | 20 s | NIFOG in the web menu and on General |
| 311 | `cw-dec-snr x6100>x6200` | X6100 TX, X6200 RX | 90 s | Dec SNR 5 copies a weak signal, 30 misses it, 5 again copies |
| 312 | `cw-dec-snr x6200>x6100` | X6200 TX, X6100 RX | 90 s | Dec SNR 5 copies a weak signal, 30 misses it, 5 again copies |
| 313 | `cw-parse x6100>x6200` | X6100 TX, X6200 RX | 60 s | run-together CW printed split with Parse on, run together off |
| 314 | `cw-parse x6200>x6100` | X6200 TX, X6100 RX | 60 s | run-together CW printed split with Parse on, run together off |
| 315 | `cw-zap x6100>x6200` | X6100 TX, X6200 RX | 90 s | 200 Hz off, ZAP tunes onto the station within 10 Hz, in CW and CW-R |
| 316 | `cw-zap x6200>x6100` | X6200 TX, X6100 RX | 90 s | 200 Hz off, ZAP tunes onto the station within 10 Hz, in CW and CW-R |
| 317 | `cw-tuner x6100>x6200` | X6100 TX, X6200 RX | 70 s | the tuning bars 30 Hz off in CW and CW-R: on the station's side, within a bar of the tone heard (cw_tune_hz); pictures |
| 318 | `cw-tuner x6200>x6100` | X6200 TX, X6100 RX | 70 s | the tuning bars 30 Hz off in CW and CW-R: on the station's side, within a bar of the tone heard (cw_tune_hz); pictures |
| 319 | `cw-key-train x6100>x6200` | X6100 TX, X6200 RX | 60 s | KEY Train: TCI CW at 0 W, nothing heard; Train off: decoded |
| 320 | `cw-key-train x6200>x6100` | X6200 TX, X6100 RX | 60 s | KEY Train: TCI CW at 0 W, nothing heard; Train off: decoded |
| 321 | `cw-own-carrier x6100>x6200` | X6100 TX, X6200 RX | 50 s | the sender's TX meters and ALC; its classic screen on the air (picture) |
| 322 | `cw-own-carrier x6200>x6100` | X6200 TX, X6100 RX | 50 s | the sender's TX meters and ALC; its classic screen on the air (picture) |
| 323 | `cw-own-decode x6100>x6200` | X6100 TX, X6200 RX | 40 s | KEY Train, 25 WPM: the sender's TCI CW 'VVV TEST' read back by its own CW decoder from the first word, at the bench's VOL; its own audio of it kept |
| 324 | `cw-own-decode x6200>x6100` | X6200 TX, X6100 RX | 40 s | KEY Train, 25 WPM: the sender's TCI CW 'VVV TEST' read back by its own CW decoder from the first word, at the bench's VOL; its own audio of it kept |
| 325 | `cw-log-qso x6100>x6200` | X6100 TX, X6200 RX | 70 s | the decoder's confirmed call logged by Log QSO (CW 1:2) |
| 326 | `cw-log-qso x6200>x6100` | X6200 TX, X6100 RX | 70 s | the decoder's confirmed call logged by Log QSO (CW 1:2) |
| 327 | `cw-msg x6100>x6200` | X6100 TX, X6200 RX | 60 s | MSG > CW 'TEST {CALL} TEST': decoded with the call, one over through the gaps |
| 328 | `cw-msg x6200>x6100` | X6200 TX, X6100 RX | 60 s | MSG > CW 'TEST {CALL} TEST': decoded with the call, one over through the gaps |
| 329 | `cw-his x6100>x6200` | X6100 TX, X6200 RX | 80 s | {HIS}: the call the decoder confirmed sent back |
| 330 | `cw-his x6200>x6100` | X6200 TX, X6100 RX | 80 s | {HIS}: the call the decoder confirmed sent back |
| 331 | `cw-beacon x6100>x6200` | X6100 TX, X6200 RX | 90 s | the beacon: 10 s pause, Until 2 sends, then 'Beacon over: 2 sends' |
| 332 | `cw-beacon x6200>x6100` | X6200 TX, X6100 RX | 90 s | the beacon: 10 s pause, Until 2 sends, then 'Beacon over: 2 sends' |
| 333 | `cw-beacon-stops x6100>x6200` | X6100 TX, X6200 RX | 70 s | a beacon stopped in its pause by rigctl's T 1 / T 0 |
| 334 | `cw-beacon-stops x6200>x6100` | X6200 TX, X6100 RX | 70 s | a beacon stopped in its pause by rigctl's T 1 / T 0 |
| 335 | `qrss3 x6100>x6200` | X6100 TX, X6200 RX | 70 s | QRSS3 on 30 m: a 3 s dot on 10.140050; retuned mid-send: stopped |
| 336 | `qrss3 x6200>x6100` | X6200 TX, X6100 RX | 70 s | QRSS3 on 30 m: a 3 s dot on 10.140050; retuned mid-send: stopped |
| 337 | `cwkbd-live x6100>x6200` | X6100 TX, X6200 RX | 60 s | CW Keyboard's on-screen keyboard with Live: each key keyed at once |
| 338 | `cwkbd-live x6200>x6100` | X6200 TX, X6100 RX | 60 s | CW Keyboard's on-screen keyboard with Live: each key keyed at once |
| 339 | `bands-beacon x6100>x6200` | X6100 TX, X6200 RX | 90 s | the Bands app's Test beacon: two presses, decoded, back; ESC: nothing |
| 340 | `bands-beacon x6200>x6100` | X6200 TX, X6100 RX | 90 s | the Bands app's Test beacon: two presses, decoded, back; ESC: nothing |
| 341 | `field-beacon x6100>x6200` | X6100 TX, X6200 RX | 120 s | Field Ops' Test beacon: decoded; a third press stops it at once |
| 342 | `field-beacon x6200>x6100` | X6200 TX, X6100 RX | 120 s | Field Ops' Test beacon: decoded; a third press stops it at once |
| 343 | `field-cq x6100>x6200` | X6100 TX, X6200 RX | 90 s | Field Ops' CQ in a SOTA activation: decoded, CQ again stops it; SSB's voice CQ |
| 344 | `field-cq x6200>x6100` | X6200 TX, X6100 RX | 90 s | Field Ops' CQ in a SOTA activation: decoded, CQ again stops it; SSB's voice CQ |
| 345 | `prop-beacon x6100>x6200` | X6100 TX, X6200 RX | 75 s | Propagation's Beacons on 20 m score a carrier in a beacon's slot |
| 346 | `prop-beacon x6200>x6100` | X6200 TX, X6100 RX | 75 s | Propagation's Beacons on 20 m score a carrier in a beacon's slot |
| 347 | `scanner x6100>x6200` | X6100 TX, X6200 RX | 120 s | the Scanner stops on a carrier and goes on after Hang; frozen while keyed |
| 348 | `scanner x6200>x6100` | X6200 TX, X6100 RX | 120 s | the Scanner stops on a carrier and goes on after Hang; frozen while keyed |
| 349 | `ft8-cq-grid x6100>x6200` | X6100 TX, X6200 RX | 120 s | FT8 CQ: the 4-character square, none from 2, the POTA modifier |
| 350 | `ft8-cq-grid x6200>x6100` | X6200 TX, X6100 RX | 120 s | FT8 CQ: the 4-character square, none from 2, the POTA modifier |
| 351 | `ft8-retries x6100>x6200` | X6100 TX, X6200 RX | 150 s | an unanswered reply sent Retries (3) times, then dropped |
| 352 | `ft8-retries x6200>x6100` | X6200 TX, X6100 RX | 150 s | an unanswered reply sent Retries (3) times, then dropped |
| 353 | `ft8-auto-off x6100>x6200` | X6100 TX, X6200 RX | 120 s | Auto off: nothing moves on until the press |
| 354 | `ft8-auto-off x6200>x6100` | X6200 TX, X6100 RX | 120 s | Auto off: nothing moves on until the press |
| 355 | `ft8-compound x6100>x6200` | X6100 TX, X6200 RX | 90 s | a compound call's CQ; a call too long refused |
| 356 | `ft8-compound x6200>x6100` | X6200 TX, X6100 RX | 90 s | a compound call's CQ; a call too long refused |
| 357 | `ft8-list-look x6100>x6200` | X6100 TX, X6200 RX | 120 s | the list's distance in km and miles, the For you rows and Show held |
| 358 | `ft8-list-look x6200>x6100` | X6200 TX, X6100 RX | 120 s | the list's distance in km and miles, the For you rows and Show held |
| 359 | `ft8-hound x6100>x6200` | X6100 TX, X6200 RX | 90 s | Hound calls a Fox at 1000 Hz or more |
| 360 | `ft8-hound x6200>x6100` | X6200 TX, X6100 RX | 90 s | Hound calls a Fox at 1000 Hz or more |
| 361 | `js8-speed x6100>x6200` | X6100 TX, X6200 RX | 120 s | Turbo heard with All speeds, not with My speed |
| 362 | `js8-speed x6200>x6100` | X6200 TX, X6100 RX | 120 s | Turbo heard with All speeds, not with My speed |
| 363 | `js8-groups x6100>x6200` | X6100 TX, X6200 RX | 120 s | @X6100 and @GSTFLASH shown, never answered |
| 364 | `js8-groups x6200>x6100` | X6200 TX, X6100 RX | 120 s | @X6100 and @GSTFLASH shown, never answered |
| 365 | `ghostnet x6100>x6200` | X6100 TX, X6200 RX | 150 s | @GHOSTNET SNR? answered (AUTO); @GHOSTNET TEST logged |
| 366 | `ghostnet x6200>x6100` | X6200 TX, X6100 RX | 150 s | @GHOSTNET SNR? answered (AUTO); @GHOSTNET TEST logged |
| 367 | `js8-look x6100>x6200` | X6100 TX, X6200 RX | 180 s | JS8's alert word, a two-way QSO's log popup at 73, Save, the ADIF |
| 368 | `js8-look x6200>x6100` | X6200 TX, X6100 RX | 180 s | JS8's alert word, a two-way QSO's log popup at 73, Save, the ADIF |
| 369 | `sstv-rx x6100>x6200` | X6100 TX, X6200 RX | 90 s | Manual RX Robot 8: picture and _dn with Denoise, one without |
| 370 | `sstv-rx x6200>x6100` | X6200 TX, X6100 RX | 90 s | Manual RX Robot 8: picture and _dn with Denoise, one without |
| 371 | `sstv-image-only x6100>x6200` | X6100 TX, X6200 RX | 90 s | TX IMAGE ONLY then REPEAT LAST TX: two pictures alike |
| 372 | `sstv-image-only x6200>x6100` | X6200 TX, X6100 RX | 90 s | TX IMAGE ONLY then REPEAT LAST TX: two pictures alike |
| 373 | `sstv-halt-hold x6100>x6200` | X6100 TX, X6200 RX | 60 s | knob and BAND_UP held off during TX; Halt TX at once |
| 374 | `sstv-halt-hold x6200>x6100` | X6200 TX, X6100 RX | 60 s | knob and BAND_UP held off during TX; Halt TX at once |
| 375 | `wefax-look x6100>x6200` | X6100 TX, X6200 RX | 60 s | the saved PNG black on white, the screen's fax inverted (Tilt: tools/wefax_plan) |
| 376 | `wefax-look x6200>x6100` | X6200 TX, X6100 RX | 60 s | the saved PNG black on white, the screen's fax inverted (Tilt: tools/wefax_plan) |
| 377 | `psk-look x6100>x6200` | X6100 TX, X6200 RX | 90 s | PSK31: the status's audio and quality, the DX call from 'DE <call>' |
| 378 | `psk-look x6200>x6100` | X6200 TX, X6100 RX | 90 s | PSK31: the status's audio and quality, the DX call from 'DE <call>' |
| 379 | `transverter x6100>x6200` | X6100 TX, X6200 RX | 70 s | the transverter's 0.1 W limit at PWR 1 W; ATU refused there |
| 380 | `transverter x6200>x6100` | X6200 TX, X6100 RX | 70 s | the transverter's 0.1 W limit at PWR 1 W; ATU refused there |
| 381 | `zero-power x6100>x6200` | X6100 TX, X6200 RX | 60 s | Line-in 0 still sends: no false 'TX 0 W' (the warning: tools/txlevel) |
| 382 | `zero-power x6200>x6100` | X6200 TX, X6100 RX | 60 s | Line-in 0 still sends: no false 'TX 0 W' (the warning: tools/txlevel) |
| 383 | `agc-knee x6100>x6200` | X6100 TX, X6200 RX | 120 s | the AGC Knee changes the audio over 0.1/0.3/1 W; where the base ignores them (the X6200's, Xiegu's own X6100 base), Knee and Slope offered nowhere |
| 384 | `agc-knee x6200>x6100` | X6200 TX, X6100 RX | 120 s | the AGC Knee changes the audio over 0.1/0.3/1 W; where the base ignores them (the X6200's, Xiegu's own X6100 base), Knee and Slope offered nowhere |
| 385 | `walkie x6100>x6200` | X6100 TX, X6200 RX | 70 s | Walkie Talkie mode's PTT with the walkie mic at 0.1 W, the mic back after |
| 386 | `walkie x6200>x6100` | X6200 TX, X6100 RX | 70 s | Walkie Talkie mode's PTT with the walkie mic at 0.1 W, the mic back after |
| 387 | `g-lamp x6100>x6200` | X6100 TX, X6200 RX | 45 s | G's lamps on the air and after, judged on their words in the state |
| 388 | `g-lamp x6200>x6100` | X6200 TX, X6100 RX | 45 s | G's lamps on the air and after, judged on their words in the state |
| 389 | `scancfg-priority x6100>x6200` | X6100 TX, X6200 RX | 90 s | SCAN CFG's PRIORITY catches a carrier; F3 SKIP passes it |
| 390 | `scancfg-priority x6200>x6100` | X6200 TX, X6100 RX | 90 s | SCAN CFG's PRIORITY catches a carrier; F3 SKIP passes it |
| 391 | `voice-msg x6100>x6200` | X6100 TX, X6200 RX | 60 s | MSG > Voice on the air on 28.400; refused on 27.185 |
| 392 | `voice-msg x6200>x6100` | X6200 TX, X6100 RX | 60 s | MSG > Voice on the air on 28.400; refused on 27.185 |
| 393 | `winlink-ardop x6100>x6200` | X6100 TX, X6200 RX | 120 s | Pat's ARDOP call keys at 0.1 W on 14.105 USB-D; the dial turned stops it |
| 394 | `winlink-ardop x6200>x6100` | X6200 TX, X6100 RX | 120 s | Pat's ARDOP call keys at 0.1 W on 14.105 USB-D; the dial turned stops it |
| 395 | `winlink-mercury-xara x6100>x6200` | X6100 TX, X6200 RX | 150 s | Mercury and XARA calls keyed, the other silent |
| 396 | `winlink-mercury-xara x6200>x6100` | X6200 TX, X6100 RX | 150 s | Mercury and XARA calls keyed, the other silent |
| 397 | `winlink-busy x6100>x6200` | X6100 TX, X6200 RX | 90 s | Pat holds off a busy frequency; the 500 bandwidth cap |
| 398 | `winlink-busy x6200>x6100` | X6200 TX, X6100 RX | 90 s | Pat holds off a busy frequency; the 500 bandwidth cap |
| 399 | `panel-ptt x6100>x6200` | X6100 TX, X6200 RX | 90 s | the Panel's PTT states, Tap, another client, a stalled link (headless browser) |
| 400 | `panel-ptt x6200>x6100` | X6200 TX, X6100 RX | 90 s | the Panel's PTT states, Tap, another client, a stalled link (headless browser) |
| 401 | `pskreporter x6100>x6200` | X6100 TX, X6200 RX | 450 s | PSK Reporter's report caught on the radio itself, nothing sent out |
| 402 | `pskreporter x6200>x6100` | X6200 TX, X6100 RX | 450 s | PSK Reporter's report caught on the radio itself, nothing sent out |
| 403 | `cw-peak-q x6100` | X6100 RX | 50 s | the X6100's CW peak and its Q in its receive noise, nothing sent; on a base without the filter (Xiegu's own), the GUI assumes none and offers none |
| 404 | `cessb x6200>x6100` | X6200 TX, X6100 RX | 60 s | the X6200's CESSB raises the average power of the same audio; on a base without it (the X6200's stock one), no CESSB card and the remote refuses it |
| 405 | `iq-offsets x6100>x6200` | X6100 TX, X6200 RX | 70 s | the X6100's IQ offsets change its carrier |
| 406 | `patched-rows x6100` | X6100 TX, X6200 RX | 40 s | the patched-base rows hidden on the factory base |
| 407 | `moni x6100` | X6100 TX, X6200 RX | 20 s | Moni 30: the base gets it with the speaker up, 0 at VOL 0 |
| 408 | `moni x6200` | X6200 TX, X6100 RX | 20 s | Moni 30: the base gets it with the speaker up, 0 at VOL 0 |
| 409 | `mic-gain x6100` | X6100 TX, X6200 RX | 20 s | the mic gains read back, Input steps the state's mic |
| 410 | `mic-gain x6200` | X6200 TX, X6100 RX | 20 s | the mic gains read back, Input steps the state's mic |
| 411 | `tx-panel x6100` | X6100 TX, X6200 RX | 40 s | Popups TX on and off while keyed: the panel and the red frames, judged on the pictures |
| 412 | `tx-panel x6200` | X6200 TX, X6100 RX | 40 s | Popups TX on and off while keyed: the panel and the red frames, judged on the pictures |
| 413 | `screensaver-tx x6100` | X6100 TX, X6200 RX | 100 s | a TX ends the screensaver within a second |
| 414 | `screensaver-tx x6200` | X6200 TX, X6100 RX | 100 s | a TX ends the screensaver within a second |
| 415 | `stuck-tx-log` | X6100 TX, X6200 RX | 10 s | every 'TX power set to 0' restored in the base logs |
| 416 | `update-check-off` | X6100 RX | 5 s | both radios' update check off while a run goes |
| 417 | `long-press-busy x6100` | X6100 TX, X6200 RX | 30 s | AB held 1.5 s on the air is a long press |
| 418 | `long-press-busy x6200` | X6200 TX, X6100 RX | 30 s | AB held 1.5 s on the air is a long press |
| 419 | `a-tx-rows x6100` | X6100 TX, X6200 RX | 30 s | A's on-air rows through a 5 s over and none after, counted |
| 420 | `a-tx-rows x6200` | X6200 TX, X6100 RX | 30 s | A's on-air rows through a 5 s over and none after, counted |
| 421 | `field-update-lists x6100` | X6100 TX, X6200 RX | 300 s | Field Ops' Update list through the web page: the ten lists downloaded, counted, nothing left behind |
| 422 | `field-update-lists x6200` | X6200 TX, X6100 RX | 300 s | Field Ops' Update list through the web page: the ten lists downloaded, counted, nothing left behind |
| 423 | `gmrs-b` | both RX | 40 s | B's channel GMRS 20, GMRS 8 and GMRS 20 IN on both: preset GMRS, NFM, named; A's dial untouched and alike |
| 424 | `gmrs-scan` | both RX | 120 s | B's F1 on GMRS: GMRS's 22 channels in frequency order, each named (each radio's SDR in turn, else the X6200's daemon replaying noise) |
| 425 | `gmrs-g` | both RX | 60 s | G on GMRS 20 and its input through each radio's SDR: refused for GMRS's reason, A/B arms nothing; G back on the radio |
| 426 | `gmrs-f` | both RX | 60 s | F SYSTEM's GMRS panel on both: chosen, opened, the MFK, the tones, F1 tunes on the receiver there (none: nothing), F5 closes; A's dial untouched |
| 427 | `gmrs-xvtr` | both RX | 120 s | a GMRS transverter on both (the WR12's stand-in): F's panel tunes A in NFM, A/B and the PTT refused as GMRS, A's scan of the 22, G's GMRS group on the radio (the SDR's where a radio has one) |
| 428 | `bands-app` | both RX | 60 s | the Bands app opened and closed on both; the MFK and its press tune 40 m's phone frequency in LSB, from CW its CW frequency in CW, from CW-R 20 m's in CW-R |
| 429 | `sentry-title-tags` | both RX | 90 s | page A's head on each radio: WEB CTL with the bench in control, WEB once it lets go, TCI CTL under a TCI program's set, WEB CTL again; its battery % |
| 430 | `sentry-vol-line` | both RX | 50 s | page A's legend on each radio: 'VOL: X6100/X6200 VOLUME n' following VOL 0, 1, 0 |
| 431 | `control-local-log` | both RX | 40 s | a VOL detent at each radio (its own input device) takes control from the bench's remote, and the GUI's log names the VOL knob, the holder before and the remote's last key |
| 432 | `orc-takes-back` | both RX | 120 s | a VOL detent at each radio (the operator's claim, not the test's own): the orc's guard takes control back within 8 s naming the VOL knob, and runs the test again (it finds itself run again for both claims) |
| 433 | `remote-focus` | both RX | 150 s | focus? in Settings > Display follows the MFK a detent down and back and names its row (Font walked to by it); cfg? font, theme_name, language, spmode; cfg font set, applied and put back; cfg? mfk_ctrl follows a turn |
| 434 | `remote-conf-race` | both RX | 120 s | the browser remote and TCI off then on within one second (the web API) still listening; off alone closed; their files gone: on (the default); files put back |
| 435 | `timesig-f2` | both RX | 40 s | Time Signal's F2 Set clock: Auto, Off, Auto again, as the button reads |
| 436 | `channels-api` | both RX | 60 s | the Memories API: a stale Delete refused, Delete and Undo at its place, a Save of the frequency alone keeps a 40-byte name and an extra key (the files put back) |
| 437 | `wspr-web` | both RX | 20 s | WSPR's Hop and band uses set through the web page, read back there and by cfg? |
| 438 | `cb-refused` | both RX (PTT refused) | 60 s | CB's PTT refused on both (the remote's and a program's TCI audio), each armed in turn; the app sets no power |
| 439 | `hfair` | both RX (PTT refused) | 70 s | HF Air Band: VOLMET first, the MFK tunes a row in USB, PTT refused there |
| 440 | `zello-offline` | both RX | 90 s | Zello with no account: Talk via and No BT mic, SQL 0 refuses the links, one link at a time with SVXConnect both ways |
| 441 | `svx-talk` | both RX | 40 s | SVXConnect not set up: Talk via toggles svx_talk_bt |
| 442 | `walkie-mode` | both RX | 60 s | Walkie Talkie mode: no app inside, VOL the volume, WLK pages, APP held leaves |
| 443 | `walkie-buttons` | both RX | 120 s | the WLK buttons on both, each read back and undone (never ATU) |
| 444 | `walkie-channels` | both RX | 80 s | the walkie channels: Store, the knob in MEM, CH 05 named, Clear held |
| 445 | `walkie-scope` | both RX | 60 s | the walkie bandscope runs with the main spectrum off; the zoom's span |
| 446 | `ft8-time-sync` | both RX | 120 s | FT8's Time Sync: left alone under NTP; 3 s ahead (NTP stopped) moved to the slot, NTP started again |
| 447 | `ft8-log-map` | both RX | 70 s | FT8's Log Map opens and closes, judged on its caption (OCR) |
| 448 | `ft8-custom-freq` | both RX | 90 s | FT8's typed dial 14091 (USB-D, said, on the button), band keys back to the presets, a preset chosen |
| 449 | `psk-squelch` | both RX | 120 s | PSK31's squelch: the knob, psk.conf, off and on; no RX text on with it, noise's text off |
| 450 | `rade-app` | both RX | 90 s | RADE's Freq. list (14.236 USB, 40 m in LSB) and Power steps kept over a reopen |
| 451 | `wefax-freq` | both RX | 70 s | WeFax's Freq.: DDK3 tuned 1.5 kHz under; a WEFAX channel listed by its name |
| 452 | `wefax-view` | both RX | 60 s | WeFax's View: Big, Full Size, Small, Big, each a different screen |
| 453 | `wefax-browser` | both RX | 60 s | WeFax's browser lists and opens a test fax (OCR) |
| 454 | `wefax-power` | both RX | 40 s | WeFax's Power steps 0.1/0.2/0.5/1 W, the button and the state alike |
| 455 | `sstv-browser` | both RX | 70 s | SSTV's RX Pics Browser and Delete picture; the Gallery lists and deletes |
| 456 | `sstv-tx-files` | both RX | 30 s | SSTV's TX folders; a Gallery upload lands in tx_pics |
| 457 | `app-mem-no-cw` | both RX | 120 s | No app opens in CW or CW-R: SSTV's CW-R memory at 3.845 in LSB, WeFax's CW one in USB, WeFax closed in CW-R saves USB |
| 458 | `js8-freq` | both RX (each in a TX session) | 150 s | JS8's Freq: GhostNet mode (7.107, its groups, BAND_UP 14.107), Custom 14080, JS8Call's again; one radio at a time in a TX session |
| 459 | `ghostnet-popup` | both RX (each in a TX session) | 150 s | GhostNet's popup: a net's reminder set and cleared, its RTTY entry (7.077 USB, the stored RTTY settings untouched) |
| 460 | `ghostnet-reminder` | both RX | 80 s | GhostNet's reminder of an own net 4 min ahead said on any screen |
| 461 | `js8-open-off` | both RX | 60 s | JS8 opens with AUTO and HB off; nothing sent in 30 s |
| 462 | `js8-nocall` | both RX (CQ refused, a TX session) | 90 s | JS8 with no callsign: CQ and send refused, off the air |
| 463 | `js8-texts` | both RX (each in a TX session) | 120 s | JS8's INFO typed, in js8_texts.txt, shown again after a reopen |
| 464 | `js8-map` | both RX | 70 s | JS8's Map opens and closes |
| 465 | `field-home` | both RX | 60 s | Field Ops' home: its buttons, the row round in 15 steps, LOG, Bands left of LOG |
| 466 | `field-sota` | both RX | 300 s | a SOTA activation end to end: nearest/MFK/typed, PHONE and QTH, Start, QSOs (SSB, FT8, no mode set on the web), not saved on a read-only folder, the logbook, End, (old) |
| 467 | `field-beacon-rules` | both RX | 120 s | Field Ops' Test beacon: CW first, one press sends nothing, tuned, locked; Use band in CW and USB |
| 468 | `field-programmes` | both RX | 300 s | TOTA, WCA, MOTA, LH, LLOTA: typed refs, counters, MY_SIG/SIG |
| 469 | `field-tiles` | both RX | 120 s | Tiles: the square followed, a T3 QSO's MY_SIG TILES |
| 470 | `field-xota-nota` | both RX | 150 s | XOTA: the copy message, an own place, no spot, MY_SIG XOTA; NOTA's Spot message and a row into its programme |
| 471 | `field-map` | both RX | 150 s | Field Ops' map from test tiles: You are there, km, View, Zoom, No map here |
| 472 | `field-spotting` | both RX | 240 s | WWFF, WWBOTA, HOTA with a CB call: no spot (said), counters, MY_SIG/SIG |
| 473 | `field-persist` | both RX | 180 s | Field Ops over a GUI restart: Start here, the activation as it was |
| 474 | `channels-app-holds` | both RX | 70 s | Channels by the hand mic's V/M over FT8: not tuned, said, kept |
| 475 | `birdie-marks` | both RX | 200 s | birdie marks: five red ticks evenly spaced at the waterfall's top (test list, GUI restarts) |
| 476 | `cwkbd-refusals` | both RX (CW refused) | 80 s | CW Keyboard: NOT CW and 'Set CW mode' in USB, 'No TX' on 27.185 |
| 477 | `prop-conditions` | both RX | 40 s | Propagation shows the kept file's SFI on both |
| 478 | `flights` | both RX | 60 s | Flights' Range round the five; the header Locator, then Phone |
| 479 | `weather` | both RX | 60 s | Weather's header: Locator, then Phone |
| 480 | `cwtrainer-learn` | each in turn keyed at 0 W (train), the other RX | 240 s | CW Trainer Learn: Listen..., K/M groups keyed back right by TCI CW, a prosign <?> wrong, 5 WPM right (one radio at a time, 0 W sidetone) |
| 481 | `cwtrainer-calls` | each in turn keyed at 0 W (train), the other RX | 240 s | CW Trainer Calls: right with a space inside, +1 WPM (Follows), Fixed keeps KEY Speed, back after Calls |
| 482 | `cwtrainer-out-of-band` | each in turn keyed at 0 W (train), the other RX | 150 s | CW Trainer: refused outside South Korea's ranges (7.250): 'No TX on 7.250 MHz', nothing keyed |
| 483 | `first-start` | both RX | 300 s | the first-start guide opens with no callsign (GUI restarts), walked, Done, not again |
| 484 | `zello-ptt` | each TX in turn (0.1 W), the other RX | 90 s | Zello holds the PTT while open; closed, the PTT keys at 0.1 W (cable) |
| 485 | `svx-ptt` | each TX in turn (0.1 W), the other RX | 90 s | SVXConnect holds the PTT while open; closed, the PTT keys at 0.1 W (cable) |
| 486 | `psk-cursor x6100>x6200` | X6100 TX, X6200 RX | 90 s | PSK31 at 0.1 W: the listener's cursor 40 Hz off, a main-knob click snaps it onto the signal, the call decoded there |
| 487 | `psk-cursor x6200>x6100` | X6200 TX, X6100 RX | 90 s | PSK31 at 0.1 W: the listener's cursor 40 Hz off, a main-knob click snaps it onto the signal, the call decoded there |
| 488 | `sstv-reply x6100>x6200` | X6100 TX, X6200 RX | 150 s | SSTV at 0.1 W: Reply and Replay to a typed target as received (Robot 8), TX MODE in Robot 36 (halted at 11 s) |
| 489 | `sstv-reply x6200>x6100` | X6200 TX, X6100 RX | 150 s | SSTV at 0.1 W: Reply and Replay to a typed target as received (Robot 8), TX MODE in Robot 36 (halted at 11 s) |
| 490 | `sstv-restart x6100>x6200` | X6100 TX, X6200 RX | 120 s | SSTV at 0.1 W: a CQ halted and sent again; Auto RX Restart ON saves the second, OFF the first |
| 491 | `sstv-restart x6200>x6100` | X6200 TX, X6100 RX | 120 s | SSTV at 0.1 W: a CQ halted and sent again; Auto RX Restart ON saves the second, OFF the first |
| 492 | `ft8-show x6100>x6200` | X6100 TX, X6200 RX | 150 s | FT8 at 0.1 W: Show CQ/All, the POTA tag, the own row, the Live Map heard and emptied by a band change |
| 493 | `ft8-show x6200>x6100` | X6200 TX, X6100 RX | 150 s | FT8 at 0.1 W: Show CQ/All, the POTA tag, the own row, the Live Map heard and emptied by a band change |
| 494 | `rx-level x6100>x6200` | X6100 TX, X6200 RX | 35 s | the listener's receive audio has headroom with AGC Off, Slow, Fast and Auto: a strong tone's peaks under -1 dBFS, nothing at full scale |
| 495 | `rx-level x6200>x6100` | X6200 TX, X6100 RX | 35 s | the listener's receive audio has headroom with AGC Off, Slow, Fast and Auto: a strong tone's peaks under -1 dBFS, nothing at full scale |
| 496 | `rx-filter x6100>x6200` | X6100 TX, X6200 RX | 110 s | the listener's SSB filter measured: a pilot and a swept tone through 100-3000, 500-2300 and 1250-1750; flat inside, 20 dB down 300 Hz out, the -6 dB points at the edges set |
| 497 | `rx-filter x6200>x6100` | X6200 TX, X6100 RX | 110 s | the listener's SSB filter measured: a pilot and a swept tone through 100-3000, 500-2300 and 1250-1750; flat inside, 20 dB down 300 Hz out, the -6 dB points at the edges set |
| 498 | `rit-xit x6100>x6200` | X6100 TX, X6200 RX | 120 s | the listener's RIT +-200 Hz moves the tone it hears 200 Hz down/up; the sender's XIT +-200 Hz moves it up/down |
| 499 | `rit-xit x6200>x6100` | X6200 TX, X6100 RX | 120 s | the listener's RIT +-200 Hz moves the tone it hears 200 Hz down/up; the sender's XIT +-200 Hz moves it up/down |
| 500 | `rx-pre-att x6100>x6200` | X6100 TX, X6200 RX | 70 s | PRE and ATT move the listener's spectrum the right way; its S-meter reads the signal alike through both (their figures) |
| 501 | `rx-pre-att x6200>x6100` | X6200 TX, X6100 RX | 70 s | PRE and ATT move the listener's spectrum the right way; its S-meter reads the signal alike through both (their figures) |
| 502 | `rx-agc x6100>x6200` | X6100 TX, X6200 RX | 70 s | the listener's ATT put in mid-over: the step levelled by AGC Slow and Fast, Fast settling sooner |
| 503 | `rx-agc x6200>x6100` | X6200 TX, X6100 RX | 70 s | the listener's ATT put in mid-over: the step levelled by AGC Slow and Fast, Fast settling sooner |
| 504 | `rx-dnf x6100>x6200` | X6100 TX, X6200 RX | 70 s | DNF centred where the tone lands notches it 20 dB against one beside it; the auto notch where the base has one, refused where not |
| 505 | `rx-dnf x6200>x6100` | X6200 TX, X6100 RX | 70 s | DNF centred where the tone lands notches it 20 dB against one beside it; the auto notch where the base has one, refused where not |
| 506 | `rx-nr x6100>x6200` | X6100 TX, X6200 RX | 45 s | NR raises a tone over the noise sent with it by 3 dB at least |
| 507 | `rx-nr x6200>x6100` | X6200 TX, X6100 RX | 45 s | NR raises a tone over the noise sent with it by 3 dB at least |
| 508 | `rx-smeter x6100>x6200` | X6100 TX, X6200 RX | 40 s | the S-meter follows 10 dB steps of the signal as the spectrum does |
| 509 | `rx-smeter x6200>x6100` | X6200 TX, X6100 RX | 40 s | the S-meter follows 10 dB steps of the signal as the spectrum does |
| 510 | `tx-edges` | both RX (the PTT and TUNE refused, nothing armed) | 150 s | 1 kHz outside each edge of the amateur bands (2200 m to 6 m, the Alaska channel, 60 m, 8 m) on both: the PTT refused for the amateur bands on each, TUNE too at three |
| 511 | `tx-rx-only x6200` | both RX (the PTT and TUNE refused, nothing armed) | 40 s | the X6200 in its receive-only ranges (FM broadcast, 118 MHz), the X6100 on 14.200: the PTT and TUNE refused as receive only |
| 512 | `tx-ranges-kr` | both RX (the PTT and TUNE refused, nothing armed) | 50 s | TX ranges South Korea on both: ham-band frequencies outside Korea's refused as outside the TX ranges (TUNE too on 7.250); put back |
| 513 | `tx-ranges-xvtr` | both RX (the PTT and TUNE refused, nothing armed) | 40 s | South Korea's ranges through a 2 m transverter (28 MHz IF) on both: 145.800, its IF past 29.700, refused as outside the TX ranges; put back |
| 514 | `tx-ranges-own` | both RX (the PTT and TUNE refused, nothing armed) | 60 s | the own list's file (two ranges, a bad line) chosen as the web does: read back 2 ranges and the bad line, frequencies outside it refused; the file and the choice put back |
| 515 | `tx-split-out` | both RX (the PTT and TUNE refused, nothing armed) | 40 s | split with VFO B on 27.185 (CB), A on 14.200: the PTT refused for B's frequency on both; VFO B and split put back |
| 516 | `tx-old-page` | both RX (the PTT and TUNE refused, nothing armed) | 25 s | a PTT or TUNE press with no number (a page older than the radio) refused on both, told to reload |
| 517 | `tx-shift-rules` | both RX (the PTT and TUNE refused, nothing armed) | 75 s | a -100 kHz TX shift on 10 m from the web on both: split on, REV and back, B following A, split off pausing it, out of the band and back; +1000 kHz puts B on 30.500, the PTT refused there; +2000 kHz on 6 m refused by the web; put back to 0 |
| 518 | `armed-knob-lock` | both RX (armed, nothing keyed) | 40 s | the Sentry's A with TX armed on both: the VFO knob and the MFK leave the dial; locked again, the VFO knob tunes |
| 519 | `ft8-nocall` | both RX | 50 s | FT8 with no callsign: nocall, 'Call sign required'; TX Call on and off: 'TX off: receive only ...'; nothing keyed |
| 520 | `x6200-start` | both | 10 s | the X6200's GUI log: register 32 = 0x0a, its own PA bias from the base's calibration block, the base's band table; none of it on the X6100 |
| 521 | `tx-fingerprint` | both | 15 s | each radio's fingerprint the same from x6x00-fingerprint and its GUI, the two radios' different (TX calibration belongs to its radio) |
| 522 | `app-power-cap` | both RX | 60 s | FT8 opened at 8 W: 7 W and said; its Power button steps 0.1 to 7 W round; closed: 8 W again; nothing keyed |
| 523 | `remote-pairing` | X6100 | 40 s | a new browser's pair?: a code on the screen, a second paused, a viewer's mirror stopped meanwhile; paired as an operator with TX; its token a session again; unpaired after |
| 524 | `sentry-b-sdr` | both RX | 60 s | B's SDR on 98.1, 121.5 and 146.525 MHz: WFM, AM, NFM; a VFO click 100, 25 and 12.5 kHz; 146.520 kept as given, a click to 146.525 / 146.5125 |
| 525 | `g-vol-popup` | both | 30 s | page G: a VOL click draws the pop-up, gone 3.5 s later |
| 526 | `tci-card` | both | 60 s | Settings > General's TCI SERVER card names a connected client, then says no client |
| 527 | `tci-ask-flow` | both, one at a time | 120 s | TCI's Ask before TX on the classic screen: one question for two starts, the other radio's start refused unasked, a CW text asks and is not sent, Always kept, a no-TX browser key refused unasked; nothing keyed; the GUI restarted after (planned) |
| 528 | `sentry-rds` | both RX | 130 s | B on the strongest FM station names it from RDS; the title names the SDR; SCAN CFG's B gain and squelch rows follow their settings |
| 529 | `gen-pages` | both | 10 s | the main screen's pages as the remote lists them: VOL 1:2/2:2 defaults, MFK 1:4-4:4, APP 1:6-6:6 with the first two pages' apps |
| 530 | `control-rules` | X6100 | 50 s | set freq needs control, ft8 stop does not; sixty remote detents under FT8's decoding keep control (no claim at the radio in the log) |
| 531 | `xvtr-limit` | both RX | 40 s | a 2 m transverter with a 0.5 W limit: 144.300 holds the power at 0.5 W and the classic screen's scale reads 144.3; nothing keyed |
| 532 | `train-oob` | both RX | 30 s | CW Train outside the bands (15.000 MHz): the remote's CW refused as any CW, nothing keyed |
| 533 | `sentry-pages-text` | both RX | 60 s | pages C, D, E, F, G read off the screen (their columns, bars and radio), page A's S-meter line against the remote's |
| 534 | `ui-restart` | both, one at a time | 300 s | each GUI restarted (planned): page, lock, SDR daemon, B, beacon kept or off; perf, gpu.off and an ADIF import read at start; the X6200's base keeper and the X6100's WiFi while stopped; again by PulseAudio stopped |
| 535 | `ui-display-settings` | both | 90 s | on the classic screen each display setting (band plan, filter shade, spectrum) changes its part of the screen and comes back |
| 536 | `ui-classic-status` | both | 30 s | the classic screen's status line (VFO-A, mode, AGC), the charge and a green WiFi icon |
| 537 | `ui-settings-kept` | both | 40 s | seven settings set through their validators, kept, put back; an onset outside 1-5 refused |
| 538 | `ui-sentry-now` | both | 40 s | SCAN CFG's NOW box names A's radio; page D's rows say NOW (OPEN, CLOSED, ... or n SIG) |
| 539 | `sentry-a-place` | both, one at a time | 600 s | receive only, BROWSE: a dial set from the remote moves A's place and stops its scan there; A locked on a signal by the MFK lets go at a dial set, the dial staying put; held by the VFO, F1 lets go of it and scans; C LOG put back |
| 540 | `ui-settings-info` | both | 40 s | Settings > Info: the FIRMWARE card with the version (the X6200's PA bias), the POWER box |
| 541 | `ui-qth-channel` | both | 60 s | the QTH locator AA00aa shown at the top right; a memory channel's 'CH NAME' on the strip on its frequency, gone 1 kHz off |
| 542 | `ui-c-f` | both | 40 s | page C's rows say what each frequency was; page F's spectrogram moves |
| 543 | `ui-system-readonly` | both | 60 s | read only: base-flash --check takes the radio's own firmware and refuses the other's (named and renamed); bundle-info refuses another radio's bundle and one writing outside |
| 544 | `look-hide-buttons` | both | 60 s | Hide buttons after 3 s: buttons and knob lines go, F1 only brings them back; Keep knob lines keeps those |
| 545 | `look-knob-info` | both | 40 s | Knob info: the knob lines say 'Volume: N' and follow a VOL turn; off, they go |
| 546 | `look-wf-mode` | both | 60 s | the waterfall Centered (the scale moves with the dial) and Fixed (the VFO line moves) |
| 547 | `look-wf-speed` | both | 60 s | Waterfall Speed 5 moves the waterfall more than Speed 1 |
| 548 | `look-clock-12h` | both | 30 s | the 12-hour clock says AM or PM at the top right, the 24-hour one neither |
| 549 | `look-popups` | both | 70 s | Popups Freq: the frequency big in the middle while tuning; Popups Info: a note at A/B; neither when off |
| 550 | `look-icon-menus` | both | 50 s | Icon menus: APP opens the app tiles and closes them; off, the button pages |
| 551 | `look-wf-jump` | both | 110 s | Fixed mode's Jump at 40% (to Center, Other edge, Scroll), Line and Passband: the VFO line lands where each says, the scale moves or stays |
| 552 | `look-wf-3d-params` | both | 80 s | the 3D waterfall's depth, tilt, floor and range each change its picture and come back |
| 553 | `look-wf-line` | both | 30 s | the waterfall's VFO line drawn with its setting on, gone off |
| 554 | `look-meter-colours` | both | 40 s | the S-meter's three colour schemes each change it and come back |
| 555 | `more-eth-validation` | both | 20 s | the web Network page refuses ten bad static addresses with the GUI's reasons, nothing changed |
| 556 | `more-knob-press` | both | 60 s | VOL pressed chooses its control (a turn takes the next, the volume kept), pressed again changes the value; Knob press: next control takes the next at once |
| 557 | `more-df-panels` | both | 70 s | page I: x6x00-df runs; F2 ARRAY's and F5 SET's panels open and close; the daemon ends after |
| 558 | `more-themes` | both | 150 s | every theme set live changes the classic screen, the F keys the same; VISION's and Black Metal's layouts read; back as found |
| 559 | `more-settings-recovery` | both, one at a time | 240 s | params.db broken across a GUI restart: put aside, the last good copy loaded; the live settings put back after (the owner's word, 2026-11-27) |
| 560 | `ghostnet-f` | both RX | 90 s | F SYSTEM's GHOSTNET on both: chosen, opened, its page read (D's antenna for 7.107, the nets the next first), the VFO unmoved, F1 TUNE: A on 7.107 USB-D, nothing keyed |
| 561 | `ghostnet-tribal` | both RX | 90 s | TRIBAL KNOWLEDGE's GhostNet entry on both: in the radio's tribal.txt, found by the MFK's pages, S2 Underground's word on 7.107 |
| 562 | `centre-spike` | both, receive only | 90 s | the receivers' own spike at their frames' centre (the base FFT's DC), where A's lock puts the signal and asks whether it is still 6 dB up: air sentry-lock's 20 m frequencies in USB and CW, none 6 dB up within the lock's reach |
| 563 | `quiet-hz` | both, receive only | 60 s | where A's dial waits while SCAN CFG goes round the styles that stop on signals (suite_cover_b.quiet_hz): nothing 7 dB over the floor in A's view of each radio, ATT in; the candidates in no Sentry band measured |
| 564 | `rx-image x6200>x6100` | X6200 TX, X6100 RX (dials apart, declared) | 200 s | what a 0.1 W carrier makes in the X6100's 100 kHz spectrum frames, the carrier stepped across them and then 54 to 125 kHz under its dial: images (none, 11-28), aliases, spurs, the frames' outer parts (air sentry-lock's HOLD scan sat on one) |
| 565 | `skirt-carrier x6100>x6200` | X6100 TX, X6200 RX | 60 s | the X6100's plain CW carrier (TCI CW 'TTTTT' at 5 WPM, 0.1 W: no audio path) in the X6200's CW audio: each dah's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT), its phase wander said |
| 566 | `skirt-carrier x6200>x6100` | X6200 TX, X6100 RX | 60 s | the same the other way: the X6200's carrier in the X6100's CW audio |
| 567 | `skirt-carrier-1w x6100>x6200` | X6100 TX, X6200 RX | 60 s | the X6100's plain CW carrier at 1 W (over the bases' low-power loops) in the X6200's CW audio: each dah's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT) |
| 568 | `skirt-tone-1w x6100>x6200` | X6100 TX, X6200 RX | 120 s | the X6100's TCI tone (1500 Hz, 0.3 of full scale) at 1 W in the X6200's audio over 4 overs: each over's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT, the X6200's phase-wander bursts) |
| 569 | `skirt-tone-quiet x6100>x6200` | X6100 TX, X6200 RX | 120 s | the X6100's TCI tone at 0.1 W with 0.1 of full scale (a third of skirt levels' level) in the X6200's audio over 4 overs: each over's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT) |
| 570 | `skirt-carrier-1w x6200>x6100` | X6200 TX, X6100 RX | 60 s | the X6200's plain CW carrier at 1 W (over the bases' low-power loops) in the X6100's CW audio: each dah's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT) |
| 571 | `skirt-tone-1w x6200>x6100` | X6200 TX, X6100 RX | 120 s | the X6200's TCI tone (1500 Hz, 0.3 of full scale) at 1 W in the X6100's audio over 4 overs: each over's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT, the X6200's phase-wander bursts) |
| 572 | `skirt-tone-quiet x6200>x6100` | X6200 TX, X6100 RX | 120 s | the X6200's TCI tone at 0.1 W with 0.1 of full scale (a third of skirt levels' level) in the X6100's audio over 4 overs: each over's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT) |
| 573 | `qrss3-key-safety` | X6200 TX, X6100 RX | 150 s | QRSS3's key let go on a crash: the GUI killed 3 s into a 9 s dash, the listener hears the carrier end at once, x6100_daemon starts the GUI again (the owner's word) |
| 574 | `js8-time-sync` | X6100 TX, X6200 RX | 480 s | JS8's Time Sync with the listener's clock 1 s ahead (NTP stopped): the drift takes the second back against a baseline, held: reset; clock and NTP put back (the owner's word) |
| 575 | `iradio-tx` | X6100 TX, X6200 RX | 150 s | Internet radio stops on TX: the player ends within 3 s of the remote's PTT, 'Stopped', not resumed (the owner's OK for the internet) |
| 576 | `walkie-atu` | X6100 TX, X6200 RX | 120 s | Walkie Talkie's ATU held tunes: the base's own carrier, its power read, within the pad's rating; the ATU and its network put back (the owner's word) |
| 577 | `rade-rx x6100>x6200` | X6100 TX, X6200 RX | 150 s | RADE: an over made with the app's own encoder played by TCI at 0.1 W, decoded: SYNC, SNR, 'last over', speech on the TCI audio |
| 578 | `rade-rx x6200>x6100` | X6200 TX, X6100 RX | 150 s | RADE: an over made with the app's own encoder played by TCI at 0.1 W, decoded on the X6100: SYNC, SNR, 'last over', speech on the TCI audio |
| 579 | `panel-3min` | X6100 TX, X6200 RX | 240 s | three minutes on the air at most: the remote's held PTT off at 180 s with its reason, the ended hold keys nothing (the owner's word) |
| 580 | `inet-cluster-login` | both RX | 300 s | the cluster logged in, its latest spots none older than 60 min, again after the link off and on (web); the activators' services' spots (internet) |
| 581 | `inet-cluster-filters` | both RX | 300 s | web cluster filters: one mode and band, none refused, POTA alone, max age 5 and skimmers skipped, judged by the remote's spot list (internet) |
| 582 | `inet-cluster-heard-in` | both RX | 180 s | Heard in K: every spotter a US call, an alert from elsewhere passing, the list refetched (internet) |
| 583 | `inet-cluster-app` | both RX | 240 s | the Cluster app: the band round the VFO, Tune on the nearest spot, MFK +2 and its press with the mode rule, the Mode view's counts (internet) |
| 584 | `inet-cluster-vhf` | both RX | 300 s | a 4 m/2 m/70 cm spot: 'No transverter' and the dial kept; through a test transverter (receive only) tuned (internet) |
| 585 | `inet-cluster-alerts` | both RX | 360 s | an alert: its spots marked, the popup on a new one, MFK tunes it, the app's ALERT rows (internet) |
| 586 | `inet-cluster-waterfall` | both RX | 240 s | spots' calls over the waterfall on and off from the web; the snap holds the dial 3 detents on a spot, not with the spots off (internet) |
| 587 | `inet-cluster-column` | both RX | 240 s | the cluster column from the web: its title, order and bands, the MFK's Cluster order item (internet) |
| 588 | `inet-bands-activity` | both RX | 120 s | Bands' rows: words and cluster/RBN counts, the MFK moves the filled row (internet) |
| 589 | `inet-flights` | both RX | 420 s | Flights: the aircraft list and source line, the polling and Update, the shared answer, the position to 0.1 degree, nothing closed (internet) |
| 590 | `inet-weather` | both RX | 600 s | Weather: Now, 5 days, Warnings, the MFK, the shared answer, Update, what is sent, Nominatim off, nothing closed (internet) |
| 591 | `inet-weather-services` | both RX | 600 s | the web Weather page's places in five countries: each one's warning service, the forecast's own warnings by their thresholds (internet) |
| 592 | `inet-weather-notices` | both, one at a time | 900 s | Notices on: the background check 2 min after a GUI restart (planned), a warning's notice; off: none (internet) |
| 593 | `inet-prop-fetch` | both RX | 420 s | Propagation: the conditions fetched on opening when an hour old, Refresh after 5 min (internet) |
| 594 | `iradio-offline` | both RX | 150 s | Internet radio with no internet: web favourites, open on them, the error reasons (a web page, HTTP 404), a stream address searched in and out |
| 595 | `iradio-plain` | both RX | 90 s | Internet radio's names in the font's letters: accents off, the stream's host for a name in another script (web favourites, nothing played) |
| 596 | `inet-iradio` | both RX | 480 s | Internet radio: the lists, Country, List, Search, Favourite, an MP3 station played and stopped, nothing while closed, the cache (internet) |
| 597 | `inet-iradio-ear` | both RX | 120 s | a station on the speaker in place of the receiver, back at Stop: by the owner's ear, play mode beside it (internet, hands) |
| 598 | `zello-noaccount` | both RX | 120 s | Zello with no account: the web's Test refusals, Connect says no account once, no retry, no secret in the log |
| 599 | `zello-account` | both RX | 900 s | Zello with the owner's account: Test, Connect, a message's talker, No audio, the links' refusals off the bands, the link kept and stopped, the lifecycle (internet, hands) |
| 600 | `zello-messages` | both RX | 600 s | Zello: the owner's hand-mic message reaching the other radio, a station under a message (by ear) (internet, hands) |
| 601 | `svx-offline` | both RX | 150 s | SVXConnect with nothing set up: Connect refused, a bench set-up without a certificate says so, SVX>RF off the bands, no key in the logs |
| 602 | `svx-account` | both RX | 1500 s | SVXConnect with the owner's certificate: Connect, TG and Lock, No audio, the owner's over in Recent, overs, the priority pull, off-band refusal, the link kept, the logs (internet, hands) |
| 603 | `zello-links x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 600 s | Zello's Simplex repeater on the x6100: a message relayed with its CW ID, the PTT unkeys it, RF>Zello from the x6200's carrier, a message held while the x6200 keys (internet, hands) |
| 604 | `svx-links x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 600 s | SVXConnect's Simplex repeater on the x6100: an over relayed with its CW ID, the PTT unkeys it, RF>SVX from the x6200's carrier, an over held while the x6200 keys (internet, hands) |
| 605 | `zello-links x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 600 s | Zello's Simplex repeater on the x6200: a message relayed with its CW ID, the PTT unkeys it, RF>Zello from the x6100's carrier, a message held while the x6100 keys (internet, hands) |
| 606 | `svx-links x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 600 s | SVXConnect's Simplex repeater on the x6200: an over relayed with its CW ID, the PTT unkeys it, RF>SVX from the x6100's carrier, an over held while the x6100 keys (internet, hands) |
| 607 | `sys-boot-trace` | both RX | 30 s | read only: this boot's start-trace block (every init script, 'init scripts done'), the clock at boot, DATA mounted and checked |
| 608 | `sys-update-on-disk` | both RX | 60 s | read only: the updater's commands, status, repository, the SD card's kernel and U-Boot as the journal says, bundle-info, the restarts and shutdowns traced |
| 609 | `sys-updater-logic` | both RX | 40 s | the radio's own updater run in /tmp: the room check, the step back after three starts for the settings, an interrupted install and card write undone |
| 610 | `sys-base-fw` | both RX | 90 s | F SYSTEM > BASE FIRMWARE: NOT SUPPORTED on the X6100; the X6200's window (this base, <- NOW, HERE) and its daily check off and silent |
| 611 | `sys-base-fw-online` | X6200 | 1500 s | internet: the base window's Check and Get, the daily check on (a look within 11 min) and off again |
| 612 | `sys-base-fw-flash` | X6200 | 2400 s | the owner flashes the X6200's base from its window; log, switch-on, Baseband |
| 613 | `sys-x6100-base-dry-run` | X6100 | 300 s | flash.sh: an X6200 file refused; --dry-run into the X6100 base's bootloader and out, nothing written |
| 614 | `sys-x6100-base-flash` | X6100 | 3600 s | the owner's flash.sh --flash on the X6100: the GUI back in the same boot, Baseband names the file |
| 615 | `sys-quick-qso` | both RX | 90 s | Log QSO (CW 1:2 > F5): 'QSO logged', the day's ADIF with freq, mode, time and reports, defaults 59/599; the day's file put back |
| 616 | `sys-quick-qso-spot` | both RX | 240 s | a bench cluster's spots pre-fill Log QSO (1 kHz, none when two are close); POTA/SOTA references in the ADIF |
| 617 | `sys-g90-build` | this computer | 900 s | check_g90.sh: the GSOC/G90 build compiles and links |
| 618 | `sys-update-ask-no` | both, one at a time | 900 s | internet: Settings > Info > Update's question (version, commit, MD5, tick boxes), keys kept under page A, No applies nothing |
| 619 | `sys-update-owner-yes` | both, one at a time | 2400 s | the owner's Yes: installed, back by itself, the card untouched unticked, settings kept |
| 620 | `sys-owner-card-install` | both, one at a time | 3600 s | the owner's install --kernel --uboot --force: .prev kept, U-Boot read back, the restart box, its MFK restart, 'the bundle's already' |
| 621 | `sys-owner-boot-rollback` | both, one at a time | 2400 s | the owner's boot-rollback and restart: the kernel and U-Boot before |
| 622 | `sys-owner-power-cut` | both, one at a time | 3600 s | the owner cuts the power mid kernel write: undone at the next start |
| 623 | `sys-owner-reboot` | both, one at a time | 600 s | the owner's x6x00-reboot: back by itself within 90/60 s, traced, the new boot complete |
| 624 | `sys-owner-poweroff` | X6200 | 1200 s | the owner's poweroff: off till POWER, 'the base's power off ... s' traced |
| 625 | `sys-wr12-bypass` | X6200 | 90 s | the WR12 put back in bypass after a GUI kill and an S95gui restart |
| 626 | `sys-js8-wf-still` | both RX | 240 s | the classic screen's waterfall stands still while JS8 is open (the GUI's count of its rows: none while open, some before and after; pictures on an older GUI), JS8's own moves |
| 627 | `sys-cluster-status` | both RX | 60 s | internet: the Cluster app's status line says what the web Link card says, connected |
| 628 | `sys-theme-font` | both | 400 s | a theme with its own font keeps it whatever font is chosen ('this theme has its own') |
| 629 | `sys-pair-code` | both | 400 s | Settings > General > Pair code: a code at once, a browser's paused pairing starts over |
| 630 | `sys-forget-all` | both, one at a time | 600 s | Forget all: every session gone, the next browser admin; put back by a GUI restart |
| 631 | `sys-broadcast-update` | both, one at a time | 900 s | internet: the broadcast list Update: 'updated: N stations, season', 'In use: ...'; put back |
| 632 | `sys-gps-reconnect` | both RX | 600 s | GPS: gpsd killed: the GUI connects again, starts gpsd, the arrow green |
| 633 | `sys-settings-defaults` | both, one at a time | 1500 s | params.db missing, unusable, unreadable: defaults and the right note, run and put back by the radio itself |
| 634 | `sys-factory-reset` | both, one at a time | 1200 s | Settings > Info > Reset...: the panel, the WiFi choice, an early release cancels, held 3 s resets; put back by the radio itself |
| 635 | `sys-ssh-keys-backup` | both RX | 30 s | read only: backup.tgz holds the live host key and authorized_keys; sshd takes FIDO2 keys, no passwords |
| 636 | `sys-owner-new-card` | both, one at a time | 7200 s | the owner's new card image: the same keys log in, the host key the same |
| 637 | `sys-owner-fido` | both, one at a time | 1800 s | the owner logs in with a FIDO2 security key |
| 638 | `sys-owner-clock` | both, one at a time | 3600 s | off two minutes and on: the clock chip kept the time |
| 639 | `sys-owner-data-card` | both | 7200 s | the owner's card work: DATA formatted or not touched, found_on_system |
| 640 | `sys-owner-old-image` | both | 7200 s | an old card image takes the fork's bundle once, then updates from the fork |
| 641 | `sys-owner-version-rollback` | both | 7200 s | a version that cannot use the settings taken back after three starts |
| 642 | `sys-owner-boot-look` | both, one at a time | 2400 s | the owner watches: the bench's boot video, bootvideo.off, the built-in logo (LOOK) |
| 643 | `sys-owner-low-battery` | both | 14400 s | the owner runs a battery down: the warnings, the power-off, DATA clean and the charger on after |
| 644 | `sys-owner-dcin` | X6200 | 3600 s | the owner's 11.7 V supply with a low battery: 'DC IN under 12 V!' |
| 645 | `sys-owner-base-warnings` | X6200 | 3600 s | the owner's base condition: its warning, again 30 s later |
| 646 | `sys-owner-battery-percent` | both | 1800 s | a battery whose base lost count: the % shown is the voltage's |
| 647 | `sys-owner-no-base-data` | both | 3600 s | the owner's base fault: 'no data from the base' messages and log |
| 648 | `sys-owner-hand-mic` | both, one at a time | 1800 s | the owner records voice messages: sound with the hand mic, 'No audio' without |
| 649 | `net-wifi-window` | both RX | 60 s | APP > WiFi ('open 108') read, never pressed: Status Connected, wlan0's address, the network joined marked (*) |
| 650 | `net-hostname` | both RX | 150 s | the network name: bad names refused, NAME-test taken and found by mDNS, put back and the bench's name found again |
| 651 | `net-ntp-clock` | both RX | 20 s | the last start's NTP in ntpdate.log, the clock within 1 s of this computer's, the clock chip with it (internet) |
| 652 | `net-ntp-stop-only-ntpd` | both RX | 60 s | S49ntp stop/start with ntpd's pidfile naming another process: only ntpd ended, the other and Tailscale's supervisor kept, ntpd started again |
| 653 | `net-tailscale-local` | both RX | 20 s | tailscaled: no logs, userspace, lower priority than the GUI and audio, under 60 MB, DNS untouched, a 1 MB Taildrop inbox (internet) |
| 654 | `net-x6100-wifi-driver` | both RX | 10 s | the X6100 on 8723bu with rtl8xxxu blacklisted and its options |
| 655 | `net-8723bu-ap` | both RX (the owner joins an access point) | 1800 s | the X6100 associates with a MediaTek/UniFi access point on 8723bu (owner) |
| 656 | `net-ts-reach` | both RX | 60 s | from this computer over the tailnet: /panel, TCI, the remote view only, gpsd and Pat's rigctld through userspace Tailscale (internet) |
| 657 | `net-ts-taildrop` | both RX | 120 s | 2 MB by Taildrop refused, nothing on the root filesystem (internet) |
| 658 | `net-ts-off-on` | both RX | 240 s | Tailscale Off stops tailscaled and keeps the login, On connects again (internet) |
| 659 | `net-ts-logout` | both RX (the owner logs in again) | 2400 s | Log out from the web and on the radio (two presses) forgets the login, the owner logs in again (internet, owner) |
| 660 | `net-ts-funnel` | both RX | 1500 s | Funnel on: Public, the Panel alone on the internet, no callsign, a hand-made funnel taken off, kept through restarts, gone with Tailscale off (internet, owner) |
| 661 | `net-ts-rollback` | both RX (a radio goes back to v0.3.6) | 900 s | the step back to v0.3.6 takes Funnel off first, refused when it cannot (owner, owner_ok_rollback_036) |
| 662 | `net-wifi-retry` | both RX (the owner's access point off) | 1800 s | the access point off 3 minutes: both retry 15 s, 30 s, 1, 2 min apart and rejoin by themselves (owner) |
| 663 | `net-wifi-power` | both RX (the owner switches WiFi) | 1200 s | WiFi off and on in Settings > Wireless: WiFi and Bluetooth together, enabled and powered after (owner) |
| 664 | `net-wifi-join` | both RX (the owner joins another network) | 2400 s | a wrong password: four tries, the reason, wifi.txt without the password (owner) |
| 665 | `net-eth-no-gateway` | both RX (the owner's cable) | 2400 s | a USB Ethernet cable without a gateway: WiFi keeps the internet (owner) |
| 666 | `net-usb-tether` | both RX (the owner's phone) | 1800 s | Android USB tethering gives an address, never the default route (owner) |
| 667 | `remote-link-drop` | both RX | 60 s | a connection holding BAND UP drops: the key let go, one step at most, nothing replayed at a new connection |
| 668 | `remote-sessions-admin` | both RX | 240 s | an admin lists sessions and TCI clients, revokes a session (its socket closed, its token view only), forgets a TCI client (GUI restarted, planned) |
| 669 | `remote-funnel-two` | both RX | 60 s | two from the internet at once, the third refused, home still taken, a waiting one making room |
| 670 | `remote-funnel-pause` | both RX | 180 s | ten wrong keys over Funnel pause it 10 min (said on the radio), home unaffected; a GUI restart (planned) ends it |
| 671 | `remote-panel-spots` | both RX | 120 s | the cluster's spots to a Panel connection, newest first, at most every 3 s; a spot tuned on both (internet) |
| 672 | `remote-ptt-no-base` | both RX (the PTT refused, the transmitter locked) | 1200 s | the base silent: the PTT refused 'no data from the base' (owner) |
| 673 | `df-iq-server` | both RX | 180 s | the IQ server as Heimdall's on the test source: frames, IQ CLIENT, one client, FREQ/GAIN/INIT/AGC, closed with page I |
| 674 | `df-iq-slew` | both RX | 150 s | the Kraken's sticks lined up in hardware under an IQ client (a KrakenSDR) |
| 675 | `web-df-controls` | both RX | 180 s | the web DF Tune's calls: typed 24-1766 MHz, channel, presets, FOLLOW, width, AUTO, other targets, on page I |
| 676 | `web-df-settings` | both RX | 150 s | the web DF settings: Sources 2, averaging, smoothing, rate, gain, squelch, calibrate, antennas, heading |
| 677 | `web-df-layouts` | both RX | 180 s | the web DF layouts: a custom one saved and used (df_array.txt, CUSTOM), each layout used, UCA-4 on page I |
| 678 | `web-df-bearing-log` | both RX | 120 s | the bearing log's CSV: header, rows, rate, the Files page |
| 679 | `web-df-start-letgo` | both RX | 240 s | the web DF page starts x6x00-df, keeps it while it polls, releases it ~20 s after, lets the Kraken go at once |
| 680 | `web-df-gps` | both RX | 90 s | the web DF page's GPS block against gpspipe, the Bluetooth GPS choice (GPS) |
| 681 | `web-rows-save` | both RX | 120 s | the web list rows' Unsaved / Saving... / Saved, Changed on the radio meanwhile, the leave warning, Takes effect |
| 682 | `web-panel-options` | both RX | 60 s | the Panel's Light theme, colours, App mode, Fullscreen kept per browser; landscape and portrait |
| 683 | `web-panel-keys` | both RX (the keys' commands swallowed) | 60 s | the Panel's keyboard: arrows tune, Shift ten, ] volume, Space PTT, none in a field or on a Tab-reached button |
| 684 | `web-panel-mic` | both RX (the PTT refused, the transmitter locked) | 60 s | Mic on and not granted: the PTT says No TX and sends nothing |
| 685 | `web-link-bar` | both RX | 120 s | the Panel's link bar green, amber on a stalled link with its age, red when gone, green again |
| 686 | `web-link-reconnect` | both RX | 360 s | the Panel's reconnects: remote off and Turn it on, 1-2-4-8-15 s, Try now, update, unreachable, 'The radio restarted' |
| 687 | `web-link-log` | both RX | 150 s | the Panel's Log kept through a reload; a QSO sent into a gap asked about, never logged twice |
| 688 | `web-ft8-order x6100>x6200` | X6100 TX, X6200 RX | 150 s | the Panel's FT8 list order flipped and kept after a reload, on the listener's decodes of two CQs |
| 689 | `web-ft8-order x6200>x6100` | X6200 TX, X6100 RX | 150 s | the Panel's FT8 list order flipped and kept after a reload, on the listener's decodes of two CQs |
| 690 | `web-screen-keys` | both RX (the keys' commands swallowed) | 60 s | the Screen page's keyboard: F keys, knobs, volume, MFK, PTT; none in the picture list or on a Tab-reached button |
| 691 | `web-gallery-mp4` | both RX | 400 s | the https Gallery converts a screen recording to MP4 in a browser that encodes H.264, offers no Convert (and says why) in one that cannot; http points to https |
| 692 | `web-backup-wifi` | both RX (the owner there) | 120 s | each radio's own WiFi part restored: still reachable, one profile per SSID (owner) |
| 693 | `web-smartcw` | both RX (the owner plugs it) | 1500 s | SmartCW in the web menu and on port 8073 while plugged (owner) |
| 694 | `web-ptt-mute x6100>x6200` | X6100 TX, X6200 RX | 120 s | headset mute as PTT with a fake mic: sound keys, digital silence unkeys, a never-silent mic keys nothing |
| 695 | `web-ptt-mute x6200>x6100` | X6200 TX, X6100 RX | 120 s | headset mute as PTT with a fake mic: sound keys, digital silence unkeys, a never-silent mic keys nothing |
| 696 | `web-ptt-bt-headset x6100>x6200` | X6100 TX, X6200 RX (the owner's phone keys) | 900 s | a Bluetooth headset's button as PTT on the owner's phone; out of sight lets go (bt, owner) |
| 697 | `web-ptt-bt-headset x6200>x6100` | X6200 TX, X6100 RX (the owner's phone keys) | 900 s | a Bluetooth headset's button as PTT on the owner's phone; out of sight lets go (bt, owner) |
| 698 | `wl-setup` | both RX | 300 s | the Wavelog page against a stand-in on this computer: Save, Test connection, read-only and wrong keys, profiles, no connection, 40 s, another server |
| 699 | `wl-upload` | both RX | 400 s | QSOs uploaded to the stand-in once with their fields, already there, refused to failed.adi, edits, a refused key, https certificates |
| 700 | `wl-queue` | both RX | 300 s | Automatic profile waits for the radio's call's profile; the offline queue goes with the next QSO; a deleted QSO never goes |
| 701 | `wl-owner` | both RX | 60 s | the owner's own Wavelog: its version and profiles, read only (internet) |
| 702 | `btcat-civ x6100` | both RX | 240 s | the X6100's Bluetooth CAT with the X6200 as its host: unpaired refused, SDP, alias, paired in its window, every CI-V command against its state, the clients file; unpaired after |
| 703 | `civ-ptt x6100` | X6100 TX, X6200 RX | 180 s | CI-V 1C over Bluetooth: refused locked and on 14.360, keyed and unkeyed at 0.1 W on 29.600 FM, its TX meters |
| 704 | `bt-tci x6100` | both RX | 200 s | TCI over Bluetooth to the X6100: refused unpaired, 101 and the greeting paired, logged; Listen only held; TCI off closes and refuses it |
| 705 | `bt-tci-tx x6100` | X6100 TX, X6200 RX | 260 s | a Bluetooth TCI client of the X6100: asked, Always kept; its TX ended by a dropped link and by silence; the GUI restarted after (planned) |
| 706 | `tci-ask-forget x6100` | X6100 TX, X6200 RX | 90 s | a TCI client allowed always on the X6100, revoked by the admin: asked again on its open connection, nothing keyed |
| 707 | `swrscan x6100` | X6100 TX, X6200 RX | 420 s | the X6100's SWR scan opened by the owner: refused out of the band and while keyed, a 50 kHz sweep stepping in the X6200's spectrum, Stop, the dial out mid-sweep |
| 708 | `wspr-atu-rule x6100` | X6100 TX, X6200 RX | 600 s | WSPR's Hop on 40 m with the ATU on and no match stored on the X6100: RX only, nothing keyed, TX next armed |
| 709 | `btcat-civ x6200` | both RX | 240 s | the X6200's Bluetooth CAT with the X6100 as its host: unpaired refused, SDP, alias, paired in its window, every CI-V command against its state, the clients file; unpaired after |
| 710 | `civ-ptt x6200` | X6200 TX, X6100 RX | 180 s | CI-V 1C over Bluetooth: refused locked and on 14.360, keyed and unkeyed at 0.1 W on 29.600 FM, its TX meters |
| 711 | `bt-tci x6200` | both RX | 200 s | TCI over Bluetooth to the X6200: refused unpaired, 101 and the greeting paired, logged; Listen only held; TCI off closes and refuses it |
| 712 | `bt-tci-tx x6200` | X6200 TX, X6100 RX | 260 s | a Bluetooth TCI client of the X6200: asked, Always kept; its TX ended by a dropped link and by silence; the GUI restarted after (planned) |
| 713 | `tci-ask-forget x6200` | X6200 TX, X6100 RX | 90 s | a TCI client allowed always on the X6200, revoked by the admin: asked again on its open connection, nothing keyed |
| 714 | `swrscan x6200` | X6200 TX, X6100 RX | 600 s | the X6200's SWR scan opened by the owner: refused out of the band and while keyed, a 50 kHz sweep stepping in the X6100's spectrum, Stop, the dial out mid-sweep |
| 715 | `wspr-atu-rule x6200` | X6200 TX, X6100 RX | 600 s | WSPR's Hop on 40 m with the ATU on and no match stored on the X6200: RX only, nothing keyed, TX next armed |
| 716 | `wspr-beacon x6100>x6200` | X6100 TX, X6200 RX | 1000 s | WSPR opened by the owner: TX % 0 at the open, Power and TX % stepped, a 0.1 W beacon decoded and uploaded (caught here), Stop TX and closing end the next |
| 717 | `wspr-xvtr x6100>x6200` | X6100 TX, X6200 RX | 600 s | WSPR on a 2 m transverter band with a 0.1 W limit: the beacon at the limit, decoded as WSPR's 30 dBm |
| 718 | `wspr-beacon x6200>x6100` | X6200 TX, X6100 RX | 1000 s | WSPR opened by the owner: TX % 0 at the open, Power and TX % stepped, a 0.1 W beacon decoded and uploaded (caught here), Stop TX and closing end the next |
| 719 | `wspr-xvtr x6200>x6100` | X6200 TX, X6100 RX | 600 s | WSPR on a 2 m transverter band with a 0.1 W limit: the beacon at the limit, decoded as WSPR's 30 dBm |
| 720 | `tci-wakes-screen` | both, one at a time | 260 s | the screensaver on each radio ended by a TCI client's dial change (the bench's link closed meanwhile, planned) |
| 721 | `tci-vfo-knob` | both RX | 320 s | the VFO-Knob on the network turned by the owner: the dial follows over TCI |
| 722 | `sdr-rtl` | both RX | 40 s | each RTL-SDR named in lsusb, the daemon's log and page B; the kernel's musb fixes; the SDR helpers load |
| 723 | `sdr-stall-bounce` | both RX | 120 s | the daemon's stall test: the RTL's port bounced and back, once a minute at most, never 'authorized' |
| 724 | `sdr-hackrf` | both RX | 600 s | a HackRF plugged beside the X6200's RTL by the owner: opened first, named, at 2 MS/s; B's picture |
| 725 | `sdr-bladerf` | both RX | 600 s | a bladeRF on the X6200's HOST: its FPGA image missing said, put back: opened on its DC jack |
| 726 | `sdr-dmr-presets` | both RX | 150 s | B's DMR 70 CM, UHF LMR, VHF LMR presets; G's DMR CALL 441.000 receive only |
| 727 | `sdr-dsdfme` | both RX | 150 s | three dsd-fme while B listens in NFM, none a minute after WFM |
| 728 | `swrscan-axis` | both, one at a time | 600 s | SWR Scan opened by the owner, nothing sent: spans, scale, sweep, the plot inside the band list's band |
| 729 | `wspr-rx` | both RX | 1100 s | WSPR opened by the owner on both: 14.0956 at TX 0%, band keys, the knob's clamps, page 3's Go to, three hops by the schedule |
| 730 | `kbd-cwkbd-app x6100>x6200` | X6100 TX, X6200 RX | 90 s | the CW Keyboard app typed on a keyboard: a line, Backspace, the queue decoded; Esc stops, Esc again closes (needs the keyboard) |
| 731 | `kbd-cwkbd-app x6200>x6100` | X6200 TX, X6100 RX | 90 s | the CW Keyboard app typed on a keyboard: a line, Backspace, the queue decoded; Esc stops, Esc again closes (needs the keyboard) |
| 732 | `kbd-cw-line x6100>x6200` | X6100 TX, X6200 RX | 180 s | the main screen's CW line: the MFK's speed while open, keyed on 14.050 and 7.025, nothing on 14.200 or 7.100, cleared out of the segment, Esc (needs the keyboard) |
| 733 | `kbd-cw-line x6200>x6100` | X6200 TX, X6100 RX | 180 s | the main screen's CW line: the MFK's speed while open, keyed on 14.050 and 7.025, nothing on 14.200 or 7.100, cleared out of the segment, Esc (needs the keyboard) |
| 734 | `kbd-capslock-cw x6100>x6200` | X6100 TX, X6200 RX | 120 s | CapsLock+N keys a CW message, CapsLock+L logs the line, CapsLock+F's box drops the queue (needs the keyboard) |
| 735 | `kbd-capslock-cw x6200>x6100` | X6200 TX, X6100 RX | 120 s | CapsLock+N keys a CW message, CapsLock+L logs the line, CapsLock+F's box drops the queue (needs the keyboard) |
| 736 | `kbd-paddle-keys x6100>x6200` | X6100 TX, X6200 RX | 60 s | [ and ] the paddle in CW (decoded), the volume keys in USB (needs the keyboard) |
| 737 | `kbd-paddle-keys x6200>x6100` | X6200 TX, X6100 RX | 60 s | [ and ] the paddle in CW (decoded), the volume keys in USB (needs the keyboard) |
| 738 | `kbd-ptt x6100>x6200` | X6100 TX, X6200 RX | 60 s | CapsLock+Space on and off, the bench's take refused meanwhile, refused outside the bands (needs the keyboard) |
| 739 | `kbd-ptt x6200>x6100` | X6200 TX, X6100 RX | 60 s | CapsLock+Space on and off, the bench's take refused meanwhile, refused outside the bands (needs the keyboard) |
| 740 | `smartcw-keying x6100>x6200` | X6100 TX, X6200 RX | 300 s | SmartCW keying from its page in CW (decoded), nothing in USB (the owner's) |
| 741 | `smartcw-keying x6200>x6100` | X6200 TX, X6100 RX | 300 s | SmartCW keying from its page in CW (decoded), nothing in USB (the owner's) |
| 742 | `cw-beacon-refused x6100>x6200` | X6100 TX, X6200 RX | 90 s | MSG > CW's beacon refused on 27.185; one moved there in its pause sends nothing more |
| 743 | `cw-beacon-refused x6200>x6100` | X6200 TX, X6100 RX | 90 s | MSG > CW's beacon refused on 27.185; one moved there in its pause sends nothing more |
| 744 | `tx-net-links x6100>x6200` | X6100 TX, X6200 RX | 300 s | Zello's link keys on 28.400, never on 27.185 (the owner's account and voice) |
| 745 | `tx-net-links x6200>x6100` | X6200 TX, X6100 RX | 300 s | Zello's link keys on 28.400, never on 27.185 (the owner's account and voice) |
| 746 | `digi-moni-muted x6100>x6200` | X6100 TX, X6200 RX | 120 s | FT8 overs at VOL 0 and 4: the TX monitor silent at 0 (the owner listens: LOOK) |
| 747 | `digi-moni-muted x6200>x6100` | X6200 TX, X6100 RX | 120 s | FT8 overs at VOL 0 and 4: the TX monitor silent at 0 (the owner listens: LOOK) |
| 748 | `rade-over x6100>x6200` | X6100 TX, X6200 RX | 180 s | RADE: Rec dropped under a PTT, over ready, refused with no call, sent at 0.5 W and decoded with the call, Stop, Discard |
| 749 | `rade-over x6200>x6100` | X6200 TX, X6100 RX | 180 s | RADE: Rec dropped under a PTT, over ready, refused with no call, sent at 0.5 W and decoded with the call, Stop, Discard |
| 750 | `winlink-disc x6100>x6200` | X6100 TX, X6200 RX | 120 s | Pat's ARDOP call then a clean disconnect's DISC: the other radio's ARDOP hears it and never keys |
| 751 | `winlink-disc x6200>x6100` | X6200 TX, X6100 RX | 120 s | Pat's ARDOP call then a clean disconnect's DISC: the other radio's ARDOP hears it and never keys |
| 752 | `cwtrainer-saver x6100` | X6100 keyed at 0 W (train), X6200 RX | 420 s | the CW Trainer's Calls answered by TCI keep the screensaver away (the bench's link closed), its wait lets it come, an answer ends it |
| 753 | `cwtrainer-saver x6200` | X6200 keyed at 0 W (train), X6100 RX | 420 s | the CW Trainer's Calls answered by TCI keep the screensaver away (the bench's link closed), its wait lets it come, an answer ends it |
| 754 | `swr-load x6100` | X6100 TX 0.1 W into the owner's mismatched load, X6200 RX | 300 s | a mismatched load (the owner's): the SWR protection stops each PTT, nothing locked; TUNE stands aside |
| 755 | `swr-load x6200` | X6200 TX 0.1 W into the owner's mismatched load, X6100 RX | 300 s | a mismatched load (the owner's): the SWR protection stops each PTT, nothing locked; TUNE stands aside |
| 756 | `tx-base-hold x6100` | X6100 keyed by the owner's hand mic at 0 W (the hold), X6200 RX | 300 s | the owner's hand mic PTT on 27.185: 0 W, its words, the listener quiet, the settings kept |
| 757 | `tx-base-hold x6200` | X6200 keyed by the owner's hand mic at 0 W (the hold), X6100 RX | 300 s | the owner's hand mic PTT on 27.185: 0 W, its words, the listener quiet, the settings kept |
| 758 | `atu-giveup x6100` | X6100 TX (the owner's ATU tune into a dummy load, then TUNE 0.1 W), X6200 RX | 400 s | the owner's ATU tune into a dummy load ends in receive, its words and base log; TUNE after it |
| 759 | `atu-giveup x6200` | X6200 TX (the owner's ATU tune into a dummy load, then TUNE 0.1 W), X6100 RX | 400 s | the owner's ATU tune into a dummy load ends in receive, its words and base log; TUNE after it |
| 760 | `ext-tune-atu x6100` | X6100 TX (TUNE 2 W into the owner's dummy load), X6200 RX | 400 s | TUNE 2 W switches the ATU off and the ATU on stops it; at 1 W the ATU left on (the owner's dummy load) |
| 761 | `ext-tune-atu x6200` | X6200 TX (TUNE 2 W into the owner's dummy load), X6100 RX | 400 s | TUNE 2 W switches the ATU off and the ATU on stops it; at 1 W the ATU left on (the owner's dummy load) |
| 762 | `voice-rec-hand-mic x6100` | X6100 RX (MSG > Voice records its hand mic), X6200 RX | 400 s | MSG > Voice records the hand mic (250-3000 Hz); unplugged: 'No audio' (the owner's) |
| 763 | `voice-rec-hand-mic x6200` | X6200 RX (MSG > Voice records its hand mic), X6100 RX | 400 s | MSG > Voice records the hand mic (250-3000 Hz); unplugged: 'No audio' (the owner's) |
| 764 | `cwtrainer-key-modes` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | the owner's paddle in each KEY mode with the CW Trainer open: TEST decoded |
| 765 | `paddle-tinymidi` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | the TinyMIDI paired: TEST decoded, a volume key in USB, a touch stops a message |
| 766 | `paddle-usb-keys` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | a Vail adapter: taken, TEST decoded, named on PADDLE, a press stops a message |
| 767 | `paddle-usb-mouse` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | a mouse-type paddle taken and decoded; an ordinary mouse not |
| 768 | `paddle-usb-midi` | each in turn keyed at 0 W (train) by the owner, the other RX | 600 s | a USB MIDI paddle: taken, TEST decoded |
| 769 | `paddle-usb-serial` | each in turn keyed at 0 W (train) by the owner, the other RX | 600 s | a USB serial paddle with Serial port on: taken, TEST decoded; off by default |
| 770 | `paddle-usb-iambic` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | Iambic A and B squeezes and K kept K, decoded |
| 771 | `paddle-learn-swap` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | PADDLE's Learn saves the codes; Swap reverses dit and dah |
| 772 | `smartcw-plug` | both RX | 600 s | SmartCW plugged: its own network (route and DNS kept), its page on 8073, the menu, no serial paddle, named on PADDLE |
| 773 | `qrss3-freq` | both, one at a time, receive only (the GUI restarted, planned) | 240 s | QRSS3's Freq moved 20 Hz by the MFK, 80 m's untouched, kept over a restart |
| 774 | `qrss3-refusals` | both, one at a time (TX 0.1 W only if a refusal went missing) | 240 s | QRSS3 refused on 20 m, with LOCK, split, XIT, in USB: its words, nothing keyed |
| 775 | `smeter-att-supply x6200` | X6200 RX | 300 s | the X6200's ATT figure on battery: the meter's step and return over the owner's supply pull and plug (LOOK) |
| 776 | `tx-settings-base` | both RX | 150 s | Settings' TX Cal, Audio and Info follow each base's caps; Baseband the base's version |
| 777 | `tx-test-base x6100` | X6100 RX | 120 s | the X6100's test base recognised, its start settings (the owner's base) |
| 778 | `tx-wr12-inhibit x6200` | X6200 RX (PTT and TUNE refused, the Sentry's hold on) | 60 s | the WR12 receiving: PTT and TUNE refused naming it, nothing keyed (needs the WR12) |
| 779 | `sdr-tx-daemon` | both RX (a test daemon's transmitter is a file) | 60 s | the SDR daemon's own TX table: 151.000 refused, 2 m, 1.25 m, 70 cm keyed into a file |
| 780 | `sdr-tx-gui` | both RX | 60 s | G's SDR channels: 146.520 may send, 151.000 and South Korea's ranges refused (needs a HackRF or bladeRF on HOST) |
| 781 | `tx-trainer-table x6200` | X6200 keyed at 0 W (train), X6100 RX | 90 s | the X6200's base table open for its trainer on 9.500, shut on 100.000 where Start is refused |
| 782 | `birdie-cal-hold` | both RX (receivers stepped, declared) | 900 s | Birdie Cal holds both bases: nothing keyed, VFOs back, the X6200's table shut and opened; the scan at x1 whatever the zoom, its width back after |
| 783 | `tx-no-base-data` | each in turn, keyed at 0 W if not refused (the Sentry's hold) | 240 s | right after a GUI restart: PTT, TUNE, rigctl T 1 refused for no data from the base (LOOK if the window is missed) |
| 784 | `tx-no-base-data-midrun` | both RX | 120 s | tools/base_guard's host test; the radios' base logs' no-data lines |
| 785 | `ext-tune-sessions` | both RX (TUNE refused, the Sentry's hold on) | 90 s | TUNE refused to an unpaired connection, a receive-only session and under a TCI client's control |
| 786 | `rade-reporter` | both RX | 240 s | FreeDV Reporter on qso.freedv.org (a test locator), its message saved, gone with RADE (the owner's internet) |
| 787 | `winlink-guard` | both RX | 180 s | Pat's mailbox: Host, Origin, Funnel refused, its CSP, the sockets' Origin check, a crafted message shown as text |
| 788 | `winlink-telnet` | both RX | 420 s | Pat's Telnet session Done with the owner's account; the gateway list kept on the card |
| 789 | `winlink-voacap` | both RX | 300 s | pat rmslist -q: 40 m's gateways with VOACAP's quality |
| 790 | `winlink-cli` | both RX | 120 s | x6100-winlink status, Pat's nice, the radio file, the password's place, calls home off |
| 791 | `winlink-xara-call` | both RX | 300 s | XARA refused with N0CALL and an SSID past -19, running with the radio's call (8300/8301) |
| 792 | `sentry-view-f3` | both RX | 90 s | A's F3 SPLIT then the SDR's view, tuned back to SPLIT; B's F3 to the X6200's, tuned back to the SDR's; each half HEARD/MUTED |
| 793 | `sentry-b-receiver` | both RX | 60 s | page B: the title, RECEIVER's model, TUNED's 2 MHz span, the device's rate in rtlspec.log; B's channel kept inside the device's range |
| 794 | `sentry-vol-per-radio` | both RX | 90 s | VOL on A the X6200's volume, on B the stick's (rtl_vol, the legend naming it), each kept |
| 795 | `sentry-b-meteor` | both RX | 900 s | a real Meteor-M2-2 pass replayed into B's daemon: LOCK and LINES, F3 held's views, the pictures saved in /mnt/meteor |
| 796 | `sentry-b-wx-alert` | both RX | 300 s | a SAME weekly test replayed on WX1: /mnt/wx_alerts.log and WX ALERT in the titles; the GUI restarted after (planned) |
| 797 | `sentry-b-sdr-choice` | X6200 RX | 300 s | two SDRs or more (the owner plugs them): B's question with serials and USB places, asked once; F4 held turned opens another |
| 798 | `sentry-b-watch-refused` | both RX | 40 s | F4 held on B with no spare RTL: NO RTL FREE, nothing started |
| 799 | `sentry-b-watch-kraken` | X6200 RX | 300 s | the Kraken's spare RTL: F4 held on B watches WX1 (a -W daemon, its log, /mnt/rtl_watch, 'W 162.550'); again: dropped |
| 800 | `sentry-b-hackrf` | X6200 RX (HackRF 70 cm) | 240 s | the HackRF's carrier into B's RTL on 433.920: SNR over 10, the squelch opening and shutting; B's F1 scan in SCANNER stopping there, C LOG gaining it |
| 801 | `sentry-b-sql-gain` | both RX | 240 s | B's squelch SQUELCHED on a quiet channel, the gain's steps moving the GAIN figure and the stick's level, the gain kept over a restart (planned) |
| 802 | `sentry-stick-hotplug` | X6200 RX | 420 s | the owner pulls B's stick and plugs it back: RECEIVER says why, what is heard unchanged, heard again |
| 803 | `c-log-seeded` | both, one at a time | 1100 s | C LOG seeded over a restart (planned): RDS names the FM entry; F4 SCAN visits the entries at the dwell, off gives back LISTEN, a pick stops it; put back over a restart |
| 804 | `e-scan-all` | both, one at a time | 400 s | E's EMERGENCY SCAN ALL: A's twelve in order, B's on the line with an SDR; C LOG put back |
| 805 | `e-listen-f5` | both RX | 60 s | E's F5 LISTEN round: Auto, X6200, the SDR, All (TCI audio) and Auto giving back what was heard |
| 806 | `sentry-scroll-bars` | both RX | 60 s | E's and D's scroll bars: the thumb down with the MFK and back |
| 807 | `gps-no-gps` | both RX | 40 s | F > GPS with no GPS: LINK NONE, USES the locator; the phone's position: USES it |
| 808 | `airspace-centre` | both RX | 60 s | AIRSPACE's head: QTH, the phone's position at a test place, QTH again |
| 809 | `gps-fix` | X6200 RX | 90 s | the Bluetooth GPS's fix: the GPS panel, the titles' GPS tag, AIRSPACE's centre, page I's heading row |
| 810 | `g-sdr-rx` | both RX | 180 s | G on 446.000 through the SDR: the SDR heard, 5 kHz a click, kept over a restart (planned); page A: the X6200 heard |
| 811 | `g-sdr-signal` | X6200 RX (HackRF 70 cm) | 90 s | G on 446.000 with the HackRF's FM tone: SNR over 10, SIGNAL, the picture moving |
| 812 | `g-sdr-arm` | X6200 RX (SDR armed, never keyed) | 300 s | a HackRF/bladeRF on HOST: A/B arms it (the X6200 receive only), F3's TX gain steps, kept over a restart without AMP, locked again |
| 813 | `g-sdr-tx-file` | X6200 RX (nothing on the air) | 120 s | the daemon's test device: refusals, the 2 s idle end, FM deviation, tones, ramps and bandwidth analysed |
| 814 | `sentry-both-speaker` | both RX | 40 s | LISTEN BOTH on the speaker: play mode; the X6200: none |
| 815 | `sentry-both-headphones` | X6200 RX | 180 s | BOTH on Bluetooth headphones: the legend's two levels, play 0; headphones off: play 1 |
| 816 | `pool-panel-one` | both RX | 60 s | the SDR POOL panel with one SDR: B's row, F2 refused on B's own, F3 hear and mute, F4 NO RTL FREE |
| 817 | `pool-speaker-player` | both RX | 60 s | the RX recorder over B's player: play 1 again within a second of its stop |
| 818 | `pool-hub-poll` | X6200 RX | 10 s | hub_poll_ms 1000, no shared bulk-in queue in dmesg |
| 819 | `airspace-kraken` | X6200 RX | 400 s | the Kraken: the pool's rows, AIRSPACE's spares (five streams), one left closed, page I's rows, the pool panel's keys |
| 820 | `airspace-forget` | both RX | 480 s | AIRSPACE: F5 held forgets the list, it fills again |
| 821 | `acars-view` | both RX | 700 s | AIRSPACE F5: ACARS with messages, F5: ADS-B again |
| 822 | `airspace-auto-open` | X6200 RX | 400 s | the GNS 5890 alone (the owner): AIRSPACE opens at the start, not again after page A |
| 823 | `airspace-gns-rtl` | X6200 RX | 400 s | the GNS 5890 and the RTL: asked once which, F4 LISTEN's steps, BOTH, the GNS listening while closed |
| 824 | `df-cal` | both RX | 120 s | page I's test source: F4 calibrates (cals up, age reset), F4 held steps the interval |
| 825 | `df-antcal-source` | both RX | 120 s | the antenna side taken on the test source: /mnt/df_antcal.txt gains a line, Forget removes it |
| 826 | `df-antcal-hackrf` | X6200 RX (HackRF 70 cm) | 300 s | the Kraken and the HackRF at a known bearing: ANT CAL's fit before and after, kept, forgotten |
| 827 | `pool-reassign` | X6200 RX | 420 s | two SDRs (the owner): B's stick out a moment kept, out for good replaced by the other |
| 828 | `sentry-mouse` | X6200 RX | 480 s | the Rii X1's touchpad (the owner): a C LOG row clicked, E's bar clicked, NIFOG scrolled by clicks |
| 829 | `scanner-quiet` | both RX | 90 s | the Scanner on CB: muted all the while it looks, not paused or closed |
| 830 | `timesig-decode` | both RX | 320 s | WWV at the real UTC fed in (rxwav hook) or off the air: the time decoded, 'timesig:' logged, the NTP clock left alone |
| 831 | `navtex-dsc` | both RX | 2500 s | NAVTEX on 518 kHz and DSC on 2187.5 fed tools/navtex's message and call (rxwav), else off the air on the X6200 (the owner's antenna): text, a call, Save in the web's Files |
| 832 | `e-scan-stop x6100>x6200` | X6100 TX, X6200 RX | 120 s | EMERGENCY's SCAN ALL stops on 14.300 while the other talks, logs MMSN 20 M |
| 833 | `e-scan-stop x6200>x6100` | X6200 TX, X6100 RX | 120 s | EMERGENCY's SCAN ALL stops on 14.300 while the other talks, logs MMSN 20 M |
| 834 | `psk-scrollback x6100>x6200` | X6100 TX, X6200 RX | 150 s | PSK's Text: 3 back, kept as lines come, newest held, the knob back to tuning after 8 s |
| 835 | `psk-scrollback x6200>x6100` | X6200 TX, X6100 RX | 150 s | PSK's Text: 3 back, kept as lines come, newest held, the knob back to tuning after 8 s |
| 836 | `wefax-tilt x6100>x6200` | X6100 TX, X6200 RX | 330 s | a leaning chart over three overs: saved leaning; Tilt set against it, the chart again: saved straight; Align follows |
| 837 | `wefax-tilt x6200>x6100` | X6200 TX, X6100 RX | 330 s | a leaning chart over three overs: saved leaning; Tilt set against it, the chart again: saved straight; Align follows |
| 838 | `scancfg-tap-mark x6100>x6200` | X6100 TX, X6200 RX | 240 s | the mouse's two clicks on the carrier in the X6200's A: marked, then held there |
| 839 | `jtty-capslock x6200>x6100` | X6200 TX, X6100 RX | 240 s | CapsLock+1 on the Rii X1 sends JTTY's first macro, the other decodes it |
| 840 | `bt-adapter-card` | both RX | 40 s | Settings > Bluetooth's ADAPTER card: Status and Address as bluetoothctl show has them (read only) |
| 841 | `bt-pairing-countdown` | both RX | 230 s | the pairing window opened as its switch does: counted down on the page, open in BlueZ, closed by itself after 3 minutes |
| 842 | `bt-settings-mfk` | both RX | 90 s | Settings > Bluetooth by the MFK (the focus hook): Pairing pressed twice, Scan |
| 843 | `walkie-knob-mem` | both RX | 80 s | the walkie's Main knob steps channels: channel 2 to 3 and back on, a step off |
| 844 | `mfk-inner-ring x6200` | both RX | 45 s | the X6200's MFK inner ring (its own input device) chooses the control, the outer ring changes it without a press |
| 845 | `handmic-remote` | both RX | 100 s | the hand mic's UP/DOWN (channels, LOCK, held: band) and V/M by the remote's hkey |
| 846 | `handmic-owner x6100` | both RX | 600 s | the owner presses the X6100 mic's keys: bands, F-INP, LOCK, F1, MODE, XFC, SPCH, FIL, GENE, NW |
| 847 | `handmic-owner x6200` | both RX | 600 s | the owner presses the H-22's keys: bands, #, LOCK, F1, MODE, VOL+/-, A/B, BAND UP/DOWN |
| 848 | `keys-paddle-owner` | both RX | 400 s | a USB paddle the owner plugs in: the log, the PADDLE card, Learn (the focus hook) |
| 849 | `field-spot-preview` | both RX | 120 s | Field Ops' Spot once with a CB call: 'Spot?' and its preview, back to Spot 5 s later, nothing posted |
| 850 | `field-spot-post` | TX by the owner (their own activation's overs), the other RX | 1800 s | the owner's real POTA activation watched: Spot, the cluster spot, Re-spot after a QSY, the QRT |
| 851 | `field-qrz-nolog` | both RX | 60 s | Field Ops' Upload QRZ with no log: 'No log to upload' |
| 852 | `field-qrz-upload` | both RX | 150 s | Upload QRZ of the owner's log (their word): 'QRZ: N sent, M already there' |
| 853 | `field-bands-rbn` | both RX | 120 s | Field Ops' Bands tile: counts and activity read, the RBN connected while Field Ops is open (Back to its home too), closed with it |
| 854 | `field-rec-cq` | both RX | 400 s | Rec CQ with the owner's voice: saved, 60 s at most, listed in MSG > Voice |
| 855 | `ft8-auto-sync-air` | both RX | 420 s | FT8's Auto Sync fed recorded 20 m slots (rxwav), else on an antenna: five stations or more, NTP keeps the clock |
| 856 | `ft8-auto-pota-air x6200` | X6200 TX (the owner's own FT8 on an antenna), X6100 RX | 1800 s | Auto answers a POTA activator first among callers (the owner's CQ, watched) |
| 857 | `kbd-shortcuts` | both RX | 150 s | the Bluetooth keyboard's Shortcuts off and on: [ ] { } arrows, Scroll Lock, Print Screen, - =, f, CapsLock's chords |
| 858 | `kbd-layout` | both RX | 150 s | the Bluetooth keyboard's layouts in a text window: German 'zy@', US 'yz', French with Caps Lock '12' |
| 859 | `kbd-mouse` | both RX | 90 s | the Rii's touchpad as a mouse: the wheel the MFK, right ESC, left a tap on F4 |
| 860 | `bt-keyboard-repair` | both RX | 400 s | the keyboard's menu (Disconnect, Connect, Forget), Scan tags it, paired again with its code (the focus hook, the owner's hands) |
| 861 | `bt-headphones` | both RX | 600 s | headphones paired by the MFK: RX loopback, A2DP only, the speaker muted, Volume, RX off/on, Connect at startup, Disconnect, forgotten |
| 862 | `bt-pc-audio` | both RX | 600 s | a PC paired and playing: its audio dropped, no sink to it (LOOK: what the PC shows) |
| 863 | `bt-cat-client` | both RX | 600 s | a PC on Bluetooth CAT: counted, '1 connected' on the card (LOOK: the FA; reply, the icon) |
| 864 | `btgps-fix` | both RX | 450 s | the Bluetooth GPS: btgps-ctl connected, the pty, gpsd's 3D fix at 10 Hz, the GPS tag |
| 865 | `btgps-backoff` | both RX | 600 s | the GLO 2 off: tries further apart each time; on: connected within the wait |
| 866 | `js8-show x6100>x6200` | X6100 TX, X6200 RX | 300 s | JS8 at 0.1 W: a heartbeat, a CQ and a directed text; the listener's Show All, No HB, Directed, Stations, Clear |
| 867 | `js8-show x6200>x6100` | X6200 TX, X6100 RX | 300 s | JS8 at 0.1 W: a heartbeat, a CQ and a directed text; the listener's Show All, No HB, Directed, Stations, Clear |
| 868 | `js8-aprs x6100>x6200` | X6100 TX, X6200 RX | 150 s | JS8 at 0.1 W: APRS > Spot my grid (a test locator): the listener decodes '@APRSIS GRID' |
| 869 | `js8-aprs x6200>x6100` | X6200 TX, X6100 RX | 150 s | JS8 at 0.1 W: APRS > Spot my grid (a test locator): the listener decodes '@APRSIS GRID' |
| 870 | `js8-relay-air x6100>x6200` | X6100 TX, X6200 RX | 360 s | JS8 at 0.1 W through the owner's third station: the listener gets the text from the relay |
| 871 | `js8-relay-air x6200>x6100` | X6200 TX, X6100 RX | 360 s | JS8 at 0.1 W through the owner's third station: the listener gets the text from the relay |
| 872 | `js8-translate x6100>x6200` | X6100 TX, X6200 RX | 420 s | JS8 at 0.1 W, the listener in Dutch: English texts translated by itself (GhostNet) and on Translate |
| 873 | `js8-translate x6200>x6100` | X6200 TX, X6100 RX | 420 s | JS8 at 0.1 W, the listener in Dutch: English texts translated by itself (GhostNet) and on Translate |
| 874 | `ghostnet-mine-english x6100>x6200` | X6100 TX, X6200 RX | 420 s | JS8 at 0.1 W, the sender in Spanish: its text into English at the first OK, sent at the second |
| 875 | `ghostnet-mine-english x6200>x6100` | X6200 TX, X6100 RX | 420 s | JS8 at 0.1 W, the sender in Spanish: its text into English at the first OK, sent at the second |
| 876 | `bt-cw-headphones x6100>x6200` | X6100 TX, X6200 RX | 120 s | CW at 0.1 W with BT headphones on the sender: its sidetone's level on them (X6100 full scale, X6200 about -89 dBFS) |
| 877 | `bt-cw-headphones x6200>x6100` | X6200 TX, X6100 RX | 120 s | CW at 0.1 W with BT headphones on the sender: its sidetone's level on them (X6100 full scale, X6200 about -89 dBFS) |
| 878 | `scr-brightness-vol` | both RX | 60 s | VOL 2:2's Brightness on the VOL knob: 0 kept lit, the dim level lowered with it, never off; +5 |
| 879 | `scr-saver-wake` | both RX | 260 s | no remote client: the screensaver's first knob turn only wakes, the next tunes; a dark screen lights and tunes at the first |
| 880 | `scr-saver-activity` | both RX | 320 s | no remote client: TCI's and rigctl's frequency every 30 s keep the screensaver away 3 min; it comes a minute after |
| 881 | `scr-language` | both RX | 240 s | Settings > Display > Language: Español, Français, Nederlands, 简体中文 at once (params, log, the tab keys), English again |
| 882 | `scr-language-po` | both RX | 240 s | /mnt/i18n/es.po used before the image's (its marker on the keys, a missing text in English), read again when chosen again |
| 883 | `scr-encoder-led` | both RX | 60 s | the knob mark's LED goes from RIT to XIT, and with the MFK's choice |
| 884 | `scr-font` | both, one at a time | 200 s | Font kept by the Sentry's own ('this theme has its own'), taken at once under RF.Guru |
| 885 | `scr-look-swr-wspr` | X6100 TX, X6200 RX, then X6200 TX, X6100 RX (TX locked, nothing keyed) | 150 s | SWR scan and WSPR opened by their keys at 0.1 W gates, photographed, closed; gold on black, alike |
| 886 | `scr-first-start` | both RX | 120 s | the first-start guide started from Settings > General: win 'First start'; gold on black, alike |
| 887 | `scr-look-sentry-i` | both RX | 90 s | page I with the test source on both: gold on black, alike |
| 888 | `scr-wr12-tag` | both RX | 40 s | X6200: 'WR12' in the strip with its WR12 on, gone off (needs the WR12 on HOST) |
| 889 | `scr-wr12-setup` | both RX | 80 s | X6200: the WR12 found, set up, in its bypass; gpsd away from its port (needs the WR12) |
| 890 | `scr-wr12-receive` | both RX | 60 s | X6200 on 145.500 through its WR12: tuned, out of its bypass, rigctl keeps the dial, RIT taken; HF: bypass again (needs the WR12) |
| 891 | `scr-wr12-tone` | both RX (the HackRF sends into the X6200) | 60 s | the HackRF's tone at 145.501 rises at +1 kHz through the WR12 (the owner's hackrf profile) |
| 892 | `scr-status-bt` | both RX | 40 s | the Bluetooth, Note and Keyboard icons follow each radio's Bluetooth (the owner's devices) |
| 893 | `scr-status-gps` | both RX | 40 s | the arrow follows gpsd's fix (the owner's GPS) |
| 894 | `scr-status-dx` | both RX | 200 s | the DX icon in colour with the cluster connected, spots on the remote (the owner's internet) |
| 895 | `scr-rec-monitor` | both RX | 60 s | a screen recording: the X6100's monitor raised to 30 and back, the X6200's kept |
| 896 | `scr-rec-sd-space` | both RX | 900 s | Screen rec: 'no SD card' on a RAM folder, 'SD card full' at 30 MB, the low-space notices and the auto-stop at 50 MB with the file closed |
| 897 | `scr-rec-saver-dark` | both RX | 300 s | recording with no client: no screensaver; Screen off: the GUI still drawn into the file |
| 898 | `scr-rec-split` | both RX | 760 s | File length 5 min: an 11 min recording in three files 5 min apart, 'Saved 3 files' |
| 899 | `scr-knob-agc-step` | both RX | 120 s | AGC, PRE, ATT and Step on the MFK: AGC stops at Auto and Off, Step at the Tuning steps' ends, PRE and ATT switch |
| 900 | `scr-lock-hold` | both RX | 30 s | X6100: LOCK held to its countdown, let go: 'no restart', none |
| 901 | `scr-band-default` | both RX | 120 s | bands with no mode saved: 60 m USB, 80 m LSB, 15 m USB, broadcast AM; X6200 100 MHz WFM, 125 MHz AM |
| 902 | `scr-speaker-mode` | both RX | 90 s | Settings > Audio's Speaker mode switched and back (params spmode) |
| 903 | `scr-play-rec-gain` | both RX | 180 s | Settings > Audio's Play and Rec gain: params follow, a Recorder take's level follows Rec gain |
| 904 | `scr-boot-sound` | both, one at a time | 900 s | Boot sound CQ CQ saved; the owner restarts each radio and says whether it played |
| 905 | `scr-vox x6100>x6200` | X6100 TX, X6200 RX | 300 s | VOX keyed by the owner's voice at 0.1 W, let go after Delay 1 s and 2 s |
| 906 | `scr-vox x6200>x6100` | X6200 TX, X6100 RX | 300 s | VOX keyed by the owner's voice at 0.1 W, let go after Delay 1 s and 2 s |
| 907 | `scr-needle-lamp` | both RX | 110 s | the needle's lamp lights its dial in Classic, off leaves it dark; the Sentry theme keeps its own dial |
| 908 | `scr-wf-levels` | both RX | 120 s | the waterfall brighter with Auto's offset up and with low manual levels |
| 909 | `scr-cluster-overlay` | both RX | 240 s | the cluster's spots on the Cluster column, gone when off (the owner's internet) |
| 910 | `scr-buttons-light` | both, one at a time | 600 s | Buttons brightness Off, On, Temporarily On: params follow, the owner sees the key lights so |
| 911 | `scr-decoder-text` | both RX | 90 s | Decoder text Compact: the FT8 list's text smaller; FT8/FT4 info's choices taken |
| 912 | `scr-broadcast-names` | both RX | 60 s | a broadcaster on the air now: 'BC' and its name in the strip; off: gone |
| 913 | `scr-birdie-marks` | both, one at a time | 200 s | Birdies through the web Display page read back; the marks on the main screen (GUIs restarted for a test list) |
| 914 | `scr-smeter-cal` | both RX | 260 s | Per band S-meter cal: its panel names 40m CW and SSB, both rows +24 then +28, 41 m broadcast untouched, the reading 4 dB up over S1 |
| 915 | `scr-settings-nav` | both RX | 150 s | Settings' tab pages by APP, the MFK's ends on General, TX AUDIO only where the base has it |
| 916 | `scr-country` | both RX | 60 s | Country DE, JP, US: pos_get and Band plan Auto's region follow (no locator) |
| 917 | `scr-charger` | both RX | 240 s | Charger Off, On, Shadow: params follow; the X6200 says charging with On alone |
| 918 | `plook-sentry-pages` | both RX | 260 s | the X6100 made like the X6200, then the Sentry's pages A-H on both within 25 s each, photographed together: gold on black, alike; its own settings back |
| 919 | `plook-classic` | both RX | 120 s | F SYSTEM > CLASSIC RADIO on both: page '' and window '', the pair alike (status row, meter, strip, waterfall, buttons); back by APP's Sentry tile; START IN as found |
| 920 | `plook-vol-press` | both RX | 150 s | VOL short and held: Time Signal and FT8's CQ Modifier box open, nothing typed; on the main screen ESC ends the walk; held, one press |
| 921 | `plook-region-plan` | both RX | 240 s | Region 1, 2, 3: the band list's edges, 7.250's band, the PSK and Olivia lists, the Bands app's 40/80 m phone dials; all as found after |
| 922 | `plook-screen-rec` | both RX | 200 s | APP 3:6 Screen rec 20 s on each: Saved, one AVI MJPEG 800x480 8 fps mono, listed in the Gallery and made an MP4 by its converter; removed |
| 923 | `plook-keys-long` | both RX | 200 s | GEN's long press Screen rec (a recording, saved); APP, KEY, MSG, DFN, DFL held with WF 3D on/off switch it; keys put back |
| 924 | `plook-keys-top` | both RX | 120 s | A/B pressed and held (X6100 PRE too) with WF 3D on/off: wf_3d switches, VFO stays; Reset to own: A/B swaps the VFOs again |
| 925 | `plook-keys-user` | both RX | 90 s | the USER page's F1 given WF 3D on/off, shown by APP 4:6's User keys: F1 switches wf_3d and back |
| 926 | `plook-keys-mic` | both RX | 900 s | each hand mic key (F1, F2, long; the X6200's F3) given WF 3D on/off and pressed by the owner: wf_3d switches |
| 927 | `plook-mic-moni` | both RX | 120 s | Input Built-in/Hand/Auto in the state's mic, the gains kept; Moni 0 by default, 5 sent with the volume up, 0 with the speaker off or the volume 0 |
| 928 | `plook-walkie-mic` | both RX | 90 s | the walkie's microphone in the state's mic while its screen is up, Audio's input unchanged, Audio's again after |
| 929 | `plook-power-display` | both RX | 90 s | Power display % + time, Volts, Alternate (5 s), % + V read at the top right |
| 930 | `plook-smeter-type` | both RX | 90 s | S-meter Needle against Bars changes the meter; under VISION the meter row stays bars |
| 931 | `plook-theme-switch` | both RX | 240 s | no Legacy or RS offered; every theme applied at once: read back, the screen changed, the same GUI pid, params.db |
| 932 | `plook-theme-buttons` | both RX | 400 s | each built-in theme: three button pages, one text size (VISION per button, bigger; Amber Trey one line) |
| 933 | `plook-theme-layouts` | both RX | 420 s | Black Metal and Total Black's rows, scales and capitals, Total Black's pure black; VISION's meter row, type and Field Ops' 5.5 tiles; Amber Trey's strip, UTC time, one-line buttons, no 3D rows |
| 934 | `plook-theme-files` | both RX | 120 s | /mnt/themes/QBenchTheme.json and themes/Codec copied: offered, chosen, drawn; removed after |
| 935 | `plook-wf-3d` | both RX | 200 s | the 3D waterfall's depth, tilt, floor, range and peaks change it; glide Off takes less CPU; the colours under RF.Guru |
| 936 | `plook-wf-line-zoom` | both RX | 120 s | the VFO line on/off; zoom with the waterfall moves the scale on zoom 2, off it does not; Smooth scroll taken |
| 937 | `plook-saver-tx x6100>x6200` | X6100 TX, X6200 RX | 300 s | no rain on the air past the minute, the minute from the key-up, the GUI back 1 s into a TX, Screen off on time all the same |
| 938 | `plook-saver-tx x6200>x6100` | X6200 TX, X6100 RX | 300 s | no rain on the air past the minute, the minute from the key-up, the GUI back 1 s into a TX, Screen off on time all the same |
| 939 | `plook-ft8-info x6100>x6200` | X6100 TX, X6200 RX, then both (a QSO) | 360 s | the X6200's FT8 list in km, mi, none for Country; the Panel's mi; Saved QSO in each one's unit |
| 940 | `plook-ft8-info x6200>x6100` | X6200 TX, X6100 RX, then both (a QSO) | 360 s | the X6100's FT8 list in km, mi, none for Country; the Panel's mi; Saved QSO in each one's unit |
| 941 | `plook-smeter-am-wfm x6100>x6200` | X6100 TX, X6200 RX | 90 s | the X6100's AM carrier at 0.1 W: the X6200's S-meter in USB, AM, SAM and WFM within 6 dB, back after |
| 942 | `plook-tx-audio-card x6100>x6200` | X6100 TX, X6200 RX | 240 s | the TX AUDIO card hidden on the X6200 and on Xiegu's base; on a patched base its TX filter heard in a sweep at 0.1 W |
| 943 | `plook-btgps` | both RX | 300 s | Settings > Bluetooth's GLO 2: GPS for gpsd on, connected, named on /api/btgps, tagged GPS, the DF page's GPS block; as found after (the owner's GPS) |
| 944 | `nets-cluster-alerts` | both RX | 900 s | cluster alerts: '*/MM', bands and mode, past the filters, popup off and on with beep, MFK tunes, the app's magenta ALERT rows (internet) |
| 945 | `nets-cluster-band-list` | both RX | 300 s | the Cluster app's band list: frequency order round the VFO row, the 3 kHz rows, the green '*', Tune on the nearest, following the dial (internet) |
| 946 | `nets-cluster-column` | both RX | 420 s | the cluster column: title, rows of kHz/call/mode/age, age colours, Time order newest on top, both MFK items only while shown (internet) |
| 947 | `nets-cluster-default-servers` | both RX | 120 s | no server lines: the fifteen public clusters, DXFUN in use on the web, the GUI and the app's Server list (link off) |
| 948 | `nets-cluster-legacy-bands` | both RX | 180 s | a v0.3.7 band filter: 4 m/2 m/70 cm off on the web and in Settings, turned on by number (2, 70) |
| 949 | `nets-cluster-filters-apply` | both RX | 420 s | CW and one band from the web: the list, the column, the waterfall, the app; no mode refused; the last mode and band stay on in Settings (internet) |
| 950 | `nets-cluster-link-off` | both RX (each GUI restarted, planned) | 300 s | Link Off from the web kept over a GUI restart, no spot list meanwhile; put back on |
| 951 | `nets-cluster-status-line` | both RX | 360 s | the app's status line read against the web's Link card: off, connecting, logged in, retrying, no callsign (internet) |
| 952 | `nets-cluster-refused-wait` | both RX | 600 s | a second login with the radio's call from the bench computer: 'retry in 30 min'; a -2 login at once (internet) |
| 953 | `nets-cluster-server-select` | both RX | 150 s | the app's Server list: MFK and press use the next server (cluster.conf, the link's server), the list kept open, Server closes it (link off) |
| 954 | `nets-cluster-wf-colours` | both RX | 240 s | spots on the waterfall: calls in two rows, cyan, a line under each, an alert's pink (internet) |
| 955 | `nets-cluster-vhf-rows` | both RX | 480 s | VHF spots: '144.300' grey rows, 'No transverter', tuned through a test transverter and the X6200's WR12 (internet, the WR12) |
| 956 | `nets-settings-cluster-view` | both RX | 480 s | Settings > Cluster's view rows; Newest first and All bands in the app; snap hold 0 and 2, speed 5 and 1 (internet) |
| 957 | `nets-winlink-before-connect` | both RX | 600 s | Winlink's Before you connect card drawn against the radio: every row, the filter, the transverter's cap, FT8 and LOCK, each reason for no TX |
| 958 | `nets-winlink-connections` | both RX | 420 s | Winlink's Connections card: waiting then ready, the browsers' count, a stand-in CMS session Connected then 'Done with' |
| 959 | `nets-winlink-enable` | both RX | 360 s | Enabled starts Pat and ARDOP ('Running as'), the boot start again, off stops both |
| 960 | `nets-winlink-logs` | both RX | 240 s | Winlink's logs download: nine sections, no password, refused by another name |
| 961 | `nets-winlink-mercury` | both RX | 1200 s | Mercury chosen: Pat restarted, its ports on 127.0.0.1, the Modem row; 10 minutes listening never behind, its share against ARDOP's |
| 962 | `nets-winlink-station` | both RX | 600 s | Winlink's Station card: saves into winlink.conf, the radio's call and locator for empties, wrong values refused, the password write only, the red notice |
| 963 | `nets-winlink-xara-speed` | both RX | 360 s | XARA's speed by the VARA HF licence box: the Modem row's words and xara.conf's 'registered' |
| 964 | `nets-links-bands` | both RX | 300 s | Zello's and SVXConnect's link buttons with no session: CB and broadcast 'No ham band', TX outside on 'Outside bands', split's TX and RX rules; nothing keyed |
| 965 | `nets-ptt-held` | each in turn TX 0.1 W (cable), the other RX | 300 s | Zello's and SVXConnect's PTT: held through the app's opening stays the radio's, the app's while open, the radio's again closed; Talk via |
| 966 | `nets-zello-session` | both RX | 900 s | Zello with the owner's account: the connection's life, the helper restarted, the squelch rule and '(no SQL)', CB and broadcast with a session, the licence warning, a refused account (internet, hands) |
| 967 | `nets-zello-talk` | both RX | 600 s | Zello's Talk with the owner's hand mic: reached the other radio, 'No audio' unplugged, 2 minutes at most (internet, hands) |
| 968 | `nets-svx-talk` | both RX | 900 s | SVXConnect's Talk with the owner's hand mic: Recent on the other radio, 'not sent: X is talking', the TX time-out, 'No audio' (internet, hands) |
| 969 | `nets-svx-session` | both RX | 600 s | SVXConnect with the owner's certificate off the bands: 'No ham band', 'nothing to SVX', the licence warning (internet, hands) |
| 970 | `nets-svx-secrets` | both RX | 240 s | SVXConnect's key (a stand-in) in no answer, no Files link, no backup and no log |
| 971 | `nets-winlink-prompts x6100>x6200` | X6200 TX (a tone, 0.1 W, cable), X6100 held receive only (a key Pat asks for over it refused) | 300 s | Pat's questions: the busy channel over the cable, then the password prompt from a stand-in CMS on the radio timing out after a minute |
| 972 | `nets-winlink-prompts x6200>x6100` | X6100 TX (a tone, 0.1 W, cable), X6200 held receive only (a key Pat asks for over it refused) | 300 s | Pat's questions: the busy channel over the cable, then the password prompt from a stand-in CMS on the radio timing out after a minute |
| 973 | `nets-winlink-no-tx x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 420 s | Pat's call refused with each reason (FT8, split, a TX shift, outside the band, LOCK, an untunable QSY), Pat's log told, nothing keyed |
| 974 | `nets-winlink-no-tx x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 420 s | Pat's call refused with each reason (FT8, split, a TX shift, outside the band, LOCK, an untunable QSY), Pat's log told, nothing keyed |
| 975 | `nets-winlink-xara-id x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 300 s | XARA's filter rows; a cancelled VARA HF call keys its CW ID, decoded by the other radio, which never keys |
| 976 | `nets-winlink-xara-id x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 300 s | XARA's filter rows; a cancelled VARA HF call keys its CW ID, decoded by the other radio, which never keys |
| 977 | `nets-zello-relay x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 900 s | Zello's Simplex repeater: CW ID decoded, the Pause, the owed ID, no loop back, the PTT unkeys, held with the receiver open, the message paused by a TCI key (internet, hands) |
| 978 | `nets-zello-relay x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 900 s | Zello's Simplex repeater: CW ID decoded, the Pause, the owed ID, no loop back, the PTT unkeys, held with the receiver open, the message paused by a TCI key (internet, hands) |
| 979 | `nets-svx-relay x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 900 s | SVXConnect's Simplex repeater as Zello's, and ESC ends the session (internet, hands) |
| 980 | `nets-svx-relay x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 900 s | SVXConnect's Simplex repeater as Zello's, and ESC ends the session (internet, hands) |
| 981 | `nets-winlink-mismatch x6100` | X6100 TX if a refusal fails (0.1 W, cable), X6200 RX | 300 s | the last connection's mismatch messages: a bandwidth Mercury has not, ARDOP called with Mercury running, XARA called before it is up |
| 982 | `nets-winlink-mismatch x6200` | X6200 TX if a refusal fails (0.1 W, cable), X6100 RX | 300 s | the last connection's mismatch messages: a bandwidth Mercury has not, ARDOP called with Mercury running, XARA called before it is up |
| 983 | `nets-winlink-swr-hold x6100` | X6100 TX 0.1 W into the owner's mismatched load, then the cable; X6200 RX | 900 s | a real SWR trip: the 5-minute hold on 20 m said, counted down on the page, refused there, 40 m keys (hands) |
| 984 | `nets-winlink-swr-hold x6200` | X6200 TX 0.1 W into the owner's mismatched load, then the cable; X6100 RX | 900 s | a real SWR trip: the 5-minute hold on 20 m said, counted down on the page, refused there, 40 m keys (hands) |
| 985 | `sp-alc-cw x6100>x6200` | X6100 TX, X6200 RX | 180 s | CW from the classic screen at 0.1 W then 1 W: ALC about 5 (X6100) / 0 (X6200), the TX panel's ALC row grey |
| 986 | `sp-alc-cw x6200>x6100` | X6200 TX, X6100 RX | 180 s | CW from the classic screen at 0.1 W then 1 W: ALC about 5 (X6100) / 0 (X6200), the TX panel's ALC row grey |
| 987 | `sp-alc-ft8 x6100>x6200` | X6100 TX, X6200 RX | 300 s | FT8 CQs at 1 W: the level on the setting, ALC 3 at most and stepping down over it (X6100), the X6200's power alone |
| 988 | `sp-alc-ft8 x6200>x6100` | X6200 TX, X6100 RX | 300 s | FT8 CQs at 1 W: the level on the setting, ALC 3 at most and stepping down over it (X6100), the X6200's power alone |
| 989 | `sp-log-call x6100>x6200` | X6100 TX, X6200 RX | 300 s | the decoder's confirmed call in Log QSO's box in CW and RTTY, not in USB after CW |
| 990 | `sp-log-call x6200>x6100` | X6200 TX, X6100 RX | 300 s | the decoder's confirmed call in Log QSO's box in CW and RTTY, not in USB after CW |
| 991 | `sp-text-log x6100>x6200` | X6100 TX, X6200 RX | 600 s | PSK31's TX and RX lines, the 1 MB limit takes the oldest day, Keyboard modes off writes nothing, Olivia's line |
| 992 | `sp-text-log x6200>x6100` | X6200 TX, X6100 RX | 600 s | PSK31's TX and RX lines, the 1 MB limit takes the oldest day, Keyboard modes off writes nothing, Olivia's line |
| 993 | `sp-eth-none` | both RX | 120 s | no adapter: the API, the web page's 'No Ethernet adapter connected.', no ETHERNET card on Settings > Wireless |
| 994 | `sp-eth-adapter` | both RX (the owner's cable) | 3600 s | a USB Ethernet adapter on a router: connected, WiFi held off, Bluetooth on, the card, Static and DHCP, WiFi back unplugged (owner) |
| 995 | `sp-eth-no-gateway` | both RX (the owner's cable) | 3600 s | a cable to a PC: Static without a gateway reaches its subnet, WiFi keeps the internet, DHCP with no server gives up after ~45 s (owner) |
| 996 | `sp-usb-tether` | both RX (the owner's phones) | 2400 s | Android USB tethering: an address, never the default nor the ETHERNET card, the phone reaches the radio; an iPhone none (owner) |
| 997 | `sp-ntp-clock` | both RX | 300 s | the start's NTP, the network-up script's three tries 10 s apart, the chip written, ntpd started again (internet) |
| 998 | `sp-wifi-retry-long` | both RX (the owner's access point off) | 3000 s | 25 minutes off: 15 s .. 10 min retries, the chip restarted at most every 10 min, not with a cable, back by themselves (owner) |
| 999 | `sp-wifi-join-all` | both RX (the owner's networks) | 7200 s | the WiFi window: 8-63 characters, the hand mic's digits, four tries, open, WPA2/WPA3, the refusals, a changed profile (owner) |
| 1000 | `sp-wifi-static` | both RX (the owner there) | 900 s | a saved network Static at its own address and DHCP again: rejoined, nmcli manual and auto (owner) |
| 1001 | `sp-network-name` | both RX | 300 s | the name three ways, <name>.local, Settings' NETWORK NAME card, renamed and put back (owner_ok_hostname) |
| 1002 | `sp-ts-wireless` | both RX (the owner logs in) | 3600 s | Settings > Wireless > TAILSCALE whole: status, name, address, Off/On, Funnel's Public, Log out, the QR code, the logins (internet, owner) |
| 1003 | `sp-ts-download` | both RX | 2400 s | Tailscale's download from nothing, broken and resumed, its SHA-256 the pinned one; put back (internet) |
| 1004 | `sp-ts-name-follows` | both RX | 400 s | a new network name goes to Tailscale and back (internet, owner_ok_hostname) |
| 1005 | `sp-upd-auto-rollback` | both, one at a time | 1200 s | a test version whose GUI dies three times taken back by the start loop: status, the notice once, the web in red; state put back (owner) |
| 1006 | `sp-upd-manual-rollback` | both, one at a time | 900 s | a test version taken back by the web Update page's button: 'by hand', the card's zImage untouched; state put back (owner) |
| 1007 | `sp-upd-card-level` | both, one at a time | 600 s | the card image level: equal says nothing; one more (bound over image-required) said by status, the web, Settings and once at the start; the kernel's route |
| 1008 | `sp-upd-check` | both RX | 300 s | x6100-update check and the web's: this model's bundle only; Settings' Check says the latest (internet) |
| 1009 | `sp-upd-daily` | both RX | 6600 s | the daily look: none with no-check in 37 min, the first 5-35 min after its start, a newer release asked once, No installs nothing (internet) |
| 1010 | `sp-upd-integrity` | both RX | 120 s | the updater on the radio in /tmp: a changed byte and the other model's bundle refused before anything changes, the same files left alone |
| 1011 | `sp-upd-sd-guard` | both RX | 120 s | the SD card check on the real card and made-up eMMC/elsewhere/inside U-Boot ones; bundles outside BOOT and /lib/modules refused |
| 1012 | `sp-no-base-data` | both (the owner's base fault) | 3600 s | no data from the base: the notice's four lines 4 s apart, the log, the PTT refused, the X6200's POWER ignored (owner) |
| 1013 | `sp-plan-auto` | both RX | 300 s | the band plan's Auto: locator R1/R2/R3, the plan following, never US, country, call or last, the dropdown; the phone's position not taken |
| 1014 | `sp-plan-auto-gps` | both RX | 360 s | sp-plan-auto's steps and a GPS fix first over the locator (gps) |
| 1015 | `sp-date-zone` | both RX | 430 s | Settings' Zone: 24 zones, Tokyo and Rome at once on the clock, summer time by the rule, the system's zone linked, the web's zone on the clock too, the log in UTC; put back |
| 1016 | `sp-freq-accel` | both RX | 500 s | Freq acceleration None/Lite/Strong and the onset on 20 fast detents; 10 kHz steps never grow; put back |
| 1017 | `sp-indep-vfo` | both RX | 300 s | Independent VFOs: a band key moves A only, B kept through a restart, A=B, B new to a band at A's place |
| 1018 | `sp-tci-ask` | both, one at a time | 300 s | TCI's Ask before TX: the question, No refused, Always listed on Settings, Forget all empties it; nothing keyed |
| 1019 | `sp-tci-server` | both RX | 240 s | TCI SERVER: protocol and ready, the client named on Settings, off refuses, another port; put back |
| 1020 | `sp-transverters` | both RX | 200 s | transverters off by default, 2 m and 70 cm with their shifts taken and listed, rigctl, off again |
| 1021 | `sp-wr12-switch` | X6200 | 120 s | WR12 on HOST: off by default, on lists 4 m/2 m/70 cm and takes 145.500 in 2 m's mode (NFM its first time), off goes to the band below |
| 1022 | `sp-broadcast-list` | both, one at a time | 1200 s | the broadcast list's Update whole: progress, updated, in use, a station's name, offline said and the list kept (internet) |
| 1023 | `sp-temp` | both RX | 300 s | the temperature on the classic screen, page A, page G (CPU/PMU), Ops Room and Amber Trey |
| 1024 | `sp-block-trx` | both RX | 30 s | a register block that did not get through: the TX register sent alone at once, the base not left keyed (the base's logs since the GUI's start) |
| 1025 | `cwp-alc-grey x6100>x6200` | X6100 TX, X6200 RX | 120 s | CW and USB from the classic screen at 0.1 W, the TX panel and the S-meter box: the ALC label grey in CW only (its colour against PWR's), 't' carries ALC |
| 1026 | `cwp-alc-grey x6200>x6100` | X6200 TX, X6100 RX | 120 s | CW and USB from the classic screen at 0.1 W, the TX panel and the S-meter box: the ALC label grey in CW only (its colour against PWR's), 't' carries ALC |
| 1027 | `cwp-own-carrier x6100>x6200` | X6100 TX, X6200 RX | 120 s | the sender's own CW/CW-R carrier on its VFO line (its screen's column against a station on the dial) |
| 1028 | `cwp-own-carrier x6200>x6100` | X6200 TX, X6100 RX | 120 s | the sender's own CW/CW-R carrier on its VFO line (its screen's column against a station on the dial) |
| 1029 | `cwp-dec-snr x6100>x6200` | X6100 TX, X6200 RX | 240 s | Dec SNR 5 copies, 30 misses an over the decoder has under 30 (the listener's ATT on, its RF gain stepped down) |
| 1030 | `cwp-dec-snr x6200>x6100` | X6200 TX, X6100 RX | 240 s | Dec SNR 5 copies, 30 misses an over the decoder has under 30 (the listener's ATT on, its RF gain stepped down) |
| 1031 | `cwp-key-train x6100>x6200` | X6100 TX, X6200 RX | 300 s | KEY Train in key modes 0/1/2 (sidetone only, nothing heard), the split TX VFO's CW (PTT refused), TUNE's own power, not held in USB; off: decoded |
| 1032 | `cwp-key-train x6200>x6100` | X6200 TX, X6100 RX | 300 s | KEY Train in key modes 0/1/2 (sidetone only, nothing heard), the split TX VFO's CW (PTT refused), TUNE's own power, not held in USB; off: decoded |
| 1033 | `cwp-tuner-looks x6100>x6200` | X6100 TX, X6200 RX | 420 s | the tuning bars 30 Hz off in the found theme (CW, CW-R), VISION and Amber Trey, on the spectrum and in the strip: the side and the offset's colour |
| 1034 | `cwp-tuner-looks x6200>x6100` | X6200 TX, X6100 RX | 420 s | the tuning bars 30 Hz off in the found theme (CW, CW-R), VISION and Amber Trey, on the spectrum and in the strip: the side and the offset's colour |
| 1035 | `cwp-beacon-sched x6100>x6200` | X6100 TX, X6200 RX | 600 s | MSG > CW's beacon: off sends once, Start's 5-minute steps, Until's kinds, 2 sends, a start time (AT hh:mm), one gone by, Until a time, an end before the start |
| 1036 | `cwp-beacon-sched x6200>x6100` | X6200 TX, X6100 RX | 600 s | MSG > CW's beacon: off sends once, Start's 5-minute steps, Until's kinds, 2 sends, a start time (AT hh:mm), one gone by, Until a time, an end before the start |
| 1037 | `cwp-beacon-clock x6100>x6200` | X6100 TX, X6200 RX | 400 s | the beacon's start and end with the clock set forward while it waits (the owner's owner_ok_clock) |
| 1038 | `cwp-beacon-clock x6200>x6100` | X6200 TX, X6100 RX | 400 s | the beacon's start and end with the clock set forward while it waits (the owner's owner_ok_clock) |
| 1039 | `txp-data-mode x6100>x6200` | X6100 TX, X6200 RX | 300 s | SSTV on 7.171 LSB and 14.230 USB (0.5 W), RTTY's macro on 7.080 LSB, FT8's CQ: on the air in LSB-D/USB-D, back after; the meter near 0.5 W |
| 1040 | `txp-data-mode x6200>x6100` | X6200 TX, X6100 RX | 300 s | SSTV on 7.171 LSB and 14.230 USB (0.5 W), RTTY's macro on 7.080 LSB, FT8's CQ: on the air in LSB-D/USB-D, back after; the meter near 0.5 W |
| 1041 | `txp-tune-key x6100>x6200` | X6100 TX, X6200 RX | 180 s | TUNE ext. tuner on FST's long press (classic screen, FT8 open) and the hand mic's F1: on, said, heard; again: off |
| 1042 | `txp-tune-key x6200>x6100` | X6200 TX, X6100 RX | 180 s | TUNE ext. tuner on FST's long press (classic screen, FT8 open) and the hand mic's F1: on, said, heard; again: off |
| 1043 | `txp-key-tx-actions x6100>x6200` | X6100 TX, X6200 RX | 200 s | FST's long press as the tuner's tune (the owner's owner_ok_atu_tune) and as TUNE ext. tuner: on the air, heard, off |
| 1044 | `txp-key-tx-actions x6200>x6100` | X6200 TX, X6100 RX | 200 s | FST's long press as the tuner's tune (the owner's owner_ok_atu_tune) and as TUNE ext. tuner: on the air, heard, off |
| 1045 | `txp-tune-refused x6100>x6200` | X6100 TX, X6200 RX | 240 s | TUNE refused on the air (TCI, PTT), an FT8 slot under a TUNE not sent, refused in Pat's ARDOP session |
| 1046 | `txp-tune-refused x6200>x6100` | X6200 TX, X6100 RX | 240 s | TUNE refused on the air (TCI, PTT), an FT8 slot under a TUNE not sent, refused in Pat's ARDOP session |
| 1047 | `txp-tune-restores x6100>x6200` | X6100 TX, X6200 RX | 150 s | after TUNE in split and in FT8: everything, the settings database and the app's offset as before; no TX level line |
| 1048 | `txp-tune-restores x6200>x6100` | X6200 TX, X6100 RX | 150 s | after TUNE in split and in FT8: everything, the settings database and the app's offset as before; no TX level line |
| 1049 | `txp-tune-stops x6100>x6200` | X6100 TX, X6200 RX | 200 s | TUNE stopped by a frequency, band, mode, VFO, split or TX shift change, saying why |
| 1050 | `txp-tune-stops x6200>x6100` | X6200 TX, X6100 RX | 200 s | TUNE stopped by a frequency, band, mode, VFO, split or TX shift change, saying why |
| 1051 | `txp-tune-settings x6100>x6200` | X6100 TX, X6200 RX | 150 s | TUNE power 0.1 W and its limit 5 s and 8 s read back, said, kept; PWR 1 W does not move TUNE's level |
| 1052 | `txp-tune-settings x6200>x6100` | X6200 TX, X6100 RX | 150 s | TUNE power 0.1 W and its limit 5 s and 8 s read back, said, kept; PWR 1 W does not move TUNE's level |
| 1053 | `txp-armed-ptt x6100>x6200` | X6100 TX, X6200 RX | 100 s | the Sentry's A armed with the SDR on the speaker: KEY and MSG nothing, PTT on the air with the base out of play mode, back after (the X6100's over against its own 0.1 W TUNE) |
| 1054 | `txp-armed-ptt x6200>x6100` | X6200 TX, X6100 RX | 100 s | the Sentry's A armed with the SDR on the speaker: KEY and MSG nothing, PTT on the air with the base out of play mode, back after (the X6100's over against its own 0.1 W TUNE) |
| 1055 | `txp-xvtr-held x6100>x6200` | X6100 TX, X6200 RX | 300 s | a 0.1 W transverter limit at PWR 1 W: a TCI tone with a QSY, TCI CW, TUNE and FT8's CQ no louder than 0.1 W on the IF |
| 1056 | `txp-xvtr-held x6200>x6100` | X6200 TX, X6100 RX | 300 s | a 0.1 W transverter limit at PWR 1 W: a TCI tone with a QSY, TCI CW, TUNE and FT8's CQ no louder than 0.1 W on the IF |
| 1057 | `txp-mic-gain x6100>x6200` | X6100 TX, X6200 RX | 200 s | the built-in mic at gain 10 and 40 (the other radio's speaker into it), Input Hand and Auto: the capture's level follows |
| 1058 | `txp-mic-gain x6200>x6100` | X6200 TX, X6100 RX | 200 s | the built-in mic at gain 10 and 40 (the other radio's speaker into it), Input Hand and Auto: the capture's level follows |
| 1059 | `txp-shift-apps x6100>x6200` | X6100 TX, X6200 RX | 240 s | 20 m's +6 kHz TX shift: FT8's CQ, a TCI tone and a voice message out on the TX frequency, the dial back after each |
| 1060 | `txp-shift-apps x6200>x6100` | X6200 TX, X6100 RX | 240 s | 20 m's +6 kHz TX shift: FT8's CQ, a TCI tone and a voice message out on the TX frequency, the dial back after each |
| 1061 | `txp-xvtr-ranges x6100>x6200` | X6100 TX, X6200 RX | 120 s | South Korea through a 2 m transverter: 145.800 refused (PTT, TUNE), 145.000 sent at 0.1 W and heard on its IF |
| 1062 | `txp-xvtr-ranges x6200>x6100` | X6200 TX, X6100 RX | 120 s | South Korea through a 2 m transverter: 145.800 refused (PTT, TUNE), 145.000 sent at 0.1 W and heard on its IF |
| 1063 | `txp-shift-winlink x6100>x6200` | X6100 TX, X6200 RX | 300 s | Pat's ARDOP call refused with a TX shift, split, RIT and XIT: nothing keyed, the Winlink page saying why |
| 1064 | `txp-shift-winlink x6200>x6100` | X6200 TX, X6100 RX | 300 s | Pat's ARDOP call refused with a TX shift, split, RIT and XIT: nothing keyed, the Winlink page saying why |
| 1065 | `txp-moni-ear x6100` | X6100 TX 0.1 W (the owner speaking), X6200 RX | 300 s | Moni 30 plays the owner's voice on the speaker, Moni 0 not (the owner's ear); the state's moni follows |
| 1066 | `txp-moni-ear x6200` | X6200 TX 0.1 W (the owner speaking), X6100 RX | 300 s | Moni 30 plays the owner's voice on the speaker, Moni 0 not (the owner's ear); the state's moni follows |
| 1067 | `txp-battery-5w x6100` | X6100 RX (nothing keyed; the owner pulls its supply) | 600 s | on battery PWR stops at 5 W (set, TCI drive), said; the supply back: 5 W kept, 8 W taken |
| 1068 | `txp-battery-5w x6200` | X6200 RX (nothing keyed; the owner pulls its supply) | 600 s | on battery PWR stops at 5 W (set, TCI drive), said; the supply back: 5 W kept, 8 W taken |
| 1069 | `txp-poweroff-not-tx x6100` | X6100 RX (nothing keyed; the owner switches it off and on) | 600 s | POWER held switches it off with no TX said on the way: no 'tx 1', no state tx 1, no TCI trx:0,true; |
| 1070 | `txp-poweroff-not-tx x6200` | X6200 RX (nothing keyed; the owner switches it off and on) | 600 s | POWER held switches it off with no TX said on the way: no 'tx 1', no state tx 1, no TCI trx:0,true; |
| 1071 | `txp-patched x6100` | X6100 TX (0.1 W, then 1 W), X6200 RX | 600 s | the patched base's codec and band output gain, makeup, TX filter, CESSB, FM emphasis over the cable (needs that base) |
| 1072 | `txp-gcfix5 x6100` | X6100 TX (0.1 W and 1 W), X6200 RX | 300 s | gcfix5's IQ balance per band and its image, the drive held through pauses (needs that base) |
| 1073 | `txp-tx-ranges` | both RX (nothing keyed; each GUI restarted twice, planned) | 300 s | TX PROTECTION: the own list through the web, tx_use for every choice and the switch, Read again, kept over a restart, a bad value gives Ham bands |
| 1074 | `txp-refuse-oob` | both RX (every way refused on 27.185, nothing keyed) | 300 s | 27.185: PTT, CW, TUNE, TCI CW, cwsend, MSG > CW, the CW Keyboard, MSG > Voice, FT8 refused on each radio |
| 1075 | `txp-refuse-oob-owner` | both RX (every way refused on 27.185; the owner's paddle and Field Ops) | 900 s | 27.185 with the owner: also the tuner's tune, the SWR scan, the USB paddle and Field Ops' test beacon refused |
| 1076 | `txp-refuse-rx-only` | both RX (every way refused, nothing keyed) | 300 s | the X6200 on 100 and 118 MHz, in split with B there, the X6100 over 55 MHz: every way to the air refused as receive only |
| 1077 | `txp-shift-setting` | both RX | 240 s | 10 m's -100 kHz shift from the web: split, B in A's mode, '-100k'; B follows the knob, CAT, TCI, band keys; CAT on B (REV) moves A; A=B goes back; split off pauses; 0 ends it |
| 1078 | `txp-split-ptt x6200` | X6200 TX, X6100 RX | 150 s | the X6200's split TX on B in A's mode, the knob under it moving A, B moved under it moving the TX, back on A; nothing on A |
| 1079 | `txp-split-cw x6200` | X6200 TX, X6100 RX | 240 s | the X6200 in split: TCI CW, cwsend, MSG > CW and the CW Keyboard keyed on A (decoded there); the TX panel says A |
| 1080 | `txp-split-cw-hands x6200` | X6200 TX (the owner's paddle, hand mic, its tuner), X6100 RX | 900 s | the X6200 in split with the owner: the paddle, the hand mic and the tuner on A too |
| 1081 | `corep-cb-c` | both RX | 90 s | CB C 26.965-27.405 on the web; its channels 40 and 1 take its saved AM and PRE; its PRE kept on its own |
| 1082 | `corep-lock-band-mode` | both RX (each GUI restarted, planned) | 150 s | the lock per band and mode: off in CW, back in USB, said; kept over a restart |
| 1083 | `web-boot-picture` | both RX | 120 s | Display's Boot picture: an 800x480 PNG uploaded on the card, its size and date, /mnt/bootlogo.png on DATA, in the Backup; Default removes it |
| 1084 | `web-boot-picture-refused` | both RX | 120 s | the Boot picture card refuses another size, a non-PNG, damaged, cut short, interlaced, palette transparency, text and profile chunks, over 2 MB; a hand-copied one reported |
| 1085 | `web-own-names` | both RX | 90 s | System > Network: name, Ethernet, saved WiFi addresses; Other names saved, used as Host, refused by another site, wildcards/words/suffixes/addresses/nine refused |
| 1086 | `ft8-timeline x6100>x6200` | X6100 TX, X6200 TX (the apps' QSO, one at a time) | 300 s | FT8's state line: 'in' counting to the slot once a second, slot 15000, rep one less a CQ; qso, logged and logged_s after the QSO |
| 1087 | `ft8-timeline x6200>x6100` | X6200 TX, X6100 TX (the apps' QSO, one at a time) | 300 s | FT8's state line: 'in' counting to the slot once a second, slot 15000, rep one less a CQ; qso, logged and logged_s after the QSO |
| 1088 | `remote-tune-refused` | both RX (nothing armed: the TUNE presses refused) | 90 s | TUNE refused as PTT: view only, a no-TX session, control elsewhere, 27.185 MHz, no number; nothing tuned |
| 1089 | `remote-ft8-auto-hold` | both RX (nothing on the air) | 120 s | the Panel's FT8 AUTO and HOLD pressed in a browser: the app's switches on and off, nothing keyed |
| 1090 | `web-panel-tabs` | both RX | 90 s | /panel served; #ft8 #cw #log #keys #screen open on their tab; its socket's hello, state and spectrum frames |
| 1091 | `web-screen-page` | both RX | 90 s | /remote served; its socket's screen frames by http and https (wss /ws/remote); raw: JPEG, state and spectrum on 50002 and wss |
| 1092 | `web-remote-switch` | both RX (each remote off a moment: planned) | 240 s | BROWSER REMOTE: /api/remote as remote.conf, bad values refused, who is watching in Settings > General, off refuses connections, on takes them |
| 1093 | `remote-admin-first` | both RX (the paired browsers away a minute: planned) | 360 s | with no browser paired the first paired is the admin, the second an operator; the paired browsers put back |
| 1094 | `web-update-upload-refused` | both RX | 30 s | System > Update served with its tick boxes; a non-.tar.gz upload and none refused 400, no job |
| 1095 | `web-update-upload` | both RX (each radio updated from a file: owner) | 2400 s | the kept bundle uploaded as a file: the job ok, x6100-update status names its version (owner_ok_update_install) |
| 1096 | `web-update-check` | both RX | 120 s | Check names the newest release and the repository; the page shows it; nothing installed (internet) |
| 1097 | `web-update-install` | both RX (each radio updated and back: owner) | 5400 s | Install and Go back from the page, ending on the version it started on (internet, owner_ok_update_install) |
| 1098 | `tci-always` | both RX (nothing on the air; GUI restarts planned) | 420 s | TCI's Always: kept with address and name, through a restart, Allow once with a note at sixteen |
| 1099 | `tci-browser-key x6100>x6200` | X6100 TX, X6200 RX | 120 s | a browser's key on TCI: a no-TX key refused unasked; the TX key's start keys at once without a question |
| 1100 | `tci-browser-key x6200>x6100` | X6200 TX, X6100 RX | 120 s | a browser's key on TCI: a no-TX key refused unasked; the TX key's start keys at once without a question |
| 1101 | `wl-live-address` | both RX | 120 s | Wavelog's live link: the radio's address for Wavelog (https, Tailscale, network), its posts' cat_url, a typed address, off |
| 1102 | `wl-live-cadence` | both RX | 720 s | the live link's posts: settled 1.5 s, 4 s apart, a minute idle, 429's wait, the back-off 10-20-40-80-120 s, the page's line |
| 1103 | `wl-key` | both RX | 240 s | the Wavelog key: kept, Set only, not on Files or in the Backup; x6100-wavelog test/stations/sync one line each; Clear stops the upload |
| 1104 | `web-bands-page` | both RX | 60 s | Bands: the list, the region's edges, an overlap with an inactive broadcast band, 17m's mode changed and back, an overlap refused |
| 1105 | `web-digital-modes-page` | both RX | 60 s | Digital modes: the lists, the band keys' lists, a PSK frequency added and deleted, WSPR's Hop live |
| 1106 | `web-cluster-page` | both RX | 360 s | Cluster: a server added, Use on a stand-in node (logged in), alerts, the Link card, APP Cluster's Link key seen on the page |
| 1107 | `web-cw-messages-page` | both RX | 180 s | CW messages added, edited, 64/65 characters, deleted, each seen in MSG > CW on the radio |
| 1108 | `web-delete-undo` | both RX | 150 s | Delete's question and Undo back where it was; Undo gone after 20 s; the logs' deletes say they cannot be undone |
| 1109 | `web-df-page` | both RX | 150 s | the web DF page on the test source: compass, bearing, band, channels; METHOD shared with page I both ways |
| 1110 | `web-df-tune-ui` | both RX | 240 s | the web DF page's own controls pressed: typed, +/-, preset, FOLLOW, widths, AUTO, spectrum clicks, other targets |
| 1111 | `web-df-btgps-card` | both RX | 40 s | the DF page's Bluetooth GPS card: the paired devices and the choice, POSTed back unchanged |
| 1112 | `web-df-kraken` | both RX (the owner's array and source) | 180 s | page I on the KrakenSDR: five real channels, the estimates and bearings on the web page (hands) |
| 1113 | `web-display-cards` | both RX | 300 s | Display: an option of each card applied, read back, in params.db, on the screen, put back; Applied and Failed rows in a browser |
| 1114 | `web-display-colours` | both RX | 180 s | Display: the seven waterfall colours, the trace and fill colours, read back and seen on the screen |
| 1115 | `web-display-wr12` | both RX | 60 s | Display's Receiver card: WR12 on the X6200 only, toggled and back |
| 1116 | `web-display-tx` | both RX | 60 s | Display's Transmitter card: an own list with a bad line, read at once, its count and bad line said |
| 1117 | `web-field-page` | both RX | 1500 s | Field Ops: QRZ profiles, HOTA and WWFF keys Set only, the Files page, an activation log, the reference lists' update (internet) |
| 1118 | `web-flights-page` | both RX | 240 s | Flights: aircraft, a Centre locator's file, asks only while in view (internet) |
| 1119 | `web-weather-page` | both RX | 180 s | Weather: now, five days, a Place's answer and file, every 15 min, not while hidden (internet) |
| 1120 | `web-gallery-page` | both RX | 120 s | Gallery: folders' counts, a JPEG uploaded as PNG, a WeFax upload, the ZIP, a multi-select delete with one question |
| 1121 | `web-ghostnet-page` | both RX | 60 s | GhostNet: the week's nets, the settings back unchanged, a change in the file, a JS8 message and station |
| 1122 | `web-index` | both RX | 90 s | the index: the menu's groups, every page linked answering 200 |
| 1123 | `web-iradio-page` | both RX | 40 s | Internet radio: more than MP3 said, a favourite added, renamed, moved up, deleted in favorites.tsv |
| 1124 | `web-keys-page` | both RX | 90 s | Keys: the radio's lists, FST's hold Mute used on the radio, put back |
| 1125 | `web-logs-page` | both RX | 90 s | Logs: a test QSO edited and back, ADIF and CSV export, the text log, the QSO deleted |
| 1126 | `web-memories-page` | both RX | 40 s | Memories: MEM 9 set and back, off the radio's frequencies refused, the channels as the file |
| 1127 | `web-ssh-page` | both RX | 60 s | SSH: a test key added, listed, in authorized_keys, refused twice and by another name, removed |
| 1128 | `web-svx-settings` | both RX | 40 s | SVXConnect: Save writes svxconnect.conf whole, bad TX time-out, 33 talkgroups and Start on refused |
| 1129 | `web-svx-certificate` | both RX (the owner's reflector: owner) | 300 s | SVXConnect's certificate: Request, waiting and asking every 30 s, Stop and carry on, a signed one checked (owner_ok_svx_enroll) |
| 1130 | `web-tailscale-page` | both RX | 40 s | Tailscale: the page as the status API, no links by another name |
| 1131 | `web-time-page` | both RX (each clock set: owner) | 120 s | Time: the clock and zone, the zone set again, Sync from the browser, NTP (owner_ok_clock, internet) |
| 1132 | `web-zello-account` | both RX | 90 s | Zello's account: Set only, root's files (FAT: the mount's mode), not in the logs, Files or Backup; 20 channels; Clear |
| 1133 | `cwkbd-whole-osk x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 120 s | CW Keyboard with no keyboard: MFK press and Send on an empty line open the on-screen keyboard, its keyboard key closes it sending nothing, 'TEST TEST' picked by the MFK keyed only at OK and decoded |
| 1134 | `cwkbd-whole-osk x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 120 s | CW Keyboard with no keyboard: MFK press and Send on an empty line open the on-screen keyboard, its keyboard key closes it sending nothing, 'TEST TEST' picked by the MFK keyed only at OK and decoded |
| 1135 | `field-whole-cq-voice x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 150 s | Field Ops' CQ in USB plays the voice CQ ('CQ SOTA' in /mnt/msg: stepped tones): on the air, the listener's S-meter up and every step in its audio; CQ again stops it |
| 1136 | `field-whole-cq-voice x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 150 s | Field Ops' CQ in USB plays the voice CQ ('CQ SOTA' in /mnt/msg: stepped tones): on the air, the listener's S-meter up and every step in its audio; CQ again stops it |
| 1137 | `ft8-whole-cq-grid x6100>x6200` | X6100 TX, X6200 RX; X6200 TX (TCI) between, one at a time (0.1 W, cable) | 300 s | FT8 with a standard call: the QTH's square in capitals in a CQ, an answer and a Hound call; a 2-character QTH sends none |
| 1138 | `ft8-whole-cq-grid x6200>x6100` | X6200 TX, X6100 RX; X6100 TX (TCI) between, one at a time (0.1 W, cable) | 300 s | FT8 with a standard call: the QTH's square in capitals in a CQ, an answer and a Hound call; a 2-character QTH sends none |
| 1139 | `ft8-whole-cq-modifier x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 200 s | FT8's CQ Modifier button: POTA and DX decoded as 'CQ POTA/DX <call> JO22', one unsupported refused, none plain |
| 1140 | `ft8-whole-cq-modifier x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 200 s | FT8's CQ Modifier button: POTA and DX decoded as 'CQ POTA/DX <call> JO22', one unsupported refused, none plain |
| 1141 | `ft8-whole-hound x6100>x6200` | X6100 TX (the Fox, TCI), X6200 TX (the Hound) in turn (0.1 W, cable) | 720 s | Hound: off at open, TX CQ refused, the call in the second period at 1000-3000 Hz as a hash, stopped after 2 min; R-report on the Fox's offset then 300 Hz away, stopped after 11 periods; RR73 logs and stops |
| 1142 | `ft8-whole-hound x6200>x6100` | X6200 TX (the Fox, TCI), X6100 TX (the Hound) in turn (0.1 W, cable) | 720 s | Hound: off at open, TX CQ refused, the call in the second period at 1000-3000 Hz as a hash, stopped after 2 min; R-report on the Fox's offset then 300 Hz away, stopped after 11 periods; RR73 logs and stops |
| 1143 | `ft8-whole-row-colours x6100>x6200` | X6100 TX, X6200 TX in turn (a QSO, 0.1 W, cable) | 330 s | FT8's row kinds and worked marks the colours follow: to you, own TX, worked here (struck), worked on another band, a new CQ |
| 1144 | `ft8-whole-row-colours x6200>x6100` | X6200 TX, X6100 TX in turn (a QSO, 0.1 W, cable) | 330 s | FT8's row kinds and worked marks the colours follow: to you, own TX, worked here (struck), worked on another band, a new CQ |
| 1145 | `psk-whole-dx-rst x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 120 s | PSK31: the DX call from 'DE <call>', cleared by its hold, typed; RST snt stepped and put back by its hold |
| 1146 | `psk-whole-dx-rst x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 120 s | PSK31: the DX call from 'DE <call>', cleared by its hold, typed; RST snt stepped and put back by its hold |
| 1147 | `sstv-whole-cq x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 90 s | SSTV's CALL CQ in Robot 8: the listener's picture reads 'CQ CQ SSTV' and the call |
| 1148 | `sstv-whole-cq x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 90 s | SSTV's CALL CQ in Robot 8: the listener's picture reads 'CQ CQ SSTV' and the call |
| 1149 | `sstv-whole-tx-mode x6100>x6200` | X6100 TX, X6200 RX; X6200 TX back in turn (0.1 W, cable) | 300 s | SSTV's TX Mode Scottie S1 by its button, kept over a GUI restart, a CQ in it (both logs); a received Robot 8 picture does not change it |
| 1150 | `sstv-whole-tx-mode x6200>x6100` | X6200 TX, X6100 RX; X6100 TX back in turn (0.1 W, cable) | 300 s | SSTV's TX Mode Scottie S1 by its button, kept over a GUI restart, a CQ in it (both logs); a received Robot 8 picture does not change it |
| 1151 | `sstv-whole-reply-replay x6100>x6200` | X6100 TX, X6200 RX; X6200 TX back in turn (0.1 W, cable) | 200 s | SSTV's SET TARGET CALLSIGN, REPLY TO and REPLAY TO: the rows named, the reply's calls, the replay's miniature of the picture received |
| 1152 | `sstv-whole-reply-replay x6200>x6100` | X6200 TX, X6100 RX; X6100 TX back in turn (0.1 W, cable) | 200 s | SSTV's SET TARGET CALLSIGN, REPLY TO and REPLAY TO: the rows named, the reply's calls, the replay's miniature of the picture received |
| 1153 | `scancfg-whole-stay x6100>x6200` | X6100 TX (carriers), X6200 RX (0.1 W, cable) | 1200 s | SCAN CFG's STAY ON A SIGNAL (DOESN'T STOP, 2 S, 15 S, 1 MIN, WHILE IT TALKS and its 5-minute cap, UNTIL YOU MOVE ON) and GO ON AFTER 1/3/5/10 s, timed on the listener's A lock |
| 1154 | `scancfg-whole-stay x6200>x6100` | X6200 TX (carriers), X6100 RX (0.1 W, cable) | 1200 s | SCAN CFG's STAY ON A SIGNAL (DOESN'T STOP, 2 S, 15 S, 1 MIN, WHILE IT TALKS and its 5-minute cap, UNTIL YOU MOVE ON) and GO ON AFTER 1/3/5/10 s, timed on the listener's A lock |
| 1155 | `scancfg-whole-style x6100>x6200` | X6100 TX (carriers), X6200 RX (0.1 W, cable) | 420 s | SCAN CFG's styles on a carrier, A scanning 20 m: BROWSE no lock, SCANNER while it talks + 3 s, SAMPLER 15 s, STOP & STAY till F2, SURVEY 2 s and its C LOG entry |
| 1156 | `scancfg-whole-style x6200>x6100` | X6200 TX (carriers), X6100 RX (0.1 W, cable) | 420 s | SCAN CFG's styles on a carrier, A scanning 20 m: BROWSE no lock, SCANNER while it talks + 3 s, SAMPLER 15 s, STOP & STAY till F2, SURVEY 2 s and its C LOG entry |
| 1157 | `bands-whole-rows` | both RX | 180 s | Bands' cells one by one: words from the counts, bars by level, the best band framed, the status line and heard cells, the filled row on 20 m and MFK 1 to 17 m (internet) |
| 1158 | `bands-whole-heard` | both RX | 1200 s | Bands with the station's call heard by a skimmer (the owner's CQ on an antenna): the heard cell, the best SNR, the heard band framed, the whole row check (internet, hands) |
| 1159 | `flights-whole-plot` | both RX | 150 s | Flights' list nearest first with its five columns, the plot (centre, rings, N, dots by place, emergency red, ground apart, the names rule), MFK 1's row and detail lines (internet) |
| 1160 | `flights-whole-polling` | both RX | 420 s | Flights' runs: at the open, each 'next' s, at the MFK's press and Update, the web's shared answer, none closed, none while the panel is dark (internet; a GUI hook) |
| 1161 | `flights-weather-whole-source` | both RX | 1200 s | Flights' and Weather's position: Phone, the phone coarse or 10 min old (the locator), Weather from Locator, Typed, the country, none, each in the header and the helper's arguments |
| 1162 | `flights-weather-whole-gps` | both RX | 2400 s | the X6200's GPS fix in Flights and Weather (GPS), then off and the rest of the walk (GPS, hands) |
| 1163 | `weather-whole-now` | both RX | 150 s | Weather's Now: every value in metric units, the labels, the place's warning on its colour or none, the header's time and zone (internet) |
| 1164 | `weather-whole-polling` | both RX | 3300 s | Weather's runs: --asked at the open, Update and the MFK's press, the web's shared 2 min, its own run 15 min on, none closed 16 min, none while dark (internet; a GUI hook) |
| 1165 | `weather-whole-privacy` | both RX | 600 s | Weather's requests recorded (Nominatim's rules, 0.1 degree, the language, the program, no callsign, the gate, the 100 kept) and the app with a Nominatim of the test's own; 'off' shows the locator (internet) |
| 1166 | `weather-whole-notices` | both RX | 2900 s | Weather's notices for a place with a warning in force: none while the app is open, the check without Nominatim, once each, 10 s, seen, every 30 min, off, held while dark (internet; a GUI hook) |
| 1167 | `prop-whole-fetch` | both RX | 900 s | Propagation's fetches steered by the file's time: never closed, on opening, no Refresh under 5 min, hourly while open, Refresh after 5 min (internet) |
| 1168 | `iradio-whole-formats` | both RX | 900 s | Internet radio's formats with a test station on the radio: MP3, WAV, Ogg, AAC, the four playlists, HLS, the retries, a directory AAC station, the MP3-only image (internet) |
| 1169 | `iradio-whole-network` | both RX | 600 s | Internet radio's network rules: a list an hour, the countries a day, the stream only while playing, the program's name, the click, random servers, nothing closed (internet) |
| 1170 | `iradio-whole-ear` | both RX | 150 s | the test tone on the speaker in place of the receiver: play 1, the X6200's copy measured, the owner's ear; Stop: play 0, the receiver back (hands) |
| 1171 | `iradio-whole-ducks` | both RX | 900 s | the test tone held for an owner's Zello message and an SVX over, back after, the X6200's copy measured (internet, hands; a GUI hook) |
| 1172 | `iradio-whole-ducks-phones` | both RX | 900 s | the test tone on Bluetooth headphones held for an owner's Zello message, back after (internet, bt, hands; a GUI hook) |
| 1173 | `weather-whole-notice-tx x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 400 s | a Weather notice on the x6100 held while it keys 13 s at its check, shown after it unkeys (internet) |
| 1174 | `weather-whole-notice-tx x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 400 s | a Weather notice on the x6200 held while it keys 13 s at its check, shown after it unkeys (internet) |
| 1175 | `field-whole-qrz-profile` | both RX | 180 s | Field Ops' QRZ profiles: none, one, three set on the web page; the key cycles them (button, qrz.conf, web alike), the web's active, a removed one skipped; never uploaded |
| 1176 | `field-whole-nota` | both RX | 300 s | NOTA with a CB call: no position refused; every list's nearest with its programme; Spot posts nothing; a row opens in XOTA; Start on the summit's row activates SOTA |
| 1177 | `field-whole-spot-sites` | both RX | 900 s | WWBOTA, HOTA and WWFF spots into a sink on each radio (GUIs restarted, planned): WWBOTA's site with no account and its QRT; HOTA and WWFF the clusters only with no key, their sites with the web's key; MY_SIG/SIG; AREA |
| 1178 | `first-start-whole-steps` | both RX | 1500 s | the first-start guide walked whole (counter, Back, Skip, the MFK, on-screen keys, Country from the callsign and its zone, the Clock's lines, zones and manual fields, UTC logs, summary, Done), ESC twice, not again, GEN and another app leave (GUIs restarted, planned) |
| 1179 | `first-start-whole-gps` | both RX | 300 s | the guide's Callsign and locator with the GPS's fix: the on-screen keys, 'Use <locator>' and the keyboard starting from the fix (gps) |
| 1180 | `field-whole-beacon-refusals x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 360 s | Test beacon's refusals on both, nothing sent: CW first, the lock, split and a TX shift off the band, no TX there (South Korea), no data from the base; on the sender at 0.1 W its keyer sending and its PTT down |
| 1181 | `field-whole-beacon-refusals x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 360 s | Test beacon's refusals on both, nothing sent: CW first, the lock, split and a TX shift off the band, no TX there (South Korea), no data from the base; on the sender at 0.1 W its keyer sending and its PTT down |
| 1182 | `channels-whole-open` | both RX | 150 s | the CHANNELS window by open 124, APP 2:6 and the hand mic's V/M; its rows (name or CHANNEL n, frequency, mode) as GET /api/channels (OCR) |
| 1183 | `channels-whole-defaults` | both RX | 60 s | no channels file: the window writes the presets (NAVTEX, SHANNON VOLMET, DWD RTTY, DWD and GYA WeFax) and the web lists exactly them; the file put back |
| 1184 | `channels-whole-edit` | both RX | 120 s | the window's Add (the VFO's freq, mode, AGC, PRE, ATT at the end), Edit ('Channel name', typed), Drag/MFK/Drop (moved up one), Delete under the cursor, Close |
| 1185 | `channels-whole-handmic` | both RX | 300 s | hkey V/M opens Channels, UP/DOWN before/after the last tuned with its name (CHANNEL 2 for none), LOCK lets them through, FT8 holds them, V/M not over the decoders |
| 1186 | `cb-whole-save-scan` | both RX (CB receive only) | 90 s | CB on 27.185: Save channel 'CB 19' last in the list; Scan: the Scanner on CB's channels |
| 1187 | `hfair-whole-save-scan` | both RX | 90 s | HF Air Band: Save channel named after the station or 'NAT 8891', last in the list; Scan: the Scanner on the HF Air list |
| 1188 | `onair-whole-save-channel` | both RX | 120 s | On the Air's F5: the row tuned and kept as a channel under its station's name |
| 1189 | `cwtrainer-whole-timing` | each in turn keyed at 0 W (train), the other RX | 900 s | the trainer's Start and Replay a second on (Listen...), an answer in that second not taken, whole and short answers' ends at 10 and 20 WPM and Ratio 4.5, the word space, two dots |
| 1190 | `cwtrainer-whole-koch` | each in turn keyed at 0 W (train), the other RX | 1100 s | Learn's groups by Skip from four stats files: the newest, the weak and the little tried come up more; Stats' last 20 tries; a group checked by the decoder |
| 1191 | `cwtrainer-whole-refusals` | each in turn keyed at 0 W (train), the other RX | 400 s | the trainer refused outside South Korea's ranges and the own list, the X6200's receive only; sounding inside the own list |
| 1192 | `cwtrainer-whole-off-band` | each in turn keyed at 0 W (train) outside the bands, the other RX | 600 s | the refusals, then the trainer sounding on 9.500 MHz (an answer judged), its PTT keying nothing (the owner's word) |
| 1193 | `ghostnet-whole-reminder` | each TX in turn (0.1 W), the other RX | 900 s | GhostNet's first Reminder press chooses the region's net; an own net said 10 min before (the default) on any screen, never earlier; held through an over and said after |
| 1194 | `df-whole-daemon` | both RX | 260 s | x6x00-df only while page I (its test source) or the web page holds it: page I, the web's reads and their 20 s let-go, run off |
| 1195 | `df-whole-kraken` | both RX | 240 s | the X6200 with the KrakenSDR (hands): page I lets AIRSPACE's spare, a watch channel and B's stick go, back after |
| 1196 | `g-whole-sdr-daemon` | both RX (a test device, nothing on the air) | 150 s | the SDR daemon's TX refusals into its test device: every band's edges, the services, AIRSPACE's feed; G on a receive-only SDR |
| 1197 | `g-whole-sdr-refusals` | both RX (G armed never, PTT never) | 420 s | the X6200 with a HackRF/bladeRF (hands): G's refusals by channel: DMR, not amateur, GMRS, South Korea's ranges, the WR12 |
| 1198 | `sentry-whole-armed-knobs` | both RX (armed, nothing keyed) | 150 s | armed on A and on G: the VFO and the MFK leave the dial, DIAL LOCKED said; another screen locks TX |
| 1199 | `sentry-whole-b-presets` | both RX | 180 s | B's F2 round the presets the stick tunes, in order; F2 held with the VFO rolls three, none more at the release |
| 1200 | `sentry-whole-b-presets-hackrf` | both RX | 180 s | the X6200 with a HackRF/bladeRF (hands): B's extra presets, D's 20 m on B |
| 1201 | `sentry-whole-b-kept` | both, one at a time (GUI restarts, planned) | 300 s | B's channel, preset and scan kept on other screens; channel, gain, squelch, view and both LISTENs over a restart |
| 1202 | `sentry-whole-title-battery` | both RX | 150 s | the title's NNC and battery % on A-F against the kernel and the battery log, the %'s colour band; the icon and every band (a GUI hook) |
| 1203 | `sentry-whole-vol-line` | both RX | 200 s | the VOL line names the X6x00 on A and G, the SDR on B, the radio heard on C-F; VOL 1 on A and on B |
| 1204 | `sentry-whole-armed-knobs-air x6100>x6200` | X6100 TX, X6200 RX (0.1 W, cable) | 120 s | the x6100 on the air on A and on G: its VFO and MFK leave the dial |
| 1205 | `sentry-whole-armed-knobs-air x6200>x6100` | X6200 TX, X6100 RX (0.1 W, cable) | 120 s | the x6200 on the air on A and on G: its VFO and MFK leave the dial |
| 1206 | `look3-settings-alike` | both RX | 150 s | the look-and-behaviour rows and filter edges the same on both; suite.py align makes a difference alike, its undo file puts it back (the X6100's GUI restarted twice) |
| 1207 | `look3-tz-alike` | both RX | 60 s | tz.conf, the UTC offset and the local clocks the same; the classic screens' title clocks read alike, each its own local time |
| 1208 | `look3-every-screen` | both RX | 1300 s | pages A-H and every app on both within 25 s: gold on black, the still GUI alike (masked), the same text size; the classic waterfall's gradient; the Sentry a default card's theme, another kept (GUIs restarted) |
| 1209 | `look3-settings-tabs` | both RX | 300 s | every Settings tab's top and end on both: gold on black, the still parts alike, the same text size |
| 1210 | `look3-saver-wake` | both RX | 480 s | no remote client: the screensaver's first front key and knob turn only wake, the next act; a dark screen: a key only lights, a knob lights and turns |
| 1211 | `look3-saver-wake-hands` | both RX (the owner's hands) | 1500 s | the bench's keys and knob as look3-saver-wake, then the owner's hand mic UP (only wakes, the next acts) and POWER (only wakes) on each screensaver |
| 1212 | `look3-saver-activity` | both RX | 720 s | a use every 45 s keeps the screen from idling: front key, knob, TCI, Pat, rigctl (the screensaver, no client); remote key, knob, Panel tuning, hand mic (Screen off) |
| 1213 | `look3-saver-activity-whole x6100` | X6100 keyed at 0 W (train), X6200 RX (the owner's keyboard) | 1300 s | every use on the X6100, the Bluetooth keyboard among them, then the CW Trainer's calls and answers keep its screen from idling |
| 1214 | `look3-saver-activity-whole x6200` | X6200 keyed at 0 W (train), X6100 RX (the owner's keyboard) | 1300 s | every use on the X6200, the Bluetooth keyboard among them, then the CW Trainer's calls and answers keep its screen from idling |
| 1215 | `look3-font` | both RX | 420 s | Font by the MFK: each of the three under RF.Guru at once (params, the buttons drawn again, no restart); Classic and the Sentry keep their own; as found |
| 1216 | `look3-decoder-text x6100>x6200` | X6100 TX, X6200 RX | 300 s | the X6200's Decoder text and FT8/FT4 info chosen in Settings: the X6100's message's row in km, mi, none; Compact smaller |
| 1217 | `look3-decoder-text x6200>x6100` | X6200 TX, X6100 RX | 300 s | the X6100's Decoder text and FT8/FT4 info chosen in Settings: the X6200's message's row in km, mi, none; Compact smaller |
| 1218 | `sy3-quick-qso-fields` | both RX | 120 s | Log QSO's comma fields: NAME, QTH, GRIDSQUARE, COMMENT, an empty field, the locator's case, the comment's commas, 64 characters; the day's ADIF put back |
| 1219 | `sy3-update-pending` | both, one at a time | 1200 s | a test version pending at once, still at 40-55 s, confirmed by 90 s; taken back by hand, the update state put back (owner) |
| 1220 | `sy3-base-patch` | both RX | 120 s | x6x00-base-patch: gcfix5 made where it belongs with the patch's SHA-256, a corrupted source refused; the X6200 without its source |
| 1221 | `sy3-battery-settle` | both, one at a time | 300 s | the GUI started again: the power box empty, then shown from about 15 s; 'battery: start-up reading' and 'readings count from' in the log |
| 1222 | `sy3-battery-model` | both RX | 1400 s | battery_model.json written again within 21 min, the log's columns, Info's Time left as the model says |
| 1223 | `sy3-backup-tgz` | both RX | 240 s | backup.tgz at a web SSH key change and the power-off's stop, networks, host keys, root's keys; a new card's restore run aside, a card that ran keeps its own |
| 1224 | `sy3-wifi-awake` | both RX | 900 s | power saving off, no timed scans, 10 min of pings every 0.2 s, the WiFi window's scan |
| 1225 | `sy3-wifi-channel` | both RX | 300 s | the X6200's notch, TCI's stream 60 s at 99 %, its channel rule's five cases run aside; the X6100 untouched |
| 1226 | `sy3-bt-a2dp` | both RX | 60 s | A2DP only: no headset backend, no HFP/HSP, nothing reading a bluez source |
| 1227 | `sy3-wifi-20mhz` | both RX | 40 s | the WiFi link at 20 MHz, its rates, the setting that holds it |
| 1228 | `sy3-bt-pairings` | both RX | 180 s | the pairings' copy, btaudio-ctl status and save, the restore of a new image run aside |
| 1229 | `sy3-btcat-ctl` | both, one at a time | 400 s | btcat-ctl status, the window, apply; bt off/on run aside; S94btcat restart inside a GUI restart |
| 1230 | `sy3-btgps-off` | both RX | 480 s | GPS for gpsd Off: no tries for 5 minutes; put back |
| 1231 | `sy3-sessions-bak` | both, one at a time | 900 s | remote_sessions.conf emptied, then unreadable: the .bak taken, the token works; put back |
| 1232 | `sy3-mdns` | both RX | 60 s | x6100.local / x6200.local resolved, the web page and TCI by name, Avahi on every interface |
| 1233 | `sy3-ssh-import` | both RX | 240 s | /mnt/ssh/authorized_keys taken over at the web server's start, renamed .imported, once |
| 1234 | `sy3-tci-no-replay` | both RX | 2000 s | 30 minutes of TCI audio from both: no frame twice, the samples with the clock |
| 1235 | `sy3-gui-watch` | both, one at a time | 1800 s | the GUI watch leaves no-gui-watch, a tracer and S95gui's stop alone; a frozen GUI restarts the radio (owner) |
| 1236 | `sy3-update-same-latest` | both RX | 200 s | both updaters offered the same release, each its own model's bundle (internet) |
| 1237 | `sy3-rtc-drift` | both RX | 90 s | x6100-rtc: the learnt rate, the record written again each 15 min, hwclock less the chip's phase, the next start's dry run, this boot's correction |
| 1238 | `sy3-gpu-layer` | both, one at a time | 400 s | the GUI's layer by the GPU where udmabuf is, the processor's with /mnt/gpu_gui.off; put back |
| 1239 | `sy3-sdr-devices` | both RX | 2400 s | the bench's HackRF, bladeRF, GNS 5890 and microADSB on the X6200's hub, named and hot-swapped (owner) |
| 1240 | `sy3-stuck-rtl` | both RX | 1200 s | the stall bounce once a minute; behind a busy hub left open, SENDS NOTHING, replugged (owner) |
| 1241 | `sy3-bladerf-fw` | X6200 | 1200 s | the bladeRF's newer firmware written from the radio once (owner_ok_bladerf_fw, owner) |
| 1242 | `sy3-bladerf-power` | X6200 | 900 s | the bladeRF on its DC jack: its power said; on HOST power: dropped off said (owner) |
| 1243 | `sy3-hub-brownout` | both RX | 1200 s | the kernel's hub patches; an overloaded unpowered hub hangs neither radio (owner) |
| 1244 | `sy3-dmr-presets` | both RX | 900 s | B's PRESET key to the DMR presets, G's DMR group by the MFK, a HackRF's DMR channel receive only (owner) |
| 1245 | `sy3-dsdfme` | both RX | 900 s | three dsd-fme on NFM, no mark on noise, a YSF and a D-STAR call marked, none after WFM |
| 1246 | `sy3-wr12-tag` | X6200 | 600 s | the WR12 tag by theme (Black Metal, Total Black, Amber Trey), off, unplugged (owner) |
| 1247 | `sy3-status-dx` | both RX | 600 s | the DX icon green on the bench's cluster, grey retrying, dark off |
| 1248 | `sy3-rec-saver-dark` | both, one at a time | 1200 s | recording: no screensaver with no client, the GUI drawn into the file with POWER's dark panel (owner) |
| 1249 | `sy3-country` | both RX | 900 s | Country: none by default, the region, the CB app's plan, the names in French; put back |
| 1250 | `sy3-charger` | both RX | 3200 s | Charger Off/On/Shadow: params, 'charging', the symbol, its key action, 40 minutes of charge |
| 1251 | `sy3-play-rec-gain` | both RX | 400 s | Play and Rec gain: params, the codec's levels, the recording's level |
| 1252 | `sy3-boot-sound` | both, one at a time | 2400 s | Boot sound off by default, CQ CQ at 28, none with the speaker off (owner restarts) |
| 1253 | `sy3-bt-pairing-window` | both, one at a time | 900 s | pairing refused outside the window, taken inside it, closed by itself after 3 min (bt) |
| 1254 | `sy3-bt-cat` | both, one at a time | 900 s | Bluetooth CAT from the other radio: the frequency, one client on the card and the icon, none after (bt) |
| 1255 | `sy3-bt-gps-setting` | both RX | 600 s | the Bluetooth GPS for gpsd: its fix, the arrow, Band plan Auto's source (gps) |
| 1256 | `sy3-paddle` | both RX | 1200 s | the PADDLE card: Connected, each kind's dit/dah, Learn, Swap, the Serial port (owner) |
| 1257 | `sy3-btgps-bridge` | both RX | 600 s | btgps-bridge's pty in gpsd, TPV at 10 Hz, page I's DF daemon and the bearing log (gps) |
| 1258 | `sy3-btgps-backoff` | both RX | 2100 s | the GLO 2 off: tries doubling to 5 minutes, a new choice at once, on: connected (gps, owner) |
| 1259 | `sy3-btgps-long-wait` | both RX | 150 s | btgps-ctl's waits at a GPS not there: to 5 min, then 30 min once gone an hour; 'now' and the GPS panel's opening try at once; the panel says when next |
| 1260 | `sy3-text-log x6100>x6200` | X6100 TX, X6200 RX | 1500 s | TEXT LOG whole: defaults, the range, PSK31 TX/RX, RTTY, Olivia, Contestia, JTTY TX/RX, /api/textlog, off writes nothing |
| 1261 | `sy3-text-log x6200>x6100` | X6200 TX, X6100 RX | 1500 s | TEXT LOG whole: defaults, the range, PSK31 TX/RX, RTTY, Olivia, Contestia, JTTY TX/RX, /api/textlog, off writes nothing |
| 1262 | `sy3-vox x6100>x6200` | X6100 TX, X6200 RX | 900 s | VOX: the voice keys it, its Delay, Gain 0 keys nothing, Anti-VOX against the speaker (owner) |
| 1263 | `sy3-vox x6200>x6100` | X6200 TX, X6100 RX | 900 s | VOX: the voice keys it, its Delay, Gain 0 keys nothing, Anti-VOX against the speaker (owner) |
| 1264 | `sy3-bt-pc x6100>x6200` | X6100 TX, X6200 RX | 900 s | a PC paired and playing 1 kHz: dropped, an output only, not in an over (bt, owner) |
| 1265 | `sy3-bt-pc x6200>x6100` | X6200 TX, X6100 RX | 900 s | a PC paired and playing 1 kHz: dropped, an output only, not in an over (bt, owner) |
| 1266 | `txcore3-kbd-chords x6100>x6200` | X6100 TX, X6200 RX | 600 s | CapsLock's chords: K, P, S, F, Up held once, nothing in an app, never typed in the CW line, the dark panel lit first, JTTY's macros 1 and 8 sent (needs the keyboard) |
| 1267 | `txcore3-kbd-chords x6200>x6100` | X6200 TX, X6100 RX | 600 s | CapsLock's chords: K, P, S, F, Up held once, nothing in an app, never typed in the CW line, the dark panel lit first, JTTY's macros 1 and 8 sent (needs the keyboard) |
| 1268 | `txcore3-kbd-ptt x6100>x6200` | X6100 TX, X6200 RX | 300 s | CapsLock+Space: kbd-ptt, let go when the owner switches the keyboard off, tools/keyboard's host test (the keyboard and the owner) |
| 1269 | `txcore3-kbd-ptt x6200>x6100` | X6200 TX, X6100 RX | 300 s | CapsLock+Space: kbd-ptt, let go when the owner switches the keyboard off, tools/keyboard's host test (the keyboard and the owner) |
| 1270 | `txcore3-cw-line-plan x6100>x6200` | X6100 TX, X6200 RX | 400 s | the CW line by the band plan: kbd-cw-line, then Region 3 (7.025 keys, 7.035 and 3.540 not) and US General (7.010 not, 7.030 keys) (needs the keyboard) |
| 1271 | `txcore3-cw-line-plan x6200>x6100` | X6200 TX, X6100 RX | 400 s | the CW line by the band plan: kbd-cw-line, then Region 3 (7.025 keys, 7.035 and 3.540 not) and US General (7.010 not, 7.030 keys) (needs the keyboard) |
| 1272 | `txcore3-beacon-refused x6100>x6200` | X6100 TX, X6200 RX | 150 s | MSG > CW's beacon refused on 27.185 and stopped when moved there; tools/beacon's and tools/base_guard's host tests |
| 1273 | `txcore3-beacon-refused x6200>x6100` | X6200 TX, X6100 RX | 150 s | MSG > CW's beacon refused on 27.185 and stopped when moved there; tools/beacon's and tools/base_guard's host tests |
| 1274 | `txcore3-net-links x6100>x6200` | X6100 TX, X6200 RX | 900 s | Zello's and SVXConnect's links: keyed on 28.400 only, CB to the network only with TX outside ham bands on (the owner's accounts and voice) |
| 1275 | `txcore3-net-links x6200>x6100` | X6200 TX, X6100 RX | 900 s | Zello's and SVXConnect's links: keyed on 28.400 only, CB to the network only with TX outside ham bands on (the owner's accounts and voice) |
| 1276 | `txcore3-digi-moni-muted x6100>x6200` | X6100 TX, X6200 RX | 600 s | the TX monitor silent at VOL 0, with the Mute action, under a TCI client's over, with the BT headphones' Mute speaker (the owner's ear: LOOK) |
| 1277 | `txcore3-digi-moni-muted x6200>x6100` | X6200 TX, X6100 RX | 600 s | the TX monitor silent at VOL 0, with the Mute action, under a TCI client's over, with the BT headphones' Mute speaker (the owner's ear: LOOK) |
| 1278 | `txcore3-smartcw x6100>x6200` | X6100 TX, X6200 RX | 900 s | SmartCW: keyed and paddles modes decoded, its PTT and practice mode nothing, let go on a mode change, one keyer at a time; tools/smartcw (the owner's) |
| 1279 | `txcore3-smartcw x6200>x6100` | X6200 TX, X6100 RX | 900 s | SmartCW: keyed and paddles modes decoded, its PTT and practice mode nothing, let go on a mode change, one keyer at a time; tools/smartcw (the owner's) |
| 1280 | `txcore3-cwtrainer-rx x6100` | X6100 keyed at 0 W (train), X6200 RX (its 0.1 W carrier on the cable when no WWV reads) | 420 s | the CW Trainer's receiver: the meter (or the spectrum under the other radio's carrier) down with RF gain 80 kept, 70 applied, back closed and after a restart; 0 W in every key mode |
| 1281 | `txcore3-cwtrainer-rx x6200` | X6200 keyed at 0 W (train), X6100 RX (its 0.1 W carrier on the cable when no WWV reads) | 420 s | the CW Trainer's receiver: the meter (or the spectrum under the other radio's carrier) down with RF gain 80 kept, 70 applied, back closed and after a restart; 0 W in every key mode |
| 1282 | `txcore3-swr-protect x6100` | X6100 TX 0.1 W into the owner's mismatched load, X6200 RX | 400 s | SWR protection 2.0, Off, 1.5, 5.0 into a mismatched load, nothing locked, TUNE stands aside; tools/tune |
| 1283 | `txcore3-swr-protect x6200` | X6200 TX 0.1 W into the owner's mismatched load, X6100 RX | 400 s | SWR protection 2.0, Off, 1.5, 5.0 into a mismatched load, nothing locked, TUNE stands aside; tools/tune |
| 1284 | `txcore3-base-hold x6100` | X6100 keyed by the owner at 0 W on 27.185 (the hold), then TX 0.1 W on 28.400, X6200 RX | 600 s | the base held on 27.185 for the mic's PTT, VOX and the KEY jack; the hold gone with a CAT QSY |
| 1285 | `txcore3-base-hold x6200` | X6200 keyed by the owner at 0 W on 27.185 (the hold), then TX 0.1 W on 28.400, X6100 RX | 600 s | the base held on 27.185 for the mic's PTT, VOX and the KEY jack; the hold gone with a CAT QSY |
| 1286 | `txcore3-atu-giveup x6100` | X6100 TX (the owner's ATU tunes into a dummy load and a mismatched one), X6200 RX | 600 s | the tuner ends in receive into both loads, its words, CAT and TCI say receive |
| 1287 | `txcore3-atu-giveup x6200` | X6200 TX (the owner's ATU tunes into a dummy load and a mismatched one), X6100 RX | 600 s | the tuner ends in receive into both loads, its words, CAT and TCI say receive |
| 1288 | `txcore3-iambic-default` | both RX (each GUI restarted twice, planned) | 300 s | KEY Iambic B with no row in params.db, nothing written for it; tools/iambic_default |
| 1289 | `txcore3-cwkbd-open` | both RX (nothing keyed: USB) | 240 s | the CW Keyboard by APP and APP's long press, its speed by the MFK (TCI and its head the same, 5-50) |
| 1290 | `txcore3-cwkbd-arrows` | both RX (nothing keyed: USB) | 300 s | the CW Keyboard with the keyboard's arrows setting the speed too (needs the keyboard) |
| 1291 | `txcore3-cw-msg-web` | both RX | 240 s | the web's CW messages added, edited, refused, deleted; MSG > CW showing each |
| 1292 | `txcore3-comp-ratio` | X6200 TX (its mic, 0.1 W), X6100 RX (its speaker plays; the X6100 keyed only on a base with a compressor) | 400 s | Comp: none on Xiegu's X6100 base; the X6200's 1:1-8:1 on the MFK and its three levels over the air |
| 1293 | `txcore3-test-base x6100` | X6100 RX (its GUI restarted, planned) | 200 s | the X6100's test base recognised, its start settings, resent after a reset (tools/test_base; needs that base) |
| 1294 | `txcore3-knob-atu-step` | both RX (the ATU switched, never tuned) | 400 s | AGC, PRE, ATT, ATU and Step on a knob, stopping at their ends |
| 1295 | `txcore3-lock-restart x6100` | both RX (the X6100's base and GUI restarted, planned) | 240 s | LOCK held: let go no restart; held on the countdown and the restart (owner_ok_lock_restart, on its supply) |
| 1296 | `txcore3-handmic-f-keys` | both RX | 120 s | the hand mic's F1 (step up, held down) and F2 (NR, held NB) by hkey |
| 1297 | `txcore3-handmic-owner` | both RX; the X6100's tuner tunes once (the owner's TUNER held, owner_ok_atu_tune) | 1200 s | the hand mics' keys with the owner: F1-F3, XFC, SPCH, FIL, TUNER, GENE, NW, the X6100 mic on the X6200 |
| 1298 | `txcore3-band-keys` | both RX (each radio its own band list, declared) | 300 s | BAND keys, set band, the hand mic's UP/DOWN held, the walkie's Band +/-: through the band list |
| 1299 | `txcore3-band-keys-kbd` | both RX (each radio its own band list, declared) | 360 s | the same with the keyboard's CapsLock+Up/Down (needs the keyboard) |
| 1300 | `txcore3-band-default-wr12` | both RX | 300 s | bands with no mode saved, the WR12's 2 m in NFM (needs the WR12) |
| 1301 | `txcore3-band-last-freq` | both RX (declared: each band's memory) | 240 s | each band's last frequency; one saved outside its band opens at its start, the keys go on from there (#168) |
| 1302 | `txcore3-mouse` | both RX; the owner's paddle keyed at 0 W (train) | 900 s | the mouse: kbd-mouse, the arrow, middle, drag, long press; a mouse-type paddle stays the paddle (the keyboard and the owner) |
| 1303 | `txcore3-trainer-table x6200` | X6200 keyed at 0 W (train) by the owner's paddle, X6100 RX | 400 s | the X6200's table open for its trainer on 9.500 (its sidetone decoded), shut on 100.000 (owner_ok_trainer_oob) |
| 1304 | `txcore3-no-base-data` | each in turn, keyed at 0 W if not refused (the Sentry's hold) | 300 s | right after a GUI restart: PTT, TUNE, cwsend, rigctl, TCI refused for no data from the base; tools/base_guard |
| 1305 | `txcore3-qrss3` | both, one at a time (TX 0.1 W only if a refusal went missing) | 400 s | QRSS3 refused with its words, also outside the TX ranges (South Korea on 80 m) |
| 1306 | `txcore3-smeter-att x6200` | X6200 RX (the owner pulls its supply) | 400 s | the X6200's two ATT figures: tools/smeter_att, 20 m's rows, the meter's step at the pull and back at the plug |
| 1307 | `txcore3-sdr-table` | both RX (a test daemon's transmitter is a file) | 300 s | the SDR transmitters' table: G WALKIE (TX outside ham bands on, the own list), the daemon's five bands (needs a HackRF or bladeRF) |
| 1308 | `txcore3-digi-level x6200` | X6200 TX 0.5 W (a 0.1 W path proof first), X6100 RX | 400 s | the X6200's FT8 level by the power over six CQs at 0.5 W, never creeping up; tools/txlevel |
| 1309 | `txcore3-cw-keyer` | both TX, one at a time (0.1 W) | 400 s | KEY 1:2 and 2:2 set and read back (TCI's speed, kt, Volume's top), the keyer at 25 WPM decoded both ways |
| 1310 | `txcore3-tinymidi` | each in turn keyed by the owner at 0 W (train) and 0.1 W, the other RX | 1200 s | the TinyMIDI: paddle-tinymidi, every KEY mode, Train off and on (the owner's) |
| 1311 | `txcore3-usb-midi` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | a USB MIDI paddle: taken, decoded; the first device kept beside a second (the owner's) |
| 1312 | `txcore3-usb-serial` | each in turn keyed at 0 W (train) by the owner, the other RX | 900 s | a USB serial paddle: none of the radio's own ports (nor the WR12) taken; off by default, taken, decoded (the owner's) |
| 1313 | `txcore3-cwtrainer-modes` | each in turn keyed at 0 W (train) by the owner, the other RX | 1200 s | the trainer's KEY modes, the X6200's sideswiper, Manual's dit only, QSK's tail (the owner's) |
| 1314 | `txcore3-wr12-setup x6200` | both RX | 300 s | the WR12 found and set up, unplugged and back; tools/wr12 (needs the WR12 and the owner) |
| 1315 | `txcore3-wr12-receive x6200` | both RX (the HackRF sends into the X6200) | 400 s | 2 m through the WR12: the dial everywhere, RIT the HF way, the VFO in use, off and unplugged (the WR12, the HackRF, the owner) |
| 1316 | `txcore3-wr12-inhibit x6200` | X6200 RX (every way refused, the Sentry's hold on) | 200 s | the WR12 receiving: PTT, TUNE, cwsend, TCI refused, said, the base's table shut; tools/radio_wr12 (needs the WR12) |
| 1317 | `txcore3-swrscan` | each in turn TX (the owner's SWR scan, TUNE 0.1 W), the other RX | 1500 s | the SWR scan: swrscan on both, swrscan-axis, Run refused while tuning (the owner's) |
| 1318 | `sentry3-ab-arm` | both RX (armed on A, nothing keyed) | 300 s | A/B on A: armed in the band's voice mode (CW USB/LSB by the band, data to voice), locked with the mode back; A's scan stops; C locks, G keeps it |
| 1319 | `sentry3-g-ab-arm` | both RX (armed on G, nothing keyed) | 90 s | A/B on G arms (ARMED, TX ARMED said) and locks (TX LOCKED AGAIN); C locks it, A keeps it |
| 1320 | `sentry3-e-open-ft8` | both RX | 120 s | E's FT4 and FT8 rows open the FT8 app on the row, the memory set first, the squelch opened and given back |
| 1321 | `sentry3-e-open-apps` | both RX | 300 s | E's JS8, PSK, OLIVIA, JTTY, SSTV, RADE, WEFAX rows open their apps on the row, the squelch opened and back |
| 1322 | `sentry3-e-open-wspr` | both RX (WSPR open at TX 0 %, never keyed) | 90 s | the remote refuses 'open 116'; E's WSPR row opens WSPR on 14.0956, nothing keyed 20 s |
| 1323 | `sentry3-e-open-rtty-cw` | both RX | 90 s | E's CW row: the main screen in CW, the squelch back as the Sentry opens; RTTY's row: the RTTY panel |
| 1324 | `sentry3-e-open-navtex-time` | both RX | 150 s | E's NAVTEX, DSC, TIME SIGNAL and BEACONS rows open NAVTEX, Time Signal and Propagation on the row |
| 1325 | `sentry3-g-groups` | both RX | 150 s | G's MFK group to group at each home, the SDR's groups, back to CB 19 |
| 1326 | `sentry3-g-arrows` | both RX | 120 s | G's arrows on CB by number (nearest between two), elsewhere by A's STEP; the VFO by FST; the MFK's push CB 19 |
| 1327 | `sentry3-g-f5-modes` | both RX | 120 s | G's F5 through each group's modes, SSB LSB on 160/80/40 m |
| 1328 | `sentry3-g-portrait` | both RX | 60 s | G held up: WALKIE TALKIE upright, CH LIST and F5's boxes, VOICEPRINT |
| 1329 | `sentry3-pages-ring` | both RX | 150 s | the ring A..G, H, A (the X6100's MFK held + VFO; the X6200's ring: a GUI hook), each title; 'open sentry A'..'H' |
| 1330 | `sentry3-x6100-page-turn` | X6100 RX | 60 s | the MFK held and the dial: a page a turn, never tuning, no push at the release |
| 1331 | `sentry3-titles-version` | both RX | 180 s | every title's release, commit and base, alike on both, as the greeting, the start trace and Info say |
| 1332 | `sentry3-airspace-routes` | both RX | 120 s | AIRSPACE by 'open sentry H', F SYSTEM, APP and the ring |
| 1333 | `sentry3-airspace-no-receiver` | X6200 RX | 600 s | the owner pulls the ADS-B receivers: AIRSPACE asks for one; plugged back |
| 1334 | `sentry3-airspace-scope` | both RX | 400 s | AIRSPACE's aircraft (dump1090's ICAOs), F1/VFO range, the MFK's choice, F2 DECAY |
| 1335 | `sentry3-airspace-centre` | both RX | 800 s | AIRSPACE's centre: the GPS's fix, the phone's (aged out after 10 minutes), the locator, the traffic |
| 1336 | `sentry3-df-heading` | X6200 RX | 1500 s | page I's heading: the GPS's course over 2 m/s (the owner drives), held 2 minutes after |
| 1337 | `sentry3-b-squelch-gain` | X6200 RX (HackRF 70 cm) | 240 s | B's squelch's range and the HackRF's carrier opening and shutting it; RF gain by the R820T's steps; kept and applied over a restart (planned) |
| 1338 | `sentry3-g-sdr-rx-hackrf` | X6200 RX (HackRF 70 cm) | 240 s | G on 446.000 through the SDR: the HackRF's FM heard at B's squelch and volume, SIGNAL, the keys, kept over a restart (planned), given back |
| 1339 | `sentry3-g-sdr-tx-shape` | X6200 RX (nothing on the air) | 330 s | the SDR's FM into its test device: the band edges, pre-emphasis, clip, the end with its client and at 3 minutes |
| 1340 | `sentry3-scroll-bars` | X6200 RX | 600 s | the lists' thumbs (share, place); the mouse's click and drag on the bars (the owner) |
| 1341 | `sentry3-scanner-sources` | both RX | 240 s | the Scanner's Channels, Airband (X6200), HF Air, CB, Segment (3 kHz, 500 Hz, 5 kHz) |
| 1342 | `sentry3-a-scan-stop x6100>x6200` | X6100 TX, X6200 RX | 300 s | A's scan in SCANNER locks on the carrier, holds, goes on after, logs it |
| 1343 | `sentry3-a-scan-stop x6200>x6100` | X6200 TX, X6100 RX | 300 s | A's scan in SCANNER locks on the carrier, holds, goes on after, logs it |
| 1344 | `sentry3-e-listen-all x6100>x6200` | X6100 TX, X6200 RX | 120 s | E's F5 LISTEN X6200, the SDR, ALL each heard on TCI (ALL the SDR alone off headphones), AUTO back |
| 1345 | `sentry3-e-listen-all x6200>x6100` | X6200 TX, X6100 RX | 120 s | E's F5 LISTEN X6200, the SDR, ALL each heard on TCI (ALL the SDR alone off headphones), AUTO back |
| 1346 | `sentry3-scanner-run x6100>x6200` | X6100 TX, X6200 RX | 240 s | the Scanner's Start, Pause, Resume, Skip, the knobs; a stop on the carrier skipped |
| 1347 | `sentry3-scanner-run x6200>x6100` | X6200 TX, X6100 RX | 240 s | the Scanner's Start, Pause, Resume, Skip, the knobs; a stop on the carrier skipped |
| 1348 | `sentry3-e-emergency-all x6100>x6200` | X6100 TX, X6200 RX (HackRF 70 cm) | 600 s | EMERGENCY's SCAN ALL: both walks, B's stop on the HackRF, A's on the carrier, the marks, C LOG, F1 ends it |
| 1349 | `sentry3-touch-mouse x6100>x6200` | X6100 TX, X6200 RX | 900 s | the mouse's and a finger's picks on F, E, D, C, B and A's carrier |
| 1350 | `remote3-panel-state` | both RX | 90 s | 'panel 1': the state as JSON with every documented key, a new line on 'set vol', the spectrum frames (0xFFFF, 16 + bins, centre on the dial, sequence, ~15/s, following the dial); 'panel 0' stops both |
| 1351 | `remote3-panel-sets` | both RX | 240 s | BAND +1/-1 by each radio's band list, MODE 0-7 (SAM/WFM the X6200's alone), STEP with a knob detent, ZOOM with the frames' width, FILTER edges and presets in USB and USB-D, from the Panel on the classic screen |
| 1352 | `remote3-panel-ft8` | both RX | 180 s | 'ft8 open' and close, the app's hold (lock 1/ulock 0, set freq refused, the user's LOCK kept as set), MODE FT8-FT4-FT2, TX Hz, 'ft8 bogus' refused |
| 1353 | `remote3-panel-wefax` | both RX | 60 s | 'wefax open', auto, cont, 'wefax foo' refused, close |
| 1354 | `remote3-panel-log` | both RX | 420 s | 'log' to the day's ADIF on the dial, view-only refused, the mode logged (CW, CW-R with SSTV, PSK31's, AM, none in USB-D away from FT8), logq's receipts, conflicts, logq? and the last 64, unknown after a restart (planned) |
| 1355 | `remote3-panel-clock` | both RX | 360 s | the phone's clock refused while NTP keeps it, 'clk slow', 'err clk'; with ntpd stopped and the clock unsynced a phone 5 s ahead sets it and the RTC, said; put back, ntpd again |
| 1356 | `remote3-panel-sound` | both RX | 120 s | TCI as the Panel asks for 30 s in real time; the Panel's Sound in headless Chromium: its TCI frames flowing, the chip ok, no page error |
| 1357 | `remote3-panel-open` | both RX | 240 s | 'open 113' (Cluster) and close; 'open sentry A-G', H (Airspace), I (the direction finder); close on the Sentry; rxo 0/1/0/1 with a no-TX session's control and the Sentry |
| 1358 | `remote3-control` | both RX | 60 s | two operator sessions: control take and release, 'ctl' to every client, the other's set refused meanwhile |
| 1359 | `remote3-banner` | both RX | 90 s | 'banner TEXT' across the screen (read on its picture), 'banner' clears, gone with its session, refused to a viewer |
| 1360 | `remote3-screen-dark` | both RX | 180 s | Screen always off: dark, the remote still gets JPEG frames; the screensaver at 1 min never starts with the bench's sessions connected |
| 1361 | `remote3-tci-greeting` | both RX | 60 s | TCI's greeting in its order (sam,wfm the X6200's alone, vfo and modulation the state's); its questions answered with the state, control still the browser's |
| 1362 | `remote3-tci-throughput` | both RX | 300 s | TCI over WiFi: 48 kHz float32 stereo 60 s in real time, 24 kHz int16 48 kB/s, a client that stops reading 8 s gets at most 2 s after it (dropped, not late) |
| 1363 | `remote3-tci-wakes` | both RX | 600 s | a TCI dial change ends the screensaver, lights a screen dark after 1 min, and leaves Screen always off dark (the bench's link closed meanwhile, planned) |
| 1364 | `remote3-funnel` | both RX | 120 s | 'away' keys at home, replaced, refused from itself and unpaired; over Funnel (its header): nothing before the key, pairing refused, the address and 'via Funnel' listed; TCI over Funnel: the key first, a wrong key closed, a tune ignored, the Panel's audio; unpaired: all closed |
| 1365 | `remote3-wl-v2` | both RX | 40 s | a Wavelog API v2 token refused at Test connection, Load and Save, the file unchanged |
| 1366 | `remote3-wl-show` | both RX | 300 s | the live link's post (name, Hz, mode, W, key, cat_url), Radio name, split's frequency_rx, the 7 W cap with an app (PWR 8 W, nothing keyed); the tune's guards: Origin, Host, range, the preflight, New address, Tune off/on, Clear |
| 1367 | `remote3-wl-queue` | both RX | 900 s | Wavelog's queue: unreachable then sent 5 min after, a minute after a start (planned restart), by Send now, with the next QSO; a QSO without a mode waits for the Logs page; a deleted one never goes |
| 1368 | `remote3-wl-upload` | both TX, one at a time | 720 s | every kind of QSO to Wavelog: by hand (uploaded once, 'was already there'), CW, PSK/PSK31, FT8, MFSK/FT4, FT2, JS8, JTTY by their apps, an activation log, and an FT8 QSO by the apps at 0.1 W |
| 1369 | `remote3-tci-knob` | X6100 TX (the owner's VFO-Knob), X6200 RX | 1800 s | the VFO-Knob over TCI worked by the owner: tune, mode, filter, AGC, its PTT and mic at 0.1 W (owner) |
| 1370 | `remote3-tci-level x6100>x6200` | X6100 TX, X6200 RX | 300 s | the X6100's TCI FT8 audio at 0.1 W and 1 W: four of four decoded, the meter levelled at 1 W, no hot start |
| 1371 | `remote3-panel-mic x6100>x6200` | X6100 TX, X6200 RX | 120 s | the Panel's Mic (a fake microphone) keys over TCI with the page's key and is heard; Mic off, PTT keys the radio's own mic |
| 1372 | `remote3-panel-mic x6200>x6100` | X6200 TX, X6100 RX | 120 s | the Panel's Mic (a fake microphone) keys over TCI with the page's key and is heard; Mic off, PTT keys the radio's own mic |
| 1373 | `remote3-cwstop x6100>x6200` | X6100 TX, X6200 RX | 90 s | the keyer's long text at 0.1 W stopped 1.5 s in by 'cwstop' and by the bench's stop: off within 1 s, nothing more keyed |
| 1374 | `remote3-cwstop x6200>x6100` | X6200 TX, X6100 RX | 90 s | the keyer's long text at 0.1 W stopped 1.5 s in by 'cwstop' and by the bench's stop: off within 1 s, nothing more keyed |
| 1375 | `remote3-ext-tune x6100>x6200` | X6100 TX, X6200 RX | 90 s | TUNE from the page at 0.5 W: tune/tune_s/tx, 't W SWR ALC' (none in RX), the lease's end said, 'tune 0' at once |
| 1376 | `remote3-ext-tune x6200>x6100` | X6200 TX, X6100 RX | 90 s | TUNE from the page at 0.5 W: tune/tune_s/tx, 't W SWR ALC' (none in RX), the lease's end said, 'tune 0' at once |
| 1377 | `remote3-ft8-decodes x6100>x6200` | X6100 TX, X6200 RX | 120 s | an FT8 CQ decoded to the page as 'ft8r' with every field, the last rows to a page opened later |
| 1378 | `remote3-ft8-decodes x6200>x6100` | X6200 TX, X6100 RX | 120 s | an FT8 CQ decoded to the page as 'ft8r' with every field, the last rows to a page opened later |
| 1379 | `remote3-tci-quiet x6100>x6200` | X6100 TX, X6200 RX | 90 s | a TCI client's over: tcim 1, the speaker and TX monitor quiet, back as before after |
| 1380 | `remote3-tci-quiet x6200>x6100` | X6200 TX, X6100 RX | 90 s | a TCI client's over: tcim 1, the speaker and TX monitor quiet, back as before after |
| 1381 | `remote3-wl-tune x6100>x6200` | X6100 TX, X6200 RX | 240 s | Tune from Wavelog: every mode, rounding, LOCK, range, mode XYZ, the CW Trainer's mode hold, FT8's dial hold, refused while on the air |
| 1382 | `remote3-wl-tune x6200>x6100` | X6200 TX, X6100 RX | 240 s | Tune from Wavelog: every mode, rounding, LOCK, range, mode XYZ, the CW Trainer's mode hold, FT8's dial hold, refused while on the air |
| 1383 | `remote3-funnel-key x6100>x6200` | X6100 TX, X6200 RX | 120 s | TCI over Funnel: the TX away key's audio keys and is heard, the no-TX away key's start refused |
| 1384 | `remote3-funnel-key x6200>x6100` | X6200 TX, X6100 RX | 120 s | TCI over Funnel: the TX away key's audio keys and is heard, the no-TX away key's start refused |
| 1385 | `remote3-rx-hold x6100` | X6100 TX (refused), X6200 RX | 150 s | a no-TX session in control: rxo 1, its PTT, MSG, cwsend and FT8 call refused, the TX session's PTT refused, nothing keyed; released rxo 0 |
| 1386 | `remote3-rx-hold x6200` | X6200 TX (refused), X6100 RX | 150 s | a no-TX session in control: rxo 1, its PTT, MSG, cwsend and FT8 call refused, the TX session's PTT refused, nothing keyed; released rxo 0 |
| 1387 | `remote3-rx-hold-atu x6100` | X6100 TX (refused), X6200 RX | 170 s | the same with its ATU key held 2 s never keying the tuner's carrier (owner_ok_atu_tune) |
| 1388 | `remote3-rx-hold-atu x6200` | X6200 TX (refused), X6100 RX | 170 s | the same with its ATU key held 2 s never keying the tuner's carrier (owner_ok_atu_tune) |
| 1389 | `remote3-tci-ask-forget x6100` | X6100 TX (refused), X6200 RX | 300 s | TCI's Allowed list: the admin's Forget for one, Settings' Forget all; the forgotten client asked again on its open connection and a new one, nothing keyed (restarts planned) |
| 1390 | `remote3-tci-ask-forget x6200` | X6200 TX (refused), X6100 RX | 300 s | TCI's Allowed list: the admin's Forget for one, Settings' Forget all; the forgotten client asked again on its open connection and a new one, nothing keyed (restarts planned) |
| 1391 | `remote3-bt-watchdog x6100` | X6100 TX, X6200 RX | 240 s | a Bluetooth TCI client's TX ended 0.5 s after its audio, at once on a drop, 5 s after its pings went unanswered (bt) |
| 1392 | `remote3-bt-watchdog x6200` | X6200 TX, X6100 RX | 240 s | a Bluetooth TCI client's TX ended 0.5 s after its audio, at once on a drop, 5 s after its pings went unanswered (bt) |
| 1393 | `apps3-squelch-hold` | both RX | 180 s | WeFax opens a squelch of 4 and says so, gives it back on closing, kept through a GUI restart with WeFax open; a squelch changed meanwhile stays |
| 1394 | `apps3-wefax-vol` | both RX | 90 s | WeFax's VOL knob: a click changes its control, a press switches to another control; put back |
| 1395 | `apps3-ft8-dials` | both RX | 300 s | FT8 14.074 USB-D and its band keys, reopened where left; FT4; FT2's eleven dials; PSK and JS8 reopened where left |
| 1396 | `apps3-timesig-wwv` | both RX | 90 s | Time Signal on WWV in AM, F1's six frequencies round, F1 held back, the dial given back |
| 1397 | `apps3-field-open` | both RX | 120 s | Field Ops: the main knob tunes, the MFK chooses, GEN and Radio leave |
| 1398 | `apps3-channels-press` | both RX | 90 s | Channels with LOCK on: an MFK press tunes a test channel whole (frequency, mode, AGC, PRE, ATT), closes, LOCK stays |
| 1399 | `apps3-cb` | both RX | 420 s | CB: channel 19, the main knob 22-23-24, Free, LOCK, Mode's round, Germany's FM-only 50, the ten plans' channel 1, closed in place (receive only) |
| 1400 | `apps3-cluster-toggles` | both RX | 240 s | the Cluster's Band/All and Order on the labels and the shared settings; the rows by time and by frequency (a cluster of the bench's own) |
| 1401 | `apps3-birdie` | both RX | 1800 s | Birdie Cal: the scan through the bands, Stop, the list full at 2048, Clear, Marks + notch in USB/LSB/USB-D (test lists; GUIs restarted) |
| 1402 | `apps3-onair-show` | both RX | 120 s | On the Air's Show round, each kind tuned only, held back |
| 1403 | `apps3-js8-open` | both RX | 120 s | JS8 from 7.100 LSB: 7.078 USB-D, 200-3000 Hz, the 7 W limit said, the base's DSP off (a GUI hook), its band keys; closed as before |
| 1404 | `apps3-navtex-open` | both RX | 120 s | NavTex: 518, 490, 4209.5 kHz, DSC 2187.5 kHz, given back |
| 1405 | `apps3-sstv-open` | both RX | 150 s | SSTV: its eleven calling frequencies, LSB below 10 MHz |
| 1406 | `apps3-psk-open` | both RX | 90 s | PSK 14.070 USB-D, nothing sent in 30 s, its band keys, given back |
| 1407 | `apps3-olivia-open` | both RX | 150 s | Olivia 14.071 USB-D, its band keys, Mode's round with Contestia, given back |
| 1408 | `apps3-digi-freqs` | both RX | 240 s | PSK/Olivia dials of regions 1-3; own dials from the web (replacing 14.070, 60 m added, USB-D, labelled), deleted |
| 1409 | `apps3-macros-web` | both RX | 90 s | the web's PSK and Olivia macros in their files and on the apps' buttons |
| 1410 | `apps3-rade-listener` | both RX | 60 s | RADE refused with no listener, opened with a TCI client ('Speech to: TCI / browser (1)') |
| 1411 | `apps3-ghostnet-web` | both RX | 420 s | the GhostNet page: reminder, own net, regional group (typed, none), an own schedule; the JS8 popup shows them |
| 1412 | `apps3-wsjtx-logs` | both RX | 90 s | WSJT-X UDP types 5 and 12 for QSOs logged with FT8 closed; none with enabled=0 |
| 1413 | `apps3-digi-log` | both RX | 600 s | Log QSO in PSK31/63, Olivia, Contestia, JTTY: refusals, RST, the day's ADIF, UDP, Wavelog (a stand-in), an activation's log |
| 1414 | `apps3-winlink-files` | both RX | 180 s | Winlink's files and command line; the password in neither Backup nor Files |
| 1415 | `apps3-js8-aprs` | TX by the owner (their own JS8 APRS frames), the other RX | 3600 s | JS8 APRS > through a real gateway: grid, spot, SMS, e-mail, Winlink sent, a gateway's answer (the owner) |
| 1416 | `apps3-rade-rec` | one radio keyed briefly (PTT at 0.1 W), the other RX | 900 s | RADE's Rec from the hand mic by the owner: play 2, over ready; a PTT drops it; the built-in mic carries nothing (a GUI hook) |
| 1417 | `apps3-rade-reporter` | both RX | 1500 s | FreeDV Reporter: on, its message, closed, offline, a QSY request shown only (the owner's internet and browser) |
| 1418 | `apps3-field-cluster-spot` | both RX | 900 s | Field Ops' Spot on the DX cluster (a sink on the radio): TOTA, MOTA, LLOTA, WCA in CW, LH, TILES |
| 1419 | `apps3-timesig-clock` | both RX | 1500 s | Time Signal on WWV: decoded, NTP's clock left, the clock set after two (three) minutes, the chip, the GPS's clock left |
| 1420 | `apps3-btcat-spp x6100` | both RX | 300 s | the X6100's Bluetooth CAT from the other radio: SPP on channel 1, 19200 8N1, A4, a transceive frame to the client |
| 1421 | `apps3-btcat-spp x6200` | both RX | 300 s | the X6200's Bluetooth CAT from the other radio: SPP on channel 1, 19200 8N1, A4, a transceive frame to the client |
| 1422 | `apps3-wsjtx-decode x6100>x6200` | X6100 TX, X6200 RX | 150 s | WSJT-X UDP from the listener: Heartbeat, Status, the CQ's Decode, a logged QSO |
| 1423 | `apps3-wsjtx-decode x6200>x6100` | X6200 TX, X6100 RX | 150 s | WSJT-X UDP from the listener: Heartbeat, Status, the CQ's Decode, a logged QSO |
| 1424 | `apps3-ft8-timing x6100>x6200` | X6100 TX, X6200 RX | 420 s | FT8/FT4 TX timing: on time, 1 s late (part left out), 3 s late (next slot), FT4's 1 s, a late first look 'not sent' and its retry |
| 1425 | `apps3-ft8-timing x6200>x6100` | X6200 TX, X6100 RX | 420 s | FT8/FT4 TX timing: on time, 1 s late (part left out), 3 s late (next slot), FT4's 1 s, a late first look 'not sent' and its retry |
| 1426 | `apps3-ft8-nonstd x6100>x6200` | X6100 TX, X6200 RX | 120 s | a Q test call's CQ decoded by the radio and by WSJT-X's jt9 |
| 1427 | `apps3-ft8-nonstd x6200>x6100` | X6200 TX, X6100 RX | 120 s | a Q test call's CQ decoded by the radio and by WSJT-X's jt9 |
| 1428 | `apps3-js8-queries x6100>x6200` | X6100 TX, X6200 RX | 900 s | JS8's Query > one-press messages, answered by the listener's AUTO |
| 1429 | `apps3-js8-queries x6200>x6100` | X6200 TX, X6100 RX | 900 s | JS8's Query > one-press messages, answered by the listener's AUTO |
| 1430 | `apps3-wefax-save-clear x6100>x6200` | X6100 TX, X6200 RX | 240 s | WeFax's Save mid-fax, the remote's save, Clear by its button and the remote |
| 1431 | `apps3-wefax-save-clear x6200>x6100` | X6200 TX, X6100 RX | 240 s | WeFax's Save mid-fax, the remote's save, Clear by its button and the remote |
| 1432 | `apps3-psk-macro-tx x6100>x6200` | X6100 TX, X6200 RX | 240 s | a PSK macro's tokens expanded on the air; edited, deleted |
| 1433 | `apps3-psk-macro-tx x6200>x6100` | X6200 TX, X6100 RX | 240 s | a PSK macro's tokens expanded on the air; edited, deleted |
| 1434 | `apps3-ft8-list-order x6100>x6200` | X6100 TX, X6200 RX | 300 s | the Panel's FT8 list: distance in km and mi, the order flipped and kept |
| 1435 | `apps3-ft8-list-order x6200>x6100` | X6200 TX, X6100 RX | 300 s | the Panel's FT8 list: distance in km and mi, the order flipped and kept |
| 1436 | `apps3-rade-send x6100>x6200` | X6100 TX, X6200 RX | 420 s | RADE's Send whole: rade-over's, refused under another TX and on 14.355 |
| 1437 | `apps3-rade-send x6200>x6100` | X6200 TX, X6100 RX | 420 s | RADE's Send whole: rade-over's, refused under another TX and on 14.355 |
| 1438 | `apps3-prop-beacons x6100>x6200` | X6100 TX, X6200 RX | 700 s | Propagation's beacons: Sweep, clock?, Band, Follow, no retune while the sender is keyed, the dial given back |
| 1439 | `apps3-prop-beacons x6200>x6100` | X6200 TX, X6100 RX | 700 s | Propagation's beacons: Sweep, clock?, Band, Follow, no retune while the sender is keyed, the dial given back |
| 1440 | `apps3-ft8-auto-sync x6100>x6200` | X6100 TX, X6200 RX | 600 s | FT8's Auto Sync from six stations played over the cable: NTP's clock left, 0.6 s moved, 2.3 s too far |
| 1441 | `apps3-ft8-auto-sync x6200>x6100` | X6200 TX, X6100 RX | 600 s | FT8's Auto Sync from six stations played over the cable: NTP's clock left, 0.6 s moved, 2.3 s too far |
| 1442 | `apps3-js8-translate x6100>x6200` | X6100 TX, X6200 RX | 900 s | JS8's Translate: masked, 'NL:', no answer, the day's limit, 300 cached (the owner's internet) |
| 1443 | `apps3-js8-translate x6200>x6100` | X6200 TX, X6100 RX | 900 s | JS8's Translate: masked, 'NL:', no answer, the day's limit, 300 cached (the owner's internet) |
| 1444 | `apps3-wspr-tx-next x6100>x6200` | X6100 TX, X6200 RX | 2400 s | WSPR's TX next and TX %: cancelled, refused without call or locator, a compound call, random cycles (WSPR opened by the owner) |
| 1445 | `apps3-wspr-tx-next x6200>x6100` | X6200 TX, X6100 RX | 2400 s | WSPR's TX next and TX %: cancelled, refused without call or locator, a compound call, random cycles (WSPR opened by the owner) |
| 1446 | `apps4-look-open` | both RX | 60 s | Flights and Weather retune nothing, ESC closes each; Weather's Notices on (button, setting, web, bottom line) and off |
| 1447 | `apps4-hfair` | both RX | 120 s | HF Air Band: rows tuned in USB by the MFK, Area round its five from the region's (kept, named), ESC leaves the radio on the row |
| 1448 | `apps4-scanner` | both RX | 150 s | the Scanner on CB: Lock out over two rounds, Speed Normal/Slow/Fast measured, Clear brings the channel back |
| 1449 | `apps4-js8-knob` | both RX | 90 s | JS8's main knob: TX offset 1, 5, 10 Hz steps, the dial still, the list aside and back after 2.5 s; Hold flips |
| 1450 | `apps4-psk-dial` | both RX | 90 s | PSK's Dial: the MFK on the VFO in 1 kHz steps, 50 kHz at most, held back to 14.070 |
| 1451 | `apps4-jtty-open` | both RX | 60 s | JTTY with no memory: 14.090 USB-D, closed back on 14.200 USB |
| 1452 | `txp-ranges-paths` | both RX (every way refused on 7.250 under South Korea's ranges, nothing keyed; the trainer at 0 W) | 420 s | South Korea's TX ranges on 7.250: PTT, CW, TUNE, TCI CW, cwsend, MSG > CW, the CW Keyboard, MSG > Voice, FT8, the CW Trainer refused |
| 1453 | `txp-oob-said` | both RX (refused on 27.185, nothing keyed) | 90 s | 27.185: PTT refused, 'No TX on 27.185 MHz' then 'Out of band: Settings > TX Cal', tx_use |
| 1454 | `txp-gcfix5-low-power x6100` | X6100 TX, X6200 RX | 300 s | gcfix5's low power: FM 0.1 W and 1 W on 40/20/10/6 m, 8-12 dB apart at the X6200 (needs that base) |
| 1455 | `onair` | both RX | 150 s | On the Air on both: the head read, F4 Tune in the entry's mode, the MFK tunes only at its press and further up the list, Tune as you go, Range Near the dial (9.6 MHz +-250 kHz) |
| 1456 | `modes-menu` | both RX | 60 s | the Modes menu on both: win 'Modes', its items read, the MFK's press opens JTTY, 'open 114' twice opens and closes it |
| 1457 | `timesig-am-filter` | both RX | 40 s | Time Signal in AM on both: the filter's low edge at 100 Hz or below |
| 1458 | `d-sdr-gain` | both RX | 300 s | D BANDS' LISTEN round the whole list on both: on every band B's SDR takes, the stick's gain by the rule (19.7 FM, 49.6 WX SAT/960 MHz+, 37.2 air/marine/NOAA, 28.0 the rest) |
| 1459 | `e-sdr-open` | both RX | 150 s | E DECODE's SDR types on both: NOAA ALERTS, FM RDS, DIGITAL VOICE, METEOR put B on their first channel at the rule's gain; ACARS opens H with the airband gain; ADS-B opens H |
| 1460 | `g-sdr-groups` | both RX | 120 s | G WALKIE's MFK groups on both with an RTL-SDR: 2 M, 1.25 M, 70 CM, 33 CM, 23 CM FM and DMR reached, each 'THE RTL-SDR ONLY RECEIVES'; A/B on 146.520 arms nothing |
| 1461 | `tune-heard` | both RX | 40 s | tuning a page gives the speaker to its own radio on both: A's VFO the X6200, B's the SDR |
| 1462 | `vol-press` | both RX | 50 s | VOL pressed short and held 2 s on both: Time Signal and the Modes menu stay open |
| 1463 | `leave-speaker` | both RX | 90 s | from B with its SDR heard, on both: H, an app and CLASSIC RADIO each give the speaker back to the X6200 (play mode off) |
| 1464 | `scanner-keys` | both RX | 70 s | the Scanner on both: Source CB, the MFK's press starts and pauses it, Skip, closed back on the dial and mode it had |
| 1465 | `winlink-no-tx x6200>x6100` | X6200 TX, X6100 RX | 120 s | Pat on x6200 calls x6100 over ARDOP with RIT +500 Hz, then XIT +100 Hz set: refused ('Winlink: no TX, RIT/XIT is set'), nothing keyed |
| 1466 | `winlink-no-tx x6100>x6200` | X6100 TX, X6200 RX | 120 s | Pat on x6100 calls x6200 over ARDOP with RIT +500 Hz, then XIT +100 Hz set: refused ('Winlink: no TX, RIT/XIT is set'), nothing keyed |
