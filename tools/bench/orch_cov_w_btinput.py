"""Bluetooth, the keys and knobs, Settings > Bluetooth, Keys and Walkie, Field Ops, FT8 and JS8: the coverage report's
features of these areas that no test covered (2026-11-28), their orch tests.

With the two radios alone (receive only unless the role says so): Settings > Bluetooth's ADAPTER card against
bluetoothctl (read only) and its pairing window (opened as its Pairing switch opens it, btcat-ctl, read on the page and
in BlueZ till it closes by itself); the walkie's main knob through its channels; the X6200's MFK inner ring (a detent
written into the ring's own input device: a claim at the radio, the test's own, o.own_local); the hand mic's V/M, UP
and DOWN (the remote's hkey); Field Ops' Spot asking first (a CB call: nothing could be posted) and Upload QRZ with no
log. Over the cable at 0.1 W (orch_cable's JS8 session: the cable's word, one radio at a time): JS8's Show and Clear,
JS8's APRS grid frame (a test locator).

The owner's (H.owner_gate first: NOT RUN without their word): "bt" the Rii X1 keyboard connected (its keys and its
touchpad written into its own input nodes on the radio, as it reports them), BT headphones, a PC; "gps" the GLO 2 for
gpsd; "hands" the hand mics' other keys, a USB paddle, the voice CQ, the GLO 2 switched off and on, an antenna for FT8
and JS8 off the air; "internet" the Bands tile's RBN, MyMemory's translations, Field Ops' real spots. A public act (a
spot, a QRZ upload) waits on a word file of its own as well (owner_ok_pota_activation, owner_ok_qrz).

Settings rows are pressed by the MFK only on the row the GUI says the focus is on (the remote's 'focus?', a GUI hook
not there yet: those steps fail with "needs a GUI hook"), never by counting rows: the first row of Settings > Bluetooth
is the adapter's power, and a press there turns Bluetooth off, which stalls the X6200's WiFi.

Nothing here keys but through orch's over() and orch_cable's JS8 session, or the owner's own over on an antenna that the
test only watches. Never `bluetoothctl power off`, never CapsLock+Space (the keyboard's PTT) nor CapsLock and a digit
(CW messages), never a bracket key in CW (the keyboard's paddle), never the hand mic's TUNER. Every test puts back what
it changed and ends with both radios on the Sentry's page A, alike.

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import json
import os
import re
import struct
import subprocess
import threading
import time

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py: orch_cov_w_btinput.H = sys.modules[__name__])

SET_NAMES = ("Settings",)
FIELD_NAMES = oa.FIELD_NAMES
JS8_NAMES = oa.JS8_NAMES
CONTENT_BOX = (150, 40, 795, 420)       # a Settings page right of its rail (RAIL_W 150), above the buttons
TEXT_BOX = (100, 70, 700, 160)          # the text window (text_popup.c: y 80, 560 wide, centred)
BACKUPS = "/mnt/bench_backups"          # a file a test changes, kept here on the radio (never /root)


# ---- both radios, the owner's steps ----

def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _other(n):
    return H.B if n == H.A else H.A


def _word(name, what):
    """A public act's own word file (~/.config/x6x00-bench/owner_ok_NAME), beside the owner_gate"""
    if not os.path.exists(os.path.join(bench.STATE, f"owner_ok_{name}")):
        raise Refused(f"needs the owner's word: {what} (owner_ok_{name} not there)")


def _banner_back(o):
    """The bench's banner (the test's name and role) on both again, as oa.shot puts it back"""
    t = None
    with o.st.lock:
        if o.st.cur is not None:
            t = o.st.tests[o.st.cur]
    for r in o.r.values():
        r.send(f"banner BENCH {t['name'].upper()} ({t['role'].upper()})"[:100] if t else "banner")


def _ask(o, n, text, cond, secs=180, every=0.3):
    """The owner's step at radio n (its owner_gate given): the words on both radios' banners, until cond() holds,
    secs at most (Refused then); the seconds it took"""
    for r in o.r.values():
        r.send(f"banner OWNER AT {n.upper()}: {text}"[:100])
    o.st.ev(f"{n}: the owner asked: {text}", "radio")
    t0 = time.time()
    try:
        while time.time() - t0 < secs:
            try:
                if cond():
                    return round(time.time() - t0, 1)
            except Refused:
                pass
            time.sleep(every)
        raise Refused(f"{n}: the owner's step not seen within {secs} s: {text}")
    finally:
        _banner_back(o)


def _after(secs):
    """A condition true secs from now: an owner's step the radio cannot see, given its time on the banner"""
    t0 = time.time()
    return lambda: time.time() - t0 >= secs


def _take_back(o, r):
    """Control with the bench's session again (a claim at the radio the test made or asked for)"""
    try:
        if not r.ctl_mine:
            r.send("control take")
            r.wait("control back with the bench", lambda: r.ctl_mine, 10)
    except Refused as e:
        o.st.ev(f"{r.name}: control not taken back: {e}", "bad")


@contextlib.contextmanager
def _own(o):
    """Claims at the radios that are this test's own (its detents written into an input device, the owner's hands it
    asks for): the orc does not take them for the operator's; a change under way meanwhile; control back after"""
    o.own_local += 1
    o.changing += 1
    try:
        yield
    finally:
        o.changing -= 1
        o.own_local -= 1
        for r in o.r.values():
            _take_back(o, r)


def _log_lines(r, pattern):
    """The GUI log's lines matching pattern (grep -E), as a list"""
    out = oa.ssh(r, f"grep -E {json.dumps(pattern)} /tmp/x6100_log.txt 2>/dev/null; true", 20)
    return [x for x in out.splitlines() if x.strip()]


@contextlib.contextmanager
def _kept(r, path):
    """A file on r kept in /mnt/bench_backups (its name may have spaces), put back byte for byte after; one the test
    made where there was none: removed"""
    b = f"{BACKUPS}/{re.sub(r'[^A-Za-z0-9]+', '_', path)}"
    q = path.replace("'", "")
    had = oa.ssh(r, f"mkdir -p {BACKUPS}; if [ -e '{q}' ]; then cp -p '{q}' '{b}' && cmp -s '{q}' '{b}' && echo had "
                    f"|| echo FAILED; else rm -f '{b}'; echo none; fi").strip()
    if had not in ("had", "none"):
        raise Refused(f"{r.name}: {path} could not be kept aside in {BACKUPS} ({had!r}): nothing changed")
    try:
        yield had == "had"
    finally:
        try:
            # put back only as it was found: the copy over it, or (none there before) the test's own removed
            oa.ssh(r, f"cp -p '{b}' '{q}' && rm -f '{b}'" if had == "had" else f"rm -f '{q}'")
        except (Refused, OSError, subprocess.SubprocessError):
            pass


def _restart_with(o, n, why, between):
    """n's GUI restarted with between run while it is stopped (one SSH command, planned): the language's change"""
    oa.gui_restart(o, n, why, between)


def _lang(r):
    return oa.ssh(r, "sqlite3 -readonly /mnt/params.db \"select val from params where name='language'\"; true").strip()


def _lang_sh(code):
    code = re.sub(r"[^a-z_A-Z-]", "", code or "")
    return f"sqlite3 /mnt/params.db \"insert into params values('language','{code}')\""


# ---- the remote's focus (a GUI hook) and the Settings pages ----

HOOK_FOCUS = ("needs a GUI hook: the remote's 'focus?' (what the MFK is on: 'focus {\"row\": its row's label, "
              "\"kind\": switch|button|row|slider|item, \"text\": its own text, a list row's tags too, \"on\": a "
              "switch's state}'), so a Settings row is pressed only once the GUI says the focus is on it")


def _focus(r, timeout=2.5):
    """What the MFK is on, as the remote's focus? says; Refused (the hook's words) from a GUI without it"""
    t0 = time.time()
    r.send("focus?")
    while time.time() - t0 < timeout:
        with r.lock:
            got = [x for at, x in list(r.lines) if at >= t0 - 0.05 and
                   (x.startswith("focus ") or x.startswith("err unknown command focus"))]
        if got:
            if got[-1].startswith("err"):
                break
            try:
                d = json.loads(got[-1][6:])
                return d if isinstance(d, dict) else {"text": str(d)}
            except ValueError:
                return {"text": got[-1][6:]}
        time.sleep(0.05)
    raise Refused(f"{r.name}: {HOOK_FOCUS}")


def _ftext(f):
    return " | ".join(str(f.get(k) or "") for k in ("row", "text", "kind"))


POWER_ROW = re.compile(r"^\s*Bluetooth\s*$", re.I)


def _walk(r, pattern, names, steps=48):
    """The MFK turned a detent at a time (the focus read after each) to the page's first row, then down, till the
    focus is on a row like pattern: its focus"""
    rx = re.compile(pattern, re.I)
    f = _focus(r)
    for d in (-1, 1):
        for _ in range(steps):
            if rx.search(_ftext(f)):
                return f
            oa.turn(r, "mfk", d, names, rest=0.3)
            g = _focus(r)
            if _ftext(g) == _ftext(f):          # the group does not wrap: an end
                break
            f = g
    if rx.search(_ftext(f)):
        return f
    raise Refused(f"{r.name}: the MFK reached no row like {pattern!r} (last on {_ftext(f)!r})")


def _press_on(r, pattern, names, rest=1.0):
    """The MFK pressed on the row like pattern, the focus read again right before (never the adapter's power)"""
    _walk(r, pattern, names)
    g = _focus(r)
    if not re.search(pattern, _ftext(g), re.I) or (POWER_ROW.match(str(g.get("row") or "")) and
                                                   str(g.get("kind") or "") == "switch"):
        raise Refused(f"{r.name}: the focus is on {_ftext(g)!r} now, not {pattern!r}: not pressed")
    oa.press(r, "MFK", names, rest=rest)
    return g


def _settings(r, tab):
    """Settings open on r at the tab (its button by its text, F1 stepping the tab pages)"""
    r.take_control()
    if not oa.win(r).lower().startswith("settings"):
        bench.close_apps(r)
        r.send("open 104")
        r.wait("Settings open", lambda: oa.win(r).lower().startswith("settings"), 8)
    oa.press_label(r, rf"^{tab}$", SET_NAMES, rest=1.5)


def _settings_close(r):
    try:
        if oa.win(r).lower().startswith("settings"):
            r.take_control()
            r.send("close")
            r.wait("Settings closed", lambda: not oa.win(r).lower().startswith("settings"), 6)
    except Refused:
        pass


def _page_text(o, r, label, down=0):
    """The Settings page's text (OCR of its picture), and again after each of down MFK turns of 3 (the page scrolls
    with the focus, nothing pressed)"""
    p = oa.shot(o, r, label)
    txt = oa.ocr(p, box=CONTENT_BOX, psm=6, scale=2) + "\n" + oa.ocr(p, box=CONTENT_BOX, psm=11)
    for k in range(down):
        oa.turn(r, "mfk", 3, SET_NAMES, rest=0.8)
        q = oa.shot(o, r, f"{label} down {k + 1}")
        txt += "\n" + oa.ocr(q, box=CONTENT_BOX, psm=6, scale=2)
    return p, txt.upper()


# ---- BlueZ, btaudio-ctl, PulseAudio (read over SSH) ----

def _bt_show(r):
    out = oa.ssh(r, "bluetoothctl show 2>/dev/null; true")
    d = {}
    m = re.search(r"Controller\s+([0-9A-Fa-f:]{17})", out)
    d["addr"] = m.group(1).upper() if m else ""
    for k in ("Powered", "Discoverable", "Pairable", "Discovering", "DiscoverableTimeout"):
        m = re.search(rf"^\s*{k}:\s*(\S+)", out, re.M)
        d[k] = m.group(1) if m else None
    return d


def _bt_devs(r):
    """Every device BlueZ knows on r: [{mac, name, paired, connected, trusted, icon, uuids}]"""
    out = oa.ssh(r, "for m in $(bluetoothctl devices 2>/dev/null | awk '{print $2}'); do echo \"== $m\"; "
                    "bluetoothctl info $m 2>/dev/null; done; true", 40)
    devs, cur = [], None
    for ln in out.splitlines():
        if ln.startswith("== "):
            cur = {"mac": ln[3:].strip().upper(), "name": "", "paired": False, "connected": False, "trusted": False,
                   "icon": "", "uuids": ""}
            devs.append(cur)
        elif cur is not None and ":" in ln:
            k, _, v = ln.strip().partition(":")
            v = v.strip()
            if k == "Name":
                cur["name"] = v
            elif k in ("Paired", "Connected", "Trusted"):
                cur[k.lower()] = v == "yes"
            elif k == "Icon":
                cur["icon"] = v
            elif k == "UUID":
                cur["uuids"] += " " + v
    return devs


def _bt_dev(r, mac):
    return next((d for d in _bt_devs(r) if d["mac"] == mac.upper()), None)


def _is_kbd(d):
    return "keyboard" in d["icon"] or "Human Interface" in d["uuids"]


def _is_hp(d):
    return d["icon"].startswith("audio-head") or "Audio Sink" in d["uuids"]


def _btaudio(r):
    """btaudio-ctl status: {"hp": 0/1, "vol": %, "rx": yes/no, "mute": yes/no}"""
    d = {}
    for ln in oa.ssh(r, "/usr/sbin/btaudio-ctl status 2>/dev/null; true").splitlines():
        f = ln.split("\t")
        if f[0] == "HP" and len(f) >= 3:
            d["hp"], d["vol"] = int(f[1] or 0), int(f[2] or -1)
        elif f[0] in ("RX", "MUTE") and len(f) >= 2:
            d[f[0].lower()] = f[1]
    return d


PA = "export PULSE_SERVER=unix:/var/run/pulse/native; "


def _pa(r, what):
    return oa.ssh(r, PA + f"pactl list short {what} 2>/dev/null; true")


LOOKALIKE = {"0": "0ODQ", "1": "1IL|", "2": "2Z", "5": "5S", "6": "6G", "8": "8B", "B": "B8", "D": "D0O"}


def _addr_seen(addr, text):
    """addr (AA:BB:..) somewhere in the OCR text, one character of the twelve allowed wrong, OCR's look-alikes taken"""
    want = addr.replace(":", "").upper()
    for m in re.finditer(r"(?:[0-9A-Z|]{2}[:;.,]){5}[0-9A-Z|]{2}", text.upper()):
        got = re.sub(r"[:;.,]", "", m.group(0))
        if len(got) == 12 and sum(1 for a, b in zip(want, got) if b in LOOKALIKE.get(a, a)) >= 11:
            return True
    return False


# ---- the radio's own input devices: events written into them as the hardware reports them ----

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
SYN = (EV_SYN, 0, 0)
KEYS = {"esc": 1, "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11, "-": 12, "=": 13,
        "q": 16, "y": 21, "p": 25, "[": 26, "]": 27, "enter": 28, "s": 31, "f": 33, "k": 37, "z": 44, ".": 52,
        "lshift": 42, "capslock": 58, "scrolllock": 70, "sysrq": 99, "ralt": 100, "up": 103, "left": 105,
        "right": 106, "down": 108}
CHORD_OK = {"k", "p", "s", "f", "up", "down"}       # CapsLock's chords a test may make (never Space, L or a digit)
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112
REL_X, REL_Y, REL_WHEEL = 0, 1, 8


def _evb(evs):
    """struct input_event each (the radios' 32-bit ARM: the time's two words, set by the kernel, then type, code,
    value), as printf's octal escapes"""
    b = b"".join(struct.pack("<IIHHi", 0, 0, t, c, v) for t, c, v in evs)
    return "".join(f"\\{x:03o}" for x in b)


def _inject_sh(dev, groups, gap_us=50000):
    """Shell: each group of events, a SYN_REPORT after it, written into dev, gap_us apart"""
    return f"; usleep {gap_us}; ".join(f"printf '{_evb(list(g) + [SYN])}' > {dev}" for g in groups)


def _inputs(r):
    """r's input devices (/proc/bus/input/devices): [{dev, bus, name, uniq, handlers, key (hex words), rel}]"""
    devs = []
    for block in oa.ssh(r, "cat /proc/bus/input/devices").strip().split("\n\n"):
        d = {"bus": None, "name": "", "uniq": "", "handlers": [], "key": "", "rel": 0}
        for ln in block.splitlines():
            if ln.startswith("I:"):
                m = re.search(r"Bus=([0-9a-fA-F]+)", ln)
                d["bus"] = int(m.group(1), 16) if m else None
            elif ln.startswith("N:"):
                d["name"] = ln.split("=", 1)[-1].strip().strip('"')
            elif ln.startswith("U:"):
                d["uniq"] = ln.split("=", 1)[-1].strip()
            elif ln.startswith("H:"):
                d["handlers"] = ln.split("=", 1)[-1].split()
            elif ln.startswith("B: KEY="):
                d["key"] = ln.split("=", 1)[-1].strip()
            elif ln.startswith("B: REL="):
                d["rel"] = int(ln.split("=", 1)[-1].strip().split()[-1], 16)
        ev = next((h for h in d["handlers"] if h.startswith("event")), None)
        if ev:
            d["dev"] = "/dev/input/" + ev
            devs.append(d)
    return devs


def _has_key(d, code):
    words = d["key"].split()
    i = len(words) - 1 - code // 32
    return 0 <= i < len(words) and (int(words[i], 16) >> (code % 32)) & 1 == 1


def _bt_kbd(r):
    """The Bluetooth keyboard's node on r (letters and Space, Bluetooth's bus), or None"""
    return next((d for d in _inputs(r) if d["bus"] == 5 and "kbd" in d["handlers"] and
                 all(_has_key(d, k) for k in range(16, 26)) and _has_key(d, 57)), None)


def _bt_mouse(r):
    """The Bluetooth pointer's node on r (a left button and X/Y movement: the Rii's touchpad), or None"""
    return next((d for d in _inputs(r) if d["bus"] == 5 and d["rel"] & 3 == 3 and _has_key(d, BTN_LEFT)), None)


def _kbds(o):
    """{name: keyboard node} for each radio with a Bluetooth keyboard connected; Refused when neither has one"""
    out = {n: k for n, r in _both(o) for k in [_bt_kbd(r)] if k}
    if not out:
        raise Refused("no Bluetooth keyboard connected to either radio (the Rii X1 in its Bluetooth mode, Fn+Tab, "
                      "paired in Settings > Bluetooth)")
    return out


def _groups(seq):
    """A key sequence as event groups: a name is a tap; a tuple of names a chord (pressed in order, let go backwards)"""
    g = []
    for item in seq:
        names = item if isinstance(item, tuple) else (item,)
        codes = [KEYS[x] for x in names]
        g += [[(EV_KEY, c, 1)] for c in codes] + [[(EV_KEY, c, 0)] for c in reversed(codes)]
    return g


def _type(r, dev, seq):
    """The keys of seq written into r's keyboard node dev, as it reports them. Refused for what could transmit: a
    bracket in CW or CW-R (the paddle), a chord of CapsLock outside CHORD_OK (Space is PTT, digits CW messages)"""
    for item in seq:
        names = item if isinstance(item, tuple) else (item,)
        if "capslock" in names and len(names) > 1 and not set(names) - {"capslock"} <= CHORD_OK:
            raise ValueError(f"CapsLock chord {names} not allowed")
        if set(names) & {"[", "]"} and int(r.state.get("mode", -1)) in (4, 5):
            raise Refused(f"{r.name}: [ ] not written in CW (the keyboard's paddle)")
    oa.ssh(r, _inject_sh(dev, _groups(seq)), 30)


STATE_KEYS = ("freq", "mode", "vol", "sql", "rfg", "pwr", "flo", "fhi", "ifs", "agc", "nr", "nb", "zoom", "step",
              "comp", "moni", "ulock", "vfo", "pre", "att", "split", "rit", "xit")


def _snap(r):
    return {k: r.state.get(k) for k in STATE_KEYS}


def _diff(a, b):
    return {k: (a[k], b[k]) for k in a if a[k] != b.get(k)}


def _until(cond, secs, every=0.1):
    t0 = time.time()
    while time.time() - t0 < secs:
        if cond():
            return True
        time.sleep(every)
    return cond()


