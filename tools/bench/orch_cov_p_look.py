"""The look group's partly tested features made whole (2026-11-28, the second wave: features.json's lookfeel, display,
settings-display, main-screen, settings-keys, settings-audio, input, bluetooth and settings-walkie features whose
tests covered them only in part). Each test here confirms the whole feature as its how_to_confirm, the GUI's code and
docs/MANUAL.md say it, doing again what the partial test did where that is part of it.

Judged from the radios' own state (the remote's state line, cfg?, focus?, fkeys?, its messages), the web
configurator's Display and Keys pages (the GUI's disp_get/disp_set, keys_get/keys_set), params.db read only, files
over SSH, and pictures of the screen measured against themselves or read with tesseract where nothing else shows it.

Every look setting a test changes (the theme, Display rows, the keys' actions, the region, the microphone) is put back
in a finally, even on a fail; a theme or a row the remote cannot put back is written while that radio's GUI is stopped
(orch_cov_apps.gui_restart: stop, write, start in one SSH command). Files a test puts on a radio (a theme, a
recording) are removed after; nothing of the owner's is deleted. Tests that transmit do it through the orc's own over
helpers at 0.1 W (their role says TX); the owner's devices and hands are asked through H.owner_gate first. Every test
ends with both radios on the Sentry's page A (oa.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import os
import re
import shlex
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets orch_cov_p_look.H = sys.modules[__name__])

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(os.path.dirname(HERE))
BK = "/mnt/bench_backups"
SET = ("Settings",)
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError)

PAGE_BOX = (160, 118, 798, 422)     # a Settings tab's page right of its rail, above the buttons (landscape px)
BTN_BOX = (0, 428, 800, 480)        # the five buttons at the foot of the classic screen
KNOB_BOX = (0, 368, 330, 420)       # the classic screen's two knob lines over them ('Volume: [0]')
METER_BOX = (365, 0, 628, 62)       # the S-meter at the top
TOP_BOX = (0, 0, 800, 118)          # the screen's top: status row, meter, frequency strip
STATUS_BOX = (0, 0, 800, 38)        # the status row
STRIP_BOX = (0, 150, 800, 175)      # the band plan strip under the dial
WF_BOX = (0, 175, 800, 400)         # the waterfall
SCALE_BOX = (0, 118, 800, 175)      # the frequency scale and the band plan strip: both follow the waterfall's span
# the power row under the clock at the top right ("98% 0h11 41C"): the clock's big digits in the box spoiled its read
# (nothing read, 12-04)
POWER_BOX = (645, 34, 798, 62)          # the clock's power row, right of the battery icon (in the box it garbled the rest)
TIMESIG = 132                       # ACTION_APP_TIMESIG
FIELD_ACTION = 118                  # ACTION_APP_FIELD
BANDS_ACTION = 119                  # ACTION_APP_BANDS
SETTINGS_ACTION = 104               # ACTION_APP_SETTINGS
TEST_THEME = "QBenchTheme"          # the test's own theme file's name: /mnt/themes/QBenchTheme.json
SCALE_STRIP = (0, 120, 800, 148)    # the classic screen's frequency scale, on the theme's own background ("bg")


# ---- small helpers ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _ca():
    import suite_cover_a as ca
    return ca


def _ws():
    import orch_cov_w_screens as ws
    return ws


def _bi():
    import orch_cov_w_btinput as bi
    return bi


def _oc():
    import orch_cable as oc
    return oc


def _sql(r, q):
    """A read of the radio's params.db (sqlite3 -readonly)"""
    return oa.ssh(r, "sqlite3 -readonly -cmd '.timeout 3000' /mnt/params.db " + shlex.quote(q) + "; true", 20).strip()


def _param(r, name, default=None):
    v = _sql(r, f"select val from params where name='{name}'")
    return v if v != "" else default


def _settled_param(r, name, default=None):
    """A setting's row in params.db once the GUI wrote what changed (every ~3 s: bench.DB_SETTLE_S)"""
    time.sleep(bench.DB_SETTLE_S)
    return _param(r, name, default)


def _disp(r):
    d = _ca().disp(r.host)
    if not d:
        raise Refused(f"{r.name}: the web Display page (GET /api/display) did not answer")
    return d


def _disp_set(r, name, val):
    st = _ca().disp_set(r.host, name, val)
    if st != 200:
        raise Refused(f"{r.name}: POST /api/display {name} {val!r} answered {st}")


@contextlib.contextmanager
def _disp_kept(r, values):
    """Display settings set through the web Display page, each read back; put back as found after, even on a fail"""
    found = _disp(r)
    try:
        for k, v in values.items():
            _disp_set(r, k, v)
        time.sleep(0.4)
        now = _disp(r)
        bad = {k: now.get(k) for k, v in values.items() if now.get(k) != v}
        if bad:
            raise Refused(f"{r.name}: the Display page reads {bad} after asking {values}")
        yield found
    finally:
        try:
            _ca().disp_back(r.host, found, list(values))
        except CATCH:
            pass


def _keep_shot(o, label, paths):
    with o.st.lock:
        if o.st.cur is not None:
            o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": label, "paths": paths})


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


def _rgb_diff(a, b, box, thr=40):
    from orch_cov_look import _rgb_diff as d
    return d(a, b, box, thr)


def _share(path, box, pred):
    """The share of box's pixels (RGB) for which pred(r, g, b) holds"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    px = list(im.getdata())
    return sum(1 for p in px if pred(*p)) / float(max(len(px), 1))


def _gui_pid(r):
    return oa.ssh(r, "pidof x6100_gui x6200_gui 2>/dev/null; true").strip()


def _classic_both(o):
    """Both radios on the classic radio screen (F SYSTEM > CLASSIC RADIO, orch_cable.classic: the dial kept)"""
    oc = _oc()
    o.changing += 1
    try:
        H.in_parallel(o, lambda n, r: oc.classic(r), wait=60)
    finally:
        o.changing -= 1
    time.sleep(1.2)


def _msgs(r, t0, pattern):
    rx = re.compile(pattern, re.I)
    return [t for t in oa.msgs_since(r, t0) if rx.search(t)]


def _action(k, label, mic=False):
    """The value of the action named label in keys_get's list (front or the hand mic's)"""
    for v, name in k["mic_actions" if mic else "actions"]:
        if name.strip().lower() == label.lower():
            return int(v)
    raise Refused(f"no action {label!r} in the radio's {'hand mic ' if mic else ''}list")


def _wf3d(r):
    return int(_disp(r).get("wf_3d", -1))


def _wait_wf3d(r, want, secs=5.0):
    end = time.time() + secs
    v = _wf3d(r)
    while v != want and time.time() < end:
        time.sleep(0.3)
        v = _wf3d(r)
    return v


# ---- the theme: set by the remote's cfg (cfg theme_name, applied live), else the web Display page ----

def _theme_now(r):
    try:
        v = str(oa.cfg(r, "theme_name", timeout=3.0))
        if v:
            return v
    except Refused:
        pass
    return _disp(r).get("theme")


def _theme_set(r, name, settle=3.0):
    try:
        bench.cfg_set(r, "theme_name", name)
    except Refused:
        pass
    if _theme_now(r) != name:
        _disp_set(r, "theme", name)
    time.sleep(settle)
    now = _theme_now(r)
    if now != name:
        raise Refused(f"{r.name}: the theme reads {now!r} after asking {name!r}")


def _theme_back(o, n, r, theme0):
    """The theme as found, read back; written while the GUI is stopped when neither cfg nor the web page did it"""
    if not theme0:
        return
    try:
        _theme_set(r, theme0)
    except CATCH as e:
        o.st.ev(f"{n}: the theme not put back live: {e}", "bad")
    try:
        if _settled_param(r, "theme_name", "") != theme0 or _theme_now(r) != theme0:
            q = theme0.replace("'", "''")
            oa.gui_restart(o, n, f"the theme put back to {theme0} (the live set did not)",
                           f"sqlite3 -cmd '.timeout 3000' /mnt/params.db "
                           f"\"insert or replace into params(name,val) values('theme_name','{q}')\"")
    except CATCH as e:
        o.st.ev(f"{n}: the theme {theme0!r} not put back: {e}", "bad")


# ---- Settings walked by focus? (the MFK's focus as the GUI says it) ----

def _focus(r):
    return oa.focus(r)


def _fkey(f):
    return (str(f.get("kind") or ""), str(f.get("text") or ""))


def _page_walk(o, r, steps=80, every=0, label="walk"):
    """Settings open on a tab: the MFK up to the page's top, then down it one detent at a time to its end (the focus
    the same three reads running: the group does not wrap); every focus read on the way down [(kind, text)], and with
    every, the OCR text of the page's picture each every detents (labels and card headers are no focus)"""
    # still: the same object three reads running, by its id: rows with no text of their own ('object', '') come
    # several in a row (Screen always off, Panel stripes fix, Spectrum) and ended the walk there (12-04: 8 of the
    # Display page's 60-odd steps, its 3D rows never reached)
    seen, texts, last, same = [], [], None, 0
    for _ in range(steps):                      # up to the top
        fr = _focus(r)
        f = _fkey(fr) + (str(fr.get("id") or ""),)
        same = same + 1 if f == last else 0
        last = f
        if same >= 2:
            break
        oa.turn(r, "mfk", -1, SET, rest=0.3)
    last, same = None, 0
    for k in range(steps):
        fr = _focus(r)
        seen.append(_fkey(fr))
        f = seen[-1] + (str(fr.get("id") or ""),)
        if every and k % every == 0:
            p = _snap(r, label)
            texts.append(oa.ocr(p, box=PAGE_BOX, psm=6, scale=2))
            _drop(p)
        same = same + 1 if f == last else 0
        last = f
        if same >= 2:
            break
        oa.turn(r, "mfk", 1, SET, rest=0.35)
    return seen, "\n".join(texts).upper()


def _settings_open(r, tab):
    _bi()._settings(r, tab)


def _settings_close(r):
    _bi()._settings_close(r)


# =====================================================================================================================
# plook-sentry-pages: the Sentry's pages A-H on both, the X6100 made like the X6200 first (lookfeel-sentry-a..h)
# =====================================================================================================================

PAGES = "ABCDEFGH"
# Kept the X6100's own beyond suite.PHOTO_OWN: what transmits or reports by itself (links to RF, beacons, the apps'
# Auto and heartbeat, PSK Reporter, TX levels), the microphone, walkie mode, and the band list's region (copied, the
# next start would move the X6100's band rows: band_plan_reload's follow_region)
PAGES_OWN = re.compile(r"(^comp$|cessb|tune_pwr|rade_pwr|_to_rf|talk_bt|cw_bcn|pskreporter|_auto$|js8_hb|^walkie$|"
                       r"line_in|^mic$|^hmic$|^imic$|^moni$|band_region|band_edges_region|^eth|hostname|token)", re.I)
# rows the GUI moves by itself as it runs (the dial, the band): not judged after the undo, only said
TUNING_ROWS = re.compile(r"(freq|vfo|band_id|^band$|_band$|_time$|_at$|last_)", re.I)


class _Hosts:
    """suite.py's readers take a run with host(name): the orc's radios as one"""

    def __init__(self, o):
        self.o = o

    def host(self, n):
        return self.o.r[n].host


def _rows_sql(rows):
    """suite.write_rows' statements for rows ({name, to}; to None deletes): params, per-mode and per-band rows"""
    import suite
    sql = []
    for r in rows:
        m = re.fullmatch(r"mode(\d+)\.(\w+)", r["name"])
        if m and m.group(2) in suite.MODE_ROWS:
            if r["to"] is None:
                sql.append(f"delete from mode_params where mode={int(m.group(1))} and name='{m.group(2)}';")
            elif re.fullmatch(r"-?\d+", str(r["to"])):
                sql.append(f"insert or replace into mode_params(mode,name,val) values({int(m.group(1))},"
                           f"'{m.group(2)}',{int(r['to'])});")
            continue
        b = re.fullmatch(r"band(\d+)\.(\w+)", r["name"])
        if b:
            if r["to"] is None:
                sql.append(f"delete from band_params where bands_id={int(b.group(1))} and name='{b.group(2)}';")
            elif re.fullmatch(r"-?\d+", str(r["to"])):
                sql.append(f"insert or replace into band_params(bands_id,name,val) values({int(b.group(1))},"
                           f"'{b.group(2)}',{int(r['to'])});")
            continue
        k = r["name"].replace("'", "''")
        if r["to"] is None:
            sql.append(f"delete from params where name='{k}';")
        else:
            v = str(r["to"]).replace("'", "''")
            sql.append(f"insert or replace into params(name,val) values('{k}','{v}');")
    return "BEGIN;\n" + "\n".join(sql) + "\nCOMMIT;\n"


def _write_rows(o, n, rows, state, why, backup=None):
    """rows and the whole GUI state file written into n's params.db and /mnt/gui_state.conf while its GUI is stopped
    (it writes both as it ends): the statements and the state go to /mnt/bench_backups first (SSH's stdin: no value
    passes through a shell); backup: params.db and the state file copied there before (sqlite's .backup)"""
    r = o.r[n]
    body = "".join(f"{k}={v}\n" for k, v in state.items() if re.fullmatch(r"[\w.]+", k) and "\n" not in str(v))
    bench.ssh(r.host, f"mkdir -p {BK}; cat > {BK}/plook_rows.sql", input=_rows_sql(rows))
    bench.ssh(r.host, f"cat > {BK}/plook_state.conf", input=body)
    pre = ""
    if backup:
        pre = (f"sqlite3 -cmd '.timeout 3000' /mnt/params.db '.backup {BK}/{backup}.db'\n"
               f"cp -p /mnt/gui_state.conf {BK}/{backup}.conf 2>/dev/null\n")
    oa.gui_restart(o, n, why, f"{pre}sqlite3 -cmd '.timeout 3000' /mnt/params.db < {BK}/plook_rows.sql\n"
                              f"cp {BK}/plook_state.conf /mnt/gui_state.conf")


def _photo_sync(o, src, dst, holder):
    """dst made like src for the pictures (suite.photo_sync's rule: everything but the radio's own hardware and
    identity, PHOTO_OWN, STATE_OWN): what it had kept for _photo_undo in holder["keep"] (set before anything is
    written, so a write cut short is undone too), kept in the run's folder as well"""
    import suite
    hs = _Hosts(o)
    ps, pd = suite.params(hs, src), suite.params(hs, dst)
    rows = [(k, pd.get(k), ps.get(k)) for k in sorted(set(ps) | set(pd))
            if ps.get(k) != pd.get(k) and not suite.PHOTO_OWN.search(k) and not PAGES_OWN.search(k)]
    ms, md = suite.mode_params(hs, src), suite.mode_params(hs, dst)
    rows += [(k, md.get(k), ms.get(k)) for k in sorted(set(ms) | set(md)) if ms.get(k) != md.get(k)]
    bs, bd = suite.band_rows(hs, src), suite.band_rows(hs, dst)
    rows += [(k, bd.get(k), bs.get(k)) for k in sorted(set(bs) | set(bd))
             if bs.get(k) != bd.get(k) and not suite.PHOTO_OWN.search(k.split(".", 1)[1])
             and not PAGES_OWN.search(k.split(".", 1)[1])]
    gs, gd = suite.gui_state(hs, src), suite.gui_state(hs, dst)
    state = dict(gd, **{k: v for k, v in gs.items() if not suite.STATE_OWN.match(k)})
    keep = holder["keep"] = {"rows": [{"name": k, "was": was, "to": to} for k, was, to in rows], "state": gd}
    try:
        with open(os.path.join(_oc().run_dir(o), f"plook_photo_sync_{dst}_undo.json"), "w") as f:
            json.dump(keep, f, indent=1)
    except OSError:
        pass
    _write_rows(o, dst, keep["rows"], state, f"made like {src} for the pages' pictures",
                backup=f"params-plook-pages-{int(time.time())}")
    return keep


def _photo_undo(o, dst, keep):
    """dst's own rows and GUI state back; the rows it had read back (those that differ: [name])"""
    import suite
    _write_rows(o, dst, [{"name": x["name"], "to": x["was"]} for x in keep["rows"]], keep["state"],
                "its own settings back after the pages' pictures")
    hs = _Hosts(o)
    now = dict(suite.params(hs, dst), **suite.mode_params(hs, dst), **suite.band_rows(hs, dst))
    return [x["name"] for x in keep["rows"] if now.get(x["name"]) != x["was"] and
            not TUNING_ROWS.search(x["name"].split(".", 1)[-1])]


def t_sentry_pages(o):
    """The Sentry's pages A to H (H: AIRSPACE) on both radios, photographed together, after the X6100 was made like the
    X6200 (photo_sync: its settings, per-mode and per-band rows and GUI state, written while its GUI was stopped): each
    page's state ('pg' the letter, H's window 'Airspace') within 25 s, the pair of pictures in the Sentry's gold on
    black (cyan, blue, purple under 1 %) and alike (more than DIFF_SHARE apart: a LOOK); back to A, the X6100's own
    settings put back and read back"""
    import suite
    res, bad, look = {"pages": {}}, [], []
    holder = {}
    f0, m0 = int(o.r[H.A].state.get("freq", 0)), int(o.r[H.A].state.get("mode", 2))
    try:
        with o.step(f"{H.A} made like {H.B} for the pictures (its GUI restarted with the rows written)") as s:
            keep = _photo_sync(o, H.B, H.A, holder)
            res["synced"] = {"rows": len(keep["rows"]), "state": len(keep["state"])}
            s.confirm(f"{len(keep['rows'])} rows, the GUI state")
        o.changing += 1
        try:
            for p in PAGES:
                with o.step(f"page {p} on both within 25 s, photographed together: gold on black, alike") as s:
                    if p == "H":
                        for r in o.r.values():
                            r.take_control()
                            r.send("open sentry H")
                        for r in o.r.values():
                            r.wait("AIRSPACE (page H)", lambda r=r: r.state.get("win") == "Airspace", 25)
                    else:
                        th = [threading.Thread(target=bench.open_page, args=(r, p)) for r in o.r.values()]
                        [t.start() for t in th]
                        [t.join(25) for t in th]
                        off = {n: r.state.get("pg") for n, r in o.r.items() if r.state.get("pg") != p}
                        if off:
                            raise Refused(f"not on page {p} within 25 s: {off}")
                    time.sleep(1.5)
                    paths = bench.screenshots_both(list(o.r.values()), f"plook-pages {p}")
                    if not all(paths.get(n) for n in o.r):
                        raise Refused(f"page {p}: a picture missing ({paths})")
                    _keep_shot(o, f"page {p}", paths)
                    pal = {n: suite.palette(x)["off"] for n, x in paths.items()}
                    d = suite.picture_diff([paths[H.A], paths[H.B]])
                    res["pages"][p] = {"off_pct": pal, "differs": None if d is None else round(d, 3)}
                    old = [n for n, v in pal.items() if v >= suite.OFF_PALETTE_FLAG]
                    if old:
                        bad.append(f"{p}: {old} {pal} % cyan/blue/purple")
                    if d is not None and d > suite.DIFF_SHARE:
                        look.append(f"{p}: {d:.0%} differs")
                    s.confirm(f"off-palette {pal} %, {0 if d is None else d:.0%} differs")
        finally:
            o.changing -= 1
    except CATCH as e:
        bad.append(str(e))
    finally:
        try:
            o.both_page("A")
        except CATCH as e:
            o.st.ev(f"not both on A: {e}", "bad")
        if holder.get("keep") is not None:
            try:
                left = _photo_undo(o, H.A, holder["keep"])
                res["undo_left"] = left
                if left:
                    bad.append(f"{H.A}: rows not back after the pictures: {left[:12]}")
            except CATCH as e:
                bad.append(f"{H.A}: its own settings not put back: {e}")
        try:
            if f0:
                o.both({"freq": f0, "mode": m0})
        except CATCH:
            pass
        oa.home_both(o)
    if bad:
        return False, "; ".join(bad), res
    if look:
        return None, f"every page in the Sentry's look on both after the sync; to look at: {'; '.join(look)}", res
    return True, f"pages {PAGES} on both after the sync: gold on black, alike ({res['pages']})", res


