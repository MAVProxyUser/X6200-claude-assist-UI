"""The internet apps' features no test covered (2026-11-28, the coverage report's app-cluster, settings-cluster,
app-iradio, app-weather, app-flights, app-propagation, app-bands, app-zello and app-svx areas): their orch tests.

Most need the internet: such a test asks the owner's word first (H.owner_gate("internet", ...): read-only use of the
radios' internet services), outside its own try, so the run marks it NOT RUN, then runs whole as it would with the
owner there. Zello and SVXConnect have no accounts on the radios: zello-noaccount, svx-offline and iradio-offline test
what works without one (no gate, no internet); what needs an account, a message from the owner's phone or a person at
the radio waits on H.owner_gate("hands", ...) as well, and shows each step on both radios' banner ("OWNER: ...") while
it waits for the radio's own state, files or screen to show it was done. The links' tests (zello-links, svx-links)
transmit at 0.1 W into the cable, one radio at a time, through orch_cable.session (the cable's word, the sender's TX
gate, the listener's supply, the Watch); no keying is longer than the Watch's 16 s, nothing is keyed outside the
amateur bands, never CB or GMRS (the out-of-band checks only read the link's refusal, with nothing able to key).

Judged from what the radios say: the remote's spot list ('spots [...]', asked for again by renewing the panel
subscription), its state, messages (msg) and settings (cfg?), the files the apps and their helpers write
(/tmp/cluster_link, /tmp/cluster_alerts_seen, /tmp/x6100-meteo.json, /tmp/x6100-flights.json, /tmp/x6100-iradio.status,
/mnt/conditions.txt, /mnt/app_logs), the radios' web API, and the screen's words by OCR (orch_cov_apps.ocr). Every file,
directory and setting a test changes is kept first (orch_cov_apps.file_kept, cfg_kept; a directory as a tar in
/mnt/bench_backups) and put back; every test ends with both radios on the Sentry's page A (oa.home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import collections
import contextlib
import itertools
import json
import os
import re
import statistics
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py sets it)


# ---- common ----

def _net(what):
    H.owner_gate("internet", what)


def _hands(what):
    H.owner_gate("hands", what)


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


@contextlib.contextmanager
def kept_each(o, *paths, home=False):
    """paths kept aside on both radios and put back byte for byte after (oa.file_kept); home: the links off and both
    radios home (every app closed) first, so no helper writes to a log after it was put back"""
    with contextlib.ExitStack() as st:
        for r in o.r.values():
            st.enter_context(oa.file_kept(r, *paths))
        try:
            yield
        finally:
            if home:
                try:
                    _links_off(o)
                    oa.home_both(o)
                    time.sleep(2)
                except (Refused, OSError) as e:
                    o.st.ev(f"not home before the logs were put back: {e}", "bad")


@contextlib.contextmanager
def cfg_each(o, values):
    """settings set on both radios through the remote's cfg, read back, put back as found after"""
    with contextlib.ExitStack() as st:
        for r in o.r.values():
            st.enter_context(oa.cfg_kept(r, values))
        yield


@contextlib.contextmanager
def dir_kept(o, path, rs=None):
    """A directory on the radios kept as a tar in /mnt/bench_backups (or noted absent) and put back after: what the
    test made in it goes, what was there comes back"""
    parent, base = os.path.dirname(path), os.path.basename(path)
    tag = f"/mnt/bench_backups/inet_{base}.tar"
    rs = list(rs or o.r.values())
    for r in rs:
        oa.ssh(r, f"mkdir -p /mnt/bench_backups; rm -f {tag}; if [ -d {path} ]; then tar -cf {tag} -C {parent} {base} "
                  f"&& echo saved; else echo none; fi")
    try:
        yield
    finally:
        for r in rs:
            try:
                oa.ssh(r, f"if [ -f {tag} ]; then rm -rf {path} && tar -xf {tag} -C {parent} && rm -f {tag}; "
                          f"else rm -rf {path}; fi")
            except (Refused, OSError) as e:
                o.st.ev(f"{r.name}: {path} not put back: {e}", "bad")


def _banner(o, text, rs=None):
    """The owner's step on the radios' banner (and the console's events)"""
    o.st.ev(f"OWNER: {text}", "radio")
    for r in (rs or o.r.values()):
        r.send(f"banner OWNER: {text}"[:100])


def _keys(r, key, hold=False):
    """A front key pressed on whatever screen r shows (the classic screen has no window name to guard by)"""
    r.take_control()
    r.send(f"key {key} 1")
    time.sleep(1.5 if hold else 0.15)
    r.send(f"key {key} 0")
    time.sleep(0.5)


def _text(o, r, label, box=None, psm=11, banner=None):
    """(picture, its OCR text, whole screen and box); the owner's banner put back after the picture"""
    p = oa.shot(o, r, label)
    txt = oa.ocr(p, psm=psm)
    if box:
        txt += "\n" + oa.ocr(p, box=box, psm=6, stretch=True)
    if banner:
        r.send(f"banner OWNER: {banner}"[:100])
    return p, txt


def _wait_text(o, r, label, pred, secs, every=3.0, box=None, banner=None):
    """Pictures every few seconds until pred(OCR text) holds; (picture, text). Refused with the last text"""
    end = time.time() + secs
    p, txt = None, ""
    while True:
        p, txt = _text(o, r, label, box=box, banner=banner)
        if pred(txt):
            return p, txt
        if time.time() > end:
            raise Refused(f"{r.name}: {label}: not on the screen within {secs:.0f} s ({' '.join(txt.split())[:160]!r})")
        time.sleep(every)


def _lines(r, path):
    try:
        return int(oa.ssh(r, f"wc -l < {path} 2>/dev/null || echo 0").strip() or 0)
    except (Refused, ValueError):
        return 0


def _tail(r, path, since_line):
    return oa.ssh(r, f"tail -n +{since_line + 1} {path} 2>/dev/null; true")


def _procs(r, pattern):
    """r's processes whose command line matches pattern (ps w, a grep with [x] so it never finds itself)"""
    out = oa.ssh(r, f"ps w | grep -E '{pattern}' | grep -v grep; true")
    return [x for x in out.splitlines() if x.strip()]


def _web(r, path, method="GET", body=None, want=200, timeout=20):
    st, text = oa.http(r, path, method, body, timeout=timeout)
    try:
        d = json.loads(text)
    except ValueError:
        d = text
    if want is not None and st != want:
        raise Refused(f"{r.name}: {method} {path} {json.dumps(body)[:120] if body else ''}: {st} {str(d)[:160]}")
    return st, d


def _apart(reason, keys=("freq", "mode")):
    return bench.apart({k: bench.STEPPED for k in keys}, reason)


def _median(v):
    return statistics.median(v) if v else None


# ---- the cluster: the remote's spot list, the bands, the radio's own rules (ported to judge by) ----

CONF = "/mnt/cluster.conf"
LINK_FILE = "/tmp/cluster_link"
SEEN_FILE = "/tmp/cluster_alerts_seen"
MODES4 = ["CW", "SSB", "DIG", "AMFM"]
# src/cluster/spots.c bands[]: the cluster's own band names and edges
CL_BANDS = [("160m", 1800000, 2000000), ("80m", 3500000, 3800000), ("60m", 5351500, 5366500),
            ("40m", 7000000, 7200000), ("30m", 10100000, 10150000), ("20m", 14000000, 14350000),
            ("17m", 18068000, 18168000), ("15m", 21000000, 21450000), ("12m", 24890000, 24990000),
            ("10m", 28000000, 29700000), ("8m", 40000000, 42000000), ("6m", 50000000, 52000000),
            ("4m", 69900000, 70500000), ("2m", 144000000, 148000000), ("70cm", 420000000, 450000000)]
HF = ["160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m"]
VHF = ["4m", "2m", "70cm"]
CL_NAMES = ("Cluster",)


def band_of(hz):
    for name, lo, hi in CL_BANDS:
        if lo <= hz <= hi:
            return name
    return None


def band_num(name):
    """cluster.conf's number of a band: 20 for 20m, 70 for 70cm (webserver apps.py CLUSTER_BANDS)"""
    return int(re.match(r"\d+", name).group())


# src/cluster/spots.c cluster_guess_mode, as the radio mode dialog_cluster_tune_spot sets
CW_SEG = [(1800000, 1838000), (3500000, 3570000), (7000000, 7040000), (10100000, 10130000), (14000000, 14070000),
          (18068000, 18095000), (21000000, 21070000), (24890000, 24915000), (28000000, 28070000),
          (50000000, 50100000), (69900000, 70100000), (144000000, 144100000), (432000000, 432100000)]
DIGI_KHZ = (1840, 3573, 3575, 5357, 7047, 7074, 10136, 10140, 14074, 14080, 18100, 18104, 21074, 21140, 24915,
            24919, 28074, 28180, 50313, 50318, 70154, 144174)
FM_SEG = [(29510000, 29700000), (70250000, 70500000), (144500000, 148000000), (420000000, 432000000),
          (432500000, 450000000)]
DIGI_WORDS = ("FT8", "FT4", "RTTY", "PSK", "PSK31", "JS8", "DIGI", "DATA", "SSTV", "OLIVIA", "CONTESTIA")


def _word(text, w):
    return re.search(rf"(?<![A-Za-z0-9]){w}(?![A-Za-z0-9])", text or "", re.I) is not None


def guess_mode(f, k):
    """The radio mode a tune to a spot at f with comment k sets: from the comment's word, else the band plan (CW
    segments, USB-D on the FT8/FT4 frequencies, FM above the narrow parts, LSB below 10 MHz, USB above)"""
    high = f >= 10000000
    if _word(k, "CW"):
        return 4
    if any(_word(k, w) for w in DIGI_WORDS):
        return 3
    if _word(k, "LSB"):
        return 0
    if _word(k, "USB"):
        return 2
    if _word(k, "SSB"):
        return 2 if high else 0
    if _word(k, "AM"):
        return 6
    if _word(k, "FM"):
        return 7
    if any(abs(f - x * 1000) <= 3000 for x in DIGI_KHZ):
        return 3
    if any(lo <= f < hi for lo, hi in CW_SEG) or 10100000 <= f <= 10150000:
        return 4
    if any(lo <= f <= hi for lo, hi in FM_SEG):
        return 7
    return 2 if high else 0


def _prefix_ok(p):
    return 1 <= len(p) <= 4 and p.isascii() and p.isalnum() and any(c.isalpha() for c in p)


def park_ref(w):
    """src/cluster/client.c park_ref: US-1234, K-12345 (not WWFF, a tower, a lighthouse, a lake, a castle)"""
    if "-" not in w or "/" in w:
        return False
    n = w.index("-")
    d = w[n + 1:]
    if not _prefix_ok(w[:n]) or (n >= 2 and w[n - 2:n] == "FF"):
        return False
    if not (4 <= len(d) <= 5 and d.isdigit()):
        return False
    if n == 4 and w[:2] == "LL" and w[2:4].isalpha():
        return False
    if n >= 3 and w[n - 1] == "R" and len(d) == 4:
        return False
    if n == 3 and w[:3].isalpha():
        return False
    if n <= 3 and len(d) == 5 and (d[0] == "0" or (n == 1 and w[0] == "I")):
        return False
    return True


def wwff_ref(w):
    """ONFF-0123, KFF-1234 (src/cluster/client.c wwff_ref)"""
    if "-" not in w or "/" in w:
        return False
    n = w.index("-")
    d = w[n + 1:]
    return n >= 3 and _prefix_ok(w[:n]) and w[n - 2:n] == "FF" and len(d) == 4 and d.isdigit()


def _cwords(k):
    return [w for w in re.split(r"[ ,;:()\[\]!?\t]+", (k or "").upper()) if w]


def is_pota(k):
    """A comment the activity filter counts as POTA (cluster_spot_activity: the word, or a park reference)"""
    return "POTA" in (k or "").upper() or any(park_ref(w) for w in _cwords(k))


def wwff_only(k):
    """A WWFF spot that is no POTA one (KFF-1234 alone)"""
    return any(wwff_ref(w) or w.lstrip("#") == "WWFF" for w in _cwords(k)) and not is_pota(k)


def glob(pat, s):
    """src/cluster/client.c glob_match: '*' any run, the rest itself, any case"""
    return re.fullmatch("".join(".*" if c == "*" else re.escape(c) for c in pat), s or "", re.I) is not None


def us_call(call):
    """A US call by its prefix (cty.dat's K: K, N, W, AA-AK; not KH, KL, KP and the like), its -2/-# left off"""
    c = (call or "").upper().split("-")[0]
    return re.match(r"^(?:[KNW](?![HLP]\d)|A[A-K])[A-Z]?\d", c) is not None


def _activator(x):
    w = (x.get("k") or "").upper().split()
    return bool(w) and w[0] in ("POTA", "WWBOTA", "HOTA", "LLOTA")


def spots(r, secs=15.0):
    """r's spot list as its remote gives it (newest first, the radio's own filters: remote_server.c panel_spots),
    asked for afresh: the panel subscription renewed sends the whole list again"""
    t0 = time.time()
    r.send("panel 0")
    r.send("panel 1")
    end = t0 + secs
    while time.time() < end:
        with r.lock:
            got = [x for at, x in list(r.lines) if at >= t0 and x.startswith("spots ")]
        if got:
            try:
                return json.loads(got[-1][6:])
            except ValueError:
                pass
        time.sleep(0.2)
    raise Refused(f"{r.name}: no spot list from the remote within {secs:.0f} s")


def spots_sent(r, t0, secs):
    """The first spot list r's remote sent of itself after t0 (the store changed), else Refused"""
    end = time.time() + secs
    while time.time() < end:
        with r.lock:
            got = [x for at, x in list(r.lines) if at >= t0 and x.startswith("spots ")]
        if got:
            return json.loads(got[0][6:])
        time.sleep(0.3)
    raise Refused(f"{r.name}: no new spot list within {secs:.0f} s")


def spots_until(r, check, secs, what, every=8.0):
    """r's spot list asked for until check(list) says nothing (None); the list. Refused with check's last word"""
    end = time.time() + secs
    while True:
        L = spots(r)
        bad = check(L)
        if bad is None:
            return L
        if time.time() > end:
            raise Refused(f"{r.name}: {what}: {bad}")
        time.sleep(every)


def cl_link(r):
    """/tmp/cluster_link (dialog_cluster.c link_write): state|host:port|the status line's words"""
    out = oa.ssh(r, f"cat {LINK_FILE} 2>/dev/null; true").strip()
    st, srv, text = (out.split("|", 2) + ["", ""])[:3]
    return {"state": st, "server": srv, "text": text}


def cl_link_wait(r, pred, secs, what):
    end = time.time() + secs
    st = {}
    while time.time() < end:
        st = cl_link(r)
        if pred(st):
            return st
        time.sleep(2)
    raise Refused(f"{r.name}: {what}: the cluster link says {st}")


def cl_state(r):
    return _web(r, "/api/cluster")[1]


def cl_filters(r, **kw):
    """The web page's Filters card saved (POST /api/cluster/filters, every field: what is not given is no filter),
    then the GUI's read of cluster.conf waited for"""
    body = {"modes": list(MODES4), "bands": [], "activity": [], "max_age": 0, "skip": "", "spotter_dxcc": ""}
    body.update(kw)
    _web(r, "/api/cluster/filters", "POST", body)
    time.sleep(2.5)                 # FAT's 2 s mtime: the GUI takes the change at its next look
    return body


def _common_spot(LA, LB, band, avoid=()):
    """Spots of band in both lists (the same call and frequency), each alone on its frequency; the X6100's if none
    is in both"""
    def alone(L):
        n = collections.Counter(x["f"] for x in L)
        return [x for x in L if band_of(x["f"]) == band and n[x["f"]] == 1 and not x.get("al")
                and x["f"] not in avoid]
    b_keys = {(x["c"], x["f"]) for x in alone(LB)}
    both = [x for x in alone(LA) if (x["c"], x["f"]) in b_keys]
    return sorted(both or alone(LA), key=lambda x: x["f"])


def _busiest_band(L, bands=HF, least=3):
    c = collections.Counter(band_of(x["f"]) for x in L if band_of(x["f"]) in bands)
    if not c or c.most_common(1)[0][1] < least:
        raise Refused(f"no band with {least} spots or more in the list ({dict(c)})")
    return c.most_common(1)[0][0]


def _tuned_msg(r, t0, secs=4.0):
    """The cluster's tune message since t0 (dialog_cluster_tune_spot: 'CALL 14.074.0'): (call, Hz to 100 Hz, text)"""
    t = oa.wait_msg(r, t0, r"^\S+ \d+\.\d{3}\.\d", secs)
    m = re.match(r"^(\S+) (\d+)\.(\d{3})\.(\d)", t)
    return m.group(1), int(m.group(2)) * 1000000 + int(m.group(3)) * 1000 + int(m.group(4)) * 100, t


def _spot_of(L, call, f100):
    got = [x for x in L if x["c"].upper() == call.upper() and abs(x["f"] - f100) < 100]
    return got[0] if got else None


SPOT_MAX = 80      # remote_server.c SPOT_MAX: the remote sends the newest 80 spots, the app lists its whole store (300)