def _knob_said(r, t0, secs=3.0):
    """The last knob word put in the message box since t0 (the knob lines off: knobs_say), as (NAME, VALUE), or None"""
    end = time.time() + secs
    while True:
        for t in reversed(oa.msgs_since(r, t0)):
            s = re.sub(r"#[0-9a-fA-F]{6} ?", "", t).replace("#", "").replace("[", "").replace("]", "")
            m = re.match(r"\s*([^:]{1,32}):\s*(.*\S)\s*$", s)
            if m:
                return m.group(1).strip(), m.group(2).strip()
        if time.time() >= end:
            return None
        time.sleep(0.1)


def _pngs(r):
    return set(oa.ssh(r, "ls -1 /mnt/*.png 2>/dev/null; true").split("\n")) - {""}


def _in_band(f, lo, hi):
    return lo <= int(f or 0) <= hi


B20 = (14000000, 14350000)


# ---- settings-bluetooth-adapter: the ADAPTER card against BlueZ, read only ----

ADDR_ROWS = ((160, 266, 790, 294), (160, 256, 790, 304))  # the ADAPTER card's Address row (landscape px)


def t_bt_adapter(o):
    """Settings > Bluetooth on each radio: the ADAPTER card's Status says what BlueZ has (bluetoothctl show, read
    only): Powered yes -> 'on' and 'hidden' (or 'pairing', 'visible and pairable' while a window is open), no ->
    'off'; its Address row the controller's own (compared, never said)"""
    res = {}
    try:
        for n, r in _both(o):
            with o.step(f"{n}: Settings > Bluetooth's ADAPTER card against bluetoothctl show (read only)") as s:
                kv = _bt_show(r)
                window = oa.ssh(r, "[ -f /tmp/btcat-pairing ] && echo open || echo closed").strip()
                _settings(r, "Bluetooth")
                time.sleep(2.5)                 # the page's timer: once a second, from what bt_dev's worker saw
                p, txt = _page_text(o, r, "bt adapter card")
                _settings_close(r)
                powered = kv.get("Powered") == "yes"
                if not kv["addr"]:
                    raise Refused(f"{n}: bluetoothctl show names no controller")
                want = (["PAIRING", "VISIBLE"] if window == "open" else ["HIDDEN"]) if powered else ["OFF"]
                miss = [w for w in want if w not in txt] + [w for w in ("STATUS", "ADDRESS") if w not in txt]
                # the whole page's read can run the address into its neighbours (the X6100's 12-04): its row alone
                seen = (_addr_seen(kv["addr"], txt) or any(_addr_seen(kv["addr"], oa.ocr(p, box=b, psm=7))
                                                            for b in ADDR_ROWS)) if powered else True
                res[n] = {"Powered": kv.get("Powered"), "window": window, "status_words": want,
                          "address_matches": seen}
                if miss or not seen:
                    raise Refused(f"{n}: Powered {kv.get('Powered')}, window {window}: the card reads no {miss}"
                                  f"{'' if seen else ', its Address not the controller' + chr(39) + 's'} "
                                  f"({' '.join(txt.split())[:140]!r})")
                s.confirm(f"Powered {kv.get('Powered')}: {', '.join(want)}; the address the controller's")
        return True, f"the ADAPTER card says what BlueZ has on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# ---- settings-bluetooth-pairing-window: the window as its switch opens it, on the page and in BlueZ ----

def _window_ready(r):
    """Why a pairing window may not be opened on r now (as the suite's bt-pairing): '' when it may"""
    import suite_cover_a as ca
    kv = ca.bt_read(r.host)
    if kv.get("ctl_BTCAT_BT") != "yes" or kv.get("bt_Powered") != "yes":
        return f"Bluetooth off as found (BTCAT_BT {kv.get('ctl_BTCAT_BT')}, Powered {kv.get('bt_Powered')})"
    if "win_left" in kv or kv.get("bt_Discoverable") == "yes":
        return "a pairing window open as found (someone pairing): left alone"
    if kv.get("untrusted", "0") != "0":
        return f"{kv.get('untrusted')} paired devices not trusted: closing a window would trust and save them"
    return ""


def _window_close(r, dto):
    oa.ssh(r, "/usr/sbin/btcat-ctl discoverable off >/dev/null 2>&1; true")
    try:
        if dto and int(dto, 16) != 180:         # bluez's own timeout as found (btcat-ctl sets 180)
            oa.ssh(r, f"bluetoothctl discoverable-timeout {int(dto, 16)} >/dev/null 2>&1; true")
    except ValueError:
        pass


PAIR_LABEL = re.compile(r"PAIRING\s*[23]\s*[:.;,]\s*[0-5]\s*\d")


def t_bt_pairing_countdown(o):
    """On both at once, as found hidden: the pairing window opened as Settings > Bluetooth's Pairing switch opens it
    (btcat-ctl discoverable on); the page counts down ('Pairing 2:5x'), its Status 'pairing' and 'visible and
    pairable', BlueZ Discoverable and Pairable yes; after its 3 minutes, by itself: BlueZ no and no, the window file
    gone, the page 'Pairing (3 min)' and 'hidden'. Closed after in any case, bluez's own timeout as found"""
    res = {n: {} for n in o.r}
    dto = {}
    opened = []
    why = {n: _window_ready(r) for n, r in _both(o)}
    if any(why.values()):
        return None, f"not run (as found): {why}", res
    try:
        with o.step("the window opened on both (as the Pairing switch does), Settings > Bluetooth on both") as s:
            for n, r in _both(o):
                dto[n] = _bt_show(r).get("DiscoverableTimeout")
                oa.ssh(r, "/usr/sbin/btcat-ctl discoverable on >/dev/null 2>&1; true")
                opened.append(n)
            for n, r in _both(o):
                _settings(r, "Bluetooth")
            time.sleep(4.0)                     # the page leaves the label 3 s after a tap, reads it each second
            for n, r in _both(o):
                kv = _bt_show(r)
                p, txt = _page_text(o, r, "bt pairing open")
                left = oa.ssh(r, "/usr/sbin/btcat-ctl status 2>/dev/null; true")
                m = re.search(r"(\d+) s left", left)
                res[n]["open"] = {"Discoverable": kv.get("Discoverable"), "Pairable": kv.get("Pairable"),
                                  "left": int(m.group(1)) if m else None, "label": bool(PAIR_LABEL.search(txt)),
                                  "status": "VISIBLE AND PAIRABLE" in txt.replace("\n", " ")}
                if kv.get("Discoverable") != "yes" or kv.get("Pairable") != "yes" or not m or \
                        not 160 <= int(m.group(1)) <= 181:
                    raise Refused(f"{n}: the window opened: BlueZ {kv}, btcat-ctl {left.strip()!r}")
                if not res[n]["open"]["label"] or not res[n]["open"]["status"]:
                    raise Refused(f"{n}: the page reads no countdown or no 'visible and pairable' "
                                  f"({' '.join(txt.split())[:160]!r})")
            s.confirm(str({n: v["open"] for n, v in res.items()}))
        with o.step("its 3 minutes waited: closed by itself on both, BlueZ hidden, the page 'Pairing (3 min)'") as s:
            ends = {n: oa.ssh(r, "cat /tmp/btcat-pairing 2>/dev/null; true").strip() for n, r in _both(o)}
            for n, r in _both(o):
                if ends[n].isdigit():
                    while True:
                        up = int(float(oa.ssh(r, "cut -d' ' -f1 /proc/uptime").strip() or 0))
                        if up >= int(ends[n]) + 6:
                            break
                        time.sleep(min(20.0, max(1.0, int(ends[n]) + 6 - up)))
            time.sleep(3.0)
            for n, r in _both(o):
                kv = _bt_show(r)
                gone = oa.ssh(r, "[ -f /tmp/btcat-pairing ] && echo open || echo gone").strip()
                p, txt = _page_text(o, r, "bt pairing closed")
                flat = " ".join(txt.split())
                res[n]["closed"] = {"Discoverable": kv.get("Discoverable"), "Pairable": kv.get("Pairable"),
                                    "file": gone, "label": bool(re.search(r"PAIRING\s*\(\s*3\s*MIN", flat)),
                                    "hidden": "HIDDEN" in flat}
                if kv.get("Discoverable") != "no" or kv.get("Pairable") != "no" or gone != "gone":
                    raise Refused(f"{n}: after the window's time: BlueZ {kv}, window file {gone}")
                if not res[n]["closed"]["label"] or not res[n]["closed"]["hidden"]:
                    raise Refused(f"{n}: the page after the window: no 'Pairing (3 min)' or 'hidden' ({flat[:160]!r})")
            s.confirm(str({n: v["closed"] for n, v in res.items()}))
        return True, "the pairing window on both: counted down on the page, open in BlueZ, closed by itself after 3 " \
                     "minutes", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n in opened:
            _window_close(o.r[n], dto.get(n))
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# ---- Settings > Bluetooth by the MFK (the focus hook): Pairing and Scan ----

def t_bt_settings_mfk(o):
    """On each radio, as found hidden: Settings > Bluetooth walked by the MFK (the focus read, the remote's focus?) to
    Pairing (3 min), pressed: BlueZ Discoverable yes; pressed again: no, the window file gone; to Scan, pressed: BlueZ
    Discovering yes, and no again within 25 s (16 s of LE and classic turns). Never a press on the adapter's power"""
    res = {}
    dto = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            why = _window_ready(r)
            if why:
                out["skipped"] = why
                continue
            dto[n] = _bt_show(r).get("DiscoverableTimeout")
            with o.step(f"{n}: Settings > Bluetooth, the MFK on Pairing (3 min), pressed twice: open, closed") as s:
                _settings(r, "Bluetooth")
                _focus(r)                                   # the hook first: nothing turned without it
                _press_on(r, r"^Pairing", SET_NAMES, rest=1.0)
                if not _until(lambda: _bt_show(r).get("Discoverable") == "yes", 6, 0.5):
                    raise Refused(f"{n}: the Pairing switch pressed: BlueZ not discoverable")
                _press_on(r, r"^Pairing", SET_NAMES, rest=1.0)
                if not _until(lambda: _bt_show(r).get("Discoverable") == "no", 6, 0.5):
                    raise Refused(f"{n}: the Pairing switch pressed again: BlueZ still discoverable")
                gone = oa.ssh(r, "[ -f /tmp/btcat-pairing ] && echo open || echo gone").strip()
                if gone != "gone":
                    raise Refused(f"{n}: the window file still there after the second press")
                out["pairing"] = "opened and closed by the switch"
                s.confirm(out["pairing"])
            with o.step(f"{n}: the MFK on Scan, pressed: BlueZ discovering, then not within 25 s") as s:
                _press_on(r, r"Scan", SET_NAMES, rest=0.5)
                on = _until(lambda: _bt_show(r).get("Discovering") == "yes", 5, 0.5)
                off = on and _until(lambda: _bt_show(r).get("Discovering") == "no", 25, 1.0)
                out["scan"] = {"discovering": on, "ended": off}
                if not (on and off):
                    raise Refused(f"{n}: Scan pressed: discovering {on}, ended within 25 s {off}")
                s.confirm(str(out["scan"]))
            _settings_close(r)
        ran = [n for n in res if "pairing" in res[n]]
        if not ran:
            return None, f"not run on either radio: {res}", res
        return True, f"Pairing and Scan pressed by the MFK on {ran}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, d in dto.items():
            _window_close(o.r[n], d)
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# ---- settings-walkie-knob-channels: the main knob through the walkie channels ----

WCH_DOC = {"version": 1, "channels": [
    {"ch": 2, "name": "BENCH2", "frequency": 14230000, "mode": "USB", "agc": "AUTO", "pre": False, "att": False},
    {"ch": 3, "name": "BENCH3", "frequency": 14260000, "mode": "USB", "agc": "AUTO", "pre": False, "att": False}]}


def t_walkie_knob_mem(o):
    """Walkie Talkie mode on both (the walkie channels file kept aside: channels 2 and 3 on 14.230 and 14.260 USB):
    with Settings > Walkie's Main knob steps channels on (walkie_mem 1), a main-knob detent goes from channel 2 to
    channel 3, its dial 14.260 exactly, and back; off, a detent moves the dial a step (no channel's), the channel
    kept"""
    res = {}
    try:
        for r in o.r.values():
            oa.ssh(r, "set -- save\n" + oa.KEEP.format(f=oa.WALKIE_FILE))
            oa.ssh(r, f"cat > {oa.WALKIE_FILE} <<'EOF'\n{json.dumps(WCH_DOC)}\nEOF")
        with oa.walkie_both(o):
            def run(n, r):
                out = {}
                with oa.cfg_kept(r, {"walkie_ch": 1, "walkie_mem": 1}):
                    r.take_control()
                    r.send("knob main 1")
                    oa.wait_cfg(r, "channel 3", lambda v: str(v) == "2", "walkie_ch", 4)
                    r.wait("channel 3's 14.260", lambda: oa._st(r, "freq") == 14260000, 4)
                    r.send("knob main -1")
                    oa.wait_cfg(r, "channel 2", lambda v: str(v) == "1", "walkie_ch", 4)
                    r.wait("channel 2's 14.230", lambda: oa._st(r, "freq") == 14230000, 4)
                    out["mem"] = "CH 02 14.230 -> CH 03 14.260 -> CH 02"
                    bench.cfg_set(r, "walkie_mem", 0)
                    oa.wait_cfg(r, "the knob tuning again", lambda v: str(v) == "0", "walkie_mem", 4)
                    f0, ch0 = oa._st(r, "freq"), str(oa.cfg(r, "walkie_ch"))
                    r.send("knob main 1")
                    r.wait("the dial moved", lambda: oa._st(r, "freq") != f0, 4)
                    f1, ch1 = oa._st(r, "freq"), str(oa.cfg(r, "walkie_ch"))
                    r.send("knob main -1")
                    r.wait("the dial back", lambda: oa._st(r, "freq") == f0, 4)
                    out["vfo"] = {"from": f0, "to": f1, "step": r.state.get("step"), "ch": (ch0, ch1)}
                    if f1 in (14230000, 14260000) or not 0 < abs(f1 - f0) <= 10000 or ch1 != ch0:
                        raise Refused(f"{n}: with the knob tuning, a detent: {f0} -> {f1}, channel {ch0} -> {ch1}")
                return out
            with o.step("both: the knob through channels 2 and 3 with Main knob steps channels on, a step off") as s:
                o.changing += 1
                try:
                    res = oa.each(o, run, wait=60)
                    oa.align(o)
                finally:
                    o.changing -= 1
                s.confirm(str(res))
        return True, f"the main knob steps the walkie channels with the setting on, tunes with it off: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                oa.ssh(r, "set -- back\n" + oa.KEEP.format(f=oa.WALKIE_FILE))
            except (Refused, OSError, subprocess.SubprocessError):
                pass


# ---- input-x6200-mfk-inner-ring: the X6200's inner ring, written into its own input device ----

INNER_DEV = "/dev/input/event4"         # board.h BOARD_DEV_MFK_INNER (the X6200's), 'rotary3'


def _inner_axis(r):
    """The inner ring's axis (its node's REL bit), its node checked to be the ring's (never another device)"""
    d = next((x for x in _inputs(r) if x["dev"] == INNER_DEV), None)
    if not d or d["name"] != "rotary3" or not d["rel"] or d["bus"] == 5:
        raise Refused(f"{r.name}: {INNER_DEV} is not the MFK's inner ring ({d and d['name']!r}): nothing written")
    return (d["rel"] & -d["rel"]).bit_length() - 1


def _inner(o, r, axis, step):
    """One detent of the inner ring written into its own device (a claim at the radio, this test's own, taken back):
    the knob word it brought"""
    t0 = time.time()
    o.own_local += 1
    try:
        time.sleep(0.5)                 # clear of the remote's last injection (150 ms: control_owner.c)
        oa.ssh(r, _inject_sh(INNER_DEV, [[(EV_REL, axis, 1 if step > 0 else -1)]]), 10)
        return _knob_said(r, t0, 3.0)
    finally:
        time.sleep(0.3)
        _take_back(o, r)
        o.own_local -= 1


def _outer(r, step):
    """One detent of the outer ring (the remote's knob mfk: the ring's own device): the knob word it brought"""
    t0 = time.time()
    r.take_control()
    r.send(f"knob mfk {step}")
    return _knob_said(r, t0, 3.0)


def t_mfk_inner_ring(o):
    """The X6200 on its classic screen, the knob lines off (each knob's word then goes to the message box, the remote's
    msg): the outer ring changes the MFK's value, its control kept; one detent of the inner ring (written into its own
    input device, the ring's node checked) chooses another control, the outer ring then changes that one without a
    press; the inner ring back gives the first control again"""
    import orch_cable as oc
    n = "x6200"
    r = o.r[n]
    res = {}
    o.changing += 1
    try:
        axis = _inner_axis(r)
        with o.step(f"{n} on its classic screen, the knob lines off") as s:
            oc.classic(r)
            s.confirm(f"the inner ring's axis REL {axis}")
        with oa.cfg_kept(r, {"knob_info": 0}):
            time.sleep(1.0)
            with o.step(f"{n}: the outer ring a detent and back: the value moves, the control stays") as s:
                a, b = _outer(r, 1), _outer(r, -1)
                res["outer"] = (a, b)
                if not a or not b:
                    raise Refused(f"{n}: no knob word for the outer ring's detents ({a}, {b}; said "
                                  f"{[t for _, t in r.msgs][-3:]})")
                if a[0] != b[0] or a[1] == b[1]:
                    raise Refused(f"{n}: the outer ring: {a} then {b} (one control, two values wanted)")
                name0 = a[0]
                s.confirm(f"{name0}: {a[1]} -> {b[1]}")
            with o.step(f"{n}: the inner ring a detent: another control; the outer ring changes it") as s:
                c = _inner(o, r, axis, +1)
                res["inner"] = c
                if not c or c[0] == name0:
                    raise Refused(f"{n}: the inner ring's detent: {c} (another control than {name0} wanted)")
                d, e = _outer(r, 1), _outer(r, -1)
                res["outer_on_it"] = (d, e)
                if not d or not e or d[0] != c[0] or e[0] != c[0] or d[1] == e[1]:
                    raise Refused(f"{n}: on {c[0]} the outer ring said {d}, {e}")
                s.confirm(f"{name0} -> {c[0]}; {c[0]}: {d[1]} -> {e[1]}")
            with o.step(f"{n}: the inner ring back a detent: {name0} again") as s:
                f = _inner(o, r, axis, -1)
                res["inner_back"] = f
                if not f or f[0] != name0:
                    raise Refused(f"{n}: the inner ring back: {f} ({name0} wanted)")
                s.confirm(f"{f[0]}")
        return True, f"the X6200's inner ring chooses the MFK's control ({name0} -> {res['inner'][0]} -> {name0}), " \
                     f"the outer ring changes its value without a press", res
    except Refused as e:
        return False, str(e), res
    finally:
        o.changing -= 1
        _take_back(o, r)
        oa.home_both(o)


# ---- the hand mic's V/M, UP and DOWN by the remote's hkey ----

CH_DOC = {"version": 1, "channels": [
    {"name": "BENCHA", "frequency": 14210000, "mode": "USB", "agc": "AUTO", "pre": False, "att": False},
    {"name": "BENCHB", "frequency": 14230000, "mode": "LSB", "agc": "AUTO", "pre": False, "att": False}]}
CH_AT = {14210000: ("BENCHA", 2), 14230000: ("BENCHB", 0)}
CH_NAME_BOX = (10, 74, 200, 106)        # the classic screen's channel box, top left ('CH BENCHA')


def _hkey(r, name, hold=False):
    r.take_control()
    r.send(f"hkey {name} 1")
    time.sleep(1.4 if hold else 0.2)
    r.send(f"hkey {name} 0")