# =====================================================================================================================
# plook-classic: the classic radio screen on both, alike; back by APP's Sentry tile (lookfeel-classic-main-screen)
# =====================================================================================================================

def _tile_to(o, r, word, steps=30):
    """The icon grid open: the MFK walked tile by tile (focus? read: its cell, the tile chosen; the grid is one focus
    and its text every tile's, so 'Sentry' was found on Modes, which opened, 12-04) to the tile reading word, and
    pressed"""
    f = _focus(r)
    seen = []
    if "cell" not in f:
        raise Refused(f"{r.name}: focus? gives no cell (a GUI from before it): the tile chosen cannot be read")
    for _ in range(steps):
        t = str(f.get("cell") or "")
        seen.append(t[:24])
        if re.search(rf"\b{word}\b", t, re.I):
            r.take_control()
            r.send("key MFK 1")
            time.sleep(0.15)
            r.send("key MFK 0")
            return t
        r.take_control()
        r.send("knob mfk 1")
        time.sleep(0.45)
        f = _focus(r)
    raise Refused(f"{r.name}: no tile like {word!r} within {steps} MFK steps (saw {seen[-8:]})")


def t_classic(o):
    """Both radios to the classic radio screen as by hand (F SYSTEM, the MFK to CLASSIC RADIO, F2): the state's page
    '' and window '' on each; both photographed together: the Sentry's colours on each and the pair alike, the status
    row, S-meter, band plan strip and waterfall drawn on both, the same buttons (fkeys?) and their words read; back to
    the Sentry by APP's Sentry tile (the icon menus on for it, the MFK walked to the tile by focus?); F SYSTEM's START
    IN (sentry_home) as found, F's choice and the icon menus put back"""
    import suite_cover_b as cb
    ws = _ws()
    res = {}
    home0 = {n: str(oa.cfg(r, "sentry_home")) for n, r in o.r.items()}
    sys0 = {n: cb.gstate(r.host).get("s.sys") for n, r in o.r.items()}
    icons0 = {n: _disp(r).get("icon_menus") for n, r in o.r.items()}
    try:
        with o.step("both: F SYSTEM, MFK to CLASSIC RADIO, F2: page '' and window '' on each") as s:
            o.changing += 1
            try:
                def to(n, r):
                    r.take_control()
                    cb.to_classic(r, r.host)
                    return {"pg": r.state.get("pg"), "win": r.state.get("win")}
                res["state"] = H.in_parallel(o, to, wait=60)
                oa.align(o)
            finally:
                o.changing -= 1
            if any(v["pg"] != "" or v["win"] for v in res["state"].values()):
                raise Refused(f"not the classic screen: {res['state']}")
            s.confirm(str(res["state"]))
        with o.step("both photographed together: gold on black, alike; status row, meter, strip, waterfall, "
                    "buttons") as s:
            time.sleep(1.5)
            paths = bench.screenshots_both(list(o.r.values()), "plook classic")
            if not all(paths.get(n) for n in o.r):
                raise Refused(f"a picture missing ({paths})")
            _keep_shot(o, "the classic screen", paths)
            ok, look, words = ws._palette_pair(paths, "classic")
            parts = {}
            for n, pth in paths.items():
                # the waterfall of the quiet cable is near black (the X6100's): its own lower level
                parts[n] = {k: round(ws._lit(pth, box, lvl), 3) for k, box, lvl in
                            (("status", STATUS_BOX, 60), ("meter", METER_BOX, 60), ("strip", STRIP_BOX, 60),
                             ("wf", WF_BOX, 12))}
            keys = {n: [oa.flat(t) for t in oa.fkeys(r)[0]] for n, r in o.r.items()}
            words_b = {n: " ".join(oa.ocr(oa.shot(o, r, "classic buttons"), box=BTN_BOX, psm=11, scale=2).upper()
                                   .split()) for n, r in o.r.items()}
            res.update(parts=parts, keys=keys, look=words)
            dark = [f"{n} {k}" for n, v in parts.items() for k, x in v.items() if x < 0.003]
            if not ok:
                raise Refused(f"not in the Sentry's colours: {words}")
            if dark:
                raise Refused(f"parts not drawn: {dark} ({parts})")
            # each radio's button page is its own (the one it was left on: VOL 1:2 here, MFK 2:4 there, 11-29), not a
            # thing to make alike: each shows five buttons headed by a page key
            bad_keys = {n: k for n, k in keys.items()
                        if len(k) != 5 or not re.match(r"\(?(VOL|MFK|APP|MEM|KEY|DFN|DFL|GEN)\s*\d+:\d+\)?", k[0] or "")}
            if bad_keys:
                raise Refused(f"the buttons: no page of five headed by its page key: {bad_keys}")
            # the buttons drawn (lit in their box): their words are fkeys?'s above, which OCR of the small caps only
            # misread ('VO 22' for VOL 1:2, 11-29/12-04)
            btn_lit = {n: round(ws._lit(pth, BTN_BOX, 60), 3) for n, pth in paths.items()}
            res["buttons_lit"] = btn_lit
            unlit = [n for n, x in btn_lit.items() if x < 0.003]
            if unlit:
                raise Refused(f"the buttons not drawn on {unlit}: {btn_lit} (OCR read {words_b})")
            res["look_flag"] = look
            s.confirm(f"{words}; {keys[H.A]}")
        with o.step("APP's Sentry tile on both (icon menus on): the Sentry again") as s:
            o.changing += 1
            try:
                def back(n, r):
                    if not icons0[n]:
                        _disp_set(r, "icon_menus", 1)
                        time.sleep(0.8)
                    cb.ctap(r, "APP", gap=1.2)
                    t = _tile_to(o, r, "Sentry")
                    r.wait("the Sentry", lambda: bool(r.state.get("pg")), 10)
                    return f"{t[:30]!r} -> page {r.state.get('pg')}"
                res["back"] = H.in_parallel(o, back, wait=60)
            finally:
                o.changing -= 1
            s.confirm(str(res["back"]))
        with o.step("F SYSTEM's START IN as found on both") as s:
            now = {n: str(oa.cfg(r, "sentry_home")) for n, r in o.r.items()}
            if now != home0:
                raise Refused(f"START IN (sentry_home) {home0} -> {now}")
            s.confirm(f"sentry_home {now}")
        if res.get("look_flag"):
            return None, f"the classic screen on both, back by the Sentry tile; to look at: {res['look']}", res
        return True, f"the classic screen on both alike ({res['look']}), back by APP's Sentry tile ({res['back']})", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                if not icons0.get(n) and _disp(r).get("icon_menus"):
                    _disp_set(r, "icon_menus", 0)
            except CATCH:
                pass
            try:
                cb.sys_back(r, r.host, sys0.get(n))
            except CATCH:
                pass
        oa.home_both(o)


# =====================================================================================================================
# plook-vol-press: VOL's press closes nothing, types nothing, is ESC on the main screen, one press held
# (input-vol-press)
# =====================================================================================================================

def _vol(r, held=False, rest=1.2):
    r.take_control()
    r.send("key VOL 1")
    time.sleep(2.0 if held else 0.15)
    r.send("key VOL 0")
    time.sleep(rest)


CQMOD_BOX = (100, 70, 700, 170)      # the text window (text_popup.c: y 80, 560 wide, centred)


def _box_read(o, r, label):
    """The text window's text: focus?'s when the focus is on the text field (a keyboard plugged in), and its picture's
    OCR (the on-screen keys have the focus otherwise)"""
    f = _focus(r)
    t = oa.ocr(oa.shot(o, r, label), box=CQMOD_BOX, psm=6, scale=2)
    return {"kind": f.get("kind"), "text": f.get("text") if f.get("kind") == "textarea" else None,
            "ocr": " ".join(t.split())}


def _walk_mark(r):
    """Whether the knob line shows VOL in its edit form ('Volume: [0]'), from its picture: True, False, None unread"""
    p = _snap(r, "vol line")
    t = oa.ocr(p, box=KNOB_BOX, psm=6, scale=3).upper()
    _drop(p)
    if "VOLUME" not in t and "VOL" not in t:
        return None
    return "[" in t or "]" in t


def t_vol_press(o):
    """VOL's press on both: in an app (Time Signal) short and held 2 s, the window still open; in a text field (FT8's
    CQ Modifier box) short and held, the box still open and its text as it was (focus?'s text, or the placeholder
    'CQ modifier' read on the picture), the box then given its own text back; on the main screen (classic) it is ESC:
    the MFK held starts the walk over the screen's values, VOL ends it at once ('MFK: its own control again' within
    1.5 s, its own end would take 6 s); held 2 s it is one press: the walk ended once and VOL's knob line in the same
    form after (a second press would switch VOL's edit/select)"""
    res = {}
    cq0 = {}
    try:
        with o.step("Time Signal on both: VOL short, then held 2 s: still open") as s:
            oa.page_both(o, "A")
            oa.open_both(o, TIMESIG, "Time Signal")

            def app(n, r):
                for held in (False, True):
                    _vol(r, held, rest=1.5)
                    if oa.win(r) != "Time Signal":
                        raise Refused(f"{n}: VOL {'held' if held else 'pressed'}: the screen shows {oa.win(r)!r}")
                return "open"
            res["app"] = oa.each(o, app)
            oa.close_both(o)
            s.confirm(str(res["app"]))
        with o.step("FT8's CQ Modifier box on both: VOL short and held: open, nothing typed; its text back") as s:
            oa._ft8_open(o)

            def box(n, r):
                cq0[n] = str(oa.cfg(r, "ft8_cq_modifier"))
                oa.press_label(r, r"^CQ Modifier", ("FT8",), rest=1.2)
                a = _box_read(o, r, "cq box before")
                _vol(r, False)
                b = _box_read(o, r, "cq box after VOL")
                _vol(r, True)
                c = _box_read(o, r, "cq box after VOL held")
                t0 = time.time()
                r.send(f"type {cq0[n]}")                    # its own text and Enter: the box closed as found
                time.sleep(1.5)
                back = str(oa.cfg(r, "ft8_cq_modifier"))
                out = {"before": a, "after": b, "held": c, "back": back, "said": oa.msgs_since(r, t0)[-2:]}
                still = all(oa.ocr_has(x["ocr"], "CQ modifier") if not cq0[n] else
                            oa.squash(cq0[n]) in oa.squash(x["ocr"]) for x in (b, c))
                same = all(x["text"] == a["text"] for x in (b, c)) if a["text"] is not None else still
                if not still or not same:
                    raise Refused(f"{n}: the box after VOL: {out}")
                if back != cq0[n]:
                    raise Refused(f"{n}: the CQ modifier reads {back!r} after its text was given back ({cq0[n]!r})")
                return out
            res["text"] = oa.each(o, box, wait=90)
            oa._ft8_close(o)
            oa.close_both(o)
            s.confirm(str({n: v["held"] for n, v in res["text"].items()}))
        with o.step("the classic screen on both: the MFK held starts the walk, VOL ends it within 1.5 s") as s:
            _classic_both(o)

            def walk(n, r):
                with _disp_kept(r, {"knob_press_next": 0}):   # its press watch takes the long press otherwise
                    r.take_control()
                    t0 = time.time()
                    r.send("key MFK 1")
                    time.sleep(1.5)
                    r.send("key MFK 0")
                    oa.wait_msg(r, t0, r"press to change it", 4)
                    t1 = time.time()
                    _vol(r, False, rest=0.1)
                    said = oa.wait_msg(r, t1, r"MFK: its own control again", 1.6)
                    p = oa.shot(o, r, "walk ended by VOL")
                return {"said": said, "after_s": round(time.time() - t1, 1), "picture": os.path.basename(p or "")}
            res["esc"] = oa.each(o, walk, wait=40)
            s.confirm(str(res["esc"]))
        with o.step("VOL held 2 s on the walk: one press (the walk ended once, VOL's knob line as before)") as s:
            def held(n, r):
                with _disp_kept(r, {"knob_info": 1, "knob_lines_stay": 1, "knob_press_next": 0}):
                    time.sleep(0.8)
                    before = _walk_mark(r)
                    r.take_control()
                    t0 = time.time()
                    r.send("key MFK 1")
                    time.sleep(1.5)
                    r.send("key MFK 0")
                    oa.wait_msg(r, t0, r"press to change it", 4)
                    t1 = time.time()
                    _vol(r, True, rest=2.0)
                    ends = _msgs(r, t1, r"MFK: its own control again")
                    after = _walk_mark(r)
                out = {"ended": len(ends), "vol_line_edit": (before, after)}
                if len(ends) != 1:
                    raise Refused(f"{n}: VOL held 2 s on the walk: {out} (the walk ended once wanted)")
                if before is None or after is None or before != after:
                    raise Refused(f"{n}: VOL's knob line before/after the held press: {out} (the same form wanted)")
                return out
            res["held"] = oa.each(o, held, wait=60)
            s.confirm(str(res["held"]))
        return True, (f"VOL's press on both: apps open, nothing typed, ESC on the main screen, one press held: "
                      f"{res}"), res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                if n in cq0 and str(oa.cfg(r, "ft8_cq_modifier")) != cq0[n]:
                    bench.cfg_set(r, "ft8_cq_modifier", cq0[n])
            except CATCH:
                pass
        try:
            oa._ft8_close(o)
        except CATCH:
            pass
        oa.home_both(o)


# =====================================================================================================================
# plook-region-plan: the band list's edges and the apps' frequencies follow the region
# (main-screen-band-list-region-edges, main-screen-app-frequencies-follow-region)
# =====================================================================================================================

# db.cpp region_bands: (Region 1, 2, 3) edges of the rows that follow the region
REGION_EDGES = {"160m": ((1810000, 2000000), (1800000, 2000000), (1800000, 2000000)),
                "80m": ((3500000, 3800000), (3500000, 4000000), (3500000, 3900000)),
                "40m SSB": ((7040000, 7200000), (7040000, 7300000), (7040000, 7200000)),
                "6m": ((50000000, 53900000), (50000000, 54000000), (50000000, 54000000))}
# digi_freqs.c, by region: PSK's 40 m dial (type 6) and Olivia's 160 m and 40 m (type 7), the MANUAL's Band plan
PSK40 = {1: 7040000, 2: 7070000, 3: 7035000}
OLIVIA_R2 = (1825500, 7038500)
# field/bands.c field_band_freq: 80 m and 40 m phone by region, 6 m's CW (Region 1 50.060, else 50.090)
FIELD_PHONE = {1: {"80m": 3760000, "40m": 7118000}, 2: {"80m": 3860000, "40m": 7200000}}


def _bands(r):
    st, d = oa.http_json(r, "/api/bands")
    if st != 200 or not isinstance(d, list):
        raise Refused(f"{r.name}: GET /api/bands {st}")
    return {b["name"]: b for b in d}


def _digi(r):
    st, d = oa.http_json(r, "/api/digital_modes/lists")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/digital_modes/lists {st}")
    return d


def _region(o, reg):
    """band_region reg on both (cfg, read back), the GUI's band list moved (its log), a moment for the plan"""
    def one(n, r):
        bench.cfg_set(r, "band_region", reg)
        oa.wait_cfg(r, f"band_region {reg}", lambda v: str(v) == str(reg), "band_region", 6)
        time.sleep(1.5)
        return str(oa.cfg(r, "band_edges_region"))
    return H.in_parallel(o, one, wait=30)


def _bands_use_at(o, start, mode, steps, band, f, want_mode):
    """Both from start: the Bands app (119) open, the MFK steps rows, its press tunes band's typical frequency f"""
    oa.align(o, start, mode)
    oa.open_both(o, BANDS_ACTION, "Bands", start, mode)

    def one(n, r):
        t0 = time.time()
        oa.turn(r, "mfk", steps, "Bands", rest=0.8)
        oa.press(r, "MFK", "Bands", rest=0.2)
        r.wait(f"{band}'s {f / 1e6:.3f} MHz", lambda: int(r.state.get("freq", 0)) == f, 5)
        said = oa.wait_msg(r, t0, rf"{band}: {f / 1e6:.3f} MHz", 4)
        r.wait(f"mode {want_mode}", lambda: int(r.state.get("mode", -1)) == want_mode, 4)
        return said
    o.changing += 1
    try:
        got = oa.each(o, one)
        H.alike(o, ("freq", "mode"))
    finally:
        o.changing -= 1
    return got