def _whole_list(r, bands, least=6):
    """The web filters (cl_filters) narrowed to bands, and to a max age while 75 spots or more still pass, so the
    remote's list (the newest 80 only) holds every spot the app lists. {spots, max_age, whole}: whole False when even
    a max age of 3 min leaves too many (or too few on the bands); the caller's checks then allow for spots the remote
    did not send"""
    nums = [band_num(b) for b in bands]
    cl_filters(r, bands=nums)
    L, age = spots(r), 0
    for _ in range(5):
        if len(L) < SPOT_MAX - 5:
            break
        ages = sorted(x["a"] for x in L if x["a"] < 1435)
        nxt = ages[len(ages) * 3 // 4] if ages else 0       # about 60 of these within it
        if age:
            nxt = min(nxt, age - 1)
        if nxt < 3:
            break
        age = nxt
        cl_filters(r, bands=nums, max_age=age)
        L = spots(r)
    on = sum(1 for x in L if band_of(x["f"]) in bands)
    return {"spots": len(L), "max_age": age, "whole": len(L) < SPOT_MAX - 5 and on >= least}


def _check_tuned(r, L, t0, what, capped_ok=False):
    """r tuned to a spot by the cluster (its message since t0): the dial on the spot's frequency, the mode by the
    rule (guess_mode); the spot. capped_ok: a spot in neither list while the remote's list is full (SPOT_MAX, an
    older spot the app lists from its store) is judged by the dial alone, its comment unknown ('k' None)"""
    call, f100, said = _tuned_msg(r, t0)
    L2 = []
    x = _spot_of(L, call, f100)
    if not x:
        L2 = spots(r)
        x = _spot_of(L2, call, f100)
    if not x and capped_ok and min(len(L), len(L2)) >= SPOT_MAX:
        r.wait(f"{what}: the dial on {f100} (to 100 Hz)", lambda: abs(int(r.state.get("freq", 0)) - f100) < 100, 4)
        return {"c": call, "f": int(r.state.get("freq", 0)), "k": None, "m": "", "a": None, "older": True}
    if not x:
        raise Refused(f"{r.name}: {what}: it said {said!r}, no such spot in its list")
    want_mode = guess_mode(x["f"], x["k"])
    r.wait(f"{what}: the dial on {x['f']}", lambda: int(r.state.get("freq", 0)) == x["f"], 4)
    r.wait(f"{what}: mode {want_mode} for {x['k']!r}", lambda: int(r.state.get("mode", -1)) == want_mode, 4)
    return x


# ---- inet-cluster-login: the login, the latest spots, their age, the activators' services ----

def t_cluster_login(o):
    """Both radios logged in to their cluster node (/tmp/cluster_link 'Logged in as ...'), their spot lists none
    older than 60 minutes; the link off and on from the web page (POST /api/cluster/link, the login kept): logged in
    again within 2 minutes and a new list (the session's sh/dx, the latest 50) sent within a minute of it, none older
    than 60; within 2 minutes the activator spots of pota.app, wwbota.org, cqhota.app or llota.app among them (their
    comments begin POTA, WWBOTA, HOTA or LLOTA). cluster.conf put back as found"""
    _net("the DX cluster's login and the activator services (pota.app, wwbota.org, cqhota.app, llota.app)")
    res = {}
    try:
        with o.step("both logged in to their node, the list none older than 60 min") as s:
            def now(n, r):
                st = cl_link(r)
                if st["state"] != "connected" or not st["text"].startswith("Logged in"):
                    raise Refused(f"{n}: the cluster link says {st}")
                L = spots(r)
                old = [x for x in L if x["a"] > 60]
                if not L:
                    raise Refused(f"{n}: {st['text']}, no spot in its list")
                if old:
                    raise Refused(f"{n}: {len(old)} spots older than 60 min, e.g. {old[0]}")
                return {"link": st["text"], "server": st["server"], "spots": len(L)}
            res["now"] = oa.each(o, now, wait=60)
            s.confirm(str(res["now"]))
        with kept_each(o, CONF):
            with o.step("the link off on both (web), then on: logged in again within 2 min, a new list within 1 min "
                        "of it, none older than 60 min") as s:
                def relog(n, r):
                    login = cl_state(r).get("login", "")
                    _web(r, "/api/cluster/link", "POST", {"enabled": False, "login": login})
                    cl_link_wait(r, lambda st: st["state"] == "off", 20, "the link off")
                    _web(r, "/api/cluster/link", "POST", {"enabled": True, "login": login})
                    t_on = time.time()
                    st = cl_link_wait(r, lambda st: st["state"] == "connected" and st["text"].startswith("Logged in"),
                                      120, "logged in again")
                    t_in = time.time()
                    L = spots_sent(r, t_in - 2, 60)
                    old = [x for x in L if x["a"] > 60]
                    if not L:
                        raise Refused(f"{n}: an empty list after {st['text']!r}")
                    if old:
                        raise Refused(f"{n}: after the login {len(old)} spots older than 60 min, e.g. {old[0]}")
                    return {"login_s": round(t_in - t_on, 1), "list_s": round(time.time() - t_in, 1),
                            "spots": len(L)}
                res["relog"] = oa.each(o, relog, wait=240)
                s.confirm(str(res["relog"]))
        with o.step("activator spots (POTA, WWBOTA, HOTA, LLOTA) in both lists within 2 min") as s:
            def act(n, r):
                L = spots_until(r, lambda L: None if any(_activator(x) for x in L)
                                else f"none of its {len(L)} spots is an activator service's", 130, "activator spots")
                return sorted({x["k"].split()[0].upper() for x in L if _activator(x)})
            res["activators"] = oa.each(o, act, wait=170)
            s.confirm(str(res["activators"]))
        return True, (f"logged in, the latest spots none older than 60 min, again after the link went off and on "
                      f"({res['relog']}); activator spots: {res['activators']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-cluster-filters: modes, bands, activity, age, skipped spotters (web), one mode always on ----

def t_cluster_filters(o):
    """On each radio, its list's busiest mode and HF band set as the only ones (POST /api/cluster/filters): cluster.conf
    has filter_modes and filter_bands, the remote's list holds only that mode on that band (alerts aside); no mode at
    all refused ('Select at least one mode', cluster.conf unchanged); activity POTA alone: every spot's comment has
    POTA or a park reference and the WWFF-only spots seen before are gone; max age 5 and spotters '*-#' skipped: none
    older than 5 minutes, no skimmer. cluster.conf put back byte for byte"""
    _net("the DX cluster's spots, filtered through the web page")
    ctx, res = {}, {}
    try:
        with kept_each(o, CONF):
            with o.step("each radio's busiest mode and HF band alone: cluster.conf, and the list only that") as s:
                def mode_band(n, r):
                    L0 = spots(r)
                    pairs = collections.Counter((x["m"], band_of(x["f"])) for x in L0 if not x.get("al")
                                                and x["m"] in ("CW", "SSB", "DIG") and band_of(x["f"]) in HF)
                    if not pairs:
                        raise Refused(f"{n}: no CW, SSB or DIG spot on HF in its list ({len(L0)} spots)")
                    (m, b), cnt = pairs.most_common(1)[0]
                    ctx[n] = {"L0": L0}
                    cl_filters(r, modes=[m], bands=[band_num(b)])
                    conf = oa.ssh(r, f"cat {CONF}")
                    if f"filter_modes={m}" not in conf or not re.search(rf"^filter_bands={band_num(b)}$", conf, re.M):
                        raise Refused(f"{n}: cluster.conf after the save: {[x for x in conf.splitlines() if 'filter' in x]}")

                    def only(L):
                        bad = [x for x in L if not x.get("al") and (x["m"] != m or band_of(x["f"]) != b)]
                        return (f"{len(bad)} other spots, e.g. {bad[0]}" if bad else
                                "an empty list" if not L else None)
                    L = spots_until(r, only, 45, f"only {m} on {b}")
                    return {"only": f"{m} {b}", "spots": len(L), "of": len(L0)}
                res["mode_band"] = oa.each(o, mode_band, wait=90)
                s.confirm(str(res["mode_band"]))
            with o.step("no mode at all: refused with its reason, cluster.conf unchanged") as s:
                def none(n, r):
                    h0 = oa.ssh(r, f"md5sum {CONF}").split()[0]
                    st, d = _web(r, "/api/cluster/filters", "POST", {"modes": []}, want=None)
                    if st != 400 or "at least one mode" not in str(d):
                        raise Refused(f"{n}: no mode: {st} {d}")
                    if oa.ssh(r, f"md5sum {CONF}").split()[0] != h0:
                        raise Refused(f"{n}: cluster.conf changed by the refused save")
                    return d.get("msg") if isinstance(d, dict) else d
                res["no_mode"] = oa.each(o, none)
                s.confirm(str(res["no_mode"]))
            with o.step("activity POTA alone: every spot POTA (the word or a park), the WWFF-only spots gone") as s:
                def pota(n, r):
                    cl_filters(r, activity=["POTA"])

                    def check(L):
                        bad = [x for x in L if not x.get("al") and not is_pota(x["k"])]
                        return (f"{len(bad)} spots no POTA one, e.g. {bad[0]}" if bad else
                                "no POTA spot listed" if not L else None)
                    L = spots_until(r, check, 90, "POTA alone")
                    ww = [x for x in ctx[n]["L0"] if wwff_only(x["k"])]
                    kept = [x for x in ww if any(y["c"] == x["c"] and y["f"] == x["f"] for y in L)]
                    if kept:
                        raise Refused(f"{n}: a WWFF-only spot still listed: {kept[0]}")
                    return {"pota": len(L), "wwff_only_before": len(ww)}
                res["pota"] = oa.each(o, pota, wait=120)
                s.confirm(str(res["pota"]))
            with o.step("max age 5 min, spotters '*-#' skipped: none older, no skimmer") as s:
                def young(n, r):
                    cl_filters(r, max_age=5, skip="*-#")
                    conf = oa.ssh(r, f"cat {CONF}")
                    if "max_age=5" not in conf or "skip_spotters=*-#" not in conf:
                        raise Refused(f"{n}: cluster.conf: {[x for x in conf.splitlines() if 'age' in x or 'skip' in x]}")

                    def check(L):
                        bad = [x for x in L if not x.get("al") and (5 < x["a"] < 1435 or glob("*-#", x["s"]))]
                        return f"{len(bad)} spots older or skimmers', e.g. {bad[0]}" if bad else None
                    L = spots_until(r, check, 30, "max age 5, no skimmer")
                    was = [x for x in ctx[n]["L0"] if 5 < x["a"] < 1435 or glob("*-#", x["s"])]
                    return {"spots": len(L), "old_or_skimmer_before": len(was)}
                res["age_skip"] = oa.each(o, young, wait=60)
                s.confirm(str(res["age_skip"]))
        return True, (f"filters on both: {res['mode_band']}; no mode refused; POTA alone {res['pota']}; age 5 and "
                      f"skimmers skipped {res['age_skip']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-cluster-heard-in: spots heard in the US only, an alert from elsewhere passing, the list refetched ----

def t_cluster_heard_in(o):
    """On each radio an alert for a DX call its list has from a spotter outside the US (POST /api/cluster/alerts),
    then Heard in 'K' (the web Filters card): within 90 s the list refetched, every spot's spotter a US call (POTA and
    the other activators' too), the alert's spot still there with al set. cluster.conf put back"""
    _net("the DX cluster's spots, Heard in through the web page")
    ctx, res = {}, {}
    try:
        with kept_each(o, CONF):
            with o.step("each list as it is; an alert for a DX call spotted outside the US") as s:
                def pick(n, r):
                    L = spots(r)
                    other = [x for x in L if x.get("s") and not us_call(x["s"]) and not x.get("al")
                             and re.fullmatch(r"[A-Z0-9/]{3,15}", x["c"].upper())]
                    a = other[0]["c"].upper() if other else None
                    if a:
                        _web(r, "/api/cluster/alerts", "POST", {"pattern": a, "bands": [], "mode": ""})
                    ctx[n] = {"alert": a}
                    return {"spots": len(L), "heard_in_us": sum(us_call(x.get("s")) for x in L), "alert": a}
                res["before"] = oa.each(o, pick)
                s.confirm(str(res["before"]))
            with o.step("Heard in K: the list refetched, every spotter a US call, the alert's spot with al") as s:
                def heard(n, r):
                    f = cl_state(r)["filters"]
                    cl_filters(r, modes=f.get("modes") or MODES4, spotter_dxcc="K")
                    conf = oa.ssh(r, f"cat {CONF}")
                    if "filter_spotter_dxcc=K" not in conf:
                        raise Refused(f"{n}: cluster.conf has no filter_spotter_dxcc=K")
                    a = ctx[n]["alert"]

                    def check(L):
                        bad = [x for x in L if not x.get("al") and not us_call(x.get("s"))]
                        if bad:
                            return f"{len(bad)} spots heard outside the US, e.g. {bad[0]}"
                        if len([x for x in L if not x.get("al")]) < 3:
                            return f"{len(L)} spots only (the refetch)"
                        if a and not any(x["c"].upper() == a and x.get("al") for x in L):
                            return f"the alert {a}'s spot not listed with al"
                        return None
                    L = spots_until(r, check, 90, "heard in K")
                    return {"spots": len(L), "alert": a}
                res["heard_in"] = oa.each(o, heard, wait=130)
                s.confirm(str(res["heard_in"]))
        return True, f"Heard in K on both: {res['heard_in']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-cluster-app: the band list round the VFO, the selection, MFK and Tune, the Mode view ----

MODE_VIEW = ["All", "CW", "SSB", "DIG"]


def t_cluster_app(o):
    """The Cluster app (113) on both, on the busiest HF band, Band/current and Order/Freq: the dial on a spot S1 (in
    both lists): the window lists it beside the VFO row, and Tune tunes S1 (the selection follows the VFO to the
    nearest spot); the dial on S2: Tune tunes S2; MFK +2 browses up the list, its press tunes that spot (its message,
    the dial on its frequency, the mode by the rule: the comment's word, else the band plan); Mode steps All > CW > SSB
    > DIG > All, the header's 'CW only - N/M' against the list's spots of that mode on the band. The remote sends the
    newest 80 spots only while the app lists its whole store: the web filters narrowed to that band (and a max age)
    first so the remote's list has every spot the app lists (_whole_list); cluster.conf put back. Each radio's own
    tune declared apart; both alike again after"""
    _net("the DX cluster's spots in the Cluster app")
    res = {}
    try:
        with kept_each(o, CONF), cfg_each(o, {"cluster_all_bands": 0, "cluster_order": 0}):
            with o.step("the busiest HF band alone (web filters), two spots alone on their frequencies in both "
                        "lists") as s:
                band = _busiest_band(spots(o.r[H.A]))
                res["narrow"] = oa.each(o, lambda n, r: _whole_list(r, [band]), wait=120)
                LA, LB = spots(o.r[H.A]), spots(o.r[H.B])
                cand = _common_spot(LA, LB, band)
                age = max(v["max_age"] for v in res["narrow"].values())
                if age:                     # none about to age out of the filter during the test
                    cand = [x for x in cand if x["a"] <= age - 3] or cand
                if len(cand) < 2:
                    raise Refused(f"fewer than two spots alone on their frequencies on {band}")
                s1 = cand[len(cand) // 2]
                s2 = next((x for x in cand if abs(x["f"] - s1["f"]) >= 5000), None) or cand[0]
                res.update(band=band, s1=s1, s2=s2)
                s.confirm(f"{band}: {res['narrow']}; S1 {s1['c']} {s1['f']}, S2 {s2['c']} {s2['f']}")
            with o.step("the app open on both, the dial on S1: S1 beside the VFO row; Tune tunes S1") as s:
                oa.open_both(o, 113, "Cluster", s1["f"], 2)
                time.sleep(1.5)

                def on_s1(n, r):
                    p, txt = _text(o, r, "cluster app s1", box=oa.WINDOW_BOX)
                    if not oa.ocr_alike(txt, s1["c"]):     # S1 is the chosen row, amber: read line by line
                        txt += "\n" + oa.ocr_bars(p, LIST_ROWS_BOX)
                    if not oa.ocr_has(txt, "VFO") or not oa.ocr_alike(txt, s1["c"]):
                        raise Refused(f"{n}: the list without the VFO row or {s1['c']} ({' '.join(txt.split())[:160]!r})")
                    fresh = [x["c"] for x in spots(r) if band_of(x["f"]) == band and x["a"] <= 1
                             and re.search(re.escape(x["c"].upper()) + r"\s?\*", txt.upper())]
                    t0 = time.time()
                    oa.press_label(r, r"^Tune$", CL_NAMES)
                    x = _check_tuned(r, [s1], t0, "Tune on S1")
                    if _spot_of(spots(r), s1["c"], s1["f"]) and (x["c"], x["f"]) != (s1["c"], s1["f"]):
                        raise Refused(f"{n}: the dial on {s1['c']} {s1['f']}, Tune tuned {x['c']} {x['f']}")
                    return {"tuned": x["c"], "fresh_marked": fresh}
                with _apart("inet-cluster-app: each radio tunes the spot its own list selects"):
                    res["s1_tune"] = oa.each(o, on_s1, wait=60)
                    oa.align(o, s1["f"], 2)
                s.confirm(str(res["s1_tune"]))
            with o.step("the dial on S2: the selection follows, Tune tunes S2") as s:
                o.both({"freq": s2["f"], "mode": 2})
                time.sleep(1.0)

                def on_s2(n, r):
                    t0 = time.time()
                    oa.press_label(r, r"^Tune$", CL_NAMES)
                    x = _check_tuned(r, [s2], t0, "Tune on S2")
                    if _spot_of(spots(r), s2["c"], s2["f"]) and (x["c"], x["f"]) != (s2["c"], s2["f"]):
                        raise Refused(f"{n}: the dial on {s2['c']} {s2['f']}, Tune tuned {x['c']} {x['f']}")
                    return x["c"]
                with _apart("inet-cluster-app: each radio tunes the spot its own list selects"):
                    res["s2_tune"] = oa.each(o, on_s2, wait=40)
                    oa.align(o, s2["f"], 2)
                s.confirm(str(res["s2_tune"]))
            with o.step("MFK +2 browses up the list (the VFO not followed), its press tunes that spot, the mode by "
                        "the rule") as s:
                def second_up(L):
                    """The spot two up from S2 in L's band sorted by frequency (the app's view), None when L is
                    not whole (SPOT_MAX) or S2 is not in it"""
                    view = sorted([y for y in L if band_of(y["f"]) == band], key=lambda y: y["f"])
                    keys = [(y["c"], y["f"]) for y in view]
                    if len(L) >= SPOT_MAX or (s2["c"], s2["f"]) not in keys:
                        return None
                    return view[min(keys.index((s2["c"], s2["f"])) + 2, len(view) - 1)]

                def browse(n, r):
                    L = spots(r)
                    oa.turn(r, "mfk", 2, CL_NAMES, rest=0.8)
                    t0 = time.time()
                    oa.press(r, "MFK", CL_NAMES, rest=0.3)
                    x = _check_tuned(r, L, t0, "MFK +2 and its press", capped_ok=True)
                    if band_of(x["f"]) != band or x["f"] < s2["f"] or (x["f"] == s2["f"] and x["c"] == s2["c"]):
                        raise Refused(f"{n}: MFK +2 from {s2['c']} {s2['f']} tuned {x['c']} {x['f']}: not up the list")
                    # by frequency: spots on one frequency sort either way in the app (qsort); a spot that came in
                    # between the list and the press: the list asked again
                    want = second_up(L)
                    if want and x["f"] != want["f"]:
                        want2 = second_up(spots(r))
                        if not want2 or x["f"] != want2["f"]:
                            raise Refused(f"{n}: MFK +2 from {s2['c']} tuned {x['c']} {x['f']}, the list's second up "
                                          f"is {want['c']} {want['f']}")
                    return {"tuned": f"{x['c']} {x['f']}", "mode": r.state.get("mode"),
                            "comment": x["k"] if x["k"] is not None else "(older than the remote's 80: mode not judged)",
                            "exact": bool(want)}
                with _apart("inet-cluster-app: MFK +2 tunes the spot of each radio's own list"):
                    res["mfk"] = oa.each(o, browse, wait=40)
                    oa.align(o, s2["f"], 2)
                s.confirm(str(res["mfk"]))
            with o.step("Mode All > CW > SSB > DIG > All: the header's count of each against the list") as s:
                def view(n, r):
                    out = {}
                    k = oa.fkey_of(r, r"^Mode")
                    if not k:
                        raise Refused(f"{n}: no Mode button on the Cluster app's page")
                    for want in MODE_VIEW[1:] + MODE_VIEW[:1]:
                        oa.press(r, k, CL_NAMES, rest=1.0)
                        lbl = oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])
                        if not re.search(rf"Mode / {want}$", lbl):
                            raise Refused(f"{n}: Mode reads {lbl!r}, not {want}")
                        if want == "All":
                            continue
                        L = spots(r)
                        n_list = sum(1 for x in L if band_of(x["f"]) == band and x["m"] == want)
                        p, txt = _text(o, r, f"cluster mode {want}")
                        head = oa.ocr(p, box=LIST_HEAD_BOX, psm=7)      # the header line alone, read first (the
                        txt = head + "\n" + txt                         # whole screen's read 44/98 as 44/968)
                        # the mode's letters as the font reads them (SSB read '5B6', 11-29)
                        alike = {"S": "S5$8", "B": "B86", "I": "I1l|", "G": "G6", "D": "D0O", "C": "C", "W": "W"}
                        word = "".join(f"[{re.escape(alike.get(ch, ch))}]" for ch in want.upper())
                        # the mode word as the font reads it; else the header line's one "... only - N/M" (the F key
                        # already said which mode: CW read '@W', 11-29)
                        # the header read three ways (its digits misread now and then: 18/126 read 186/126, 11-29);
                        # the first reading that fits passes, a real mismatch fails them all
                        reads = [txt, oa.ocr(p, box=LIST_HEAD_BOX, psm=7, scale=4),
                                 oa.ocr(p, box=LIST_HEAD_BOX, psm=7, stretch=True)]
                        got = []
                        for t in reads:
                            for m in list(re.finditer(rf"{word}\s*only\s*-\s*(\d+)\s*/\s*(\d+)", t, re.I)) or \
                                    list(re.finditer(r"only\s*-\s*(\d+)\s*/\s*(\d+)", t, re.I)):
                                got.append((int(m.group(1)), int(m.group(2))))
                        if not got:
                            raise Refused(f"{n}: no '{want} only - N/M' in the header ({' '.join(txt.split())[:160]!r})")
                        fits = [(a, b) for a, b in got if a <= b and (len(L) >= 80 or abs(a - n_list) <= 3)]
                        if not fits:
                            raise Refused(f"{n}: {want} only shows {got[:4]} (N/M as read), the list has {n_list} "
                                          f"{want} spots on {band}")
                        shown, scope = fits[0]
                        out[want] = f"{shown}/{scope} (list {n_list})"
                    return out
                res["mode_view"] = oa.each(o, view, wait=90)
                s.confirm(str(res["mode_view"]))
        return True, (f"Cluster app on {res['band']}: Tune {res['s1_tune']}, {res['s2_tune']}; MFK +2 {res['mfk']}; "
                      f"Mode {res['mode_view']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-cluster-vhf: 4 m / 2 m / 70 cm spots, no transverter: refused; through one: tuned ----

def _xvtr_for(f):
    """A receive-only transverter for the test taking f in on a 28-30 MHz IF, 0.1 W at most there"""
    lo = (f - 1000000) // 100000 * 100000
    return {"transverter_1_from": lo, "transverter_1_to": lo + 2000000, "transverter_1_shift": lo - 28000000,
            "transverter_1_pwr_max": 0.1}


def t_cluster_vhf(o):
    """A 4 m, 2 m or 70 cm spot listed (Band / All, Order / Freq, the web's band filter 4 m, 2 m and 70 cm alone for
    the test: the remote sends its newest 80 spots only, the app lists its whole store, so with every band listed the
    app's last row was a 70 cm spot the remote had not sent) on each radio: the Cluster app's MFK to the list's end and
    its press: 'No transverter: ...' (the X6200 'No transverter/WR12: ...'), the dial left where it was; with a
    transverter set for its band (cfg, receive only, 0.1 W at most, put back): the same press tunes the spot. Off the
    transverter's band on both before it goes. cluster.conf put back"""
    _net("the DX cluster's VHF spots in the Cluster app")
    res = {}
    names = CL_NAMES
    try:
        with kept_each(o, CONF), cfg_each(o, {"cluster_all_bands": 1, "cluster_order": 0}):
            with o.step("the band filter 4 m/2 m/70 cm; a spot of them in each list within 3 min") as s:
                def vhf(n, r):
                    cl_filters(r, bands=[band_num(b) for b in VHF])
                    L = spots_until(r, lambda L: None if any(band_of(x["f"]) in VHF for x in L)
                                    else f"no 4 m/2 m/70 cm spot among {len(L)} (the cluster's traffic)", 180,
                                    "a VHF spot", every=15)
                    if len(L) >= SPOT_MAX:
                        o.st.ev(f"{n}: {len(L)} spots on 4 m/2 m/70 cm: the app may list one above the remote's", "bad")
                    return max((x for x in L if band_of(x["f"]) in VHF), key=lambda x: x["f"])
                top = oa.each(o, vhf, wait=220)
                res["spot"] = {n: f"{x['c']} {x['f']}" for n, x in top.items()}
                s.confirm(str(res["spot"]))
            with o.step("the app, MFK to the list's end (the VHF spot) and its press: 'No transverter', the dial "
                        "kept") as s:
                o.both({"freq": 50150000, "mode": 2})
                oa.open_both(o, 113, "Cluster", 50150000, 2)

                def refuse(n, r):
                    f0 = int(r.state.get("freq", 0))
                    above = sum(1 for x in spots(r) if x["f"] > top[n]["f"])     # a newer spot or an alert above it
                    oa.turn(r, "mfk", 300, names, rest=1.0)
                    if above:
                        oa.turn(r, "mfk", -above, names, rest=1.0)
                    t0 = time.time()
                    oa.press(r, "MFK", names, rest=1.5)
                    said = oa.wait_msg(r, t0, r"No transverter", 4)
                    want = r"No transverter/WR12: \d+\.\d{3}" if "6200" in n else r"No transverter: \d+\.\d{3} MHz"
                    if not re.search(want, said):
                        raise Refused(f"{n}: said {said!r}, not like {want!r}")
                    if int(r.state.get("freq", 0)) != f0:
                        raise Refused(f"{n}: the dial moved to {r.state.get('freq')} on the refusal")
                    m = re.search(r"(\d+)\.(\d{3})", said)
                    khz = int(m.group(1)) * 1000 + int(m.group(2))
                    if khz != top[n]["f"] // 1000:
                        raise Refused(f"{n}: the press refused {said!r}, not the spot {top[n]['c']} {top[n]['f']}")
                    return {"said": said, "khz": khz}
                res["refused"] = oa.each(o, refuse, wait=40)
                s.confirm(str(res["refused"]))
            with o.step("a transverter for its band on each: the press tunes the spot") as s:
                xv = {n: _xvtr_for(top[n]["f"]) for n in o.r}
                with contextlib.ExitStack() as st:
                    for n, r in o.r.items():
                        st.enter_context(oa.cfg_kept(r, xv[n]))

                    def tune(n, r):
                        x = top[n]
                        t0 = time.time()
                        oa.press(r, "MFK", names, rest=1.0)
                        said = oa.wait_msg(r, t0, re.escape(x["c"]) + r" \d+\.\d{3}\.\d", 4)
                        r.wait(f"the dial on {x['f']}", lambda: int(r.state.get("freq", 0)) == x["f"], 5)
                        return {"said": said, "xvtr": xv[n]}
                    try:
                        with _apart("inet-cluster-vhf: each radio tunes its own VHF spot through its transverter"):
                            res["tuned"] = oa.each(o, tune, wait=40)
                            o.both({"freq": 14200000, "mode": 2})   # off the transverter's band before it goes
                    finally:
                        try:
                            o.both({"freq": 14200000, "mode": 2})
                        except Refused:
                            pass
                s.confirm(str(res["tuned"]))
        return True, f"VHF spots: refused without a transverter {res['refused']}, tuned through one {res['tuned']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-cluster-alerts: alerts marked, the popup, MFK tunes it ----

ALERT_BOX = (110, 305, 560, 410)        # dialog_cluster.c alert_show: 420 x 78 at (120, 318), landscape px


def t_cluster_alerts(o):
    """On each radio (classic screen) the popup on and an alert for its list's busiest call prefix (POST
    /api/cluster/alerts 'K*' or the like): the list's spots of that prefix carry al; a new matching spot (5 minutes
    old at most) writes /tmp/cluster_alerts_seen and pops up 'CLUSTER ALERT' on the main screen, a picture taken at
    once; MFK pressed during it tunes that spot's frequency; the Cluster app marks the alert's rows ALERT. cluster.conf
    put back"""
    _net("the DX cluster's spots, alerts set through the web page")
    res = {}
    try:
        with kept_each(o, CONF):
            with o.step("the popup on, an alert for each list's busiest prefix: its spots with al") as s:
                def setup(n, r):
                    import orch_cable as oc
                    oc.classic(r)
                    L = spots(r)
                    c = collections.Counter(x["c"][0].upper() for x in L if x["c"] and x["a"] <= 10
                                            and x["c"][0].isalpha())
                    pat = (c.most_common(1)[0][0] if c else "K") + "*"
                    _web(r, "/api/cluster/alert-options", "POST", {"popup": True, "beep": False})
                    _web(r, "/api/cluster/alerts", "POST", {"pattern": pat, "bands": [], "mode": ""})
                    time.sleep(2.5)
                    L = spots(r)
                    hits = [x for x in L if glob(pat, x["c"])]
                    bad = [x for x in hits if not x.get("al")]
                    if bad:
                        raise Refused(f"{n}: {len(bad)} of {len(hits)} {pat} spots without al, e.g. {bad[0]}")
                    return {"pattern": pat, "hits": len(hits),
                            "seen": oa.ssh(r, f"cat {SEEN_FILE} 2>/dev/null; true").strip()}
                res["setup"] = oa.each(o, setup, wait=60)
                s.confirm(str({n: (v["pattern"], v["hits"]) for n, v in res["setup"].items()}))
            with o.step("a new matching spot: the popup 'CLUSTER ALERT' at once, MFK during it tunes the spot") as s:
                def popup(n, r):
                    pat, before = res["setup"][n]["pattern"], res["setup"][n]["seen"]
                    end = time.time() + 240
                    line = None
                    while time.time() < end:
                        seen = oa.ssh(r, f"cat {SEEN_FILE} 2>/dev/null; true")
                        mine = [x for x in seen.splitlines() if x.startswith(pat + "|")]
                        if mine and mine[0] not in before:
                            line = mine[0]
                            break
                        time.sleep(1.5)
                    if not line:
                        raise Refused(f"{n}: no new {pat} spot in 4 min (the cluster's traffic)")
                    hz = int(line.split("|")[1])
                    p = oa.shot(o, r, "cluster alert popup")
                    _keys(r, "MFK")                     # within the popup's 10 s: the picture is read after
                    txt = oa.ocr(p, box=ALERT_BOX, psm=6) + oa.ocr(p, box=ALERT_BOX, psm=11)
                    if not oa.ocr_has(txt, "CLUSTER ALERT"):
                        raise Refused(f"{n}: the seen file says {line!r}, no popup on the screen "
                                      f"({' '.join(txt.split())[:100]!r})")
                    r.wait(f"the dial on the alert's {hz}", lambda: int(r.state.get("freq", 0)) == hz, 4)
                    return {"seen": line, "popup": " ".join(txt.split())[:80]}
                with _apart("inet-cluster-alerts: each radio tunes its own alert's spot"):
                    res["popup"] = oa.each(o, popup, wait=300)
                    oa.align(o)
                s.confirm(str(res["popup"]))
            with o.step("the Cluster app (all bands) marks the alert's rows ALERT") as s:
                with cfg_each(o, {"cluster_all_bands": 1}):
                    oa.open_both(o, 113, "Cluster")
                    time.sleep(1.5)
                    got = {n: oa.ocr_has(_text(o, r, "cluster alert rows", box=oa.WINDOW_BOX)[1], "ALERT")
                           for n, r in o.r.items()}
                    if not all(got.values()):
                        raise Refused(f"no ALERT row in the app: {got}")
                s.confirm(str(got))
        return True, f"alerts: {res['popup']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-cluster-waterfall: the spots' callsigns over the waterfall (web Display), the tuning snap ----

def t_cluster_waterfall(o):
    """Classic screen, the cluster column off: Cluster spots on the waterfall on from the web Display page (POST
    /api/display cluster_spots_wf 1, read back): callsigns of the spots within 10 kHz of the dial read over the
    waterfall; off: gone. Spot snap hold 3, USB-D (no snap in CW), 100 Hz steps: the main knob a detent at a time up
    across a spot stops on its frequency for 3 more detents, then goes on; with the spots off it does not stop. Spot
    snap speed set and read back. Every setting and the step put back"""
    _net("the DX cluster's spots on the waterfall")
    import orch_cable as oc
    res = {}
    wf0 = {n: oa.cfg(r, "cluster_spots_wf") for n, r in o.r.items()}
    step0 = {n: r.state.get("step") for n, r in o.r.items()}

    def wf(on):
        for n, r in o.r.items():
            _web(r, "/api/display", "POST", {"name": "cluster_spots_wf", "val": int(on)})
            oa.wait_cfg(r, "the spots on the waterfall", lambda v: str(v) == str(int(on)), "cluster_spots_wf")
        time.sleep(2.0)
    try:
        with cfg_each(o, {"cluster_column": 0, "spot_snap_hold": 3}):
            with o.step("both on the classic screen; a spot alone in both lists, the dial 5 kHz off it") as s:
                for r in o.r.values():
                    oc.classic(r)
                LA, LB = spots(o.r[H.A]), spots(o.r[H.B])
                band = _busiest_band(LA)
                every = [x["f"] for x in LA + LB]
                cand = [x for x in _common_spot(LA, LB, band)
                        if not any(x["f"] - 1500 <= f < x["f"] for f in every)
                        and not any(abs(f - (x["f"] + 5000)) <= 3000 for f in every)]
                if not cand:
                    raise Refused(f"no spot on {band} alone 1.5 kHz below it and 5 kHz off the others")
                sp = cand[len(cand) // 2]
                dial = sp["f"] + 5000
                o.both({"freq": dial, "mode": 3})
                res.update(band=band, spot=f"{sp['c']} {sp['f']}", dial=dial)
                s.confirm(str(res))
            with o.step("the spots on the waterfall on (web Display): calls within 10 kHz read on the screen; off: "
                        "gone") as s:
                wf(True)
                near = {n: sorted({x["c"] for x in spots(r) if abs(x["f"] - dial) <= 10000 and x["c"]})
                        for n, r in o.r.items()}
                on = {}
                for n, r in o.r.items():
                    txt = _text(o, r, "spots on the waterfall")[1]
                    on[n] = [c for c in near[n] if oa.ocr_has(txt, c)]
                    if not on[n]:
                        raise Refused(f"{n}: none of {near[n]} read on the screen with the spots on")
                wf(False)
                for n, r in o.r.items():
                    txt = _text(o, r, "spots off the waterfall")[1]
                    still = [c for c in on[n] if oa.ocr_has(txt, c)]
                    if still:
                        raise Refused(f"{n}: {still} still on the screen with the spots off")
                res["calls"] = on
                s.confirm(str(on))
            with o.step("spot snap hold 3: a detent at a time up across the spot, 3 more detents on it, then on; the "
                        "spots off: no stop") as s:
                def walk(n, r, spot_f):
                    start = (spot_f - 1000) // 100 * 100
                    bench.ensure(r, {"freq": start})
                    seen, d = [], 1
                    r.take_control()
                    r.send("knob main 1")
                    time.sleep(0.4)
                    if int(r.state.get("freq", 0)) < start:     # the knob's sign the other way
                        d = -1
                        start = (spot_f + 1100) // 100 * 100
                        bench.ensure(r, {"freq": start})
                    for _ in range(22):
                        r.send(f"knob main {d}")
                        time.sleep(0.4)
                        seen.append(int(r.state.get("freq", 0)))
                    return seen

                def snap(n, r):
                    r.send("set step 100")
                    r.wait("100 Hz steps", lambda: int(r.state.get("step") or 0) == 100, 4)
                    seq = walk(n, r, sp["f"])
                    if sp["f"] not in seq:
                        raise Refused(f"{n}: the dial never stopped on {sp['f']}: {seq}")
                    i = seq.index(sp["f"])
                    held = seq[i:i + 5]
                    if held[:4] != [sp["f"]] * 4 or len(held) < 5 or held[4] == sp["f"]:
                        raise Refused(f"{n}: on the spot {sp['f']} the detents read {held} (hold 3: 4 on it, then on)")
                    return seq
                with _apart("inet-cluster-waterfall: the knob turned a detent at a time on each radio, the snap measured",
                            keys=("freq",)):
                    wf(True)
                    res["snap"] = oa.each(o, lambda n, r: snap(n, r)[:12], wait=60)
                    wf(False)

                    def no_snap(n, r):
                        seq = walk(n, r, sp["f"])
                        run = max((len(list(g)) for k, g in itertools.groupby(seq) if k == sp["f"]),
                                  default=0)
                        if run > 1:
                            raise Refused(f"{n}: with the spots off the dial still stopped on {sp['f']}: {seq}")
                        return seq[:12]
                    res["no_snap"] = oa.each(o, no_snap, wait=60)
                    o.both({"freq": dial, "mode": 3})
                s.confirm(f"snap {res['snap']}; off {res['no_snap']}")
            with o.step("spot snap speed set and read back") as s:
                def speed(n, r):
                    v = oa.cfg(r, "spot_snap_slow")
                    other = "5" if str(v) != "5" else "1"
                    with oa.cfg_kept(r, {"spot_snap_slow": other}):
                        got = oa.cfg(r, "spot_snap_slow")
                    return {"was": v, "set": got}
                res["speed"] = oa.each(o, speed)
                s.confirm(str(res["speed"]))
        return True, (f"spots over the waterfall {res['calls']}, gone when off; snap hold 3 on {res['spot']}; speed "
                      f"{res['speed']}"), res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                _web(r, "/api/display", "POST", {"name": "cluster_spots_wf", "val": int(wf0[n] or 0)})
                if step0[n]:
                    r.send(f"set step {int(step0[n])}")
            except (Refused, OSError, ValueError) as e:
                o.st.ev(f"{n}: the spots' setting or the step not put back: {e}", "bad")
        oa.home_both(o)


# ---- inet-cluster-column: the column's box and title, its order and bands from the web, its MFK items ----

COLUMN_BOX = (520, 60, 800, 430)            # cluster_column.c: COL_W 244 at the waterfall's right (landscape px)
# its title and rows alone, under the frequency scale: the scale's labels (14.004, 14.006...) are kHz too, and in
# COLUMN_BOX they passed the kHz check whatever the column showed (2026-11-29)
COLUMN_ROWS_BOX = (800 - 244, 172, 800, 430)
LIST_ROWS_BOX = (14, 164, 786, 394)        # the Cluster app's list rows (dialog_cluster.c), under its header
LIST_HEAD_BOX = (14, 126, 786, 158)        # its header: "CLUSTER node - call   band - VFO f   Mode only - N/M - time"
# OCR lookalikes made one for comparing (11-28: the column's 'Cluster 20m - Freq' read 'Cluster 26m - Freg', 14006 as
# 14446; 'All' may come as 'A11')
LOOSE = str.maketrans({"O": "0", "@": "0", "Q": "0", "D": "0", "6": "0", "8": "0", "I": "L", "1": "L", "|": "L",
                       "!": "L", "S": "5", "$": "5"})


def _loose(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper().translate(LOOSE))


def _col_title(txt):
    """The column's title (cluster_column.c 'Cluster %s - %s') in OCR text, read loosely: (its band word as _loose
    makes it, 'FREQ' or 'TIME', the words read), None when there is none"""
    t = _col_titles(txt)
    return t[0] if t else None


def _col_titles(txt):
    """Every reading of the column's title in OCR text (the whole screen's, the box's, the rows'), as _col_title; the
    word Cluster read loosely, the band and order after it holding it to the title ('Cbusiter 28m - Freq', 12-07)"""
    return [(_loose(m.group(1)), "FREQ" if m.group(2).startswith("FRE") else "TIME", m.group(0)) for m in
            re.finditer(r"(?:CLUSTER|C[A-Z]{4,6}R)\s+(\S+)\s*[-~\u2010-\u2014]?\s*(FRE\S|T\S{2}E)",
                        (txt or "").upper())]


def t_cluster_column(o):
    """Classic screen, the cluster column on from the web Display page (POST /api/display cluster_column 1): its box
    right of the waterfall titled 'Cluster 20m - Freq' with the band's spots (call, kHz); Order / Time and All bands
    from the web: the title reads Time, then All; the MFK's controls gain 'Cluster order' (found by turning the MFK
    through them, its name on the knob line or in the message box) and turning it changes cluster_order. Off: the box
    gone. Every setting put back"""
    _net("the DX cluster's spots in the cluster column")
    import orch_cable as oc
    res = {}
    col0 = {n: oa.cfg(r, "cluster_column") for n, r in o.r.items()}

    def disp(name, val):
        for n, r in o.r.items():
            _web(r, "/api/display", "POST", {"name": name, "val": val})
            oa.wait_cfg(r, name, lambda v: str(v) == str(val), name)
        time.sleep(1.5)

    rows_txt = {}

    def title(n, r, label, band=None):
        """the title read; of the readings (the whole screen's, the box's) the one with this band's word if any: the
        whole screen's read 40m's 0 as 4 where the box's read it right (12-07)"""
        p, txt = _text(o, r, label, box=COLUMN_BOX)
        rows_txt[n] = oa.ocr(p, box=COLUMN_ROWS_BOX, psm=6, stretch=True) + "\n" + \
            oa.ocr(p, box=COLUMN_ROWS_BOX, psm=11)
        ts = _col_titles(txt + "\n" + rows_txt[n])
        return next((t for t in ts if band and t[0] == _loose(band)), ts[0] if ts else None), txt
    try:
        with cfg_each(o, {"cluster_order": 0, "cluster_all_bands": 0}):
            with o.step("the column on (web): 'Cluster <band> - Freq' and the band's spots") as s:
                for r in o.r.values():
                    oc.classic(r)
                band = _busiest_band(spots(o.r[H.A]))
                cand = _common_spot(spots(o.r[H.A]), spots(o.r[H.B]), band)
                if not cand:
                    raise Refused(f"no spot alone on its frequency on {band}")
                f = cand[0]["f"]
                o.both({"freq": f + 200, "mode": 3})
                disp("cluster_column", 1)
                for n, r in o.r.items():
                    m, txt = title(n, r, "cluster column", band)
                    if not m or m[0] != _loose(band) or m[1] != "FREQ":
                        raise Refused(f"{n}: the column's title is not 'Cluster {band} - Freq' "
                                      f"({' '.join(txt.split())[:120]!r})")
                    mine = [x for x in spots(r) if band_of(x["f"]) == band]
                    # the calls in the rows' own read too: the box's read 'PD26ELF' as 'PO26ELF', 'W8FN' as 'WSFN'
                    # where the rows' read them right (12-07)
                    calls = [x["c"] for x in mine if oa.ocr_has(txt + "\n" + rows_txt[n], x["c"])]
                    khz = [x["f"] // 1000 for x in mine if oa.ocr_alike(rows_txt[n], str(x["f"] // 1000))]
                    if not calls or not khz:
                        raise Refused(f"{n}: the column shows none of the band's calls/kHz ({' '.join(txt.split())[:120]!r})")
                    res[n] = {"title": m[2], "calls": calls[:5]}
                s.confirm(str(res))
            with o.step("Order / Time and All bands from the web: the title reads Time, then All") as s:
                disp("cluster_order", 1)
                for n, r in o.r.items():
                    m, txt = title(n, r, "cluster column time", band)
                    if not m or m[1] != "TIME":
                        raise Refused(f"{n}: Order Time: the title {m[2] if m else txt.split()[:8]}")
                disp("cluster_all_bands", 1)
                for n, r in o.r.items():
                    m, txt = title(n, r, "cluster column all", "ALL")
                    if not m or m[0] != "ALL":
                        raise Refused(f"{n}: All bands: the title {m[2] if m else txt.split()[:8]}")
                disp("cluster_order", 0)
                disp("cluster_all_bands", 0)
                s.confirm("Time, then All")
            with o.step("the MFK's controls: 'Cluster order' among them; turning it changes cluster_order") as s:
                def mfk_item(n, r):
                    nxt = str(oa.cfg(r, "knob_press_next")) == "1"
                    if not nxt:
                        _keys(r, "MFK")                 # a press: the knob chooses the control
                    found, seen = None, []
                    for i in range(40):
                        if nxt:
                            _keys(r, "MFK")
                        else:
                            r.send("knob mfk 1")
                            time.sleep(0.6)
                        time.sleep(0.4)                 # the remote's snapshot is taken each frame
                        now = str(oa.cfg(r, "mfk_ctrl"))    # "Name: value (edit|choose)": the knob line's own words,
                        seen.append(now.split(":")[0])      # drawn dim over the scale, where OCR missed them (11-29)
                        if now.startswith("Cluster order:"):
                            found = i + 1
                            break
                    if not found:
                        raise Refused(f"{n}: 'Cluster order' not among the MFK's controls in 40 turns: "
                                      f"{list(dict.fromkeys(seen))}")
                    if not nxt:
                        _keys(r, "MFK")                 # back to changing its value
                    v0 = oa.cfg(r, "cluster_order")
                    r.send("knob mfk 1")
                    v1 = oa.wait_cfg(r, "cluster_order turned", lambda v: str(v) != str(v0), "cluster_order")
                    r.send("knob mfk -1")
                    oa.wait_cfg(r, "cluster_order back", lambda v: str(v) == str(v0), "cluster_order")
                    return {"turns": found, "order": f"{v0} -> {v1} -> {v0}"}
                res["mfk"] = oa.each(o, mfk_item, wait=150)
                s.confirm(str(res["mfk"]))
            with o.step("the column off (web): the box gone") as s:
                disp("cluster_column", 0)
                for n, r in o.r.items():
                    m, txt = title(n, r, "cluster column off")
                    if m:
                        raise Refused(f"{n}: the column still there with it off ({m[2]})")
                s.confirm("gone")
        return True, f"the cluster column: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, r in o.r.items():
            try:
                _web(r, "/api/display", "POST", {"name": "cluster_column", "val": int(col0[n] or 0)})
            except (Refused, OSError, ValueError) as e:
                o.st.ev(f"{n}: cluster_column not put back: {e}", "bad")
        oa.home_both(o)


# ---- inet-bands-activity: Bands' rows from the cluster and RBN, the filled row by the MFK ----

FIELD_BANDS = ["160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m"]


def _row_moved(a, b, box=oa.WINDOW_BOX, thr=40):
    """The rows of box (y ranges) where two pictures differ: a filled row moved shows two such bands"""
    from PIL import Image, ImageChops
    ia, ib = Image.open(a).convert("L").crop(box), Image.open(b).convert("L").crop(box)
    d = ImageChops.difference(ia, ib)
    rows = [y for y in range(d.height) if sum(1 for v in d.crop((0, y, d.width, y + 1)).getdata() if v > thr)
            > d.width // 4]
    bands, start = [], None
    for y in rows + [None]:
        if start is None:
            start = last = y
        elif y is None or y - last > 2:
            bands.append((start, last))
            start = last = y
        else:
            last = y
    return [x for x in bands if x[0] is not None]


def t_bands_activity(o):
    """Bands (119) on both, a minute after it opens: every band's row with its activity word and 'cluster / RBN'
    counts (at least 8 rows read), a band with spots when the cluster list has fresh ones on HF, a word HIGH/GOOD/
    FAIR/POOR; the MFK one detent moves the filled row (the light bar, or two rows of the picture changing)"""
    _net("the DX cluster's and RBN's spots in Bands")
    res = {}
    names = ("Bands",)
    try:
        with o.step("Bands open on both, a minute for the spots") as s:
            oa.open_both(o, 119, "Bands")
            time.sleep(60)
            s.confirm("open")
        with o.step("each band's row: word and counts; MFK 1 moves the filled row") as s:
            def rows(n, r):
                fresh = [x for x in spots(r) if x["a"] <= 30 and band_of(x["f"]) in FIELD_BANDS]
                p = oa.shot(o, r, "bands rows")
                txt = oa.ocr(p, box=oa.WINDOW_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, psm=11)
                pairs = [(int(a), int(b)) for a, b in re.findall(r"(?<!\d)(\d{1,3})\s*/\s*(\d{1,3})(?!\d)", txt)]
                words = re.findall(r"\b(HIGH|GOOD|FAIR|POOR)\b", txt.upper())
                if len(pairs) < 8:
                    raise Refused(f"{n}: {len(pairs)} 'cluster / RBN' counts read, not the 11 bands' "
                                  f"({' '.join(txt.split())[:160]!r})")
                if fresh and not any(a > 0 for a, _ in pairs):
                    raise Refused(f"{n}: the list has {len(fresh)} fresh HF spots, every band reads 0 cluster spots")
                if fresh and not words:
                    raise Refused(f"{n}: no activity word with spots there")
                bars0 = oa._bars(p, oa.WINDOW_BOX)
                oa.turn(r, "mfk", 1, names, rest=1.0)
                p2 = oa.shot(o, r, "bands mfk 1")
                bars1 = oa._bars(p2, oa.WINDOW_BOX)
                moved = (bars0 and bars1 and bars0[0][1] != bars1[0][1]) or len(_row_moved(p, p2)) >= 2
                if not moved:
                    raise Refused(f"{n}: MFK 1: the filled row did not move (bars {bars0} -> {bars1})")
                return {"counts": pairs[:11], "words": sorted(set(words)), "fresh": len(fresh)}
            res = oa.each(o, rows, wait=90)
            s.confirm(str(res))
        return True, f"Bands' rows on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-flights: the list, the source line, the polling, the shared answer, what is sent ----

FLIGHTS_JSON = "/tmp/x6100-flights.json"
FLIGHTS_CACHE = "/tmp/x6100-flights-cache.json"
FLIGHTS_STATE = "/tmp/x6100-flights-state.json"     # when each service may be asked again (the helper's own rule)


def _json(r, path):
    out = oa.ssh(r, f"cat {path} 2>/dev/null; true").strip()
    try:
        return json.loads(out) if out else {}
    except ValueError:
        return {}


def _ident(a):
    return a.get("call") or a.get("reg") or a.get("hex") or ""


def t_flights_live(o):
    """Flights (203) on both: within 30 s /tmp/x6100-flights.json written with aircraft, the nearest ones' flight,
    registration or hex on the screen, the bottom line naming the source and the fetch time; MFK 1 changes the detail
    lines; refreshed every 'next' seconds (20 airplanes.live, 60 adsb.lol) while open, the web page's ask within 10 s
    of a poll served from the same answer (its cache's time unchanged); Update asks at once (the answer rewritten, or
    the helper run and adsb.lol's 60 s between requests kept); the position sent rounded to 0.1 degree
    (the cache's 'at'), the program named without the callsign; closed: no refresh"""
    _net("the Flights services (airplanes.live, adsb.lol)")
    res = {}
    names = ("Flights",)
    try:
        with o.step("Flights open on both: aircraft in the answer, the nearest on the screen, the source line") as s:
            t0 = time.time()
            oa.open_both(o, 203, "Flights")

            def first(n, r):
                end = time.time() + 30
                j = {}
                while time.time() < end:
                    j = _json(r, FLIGHTS_JSON)
                    if j.get("t", 0) >= t0 - 1:
                        break
                    time.sleep(2)
                else:
                    raise Refused(f"{n}: {FLIGHTS_JSON} not written within 30 s ({j.get('t')})")
                ac = j.get("ac") or []
                if not ac:
                    raise Refused(f"{n}: no aircraft within {j.get('km')} km now ({j.get('src')})")
                time.sleep(1.5)
                p, txt = _text(o, r, "flights list", box=oa.WINDOW_BOX)
                seen = [_ident(a) for a in ac[:4] if _ident(a) and oa.ocr_has(txt, _ident(a))]
                if not seen:
                    raise Refused(f"{n}: none of the nearest {[_ident(a) for a in ac[:4]]} on the screen")
                credit = (j.get("credit") or j.get("src") or "?").split()[0]
                if not oa.ocr_has(txt, credit) or not oa.ocr_alike(txt, "updated " + j.get("time", "")[:5]):
                    raise Refused(f"{n}: the bottom line without {credit!r} and {j.get('time')!r}")
                oa.turn(r, "mfk", 1, names, rest=1.0)
                txt2 = _text(o, r, "flights mfk 1", box=oa.WINDOW_BOX)[1]
                if set(txt2.split()) == set(txt.split()):
                    raise Refused(f"{n}: MFK 1 changed nothing on the screen")
                return {"n": len(ac), "seen": seen, "src": j.get("src"), "next": j.get("next"), "km": j.get("km")}
            res["first"] = oa.each(o, first, wait=80)
            s.confirm(str(res["first"]))
        with o.step("refreshed every 'next' s while open; Update at once; the web's ask served from the same "
                    "answer") as s:
            def poll(n, r):
                nxt = int(res["first"][n]["next"] or 20)
                ts, end = [], time.time() + 2.6 * nxt
                while time.time() < end:
                    t = _json(r, FLIGHTS_JSON).get("t")
                    if t and (not ts or t != ts[-1]):
                        ts.append(t)
                    time.sleep(3)
                gaps = [b - a for a, b in zip(ts, ts[1:])]
                if len(gaps) < 2 or any(abs(g - nxt) > 7 for g in gaps):
                    raise Refused(f"{n}: refreshed at {ts} (gaps {gaps}), not every {nxt} s")
                # the web page's ask right after one of the app's (within the helper's 10 s, CACHE_S): that answer
                last = ts[-1] if ts else None
                m_last = _mtime(r, FLIGHTS_STATE)
                end = time.time() + nxt + 15

                def polled():
                    # a new answer, or the helper run and held back by a service's own spacing (its state file
                    # written, the answer kept: 2026-11-29, airplanes.live's turn not yet at 11:29:21)
                    return _json(r, FLIGHTS_JSON).get("t") != last or _mtime(r, FLIGHTS_STATE) > m_last
                while time.time() < end and not polled():
                    time.sleep(0.7)
                if not polled():
                    raise Refused(f"{n}: no poll within {nxt + 15} s of the last ({last})")
                c0 = _json(r, FLIGHTS_CACHE).get("t")
                # whole km, as the page sends them (the API refuses '100.0': 'Range: one of 25, 50, ... km')
                _web(r, f"/api/flights?km={int(float(res['first'][n]['km']))}", timeout=50)
                c1 = _json(r, FLIGHTS_CACHE).get("t")
                if c0 != c1:
                    raise Refused(f"{n}: the web page's ask fetched again ({c0} -> {c1}) within 10 s of the app's")
                # Update asks at once: the helper run on the press. It answers from the shared 10 s answer, or asks a
                # service, or (adsb.lol: 60 s between its requests, the helper's STATE) refuses with 'next try in N s'
                # on the app's status line, its state file rewritten but that service's time kept
                s0, m0 = _json(r, FLIGHTS_STATE), _mtime(r, FLIGHTS_STATE)
                t1 = time.time()
                oa.press_label(r, r"^Update$", names)
                end, how = time.time() + 25, None
                while time.time() < end and not how:
                    time.sleep(1)
                    if (_json(r, FLIGHTS_JSON).get("t") or 0) >= int(t1):
                        how = "refreshed"
                    elif _mtime(r, FLIGHTS_STATE) >= max(int(t1), m0 + 1):
                        time.sleep(2)               # the answer is written just after the state
                        if (_json(r, FLIGHTS_JSON).get("t") or 0) >= int(t1):
                            how = "refreshed"
                            break
                        s1, src = _json(r, FLIGHTS_STATE), res["first"][n]["src"]
                        if s1.get(src) != s0.get(src) or (s1.get(src) or 0) - t1 <= 2:
                            raise Refused(f"{n}: Update asked {src} (state {s0.get(src)} -> {s1.get(src)}), the "
                                          f"answer not written")
                        how = f"asked at once, {src} not before {s1[src] - t1:.0f} s (its gap kept)"
                if not how:
                    raise Refused(f"{n}: Update ran no helper within 25 s (no answer, {FLIGHTS_STATE} unchanged)")
                return {"gaps": gaps, "update": how}
            res["poll"] = oa.each(o, poll, wait=330)       # 2.6 polls, the next, the web, Update
            s.confirm(str(res["poll"]))
        with o.step("what leaves the radio: the position to 0.1 degree, the program without the callsign") as s:
            def privacy(n, r):
                at = _json(r, FLIGHTS_CACHE).get("at") or []
                if len(at) != 2 or not all(re.fullmatch(r"-?\d+(\.\d)?", str(v)) for v in at):
                    raise Refused(f"{n}: the position asked for: {at}, not to 0.1 degree")
                agent = oa.ssh(r, "grep -m1 '^AGENT' /usr/sbin/x6100-flights; true").strip()
                call = (oa.cfg(r, "callsign") or "").strip()
                if not agent or (call and call.upper() in agent.upper()):
                    raise Refused(f"{n}: the program's name {agent!r} (the callsign in it, or none)")
                return {"at": at}
            res["privacy"] = oa.each(o, privacy)
            s.confirm(str(res["privacy"]))
        with o.step("closed: no refresh") as s:
            oa.close_both(o)
            t_close = {n: _json(r, FLIGHTS_JSON).get("t") for n, r in o.r.items()}
            time.sleep(max(45, 1.2 * max(int(v["next"] or 20) for v in res["first"].values())))
            after = {n: _json(r, FLIGHTS_JSON).get("t") for n, r in o.r.items()}
            if after != t_close:
                raise Refused(f"refreshed with the app closed: {t_close} -> {after}")
            s.confirm(str(after))
        return True, f"Flights: {res['first']}; polling {res['poll']}; {res['privacy']}; none closed", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-weather: Now, 5 days, Warnings, the MFK, Update, the shared answer, what is sent, Nominatim off ----

METEO_JSON = "/tmp/x6100-meteo.json"
METEO_ALERTS = "/tmp/x6100-meteo-alerts.json"
PLACES = "/mnt/meteo/places.json"
NOMINATIM = "/mnt/meteo/nominatim.url"
W_NAMES = ("Weather",)


def _deg(c, units):
    return c * 9 / 5 + 32 if str(units) == "1" else c


# the digits as tesseract reads the GUI's fonts (11-28 shots of Weather's 5 days: '9' read 'g', '10' read '1a', '18' or
# '1B', '0' read '@'; the header's 20m as 28m)
OCR_DIGITS = {"0": "0Oo@aQD86", "1": "1Il|i!", "2": "2Zz?", "5": "5Ss$", "6": "6Gb", "8": "8B&", "9": "9gq"}


def _num_rx(v, dec):
    """v to dec decimals as a regex for OCR text: each digit or its lookalikes, ',' for '.', any dash for '-'; not inside
    a longer number or word (use with re.search)"""
    out = []
    for ch in f"{v:.{dec}f}":
        out.append("[" + re.escape(OCR_DIGITS[ch]) + "]" if ch in OCR_DIGITS else "[.,]" if ch == "." else
                   r"[-~\u2010-\u2014]\s?" if ch == "-" else re.escape(ch))
    return r"(?<![\w@])" + "".join(out) + r"(?![\w@])"


def _meteo_wait(r, since, secs=60):
    end = time.time() + secs
    j = {}
    while time.time() < end:
        j = _json(r, METEO_JSON)
        if (j.get("fetched") or 0) >= since:
            return j
        time.sleep(2)
    raise Refused(f"{r.name}: {METEO_JSON} not fetched since {since:.0f} within {secs} s ({j.get('fetched')})")


def t_weather_live(o):
    """Weather (200) on both: /tmp/x6100-meteo.json fetched (an answer under 2 minutes old reused); Now shows its
    temperature and the zone's abbreviation; 5 days three of the five highs; Warnings the list or 'none'; in Now the
    MFK goes to the next view; the web page's ask within 2 minutes served from the same answer; Update (past the 2
    minutes) fetches again; the position sent rounded to 0.1 degree (the answer's key, places.json), the program
    without the callsign; /mnt/meteo/nominatim.url 'off' and no place kept: the header shows the locator. Files put
    back; closed: nothing fetched for 2.5 minutes"""
    _net("the Weather services (Open-Meteo, Nominatim, the warning services)")
    res = {}
    try:
        units = {n: oa.cfg(r, "meteo_units") for n, r in o.r.items()}
        with o.step("Weather open on both: the answer, Now's temperature and the zone") as s:
            t0 = time.time()
            oa.open_both(o, 200, "Weather")

            def now(n, r):
                j = _meteo_wait(r, t0 - 130)
                if (j.get("now") or {}).get("temp") is None:
                    raise Refused(f"{n}: the answer has no temperature now ({j.get('errors')})")
                temp = _deg(float(j["now"]["temp"]), units[n])
                oa.press_label(r, r"^Now$", W_NAMES)
                txt = _text(o, r, "weather now", box=oa.WINDOW_BOX)[1]
                flat = " ".join(txt.split())
                if not re.search(_num_rx(temp, 1), flat):
                    raise Refused(f"{n}: Now without {temp:.1f} ({flat[:160]!r})")
                if j.get("tz_abbr") and not oa.ocr_has(txt, j["tz_abbr"]):
                    raise Refused(f"{n}: no zone {j['tz_abbr']!r} on the screen")
                return {"temp": round(temp, 1), "zone": j.get("tz_abbr"), "fetched": j.get("fetched")}
            res["now"] = oa.each(o, now, wait=120)
            s.confirm(str(res["now"]))
        with o.step("5 days: three of the five highs; Warnings: the list or none; in Now the MFK to the next view") as s:
            def views(n, r):
                j = _json(r, METEO_JSON)
                highs = [_deg(float(d["tmax"]), units[n]) for d in (j.get("days") or [])[:5] if d.get("tmax") is not None]
                oa.press_label(r, r"^5 days$", W_NAMES)
                txt = " ".join(_text(o, r, "weather 5 days", box=oa.WINDOW_BOX)[1].split())
                got = [h for h in highs if re.search(_num_rx(h, 0), txt)]
                if len(got) < 3:
                    raise Refused(f"{n}: 5 days shows {len(got)} of the highs {highs} ({txt[:160]!r})")
                oa.press_label(r, r"^Warnings$", W_NAMES)
                p, wt = _text(o, r, "weather warnings", box=oa.WINDOW_BOX)
                al = j.get("alerts") or []
                if al:
                    if not any(oa.ocr_has(wt, " ".join(a.get("event", "").split()[:2])) for a in al[:3]):
                        raise Refused(f"{n}: Warnings without {[a.get('event') for a in al[:3]]}")
                    oa.turn(r, "mfk", 1, W_NAMES, rest=1.0)
                    p2 = oa.shot(o, r, "weather warnings scrolled")
                    import orch_cov_ui as ou
                    moved = ou._diff(p, p2, oa.WINDOW_BOX)
                    if len(al) > 1 and moved < 0.01:
                        raise Refused(f"{n}: MFK 1 in Warnings ({len(al)} of them) did not scroll ({moved:.1%})")
                elif not re.search(r"No warnings|None worked out", wt, re.I):
                    raise Refused(f"{n}: no warnings in the answer, the view says {' '.join(wt.split())[:120]!r}")
                oa.press_label(r, r"^Now$", W_NAMES)
                oa.turn(r, "mfk", 1, W_NAMES, rest=1.0)
                txt = " ".join(_text(o, r, "weather mfk from now", box=oa.WINDOW_BOX)[1].split())
                if len([h for h in highs if re.search(_num_rx(h, 0), txt)]) < 3:
                    raise Refused(f"{n}: MFK 1 in Now: not the 5 days view ({txt[:120]!r})")
                return {"highs": got, "alerts": len(al)}
            res["views"] = oa.each(o, views, wait=120)
            s.confirm(str(res["views"]))
        with o.step("the web page's ask within 2 min: the same answer; Update past the 2 min: fetched again") as s:
            def update(n, r):
                f0 = _json(r, METEO_JSON).get("fetched") or 0
                if time.time() - f0 < 110:
                    _web(r, "/api/meteo", timeout=170)
                    if (_json(r, METEO_JSON).get("fetched") or 0) != f0:
                        raise Refused(f"{n}: the web page's ask fetched again within 2 min of the app's")
                wait = 125 - (time.time() - f0)
                if wait > 0:
                    time.sleep(wait)
                t1 = time.time()
                oa.press_label(r, r"^Update$", W_NAMES)
                j = _meteo_wait(r, t1 - 1, 90)
                return {"fetched": f"{f0} -> {j.get('fetched')}"}
            res["update"] = oa.each(o, update, wait=260)
            s.confirm(str(res["update"]))
        with o.step("what leaves the radio: the position to 0.1 degree, the program without the callsign") as s:
            def privacy(n, r):
                key = _json(r, METEO_JSON).get("key", "")
                if not re.match(r"^-?\d+\.\d,-?\d+\.\d,", key):
                    raise Refused(f"{n}: the answer's key {key!r}: the position not to 0.1 degree")
                places = _json(r, PLACES)
                bad = [k for k in places if not re.match(r"^-?\d+\.\d,-?\d+\.\d,", k)]
                if bad:
                    raise Refused(f"{n}: places.json keys not to 0.1 degree: {bad[:3]}")
                sq = ",".join(key.split(",")[:2])
                if not any(k.startswith(sq + ",") for k in places):
                    o.st.ev(f"{n}: places.json has no name for the square {sq} (at sea, or Nominatim off)", "radio")
                agent = oa.ssh(r, "grep -m1 '^AGENT' /usr/sbin/x6100-meteo; true").strip()
                call = (oa.cfg(r, "callsign") or "").strip()
                if not agent or (call and call.upper() in agent.upper()):
                    raise Refused(f"{n}: the program's name {agent!r}")
                return {"key": key, "places": len(places)}
            res["privacy"] = oa.each(o, privacy)
            s.confirm(str(res["privacy"]))
        with o.step("Nominatim 'off', no place kept: Update shows the locator in the header; files put back") as s:
            with kept_each(o, PLACES, NOMINATIM, METEO_JSON):
                def off(n, r):
                    oa.ssh(r, f"mkdir -p /mnt/meteo; echo off > {NOMINATIM}; rm -f {PLACES} {METEO_JSON}")
                    t1 = time.time()
                    oa.press_label(r, r"^Update$", W_NAMES)
                    j = _meteo_wait(r, t1 - 1, 90)
                    loc = (j.get("pos") or {}).get("loc", "")
                    oa.press_label(r, r"^Now$", W_NAMES)
                    txt = _text(o, r, "weather nominatim off")[1]
                    if not loc or not oa.ocr_has(txt, loc[:4]):
                        raise Refused(f"{n}: the header without the locator {loc!r} ({' '.join(txt.split())[:120]!r})")
                    if oa.ssh(r, f"[ -e {PLACES} ] && cat {PLACES}; true").strip() not in ("", "{}"):
                        raise Refused(f"{n}: places.json written with Nominatim off")
                    return {"loc": loc[:4] + "..", "place": j.get("place")}
                res["off"] = oa.each(o, off, wait=120)
            s.confirm(str(res["off"]))
        with o.step("closed: nothing fetched for 2.5 min") as s:
            oa.close_both(o)
            f0 = {n: _json(r, METEO_JSON).get("fetched") for n, r in o.r.items()}
            time.sleep(150)
            f1 = {n: _json(r, METEO_JSON).get("fetched") for n, r in o.r.items()}
            if f0 != f1:
                raise Refused(f"fetched with the app closed: {f0} -> {f1}")
            s.confirm(str(f1))
        return True, f"Weather: {res['now']}; {res['views']}; {res['update']}; {res['privacy']}; off {res['off']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-weather-services: the warning service by country, the forecast's own warnings ----

# grids at the middle of land in each country (the services' own areas), none the station's
W_PLACES = [("FN20", "NWS"), ("JO30", "MeteoAlarm"), ("FF55", "SMN"), ("GG66", "INMET"), ("GF16", "")]


def computed_alerts(days):
    """rootfs/usr/sbin/x6100-meteo computed_alerts' thresholds: {(day, what, level)}"""
    out = set()
    for k, d in enumerate((days or [])[:2]):
        g, mm, code = d.get("gust_max"), d.get("rain_mm"), d.get("code")
        tmax, tmin, uv = d.get("tmax"), d.get("tmin"), d.get("uv")
        if g is not None and g >= 65:
            out.add((k, "gust", 4 if g >= 120 else 3 if g >= 90 else 2))
        if mm is not None and mm >= 50:
            out.add((k, "rain", 4 if mm >= 150 else 3 if mm >= 100 else 2))
        if code in (95, 96, 99):
            out.add((k, "hail" if code in (96, 99) else "storm", 3 if code in (96, 99) else 2))
        if tmax is not None and tmax >= 36:
            out.add((k, "heat", 4 if tmax >= 44 else 3 if tmax >= 40 else 2))
        if tmin is not None and tmin <= -12:
            out.add((k, "cold", 3 if tmin <= -20 else 2))
        if uv is not None and uv >= 11:
            out.add((k, "uv", 2))
    return out


def t_weather_services(o):
    """The web Weather page's Place box (GET /api/meteo?grid=..&asked=1) on both radios for a place in the US, France
    or Belgium, Argentina, Brazil and Uruguay: each answer's warnings from its country's service (NWS, MeteoAlarm with
    12 nearby at most, SMN, INMET; '+forecast' when the service did not answer), named on the bottom line (credits);
    Uruguay's worked out from the forecast, marked so, each one the forecast's thresholds give for today and tomorrow
    and no other (the same for any answer from the forecast)"""
    _net("the Weather services for five countries' places, through the web page")
    res = {}
    try:
        with o.step("each place's answer: its service, the credits, the forecast's own warnings") as s:
            def places(n, r):
                out = {}
                for grid, svc in W_PLACES:
                    d = _web(r, f"/api/meteo?grid={grid}&asked=1", timeout=170)[1]
                    src, cred = str(d.get("alerts_src", "")), json.dumps(d.get("credits", ""))
                    al = d.get("alerts") or []
                    if svc:
                        if not src.startswith(svc):
                            raise Refused(f"{n}: {grid} ({d.get('cc')}): warnings from {src!r}, not {svc}")
                        if svc == "MeteoAlarm" and sum(1 for a in al if not a.get("mine")) > 12:
                            raise Refused(f"{n}: {grid}: {sum(1 for a in al if not a.get('mine'))} nearby, 12 at most")
                        words = {"NWS": "Weather Service", "MeteoAlarm": "MeteoAlarm", "SMN": "SMN",
                                 "INMET": "INMET"}[svc]
                        if words not in cred and "forecast" not in src:
                            raise Refused(f"{n}: {grid}: the credits {cred[:120]} without {words}")
                    elif src != "forecast" or "forecast" not in cred.lower():
                        raise Refused(f"{n}: {grid} ({d.get('cc')}): warnings from {src!r}, credits {cred[:100]}: "
                                      f"not worked out from the forecast")
                    if "forecast" in src:
                        mine = {(a.get("day"), a.get("calc"), a.get("level")) for a in al if a.get("kind") == "computed"}
                        want = computed_alerts(d.get("days"))
                        if mine != want or any(a.get("kind") != "computed" for a in al if a.get("src") == "forecast"):
                            raise Refused(f"{n}: {grid}: the forecast's warnings {sorted(mine)}, its thresholds give "
                                          f"{sorted(want)}")
                    out[grid] = {"cc": d.get("cc"), "src": src, "alerts": len(al)}
                return out
            res = oa.each(o, places, wait=900)
            s.confirm(str(res))
        return True, f"the warning services by place on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-weather-notices: Notices on: the background check 2 min after start; off: none ----

def _restart(o, n, why):
    import orch_cov_ui as ou
    if ou.H is None:
        ou.H = H
    return ou._restart(o, n, why)


def _mtime(r, path):
    """path's modification time on r, 0 when it is not there. busybox's date -r: the radios have no stat (11-28: 'stat:
    command not found', so every time read 0)"""
    try:
        return int(oa.ssh(r, f"date -r {path} +%s 2>/dev/null || echo 0").strip() or 0)
    except (Refused, ValueError):
        return 0


def t_weather_notices(o):
    """Each radio in turn (its GUI restarted twice, planned): Weather > Notices on (saved: the settings' 3 s write
    waited for), the GUI restarted: within 3.5 minutes its background check (2 minutes after the start) writes
    /tmp/x6100-meteo-alerts.json (the services asked, never Nominatim); a warning
    in force for the place (service yellow and up, the forecast's orange and up) not seen before shows in the message
    box and goes into /mnt/meteo/seen; Notices off and the GUI restarted again: no check in 2.5 minutes. The setting
    and /mnt/meteo/seen put back"""
    _net("the Weather warnings' background check (Notices)")
    res = {}
    try:
        for n, r in _both(o):
            with oa.file_kept(r, "/mnt/meteo/seen"), oa.cfg_kept(r, {"meteo_alerts": 1}):
                with o.step(f"{n}: Notices on, the GUI restarted: the background check within 3.5 min") as s:
                    seen0 = oa.ssh(r, "cat /mnt/meteo/seen 2>/dev/null; true")
                    time.sleep(bench.DB_SETTLE_S)   # the GUI writes its settings every 3 s; a stop does not
                    t0 = time.time()
                    _restart(o, n, "Weather Notices: the check 2 minutes after the start")
                    if str(oa.cfg(r, "meteo_alerts")) != "1":
                        raise Refused(f"{n}: Notices read {oa.cfg(r, 'meteo_alerts')!r} after the restart, not 1")
                    # meteo_alerts.c FIRST_S 120 s after the GUI's start (its timer each 5 s), then the helper asks the
                    # warning service and Open-Meteo (up to ~20 s each) before it writes
                    end = t0 + 210
                    while time.time() < end and _mtime(r, METEO_ALERTS) < t0:
                        time.sleep(5)
                    if _mtime(r, METEO_ALERTS) < t0:
                        raise Refused(f"{n}: no background check within {time.time() - t0:.0f} s of the restart")
                    j = _json(r, METEO_ALERTS)
                    due = [a for a in j.get("alerts") or [] if a.get("mine") and a.get("id") not in seen0
                           and (a.get("level", 0) >= 3 if a.get("kind") == "computed" else
                                a.get("level", 0) >= 2)]
                    out = {"check_s": round(_mtime(r, METEO_ALERTS) - t0), "alerts": len(j.get("alerts") or []),
                           "due": len(due)}
                    if due:
                        said = oa.wait_msg(r, t0, re.escape(" ".join(due[0].get("event", "").split()[:2])), 30)
                        seen1 = oa.ssh(r, "cat /mnt/meteo/seen 2>/dev/null; true")
                        if due[0]["id"] not in seen1:
                            raise Refused(f"{n}: said {said!r}, its id not in /mnt/meteo/seen")
                        out["notice"] = said
                    res[n] = out
                    s.confirm(str(out))
                with o.step(f"{n}: Notices off, the GUI restarted: no check in 2.5 min") as s:
                    bench.cfg_set(r, "meteo_alerts", 0)
                    time.sleep(bench.DB_SETTLE_S)
                    t1 = time.time()
                    _restart(o, n, "Weather Notices off: no check after the start")
                    time.sleep(150)
                    if _mtime(r, METEO_ALERTS) >= t1:
                        raise Refused(f"{n}: a background check with Notices off")
                    s.confirm("none")
        return True, f"Notices: the background check after the start, none when off: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- inet-prop-fetch: the conditions fetched on opening (hourly), Refresh after 5 minutes ----

def _fetched(r):
    out = oa.ssh(r, "grep '^fetched|' /mnt/conditions.txt 2>/dev/null; true")
    m = re.search(r"fetched\|(\d+)", out)
    return int(m.group(1)) if m else 0


def t_prop_fetch(o):
    """Propagation (126) on both: /mnt/conditions.txt fetched on opening when an hour old or more, else left; Refresh
    5 minutes or more after the last fetch: fetched again (its 'fetched|' time) within 40 s. The app's beacon follow
    may retune each radio on its own clock meanwhile: declared, both alike again after it closes"""
    _net("the solar data of hamqsl.com (N0NBH) in Propagation")
    res = {}
    try:
        with _apart("inet-prop-fetch: Propagation's beacon follow retunes each radio on its own clock while the test "
                    "waits on its fetches"):
            with o.step("Propagation open on both: the file fetched when an hour old, else left") as s:
                f0 = {n: _fetched(r) for n, r in o.r.items()}
                t0 = time.time()
                oa.open_both(o, 126, "Propagation")

                def opened(n, r):
                    due = t0 - f0[n] >= 3600
                    end = time.time() + 40
                    while time.time() < end and due and _fetched(r) < t0 - 5:
                        time.sleep(2)
                    f1 = _fetched(r)
                    if due and f1 < t0 - 5:
                        raise Refused(f"{n}: {(t0 - f0[n]) / 60:.0f} min old, not fetched on opening")
                    if not due and f1 != f0[n]:
                        raise Refused(f"{n}: fetched again on opening though only {(t0 - f0[n]) / 60:.0f} min old")
                    return {"was_min": round((t0 - f0[n]) / 60), "fetched": due}
                res["open"] = oa.each(o, opened, wait=60)
                s.confirm(str(res["open"]))
            with o.step("Refresh 5 min after the last fetch: fetched again") as s:
                def refresh(n, r):
                    last = max(_fetched(r), t0 if res["open"][n]["fetched"] else 0)
                    wait = 305 - (time.time() - last)
                    if wait > 0:
                        time.sleep(wait)
                    t1 = time.time()
                    oa.press_label(r, r"^Refresh$", ("Propagation",))
                    end = time.time() + 40
                    while time.time() < end and _fetched(r) < t1 - 1:
                        time.sleep(2)
                    if _fetched(r) < t1 - 1:
                        raise Refused(f"{n}: Refresh did not fetch within 40 s")
                    return {"fetched": _fetched(r)}
                res["refresh"] = oa.each(o, refresh, wait=400)
                s.confirm(str(res["refresh"]))
            oa.close_both(o)
        return True, f"Propagation's conditions: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- Internet radio ----

FAV = "/mnt/iradio/favorites.tsv"
CC_FILE = "/mnt/iradio/country"


def _cc(r):
    """The country Internet radio is on, its two-letter code: CC_FILE is 'Name<TAB>CC' (iradio_list.c fill_country),
    'CC<TAB>Name' as v0.3.13 wrote it (the X6200's since 11-18 is one); '' for none. The whole line was taken for the
    code until 2026-11-29 (inet-iradio's 'list index out of range', its Country step never passing)"""
    line = oa.ssh(r, f"head -n 1 {CC_FILE} 2>/dev/null; true").strip()
    return next((f for f in line.split("\t") if re.fullmatch(r"[A-Z]{2}", f.strip())), "").strip()
IR_STATUS = "/tmp/x6100-iradio.status"
IR_CACHE = "/tmp/x6100-iradio"
IR_NAMES = ("Internet radio",)
PLAYER = r"[x]6100-iradio play|[m]pg123|[f]fmpeg"
BENCH_STATIONS = [("BENCH PAGE", "http://127.0.0.1/"), ("BENCH 404", "http://127.0.0.1/bench-no-such-station")]
BENCH_URL = "http://127.0.0.1/bench-stream-address"
IR_STATUS_BOX = (18, 175, 782, 240)       # the window's "now playing" box: the station, its status line (red errors)


def _ir_status(r):
    return oa.ssh(r, f"head -n 1 {IR_STATUS} 2>/dev/null; true").strip()


def _ir_wait(r, pattern, secs, what):
    end = time.time() + secs
    st = ""
    while time.time() < end:
        st = _ir_status(r)
        if re.search(pattern, st):
            return st
        time.sleep(1)
    raise Refused(f"{r.name}: {what}: the player's state {st!r}")


def _favs(r):
    return oa.ssh(r, f"cat {FAV} 2>/dev/null; true")


def t_iradio_offline(o):
    """Internet radio with no internet needed (both radios): favourites emptied and two bench stations added from the
    web page (POST /api/iradio: the radio's own page, and a page it does not have); the app opens on the favourites
    with both; Play on the first: Error 'not a stream: a web page'; on the second: 'the station answered HTTP 404'
    (the player's state file and the screen); Search with a stream address puts it in the favourites; Favourite on it
    takes it out ('Out of the favourites'); closed: no player left. The favourites and the country put back"""
    res = {}
    try:
        with kept_each(o, FAV, CC_FILE, IR_STATUS):
            with o.step("favourites emptied, two bench stations added from the web") as s:
                def add(n, r):
                    oa.ssh(r, f"mkdir -p /mnt/iradio; : > {FAV}")
                    for name, url in BENCH_STATIONS:
                        _web(r, "/api/iradio", "POST", {"name": name, "url": url})
                    got = _web(r, "/api/iradio")[1].get("stations", [])
                    if [x["url"] for x in got] != [u for _, u in BENCH_STATIONS]:
                        raise Refused(f"{n}: the favourites after the web's adds: {got}")
                    return len(got)
                res["added"] = oa.each(o, add)
                s.confirm(str(res["added"]))
            with o.step("the app opens on the favourites with both") as s:
                oa.open_both(o, 201, "Internet radio")
                time.sleep(1.5)
                for n, r in o.r.items():
                    txt = _text(o, r, "iradio favourites", box=oa.WINDOW_BOX)[1]
                    # ocr_alike: the font's 404 reads 484 (2026-11-29, on a screen with both)
                    if not oa.ocr_has(txt, "Favourites") or not all(oa.ocr_alike(txt, nm) for nm, _ in BENCH_STATIONS):
                        raise Refused(f"{n}: not the favourites with both ({' '.join(txt.split())[:160]!r})")
                s.confirm("Favourites")
            with o.step("Play on the radio's own page: Error 'not a stream: a web page'; on the missing page: 'the "
                        "station answered HTTP 404'") as s:
                def errors(n, r):
                    oa.turn(r, "mfk", -20, IR_NAMES, rest=0.6)
                    oa.press_label(r, r"^Play$", IR_NAMES)
                    a = _ir_wait(r, r"^error not a stream: a web page", 20, "the web page played")
                    p, txt = _text(o, r, "iradio error page", box=oa.WINDOW_BOX)
                    txt += "\n" + oa.ocr(p, box=IR_STATUS_BOX, psm=6)     # the red line, read on its own
                    if not oa.ocr_has(txt, "Error") or not oa.ocr_alike(txt, "not a stream"):
                        raise Refused(f"{n}: the screen without Error / not a stream ({' '.join(txt.split())[:120]!r})")
                    oa.turn(r, "mfk", 1, IR_NAMES, rest=0.6)
                    k = oa.fkey_of(r, r"^(Play|Stop)$")
                    if k and oa.flat(oa.fkeys(r)[0][int(k[1]) - 1]) == "Stop":
                        oa.press(r, k, IR_NAMES)
                    oa.press_label(r, r"^Play$", IR_NAMES)
                    b = _ir_wait(r, r"^error the station answered HTTP 404", 20, "the missing page played")
                    p, txt = _text(o, r, "iradio error 404", box=oa.WINDOW_BOX)
                    txt += "\n" + oa.ocr(p, box=IR_STATUS_BOX, psm=6)
                    if not oa.ocr_alike(txt, "HTTP 404"):
                        raise Refused(f"{n}: the screen without HTTP 404 ({' '.join(txt.split())[:120]!r})")
                    return [a, b]
                res["errors"] = oa.each(o, errors, wait=90)
                s.confirm(str(res["errors"]))
            with o.step("Search with a stream address: into the favourites; Favourite on it: out again") as s:
                def search(n, r):
                    oa.press_label(r, r"^Search$", IR_NAMES)
                    time.sleep(1.0)
                    r.send(f"type {BENCH_URL}")
                    end = time.time() + 6
                    while time.time() < end and BENCH_URL not in _favs(r):
                        time.sleep(0.5)
                    if BENCH_URL not in _favs(r):
                        raise Refused(f"{n}: the address searched not in favorites.tsv")
                    t0 = time.time()
                    oa.press_label(r, r"^Favourite$", IR_NAMES)
                    said = oa.wait_msg(r, t0, r"Out of the favourites", 4)
                    if BENCH_URL in _favs(r):
                        raise Refused(f"{n}: said {said!r}, the address still in favorites.tsv")
                    return said
                res["search"] = oa.each(o, search, wait=60)
                s.confirm(str(res["search"]))
            with o.step("closed: no player left") as s:
                oa.close_both(o)
                time.sleep(2)
                left = {n: _procs(r, PLAYER) for n, r in o.r.items()}
                if any(left.values()):
                    raise Refused(f"a player after the window closed: {left}")
                s.confirm("none")
        return True, f"Internet radio offline: {res['errors']}; the address in and out: {res['search']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# names in letters the window's font has not (iradio_plain): an accented one, one in Arabic, one in Cyrillic with
# a Latin word; the addresses never answer (.invalid), nothing is played
PLAIN_STATIONS = [("Rádio Bénch Ação", "http://bench-latin.invalid/s", "Radio Bench Acao"),
                  ("راديو بنش", "http://www.bench-arabic.invalid/s",
                   "bench-arabic.invalid"),
                  ("Радио Бенч FM", "http://bench-cyrillic.invalid/s",
                   "FM (bench-cyrillic.invalid)")]


def t_iradio_plain(o):
    """Internet radio's names in the letters its font has (both radios; 2026-12-04 the X6200 showed a list of Pashto
    and Telugu names as rows of boxes): three favourites from the web page (an accented name, one in Arabic, one in
    Cyrillic with a Latin word); the app opens on them: the accented one without its accents, the Arabic one as its
    stream's host (www. dropped), the Cyrillic one as its Latin word and the host; favorites.tsv keeps the names as
    given. Nothing played; the favourites and the country put back"""
    res = {}
    try:
        with kept_each(o, FAV, CC_FILE, IR_STATUS):
            with o.step("three favourites from the web: accented, Arabic, Cyrillic") as s:
                def add(n, r):
                    oa.ssh(r, f"mkdir -p /mnt/iradio; : > {FAV}")
                    for name, url, _ in PLAIN_STATIONS:
                        _web(r, "/api/iradio", "POST", {"name": name, "url": url})
                    got = _web(r, "/api/iradio")[1].get("stations", [])
                    if [(x["name"], x["url"]) for x in got] != [(a, b) for a, b, _ in PLAIN_STATIONS]:
                        raise Refused(f"{n}: the favourites after the web's adds: {got}")
                    return len(got)
                res["added"] = oa.each(o, add)
                s.confirm(str(res["added"]))
            with o.step("the app on its favourites: plain letters, the host for the other scripts") as s:
                oa.open_both(o, 201, "Internet radio")
                time.sleep(1.5)
                out = res["rows"] = {}
                for n, r in o.r.items():
                    txt = _text(o, r, "iradio plain names", box=oa.WINDOW_BOX)[1]
                    out[n] = {want: oa.ocr_alike(txt, want) for _, _, want in PLAIN_STATIONS}
                    if not all(out[n].values()):
                        raise Refused(f"{n}: the rows {out[n]} ({' '.join(txt.split())[:200]!r})")
                s.confirm(str(out))
            with o.step("favorites.tsv keeps the names as given") as s:
                kept = {n: [ln.split("\t")[0] for ln in _favs(r).splitlines() if ln] for n, r in o.r.items()}
                if any(v != [a for a, _, _ in PLAIN_STATIONS] for v in kept.values()):
                    raise Refused(f"favorites.tsv's names {kept}")
                s.confirm("as given")
            oa.close_both(o)
        return True, f"Internet radio's names in plain letters, the host for other scripts: {res['rows']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _cache_rows(r, key):
    """A list in the helper's cache (rootfs/usr/sbin/x6100-iradio listing: country-CC, top, search-TEXT, '-mp3' on an
    image without ffmpeg): (its file, its mtime, [(name, url, codec), ...] in the list's order)"""
    out = oa.ssh(r, f"cd {IR_CACHE} 2>/dev/null && f=$(ls -t {key}.tsv {key}-mp3.tsv 2>/dev/null | head -1) && "
                    f"[ -n \"$f\" ] && echo \"$f $(date -r $f +%s)\" && head -n 150 $f; true")
    lines = out.splitlines()
    head = lines[0].split() if lines else []
    if not head:                    # no such list in the cache (a missing file once gave a line ' ')
        return None, 0, []
    rows = [x.split("\t") for x in lines[1:] if "\t" in x]
    return head[0], int(head[1]) if len(head) > 1 else 0, [(x[0], x[1], x[2] if len(x) > 2 else "") for x in rows]


def t_iradio_live(o):
    """Internet radio with the internet (both radios): no favourites: it opens on the country's stations (or the
    countries when none is chosen), the list as the helper's cache has it (by popularity, 100 at most); Country: the
    countries, one chosen by the MFK goes into /mnt/iradio/country; List steps to Most listened, then Favourites;
    Search 'jazz' lists stations; Favourite puts one in favorites.tsv and takes it out; an MP3 station played: the
    state 'playing', the header Playing, a decoder running, the base's play mode on; Stop: the player gone, then
    played again and the window closed: gone; with the window closed no player and no fetch for 2 minutes; the same
    list again within the hour from the cache (its time unchanged). Files put back"""
    _net("the Internet radio directory (radio-browser.info) and a station")
    res = {}
    try:
        with kept_each(o, FAV, CC_FILE, IR_STATUS):
            with o.step("no favourites: the app opens on the country's stations or the countries") as s:
                for r in o.r.values():
                    oa.ssh(r, f"mkdir -p /mnt/iradio; : > {FAV}")
                oa.open_both(o, 201, "Internet radio")

                def opened(n, r):
                    cc = _cc(r)
                    p, txt = _wait_text(o, r, "iradio opened", lambda t: not oa.ocr_has(t, "Loading"), 30,
                                        box=oa.WINDOW_BOX)
                    if not cc:
                        if not oa.ocr_has(txt, "Countries"):
                            raise Refused(f"{n}: no country chosen, not the countries ({' '.join(txt.split())[:120]!r})")
                        return {"cc": None}
                    f, mt, rows = _cache_rows(r, f"country-{cc}")
                    if not f:
                        df = " ".join(oa.ssh(r, "df -k /tmp | tail -1; ls /tmp/x6100-iradio 2>&1 | head -5; true").split())
                        raise Refused(f"{n}: country {cc}: the window shows a list, {IR_CACHE} has no country-{cc}.tsv "
                                      f"(/tmp full, or the image's x6100-iradio without the cache? {df[:160]})")
                    if len(rows) > 100 or not rows:
                        raise Refused(f"{n}: the cached list {f}: {len(rows)} stations")
                    seen = [nm for nm, _, _ in rows[:6] if oa.ocr_has(txt, nm[:10])]
                    if len(seen) < 2:
                        raise Refused(f"{n}: the first stations {[x[0] for x in rows[:6]]} not on the screen")
                    return {"cc": cc, "rows": len(rows), "seen": seen}
                res["open"] = oa.each(o, opened, wait=60)
                s.confirm(str(res["open"]))
            with o.step("Country: the countries, one chosen by the MFK into /mnt/iradio/country") as s:
                def country(n, r):
                    was = _cc(r)
                    oa.press_label(r, r"^Country$", IR_NAMES)
                    _wait_text(o, r, "iradio countries", lambda t: oa.ocr_has(t, "Countries"), 30)
                    oa.turn(r, "mfk", 3, IR_NAMES, rest=0.6)
                    oa.press(r, "MFK", IR_NAMES, rest=1.0)
                    end = time.time() + 20
                    now = was
                    while time.time() < end and now == was:
                        now = _cc(r)
                        time.sleep(1)
                    if now == was or not re.fullmatch(r"[A-Z]{2}", now):
                        raise Refused(f"{n}: /mnt/iradio/country {was!r} -> {now!r}")
                    return f"{was or '-'} -> {now}"
                res["country"] = oa.each(o, country, wait=60)
                s.confirm(str(res["country"]))
            with o.step("List: Most listened, then Favourites; Search 'jazz': stations") as s:
                def lists(n, r):
                    oa.press_label(r, r"^List$", IR_NAMES)
                    _wait_text(o, r, "iradio most listened", lambda t: oa.ocr_has(t, "Most listened"), 30)
                    oa.press_label(r, r"^List$", IR_NAMES)
                    _wait_text(o, r, "iradio favourites again", lambda t: oa.ocr_has(t, "Favourites"), 10)
                    oa.press_label(r, r"^Search$", IR_NAMES)
                    time.sleep(1.0)
                    r.send("type jazz")
                    _wait_text(o, r, "iradio search jazz", lambda t: oa.ocr_has(t, "Search: jazz")
                               and not oa.ocr_has(t, "Loading"), 30)
                    f, mt, rows = _cache_rows(r, "search-jazz")
                    if len(rows) < 3:
                        raise Refused(f"{n}: the search found {len(rows)} stations ({f})")
                    return {"search": len(rows), "file": f, "mtime": mt, "rows": rows}
                got = oa.each(o, lists, wait=120)
                res["search"] = {n: v["search"] for n, v in got.items()}
                s.confirm(str(res["search"]))
            with o.step("Favourite on the first found: in favorites.tsv, again: out") as s:
                def fav(n, r):
                    oa.turn(r, "mfk", -200, IR_NAMES, rest=0.6)
                    t0 = time.time()
                    oa.press_label(r, r"^Favourite$", IR_NAMES)
                    said = oa.wait_msg(r, t0, r"In the favourites: ", 4)
                    name = said.split(": ", 1)[1]
                    if name not in _favs(r):
                        raise Refused(f"{n}: said {said!r}, not in favorites.tsv")
                    t1 = time.time()
                    oa.press_label(r, r"^Favourite$", IR_NAMES)
                    oa.wait_msg(r, t1, r"Out of the favourites", 4)
                    if name in _favs(r):
                        raise Refused(f"{n}: {name!r} still in favorites.tsv")
                    return name
                res["fav"] = oa.each(o, fav, wait=40)
                s.confirm(str(res["fav"]))
            with o.step("an MP3 station played: playing, the header Playing, a decoder, play mode on; Stop: gone; "
                        "played and closed: gone") as s:
                def play(n, r):
                    rows = got[n]["rows"]
                    i = next((k for k, x in enumerate(rows) if x[2].upper() == "MP3"), None)
                    if i is None:
                        raise Refused(f"{n}: no MP3 station among the {len(rows)} found")
                    oa.turn(r, "mfk", -200, IR_NAMES, rest=0.6)
                    if i:
                        oa.turn(r, "mfk", i, IR_NAMES, rest=0.6)
                    oa.press_label(r, r"^Play$", IR_NAMES)
                    st = _ir_wait(r, r"^playing", 25, f"{rows[i][0]} played")
                    txt = _text(o, r, "iradio playing", box=oa.WINDOW_BOX)[1]
                    procs = _procs(r, PLAYER)
                    if not oa.ocr_has(txt, "Playing") or not procs:
                        raise Refused(f"{n}: playing {rows[i][0]}: header {' '.join(txt.split())[:80]!r}, players {procs}")
                    play_mode = r.state.get("play")
                    oa.press_label(r, r"^Stop$", IR_NAMES)
                    time.sleep(2.5)
                    if _procs(r, PLAYER):
                        raise Refused(f"{n}: a player after Stop: {_procs(r, PLAYER)}")
                    oa.press_label(r, r"^Play$", IR_NAMES)
                    _ir_wait(r, r"^playing", 25, "played again")
                    return {"station": rows[i][0], "state": st, "play_mode": play_mode}
                res["play"] = oa.each(o, play, wait=120)
                oa.close_both(o)
                time.sleep(2.5)
                left = {n: _procs(r, PLAYER) for n, r in o.r.items()}
                if any(left.values()):
                    raise Refused(f"a player after the window closed: {left}")
                s.confirm(str(res["play"]))
            with o.step("closed: no player, no fetch for 2 min; the same search again within the hour: from the "
                        "cache") as s:
                m0 = {n: oa.ssh(r, f"ls -l --full-time {IR_CACHE} 2>/dev/null || ls -le {IR_CACHE}; true")
                      for n, r in o.r.items()}
                time.sleep(120)
                m1 = {n: oa.ssh(r, f"ls -l --full-time {IR_CACHE} 2>/dev/null || ls -le {IR_CACHE}; true")
                      for n, r in o.r.items()}
                if m0 != m1 or any(_procs(r, r"[x]6100-iradio") for r in o.r.values()):
                    raise Refused("the helper ran with the window closed")
                oa.open_both(o, 201, "Internet radio")

                def again(n, r):
                    oa.press_label(r, r"^Search$", IR_NAMES)
                    time.sleep(1.0)
                    r.send("type jazz")
                    _wait_text(o, r, "iradio search again", lambda t: oa.ocr_has(t, "Search: jazz"), 20)
                    mt = _mtime(r, f"{IR_CACHE}/{got[n]['file']}")
                    if mt != got[n]["mtime"]:
                        raise Refused(f"{n}: the same search fetched again within the hour ({got[n]['mtime']} -> {mt})")
                    return "from the cache"
                res["cache"] = oa.each(o, again, wait=60)
                s.confirm(str(res["cache"]))
        return True, f"Internet radio: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_iradio_ear(o):
    """A station on each radio's speaker in place of the receiver, the receiver back at Stop: by ear (the owner at the
    radios, its banner), with the radio's state beside it: the base in play mode (state 'play' 1) while the station
    plays, 0 after Stop. LOOK: the owner's ear judges (the console's It passes / It fails)"""
    _net("an Internet radio station on the speaker")
    _hands("the owner listening at the radios: the station, then the receiver after Stop")
    res = {}
    try:
        with kept_each(o, FAV, IR_STATUS):
            with o.step("a station found and played on both: play mode on") as s:
                for r in o.r.values():
                    oa.ssh(r, f"mkdir -p /mnt/iradio; : > {FAV}")
                o.both({"vol": 20})
                oa.open_both(o, 201, "Internet radio")

                def play(n, r):
                    oa.press_label(r, r"^Search$", IR_NAMES)
                    time.sleep(1.0)
                    r.send("type news")
                    _wait_text(o, r, "iradio search news", lambda t: oa.ocr_has(t, "Search: news"), 30)
                    rows = _cache_rows(r, "search-news")[2]
                    i = next((k for k, x in enumerate(rows) if x[2].upper() == "MP3"), 0)
                    oa.turn(r, "mfk", -200, IR_NAMES, rest=0.5)
                    if i:
                        oa.turn(r, "mfk", i, IR_NAMES, rest=0.5)
                    oa.press_label(r, r"^Play$", IR_NAMES)
                    _ir_wait(r, r"^playing", 25, "a station played")
                    r.wait("the base in play mode", lambda: r.state.get("play") == 1, 6)
                    return rows[i][0] if rows else "?"
                res["station"] = oa.each(o, play, wait=90)
                s.confirm(str(res["station"]))
            with o.step("the owner listens: the station on both speakers (20 s)") as s:
                _banner(o, "LISTEN: A STATION ON THE SPEAKER NOW, NOT THE RECEIVER")
                time.sleep(20)
                s.confirm("asked")
            with o.step("Stop on both: play mode off; the owner listens: the receiver's noise again (15 s)") as s:
                for n, r in o.r.items():
                    oa.press_label(r, r"^Stop$", IR_NAMES)
                    r.wait("play mode off", lambda: r.state.get("play") == 0, 6)
                _banner(o, "LISTEN: THE RECEIVER'S NOISE AGAIN AFTER STOP")
                time.sleep(15)
                s.confirm("play 0")
        return None, ("by ear: a station played on both speakers (play mode 1), then Stop (play 0): the owner judges "
                      f"what they heard ({res['station']})"), res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            o.both({"vol": 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- Zello and SVXConnect: shared ----

ZELLO = {"key": "zello", "action": 202, "win": "Zello", "net": "Zello", "to_rf": "zello_to_rf",
         "to_net": "zello_to_zello", "id": "zello_id", "id_min": "zello_id_min", "limit": "zello_limit",
         "pause": "zello_pause", "tag": "Z", "badge": "ZELLO LINK", "rf_btn": r"^Zello>RF", "net_btn": r"^RF>Zello",
         "log": "/mnt/app_logs/zello.txt", "proc": r"[x]6100-zello run"}
SVX = {"key": "svx", "action": 206, "win": "SVXConnect", "net": "SVX", "to_rf": "svx_to_rf", "to_net": "svx_to_svx",
       "id": "svx_id", "id_min": "svx_id_min", "limit": "svx_limit", "pause": "svx_pause", "tag": "S",
       "badge": "SVX LINK", "rf_btn": r"^SVX>RF", "net_btn": r"^RF>SVX", "log": "/mnt/app_logs/svxconnect.txt",
       "proc": r"[s]vxconnect --stdio"}
SECRET_RX = r"password=|PRIVATE KEY|auth_token\"|refresh_token\"|BEGIN [A-Z ]*KEY"
LINKS = ("zello_to_rf", "zello_to_zello", "svx_to_rf", "svx_to_svx")


def _links_off(o):
    for r in o.r.values():
        for k in LINKS:
            try:
                if str(oa.cfg(r, k)) != "0":
                    bench.cfg_set(r, k, 0)
            except Refused:
                pass


def _btn(r, pattern, names):
    k = oa._to_label(r, pattern, names)
    return k, oa._label(r, k)


def _zello_ready(o, n, r, secs=300):
    """A Zello account, its key and a channel saved on r's web page (GET /api/zello; no secret read): asked of the
    owner on the banner and waited for when not; the first channel"""
    end = time.time() + secs
    asked = False
    while True:
        d = _web(r, "/api/zello")[1]
        if d.get("user_set") and d.get("key_set") and d.get("channels"):
            return d["channels"][0]
        if time.time() > end:
            raise Refused(f"{n}: no Zello account, key and channel on its web page within {secs} s ({d.get('channels')})")
        if not asked:
            _banner(o, f"SAVE A ZELLO ACCOUNT, KEY AND TEST CHANNEL ON {n.upper()}'S WEB PAGE (ZELLO)", [r])
            asked = True
        time.sleep(10)


def _svx_ready(o, n, r, secs=300):
    """An SVXConnect set-up with a usable certificate on r's web page (GET /api/svxconnect): asked of the owner when
    not; its settings"""
    end = time.time() + secs
    asked = False
    while True:
        d = _web(r, "/api/svxconnect", timeout=30)[1]
        if d.get("saved") and (d.get("cert") or {}).get("usable"):
            return d["conf"]
        if time.time() > end:
            raise Refused(f"{n}: no SVXConnect set-up with a usable certificate within {secs} s ({d.get('cert')})")
        if not asked:
            _banner(o, f"SET UP SVXCONNECT WITH A SIGNED CERTIFICATE AND A TEST TG ON {n.upper()}'S WEB PAGE", [r])
            asked = True
        time.sleep(10)


def _connect(o, n, r, app, secs=40):
    """r's app open and on its first channel (Zello: MFK on the first row and its press) or the reflector (SVX:
    Connect): its top line with 'online' (Zello) or 'nodes'/'TG' (SVX); the screen's text"""
    names = (app["win"],)
    if not oa.win(r).startswith(app["win"]):
        r.take_control()
        r.send(f"open {app['action']}")
        r.wait(app["win"], lambda: oa.win(r).startswith(app["win"]), 10)
        bench.settled(r, still=1.0, timeout=5.0)
    k, lbl = _btn(r, r"^(Connect|Disconnect)$", names)     # page 1; already on (the link kept it): not pressed
    if app is ZELLO:
        if lbl != "Disconnect":
            oa.turn(r, "mfk", -20, names, rest=0.6)
            oa.press(r, "MFK", names, rest=1.0)
        return _wait_text(o, r, "zello connected", lambda t: oa.ocr_has(t, "online"), secs)[1]
    if lbl != "Disconnect":
        oa.press(r, k, names, rest=1.0)
    return _wait_text(o, r, "svx connected", lambda t: oa.ocr_has(t, "nodes") or re.search(r"TG\s*\d+", t), secs)[1]


def _classic_tag(o, r, label, want):
    """r's classic screen's link badge read (voice_net.c timer_cb: shown over the main screen only)"""
    import orch_cable as oc
    oc.classic(r)
    time.sleep(1.5)
    txt = _text(o, r, label)[1]
    return all(oa.ocr_has(txt, w) for w in want), txt


# ---- zello-noaccount: the web's Test and the app's Connect refused without an account, said once ----

def t_zello_noaccount(o):
    """Zello with no account (both radios; LOOK when an account is saved: zello-account then): the web page's Test
    without a channel says 'no channel', with the bench's channel (saved from the web, Q1TST bench) 'no Zello account';
    the app's Reload channels lists it, its MFK press: the top line 'no Zello account', the helper gone at once and not
    started again in 15 s (one 'not started' line in /mnt/app_logs/zello.txt), the log without a password, key or
    token; closed: nothing left. /mnt/zello and the log put back"""
    res = {}
    names = ("Zello",)
    try:
        acc = {n: _web(r, "/api/zello")[1] for n, r in o.r.items()}
        if any(d.get("user_set") or d.get("key_set") for d in acc.values()):
            return None, f"a Zello account is saved ({ {n: d.get('user_set') for n, d in acc.items()} }): zello-account " \
                         f"tests the radios with it", acc
        _links_off(o)
        with dir_kept(o, "/mnt/zello"), kept_each(o, ZELLO["log"], home=True):
            with o.step("the web's Test: 'no channel', then with the bench's channel 'no Zello account'") as s:
                def web(n, r):
                    _web(r, "/api/zello", "POST", {"channels": []})
                    a = _web(r, "/api/zello/test", "POST", {}, timeout=40)[1]
                    _web(r, "/api/zello", "POST", {"channels": ["Q1TST bench"]})
                    b = _web(r, "/api/zello/test", "POST", {}, timeout=40)[1]
                    if a.get("ok") or "no channel" not in a.get("msg", ""):
                        raise Refused(f"{n}: Test with no channel: {a}")
                    if b.get("ok") or "no Zello account" not in b.get("msg", ""):
                        raise Refused(f"{n}: Test with a channel, no account: {b}")
                    return [a["msg"], b["msg"]]
                res["web"] = oa.each(o, web, wait=100)
                s.confirm(str(res["web"]))
            with o.step("the app: Reload channels lists it; its press: 'no Zello account', the helper gone, not "
                        "tried again, no secret in the log") as s:
                oa.open_both(o, 202, "Zello")

                def app(n, r):
                    oa.press_label(r, r"^Reload", names)
                    _wait_text(o, r, "zello channels", lambda t: oa.ocr_has(t, "Q1TST"), 10)
                    l0 = _lines(r, ZELLO["log"])
                    oa.turn(r, "mfk", -10, names, rest=0.5)
                    oa.press(r, "MFK", names, rest=3.0)
                    _wait_text(o, r, "zello no account", lambda t: oa.ocr_has(t, "no Zello account"), 10)
                    if _procs(r, ZELLO["proc"]):
                        raise Refused(f"{n}: the helper still running without an account")
                    time.sleep(15)
                    new = _tail(r, ZELLO["log"], l0)
                    tries = len(re.findall(r"not started: no Zello account", new))
                    if tries != 1 or _procs(r, ZELLO["proc"]):
                        raise Refused(f"{n}: in 15 s the log has {tries} 'not started' lines ({new.strip()[-160:]!r})")
                    sec = oa.ssh(r, f"grep -cE '{SECRET_RX}' {ZELLO['log']} 2>/dev/null; true").strip()
                    if sec not in ("", "0"):
                        raise Refused(f"{n}: {sec} lines of the log look like a secret")
                    return new.strip()[-80:]
                res["app"] = oa.each(o, app, wait=90)
                oa.close_both(o)
                left = {n: _procs(r, ZELLO["proc"]) for n, r in o.r.items()}
                if any(left.values()):
                    raise Refused(f"the helper after the app closed: {left}")
                s.confirm(str(res["app"]))
        return True, f"Zello without an account: the web's Test {res['web']}; the app {res['app']}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _links_off(o)
        oa.home_both(o)


# ---- zello-account: Test, Connect, a message, the link's refusals off the bands, the link kept, the lifecycle ----

def t_zello_account(o):
    """Zello with the owner's account and test channel on both radios (asked on the banner when not saved): the web's
    Test 'channel, N online'; the app on the first channel: the top line with 'online', zello.txt 'logged on'; a
    message from the owner's phone: 'Talking now: NAME' on both; Talk with no hand mic speaking: 'No audio: talking on
    Zello uses the hand mic' after 3 s; Zello>RF on 27.185 AM (CB, receive only, nothing able to key: TX outside the
    bands off): 'Zello>RF: No ham band' and on the classic screen 'Z>RF(no ham band)', never keyed; RF>Zello on a
    broadcast frequency: 'RF>Zello: No ham band', 'RF>Z(no ham band)', nothing sent ('talking' not in the log); on
    14.200 with RF>Zello (SQL 60, the cable quiet): ESC says 'Zello link stays on', the classic screen 'ZELLO LINK
    RF>Z', the helper kept; Disconnect stops it; a GUI restart with the link on: no helper after it, the switch kept;
    ESC with no link: the helper gone, 'end: the app closed'; no secret in the log. Every link put back off"""
    _net("Zello's channel API (zello.io) with the owner's account")
    _hands("a Zello account and test channel saved on both radios' web page, the owner's phone on that channel")
    res = {}
    names = ("Zello",)
    import orch_cable as oc
    try:
        if any(str(oa.cfg(r, "tx_outside_bands")) != "0" for r in o.r.values()):
            raise Refused("TX outside ham bands is on: the CB check is not made with it")
        _links_off(o)
        ch = {n: _zello_ready(o, n, r) for n, r in o.r.items()}
        with kept_each(o, ZELLO["log"], home=True):
            with o.step("the web's Test: 'channel, N online'") as s:
                def test(n, r):
                    d = _web(r, "/api/zello/test", "POST", {}, timeout=40)[1]
                    if not d.get("ok") or not re.search(r", \d+ online$", d.get("msg", "")):
                        raise Refused(f"{n}: Test: {d}")
                    return d["msg"]
                res["test"] = oa.each(o, test, wait=60)
                s.confirm(str(res["test"]))
            with o.step("the app on the first channel: 'online', zello.txt 'logged on'") as s:
                l0 = {n: _lines(r, ZELLO["log"]) for n, r in o.r.items()}

                def join(n, r):
                    txt = _connect(o, n, r, ZELLO)
                    if not oa.ocr_has(txt, ch[n]):
                        raise Refused(f"{n}: the top line without the channel {ch[n]!r}")
                    new = _tail(r, ZELLO["log"], l0[n])
                    if "logged on" not in new or not _procs(r, ZELLO["proc"]):
                        raise Refused(f"{n}: zello.txt after the connect: {new.strip()[-160:]!r}")
                    return " ".join(txt.split())[:60]
                res["join"] = oa.each(o, join, wait=90)
                s.confirm(str(res["join"]))
            with o.step("a message from the owner's phone: 'Talking now: NAME' on both") as s:
                text = f"SEND A ZELLO MESSAGE ON {ch[H.A].upper()} NOW (10 S)"
                _banner(o, text)

                def talker(n, r):
                    txt = _wait_text(o, r, "zello talker", lambda t: oa.ocr_has(t, "Talking now"), 240, every=2.0,
                                     banner=text)[1]
                    m = re.search(r"Talking now:?\s*(\S+)", " ".join(txt.split()), re.I)
                    return m.group(1) if m else "?"
                res["talker"] = oa.each(o, talker, wait=260)
                s.confirm(str(res["talker"]))
            with o.step("Talk with nobody at the hand mic: 'No audio' after 3 s; stopped") as s:
                def quiet(n, r):
                    t0 = time.time()
                    oa.press_label(r, r"^Talk$", names)
                    said = oa.wait_msg(r, t0, r"No audio: talking on Zello uses the hand mic", 8)
                    oa.press_label(r, r"^Stop", names)
                    return said
                res["no_audio"] = oa.each(o, quiet, wait=40)
                s.confirm(str(res["no_audio"]))
            with o.step("Zello>RF on 27.185 AM (receive only): 'No ham band', 'Z>RF(no ham band)', never keyed") as s:
                o.both({"sql": 10})
                t0 = time.time()
                o.both({"freq": 27185000, "mode": 6})
                try:
                    def cb(n, r):
                        bench.cfg_set(r, "zello_to_rf", 1)
                        time.sleep(1.5)
                        k, lbl = _btn(r, r"^Zello>RF", names)
                        if "No ham band" not in lbl:
                            raise Refused(f"{n}: on 27.185 Zello>RF reads {lbl!r}")
                        r.send("close")
                        r.wait("Zello closed, the link kept", lambda: not oa.win(r).startswith("Zello"), 6)
                        ok, txt = _classic_tag(o, r, "zello cb tag", ["Z>RF", "no ham band"])
                        if not ok:
                            raise Refused(f"{n}: the main screen without 'Z>RF(no ham band)' "
                                          f"({' '.join(txt.split())[:120]!r})")
                        return lbl
                    res["cb"] = oa.each(o, cb, wait=60)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "zello_to_rf", 0)      # off before any ham band again
                    keyed = {n: len(oc.tx_spans(r, t0)) for n, r in o.r.items()}
                    o.both({"freq": 9650000, "mode": 6})        # a broadcast frequency: no ham band either
                if any(keyed.values()):
                    raise Refused(f"keyed on CB: {keyed}")
                s.confirm(str(res["cb"]))
            with o.step("RF>Zello on 9.650 AM (broadcast): 'No ham band', 'RF>Z(no ham band)', nothing sent") as s:
                l1 = {n: _lines(r, ZELLO["log"]) for n, r in o.r.items()}
                try:
                    def bc(n, r):
                        _connect(o, n, r, ZELLO)
                        bench.cfg_set(r, "zello_to_zello", 1)
                        time.sleep(3)
                        k, lbl = _btn(r, r"^RF>Zello", names)
                        if "No ham band" not in lbl:
                            raise Refused(f"{n}: on 9.650 RF>Zello reads {lbl!r}")
                        r.send("close")
                        r.wait("Zello closed", lambda: not oa.win(r).startswith("Zello"), 6)
                        ok, txt = _classic_tag(o, r, "zello bc tag", ["RF>Z", "no ham band"])
                        if not ok:
                            raise Refused(f"{n}: the main screen without 'RF>Z(no ham band)'")
                        time.sleep(10)
                        new = _tail(r, ZELLO["log"], l1[n])
                        if "talking" in new:
                            raise Refused(f"{n}: something sent to the channel off the bands: {new.strip()[-120:]!r}")
                        return lbl
                    res["bc"] = oa.each(o, bc, wait=90)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "zello_to_zello", 0)
                s.confirm(str(res["bc"]))
            with o.step("14.200 USB, RF>Zello, SQL 60: ESC 'Zello link stays on', 'ZELLO LINK RF>Z', the helper kept; "
                        "Disconnect stops it") as s:
                o.both({"freq": 14200000, "mode": 2, "sql": 60})

                def persist(n, r):
                    _connect(o, n, r, ZELLO)
                    bench.cfg_set(r, "zello_to_zello", 1)
                    t0 = time.time()
                    r.send("close")
                    said = oa.wait_msg(r, t0, r"Zello link stays on", 5)
                    ok, txt = _classic_tag(o, r, "zello link tag", ["ZELLO LINK", "RF>Z"])
                    if not ok or not _procs(r, ZELLO["proc"]):
                        raise Refused(f"{n}: after ESC: badge {ok}, helper {_procs(r, ZELLO['proc'])}")
                    _connect(o, n, r, ZELLO)
                    oa.press_label(r, r"^Disconnect$", names)
                    time.sleep(3)
                    if _procs(r, ZELLO["proc"]):
                        raise Refused(f"{n}: the helper after Disconnect")
                    return said
                res["persist"] = oa.each(o, persist, wait=120)
                s.confirm(str(res["persist"]))
            with o.step("the link on, each GUI restarted (planned): no helper after it, the switch kept") as s:
                for n, r in _both(o):
                    _connect(o, n, r, ZELLO)
                    r.send("close")
                    time.sleep(2)
                    _restart(o, n, "Zello: nothing connected at the start")
                    time.sleep(8)
                    if _procs(r, ZELLO["proc"]):
                        raise Refused(f"{n}: the Zello helper running after the restart")
                    if str(oa.cfg(r, "zello_to_zello")) != "1":
                        raise Refused(f"{n}: RF>Zello not kept over the restart")
                    bench.cfg_set(r, "zello_to_zello", 0)
                s.confirm("none started, the switch kept")
            with o.step("no link: ESC ends the session ('end: the app closed'), no secret in the log") as s:
                def life(n, r):
                    _connect(o, n, r, ZELLO)
                    l2 = _lines(r, ZELLO["log"])
                    r.send("close")
                    time.sleep(3)
                    new = _tail(r, ZELLO["log"], l2)
                    if _procs(r, ZELLO["proc"]) or "end: the app closed" not in new:
                        raise Refused(f"{n}: after ESC: helper {_procs(r, ZELLO['proc'])}, log {new.strip()[-120:]!r}")
                    sec = oa.ssh(r, f"grep -cE '{SECRET_RX}' {ZELLO['log']} 2>/dev/null; true").strip()
                    if sec not in ("", "0"):
                        raise Refused(f"{n}: {sec} lines of zello.txt look like a secret")
                    return "closed"
                res["life"] = oa.each(o, life, wait=90)
                s.confirm(str(res["life"]))
        return True, f"Zello with the account: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _links_off(o)
        try:
            o.both({"sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- zello-messages: the hand mic's message, a station ducked under a message (by ear) ----

def t_zello_messages(o):
    """Zello with the owner at the radios: the owner holds the X6100's PTT key and speaks into its hand mic: zello.txt
    'talking' then 'talk ended', the X6200 on the same channel shows 'Talking now'; an Internet radio station playing
    on the X6200 with RF>Zello keeping it on the channel (SQL 60, the cable quiet), a message from the owner's phone:
    pictures during and after. LOOK: the message on the phone and the station dropping out and back are the owner's
    to hear"""
    _net("Zello's channel API with the owner's account, an Internet radio station")
    _hands("the owner at the X6100's hand mic and with the phone on the test channel")
    res = {}
    A, B = o.r[H.A], o.r[H.B]
    try:
        _links_off(o)
        ch = {n: _zello_ready(o, n, r) for n, r in o.r.items()}
        with kept_each(o, ZELLO["log"], FAV, IR_STATUS, home=True):
            with o.step("both on the channel; the owner talks on the X6100 (PTT key, hand mic): 'talking' in its "
                        "log, 'Talking now' on the X6200") as s:
                for n, r in o.r.items():
                    _connect(o, n, r, ZELLO)
                l0 = _lines(A, ZELLO["log"])
                text = "HOLD THE X6100'S PTT KEY AND SPEAK INTO ITS HAND MIC FOR 5 S"
                _banner(o, text)
                end = time.time() + 240
                while time.time() < end and "talking" not in _tail(A, ZELLO["log"], l0):
                    time.sleep(1)
                if "talking" not in _tail(A, ZELLO["log"], l0):
                    raise Refused("x6100: no 'talking' in zello.txt within 4 min")
                _wait_text(o, B, "zello b hears a", lambda t: oa.ocr_has(t, "Talking now"), 20, every=1.5,
                           banner=text)
                end = time.time() + 60
                while time.time() < end and "talk ended" not in _tail(A, ZELLO["log"], l0):
                    time.sleep(1)
                res["hand_mic"] = _tail(A, ZELLO["log"], l0).strip()[-160:]
                s.confirm(res["hand_mic"])
            with o.step("the X6200: RF>Zello keeps it on the channel, a station plays; a message from the phone: "
                        "pictures during and after") as s:
                o.both({"freq": 14200000, "mode": 2, "sql": 60, "vol": 20})
                bench.cfg_set(B, "zello_to_zello", 1)
                B.send("close")
                time.sleep(2)
                B.send("open 201")
                B.wait("Internet radio", lambda: oa.win(B).startswith("Internet radio"), 10)
                oa.ssh(B, f"mkdir -p /mnt/iradio; : > {FAV}")
                oa.press_label(B, r"^Search$", IR_NAMES)
                time.sleep(1.0)
                B.send("type news")
                _wait_text(o, B, "iradio news", lambda t: oa.ocr_has(t, "Search: news"), 30)
                oa.press_label(B, r"^Play$", IR_NAMES)
                _ir_wait(B, r"^playing", 25, "a station played")
                text = f"SEND A 10 S ZELLO MESSAGE ON {ch[H.B].upper()}: LISTEN TO THE X6200'S STATION"
                _banner(o, text)
                time.sleep(25)
                res["ducked"] = [oa.shot(o, B, "station during the message"), oa.shot(o, B, "station after")]
                s.confirm("pictures taken")
        return None, ("the owner's message from the X6100's hand mic reached the channel (the X6200 showed it); the "
                      "station under a message: by ear (pictures kept)"), res
    except Refused as e:
        return False, str(e), res
    finally:
        _links_off(o)
        try:
            o.both({"vol": 0, "sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- zello-links / svx-links: the Simplex repeater over the cable, one radio sending ----

F_LINK_USB = 14230000
F_LINK_FM = 29620000


def _ptt_over(o, r, secs, watch):
    """r keyed by the remote's PTT lease for secs (its own carrier in FM), then let go"""
    hold = o.hold()
    end = time.time() + secs
    r.send(f"key PTT 1 {hold}")
    while time.time() < end and not watch.why:
        time.sleep(0.8)
        r.send(f"key PTT 1 {hold}")
    r.send("key PTT 0")
    r.wait("off the air", lambda: not r.tx, 4)


def _ensure_pwr(r):
    r.send(f"set pwr {int(round(H.W * 10))}")
    r.wait("0.1 W", lambda: abs(r.pwr() - H.W) < 0.05, 4)


def links_cable(o, s, l, app):
    """The app's Simplex repeater on s (the link radio, the only one its relays key) with l the other end of the
    cable: Zello>RF / SVX>RF relays a message from the network at 0.1 W on 14.230 USB (s keyed, 't' 1 W at most, l's
    meter up), the CW ID owed at its end decoded by l in CW 800 Hz above (declared); the operator's PTT during a relay
    unkeys it and it stays off for the rest of that message; RF>Net: l's carrier (29.620 NFM, 5 s) opens s's squelch
    and goes to the network (Zello: 'talking' and 'talk ended' 5-9 s apart in zello.txt; SVX: 'Talking on TG' on s's
    screen). A message held while l keys into s is not tried: were the hold to fail, both radios would be keyed"""
    S, L = o.r[s], o.r[l]
    res = {}
    import orch_cable as oc
    ready = _zello_ready if app is ZELLO else _svx_ready
    try:
        H.test_calls(o)
        _links_off(o)
        ready(o, s, S)
        with oa.cfg_kept(S, {app["id"]: 1, app["limit"]: 30, app["pause"]: 3}), kept_each(o, app["log"], home=True):
            with o.step(f"{s}: the link's settings read; both on 14.230 USB, SQL 20, {s} at 0.1 W and connected") as s1:
                res["settings"] = {k: oa.cfg(S, app[k]) for k in ("id", "id_min", "limit", "pause")}
                o.both({"freq": F_LINK_USB, "mode": 2, "sql": 20})
                _ensure_pwr(S)
                _connect(o, s, S, app)
                bench.cfg_set(S, app["to_rf"], 1)
                t0 = time.time()
                S.send("close")
                oa.wait_msg(S, t0, rf"{app['win']} link stays on", 5)
                oc.classic(S)
                s1.confirm(str(res["settings"]))
            with o.step(f"a message relayed by {s} at 0.1 W, {l} hears it; the CW ID at its end decoded by {l}") as s2:
                cw0 = len(L.cw)
                with bench.apart({"freq": 800, "mode": (2, 4), "filter": bench.STEPPED},
                                 f"{app['key']}-links: {l} in CW 800 Hz above (its CW filter), the link's CW ID tone "
                                 f"on its key tone"):
                    bench.ensure(L, {"freq": F_LINK_USB + 800, "mode": 4})
                    with oc.session(o, f"{app['key']} link relay {s}", [s], F_LINK_USB) as watch:
                        oc.role(o, s)
                        text = (f"SEND AN 8 S {'ZELLO MESSAGE' if app is ZELLO else 'OVER ON THE TEST TG'} NOW "
                                f"(THE {s.upper()} RELAYS IT)")
                        _banner(o, text)
                        t_ask = time.time()
                        S.wait("the link keyed by a message", lambda: S.tx or watch.why, 240)
                        t_on = time.time()
                        S.wait("the relay's end", lambda: not S.tx or watch.why, 15)
                        t_off = time.time()
                        w = [x[1] for x in oc.t_frames(S, t_on, t_off)]
                        before = oc.meters(L, max(t_ask, t_on - 4), t_on - 0.5)
                        during = oc.meters(L, t_on + 0.5, t_off - 0.5)
                        time.sleep(4)
                    heard = " ".join(L.cw[cw0:].split()).upper()
                    bench.ensure(L, {"freq": F_LINK_USB, "mode": 2})
                call = (oa.cfg(S, "callsign") or "").upper()
                rise = (_median(during) or -200) - (_median(before) or -200)
                res["relay"] = {"s": round(t_off - t_on, 1), "w_max": max(w) if w else None, "rise_db": round(rise, 1),
                                "cw": heard[-60:]}
                if not w or max(w) > 1.0:
                    raise Refused(f"{s}: the relay's power {max(w) if w else 'not read'} W (1 W at most)")
                if rise < 10:
                    raise Refused(f"{l}: its meter rose {rise:.1f} dB with the relay")
                if call and oa.squash(call) not in oa.squash(heard):
                    raise Refused(f"{l}: the CW ID {call} not decoded after the relay ({heard[-80:]!r})")
                s2.confirm(str(res["relay"]))
            with o.step(f"a second message: the operator's PTT on {s} during its relay unkeys it, off for the rest") as s3:
                with oc.session(o, f"{app['key']} link yields {s}", [s], F_LINK_USB) as watch:
                    oc.role(o, s)
                    text = f"SEND A 12 S {'ZELLO MESSAGE' if app is ZELLO else 'OVER'} NOW"
                    _banner(o, text)
                    S.wait("the link keyed by a message", lambda: S.tx or watch.why, 240)
                    time.sleep(2.0)
                    hold = o.hold()
                    S.send(f"key PTT 1 {hold}")
                    time.sleep(1.0)
                    S.send("key PTT 0")
                    S.wait("unkeyed after the PTT", lambda: not S.tx or watch.why, 3)
                    t_rel = time.time()
                    time.sleep(6)
                    again = oc.tx_spans(S, t_rel + 0.3)
                if again:
                    raise Refused(f"{s}: keyed again after the operator's PTT within the same message: {again}")
                res["yields"] = "unkeyed by the PTT, off for the rest of the message"
                s3.confirm(res["yields"])
            with o.step(f"RF>{app['net']}: {l}'s carrier (29.620 NFM, 5 s) opens {s}'s squelch, goes to the "
                        f"network") as s4:
                bench.cfg_set(S, app["to_rf"], 0)
                o.both({"freq": F_LINK_FM, "mode": 7, "sql": 20})
                bench.cfg_set(S, app["to_net"], 1)
                _ensure_pwr(L)
                oc.classic(L)
                l0 = _lines(S, app["log"])
                with oc.session(o, f"{app['key']} rf>net {l}", [l], F_LINK_FM) as watch:
                    oc.role(o, l)
                    if app is SVX:
                        S.send(f"open {app['action']}")
                        S.wait(app["win"], lambda: oa.win(S).startswith(app["win"]), 10)
                    t_k = time.time()
                    _ptt_over(o, L, 5, watch)
                    if app is SVX:
                        txt = _text(o, S, "svx rf to tg")[1]
                        if not oa.ocr_has(txt, "Talking on"):
                            raise Refused(f"{s}: no 'Talking on TG' while {l} keyed ({' '.join(txt.split())[:100]!r})")
                    time.sleep(4)
                if app is ZELLO:
                    new = _tail(S, app["log"], l0)
                    m = re.findall(r"(\d\d):(\d\d):(\d\d)[^\n]*\b(talking|talk ended)", new)
                    secs = [int(h) * 3600 + int(mi) * 60 + int(se) for h, mi, se, _ in m]
                    if len(m) < 2 or m[0][3] != "talking" or not 4 <= secs[-1] - secs[0] <= 10:
                        raise Refused(f"{s}: zello.txt after {l} keyed 5 s: {new.strip()[-160:]!r}")
                    res["rf_net"] = f"message {secs[-1] - secs[0]} s"
                else:
                    res["rf_net"] = "Talking on TG while keyed"
                res["rf_net_at"] = round(t_k)
                bench.cfg_set(S, app["to_net"], 0)
                s4.confirm(res["rf_net"])
        return True, f"{app['net']} link {s}>{l}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _links_off(o)
        for r in o.r.values():
            r.stop()
        try:
            o.both({"freq": F_LINK_USB, "mode": 2, "sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


def t_zello_links(o, s, l):
    _net("Zello's channel API with the owner's account, its Simplex repeater over the cable")
    _hands("the owner's phone on the test channel, sending the messages the banner asks for")
    return links_cable(o, s, l, ZELLO)


def t_svx_links(o, s, l):
    _net("the SVXReflector with the owner's certificate, its Simplex repeater over the cable")
    _hands("the owner's word that the selected talkgroup is a test TG, and overs sent on it as the banner asks")
    return links_cable(o, s, l, SVX)


# ---- svx-offline: not set up, then a bench set-up without a certificate ----

SVX_DIR = "/mnt/svxconnect"
SVX_NAMES = ("SVXConnect",)


def t_svx_offline(o):
    """SVXConnect with nothing set up (both radios; LOOK when the owner's set-up is saved: svx-account then): Connect
    says 'set up the reflector on the radio's web page first'; a bench set-up saved from the web page (the test call,
    a reflector name that resolves nowhere, TG 8; no certificate): Connect: the top line 'No certificate: request one
    on the web page'; SVX>RF on 27.185 AM (receive only, nothing able to key): 'SVX>RF: No ham band', never keyed;
    the logs (svxconnect.txt, svxconnect-enroll.txt where there) hold no key; Disconnect and closed: no helper.
    /mnt/svxconnect and the log put back"""
    res = {}
    import orch_cable as oc
    try:
        st = {n: _web(r, "/api/svxconnect", timeout=30)[1] for n, r in o.r.items()}
        if any(d.get("saved") for d in st.values()):
            return None, "an SVXConnect set-up is saved: svx-account tests the radios with it", st
        if any(str(oa.cfg(r, "tx_outside_bands")) != "0" for r in o.r.values()):
            raise Refused("TX outside ham bands is on: the CB check is not made with it")
        _links_off(o)
        with dir_kept(o, SVX_DIR), kept_each(o, SVX["log"], home=True):
            try:
                with o.step("Connect without a set-up: 'set up the reflector on the radio's web page first'") as s:
                    oa.open_both(o, 206, "SVXConnect")

                    def bare(n, r):
                        t0 = time.time()
                        oa.press_label(r, r"^Connect$", SVX_NAMES)
                        return oa.wait_msg(r, t0, r"set up the reflector on the radio's web page first", 4)
                    res["bare"] = oa.each(o, bare)
                    oa.close_both(o)
                    s.confirm(str(res["bare"]))
                with o.step("a bench set-up from the web, no certificate: Connect: 'No certificate'") as s:
                    def setup(n, r):
                        call = H.TEST_CALLS[n]
                        _web(r, "/api/svxconnect", "POST", {"callsign": call, "email": "bench@example.com",
                                                            "reflector": "reflector.invalid", "port": 5300,
                                                            "switchable": "8", "monitored": "", "default_tg": 0},
                             timeout=30)
                        d = _web(r, "/api/svxconnect", timeout=30)[1]
                        if (d.get("cert") or {}).get("usable"):
                            raise Refused(f"{n}: a usable certificate with the bench's set-up?")
                        return (d.get("cert") or {}).get("status")
                    res["cert"] = oa.each(o, setup, wait=60)
                    oa.open_both(o, 206, "SVXConnect")

                    def nocert(n, r):
                        oa.press_label(r, r"^Connect$", SVX_NAMES)
                        txt = _wait_text(o, r, "svx no certificate", lambda t: oa.ocr_has(t, "No certificate"), 20)[1]
                        return " ".join(txt.split())[:80]
                    res["nocert"] = oa.each(o, nocert, wait=40)
                    s.confirm(str(res["nocert"]))
                with o.step("SVX>RF on 27.185 AM (receive only): 'SVX>RF: No ham band', never keyed") as s:
                    o.both({"sql": 10})
                    t0 = time.time()
                    o.both({"freq": 27185000, "mode": 6})
                    try:
                        def cb(n, r):
                            bench.cfg_set(r, "svx_to_rf", 1)
                            time.sleep(1.5)
                            k, lbl = _btn(r, r"^SVX>RF", SVX_NAMES)
                            if "No ham band" not in lbl:
                                raise Refused(f"{n}: on 27.185 SVX>RF reads {lbl!r} (the session running? "
                                              f"{_procs(r, SVX['proc'])})")
                            return lbl
                        res["cb"] = oa.each(o, cb, wait=40)
                    finally:
                        for r in o.r.values():
                            bench.cfg_set(r, "svx_to_rf", 0)
                        keyed = {n: len(oc.tx_spans(r, t0)) for n, r in o.r.items()}
                        o.both({"freq": 14200000, "mode": 2})
                    if any(keyed.values()):
                        raise Refused(f"keyed on CB: {keyed}")
                    s.confirm(str(res["cb"]))
                with o.step("the logs hold no key; Disconnect and closed: no helper") as s:
                    def logs(n, r):
                        out = {}
                        for f in (SVX["log"], "/mnt/app_logs/svxconnect-enroll.txt"):
                            here = oa.ssh(r, f"[ -f {f} ] && echo yes; true").strip() == "yes"
                            sec = oa.ssh(r, f"grep -cE '{SECRET_RX}' {f} 2>/dev/null; true").strip() if here else ""
                            if sec not in ("", "0"):
                                raise Refused(f"{n}: {f}: {sec} lines look like a key")
                            out[os.path.basename(f)] = here
                        k = oa.fkey_of(r, r"^Disconnect$")
                        if k:
                            oa.press(r, k, SVX_NAMES)
                        return out
                    res["logs"] = oa.each(o, logs)
                    oa.close_both(o)
                    time.sleep(3)
                    left = {n: _procs(r, SVX["proc"]) for n, r in o.r.items()}
                    if any(left.values()):
                        raise Refused(f"svxconnect after the app closed: {left}")
                    s.confirm(str(res["logs"]))
            finally:
                _links_off(o)
                oa.home_both(o)
        return True, f"SVXConnect without a set-up: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- svx-account: the reflector with the owner's certificate ----

def _svx_tg(txt):
    """The top line's talkgroup ('TG 8' or 'TG 8 locked') read from the screen's text: (tg, locked)"""
    m = re.search(r"TG\s*(\d+)(\s*locked)?", " ".join(txt.split()), re.I)
    return (int(m.group(1)), bool(m.group(2))) if m else (None, False)


def t_svx_account(o):
    """SVXConnect with the owner's set-up and certificate on both radios (asked on the banner when not): Connect: the
    top line with the reflector, the talkgroup and 'nodes'; MFK on another switchable talkgroup and its press: the top
    line's TG moves; Lock: 'locked'; Talk with nobody at the hand mic: 'No audio' after 3 s; the owner talks on the
    X6100 (PTT key, hand mic): the X6200's Recent lists the X6100's call; overs on the selected TG ('Talking now',
    Recent fills, the X6200's log grows); a talker on a monitored +++ talkgroup pulls the selection over (unlocked),
    locked it stays; SVX>RF on 27.185 AM: 'No ham band', never keyed; RF>SVX on 14.200 (SQL 60, quiet): ESC 'SVXConnect
    link stays on', 'SVX LINK RF>S', svxconnect kept, Disconnect stops it, a GUI restart starts none; the logs (the
    session's and the enrolment's) hold no key"""
    _net("the SVXReflector with the owner's certificate")
    _hands("SVXConnect set up with signed certificates on both radios, the owner at the X6100's hand mic")
    res = {}
    import orch_cable as oc
    try:
        if any(str(oa.cfg(r, "tx_outside_bands")) != "0" for r in o.r.values()):
            raise Refused("TX outside ham bands is on: the CB check is not made with it")
        _links_off(o)
        conf = {n: _svx_ready(o, n, r) for n, r in o.r.items()}
        with kept_each(o, SVX["log"], home=True):
            with o.step("Connect on both: the reflector, the TG, nodes") as s:
                oa.open_both(o, 206, "SVXConnect")
                res["connect"] = oa.each(o, lambda n, r: " ".join(_connect(o, n, r, SVX).split())[:80], wait=80)
                s.confirm(str(res["connect"]))
            with o.step("the X6100: MFK on another switchable TG and its press: the TG moves; Lock: locked") as s:
                A = o.r[H.A]
                tg0 = _svx_tg(_text(o, A, "svx tg before")[1])[0]
                sw = [int(x.rstrip("+")) for x in re.split(r"[,\s]+", conf[H.A].get("switchable", "")) if x.strip()]
                if len(sw) < 2:
                    raise Refused(f"x6100: one switchable talkgroup only ({sw}): another needed for the test")
                moved = None
                for step in range(1, 8):
                    oa.turn(A, "mfk", 1, SVX_NAMES, rest=0.6)
                    oa.press(A, "MFK", SVX_NAMES, rest=1.5)
                    tg = _svx_tg(_text(o, A, "svx tg pressed")[1])[0]
                    if tg and tg != tg0:
                        moved = tg
                        break
                if not moved:
                    raise Refused(f"x6100: the selected TG stayed {tg0} through 7 rows")
                oa.press_label(A, r"^Lock", SVX_NAMES)
                tg, locked = _svx_tg(_text(o, A, "svx locked")[1])
                if not locked:
                    raise Refused("x6100: Lock pressed, the top line not 'locked'")
                oa.press_label(A, r"^Lock", SVX_NAMES)
                res["tg"] = f"{tg0} -> {moved}, locked"
                s.confirm(res["tg"])
            with o.step("Talk with nobody speaking: 'No audio' after 3 s") as s:
                def quiet(n, r):
                    t0 = time.time()
                    oa.press_label(r, r"^Talk$", SVX_NAMES)
                    said = oa.wait_msg(r, t0, r"No audio: talking on SVXConnect uses the hand mic", 8)
                    oa.press_label(r, r"^Stop", SVX_NAMES)
                    return said
                res["no_audio"] = oa.each(o, quiet, wait=40)
                s.confirm(str(res["no_audio"]))
            with o.step("the owner talks on the X6100: the X6200's Recent lists its call") as s:
                A, B = o.r[H.A], o.r[H.B]
                tg_a = _svx_tg(_text(o, A, "svx a tg")[1])[0]
                for _ in range(8):                      # the X6200 on the X6100's talkgroup
                    if _svx_tg(_text(o, B, "svx b tg")[1])[0] == tg_a:
                        break
                    oa.turn(B, "mfk", 1, SVX_NAMES, rest=0.6)
                    oa.press(B, "MFK", SVX_NAMES, rest=1.5)
                text = "HOLD THE X6100'S PTT KEY AND SPEAK INTO ITS HAND MIC FOR 5 S"
                _banner(o, text)
                call = conf[H.A].get("callsign", "")
                _wait_text(o, B, "svx recent", lambda t: oa.ocr_has(t, "Recent") and oa.ocr_has(t, call), 240,
                           every=2.0, banner=text)
                res["hand_mic"] = f"{call} in the X6200's Recent on TG {tg_a}"
                s.confirm(res["hand_mic"])
            with o.step("overs on the selected TG: 'Talking now', Recent, the log grows") as s:
                l0 = {n: _lines(r, SVX["log"]) for n, r in o.r.items()}
                text = "TALK ON THE TEST TG FROM ANOTHER CLIENT (OR WAIT FOR TRAFFIC)"
                _banner(o, text)

                def overs(n, r):
                    txt = _wait_text(o, r, "svx talker", lambda t: oa.ocr_has(t, "Talking now"), 600, every=2.0,
                                     banner=text)[1]
                    time.sleep(10)
                    grew = _lines(r, SVX["log"]) > l0[n]
                    if not grew:
                        raise Refused(f"{n}: svxconnect.txt did not grow with an over")
                    m = re.search(r"Talking now:?\s*(\S+)", " ".join(txt.split()), re.I)
                    return m.group(1) if m else "?"
                res["overs"] = oa.each(o, overs, wait=640)
                s.confirm(str(res["overs"]))
            with o.step("a talker on a monitored +++ TG pulls the selection over; locked it stays") as s:
                A = o.r[H.A]
                pri = [int(x.rstrip("+")) for x in re.split(r"[,\s]+", conf[H.A].get("monitored", "")) if
                       x.strip().endswith("+++")]
                if not pri:
                    raise Refused("x6100: no monitored talkgroup with +++ in its set-up")
                text = f"TALK ON TG {pri[0]} FROM ANOTHER CLIENT (A +++ MONITORED TG)"
                _banner(o, text)
                txt = _wait_text(o, A, "svx priority talker", lambda t: re.search(rf"Talking now.*TG\s*{pri[0]}\b",
                                 " ".join(t.split()), re.I), 600, every=2.0, banner=text)[1]
                tg = _svx_tg(txt)[0]
                if tg != pri[0]:
                    raise Refused(f"x6100: a talker on TG {pri[0]} (+++), the selection {tg}")
                res["pull"] = f"pulled to {pri[0]}"
                s.confirm(res["pull"])
            with o.step("SVX>RF on 27.185 AM (receive only): 'No ham band', never keyed") as s:
                o.both({"sql": 10})
                t0 = time.time()
                o.both({"freq": 27185000, "mode": 6})
                try:
                    def cb(n, r):
                        bench.cfg_set(r, "svx_to_rf", 1)
                        time.sleep(1.5)
                        return _btn(r, r"^SVX>RF", SVX_NAMES)[1]
                    res["cb"] = oa.each(o, cb, wait=40)
                finally:
                    for r in o.r.values():
                        bench.cfg_set(r, "svx_to_rf", 0)
                    keyed = {n: len(oc.tx_spans(r, t0)) for n, r in o.r.items()}
                    o.both({"freq": 14200000, "mode": 2})
                if any(keyed.values()) or not all("No ham band" in v for v in res["cb"].values()):
                    raise Refused(f"on CB: SVX>RF {res['cb']}, keyed {keyed}")
                s.confirm(str(res["cb"]))
            with o.step("RF>SVX, SQL 60: ESC 'SVXConnect link stays on', 'SVX LINK RF>S', kept; Disconnect stops it; "
                        "a restart starts none") as s:
                o.both({"freq": 14200000, "mode": 2, "sql": 60})

                def persist(n, r):
                    bench.cfg_set(r, "svx_to_svx", 1)
                    t0 = time.time()
                    r.send("close")
                    said = oa.wait_msg(r, t0, r"SVXConnect link stays on", 5)
                    ok, txt = _classic_tag(o, r, "svx link tag", ["SVX LINK", "RF>S"])
                    if not ok or not _procs(r, SVX["proc"]):
                        raise Refused(f"{n}: after ESC: badge {ok}, helper {_procs(r, SVX['proc'])}")
                    r.send("open 206")
                    r.wait("SVXConnect", lambda: oa.win(r).startswith("SVXConnect"), 10)
                    oa.press_label(r, r"^Disconnect$", SVX_NAMES)
                    time.sleep(3)
                    if _procs(r, SVX["proc"]):
                        raise Refused(f"{n}: svxconnect after Disconnect")
                    return said
                res["persist"] = oa.each(o, persist, wait=90)
                for n, r in _both(o):
                    _connect(o, n, r, SVX)
                    r.send("close")
                    time.sleep(2)
                    _restart(o, n, "SVXConnect: nothing connected at the start")
                    time.sleep(8)
                    if _procs(r, SVX["proc"]):
                        raise Refused(f"{n}: svxconnect running after the restart")
                    bench.cfg_set(r, "svx_to_svx", 0)
                s.confirm(str(res["persist"]))
            with o.step("the logs hold no key") as s:
                def logs(n, r):
                    out = {}
                    for f in (SVX["log"], "/mnt/app_logs/svxconnect-enroll.txt"):
                        here = oa.ssh(r, f"[ -f {f} ] && echo yes; true").strip() == "yes"
                        sec = oa.ssh(r, f"grep -cE '{SECRET_RX}' {f} 2>/dev/null; true").strip() if here else ""
                        if not here or sec not in ("", "0"):
                            raise Refused(f"{n}: {f}: {'missing' if not here else sec + ' lines look like a key'}")
                        out[os.path.basename(f)] = "no key"
                    return out
                res["logs"] = oa.each(o, logs)
                s.confirm(str(res["logs"]))
        return True, f"SVXConnect with the owner's set-up: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        _links_off(o)
        try:
            o.both({"sql": o.sql if o.sql is not None else 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- the coverage map and the Test rows ----

COVERS = {
    "inet-cluster-login": (["cluster-latest-spots-and-age", "cluster-activator-feeds"], []),
    "inet-cluster-filters": (["settings-cluster-filters", "cluster-filter-activity", "cluster-web-age-skip-spotters"],
                             ["cluster-filters-mode-band"]),
    "inet-cluster-heard-in": (["cluster-heard-in"], []),
    "inet-cluster-app": (["cluster-mfk-tune-spot", "cluster-mode-view-filter"], ["cluster-app-band-list"]),
    "inet-cluster-vhf": ([], ["cluster-vhf-spots-transverter"]),
    "inet-cluster-alerts": ([], ["cluster-alerts"]),
    "inet-cluster-waterfall": (["cluster-spot-snap"], ["cluster-spots-on-waterfall", "settings-cluster-view"]),
    "inet-cluster-column": ([], ["cluster-column", "settings-cluster-view"]),
    "inet-bands-activity": ([], ["bands-activity-rows"]),
    "inet-flights": (["flights-source-privacy"], ["flights-plot-list", "flights-update-polling"]),
    "inet-weather": (["weather-5days-view", "weather-warnings-view"],
                     ["weather-now-view", "weather-update-polling", "weather-privacy-place-name"]),
    "inet-weather-services": (["weather-warning-services", "weather-forecast-warnings"], []),
    "inet-weather-notices": ([], ["weather-notices-background"]),
    "inet-prop-fetch": ([], ["prop-conditions-fetch"]),
    "iradio-offline": (["iradio-error-reasons"], ["iradio-open-lists", "iradio-favourite",
                                                  "iradio-list-country-search"]),
    "iradio-plain": (["iradio-plain-names"], []),
    "inet-iradio": (["iradio-open-lists", "iradio-play-stop", "iradio-favourite", "iradio-list-country-search"],
                    ["iradio-network-policy"]),
    "inet-iradio-ear": ([], ["iradio-replaces-receiver"]),
    "zello-noaccount": ([], ["zello-web-test", "zello-connection-lifecycle"]),
    "zello-account": (["zello-web-test", "zello-connect-channel", "zello-receive-plays", "zello-link-status-persist"],
                      ["zello-connection-lifecycle", "zello-link-amateur-only", "zello-link-rf-outside-bands",
                       "zello-talk-hand-mic"]),
    "zello-messages": ([], ["zello-talk-hand-mic", "iradio-ducks-for-zello-svx"]),
    "zello-links x6100>x6200": (["zello-link-zello-to-rf", "zello-link-rf-to-zello"],
                                ["zello-link-yields", "zello-link-id-limit-pause", "zello-pauses-during-radio-tx"]),
    "zello-links x6200>x6100": (["zello-link-zello-to-rf", "zello-link-rf-to-zello"],
                                ["zello-link-yields", "zello-link-id-limit-pause", "zello-pauses-during-radio-tx"]),
    "svx-offline": ([], ["svx-connect", "svx-app-logs", "svx-link-amateur-only"]),
    "svx-account": (["svx-connect", "svx-talkgroups-lock-recent", "svx-receive-plays", "svx-app-logs",
                     "svx-link-status-persist", "svx-link-priority-pull"],
                    ["svx-talk-hand-mic", "svx-link-amateur-only"]),
    "svx-links x6100>x6200": (["svx-link-directions"], ["svx-link-id-limit-pause"]),
    "svx-links x6200>x6100": (["svx-link-directions"], ["svx-link-id-limit-pause"]),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    rows = [
        Test("inet-cluster-login", "both RX", "the cluster logged in, its latest spots none older than 60 min, again "
             "after the link off and on (web); the activators' services' spots (internet)", t_cluster_login, 300),
        Test("inet-cluster-filters", "both RX", "web cluster filters: one mode and band, none refused, POTA alone, "
             "max age 5 and skimmers skipped, judged by the remote's spot list (internet)", t_cluster_filters, 300),
        Test("inet-cluster-heard-in", "both RX", "Heard in K: every spotter a US call, an alert from elsewhere passing, "
             "the list refetched (internet)", t_cluster_heard_in, 180),
        Test("inet-cluster-app", "both RX", "the Cluster app: the band round the VFO, Tune on the nearest spot, MFK "
             "+2 and its press with the mode rule, the Mode view's counts (internet)", t_cluster_app, 240),
        Test("inet-cluster-vhf", "both RX", "a 4 m/2 m/70 cm spot: 'No transverter' and the dial kept; through a test "
             "transverter (receive only) tuned (internet)", t_cluster_vhf, 300),
        Test("inet-cluster-alerts", "both RX", "an alert: its spots marked, the popup on a new one, MFK tunes it, the "
             "app's ALERT rows (internet)", t_cluster_alerts, 360),
        Test("inet-cluster-waterfall", "both RX", "spots' calls over the waterfall on and off from the web; the snap "
             "holds the dial 3 detents on a spot, not with the spots off (internet)", t_cluster_waterfall, 240),
        Test("inet-cluster-column", "both RX", "the cluster column from the web: its title, order and bands, the MFK's "
             "Cluster order item (internet)", t_cluster_column, 240),
        Test("inet-bands-activity", "both RX", "Bands' rows: words and cluster/RBN counts, the MFK moves the filled "
             "row (internet)", t_bands_activity, 120),
        Test("inet-flights", "both RX", "Flights: the aircraft list and source line, the polling and Update, the "
             "shared answer, the position to 0.1 degree, nothing closed (internet)", t_flights_live, 420),
        Test("inet-weather", "both RX", "Weather: Now, 5 days, Warnings, the MFK, the shared answer, Update, what "
             "is sent, Nominatim off, nothing closed (internet)", t_weather_live, 600),
        Test("inet-weather-services", "both RX", "the web Weather page's places in five countries: each one's warning "
             "service, the forecast's own warnings by their thresholds (internet)", t_weather_services, 600),
        Test("inet-weather-notices", "both, one at a time", "Notices on: the background check 2 min after a GUI "
             "restart (planned), a warning's notice; off: none (internet)", t_weather_notices, 900),
        Test("inet-prop-fetch", "both RX", "Propagation: the conditions fetched on opening when an hour old, Refresh "
             "after 5 min (internet)", t_prop_fetch, 420),
        Test("iradio-offline", "both RX", "Internet radio with no internet: web favourites, open on them, the error "
             "reasons (a web page, HTTP 404), a stream address searched in and out", t_iradio_offline, 150),
        Test("iradio-plain", "both RX", "Internet radio's names in the font's letters: accents off, the stream's host "
             "for a name in another script (web favourites, nothing played)", t_iradio_plain, 90),
        Test("inet-iradio", "both RX", "Internet radio: the lists, Country, List, Search, Favourite, an MP3 station "
             "played and stopped, nothing while closed, the cache (internet)", t_iradio_live, 480),
        Test("inet-iradio-ear", "both RX", "a station on the speaker in place of the receiver, back at Stop: by the "
             "owner's ear, play mode beside it (internet, hands)", t_iradio_ear, 120),
        Test("zello-noaccount", "both RX", "Zello with no account: the web's Test refusals, Connect says no account "
             "once, no retry, no secret in the log", t_zello_noaccount, 120),
        Test("zello-account", "both RX", "Zello with the owner's account: Test, Connect, a message's talker, No audio, "
             "the links' refusals off the bands, the link kept and stopped, the lifecycle (internet, hands)",
             t_zello_account, 900),
        Test("zello-messages", "both RX", "Zello: the owner's hand-mic message reaching the other radio, a station "
             "under a message (by ear) (internet, hands)", t_zello_messages, 600),
        Test("svx-offline", "both RX", "SVXConnect with nothing set up: Connect refused, a bench set-up without a "
             "certificate says so, SVX>RF off the bands, no key in the logs", t_svx_offline, 150),
        Test("svx-account", "both RX", "SVXConnect with the owner's certificate: Connect, TG and Lock, No audio, the "
             "owner's over in Recent, overs, the priority pull, off-band refusal, the link kept, the logs "
             "(internet, hands)", t_svx_account, 1500),
    ]
    for s, l in ((A, B), (B, A)):
        rows.append(Test(f"zello-links {s}>{l}", f"{s.upper()} TX, {l.upper()} RX (0.1 W, cable)",
                         f"Zello's Simplex repeater on the {s}: a message relayed with its CW ID, the PTT unkeys it, "
                         f"RF>Zello from the {l}'s carrier, a message held while the {l} keys (internet, hands)",
                         lambda o, s=s, l=l: t_zello_links(o, s, l), 600))
        rows.append(Test(f"svx-links {s}>{l}", f"{s.upper()} TX, {l.upper()} RX (0.1 W, cable)",
                         f"SVXConnect's Simplex repeater on the {s}: an over relayed with its CW ID, the PTT unkeys it, "
                         f"RF>SVX from the {l}'s carrier, an over held while the {l} keys (internet, hands)",
                         lambda o, s=s, l=l: t_svx_links(o, s, l), 600))
    return rows