def t_handmic_remote(o):
    """The hand mic's keys the remote presses (hkey, as the base reports them), on both at once on the classic
    screen, Hand mic UP/DOWN on Channels, a channels file of two (kept aside, put back): UP recalls a channel (its dial,
    its mode, its name on the screen), UP again the other, DOWN the first again; with LOCK on UP still recalls; UP held
    a band up, DOWN held back to 20 m; every key in the GUI's log ('hand mic: key 0x.. (UP)'); V/M opens the Channels
    window"""
    import orch_cable as oc
    res = {}
    kept = contextlib.ExitStack()
    o.changing += 1
    try:
        for r in o.r.values():
            kept.enter_context(_kept(r, "/mnt/channels.json"))
            oa.ssh(r, f"cat > /mnt/channels.json <<'EOF'\n{json.dumps(CH_DOC)}\nEOF")
            kept.enter_context(oa.cfg_kept(r, {"mic_updown": 0}))

        def run(n, r):
            out = {}
            oc.classic(r)
            bench.ensure(r, {"freq": 14200000, "mode": 2})
            logs0 = len(_log_lines(r, "hand mic: key"))
            seen = []
            for k in ("UP", "UP", "DOWN"):
                f0 = oa._st(r, "freq")
                _hkey(r, k)
                r.wait(f"{k}: a channel's dial", lambda: oa._st(r, "freq") in CH_AT and oa._st(r, "freq") != f0, 4)
                f = oa._st(r, "freq")
                time.sleep(0.4)
                p = oa.shot(o, r, f"handmic {k} {len(seen)}")
                # the classic screen's 'CH BENCHA' box read alone: the whole screen's read lost it on both (12-04)
                name = oa.ocr_has(oa.ocr(p, psm=11), CH_AT[f][0]) or oa.ocr_has(oa.ocr(p, box=CH_NAME_BOX, psm=7),
                                                                                CH_AT[f][0])
                seen.append((k, f, r.state.get("mode"), name))
                if int(r.state.get("mode", -1)) != CH_AT[f][1]:
                    raise Refused(f"{n}: {k} recalled {f} in mode {r.state.get('mode')} ({CH_AT[f][1]} wanted)")
            out["recall"] = seen
            if seen[1][1] == seen[0][1] or seen[2][1] != seen[0][1]:
                raise Refused(f"{n}: UP, UP, DOWN recalled {[x[1] for x in seen]}")
            if not any(x[3] for x in seen):
                raise Refused(f"{n}: no channel's name read on the screen after a recall ({seen})")
            r.send("set lock 1")
            r.wait("the lock on", lambda: bool(r.state.get("ulock")), 4)
            f0 = oa._st(r, "freq")
            _hkey(r, "UP")
            locked_ok = _until(lambda: oa._st(r, "freq") in CH_AT and oa._st(r, "freq") != f0, 4)
            r.send("set lock 0")
            r.wait("the lock off", lambda: not r.state.get("ulock"), 4)
            out["with_lock"] = locked_ok
            if not locked_ok:
                raise Refused(f"{n}: with LOCK on, UP recalled nothing (LOCK lets it through)")
            _hkey(r, "UP", hold=True)
            up = _until(lambda: not _in_band(r.state.get("freq"), *B20), 5)
            fu = oa._st(r, "freq")
            _hkey(r, "DOWN", hold=True)
            down = _until(lambda: _in_band(r.state.get("freq"), *B20), 5)
            out["band_up_down"] = (fu, oa._st(r, "freq"))
            if not (up and down):
                raise Refused(f"{n}: UP held: {fu} (another band wanted), DOWN held: {r.state.get('freq')} (20 m)")
            new = _log_lines(r, "hand mic: key")[logs0:]
            out["log"] = new[-3:]
            if not any("(UP)" in x for x in new) or not any("(DOWN)" in x for x in new):
                raise Refused(f"{n}: the GUI's log has no 'hand mic: key .. (UP)/(DOWN)' ({new[-4:]})")
            bench.ensure(r, {"freq": 14200000, "mode": 2})
            _hkey(r, "VM")
            time.sleep(1.5)
            texts = [oa.flat(t) for t in oa.fkeys(r)[0]]
            out["vm"] = (oa.win(r), texts)
            if not (oa.win(r).lower().startswith("channel") or any(t.startswith("Add") for t in texts)):
                raise Refused(f"{n}: V/M: no Channels window ({oa.win(r)!r}, {texts})")
            r.send("close")
            return out
        with o.step("both: UP, UP, DOWN, UP with LOCK, UP and DOWN held, V/M") as s:
            res = oa.each(o, run, wait=120)
            s.confirm(str({n: v.get("recall") for n, v in res.items()}))
        return True, f"the hand mic's UP/DOWN recall the channels (LOCK too), held step the band, V/M opens Channels " \
                     f"on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        o.changing -= 1
        for r in o.r.values():
            try:
                r.send("set lock 0")
            except Exception:  # noqa: BLE001
                pass
        kept.close()
        oa.home_both(o)


# ---- the hand mics' other keys: the owner presses them ----

BANDS_M = {160: (1800000, 2000000), 80: (3500000, 4000000), 60: (5330000, 5410000), 40: (7000000, 7300000),
           30: (10100000, 10150000), 20: B20, 17: (18068000, 18168000), 15: (21000000, 21450000),
           12: (24890000, 24990000), 10: (28000000, 29700000), 6: (50000000, 54000000)}
MODE_NEXT = {0: 2, 1: 2, 2: 4, 3: 4, 4: 5, 5: 6, 6: 7}      # screen_main.c mic MODE: LSB USB CW CW-R AM NFM (SAM WFM)


def _picture_moved(o, r, label, act):
    """How much the screen's middle changed with act() against two pictures without it (0-1 each)"""
    import orch_cov_ui as ou
    box = (100, 60, 700, 380)
    a = oa.shot(o, r, f"{label} a")
    time.sleep(0.6)
    b = oa.shot(o, r, f"{label} b")
    act()
    time.sleep(1.5)
    c = oa.shot(o, r, f"{label} c")
    if not (a and b and c):
        return None, None
    return ou._diff(a, b, box), ou._diff(b, c, box)


def t_handmic_owner(o, n):
    """The owner at n with its hand mic (n's own: the X6100's mic on the X6100, the H-22 on the X6200), each step on
    both radios' banners, the classic screen, the radio's state read as each is done: a digit selects the band printed
    on it (the H-22's other map), F-INP with digits and the dot tunes, with LOCK on F-INP opens no box, F1 steps up and
    held down, MODE the next mode and held DIG; the X6100 mic's XFC (VFO), SPCH (lock), FIL (the filter page), GENE
    (the SWL panel) and NW (a channel saved); the H-22's VOL+/VOL- (and held), A/B, BAND UP/DOWN; every key in the GUI's
    log. TUNER is never asked (held it tunes: the base's own carrier)"""
    H.owner_gate("hands", f"someone at the {n.upper()} with its hand mic for the steps on its banner")
    import orch_cable as oc
    r = o.r[n]
    res = {}
    h22 = n == "x6200"
    try:
        with _kept(r, "/mnt/channels.json"), _own(o), \
                bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                            f"handmic-owner {n}: the owner's keys move {n}'s dial and mode, {_other(n)} waits"):
            oc.classic(r)
            bench.ensure(r, {"freq": 14200000, "mode": 2, "vol": 0})
            logs0 = len(_log_lines(r, "hand mic: key"))

            def band(m):
                return lambda: _in_band(r.state.get("freq"), *BANDS_M[m])

            steps = []
            if h22:
                steps += [("press the H-22's 8 (15 m)", band(15)), ("press the H-22's 6 (20 m)", band(20)),
                          ("press the H-22's * (10 m)", band(10)), ("press the H-22's 6 again (20 m)", band(20))]
            else:
                steps += [("press the mic's 7 (15 m)", band(15)), ("press the mic's 5 (20 m)", band(20))]
            for text, cond in steps:
                with o.step(f"{n}: {text}") as s:
                    s.confirm(f"{_ask(o, n, text, cond, 120)} s, {r.state.get('freq')}")
            fin, dot = ("#", "*") if h22 else ("F-INP", ".")
            with o.step(f"{n}: {fin}, 7{dot}074, {fin}: 7.074 MHz") as s:
                took = _ask(o, n, f"press {fin}, then 7 {dot} 0 7 4, then {fin}",
                            lambda: oa._st(r, "freq") == 7074000, 150)
                res["finp"] = took
                s.confirm(f"7074000 in {took} s")
            r.take_control()
            r.send("set lock 1")
            r.wait("the lock on", lambda: bool(r.state.get("ulock")), 4)
            with o.step(f"{n}: LOCK on, {fin}: no frequency box") as s:
                n0 = len(_log_lines(r, "hand mic: key"))
                moved = {}

                def wait_key():
                    _ask(o, n, f"press {fin} once (the lock is on: no box may open)",
                         lambda: len(_log_lines(r, "hand mic: key")) > n0, 120, every=1.0)
                alone, box = _picture_moved(o, r, f"handmic {n} finp locked", wait_key)
                moved.update(alone=alone, box=box)
                res["finp_locked"] = moved
                r.take_control()
                r.send("set lock 0")
                r.wait("the lock off", lambda: not r.state.get("ulock"), 4)
                if alone is not None and box > max(0.03, 2.5 * alone + 0.02):
                    raise Refused(f"{n}: with LOCK on, {fin} changed the screen's middle {box:.1%} (by itself "
                                  f"{alone:.1%}): a box opened?")
                if oa._st(r, "freq") != 7074000:
                    raise Refused(f"{n}: with LOCK on the dial moved to {r.state.get('freq')}")
                s.confirm(f"the middle {box:.1%} (by itself {alone:.1%})" if alone is not None else "no pictures")
            bench.ensure(r, {"freq": 14200000, "mode": 2})
            with o.step(f"{n}: F1 steps up, F1 held steps down") as s:
                st0 = oa._st(r, "step")
                _ask(o, n, "press F1 once", lambda: oa._st(r, "step") != st0, 120)
                st1 = oa._st(r, "step")
                _ask(o, n, "hold F1 for a second", lambda: oa._st(r, "step") == st0, 120)
                res["f1"] = (st0, st1)
                if not st1 or not st0 or st1 <= st0:
                    raise Refused(f"{n}: F1's step {st0} -> {st1} (up wanted)")
                s.confirm(f"step {st0} -> {st1} -> {st0}")
            with o.step(f"{n}: MODE the next mode, held DIG on") as s:
                m0 = int(r.state.get("mode", -1))
                _ask(o, n, "press MODE once", lambda: int(r.state.get("mode", -1)) != m0, 120)
                m1 = int(r.state.get("mode", -1))
                r.take_control()
                bench.ensure(r, {"mode": 2})
                _ask(o, n, "hold MODE for a second (USB: DIG on)", lambda: int(r.state.get("mode", -1)) == 3, 120)
                res["mode"] = (m0, m1, 3)
                r.take_control()
                bench.ensure(r, {"mode": 2})
                if m1 != MODE_NEXT.get(m0):
                    raise Refused(f"{n}: MODE from {m0} gave {m1} ({MODE_NEXT.get(m0)} wanted)")
                s.confirm(f"{m0} -> {m1}; held: USB-D")
            with o.step(f"{n}: V/M opens the Channels window") as s:
                _ask(o, n, "press V/M once", lambda: oa.win(r).lower().startswith("channel") or
                     any(oa.flat(t).startswith("Add") for t in oa.fkeys(r)[0]), 120, every=1.0)
                r.take_control()
                r.send("close")
                s.confirm("the Channels window")
            if h22:
                with o.step(f"{n}: VOL+ a step, held it climbs, VOL- held down; A/B; BAND UP and DOWN") as s:
                    v0 = oa._st(r, "vol")
                    _ask(o, n, "press VOL+ once", lambda: oa._st(r, "vol") == v0 + 1, 120)
                    _ask(o, n, "hold VOL+ for two seconds", lambda: oa._st(r, "vol") >= v0 + 4, 120)
                    vmax = oa._st(r, "vol")
                    _ask(o, n, "hold VOL- till the volume is 0", lambda: oa._st(r, "vol") <= v0, 120)
                    vf = oa._st(r, "vfo")
                    _ask(o, n, "press A/B once", lambda: oa._st(r, "vfo") != vf, 120)
                    _ask(o, n, "press A/B again", lambda: oa._st(r, "vfo") == vf, 120)
                    _ask(o, n, "press the side key BAND UP", lambda: not _in_band(r.state.get("freq"), *B20), 120)
                    _ask(o, n, "press the side key BAND DOWN", band(20), 120)
                    res["h22"] = {"vol": (v0, vmax), "vfo": vf}
                    s.confirm(str(res["h22"]))
            else:
                with o.step(f"{n}: XFC, SPCH, FIL, GENE, NW") as s:
                    vf = oa._st(r, "vfo")
                    _ask(o, n, "press XFC once", lambda: oa._st(r, "vfo") != vf, 120)
                    _ask(o, n, "press XFC again", lambda: oa._st(r, "vfo") == vf, 120)
                    _ask(o, n, "press SPCH once (the lock)", lambda: bool(r.state.get("ulock")), 120)
                    _ask(o, n, "press SPCH again", lambda: not r.state.get("ulock"), 120)
                    t0 = [oa.flat(t) for t in oa.fkeys(r)[0]]
                    _ask(o, n, "press FIL once", lambda: [oa.flat(t) for t in oa.fkeys(r)[0]] != t0, 120)
                    fil = [oa.flat(t) for t in oa.fkeys(r)[0]]
                    k0 = len(_log_lines(r, "hand mic: key"))
                    alone, gene = _picture_moved(o, r, f"handmic {n} gene", lambda: _ask(
                        o, n, "press GENE once (the SWL panel)", lambda: len(_log_lines(r, "hand mic: key")) > k0, 120,
                        every=1.0))
                    c0 = len(json.loads(oa.ssh(r, "cat /mnt/channels.json")).get("channels", []))
                    _ask(o, n, "press NW once (the station saved as a channel)",
                         lambda: len(json.loads(oa.ssh(r, "cat /mnt/channels.json")).get("channels", [])) > c0, 120,
                         every=1.5)
                    res["x6100_keys"] = {"fil": fil, "gene_moved": gene, "gene_alone": alone}
                    if alone is not None and gene < max(0.03, 2.0 * alone):
                        raise Refused(f"{n}: GENE changed the screen {gene:.1%} (by itself {alone:.1%}): no SWL panel?")
                    s.confirm(str(res["x6100_keys"]))
            new = _log_lines(r, "hand mic: key")[logs0:]
            res["log"] = len(new)
            if not new:
                raise Refused(f"{n}: no 'hand mic: key' line in the GUI's log for the owner's presses")
        return True, f"{n}'s hand mic, pressed by the owner: bands, the frequency box (none with LOCK), F1, MODE, " \
                     f"{'the H-22 keys' if h22 else 'XFC/SPCH/FIL/GENE/NW'}; {len(new)} keys in the log", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            r.take_control()
            r.send("set lock 0")
            bench.ensure(r, {"vol": 0})
        except Refused:
            pass
        oa.home_both(o)


# ---- settings-keys-paddle: a USB paddle the owner plugs in ----

def t_keys_paddle(o):
    """The owner plugs a USB paddle into each radio in turn (in USB: nothing keys): the GUI's log says 'Paddle on ...',
    Settings > Keys' PADDLE card reads Connected with it; with the focus hook, Learn dit and dah is pressed and the
    owner keys a dit then a dah: the card shows them learned (the paddle settings put back as found); unplugged after"""
    H.owner_gate("hands", "a USB paddle plugged into each radio in turn as the banner asks")
    res = {}
    keep = ("paddle_kbd", "paddle_btn", "paddle_midi", "paddle_ser", "paddle_swap")
    try:
        with _own(o):
            for n, r in _both(o):
                out = res[n] = {}
                was = {k: oa.cfg(r, k) for k in keep}
                try:
                    bench.ensure(r, {"mode": 2})
                    with o.step(f"{n}: the owner plugs the paddle in; the log and Settings > Keys say it") as s:
                        k0 = len(_log_lines(r, "Paddle on "))
                        _ask(o, n, "plug the USB paddle into this radio (USB mode: nothing keys)",
                             lambda: len(_log_lines(r, "Paddle on ")) > k0, 240, every=1.5)
                        out["log"] = _log_lines(r, "Paddle on ")[-1][-80:]
                        _settings(r, "Keys")
                        p, txt = _page_text(o, r, "keys paddle", down=8)
                        flat = " ".join(txt.split())
                        m = re.search(r"CONNECTED\s+(\S.{0,30})", flat)
                        out["connected"] = m.group(1) if m else None
                        if "PADDLE" not in flat or not m or re.match(r"(NONE|-|NOTHING)", m.group(1)):
                            raise Refused(f"{n}: the PADDLE card reads no paddle Connected ({flat[:160]!r})")
                        s.confirm(f"{out['log']!r}; Connected {out['connected']!r}")
                    with o.step(f"{n}: Learn dit and dah (the focus hook): the owner keys a dit, then a dah") as s:
                        try:
                            _focus(r)
                        except Refused as e:
                            out["learn"] = str(e)
                            s.confirm(f"not run: {e}")
                        else:
                            p0 = oa.cfg(r, "paddle_kbd"), oa.cfg(r, "paddle_btn"), oa.cfg(r, "paddle_ser")
                            t0 = time.time()
                            _press_on(r, r"^Learn", SET_NAMES)
                            # learned: a map changed, or (codes the same as before) the card's word on the dah
                            _ask(o, n, "key ONE dit, then ONE dah on the paddle",
                                 lambda: (oa.cfg(r, "paddle_kbd"), oa.cfg(r, "paddle_btn"),
                                          oa.cfg(r, "paddle_ser")) != p0 or
                                 any(re.search(r"\bdah\b", t, re.I) for t in oa.msgs_since(r, t0)), 120, every=1.0)
                            out["learn"] = "learned"
                            out["said"] = oa.msgs_since(r, t0)[-2:]
                            s.confirm(f"the paddle's codes learned ({out['said']})")
                    _settings_close(r)
                    _ask(o, n, "unplug the paddle now", _after(20), 30)
                finally:
                    for k, v in was.items():
                        try:
                            if str(oa.cfg(r, k)) != str(v):
                                bench.cfg_set(r, k, v)
                        except Refused:
                            pass
        learned = [n for n in res if res[n].get("learn") == "learned"]
        said = f"on {learned}" if learned else "not run"
        return True, f"the paddle seen on both (log, PADDLE card); Learn {said}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# ---- Field Ops: Spot asks first (no post), Upload QRZ with no log ----

def _field_home_both(o):
    """Field Ops open on both, home (Back from wherever), without the test calls"""
    oa.open_both(o, 118, "Field Ops")

    def home(n, r):
        for _ in range(3):
            if oa._fstate(r).get("screen") == "0":
                return True
            k = oa.fkey_of(r, r"^Back$")
            if not k:
                raise Refused(f"{n}: Field Ops not home and no Back ({[oa.flat(t) for t in oa.fkeys(r)[0]]})")
            oa.press(r, k, FIELD_NAMES, rest=1.0)
        raise Refused(f"{n}: Field Ops not home")
    return oa.each(o, home)


def t_field_spot_preview(o):
    """Field Ops on both with a CB call (Field Ops posts nothing for one: no spot could go out by mistake): a POTA
    reference typed, Spot pressed once: the button reads 'Spot?', 'Press Spot again to post REF 14xxx.x MODE' said;
    5 s later it reads 'Spot' again by itself and nothing was posted (no spot's word, not even the CB refusal)"""
    res = {}
    try:
        refs = oa._refs(o.r[H.A])
        ref = oa._ref_of(refs, "P", r"[A-Z0-9]+-\d{4,5}")[0]
        H.test_calls(o)
        with oa.field_kept(o), oa.cfg_kept(o.r[H.A], {"callsign": oa.CB_TEST_CALL}), \
                oa.cfg_kept(o.r[H.B], {"callsign": oa.CB_TEST_CALL}):
            oa._pos_forget(o)
            _field_home_both(o)

            def one(n, r):
                out = {}
                oa._field_tile(o, r, "POTA")
                oa._field_type(r, r"^Ref", ref)
                oa._fwait(r, f"{ref} chosen", lambda x: (x.get("ref_f") or ["", ""])[1] == ref, 6)
                k = oa._to_label(r, r"^Spot\??$", FIELD_NAMES)
                t0 = time.time()
                oa.press_if(r, k, r"^Spot$", FIELD_NAMES, rest=0.5)
                out["label"] = oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])
                out["said"] = oa.wait_msg(r, t0, rf"Press Spot again to post {re.escape(ref)} \d+\.\d", 4)
                if out["label"] != "Spot?":
                    raise Refused(f"{n}: after one press Spot reads {out['label']!r} ('Spot?' wanted)")
                time.sleep(5.5)
                r.take_control()
                out["after"] = oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])
                bad = [t for t in oa.msgs_since(r, t0) if re.search(r"spot:|spot on the DX|No spot with a CB", t, re.I)]
                if out["after"] != "Spot" or bad:
                    raise Refused(f"{n}: 5 s after: Spot reads {out['after']!r}, said {bad}")
                oa._field_back(o, r)
                return out
            with o.step(f"both: POTA {ref} typed, Spot once: 'Spot?' and its preview, 'Spot' again 5 s later") as s:
                res = oa.each(o, one, wait=90)
                s.confirm(str({n: v["said"] for n, v in res.items()}))
        return True, f"Spot asks first on both ('Spot?', {res[H.A]['said']!r}) and goes back to Spot unposted", res
    except Refused as e:
        return False, str(e), res