def t_region_plan(o):
    """On both radios, Band plan Region 1, then Region 2 (cfg band_region), then Region 3: the band list's rows that
    follow the region (GET /api/bands: 160 m, 80 m, 40 m SSB, 6 m) take its edges (a row changed on the web page
    keeps its own: said); 7.250 MHz is Broadcast 41m in Region 1 and 40m SSB in Region 2 (cfg? band_id); the PSK,
    Olivia lists (GET /api/digital_modes/lists) name the region and PSK's 40 m dial (7.040, 7.070, 7.035), Olivia
    1.8255/7.0385 in Region 2; Field Ops' Bands app tunes 40 m phone 7.118 (R1) / 7.200 (R2) and 80 m 3.760 / 3.860.
    The region, the band rows and the dial put back as found (params.db kept in /mnt/bench_backups first)"""
    res = {"regions": {}}
    reg0 = {n: str(oa.cfg(r, "band_region")) for n, r in o.r.items()}
    rows0 = {n: _bands(r) for n, r in o.r.items()}
    edges0 = {n: str(oa.cfg(r, "band_edges_region")) for n, r in o.r.items()}
    f0, m0 = int(o.r[H.A].state.get("freq", 14200000)), int(o.r[H.A].state.get("mode", 2))
    for n, r in o.r.items():
        oa.ssh(r, f"mkdir -p {BK}; sqlite3 -cmd '.timeout 3000' /mnt/params.db "
                  f"'.backup {BK}/params-plook-region-{int(time.time())}.db'")
    try:
        for reg in (1, 2, 3):
            out = res["regions"][reg] = {}
            with o.step(f"Region {reg} on both: the band rows' edges, the lists, 7.250's band") as s:
                out["edges_region"] = _region(o, reg)
                if any(v != str(reg) for v in out["edges_region"].values()):
                    raise Refused(f"Region {reg}: the band list's region reads {out['edges_region']}")
                for n, r in o.r.items():
                    rows = _bands(r)
                    got, kept = {}, []
                    for name, edges in REGION_EDGES.items():
                        b, b0 = rows.get(name), rows0[n].get(name)
                        if not b:
                            continue
                        want = edges[reg - 1]
                        found_defaults = b0 and edges0[n].isdigit() and 1 <= int(edges0[n]) <= 3 and \
                            (b0["start_freq"], b0["stop_freq"]) == edges[int(edges0[n]) - 1]
                        if not found_defaults:
                            kept.append(name)       # changed on the web page: it keeps its own edges
                            if (b["start_freq"], b["stop_freq"]) != (b0["start_freq"], b0["stop_freq"]):
                                raise Refused(f"{n}: {name}, changed on the web page, moved to "
                                              f"{b['start_freq']}-{b['stop_freq']} in Region {reg}")
                            continue
                        got[name] = (b["start_freq"], b["stop_freq"])
                        if got[name] != want:
                            raise Refused(f"{n}: Region {reg}: {name} {got[name]} ({want} wanted)")
                    d = _digi(r)
                    psk = [hz for hz, _own in d.get("lists", {}).get("6", []) if 7000000 <= hz < 7100000]
                    oli = [hz for hz, _own in d.get("lists", {}).get("7", [])]
                    out[n] = {"rows": got, "kept_own": kept, "region": d.get("region"), "psk40": psk[:4]}
                    if int(d.get("region") or 0) != reg or PSK40[reg] not in psk:
                        raise Refused(f"{n}: Region {reg}: the lists say region {d.get('region')}, PSK 40 m {psk} "
                                      f"({PSK40[reg]} wanted)")
                    if reg == 2 and not all(hz in oli for hz in OLIVIA_R2):
                        raise Refused(f"{n}: Region 2: Olivia's list {oli[:8]} (1.8255 and 7.0385 wanted)")
                if reg in (1, 2):
                    o.both({"freq": 7250000, "mode": 0})
                    time.sleep(0.8)
                    ids = {n: str(oa.cfg(r, "band_id")) for n, r in o.r.items()}
                    rows = {n: _bands(r) for n, r in o.r.items()}
                    want_name = "Broadcast 41m" if reg == 1 else "40m SSB"
                    want_ids = {n: str(rows[n].get(want_name, {}).get("id")) for n in o.r}
                    out["7250"] = {"band_id": ids, "wanted": want_ids}
                    if ids != want_ids:
                        raise Refused(f"Region {reg}: 7.250 MHz in band ids {ids} ({want_name}: {want_ids} wanted)")
                    o.both({"freq": 14200000, "mode": 2})
                s.confirm(str({k: v for k, v in out.items()}))
            if reg in (1, 2):
                with o.step(f"Region {reg}: Field Ops' Bands app tunes 40 m and 80 m phone at the region's "
                            f"dials") as s:
                    want = FIELD_PHONE[reg]
                    out["field40"] = _bands_use_at(o, 14200000, 2, -2, "40m", want["40m"], 0)
                    out["field80"] = _bands_use_at(o, 14200000, 2, -4, "80m", want["80m"], 0)
                    oa.close_both(o)
                    s.confirm(f"40 m {want['40m'] / 1e6:.3f}, 80 m {want['80m'] / 1e6:.3f}")
        return True, f"the band list and the apps' dials follow the region on both: {res['regions']}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            oa.close_both(o)
        except CATCH:
            pass
        bad = []
        for n, r in o.r.items():
            try:
                bench.cfg_set(r, "band_region", reg0[n])
                time.sleep(2.0)
                now = _bands(r)
                diff = [k for k, b in rows0[n].items() if k in now and
                        (now[k]["start_freq"], now[k]["stop_freq"]) != (b["start_freq"], b["stop_freq"])]
                if diff:
                    bad.append(f"{n}: {diff}")
            except CATCH as e:
                bad.append(f"{n}: {e}")
        if bad:
            o.st.ev(f"the band rows not as found after the region was put back: {bad} (params.db copies in {BK})",
                    "bad")
            res["not_back"] = bad
        try:
            o.both({"freq": f0, "mode": m0})
        except CATCH:
            pass
        oa.home_both(o)


# =====================================================================================================================
# plook-screen-rec: APP 3:6's Screen rec, 20 s: the file, its streams, the Gallery (main-screen-screen-recording)
# =====================================================================================================================

REC_NAME = re.compile(r"screen-\d{8}-\d{6}\.avi$")


def _avi_info(r, path):
    """ffmpeg's reading of a recording on the radio (no ffprobe there): {w, h, fps, video, audio, mono, secs}"""
    out = oa.ssh(r, f"ffmpeg -hide_banner -i {shlex.quote(path)} 2>&1; true", 60)
    d = {}
    m = re.search(r"Video:\s*(\w+).*?(\d{3,4})x(\d{3,4}).*?([\d.]+)\s*(?:fps|tbr)", out)
    if m:
        d.update(video=m.group(1), w=int(m.group(2)), h=int(m.group(3)), fps=float(m.group(4)))
    a = re.search(r"Audio:\s*(\w+).*?(\d+)\s*Hz,\s*(\w+)", out)
    if a:
        d.update(audio=a.group(1), rate=int(a.group(2)), mono=a.group(3) == "mono")
    t = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", out)
    if t:
        d["secs"] = round(int(t.group(1)) * 3600 + int(t.group(2)) * 60 + float(t.group(3)), 1)
    return d


def _convert_mp4(r, name):
    """The web Gallery's own converter (WebCodecs and mp4-muxer in the page) run in headless Chromium over https:
    the MP4's size in bytes"""
    import orch_cov_w_network as nw
    # in the screen recordings' folder: /gallery alone opens on the folder list, no card on it
    with nw._page(r, "/gallery#screenrec", https=True, token=False, mic=False) as (page, _ctx):
        ok = page.evaluate("typeof canConvert === 'function' && canConvert()")
        if not ok:
            raise Refused(f"{r.name}: the Gallery page says this browser cannot convert (canConvert false)")
        if not page.evaluate("h264()"):
            # the bench's Chromium has WebCodecs but no H.264 encoder (none other on this computer, 12-04): the page
            # must not offer what it cannot do. -1: offered nothing, said why
            # the card comes once the page has fetched its list; its button goes once h264() answers
            js = ("(n) => { const c = [...document.querySelectorAll('div.card')].find(e => e.innerText && "
                  "e.innerText.includes(n)); return c ? c.innerText : ''; }")
            try:
                page.wait_for_function(f"(n) => ({js})(n).includes('cannot encode H.264')", arg=name, timeout=20000)
            except Exception:  # noqa: BLE001  (judged below on what the card reads)
                pass
            card = page.evaluate(js, name)
            if "Convert to MP4" in card or "cannot encode H.264" not in card:
                raise Refused(f"{r.name}: no H.264 encoder in this browser, the Gallery's card reads {card[:160]!r}")
            return -1
        size = page.evaluate("async (n) => { const b = await convert({kind: 'screenrec', name: n}, () => {}, "
                             "() => {}); return b.size; }", name)
    return int(size or 0)


def t_screen_rec(o):
    """On each radio: APP 3:6's Screen rec (the classic screen), the button reading Stop rec while it records, 20 s,
    Stop rec: 'Saved <file>' (one file); /mnt/screenrec has one new screen-YYYYMMDD-HHMMSS.avi, MJPEG 800x480 at 8 fps
    with mono audio, about 20 s long; GET /api/gallery lists it, its thumb is a JPEG, and the Gallery's own converter
    makes an MP4 of it in a browser (headless Chromium). The recording removed after"""
    ws = _ws()
    res = {}

    def one(n, r):
        before = ws._rec_files(r)
        out = res.setdefault(n, {})
        try:
            t0, said = ws._rec_start(o, r)
            if "Screen rec on" not in said:
                raise Refused(f"{n}: the recording not started: {said!r}")
            if not oa.fkey_of(r, r"^Stop rec"):
                keys = [oa.flat(t) for t in oa.fkeys(r)[0]]
                raise Refused(f"{n}: APP 3:6 does not read Stop rec while recording ({keys})")
            time.sleep(20.0)
            t_stop, stop = ws._rec_stop_t(o, r)
            out["pressed_s"] = round(t_stop - t0, 1)     # start press to stop press (11-29: 53 s, the way back to
            time.sleep(1.5)                               # APP 3:6 slow; the file 52.6 s, right)
            new = sorted(ws._rec_files(r) - before)
            out.update(said=said, stop=stop, files=[os.path.basename(x) for x in new])
            if len(new) != 1 or not REC_NAME.search(new[0]):
                raise Refused(f"{n}: new recordings {out['files']} (one screen-YYYYMMDD-HHMMSS.avi wanted)")
            name = os.path.basename(new[0])
            if not re.search(rf"Saved {re.escape(name)}|Saved 1 file", stop):
                raise Refused(f"{n}: Stop said {stop!r} (the file's name or how many wanted)")
            info = out["info"] = _avi_info(r, new[0])
            if (info.get("video") != "mjpeg" or (info.get("w"), info.get("h")) != (800, 480) or
                    abs(info.get("fps", 0) - 8) > 0.6 or not info.get("audio") or not info.get("mono") or
                    abs(info.get("secs", 0) - out["pressed_s"]) > 3):
                raise Refused(f"{n}: the recording reads {info} (MJPEG 800x480 8 fps, mono audio, as long as from "
                              f"its start press to Stop rec, {out['pressed_s']} s, wanted)")
            st, items = oa.http_json(r, "/api/gallery?kind=screenrec")
            listed = isinstance(items, list) and any(x.get("name") == name for x in items)
            ts, body = oa.http(r, f"/gallery/thumb/screenrec/{name}")
            out.update(listed=listed, thumb=ts)
            if not listed or ts != 200:
                raise Refused(f"{n}: the Gallery: listed {listed}, thumb {ts}")
            out["mp4_bytes"] = _convert_mp4(r, name)
            if out["mp4_bytes"] == -1:
                out["mp4"] = "the bench's browser has no H.264 encoder: the Gallery offers no conversion, and says so"
            elif out["mp4_bytes"] < 20000:
                raise Refused(f"{n}: the Gallery's MP4 is {out['mp4_bytes']} bytes")
            return out
        finally:
            ws._rec_off(o, r)
            ws._rec_clean(r, before)

    try:
        for n, r in _both(o):
            with o.step(f"{n}: Screen rec 20 s, Stop rec: the file, its streams, the Gallery and its MP4") as s:
                s.confirm(str(one(n, r)))
        return True, f"screen recordings on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-keys-*: Settings > Keys through the web Keys page, each key pressed (settings-keys-*)
# =====================================================================================================================

def _keys(r):
    import suite_cover_b as cb
    return cb.keys_get(cb.ip_of(r))


def _keys_set(r, key, val=None):
    import suite_cover_b as cb
    cb.keys_set(cb.ip_of(r), key, val)


def _key_val(r, group, kid, want, secs=4.0):
    """A key's action as GET /api/keys reads it, waited for until it is want (the GUI applies a keys_set on its own
    thread, later: read at once it was the old one, 'long_gen reads 1 after asking 11', 11-29); the last read"""
    end, got = time.time() + secs, None
    while True:
        got = next((p["val"] for p in _keys(r)[group] if p["id"] == kid), None)
        if got == want or time.time() > end:
            return got
        time.sleep(0.3)


def _keys_back(o, n, r, k0):
    import suite_cover_b as cb
    try:
        if not cb.keys_put_back(cb.ip_of(r), k0):
            o.st.ev(f"{n}: the keys' actions not all back as found", "bad")
    except CATCH as e:
        o.st.ev(f"{n}: the keys' actions not put back: {e}", "bad")


def _wf3d_back(r, v0):
    try:
        if v0 in (0, 1) and _wf3d(r) != v0:
            _disp_set(r, "wf_3d", v0)
    except CATCH:
        pass


PAGE_KEYS = ("GEN", "APP", "KEY", "MSG", "DFN", "DFL")


def t_keys_long(o):
    """Settings > Keys > PAGE KEYS, LONG PRESS on each radio (the classic screen): GEN's long press given Screen rec
    on/off (POST /api/keys long_gen, GET reads it): GEN held starts a recording ('Screen rec on'), held again saves it;
    APP, KEY, MSG, DFN and DFL each given WF 3D on/off: each held switches the 3D waterfall (wf_3d) and back. Every
    key's action, wf_3d and the recording put back"""
    import suite_cover_b as cb
    ws = _ws()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            k0 = _keys(r)
            w0 = _wf3d(r)
            before = ws._rec_files(r)
            try:
                with o.step(f"{n}: GEN's long press Screen rec on/off: held, a recording; held again, saved") as s:
                    _oc().classic(r)
                    rec = _action(k0, "Screen rec on/off")
                    _keys_set(r, "long_gen", rec)
                    got = _key_val(r, "page", "long_gen", rec)
                    if got != rec:
                        raise Refused(f"{n}: long_gen reads {got} after asking {rec}")
                    t0 = time.time()
                    cb.chold(r, "GEN", 1.4)
                    on = oa.wait_msg(r, t0, r"Screen rec on", 6)
                    time.sleep(3.0)
                    t1 = time.time()
                    _oc().classic(r)
                    cb.chold(r, "GEN", 1.4)
                    saved = oa.wait_msg(r, t1, r"^Saved", 15)
                    new = sorted(ws._rec_files(r) - before)
                    out["gen"] = {"on": on, "saved": saved, "files": [os.path.basename(x) for x in new]}
                    if len(new) != 1:
                        raise Refused(f"{n}: GEN held twice: {out['gen']} (one new recording wanted)")
                    s.confirm(str(out["gen"]))
                with o.step(f"{n}: APP, KEY, MSG, DFN, DFL each held with WF 3D on/off: wf_3d switches and back") as s:
                    wf = _action(k0, "WF 3D on/off")
                    for key in PAGE_KEYS[1:]:
                        _keys_set(r, f"long_{key.lower()}", wf)
                        got = _key_val(r, "page", f"long_{key.lower()}", wf)
                        if got != wf:
                            raise Refused(f"{n}: long_{key.lower()} reads {got} after asking {wf}")
                        flips = []
                        for _ in range(2):
                            _oc().classic(r)
                            v = _wf3d(r)
                            cb.chold(r, key, 1.4)
                            now = _wait_wf3d(r, 1 - v)
                            flips.append(f"{v}->{now}")
                            if now != 1 - v:
                                raise Refused(f"{n}: {key} held with WF 3D on/off: wf_3d {v} -> {now}")
                            time.sleep(0.5)
                        out[key] = flips
                    s.confirm(str({k: out[k] for k in PAGE_KEYS[1:]}))
            finally:
                _keys_back(o, n, r, k0)
                _wf3d_back(r, w0)
                ws._rec_off(o, r)
                ws._rec_clean(r, before)
        return True, f"the page keys' long presses do their actions on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_keys_top(o):
    """Settings > Keys > TOP AND SIDE KEYS on each radio (the classic screen, both VFOs on 14.200 USB so the VFO key
    moves no dial): A/B's press given WF 3D on/off (POST /api/keys press_ab, GET reads it): tapped, wf_3d switches and
    the VFO stays; A/B's hold given it too: held, the same; on the X6100 PRE's press too (PRE kept); Reset to own
    (reset_top): every top key reads its own job again (-1) and A/B's tap swaps the VFOs again, a second tap back.
    Every key's action and wf_3d put back"""
    import suite_cover_b as cb
    res = {}
    try:
        with o.step("both on 14.200 USB on VFO B and VFO A, VFO A last") as s:
            o.both({"vfo": 0, "split": 0, "freq": 14200000, "mode": 2})
            o.both({"vfo": 1, "freq": 14200000, "mode": 2})
            o.both({"vfo": 0, "freq": 14200000, "mode": 2})
            s.confirm("VFO A and B on 14.200 USB on both")
        for n, r in _both(o):
            out = res[n] = {}
            k0 = _keys(r)
            w0 = _wf3d(r)
            try:
                with o.step(f"{n}: A/B pressed and held with WF 3D on/off; X6100 PRE too: wf_3d switches, VFO and "
                            f"PRE stay") as s:
                    _oc().classic(r)
                    wf = _action(k0, "WF 3D on/off")
                    plan = [("press_ab", "AB", False), ("hold_ab", "AB", True)]
                    if any(t["id"] == "pre" for t in k0["top"]):
                        plan.append(("press_pre", "PRE", False))
                    for key, name, held in plan:
                        if key == "hold_ab":
                            _keys_set(r, "press_ab", -1)    # the press its own (the VFO) again: the hold judged alone
                        _keys_set(r, key, wf)
                        kid = key.split("_", 1)[1]
                        got = cb.top_of(_keys(r), kid)["hold" if held else "press"]
                        if got != wf:
                            raise Refused(f"{n}: {key} reads {got} after asking {wf}")
                        vfo0, pre0, v = r.state.get("vfo"), r.state.get("pre"), _wf3d(r)
                        if held:
                            cb.chold(r, name, 1.4)
                        else:
                            cb.ctap(r, name, gap=0.6)
                        now = _wait_wf3d(r, 1 - v)
                        out[key] = {"wf_3d": f"{v}->{now}", "vfo": (vfo0, r.state.get("vfo")),
                                    "pre": (pre0, r.state.get("pre"))}
                        if now != 1 - v or r.state.get("vfo") != vfo0 or r.state.get("pre") != pre0:
                            raise Refused(f"{n}: {name} {'held' if held else 'pressed'} with WF 3D on/off: {out[key]}")
                        _wf3d_back(r, v)
                    s.confirm(str(out))
                with o.step(f"{n}: Reset to own: every top key its own job; A/B swaps the VFOs again") as s:
                    _keys_set(r, "reset_top")
                    time.sleep(0.6)
                    k = _keys(r)
                    not_own = [f"{t['id']} {t['press']}/{t['hold']}" for t in k["top"] if t["press"] != -1 or
                               t["hold"] != -1]
                    if not_own:
                        raise Refused(f"{n}: after reset_top not their own job: {not_own}")
                    _oc().classic(r)
                    vfo0, v = r.state.get("vfo"), _wf3d(r)
                    with bench.apart({"vfo": (0, 1)}, "plook-keys-top: A/B's own job swaps one radio's VFO "
                                                      "(both VFOs on the same dial)"):
                        cb.ctap(r, "AB", gap=0.8)
                        r.wait("the other VFO", lambda: r.state.get("vfo") != vfo0, 4)
                        swapped = r.state.get("vfo")
                        cb.ctap(r, "AB", gap=0.8)
                        r.wait("the VFO back", lambda: r.state.get("vfo") == vfo0, 4)
                    out["reset"] = {"vfo": (vfo0, swapped, r.state.get("vfo")), "wf_3d": (v, _wf3d(r))}
                    if _wf3d(r) != v:
                        raise Refused(f"{n}: after Reset to own A/B still switched the 3D waterfall: {out['reset']}")
                    s.confirm(str(out["reset"]))
            finally:
                _keys_back(o, n, r, k0)
                _wf3d_back(r, w0)
        return True, f"the top and side keys' actions and Reset to own on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            o.both({"vfo": 0, "freq": 14200000, "mode": 2})
        except CATCH:
            pass
        oa.home_both(o)


