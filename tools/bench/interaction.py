#!/usr/bin/env python3
"""Every orc test by what it needs of the owner, read from its own code: the gates its function and the module
helpers it calls hold (orch.owner_gate's kinds: internet, Bluetooth, GPS, hands at the radio, the HackRF's cable; an
owner_ok_<name> file of its own for a risk; a 'needs the owner's word' for hardware or a setup the bench lacks), its
role (a test that transmits needs the owner's word on the cable, chain-ok) and the features it covers (features.json
'needs'). Each test goes in one group, the most it needs; the owner files there now are said.

    python3 interaction.py           # INTERACTION.md beside it
    python3 interaction.py --json    # the same as JSON on stdout

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import collections
import inspect
import json
import os
import re
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bench  # noqa: E402
import orch   # noqa: E402

KIND_RX = re.compile(r"owner_gate\(\s*[\"'](\w+)[\"']")
WHAT_RX = re.compile(r"owner_gate\(\s*[\"'](\w+)[\"']\s*,\s*f?[\"']([^\"'\n]{6,140})")
FILE_RX = re.compile(r"owner_ok_([a-z0-9_]+)")
HACKRF_RX = re.compile(r"chain_gate\([^)]*[\"']hackrf[\"']|_hackrf_send\(|hackrf_gate\(|hackrf_send\(")
WORD_RX = re.compile(r"needs the owner's word: ([^\"'(]{8,90})")
GENERIC_FILES = {"kind", "KIND", "x"}
KIND_TITLE = {"hands": "Someone at the radios (hands)", "bt": "Bluetooth devices on and paired",
              "gps": "A GPS fix (the Bluetooth GPS)", "internet": "The internet apps' session",
              "hackrf": "The HackRF cabled to the X6200"}
ORDER = ["hands", "bt", "gps", "hackrf", "internet"]      # the most a test needs first


# how far into the helpers a gate is looked for: the test's function, what it calls and what those call. Deeper, the
# shared helpers' other branches (a gate on a path the test never takes) were counted (df-whole-kraken: BT, GPS)
MAX_DEPTH = int(os.environ.get("INTERACTION_DEPTH", "2"))
LAZY_RX = re.compile(r"return\s+(?:_mod|importlib\.import_module|__import__)\(\s*[\"'](\w+)[\"']")


def _names(code):
    """The global and attribute names a code object and the ones inside it (lambdas, inner functions) use"""
    out = set(code.co_names)
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            out |= _names(c)
    return out


def _ours(f):
    return isinstance(f, types.FunctionType) and (f.__module__ or "").startswith(("orch", "suite"))


def _lazy_module(f):
    """The module a helper like `def _e_ws(): return _mod("orch_cov_w_sentry")` gives, else None"""
    try:
        m = LAZY_RX.search(inspect.getsource(f))
    except (OSError, TypeError):
        return None
    return sys.modules.get(m.group(1)) if m else None


def _funcs_of(obj, seen, depth=0):
    """The Python functions behind a Test's fn and those they call in the orc's and the suite's modules: lambdas,
    wrappers (closures), the module's helpers, other modules' through an alias (import ... as oa) or a helper that
    returns one (_mod("...")), followed through"""
    out = []
    if id(obj) in seen or depth > MAX_DEPTH:
        return out
    seen.add(id(obj))
    if hasattr(obj, "func") and not isinstance(obj, types.FunctionType):      # functools.partial
        return _funcs_of(obj.func, seen, depth)
    if not isinstance(obj, types.FunctionType):
        return out
    out.append(obj)
    for c in obj.__closure__ or ():
        try:
            v = c.cell_contents
        except ValueError:
            continue
        if callable(v):
            out += _funcs_of(v, seen, depth)        # a wrapper's own function: the same depth
    g, names = obj.__globals__, _names(obj.__code__)
    mods = set()
    for name in names:
        v = g.get(name)
        if isinstance(v, types.ModuleType) and v.__name__.startswith(("orch", "suite")):
            mods.add(v)
        elif _ours(v):
            lm = _lazy_module(v)
            if lm is not None:
                mods.add(lm)
            out += _funcs_of(v, seen, depth + 1)
    for m in mods:
        for name in names:
            v = getattr(m, name, None)
            if _ours(v):
                out += _funcs_of(v, seen, depth + 1)
    return out


def _source(fns):
    text = []
    for f in fns:
        try:
            text.append(inspect.getsource(f))
        except (OSError, TypeError):
            pass
    return "\n".join(text)


def classify():
    feats = {f["id"]: f for f in json.load(open(os.path.join(HERE, "features.json")))}
    have = {f[len("owner_ok_"):] for f in os.listdir(bench.STATE) if f.startswith("owner_ok_")}
    rows = []
    for t in orch.TESTS:
        fns = _funcs_of(t.fn, set())
        src = _source(fns)
        doc = next((f.__doc__ for f in fns if f.__name__ != "<lambda>" and f.__doc__), "") or ""
        kinds = set(KIND_RX.findall(src)) & set(KIND_TITLE)
        if HACKRF_RX.search(src):           # the owner's word on the HackRF's cable (bench.chain_gate "hackrf")
            kinds.add("hackrf")
        files = {f for f in FILE_RX.findall(src) if f not in GENERIC_FILES and f not in KIND_TITLE}
        words = sorted({w.strip() for w in WORD_RX.findall(src) if "{" not in w})
        try:
            _, covers, partial = orch.test_features(t)
        except Exception:                   # noqa: BLE001
            covers, partial = [], []
        needs = {feats[f].get("needs") for f in list(covers) + list(partial) if f in feats}
        tx = bool(orch.SENDS_RE.search(t.role or ""))          # as the run decides it needs the cable word
        # the code's gates decide: a feature's 'needs' in the list is only said beside (the tests written to run
        # without the owner cover the half of such a feature that needs no one)
        listed = sorted(n for n in needs if n in ("owner", "internet", "bt", "gps", "hackrf") and
                        not ({"owner": "hands"}.get(n, n) in kinds))
        group = next((k for k in ORDER if k in kinds), None)
        if group is None and files:
            group = "files"
        if group is None and words:
            group = "setup"
        if group is None:
            group = "cable" if tx else "none"
        what = collections.defaultdict(list)
        for k, w in WHAT_RX.findall(src):
            w = re.sub(r"\{[^}]*\}", "...", w).strip()
            if w not in what[k]:
                what[k].append(w)
        ready = group != "setup" and not (files - have) and all(k in have for k in kinds)
        rows.append({"ready": ready, "test": t.name, "role": t.role, "est_s": t.est_s, "group": group, "kinds": sorted(kinds),
                     "files": sorted(files), "files_missing": sorted(files - have), "tx": tx, "words": words[:2], "listed": listed,
                     "what": {k: v[:2] for k, v in what.items()},
                     "doc": " ".join(doc.split())[:400]})
    return rows, have


# what someone at the radio does, by the words of the test's gates and refusals (the first that fits)
HANDS_KINDS = [
    ("a base fault brought on (its data stopped, a warning)", r"base sending|base's conditions|base warning|"
     r"stops (a|each|one) radio's base|stops each radio|base from sending|fault"),
    ("an update, a flash, a card image, a restart", r"updat|flash|kernel|u-boot|uboot|sd card|card image|new card|"
     r"old image|bundle|firmware|rollback|base patch|reboot|restart|boot video"),
    ("SSH, logins and the remote's sessions", r"ssh|fido|login|forget all|sessions|authorized_keys"),
    ("holding a key into a dummy load (the ATU, the base's own carrier)", r"atu key|dummy load|27\.185|holds"),
    ("opening an app at the radio when the banner asks", r"opened (at|by the owner)|when the banners? asks?|"
     r"opens? .* at the radio"),
    ("the power: switch off, cut, battery run down", r"power ?off|poweroff|switch(ed)? off|cut|battery|POWER key|"
     r"supply|charger|11\.7 V"),
    ("the network: WiFi, access point, Ethernet, Tailscale, a phone's tethering", r"wifi|access point|ethernet|"
     r"tailscale|tether|network|router|dhcp|password"),
    ("the owner's phone or account", r"phone|account|zello|svx|talkgroup|certificate|reporter|aprs"),
    ("an antenna on a radio (off the cable)", r"antenna|on the air|wwv|over the air"),
    ("the hand mic, a voice, the owner's ear", r"hand mic|speak|voice|ear\b|listen|moni|vox|microphone|mic\b"),
    ("a key or paddle, a keyboard or mouse", r"paddle|key\b|keyer|keyboard|mouse|midi|smartcw|straight"),
    ("plugging or unplugging a device (USB, SDR, WR12, Kraken)", r"usb|plug|kraken|bladerf|hackrf|rtl|wr12|stick|"
     r"serial|adapter|cable"),
    ("pressing keys or knobs at the radio", r"press|turn|knob|button|touch|screen"),
]


def hands_kind(r):
    text = " ".join(r["what"].get("hands", []) + r["words"] + [r["test"]]).lower()
    if not re.search(r"[a-z]{4}", re.sub(r"\.\.\.|on the|the", "", text)) or "..." in text:
        text += " " + r.get("doc", "").lower()          # the gate's words were mostly a template: its docstring too
    for title, rx in HANDS_KINDS:
        if re.search(rx, text, re.I):
            return title
    return "other steps at the radio"


GROUP_TITLE = {"none": "No interaction: receive only, runs alone",
               "cable": "No interaction, transmits over the cable (0.1-1 W): runs alone while the cable word holds",
               "files": "An approval of its own (owner_ok_<name>): a risk the owner okays once, then runs alone",
               "setup": "Hardware or a setup the bench lacks (a WR12, the KrakenSDR, Tailscale logged in...)"}


def write_md(rows, have):
    by = collections.defaultdict(list)
    for r in rows:
        by[r["group"]].append(r)
    order = ["none", "cable", "files", "setup"] + ORDER
    out = ["# The orc's tests by what they need of the owner", "",
           f"Generated by `python3 interaction.py` from the tests' own code ({len(rows)} tests): the gates each test's "
           "function and the helpers it calls (two levels) hold, and its role (TX, both ways, keyed: the cable word, "
           "as the run decides). A helper with a gate on a path the test never takes can put it a group higher. Each test is in "
           "the group of the most it needs. Owner files there now: " + (", ".join(sorted(have)) or "none") + ".", "",
           "| group | tests | ready now (their approvals there) | about (h) |", "|---|---|---|---|"]
    for g in order:
        if by.get(g):
            secs = sum(r["est_s"] or 0 for r in by[g])
            ready = sum(1 for r in by[g] if r["ready"])
            out.append(f"| {GROUP_TITLE.get(g) or KIND_TITLE[g]} | {len(by[g])} | {ready} | {secs / 3600:.1f} |")
    for g in order:
        if not by.get(g):
            continue
        out += ["", f"## {GROUP_TITLE.get(g) or KIND_TITLE[g]} ({len(by[g])})", ""]
        if g == "hands":
            sub = collections.Counter(hands_kind(r) for r in by[g])
            out += ["What the owner does at the radio, by the tests' own words:", "",
                    "| kind | tests |", "|---|---|"] + [f"| {k} | {n} |" for k, n in sub.most_common()] + [""]
            for r in by[g]:
                r["kind"] = hands_kind(r)
        if g in ("none", "cable"):
            out.append(", ".join(f"`{r['test']}`" for r in sorted(by[g], key=lambda r: r["test"])))
            continue
        out += ["| test | ready | what it asks | role | also | owner files (missing in bold) |", "|---|---|---|---|---|---|"]
        for r in sorted(by[g], key=lambda r: (r.get("kind", ""), r["test"])):
            also = ", ".join(k for k in r["kinds"] if k != g) + (" TX" if r["tx"] else "")
            fl = ", ".join(f"**{f}**" if f in r["files_missing"] else f for f in r["files"])
            if g == "setup" and r["words"]:
                fl = (fl + "; " if fl else "") + r["words"][0]
            asks = "; ".join(r["what"].get(g, [])) or (r["words"][0] if r["words"] else "")
            out.append(f"| `{r['test']}` | {'yes' if r['ready'] else 'no'} | {asks.replace('|', '/')} | {r['role']} | "
                       f"{also.strip(', ')} | {fl} |")
    with open(os.path.join(HERE, "INTERACTION.md"), "w") as f:
        f.write("\n".join(out) + "\n")


def main():
    rows, have = classify()
    if "--json" in sys.argv:
        json.dump(rows, sys.stdout, indent=1)
        return
    write_md(rows, have)
    c = collections.Counter(r["group"] for r in rows)
    print(", ".join(f"{g} {n}" for g, n in c.most_common()), f"({len(rows)} tests): INTERACTION.md")


if __name__ == "__main__":
    main()