def t_field_qrz_nolog(o):
    """Field Ops' LOGBOOK on each radio whose state names no activation log (else never pressed: it would upload):
    Upload QRZ says 'No log to upload'"""
    res = {}
    try:
        with oa.field_kept(o):
            _field_home_both(o)

            def one(n, r):
                st = oa._fstate(r)
                log = st.get("log", "")
                if log and oa.ssh(r, f"[ -e '{log}' ] && echo yes || echo no").strip() == "yes":
                    return {"skipped": "an activation log is named: Upload QRZ not pressed (it would upload)"}
                oa._field_tile(o, r, "LOG")
                k = oa._to_label(r, r"^Upload\s*QRZ", FIELD_NAMES)
                t0 = time.time()
                oa.press_if(r, k, r"^Upload\s*QRZ", FIELD_NAMES, rest=0.5)
                said = oa.wait_msg(r, t0, r"No log to upload", 4)
                oa._field_back(o, r)
                return {"said": said}
            with o.step("both: LOGBOOK, Upload QRZ with no log: 'No log to upload'") as s:
                res = oa.each(o, one, wait=60)
                s.confirm(str(res))
        if all("skipped" in v for v in res.values()):
            return None, f"not run: both radios have an activation log named ({res})", res
        return True, f"Upload QRZ with no log says so: {res}", res
    except Refused as e:
        return False, str(e), res


def t_field_qrz_upload(o):
    """The owner's activation log uploaded to their QRZ.com logbook (their word: owner_ok_qrz, and a paid Logbook key on
    the web page's Field Ops): on each radio whose Field Ops names a log, Upload QRZ: 'QRZ: N sent, M already there'
    (refused ones named after it) or 'QRZ: HTTP <code>'; a radio without a QRZ profile says 'No QRZ profile'"""
    H.owner_gate("internet", "Field Ops' Upload QRZ (QRZ.com)")
    _word("qrz", "Upload QRZ writes the activation log into the owner's QRZ.com logbook")
    res = {}
    try:
        with oa.field_kept(o):
            _field_home_both(o)

            def one(n, r):
                st = oa._fstate(r)
                log = st.get("log", "")
                if not log or oa.ssh(r, f"[ -e '{log}' ] && echo yes || echo no").strip() != "yes":
                    return {"skipped": "no activation log named"}
                oa._field_tile(o, r, "LOG")
                k = oa._to_label(r, r"^Upload\s*QRZ", FIELD_NAMES)
                t0 = time.time()
                oa.press_if(r, k, r"^Upload\s*QRZ", FIELD_NAMES, rest=0.5)
                said = oa.wait_msg(r, t0, r"QRZ: \d+ sent, \d+ already there|QRZ: HTTP \d+|No QRZ profile|QRZ: ", 90)
                oa._field_back(o, r)
                return {"said": said}
            with o.step("each radio with a log: Upload QRZ, QRZ.com's answer said") as s:
                res = oa.each(o, one, wait=150)
                s.confirm(str(res))
        sent = {n: v for n, v in res.items() if re.search(r"QRZ: \d+ sent", v.get("said", ""))}
        if not sent:
            return False, f"no 'QRZ: N sent' on either radio: {res}", res
        return True, f"QRZ.com took the log: {sent}", res
    except Refused as e:
        return False, str(e), res


def t_field_spot_post(o):
    """A real POTA activation by the owner with their own callsign (their word: owner_ok_pota_activation), Field Ops in
    POTA active on one of the radios; the test only watches what the radio says and its DX cluster spots: Spot pressed
    twice by the owner -> 'POTA spot: ...' (pota.app) and '... spot on the DX clusters: REF khz MODE' with the radio's
    own 'spots' line carrying 'POTA REF MODE'; after the owner transmits, QSYs 1 kHz+ and stays a minute, Re-spot posts
    by itself; End posts the QRT"""
    H.owner_gate("internet", "Field Ops' POTA spots on pota.app and the DX cluster")
    _word("pota_activation", "a real POTA activation by the owner with their own callsign (its spots are public)")
    res = {}
    try:
        act = None
        for n, r in _both(o):
            st = oa._fstate(r)
            if st.get("active") == "1" and st.get("prog") == "P":
                act = n
        if not act:
            raise Refused("no radio has a POTA activation running (Field Ops, POTA, Start)")
        r = o.r[act]
        if re.fullmatch(r"Q\dTST", str(oa.cfg(r, "callsign")).upper()):
            raise Refused(f"{act} carries a test call: no public spot with it")
        ref = (oa._fstate(r).get("ref_f") or ["", ""])[1]
        o.roles = {act: "TX", _other(act): "RX"}       # the owner's own overs: the guard not to stop them as strays
        with _own(o):
            with o.step(f"{act}: the owner's Spot (twice): pota.app and the DX cluster say it") as s:
                t0 = time.time()
                _ask(o, act, "press Spot twice (POTA self-spot)", lambda: any(
                    re.search(r"POTA spot:", t) for t in oa.msgs_since(r, t0)), 300, every=1.0)
                time.sleep(5.0)
                said = oa.msgs_since(r, t0)
                with r.lock:
                    spots = [x for at, x in list(r.lines) if at >= t0 and x.startswith("spots ")]
                res["spot"] = [t for t in said if "spot" in t.lower()][-3:]
                res["cluster"] = any(f"POTA {ref}" in x for x in spots)
                if not any(re.search(r"spot on the DX clusters", t) for t in said):
                    raise Refused(f"{act}: no DX cluster spot said ({res['spot']})")
                s.confirm(str(res["spot"]))
            with o.step(f"{act}: after a transmission, a QSY of 1 kHz+ held a minute: Re-spot by itself") as s:
                if str(oa.cfg(r, "field_respot")) != "1":
                    raise Refused(f"{act}: Re-spot is off (field_respot 0)")
                t1 = time.time()
                _ask(o, act, "make a QSO (transmit), then QSY 1 kHz or more and stay a minute",
                     lambda: any(re.search(r"POTA spot:", t) for t in oa.msgs_since(r, t1)), 900, every=2.0)
                res["respot"] = [t for t in oa.msgs_since(r, t1) if "spot" in t.lower()][-2:]
                s.confirm(str(res["respot"]))
            with o.step(f"{act}: End: the QRT spot") as s:
                t2 = time.time()
                _ask(o, act, "End the activation (End twice)", lambda: oa._fstate(r).get("active") == "0", 900,
                     every=2.0)
                time.sleep(8.0)
                res["qrt"] = [t for t in oa.msgs_since(r, t2) if re.search(r"spot|QRT", t, re.I)][-3:]
                if not any(re.search(r"QRT|spot", t, re.I) for t in res["qrt"]):
                    raise Refused(f"{act}: End said no QRT spot ({oa.msgs_since(r, t2)[-4:]})")
                s.confirm(str(res["qrt"]))
        return True, f"the owner's POTA activation on {act}: spotted (pota.app, the cluster), re-spotted after a " \
                     f"QSY, QRT at End", res
    except Refused as e:
        return False, str(e), res
    finally:
        o.roles = {H.A: "RX", H.B: "RX"}


BAND_COLUMN_BOX = (12, 88, 90, 364)     # the Bands tile's BAND column: 160m ... 10m
BAND_LABELS = ("160M", "80M", "60M", "40M", "30M", "20M", "17M", "15M", "12M", "10M")


def _band_column(p):
    """The band labels read in the Bands tile's own column, the font's look-alikes taken (the X6100's '168M', '44M'
    for 160m and 40m, 12-04), each read row standing for one label"""
    rows = [re.sub(r"[^A-Z0-9]", "", x.upper()) for x in oa.ocr(p, box=BAND_COLUMN_BOX, psm=11, stretch=True)
            .splitlines()]
    found = set()
    for row in rows:
        for lab in BAND_LABELS:
            if lab not in found and len(row) == len(lab) and oa.ocr_alike(row, lab):
                found.add(lab)
                break
    return {lab[:-1] for lab in found}


def t_field_bands_rbn(o):
    """Field Ops' Bands tile on both, open 60 s: its rows read per band spot counts and an activity word (HIGH, GOOD,
    FAIR, POOR); while it is open the radio holds a connection to the RBN's telnet (port 7000), still with Back to Field
    Ops' home (the RBN is Field Ops' own), none 10 s after Field Ops closes"""
    H.owner_gate("internet", "Field Ops' Bands tile: the DX cluster's and the RBN's spots (read only)")
    res = {}

    def rbn(r):
        return oa.ssh(r, "netstat -tn 2>/dev/null | grep -c ':7000 .*ESTABLISHED'; true").strip()
    try:
        with oa.field_kept(o):
            _field_home_both(o)
            with o.step("both: the Bands tile, 60 s: the counts and activity read, the RBN connected") as s:
                oa.each(o, lambda n, r: oa._field_tile(o, r, "BANDS"))
                time.sleep(60)
                for n, r in _both(o):
                    p = oa.shot(o, r, "field bands")
                    txt = (oa.ocr(p, psm=6, stretch=True) + "\n" + oa.ocr(p, psm=11)).upper()
                    words = sorted(set(re.findall(r"\b(HIGH|GOOD|FAIR|POOR)\b", txt)))
                    bands = sorted(set(re.findall(r"\b(160|80|60|40|30|20|17|15|12|10|6)\s?M\b", txt)) |
                                   _band_column(p))
                    conn = rbn(r)
                    res[n] = {"activity": words, "bands": bands, "rbn": conn}
                    if not words or len(bands) < 4 or conn in ("", "0"):
                        raise Refused(f"{n}: the Bands tile: activity {words}, bands {bands}, RBN connections {conn} "
                                      f"({' '.join(txt.split())[:140]!r})")
                s.confirm(str(res))
            # The RBN is Field Ops' own, not the tile's: started as Field Ops opens, stopped as it closes
            # (dialog_field.c construct/destruct_cb, field/rbn.c); Back from the tile stays in Field Ops
            with o.step("both: Back to Field Ops' home: the RBN still held; Field Ops closed: closed in 10 s") as s:
                oa.each(o, lambda n, r: oa._field_back(o, r))
                time.sleep(3)
                held = {n: rbn(r) for n, r in _both(o)}
                for r in o.r.values():
                    bench.close_apps(r)
                time.sleep(10)
                left = {n: rbn(r) for n, r in _both(o)}
                res["rbn_after"] = {"back": held, "closed": left}
                if any(v in ("", "0") for v in held.values()):
                    raise Refused(f"the RBN gone with Back to Field Ops' home: {held}")
                if any(v not in ("", "0") for v in left.values()):
                    raise Refused(f"the RBN still connected 10 s after Field Ops closed: {left}")
                s.confirm(str(res["rbn_after"]))
        return True, f"the Bands tile reads counts and activity on both, the RBN connected only while Field Ops is " \
                     f"open: {res}", res
    except Refused as e:
        return False, str(e), res


# ---- field-rec-cq: the voice CQ the owner speaks ----

def t_field_rec_cq(o):
    """Field Ops' Rec CQ on each radio in turn (SOTA, its page 2), the owner speaking into its hand mic: 'Recording
    "CQ SOTA": speak, then Stop rec', no 'No audio' while they speak, Stop rec: 'Saved "CQ SOTA": CQ sends it in
    SSB', /mnt/msg/CQ SOTA.mp3 written; again without Stop: it stops by itself at 60 s; MSG > Voice (the MSG key in USB)
    lists CQ SOTA. The file as found after"""
    H.owner_gate("hands", "someone at each radio in turn to speak into its hand mic for the voice CQ")
    import orch_cable as oc
    res = {}
    path = "/mnt/msg/CQ SOTA.mp3"
    try:
        kept = contextlib.ExitStack()
        with kept:
            for r in o.r.values():
                kept.enter_context(_kept(r, path))
            with oa.field_kept(o), _own(o):
                H.test_calls(o)
                _field_home_both(o)
                for n, r in _both(o):
                    out = res[n] = {}
                    with o.step(f"{n}: SOTA, Rec CQ, the owner speaks, Stop rec: saved") as s:
                        oa._field_tile(o, r, "SOTA")
                        k = oa._to_label(r, r"^Rec\s*CQ", FIELD_NAMES)
                        t0 = time.time()
                        oa.press_if(r, k, r"^Rec\s*CQ", FIELD_NAMES, rest=0.5)
                        out["rec"] = oa.wait_msg(r, t0, r'Recording "CQ SOTA"', 4)
                        _ask(o, n, "speak into the hand mic now (about 6 s)", _after(9), 20)
                        quiet = [t for t in oa.msgs_since(r, t0) if "No audio" in t]
                        oa.press_if(r, k, r"^Stop\s*rec", FIELD_NAMES, rest=0.8)
                        out["saved"] = oa.wait_msg(r, t0, r'Saved "CQ SOTA"', 4)
                        size = oa.ssh(r, f"ls -l '{path}' 2>/dev/null | awk '{{print $5}}'; true").strip()
                        out["size"] = size
                        if quiet:
                            raise Refused(f"{n}: the radio heard no audio while the owner spoke: {quiet[0]!r}")
                        if not size.isdigit() or int(size) < 2000:
                            raise Refused(f"{n}: {path} is {size or 'not there'} bytes after Stop rec")
                        s.confirm(f"{out['saved']!r}, {size} bytes")
                    with o.step(f"{n}: Rec CQ again, no Stop: it stops by itself at 60 s") as s:
                        t1 = time.time()
                        oa.press_if(r, k, r"^Rec\s*CQ", FIELD_NAMES, rest=0.5)
                        oa.wait_msg(r, t1, r'Recording "CQ SOTA"', 4)
                        ended = _until(lambda: re.match(r"^Rec\s*CQ", oa.flat(oa.fkeys(r)[0][int(k[1]) - 1])), 70, 1.0)
                        took = round(time.time() - t1, 1)
                        out["cap_s"] = took
                        if not ended or took < 55:
                            raise Refused(f"{n}: the second recording ended {ended} after {took} s (60 s wanted)")
                        s.confirm(f"stopped by itself after {took} s")
                    oa._field_back(o, r)
            with o.step("each: MSG in USB on the classic screen: Voice lists CQ SOTA") as s:
                for n, r in _both(o):
                    oc.classic(r)
                    bench.ensure(r, {"mode": 2})
                    bench.tap(r, "MSG")
                    time.sleep(1.5)
                    txt = oa.ocr(oa.shot(o, r, "msg voice"), psm=11) + oa.ocr(oa.shot(o, r, "msg voice 2"), psm=6)
                    r.send("close")
                    res[n]["listed"] = oa.ocr_has(txt, "CQ SOTA")
                    if not res[n]["listed"]:
                        raise Refused(f"{n}: MSG > Voice does not list CQ SOTA ({' '.join(txt.split())[:120]!r})")
                s.confirm("listed on both")
        return True, f"the voice CQ recorded, saved, capped at 60 s and listed on both: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- FT8 off the air (the owner's antenna): Auto Sync, Auto's POTA first ----

def _ft8_open_own(o, dial):
    """The FT8 app open on both in FT8 on dial, Auto off, alike, on the radios' own calls (orch's ft8_both without its
    test calls: what goes on the air off the cable carries the owner's call, never a test call)"""
    for n, r in _both(o):
        if re.fullmatch(r"Q\dTST", str(oa.cfg(r, "callsign")).upper()):
            raise Refused(f"{n} carries a test call ({oa.cfg(r, 'callsign')}): never on the air off the cable with it "
                          f"(the run puts the own calls back at its end)")
    o.changing += 1
    try:
        for r in o.r.values():
            r.send("ft8 open")
        for r in o.r.values():
            r.wait("the FT8 app", lambda r=r: r.ft8.get("open") == 1, 10)
            time.sleep(1.0)
            for _ in range(3):
                if r.state.get("app") == "FT8":
                    break
                p = r.ft8.get("proto")
                r.send("ft8 mode")
                r.wait("FT8's protocol stepped", lambda r=r, p=p: r.ft8.get("proto") != p, 5)
                time.sleep(0.8)
            if r.state.get("app") != "FT8":
                raise Refused(f"{r.name}: its FT8 app not in FT8 ({r.state.get('app')})")
        th = [threading.Thread(target=bench.ft8_to_band, args=(r, dial)) for r in o.r.values()]
        [t.start() for t in th]
        [t.join(40) for t in th]
        for r in o.r.values():
            if r.ft8.get("auto"):
                r.send("ft8 auto")
                r.wait("Auto off", lambda r=r: not r.ft8.get("auto"), 5)
        H.alike(o, ("freq", "mode"))
    finally:
        o.changing -= 1


FT8_SLOT_RECS = [f"ft8_20m_slot{i}.wav" for i in range(1, 7)]   # radio_captures/: the X6200's own 20 m capture