def t_keys_user(o):
    """Settings > Keys > USER PAGE on each radio: the USER page's F1 given WF 3D on/off (POST /api/keys user_f1, GET
    reads it); APP 4:6's User keys shows the page, F1 named after the action; F1 tapped switches wf_3d, again back.
    user_f1 and wf_3d put back, the page left by GEN"""
    import suite_cover_b as cb
    ws = _ws()
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            k0 = _keys(r)
            w0 = _wf3d(r)
            try:
                with o.step(f"{n}: user_f1 WF 3D on/off; APP 4:6's User keys; F1 switches wf_3d and back") as s:
                    _oc().classic(r)
                    wf = _action(k0, "WF 3D on/off")
                    _keys_set(r, "user_f1", wf)
                    if _keys(r)["user"][0] != wf:
                        raise Refused(f"{n}: user_f1 reads {_keys(r)['user'][0]} after asking {wf}")
                    with ws._no_icon_menus(r):
                        ws._group_page(r, "APP", "APP 4:6")
                        ws._press_key_of(r, r"^User\b")
                        time.sleep(0.8)
                        f1 = oa.flat(oa.fkeys(r)[0][0])
                        out["f1"] = f1
                        if f1 in ("", "-") or f1.startswith("("):
                            raise Refused(f"{n}: the USER page's F1 reads {f1!r} (named after its action wanted)")
                        flips = []
                        for _ in range(2):
                            v = _wf3d(r)
                            cb.ctap(r, "F1", gap=0.6)
                            now = _wait_wf3d(r, 1 - v)
                            flips.append(f"{v}->{now}")
                            if now != 1 - v:
                                raise Refused(f"{n}: the USER page's F1 ({f1!r}): wf_3d {v} -> {now}")
                        out["flips"] = flips
                        cb.ctap(r, "GEN", gap=0.6)
                    s.confirm(str(out))
            finally:
                _keys_back(o, n, r, k0)
                _wf3d_back(r, w0)
        return True, f"the USER page's F1 does its action on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


MIC_KEYS = [("mic_f1", "F1", False), ("mic_f1_long", "F1", True), ("mic_f2", "F2", False), ("mic_f2_long", "F2", True)]
MIC_KEYS_X6200 = [("mic_f3", "F3", False), ("mic_f3_long", "F3", True)]


def t_keys_mic(o):
    """Settings > Keys > HAND MIC KEYS on each radio (the owner's hands): F1, F2, F1 long and F2 long (the X6200's
    H-22 F3 and F3 long too) each given WF 3D on/off (POST /api/keys mic_*, GET reads it); the owner presses each as
    the banner says: wf_3d switches each time. Every key's action and wf_3d put back"""
    H.owner_gate("hands", "someone at each radio with its hand mic to press F1, F2 (the X6200's H-22: F3 too), short "
                          "and held, as the banners say")
    res = {}
    bi = _bi()
    try:
        for n, r in _both(o):
            out = res[n] = {}
            k0 = _keys(r)
            w0 = _wf3d(r)
            rows = {p["id"] for p in k0.get("mic", [])}
            plan = MIC_KEYS + ([x for x in MIC_KEYS_X6200 if x[0] in rows])
            try:
                with o.step(f"{n}: each hand mic key given WF 3D on/off, pressed by the owner: wf_3d switches") as s:
                    _oc().classic(r)
                    wf = _action(k0, "WF 3D on/off", mic=True)
                    for key, name, held in plan:
                        _keys_set(r, key, wf)
                        got = _key_val(r, "mic", key, wf)
                        if got != wf:
                            raise Refused(f"{n}: {key} reads {got} after asking {wf}")
                        v = _wf3d(r)
                        with bi._own(o):
                            secs = bi._ask(o, n, f"{'HOLD' if held else 'PRESS'} THE HAND MIC {name} ONCE",
                                           lambda v=v: _wf3d(r) == 1 - v, secs=180, every=0.5)
                        out[key] = f"wf_3d {v}->{1 - v} after {secs} s"
                        _wf3d_back(r, v)
                    s.confirm(str(out))
            finally:
                _keys_back(o, n, r, k0)
                _wf3d_back(r, w0)
        return True, f"the hand mic keys do their actions on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-mic-moni: MICROPHONE's input and gains, Moni level (settings-audio-microphone, settings-audio-moni-level)
# =====================================================================================================================

def _src_default(name):
    """A setting's default in the GUI's source (cfg/settings_manager.h: Parameter<...> p_X{"name", default, ...})"""
    try:
        text = open(os.path.join(TOP, "src", "cfg", "settings_manager.h")).read()
    except OSError:
        return None
    m = re.search(r'\{"%s",\s*([-\w.]+)\s*,' % re.escape(name), text)
    return m.group(1) if m else None


MIC_DEFAULTS = {"mic": "2", "hmic": "20", "imic": "30", "moni": "0"}  # settings_manager.h (radio_mic_auto is 2)


def _row_is(r, name, v):
    """params.db holds v for name once the GUI wrote it: its row, or no row when v is the default (a setting at its
    default may have none)"""
    row = _settled_param(r, name)
    return row, (str(row) == str(v)) or (row is None and str(v) == MIC_DEFAULTS.get(name))


def t_mic_moni(o):
    """On each radio: Settings > Audio > MICROPHONE's Input Built-in, Hand and Auto (cfg mic 0, 1, 2) each followed by
    the remote's state 'mic' and kept in params.db; Hand mic gain and Built-in gain set another value, read back and
    kept; Moni level 0 by default (the source's default and no other in params.default.db), set to 5 with the volume
    up: the state's 'moni' (what the base is sent) 5; the speaker off (Speaker always off): 0, on again 5; the volume
    0: 0. Everything put back as found"""
    res = {"default": {}}
    dflt = _src_default("moni")
    try:
        with o.step("Moni level's default: 0 in the source, no other in params.default.db on both") as s:
            for n, r in o.r.items():
                row = oa.ssh(r, "sqlite3 -readonly /usr/share/x6100/params.default.db \"select val from params where "
                                "name='moni'\" 2>/dev/null; true").strip()
                res["default"][n] = row or "(no row: the source's)"
                if row not in ("", "0"):
                    raise Refused(f"{n}: params.default.db's moni {row!r}")
            if dflt != "0":
                raise Refused(f"the source's moni default reads {dflt!r}")
            s.confirm(str(res["default"]))
        for n, r in _both(o):
            out = res[n] = {}
            keep = {k: str(oa.cfg(r, k)) for k in ("mic", "hmic", "imic", "moni")}
            try:
                with o.step(f"{n}: Input Built-in, Hand, Auto: state 'mic' follows, params.db keeps it") as s:
                    for v in (0, 1, 2):
                        bench.cfg_set(r, "mic", v)
                        r.wait(f"state mic {v}", lambda v=v: int(r.state.get("mic", -1)) == v, 5)
                        out[f"mic {v}"], ok = _row_is(r, "mic", v)
                        if not ok:
                            raise Refused(f"{n}: params.db's mic {out[f'mic {v}']!r} after Input {v}")
                    s.confirm(str(out))
                with o.step(f"{n}: Hand mic gain and Built-in gain set and kept") as s:
                    for k in ("hmic", "imic"):
                        v = 25 if keep[k] != "25" else 20
                        bench.cfg_set(r, k, v)
                        row, ok = _row_is(r, k, v)
                        out[k] = (str(oa.cfg(r, k)), row)
                        if out[k][0] != str(v) or not ok:
                            raise Refused(f"{n}: {k} reads {out[k]} after {v}")
                    s.confirm(str({k: out[k] for k in ("hmic", "imic")}))
            finally:
                for k, v in keep.items():
                    try:
                        bench.cfg_set(r, k, v)
                    except CATCH:
                        pass
        with o.step("Moni 5, the volume 10 on both: state moni 5; Speaker always off: 0; on: 5; volume 0: 0") as s:
            keep = {n: str(oa.cfg(r, "moni")) for n, r in o.r.items()}
            try:
                o.both({"vol": 10})
                seen = {}
                for n, r in o.r.items():
                    bench.cfg_set(r, "moni", 5)
                for n, r in o.r.items():
                    seq = seen[n] = []
                    r.wait("moni 5", lambda r=r: int(r.state.get("moni", -1)) == 5, 5)
                    seq.append(5)
                    with _disp_kept(r, {"speaker_off": 1}):
                        r.wait("moni 0 with the speaker off", lambda r=r: int(r.state.get("moni", -1)) == 0, 5)
                        seq.append(0)
                    r.wait("moni 5 with the speaker on", lambda r=r: int(r.state.get("moni", -1)) == 5, 5)
                    seq.append(5)
                    seq.append(_settled_param(r, "moni"))
                o.both({"vol": 0})
                for n, r in o.r.items():
                    r.wait("moni 0 at volume 0", lambda r=r: int(r.state.get("moni", -1)) == 0, 5)
                    seen[n].append(0)
                res["moni"] = seen
                if any(str(v[3]) != "5" for v in seen.values()):
                    raise Refused(f"params.db's moni not 5 while set: {seen}")
                s.confirm(str(seen))
            finally:
                for n, r in o.r.items():
                    try:
                        bench.cfg_set(r, "moni", keep[n])
                    except CATCH:
                        pass
                try:
                    o.both({"vol": 0})
                except CATCH:
                    pass
        return True, f"the microphone's input and gains, Moni level on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-walkie-mic: the walkie's own microphone while its screen is up (settings-walkie-microphone)
# =====================================================================================================================

def t_walkie_mic(o):
    """On both: Settings > Walkie's Microphone set to another input than Audio's (cfg walkie_mic, Hand or Built-in);
    the walkie screen up: the state's 'mic' is the walkie's, Audio's input (cfg mic) unchanged; walkie mode left: the
    state's 'mic' Audio's again. walkie_mic put back"""
    res = {}
    keep = {n: (str(oa.cfg(r, "mic")), str(oa.cfg(r, "walkie_mic"))) for n, r in o.r.items()}
    try:
        want = {}
        with o.step("walkie_mic on both another input than Audio's") as s:
            for n, r in o.r.items():
                mic = int(keep[n][0])
                want[n] = 1 if mic != 1 else 0
                bench.cfg_set(r, "walkie_mic", want[n])
                if str(oa.cfg(r, "walkie_mic")) != str(want[n]):
                    raise Refused(f"{n}: walkie_mic reads {oa.cfg(r, 'walkie_mic')} after {want[n]}")
            s.confirm(f"Audio's {({n: v[0] for n, v in keep.items()})}, walkie's {want}")
        with o.step("walkie mode on both: state mic the walkie's, Audio's input unchanged") as s:
            with oa.walkie_both(o):
                for n, r in o.r.items():
                    r.wait(f"state mic {want[n]}", lambda r=r, n=n: int(r.state.get("mic", -1)) == want[n], 6)
                    res[n] = {"in_walkie": r.state.get("mic"), "audio_input": str(oa.cfg(r, "mic"))}
                    if res[n]["audio_input"] != keep[n][0]:
                        raise Refused(f"{n}: Audio's input {keep[n][0]} -> {res[n]['audio_input']} in walkie mode")
            s.confirm(str(res))
        with o.step("walkie mode left: state mic Audio's again on both") as s:
            for n, r in o.r.items():
                r.wait(f"state mic {keep[n][0]}", lambda r=r, n=n: str(r.state.get("mic")) == keep[n][0], 8)
                res[n]["after"] = r.state.get("mic")
            s.confirm(str({n: v["after"] for n, v in res.items()}))
        return True, f"the walkie's microphone while its screen is up, Audio's after, on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                bench.cfg_set(r, "walkie_mic", keep[n][1])
            except CATCH:
                pass
        oa.home_both(o)


# =====================================================================================================================
# plook-power-display: MAIN SCREEN's Power display in its four forms (settings-display-power-display)
# =====================================================================================================================

def _power_read(o, r, label):
    p = oa.shot(o, r, label)
    t = " ".join(oa.ocr(p, box=POWER_BOX, psm=6, scale=3).split())    # one line: 12-04 "8.3v 14.5v", "99% 47C"
    pct = bool(re.search(r"\d\s*%", t))
    volts = len(re.findall(r"\d[.,]\d\s*[vV]\b", t))
    return {"pct": pct, "volts": volts, "text": t[:60]}


def t_power_display(o):
    """On each radio's classic screen, Power display (POST /api/display power_display, GET reads it): % + time shows
    the battery's % (no volts); Volts shows volts, no %; Alternate shows one then the other (pictures every 2.5 s,
    15 s at most); % + V shows the % (and on a supply the supply's volts). Put back as found"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            _oc().classic(r)
            with _disp_kept(r, {"power_display": 0}) as found:
                out["found"] = found.get("power_display")
                for v in (0, 1, 2, 3):
                    with o.step(f"{n}: power_display {v}: the top right reads its form") as s:
                        _disp_set(r, "power_display", v)
                        time.sleep(1.5)
                        if _disp(r).get("power_display") != v:
                            raise Refused(f"{n}: power_display not read back as {v}")
                        a = _power_read(o, r, f"power {v}")
                        out[v] = [a]
                        if v == 0 and (not a["pct"] or a["volts"]):
                            raise Refused(f"{n}: % + time reads {a}")
                        if v == 1 and (a["pct"] or not a["volts"]):
                            raise Refused(f"{n}: Volts reads {a}")
                        if v == 2:
                            # each form 5 s by the clock (clock.c: now / POWER_TURN_S % 2): a second picture 5.5 s
                            # after the first, 7 s with its OCR, fell in the same half (12:09:38 and :45, 12-04): read
                            # every 2.5 s till both have shown, 15 s at most
                            forms = {(a["pct"], bool(a["volts"]))}
                            end = time.time() + 15
                            while not ((True, False) in forms and (False, True) in forms) and time.time() < end:
                                time.sleep(2.5)
                                b = _power_read(o, r, f"power 2 later {len(out[v])}")
                                out[v].append(b)
                                forms.add((b["pct"], bool(b["volts"])))
                            if not ((True, False) in forms and (False, True) in forms):
                                raise Refused(f"{n}: Alternate reads {out[v]} in 15 s (% then volts, or volts then %)")
                        if v == 3 and not a["pct"]:
                            raise Refused(f"{n}: % + V reads {a}")
                        s.confirm(str(out[v]))
        return True, f"Power display's four forms on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-smeter-type: S-meter Needle or Bars; VISION always bars (settings-display-smeter-type)
# =====================================================================================================================

VISION_METER_BOX = (0, 118, 610, 172)   # VISION's S-meter row under the dial (orch_cov_more THEME_MARKS)


def _box_change(o, r, name, a, b, box, settle=1.5):
    """smeter_needle a then b (web Display page): how much box changes, against how much it moves by itself"""
    _disp_set(r, name, a)
    time.sleep(settle)
    p1 = oa.shot(o, r, f"{name} {a} 1")
    time.sleep(0.6)
    p2 = oa.shot(o, r, f"{name} {a} 2")
    _disp_set(r, name, b)
    time.sleep(settle)
    p3 = oa.shot(o, r, f"{name} {b}")
    return round(_rgb_diff(p1, p2, box), 3), round(_rgb_diff(p2, p3, box), 3)


def t_smeter_type(o):
    """On each radio's classic screen: S-meter type Needle and Bars (POST /api/display smeter_needle 1/0, GET reads
    it): the meter's picture changes between them far more than it moves by itself; under VISION the meter row stays
    bars: switching the type changes it no more than it moves by itself. The type and the theme put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            theme0 = _theme_now(r)
            _oc().classic(r)
            try:
                with _disp_kept(r, {"smeter_needle": 1}):
                    with o.step(f"{n}: Needle -> Bars: the meter changes") as s:
                        alone, moved = _box_change(o, r, "smeter_needle", 1, 0, METER_BOX)
                        out["sentry"] = {"alone": alone, "needle_to_bars": moved, "read": _disp(r).get("smeter_needle")}
                        if moved < max(0.05, 3 * alone) or out["sentry"]["read"] != 0:
                            raise Refused(f"{n}: Needle -> Bars: {out['sentry']}")
                        s.confirm(str(out["sentry"]))
                    with o.step(f"{n}: VISION: the meter row bars whatever the type") as s:
                        _theme_set(r, "VISION")
                        alone, moved = _box_change(o, r, "smeter_needle", 1, 0, VISION_METER_BOX)
                        out["vision"] = {"alone": alone, "needle_to_bars": moved}
                        if moved > max(0.03, 3 * alone + 0.02):
                            raise Refused(f"{n}: under VISION Needle -> Bars changed the meter row {moved:.1%} "
                                          f"(by itself {alone:.1%})")
                        s.confirm(str(out["vision"]))
            finally:
                _theme_back(o, n, r, theme0)
        return True, f"the S-meter's Needle and Bars on both, VISION always bars: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-theme-switch: every theme applied at once, no restart; RS and Legacy not offered
# (settings-display-theme, theme-rs-legacy-not-offered)
# =====================================================================================================================