def _ft8_slots_wav(local, repeats=2):
    """The repository's six recorded 20 m FT8 slots (radio_captures/ft8_20m_slot1-6.wav: the X6200's own capture at
    12 kHz, 7 to 13 stations each at a DT about 0, ft8_20m_decodes.txt), each padded to its 15 s, repeats times over,
    as a 44.1 kHz WAV for rxwav (to start on a slot's start)"""
    import wave
    import numpy as np
    from scipy.signal import resample_poly
    top = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parts = []
    for name in FT8_SLOT_RECS:
        with wave.open(os.path.join(top, "radio_captures", name)) as w:
            rate = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)
        parts.append(np.concatenate([x[:15 * rate], np.zeros(max(0, 15 * rate - len(x)), np.float32)]))
    y = resample_poly(np.concatenate(parts * repeats), 147, 40)      # 12 kHz to 44.1 kHz
    with wave.open(local, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(np.clip(y, -32767, 32767).astype("<i2").tobytes())


def t_ft8_auto_sync_air(o):
    """Receive only: FT8 on 20 m on both, Auto Sync on (put back as found), fed the repository's six recorded 20 m slots
    twice (the remote's rxwav, started on a slot's start; the test calls, PSK Reporter off: nothing reported, nothing
    sent), else an antenna on a radio in place of the cable (the owner's, its own call): within 5 minutes the GUI's
    log says 'ft8: Auto Time Sync: median DT ... of N stations' with N >= 5 (on both when fed), and, NTP keeping the
    clock, 'NTP keeps the clock' (the clock not moved: no 'Auto Sync: clock moved' said)"""
    res = {}
    sn = __import__("orch_cov_w_sentry")
    fed = sn._rxwav_known(o)
    if not fed:
        H.owner_gate("hands", "an antenna on one radio for 20 m FT8, receive only (a GUI without rxwav)")
    try:
        with oa.cfg_kept(o.r[H.A], {"ft8_auto_sync": 1}), oa.cfg_kept(o.r[H.B], {"ft8_auto_sync": 1}):
            if fed:
                H.ft8_both(o, 14074000)
                local = os.path.join(o.st.run_dir, "ft8_slots.wav")
                _ft8_slots_wav(local)
                took = sn._rxwav_both(o, local, (int(time.time() + 40) // 15 + 1) * 15)
                res["fed"] = took
                if not all(took.values()):
                    raise Refused(f"a radio refused the recorded slots (rxwav): {took}")
            else:
                _ft8_open_own(o, 14074000)
            want = 2 if fed else 1
            with o.step(f"5 minutes at most: the GUI's log's Auto Time Sync line with five stations or more "
                        f"({'on both, fed the recorded slots' if fed else 'off the air'})") as s:
                t0 = time.time()
                n0 = {n: len(_log_lines(r, "ft8: Auto Time Sync")) for n, r in _both(o)}
                got = {}
                while time.time() - t0 < 300 and len(got) < want:
                    time.sleep(15)
                    for n, r in _both(o):
                        for ln in _log_lines(r, "ft8: Auto Time Sync")[n0[n]:]:
                            m = re.search(r"of (\d+) stations", ln)
                            if m and int(m.group(1)) >= 5:
                                got[n] = ln.split("ft8: ", 1)[-1][:160]
                moved = {n: [t for t in oa.msgs_since(r, t0) if "clock moved" in t] for n, r in _both(o)}
                res.update(lines=got, moved=moved)
                if len(got) < want:
                    raise Refused(f"no Auto Time Sync line with five stations in 5 minutes on {want - len(got)} of "
                                  f"{want} ({'the fed slots' if fed else 'the band, the antenna?'}): {got}")
                if not all("NTP keeps the clock" in v for v in got.values()):
                    raise Refused(f"the line does not say NTP keeps the clock: {got}")
                if any(moved.values()):
                    raise Refused(f"the clock moved under NTP: {moved}")
                s.confirm(str(got))
        return True, f"Auto Sync measured the stations and left NTP's clock alone: {got}", res
    except Refused as e:
        return False, str(e), res
    finally:
        if fed:
            for r in o.r.values():
                try:
                    r.send("rxwav stop")
                    oa.ssh(r, f"rm -f {sn.RXWAV}")
                except (Refused, OSError, subprocess.SubprocessError):
                    pass
        oa._ft8_close(o)
        oa.home_both(o)


def t_ft8_auto_pota_air(o):
    """The owner's own FT8 over on an antenna (the test sends nothing: the owner calls CQ with Auto at the X6200): in a
    slot with two or more stations calling it, one of them a POTA activator (the row's POTA tag), Auto answers the
    activator first (the next row of its own begins with that call)"""
    H.owner_gate("hands", "the owner's own FT8 CQ with Auto on the X6200 on an antenna, off-air callers")
    n = "x6200"
    r = o.r[n]
    res = {}
    try:
        _ft8_open_own(o, 14074000)
        o.roles = {n: "TX", _other(n): "RX"}        # the owner's over: the guard not to stop it as a stray TX
        with _own(o), o.step("up to 30 minutes: a slot with callers, one of them POTA, and Auto's answer") as s:
            t0 = time.time()
            for x in o.r.values():
                x.send(f"banner OWNER AT {n.upper()}: CQ with Auto on, on an antenna; the test watches only"[:100])
            found = None
            while time.time() - t0 < 1800 and not found:
                time.sleep(5)
                with r.lock:
                    rows = [x for x in r.rows if x.get("at", 0) >= t0]
                calls = [x for x in rows if x.get("me") and x.get("t") != 5]
                for i, c in enumerate(calls):
                    slot = [x for x in calls if abs(x["at"] - c["at"]) < 4]
                    froms = {x.get("c") for x in slot if x.get("c")}
                    pota = [x for x in slot if x.get("p")]
                    if len(froms) >= 2 and pota:
                        mine = [x for x in rows if x.get("t") == 5 and x["at"] > c["at"] + 1]
                        if mine:
                            found = {"callers": sorted(froms), "pota": pota[0].get("c"),
                                     "answer": mine[0].get("x", "")[:40]}
                            break
            _banner_back(o)
            res["found"] = found
            if not found:
                raise Refused("no slot with two callers, one of them POTA, in 30 minutes")
            if not found["answer"].upper().startswith(str(found["pota"]).upper()):
                raise Refused(f"Auto answered {found['answer']!r}, not the POTA activator {found['pota']}")
            s.confirm(str(found))
        return True, f"Auto answered the POTA activator first: {found}", res
    except Refused as e:
        return False, str(e), res
    finally:
        o.roles = {H.A: "RX", H.B: "RX"}
        try:
            r.send("ft8 stop")
        except Exception:  # noqa: BLE001
            pass
        oa._ft8_close(o)
        oa.home_both(o)


# ---- JS8 over the cable: Show and Clear, the APRS grid frame ----

def _js8_over(o, S, cmd, watch, secs=40):
    """S's JS8 sends what cmd starts (js8 hbnow, js8 cq), all its frames: (start, end)"""
    t0 = time.time()
    bench.tx_log({"who": S.name, "f": int(S.state.get("freq", 0)), "w": S.pwr(), "what": f"orch: {cmd}"})
    S.send(cmd)
    S.wait(f"its {cmd} on the air", lambda: S.tx or watch.why, secs)
    end = time.time() + 90
    while time.time() < end and not watch.why:
        S.wait("the frame's end", lambda: not S.tx or watch.why, 20)
        try:
            S.wait("its next frame", lambda: S.tx or watch.why, 17)
        except Refused:
            break
    if watch.why:
        raise Refused(watch.why)
    return t0, time.time()


def _js8_list_text(o, L, label):
    p = oa.shot(o, L, label)
    return (oa.ocr(p, box=oa.WINDOW_BOX, psm=6, stretch=True) + "\n" + oa.ocr(p, psm=11)).upper()


JS8_SUB_BOX = (470, 120, 790, 425)     # a sub-list (APRS >): narrower, at the right


def _js8_bar(o, r, label):
    """The focused row (dark on gold) of the popup on r's screen, read alone (upper case); a sub-list's (APRS's, under
    half of the popups' box: its bar read as no bar there, js8-aprs 2026-12-05) in its own box"""
    p = oa.shot(o, r, label)
    bars = oa._bars(p, oa.POPUP_BOX) or oa._bars(p, JS8_SUB_BOX)
    return " ".join(" ".join(oa.ocr(p, box=b, psm=7, stretch=True, scale=2).split()) for b in bars).upper()


def _js8_settings_key(r):
    return oa._to_label(r, r"^Settings", JS8_NAMES)


def _js8_list_close(r):
    """An open JS8 list closed by a page button (its callback closes an open list and stops there)"""
    oa.press(r, _js8_settings_key(r), JS8_NAMES, rest=0.8)


def _js8_row(o, r, back, want, label):
    """JS8's Settings list opened on r, the knob back from its Close row by back rows, the row there read (its focused
    bar) and pressed only when it reads like want (row 14, Send a heartbeat now, is never reached by a miscount: the
    bar is read first); the focused bar read after the press (a switch's list again on its row)"""
    k = _js8_settings_key(r)
    oa.press(r, k, JS8_NAMES, rest=1.0)
    oa.turn(r, "mfk", -back, JS8_NAMES, rest=0.8)
    bar = _js8_bar(o, r, f"js8 settings {label}")
    if not re.search(want, bar):
        oa.press(r, k, JS8_NAMES, rest=0.8)
        raise Refused(f"{r.name}: JS8 Settings' row {back} back from Close reads {bar[:60]!r}, not {want!r}: "
                      f"not pressed")
    oa.press(r, "MFK", JS8_NAMES, rest=1.2)
    return _js8_bar(o, r, f"js8 settings {label} after")


def _js8_view(r, want):
    """JS8's View (page 2) pressed till it reads 'View: want' (Board, Messages, Stations, in turn)"""
    for _ in range(4):
        k = oa._to_label(r, r"^View", JS8_NAMES)
        if oa.flat(oa.fkeys(r)[0][int(k[1]) - 1]).lower() == f"view: {want.lower()}":
            return k
        oa.press(r, k, JS8_NAMES, rest=1.0)
    raise Refused(f"{r.name}: JS8's View never read 'View: {want}' ({[oa.flat(t) for t in oa.fkeys(r)[0]]})")


def _js8_wait_sent(S, watch, t0, start_s=40):
    """S's JS8 over since t0 (begun within start_s), all its frames: its end"""
    S.wait("its over", lambda: (S.tx_since or 0) >= t0 - 0.5 or S.tx or watch.why, start_s)
    end = time.time() + 120
    while time.time() < end and not watch.why:
        S.wait("the frame's end", lambda: not S.tx or watch.why, 20)
        try:
            S.wait("its next frame", lambda: S.tx or watch.why, 17)
        except Refused:
            break
    if watch.why:
        raise Refused(watch.why)
    return time.time()


def t_js8_show(o, s, l):
    """JS8 on both (test calls, the sender's locator a test one): l's list cleared (its own overs stay listed under
    every filter); s sends a heartbeat, a CQ and 'l SHOWTEST'; l on View: Messages, its Show (Settings list, the row
    read before each press) through its three filters: All lists the heartbeat, the CQ and SHOWTEST; No HB all but the
    heartbeat; Directed only SHOWTEST; View: Stations lists s's call; Clear empties the list"""
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oa.cfg_kept(S, {"qth": "AA00aa"}), oc.js8_pair(o, f"js8-show {s}>{l}") as watch:
            with o.step(f"{l}: View: Messages, the list cleared first") as st:
                # its own overs of the run before stay listed under every filter (a station's own texts are always
                # shown): its @HB and CQ read as s's under Directed and No HB (js8-show x6200>x6100 2026-12-05)
                _js8_view(L, "Messages")
                _js8_row(o, L, 1, r"CLEAR", "clear first")
                _js8_list_close(L)
                st.confirm("cleared")
            with o.step(f"{s}: a heartbeat, a CQ and '{H.TEST_CALLS[l]} SHOWTEST'") as st:
                oc.role(o, s)
                _js8_over(o, S, "js8 hbnow", watch)
                _js8_over(o, S, "js8 cq", watch)
                t0 = time.time()
                oc.js8_send(o, S, f"{H.TEST_CALLS[l]} SHOWTEST", watch)
                if not oc._js8_heard(L, t0, "SHOWTEST", 20):
                    raise Refused(f"{l} decoded no SHOWTEST from {s}")
                o.roles = {H.A: "RX", H.B: "RX"}
                st.confirm("three sent, SHOWTEST decoded")
            seen = {}
            with o.step(f"{l}: View: Messages; Show through All, No HB, Directed: what each lists") as st:
                _js8_view(L, "Messages")
                for _ in range(3):
                    after = _js8_row(o, L, 14, r"SHOW", "show")
                    m = re.search(r"SHOW\s*:?\s*(NO\s*HB|DIRECTED|ALL)", after)
                    _js8_list_close(L)
                    txt = _js8_list_text(o, L, f"js8 show {m.group(1) if m else '?'}")
                    seen[re.sub(r"\s+", " ", m.group(1)) if m else f"? {after[:20]}"] = {
                        "hb": bool(re.search(r"HEARTBEAT|@HB\b", txt)), "cq": bool(re.search(r"\bCQ\b", txt)),
                        "showtest": oa.ocr_has(txt, "SHOWTEST")}
                res["show"] = seen
                want = {"ALL": (True, True, True), "NO HB": (False, True, True), "DIRECTED": (False, False, True)}
                bad = {k: v for k, v in seen.items() if k in want and (v["hb"], v["cq"], v["showtest"]) != want[k]}
                if set(seen) != set(want) or bad:
                    raise Refused(f"{l}: the filters read {seen} (wanted {want})")
                st.confirm(str(seen))
            with o.step(f"{l}: View: Stations lists {H.TEST_CALLS[s]}; Messages again; Clear empties the list") as st:
                _js8_view(L, "Stations")
                stations = _js8_list_text(o, L, "js8 stations")
                _js8_view(L, "Messages")
                _js8_row(o, L, 1, r"CLEAR", "clear")
                _js8_list_close(L)
                cleared = _js8_list_text(o, L, "js8 cleared")
                res["stations"] = oa._call_read(stations, H.TEST_CALLS[s])
                res["cleared"] = not oa.ocr_has(cleared, "SHOWTEST")
                if not res["stations"] or not res["cleared"]:
                    raise Refused(f"{l}: View: Stations names {s} {res['stations']}; after Clear SHOWTEST gone "
                                  f"{res['cleared']}")
                st.confirm("the station listed, the list cleared")
        return True, f"{l}'s Show: {seen}; Stations, Clear", res
    except Refused as e:
        return False, str(e), res


def t_js8_aprs(o, s, l):
    """JS8 on both, the sender's locator a test one (AA00aa, put back): s's Settings > APRS > (its row read first) >
    Spot my grid (read first), a short message typed (BENCH): with a message the spot is a position report through
    CMD ('@APRSIS CMD =<lat> N/<lon> WG BENCH', a space for the last digit: APRS's position ambiguity; GRID has no
    room for a message: js8_window.c beacon_text, the manual's 'with a message'), sent at 0.1 W over the cable, and l
    decodes it whole from s"""
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oa.cfg_kept(S, {"qth": "AA00aa"}), oc.js8_pair(o, f"js8-aprs {s}>{l}") as watch:
            with o.step(f"{s}: APRS > Spot my grid, 'BENCH' typed: the frame on the air, {l} decodes it") as st:
                oc.role(o, s)
                first = _js8_row(o, S, 3, r"APRS", "aprs")
                if "GRID" not in first:
                    _js8_list_close(S)
                    raise Refused(f"{s}: APRS's list has its focus on {first[:40]!r}, not Spot my grid: not pressed")
                t0 = time.time()
                oa.press(S, "MFK", JS8_NAMES, rest=1.0)
                S.send("type BENCH")
                _js8_wait_sent(S, watch, t0)
                o.roles = {H.A: "RX", H.B: "RX"}
                # the report is several frames: the list's line grows frame by frame ('@APRSIS CMD' first, 12-05),
                # so the whole of it is waited for by its message
                m = oc._js8_heard(L, t0, "BENCH", 45, fr=H.TEST_CALLS[s]) or \
                    oc._js8_heard(L, t0, "APRSIS", 1, fr=H.TEST_CALLS[s])
                res["heard"] = (m or {}).get("x", "")[:80]
                x = (m or {}).get("x", "").upper()
                if not m or not re.search(r"@APRSIS CMD\s*=\d{4}\.\d[\d ]?[NS]/\d{5}\.\d[\d ]?[EW]G\s*BENCH", x):
                    raise Refused(f"{l} decoded no '@APRSIS CMD =<position>G BENCH' from {s} ({res['heard']!r})")
                st.confirm(res["heard"])
        return True, f"{l} decoded {s}'s APRS position report with its message: {res['heard']!r}", res
    except Refused as e:
        return False, str(e), res


def t_js8_relay_air(o, s, l):
    """A relay through a third JS8 station of the owner's (its call in ~/.config/x6x00-bench/owner_js8_relay, the
    station placed so it hears s and l hears it): s sends 'RELAY>l RELAYTEST' at 0.1 W; l shows RELAYTEST from the
    relay (its row's sender the relay's call)"""
    H.owner_gate("hands", "a third JS8 station of the owner's that hears one radio and is heard by the other")
    import orch_cable as oc
    f = os.path.join(bench.STATE, "owner_js8_relay")
    relay = open(f).read().strip().upper() if os.path.exists(f) else ""
    if not re.fullmatch(r"[A-Z0-9/]{3,12}", relay):
        raise Refused(f"needs the owner's word: the relay station's call in {f}")
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oc.js8_pair(o, f"js8-relay {s}>{l}") as watch:
            with o.step(f"{s}: '{relay}>{H.TEST_CALLS[l]} RELAYTEST'; {l} gets it from {relay}") as st:
                oc.role(o, s)
                t0 = time.time()
                oc.js8_send(o, S, f"{relay}>{H.TEST_CALLS[l]} RELAYTEST", watch)
                o.roles = {H.A: "RX", H.B: "RX"}
                m = oc._js8_heard(L, t0, "RELAYTEST", 240, fr=relay)
                res["relayed"] = (m or {}).get("x", "")[:60]
                if not m:
                    raise Refused(f"{l} got no RELAYTEST from {relay} in 4 minutes")
                st.confirm(res["relayed"])
        return True, f"{l} got {s}'s message relayed by {relay}: {res['relayed']!r}", res
    except Refused as e:
        return False, str(e), res


# ---- JS8's translations (MyMemory: the owner's internet word). The radio in another language says its messages in
#      it: the tests read x6100-translate's cache (what the GUI asked) and the screen, not the message box ----

GN_CONF = "/mnt/ghostnet.conf"
TR_CACHE = "/tmp/x6100-translate.json"


def _gn_set(r, **kv):
    """ghostnet.conf with the given keys (translate_rx, translate_tx) replaced, a new file put in place (the GUI reads
    it again by its inode)"""
    lines = [ln for ln in oa.ssh(r, f"cat {GN_CONF} 2>/dev/null; true").splitlines()
             if ln.split("=", 1)[0] not in kv]
    body = "\n".join(lines + [f"{k}={v}" for k, v in kv.items()]) + "\n"
    oa.ssh(r, f"cat > {GN_CONF}.bench <<'EOF'\n{body}EOF\nmv {GN_CONF}.bench {GN_CONF}")


def _tr_asked(r, pair, word):
    """x6100-translate's cache on r has a text of the pair ('en|nl') holding word: the GUI asked for it"""
    try:
        done = json.loads(oa.ssh(r, f"cat {TR_CACHE} 2>/dev/null || echo '{{}}'")).get("done") or {}
    except ValueError:
        return False
    return any(k.startswith(pair + "|") and word.upper() in k.upper() for k in done)


def _nl_line(o, L, label):
    return bool(re.search(r"\bNL\s*[:;]", _js8_list_text(o, L, label)))


def t_js8_translate(o, s, l):
    """l's GUI in Dutch (its language set, its GUI restarted, planned; put back the same way): with GhostNet's
    Translate arriving messages on (ghostnet.conf, kept aside), s's English text is translated by itself (the helper's
    cache has it, en|nl) and its 'NL: ...' line shows under it; off, a second English text is translated only once
    Translate (page 4) is pressed on its row (the MFK onto it)"""
    H.owner_gate("internet", "JS8's translations through MyMemory (the message text only)")
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res = {}
    lang0 = _lang(L)
    u1, u2 = str(int(time.time()) % 9000 + 1000), str(int(time.time() + 1) % 9000 + 1000)
    try:
        with _kept(L, GN_CONF):
            _restart_with(o, l, "its GUI in Dutch for the translations", _lang_sh("nl"))
            _gn_set(L, translate_rx=1)
            with oc.js8_pair(o, f"js8-translate {s}>{l}") as watch:
                _js8_view(L, "Messages")
                with o.step(f"{s}: an English text; {l} translates it by itself ('NL:' under it)") as st:
                    oc.role(o, s)
                    t0 = time.time()
                    oc.js8_send(o, S, f"{H.TEST_CALLS[l]} GOOD MORNING ALL STATIONS THE WEATHER IS SUNNY {u1}", watch)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    oc._js8_heard(L, t0, "WEATHER", 20)
                    asked = _until(lambda: _tr_asked(L, "en|nl", u1), 40, 4.0)
                    shown = asked and _until(lambda: _nl_line(o, L, "js8 auto translated"), 20, 5.0)
                    res["auto"] = {"asked": asked, "nl_line": shown}
                    if not asked or not shown:
                        raise Refused(f"{l}: the English text by itself: asked {asked}, 'NL:' shown {shown}")
                    st.confirm(str(res["auto"]))
                _gn_set(L, translate_rx=0)
                with o.step(f"{s}: another English text; {l}: not by itself, then Translate on its row") as st:
                    oc.role(o, s)
                    t1 = time.time()
                    oc.js8_send(o, S, f"{H.TEST_CALLS[l]} PLEASE CHECK IN ON THE NET TONIGHT {u2}", watch)
                    o.roles = {H.A: "RX", H.B: "RX"}
                    oc._js8_heard(L, t1, "TONIGHT", 20)
                    time.sleep(10)
                    if _tr_asked(L, "en|nl", u2):
                        raise Refused(f"{l}: the second text translated with Translate arriving messages off")
                    got, tries = False, []
                    for i in range(10):
                        oa.press_label(L, r"^Trans", JS8_NAMES, rest=1.0)
                        got = _until(lambda: _tr_asked(L, "en|nl", u2), 8, 2.0)
                        tries.append(i)
                        if got:
                            break
                        oa.turn(L, "mfk", 1 if i < 5 else -1, JS8_NAMES, rest=0.6)
                    res["asked"] = {"translated": got, "presses": len(tries)}
                    if not got:
                        raise Refused(f"{l}: Translate on the rows never asked for the second text "
                                      f"({len(tries)} tries)")
                    st.confirm(str(res["asked"]))
        return True, f"{l} in Dutch: English texts translated by itself (GhostNet) and on Translate: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            if _lang(L) != lang0:
                _restart_with(o, l, "its GUI's language as found", _lang_sh(lang0))
        except (Refused, OSError, subprocess.SubprocessError) as e:
            o.st.ev(f"{l}: its language not put back: {e}", "bad")
        oa.home_both(o)


def t_ghostnet_mine_english(o, s, l):
    """s's GUI in Spanish (planned restarts, put back), GhostNet's Mine into English first on (ghostnet.conf kept
    aside): s's Send... with a Spanish text after l's call: its first OK sends nothing and asks for the English (the
    helper's cache, es|en); the English (x6100-translate's own answer from that cache: what the box got) sent by the
    second OK, l decodes it, l's call at its front; an English text: the first OK sends nothing either, the second
    sends it"""
    H.owner_gate("internet", "JS8's translations through MyMemory (the message text only)")
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res = {}
    lang0 = _lang(S)
    u = str(int(time.time()) % 9000 + 1000)
    es = f"{H.TEST_CALLS[l]} BUENAS NOCHES A TODAS LAS ESTACIONES {u}"
    try:
        with _kept(S, GN_CONF):
            _restart_with(o, s, "its GUI in Spanish for Mine into English first", _lang_sh("es"))
            _gn_set(S, translate_tx=1)
            with oc.js8_pair(o, f"ghostnet-mine-english {s}>{l}") as watch:
                with o.step(f"{s}: Send..., the Spanish text, OK: nothing sent, the English asked for") as st:
                    oc.role(o, s)
                    oa.press_label(S, r"^Send", JS8_NAMES, rest=1.0)
                    t0 = time.time()
                    S.send(f"type {es}")
                    asked = _until(lambda: _tr_asked(S, "es|en", u), 30, 3.0)
                    keyed = bool(oc.tx_spans(S, t0))
                    out = oa.ssh(S, f"/usr/sbin/x6100-translate tx es '{es}' 2>/dev/null; true").strip()
                    en = out[3:].strip() if out.startswith("ok ") else ""
                    box = oa.ocr(oa.shot(o, S, "mine english box"), box=TEXT_BOX, psm=7, scale=2).upper()
                    res["first"] = {"asked": asked, "keyed": keyed, "english": en,
                                    "box_english": bool(re.search(r"GOOD|EVENING|NIGHT|STATIONS", box))}
                    if not asked or keyed:
                        raise Refused(f"{s}: the first OK: asked {asked}, keyed {keyed}")
                    if not en or "BUENAS" in en.upper() or not en.upper().startswith(H.TEST_CALLS[l]):
                        raise Refused(f"{s}: the English for the box {en!r} (l's call at its front, no Spanish wanted)")
                    st.confirm(str(res["first"]))
                with o.step(f"{s}: the second OK sends the English; {l} decodes it") as st:
                    t1 = time.time()
                    S.send(f"type {en}")
                    _js8_wait_sent(S, watch, t1)
                    word = next((w for w in en.upper().split()[1:] if len(w) >= 4 and w.isalpha()), "")
                    m = oc._js8_heard(L, t1, word, 20, fr=H.TEST_CALLS[s])
                    res["decoded"] = (m or {}).get("x", "")[:60]
                    if not m or "BUENAS" in (m.get("x") or "").upper():
                        raise Refused(f"{l} decoded {res['decoded']!r} ({word!r} of the English wanted)")
                    st.confirm(res["decoded"])
                with o.step(f"{s}: an English text: the first OK sends nothing, the second sends it") as st:
                    oa.press_label(S, r"^Send", JS8_NAMES, rest=1.0)
                    text = f"{H.TEST_CALLS[l]} GOOD MORNING {u}"
                    t2 = time.time()
                    S.send(f"type {text}")
                    time.sleep(10)
                    first = bool(oc.tx_spans(S, t2))
                    t3 = time.time()
                    S.send(f"type {text}")
                    _js8_wait_sent(S, watch, t3)
                    res["english"] = {"first_keyed": first, "second_heard": bool(oc._js8_heard(L, t3, "MORNING", 20))}
                    o.roles = {H.A: "RX", H.B: "RX"}
                    if first or not res["english"]["second_heard"]:
                        raise Refused(f"{s}: an English text: {res['english']}")
                    st.confirm(str(res["english"]))
        return True, f"{s}'s Spanish went out in English ({res['decoded']!r}) at the second OK; English as it is", res
    except Refused as e:
        return False, str(e), res
    finally:
        try:
            if _lang(S) != lang0:
                _restart_with(o, s, "its GUI's language as found", _lang_sh(lang0))
        except (Refused, OSError, subprocess.SubprocessError) as e:
            o.st.ev(f"{s}: its language not put back: {e}", "bad")
        oa.home_both(o)


# ---- the Bluetooth keyboard and touchpad (the Rii X1: written into its own nodes on the radio) ----

def _kbd_shortcuts_one(o, n, r, dev, out):
    import orch_cable as oc
    oc.classic(r)
    bench.ensure(r, {"freq": 14200000, "mode": 2})
    png0 = _pngs(r)
    try:
        with oa.cfg_kept(r, {"kbd_layout": 0, "kbd_shortcuts": 0, "knob_info": 0}):
            time.sleep(1.0)
            with o.step(f"{n}: Shortcuts off: ']' on the main screen changes nothing") as s:
                a = _snap(r)
                t0 = time.time()
                _type(r, dev, ["]"])
                time.sleep(1.5)
                d = _diff(a, _snap(r))
                said = _knob_said(r, t0, 0.2)
                out["off"] = {"diff": d, "said": said}
                if d or said:
                    raise Refused(f"{n}: with Shortcuts off ']' changed {d}, said {said}")
                s.confirm("nothing changed")
            bench.cfg_set(r, "kbd_shortcuts", 1)
            oa.wait_cfg(r, "Shortcuts on", lambda v: str(v) == "1", "kbd_shortcuts", 4)
            with o.step(f"{n}: Shortcuts on: ']' turns VOL's control, '[' back; '}}' another control, '{{' back; the "
                        f"arrows turn the MFK's") as s:
                a = _snap(r)
                t0 = time.time()
                _type(r, dev, ["]"])
                up = _knob_said(r, t0)
                t1 = time.time()
                _type(r, dev, ["["])
                down = _knob_said(r, t1)
                time.sleep(0.5)
                if not up or not down or up[0] != down[0] or up[1] == down[1] or _diff(a, _snap(r)):
                    raise Refused(f"{n}: ']' said {up}, '[' said {down}, the state after {_diff(a, _snap(r))}")
                t2 = time.time()
                _type(r, dev, [("lshift", "]")])
                other = _knob_said(r, t2)
                t3 = time.time()
                _type(r, dev, [("lshift", "[")])
                back = _knob_said(r, t3)
                if not other or not back or other[0] == up[0] or back[0] != up[0]:
                    raise Refused(f"{n}: '}}' said {other}, '{{' said {back} (VOL's control {up[0]})")
                t4 = time.time()
                _type(r, dev, ["right"])
                m1 = _knob_said(r, t4)
                t5 = time.time()
                _type(r, dev, ["left"])
                m2 = _knob_said(r, t5)
                if not m1 or not m2 or m1[0] != m2[0] or m1[1] == m2[1]:
                    raise Refused(f"{n}: the arrows said {m1}, {m2} (the MFK's control turned and back)")
                out["on"] = {"vol": (up, down), "vol_ctrl": (other, back), "mfk": (m1, m2)}
                s.confirm(str(out["on"]))
            with o.step(f"{n}: Scroll Lock the lock, Print Screen a picture") as s:
                u0 = bool(r.state.get("ulock"))
                _type(r, dev, ["scrolllock"])
                on = _until(lambda: bool(r.state.get("ulock")) != u0, 3)
                _type(r, dev, ["scrolllock"])
                off = _until(lambda: bool(r.state.get("ulock")) == u0, 3)
                p0 = _pngs(r)
                _type(r, dev, ["sysrq"])
                shot = _until(lambda: bool(_pngs(r) - p0), 6, 0.5)
                out["lock_shot"] = {"lock": (on, off), "picture": shot}
                if not (on and off and shot):
                    raise Refused(f"{n}: Scroll Lock {on}/{off}, Print Screen's picture {shot}")
                s.confirm(str(out["lock_shot"]))
            with bench.apart({"freq": bench.STEPPED, "mode": bench.STEPPED},
                             f"kbd-shortcuts {n}: its keys tune {n} alone, {_other(n)} waits"):
                with o.step(f"{n}: '=' and '-' tune a step and back; f 14.074 Enter tunes 14.074") as s:
                    f0 = oa._st(r, "freq")
                    _type(r, dev, ["="])
                    moved = _until(lambda: oa._st(r, "freq") != f0, 3)
                    f1 = oa._st(r, "freq")
                    _type(r, dev, ["-"])
                    back = _until(lambda: oa._st(r, "freq") == f0, 3)
                    _type(r, dev, ["f"])
                    time.sleep(0.8)
                    _type(r, dev, ["1", "4", ".", "0", "7", "4", "enter"])
                    typed = _until(lambda: oa._st(r, "freq") == 14074000, 4)
                    out["tune"] = {"step": (f0, f1), "back": back, "typed": typed}
                    bench.ensure(r, {"freq": 14200000, "mode": 2})
                    if not (moved and back and typed):
                        raise Refused(f"{n}: '=' {f0}->{f1} ({moved}), '-' back {back}, f 14.074 {typed}")
                    s.confirm(str(out["tune"]))
                with o.step(f"{n}: CapsLock+K the lock, CapsLock+Up/Down the band, CapsLock+S Settings, CapsLock+P a "
                            f"picture") as s:
                    u0 = bool(r.state.get("ulock"))
                    _type(r, dev, [("capslock", "k")])
                    k1 = _until(lambda: bool(r.state.get("ulock")) != u0, 3)
                    _type(r, dev, [("capslock", "k")])
                    k2 = _until(lambda: bool(r.state.get("ulock")) == u0, 3)
                    _type(r, dev, [("capslock", "up")])
                    b1 = _until(lambda: not _in_band(r.state.get("freq"), *B20), 4)
                    _type(r, dev, [("capslock", "down")])
                    b2 = _until(lambda: _in_band(r.state.get("freq"), *B20), 4)
                    bench.ensure(r, {"freq": 14200000, "mode": 2})
                    _type(r, dev, [("capslock", "s")])
                    st_open = _until(lambda: oa.win(r).lower().startswith("settings"), 4)
                    _settings_close(r)
                    p0 = _pngs(r)
                    _type(r, dev, [("capslock", "p")])
                    pic = _until(lambda: bool(_pngs(r) - p0), 6, 0.5)
                    out["chords"] = {"lock": (k1, k2), "band": (b1, b2), "settings": st_open, "picture": pic}
                    if not (k1 and k2 and b1 and b2 and st_open and pic):
                        raise Refused(f"{n}: the chords: {out['chords']}")
                    s.confirm(str(out["chords"]))
    finally:
        new = _pngs(r) - png0
        for p in new:
            oa.ssh(r, f"rm -f '{p}'")
        out["pictures_removed"] = len(new)


def t_kbd_shortcuts(o):
    """On each radio with the Bluetooth keyboard connected (its keys written into its own node, as it reports them),
    the classic screen in USB, layout US: Shortcuts off, ']' changes nothing; on, ']' and '[' turn VOL's control and
    back, '}' and '{' choose another and back, the arrows turn the MFK's (the knob lines off: each knob's word in the
    message box), Scroll Lock the lock, Print Screen a picture (removed after), '=' and '-' a step and back, f 14.074
    Enter tunes 14.074, CapsLock+K the lock, CapsLock+Up/Down the band, CapsLock+S Settings, CapsLock+P a picture.
    The settings as found after"""
    H.owner_gate("bt", "the Rii X1 keyboard on and connected to a radio")
    res = {}
    try:
        kb = _kbds(o)
        with _own(o):
            for n, k in kb.items():
                res[n] = {"keyboard": k["name"]}
                _kbd_shortcuts_one(o, n, o.r[n], k["dev"], res[n])
        return True, f"the keyboard's shortcuts on {list(kb)}: off it does nothing, on its keys and chords work" + \
            ("" if len(kb) == 2 else f" (no keyboard on {_other(list(kb)[0])})"), res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _ref_window(o, r):
    """Field Ops' Ref... text window open on r (the SOTA tile's reference page)"""
    k = oa._to_label(r, r"^Ref", FIELD_NAMES)
    oa.press_if(r, k, r"^Ref", FIELD_NAMES, rest=1.0)


def t_kbd_layout(o):
    """On each radio with the Bluetooth keyboard connected, Field Ops' Ref... text window (cancelled each time by the
    keyboard's Esc: the reference kept): German, the keys Y, Z and AltGr+Q type 'zy@'; US, Y and Z 'yz'; French
    (AZERTY), 1 types '&' and with Caps Lock on 1 and 2 type '12'. Each read on the window's picture; the layout as
    found after"""
    H.owner_gate("bt", "the Rii X1 keyboard on and connected to a radio")
    res = {}
    try:
        kb = _kbds(o)
        with oa.field_kept(o), _own(o):
            _field_home_both(o)
            for n, k in kb.items():
                r, dev, out = o.r[n], k["dev"], res.setdefault(n, {})
                oa._field_tile(o, r, "SOTA")
                ref0 = oa._fstate(r).get("ref")
                with oa.cfg_kept(r, {"kbd_layout": 0, "kbd_shortcuts": 0}):
                    for name, idx, seq, want in (
                            ("German", 2, ["y", "z", ("ralt", "q")], r"Z\s*Y\s*@"),
                            ("US", 0, ["y", "z"], r"Y\s*Z"),
                            ("French", 4, ["1", "capslock", "1", "2", "capslock"], r"1\s*2")):
                        with o.step(f"{n}: {name} layout, Ref... typed {seq}") as s:
                            bench.cfg_set(r, "kbd_layout", idx)
                            oa.wait_cfg(r, f"layout {name}", lambda v, i=idx: str(v) == str(i), "kbd_layout", 4)
                            _ref_window(o, r)
                            _type(r, dev, seq)
                            time.sleep(0.8)
                            txt = oa.ocr(oa.shot(o, r, f"kbd layout {name}"), box=TEXT_BOX, psm=7, scale=3).upper()
                            _type(r, dev, ["esc"])
                            time.sleep(0.8)
                            got = re.sub(r"REFERENCE\s*:?", "", " ".join(txt.split()))
                            out[name] = got[:40]
                            if not re.search(want, got):
                                raise Refused(f"{n}: {name}: the text window reads {got[:60]!r} ({want} wanted)")
                            s.confirm(got[:40])
                if oa._fstate(r).get("ref") != ref0:
                    raise Refused(f"{n}: the reference changed under the cancelled windows")
                oa._field_back(o, r)
        return True, f"the keyboard's layouts type what they print on {list(kb)}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _mouse_sh(dev, groups):
    return _inject_sh(dev, groups, gap_us=20000)


def t_kbd_mouse(o):
    """On each radio with the Rii's touchpad connected (its node written to, as it reports), Mouse on (put back): the
    GUI opens it ('Mouse N on ...'); on the classic screen, the knob lines off, the wheel a notch turns the MFK's
    control a step and back; the right button closes an app (ESC); the arrow moved to F4 and the left button pressed
    on Settings' F4 opens its Audio tab"""
    H.owner_gate("bt", "the Rii X1 keyboard (its touchpad) on and connected to a radio")
    import orch_cable as oc
    res = {}
    try:
        mice = {n: m for n, r in _both(o) for m in [_bt_mouse(r)] if m}
        if not mice:
            raise Refused("no Bluetooth touchpad or mouse connected to either radio")
        with _own(o):
            for n, m in mice.items():
                r, dev, out = o.r[n], m["dev"], res.setdefault(n, {})
                k0 = len(_log_lines(r, "Mouse [0-9] on "))
                with oa.cfg_kept(r, {"mouse": 1, "knob_info": 0}) as was:
                    with o.step(f"{n}: Mouse on: opened") as s:
                        if str(was.get("mouse")) == "1" and k0:
                            pass                                    # on as found: opened already
                        elif not _until(lambda: len(_log_lines(r, "Mouse [0-9] on ")) > k0, 6, 1.0):
                            raise Refused(f"{n}: no 'Mouse N on ...' in the GUI's log after Mouse on")
                        s.confirm("opened")
                    with o.step(f"{n}: the wheel a notch and back: the MFK's control a step and back") as s:
                        oc.classic(r)
                        t0 = time.time()
                        oa.ssh(r, _mouse_sh(dev, [[(EV_REL, REL_WHEEL, -1)]]))
                        a = _knob_said(r, t0)
                        t1 = time.time()
                        oa.ssh(r, _mouse_sh(dev, [[(EV_REL, REL_WHEEL, 1)]]))
                        b = _knob_said(r, t1)
                        out["wheel"] = (a, b)
                        if not a or not b or a[0] != b[0] or a[1] == b[1]:
                            raise Refused(f"{n}: the wheel said {a}, {b}")
                        s.confirm(str(out["wheel"]))
                    with o.step(f"{n}: the right button closes the Bands app") as s:
                        r.take_control()
                        r.send("open 119")
                        r.wait("Bands", lambda: oa.win(r).lower().startswith("bands"), 8)
                        oa.ssh(r, _mouse_sh(dev, [[(EV_KEY, BTN_RIGHT, 1)], [(EV_KEY, BTN_RIGHT, 0)]]))
                        closed = _until(lambda: not oa.win(r).lower().startswith("bands"), 4)
                        out["right"] = closed
                        if not closed:
                            r.send("close")
                            raise Refused(f"{n}: the right button left the Bands app open")
                        s.confirm("closed")
                    with o.step(f"{n}: the arrow to F4, the left button: Settings' Audio tab") as s:
                        _settings(r, "General")
                        before = oa.ocr(oa.shot(o, r, "mouse settings general"), box=CONTENT_BOX, psm=6).upper()
                        g = [[(EV_REL, REL_X, -300), (EV_REL, REL_Y, -300)]]
                        g += [[(EV_REL, REL_X, 11)] + ([(EV_REL, REL_Y, 11)] if i < 20 else []) for i in range(25)]
                        g += [[(EV_REL, REL_Y, 3)] for _ in range(5)]
                        oa.ssh(r, _mouse_sh(dev, g), 30)
                        time.sleep(0.3)
                        oa.shot(o, r, "mouse arrow on F4")
                        oa.ssh(r, _mouse_sh(dev, [[(EV_KEY, BTN_LEFT, 1)], [(EV_KEY, BTN_LEFT, 0)]]))
                        time.sleep(1.5)
                        after = oa.ocr(oa.shot(o, r, "mouse settings audio"), box=CONTENT_BOX, psm=6).upper()
                        aud = r"RX\s*AUDIO|TX\s*AUDIO|MICROPHONE"
                        out["left"] = bool(re.search(aud, after)) and not re.search(aud, before)
                        _settings_close(r)
                        if not out["left"]:
                            raise Refused(f"{n}: the click on F4 did not bring Settings' Audio tab "
                                          f"({' '.join(after.split())[:100]!r})")
                        s.confirm("Audio's cards")
        return True, f"the touchpad as a mouse on {list(mice)}: the wheel the MFK, right ESC, left a tap: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# ---- Bluetooth devices paired by Settings > Bluetooth (the focus hook and the owner's hands) ----

def _row_menu(r, row_pattern, item_pattern):
    """A device's row in Settings > Bluetooth pressed (its menu), then the menu's item like item_pattern pressed"""
    _press_on(r, row_pattern, SET_NAMES, rest=1.0)
    _press_on(r, item_pattern, SET_NAMES, rest=1.5)


def t_bt_keyboard_repair(o):
    """The Rii X1 on the radio it is paired with, through Settings > Bluetooth by the MFK (the focus hook) and the
    owner's hands: its menu's Disconnect (BlueZ Connected no) and Connect (yes); Forget, asked again (BlueZ: not
    paired); the owner puts it in pairing mode (Fn+Tab), Scan lists it tagged keyboard and new, the MFK on it pairs:
    the code to type on the Activity row (the owner types it and Enter), BlueZ Paired, Trusted and Connected yes; a key
    typed reaches the GUI (Shortcuts on, f 14.074 Enter tunes 14.074). Left paired as found"""
    H.owner_gate("bt", "the Rii X1 keyboard on and connected to a radio")
    H.owner_gate("hands", "someone with the Rii X1 to put it in pairing mode and type the code shown")
    res = {}
    n = mac = name = None
    try:
        for x, r in _both(o):
            k = next((d for d in _bt_devs(r) if d["paired"] and d["connected"] and _is_kbd(d)), None)
            if k:
                n, mac, name = x, k["mac"], k["name"] or "Keyboard"
                break
        if not n:
            raise Refused("the keyboard is connected to neither radio (BlueZ: no paired, connected keyboard)")
        r = o.r[n]
        rx_name = re.escape(name[:20])
        with _own(o):
            _settings(r, "Bluetooth")
            _focus(r)
            with o.step(f"{n}: its row's menu: Disconnect, then Connect") as s:
                _row_menu(r, rx_name, r"^Disconnect")
                if not _until(lambda: not (_bt_dev(r, mac) or {}).get("connected"), 15, 1.0):
                    raise Refused(f"{n}: Disconnect: BlueZ still connected")
                _row_menu(r, rx_name, r"^Connect$")
                if not _until(lambda: (_bt_dev(r, mac) or {}).get("connected"), 30, 1.0):
                    raise Refused(f"{n}: Connect: BlueZ not connected in 30 s")
                s.confirm("disconnected, connected")
            with o.step(f"{n}: Forget, asked again (Cancel first): BlueZ forgets it") as s:
                _press_on(r, rx_name, SET_NAMES, rest=1.0)
                _press_on(r, r"^Forget", SET_NAMES, rest=1.0)
                first = _focus(r)
                res["forget_first"] = _ftext(first)
                if not re.search(r"Cancel", _ftext(first), re.I):
                    raise Refused(f"{n}: Forget's question has its focus on {_ftext(first)!r} (Cancel first wanted)")
                _press_on(r, r"^Forget", SET_NAMES, rest=1.5)
                if not _until(lambda: not (_bt_dev(r, mac) or {}).get("paired"), 15, 1.0):
                    raise Refused(f"{n}: Forget: BlueZ still has it paired")
                s.confirm("forgotten")
            with o.step(f"{n}: the owner's pairing mode, Scan: tagged keyboard and new; the MFK on it pairs") as s:
                _ask(o, n, "put the Rii X1 in pairing mode now (Fn+Tab)", _after(20), 30)
                _press_on(r, r"Scan", SET_NAMES, rest=18.0)
                f = _walk(r, rx_name + r"|Keyboard", SET_NAMES)
                res["row"] = _ftext(f)
                if not re.search(r"keyboard", _ftext(f), re.I) or not re.search(r"new", _ftext(f), re.I):
                    raise Refused(f"{n}: the found row reads {_ftext(f)!r} (tagged keyboard and new wanted)")
                t0 = time.time()
                oa.press(r, "MFK", SET_NAMES, rest=2.0)
                _ask(o, n, "type the code shown on Activity on the Rii, then Enter",
                     lambda: (_bt_dev(r, mac) or {}).get("paired") and (_bt_dev(r, mac) or {}).get("connected"), 120,
                     every=2.0)
                d = _bt_dev(r, mac) or {}
                res["paired"] = {k: d.get(k) for k in ("paired", "trusted", "connected")}
                res["activity"] = [t for t in oa.msgs_since(r, t0)][-3:]
                if not d.get("trusted"):
                    raise Refused(f"{n}: paired again but not trusted ({res['paired']})")
                s.confirm(str(res["paired"]))
            _settings_close(r)
            with o.step(f"{n}: a key typed reaches the GUI: Shortcuts on, f 14.074 Enter") as s:
                k = None
                _until(lambda: _bt_kbd(r) is not None, 15, 1.0)
                k = _bt_kbd(r)
                if not k:
                    raise Refused(f"{n}: no keyboard node after the pairing")
                import orch_cable as oc
                oc.classic(r)
                with oa.cfg_kept(r, {"kbd_shortcuts": 1, "kbd_layout": 0}), \
                        bench.apart({"freq": bench.STEPPED}, f"bt-keyboard-repair {n}: the typed frequency"):
                    _type(r, k["dev"], ["f"])
                    time.sleep(0.8)
                    _type(r, k["dev"], ["1", "4", ".", "0", "7", "4", "enter"])
                    typed = _until(lambda: oa._st(r, "freq") == 14074000, 4)
                    bench.ensure(r, {"freq": 14200000, "mode": 2})
                if not typed:
                    raise Refused(f"{n}: the keys typed after the pairing did not tune 14.074")
                s.confirm("14.074 typed")
        return True, f"the keyboard on {n}: disconnected, connected, forgotten, found tagged keyboard, paired again " \
                     f"with its code, typing", res
    except Refused as e:
        if n and mac and not (_bt_dev(o.r[n], mac) or {}).get("paired"):
            e = Refused(f"{e} (THE KEYBOARD IS LEFT UNPAIRED on {n}: pair it again in Settings > Bluetooth)")
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


def _hp_sink(r):
    return next((ln.split()[1] for ln in _pa(r, "sinks").splitlines()
                 if len(ln.split()) > 1 and ln.split()[1].startswith("bluez_sink.")), "")


def _sink_vol(r, sink):
    out = oa.ssh(r, PA + f"pactl get-sink-volume '{sink}' 2>/dev/null; true")
    m = re.search(r"(\d+)%", out)
    return int(m.group(1)) if m else None


def _loopback(r, sink):
    return any("module-loopback" in ln and f"sink={sink}" in ln for ln in _pa(r, "modules").splitlines())


def t_bt_headphones(o):
    """Bluetooth headphones the owner puts in pairing mode, on each radio in turn, through Settings > Bluetooth by the
    MFK (the focus hook): Scan lists them tagged headphones and new, the MFK pairs, trusts and connects (BlueZ, the
    Activity row); the RX loopback to their sink (alsa_input...stereo-fallback, pactl), A2DP only (the card's profile
    a2dp_sink, no headset source); Mute speaker: the remote's state vol and moni 0 while connected; the headphones'
    Volume (btaudio-ctl's, the slider's) in pactl, the AF volume not changing it; RX to headphones off: no loopback,
    on: again; Connect at startup in btaudio.conf and off again; Disconnect: vol and moni back; Forget after (the test
    paired them)"""
    H.owner_gate("bt", "Bluetooth headphones for the test")
    H.owner_gate("hands", "someone to put the headphones in pairing mode near each radio in turn")
    res = {}
    try:
        with _own(o):
            for n, r in _both(o):
                out = res[n] = {}
                known = {d["mac"] for d in _bt_devs(r) if d["paired"]}
                a0 = _btaudio(r)
                v0, m0 = oa._st(r, "vol"), oa._st(r, "moni")
                mac = None
                with _kept(r, "/mnt/btaudio.conf"):
                    try:
                        _settings(r, "Bluetooth")
                        _focus(r)
                        with o.step(f"{n}: the owner's headphones in pairing mode; Scan; the MFK on them pairs") as s:
                            _ask(o, n, "put the BT headphones in pairing mode now, near this radio", _after(20), 30)
                            _press_on(r, r"Scan", SET_NAMES, rest=18.0)
                            f = _walk(r, r"headphones.*new|new.*headphones", SET_NAMES)
                            out["row"] = _ftext(f)
                            t0 = time.time()
                            oa.press(r, "MFK", SET_NAMES, rest=2.0)
                            got = {}

                            def connected():
                                new = [d for d in _bt_devs(r) if d["mac"] not in known and d["paired"] and
                                       d["connected"] and _is_hp(d)]
                                if new:
                                    got["d"] = new[0]
                                return bool(new)
                            if not _until(connected, 75, 3.0):
                                raise Refused(f"{n}: no new headphones paired and connected in 75 s (Activity "
                                              f"{oa.msgs_since(r, t0)[-2:]})")
                            mac = got["d"]["mac"]
                            out["paired"] = {k: got["d"][k] for k in ("paired", "trusted", "connected")}
                            if not got["d"]["trusted"]:
                                raise Refused(f"{n}: paired but not trusted")
                            s.confirm(str(out["paired"]))
                        with o.step(f"{n}: the RX loopback to their sink, A2DP only, Mute speaker") as s:
                            sink = ""
                            _until(lambda: bool(_hp_sink(r)), 15, 1.0)
                            sink = _hp_sink(r)
                            loop = _until(lambda: _loopback(r, sink), 10, 1.0)
                            cards = oa.ssh(r, PA + "pactl list cards 2>/dev/null; true")
                            prof = re.findall(r"Active Profile:\s*(\S+)", cards)
                            sources = _pa(r, "sources")
                            st = _btaudio(r)
                            muted = _until(lambda: oa._st(r, "vol") == 0 and oa._st(r, "moni") == 0, 6)
                            out["audio"] = {"sink": bool(sink), "loopback": loop, "profiles": prof, "status": st,
                                            "muted": muted, "state_muted": r.state.get("muted")}
                            if not sink or not loop:
                                raise Refused(f"{n}: their sink {bool(sink)}, the loopback to it {loop}")
                            if any(p in ("headset_head_unit", "handsfree_head_unit") for p in prof) or \
                                    re.search(r"bluez_source\.\S*(head_unit|handsfree)", sources):
                                raise Refused(f"{n}: a headset profile or source: {prof}")
                            if st.get("mute") == "yes" and not muted:
                                raise Refused(f"{n}: Mute speaker on, vol {r.state.get('vol')} moni "
                                              f"{r.state.get('moni')} while connected")
                            s.confirm(str(out["audio"]))
                        with o.step(f"{n}: Volume 30 %: the sink's 30 %; the AF volume leaves it") as s:
                            hv0 = _sink_vol(r, sink)
                            oa.ssh(r, "/usr/sbin/btaudio-ctl volume 30 >/dev/null 2>&1; true")
                            hv1 = _sink_vol(r, sink)
                            r.take_control()
                            r.send("set vol 3")
                            time.sleep(1.5)
                            hv2 = _sink_vol(r, sink)
                            r.send("set vol 0")
                            if hv0 is not None:
                                oa.ssh(r, f"/usr/sbin/btaudio-ctl volume {hv0} >/dev/null 2>&1; true")
                            out["volume"] = (hv0, hv1, hv2)
                            if hv1 != 30 or hv2 != 30:
                                raise Refused(f"{n}: the headphones' volume {hv0} -> {hv1} (30 wanted), with AF 3: "
                                              f"{hv2}")
                            s.confirm(str(out["volume"]))
                        with o.step(f"{n}: RX to headphones off: no loopback; on: again") as s:
                            _press_on(r, r"RX to headphones", SET_NAMES, rest=1.5)
                            off = _until(lambda: not _loopback(r, sink), 6, 1.0)
                            _press_on(r, r"RX to headphones", SET_NAMES, rest=1.5)
                            on = _until(lambda: _loopback(r, sink), 8, 1.0)
                            out["rx_switch"] = (off, on)
                            if not (off and on):
                                raise Refused(f"{n}: RX to headphones off {off}, on again {on}")
                            s.confirm("off, on")
                        with o.step(f"{n}: Connect at startup on and off; Disconnect: vol and moni back") as s:
                            nm = re.escape(((_bt_dev(r, mac) or {}).get("name") or "")[:20]) or "headphones"
                            _row_menu(r, nm, r"Connect at startup")
                            auto = "grep BTAUDIO_AUTOCONNECT /mnt/btaudio.conf 2>/dev/null; true"
                            on = mac in oa.ssh(r, auto).upper()
                            _row_menu(r, nm, r"Connect at startup")
                            off = mac not in oa.ssh(r, auto).upper()
                            _row_menu(r, nm, r"^Disconnect")
                            gone = _until(lambda: not (_bt_dev(r, mac) or {}).get("connected"), 15, 1.0)
                            back = _until(lambda: oa._st(r, "vol") == v0 and oa._st(r, "moni") == m0, 8)
                            out["startup_disconnect"] = {"startup": (on, off), "disconnected": gone, "back": back}
                            if not (on and off and gone):
                                raise Refused(f"{n}: Connect at startup {on}/{off}, Disconnect {gone}")
                            if a0.get("mute", "yes") == "yes" and not back:
                                raise Refused(f"{n}: after Disconnect vol {r.state.get('vol')} moni "
                                              f"{r.state.get('moni')} ({v0}, {m0} wanted)")
                            s.confirm(str(out["startup_disconnect"]))
                    finally:
                        if mac and mac not in known:
                            oa.ssh(r, f"bluetoothctl remove {mac} >/dev/null 2>&1; true")     # the Forget
                        _settings_close(r)
                        try:
                            r.take_control()
                            bench.ensure(r, {"vol": 0})
                        except Refused:
                            pass
        return True, f"the headphones on both: paired by the MFK, RX on them (A2DP), the speaker muted, the volume " \
                     f"theirs, RX off and on, Connect at startup, Disconnect; forgotten after: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


REC_SH = (PA + "s=$(pactl list short sinks 2>/dev/null | awk '$2 ~ /^bluez_sink\\./ {print $2; exit}'); "
          "[ -n \"$s\" ] || { echo NOSINK; exit 0; }; "
          "parec -d \"$s.monitor\" --format=s16le --rate=8000 --channels=1 > /tmp/bench_hp.raw 2>/dev/null & p=$!; "
          "sleep 14; kill $p 2>/dev/null; "
          "python3 -c \"import struct,math;d=open('/tmp/bench_hp.raw','rb').read();n=len(d)//2;"
          "x=struct.unpack('<%dh'%n,d[:2*n]) if n else ();pk=max([abs(v) for v in x] or [0]);"
          "print('LEVEL',n,pk,round(math.sqrt(sum(v*v for v in x)/n),1) if n else 0)\"; rm -f /tmp/bench_hp.raw")


def t_bt_cw_headphones(o, s, l):
    """CW keyed by s at 0.1 W into the cable (orch's over, TCI's CW) with BT headphones connected to s (the owner's,
    connected before): what reaches the headphones, s's headphone sink's monitor recorded through the over: the X6100
    hears its base's sidetone (its peak above -30 dBFS), the X6200's base puts it in at about -89 dBFS (#192: its peak
    under -60 dBFS). The owner listens too; the level is the test's"""
    H.owner_gate("bt", "Bluetooth headphones connected to the sending radio")
    H.owner_gate("hands", "someone with the headphones on to listen to the sidetone")
    import math
    import orch_cable as oc
    S = o.r[s]
    res = {}
    try:
        if _btaudio(S).get("hp") != 1:
            return False, f"{s}: no Bluetooth headphones connected (btaudio-ctl status HP 0): connect them first", res
        got = {}

        def body(watch):
            th = threading.Thread(target=lambda: got.__setitem__("rec", oa.ssh(S, REC_SH, 40)))
            th.start()
            time.sleep(1.5)
            got["t"] = oc.tci_cw(o, S, "VVV VVV TEST", watch)
            th.join(40)
        for x in o.r.values():
            x.send(f"banner OWNER AT {s.upper()}: listen on the headphones: CW sidetone now"[:100])
        try:
            H.over(o, s, l, oc.F_CW, 4, f"bt-cw-headphones {s}>{l}", body, agc=2)
        finally:
            _banner_back(o)
        m = re.search(r"LEVEL (\d+) (\d+) ([0-9.]+)", got.get("rec", ""))
        if not m or int(m.group(1)) < 8000:
            return False, f"{s}: the headphones' sink not recorded ({got.get('rec', '')[:80]!r})", res
        pk = int(m.group(2))
        db = 20 * math.log10(pk / 32768.0) if pk else -120.0
        res.update(peak_dbfs=round(db, 1), rms=float(m.group(3)), keyed=got.get("t"))
        if s == "x6100" and db < -30:
            return False, f"x6100: its sidetone on the headphones peaked at {db:.1f} dBFS (its base's full scale " \
                          f"wanted)", res
        if s == "x6200" and db > -60:
            return False, f"x6200: its sidetone on the headphones peaked at {db:.1f} dBFS (about -89 described, " \
                          f"#192): the manual's word changes", res
        return True, f"{s}'s CW sidetone on the headphones peaked at {db:.1f} dBFS, as described", res
    except Refused as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_bt_pc_audio(o):
    """A PC the owner pairs with each radio in turn (the pairing window opened as its switch does) and plays audio to:
    the radio is its A2DP speaker (a bluez source of the PC's stream) and what it sends is dropped: nothing reads that
    source (no source output, no loopback from it), and the radio offers the PC no sink of its own (no input, no RX
    audio to it); what the PC shows (an output, no input) is the owner's to judge (LOOK). The PC forgotten after"""
    H.owner_gate("bt", "a PC with Bluetooth for the test")
    H.owner_gate("hands", "someone to pair the PC with each radio and play audio to it")
    res = {}
    dto = {}
    try:
        with _own(o):
            for n, r in _both(o):
                out = res[n] = {}
                known = {d["mac"] for d in _bt_devs(r) if d["paired"]}
                why = _window_ready(r)
                if why:
                    raise Refused(f"{n}: no pairing window may be opened: {why}")
                dto[n] = _bt_show(r).get("DiscoverableTimeout")
                oa.ssh(r, "/usr/sbin/btcat-ctl discoverable on >/dev/null 2>&1; true")
                pc = {}
                try:
                    with o.step(f"{n}: the owner pairs the PC and plays audio to the radio") as s:
                        def playing():
                            new = [d for d in _bt_devs(r) if d["mac"] not in known and d["paired"] and d["connected"]]
                            src = [ln.split()[1] for ln in _pa(r, "sources").splitlines()
                                   if len(ln.split()) > 1 and ln.split()[1].startswith("bluez_source.")]
                            if new and src:
                                pc.update(mac=new[0]["mac"], source=src[0])
                            return bool(pc)
                        _ask(o, n, "pair the PC with this radio, then play music to it (Bluetooth speaker)", playing,
                             300, every=3.0)
                        s.confirm("a PC's stream there")
                    with o.step(f"{n}: nothing reads the PC's source; no sink offered to it") as s:
                        mods = [ln for ln in _pa(r, "modules").splitlines() if "module-loopback" in ln and
                                f"source={pc['source']}" in ln]
                        sources = _pa(r, "sources").splitlines()
                        idx = next((ln.split()[0] for ln in sources if pc["source"] in ln), "")
                        outs = [ln for ln in _pa(r, "source-outputs").splitlines() if len(ln.split()) > 1 and
                                ln.split()[1] == idx]
                        sink_to_pc = [ln for ln in _pa(r, "sinks").splitlines()
                                      if pc["mac"].replace(":", "_") in ln.upper().replace(":", "_")]
                        out.update(loopbacks=len(mods), readers=len(outs), sinks_to_pc=len(sink_to_pc))
                        if mods or outs or sink_to_pc:
                            raise Refused(f"{n}: the PC's audio is read or answered: {out}")
                        s.confirm(str(out))
                finally:
                    if pc.get("mac") and pc["mac"] not in known:
                        oa.ssh(r, f"bluetoothctl remove {pc['mac']} >/dev/null 2>&1; true")
                    _window_close(r, dto.get(n))
        return None, f"the PC's audio dropped on both (nothing reads it, no sink to the PC): {res}; what the PC " \
                     f"shows (an output, no input) is the owner's to judge", res
    except Refused as e:
        return False, str(e), res
    finally:
        for n, d in dto.items():
            _window_close(o.r[n], d)
        oa.home_both(o)


def t_bt_cat_client(o):
    """Bluetooth CAT: a PC or phone the owner connects to each radio's serial port (SPP channel 1, paired in a window
    opened as the switch does) and sends 'FA;': btcat counts the client (/tmp/btcat.clients 1), Settings > Bluetooth's
    BLUETOOTH CAT card reads '1 connected' and 'SPP, channel 1'; the reply with the frequency and the status bar's
    amber icon are the owner's to judge (LOOK, the pictures kept); the client gone after, the PC forgotten"""
    H.owner_gate("bt", "a PC or phone with a Bluetooth serial terminal")
    H.owner_gate("hands", "someone to connect it to each radio's Bluetooth CAT and send FA;")
    res = {}
    dto = {}
    try:
        with _own(o):
            for n, r in _both(o):
                out = res[n] = {}
                known = {d["mac"] for d in _bt_devs(r) if d["paired"]}
                if not _window_ready(r):
                    dto[n] = _bt_show(r).get("DiscoverableTimeout")
                    oa.ssh(r, "/usr/sbin/btcat-ctl discoverable on >/dev/null 2>&1; true")
                try:
                    with o.step(f"{n}: the owner connects to its Bluetooth CAT and sends FA;") as s:
                        _ask(o, n, "connect the PC's Bluetooth serial port (SPP 1) to this radio, send FA;",
                             lambda: oa.ssh(r, "cat /tmp/btcat.clients 2>/dev/null; true").strip() not in ("", "0"),
                             300, every=3.0)
                        _settings(r, "Bluetooth")
                        p, txt = _page_text(o, r, "bt cat card", down=10)
                        flat = " ".join(txt.split())
                        out["card"] = bool(re.search(r"\b1\s*CONNECTED", flat))
                        out["port"] = "SPP" in flat
                        oa.shot(o, r, "bt cat status bar (the icon amber?)")
                        _settings_close(r)
                        if not out["card"] or not out["port"]:
                            raise Refused(f"{n}: the BLUETOOTH CAT card reads no '1 connected' or SPP "
                                          f"({flat[-160:]!r})")
                        s.confirm("1 connected, SPP channel 1")
                    _ask(o, n, "disconnect the PC's serial port now",
                         lambda: oa.ssh(r, "cat /tmp/btcat.clients 2>/dev/null; true").strip() in ("", "0"), 180,
                         every=3.0)
                finally:
                    for d in _bt_devs(r):
                        if d["paired"] and d["mac"] not in known:
                            oa.ssh(r, f"bluetoothctl remove {d['mac']} >/dev/null 2>&1; true")
                    if n in dto:
                        _window_close(r, dto[n])
        return None, f"Bluetooth CAT counted and showed its client on both: {res}; the FA; reply and the amber icon " \
                     f"are the owner's to judge", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


# ---- the Bluetooth GPS (the GLO 2 through btgps-bridge to gpsd) ----

def _btgps(r):
    d = {}
    for ln in oa.ssh(r, "/usr/sbin/btgps-ctl status 2>/dev/null; true").splitlines():
        k, _, v = ln.partition("=")
        d[k.strip()] = v.strip()
    return d


GPS_SH = ("gpspipe -w -n 200 > /tmp/bench_gps.json 2>/dev/null & p=$!; sleep 6; kill $p 2>/dev/null; "
          "cat /tmp/bench_gps.json; rm -f /tmp/bench_gps.json")


def _tpv(r, pts):
    """gpsd's TPV reports from pts over about 6 s: (their modes, reports a second)"""
    import datetime
    modes, times = [], []
    for ln in oa.ssh(r, GPS_SH, 30).splitlines():
        try:
            j = json.loads(ln)
        except ValueError:
            continue
        if j.get("class") == "TPV" and j.get("device") == pts:
            modes.append(int(j.get("mode", 0)))
            if j.get("time"):
                try:
                    times.append(datetime.datetime.fromisoformat(j["time"].replace("Z", "+00:00")).timestamp())
                except ValueError:
                    pass
    rate = (len(times) - 1) / (max(times) - min(times)) if len(times) > 2 and max(times) > min(times) else 0
    return modes, round(rate, 1)


def t_btgps_fix(o):
    """On each radio with a Bluetooth GPS chosen (btgps-ctl status: its address, channel 1, connected, within the
    reconnect's wait): /var/run/btgps.tty a link to a pty, gpsd's TPV from that pty with a 3D fix (mode 3) at about
    10 a second; Settings > Bluetooth lists the device tagged GPS. Positions never said"""
    H.owner_gate("gps", "the GLO 2 on, with a fix")
    res = {}
    try:
        chosen = {n: d for n, r in _both(o) for d in [_btgps(r)] if d.get("BTGPS_MAC")}
        if not chosen:
            return False, "no Bluetooth GPS chosen on either radio (btgps-ctl status: no BTGPS_MAC)", res
        for n, d in chosen.items():
            r, out = o.r[n], res.setdefault(n, {})
            with o.step(f"{n}: btgps-ctl status connected (the reconnect's wait at most 5.5 min), the pty link") as s:
                if not _until(lambda: _btgps(r).get("STATE") == "connected", 330, 5.0):
                    raise Refused(f"{n}: btgps-ctl status {_btgps(r).get('STATE')} after 5.5 min (the GLO 2 on?)")
                pts = oa.ssh(r, "readlink /var/run/btgps.tty 2>/dev/null; true").strip()
                out.update(channel=d.get("BTGPS_CH"), pty=pts)
                if not re.fullmatch(r"/dev/pts/\d+", pts):
                    raise Refused(f"{n}: /var/run/btgps.tty points at {pts!r}, not a pty")
                s.confirm(f"connected, channel {d.get('BTGPS_CH')}, {pts}")
            with o.step(f"{n}: gpsd's TPV from the pty: a 3D fix, about 10 a second (2 min for the fix at most)") as s:
                modes, rate = [], 0
                end = time.time() + 120
                while time.time() < end:
                    modes, rate = _tpv(r, pts)
                    if modes and max(modes) >= 3:
                        break
                    time.sleep(5)
                out.update(modes=sorted(set(modes)), rate=rate)
                if not modes or max(modes) < 3:
                    raise Refused(f"{n}: gpsd's TPV from {pts}: modes {sorted(set(modes))} (a 3D fix wanted)")
                if rate < 7:
                    raise Refused(f"{n}: TPV {rate} a second from {pts} (about 10 wanted)")
                s.confirm(f"mode 3, {rate}/s")
            with o.step(f"{n}: Settings > Bluetooth lists it tagged GPS") as s:
                _settings(r, "Bluetooth")
                time.sleep(2.5)
                p, txt = _page_text(o, r, "bt gps tag", down=3)
                _settings_close(r)
                out["tag"] = bool(re.search(r"\bGPS\b", txt))
                if not out["tag"]:
                    raise Refused(f"{n}: no device tagged GPS on the page")
                s.confirm("GPS tag")
        return True, f"the Bluetooth GPS feeds gpsd through its pty on {list(chosen)}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            _settings_close(r)
        oa.home_both(o)


MON_SH = r"""
end=$(( $(cut -d. -f1 /proc/uptime) + {secs} )); n0=$(wc -l < /tmp/btgps.log); s0=
while [ $(cut -d. -f1 /proc/uptime) -lt $end ]; do
  u=$(cut -d' ' -f1 /proc/uptime); n=$(wc -l < /tmp/btgps.log); s=$(cat /tmp/btgps.state 2>/dev/null)
  if [ "$s" != "$s0" ]; then echo "$u STATE $s"; s0=$s; fi
  if [ $n -gt $n0 ]; then sed -n "$((n0+1)),${{n}}p" /tmp/btgps.log | sed "s/^/$u LOG /"; n0=$n; fi
  sleep 1
done
"""
MON_FILE = "/tmp/bench_btgps_mon.txt"
MON_SCRIPT = "/tmp/bench_btgps_mon.sh"


def _mon(r):
    """The monitor's lines: [(uptime, 'STATE'|'LOG', text)]"""
    out = []
    for ln in oa.ssh(r, f"cat {MON_FILE} 2>/dev/null; true").splitlines():
        f = ln.split(" ", 2)
        if len(f) == 3:
            try:
                out.append((float(f[0]), f[1], f[2]))
            except ValueError:
                pass
    return out


def t_btgps_backoff(o):
    """The GLO 2 switched off by the owner (the radio with it chosen): btgps.state 'trying', the bridge's tries in
    /tmp/btgps.log about 10, 20, 40 s apart (each a few seconds of paging: the gaps between their failures grow about
    twice), btgps-ctl's own words; switched on again: connected within the wait it was in (a monitor on the radio
    writes when each line came, read after)"""
    H.owner_gate("gps", "the GLO 2 for the test")
    H.owner_gate("hands", "someone to switch the GLO 2 off and on again")
    res = {}
    n = r = None
    try:
        n = next((x for x, rr in _both(o) if _btgps(rr).get("BTGPS_MAC")), None)
        if not n:
            return False, "no Bluetooth GPS chosen on either radio (btgps-ctl status: no BTGPS_MAC)", res
        r = o.r[n]
        with o.step(f"{n}: connected first (the reconnect's wait at most 5.5 min)") as s:
            if not _until(lambda: _btgps(r).get("STATE") == "connected", 330, 5.0):
                raise Refused(f"{n}: not connected to the GLO 2 in 5.5 min (switch it on)")
            s.confirm("connected")
        oa.ssh(r, f"rm -f {MON_FILE}; cat > {MON_SCRIPT} <<'EOF'\n{MON_SH.format(secs=420).strip()}\nEOF\n"
                  f"nohup sh {MON_SCRIPT} > {MON_FILE} 2>&1 < /dev/null &")
        with _own(o):
            with o.step(f"{n}: the GLO 2 off: 'trying', the tries further apart each time") as s:
                _ask(o, n, "switch the GLO 2 OFF now", lambda: _btgps(r).get("STATE") == "trying", 120, every=3.0)
                fails = []
                end = time.time() + 200
                while time.time() < end and len(fails) < 4:
                    time.sleep(10)
                    fails = [u for u, k, t in _mon(r) if k == "LOG" and "btgps-bridge:" in t]
                gaps = [round(b - a, 1) for a, b in zip(fails, fails[1:])]
                res["gaps"] = gaps
                if len(gaps) < 2:
                    raise Refused(f"{n}: {len(fails)} failed tries logged in 200 s (gaps {gaps})")
                if not 12 <= gaps[0] <= 40 or any(b < 1.5 * a for a, b in zip(gaps, gaps[1:])):
                    raise Refused(f"{n}: the gaps between tries {gaps} (about 15, 25, 45 s: the wait doubling)")
                s.confirm(f"gaps {gaps} s")
            with o.step(f"{n}: the GLO 2 on: connected within the wait it is in") as s:
                wait = min(300, 10 * 2 ** (len(res["gaps"]) + 1))
                took = _ask(o, n, "switch the GLO 2 ON now", lambda: _btgps(r).get("STATE") == "connected",
                            wait + 60, every=3.0)
                res["reconnected_s"] = took
                s.confirm(f"connected after {took} s (its wait {wait} s)")
        return True, f"{n}: the GLO 2's tries spaced {res['gaps']} s, connected again {res['reconnected_s']} s " \
                     f"after it came back", res
    except Refused as e:
        return False, str(e), res
    finally:
        if r is not None:
            try:
                oa.ssh(r, oa.ps_kill(MON_SCRIPT) + f"; rm -f {MON_FILE} {MON_SCRIPT}; true")
            except (Refused, OSError, subprocess.SubprocessError):
                pass
        oa.home_both(o)


# ---- what each test covers, its rows ----

COVERS = {
    "bt-adapter-card": (["settings-bluetooth-adapter"], []),
    "bt-pairing-countdown": ([], ["settings-bluetooth-pairing-window"]),       # not: its switch pressed, a request
    "bt-settings-mfk": ([], ["settings-bluetooth-pairing-window", "settings-bluetooth-scan-pair"]),
    "walkie-knob-mem": (["settings-walkie-knob-channels"], []),
    "mfk-inner-ring": (["input-x6200-mfk-inner-ring"], []),
    "handmic-remote": (["input-handmic-up-down-channels"], ["input-handmic-mode-vm"]),
    "handmic-owner": (["input-handmic-band-digits", "input-handmic-frequency-box", "input-handmic-mode-vm",
                       "input-handmic-h22-vol-ab"],
                      ["input-handmic-f-keys", "input-handmic-x6100-keys", "input-handmic-up-down-channels"]),
    # not: NR given to F2 (Settings > Keys: the focus hook), TUNER (held it tunes), a digit held (memory), the X6100 mic
    # on the X6200; the H-22's side keys for up-down-channels
    "keys-paddle-owner": ([], ["settings-keys-paddle"]),       # Learn needs the focus hook; not Swap, the serial port
    "field-spot-preview": ([], ["field-pota-spot-two-press"]),
    "field-spot-post": (["field-pota-spot-two-press", "field-pota-auto-spots"], ["field-spot-dx-cluster"]),
    "field-qrz-nolog": ([], ["field-qrz-upload"]),
    "field-qrz-upload": (["field-qrz-upload"], []),
    "field-bands-rbn": (["field-bands-screen"], []),
    "field-rec-cq": (["field-rec-cq"], []),
    "ft8-auto-sync-air": ([], ["ft8-auto-sync"]),                              # not: a move (NTP stopped)
    "ft8-auto-pota-air": (["ft8-auto-pota-first"], []),
    "js8-show": (["js8-show-filters"], []),
    "js8-aprs": ([], ["js8-aprs"]),                                            # the gateways need the air
    "js8-relay-air": (["js8-relay"], []),
    "js8-translate": (["ghostnet-translate-arriving"], ["js8-translate"]),     # not: MyMemory down, the quota
    "ghostnet-mine-english": (["ghostnet-mine-into-english"], []),
    "kbd-shortcuts": (["input-kbd-shortcuts-setting", "input-kbd-main-screen-keys", "settings-keys-keyboard-mouse"],
                      ["input-kbd-capslock-chords"]),                          # not: a dark screen, JTTY's macros
    "kbd-layout": (["input-kbd-layout"], ["settings-keys-keyboard-mouse"]),
    "kbd-mouse": ([], ["input-mouse", "settings-keys-keyboard-mouse"]),        # not: drag, the arrow judged
    "bt-keyboard-repair": (["bt-keyboard-pairing", "settings-bluetooth-scan-pair", "settings-bluetooth-device-menu"],
                           []),
    "bt-headphones": (["bt-headphones-pair", "bt-rx-to-headphones", "bt-mute-speaker", "bt-headset-a2dp-only",
                       "btaudio-headphones", "settings-bluetooth-headphones"], ["settings-bluetooth-device-menu"]),
    "bt-cw-headphones": (["bt-cw-sidetone-headphones"], []),
    "bt-pc-audio": ([], ["bt-pc-speaker-dropped", "bt-pc-no-input"]),          # not: a 1 W over carrying none
    "bt-cat-client": ([], ["settings-bluetooth-cat"]),                         # the reply and the icon: LOOK
    "btgps-fix": (["btgps-ctl"], ["btgps-gpsd-bridge", "settings-bluetooth-gps"]),   # not: page I, the arrow, band plan
    "btgps-backoff": ([], ["btgps-reconnect-backoff"]),                        # not: the 5 min cap, a new choice
}

ROWS = [
    # (name, role, fn, est s, what)
    ("bt-adapter-card", "both RX", t_bt_adapter, 40, "Settings > Bluetooth's ADAPTER card: Status and Address as "
     "bluetoothctl show has them (read only)"),
    ("bt-pairing-countdown", "both RX", t_bt_pairing_countdown, 230, "the pairing window opened as its switch does: "
     "counted down on the page, open in BlueZ, closed by itself after 3 minutes"),
    ("bt-settings-mfk", "both RX", t_bt_settings_mfk, 90, "Settings > Bluetooth by the MFK (the focus hook): Pairing "
     "pressed twice, Scan"),
    ("walkie-knob-mem", "both RX", t_walkie_knob_mem, 80, "the walkie's Main knob steps channels: channel 2 to 3 and "
     "back on, a step off"),
    ("mfk-inner-ring x6200", "both RX", t_mfk_inner_ring, 45, "the X6200's MFK inner ring (its own input device) "
     "chooses the control, the outer ring changes it without a press"),
    ("handmic-remote", "both RX", t_handmic_remote, 100, "the hand mic's UP/DOWN (channels, LOCK, held: band) and V/M "
     "by the remote's hkey"),
    ("handmic-owner x6100", "both RX", lambda o, fn=t_handmic_owner: fn(o, "x6100"), 600, "the owner presses the "
     "X6100 mic's keys: bands, F-INP, LOCK, F1, MODE, XFC, SPCH, FIL, GENE, NW"),
    ("handmic-owner x6200", "both RX", lambda o, fn=t_handmic_owner: fn(o, "x6200"), 600, "the owner presses the "
     "H-22's keys: bands, #, LOCK, F1, MODE, VOL+/-, A/B, BAND UP/DOWN"),
    ("keys-paddle-owner", "both RX", t_keys_paddle, 400, "a USB paddle the owner plugs in: the log, the PADDLE card, "
     "Learn (the focus hook)"),
    ("field-spot-preview", "both RX", t_field_spot_preview, 120, "Field Ops' Spot once with a CB call: 'Spot?' and "
     "its preview, back to Spot 5 s later, nothing posted"),
    ("field-spot-post", "TX by the owner (their own activation's overs), the other RX", t_field_spot_post, 1800,
     "the owner's real POTA activation watched: Spot, the cluster spot, Re-spot after a QSY, the QRT"),
    ("field-qrz-nolog", "both RX", t_field_qrz_nolog, 60, "Field Ops' Upload QRZ with no log: 'No log to upload'"),
    ("field-qrz-upload", "both RX", t_field_qrz_upload, 150, "Upload QRZ of the owner's log (their word): 'QRZ: N "
     "sent, M already there'"),
    ("field-bands-rbn", "both RX", t_field_bands_rbn, 120, "Field Ops' Bands tile: counts and activity read, the RBN "
     "connected while Field Ops is open (Back to its home too), closed with it"),
    ("field-rec-cq", "both RX", t_field_rec_cq, 400, "Rec CQ with the owner's voice: saved, 60 s at most, listed in "
     "MSG > Voice"),
    ("ft8-auto-sync-air", "both RX", t_ft8_auto_sync_air, 420, "FT8's Auto Sync fed recorded 20 m slots (rxwav), else "
     "on an antenna: five stations or more, NTP keeps the clock"),
    ("ft8-auto-pota-air x6200", "X6200 TX (the owner's own FT8 on an antenna), X6100 RX", t_ft8_auto_pota_air, 1800,
     "Auto answers a POTA activator first among callers (the owner's CQ, watched)"),
    ("kbd-shortcuts", "both RX", t_kbd_shortcuts, 150, "the Bluetooth keyboard's Shortcuts off and on: [ ] { } "
     "arrows, Scroll Lock, Print Screen, - =, f, CapsLock's chords"),
    ("kbd-layout", "both RX", t_kbd_layout, 150, "the Bluetooth keyboard's layouts in a text window: German 'zy@', "
     "US 'yz', French with Caps Lock '12'"),
    ("kbd-mouse", "both RX", t_kbd_mouse, 90, "the Rii's touchpad as a mouse: the wheel the MFK, right ESC, left a "
     "tap on F4"),
    ("bt-keyboard-repair", "both RX", t_bt_keyboard_repair, 400, "the keyboard's menu (Disconnect, Connect, Forget), "
     "Scan tags it, paired again with its code (the focus hook, the owner's hands)"),
    ("bt-headphones", "both RX", t_bt_headphones, 600, "headphones paired by the MFK: RX loopback, A2DP only, the "
     "speaker muted, Volume, RX off/on, Connect at startup, Disconnect, forgotten"),
    ("bt-pc-audio", "both RX", t_bt_pc_audio, 600, "a PC paired and playing: its audio dropped, no sink to it (LOOK: "
     "what the PC shows)"),
    ("bt-cat-client", "both RX", t_bt_cat_client, 600, "a PC on Bluetooth CAT: counted, '1 connected' on the card "
     "(LOOK: the FA; reply, the icon)"),
    ("btgps-fix", "both RX", t_btgps_fix, 450, "the Bluetooth GPS: btgps-ctl connected, the pty, gpsd's 3D fix at "
     "10 Hz, the GPS tag"),
    ("btgps-backoff", "both RX", t_btgps_backoff, 600, "the GLO 2 off: tries further apart each time; on: connected "
     "within the wait"),
]

PAIRS = [
    # (name, fn(o, s, l), est s, what): "name x6100>x6200" and "name x6200>x6100"
    ("js8-show", t_js8_show, 300, "JS8 at 0.1 W: a heartbeat, a CQ and a directed text; the listener's Show All, No "
     "HB, Directed, Stations, Clear"),
    ("js8-aprs", t_js8_aprs, 150, "JS8 at 0.1 W: APRS > Spot my grid (a test locator): the listener decodes '@APRSIS "
     "GRID'"),
    ("js8-relay-air", t_js8_relay_air, 360, "JS8 at 0.1 W through the owner's third station: the listener gets the "
     "text from the relay"),
    ("js8-translate", t_js8_translate, 420, "JS8 at 0.1 W, the listener in Dutch: English texts translated by itself "
     "(GhostNet) and on Translate"),
    ("ghostnet-mine-english", t_ghostnet_mine_english, 420, "JS8 at 0.1 W, the sender in Spanish: its text into "
     "English at the first OK, sent at the second"),
    ("bt-cw-headphones", t_bt_cw_headphones, 120, "CW at 0.1 W with BT headphones on the sender: its sidetone's "
     "level on them (X6100 full scale, X6200 about -89 dBFS)"),
]


def tests(Test, A, B):
    """orch's Test rows of this module (ROWS as they say; PAIRS one way each, the sender at 0.1 W)"""
    out = [Test(name, role, what, fn, est) for name, role, fn, est, what in ROWS]
    for name, fn, est, what in PAIRS:
        for s, l in ((A, B), (B, A)):
            out.append(Test(f"{name} {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", what,
                            lambda o, fn=fn, s=s, l=l: fn(o, s, l), est))
    return out