def t_theme_switch(o):
    """On each radio's classic screen: GET /api/display's themes hold neither Legacy nor RS (unless /mnt/themes/RS is
    there); every theme offered set (cfg theme_name, else the Display page): read back at once, the screen's top
    changes from the one before, the GUI's pid the same (no restart), params.db's theme_name the theme. The theme
    as found put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            _oc().classic(r)
            d = _disp(r)
            theme0, themes = d.get("theme"), d.get("themes") or []
            rs_dir = oa.ssh(r, "[ -e /mnt/themes/RS ] && echo yes || echo no").strip() == "yes"
            with o.step(f"{n}: the themes offered: no Legacy, no RS (unless /mnt/themes/RS)") as s:
                out["themes"] = themes
                if "Legacy" in themes or ("RS" in themes and not rs_dir):
                    raise Refused(f"{n}: offered {themes} (/mnt/themes/RS {'there' if rs_dir else 'not there'})")
                s.confirm(f"{len(themes)} themes; /mnt/themes/RS {'there' if rs_dir else 'not there'}")
            pid0 = _gui_pid(r)
            try:
                p0 = oa.shot(o, r, f"theme {theme0}")
                for th in [t for t in themes if t != theme0] + [theme0]:
                    back = th == theme0
                    with o.step(f"{n}: theme {th}{' again' if back else ''}: read back, the screen "
                                f"{'as first' if back else 'changed'}, the same GUI, params.db") as s:
                        _theme_set(r, th, settle=2.5)
                        p = oa.shot(o, r, f"theme {th}")
                        changed = _rgb_diff(p0, p, TOP_BOX)       # against the theme as found
                        pid = _gui_pid(r)
                        row = _settled_param(r, "theme_name")
                        out[th] = {"changed": round(changed, 2), "pid_same": pid == pid0, "params": row}
                        if pid != pid0:
                            raise Refused(f"{n}: theme {th}: the GUI's pid {pid0} -> {pid} (restarted)")
                        if row != th:
                            raise Refused(f"{n}: theme {th}: params.db's theme_name {row!r}")
                        if not back and changed < 0.05:
                            raise Refused(f"{n}: theme {th}: the screen's top changed {changed:.0%} from {theme0}'s")
                        if back and changed > 0.05:
                            raise Refused(f"{n}: back on {theme0}: the screen's top {changed:.0%} off its first "
                                          f"picture")
                        s.confirm(str(out[th]))
            finally:
                _theme_back(o, n, r, theme0)
        return True, f"every theme applied live on both, no restart, kept: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-theme-buttons: each theme writes the bottom buttons in one size (theme-button-text)
# =====================================================================================================================

def _word_boxes(path, box):
    """tesseract's words in box: [(text, height px, line key)] (the picture inverted and scaled 3x)"""
    if not path or not os.path.exists(oa.TESSERACT):
        return []
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L").crop(box)
    big = ImageOps.invert(im.resize((im.width * 3, im.height * 3), Image.LANCZOS))
    tmp = f"{path}.words.png"
    big.save(tmp)
    try:
        out = subprocess.run([oa.TESSERACT, tmp, "-", "--psm", "11", "tsv"], capture_output=True, text=True,
                             timeout=60).stdout
    finally:
        _drop(tmp)
    words = []
    for ln in out.splitlines()[1:]:
        p = ln.split("\t")
        if len(p) >= 12 and len(re.sub(r"[^A-Za-z0-9]", "", p[11])) >= 2 and p[9].isdigit():
            words.append((p[11], int(p[9]) / 3.0, (p[2], p[3], p[4])))
    return words


# a word measured for the text size: a capital or a digit in it (the cap height) and no letter that hangs below the
# line (the descender made 'Squelch' 20 px beside 'Volume' 16 in one size: RF.Guru's buttons, 12-04); the brackets
# and commas hang too
_NO_DESCENDER = re.compile(r"^(?=.*[A-Z0-9])[^gjpqyQ,;()\[\]{}|]+$")


BTN_TEXT = (421, 478)                  # the buttons' inside, top to bottom (BTN_BOX's 428 cut a two-line label's top)


def _ink_lines(path, box):
    """The text lines in box by their rows of ink (pixels 60 off the box's median grey): [(y0, y1)]"""
    from PIL import Image
    im = Image.open(path).convert("L").crop(box)
    w, h = im.size
    px = im.load()
    vals = sorted(im.getdata())
    med = vals[len(vals) // 2]
    ink = [sum(1 for x in range(w) if abs(px[x, y] - med) > 60) > 1 for y in range(h)]
    runs, start = [], None
    for y, v in enumerate(ink + [False]):
        if v and start is None:
            start = y
        elif not v and start is not None:
            if y - start >= 6:
                runs.append((box[1] + start, box[1] + y))
            start = None
    return runs


def _button_heights(path):
    """Each of the five buttons' text height (px), None where no line could be measured: each line of ink on the
    button, read by itself, measured by its rows of ink where every word read in it has a capital or a digit and
    nothing hanging below the line (tesseract's own word boxes were off: Outdoor's two-line 'SWR / Scan' read as one
    41 px 'Scan', RF.Guru's 'HF' 24 px beside its 16 px letters, 12-04)"""
    out = []
    y0, y1 = BTN_TEXT
    for i in range(5):
        x0 = i * 160
        best = None
        for a, b in _ink_lines(path, (x0 + 12, y0, x0 + 148, y1)):
            words = [w[0] for w in _word_boxes(path, (x0 + 2, max(a - 4, y0 - 3), x0 + 158, min(b + 4, 480)))]
            if words and all(_NO_DESCENDER.match(w) for w in words):
                best = max(best or 0, b - a)
        out.append(best)
    return out


AMBER_BTN_TOP = 440     # Amber Trey's buttons have no top border and its status row sits right above, at 421-433


def _button_lines(path, top=AMBER_BTN_TOP):
    """How many text lines each button carries, by its rows of ink from top down (12-04: tesseract made 'MFK 2:4' and
    'VOX Off' two lines, and BTN_TEXT's 421 took Amber Trey's status row for a first line)"""
    return [len(_ink_lines(path, (i * 160 + 8, top, i * 160 + 152, BTN_TEXT[1]))) for i in range(5)]


def t_theme_buttons(o):
    """On each radio's classic screen, every built-in theme: three of the button pages (F1 steps them) photographed,
    each button's tallest word measured: one text size across the buttons and pages (within 3 px; VISION fits each
    button its own and is only bigger than the Sentry's); Amber Trey's buttons each one line. The theme put back"""
    import suite_cover_b as cb
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            _oc().classic(r)
            d = _disp(r)
            theme0 = d.get("theme")
            builtin = [t for t in (d.get("themes") or []) if t in ("Sentry", "RF.Guru", "Outdoor", "Classic",
                                                                     "Outdoor-Negative", "VISION", "Black Metal",
                                                                     "Total Black", "1bit", "Amber Trey")]
            try:
                for th in builtin:
                    with o.step(f"{n}: {th}: three button pages, one text size") as s:
                        _theme_set(r, th, settle=2.5)
                        _oc().classic(r)
                        hs, lines = [], []
                        for k in range(3):
                            p = oa.shot(o, r, f"{th} buttons {k}")
                            hs.append(_button_heights(p))
                            if th == "Amber Trey":
                                lines.append(_button_lines(p))
                            cb.ctap(r, "F1", gap=0.8)
                        flat = [h for row in hs for h in row if h]
                        out[th] = {"heights": hs, "lines": lines}
                        if len(flat) < 6:
                            raise Refused(f"{n}: {th}: the buttons' words read on {len(flat)} of 15 ({hs})")
                        if th != "VISION" and max(flat) - min(flat) > 3.0:
                            raise Refused(f"{n}: {th}: the buttons' text {min(flat)}-{max(flat)} px tall ({hs})")
                        if th == "Amber Trey" and any(x > 1 for row in lines for x in row):
                            raise Refused(f"{n}: Amber Trey: lines per button {lines} (one wanted)")
                        s.confirm(f"{min(flat)}-{max(flat)} px")
                sentry = out.get("Sentry", {}).get("heights")
                vision = out.get("VISION", {}).get("heights")
                if sentry and vision:
                    sv = sorted(h for row in sentry for h in row if h)
                    vv = sorted(h for row in vision for h in row if h)
                    if sv and vv and vv[len(vv) // 2] <= sv[len(sv) // 2]:
                        raise Refused(f"{n}: VISION's buttons {vv} not bigger than the Sentry's {sv}")
            finally:
                _theme_back(o, n, r, theme0)
        return True, f"each theme's buttons in one text size on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-theme-layouts: Black Metal and Total Black, VISION, Amber Trey
# (theme-black-metal-layout, theme-vision-layout, theme-amber-trey)
# =====================================================================================================================

# the other VFO's letter and frequency at the top right: A when the radio is on B (the X6100 was, 12-04: 'B' wanted
# there failed on a right screen)
BLACK_MARKS = [((0, 0, 800, 55), r"STEP"), ((0, 60, 330, 155), r"SWR.*ALC|ALC"), ((640, 55, 800, 90), r"\b[AB]\b")]
AMBER_STRIP = (10, 294, 790, 404)       # lcd_panel.h LCD_PLUS_STRIP_Y 294, LCD_PLUS_STRIP_H 112
AMBER_TIME_BOX = (0, 404, 800, 446)     # the bottom line under the strip: power, IF, the time, the voltage
COLOURS_3D = ("Strength", "Waterfall", "Blue")          # 3D colours' choices (settings_window.cpp make_wf_3d)
GLIDES_3D = ("Off", "30/s", "20/s", "15/s")              # 3D glide's


def _caps_share(text):
    letters = [c for c in text if c.isalpha()]
    return sum(1 for c in letters if c.isupper()) / float(max(len(letters), 1)), len(letters)


FIELD_FRAME_Y = 340      # a row through Field Ops' tiles under their text, over the scroll bar (landscape px)


def _field_tiles(o, r, label):
    """Field Ops' tile row: (the tiles across the screen, by their frames' pitch, to a tenth; the tile names read).
    By the frames: OCR missed WWBOTA in the Sentry's font and VISION's half tile (12-04: 5 names read under each,
    6.6 and 5.6 tiles drawn)"""
    from PIL import Image
    p = oa.shot(o, r, label)
    t = oa.squash(oa.ocr(p, box=(0, 118, 800, 300), psm=11, scale=2))
    names = [w for w in oa.TILES if oa.squash(w) in t]
    across = None
    if p and os.path.exists(p):
        im = Image.open(p).convert("L")
        row = [im.getpixel((x, FIELD_FRAME_Y)) for x in range(im.width)]
        groups = []
        for x in range(1, im.width - 1):      # a frame's pixels: lit, with the dark of a tile or the ground beside
            if row[x] >= 70 and (row[x - 1] < 45 or row[x + 1] < 45):
                if groups and x - groups[-1] <= 3:
                    groups[-1] = x
                    continue
                groups.append(x)
        pitches = sorted(groups[i + 2] - groups[i] for i in range(len(groups) - 2))
        if pitches:
            across = round(im.width / pitches[len(pitches) // 2], 1)
    return across, names


def _three_d_rows(o, r):
    """Settings > Display walked by focus?: the 3D rows seen, as their pair of dropdowns: 3D colours (Strength,
    Waterfall, Blue) and 4-9 focus steps on (its four sliders and the peaks between) 3D glide (Off, 30/s, 20/s, 15/s);
    [(colours, glide)] and the steps walked"""
    _settings_open(r, "Display")
    try:
        seen, _ = _page_walk(o, r, steps=110)
    finally:
        _settings_close(r)
    rows = []
    for i, (k, t) in enumerate(seen):
        if k == "dropdown" and t.strip() in COLOURS_3D:
            for j in range(i + 4, min(i + 10, len(seen))):
                if seen[j][0] == "dropdown" and seen[j][1].strip() in GLIDES_3D:
                    rows.append((t.strip(), seen[j][1].strip()))
                    break
    return rows, len(seen)


def t_theme_layouts(o):
    """On each radio's classic screen. Black Metal and Total Black: the two state rows (STEP...), the S/SWR/ALC scales,
    the other VFO's B, the buttons written in capitals with their values ('VOLUME 0'); Total Black on pure black (more
    of it than Black Metal) with lines on the buttons. VISION: the S-meter on its own row as bars with the Needle
    type, its type bigger than the Sentry's on the buttons, Field Ops' tile row five and a half tiles (fewer than the
    Sentry's). Amber Trey with Spectrum off: the strip in its display still drawn and moving, the time at its bottom
    the UTC time (not local), the buttons one line, and Settings > Display without the 3D rows its other themes show
    with 3D on. Everything put back as found"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d0 = _disp(r)
            theme0 = d0.get("theme")
            _oc().classic(r)
            try:
                with o.step(f"{n}: Black Metal and Total Black: state rows, scales, B, capitals; Total Black pure "
                            f"black") as s:
                    black = {}
                    for th in ("Black Metal", "Total Black"):
                        _theme_set(r, th)
                        _oc().classic(r)
                        p = oa.shot(o, r, th)
                        marks = {pat: bool(re.search(pat, " ".join(oa.ocr(p, box=box, psm=6, scale=2).upper().split())))
                                 for box, pat in BLACK_MARKS}
                        btn = " ".join(oa.ocr(p, box=BTN_BOX, psm=11, scale=2).split())
                        caps, nl = _caps_share(btn)
                        value = bool(re.search(r"\b[A-Z]{2,}\s*[+-]?\d", btn))
                        pure = _share(p, (0, 0, 800, 428), lambda a, b, c: a + b + c <= 6)
                        # the buttons' top line at 427 (one row: 0.99 lit on both, 12-04), their inside below it:
                        # Black Metal's filled grey, Total Black's dark. On the MFK page the line is the chosen
                        # buttons' 4 px bars, 427-430, and the first's 1 px at 427 alone (0.79 on any one row): the
                        # share of columns lit in any of its rows
                        line = _cols_lit(p, (0, 422, 800, 434))
                        fill = sorted(_share(p, (0, y, 800, y + 1), lambda a, b, c: max(a, b, c) > 60)
                                      for y in range(429, 439))[5]
                        black[th] = {"marks": marks, "caps": round(caps, 2), "letters": nl, "value": value,
                                     "pure_black": round(pure, 2), "button_line": round(line, 2),
                                     "button_fill": round(fill, 2)}
                        if not all(marks.values()) or caps < 0.9 or nl < 6 or not value:
                            raise Refused(f"{n}: {th}: {black[th]} (btn text {btn[:50]!r})")
                    out["black"] = black
                    if black["Total Black"]["pure_black"] <= black["Black Metal"]["pure_black"] or \
                            black["Total Black"]["button_line"] < 0.9 or black["Total Black"]["button_fill"] > 0.3:
                        raise Refused(f"{n}: Total Black against Black Metal: {black}")
                    s.confirm(str(black))
                with o.step(f"{n}: VISION: the meter row bars with Needle, its type bigger than the Sentry's") as s:
                    with _disp_kept(r, {"smeter_needle": 1}):
                        _theme_set(r, "Sentry" if "Sentry" in (d0.get("themes") or []) else theme0)
                        _oc().classic(r)
                        ps = oa.shot(o, r, "sentry buttons")
                        _theme_set(r, "VISION")
                        _oc().classic(r)
                        pv = oa.shot(o, r, "vision")
                        row = " ".join(oa.ocr(pv, box=VISION_METER_BOX, psm=6, scale=2).upper().split())
                        hs, hv = [h for h in _button_heights(ps) if h], [h for h in _button_heights(pv) if h]
                        out["vision"] = {"meter_row": row[:40], "sentry_h": hs, "vision_h": hv}
                        if not re.search(r"\b9\s*\+\s*[24]", row) or not hs or not hv or max(hv) <= max(hs):
                            raise Refused(f"{n}: VISION: {out['vision']}")
                    s.confirm(str(out["vision"]))
                with o.step(f"{n}: Amber Trey, Spectrum off: the strip drawn and moving, the UTC time, one-line "
                            f"buttons") as s:
                    with _disp_kept(r, {"spectrum_show": 0}):
                        _theme_set(r, "Amber Trey")
                        _oc().classic(r)
                        # the radio's clock read on each side of the pictures: the minute can turn between them
                        # (12-04: 20:11 drawn, 20:12 read after the OCR)
                        before = oa.ssh(r, "date -u +%H:%M; date +%H:%M").split()
                        a = oa.shot(o, r, "amber a")
                        time.sleep(1.0)
                        b = oa.shot(o, r, "amber b")
                        after = oa.ssh(r, "date -u +%H:%M; date +%H:%M").split()
                        moving = _rgb_diff(a, b, AMBER_STRIP, thr=20)
                        # psm 11 split the hour once ('1 9:212', 12-04), psm 6 the minutes: both read
                        t = " | ".join(" ".join(oa.ocr(b, box=AMBER_TIME_BOX, psm=m, scale=3).split()) for m in (11, 6))
                        utc = {c[0] for c in (before, after) if c}
                        local = {c[1] for c in (before, after) if len(c) > 1} - utc
                        lines = _button_lines(b)
                        out["amber"] = {"strip_moving": round(moving, 3), "read": t[:90],
                                        "utc": sorted(utc), "local": sorted(local), "lines": lines}
                        # spaces inside a time read as they come: '17:1 3Z', '1 9:21Z' (12-04)
                        hhmm = re.findall(r"(\d\s?\d|\d)\s*[:.]\s*(\d)\s?(\d)", t)
                        read = {f"{int(h.replace(' ', '')):02d}:{m1}{m2}" for h, m1, m2 in hhmm}
                        if moving < 0.002:
                            raise Refused(f"{n}: Amber Trey with Spectrum off: the strip {out['amber']}")
                        if not read & utc:
                            raise Refused(f"{n}: Amber Trey's time {read} (UTC {sorted(utc)} wanted, local "
                                          f"{sorted(local)})")
                        if any(x > 1 for x in lines):
                            raise Refused(f"{n}: Amber Trey's buttons on {lines} lines (one wanted)")
                    s.confirm(str(out["amber"]))
                with o.step(f"{n}: Settings > Display: the 3D rows with 3D on (Sentry), none under Amber Trey") as s:
                    with _disp_kept(r, {"wf_3d": 1}):
                        _theme_set(r, "Sentry" if "Sentry" in (d0.get("themes") or []) else theme0)
                        rows_s, n_s = _three_d_rows(o, r)
                        _theme_set(r, "Amber Trey")
                        rows_a, n_a = _three_d_rows(o, r)
                    out["3d"] = {"other": rows_s, "amber": rows_a, "walked": (n_s, n_a),
                                 "wf_3d_stored": _disp(r).get("wf_3d")}
                    if not rows_s or rows_a:
                        raise Refused(f"{n}: the 3D rows in Settings > Display: {out['3d']} (under the Sentry, none "
                                      f"under Amber Trey wanted)")
                    s.confirm(str(out["3d"]))
            finally:
                _settings_close(r)
                _theme_back(o, n, r, theme0)
                try:
                    _oc().classic(r)
                except CATCH:
                    pass
        with o.step("VISION on both: Field Ops' tile row about five and a half tiles, fewer than the Sentry's") as s:
            theme0 = {n: _theme_now(r) for n, r in o.r.items()}
            tiles = {}
            try:
                with oa.field_kept(o):
                    for th in ("Sentry", "VISION"):
                        for n, r in o.r.items():
                            _theme_set(r, th)
                        oa.open_both(o, FIELD_ACTION, "Field Ops")
                        for n, r in o.r.items():
                            for _ in range(3):
                                if oa._fstate(r).get("screen") == "0":
                                    break
                                k = oa.fkey_of(r, r"^Back$")
                                if not k:
                                    break
                                oa.press(r, k, oa.FIELD_NAMES, rest=1.0)
                            tiles.setdefault(n, {})[th] = _field_tiles(o, r, f"field {th}")
                        oa.close_both(o)
            finally:
                for n, r in o.r.items():
                    _theme_back(o, n, r, theme0[n])
            res["field_tiles"] = tiles
            bad = {n: v for n, v in tiles.items()
                   if not (v.get("VISION", (None,))[0] and v.get("Sentry", (None,))[0] and
                           5 <= v["VISION"][0] <= 6 and v["VISION"][0] < v["Sentry"][0])}
            if bad:
                raise Refused(f"Field Ops' tiles read under VISION and the Sentry: {bad}")
            s.confirm(str({n: {k: len(x) for k, x in v.items()} for n, v in tiles.items()}))
        return True, f"Black Metal, Total Black, VISION and Amber Trey's layouts on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# =====================================================================================================================
# plook-theme-files: own themes from /mnt/themes, a file and a folder (theme-user-files)
# =====================================================================================================================

def t_theme_files(o):
    """On each radio: /mnt/themes/QBenchTheme.json (base Sentry, the background magenta) copied there: offered in the
    Theme list (GET /api/display), chosen: the screen magenta where the Sentry is black; the repository's
    themes/Codec folder copied to /mnt/themes/Codec (when not there already): offered, chosen: it renders (green
    phosphor on the screen, the GUI the same pid). Both removed after (only what the test put there), the theme as
    found, the list without them"""
    res = {}
    src = os.path.join(TOP, "themes", "Codec")
    try:
        for n, r in _both(o):
            out = res[n] = {}
            theme0 = _theme_now(r)
            had_dir = oa.ssh(r, "[ -d /mnt/themes ] && echo yes || echo no").strip() == "yes"
            had_codec = oa.ssh(r, "[ -e /mnt/themes/Codec ] && echo yes || echo no").strip() == "yes"
            had_test = oa.ssh(r, f"[ -e /mnt/themes/{TEST_THEME}.json ] && echo yes || echo no").strip() == "yes"
            if had_test:
                raise Refused(f"{n}: /mnt/themes/{TEST_THEME}.json is there already: left alone")
            pid0 = _gui_pid(r)
            try:
                with o.step(f"{n}: {TEST_THEME}.json (Sentry, bg magenta): offered, chosen: magenta") as s:
                    bench.ssh(r.host, f"mkdir -p /mnt/themes; cat > /mnt/themes/{TEST_THEME}.json",
                              input=json.dumps({"base": "Sentry", "colors": {"bg": "#ff00ff"}}, indent=1) + "\n")
                    _oc().classic(r)
                    if TEST_THEME not in (_disp(r).get("themes") or []):
                        raise Refused(f"{n}: {TEST_THEME} not in the Theme list {_disp(r).get('themes')}")
                    p0 = oa.shot(o, r, "theme as found")
                    _theme_set(r, TEST_THEME)
                    p1 = oa.shot(o, r, TEST_THEME)
                    def mag(a, b, c):
                        return a > 180 and c > 180 and b < 90
                    # "bg" is the screen's own background: the frequency scale's strip and the gaps between the
                    # boxes (the boxes and the waterfall keep their colours): 9 % of the screen, the strip nearly all
                    # (12-04: the whole screen's 15 % wanted failed a right theme)
                    out["magenta"] = (round(_share(p0, (0, 0, 800, 428), mag), 3),
                                      round(_share(p1, (0, 0, 800, 428), mag), 3))
                    out["strip"] = (round(_share(p0, SCALE_STRIP, mag), 3), round(_share(p1, SCALE_STRIP, mag), 3))
                    if out["strip"][1] < 0.6 or out["strip"][0] > 0.05 or out["magenta"][1] < out["magenta"][0] + 0.05:
                        raise Refused(f"{n}: {TEST_THEME}: magenta share {out['magenta']}, in the scale's strip "
                                      f"{out['strip']}")
                    s.confirm(f"magenta {out['magenta']}")
                with o.step(f"{n}: themes/Codec copied: offered, chosen, renders") as s:
                    if not had_codec:
                        subprocess.run(["scp", "-4", "-q", "-r", "-o", "BatchMode=yes", src,
                                        f"root@{r.host}:/mnt/themes/Codec"], check=True, timeout=120)
                    if "Codec" not in (_disp(r).get("themes") or []):
                        raise Refused(f"{n}: Codec not in the Theme list")
                    _theme_set(r, "Codec")
                    p2 = oa.shot(o, r, "Codec")
                    def green(a, b, c):
                        return b > 90 and b > a + 30 and b > c + 30
                    out["codec_green"] = round(_share(p2, (0, 0, 800, 428), green), 3)
                    out["pid_same"] = _gui_pid(r) == pid0
                    if out["codec_green"] < 0.02 or not out["pid_same"]:
                        raise Refused(f"{n}: Codec: {out}")
                    s.confirm(str(out))
            finally:
                _theme_back(o, n, r, theme0)
                try:
                    oa.ssh(r, f"rm -f /mnt/themes/{TEST_THEME}.json" +
                           ("" if had_codec else "; rm -rf /mnt/themes/Codec") +
                           ("" if had_dir else "; rmdir /mnt/themes 2>/dev/null; true"))
                except CATCH as e:
                    o.st.ev(f"{n}: the test's themes not removed: {e}", "bad")
            left = [t for t in (_disp(r).get("themes") or []) if t == TEST_THEME or (t == "Codec" and not had_codec)]
            if left:
                raise Refused(f"{n}: still offered after their removal: {left}")
        return True, f"own themes from /mnt/themes chosen and removed on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-wf-3d: the 3D waterfall's colours, depth, tilt, floor, range, peaks and glide
# (settings-display-waterfall-3d-params)
# =====================================================================================================================


def _cols_lit(path, box, lit=60):
    """The share of box's columns with a pixel lit (a channel over lit) in any of its rows"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    w, h = im.size
    px = im.load()
    return sum(any(max(px[x, y]) > lit for y in range(h)) for x in range(w)) / float(w)


FRONT_BOX = (160, 360, 800, 398)    # the 3D view's newest trace at its foot, right of the Volume/Zoom words


def _front_trace(path, box=FRONT_BOX):
    """The newest 3D trace's bright pixels (one channel over 190) in a picture: how many, the share red (red over 190,
    green under 120), the share near white (every channel over 150) and those's mean blue over red"""
    from PIL import Image
    px = [p for p in Image.open(path).convert("RGB").crop(box).getdata() if max(p) > 190]
    red = [p for p in px if p[0] > 190 and p[1] < 120]
    white = [p for p in px if min(p) > 150]
    return {"bright": len(px), "red": round(len(red) / max(1, len(px)), 2),
            "white": round(len(white) / max(1, len(px)), 2),
            "b_r": round(sum(p[2] - p[0] for p in white) / max(1, len(white)), 1)}


def t_wf_3d(o):
    """On each radio's classic screen with the 3D waterfall: depth, tilt, floor and range each change its picture and
    come back (orch_cov_look's judges); under RF.Guru (the Sentry keeps its amber) the three 3D colours each draw the
    newest trace their own colour (Strength red, Waterfall white, Blue pale blue) and back; 3D peaks on draw a held
    peak line (the GUI's count of its columns), off none; 3D glide Off takes less of the GUI's CPU than 30/s.
    Every setting and the theme put back"""
    import orch_cov_look as ol
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            theme0 = _theme_now(r)
            _oc().classic(r)
            try:
                with oa.cfg_kept(r, {"wf_3d": 1}):
                    time.sleep(1.5)
                    for name, other, kind in ol.WF3D:
                        with o.step(f"{n}: {name} the other way: the 3D picture changes, and back") as s:
                            out[name] = ol._changes_3d(o, n, r, name, other, kind)
                            s.confirm(str(out[name]))
                    with o.step(f"{n}: 3D peaks the other way (the floor cut 0): the traces change, and back") as s:
                        # the peaks' line is drawn only where the front trace rises over the floor (waterfall_view.c
                        # d3_peak): on the cabled bench's quiet band the floor cut hides all of it (12-04: 1.8 %
                        # changed, 2.0 % by itself), so the noise is let over the floor for this step
                        # The line is drawn over the newest trace alone and its pixels drown in the band's own
                        # motion (12-04: the whole picture 8.4 % changed, 7.9 % by itself; the front rows' light
                        # pixels 20 % apart by themselves): judged by the GUI's own count of the columns it drew a
                        # held peak on (cfg? wf_3d_peaks), two reads each way, the pictures kept for the eye
                        with oa.cfg_kept(r, {"wf_3d_floor": 0}):
                            time.sleep(1.5)
                            v0 = str(oa.cfg(r, "wf_3d_peak"))
                            v1 = "0" if v0 == "1" else "1"

                            def two(v):
                                """the remote's count of held peak columns (cfg? wf_3d_peaks, from 12-04: the line's
                                own pixels drown in the band's noise, 20 % by themselves), twice, and a picture"""
                                got = []
                                for k in range(2):
                                    got.append(int(oa.cfg(r, "wf_3d_peaks") or 0))
                                    oa.shot(o, r, f"wf_3d_peak {v} {k}")
                                    time.sleep(0.6)
                                return got
                            a = two(v0)
                            with oa.cfg_kept(r, {"wf_3d_peak": int(v1)}):
                                time.sleep(1.5)
                                b = two(v1)
                            time.sleep(1.5)
                            c = int(oa.cfg(r, "wf_3d_peaks") or 0)
                            oa.shot(o, r, "wf_3d_peak back")
                        on, off = (a, b) if v0 == "1" else (b, a)
                        out["wf_3d_peak"] = {"on": on, "off": off, "back": c}
                        if min(on) < 5 or any(off):
                            raise Refused(f"{n}: 3D peaks: held peak columns {on} with them on, {off} off")
                        if (c > 0) != (v0 == "1"):
                            raise Refused(f"{n}: 3D peaks back to {v0}: {c} held peak columns")
                        s.confirm(str(out["wf_3d_peak"]))
                    with o.step(f"{n}: 3D glide 30/s against Off (the waterfall at speed 1, under 10 rows a "
                                f"second): the GUI's CPU lower with Off") as s:
                        # the glide draws only between rows slower than 10 a second (waterfall_view.c d3_rows_fast):
                        # at the default speed's 15 it draws nothing and both read the same (12-04: 30.2/28.8 % with
                        # it, 33.5/30.8 % Off), so the waterfall is slowed to speed 1: 3 of the DSP's frames to a line
                        # (cfg? wf_rows counts the frames: ~15 a second at any speed up to 3, 14.4 read on the X6100,
                        # 7.9 on the X6200 under the 3D view, 12-04): lines between 1 and 9 a second
                        g0 = str(oa.cfg(r, "wf_3d_glide"))
                        try:
                            cpu = {}
                            with oa.cfg_kept(r, {"waterfall_speed": 1}):
                                time.sleep(2.0)
                                w0, t0 = int(oa.cfg(r, "wf_rows") or 0), time.time()
                                time.sleep(3.0)
                                rate = (int(oa.cfg(r, "wf_rows") or 0) - w0) / (time.time() - t0)
                                out["glide_lines_s"] = round(rate / 3, 1)
                                if not 1 <= rate / 3 < 9:
                                    raise Refused(f"{n}: waterfall speed 1: {rate:.1f} frames a second, {rate / 3:.1f} "
                                                  f"lines (1 to 9 wanted, under the glide's 10: 3 frames to a line)")
                                for g in (1, 0):
                                    bench.cfg_set(r, "wf_3d_glide", g)
                                    time.sleep(2.0)
                                    cpu[g] = [H.gui_cpu(r.host, 4.0)[0] for _ in range(2)]
                        finally:
                            bench.cfg_set(r, "wf_3d_glide", g0)
                        out["glide_cpu"] = cpu
                        if min(cpu[1]) <= max(cpu[0]):
                            raise Refused(f"{n}: the GUI's CPU with glide 30/s {cpu[1]}, Off {cpu[0]} (lower with Off "
                                          f"wanted)")
                        s.confirm(str(cpu))
                    with o.step(f"{n}: RF.Guru: each 3D colour scheme draws the newest trace its own colour: Strength "
                                f"red, Waterfall white, Blue pale blue") as s:
                        if "RF.Guru" not in (_disp(r).get("themes") or []):
                            raise Refused(f"{n}: no RF.Guru theme to show the 3D colours under")
                        _theme_set(r, "RF.Guru")
                        _oc().classic(r)
                        # On the cabled bench's quiet band the stacked traces stay at the bottom of every scheme's
                        # ramp, dark blue in all three (12-04: their lit pixels' mean (102,69,103), (98,70,97),
                        # (95,68,91) at 3D range 20 and floor 0; the share of changed pixels 2.3 % against 1.5 % by
                        # itself), so the newest trace's own colour (waterfall_view.c d3_palette's accent) is judged:
                        # its bright pixels right of the Volume/Zoom words red (Strength, 0xff4020), or near white:
                        # Waterfall's 0xffffff, Blue's 0xe8f6ff its blue over its red 19-23 more than Waterfall's in
                        # three pairs (-17/4, -12/6, -2/21: the passband's red shade under a part moves both)
                        c0 = int(oa.cfg(r, "wf_3d_colors") or 0)
                        out["colors"] = {}

                        def front(label):
                            return _front_trace(oa.shot(o, r, f"wf_3d_colors {label}"))
                        seen = {c0: front(str(c0))}
                        for v in [x for x in (0, 1, 2) if x != c0]:
                            with oa.cfg_kept(r, {"wf_3d_colors": v}):
                                time.sleep(1.5)
                                seen[v] = front(str(v))
                        time.sleep(1.5)
                        seen["back"] = front("back")
                        out["colors"] = seen
                        for v, f in seen.items():
                            k = c0 if v == "back" else v
                            if f["bright"] < 300:
                                raise Refused(f"{n}: 3D colours {v}: the newest trace's bright pixels {f['bright']}: "
                                              f"too few to judge")
                            if (k == 0) != (f["red"] >= 0.7 and f["white"] < 0.2) or \
                                    (k != 0 and (f["white"] < 0.6 or f["red"] >= 0.4)):
                                want = "red" if k == 0 else "white"
                                raise Refused(f"{n}: 3D colours {v}: the newest trace {f} ({want} wanted)")
                        if seen[2]["b_r"] - seen[1]["b_r"] < 10:
                            raise Refused(f"{n}: 3D colours Waterfall and Blue: the newest trace's blue over red "
                                          f"{seen[1]['b_r']} and {seen[2]['b_r']} (Blue's 10 more wanted)")
                        if c0 and abs(seen["back"]["b_r"] - seen[c0]["b_r"]) > 6:
                            raise Refused(f"{n}: 3D colours back to {c0}: blue over red {seen['back']['b_r']}, "
                                          f"{seen[c0]['b_r']} first")
                        s.confirm(str(out["colors"]))
            finally:
                _theme_back(o, n, r, theme0)
        return True, f"the 3D waterfall's settings on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# =====================================================================================================================
# plook-wf-line-zoom: the waterfall's VFO line, zoom with the waterfall, Smooth scroll
# (settings-display-waterfall-line-zoom-smooth)
# =====================================================================================================================

def t_wf_line_zoom(o):
    """On each radio's classic screen at 14.200 USB: Waterfall line on the VFO (wf_center_line) draws the line, off
    leaves the passband's shade (orch_cov_look's judge); with 'zoom with the waterfall' (wf_zoom) on, zoom 1 -> 2 (set
    on both) moves the scale and band plan strip under the waterfall's span, off it leaves them; Smooth scroll
    (wf_smooth) taken and read back on the Display page and kept in params. All put back, the zoom as found"""
    import orch_cov_look as ol
    res = {}
    z0 = int(o.r[H.A].state.get("zoom", 1) or 1)
    try:
        with o.step("both on 14.200 USB, zoom 1") as s:
            o.both({"freq": 14200000, "mode": 2, "zoom": 1})
            _classic_both(o)
            o.both({"freq": 14200000, "mode": 2, "zoom": 1})
            s.confirm("alike")
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the VFO line on, then off") as s:
                with _disp_kept(r, {"wf_center_line": 1}):
                    time.sleep(1.5)
                    on = ol._line(oa.shot(o, r, "wf line on"))
                with _disp_kept(r, {"wf_center_line": 0}):
                    time.sleep(1.5)
                    off = ol._line(oa.shot(o, r, "wf line off"))
                out["line"] = {"on": round(on), "off": round(off)}
                if on < 150 or off > 120:
                    raise Refused(f"{n}: the VFO line's column {on:.0f} grey on, {off:.0f} off")
                s.confirm(str(out["line"]))
        with o.step("wf_zoom on, then off, on both: zoom 1 -> 2 moves the scale with it on only") as s:
            for wz in (1, 0):
                with contextlib.ExitStack() as st:
                    for r in o.r.values():
                        st.enter_context(_disp_kept(r, {"wf_zoom": wz}))
                    o.both({"zoom": 1})
                    time.sleep(1.5)
                    a = {n: oa.shot(o, r, f"wf_zoom {wz} zoom 1") for n, r in o.r.items()}
                    time.sleep(0.6)
                    a2 = {n: oa.shot(o, r, f"wf_zoom {wz} zoom 1 again") for n, r in o.r.items()}
                    o.both({"zoom": 2})
                    time.sleep(1.5)
                    b = {n: oa.shot(o, r, f"wf_zoom {wz} zoom 2") for n, r in o.r.items()}
                    o.both({"zoom": 1})
                for n in o.r:
                    alone = _rgb_diff(a[n], a2[n], SCALE_BOX)
                    moved = _rgb_diff(a2[n], b[n], SCALE_BOX)
                    res[n][f"wf_zoom {wz}"] = {"alone": round(alone, 3), "zoom_1_to_2": round(moved, 3)}
                    # the scale's labels change digits more than places: the X6200's 14.150-14.250 to 14.175-14.225
                    # is 2.8-3.0% of the strip (12-07), the X6100's 1.8-3.4% by the band's labels; with wf_zoom off it
                    # moves 0.0%, as by itself
                    if wz == 1 and moved < max(0.01, 3 * alone):
                        raise Refused(f"{n}: wf_zoom on: zoom 1 -> 2 moved the scale {moved:.1%} (by itself "
                                      f"{alone:.1%})")
                    if wz == 0 and moved > max(0.02, 3 * alone + 0.01):
                        raise Refused(f"{n}: wf_zoom off: zoom 1 -> 2 still moved the scale {moved:.1%}")
            s.confirm(str({n: {k: v for k, v in x.items() if k.startswith("wf_zoom")} for n, x in res.items()}))
        with o.step("Smooth scroll on and off on both: read back, kept") as s:
            for n, r in o.r.items():
                w0 = _disp(r).get("wf_smooth")
                for v in (1 - int(w0 or 0), int(w0 or 0)):
                    _disp_set(r, "wf_smooth", v)
                    time.sleep(0.4)
                    if _disp(r).get("wf_smooth") != v:
                        raise Refused(f"{n}: wf_smooth not read back as {v}")
                res[n]["smooth"] = f"{w0} -> {1 - int(w0 or 0)} -> {_disp(r).get('wf_smooth')}"
            s.confirm(str({n: x["smooth"] for n, x in res.items()}))
        return True, f"the waterfall's line and zoom on both; Smooth scroll taken: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            o.both({"zoom": z0})
        except CATCH:
            pass
        oa.home_both(o)


# =====================================================================================================================
# plook-saver-tx: the screensaver and the screen's dark around a transmission (display-screensaver-tx)
# =====================================================================================================================

def _dump_kept(h, mask, pre, save=None):
    """(the share of the GUI's still parts kept, the dump), the dump kept as save (a path) to be judged after"""
    ca = _ca()
    im = ca.dump(None, h)
    if im is not None and save:
        try:
            im.save(save)
        except OSError:
            pass
    return None if im is None else (round(ca.kept(mask, pre, im), 2), im)


def _tci_over(S, secs, watch):
    """A TCI tone over of secs from S (bench.tci_send, 0.1 W set before), in a thread: the thread"""
    th = threading.Thread(target=lambda: bench.tci_send(S, [[1000, secs]], max_s=secs + 2.0, watch=watch),
                          daemon=True)
    th.start()
    return th


SAVER_TX_BOX = (145, 120, 655, 322)      # the classic screen's TX window (x0, y0, x1, y1), both radios
SAVER_METER_BOX = (362, 0, 630, 66)      # the S-meter, red and 'TX' on the air


def t_saver_tx(o, s, l):
    """The screensaver around TX, on s (no remote client: the bench's link to s closed, as screensaver-tx does), its
    minute set with Screen off at 3 min (the settings' change is the minutes' start, t0): (1) no rain by t0+48 s; an
    over from t0+52 s for 12 s past the minute: at t0+62 s still no rain on the air; 45 s after the key-up no rain
    (the minutes ran from the key-up, not t0), rain 55-80 s after it; (2) under the rain a TCI over: the GUI back 1 s
    after l hears it; (3) an over at t0+165 s for 10 s: the screen dark by t0+190 s all the same (Screen off counts
    from the last use, not from TX). l listens through the pads, 0.1 W. s on the classic screen for it (the Sentry's
    page G changes too much between dumps), each dump kept with the run; on the air the TX window and the S-meter are
    left out of the parts kept (they hid 40 % of them: 0.57 kept with no rain, 2026-12-05). Settings and the link put
    back"""
    ca = _ca()
    oc = _oc()
    S, L = o.r[s], o.r[l]
    res = {}
    mask = pre = None
    try:
        oc.on_g_alike(o, oc.F_USB, 2)
        d0 = _ws()._saver_ready(S.host)
        p, total = bench.chain_gate(o.c, "radios")
        bench.ensure(S, *bench.tx_profile(oc.F_USB, 2, H.W))
        bench.radio_tx_gate(S, o.c, H.W)
        bench.listener_gate(L)
        o.changing += 1
        try:
            # the classic screen: still between dumps, and it transmits (the Sentry holds the radio receive only
            # until its A/B arms it; there A/B is the VFO key). Back to the Sentry after, which holds it again
            _ws()._classic(S)
        finally:
            o.changing -= 1
        o.roles = {s: "TX", l: "RX"}
        def at(label, tx=False):
            """the GUI kept at label, its dump saved; tx: the TX window and the S-meter left out (on the air they
            cover 40 % of the still parts: 0.57 kept with no rain, 1.0 without them, 2026-12-05)"""
            m = mask
            if tx and mask is not None:
                m = mask.copy()
                m[SAVER_TX_BOX[1]:SAVER_TX_BOX[3], SAVER_TX_BOX[0]:SAVER_TX_BOX[2]] = False
                m[SAVER_METER_BOX[1]:SAVER_METER_BOX[3], SAVER_METER_BOX[0]:SAVER_METER_BOX[2]] = False
            return _dump_kept(S.host, m, pre, os.path.join(o.st.run_dir, f"saver_tx_{s}_{label}.png"))

        try:
            time.sleep(2.0)
            mask, pre = _ws()._mask(S.host)
            ca.disp_set(S.host, "screen_saver_min", 1)
            ca.disp_set(S.host, "screen_saver", 1)
            ca.disp_set(S.host, "screen_off_always", 0)
            ca.disp_set(S.host, "screen_off_min", 3)
            t0 = time.time()
            o.planned[s] = "planned: the bench's link closed for the screensaver (a remote client is a viewer)"
            S.r.close()
            watch = None
            try:
                time.sleep(2.0)
                res["peers"] = ca.remote_peers(S.host)
                if res["peers"]:
                    raise Refused(f"{res['peers']} other remote connections to {s}: a client keeps the saver away")
                time.sleep(max(0.0, t0 + 46 - time.time()))
                k = at("t48")
                res["at_48"] = k[0] if k else None
                if not k or k[0] < 0.6:
                    raise Refused(f"rain on {s} before the minute ({res['at_48']} of the GUI kept at t0+48 s)")
                watch = bench.Watch([L], o.c, listener=L, w=H.W, label="plook-saver-tx")
                time.sleep(max(0.0, t0 + 52 - time.time()))
                th = _tci_over(S, 12.0, watch)
                time.sleep(max(0.0, t0 + 62 - time.time()))
                k = at("air62", tx=True)
                res["on_air_62"] = k[0] if k else None
                th.join(30)
                t_up = time.time()
                if watch.why:
                    raise Refused(watch.why)
                if not k or k[0] < 0.6:
                    raise Refused(f"rain on {s} on the air past the minute ({res['on_air_62']} kept at t0+62 s)")
                time.sleep(max(0.0, t_up + 45 - time.time()))
                k = at("up45")
                res["up_45"] = k[0] if k else None
                if not k or k[0] < 0.6:
                    raise Refused(f"rain on {s} 45 s after the key-up ({res['up_45']} kept): its minute from t0, "
                                  f"not from the end of TX")
                im_rain = None
                while time.time() - t_up < 85 and im_rain is None:
                    k = _dump_kept(S.host, mask, pre)
                    if k and k[0] < 0.35:
                        im_rain = k[1]
                        res["rain_after_up_s"] = round(time.time() - t_up)
                    else:
                        time.sleep(2.0)
                if im_rain is None or not 55 <= res["rain_after_up_s"] <= 80:
                    raise Refused(f"no rain on {s} 55-80 s after the key-up ({res.get('rain_after_up_s')})")
                th = _tci_over(S, 4.0, watch)
                L.wait(f"{s}'s over heard", lambda: (L.meter is not None and L.meter > H.RF_ALARM_DBM) or watch.why, 10)
                time.sleep(1.0)
                k = at("rain_tx", tx=True)
                res["under_rain_tx"] = k[0] if k else None
                th.join(20)
                if not k or k[0] < 0.6:
                    raise Refused(f"1 s into a TX under the rain {s}'s GUI kept {res['under_rain_tx']}: not back")
                time.sleep(max(0.0, t0 + 165 - time.time()))
                res["light_165"] = ca.light(S.host)
                th = _tci_over(S, 10.0, watch)
                th.join(30)
                dark_at = None
                while time.time() - t0 < 200:
                    lv = ca.light(S.host)
                    if lv[1] == 1:
                        dark_at = round(time.time() - t0)
                        break
                    time.sleep(1.0)
                res["dark_at_s"] = dark_at
                if res["light_165"][1] == 1:
                    raise Refused(f"{s} dark before its 3 min ({res['light_165']} at t0+165 s)")
                if dark_at is None or dark_at > 192:
                    raise Refused(f"{s} not dark by t0+192 s with Screen off at 3 min ({dark_at}): TX stretched it")
            finally:
                if watch is not None:
                    watch.close()
                try:
                    S.reconnect()
                finally:
                    o.planned.pop(s, None)
        finally:
            try:
                S.wait("off the air", lambda: not S.tx, 5)
            except Refused:
                S.stop()
            try:
                ca.disp_back(S.host, d0, ("screen_saver", "screen_saver_min", "screen_off_min", "screen_off_always"))
            except CATCH:
                pass
            try:
                oa.home_both(o)             # the Sentry again: receive only while it is open
                S.wait("receive only again", lambda: S.state.get("rxo") == 1, 6)
            except CATCH as e:
                o.st.ev(f"{s}: TX not locked again: {e}", "bad")
            o.roles = {H.A: "RX", H.B: "RX"}
        return True, (f"{s}: no rain on the air past the minute, the minute from the key-up (rain "
                      f"{res['rain_after_up_s']} s after it), the GUI back 1 s into a TX, dark at "
                      f"t0+{res['dark_at_s']} s all the same: {res}"), res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _saver_tx(s, l):
    return lambda o: t_saver_tx(o, s, l)


# =====================================================================================================================
# plook-ft8-info: the FT8 list's columns for each FT8/FT4 info, the Panel's and Saved QSO's unit (ft8-list-info-display)
# =====================================================================================================================

LIST_BOX = (380, 118, 795, 418)         # the FT8 list's right part: the distance, the country, the SNR


def t_ft8_info(o, s, l):
    """s's CQ and a message to l with a locator (TCI, 0.1 W): l's rows carry the SNR (ft8r), the CQ decoded with info
    Country + km is 'mi' 0 on the Panel, the message decoded with mi is 'mi' 1 and a distance over 0; then l's list
    photographed for each of km, mi, Country, Country + km, Country + mi: km or mi beside the message as chosen, none
    with Country, the SNR (dB) and a slot time on every picture. FT8/FT4 info put back on both. Q test calls have no
    country (cty.dat), and the apps send no locator with them, so neither the country and flag nor Saved QSO's
    distance (it needs the other's grid in the QSO) can be shown by the bench"""
    oc = _oc()
    S, L = o.r[s], o.r[l]
    res = {"list": {}}
    keep = {n: str(oa.cfg(r, "ft8_info")) for n, r in o.r.items()}
    msg_l = f"{H.TEST_CALLS[l]} {H.TEST_CALLS[s]} {oc.TEST_GRID}"
    try:
        bench.cfg_set(L, "ft8_info", 3)
        with oc.ft8_pair(o, "plook-ft8-info", senders=[s]) as watch:
            oc.role(o, s)
            with o.step(f"{s}'s CQ (info Country + km on {l}): decoded with its SNR, mi 0") as st:
                n0 = len(L.rows)
                cq = H.ft8_send(o, S, L, watch, "ft8 cq", "plook-ft8-info: CQ", oc.F_FT8)
                oc._decoded(L, n0, cq)
                row = next((x for x in L.rows[n0:] if bench.msg(x) == cq), None)
                res["cq"] = {k: row.get(k) for k in ("snr", "mi")} if row else None
                if not row or row.get("snr") is None or row.get("mi") != 0:
                    raise Refused(f"{l}: the CQ's row {res['cq']}")
                st.confirm(str(res["cq"]))
            with o.step(f"the message to {l} with a locator (info mi on {l}): d over 0, mi 1") as st:
                bench.cfg_set(L, "ft8_info", 1)
                n1 = len(L.rows)
                oc.ft8_tci_msg(o, S, msg_l, watch)
                end = time.time() + 20
                row = None
                while time.time() < end and row is None:
                    row = next((x for x in L.rows[n1:] if bench.msg(x) == msg_l), None)
                    time.sleep(0.3)
                res["to_l"] = {k: row.get(k) for k in ("snr", "d", "mi", "me")} if row else None
                if not row or not row.get("d") or row["d"] <= 0 or row.get("mi") != 1 or row.get("snr") is None:
                    raise Refused(f"{l}: the message to it: {res['to_l']}")
                st.confirm(str(res["to_l"]))
            with o.step(f"{l}'s list photographed for each FT8/FT4 info: the unit as chosen") as st:
                want = {0: "km", 1: "mi", 2: None, 3: "km", 4: "mi"}
                for info, unit in want.items():
                    bench.cfg_set(L, "ft8_info", info)
                    time.sleep(1.5)
                    p = oa.shot(o, L, f"ft8 info {info}")
                    t = " ".join(oa.ocr(p, box=LIST_BOX, psm=6, scale=2).split())
                    whole = " ".join(oa.ocr(p, box=oa.WINDOW_BOX, psm=6, scale=2).split())
                    km, mi = bool(re.search(r"\d\s*km\b", t, re.I)), bool(re.search(r"\d\s*mi\b", t, re.I))
                    db = bool(re.search(r"-?\d+\s*dB", t, re.I))
                    slot = bool(re.search(r"\d\d[:.]\d\d[:.]\d\d", whole))
                    res["list"][info] = {"km": km, "mi": mi, "dB": db, "slot": slot}
                    if (unit == "km" and (not km or mi)) or (unit == "mi" and (not mi or km)) or \
                            (unit is None and (km or mi)) or not db or not slot:
                        raise Refused(f"{l}: FT8/FT4 info {info}: the list reads {res['list'][info]} ({t[:80]!r})")
                st.confirm(str(res["list"]))
        return True, f"{l}'s FT8 list in each info's unit, the Panel's alike: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                bench.cfg_set(r, "ft8_info", keep[n])
            except CATCH:
                pass
        oa.home_both(o)


def _ft8_info(s, l):
    return lambda o: t_ft8_info(o, s, l)


# =====================================================================================================================
# plook-smeter-am-wfm: the X6200's S-meter in AM, SAM and WFM (main-screen-x6200-smeter-am-wfm)
# =====================================================================================================================

F_SMETER = 14200000


def _meter_med(r, t0, t1):
    """The median of r's S-meter lines ('m <dB>') between t0 and t1"""
    with r.lock:
        v = [float(x[2:]) for at, x in list(r.lines) if t0 <= at <= t1 and x.startswith("m ")]
    v.sort()
    return v[len(v) // 2] if v else None


def t_smeter_am_wfm(o):
    """The X6100 sends an AM carrier (PTT, 0.1 W) to the X6200 through the pads: the X6200's S-meter read in USB 1 kHz
    under it (where the base's reading is learned), then in AM, SAM and WFM on its dial: each within 6 dB of the USB
    reading, AM 15 dB or more over its quiet; after the key-up AM and WFM back within 6 dB of their quiet"""
    S, L = o.r[H.A], o.r[H.B]
    res = {}
    if not str(L.state.get("fp", "")).startswith("x6200"):
        return False, f"{H.B} is not an X6200 (fingerprint {L.state.get('fp')!r})", res
    decl = bench.apart({"freq": 1000, "mode": [(6, 2), (6, 8), (6, 9)], "filter": bench.STEPPED},
                       "plook-smeter-am-wfm: the X6200 reads the X6100's AM carrier in USB 1 kHz under it, then in "
                       "AM, SAM and WFM on its dial (each mode's own filter)")
    decl.__enter__()
    try:
        def read(name, want, secs=1.5, settle=0.5):
            bench.ensure(L, want)
            time.sleep(settle)
            t0 = time.time()
            time.sleep(secs)
            res[name] = _meter_med(L, t0, time.time())

        def body(watch):
            read("quiet_wfm", {"freq": F_SMETER, "mode": 9})
            read("quiet_am", {"freq": F_SMETER, "mode": 6})
            hold = o.hold()
            t_on = time.time()
            stop = threading.Event()

            def lease():
                while not stop.is_set() and not watch.why:
                    S.send(f"key PTT 1 {hold}")
                    stop.wait(0.8)
            th = threading.Thread(target=lease, daemon=True)
            th.start()
            try:
                S.wait("on the air", lambda: S.tx or watch.why, 5)
                time.sleep(0.6)
                read("usb", {"freq": F_SMETER - 1000, "mode": 2})
                read("am", {"freq": F_SMETER, "mode": 6})
                read("sam", {"freq": F_SMETER, "mode": 8})
                read("wfm", {"freq": F_SMETER, "mode": 9})
                bench.ensure(L, {"freq": F_SMETER, "mode": 6})
            finally:
                stop.set()
                S.send("key PTT 0")
                th.join(3)
            res["keyed_s"] = round(time.time() - t_on, 1)
            if watch.why:
                raise Refused(watch.why)
            S.wait("off the air", lambda: not S.tx, 5)
            time.sleep(1.2)
            read("after_am", {"freq": F_SMETER, "mode": 6}, settle=0.2)
            read("after_wfm", {"freq": F_SMETER, "mode": 9})
            bench.ensure(L, {"freq": F_SMETER, "mode": 6})

        with o.step("the X6100's AM carrier at 0.1 W: the X6200 reads it in USB, AM, SAM and WFM") as st:
            H.over(o, H.A, H.B, F_SMETER, 6, "plook-smeter-am-wfm", body)
            st.confirm(str(res))
        q, qw, u = res.get("quiet_am"), res.get("quiet_wfm"), res.get("usb")
        bad = [k for k in ("quiet_am", "quiet_wfm", "usb", "am", "sam", "wfm", "after_am", "after_wfm")
               if res.get(k) is None]
        if bad:
            return False, f"the X6200's S-meter not read in {bad}: {res}", res
        far = {k: round(res[k] - u, 1) for k in ("am", "sam", "wfm") if abs(res[k] - u) > 6}
        if res["am"] - q < 15 or res["wfm"] - qw < 10:
            return False, (f"the X6200's readings rose AM {res['am'] - q:.1f} dB (15 wanted), WFM "
                           f"{res['wfm'] - qw:.1f} dB (10 wanted) over their quiet: {res}"), res
        if far:
            return False, f"the X6200's readings off its USB {u:.1f} dBm by {far} dB (6 at most): {res}", res
        if res["after_am"] - q > 6 or res["after_wfm"] - qw > 6:
            return False, f"the X6200's AM or WFM reading did not fall after the key-up: {res}", res
        return True, (f"the X6200's S-meter on the carrier: USB {u:.1f}, AM {res['am']:.1f}, SAM {res['sam']:.1f}, "
                      f"WFM {res['wfm']:.1f} dBm (quiet {q:.1f}); after {res['after_am']:.1f} AM, "
                      f"{res['after_wfm']:.1f} WFM"), res
    except CATCH as e:
        return False, str(e), res
    finally:
        decl.__exit__(None, None, None)
        try:
            bench.ensure(L, {"freq": F_SMETER, "mode": 6})
        except CATCH:
            pass
        oa.home_both(o)


# =====================================================================================================================
# plook-tx-audio-card: the X6100's TX AUDIO card (patched base) against Xiegu's base and the X6200
# (settings-audio-tx-audio-x6100)
# =====================================================================================================================

PATCHED_WORD = "owner_ok_patched_base"      # the owner's word that the X6100 runs a patched base (r3, r8, r9+)
SWEEP = [300, 600, 1000, 1500, 2000, 2500, 2800]


def _audio_texts(o, r):
    """Settings > Audio's page, walked to its end: its pictures' OCR (card headers are no focus) and the focus texts"""
    _settings_open(r, "Audio")
    try:
        seen, text = _page_walk(o, r, steps=90, every=3, label="audio page")
    finally:
        _settings_close(r)
    return text + "\n" + " ".join(t for _, t in seen).upper()


def _sweep(o, S, L, label):
    """The tone steps of SWEEP sent through S's TCI at 0.1 W (USB, over()): L's spectrum level at each, dB"""
    lv = {}

    def body(watch):
        plan = [[hz, 0.8] for hz in SWEEP]
        _, t0, _t1 = bench.tci_send(S, plan, max_s=len(SWEEP) * 0.8 + 3.0, watch=watch)
        lead = 0.5                              # the TCI player's start
        for i, hz in enumerate(SWEEP):
            a = t0 + lead + i * 0.8 + 0.2
            lv[hz] = bench.spectrum_level(L, F_SMETER + hz, a, a + 0.4, half=60)[0]
        if watch.why:
            raise Refused(watch.why)
    H.over(o, S.name, L.name, F_SMETER, 2, label, body)
    return lv


def t_tx_audio_card(o):
    """Settings > Audio's TX AUDIO card: hidden on the X6200 and on an X6100 on Xiegu's base (the page read to its
    end, and the remote's cfg of its rows refused there); on an X6100 with a patched base (r3, r8, r9+) it is shown
    and its TX filter works: the top of the filter brought down to 2000 Hz, a tone sweep sent at 0.1 W into the X6200
    through the pads loses its 2500-2800 Hz steps (6 dB or more against the filter as found). On Xiegu's base the
    patched half waits for the owner's word (owner_ok_patched_base: the X6100 flashed with a patched base)"""
    res = {}
    S, L = o.r[H.A], o.r[H.B]
    hi0 = None
    try:
        with o.step(f"{H.B}: no TX AUDIO card on its Settings > Audio") as st:
            t = _audio_texts(o, L)
            res["x6200_card"] = "TX AUDIO" in t or "TX FILTER" in t
            if res["x6200_card"]:
                raise Refused(f"{H.B}: a TX AUDIO card on its Audio page")
            st.confirm("none")
        with o.step(f"{H.A}: which base; the card and its rows as the base has them") as st:
            base = oa.ssh(S, "grep -h -o 'base[^,]*V1[.0-9a-z_-]*' /mnt/app_logs/start_trace.txt 2>/dev/null | "
                             "tail -1; true").strip()
            caps = int(bench.cfg_get(S, "radio_caps") or 0)
            patched = bool(caps & (1 << 10)) and "V1.1.9" not in base
            hi0 = str(oa.cfg(S, "tx_filter_high"))
            t0 = time.time()
            refused = None
            if not patched:                     # only where the base lacks it: on a patched one it would set it
                n_err = len(S.errs)
                S.take_control()
                S.send("cfg tx_filter_high 2500")
                time.sleep(1.2)
                with S.lock:
                    refused = any("tx_filter_high" in e for e in list(S.errs)[n_err:])
            t = _audio_texts(o, S)
            card = "TX AUDIO" in t or "TX FILTER" in t
            res.update(base=base, caps=caps, patched=patched, card=card, cfg_refused=refused,
                       since=round(time.time() - t0, 1))
            if not patched and (card or not refused):
                raise Refused(f"{H.A} on Xiegu's base ({base}): card shown {card}, cfg tx_filter_high refused "
                              f"{refused}")
            if patched and not card:
                raise Refused(f"{H.A} on a patched base ({base}): no TX AUDIO card")
            st.confirm(f"base {base or '?'}: card {card}, the cfg refused {refused}")
        if not patched:
            if os.path.exists(os.path.join(bench.STATE, PATCHED_WORD)):
                return False, f"{H.A}'s base reads {res['base']} (Xiegu's) with the owner's {PATCHED_WORD}: {res}", res
            raise Refused(f"needs the owner's word: the X6100 on a patched base (r3, r8, r9+) for the TX filter's "
                          f"sweep ({PATCHED_WORD}); Xiegu's half passed: {res}")
        with o.step("the tone sweep with the TX filter as found, then its top at 2000 Hz") as st:
            res["as_found"] = _sweep(o, S, L, "plook-tx-audio sweep as found")
            bench.cfg_set(S, "tx_filter_high", 2000)
            res["top_2000"] = _sweep(o, S, L, "plook-tx-audio sweep 2000")
            drop = {hz: round((res["as_found"][hz] or 0) - (res["top_2000"][hz] or 0), 1) for hz in (2500, 2800)}
            res["drop"] = drop
            if any(res[k][hz] is None for k in ("as_found", "top_2000") for hz in SWEEP) or min(drop.values()) < 6:
                raise Refused(f"the sweep's top steps fell {drop} dB with the TX filter's top at 2000 Hz (6 wanted)")
            st.confirm(str(drop))
        return True, f"the TX AUDIO card on the patched X6100, hidden elsewhere; its TX filter heard: {res}", res
    except Refused as e:
        if str(e).startswith("needs the owner's word"):
            raise
        return False, str(e), res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            if hi0 is not None and str(oa.cfg(S, "tx_filter_high")) != hi0:
                bench.cfg_set(S, "tx_filter_high", hi0)
        except CATCH:
            pass
        oa.home_both(o)


# =====================================================================================================================
# plook-btgps: the Bluetooth GPS chosen in Settings > Bluetooth (btgps-select)
# =====================================================================================================================

BT_NAMES = ("Settings",)


def _btgps(r):
    st, d = oa.http_json(r, "/api/btgps")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/btgps {st}")
    return d


def _btgps_on_by_menu(o, r):
    """Settings > Bluetooth, the GPS choice off on this radio: the GLO's row (focus? on it); new, its press pairs it
    ('press to pair'); pressed again, its menu, whose 'GPS for gpsd' reads off and is pressed: on. The menu item's
    focus text as it was pressed"""
    bi = _bi()
    f = bi._walk(r, r"GLO", BT_NAMES)
    if re.search(r"press to pair", str(f.get("text")), re.I):
        oa.press(r, "MFK", BT_NAMES, rest=10.0)         # new: the press pairs it
        f = bi._walk(r, r"GLO", BT_NAMES)
        if re.search(r"press to pair", str(f.get("text")), re.I):
            raise Refused(f"{r.name}: the GLO not paired by its press ({f.get('text')!r})")
    oa.press(r, "MFK", BT_NAMES, rest=1.2)              # the device's menu
    g = bi._walk(r, r"GPS for gpsd", BT_NAMES, steps=8)
    if not re.search(r"\boff\b", str(g.get("text")), re.I):
        raise Refused(f"{r.name}: 'GPS for gpsd' reads {g.get('text')!r} with the GPS choice off")
    oa.press(r, "MFK", BT_NAMES, rest=3.0)
    return g


def t_btgps(o):
    """On each radio in turn (the GLO 2 serves one at a time): Settings > Bluetooth's Scan, the GLO 2's row (paired
    when new), pressed, its menu's 'GPS for gpsd' on: /tmp/btgps.state 'connected', GET /api/btgps names its address
    with state connected and lists it paired, the row tagged GPS with 'gpsd reads it' (focus? on it), the web
    Direction finder's GPS block reading gpsd; then off again on that radio for the other. Each radio's GPS choice
    put back as found"""
    H.owner_gate("bt", "the GLO 2 Bluetooth GPS on, paired, near both radios")
    bi = _bi()
    res = {}
    found = {n: _btgps(r) for n, r in o.r.items()}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            other = o.r[_other(n)]
            with o.step(f"{n}: both radios' GPS choice off (the GLO free); Scan; the GLO's row; GPS for gpsd on") as st:
                for x in (other, r):
                    if _btgps(x).get("state") not in ("off", "") or _btgps(x).get("mac"):
                        oa.http_json(x, "/api/btgps", "POST", {"mac": ""})
                time.sleep(3.0)
                _settings_open(r, "Bluetooth")
                bi._press_on(r, r"^\s*\|?\s*Scan\b|\bScan\s*\|", BT_NAMES, rest=10.0)
                g = _btgps_on_by_menu(o, r)
                out["menu"] = g.get("text")
                end = time.time() + 40
                state = ""
                while time.time() < end:
                    state = oa.ssh(r, "cat /tmp/btgps.state 2>/dev/null; true").strip()
                    if state.startswith("connected"):
                        break
                    time.sleep(1.0)
                d = _btgps(r)
                row = bi._walk(r, r"GLO", BT_NAMES)
                out.update(state=state, api=d.get("state"), mac=d.get("mac"),
                           paired=[p.get("name") for p in d.get("paired", [])], row=row.get("text"))
                if not state.startswith("connected") or d.get("state") != "connected" or not d.get("mac") or \
                        not any("GLO" in str(p.get("name", "")).upper() and p.get("mac") == d.get("mac")
                                for p in d.get("paired", [])):
                    raise Refused(f"{n}: the GPS choice: {out}")
                if not re.search(r"\bGPS\b", str(row.get("text"))) or "gpsd reads it" not in str(row.get("text")):
                    raise Refused(f"{n}: the GLO's row reads {row.get('text')!r} (GPS, 'gpsd reads it' wanted)")
                p = oa.shot(o, r, "bt gps row")
                out["picture"] = os.path.basename(p or "")
                st.confirm(str(out))
            _settings_close(r)
            with o.step(f"{n}: the web Direction finder's GPS block reads gpsd") as st:
                import orch_cov_w_network as nw
                with nw._df_on(o, n):
                    def gps_block(r=r):
                        g = nw._dfj(r).get("gp")
                        return g if g and g.get("gpsd") else None
                    gp = nw._until_true(f"{n}: the DF page's GPS block", gps_block, 30, 1.0)
                out["df_gps"] = {k: gp.get(k) for k in ("gpsd", "mode")}
                st.confirm(str(out["df_gps"]))
            if n == H.A:                                # the GLO free for the next radio
                oa.http_json(r, "/api/btgps", "POST", {"mac": ""})
                time.sleep(3.0)
        return True, f"the Bluetooth GPS chosen and read by gpsd on each radio: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        for n, r in o.r.items():                       # the one that had it as found last
            try:
                if found[n].get("state") in ("off", "") or not found[n].get("mac"):
                    oa.http_json(r, "/api/btgps", "POST", {"mac": ""})
            except CATCH:
                pass
        for n, r in o.r.items():
            try:
                if found[n].get("mac") and found[n].get("state") not in ("off", ""):
                    oa.http_json(r, "/api/btgps", "POST", {"mac": found[n]["mac"]})
            except CATCH:
                pass
        oa.home_both(o)


# =====================================================================================================================

COVERS = {
    "plook-sentry-pages": (["lookfeel-sentry-a", "lookfeel-sentry-b", "lookfeel-sentry-c", "lookfeel-sentry-d",
                            "lookfeel-sentry-e", "lookfeel-sentry-f", "lookfeel-sentry-g", "lookfeel-sentry-h"], []),
    "plook-classic": (["lookfeel-classic-main-screen"], []),
    "plook-vol-press": (["input-vol-press"], []),
    "plook-region-plan": (["main-screen-band-list-region-edges", "main-screen-app-frequencies-follow-region"], []),
    "plook-screen-rec": (["main-screen-screen-recording"], []),
    "plook-keys-long": (["settings-keys-page-long-press"], []),
    "plook-keys-top": (["settings-keys-top-side"], []),
    "plook-keys-user": (["settings-keys-user-page"], []),
    "plook-keys-mic": (["settings-keys-hand-mic"], []),
    "plook-mic-moni": (["settings-audio-microphone", "settings-audio-moni-level"], []),
    "plook-walkie-mic": (["settings-walkie-microphone"], []),
    # red when low: the battery's guard level (20 % or under half an hour) cannot be forced by the bench
    "plook-power-display": ([], ["settings-display-power-display"]),
    "plook-smeter-type": (["settings-display-smeter-type"], []),
    "plook-theme-switch": (["settings-display-theme", "theme-rs-legacy-not-offered"], []),
    "plook-theme-buttons": (["theme-button-text"], []),
    "plook-theme-layouts": (["theme-black-metal-layout", "theme-vision-layout", "theme-amber-trey"], []),
    "plook-theme-files": (["theme-user-files"], []),
    "plook-wf-3d": (["settings-display-waterfall-3d-params"], []),
    # Smooth scroll's slide lasts 0.26 s, shorter than a screen dump: taken and read back, not seen sliding
    "plook-wf-line-zoom": ([], ["settings-display-waterfall-line-zoom-smooth"]),
    "plook-saver-tx x6100>x6200": (["display-screensaver-tx"], []),
    "plook-saver-tx x6200>x6100": (["display-screensaver-tx"], []),
    # the country and the flag (cty.dat) need a real station's call: the bench sends only Q test calls
    "plook-ft8-info x6100>x6200": ([], ["ft8-list-info-display"]),
    "plook-ft8-info x6200>x6100": ([], ["ft8-list-info-display"]),
    "plook-smeter-am-wfm x6100>x6200": (["main-screen-x6200-smeter-am-wfm"], []),
    "plook-tx-audio-card x6100>x6200": (["settings-audio-tx-audio-x6100"], []),
    "plook-btgps": (["btgps-select"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    return [
        Test("plook-sentry-pages", "both RX", "the X6100 made like the X6200, then the Sentry's pages A-H on both "
             "within 25 s each, photographed together: gold on black, alike; its own settings back", t_sentry_pages,
             260),
        Test("plook-classic", "both RX", "F SYSTEM > CLASSIC RADIO on both: page '' and window '', the pair alike "
             "(status row, meter, strip, waterfall, buttons); back by APP's Sentry tile; START IN as found", t_classic,
             120),
        Test("plook-vol-press", "both RX", "VOL short and held: Time Signal and FT8's CQ Modifier box open, nothing "
             "typed; on the main screen ESC ends the walk; held, one press", t_vol_press, 150),
        Test("plook-region-plan", "both RX", "Region 1, 2, 3: the band list's edges, 7.250's band, the PSK and Olivia "
             "lists, the Bands app's 40/80 m phone dials; all as found after", t_region_plan, 240),
        Test("plook-screen-rec", "both RX", "APP 3:6 Screen rec 20 s on each: Saved, one AVI MJPEG 800x480 8 fps mono, "
             "listed in the Gallery and made an MP4 by its converter; removed", t_screen_rec, 200),
        Test("plook-keys-long", "both RX", "GEN's long press Screen rec (a recording, saved); APP, KEY, MSG, DFN, DFL "
             "held with WF 3D on/off switch it; keys put back", t_keys_long, 200),
        Test("plook-keys-top", "both RX", "A/B pressed and held (X6100 PRE too) with WF 3D on/off: wf_3d switches, "
             "VFO stays; Reset to own: A/B swaps the VFOs again", t_keys_top, 120),
        Test("plook-keys-user", "both RX", "the USER page's F1 given WF 3D on/off, shown by APP 4:6's User keys: F1 "
             "switches wf_3d and back", t_keys_user, 90),
        Test("plook-keys-mic", "both RX", "each hand mic key (F1, F2, long; the X6200's F3) given WF 3D on/off and "
             "pressed by the owner: wf_3d switches", t_keys_mic, 900),
        Test("plook-mic-moni", "both RX", "Input Built-in/Hand/Auto in the state's mic, the gains kept; Moni 0 by "
             "default, 5 sent with the volume up, 0 with the speaker off or the volume 0", t_mic_moni, 120),
        Test("plook-walkie-mic", "both RX", "the walkie's microphone in the state's mic while its screen is up, "
             "Audio's input unchanged, Audio's again after", t_walkie_mic, 90),
        Test("plook-power-display", "both RX", "Power display % + time, Volts, Alternate (5 s), % + V read at the top "
             "right", t_power_display, 90),
        Test("plook-smeter-type", "both RX", "S-meter Needle against Bars changes the meter; under VISION the meter "
             "row stays bars", t_smeter_type, 90),
        Test("plook-theme-switch", "both RX", "no Legacy or RS offered; every theme applied at once: read back, the "
             "screen changed, the same GUI pid, params.db", t_theme_switch, 240),
        Test("plook-theme-buttons", "both RX", "each built-in theme: three button pages, one text size (VISION per "
             "button, bigger; Amber Trey one line)", t_theme_buttons, 400),
        Test("plook-theme-layouts", "both RX", "Black Metal and Total Black's rows, scales and capitals, Total Black's "
             "pure black; VISION's meter row, type and Field Ops' 5.5 tiles; Amber Trey's strip, UTC time, one-line "
             "buttons, no 3D rows", t_theme_layouts, 420),
        Test("plook-theme-files", "both RX", "/mnt/themes/QBenchTheme.json and themes/Codec copied: offered, chosen, "
             "drawn; removed after", t_theme_files, 120),
        Test("plook-wf-3d", "both RX", "the 3D waterfall's depth, tilt, floor, range and peaks change it; glide Off "
             "takes less CPU; the colours under RF.Guru", t_wf_3d, 200),
        Test("plook-wf-line-zoom", "both RX", "the VFO line on/off; zoom with the waterfall moves the scale on zoom 2, "
             "off it does not; Smooth scroll taken", t_wf_line_zoom, 120),
        Test("plook-saver-tx x6100>x6200", "X6100 TX, X6200 RX", "no rain on the air past the minute, the minute from "
             "the key-up, the GUI back 1 s into a TX, Screen off on time all the same", _saver_tx(A, B), 300),
        Test("plook-saver-tx x6200>x6100", "X6200 TX, X6100 RX", "no rain on the air past the minute, the minute from "
             "the key-up, the GUI back 1 s into a TX, Screen off on time all the same", _saver_tx(B, A), 300),
        Test("plook-ft8-info x6100>x6200", "X6100 TX, X6200 RX, then both (a QSO)", "the X6200's FT8 list in km, mi, "
             "none for Country; the Panel's mi; Saved QSO in each one's unit", _ft8_info(A, B), 360),
        Test("plook-ft8-info x6200>x6100", "X6200 TX, X6100 RX, then both (a QSO)", "the X6100's FT8 list in km, mi, "
             "none for Country; the Panel's mi; Saved QSO in each one's unit", _ft8_info(B, A), 360),
        Test("plook-smeter-am-wfm x6100>x6200", "X6100 TX, X6200 RX", "the X6100's AM carrier at 0.1 W: the X6200's "
             "S-meter in USB, AM, SAM and WFM within 6 dB, back after", t_smeter_am_wfm, 90),
        Test("plook-tx-audio-card x6100>x6200", "X6100 TX, X6200 RX", "the TX AUDIO card hidden on the X6200 and on "
             "Xiegu's base; on a patched base its TX filter heard in a sweep at 0.1 W", t_tx_audio_card, 240),
        Test("plook-btgps", "both RX", "Settings > Bluetooth's GLO 2: GPS for gpsd on, connected, named on "
             "/api/btgps, tagged GPS, the DF page's GPS block; as found after (the owner's GPS)", t_btgps, 300),
    ]
